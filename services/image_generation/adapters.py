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


# ImagineArt 模型目录（https://api.imagine.art/v1/models）里各生图模型声明的输入。
# 目录外的模型只传 prompt 和参考图，不猜测它没声明的参数。
# (模型名前缀, 声明的 resolution, 声明的 aspect_ratio, 是否有 -edit 变体)
_GPT_IMAGE_RATIOS = ("1:1", "4:3", "3:4", "3:2", "16:9", "9:16", "21:9", "2:3", "4:5")
_IMAGINEART_IMAGE_MODELS = (
    ("gpt-image-2.0", ("1K",), _GPT_IMAGE_RATIOS, True),
    ("gpt-image-", ("1K", "2K"), _GPT_IMAGE_RATIOS, True),
    ("seedream-5.5", ("1K", "1.5K", "2K"),
     ("1:1", "3:2", "2:3", "4:3", "3:4", "16:9", "9:16", "21:9"), True),
    ("nano-banana-2.1", ("1K",),
     ("1:1", "3:2", "2:3", "4:3", "3:4", "4:5", "5:4", "9:16", "16:9", "21:9"), True),
    ("nano-banana-", ("1K", "2K", "4K"),
     ("1:1", "3:2", "2:3", "4:3", "3:4", "4:5", "5:4", "9:16", "16:9", "21:9"), True),
    ("grok-imagine-", ("1k", "2k"),
     ("auto", "1:1", "16:9", "9:16", "4:3", "3:4", "3:2", "2:3"), True),
    ("imagineart-2.0", (),
     ("1:1", "9:16", "16:9", "4:3", "3:4", "2:3", "3:2", "21:9", "4:5", "5:4"), True),
    ("imagineart-1.5", (),
     ("1:1", "9:16", "16:9", "4:3", "3:4", "1:3", "3:1", "2:3", "3:2"), False),
    ("z-image-", (),
     ("1:1", "16:9", "4:3", "3:4", "3:1", "1:3", "3:2", "2:3", "21:9", "9:16"), False),
)
_RESOLUTION_TIERS = ("1K", "1.5K", "2K", "4K")


def _imagineart_resolution(value: str | None, declared: tuple[str, ...]) -> str | None:
    """把清晰度档位或像素尺寸映射到模型声明的 resolution，超出时向下取档。"""
    if not declared or not (value or "").strip():
        return None
    text = value.strip()
    for option in declared:
        if text.lower() == option.lower():
            return option
    if "x" in text.lower():
        try:
            width, height = (float(part) for part in text.lower().split("x", 1))
        except ValueError:
            return None
        long_edge = max(width, height)
        text = "1K" if long_edge <= 1600 else "1.5K" if long_edge <= 2400 else \
            "2K" if long_edge <= 3200 else "4K"
    if text.upper() not in _RESOLUTION_TIERS:
        return None
    wanted = _RESOLUTION_TIERS.index(text.upper())
    supported = [option for option in declared
                 if _RESOLUTION_TIERS.index(option.upper()) <= wanted]
    return supported[-1] if supported else declared[0]


class ImagineArtImageAdapter:
    """ImagineArt 异步生图：POST /image/generate，带参考图时用 -edit 变体。

    只传目录里声明的输入；output_format/quality 等未声明字段不发送，
    GIF 动图在该目录里没有对应模型，直接报错而不是悄悄返回静态图。
    """

    def prepare(self, request: ImageGenerationInput) -> PreparedImageRequest:
        extra = request.extra_body or {}
        if request.output_format.lower() == "gif" or extra.get("frame_count"):
            raise ImageProtocolAdapterError("ImagineArt 协议不支持 GIF 动图，请换一个生图模型或输出格式")
        if len(request.prompt) > 2000:
            raise ImageProtocolAdapterError("ImagineArt 生图提示词不能超过 2000 个字符")
        images = extra.get("image") or []
        if isinstance(images, str):
            images = [images]
        if not isinstance(images, list) or any(
            not isinstance(image, str) or not image.strip() for image in images
        ):
            raise ImageProtocolAdapterError("参考图片必须是图片地址列表")
        if len(images) > 10:
            raise ImageProtocolAdapterError("ImagineArt 生图最多支持 10 张参考图片")

        model = request.model.strip()
        base = model.removesuffix("-edit")
        spec = next(
            (item for item in _IMAGINEART_IMAGE_MODELS if base.lower().startswith(item[0])),
            None,
        )
        if images:
            if spec is not None and not spec[3]:
                raise ImageProtocolAdapterError(f"{base} 不接受参考图片，请换一个支持编辑的模型")
            model = f"{base}-edit"
        elif model != base:
            raise ImageProtocolAdapterError(f"{model} 需要参考图片，请提供参考图或改用 {base}")

        model_input: dict[str, Any] = {"prompt": request.prompt}
        if images:
            model_input["image_urls"] = list(images)
        if spec is not None:
            if request.aspect_ratio in spec[2]:
                model_input["aspect_ratio"] = request.aspect_ratio
            resolution = _imagineart_resolution(request.resolution, spec[1])
            if resolution:
                model_input["resolution"] = resolution
        return PreparedImageRequest(
            path="/image/generate",
            payload={"model": model, "input": model_input},
        )


_ADAPTERS: dict[ImageApiProtocol, ImageProtocolAdapter] = {
    ImageApiProtocol.openai_compatible: OpenAICompatibleImageAdapter(),
    ImageApiProtocol.novelvids: StudioPlatformImageAdapter(),
    ImageApiProtocol.openrouter_compatible: OpenRouterCompatibleImageAdapter(),
    ImageApiProtocol.volcengine_ark: VolcengineArkImageAdapter(),
    ImageApiProtocol.imagineart: ImagineArtImageAdapter(),
}


def image_protocol_adapter(protocol: str) -> ImageProtocolAdapter:
    try:
        normalized = ImageApiProtocol(protocol)
        return _ADAPTERS[normalized]
    except (KeyError, ValueError) as exc:
        raise ImageProtocolAdapterError(f"不支持的生图接口协议: {protocol}") from exc
