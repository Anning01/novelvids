"""Structured production inputs; natural-language layout belongs to skills."""

from math import isclose
from typing import Literal
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator
from pydantic.json_schema import SkipJsonSchema
from schemas.scene import BlockingMap, SceneLayout, SoraScenePromptConfig, ScenePromptSegment as BaseScenePromptSegment
from schemas.video import VideoGenerationOptions
from schemas.video_export import ExportEnhanceIn


class CompletePrompt(BaseModel):
    prompt: str = Field(min_length=1, max_length=100_000)


class SkillShot(SoraScenePromptConfig):
    prompt: str = Field(
        min_length=1, max_length=100_000, description="独立完整、实际发送的视频提示词"
    )


class SkillStoryboard(BaseModel):
    shots: list[SkillShot] = Field(min_length=1, max_length=200)


class StructuredSkillShot(SoraScenePromptConfig):
    prompt: None = None
    reference_only_types: list[Literal["人物", "场景", "物品"]] = Field(
        default_factory=lambda: ["人物", "场景", "物品"],
        max_length=3,
        description="参考图通过名称引用，不把生图版式写进视频内容",
    )


class StructuredSkillStoryboard(BaseModel):
    shots: list[StructuredSkillShot] = Field(min_length=1, max_length=200)


class StoryboardProductionOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")
    skill_id: int | None = None
    shot_duration_max: int | None = Field(None, ge=1, le=45)
    video_model_config_id: int | None = Field(None, gt=0)
    generate_blocking_maps: bool | None = None
    sheet_model_config_id: int | None = Field(None, gt=0)


class RequestedVideoOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")
    generation_mode: Literal["reference", "keyframes"] | None = None
    resolution: str | None = Field(None, max_length=32)
    aspect_ratio: str | None = Field(None, max_length=16)
    duration: int | None = Field(None, ge=1, le=60)
    output_format: str | None = Field(None, max_length=16)
    generate_audio: bool | None = None
    return_last_frame: bool | None = None


class ProductionIntent(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation: Literal["story", "assets", "image", "storyboard", "remake", "video", "compose", "prepare_export", "enhance_export"]
    target_id: int = Field(gt=0)
    media_model_config_id: int | None = Field(None, gt=0)
    request_id: UUID
    variant_id: int | None = Field(None, gt=0)
    video_options: VideoGenerationOptions | None = None
    storyboard_options: StoryboardProductionOptions | None = None
    replace_existing: bool = False
    enhancement: ExportEnhanceIn | None = None

    @model_validator(mode="after")
    def validate_options(self):
        if self.variant_id is not None and self.operation != "image":
            raise ValueError("variant_id requires image")
        if self.video_options is not None and self.operation != "video":
            raise ValueError("video_options requires video")
        if self.storyboard_options is not None and self.operation != "storyboard":
            raise ValueError("storyboard_options requires storyboard")
        if self.replace_existing and self.operation != "storyboard":
            raise ValueError("replace_existing requires storyboard")
        if self.enhancement is not None and self.operation != 'enhance_export':
            raise ValueError('enhancement requires enhance_export')
        return self


class RemakeAsset(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=255)
    description: str = Field(
        min_length=1,
        max_length=100_000,
        description="独立生图参考图设定正文（角色、场景、道具彻底正交拆离：角色必须空手自然站立、不含任何手持道具或武器；道具只写单体静物、不含人物/手部/握持动作/火光烟雾；场景只写无人无道具的空环境）",
    )
    visual_fields: dict[str, str] = Field(description="按 asset_contract 标准维度填写的纯静态视觉设定字段；严禁包含持握方式、剧情动作、瞬时特效或他类资产")
    label: Literal["人物", "动物", "群像"] = "人物"


class RemakeAssets(BaseModel):
    characters: list[RemakeAsset] = Field(
        max_length=100,
        description="角色/动物/群像独立设定（双手空手自然站立；全片单一套服装只填纯角色名、严禁用 # 附加剧情身份或化身，仅多套不同换装时第 1 套填纯角色名、第 2 套起按 角色名#服装形态名 拆分；所有手持武器、工具等独立道具必须拆入 objects）",
    )
    scenes: list[RemakeAsset] = Field(
        max_length=100,
        description="无人、无动物、无独立道具的空场景底图设定（严禁包含角色站位构图、打斗动作或爆炸烟雾）",
    )
    objects: list[RemakeAsset] = Field(
        max_length=100,
        description="白底静置独立道具单体设定（只写器物自身外形、尺寸、材质、配色与结构；严禁包含人物、手部、握持/使用动作、击发火光硝烟或场景）",
    )


class CastAppearance(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    start_seconds: float = Field(ge=0)
    end_seconds: float = Field(gt=0)

    @model_validator(mode="after")
    def positive_span(self):
        if self.end_seconds <= self.start_seconds:
            raise ValueError("A cast appearance must have positive duration")
        return self


class TimedCharacter(RemakeAsset):
    appearances: list[CastAppearance] = Field(min_length=1, description="Disjoint source-time ranges where this character appears or speaks")


class RemakeCastAssets(RemakeAssets):
    characters: list[TimedCharacter] = Field(
        max_length=100,
        description="角色/动物/群像独立设定（双手空手自然站立；全片单一套服装只填纯角色名、严禁用 # 附加剧情身份或化身，仅多套不同换装时第 1 套填纯角色名、第 2 套起按 角色名#服装形态名 拆分；所有手持武器、工具等独立道具必须拆入 objects）",
    )


class TimedVisualAsset(RemakeAsset):
    appearances: list[CastAppearance] = Field(min_length=1, description="Disjoint source-time ranges where this setting or prop is visible")


class RemakeTimedAssets(RemakeCastAssets):
    scenes: list[TimedVisualAsset] = Field(
        max_length=100,
        description="无人、无动物、无独立道具的空场景底图设定（严禁包含角色站位构图、打斗动作或爆炸烟雾）",
    )
    objects: list[TimedVisualAsset] = Field(
        max_length=100,
        description="白底静置独立道具单体设定（只写器物自身外形、尺寸、材质、配色与结构；严禁包含人物、手部、握持/使用动作、击发火光硝烟或场景）",
    )

    @field_validator("characters", "scenes", "objects", mode="before")
    @classmethod
    def unpack_named_fields(cls, value, info):
        from schemas.remake_asset_format import unpack_asset_rows
        item_type = TimedCharacter if info.field_name == "characters" else TimedVisualAsset
        return unpack_asset_rows(value, item_type.model_fields)


def remake_asset_schema(params):
    if params.get("remake_asset_appearances"):
        return RemakeTimedAssets
    if params.get("remake_cast_appearances"):
        return RemakeCastAssets
    return RemakeAssets


class RemakeReference(BaseModel):
    model_config = ConfigDict(extra="forbid")
    asset_id: str = Field(min_length=1, max_length=100)
    asset_name: str = Field(min_length=1, max_length=255)
    asset_type: Literal["character", "scene", "object"]


REMAKE_TIMELINE_ROUNDING_SECONDS = .005


class RemakeLayout(SceneLayout):
    # In the model-facing schema the direction is stated once, on the shot.
    orientation: SkipJsonSchema[str] = ""


class RemakeBlockingMap(BlockingMap):
    layout: RemakeLayout | None = None

    @model_validator(mode="before")
    @classmethod
    def inherit_shot_orientation(cls, value):
        if isinstance(value, dict) and isinstance(layout := value.get("layout"), dict):
            return {**value, "layout": {**layout, "orientation": value.get("orientation")}}
        return value


class ScenePromptSegment(BaseScenePromptSegment):
    """一次生成请求内的小镜头；编号和起止时间由渲染器产生。"""

    def reject_model_owned_numbering_and_shorthand(self):
        # Remake stores the source model's wording verbatim.
        return self


class RemakeShot(StructuredSkillShot):
    segments: list[ScenePromptSegment] = Field(default_factory=list,
        description=SoraScenePromptConfig.model_fields["segments"].description)
    blocking_map: RemakeBlockingMap | None = None
    model_config = ConfigDict(extra="forbid")
    asset_refs: list[RemakeReference] = Field(max_length=30)
    confidence: float | None = Field(None, ge=0, le=1)

    @field_validator("duration")
    @classmethod
    def validate_duration(cls, value):
        from math import isfinite
        seconds = float(value.strip().lower().removesuffix("s"))
        if not isfinite(seconds) or seconds <= 0:
            raise ValueError("duration must be a positive number")
        return f"{seconds:g}s"

    @model_validator(mode="after")
    def validate_segment_duration(self):
        return self

    @field_validator("blocking_map", mode="wrap")
    @classmethod
    def keep_drawable_map(cls, value, handler):
        try:
            return handler(value)
        except ValidationError:
            return None


class RequestedProduction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation: Literal["story", "assets", "image", "storyboard", "remake", "video", "compose", "prepare_export", "enhance_export"]
    target_id: int = Field(gt=0)
    source_quote: str = Field(min_length=1, max_length=8000)
    variant_id: int | None = Field(None, gt=0)
    media_model_config_id: int | None = Field(None, gt=0)
    replace_existing: bool = False
    storyboard_options: StoryboardProductionOptions | None = None
    video_options: RequestedVideoOptions | None = None


class ProductionAuthorization(BaseModel):
    intents: list[RequestedProduction] = Field(default_factory=list, max_length=100)
