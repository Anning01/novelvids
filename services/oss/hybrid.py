"""混合双层对象存储提供方（Cloudflare R2 / S3 免流量成品层 + 阿里云 OSS 国内大参考素材临时加速层）。

路由策略：
1. 生成的图片、成片、封面缩略图及 <= 阈值（默认 10MB）的常规文件 -> 走 `primary`（S3 / Cloudflare R2 + 自定义 CDN 域名），享受 ¥0 公网下行流量；
2. 大体积参考视频（如复刻原片 `remake/`、`oss-temp/` 或字节数 > `threshold_bytes` 的临时上传素材） -> 走 `temp_oss`（阿里云广州 OSS），保障国内大模型晚高峰极速拉取；
3. 读取与 URL 解析：按前缀与写入路由记录精准定位所属桶，并在服务端读取遇到 404 时自动跨桶兜底。
"""

from __future__ import annotations

import asyncio
from collections import OrderedDict
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
import json
import logging
from pathlib import Path
from tempfile import NamedTemporaryFile

import httpx

from services.oss.aliyun import AliyunProvider
from services.oss.base import OSSProvider
from services.oss.s3 import S3Provider

logger = logging.getLogger(__name__)

_TEMP_OSS_PREFIXES = ("remake/", "oss-temp/", "studio-temporary/")
_PERMANENT_PRIMARY_PREFIXES = ("outputs/", "resources/")
_PERMANENT_PRIMARY_SEGMENTS = ("/results/", "/merged/", "/exports/", "/posters/", "/subtitles/")
_MAX_ROUTED_KEY_CACHE = 4096
_DEFAULT_TEMP_KEYS_FILE = Path("data/hybrid_temp_keys.json")


def _is_permanent_primary_key(key: str) -> bool:
    """正式成片、合并剧集、字幕与封面衍生图必须永久写入 primary（R2/CDN），不得因体积分流至 2 天过期的 temp_oss。"""
    clean = key.lstrip("/")
    if clean.startswith(_PERMANENT_PRIMARY_PREFIXES):
        return True
    normalized = "/" + clean
    return any(seg in normalized for seg in _PERMANENT_PRIMARY_SEGMENTS)


class HybridProvider(OSSProvider):
    name = "hybrid"

    def __init__(
        self,
        *,
        primary: S3Provider,
        temp_oss: AliyunProvider,
        large_threshold_mb: int | float = 10,
        temp_expire_days: int = 2,
        registry_path: Path | None = _DEFAULT_TEMP_KEYS_FILE,
    ) -> None:
        self.primary = primary
        self.temp_oss = temp_oss
        mb = max(1.0, float(large_threshold_mb or 10))
        self.large_threshold_mb = mb
        self.threshold_bytes = int(mb * 1024 * 1024)
        self.temp_expire_days = max(1, int(temp_expire_days or 2))
        self._registry_path = registry_path
        self._temp_keys: OrderedDict[str, bool] = OrderedDict()
        self._load_persisted_temp_keys()

    @property
    def enabled(self) -> bool:
        return self.primary.enabled or self.temp_oss.enabled

    def _load_persisted_temp_keys(self) -> None:
        if not self._registry_path or not self._registry_path.is_file():
            return
        try:
            items = json.loads(self._registry_path.read_text(encoding="utf-8"))
            if isinstance(items, list):
                for item in items[-_MAX_ROUTED_KEY_CACHE:]:
                    if isinstance(item, str) and item:
                        self._temp_keys[item] = True
        except Exception:
            logger.debug("Failed to read hybrid temp keys registry", exc_info=True)

    def _persist_temp_keys(self) -> None:
        if not self._registry_path:
            return
        try:
            self._registry_path.parent.mkdir(parents=True, exist_ok=True)
            payload = json.dumps(list(self._temp_keys.keys()), ensure_ascii=False)
            with NamedTemporaryFile(
                "w",
                encoding="utf-8",
                dir=self._registry_path.parent,
                prefix=".hybrid-keys-",
                delete=False,
            ) as tmp:
                tmp.write(payload)
                tmp_path = Path(tmp.name)
            tmp_path.replace(self._registry_path)
        except Exception:
            logger.debug("Failed to persist hybrid temp keys registry", exc_info=True)

    def _mark_temp_key(self, key: str) -> None:
        already_last = key in self._temp_keys
        self._temp_keys[key] = True
        self._temp_keys.move_to_end(key)
        while len(self._temp_keys) > _MAX_ROUTED_KEY_CACHE:
            self._temp_keys.popitem(last=False)
            already_last = False
        if not already_last:
            self._persist_temp_keys()

    def _should_use_temp_oss(self, key: str, size_bytes: int | None = None) -> bool:
        if not self.temp_oss.enabled:
            return False
        if not self.primary.enabled:
            return True
        if key in self._temp_keys or key.startswith(_TEMP_OSS_PREFIXES):
            return True
        if _is_permanent_primary_key(key):
            return False
        if size_bytes is not None and size_bytes > self.threshold_bytes:
            return True
        return False

    def _owner_for_key(self, key: str) -> OSSProvider:
        if self._should_use_temp_oss(key):
            return self.temp_oss
        return self.primary if self.primary.enabled else self.temp_oss

    def _fallback_for(self, chosen: OSSProvider) -> OSSProvider | None:
        other = self.temp_oss if chosen is self.primary else self.primary
        return other if other.enabled else None

    def public_url(self, key: str) -> str:
        return self._owner_for_key(key).public_url(key)

    def resolve_url(self, raw: str | None) -> str | None:
        if not raw:
            return raw
        if raw.startswith(("http://", "https://", "/media/")):
            return raw
        owner = self._owner_for_key(raw)
        return owner.resolve_url(raw)

    async def resolve_download_url(self, raw: str | None, *, filename: str | None = None) -> str | None:
        """解析下载或播放地址；若主桶 404 且文件实际位于临时加速桶，自动跨桶回退并持久化路由记录。"""
        if not raw:
            return raw
        if raw.startswith("/media/"):
            return raw
        norm = self.normalize_media_ref(raw) or raw
        if norm.startswith(("http://", "https://")):
            return norm
        owner = self._owner_for_key(norm)
        fallback = self._fallback_for(owner)
        if fallback is not None and owner is self.primary:
            try:
                async with self.primary.open_download(norm, byte_range="bytes=0-0") as resp:
                    if resp.status_code == 404:
                        async with fallback.open_download(norm, byte_range="bytes=0-0") as fb_resp:
                            if fb_resp.status_code < 400:
                                self._mark_temp_key(norm)
                                return await fallback.resolve_download_url(norm, filename=filename)
            except Exception:
                logger.debug("Hybrid resolve_download_url probe skipped for %s", norm, exc_info=True)
        return await owner.resolve_download_url(norm, filename=filename)

    def normalize_media_ref(self, raw: str | None) -> str | None:
        if not raw:
            return raw
        norm = self.primary.normalize_media_ref(raw) if self.primary.enabled else raw
        if norm == raw and self.temp_oss.enabled:
            norm_temp = self.temp_oss.normalize_media_ref(raw)
            if norm_temp != raw and norm_temp:
                self._mark_temp_key(norm_temp)
                return norm_temp
        return norm

    def sign_form_upload(
        self,
        key: str,
        content_type: str = "application/octet-stream",
        max_size: int = 200 * 1024 * 1024,
        *,
        size_bytes: int | None = None,
    ) -> dict:
        if self._should_use_temp_oss(key, size_bytes=size_bytes):
            self._mark_temp_key(key)
            return self.temp_oss.sign_form_upload(key, content_type, max_size)
        target = self.primary if self.primary.enabled else self.temp_oss
        return target.sign_form_upload(key, content_type, max_size)

    async def get_bytes(self, key: str) -> bytes:
        owner = self._owner_for_key(key)
        try:
            return await owner.get_bytes(key)
        except httpx.HTTPStatusError as exc:
            fallback = self._fallback_for(owner)
            if exc.response.status_code == 404 and fallback is not None:
                data = await fallback.get_bytes(key)
                if fallback is self.temp_oss:
                    self._mark_temp_key(key)
                return data
            raise

    @asynccontextmanager
    async def open_download(self, key: str, *, byte_range: str | None = None):
        owner = self._owner_for_key(key)
        fallback = self._fallback_for(owner)
        async with owner.open_download(key, byte_range=byte_range) as response:
            if response.status_code == 404 and fallback is not None:
                async with fallback.open_download(key, byte_range=byte_range) as fb_resp:
                    if fb_resp.status_code < 400 and fallback is self.temp_oss:
                        self._mark_temp_key(key)
                    yield fb_resp
                    return
            yield response

    async def download_to_file(self, key: str, destination: Path) -> None:
        owner = self._owner_for_key(key)
        try:
            await owner.download_to_file(key, destination)
        except httpx.HTTPStatusError as exc:
            fallback = self._fallback_for(owner)
            if exc.response.status_code == 404 and fallback is not None:
                await fallback.download_to_file(key, destination)
                if fallback is self.temp_oss:
                    self._mark_temp_key(key)
                return
            raise

    async def put_bytes(
        self,
        key: str,
        data: bytes,
        content_type: str,
        *,
        cache_control: str | None = None,
    ) -> None:
        if self._should_use_temp_oss(key, size_bytes=len(data)):
            self._mark_temp_key(key)
            await self.temp_oss.put_bytes(key, data, content_type, cache_control=cache_control)
            return
        target = self.primary if self.primary.enabled else self.temp_oss
        await target.put_bytes(key, data, content_type, cache_control=cache_control)

    async def put_stream(
        self,
        key: str,
        stream: AsyncIterator[bytes],
        content_type: str,
        *,
        content_length: int | None = None,
        cache_control: str | None = None,
    ) -> None:
        if self._should_use_temp_oss(key, size_bytes=content_length):
            self._mark_temp_key(key)
            await self.temp_oss.put_stream(
                key,
                stream,
                content_type,
                content_length=content_length,
                cache_control=cache_control,
            )
            return
        target = self.primary if self.primary.enabled else self.temp_oss
        await target.put_stream(
            key,
            stream,
            content_type,
            content_length=content_length,
            cache_control=cache_control,
        )

    async def put_file(
        self,
        key: str,
        source: Path,
        content_type: str,
    ) -> None:
        size = await asyncio.to_thread(lambda: source.stat().st_size)
        if self._should_use_temp_oss(key, size_bytes=size):
            self._mark_temp_key(key)
            await self.temp_oss.put_file(key, source, content_type)
            return
        target = self.primary if self.primary.enabled else self.temp_oss
        await target.put_file(key, source, content_type)

    async def delete(self, key: str) -> None:
        owner = self._owner_for_key(key)
        await owner.delete(key)
        if self._temp_keys.pop(key, None) is not None:
            self._persist_temp_keys()
