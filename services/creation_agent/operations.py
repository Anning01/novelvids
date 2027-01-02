"""Execute validated creative operations inside one caller-owned transaction."""

from utils.messages import localized_message

from copy import deepcopy
from pathlib import Path
import re
from urllib.parse import urlparse

from models.asset import Asset
from models.asset_variant import AssetVariant
from models.chapter import Chapter
from models.scene import Scene
from prompts.creation_standards import validate_storyboard_sections
from prompts.storyboard import format_storyboard_prompt, normalized_storyboard_reference_fields
from schemas.creation_agent import AgentTarget, StoryboardPromptEdit
from schemas.creation_objects import CreateScene, CreateSetting, CreateAssetSetting, CreateVariantSetting, DeleteObject, UpdateScene, UpdateSetting
from schemas.scene import SoraScenePromptConfig
from services.creation_agent.object_state import creation_version, media_undo_state, object_label, object_state, object_version, write_fields
from utils.enums import ImageSourceEnum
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
        self.refs: dict[str, tuple[str, int]] = dict(getattr(service, 'turn_refs', None) or {})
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
        raw_ids = chapter_ids if chapter_ids else ([self.service.request.chapter_id] if self.service.request.chapter_id else [])
        ids = [cid for cid in dict.fromkeys(raw_ids) if cid is not None]
        if not ids:
            raise ValueError(await self.service.scope.missing_chapter_message(plural=True))
        result = []
        for chapter_id in ids:
            chapter = await self.service.scope.chapter(chapter_id)
            await self.service._check_creation_context(chapter.id)
            result.append(chapter)
        return result

    def _resolve_image_ref(self, raw: str) -> tuple[str, str | None]:
        store = getattr(self.service, 'attachment_store', None)
        if store is not None:
            return store.resolve_image_reference(raw)
        cleaned = (raw or '').strip()
        if cleaned.startswith(('/media/', 'uploads/', 'synthetic/', 'http://', 'https://')):
            return cleaned, Path(urlparse(cleaned).path).name or None
        raise ValueError(f'无效的图片路径或附件引用：{cleaned}')

    def _build_scene_media_patch(
        self,
        current_meta: dict | None,
        *,
        first_frame_url: str | None = None,
        last_frame_url: str | None = None,
        reference_images: list[str] | None = None,
    ) -> dict:
        patch: dict = {}
        if first_frame_url is not None:
            url, _ = self._resolve_image_ref(first_frame_url)
            patch['first_frame_url'] = url
        if last_frame_url is not None:
            url, _ = self._resolve_image_ref(last_frame_url)
            patch['last_frame_url'] = url
        if reference_images is not None:
            existing = list((current_meta or {}).get('video_reference_media') or [])
            seen_urls = {item.get('url') for item in existing if isinstance(item, dict) and item.get('url')}
            for item_ref in reference_images:
                url, display_name = self._resolve_image_ref(item_ref)
                if url not in seen_urls:
                    seen_urls.add(url)
                    existing.append({
                        'type': 'image',
                        'url': url,
                        'name': display_name or Path(urlparse(url).path).name or 'reference.png',
                    })
            patch['video_reference_media'] = existing
        return patch

    async def record(self, kind: str, target, operation: str, before: dict, recovery=None):
        after = {**await object_state(target), **media_undo_state(target)} if operation == 'update' else await object_state(target)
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
        parent_id = await self.ref(operation.parent, 'asset') if isinstance(operation, CreateVariantSetting) else None
        has_any_chapter = await Chapter.filter(novel_id=self.objects.novel_id).exists()
        if (
            not operation.chapter_ids
            and self.service.request.write_scope == 'project'
            and (not has_any_chapter or (isinstance(operation, CreateAssetSetting) and operation.is_global))
        ):
            chapters = []
            await self.service.scope.creation(kind=operation.kind, chapter_ids=[], parent_id=parent_id)
        else:
            chapters = await self.chapters(operation.chapter_ids)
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
            meta: dict = {'reference_layout': layout}
            if operation.generation_reference_images:
                meta['generation_reference_images'] = [
                    self._resolve_image_ref(item)[0] for item in operation.generation_reference_images
                ]
            extra_media: dict = {}
            if operation.main_image:
                extra_media['main_image'] = self._resolve_image_ref(operation.main_image)[0]
                extra_media['image_source'] = ImageSourceEnum.upload.value
            if operation.angle_image_1:
                extra_media['angle_image_1'] = self._resolve_image_ref(operation.angle_image_1)[0]
            if operation.angle_image_2:
                extra_media['angle_image_2'] = self._resolve_image_ref(operation.angle_image_2)[0]
            target = await self.objects.create_setting({
                'canonical_name': operation.name, 'asset_type': operation.asset_type, 'aliases': operation.aliases,
                'description': operation.description, 'base_traits': prompt,
                'is_global': True if not chapters else operation.is_global,
                'metadata': meta,
                'source_chapters': [c.number for c in chapters],
                'last_updated_chapter': max((c.number for c in chapters), default=0),
                **extra_media,
            })
        else:
            variant_values = {
                'name': operation.name,
                'description': operation.description,
                'base_traits': prompt,
                'chapter_numbers': [c.number for c in chapters],
            }
            if operation.images:
                variant_values['images'] = [self._resolve_image_ref(item)[0] for item in operation.images]
            target = await self.objects.create_variant(parent_id, variant_values)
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
        preserve_explicit_location: bool = False,
        extra_text: str | None = None,
    ) -> dict:
        if not asset_ids or not prompt_text:
            return {'asset_ids': asset_ids, 'variant_bindings': bindings}
        from services.video.asset_resolver import _extract_asset_mentions, add_variant_binding

        loaded = {
            asset.id: asset
            for asset in await Asset.filter(id__in=asset_ids).prefetch_related('variants')
        }
        ordered_assets = [loaded[aid] for aid in asset_ids if aid in loaded]
        mentions = _extract_asset_mentions(prompt_text, ordered_assets) if '@' in prompt_text else []
        search_text = f"{prompt_text}\n{extra_text or ''}"

        plain_matched: list[Asset] = []
        mentioned_ids = {asset.id for asset, _ in mentions}
        for asset in ordered_assets:
            if asset.id in mentioned_ids:
                continue
            tokens = [asset.canonical_name, *(asset.aliases or [])]
            if any(isinstance(tok, str) and len(tok.strip()) >= 2 and tok.strip() in search_text for tok in tokens):
                plain_matched.append(asset)

        if not mentions and not plain_matched:
            return {'asset_ids': asset_ids, 'variant_bindings': bindings}

        if prune_unmentioned and mentions:
            kept_ids: list[int] = []
            for asset, _ in mentions:
                if asset.id not in kept_ids:
                    kept_ids.append(asset.id)
            for asset in plain_matched:
                if asset.id not in kept_ids:
                    kept_ids.append(asset.id)
            if preserve_explicit_location:
                explicit_locations = [asset for asset in ordered_assets if asset.asset_type == 2]
                if len(explicit_locations) == 1 and explicit_locations[0].id not in kept_ids:
                    kept_ids.append(explicit_locations[0].id)
                    if explicit_locations[0] not in plain_matched:
                        plain_matched.append(explicit_locations[0])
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
            for asset in plain_matched:
                key = str(asset.id)
                if key not in next_bindings and key not in auto_bindings:
                    add_variant_binding(auto_bindings, asset.id, None)
            next_bindings.update(auto_bindings)

        return {'asset_ids': kept_ids, 'variant_bindings': next_bindings}

    async def _augment_new_scene_bindings(
        self,
        asset_ids: list[int],
        variant_bindings: dict,
        prompt_source: str | None,
        description: str | None,
        visible_names: list[str] | None = None,
    ) -> dict:
        """Auto-bind explicitly @-mentioned or visible project assets and uniquely matched scene locations."""
        from services.video.asset_resolver import _extract_asset_mentions, add_variant_binding

        combined_text = f"{description or ''}\n{prompt_source or ''}"
        project_assets = await Asset.filter(
            novel_id=self.objects.novel_id,
            asset_type__in=[1, 2, 3],
        ).prefetch_related('variants')
        if not project_assets:
            return {'asset_ids': asset_ids, 'variant_bindings': variant_bindings}

        valid_assets = [
            a for a in project_assets
            if ((a.base_traits or '').strip() or (a.description or '').strip())
        ]
        next_ids = list(asset_ids)
        next_bindings = dict(variant_bindings)

        if prompt_source and '@' in prompt_source:
            for asset, variant_name in _extract_asset_mentions(
                prompt_source,
                valid_assets,
                allowed_asset_ids=set(next_ids) if next_ids else None,
            ):
                if asset.id not in next_ids:
                    next_ids.append(asset.id)
                key = str(asset.id)
                if key not in next_bindings:
                    matched = next((v for v in asset.variants if v.name == variant_name), None) if variant_name else None
                    add_variant_binding(next_bindings, asset.id, matched.id if matched else None)

        if visible_names:
            by_name: dict[str, list[Asset]] = {}
            for a in sorted(valid_assets, key=lambda item: (item.asset_type, item.id)):
                by_name.setdefault(a.canonical_name, []).append(a)
            for raw_name in visible_names:
                base_name = str(raw_name).split('#', 1)[0].strip().removeprefix('@').strip('{}')
                candidates = by_name.get(base_name) or []
                chosen = next((a for a in candidates if a.id in next_ids), candidates[0] if candidates else None)
                if chosen and chosen.id not in next_ids:
                    next_ids.append(chosen.id)
                    if str(chosen.id) not in next_bindings:
                        add_variant_binding(next_bindings, chosen.id, None)

        by_id = {a.id: a for a in valid_assets}
        has_location = any(by_id.get(aid) and by_id[aid].asset_type == 2 for aid in next_ids)
        if not has_location:
            scene_assets = [a for a in valid_assets if a.asset_type == 2]
            exact_matches = [
                a for a in scene_assets
                if any(
                    isinstance(tok, str) and len(tok.strip()) >= 2 and tok.strip() in combined_text
                    for tok in (a.canonical_name, *(a.aliases or []))
                )
            ]
            if len(exact_matches) == 1:
                loc = exact_matches[0]
                next_ids.append(loc.id)
                add_variant_binding(next_bindings, loc.id, None)

        return {'asset_ids': next_ids, 'variant_bindings': next_bindings}

    async def bindings(self, scene: Scene, assets, variant_refs):
        from services.video.asset_resolver import add_variant_binding

        inferred_variants: list[AssetVariant] = []
        if assets is not None:
            asset_ids: list[int] = []
            for value in assets:
                resolved = self.service.resolve(value, self.refs, 'asset') if isinstance(value, str) and self.refs.get(value, (None,))[0] == 'asset' else None
                if isinstance(value, str) and resolved is None and self.refs.get(value, (None,))[0] == 'variant':
                    v_id = self.refs[value][1]
                    v_obj = await self.objects.get('variant', v_id)
                    await self.service.creative_target('variant', v_obj.id)
                    inferred_variants.append(v_obj)
                    if v_obj.asset_id not in asset_ids:
                        asset_ids.append(v_obj.asset_id)
                    continue
                if isinstance(value, int) and not await Asset.filter(id=value, novel_id=self.objects.novel_id).exists():
                    v_candidate = await AssetVariant.get_or_none(
                        id=value,
                        asset__novel_id=self.objects.novel_id,
                        asset__deleted_at__isnull=True,
                    )
                    if v_candidate is not None:
                        await self.service.creative_target('variant', v_candidate.id)
                        inferred_variants.append(v_candidate)
                        if v_candidate.asset_id not in asset_ids:
                            asset_ids.append(v_candidate.asset_id)
                        continue
                aid = await self.link_ref(value, 'asset')
                if aid not in asset_ids:
                    asset_ids.append(aid)
        else:
            asset_ids = list(await scene.assets.all().values_list('id', flat=True))
        bindings = {str(key): value for key, value in ((scene.metadata or {}).get('asset_variant_ids') or {}).items()
                    if int(key) in asset_ids}
        if variant_refs is not None:
            bindings = {}
            for value in variant_refs:
                variant_id = await self.link_ref(value, 'variant')
                variant = await self.objects.get('variant', variant_id)
                if variant.asset_id not in asset_ids:
                    asset_ids.append(variant.asset_id)
                add_variant_binding(bindings, variant.asset_id, variant.id)
        for v_obj in inferred_variants:
            add_variant_binding(bindings, v_obj.asset_id, v_obj.id)
        await self.objects.active_assets(asset_ids)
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
            if isinstance(item, dict) and item.get('type') in {'image', 'video', 'audio'} and item.get('url')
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
        from services.creation_agent.scene_reference_media import (
            extract_user_scene_reference_media,
            upgrade_scene_media_references,
            upgrade_visual_media_references,
        )
        from services.creation_agent.skill_execution import current_execution
        execution = current_execution.get()
        entities = await PromptEditService._entities(scene)
        if extract_user_scene_reference_media(scene.metadata):
            entity_names = [n for e in entities for n in (e.name, *e.aliases)]
            if prompt is not None:
                prompt = upgrade_scene_media_references(prompt, scene.metadata, exclude_names=entity_names)
            if structure is not None:
                structure = upgrade_visual_media_references(structure, scene.metadata, exclude_names=entity_names)
            if visual is not None:
                visual = upgrade_visual_media_references(visual, scene.metadata, exclude_names=entity_names)
        strategy = storyboard_strategy_factory.resolve(scene.chapter.novel.storyboard_strategy)
        legacy_params = scene.prompt_params or {}
        # Local edits retain the document's stored rendering language. New
        # structures use this turn's language snapshot.
        language = ((execution.language if execution else (await self.service.prompt_standards.context())['language'])
                    if previous is None else legacy_params.get('prompt_language', 'zh'))
        legacy_params = {**legacy_params, 'prompt_language': language}
        if structure is not None:
            from schemas.scene_normalization import normalize_scene_structure_dict
            rescale_from = (
                previous.duration
                if previous is not None and abs(float(scene.duration) - float(previous.duration)) > 1e-3
                and not (visual and ('actions' in visual.model_fields_set or 'dialogue' in visual.model_fields_set or 'narration' in visual.model_fields_set))
                else None
            )
            merged_dict = normalize_scene_structure_dict(
                {
                    **structure.model_dump(),
                    'sequence': scene.sequence,
                    **(visual.model_dump(exclude_unset=True) if visual else {}),
                    'description': scene.description,
                },
                scene.duration,
                fallback_description=scene.description or '',
                sequence=scene.sequence,
                fill_defaults=previous is None,
                rescale_from=rescale_from,
            )
            candidate = SoraScenePromptConfig.model_validate(merged_dict)
        elif visual is not None or previous is not None:
            from schemas.scene_normalization import normalize_scene_structure_dict
            old = previous or scene
            candidate = current_storyboard_structure(prompt=old.prompt, params=old.prompt_params or {}, sequence=old.sequence,
                description=old.description, duration=old.duration, entities=entities, strategy=strategy)
            if candidate:
                rescale_from = (
                    old.duration
                    if abs(float(scene.duration) - float(old.duration)) > 1e-3
                    and not (visual and ('actions' in visual.model_fields_set or 'dialogue' in visual.model_fields_set or 'narration' in visual.model_fields_set))
                    else None
                )
                merged_dict = normalize_scene_structure_dict(
                    {
                        **candidate.model_dump(),
                        **(visual.model_dump(exclude_unset=True) if visual else {}),
                        'sequence': scene.sequence,
                        'description': scene.description,
                    },
                    scene.duration,
                    fallback_description=scene.description or '',
                    sequence=scene.sequence,
                    fill_defaults=False,
                    rescale_from=rescale_from,
                )
                candidate = SoraScenePromptConfig.model_validate(merged_dict)
            elif visual is not None and (
                not (old.prompt or '').strip()
                or (
                    bool(visual.visual_prose or visual.segments)
                    and bool(visual.actions or visual.segments)
                    and bool(visual.environment)
                    and bool(visual.shot_size_and_camera)
                )
            ):
                merged_dict = normalize_scene_structure_dict(
                    visual.model_dump(exclude_unset=True),
                    scene.duration,
                    fallback_description=scene.description or '',
                    sequence=scene.sequence,
                    fill_defaults=True,
                )
                candidate = SoraScenePromptConfig.model_validate(merged_dict)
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
                if visual is not None and visual.model_fields_set != {'reference_only_types'}:
                    raise ValueError(localized_message('当前是历史手工提示词；请提交完整 prompt 或精确片段替换，保留已有画面和声音'))
                candidate = None
        if use_skill_contract and execution and candidate and prompt is None and "storyboard_contract" in execution.snapshot.contents:
            from schemas.agent_workflow import StructuredSkillStoryboard
            from services.storyboard.validation import prepare_skill_storyboard
            import json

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
            preserve_explicit_location=bool(operation.assets),
            extra_text=operation.description,
        )
        if operation.structure is not None:
            resolved_bindings = await self._augment_new_scene_bindings(
                resolved_bindings['asset_ids'],
                resolved_bindings['variant_bindings'],
                prompt_source,
                operation.description,
                visible_names=operation.structure.visible_asset_names,
            )
        if (
            operation.first_frame_url is not None
            or operation.last_frame_url is not None
            or operation.reference_images is not None
        ):
            media_patch = self._build_scene_media_patch(
                target.metadata,
                first_frame_url=operation.first_frame_url,
                last_frame_url=operation.last_frame_url,
                reference_images=operation.reference_images,
            )
            resolved_bindings['scene_media_metadata'] = media_patch
        await write_fields(self.objects, target, resolved_bindings)
        await self.scene_prompt(target, prompt=operation.prompt, structure=operation.structure)
        self.refs[operation.client_ref] = ('scene', target.id)
        self.created.add(('scene', target.id))
        return await self.record('scene', target, 'create', {}, {
            'order_before': before_order, 'order_after': await self.service._order(chapter.id)})

    async def update_scene(self, operation: UpdateScene):
        target = await self.service.checked('scene', operation.scene_id, self.created)
        await self.objects.ensure_idle('scene', target)
        before = {**await object_state(target), **media_undo_state(target)}
        previous = deepcopy(target)
        old_entities = await PromptEditService._entities(previous)
        old_strategy = storyboard_strategy_factory.resolve(previous.chapter.novel.storyboard_strategy)
        old_structure = current_storyboard_structure(prompt=previous.prompt, params=previous.prompt_params or {},
            sequence=previous.sequence, description=previous.description, duration=previous.duration,
            entities=old_entities, strategy=old_strategy)
        fields = operation.fields
        if fields.duration is not None:
            from models.novel import Novel
            project = await Novel.get(id=self.objects.novel_id)
            if fields.duration > project.shot_duration_max:
                raise ValueError(
                    f"镜头时长超过项目的单分镜最长时长（当前项目上限 {project.shot_duration_max} 秒），请将时长设为不超过 {project.shot_duration_max} 秒或拆分为多个连续镜头"
                )
        if fields.prompt is not None and ('scene', target.id) in self.service.partial_prompts:
            raise ValueError(localized_message('当前提示词只读取了片段，请使用精确片段替换以保留未读取的内容'))
        if fields.prompt_replacements is not None:
            rebased_replacements = await self._rebase_alias_replacements(target, fields.prompt_replacements)
            active_replacements = [r for r in rebased_replacements if r.old != r.new]
            replaced_structure = (
                self._apply_replacements_to_structure(old_structure, active_replacements)
                if old_structure is not None and active_replacements
                else None
            )
            if old_structure is not None and not active_replacements:
                pass
            elif replaced_structure is not None:
                old_structure = replaced_structure
            else:
                try:
                    next_prompt = (
                        replace_prompt_fragments(
                            target.prompt or '',
                            active_replacements,
                            allow_multi_match_min_len=4,
                        )
                        if active_replacements
                        else (target.prompt or '')
                    )
                except ValueError as exc:
                    raise ValueError(f"第 {target.sequence} 镜：{exc}") from None
                fields = fields.model_copy(update={'prompt': next_prompt})
        updates = fields.model_dump(exclude_unset=True, include={'description', 'duration'})
        if fields.assets is not None or fields.variant_refs is not None:
            import json as _json
            from prompts.creation_agent import without_prompt_definitions
            await self.service._check_creation_context(target.chapter_id)
            raw_bindings = await self.bindings(target, fields.assets, fields.variant_refs)
            visual_source = (
                _json.dumps(fields.visual.model_dump(exclude_unset=True), ensure_ascii=False)
                if fields.visual is not None
                else None
            )
            reconciled = await self._reconcile_prompt_bindings(
                raw_bindings['asset_ids'],
                raw_bindings['variant_bindings'],
                fields.prompt if fields.prompt is not None else (visual_source or without_prompt_definitions(target.prompt or '')),
                lock_unspecified_base=fields.assets is not None,
                prune_unmentioned=fields.prompt is not None,
                preserve_explicit_location=fields.assets is not None,
                extra_text=fields.description or target.description,
            )
            if fields.visual is not None:
                reconciled = await self._augment_new_scene_bindings(
                    reconciled['asset_ids'],
                    reconciled['variant_bindings'],
                    visual_source,
                    fields.description or target.description,
                )
            updates.update(reconciled)
        elif fields.visual is not None:
            import json as _json
            current_bindings = await self.bindings(target, None, None)
            visual_source = _json.dumps(fields.visual.model_dump(exclude_unset=True), ensure_ascii=False)
            augmented = await self._augment_new_scene_bindings(
                current_bindings['asset_ids'],
                current_bindings['variant_bindings'],
                visual_source,
                fields.description or target.description,
            )
            if augmented['asset_ids'] != current_bindings['asset_ids']:
                await self.service._check_creation_context(target.chapter_id)
                updates.update(augmented)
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
        if (
            fields.first_frame_url is not None
            or fields.last_frame_url is not None
            or fields.reference_images is not None
        ):
            updates['scene_media_metadata'] = self._build_scene_media_patch(
                target.metadata,
                first_frame_url=fields.first_frame_url,
                last_frame_url=fields.last_frame_url,
                reference_images=fields.reference_images,
            )
        await write_fields(self.objects, target, updates)
        if fields.model_fields_set - {'after', 'first_frame_url', 'last_frame_url', 'reference_images'}:
            try:
                await self.scene_prompt(target, prompt=fields.prompt, structure=old_structure, visual=fields.visual, previous=previous)
            except ValueError as exc:
                if (
                    (fields.assets is not None or fields.variant_refs is not None)
                    and fields.prompt is None
                    and fields.visual is None
                    and 'Prompt 引用了未提供的资产' in str(exc)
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
        before = {**await object_state(target), **media_undo_state(target)}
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
        if kind == 'asset':
            if fields.main_image is not None:
                updates['main_image'] = self._resolve_image_ref(fields.main_image)[0]
                updates['image_source'] = ImageSourceEnum.upload.value
            if fields.angle_image_1 is not None:
                updates['angle_image_1'] = self._resolve_image_ref(fields.angle_image_1)[0]
            if fields.angle_image_2 is not None:
                updates['angle_image_2'] = self._resolve_image_ref(fields.angle_image_2)[0]
            if fields.images is not None and fields.angle_image_1 is None and fields.angle_image_2 is None and fields.main_image is None:
                resolved_imgs = [self._resolve_image_ref(item)[0] for item in fields.images]
                if resolved_imgs:
                    updates['main_image'] = resolved_imgs[0]
                    updates['image_source'] = ImageSourceEnum.upload.value
                if len(resolved_imgs) >= 2:
                    updates['angle_image_1'] = resolved_imgs[1]
                if len(resolved_imgs) >= 3:
                    updates['angle_image_2'] = resolved_imgs[2]
        else:
            if fields.images is not None:
                updates['images'] = [self._resolve_image_ref(item)[0] for item in fields.images]
            elif fields.main_image is not None:
                updates['images'] = [self._resolve_image_ref(fields.main_image)[0]]
        if fields.generation_reference_images is not None:
            next_meta = dict(updates.get('metadata') or target.metadata or {})
            next_meta['generation_reference_images'] = [
                self._resolve_image_ref(item)[0] for item in fields.generation_reference_images
            ]
            updates['metadata'] = next_meta
        await write_fields(self.objects, target, updates)
        return [await self.record(kind, target, 'update', before), *reference_changes]

    _RENDERED_LABEL_PREFIX = re.compile(
        r'^(?:【[^】]{1,12}】\s*)?'
        r'(?:视觉风格|初始画面|同步声音|环境音|人声时间轴|景别与机位|时间与环境|空间关系|画面总述|摄影与镜头|光影与调色|运镜设计|转场衔接|特效限制|允许效果)\s*[：:]\s*'
    )

    @classmethod
    def _apply_replacements_to_structure(
        cls,
        structure: SoraScenePromptConfig,
        replacements,
    ) -> SoraScenePromptConfig | None:
        raw = structure.model_dump(exclude={'prompt'})

        def count_in_node(node, needle: str) -> int:
            if isinstance(node, str):
                return node.count(needle)
            if isinstance(node, list):
                return sum(count_in_node(child, needle) for child in node)
            if isinstance(node, dict):
                return sum(count_in_node(child, needle) for key, child in node.items() if key != 'sequence')
            return 0

        normalized_pairs: list[tuple[str, str]] = []
        seen_olds: set[str] = set()
        for item in replacements:
            old_str, new_str = item.old, item.new
            cnt = count_in_node(raw, old_str)
            if cnt == 0:
                m_old = cls._RENDERED_LABEL_PREFIX.match(old_str)
                if m_old:
                    stripped_old = old_str[m_old.end():].rstrip('；; ')
                    m_new = cls._RENDERED_LABEL_PREFIX.match(new_str)
                    stripped_new = (new_str[m_new.end():] if m_new else new_str).rstrip('；; ')
                    if stripped_old and count_in_node(raw, stripped_old) > 0:
                        old_str, new_str = stripped_old, stripped_new
                        cnt = count_in_node(raw, old_str)
            if cnt == 0:
                return None
            if cnt > 1 and len(old_str.strip()) < 2:
                return None
            if old_str != new_str and old_str not in seen_olds:
                seen_olds.add(old_str)
                normalized_pairs.append((old_str, new_str))

        if not normalized_pairs:
            return structure

        def replace_in_node(node):
            if isinstance(node, str):
                return replace_in_str(node)
            if isinstance(node, list):
                return [replace_in_node(child) for child in node]
            if isinstance(node, dict):
                return {key: (val if key == 'sequence' else replace_in_node(val)) for key, val in node.items()}
            return node

        def replace_in_str(text: str) -> str:
            spans = []
            for old_val, new_val in normalized_pairs:
                start = 0
                while True:
                    idx = text.find(old_val, start)
                    if idx < 0:
                        break
                    end = idx + len(old_val)
                    if any(idx < o_end and o_start < end for o_start, o_end, _ in spans):
                        raise ValueError(localized_message('替换片段不能重叠'))
                    spans.append((idx, end, new_val))
                    start = end
            for s, e, new_val in sorted(spans, reverse=True):
                text = text[:s] + new_val + text[e:]
            return text

        updated = replace_in_node(raw)
        return SoraScenePromptConfig.model_validate(updated)

    async def _rebase_alias_replacements(self, scene: Scene, replacements):
        prompt = scene.prompt or ''
        linked_assets = await scene.assets.all()
        alias_pairs: list[tuple[str, str]] = []
        for asset in linked_assets:
            for alias in (asset.aliases or []):
                if isinstance(alias, str) and alias.strip() and alias.strip() != asset.canonical_name:
                    alias_pairs.append((alias.strip(), asset.canonical_name))
        if not alias_pairs:
            return replacements
        rebased = []
        for item in replacements:
            if prompt.count(item.old) == 1:
                rebased.append(item)
                continue
            candidate_old = item.old
            for old_alias, canonical in alias_pairs:
                candidate_old = candidate_old.replace(f'@{{{old_alias}}}', f'@{{{canonical}}}')
                candidate_old = candidate_old.replace(f'@{{{old_alias}#', f'@{{{canonical}#')
            if candidate_old == item.new and item.new and item.new in prompt:
                continue
            if candidate_old != item.old and prompt.count(candidate_old) == 1:
                rebased.append(item.model_copy(update={'old': candidate_old}))
            else:
                rebased.append(item)
        return rebased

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
            if ('scene', scene.id) in self.service.observed:
                await self.service.checked('scene', scene.id, self.created, write=False)
            await self.objects.ensure_idle('scene', scene)
            await write_fields(self.objects, scene, updates)
            changes.append(await self.record('scene', scene, 'update', before))
        return changes
