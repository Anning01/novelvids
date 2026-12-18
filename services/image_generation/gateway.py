from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx
from services.platform.call_errors import platform_error_text, response_error_body

from services.image_generation.adapters import (
    ImageGenerationInput,
    image_protocol_adapter,
)
from services.image_generation.uploads import image_uploads
from utils.image_protocol import ImageApiProtocol, is_cat_media_api

logger = logging.getLogger(__name__)


class ImageGenerationError(RuntimeError):
    def __init__(self, message, *, submission_uncertain=True):
        super().__init__(message)
        self.submission_uncertain = submission_uncertain


@dataclass(frozen=True)
class GeneratedImage:
    url: str | None = None
    b64_json: str | None = None
    keep_local: bool = False


def _endpoint(base_url: str, path: str) -> str:
    return f"{base_url.rstrip('/')}/{path.lstrip('/')}"


def _safe_endpoint(value: str) -> str:
    parsed = urlsplit(value)
    hostname = parsed.hostname or ""
    if parsed.port is not None:
        hostname = f"{hostname}:{parsed.port}"
    return urlunsplit((parsed.scheme, hostname, parsed.path, "", ""))


def _request_id(response: httpx.Response) -> str | None:
    for name in ("x-request-id", "request-id", "x-volc-request-id"):
        value = response.headers.get(name)
        if value:
            return value
    return None


def _provider_error(data: Any) -> str | None:
    """只提取结构化供应商错误，避免把 HTML 或请求内容原样暴露给调用方。"""
    if not isinstance(data, dict):
        return None
    error = data.get("error")
    if isinstance(error, dict):
        code = str(error.get("code") or error.get("type") or "PROVIDER_ERROR")[:80]
        message = str(error.get("message") or "生图供应商请求失败")[:500]
        return f"{message}（{code}）"
    if isinstance(error, str) and error.strip():
        return error.strip()[:500]
    message = data.get("message") or data.get("detail")
    if isinstance(message, str) and message.strip():
        code = data.get("code") or data.get("type")
        normalized = message.strip()[:500]
        if code is not None and str(code).strip():
            return f"{normalized}（{str(code).strip()[:80]}）"
        return normalized
    return None


def _http_provider_error(response: httpx.Response) -> str | None:
    """从供应商 HTTP 4xx 响应体里安全提取 error.message（豆包/智谱/通义等）。"""
    try:
        return _provider_error(response.json())
    except ValueError:
        return None


def _capacity_retry_delay(response: httpx.Response) -> int | None:
    # CAT admission rejects before creating a receipt. Forwarded provider errors carry a receipt.
    if (response.status_code != 429 or _request_id(response) or response.headers.get("x-cat-request-id")
            or response.headers.get("x-novelvids-request-id")):
        return None
    try:
        body = response.json()
    except ValueError:
        return None
    error = body.get("error") if isinstance(body, dict) else None
    if not isinstance(error, dict) or error.get("code") != "rate_limit_exceeded":
        return None
    if error.get("message") != "模型并发已满，请稍后重试":
        return None
    delay = response.headers.get("retry-after", "")
    return max(1, int(delay)) if delay.isascii() and delay.isdigit() and len(delay) < 10 else 2


def _payload_error(payload: Any) -> tuple[str | None, int | None, str | None]:
    """Return sanitized details from providers that wrap errors in HTTP 200."""
    if not isinstance(payload, dict) or not isinstance(payload.get("error"), dict):
        return None, None, None
    error = payload["error"]
    metadata = error.get("metadata") if isinstance(error.get("metadata"), dict) else {}
    raw_code = metadata.get("router_code") or error.get("code") or metadata.get("error_type")
    raw_status = metadata.get("original_status_code")
    raw_request_id = metadata.get("request_id")
    code = str(raw_code)[:80] if raw_code is not None else "PROVIDER_ERROR"
    status = raw_status if isinstance(raw_status, int) else None
    request_id = str(raw_request_id)[:120] if raw_request_id else None
    return code, status, request_id


def _parse_images(payload: Any, *, keep_local=False) -> list[GeneratedImage]:
    if not isinstance(payload, dict):
        return []
    raw_items = payload.get("data")
    if not isinstance(raw_items, list):
        raw_items = payload.get("images")
    if not isinstance(raw_items, list):
        return []

    images: list[GeneratedImage] = []
    for item in raw_items:
        if isinstance(item, str) and item.strip():
            images.append(GeneratedImage(url=item.strip(), keep_local=keep_local))
            continue
        if not isinstance(item, dict):
            continue
        url = item.get("url")
        b64_json = item.get("b64_json") or item.get("base64")
        if isinstance(url, str) and url.strip():
            images.append(GeneratedImage(url=url.strip(), keep_local=keep_local))
        elif not keep_local and isinstance(b64_json, str) and b64_json.strip():
            images.append(GeneratedImage(b64_json=b64_json.strip()))
    return images


async def _generate_images_imagineart(
    *, base_url: str, api_key: str, prepared, count: int, timeout: float | None,
) -> list[GeneratedImage]:
    """ImagineArt 是异步接口：逐张提交并轮询到完成（目录里没有 n 参数）。"""
    from services import imagineart

    model_input = dict(prepared.payload["input"])
    generated: list[GeneratedImage] = []
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            references = model_input.get("image_urls") or []
            if references:
                model_input["image_urls"] = [
                    await imagineart.resolve_media_url(client, base_url, api_key, ref)
                    for ref in references
                ]
            for _ in range(max(1, int(count))):
                generation_id = await imagineart.submit(
                    client, base_url, api_key, "image",
                    prepared.payload["model"], model_input,
                )
                deadline = None if timeout is None else \
                    asyncio.get_running_loop().time() + timeout
                while True:
                    await asyncio.sleep(imagineart.GENERATION_POLL_INTERVAL)
                    data = await imagineart.generation_status(
                        client, base_url, api_key, generation_id
                    )
                    status = data.get("status")
                    if status == "completed":
                        images = _parse_images(data)
                        if not images:
                            raise ImageGenerationError("ImagineArt 生图完成但未返回图片")
                        generated.extend(images)
                        break
                    if status == "failed":
                        raise ImageGenerationError(
                            "ImagineArt 生图任务失败", submission_uncertain=False
                        )
                    if deadline is not None and asyncio.get_running_loop().time() >= deadline:
                        raise ImageGenerationError(
                            f"ImagineArt 生图超时，任务 {generation_id} 仍在处理中"
                        )
    except imagineart.ImagineArtError as exc:
        message = str(exc).replace(api_key, "[redacted]") if api_key else str(exc)
        raise ImageGenerationError(
            message, submission_uncertain=exc.submission_uncertain
        ) from exc
    return generated


async def generate_images(
    *,
    base_url: str,
    api_key: str,
    model: str,
    prompt: str,
    api_protocol: str = ImageApiProtocol.openai_compatible.value,
    resolution: str | None = None,
    aspect_ratio: str | None = None,
    count: int = 1,
    output_format: str = "png",
    quality: str | None = None,
    extra_body: dict[str, Any] | None = None,
    timeout: float | None = 600,
    group_id: int | None = None,
    config_id: int | None = None,
) -> list[GeneratedImage]:
    """Generate images through a backend-configured provider protocol."""
    # Only media used by a model leaves the workstation.
    images = (extra_body or {}).get("image")
    cat_api = is_cat_media_api(api_protocol, api_key, base_url)
    if images and cat_api:
        from services.oss.studio_client import studio_client
        from services.video.base import VideoProviderError

        refs = [images] if isinstance(images, str) else images
        try:
            studio = studio_client(None, base_url=base_url, api_key=api_key)
            if not studio:
                raise ImageGenerationError("本地猫影的平台密钥尚未配置", submission_uncertain=False)
            extra_body = {**extra_body, "image": [await studio.resolve(ref) for ref in refs]}
        except VideoProviderError as exc:
            raise ImageGenerationError(str(exc), submission_uncertain=False) from exc
    elif images and api_protocol in {ImageApiProtocol.openrouter_compatible.value, ImageApiProtocol.volcengine_ark.value}:
        # A directly configured provider cannot resolve Cat account-private references.
        from services.oss.studio_client import inline_local_image
        refs = [images] if isinstance(images, str) else images
        direct = [await asyncio.to_thread(inline_local_image, ref) if ref.startswith("/media/") else ref for ref in refs]
        extra_body = {**extra_body, "image": direct[0] if isinstance(images, str) else direct}
    prepared = image_protocol_adapter(api_protocol).prepare(
        ImageGenerationInput(
            model=model,
            prompt=prompt,
            resolution=resolution,
            aspect_ratio=aspect_ratio,
            count=count,
            output_format=output_format,
            quality=quality,
            extra_body=extra_body,
            cat_api=cat_api,
        )
    )
    if api_protocol == ImageApiProtocol.imagineart.value:
        return await _generate_images_imagineart(
            base_url=base_url, api_key=api_key, prepared=prepared,
            count=count, timeout=timeout,
        )
    endpoint = _endpoint(base_url, prepared.path)
    safe_endpoint = _safe_endpoint(endpoint)
    logger.info(
        "image_generation_outbound protocol=%s endpoint=%s model=%s size=%s count=%s",
        api_protocol,
        safe_endpoint,
        model,
        prepared.payload.get("size"),
        count,
    )

    try:
        platform_call = None
        if api_protocol == ImageApiProtocol.novelvids.value:
            from services.billing.platform import begin_platform_image
            platform_call = await begin_platform_image(
                base_url, model, api_key, group_id=group_id, config_id=config_id
            )
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=not cat_api) as client:
            headers = {"Authorization": f"Bearer {api_key}"}
            if group_id is not None:
                headers["X-Cat-Group-Id"] = str(group_id)
            if cat_api:
                from uuid import uuid4
                headers["X-NovelVids-Capabilities"] = "pixel_tier_images"
                headers["Idempotency-Key"] = str(platform_call.request_key if platform_call else uuid4())
            if prepared.images:
                try:
                    files = await image_uploads(client, prepared.images)
                except (ValueError, OSError) as exc:
                    raise ImageGenerationError("参考图片无法读取或格式不受支持") from exc
                response = await client.post(endpoint, headers=headers,
                    data={key: str(value) for key, value in prepared.payload.items()}, files=files)
            else:
                while True:
                    response = await client.post(endpoint, headers=headers, json=prepared.payload)
                    delay = _capacity_retry_delay(response) if api_protocol == ImageApiProtocol.novelvids.value else None
                    if delay is None:
                        break
                    await asyncio.sleep(delay)
            if platform_call:
                from services.billing.platform import capture_platform_response
                await capture_platform_response(platform_call, response)
    except httpx.HTTPError as exc:
        logger.warning(
            "image_generation_network_error protocol=%s endpoint=%s error_type=%s",
            api_protocol,
            safe_endpoint,
            type(exc).__name__,
        )
        raise ImageGenerationError("生图供应商网络请求失败") from exc

    request_id = _request_id(response)
    if response.status_code >= 400:
        if cat_api:
            raise ImageGenerationError(platform_error_text(response_error_body(response), secret=api_key,
                status=response.status_code, request_id=response.headers.get("x-cat-request-id") or request_id),
                submission_uncertain=response.status_code not in {400, 401, 402, 403, 404, 413, 415, 422, 429})
        provider_error = _http_provider_error(response)
        if provider_error and api_key:
            provider_error = provider_error.replace(api_key, '[redacted]')
        logger.warning(
            "image_generation_http_error protocol=%s endpoint=%s status=%s request_id=%s has_provider_detail=%s",
            api_protocol,
            safe_endpoint,
            response.status_code,
            request_id or "-",
            bool(provider_error),
        )
        suffix = f"，request_id={request_id}" if request_id else ""
        uncertain = response.status_code not in {400, 401, 402, 403, 404, 413, 415, 422, 429}
        if provider_error:
            raise ImageGenerationError(
                f"生图供应商请求失败：{provider_error}（HTTP {response.status_code}{suffix}）",
                submission_uncertain=uncertain,
            )
        raise ImageGenerationError(
            f"生图供应商请求失败（HTTP {response.status_code}{suffix}）", submission_uncertain=uncertain,
        )

    try:
        payload = response.json()
    except ValueError as exc:
        logger.warning(
            "image_generation_invalid_json protocol=%s endpoint=%s status=%s request_id=%s",
            api_protocol,
            safe_endpoint,
            response.status_code,
            request_id or "-",
        )
        raise ImageGenerationError("生图供应商返回了无法解析的响应") from exc

    if cat_api and isinstance(payload, dict):
        error_payload = payload if payload.get("error") or payload.get("success") is False or payload.get("status") == "failed" else None
        items = payload.get("data")
        if not error_payload and isinstance(items, list) and items and all(isinstance(i, dict) and i.get("error") for i in items):
            error_payload = {"errors": items}
        if error_payload:
            raise ImageGenerationError(platform_error_text(error_payload, secret=api_key,
                request_id=response.headers.get("x-cat-request-id") or request_id))
    error_code, original_status, payload_request_id = _payload_error(payload)
    request_id = request_id or payload_request_id
    if error_code:
        logger.warning(
            "image_generation_provider_error protocol=%s endpoint=%s status=%s "
            "original_status=%s request_id=%s code=%s",
            api_protocol,
            safe_endpoint,
            response.status_code,
            original_status or "-",
            request_id or "-",
            error_code,
        )
        status_suffix = f"，上游 HTTP {original_status}" if original_status else ""
        request_suffix = f"，request_id={request_id}" if request_id else ""
        raise ImageGenerationError(
            f"生图供应商返回错误（{error_code}{status_suffix}{request_suffix}）"
        )

    images = _parse_images(payload, keep_local=api_protocol == ImageApiProtocol.novelvids.value)
    keys = sorted(payload.keys()) if isinstance(payload, dict) else []
    logger.info(
        "image_generation_inbound protocol=%s endpoint=%s status=%s request_id=%s keys=%s image_count=%s",
        api_protocol,
        safe_endpoint,
        response.status_code,
        request_id or "-",
        keys,
        len(images),
    )
    if not images:
        suffix = f"（request_id={request_id}）" if request_id else ""
        raise ImageGenerationError(f"生图供应商未返回图片{suffix}")
    return images
