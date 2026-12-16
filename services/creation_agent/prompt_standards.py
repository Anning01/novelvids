"""Resolve current project standards and prepare validated prompts before persistence."""

import json

from models.asset import Asset
from models.asset_variant import AssetVariant
from services.language import generation_language
from models.novel import Novel
from prompts.creation_standards import ASSET_PROMPT_KINDS, visual_contract
from prompts.reference import (
    CHARACTER_TURNAROUND,
    GROUP_PORTRAIT,
    PROP_SINGLE_VIEW,
    SCENE_FOUR_VIEW,
    SCENE_REFERENCE_LAYOUTS,
    SCENE_SINGLE_VIEW,
    SCENE_TEMPLATES,
)
from prompts.styles import image_project_style_suffix, video_project_style_suffix
from services.storyboard.strategies import storyboard_strategy_factory


class CreationPromptStandards:
    def __init__(self, novel_id: int):
        self.novel_id = novel_id

    async def context(self) -> dict:
        project = await Novel.get(id=self.novel_id)
        return {'language': await generation_language(),
                'aspect_ratio': project.aspect_ratio or '16:9',
                'strategy': storyboard_strategy_factory.resolve(project.storyboard_strategy)}

    async def contract(self, kind: str, layout: str = CHARACTER_TURNAROUND) -> dict:
        if kind == 'item':
            layout = PROP_SINGLE_VIEW
        elif kind == 'scene' and layout not in SCENE_REFERENCE_LAYOUTS:
            layout = SCENE_FOUR_VIEW
        from services.creation_agent.skill_execution import current_execution
        execution = current_execution.get()
        if execution:
            options = await self.context()
            project = await Novel.get(id=self.novel_id)
            skill = 'storyboard' if kind == 'storyboard' else 'image'
            contract_kind = 'group' if kind == 'person' and layout == GROUP_PORTRAIT else kind
            specification = json.loads(execution.snapshot.contents.get('asset_contract', '{}')).get(execution.language, {}).get(contract_kind)
            asset_contract = ({**specification, 'task': specification['task'].format(aspect_ratio=options['aspect_ratio'])}
                              if specification else None)
            if kind == 'scene' and layout == SCENE_SINGLE_VIEW and asset_contract:
                lang_pack = SCENE_TEMPLATES.get(execution.language, SCENE_TEMPLATES['zh'])
                tpl = lang_pack[SCENE_SINGLE_VIEW]
                asset_contract = {
                    **asset_contract,
                    'task': tpl['task'].format(aspect_ratio=options['aspect_ratio']),
                    'suffix': tpl['suffix'],
                }
            from services.visual_styles import parse_custom_style_id, visual_style_service
            resolved_custom_prompt = project.custom_style_prompt
            if not (resolved_custom_prompt or '').strip() and parse_custom_style_id(project.style_key) is not None:
                resolved_custom_prompt = await visual_style_service.resolve_project_prompt(
                    project,
                    kind='video' if kind == 'storyboard' else 'image',
                    language=execution.language,
                    with_label=True,
                ) or None
            return {'kind': kind, 'language': execution.language, 'aspect_ratio': options['aspect_ratio'],
                    'reference_layout': layout, 'required_fields': specification['fields'] if specification else [],
                    'asset_contract': asset_contract, 'revision': execution.snapshot.revision,
                    'writing_rules': execution.snapshot.read(skill) + '\n' + execution.snapshot.read('assets'),
                    'styles': execution.snapshot.read('styles'), 'strategy': project.storyboard_strategy,
                    'project_style_key': project.style_key, 'custom_style_prompt': resolved_custom_prompt}
        contract = visual_contract(kind, layout=layout, **await self.context())
        project = await Novel.get(id=self.novel_id)
        from services.visual_styles import parse_custom_style_id, visual_style_service
        if parse_custom_style_id(project.style_key) is not None and not (project.custom_style_prompt or '').strip():
            resolved = await visual_style_service.resolve_project_prompt(
                project,
                kind='video' if kind == 'storyboard' else 'image',
                language=contract['language'],
                with_label=True,
            )
            return {**contract, 'project_style': resolved}
        style = video_project_style_suffix if kind == 'storyboard' else image_project_style_suffix
        return {**contract, 'project_style': style(project.style_key, project.custom_style_prompt, language=contract['language'])}

    async def asset_kind(self, target) -> tuple[str, str]:
        asset = await Asset.get(id=target.asset_id, novel_id=self.novel_id) if isinstance(target, AssetVariant) else target
        if asset.asset_type == 3:
            # Historical generic defaults are character layouts, not prop instructions.
            return 'item', PROP_SINGLE_VIEW
        metadata = {**(asset.metadata or {}), **(target.metadata or {})}
        if asset.asset_type == 2:
            stored = metadata.get('reference_layout')
            return 'scene', stored if stored in SCENE_REFERENCE_LAYOUTS else SCENE_FOUR_VIEW
        return ASSET_PROMPT_KINDS[asset.asset_type], metadata.get('reference_layout') or CHARACTER_TURNAROUND

    async def prepare_asset(self, text: str, *, asset_type: int, layout: str = CHARACTER_TURNAROUND,
                            previous: str | None = None, local_edit: bool = False) -> str:
        from services.extraction.extractor import validate_asset_design

        validate_asset_design(text)
        return text
