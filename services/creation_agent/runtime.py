"""Pydantic AI runtime; the framework owns the tool loop and AG-UI encoding."""

from utils.messages import localized_message

from dataclasses import dataclass, field, replace
from collections.abc import AsyncIterator, Sequence, Callable, Awaitable
from typing import Annotated, Literal
from copy import deepcopy
import re

from ag_ui.core import BaseEvent, RunAgentInput, UserMessage
from pydantic import Field
from pydantic.json_schema import SkipJsonSchema
from pydantic_ai import Agent, ModelRetry, RunContext
from pydantic_ai.messages import ModelMessage
from pydantic_ai.models import Model
from pydantic_ai.ui.ag_ui import AGUIAdapter
from pydantic_ai.usage import UsageLimits
from pydantic_ai.agent import AgentRunResult
from pydantic_ai.settings import ModelSettings

from prompts.creation_agent import render_creation_instructions, render_creation_request, render_turn_limited_notice
from services.language import task_language
from schemas.creation_agent import AgentConfiguration, ImagePromptEdit, StoryboardPromptEdit, CreationReply, AgentTarget
from schemas.creation_objects import CreationObjectQuery, CreationChangeSet, CreationPromptPatch
from models.chapter import Chapter
from models.creation_agent import AgentMessage, PromptChange
from services.creation_agent.tools import PromptEditService
from services.creation_agent.changes import CreationChanges
from services.creation_agent.history import compact_retry_history
from services.creation_objects import CreationNameConflict


@dataclass
class CreationAgentDeps:
    service: PromptEditService
    context: dict
    source_message: AgentMessage | None = None
    context_loader: Callable[[int | None], Awaitable[dict]] | None = None
    observed_versions: dict[tuple[str, int], str] = field(default_factory=dict)
    changes: CreationChanges | None = None
    limits: AgentConfiguration = field(default_factory=AgentConfiguration)
    tools_enabled: bool = False
    enabled_capabilities: set[str] = field(default_factory=set)
    read_cache: dict = field(default_factory=dict)
    creation_rules_seen: dict[int, list[dict]] = field(default_factory=dict)
    attachment_store: object = None
    turn_limited: bool = False


def final_reply_due(ctx: RunContext[CreationAgentDeps]) -> bool:
    if ctx.deps.changes is None:
        return False
    # Only main-loop requests count; history summarization shares the model
    # wrapper but must not bring the final reply forward by one request.
    count = getattr(ctx.model, 'main_requests', None)
    if not isinstance(count, int):
        calls = getattr(ctx.model, 'calls', None)
        count = len(calls) if isinstance(calls, list) else ctx.usage.requests
    limit = getattr(ctx.model, 'request_limit', None) or ctx.deps.limits.request_limit
    return limit is not None and count >= limit - 1


def _referenced_definitions(schema: dict) -> set[str]:
    references: set[str] = set()

    def walk(value):
        if isinstance(value, dict):
            reference = value.get('$ref')
            if isinstance(reference, str) and reference.startswith('#/$defs/'):
                references.add(reference.rsplit('/', 1)[-1])
            for child in value.values():
                walk(child)
        elif isinstance(value, list):
            for child in value:
                walk(child)

    walk({key: value for key, value in schema.items() if key != '$defs'})
    definitions = schema.get('$defs', {})
    pending = list(references)
    while pending:
        name = pending.pop()
        before = set(references)
        walk(definitions.get(name, {}))
        pending.extend(references - before)
    return references


def _narrow_change_schema(schema: dict, capabilities: set[str]) -> dict:
    """Expose only operation variants authorized for this run step."""
    schema = deepcopy(schema)
    items = schema['properties']['operations']['items']
    variants = []
    mapping = {}
    create_setting = bool(capabilities.intersection({'create', 'create_setting'}))
    create_scene = bool(capabilities.intersection({'create', 'create_scene'}))
    update_setting = bool(capabilities.intersection({'update', 'update_setting'}))
    update_scene = bool(capabilities.intersection({'update', 'update_scene'}))
    if create_setting:
        setting = {
            'discriminator': {
                'mapping': {
                    'asset': '#/$defs/CreateAssetSetting',
                    'variant': '#/$defs/CreateVariantSetting',
                },
                'propertyName': 'kind',
            },
            'oneOf': [
                {'$ref': '#/$defs/CreateAssetSetting'},
                {'$ref': '#/$defs/CreateVariantSetting'},
            ],
        }
        variants.append(setting)
        mapping['create_setting'] = setting
    if create_scene:
        variants.append({'$ref': '#/$defs/CreateScene'})
        mapping['create_scene'] = '#/$defs/CreateScene'
    if update_setting:
        variants.append({'$ref': '#/$defs/UpdateSetting'})
        mapping['update_setting'] = '#/$defs/UpdateSetting'
    if update_scene:
        variants.append({'$ref': '#/$defs/UpdateScene'})
        mapping['update_scene'] = '#/$defs/UpdateScene'
    if 'delete' in capabilities:
        variants.append({'$ref': '#/$defs/DeleteObject'})
        mapping['delete'] = '#/$defs/DeleteObject'
    items['oneOf'] = variants
    items['discriminator']['mapping'] = mapping
    required = _referenced_definitions(schema)
    schema['$defs'] = {name: value for name, value in schema.get('$defs', {}).items() if name in required}
    return schema


DEFAULT_WRITE_CAPABILITIES = frozenset({'query', 'read', 'create', 'update', 'undo'})


def default_write_capabilities(changes) -> set[str]:
    """Capabilities an authorized run may use without declaring them first.

    Declaring capabilities only narrowed the batch tool's schema; authorization
    itself comes from the frozen write scope, per-object checks and the
    read-before-write rule. Deletion stays declaration-gated because it is
    destructive and the skill requires an explicit user request for it.
    """
    if changes is None or changes.request.write_scope == 'read_only':
        return set()
    return set(DEFAULT_WRITE_CAPABILITIES)


async def prepare_creation_tools(ctx: RunContext[CreationAgentDeps], definitions):
    if final_reply_due(ctx):
        ctx.deps.turn_limited = True
        return []
    legacy = {'update_image_prompt', 'update_storyboard_prompt'}
    current = {'query_creation_objects', 'read_creation_objects', 'apply_creation_changes', 'undo_creation_change'}
    # Historical selected-prompt runners remain replayable. Each live run sees
    # exactly one set of writers, never two competing business contracts.
    omitted = legacy if ctx.deps.changes else current | {'read_creation_history', 'patch_creation_prompts', 'create_creation_setting', 'get_creation_prompt_rules', 'revise_creation_object', 'read_storyboard_sheet', 'edit_storyboard_sheet', 'modify_creation_image'}
    capabilities = (
        {'query', 'read', 'create', 'update', 'delete', 'undo'}
        if ctx.deps.tools_enabled
        else ctx.deps.enabled_capabilities | default_write_capabilities(ctx.deps.changes)
    )
    if ctx.deps.changes:
        if not capabilities:
            omitted |= current - {'query_creation_objects', 'read_creation_objects'}
        else:
            if not capabilities.intersection({
                'create', 'create_setting', 'create_scene',
                'update', 'update_setting', 'update_scene', 'delete',
            }):
                omitted.add('apply_creation_changes')
            if 'undo' not in capabilities:
                omitted.add('undo_creation_change')
    from services.creation_agent.skill_execution import current_execution
    if current_execution.get() is None:
        omitted.update({'read_skill', 'submit_production', 'get_production_context', 'revise_creation_object', 'read_storyboard_sheet', 'edit_storyboard_sheet', 'modify_creation_image'})
    if not ctx.deps.changes or getattr(getattr(ctx.deps.changes, 'request', None), 'write_scope', 'read_only') == 'read_only':
        omitted.update({'submit_production', 'revise_creation_object', 'edit_storyboard_sheet', 'modify_creation_image'})
    prepared = [definition for definition in definitions if definition.name not in omitted]
    if ctx.deps.changes:
        for index, definition in enumerate(prepared):
            if definition.name == 'read_creation_objects':
                schema = deepcopy(definition.parameters_json_schema)
                schema['properties']['targets']['maxItems'] = ctx.deps.changes.max_batch_size
                prepared[index] = replace(definition, parameters_json_schema=schema)
    if ctx.deps.changes and capabilities.intersection({
        'create', 'create_setting', 'create_scene',
        'update', 'update_setting', 'update_scene', 'delete',
    }):
        prepared = [
            replace(
                definition,
                parameters_json_schema=_narrow_change_schema(
                    definition.parameters_json_schema,
                    capabilities,
                ),
            ) if definition.name == 'apply_creation_changes' else definition
            for definition in prepared
        ]
    return prepared


def creation_instructions(ctx: RunContext[CreationAgentDeps]):
    from services.creation_agent.skill_execution import current_execution
    from prompts.skill_pack import instructions
    execution = current_execution.get()
    if execution:
        rendered = instructions(execution.snapshot, execution.language, 'editing') + '\n' + str({'authorized_production': [item.model_dump(mode='json') for item in ctx.deps.changes.request.production_intents] if ctx.deps.changes else []})
        if final_reply_due(ctx):
            rendered += '\n' + render_turn_limited_notice()
        return rendered
    return render_creation_instructions(language=task_language.get() or "zh", crud=bool(ctx.deps.changes), turn_limited=final_reply_due(ctx))


async def process_working_history(ctx: RunContext[CreationAgentDeps], messages: list[ModelMessage]):
    budget = getattr(ctx.model, 'budget', None)
    return budget.restore_projection(compact_retry_history(messages)) if budget else compact_retry_history(messages)


creation_agent = Agent(
    deps_type=CreationAgentDeps,
    instructions=creation_instructions,
    prepare_tools=prepare_creation_tools,
    name="creation_assistant",
    output_type=[str, CreationReply],
    retries=2,
    history_processors=[process_working_history],
)

_TECHNICAL_REPLY_REFERENCE = re.compile(
    # Only schema field names and explicit id labels are internal. A user-visible
    # noun followed by a number ("场景 2", "Scene 2") is ordinary wording.
    r"(?i)(?:\b(?:scene_id|asset_id|asset_type|target_id|change_id|chapter_id|variant_refs|variant_bindings|client_ref)\b"
    r"|\bid\s*[:#：]?\s*\d+\b)"
)


@creation_agent.output_validator
async def validate_creative_memory(ctx: RunContext[CreationAgentDeps], output: str | CreationReply):
    message = output.message if isinstance(output, CreationReply) else output
    if _TECHNICAL_REPLY_REFERENCE.search(message) and not final_reply_due(ctx):
        raise ModelRetry(localized_message('最终回复请使用用户可见的对象名称和任务指定语言的人物、场景、道具等类别，不展示内部ID或字段名'))
    if isinstance(output, CreationReply) and output.constraints:
        from services.creation_agent.memory import creation_memory
        if ctx.deps.source_message is None:
            raise ModelRetry(localized_message('当前运行没有可验证的用户消息来源，不能保存长期约束'))
        try:
            await creation_memory.validate(ctx.deps.source_message, output.constraints)
        except ValueError as exc:
            raise ModelRetry(str(exc)) from None
    return output


@creation_agent.tool
async def get_creation_context(ctx: RunContext[CreationAgentDeps], chapter_offset: Annotated[int | None, Field(ge=0)] = None,
                               changes_page: Annotated[int, Field(ge=1)] = 1,
                               include_targets: bool = True, include_catalog: bool = False,
                               include_chapter: bool = False, include_project: bool = False,
                               include_changes: bool = False,
                               include_creation_rules: bool = False,
                               capabilities: list[Literal[
                                   'query', 'read', 'create_setting', 'create_scene',
                                   'update_setting', 'update_scene', 'delete', 'undo',
                               ]] | None = None) -> dict:
    """读取当前上下文与约束；chapter_offset 读取正文片段，changes_page 翻页查本会话实际操作记录。"""
    if ctx.deps.context_loader:
        has_chapter = (
            bool(ctx.deps.changes.request.chapter_id)
            if ctx.deps.changes
            else bool(ctx.deps.context.get('chapter'))
        )
        offset_to_load = (
            chapter_offset
            if chapter_offset is not None
            else (0 if include_chapter and has_chapter else None)
        )
        try:
            ctx.deps.context = await ctx.deps.context_loader(offset_to_load)
        except ValueError as exc:
            raise ModelRetry(str(exc)) from None
    if ctx.deps.changes:
        service = ctx.deps.changes
        await service.authorize()
        ctx.deps.enabled_capabilities.update(capabilities or [])
        active_refs = service.request.targets or list(getattr(service.request, 'focus_targets', ()))[:service.max_batch_size]
        targets = project_read_items(
            ctx,
            await service.read(active_refs, use_cache=True),
        ) if include_targets and active_refs else []
        prospective = (
            await service.read_creation_context(service.request.chapter_id)
            if include_creation_rules and service.request.chapter_id
            else {}
        )
        if include_creation_rules and service.request.chapter_id:
            ctx.deps.creation_rules_seen[service.request.chapter_id] = deepcopy(prospective['constraints_for_new_objects'])
        context = dict(ctx.deps.context)
        context.pop('selected_objects', None)
        context.pop('focused_objects', None)
        context.pop('creation_contexts', None)
        if include_project:
            from models.novel import Novel
            project = await Novel.get(id=service.novel_id)
            offset = chapter_offset or 0
            length = ctx.deps.limits.context_page_characters
            context['project_details'] = {key: {'text': (value or '')[offset:offset + length],
                'next_offset': offset + length if offset + length < len(value or '') else None}
                for key, value in [('outline', project.story_outline), ('setting', project.project_setting)]}
        selected = []
        for ref in service.request.targets:
            obj = await service.creative_target(ref.kind, ref.id)
            from services.creation_agent.object_state import object_label
            selected.append({**ref.model_dump(), 'name': await object_label(obj)})
        focused = []
        for ref in getattr(service.request, 'focus_targets', ()):
            obj = await service.creative_target(ref.kind, ref.id)
            from services.creation_agent.object_state import object_label
            focused.append({**ref.model_dump(), 'name': await object_label(obj)})
        return {'context': context, 'selected_targets': selected,
                **({'focused_targets': focused} if focused else {}),
                'targets': targets,
                'write_scope': service.request.write_scope,
                'catalog': (
                    await service.catalog.search(
                        CreationObjectQuery(scope='chapter' if service.request.chapter_id else 'project')
                    )
                    if include_catalog
                    else None
                ),
                'recent_changes': await service.recent_changes(ctx.deps.source_message, changes_page) if include_changes or changes_page > 1 else None,
                **prospective}
    targets = await ctx.deps.service.read_targets(for_model=True)
    ctx.deps.observed_versions = {
        (target["kind"], target["id"]): target["version"] for target in targets
    }
    model_targets = []
    for target in targets:
        item = dict(target)
        item.pop("version", None)
        model_targets.append(item)
    return {"context": ctx.deps.context, "targets": model_targets}


def _inject_observed_versions(ctx: RunContext[CreationAgentDeps], edits):
    versioned = []
    for edit in edits:
        key = (("scene", edit.scene_id) if isinstance(edit, StoryboardPromptEdit)
               else (edit.target_kind, edit.target_id))
        version = ctx.deps.observed_versions.get(key)
        if version is None:
            raise ModelRetry(localized_message('写入前请先调用 get_creation_context 读取当前目标'))
        versioned.append(edit.model_copy(update={"expected_version": version}))
    return versioned


def _remember_saved_versions(deps: CreationAgentDeps, result: PromptChange) -> None:
    for item in result.changes:
        deps.observed_versions[(item["kind"], item["target_id"])] = item["after_version"]


@creation_agent.tool
async def update_image_prompt(ctx: RunContext[CreationAgentDeps], edits: list[ImagePromptEdit]) -> dict:
    """修改已授权资产或已有形态的图片 Prompt，保持其他字段和素材绑定。"""
    try:
        result = await ctx.deps.service.update_image_prompt(
            _inject_observed_versions(ctx, edits), tool_call_id=ctx.tool_call_id or ""
        )
    except ValueError as exc:
        raise ModelRetry(str(exc)) from None
    _remember_saved_versions(ctx.deps, result)
    return change_receipt(result)


@creation_agent.tool
async def update_storyboard_prompt(ctx: RunContext[CreationAgentDeps], edits: list[StoryboardPromptEdit]) -> dict:
    """修改已授权分镜的 Prompt；程序完成局部编号、引用展开和一致性保存。"""
    try:
        result = await ctx.deps.service.update_storyboard_prompt(
            _inject_observed_versions(ctx, edits), tool_call_id=ctx.tool_call_id or ""
        )
    except ValueError as exc:
        raise ModelRetry(str(exc)) from None
    _remember_saved_versions(ctx.deps, result)
    return change_receipt(result)


def change_receipt(change: PromptChange) -> dict:
    # Full snapshots remain in PromptChange for the UI/undo API. Echoing them
    # into the model duplicates long prompts and can prevent the final reply.
    return {'status': 'reverted' if change.reverted_at else 'saved', 'change_id': change.id,
            'changes': [{key: value for key, value in item.items()
                         if key in {'kind', 'target_id', 'asset_id', 'operation', 'target_label', 'chapter_id'}} for item in change.changes]}


def crud_service(ctx: RunContext[CreationAgentDeps]) -> CreationChanges:
    if ctx.deps.changes is None:
        raise ModelRetry(localized_message('当前运行不支持对象管理'))
    return ctx.deps.changes


@creation_agent.tool
async def query_creation_objects(ctx: RunContext[CreationAgentDeps], query: CreationObjectQuery,
                                 references_of: AgentTarget | None = None) -> dict:
    """查询当前项目的轻量目录；references_of 可查询对象的引用关系，不产生修改。"""
    service = crud_service(ctx)
    try:
        await service.authorize()
        if references_of:
            return await service.catalog.references(references_of.kind, references_of.id, page=query.page, page_size=query.page_size)
        return await service.catalog.search(query)
    except ValueError as exc:
        raise ModelRetry(str(exc)) from None


def project_read_items(ctx, items, fields=None, prompt_offset=0):
    service = crud_service(ctx)
    from services.creation_agent.context_budget import encode
    from services.creation_agent.tools import _digest
    generation = getattr(getattr(ctx.model, 'budget', None), 'compactions', 0)
    for item in items:
        if fields is None and item.get('edit_mode') == 'changes':
            item.pop('prompt', None)
        if fields is not None:
            for key in ('prompt', 'prompt_params', 'fields', 'references', 'entities'):
                if key not in fields:
                    item.pop(key, None)
        prompt = item.get('prompt')
        if isinstance(prompt, str):
            length = ctx.deps.limits.context_page_characters
            if prompt_offset > len(prompt):
                raise ValueError(localized_message('提示词读取位置超出范围'))
            item['prompt'] = prompt[prompt_offset:prompt_offset + length]
            item['prompt_truncated'] = prompt_offset > 0 or prompt_offset + length < len(prompt)
            item['prompt_next_offset'] = prompt_offset + length if prompt_offset + length < len(prompt) else None
            item['prompt_characters'] = len(prompt)
            target_key = (item['kind'], item['id'])
            if item['prompt_truncated']:
                service.partial_prompts.add(target_key)
            else:
                service.partial_prompts.discard(target_key)
        key = (item['kind'], item['id'], encode(fields), prompt_offset)
        digest = _digest(item)
        previous = ctx.deps.read_cache.get(key)
        if previous and previous[:2] == (digest, generation):
            item.clear()
            item.update(kind=key[0], id=key[1], unchanged=True, previous_tool_call_id=previous[2])
        else:
            ctx.deps.read_cache[key] = (digest, generation, ctx.tool_call_id)
    return items


@creation_agent.tool
async def get_creation_prompt_rules(
    ctx: RunContext[CreationAgentDeps], kind: Literal['person', 'scene', 'item', 'storyboard'],
    target: AgentTarget | None = None,
    reference_layout: Literal[
        'character_turnaround',
        'group_portrait',
        'prop_single_view',
        'scene_four_view',
        'scene_single_view',
    ] = 'character_turnaround',
) -> dict:
    """新建或整篇重写前读取对应类型的系统规范；指定 target 时同时读取实际对象，类型以对象为准。"""
    service = crud_service(ctx)
    try:
        await service.authorize()
        items = []
        if target:
            items = await service.read([target], use_cache=True)
            if target.kind == 'scene':
                kind = 'storyboard'
            else:
                obj = await service.creative_target(target.kind, target.id)
                kind, reference_layout = await service.prompt_standards.asset_kind(obj)
        return {'prompt_rules': await service.prompt_standards.contract(kind, reference_layout),
                'targets': project_read_items(ctx, items)}
    except ValueError as exc:
        raise ModelRetry(str(exc)) from None


@creation_agent.tool
async def read_creation_objects(ctx: RunContext[CreationAgentDeps], targets: list[AgentTarget],
                                chapter_id: Annotated[int | None, Field(gt=0)] = None,
                                chapter_offset: Annotated[int | None, Field(ge=0)] = None,
                                fields: list[Literal['prompt', 'prompt_params', 'fields', 'references', 'entities']] | None = None,
                                prompt_offset: Annotated[int, Field(ge=0)] = 0) -> dict:
    """读取已有对象详情和约束；空 targets 可读取指定章的正文及约束，chapter_offset 按字符分页。"""
    service = crud_service(ctx)
    try:
        prospective = await service.read_creation_context(chapter_id) if chapter_id else {}
        if chapter_id:
            ctx.deps.creation_rules_seen[chapter_id] = deepcopy(prospective['constraints_for_new_objects'])
        if chapter_id:
            prospective['chapter'] = await service.catalog.read_chapter(chapter_id, service.chapter_character_budget, chapter_offset)
        elif chapter_offset is not None:
            raise ValueError(localized_message('读取正文片段时请指定章节'))
        items = (
            await service.read(
                targets,
                use_cache=True,
                include_prompt=bool(fields and 'prompt' in fields),
            )
            if targets
            else []
        )
        items = project_read_items(ctx, items, fields, prompt_offset)
        return {'targets': items, **prospective}
    except ValueError as exc:
        raise ModelRetry(str(exc)) from None


@creation_agent.tool
async def read_creation_history(ctx: RunContext[CreationAgentDeps], query: Annotated[str, Field(max_length=200)] = '',
                                before: Annotated[int | None, Field(gt=0)] = None,
                                archive_id: Annotated[int | None, Field(gt=0)] = None,
                                message_id: Annotated[int | None, Field(gt=0)] = None,
                                offset: Annotated[int, Field(ge=0)] = 0) -> dict:
    """分页回查本会话原始对话或压缩引用；历史不替代当前对象及权限。"""
    await crud_service(ctx).authorize()
    from services.creation_agent.retrieval import read_history
    try:
        return await read_history(ctx.deps.source_message, query=query, before=before,
                                  archive_id=archive_id, message_id=message_id, offset=offset, limit=ctx.deps.limits.context_page_characters)
    except ValueError as exc:
        raise ModelRetry(str(exc)) from None


@creation_agent.tool(sequential=True)
async def revise_creation_object(ctx: RunContext[CreationAgentDeps], target: AgentTarget,
                                 instructions: Annotated[str, Field(min_length=1, max_length=4000)],
                                 skill_id: int | None = None) -> dict:
    """修改单个分镜提示词（包括局部调整或指定 skill_id 按特定分镜技能改写）或重写设定。只传对象与要求；服务端读取完整内容、生成并保存，无需先读取分镜。"""
    from services.creation_agent.skill_execution import current_execution
    from services.creation_agent.object_drafts import revise_object
    execution = current_execution.get()
    if execution is None:
        raise ModelRetry(localized_message('此历史任务没有技能快照'))
    try:
        return change_receipt(await revise_object(crud_service(ctx), execution, target, instructions, ctx.tool_call_id or '', skill_id=skill_id))
    except ValueError as error:
        if target.kind == 'scene' and skill_id is None:
            raise RuntimeError('分镜提示词修改失败：' + str(error)) from error
        raise ModelRetry(str(error)) from None


@creation_agent.tool(sequential=True)
async def patch_creation_prompts(ctx: RunContext[CreationAgentDeps], patches: list[CreationPromptPatch]) -> dict:
    """精确替换已读取设定或分镜的提示词片段；保留其余内容并返回可撤销回执。"""
    service = crud_service(ctx)
    operations = []
    for patch in patches:
        replacements = [item.model_dump() for item in patch.replacements]
        if patch.target.kind == 'scene':
            operations.append({
                'operation': 'update_scene',
                'scene_id': patch.target.id,
                'fields': {'prompt_replacements': replacements},
            })
        else:
            operations.append({
                'operation': 'update_setting',
                'target': patch.target.model_dump(),
                'fields': {'prompt_replacements': replacements},
            })
    try:
        return change_receipt(await service.apply(
            CreationChangeSet.model_validate({'operations': operations}),
            tool_call_id=ctx.tool_call_id or '',
        ))
    except ValueError as exc:
        raise ModelRetry(str(exc)) from None


@creation_agent.tool(sequential=True)
async def create_creation_setting(
    ctx: RunContext[CreationAgentDeps], name: Annotated[str, Field(min_length=1, max_length=100)],
    asset_type: Literal[1, 2, 3], description: Annotated[str, Field(min_length=1, max_length=8000)],
    prompt: Annotated[str, Field(min_length=1, max_length=32000)],
    chapter_id: Annotated[int | None, Field(gt=0)] = None,
    reference_layout: Literal[
        'character_turnaround',
        'group_portrait',
        'prop_single_view',
        'scene_four_view',
        'scene_single_view',
    ] = 'character_turnaround',
) -> dict:
    """创建人物(1)、场景(2)或道具(3)；先读取 get_creation_prompt_rules，提交符合本轮资产输出协议的完整提示词，服务端校验后原样保存。"""
    service = crud_service(ctx)
    try:
        await service.authorize()
        has_chapters = await Chapter.filter(novel_id=service.novel_id).exists()
        if chapter_id is None and service.request.chapter_id is None and service.request.write_scope == 'project' and not has_chapters:
            change_set = CreationChangeSet.model_validate({'operations': [{
                'operation': 'create_setting', 'kind': 'asset', 'client_ref': 'new_setting',
                'asset_type': asset_type, 'name': name, 'description': description,
                'prompt': prompt, 'is_global': True, 'reference_layout': reference_layout,
            }]})
            return change_receipt(await service.apply(change_set, tool_call_id=ctx.tool_call_id or ''))
        chapter = await service.scope.chapter(chapter_id)
        rules = await service.read_creation_context(chapter.id)
        # Rules must be visible to the model before it authors a new setting.
        # Empty rules need no additional model round trip.
        applicable = rules['constraints_for_new_objects']
        known = ctx.deps.creation_rules_seen.get(chapter.id)
        if applicable and applicable != known:
            ctx.deps.creation_rules_seen[chapter.id] = deepcopy(applicable)
            return {'status': 'rules_required', 'constraints_for_new_objects': applicable,
                    'message': '请按这些新增约束调整设定，再提交创建。尚未保存。'}
        change_set = CreationChangeSet.model_validate({'operations': [{
            'operation': 'create_setting', 'kind': 'asset', 'client_ref': 'new_setting',
            'asset_type': asset_type, 'name': name, 'description': description,
            'prompt': prompt, 'chapter_ids': [chapter.id], 'reference_layout': reference_layout,
        }]})
        return change_receipt(await service.apply(change_set, tool_call_id=ctx.tool_call_id or ''))
    except CreationNameConflict as exc:
        return exc.result()
    except ValueError as exc:
        raise ModelRetry(str(exc)) from None


@creation_agent.tool(sequential=True)
async def apply_creation_changes(ctx: RunContext[CreationAgentDeps], changes: CreationChangeSet) -> dict:
    """原子执行设定与分镜增删改；相关新增用 client_ref 引用；空间定位图由工作台生成；只返回已成功保存的回执。"""
    try:
        if not ctx.deps.tools_enabled:
            required = {operation.operation for operation in changes.operations}
            enabled = ctx.deps.enabled_capabilities | default_write_capabilities(ctx.deps.changes)
            allowed = all(
                operation in enabled
                or operation.startswith('create_') and 'create' in enabled
                or operation.startswith('update_') and 'update' in enabled
                for operation in required
            )
            if not allowed:
                raise ValueError(localized_message("本轮未启用所需写入能力；执行删除请先调用 get_creation_context(capabilities=['delete']) 声明删除能力"))
        return change_receipt(await crud_service(ctx).apply(changes, tool_call_id=ctx.tool_call_id or ''))
    except CreationNameConflict as exc:
        return exc.result()
    except ValueError as exc:
        raise ModelRetry(str(exc)) from None


@creation_agent.tool(sequential=True)
async def undo_creation_change(ctx: RunContext[CreationAgentDeps], change_id: Annotated[int, Field(gt=0)]) -> dict:
    """撤销本会话已保存的一组操作，不覆盖后续编辑或关联。"""
    service = crud_service(ctx)
    try:
        return change_receipt(await service.undo_for_run(change_id, ctx.deps.source_message))
    except ValueError as exc:
        raise ModelRetry(str(exc)) from None


async def stream_creation_agent(
    *, message: str, conversation_id: str, run_id: str,
    model: Model, deps: CreationAgentDeps, usage_limits: UsageLimits,
    message_history: Sequence[ModelMessage] = (),
    model_settings: ModelSettings | None = None,
    on_complete: Callable[[AgentRunResult], Awaitable[None] | AsyncIterator[BaseEvent]] | None = None,
) -> AsyncIterator[BaseEvent]:
    # Build the protocol envelope on the server: never accept client tools or system messages.
    selection = None
    if deps.changes:
        request = deps.changes.request
        selection = {'write_scope': request.write_scope, 'chapter_id': request.chapter_id,
                     'selected_targets': [target.model_dump() for target in request.targets]}
    run_input = RunAgentInput(
        thread_id=conversation_id, run_id=run_id,
        messages=[UserMessage(id=f"{run_id}:user", content=render_creation_request(message, selection,
            deps.context if deps.changes and 'creation_contexts' in deps.context else None))],
        tools=[], context=[], state={}, forwarded_props={},
    )
    adapter = AGUIAdapter(agent=creation_agent, run_input=run_input)
    from pydantic_ai import capture_run_messages
    from services.creation_agent.skill_execution import _audit_messages
    with capture_run_messages() as messages:
        try:
            async for event in adapter.run_stream(
                model=model, deps=deps, usage_limits=usage_limits, message_history=message_history,
                model_settings=model_settings, on_complete=on_complete,
            ):
                yield event
        finally:
            if messages and deps.source_message:
                from models.creation_agent import AgentMessage
                await AgentMessage.filter(task_id=run_id, role='assistant').update(
                    native_messages=_audit_messages(messages[len(message_history):]))


@creation_agent.tool
async def read_skill(ctx: RunContext[CreationAgentDeps], name: str) -> str:
    """读取本轮固定版本技能；仅允许技能清单中的名称。"""
    from services.creation_agent.skill_execution import current_execution
    execution = current_execution.get()
    if execution is None:
        raise ModelRetry(localized_message('此历史任务没有技能快照'))
    return execution.snapshot.read(name)


@creation_agent.tool(sequential=True)
async def submit_production(ctx: RunContext[CreationAgentDeps], intent_index: int = 0) -> dict:
    """仅在用户明确要求生成时使用。服务端从本轮原话核对范围并提交真实任务。"""
    from services.creation_agent.intent_tools import submit_intent
    from services.creation_agent.authorization import resolve_production_intents
    if ctx.deps.changes is None or ctx.deps.source_message is None:
        raise ModelRetry(localized_message('此历史运行不支持生成'))
    request = ctx.deps.changes.request
    from services.creation_agent.skill_execution import current_execution
    execution = current_execution.get()
    if execution and execution.params.get('agent_runtime') != 'deepagents' and 'creation_planning' in execution.snapshot.contents and not request.production_intents:
        from services.creation_agent.plans import CreationPlanner, plan_proposal
        try:
            plan = await CreationPlanner(execution, ctx.deps.source_message).prepare(request)
        except ValueError as error:
            raise ModelRetry(str(error)) from None
        if plan is not None:
            return {'status': 'confirmation_required', 'submitted': False,
                    'plan': await plan_proposal(execution.params['task_id'])}
    if not request.production_intents:
        request = await resolve_production_intents(request, ctx.deps.changes.novel_id, ctx.deps.source_message)
        ctx.deps.changes.request = request
    if intent_index < 0 or intent_index >= len(request.production_intents):
        proposals = (ctx.deps.source_message.run_input or {}).get('production_proposals') or []
        if not proposals:
            return {
                'status': 'no_valid_targets',
                'submitted': False,
                'message': localized_message(
                    '当前范围内没有可提交生成的目标（若该集尚未拆分分镜镜头，生成视频前须先创建分镜；或请核对目标对象与写入范围）。'
                ),
            }
        return {'status': 'confirmation_required', 'submitted': False}
    receipt = await submit_intent(request.production_intents[intent_index], request=request, novel_id=ctx.deps.changes.novel_id)
    return {**receipt, "intent_index": intent_index, "intent_count": len(request.production_intents)}


@creation_agent.tool
async def read_story_memory(ctx: RunContext[CreationAgentDeps],
    chapter_id: Annotated[int | None, Field(gt=0)] = None,
    query: Annotated[str | None, Field(max_length=100)] = None,
    page: Annotated[int, Field(ge=1)] = 1) -> dict:
    """分页读取已确认的世界观、人物与前情；不写入或批准候选记忆。"""
    from services.creation_agent.deep_tools import read_story_memory as read
    return await read(ctx, chapter_id, query, page)


@creation_agent.tool
async def get_production_context(ctx: RunContext[CreationAgentDeps]) -> dict:
    """读取当前可用媒体模型能力、单价配置及本轮生产任务的真实状态，不触发生成。"""
    from fastapi import HTTPException
    from models.novel import Novel
    from services.creation_agent.skill_execution import current_execution
    from services.creation_agent.receipts import production_receipts
    from services.model_resolution import resolve_scope_configs
    from services.video.capabilities import capabilities_for_config as video_capabilities
    from services.image_generation.capabilities import capabilities_for_config as image_capabilities
    from config import settings

    execution = current_execution.get()
    if execution is None:
        raise ModelRetry(localized_message('此历史运行不支持生产工具'))
    await execution.before_request()
    team_id = execution.params.get('team_id') if settings.AUTH_ENABLED else None
    novel = await Novel.get_or_none(id=execution.params['novel_id'])
    models = []
    for task_type, kind in ((2, 'image'), (4, 'video')):
        for item in await resolve_scope_configs(task_type, team_id):
            try:
                capabilities = (image_capabilities(item) if kind == 'image'
                    else video_capabilities(item))
            except (HTTPException, ValueError, KeyError):
                continue
            cap_dict = capabilities.public_dict()
            cap_dict.pop('sizes', None)
            if not cap_dict.get('frame_counts'):
                for gif_key in ('frame_counts', 'default_frame_count', 'frame_duration_ms_min', 'frame_duration_ms_max', 'frame_duration_ms_step', 'default_frame_duration_ms'):
                    cap_dict.pop(gif_key, None)
            if not cap_dict.get('clarities_by_format'):
                cap_dict.pop('clarities_by_format', None)
            entry = {
                'id': item.id,
                'name': item.name,
                'model': item.model,
                'kind': kind,
                'is_default': bool(getattr(item, 'is_default', False)),
                'capabilities': cap_dict,
            }
            pricing = getattr(item, 'pricing', None) or getattr(item, 'platform_pricing', None)
            if pricing:
                entry['pricing'] = pricing
            models.append(entry)
    from models.remake_source import RemakeSource
    sources = await RemakeSource.filter(novel_id=execution.params['novel_id']).values('id', 'chapter_id', 'episode_number', 'media_status')
    return {
        'models': models,
        'project_video_model_config_id': novel.video_model_config_id if novel else None,
        'project_aspect_ratio': novel.aspect_ratio if novel else None,
        'project_resolution': novel.resolution if novel else None,
        'remake_sources': sources,
        'tasks': await production_receipts(execution.params['task_id']),
    }


@creation_agent.tool
async def read_storyboard_sheet(ctx: RunContext[CreationAgentDeps], scene_id: Annotated[int, Field(gt=0)]) -> dict:
    """读取指定分镜是否已有线稿和当前修订号。编辑工具自动取得原图，不要用 read_file 读取图片。"""
    from services.creation_agent.sheet_tools import scene_for
    from services.storyboard.sheet_history import sheet_history
    await scene_for(crud_service(ctx), scene_id)
    result = await sheet_history(scene_id)
    return {key: result[key] for key in ('scene_id', 'sequence', 'revision', 'task_id', 'task_status')} | {
        'has_current_image': bool(result['current_image_url']), 'history_count': len(result['items'])}


@creation_agent.tool(sequential=True)
async def edit_storyboard_sheet(ctx: RunContext[CreationAgentDeps], scene_id: Annotated[int, Field(gt=0)],
    expected_revision: Annotated[str, Field(min_length=1, max_length=128)],
    model_config_id: Annotated[int | None, Field(gt=0)] = None,
    instruction: SkipJsonSchema[str | None] = None) -> dict:
    """用户明确要求改线稿图片时使用；修改提示词文字用现有文字工具，询问或分析不生图。无需转述修改要求或读取图片文件，服务端直接使用本轮用户原话并自动附上旧线稿。不得擅自纠正用户指定的字样。以现有线稿和原提示词编辑，仅提交该分镜的图片任务；返回submitted不等于完成。省略模型时沿用原线稿模型。"""
    # Old conversations may replay this argument; user text always comes from the frozen request.
    del instruction
    from services.creation_agent.sheet_tools import edit_sheet
    try:
        return await edit_sheet(crud_service(ctx), scene_id, expected_revision, model_config_id)
    except ValueError as error:
        raise ModelRetry(str(error)) from None


@creation_agent.tool(sequential=True)
async def modify_creation_image(
    ctx: RunContext[CreationAgentDeps],
    target: AgentTarget,
    updated_prompt: Annotated[str | None, Field(min_length=1, max_length=32000)] = None,
    use_current_image_as_reference: bool = True,
    model_config_id: Annotated[int | None, Field(gt=0)] = None,
) -> dict:
    """仅当用户明确要求生成、重绘或修改角色/场景/道具/形态参考图时调用（只改设定文字而未要求出图时严禁调用）。对设定(asset/variant)如需同步修改画面设定，可传入遵循资产协议的完整 updated_prompt。服务端与视频一致复用生产授权判定：自由文本请求返回 confirmation_required（进入页面待确认生成，未实际执行，请提醒用户点击页面确认），仅已授权指令返回 submitted。"""
    from fastapi import HTTPException
    from services.creation_agent.image_edit_tools import modify_image
    try:
        return await modify_image(
            crud_service(ctx),
            target,
            updated_prompt=updated_prompt,
            use_current_image_as_reference=use_current_image_as_reference,
            model_config_id=model_config_id,
            tool_call_id=ctx.tool_call_id or '',
            source_message=ctx.deps.source_message,
        )
    except HTTPException as error:
        raise ModelRetry(str(error.detail)) from None
    except ValueError as error:
        raise ModelRetry(str(error)) from None
