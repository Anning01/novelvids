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
from urllib.parse import quote

import httpx

from services.oss.base import OSSProvider, iter_file_chunks

_MAX_DIRECT_UPLOAD = 5 * 1024 * 1024 * 1024  # 直传策略默认上限 5GB


def _strip_endpoint_scheme(ep: str) -> str:
    cleaned = (ep or "").strip().rstrip("/")
    if cleaned.startswith("https://"):
        cleaned = cleaned[len("https://") :]
    elif cleaned.startswith("http://"):
        cleaned = cleaned[len("http://") :]
    return cleaned.rstrip("/")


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
    ):
        self.bucket = (bucket or "").strip()
        self.endpoint = _strip_endpoint_scheme(endpoint)
        self.internal_endpoint = _strip_endpoint_scheme(internal_endpoint) or self.endpoint
        raw_pub = (public_base or "").strip().rstrip("/")
        if raw_pub and not raw_pub.startswith(("http://", "https://")):
            raw_pub = "https://" + raw_pub
        self.public_base = raw_pub
        self.access_key_id = (access_key_id or "").strip()
        self.access_key_secret = (access_key_secret or "").strip()
        self.private_read = bool(private_read)

    @property
    def enabled(self) -> bool:
        return bool(
            self.bucket
            and self.endpoint
            and self.access_key_id
            and self.access_key_secret
        )

    # ---- 公网访问地址（Bucket 为公共读，不签名） ----

    def sign_get_url(self, key: str, expires_seconds: int = 14400) -> str:
        """为私有阿里云 OSS 桶生成带有效期的 V1 签名读取地址（防止公共读盗刷流量）。

        对长有效期读取地址按时间窗口对齐过期时间戳，使同一窗口内轮询返回完全相同的 URL，
        避免前端 `<video>` / `<img>` 因签名每秒变化而重载重播或破坏浏览器缓存。
        """
        clean_key = key.lstrip("/")
        ttl = max(60, int(expires_seconds))
        now_ts = int(time.time())
        if ttl >= 300:
            window = min(1800, max(60, ttl // 4))
            now_ts = (now_ts // window) * window
        exp = now_ts + ttl
        string_to_sign = f"GET\n\n\n{exp}\n/{self.bucket}/{clean_key}"
        signature = _hmac_sign(self.access_key_secret, string_to_sign)
        encoded_path = "/".join(quote(seg, safe="-_.~") for seg in clean_key.split("/"))
        base = f"https://{self.bucket}.{self.endpoint}"
        qs = (
            f"OSSAccessKeyId={quote(self.access_key_id, safe='')}"
            f"&Expires={exp}"
            f"&Signature={quote(signature, safe='')}"
        )
        return f"{base}/{encoded_path}?{qs}"

    def public_url(self, key: str) -> str:
        if self.private_read and self.enabled:
            return self.sign_get_url(key)
        base = self.public_base or f"https://{self.bucket}.{self.endpoint}"
        return f"{base}/{key}"

    def resolve_url(self, raw: str | None) -> str | None:
        """把持久化的媒体地址解析为可访问 URL（公共读，无需签名）。

        落库时只存 OSS 对象 key（以 ``uploads/`` 开头）或完整 URL：
        - 裸 key：拼接公共读域名；
        - 完整 URL / 外部地址 / 本地路径：原样返回。
        """
        if not raw:
            return raw
        if raw.startswith(("uploads/", "remake/", "resources/", "oss-temp/")):
            return self.public_url(raw)
        return raw

    def _normalize_aliyun_url(self, raw: str) -> str:
        """把指向本桶的完整 URL 降级为对象 key（去掉 query 与域名前缀）。"""
        if raw.startswith(("uploads/", "remake/", "resources/", "oss-temp/")):
            return raw
        if raw.startswith("http://") or raw.startswith("https://"):
            for base in self._public_bases():
                if raw.startswith(base + "/"):
                    key, _ = _split_query(raw[len(base) + 1 :])
                    if key.startswith(("uploads/", "remake/", "resources/", "oss-temp/")):
                        return key
        return raw

    def _public_bases(self) -> list[str]:
        """本桶对外可能的公网基地址（用于识别完整 URL 是否指向本桶）。"""
        bases: list[str] = []
        if self.public_base:
            bases.append(self.public_base)
        bases.append(f"https://{self.bucket}.{self.endpoint}")
        bases.append(f"http://{self.bucket}.{self.endpoint}")
        # 去重并保持顺序
        seen: set[str] = set()
        result: list[str] = []
        for item in bases:
            if item not in seen:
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
        if cache_control:
            headers["Cache-Control"] = cache_control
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
        if cache_control:
            headers["Cache-Control"] = cache_control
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
