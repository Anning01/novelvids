"""告警外发：通道格式要对、失败不能抛、缺配置不能静默。"""

import asyncio
import logging

import httpx
import pytest

import services.alerting as alerting
from config import settings


class _Response:
    def __init__(self, status_code=200, text="ok"):
        self.status_code = status_code
        self.text = text


def _client(*, status_code=200, body="ok", error=None, capture=None):
    class Fake:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def post(self, url, json=None):
            if error is not None:
                raise error
            if capture is not None:
                capture.append((url, json))
            return _Response(status_code, body)

    return Fake


@pytest.fixture(autouse=True)
def _reset(monkeypatch):
    monkeypatch.setattr(alerting, "_last_sent", {})
    monkeypatch.setattr(alerting, "_inflight", set())
    monkeypatch.setattr(settings, "ALERT_WEBHOOK_URL", "")


@pytest.mark.parametrize("url,expected", [
    ("https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=x", {"msgtype": "text", "text": {"content": "hi"}}),
    ("https://oapi.dingtalk.com/robot/send?access_token=x", {"msgtype": "text", "text": {"content": "hi"}}),
    ("https://open.feishu.cn/open-apis/bot/v2/hook/x", {"msg_type": "text", "content": {"text": "hi"}}),
    ("https://hooks.slack.com/services/x", {"text": "hi"}),
])
def test_payload_matches_the_robot_behind_the_url(url, expected):
    assert alerting.payload(url, "hi") == expected


@pytest.mark.asyncio
async def test_missing_webhook_logs_instead_of_disappearing(monkeypatch, caplog):
    sent = []
    monkeypatch.setattr(alerting.httpx, "AsyncClient", _client(capture=sent))
    with caplog.at_level(logging.INFO, logger=alerting.__name__):
        assert await alerting.notify("写锁持锁超时") is False
    assert sent == []
    assert any("未配置" in record.message for record in caplog.records)


@pytest.mark.asyncio
async def test_configured_webhook_delivers_once_per_window(monkeypatch):
    sent = []
    monkeypatch.setattr(settings, "ALERT_WEBHOOK_URL", "https://open.feishu.cn/open-apis/bot/v2/hook/x")
    monkeypatch.setattr(alerting.httpx, "AsyncClient", _client(capture=sent))
    assert await alerting.notify("结算异常", key="platform-receipt") is True
    assert len(sent) == 1
    assert sent[0][1]["msg_type"] == "text"
    assert "[短剧工场]" in sent[0][1]["content"]["text"]
    # 同一 key 在窗口内不应再次外发，否则一批几十条会把群刷爆
    assert await alerting.notify("结算异常", key="platform-receipt") is False
    assert len(sent) == 1


@pytest.mark.asyncio
async def test_webhook_failure_never_raises(monkeypatch):
    monkeypatch.setattr(settings, "ALERT_WEBHOOK_URL", "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=x")
    monkeypatch.setattr(alerting.httpx, "AsyncClient", _client(status_code=500, body="boom"))
    assert await alerting.notify("结算异常") is False

    monkeypatch.setattr(alerting.httpx, "AsyncClient", _client(error=httpx.ConnectError("dns")))
    assert await alerting.notify("结算异常", key="other") is False


@pytest.mark.asyncio
async def test_watchdog_raises_an_alert_when_the_lock_is_held_too_long(monkeypatch):
    import services.creation_objects as objects
    from models.novel import Novel

    fired = []

    def fake_soon(text, key=None):
        fired.append((text, key))

    monkeypatch.setattr(alerting, "notify_soon", fake_soon)
    monkeypatch.setattr(objects, "WRITE_HOLD_WARN_SECONDS", 0.01)
    novel = await Novel.create(name="持锁告警")
    async with objects.project_write(novel.id):
        await asyncio.sleep(0.05)
    assert fired and "写锁持锁超过" in fired[0][0]
    assert fired[0][1] == "write-lock"
