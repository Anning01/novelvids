"""Deterministic local normalization for unambiguous storyboard tool inputs."""

from __future__ import annotations

import re


_EMPTY_LIST_PLACEHOLDER_RE = re.compile(
    r'^(?:无|没有|空|无对白|无台词|无旁白|无独白|无内心独白|无人物台词|无特殊效果|none|null|n/a|nil|-+|—+)[。.\s]*$',
    re.IGNORECASE,
)

_LEADING_RANGE_RE = re.compile(
    r'^\s*[\[【(（]?\s*(\d+(?:\.\d+)?)\s*(?:秒|s|sec)?\s*[-–—~至到]\s*(\d+(?:\.\d+)?)\s*(?:秒|s|sec)?\s*[\]】)）]?\s*(?:[:：]\s*|\s+)(.+)$',
    re.IGNORECASE | re.DOTALL,
)
_LEADING_POINT_RE = re.compile(
    r'^\s*[\[【(（]?\s*(\d+(?:\.\d+)?)\s*(?:秒|s|sec)\s*[\]】)）]?\s*[:：]\s*(.+)$',
    re.IGNORECASE | re.DOTALL,
)
_SEGMENT_OWNED_NUMBER_RE = re.compile(r'^(?:【|\[)?\s*镜头\s*[0-9一二三四五六七八九十]+\s*(?:[·：:】\]]\s*)?')
_BRACED_ENTITY_RE = re.compile(r'@\{([^{}]+)\}')
_BARE_AT_ENTITY_RE = re.compile(r'@([\w\u4e00-\u9fff·]+)')

_STRUCTURE_ONLY_KEYS = (
    'visible_asset_names',
    'reference_only_types',
    'shot_size_and_camera',
    'visual_style',
    'effect_restrictions',
    'time_setting',
    'environment',
    'spatial_relationships',
    'visual_prose',
    'actions',
    'format_and_look',
    'lenses_and_filtration',
    'lighting_and_atmosphere',
    'grade_and_palette',
    'camera_movement',
    'sound_design',
    'narration',
    'dialogue',
    'transition',
    'allowed_effects',
    'source_scene_number',
    'duration_split_part',
    'blocking_map',
    'segments',
)


def format_sec(seconds: float) -> str:
    clamped = round(max(0.0, float(seconds)), 2)
    return f'{int(clamped)}s' if clamped.is_integer() else f'{clamped:g}s'


def parse_duration_seconds(raw: object, default: float = 5.0) -> float:
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return float(raw)
    if isinstance(raw, str):
        cleaned = raw.strip().lower().removesuffix('秒').removesuffix('sec').removesuffix('s').strip()
        try:
            return float(cleaned)
        except ValueError:
            return default
    return default


def coerce_string_list(value: object, *, split_semicolons: bool = False, drop_placeholders: bool = False) -> object:
    if isinstance(value, list):
        items = [str(item).strip() for item in value if item is not None and str(item).strip()]
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            items = []
        else:
            pattern = r'[\n;；]+' if split_semicolons else r'\n+'
            items = [part.strip() for part in re.split(pattern, text) if part.strip()]
    else:
        return value
    if drop_placeholders:
        items = [item for item in items if not _EMPTY_LIST_PLACEHOLDER_RE.match(item)]
    return items


def parse_leading_interval(line: str) -> tuple[tuple[float, float] | None, str]:
    text = line.strip()
    match = _LEADING_RANGE_RE.match(text)
    if match:
        start, end = float(match.group(1)), float(match.group(2))
        body = match.group(3).strip()
        if end < start:
            start, end = end, start
        if abs(end - start) < 1e-4:
            end = round(start + 0.5, 2)
        return (start, end), body
    point = _LEADING_POINT_RE.match(text)
    if point:
        start = float(point.group(1))
        return (start, round(start + 1.0, 2)), point.group(2).strip()
    return None, text


def _even_intervals(count: int, duration: float) -> list[tuple[float, float]]:
    if count <= 0:
        return []
    result: list[tuple[float, float]] = []
    for idx in range(count):
        start = round(duration * idx / count, 2)
        end = round(duration, 2) if idx == count - 1 else round(duration * (idx + 1) / count, 2)
        if end <= start:
            end = min(round(duration, 2), round(start + 0.1, 2))
        result.append((start, end))
    return result


def _clamp_interval(start: float, end: float, duration: float) -> tuple[float, float]:
    dur = round(max(0.2, float(duration)), 2)
    s = max(0.0, min(round(start, 2), round(dur - 0.1, 2)))
    e = max(round(s + 0.1, 2), min(round(end, 2), dur))
    return s, e


def normalize_action_lines(
    lines: list[str],
    duration: float,
    *,
    rescale_from: float | None = None,
) -> list[str]:
    cleaned = [line.strip() for line in lines if isinstance(line, str) and line.strip()]
    if not cleaned:
        return []
    dur = max(1.0, float(duration))
    parsed = [parse_leading_interval(line) for line in cleaned]

    if all(iv is not None for iv, _ in parsed):
        intervals = [iv for iv, _ in parsed if iv is not None]
        max_end = max(e for _, e in intervals)
        if rescale_from is not None and rescale_from > 0 and abs(dur - rescale_from) > 1e-3:
            scale = dur / float(rescale_from)
            intervals = [(s * scale, e * scale) for s, e in intervals]
        elif max_end > dur + 1e-3:
            scale = dur / max_end
            intervals = [(s * scale, e * scale) for s, e in intervals]
    elif not any(iv is not None for iv, _ in parsed):
        intervals = _even_intervals(len(parsed), dur)
    else:
        even = _even_intervals(len(parsed), dur)
        raw_intervals = [iv if iv is not None else even[idx] for idx, (iv, _) in enumerate(parsed)]
        max_end = max(e for _, e in raw_intervals)
        scale = (dur / max_end) if max_end > dur + 1e-3 else 1.0
        intervals = [(s * scale, e * scale) for s, e in raw_intervals]

    result: list[str] = []
    for (s, e), (_, body) in zip(intervals, parsed):
        cs, ce = _clamp_interval(s, e, dur)
        result.append(f'{format_sec(cs)}-{format_sec(ce)}: {body}')
    return result


def _split_speaker_and_speech(text: str) -> tuple[str, str] | None:
    depth = 0
    for idx, ch in enumerate(text):
        if ch in '（(':
            depth += 1
        elif ch in '）)':
            depth = max(0, depth - 1)
        elif ch in ':：' and depth == 0:
            speaker = text[:idx].strip()
            speech = text[idx + 1:].strip()
            if speaker:
                return speaker, speech
            break
    return None


def _strip_speech_mentions(speech: str) -> str:
    without_braced = _BRACED_ENTITY_RE.sub(lambda m: m.group(1).split('#', 1)[0].strip(), speech)
    return _BARE_AT_ENTITY_RE.sub(r'\1', without_braced).strip()


def normalize_voice_body(body: str, *, default_speaker: str) -> str:
    raw = body.strip()
    if not raw or _EMPTY_LIST_PLACEHOLDER_RE.match(raw):
        return ''
    split = _split_speaker_and_speech(raw)
    if split is not None:
        speaker, speech = split
    else:
        quoted = re.match(
            r'^([^\s“"「『：:]+(?:\s*[（(][^）)]*[）)])?)\s*[“"「『](.+?)[”"」』][。！？!?…\s]*$',
            raw,
            re.DOTALL,
        )
        if quoted:
            speaker, speech = quoted.group(1).strip(), quoted.group(2).strip()
        elif default_speaker != '旁白':
            spaced = re.match(
                r'^(@?\{?[\w\u4e00-\u9fff·]{1,16}\}?(?:\s*[（(][^）)]*[）)])?)\s+(.+)$',
                raw,
                re.DOTALL,
            )
            if spaced:
                speaker, speech = spaced.group(1).strip(), spaced.group(2).strip()
            else:
                speaker, speech = default_speaker, raw
        else:
            speaker, speech = default_speaker, raw

    speaker_clean = speaker.strip()
    base_speaker = re.split(r'[（(]', speaker_clean, maxsplit=1)[0].strip().removeprefix('@{').removesuffix('}')
    if not base_speaker:
        speaker_clean = default_speaker
    clean_speech = _strip_speech_mentions(speech)
    if not any(ch.isalnum() for ch in clean_speech):
        return ''
    return f'{speaker_clean}：{clean_speech}'


def normalize_voice_tracks(
    narration: list[str],
    dialogue: list[str],
    duration: float,
    *,
    rescale_from: float | None = None,
) -> tuple[list[str], list[str]]:
    dur = max(1.0, float(duration))
    entries: list[dict] = []
    for kind, source, default_speaker in (
        ('narration', narration, '旁白'),
        ('dialogue', dialogue, '角色'),
    ):
        for idx, raw_line in enumerate(source):
            if not isinstance(raw_line, str) or not raw_line.strip():
                continue
            iv, rest = parse_leading_interval(raw_line)
            normalized_body = normalize_voice_body(rest, default_speaker=default_speaker)
            if not normalized_body:
                continue
            entries.append({
                'kind': kind,
                'idx': idx,
                'iv': iv,
                'body': normalized_body,
            })

    if not entries:
        return [], []

    if rescale_from is not None and rescale_from > 0 and abs(dur - rescale_from) > 1e-3:
        scale = dur / float(rescale_from)
        for item in entries:
            if item['iv'] is not None:
                s, e = item['iv']
                item['iv'] = (s * scale, e * scale)

    all_timed = all(item['iv'] is not None for item in entries)
    needs_repack = not all_timed
    if all_timed:
        ordered = sorted(entries, key=lambda it: (it['iv'][0], it['iv'][1]))
        max_end = max(it['iv'][1] for it in ordered)
        has_overlap = any(
            curr['iv'][0] < prev['iv'][1] - 1e-3
            for prev, curr in zip(ordered, ordered[1:])
        )
        has_invalid = any(it['iv'][0] < 0 or it['iv'][1] <= it['iv'][0] for it in ordered)
        if has_invalid or has_overlap:
            needs_repack = True
        elif max_end > dur + 1e-3:
            scale = dur / max_end
            for item in ordered:
                s, e = item['iv']
                item['iv'] = (s * scale, e * scale)
            if any(
                round(curr['iv'][0], 2) < round(prev['iv'][1], 2) - 1e-3
                for prev, curr in zip(ordered, ordered[1:])
            ):
                needs_repack = True

    if needs_repack:
        ordered = sorted(
            enumerate(entries),
            key=lambda pair: (pair[1]['iv'][0] if pair[1]['iv'] is not None else float('inf'), pair[0]),
        )
        weights = [
            max(0.4, (item['iv'][1] - item['iv'][0]) if item['iv'] is not None else dur / len(entries))
            for _, item in ordered
        ]
        total_weight = sum(weights) or float(len(entries))
        cursor = 0.0
        for pos, ((_, item), weight) in enumerate(zip(ordered, weights)):
            span = dur - cursor if pos == len(ordered) - 1 else round(dur * weight / total_weight, 2)
            span = max(0.1, span)
            end = round(dur, 2) if pos == len(ordered) - 1 else min(round(dur - 0.1 * (len(ordered) - 1 - pos), 2), round(cursor + span, 2))
            if end <= cursor:
                end = min(round(dur, 2), round(cursor + 0.1, 2))
            item['iv'] = (round(cursor, 2), end)
            cursor = end

    out_narration: list[str] = []
    out_dialogue: list[str] = []
    for item in entries:
        s, e = _clamp_interval(item['iv'][0], item['iv'][1], dur)
        formatted = f"{format_sec(s)}-{format_sec(e)}: {item['body']}"
        if item['kind'] == 'narration':
            out_narration.append(formatted)
        else:
            out_dialogue.append(formatted)
    return out_narration, out_dialogue


def normalize_segments_list(
    raw_segments: object,
    duration: float,
    *,
    strip_numbering: bool = True,
) -> object:
    if not isinstance(raw_segments, list) or not raw_segments:
        return raw_segments
    dur = round(max(1.0, float(duration)), 2)
    normalized: list[dict] = []
    raw_durations: list[float] = []
    inline_shot_num_re = re.compile(r'[（(【\[]?\s*镜头\s*[0-9一二三四五六七八九十]+\s*[·：:】\]）)]*')

    def _clean_seg_text(text: str) -> str:
        stripped = _SEGMENT_OWNED_NUMBER_RE.sub('', text).strip()
        iv, body = parse_leading_interval(stripped)
        if iv is not None:
            clean_body = _SEGMENT_OWNED_NUMBER_RE.sub('', body).strip()
            clean_body = inline_shot_num_re.sub('本段画面', clean_body).strip()
            return f"{format_sec(iv[0])}-{format_sec(iv[1])}: {clean_body or body}"
        cleaned = inline_shot_num_re.sub('本段画面', stripped).strip()
        return cleaned or text

    for seg in raw_segments:
        if not isinstance(seg, dict):
            return raw_segments
        item = {k: v for k, v in seg.items() if k not in {'sequence', 'index', 'shot_number', 'number'}}
        seg_dur = max(0.5, parse_duration_seconds(item.get('duration'), default=max(1.0, dur / len(raw_segments))))
        raw_durations.append(seg_dur)
        if 'actions' in item:
            coerced = coerce_string_list(item['actions'])
            if isinstance(coerced, list):
                if strip_numbering:
                    coerced = [_clean_seg_text(line) for line in coerced]
                item['actions'] = coerced
        if strip_numbering:
            for field_name in ('description', 'visual_prose'):
                if isinstance(item.get(field_name), str):
                    cleaned = _clean_seg_text(item[field_name])
                    if cleaned:
                        item[field_name] = cleaned
        normalized.append(item)

    total = sum(raw_durations)
    if total > 0 and abs(total - dur) > 1e-3:
        acc = 0.0
        for idx, item in enumerate(normalized):
            if idx == len(normalized) - 1:
                scaled = round(max(0.2, dur - acc), 2)
            else:
                scaled = round(max(0.2, dur * raw_durations[idx] / total), 2)
                max_allowed = round(dur - 0.2 * (len(normalized) - 1 - idx) - acc, 2)
                if max_allowed >= 0.2:
                    scaled = min(scaled, max_allowed)
                acc = round(acc + scaled, 2)
            item['duration'] = scaled
    else:
        for item, seg_dur in zip(normalized, raw_durations):
            item['duration'] = round(seg_dur, 2)
    return normalized


def normalize_scene_structure_dict(
    raw: dict,
    duration: float,
    *,
    fallback_description: str = '',
    sequence: int = 1,
    fill_defaults: bool = True,
    rescale_from: float | None = None,
) -> dict:
    filled = dict(raw)
    dur = max(1.0, float(duration))
    filled.setdefault('sequence', sequence)
    desc = str(filled.get('description') or fallback_description or filled.get('visual_prose') or '画面连续推进').strip()
    filled['description'] = desc
    filled['duration'] = format_sec(dur)

    if 'visible_asset_names' in filled and isinstance(filled['visible_asset_names'], str):
        names = [
            part.strip().removeprefix('@').strip('{}')
            for part in re.split(r'[,，、\n;；]+', filled['visible_asset_names'])
            if part.strip()
        ]
        filled['visible_asset_names'] = names or None

    for list_key, split_semi, drop_empty in (
        ('effect_restrictions', True, True),
        ('allowed_effects', True, True),
        ('actions', False, False),
        ('narration', False, True),
        ('dialogue', False, True),
    ):
        if list_key in filled and filled[list_key] is not None:
            filled[list_key] = coerce_string_list(
                filled[list_key],
                split_semicolons=split_semi,
                drop_placeholders=drop_empty,
            )

    prose = str(filled.get('visual_prose') or desc).strip()
    if fill_defaults:
        if not filled.get('visual_prose') or not str(filled['visual_prose']).strip():
            filled['visual_prose'] = prose
        defaults = {
            'shot_size_and_camera': '中景平视机位',
            'visual_style': '写实电影质感',
            'time_setting': '连续戏剧时间，环境光线稳定',
            'environment': prose,
            'spatial_relationships': f'主体位于画面核心叙事区：{prose}',
            'format_and_look': '180° shutter; digital cinema capture; subtle natural film grain.',
            'lenses_and_filtration': '35mm spherical prime lens; natural optical contrast.',
            'lighting_and_atmosphere': str(filled.get('environment') or filled.get('time_setting') or '自然戏剧光效，冷暖层次分明'),
            'grade_and_palette': '写实电影调色，暗部沉稳，肤色与环境质感自然',
            'camera_movement': '机位平稳跟拍，围绕主体动作自然推进',
            'sound_design': '现场真实环境同期声，无多余配乐干扰',
            'transition': '动作与视线收束于镜头尾帧，自然衔接下一镜头',
        }
        for key, default_val in defaults.items():
            cur = filled.get(key)
            if cur is None or (isinstance(cur, str) and not cur.strip()):
                filled[key] = default_val
        if not filled.get('effect_restrictions'):
            filled['effect_restrictions'] = ['禁止廉价违和特效、字幕与水印']
        if 'allowed_effects' not in filled or filled['allowed_effects'] is None:
            filled['allowed_effects'] = ['自然光写实拍摄']
        if not filled.get('actions'):
            filled['actions'] = [f'0s-{format_sec(dur)}: {prose}']

    if isinstance(filled.get('actions'), list):
        filled['actions'] = normalize_action_lines(filled['actions'], dur, rescale_from=rescale_from)

    raw_narration = filled.get('narration') if isinstance(filled.get('narration'), list) else []
    raw_dialogue = filled.get('dialogue') if isinstance(filled.get('dialogue'), list) else []
    if 'narration' in filled or 'dialogue' in filled or fill_defaults:
        norm_narration, norm_dialogue = normalize_voice_tracks(
            raw_narration,
            raw_dialogue,
            dur,
            rescale_from=rescale_from,
        )
        filled['narration'] = norm_narration
        filled['dialogue'] = norm_dialogue

    if 'segments' in filled and filled['segments']:
        filled['segments'] = normalize_segments_list(filled['segments'], dur, strip_numbering=True)

    return filled


def normalize_create_scene_payload(value: object) -> object:
    if not isinstance(value, dict):
        return value
    payload = dict(value)
    extra_name = payload.pop('name', None)
    if not payload.get('description') and isinstance(extra_name, str) and extra_name.strip():
        payload['description'] = extra_name.strip()
    if 'duration' in payload and isinstance(payload['duration'], str):
        parsed_dur = parse_duration_seconds(payload['duration'], default=-1.0)
        if parsed_dur > 0:
            payload['duration'] = parsed_dur

    structure = payload.get('structure')
    if 'prompt' in payload and isinstance(payload['prompt'], str) and not payload['prompt'].strip():
        if structure is not None or any(k in payload for k in _STRUCTURE_ONLY_KEYS):
            payload.pop('prompt', None)
    misplaced = {k: payload.pop(k) for k in _STRUCTURE_ONLY_KEYS if k in payload}
    if misplaced and structure is None and payload.get('prompt') is None:
        structure = misplaced
    elif misplaced and isinstance(structure, dict):
        structure = {**misplaced, **structure}

    if isinstance(structure, dict):
        if isinstance(payload.get('prompt'), str) and any(
            structure.get(k) for k in ('visual_prose', 'actions', 'segments', 'environment', 'shot_size_and_camera')
        ):
            payload.pop('prompt', None)
        if not payload.get('description'):
            candidate_desc = structure.get('description') or structure.get('visual_prose')
            if isinstance(candidate_desc, str) and candidate_desc.strip():
                payload['description'] = candidate_desc.strip()[:240]
        dur = parse_duration_seconds(payload.get('duration') or structure.get('duration'), default=5.0)
        if 'duration' not in payload or payload['duration'] is None:
            payload['duration'] = dur
        payload['structure'] = normalize_scene_structure_dict(
            structure,
            dur,
            fallback_description=str(payload.get('description') or ''),
            fill_defaults=True,
        )
    return payload
