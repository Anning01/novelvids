
from utils.messages import localized_message
# 生成视频分镜

from pydantic import BaseModel, Field, PositiveInt, ConfigDict, field_validator, model_validator
from typing import Any, Literal, Optional
from math import isclose
from schemas._base import BaseResponse
from services.oss import resolve_media_url
from utils.enums import AssetTypeEnum, TaskStatusEnum
from schemas.shot_duration import MAX_SHOT_DURATION_SECONDS


# ===========================
# 1. 定义输入数据结构 (场景词/实体)
# ===========================
class SceneEntity(BaseModel):
    name: str = Field(..., description="场景词的标准名称，如 '张三'")
    aliases: list[str] = Field(..., description="该场景词在文中可能出现的别名，如 ['三哥', '张大侠']")
    description: str = Field(..., description="该实体的视觉描述字符串")
    asset_type: Literal["人物", "场景", "物品"] = Field(
        "人物",
        description="实体类型，用于构建专业 Prompt 的资产引用章节",
    )
    asset_id: Optional[int] = Field(None, description="关联的资产ID，用于持久化分镜资产引用")
    variant_id: int | None = Field(None, description="选定衍生形态ID；null 表示基础形象")
    chapter_numbers: list[int] = Field(default_factory=list, description="已确认使用该形态的章节；回忆按剧情时间选择")


# --- Asset 侧模型 ---
class AssetSimple(BaseModel):
    """用于在 Scene 中嵌套展示资产的简化模型"""
    model_config = ConfigDict(from_attributes=True)

    id: int = Field(..., description="资产ID")
    asset_type: AssetTypeEnum = Field(..., description=AssetTypeEnum.__doc__)
    canonical_name: str = Field(..., description="资产名称")
    main_image: Optional[str] = Field(None, description="资产主图")
    description: Optional[str] = Field(None, description="详细描述")
    base_traits: Optional[str] = Field(None, description="固有特征（语言由通用配置决定，用于 prompt）")
    is_global: Optional[bool] = Field(None, description="是否全局资产")


class PlanPoint(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    x: int = Field(ge=0, le=100)
    y: int = Field(ge=0, le=100)


class PlanAsset(PlanPoint):
    name: str = Field(min_length=1, max_length=100, description="画面中的资产登记名或固定环境锚点")
    end: PlanPoint | None = Field(default=None, description="有走位时的终点")
    facing: str = Field(default="", max_length=80, description="朝向或视线目标")


    asset_name: str | None = Field(None, description="多个实体实例共享的登记资产名")
    kind: Literal["person", "animal", "prop", "anchor", "light"] = "anchor"
    heading: int | None = Field(None, ge=0, lt=360)
    route: list[PlanPoint] = Field(default_factory=list)
    move_camera: int | None = Field(None, ge=1, description="走位发生在哪个机位，按 1 起算")


class PlanFeature(BaseModel):
    name: str = Field(min_length=1)
    kind: Literal["wall", "opening", "path", "footprint", "solid", "ground", "dimension"]
    points: list[PlanPoint] = Field(min_length=2)

    @model_validator(mode="after")
    def polygon_has_area(self):
        if self.kind in {"path", "footprint", "solid", "ground"} and len(self.points) < 3:
            raise ValueError("An area needs at least three points")
        return self


class SceneLayout(BaseModel):
    id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    orientation: str = Field(min_length=1)
    features: list[PlanFeature] = Field(min_length=1)


class PlanCamera(PlanPoint):
    target: str = Field(min_length=1, max_length=100, description="本次切镜朝向的图上资产或锚点名")


    frame: tuple[PlanPoint, PlanPoint] | None = None
    framing: str = ""
    beat: str = ""
    subjects: list[str] = Field(default_factory=list, description="除 target 外需同框的图上主体")
    screen_order: list[str] = Field(default_factory=list, description="明确指定的画面从左到右主体顺序")
    phase: Literal["start", "move", "end"] = "start"
    cross_axis: bool = Field(False, description="分镜明确要求越轴或重建动作轴")


class BlockingMap(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    orientation: str = Field(min_length=1, max_length=120, description="图上方对应的固定场景方向")
    layout: SceneLayout | None = None
    axis: tuple[str, str] | None = None
    assets: list[PlanAsset] = Field(min_length=1)
    cameras: list[PlanCamera] = Field(min_length=1, description="按内部画面顺序排列的机位")

    @model_validator(mode="after")
    def cameras_have_targets(self):
        names = {asset.name for asset in self.assets}
        if self.layout and any(not (c.frame and c.framing) for c in self.cameras):
            raise ValueError("Provide a field of view and framing for each camera on a scene layout")
        if self.layout and self.layout.orientation != self.orientation:
            raise ValueError("Shot and layout must share the same orientation")
        if self.axis and (self.axis[0] == self.axis[1] or not set(self.axis) <= names):
            raise ValueError("Axis endpoints must be distinct named subjects or anchors")
        for camera in self.cameras:
            if camera.frame:
                a, b = camera.frame
                if (a.x-camera.x)*(b.y-camera.y) == (b.x-camera.x)*(a.y-camera.y):
                    raise ValueError("Camera field of view needs three non-collinear points")
        if len(names) != len(self.assets) or any(
            camera.target not in names or not set(camera.subjects + camera.screen_order) <= names
            for camera in self.cameras
        ):
            raise ValueError(localized_message("空间定位图的标注名须唯一，每个机位须指向图中已标记的目标"))
        return self


class ScenePromptSegment(BaseModel):
    """一次生成请求内的小镜头；编号和起止时间由渲染器产生。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    duration: float = Field(gt=0, le=MAX_SHOT_DURATION_SECONDS, allow_inf_nan=False)
    description: str = Field(min_length=1)
    shot_size_and_camera: str = Field(min_length=1)
    visual_prose: str = Field(min_length=1)
    actions: list[str] = Field(min_length=1)
    camera_movement: str = Field(min_length=1)

    @model_validator(mode="after")
    def reject_model_owned_numbering_and_shorthand(self):
        import re
        text = "\n".join((self.description, self.visual_prose, *self.actions))
        if re.search(r"镜头\s*[0-9一二三四五六七八九十]+", text):
            raise ValueError(localized_message('内部小镜头不能自行填写编号，编号由渲染器产生'))
        if re.search(r"(?:外貌|服装|衣着|人物描述|环境描述|设定)\s*(?:同上|同前|照旧)", text):
            raise ValueError(localized_message('内部小镜头必须写明当前可见状态，不能依赖同上'))
        return self


class SoraScenePromptConfig(BaseModel):
    """专业视频分镜提示词的结构化内容。"""

    @field_validator("reference_only_types", mode="before")
    @classmethod
    def normalize_reference_types(cls, value):
        if not isinstance(value, list):
            return value
        aliases = {"person": "人物", "scene": "场景", "item": "物品"}
        return [aliases.get(item, item) if isinstance(item, str) else item for item in value]

    prompt: str | None = Field(None, max_length=100_000)

    visible_asset_names: list[str] | None = Field(
        None, description="本生成段引用的已登记角色、地点和道具标准名，包含发声角色；是否出现在画面由镜头描述决定。"
    )

    reference_only_types: list[Literal['人物', '场景', '物品']] = Field(
        default_factory=list, max_length=3,
        description='这些资产类型只保留名称引用，不在分镜中展开外貌设定；其他类型保持默认展开',
    )

    sequence: int = Field(..., description="分镜序列号")
    description: str = Field(
        ...,
        description=(
            "镜头主提示词，用一句可直接生成的视频描述概括主体、核心动作与剧情结果；"
            "当人物台词、旁白或内心 OS 是本镜头关键戏剧信息时，必须明确其声音主体和作用，"
            "不得只写抽象情绪或剧情标题"
        ),
    )
    duration: str = Field(..., description="本生成段的总时长，用秒数加 s 表示；按本场连续表演估时，并遵守 shot_duration_range")
    shot_size_and_camera: str = Field(
        ...,
        description="景别与机位，如‘中景正面机位’或‘过肩镜头’",
    )

    visual_style: str = Field(
        ...,
        description="贯穿该镜头的视觉风格，不描述剧情动作",
    )
    effect_restrictions: list[str] = Field(
        ...,
        description="根据题材明确禁止的廉价或违和视觉特效",
    )
    time_setting: str = Field(..., description="时间、天气与总体光线条件")
    environment: str = Field(..., description="环境状态、光线层次与氛围变化")
    spatial_relationships: str = Field(
        ...,
        description=(
            "当前镜头内人物、场景入口、主要陈设和机位之间的完整空间关系；"
            "必须写明在场人物的初始位置、朝向和动作起点；"
            "如承接相邻镜头，需把连续性转换为当前镜头内的具体状态"
        ),
    )
    # --- 核心内容 ---
    visual_prose: str = Field(
        ...,
        description="【核心视觉描述】。逻辑约束：如果涉及 Defined Entities，必须使用 @实体名 (如 @张三)，严禁重复描述其外观。对于非预定义物体，必须进行极致的细节描述（材质、纹理、微动作）。"
    )

    actions: list[str] = Field(
        ...,
        description=(
            "【时间轴动作分解】。格式必须为 '开始时间-结束时间: 动作描述'。"
            "每个时间段都必须重新写明动作主体；已登记人物使用 @{完整实体名}，"
            "不得省略人物名或使用依赖上下文的代词。动作必须精确且符合物理逻辑。"
        ),
    )

    # --- 电影级参数 (参考官方 example.md) ---
    format_and_look: str = Field(
        ...,
        description="【格式与质感】。必须包含：快门角度(shutter angle)、胶片/数字格式(digital/film stock)、颗粒感(grain)、光晕(halation)等。例: '180° shutter; digital capture emulating Kodak Vision3 500T; heavy film grain.'"
    )

    lenses_and_filtration: str = Field(
        ...,
        description="【镜头与滤镜】。必须包含：焦段(Focal length)、镜头类型(Spherical/Anamorphic)、滤镜(Pro-Mist/Polarizer)。例: '35mm Anamorphic lens; Black Pro-Mist 1/8; slight edge distortion.'"
    )

    lighting_and_atmosphere: str = Field(
        ...,
        description="【光影与氛围】。必须包含：主光方向、光比(Key/Fill ratio)、具体的灯光工具(Bounce/Negative fill)、大气效果(Haze/Mist)。例: 'Rembrandt lighting from camera right; volumetric haze; negative fill on the left.'"
    )

    grade_and_palette: str = Field(
        ...,
        description="【调色与色板】。必须包含：高光(Highlights)、中间调(Mids)、暗部(Blacks/Shadows)的色彩倾向。例: 'Highlights: warm amber; Shadows: teal crush; Desaturated mids.'"
    )

    camera_movement: str = Field(
        ...,
        description="【运镜】。使用专业术语：Dolly, Truck, Pan, Tilt, Steadicam, Handheld。描述速度和稳定性。例: 'Slow push-in (Dolly forward) combined with subtle handheld shake.'"
    )

    sound_design: str = Field(
        ...,
        description="【声音设计】。写出本镜的声音、声源和起止，按导演剧本安排配乐、同期声或静默。"
    )

    narration: list[str] = Field(
        default_factory=list,
        description=(
            "镜头内旁白与人物内心 OS；每项严格写成 0s-2s: 说话者（语气）：完整正文，时间后和说话者后都必须有冒号。每项包含声音主体、"
            "语气和内容。是否允许使用及与对白的时间关系由当前分镜策略决定；"
            "没有时返回空数组"
        ),
    )
    dialogue: list[str] = Field(
        default_factory=list,
        description="镜头内人物台词；每项严格写成 0s-2s: 说话者（语气）：原文。时间后和说话者后都必须有冒号；无台词时返回空数组",
    )
    transition: str = Field(
        ...,
        description=(
            "说明与相邻镜头的衔接意图，同时完整写明当前镜头内可见的收尾画面和剪辑点；"
            "不得只写‘承接上一镜头’等无法直接执行的描述"
        ),
    )
    allowed_effects: list[str] = Field(
        default_factory=list,
        description="允许使用的克制效果；无特殊效果时明确写自然光写实拍摄",
    )

    source_scene_number: str | None = Field(
        default=None, description="所属导演剧本场号，如 1-2；沿用输入场号，无场号时留空。",
    )

    duration_split_part: int | None = Field(
        default=None, ge=2, description="同一个导演镜头因单次生成时长上限拆段时填写续段序号，从 2 开始；首段及独立镜头留空。segments 中的内部切镜不算拆段。",
    )

    blocking_map: BlockingMap | None = Field(
        default=None, description="同一导演场号拆为多个生成段时，从第2段起提供本段承接图。依据上一段的结束状态描述人物与道具的位置、朝向、走位及当前机位；首段通过文字建立空间关系；左上 (0,0)，右下 (100,100)",
    )

    segments: list[ScenePromptSegment] = Field(
        default_factory=list,
        description="当前一次生成请求内的小镜头；只有明确需要内部切镜时填写，编号自动从1开始",
    )

    @field_validator("duration")
    @classmethod
    def validate_duration(cls, value: str) -> str:
        raw = value.strip().lower().removesuffix("s")
        try:
            seconds = float(raw)
        except ValueError as exc:
            raise ValueError(localized_message('duration 必须是 1-30 秒的数值，如 4s')) from exc
        if not 1 <= seconds <= 30:
            raise ValueError(localized_message('duration 必须在 1-30 秒之间'))
        normalized = str(int(seconds)) if seconds.is_integer() else str(seconds)
        return f"{normalized}s"

    @model_validator(mode="after")
    def validate_segment_duration(self):
        if self.segments and not isclose(
            sum(segment.duration for segment in self.segments),
            float(self.duration.removesuffix("s")),
            abs_tol=0.001,
        ):
            raise ValueError(localized_message('内部小镜头时长之和必须等于当前生成请求总时长'))
        return self

class Storyboard(BaseModel):
    """完整的故事板，包含多个分镜"""
    shots: list[SoraScenePromptConfig]


class StoryboardStrategyOut(BaseModel):
    """Frontend-selectable storyboard strategy metadata."""

    key: str
    name: str
    description: str
    is_default: bool = False


# --- 核心业务属性 (Internal Mixins) ---

class SceneProperties(BaseModel):
    """
    最基础的属性集合，不含大字段。
    用于列表(List)、关联查询(Relation)等轻量场景。
    """
    sequence: Optional[int] = Field(None, description="分镜序列号")
    description: Optional[str] = Field(None, description="描述")
    prompt: Optional[str] = Field(None, description="提示词")
    duration: Optional[float] = Field(None, description="时长")
    status: Optional[TaskStatusEnum] = Field(None, description=TaskStatusEnum.__doc__)


class SceneFullProperties(SceneProperties):
    """
    完整的业务属性，包含 metadata 等大字段。
    用于创建、更新、详情。
    """
    metadata: Optional[Any] = Field(None, description="元数据")
    asset_ids: Optional[list[int]] = Field(None, description="说话角色IDs，关联资产表")
    assets: Optional[list[AssetSimple]] = Field(None, description="该镜头涉及的资产列表")


class SceneGenerateCreate(BaseModel):
    skill_id: int | None = Field(None, ge=-10)
    sheet_model_config_id: int | None = Field(None, gt=0)
    generate_blocking_maps: bool = Field(False, strict=True)
    assistant_model_config_id: int | None = Field(None, gt=0)
    video_model_config_id: int | None = Field(None, gt=0)
    shot_duration_max: int | None = Field(None, ge=1, le=MAX_SHOT_DURATION_SECONDS)
    auto_optimize_video_prompts: bool | None = None
    replace_existing: bool = False
    """创建请求：chapter_id 必填"""
    chapter_id: int = Field(..., description="所属章节")

# --- 输入 Schema (In-bound) ---

class SceneArchiveChange(BaseModel):
    scene_ids: list[PositiveInt] = Field(min_length=1)
    action: Literal['archive', 'restore']


class SceneCreate(SceneFullProperties):
    """创建请求：chapter_id 必填"""
    chapter_id: int = Field(..., description="所属章节")
    sequence: int = Field(..., description="分镜序列号")
    prompt: str = Field(..., description="提示词配置")


class SceneUpdate(SceneCreate):
    """全量更新"""
    expected_prompt: Optional[str] = None


class ScenePatch(SceneFullProperties):
    """局部更新：全字段可选"""
    chapter_id: Optional[int] = Field(None, description="所属章节")
    sequence: Optional[int] = Field(None, description="分镜序列号")
    prompt: Optional[str] = Field(None, description="提示词配置")
    expected_prompt: Optional[str] = Field(None, description="编辑器读取到的原提示词，用于防止覆盖并发修改")



# --- 输出 Schema (Out-bound) ---


class SceneBriefOut(SceneProperties, BaseResponse):
    """
    列表输出：仅返回简要信息，提升加载速度。
    """
    model_config = ConfigDict(from_attributes=True)

    id: int = Field(..., description="分镜ID")


class SceneOut(SceneFullProperties, BaseResponse):
    """
    详情输出：返回包括正文在内的所有信息。
    """
    model_config = ConfigDict(from_attributes=True)

    id: int = Field(..., description="分镜ID")
    chapter_id: int = Field(..., description="所属章节ID")
    prompt_params: Optional[dict[str, Any]] = Field(None, description="提示词参数配置")

    storyboard_binding_rules: dict | None = None
    blocking_reference: dict | None = None

    @model_validator(mode="after")
    def _resolve_media(self):
        """对 metadata 中持久化的媒体引用重新签发（首尾帧与参考素材）。"""
        from services.storyboard.blocking_reference import BLOCKING_ID, blocking_source
        from prompts.storyboard_sheet_binding import blocking_rules
        metadata = self.metadata if isinstance(self.metadata, dict) else {}
        source = blocking_source(self.id, metadata, self.prompt_params)
        if source:
            self.blocking_reference = {"type": "image", "url": source, "mention_url": BLOCKING_ID,
                "name": localized_message("空间定位图"), "rules": blocking_rules(metadata.get("prompt_language", "zh"))}
        for key in ("first_frame_url", "last_frame_url"):
            raw = metadata.get(key)
            if isinstance(raw, str) and raw:
                metadata[key] = resolve_media_url(raw) or raw
        sheet = metadata.get('storyboard_sheet')
        if isinstance(sheet, dict):
            from prompts.storyboard_sheet_binding import sheet_binding_rules
            self.storyboard_binding_rules = sheet_binding_rules(sheet, metadata.get("prompt_language", "zh"))
            for key in ('image_url', 'previous_image_url'):
                if isinstance(sheet.get(key), str):
                    sheet[key] = resolve_media_url(sheet[key]) or sheet[key]
        reference_media = metadata.get("video_reference_media")
        if isinstance(reference_media, list):
            for item in reference_media:
                if isinstance(item, dict):
                    raw = item.get("url")
                    if isinstance(raw, str) and raw:
                        item["url"] = resolve_media_url(raw) or raw
        tail_ref = metadata.get("previous_scene_last_frame_reference")
        if isinstance(tail_ref, dict):
            raw = tail_ref.get("url")
            if isinstance(raw, str) and raw:
                tail_ref["url"] = resolve_media_url(raw) or raw
        return self


class PromptMediaReference(BaseModel):
    type: Literal["image", "video", "audio"]
    label: str = Field(min_length=1, max_length=1024)


class ScenePromptOptimization(BaseModel):
    model_config_id: int = Field(gt=0)
    generic_prompt: str = Field(min_length=1, max_length=100_000)
    generation_mode: Literal["reference", "keyframes"]
    duration: int = Field(gt=0)
    aspect_ratio: str = Field(min_length=1, max_length=32)
    submitted_media: list[PromptMediaReference] = Field(default_factory=list, max_length=256)


class BatchPromptShot(ScenePromptOptimization):
    scene_id: int = Field(gt=0)
    expected_prompt: str | None
    cached_prompt: str | None = Field(default=None, min_length=1, max_length=100_000)


class ChapterPromptOptimization(BaseModel):
    shots: list[BatchPromptShot] = Field(min_length=1)

    @model_validator(mode='after')
    def same_model_and_distinct_scenes(self):
        if len({s.model_config_id for s in self.shots}) != 1 or len({s.scene_id for s in self.shots}) != len(self.shots):
            raise ValueError('请选择同一模型和不重复的分镜')
        return self
