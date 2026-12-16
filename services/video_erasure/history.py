"""Browse completed projects/episodes and stage existing videos for AI video erasure."""
from __future__ import annotations

import asyncio
from collections import defaultdict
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
from models.video import Video
from prompts.seed_audio import build_episode_seed_audio_enhancement_script
from schemas.video_erasure import ErasureUploadOut
from services.language import configured_language
from services.oss import oss, resolve_media_url
from services.remake.history import RemakeHistoryCatalog
from services.remake.history_snapshot import RemakeHistorySnapshotService
from services.video.merge import video_merger
from services.video_enhancement.media import export_media
from services.video_erasure.service import (
    MAX_VIDEO_EDIT_UPLOAD_BYTES,
    prefer_local_media_storage,
    probe_video_file,
    probe_video_fps_safe,
    resolve_erasure_poster_pair,
    store_media_file,
    try_extract_erasure_poster,
)
from utils.enums import AiTaskTypeEnum, TaskStatusEnum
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
        reason = localized_message("视频文件不能超过 5 GB") if size_bytes > MAX_VIDEO_EDIT_UPLOAD_BYTES else None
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
    elif total_size > MAX_VIDEO_EDIT_UPLOAD_BYTES:
        reason = localized_message("视频文件不能超过 5 GB")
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

    novels = await query.values("id", "name", "cover")
    if not novels:
        return {
            "items": [],
            "pagination": {"total": 0, "page": page, "page_size": page_size, "pages": 0},
        }
    novel_ids = [n["id"] for n in novels]
    chapters = await Chapter.filter(novel_id__in=novel_ids).order_by("number", "id").values("id", "novel_id")
    chapter_ids = [c["id"] for c in chapters]
    if not chapter_ids:
        return {
            "items": [],
            "pagination": {"total": 0, "page": page, "page_size": page_size, "pages": 0},
        }

    exports, scenes = await asyncio.gather(
        ChapterExport.filter(
            chapter_id__in=chapter_ids,
            task__status=TaskStatusEnum.completed.value,
            media_ref__isnull=False,
            collection_complete=True,
        )
        .exclude(media_ref="")
        .order_by("-task__finished_at", "-id")
        .values("chapter_id", "media_ref", "output_probe"),
        Scene.filter(chapter_id__in=chapter_ids).values("id", "chapter_id", "metadata"),
    )
    export_by_chapter: dict[int, dict] = {}
    for exp in exports:
        export_by_chapter.setdefault(exp["chapter_id"], exp)

    scenes_by_chapter: dict[int, list[dict]] = defaultdict(list)
    for sc in scenes:
        scenes_by_chapter[sc["chapter_id"]].append(sc)

    unexported_scene_ids = [
        sc["id"]
        for cid, sc_list in scenes_by_chapter.items()
        if cid not in export_by_chapter
        for sc in sc_list
    ]
    videos = (
        await Video.filter(scene_id__in=unexported_scene_ids, status=TaskStatusEnum.completed.value)
        .exclude(url="")
        .order_by("-id")
        .values("id", "scene_id", "url", "metadata")
        if unexported_scene_ids
        else []
    )
    videos_by_scene: dict[int, list[dict]] = defaultdict(list)
    for v in videos:
        if v.get("url"):
            videos_by_scene[v["scene_id"]].append(v)

    chapters_by_novel: dict[int, list[int]] = defaultdict(list)
    for ch in chapters:
        chapters_by_novel[ch["novel_id"]].append(ch["id"])

    def _chapter_available_fast(cid: int) -> bool:
        if exp := export_by_chapter.get(cid):
            probe = exp.get("output_probe") or {}
            sz = int(probe.get("size_bytes") or probe.get("size") or 0)
            return sz <= MAX_VIDEO_EDIT_UPLOAD_BYTES
        sc_list = scenes_by_chapter.get(cid)
        if not sc_list:
            return False
        total_sz = 0
        for sc in sc_list:
            meta = sc.get("metadata") if isinstance(sc.get("metadata"), dict) else {}
            wb = meta.get("workbench") if isinstance(meta.get("workbench"), dict) else {}
            raw_active = meta.get("current_video_id") or wb.get("activeVideoId")
            active_id = int(raw_active) if isinstance(raw_active, (int, str)) and str(raw_active).isdigit() else None
            candidates = videos_by_scene.get(sc["id"]) or []
            chosen = next((v for v in candidates if active_id is None or v["id"] == active_id), None)
            if chosen is None:
                return False
            vmeta = chosen.get("metadata") if isinstance(chosen.get("metadata"), dict) else {}
            total_sz += int(vmeta.get("size_bytes") or vmeta.get("file_size") or 0)
        return total_sz <= MAX_VIDEO_EDIT_UPLOAD_BYTES

    projects: list[dict] = []
    for novel in novels:
        cids = chapters_by_novel.get(novel["id"]) or []
        available_count = sum(1 for cid in cids if _chapter_available_fast(cid))
        if available_count:
            projects.append({
                "id": novel["id"],
                "name": novel["name"],
                "cover": novel["cover"],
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


async def _build_chapter_audio_prompt(chapter_id: int, duration_seconds: float) -> str:
    lang = await configured_language()
    scenes = await Scene.filter(chapter_id=chapter_id).order_by("sequence", "id")
    scene_prompts = [
        (sc.sequence, float(sc.duration or 0), str(sc.prompt or sc.description or ""))
        for sc in scenes
    ]
    return build_episode_seed_audio_enhancement_script(
        scene_prompts,
        total_duration_seconds=duration_seconds,
        language=lang,
    )


async def stage_history_episode(chapter_id: int, ctx: AuthContext) -> ErasureUploadOut:
    chapter = await Chapter.get_or_none(id=chapter_id).select_related("novel")
    if chapter is None:
        raise HTTPException(404, localized_message("章节不存在"))
    await ensure_novel_access(chapter.novel_id, ctx)

    export = await _completed_export(chapter.id)
    filename = f"{chapter.novel.name}-第{chapter.number}集.mp4"
    keep_local = await prefer_local_media_storage(
        ctx.team_id,
        task_types=(
            AiTaskTypeEnum.drama_dubbing.value,
            AiTaskTypeEnum.watermark_removal.value,
            AiTaskTypeEnum.subtitle_removal.value,
            AiTaskTypeEnum.video_enhancement.value,
            AiTaskTypeEnum.audio_enhancement.value,
        ),
    )
    key = f"video-erasure/sources/{ctx.team_id or 0}/{uuid4().hex}.mp4"

    if export is not None and export.media_ref:
        async with AsyncExitStack() as stack:
            if export.media_ref.startswith("/media/"):
                source_path = export_media.local_path(export.media_ref)
                if not source_path.is_file():
                    raise HTTPException(404, localized_message("成片文件不存在或已移除"))
            else:
                source_path = await stack.enter_async_context(export_media.materialize(export.media_ref))
            size_bytes = source_path.stat().st_size
            if size_bytes > MAX_VIDEO_EDIT_UPLOAD_BYTES:
                raise HTTPException(413, localized_message("视频文件不能超过 5 GB"))
            duration, width, height = await probe_video_file(source_path)
            fps = await probe_video_fps_safe(source_path)
            ref = await store_media_file(source_path, key, "video/mp4", keep_local=keep_local)
            await try_extract_erasure_poster(source_path, ref, f"hist-{chapter.id}")
        poster_url, poster_thumbnail_url = resolve_erasure_poster_pair(ref)
        audio_prompt = await _build_chapter_audio_prompt(chapter.id, duration)
        return ErasureUploadOut(
            source_media_ref=ref,
            source_url=resolve_media_url(ref) or ref,
            source_filename=filename,
            size_bytes=size_bytes,
            duration_seconds=duration,
            width=width,
            height=height,
            fps=fps,
            poster_url=poster_url,
            poster_thumbnail_url=poster_thumbnail_url,
            default_audio_prompt=audio_prompt,
            chapter_id=chapter.id,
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
        if size_bytes > MAX_VIDEO_EDIT_UPLOAD_BYTES:
            raise HTTPException(413, localized_message("视频文件不能超过 5 GB"))
        duration, width, height = await probe_video_file(merged)
        fps = await probe_video_fps_safe(merged)
        ref = await store_media_file(merged, key, "video/mp4", keep_local=keep_local)
        await try_extract_erasure_poster(merged, ref, f"hist-merge-{chapter.id}")
    poster_url, poster_thumbnail_url = resolve_erasure_poster_pair(ref)
    audio_prompt = await _build_chapter_audio_prompt(chapter.id, duration)
    return ErasureUploadOut(
        source_media_ref=ref,
        source_url=resolve_media_url(ref) or ref,
        source_filename=filename,
        size_bytes=size_bytes,
        duration_seconds=duration,
        width=width,
        height=height,
        fps=fps,
        poster_url=poster_url,
        poster_thumbnail_url=poster_thumbnail_url,
        default_audio_prompt=audio_prompt,
        chapter_id=chapter.id,
    )
