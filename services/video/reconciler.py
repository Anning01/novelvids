"""后台持续收口视频供应商异步任务。"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta, timezone

from models.video import Video
from services.video import recovery
from utils.enums import AiTaskTypeEnum, TaskStatusEnum

logger = logging.getLogger(__name__)

VideoQuery = Callable[[int], Awaitable[Video]]

_ACTIVE_STATUSES = (
    TaskStatusEnum.pending.value,
    TaskStatusEnum.running.value,
    TaskStatusEnum.queued.value,
)


class VideoTaskReconciler:
    """定期查询未终态视频，让任务生命周期脱离前端页面。"""

    def __init__(
        self,
        query_status: VideoQuery,
        *,
        interval_seconds: int = 30,
        batch_size: int = 50,
    ) -> None:
        self._query_status = query_status
        self._interval_seconds = max(5, int(interval_seconds))
        self._batch_size = max(1, int(batch_size))
        self._stop_event = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        self._cursor = 0
        self._failed_cursor = 0

    async def start(self) -> None:
        if self._task is not None and not self._task.done():
            return
        self._stop_event.clear()
        self._task = asyncio.create_task(
            self.run(),
            name="video-task-reconciler",
        )

    async def stop(self) -> None:
        self._stop_event.set()
        task = self._task
        self._task = None
        if task is None:
            return
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    async def run(self) -> None:
        while not self._stop_event.is_set():
            try:
                await self.reconcile_once()
            except asyncio.CancelledError:
                raise
            except Exception as error:
                logger.warning(
                    "Video task reconciliation cycle failed: error_type=%s",
                    type(error).__name__,
                )
            try:
                await asyncio.wait_for(
                    self._stop_event.wait(),
                    timeout=self._interval_seconds,
                )
            except TimeoutError:
                continue

    async def reconcile_once(self) -> int:
        await self._recover_uncertain_failures()
        expired = await Video.filter(status__in=_ACTIVE_STATUSES,
            created_at__lte=datetime.now(timezone.utc) - recovery.RECOVERY_WINDOW).limit(self._batch_size)
        for video in expired:
            await recovery.expire(video)
        await self._expire_incomplete_submissions()
        query = Video.filter(
            status__in=_ACTIVE_STATUSES,
            external_task_id__not_isnull=True,
        )
        candidates = await query.filter(id__gt=self._cursor).order_by("id").limit(self._batch_size)
        if not candidates:
            self._cursor = 0
            candidates = await query.order_by("id").limit(self._batch_size)
        count = 0
        for candidate in candidates:
            self._cursor = candidate.id
            if not candidate.external_task_id:
                continue
            next_check = (candidate.metadata or {}).get("recovery_next_check_at")
            if next_check and datetime.fromisoformat(next_check) > datetime.now(timezone.utc):
                continue
            count += 1
            try:
                await self._query_status(candidate.id)
            except asyncio.CancelledError:
                raise
            except Exception as error:
                logger.warning(
                    "Video task reconciliation failed: video_id=%s error_type=%s",
                    candidate.id,
                    type(error).__name__,
                )
                await self._record_attempt(candidate.id, error_type=type(error).__name__)
            else:
                await self._record_attempt(candidate.id)
        return count

    async def _recover_uncertain_failures(self) -> None:
        # A bounded keyset scan repairs old client-side false failures without
        # guessing task ownership or reviving confirmed failures/cancellations.
        candidates = await Video.filter(status=TaskStatusEnum.failed.value,
            created_at__gt=datetime.now(timezone.utc) - recovery.RECOVERY_WINDOW,
            id__gt=self._failed_cursor).order_by("id").limit(self._batch_size)
        if not candidates:
            self._failed_cursor = 0
        for video in candidates:
            self._failed_cursor = video.id
            if recovery.recoverable(video) and datetime.now(timezone.utc) < recovery.deadline(video):
                metadata = {**video.metadata, "sync_state": "checking", "recovery_from_uncertain": True}
                metadata.pop("error", None)
                await Video.filter(id=video.id, status=TaskStatusEnum.failed.value, metadata=video.metadata).update(
                    status=TaskStatusEnum.pending.value, metadata=metadata,
                    external_task_id=video.external_task_id or "req-" + metadata["platform_request_key"],
                    updated_at=datetime.now(timezone.utc))

    async def _expire_incomplete_submissions(self) -> None:
        # Reuse the task system's submission deadline. A crashed HTTP worker
        # must not leave a scene permanently locked by a reservation without ID.
        # Never resubmit: the provider may have accepted the original request.
        from services.ai_task_executor import TASK_TIMEOUT

        deadline = datetime.now(timezone.utc) - timedelta(seconds=TASK_TIMEOUT[AiTaskTypeEnum.video])
        candidates = await Video.filter(status__in=_ACTIVE_STATUSES, external_task_id__isnull=True,
                                        created_at__lt=deadline).limit(self._batch_size)
        for video in candidates:
            if not (video.metadata or {}).get('submission_pending'):
                continue
            if key := video.metadata.get("platform_request_key"):
                await Video.filter(id=video.id,external_task_id__isnull=True,status__in=_ACTIVE_STATUSES).update(
                    external_task_id=f"req-{key}",metadata={**video.metadata,"submission_pending":False})
                continue
            metadata = {key: value for key, value in video.metadata.items() if key != 'submission_pending'}
            metadata['error'] = '视频生成未完成，可以重新生成。'
            metadata['submission_uncertain'] = True
            await Video.filter(id=video.id, status__in=_ACTIVE_STATUSES, external_task_id__isnull=True).update(
                status=TaskStatusEnum.failed.value, metadata=metadata, updated_at=datetime.now(timezone.utc))

    @staticmethod
    async def _record_attempt(video_id: int, error_type: str | None = None) -> None:
        video = await Video.get_or_none(id=video_id)
        if video is None:
            return
        metadata = video.metadata if isinstance(video.metadata, dict) else {}
        if metadata.get("recovery_deadline_at"):
            return  # The controller has already persisted its bounded retry schedule.
        reconcile_metadata = {
            **metadata,
            "last_reconciled_at": datetime.now(timezone.utc).isoformat(),
        }
        if error_type:
            reconcile_metadata["last_reconcile_error_type"] = error_type
            try:
                error_count = int(metadata.get("reconcile_error_count", 0) or 0)
            except (TypeError, ValueError):
                error_count = 0
            reconcile_metadata["reconcile_error_count"] = error_count + 1
        else:
            reconcile_metadata.pop("last_reconcile_error_type", None)
            reconcile_metadata.pop("reconcile_error_count", None)
        video.metadata = reconcile_metadata
        await video.save(update_fields=["metadata", "updated_at"])
