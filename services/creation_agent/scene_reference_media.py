"""分镜挂载参考素材（画布连线/本地上传/资源库引用）的助手元数据投影与引用语法归一。

仅在分镜实际挂载了用户参考素材时输出附加字段；无参考素材的分镜保持原有投影结构完全不变。
"""

from __future__ import annotations

from pathlib import Path
import re
from typing import Any, Sequence

from config import settings
from models.novel import Novel
from models.scene import Scene
from services.video.capabilities import VideoModelCapabilities, capabilities_for_config
from services.video.reference_media import _mentions_reference_name, reference_mention_syntax
from utils.enums import AiTaskTypeEnum

_RAW_MEDIA_TOKEN_RE = re.compile(r"@\{(参考(?:视频|图片|音频)):([^{}]+)\}")


def extract_user_scene_reference_media(metadata: dict | None) -> list[dict]:
    """提取分镜上挂载的非系统内部参考素材（视频、图片、音频）。"""
    if not isinstance(metadata, dict):
        return []
    raw_media = metadata.get("video_reference_media")
    if not isinstance(raw_media, list) or not raw_media:
        return []
    items: list[dict] = []
    for item in raw_media:
        if not isinstance(item, dict):
            continue
        kind = item.get("type")
        url = str(item.get("url") or "").strip()
        if kind not in {"video", "image", "audio"} or not url or url.startswith("/api/"):
            continue
        mention_url = str(item.get("mention_url") or url).strip()
        if mention_url.startswith("novelvids:"):
            continue
        items.append(item)
    return items


async def resolve_scene_video_capabilities(
    scene: Scene,
    *,
    novel_id: int,
    team_id: int | None = None,
) -> VideoModelCapabilities | None:
    """解析当前分镜生效的目标视频模型能力，用于提示参考视频时长是否超限。"""
    from controllers.config import ai_model_config_controller
    from fastapi import HTTPException

    metadata = scene.metadata if isinstance(scene.metadata, dict) else {}
    workbench = metadata.get("workbench") if isinstance(metadata.get("workbench"), dict) else {}
    novel = await Novel.get_or_none(id=novel_id)
    effective_team_id = team_id if team_id is not None else (
        novel.team_id if (settings.AUTH_ENABLED and novel) else None
    )
    model_id = (
        metadata.get("video_model_config_id")
        or workbench.get("modelConfigId")
        or (novel.video_model_config_id if novel else None)
    )
    cfg = None
    if model_id:
        try:
            cfg = await ai_model_config_controller.get_active(
                AiTaskTypeEnum.video.value, int(model_id), team_id=effective_team_id
            )
        except (HTTPException, TypeError, ValueError):
            cfg = None
    if cfg is None:
        try:
            cfg = await ai_model_config_controller.find_active_default(
                AiTaskTypeEnum.video.value, team_id=effective_team_id
            )
        except HTTPException:
            cfg = None
    if cfg is None:
        return None
    try:
        return capabilities_for_config(cfg)
    except (HTTPException, ValueError, KeyError):
        return None


def format_scene_reference_media_items(
    metadata: dict | None,
    *,
    prompt: str = "",
    capabilities: VideoModelCapabilities | None = None,
) -> list[dict[str, Any]]:
    """将分镜挂载的参考素材格式化为大模型可直接读取并引用的结构化摘要。"""
    items = extract_user_scene_reference_media(metadata)
    if not items:
        return []

    kind_labels = {"video": "参考视频", "image": "参考图片", "audio": "参考音频"}
    formatted: list[dict[str, Any]] = []
    total_video_duration = 0.0
    video_entries: list[dict[str, Any]] = []

    for index, item in enumerate(items, start=1):
        kind = str(item["type"])
        url = str(item.get("url") or "").strip()
        mention_url = str(item.get("mention_url") or url).strip()
        mention_syntax = reference_mention_syntax(kind, mention_url)  # type: ignore[arg-type]
        fallback_label = f"{kind_labels[kind]}{index}"
        name = str(item.get("name") or item.get("mention_name") or fallback_label).strip() or fallback_label
        mention_name = str(item.get("mention_name") or "").strip()
        referenced_in_prompt = (
            mention_syntax in (prompt or "")
            or bool(mention_name and _mentions_reference_name(prompt or "", mention_name))
            or bool(name and _mentions_reference_name(prompt or "", name))
        )
        entry: dict[str, Any] = {
            "type": kind,
            "name": name,
            "mention_syntax": mention_syntax,
            "referenced_in_prompt": referenced_in_prompt,
        }
        if mention_name and mention_name != name:
            entry["mention_name"] = mention_name

        raw_duration = item.get("duration")
        if raw_duration is not None:
            try:
                dur = float(raw_duration)
                if dur > 0:
                    entry["duration"] = round(dur, 3)
            except (TypeError, ValueError):
                pass

        if item.get("width") and item.get("height"):
            try:
                w, h = int(item["width"]), int(item["height"])
                if w > 0 and h > 0:
                    entry["width"] = w
                    entry["height"] = h
            except (TypeError, ValueError):
                pass

        if kind == "video":
            if "duration" in entry:
                total_video_duration += float(entry["duration"])
            video_entries.append(entry)
            if capabilities is not None:
                if capabilities.max_reference_videos is not None and capabilities.max_reference_videos <= 0:
                    entry["exceeds_model_limit"] = True
                    entry["limit_warning"] = "当前视频模型不支持参考视频"
                elif "duration" in entry:
                    max_dur = capabilities.reference_video_duration_max
                    min_dur = capabilities.reference_media_duration_min
                    if max_dur is not None:
                        entry["model_reference_video_duration_max"] = max_dur
                    if max_dur is not None and float(entry["duration"]) > max_dur + 0.001:
                        entry["exceeds_model_duration_limit"] = True
                        entry["limit_warning"] = (
                            f"该参考视频时长 {entry['duration']:g} 秒超过当前视频模型单条参考视频上限 {max_dur} 秒，"
                            f"直接生成视频会被拒绝；需切换到支持更长参考视频的模型或截取 {max_dur} 秒以内片段"
                        )
                    elif float(entry["duration"]) < min_dur - 0.001:
                        entry["exceeds_model_duration_limit"] = True
                        entry["limit_warning"] = (
                            f"该参考视频时长 {entry['duration']:g} 秒低于当前视频模型最短要求 {min_dur} 秒"
                        )

        formatted.append(entry)

    if (
        capabilities is not None
        and capabilities.reference_video_total_duration_max is not None
        and len(video_entries) > 1
        and total_video_duration > capabilities.reference_video_total_duration_max + 0.001
    ):
        total_max = capabilities.reference_video_total_duration_max
        for entry in video_entries:
            entry.setdefault("exceeds_model_duration_limit", True)
            entry.setdefault(
                "limit_warning",
                f"本镜挂载参考视频总时长 {total_video_duration:g} 秒超过当前视频模型上限 {total_max} 秒",
            )

    return formatted


def upgrade_scene_media_references(
    text: str,
    metadata: dict | None,
    *,
    exclude_names: Sequence[str] = (),
) -> str:
    """将模型撰写的未编码媒体路径或无歧义参考素材文件名归一为标准 `@{参考视频:...}` 语法。"""
    if not text or "@" not in text:
        return text
    items = extract_user_scene_reference_media(metadata)
    if not items:
        return text

    excluded = {str(name).strip() for name in exclude_names if str(name or "").strip()}
    kind_labels = {"video": "参考视频", "image": "参考图片", "audio": "参考音频"}
    url_lookup: dict[tuple[str, str], str] = {}
    alias_buckets: dict[str, set[str]] = {}

    for item in items:
        kind = str(item["type"])
        url = str(item.get("url") or "").strip()
        mention_url = str(item.get("mention_url") or url).strip()
        syntax = reference_mention_syntax(kind, mention_url)  # type: ignore[arg-type]
        label = kind_labels[kind]
        url_lookup[(label, mention_url)] = syntax
        url_lookup[(label, url)] = syntax
        for raw_alias in (item.get("name"), item.get("mention_name")):
            alias = str(raw_alias or "").strip()
            if not alias or alias in excluded:
                continue
            alias_buckets.setdefault(alias, set()).add(syntax)
            stem = Path(alias).stem.strip()
            if len(stem) >= 2 and stem != alias and stem not in excluded:
                alias_buckets.setdefault(stem, set()).add(syntax)

    if len([i for i in items if i.get("type") == "video"]) == 1:
        sole_video = next(i for i in items if i.get("type") == "video")
        sole_syntax = reference_mention_syntax(
            "video", str(sole_video.get("mention_url") or sole_video["url"]).strip()
        )
        for generic_alias in ("参考视频", "参考视频1", "视频1"):
            if generic_alias not in excluded:
                alias_buckets.setdefault(generic_alias, set()).add(sole_syntax)

    if len([i for i in items if i.get("type") == "image"]) == 1:
        sole_image = next(i for i in items if i.get("type") == "image")
        sole_img_syntax = reference_mention_syntax(
            "image", str(sole_image.get("mention_url") or sole_image["url"]).strip()
        )
        for generic_alias in ("参考图片", "参考图片1", "参考图", "图片1"):
            if generic_alias not in excluded:
                alias_buckets.setdefault(generic_alias, set()).add(sole_img_syntax)

    # 1. 修正未做 URL 编码的 `@{参考视频:/media/xxx.mp4}` 写法
    def _fix_raw_token(match: re.Match[str]) -> str:
        prefix, target = match.group(1), match.group(2).strip()
        return url_lookup.get((prefix, target), match.group(0))

    upgraded = _RAW_MEDIA_TOKEN_RE.sub(_fix_raw_token, text)

    # 2. 将无歧义的 `@{素材名}` / `@素材名` 归一为标准语法
    unique_aliases = sorted(
        [(alias, next(iter(syntaxes))) for alias, syntaxes in alias_buckets.items() if len(syntaxes) == 1],
        key=lambda pair: len(pair[0]),
        reverse=True,
    )
    if not unique_aliases:
        return upgraded

    protected: list[str] = []

    def _protect(val: str) -> str:
        tok = f"\ue010{len(protected)}\ue011"
        protected.append(val)
        return tok

    upgraded = re.sub(r"@\{参考(?:视频|图片|音频):[^{}]+\}", lambda m: _protect(m.group(0)), upgraded)
    for alias, syntax in unique_aliases:
        escaped = re.escape(alias)
        upgraded = re.sub(rf"@\{{{escaped}\}}", lambda _m, s=syntax: _protect(s), upgraded)
    upgraded = re.sub(r"@\{[^{}]*\}", lambda m: _protect(m.group(0)), upgraded)
    for alias, syntax in unique_aliases:
        escaped = re.escape(alias)
        upgraded = re.sub(rf"@{escaped}(?![0-9A-Za-z_])", lambda _m, s=syntax: _protect(s), upgraded)
    for idx, val in enumerate(protected):
        upgraded = upgraded.replace(f"\ue010{idx}\ue011", val)
    return upgraded


def upgrade_visual_media_references(
    model_obj: Any,
    metadata: dict | None,
    *,
    exclude_names: Sequence[str] = (),
) -> Any:
    """对分镜结构化视觉修改字段（不含台词/旁白正文）执行参考素材引用语法归一。"""
    if model_obj is None or not extract_user_scene_reference_media(metadata):
        return model_obj
    skip_fields = {"dialogue", "narration", "sequence", "duration", "reference_only_types", "visible_asset_names", "blocking_map"}
    updates: dict[str, Any] = {}
    field_names = getattr(model_obj, "model_fields_set", None) or tuple(type(model_obj).model_fields)
    for name in field_names:
        if name in skip_fields or not hasattr(model_obj, name):
            continue
        val = getattr(model_obj, name)
        if isinstance(val, str) and "@" in val:
            new_val = upgrade_scene_media_references(val, metadata, exclude_names=exclude_names)
            if new_val != val:
                updates[name] = new_val
        elif isinstance(val, list) and val and all(isinstance(x, str) for x in val):
            new_list = [
                upgrade_scene_media_references(x, metadata, exclude_names=exclude_names) if "@" in x else x
                for x in val
            ]
            if new_list != val:
                updates[name] = new_list
    return model_obj.model_copy(update=updates) if updates else model_obj
