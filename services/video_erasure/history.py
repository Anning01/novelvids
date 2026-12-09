"""Browse completed projects/episodes and stage existing videos for AI video erasure."""
from __future__ import annotations

import asyncio
from contextlib import AsyncExitStack
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from fastapi import HTTPException

from auth.deps import AuthContext, auth_disabled, ensure_novel_access
from config import settings
from models.chapter import Chapter
from models.chapter_export import ChapterExport
from models.novel import Novel
from models.scene import Scene
from schemas.video_erasure import ErasureUploadOut
from services.oss import oss, resolve_media_url
from services.remake.history import RemakeHistoryCatalog
from services.remake.history_snapshot import RemakeHistorySnapshotService
from services.video.merge import video_merger
from services.video_enhancement.media import export_media
from services.video_erasure.service import MAX_ERASURE_BYTES, probe_video_file, store_media_file
from utils.enums import TaskStatusEnum
from utils.messages import localized_message


async def _completed_export(chapter_id: int) -> ChapterExport | None:
    return await (
        ChapterExport.filter(
            chapter_id=chapter_id,
            task__status=TaskStatusEnum.completed.value,
            media_ref__isnull=False,
            collection_complete=True,
        )
        .exclude(media_ref="")
        .order_by("-task__finished_at", "-id")
        .first()
    )


async def _inspect_chapter(chapter: Chapter) -> dict:
    export = await _completed_export(chapter.id)
    scenes = await Scene.filter(chapter_id=chapter.id).order_by("sequence", "id")
    if export is not None and export.media_ref:
        probe = export.output_probe or {}
        duration = float(probe.get("duration") or sum(max(0.0, float(scene.duration or 0)) for scene in scenes) or 0.0)
        size_bytes = int(probe.get("size_bytes") or probe.get("size") or 0)
        if size_bytes <= 0 and export.media_ref.startswith("/media/"):
            path = export_media.local_path(export.media_ref)
            if path.is_file():
                size_bytes = path.stat().st_size
        reason = localized_message("视频文件不能超过 3 GB") if size_bytes > MAX_ERASURE_BYTES else None
        return {
            "chapter_id": chapter.id,
            "episode_number": chapter.number,
            "name": chapter.name,
            "duration_seconds": round(duration, 3),
            "size_bytes": size_bytes,
            "scene_count": len(scenes),
            "has_export": True,
            "available": reason is None,
            "unavailable_reason": reason,
        }

    if not scenes:
        return {
            "chapter_id": chapter.id,
            "episode_number": chapter.number,
            "name": chapter.name,
            "duration_seconds": 0.0,
            "size_bytes": 0,
            "scene_count": 0,
            "has_export": False,
            "available": False,
            "unavailable_reason": localized_message("章节暂无分镜"),
        }

    missing: list[int] = []
    total_duration = 0.0
    total_size = 0
    for scene in scenes:
        video = await RemakeHistoryCatalog._current_completed_video(scene)
        if video is None:
            missing.append(scene.sequence)
            continue
        total_duration += max(0.0, float(scene.duration or 0))
        total_size += RemakeHistoryCatalog._video_size(video)

    reason = None
    if missing:
        labels = "、".join(f"镜头 {sequence}" for sequence in missing)
        reason = f"{labels} 尚无已完成视频"
    elif total_size > MAX_ERASURE_BYTES:
        reason = localized_message("视频文件不能超过 3 GB")
    return {
        "chapter_id": chapter.id,
        "episode_number": chapter.number,
        "name": chapter.name,
        "duration_seconds": round(total_duration, 3),
        "size_bytes": total_size,
        "scene_count": len(scenes),
        "has_export": False,
        "available": reason is None,
        "unavailable_reason": reason,
    }


async def list_history_episodes(novel_id: int, ctx: AuthContext) -> list[dict]:
    await ensure_novel_access(novel_id, ctx)
    chapters = await Chapter.filter(novel_id=novel_id).order_by("number", "id")
    return [await _inspect_chapter(chapter) for chapter in chapters]


async def list_history_projects(
    ctx: AuthContext,
    *,
    keyword: str = "",
    page: int = 1,
    page_size: int = 20,
) -> dict:
    page = max(1, page)
    page_size = max(1, min(100, page_size))
    query = Novel.all().order_by("-updated_at", "-id")
    if not (auth_disabled() or ctx.user is None or (ctx.is_super_admin and ctx.team_id is None)):
        if ctx.team_id is None:
            query = query.filter(id__in=[])
        else:
            query = query.filter(team_id=ctx.team_id)
    if keyword.strip():
        query = query.filter(name__icontains=keyword.strip())

    projects: list[dict] = []
    for novel in await query:
        chapters = await Chapter.filter(novel_id=novel.id).order_by("number", "id")
        available_count = 0
        for chapter in chapters:
            if (await _inspect_chapter(chapter))["available"]:
                available_count += 1
        if available_count:
            projects.append({
                "id": novel.id,
                "name": novel.name,
                "cover": novel.cover,
                "available_episode_count": available_count,
            })

    total = len(projects)
    start = (page - 1) * page_size
    return {
        "items": projects[start:start + page_size],
        "pagination": {
            "total": total,
            "page": page,
            "page_size": page_size,
            "pages": math.ceil(total / page_size) if total else 0,
        },
    }


async def stage_history_episode(chapter_id: int, ctx: AuthContext) -> ErasureUploadOut:
    chapter = await Chapter.get_or_none(id=chapter_id).select_related("novel")
    if chapter is None:
        raise HTTPException(404, localized_message("章节不存在"))
    await ensure_novel_access(chapter.novel_id, ctx)

    export = await _completed_export(chapter.id)
    filename = f"{chapter.novel.name}-第{chapter.number}集.mp4"
    key = f"{'uploads/' if oss.enabled else ''}video-erasure/sources/{ctx.team_id or 0}/{uuid4().hex}.mp4"

    if export is not None and export.media_ref:
        async with AsyncExitStack() as stack:
            if export.media_ref.startswith("/media/"):
                source_path = export_media.local_path(export.media_ref)
                if not source_path.is_file():
                    raise HTTPException(404, localized_message("成片文件不存在或已移除"))
            else:
                source_path = await stack.enter_async_context(export_media.materialize(export.media_ref))
            size_bytes = source_path.stat().st_size
            if size_bytes > MAX_ERASURE_BYTES:
                raise HTTPException(413, localized_message("视频文件不能超过 3 GB"))
            duration, width, height = await probe_video_file(source_path)
            ref = await store_media_file(source_path, key, "video/mp4")
        return ErasureUploadOut(
            source_media_ref=ref,
            source_url=resolve_media_url(ref) or ref,
            source_filename=filename,
            size_bytes=size_bytes,
            duration_seconds=duration,
            width=width,
            height=height,
        )

    scenes = await Scene.filter(chapter_id=chapter.id).order_by("sequence", "id")
    if not scenes:
        raise HTTPException(422, localized_message("章节暂无分镜"))
    selected_urls: list[str] = []
    missing: list[int] = []
    for scene in scenes:
        video = await RemakeHistoryCatalog._current_completed_video(scene)
        if video is None or not str(video.url or "").strip():
            missing.append(scene.sequence)
        else:
            selected_urls.append(str(video.url))
    if missing:
        labels = "、".join(f"镜头 {sequence}" for sequence in missing)
        raise HTTPException(422, f"{labels} 尚无已完成视频")

    work_root = Path(settings.MEDIA_PATH).resolve() / "video-erasure" / ".stage-work"
    work_root.mkdir(parents=True, exist_ok=True)
    snapshot_helper = RemakeHistorySnapshotService(media_root=settings.MEDIA_PATH)
    with TemporaryDirectory(prefix="erasure-history-", dir=work_root) as tmp_dir:
        tmp = Path(tmp_dir)
        local_paths: list[str] = []
        for idx, raw_url in enumerate(selected_urls):
            materialized = await snapshot_helper._materialize(
                raw_url,
                tmp / f"{idx:04d}.mp4",
            )
            local_paths.append(str(materialized))
        merged = tmp / "merged.mp4"
        await asyncio.to_thread(video_merger.merge_paths, local_paths, str(merged))
        size_bytes = merged.stat().st_size
        if size_bytes > MAX_ERASURE_BYTES:
            raise HTTPException(413, localized_message("视频文件不能超过 3 GB"))
        duration, width, height = await probe_video_file(merged)
        ref = await store_media_file(merged, key, "video/mp4")
    return ErasureUploadOut(
        source_media_ref=ref,
        source_url=resolve_media_url(ref) or ref,
        source_filename=filename,
        size_bytes=size_bytes,
        duration_seconds=duration,
        width=width,
        height=height,
    )
