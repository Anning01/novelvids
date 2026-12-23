from utils.messages import localized_message
import abc
import asyncio
import logging
from contextvars import ContextVar
from datetime import datetime, timezone

from fastapi import HTTPException

from models.ai_task import AiTask
from services.billing.recorder import record_ai_task_usage
from services.creation_agent.waiting import WaitingForMedia
from services.creation_agent.waiting import WaitingForDependencies
from services.creation_agent.waiting import WaitingForStoryConfirmation
from services.task_signals import task_signals
from utils.enums import AiTaskTypeEnum, TaskStatusEnum

logger = logging.getLogger(__name__)
current_task_id = ContextVar("current_ai_task_id", default=None)
AGENT_CANCEL_POLL_SECONDS = 1.0


# 不同任务类型的超时时间（秒）
TASK_TIMEOUT: dict[AiTaskTypeEnum, int] = {
    AiTaskTypeEnum.extraction: 600,
    AiTaskTypeEnum.reference_image: 600,
    AiTaskTypeEnum.storyboard: 900,
    AiTaskTypeEnum.video: 600,
    AiTaskTypeEnum.project_analysis: 1200,
    AiTaskTypeEnum.remake_decomposition: 3600,
    AiTaskTypeEnum.audio_enhancement: 1500,
    AiTaskTypeEnum.drama_dubbing: 1800,
}


class BaseTaskHandler(abc.ABC):
    """任务处理器基类，每种任务类型实现一个子类。"""

    @abc.abstractmethod
    async def execute(self, request_params: dict) -> dict:
        """执行任务，返回结果字典。

        Args:
            request_params: 任务请求参数。

        Returns:
            结果数据字典，写入 response_data。

        Raises:
            Exception: 任务执行失败时抛出异常。
        """

    def timeout_seconds(self, request_params: dict) -> int | None:
        return None


# 由执行器负责的任务类型（视频任务走外部轮询，不在此列）
EXECUTOR_TASK_TYPES = (
    AiTaskTypeEnum.extraction,
    AiTaskTypeEnum.reference_image,
    AiTaskTypeEnum.storyboard,
    AiTaskTypeEnum.project_analysis,
    AiTaskTypeEnum.remake_decomposition,
    AiTaskTypeEnum.creation_agent,
    AiTaskTypeEnum.watermark_removal,
    AiTaskTypeEnum.subtitle_removal,
    AiTaskTypeEnum.audio_enhancement,
    AiTaskTypeEnum.drama_dubbing,
)


class AiTaskExecutor:
    """AI 任务执行器 - 调度并执行 AI 任务。"""

    def __init__(self):
        self._handlers: dict[AiTaskTypeEnum, BaseTaskHandler] = {}
        # 每个任务类型一个信号量，控制并发
        self._semaphores: dict[AiTaskTypeEnum, asyncio.Semaphore] = {}
        # 同一任务可能因幂等重放被重复投递，进程内只允许一个执行者。
        self._task_locks: dict[str, asyncio.Lock] = {}

    def is_executing(self, task_id) -> bool:
        """An executor lease includes response persistence and usage settlement."""
        lock = self._task_locks.get(str(task_id))
        return lock is not None and lock.locked()

    def register(self, task_type: AiTaskTypeEnum, handler: BaseTaskHandler):
        """注册任务处理器。"""
        self._handlers[task_type] = handler

    @staticmethod
    def run_timeout(task, handler):
        # Agent runs and their production children finish through their actual
        # outcome/cancellation, never because the wall clock crossed a deadline.
        if task.task_type == AiTaskTypeEnum.creation_agent.value or task.request_params.get('workflow_version') == 'agent-skills-v1':
            return None
        return (handler.timeout_seconds(task.request_params) if handler else None) or TASK_TIMEOUT.get(AiTaskTypeEnum(task.task_type), 600)

    def get_semaphore(self, task_type: AiTaskTypeEnum, concurrency: int) -> asyncio.Semaphore:
        """获取/更新任务类型的并发信号量。"""
        existing = self._semaphores.get(task_type)
        if existing is None or existing._value != concurrency:
            self._semaphores[task_type] = asyncio.Semaphore(concurrency)
        return self._semaphores[task_type]

    async def cleanup_stale_tasks(self, task_type: AiTaskTypeEnum):
        """
        清理同类型的异常任务：已超时但状态仍为 pending/running 的任务。

        超时以 started_at（running）或 created_at（pending）为起点计算。
        """
        now = datetime.now(timezone.utc)

        stale_tasks = await AiTask.filter(
            task_type=task_type.value,
            status__in=[
                TaskStatusEnum.queued.value,
                TaskStatusEnum.pending.value,
                TaskStatusEnum.running.value,
            ],
        )

        for task in stale_tasks:
            if task.request_params.get('operation') == 'editor_render':
                continue  # Local render leases own recovery, cancellation and timeouts.
            if task.request_params.get("workflow_version") == "agent-skills-v1" and (task.status in {1, 6} or task.stage in {"waiting_media", "waiting_dependencies", "needs_review"} or task.request_params.get('operation') == 'creation_plan'):
                continue
            handler = self._handlers.get(task_type)
            timeout = self.run_timeout(task, handler)
            if timeout is None:
                continue
            # running 任务以 started_at 为基准，pending 任务以 created_at 为基准
            baseline = task.started_at if task.started_at else task.created_at
            if baseline and (now - baseline).total_seconds() > timeout:
                logger.warning("Cleaning stale task #%s (status=%s)", task.id, task.status)
                await self._fail(task, localized_message("异常任务清理：超时（{p0}s）", p0=timeout))

    async def submit(
        self,
        task_type: AiTaskTypeEnum,
        request_params: dict,
        db_connection=None,
    ) -> AiTask:
        """
        提交任务，写入数据库，返回任务记录。

        前端可凭 task.id 轮询查询任务状态。
        AUTH_ENABLED 且携带 team_id 时预检团队余额（欠费禁新任务）。
        ``db_connection``：传入事务连接时在该事务内创建任务（用于与并发检查
        保持原子性，见 scene_controller.generate 的章节行锁）。
        """
        from services.balance import ensure_solvent
        await ensure_solvent(request_params.get("team_id"), request_params.get("user_id"))
        if db_connection is None and request_params.get("novel_id") is not None:
            from services.creation_objects import project_write
            async with project_write(int(request_params["novel_id"])) as connection:
                return await self._admit_task(task_type, request_params, connection)
        return await self._admit_task(task_type, request_params, db_connection)

    async def _admit_task(self, task_type, request_params, db_connection):
        from services.language import generation_language

        request_params = dict(request_params)
        if "prompt_language" not in request_params:
            request_params["prompt_language"] = await generation_language()
        if request_params.get('workflow_version') == 'agent-skills-v1':
            from services.creation_agent.submissions import previous_submission
            previous = await previous_submission(task_type.value, request_params, db_connection)
            if previous:
                return previous
            for secret in ('api_key', 'base_url'):
                request_params.pop(secret, None)
        if request_params.get('chapter_id') is not None and request_params.get('novel_id') is not None:
            from models.chapter import Chapter
            if not await Chapter.filter(id=request_params['chapter_id'], novel_id=request_params['novel_id']).using_db(db_connection).exists():
                raise ValueError(localized_message('章节不存在'))
        async def create(connection):
            return await AiTask.create(task_type=task_type.value, request_params=request_params,
                status=TaskStatusEnum.pending.value, using_db=connection)
        if request_params.get('workflow_version') == 'agent-skills-v1':
            from services.creation_agent.submissions import submit_once
            return await submit_once(task_type.value, request_params, create)
        return await create(db_connection)

    async def run(self, task: AiTask):
        key = str(task.id)
        lock = self._task_locks.setdefault(key, asyncio.Lock())
        try:
            async with lock:
                from services.model_concurrency import model_slots
                params = task.request_params
                # Text calls acquire their own model slots, including nested skill calls.
                model_id = (params.get('model_config_id') if task.task_type == AiTaskTypeEnum.reference_image
                            else params.get('cover_model_config_id') if params.get('operation') == 'project_cover'
                            else params.get('model_config_id') if params.get('workflow_version') != 'agent-skills-v1' and task.task_type in {1, 3, 5} else None)
                async with model_slots.hold(model_id):
                    await self._run_once(task)
        finally:
            if not lock.locked():
                self._task_locks.pop(key, None)

    async def _run_once(self, task: AiTask):
        """
        执行单个任务（在 BackgroundTask 中调用）。

        流程：cleanup -> pending -> running -> completed / failed
        """
        task_type = AiTaskTypeEnum(task.task_type)
        handler = self._handlers.get(task_type)
        if task_type == AiTaskTypeEnum.video and task.request_params.get('workflow_version') == 'agent-skills-v1':
            from services.creation_agent.video_jobs import VideoProductionHandler
            handler = VideoProductionHandler()
            if task.request_params.get('operation') == 'video_batch':
                from services.video.batches import VideoBatchHandler
                handler = VideoBatchHandler()
            elif task.request_params.get('operation') == 'compose':
                from services.creation_agent.composition import CompositionHandler
                handler = CompositionHandler()
            elif task.request_params.get('operation') == 'prepare_export':
                from services.video_enhancement.handler import PrepareExportHandler
                handler = PrepareExportHandler()
        if handler is None:
            await self._fail(task, localized_message("未注册的任务类型: {p0}", p0=localized_message(task_type.nickname)))
            return

        # 执行前清理同类型异常任务
        await self.cleanup_stale_tasks(task_type)

        # 重新加载任务状态（可能被清理逻辑改了，或前端取消了）
        await task.refresh_from_db()
        if task.status not in {
            TaskStatusEnum.queued.value,
            TaskStatusEnum.pending.value,
        }:
            logger.info("Task #%s skipped (status=%s)", task.id, task.status)
            return

        timeout = self.run_timeout(task, handler)

        # 标记为执行中
        from services.model_concurrency import claim_task
        claimed = await claim_task(task,
            status=TaskStatusEnum.running.value,
            started_at=task.started_at if task.request_params.get('operation') == 'creation_plan' and task.started_at else datetime.now(timezone.utc),
            updated_at=datetime.now(timezone.utc))
        if not claimed:
            return
        await task.refresh_from_db()

        from services.language import task_language
        legacy_language = "zh" if task_type in {AiTaskTypeEnum.creation_agent, AiTaskTypeEnum.remake_decomposition} else "en"
        token = task_language.set(task.request_params.get("prompt_language", legacy_language))
        try:
            if task_type == AiTaskTypeEnum.reference_image and task.request_params.get('asset_id'):
                from services.reference.dependencies import bind_image_dependencies
                await bind_image_dependencies(task.request_params)
                await AiTask.filter(id=task.id).update(request_params=task.request_params)
            if timeout is None:
                result = await self._execute_cancellable(task, handler)
            else:
                result = await asyncio.wait_for(self._execute_handler(task, handler), timeout=timeout)
            await self._complete(task, result)
        except WaitingForMedia as waiting:
            await AiTask.filter(id=task.id, status=TaskStatusEnum.running.value).update(stage='waiting_media', response_data=waiting.result)
        except WaitingForStoryConfirmation as waiting:
            await AiTask.filter(id=task.id, status=TaskStatusEnum.running.value).update(
                stage='needs_review', response_data=waiting.result)
            await task_signals.publish(str(task.id))
        except WaitingForDependencies:
            await AiTask.filter(id=task.id, status=TaskStatusEnum.running.value).update(stage='waiting_dependencies')
            await task_signals.publish(str(task.id))
        except asyncio.CancelledError as error:
            # Preserve the existing uncertain-submission protection when a stop
            # interrupts an external request whose result has not arrived.
            await self._fail(task, localized_message('任务已停止'), error=error)
            raise
        except asyncio.TimeoutError as error:
            await self._fail(task, localized_message("任务超时（{p0}s）", p0=timeout), error=error)
        except Exception as e:
            if task.request_params.get("workflow_version") == "agent-skills-v1":
                logger.warning("AI task failed: task_id=%s error_type=%s", task.id, type(e).__name__)
            else:
                logger.exception("AI task #%s failed", task.id)
            await self._fail(task, str(e.detail) if isinstance(e, HTTPException) else str(e), error=e)
        finally:
            task_language.reset(token)

    async def _execute_handler(self, task, handler):
        token = current_task_id.set(task.id)
        try:
            from services.media_tasks import is_media_task, run_media_task
            if is_media_task(task.request_params):
                return await run_media_task(task, handler)
            from services.creation_agent.skill_execution import WORKFLOW_VERSION
            from prompts.skill_pack import use_skill_snapshot
            with use_skill_snapshot(task.request_params.get("skill_snapshot")):
                if task.request_params.get('workflow_version') == WORKFLOW_VERSION and task.task_type != AiTaskTypeEnum.creation_agent.value:
                    from services.creation_agent.production import run_production
                    return await run_production(task, handler)
                return await handler.execute(task.request_params)
        finally:
            current_task_id.reset(token)

    async def _execute_cancellable(self, task, handler):
        """An unbounded agent request must still respond to a persisted stop."""
        work = asyncio.create_task(self._execute_handler(task, handler))
        try:
            while True:
                done, _ = await asyncio.wait({work}, timeout=AGENT_CANCEL_POLL_SECONDS)
                if done:
                    return await work
                if await AiTask.filter(id=task.id, status=TaskStatusEnum.cancelled.value).exists():
                    raise asyncio.CancelledError()
        finally:
            if not work.done():
                work.cancel()
            await asyncio.gather(work, return_exceptions=True)

    async def submit_and_run(
        self, task_type: AiTaskTypeEnum, request_params: dict
    ) -> AiTask:
        """提交并立即执行，适合在 BackgroundTask 中使用。"""
        task = await self.submit(task_type, request_params)
        await self.run(task)
        return task

    async def fail_dispatch(self, task: AiTask) -> None:
        """后台投递基础设施异常时收口为可见失败，避免任务永久停在 queued。"""
        await self._fail(
            task,
            "后台任务投递失败，请重试",
            record_usage=False,
        )

    # ------------------------------------------------------------------
    # 内部方法
    # ------------------------------------------------------------------

    async def _complete(self, task: AiTask, result: dict):
        task.status = TaskStatusEnum.completed.value
        task.response_data = result
        task.finished_at = datetime.now(timezone.utc)
        update_fields = ["status", "response_data", "finished_at", "updated_at"]
        if task.stage is not None:
            task.stage = "completed"
            task.progress = 100
            update_fields.extend(["stage", "progress"])
        await AiTask.filter(id=task.id, status=TaskStatusEnum.running.value).update(
            **{field: getattr(task, field) for field in update_fields if field != "updated_at"},
            updated_at=datetime.now(timezone.utc),
        )
        await task.refresh_from_db()
        if task.request_params.get('operation') != 'creation_plan':
            await task_signals.publish(str(task.id))
        retry_result = result
        if task.status == TaskStatusEnum.cancelled.value and task.request_params.get('workflow_version') == 'agent-skills-v1':
            params = task.request_params
            if params.get('asset_id') and result.get('images'):
                from models.asset import Asset
                from models.asset_variant import AssetVariant
                target_exists = await Asset.with_deleted().filter(id=params['asset_id']).exists()
                if target_exists and params.get('variant_id'):
                    target_exists = await AssetVariant.with_deleted().filter(id=params['variant_id'], asset_id=params['asset_id']).exists()
                if not target_exists:
                    from services.deleted_media import enqueue_media
                    await enqueue_media(result['images'], params.get('team_id'), asset_id=params['asset_id'])
                    retry_result = {key: value for key, value in result.items() if key != 'images'}
                    retry_result.setdefault('image_count', len(result['images']))
            elif params.get('operation') == 'compose':
                from models.chapter import Chapter
                if not await Chapter.filter(id=params['chapter_id']).exists():
                    from services.deleted_media import enqueue_media
                    await enqueue_media(result, params.get('team_id'))
                    retry_result = {}
            await AiTask.filter(id=task.id).update(response_data=retry_result)
        versioned = task.request_params.get('workflow_version') == 'agent-skills-v1'
        try:
            await record_ai_task_usage(task, result=result, error=None)
        except Exception as error:
            if not versioned:
                raise
            await self._defer_billing(task, retry_result)
            logger.warning("Task usage settlement deferred: task_id=%s error_type=%s", task.id, type(error).__name__)
        else:
            await task.refresh_from_db()
            if versioned:
                terminal_stage = {3: 'completed', 4: 'failed', 5: 'cancelled'}.get(task.status, task.stage)
                await AiTask.filter(id=task.id, stage='billing_pending').update(stage=terminal_stage)
                if task.request_params.get('billing_pending'):
                    await AiTask.filter(id=task.id).update(request_params={key: value for key, value in task.request_params.items() if key != 'billing_pending'})
        await task.refresh_from_db()
        from services.creation_agent.production import finish_production_message
        await finish_production_message(task)

    async def fail_stale_on_boot(self) -> None:
        """服务启动时清理进程遗留任务。

        BackgroundTask 随进程消亡，重启前提交的 pending/running 任务不再有
        执行者，会永远卡住并阻塞后续同类任务（去重逻辑），因此启动即标记失败。
        原有任务不重复补计费；创作助手按其已持久化的逐请求用量收口。
        """
        stale = await AiTask.filter(
            task_type__in=[task_type.value for task_type in EXECUTOR_TASK_TYPES],
            status__in=[
                TaskStatusEnum.queued.value,
                TaskStatusEnum.pending.value,
                TaskStatusEnum.running.value,
            ],
        )
        for task in stale:
            if task.request_params.get("workflow_version") == "agent-skills-v1" and (task.task_type != AiTaskTypeEnum.creation_agent.value or task.request_params.get('operation') == 'creation_plan'):
                continue
            logger.warning("Boot cleanup: failing stale task #%s", task.id)
            await self._fail(
                task,
                "服务重启导致任务中断，请重新发起",
                record_usage=task.task_type == AiTaskTypeEnum.creation_agent.value,
            )
            if task.task_type in {AiTaskTypeEnum.watermark_removal.value, AiTaskTypeEnum.subtitle_removal.value}:
                from models.video_erasure import VideoErasureTask
                await VideoErasureTask.filter(
                    ai_task_id=task.id,
                    status__in=[TaskStatusEnum.queued.value, TaskStatusEnum.pending.value, TaskStatusEnum.running.value],
                ).update(status=TaskStatusEnum.failed.value, stage="failed", error_message="服务重启导致任务中断，请重新发起")
            elif task.task_type == AiTaskTypeEnum.drama_dubbing.value:
                from models.drama_dubbing import DramaDubbingTask
                await DramaDubbingTask.filter(
                    ai_task_id=task.id,
                    status__in=[TaskStatusEnum.queued.value, TaskStatusEnum.pending.value, TaskStatusEnum.running.value],
                ).update(status=TaskStatusEnum.failed.value, stage="failed", error_message="服务重启导致任务中断，请重新发起")
            elif task.task_type == AiTaskTypeEnum.audio_enhancement.value:
                if (task.request_params or {}).get("erasure_id"):
                    from models.video_erasure import VideoErasureTask
                    await VideoErasureTask.filter(
                        ai_task_id=task.id,
                        status__in=[TaskStatusEnum.queued.value, TaskStatusEnum.pending.value, TaskStatusEnum.running.value],
                    ).update(status=TaskStatusEnum.failed.value, stage="failed", error_message="服务重启导致任务中断，请重新发起")
                vid = (task.request_params or {}).get("video_id")
                if vid:
                    from models.video import Video
                    v = await Video.get_or_none(id=vid)
                    if v and isinstance((v.metadata or {}).get("auto_audio_enhancement"), dict):
                        v.metadata = {
                            **(v.metadata or {}),
                            "auto_audio_enhancement": {
                                **(v.metadata or {})["auto_audio_enhancement"],
                                "stage": "failed",
                                "error": "服务重启导致音频增强中断，可手动重试",
                            },
                        }
                        await v.save(update_fields=["metadata", "updated_at"])

        stale_standalone_enhancements = await AiTask.filter(
            task_type=AiTaskTypeEnum.video_enhancement.value,
            status__in=[
                TaskStatusEnum.queued.value,
                TaskStatusEnum.pending.value,
                TaskStatusEnum.running.value,
            ],
        )
        for task in stale_standalone_enhancements:
            if not (task.request_params or {}).get("erasure_id"):
                continue
            logger.warning("Boot cleanup: failing stale standalone video enhancement #%s", task.id)
            await self._fail(task, "服务重启导致任务中断，请重新发起", record_usage=False)
            from models.video_erasure import VideoErasureTask
            await VideoErasureTask.filter(
                ai_task_id=task.id,
                status__in=[TaskStatusEnum.queued.value, TaskStatusEnum.pending.value, TaskStatusEnum.running.value],
            ).update(status=TaskStatusEnum.failed.value, stage="failed", error_message="服务重启导致任务中断，请重新发起")

    async def _fail(
        self,
        task: AiTask,
        error_message: str,
        error: Exception | None = None,
        record_usage: bool = True,
    ):
        task.status = TaskStatusEnum.failed.value
        task.error_message = error_message
        from models.agent_operation import AgentOperation
        from services.creation_agent.operation_receipts import SubmissionUncertain
        if isinstance(error, SubmissionUncertain):
            task.stage = 'needs_review'
        if task.request_params.get('workflow_version') == 'agent-skills-v1' and await AgentOperation.filter(task_id=task.id, state='uncertain', external=True).exists():
            task.stage = 'needs_review'
            review = localized_message('本次生成未取得完整结果，可重新生成。', _language=task.request_params.get('prompt_language', 'en'))
            task.error_message = f'{error_message}；{review}' if error_message and error_message != review else review
            # Cancellation cannot erase an uncertain external submission or make review impossible.
            await AiTask.filter(id=task.id, status=TaskStatusEnum.cancelled.value).update(
                status=TaskStatusEnum.failed.value, stage=task.stage, error_message=task.error_message,
                finished_at=datetime.now(timezone.utc), updated_at=datetime.now(timezone.utc))
        task.finished_at = datetime.now(timezone.utc)
        update_fields = ["status", "error_message", "finished_at", "updated_at", "stage"]
        public_reason = getattr(error, "public_model_error", None)
        if public_reason or "public_model_error" in (task.response_data or {}):
            # Only display reasons extracted at the provider boundary; older errors may include debug payloads.
            task.response_data = dict(task.response_data or {})
            task.response_data.pop("public_model_error", None)
            if public_reason:
                task.response_data["public_model_error"] = public_reason
            update_fields.append("response_data")
        if task.stage is not None and task.stage != "needs_review":
            task.stage = "failed"
            update_fields.append("stage")
        await AiTask.filter(id=task.id, status__in=[TaskStatusEnum.pending.value, TaskStatusEnum.queued.value, TaskStatusEnum.running.value]).update(
            **{field: getattr(task, field) for field in update_fields if field != "updated_at"},
            updated_at=datetime.now(timezone.utc),
        )
        reserved_video_id = (task.request_params or {}).get("video_id")
        if reserved_video_id:
            from models.video import Video
            reserved_video = await Video.get_or_none(id=reserved_video_id)
            if reserved_video and reserved_video.status in {
                TaskStatusEnum.pending.value,
                TaskStatusEnum.running.value,
                TaskStatusEnum.queued.value,
            } and not reserved_video.external_task_id:
                reserved_meta = dict(reserved_video.metadata or {})
                reserved_meta.pop("submission_pending", None)
                reserved_meta["error"] = task.error_message or error_message
                reserved_meta["provider_terminal"] = True
                reserved_video.status = TaskStatusEnum.failed.value
                reserved_video.metadata = reserved_meta
                await reserved_video.save(update_fields=["status", "metadata", "updated_at"])
        if error is not None:
            from services.diagnostics import exception_site
            try:
                await AgentOperation.update_or_create(task=task, key='diagnostic:failure',
                    defaults={'state':'completed', 'result':exception_site(error)})
            except Exception:
                logger.warning("Failed to record diagnostic site for task %s", task.id)
        await task.refresh_from_db()
        await task_signals.publish(str(task.id))
        partial_result = getattr(error, 'partial_result', None)
        if isinstance(partial_result, dict):
            await AiTask.filter(id=task.id).update(response_data=partial_result)
            await task.refresh_from_db()
        from services.creation_agent.production import finish_production_message
        await finish_production_message(task)
        if record_usage:
            # Handler 可能在执行期间补充了最终模型配置，失败计费应读取该快照。
            await task.refresh_from_db()
            versioned = task.request_params.get('workflow_version') == 'agent-skills-v1'
            try:
                await record_ai_task_usage(task, result=partial_result, error=error)
            except Exception:
                if not versioned:
                    raise
                await self._defer_billing(task, {**(task.response_data or {}), 'image_count': getattr(error, 'image_count', 0)})

    async def _defer_billing(self, task, result):
        await task.refresh_from_db()
        await AiTask.filter(id=task.id).update(
            stage=task.stage if task.stage == 'needs_review' else 'billing_pending',
            response_data=result,
            request_params={**task.request_params, 'billing_pending': True},
        )



# 全局单例，在应用启动时注册各 handler
ai_task_executor = AiTaskExecutor()
