"""有界、进程内的登录限流器。

项目线上保持单 worker；如部署边缘 WAF，可由其负责第一层 IP 限流，本服务始终
提供不依赖供应商的应用层保护。所有状态都有时间窗口和容量上限，避免攻击者制造
无限内存增长。
"""

from __future__ import annotations

from utils.messages import localized_message

import asyncio
import hashlib
import ipaddress
import math
import time
from collections import OrderedDict, deque
from dataclasses import dataclass
from typing import Callable, Deque

from fastapi import HTTPException, Request

from config import settings


@dataclass(frozen=True)
class LoginAttempt:
    ip: str
    principal_key: str
    credential_digest: str = ""


class LoginThrottle:
    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self._clock = clock
        self._attempts: OrderedDict[str, Deque[float]] = OrderedDict()
        self._failures: OrderedDict[str, Deque[float]] = OrderedDict()
        self._last_failure_fingerprint: OrderedDict[str, tuple[str, float]] = OrderedDict()
        self._lock = asyncio.Lock()

    async def before_attempt(
        self,
        request: Request,
        username: str,
        *,
        credential: str = "",
        failure_limit: int | None = None,
    ) -> LoginAttempt:
        ip = client_ip(request)
        principal_key = self._principal_key(ip, username)
        credential_digest = (
            hashlib.sha256(credential.encode("utf-8")).hexdigest()
            if credential
            else ""
        )
        attempt = LoginAttempt(
            ip=ip,
            principal_key=principal_key,
            credential_digest=credential_digest,
        )
        if not settings.LOGIN_RATE_LIMIT_ENABLED:
            return attempt

        effective_failure_limit = (
            max(1, failure_limit)
            if failure_limit is not None
            else settings.LOGIN_RATE_LIMIT_FAILURES
        )
        now = self._clock()
        async with self._lock:
            ip_events = self._events(
                self._attempts,
                ip,
                now,
                settings.LOGIN_RATE_LIMIT_IP_WINDOW_SECONDS,
            )
            self._reject_if_limited(
                ip_events,
                settings.LOGIN_RATE_LIMIT_IP_ATTEMPTS,
                settings.LOGIN_RATE_LIMIT_IP_WINDOW_SECONDS,
                now,
            )
            failure_events = self._events(
                self._failures,
                principal_key,
                now,
                settings.LOGIN_RATE_LIMIT_FAILURE_WINDOW_SECONDS,
            )
            self._reject_if_limited(
                failure_events,
                effective_failure_limit,
                settings.LOGIN_RATE_LIMIT_FAILURE_WINDOW_SECONDS,
                now,
            )
            ip_events.append(now)
            self._trim_capacity(self._attempts)
            self._trim_capacity(self._failures)
        return attempt

    async def record_failure(self, attempt: LoginAttempt) -> None:
        if not settings.LOGIN_RATE_LIMIT_ENABLED:
            return
        now = self._clock()
        debounce_window = settings.LOGIN_RATE_LIMIT_FAILURE_DEBOUNCE_SECONDS
        async with self._lock:
            if attempt.credential_digest and debounce_window > 0:
                prev = self._last_failure_fingerprint.get(attempt.principal_key)
                if (
                    prev is not None
                    and prev[0] == attempt.credential_digest
                    and (now - prev[1]) < debounce_window
                ):
                    self._last_failure_fingerprint[attempt.principal_key] = (
                        attempt.credential_digest,
                        now,
                    )
                    self._last_failure_fingerprint.move_to_end(attempt.principal_key)
                    return
                self._last_failure_fingerprint[attempt.principal_key] = (
                    attempt.credential_digest,
                    now,
                )
                self._last_failure_fingerprint.move_to_end(attempt.principal_key)
                self._trim_capacity(self._last_failure_fingerprint)

            events = self._events(
                self._failures,
                attempt.principal_key,
                now,
                settings.LOGIN_RATE_LIMIT_FAILURE_WINDOW_SECONDS,
            )
            events.append(now)
            self._trim_capacity(self._failures)

    async def record_success(self, attempt: LoginAttempt) -> None:
        async with self._lock:
            self._failures.pop(attempt.principal_key, None)
            self._last_failure_fingerprint.pop(attempt.principal_key, None)

    async def clear_account_failures(self, username: str) -> None:
        """清空指定账号在各 IP 下的历史登录失败计数（如通过邮箱验证码重置密码成功后）。"""
        suffix = f":{self._username_digest(username)}"
        async with self._lock:
            for key in [k for k in self._failures if k.endswith(suffix)]:
                self._failures.pop(key, None)
            for key in [k for k in self._last_failure_fingerprint if k.endswith(suffix)]:
                self._last_failure_fingerprint.pop(key, None)

    async def reset(self) -> None:
        """清空进程内状态；用于测试和受控维护。"""
        async with self._lock:
            self._attempts.clear()
            self._failures.clear()
            self._last_failure_fingerprint.clear()

    @staticmethod
    def _username_digest(username: str) -> str:
        normalized = username.strip().casefold().encode("utf-8")
        return hashlib.sha256(normalized).hexdigest()

    @classmethod
    def _principal_key(cls, ip: str, username: str) -> str:
        return f"{ip}:{cls._username_digest(username)}"

    @staticmethod
    def _reject_if_limited(
        events: Deque[float], limit: int, window_seconds: int, now: float
    ) -> None:
        if len(events) < limit:
            return
        retry_after = max(1, math.ceil(window_seconds - (now - events[0])))
        if retry_after >= 60:
            minutes = max(1, math.ceil(retry_after / 60))
            detail = localized_message(
                '登录尝试过于频繁，请约 {p0} 分钟后重试', p0=minutes
            )
        else:
            detail = localized_message(
                '登录尝试过于频繁，请在 {p0} 秒后重试', p0=retry_after
            )
        raise HTTPException(
            status_code=429,
            detail=detail,
            headers={"Retry-After": str(retry_after)},
        )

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
    def _trim_capacity(store: OrderedDict) -> None:
        while len(store) > settings.LOGIN_RATE_LIMIT_MAX_KEYS:
            store.popitem(last=False)


def client_ip(request: Request) -> str:
    peer = request.client.host if request.client else "unknown"
    if not _is_trusted_proxy(peer):
        return peer

    forwarded = request.headers.get("CF-Connecting-IP", "").strip()
    if not forwarded:
        forwarded = request.headers.get("X-Forwarded-For", "").split(",", 1)[0].strip()
    try:
        return str(ipaddress.ip_address(forwarded)) if forwarded else peer
    except ValueError:
        return peer


def _is_trusted_proxy(peer: str) -> bool:
    try:
        address = ipaddress.ip_address(peer)
    except ValueError:
        return False
    for raw in settings.TRUSTED_PROXY_NETWORKS:
        try:
            if address in ipaddress.ip_network(raw, strict=False):
                return True
        except ValueError:
            continue
    return False


login_throttle = LoginThrottle()
