"""Narrow contracts for creation-agent prompt edits."""

from utils.messages import localized_message
from utils.model_limits import output_token_settings

from typing import Literal
from uuid import UUID
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, model_validator, field_validator, field_serializer
from pydantic.json_schema import SkipJsonSchema

from schemas.scene import BlockingMap, ScenePromptSegment
from schemas.creation_plan import PlanConfirmation


LEGACY_AGENT_DEFAULTS = {
    'request_limit': 6,
    'tool_calls_limit': 8,
    'max_targets': 8,
    'timeout_seconds': 180,
    'max_context_characters': 64_000,
    'working_input_tokens': 12_000,
    'compaction_trigger_ratio': 0.70,
    'compaction_target_ratio': 0.45,
    'summary_output_tokens': 1_000,
    'summary_timeout_seconds': 15,
    'context_page_characters': 4_000,
    'history_runs': 6,
    'max_output_tokens': 8_000,
    'total_tokens_limit': 100_000,
}


class AgentConfiguration(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Legacy configuration field retained for stored snapshots and older API clients.
    enabled: bool = False
    runtime: Literal["deepagents", "pydantic_ai"] = "deepagents"
    request_limit: int | None = Field(None, ge=1, le=30)
    tool_calls_limit: int | None = Field(None, ge=1, le=100)
    max_targets: int = Field(32, ge=1, le=100)
    # Read old stored/client configurations without retaining an agent deadline.
    timeout_seconds: int | None = Field(None, ge=10, le=900)
    max_context_characters: int | None = Field(None, ge=2000)
    working_input_tokens: int = Field(840_000, ge=1000, le=900_000)
    compaction_trigger_ratio: float = Field(0.70, gt=0.1, lt=1)
    compaction_target_ratio: float = Field(0.45, gt=0, lt=1)
    summary_output_tokens: int = Field(4000, ge=128, le=8000)
    summary_timeout_seconds: int | None = Field(None, ge=1, le=60)
    # Keep tool reads deliberately small even when the model has a large
    # context window; the agent can page forward when the next section matters.
    context_page_characters: int = Field(4000, ge=500, le=64000)
    history_runs: int = Field(12, ge=1, le=100)
    max_output_tokens: int | None = Field(None, ge=256, le=384000)
    total_tokens_limit: int | None = Field(None, ge=1000, le=10_000_000)

    @model_validator(mode='before')
    @classmethod
    def retire_task_concurrency(cls, value):
        # Older saved snapshots remain readable; model configuration owns capacity.
        if isinstance(value, dict):
            return {key: item for key, item in value.items() if key != 'production_concurrency'}
        return value

    @field_validator('timeout_seconds', 'summary_timeout_seconds')
    @classmethod
    def retire_run_timeout(cls, value):
        return None

    @field_validator('request_limit', 'tool_calls_limit', 'total_tokens_limit')
    @classmethod
    def retire_cumulative_caps(cls, value):
        # Accept historical snapshots without re-enabling retired run-wide caps.
        return None

    def output_model_settings(self, model_config=None) -> dict[str, int]:
        return output_token_settings(model_config, self.max_output_tokens)

    def context_character_limit(self, model_limit: int | None) -> int | None:
        return min((limit for limit in (self.max_context_characters, model_limit) if limit is not None), default=None)

    @model_validator(mode='after')
    def valid_compaction_thresholds(self):
        if self.compaction_target_ratio >= self.compaction_trigger_ratio:
            raise ValueError(localized_message('压缩目标必须小于触发阈值'))
        return self


def stored_agent_configuration(value: dict | None) -> AgentConfiguration:
    """Upgrade only the untouched legacy profile; preserve every custom profile."""
    raw = value or {}
    if raw and all(key not in raw or raw[key] == expected for key, expected in LEGACY_AGENT_DEFAULTS.items()):
        return AgentConfiguration(**{key: value for key, value in raw.items() if key not in LEGACY_AGENT_DEFAULTS})
    return AgentConfiguration.model_validate(raw)


class AgentTarget(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["asset", "variant", "scene"]
    id: int = Field(gt=0, strict=True)


class AgentAttachment(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    kind: Literal["document", "image"]
    name: str = Field(min_length=1, max_length=255)
    url: str = Field(min_length=1, max_length=2000)
    key: str | None = Field(None, max_length=500)
    mime_type: str | None = Field(None, max_length=150)


class PromptStatusRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    chapter_id: int | None = Field(None, gt=0)
    targets: list[AgentTarget] = Field(min_length=1, max_length=100)


class PendingConstraintOut(BaseModel):
    id: int
    content: str


class PromptTargetStatusOut(AgentTarget):
    pending_constraints: list[PendingConstraintOut] = Field(default_factory=list)


class WorkspaceContext(BaseModel):
    model_config = ConfigDict(extra="forbid")
    phase: Literal["script", "settings", "storyboard", "video"]


class AgentRunRequest(BaseModel):
    resume_from_task_id: UUID | None = None
    plan_confirmation: PlanConfirmation | None = None
    production_intents: list["ProductionIntent"] = Field(default_factory=list, max_length=100)
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    request_id: UUID
    message: str = Field(min_length=1, max_length=8000)
    chapter_id: int | None = Field(None, gt=0)
    model_config_id: int | None = Field(None, gt=0)
    skill_id: int | None = Field(None, ge=-10)
    skill_task: Literal["story", "screenplay", "assets", "storyboard", "image", "video"] | None = None
    targets: list[AgentTarget] = Field(default_factory=list, max_length=100)
    focus_targets: list[AgentTarget] = Field(default_factory=list, max_length=20)
    attachments: list[AgentAttachment] = Field(default_factory=list, max_length=20)
    workspace_context: WorkspaceContext | None = None
    # Missing on historical requests means the original selected-only contract.
    write_scope: Literal['selected', 'chapter', 'project', 'read_only'] = 'selected'

    @model_validator(mode="after")
    def unique_targets(self):
        if len({(target.kind, target.id) for target in self.targets}) != len(self.targets):
            raise ValueError(localized_message('不能重复选择同一目标'))
        if len({(target.kind, target.id) for target in self.focus_targets}) != len(self.focus_targets):
            raise ValueError(localized_message('不能重复选择同一目标'))
        return self


class AgentConversationCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    novel_id: int = Field(gt=0)


class AgentConversationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    novel_id: int
    active_task_id: UUID | None
    created_at: datetime
    updated_at: datetime
    title: str = "新会话"


class PromptChangeItemOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["asset", "variant", "scene", "chapter", "project"]
    operation: Literal['create', 'update', 'delete'] = 'update'
    target_id: int
    asset_id: int | None = None
    target_label: str | None = None
    chapter_id: int | None = None
    recovery: dict = Field(default_factory=dict)
    constraint_ids: list[int] = Field(default_factory=list)
    before: dict
    after: dict
    after_version: str


class PromptChangeOut(BaseModel):
    id: int
    task_id: UUID
    changes: list[PromptChangeItemOut]
    reverted_at: datetime | None
    created_at: datetime


class CreationQueryItemOut(BaseModel):
    kind: Literal['asset', 'variant', 'scene', 'chapter']
    id: int
    name: str
    asset_id: int | None = None
    chapter_id: int | None = None


class CreationQueryResultOut(BaseModel):
    items: list[CreationQueryItemOut]
    total: int
    has_more: bool


class AgentActivityOut(BaseModel):
    id: str
    kind: Literal['thinking', 'tool', 'status']
    label: str
    status: Literal['running', 'completed', 'failed']
    detail: str | None = None
    tool_name: str | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None


class AgentRunOut(BaseModel):
    background: bool = False
    @field_serializer('error_message')
    def public_error(self, value):
        from utils.messages import public_generation_error
        return public_generation_error(value)

    recovery: dict | None = None
    activity: list[AgentActivityOut] = Field(default_factory=list)
    started_at: datetime | None = None
    finished_at: datetime | None = None
    pending_production: dict | None = None
    production: list[dict] = Field(default_factory=list)
    task_id: UUID
    conversation_id: int
    status: int
    content: str
    error_message: str | None = None
    changes: list[PromptChangeOut] = Field(default_factory=list)
    usage: dict = Field(default_factory=dict)
    event_count: int = 0
    query_results: list[CreationQueryResultOut] = Field(default_factory=list)


class AgentMessageOut(BaseModel):
    recovery: dict | None = None
    activity: list[AgentActivityOut] = Field(default_factory=list)
    started_at: datetime | None = None
    finished_at: datetime | None = None
    pending_production: dict | None = None
    production: list[dict] = Field(default_factory=list)
    attachments: list[AgentAttachment] = Field(default_factory=list)
    id: int
    role: Literal["user", "assistant"]
    content: str
    task_id: UUID
    status: int
    changes: list[PromptChangeOut] = Field(default_factory=list)
    usage: dict = Field(default_factory=dict)
    created_at: datetime
    query_results: list[CreationQueryResultOut] = Field(default_factory=list)


class AgentMessagePage(BaseModel):
    items: list[AgentMessageOut]
    next_before: int | None


class CreationConstraintScope(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["project", "chapter", "targets", "range"]
    chapter_id: int | None = Field(None, gt=0)
    start_chapter: int | None = Field(None, gt=0)
    end_chapter: int | None = Field(None, gt=0)
    asset_id: int | None = Field(None, gt=0)
    targets: list[AgentTarget] = Field(default_factory=list, max_length=100)

    @model_validator(mode="after")
    def explicit_scope(self):
        if self.kind == "chapter" and self.chapter_id is None:
            raise ValueError(localized_message('章节约束必须指定章节'))
        if self.kind == "targets" and not self.targets:
            raise ValueError(localized_message('局部约束必须指定已有目标集合'))
        if self.kind == "range" and (self.start_chapter is None or self.end_chapter is None or self.end_chapter < self.start_chapter):
            raise ValueError(localized_message('剧情区间必须具有明确起止章节，不能猜测终点'))
        if self.kind != "chapter" and self.chapter_id is not None:
            raise ValueError(localized_message('作用范围包含无关章节字段'))
        if self.kind != "range" and (self.start_chapter is not None or self.end_chapter is not None):
            raise ValueError(localized_message('作用范围包含无关区间字段'))
        if self.kind != "targets" and self.targets:
            raise ValueError(localized_message('作用范围包含无关目标集合'))
        return self


class CreationConstraintProposal(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    content: str = Field(min_length=1, max_length=2000)
    source_quote: str = Field(min_length=2, max_length=2000)
    scope: CreationConstraintScope
    supersedes_id: int | None = Field(None, gt=0)


class CreationReply(BaseModel):
    """Final reply with optional user-sourced creative memory, never extra business tools."""
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    message: str = Field(min_length=1, max_length=8000)
    constraints: list[CreationConstraintProposal] = Field(default_factory=list, max_length=12)


class PromptEditInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    # Optimistic concurrency tokens are captured and injected by the server.
    # They are intentionally absent from the model-facing tool schema because
    # opaque hashes are easy for a model to copy incorrectly.
    expected_version: SkipJsonSchema[str | None] = None


class ImagePromptEdit(PromptEditInput):
    target_kind: Literal["asset", "variant"]
    target_id: int = Field(gt=0)
    prompt: str = Field(min_length=1)


def _omit_null_patch_defaults(schema: dict) -> None:
    for field in schema.get('properties', {}).values():
        if field.get('default') is None:
            field.pop('default', None)


class StoryboardVisualChanges(BaseModel):
    @field_validator("reference_only_types", mode="before")
    @classmethod
    def normalize_reference_types(cls, value):
        if not isinstance(value, list):
            return value
        aliases = {"person": "人物", "scene": "场景", "item": "物品"}
        return [aliases.get(item, item) if isinstance(item, str) else item for item in value]

    """Only visual prompt fields; tracks, duration and bindings remain read-only."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, json_schema_extra=_omit_null_patch_defaults)

    shot_size_and_camera: str | SkipJsonSchema[None] = Field(None, min_length=1)
    visual_style: str | SkipJsonSchema[None] = Field(None, min_length=1)
    effect_restrictions: list[str] | SkipJsonSchema[None] = None
    time_setting: str | SkipJsonSchema[None] = Field(None, min_length=1)
    environment: str | SkipJsonSchema[None] = Field(None, min_length=1)
    spatial_relationships: str | SkipJsonSchema[None] = Field(None, min_length=1)
    visual_prose: str | SkipJsonSchema[None] = Field(None, min_length=1)
    actions: list[str] | SkipJsonSchema[None] = Field(None, min_length=1)
    format_and_look: str | SkipJsonSchema[None] = Field(None, min_length=1)
    lenses_and_filtration: str | SkipJsonSchema[None] = Field(None, min_length=1)
    lighting_and_atmosphere: str | SkipJsonSchema[None] = Field(None, min_length=1)
    grade_and_palette: str | SkipJsonSchema[None] = Field(None, min_length=1)
    camera_movement: str | SkipJsonSchema[None] = Field(None, min_length=1)
    transition: str | SkipJsonSchema[None] = Field(None, min_length=1)
    allowed_effects: list[str] | SkipJsonSchema[None] = None
    blocking_map: BlockingMap | SkipJsonSchema[None] = None
    segments: list[ScenePromptSegment] | SkipJsonSchema[None] = None
    reference_only_types: list[Literal['人物', '场景', '物品']] | SkipJsonSchema[None] = Field(None, max_length=3)

    @model_validator(mode='before')
    @classmethod
    def reject_explicit_null(cls, values):
        if isinstance(values, dict):
            if any(value is None for value in values.values()):
                raise ValueError(localized_message('未修改的字段请省略，不接受 null 字段'))
            from schemas.scene_normalization import coerce_string_list
            coerced = dict(values)
            for key, split_semi, drop_empty in (
                ('effect_restrictions', True, True),
                ('allowed_effects', True, True),
                ('actions', False, False),
            ):
                if key in coerced and isinstance(coerced[key], str):
                    coerced[key] = coerce_string_list(
                        coerced[key],
                        split_semicolons=split_semi,
                        drop_placeholders=drop_empty,
                    )
            return coerced
        return values

    @model_validator(mode="after")
    def require_actual_changes(self):
        if not self.model_fields_set or any(getattr(self, name) is None for name in self.model_fields_set):
            raise ValueError(localized_message('至少提供一项非空的 Prompt 修改，不接受 null 字段'))
        return self


class StoryboardPromptEdit(PromptEditInput):
    scene_id: int = Field(gt=0)
    changes: StoryboardVisualChanges | None = None
    legacy_prompt: str | None = Field(None, min_length=1)

    @model_validator(mode="after")
    def select_one_mode(self):
        if (self.changes is None) == (self.legacy_prompt is None):
            raise ValueError(localized_message('结构化修改和历史纯文本修改必须且只能选择一种'))
        return self

from schemas.agent_workflow import ProductionIntent
AgentRunRequest.model_rebuild()
