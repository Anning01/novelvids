from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field


ErasureKind = Literal["remove_watermark", "remove_subtitles"]
ErasureMode = Literal["auto", "regions"]
ErasureRegionUnit = Literal["ratio", "px"]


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


class ErasureUploadOut(BaseModel):
    source_media_ref: str
    source_url: str
    source_filename: str
    size_bytes: int
    duration_seconds: float
    width: int
    height: int
    poster_url: Optional[str] = None
    poster_thumbnail_url: Optional[str] = None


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


class ErasureModelOptionOut(BaseModel):
    id: int
    name: str
    model: str
    api_protocol: str
    price_per_second: float
    discount: float
    discount_description: Optional[str] = None
    concurrency: int
    group_id: Optional[int] = None
    group_key: Optional[str] = None
    group_name: Optional[str] = None
    group_multiplier: Optional[float] = None
    group_description: Optional[str] = None
    is_default: bool = False


class ErasureCapabilitiesOut(BaseModel):
    kind: ErasureKind
    extensions: list[str]
    max_bytes: int
    max_width: int
    max_height: int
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
    error_message: Optional[str] = None
    created_at: datetime
    updated_at: datetime
    finished_at: Optional[datetime] = None


class ErasureHistoryStageIn(BaseModel):
    chapter_id: int = Field(..., ge=1)
