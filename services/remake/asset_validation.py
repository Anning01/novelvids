"""Render remake asset prompts from model-authored designs."""

from prompts.creation_standards import render_asset_design
from services.remake.identity_evidence import IDENTITY_EVIDENCE_FIELD


def render_remake_assets(assets, snapshot, language: str, aspect_ratio: str):
    result = {}
    for field, kind in (('characters', 'person'), ('scenes', 'scene'), ('objects', 'item')):
        result[field] = []
        for item in assets.get(field, []):
            asset_kind = 'group' if kind == 'person' and item.get('label') == '群像' else kind
            raw_visual = item.get('visual_fields') or {}
            visual = {k: v for k, v in raw_visual.items() if isinstance(v, str) and k != IDENTITY_EVIDENCE_FIELD}
            has_design = isinstance(item.get('design'), str) and bool(item['design'].strip())
            design_source = item['design'].strip() if has_design else item.get('description', '')
            prompt = render_asset_design(design_source, visual,
                asset_kind, snapshot, language, aspect_ratio)
            summary = item.get('summary_description') or (
                item['description'].strip()
                if has_design and isinstance(item.get('description'), str) and item['description'].strip()
                else None
            )
            if summary:
                cleaned = {k: v for k, v in item.items() if k not in ('design', 'summary_description')}
                result[field].append({**cleaned, 'description': summary, 'base_traits': prompt})
            else:
                result[field].append({**item, 'description': prompt})
    return result
