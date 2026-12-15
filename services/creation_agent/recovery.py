"""Resume versioned tasks without resubmitting uncertain external operations."""

import asyncio
import logging
from utils.messages import localized_message
from models.ai_task import AiTask
from models.agent_operation import AgentOperation
from services.creation_agent.skill_execution import WORKFLOW_VERSION

logger = logging.getLogger(__name__)


class ProductionRecovery:
    def __init__(self):
        self.worker = None
        self.running = {}

    async def recover(self):
        tasks = await AiTask.filter(status__in=[1, 2, 6])
        for task in tasks:
            if task.request_params.get(
                "workflow_version"
            ) != WORKFLOW_VERSION or task.request_params.get("parent_task_id"):
                continue
            from services.video_enhancement.recovery import recover_export
            if await recover_export(task):
                continue
            if task.request_params.get("operation") == "video":
                from models.video import Video

                video = await Video.get_or_none(id=task.request_params.get("video_id"))
                if video and video.external_task_id:
                    await AiTask.filter(id=task.id).update(
                        status=2,
                        stage="waiting_media",
                        response_data={"video_id": video.id},
                    )
                    continue
            if task.task_type == 7 and task.request_params.get('operation') != 'creation_plan':
                from models.creation_agent import AgentMessage
                message = await AgentMessage.get_or_none(task=task, role='assistant')
                if message and any(call.get('phase', 'main') == 'main' for call in (message.usage or {}).get('calls', [])):
                    # Chat tool calls have no replay-safe continuation cursor.
                    # Keep their transcript rather than reauthoring paid writes.
                    await AiTask.filter(id=task.id).update(status=4, stage='needs_review',
                        error_message=localized_message('本次生成未完成，可以重新生成',
                            _language=task.request_params.get('prompt_language', 'en')))
                    continue
            if await AgentOperation.filter(
                task_id=task.id, state__in=["running", "uncertain"], external=True
            ).exists():
                await AiTask.filter(id=task.id).update(
                    status=4,
                    stage="needs_review",
                    error_message=localized_message(
                        "本次生成未完成，可以重新生成",
                        _language=task.request_params.get("prompt_language", "en"),
                    ),
                )
                continue
            # Deterministic/model steps with no external-media submission can resume.
            await AgentOperation.filter(
                task_id=task.id, state="running", external=False
            ).update(state="pending")
            if task.task_type == 6 and task.request_params.get("remake_source_id"):
                from models.remake_source import RemakeSource
                from services.remake.checkpoints import resume_position
                source = await RemakeSource.get(id=task.request_params["remake_source_id"])
                stage, progress, _, _ = await resume_position(task, source)
                await AiTask.filter(id=task.id).update(status=6, stage=stage, progress=progress)
            else:
                await AiTask.filter(id=task.id).update(status=6, stage="resuming")

    async def start(self):
        from services.video_enhancement.automatic import automatic_enhancements
        from services.seed_audio.audio_enhancement import automatic_audio_enhancements
        await automatic_audio_enhancements.start()
        await automatic_enhancements.start()
        await self.recover()
        self.worker = asyncio.create_task(self.loop())

    async def stop(self):
        from services.video_enhancement.automatic import automatic_enhancements
        from services.seed_audio.audio_enhancement import automatic_audio_enhancements
        await automatic_audio_enhancements.stop()
        await automatic_enhancements.stop()
        from services.video_enhancement.recovery import stop_collectors
        await stop_collectors()
        if self.worker:
            self.worker.cancel()
            await asyncio.gather(self.worker, return_exceptions=True)
        for run in self.running.values():
            run.cancel()
        await asyncio.gather(*self.running.values(), return_exceptions=True)

    async def loop(self):
        from services.ai_task_executor import ai_task_executor

        while True:
            try:
                from models.video import Video
                from services.creation_agent.video_settlement import (
                    retry_video_settlements,
                )

                await retry_video_settlements()
                from services.creation_agent.review_evidence import retry_review_evidence
                await retry_review_evidence()
                from services.video_enhancement.recovery import collect_exports
                await collect_exports()
                from services.seed_audio.audio_enhancement import automatic_audio_enhancements
                await automatic_audio_enhancements.collect()
                from services.video_enhancement.automatic import automatic_enhancements
                await automatic_enhancements.collect()

                for pending in await AiTask.filter(
                    stage__in=["billing_pending", "needs_review", "review_closed"]
                ).limit(20):
                    if pending.task_type == 8:
                        continue
                    if pending.request_params.get(
                        "workflow_version"
                    ) == WORKFLOW_VERSION and (
                        pending.stage == "billing_pending"
                        or pending.request_params.get("billing_pending")
                    ):
                        await ai_task_executor._complete(
                            pending, pending.response_data or {}
                        )
                for waiting in await AiTask.filter(status=2, stage="waiting_media"):
                    if (
                        waiting.request_params.get("workflow_version")
                        != WORKFLOW_VERSION
                    ):
                        continue
                    video = await Video.get_or_none(
                        id=waiting.request_params.get("video_id")
                    )
                    if video and video.status == 3:
                        from services.video_enhancement.automatic import KEY
                        from services.seed_audio.audio_enhancement import KEY as AUDIO_KEY
                        audio_continuation = await AgentOperation.get_or_none(task=waiting, key=AUDIO_KEY)
                        if audio_continuation and audio_continuation.state != 'completed':
                            continue
                        continuation = await AgentOperation.get_or_none(task=waiting, key=KEY)
                        if continuation and continuation.state != 'completed':
                            continue
                        await ai_task_executor._complete(
                            waiting,
                            {
                                **(waiting.response_data or {}),
                                "video_id": video.id,
                                "url": video.url,
                                **({'auto_audio_enhancement': audio_continuation.result} if audio_continuation else {}),
                                **({'auto_enhancement': continuation.result} if continuation else {}),
                            },
                        )
                    elif video and video.status in {4, 5}:
                        await ai_task_executor._fail(
                            waiting,
                            (video.metadata or {}).get("error") or "视频生成失败",
                            record_usage=False,
                        )
                self.running = {
                    key: value
                    for key, value in self.running.items()
                    if not value.done()
                }
                for waiting in await AiTask.filter(status=2, stage='waiting_dependencies'):
                    if waiting.task_type == 2 and waiting.request_params.get('asset_id'):
                        from services.reference.dependencies import image_dependencies_ready
                        try:
                            ready = await image_dependencies_ready(waiting.request_params)
                        except ValueError as error:
                            await ai_task_executor._fail(waiting, str(error), error=error, record_usage=False)
                            continue
                        if ready:
                            await AiTask.filter(id=waiting.id, status=2, stage='waiting_dependencies').update(status=6, stage='resuming')
                        continue
                    operations = await AgentOperation.filter(task=waiting, key__startswith='submit:', state='completed')
                    if waiting.request_params.get('operation') == 'video_batch':
                        # Continuity uses the original video/tail, not its independent HD follow-up.
                        ids = [row.result['video_id'] for row in operations if row.result.get('video_id')]
                        blocked = await Video.filter(id__in=ids, status__in=[1, 2, 6]).exists()
                    else:
                        ids = [row.result['task_id'] for row in operations if row.result.get('task_id')]
                        blocked = await AiTask.filter(id__in=ids, status__in=[1, 2, 6]).exists()
                    if not blocked:
                        await AiTask.filter(id=waiting.id, status=2, stage='waiting_dependencies').update(status=6, stage='resuming')
                # Queue every durable job; actual model calls enforce the model's capacity.
                queued = await AiTask.filter(status__in=[1, 6]).order_by('created_at')
                for task in queued:
                    if task.request_params.get('workflow_version') != WORKFLOW_VERSION or task.request_params.get('parent_task_id'):
                        continue
                    if str(task.id) not in self.running:
                        self.running[str(task.id)] = asyncio.create_task(ai_task_executor.run(task))
            except asyncio.CancelledError:
                raise
            except Exception as error:
                logger.warning(
                    "Production recovery cycle failed: %s", type(error).__name__
                )
            await asyncio.sleep(2)


production_recovery = ProductionRecovery()
