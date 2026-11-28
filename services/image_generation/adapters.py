from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

from utils.image_protocol import ImageApiProtocol


class ImageProtocolAdapterError(ValueError):
    pass


@dataclass(frozen=True)
class ImageGenerationInput:
    model: str
    prompt: str
    resolution: str | None = None
    aspect_ratio: str | None = None
    count: int = 1
    output_format: str = "png"
    quality: str | None = None
    extra_body: dict[str, Any] | None = None
    cat_api: bool = False


@dataclass(frozen=True)
class PreparedImageRequest:
    path: str
    payload: dict[str, Any]
    images: tuple[str, ...] = ()


class ImageProtocolAdapter(Protocol):
    def prepare(self, request: ImageGenerationInput) -> PreparedImageRequest: ...


def _openai_size(resolution: str | None, aspect_ratio: str | None) -> str | None:
    """Map resolution aliases to sizes accepted by OpenAI-compatible image APIs."""
    value = (resolution or "").strip()
    if value and "x" in value.lower():
        return value.lower()
    if not value:
        return None

    ratio = (aspect_ratio or "").strip()
    try:
        width, height = (float(part) for part in ratio.split(":", 1))
    except (TypeError, ValueError, ZeroDivisionError):
        width = height = 1
    if width > height:
        return "1536x1024"
    if height > width:
        return "1024x1536"
    return "1024x1024"


class OpenAICompatibleImageAdapter:
    def prepare(self, request: ImageGenerationInput) -> PreparedImageRequest:
        payload: dict[str, Any] = {
            "model": request.model,
            "prompt": request.prompt,
            "n": max(1, min(4, int(request.count))),
        }
        size = _openai_size(request.resolution, request.aspect_ratio)
        if size:
            payload["size"] = size
        payload["output_format"] = request.output_format
        payload["quality"] = request.quality or "high"
        payload.update(request.extra_body or {})
        images = payload.pop("image", None) or []
        if isinstance(images, str):
            images = [images]
        if not isinstance(images, list) or any(not isinstance(image, str) or not image.strip() for image in images):
            raise ImageProtocolAdapterError("参考图片必须是图片地址列表")
        if images and request.cat_api:
            payload["images"] = [{"image_url": ref} for ref in images]
            return PreparedImageRequest(path="/images/edits", payload=payload)
        return PreparedImageRequest(
            path="/images/edits" if images else "/images/generations",
            payload=payload,
            images=tuple(images),
        )


class OpenRouterCompatibleImageAdapter:
    """OpenRouter-style image endpoint with mutually exclusive size controls."""

    def prepare(self, request: ImageGenerationInput) -> PreparedImageRequest:
        payload: dict[str, Any] = {
            "model": request.model,
            "prompt": request.prompt,
            "n": max(1, min(10, int(request.count))),
            "output_format": request.output_format,
        }
        resolution = (request.resolution or "").strip()
        has_explicit_size = "x" in resolution.lower()
        if has_explicit_size:
            payload["size"] = resolution.lower()
        elif resolution:
            payload["resolution"] = resolution
        if request.aspect_ratio and not has_explicit_size:
            payload["aspect_ratio"] = request.aspect_ratio
        if request.quality:
            payload["quality"] = request.quality
        payload.update(request.extra_body or {})
        if request.cat_api and payload.get("image"):
            payload["input_references"] = [
                {"type": "image_url", "image_url": {"url": ref}} for ref in payload.pop("image")
            ]
        return PreparedImageRequest(path="/images", payload=payload)


class VolcengineArkImageAdapter:
    """Ark Seedream request shape.

    ``sequential_image_generation`` 仅 Seedream 3.0 支持；4.0/5.0 已移除该参数，
    无条件传入会被 Ark 以 InvalidParameter（HTTP 400）拒绝。
    """

    def prepare(self, request: ImageGenerationInput) -> PreparedImageRequest:
        payload: dict[str, Any] = {
            "model": request.model,
            "prompt": request.prompt,
            "response_format": "url",
            "watermark": False,
        }
        if "seedream-3" in request.model.lower():
            payload["sequential_image_generation"] = "disabled"
        if request.resolution:
            payload["size"] = request.resolution
        payload["output_format"] = request.output_format
        payload.update(request.extra_body or {})
        return PreparedImageRequest(path="/images/generations", payload=payload)


class StudioPlatformImageAdapter:
    def prepare(self, request: ImageGenerationInput) -> PreparedImageRequest:
        payload = {"model":request.model, "prompt":request.prompt, "n":request.count,
                   "output_format":request.output_format, **(request.extra_body or {})}
        if request.resolution:
            payload["size"] = request.resolution
        if request.aspect_ratio:
            payload["aspect_ratio"] = request.aspect_ratio
        if isinstance(payload.get("image"), str):
            payload["image"] = [payload["image"]]
        return PreparedImageRequest(path="/images/generations", payload=payload)


_ADAPTERS: dict[ImageApiProtocol, ImageProtocolAdapter] = {
    ImageApiProtocol.openai_compatible: OpenAICompatibleImageAdapter(),
    ImageApiProtocol.novelvids: StudioPlatformImageAdapter(),
    ImageApiProtocol.openrouter_compatible: OpenRouterCompatibleImageAdapter(),
    ImageApiProtocol.volcengine_ark: VolcengineArkImageAdapter(),
}


def image_protocol_adapter(protocol: str) -> ImageProtocolAdapter:
    try:
        normalized = ImageApiProtocol(protocol)
        return _ADAPTERS[normalized]
    except (KeyError, ValueError) as exc:
        raise ImageProtocolAdapterError(f"不支持的生图接口协议: {protocol}") from exc
