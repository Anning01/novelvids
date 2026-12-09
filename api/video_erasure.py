from __future__ import annotations

from pathlib import Path
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, RedirectResponse

from auth.deps import AuthContext, get_auth_context, require_roles
from config import settings
from schemas.video_erasure import (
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
    list_erasure_tasks,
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


@router.post("/tasks", summary="提交去水印/去字幕任务", response_model=ResponseSchema[ErasureTaskOut])
async def erasure_create(
    payload: ErasureTaskCreateIn,
    background_tasks: BackgroundTasks,
    ctx: AuthContext = Depends(get_auth_context),
    _= _EDITOR,
):
    erasure, ai_task = await create_erasure_task(payload, ctx)
    background_tasks.add_task(ai_task_executor.run, ai_task)
    return ResponseSchema(data=describe_erasure_task(erasure))


@router.get("/tasks/{task_id}", summary="查询单个任务状态", response_model=ResponseSchema[ErasureTaskOut])
async def erasure_detail(task_id: UUID, ctx: AuthContext = Depends(get_auth_context)):
    return ResponseSchema(data=describe_erasure_task(await get_erasure_task(task_id, ctx)))


@router.get("/tasks/{task_id}/download", summary="下载去水印/去字幕成片")
async def erasure_download(task_id: UUID, ctx: AuthContext = Depends(get_auth_context)):
    row = await get_erasure_task(task_id, ctx)
    if not row.result_media_ref:
        raise HTTPException(404, localized_message("成片尚未就绪"))
    stem = Path(row.source_filename).stem or "video"
    suffix_label = "no-watermark" if row.kind == "remove_watermark" else "no-subtitles"
    filename = f"{stem}-{suffix_label}.mp4"
    if row.result_media_ref.startswith("/media/") and not oss.enabled:
        root = Path(settings.MEDIA_PATH).resolve()
        path = (root / row.result_media_ref.removeprefix("/media/")).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            raise HTTPException(404, localized_message("成片文件不存在或已被移除"))
        return FileResponse(path, media_type="video/mp4", filename=filename)
    return RedirectResponse(resolve_media_url(row.result_media_ref) or row.result_media_ref, status_code=307)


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
