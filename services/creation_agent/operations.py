"""Execute validated creative operations inside one caller-owned transaction."""

from utils.messages import localized_message

from copy import deepcopy
import re

from models.asset import Asset
from models.asset_variant import AssetVariant
from models.scene import Scene
from prompts.creation_standards import validate_storyboard_sections
from prompts.storyboard import format_storyboard_prompt, normalized_storyboard_reference_fields
from schemas.creation_agent import AgentTarget, StoryboardPromptEdit
from schemas.creation_objects import CreateScene, CreateSetting, CreateAssetSetting, CreateVariantSetting, DeleteObject, UpdateScene, UpdateSetting
from schemas.scene import SoraScenePromptConfig
from services.creation_agent.object_state import creation_version, object_label, object_state, object_version, write_fields
from services.creation_agent.prompt_edits import (
    current_storyboard_structure,
    extract_timeline_intervals,
    prepare_storyboard_edit,
    replace_prompt_fragments,
    validate_image_prompt_edit,
    validate_prompt_dependencies,
)
from services.creation_agent.tools import PromptEditService
from services.storyboard.strategies import storyboard_strategy_factory


class CreationOperations:
    def __init__(self, service):
        self.service = service
        self.objects = service.objects
        self.refs: dict[str, tuple[str, int]] = {}
        self.created: set[tuple[str, int]] = set()

    async def ref(self, value, kind: str):
        object_id = self.service.resolve(value, self.refs, kind)
        await self.service.checked(kind, object_id, self.created, write=False)
        return object_id

    async def link_ref(self, value, kind: str):
        object_id = self.service.resolve(value, self.refs, kind)
        await self.service.creative_target(kind, object_id)
        return object_id

    async def chapters(self, chapter_ids: list[int] | None):
        ids = chapter_ids if chapter_ids is not None else [self.service.request.chapter_id]
        if not ids or None in ids or len(ids) != len(set(ids)):
            raise ValueError(localized_message('请指定不重复的适用章节'))
        result = []
        for chapter_id in ids:
            chapter = await self.service.scope.chapter(chapter_id)
            await self.service._check_creation_context(chapter.id)
            result.append(chapter)
        return result

    async def record(self, kind: str, target, operation: str, before: dict, recovery=None):
        after = await object_state(target)
        if operation == 'update':
            before, after = ({key: value for key, value in before.items() if after.get(key) != value},
                             {key: value for key, value in after.items() if before.get(key) != value})
        rules = await self.service.target_rules(AgentTarget(kind=kind, id=target.id)) if operation != 'delete' else self.service.rules.get((kind, target.id), [])
        version = await object_version(target)
        recovery = recovery or {}
        if operation == 'create':
            recovery['creation_version'] = await creation_version(target)
        item = {'kind': kind, 'target_id': target.id, 'target_label': await object_label(target),
                'operation': operation, 'before': before, 'after': {} if operation == 'delete' else after,
                'after_version': version, 'constraint_ids': [rule['id'] for rule in rules], 'recovery': recovery}
        if isinstance(target, AssetVariant):
            item['asset_id'] = target.asset_id
        if isinstance(target, Scene):
            item['chapter_id'] = target.chapter_id
        self.service.observed[(kind, target.id)] = version
        self.service.observed_dependencies[(kind, target.id)] = await self.service._dependency_version(target)
        self.service.rules[(kind, target.id)] = deepcopy(rules)
        return item

    async def _fresh_observed_scene_ids(self, chapter_id: int) -> set[int]:
        ids = set()
        for scene in await Scene.filter(chapter_id=chapter_id):
            key = ('scene', scene.id)
            if key in self.service.observed and self.service.observed[key] == await object_version(scene):
                ids.add(scene.id)
        return ids

    async def _refresh_observed_scenes(self, chapter_id: int, fresh_ids: set[int]) -> None:
        if not fresh_ids:
            return
        for scene in await Scene.filter(chapter_id=chapter_id, id__in=fresh_ids):
            self.service.observed[('scene', scene.id)] = await object_version(scene)

    async def execute(self, operation) -> list[dict]:
        if isinstance(operation, CreateSetting):
            return [await self.create_setting(operation)]
        if isinstance(operation, CreateScene):
            return [await self.create_scene(operation)]
        if isinstance(operation, UpdateSetting):
            return await self.update_setting(operation)
        if isinstance(operation, UpdateScene):
            return [await self.update_scene(operation)]
        if isinstance(operation, DeleteObject):
            target = await self.service.checked(operation.target.kind, operation.target.id, self.created)
            before = await object_state(target)
            label = await object_label(target)
            order = await self.service._order(target.chapter_id) if isinstance(target, Scene) else None
            fresh_siblings = (
                await self._fresh_observed_scene_ids(target.chapter_id) - {target.id}
                if isinstance(target, Scene)
                else set()
            )
            recovery = await self.objects.archive(operation.target.kind, target.id)
            if order is not None:
                await self._refresh_observed_scenes(target.chapter_id, fresh_siblings)
                recovery.update(order_before=order, order_after=await self.service._order(target.chapter_id))
            item = await self.record(operation.target.kind, target, 'delete', before, recovery)
            item['target_label'] = label
            return [item]
        raise ValueError(localized_message('不支持的创作操作'))

    async def create_setting(self, operation: CreateSetting):
        chapters = await self.chapters(operation.chapter_ids)
        parent_id = await self.ref(operation.parent, 'asset') if isinstance(operation, CreateVariantSetting) else None
        await self.service.scope.creation(kind=operation.kind, chapter_ids=[c.id for c in chapters], parent_id=parent_id)
        if isinstance(operation, CreateAssetSetting) and operation.is_global and self.service.request.write_scope != 'project':
            raise ValueError(localized_message('全书共用设定需要项目操作范围'))
        validate_image_prompt_edit(operation.prompt, '')
        if isinstance(operation, CreateAssetSetting):
            asset_type, layout = operation.asset_type, operation.reference_layout
            if asset_type == 3:
                from prompts.reference import PROP_SINGLE_VIEW
                layout = PROP_SINGLE_VIEW
        else:
            parent = await self.objects.get('asset', parent_id)
            asset_type = parent.asset_type
            _, layout = await self.service.prompt_standards.asset_kind(parent)
        prompt = await self.service.prompt_standards.prepare_asset(
            operation.prompt, asset_type=asset_type, layout=layout)
        if isinstance(operation, CreateAssetSetting):
            target = await self.objects.create_setting({
                'canonical_name': operation.name, 'asset_type': operation.asset_type, 'aliases': operation.aliases,
                'description': operation.description, 'base_traits': prompt, 'is_global': operation.is_global,
                'metadata': {'reference_layout': layout},
                'source_chapters': [c.number for c in chapters], 'last_updated_chapter': max(c.number for c in chapters)})
        else:
            target = await self.objects.create_variant(parent_id, {
                'name': operation.name, 'description': operation.description, 'base_traits': prompt,
                'chapter_numbers': [c.number for c in chapters]})
        self.refs[operation.client_ref] = (operation.kind, target.id)
        self.created.add((operation.kind, target.id))
        return await self.record(operation.kind, target, 'create', {})

    async def _reconcile_prompt_bindings(
        self,
        asset_ids: list[int],
        bindings: dict,
        prompt_text: str | None,
        *,
        lock_unspecified_base: bool,
        prune_unmentioned: bool = True,
    ) -> dict:
        if not asset_ids or not prompt_text or '@' not in prompt_text:
            return {'asset_ids': asset_ids, 'variant_bindings': bindings}
        from services.video.asset_resolver import _extract_asset_mentions, add_variant_binding

        loaded = {
            asset.id: asset
            for asset in await Asset.filter(id__in=asset_ids).prefetch_related('variants')
        }
        ordered_assets = [loaded[aid] for aid in asset_ids if aid in loaded]
        mentions = _extract_asset_mentions(prompt_text, ordered_assets)
        if not mentions:
            return {'asset_ids': asset_ids, 'variant_bindings': bindings}

        if prune_unmentioned:
            kept_ids: list[int] = []
            for asset, _ in mentions:
                if asset.id not in kept_ids:
                    kept_ids.append(asset.id)
        else:
            kept_ids = list(asset_ids)

        kept_set = set(kept_ids)
        next_bindings = {str(k): v for k, v in bindings.items() if int(k) in kept_set}

        if lock_unspecified_base:
            auto_bindings: dict[str, object] = {}
            for asset, variant_name in mentions:
                if asset.id not in kept_set:
                    continue
                key = str(asset.id)
                if key in next_bindings:
                    continue
                if variant_name:
                    matched = next((v for v in asset.variants if v.name == variant_name), None)
                    add_variant_binding(auto_bindings, asset.id, matched.id if matched else None)
                else:
                    add_variant_binding(auto_bindings, asset.id, None)
            next_bindings.update(auto_bindings)

        return {'asset_ids': kept_ids, 'variant_bindings': next_bindings}

    async def bindings(self, scene: Scene, assets, variant_refs):
        asset_ids = [await self.link_ref(value, 'asset') for value in assets] if assets is not None else (
            await scene.assets.all().values_list('id', flat=True))
        await self.objects.active_assets(asset_ids)
        bindings = {str(key): value for key, value in ((scene.metadata or {}).get('asset_variant_ids') or {}).items()
                    if int(key) in asset_ids}
        if variant_refs is not None:
            bindings = {}
            for value in variant_refs:
                variant_id = await self.link_ref(value, 'variant')
                variant = await self.objects.get('variant', variant_id)
                if variant.asset_id not in asset_ids:
                    raise ValueError(localized_message('形态必须属于出镜设定'))
                from services.video.asset_resolver import add_variant_binding
                add_variant_binding(bindings, variant.asset_id, variant.id)
        return {'asset_ids': asset_ids, 'variant_bindings': bindings}

    @staticmethod
    def _preserve_media_markers(rendered: str, scene: Scene, previous: Scene | None = None) -> str:
        raw_media = (scene.metadata or {}).get('video_reference_media')
        if not isinstance(raw_media, list) or not raw_media:
            return rendered
        from prompts.experience import with_references
        from services.video.reference_media import REFERENCE_MENTION_PATTERN, reference_mention_syntax

        active = {
            reference_mention_syntax(item['type'], str(item.get('mention_url') or item['url']))
            for item in raw_media
            if isinstance(item, dict) and item.get('type') in {'image', 'video'} and item.get('url')
        }
        if not active:
            return rendered
        source_text = ((previous.prompt if previous is not None else scene.prompt) or '')
        bound = [marker for marker in REFERENCE_MENTION_PATTERN.findall(source_text) if marker in active]
        missing = [marker for marker in dict.fromkeys(bound) if marker not in rendered]
        return with_references(rendered, missing)

    @staticmethod
    def _is_diverged_skill_prompt(previous_prompt: str | None, candidate: SoraScenePromptConfig) -> bool:
        text = (previous_prompt or '').strip()
        if not text:
            return False
        anchors = [
            seg.visual_prose.strip()
            for seg in (candidate.segments or [])
            if seg.visual_prose and seg.visual_prose.strip()
        ]
        if not anchors and candidate.visual_prose and candidate.visual_prose.strip():
            anchors = [candidate.visual_prose.strip()]
        return bool(anchors) and not all(anchor in text for anchor in anchors)

    async def scene_prompt(self, scene: Scene, *, prompt=None, structure=None, visual=None, previous=None):
        from services.creation_agent.skill_execution import current_execution
        execution = current_execution.get()
        entities = await PromptEditService._entities(scene)
        strategy = storyboard_strategy_factory.resolve(scene.chapter.novel.storyboard_strategy)
        legacy_params = scene.prompt_params or {}
        # Local edits retain the document's stored rendering language. New
        # structures use this turn's language snapshot.
        language = ((execution.language if execution else (await self.service.prompt_standards.context())['language'])
                    if previous is None else legacy_params.get('prompt_language', 'zh'))
        legacy_params = {**legacy_params, 'prompt_language': language}
        if structure is not None:
            candidate = SoraScenePromptConfig.model_validate({**structure.model_dump(), 'sequence': scene.sequence,
                **(visual.model_dump(exclude_unset=True) if visual else {}),
                'duration': f'{scene.duration:g}s', 'description': scene.description})
        elif visual is not None or previous is not None:
            old = previous or scene
            candidate = current_storyboard_structure(prompt=old.prompt, params=old.prompt_params or {}, sequence=old.sequence,
                description=old.description, duration=old.duration, entities=entities, strategy=strategy)
            if candidate:
                candidate = SoraScenePromptConfig.model_validate({**candidate.model_dump(),
                    **(visual.model_dump(exclude_unset=True) if visual else {}),
                    'sequence': scene.sequence, 'duration': f'{scene.duration:g}s', 'description': scene.description})
            elif visual is not None:
                if visual.model_fields_set == {'reference_only_types'}:
                    prompt = scene.prompt or ''
                    legacy_params = {**legacy_params, **visual.model_dump(exclude_unset=True)}
                else:
                    raise ValueError(localized_message('当前为手工文本或引用已变化，请提交完整 prompt 保留当前画面'))
        else:
            candidate = None
        if (
            previous is not None
            and candidate is not None
            and legacy_params.get('rendering_version') == 'agent-skills-v1'
            and self._is_diverged_skill_prompt(previous.prompt, candidate)
        ):
            if visual is not None and prompt is None and visual.model_fields_set != {'reference_only_types'}:
                raise ValueError(localized_message('当前是历史手工提示词；请提交完整 prompt 或精确片段替换，保留已有画面和声音'))
            candidate = None
        use_skill_contract = previous is None or legacy_params.get('rendering_version') == 'agent-skills-v1'
        if use_skill_contract and execution and candidate and prompt is None and "storyboard_contract" in execution.snapshot.contents:
            from schemas.agent_workflow import StructuredSkillStoryboard
            from services.storyboard.validation import prepare_skill_storyboard
            import json

            if previous is not None and legacy_params.get('rendering_version') == 'agent-skills-v1' and legacy_params.get('prompt_contract_version') != 2:
                raise ValueError(localized_message('当前是历史手工提示词；请提交完整 prompt 或精确片段替换，保留已有画面和声音'))
            data = candidate.model_dump(exclude={'prompt'})
            if previous is None and structure is not None and 'reference_only_types' not in structure.model_fields_set:
                data.pop('reference_only_types', None)
            output = prepare_skill_storyboard(StructuredSkillStoryboard.model_validate({'shots': [data]}),
                execution.snapshot, language, entities, strategy.key).shots[0]
            validate_prompt_dependencies(output.prompt, entities)
            await write_fields(self.objects, scene, {'prompt': self._preserve_media_markers(output.prompt, scene, previous),
                'prompt_params': {**output.model_dump(exclude={'sequence','description','duration','prompt'}),
                    'prompt_language': language, 'rendering_version': 'agent-skills-v1',
                    'prompt_contract_version': json.loads(execution.snapshot.read('storyboard_contract'))['version']}})
            return
        if use_skill_contract and execution and candidate:
            rendered = prompt or candidate.prompt
            if not rendered:
                raise ValueError(localized_message('技能分镜必须提供完整 prompt，结构字段不能替代实际生成提示词'))
            validate_prompt_dependencies(rendered, entities)
            self.validate_timing(rendered, scene.duration)
            await write_fields(self.objects, scene, {'prompt': self._preserve_media_markers(rendered, scene, previous),
                'prompt_params': {**candidate.model_dump(exclude={'sequence','description','duration','prompt'}),
                    'prompt_language': language, 'rendering_version': 'agent-skills-v1'}})
            return
        if prompt is not None:
            if not current_execution.get():
                validate_storyboard_sections(prompt, previous.prompt if previous is not None else None)
            # The shared legacy path preserves tracks and expands actual references.
            values = prepare_storyboard_edit(edit=StoryboardPromptEdit(scene_id=scene.id, legacy_prompt=prompt),
                prompt=scene.prompt, params=legacy_params, sequence=scene.sequence,
                description=scene.description, duration=scene.duration, entities=entities, strategy=strategy)
            self.validate_timing(values['prompt'], scene.duration)
        elif candidate:
            candidate = SoraScenePromptConfig.model_validate({**candidate.model_dump(), **normalized_storyboard_reference_fields(candidate, entities)})
            for key, value in candidate.model_dump(exclude={'dialogue', 'narration'}).items():
                if key not in {'sequence', 'duration'}:
                    validate_prompt_dependencies(str(value), entities)
            values = {'prompt': format_storyboard_prompt(candidate, language, entities=entities, strategy=strategy),
                      'prompt_params': {**candidate.model_dump(exclude={'sequence', 'description', 'duration'}), 'prompt_language': language}}
            self.validate_timing(values['prompt'], scene.duration)
        else:
            values = prepare_storyboard_edit(edit=StoryboardPromptEdit(scene_id=scene.id, legacy_prompt=scene.prompt or ''),
                prompt=scene.prompt, params=scene.prompt_params or {}, sequence=scene.sequence,
                description=scene.description, duration=scene.duration, entities=entities, strategy=strategy)
            self.validate_timing(values['prompt'], scene.duration)
        if 'prompt' in values:
            values['prompt'] = self._preserve_media_markers(values['prompt'], scene, previous)
        await write_fields(self.objects, scene, values)

    @classmethod
    def validate_timing(cls, prompt: str, duration: float):
        intervals = extract_timeline_intervals(prompt)
        if any(start < 0 or end <= start or end > duration + .001 for start, end in intervals):
            raise ValueError(localized_message('提示词中的动作时间轴超出分镜时长，请同步调整时间轴'))

    async def create_scene(self, operation: CreateScene):
        chapter = await self.service.scope.chapter(operation.chapter_id)
        from models.novel import Novel
        project = await Novel.get(id=self.objects.novel_id)
        if operation.duration > project.shot_duration_max:
            raise ValueError(localized_message("镜头时长超过项目的单分镜最长时长"))
        await self.service._check_creation_context(chapter.id)
        after = await self.link_ref(operation.after, 'scene') if operation.after else operation.after
        await self.service.scope.creation(kind='scene', chapter_ids=[chapter.id], anchor_id=after)
        before_order = await self.service._order(chapter.id)
        fresh_siblings = await self._fresh_observed_scene_ids(chapter.id)
        target = await self.objects.create_scene(chapter.id, after_id=after, values={
            'description': operation.description, 'duration': operation.duration, 'prompt': ''})
        await self._refresh_observed_scenes(chapter.id, fresh_siblings)
        raw_bindings = await self.bindings(target, operation.assets, operation.variant_refs)
        prompt_source = operation.prompt
        if not prompt_source and operation.structure is not None:
            import json
            prompt_source = json.dumps(operation.structure.model_dump(), ensure_ascii=False)
        resolved_bindings = await self._reconcile_prompt_bindings(
            raw_bindings['asset_ids'],
            raw_bindings['variant_bindings'],
            prompt_source,
            lock_unspecified_base=True,
        )
        await write_fields(self.objects, target, resolved_bindings)
        await self.scene_prompt(target, prompt=operation.prompt, structure=operation.structure)
        self.refs[operation.client_ref] = ('scene', target.id)
        self.created.add(('scene', target.id))
        return await self.record('scene', target, 'create', {}, {
            'order_before': before_order, 'order_after': await self.service._order(chapter.id)})

    async def update_scene(self, operation: UpdateScene):
        target = await self.service.checked('scene', operation.scene_id, self.created)
        await self.objects.ensure_idle('scene', target)
        before = await object_state(target)
        previous = deepcopy(target)
        old_entities = await PromptEditService._entities(previous)
        old_strategy = storyboard_strategy_factory.resolve(previous.chapter.novel.storyboard_strategy)
        old_structure = current_storyboard_structure(prompt=previous.prompt, params=previous.prompt_params or {},
            sequence=previous.sequence, description=previous.description, duration=previous.duration,
            entities=old_entities, strategy=old_strategy)
        fields = operation.fields
        if fields.prompt is not None and ('scene', target.id) in self.service.partial_prompts:
            raise ValueError(localized_message('当前提示词只读取了片段，请使用精确片段替换以保留未读取的内容'))
        if fields.prompt_replacements is not None:
            fields = fields.model_copy(update={'prompt': replace_prompt_fragments(target.prompt or '', fields.prompt_replacements)})
        updates = fields.model_dump(exclude_unset=True, include={'description', 'duration'})
        if fields.assets is not None or fields.variant_refs is not None:
            from prompts.creation_agent import without_prompt_definitions
            await self.service._check_creation_context(target.chapter_id)
            raw_bindings = await self.bindings(target, fields.assets, fields.variant_refs)
            updates.update(await self._reconcile_prompt_bindings(
                raw_bindings['asset_ids'],
                raw_bindings['variant_bindings'],
                fields.prompt if fields.prompt is not None else without_prompt_definitions(target.prompt or ''),
                lock_unspecified_base=fields.assets is not None,
                prune_unmentioned=fields.prompt is not None,
            ))
        elif fields.prompt is not None and 'prompt_replacements' not in operation.fields.model_fields_set:
            current_bindings = await self.bindings(target, None, None)
            reconciled = await self._reconcile_prompt_bindings(
                current_bindings['asset_ids'],
                current_bindings['variant_bindings'],
                fields.prompt,
                lock_unspecified_base=False,
            )
            if reconciled['asset_ids'] != current_bindings['asset_ids']:
                updates.update(reconciled)
        await write_fields(self.objects, target, updates)
        if fields.model_fields_set - {'after'}:
            try:
                await self.scene_prompt(target, prompt=fields.prompt, structure=old_structure, visual=fields.visual, previous=previous)
            except ValueError as exc:
                if (
                    (fields.assets is not None or fields.variant_refs is not None)
                    and fields.prompt is None
                    and localized_message('Prompt 引用了未提供的资产，请使用当前目标已有的资产引用') in str(exc)
                ):
                    raise ValueError(localized_message('当前是历史手工提示词；改变出镜关系时请同时提交完整 prompt，移除旧引用并保留当前画面和声音')) from None
                raise
        recovery = {}
        if 'after' in fields.model_fields_set:
            after = await self.link_ref(fields.after, 'scene') if fields.after else fields.after
            fresh_siblings = await self._fresh_observed_scene_ids(target.chapter_id) - {target.id}
            recovery['order_before'] = await self.service._order(target.chapter_id)
            await self.objects.move_scene(target, after_id=after)
            await self._refresh_observed_scenes(target.chapter_id, fresh_siblings)
            recovery['order_after'] = await self.service._order(target.chapter_id)
        return await self.record('scene', target, 'update', before, recovery)

    async def update_setting(self, operation: UpdateSetting):
        kind = operation.target.kind
        target = await self.service.checked(kind, operation.target.id, self.created)
        await self.objects.ensure_idle(kind, target)
        before = await object_state(target)
        fields = operation.fields
        if fields.prompt is not None and (kind, target.id) in self.service.partial_prompts:
            raise ValueError(localized_message('当前提示词只读取了片段，请使用精确片段替换以保留未读取的内容'))
        if fields.prompt_replacements is not None:
            fields = fields.model_copy(update={'prompt': replace_prompt_fragments(target.base_traits or '', fields.prompt_replacements)})
        updates = fields.model_dump(exclude_unset=True, include={'description', 'aliases', 'is_global'})
        if fields.is_global is not None and self.service.request.write_scope != 'project':
            raise ValueError(localized_message('改变全书共用关系需要项目操作范围'))
        if fields.prompt is not None:
            validate_image_prompt_edit(fields.prompt, target.base_traits or '')
            asset = target if isinstance(target, Asset) else await self.objects.get('asset', target.asset_id)
            _, layout = await self.service.prompt_standards.asset_kind(target)
            updates['base_traits'] = await self.service.prompt_standards.prepare_asset(
                fields.prompt, asset_type=asset.asset_type, layout=layout,
                previous=target.base_traits or '', local_edit=fields.prompt_replacements is not None)
        if fields.name is not None:
            updates['canonical_name' if kind == 'asset' else 'name'] = fields.name
        if fields.chapter_ids is not None:
            chapters = await self.chapters(fields.chapter_ids)
            numbers = [c.number for c in chapters]
            if kind == 'asset':
                used = await Scene.filter(assets__id=target.id).prefetch_related('chapter')
                if any(scene.chapter.number not in numbers for scene in used):
                    raise ValueError(localized_message('移出章节前请先处理仍引用该设定的分镜'))
                updates.update(source_chapters=numbers, last_updated_chapter=max(numbers))
            else:
                used = await self.objects.variant_references(target)
                if any(scene.chapter.number not in numbers for scene in used):
                    raise ValueError(localized_message('形态仍被未包含的章节引用，不能直接移除适用关系'))
                updates['chapter_numbers'] = numbers
        # Keep canonical references resolvable during a rename; actual text
        # replacements are precise @{...} tokens, never arbitrary substrings.
        reference_changes = []
        if kind == 'asset' and fields.name is not None and fields.name != target.canonical_name:
            reference_changes = await self.rename_references(target, fields.name)
            updates['aliases'] = list(dict.fromkeys([*(fields.aliases if fields.aliases is not None else target.aliases or []), target.canonical_name]))
        elif kind == 'variant' and fields.name is not None and fields.name != target.name:
            reference_changes = await self.rename_references(target, fields.name)
        await write_fields(self.objects, target, updates)
        return [await self.record(kind, target, 'update', before), *reference_changes]

    async def rename_references(self, target: Asset | AssetVariant, new_name: str):
        changes = []
        asset = target if isinstance(target, Asset) else await self.objects.get('asset', target.asset_id)
        old_name = asset.canonical_name if isinstance(target, Asset) else f'{asset.canonical_name}#{target.name}'
        new_name = new_name if isinstance(target, Asset) else f'{asset.canonical_name}#{new_name}'
        for scene in await Scene.filter(assets__id=asset.id):
            # Reference replacement is a derived consequence of the explicitly
            # selected setting rename. All other scene fields remain untouched.
            before = await object_state(scene)
            updates = self.objects.rename_reference_values(before, old_name, new_name,
                variant=target.name if isinstance(target, AssetVariant) else None)
            if not updates:
                continue
            await self.service.checked('scene', scene.id, self.created, write=False)
            await self.objects.ensure_idle('scene', scene)
            await write_fields(self.objects, scene, updates)
            changes.append(await self.record('scene', scene, 'update', before))
        return changes
