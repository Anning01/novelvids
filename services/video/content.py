"""视频供应商共享的多模态 content 构建。"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any


# 匹配 @{Name} 和 @Name（兼容旧格式）。
_ENTITY_RE = re.compile(r"@\{([^}]+)\}|@([\w\u4e00-\u9fff·]+)")
_MEDIA_REFERENCE_RE = re.compile(r"^(?:图|图片|视频|音频)\d+$")
_DURATION_TOKEN_RE = re.compile(r"^(?:镜头|视频)时长(?::(\d+(?:\.\d+)?)s?)?$")
_TRAILING_TOTAL_DURATION_RE = re.compile(
    r"\n+[ \t]*(?:总时长|Total duration)\s*[：:]\s*(?:@\{(?:镜头|视频)时长(?::[^{}\n]+)?\}|\d+(?:\.\d+)?(?:s|秒)?)[ \t]*\Z",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class PreparedVideoContent:
    """供应商无关的 content 及其引用计数。"""

    items: list[dict[str, Any]]
    prompt: str
    reference_image_count: int
    reference_video_count: int
    reference_audio_count: int


def limit_subject_images(
    subjects: list[dict[str, Any]] | None,
    max_reference_images: int | None,
    reference_images: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Reserve uploaded references, then keep asset images in mention order."""
    selected = set(reference_images or [])
    result = []
    for subject in subjects or []:
        images = []
        for image in subject.get("images", []):
            if image in selected or max_reference_images is None or len(selected) < max_reference_images:
                selected.add(image)
                images.append(image)
        result.append({**subject, "images": images})
    return result


_SECTION_HEADING_RE = re.compile(
    r"(?m)^[ \t]*(?:【(人物|角色[^】]*|场景[^】]*|道具[^】]*|物品[^】]*)】|###\s+|角色音色参考[：:]|(角色|场景|道具)(?:参考|设定图|概念图|概念设计图)[：:])"
)


def _context_asset_type(text: str, pos: int) -> int | None:
    last_label = ""
    for match in _SECTION_HEADING_RE.finditer(text, 0, pos):
        raw = match.group(0).strip()
        if raw.startswith("###"):
            last_label = ""
        else:
            last_label = match.group(1) or match.group(2) or raw
    if last_label.startswith(("道具", "物品")):
        return 3
    if last_label.startswith("场景"):
        return 2
    if last_label.startswith(("人物", "角色")):
        return 1
    return None


def process_subject_prompt(
    prompt: str,
    subjects: list[dict[str, Any]] | None,
    max_ref_images: int | None,
) -> tuple[str, list[str]]:
    """将 @资产转换为顺序图片引用，并收集对应参考图。"""
    reference_images: list[str] = []
    entries_by_name: dict[str, list[tuple[dict[str, Any], int | None]]] = {}

    for subject in subjects or []:
        first_index: int | None = None
        for image in subject.get('images', []):
            if image not in reference_images and (max_ref_images is None or len(reference_images) < max_ref_images):
                reference_images.append(image)
            if image in reference_images and first_index is None:
                first_index = reference_images.index(image) + 1
        entries_by_name.setdefault(subject["name"], []).append((subject, first_index))

    cleaned_prompt = _TRAILING_TOTAL_DURATION_RE.sub("", prompt)

    def replace(match: re.Match[str]) -> str:
        name = match.group(1) or match.group(2)
        duration_match = _DURATION_TOKEN_RE.fullmatch(name)
        if duration_match:
            seconds = duration_match.group(1)
            return f"{seconds}s" if seconds else ""
        if _MEDIA_REFERENCE_RE.fullmatch(name) or (name not in entries_by_name and re.match(r"^(?:图|图片|视频|音频)\d+", name)):
            return match.group(0)
        candidates = entries_by_name.get(name)
        if not candidates:
            return name
        chosen_subject, index = candidates[0]
        if len(candidates) > 1:
            preferred_type = _context_asset_type(cleaned_prompt, match.start())
            if preferred_type is not None:
                typed = next((item for item in candidates if item[0].get("asset_type") == preferred_type), None)
                if typed is not None:
                    chosen_subject, index = typed
        if index is not None:
            return f"[图{index}]"
        return chosen_subject.get("description") or chosen_subject["name"]

    return _ENTITY_RE.sub(replace, cleaned_prompt), reference_images


def prepare_video_content(
    *,
    prompt: str,
    subjects: list[dict[str, Any]] | None,
    generation_mode: str,
    max_reference_images: int,
    first_frame_url: str | None = None,
    last_frame_url: str | None = None,
    reference_images: list[str] | None = None,
    reference_videos: list[str] | None = None,
    reference_audios: list[str] | None = None,
) -> PreparedVideoContent:
    """按统一内部参数生成 Seedance/MiniMax 共用的 content 结构。"""
    processed_prompt, asset_images = process_subject_prompt(
        prompt,
        limit_subject_images(subjects, max_reference_images, reference_images)
        if generation_mode == "reference" else None,
        max_reference_images,
    )
    items: list[dict[str, Any]] = [{"type": "text", "text": processed_prompt}]

    if generation_mode == "keyframes":
        if first_frame_url:
            items.append({
                "type": "image_url",
                "image_url": {"url": first_frame_url},
                "role": "first_frame",
            })
        if last_frame_url:
            items.append({
                "type": "image_url",
                "image_url": {"url": last_frame_url},
                "role": "last_frame",
            })
        return PreparedVideoContent(
            items=items,
            prompt=processed_prompt,
            reference_image_count=sum(item["type"] == "image_url" for item in items),
            reference_video_count=0,
            reference_audio_count=0,
        )

    deduplicated_images = list(dict.fromkeys([*asset_images, *(reference_images or [])]))
    deduplicated_videos = list(dict.fromkeys(reference_videos or []))
    deduplicated_audios = list(dict.fromkeys(reference_audios or []))
    for image in deduplicated_images:
        items.append({
            "type": "image_url",
            "image_url": {"url": image},
            "role": "reference_image",
        })
    for video in deduplicated_videos:
        items.append({
            "type": "video_url",
            "video_url": {"url": video},
            "role": "reference_video",
        })
    for audio in deduplicated_audios:
        items.append({
            "type": "audio_url",
            "audio_url": {"url": audio},
            "role": "reference_audio",
        })
    return PreparedVideoContent(
        items=items,
        prompt=processed_prompt,
        reference_image_count=len(deduplicated_images),
        reference_video_count=len(deduplicated_videos),
        reference_audio_count=len(deduplicated_audios),
    )


def reference_indexes(
    prepared: PreparedVideoContent,
    role: str,
    source_urls: list[str],
) -> list[int]:
    """Map display mentions to the final per-media-type reference order."""
    ordered_urls: list[str] = []
    for item in prepared.items:
        if item.get("role") != role:
            continue
        item_type = str(item.get("type") or "")
        value = item.get(item_type)
        url = value.get("url") if isinstance(value, dict) else None
        if isinstance(url, str):
            ordered_urls.append(url)
    return [ordered_urls.index(url) + 1 for url in source_urls if url in ordered_urls]


def replace_display_mentions(
    prompt: str,
    *,
    mention_label: str,
    reference_label: str,
    indexes: list[int],
) -> str:
    iterator = iter(indexes)

    def replace(match: re.Match[str]) -> str:
        index = next(iterator, None)
        return f"{reference_label}{index}" if index is not None else match.group(0)

    return re.sub(rf"【参考{mention_label}：[^】]+】", replace, prompt)


def render_reference_prompt(prepared: PreparedVideoContent, reference_images: list[str], reference_videos: list[str], video_names: list[str]) -> str:
    rendered = prepared.prompt
    for label, kind, urls in (("图片", "image", reference_images), ("视频", "video", reference_videos)):
        if kind == "video" and video_names:
            bindings = {f"【参考视频：{name}】": f"@video{index}" for name, index in
                zip(video_names, reference_indexes(prepared, "reference_video", urls))}
            rendered = re.sub(r"【参考视频：[^】]+】", lambda match: bindings.get(match[0], match[0]), rendered)
            continue
        rendered = replace_display_mentions(rendered, mention_label=label, reference_label=f"@{kind}",
            indexes=reference_indexes(prepared, f"reference_{kind}", urls))
    labels = {"图片": "image", "图": "image", "视频": "video", "音频": "audio", "Picture": "image", "Video": "video", "Audio": "audio"}
    rendered = re.sub(r"<(Picture|Video|Audio)\s+(\d+)>", lambda match: f"@{labels[match[1]]}{match[2]}", rendered)
    return re.sub(r"\[(图片|图|视频|音频)(\d+)]|@(?:\{)?(图片|图|视频|音频)(\d+)(?:})?",
        lambda match: f"@{labels[match[1] or match[3]]}{match[2] or match[4]}", rendered)
