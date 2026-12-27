"""Use a fake MaPay endpoint and the test database. Never send live orders."""
from decimal import Decimal
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import HTTPException

from auth.models import BalanceTransaction, Team, User, RechargeOrder
from schemas.team import RechargeOrderOut
from config import settings
from controllers.team import team_controller
from main import app
from services import system_settings
from services.mapay import (
    EPAY_NOTIFY_ALIAS_PATH,
    MaPay,
    MaPayError,
    NOTIFY_PATH,
    ORDER_URL,
    canonicalize_return_url,
    normalize_api_base,
    sanitize_client_ip,
)


@pytest.fixture
def config(monkeypatch):
    raw = dict(system_settings.default_system_settings(), payment_enabled=True,
               mapay_wxpay_enabled=True, mapay_alipay_enabled=True, mapay_pid="10",
               mapay_key="demo", mapay_notify_url="https://example.org" + NOTIFY_PATH)
    monkeypatch.setattr(system_settings, "load_raw_system_settings", AsyncMock(return_value=raw))
    return raw


async def test_settings_and_signature(config):
    service = MaPay.from_settings(config)
    assert service.sign({"sign_type": "MD5", "name": "团队充值", "pid": "10", "sign": "skip",
                         "unused": "", "money": "12.30"}) == "03cfdc41d1a34e4789c4fde41540ba53"
    admin = await system_settings.get_admin_system_settings()
    assert admin["mapay_key"] == "" and admin["mapay_key_configured"]
    public = await system_settings.get_public_system_settings()
    assert public["payment_methods"] == ["wxpay", "alipay"]
    assert not any(key.startswith("mapay_") for key in public)
    for field in ("mapay_key", "mapay_pid", "mapay_notify_url"):
        with pytest.raises(HTTPException):
            system_settings._validate_settings_payload({**config, field: ""})


@pytest.mark.parametrize("channel,field,url", [
    ("wxpay", "qrcode", "weixin://wxpay/bizpayurl?pr=test"),
    ("alipay", "payurl", "https://example.org/cashier"),
])
@pytest.mark.parametrize("payable,notified", [
    ("12.30", "12.30"), ("12.33", "12.30"), ("12.33", "12.33"), (12.35, "12.35"), (None, "12.30"),
])
@pytest.mark.skipif(not settings.AUTH_ENABLED, reason="requires auth")
async def test_order_and_notify(config, monkeypatch, channel, field, url, payable, notified):
    service = MaPay.from_settings(config)
    team = await Team.create(name="mapay-" + channel, balance=Decimal("10"))
    user = await User.create(username="mapay-" + channel)
    trade = "test_" + channel

    async def create(client, endpoint, *, data):
        assert endpoint == ORDER_URL
        assert data["sign"] == service.sign(data)
        assert data["type"] == channel and data["money"] == "12.30"
        assert data["notify_url"] == config["mapay_notify_url"]
        assert "key" not in data and "demo" not in data.values()
        return httpx.Response(200, request=httpx.Request("POST", endpoint),
                              json={"code": 1, "trade_no": trade, field: url, **({"money": payable} if payable is not None else {})})

    with monkeypatch.context() as patch:
        patch.setattr(httpx.AsyncClient, "post", create)
        order = await team_controller.create_recharge(team.id, user.id, Decimal("12.30"), payment_method=channel)
    assert order.code_url == url
    expected = Decimal(str(payable or "12.30"))
    assert order.amount == Decimal("12.30") and order.payable_amount == expected
    assert Decimal(RechargeOrderOut.model_validate(order).model_dump(mode="json")["payable_amount"]) == expected
    if payable is None:  # 旧订单未保存实需金额
        await RechargeOrder.filter(id=order.id).update(payable_amount=None)
    assert order.payment_method == "mapay_" + channel + ("_page" if field == "payurl" else "")

    async def query_unpaid(client, endpoint, *, data):
        assert "/api.php?" in endpoint and "act=order" in endpoint
        assert data["out_trade_no"] == order.out_trade_no
        return httpx.Response(
            200,
            request=httpx.Request("POST", endpoint),
            json={"code": 1, "out_trade_no": order.out_trade_no, "trade_no": trade, "status": 0, "money": "12.30"},
        )

    with monkeypatch.context() as patch:
        patch.setattr(httpx.AsyncClient, "post", query_unpaid)
        order, balance = await team_controller.query_recharge(order.out_trade_no, user.id)
    assert order.status == "pending" and balance == Decimal("10")
    with monkeypatch.context() as patch:
        patch.setattr(settings, "WECHAT_PAY_MOCK", True)
        patch.setattr(settings, "AUTH_PROVIDER", "local")
        with pytest.raises(HTTPException, match="码支付订单不支持模拟支付"):
            await team_controller.mock_pay_recharge(order.out_trade_no, user.id)
    params = dict(pid="10", type=channel, out_trade_no=order.out_trade_no, trade_no=trade,
                  money=notified, name="团队充值", trade_status="TRADE_SUCCESS", sign_type="MD5")
    params["sign"] = service.sign(params)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://example.org") as client:
        for change in ({"money": "12.31"}, {"money": ""}, {"money": "12.301"}, {"money": "11"}, {"pid": "11"}, {"trade_no": "other"},
                       {"type": "alipay" if channel == "wxpay" else "wxpay"}, {"trade_status": "WAIT"},
                       {"out_trade_no": "missing"}, {"sign_type": "other"}):
            bad = {**params, **change}
            bad["sign"] = service.sign(bad)
            assert (await client.post(NOTIFY_PATH, data=bad)).text == "fail"
        assert (await client.get(NOTIFY_PATH, params={**params, "sign": "0"*32})).text == "fail"
        assert (await client.get(NOTIFY_PATH, params=[*params.items(), ("money", "12.30")])).text == "fail"
        assert not await BalanceTransaction.filter(team=team).exists()
        assert (await client.get(NOTIFY_PATH, params=params)).text == "success"
        assert (await client.post(NOTIFY_PATH, data=params)).text == "success"
    with pytest.raises(HTTPException, match="码支付"):
        await team_controller.refund_recharge(order.out_trade_no)
    await team.refresh_from_db()
    assert team.balance == Decimal("22.30")
    assert await BalanceTransaction.filter(team=team).count() == 1


async def test_reject_invalid_checkout(config, monkeypatch):
    service = MaPay.from_settings(config)
    for value in ["9.06", "-9", "", "NaN", "9.001", "9e0", "9.000", "8.99", None, 9.001]:
        response = httpx.Response(200, request=httpx.Request("POST", ORDER_URL),
                                  json={"code": 1, "trade_no": "123", "qrcode": "https://example.org", "money": value})
        monkeypatch.setattr(httpx.AsyncClient, "post", AsyncMock(return_value=response))
        with pytest.raises(MaPayError, match="实需金额"):
            await service.create_order("test", Decimal("9.00"), "alipay")
    for extra in ({"payurl": "javascript:alert(1)"}, {"qrcode": "https://example.org", "money": "8.00"},
                  {"payurl": "http://example.org"}, {"code": 0}):
        response = httpx.Response(200, request=httpx.Request("POST", ORDER_URL),
                                  json={"code": 1, "trade_no": "123", **extra})
        monkeypatch.setattr(httpx.AsyncClient, "post", AsyncMock(return_value=response))
        with pytest.raises(MaPayError):
            await service.create_order("test", Decimal("9.00"), "wxpay")


@pytest.mark.parametrize("has_qrcode", [True, False])
async def test_app_deep_link_does_not_open_browser_tab(config, monkeypatch, has_qrcode):
    service = MaPay.from_settings(config)
    qr_url = "https://qr.alipay.com/example"
    app_deep_link = "alipays://platformapi/startapp?qrcode=https%3A%2F%2Fqr.alipay.com%2Fexample"
    response = httpx.Response(
        200,
        request=httpx.Request("POST", ORDER_URL),
        json={"code": 1, "trade_no": "test_alipay", **({"qrcode": qr_url} if has_qrcode else {}),
              "urlscheme": app_deep_link, "money": "9.00"},
    )
    monkeypatch.setattr(httpx.AsyncClient, "post", AsyncMock(return_value=response))

    order = await service.create_order("test_alipay", Decimal("9.00"), "alipay")

    assert order["code_url"] == (qr_url if has_qrcode else app_deep_link)
    assert order["payment_method"] == "mapay_alipay"


async def test_universal_epay_gateway_normalization_and_ssrf_guard(config):
    for suffix in ("", "/", "/mapi.php", "/submit.php", "/api.php", "/MAPI.PHP"):
        assert normalize_api_base(f"https://epay.example.com/v1{suffix}") == "https://epay.example.com/v1"
    assert canonicalize_return_url("https://studio.example.com/orders?tab=1&foo=2#done") == "https://studio.example.com/orders"
    assert canonicalize_return_url("", "https://studio.example.com/") == "https://studio.example.com/"

    alias_cfg = {
        **config,
        "mapay_api_base": "https://epay.example.com/pay/mapi.php",
        "mapay_notify_url": "https://example.org" + EPAY_NOTIFY_ALIAS_PATH,
        "mapay_return_url": "https://studio.example.com/#/orders?paid=1",
    }
    svc = MaPay.from_settings(alias_cfg)
    assert svc.api_base == "https://epay.example.com/pay"
    assert svc.mapi_url == "https://epay.example.com/pay/mapi.php"
    assert svc.submit_url == "https://epay.example.com/pay/submit.php"
    assert svc.api_url == "https://epay.example.com/pay/api.php"
    assert svc.return_url == "https://studio.example.com/"

    for bad_base in (
        "http://epay.example.com",
        "https://localhost/epay",
        "https://127.0.0.1/epay",
        "https://192.168.1.20/epay",
        "https://10.0.0.5/epay",
        "https://pay.internal/epay",
    ):
        with pytest.raises(MaPayError, match="网关地址"):
            MaPay.from_settings({**config, "mapay_api_base": bad_base})


async def test_wxp_scheme_relative_urls_cid_and_mobile_payurl2(config, monkeypatch):
    assert sanitize_client_ip("203.0.113.8, 10.0.0.1") == "203.0.113.8"
    assert sanitize_client_ip("bad&sign=1") == "127.0.0.1"

    svc = MaPay.from_settings({
        **config,
        "mapay_api_base": "https://epay.example.com/sub",
        "mapay_wxpay_cid": "wx_pool_1",
        "mapay_return_url": "https://studio.example.com/pay/done?x=1",
    })

    # 1) wxp:// 微信个人收款码协议支持
    wxp_resp = httpx.Response(
        200,
        request=httpx.Request("POST", svc.mapi_url),
        json={"code": 1, "trade_no": "wxp_01", "qrcode": "wxp://f2f0PersonalCollectCode", "money": "5.00"},
    )
    monkeypatch.setattr(httpx.AsyncClient, "post", AsyncMock(return_value=wxp_resp))
    wxp_order = await svc.create_order("ORD_WXP", Decimal("5.00"), "wxpay", client_ip="203.0.113.9")
    assert wxp_order["code_url"] == "wxp://f2f0PersonalCollectCode"
    assert wxp_order["payment_method"] == "mapay_wxpay"

    # 2) 移动端优先使用 payurl2、补全根相对路径并传递 device=mobile & cid & clientip
    async def check_mobile_post(client, endpoint, *, data):
        assert endpoint == "https://epay.example.com/sub/mapi.php"
        assert data["clientip"] == "203.0.113.9"
        assert data["device"] == "mobile"
        assert data["cid"] == "wx_pool_1"
        assert data["return_url"] == "https://studio.example.com/pay/done"
        assert data["sign"] == svc.sign(data)
        return httpx.Response(
            200,
            request=httpx.Request("POST", endpoint),
            json={
                "code": 1,
                "trade_no": "mob_01",
                "payurl": "/cashier/pc/mob_01",
                "payurl2": "/api/pay/toapp/mob_01",
                "money": "8.00",
            },
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", check_mobile_post)
    mob_order = await svc.create_order(
        "ORD_MOB",
        Decimal("8.00"),
        "wxpay",
        client_ip="203.0.113.9, 10.0.0.1",
        is_mobile=True,
    )
    assert mob_order["code_url"] == "https://epay.example.com/api/pay/toapp/mob_01"
    assert mob_order["payment_method"] == "mapay_wxpay_page"


def test_notify_whitelist_and_delimiter_injection_guard(config):
    svc = MaPay.from_settings(config)
    base_params = {
        "pid": "10",
        "type": "wxpay",
        "out_trade_no": "ORD_SEC_1",
        "trade_no": "TR_SEC_1",
        "money": "10.00",
        "name": "团队充值",
        "trade_status": "TRADE_SUCCESS",
        "sign_type": "MD5",
    }
    valid = {**base_params, "sign": svc.sign(base_params)}
    assert svc.verified_success(valid)

    # Sub2API #7875: 即使攻击者拿到下单时的合法签名，夹带 return_url / device / clientip 等非通知白名单字段也必须拒绝
    for extra_key, extra_val in (("return_url", "https://example.org/"), ("device", "pc"), ("clientip", "127.0.0.1")):
        forged = {**base_params, extra_key: extra_val}
        forged["sign"] = svc.sign(forged)
        assert not svc.verified_success(forged)

    # 拒绝在非 name 字段中注入 & 或 = 分隔符
    injected = {**base_params, "param": "a=1&money=0.01"}
    injected["sign"] = svc.sign(injected)
    assert not svc.verified_success(injected)


@pytest.mark.skipif(not settings.AUTH_ENABLED, reason="requires auth")
async def test_submit_mode_and_notify_requires_upstream_order_confirmation(monkeypatch):
    raw = dict(
        system_settings.default_system_settings(),
        payment_enabled=True,
        mapay_alipay_enabled=True,
        mapay_api_base="https://epay.example.com",
        mapay_payment_mode="submit",
        mapay_pid="10",
        mapay_key="demo_submit_secret",
        mapay_notify_url="https://example.org" + EPAY_NOTIFY_ALIAS_PATH,
        mapay_return_url="https://studio.example.com/orders?from=epay",
    )
    monkeypatch.setattr(system_settings, "load_raw_system_settings", AsyncMock(return_value=raw))
    svc = MaPay.from_settings(raw)
    team = await Team.create(name="epay-submit-team", balance=Decimal("0"))
    user = await User.create(username="epay-submit-user")

    order = await team_controller.create_recharge(team.id, user.id, Decimal("20.00"), payment_method="alipay")
    assert order.transaction_id is None
    assert order.payment_method == "mapay_alipay_page"
    assert order.code_url.startswith("https://epay.example.com/submit.php?")

    notify_params = {
        "pid": "10",
        "type": "alipay",
        "out_trade_no": order.out_trade_no,
        "trade_no": "EPAY_UPSTREAM_888",
        "money": "20.00",
        "name": "团队充值",
        "trade_status": "TRADE_SUCCESS",
        "sign_type": "MD5",
    }
    notify_params["sign"] = svc.sign(notify_params)

    # 上游查单返回未支付时，submit 模式回调必须拒绝入账
    monkeypatch.setattr(
        MaPay,
        "query_order",
        AsyncMock(return_value={"trade_state": "NOTPAY", "transaction_id": "EPAY_UPSTREAM_888", "money": Decimal("20.00")}),
    )
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://example.org") as client:
        assert (await client.post(EPAY_NOTIFY_ALIAS_PATH, data=notify_params)).text == "fail"
    await team.refresh_from_db()
    assert team.balance == Decimal("0")

    # 上游查单确认已支付且金额单号一致后，回调成功入账并回填平台流水号
    monkeypatch.setattr(
        MaPay,
        "query_order",
        AsyncMock(return_value={"trade_state": "SUCCESS", "transaction_id": "EPAY_UPSTREAM_888", "money": Decimal("20.00")}),
    )
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://example.org") as client:
        assert (await client.get(EPAY_NOTIFY_ALIAS_PATH, params=notify_params)).text == "success"
    await team.refresh_from_db()
    await order.refresh_from_db()
    assert team.balance == Decimal("20.00")
    assert order.status == "paid"
    assert order.transaction_id == "EPAY_UPSTREAM_888"


@pytest.mark.skipif(not settings.AUTH_ENABLED, reason="requires auth")
async def test_active_query_reconciles_missed_webhook_and_redacts_secret_on_error(config, monkeypatch):
    secret_cfg = {**config, "mapay_key": "ULTRA_SENSITIVE_EPAY_KEY_999"}
    monkeypatch.setattr(system_settings, "load_raw_system_settings", AsyncMock(return_value=secret_cfg))
    svc = MaPay.from_settings(secret_cfg)

    # 网络异常时绝不通过异常链泄露 URL 中的 key
    def raise_conn_err(client, endpoint, *, data):
        req = httpx.Request("POST", endpoint)
        raise httpx.ConnectError(f"failed connecting to {endpoint}", request=req)

    with monkeypatch.context() as patch:
        patch.setattr(httpx.AsyncClient, "post", raise_conn_err)
        with pytest.raises(MaPayError) as exc_info:
            await svc.query_order("ORD_TIMEOUT_1")
    assert "ULTRA_SENSITIVE_EPAY_KEY_999" not in str(exc_info.value)
    assert exc_info.value.__cause__ is None

    # 掉单自愈：异步通知未送达时，调用 query_recharge 主动向 api.php?act=order 查单补单入账
    team = await Team.create(name="epay-reconcile-team", balance=Decimal("5.00"))
    user = await User.create(username="epay-reconcile-user")
    create_resp = httpx.Response(
        200,
        request=httpx.Request("POST", ORDER_URL),
        json={"code": 1, "trade_no": "TR_RECON_1", "qrcode": "weixin://wxpay/bizpayurl?pr=recon", "money": "15.02"},
    )
    query_resp = httpx.Response(
        200,
        request=httpx.Request("POST", svc.api_url),
        json={"code": 1, "out_trade_no": "", "trade_no": "TR_RECON_1", "status": "1", "money": "15.02"},
    )
    with monkeypatch.context() as patch:
        patch.setattr(httpx.AsyncClient, "post", AsyncMock(return_value=create_resp))
        order = await team_controller.create_recharge(team.id, user.id, Decimal("15.00"), payment_method="wxpay")

    async def fake_query_paid(client, endpoint, *, data):
        assert "act=order" in endpoint and data["act"] == "order"
        assert data["out_trade_no"] == order.out_trade_no
        return query_resp

    with monkeypatch.context() as patch:
        patch.setattr(httpx.AsyncClient, "post", fake_query_paid)
        refreshed, balance = await team_controller.query_recharge(order.out_trade_no, user.id)
    assert refreshed.status == "paid"
    assert balance == Decimal("20.00")
    assert await BalanceTransaction.filter(team=team).count() == 1


@pytest.mark.skipif(not settings.AUTH_ENABLED, reason="requires auth")
async def test_online_refund_enabled_and_rollback_on_failure(config, monkeypatch):
    refund_cfg = {**config, "mapay_refund_enabled": True}
    monkeypatch.setattr(system_settings, "load_raw_system_settings", AsyncMock(return_value=refund_cfg))
    team = await Team.create(name="epay-refund-team", balance=Decimal("30.00"))
    user = await User.create(username="epay-refund-user")
    order = await RechargeOrder.create(
        out_trade_no="REC_EPAY_REFUND_01",
        team=team,
        user_id=user.id,
        amount=Decimal("12.00"),
        payable_amount=Decimal("12.02"),
        status="paid",
        payment_method="mapay_wxpay",
        transaction_id="EPAY_TXN_REF_01",
    )

    # 上游网关拒绝退款时，不扣减团队余额、不卡在 refunding
    fail_resp = httpx.Response(
        200,
        request=httpx.Request("POST", "https://pay.mapay.cn/xpay/epay/api.php?act=refund"),
        json={"code": 0, "msg": "商户未开启API退款"},
    )
    with monkeypatch.context() as patch:
        patch.setattr(httpx.AsyncClient, "post", AsyncMock(return_value=fail_resp))
        with pytest.raises(HTTPException, match="商户未开启API退款"):
            await team_controller.refund_recharge(order.out_trade_no, operator_user_id=user.id)
    await team.refresh_from_db()
    await order.refresh_from_db()
    assert team.balance == Decimal("30.00")
    assert order.status == "paid"

    # 上游网关退款成功时，按实付金额请求上游退款，并按入账面额扣回团队余额
    async def ok_refund_post(client, endpoint, *, data):
        assert endpoint.endswith("/api.php?act=refund")
        assert data["trade_no"] == "EPAY_TXN_REF_01"
        assert data["money"] == "12.02"
        return httpx.Response(200, request=httpx.Request("POST", endpoint), json={"code": 1, "msg": "退款成功"})

    with monkeypatch.context() as patch:
        patch.setattr(httpx.AsyncClient, "post", ok_refund_post)
        refunded = await team_controller.refund_recharge(order.out_trade_no, operator_user_id=user.id, reason="测试退款")
    await team.refresh_from_db()
    assert refunded.status == "refunded"
    assert team.balance == Decimal("18.00")
    assert await BalanceTransaction.filter(team=team, type="refund").count() == 1
