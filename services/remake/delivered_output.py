"""Project a delivered model reply into editable material, retaining the original in the model receipt."""
import json
import math
import re

from pydantic import ValidationError
from models.asset import Asset
from schemas.remake_asset_format import unpack_asset_rows
from schemas.remake_visible_refs import RemakeShot, RemakeShortStoryboard
from services.remake.asset_validation import render_remake_assets


class RemakeOutputFormatError(ValueError):
    """The response did not contain the requested asset or shot fields."""


def decoded(value):
    if isinstance(value, str):
        text = value.strip()
        fenced = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", text, re.S | re.I)
        try:
            return json.loads(fenced[1] if fenced else text)
        except ValueError:
            return value
    return value


def _inventory_sections(reply):
    data = decoded(reply)
    if not isinstance(data, str):
        return data
    # Preserve fully delivered top-level fields before a broken or interrupted one.
    text = re.sub(r"^\s*```(?:json)?\s*", "", data, flags=re.I).lstrip()
    if not text.startswith("{"):
        return {}
    remaining = text[1:].lstrip()
    sections = {}
    decoder = json.JSONDecoder()
    while remaining:
        try:
            key, end = decoder.raw_decode(remaining)
            tail = remaining[end:].lstrip()
            if not isinstance(key, str) or not tail.startswith(":"):
                break
            tail = tail[1:].lstrip()
            value, end = decoder.raw_decode(tail)
        except ValueError:
            break
        sections[key] = value
        remaining = tail[end:].lstrip()
        if not remaining.startswith(","):
            break
        remaining = remaining[1:].lstrip()
    return sections


def _valid_appearances(spans):
    if not isinstance(spans, list):
        return None
    return [
        span
        for span in spans
        if isinstance(span, dict)
        and all(isinstance(span.get(k), (int, float)) and math.isfinite(span[k]) for k in ('start_seconds', 'end_seconds'))
    ]


def delivered_assets(reply, snapshot, language, aspect_ratio):
    data = _inventory_sections(reply)
    groups = ('characters', 'scenes', 'objects')
    if not isinstance(data, dict) or not any(isinstance(data.get(group), list) for group in groups):
        raise RemakeOutputFormatError("视频分析模型未返回资产清单，请检查模型的视频输入。")
    inventory = {}
    name_limit = Asset._meta.fields_map["canonical_name"].max_length
    for group in groups:
        entries = data.get(group)
        entries = unpack_asset_rows(entries, {'name', 'description', 'design', 'label', 'visual_fields', 'appearances', 'variants'})
        rows = []
        for entry in entries if isinstance(entries, list) else ():
            if not isinstance(entry, dict) or not isinstance(entry.get('name'), str) or not entry['name'].strip():
                continue
            base_name = entry['name'].strip()[:name_limit]
            visual = entry.get('visual_fields')
            has_design = isinstance(entry.get('design'), str) and bool(entry['design'].strip())
            summary_desc = entry['description'].strip() if isinstance(entry.get('description'), str) else ''
            design_prose = entry['design'].strip() if has_design else summary_desc
            row = {
                'name': base_name,
                'description': design_prose,
                'visual_fields': {k: v for k, v in visual.items() if isinstance(v, str)} if isinstance(visual, dict) else {},
            }
            if has_design and summary_desc:
                row['summary_description'] = summary_desc
            if isinstance(entry.get('label'), str):
                row['label'] = entry['label']
            spans = _valid_appearances(entry.get('appearances'))
            if spans is not None:
                row['appearances'] = spans
            rows.append(row)

            raw_variants = entry.get('variants')
            if group == 'characters' and isinstance(raw_variants, list):
                seen_vnames = set()
                for v in raw_variants:
                    if not isinstance(v, dict) or not isinstance(v.get('name'), str):
                        continue
                    v_name = v['name'].strip().lstrip('#').strip()
                    if '#' in v_name:
                        v_name = v_name.rsplit('#', 1)[-1].strip()
                    if not v_name or v_name.casefold() == base_name.casefold() or v_name.casefold() in seen_vnames:
                        continue
                    v_has_design = isinstance(v.get('design'), str) and bool(v['design'].strip())
                    v_summary = v['description'].strip() if isinstance(v.get('description'), str) else ''
                    v_design = v['design'].strip() if v_has_design else v_summary
                    v_visual_raw = v.get('visual_fields')
                    v_visual = {k: val for k, val in v_visual_raw.items() if isinstance(val, str)} if isinstance(v_visual_raw, dict) else {}
                    if not v_design and not v_visual:
                        continue
                    seen_vnames.add(v_name.casefold())
                    prefix_budget = max(1, name_limit - len(v_name) - 1)
                    v_row = {
                        'name': f"{base_name[:prefix_budget]}#{v_name}",
                        'description': v_design,
                        'visual_fields': v_visual,
                        'label': row.get('label', '人物'),
                    }
                    if v_summary:
                        v_row['summary_description'] = v_summary
                    if isinstance(v.get('change_reason'), str) and v['change_reason'].strip():
                        v_row['change_reason'] = v['change_reason'].strip()
                    v_spans = _valid_appearances(v.get('appearances'))
                    if v_spans is not None:
                        v_row['appearances'] = v_spans
                    rows.append(v_row)
        inventory[group] = rows
    return render_remake_assets(inventory, snapshot, language, aspect_ratio)


def raw_shot(value):
    text = value if isinstance(value,str) else None
    if isinstance(value,dict) and isinstance(value.get('prompt'),str):
        text = value['prompt']
    refs = []
    if isinstance(value, dict) and isinstance(value.get('asset_refs'), list):
        for ref in value['asset_refs']:
            if not isinstance(ref, dict) or ref.get('asset_type') not in ('character', 'scene', 'object'):
                continue
            name = ref.get('asset_name')
            if isinstance(name, str) and name.strip():
                refs.append({'asset_id': str(ref.get('asset_id') or len(refs) + 1), 'asset_type': ref['asset_type'],
                             'asset_name': name, 'visual_description': ref.get('visual_description') if isinstance(ref.get('visual_description'), str) else ''})
    return {'source_prompt_text':text or json.dumps(value,ensure_ascii=False,indent=2),
            'asset_refs':refs, 'actions':[], 'transition':''}


def structured_shot_reply(reply, *, batch=False):
    value = decoded(reply)
    if batch:
        if not isinstance(value, dict) or not isinstance(value.get('shots'), list):
            raise RemakeOutputFormatError("视频分析模型未返回分镜列表，请检查模型的视频输入。")
    elif not isinstance(value, dict) or not (value.keys() & (RemakeShot.model_fields.keys() | {'prompt'})):
        raise RemakeOutputFormatError("视频分析模型未返回分镜字段，请检查模型的视频输入。")
    return value


def delivered_shot(reply):
    value = decoded(reply)
    try:
        return RemakeShot.model_validate(value).model_dump(mode='json')
    except ValidationError:
        return raw_shot(value)


def delivered_batch(reply, intervals):
    data = decoded(reply)
    rows = data.get('shots') if isinstance(data, dict) else data
    if not isinstance(rows, list):
        # Unsegmented prose can be attributed to a single requested interval.
        # For multiple intervals its complete text stays in the batch receipt.
        return {intervals[0]['sequence']:raw_shot(rows if rows is not None else data)} if len(intervals) == 1 else {}
    spans = {span['sequence']:span for span in intervals}
    result = {}
    for position, row in enumerate(rows):
        index = row.get('sequence') if isinstance(row,dict) else None
        if not isinstance(index,int):
            index = intervals[position]['sequence'] if position < len(intervals) else None
        if index not in spans or index in result:
            continue
        try:
            # A fully structured row can use the professional editor. Otherwise keep its authored text.
            batch = RemakeShortStoryboard.model_validate({'looks':data.get('looks',[]) if isinstance(data,dict) else [], 'shots':[row]})
            result.update(batch.materialize([spans[index]]))
        except ValueError:
            result[index] = raw_shot(row)
    return result
