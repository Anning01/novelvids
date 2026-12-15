"""Single-source style options and pure fragments from the skill pack."""

from dataclasses import dataclass
import json
from prompts.skill_pack import read_skill


AUTO_STYLE_KEY = "auto"
AUTO_STYLE_LABEL = "AI 识别风格"
STYLE_CATEGORIES: tuple[str, ...] = ("realistic", "3d", "2d")


@dataclass(frozen=True)
class StylePromptSet:
    key: str
    label: str
    image_prompt: str
    video_prompt: str
    category: str = "realistic"


def _load_raw_styles() -> dict[str, dict]:
    return json.loads(read_skill("styles"))


def _to_prompt_set(key: str, value: dict) -> StylePromptSet:
    category = str(value.get("category") or "realistic")
    if category not in STYLE_CATEGORIES:
        category = "realistic"
    return StylePromptSet(
        key=key,
        label=value["label"],
        image_prompt=value["image"],
        video_prompt=value["video"],
        category=category,
    )


STYLE_PROMPTS: dict[str, StylePromptSet] = {
    key: _to_prompt_set(key, value)
    for key, value in _load_raw_styles().items()
}

STYLE_KEYS: tuple[str, ...] = tuple(_load_raw_styles())


def style_media_urls(key: str) -> tuple[str, list[str]]:
    """返回内置风格的基准封面图（角色图复用）与悬停三联示例图路径。"""
    base = f"/style-library/{key}"
    char_url = f"{base}/char.webp"
    return char_url, [char_url, f"{base}/scene.webp", f"{base}/prop.webp"]


def get_style(key: str | None, language: str = "zh") -> StylePromptSet | None:
    """按 key 取风格提示词集；未知 key 返回 None。"""
    if not key:
        return None
    value = _load_raw_styles().get(key)
    return _to_prompt_set(key, value) if value else None


def image_style_suffix(key: str | None, language: str = "zh") -> str:
    """生图风格定调段落；未知 key 返回空串（不注入）。"""
    style = get_style(key, language)
    if style is None:
        return ""
    return f"{style.label}: {style.image_prompt}"


def video_style_suffix(key: str | None, language: str = "zh") -> str:
    """生视频风格定调段落；未知 key 返回空串（不注入）。"""
    style = get_style(key, language)
    if style is None:
        return ""
    return f"{style.label}: {style.video_prompt}"


def image_project_style_suffix(
    key: str | None,
    custom_style_prompt: str | None,
    language: str = "zh",
) -> str:
    """渲染项目级生图风格；自定义风格由项目配置直接提供。"""
    custom = (custom_style_prompt or "").strip()
    if custom:
        return custom
    return image_style_suffix(key, language)


def video_project_style_suffix(
    key: str | None,
    custom_style_prompt: str | None,
    language: str = "zh",
) -> str:
    """渲染项目级生视频风格；与生图链路使用同一配置来源。"""
    custom = (custom_style_prompt or "").strip()
    if custom:
        return custom
    return video_style_suffix(key, language)


def list_styles() -> list[dict]:
    """系统内置风格清单（后端唯一事实来源）。"""
    items: list[dict] = []
    for key, raw in _load_raw_styles().items():
        style = _to_prompt_set(key, raw)
        thumbnail_url, feature_image_urls = style_media_urls(key)
        items.append({
            "key": key,
            "label": style.label,
            "category": style.category,
            "source": "system",
            "thumbnail_url": thumbnail_url,
            "feature_image_urls": feature_image_urls,
            "image_prompt_preview": style.image_prompt,
            "video_prompt_preview": style.video_prompt,
        })
    return items


def list_remake_styles() -> list[dict]:
    """重制工坊风格选项；自动识别不注入固定风格 Prompt。"""
    return [
        {
            "key": AUTO_STYLE_KEY,
            "label": AUTO_STYLE_LABEL,
            "category": "auto",
            "source": "system",
            "thumbnail_url": "",
            "feature_image_urls": [],
            "image_prompt_preview": "",
            "video_prompt_preview": "",
        },
        *list_styles(),
    ]
