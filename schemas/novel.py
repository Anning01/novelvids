from pydantic import BaseModel, Field, ConfigDict, model_validator
from typing import Literal, Optional
from schemas._base import BaseResponse
from schemas.scene import MAX_SHOT_DURATION_SECONDS
from services.cover_derivatives import cover_derivative_reference
from services.oss import normalize_media_url, resolve_media_url
from schemas.video_defaults import ProjectVideoDefaults, VideoDefaults
from prompts.project_settings import audiovisual_guidance


def _cover_urls(cover: str | None) -> tuple[str | None, str | None, str | None]:
    stored = normalize_media_url(cover)
    return (
        resolve_media_url(stored),
        resolve_media_url(cover_derivative_reference(stored, "thumbnail")),
        resolve_media_url(cover_derivative_reference(stored, "preview")),
    )


# --- 核心业务属性 (Internal Mixins) ---

class NovelProperties(BaseModel):
    """
    最基础的属性集合，不含大字段。
    用于列表(List)、关联查询(Relation)等轻量场景。
    """
    name: Optional[str] = Field(None, description="小说名称", max_length=255)
    author: Optional[str] = Field(None, description="作者", max_length=255)
    description: Optional[str] = Field(None, description="描述")
    cover: Optional[str] = Field(None, description="封面图URL")
    audiovisual_guidance: str | None = Field(None, max_length=4000)
    storyboard_enabled: bool = False
    shot_duration_max: int = Field(15, ge=1, le=MAX_SHOT_DURATION_SECONDS)
    total_chapters: Optional[int] = Field(None, description="总章节数")
    video_generation_defaults: ProjectVideoDefaults | None = None
    video_model_config_id: Optional[int] = Field(
        None,
        description="分镜页面默认视频模型配置 ID",
        ge=1,
    )
    narrator_audio_reference_id: Optional[int] = Field(
        None,
        description="旁白模式使用的参考音频 ID",
        ge=1,
    )
    aspect_ratio: Optional[str] = Field(None, description="项目默认画面比例", max_length=16)
    resolution: Optional[str] = Field(None, description="项目默认视频清晰度", max_length=32)
    custom_style_prompt: Optional[str] = Field(
        None,
        description="自定义视觉风格 Prompt",
        max_length=2000,
    )
    style_key: Optional[str] = Field(
        None,
        description="视觉风格 key",
        max_length=64,
    )

class NovelFullProperties(NovelProperties):
    """
    完整的业务属性，包含 content 等大字段。
    用于创建、更新、详情。
    """
    content: Optional[str] = Field(None, description="正文内容")
    tags: Optional[list[str]] = Field(None, description="项目标签", max_length=30)
    story_outline: Optional[str] = Field(None, description="故事大纲")
    project_type: Optional[str] = Field(
        None,
        description="项目设定类型",
        max_length=120,
    )
    project_setting: Optional[str] = Field(None, description="项目设定说明")
    storyboard_strategy: Optional[str] = Field(
        None,
        description="分镜策略名称",
        max_length=120,
    )
    storyboard_setting: Optional[str] = Field(None, description="分镜策略说明")


# --- 输入 Schema (In-bound) ---

class NovelCreate(NovelFullProperties):
    """创建请求：name 必填"""
    name: str = Field(..., description="小说名称", max_length=255)
    workflow_kind: Literal["script"] = Field(
        "script",
        description="通用项目创建入口只创建剧本工作流；重制项目使用专用接口",
    )
    video_generation_defaults: VideoDefaults | None = None
    source_kind: Literal["novel", "screenplay"] = Field("novel", description="导入内容类型")
    # OSS 直传后由服务端经内网读取并解析正文，避免书稿正文经浏览器中转。
    # 提供 source_key 时无需再传 content（服务端解析后覆盖）。
    source_key: Optional[str] = Field(None, description="OSS 对象 key", max_length=500)
    source_filename: Optional[str] = Field(None, description="源文件名", max_length=255)


class NovelUpdate(NovelCreate):
    """全量更新：逻辑同创建"""
    pass


class NovelPatch(NovelFullProperties):
    """局部更新：全字段可选"""
    video_generation_defaults: VideoDefaults | None = None
    pass


# --- 输出 Schema (Out-bound) ---

class NovelMetaOut(NovelProperties, BaseResponse):
    """轻量元信息：不含书稿正文，供剧本/分镜页面入口使用。"""

    active_cover_task_id: str | None = None

    model_config = ConfigDict(from_attributes=True)

    id: int
    workflow_kind: Literal["script", "remake"] = Field(..., description="项目工作流类型")
    tags: Optional[list[str]] = Field(None, description="项目标签")
    story_outline: Optional[str] = Field(None, description="故事大纲")
    project_type: Optional[str] = Field(None, description="项目设定类型", max_length=120)
    project_setting: Optional[str] = Field(None, description="项目设定说明")
    style_key: Optional[str] = Field(None, description="视觉风格 key", max_length=64)
    storyboard_strategy: Optional[str] = Field(None, description="分镜策略 key", max_length=120)
    storyboard_setting: Optional[str] = Field(None, description="分镜策略说明")
    episodes_managed: bool = False
    content_length: int = Field(0, description="书稿正文字符数（校验拆分质量用）")
    cover_thumbnail: Optional[str] = Field(None, description="项目列表封面缩略图")
    cover_preview: Optional[str] = Field(None, description="项目详情封面预览图")

    @model_validator(mode="after")
    def _resolve_media(self):
        self.audiovisual_guidance = audiovisual_guidance(self.audiovisual_guidance)
        self.cover, self.cover_thumbnail, self.cover_preview = _cover_urls(self.cover)
        return self


class NovelBriefOut(NovelProperties, BaseResponse):
    """
    列表输出：仅返回简要信息，提升加载速度。
    """
    model_config = ConfigDict(from_attributes=True)

    id: int = Field(..., description="小说/剧本ID")
    workflow_kind: Literal["script", "remake"] = Field(..., description="项目工作流类型")
    cover_thumbnail: Optional[str] = Field(None, description="项目列表封面缩略图")
    cover_preview: Optional[str] = Field(None, description="项目详情封面预览图")

    @model_validator(mode="after")
    def _resolve_media(self):
        self.audiovisual_guidance = audiovisual_guidance(self.audiovisual_guidance)
        self.cover, self.cover_thumbnail, self.cover_preview = _cover_urls(self.cover)
        return self


class NovelOut(NovelFullProperties, BaseResponse):
    """
    详情输出：返回包括正文在内的所有信息。
    """
    model_config = ConfigDict(from_attributes=True)
    episodes_managed: bool = False

    id: int = Field(..., description="小说/剧本ID")
    workflow_kind: Literal["script", "remake"] = Field(..., description="项目工作流类型")
    cover_thumbnail: Optional[str] = Field(None, description="项目列表封面缩略图")
    cover_preview: Optional[str] = Field(None, description="项目详情封面预览图")

    @model_validator(mode="after")
    def _resolve_media(self):
        self.audiovisual_guidance = audiovisual_guidance(self.audiovisual_guidance)
        self.cover, self.cover_thumbnail, self.cover_preview = _cover_urls(self.cover)
        return self
