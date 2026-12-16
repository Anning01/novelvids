
from utils.messages import localized_message
import time
from typing import List

from models.chapter import Chapter
from models.asset import Asset
from models.scene import Scene
from prompts.storyboard import (
    format_storyboard_prompt,
    normalized_storyboard_reference_fields,
    referenced_entities,
)
from services.ai_task_executor import BaseTaskHandler
from services.storyboard.generator import generate_storyboard
from services.storyboard.strategies import storyboard_strategy_factory
from services.storyboard.entities import generation_entities_for_assets, shot_variant_bindings
from services.storyboard.appearances import existing_scene_layouts, previously_seen_assets
from services.creation_agent.memory import creation_memory
from services.creation_objects import CreationObjects, project_write
from schemas.scene import SceneEntity
from utils.prompt_language import normalize_prompt_language


class StoryboardTaskHandler(BaseTaskHandler):
    """Sora 2 超详细分镜生成任务处理器"""

    async def execute(self, request_params: dict) -> dict:
        if request_params.get("operation") == "blocking_maps":
            from services.storyboard.blocking_plans import fill_saved_shots
            return await fill_saved_shots(request_params)
        chapter_id = request_params["chapter_id"]
        from services.creation_agent.strict_text import require_text_execution
        execution = require_text_execution(request_params)
        prompt_language = normalize_prompt_language(request_params.get("prompt_language"))

        # 1. 获取章节和相关资产
        chapter = await Chapter.get(id=chapter_id).prefetch_related("novel")
        if 'replace_versions' not in request_params:
            existing = await Scene.filter(chapter=chapter).order_by('sequence')
            if existing:
                return {'chapter_id': chapter_id, 'scene_ids': [scene.id for scene in existing],
                        'scenes_created': 0, 'total_shots': len(existing), 'preserved_existing': True}
        strategy = storyboard_strategy_factory.resolve(
            request_params.get("storyboard_strategy")
            or chapter.novel.storyboard_strategy
        )
        all_assets = await Asset.filter(novel_id=chapter.novel_id)
        assets = [a for a in all_assets if chapter.number in (a.source_chapters or [])]

        # 2. 构建实体上下文
        from services.creation_agent.step_context import step_context
        plan_context = await step_context(request_params)
        selected = {}
        if plan_context:
            from models.asset_variant import AssetVariant
            selected = {row.asset_id: row.id for row in await AssetVariant.filter(id__in=plan_context.step.variant_ids)}
        loaded = await Asset.filter(id__in=[asset.id for asset in assets]).prefetch_related('variants')
        entities = generation_entities_for_assets(loaded, chapter.number, selected)

        # 3. 调用 OpenAI API 生成分镜
        creative_constraints = await creation_memory.for_generation(chapter, assets)
        from prompts.project_settings import audiovisual_guidance
        creative_constraints.append({"scope": {"kind": "project"},
                                     "content": audiovisual_guidance(chapter.novel.audiovisual_guidance, prompt_language)})
        seen_assets = await previously_seen_assets(chapter, entities)
        duration_limit = (chapter.episode_pacing or {}).get("max_seconds")
        start_time = time.time()

        try:
            storyboard, api_metadata = await generate_storyboard(
                long_text=chapter.production_text,
                episode_pacing=chapter.episode_pacing,
                episode_max_seconds=duration_limit,
                entities=entities,
                prompt_language=prompt_language,
                storyboard_strategy=strategy.key,
                creative_constraints=creative_constraints,
                previously_seen_assets=seen_assets,
                scene_layouts=await existing_scene_layouts(chapter, entities),
                shot_duration_range=request_params.get("shot_duration_range"),
                introduction_descriptions={asset.canonical_name: asset.description or "" for asset in assets},
            )

            end_time = time.time()
            request_duration = end_time - start_time

            from services.creation_agent.skill_execution import current_execution
            execution = current_execution.get()
            optimizer = execution.params.get('video_optimizer', {}) if execution else {}
            optimized = {}
            if optimizer.get('mode') == 'optimize':
                fused_raw = api_metadata.get('fused_model_prompts') or {}
                if fused_raw:
                    from prompts.video_optimizer import normalize_fused_model_prompt
                    for shot in storyboard.shots:
                        normalized = normalize_fused_model_prompt(fused_raw.get(shot.sequence), shot.prompt)
                        if normalized:
                            optimized[shot.sequence] = {
                                'model_type': optimizer['model_type'],
                                'skill': optimizer['skill'],
                                'prompt': normalized,
                            }
                else:
                    from schemas.agent_workflow import CompletePrompt
                    from services.creation_agent.video_optimizer import optimizer_instructions
                    from prompts.video_optimizer import validate_asset_markers
                    for shot in storyboard.shots:
                        async def validate_optimized(draft):
                            validate_asset_markers(draft.prompt, shot.prompt)
                        result = await execution.generate('video', {'segment': f'optimizer:{shot.sequence}', 'generic_prompt': shot.prompt,
                            'submitted_media': [],
                            'duration': shot.duration, 'selected_model_type': optimizer['model_type'],
                            'reference_assets': [entity.model_dump() for entity in entities]}, CompletePrompt,
                            additional_instructions=optimizer_instructions(optimizer), output_validator=validate_optimized,
                            activity_label=localized_message('优化第 {p0}/{p1} 镜视频提示词',
                                                             p0=shot.sequence, p1=len(storyboard.shots)))
                        await validate_optimized(result)
                        optimized[shot.sequence] = {'model_type': optimizer['model_type'], 'skill': optimizer['skill'], 'prompt': result.prompt}

            # 4. 保存分镜到数据库
            scenes_created = await self._save_scenes(
                chapter_id=chapter_id,
                storyboard=storyboard,
                api_metadata=api_metadata,
                request_duration=request_duration,
                prompt_language=prompt_language,
                entities=entities,
                storyboard_strategy=strategy.key,
                optimized_prompts=optimized,
            )

            from services.creation_agent.skill_execution import current_execution
            from models.agent_operation import AgentOperation
            execution = current_execution.get()
            review = await AgentOperation.get_or_none(task_id=execution.params['task_id'],
                key='creative-review:storyboard', state='completed') if execution else None
            notes = review.result.get('notes', []) if review else []

            # 5. 返回结果
            return {
                "chapter_id": chapter_id,
                "scenes_created": len(scenes_created),
                "scene_ids": [s.id for s in scenes_created],
                "storyboard_sheet_task_ids": [], "storyboard_sheet_unsubmitted": [],
                "video_optimizer": {key: value for key, value in optimizer.items() if key != "files"},
                "total_shots": len(storyboard.shots),
                "request_duration": round(request_duration, 2),
                "token_usage": api_metadata.get("usage", {}),
                **({'needs_revision': True, 'review_notes': notes} if notes else {}),
            }

        except Exception as e:
            import httpx
            end_time = time.time()
            request_duration = end_time - start_time
            raw_reason = str(e)
            lowered = raw_reason.lower()
            is_stream_drop = (
                isinstance(e, httpx.TransportError)
                or type(e).__name__ in {"APIConnectionError", "APITimeoutError"}
                or any(term in lowered for term in (
                    "upstream http/2 stream",
                    "stream failed",
                    "peer closed connection",
                    "incomplete chunked read",
                    "connection error",
                ))
            )
            reason = localized_message("模型流式连接中断，本次未扣费") if is_stream_drop else raw_reason
            raise Exception(f"分镜生成失败 (耗时 {request_duration:.2f}s): {reason}") from e

    async def _save_scenes(
        self,
        chapter_id: int,
        storyboard,
        api_metadata: dict,
        request_duration: float,
        prompt_language: str = "zh",
        entities: list[SceneEntity] | None = None,
        storyboard_strategy: str | None = None,
        optimized_prompts: dict | None = None,
    ) -> List[Scene]:
        """将生成的分镜保存到数据库，并在 metadata 中存储元数据"""
        chapter = await Chapter.get(id=chapter_id)
        from services.creation_agent.skill_execution import current_execution
        from services.creation_agent.operation_receipts import execute_step
        execution = current_execution.get()
        from services.creation_agent.strict_text import require_text_execution, verify_chapter_input
        execution = require_text_execution(execution.params if execution else {})
        async def persist():
            async with project_write(chapter.novel_id):
                await execution.before_request()
                await verify_chapter_input(execution.params)
                from services.creation_agent.step_context import validate_step_inputs
                await validate_step_inputs(execution.params)
                from models.ai_task import AiTask
                from services.creation_agent.object_state import object_version
                task = await AiTask.get(id=execution.params['task_id'])
                if 'scene_input_versions' in execution.params:
                    current = {str(row.id): await object_version(row) for row in await Scene.filter(chapter_id=chapter_id)}
                    if current != execution.params['scene_input_versions']:
                        raise ValueError(localized_message('原分镜已有新修改，请重新生成'))
                before = execution.params.get('replace_versions')
                if before is not None:
                    old_scenes = await Scene.filter(chapter_id=chapter.id).order_by('sequence')
                    objects = CreationObjects(chapter.novel_id)
                    snapshots = {str(row.id): await objects.archive('scene', row.id, current_storyboard_task=task) for row in reversed(old_scenes)}
                    task.request_params = {**task.request_params, 'replaced_scene_snapshots': snapshots}
                    await task.save(update_fields=['request_params'])
                rows = await self._persist_scenes(chapter, storyboard, api_metadata, request_duration,
                    prompt_language, entities, storyboard_strategy, optimized_prompts)
                return {'scene_ids': [row.id for row in rows]}
        result = await execute_step(execution.params['task_id'], 'persist:storyboard', persist, atomic=True)
        return await Scene.filter(id__in=result['scene_ids']).order_by('sequence')

    async def _persist_scenes(self, chapter: Chapter, storyboard, api_metadata: dict, request_duration: float,
                             prompt_language: str = "zh", entities: list[SceneEntity] | None = None, storyboard_strategy: str | None = None, optimized_prompts: dict | None = None) -> List[Scene]:
        from services.creation_agent.skill_execution import current_execution
        execution = current_execution.get()
        await chapter.refresh_from_db(fields=["episode_pacing"])
        objects = CreationObjects(chapter.novel_id)
        scenes_created = []
        layouts = {}
        strategy = storyboard_strategy_factory.resolve(storyboard_strategy)
        await chapter.fetch_related("novel")
        from services.story_memory.context import saved_binding
        provenance = await saved_binding(execution.params) if execution else {}
        for shot in storyboard.shots:
            normalized = shot.model_copy(update=normalized_storyboard_reference_fields(shot, entities or []))
            bindings = shot_variant_bindings(normalized, entities or [])
            await objects.validate_variant_bindings([int(key) for key in bindings], bindings)

        for shot in storyboard.shots:
            original_description = shot.description
            reference_updates = normalized_storyboard_reference_fields(
                shot,
                entities or [],
            )
            if reference_updates:
                shot = shot.model_copy(update=reference_updates)

            # 构建 prompt JSON 对象
            prompt_params = {
                "shot_size_and_camera": shot.shot_size_and_camera,
                "visual_style": shot.visual_style,
                "effect_restrictions": shot.effect_restrictions,
                "time_setting": shot.time_setting,
                "environment": shot.environment,
                "spatial_relationships": shot.spatial_relationships,
                "visual_prose": shot.visual_prose,
                "actions": shot.actions,
                "format_and_look": shot.format_and_look,
                "lenses_and_filtration": shot.lenses_and_filtration,
                "lighting_and_atmosphere": shot.lighting_and_atmosphere,
                "grade_and_palette": shot.grade_and_palette,
                "camera_movement": shot.camera_movement,
                "sound_design": shot.sound_design,
                "narration": shot.narration,
                "dialogue": shot.dialogue,
                "transition": shot.transition,
                "allowed_effects": shot.allowed_effects,
            }

            # 解析 duration 为浮点数
            source_numbers = api_metadata.get("source_scene_numbers") or []
            if source_numbers and source_numbers[shot.sequence - 1]:
                prompt_params["source_scene_number"] = source_numbers[shot.sequence - 1]
            if shot.duration_split_part is not None:
                prompt_params["duration_split_part"] = shot.duration_split_part
            if shot.segments:
                prompt_params["segments"] = [segment.model_dump() for segment in shot.segments]
            if shot.visible_asset_names is not None:
                prompt_params["visible_asset_names"] = shot.visible_asset_names
            if api_metadata.get("visual_style_anchor"):
                prompt_params["visual_style_anchor"] = api_metadata["visual_style_anchor"]
                prompt_params["visual_style_anchor_sig"] = api_metadata.get("visual_style_anchor_sig", "")
            if shot.reference_only_types:
                prompt_params["reference_only_types"] = list(shot.reference_only_types)
            duration_value = float(shot.duration.replace("s", ""))

            # 构建 metadata，包含 API 元数据
            scene_metadata = {
                "shot_title": original_description,
                "duration_str": shot.duration,
                "sequence_id": shot.sequence,
                # API 调用元数据
                "api_metadata": {
                    "model": api_metadata.get("model"),
                    "response_id": api_metadata.get("response_id"),
                    "created": api_metadata.get("created"),
                    "system_fingerprint": api_metadata.get("system_fingerprint"),
                },
                # Token 使用情况
                "token_usage": api_metadata.get("usage", {}),
                # 请求参数
                "request_duration": round(request_duration, 2),
                "prompt_language": normalize_prompt_language(prompt_language),
                "generation_batch_count": api_metadata.get("batch_count", 1),
                "storyboard_strategy": strategy.key,
                "storyboard_strategy_name": strategy.name,
            }
            if provenance:
                scene_metadata['story_memory'] = provenance

            # 如果有拒绝信息，添加到 metadata
            if "refusal" in api_metadata:
                scene_metadata["refusal"] = api_metadata["refusal"]
            generic_prompt = shot.prompt or format_storyboard_prompt(shot, prompt_language,
                entities=entities or [], strategy=strategy)
            prompt = generic_prompt
            prompt_params['prompt_language'] = prompt_language
            prompt_params['rendering_version'] = 'agent-skills-v1'
            if execution:
                prompt_params['prompt_contract_version'] = execution.params['output_contract']['version']
                creative_method = execution.params.get('creative_method') or {}
                if creative_method.get('version_label') or creative_method.get('name'):
                    scene_metadata['storyboard_skill'] = {
                        'id': creative_method.get('id', 0),
                        'name': creative_method.get('name', ''),
                        'version_label': creative_method.get('version_label', ''),
                    }
            if optimized_prompts and shot.sequence in optimized_prompts:
                opt_entry = optimized_prompts[shot.sequence]
                opt_text = opt_entry['prompt']
                opt_model_type = opt_entry['model_type']
                prompt_params["model_optimized_prompt"] = opt_entry
                prompt_params["generic_prompt"] = generic_prompt
                scene_metadata["generic_video_prompt"] = generic_prompt
                scene_metadata["video_prompt_model"] = opt_model_type
                scene_metadata["video_prompt_versions"] = {
                    opt_model_type: {"prompt": opt_text, "input": ""},
                }
                prompt = opt_text
            if shot.blocking_map:
                from services.storyboard.blocking_staging import prompt_signature, stage
                source = shot.blocking_map
                if source.layout:
                    key = (source.layout.id, source.layout.name, source.orientation)
                    source = source.model_copy(update={'layout': layouts.setdefault(key, source.layout)})
                plan = stage(source, prompt, entities or [])
                prompt_params['blocking_map'] = plan.model_dump(exclude_none=True)
                prompt_params['blocking_prompt_signature'] = prompt_signature(prompt)
            if chapter.novel.storyboard_enabled:
                import json
                from prompts.skills.scripts.storyboard_sheets import prepare
                from prompts.skill_pack import read_skill
                templates = json.loads(read_skill("storyboard_sheet_templates"))[normalize_prompt_language(prompt_language)]
                data = shot.model_dump()
                data["prompt"] = generic_prompt
                if shot.blocking_map:
                    data["blocking_map"] = prompt_params["blocking_map"]
                prompt_params["storyboard_sheet"] = prepare({"shots": [data]}, templates)[0]
            # 镜头实际引用的资产 ID，持久化到 scene.assets（与画布工作流共用同一份引用数据）
            referenced_asset_ids = list(dict.fromkeys(
                entity.asset_id
                for entity in referenced_entities(shot, entities or [])
                if entity.asset_id is not None
            ))

            # 创建 Scene 记录
            scene = await objects.create_scene(chapter.id, after_id=None, values=dict(
                description=original_description,
                prompt_params=prompt_params,
                prompt=prompt,
                duration=duration_value,
                metadata=scene_metadata
            ))
            await objects.bind_assets(scene, referenced_asset_ids)
            bindings = shot_variant_bindings(shot, entities or [])
            if bindings:
                scene.metadata = {**scene.metadata, 'asset_variant_ids': bindings}
                await scene.save(update_fields=['metadata'])

            scenes_created.append(scene)

        return scenes_created
