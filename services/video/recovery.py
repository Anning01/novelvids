"""Bounded recovery of an accepted video; never creates another provider order."""

import asyncio
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from models.video import Video
from utils.messages import localized_message
from utils.enums import TaskStatusEnum

RECOVERY_WINDOW = timedelta(days=7)
ACTIVE_STATUSES = (1, 2, 6)
EXPIRED_MESSAGE = "已超过自动恢复期限，已停止同步。原任务记录已保留，费用单独核对。"


def deadline(video: Video) -> datetime:
    return video.created_at + RECOVERY_WINDOW


def recoverable(video: Video) -> bool:
    metadata = video.metadata or {}
    return bool(
        video.status == TaskStatusEnum.failed.value
        and not metadata.get("recovery_expired")
        and not metadata.get("provider_terminal")
        and (metadata.get("submission_uncertain") or metadata.get("download_retry_pending"))
        and (video.external_task_id or metadata.get("platform_request_key"))
    )


def missing_request_deadline(metadata: dict) -> datetime | None:
    from services.billing.platform import ORPHAN_404_GRACE

    if since := metadata.get("request_missing_since"):
        return datetime.fromisoformat(since) + ORPHAN_404_GRACE
    return None


async def missing_request_expired(video: Video) -> bool:
    """Only time out unacknowledged submissions after repeated explicit misses."""

    metadata = video.metadata or {}
    key = metadata.get("platform_request_key")
    if (not key or video.external_task_id != f"req-{key}" or metadata.get("cloud_generation_status")
            or metadata.get("cloud_result") or metadata.get("download_retry_pending")
            or metadata.get("platform_request_id")):
        return False
    now = datetime.now(timezone.utc)
    if cutoff := missing_request_deadline(metadata):
        return now >= cutoff
    await Video.filter(id=video.id, status=video.status, metadata=metadata).update(
        metadata={**metadata, "request_missing_since": now.isoformat()})
    return False


def retry_delay(video: Video, now: datetime, errors: int = 0) -> int:
    if (video.metadata or {}).get("download_retry_pending") and errors <= 2:
        return 10 * (2 ** max(0, errors))
    age = (now - video.created_at).total_seconds()
    interval = 30 if age < 600 else 60 if age < 3600 else 300 if age < 86400 else 3600
    return max(interval, min(3600, 30 * 2 ** min(errors, 7)))


async def expire(video: Video) -> Video:
    metadata = {**(video.metadata or {}), "recovery_expired": True,
                "sync_state": "expired", "error": localized_message(EXPIRED_MESSAGE),
                "recovery_deadline_at": deadline(video).isoformat()}
    await Video.filter(id=video.id, status=video.status, metadata=video.metadata).update(
        status=TaskStatusEnum.failed.value, metadata=metadata, updated_at=datetime.now(timezone.utc))
    await video.refresh_from_db()
    return video


async def query_with_recovery(video: Video, query_status: Callable[[int], Awaitable[Video]]) -> Video:
    if video.status not in ACTIVE_STATUSES and not recoverable(video):
        if datetime.now(timezone.utc) < deadline(video):
            await resume_waiting_parent(video)
        return await query_status(video.id)
    now = datetime.now(timezone.utc)
    if now >= deadline(video):
        return await expire(video)
    await resume_waiting_parent(video)
    metadata = video.metadata or {}
    # The database lease also serializes background and browser queries
    # across workers; a dead worker's lease is bounded by its GET timeout.
    for key in ("recovery_lease_until", "recovery_next_check_at"):
        if value := metadata.get(key):
            if datetime.fromisoformat(value) > now:
                return video
    token = str(uuid4())
    claimed = {**metadata, "recovery_lease_token": token,
               "recovery_lease_until": (now + timedelta(seconds=1260)).isoformat(),
               "recovery_deadline_at": deadline(video).isoformat()}
    if not await Video.filter(id=video.id, status=video.status, metadata=metadata).update(
        metadata=claimed, updated_at=now):
        return await Video.get(id=video.id)
    error_type = None
    try:
        async with asyncio.timeout(min(1200, (deadline(video) - now).total_seconds())):
            return await query_status(video.id)
    except BaseException as error:
        error_type = type(error).__name__
        raise
    finally:
        current = await Video.get_or_none(id=video.id)
        if current and current.metadata.get("recovery_lease_token") == token:
            saved = dict(current.metadata)
            saved.pop("recovery_lease_until", None)
            saved.pop("recovery_lease_token", None)
            errors = int(saved.get("reconcile_error_count", 0)) + 1 if error_type else 0
            saved.update(last_reconciled_at=datetime.now(timezone.utc).isoformat(),
                         reconcile_error_count=errors)
            if error_type:
                saved.update(last_reconcile_error_type=error_type)
            else:
                saved.pop("last_reconcile_error_type", None)
            if current.status in ACTIVE_STATUSES:
                finished = datetime.now(timezone.utc)
                next_check = finished + timedelta(seconds=retry_delay(current, now, errors))
                cutoff = missing_request_deadline(saved)
                if cutoff and cutoff > finished:
                    next_check = min(next_check, cutoff)
                saved["recovery_next_check_at"] = min(deadline(current), next_check).isoformat()
            else:
                saved.pop("recovery_next_check_at", None)
            await Video.filter(id=current.id, metadata=current.metadata).update(
                metadata=saved, updated_at=datetime.now(timezone.utc))


async def resume_waiting_parent(video: Video) -> None:
    """Restore only the original media wait, never replay a generation handler."""
    metadata = video.metadata or {}
    if not metadata.get("agent_run_id") or not (metadata.get("submission_uncertain") or metadata.get("recovery_from_uncertain")):
        return
    if video.status not in (*ACTIVE_STATUSES, TaskStatusEnum.completed.value):
        return
    from models.ai_task import AiTask
    task = await AiTask.get_or_none(id=metadata["agent_run_id"], task_type=4, status=4, stage="needs_review")
    if not task:
        return
    params = task.request_params
    if (params.get("workflow_version") != "agent-skills-v1" or params.get("operation") != "video"
            or params.get("video_id") != video.id):
        return
    if parent_id := params.get("origin_run_id") or params.get("parent_task_id"):
        parent = await AiTask.get_or_none(id=parent_id)
        if not parent or parent.status in {4, 5}:
            return
    await AiTask.filter(id=task.id, status=4, stage="needs_review", request_params=params).update(
        status=2, stage="waiting_media", error_message=None, finished_at=None,
        response_data={**(task.response_data or {}), "video_id": video.id})
