"""余额预检与在途占用：available = balance − 在途预估，且预估值隔离在 usage.estimated_cost 不污染已入账账本。"""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi import HTTPException

from auth.models import Team, TeamMember, User
from config import settings
from models.config import AiModelConfig
from models.novel import Novel
from models.studio_call import StudioCall
from models.usage_record import ModelUsageRecord
from services.balance import ensure_solvent, pending_amount
from services.billing.aggregation import project_costs, summary as usage_summary
from services.billing.platform import begin_platform_call, estimate_platform_cost


@pytest.fixture(autouse=True)
def _enable_auth(monkeypatch):
    monkeypatch.setattr(settings, "AUTH_ENABLED", True)


async def _team(balance: str = "10") -> Team:
    return await Team.create(
        name=f"solvent-{uuid4().hex[:8]}",
        balance=Decimal(balance),
        status=1,
    )


async def _pending(
    team_id: int,
    estimated: str = "2.8",
    settlement: str = "pending",
    hours_ago: float = 0,
    user_id: int | None = None,
    novel_id: int = 0,
) -> ModelUsageRecord:
    settled_cost = Decimal(estimated) if settlement == "settled" else Decimal("0")
    usage = {"estimated_cost": estimated} if estimated else {}
    record = await ModelUsageRecord.create(
        novel_id=novel_id,
        task_type=4,
        billing_type="video",
        model_config_id=None,
        model_name="test",
        model="nv-test",
        cost_source="platform_key",
        status=2,
        settlement_status=settlement,
        cost=settled_cost,
        usage=usage,
        team_id=team_id,
        user_id=user_id,
    )
    if hours_ago:
        await ModelUsageRecord.filter(id=record.id).update(
            created_at=datetime.now(timezone.utc) - timedelta(hours=hours_ago)
        )
    return record


async def _cleanup(team: Team) -> None:
    record_ids = await ModelUsageRecord.filter(team_id=team.id).values_list("id", flat=True)
    if record_ids:
        await StudioCall.filter(usage_record_id__in=record_ids).delete()
    await ModelUsageRecord.filter(team_id=team.id).delete()
    await TeamMember.filter(team_id=team.id).delete()
    await Team.filter(id=team.id).delete()


async def test_pending_amount_sums_unsettled_estimates_and_ignores_settled():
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


async def test_member_cost_limit_includes_member_pending_and_reserve():
    team = await _team("100")
    user = await User.create(username=f"member-{uuid4().hex[:8]}", password_hash="x", status=1)
    try:
        await TeamMember.create(
            team=team,
            user=user,
            role="creator",
            total_cost=Decimal("5.0"),
            cost_limit=Decimal("10.0"),
        )
        await _pending(team.id, "3.0", "pending", user_id=user.id)
        await ensure_solvent(team.id, user.id, reserve=Decimal("2.0"))
        with pytest.raises(HTTPException) as exc:
            await ensure_solvent(team.id, user.id, reserve=Decimal("2.5"))
        assert exc.value.status_code == 402
    finally:
        await _cleanup(team)
        await User.filter(id=user.id).delete()


async def test_begin_platform_call_isolates_estimate_from_settled_cost_ledger_and_supports_idempotent_retry():
    team = await _team("3.0")
    novel = await Novel.create(name=f"ledger-{uuid4().hex[:6]}", team_id=team.id)
    cfg = await AiModelConfig.create(
        task_type=4,
        name="Platform Video",
        model="nv-video-pro",
        base_url="https://platform.example.invalid/v1",
        api_key="nv_secret",
        api_protocol="novelvids",
        is_active=True,
        pricing={
            "type": "video",
            "billing_unit": "second",
            "discount": 1,
            "prices": {"720p": 0.2},
            "video_reference_prices": {"720p": 0.2},
        },
    )
    req_key = uuid4()
    try:
        call = await begin_platform_call(
            cfg,
            billing_type="video",
            request_key=req_key,
            attribution={
                "novel_id": novel.id,
                "team_id": team.id,
                "duration": 14,
                "resolution": "720p",
            },
        )
        ledger = await ModelUsageRecord.get(id=call.usage_record_id)
        # Settled cost column stays 0 until real receipt arrives so dashboards never show fake spend on 500/timeout.
        assert ledger.cost == Decimal("0")
        assert ledger.usage.get("estimated_cost") == "2.800000"
        assert await pending_amount(team.id) == Decimal("2.800000")

        summary = await usage_summary(team_id=team.id)
        assert summary["total_cost"] == 0
        assert summary["pending_records"] == 1
        proj = await project_costs(1, 20, team_id=team.id)
        assert proj["items"][0]["total_cost"] == 0
        assert proj["items"][0]["pending_records"] == 1

        # Idempotent retry with same request_key succeeds even though remaining balance (0.2) < 2.8.
        retried = await begin_platform_call(
            cfg,
            billing_type="video",
            request_key=req_key,
            attribution={"novel_id": novel.id, "team_id": team.id, "duration": 14, "resolution": "720p"},
        )
        assert retried.id == call.id

        # Second distinct submission requiring 2.8 is blocked because only 0.2 remains available.
        with pytest.raises(HTTPException) as exc:
            await begin_platform_call(
                cfg,
                billing_type="video",
                request_key=uuid4(),
                attribution={"novel_id": novel.id, "team_id": team.id, "duration": 14, "resolution": "720p"},
            )
        assert exc.value.status_code == 402
    finally:
        await _cleanup(team)
        await AiModelConfig.filter(id=cfg.id).delete()
        await Novel.filter(id=novel.id).delete()


def test_estimate_video_cost_matches_second_billing():
    class Config:
        pricing = {
            "type": "video",
            "billing_unit": "second",
            "discount": 1,
            "prices": {"720p": 0.2},
            "video_reference_prices": {"720p": 0.2},
        }

    owner = {"duration": 14, "resolution": "720p", "input_image_count": 0}
    assert estimate_platform_cost(Config(), "video", owner) == Decimal("2.800000")


def test_estimate_falls_back_to_video_request_and_skips_text():
    class Config:
        pricing = {
            "type": "video",
            "billing_unit": "second",
            "discount": 1,
            "prices": {"768p": 0.04},
            "video_reference_prices": {"768p": 0.04},
        }

    owner = {"video_request": {"duration": 8, "resolution": "768p"}}
    assert estimate_platform_cost(Config(), "video", owner) == Decimal("0.320000")
    assert estimate_platform_cost(Config(), "text", owner) == Decimal("0")
