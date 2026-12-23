"""Fast bulk per-episode progress & finished-export summary for the inline project drawer."""

from __future__ import annotations

import asyncio
from collections import defaultdict
import math

from fastapi import HTTPException

from models.asset import Asset
from models.chapter import Chapter
from models.novel import Novel
from models.portfolio import PortfolioEpisode, PortfolioWork
from models.scene import Scene
from models.video import Video
from schemas.project_overview import (
    EpisodeExportSummary,
    EpisodeProgressState,
    EpisodeSegmentState,
    ProjectEpisodeSummary,
    ProjectEpisodesOverview,
)
from services.finished_episodes import completed_edit_rows
from utils.enums import TaskStatusEnum
from utils.messages import localized_message

_ACTIVE_VIDEO_STATUSES = {
    TaskStatusEnum.pending.value,
    TaskStatusEnum.running.value,
    TaskStatusEnum.queued.value,
}
_MAX_SEGMENTS = 24


def _mapping(value: object) -> dict:
    return value if isinstance(value, dict) else {}


def _positive_int(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        return None
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed > 0 else None


def _downsample_segments(states: list[EpisodeSegmentState]) -> list[EpisodeSegmentState]:
    if len(states) <= _MAX_SEGMENTS:
        return states
    # Preserve worst/active state in each bucket so failed/generating shots stay visible.
    priority: dict[EpisodeSegmentState, int] = {
        "failed": 4,
        "active": 3,
        "pending": 2,
        "ready": 1,
    }
    bucket_size = len(states) / _MAX_SEGMENTS
    compact: list[EpisodeSegmentState] = []
    for idx in range(_MAX_SEGMENTS):
        start = int(idx * bucket_size)
        end = max(start + 1, int((idx + 1) * bucket_size))
        chunk = states[start:end]
        compact.append(max(chunk, key=lambda item: priority[item]))
    return compact


async def load_project_episodes(novel_id: int) -> ProjectEpisodesOverview:
    novel = await Novel.get_or_none(id=novel_id).only("id")
    if novel is None:
        raise HTTPException(status_code=404, detail=localized_message("项目不存在"))

    chapters_task = (
        Chapter.filter(novel_id=novel_id)
        .order_by("number", "id")
        .values("id", "novel_id", "number", "name", "content", "screenplay")
    )
    asset_count_task = Asset.filter(novel_id=novel_id).count()
    archive_task = PortfolioWork.get_or_none(novel_id=novel_id)

    chapters, asset_count, archive = await asyncio.gather(
        chapters_task,
        asset_count_task,
        archive_task,
    )
    if not chapters:
        return ProjectEpisodesOverview(
            novel_id=novel_id,
            asset_count=asset_count,
            portfolio_status=archive.status if archive else None,
            portfolio_featured=bool(archive and archive.status == "public" and archive.featured),
            portfolio_featured_order=archive.featured_order if archive else 0,
            portfolio_revision=archive.revision if archive else 0,
            episodes=[],
        )

    chapter_ids = [row["id"] for row in chapters]
    chapter_projects = {row["id"]: novel_id for row in chapters}

    async def _empty_list() -> list:
        return []

    scenes, edit_rows, published_rows = await asyncio.gather(
        Scene.filter(chapter_id__in=chapter_ids)
        .order_by("sequence", "id")
        .values("id", "chapter_id", "sequence", "duration", "metadata"),
        completed_edit_rows(chapter_projects),
        PortfolioEpisode.filter(work_id=archive.id).values("chapter_id", "export_id")
        if archive is not None
        else _empty_list(),
    )

    scene_ids = [row["id"] for row in scenes]
    videos = (
        await Video.filter(scene_id__in=scene_ids)
        .order_by("-id")
        .values("id", "scene_id", "status", "url", "metadata")
        if scene_ids
        else []
    )

    scenes_by_chapter: dict[int, list[dict]] = defaultdict(list)
    for scene in scenes:
        scenes_by_chapter[scene["chapter_id"]].append(scene)

    videos_by_scene: dict[int, list[dict]] = defaultdict(list)
    for video in videos:
        videos_by_scene[video["scene_id"]].append(video)

    published_by_chapter = {
        row["chapter_id"]: row["export_id"]
        for row in published_rows
        if archive and archive.status == "public"
    }

    latest_export_by_chapter: dict[int, EpisodeExportSummary] = {}
    for row in edit_rows:
        cid = row["chapter_id"]
        if cid in latest_export_by_chapter or row["novel_id"] != novel_id:
            continue
        probe = _mapping(row.get("output_probe"))
        raw_dur = probe.get("duration")
        try:
            dur = float(raw_dur)
            dur_val = round(dur, 2) if math.isfinite(dur) and dur > 0 else None
        except (TypeError, ValueError):
            dur_val = None
        latest_export_by_chapter[cid] = EpisodeExportSummary(
            id=row["id"],
            revision=row.get("revision"),
            completed_at=row["completed_at"] or row["updated_at"],
            duration=dur_val,
            width=_positive_int(probe.get("width")),
            height=_positive_int(probe.get("height")),
            fps=float(probe["fps"]) if isinstance(probe.get("fps"), (int, float)) else None,
            published=published_by_chapter.get(cid) == row["id"],
        )

    episodes: list[ProjectEpisodeSummary] = []
    failed_shot_total = 0
    active_shot_total = 0

    for chapter in chapters:
        cid = chapter["id"]
        chapter_scenes = scenes_by_chapter[cid]
        has_content = bool((chapter.get("content") or "").strip())
        has_script = bool((chapter.get("screenplay") or "").strip())
        export_summary = latest_export_by_chapter.get(cid)

        shot_states: list[EpisodeSegmentState] = []
        ready_count = 0
        active_count = 0
        failed_count = 0
        shot_duration_sum = 0.0

        for scene in chapter_scenes:
            meta = _mapping(scene.get("metadata"))
            active_vid_id = _positive_int(
                meta.get("current_video_id") or _mapping(meta.get("workbench")).get("activeVideoId")
            )
            scene_videos = videos_by_scene[scene["id"]]
            ready_video = next(
                (
                    v
                    for v in scene_videos
                    if v["status"] == TaskStatusEnum.completed.value
                    and v["url"]
                    and (active_vid_id is None or v["id"] == active_vid_id)
                ),
                None,
            )
            if ready_video is None and active_vid_id is not None:
                ready_video = next(
                    (
                        v
                        for v in scene_videos
                        if v["status"] == TaskStatusEnum.completed.value and v["url"]
                    ),
                    None,
                )
            has_active_job = any(v["status"] in _ACTIVE_VIDEO_STATUSES for v in scene_videos)
            latest_video = scene_videos[0] if scene_videos else None

            if has_active_job:
                shot_states.append("active")
                active_count += 1
            elif ready_video is not None:
                shot_states.append("ready")
                ready_count += 1
            elif latest_video is not None and latest_video["status"] == TaskStatusEnum.failed.value:
                shot_states.append("failed")
                failed_count += 1
            else:
                shot_states.append("pending")

            try:
                dur = float(scene.get("duration") or 0)
                if math.isfinite(dur) and dur > 0:
                    shot_duration_sum += dur
            except (TypeError, ValueError):
                pass

        failed_shot_total += failed_count
        active_shot_total += active_count
        shot_count = len(chapter_scenes)

        state: EpisodeProgressState
        if export_summary is not None:
            state = "finished"
        elif active_count > 0:
            state = "generating"
        elif failed_count > 0:
            state = "failed"
        elif shot_count > 0 and ready_count == shot_count:
            state = "ready_to_compose"
        elif shot_count > 0 or has_script:
            state = "in_progress"
        else:
            state = "not_started"

        duration_seconds = (
            export_summary.duration
            if (export_summary and export_summary.duration)
            else round(shot_duration_sum, 1)
        )

        episodes.append(
            ProjectEpisodeSummary(
                chapter_id=cid,
                number=chapter["number"],
                title=(chapter.get("name") or "").strip() or localized_message("第 {p0} 集", p0=chapter["number"]),
                has_content=has_content,
                has_script=has_script,
                shot_count=shot_count,
                ready_shot_count=ready_count,
                active_shot_count=active_count,
                failed_shot_count=failed_count,
                duration_seconds=duration_seconds,
                segments=_downsample_segments(shot_states),
                state=state,
                latest_export=export_summary,
            )
        )

    return ProjectEpisodesOverview(
        novel_id=novel_id,
        asset_count=asset_count,
        completed_episode_count=len(latest_export_by_chapter),
        total_chapter_count=len(chapters),
        failed_shot_total=failed_shot_total,
        active_shot_total=active_shot_total,
        portfolio_status=archive.status if archive else None,
        portfolio_featured=bool(archive and archive.status == "public" and archive.featured),
        portfolio_featured_order=archive.featured_order if archive else 0,
        portfolio_revision=archive.revision if archive else 0,
        episodes=episodes,
    )
