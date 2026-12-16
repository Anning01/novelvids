"""Prompt templates and pure renderers for storyboard generation."""


import re
from collections import defaultdict
from collections.abc import Sequence
from typing import Protocol

from prompts.storyboard_strategies import (
    CINEMATIC_STORYBOARD_STRATEGY,
    StoryboardStrategyPrompt,
)
from utils.prompt_language import normalize_prompt_language
from prompts.labels import prompt_label


class StoryboardEntity(Protocol):
    """Minimum entity data required by the storyboard prompt renderer."""

    name: str
    aliases: list[str]
    description: str
    asset_type: str


class StoryboardShot(Protocol):
    """Minimum shot data required by the persisted prompt renderer."""

    duration: object
    sequence: int
    description: str
    shot_size_and_camera: str
    visual_style: str
    effect_restrictions: list[str]
    time_setting: str
    environment: str
    spatial_relationships: str
    visual_prose: str
    actions: list[str]
    format_and_look: str
    lenses_and_filtration: str
    lighting_and_atmosphere: str
    grade_and_palette: str
    camera_movement: str
    sound_design: str
    narration: list[str]
    dialogue: list[str]
    transition: str
    allowed_effects: list[str]


class StoryboardSegment(Protocol):
    duration: float
    description: str
    shot_size_and_camera: str
    visual_prose: str
    actions: list[str]
    camera_movement: str


_REFERENCE_TEXT_FIELDS = (
    "description",
    "shot_size_and_camera",
    "visual_style",
    "time_setting",
    "visual_prose",
    "environment",
    "spatial_relationships",
    "format_and_look",
    "lenses_and_filtration",
    "lighting_and_atmosphere",
    "grade_and_palette",
    "camera_movement",
    "sound_design",
    "transition",
)
_REFERENCE_LIST_FIELDS = (
    "effect_restrictions",
    "actions",
    "narration",
    "dialogue",
    "allowed_effects",
)
_BRACED_REFERENCE_PATTERN = re.compile(r"@\{([^}]+)\}")
_LEGACY_REFERENCE_PATTERN = re.compile(r"@[\w\u4e00-\u9fff·]+")
_UNSAFE_AUTOMATIC_ALIASES = {
    "二人",
    "众人",
    "少年",
    "少女",
    "老人",
    "老者",
    "男人",
    "女人",
    "男子",
    "女子",
    "对方",
    "那人",
    "师父", "师傅", "父亲", "母亲", "老师", "宗主", "前辈",
}


TIMELINE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*s?\s*[-–—~]\s*(\d+(?:\.\d+)?)\s*s?\s*[:：]")


def split_storyboard_voice_track(value: str) -> tuple[str, str]:
    """Separate timeline/speaker from literal speech, including colons in emotions."""
    timeline = TIMELINE.match(value)
    start = timeline.end() if timeline else 0
    depth = 0
    for index in range(start, len(value)):
        character = value[index]
        if character in "（(":
            depth += 1
        elif character in "）)":
            depth = max(0, depth - 1)
        elif character in ":：" and depth == 0:
            return value[:index + 1], value[index + 1:]
    return value, ""


def _safe_canonical_asset_name(value: object) -> str:
    name = str(value or "").strip()
    if not name or any(character in name for character in "@{}\n\r"):
        return ""
    return name


def _safe_automatic_alias(value: object) -> str:
    name = _safe_canonical_asset_name(value)
    if len(name) < 2 or name in _UNSAFE_AUTOMATIC_ALIASES:
        return ""
    return name


def _asset_reference_candidates(
    entities: Sequence[StoryboardEntity],
    visible_names: Sequence[str] | None = None,
) -> list[tuple[str, str]]:
    """返回可自动补标的全部资产名称，并排除有歧义的别名。"""
    if visible_names is not None:
        entities = [entity for entity in entities if entity.name in visible_names]
    canonical_names = {
        name for entity in entities if (name := _safe_canonical_asset_name(entity.name))
    }
    candidates = {name: name for name in canonical_names}
    alias_owners: dict[str, set[str]] = defaultdict(set)
    for entity in entities:
        canonical_name = _safe_canonical_asset_name(entity.name)
        if not canonical_name:
            continue
        for raw_alias in entity.aliases:
            alias = _safe_automatic_alias(raw_alias)
            if alias and alias not in canonical_names:
                alias_owners[alias].add(canonical_name)
    for alias, owners in alias_owners.items():
        if len(owners) == 1:
            candidates[alias] = next(iter(owners))
    return sorted(candidates.items(), key=lambda item: (-len(item[0]), item[0]))


def _normalize_asset_reference_text(
    text: str,
    candidates: Sequence[tuple[str, str]],
    *,
    preserve_speech: bool = False,
) -> str:
    if not text or not candidates:
        return text

    protected: list[str] = []

    def protect(value: str) -> str:
        placeholder = f"\ue000{len(protected)}\ue001"
        protected.append(value)
        return placeholder

    candidate_map = dict(candidates)

    def protect_braced(match: re.Match[str]) -> str:
        raw_name = match.group(1).strip()
        canonical_name = candidate_map.get(raw_name)
        return protect(f"@{{{canonical_name}}}" if canonical_name else match.group(0))

    timeline = r"\d+(?:\.\d+)?\s*s?\s*[-–—~]\s*\d+(?:\.\d+)?\s*s?\s*[:：]"

    def protect_speech(match: re.Match[str]) -> str:
        prefix, speech = split_storyboard_voice_track(match.group(0))
        return prefix + protect(speech) if speech else match.group(0)

    normalized = (
        re.sub(rf"{timeline}[^\n]*?(?={timeline}|\n|\Z)", protect_speech, text)
        if preserve_speech else text
    )
    # Quoted inscriptions, captions, and screen text are literal content.
    normalized = re.sub(r'“[^”\n]*”|「[^」\n]*」|『[^』\n]*』|"[^"\n]*"', lambda match: protect(match[0]), normalized)
    normalized = re.sub(r'@\{\s*\}', '', normalized)
    normalized = _BRACED_REFERENCE_PATTERN.sub(protect_braced, normalized)

    # 兼容旧格式 @资产名，并统一升级为带花括号的正式名。模型常会把后续
    # 中文动作直接连在名称后面（例如 ``@羽宁沿着步道走``），因此必须按
    # 已登记资产名最长优先精确消费，不能依赖单词边界。
    for name, canonical_name in candidates:
        pattern = re.compile(rf"@{re.escape(name)}")
        normalized = pattern.sub(
            lambda _match, canonical=canonical_name: protect(f"@{{{canonical}}}"),
            normalized,
        )

    # 未识别的旧格式引用保持原样，避免在其内部再次替换普通资产名。
    normalized = _LEGACY_REFERENCE_PATTERN.sub(
        lambda match: protect(match.group(0)),
        normalized,
    )
    for name, canonical_name in candidates:
        if name in normalized:
            normalized = normalized.replace(name, protect(f"@{{{canonical_name}}}"))
    for index, value in enumerate(protected):
        normalized = normalized.replace(f"\ue000{index}\ue001", value)
    return normalized


def normalize_storyboard_reference_text(
    text: str, entities: Sequence[StoryboardEntity]
) -> str:
    """Use the shared name/alias rules for free-text and structured prompts alike."""
    return _normalize_asset_reference_text(text, _asset_reference_candidates(entities), preserve_speech=True)


def normalized_storyboard_reference_fields(
    shot: StoryboardShot,
    entities: Sequence[StoryboardEntity],
) -> dict[str, object]:
    """为模型漏写的普通资产名补齐正式引用语法，返回非破坏性字段更新。"""
    candidates = _asset_reference_candidates(entities, getattr(shot, "visible_asset_names", None))
    voice_candidates = _asset_reference_candidates(entities)

    updates: dict[str, object] = {}
    for field_name in _REFERENCE_TEXT_FIELDS:
        original = str(getattr(shot, field_name))
        normalized = _normalize_asset_reference_text(original, candidates)
        if normalized != original:
            updates[field_name] = normalized
    for field_name in _REFERENCE_LIST_FIELDS:
        original = list(getattr(shot, field_name))
        normalized = [
            (
                _normalize_asset_reference_text(split_storyboard_voice_track(str(value))[0], voice_candidates)
                + split_storyboard_voice_track(str(value))[1]
                if field_name in {"dialogue", "narration"}
                else _normalize_asset_reference_text(str(value), candidates)
            )
            for value in original
        ]
        if normalized != original:
            updates[field_name] = normalized
    return updates








def _duration_token(value: object) -> str:
    """Normalize storyboard duration to the token understood by the prompt editor."""
    raw = str(value or "").strip().lower().removesuffix("s")
    try:
        seconds = float(raw)
    except (TypeError, ValueError):
        seconds = 6
    normalized = f"{seconds:g}"
    return f"@{{镜头时长:{normalized}s}}"


def _join_values(values: Sequence[str], fallback: str = "无") -> str:
    normalized = [str(value).strip() for value in values if str(value).strip()]
    return "、".join(normalized) if normalized else fallback


def entity_reference_names(
    text: str,
    entities: Sequence[StoryboardEntity],
) -> list[StoryboardEntity]:
    """返回在文本中以 `@{实体名}` / `@实体名` 形式被引用的实体。

    实体名或别名只要命中一次即视为被引用，这是分镜资产引用的唯一判定逻辑。
    """
    names = {name for entity in entities for name in (entity.name, *entity.aliases) if name}
    references = set(re.findall(r"@\{([^{}]+)\}", text))
    unbraced = re.sub(r"@\{[^{}]+\}", "", text)
    if names:
        pattern = r"@(" + "|".join(re.escape(name) for name in sorted(names, key=len, reverse=True)) + r")"
        references.update(re.findall(pattern, unbraced))
    return [entity for entity in entities if references.intersection((entity.name, *entity.aliases))]


def referenced_entities(
    shot: StoryboardShot,
    entities: Sequence[StoryboardEntity],
) -> list[StoryboardEntity]:
    """All explicit asset references share the same scene association."""
    names = set(visible_storyboard_assets(shot, entities))
    text = "\n".join([
        *(str(getattr(shot, field, "") or "") for field in _REFERENCE_TEXT_FIELDS),
        *(str(value) for field in _REFERENCE_LIST_FIELDS for value in (getattr(shot, field, ()) or ())),
        str(getattr(shot, "prompt", "") or ""),
    ])
    names.update(entity.name for entity in entity_reference_names(text, entities))
    if getattr(shot, 'visible_asset_names', None) is None:
        names.update(reference.asset_name for reference in getattr(shot, 'asset_refs', ()))
    return [entity for entity in entities if entity.name in names]


def visible_storyboard_assets(shot: object, entities: Sequence[StoryboardEntity]) -> list[str]:
    """Count visual presence of assets; spoken mentions do not consume a debut."""
    declared = getattr(shot, "visible_asset_names", None)
    if declared is not None:
        return [entity.name for entity in entities if entity.name in declared]
    values = [getattr(shot, "shot_size_and_camera", "") or "", getattr(shot, "visual_prose", "") or "", getattr(shot, "spatial_relationships", "") or "",
              getattr(shot, "environment", "") or "",
              *(getattr(shot, "actions", ()) or ())]
    for segment in getattr(shot, "segments", ()) or ():
        if isinstance(segment, dict):
            values.extend((segment.get("visual_prose", "") or "", *(segment.get("actions", ()) or ())))
        else:
            values.extend((segment.visual_prose, *segment.actions))
    text = normalize_storyboard_reference_text("\n".join(values), entities)
    return [entity.name for entity in entity_reference_names(text, entities)]


ASSET_REFERENCE_LABELS = (
    ("人物", "角色参考", "角色设定图"),
    ("物品", "道具参考", "道具概念设计图"),
    ("场景", "场景参考", "场景概念图"),
)


def without_inline_reference_descriptions(
    prompt: str, reference_only_types: Sequence[str]
) -> str:
    """Remove only renderer-owned detail entries; keep references and narrative prose."""
    if not reference_only_types:
        return prompt
    boundaries = "|".join(
        re.escape(label)
        for _, summary, detail in ASSET_REFERENCE_LABELS
        for label in (
            summary,
            detail,
            prompt_label(summary, "en"),
            prompt_label(detail, "en"),
        )
    )

    def clean_section(match: re.Match) -> str:
        body = match.group(2)
        for kind, _, detail in ASSET_REFERENCE_LABELS:
            if kind in reference_only_types:
                for label in (detail, prompt_label(detail, "en")):
                    body = re.sub(
                        r"(?ms)^[ \t]*"
                        + re.escape(label)
                        + r"[：:].*?(?=^[ \t]*(?:"
                        + boundaries
                        + r")[：:]|\Z)",
                        "",
                        body,
                    )
        return match.group(1) + body

    return re.sub(
        r"(?ms)(^(?:【角色 / 道具 / 场景引用】|\[Character / Prop / Location references\])[^\S\n]*\n)(.*?)(?=^(?:【|\[)|\Z)",
        clean_section,
        prompt,
    )


def _format_asset_references(
    shot: StoryboardShot, entities: Sequence[StoryboardEntity], language: str = "zh"
) -> str:
    referenced = referenced_entities(shot, entities)
    if not referenced:
        return prompt_label("本镜头未引用已登记资产。", language)
    sections: list[str] = []
    for asset_type, summary_label, detail_label in ASSET_REFERENCE_LABELS:
        category_entities = [
            entity for entity in referenced if entity.asset_type == asset_type
        ]
        if not category_entities:
            continue
        sections.append(
            f"{prompt_label(summary_label, language)}：{_join_values([f'@{{{entity.name}}}' for entity in category_entities])}"
        )
        if asset_type not in getattr(shot, "reference_only_types", ()):
            sections.extend(
                (
                    f"{prompt_label(detail_label, language)}：@{{{entity.name}}}。{entity.description}"
                    for entity in category_entities
                )
            )
    return "\n".join(sections)


_TIMELINE_START_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*s?\s*[-–—]")


def _timeline_start(value: str) -> float:
    match = _TIMELINE_START_RE.match(value)
    return float(match.group(1)) if match else float("inf")


def _format_primary_generation_instruction(
    shot: StoryboardShot, language: str = "zh"
) -> str:
    """把模型最容易漏掉的动作与人声前置到镜头主指令。"""
    actions = "；".join(shot.actions) or prompt_label("保持当前可见状态", language)
    voice_tracks = sorted([*shot.narration, *shot.dialogue], key=_timeline_start)
    voices = "；".join(voice_tracks) or prompt_label(
        "无人物台词、旁白或人物内心 OS", language
    )
    return "\n".join(
        (
            prompt_label("【核心生成指令｜高优先级】", language),
            f"{prompt_label('初始画面：', language)}{shot.visual_prose}",
            f"{prompt_label('动作时间轴：', language)}{actions}",
            f"{prompt_label('人声时间轴：', language)}{voices}",
            f"{prompt_label('同步声音：', language)}{shot.sound_design}",
        )
    )


def _format_prompt_segments(
    segments: Sequence[StoryboardSegment], language: str = "zh", already_rendered: Sequence[str] = ()
) -> list[str]:
    """Render locally numbered segments; never inherit the chapter sequence."""
    parts: list[str] = []
    elapsed = 0.0
    for index, segment in enumerate(segments, start=1):
        end = elapsed + segment.duration
        parts.extend(
            (
                f"{prompt_label('【镜头', language)}{index} · {_duration_token(segment.duration)} · {segment.shot_size_and_camera} · {segment.description}{prompt_label('】', language)}",
                f"{prompt_label('时间范围：', language)}{elapsed:g}s-{end:g}s",
                f"{prompt_label('初始画面：', language)}{segment.visual_prose}",
                f"{prompt_label('运镜：', language)}{segment.camera_movement}",
                *(line for line in segment.actions if line not in already_rendered),
            )
        )
        elapsed = end
    return parts


def format_storyboard_prompt(
    shot: StoryboardShot,
    prompt_language: str = "zh",
    *,
    entities: Sequence[StoryboardEntity] = (),
    strategy: StoryboardStrategyPrompt = CINEMATIC_STORYBOARD_STRATEGY,
    localize_strategy: bool = True,
    generation_timeline: bool = False,
    internal_cuts: Sequence[float] = (),
) -> str:
    """Render one structured shot as the stable professional video prompt."""
    language = normalize_prompt_language(prompt_language)
    from prompts.storyboard_strategies import localized_strategy

    if localize_strategy:
        strategy = localized_strategy(strategy, language)
    duration_token = _duration_token(shot.duration)
    dialogue = "\n".join(shot.dialogue)
    shot_body_parts = [shot.visual_prose, *shot.actions]
    narration = "\n".join(shot.narration)
    if narration:
        shot_body_parts.extend(
            (prompt_label("【旁白 / 内心 OS】", language), narration)
        )
    if dialogue:
        if narration:
            shot_body_parts.append(prompt_label("【人物台词】", language))
        shot_body_parts.append(dialogue)
    shot_body_parts.append(f"{prompt_label('环境音：', language)}{shot.sound_design}")
    segments = getattr(shot, "segments", ())
    if segments:
        details = [
            _format_primary_generation_instruction(shot, language),
            *_format_prompt_segments(segments, language, shot.actions if generation_timeline else ()),
        ]
        if not generation_timeline:
            if narration:
                details.extend([prompt_label("【旁白 / 内心 OS】", language), narration])
            if dialogue:
                details.extend([prompt_label("【人物台词】", language), dialogue])
            details.append(f"{prompt_label('环境音：', language)}{shot.sound_design}")
    else:
        details = [
            f"{prompt_label('【镜头1 · ', language)}{duration_token} · {shot.shot_size_and_camera} · {shot.description}{prompt_label('】', language)}",
            _format_primary_generation_instruction(shot, language),
        ]
        if not generation_timeline:
            details.extend([prompt_label("【详细执行】", language), *shot_body_parts])
    blocking = getattr(shot, "blocking_map", None)
    layout = []
    if blocking and blocking.layout:
        layout.extend(f"C{i} · {camera.framing} · {camera.beat}".rstrip(" ·") for i, camera in enumerate(blocking.cameras, 1))
    elif blocking:
        layout.append(f"{prompt_label('空间定位图（左上 0,0；右下 100,100）', language)} · {blocking.orientation}")
        for asset in blocking.assets:
            end = f" → ({asset.end.x},{asset.end.y})" if asset.end else ""
            layout.append(f"{asset.name} ({asset.x},{asset.y}){end} {asset.facing}".rstrip())
        layout.extend(f"C{i} ({cam.x},{cam.y}) → {cam.target}" for i, cam in enumerate(blocking.cameras, 1))
    prompt = "\n".join(
        (
            prompt_label("【禁止项】", language),
            prompt_label(strategy.prohibitions, language) if strategy.prohibitions else
            _join_values(shot.effect_restrictions, prompt_label("无", language)),
            "",
            prompt_label("【风格定调】", language),
            f"{prompt_label('视觉风格：', language)}{shot.visual_style}",
            f"{prompt_label('摄影规格：', language)}{shot.format_and_look}；{shot.lenses_and_filtration}；{shot.camera_movement}",
            f"{prompt_label('色彩基调：', language)}{shot.lighting_and_atmosphere}；{shot.grade_and_palette}",
            f"{prompt_label('特效禁令：', language)}{_join_values(shot.effect_restrictions)}",
            "",
            prompt_label("【角色 / 道具 / 场景引用】", language),
            _format_asset_references(shot, entities, language),
            "",
            prompt_label("【全局前置条件】", language),
            f"{prompt_label('时间：', language)}{shot.time_setting}",
            f"{prompt_label('环境：', language)}{shot.environment}",
            f"{prompt_label('空间关系：', language)}{shot.spatial_relationships}",
            *layout,
            "",
            prompt_label("【镜头描述】", language),
            *([("镜内切点：" if language == "zh" else "Internal cuts: ") + ", ".join(f"{cut:g}s" for cut in internal_cuts)]
              if internal_cuts else []),
            *details,
            "",
            prompt_label("【转场方式】", language),
            shot.transition,
            "",
            prompt_label("【特效规范】", language),
            f"{prompt_label('禁止：', language)}{_join_values(shot.effect_restrictions)}",
            f"{prompt_label('允许：', language)}{_join_values(shot.allowed_effects, prompt_label('无特殊效果，纯自然光写实拍摄', language))}",
        )
    )
    candidates = _asset_reference_candidates(entities, getattr(shot, "visible_asset_names", None))
    voice_candidates = _asset_reference_candidates(entities)
    protected_voices = []
    for index, voice in enumerate([*shot.narration, *shot.dialogue]):
        prefix, speech = split_storyboard_voice_track(voice)
        placeholder = f"\ue100{index}\ue101"
        protected_voices.append((placeholder, _normalize_asset_reference_text(prefix, voice_candidates) + speech))
        prompt = prompt.replace(voice, placeholder)
    prompt = _normalize_asset_reference_text(prompt, candidates)
    for placeholder, voice in protected_voices:
        prompt = prompt.replace(placeholder, voice)
    return prompt


def _strip_braced_mentions(value: object) -> str:
    text = str(value or "").strip()
    return _BRACED_REFERENCE_PATTERN.sub(lambda m: m.group(1).split("#", 1)[0], text)


def _clean_parenthesized_opening(value: object) -> str:
    text = _strip_braced_mentions(value)
    while len(text) >= 2 and ((text[0] == "（" and text[-1] == "）") or (text[0] == "(" and text[-1] == ")")):
        text = text[1:-1].strip()
    return text.rstrip("。.")


def _clean_bracketed_tone(value: object) -> str:
    text = _strip_braced_mentions(value)
    while len(text) >= 2 and ((text[0] == "[" and text[-1] == "]") or (text[0] == "【" and text[-1] == "】")):
        text = text[1:-1].strip()
    return text


def _director_1_5_reference_candidates(
    entities: Sequence[StoryboardEntity],
) -> list[tuple[str, str]]:
    """Build unambiguous asset-name/alias -> canonical entity.name pairs, including unique variant base names."""
    base_candidates = dict(_asset_reference_candidates(entities))
    base_owners: dict[str, set[str]] = defaultdict(set)
    for entity in entities:
        canonical = _safe_canonical_asset_name(entity.name)
        if not canonical or "#" not in canonical:
            continue
        base = _safe_automatic_alias(canonical.split("#", 1)[0])
        if base:
            base_owners[base].add(canonical)
    for base, owners in base_owners.items():
        if base not in base_candidates and len(owners) == 1:
            base_candidates[base] = next(iter(owners))
    return sorted(base_candidates.items(), key=lambda item: (-len(item[0]), item[0]))


def format_director_1_5_cut_dialogue(
    cut: dict,
    language: str = "zh",
    person_candidates: Sequence[tuple[str, str]] = (),
) -> str:
    lang = normalize_prompt_language(language)
    mode = str(cut.get("dialogue_mode") or "none").strip().lower()
    raw_text = _strip_braced_mentions(cut.get("dialogue_text") or "")
    if len(raw_text) >= 2 and ((raw_text[0] == "“" and raw_text[-1] == "”") or (raw_text[0] == '"' and raw_text[-1] == '"')):
        raw_text = raw_text[1:-1].strip()
    if mode == "none" or not raw_text:
        return "None" if lang == "en" else "无对白"
    tone = _clean_bracketed_tone(cut.get("dialogue_tone") or "")
    tone_prefix = f"[{tone}] " if tone else ""
    speaker = _strip_braced_mentions(
        cut.get("resolved_speaker")
        or cut.get("dialogue_speaker")
        or (cut.get("offscreen_source") if mode == "offscreen" else "")
        or ""
    )
    if mode == "narration" or speaker in {"旁白", "Narrator"}:
        speaker_label = "Narrator" if lang == "en" else "旁白"
    else:
        speaker_ref = (
            _normalize_asset_reference_text(speaker, person_candidates)
            if speaker and person_candidates
            else speaker
        )
        base = speaker_ref or ("Character" if lang == "en" else "角色")
        if mode == "os":
            speaker_label = f"{base} (Inner OS)" if lang == "en" else f"{base}(内心OS)"
        elif mode == "offscreen":
            speaker_label = f"{base} (off-screen)" if lang == "en" else f"{base}(画外)"
        else:
            speaker_label = base
    return f"{tone_prefix}{speaker_label}: {raw_text}"


def format_director_1_5_prompt(
    raw_shot: dict,
    cuts: Sequence[dict],
    referenced: Sequence[StoryboardEntity],
    prompt_language: str = "zh",
    *,
    default_style_label: str = "",
    visual_style_anchor: str = "",
    allow_bgm: bool = False,
    allow_subtitles: bool = False,
) -> str:
    """Render a Director 1.5 multi-cut storyboard into the 4-block production prompt."""
    lang = normalize_prompt_language(prompt_language)
    style_label = _strip_braced_mentions(raw_shot.get("style_label") or "") or default_style_label or (
        "Cinematic" if lang == "en" else "电影感"
    )
    lines: list[str] = [
        f"Visual Style: {style_label}" if lang == "en" else f"画风: {style_label}",
        "",
        "### Asset References" if lang == "en" else "### 素材引用",
    ]
    persons = [e for e in referenced if e.asset_type == "人物"]
    scenes = [e for e in referenced if e.asset_type == "场景"]
    props = [e for e in referenced if e.asset_type == "物品"]
    all_candidates = _director_1_5_reference_candidates(referenced)
    person_candidates = _director_1_5_reference_candidates(persons)
    scene_candidates = _director_1_5_reference_candidates(scenes)

    if persons:
        lines.append("[Characters]" if lang == "en" else "【人物】")
        for entity in persons:
            display = entity.name.split("#", 1)[0]
            lines.append(
                f"<{display}> corresponds to @{{{entity.name}}}; use appearance, hairstyle, and clothing only."
                if lang == "en"
                else f"<{display}>对应@{{{entity.name}}}，只采用外貌、发型和服装。"
            )
    if scenes:
        lines.append("[Scenes]" if lang == "en" else "【场景】")
        for entity in scenes:
            display = entity.name.split("#", 1)[0]
            lines.append(
                f"<{display}> references @{{{entity.name}}}; use spatial layout, architecture, and lighting only, excluding any people in the image."
                if lang == "en"
                else f"<{display}>参考@{{{entity.name}}}，只采用空间布局、建筑和光线，不采用图中人物。"
            )
    if props:
        lines.append("[Props]" if lang == "en" else "【道具】")
        for entity in props:
            display = entity.name.split("#", 1)[0]
            lines.append(
                f"<{display}> corresponds to @{{{entity.name}}}; use structure, material, and color only."
                if lang == "en"
                else f"<{display}>对应@{{{entity.name}}}，只采用结构、材质和颜色。"
            )
    if not (persons or scenes or props):
        lines.append("No registered assets referenced in this segment." if lang == "en" else "本分镜未引用已登记资产。")

    anchor = _strip_braced_mentions(visual_style_anchor or raw_shot.get("visual_style_anchor") or "").strip().rstrip(".,; ")
    scene_tail = _strip_braced_mentions(raw_shot.get("visual_aesthetic") or "").strip()
    if anchor and scene_tail:
        if scene_tail.lower().startswith(anchor.lower()):
            rest = scene_tail[len(anchor):].lstrip(".,; ")
        else:
            rest = scene_tail.lstrip(".,; ")
        if rest and rest[0].isupper() and (len(rest) == 1 or not rest[1].isupper()):
            rest = rest[0].lower() + rest[1:]
        aesthetic = f"{anchor}, {rest}" if rest else anchor
    else:
        aesthetic = anchor or scene_tail
    if aesthetic and not aesthetic.endswith("."):
        aesthetic += "."
    lighting = _strip_braced_mentions(raw_shot.get("environment_lighting") or "")
    blocking = _normalize_asset_reference_text(
        _strip_braced_mentions(raw_shot.get("character_blocking") or ""),
        all_candidates,
    )
    summary = _normalize_asset_reference_text(
        _strip_braced_mentions(raw_shot.get("content_summary") or ""),
        all_candidates,
    )
    tone = _strip_braced_mentions(raw_shot.get("emotional_tone") or "")
    requirements = _strip_braced_mentions(raw_shot.get("continuity_requirements") or "") or (
        "Maintain a consistent axis and eyeline direction. Keep the frame clean."
        if lang == "en"
        else "保持轴线和视线方向一致，画面干净。"
    )

    lines.extend([
        "",
        "### Visual Description" if lang == "en" else "### 画面描写",
        "",
        f"[Visual Aesthetic]: {aesthetic}" if lang == "en" else f"[画面美学风格]：{aesthetic}",
        "",
        f"[Environment and Lighting]: {lighting}" if lang == "en" else f"[环境光影]：{lighting}",
        "",
        f"[Character Blocking]: {blocking}" if lang == "en" else f"[人物站位]：{blocking}",
        "",
        f"[Content Summary]: {summary}" if lang == "en" else f"[内容概述]：{summary}",
        "",
        f"[Emotional Tone]: {tone}" if lang == "en" else f"[情绪氛围]：{tone}",
        "",
        f"[Requirements]: {requirements}" if lang == "en" else f"[要求]：{requirements}",
    ])

    for cut in cuts:
        cut_no = int(cut.get("cut_number") or 1)
        tod = _strip_braced_mentions(cut.get("time_of_day") or "")
        loc = _normalize_asset_reference_text(
            _strip_braced_mentions(cut.get("location") or ""),
            scene_candidates or all_candidates,
        )
        dur_token = _duration_token(float(cut.get("duration") or 2.5))
        size = _strip_braced_mentions(cut.get("shot_size") or "")
        angle = _strip_braced_mentions(cut.get("camera_angle") or "")
        move = _strip_braced_mentions(cut.get("camera_movement") or "")
        opening = _normalize_asset_reference_text(
            _clean_parenthesized_opening(cut.get("opening_state") or ""),
            all_candidates,
        )
        action = _normalize_asset_reference_text(
            _strip_braced_mentions(cut.get("visual_action") or ""),
            all_candidates,
        )
        note = _strip_braced_mentions(cut.get("note") or "")
        mode = str(cut.get("dialogue_mode") or "none").strip().lower()
        if mode == "os" and note in {"", "无", "None"}:
            note = "Inner monologue (OS)" if lang == "en" else "内心独白（OS）"
        elif not note:
            note = "None" if lang == "en" else "无"
        dialogue_line = format_director_1_5_cut_dialogue(cut, lang, person_candidates)
        sfx = _strip_braced_mentions(cut.get("sound_effects") or "") or ("None" if lang == "en" else "无")
        visual_body = (
            (f"({opening}) {action}".strip() if opening else action)
            if lang == "en"
            else (f"（{opening}）{action}" if opening else action)
        )
        lines.append("")
        if lang == "en":
            scene_field = f"Scene: {tod}" if tod else "Scene:"
            lines.extend([
                f"Shot: {cut_no} | {scene_field} | {loc} | {dur_token} | {size} | {angle} | {move} | {visual_body} | Note: {note}",
                f"Dialogue: {dialogue_line}",
                f"Sound Effects: {sfx}",
            ])
        else:
            lines.extend([
                f"镜号：{cut_no} | 场次：{tod} | {loc} | {dur_token} | {size} | {angle} | {move} | {visual_body} | 备注：{note}",
                f"台词：{dialogue_line}",
                f"音效：{sfx}",
            ])

    lines.append("")
    if lang == "en":
        lines.extend([
            "Strong Constraints:",
            "[Consistency]: Keep <character identities, headcount, costumes, prop ownership, spatial orientation, and voice mapping> stable.",
            "[No Twin Duplication]: Keep only a single instance of each character per frame; never duplicate characters or generate twin/clone artifacts!",
        ])
        if not allow_subtitles and not allow_bgm:
            lines.append("[No Subtitles or BGM]: Do not render any subtitles or text overlays; keep pure visuals without any BGM or musical score.")
        elif not allow_subtitles:
            lines.append("[No Subtitles]: Do not render any subtitles, text overlays, or watermarks.")
        elif not allow_bgm:
            lines.append("[No BGM]: Do not include any background music or non-diegetic score.")
    else:
        lines.extend([
            "强约束内容：",
            "【必须保持一致】：保持<人物身份、数量、服装、道具归属、空间方向和声音关系>稳定。",
            "【禁止双胞胎效果】：视频同一画面中仅保留单个对应人物，不出现人物重复复刻，禁止生成同款分身、双胞胎效果！！！",
        ])
        if not allow_subtitles and not allow_bgm:
            lines.append("【禁止字幕、配乐】：视频全程禁止出现任何字幕，禁止文字叠加，必须是纯画面；禁止出现任何bgm，禁止配乐。")
        elif not allow_subtitles:
            lines.append("【禁止字幕】：视频全程禁止出现任何字幕，禁止文字叠加，必须是纯画面。")
        elif not allow_bgm:
            lines.append("【禁止配乐】：视频全程禁止出现任何bgm，禁止配乐。")
    return "\n".join(lines)
