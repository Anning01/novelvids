from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, RedirectResponse

from auth.deps import AuthContext, get_auth_context, require_roles
from config import settings
from schemas.drama_dubbing import (
    DubbingBatchCreateIn,
    DubbingCapabilitiesOut,
    DubbingTaskOut,
    SubtitleUploadOut,
)
from schemas.video_erasure import ErasureHistoryStageIn, ErasureUploadOut
from services.ai_task_executor import ai_task_executor
from services.oss import oss, resolve_verified_media_url
from services.seed_audio.dubbing import (
    create_dubbing_batch,
    delete_dubbing_task,
    describe_dubbing_task,
    get_dubbing_capabilities,
    get_dubbing_task,
    list_dubbing_tasks,
    upload_custom_subtitle,
    upload_dubbing_video,
)
from services.video_erasure.history import (
    list_history_episodes,
    list_history_projects,
    stage_history_episode,
)
from utils.messages import localized_message
from utils.response_format import ResponseSchema

router = APIRouter()
_EDITOR = Depends(require_roles("admin", "creator"))


async def _run_dubbing_queue(ai_tasks: list) -> None:
    """Dispatch batch episodes with bounded concurrency (respecting Ark 5-concurrent ceiling)."""
    sem = asyncio.Semaphore(2)

    async def _worker(task):
        async with sem:
            await ai_task_executor.run(task)

    await asyncio.gather(*(_worker(t) for t in ai_tasks), return_exceptions=True)


@router.get("/capabilities", summary="获取短剧出海翻译能力、语种与定价", response_model=ResponseSchema[DubbingCapabilitiesOut])
async def dubbing_capabilities(ctx: AuthContext = Depends(get_auth_context)):
    return ResponseSchema(data=await get_dubbing_capabilities(ctx))


@router.post("/upload", summary="上传待翻译短剧视频", response_model=ResponseSchema[ErasureUploadOut])
async def dubbing_upload_video(
    file: UploadFile = File(...),
    ctx: AuthContext = Depends(get_auth_context),
    _=_EDITOR,
):
    return ResponseSchema(data=await upload_dubbing_video(file, ctx))


@router.post("/upload-subtitle", summary="上传外部 UTF-8 SRT 译文字幕", response_model=ResponseSchema[SubtitleUploadOut])
async def dubbing_upload_subtitle(
    file: UploadFile = File(...),
    ctx: AuthContext = Depends(get_auth_context),
    _=_EDITOR,
):
    return ResponseSchema(data=await upload_custom_subtitle(file, ctx))


@router.get("/history/projects", summary="获取可用于短剧出海的已制作项目", response_model=ResponseSchema)
async def dubbing_history_projects(
    keyword: str = Query("", max_length=100),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=50),
    ctx: AuthContext = Depends(get_auth_context),
):
    return ResponseSchema(data=await list_history_projects(ctx, keyword=keyword, page=page, page_size=page_size))


@router.get("/history/projects/{novel_id}/episodes", summary="获取项目的各剧集出海就绪状态", response_model=ResponseSchema)
async def dubbing_history_episodes(
    novel_id: int,
    ctx: AuthContext = Depends(get_auth_context),
):
    return ResponseSchema(data=await list_history_episodes(novel_id, ctx))


@router.post("/history/stage", summary="从已有剧集准备待出海成片", response_model=ResponseSchema[ErasureUploadOut])
async def dubbing_history_stage(
    payload: ErasureHistoryStageIn,
    ctx: AuthContext = Depends(get_auth_context),
    _=_EDITOR,
):
    return ResponseSchema(data=await stage_history_episode(payload.chapter_id, ctx))


@router.get("/tasks", summary="获取短剧出海翻译任务列表", response_model=ResponseSchema)
async def dubbing_task_list(
    target_language: str | None = Query(None, max_length=24),
    novel_id: int | None = Query(None, ge=1),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    ctx: AuthContext = Depends(get_auth_context),
):
    return ResponseSchema(
        data=await list_dubbing_tasks(
            ctx,
            target_language=target_language,
            novel_id=novel_id,
            page=page,
            page_size=page_size,
        )
    )


@router.post("/tasks/batch", summary="提交单集或多集多语种短剧出海翻译任务", response_model=ResponseSchema[list[DubbingTaskOut]])
async def dubbing_create_batch(
    payload: DubbingBatchCreateIn,
    background_tasks: BackgroundTasks,
    ctx: AuthContext = Depends(get_auth_context),
    _=_EDITOR,
):
    pairs = await create_dubbing_batch(payload, ctx)
    background_tasks.add_task(_run_dubbing_queue, [ai_task for _, ai_task in pairs])
    return ResponseSchema(data=[describe_dubbing_task(row) for row, _ in pairs])


@router.get("/tasks/{task_id}", summary="查询单个短剧出海任务详情", response_model=ResponseSchema[DubbingTaskOut])
async def dubbing_task_detail(task_id: UUID, ctx: AuthContext = Depends(get_auth_context)):
    return ResponseSchema(data=describe_dubbing_task(await get_dubbing_task(task_id, ctx)))


@router.get("/tasks/{task_id}/download", summary="下载译制成片、配音音轨或双语 SRT 字幕")
async def dubbing_task_download(
    task_id: UUID,
    artifact: Literal["video", "audio", "subtitle", "source_subtitle"] = Query("video"),
    ctx: AuthContext = Depends(get_auth_context),
):
    row = await get_dubbing_task(task_id, ctx)
    stem = Path(row.source_filename).stem or "episode"
    lang = row.target_language

    if artifact == "video":
        ref = row.result_video_ref
        ext = Path(ref).suffix.lower() if ref and Path(ref).suffix else ".mp4"
        filename = f"{stem}-{lang}{ext}"
        mime = "video/quicktime" if ext == ".mov" else "video/mp4"
    elif artifact == "audio":
        ref = row.result_audio_ref
        ext = ".mp3" if row.output_format == "mp3" else (".ogg" if row.output_format == "ogg_opus" else ".wav")
        filename = f"{stem}-{lang}-dubbing{ext}"
        mime = "audio/mpeg" if ext == ".mp3" else ("audio/ogg" if ext == ".ogg" else "audio/wav")
    elif artifact == "subtitle":
        ref = row.result_subtitle_ref
        filename = f"{stem}-{lang}.srt"
        mime = "application/x-subrip"
    else:
        ref = row.result_source_subtitle_ref
        filename = f"{stem}-source.srt"
        mime = "application/x-subrip"

    if not ref:
        raise HTTPException(404, localized_message("所请求的下载文件尚未生成"))
    if ref.startswith("/media/"):
        root = Path(settings.MEDIA_PATH).resolve()
        path = (root / ref.removeprefix("/media/")).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            raise HTTPException(404, localized_message("媒体文件不存在或已被移除"))
        return FileResponse(path, media_type=mime, filename=filename)
    target_url = await resolve_verified_media_url(ref, filename=filename) or ref
    return RedirectResponse(target_url, status_code=307, headers={"Cache-Control": "private, no-cache"})


@router.delete("/tasks/{task_id}", summary="删除短剧出海任务记录", response_model=ResponseSchema)
async def dubbing_task_delete(
    task_id: UUID,
    ctx: AuthContext = Depends(get_auth_context),
    _=_EDITOR,
):
    await delete_dubbing_task(task_id, ctx)
    return ResponseSchema()
