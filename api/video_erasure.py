from __future__ import annotations

from pathlib import Path
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, RedirectResponse, StreamingResponse

from auth.deps import AuthContext, get_auth_context, require_roles
from config import settings
from schemas.video_erasure import (
    AudioAgentTurnIn,
    AudioDraftPatchIn,
    AudioPromptOptimizeIn,
    AudioTaskStartIn,
    ErasureCapabilitiesOut,
    ErasureHistoryStageIn,
    ErasureKind,
    ErasureTaskCreateIn,
    ErasureTaskOut,
    ErasureUploadOut,
)
from services.ai_task_executor import ai_task_executor
from services.oss import oss, resolve_media_url
from services.video_erasure.history import (
    list_history_episodes,
    list_history_projects,
    stage_history_episode,
)
from services.video_erasure.service import (
    create_erasure_task,
    delete_erasure_task,
    describe_erasure_task,
    get_capabilities,
    get_erasure_task,
    list_erasure_task_versions,
    list_erasure_tasks,
    start_audio_enhancement_task,
    update_audio_task_draft,
    upload_source_video,
)
from utils.messages import localized_message
from utils.response_format import ResponseSchema

router = APIRouter()
_EDITOR = Depends(require_roles("admin", "creator"))


@router.get("/capabilities", summary="获取去水印/去字幕能力与单价", response_model=ResponseSchema[ErasureCapabilitiesOut])
async def erasure_capabilities(
    kind: ErasureKind = Query(...),
    ctx: AuthContext = Depends(get_auth_context),
):
    return ResponseSchema(data=await get_capabilities(kind, ctx))


@router.post("/upload", summary="上传待处理视频并读取时长", response_model=ResponseSchema[ErasureUploadOut])
async def erasure_upload(
    file: UploadFile = File(...),
    ctx: AuthContext = Depends(get_auth_context),
    _= _EDITOR,
):
    return ResponseSchema(data=await upload_source_video(file, ctx))


@router.get("/tasks", summary="获取去水印/去字幕任务列表", response_model=ResponseSchema)
async def erasure_list(
    kind: ErasureKind | None = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    ctx: AuthContext = Depends(get_auth_context),
):
    return ResponseSchema(data=await list_erasure_tasks(kind, ctx, page=page, page_size=page_size))


@router.post("/tasks", summary="提交视频编辑任务或创建待确认提示词草稿", response_model=ResponseSchema[ErasureTaskOut])
async def erasure_create(
    payload: ErasureTaskCreateIn,
    background_tasks: BackgroundTasks,
    ctx: AuthContext = Depends(get_auth_context),
    _= _EDITOR,
):
    erasure, ai_task = await create_erasure_task(payload, ctx)
    if ai_task is not None:
        background_tasks.add_task(ai_task_executor.run, ai_task)
    return ResponseSchema(data=describe_erasure_task(erasure))


@router.patch("/tasks/{task_id}/draft", summary="保存音频增强提示词草稿手动修改", response_model=ResponseSchema[ErasureTaskOut])
async def erasure_patch_audio_draft(
    task_id: UUID,
    payload: AudioDraftPatchIn,
    ctx: AuthContext = Depends(get_auth_context),
    _= _EDITOR,
):
    row = await update_audio_task_draft(task_id, payload, ctx)
    return ResponseSchema(data=describe_erasure_task(row))


@router.post("/tasks/{task_id}/start", summary="确认具体提示词后正式启动音频质感增强合成", response_model=ResponseSchema[ErasureTaskOut])
async def erasure_start_audio_task(
    task_id: UUID,
    payload: AudioTaskStartIn,
    background_tasks: BackgroundTasks,
    ctx: AuthContext = Depends(get_auth_context),
    _= _EDITOR,
):
    erasure, ai_task = await start_audio_enhancement_task(task_id, payload, ctx)
    background_tasks.add_task(ai_task_executor.run, ai_task)
    versions = await list_erasure_task_versions(erasure.id, ctx)
    matched = next((item for item in versions if str(item.id) == str(erasure.id)), None)
    return ResponseSchema(data=matched or describe_erasure_task(erasure))


@router.get("/tasks/{task_id}", summary="查询单个任务状态", response_model=ResponseSchema[ErasureTaskOut])
async def erasure_detail(task_id: UUID, ctx: AuthContext = Depends(get_auth_context)):
    return ResponseSchema(data=describe_erasure_task(await get_erasure_task(task_id, ctx)))


@router.get("/tasks/{task_id}/versions", summary="查询同一源视频下的所有编辑版本", response_model=ResponseSchema[list[ErasureTaskOut]])
async def erasure_versions(task_id: UUID, ctx: AuthContext = Depends(get_auth_context)):
    return ResponseSchema(data=await list_erasure_task_versions(task_id, ctx))


@router.get("/tasks/{task_id}/download", summary="下载视频编辑成片")
async def erasure_download(task_id: UUID, ctx: AuthContext = Depends(get_auth_context)):
    row = await get_erasure_task(task_id, ctx)
    if not row.result_media_ref:
        raise HTTPException(404, localized_message("成片尚未就绪"))
    stem = Path(row.source_filename).stem or "video"
    raw_params = row.params if isinstance(row.params, dict) else {}
    if row.kind == "remove_watermark":
        suffix_label = "no-watermark"
    elif row.kind == "remove_subtitles":
        suffix_label = "no-subtitles"
    elif row.kind == "enhance_video":
        res_tag = str(raw_params.get("resolution") or "hd").lower()
        suffix_label = f"enhanced-{res_tag}"
    else:
        suffix_label = "audio-enhanced"
    ext = Path(row.result_media_ref).suffix.lower() or ".mp4"
    media_type = "video/quicktime" if ext == ".mov" else "video/mp4"
    filename = f"{stem}-{suffix_label}{ext}"
    if row.result_media_ref.startswith("/media/"):
        root = Path(settings.MEDIA_PATH).resolve()
        path = (root / row.result_media_ref.removeprefix("/media/")).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            raise HTTPException(404, localized_message("成片文件不存在或已被移除"))
        return FileResponse(path, media_type=media_type, filename=filename)
    from services.oss import resolve_verified_media_url
    target_url = await resolve_verified_media_url(row.result_media_ref, filename=filename) or row.result_media_ref
    return RedirectResponse(target_url, status_code=307, headers={"Cache-Control": "private, no-cache"})


@router.delete("/tasks/{task_id}", summary="删除任务记录", response_model=ResponseSchema)
async def erasure_delete(
    task_id: UUID,
    ctx: AuthContext = Depends(get_auth_context),
    _= _EDITOR,
):
    await delete_erasure_task(task_id, ctx)
    return ResponseSchema()


@router.get("/history/projects", summary="获取可用于去水印/去字幕的已制作项目", response_model=ResponseSchema)
async def erasure_history_projects(
    keyword: str = Query("", max_length=100),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=50),
    ctx: AuthContext = Depends(get_auth_context),
):
    return ResponseSchema(data=await list_history_projects(ctx, keyword=keyword, page=page, page_size=page_size))


@router.get("/history/projects/{novel_id}/episodes", summary="获取项目下可处理的剧集列表", response_model=ResponseSchema)
async def erasure_history_episodes(
    novel_id: int,
    ctx: AuthContext = Depends(get_auth_context),
):
    return ResponseSchema(data=await list_history_episodes(novel_id, ctx))


@router.post("/history/stage", summary="将已制作剧集准备为去水印/去字幕源视频", response_model=ResponseSchema[ErasureUploadOut])
async def erasure_history_stage(
    payload: ErasureHistoryStageIn,
    ctx: AuthContext = Depends(get_auth_context),
    _= _EDITOR,
):
    return ResponseSchema(data=await stage_history_episode(payload.chapter_id, ctx))


@router.post("/audio-prompt/optimize", summary="基于视频关键帧与官方 seed-audio-1-5-pe 技能智能生成或优化声音提示词")
async def erasure_optimize_audio_prompt(
    payload: AudioPromptOptimizeIn,
    ctx: AuthContext = Depends(get_auth_context),
    _= _EDITOR,
):
    from services.video_erasure.audio_prompt_agent import seed_audio_prompt_optimizer

    prepared = await seed_audio_prompt_optimizer.prepare(payload, ctx)
    return StreamingResponse(
        seed_audio_prompt_optimizer.stream(payload, ctx, prepared),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/audio-agent/capabilities", summary="获取音频增强右侧创作助手可用模型与技能", response_model=ResponseSchema)
async def erasure_audio_agent_capabilities(ctx: AuthContext = Depends(get_auth_context)):
    from services.video_erasure.audio_prompt_agent import seed_audio_prompt_optimizer

    return ResponseSchema(data=await seed_audio_prompt_optimizer.list_capabilities(ctx))


@router.get("/tasks/{task_id}/agent/messages", summary="获取当前任务右侧创作助手对话记录", response_model=ResponseSchema)
async def erasure_audio_agent_messages(
    task_id: UUID,
    ctx: AuthContext = Depends(get_auth_context),
):
    from services.video_erasure.audio_prompt_agent import seed_audio_prompt_optimizer

    return ResponseSchema(data=await seed_audio_prompt_optimizer.get_task_messages(task_id, ctx))


@router.post("/tasks/{task_id}/agent/changes/{change_id}/undo", summary="撤销创作助手对左侧提示词的某次修改", response_model=ResponseSchema)
async def erasure_audio_agent_undo(
    task_id: UUID,
    change_id: str,
    ctx: AuthContext = Depends(get_auth_context),
    _= _EDITOR,
):
    from services.video_erasure.audio_prompt_agent import seed_audio_prompt_optimizer

    return ResponseSchema(data=await seed_audio_prompt_optimizer.undo_task_change(task_id, change_id, ctx))


@router.post("/tasks/{task_id}/agent/runs", summary="运行右侧创作助手看片生成或对话修改左侧声音提示词")
async def erasure_audio_agent_run(
    task_id: UUID,
    payload: AudioAgentTurnIn,
    ctx: AuthContext = Depends(get_auth_context),
    _= _EDITOR,
):
    from services.video_erasure.audio_prompt_agent import seed_audio_prompt_optimizer

    prepared = await seed_audio_prompt_optimizer.prepare_task_turn(task_id, payload, ctx)
    return StreamingResponse(
        seed_audio_prompt_optimizer.stream_task_turn(payload, ctx, prepared),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )
