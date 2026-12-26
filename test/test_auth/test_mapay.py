"""Use a fake MaPay endpoint and the test database. Never send live orders."""
from decimal import Decimal
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import HTTPException

from auth.models import BalanceTransaction, Team, User
from config import settings
from controllers.team import team_controller
from main import app
from services import system_settings
from services.mapay import MaPay, MaPayError, NOTIFY_PATH, ORDER_URL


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
@pytest.mark.skipif(not settings.AUTH_ENABLED, reason="requires auth")
async def test_order_and_notify(config, monkeypatch, channel, field, url):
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
                              json={"code": 1, "trade_no": trade, field: url, "money": "12.30"})

    with monkeypatch.context() as patch:
        patch.setattr(httpx.AsyncClient, "post", create)
        order = await team_controller.create_recharge(team.id, user.id, Decimal("12.30"), payment_method=channel)
    assert order.code_url == url
    assert order.payment_method == "mapay_" + channel + ("_page" if field == "payurl" else "")
    order, balance = await team_controller.query_recharge(order.out_trade_no, user.id)
    assert order.status == "pending" and balance == Decimal("10")
    params = dict(pid="10", type=channel, out_trade_no=order.out_trade_no, trade_no=trade,
                  money="12.30", name="团队充值", trade_status="TRADE_SUCCESS", sign_type="MD5")
    params["sign"] = service.sign(params)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://example.org") as client:
        for change in ({"money": "12.301"}, {"money": "11"}, {"pid": "11"}, {"trade_no": "other"},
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
    for extra in ({"payurl": "javascript:alert(1)"}, {"qrcode": "https://example.org", "money": "8.00"},
                  {"payurl": "http://example.org"}, {"code": 0}):
        response = httpx.Response(200, request=httpx.Request("POST", ORDER_URL),
                                  json={"code": 1, "trade_no": "123", **extra})
        monkeypatch.setattr(httpx.AsyncClient, "post", AsyncMock(return_value=response))
        with pytest.raises(MaPayError):
            await service.create_order("test", Decimal("9.00"), "wxpay")
