"""Durable full-refund reservation and settlement, independent of HTTP handlers."""
import hashlib
from decimal import Decimal

from fastapi import HTTPException
from tortoise.timezone import now
from tortoise.transactions import in_transaction

from auth.models import BalanceTransaction, RechargeOrder, Team
from services.alipay import AlipayError, alipay_pay_service
from services.wechat_pay import WeChatPayError, wechat_pay_service


def _is_alipay_order(order: RechargeOrder) -> bool:
    return str(order.payment_method or "").startswith("alipay")


class RechargeRefundService:
    @staticmethod
    def reference(order: RechargeOrder) -> str:
        # Keep the same provider idempotency key across timeouts and process restarts.
        return "REF" + hashlib.sha256(order.out_trade_no.encode()).hexdigest()[:40]

    async def request(self, out_trade_no: str, operator_user_id: int | None, reason: str) -> RechargeOrder:
        from services.mapay import MaPay, MaPayError
        from services.system_settings import load_raw_system_settings

        raw_cfg: dict | None = None
        mapay_gateway: MaPay | None = None
        precheck = await RechargeOrder.get_or_none(out_trade_no=out_trade_no)
        if precheck is not None and str(precheck.payment_method or "").startswith("mapay_"):
            raw_cfg = await load_raw_system_settings()
            if not raw_cfg.get("mapay_refund_enabled"):
                raise HTTPException(400, "码支付订单不支持站内原路退款，请联系商户处理")
            try:
                mapay_gateway = MaPay.from_settings(raw_cfg)
            except MaPayError as exc:
                raise HTTPException(400, str(exc)) from exc

        async with in_transaction():
            order = await RechargeOrder.filter(out_trade_no=out_trade_no).select_for_update().first()
            if order is None:
                raise HTTPException(404, "充值订单不存在")
            is_mapay = str(order.payment_method or "").startswith("mapay_")
            if is_mapay and mapay_gateway is None:
                raise HTTPException(400, "码支付订单不支持站内原路退款，请联系商户处理")
            if order.status == "refunded":
                raise HTTPException(400, "该订单已完成退款，不可重复退款")
            if order.status not in {"paid", "refunding"}:
                raise HTTPException(400, "仅已支付成功的订单支持退款")
            if is_mapay:
                # 易支付 V1 无独立退款状态查询接口：同步请求网关成功后再原子扣减团队余额并标记已退款，失败不冻结团队余额。
                team = await Team.filter(id=order.team_id).select_for_update().first()
                if team is None:
                    raise HTTPException(404, "充值目标团队不存在")
                if team.balance < order.amount:
                    raise HTTPException(400, "团队余额不足，不支持退款")
                try:
                    refund_res = await mapay_gateway.create_refund(
                        out_trade_no=order.out_trade_no,
                        trade_no=order.transaction_id,
                        amount_yuan=order.payable_amount if order.payable_amount is not None else order.amount,
                    )
                except MaPayError as exc:
                    raise HTTPException(400, f"易支付原路退款失败：{exc}") from exc
                team.balance -= order.amount
                await team.save(update_fields=["balance", "updated_at"])
                await BalanceTransaction.create(
                    team=team,
                    change_amount=-order.amount,
                    balance_after=team.balance,
                    type="refund",
                    operator_user_id=operator_user_id,
                    note=f"易支付订单原路退款 (单号: {order.out_trade_no})",
                )
                order.status = "refunded"
                order.refund_id = refund_res.get("refund_id") or order.out_trade_no
                order.refund_reason = reason or "管理员退款"
                order.refunded_at = now()
                await order.save(update_fields=["status", "refund_id", "refund_reason", "refunded_at", "updated_at"])
                return order

            channel_label = "支付宝" if _is_alipay_order(order) else "微信"
            if order.status == "paid":
                team = await Team.filter(id=order.team_id).select_for_update().first()
                if team is None:
                    raise HTTPException(404, "充值目标团队不存在")
                if team.balance < order.amount:
                    raise HTTPException(400, "团队余额不足，不支持退款")
                team.balance -= order.amount
                await team.save(update_fields=["balance", "updated_at"])
                await BalanceTransaction.create(team=team, change_amount=-order.amount,
                    balance_after=team.balance, type="refund", operator_user_id=operator_user_id,
                    note=f"{channel_label}订单退款预留 (单号: {order.out_trade_no})")
                order.status = "refunding"
                order.refund_reason = reason or "管理员退款"
                await order.save(update_fields=["status", "refund_reason", "updated_at"])
        # The reservation survives a process crash or an ambiguous provider response.
        try:
            if _is_alipay_order(order):
                result = await alipay_pay_service.create_refund(
                    out_trade_no=order.out_trade_no,
                    out_refund_no=self.reference(order),
                    amount_yuan=order.amount,
                    reason=order.refund_reason,
                )
            else:
                result = await wechat_pay_service.create_refund(
                    out_trade_no=order.out_trade_no,
                    out_refund_no=self.reference(order),
                    amount_yuan=order.amount,
                    total_yuan=order.amount,
                    reason=order.refund_reason,
                )
            await self.settle(order, result)
        except (WeChatPayError, AlipayError, ValueError):
            # Keep funds reserved; explicit sync queries the same refund before a retry.
            pass
        await order.refresh_from_db()
        return order

    async def sync(self, order: RechargeOrder) -> None:
        try:
            if _is_alipay_order(order):
                result = await alipay_pay_service.query_refund(order.out_trade_no, self.reference(order))
            else:
                result = await wechat_pay_service.query_refund(self.reference(order))
            await self.settle(order, result)
        except (WeChatPayError, AlipayError, ValueError):
            pass
        await order.refresh_from_db()

    async def settle(self, order: RechargeOrder, result: dict) -> None:
        status = result.get("status")
        if status not in {"SUCCESS", "PROCESSING", "CLOSED", "ABNORMAL"}:
            raise ValueError("Invalid refund status")
        async with in_transaction():
            locked = await RechargeOrder.filter(id=order.id).select_for_update().first()
            if locked is None or locked.status != "refunding":
                return
            if result.get("refund_id"):
                locked.refund_id = result["refund_id"]
            if status == "SUCCESS":
                locked.status = "refunded"
                locked.refunded_at = now()
            elif status == "CLOSED":
                channel_label = "支付宝" if _is_alipay_order(locked) else "微信"
                team = await Team.filter(id=locked.team_id).select_for_update().get()
                team.balance += Decimal(locked.amount)
                await team.save(update_fields=["balance", "updated_at"])
                await BalanceTransaction.create(team=team, change_amount=locked.amount,
                    balance_after=team.balance, type="adjustment",
                    note=f"{channel_label}退款关闭退回预留 (单号: {locked.out_trade_no})")
                locked.status = "refund_closed"
            # ABNORMAL still holds funds in provider's intermediate account.
            await locked.save(update_fields=["status", "refund_id", "refunded_at", "updated_at"])


recharge_refunds = RechargeRefundService()
