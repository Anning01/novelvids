
from utils.messages import localized_message
from controllers.config import ai_model_config_controller, general_config_controller
from utils.crud import CRUDBase
from models.scene import Scene
from pydantic import BaseModel

from schemas.scene import SceneArchiveChange, SceneCreate, SceneUpdate
from models.chapter import Chapter
from models.ai_task import AiTask
from services.ai_task_executor import ai_task_executor
from services.storyboard.strategies import storyboard_strategy_factory
from services.video.capabilities import capabilities_for_config
from services.oss import normalize_media_url
from services.prompt_revision import apply_prompt_precondition
from utils.enums import AiTaskTypeEnum, TaskStatusEnum
from fastapi import HTTPException
from controllers._creation import creation_write
from services.creation_objects import CreationObjects


def _normalize_scene_metadata(metadata: dict) -> dict:
    """写库前把首尾帧与参考素材的签名 URL 降级为 OSS key，避免过期 403。"""
    for key in ("first_frame_url", "last_frame_url"):
        raw = metadata.get(key)
        if isinstance(raw, str) and raw:
            metadata[key] = normalize_media_url(raw) or raw
    sheet = metadata.get("storyboard_sheet")
    if isinstance(sheet, dict):
        for key in ("image_url", "previous_image_url"):
            if isinstance(sheet.get(key), str) and sheet[key]:
                sheet[key] = normalize_media_url(sheet[key]) or sheet[key]
    reference_media = metadata.get("video_reference_media")
    if isinstance(reference_media, list):
        for item in reference_media:
            if isinstance(item, dict):
                raw = item.get("url")
                if isinstance(raw, str) and raw:
                    item["url"] = normalize_media_url(raw) or raw
    tail_ref = metadata.get("previous_scene_last_frame_reference")
    if isinstance(tail_ref, dict):
        raw = tail_ref.get("url")
        if isinstance(raw, str) and raw:
            tail_ref["url"] = normalize_media_url(raw) or raw
    return metadata


class SceneController(CRUDBase[Scene, SceneCreate, SceneUpdate]):
    def __init__(self):
        super().__init__(model=Scene)

    async def _get_with_assets(self, instance_id: int) -> Scene:
        """封装统一的预加载查询"""
        # 这里的 get 调用基类的 get_object_or_404
        instance = await self.get(instance_id)
        await instance.fetch_related("assets")
        return instance

    async def create(self, obj_in: SceneCreate, **kwargs) -> Scene:
        data = obj_in.model_dump(exclude_unset=True)
        asset_ids = data.pop("asset_ids", None)
        data.pop('assets', None)
        if isinstance(data.get("metadata"), dict):
            data["metadata"] = _normalize_scene_metadata(data["metadata"])
        chapter = await Chapter.get_or_none(id=obj_in.chapter_id)
        if chapter is None:
            raise HTTPException(404, localized_message('章节不存在'))
        async with creation_write(chapter.novel_id):
            objects = CreationObjects(chapter.novel_id)
            sequence = data.pop('sequence')
            data.pop('chapter_id')
            ordered = await objects._ordered(chapter.id)
            position = max(0, min(sequence - 1, len(ordered)))
            after_id = ordered[position - 1].id if position else 0
            await objects.validate_variant_bindings(asset_ids or [], (data.get('metadata') or {}).get('asset_variant_ids') or {})
            instance = await objects.create_scene(chapter.id, after_id=after_id, values={**data, **kwargs})
            await objects.bind_assets(instance, asset_ids or [])
        await instance.fetch_related("assets")
        return instance
    
    async def _perform_update(self, scene_id: int, obj_in: BaseModel, method: str) -> Scene:
        """
        统一处理 update 和 patch 的内部逻辑
        method: 'update' | 'patch'
        """
        initial = await self.get(scene_id)
        await initial.fetch_related('chapter')
        async with creation_write(initial.chapter.novel_id):
            instance = await self.get(scene_id)
            objects = CreationObjects(initial.chapter.novel_id)

            data = obj_in.model_dump(exclude_unset=True)
            asset_ids = data.pop("asset_ids", None)
            data.pop('assets', None)
            chapter_id = data.pop('chapter_id', instance.chapter_id)
            if chapter_id != instance.chapter_id:
                raise ValueError(localized_message('分镜不能通过普通编辑转移章节'))
            sequence = data.pop('sequence', None)
            if isinstance(data.get("metadata"), dict):
                data["metadata"] = _normalize_scene_metadata(data["metadata"])

            if not await apply_prompt_precondition(instance, data, "prompt"):
                if method == "patch":
                    instance = await super().patch(instance, data)
                else:
                    instance = await super().update(instance, data)

            ids = asset_ids if asset_ids is not None else await instance.assets.all().values_list('id', flat=True)
            await objects.validate_variant_bindings(ids, (instance.metadata or {}).get('asset_variant_ids') or {})
            if asset_ids is not None:
                await objects.bind_assets(instance, asset_ids)
            if sequence is not None and sequence != instance.sequence:
                ordered = [scene for scene in await objects._ordered(instance.chapter_id) if scene.id != instance.id]
                position = max(0, min(sequence - 1, len(ordered)))
                await objects.move_scene(instance, after_id=ordered[position - 1].id if position else 0)

            # 使用 fetch_related 填充已有的实例，避免重复执行 SELECT ... WHERE id = ...
            await instance.fetch_related("assets")
            return instance

    async def update(self, scene_id: int, obj_in: SceneUpdate) -> Scene:
        return await self._perform_update(scene_id, obj_in, "update")

    async def patch(self, scene_id: int, obj_in: BaseModel) -> Scene:
        return await self._perform_update(scene_id, obj_in, "patch")

    async def remove(self, scene_id: int) -> None:
        instance = await self.get(scene_id)
        await instance.fetch_related('chapter')
        async with creation_write(instance.chapter.novel_id):
            await CreationObjects(instance.chapter.novel_id).archive('scene', scene_id)

    async def change_archive(self, chapter_id: int, change: SceneArchiveChange) -> list[Scene]:
        chapter = await Chapter.get(id=chapter_id)
        async with creation_write(chapter.novel_id):
            ids = list(dict.fromkeys(change.scene_ids))
            if await Scene.with_deleted().filter(chapter_id=chapter.id, id__in=ids).count() != len(ids):
                raise ValueError(localized_message('分镜不属于当前章节'))
            objects = CreationObjects(chapter.novel_id)
            # Restore in reverse removal order so each predecessor is already active.
            if change.action == 'archive':
                for scene_id in reversed(ids):
                    await objects.archive('scene', scene_id)
            else:
                for scene_id in ids:
                    await objects.restore('scene', scene_id)
            return await Scene.filter(chapter_id=chapter.id).order_by('sequence').prefetch_related('assets')

    async def insert_after(self, scene_id: int) -> Scene:
        """在目标分镜后原子插入一个空白分镜，并保持序号连续。"""
        target = await self.get(scene_id)
        await target.fetch_related('chapter')
        async with creation_write(target.chapter.novel_id):
            created = await CreationObjects(target.chapter.novel_id).create_scene(target.chapter_id,
                after_id=target.id, values={'description': '新分镜', 'prompt': '', 'duration': 6})

        await created.fetch_related("assets")
        return created

    async def generate(
        self,
        chapter_id: int,
        replace_existing: bool = False,
        team_id: int | None = None,
        user_id: int | None = None,
        *, assistant_model_config_id: int | None = None, sheet_model_config_id: int | None = None,
        generate_blocking_maps: bool | None = None,
        skill_id: int | None = None,
        video_model_config_id: int | None = None,
        shot_duration_max: int | None = None,
        auto_optimize_video_prompts: bool | None = None,
    ):
        """提交分镜生成任务，返回任务记录供前端轮询。

        一个章节同时只允许一个进行中的分镜拆解任务：用事务锁住章节行，
        在锁内检查活跃任务并创建，避免并发请求重复建任务浪费 token。
        """
        chapter = await Chapter.get(id=chapter_id).prefetch_related("novel")
        if sheet_model_config_id is not None:
            from services.video_enhancement.sources import require_generation_scope
            await require_generation_scope(chapter.novel_id, team_id)
            if not chapter.novel.storyboard_enabled:
                raise HTTPException(409, localized_message('请先在剧本页开启逐镜线稿故事版'))
            await ai_model_config_controller.get_active(AiTaskTypeEnum.reference_image, sheet_model_config_id, team_id=team_id)
        strategy = storyboard_strategy_factory.resolve(
            chapter.novel.storyboard_strategy
        )

        # 1. 获取分镜生成任务的启用配置（团队自定义优先，官方兜底）
        from services.creation_agent.skill_execution import require_agent
        config, _ = await require_agent(team_id, assistant_model_config_id, strict_output=True)

        # 2. 先清理超时异常任务
        await ai_task_executor.cleanup_stale_tasks(AiTaskTypeEnum.storyboard)

        request_params = {
            "chapter_id": chapter.id,
            "novel_id": chapter.novel_id,
            "assistant_model_config_id": config.id,
            "model_config_id": config.id,
            "base_url": config.base_url,
            "api_key": config.api_key,
            "model": config.model,
            "supports_json_output": config.supports_json_output,
            "max_context_characters": config.max_context_characters,
            "prompt_language": await general_config_controller.get_prompt_language(),
            "storyboard_strategy": strategy.key,
            "sheet_model_config_id": sheet_model_config_id,
            "generate_blocking_maps": generate_blocking_maps if generate_blocking_maps is not None else False,
        }
        if getattr(config, "thinking", None):
            request_params["thinking"] = config.thinking
        if config.reasoning_effort:
            request_params['reasoning_effort'] = config.reasoning_effort
        if getattr(config, "max_tokens", None):
            request_params["max_tokens"] = config.max_tokens
        if team_id is not None:
            request_params["team_id"] = team_id
        if user_id is not None:
            request_params["user_id"] = user_id

        # 3. 事务内锁章节行：检查活跃任务并创建任务保持原子性，
        #    同章节并发提交只会创建一个任务，其余请求复用同一个任务。
        async with creation_write(chapter.novel_id) as connection:
            from services.creation_agent.submissions import previous_submission, bind_submission
            previous = await previous_submission(3, {**request_params, "team_id": team_id, "user_id": user_id}, connection)
            if previous:
                return previous
            locked_chapter = await Chapter.filter(
                id=chapter_id
            ).using_db(connection).select_for_update().first()
            if locked_chapter is None:
                raise HTTPException(status_code=404, detail=localized_message('章节不存在'))

            active_tasks = await AiTask.filter(
                task_type=AiTaskTypeEnum.storyboard.value,
                status__in=[
                    TaskStatusEnum.pending.value,
                    TaskStatusEnum.running.value,
                    TaskStatusEnum.queued.value,
                ],
            ).using_db(connection)
            for t in active_tasks:
                if t.request_params.get("chapter_id") == chapter_id:
                    if t.request_params.get("operation") == "blocking_maps":
                        raise HTTPException(409, localized_message("请等待空间定位图任务完成后再生成分镜"))
                    # 已有进行中的任务：直接返回该任务，前端继续轮询，
                    # 避免离开页面再返回时重复提交被 400 拒绝
                    if t.request_params.get("sheet_model_config_id") != sheet_model_config_id:
                        raise HTTPException(409, localized_message("请等待当前任务完成后再切换模型"))
                    if generate_blocking_maps is not None and t.request_params.get('generate_blocking_maps', True) != generate_blocking_maps:
                        raise HTTPException(409, localized_message('请等待当前任务完成后再切换空间定位图设置'))
                    if assistant_model_config_id is not None and t.request_params.get("assistant_model_config_id") != assistant_model_config_id:
                        raise HTTPException(409, localized_message("请等待当前任务完成后再切换模型"))
                    if video_model_config_id is not None and t.request_params.get("video_model_config_id") not in (None, video_model_config_id):
                        raise HTTPException(409, localized_message("请等待当前任务完成后再切换模型"))
                    from services.user_skills import default_builtin_skill_id, snapshot_method
                    selected_method = await snapshot_method(user_id or 0, 'storyboard', skill_id,
                        blocking_maps=t.request_params.get('generate_blocking_maps', False))
                    previous_method = t.request_params.get('creative_method')
                    if (previous_method and previous_method != selected_method) or (
                        not previous_method and selected_method['id'] != default_builtin_skill_id('storyboard')
                    ):
                        raise HTTPException(409, localized_message('已有任务正在运行，请等待完成后再切换技能'))
                    return await bind_submission(t, {**request_params, "team_id": team_id, "user_id": user_id})

            from services.creation_agent.object_state import object_version
            request_params['scene_input_versions'] = {str(scene.id): await object_version(scene) for scene in await Scene.filter(chapter_id=chapter_id)}
            if replace_existing:
                request_params['replace_versions'] = request_params['scene_input_versions']
            target_video_id = video_model_config_id if video_model_config_id is not None else chapter.novel.video_model_config_id
            if target_video_id is not None:
                video_model = await ai_model_config_controller.get_active(
                    AiTaskTypeEnum.video.value, target_video_id, team_id=team_id
                )
            else:
                video_model = await ai_model_config_controller.find_active_default(AiTaskTypeEnum.video.value, team_id=team_id)
            effective_shot_max = shot_duration_max if shot_duration_max is not None else chapter.novel.shot_duration_max
            request_params["shot_duration_range"] = [1, effective_shot_max]
            if video_model is not None:
                capabilities = capabilities_for_config(video_model)
                request_params["shot_duration_range"] = [capabilities.duration_min, min(capabilities.duration_max, effective_shot_max)]
                if request_params["shot_duration_range"][0] > request_params["shot_duration_range"][1]:
                    raise HTTPException(422, localized_message("单分镜最长时长低于所选模型支持的最短时长"))
                request_params["video_model_config_id"] = video_model.id
            novel_updates: list[str] = []
            if video_model_config_id is not None and chapter.novel.video_model_config_id != video_model_config_id:
                chapter.novel.video_model_config_id = video_model_config_id
                novel_updates.append("video_model_config_id")
            if shot_duration_max is not None and chapter.novel.shot_duration_max != shot_duration_max:
                chapter.novel.shot_duration_max = shot_duration_max
                novel_updates.append("shot_duration_max")
            if novel_updates:
                await chapter.novel.save(update_fields=[*novel_updates, "updated_at"], using_db=connection)
            should_fuse_optimizer = (
                auto_optimize_video_prompts
                if auto_optimize_video_prompts is not None
                else (video_model_config_id is not None)
            )
            if should_fuse_optimizer and video_model is not None:
                from services.creation_agent.video_optimizer import optimizer_for_config
                optimizer = optimizer_for_config(video_model)
                if optimizer.get("mode") == "optimize":
                    request_params["video_optimizer"] = optimizer
            from services.creation_agent.strict_text import prepare_text_workflow
            request_params = await prepare_text_workflow(request_params, 'storyboard', skill_id)
            task = await ai_task_executor.submit(
                AiTaskTypeEnum.storyboard,
                request_params,
                db_connection=connection,
            )
        return task


scene_controller = SceneController()
