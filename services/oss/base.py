"""对象存储抽象层。

- `local`：默认实现，不启用直传，所有存储继续走本地磁盘（行为不变）；
- `aliyun`：阿里云 OSS，前端直传（POST 表单策略），服务端经内网 endpoint 读写。
"""

import abc
import asyncio
from collections.abc import AsyncIterator
import re
import shutil
from contextlib import AbstractAsyncContextManager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import httpx

from config import settings

OSS_STREAM_CHUNK_BYTES = 1024 * 1024
IMMUTABLE_MEDIA_CACHE_CONTROL = "public, max-age=2592000, immutable"
_IMMUTABLE_CACHE_PREFIXES = ("uploads/", "remake/", "resources/", "outputs/")


def default_cache_control_for_key(key: str, explicit: str | None = None) -> str | None:
    """为唯一文件名的不可变媒体对象默认补充 30 天浏览器与 CDN 缓存头。"""
    if explicit is not None:
        return explicit or None
    clean = (key or "").lstrip("/")
    if clean.startswith(_IMMUTABLE_CACHE_PREFIXES):
        return IMMUTABLE_MEDIA_CACHE_CONTROL
    return None


async def iter_file_chunks(
    source: Path,
    chunk_size: int = OSS_STREAM_CHUNK_BYTES,
) -> AsyncIterator[bytes]:
    """按固定分块异步流式读取本地文件，避免整文件读入 Python 内存或阻塞事件循环。"""
    stream = await asyncio.to_thread(source.open, "rb")
    try:
        while chunk := await asyncio.to_thread(stream.read, chunk_size):
            yield chunk
    finally:
        await asyncio.to_thread(stream.close)


def _copy_file_sync(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    if source.resolve() != destination.resolve():
        shutil.copyfile(source, destination)


def make_upload_key(team_id: int | None, filename: str) -> str:
    """生成对象 key：uploads/{team}/{年月日}/{uuid}-{安全文件名}。"""
    safe_name = re.sub(r"[^0-9A-Za-z._\-\u4e00-\u9fff]", "_", Path(filename).name)[:80] or "file"
    day = datetime.now(timezone.utc).strftime("%Y%m%d")
    return f"uploads/{team_id or 0}/{day}/{uuid4().hex[:12]}-{safe_name}"


class OSSProvider(abc.ABC):
    """对象存储提供方接口。"""

    name: str = ""

    @property
    def enabled(self) -> bool:
        return False

    def sign_form_upload(
        self, key: str, content_type: str, max_size: int
    ) -> dict:
        """签发浏览器直传所需信息：{url, fields}。"""
        raise NotImplementedError

    def public_url(self, key: str) -> str:
        raise NotImplementedError

    async def get_bytes(self, key: str) -> bytes:
        """服务端读取对象（应走内网 endpoint）。"""
        raise NotImplementedError

    async def put_bytes(
        self,
        key: str,
        data: bytes,
        content_type: str,
        *,
        cache_control: str | None = None,
    ) -> None:
        """服务端写入对象（应走内网 endpoint）。"""
        raise NotImplementedError

    async def download_to_file(self, key: str, destination: Path) -> None:
        """经服务端端点将对象下载到文件。

        默认实现兼容已有 Provider；云存储 Provider 应覆盖为流式实现，避免大媒体
        文件完整驻留内存。
        """
        data = await self.get_bytes(key)
        await asyncio.to_thread(destination.write_bytes, data)

    def open_download(self, key: str, *, byte_range: str | None = None) -> AbstractAsyncContextManager[httpx.Response]:
        """Stream an object and expose its HTTP range metadata to the caller."""
        raise NotImplementedError

    async def put_stream(
        self,
        key: str,
        stream: AsyncIterator[bytes],
        content_type: str,
        *,
        content_length: int | None = None,
        cache_control: str | None = None,
    ) -> None:
        """经服务端端点流式写入对象（避免大媒体整文件驻留内存）。"""
        raise NotImplementedError

    async def put_file(
        self,
        key: str,
        source: Path,
        content_type: str,
    ) -> None:
        """经服务端端点按文件流上传；优先走流式 `put_stream`，避免整文件 `read_bytes`。"""
        if type(self).put_stream is not OSSProvider.put_stream:
            size = await asyncio.to_thread(lambda: source.stat().st_size)
            await self.put_stream(key, iter_file_chunks(source), content_type, content_length=size)
            return
        if type(self).put_bytes is not OSSProvider.put_bytes:
            # 仅兼容只实现了 put_bytes 的轻量测试替身
            buffer = bytearray()
            async for chunk in iter_file_chunks(source):
                buffer.extend(chunk)
            await self.put_bytes(key, bytes(buffer), content_type)
            return
        raise NotImplementedError("OSSProvider subclasses must implement put_file or put_stream")

    async def delete(self, key: str) -> None:
        """删除未提交对象；云存储实现应覆盖。"""
        raise NotImplementedError

    def resolve_url(self, raw: str | None) -> str | None:
        """把持久化的媒体地址解析为可访问 URL。

        落库时只存 OSS 对象 key（以 ``uploads/`` 开头）或本地相对路径（以
        ``/media/`` 开头）；对外暴露时拼接公共读 URL：

        - 未启用 OSS（本地磁盘模式）：原样返回本地相对路径；
        - 已启用 OSS：对象 key 拼接公共读域名；完整 URL / 外部地址原样返回。
        """
        if not raw:
            return raw
        if self.enabled and raw.startswith(("uploads/", "remake/")):
            return self.public_url(raw)
        return raw

    async def resolve_download_url(self, raw: str | None, *, filename: str | None = None) -> str | None:
        del filename
        return self.resolve_url(raw)

    def normalize_media_ref(self, raw: str | None) -> str | None:
        """落库前把媒体地址统一为持久化引用（OSS 下为对象 key）。

        前端可能直接提交完整 URL（历史行为），这里统一在写入前降级为 key；
        本地模式保持原样。
        """
        if not raw:
            return raw
        if self.enabled:
            return self._normalize_aliyun_url(raw)
        return raw

    def _normalize_aliyun_url(self, raw: str) -> str:
        return raw


class LocalProvider(OSSProvider):
    """本地磁盘模式：不启用直传，按文件路径流式复制，不整文件载入内存。"""

    name = "local"

    def _local_path(self, key: str) -> Path:
        root = Path(settings.MEDIA_PATH).resolve()
        rel = key.removeprefix("/media/").lstrip("/")
        target = (root / rel).resolve()
        if not target.is_relative_to(root):
            raise ValueError(f"Invalid local media key: {key}")
        return target

    async def put_file(
        self,
        key: str,
        source: Path,
        content_type: str,
    ) -> None:
        del content_type
        target = self._local_path(key)
        await asyncio.to_thread(_copy_file_sync, source, target)

    async def put_stream(
        self,
        key: str,
        stream: AsyncIterator[bytes],
        content_type: str,
        *,
        content_length: int | None = None,
        cache_control: str | None = None,
    ) -> None:
        del content_type, content_length, cache_control
        target = self._local_path(key)
        await asyncio.to_thread(lambda: target.parent.mkdir(parents=True, exist_ok=True))
        handle = await asyncio.to_thread(target.open, "wb")
        try:
            async for chunk in stream:
                await asyncio.to_thread(handle.write, chunk)
        finally:
            await asyncio.to_thread(handle.close)

    async def download_to_file(self, key: str, destination: Path) -> None:
        source = self._local_path(key)
        await asyncio.to_thread(_copy_file_sync, source, destination)


class DynamicOSSProxy(OSSProvider):
    """热切换对象存储代理：使全项目通过 `from services.oss import oss` 持有的引用在系统设置变更后即时生效。"""

    def __init__(self, initial: OSSProvider) -> None:
        self._delegate: OSSProvider = initial
        self.studio_direct_enabled: bool = False
        self.direct_redirect_enabled: bool = bool(
            initial.enabled and getattr(settings, "MEDIA_DIRECT_REDIRECT_ENABLED", True)
        )

    def set_delegate(
        self,
        provider: OSSProvider,
        *,
        studio_direct: bool = False,
        direct_redirect: bool | None = None,
    ) -> None:
        self._delegate = provider
        self.studio_direct_enabled = bool(studio_direct and provider.enabled)
        if direct_redirect is None:
            self.direct_redirect_enabled = bool(studio_direct and provider.enabled)
        else:
            self.direct_redirect_enabled = bool(direct_redirect and provider.enabled)

    @property
    def delegate(self) -> OSSProvider:
        return self._delegate

    @property
    def name(self) -> str:  # type: ignore[override]
        return self._delegate.name

    @property
    def enabled(self) -> bool:
        return self._delegate.enabled

    def sign_form_upload(self, key: str, content_type: str, max_size: int, **kwargs) -> dict:
        if kwargs:
            try:
                return self._delegate.sign_form_upload(key, content_type, max_size, **kwargs)  # type: ignore[call-arg]
            except TypeError:
                pass
        return self._delegate.sign_form_upload(key, content_type, max_size)

    def public_url(self, key: str) -> str:
        return self._delegate.public_url(key)

    async def get_bytes(self, key: str) -> bytes:
        return await self._delegate.get_bytes(key)

    async def put_bytes(
        self,
        key: str,
        data: bytes,
        content_type: str,
        *,
        cache_control: str | None = None,
    ) -> None:
        await self._delegate.put_bytes(key, data, content_type, cache_control=cache_control)

    async def download_to_file(self, key: str, destination: Path) -> None:
        await self._delegate.download_to_file(key, destination)

    def open_download(self, key: str, *, byte_range: str | None = None) -> AbstractAsyncContextManager[httpx.Response]:
        return self._delegate.open_download(key, byte_range=byte_range)

    async def put_stream(
        self,
        key: str,
        stream: AsyncIterator[bytes],
        content_type: str,
        *,
        content_length: int | None = None,
        cache_control: str | None = None,
    ) -> None:
        await self._delegate.put_stream(
            key,
            stream,
            content_type,
            content_length=content_length,
            cache_control=cache_control,
        )

    async def put_file(self, key: str, source: Path, content_type: str) -> None:
        await self._delegate.put_file(key, source, content_type)

    async def delete(self, key: str) -> None:
        await self._delegate.delete(key)

    def resolve_url(self, raw: str | None) -> str | None:
        return self._delegate.resolve_url(raw)

    async def resolve_download_url(self, raw: str | None, *, filename: str | None = None) -> str | None:
        try:
            return await self._delegate.resolve_download_url(raw, filename=filename)
        except TypeError:
            return await self._delegate.resolve_download_url(raw)

    def normalize_media_ref(self, raw: str | None) -> str | None:
        return self._delegate.normalize_media_ref(raw)


def _build_provider() -> OSSProvider:
    provider_name = (settings.OSS_PROVIDER or "").strip().lower()
    if settings.DEPLOYMENT_ROLE != "studio":
        if provider_name == "aliyun":
            from services.oss.aliyun import AliyunProvider

            return AliyunProvider(
                bucket=settings.OSS_BUCKET,
                endpoint=settings.OSS_ENDPOINT,
                internal_endpoint=settings.OSS_INTERNAL_ENDPOINT or settings.OSS_ENDPOINT,
                public_base=settings.OSS_PUBLIC_BASE,
                access_key_id=settings.OSS_ACCESS_KEY_ID,
                access_key_secret=settings.OSS_ACCESS_KEY_SECRET,
                private_read=bool(getattr(settings, "OSS_PRIVATE_READ", False)),
                cdn_auth_enabled=bool(getattr(settings, "OSS_CDN_AUTH_ENABLED", False)),
                cdn_auth_key=str(getattr(settings, "OSS_CDN_AUTH_KEY", "") or ""),
                cdn_auth_ttl_seconds=int(getattr(settings, "OSS_CDN_AUTH_TTL_SECONDS", 14400) or 14400),
            )
        if provider_name in ("s3", "r2"):
            from services.oss.s3 import S3Provider

            provider = S3Provider(
                endpoint=settings.S3_ENDPOINT,
                bucket=settings.S3_BUCKET,
                access_key_id=settings.S3_ACCESS_KEY_ID,
                secret_access_key=settings.S3_SECRET_ACCESS_KEY,
                region=settings.S3_REGION or "auto",
                public_base=settings.S3_PUBLIC_BASE,
                force_path_style=bool(settings.S3_FORCE_PATH_STYLE),
            )
            return provider if provider.enabled else LocalProvider()
    return LocalProvider()


def build_provider_from_system_settings(raw: dict) -> OSSProvider:
    driver = str(raw.get("storage_driver") or "local").strip().lower()
    extra_oss_bases = tuple(
        item for item in (str(getattr(settings, "OSS_PUBLIC_BASE", "") or "").strip(),) if item
    )
    if driver == "aliyun_oss":
        from services.oss.aliyun import AliyunProvider

        oss_ep = str(raw.get("oss_endpoint") or "")
        oss_internal = str(raw.get("oss_internal_endpoint") or oss_ep)
        provider = AliyunProvider(
            bucket=str(raw.get("oss_bucket") or ""),
            endpoint=oss_ep,
            internal_endpoint=oss_internal,
            public_base=str(raw.get("oss_public_base_url") or ""),
            access_key_id=str(raw.get("oss_access_key_id") or ""),
            access_key_secret=str(raw.get("oss_access_key_secret") or ""),
            private_read=bool(raw.get("oss_private_read", False)),
            cdn_auth_enabled=bool(raw.get("oss_cdn_auth_enabled", False)),
            cdn_auth_key=str(raw.get("oss_cdn_auth_key") or ""),
            cdn_auth_ttl_seconds=int(raw.get("oss_cdn_auth_ttl_seconds") or 14400),
            extra_public_bases=extra_oss_bases,
        )
        return provider if provider.enabled else LocalProvider()

    if driver == "s3":
        from services.oss.s3 import S3Provider

        provider = S3Provider(
            endpoint=str(raw.get("s3_endpoint") or ""),
            bucket=str(raw.get("s3_bucket") or ""),
            access_key_id=str(raw.get("s3_access_key_id") or ""),
            secret_access_key=str(raw.get("s3_secret_access_key") or ""),
            region=str(raw.get("s3_region") or "auto"),
            public_base=str(raw.get("s3_public_base_url") or ""),
            prefix=str(raw.get("s3_prefix") or ""),
            force_path_style=bool(raw.get("s3_force_path_style")),
        )
        return provider if provider.enabled else LocalProvider()

    if driver == "hybrid":
        from services.oss.aliyun import AliyunProvider
        from services.oss.hybrid import HybridProvider
        from services.oss.s3 import S3Provider

        s3_prov = S3Provider(
            endpoint=str(raw.get("s3_endpoint") or ""),
            bucket=str(raw.get("s3_bucket") or ""),
            access_key_id=str(raw.get("s3_access_key_id") or ""),
            secret_access_key=str(raw.get("s3_secret_access_key") or ""),
            region=str(raw.get("s3_region") or "auto"),
            public_base=str(raw.get("s3_public_base_url") or ""),
            prefix=str(raw.get("s3_prefix") or ""),
            force_path_style=bool(raw.get("s3_force_path_style")),
        )
        oss_ep = str(raw.get("oss_endpoint") or "")
        oss_internal = str(raw.get("oss_internal_endpoint") or oss_ep)
        ali_prov = AliyunProvider(
            bucket=str(raw.get("oss_bucket") or ""),
            endpoint=oss_ep,
            internal_endpoint=oss_internal,
            public_base=str(raw.get("oss_public_base_url") or ""),
            access_key_id=str(raw.get("oss_access_key_id") or ""),
            access_key_secret=str(raw.get("oss_access_key_secret") or ""),
            private_read=bool(raw.get("oss_private_read", True)),
            cdn_auth_enabled=bool(raw.get("oss_cdn_auth_enabled", False)),
            cdn_auth_key=str(raw.get("oss_cdn_auth_key") or ""),
            cdn_auth_ttl_seconds=int(raw.get("oss_cdn_auth_ttl_seconds") or 14400),
            extra_public_bases=extra_oss_bases,
        )
        hybrid = HybridProvider(
            primary=s3_prov,
            temp_oss=ali_prov,
            large_threshold_mb=float(raw.get("hybrid_large_threshold_mb") or 10),
            temp_expire_days=int(raw.get("oss_temp_expire_days") or 2),
        )
        return hybrid if hybrid.enabled else LocalProvider()

    return LocalProvider()


oss: DynamicOSSProxy = DynamicOSSProxy(_build_provider())


def configure_oss_from_raw(raw: dict) -> OSSProvider:
    """根据系统设置动态切换对象存储驱动（local / aliyun_oss / s3 / hybrid）。"""
    driver = str(raw.get("storage_driver") or "local").strip().lower()
    provider = build_provider_from_system_settings(raw)
    cloud_active = driver in {"aliyun_oss", "s3", "hybrid"} and provider.enabled
    direct_redirect = cloud_active and bool(raw.get("media_direct_redirect_enabled", True))
    oss.set_delegate(provider, studio_direct=cloud_active, direct_redirect=direct_redirect)
    return provider


def should_keep_cat_media_local(is_cat_or_platform: bool = True) -> bool:
    """当系统设置显式启用云存储（aliyun_oss / s3 / hybrid）时，平台模型产物直存 OSS，不再强制留存本地磁盘。"""
    if not is_cat_or_platform:
        return False
    if oss.enabled and getattr(oss, "studio_direct_enabled", False) is True:
        return False
    return True


def resolve_media_url(raw: str | None) -> str | None:
    """对外暴露的媒体地址解析入口：落库存 key，读取时拼接公共读 URL。"""
    if (settings.DEPLOYMENT_ROLE == "studio" and not oss.enabled and raw
            and raw.startswith(("uploads/", "remake/")) and settings.OSS_BUCKET and settings.OSS_ENDPOINT):
        # Keep previously uploaded project references readable while all new originals stay local.
        base = settings.OSS_PUBLIC_BASE or f"https://{settings.OSS_BUCKET}.{settings.OSS_ENDPOINT}"
        return f"{base.rstrip('/')}/{raw}"
    return oss.resolve_url(raw)


async def resolve_verified_media_url(raw: str | None, *, filename: str | None = None) -> str | None:
    """支持混合双桶自动跨桶回退的异步媒体地址解析（用于下载跳转与跨桶自愈）。"""
    if not oss.enabled:
        return resolve_media_url(raw)
    return await oss.resolve_download_url(raw, filename=filename)


def normalize_media_url(raw: str | None) -> str | None:
    """落库前的媒体引用归一化入口：OSS 模式下把签名/完整 URL 降级为 key。

    供各 controller 在写库前统一调用，避免把有效期有限的签名 URL 持久化。
    """
    return oss.normalize_media_ref(raw)


def media_redirect_response(
    request,
    target_url: str,
    *,
    cache_control: str = "private, no-cache",
):
    """为云存储 / CDN 媒体返回跳转响应。

    - 当前端 `fetchFileBlob` 携带 `X-Direct-Media-Url: 1` 时，返回 JSON `{code: 0, data: {direct_url}}`，
      由前端发起不带任何自定义头（如 `X-Team-Id`）的简单跨域 GET，避免跨域 307 重定向保留自定义请求头触发存储桶 CORS 预检失败；
    - 其余 `<video>`、`<img>` 或浏览器直接访问继续返回标准 `307 RedirectResponse`。
    """
    from fastapi.responses import JSONResponse, RedirectResponse

    if request is not None and request.headers.get("x-direct-media-url") == "1":
        return JSONResponse(
            {"code": 0, "message": "ok", "data": {"direct_url": target_url}},
            headers={"Cache-Control": cache_control},
        )
    return RedirectResponse(target_url, status_code=307, headers={"Cache-Control": cache_control})
