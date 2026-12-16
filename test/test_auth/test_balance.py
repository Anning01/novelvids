"""团队余额测试：充值、消费扣减、透支、欠费拦截、流水归属。

仅在 AUTH_ENABLED=true 时运行。
"""

from decimal import Decimal

import pytest
from fastapi import HTTPException
from httpx import AsyncClient

from test.test_auth import issue_test_session
from auth.models import BalanceTransaction, Team, TeamMember, User
from config import settings
from models.novel import Novel
from models.usage_record import ModelUsageRecord
from services import balance
from services.ai_task_executor import ai_task_executor
from services.billing.recorder import record_ai_task_usage
from utils.enums import AiTaskTypeEnum, TeamRoleEnum

pytestmark = pytest.mark.skipif(
    not settings.AUTH_ENABLED, reason="AUTH_ENABLED=false 时余额功能未启用"
)

PASSWORD = "password123"


async def _create_user(username: str, *, super_admin: bool = False) -> User:
    return await User.create(
        username=username,
        nickname=username,
        is_super_admin=super_admin,
    )


async def _login(client: AsyncClient, username: str) -> str:
    return await issue_test_session(username)


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


# ---------------------------------------------------------------- 服务层


@pytest.mark.asyncio
async def test_top_up_records_transaction():
    team = await Team.create(name="充值队")
    result = await balance.top_up(team.id, Decimal("100"), operator_user_id=1, note="首充")
    assert result == Decimal("100.000000")

    transactions = await BalanceTransaction.filter(team=team).all()
    assert len(transactions) == 1
    assert transactions[0].type == "topup"
    assert transactions[0].change_amount == Decimal("100.000000")
    assert transactions[0].balance_after == Decimal("100.000000")
    assert transactions[0].operator_user_id == 1


@pytest.mark.asyncio
async def test_top_up_rejects_non_positive():
    team = await Team.create(name="负数队")
    with pytest.raises(HTTPException) as exc:
        await balance.top_up(team.id, Decimal("-5"))
    assert exc.value.status_code == 400


@pytest.mark.asyncio
async def test_consume_deducts_and_allows_overdraft():
    team = await Team.create(name="透支队")
    await balance.top_up(team.id, Decimal("10"))

    result = await balance.consume(team.id, Decimal("4.5"), usage_record_id=None)
    assert result == Decimal("5.500000")

    # 透支：扣减后为负也允许（D3）
    overdraft = await balance.consume(team.id, Decimal("20"), usage_record_id=None)
    assert overdraft == Decimal("-14.500000")

    transactions = await BalanceTransaction.filter(team=team, type="consume").all()
    assert len(transactions) == 2
    assert transactions[1].balance_after == Decimal("-14.500000")


@pytest.mark.asyncio
async def test_ensure_solvent_blocks_insolvent_team():
    team = await Team.create(name="欠费队")
    with pytest.raises(HTTPException) as exc:
        await balance.ensure_solvent(team.id)
    assert exc.value.status_code == 402

    await balance.top_up(team.id, Decimal("1"))
    await balance.ensure_solvent(team.id)  # 不抛异常


@pytest.mark.asyncio
async def test_submit_blocked_when_team_insolvent():
    team = await Team.create(name="拦截队")
    novel = await Novel.create(name="有效费用归属项目", team_id=team.id)
    with pytest.raises(HTTPException) as exc:
        await ai_task_executor.submit(
            AiTaskTypeEnum.extraction, {"novel_id": novel.id, "team_id": team.id}
        )
    assert exc.value.status_code == 402

    await balance.top_up(team.id, Decimal("5"))
    task = await ai_task_executor.submit(
        AiTaskTypeEnum.extraction, {"novel_id": novel.id, "team_id": team.id}
    )
    assert task is not None


@pytest.mark.asyncio
async def test_record_ai_task_usage_attributes_and_deducts():
    """计费落点写入 team_id/user_id 并按成本扣减余额。"""
    team = await Team.create(name="归属队")
    await balance.top_up(team.id, Decimal("100"))
    novel = await Novel.create(name="归属项目", author="x", team_id=team.id)
    task = await ai_task_executor.submit(
        AiTaskTypeEnum.extraction,
        {
            "novel_id": novel.id,
            "team_id": team.id,
            "user_id": 42,
            "model_config_id": None,
        },
    )
    await record_ai_task_usage(
        task,
        result={"token_usage": {"prompt_tokens": 1000, "completion_tokens": 500}},
    )
    record = await ModelUsageRecord.first()
    assert record.team_id == team.id
    assert record.user_id == 42

    team = await Team.get(id=team.id)
    # 无定价时成本为 0，余额不变（扣除为 0 不落流水）
    assert team.balance == Decimal("100.000000")


# ---------------------------------------------------------------- API 层


@pytest.mark.asyncio
async def test_super_admin_can_top_up_via_api(client: AsyncClient):
    team = await Team.create(name="API充值队")
    boss = await _create_user("bal_boss", super_admin=True)
    token = await _login(client, "bal_boss")

    response = await client.post(
        "/api/team/balance/topup",
        json={"team_id": team.id, "amount": "50", "note": "运营充值"},
        headers=_auth(token),
    )
    assert response.json()["code"] == 0, response.text
    assert Decimal(response.json()["data"]["balance"]) == Decimal("50.000000")


@pytest.mark.asyncio
async def test_super_admin_with_selected_team_can_top_up_and_view_balance(client: AsyncClient):
    team = await Team.create(name="带作用域充值队")
    boss = await _create_user("bal_boss_scoped", super_admin=True)
    await TeamMember.create(team=team, user=boss, role=TeamRoleEnum.admin.value)
    token = await _login(client, "bal_boss_scoped")

    scoped_headers = {**_auth(token), "X-Team-Id": str(team.id)}

    res_get = await client.get("/api/team/balance", headers=scoped_headers)
    assert res_get.json()["code"] == 0, res_get.text

    res_topup = await client.post(
        "/api/team/balance/topup",
        json={"team_id": team.id, "amount": "88", "note": "选定团队充值"},
        headers=scoped_headers,
    )
    assert res_topup.json()["code"] == 0, res_topup.text
    assert Decimal(res_topup.json()["data"]["balance"]) == Decimal("88.000000")


@pytest.mark.asyncio
async def test_team_admin_sees_own_balance(client: AsyncClient):
    team = await Team.create(name="管理员队")
    await balance.top_up(team.id, Decimal("30"))
    admin = await _create_user("bal_admin")
    await TeamMember.create(team=team, user=admin, role=TeamRoleEnum.admin.value)
    token = await _login(client, "bal_admin")

    response = await client.get("/api/team/balance", headers=_auth(token))
    assert response.json()["code"] == 0
    assert Decimal(response.json()["data"]["balance"]) == Decimal("30.000000")


@pytest.mark.asyncio
async def test_team_admin_cannot_top_up(client: AsyncClient):
    team = await Team.create(name="无权充值队")
    admin = await _create_user("bal_admin2")
    await TeamMember.create(team=team, user=admin, role=TeamRoleEnum.admin.value)
    token = await _login(client, "bal_admin2")

    response = await client.post(
        "/api/team/balance/topup",
        json={"team_id": team.id, "amount": "10"},
        headers=_auth(token),
    )
    assert response.json()["code"] == 403


@pytest.mark.asyncio
async def test_transactions_list(client: AsyncClient):
    team = await Team.create(name="流水队")
    await balance.top_up(team.id, Decimal("10"))
    await balance.consume(team.id, Decimal("2"), usage_record_id=None)
    admin = await _create_user("bal_admin3")
    await TeamMember.create(team=team, user=admin, role=TeamRoleEnum.admin.value)
    token = await _login(client, "bal_admin3")

    response = await client.get(
        "/api/team/balance/transactions", headers=_auth(token)
    )
    data = response.json()["data"]
    assert data["pagination"]["total"] == 2
    types = [item["type"] for item in data["items"]]
    assert types == ["consume", "topup"]  # 倒序


@pytest.mark.asyncio
async def test_creator_cannot_read_balance(client: AsyncClient):
    team = await Team.create(name="创作者队")
    creator = await _create_user("bal_creator")
    await TeamMember.create(team=team, user=creator, role=TeamRoleEnum.creator.value)
    token = await _login(client, "bal_creator")

    response = await client.get("/api/team/balance", headers=_auth(token))
    assert response.json()["code"] == 403


@pytest.mark.asyncio
async def test_team_key_usage_does_not_deduct_team_balance(client):
    """团队自己的 Key：计费来源 team_key，不扣团队余额；成员累计消耗照记。"""
    from models.config import AiModelConfig

    team = await Team.create(name="自有Key队")
    await balance.top_up(team.id, Decimal("100"))
    novel = await Novel.create(name="自有Key项目", author="x", team_id=team.id)
    config = await AiModelConfig.create(
        task_type=AiTaskTypeEnum.extraction.value,
        task_types=[AiTaskTypeEnum.extraction.value],
        name="团队自有模型",
        base_url="https://team",
        api_key="team-key",
        model="m",
        is_active=True,
        scope="team",
        team_id=team.id,
        pricing={
            "type": "text",
            "currency": "CNY",
            "input_price_per_1m": 10_000,
            "output_price_per_1m": 20_000,
        },
    )
    from auth.models import TeamMember as MemberRow

    member_user = await _create_user("team_key_member")
    await MemberRow.create(
        team=team, user=member_user, role=TeamRoleEnum.creator.value
    )
    task = await ai_task_executor.submit(
        AiTaskTypeEnum.extraction,
        {
            "novel_id": novel.id,
            "team_id": team.id,
            "user_id": member_user.id,
            "model_config_id": config.id,
        },
    )
    await record_ai_task_usage(
        task, result={"token_usage": {"prompt_tokens": 1000, "completion_tokens": 500}}
    )

    record = await ModelUsageRecord.first()
    assert record.cost_source == "team_key"
    assert record.cost == Decimal("20.000000")

    # 余额未扣
    team = await Team.get(id=team.id)
    assert team.balance == Decimal("100.000000")

    # 成员累计消耗照记（历史消耗金额两种来源都累计）
    membership = await MemberRow.get(team_id=team.id, user_id=member_user.id)
    assert membership.total_cost == Decimal("20.000000")


@pytest.mark.asyncio
async def test_admin_deduction_is_audited_once_and_refuses_overdraft(client):
    import asyncio

    team = await Team.create(name="额度调整")
    boss = await _create_user("quota_boss", super_admin=True)
    headers = _auth(await _login(client, boss.username))
    await balance.top_up(team.id, Decimal("25.5"))
    async def snapshot():
        return (await client.get("/api/team/balance", params={"team_id":team.id}, headers=headers)).json()["data"]
    state = await snapshot()
    payload = {"team_id":team.id, "amount":"5.123456", "last_transaction_id":state["last_transaction_id"], "note":"额度纠正"}
    url = "/api/team/balance/deduct"
    a, b = await asyncio.gather(*(client.post(url, headers=headers, json=payload) for _ in range(2)))
    assert sorted([a.json()["code"], b.json()["code"]]) == [0,409]
    result = await snapshot()
    assert Decimal(result["balance"]) == Decimal("20.376544")
    entry = await BalanceTransaction.get(team=team,type="adjust")
    assert (entry.change_amount,entry.note,entry.operator_user_id) == (Decimal("-5.123456"),"额度纠正",boss.id)
    for fields, code in [({"amount":"100"},400),({"amount":"0"},422),({"amount":"-1"},422),({"note":"   "},422),({"amount":"0.0000001"},422)]:
        res = await client.post(url, headers=headers, json={**payload,"last_transaction_id":result["last_transaction_id"],**fields})
        assert res.json()["code"] == code
    assert await snapshot() == result
    assert await BalanceTransaction.filter(team=team).count() == 2
    admin = await _create_user("quota_admin")
    await TeamMember.create(team=team,user=admin,role="admin")
    denied = await client.post(url, headers=_auth(await _login(client,admin.username)), json=payload)
    assert denied.json()["code"] == 403


@pytest.mark.asyncio
async def test_failed_image_and_video_with_reference_inputs_do_not_charge_balance():
    from models.config import AiModelConfig
    from services.billing.recorder import _consume_team_balance, billing_recorder
    from utils.enums import TaskStatusEnum

    team = await Team.create(name="失败媒体免扣队")
    member_user = await _create_user("failed_media_user")
    await TeamMember.create(team=team, user=member_user, role=TeamRoleEnum.creator.value)
    await balance.top_up(team.id, Decimal("50"))
    novel = await Novel.create(name="媒体项目", team_id=team.id)

    img_cfg = await AiModelConfig.create(
        task_type=AiTaskTypeEnum.reference_image.value,
        name="图生图模型",
        base_url="https://ark.example.com/api/v3",
        api_key="k",
        model="img-m",
        api_protocol="volcengine_ark",
        image_model_type="seedream_5_pro",
        pricing={
            "type": "image",
            "currency": "CNY",
            "prices": {"1K": 0.30},
            "input_image": {"first_free": 0, "price_per_image": 0.05},
        },
    )
    vid_cfg = await AiModelConfig.create(
        task_type=AiTaskTypeEnum.video.value,
        name="参考视频模型",
        base_url="https://ark.example.com/api/v3",
        api_key="k",
        model="vid-m",
        api_protocol="volcengine_ark",
        video_model_type="seedance_2_5",
        pricing={
            "type": "video",
            "currency": "CNY",
            "billing_unit": "second",
            "prices": {"720p": 0.20},
            "input_image": {"first_free": 0, "price_per_image": 0.05},
        },
    )

    failed_img = await billing_recorder.record_image(
        novel_id=novel.id,
        task_type=AiTaskTypeEnum.reference_image.value,
        model_config_id=img_cfg.id,
        image_count=0,
        clarity="1K",
        input_image_count=4,
        status=TaskStatusEnum.failed.value,
        team_id=team.id,
        user_id=member_user.id,
    )
    await _consume_team_balance(failed_img, team.id, user_id=member_user.id)

    failed_vid = await billing_recorder.record_video(
        novel_id=novel.id,
        model_config_id=vid_cfg.id,
        seconds=0.0,
        resolution="720p",
        input_video_seconds=8.0,
        has_video_reference=True,
        input_image_count=3,
        status=TaskStatusEnum.failed.value,
        team_id=team.id,
        user_id=member_user.id,
    )
    await _consume_team_balance(failed_vid, team.id, user_id=member_user.id)

    assert failed_img.cost == Decimal("0")
    assert failed_vid.cost == Decimal("0")
    await team.refresh_from_db()
    membership = await TeamMember.get(team_id=team.id, user_id=member_user.id)
    assert team.balance == Decimal("50.000000")
    assert membership.total_cost == Decimal("0")
    assert await BalanceTransaction.filter(team=team, type="consume").count() == 0
