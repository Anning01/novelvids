"""Persist video reservations before assistant execution; keep the public Video response."""

from utils.messages import localized_message

from fastapi import HTTPException
from models.ai_task import AiTask
from models.scene import Scene
from models.video import Video
from services.creation_objects import project_write as creation_write
from services.media_tasks import prepare_media_task
from utils.enums import AiTaskTypeEnum


async def submit_video(req, *, media_base_url="", team_id=None, user_id=None):
    from controllers.config import ai_model_config_controller
    from services.video import get_record_model_type
    from services.language import configured_language
    from services.balance import ensure_solvent

    from services.creation_agent.submissions import submission

    envelope = submission.get() or {}
    if req.request_id is None and envelope.get("submission_id"):
        req = req.model_copy(update={"request_id": envelope["submission_id"]})
    scene = await Scene.get_or_none(id=req.scene_id).prefetch_related("chapter")
    if scene is None:
        raise HTTPException(404, localized_message("分镜不存在"))
    auto_snapshot = None
    if req.auto_enhancement:
        from services.video_enhancement.automatic import enhancement_snapshot
        from services.video_enhancement.sources import require_generation_scope
        await require_generation_scope(scene.chapter.novel_id, team_id)
        auto_snapshot = await enhancement_snapshot(req.auto_enhancement, team_id)
    auto_audio_snapshot = None
    if getattr(req, "auto_audio_enhancement", None) and req.auto_audio_enhancement.enabled:
        from services.seed_audio.audio_enhancement import audio_enhancement_snapshot
        auto_audio_snapshot = await audio_enhancement_snapshot(req.auto_audio_enhancement, team_id)
    config = await ai_model_config_controller.get_active(
        AiTaskTypeEnum.video.value, req.model_config_id, team_id=team_id
    )
    from services.video.capabilities import capabilities_for_config, validate_selection

    selection = validate_selection(
        capabilities_for_config(config),
        generation_mode=req.generation_mode,
        resolution=req.resolution,
        aspect_ratio=req.aspect_ratio,
        duration=req.duration if req.duration is not None else int(scene.duration or 6),
        output_format=req.output_format,
        generate_audio=req.generate_audio,
        return_last_frame=req.return_last_frame,
    )
    if req.auto_enhancement:
        from services.video_enhancement.contract import RESOLUTION_SHORT_SIDE, resolution_short_side
        if (resolution_short_side(selection.resolution) or 0) >= RESOLUTION_SHORT_SIDE[req.auto_enhancement.resolution]:
            raise HTTPException(422, localized_message('自动高清化目标必须高于生成分辨率'))
    if req.generation_mode == "keyframes" and (
        not req.first_frame_url or not req.last_frame_url or req.reference_media
    ):
        raise HTTPException(
            400, localized_message("首尾帧模式需要两张关键帧且不能使用参考素材")
        )
    # 提交即预检：平台托管模型按本次请求的预估成本校验「余额 − 在途」，自配 Key 模型仅做欠费/限额预检。
    # 真正的额度占用仍在 begin_platform_call 写事务锁内落 pending 记录。
    from services.billing.platform import estimate_platform_cost, is_platform_model

    media = list(req.reference_media or [])
    image_refs = sum(1 for item in media if str(getattr(item, "type", "")) == "image")
    keyframe_images = int(bool(getattr(req, "first_frame_url", None))) + int(bool(getattr(req, "last_frame_url", None)))
    reserve = (
        estimate_platform_cost(config, "video", {
            "duration": selection.duration,
            "resolution": selection.resolution,
            "input_image_count": image_refs + keyframe_images,
            "has_video_reference": any(str(getattr(item, "type", "")) == "video" for item in media),
        })
        if is_platform_model(config)
        else None
    )
    if auto_audio_snapshot and selection.duration > 0:
        from services.seed_audio.audio_enhancement import resolve_audio_enhancement_config
        audio_cfg = await resolve_audio_enhancement_config(req.auto_audio_enhancement.model_config_id, team_id)
        if is_platform_model(audio_cfg):
            audio_est = estimate_platform_cost(audio_cfg, "audio_enhancement", {"duration_seconds": selection.duration})
            reserve = (reserve or 0) + audio_est
    await ensure_solvent(team_id, user_id, reserve=reserve)
    params = await prepare_media_task(
        {
            "novel_id": scene.chapter.novel_id,
            "chapter_id": scene.chapter_id,
            "team_id": team_id,
            "user_id": user_id,
            "model_config_id": config.id,
            "operation": "video",
            "video_request": req.model_dump(mode="json"),
            "media_base_url": media_base_url,
            "prompt_language": await configured_language(),
            **({'auto_enhancement_snapshot': auto_snapshot} if auto_snapshot else {}),
            **({'auto_audio_enhancement_snapshot': auto_audio_snapshot} if auto_audio_snapshot else {}),
        }
    )
    async with creation_write(scene.chapter.novel_id) as connection:
        from services.creation_agent.submissions import (
            previous_submission,
            submit_once,
            bind_submission,
        )

        previous = await previous_submission(4, params, connection)
        if previous:
            return await Video.get(id=previous.request_params["video_id"]).using_db(
                connection
            )
        # 进行中的旧视频不再复用：用户可立即换渠道再次生成，旧任务照常收口结算。
        for video in (
            await Video.filter(scene_id=scene.id).using_db(connection).order_by("-id")
        ):
            metadata = video.metadata or {}
            if req.request_id and metadata.get("request_id") == str(req.request_id):
                if metadata.get("video_request") != params["video_request"]:
                    raise HTTPException(
                        409, localized_message("同一请求标识不能对应不同内容")
                    )
                await bind_submission(
                    await AiTask.get(id=metadata["agent_run_id"]), params
                )
                return video

        async def create(connection):
            task = await AiTask.create(
                task_type=AiTaskTypeEnum.video.value,
                status=6,
                request_params=params,
                using_db=connection,
            )
            video = await Video.create(
                scene=scene,
                model_type=get_record_model_type(config).value,
                status=6,
                metadata={
                    "agent_run_id": str(task.id),
                    "request_id": str(req.request_id) if req.request_id else None,
                    "video_request": params["video_request"],
                    "novel_id": scene.chapter.novel_id,
                    "model_config_id": config.id,
                    "model_name": config.name,
                    "model": config.model,
                    "video_model_type": config.video_model_type,
                    "api_protocol": config.api_protocol,
                    "group_name": config.group_name,
                    "team_id": team_id,
                    "user_id": user_id,
                },
                using_db=connection,
            )
            task.request_params = {**params, "video_id": video.id}
            await task.save(using_db=connection, update_fields=["request_params"])
            if auto_audio_snapshot:
                from models.agent_operation import AgentOperation
                from services.seed_audio.audio_enhancement import KEY as AUDIO_KEY
                await AgentOperation.create(task=task, key=AUDIO_KEY, result={'stage': 'waiting_video'}, using_db=connection)
                video.metadata = {**video.metadata, 'auto_audio_enhancement': {'stage': 'waiting_video'}}
                await video.save(using_db=connection, update_fields=['metadata'])
            if req.auto_enhancement:
                from models.agent_operation import AgentOperation
                from services.video_enhancement.automatic import KEY
                await AgentOperation.create(task=task, key=KEY, result={'stage': 'waiting_video'}, using_db=connection)
                video.metadata = {**video.metadata, 'auto_enhancement': {'stage': 'waiting_video'}}
                await video.save(using_db=connection, update_fields=['metadata'])
            return task

        task = await submit_once(4, params, create)
        video = await Video.get(id=task.request_params["video_id"]).using_db(connection)
    return video


class VideoProductionHandler:
    def timeout_seconds(self, params):
        return 600

    async def execute(self, params):
        from controllers.video import video_controller
        from schemas.video import VideoGenerateRequest
        from services.creation_agent.skill_execution import current_execution
        from services.creation_agent.operation_receipts import execute_step
        from schemas.agent_workflow import CompletePrompt

        execution = current_execution.get()
        from models.agent_operation import AgentOperation
        from services.creation_agent.waiting import WaitingForMedia
        completed = await AgentOperation.get_or_none(task_id=params['task_id'], key='media:video', state='completed')
        if completed:
            raise WaitingForMedia(completed.result)
        req = VideoGenerateRequest.model_validate(params["video_request"])
        scene = await Scene.get(id=req.scene_id)
        if execution and params.get('creation_plan_id'):
            from services.creation_agent.media_preparation import prepare_planned_media
            await prepare_planned_media(execution, kind='scene', target=scene)
        if not (scene.prompt or "").strip() and execution:
            generated = await execution.generate(
                "video",
                {
                    "description": scene.description,
                    "structure": scene.prompt_params,
                    "duration": scene.duration,
                },
                CompletePrompt,
            )
            async with creation_write(params["novel_id"]):
                await scene.refresh_from_db()
                if not (scene.prompt or "").strip() and execution:
                    scene.prompt = generated.prompt
                    await scene.save(update_fields=["prompt", "updated_at"])

        async def invoke():
            if execution:
                await execution.before_request()
            else:
                from services.media_tasks import check_media_task
                await check_media_task(params)
            if execution and params.get('creation_plan_id'):
                from services.creation_agent.media_preparation import validate_prepared_media
                await validate_prepared_media(execution, scene)
            video = await video_controller._submit_generation(
                req,
                media_base_url=params.get("media_base_url", ""),
                team_id=params.get("team_id"),
                user_id=params.get("user_id"),
                reserved_video_id=params["video_id"],
            )
            return {"video_id": video.id, "external_task_id": video.external_task_id}

        result = await execute_step(
            params["task_id"], "media:video", invoke, external=True
        )
        from services.creation_agent.waiting import WaitingForMedia

        raise WaitingForMedia(result)
