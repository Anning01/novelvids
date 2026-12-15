"""Recognize reference-sheet formats and losslessly switch scene view layouts."""

from __future__ import annotations

import re

CHARACTER_TURNAROUND = "character_turnaround"
GROUP_PORTRAIT = "group_portrait"
PROP_SINGLE_VIEW = "prop_single_view"
SCENE_FOUR_VIEW = "scene_four_view"
SCENE_SINGLE_VIEW = "scene_single_view"
SCENE_REFERENCE_LAYOUTS = (SCENE_FOUR_VIEW, SCENE_SINGLE_VIEW)

REFERENCE_OUTPUT_GUARD_ZH = "禁止生成任何文字、标签、Logo 或水印。"
REFERENCE_OUTPUT_GUARD_EN = "Do not generate text, labels, logos, or watermarks."

SCENE_TEMPLATES = {
    "zh": {
        "heading": "场景描述:",
        SCENE_FOUR_VIEW: {
            "task": (
                "生成四宫格画面，展示同一个空场景的四个环境机位，画幅 {aspect_ratio}。"
                "左上平视正面，右上高位俯瞰整体布局，左下移到空间另一端朝相反方向回看，右下从侧面呈现纵深。"
                "四格均使用透视，保持建筑、固定陈设、材料和尺度一致。"
                "只绘制静态环境，四格均无人物、动物、群像或临时道具。禁止生成任何文字、标签、Logo 或水印。"
            ),
            "suffix": "四格都是空场景：只保留环境与固定陈设。包括远景、门窗及反射在内，画面中没有人物、动物、剪影或角色倒影。",
        },
        SCENE_SINGLE_VIEW: {
            "task": (
                "生成单幅空场景画面，画幅 {aspect_ratio}。"
                "只绘制静态环境，画面无人物、动物、群像或临时道具。禁止生成任何文字、标签、Logo 或水印。"
            ),
            "suffix": "空场景：只保留环境与固定陈设。包括远景、门窗及反射在内，画面中没有人物、动物、剪影或角色倒影。",
        },
    },
    "en": {
        "heading": "Scene description:",
        SCENE_FOUR_VIEW: {
            "task": (
                "Create a four-panel environment reference sheet of the same unoccupied location in a {aspect_ratio} frame. "
                "Top left: eye-level establishing view. Top right: high-angle overview of the layout. "
                "Bottom left: move to the opposite end of the space and look back. Bottom right: a side view showing depth. "
                "Use perspective in all four panels. Keep architecture, fixed furnishings, materials and scale consistent. "
                "Show only the static environment, without people, animals, crowds or movable story props. "
                "No text, labels, logos or watermarks."
            ),
            "suffix": (
                "All four views are unoccupied environment plates with fixed furnishings only. "
                "Keep people, animals, silhouettes and character reflections out of every view, "
                "including the distance, doorways, windows and reflective surfaces."
            ),
        },
        SCENE_SINGLE_VIEW: {
            "task": (
                "Create a single-frame unoccupied environment image in a {aspect_ratio} frame. "
                "Show only the static environment, without people, animals, crowds or movable story props. "
                "No text, labels, logos or watermarks."
            ),
            "suffix": (
                "Unoccupied environment plate with fixed furnishings only. "
                "Keep people, animals, silhouettes and character reflections out of the frame, "
                "including the distance, doorways, windows and reflective surfaces."
            ),
        },
    },
}

REFERENCE_PROMPT_MARKERS_BY_KIND = {
    "person": (
        "任务：完成角色的上半身正面平视特写",
        "任务：生成同一组角色的群像关系参考图",
        "Task: Create an upper-body, front-facing, eye-level close-up",
        "Task: Create an ensemble character relationship reference image",
    ),
    "scene": (
        "生成四宫格画面，展示同一个场景",
        "生成四宫格画面，展示同一个空场景",
        "生成单幅空场景画面",
        "Create a four-panel environment reference sheet",
        "Create a single-frame unoccupied environment image",
    ),
    "item": (
        "任务：生成道具单体参考图",
        "Task: Create a single-object prop reference image",
        "【道具描述】",
        "[Prop description]",
    ),
}
COMPLETE_REFERENCE_PROMPT_MARKERS = tuple(
    marker
    for markers in REFERENCE_PROMPT_MARKERS_BY_KIND.values()
    for marker in markers
)

_SCENE_TASK_PREFIXES = (
    "生成四宫格画面",
    "生成单幅空场景画面",
    "生成单幅完整空场景",
    "Create a four-panel environment reference sheet",
    "Create a single-frame unoccupied environment",
)
_SCENE_HEADING_RE = re.compile(r"^(?:场景描述\s*[:：]|Scene description\s*:)\s*", re.IGNORECASE)
_SCENE_INLINE_HEADING_SPLIT_RE = re.compile(r"\n\s*(?:场景描述\s*[:：]|Scene description\s*:)\s*", re.IGNORECASE)
_SCENE_SUFFIX_RE = re.compile(
    r"\n*\s*(?:四格都是空场景\s*[:：][^\n]*|空场景\s*[:：]\s*只保留环境与固定陈设[^\n]*|"
    r"All four views are unoccupied environment plates[\s\S]*$|"
    r"Unoccupied environment plate with fixed furnishings only[\s\S]*$)\s*$",
    re.IGNORECASE,
)
_ASPECT_RATIO_RE = re.compile(r"(?:画幅\s*|in a\s+)(\d+:\d+)(?:\s+frame)?", re.IGNORECASE)


def is_complete_reference_prompt(value: str) -> bool:
    """Return whether a value already contains an explicit image task."""
    text = value.strip()
    return any(text.startswith(marker) for marker in COMPLETE_REFERENCE_PROMPT_MARKERS)


def detect_scene_reference_layout(value: str | None, metadata: dict | None = None) -> str:
    """Detect whether a scene uses four-view or single-view layout."""
    text = (value or "").strip()
    if text.startswith(("生成单幅空场景画面", "生成单幅完整空场景", "Create a single-frame unoccupied environment")):
        return SCENE_SINGLE_VIEW
    if "生成四宫格画面" in text or "Create a four-panel environment reference sheet" in text or "四格都是空场景" in text:
        return SCENE_FOUR_VIEW
    stored = (metadata or {}).get("reference_layout")
    if stored in SCENE_REFERENCE_LAYOUTS:
        return str(stored)
    return SCENE_FOUR_VIEW


def _detect_scene_language(text: str, default_language: str = "zh") -> str:
    if (
        "Scene description:" in text
        or text.startswith(("Create a four-panel environment", "Create a single-frame unoccupied environment"))
        or "All four views are unoccupied environment plates" in text
    ):
        return "en"
    if "场景描述" in text or text.startswith(("生成四宫格画面", "生成单幅")):
        return "zh"
    return "en" if default_language == "en" else "zh"


def extract_scene_core_description(value: str | None) -> str:
    """Strip four-panel or single-frame scene wrappers and return pure scene description."""
    text = (value or "").strip()
    if not text:
        return ""
    if any(text.startswith(prefix) for prefix in _SCENE_TASK_PREFIXES):
        heading_parts = _SCENE_INLINE_HEADING_SPLIT_RE.split(text, maxsplit=1)
        if len(heading_parts) > 1:
            text = heading_parts[1].strip()
        else:
            parts = re.split(r"\n\s*\n", text, maxsplit=1)
            if len(parts) > 1:
                text = parts[1].strip()
            else:
                inline = re.match(r"^(?:生成四宫格画面[^：:\n]*|生成单幅[^：:\n]*)[：:]\s*(.+)$", text, re.DOTALL)
                text = inline.group(1).strip() if inline else ""
    text = _SCENE_HEADING_RE.sub("", text, count=1).strip()
    text = _SCENE_SUFFIX_RE.sub("", text).strip()
    return text


def apply_scene_reference_layout(
    value: str | None,
    *,
    layout: str,
    aspect_ratio: str | None = None,
    language: str = "zh",
) -> str:
    """Losslessly convert a scene prompt between four-view and single-scene layout."""
    raw = (value or "").strip()
    if not raw:
        return ""
    target_layout = SCENE_SINGLE_VIEW if layout == SCENE_SINGLE_VIEW else SCENE_FOUR_VIEW
    lang = _detect_scene_language(raw, language)
    ratio_match = _ASPECT_RATIO_RE.search(raw)
    effective_ratio = (aspect_ratio or (ratio_match.group(1) if ratio_match else "") or "16:9").strip()
    core = extract_scene_core_description(raw)
    if not core:
        return raw
    lang_pack = SCENE_TEMPLATES[lang]
    tpl = lang_pack[target_layout]
    heading = lang_pack["heading"]
    return f"{tpl['task'].format(aspect_ratio=effective_ratio)}\n\n{heading}\n\n{core}\n\n{tpl['suffix']}"
