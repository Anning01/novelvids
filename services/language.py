"""Application language loading and immutable per-task language scope."""

from models.config import GeneralConfig
from utils.prompt_language import (
    DEFAULT_PROMPT_LANGUAGE,
    normalize_prompt_language,
    task_language,
)

# None means no task scope (e.g. an interactive preview).


def detect_language_from_accept_header(accept_language: str | None) -> str:
    """Resolve zh/en from an HTTP Accept-Language header, respecting q-values."""
    if not accept_language or not isinstance(accept_language, str):
        return DEFAULT_PROMPT_LANGUAGE
    candidates: list[tuple[float, int, str]] = []
    for index, raw_part in enumerate(accept_language.split(",")):
        part = raw_part.strip()
        if not part:
            continue
        segments = [seg.strip() for seg in part.split(";")]
        tag = segments[0].lower()
        q = 1.0
        for seg in segments[1:]:
            if seg.lower().startswith("q="):
                try:
                    q = float(seg[2:].strip())
                except ValueError:
                    q = 0.0
                break
        if q <= 0:
            continue
        if tag.startswith("zh"):
            candidates.append((q, -index, "zh"))
        elif tag.startswith("en"):
            candidates.append((q, -index, "en"))
    if not candidates:
        return DEFAULT_PROMPT_LANGUAGE
    candidates.sort(reverse=True)
    return candidates[0][2]


async def _system_setting_language() -> str | None:
    try:
        from models.system_setting import SystemSetting

        row = await SystemSetting.get_or_none(key="global_config")
        if row and isinstance(row.value, dict) and row.value.get("prompt_language") in ("zh", "en"):
            return normalize_prompt_language(row.value["prompt_language"])
    except Exception:
        pass
    return None


async def resolve_public_locale(accept_language: str | None = None) -> str:
    config = await GeneralConfig.get_or_none(id=1)
    if config is not None:
        return normalize_prompt_language(config.prompt_language)
    sys_lang = await _system_setting_language()
    if sys_lang is not None:
        return sys_lang
    return detect_language_from_accept_header(accept_language)


async def configured_language() -> str:
    config = await GeneralConfig.get_or_none(id=1)
    if config is not None:
        return normalize_prompt_language(config.prompt_language)
    sys_lang = await _system_setting_language()
    if sys_lang is not None:
        return sys_lang
    return DEFAULT_PROMPT_LANGUAGE


async def generation_language() -> str:
    return task_language.get() or await configured_language()
