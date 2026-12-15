"""Deterministic conversion and rendering of an already constrained storyboard response."""

import math
from difflib import SequenceMatcher

from prompts.storyboard import (
    format_director_1_5_prompt,
    format_storyboard_prompt,
    normalized_storyboard_reference_fields,
)
from prompts.text_tasks import render_timed_action, render_timed_speech
from schemas.scene import ScenePromptSegment
from schemas.agent_workflow import SkillShot, SkillStoryboard
from services.storyboard.blocking_diagram import build
from utils.messages import localized_message


def blocking_map(data):
    """The model writes the plan; keep it drawable or store no plan at all."""
    return build(data)


def _resembles_scene_name(written, registered):
    """One typo or one omitted interior qualifier, corroborated separately by the environment."""
    if min(len(written), len(registered)) < 3 or '#' in written or '#' in registered:
        return False
    changes = [op for op in SequenceMatcher(None, written, registered, autojunk=False).get_opcodes()
               if op[0] != 'equal']
    if len(changes) != 1:
        return False
    kind, start, end, left, right = changes[0]
    return max(end - start, right - left) == 1 or (kind == 'insert' and 0 < start < len(written))


def _resolve_scene_names(names, unknown, environment, entities):
    corrections = {}
    for name in unknown:
        matches = [entity for entity in entities if name in entity.aliases]
        if not matches:
            matches = [entity for entity in entities if _resembles_scene_name(name, entity.name)]
            if len(matches) != 1 or matches[0].name != environment:
                continue
        if len(matches) == 1 and matches[0].asset_type == '场景' and '#' not in name:
            corrections[name] = matches[0].name
    unresolved = unknown - corrections.keys()
    if unresolved:
        raise ValueError(localized_message('出镜名单含未登记的资产或形态：{p0}', p0='、'.join(sorted(unresolved))))
    # Temporary aliases also normalize markers in this shot without changing the asset catalog.
    aliases = {}
    for name, canonical in corrections.items():
        aliases.setdefault(canonical, []).append(name)
    shot_entities = [entity.model_copy(update={'aliases': [*entity.aliases, *aliases[entity.name]]})
                     if entity.name in aliases else entity for entity in entities]
    return list(dict.fromkeys(corrections.get(name, name) for name in names)), shot_entities


def _match_scene_entity(location: str, entities) -> str | None:
    loc = (location or '').strip().removeprefix('@{').removesuffix('}')
    if not loc:
        return None
    scene_entities = [e for e in entities if e.asset_type == '场景']
    for entity in scene_entities:
        if loc == entity.name or loc in entity.aliases:
            return entity.name
    for entity in scene_entities:
        if _resembles_scene_name(loc, entity.name):
            return entity.name
    return None


def _storyboard_director_1_5_result(
    payload,
    language,
    entities,
    strategy,
    *,
    duration_range: tuple[int, int] | list[int] | None = None,
    default_style_label: str = '',
    locked_visual_style_anchor: str = '',
    audiovisual_settings: dict | None = None,
):
    known = {entity.name for entity in entities}
    style_anchor = (locked_visual_style_anchor or str(payload.get('visual_style_anchor') or '')).strip().rstrip('.,; ')
    entity_by_name = {entity.name: entity for entity in entities}
    person_names = {entity.name for entity in entities if entity.asset_type == '人物'}
    alias_hits: dict[str, list[str]] = {}
    for entity in entities:
        if entity.asset_type == '人物':
            base_name = entity.name.split('#', 1)[0]
            for candidate in (base_name, *(getattr(entity, 'aliases', ()) or ())):
                cleaned = str(candidate or '').strip()
                if cleaned and cleaned not in person_names:
                    alias_hits.setdefault(cleaned, []).append(entity.name)
    unambiguous_person_alias = {alias: targets[0] for alias, targets in alias_hits.items() if len(set(targets)) == 1}
    min_dur = int(duration_range[0]) if duration_range and len(duration_range) >= 2 else 1
    max_dur = int(duration_range[1]) if duration_range and len(duration_range) >= 2 else 45
    allow_bgm = bool((audiovisual_settings or {}).get('allow_bgm'))
    allow_subtitles = bool((audiovisual_settings or {}).get('allow_subtitles'))

    shots = []
    current_scene_key = None
    next_cut_no = 1

    for number, raw in enumerate(payload['shots'], 1):
        raw_cuts = list(raw.get('cuts') or [])
        primary_loc = (raw_cuts[0].get('location') if raw_cuts else '') or ''
        names = list(dict.fromkeys(raw.get('visible_asset_names') or []))
        shot_entities = entities
        if unknown := set(names) - known:
            names, shot_entities = _resolve_scene_names(names, unknown, primary_loc, entities)
            entity_by_name = {entity.name: entity for entity in shot_entities}

        scene_key = (raw.get('source_scene_number') or '').strip() or f'__shot_{number}'
        if scene_key != current_scene_key:
            current_scene_key = scene_key
            next_cut_no = 1

        normalized_cuts = []
        actions_rendered = []
        dialogue_rendered = []
        narration_rendered = []
        segments = []
        sfx_items = []
        elapsed = 0.0

        # Ensure speaking characters and matched cut locations are included in visible_asset_names
        extra_names: list[str] = []
        for cut in raw_cuts:
            cut_no = next_cut_no
            next_cut_no += 1
            cut_dur = max(0.5, float(cut.get('duration') or 2.5))
            start_t = round(elapsed, 2)
            end_t = round(elapsed + cut_dur, 2)
            elapsed = end_t

            matched_scene = _match_scene_entity(str(cut.get('location') or ''), shot_entities)
            display_loc = (matched_scene.split('#', 1)[0] if matched_scene else str(cut.get('location') or '').strip())
            if matched_scene and matched_scene not in names and matched_scene not in extra_names:
                extra_names.append(matched_scene)

            mode = str(cut.get('dialogue_mode') or 'none').strip().lower()
            d_text = str(cut.get('dialogue_text') or '').strip()
            d_tone = str(cut.get('dialogue_tone') or '').strip()
            raw_speaker = (cut.get('dialogue_speaker') or '').strip() if cut.get('dialogue_speaker') else ''
            offscreen_src = (cut.get('offscreen_source') or '').strip() if cut.get('offscreen_source') else ''
            if raw_speaker in unambiguous_person_alias:
                raw_speaker = unambiguous_person_alias[raw_speaker]

            resolved_speaker = ''
            if mode != 'none' and d_text:
                if mode == 'narration' or (mode == 'offscreen' and raw_speaker in {'旁白', 'Narrator'}):
                    resolved_speaker = 'Narrator' if language == 'en' else '旁白'
                elif mode in {'onscreen', 'os'}:
                    if person_names and raw_speaker not in person_names:
                        raise ValueError(f'画内对白或内心独白必须引用已登记角色: {raw_speaker or offscreen_src or "null"}')
                    resolved_speaker = raw_speaker
                elif mode == 'offscreen':
                    if raw_speaker in person_names:
                        resolved_speaker = raw_speaker
                    elif offscreen_src in person_names:
                        resolved_speaker = offscreen_src
                    elif offscreen_src in unambiguous_person_alias:
                        resolved_speaker = unambiguous_person_alias[offscreen_src]
                    elif offscreen_src:
                        resolved_speaker = offscreen_src
                    elif not person_names and raw_speaker:
                        resolved_speaker = raw_speaker
                    else:
                        raise ValueError('画外对白必须绑定已登记角色或填写 offscreen_source 声源名称')

            if resolved_speaker and resolved_speaker in entity_by_name and resolved_speaker not in names and resolved_speaker not in extra_names:
                extra_names.append(resolved_speaker)

            opening = str(cut.get('opening_state') or '').strip()
            action_txt = str(cut.get('visual_action') or '').strip()

            normalized_cut = {
                **cut,
                'cut_number': cut_no,
                'duration': cut_dur,
                'location': display_loc,
                'dialogue_speaker': resolved_speaker if resolved_speaker in person_names or resolved_speaker in {'旁白', 'Narrator'} else None,
                'resolved_speaker': resolved_speaker,
            }
            normalized_cuts.append(normalized_cut)

            combined_visual = f'（{opening}）{action_txt}' if opening else action_txt
            actions_rendered.append(render_timed_action({'start': start_t, 'end': end_t, 'text': combined_visual}))

            if mode != 'none' and d_text:
                speech_item = {
                    'start': start_t,
                    'end': end_t,
                    'speaker': resolved_speaker or ('Narrator' if language == 'en' else '旁白'),
                    'delivery': f'内心OS，{d_tone}' if mode == 'os' and d_tone else ('内心OS' if mode == 'os' else d_tone),
                    'text': d_text,
                }
                if mode in {'os', 'narration'} or resolved_speaker in {'旁白', 'Narrator'}:
                    narration_rendered.append(render_timed_speech(speech_item, language))
                else:
                    dialogue_rendered.append(render_timed_speech(speech_item, language))

            sfx = str(cut.get('sound_effects') or '').strip()
            if sfx and sfx not in {'无', 'None', 'none'}:
                sfx_items.append(sfx)

            segments.append(ScenePromptSegment.model_construct(
                duration=cut_dur,
                description=f"镜号{cut_no} · {cut.get('note') or '常规'}" if cut.get('note') not in (None, '', '无', 'None') else f"镜号{cut_no}",
                shot_size_and_camera=f"{cut.get('shot_size') or ''} · {cut.get('camera_angle') or ''}".strip(' ·'),
                visual_prose=opening or combined_visual,
                actions=[action_txt] if action_txt else [combined_visual],
                camera_movement=str(cut.get('camera_movement') or '固定'),
            ))

        merged_names = [*names, *extra_names]
        # Preserve canonical entity category ordering (人物 -> 场景 -> 物品) while keeping shot mention priority
        referenced = [entity_by_name[n] for n in merged_names if n in entity_by_name]

        total_seconds = elapsed if normalized_cuts else float(raw.get('duration') or 15)
        rounded_duration = max(min_dur, min(max_dur, int(math.floor(total_seconds + 0.5))))

        first_cut = normalized_cuts[0] if normalized_cuts else {}
        title = str(raw.get('title') or '').strip()
        summary = str(raw.get('content_summary') or '').strip()
        full_description = f'{title}：{summary}' if title and summary and not summary.startswith(title) else (summary or title)

        rendered_prompt = format_director_1_5_prompt(
            raw,
            normalized_cuts,
            referenced,
            language,
            default_style_label=default_style_label,
            visual_style_anchor=style_anchor,
            allow_bgm=allow_bgm,
            allow_subtitles=allow_subtitles,
        )

        shot = SkillShot.model_construct(
            sequence=number,
            duration=f'{rounded_duration:g}s',
            description=full_description,
            shot_size_and_camera=f"{first_cut.get('shot_size') or '中景'} · {first_cut.get('camera_angle') or '平视'}",
            visual_style=str(raw.get('style_label') or default_style_label or '电影感'),
            effect_restrictions=['禁止双胞胎分身', '禁止字幕水印', '禁止背景配乐'],
            time_setting=str(first_cut.get('time_of_day') or ''),
            environment=str(first_cut.get('location') or ''),
            spatial_relationships=str(raw.get('character_blocking') or ''),
            visual_prose=f"（{first_cut.get('opening_state')}）{first_cut.get('visual_action')}" if first_cut.get('opening_state') else str(first_cut.get('visual_action') or summary),
            actions=actions_rendered,
            format_and_look=(
                f"{style_anchor}, {str(raw.get('visual_aesthetic') or '').strip().lstrip('.,; ')}"
                if style_anchor and str(raw.get('visual_aesthetic') or '').strip() and not str(raw.get('visual_aesthetic') or '').strip().lower().startswith(style_anchor.lower())
                else (style_anchor or str(raw.get('visual_aesthetic') or ''))
            ),
            lenses_and_filtration=str(raw.get('emotional_tone') or ''),
            lighting_and_atmosphere=str(raw.get('environment_lighting') or ''),
            grade_and_palette=str(raw.get('emotional_tone') or ''),
            camera_movement=str(first_cut.get('camera_movement') or '固定'),
            sound_design='；'.join(dict.fromkeys(sfx_items)) or ('None' if language == 'en' else '无'),
            narration=narration_rendered,
            dialogue=dialogue_rendered,
            transition=str(raw.get('transition') or ''),
            allowed_effects=[],
            visible_asset_names=merged_names,
            source_scene_number=raw.get('source_scene_number'),
            duration_split_part=raw.get('duration_split_part'),
            segments=segments,
            blocking_map=blocking_map(raw.get('blocking_map')),
            reference_only_types=['人物', '场景', '物品'],
            prompt=rendered_prompt,
        )
        shots.append(shot)
    return SkillStoryboard.model_construct(shots=shots)


def storyboard_result(
    payload,
    language,
    entities,
    strategy,
    *,
    duration_range: tuple[int, int] | list[int] | None = None,
    default_style_label: str = '',
    locked_visual_style_anchor: str = '',
    audiovisual_settings: dict | None = None,
):
    first = (payload.get('shots') or [None])[0]
    if isinstance(first, dict) and 'cuts' in first:
        return _storyboard_director_1_5_result(
            payload,
            language,
            entities,
            strategy,
            duration_range=duration_range,
            default_style_label=default_style_label,
            locked_visual_style_anchor=locked_visual_style_anchor,
            audiovisual_settings=audiovisual_settings,
        )
    known = {entity.name for entity in entities}
    shots = []
    for number, raw in enumerate(payload['shots'], 1):
        # Asset ownership is a persistence boundary, not a formatting or editorial check.
        names = raw['visible_asset_names']
        shot_entities = entities
        if unknown := set(names) - known:
            names, shot_entities = _resolve_scene_names(names, unknown, raw['environment'], entities)
        shot = SkillShot.model_construct(**{**raw, 'visible_asset_names': names, 'sequence': number, 'duration': f'{raw["duration"]:g}s',
            'actions': [render_timed_action(value) for value in raw['actions']],
            'narration': [render_timed_speech(value, language) for value in raw['narration']],
            'dialogue': [render_timed_speech(value, language) for value in raw['dialogue']],
            'segments': [ScenePromptSegment.model_construct(**value) for value in raw['segments']],
            'blocking_map': blocking_map(raw['blocking_map']), 'reference_only_types': ['人物', '场景', '物品']})
        shot = shot.model_copy(update=normalized_storyboard_reference_fields(shot, shot_entities))
        shot.prompt = format_storyboard_prompt(shot, language, entities=shot_entities, strategy=strategy)
        shots.append(shot)
    return SkillStoryboard.model_construct(shots=shots)
