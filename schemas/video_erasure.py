from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field


ErasureKind = Literal["remove_watermark", "remove_subtitles", "enhance_video", "enhance_audio"]
ErasureMode = Literal["auto", "regions"]
ErasureRegionUnit = Literal["ratio", "px"]
VideoEnhanceResolution = Literal["720p", "1080p", "2k", "4k"]
AudioEnhanceFormat = Literal["wav", "mp3", "ogg_opus"]
AudioEnhanceSampleRate = Literal[16000, 24000, 32000, 44100, 48000]


class ErasureRegionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    unit: ErasureRegionUnit = "ratio"
    x: float
    y: float
    width: float
    height: float
    start_ms: Optional[int] = Field(None, ge=0)
    end_ms: Optional[int] = Field(None, gt=0)


class ErasureParamsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: ErasureMode = "auto"
    regions: Optional[list[ErasureRegionIn]] = None
    force_regions: Optional[list[ErasureRegionIn]] = None
    protect_regions: Optional[list[ErasureRegionIn]] = None
    # 视频画质增强参数
    resolution: Optional[VideoEnhanceResolution] = None
    source_fps: Optional[float] = Field(None, gt=0, le=240)
    # 音频质感增强参数
    prompt: Optional[str] = Field(None, max_length=10000)
    output_format: Optional[AudioEnhanceFormat] = None
    sample_rate: Optional[AudioEnhanceSampleRate] = None
    loudness_rate: Optional[int] = Field(None, ge=-50, le=100)
    pitch_rate: Optional[int] = Field(None, ge=-12, le=12)
    intent_preset: Optional[Literal["auto_foley", "clean_dialogue", "cinematic_bgm", "action_impact"]] = None
    initial_wish: Optional[str] = Field(None, max_length=2000)
    chapter_id: Optional[int] = Field(None, ge=1)
    agent_model_config_id: Optional[int] = Field(None, ge=1)
    # 多版本溯源
    parent_task_id: Optional[str] = Field(None, max_length=64)


class ErasureUploadOut(BaseModel):
    source_media_ref: str
    source_url: str
    source_filename: str
    size_bytes: int
    duration_seconds: float
    width: int
    height: int
    fps: float = 30.0
    poster_url: Optional[str] = None
    poster_thumbnail_url: Optional[str] = None
    default_audio_prompt: Optional[str] = None
    chapter_id: Optional[int] = None


class ErasureTaskCreateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: ErasureKind
    model_config_id: Optional[int] = Field(None, ge=1)
    source_media_ref: str = Field(..., min_length=1, max_length=500)
    source_filename: str = Field(..., min_length=1, max_length=255)
    size_bytes: int = Field(..., gt=0)
    duration_seconds: float = Field(..., gt=0)
    width: int = Field(..., gt=0)
    height: int = Field(..., gt=0)
    params: Optional[ErasureParamsIn] = None
    start_immediately: bool = True


class ErasurePriceTierOut(BaseModel):
    short_side_max: int
    fps_max: float
    price_per_minute: float


class ErasureModelOptionOut(BaseModel):
    id: int
    name: str
    model: str
    api_protocol: str
    price_per_second: float
    price_per_minute: Optional[float] = None
    billing_unit: Literal["second", "minute"] = "second"
    discount: float
    discount_description: Optional[str] = None
    concurrency: int
    group_id: Optional[int] = None
    group_key: Optional[str] = None
    group_name: Optional[str] = None
    group_multiplier: Optional[float] = None
    group_description: Optional[str] = None
    is_default: bool = False
    sort_order: Optional[int] = None
    popularity_tag: Optional[str] = None
    output_resolutions: Optional[list[str]] = None
    input_short_side_min: Optional[int] = None
    input_short_side_max: Optional[int] = None
    input_long_side_max: Optional[int] = None
    input_fps_min: Optional[float] = None
    input_fps_max: Optional[float] = None
    max_duration_seconds: Optional[float] = None
    price_tiers: Optional[list[ErasurePriceTierOut]] = None


class ErasureCapabilitiesOut(BaseModel):
    kind: ErasureKind
    extensions: list[str]
    max_bytes: int
    max_width: int
    max_height: int
    min_duration_seconds: Optional[float] = None
    max_duration_seconds: Optional[float] = None
    min_pixels: Optional[int] = None
    max_pixels: Optional[int] = None
    default_prompt: Optional[str] = None
    output_formats: Optional[list[str]] = None
    sample_rates: Optional[list[int]] = None
    models: list[ErasureModelOptionOut]


class ErasureTaskOut(BaseModel):
    id: str
    kind: ErasureKind
    status: int
    stage: str
    progress: int
    source_filename: str
    source_media_ref: str
    source_url: Optional[str] = None
    source_size_bytes: int
    source_duration_seconds: float
    source_width: int
    source_height: int
    result_media_ref: Optional[str] = None
    result_url: Optional[str] = None
    result_size_bytes: Optional[int] = None
    result_width: Optional[int] = None
    result_height: Optional[int] = None
    result_duration_seconds: Optional[float] = None
    poster_url: Optional[str] = None
    poster_thumbnail_url: Optional[str] = None
    source_poster_url: Optional[str] = None
    source_poster_thumbnail_url: Optional[str] = None
    model_config_id: Optional[int] = None
    model_name: Optional[str] = None
    estimated_cost: float
    actual_cost: Optional[float] = None
    price_per_second: Optional[float] = None
    discount: Optional[float] = None
    params: Optional[dict] = None
    root_task_id: Optional[str] = None
    parent_task_id: Optional[str] = None
    version_number: Optional[int] = None
    error_message: Optional[str] = None
    created_at: datetime
    updated_at: datetime
    finished_at: Optional[datetime] = None


class ErasureHistoryStageIn(BaseModel):
    chapter_id: int = Field(..., ge=1)


AudioPromptPreset = Literal["auto_foley", "clean_dialogue", "cinematic_bgm", "action_impact"]


class AudioPromptOptimizeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_media_ref: Optional[str] = Field(None, max_length=500)
    chapter_id: Optional[int] = Field(None, ge=1)
    duration_seconds: Optional[float] = Field(None, gt=0, le=360.0)
    user_prompt: Optional[str] = Field(None, max_length=10000)
    intent_preset: AudioPromptPreset = "auto_foley"
    output_format: Optional[Literal["wav", "mp3", "ogg_opus"]] = None
    sample_rate: Optional[int] = Field(None, ge=8000, le=96000)


class AudioDraftPatchIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    prompt: Optional[str] = Field(None, max_length=10000)
    output_format: Optional[AudioEnhanceFormat] = None
    sample_rate: Optional[AudioEnhanceSampleRate] = None
    intent_preset: Optional[AudioPromptPreset] = None
    model_config_id: Optional[int] = Field(None, ge=1)
    agent_model_config_id: Optional[int] = Field(None, ge=1)


class AudioTaskStartIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    prompt: Optional[str] = Field(None, max_length=10000)
    output_format: Optional[AudioEnhanceFormat] = None
    sample_rate: Optional[AudioEnhanceSampleRate] = None
    model_config_id: Optional[int] = Field(None, ge=1)


class AudioAgentTurnIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: Optional[str] = Field(None, max_length=4000)
    current_prompt: Optional[str] = Field(None, max_length=10000)
    model_config_id: Optional[int] = Field(None, ge=1)
    intent_preset: Optional[AudioPromptPreset] = None
    auto_initial: bool = False
