"""MaPay 易支付 V1 接口。每次请求使用同一份配置快照。"""
import hashlib
import hmac
import re
from dataclasses import dataclass, field
from decimal import Decimal
from urllib.parse import urlsplit

import httpx


NOTIFY_PATH = "/api/team/balance/recharge/mapay/notify"
ORDER_URL = "https://pay.mapay.cn/xpay/epay/mapi.php"


class MaPayError(ValueError):
    pass


# 同额并发时网关可能按分上调。此上限仅用于创建，回调必须精确匹配。
MAX_PAY_ADJUSTMENT = Decimal("0.05")


def _parse_money(value: str) -> Decimal | None:
    if not re.fullmatch(r"[0-9]{1,16}(?:\.[0-9]{1,2})?", value):
        return None
    return Decimal(value)


def _valid_url(value: str, schemes: set[str]) -> bool:
    if not value or len(value) > 512 or re.search(r"[\s\\\x00-\x1f]", value):
        return False
    try:
        url = urlsplit(value)
        return bool(url.scheme in schemes and url.hostname and not url.username and not url.password)
    except ValueError:
        return False


@dataclass(frozen=True)
class MaPay:
    pid: str
    key: str = field(repr=False)
    notify_url: str

    @classmethod
    def from_settings(cls, raw: dict) -> "MaPay":
        pid = str(raw.get("mapay_pid") or "").strip()
        key = str(raw.get("mapay_key") or "").strip()
        notify = str(raw.get("mapay_notify_url") or "").strip()
        if not re.fullmatch(r"[1-9][0-9]{0,19}", pid) or not key:
            raise MaPayError("请填写码支付商户 ID 和商户密钥")
        if not _valid_url(notify, {"https"}) or not notify.endswith(NOTIFY_PATH) or urlsplit(notify).path != NOTIFY_PATH:
            raise MaPayError("请生成正确的码支付 HTTPS 异步通知地址")
        return cls(pid, key, notify)

    def sign(self, params: dict[str, str]) -> str:
        # V1 要求按字段名排序，使用未做 URL 编码的原始值。
        pairs = (f"{k}={v}" for k, v in sorted(params.items()) if v and k not in {"sign", "sign_type"})
        return hashlib.md5(("&".join(pairs) + self.key).encode()).hexdigest()

    async def create_order(self, out_trade_no: str, amount: Decimal, channel: str) -> dict[str, str]:
        if amount != amount.quantize(Decimal("0.01")):
            raise MaPayError("充值金额最多保留两位小数")
        params = {
            "pid": self.pid, "type": channel, "out_trade_no": out_trade_no,
            "notify_url": self.notify_url, "name": "团队充值", "money": f"{amount:.2f}",
            "sign_type": "MD5",
        }
        params["sign"] = self.sign(params)
        try:
            async with httpx.AsyncClient(timeout=15) as client:
                response = await client.post(ORDER_URL, data=params)
                response.raise_for_status()
                data = response.json(parse_float=Decimal)
        except (httpx.HTTPError, ValueError) as exc:
            raise MaPayError("暂时无法连接码支付，请稍后重试") from exc
        if not isinstance(data, dict) or str(data.get("code")) != "1":
            raise MaPayError("码支付下单失败，请检查商户配置和支付渠道")
        trade_no = str(data.get("trade_no") or "")
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", trade_no):
            raise MaPayError("码支付未返回有效订单号")
        payable = _parse_money(str(data["money"])) if "money" in data else amount
        if payable is None or not amount <= payable <= amount + MAX_PAY_ADJUSTMENT:
            raise MaPayError("码支付实需金额异常，请等待已有订单过期后再试")
        # A URL scheme such as alipays:// is an app deep link, not a browser
        # checkout page. Prefer the provider's QR payload when both are
        # present, so desktop browsers render a scannable code instead of
        # navigating to an unsupported scheme and showing a blank tab.
        pay_url = str(data.get("payurl") or "")
        qr_url = str(data.get("qrcode") or "")
        url_scheme = str(data.get("urlscheme") or "")
        redirect = bool(pay_url)
        url = pay_url or qr_url or url_scheme
        schemes = {"https"} if pay_url else {"https", "weixin", "alipays", "alipay"}
        if not _valid_url(url, schemes):
            raise MaPayError("码支付未返回有效支付链接")
        return {
            "code_url": url, "transaction_id": trade_no, "payable_amount": f"{payable:.2f}",
            "payment_method": f"mapay_{channel}" + ("_page" if redirect else ""),
        }

    def verified_success(self, params: dict[str, str]) -> bool:
        signature = params.get("sign", "")
        return (
            params.get("sign_type", "MD5") == "MD5"
            and params.get("pid") == self.pid
            and params.get("type") in {"wxpay", "alipay"}
            and params.get("trade_status") == "TRADE_SUCCESS"
            and bool(params.get("out_trade_no") and params.get("trade_no"))
            and bool(re.fullmatch("[a-f0-9]{32}", signature))
            and hmac.compare_digest(self.sign(params), signature)
        )

    @staticmethod
    def matches_order(params: dict[str, str], order) -> bool:
        method = "mapay_" + params["type"]
        money = _parse_money(params.get("money", ""))
        return (
            order.payment_method in {method, method + "_page"}
            and order.out_trade_no == params["out_trade_no"]
            and order.transaction_id == params["trade_no"]
            and money is not None
            and money in (order.amount, order.payable_amount)
        )
