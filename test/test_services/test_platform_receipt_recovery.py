"""平台回执结算：历史时区偏移的行也要能被结算，且不能无限期挂起。"""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import httpx
import pytest

from auth.models import BalanceTransaction, Team, TeamMember, User
from models.ai_task import AiTask
from models.config import AiModelConfig
from models.novel import Novel
from models.studio_call import StudioCall
from models.usage_record import ModelUsageRecord
from services.billing.platform import _is_due, reconcile_platform_calls

CST = timezone(timedelta(hours=8))


async def _platform_call(*, next_check_at, created_at=None):
    team = await Team.create(name="回执结算", balance=10)
    user = await User.create(username="receipt-" + uuid4().hex)
    await TeamMember.create(team=team, user=user, role="creator")
    novel = await Novel.create(name="回执项目", team_id=team.id)
    config = await AiModelConfig.create(name="远程图片", task_type=2, model="nv-51",
        api_protocol="novelvids", api_key="nv_test", base_url="https://platform.example/v1",
        image_model_type="gpt_image_2", pricing={"type": "image", "prices": {"1K": .3}})
    owner = {"novel_id": novel.id, "team_id": team.id, "user_id": user.id, "model_config_id": config.id}
    task = await AiTask.create(task_type=2, status=2, request_params=owner)
    record = await ModelUsageRecord.create(novel_id=novel.id, task_type=2, billing_type="image",
        ai_task_id=task.id, model_config_id=config.id, model="nv-51", model_name=config.name,
        cost_source="platform_key", status=2, settlement_status="pending", cost=0,
        team_id=team.id, user_id=user.id)
    call = await StudioCall.create(request_key=uuid4(), usage_record_id=record.id,
        model_config_id=config.id, base_url="https://platform.example/v1", billing_mode="team",
        multiplier=1, local_pricing={"type": "image", "prices": {"1K": .3}}, next_check_at=next_check_at)
    if created_at is not None:
        await StudioCall.filter(id=call.id).update(created_at=created_at)
    return team, user, record, call


def _receipt(json_body=None):
    body = json_body or {"id": str(uuid4()), "model": "nv-51", "status": "completed",
        "usage": {"image_count": 1, "clarity": "1K"},
        "settlement": {"status": "settled", "amount": "0.20", "currency": "CNY"}, "pricing": {}}
    original = httpx.AsyncClient
    return lambda **kwargs: original(**{k: v for k, v in kwargs.items() if k != "transport"},
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json=body)))


@pytest.mark.parametrize("value", [
    datetime(2026, 12, 7, 15, 46, tzinfo=CST),
    datetime(2026, 12, 7, 7, 46, tzinfo=timezone.utc),
    datetime(2026, 12, 7, 7, 46),
    None,
])
def test_due_row_regardless_of_stored_offset(value):
    # 09:30 UTC 之后，上面三种表示都已经到期
    assert _is_due(type("Row", (), {"next_check_at": value})(), datetime(2026, 12, 7, 9, 30, tzinfo=timezone.utc))


@pytest.mark.asyncio
async def test_receipt_settles_a_call_whose_next_check_still_carries_local_offset(monkeypatch):
    """历史行存的是 +08:00：SQL 里按字符串比较会永远取不到，必须仍然结算。"""
    due = (datetime.now(timezone.utc) - timedelta(seconds=1)).astimezone(CST)
    team, user, record, call = await _platform_call(next_check_at=due)
    # 复现历史存储格式：这一列确实带着 +08:00 偏移
    from tortoise import connections
    stored = await connections.get("default").execute_query_dict(
        "select next_check_at from studio_calls where id = ?", [call.id])
    assert stored[0]["next_check_at"].endswith("+08:00")
    monkeypatch.setattr("services.billing.platform.AsyncClient", _receipt())

    await reconcile_platform_calls()

    await record.refresh_from_db()
    await team.refresh_from_db()
    assert record.settlement_status == "settled"
    assert record.local_charge == Decimal("0.30")
    assert record.platform_cost == Decimal("0.20")
    assert team.balance == Decimal("9.70")
    assert await BalanceTransaction.filter(usage_record_id=record.id, type="consume").count() == 1
    assert (await StudioCall.get(id=call.id)).state == "settled"


@pytest.mark.asyncio
async def test_platform_asr_without_a_receipt_is_charged_to_the_team(monkeypatch):
    """ASR 走平台渠道却没有回执：必须按本地定价扣团队余额，不能记成 team_key 白送。"""
    from services.billing.recorder import _consume_team_balance, billing_recorder

    team = await Team.create(name="语音计费", balance=10)
    user = await User.create(username="asr-" + uuid4().hex)
    await TeamMember.create(team=team, user=user, role="creator")
    novel = await Novel.create(name="语音项目", team_id=team.id)
    config = await AiModelConfig.create(name="远程语音识别", task_type=9, model="nv-28",
        api_protocol="novelvids", api_key="nv_test", base_url="https://platform.example/v1",
        pricing={"type": "asr", "price_per_minute": 1.2})

    record = await billing_recorder.record_asr(novel_id=novel.id, seconds=60, model_config_id=config.id,
        config_snapshot=config, team_id=team.id, user_id=user.id)
    await _consume_team_balance(record, team.id, user.id)

    await record.refresh_from_db()
    await team.refresh_from_db()
    assert record.cost_source == "balance"
    assert record.cost == Decimal("1.200000")
    assert team.balance == Decimal("8.80")
    assert (await TeamMember.get(team_id=team.id, user_id=user.id)).total_cost == Decimal("1.200000")


@pytest.mark.asyncio
async def test_stale_pending_call_goes_to_review_instead_of_hanging_forever(monkeypatch):
    team, user, record, call = await _platform_call(
        next_check_at=datetime.now(timezone.utc), created_at=datetime.now(timezone.utc) - timedelta(hours=25))
    monkeypatch.setattr("services.billing.platform.AsyncClient", _receipt())

    await reconcile_platform_calls()

    await record.refresh_from_db()
    assert record.settlement_status == "review"
    assert (await StudioCall.get(id=call.id)).state == "review"
