"""SSH 媒体处理的文件清单；不携带模型或存储凭据。"""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from schemas.shot_duration import MAX_SHOT_DURATION_SECONDS


class MediaWorkerRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["create", "prepare", "split", "split_timeline", "build_sheets", "process", "cleanup"]
    job_id: UUID
    extension: Literal[".mp4", ".mov"] = ".mp4"
    natural_cuts: Literal[True] | None = None
    shot_limit: int | None = Field(None, ge=1, le=MAX_SHOT_DURATION_SECONDS)
    max_bytes: int = Field(default=35_000_000, gt=1024 * 1024, le=500 * 1024 * 1024)


class PreparedMedia(BaseModel):
    model_config = ConfigDict(extra="forbid")
    filename: str = Field(pattern=r"^model\.(mp4|mov)$")
    size_bytes: int = Field(gt=0)


class MediaScene(BaseModel):
    model_config = ConfigDict(extra="forbid")
    filename: str = Field(pattern=r"^scene-[0-9]{3,}\.mp4$")
    duration_seconds: float = Field(gt=0, allow_inf_nan=False)


class MediaScenes(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scenes: Annotated[list[MediaScene], Field(min_length=1)]


class MediaSheetItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    filename: str = Field(pattern=r"^shot-[0-9]{3,}\.jpg$")
    tail_filename: str = Field(pattern=r"^tail-[0-9]{3,}\.jpg$")
    duration_seconds: float = Field(gt=0, allow_inf_nan=False)


class MediaSheets(BaseModel):
    model_config = ConfigDict(extra="forbid")
    overview_files: Annotated[list[Annotated[str, Field(pattern=r"^overview-[0-9]{2,}\.jpg$")]], Field(min_length=1)]
    shots: Annotated[list[MediaSheetItem], Field(min_length=1)]
