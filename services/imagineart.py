"""ImagineArt 异步生成接口的共享客户端。

提交 ``POST {base}/image|video/generate``（``{"model": ..., "input": {...}}``），
再轮询 ``GET {base}/generations/{id}/status``。参考素材必须是公网 URL，
本地媒体和 data URI 先走 assets 上传换取公网地址。
模型目录：https://api.imagine.art/v1/models
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import mimetypes
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit

import httpx

from config import settings

GENERATION_POLL_INTERVAL = 3.0
ASSET_POLL_INTERVAL = 2.0
ASSET_POLL_TIMEOUT = 60.0


class ImagineArtError(RuntimeError):
    """ImagineArt 边界错误；消息已脱敏，可安全返回给调用方。"""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        submission_uncertain: bool = False,
    ):
        super().__init__(message)
        self.status_code = status_code
        self.submission_uncertain = submission_uncertain


def api_root(base_url: str) -> str:
    """兼容填写 API 根地址、/v1 或完整生成端点。"""
    root = (base_url or "").strip().rstrip("/")
    for suffix in ("/image/generate", "/video/generate"):
        if root.endswith(suffix):
            root = root[: -len(suffix)]
            break
    return root if root.endswith("/v1") else f"{root}/v1"


def _headers(api_key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}


def _error_detail(body: Any) -> str | None:
    if not isinstance(body, dict):
        return None
    error = body.get("error")
    if isinstance(error, dict):
        message = error.get("message")
    elif isinstance(error, str):
        message = error
    else:
        message = body.get("message") or body.get("detail")
    if isinstance(message, str) and message.strip():
        return message.strip()[:500]
    return None


async def _request(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    api_key: str,
    payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """发送请求并返回响应里的 data 对象。"""
    try:
        response = await client.request(
            method, url, headers=_headers(api_key),
            **({"json": payload} if payload is not None else {}),
        )
    except httpx.HTTPError as exc:
        not_sent = isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout))
        raise ImagineArtError(
            "ImagineArt 网络请求失败",
            submission_uncertain=method == "POST" and not not_sent,
        ) from exc
    try:
        body = response.json()
    except ValueError:
        body = None
    if response.status_code >= 400:
        detail = _error_detail(body)
        if detail and api_key:
            detail = detail.replace(api_key, "[redacted]")
        suffix = f"：{detail}" if detail else ""
        raise ImagineArtError(
            f"ImagineArt 请求失败（HTTP {response.status_code}）{suffix}",
            status_code=response.status_code,
            submission_uncertain=method == "POST"
            and (response.status_code >= 500 or response.status_code == 408),
        )
    data = body.get("data") if isinstance(body, dict) else None
    if not isinstance(data, dict):
        raise ImagineArtError(
            "ImagineArt 返回了无法解析的响应",
            status_code=response.status_code,
            submission_uncertain=method == "POST",
        )
    return data


async def submit(
    client: httpx.AsyncClient,
    base_url: str,
    api_key: str,
    kind: str,
    model: str,
    model_input: dict[str, Any],
) -> str:
    """提交一次图片/视频生成，返回 generation id。"""
    data = await _request(
        client, "POST", f"{api_root(base_url)}/{kind}/generate", api_key,
        {"model": model, "input": model_input},
    )
    generation_id = data.get("id")
    if not isinstance(generation_id, str) or not generation_id.strip():
        raise ImagineArtError("ImagineArt 未返回任务 ID", submission_uncertain=True)
    return generation_id.strip()


async def generation_status(
    client: httpx.AsyncClient, base_url: str, api_key: str, generation_id: str
) -> dict[str, Any]:
    return await _request(
        client, "GET",
        f"{api_root(base_url)}/generations/{quote(generation_id, safe='')}/status",
        api_key,
    )


def _local_media(source: str) -> tuple[bytes, str]:
    if source.startswith("data:"):
        header, separator, encoded = source.partition(",")
        content_type = header[5:].split(";", 1)[0].strip().lower()
        if not separator or not header.endswith(";base64") or "/" not in content_type:
            raise ImagineArtError("参考素材编码无效")
        try:
            content = base64.b64decode(encoded, validate=True)
        except (ValueError, binascii.Error) as exc:
            raise ImagineArtError("参考素材编码无效") from exc
        if not content:
            raise ImagineArtError("参考素材内容为空")
        return content, content_type
    root = Path(settings.MEDIA_PATH).resolve()
    path = (root / source.removeprefix("/media/")).resolve()
    if root not in path.parents or not path.is_file():
        raise ImagineArtError("本地参考素材不存在")
    return path.read_bytes(), mimetypes.guess_type(path.name)[0] or "application/octet-stream"


async def resolve_media_url(
    client: httpx.AsyncClient, base_url: str, api_key: str, source: str
) -> str:
    """把参考素材换成 ImagineArt 能读取的公网 URL。

    公网 http(s) 地址原样使用；本地媒体和 data URI 上传为 ImagineArt asset。
    """
    if source.startswith(("http://", "https://")):
        parsed = urlsplit(source)
        if not parsed.netloc or parsed.username or parsed.password:
            raise ImagineArtError("参考素材需要可访问的公网 HTTP(S) 地址")
        return source
    if not source.startswith(("data:", "/media/")):
        raise ImagineArtError("ImagineArt 参考素材需要公网 URL、本地媒体或 data URI")
    content, content_type = _local_media(source)
    root = api_root(base_url)
    upload = await _request(
        client, "POST", f"{root}/assets/files/uploads", api_key,
        {"content_type": content_type, "content_length": len(content)},
    )
    asset_id, upload_url = upload.get("id"), upload.get("upload_url")
    if not asset_id or not isinstance(upload_url, str) or not upload_url:
        raise ImagineArtError("ImagineArt 上传响应缺少 asset 信息")
    try:
        # upload_url 是签名存储地址，不能把 API Key 发过去。
        put = await client.put(upload_url, content=content, headers={"Content-Type": content_type})
    except httpx.HTTPError as exc:
        raise ImagineArtError("ImagineArt 参考素材上传失败") from exc
    if put.status_code >= 400:
        raise ImagineArtError(
            f"ImagineArt 参考素材上传失败（HTTP {put.status_code}）",
            status_code=put.status_code,
        )
    deadline = asyncio.get_running_loop().time() + ASSET_POLL_TIMEOUT
    while True:
        try:
            asset = await _request(
                client, "GET", f"{root}/assets/files/{quote(str(asset_id), safe='')}/status", api_key
            )
        except ImagineArtError as exc:
            # 处理中状态接口可能短暂返回 5xx，超时前继续等。
            if exc.status_code is None or exc.status_code < 500:
                raise
            asset = {}
        status = asset.get("status")
        if status == "finished":
            return f"https://asset.imagine.art/processed/{asset_id}"
        if status == "error":
            raise ImagineArtError("ImagineArt 无法处理该参考素材")
        if asyncio.get_running_loop().time() >= deadline:
            raise ImagineArtError("ImagineArt 参考素材处理超时")
        await asyncio.sleep(ASSET_POLL_INTERVAL)
