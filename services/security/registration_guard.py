"""防批量注册机与邮件轰炸风控守卫。

针对公开注册与邮箱验证码接口提供有界内存的多层防护：
1. 一次性/临时接码邮箱域名黑名单拦截；
2. 邮箱 `+` 号别名及 Gmail 点号变体归一化（防止单邮箱无限刷初始赠送余额）；
3. 蜜罐字段（Honeypot）静默拦截自动化填表脚本；
4. 单 IP 验证码发送频率（10 分钟 / 1 小时）、单邮箱 60 秒重发冷却及全站每分钟 SMTP 熔断保护；
5. 单 IP 小时级 / 天级成功注册账号数上限控制。
"""

from __future__ import annotations

import asyncio
from collections import OrderedDict, deque
import math
import re
import time
from typing import Callable, Deque

from fastapi import HTTPException, Request

from config import settings
from services.security.login_throttle import client_ip

_EMAIL_RE = re.compile(r"^([^@\s]+)@([^@\s]+\.[^@\s]+)$")

# 常见一次性接码/临时邮箱域名黑名单
DISPOSABLE_EMAIL_DOMAINS: frozenset[str] = frozenset(
    {
        "10minutemail.com",
        "10minutemail.net",
        "20minutemail.com",
        "bccto.me",
        "burnermail.io",
        "chacuo.net",
        "crazymailing.com",
        "discard.email",
        "dispostable.com",
        "emailondeck.com",
        "fakeinbox.com",
        "fakemailgenerator.com",
        "getairmail.com",
        "getnada.com",
        "grr.la",
        "guerrillamail.biz",
        "guerrillamail.com",
        "guerrillamail.de",
        "guerrillamail.info",
        "guerrillamail.net",
        "guerrillamail.org",
        "guerrillamailblock.com",
        "harakirimail.com",
        "inboxkitten.com",
        "jetable.org",
        "linshiyouxiang.net",
        "mailcatch.com",
        "maildrop.cc",
        "mailexpire.com",
        "mailforspam.com",
        "mailinator.com",
        "mailinator.net",
        "mailnesia.com",
        "mailnull.com",
        "mailsac.com",
        "mintemail.com",
        "mohmal.com",
        "mytemp.email",
        "nada.email",
        "nowmymail.com",
        "pokemail.net",
        "sharklasers.com",
        "spam4.me",
        "spamgourmet.com",
        "temp-mail.io",
        "temp-mail.org",
        "tempail.com",
        "tempinbox.com",
        "tempmail.com",
        "tempmail.dev",
        "tempmail.net",
        "tempmail.plus",
        "tempmailaddress.com",
        "tempmailo.com",
        "throwawaymail.com",
        "trashmail.com",
        "trashmail.net",
        "yopmail.com",
        "yopmail.fr",
        "yopmail.net",
    }
)


def canonicalize_email_identity(email: str) -> str:
    """将邮箱归一化为主身份标识（用于防单邮箱点号/别名批量刷号）。"""
    addr = (email or "").strip().lower()
    match = _EMAIL_RE.fullmatch(addr)
    if not match:
        return addr
    local, domain = match.group(1), match.group(2)
    if "+" in local:
        local = local.split("+", 1)[0]
    if domain in ("gmail.com", "googlemail.com"):
        local = local.replace(".", "")
        domain = "gmail.com"
    return f"{local}@{domain}"


def validate_registration_email_safety(email: str, whitelist: list[str] | None = None) -> str:
    """校验注册邮箱合法性：拦截 `+` 别名刷号与一次性临时接码域名，返回清洗后的小写邮箱。"""
    addr = (email or "").strip().lower()
    match = _EMAIL_RE.fullmatch(addr)
    if not match:
        raise HTTPException(400, "请输入有效的邮箱地址")
    local, domain = match.group(1), match.group(2)

    if "+" in local:
        raise HTTPException(400, "请使用主邮箱地址注册，不支持包含 + 号的别名邮箱")

    cleaned_whitelist = [str(item).strip().lower() for item in (whitelist or []) if str(item).strip()]
    if cleaned_whitelist:
        at_domain = "@" + domain
        if not any(addr.endswith(sfx) or at_domain == sfx or domain == sfx.lstrip("@") for sfx in cleaned_whitelist):
            raise HTTPException(400, "当前邮箱域名不在允许注册的白名单内")
        return addr

    if domain in DISPOSABLE_EMAIL_DOMAINS or any(domain.endswith("." + d) for d in DISPOSABLE_EMAIL_DOMAINS):
        raise HTTPException(400, "不支持使用临时或一次性接码邮箱注册，请更换常用邮箱")

    return addr


class RegistrationGuard:
    """有界滑动窗口注册与发信限流器。"""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._lock = asyncio.Lock()
        self._ip_reg_attempts: OrderedDict[str, Deque[float]] = OrderedDict()
        self._ip_reg_created_hourly: OrderedDict[str, Deque[float]] = OrderedDict()
        self._ip_reg_created_daily: OrderedDict[str, Deque[float]] = OrderedDict()
        self._ip_email_short: OrderedDict[str, Deque[float]] = OrderedDict()
        self._ip_email_hourly: OrderedDict[str, Deque[float]] = OrderedDict()
        self._email_cooldown: OrderedDict[str, float] = OrderedDict()
        self._global_email_minute: Deque[float] = deque()

    async def before_register(self, request: Request, *, honeypot: str = "") -> str:
        if honeypot and honeypot.strip():
            # 自动化脚本填写了隐藏蜜罐字段，直接拒绝
            raise HTTPException(400, "注册请求安全校验未通过")

        ip = client_ip(request)
        if not settings.LOGIN_RATE_LIMIT_ENABLED:
            return ip

        now = self._clock()
        async with self._lock:
            attempts = self._events(self._ip_reg_attempts, ip, now, 600)
            self._reject_if_limited(
                attempts,
                settings.REGISTER_RATE_LIMIT_IP_ATTEMPTS_10M,
                600,
                now,
                "当前网络注册请求过于频繁，请稍后再试",
            )
            hourly_created = self._events(self._ip_reg_created_hourly, ip, now, 3600)
            self._reject_if_limited(
                hourly_created,
                settings.REGISTER_RATE_LIMIT_IP_HOURLY_ACCOUNTS,
                3600,
                now,
                "当前网络短时间内注册账号数已达上限，请稍后再试",
            )
            daily_created = self._events(self._ip_reg_created_daily, ip, now, 86400)
            self._reject_if_limited(
                daily_created,
                settings.REGISTER_RATE_LIMIT_IP_DAILY_ACCOUNTS,
                86400,
                now,
                "当前网络今日注册账号数已达上限，请明日再试",
            )
            attempts.append(now)
            self._trim(self._ip_reg_attempts)
        return ip

    async def record_registered(self, ip: str) -> None:
        if not settings.LOGIN_RATE_LIMIT_ENABLED or not ip:
            return
        now = self._clock()
        async with self._lock:
            hourly = self._events(self._ip_reg_created_hourly, ip, now, 3600)
            hourly.append(now)
            self._trim(self._ip_reg_created_hourly)

            daily = self._events(self._ip_reg_created_daily, ip, now, 86400)
            daily.append(now)
            self._trim(self._ip_reg_created_daily)

    async def before_send_email_code(self, request: Request, email: str) -> None:
        canonical = canonicalize_email_identity(email)
        ip = client_ip(request)
        now = self._clock()
        cooldown_sec = settings.REGISTER_EMAIL_RESEND_COOLDOWN_SECONDS

        async with self._lock:
            # 1. 清理过期邮箱冷却记录并检查 60s 单邮箱重发间隔（始终开启，防止邮件轰炸）
            while self._email_cooldown:
                oldest_key, oldest_ts = next(iter(self._email_cooldown.items()))
                if now - oldest_ts >= cooldown_sec:
                    self._email_cooldown.pop(oldest_key, None)
                else:
                    break
            last_sent = self._email_cooldown.get(canonical)
            if last_sent is not None and (now - last_sent) < cooldown_sec:
                retry_after = max(1, math.ceil(cooldown_sec - (now - last_sent)))
                raise HTTPException(
                    status_code=429,
                    detail=f"验证码发送过于频繁，请 {retry_after} 秒后再试",
                    headers={"Retry-After": str(retry_after)},
                )

            if settings.LOGIN_RATE_LIMIT_ENABLED:
                # 2. 单 IP 10 分钟与 1 小时发信频控
                short_ev = self._events(self._ip_email_short, ip, now, 600)
                self._reject_if_limited(
                    short_ev,
                    settings.REGISTER_EMAIL_IP_SHORT_LIMIT,
                    600,
                    now,
                    "当前网络获取验证码过于频繁，请稍后再试",
                )
                hourly_ev = self._events(self._ip_email_hourly, ip, now, 3600)
                self._reject_if_limited(
                    hourly_ev,
                    settings.REGISTER_EMAIL_IP_HOURLY_LIMIT,
                    3600,
                    now,
                    "当前网络获取验证码次数已达每小时上限，请稍后再试",
                )

                # 3. 全站 SMTP 每分钟熔断保护（防分布式代理池刷爆邮件额度）
                cutoff_1m = now - 60
                while self._global_email_minute and self._global_email_minute[0] <= cutoff_1m:
                    self._global_email_minute.popleft()
                if len(self._global_email_minute) >= settings.REGISTER_EMAIL_GLOBAL_MINUTE_LIMIT:
                    retry_after = max(1, math.ceil(60 - (now - self._global_email_minute[0])))
                    raise HTTPException(
                        status_code=429,
                        detail="邮件服务繁忙，请稍后重试",
                        headers={"Retry-After": str(retry_after)},
                    )

                short_ev.append(now)
                hourly_ev.append(now)
                self._global_email_minute.append(now)
                self._trim(self._ip_email_short)
                self._trim(self._ip_email_hourly)

            self._email_cooldown[canonical] = now
            self._email_cooldown.move_to_end(canonical)
            while len(self._email_cooldown) > settings.LOGIN_RATE_LIMIT_MAX_KEYS:
                self._email_cooldown.popitem(last=False)

    async def clear_email_cooldown(self, email: str) -> None:
        """当底层 SMTP 实际发送失败时回滚冷却计时，允许用户修正配置或立即重试。"""
        canonical = canonicalize_email_identity(email)
        async with self._lock:
            self._email_cooldown.pop(canonical, None)

    async def reset(self) -> None:
        async with self._lock:
            self._ip_reg_attempts.clear()
            self._ip_reg_created_hourly.clear()
            self._ip_reg_created_daily.clear()
            self._ip_email_short.clear()
            self._ip_email_hourly.clear()
            self._email_cooldown.clear()
            self._global_email_minute.clear()

    @staticmethod
    def _events(
        store: OrderedDict[str, Deque[float]],
        key: str,
        now: float,
        window_seconds: int,
    ) -> Deque[float]:
        events = store.setdefault(key, deque())
        cutoff = now - window_seconds
        while events and events[0] <= cutoff:
            events.popleft()
        store.move_to_end(key)
        return events

    @staticmethod
    def _reject_if_limited(
        events: Deque[float],
        limit: int,
        window_seconds: int,
        now: float,
        message: str,
    ) -> None:
        if len(events) < limit:
            return
        retry_after = max(1, math.ceil(window_seconds - (now - events[0])))
        raise HTTPException(
            status_code=429,
            detail=message,
            headers={"Retry-After": str(retry_after)},
        )

    @staticmethod
    def _trim(store: OrderedDict[str, Deque[float]]) -> None:
        while len(store) > settings.LOGIN_RATE_LIMIT_MAX_KEYS:
            store.popitem(last=False)


registration_guard = RegistrationGuard()

TURNSTILE_SITEVERIFY_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"


def _request_hostname(request: Request) -> str:
    raw_host = (
        request.headers.get("x-forwarded-host")
        or request.headers.get("host")
        or ""
    )
    host = raw_host.split(",")[0].strip().lower()
    if ":" in host and not host.startswith("["):
        host = host.split(":", 1)[0]
    return host


async def verify_turnstile_if_enabled(
    request: Request,
    token: str | None,
    *,
    expected_action: str = "signup",
) -> None:
    """开启 Cloudflare Turnstile 时，通过官方 Siteverify 接口强校验人机令牌（Fail-Closed）。"""
    from services.system_settings import load_raw_system_settings

    raw = await load_raw_system_settings()
    if not raw.get("turnstile_enabled"):
        return

    site_key = str(raw.get("turnstile_site_key") or "").strip()
    secret = str(raw.get("turnstile_secret_key") or "").strip()
    if not site_key or not secret:
        return

    cleaned_token = (token or "").strip()
    if not cleaned_token or len(cleaned_token) > 2048:
        raise HTTPException(400, "请先完成 Cloudflare 人机安全验证")

    import httpx

    payload = {
        "secret": secret,
        "response": cleaned_token,
        "remoteip": client_ip(request),
    }
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(TURNSTILE_SITEVERIFY_URL, data=payload)
            if resp.status_code != 200:
                raise HTTPException(400, "人机安全验证服务暂不可用，请稍后重试")
            result = resp.json()
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(400, "人机安全验证服务暂不可用，请稍后重试")

    if not isinstance(result, dict) or result.get("success") is not True:
        raise HTTPException(400, "人机安全验证未通过，请重新验证")

    returned_action = str(result.get("action") or "").strip()
    if expected_action and returned_action and returned_action != expected_action:
        raise HTTPException(400, "人机安全验证动作不匹配，请重新验证")

    returned_host = str(result.get("hostname") or "").strip().lower()
    req_host = _request_hostname(request)
    if (
        returned_host
        and req_host
        and req_host not in ("localhost", "127.0.0.1", "testserver")
        and returned_host != req_host
    ):
        raise HTTPException(400, "人机安全验证域名不匹配，请重新验证")
