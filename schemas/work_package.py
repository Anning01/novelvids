"""Portable authoring package & MCP tool schemas; stable IDs never encode database IDs or order."""
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator

STABLE_ID_PATTERN = r'^[A-Za-z0-9][A-Za-z0-9_.-]{0,119}$'
ASPECT_RATIO_LITERAL = Literal['16:9', '9:16', '1:1', '4:3', '3:4']
REFERENCE_LAYOUT_LITERAL = Literal[
    'character_turnaround',
    'group_portrait',
    'scene_four_view',
    'scene_single_view',
    'prop_single_view',
]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra='forbid')


class Identity(StrictModel):
    id: str = Field(pattern=STABLE_ID_PATTERN)
    name: str = Field(min_length=1, max_length=100)


class RemakeSourceFile(StrictModel):
    path: str = Field(min_length=1)


class SourceRange(StrictModel):
    start: float = Field(ge=0, allow_inf_nan=False)
    end: float = Field(gt=0, allow_inf_nan=False)

    @model_validator(mode='after')
    def check_order(self):
        if self.end <= self.start:
            raise ValueError('来源时间段结束必须晚于开始')
        return self


class Episode(StrictModel):
    format_version: Literal[1]
    work: Identity
    episode: Identity
    number: int = Field(ge=1)
    aspect_ratio: ASPECT_RATIO_LITERAL = '16:9'
    resolution: str | None = Field(None, max_length=32)
    style_key: str | None = Field(None, max_length=64)
    custom_style_prompt: str | None = Field(None, max_length=2000)
    storyboard_enabled: bool | None = None
    storyboard_strategy: str | None = Field(None, max_length=120)
    storyboard_setting: str | None = Field(None, max_length=4000)
    shot_duration_max: int | None = Field(None, ge=1, le=120)
    story_outline: str | None = None
    project_type: str | None = Field(None, max_length=120)
    project_setting: str | None = None
    audiovisual_guidance: str | None = None
    narrator_voice_id: int | None = Field(None, ge=1)
    language: Literal['zh', 'en'] = 'zh'
    screenplay: str = 'screenplay.md'
    source_text: str | None = None
    assets: str = 'assets.json'
    storyboard: str = 'storyboard.json'
    originals: list[str] = Field(default_factory=list)
    workflow_kind: Literal['script', 'remake'] = 'script'
    remake_source: RemakeSourceFile | None = None

    @model_validator(mode='after')
    def check_source(self):
        if (self.workflow_kind == 'remake') != (self.remake_source is not None):
            raise ValueError('重制作品必须提供来源视频；普通剧本不能携带重制来源')
        return self


class Media(StrictModel):
    path: str
    role: Literal['main', 'angle_1', 'angle_2', 'reference', 'video', 'audio', 'blocking', 'storyboard']


class VisualReference(StrictModel):
    asset_id: str
    variant_id: str | None = None


class Variant(Identity):
    description: str = ''
    prompt: str = Field(min_length=1)
    media: list[Media] = Field(default_factory=list)
    image_references: list[VisualReference] = Field(default_factory=list)
    voice_reference_id: int | None = Field(None, ge=1)


class PackageAsset(Variant):
    kind: Literal['person', 'group', 'scene', 'item']
    aliases: list[str] = Field(default_factory=list)
    variants: list[Variant] = Field(default_factory=list)
    reference_layout: REFERENCE_LAYOUT_LITERAL | None = None

    @model_validator(mode='after')
    def check_asset_capabilities(self):
        if self.kind in {'scene', 'item'}:
            if self.voice_reference_id is not None or any(v.voice_reference_id is not None for v in self.variants):
                raise ValueError('仅人物或群像资产支持绑定参考音色')
        return self


class Voice(StrictModel):
    asset_id: str
    mode: Literal['dialogue', 'offscreen', 'os', 'narration']
    text: str = Field(min_length=1)
    start: float = Field(ge=0, allow_inf_nan=False)
    end: float = Field(gt=0, allow_inf_nan=False)


class Shot(Identity):
    scene_id: str
    description: str = Field(min_length=1)
    duration: float = Field(gt=0, le=3600, allow_inf_nan=False)
    prompt: str = ''
    structure: dict = Field(default_factory=dict)
    # Eight-column and specialized authoring remain verbatim, not re-rendered.
    drafts: dict[str, str] = Field(default_factory=dict)
    visual: list[VisualReference] = Field(default_factory=list)
    voices: list[Voice] = Field(default_factory=list)
    media: list[Media] = Field(default_factory=list)
    source_range: SourceRange | None = None

    @model_validator(mode='after')
    def check_timing(self):
        sheet = self.structure.get("storyboard_sheet")
        if sheet is not None and (not isinstance(sheet, dict) or any(
            key in sheet and not isinstance(sheet[key], str) for key in ("video_guidance", "video_prompt", "image_prompt")
        )):
            raise ValueError("故事版提示词须使用文本")
        for role in ("storyboard", "blocking"):
            if sum(m.role == role for m in self.media) > 1:
                raise ValueError("每镜每类制作图只登记一张")
        if any(v.end <= v.start or v.end > self.duration for v in self.voices):
            raise ValueError('人声时间轴超出镜头时长')
        if len({(r.asset_id, r.variant_id) for r in self.visual}) != len(self.visual):
            raise ValueError('出镜资产重复')
        return self


class Assets(StrictModel):
    assets: list[PackageAsset]

    @model_validator(mode='after')
    def check_image_dependencies(self):
        nodes = {(asset.id, None): asset for asset in self.assets}
        nodes.update({(asset.id, variant.id): variant for asset in self.assets for variant in asset.variants})
        visiting, visited = set(), set()

        def visit(key):
            if key not in nodes:
                raise ValueError('生图引用的资产或形态未登记')
            if key in visiting:
                raise ValueError('参考图片依赖不能形成循环')
            if key in visited:
                return
            visiting.add(key)
            dependencies = [(key[0], None)] if key[1] is not None else []
            dependencies.extend((ref.asset_id, ref.variant_id) for ref in nodes[key].image_references)
            for dependency in dependencies:
                visit(dependency)
            visiting.remove(key)
            visited.add(key)

        for key in nodes:
            visit(key)
        return self


class Storyboard(StrictModel):
    scenes: list[Identity]
    shots: list[Shot]


class ListProjects(StrictModel):
    query: str | None = None
    workflow_kind: Literal['script', 'remake'] | None = None
    limit: int = Field(30, ge=1, le=100)


class BindProject(StrictModel):
    novel_id: int = Field(ge=1)
    work_id: str | None = Field(None, pattern=STABLE_ID_PATTERN)
    request_id: str = Field(min_length=1, max_length=120)
    confirmed: Literal[True]


class ReadProject(StrictModel):
    work_id: str | None = None
    novel_id: int | None = Field(None, ge=1)
    include_assets: bool = True
    include_story_memory: bool = True
    include_production: bool = True

    @model_validator(mode='after')
    def check_target(self):
        if not self.work_id and self.novel_id is None:
            raise ValueError('必须提供 work_id 或 novel_id')
        return self


class ProjectChanges(StrictModel):
    name: str | None = Field(None, min_length=1, max_length=255)
    description: str | None = None
    aspect_ratio: ASPECT_RATIO_LITERAL | None = None
    resolution: str | None = Field(None, max_length=32)
    style_key: str | None = Field(None, max_length=64)
    custom_style_prompt: str | None = Field(None, max_length=2000)
    storyboard_enabled: bool | None = None
    storyboard_strategy: str | None = Field(None, max_length=120)
    storyboard_setting: str | None = Field(None, max_length=4000)
    shot_duration_max: int | None = Field(None, ge=1, le=120)
    story_outline: str | None = None
    project_type: str | None = Field(None, max_length=120)
    project_setting: str | None = None
    audiovisual_guidance: str | None = None
    narrator_voice_id: int | None = Field(None, ge=1)

    @model_validator(mode='after')
    def check_non_empty(self):
        if not self.model_fields_set:
            raise ValueError('至少提供一个要更新的项目设置字段')
        return self


class UpdateProject(StrictModel):
    work_id: str
    base_version: str
    changes: ProjectChanges
    request_id: str = Field(min_length=1, max_length=120)
    confirmed: Literal[True]


class ImportEpisode(StrictModel):
    directory: str
    request_id: str = Field(min_length=1, max_length=120)
    confirmed: Literal[True]


class ReadEpisode(StrictModel):
    work_id: str
    episode_id: str
    shot_id: str | None = None
    include_script: bool = False
    include_assets: bool = False
    include_all_shots: bool = False
    include_production: bool = False


class UpsertEpisode(StrictModel):
    work_id: str
    episode_id: str = Field(pattern=STABLE_ID_PATTERN)
    base_version: str | None = None
    number: int | None = Field(None, ge=1)
    name: str | None = Field(None, min_length=1, max_length=100)
    screenplay: str | None = None
    source_text: str | None = None
    scenes: list[Identity] | None = None
    directory: str | None = None
    request_id: str = Field(min_length=1, max_length=120)
    confirmed: Literal[True]


class UpsertAsset(StrictModel):
    work_id: str
    base_version: str | None = None
    asset: PackageAsset
    directory: str | None = None
    request_id: str = Field(min_length=1, max_length=120)
    confirmed: Literal[True]


class RemoveAsset(StrictModel):
    work_id: str
    asset_id: str
    variant_id: str | None = None
    base_version: str
    request_id: str = Field(min_length=1, max_length=120)
    confirmed: Literal[True]


class InsertShot(StrictModel):
    work_id: str
    episode_id: str
    shot: Shot
    scene: Identity | None = None
    after_shot_id: str | None = None
    at_start: bool = False
    directory: str | None = None
    request_id: str = Field(min_length=1, max_length=120)
    confirmed: Literal[True]

    @model_validator(mode='after')
    def check_position(self):
        if self.at_start and self.after_shot_id is not None:
            raise ValueError('at_start 与 after_shot_id 不能同时指定')
        return self


class UpdateShot(StrictModel):
    directory: str | None = None
    request_id: str = Field(min_length=1, max_length=120)
    confirmed: Literal[True]
    work_id: str
    episode_id: str
    shot_id: str
    base_version: str
    changes: dict = Field(min_length=1)


class RemoveShot(StrictModel):
    work_id: str
    episode_id: str
    shot_id: str
    base_version: str
    request_id: str = Field(min_length=1, max_length=120)
    confirmed: Literal[True]


class ReorderShots(StrictModel):
    work_id: str
    episode_id: str
    shot_ids: list[str] = Field(min_length=1)
    request_id: str = Field(min_length=1, max_length=120)
    confirmed: Literal[True]

    @model_validator(mode='after')
    def check_unique_shots(self):
        if len(self.shot_ids) != len(set(self.shot_ids)):
            raise ValueError('shot_ids 不能包含重复镜头 ID')
        return self


class ListVoices(StrictModel):
    query: str | None = None
    gender: str | None = None
    source: Literal['system', 'upload'] | None = None
    limit: int = Field(50, ge=1, le=200)


class ReadCreationStandards(StrictModel):
    topic: Literal[
        'overview',
        'styles',
        'video_models',
        'asset_contract',
        'storyboard_contract',
        'work_package',
    ] = 'overview'
    language: Literal['zh', 'en'] = 'zh'
