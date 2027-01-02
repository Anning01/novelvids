"""阿里云 OSS 提供方：零新增依赖，标准库实现 OSS V1 签名。

- 前端直传：POST 表单策略（policy base64 + HMAC-SHA1 签名）
- 服务端读写：Authorization 头签名（V1），默认走内网 endpoint 省流量
- 公网访问：Bucket 为公共读，直接拼接公共 URL，不做查询串签名
"""

import base64
import asyncio
from collections.abc import AsyncIterator
import hashlib
import hmac
import time
from contextlib import asynccontextmanager
from email.utils import formatdate
from pathlib import Path
from urllib.parse import quote, unquote

import httpx

from services.oss.base import IMMUTABLE_MEDIA_CACHE_CONTROL, OSSProvider, default_cache_control_for_key, iter_file_chunks

_MAX_DIRECT_UPLOAD = 5 * 1024 * 1024 * 1024  # 直传策略默认上限 5GB
_KNOWN_OBJECT_PREFIXES = ("uploads/", "remake/", "resources/", "outputs/", "oss-temp/")


def _strip_endpoint_scheme(ep: str) -> str:
    cleaned = (ep or "").strip().rstrip("/")
    if cleaned.startswith("https://"):
        cleaned = cleaned[len("https://") :]
    elif cleaned.startswith("http://"):
        cleaned = cleaned[len("http://") :]
    return cleaned.rstrip("/")


def _normalize_public_base(raw: str) -> str:
    cleaned = (raw or "").strip().rstrip("/")
    if cleaned and not cleaned.startswith(("http://", "https://")):
        cleaned = "https://" + cleaned
    return cleaned


def _encode_object_path(clean_key: str) -> str:
    return "/".join(quote(seg, safe="-_.~") for seg in clean_key.split("/"))


def _content_disposition_value(filename: str) -> str:
    safe_ascii = "".join(ch if (32 <= ord(ch) < 127 and ch not in {'"', "\\", ";"}) else "_" for ch in filename).strip() or "download"
    encoded = quote(filename, safe="")
    if safe_ascii == filename:
        return f'attachment; filename="{safe_ascii}"'
    return f"attachment; filename=\"{safe_ascii}\"; filename*=UTF-8''{encoded}"


class AliyunProvider(OSSProvider):
    name = "aliyun"

    def __init__(
        self,
        *,
        bucket: str,
        endpoint: str,
        internal_endpoint: str,
        public_base: str,
        access_key_id: str,
        access_key_secret: str,
        private_read: bool = False,
        cdn_auth_enabled: bool = False,
        cdn_auth_key: str = "",
        cdn_auth_ttl_seconds: int = 14400,
        extra_public_bases: tuple[str, ...] = (),
    ):
        self.bucket = (bucket or "").strip()
        self.endpoint = _strip_endpoint_scheme(endpoint)
        self.internal_endpoint = _strip_endpoint_scheme(internal_endpoint) or self.endpoint
        self.public_base = _normalize_public_base(public_base)
        self.access_key_id = (access_key_id or "").strip()
        self.access_key_secret = (access_key_secret or "").strip()
        self.private_read = bool(private_read)
        self.cdn_auth_enabled = bool(cdn_auth_enabled)
        self.cdn_auth_key = (cdn_auth_key or "").strip()
        self.cdn_auth_ttl_seconds = max(60, min(int(cdn_auth_ttl_seconds or 14400), 604800))
        self.extra_public_bases = tuple(
            norm for item in extra_public_bases if (norm := _normalize_public_base(item))
        )

    @property
    def enabled(self) -> bool:
        return bool(
            self.bucket
            and self.endpoint
            and self.access_key_id
            and self.access_key_secret
        )

    @property
    def uses_cdn_auth(self) -> bool:
        return bool(self.cdn_auth_enabled and self.cdn_auth_key and self.public_base)

    def _aligned_expiry(self, expires_seconds: int | None = None) -> int:
        ttl = max(60, int(expires_seconds or self.cdn_auth_ttl_seconds or 14400))
        now_ts = int(time.time())
        if ttl >= 300:
            window = min(1800, max(60, ttl // 4))
            now_ts = (now_ts // window) * window
        return now_ts + ttl

    def sign_cdn_url(self, key: str, expires_seconds: int | None = None) -> str:
        """按阿里云 CDN URL 鉴权（A 方式）生成边缘校验地址：`?auth_key=timestamp-rand-uid-md5hash`。

        CDN 边缘校验通过后自动剥离 `auth_key` 回源并共享同一份边缘缓存，不暴露 OSS AccessKey。
        """
        clean_key = key.lstrip("/")
        encoded_path = _encode_object_path(clean_key)
        uri = f"/{encoded_path}"
        exp = self._aligned_expiry(expires_seconds)
        rand = "0"
        uid = "0"
        raw_to_hash = f"{uri}-{exp}-{rand}-{uid}-{self.cdn_auth_key}"
        md5_hex = hashlib.md5(raw_to_hash.encode("utf-8")).hexdigest()
        base = self.public_base or f"https://{self.bucket}.{self.endpoint}"
        return f"{base}{uri}?auth_key={exp}-{rand}-{uid}-{md5_hex}"

    # ---- 公网访问地址（支持公共读 / CDN A 方式鉴权 / 私有 OSS V1 签名） ----

    def sign_get_url(
        self,
        key: str,
        expires_seconds: int | None = None,
        *,
        response_content_disposition: str | None = None,
    ) -> str:
        """生成带有效期的读取地址（优先走已配置的 CDN A 方式鉴权，否则走 OSS V1 查询串签名）。

        对长有效期读取地址按时间窗口对齐过期时间戳，使同一窗口内轮询返回完全相同的 URL，
        避免前端 `<video>` / `<img>` 因签名每秒变化而重载重播或破坏浏览器缓存。
        """
        clean_key = key.lstrip("/")
        if self.uses_cdn_auth:
            return self.sign_cdn_url(clean_key, expires_seconds=expires_seconds)

        exp = self._aligned_expiry(expires_seconds or 14400)
        resource = f"/{self.bucket}/{clean_key}"
        if response_content_disposition:
            resource = f"{resource}?response-content-disposition={response_content_disposition}"
        string_to_sign = f"GET\n\n\n{exp}\n{resource}"
        signature = _hmac_sign(self.access_key_secret, string_to_sign)
        encoded_path = _encode_object_path(clean_key)
        base = self.public_base or f"https://{self.bucket}.{self.endpoint}"
        qs = (
            f"OSSAccessKeyId={quote(self.access_key_id, safe='')}"
            f"&Expires={exp}"
            f"&Signature={quote(signature, safe='')}"
        )
        if response_content_disposition:
            qs = f"{qs}&response-content-disposition={quote(response_content_disposition, safe='')}"
        return f"{base}/{encoded_path}?{qs}"

    def public_url(self, key: str) -> str:
        clean_key = key.lstrip("/")
        if self.uses_cdn_auth:
            return self.sign_cdn_url(clean_key)
        if self.private_read and self.enabled:
            return self.sign_get_url(clean_key)
        base = self.public_base or f"https://{self.bucket}.{self.endpoint}"
        return f"{base}/{_encode_object_path(clean_key)}"

    def resolve_url(self, raw: str | None) -> str | None:
        """把持久化的媒体地址解析为可访问 URL。

        落库时只存 OSS 对象 key（以 ``uploads/`` 等开头）或完整 URL：
        - 裸 key：拼接公共读 / CDN / 鉴权域名；
        - 历史指向本桶源站或旧域名的完整 URL：先归一为 key 再统一按当前 `public_base` 解析；
        - 其他外部地址 / 本地路径：原样返回。
        """
        if not raw:
            return raw
        if raw.startswith(_KNOWN_OBJECT_PREFIXES):
            return self.public_url(raw)
        if raw.startswith(("http://", "https://")):
            normalized = self._normalize_aliyun_url(raw)
            if normalized != raw and normalized.startswith(_KNOWN_OBJECT_PREFIXES):
                return self.public_url(normalized)
        return raw

    async def resolve_download_url(self, raw: str | None, *, filename: str | None = None) -> str | None:
        if not raw:
            return raw
        normalized = self._normalize_aliyun_url(raw) if raw.startswith(("http://", "https://")) else raw
        if normalized.startswith(_KNOWN_OBJECT_PREFIXES):
            if filename and self.private_read and not self.uses_cdn_auth and self.enabled:
                return self.sign_get_url(
                    normalized,
                    response_content_disposition=_content_disposition_value(filename),
                )
            return self.public_url(normalized)
        return raw

    def _normalize_aliyun_url(self, raw: str) -> str:
        """把指向本桶或已配置 CDN 域名的完整 URL 降级为对象 key（去掉 query 与域名前缀）。"""
        if raw.startswith(_KNOWN_OBJECT_PREFIXES):
            return raw
        if raw.startswith("http://") or raw.startswith("https://"):
            for base in self._public_bases():
                if raw.startswith(base + "/"):
                    key, _ = _split_query(raw[len(base) + 1 :])
                    decoded_key = unquote(key)
                    if decoded_key.startswith(_KNOWN_OBJECT_PREFIXES):
                        return decoded_key
        return raw

    def _public_bases(self) -> list[str]:
        """本桶对外可能的公网基地址（同时识别当前 CDN 域名与历史源站域名）。"""
        bases: list[str] = []
        if self.public_base:
            bases.append(self.public_base)
        bases.extend(self.extra_public_bases)
        if self.bucket and self.endpoint:
            bases.append(f"https://{self.bucket}.{self.endpoint}")
            bases.append(f"http://{self.bucket}.{self.endpoint}")
        if self.bucket and self.internal_endpoint:
            bases.append(f"https://{self.bucket}.{self.internal_endpoint}")
            bases.append(f"http://{self.bucket}.{self.internal_endpoint}")
        # 去重并保持顺序
        seen: set[str] = set()
        result: list[str] = []
        for item in bases:
            if item and item not in seen:
                seen.add(item)
                result.append(item)
        return result

    # ---- 前端直传：POST 表单策略 ----

    def sign_form_upload(
        self,
        key: str,
        content_type: str = "application/octet-stream",
        max_size: int = _MAX_DIRECT_UPLOAD,
    ) -> dict:
        policy = {
            "expiration": _iso_expiration(),
            "conditions": [
                {"bucket": self.bucket},
                {"key": key},
                {"Content-Type": content_type},
                ["content-length-range", 1, max_size],
            ],
        }
        policy_b64 = base64.b64encode(
            _json_bytes(policy)
        ).decode("ascii")
        signature = _hmac_sign(self.access_key_secret, policy_b64)
        return {
            # 直传必须使用 Bucket 虚拟主机域名（路径式已不再支持，POST 到
            # https://{bucket}.{endpoint}），CNAME 域名不支持 POST 表单上传。
            "url": f"https://{self.bucket}.{self.endpoint}",
            "fields": {
                "OSSAccessKeyId": self.access_key_id,
                "policy": policy_b64,
                "signature": signature,
                "key": key,
                "Content-Type": content_type,
            },
        }

    # ---- 服务端读写（内网） ----

    def _authorization(self, method: str, key: str, content_type: str = "") -> str:
        date = formatdate(usegmt=True)
        string_to_sign = (
            f"{method}\n\n{content_type}\n{date}\n/{self.bucket}/{key}"
        )
        signature = _hmac_sign(self.access_key_secret, string_to_sign)
        return date, f"OSS {self.access_key_id}:{signature}"

    def _internal_url(self, key: str) -> str:
        # 内网 endpoint 同样使用 Bucket 虚拟主机域名：
        # https://{bucket}.{internal_endpoint}/{key}
        return f"https://{self.bucket}.{self.internal_endpoint}/{key}"

    async def get_bytes(self, key: str) -> bytes:
        date, authorization = self._authorization("GET", key)
        async with httpx.AsyncClient(timeout=120) as client:
            response = await client.get(
                self._internal_url(key),
                headers={"Date": date, "Authorization": authorization},
            )
            response.raise_for_status()
            return response.content

    @asynccontextmanager
    async def open_download(self, key: str, *, byte_range: str | None = None):
        date, authorization = self._authorization("GET", key)
        headers = {"Date": date, "Authorization": authorization, "Accept-Encoding": "identity"}
        if byte_range:
            headers["Range"] = byte_range
        async with httpx.AsyncClient(timeout=120) as client:
            async with client.stream("GET", self._internal_url(key), headers=headers) as response:
                yield response

    async def download_to_file(self, key: str, destination: Path) -> None:
        """使用 OSS 内网 endpoint 流式下载对象。"""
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
        date, authorization = self._authorization("PUT", key, content_type)
        headers = {
            "Date": date,
            "Authorization": authorization,
            "Content-Type": content_type,
        }
        effective_cc = default_cache_control_for_key(key, cache_control)
        if effective_cc:
            headers["Cache-Control"] = effective_cc
        async with httpx.AsyncClient(timeout=300) as client:
            response = await client.put(
                self._internal_url(key),
                content=data,
                headers=headers,
            )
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
        date, authorization = self._authorization("PUT", key, content_type)
        headers: dict[str, str] = {
            "Date": date,
            "Authorization": authorization,
            "Content-Type": content_type,
        }
        if content_length is not None:
            headers["Content-Length"] = str(content_length)
        effective_cc = default_cache_control_for_key(key, cache_control)
        if effective_cc:
            headers["Cache-Control"] = effective_cc
        async with httpx.AsyncClient(timeout=300) as client:
            response = await client.put(
                self._internal_url(key),
                content=stream,
                headers=headers,
            )
            response.raise_for_status()

    async def put_file(
        self,
        key: str,
        source: Path,
        content_type: str,
    ) -> None:
        """使用 OSS 内网 endpoint 流式上传文件。"""
        size = await asyncio.to_thread(lambda: source.stat().st_size)
        await self.put_stream(key, iter_file_chunks(source), content_type, content_length=size)

    async def delete(self, key: str) -> None:
        """删除未绑定项目的暂存对象。"""
        date, authorization = self._authorization("DELETE", key)
        async with httpx.AsyncClient(timeout=120) as client:
            response = await client.delete(
                self._internal_url(key),
                headers={"Date": date, "Authorization": authorization},
            )
            response.raise_for_status()


def _iso_expiration() -> str:
    from datetime import datetime, timedelta, timezone

    return (
        datetime.now(timezone.utc) + timedelta(minutes=15)
    ).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def _json_bytes(payload: dict) -> bytes:
    import json

    return json.dumps(payload, separators=(",", ":")).encode("utf-8")


def _split_query(path_and_query: str) -> tuple[str, str]:
    """把 "path?query" 拆成 (path, query)；无 query 时返回 ("",)。"""
    if "?" not in path_and_query:
        return path_and_query, ""
    path, query = path_and_query.split("?", 1)
    return path, query


def _hmac_sign(secret: str, message: str) -> str:
    digest = hmac.new(
        secret.encode("utf-8"), message.encode("utf-8"), hashlib.sha1
    ).digest()
    return base64.b64encode(digest).decode("ascii")
