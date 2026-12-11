"""余额预检：available = balance − 在途预估，避免并发提交把余额跑穿。"""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi import HTTPException

from auth.models import Team
from models.usage_record import ModelUsageRecord
from services.balance import ensure_solvent, pending_amount
from services.billing.platform import estimate_platform_cost


async def _team(balance: str = "10") -> Team:
    return await Team.create(name=f"solvent-{uuid4().hex[:8]}",
                             balance=Decimal(balance), status=1)


async def _pending(team_id: int, cost: str = "2.8", settlement: str = "pending",
                   hours_ago: float = 0) -> ModelUsageRecord:
    record = await ModelUsageRecord.create(
        novel_id=0, task_type=4, billing_type="video", model_config_id=None,
        model_name="test", model="nv-test", cost_source="platform_key",
        status=2, settlement_status=settlement, cost=Decimal(cost), team_id=team_id)
    if hours_ago:
        await ModelUsageRecord.filter(id=record.id).update(
            created_at=datetime.now(timezone.utc) - timedelta(hours=hours_ago))
    return record


async def _cleanup(team: Team) -> None:
    await ModelUsageRecord.filter(team_id=team.id).delete()
    await Team.filter(id=team.id).delete()


async def test_pending_amount_sums_unsettled_records_and_ignores_settled():
    team = await _team()
    try:
        await _pending(team.id, "2.8", "pending")
        await _pending(team.id, "1.2", "review")
        await _pending(team.id, "9.9", "settled")
        assert await pending_amount(team.id) == Decimal("4.000000")
    finally:
        await _cleanup(team)


async def test_pending_amount_ignores_records_older_than_window():
    team = await _team()
    try:
        await _pending(team.id, "2.8", "pending")
        await _pending(team.id, "5.0", "pending", hours_ago=48)
        # 超过窗口的记录不该继续冻结额度，否则服务重启会把余额永久占住。
        assert await pending_amount(team.id) == Decimal("2.800000")
    finally:
        await _cleanup(team)


async def test_ensure_solvent_blocks_when_pending_leaves_no_room():
    team = await _team("6.8")
    try:
        await _pending(team.id, "2.8")
        await _pending(team.id, "2.8")
        with pytest.raises(HTTPException) as exc:
            await ensure_solvent(team.id, None, reserve=Decimal("2.8"))
        assert exc.value.status_code == 402
        # 提示里要带上在途金额，否则用户看到「余额 6.8」会以为是 bug。
        assert "5.6" in str(exc.value.detail)
    finally:
        await _cleanup(team)


async def test_ensure_solvent_allows_when_available_covers_reserve():
    team = await _team("10")
    try:
        await _pending(team.id, "2.8")
        await ensure_solvent(team.id, None, reserve=Decimal("2.8"))
    finally:
        await _cleanup(team)


async def test_ensure_solvent_rejects_single_request_beyond_balance():
    team = await _team("1")
    try:
        with pytest.raises(HTTPException) as exc:
            await ensure_solvent(team.id, None, reserve=Decimal("2.8"))
        assert exc.value.status_code == 402
    finally:
        await _cleanup(team)


def test_estimate_video_cost_matches_second_billing():
    class Config:
        pricing = {"type": "video", "billing_unit": "second", "discount": 1,
                   "prices": {"720p": 0.2}, "video_reference_prices": {"720p": 0.2}}

    owner = {"duration": 14, "resolution": "720p", "input_image_count": 0}
    assert estimate_platform_cost(Config(), "video", owner) == Decimal("2.800000")


def test_estimate_falls_back_to_video_request_and_skips_text():
    class Config:
        pricing = {"type": "video", "billing_unit": "second", "discount": 1,
                   "prices": {"768p": 0.04}, "video_reference_prices": {"768p": 0.04}}

    owner = {"video_request": {"duration": 8, "resolution": "768p"}}
    assert estimate_platform_cost(Config(), "video", owner) == Decimal("0.320000")
    # 文本按 token 计费，提交时估不准，宁可估 0 也不误伤高频调用。
    assert estimate_platform_cost(Config(), "text", owner) == Decimal("0")
