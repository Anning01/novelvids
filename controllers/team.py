"""团队管理控制器：余额（见 services/balance）、成员管理、邀请链接、团队 CRUD。"""

from utils.messages import localized_message

import json
import logging
import uuid
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from fastapi import HTTPException
from tortoise.expressions import Q
from tortoise.functions import Count, Sum
from tortoise.timezone import now as tz_now
from tortoise.transactions import atomic, in_transaction

from auth.models import RechargeOrder, Team, TeamMember, User
from config import settings
from services import balance, invites
from services.alipay import AlipayError, alipay_pay_service
from services.mapay import MaPay, MaPayError
from services.team_lifecycle import ARCHIVED_TEAM_STATUS, archive_team, require_unarchived
from services.team_provisioning import create_owned_team
from services.wechat_pay import WeChatPayError, wechat_pay_service
from utils.enums import TeamRoleEnum

logger = logging.getLogger(__name__)

_ROLES = {role.value for role in TeamRoleEnum}


def _is_order_expired(order: RechargeOrder) -> bool:
    """待支付订单 15 分钟过期判定：
    1. 显式指定的 expires_at 已超时。
    2. 或从订单创建时间 created_at 算起已超过 15 分钟。
    """
    now = tz_now()
    if order.expires_at is not None:
        exp = order.expires_at
        if exp.tzinfo is None and now.tzinfo is not None:
            exp = exp.replace(tzinfo=now.tzinfo)
        elif exp.tzinfo is not None and now.tzinfo is None:
            exp = exp.replace(tzinfo=None)
        if now > exp:
            return True
    if order.created_at is not None:
        created = order.created_at
        if created.tzinfo is None and now.tzinfo is not None:
            created = created.replace(tzinfo=now.tzinfo)
        elif created.tzinfo is not None and now.tzinfo is None:
            created = created.replace(tzinfo=None)
        if now - created >= timedelta(minutes=15):
            return True
    return False


def _apply_date_range(queryset, field: str, start_date: str | None, end_date: str | None):
    tz = tz_now().tzinfo
    if start_date and start_date.strip():
        try:
            dt = datetime.strptime(start_date.strip()[:10], "%Y-%m-%d")
            if tz is not None:
                dt = dt.replace(tzinfo=tz)
            queryset = queryset.filter(**{f"{field}__gte": dt})
        except ValueError:
            pass
    if end_date and end_date.strip():
        try:
            dt = datetime.strptime(end_date.strip()[:10], "%Y-%m-%d") + timedelta(days=1)
            if tz is not None:
                dt = dt.replace(tzinfo=tz)
            queryset = queryset.filter(**{f"{field}__lt": dt})
        except ValueError:
            pass
    return queryset


def _member_out(membership: TeamMember, username: str, nickname: str) -> dict:
    return {
        "user_id": membership.user_id,
        "username": username,
        "nickname": nickname,
        "role": membership.role,
        "status": membership.status,
        "total_cost": membership.total_cost,
        "cost_limit": membership.cost_limit,
        "joined_at": getattr(membership, "created_at", None),
    }


def _team_out(team: Team, member_count: int) -> dict:
    return {
        "id": team.id,
        "name": team.name,
        "balance": team.balance,
        "model_config_source": team.model_config_source,
        "status": team.status,
        "member_limit": team.member_limit,
        "owner_user_id": team.owner_user_id,
        "owner_username": "",
        "member_count": member_count,
        "created_at": team.created_at,
        "updated_at": team.updated_at,
    }


class TeamController:
    # ---- 余额 ----

    async def balance(self, team_id: int) -> dict:
        return await balance.snapshot(team_id)

    async def top_up(
        self,
        team_id: int,
        amount: Decimal,
        operator_user_id: int | None,
        note: str,
        last_transaction_id: int | None = None,
    ) -> dict:
        result = await balance.top_up(team_id, amount, operator_user_id, note, last_transaction_id=last_transaction_id)
        return {"team_id": team_id, "balance": result}

    async def deduct(self, team_id: int, amount: Decimal, last_transaction_id: int, operator_id: int, note: str):
        return await balance.deduct(team_id, amount, last_transaction_id, operator_id, note)

    async def archive(self, team_id: int) -> None:
        await archive_team(team_id)

    async def transactions(self, team_id: int, page: int, page_size: int) -> dict:
        return await balance.list_transactions(team_id, page, page_size)

    # ---- 充值订单（微信支付 Native 扫码） ----

    async def create_recharge(
        self,
        team_id: int,
        user_id: int,
        amount: Decimal,
        note: str = "",
        payment_method: str = "wxpay",
        client_ip: str = "127.0.0.1",
        is_mobile: bool = False,
    ) -> RechargeOrder:
        from services.system_settings import load_raw_system_settings

        team = await self._ensure_team(team_id)
        require_unarchived(team)
        if amount <= 0:
            raise HTTPException(400, localized_message("充值金额必须大于零"))

        raw_cfg = await load_raw_system_settings()
        if not raw_cfg.get("payment_enabled"):
            raise HTTPException(400, "在线充值功能暂未开启，请联系管理员")

        min_amt = Decimal(str(raw_cfg.get("payment_min_amount") or 1))
        max_amt = Decimal(str(raw_cfg.get("payment_max_amount") or 50000))
        if amount < min_amt or amount > max_amt:
            raise HTTPException(400, f"单笔充值金额须在 ¥{min_amt:g} ~ ¥{max_amt:g} 之间")

        timeout_minutes = max(1, min(int(raw_cfg.get("payment_order_timeout_minutes") or 15), 1440))
        want_alipay = str(payment_method or "wxpay").lower().startswith("alipay")
        channel = "alipay" if want_alipay else "wxpay"
        use_mapay = raw_cfg.get(f"mapay_{channel}_enabled")
        if want_alipay and not use_mapay:
            if not raw_cfg.get("alipay_enabled"):
                raise HTTPException(400, "支付宝充值通道暂未启用")
            alipay_pay_service.configure_from_raw(raw_cfg)
        elif not use_mapay:
            if not raw_cfg.get("wxpay_enabled"):
                raise HTTPException(400, "微信支付充值通道暂未启用")
            wechat_pay_service.configure_from_raw(raw_cfg)

        now = tz_now()
        # 防刷单：限制单用户高频创建大量未支付订单
        recent_pending = await RechargeOrder.filter(
            user_id=user_id,
            status="pending",
            created_at__gte=now - timedelta(minutes=timeout_minutes),
        ).count()
        if recent_pending >= 10:
            raise HTTPException(429, localized_message("待支付订单过多，请稍候重试"))

        out_trade_no = f"REC{now.strftime('%Y%m%d%H%M%S')}_{uuid.uuid4().hex[:6]}"
        clean_team_name = "".join(ch for ch in team.name if ord(ch) <= 0xFFFF).strip()
        description = f"团队充值 - {clean_team_name}" if clean_team_name else "团队充值"
        attach = json.dumps({"team_id": team_id, "user_id": user_id}, ensure_ascii=False)

        if use_mapay:
            try:
                res = await MaPay.from_settings(raw_cfg).create_order(
                    out_trade_no,
                    amount,
                    channel,
                    client_ip=client_ip,
                    is_mobile=is_mobile,
                    subject=description,
                )
            except MaPayError as exc:
                raise HTTPException(400, str(exc)) from exc
            timeout_minutes = min(timeout_minutes, 10)  # 当前易支付/码支付收款码有效期
            stored_method = str(res["payment_method"])
            default_note = "码支付 · 支付宝充值" if want_alipay else "码支付 · 微信支付充值"
        elif want_alipay:
            try:
                res = await alipay_pay_service.create_order(
                    out_trade_no=out_trade_no,
                    amount_yuan=amount,
                    subject=description,
                    timeout_minutes=timeout_minutes,
                )
            except AlipayError as exc:
                raise HTTPException(400, str(exc)) from exc
            stored_method = str(res.get("payment_method") or "alipay_precreate")
            default_note = "支付宝充值"
        else:
            try:
                res = await wechat_pay_service.create_native_order(
                    out_trade_no=out_trade_no,
                    amount_yuan=amount,
                    description=description,
                    attach=attach,
                )
            except WeChatPayError as exc:
                raise HTTPException(400, str(exc)) from exc
            stored_method = "wechat_native"
            default_note = "微信支付充值"

        code_url = res.get("code_url")
        order = await RechargeOrder.create(
            out_trade_no=out_trade_no,
            team=team,
            user_id=user_id,
            amount=amount,
            payable_amount=Decimal(res["payable_amount"]) if use_mapay else None,
            status="pending",
            payment_method=stored_method,
            transaction_id=res["transaction_id"] if use_mapay else None,
            code_url=code_url,
            expires_at=now + timedelta(minutes=timeout_minutes),
            note=note or default_note,
        )
        return order

    async def query_recharge(
        self,
        out_trade_no: str,
        user_id: int,
        is_super_admin: bool = False,
    ) -> tuple[RechargeOrder, Decimal]:
        order = await RechargeOrder.get_or_none(out_trade_no=out_trade_no).prefetch_related("team")
        if order is None:
            raise HTTPException(404, localized_message("充值订单不存在"))

        if not is_super_admin and user_id != order.user_id:
            membership = await TeamMember.filter(team_id=order.team_id, user_id=user_id, status=1).first()
            if membership is None:
                raise HTTPException(403, localized_message("无权查看该充值订单"))

        if order.status == "refunding":
            from services.recharge_refunds import recharge_refunds
            await recharge_refunds.sync(order)
        if order.status in {"pending", "expired"}:
            is_alipay = str(order.payment_method or "").startswith("alipay")
            try:
                if order.payment_method.startswith("mapay_"):
                    from services.system_settings import load_raw_system_settings

                    settled_via_query = False
                    try:
                        gateway = MaPay.from_settings(await load_raw_system_settings())
                        epay_res = await gateway.query_order(out_trade_no)
                        if epay_res.get("trade_state") == "SUCCESS":
                            allowed_amounts = (order.amount, order.payable_amount) if order.payable_amount is not None else (order.amount,)
                            queried_money = epay_res.get("money")
                            queried_txn = epay_res.get("transaction_id") or ""
                            txn_ok = (order.transaction_id is None and bool(queried_txn)) or (
                                order.transaction_id is not None and (not queried_txn or queried_txn == order.transaction_id)
                            )
                            if queried_money in allowed_amounts and txn_ok:
                                await self._finish_recharge(order, queried_txn or order.transaction_id)
                                settled_via_query = True
                    except MaPayError:
                        pass
                    if not settled_via_query and _is_order_expired(order):
                        await RechargeOrder.filter(id=order.id, status="pending").update(status="expired")
                    await order.refresh_from_db()
                elif is_alipay:
                    ali_res = await alipay_pay_service.query_order(out_trade_no)
                    trade_state = ali_res.get("trade_state")
                    if trade_state == "SUCCESS":
                        alipay_pay_service.validate_payment(ali_res, order.out_trade_no, order.amount)
                        await self._finish_recharge(order, ali_res.get("transaction_id"))
                        await order.refresh_from_db()
                    elif trade_state in ("CLOSED", "REVOKED"):
                        await RechargeOrder.filter(id=order.id, status="pending").update(status="closed")
                        await order.refresh_from_db()
                    elif _is_order_expired(order):
                        await RechargeOrder.filter(id=order.id, status="pending").update(status="expired")
                        await order.refresh_from_db()
                else:
                    wx_res = await wechat_pay_service.query_order(out_trade_no)
                    trade_state = wx_res.get("trade_state")
                    if trade_state == "SUCCESS":
                        wechat_pay_service.validate_payment(wx_res, order.out_trade_no, order.amount)
                        await self._finish_recharge(order, wx_res.get("transaction_id"))
                        await order.refresh_from_db()
                    elif trade_state in ("CLOSED", "REVOKED"):
                        await RechargeOrder.filter(id=order.id, status="pending").update(status="closed")
                        await order.refresh_from_db()
                    elif trade_state == "PAYERROR":
                        await RechargeOrder.filter(id=order.id, status="pending").update(status="failed")
                        await order.refresh_from_db()
                    elif _is_order_expired(order):
                        await RechargeOrder.filter(id=order.id, status="pending").update(status="expired")
                        await order.refresh_from_db()
            except Exception as exc:
                logger.warning("query_recharge_order_failed out_trade_no=%s: %s", out_trade_no, exc)
                if _is_order_expired(order):
                    await RechargeOrder.filter(id=order.id, status="pending").update(status="expired")
                    await order.refresh_from_db()

        current_balance = await balance.get_balance(order.team_id)
        return order, current_balance

    async def cleanup_recharge_orders(self) -> None:
        """异步轻量清理：
        1. 待支付订单 15 分钟过期：将 pending 且已过过期时间（或创建超过 15 分钟）的订单标记为 expired。
        2. 过期/关闭/失败超过 1 周（7 天）的订单彻底物理删除。
        由超管请求订单列表时通过 FastAPI BackgroundTasks 异步触发，无需定时任务或 Celery，执行极快。
        """
        try:
            from services.system_settings import load_raw_system_settings

            raw_cfg = await load_raw_system_settings()
            timeout_minutes = max(1, min(int(raw_cfg.get("payment_order_timeout_minutes") or 15), 1440))
            now = tz_now()
            cutoff_timeout = now - timedelta(minutes=timeout_minutes)
            # 批量将超期待支付订单置为 expired（已过 expires_at 或创建超过超时时间）
            await RechargeOrder.filter(
                Q(status="pending")
                & (
                    Q(expires_at__lt=now)
                    | Q(created_at__lt=cutoff_timeout)
                )
            ).update(status="expired")

            # 彻底物理删除创建超过 7 天的失效订单
            cutoff_7d = now - timedelta(days=7)
            await RechargeOrder.filter(
                status__in=["expired", "closed", "failed"],
                created_at__lt=cutoff_7d,
            ).delete()
        except Exception as exc:
            logger.error("cleanup_recharge_orders failed: %s", exc, exc_info=True)

    async def list_orders(
        self,
        user_id: int,
        is_super_admin: bool,
        status: str | None = None,
        search: str | None = None,
        start_date: str | None = None,
        end_date: str | None = None,
        sort_by: str | None = None,
        sort_order: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> dict:
        """查询充值订单：超管可看全平台，普通用户仅看本人创建的充值订单。"""
        scope_base = RechargeOrder.all()
        if not is_super_admin:
            scope_base = scope_base.filter(user_id=user_id)

        summary_rows = (
            await scope_base.group_by("status")
            .annotate(cnt=Count("id"), amt=Sum("amount"))
            .values("status", "cnt", "amt")
        )
        paid_amount = Decimal("0")
        paid_count = 0
        pending_count = 0
        refunded_count = 0
        refunded_amount = Decimal("0")
        for row in summary_rows:
            st = row["status"]
            cnt = int(row["cnt"] or 0)
            amt = Decimal(str(row["amt"] or 0))
            if st == "paid":
                paid_count += cnt
                paid_amount += amt
            elif st == "pending":
                pending_count += cnt
            elif st in ("refunded", "refunding"):
                refunded_count += cnt
                refunded_amount += amt

        query = scope_base
        if status:
            query = query.filter(status=status)
        query = _apply_date_range(query, "created_at", start_date, end_date)

        if search:
            search_str = search.strip()
            matched_user_ids = await User.filter(
                Q(username__icontains=search_str) | Q(nickname__icontains=search_str)
            ).values_list("id", flat=True)

            search_filter = (
                Q(out_trade_no__icontains=search_str)
                | Q(transaction_id__icontains=search_str)
                | Q(note__icontains=search_str)
                | Q(team__name__icontains=search_str)
            )
            if matched_user_ids:
                search_filter = search_filter | Q(user_id__in=matched_user_ids)

            query = query.filter(search_filter)

        order_field_map = {
            "out_trade_no": "out_trade_no",
            "team_name": "team__name",
            "amount": "amount",
            "status": "status",
            "created_at": "created_at",
            "paid_at": "paid_at",
        }
        db_order = "-id"
        if sort_by in order_field_map and sort_order in ("asc", "desc"):
            prefix = "-" if sort_order == "desc" else ""
            db_order = f"{prefix}{order_field_map[sort_by]}"

        total = await query.count()
        offset = (page - 1) * page_size
        orders = (
            await query.prefetch_related("team")
            .order_by(db_order, "-id")
            .offset(offset)
            .limit(page_size)
        )

        user_ids = {order.user_id for order in orders}
        user_map: dict[int, User] = {}
        if user_ids:
            users = await User.filter(id__in=list(user_ids))
            user_map = {u.id: u for u in users}

        items = []
        for order in orders:
            curr_status = order.status
            if curr_status == "pending" and _is_order_expired(order):
                curr_status = "expired"
                await RechargeOrder.filter(id=order.id, status="pending").update(
                    status="expired", updated_at=tz_now()
                )

            user = user_map.get(order.user_id)
            items.append({
                "id": order.id,
                "out_trade_no": order.out_trade_no,
                "team_id": order.team_id,
                "team_name": order.team.name if order.team else "",
                "user_id": order.user_id,
                "username": user.username if user else "",
                "nickname": user.nickname if user else "",
                "amount": order.amount,
                "payable_amount": order.payable_amount,
                "status": curr_status,
                "payment_method": order.payment_method,
                "code_url": order.code_url,
                "transaction_id": order.transaction_id,
                "paid_at": order.paid_at,
                "expires_at": order.expires_at,
                "note": order.note,
                "refund_id": order.refund_id,
                "refunded_at": order.refunded_at,
                "refund_reason": order.refund_reason,
                "created_at": order.created_at,
                "updated_at": order.updated_at,
            })

        pages = (total + page_size - 1) // page_size if total else 0
        return {
            "items": items,
            "pagination": {"total": total, "page": page, "page_size": page_size, "pages": pages},
            "summary": {
                "paid_amount": paid_amount,
                "paid_count": paid_count,
                "pending_count": pending_count,
                "refunded_count": refunded_count,
                "refunded_amount": refunded_amount,
            },
            "total": total,
            "page": page,
            "page_size": page_size,
            "total_pages": pages,
        }

    async def refund_recharge(
        self,
        out_trade_no: str,
        operator_user_id: int | None = None,
        reason: str = "",
    ) -> RechargeOrder:
        from services.recharge_refunds import recharge_refunds
        return await recharge_refunds.request(out_trade_no, operator_user_id, reason)

    async def _finish_recharge(
        self,
        order: RechargeOrder,
        transaction_id: str | None = None,
    ) -> bool:
        new_balance: Decimal | None = None
        paid_time: datetime | None = None
        locked_user_id: int | None = None
        locked_team_id: int = order.team_id
        locked_amount: Decimal = order.amount
        locked_out_no: str = order.out_trade_no
        async with in_transaction():
            locked = await RechargeOrder.filter(id=order.id).select_for_update().first()
            if locked is None or locked.status not in {"pending", "expired", "closed", "failed"}:
                return False

            is_alipay = str(locked.payment_method or "").startswith("alipay")
            channel_label = "支付宝充值" if is_alipay else "微信支付充值"
            if locked.payment_method.startswith("mapay_"):
                channel_label = "码支付 · 支付宝充值" if locked.payment_method.startswith("mapay_alipay") else "码支付 · 微信支付充值"
            locked.status = "paid"
            locked.transaction_id = transaction_id or f"TXN_{locked.out_trade_no}"
            locked.paid_at = tz_now()
            await locked.save()

            new_balance = await balance.top_up(
                team_id=locked.team_id,
                amount=locked.amount,
                operator_user_id=locked.user_id,
                note=f"{channel_label} (单号: {locked.out_trade_no})",
                settlement=True,
            )
            paid_time = locked.paid_at
            locked_user_id = locked.user_id
            locked_team_id = locked.team_id
            locked_amount = locked.amount
            locked_out_no = locked.out_trade_no

        try:
            import asyncio
            from services.system_settings import notify_recharge_success_email

            asyncio.create_task(
                notify_recharge_success_email(
                    user_id=locked_user_id,
                    team_id=locked_team_id,
                    amount_str=f"{locked_amount:.2f}",
                    balance_str=f"{(new_balance or Decimal('0')):.2f}",
                    order_no=locked_out_no,
                    paid_at_str=(paid_time or tz_now()).strftime("%Y-%m-%d %H:%M:%S"),
                )
            )
        except Exception:
            pass
        return True

    async def mock_pay_recharge(
        self,
        out_trade_no: str,
        user_id: int,
        is_super_admin: bool = False,
    ) -> tuple[RechargeOrder, Decimal]:
        if not settings.WECHAT_PAY_MOCK or settings.AUTH_PROVIDER == "qiling":
            raise HTTPException(404, localized_message("充值订单不存在"))

        order = await RechargeOrder.get_or_none(out_trade_no=out_trade_no).prefetch_related("team")
        if order is None:
            raise HTTPException(404, localized_message("充值订单不存在"))

        if not is_super_admin and user_id != order.user_id:
            membership = await TeamMember.filter(team_id=order.team_id, user_id=user_id, status=1).first()
            if membership is None:
                raise HTTPException(403, localized_message("无权操作该充值订单"))

        if order.payment_method.startswith("mapay_"):
            raise HTTPException(400, "码支付订单不支持模拟支付")
        await self._finish_recharge(order, f"MOCK_TXN_{uuid.uuid4().hex[:10]}")
        await order.refresh_from_db()
        current_balance = await balance.get_balance(order.team_id)
        return order, current_balance

    async def handle_mapay_notify(self, params: dict[str, str]) -> str:
        from services.system_settings import load_raw_system_settings

        try:
            gateway = MaPay.from_settings(await load_raw_system_settings())
        except MaPayError:
            return "fail"
        if not gateway.verified_success(params):
            return "fail"
        order = await RechargeOrder.get_or_none(out_trade_no=params["out_trade_no"])
        if not order or not gateway.matches_order(params, order):
            return "fail"
        # submit.php 页面跳转模式创建订单时未预存网关流水号，入账前通过上游 api.php?act=order 二次确认真实支付状态
        if order.transaction_id is None:
            try:
                confirmed = await gateway.query_order(order.out_trade_no)
            except MaPayError:
                return "fail"
            allowed_amounts = (order.amount, order.payable_amount) if order.payable_amount is not None else (order.amount,)
            if (
                confirmed.get("trade_state") != "SUCCESS"
                or confirmed.get("money") not in allowed_amounts
                or (confirmed.get("transaction_id") and confirmed["transaction_id"] != params["trade_no"])
            ):
                return "fail"
        await self._finish_recharge(order, params["trade_no"])
        return "success"

    async def handle_wechat_notify(
        self, body_bytes: bytes, headers: Any = None
    ) -> dict[str, Any]:

        ts = headers.get("wechatpay-timestamp") or headers.get("Wechatpay-Timestamp") or "" if headers else ""
        nonce = headers.get("wechatpay-nonce") or headers.get("Wechatpay-Nonce") or "" if headers else ""
        sig = headers.get("wechatpay-signature") or headers.get("Wechatpay-Signature") or "" if headers else ""
        serial = headers.get("wechatpay-serial") or headers.get("Wechatpay-Serial") or "" if headers else ""

        if not (ts and nonce and sig and serial):
            logger.error("wechat_notify_missing_signature_headers")
            return {"code": "FAIL", "message": "缺少微信签名请求头"}

        if ts and nonce and sig:
            body_str = body_bytes.decode("utf-8", errors="replace")
            if not wechat_pay_service.verify_signature(ts, nonce, body_str, sig, serial):
                logger.error("wechat_notify_signature_verification_failed")
                return {"code": "FAIL", "message": "签名验证失败"}

        try:
            data = json.loads(body_bytes.decode("utf-8"))
        except Exception as exc:
            logger.error("wechat_notify_invalid_json: %s", exc)
            return {"code": "FAIL", "message": "JSON 解析失败"}

        if not isinstance(data, dict):
            return {"code": "FAIL", "message": "无效通知"}
        resource = data.get("resource")
        if not isinstance(resource, dict):
            return {"code": "FAIL", "message": "缺少 resource"}

        try:
            decrypted = wechat_pay_service.decrypt_callback(
                ciphertext=resource.get("ciphertext", ""),
                nonce=resource.get("nonce", ""),
                associated_data=resource.get("associated_data", ""),
            )
        except Exception as exc:
            logger.error("wechat_notify_decrypt_failed: %s", exc)
            return {"code": "FAIL", "message": "密文解密失败"}

        if not isinstance(decrypted, dict):
            return {"code": "FAIL", "message": "无效通知"}
        out_trade_no = decrypted.get("out_trade_no")
        trade_state = decrypted.get("trade_state")
        transaction_id = decrypted.get("transaction_id")
        if out_trade_no and trade_state == "SUCCESS":
            order = await RechargeOrder.get_or_none(out_trade_no=out_trade_no).prefetch_related("team")
            if order:
                if order.payment_method.startswith("mapay_"):
                    return {"code": "FAIL", "message": "支付渠道不匹配"}
                try:
                    wechat_pay_service.validate_payment(decrypted, order.out_trade_no, order.amount)
                except WeChatPayError:
                    return {"code": "FAIL", "message": "支付金额不匹配或订单身份不匹配"}
                await self._finish_recharge(order, transaction_id)
                logger.info("wechat_notify_order_paid out_trade_no=%s txn=%s", out_trade_no, transaction_id)

        return {"code": "SUCCESS", "message": "成功"}

    async def handle_alipay_notify(self, form_params: dict[str, Any]) -> str:
        """处理支付宝异步通知（验签通过且金额身份一致后入账，按支付宝规范返回纯文本 success / fail）。"""
        from services.system_settings import load_raw_system_settings

        raw_cfg = await load_raw_system_settings()
        alipay_pay_service.configure_from_raw(raw_cfg)
        if not alipay_pay_service.verify_notify(form_params):
            logger.error("alipay_notify_signature_verification_failed")
            return "fail"

        out_trade_no = str(form_params.get("out_trade_no") or "").strip()
        trade_status = str(form_params.get("trade_status") or "").strip().upper()
        trade_no = str(form_params.get("trade_no") or "").strip()

        if out_trade_no and trade_status in ("TRADE_SUCCESS", "TRADE_FINISHED"):
            order = await RechargeOrder.get_or_none(out_trade_no=out_trade_no).prefetch_related("team")
            if order:
                if order.payment_method.startswith("mapay_"):
                    return "fail"
                try:
                    alipay_pay_service.validate_payment(form_params, order.out_trade_no, order.amount)
                except AlipayError:
                    logger.error("alipay_notify_amount_or_identity_mismatch out_trade_no=%s", out_trade_no)
                    return "fail"
                await self._finish_recharge(order, trade_no)
                logger.info("alipay_notify_order_paid out_trade_no=%s txn=%s", out_trade_no, trade_no)
        return "success"

    # ---- 成员 ----

    async def _ensure_team(self, team_id: int) -> Team:
        team = await Team.get_or_none(id=team_id)
        if team is None:
            raise HTTPException(status_code=404, detail=localized_message('团队不存在'))
        return team

    async def _get_membership(self, team_id: int, user_id: int) -> TeamMember:
        membership = await TeamMember.get_or_none(team_id=team_id, user_id=user_id)
        if membership is None:
            raise HTTPException(status_code=404, detail=localized_message('成员不存在'))
        return membership

    async def members(
        self,
        team_id: int,
        page: int = 1,
        page_size: int = 20,
        search: str | None = None,
        role: str | None = None,
        status: int | None = None,
        start_date: str | None = None,
        end_date: str | None = None,
        sort_by: str | None = None,
        sort_order: str | None = None,
    ) -> dict:
        team = await self._ensure_team(team_id)
        all_scope = TeamMember.filter(team_id=team_id)
        stat_rows = (
            await all_scope.group_by("status")
            .annotate(cnt=Count("id"), cost=Sum("total_cost"))
            .values("status", "cnt", "cost")
        )
        total_members = 0
        active_members = 0
        disabled_members = 0
        total_cost = Decimal("0")
        for row in stat_rows:
            cnt = int(row["cnt"] or 0)
            total_members += cnt
            total_cost += Decimal(str(row["cost"] or 0))
            if row["status"] == 1:
                active_members += cnt
            else:
                disabled_members += cnt

        base = all_scope.select_related("user")
        if search and search.strip():
            kw = search.strip()
            base = base.filter(
                Q(user__username__icontains=kw) | Q(user__nickname__icontains=kw)
            )
        if role in _ROLES:
            base = base.filter(role=role)
        if status in (0, 1):
            base = base.filter(status=status)
        base = _apply_date_range(base, "created_at", start_date, end_date)

        member_sort_map = {
            "username": "user__username",
            "nickname": "user__nickname",
            "role": "role",
            "status": "status",
            "joined_at": "created_at",
            "total_cost": "total_cost",
            "cost_limit": "cost_limit",
        }
        db_order = "id"
        if sort_by in member_sort_map and sort_order in ("asc", "desc"):
            prefix = "-" if sort_order == "desc" else ""
            db_order = f"{prefix}{member_sort_map[sort_by]}"

        total = await base.count()
        rows = await base.order_by(db_order, "id").offset((page - 1) * page_size).limit(page_size)
        items = [
            _member_out(row, row.user.username, row.user.nickname) for row in rows
        ]
        pages = (total + page_size - 1) // page_size if total else 0
        return {
            "items": items,
            "pagination": {"total": total, "page": page, "page_size": page_size, "pages": pages},
            "member_limit": team.member_limit,
            "summary": {
                "total_members": total_members,
                "active_members": active_members,
                "disabled_members": disabled_members,
                "total_cost": total_cost,
            },
        }

    async def update_member(
        self,
        team_id: int,
        user_id: int,
        operator_user_id: int,
        role: str | None = None,
        status: int | None = None,
    ) -> dict:
        if role is not None and role not in _ROLES:
            raise HTTPException(status_code=422, detail=localized_message('角色必须是 admin/creator/viewer'))
        if status is not None and status not in (0, 1):
            raise HTTPException(status_code=422, detail=localized_message('成员状态必须是 0 或 1'))
        if user_id == operator_user_id:
            raise HTTPException(status_code=400, detail=localized_message('不能修改自己的角色或状态'))
        membership = await self._get_membership(team_id, user_id)
        update_fields = ["updated_at"]
        if role is not None:
            membership.role = role
            update_fields.append("role")
        if status is not None:
            membership.status = status
            update_fields.append("status")
        await membership.save(update_fields=update_fields)
        user = await membership.user
        return _member_out(membership, user.username, user.nickname)

    async def set_member_limit(
        self,
        team_id: int,
        user_id: int,
        cost_limit: Decimal | None,
        operator_user_id: int,
    ) -> dict:
        if user_id == operator_user_id:
            raise HTTPException(status_code=400, detail=localized_message('不能设置自己的限额'))
        membership = await self._get_membership(team_id, user_id)
        if cost_limit is not None and cost_limit < 0:
            raise HTTPException(status_code=422, detail=localized_message('限额不能为负数'))
        membership.cost_limit = cost_limit
        await membership.save(update_fields=["cost_limit", "updated_at"])
        user = await membership.user
        return _member_out(membership, user.username, user.nickname)

    async def remove_member(
        self, team_id: int, user_id: int, operator_user_id: int
    ) -> None:
        if user_id == operator_user_id:
            raise HTTPException(status_code=400, detail=localized_message('不能移除自己'))
        membership = await self._get_membership(team_id, user_id)
        await membership.delete()

    async def reset_member_password(
        self, team_id: int, user_id: int, new_password: str, operator_user_id: int
    ) -> None:
        if user_id == operator_user_id:
            raise HTTPException(
                status_code=400, detail=localized_message('请到用户中心修改自己的密码')
            )
        from auth.models import QilingIdentity, User
        from auth.security import hash_password

        membership = await self._get_membership(team_id, user_id)
        user = await User.get(id=membership.user_id)
        if user.is_super_admin or await QilingIdentity.filter(user_id=user.id).exists():
            raise HTTPException(403, localized_message('该账号须自行管理登录凭证'))
        user.password_hash = hash_password(new_password)
        await user.save(update_fields=["password_hash", "updated_at"])

    # ---- 邀请链接（成员加入的唯一方式） ----

    async def create_invite(
        self, team_id: int, role: str, created_by: int | None
    ) -> dict:
        invite = await invites.create_invite(team_id, role, created_by)
        return {
            "token": invite.token,
            "team_id": invite.team_id,
            "role": invite.role,
            "expires_at": invite.expires_at,
        }

    async def invite_info(self, token: str) -> dict:
        return await invites.get_invite_info(token)

    async def join_invite(self, token: str, user) -> dict:
        return await invites.join_team_via_invite(user, token)

    # ---- 团队（超管） ----

    async def teams(
        self,
        page: int,
        page_size: int,
        search: str | None = None,
        status: int | None = None,
        start_date: str | None = None,
        end_date: str | None = None,
        sort_by: str | None = None,
        sort_order: str | None = None,
    ) -> dict:
        stat_rows = (
            await Team.all()
            .group_by("status")
            .annotate(cnt=Count("id"), bal=Sum("balance"))
            .values("status", "cnt", "bal")
        )
        active_teams = 0
        disabled_teams = 0
        archived_teams = 0
        total_balance = Decimal("0")
        for row in stat_rows:
            st = row["status"]
            cnt = int(row["cnt"] or 0)
            bal = Decimal(str(row["bal"] or 0))
            if st == ARCHIVED_TEAM_STATUS:
                archived_teams += cnt
            else:
                total_balance += bal
                if st == 1:
                    active_teams += cnt
                else:
                    disabled_teams += cnt
        total_members = await TeamMember.filter(team__status__not=ARCHIVED_TEAM_STATUS).count()

        if status is None:
            query = Team.exclude(status=ARCHIVED_TEAM_STATUS)
        elif status == -1:
            query = Team.all()
        else:
            query = Team.filter(status=status)

        if search and search.strip():
            kw = search.strip()
            matched_owners = await User.filter(
                Q(username__icontains=kw) | Q(nickname__icontains=kw)
            ).values_list("id", flat=True)
            q_filter = Q(name__icontains=kw)
            if matched_owners:
                q_filter = q_filter | Q(owner_user_id__in=list(matched_owners))
            query = query.filter(q_filter)
        query = _apply_date_range(query, "created_at", start_date, end_date)

        team_sort_map = {
            "name": "name",
            "balance": "balance",
            "status": "status",
            "created_at": "created_at",
            "member_limit": "member_limit",
        }
        total = await query.count()
        if sort_by in ("member_count", "owner") and sort_order in ("asc", "desc"):
            all_teams = await query.order_by("-id")
            all_ids = [t.id for t in all_teams]
            all_counts = {
                row["team_id"]: int(row["cnt"] or 0)
                for row in await TeamMember.filter(team_id__in=all_ids)
                .group_by("team_id")
                .annotate(cnt=Count("id"))
                .values("team_id", "cnt")
            } if all_ids else {}
            all_owner_ids = {t.owner_user_id for t in all_teams if t.owner_user_id}
            all_owners = {
                u.id: u.nickname or (u.username if not u.username.startswith("qiling-") else "")
                for u in await User.filter(id__in=list(all_owner_ids))
            } if all_owner_ids else {}
            reverse = sort_order == "desc"
            if sort_by == "member_count":
                all_teams.sort(key=lambda t: (all_counts.get(t.id, 0), t.id), reverse=reverse)
            else:
                all_teams.sort(key=lambda t: ((all_owners.get(t.owner_user_id, "") or "").lower(), t.id), reverse=reverse)
            start_idx = (page - 1) * page_size
            teams = all_teams[start_idx:start_idx + page_size]
            member_counts = all_counts
            owners = all_owners
        else:
            db_order = "-id"
            if sort_by in team_sort_map and sort_order in ("asc", "desc"):
                prefix = "-" if sort_order == "desc" else ""
                db_order = f"{prefix}{team_sort_map[sort_by]}"
            teams = await query.order_by(db_order, "-id").offset((page - 1) * page_size).limit(page_size)
            team_ids = [team.id for team in teams]
            member_counts = {
                row["team_id"]: int(row["cnt"] or 0)
                for row in await TeamMember.filter(team_id__in=team_ids)
                .group_by("team_id")
                .annotate(cnt=Count("id"))
                .values("team_id", "cnt")
            } if team_ids else {}
            owner_ids = {team.owner_user_id for team in teams if team.owner_user_id}
            owners = {
                user.id: user.nickname or (user.username if not user.username.startswith("qiling-") else "")
                for user in await User.filter(id__in=list(owner_ids))
            } if owner_ids else {}
        items = []
        for team in teams:
            count = member_counts.get(team.id, 0)
            item = _team_out(team, count)
            item["owner_username"] = owners.get(team.owner_user_id, "")
            items.append(item)
        pages = (total + page_size - 1) // page_size if total else 0
        return {
            "items": items,
            "pagination": {"total": total, "page": page, "page_size": page_size, "pages": pages},
            "summary": {
                "total_teams": active_teams + disabled_teams,
                "active_teams": active_teams,
                "disabled_teams": disabled_teams,
                "archived_teams": archived_teams,
                "total_members": total_members,
                "total_balance": total_balance,
            },
        }

    async def create_team(
        self,
        name: str,
        owner_user_id: int,
        member_limit: int | None = 3,
    ) -> Team:
        name = name.strip()
        if not name:
            raise HTTPException(status_code=422, detail=localized_message('团队名称不能为空'))
        if member_limit is not None and member_limit < 1:
            raise HTTPException(status_code=422, detail=localized_message('人员上限必须为正整数'))
        return await create_owned_team(owner_user_id, name, member_limit)

    @atomic()
    async def update_team(
        self,
        team_id: int,
        name: str | None,
        status: int | None,
        member_limit: int | None = None,
        *,
        update_member_limit: bool = False,
        owner_user_id: int | None = None,
    ) -> dict:
        team = await Team.filter(id=team_id).select_for_update().first()
        if team is None:
            raise HTTPException(404, localized_message("团队不存在"))
        require_unarchived(team)
        update_fields = ["updated_at"]
        if name is not None:
            name = name.strip()
            if not name:
                raise HTTPException(status_code=422, detail=localized_message('团队名称不能为空'))
            duplicated = await Team.filter(name=name).exclude(id=team_id).exists()
            if duplicated:
                raise HTTPException(status_code=400, detail=localized_message('团队名称已存在'))
            team.name = name
            update_fields.append("name")
        if status is not None:
            if status not in (0, 1):
                raise HTTPException(status_code=422, detail=localized_message('团队状态必须是 0 或 1'))
            team.status = status
            update_fields.append("status")
        if update_member_limit or member_limit is not None:
            if member_limit is not None and member_limit < 1:
                raise HTTPException(status_code=422, detail=localized_message('人员上限必须为正整数'))
            team.member_limit = member_limit
            update_fields.append("member_limit")
        if owner_user_id is not None and owner_user_id != team.owner_user_id:
            new_owner = await User.filter(id=owner_user_id).select_for_update().first()
            if new_owner is None:
                raise HTTPException(status_code=404, detail=localized_message('所有人用户不存在'))
            if await Team.filter(owner_user_id=new_owner.id).exclude(id=team_id).exists():
                raise HTTPException(status_code=409, detail=localized_message('每个账号只能创建一个团队'))
            team.owner_user_id = new_owner.id
            update_fields.append("owner_user_id")
            membership = await TeamMember.filter(team_id=team.id, user_id=new_owner.id).first()
            if membership is None:
                await TeamMember.create(team=team, user=new_owner, role=TeamRoleEnum.admin.value, status=1)
            elif membership.role != TeamRoleEnum.admin.value or membership.status != 1:
                membership.role = TeamRoleEnum.admin.value
                membership.status = 1
                await membership.save(update_fields=["role", "status", "updated_at"])
        await team.save(update_fields=update_fields)
        count = await TeamMember.filter(team=team).count()
        item = _team_out(team, count)
        if team.owner_user_id:
            owner = await User.get_or_none(id=team.owner_user_id)
            if owner:
                item["owner_username"] = owner.nickname or (
                    owner.username if not owner.username.startswith("qiling-") else ""
                )
        return item


team_controller = TeamController()
