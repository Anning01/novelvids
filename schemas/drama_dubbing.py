from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator


DialogueEnhancementLevel = Literal["off", "low", "medium", "high"]
AudioOutputFormat = Literal["wav", "mp3", "ogg_opus"]
DubbingMode = Literal["auto", "custom_subtitle"]


class DubbingLanguageItem(BaseModel):
    code: str
    name: str
    native_name: str
    region: str
    popular: bool = False


class SeedAudioModelOption(BaseModel):
    id: int
    name: str
    model: str
    price_per_minute: float
    price_per_second: float
    discount: float = 1.0
    currency: str = "CNY"
    group_id: int | None = None
    group_key: str | None = None
    group_name: str | None = None
    group_description: str | None = None
    group_multiplier: float | None = None
    is_default: bool = False
    sort_order: int | None = None
    popularity_tag: str | None = None


class DubbingGlossaryEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: str = Field(..., min_length=1, max_length=50, description="源语言术语词或热词")
    target: str | None = Field(default=None, max_length=50, description="目标语言指定译法（留空作为识别热词）")

    @model_validator(mode="after")
    def _clean(self) -> "DubbingGlossaryEntry":
        self.source = self.source.strip()
        if not self.source:
            raise ValueError("术语源词不能为空")
        if self.target is not None:
            cleaned = self.target.strip()
            self.target = cleaned if cleaned else None
        return self


class DubbingCapabilitiesOut(BaseModel):
    available: bool
    models: list[SeedAudioModelOption] = Field(default_factory=list)
    languages: list[DubbingLanguageItem] = Field(default_factory=list)
    dialogue_enhancements: list[str] = Field(default_factory=lambda: ["off", "low", "medium", "high"])
    output_formats: list[str] = Field(default_factory=lambda: ["wav", "mp3", "ogg_opus"])
    sample_rates: list[int] = Field(default_factory=lambda: [16000, 24000, 32000, 44100, 48000])
    max_duration_seconds: int = 360
    min_duration_seconds: int = 4
    max_bytes: int = 200 * 1024 * 1024
    max_glossaries: int = 20
    extensions: list[str] = Field(default_factory=lambda: ["mp4", "mov"])


class DubbingSourceItemIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_media_ref: str | None = Field(default=None, max_length=500)
    source_filename: str | None = Field(default=None, max_length=255)
    chapter_id: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def _check_one_source(self) -> "DubbingSourceItemIn":
        if not self.source_media_ref and not self.chapter_id:
            raise ValueError("请提供待翻译的视频文件或选择已有剧集")
        return self


class DubbingBatchCreateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[DubbingSourceItemIn] = Field(..., min_length=1, max_length=120)
    target_languages: list[str] = Field(..., min_length=1, max_length=10)
    model_config_id: int | None = Field(default=None, ge=1)
    mode: DubbingMode = "auto"
    dialogue_enhancement: DialogueEnhancementLevel = "medium"
    output_format: AudioOutputFormat = "wav"
    sample_rate: Literal[8000, 16000, 24000, 32000, 44100, 48000] = 44100
    custom_subtitle_ref: str | None = Field(default=None, max_length=500)
    glossaries: list[DubbingGlossaryEntry] = Field(default_factory=list, max_length=20)
    include_subtitles: bool = True
    include_source_subtitles: bool = True

    @model_validator(mode="after")
    def _validate_dubbing_rules(self) -> "DubbingBatchCreateIn":
        if self.output_format == "ogg_opus" and self.sample_rate != 48000:
            self.sample_rate = 48000
        if self.mode == "custom_subtitle":
            if not self.custom_subtitle_ref:
                raise ValueError("按外部字幕配音模式必须上传 UTF-8 编码的 SRT 字幕文件")
            if len(self.items) > 1 or len(self.target_languages) > 1:
                raise ValueError("外部 SRT 字幕与单集时间轴及语种一一对应，请单集单语种提交")
            self.glossaries = []
        else:
            self.custom_subtitle_ref = None
        return self


class SubtitleUploadOut(BaseModel):
    subtitle_ref: str
    filename: str
    cue_count: int
    max_End_seconds: float = Field(alias="max_end_seconds", default=0.0)

    model_config = ConfigDict(populate_by_name=True)


class DubbingTaskOut(BaseModel):
    id: UUID
    status: int
    stage: str
    progress: int
    novel_id: int | None = None
    novel_name: str | None = None
    chapter_id: int | None = None
    episode_number: int | None = None
    episode_title: str | None = None
    source_filename: str
    source_url: str | None = None
    poster_url: str | None = None
    poster_thumbnail_url: str | None = None
    source_size_bytes: int
    source_duration_seconds: float
    source_width: int
    source_height: int
    target_language: str
    target_language_label: str
    mode: str
    dialogue_enhancement: str
    output_format: str
    sample_rate: int
    glossaries: list[dict] = Field(default_factory=list)
    result_video_url: str | None = None
    result_audio_url: str | None = None
    result_subtitle_url: str | None = None
    result_source_subtitle_url: str | None = None
    download_video_url: str | None = None
    download_audio_url: str | None = None
    download_subtitle_url: str | None = None
    download_source_subtitle_url: str | None = None
    model_config_id: int | None = None
    model_name: str | None = None
    estimated_cost: str
    actual_cost: str | None = None
    error_message: str | None = None
    created_at: datetime
    updated_at: datetime
    finished_at: datetime | None = None


class AudioEnhancementVoiceRefOut(BaseModel):
    tag: str
    nickname: str
    subjects: list[str] = Field(default_factory=list)


class AudioEnhancementVersionOut(BaseModel):
    video_id: int
    is_original: bool = False
    applied_to_scene: bool = False
    status: int = 3
    url: str | None = None
    poster_url: str | None = None
    prompt: str | None = None
    output_format: str | None = None
    actual_cost: float | None = None
    created_at: datetime | None = None


class AudioEnhancementActiveTaskOut(BaseModel):
    task_id: str
    stage: str = "enhancing"
    progress: int = 15
    error: str | None = None


class AudioEnhancementDraftOut(BaseModel):
    video_id: int
    root_source_video_id: int | None = None
    scene_id: int
    current_scene_video_id: int | None = None
    duration_seconds: float
    default_prompt: str
    source_prompt: str
    voice_references: list[AudioEnhancementVoiceRefOut] = Field(default_factory=list)
    models: list[SeedAudioModelOption] = Field(default_factory=list)
    versions: list[AudioEnhancementVersionOut] = Field(default_factory=list)
    active_task: AudioEnhancementActiveTaskOut | None = None


class VideoAudioEnhanceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model_config_id: int | None = Field(default=None, ge=1)
    prompt: str = Field(..., min_length=1, max_length=10000)
    output_format: AudioOutputFormat = "wav"
    sample_rate: Literal[8000, 16000, 24000, 32000, 44100, 48000] = 44100
    loudness_rate: int = Field(default=0, ge=-50, le=100)
    pitch_rate: int = Field(default=0, ge=-12, le=12)
