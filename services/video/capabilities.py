"""后台定义的视频模型能力与请求参数校验。"""

from __future__ import annotations

from utils.messages import localized_message

from dataclasses import dataclass, replace

from fastapi import HTTPException
from pydantic import BaseModel, Field, TypeAdapter, ValidationError
from schemas.config import VideoGenerationCapabilitiesOut

from utils.enums import VideoGenerationModelTypeEnum
from utils.image_protocol import ImageApiProtocol


COMMON_RATIOS = ("16:9", "4:3", "1:1", "3:4", "9:16", "21:9", "adaptive")
GENERATION_MODES = ("reference", "keyframes")


@dataclass(frozen=True)
class VideoModelCapabilities:
    resolutions: tuple[str, ...]
    aspect_ratios: tuple[str, ...]
    aspect_ratios_by_mode: dict[str, tuple[str, ...]]
    output_formats: tuple[str, ...]
    generation_modes: tuple[str, ...]
    duration_min: int
    duration_max: int
    supports_auto_duration: bool
    supports_audio: bool
    max_reference_images: int
    max_reference_videos: int
    max_reference_audios: int
    reference_video_duration_max: int
    reference_video_total_duration_max: int
    reference_audio_duration_max: int
    reference_audio_total_duration_max: int
    reference_audio_duration_min: int
    max_request_size_mb: int | None
    reference_audio_without_output_toggle: bool = False
    supports_return_last_frame: bool = True
    system_audio_asset_scheme: str | None = None
    supports_audio_data_uri: bool = True
    supports_temporary_file_upload: bool = False
    input_output_video_duration_max: int | None = None
    reference_video_side_min: int | None = None
    reference_video_side_max: int | None = None
    reference_image_formats: tuple[str, ...] = ("jpg", "jpeg", "png", "webp", "bmp", "tiff", "gif", "heic", "heif")
    reference_video_formats: tuple[str, ...] = ("mp4", "mov")
    reference_video_codecs: tuple[str, ...] = ("h264", "hevc")
    reference_video_audio_codecs: tuple[str, ...] = ("aac", "mp3")
    reference_video_resolutions: tuple[str, ...] = ("480p", "720p", "1080p", "4k")
    reference_image_max_size_mb: int = 30
    reference_video_max_size_mb: int = 200
    reference_media_duration_min: int = 2
    reference_media_ratio_min: float = 0.4
    reference_media_ratio_max: float = 2.5
    reference_media_side_min: int = 300
    reference_media_side_max: int = 6000
    reference_video_pixels_min: int = 409600
    reference_video_pixels_max: int = 8295044
    reference_video_fps_min: float = 24
    reference_video_fps_max: float = 60
    default_resolution: str = "720p"
    default_aspect_ratio: str = "adaptive"
    default_output_format: str = "mp4"
    default_generate_audio: bool = True
    duration_choices: tuple[int, ...] = ()
    api_protocol: ImageApiProtocol = ImageApiProtocol.volcengine_ark

    def public_dict(self) -> dict:
        return {
            "resolutions": list(self.resolutions),
            "aspect_ratios": list(self.aspect_ratios),
            "aspect_ratios_by_mode": {
                mode: list(values)
                for mode, values in self.aspect_ratios_by_mode.items()
            },
            "output_formats": list(self.output_formats),
            "generation_modes": list(self.generation_modes),
            "duration_choices": list(self.duration_choices),
            "duration_min": self.duration_min,
            "duration_max": self.duration_max,
            "supports_auto_duration": self.supports_auto_duration,
            "supports_audio": self.supports_audio,
            "max_reference_images": self.max_reference_images,
            "max_reference_videos": self.max_reference_videos,
            "max_reference_audios": self.max_reference_audios,
            "reference_audio_without_output_toggle": self.reference_audio_without_output_toggle,
            "reference_video_duration_max": self.reference_video_duration_max,
            "reference_video_total_duration_max": self.reference_video_total_duration_max,
            "reference_audio_duration_max": self.reference_audio_duration_max,
            "reference_audio_total_duration_max": self.reference_audio_total_duration_max,
            "reference_audio_duration_min": self.reference_audio_duration_min,
            "max_request_size_mb": self.max_request_size_mb,
            "supports_return_last_frame": self.supports_return_last_frame,
            "system_audio_asset_scheme": self.system_audio_asset_scheme,
            "supports_audio_data_uri": self.supports_audio_data_uri,
            "supports_temporary_file_upload": self.supports_temporary_file_upload,
            "input_output_video_duration_max": self.input_output_video_duration_max,
            "reference_video_side_min": self.reference_video_side_min,
            "reference_video_side_max": self.reference_video_side_max,
            "reference_image_formats": list(self.reference_image_formats),
            "reference_video_formats": list(self.reference_video_formats),
            "reference_video_codecs": list(self.reference_video_codecs),
            "reference_video_audio_codecs": list(self.reference_video_audio_codecs),
            "reference_video_resolutions": list(self.reference_video_resolutions),
            "reference_image_max_size_mb": self.reference_image_max_size_mb,
            "reference_video_max_size_mb": self.reference_video_max_size_mb,
            "reference_media_duration_min": self.reference_media_duration_min,
            "reference_media_ratio_min": self.reference_media_ratio_min,
            "reference_media_ratio_max": self.reference_media_ratio_max,
            "reference_media_side_min": self.reference_media_side_min,
            "reference_media_side_max": self.reference_media_side_max,
            "reference_video_pixels_min": self.reference_video_pixels_min,
            "reference_video_pixels_max": self.reference_video_pixels_max,
            "reference_video_fps_min": self.reference_video_fps_min,
            "reference_video_fps_max": self.reference_video_fps_max,
            "default_resolution": self.default_resolution,
            "default_aspect_ratio": self.default_aspect_ratio,
            "default_output_format": self.default_output_format,
            "default_generate_audio": self.default_generate_audio,
        }


@dataclass(frozen=True)
class VideoGenerationSelection:
    resolution: str
    aspect_ratio: str
    duration: int
    output_format: str
    generate_audio: bool
    return_last_frame: bool


CAPABILITIES: dict[VideoGenerationModelTypeEnum, VideoModelCapabilities] = {
    VideoGenerationModelTypeEnum.seedance_2: VideoModelCapabilities(
        resolutions=("480p", "720p", "1080p", "4k"),
        aspect_ratios=COMMON_RATIOS,
        aspect_ratios_by_mode={mode: COMMON_RATIOS for mode in GENERATION_MODES},
        output_formats=("mp4",),
        generation_modes=GENERATION_MODES,
        duration_min=4,
        duration_max=15,
        supports_auto_duration=True,
        supports_audio=True,
        max_reference_images=9,
        max_reference_videos=3,
        max_reference_audios=3,
        reference_video_duration_max=15,
        reference_video_total_duration_max=15,
        reference_audio_duration_max=15,
        reference_audio_total_duration_max=15,
        reference_audio_duration_min=2,
        max_request_size_mb=64,
    ),
    VideoGenerationModelTypeEnum.seedance_2_fast: VideoModelCapabilities(
        resolutions=("480p", "720p"),
        aspect_ratios=COMMON_RATIOS,
        aspect_ratios_by_mode={mode: COMMON_RATIOS for mode in GENERATION_MODES},
        output_formats=("mp4",),
        generation_modes=GENERATION_MODES,
        duration_min=4,
        duration_max=15,
        supports_auto_duration=True,
        supports_audio=True,
        max_reference_images=9,
        max_reference_videos=3,
        max_reference_audios=3,
        reference_video_duration_max=15,
        reference_video_total_duration_max=15,
        reference_audio_duration_max=15,
        reference_audio_total_duration_max=15,
        reference_audio_duration_min=2,
        max_request_size_mb=64,
    ),
    VideoGenerationModelTypeEnum.seedance_2_mini: VideoModelCapabilities(
        resolutions=("480p", "720p"),
        aspect_ratios=COMMON_RATIOS,
        aspect_ratios_by_mode={mode: COMMON_RATIOS for mode in GENERATION_MODES},
        output_formats=("mp4",),
        generation_modes=GENERATION_MODES,
        duration_min=4,
        duration_max=15,
        supports_auto_duration=True,
        supports_audio=True,
        max_reference_images=9,
        max_reference_videos=3,
        max_reference_audios=3,
        reference_video_duration_max=15,
        reference_video_total_duration_max=15,
        reference_audio_duration_max=15,
        reference_audio_total_duration_max=15,
        reference_audio_duration_min=2,
        max_request_size_mb=64,
    ),
    VideoGenerationModelTypeEnum.seedance_2_5: VideoModelCapabilities(
        resolutions=("480p", "720p", "1080p"),
        aspect_ratios=COMMON_RATIOS,
        aspect_ratios_by_mode={
            "reference": COMMON_RATIOS,
            "keyframes": ("adaptive",),
        },
        output_formats=("mp4", "mov"),
        generation_modes=GENERATION_MODES,
        duration_min=4,
        duration_max=30,
        supports_auto_duration=True,
        supports_audio=True,
        max_reference_images=30,
        max_reference_videos=10,
        max_reference_audios=10,
        reference_video_duration_max=30,
        reference_video_total_duration_max=30,
        reference_audio_duration_max=30,
        reference_audio_total_duration_max=30,
        reference_audio_duration_min=2,
        max_request_size_mb=64,
    ),
    VideoGenerationModelTypeEnum.minimax_h3: VideoModelCapabilities(
        resolutions=("768P", "2K"),
        aspect_ratios=COMMON_RATIOS,
        aspect_ratios_by_mode={
            "reference": COMMON_RATIOS,
            "keyframes": ("adaptive",),
        },
        output_formats=("mp4",),
        generation_modes=GENERATION_MODES,
        duration_min=4,
        duration_max=15,
        supports_auto_duration=False,
        supports_audio=True,
        max_reference_images=9,
        max_reference_videos=3,
        max_reference_audios=3,
        reference_video_duration_max=15,
        reference_video_total_duration_max=15,
        reference_audio_duration_max=15,
        reference_audio_total_duration_max=15,
        reference_audio_duration_min=2,
        max_request_size_mb=64,
        # 官方不返回尾帧时，由完成态收口服务通过 FFmpeg 从成片提取。
        supports_return_last_frame=True,
        reference_image_formats=("jpg", "jpeg", "png", "webp", "heic", "heif"),
        reference_video_formats=("mp4", "mov"),
        reference_video_codecs=("h264", "hevc"),
        reference_video_audio_codecs=("aac", "mp3"),
        reference_video_resolutions=(),
        reference_image_max_size_mb=30,
        reference_video_max_size_mb=50,
        reference_media_duration_min=2,
        reference_media_ratio_min=0.4,
        reference_media_ratio_max=2.5,
        reference_media_side_min=256,
        reference_media_side_max=5760,
        reference_video_pixels_min=256 * 256,
        reference_video_pixels_max=5760 * 5760,
        reference_video_fps_min=23.976,
        reference_video_fps_max=60,
        default_resolution="768P",
        default_aspect_ratio="16:9",
        default_output_format="mp4",
        default_generate_audio=True,
        api_protocol=ImageApiProtocol.minimax,
    ),
    VideoGenerationModelTypeEnum.wan_3: VideoModelCapabilities(
        resolutions=("480P", "720P", "1080P"),
        aspect_ratios=("adaptive", "16:9", "4:3", "1:1", "3:4", "9:16"),
        aspect_ratios_by_mode={
            mode: ("adaptive", "16:9", "4:3", "1:1", "3:4", "9:16")
            for mode in GENERATION_MODES
        },
        output_formats=("mp4",),
        generation_modes=GENERATION_MODES,
        duration_min=2,
        duration_max=30,
        supports_auto_duration=True,
        supports_audio=True,
        max_reference_images=10,
        max_reference_videos=5,
        max_reference_audios=5,
        reference_video_duration_max=15,
        reference_video_total_duration_max=15,
        reference_audio_duration_max=15,
        reference_audio_total_duration_max=15,
        reference_audio_duration_min=1,
        max_request_size_mb=None,
        # 官方不返回尾帧时，由完成态收口服务通过 FFmpeg 从成片提取。
        supports_return_last_frame=True,
        supports_audio_data_uri=False,
        supports_temporary_file_upload=True,
        input_output_video_duration_max=30,
        reference_image_formats=("jpg", "jpeg", "png", "bmp", "webp"),
        reference_video_formats=("mp4", "mov"),
        reference_video_codecs=(),
        reference_video_audio_codecs=(),
        reference_video_resolutions=(),
        reference_image_max_size_mb=20,
        reference_video_max_size_mb=100,
        reference_media_duration_min=1,
        reference_media_ratio_min=0.125,
        reference_media_ratio_max=8.0,
        reference_media_side_min=240,
        reference_media_side_max=8000,
        reference_video_side_min=240,
        reference_video_side_max=4096,
        reference_video_pixels_min=240 * 240,
        reference_video_pixels_max=4096 * 4096,
        reference_video_fps_min=0,
        reference_video_fps_max=1000,
        default_resolution="1080P",
        default_aspect_ratio="adaptive",
        default_output_format="mp4",
        default_generate_audio=True,
        api_protocol=ImageApiProtocol.dashscope,
    ),
}


# Flash 沿用 2.5 协议，仅分辨率和参考素材数量不同。
CAPABILITIES[VideoGenerationModelTypeEnum.seedance_2_5_flash] = replace(
    CAPABILITIES[VideoGenerationModelTypeEnum.seedance_2_5],
    resolutions=("480p", "720p"),
    max_reference_images=10,
    max_reference_videos=5,
    max_reference_audios=5,
)

# 独立渠道能力，避免向 AutoDL 暴露官方接口专属参数。
CAPABILITIES[VideoGenerationModelTypeEnum.minimax_h3_autodl] = replace(
    CAPABILITIES[VideoGenerationModelTypeEnum.minimax_h3],
    resolutions=("480p", "768p"),
    aspect_ratios=("16:9", "9:16", "1:1"),
    aspect_ratios_by_mode={"reference": ("16:9", "9:16", "1:1")},
    generation_modes=("reference",),
    duration_min=1,
    max_reference_videos=0,
    reference_video_duration_max=0,
    reference_video_total_duration_max=0,
    reference_image_formats=("jpg", "jpeg", "png", "webp"),
    supports_audio_data_uri=False,
    default_resolution="768p",
    api_protocol=ImageApiProtocol.autodl,
)


_GUANGYING_RATIOS = ("9:16", "16:9", "4:3", "3:4", "1:1")
CAPABILITIES[VideoGenerationModelTypeEnum.guangying_100] = replace(
    CAPABILITIES[VideoGenerationModelTypeEnum.seedance_2_5],
    api_protocol=ImageApiProtocol.guangying,
    resolutions=("720p",), default_resolution="720p",
    duration_min=5, duration_max=30, supports_auto_duration=False,
    generation_modes=("reference",), aspect_ratios=_GUANGYING_RATIOS,
    aspect_ratios_by_mode={"reference": _GUANGYING_RATIOS}, default_aspect_ratio="9:16",
    output_formats=("mp4",), supports_return_last_frame=False,
    supports_audio=False, default_generate_audio=False, supports_temporary_file_upload=True,
)


_TASK_RATIOS = ("16:9", "9:16", "21:9", "4:3", "3:4")
PROTOCOL_CAPABILITIES = {
    ImageApiProtocol.guangying: {
        model: CAPABILITIES[VideoGenerationModelTypeEnum.guangying_100]
        for model in (VideoGenerationModelTypeEnum.seedance_2_5, VideoGenerationModelTypeEnum.guangying_100)
    },
    ImageApiProtocol.video_tasks: {
        VideoGenerationModelTypeEnum.seedance_2_5: replace(
            CAPABILITIES[VideoGenerationModelTypeEnum.guangying_100],
            api_protocol=ImageApiProtocol.video_tasks, aspect_ratios=_TASK_RATIOS,
            aspect_ratios_by_mode={"reference": _TASK_RATIOS}, reference_audio_without_output_toggle=True,
        ),
    },
    ImageApiProtocol.unified_video: {
        model_type: replace(
            CAPABILITIES[model_type],
            resolutions=tuple(value for value in CAPABILITIES[model_type].resolutions if value != "4k"),
            output_formats=("mp4",),
            supports_auto_duration=False,
            supports_audio_data_uri=False,
            api_protocol=ImageApiProtocol.unified_video,
        )
        for model_type in (
            VideoGenerationModelTypeEnum.seedance_2,
            VideoGenerationModelTypeEnum.seedance_2_fast,
            VideoGenerationModelTypeEnum.seedance_2_mini,
            VideoGenerationModelTypeEnum.seedance_2_5,
        )
    },
    ImageApiProtocol.novelvids: {
        kind: replace(caps, api_protocol=ImageApiProtocol.novelvids, supports_auto_duration=False,
                      supports_temporary_file_upload=True, supports_audio_data_uri=True, output_formats=caps.output_formats)
        for kind, caps in CAPABILITIES.items()
    },
    # ImagineArt 目录（https://api.imagine.art/v1/models）里各模型的声明上限：
    # Seedance 参考素材只有图片和音频，MiniMax H3 只有纯文本和首尾帧变体。
    ImageApiProtocol.imagineart: {
        **{
            model_type: replace(
                CAPABILITIES[model_type], api_protocol=ImageApiProtocol.imagineart,
                resolutions=tuple(value for value in CAPABILITIES[model_type].resolutions
                                  if value != "4k"),
                output_formats=("mp4",), max_reference_images=9,
                max_reference_videos=0, max_reference_audios=3,
                supports_temporary_file_upload=True,
            )
            for model_type in (
                VideoGenerationModelTypeEnum.seedance_2,
                VideoGenerationModelTypeEnum.seedance_2_fast,
                VideoGenerationModelTypeEnum.seedance_2_mini,
            )
        },
        VideoGenerationModelTypeEnum.seedance_2_5: replace(
            CAPABILITIES[VideoGenerationModelTypeEnum.seedance_2_5],
            api_protocol=ImageApiProtocol.imagineart, output_formats=("mp4",),
            max_reference_images=10, max_reference_videos=0, max_reference_audios=10,
            supports_temporary_file_upload=True,
        ),
        VideoGenerationModelTypeEnum.seedance_2_5_flash: replace(
            CAPABILITIES[VideoGenerationModelTypeEnum.seedance_2_5_flash],
            api_protocol=ImageApiProtocol.imagineart, output_formats=("mp4",),
            max_reference_images=10, max_reference_videos=0, max_reference_audios=5,
            supports_temporary_file_upload=True,
        ),
        VideoGenerationModelTypeEnum.minimax_h3: replace(
            CAPABILITIES[VideoGenerationModelTypeEnum.minimax_h3],
            api_protocol=ImageApiProtocol.imagineart,
            resolutions=("480P", "768P"), default_resolution="768P",
            aspect_ratios=("16:9", "21:9", "4:3", "1:1", "3:4", "9:16"),
            aspect_ratios_by_mode={
                mode: ("16:9", "21:9", "4:3", "1:1", "3:4", "9:16")
                for mode in GENERATION_MODES
            },
            duration_min=5, max_reference_images=0, max_reference_videos=0,
            max_reference_audios=0, supports_temporary_file_upload=True,
        ),
    },
}


def capabilities_for(
    model_type: str | VideoGenerationModelTypeEnum | None,
    api_protocol: str | ImageApiProtocol | None = None,
) -> VideoModelCapabilities:
    try:
        if api_protocol in PROTOCOL_CAPABILITIES:
            return PROTOCOL_CAPABILITIES[api_protocol][VideoGenerationModelTypeEnum(model_type)]
        return CAPABILITIES[VideoGenerationModelTypeEnum(model_type)]
    except (KeyError, TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=localized_message('该视频配置未选择受支持的视频模型类型')) from exc


_PLATFORM_CAPABILITIES = TypeAdapter(VideoModelCapabilities)


def platform_video_capabilities(raw: object) -> VideoModelCapabilities:
    """Read only the public video capability fields from the model catalog."""
    public = VideoGenerationCapabilitiesOut.model_validate(raw, strict=True)
    if (not 1 <= public.duration_min <= public.duration_max <= 3600
            or any(not public.duration_min <= item <= public.duration_max for item in public.duration_choices)
            or public.default_resolution not in public.resolutions or public.default_aspect_ratio not in public.aspect_ratios
            or public.default_output_format not in public.output_formats
            or not public.output_formats or not set(public.output_formats).issubset({"mp4", "mov"})
            or not public.generation_modes or not set(public.generation_modes).issubset(GENERATION_MODES)
            or any(not public.aspect_ratios_by_mode.get(mode)
                   or not set(public.aspect_ratios_by_mode[mode]).issubset(public.aspect_ratios)
                   for mode in public.generation_modes)
            or min(public.max_reference_images, public.max_reference_videos, public.max_reference_audios) < 0):
        raise ValueError("无效的平台视频能力")
    return _PLATFORM_CAPABILITIES.validate_python({**public.model_dump(), "api_protocol": ImageApiProtocol.novelvids})


class VideoLimits(BaseModel):
    resolutions: tuple[str, ...] = Field(min_length=1)
    aspect_ratios: tuple[str, ...] = Field(min_length=1)
    duration_min: int = Field(ge=1, le=30)
    max_prompt_length: int = Field(default=20000, gt=0)
    max_references: int = Field(default=50, gt=0)


def video_limits(config) -> VideoLimits | None:
    raw = (getattr(config, "processing_options", None) or {}).get("video_limits")
    if raw is None:
        return None
    try:
        limits = VideoLimits.model_validate(raw)
    except ValidationError:
        raise HTTPException(400, "视频规格配置无效") from None
    if "720p" not in limits.resolutions or "9:16" not in limits.aspect_ratios:
        raise HTTPException(400, "视频规格缺少默认尺寸")
    return limits


def capabilities_for_config(config) -> VideoModelCapabilities:
    if getattr(config, "scope", None) == "studio_platform" and config.api_protocol == "novelvids":
        raw = (getattr(config, "processing_options", None) or {}).get("video_capabilities")
        if raw is not None:
            try:
                return platform_video_capabilities(raw)
            except ValueError:
                raise HTTPException(400, "平台视频能力无效，请重新同步目录") from None
    caps = capabilities_for(config.video_model_type, config.api_protocol)
    if config.api_protocol in (ImageApiProtocol.video_tasks, ImageApiProtocol.guangying):
        if limits := video_limits(config):
            return replace(caps, resolutions=limits.resolutions, duration_min=limits.duration_min,
                           aspect_ratios=limits.aspect_ratios, aspect_ratios_by_mode={"reference": limits.aspect_ratios},
                           reference_audio_without_output_toggle=True)
    if getattr(config, 'scope', None) != 'studio_platform':
        return caps
    pricing = config.pricing or {}
    # Channels in the same model family may sell different resolution tiers.
    if pricing.get('type') == 'video' and pricing.get('prices'):
        tiers = tuple(pricing['prices'])
        default = next((tier for tier in tiers if tier.casefold() == caps.default_resolution.casefold()), tiers[0])
        return replace(caps, resolutions=tiers, default_resolution=default)
    return caps


def validate_protocol(model_type: str | VideoGenerationModelTypeEnum, protocol: str) -> None:
    if protocol == ImageApiProtocol.unified_video.value:
        raise HTTPException(400, localized_message("通用视频接口已停用，请使用火山方舟协议"))
    capabilities = capabilities_for(model_type, protocol)
    if protocol != capabilities.api_protocol.value:
        label = {
            ImageApiProtocol.volcengine_ark: "火山方舟",
            ImageApiProtocol.minimax: "MiniMax 官方",
            ImageApiProtocol.guangying: "光影",
            ImageApiProtocol.autodl: "AutoDL ComfyUI",
            ImageApiProtocol.dashscope: "阿里云百炼 DashScope",
        }.get(capabilities.api_protocol, capabilities.api_protocol.value)
        raise HTTPException(status_code=400, detail=localized_message('当前视频模型仅支持{p1}接口协议', p1=f'{label}'))


def protocol_options() -> dict[str, list[dict]]:
    labels = {
        ImageApiProtocol.video_tasks: "异步视频任务",
        ImageApiProtocol.guangying: "异步视频素材接口",
        ImageApiProtocol.novelvids: "猫影开放平台",
        ImageApiProtocol.volcengine_ark: "火山方舟",
        ImageApiProtocol.unified_video: "通用视频接口",
        ImageApiProtocol.minimax: "MiniMax 官方",
        ImageApiProtocol.autodl: "AutoDL ComfyUI",
        ImageApiProtocol.dashscope: "阿里云百炼 DashScope",
        ImageApiProtocol.imagineart: "ImagineArt",
    }
    return {
        model.value: [
            {"value": protocol.value, "label": labels[protocol], "resolutions": list(caps.resolutions)}
            for protocol, caps in [
                (default.api_protocol, default),
                *((protocol, models[model]) for protocol, models in PROTOCOL_CAPABILITIES.items() if model in models and protocol not in (default.api_protocol, ImageApiProtocol.unified_video)),
            ]
        ]
        for model, default in CAPABILITIES.items()
    }


def _canonical_value(value: object, supported: tuple[str, ...], fallback: str) -> str:
    normalized = str(value or fallback).strip().lower()
    return next((item for item in supported if item.lower() == normalized), str(value or fallback))


def validate_selection(
    model_type: str | VideoGenerationModelTypeEnum | VideoModelCapabilities,
    *,
    generation_mode: str,
    resolution: object,
    aspect_ratio: object,
    duration: object,
    output_format: object,
    generate_audio: object,
    return_last_frame: object = None,
    api_protocol: str | ImageApiProtocol | None = None,
) -> VideoGenerationSelection:
    capabilities = model_type if isinstance(model_type, VideoModelCapabilities) else capabilities_for(model_type, api_protocol)
    selected_resolution = _canonical_value(
        resolution,
        capabilities.resolutions,
        capabilities.default_resolution,
    )
    selected_ratio = str(aspect_ratio or capabilities.default_aspect_ratio)
    selected_format = _canonical_value(
        output_format,
        capabilities.output_formats,
        capabilities.default_output_format,
    )
    selected_audio = capabilities.default_generate_audio if generate_audio is None else bool(generate_audio)
    selected_return_last_frame = bool(return_last_frame) if return_last_frame is not None else False
    try:
        selected_duration = int(duration)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=localized_message('视频时长无效')) from exc

    if generation_mode not in capabilities.generation_modes:
        raise HTTPException(status_code=400, detail=localized_message('所选生成方式不受当前视频模型支持'))
    if selected_resolution not in capabilities.resolutions:
        raise HTTPException(status_code=400, detail=localized_message('所选分辨率不受当前视频模型支持'))
    mode_aspect_ratios = capabilities.aspect_ratios_by_mode.get(
        generation_mode,
        capabilities.aspect_ratios,
    )
    if selected_ratio not in mode_aspect_ratios:
        raise HTTPException(status_code=400, detail=localized_message('所选比例不受当前视频模型支持'))
    if selected_format not in capabilities.output_formats:
        raise HTTPException(status_code=400, detail=localized_message('所选视频格式不受当前视频模型支持'))
    if capabilities.duration_choices and selected_duration not in capabilities.duration_choices:
        choices = "、".join(map(str, capabilities.duration_choices))
        raise HTTPException(400, f"当前视频模型支持的时长为 {choices} 秒")
    if selected_duration != -1 and not capabilities.duration_min <= selected_duration <= capabilities.duration_max:
        raise HTTPException(
            status_code=400,
            detail=localized_message('当前视频模型仅支持 {p1}-{p3} 秒', p1=f'{capabilities.duration_min}', p3=f'{capabilities.duration_max}'),
        )
    if selected_duration == -1 and not capabilities.supports_auto_duration:
        raise HTTPException(status_code=400, detail=localized_message('当前视频模型不支持自动时长'))
    if selected_audio and not capabilities.supports_audio:
        raise HTTPException(status_code=400, detail=localized_message('当前视频模型不支持生成同步音频'))
    if selected_return_last_frame and not capabilities.supports_return_last_frame:
        raise HTTPException(status_code=400, detail=localized_message('当前视频模型不支持返回尾帧'))
    return VideoGenerationSelection(
        resolution=selected_resolution,
        aspect_ratio=selected_ratio,
        duration=selected_duration,
        output_format=selected_format,
        generate_audio=selected_audio,
        return_last_frame=selected_return_last_frame,
    )
