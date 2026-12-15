"""AI MediaKit protocol; transport errors never expose credentials or media URLs."""

from urllib.parse import quote
from urllib.parse import urlsplit
from pathlib import Path
import asyncio

import httpx
from pydantic import BaseModel, Field, ValidationError
from services.platform.call_errors import platform_error_text, response_error_body
from utils.messages import localized_message


class MediaKitError(RuntimeError):
    def __init__(self, message: str, *, definite_rejection: bool = False, status_code: int | None = None):
        super().__init__(message)
        self.definite_rejection = definite_rejection
        self.status_code = status_code


class MediaKitTask(BaseModel):
    task_id: str = Field(min_length=1)
    status: str
    result: dict | None = None
    error: dict | None = None
    expires_at: int | None = None


class MediaKitClient:
    def __init__(self, base_url: str, api_key: str, *, http: httpx.AsyncClient):
        self.base_url = base_url.rstrip('/')
        self.api_key = api_key
        self.http = http
        self.headers = {'Authorization': 'Bearer ' + api_key, 'Accept-Language':'zh-CN, zh;q=0.9'}
        self.last_request_id: str | None = None

    @classmethod
    def for_snapshot(cls, snapshot, config, *, http, task_id=None):
        if any(str(getattr(config, key)).rstrip('/') != str(snapshot[key]).rstrip('/')
               for key in ('base_url', 'api_protocol', 'model')):
            raise MediaKitError(localized_message('增强服务地址或协议已变化，请恢复该任务原配置后继续'), definite_rejection=True)
        from utils.image_protocol import is_cat_media_model
        if is_cat_media_model(config):
            from services.video_enhancement.platform import CatMediaKitClient, PlatformMediaKitClient
            client = PlatformMediaKitClient if snapshot['api_protocol'] == 'novelvids' else CatMediaKitClient
            return client(snapshot, config, http=http, task_id=task_id)
        return cls(snapshot['base_url'], config.api_key, http=http)

    def _error(self, response, *, definite=False):
        message = platform_error_text(response_error_body(response), secret=self.api_key,
            status=response.status_code, request_id=response.headers.get("X-Cat-Request-Id"))
        return MediaKitError(message, definite_rejection=definite, status_code=response.status_code)

    async def _request(self, method: str, path: str, **kwargs) -> dict:
        try:
            response = await self.http.request(method, self.base_url + path,
                headers=self.headers, **kwargs)
            if response.is_error:
                raise self._error(response, definite=response.status_code in {400,401,402,403,404,410,413,415,422,429})
            response.raise_for_status()
            payload = response.json()
            self.last_request_id = response.headers.get("X-Cat-Request-Id")
            if not self.last_request_id and isinstance(payload,dict) and isinstance(payload.get("request_id"),str):
                self.last_request_id = payload["request_id"]
            if not isinstance(payload, dict) or payload.get('success') is not True:
                raise self._error(response)
            return payload
        except MediaKitError:
            raise
        except (httpx.HTTPError, ValueError):
            raise MediaKitError(localized_message('增强服务请求失败，可以重试')) from None

    async def submit(self, video_url: str, client_token: str, *, queue_id: str | None = None, resolution: str = '1080p') -> str:
        payload = {'video_url': video_url, 'resolution': resolution, 'client_token': client_token}
        if queue_id:
            payload['queue_id'] = queue_id
        result = await self._request('POST', '/api/v1/tools/enhance-video-generative', json=payload)
        task_id = result.get('task_id')
        if not isinstance(task_id, str) or not task_id:
            raise MediaKitError(localized_message('增强服务未返回任务编号，可以重新生成'))
        return task_id

    async def query(self, task_id: str) -> MediaKitTask:
        result = await self._request('GET', '/api/v1/tasks/' + quote(task_id, safe=''))
        raw_status = str(result.get("status") or "").strip().lower()
        if raw_status == "succeeded":
            result = {**result, "status": "completed"}
        elif raw_status in {"queued", "pending", "in_progress"}:
            result = {**result, "status": "processing"}
        inner = result.get("result")
        if isinstance(inner, dict) and not inner.get("video_url") and isinstance(inner.get("url"), str) and inner["url"].strip():
            result = {**result, "result": {**inner, "video_url": inner["url"].strip()}}
        if result.get("status") == "failed":
            # Some gateways put the reason next to status; others nest it under error.
            reason = platform_error_text(result, secret=self.api_key, request_id=self.last_request_id)
            error = result.get("error")
            result = {**result, "error":{"message":reason, "code":error.get("code") if isinstance(error, dict) else None}}
        try:
            task = MediaKitTask.model_validate(result)
        except ValidationError:
            raise MediaKitError(localized_message('MediaKit 返回了无效任务回执')) from None
        if task.task_id != task_id or task.status not in {'running', 'processing', 'completed', 'failed'}:
            raise MediaKitError(localized_message('MediaKit 返回的任务回执不一致'))
        return task

    async def upload(self, path: Path, *, max_bytes: int) -> str:
        if path.stat().st_size > max_bytes:
            raise MediaKitError(localized_message('原片超过配置的临时上传大小上限'), definite_rejection=True)
        receipt = await self._request('POST', '/api/v1/tools-sync/request-media-upload-url', json={})
        result = receipt.get('result') or {}
        url, file_id = result.get('upload_url', ''), result.get('file_id', '')
        parsed = urlsplit(url)
        if parsed.scheme != 'https' or not parsed.hostname or parsed.username or result.get('method') != 'PUT' or not file_id.startswith('mediakit://'):
            raise MediaKitError(localized_message('MediaKit 上传回执无效'))
        headers = {'Content-Type': 'video/mp4'}
        for header in result.get('upload_headers') or []:
            if not isinstance(header, dict) or not isinstance(header.get('key'), str) or not isinstance(header.get('value'), str):
                raise MediaKitError(localized_message('MediaKit 上传请求头无效'))
            if header['key'].lower() in {'host', 'authorization', 'cookie'}:
                raise MediaKitError(localized_message('MediaKit 返回了不允许的上传请求头'))
            headers[header['key']] = header['value']
        async def content():
            with path.open('rb') as source:
                while block := await asyncio.to_thread(source.read, 1024 * 1024):
                    yield block
        try:
            response = await self.http.put(url, content=content(), headers=headers, timeout=300)
            response.raise_for_status()
        except httpx.HTTPError:
            raise MediaKitError(localized_message('MediaKit 原片临时上传失败')) from None
        return file_id
