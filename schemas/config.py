from typing import Literal, Optional

from pydantic import BaseModel, Field, ConfigDict

from schemas._base import BaseResponse
from utils.enums import AiTaskTypeEnum, ImageModelTypeEnum, VideoGenerationModelTypeEnum
from utils.image_protocol import ImageApiProtocol


# --- 核心业务属性 ---

class AiModelConfigProperties(BaseModel):
    """AI 模型配置属性。"""

    task_type: Optional[int] = Field(None, description=AiTaskTypeEnum.__doc__)
    task_types: Optional[list[int]] = Field(None, description="模型支持的任务类型列表")
    name: Optional[str] = Field(None, description="配置名称", max_length=100)
    base_url: Optional[str] = Field(None, description="API 地址", max_length=500)
    api_key: Optional[str] = Field(None, description="API Key", max_length=500)
    model: Optional[str] = Field(None, description="模型名称", max_length=200)
    api_protocol: ImageApiProtocol = Field(
        ImageApiProtocol.openai_compatible,
        description="接口协议；视频任务支持模型对应协议或通用视频接口",
    )
    image_model_type: Optional[ImageModelTypeEnum] = Field(
        None,
        description="生图模型能力类型，支持 Seedream 5 与 GPT Image 系列",
    )
    video_model_type: Optional[VideoGenerationModelTypeEnum] = Field(
        None,
        description="视频生成模型能力类型，支持 Seedance、MiniMax H3 与 Wan 3",
    )
    is_active: Optional[bool] = Field(None, description="是否启用")
    is_default: Optional[bool] = Field(False, description="是否为当前任务类型的默认模型")
    local_enabled: Optional[bool] = Field(None, description="本地启用状态")
    group_id: Optional[int] = Field(None, description="所属分组 ID")
    group_key: Optional[str] = Field(None, max_length=64, description="所属分组标识")
    group_name: Optional[str] = Field(None, max_length=120, description="所属分组标题")
    group_multiplier: Optional[float] = Field(None, description="所属分组倍率")
    group_description: Optional[str] = Field(None, description="所属分组说明")
    sort_order: Optional[int] = Field(None, description="目录热度与推荐排序序号，越小越靠前")
    popularity_tag: Optional[str] = Field(None, max_length=32, description="热门度标签：hot / popular / recommended")
    concurrency: Optional[int] = Field(None, description="并发数", ge=1)
    supports_json_output: Optional[bool] = Field(
        False,
        description="是否支持 response_format=json_object",
    )
    supports_tool_calls: bool = Field(False, description="是否支持多轮工具调用")
    text_api: Literal["chat_completions", "responses"] = "chat_completions"
    supports_strict_output: bool = Field(False, description="是否支持 response_format=json_schema 且 strict=true")
    schema_in_prompt: bool = Field(
        False,
        description="是否把 JSON Schema 同时写进提示词；用于不实际执行 strict 的第三方网关",
    )
    max_context_characters: Optional[int] = Field(
        None,
        description="四层业务消息允许的最大总字符数",
        ge=1,
    )
    thinking: Optional[str] = Field(
        None,
        max_length=64, description="thinking：enabled/disabled 使用 type 对象，其他值原样发送为顶层字符串",
    )
    reasoning_effort: Optional[str] = Field(None, max_length=64, description='原样传给上游，不限制模型专属档位')
    max_tokens: Optional[int] = Field(
        None,
        description="单次 LLM 请求最大输出 token 数",
        ge=1,
    )
    pricing: Optional[dict] = Field(
        None,
        description="计费费用模块：文本={input_price_per_1m,cache_input_price_per_1m?,output_price_per_1m}，缓存价留空按普通输入计费，0为免费；discount为统一收费倍率；图片/视频={prices}",
    )
    platform_pricing: Optional[dict] = Field(None, description="平台同步模型的上游基准价格快照")
    local_pricing_override: Optional[bool] = Field(None, description="是否已在本地单独覆盖同步模型的费用配置")
    processing_options: Optional[dict] = Field(None, description="媒体处理能力与访问设置")
    scope: Optional[str] = Field(
        None,
        description="配置归属：official 官方配置 / team 团队自定义",
    )
    team_id: Optional[int] = Field(
        None,
        description="所属团队；官方配置为 null",
    )


# --- 输入 Schema ---

class AiModelConfigCreate(AiModelConfigProperties):
    """创建请求：必填字段。"""

    task_type: int = Field(..., description=AiTaskTypeEnum.__doc__)
    task_types: list[int] = Field(default_factory=list, description="模型支持的任务类型列表")
    name: str = Field(..., description="配置名称", max_length=100)
    base_url: str = Field(..., description="API 地址", max_length=500)
    api_key: str = Field(..., description="API Key", max_length=500)
    model: str = Field(..., description="模型名称", max_length=200)


class AiModelConfigUpdate(AiModelConfigCreate):
    """全量更新：同创建。"""
    pass


class AiModelConfigPatch(AiModelConfigProperties):
    """局部更新：全字段可选。"""
    pass


# --- 输出 Schema ---

class AiModelConfigOut(AiModelConfigProperties, BaseResponse):
    """配置输出。"""

    image_model_type: str | None = Field(None, max_length=40)
    video_model_type: str | None = Field(None, max_length=40)

    model_config = ConfigDict(from_attributes=True)

    id: int = Field(..., description="配置ID")
    task_type: int = Field(..., description=AiTaskTypeEnum.__doc__)
    task_types: list[int] = Field(default_factory=list, description="模型支持的任务类型列表")
    name: str = Field(..., description="配置名称")
    is_active: bool = Field(..., description="是否启用")
    concurrency: int = Field(..., description="并发数")
    supports_json_output: bool = Field(False, description="是否支持结构化 JSON 输出")
    schema_in_prompt: bool = Field(
        False,
        description="是否把 JSON Schema 同时写进提示词",
    )
    max_context_characters: Optional[int] = Field(
        None,
        description="四层业务消息允许的最大总字符数",
        ge=1,
    )
    api_protocol: str = Field(
        ImageApiProtocol.openai_compatible,
        description="模型接口协议",
    )


class ImageGenerationCapabilitiesOut(BaseModel):
    clarities: list[str]
    aspect_ratios: list[str]
    output_formats: list[str]
    generation_counts: list[int]
    default_clarity: str
    default_aspect_ratio: str
    default_output_format: str
    default_generation_count: int
    frame_counts: list[int] = Field(default_factory=list)
    default_frame_count: int = 9
    frame_duration_ms_min: int = 20
    frame_duration_ms_max: int = 655350
    frame_duration_ms_step: int = 10
    default_frame_duration_ms: int = 200
    sizes: dict[str, list[str]] = Field(default_factory=dict)
    clarities_by_format: dict[str, list[str]] = Field(default_factory=dict)
    max_reference_images: Optional[int] = Field(10, description="最多参考图片数量，null 表示不限制")
    reference_image_max_size_mb: Optional[int] = Field(30, description="单张参考图片大小上限（MB），null 表示不限制")


class ImageGenerationModelOut(BaseModel):
    config_id: int
    name: str
    model: str
    model_type: str
    concurrency: int
    pricing: Optional[dict] = None
    group_id: Optional[int] = None
    group_key: Optional[str] = None
    group_name: Optional[str] = None
    group_multiplier: Optional[float] = None
    group_description: Optional[str] = None
    is_default: bool = False
    capabilities: ImageGenerationCapabilitiesOut


class VideoGenerationCapabilitiesOut(BaseModel):
    resolutions: list[str] = Field(..., description="支持的视频分辨率")
    aspect_ratios: list[str] = Field(..., description="支持的视频宽高比")
    aspect_ratios_by_mode: dict[str, list[str]] = Field(..., description="不同生成方式支持的视频宽高比")
    output_formats: list[str] = Field(..., description="支持的视频输出格式")
    generation_modes: list[str] = Field(..., description="支持的视频生成方式")
    duration_min: int = Field(..., description="最短生成时长（秒）")
    duration_choices: list[int] = Field(default_factory=list, description="可选的离散时长，空列表表示连续范围")
    duration_max: int = Field(..., description="最长生成时长（秒）")
    duration_max_by_resolution: dict[str, int] = Field(default_factory=dict, description="按分辨率区分的最长生成时长（秒）")
    supports_auto_duration: bool = Field(..., description="是否支持自动时长 -1")
    supports_audio: bool = Field(..., description="是否支持生成同步音频")
    max_reference_images: Optional[int] = Field(..., description="最多参考图片数量，null 表示不限制")
    max_reference_videos: Optional[int] = Field(..., description="最多参考视频数量，null 表示不限制")
    reference_audio_without_output_toggle: bool = False
    max_reference_audios: Optional[int] = Field(..., description="最多参考音频数量，null 表示不限制")
    max_total_references: Optional[int] = Field(None, description="多模态参考素材合计数量上限，null 表示不限制")
    reference_video_duration_max: Optional[int] = Field(..., description="单个参考视频最长时长（秒），null 表示不限制")
    reference_video_total_duration_max: Optional[int] = Field(..., description="参考视频总时长上限（秒），null 表示不限制")
    reference_audio_duration_max: Optional[int] = Field(..., description="单个参考音频最长时长（秒），null 表示不限制")
    reference_audio_total_duration_max: Optional[int] = Field(..., description="参考音频总时长上限（秒），null 表示不限制")
    reference_audio_duration_min: int = Field(..., description="单个参考音频最短时长（秒）")
    max_request_size_mb: Optional[int] = Field(None, description="供应商请求体大小上限（MB）")
    system_audio_asset_scheme: Optional[str] = Field(..., description="系统音色资产引用协议")
    supports_audio_data_uri: bool = Field(..., description="是否支持音频 Base64 Data URI")
    supports_temporary_file_upload: bool = Field(..., description="是否支持临时文件上传")
    input_output_video_duration_max: Optional[int] = Field(None, description="输入与输出视频合计时长上限")
    reference_video_side_min: Optional[int] = Field(None, description="参考视频单边最小像素")
    reference_video_side_max: Optional[int] = Field(None, description="参考视频单边最大像素")
    supports_return_last_frame: bool = Field(..., description="是否支持返回生成视频尾帧")
    reference_image_formats: list[str] = Field(..., description="参考图片格式")
    reference_video_formats: list[str] = Field(..., description="参考视频容器格式")
    reference_video_codecs: list[str] = Field(..., description="参考视频编码")
    reference_video_audio_codecs: list[str] = Field(..., description="参考视频音轨编码")
    reference_video_resolutions: list[str] = Field(..., description="参考视频分辨率档位")
    reference_image_max_size_mb: Optional[int] = Field(30, description="单张参考图片大小上限（MB），null 表示不限制")
    reference_video_max_size_mb: Optional[int] = Field(200, description="单个参考视频大小上限（MB），null 表示不限制")
    reference_audio_max_size_mb: Optional[int] = Field(15, description="单个参考音频大小上限（MB），null 表示不限制")
    reference_media_duration_min: int = Field(..., description="参考音视频最短时长")
    reference_media_ratio_min: float = Field(..., description="参考媒体最小宽高比")
    reference_media_ratio_max: float = Field(..., description="参考媒体最大宽高比")
    reference_media_side_min: int = Field(..., description="参考媒体最短边长")
    reference_media_side_max: int = Field(..., description="参考媒体最长边长")
    reference_video_pixels_min: int = Field(..., description="参考视频最小像素数")
    reference_video_pixels_max: int = Field(..., description="参考视频最大像素数")
    reference_video_fps_min: float = Field(..., description="参考视频最低帧率")
    reference_video_fps_max: float = Field(..., description="参考视频最高帧率")
    default_resolution: str = Field(..., description="默认视频分辨率")
    default_aspect_ratio: str = Field(..., description="默认视频宽高比")
    default_output_format: str = Field(..., description="默认视频格式")
    default_generate_audio: bool = Field(..., description="默认是否生成同步音频")


class VideoGenerationModelOut(BaseModel):
    config_id: int = Field(..., description="模型配置ID")
    name: str = Field(..., description="配置名称")
    model: str = Field(..., description="供应商模型ID")
    model_type: str = Field(..., description="视频生成模型类型")
    concurrency: int = Field(..., description="并发数")
    pricing: Optional[dict] = None
    group_id: Optional[int] = None
    group_key: Optional[str] = None
    group_name: Optional[str] = None
    group_multiplier: Optional[float] = None
    group_description: Optional[str] = None
    is_default: bool = False
    optimizer_skill: Optional[str] = Field(None, description="已匹配的模型专项提示词优化技能标识")
    capabilities: VideoGenerationCapabilitiesOut = Field(..., description="视频生成参数能力")


class LocaleOut(BaseModel):
    locale: Literal["zh", "en"]


class GeneralConfigUpdate(BaseModel):
    """应用级通用配置更新请求。"""

    prompt_language: Literal["zh", "en"] = Field(
        ...,
        description="全站界面与后续生成任务的语言；不翻译已有内容",
    )


class GeneralConfigOut(GeneralConfigUpdate, BaseResponse):
    """应用级通用配置输出。"""

    model_config = ConfigDict(from_attributes=True)

    id: int = Field(..., description="配置ID")


class ModelConfigSourceOut(BaseModel):
    """团队模型配置来源模式。"""

    source: str = Field(..., description="official 官方配置 / custom 团队自定义")


class ModelConfigSourceUpdate(BaseModel):
    """切换团队模型配置来源。"""

    source: Literal["official", "custom"] = Field(..., description="配置来源模式")
