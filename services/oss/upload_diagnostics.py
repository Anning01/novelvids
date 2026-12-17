"""Bounded retry and content-free diagnostics for Studio reference transfers."""
import asyncio
import errno
import logging
import socket
import ssl
import time

import httpx

from services.video.base import VideoProviderError

logger = logging.getLogger(__name__)
MAX_ATTEMPTS = 3
RETRY_STATUS = {408, 500, 502, 503, 504}
STAGES = {
    "local": "本地参考素材读取或暂存失败",
    "remote": "远程参考素材读取失败",
    "ticket": "平台未签发本地素材上传凭证",
    "validate": "上传凭证格式无效",
    "upload": "参考素材直传失败",
    "cache": "本地上传记录保存失败",
}
CAUSES = {
    "connect_timeout": "连接超时", "read_timeout": "等待响应超时", "write_timeout": "发送超时",
    "pool_timeout": "等待可用连接超时", "dns": "域名解析失败", "tls": "安全连接验证失败",
    "proxy": "代理连接失败", "connect": "无法连接", "interrupted": "连接中断",
    "disk_full": "磁盘空间不足", "permission": "文件访问被拒绝", "missing": "文件不存在",
    "invalid_ref": "平台上传票据缺少有效的 media_ref",
    "invalid_target": "平台上传票据的 OSS 地址与 media_ref 不匹配",
    "invalid_expiry": "平台上传票据有效期无效",
    "invalid_headers": "平台上传票据的请求头无效",
    "file_io": "文件读写失败", "invalid": "数据无效", "http": "请求失败",
}
TRANSIENT = {"connect_timeout", "read_timeout", "write_timeout", "pool_timeout", "connect", "interrupted", "dns"}


class TicketError(VideoProviderError):
    def __init__(self, cause):
        super().__init__(CAUSES[cause])
        self.cause = cause


def classify(error):
    if isinstance(error, TicketError):
        return error.cause
    if isinstance(error, httpx.HTTPStatusError):
        return "http"
    cause = error
    for _ in range(8):
        if cause is None:
            break
        if isinstance(cause, ssl.SSLError):
            return "tls"
        if isinstance(cause, socket.gaierror):
            return "dns"
        cause = cause.__cause__
    for kind, name in (
        (httpx.ConnectTimeout, "connect_timeout"), (httpx.WriteTimeout, "write_timeout"),
        (httpx.ReadTimeout, "read_timeout"), (httpx.PoolTimeout, "pool_timeout"),
        (httpx.ProxyError, "proxy"), (httpx.ConnectError, "connect"),
        ((httpx.NetworkError, httpx.RemoteProtocolError), "interrupted"),
        (PermissionError, "permission"), (FileNotFoundError, "missing"),
    ):
        if isinstance(error, kind):
            return name
    if isinstance(error, OSError):
        return "disk_full" if error.errno == errno.ENOSPC else "file_io"
    return "invalid"


class UploadTrace:
    def __init__(self):
        self.failures = []

    async def run(self, stage, operation):
        for attempt in range(1, MAX_ATTEMPTS + 1):
            start = time.monotonic()
            previous = len(self.failures)
            try:
                return await operation()
            except (httpx.HTTPError, httpx.InvalidURL, OSError, ValueError, KeyError, TypeError, VideoProviderError) as error:
                # A renewed ticket may already have recorded its own terminal failure.
                if isinstance(error, VideoProviderError) and len(self.failures) > previous:
                    raise
                cause = classify(error)
                event = dict(stage=stage, attempt=attempt, cause=cause,
                             duration_ms=round((time.monotonic() - start) * 1000))
                retry = cause in TRANSIENT
                detail = CAUSES[cause]
                if isinstance(error, httpx.HTTPStatusError):
                    status = error.response.status_code
                    event["http_status"] = status
                    retry = status in RETRY_STATUS or (stage == "upload" and status == 409 and attempt > 1)
                    detail = f"HTTP {status}"
                self.failures.append(event)
                logger.warning("Reference transfer failed %s", event)
                if isinstance(error, VideoProviderError):
                    raise
                if not retry or attempt == MAX_ATTEMPTS:
                    raise VideoProviderError(f"{STAGES[stage]}（{detail}，已尝试 {attempt} 次）") from None
            await asyncio.sleep(0.5 * 2 ** (attempt - 1))

    async def record(self, outcome):
        if not self.failures:
            return
        from services.ai_task_executor import current_task_id
        from models.agent_operation import AgentOperation
        task_id = current_task_id.get()
        if task_id is None:
            return
        try:
            await AgentOperation.update_or_create(task_id=task_id, key="diagnostic:upload",
                defaults={"state": "completed", "result": {"outcome": outcome, "failures": self.failures}})
        except Exception:
            logger.warning("Could not save reference transfer diagnostics for task %s", task_id)


def public_upload(value):
    """Re-project stored events so unexpected fields never enter support exports."""
    if not isinstance(value, dict) or value.get("outcome") not in ("failed", "recovered"):
        return None
    failures = value.get("failures")
    if not isinstance(failures, list):
        return None
    safe = []
    for event in failures[:10]:
        if not isinstance(event, dict):
            continue
        stage, cause = event.get("stage"), event.get("cause")
        if not isinstance(stage, str) or stage not in STAGES or not isinstance(cause, str) or cause not in CAUSES:
            continue
        item = {"stage": stage, "cause": cause}
        for field, limit in (("attempt", MAX_ATTEMPTS), ("duration_ms", 86400000), ("http_status", 599)):
            number = event.get(field)
            if type(number) is int and 0 <= number <= limit:
                item[field] = number
        safe.append(item)
    return {"outcome": value["outcome"], "failures": safe} if safe else None
