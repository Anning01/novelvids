"""团队余额服务：充值、消费、欠费预检与流水。

策略（D3）：任务提交前预检余额 > 0；任务完成后按计费流水金额原子扣减；
并发下允许透支为负（欠费团队在管理端标红，禁止新任务）。
计费/扣减是旁路副作用：消费失败只记日志，绝不打断生成主流程。

2026-12-11 补充：平台调用在提交时就落一条 pending 记录并写入预估金额，
预检改为「余额 − 在途预估」，避免批量并发提交把余额一口气跑穿
（T02 曾用 6.8 元余额跑出 38 元任务、最终透支 −31.63）。
"""

from utils.messages import localized_message

import logging
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP

from fastapi import HTTPException
from tortoise.expressions import F
from tortoise.functions import Max
from tortoise.transactions import in_transaction

from auth.models import BalanceTransaction, Team, TeamMember
from config import settings
from models.usage_record import ModelUsageRecord
from services.team_lifecycle import require_unarchived

logger = logging.getLogger(__name__)

_CENT = Decimal("0.000001")

# 超过这个窗口仍未结算的记录视为异常，不再占用额度：
# 服务重启、任务卡死、回执长期缺失都不该把团队可用余额永久冻结。
PENDING_WINDOW_HOURS = 24


def _money(value) -> Decimal:
    try:
        return Decimal(str(value)).quantize(_CENT, rounding=ROUND_HALF_UP)
    except Exception:
        return Decimal("0")


def _amount_text(value) -> str:
    """金额转提示文案：去掉多余尾随零（10.000000 → 10，2.800000 → 2.8）。"""
    text = f'{_money(value).normalize():f}'
    return text if text else '0'


async def get_balance(team_id: int) -> Decimal:
    team = await Team.get_or_none(id=team_id)
    if team is None:
        raise HTTPException(status_code=404, detail=localized_message('团队不存在'))
    return team.balance


async def _latest_transaction_id(team_id: int) -> int:
    row = await BalanceTransaction.filter(team_id=team_id).order_by("-id").first().values("id")
    return row["id"] if row else 0


async def snapshot(team_id: int) -> dict:
    # Read the amount and ledger revision in the same statement, without blocking writers.
    rows = await Team.filter(id=team_id).annotate(revision=Max("balance_transactions__id")).group_by(
        "id", "balance"
    ).values("balance", "revision")
    if not rows:
        raise HTTPException(404, localized_message("团队不存在"))
    return {"team_id": team_id, "balance": rows[0]["balance"], "last_transaction_id": rows[0]["revision"] or 0}


async def _adjust_ledger(team_id: int, delta: Decimal, kind: str, operator_user_id: int | None,
                         note: str, revision: int | None, *, settlement: bool = False) -> dict:
    async with in_transaction():
        team = await Team.filter(id=team_id).select_for_update().first()
        if team is None:
            raise HTTPException(404, localized_message("团队不存在"))
        if not settlement:
            require_unarchived(team)
        if revision is not None and revision != await _latest_transaction_id(team_id):
            raise HTTPException(409, localized_message("余额已变动，请核对最新余额后重试"))
        if delta < 0 and -delta > team.balance:
            raise HTTPException(400, localized_message("扣减金额不能超过团队余额"))
        if team.balance + delta > Decimal("999999999999.999999"):
            raise HTTPException(422, localized_message("调整后余额超出上限"))
        team.balance = _money(team.balance + delta)
        await team.save(update_fields=["balance", "updated_at"])
        entry = await BalanceTransaction.create(team=team, change_amount=delta, balance_after=team.balance,
            type=kind, operator_user_id=operator_user_id, note=note)
        return {"team_id": team.id, "balance": team.balance, "last_transaction_id": entry.id}


async def deduct(team_id: int, amount: Decimal, last_transaction_id: int, operator_user_id: int, note: str) -> dict:
    if amount <= 0 or not note.strip():
        raise HTTPException(422, localized_message("请输入正数金额和扣减原因"))
    return await _adjust_ledger(team_id, -amount, "adjust", operator_user_id, note.strip(), last_transaction_id)


async def pending_amount(team_id: int, *, user_id: int | None = None, db=None) -> Decimal:
    """团队（或指定成员）在途占用金额：平台调用提交时写入 `usage.estimated_cost` 的未结算预估成本。

    预估金额隔离在 `usage.estimated_cost`，不写入 `cost`，避免未结算/异常中断记录污染已入账成本看板。
    时间条件放在 Python 里筛：避免 SQLite 对带时区偏移的 TEXT 时间做字符串比较时漏行。
    """
    filters = {
        "team_id": team_id,
        "cost_source": "platform_key",
        "settlement_status__in": ["pending", "review"],
    }
    if user_id is not None:
        filters["user_id"] = user_id
    query = ModelUsageRecord.filter(**filters)
    if db is not None:
        query = query.using_db(db)
    rows = await query.values("usage", "created_at")
    now = datetime.now(timezone.utc)
    total = Decimal("0")
    for row in rows:
        created = row.get("created_at")
        if created is not None:
            if created.tzinfo is None:
                created = created.replace(tzinfo=timezone.utc)
            if now - created > timedelta(hours=PENDING_WINDOW_HOURS):
                continue
        usage = row.get("usage")
        estimated = usage.get("estimated_cost", 0) if isinstance(usage, dict) else 0
        total += _money(estimated or 0)
    return _money(total)


async def ensure_solvent(
    team_id: int | None, user_id: int | None = None, *,
    reserve=None, db=None,
) -> None:
    """任务提交前预检：欠费团队禁止新任务；成员超出个人消费限额（含在途预估）也拦截。

    `reserve` 是本次请求的预估成本：可用额度（余额 − 在途占用）必须覆盖它，
    否则批量并发提交会在结算前把余额跑穿。`db` 用于在同一个写事务里对 `Team` 加行级锁，
    保证 PostgreSQL / SQLite 下同一团队的「查占用 + 记占用」严格串行执行。
    关闭开关/超管（无团队）跳过。
    """
    if not settings.AUTH_ENABLED or team_id is None:
        return
    team = (
        await Team.filter(id=team_id).using_db(db).select_for_update().first()
        if db is not None
        else await Team.get_or_none(id=team_id)
    )
    if team is None:
        raise HTTPException(status_code=404, detail=localized_message('团队不存在'))
    require_unarchived(team)
    if team.balance <= 0:
        raise HTTPException(
            status_code=402, detail=localized_message('团队余额不足，请联系团队管理员充值')
        )
    pending = await pending_amount(team_id, db=db)
    need = _money(reserve) if reserve is not None else Decimal("0")
    available = _money(team.balance - pending)
    if available <= 0 or (need > 0 and available < need):
        raise HTTPException(
            status_code=402,
            detail=localized_message(
                '团队可用余额不足：余额 {p1} 元，其中 {p2} 元任务在途，本次需要 {p3} 元，请充值或等待在途任务结算',
                p1=_amount_text(team.balance), p2=_amount_text(pending), p3=_amount_text(need),
            ),
        )
    if user_id is not None:
        membership = (
            await TeamMember.filter(team_id=team_id, user_id=user_id).using_db(db).first()
            if db is not None
            else await TeamMember.get_or_none(team_id=team_id, user_id=user_id)
        )
        if membership is not None and membership.cost_limit is not None:
            if membership.total_cost >= membership.cost_limit:
                raise HTTPException(
                    status_code=402,
                    detail=localized_message('你已达到个人消费限额，请联系团队管理员调整'),
                )
            member_pending = await pending_amount(team_id, user_id=user_id, db=db)
            member_available = _money(membership.cost_limit - membership.total_cost - member_pending)
            if member_available <= 0 or (need > 0 and member_available < need):
                raise HTTPException(
                    status_code=402,
                    detail=localized_message('你已达到个人消费限额，请联系团队管理员调整'),
                )


async def accumulate_member_cost(
    team_id: int, user_id: int | None, cost, *, strict: bool = False,
) -> None:
    """累计成员历史消耗金额（旁路副作用，失败仅记日志）。"""
    if user_id is None:
        return
    try:
        cost_dec = _money(cost)
        if cost_dec <= 0:
            return
        updated = await TeamMember.filter(team_id=team_id, user_id=user_id).update(
            total_cost=F("total_cost") + cost_dec
        )
        if updated == 0:
            logger.warning(
                "member cost accumulate skipped: team_id=%s user_id=%s", team_id, user_id
            )
    except Exception:
        if strict:
            raise
        logger.exception(
            "member cost accumulate failed team_id=%s user_id=%s", team_id, user_id
        )


async def top_up(
    team_id: int,
    amount: Decimal,
    operator_user_id: int | None = None,
    note: str = "",
    *, settlement: bool = False, last_transaction_id: int | None = None,
) -> Decimal:
    """超管充值；事务内加锁更新余额并落流水。"""
    amount_dec = _money(amount)
    if amount_dec <= 0:
        raise HTTPException(status_code=400, detail=localized_message('充值金额必须为正数'))
    posted = await _adjust_ledger(team_id, amount_dec, "topup", operator_user_id, note or "余额充值",
                                  last_transaction_id, settlement=settlement)
    return posted["balance"]



async def consume(
    team_id: int,
    cost,
    usage_record_id: int | None = None,
    *, strict: bool = False,
) -> Decimal | None:
    """任务完成后按实际成本扣减；允许透支为负。失败仅记日志，不抛异常。"""
    try:
        cost_dec = _money(cost)
        if cost_dec <= 0:
            return None
        async with in_transaction():
            team = await Team.filter(id=team_id).select_for_update().first()
            if team is None:
                if strict:
                    raise ValueError('Billing team is unavailable')
                return None
            before_balance = team.balance
            team.balance = _money(team.balance - cost_dec)
            await team.save(update_fields=["balance", "updated_at"])
            await BalanceTransaction.create(
                team=team,
                change_amount=-cost_dec,
                balance_after=team.balance,
                type="consume",
                usage_record_id=usage_record_id,
                note="AI 调用扣费",
            )
        low_threshold = Decimal("10")
        if team.balance < low_threshold and before_balance >= low_threshold:
            try:
                import asyncio
                from services.system_settings import notify_balance_low_email

                asyncio.create_task(
                    notify_balance_low_email(
                        team_id=team_id,
                        balance_str=f"{team.balance:.2f}",
                    )
                )
            except Exception:
                pass
        return team.balance
    except Exception:
        if strict:
            raise
        logger.exception("balance consume failed team_id=%s", team_id)
        return None


async def refund_usage_charge(
    usage_record_id: int,
    *,
    user_id: int | None = None,
    note: str = "AI 调用失败退回扣款",
    db=None,
) -> Decimal:
    """幂等冲正指定 usage_record_id 已发生的 consume 扣款，并回退成员累计消耗。"""
    if not usage_record_id:
        return Decimal("0")

    async def _apply(conn) -> Decimal:
        consumes = await BalanceTransaction.filter(
            type="consume", usage_record_id=usage_record_id
        ).using_db(conn)
        if not consumes:
            return Decimal("0")
        refunds = await BalanceTransaction.filter(
            type="adjust", usage_record_id=usage_record_id, change_amount__gt=0
        ).using_db(conn)
        total_consumed = sum((-Decimal(tx.change_amount) for tx in consumes), Decimal("0"))
        total_refunded = sum((Decimal(tx.change_amount) for tx in refunds), Decimal("0"))
        net_refund = _money(total_consumed - total_refunded)
        if net_refund <= 0:
            return Decimal("0")
        team_id = consumes[0].team_id
        team = await Team.filter(id=team_id).using_db(conn).select_for_update().first()
        if team is None:
            return Decimal("0")
        team.balance = _money(team.balance + net_refund)
        await team.save(using_db=conn, update_fields=["balance", "updated_at"])
        await BalanceTransaction.create(
            using_db=conn,
            team=team,
            change_amount=net_refund,
            balance_after=team.balance,
            type="adjust",
            usage_record_id=usage_record_id,
            note=note,
        )
        if user_id is not None:
            member = await TeamMember.filter(team_id=team_id, user_id=user_id).using_db(conn).first()
            if member is not None:
                member.total_cost = max(
                    Decimal("0"), _money(Decimal(member.total_cost or 0) - net_refund)
                )
                await member.save(using_db=conn, update_fields=["total_cost", "updated_at"])
        return net_refund

    if db is not None:
        return await _apply(db)
    async with in_transaction() as conn:
        return await _apply(conn)


async def list_transactions(
    team_id: int, page: int, page_size: int
) -> dict:
    """团队余额流水（分页，倒序）。"""
    query = BalanceTransaction.filter(team_id=team_id)
    total = await query.count()
    items = await query.order_by("-id").offset((page - 1) * page_size).limit(page_size)
    pages = (total + page_size - 1) // page_size if total else 0
    return {
        "items": items,
        "pagination": {"total": total, "page": page, "page_size": page_size, "pages": pages},
    }
