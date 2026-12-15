"""计费流水写入器：从 model_config_id 快照定价并落 ModelUsageRecord。"""

from utils.messages import localized_message

from decimal import Decimal
import logging

from models.config import AiModelConfig
from models.usage_record import ModelUsageRecord
from services.billing.catalog import ASR_PRICING
from services.billing.pricing import (
    compute_asr_cost,
    compute_image_cost,
    compute_image_token_cost,
    compute_input_image_cost,
    compute_text_cost,
    compute_video_cost,
    normalize_token_usage,
)
from utils.enums import AiTaskTypeEnum, TaskStatusEnum

logger = logging.getLogger(__name__)


_FAILED_STATUSES = {TaskStatusEnum.failed.value, TaskStatusEnum.cancelled.value}


class BillingRecorder:
    @staticmethod
    async def _config(model_config_id):
        if model_config_id is None:
            return None
        return await AiModelConfig.get_or_none(id=model_config_id)

    async def _create(
        self,
        *,
        novel_id: int,
        task_type: int,
        billing_type: str,
        config: AiModelConfig | None,
        fallback_model: str | None,
        usage: dict,
        cost,
        status: int,
        duration_seconds=None,
        ai_task_id=None,
        video_id=None,
        team_id=None,
        user_id=None,
    ) -> ModelUsageRecord | None:
        try:
            if config is not None and config.api_protocol == "novelvids" and (ai_task_id or video_id):
                identity = {"video_id": video_id} if video_id else {"ai_task_id": ai_task_id}
                existing = await ModelUsageRecord.filter(**identity, billing_type=billing_type).exclude(settlement_status="legacy").order_by("-id").first()
                if existing is not None:
                    if status in _FAILED_STATUSES:
                        from services.billing.platform import waive_failed_usage_record
                        await waive_failed_usage_record(
                            existing.id,
                            status=status,
                            duration_seconds=duration_seconds if billing_type == "video" else existing.duration_seconds,
                        )
                        return await ModelUsageRecord.get(id=existing.id)
                    fields = {"status": status}
                    if billing_type == "video":
                        fields["duration_seconds"] = duration_seconds
                    await ModelUsageRecord.filter(id=existing.id).update(**fields)
                    return existing
            # 平台回执走独立结算。没有本地回执的语音识别按本地定价计费，
            # 团队自有 Key 和其他远程平台调用沿用原有扣款口径。
            remote_platform = config is not None and (config.api_protocol == "novelvids" or
                (config.model.startswith("nv-") and config.api_key.startswith("nv_")))
            use_team_key = config is not None and (config.scope == "team" or (remote_platform and billing_type != "asr"))
            cost_source = "team_key" if use_team_key else "balance"
            return await ModelUsageRecord.create(
                novel_id=novel_id,
                task_type=task_type,
                billing_type=billing_type,
                ai_task_id=ai_task_id,
                video_id=video_id,
                model_config_id=config.id if config else None,
                model_name=config.name if config else None,
                model=(config.model if config else fallback_model) or "",
                model_type=(config.image_model_type or config.video_model_type) if config else None,
                pricing_snapshot=config.pricing if config else None,
                usage=usage,
                cost=cost,
                currency="CNY",
                status=status,
                duration_seconds=duration_seconds,
                team_id=team_id,
                user_id=user_id,
                cost_source=cost_source,
            )
        except Exception:
            logger.exception(
                "billing record write failed task_type=%s billing_type=%s",
                task_type,
                billing_type,
            )
            return None

    async def record_text(
        self,
        *,
        novel_id: int,
        task_type: int,
        model_config_id=None,
        fallback_model=None,
        token_usage=None,
        status: int = TaskStatusEnum.completed.value,
        duration_seconds=None,
        ai_task_id=None,
        team_id=None,
        user_id=None,
        config_snapshot: AiModelConfig | None = None,
    ) -> ModelUsageRecord | None:
        config = config_snapshot or await self._config(model_config_id)
        usage = normalize_token_usage(token_usage)
        if isinstance(token_usage, dict):
            for key in ('cache_read_tokens', 'cache_write_tokens', 'cache_usage_reported', 'summary_requests',
                        'summary_input_tokens', 'summary_output_tokens', 'compactions', 'cache_price_configured'):
                if key in token_usage:
                    usage[key] = token_usage[key]
        cost = (
            compute_text_cost(token_usage, config.pricing if config else None)
            if status not in _FAILED_STATUSES
            else Decimal("0")
        )
        return await self._create(
            novel_id=novel_id,
            task_type=task_type,
            billing_type="text",
            config=config,
            fallback_model=fallback_model,
            usage=usage,
            cost=cost,
            status=status,
            duration_seconds=duration_seconds,
            ai_task_id=ai_task_id,
            team_id=team_id,
            user_id=user_id,
        )

    async def record_image(
        self,
        *,
        novel_id: int,
        task_type: int,
        model_config_id=None,
        fallback_model=None,
        image_count: int = 0,
        clarity: str | None = None,
        input_image_count: int = 0,
        token_usage: dict | None = None,
        status: int = TaskStatusEnum.completed.value,
        duration_seconds=None,
        ai_task_id=None,
        team_id=None,
        user_id=None,
        allow_reviewed_completion: bool = False,
    ) -> ModelUsageRecord | None:
        config = await self._config(model_config_id)
        pricing = config.pricing if config else None
        usage = {
            "image_count": int(image_count or 0),
            "clarity": clarity,
            "input_image_count": int(input_image_count or 0),
        }
        billable = status not in _FAILED_STATUSES or (
            allow_reviewed_completion and int(image_count or 0) > 0
        )
        if isinstance(pricing, dict) and pricing.get("billing_unit") == "token":
            norm_tokens = normalize_token_usage(token_usage)
            usage.update(norm_tokens)
            cost = (
                compute_image_token_cost(token_usage, pricing)
                + compute_input_image_cost(input_image_count, pricing)
                if billable
                else Decimal("0")
            )
        else:
            cost = (
                compute_image_cost(image_count, clarity, pricing)
                + compute_input_image_cost(input_image_count, pricing)
                if billable
                else Decimal("0")
            )
        return await self._create(
            novel_id=novel_id,
            task_type=task_type,
            billing_type="image",
            config=config,
            fallback_model=fallback_model,
            usage=usage,
            cost=cost,
            status=status,
            duration_seconds=duration_seconds,
            ai_task_id=ai_task_id,
            team_id=team_id,
            user_id=user_id,
        )

    async def record_video(
        self,
        *,
        novel_id: int,
        model_config_id=None,
        fallback_model=None,
        seconds: float = 0.0,
        resolution: str | None = None,
        input_video_seconds: float = 0.0,
        has_video_reference: bool = False,
        input_image_count: int = 0,
        status: int = TaskStatusEnum.completed.value,
        duration_seconds=None,
        video_id=None,
        team_id=None,
        user_id=None,
    ) -> ModelUsageRecord | None:
        config = await self._config(model_config_id)
        usage = {
            "seconds": seconds,
            "resolution": resolution,
            "input_video_seconds": input_video_seconds,
            "has_video_reference": bool(has_video_reference),
            "input_image_count": int(input_image_count or 0),
        }
        video_count = int(status == TaskStatusEnum.completed.value)
        if config and (config.pricing or {}).get("billing_unit") == "per_video":
            usage["video_count"] = video_count
        cost = (
            compute_video_cost(
                seconds,
                resolution,
                config.pricing if config else None,
                input_video_seconds=input_video_seconds,
                has_video_reference=has_video_reference,
                input_image_count=input_image_count,
                video_count=video_count,
            )
            if status not in _FAILED_STATUSES
            else Decimal("0")
        )
        return await self._create(
            novel_id=novel_id,
            task_type=AiTaskTypeEnum.video.value,
            billing_type="video",
            config=config,
            fallback_model=fallback_model,
            usage=usage,
            cost=cost,
            status=status,
            duration_seconds=duration_seconds,
            video_id=video_id,
            team_id=team_id,
            user_id=user_id,
        )

    async def record_asr(
        self,
        *,
        novel_id: int,
        seconds: float,
        model_config_id=None,
        fallback_model="volc.seedasr.auc",
        status: int = TaskStatusEnum.completed.value,
        duration_seconds=None,
        team_id=None,
        user_id=None,
        config_snapshot: AiModelConfig | None = None,
    ) -> ModelUsageRecord | None:
        config = config_snapshot or await self._config(model_config_id)
        pricing = config.pricing if config else ASR_PRICING.get("volc.seedasr.auc")
        cost = (
            compute_asr_cost(seconds, pricing)
            if status not in _FAILED_STATUSES
            else Decimal("0")
        )
        usage = {
            "duration_seconds": round(seconds, 3),
            "minutes": round(seconds / 60, 4),
        }
        return await self._create(
            novel_id=novel_id,
            task_type=AiTaskTypeEnum.audio_recognition.value,
            billing_type="asr",
            config=config,
            fallback_model=fallback_model,
            usage=usage,
            cost=cost,
            status=status,
            duration_seconds=int(duration_seconds if duration_seconds is not None else seconds),
            team_id=team_id,
            user_id=user_id,
        )


billing_recorder = BillingRecorder()


def _task_duration_seconds(task) -> float | None:
    if task.started_at and task.finished_at:
        return (task.finished_at - task.started_at).total_seconds()
    return None


async def record_ai_task_usage(task, result: dict | None, error: Exception | None = None) -> None:
    """AiTaskExecutor 完成/失败后的统一计费落点（含归属与余额扣减）。"""
    try:
        request_params = task.request_params or {}
        novel_id = request_params.get("novel_id")
        task_type = task.task_type
        status = task.status
        if status in _FAILED_STATUSES and task.stage not in {
            "needs_review",
            "review_closed",
        }:
            from services.billing.platform import waive_failed_usage_record
            for existing_id in await ModelUsageRecord.filter(ai_task_id=task.id).values_list("id", flat=True):
                await waive_failed_usage_record(existing_id, status=status)
        if task_type in {
            AiTaskTypeEnum.watermark_removal.value,
            AiTaskTypeEnum.subtitle_removal.value,
            AiTaskTypeEnum.audio_enhancement.value,
            AiTaskTypeEnum.drama_dubbing.value,
        }:
            if status == TaskStatusEnum.completed.value:
                duration = _task_duration_seconds(task)
                updates: dict = {"status": TaskStatusEnum.completed.value}
                if duration is not None:
                    await ModelUsageRecord.filter(
                        ai_task_id=task.id,
                        duration_seconds__isnull=True,
                    ).update(duration_seconds=round(max(0.0, duration), 3))
                await ModelUsageRecord.filter(
                    ai_task_id=task.id,
                    status__in=[TaskStatusEnum.pending.value, TaskStatusEnum.running.value, TaskStatusEnum.queued.value],
                ).update(**updates)
            return
        if novel_id is None:
            return
        duration = _task_duration_seconds(task)
        team_id = request_params.get("team_id")
        user_id = request_params.get("user_id")
        if task_type == AiTaskTypeEnum.creation_agent.value:
            await _record_creation_agent_usage(task, team_id=team_id, user_id=user_id)
            return
        if task_type == AiTaskTypeEnum.reference_image.value:
            res = result or {}
            arguments = dict(
                novel_id=novel_id,
                task_type=task_type,
                model_config_id=request_params.get("model_config_id"),
                fallback_model=request_params.get("model"),
                image_count=res.get("image_count", getattr(error, "image_count", len(res.get("images") or []))),
                clarity=request_params.get("clarity"),
                input_image_count=res.get("input_image_count", 0),
                status=status,
                duration_seconds=duration,
                ai_task_id=task.id,
                team_id=team_id,
                user_id=user_id,
            )
            if request_params.get("workflow_version") == "agent-skills-v1":
                from services.creation_agent.image_settlement import settle_image
                from services.creation_agent.review_evidence import image_evidence
                await settle_image(task, arguments, image_evidence(res, error))
                return
            record = await billing_recorder.record_image(**arguments)
            await _consume_team_balance(record, team_id, user_id=user_id)
            return
        from services.creation_agent.skill_execution import WORKFLOW_VERSION
        if request_params.get('workflow_version') == WORKFLOW_VERSION and task_type != AiTaskTypeEnum.reference_image.value:
            if task_type == AiTaskTypeEnum.project_analysis.value and (result or {}).get('image_usage'):
                from services.creation_agent.image_settlement import settle_image
                from services.creation_agent.review_evidence import image_evidence
                res = result or {}
                usage = res['image_usage']
                proof = {**usage, **({'images': [res['cover']]} if res.get('cover') else {})}
                await settle_image(task, dict(novel_id=novel_id, task_type=task_type,
                    model_config_id=res['image_config_id'], fallback_model=res.get('image_model'),
                    image_count=usage.get('image_count', 0), clarity=usage.get('clarity'), status=status,
                    ai_task_id=task.id, team_id=team_id, user_id=user_id), image_evidence(proof))
            return
        if task_type == AiTaskTypeEnum.project_analysis.value:
            res = result or {}
            token_usage = res.get("token_usage") or getattr(error, "usage", None) or {}
            record = await billing_recorder.record_text(
                novel_id=novel_id,
                task_type=task_type,
                model_config_id=res.get("llm_config_id"),
                fallback_model=res.get("llm_model"),
                token_usage=token_usage,
                status=status,
                duration_seconds=duration,
                ai_task_id=task.id,
                team_id=team_id,
                user_id=user_id,
            )
            await _consume_team_balance(record, team_id, user_id=user_id)
            image_usage = res.get("image_usage") or {}
            if image_usage:
                record = await billing_recorder.record_image(
                    novel_id=novel_id,
                    task_type=task_type,
                    model_config_id=res.get("image_config_id"),
                    fallback_model=res.get("image_model"),
                    image_count=image_usage.get("image_count", 0),
                    clarity=image_usage.get("clarity"),
                    status=status,
                    duration_seconds=duration,
                    ai_task_id=task.id,
                    team_id=team_id,
                    user_id=user_id,
                )
                await _consume_team_balance(record, team_id, user_id=user_id)
            return
        if task_type == AiTaskTypeEnum.remake_decomposition.value:
            res = result or {}
            token_usage = res.get("token_usage") or getattr(error, "usage", None) or {}
            record = await billing_recorder.record_text(
                novel_id=novel_id,
                task_type=task_type,
                model_config_id=(
                    res.get("llm_config_id")
                    or request_params.get("model_config_id")
                ),
                fallback_model=(
                    res.get("llm_model") or request_params.get("model")
                ),
                token_usage=token_usage,
                status=status,
                duration_seconds=duration,
                ai_task_id=task.id,
                team_id=team_id,
                user_id=user_id,
            )
            await _consume_team_balance(record, team_id, user_id=user_id)
            return
        token_usage = (result or {}).get("token_usage") or getattr(error, "usage", None) or {}
        record = await billing_recorder.record_text(
            novel_id=novel_id,
            task_type=task_type,
            model_config_id=request_params.get("model_config_id"),
            fallback_model=request_params.get("model"),
            token_usage=token_usage,
            status=status,
            duration_seconds=duration,
            ai_task_id=task.id,
            team_id=team_id,
            user_id=user_id,
        )
        await _consume_team_balance(record, team_id, user_id=user_id)
    except Exception:
        logger.exception("billing record failed for task %s", getattr(task, "id", None))
        if (task.request_params or {}).get("workflow_version") == "agent-skills-v1":
            raise


async def _record_creation_agent_usage(task, *, team_id, user_id) -> None:
    """Claim a private run ledger once, using the existing text price/charge path."""
    from tortoise.transactions import in_transaction
    from models.creation_agent import AgentMessage

    from tortoise.expressions import F
    async with in_transaction() as connection:
        await AgentMessage.filter(task_id=task.id, role="assistant").using_db(connection).update(billing_record_id=F("billing_record_id"))
        message = await AgentMessage.filter(task_id=task.id, role="assistant").using_db(connection).select_for_update().first()
        if message is None or message.billing_record_id is not None or not message.usage.get("calls"):
            return
        existing = await ModelUsageRecord.filter(ai_task_id=task.id, billing_type="text").using_db(connection).order_by("-id").first()
        if existing is not None:
            await AgentMessage.filter(id=message.id).using_db(connection).update(billing_record_id=existing.id)
            return
        claimed = await AgentMessage.filter(id=message.id, billing_record_id=None).using_db(connection).update(billing_record_id=-1)
        if not claimed:
            return
        snapshot = AiModelConfig(**message.model_snapshot)
        record = await billing_recorder.record_text(
            novel_id=task.request_params["novel_id"], task_type=task.task_type,
            model_config_id=task.request_params["model_config_id"], config_snapshot=snapshot,
            token_usage=message.usage, status=task.status, ai_task_id=task.id,
            duration_seconds=_task_duration_seconds(task), team_id=team_id, user_id=user_id,
        )
        if record is None:
            await AgentMessage.filter(id=message.id, billing_record_id=-1).using_db(connection).update(billing_record_id=None)
            raise RuntimeError(localized_message('创作助手用量记录失败'))
        record.usage = {**record.usage, "requests": message.usage["requests"],
                        "missing_usage": message.usage["missing_usage"]}
        await record.save(using_db=connection, update_fields=["usage"])
        await _consume_team_balance(record, team_id, user_id=user_id)
        await AgentMessage.filter(id=message.id).using_db(connection).update(billing_record_id=record.id)


async def _consume_team_balance(record, team_id, user_id=None, *, strict=False) -> None:
    """计费后处理：仅成功且金额 > 0 的平台模型（balance 来源）扣团队余额；成员累计消耗同理。"""
    if record is None or team_id is None:
        return
    if record.settlement_status != "legacy":
        return
    if Decimal(str(record.cost or 0)) <= 0:
        return
    from services.balance import accumulate_member_cost, consume

    if record.cost_source != "team_key":
        await consume(team_id, record.cost, usage_record_id=record.id, strict=strict)
    await accumulate_member_cost(team_id, user_id, record.cost, strict=strict)
