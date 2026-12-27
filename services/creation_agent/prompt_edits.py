"""Validate prompt dependencies and prepare edits without database side effects."""

from utils.messages import localized_message

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from schemas.creation_objects import PromptReplacement
from collections.abc import Sequence

from prompts.storyboard import (
    entity_reference_names,
    format_storyboard_prompt,
    normalized_storyboard_reference_fields,
    normalize_storyboard_reference_text,
)
from prompts.storyboard_strategies import CINEMATIC_STORYBOARD_STRATEGY, StoryboardStrategyPrompt
from schemas.creation_agent import StoryboardPromptEdit, StoryboardVisualChanges
from schemas.scene import SceneEntity, SoraScenePromptConfig
from prompts.creation_agent import render_preserved_tracks


# Conservative checks for unresolved visual shorthand, not a general semantic judge.
_EXTERNAL_DESCRIPTION = re.compile(
    r"(?:镜头\s*[\d一二三四五六七八九十]+|上一镜头)(?:中|里)?的(?:女生|男生|女人|男人|女主|男主|人物)"
    r"|(?:外貌|服装|衣着|人物描述|环境描述|设定)\s*(?:同上|同前|照旧)"
)
_ENTITY_REFERENCE = re.compile(r"@\{([^{}]+)\}")
_LOCAL_HEADING = re.compile(r"(?m)^\s*(?:【|\[|#{1,6}\s*)?(?:镜头|Shot)\s*(\d+)\s*(?:[·：:】\]]|$)")
_TIMELINE_COLON_RE = re.compile(
    r"(?m)(?:^|[;；]|(?:动作时间轴|人声时间轴|Action timeline|Voice timeline)\s*[:：])\s*"
    r"(\d+(?:\.\d+)?)\s*s?\s*[-–—~]\s*(\d+(?:\.\d+)?)\s*s(?=\s*[:：])",
    re.IGNORECASE,
)
_TIMELINE_RANGE_RE = re.compile(
    r"(?:(?:时间范围|Time range)\s*[:：]\s*(\d+(?:\.\d+)?)\s*s?\s*[-–—~]\s*(\d+(?:\.\d+)?)\s*s(?![a-zA-Z0-9_])"
    r"|(?:[\[【(（]|·)\s*(\d+(?:\.\d+)?)\s*s\s*[-–—~]\s*(\d+(?:\.\d+)?)\s*s(?=\s*(?:[\]】)）·]|$)))",
    re.IGNORECASE,
)
_SPECIAL_REFERENCE_PREFIXES = ("镜头时长:", "视频时长:", "参考图片:", "参考视频:", "参考音频:")


def extract_timeline_intervals(text: str) -> list[tuple[float, float]]:
    intervals = [(float(start), float(end)) for start, end in _TIMELINE_COLON_RE.findall(text)]
    for match in _TIMELINE_RANGE_RE.finditer(text):
        start = match.group(1) if match.group(1) is not None else match.group(3)
        end = match.group(2) if match.group(2) is not None else match.group(4)
        intervals.append((float(start), float(end)))
    return intervals


def _prune_stale_legacy_params(
    visual_prompt: str,
    params: dict,
    *,
    duration: float,
    entities: Sequence[SceneEntity],
) -> dict:
    known_names = {name for entity in entities for name in (entity.name, *entity.aliases)}
    is_skill_rendered = params.get("rendering_version") == "agent-skills-v1"

    def _is_track_valid(track: str) -> bool:
        stripped = track.strip()
        if not stripped:
            return False
        if is_skill_rendered and stripped not in visual_prompt:
            return False
        refs = {
            name for name in _ENTITY_REFERENCE.findall(stripped)
            if not name.startswith(_SPECIAL_REFERENCE_PREFIXES)
        }
        if refs - known_names:
            return False
        intervals = extract_timeline_intervals(stripped)
        if any(start < 0 or end <= start or end > duration + 0.001 for start, end in intervals):
            return False
        return True

    cleaned = {
        key: value for key, value in params.items()
        if (key not in StoryboardVisualChanges.model_fields or key == "reference_only_types")
        and key not in {"rendering_version", "prompt_contract_version", "visible_asset_names"}
    }
    for key in ("dialogue", "narration"):
        raw_tracks = cleaned.get(key)
        if isinstance(raw_tracks, list):
            kept = [line for line in raw_tracks if isinstance(line, str) and _is_track_valid(line)]
            if kept:
                cleaned[key] = kept
            else:
                cleaned.pop(key, None)
    raw_sound = cleaned.get("sound_design")
    if isinstance(raw_sound, str) and not _is_track_valid(raw_sound):
        cleaned.pop("sound_design", None)
    return cleaned


def _validate_reference_syntax(text: str) -> None:
    if "@" in _ENTITY_REFERENCE.sub("", text):
        raise ValueError(localized_message('素材引用格式无效，请只使用 @{完整实体名}'))


def validate_image_prompt_edit(text: str, previous: str) -> None:
    _validate_reference_syntax(text)
    if _EXTERNAL_DESCRIPTION.search(text):
        raise ValueError(localized_message('请完整描述当前图片，不要引用其他镜头的人物或同上'))
    if set(_ENTITY_REFERENCE.findall(text)) != set(_ENTITY_REFERENCE.findall(previous)):
        raise ValueError(localized_message('修改图片 Prompt 不能增删已有素材引用'))


def upgrade_bare_at_entity_references(text: str, entities: Sequence[SceneEntity]) -> str:
    """Upgrade bare `@实体名` / `@别名` to `@{标准名}` for linked entities without altering `<实体名>` or plain prose."""
    if not text or '@' not in text or not entities:
        return text
    candidates: list[tuple[str, str]] = []
    for entity in entities:
        for alias in (entity.name, *entity.aliases):
            clean = str(alias or '').strip()
            if clean:
                candidates.append((clean, entity.name))
    if not candidates:
        return text
    candidates.sort(key=lambda item: len(item[0]), reverse=True)
    protected: list[str] = []

    def protect(val: str) -> str:
        token = f'\ue000{len(protected)}\ue001'
        protected.append(val)
        return token

    out = re.sub(r'@\{[^{}]*\}', lambda m: protect(m.group(0)), text)
    for alias, canonical in candidates:
        out = re.sub(rf'@{re.escape(alias)}', lambda _m, c=canonical: protect(f'@{{{c}}}'), out)
    for idx, val in enumerate(protected):
        out = out.replace(f'\ue000{idx}\ue001', val)
    return out


def validate_prompt_dependencies(text: str, entities: Sequence[SceneEntity]) -> None:
    _validate_reference_syntax(text)
    if _EXTERNAL_DESCRIPTION.search(text):
        raise ValueError(localized_message('请展开当前请求内的人物与环境描述，不能依赖其他镜头或同上'))
    names = {name for entity in entities for name in (entity.name, *entity.aliases)}
    references = {
        name for name in _ENTITY_REFERENCE.findall(text)
        if not name.startswith(("镜头时长:", "视频时长:", "参考图片:", "参考视频:", "参考音频:"))
    }
    missing_refs = sorted(references - names)
    if missing_refs:
        raise ValueError(
            f"Prompt 引用了未提供的资产（未关联：{', '.join(missing_refs)}），请使用当前目标已有的资产引用或在 assets 中同步关联"
        )
    if any(not entity.description.strip() for entity in entity_reference_names(text, entities)):
        raise ValueError(localized_message('当前引用资产缺少完整描述，请先补齐已有资产设定'))


def current_storyboard_structure(*, prompt: str | None, params: dict, sequence: int,
                                description: str | None, duration: float,
                                entities: Sequence[SceneEntity], strategy: StoryboardStrategyPrompt) -> SoraScenePromptConfig | None:
    # 模型会把「本镜不需要定位图」写成 {assets: [], cameras: []} 的空占位；直接校验会抛
    # 错，导致整个结构化编辑退化成「当前是空白或历史手工 Prompt」。先按可绘制形态归一，
    # 空占位视为没有定位图。
    from services.storyboard.blocking_diagram import build
    try:
        candidate = SoraScenePromptConfig.model_validate({**params,
            'blocking_map': build(params.get('blocking_map')),
            'sequence': sequence, 'description': description or '', 'duration': f'{duration:g}s'})
    except ValueError:
        return None
    if params.get('rendering_version') == 'agent-skills-v1':
        return candidate.model_copy(update={'prompt': prompt})
    if prompt:
        from prompts.creation_agent import without_prompt_definitions
        from prompts.storyboard import without_inline_reference_descriptions

        _ref_list_line = re.compile(
            r'^((?:角色参考|道具参考|场景参考|Character References|Prop References|Scene References)\s*[：:]\s*)(.+)$',
            re.MULTILINE,
        )

        def _normalize_ref_order(m: re.Match[str]) -> str:
            prefix, raw_items = m.group(1), m.group(2)
            sep = '、' if '、' in raw_items else ', '
            tokens = sorted(part.strip() for part in re.split(r'[、,，]+', raw_items) if part.strip())
            return prefix + sep.join(tokens)

        def _shot_body(text: str) -> str:
            stripped = without_inline_reference_descriptions(
                without_prompt_definitions(text), ['人物', '场景', '物品']
            ).strip()
            return _ref_list_line.sub(_normalize_ref_order, stripped)

        lang = params.get("prompt_language", "zh")
        actual_body = _shot_body(prompt)
        rendered_raw = _shot_body(
            format_storyboard_prompt(candidate, lang, entities=entities, strategy=strategy)
        )
        if rendered_raw != actual_body:
            normalized_candidate = candidate.model_copy(update=normalized_storyboard_reference_fields(candidate, entities))
            rendered_norm = _shot_body(
                format_storyboard_prompt(normalized_candidate, lang, entities=entities, strategy=strategy)
            )
            if rendered_norm != actual_body:
                return None
    return candidate


def prepare_storyboard_edit(
    *,
    edit: StoryboardPromptEdit,
    prompt: str | None,
    params: dict,
    sequence: int,
    description: str | None,
    duration: float,
    entities: Sequence[SceneEntity],
    strategy: StoryboardStrategyPrompt = CINEMATIC_STORYBOARD_STRATEGY,
) -> dict:
    if edit.legacy_prompt is not None:
        from prompts.creation_agent import without_prompt_definitions
        from prompts.storyboard import without_inline_reference_descriptions

        reference_only_types = params.get('reference_only_types', [])
        visual_prompt = normalize_storyboard_reference_text(without_inline_reference_descriptions(
            without_prompt_definitions(edit.legacy_prompt), reference_only_types), entities)
        validate_prompt_dependencies(visual_prompt, entities)
        numbers = [int(number) for number in _LOCAL_HEADING.findall(visual_prompt)]
        if numbers != list(range(1, len(numbers) + 1)):
            raise ValueError(localized_message('每个独立请求的小镜头编号必须从1开始连续排列'))
        cleaned_params = _prune_stale_legacy_params(
            visual_prompt,
            params,
            duration=duration,
            entities=entities,
        )
        complete_prompt = normalize_storyboard_reference_text(
            render_preserved_tracks(visual_prompt, cleaned_params),
            entities,
        )
        referenced = [entity for entity in entity_reference_names(complete_prompt, entities)
                      if entity.asset_type not in reference_only_types]
        return {
            "prompt": append_prompt_definitions(complete_prompt, referenced, params.get("prompt_language", "zh")),
            # Preserve valid audio tracks/metadata, dropping stale visual or superseded tracks.
            "prompt_params": cleaned_params,
        }

    current = {
        **params,
        "sequence": sequence,
        "description": description or "",
        "duration": f"{duration:g}s",
    }
    if current_storyboard_structure(prompt=prompt, params=params, sequence=sequence, description=description,
                                   duration=duration, entities=entities, strategy=strategy) is None:
        raise ValueError(localized_message('当前是空白或历史手工 Prompt，结构化参数不完整或不一致；请改用 legacy_prompt 提交完整纯文本，保留已有动作和声音'))

    changes = edit.changes.model_dump(exclude_unset=True)
    candidate = SoraScenePromptConfig.model_validate({**current, **changes})
    candidate = SoraScenePromptConfig.model_validate({
        **candidate.model_dump(),
        **normalized_storyboard_reference_fields(candidate, entities),
    })
    # Existing dialogue is read-only and may legitimately mention a previous event.
    for name, value in candidate.model_dump(exclude={"dialogue", "narration"}).items():
        if name not in {"sequence", "duration"}:
            validate_prompt_dependencies(str(value), entities)
    rendered = format_storyboard_prompt(candidate, params.get("prompt_language", "zh"), entities=entities, strategy=strategy)
    return {
        "prompt": rendered,
        "prompt_params": {
            **params,
            **candidate.model_dump(exclude={"sequence", "description", "duration"}),
        },
    }


def append_prompt_definitions(prompt: str, entities: Sequence[SceneEntity], language: str = "zh") -> str:
    """Expand only definitions missing from a standalone legacy prompt."""
    from prompts.creation_agent import render_prompt_definitions

    missing = [entity for entity in entities if entity.description not in prompt]
    return render_prompt_definitions(prompt, missing, language)

def replace_prompt_fragments(
    prompt: str,
    replacements: Sequence["PromptReplacement"],
    *,
    allow_multi_match_min_len: int | None = None,
) -> str:
    # Resolve against the original snapshot so replacements cannot cascade into
    # one another and the operation is all-or-nothing.
    spans = []
    for item in replacements:
        if item.old == item.new and item.old in prompt:
            continue
        cnt = prompt.count(item.old)
        can_multi = (
            allow_multi_match_min_len is not None
            and cnt > 1
            and len(item.old.strip()) >= allow_multi_match_min_len
        )
        if cnt != 1 and not can_multi:
            snippet = item.old.replace('\n', '\\n')[:40]
            if cnt == 0:
                raise ValueError(f"替换片段必须在当前提示词中唯一匹配（未找到原文片段「{snippet}」，请重新读取准确原文）")
            raise ValueError(f"替换片段必须在当前提示词中唯一匹配（片段「{snippet}」在当前提示词中出现了 {cnt} 处，请携带前后上下文使其唯一）")
        search_from = 0
        while True:
            idx = prompt.find(item.old, search_from)
            if idx < 0:
                break
            end = idx + len(item.old)
            if any(idx < other_end and other_start < end for other_start, other_end, _ in spans):
                raise ValueError(localized_message('替换片段不能重叠'))
            spans.append((idx, end, item.new))
            if not can_multi:
                break
            search_from = end
    for start, end, new in sorted(spans, reverse=True):
        prompt = prompt[:start] + new + prompt[end:]
    if not prompt.strip() or len(prompt) > 32000:
        raise ValueError(localized_message('替换后的完整提示词长度无效'))
    return prompt
