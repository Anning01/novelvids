"""S3 兼容对象存储提供方（支持 Cloudflare R2、AWS S3、MinIO 等）：零外部依赖，纯标准库实现 AWS SigV4。

- 前端直传：AWS SigV4 POST 表单策略（兼容现有 FormData POST 上传流）及预签名 PUT URL
- 服务端读写：SigV4 Authorization 头鉴权（大文件流式上传采用 UNSIGNED-PAYLOAD 避免内存驻留）
- 公网访问：优先使用自定义 CDN 公开基地址（如 Cloudflare 自定义子域名），无签名公共读直出
"""

from __future__ import annotations

import asyncio
import base64
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
from pathlib import Path
import time
from urllib.parse import quote, unquote, urlencode, urlsplit

import httpx

from services.oss.base import OSSProvider, default_cache_control_for_key, iter_file_chunks

_MAX_DIRECT_UPLOAD = 5 * 1024 * 1024 * 1024  # 5GB
_EMPTY_SHA256 = hashlib.sha256(b"").hexdigest()
_KNOWN_KEY_PREFIXES = ("uploads/", "remake/", "resources/", "outputs/", "oss-temp/", "studio-temporary/")


def _hmac_sha256(key: bytes, msg: str) -> bytes:
    return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()


def _derive_signing_key(secret_key: str, date_stamp: str, region: str, service: str = "s3") -> bytes:
    k_date = _hmac_sha256(("AWS4" + secret_key).encode("utf-8"), date_stamp)
    k_region = _hmac_sha256(k_date, region)
    k_service = _hmac_sha256(k_region, service)
    return _hmac_sha256(k_service, "aws4_request")


def _encode_uri_path(path: str) -> str:
    if not path.startswith("/"):
        path = "/" + path
    return "/".join(quote(seg, safe="-_.~") for seg in path.split("/"))


class S3Provider(OSSProvider):
    name = "s3"

    def __init__(
        self,
        *,
        endpoint: str,
        bucket: str,
        access_key_id: str,
        secret_access_key: str,
        region: str = "auto",
        public_base: str = "",
        prefix: str = "",
        force_path_style: bool = False,
    ) -> None:
        raw_ep = (endpoint or "").strip().rstrip("/")
        if raw_ep and not raw_ep.startswith(("http://", "https://")):
            raw_ep = "https://" + raw_ep
        self.endpoint = raw_ep
        self.bucket = (bucket or "").strip()
        self.access_key_id = (access_key_id or "").strip()
        self.secret_access_key = (secret_access_key or "").strip()
        self.region = (region or "auto").strip() or "auto"
        raw_pub = (public_base or "").strip().rstrip("/")
        if raw_pub and not raw_pub.startswith(("http://", "https://")):
            raw_pub = "https://" + raw_pub
        self.public_base = raw_pub
        clean_pfx = (prefix or "").strip().lstrip("/")
        if clean_pfx and not clean_pfx.endswith("/"):
            clean_pfx += "/"
        self.prefix = clean_pfx
        self.force_path_style = bool(force_path_style) or ".r2.cloudflarestorage.com" in self.endpoint.lower()

    @property
    def is_cloudflare_r2(self) -> bool:
        return ".r2.cloudflarestorage.com" in self.endpoint.lower()

    @property
    def enabled(self) -> bool:
        return bool(
            self.endpoint
            and self.bucket
            and self.access_key_id
            and self.secret_access_key
        )

    def _key_prefixes(self) -> tuple[str, ...]:
        if self.prefix and self.prefix not in _KNOWN_KEY_PREFIXES:
            return (*_KNOWN_KEY_PREFIXES, self.prefix)
        return _KNOWN_KEY_PREFIXES

    def _endpoint_target(self, key: str = "") -> tuple[str, str, str]:
        """返回 (scheme, host, canonical_uri_path)。"""
        parsed = urlsplit(self.endpoint)
        scheme = parsed.scheme or "https"
        netloc = parsed.netloc
        base_path = parsed.path.rstrip("/")
        clean_key = key.lstrip("/")

        if self.force_path_style or netloc.startswith(f"{self.bucket}."):
            host = netloc
            if netloc.startswith(f"{self.bucket}."):
                raw_path = f"{base_path}/{clean_key}" if clean_key else (base_path or "/")
            else:
                raw_path = f"{base_path}/{self.bucket}/{clean_key}" if clean_key else f"{base_path}/{self.bucket}"
        else:
            host = f"{self.bucket}.{netloc}"
            raw_path = f"{base_path}/{clean_key}" if clean_key else (base_path or "/")
        return scheme, host, _encode_uri_path(raw_path)

    def _object_url(self, key: str) -> str:
        scheme, host, canonical_uri = self._endpoint_target(key)
        return f"{scheme}://{host}{canonical_uri}"

    def _bucket_post_url(self) -> str:
        scheme, host, canonical_uri = self._endpoint_target("")
        return f"{scheme}://{host}{canonical_uri}"

    def public_url(self, key: str) -> str:
        clean_key = key.lstrip("/")
        if self.public_base:
            return f"{self.public_base}/{clean_key}"
        if self.is_cloudflare_r2 and self.enabled:
            return self.presign_get_url(clean_key, expires_seconds=86400)
        return self._object_url(clean_key)

    def resolve_url(self, raw: str | None) -> str | None:
        if not raw:
            return raw
        if raw.startswith(self._key_prefixes()):
            return self.public_url(raw)
        if raw.startswith(("http://", "https://")):
            normalized = self._normalize_aliyun_url(raw)
            if normalized != raw and normalized.startswith(self._key_prefixes()):
                return self.public_url(normalized)
        return raw

    async def resolve_download_url(self, raw: str | None, *, filename: str | None = None) -> str | None:
        if not raw:
            return raw
        normalized = self._normalize_aliyun_url(raw) if raw.startswith(("http://", "https://")) else raw
        if normalized.startswith(self._key_prefixes()):
            if filename and not self.public_base and self.enabled:
                return self.presign_get_url(normalized, expires_seconds=86400, filename=filename)
            return self.public_url(normalized)
        return raw

    def _public_bases(self) -> list[str]:
        bases: list[str] = []
        if self.public_base:
            bases.append(self.public_base)
        if self.endpoint and self.bucket:
            bases.append(self._bucket_post_url().rstrip("/"))
        seen: set[str] = set()
        out: list[str] = []
        for item in bases:
            if item and item not in seen:
                seen.add(item)
                out.append(item)
        return out

    def _normalize_aliyun_url(self, raw: str) -> str:
        if raw.startswith(self._key_prefixes()):
            return raw
        if raw.startswith(("http://", "https://")):
            for base in self._public_bases():
                if raw.startswith(base + "/"):
                    candidate = unquote(raw[len(base) + 1 :].split("?", 1)[0])
                    if candidate.startswith(self._key_prefixes()):
                        return candidate
        return raw

    # ---- 前端直传：SigV4 POST 表单策略 + 预签名 PUT ----

    def sign_form_upload(
        self,
        key: str,
        content_type: str = "application/octet-stream",
        max_size: int = _MAX_DIRECT_UPLOAD,
    ) -> dict:
        if self.is_cloudflare_r2:
            return {
                "method": "PUT",
                "url": self.presign_put_url(key, content_type=content_type, expires_seconds=900),
                "headers": {"Content-Type": content_type},
                "fields": {},
            }

        now = datetime.now(timezone.utc)
        amz_date = now.strftime("%Y%m%dT%H%M%SZ")
        date_stamp = now.strftime("%Y%m%d")
        credential = f"{self.access_key_id}/{date_stamp}/{self.region}/s3/aws4_request"
        expiration = (now + timedelta(minutes=15)).strftime("%Y-%m-%dT%H:%M:%SZ")

        policy_doc = {
            "expiration": expiration,
            "conditions": [
                {"bucket": self.bucket},
                {"key": key},
                {"Content-Type": content_type},
                ["content-length-range", 1, int(max_size)],
                {"x-amz-algorithm": "AWS4-HMAC-SHA256"},
                {"x-amz-credential": credential},
                {"x-amz-date": amz_date},
            ],
        }
        policy_b64 = base64.b64encode(
            json.dumps(policy_doc, separators=(",", ":")).encode("utf-8")
        ).decode("ascii")
        signing_key = _derive_signing_key(self.secret_access_key, date_stamp, self.region)
        signature = hmac.new(signing_key, policy_b64.encode("utf-8"), hashlib.sha256).hexdigest()

        return {
            "method": "POST",
            "url": self._bucket_post_url(),
            "fields": {
                "key": key,
                "Content-Type": content_type,
                "x-amz-algorithm": "AWS4-HMAC-SHA256",
                "x-amz-credential": credential,
                "x-amz-date": amz_date,
                "policy": policy_b64,
                "x-amz-signature": signature,
            },
        }

    def presign_put_url(
        self,
        key: str,
        content_type: str = "application/octet-stream",
        expires_seconds: int = 900,
    ) -> str:
        """生成 S3 / Cloudflare R2 标准 SigV4 预签名 PUT 直传地址。"""
        now = datetime.now(timezone.utc)
        amz_date = now.strftime("%Y%m%dT%H%M%SZ")
        date_stamp = now.strftime("%Y%m%d")
        scope = f"{date_stamp}/{self.region}/s3/aws4_request"
        scheme, host, canonical_uri = self._endpoint_target(key)

        query_params = {
            "X-Amz-Algorithm": "AWS4-HMAC-SHA256",
            "X-Amz-Credential": f"{self.access_key_id}/{scope}",
            "X-Amz-Date": amz_date,
            "X-Amz-Expires": str(max(1, min(int(expires_seconds), 604800))),
            "X-Amz-SignedHeaders": "content-type;host",
        }
        canonical_qs = "&".join(
            f"{quote(k, safe='~')}={quote(v, safe='~')}"
            for k, v in sorted(query_params.items())
        )
        canonical_headers = f"content-type:{content_type}\nhost:{host}\n"
        canonical_request = (
            f"PUT\n{canonical_uri}\n{canonical_qs}\n{canonical_headers}\ncontent-type;host\nUNSIGNED-PAYLOAD"
        )
        string_to_sign = (
            f"AWS4-HMAC-SHA256\n{amz_date}\n{scope}\n"
            f"{hashlib.sha256(canonical_request.encode('utf-8')).hexdigest()}"
        )
        signing_key = _derive_signing_key(self.secret_access_key, date_stamp, self.region)
        signature = hmac.new(signing_key, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()
        return f"{scheme}://{host}{canonical_uri}?{canonical_qs}&X-Amz-Signature={signature}"

    def presign_get_url(
        self,
        key: str,
        expires_seconds: int = 86400,
        *,
        filename: str | None = None,
    ) -> str:
        """生成 S3 / Cloudflare R2 标准 SigV4 预签名 GET 访问地址（未绑定自定义域名时供浏览器直读）。

        对长有效期读取地址按时间窗口对齐签名时间，避免轮询接口时每秒生成不同查询串导致 `<video>` 重载重播。
        """
        ttl = max(1, min(int(expires_seconds), 604800))
        if ttl >= 300:
            window = min(3600, max(60, ttl // 4))
            bucket_ts = (int(time.time()) // window) * window
            now = datetime.fromtimestamp(bucket_ts, tz=timezone.utc)
        else:
            now = datetime.now(timezone.utc)
        amz_date = now.strftime("%Y%m%dT%H%M%SZ")
        date_stamp = now.strftime("%Y%m%d")
        scope = f"{date_stamp}/{self.region}/s3/aws4_request"
        scheme, host, canonical_uri = self._endpoint_target(key)

        query_params = {
            "X-Amz-Algorithm": "AWS4-HMAC-SHA256",
            "X-Amz-Credential": f"{self.access_key_id}/{scope}",
            "X-Amz-Date": amz_date,
            "X-Amz-Expires": str(ttl),
            "X-Amz-SignedHeaders": "host",
        }
        if filename:
            safe_ascii = "".join(ch if (32 <= ord(ch) < 127 and ch not in {'"', "\\", ";"}) else "_" for ch in filename).strip() or "download"
            query_params["response-content-disposition"] = f'attachment; filename="{safe_ascii}"'
        canonical_qs = "&".join(
            f"{quote(k, safe='~')}={quote(v, safe='~')}"
            for k, v in sorted(query_params.items())
        )
        canonical_headers = f"host:{host}\n"
        canonical_request = (
            f"GET\n{canonical_uri}\n{canonical_qs}\n{canonical_headers}\nhost\nUNSIGNED-PAYLOAD"
        )
        string_to_sign = (
            f"AWS4-HMAC-SHA256\n{amz_date}\n{scope}\n"
            f"{hashlib.sha256(canonical_request.encode('utf-8')).hexdigest()}"
        )
        signing_key = _derive_signing_key(self.secret_access_key, date_stamp, self.region)
        signature = hmac.new(signing_key, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()
        return f"{scheme}://{host}{canonical_uri}?{canonical_qs}&X-Amz-Signature={signature}"

    # ---- 服务端 SigV4 请求签名 ----

    def _sign_headers(
        self,
        method: str,
        key: str,
        *,
        payload_hash: str = _EMPTY_SHA256,
        extra_headers: dict[str, str] | None = None,
    ) -> tuple[str, dict[str, str]]:
        now = datetime.now(timezone.utc)
        amz_date = now.strftime("%Y%m%dT%H%M%SZ")
        date_stamp = now.strftime("%Y%m%d")
        scope = f"{date_stamp}/{self.region}/s3/aws4_request"
        scheme, host, canonical_uri = self._endpoint_target(key)

        headers_to_sign: dict[str, str] = {
            "host": host,
            "x-amz-content-sha256": payload_hash,
            "x-amz-date": amz_date,
        }
        out_headers: dict[str, str] = {
            "x-amz-content-sha256": payload_hash,
            "x-amz-date": amz_date,
        }
        if extra_headers:
            for hk, hv in extra_headers.items():
                if hv is None:
                    continue
                out_headers[hk] = hv
                low = hk.lower()
                if low in ("content-type", "cache-control", "range"):
                    headers_to_sign[low] = hv.strip()

        sorted_keys = sorted(headers_to_sign.keys())
        canonical_headers = "".join(f"{k}:{headers_to_sign[k]}\n" for k in sorted_keys)
        signed_headers = ";".join(sorted_keys)
        canonical_request = (
            f"{method}\n{canonical_uri}\n\n{canonical_headers}\n{signed_headers}\n{payload_hash}"
        )
        string_to_sign = (
            f"AWS4-HMAC-SHA256\n{amz_date}\n{scope}\n"
            f"{hashlib.sha256(canonical_request.encode('utf-8')).hexdigest()}"
        )
        signing_key = _derive_signing_key(self.secret_access_key, date_stamp, self.region)
        signature = hmac.new(signing_key, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()

        out_headers["Authorization"] = (
            f"AWS4-HMAC-SHA256 Credential={self.access_key_id}/{scope}, "
            f"SignedHeaders={signed_headers}, Signature={signature}"
        )
        return f"{scheme}://{host}{canonical_uri}", out_headers

    async def get_bytes(self, key: str) -> bytes:
        url, headers = self._sign_headers("GET", key)
        async with httpx.AsyncClient(timeout=120) as client:
            response = await client.get(url, headers=headers)
            response.raise_for_status()
            return response.content

    @asynccontextmanager
    async def open_download(self, key: str, *, byte_range: str | None = None):
        extra = {"Accept-Encoding": "identity"}
        if byte_range:
            extra["Range"] = byte_range
        url, headers = self._sign_headers("GET", key, extra_headers=extra)
        async with httpx.AsyncClient(timeout=120) as client:
            async with client.stream("GET", url, headers=headers) as response:
                yield response

    async def download_to_file(self, key: str, destination: Path) -> None:
        async with self.open_download(key) as response:
            response.raise_for_status()
            target = await asyncio.to_thread(destination.open, "wb")
            try:
                async for chunk in response.aiter_bytes(chunk_size=1024 * 1024):
                    await asyncio.to_thread(target.write, chunk)
            finally:
                await asyncio.to_thread(target.close)

    async def put_bytes(
        self,
        key: str,
        data: bytes,
        content_type: str,
        *,
        cache_control: str | None = None,
    ) -> None:
        payload_hash = hashlib.sha256(data).hexdigest()
        extra: dict[str, str] = {"Content-Type": content_type}
        effective_cc = default_cache_control_for_key(key, cache_control)
        if effective_cc:
            extra["Cache-Control"] = effective_cc
        url, headers = self._sign_headers("PUT", key, payload_hash=payload_hash, extra_headers=extra)
        async with httpx.AsyncClient(timeout=300) as client:
            response = await client.put(url, content=data, headers=headers)
            response.raise_for_status()

    async def put_stream(
        self,
        key: str,
        stream: AsyncIterator[bytes],
        content_type: str,
        *,
        content_length: int | None = None,
        cache_control: str | None = None,
    ) -> None:
        extra: dict[str, str] = {"Content-Type": content_type}
        if content_length is not None:
            extra["Content-Length"] = str(content_length)
        effective_cc = default_cache_control_for_key(key, cache_control)
        if effective_cc:
            extra["Cache-Control"] = effective_cc
        url, headers = self._sign_headers("PUT", key, payload_hash="UNSIGNED-PAYLOAD", extra_headers=extra)
        async with httpx.AsyncClient(timeout=300) as client:
            response = await client.put(url, content=stream, headers=headers)
            response.raise_for_status()

    async def put_file(
        self,
        key: str,
        source: Path,
        content_type: str,
    ) -> None:
        size = await asyncio.to_thread(lambda: source.stat().st_size)
        await self.put_stream(key, iter_file_chunks(source), content_type, content_length=size)

    async def delete(self, key: str) -> None:
        url, headers = self._sign_headers("DELETE", key)
        async with httpx.AsyncClient(timeout=120) as client:
            response = await client.delete(url, headers=headers)
            if response.status_code != 404:
                response.raise_for_status()
