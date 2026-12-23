"""Expose the existing validated business tools to Deep Agents without duplicating writers."""

import asyncio
from copy import deepcopy
from typing import Annotated, Literal

from langchain_core.tools import StructuredTool, ToolException
from langchain_core.callbacks.manager import adispatch_custom_event
from services.creation_agent.skill_stream import skill_event_sink
from langchain.tools import ToolRuntime
from pydantic import Field, ValidationError
from pydantic_ai import ModelRetry, RunContext, Tool
from pydantic_ai.usage import RunUsage
from prompts.deep_agent import LIST_AVAILABLE_SKILLS_DESCRIPTION
from schemas.creation_agent import CreationConstraintProposal
from schemas.creation_objects import CreationChangeSet
from services.creation_agent.memory import creation_memory

from services.creation_agent import runtime


async def remember_creation_constraints(ctx: RunContext, constraints: list[CreationConstraintProposal]) -> dict:
    """保存用户本轮明确提出的长期创作要求；来源必须逐字引用本轮用户原话。"""
    await ctx.deps.changes.authorize()
    saved = await creation_memory.save(ctx.deps.source_message, constraints)
    ctx.model.message.usage['remembered_rules'] = [{'content': rule.content, 'scope': rule.scope} for rule in saved]
    await ctx.model.message.save(update_fields=['usage'])
    return {'status': 'saved', 'rules': [{'id': rule.id, 'content': rule.content, 'scope': rule.scope} for rule in saved]}


async def link_scene_references(ctx: RunContext, scene_id: Annotated[int, Field(gt=0)],
                                asset_ids: Annotated[list[int], Field(max_length=30)],
                                variant_ids: Annotated[list[int], Field(max_length=30)],
                                prompt: Annotated[str | None, Field(min_length=1, max_length=32000)] = None) -> dict:
    """引用已登记设定及其形态，不新建卡片；先读取目标分镜。历史手工提示词需同时提交保留原意的完整 prompt。"""
    fields = {'assets': asset_ids, 'variant_refs': variant_ids}
    if prompt is not None:
        fields['prompt'] = prompt
    changes = CreationChangeSet.model_validate({'operations': [{
        'operation': 'update_scene', 'scene_id': scene_id, 'fields': fields,
    }]})
    return runtime.change_receipt(await ctx.deps.changes.apply(changes, tool_call_id=ctx.tool_call_id or ''))


async def read_episode_script(ctx: RunContext, chapter_id: Annotated[int, Field(gt=0)], page: Annotated[int, Field(ge=1)] = 1) -> dict:
    """读取本作品导演剧本正文与当前版本；长正文按页读取。"""
    return await ctx.deps.changes.read_episode_script(chapter_id, page)


async def read_story_memory(ctx: RunContext, chapter_id: Annotated[int | None, Field(gt=0)] = None,
    query: Annotated[str | None, Field(max_length=100)] = None, page: Annotated[int, Field(ge=1)] = 1) -> dict:
    """分页读取本作品已确认的故事记忆；按章节隔离世界和时序，可查询人物或规则。"""
    from fastapi import HTTPException
    from services.story_memory.context import story_context
    service = ctx.deps.changes or ctx.deps.service
    if service.authorization_check:
        await service.authorization_check()
    if chapter_id is None and ctx.deps.changes:
        chapter_id = ctx.deps.changes.request.chapter_id
    try:
        context = await story_context(service.novel_id, chapter_id)
    except HTTPException as error:
        if error.status_code != 409:
            raise ValueError(str(error.detail)) from None
        return {'enabled': True, 'state': 'needs_review', 'message': str(error.detail)}
    records = context.get('facts', [])
    if query:
        records = [fact for fact in records if query.casefold() in (
            fact['subject']['name'] + ' '.join(fact['subject']['aliases']) + fact['content']).casefold()]
    start = (page - 1) * 10
    return {**context, 'facts': records[start:start + 10], 'fact_count': len(records),
        'next_page': page + 1 if start + 10 < len(records) else None}


async def revise_episode_script(ctx: RunContext, chapter_id: Annotated[int, Field(gt=0)],
    content: Annotated[str, Field(min_length=1, max_length=128000)], name: Annotated[str | None, Field(min_length=1, max_length=255)] = None) -> dict:
    """保存本轮授权集的完整导演稿；先读完正文，校验并发修改，记录差异并支持撤销，不改集号。"""
    return runtime.change_receipt(await ctx.deps.changes.revise_episode_script(chapter_id, content, name, ctx.tool_call_id))


def _skill_entry_path(task: str, entry: dict) -> str:
    if entry.get('builtin'):
        if task == 'storyboard' and entry.get('id') == -1:
            return '/skills/novelvids-storyboard-v15/SKILL.md'
        if task == 'video' and entry.get('id', 0) < 0:
            return f"/skills/video-preset-{abs(int(entry['id']))}/SKILL.md"
        return f'/skills/novelvids-{task}/SKILL.md'
    return f"/skills/user-skill-{entry['id']}/SKILL.md"


async def list_available_skills(
    ctx: RunContext,
    task: Literal['storyboard', 'screenplay', 'assets', 'story', 'image', 'video'] | None = None,
    skill_id: int | None = None,
) -> dict:
    from config import settings
    from controllers.config import ai_model_config_controller
    from fastapi import HTTPException
    from models.novel import Novel
    from services import user_skills
    from services.creation_agent.skill_execution import current_execution
    from services.creation_agent.video_optimizer import optimizer_skill_for_config
    from utils.enums import AiTaskTypeEnum

    service = ctx.deps.changes or ctx.deps.service
    if service and getattr(service, 'authorization_check', None):
        await service.authorization_check()
    execution = current_execution.get()
    params = execution.params if execution else {}
    user_id = params.get('user_id') or 0
    team_id = params.get('team_id') if settings.AUTH_ENABLED else None
    novel_id = getattr(service, 'novel_id', None) or params.get('novel_id')

    current_video_model = None
    if novel_id:
        novel = await Novel.get_or_none(id=novel_id)
        video_cfg = None
        if novel and novel.video_model_config_id:
            try:
                video_cfg = await ai_model_config_controller.get_active(
                    AiTaskTypeEnum.video.value, novel.video_model_config_id, team_id=team_id
                )
            except HTTPException:
                video_cfg = None
        if video_cfg is None:
            video_cfg = await ai_model_config_controller.find_active_default(AiTaskTypeEnum.video.value, team_id=team_id)
        if video_cfg is not None:
            current_video_model = {
                'id': video_cfg.id,
                'name': video_cfg.name,
                'model': video_cfg.model,
                'video_model_type': video_cfg.video_model_type,
                'optimizer_skill': optimizer_skill_for_config(video_cfg),
            }

    if skill_id is not None:
        target_task = task or 'storyboard'
        try:
            detail = await user_skills.detail_skill(user_id, target_task, skill_id)
        except HTTPException as error:
            raise ValueError(str(error.detail)) from None
        return {
            'skill': {
                **{
                    key: detail[key]
                    for key in ('id', 'task', 'name', 'description', 'builtin', 'is_active', 'version_label', 'rendering_profile', 'instructions', 'references')
                    if key in detail
                },
                'entry_path': _skill_entry_path(target_task, detail),
            },
            'current_video_model': current_video_model,
        }

    tasks = (task,) if task else ('storyboard', 'screenplay', 'assets', 'story', 'image', 'video')
    summaries = {}
    for item_task in tasks:
        listing = await user_skills.list_skills(user_id, item_task)
        summaries[item_task] = {
            'default_skill_id': listing['default_skill_id'],
            'items': [
                {
                    **{
                        key: entry[key]
                        for key in ('id', 'name', 'description', 'builtin', 'is_active', 'version_label', 'rendering_profile')
                        if key in entry
                    },
                    'entry_path': _skill_entry_path(item_task, entry),
                }
                for entry in listing['items']
                if entry.get('is_active', True)
            ],
        }
    return {'skills': summaries, 'current_video_model': current_video_model}


list_available_skills.__doc__ = LIST_AVAILABLE_SKILLS_DESCRIPTION


def _compact_tool_schema(schema: dict, *, is_batch: bool = False) -> dict:
    """Trim redundant JSON Schema metadata and unused 2D map definitions from wire tool schemas."""
    compacted = deepcopy(schema)
    if is_batch:
        drop_defs = {'BlockingMap', 'SceneLayout', 'PlanAsset', 'PlanCamera', 'PlanFeature', 'PlanPoint'}
        for name in list(compacted.get('$defs', {})):
            if name in drop_defs:
                compacted['$defs'].pop(name, None)
                continue
            defn = compacted['$defs'][name]
            props = defn.get('properties', {})
            for unused in ('blocking_map', 'duration_split_part', 'source_scene_number', 'visible_asset_names'):
                props.pop(unused, None)
            if name == 'SoraScenePromptConfig':
                for header_dup in ('prompt', 'sequence', 'description', 'duration'):
                    props.pop(header_dup, None)
                if 'required' in defn:
                    defn['required'] = [req for req in defn['required'] if req in props]
    noisy_keys = {'title', 'minLength', 'maxLength', 'minItems', 'maxItems', 'exclusiveMinimum', 'discriminator', 'pattern'}
    if is_batch:
        noisy_keys = noisy_keys | {'description'}

    def simplify(node):
        if isinstance(node, dict):
            for key in noisy_keys:
                node.pop(key, None)
            if node.get('default') is None or node.get('default') == []:
                node.pop('default', None)
            any_of = node.get('anyOf')
            if isinstance(any_of, list):
                non_null = [item for item in any_of if item != {'type': 'null'}]
                if len(non_null) == 1 and isinstance(non_null[0], dict):
                    node.pop('anyOf')
                    node.update(non_null[0])
                elif len(non_null) < len(any_of):
                    node['anyOf'] = non_null
            for child in list(node.values()):
                simplify(child)
        elif isinstance(node, list):
            for item in node:
                simplify(item)

    simplify(compacted)
    return compacted


async def business_tools(deps, model, before_request):
    names = (
        'get_creation_context', 'query_creation_objects', 'get_creation_prompt_rules',
        'read_creation_objects', 'read_creation_history', 'list_available_skills',
        'apply_creation_changes', 'patch_creation_prompts',
        'create_creation_setting', 'undo_creation_change', 'link_scene_references', 'read_episode_script', 'revise_episode_script',
        'read_storyboard_sheet', 'edit_storyboard_sheet', 'modify_creation_image', 'read_story_memory',
        'revise_creation_object', 'get_production_context', 'submit_production', 'remember_creation_constraints',
    ) if deps.changes else ('get_creation_context', 'read_story_memory', 'list_available_skills', 'update_image_prompt', 'update_storyboard_prompt')
    if deps.changes and deps.changes.request.write_scope == 'read_only':
        names = tuple(name for name in names if name in {'get_creation_context', 'query_creation_objects',
            'get_creation_prompt_rules', 'read_creation_objects', 'read_creation_history', 'list_available_skills',
            'get_production_context', 'read_episode_script', 'read_storyboard_sheet', 'read_story_memory'})
    local = {
        'remember_creation_constraints': remember_creation_constraints,
        'link_scene_references': link_scene_references,
        'read_episode_script': read_episode_script,
        'revise_episode_script': revise_episode_script,
        'read_story_memory': read_story_memory,
        'list_available_skills': list_available_skills,
    }
    native = {name: Tool(local[name] if name in local else getattr(runtime, name)) for name in names}
    context = RunContext(deps=deps, model=model, usage=RunUsage())
    definitions = await runtime.prepare_creation_tools(context, [tool.tool_def for tool in native.values()])
    lock = asyncio.Lock()

    def expose(definition):
        original = native[definition.name]

        async def invoke(runtime: ToolRuntime, **arguments):
            async with lock:
                await before_request()
                context = RunContext(deps=deps, model=model, usage=RunUsage(),
                    tool_call_id=runtime.tool_call_id, tool_name=definition.name)
                active = True

                async def forward(event):
                    if active:
                        await adispatch_custom_event('creation_agent_activity', event, config=runtime.config)

                token = skill_event_sink.set(forward)
                try:
                    parsed = original.function_schema.validator.validate_python(arguments)
                    return await original.function_schema.call(parsed, context)
                except ValidationError as error:
                    raise ToolException(str(error.errors(include_input=False))) from None
                except (ModelRetry, ValueError) as error:
                    raise ToolException(str(error)) from None
                finally:
                    active = False
                    skill_event_sink.reset(token)

        raw_schema = (
            original.tool_def.parameters_json_schema
            if definition.name == 'apply_creation_changes'
            else definition.parameters_json_schema
        )
        args_schema = _compact_tool_schema(raw_schema, is_batch=definition.name == 'apply_creation_changes')
        return StructuredTool(name=definition.name, description=definition.description or definition.name,
            coroutine=invoke, args_schema=args_schema, handle_tool_error=True)

    return [expose(definition) for definition in definitions]
