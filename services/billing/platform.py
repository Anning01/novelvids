"""Durable platform call attribution and local settlement from authenticated receipts."""
import asyncio
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
import logging
from uuid import UUID, uuid4
from urllib.parse import quote

import httpx
from httpx import AsyncClient
from tortoise.expressions import F
from tortoise.transactions import in_transaction

from config import settings
from models.ai_task import AiTask
from models.config import AiModelConfig
from models.studio_call import StudioCall
from models.usage_record import ModelUsageRecord
from schemas.platform_billing import PlatformReceiptOut
from services.balance import ensure_solvent
from services.billing.pricing import (
    compute_erasure_cost,
    compute_image_cost,
    compute_input_image_cost,
    compute_seed_audio_cost,
    compute_text_cost,
    compute_video_cost,
    compute_voice_design_cost,
    pixel_receipt_cost,
)


active_model_call = ContextVar("platform_model_call", default=None)
logger = logging.getLogger(__name__)
ORPHAN_404_GRACE = timedelta(minutes=10)


def _as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def is_platform_model(config):
    return (
        getattr(config, "api_protocol", None) == "novelvids"
        or getattr(config, "scope", None) == "studio_platform"
    )


def _owner_seconds(owner: dict) -> float:
    """取本次请求的输出时长：顶层 duration 与 video_request.duration 都可能存在。"""
    for candidate in (owner.get("duration"), (owner.get("video_request") or {}).get("duration")):
        try:
            if candidate is not None:
                return float(candidate)
        except (TypeError, ValueError):
            continue
    return 0.0


def estimate_platform_cost(config, billing_type: str, owner: dict) -> Decimal:
    """提交时的预估金额：写入 pending 记录，供余额预检按「余额 − 在途」判断。

    只对视频/图片做预估（参数在提交时已确定）；文本按 token 计费、提交时无法
    估准，宁可估 0 也不误伤高频低价调用。结算时 `settle_platform_call` 会用
    实际金额覆盖这个预估值。
    """
    pricing = getattr(config, "pricing", None) if config is not None else None
    if not isinstance(pricing, dict):
        return Decimal("0")
    try:
        if billing_type == "video":
            return compute_video_cost(
                seconds=_owner_seconds(owner),
                resolution=owner.get("resolution") or (owner.get("video_request") or {}).get("resolution"),
                pricing=pricing,
                input_video_seconds=float(owner.get("input_video_seconds") or 0),
                has_video_reference=bool(owner.get("has_video_reference")),
                input_image_count=int(owner.get("input_image_count") or 0),
            )
        if billing_type == "image":
            img_count = int(owner.get("image_count") or 1)
            in_imgs = int(owner.get("input_image_count") or 0)
            if pricing.get("billing_unit") == "token":
                from services.billing.pricing import compute_image_token_cost
                clarity_upper = str(owner.get("clarity") or "").upper()
                approx_out = (4096 if clarity_upper == "4K" else 2048 if clarity_upper == "2K" else 1290) * img_count
                return compute_image_token_cost({"output_tokens": approx_out}, pricing) + compute_input_image_cost(in_imgs, pricing)
            return compute_image_cost(
                img_count, owner.get("clarity"), pricing,
            ) + compute_input_image_cost(in_imgs, pricing)
        if billing_type in {"audio_enhancement", "drama_dubbing"}:
            secs = float(owner.get("duration_seconds") or _owner_seconds(owner) or 0)
            return compute_seed_audio_cost(secs, pricing, expected_type=billing_type) if secs > 0 else Decimal("0")
    except (TypeError, ValueError):
        return Decimal("0")
    return Decimal("0")


async def begin_platform_call(config, *, billing_type, task_id=None, video_id=None, message_id=None, request_key=None, attribution=None, task_type=None):
    task = await AiTask.get_or_none(id=task_id) if task_id else None
    if video_id is not None:
        from models.video import Video
        owner = (await Video.get(id=video_id)).metadata
    else:
        owner = task.request_params if task else attribution or {}
    estimated = estimate_platform_cost(config, billing_type, owner)
    initial_usage = {"estimated_cost": str(estimated)} if estimated > 0 else {}
    async with in_transaction() as db:
        # 幂等重试必须先查已有调用：那条记录已经在途并计入 pending，
        # 再按 reserve 校验一次会把重试自己拦掉。
        if request_key:
            existing = await StudioCall.get_or_none(request_key=request_key).using_db(db)
            if existing is not None:
                return existing
        # 预检与落库放进同一个写事务并在 ensure_solvent 内对 Team 行加锁（SELECT ... FOR UPDATE），
        # 保证 PostgreSQL 与 SQLite 下并发批量提交严格串行，且 cost 保持为 0 不污染已入账成本看板。
        await ensure_solvent(owner.get("team_id"), owner.get("user_id"), reserve=estimated, db=db)
        record = await ModelUsageRecord.create(using_db=db,
            novel_id=owner.get("novel_id", 0), task_type=task.task_type if task else task_type or (4 if billing_type == "video" else 2),
            billing_type=billing_type, ai_task_id=task.id if task else None, video_id=video_id,
            model_config_id=config.id, model_name=config.name, model=config.model,
            cost_source="platform_key", status=2, settlement_status="pending",
            usage=initial_usage,
            team_id=owner.get("team_id"), user_id=owner.get("user_id"))
        from services.billing.pricing import _discount

        is_synced_passthrough = (
            getattr(config, "scope", None) == "studio_platform"
            and not bool(getattr(config, "local_pricing_override", False))
            and getattr(config, "platform_pricing", None) is not None
        )
        frozen_multiplier = _discount(config.pricing) if is_synced_passthrough else Decimal("1")
        return await StudioCall.create(using_db=db, request_key=request_key or uuid4(), usage_record_id=record.id,
            message_id=message_id, model_config_id=config.id, base_url=config.base_url.rstrip("/"),
            billing_mode="platform_sync" if is_synced_passthrough else "team",
            multiplier=frozen_multiplier, local_pricing=config.pricing or {},
            next_check_at=datetime.now(timezone.utc) + timedelta(seconds=30))


async def capture_platform_response(row, response):
    await ModelUsageRecord.filter(id=row.usage_record_id, billing_type="image").update(
        duration_seconds=max(0, (datetime.now(timezone.utc) - row.created_at).total_seconds()))
    value = response.headers.get("X-Cat-Request-Id") or response.headers.get("X-Novelvids-Request-Id")
    if value:
        try:
            request_id = UUID(value)
        except ValueError:
            return None
        await StudioCall.filter(id=row.id).update(platform_request_id=request_id)
        return request_id
    if response.headers.get("X-Request-Id"):
        # Provider trace (or legacy unlabelled receipt): reconcile using our original request key.
        return None
    if response.status_code in {400, 401, 402, 403, 404, 413, 415, 422, 429}:
        await reject_unaccepted_call(row)
    return None


async def reject_unaccepted_call(row: StudioCall) -> None:
    """Release only a pending reservation with no confirmed platform receipt."""
    async with in_transaction() as db:
        rejected = await StudioCall.filter(id=row.id, state="pending", platform_request_id=None).using_db(db).update(state="rejected")
        if rejected:
            await ModelUsageRecord.filter(id=row.usage_record_id).using_db(db).update(
                cost=0, platform_cost=0, local_charge=0, settlement_status="settled", status=4)


async def begin_platform_image(base_url, model, api_key, *, group_id=None, config_id=None):
    from services.ai_task_executor import current_task_id
    task_id = current_task_id.get()
    if task_id is None or settings.DEPLOYMENT_ROLE != "studio":
        return None
    config = None
    if config_id:
        config = await AiModelConfig.get_or_none(id=config_id, api_protocol="novelvids")
    if config is None:
        filters = dict(base_url=base_url, model=model, api_protocol="novelvids")
        if group_id is not None:
            filters["group_id"] = group_id
        candidates = await AiModelConfig.filter(**filters)
        config = next((row for row in candidates if row.api_key == api_key), None)
    if config is None:
        candidates = await AiModelConfig.filter(base_url=base_url, model=model, api_protocol="novelvids")
        config = next((row for row in candidates if row.api_key == api_key), None)
    if config is None:
        raise ValueError("Platform image model configuration is unavailable")
    return await begin_platform_call(config, billing_type="image", task_id=task_id)


def platform_text_client(config):
    from services.remake.capacity_transport import PlatformCapacityTransport
    async def before_request(request):
        if getattr(config, "group_id", None):
            request.headers["X-Cat-Group-Id"] = str(config.group_id)
        if request.method != "POST" or not request.url.path.endswith(("/chat/completions", "/responses")):
            return
        active = active_model_call.get()
        if active is None:
            raise ValueError("Platform text requests require an attributed call")
        message, call = active
        row = await begin_platform_call(config, billing_type="text", task_id=message.task_id, message_id=message.id)
        request.headers["Idempotency-Key"] = str(row.request_key)
        request.extensions["studio_call_id"] = row.id
        call["studio_call_id"] = row.id

    async def after_response(response):
        row_id = response.request.extensions.get("studio_call_id")
        if row_id is None:
            return
        request_id = await capture_platform_response(await StudioCall.get(id=row_id), response)
        active = active_model_call.get()
        if active and response.status_code == 402:
            active[1]["platform_balance_insufficient"] = True
        if request_id and active:
            active[1]["platform_request_id"] = str(request_id)

    return AsyncClient(timeout=None, follow_redirects=False, trust_env=False, transport=PlatformCapacityTransport(trust_env=False),
        event_hooks={"request": [before_request], "response": [after_response]})


async def waive_failed_usage_record(
    record_id: int,
    *,
    status: int = 4,
    duration_seconds: float | None = None,
    usage: dict | None = None,
) -> None:
    """将失败或取消的计费记录置为 0 元；若上游平台回执已实际扣费（platform_cost > 0），保留已入账扣费以防止成本倒挂。"""
    from services.balance import refund_usage_charge

    async with in_transaction() as db:
        ledger = await ModelUsageRecord.filter(id=record_id).using_db(db).select_for_update().first()
        if ledger is None:
            return
        ledger.status = status
        update_fields = ["status", "updated_at"]
        if duration_seconds is not None:
            ledger.duration_seconds = duration_seconds
            update_fields.append("duration_seconds")
        if usage is not None and ledger.settlement_status in {"pending", "review"}:
            ledger.usage = usage
            update_fields.append("usage")
        platform_billed = (
            ledger.settlement_status == "settled"
            and ledger.platform_cost is not None
            and ledger.platform_cost > 0
        )
        if not platform_billed:
            ledger.cost = Decimal("0")
            update_fields.append("cost")
            if ledger.local_charge is not None:
                ledger.local_charge = Decimal("0")
                update_fields.append("local_charge")
        await ledger.save(using_db=db, update_fields=update_fields)
        if not platform_billed:
            await refund_usage_charge(ledger.id, user_id=ledger.user_id, db=db)


async def finish_model_call(call, *, completed, usage, duration):
    row_id = call.get("studio_call_id")
    if row_id is None:
        return
    row = await StudioCall.get(id=row_id)
    measured = {**(usage or {}), "requests": 1, "cache_usage_reported": call.get("cache_usage_reported", False)}
    if call.get("phase") == "summary":
        measured.update(summary_requests=1, summary_input_tokens=measured.get("input_tokens", 0),
            summary_output_tokens=measured.get("output_tokens", 0))
    if not completed:
        await waive_failed_usage_record(
            row.usage_record_id, status=4, duration_seconds=duration, usage=measured
        )
    else:
        await ModelUsageRecord.filter(id=row.usage_record_id).update(status=3, duration_seconds=duration)
        await ModelUsageRecord.filter(id=row.usage_record_id, settlement_status__in=["pending", "review"]).update(usage=measured)
    await StudioCall.filter(id=row.id, state="pending").update(next_check_at=datetime.now(timezone.utc))


async def settle_platform_call(row_id: int, receipt: PlatformReceiptOut) -> None:
    async with in_transaction() as db:
        query = StudioCall.filter(id=row_id).using_db(db)
        await query.update(state=F("state"))
        row = await query.get()
        if row.state in {"settled", "rejected"}:
            return
        if receipt.id != row.platform_request_id:
            raise ValueError("Settlement request does not match the saved platform request")
        ledger = await ModelUsageRecord.filter(id=row.usage_record_id).using_db(db).select_for_update().get()
        if ledger.model.startswith("nv-") and receipt.model != ledger.model:
            raise ValueError("Settlement model does not match the saved platform model")
        status = receipt.settlement.status
        if status not in {"settled", "not_charged"}:
            await ModelUsageRecord.filter(id=ledger.id).using_db(db).update(
                settlement_status="review" if status == "review" else "pending")
            return
        amount = Decimal(0) if status == "not_charged" else receipt.settlement.amount
        if amount is None or receipt.settlement.currency != "CNY":
            raise ValueError("Platform receipt has no supported settled amount")
        receipt_failed = getattr(receipt, "status", None) in {
            "failed",
            "cancelled",
            "rejected",
            "waived",
        }
        # 只要上游平台实际已扣费（status == "settled" 且 amount > 0 且平台回执未标记失败），
        # 即便本地后续解析/业务任务标为 status 4/5，也必须按平台账单入账扣费，严禁成本倒挂。
        upstream_charged = status == "settled" and amount > 0 and not receipt_failed
        is_failed = receipt_failed or (ledger.status in {4, 5} and not upstream_charged)
        pricing = row.local_pricing
        local_cost = Decimal(0)
        if status == "settled" and not is_failed:
            usage = receipt.usage or {}
            if row.billing_mode == "platform_sync":
                effective_multiplier = row.multiplier if row.multiplier and row.multiplier > 0 else Decimal("1")
                local_cost = (amount * effective_multiplier).quantize(
                    Decimal("0.000001"), rounding=ROUND_HALF_UP
                )
            elif pricing is None:
                # In-flight calls keep the charging rule captured before the switch.
                if row.billing_mode == "team":
                    local_cost = (amount * row.multiplier).quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)
            elif ledger.billing_type == "text":
                local_cost = compute_text_cost(usage, pricing)
            elif ledger.billing_type == "image" and pricing.get("billing_unit") == "token":
                from services.billing.pricing import compute_image_token_cost
                local_cost = compute_image_token_cost(usage, pricing) + compute_input_image_cost(usage.get("input_image_count", 0), pricing)
            elif ledger.billing_type == "image" and pricing.get("billing_unit") == "pixel_tier":
                try:
                    local_cost = pixel_receipt_cost(usage, pricing)
                except ValueError:
                    await ModelUsageRecord.filter(id=ledger.id).using_db(db).update(
                        settlement_status="review", platform_cost=amount)
                    return
            elif ledger.billing_type == "image":
                local_cost = compute_image_cost(usage.get("image_count", 0), usage.get("clarity"), pricing)
                local_cost += compute_input_image_cost(usage.get("input_image_count", 0), pricing)
            elif ledger.billing_type == "video":
                local_cost = compute_video_cost(usage.get("seconds", 0), usage.get("resolution"), pricing,
                    usage.get("input_video_seconds", 0), usage.get("has_video_reference", False), usage.get("input_image_count", 0))
            elif ledger.billing_type == "voice_design":
                local_cost = compute_voice_design_cost(usage["seconds"], pricing)
            elif ledger.billing_type in {"remove_watermark", "remove_subtitles"}:
                local_cost = compute_erasure_cost(usage["seconds"], pricing, expected_type=ledger.billing_type)
            elif ledger.billing_type in {"audio_enhancement", "drama_dubbing"}:
                raw_ms = usage.get("duration_ms") or usage.get("final_duration_ms")
                secs = (float(raw_ms) / 1000.0) if raw_ms is not None else float(usage.get("seconds") or 0)
                local_cost = compute_seed_audio_cost(secs, pricing, expected_type=ledger.billing_type) if secs > 0 else Decimal(0)
            elif ledger.billing_type == "media_processing":
                from services.video_enhancement.contract import enhancement_cost
                local_cost = enhancement_cost(usage.get("seconds"), usage.get("short_side"), usage.get("fps"), pricing)
        charge = Decimal(0) if is_failed else (local_cost if ledger.team_id is not None else Decimal(0))
        if charge:
            from services.balance import consume, accumulate_member_cost
            await consume(ledger.team_id, charge, usage_record_id=ledger.id, strict=True)
            await accumulate_member_cost(ledger.team_id, ledger.user_id, charge, strict=True)
        ledger.cost = Decimal(0) if is_failed else (amount if pricing is None else local_cost)
        ledger.platform_cost = amount
        ledger.local_charge = charge
        ledger.pricing_snapshot = receipt.pricing if pricing is None else pricing
        ledger.currency = receipt.settlement.currency
        ledger.settlement_status = "settled"
        merged_usage = {**ledger.usage, **(receipt.usage or {}), "platform_request_id": str(receipt.id)}
        if getattr(receipt, "error", None) and not merged_usage.get("error_message"):
            from services.platform.call_errors import platform_error_text
            err_text = (
                receipt.error.strip()
                if isinstance(receipt.error, str)
                else platform_error_text({"error": receipt.error})
            )
            if err_text and err_text != "上游未提供具体错误原因。":
                merged_usage["error_message"] = err_text[:1000]
        ledger.usage = merged_usage
        update_fields = [
            "cost", "platform_cost", "local_charge", "pricing_snapshot",
            "currency", "settlement_status", "usage", "updated_at",
        ]
        if receipt_failed or status == "not_charged":
            if ledger.status not in {4, 5}:
                ledger.status = 4
                update_fields.append("status")
        elif ledger.status in {1, 2, 6} and getattr(receipt, "status", None) in {"completed", "succeeded"}:
            ledger.status = 3
            update_fields.append("status")
        if ledger.duration_seconds is None and row.created_at is not None:
            created_utc = _as_utc(row.created_at)
            if created_utc is not None:
                ledger.duration_seconds = round(max(0.0, (datetime.now(timezone.utc) - created_utc).total_seconds()), 3)
                update_fields.append("duration_seconds")
        await ledger.save(using_db=db, update_fields=update_fields)
        if not is_failed and status == "settled" and ledger.ai_task_id is not None:
            if ledger.billing_type == "drama_dubbing":
                from models.drama_dubbing import DramaDubbingTask
                await DramaDubbingTask.filter(ai_task_id=ledger.ai_task_id).using_db(db).update(actual_cost=ledger.cost)
            elif ledger.billing_type in {"remove_watermark", "remove_subtitles", "media_processing", "audio_enhancement"}:
                from models.video_erasure import VideoErasureTask
                await VideoErasureTask.filter(ai_task_id=ledger.ai_task_id).using_db(db).update(actual_cost=ledger.cost)
        await query.update(state="settled" if status == "settled" else "rejected")


async def _claim_due_call(row_id: int, now: datetime) -> StudioCall | None:
    async with in_transaction() as db:
        locked = await StudioCall.filter(id=row_id, state="pending").using_db(db).select_for_update().first()
        if locked is None:
            return None
        due_at = _as_utc(locked.next_check_at)
        if due_at is not None and due_at > now:
            return None
        await StudioCall.filter(id=row_id, state="pending").using_db(db).update(next_check_at=now + timedelta(seconds=30))
        return locked


async def _resolve_platform_api_key(row: StudioCall) -> str | None:
    config = await AiModelConfig.get_or_none(id=row.model_config_id)
    if config is not None and config.base_url.rstrip("/") == row.base_url and config.api_key:
        return config.api_key
    from fastapi import HTTPException
    from models.config import StudioPlatformConnection
    from services.studio_platform import platform_base_url
    try:
        connected_base = platform_base_url().rstrip("/")
    except HTTPException:
        connected_base = ""
    if connected_base and row.base_url == connected_base:
        conn = await StudioPlatformConnection.get_or_none(id=1)
        key = conn.api_key if conn and conn.api_key else settings.STUDIO_PLATFORM_API_KEY
        if key:
            return key
    siblings = await AiModelConfig.filter(api_protocol="novelvids").order_by("-is_active", "-id")
    match = next((item for item in siblings if item.base_url.rstrip("/") == row.base_url and item.api_key), None)
    return match.api_key if match is not None else None


async def _reject_expired_orphan_404(row: StudioCall, now: datetime) -> bool:
    if row.platform_request_id is not None:
        return False
    created_at = _as_utc(row.created_at)
    if created_at is None or now - created_at < ORPHAN_404_GRACE:
        return False
    ledger = await ModelUsageRecord.get_or_none(id=row.usage_record_id)
    if ledger is None:
        return False
    stale_unacknowledged = now - created_at >= timedelta(hours=1)
    if ledger.status != 4 and not stale_unacknowledged:
        return False
    async with in_transaction() as db:
        rejected = await StudioCall.filter(id=row.id, state="pending", platform_request_id=None).using_db(db).update(state="rejected")
        if rejected:
            await ModelUsageRecord.filter(id=row.usage_record_id).using_db(db).update(
                cost=0, platform_cost=0, local_charge=0, settlement_status="settled", status=4,
            )
    return True


async def reconcile_platform_calls() -> None:
    now = datetime.now(timezone.utc)
    # 时间判断放在 Python 里统一按 UTC 比较：避免 SQLite 下 Tortoise 按东八区写出的
    # '+08:00' 文本与 UTC '+00:00' 参数做字典序比较时把新记录延后 8 小时才首次对账。
    pending_rows = await StudioCall.filter(state="pending")
    due = sorted(
        (row for row in pending_rows if row.next_check_at is None or _as_utc(row.next_check_at) <= now),
        key=lambda r: (_as_utc(r.next_check_at) or datetime.min.replace(tzinfo=timezone.utc), r.id),
    )[:50]
    if not due:
        return
    async with AsyncClient(timeout=15, follow_redirects=False, trust_env=False) as client:
        for candidate in due:
            row = await _claim_due_call(candidate.id, now)
            if row is None:
                continue
            api_key = await _resolve_platform_api_key(row)
            if not api_key:
                await ModelUsageRecord.filter(id=row.usage_record_id, settlement_status="pending").update(settlement_status="review")
                continue
            path = f"/requests/{row.platform_request_id}" if row.platform_request_id else f"/requests?request_key={quote(str(row.request_key), safe='')}"
            try:
                response = await client.get(row.base_url + path, headers={"Authorization": f"Bearer {api_key}"})
                if response.status_code == 404 and await _reject_expired_orphan_404(row, now):
                    continue
                response.raise_for_status()
                receipt = PlatformReceiptOut.model_validate(response.json())
                if row.platform_request_id is None:
                    await StudioCall.filter(id=row.id, platform_request_id=None).update(platform_request_id=receipt.id)
                await settle_platform_call(row.id, receipt)
            except (httpx.HTTPError, ValueError):
                await ModelUsageRecord.filter(id=row.usage_record_id, settlement_status="pending").update(settlement_status="review")
                logger.warning("Platform receipt reconciliation pending call_id=%s", row.id)


async def settle_periodically() -> None:
    while True:
        try:
            await reconcile_platform_calls()
        except asyncio.CancelledError:
            raise
        except Exception as error:
            logger.warning("Platform receipt cycle failed type=%s", type(error).__name__)
        await asyncio.sleep(5)
