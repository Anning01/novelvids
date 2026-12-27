"""通用易支付（EasyPay / 彩虹易支付 / 码支付 V1）协议服务。每次请求使用同一份配置快照。"""
import hashlib
import hmac
import ipaddress
import json
import re
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any
from urllib.parse import urlencode, urlsplit, urlunsplit

import httpx


NOTIFY_PATH = "/api/team/balance/recharge/mapay/notify"
EPAY_NOTIFY_ALIAS_PATH = "/api/team/balance/recharge/epay/notify"
ALLOWED_NOTIFY_PATHS = frozenset({NOTIFY_PATH, EPAY_NOTIFY_ALIAS_PATH})
DEFAULT_API_BASE = "https://pay.mapay.cn/xpay/epay"
ORDER_URL = f"{DEFAULT_API_BASE}/mapi.php"

# Sub2API #7875 / #7881: 仅允许标准易支付异步通知的 10 个字段进入验签，
# 拒绝 return_url / notify_url / clientip / device / cid 等下单字段混入回调，防止未转义签名串重放伪造。
NOTIFY_ALLOWED_PARAMS = frozenset({
    "pid",
    "trade_no",
    "out_trade_no",
    "type",
    "name",
    "money",
    "trade_status",
    "param",
    "sign",
    "sign_type",
})


class MaPayError(ValueError):
    pass


# 同额并发时免签/码支付网关可能按分上调。此上限仅用于创建，回调与查单必须精确匹配。
MAX_PAY_ADJUSTMENT = Decimal("0.05")


def _parse_money(value: str) -> Decimal | None:
    cleaned = (value or "").strip()
    if not re.fullmatch(r"[0-9]{1,16}(?:\.[0-9]{1,2})?", cleaned):
        return None
    return Decimal(cleaned)


def _is_forbidden_host(hostname: str) -> bool:
    host = (hostname or "").strip().lower().rstrip(".")
    if not host or host == "localhost" or host.endswith((".localhost", ".local", ".internal")):
        return True
    try:
        ip = ipaddress.ip_address(host)
        return (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_multicast
            or ip.is_reserved
            or ip.is_unspecified
        )
    except ValueError:
        return False


def _valid_url(value: str, schemes: set[str], *, block_private_host: bool = False) -> bool:
    if not value or len(value) > 512 or re.search(r"[\s\\\x00-\x1f]", value):
        return False
    try:
        url = urlsplit(value)
        if not (url.scheme in schemes and url.hostname and not url.username and not url.password):
            return False
        if block_private_host and _is_forbidden_host(url.hostname):
            return False
        return True
    except ValueError:
        return False


def normalize_api_base(raw_base: str) -> str:
    """归一化易支付网关根地址，自动剥离末尾误填的 /submit.php、/mapi.php、/api.php。"""
    base = (raw_base or "").strip()
    if not base:
        return DEFAULT_API_BASE
    try:
        parsed = urlsplit(base)
    except ValueError:
        return base.rstrip("/")
    if not parsed.scheme or not parsed.netloc:
        return base.rstrip("/")
    path = parsed.path.rstrip("/")
    lower_path = path.lower()
    for suffix in ("/submit.php", "/mapi.php", "/api.php"):
        if lower_path.endswith(suffix):
            path = path[: -len(suffix)].rstrip("/")
            break
    return urlunsplit((parsed.scheme.lower(), parsed.netloc, path, "", "")).rstrip("/")


def canonicalize_return_url(raw_return_url: str, raw_site_url: str = "") -> str:
    """生成不含查询参数的纯净同步回跳地址，防止查询串中的 & 污染未转义签名串。"""
    candidate = (raw_return_url or "").strip()
    if not candidate and (raw_site_url or "").strip():
        site = (raw_site_url or "").strip().rstrip("/")
        if _valid_url(site, {"https", "http"}):
            candidate = f"{site}/"
    if not candidate:
        return ""
    if not _valid_url(candidate, {"https", "http"}):
        raise MaPayError("请填写有效的易支付同步跳转地址（HTTP/HTTPS）")
    parsed = urlsplit(candidate)
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path or "/", "", ""))


def resolve_returned_ref(api_base: str, ref: str) -> str:
    """将网关返回的根相对路径（/api/pay/...）或协议相对路径（//...）按 api_base 补全。"""
    trimmed = (ref or "").strip()
    if not trimmed:
        return ""
    if trimmed.startswith("//"):
        base_parts = urlsplit((api_base or "").strip())
        return f"{base_parts.scheme}:{trimmed}" if base_parts.scheme else trimmed
    if not trimmed.startswith("/"):
        return trimmed
    base_parts = urlsplit((api_base or "").strip())
    if not base_parts.scheme or not base_parts.netloc:
        return trimmed
    return f"{base_parts.scheme}://{base_parts.netloc}{trimmed}"


def sanitize_client_ip(raw_ip: str | None) -> str:
    """严格校验客户端 IP 字面量，防止伪造 X-Forwarded-For 注入签名分隔符。"""
    candidate = (raw_ip or "").split(",")[0].strip()
    if candidate:
        try:
            return str(ipaddress.ip_address(candidate))
        except ValueError:
            pass
    return "127.0.0.1"


def _json_scalar(value: Any) -> str:
    if value is None or isinstance(value, (dict, list, bool)):
        return ""
    return str(value).strip()


def _pick_field(top: dict[str, Any], nested: dict[str, Any], key: str) -> Any:
    val = top.get(key)
    if val is not None and val != "":
        return val
    return nested.get(key)


@dataclass(frozen=True)
class MaPay:
    pid: str
    key: str = field(repr=False)
    notify_url: str
    api_base: str = DEFAULT_API_BASE
    payment_mode: str = "mapi"  # "mapi" (API 扫码优先) | "submit" (前台收银台跳转)
    return_url: str = ""
    wxpay_cid: str = ""
    alipay_cid: str = ""
    refund_enabled: bool = False

    @classmethod
    def from_settings(cls, raw: dict) -> "MaPay":
        pid = str(raw.get("mapay_pid") or "").strip()
        key = str(raw.get("mapay_key") or "").strip()
        notify = str(raw.get("mapay_notify_url") or "").strip()
        raw_base = str(raw.get("mapay_api_base") or "").strip()
        api_base = normalize_api_base(raw_base) if raw_base else DEFAULT_API_BASE
        payment_mode = str(raw.get("mapay_payment_mode") or "mapi").strip().lower()
        if payment_mode not in {"mapi", "submit"}:
            payment_mode = "mapi"
        wxpay_cid = str(raw.get("mapay_wxpay_cid") or "").strip()
        alipay_cid = str(raw.get("mapay_alipay_cid") or "").strip()
        if (wxpay_cid and not re.fullmatch(r"[0-9A-Za-z_-]{1,32}", wxpay_cid)) or (
            alipay_cid and not re.fullmatch(r"[0-9A-Za-z_-]{1,32}", alipay_cid)
        ):
            raise MaPayError("易支付渠道 ID 格式无效")
        if not re.fullmatch(r"[1-9][0-9]{0,19}", pid) or not key:
            raise MaPayError("请填写易支付商户 ID 和商户密钥")
        if not _valid_url(api_base, {"https"}, block_private_host=True):
            raise MaPayError("请填写有效的易支付 HTTPS 网关地址")
        notify_parts = urlsplit(notify) if _valid_url(notify, {"https"}) else None
        if notify_parts is None or notify_parts.query or notify_parts.fragment or notify_parts.path not in ALLOWED_NOTIFY_PATHS:
            raise MaPayError("请生成正确的易支付 HTTPS 异步通知地址")
        return_url = canonicalize_return_url(
            str(raw.get("mapay_return_url") or ""),
            str(raw.get("site_url") or ""),
        )
        return cls(
            pid=pid,
            key=key,
            notify_url=notify,
            api_base=api_base,
            payment_mode=payment_mode,
            return_url=return_url,
            wxpay_cid=wxpay_cid,
            alipay_cid=alipay_cid,
            refund_enabled=bool(raw.get("mapay_refund_enabled", False)),
        )

    @property
    def mapi_url(self) -> str:
        return f"{self.api_base}/mapi.php"

    @property
    def submit_url(self) -> str:
        return f"{self.api_base}/submit.php"

    @property
    def api_url(self) -> str:
        return f"{self.api_base}/api.php"

    def _cid_for(self, channel: str) -> str:
        return self.alipay_cid if channel == "alipay" else self.wxpay_cid

    def sign(self, params: dict[str, str]) -> str:
        # 彩虹易支付 V1 要求按字段名 ASCII 排序，拼接未做 URL 编码的原始值，空值与 sign/sign_type 不参与签名。
        pairs = (f"{k}={v}" for k, v in sorted(params.items()) if v != "" and v is not None and k not in {"sign", "sign_type"})
        return hashlib.md5(("&".join(pairs) + self.key).encode("utf-8")).hexdigest()

    async def create_order(
        self,
        out_trade_no: str,
        amount: Decimal,
        channel: str,
        *,
        client_ip: str = "127.0.0.1",
        is_mobile: bool = False,
        subject: str = "团队充值",
    ) -> dict[str, str | None]:
        if amount != amount.quantize(Decimal("0.01")):
            raise MaPayError("充值金额最多保留两位小数")
        clean_subject = (subject or "团队充值").replace("&", " ").replace("=", " ").strip()[:64] or "团队充值"
        cid = self._cid_for(channel)

        if self.payment_mode == "submit":
            params: dict[str, str] = {
                "pid": self.pid,
                "type": channel,
                "out_trade_no": out_trade_no,
                "notify_url": self.notify_url,
                "name": clean_subject,
                "money": f"{amount:.2f}",
            }
            if self.return_url:
                params["return_url"] = self.return_url
            if cid:
                params["cid"] = cid
            if is_mobile:
                params["device"] = "mobile"
            params["sign"] = self.sign(params)
            params["sign_type"] = "MD5"
            checkout_url = f"{self.submit_url}?{urlencode(params)}"
            return {
                "code_url": checkout_url,
                "transaction_id": None,
                "payable_amount": f"{amount:.2f}",
                "payment_method": f"mapay_{channel}_page",
            }

        params = {
            "pid": self.pid,
            "type": channel,
            "out_trade_no": out_trade_no,
            "notify_url": self.notify_url,
            "name": clean_subject,
            "money": f"{amount:.2f}",
            "clientip": sanitize_client_ip(client_ip),
        }
        if self.return_url:
            params["return_url"] = self.return_url
        if cid:
            params["cid"] = cid
        if is_mobile:
            params["device"] = "mobile"
        params["sign"] = self.sign(params)
        params["sign_type"] = "MD5"

        try:
            async with httpx.AsyncClient(timeout=15) as client:
                response = await client.post(self.mapi_url, data=params)
                response.raise_for_status()
                data = response.json(parse_float=Decimal)
        except (httpx.HTTPError, ValueError):
            raise MaPayError("暂时无法连接易支付网关，请稍后重试") from None
        if not isinstance(data, dict) or str(data.get("code")) != "1":
            msg = str(data.get("msg") or "").strip()[:120] if isinstance(data, dict) else ""
            raise MaPayError(f"易支付下单失败：{msg}" if msg else "易支付下单失败，请检查商户配置和支付渠道")
        trade_no = str(data.get("trade_no") or "").strip()
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", trade_no):
            raise MaPayError("易支付未返回有效订单号")
        payable = _parse_money(str(data["money"])) if "money" in data else amount
        if payable is None or not amount <= payable <= amount + MAX_PAY_ADJUSTMENT:
            raise MaPayError("易支付实需金额异常，请等待已有订单过期后再试")

        raw_pay_url = str(data.get("payurl2") or data.get("payurl") or "") if is_mobile else str(data.get("payurl") or "")
        pay_url = resolve_returned_ref(self.api_base, raw_pay_url)
        qr_url = resolve_returned_ref(self.api_base, str(data.get("qrcode") or ""))
        url_scheme = resolve_returned_ref(self.api_base, str(data.get("urlscheme") or ""))

        # 桌面浏览器遇到 alipays:// / weixin:// 深链若新开标签页会留空白页；同时存在 qrcode 时优先展示二维码。
        redirect = bool(pay_url)
        url = pay_url or qr_url or url_scheme
        schemes = {"https"} if pay_url else {"https", "weixin", "wxp", "alipays", "alipay"}
        if not _valid_url(url, schemes):
            raise MaPayError("易支付未返回有效支付链接")
        return {
            "code_url": url,
            "transaction_id": trade_no,
            "payable_amount": f"{payable:.2f}",
            "payment_method": f"mapay_{channel}" + ("_page" if redirect else ""),
        }

    async def query_order(self, out_trade_no: str) -> dict[str, Any]:
        """调用 api.php?act=order 主动查询网关真实支付状态；任何网络异常均剥离 URL 防止泄露商户密钥。"""
        clean_no = (out_trade_no or "").strip()
        if not clean_no:
            raise MaPayError("缺少商户订单号")
        query_params = {
            "act": "order",
            "pid": self.pid,
            "key": self.key,
            "out_trade_no": clean_no,
        }
        # 彩虹易支付与 ZPay 仅从 $_GET 读取 act=order，部分二开分支读取 $_POST；同时传 query 与 form 保证全兼容。
        endpoint = f"{self.api_url}?{urlencode(query_params)}"
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                response = await client.post(endpoint, data=query_params)
                response.raise_for_status()
                data = response.json(parse_float=Decimal)
        except (httpx.HTTPError, ValueError, json.JSONDecodeError):
            # from None 彻底截断底层 httpx.RequestError 中携带含 key 查询串的 request.url
            raise MaPayError("暂时无法查询易支付订单状态") from None
        if not isinstance(data, dict):
            raise MaPayError("易支付查单响应格式异常")
        code = data.get("code")
        if code is not None and str(code).strip() != "1":
            msg = str(data.get("msg") or "").strip()[:120]
            raise MaPayError(msg or "易支付未查到该订单")
        nested = data.get("data") if isinstance(data.get("data"), dict) else {}
        echoed_out = _json_scalar(_pick_field(data, nested, "out_trade_no"))
        if echoed_out and echoed_out != clean_no:
            raise MaPayError("易支付查单返回订单号不匹配")

        trade_status = _json_scalar(_pick_field(data, nested, "trade_status"))
        raw_status = _json_scalar(_pick_field(data, nested, "status"))
        is_paid = trade_status == "TRADE_SUCCESS" or (not trade_status and raw_status == "1")
        raw_money = _json_scalar(_pick_field(data, nested, "money"))
        trade_no = _json_scalar(_pick_field(data, nested, "trade_no"))
        return {
            "trade_state": "SUCCESS" if is_paid else "NOTPAY",
            "transaction_id": trade_no if re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", trade_no) else "",
            "money": _parse_money(raw_money) if raw_money else None,
        }

    async def create_refund(self, *, out_trade_no: str, trade_no: str | None, amount_yuan: Decimal) -> dict[str, str]:
        """调用 api.php?act=refund 发起在线原路退款（仅在商户与后台均开启 API 退款时使用）。"""
        attempts: list[tuple[dict[str, str], str]] = []
        base = {
            "pid": self.pid,
            "key": self.key,
            "money": f"{amount_yuan:.2f}",
        }
        clean_out = (out_trade_no or "").strip()
        clean_trade = (trade_no or "").strip()
        if clean_trade:
            attempts.append(({**base, "trade_no": clean_trade}, clean_trade))
        if clean_out:
            attempts.append(({**base, "out_trade_no": clean_out}, clean_out))
        if not attempts:
            raise MaPayError("缺少退款订单标识")

        endpoint = f"{self.api_url}?act=refund"
        first_error: str | None = None
        for payload, ref_id in attempts:
            try:
                async with httpx.AsyncClient(timeout=12) as client:
                    response = await client.post(endpoint, data=payload)
                    response.raise_for_status()
                    data = response.json()
            except (httpx.HTTPError, ValueError, json.JSONDecodeError):
                raise MaPayError("暂时无法连接易支付退款接口") from None
            if isinstance(data, dict) and str(data.get("code")).strip() == "1":
                return {"status": "SUCCESS", "refund_id": ref_id}
            msg = str(data.get("msg") or "").strip()[:120] if isinstance(data, dict) else ""
            if first_error is None:
                first_error = msg or "上游易支付拒绝了退款请求"
            lower_msg = msg.lower()
            if not any(token in msg or token in lower_msg for token in ("不存在", "not found", "not exist")):
                break
        raise MaPayError(first_error or "易支付退款失败")

    def verified_success(self, params: dict[str, str]) -> bool:
        if not params or any(k not in NOTIFY_ALLOWED_PARAMS for k in params):
            return False
        for k, v in params.items():
            if not isinstance(v, str):
                return False
            if k != "name" and ("&" in v or "=" in v):
                return False
        signature = params.get("sign", "").strip().lower()
        return (
            params.get("sign_type", "MD5").upper() == "MD5"
            and params.get("pid") == self.pid
            and params.get("type") in {"wxpay", "alipay"}
            and params.get("trade_status") == "TRADE_SUCCESS"
            and bool(params.get("out_trade_no") and re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", params.get("trade_no", "")))
            and bool(re.fullmatch(r"[a-f0-9]{32}", signature))
            and hmac.compare_digest(self.sign(params), signature)
        )

    @staticmethod
    def matches_order(params: dict[str, str], order) -> bool:
        method = "mapay_" + params["type"]
        money = _parse_money(params.get("money", ""))
        allowed_amounts = (order.amount, order.payable_amount) if order.payable_amount is not None else (order.amount,)
        txn_matches = (order.transaction_id is None) or (order.transaction_id == params["trade_no"])
        return (
            order.payment_method in {method, method + "_page"}
            and order.out_trade_no == params["out_trade_no"]
            and txn_matches
            and money is not None
            and money in allowed_amounts
        )
