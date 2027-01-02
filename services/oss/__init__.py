"""对象存储入口：`oss` 为按配置构建的单例。"""
from services.oss.base import (
    LocalProvider,
    OSSProvider,
    make_upload_key,
    media_redirect_response,
    normalize_media_url,
    oss,
    resolve_media_url,
    resolve_verified_media_url,
    should_keep_cat_media_local,
)

__all__ = [
    "LocalProvider",
    "OSSProvider",
    "make_upload_key",
    "media_redirect_response",
    "normalize_media_url",
    "oss",
    "resolve_media_url",
    "resolve_verified_media_url",
    "should_keep_cat_media_local",
]
