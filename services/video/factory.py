"""配置驱动的视频生成器注册工厂。"""

from __future__ import annotations

from utils.messages import localized_message

from collections.abc import Callable
from dataclasses import dataclass

from fastapi import HTTPException

from models.config import AiModelConfig
from services.video.autodl import AutoDLVideoGenerator
from services.video.base import BaseVideoGenerator
from services.video.capabilities import capabilities_for, capabilities_for_config
from services.video.guangying import GuangyingGenerator, VideoTasksGenerator
from services.video.minimax import MiniMaxH3Generator
from services.video.seedance import SeedanceGenerator
from services.video.unified import UnifiedVideoGenerator
from services.video.wan import Wan3Generator
from utils.enums import VideoGenerationModelTypeEnum, VideoModelTypeEnum
from utils.image_protocol import ImageApiProtocol


GeneratorBuilder = Callable[[AiModelConfig], BaseVideoGenerator]


@dataclass(frozen=True)
class VideoGeneratorAdapterSpec:
    builder: GeneratorBuilder
    record_model_type: VideoModelTypeEnum


class VideoGeneratorFactory:
    """由 video_model_type 选择供应商适配器，不依赖模型名称猜测。"""

    def __init__(
        self,
        registry: dict[VideoGenerationModelTypeEnum, VideoGeneratorAdapterSpec],
        protocol_registry: dict[ImageApiProtocol, GeneratorBuilder] | None = None,
    ):
        self._registry = dict(registry)
        self._protocol_registry = dict(protocol_registry or {})

    @property
    def registered_model_types(self) -> frozenset[VideoGenerationModelTypeEnum]:
        """返回已经可由 Factory 创建生成器的模型类型。"""
        return frozenset(self._registry)

    def validate_model_type(
        self,
        model_type: str | VideoGenerationModelTypeEnum | None,
    ) -> None:
        """确保后台可选模型已注册具体请求适配器。"""
        try:
            normalized = VideoGenerationModelTypeEnum(model_type)
            self._registry[normalized]
        except (KeyError, TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=localized_message('该视频模型尚未配置请求适配器')) from exc

    def create(self, config: AiModelConfig) -> BaseVideoGenerator:
        if config.api_protocol and config.api_protocol not in ImageApiProtocol:
            raise HTTPException(400, localized_message('该视频配置未选择受支持的视频模型类型'))
        if getattr(config, "scope", None) == "studio_platform":
            if config.api_protocol != ImageApiProtocol.novelvids:
                raise HTTPException(400, localized_message('平台视频能力无效，请重新同步目录'))
            capabilities_for_config(config)
            return UnifiedVideoGenerator(config)
        capabilities_for(config.video_model_type, config.api_protocol)
        self.validate_model_type(config.video_model_type)
        model_type = VideoGenerationModelTypeEnum(config.video_model_type)
        spec = self._registry[model_type]
        builder = self._protocol_registry.get(config.api_protocol, spec.builder)
        return builder(config)

    def record_model_type(
        self,
        model_type: str | VideoGenerationModelTypeEnum,
    ) -> VideoModelTypeEnum:
        self.validate_model_type(model_type)
        return self._registry[VideoGenerationModelTypeEnum(model_type)].record_model_type


video_generator_factory = VideoGeneratorFactory({
    VideoGenerationModelTypeEnum.seedance_2: VideoGeneratorAdapterSpec(
        SeedanceGenerator, VideoModelTypeEnum.seedance
    ),
    VideoGenerationModelTypeEnum.seedance_2_fast: VideoGeneratorAdapterSpec(
        SeedanceGenerator, VideoModelTypeEnum.seedance
    ),
    VideoGenerationModelTypeEnum.seedance_2_mini: VideoGeneratorAdapterSpec(
        SeedanceGenerator, VideoModelTypeEnum.seedance
    ),
    VideoGenerationModelTypeEnum.seedance_2_5: VideoGeneratorAdapterSpec(
        SeedanceGenerator, VideoModelTypeEnum.seedance
    ),
    VideoGenerationModelTypeEnum.seedance_2_5_flash: VideoGeneratorAdapterSpec(
        SeedanceGenerator, VideoModelTypeEnum.seedance
    ),
    VideoGenerationModelTypeEnum.minimax_h3: VideoGeneratorAdapterSpec(
        MiniMaxH3Generator, VideoModelTypeEnum.minimax
    ),
    VideoGenerationModelTypeEnum.minimax_h3_autodl: VideoGeneratorAdapterSpec(
        AutoDLVideoGenerator, VideoModelTypeEnum.minimax
    ),
    VideoGenerationModelTypeEnum.guangying_100: VideoGeneratorAdapterSpec(
        GuangyingGenerator, VideoModelTypeEnum.seedance
    ),
    VideoGenerationModelTypeEnum.wan_3: VideoGeneratorAdapterSpec(
        Wan3Generator, VideoModelTypeEnum.wan
    ),
    VideoGenerationModelTypeEnum.happywan: VideoGeneratorAdapterSpec(
        UnifiedVideoGenerator, VideoModelTypeEnum.wan
    ),
}, protocol_registry={
    ImageApiProtocol.video_tasks: VideoTasksGenerator,
    ImageApiProtocol.guangying: GuangyingGenerator,
    ImageApiProtocol.unified_video: UnifiedVideoGenerator,
    ImageApiProtocol.novelvids: UnifiedVideoGenerator,
})
