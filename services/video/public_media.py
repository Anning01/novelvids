"""Resolve local video references through the application's object storage."""

from __future__ import annotations

import base64
import binascii
import mimetypes
from dataclasses import replace
from pathlib import Path

from pydantic import AnyHttpUrl, TypeAdapter, ValidationError

from config import settings
from services.oss import make_upload_key, oss
from services.video.base import VideoProviderError
from services.video.content import PreparedVideoContent
from utils.image_protocol import is_cat_media_model
from utils.messages import localized_message


_HTTP_URL = TypeAdapter(AnyHttpUrl)


def public_media_url(value: str) -> str:
    try:
        parsed = _HTTP_URL.validate_python(value)
        if parsed.username or parsed.password:
            raise ValueError
    except (ValidationError, ValueError):
        raise VideoProviderError(localized_message('参考素材需要可访问的公网 HTTP(S) 地址')) from None
    return value


class PublicMediaResolver:
    """Upload local inputs once per request; never send Base64 to the video API."""

    def __init__(self, *, team_id: int | None, model_config=None):
        self.model_config = model_config
        self.team_id = team_id
        self._resolved: dict[str, str] = {}
        self._studio = None

    async def resolve(self, source: str) -> str:
        if source in self._resolved:
            return self._resolved[source]
        if oss.enabled and source.startswith(("uploads/", "remake/", "resources/", "oss-temp/")):
            resolved_oss = oss.resolve_url(source)
            if resolved_oss and resolved_oss != source:
                source = resolved_oss
        local = source.startswith(("data:", "/media/"))
        platform = is_cat_media_model(self.model_config)
        if platform or (self.model_config is None and local):
            from services.oss.studio_client import studio_client
            if self._studio is None:
                self._studio = studio_client(self.team_id, base_url=getattr(self.model_config, "base_url", None),
                                             api_key=getattr(self.model_config, "api_key", None))
            if self._studio is not None:
                url = await self._studio.resolve(source)
                self._resolved[source] = url
                return url
            if platform:
                raise VideoProviderError(localized_message('本地猫影的平台密钥尚未配置'))
        if not local:
            return public_media_url(source)
        if not oss.enabled:
            raise VideoProviderError(localized_message('当前视频接口需要公网参考素材，请配置对象存储或使用公网 URL'))
        if source.startswith("data:"):
            header, separator, encoded = source.partition(",")
            content_type = header[5:].split(";", 1)[0]
            if not separator or not header.endswith(";base64") or not content_type.startswith(("image/", "audio/", "video/")):
                raise VideoProviderError(localized_message('参考素材编码无效'))
            try:
                content = base64.b64decode(encoded, validate=True)
            except (ValueError, binascii.Error):
                raise VideoProviderError(localized_message('参考素材编码无效')) from None
            if not content:
                raise VideoProviderError(localized_message('参考素材内容为空'))
            suffix = mimetypes.guess_extension(content_type) or ".bin"
            key = make_upload_key(self.team_id, f"reference{suffix}")
            try:
                await oss.put_bytes(key, content, content_type)
            except Exception:
                raise VideoProviderError(localized_message('参考素材上传失败，请检查对象存储配置')) from None
        else:
            root = Path(settings.MEDIA_PATH).resolve()
            path = (root / source.removeprefix("/media/")).resolve()
            if root not in path.parents or not path.is_file():
                raise VideoProviderError(localized_message('本地参考素材不存在'))
            key = make_upload_key(self.team_id, path.name)
            try:
                await oss.put_file(key, path, mimetypes.guess_type(path.name)[0] or "application/octet-stream")
            except Exception:
                raise VideoProviderError(localized_message('参考素材上传失败，请检查对象存储配置')) from None
        url = public_media_url(oss.public_url(key))
        self._resolved[source] = url
        return url


async def native_video_content(config, team_id, prepared: PreparedVideoContent) -> PreparedVideoContent:
    """Native video protocols also run against CAT with a manually configured platform key."""
    from services.oss.studio_client import StudioMediaClient
    media = prepared.items[1:]
    if not is_cat_media_model(config):
        if any(StudioMediaClient.private_ref(item[item["type"]]["url"]) for item in media):
            raise VideoProviderError("CAT 素材引用仅可用于 CAT 模型")
        return prepared
    resolver = PublicMediaResolver(team_id=team_id, model_config=config)
    items = [prepared.items[0]]
    for item in media:
        kind = item["type"]
        url = await resolver.resolve(item[kind]["url"])
        items.append({**item, kind: {**item[kind], "url": url}})
    return replace(prepared, items=items)
