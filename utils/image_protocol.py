import re
from enum import StrEnum
from urllib.parse import urlsplit


class ImageApiProtocol(StrEnum):
    """Supported model API protocols."""

    openai_compatible = "openai_compatible"
    openrouter_compatible = "openrouter_compatible"
    volcengine_ark = "volcengine_ark"
    novelvids = "novelvids"
    unified_video = "unified_video"
    minimax = "minimax"
    autodl = "autodl"
    dashscope = "dashscope"
    volcengine_mediakit = "volcengine_mediakit"
    volcengine_openspeech = "volcengine_openspeech"
    mimo_voice_design = "mimo_voice_design"


def cat_api_root(base_url: str) -> str:
    """Find the versioned CAT root for a catalog base or native operation URL."""
    parts = urlsplit(base_url)
    path = parts.path.rstrip("/")
    # A CAT endpoint can include a reverse-proxy prefix before /v1.
    if not path.endswith("/v1"):
        mount = re.split(r"/(?:api/v[13]|v[12])(?:/|$)", path, maxsplit=1)[0]
        path = mount + "/v1"
    return parts._replace(path=path).geturl()


def is_cat_api(api_protocol: str | None, model: str | None, api_key: str | None, base_url: str | None = None) -> bool:
    """Recognize explicit CAT channels, legacy model IDs and aliases at the configured CAT endpoint."""
    if api_protocol == ImageApiProtocol.novelvids:
        return True
    if not (api_key or "").startswith("nv_"):
        return False
    if (model or "").startswith("nv-"):
        return True
    from config import settings
    return bool(base_url and settings.STUDIO_PLATFORM_BASE_URL and
                cat_api_root(base_url) == cat_api_root(settings.STUDIO_PLATFORM_BASE_URL))


def is_cat_media_model(config) -> bool:
    return is_cat_api(getattr(config, "api_protocol", None), getattr(config, "model", None),
                      getattr(config, "api_key", None), getattr(config, "base_url", None))
