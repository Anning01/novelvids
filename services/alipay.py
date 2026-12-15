"""支付宝开放平台 RSA2 服务封装（支持当面付扫码 precreate、电脑网站收银台 page.pay、查单、退款与异步回调验签）。"""

from __future__ import annotations

import base64
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
import logging
import textwrap
from typing import Any
from urllib.parse import urlencode
import uuid

import httpx
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.primitives.serialization import load_pem_private_key, load_pem_public_key

from config import settings

logger = logging.getLogger(__name__)

_CST = timezone(timedelta(hours=8))


def _normalize_rsa_pem(raw_key: str, kind: str) -> bytes | None:
    """兼容完整 PEM 格式与支付宝密钥生成工具输出的单行裸 Base64 PKCS8/SPKI 密钥。"""
    cleaned = (raw_key or "").strip()
    if not cleaned:
        return None
    if "-----BEGIN " in cleaned:
        return cleaned.encode("utf-8")
    compact = "".join(cleaned.split())
    wrapped = "\n".join(textwrap.wrap(compact, 64))
    header = "PRIVATE KEY" if kind == "private" else "PUBLIC KEY"
    return f"-----BEGIN {header}-----\n{wrapped}\n-----END {header}-----".encode("utf-8")


def _clean_subject(text: str) -> str:
    if not text:
        return "团队余额充值"
    return "".join(ch for ch in text if ord(ch) <= 0xFFFF).strip()[:120] or "团队余额充值"


class AlipayError(RuntimeError):
    """支付宝调用或验签异常。"""


class AlipayService:
    """支付宝 OpenAPI 2.0 (RSA2 / SHA256WithRSA) 客户端。"""

    DEFAULT_GATEWAY = "https://openapi.alipay.com/gateway.do"

    def __init__(self) -> None:
        self.enabled: bool = False
        self.mode: str = "precreate"  # "precreate" | "page"
        self.app_id: str = ""
        self.private_key_raw: str = ""
        self.public_key_raw: str = ""
        self.gateway: str = self.DEFAULT_GATEWAY
        self.notify_url: str = ""
        self.return_url: str = ""
        self.site_url: str = ""
        self.api_endpoint: str = ""
        self._private_key: Any = None
        self._public_key: Any = None

    def configure_from_raw(self, raw: dict[str, Any]) -> None:
        self.enabled = bool(raw.get("alipay_enabled"))
        mode = str(raw.get("alipay_mode") or "precreate").strip().lower()
        self.mode = "page" if mode == "page" else "precreate"
        self.app_id = str(raw.get("alipay_app_id") or "").strip()
        self.private_key_raw = str(raw.get("alipay_private_key") or "").strip()
        self.public_key_raw = str(raw.get("alipay_public_key") or "").strip()
        self.gateway = str(raw.get("alipay_gateway") or self.DEFAULT_GATEWAY).strip() or self.DEFAULT_GATEWAY
        self.notify_url = str(raw.get("alipay_notify_url") or "").strip()
        self.return_url = str(raw.get("alipay_return_url") or "").strip()
        self.site_url = str(raw.get("site_url") or "").strip().rstrip("/")
        self.api_endpoint = str(raw.get("api_endpoint") or "").strip().rstrip("/")
        self._private_key = self._load_private_key()
        self._public_key = self._load_public_key()

    def _load_private_key(self) -> Any:
        pem = _normalize_rsa_pem(self.private_key_raw, "private")
        if not pem:
            return None
        try:
            return load_pem_private_key(pem, password=None)
        except Exception as exc:
            logger.warning("alipay_load_private_key_failed: %s", exc)
            return None

    def _load_public_key(self) -> Any:
        pem = _normalize_rsa_pem(self.public_key_raw, "public")
        if not pem:
            return None
        try:
            return load_pem_public_key(pem)
        except Exception as exc:
            logger.warning("alipay_load_public_key_failed: %s", exc)
            return None

    def is_configured(self) -> bool:
        return bool(self.app_id and self._private_key and self._public_key)

    def missing_configs(self) -> list[str]:
        missing: list[str] = []
        if not self.app_id:
            missing.append("支付宝应用 AppID")
        if not self._private_key:
            missing.append("应用私钥 (RSA2 / PKCS8)")
        if not self._public_key:
            missing.append("支付宝公钥")
        return missing

    def _effective_notify_url(self) -> str:
        if self.notify_url:
            return self.notify_url
        if self.api_endpoint:
            return f"{self.api_endpoint}/api/payment/alipay/notify"
        return ""

    def _effective_return_url(self) -> str:
        if self.return_url:
            return self.return_url
        if self.site_url:
            return f"{self.site_url}/#/orders"
        return ""

    def sign_params(self, params: dict[str, Any]) -> str:
        if not self._private_key:
            raise AlipayError("支付宝应用私钥未配置或格式无效")
        items = [
            f"{k}={v}"
            for k, v in sorted(params.items(), key=lambda kv: kv[0])
            if k != "sign" and v is not None and str(v) != ""
        ]
        sign_content = "&".join(items)
        sig = self._private_key.sign(
            sign_content.encode("utf-8"),
            padding.PKCS1v15(),
            hashes.SHA256(),
        )
        return base64.b64encode(sig).decode("utf-8")

    def verify_notify(self, params: dict[str, Any]) -> bool:
        """验证支付宝异步通知签名（剔除 sign 与 sign_type 后按 ASCII 字典序拼接验签）。"""
        if not self._public_key:
            logger.error("alipay_verify_notify_missing_public_key")
            return False
        signature = str(params.get("sign") or "").strip()
        if not signature:
            return False
        items = [
            f"{k}={v}"
            for k, v in sorted(params.items(), key=lambda kv: kv[0])
            if k not in ("sign", "sign_type") and v is not None and str(v) != ""
        ]
        content = "&".join(items)
        try:
            sig_bytes = base64.b64decode(signature)
            self._public_key.verify(
                sig_bytes,
                content.encode("utf-8"),
                padding.PKCS1v15(),
                hashes.SHA256(),
            )
            return True
        except (InvalidSignature, Exception) as exc:
            logger.error("alipay_verify_notify_failed: %s", exc)
            return False

    def _common_params(self, method: str, biz_content: dict[str, Any], *, include_return: bool = False) -> dict[str, str]:
        params: dict[str, str] = {
            "app_id": self.app_id,
            "method": method,
            "format": "JSON",
            "charset": "utf-8",
            "sign_type": "RSA2",
            "timestamp": datetime.now(_CST).strftime("%Y-%m-%d %H:%M:%S"),
            "version": "1.0",
            "biz_content": json.dumps(biz_content, ensure_ascii=False, separators=(",", ":")),
        }
        notify = self._effective_notify_url()
        if notify:
            params["notify_url"] = notify
        if include_return:
            ret = self._effective_return_url()
            if ret:
                params["return_url"] = ret
        params["sign"] = self.sign_params(params)
        return params

    async def create_order(
        self,
        *,
        out_trade_no: str,
        amount_yuan: Decimal,
        subject: str,
        timeout_minutes: int = 15,
    ) -> dict[str, Any]:
        """创建支付宝充值单：
        - precreate 模式：返回 {"code_url": qr_code, "payment_method": "alipay_precreate"}
        - page 模式：返回 {"code_url": signed_redirect_url, "payment_method": "alipay_page"}
        """
        total_str = f"{Decimal(str(amount_yuan)):.2f}"
        if Decimal(total_str) <= 0:
            raise AlipayError("充值金额必须大于零")

        if settings.WECHAT_PAY_MOCK and not self.is_configured():
            method_tag = "alipay_page" if self.mode == "page" else "alipay_precreate"
            return {
                "code_url": f"https://qr.alipay.com/mock_{out_trade_no}",
                "payment_method": method_tag,
                "mock": True,
            }

        if not self.is_configured():
            missing = "、".join(self.missing_configs())
            raise AlipayError(f"支付宝商户配置未就绪，缺少：{missing}")

        clean_subj = _clean_subject(subject)
        timeout_expr = f"{max(1, min(int(timeout_minutes or 15), 120))}m"

        if self.mode == "page":
            biz = {
                "out_trade_no": out_trade_no,
                "product_code": "FAST_INSTANT_TRADE_PAY",
                "total_amount": total_str,
                "subject": clean_subj,
                "timeout_express": timeout_expr,
            }
            params = self._common_params("alipay.trade.page.pay", biz, include_return=True)
            sep = "&" if "?" in self.gateway else "?"
            return {
                "code_url": f"{self.gateway}{sep}{urlencode(params)}",
                "payment_method": "alipay_page",
            }

        biz = {
            "out_trade_no": out_trade_no,
            "total_amount": total_str,
            "subject": clean_subj,
            "timeout_express": timeout_expr,
        }
        params = self._common_params("alipay.trade.precreate", biz)
        data = await self._execute_openapi("alipay_trade_precreate_response", params)
        qr_code = str(data.get("qr_code") or "").strip()
        if not qr_code:
            raise AlipayError("支付宝当面付未返回有效二维码链接")
        return {
            "code_url": qr_code,
            "payment_method": "alipay_precreate",
        }

    async def _execute_openapi(self, response_key: str, params: dict[str, str]) -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=15) as client:
            try:
                resp = await client.post(
                    self.gateway,
                    data=params,
                    headers={"Content-Type": "application/x-www-form-urlencoded;charset=utf-8"},
                )
            except httpx.HTTPError as exc:
                logger.error("alipay_request_error: %s", exc)
                raise AlipayError("网络请求支付宝网关失败") from exc

        try:
            payload = resp.json()
        except Exception as exc:
            raise AlipayError(f"支付宝网关响应解析失败（HTTP {resp.status_code}）") from exc

        body = payload.get(response_key)
        if not isinstance(body, dict):
            err_body = payload.get("error_response") if isinstance(payload, dict) else None
            msg = (err_body or {}).get("sub_msg") or (err_body or {}).get("msg") or "未知网关错误"
            raise AlipayError(f"支付宝接口调用失败：{msg}")

        code = str(body.get("code") or "")
        if code != "10000":
            msg = str(body.get("sub_msg") or body.get("msg") or f"错误码 {code}")
            raise AlipayError(f"支付宝返回错误：{msg}")
        return body

    def validate_payment(self, payload: dict[str, Any], out_trade_no: str, amount: Decimal) -> None:
        got_trade_no = str(payload.get("out_trade_no") or "").strip()
        got_txn = str(payload.get("trade_no") or payload.get("transaction_id") or "").strip()
        app_id = str(payload.get("app_id") or "").strip()
        try:
            got_amount = Decimal(str(payload.get("total_amount") or "0")).quantize(Decimal("0.01"))
        except Exception:
            got_amount = Decimal("-1")
        expected = Decimal(str(amount)).quantize(Decimal("0.01"))
        if (
            got_trade_no != out_trade_no
            or not got_txn
            or got_amount != expected
            or (app_id and self.app_id and app_id != self.app_id)
        ):
            raise AlipayError("支付宝支付金额或订单身份不匹配")

    async def query_order(self, out_trade_no: str) -> dict[str, Any]:
        if (settings.WECHAT_PAY_MOCK and not self.is_configured()) or not self.is_configured():
            return {"trade_state": "NOTPAY", "out_trade_no": out_trade_no}
        params = self._common_params("alipay.trade.query", {"out_trade_no": out_trade_no})
        try:
            body = await self._execute_openapi("alipay_trade_query_response", params)
        except AlipayError:
            return {"trade_state": "NOTPAY", "out_trade_no": out_trade_no}

        trade_status = str(body.get("trade_status") or "").upper()
        if trade_status in ("TRADE_SUCCESS", "TRADE_FINISHED"):
            return {
                "trade_state": "SUCCESS",
                "out_trade_no": str(body.get("out_trade_no") or out_trade_no),
                "trade_no": str(body.get("trade_no") or ""),
                "transaction_id": str(body.get("trade_no") or ""),
                "total_amount": str(body.get("total_amount") or "0"),
            }
        if trade_status == "TRADE_CLOSED":
            return {"trade_state": "CLOSED", "out_trade_no": out_trade_no}
        return {"trade_state": "NOTPAY", "out_trade_no": out_trade_no}

    async def create_refund(
        self,
        *,
        out_trade_no: str,
        out_refund_no: str,
        amount_yuan: Decimal,
        reason: str = "",
    ) -> dict[str, Any]:
        if settings.WECHAT_PAY_MOCK and not self.is_configured():
            return {
                "refund_id": f"MOCK_ALI_REFUND_{uuid.uuid4().hex[:10]}",
                "out_refund_no": out_refund_no,
                "out_trade_no": out_trade_no,
                "status": "SUCCESS",
                "mock": True,
            }
        if not self.is_configured():
            missing = "、".join(self.missing_configs())
            raise AlipayError(f"支付宝商户配置未就绪，缺少：{missing}")

        biz = {
            "out_trade_no": out_trade_no,
            "out_request_no": out_refund_no,
            "refund_amount": f"{Decimal(str(amount_yuan)):.2f}",
            "refund_reason": _clean_subject(reason or "管理员退款")[:80],
        }
        params = self._common_params("alipay.trade.refund", biz)
        body = await self._execute_openapi("alipay_trade_refund_response", params)
        fund_change = str(body.get("fund_change") or "Y").upper()
        trade_no = str(body.get("trade_no") or out_refund_no)
        return {
            "refund_id": f"{trade_no}:{out_refund_no[:16]}",
            "status": "SUCCESS" if fund_change == "Y" else "PROCESSING",
        }

    async def query_refund(self, out_trade_no: str, out_refund_no: str) -> dict[str, Any]:
        if settings.WECHAT_PAY_MOCK and not self.is_configured():
            return {"status": "SUCCESS", "refund_id": f"MOCK_{out_refund_no}"}
        if not self.is_configured():
            raise AlipayError("支付宝商户配置未就绪")
        biz = {
            "out_trade_no": out_trade_no,
            "out_request_no": out_refund_no,
        }
        params = self._common_params("alipay.trade.fastpay.refund.query", biz)
        body = await self._execute_openapi("alipay_trade_fastpay_refund_query_response", params)
        refund_status = str(body.get("refund_status") or "").upper()
        if refund_status == "REFUND_SUCCESS" or body.get("refund_amount"):
            return {
                "status": "SUCCESS",
                "refund_id": str(body.get("trade_no") or out_refund_no),
            }
        return {"status": "PROCESSING"}


alipay_pay_service = AlipayService()
