"""Server-side alerting: push events that need a human to a chat webhook.

Today's failures (write lock freeze, settlement stalls) were only visible in
container logs, so the first person to notice was a user. This module makes the
app able to speak up on its own.

Design constraints:
- never raise: an alerting failure must not break the business path it reports;
- never spam: the same key is delivered at most once per window;
- no config, no noise: when ALERT_WEBHOOK_URL is empty we log at info level and
  stay silent, so a missing webhook is visible in logs instead of being a hole.
"""

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

import httpx

from config import settings

logger = logging.getLogger(__name__)

WINDOW = timedelta(minutes=10)
TIMEOUT = 6.0

_last_sent: dict[str, datetime] = {}
_inflight: set[str] = set()


def configured() -> bool:
    return bool((getattr(settings, "ALERT_WEBHOOK_URL", "") or "").strip())


def payload(url: str, text: str) -> dict:
    """Adapt the body to the robot behind the URL.

    企业微信与钉钉的机器人协议恰好相同；飞书是 msg_type/content.text；
    Slack 与多数通用 webhook 收 {"text": ...}。
    """
    host = (urlparse(url).hostname or "").lower()
    if host.endswith("qyapi.weixin.qq.com") or host.endswith("dingtalk.com"):
        return {"msgtype": "text", "text": {"content": text}}
    if host.endswith("feishu.cn") or host.endswith("larksuite.com"):
        return {"msg_type": "text", "content": {"text": text}}
    return {"text": text}


def _throttled(key: str, now: datetime) -> bool:
    seen = _last_sent.get(key)
    return seen is not None and now - seen < WINDOW


async def notify(text: str, *, key: str | None = None, force: bool = False) -> bool:
    """Send one alert. Returns whether it actually left the process."""
    token = key or text[:60]
    now = datetime.now(timezone.utc)
    if not force and _throttled(token, now):
        logger.debug("告警节流，跳过：%s", text)
        return False
    url = (getattr(settings, "ALERT_WEBHOOK_URL", "") or "").strip()
    if not url:
        logger.info("告警未外发（ALERT_WEBHOOK_URL 未配置）：%s", text)
        return False
    if token in _inflight:
        return False
    _inflight.add(token)
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT, trust_env=False) as client:
            response = await client.post(url, json=payload(url, f"[短剧工场] {text}"))
            if response.status_code >= 400:
                logger.warning("告警发送失败 status=%s body=%s", response.status_code, response.text[:200])
                return False
        _last_sent[token] = now
        return True
    except (httpx.HTTPError, ValueError) as error:
        logger.warning("告警发送失败 %s: %s", type(error).__name__, error)
        return False
    finally:
        _inflight.discard(token)


def notify_soon(text: str, *, key: str | None = None) -> None:
    """Fire and forget for sync call sites and watchdog frames."""
    try:
        asyncio.get_running_loop().create_task(notify(text, key=key))
    except RuntimeError:
        logger.info("告警未外发（无事件循环）：%s", text)
