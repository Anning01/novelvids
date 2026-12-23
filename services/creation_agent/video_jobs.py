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
    await _preflight_video_references(
        req,
        scene=scene,
        config=config,
        capabilities=capabilities_for_config(config),
        selection=selection,
        team_id=team_id,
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


async def _preflight_video_references(req, *, scene, config, capabilities, selection, team_id=None) -> None:
    """在创建排队任务前同步拦截超限的参考数量、单文件大小与音视频时长。"""
    from pathlib import Path
    from config import settings
    from models.novel import Novel
    from schemas.video import VideoReferenceMedia
    from services.storyboard.blocking_reference import BLOCKING_ID, blocking_sources, resolve_provider_image
    from services.video.content import limit_subject_images
    from services.video.reference_media import (
        _validate_geometry,
        reference_mention_syntax,
        select_referenced_media,
        verify_local_reference,
        verify_remote_or_inline_reference,
    )
    from services.video.voice_references import resolve_voice_references
    from controllers.video import is_cat_media_model, normalize_selected_variant_ids, resolve_assets
    from prompts.storyboard_sheet_binding import bind_blocking, blocking_rules, unbind_blocking

    def _check_local_image_size(url: str | None) -> None:
        if not url or capabilities.reference_image_max_size_mb is None or not url.startswith("/media/"):
            return
        media_root = Path(settings.MEDIA_PATH).resolve()
        candidate = (media_root / Path(url.removeprefix("/media/")).as_posix()).resolve()
        if media_root in candidate.parents and candidate.is_file():
            if candidate.stat().st_size > capabilities.reference_image_max_size_mb * 1024 * 1024:
                raise HTTPException(
                    400,
                    detail=localized_message('单张参考图片不能超过 {p1}MB', p1=f'{capabilities.reference_image_max_size_mb}'),
                )

    if req.generation_mode == "keyframes":
        _check_local_image_size(req.first_frame_url)
        _check_local_image_size(req.last_frame_url)
        return

    await scene.fetch_related("assets")
    metadata = scene.metadata if isinstance(scene.metadata, dict) else {}
    prompt = (scene.prompt or "").strip()
    prompt_model = str(metadata.get("video_prompt_model") or "")
    general = (
        metadata.get("generic_video_prompt")
        or (scene.prompt_params or {}).get("generic_prompt")
        or ((metadata.get("work_package") or {}).get("drafts") or {}).get("general")
        or (metadata.get("work_package") or {}).get("prompt")
        or ""
    )
    references = list(req.reference_media or [])
    sources = blocking_sources(scene.id, metadata)
    blocking_url = await resolve_provider_image(scene, sources)
    references = [
        item
        for item in references
        if item.mention_url != BLOCKING_ID and item.url not in sources and item.url != blocking_url
    ]
    marker = reference_mention_syntax("image", BLOCKING_ID)
    if blocking_url:
        references.append(
            VideoReferenceMedia(type="image", url=blocking_url, mention_url=BLOCKING_ID, name=localized_message("空间定位图"))
        )
        rules = blocking_rules(metadata.get("prompt_language", "zh"))
        prompt = bind_blocking(prompt, rules.get(prompt_model, rules["general"]), marker)
    else:
        prompt = unbind_blocking(prompt, marker)
        general = unbind_blocking(general, marker)

    asset_prompt = general + "\n" + prompt if prompt_model else prompt
    novel_id = scene.chapter.novel_id
    try:
        subjects = await resolve_assets(
            (general or prompt) if prompt_model else asset_prompt,
            novel_id,
            chapter_number=scene.chapter.number,
            selected_asset_ids=[asset.id for asset in scene.assets],
            selected_variant_ids=normalize_selected_variant_ids(metadata.get("asset_variant_ids")),
            **({"include_selected": True} if prompt_model else {}),
        )
    except ValueError as error:
        raise HTTPException(409, detail=str(error)) from None

    referenced_media = select_referenced_media(asset_prompt, references)
    novel = await Novel.get_or_none(id=novel_id)
    cat_media = is_cat_media_model(config)
    use_reference_audio = selection.generate_audio or capabilities.reference_audio_without_output_toggle
    voice_references = (
        await resolve_voice_references(
            scene=scene,
            novel=novel,
            subjects=subjects,
            capabilities=capabilities,
            cat_media=cat_media,
        )
        if novel and use_reference_audio
        else []
    )

    seen_references: set[tuple[str, str]] = set()
    ref_images: list[str] = []
    ref_videos: list[str] = []
    ref_video_duration = 0.0
    ref_audios: list[str] = []
    ref_audio_durations: dict[str, float] = {}

    for reference in referenced_media:
        library_verified = None
        if reference.library_resource_id is not None:
            from services.resource_references import reference_kind, resource_for, validate_resource_model
            resource = await resource_for(
                (novel.team_id or 0) if settings.AUTH_ENABLED and novel else 0,
                reference.library_resource_id,
                kind=None,
            )
            validate_resource_model(resource, capabilities)
            if reference.type != reference_kind(resource):
                raise HTTPException(400, detail=localized_message("引用类型与资源类型不一致"))
            reference.url = resource.storage_ref
            for field in ("duration", "width", "height", "fps", "codec", "content_type", "size_bytes"):
                if field in resource.media:
                    setattr(reference, field, resource.media[field])
            library_verified = resource.media
        identity = (reference.type, reference.url)
        if identity in seen_references:
            continue
        seen_references.add(identity)
        verified = library_verified or await verify_local_reference(reference.type, reference.url, capabilities)
        if verified is None:
            missing_meta = (
                (reference.width is None or reference.height is None or reference.size_bytes is None)
                if reference.type == "image"
                else (reference.duration is None or reference.size_bytes is None)
                if reference.type == "audio"
                else (
                    reference.width is None
                    or reference.height is None
                    or reference.duration is None
                    or reference.size_bytes is None
                )
            )
            verified = await verify_remote_or_inline_reference(
                reference.type,
                reference.url,
                capabilities,
                probe_remote=missing_meta,
            )

        if reference.type == "image":
            if capabilities.max_reference_images is not None and capabilities.max_reference_images <= 0:
                raise HTTPException(400, detail=localized_message('当前模型不支持参考图片'))
            if verified is None and reference.width is not None and reference.height is not None:
                _validate_geometry("image", reference.width, reference.height, capabilities)
            if (
                capabilities.reference_image_max_size_mb is not None
                and reference.size_bytes is not None
                and reference.size_bytes > capabilities.reference_image_max_size_mb * 1024 * 1024
            ):
                raise HTTPException(
                    400,
                    detail=localized_message('单张参考图片不能超过 {p1}MB', p1=f'{capabilities.reference_image_max_size_mb}'),
                )
            _check_local_image_size(reference.url)
            ref_images.append(reference.url)
            continue

        if reference.type == "audio":
            if capabilities.max_reference_audios is not None and capabilities.max_reference_audios <= 0:
                raise HTTPException(400, detail=localized_message('当前模型不支持参考音频'))
            if not use_reference_audio:
                raise HTTPException(400, detail=localized_message('使用参考音频时需开启生成音频'))
            if (
                capabilities.reference_audio_max_size_mb is not None
                and reference.size_bytes is not None
                and reference.size_bytes > capabilities.reference_audio_max_size_mb * 1024 * 1024
            ):
                raise HTTPException(
                    400,
                    detail=localized_message('单段参考音频不能超过 {p1}MB', p1=f'{capabilities.reference_audio_max_size_mb}'),
                )
            duration_value = (verified or {}).get("duration") or reference.duration
            if duration_value is not None:
                audio_duration = float(duration_value)
                aud_max = capabilities.reference_audio_duration_max
                if audio_duration < capabilities.reference_audio_duration_min or (
                    aud_max is not None and audio_duration > aud_max
                ):
                    raise HTTPException(
                        400,
                        detail=localized_message(
                            '当前模型要求单段参考音频时长为 {p1}-{p3} 秒',
                            p1=f'{capabilities.reference_audio_duration_min}',
                            p3=f'{aud_max if aud_max is not None else "∞"}',
                        ),
                    )
                ref_audio_durations.setdefault(reference.url, audio_duration)
            ref_audios.append(reference.url)
            continue

        if capabilities.max_reference_videos is not None and capabilities.max_reference_videos <= 0:
            raise HTTPException(400, detail=localized_message('当前模型不支持参考视频'))
        if verified is None and reference.width is not None and reference.height is not None:
            _validate_geometry("video", reference.width, reference.height, capabilities)
        if (
            capabilities.reference_video_max_size_mb is not None
            and reference.size_bytes is not None
            and reference.size_bytes > capabilities.reference_video_max_size_mb * 1024 * 1024
        ):
            raise HTTPException(
                400,
                detail=localized_message('单个参考视频不能超过 {p1}MB', p1=f'{capabilities.reference_video_max_size_mb}'),
            )
        duration_value = (verified or {}).get("duration") or reference.duration
        if duration_value is not None:
            vid_dur = float(duration_value)
            vid_max = capabilities.reference_video_duration_max
            if vid_dur < capabilities.reference_media_duration_min or (vid_max is not None and vid_dur > vid_max):
                raise HTTPException(
                    400,
                    detail=localized_message(
                        '当前模型要求单个参考视频时长为 {p1}-{p3} 秒',
                        p1=f'{capabilities.reference_media_duration_min}',
                        p3=f'{vid_max if vid_max is not None else "∞"}',
                    ),
                )
            ref_video_duration += vid_dur
        ref_videos.append(reference.url)

    trimmed_subjects = (
        limit_subject_images(subjects, capabilities.max_reference_images, ref_images)
        if capabilities.max_reference_images is not None
        else subjects
    )
    subject_imgs = [img for subj in trimmed_subjects for img in subj.get("images", [])]
    for img_url in subject_imgs:
        _check_local_image_size(img_url)
    ordered_images = list(dict.fromkeys(subject_imgs + ref_images))
    if capabilities.max_reference_images is not None and len(ordered_images) > capabilities.max_reference_images:
        if capabilities.max_reference_images <= 0:
            raise HTTPException(400, detail=localized_message('当前模型不支持参考图片'))
        raise HTTPException(
            400,
            detail=localized_message('当前模型最多接收 {p1} 张参考图片，已包含分镜所选资产图', p1=f'{capabilities.max_reference_images}'),
        )
    if capabilities.max_reference_videos is not None and len(ref_videos) > capabilities.max_reference_videos:
        raise HTTPException(400, detail=localized_message('当前模型最多接收 {p1} 个参考视频', p1=f'{capabilities.max_reference_videos}'))
    if (
        capabilities.reference_video_total_duration_max is not None
        and ref_video_duration > capabilities.reference_video_total_duration_max + 0.001
    ):
        raise HTTPException(
            400,
            detail=localized_message('当前模型参考视频总时长不能超过 {p1} 秒', p1=f'{capabilities.reference_video_total_duration_max}'),
        )
    if (
        capabilities.input_output_video_duration_max is not None
        and selection.duration != -1
        and ref_video_duration + selection.duration > capabilities.input_output_video_duration_max + 0.001
    ):
        raise HTTPException(
            400,
            detail=localized_message('当前模型要求输入参考视频与输出视频总时长不超过 {p1} 秒', p1=f'{capabilities.input_output_video_duration_max}'),
        )

    audio_keys = list(dict.fromkeys([*(f"voice:{item.reference_id}" for item in voice_references), *ref_audios]))
    if capabilities.max_reference_audios is not None and len(audio_keys) > capabilities.max_reference_audios:
        raise HTTPException(
            400,
            detail=localized_message('当前模型最多接收 {p1} 段参考音频', p1=f'{capabilities.max_reference_audios}'),
        )
    total_audio_duration = sum(float(item.duration) for item in voice_references if item.duration is not None) + sum(
        ref_audio_durations.values()
    )
    if (
        capabilities.reference_audio_total_duration_max is not None
        and total_audio_duration > capabilities.reference_audio_total_duration_max + 0.001
    ):
        raise HTTPException(
            400,
            detail=localized_message('当前镜头参考音频总时长为 {p1} 秒，当前模型最多允许 {p3} 秒', p1=f'{total_audio_duration:g}', p3=f'{capabilities.reference_audio_total_duration_max}'),
        )

    total_refs = len(ordered_images) + len(ref_videos) + len(audio_keys)
    if capabilities.max_total_references is not None and total_refs > capabilities.max_total_references:
        raise HTTPException(
            400,
            detail=localized_message(
                '当前模型最多接收 {p1} 个参考素材（当前图片、视频与音频共 {p3} 个）',
                p1=f'{capabilities.max_total_references}',
                p3=f'{total_refs}',
            ),
        )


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
