"""Expose the existing validated business tools to Deep Agents without duplicating writers."""

import asyncio
from copy import deepcopy
from typing import Annotated, Literal

from fastapi import HTTPException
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
from services.creation_agent.tool_policy import is_read_only_allowed


async def remember_creation_constraints(ctx: RunContext, constraints: list[CreationConstraintProposal]) -> dict:
    """保存用户本轮明确提出的长期创作要求；来源必须逐字引用本轮用户原话。"""
    await ctx.deps.changes.authorize()
    saved = await creation_memory.save(ctx.deps.source_message, constraints)
    await ctx.deps.changes.refresh_observed_dependencies_after_own_write()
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


async def read_episode_script(
    ctx: RunContext,
    chapter_id: Annotated[int | None, Field(gt=0)] = None,
    page: Annotated[int, Field(ge=1)] = 1,
    episode_number: Annotated[int | None, Field(gt=0, le=5000)] = None,
) -> dict:
    """读取本作品导演剧本正文与当前版本（也可传 episode_number 按集号读取；均省略且未选章节时返回全部分集列表）；长正文按页读取。"""
    return await ctx.deps.changes.read_episode_script(chapter_id, page, episode_number=episode_number)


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


async def create_episode(
    ctx: RunContext,
    name: Annotated[str, Field(min_length=1, max_length=255)],
    screenplay: Annotated[str | None, Field(min_length=1, max_length=128000)] = None,
    content: Annotated[str | None, Field(max_length=128000)] = None,
    source_text: Annotated[str | None, Field(max_length=128000)] = None,
    number: Annotated[int | None, Field(gt=0, le=5000)] = None,
) -> dict:
    """在当前项目中新建一集：导演剧本传入 screenplay（未传 source_text 时 content 兼容写入剧本字段）；如需同时存入小说原文请传 source_text。空白项目(0章)写剧本或多集扩写时直接调用；省略 number 自动按最后一集+1 顺延，记录变更并支持一键撤销。"""
    change = await ctx.deps.changes.create_episode(
        name=name,
        screenplay=screenplay,
        content=content,
        source_text=source_text,
        number=number,
        tool_call_id=ctx.tool_call_id or '',
    )
    receipt = runtime.change_receipt(change)
    created_item = change.changes[0] if change.changes else {}
    return {
        **receipt,
        'created_chapter_id': created_item.get('target_id'),
        'target_label': created_item.get('target_label'),
    }


async def read_uploaded_attachment(
    ctx: RunContext,
    attachment_id: Annotated[str, Field(min_length=1, max_length=255)],
    page: Annotated[int, Field(ge=1)] = 1,
    chapter_number: Annotated[int | None, Field(gt=0, le=5000)] = None,
) -> dict:
    """分页或按章节号读取本会话中用户上传的剧本、小说或企划文档正文（支持传 attachment_id 或文件名）。"""
    service = ctx.deps.changes or ctx.deps.service
    if service and getattr(service, 'authorization_check', None):
        await service.authorization_check()
    store = getattr(ctx.deps, 'attachment_store', None)
    if store is None or not store.has_any:
        raise ValueError('当前会话没有已上传的附件')
    return store.read_document(
        attachment_id,
        page=page,
        chapter_number=chapter_number,
        page_chars=ctx.deps.limits.context_page_characters,
    )


async def import_uploaded_document(
    ctx: RunContext,
    attachment_id: Annotated[str, Field(min_length=1, max_length=255)],
    target_field: Literal['source_text', 'screenplay'] = 'source_text',
    mode: Literal['single_episode', 'split_chapters'] = 'single_episode',
    chapter_id: Annotated[int | None, Field(gt=0)] = None,
    episode_number: Annotated[int | None, Field(gt=0, le=5000)] = None,
    episode_name: Annotated[str | None, Field(min_length=1, max_length=255)] = None,
) -> dict:
    """将用户上传的文档原样导入或替换到项目分集中（支持一键撤销）：target_field='screenplay' 写入导演剧本，'source_text' 写入小说原文；mode='split_chapters' 自动按文档内『第X集/第X章』标题批量切分创建或替换多个分集，mode='single_episode' 导入或替换指定单集（传 episode_number 或 chapter_id）。"""
    change, episodes = await ctx.deps.changes.import_uploaded_document(
        attachment_id=attachment_id,
        target_field=target_field,
        mode=mode,
        chapter_id=chapter_id,
        episode_number=episode_number,
        episode_name=episode_name,
        tool_call_id=ctx.tool_call_id or '',
    )
    return {
        **runtime.change_receipt(change),
        'imported_count': len(episodes),
        'episodes': episodes,
    }


async def revise_episode_script(
    ctx: RunContext,
    chapter_id: Annotated[int | None, Field(gt=0)] = None,
    content: Annotated[str | None, Field(max_length=128000)] = None,
    name: Annotated[str | None, Field(min_length=1, max_length=255)] = None,
    episode_number: Annotated[int | None, Field(gt=0, le=5000)] = None,
    screenplay: Annotated[str | None, Field(max_length=128000)] = None,
) -> dict:
    """保存已有分集的完整导演稿（传 content 或 screenplay 均可；可传 chapter_id 或 episode_number；若已有非空正文需先通过 read_episode_script 读完所有分页，空章节或0章空白项目可直接写入），记录差异并支持撤销。"""
    resolved_text = content if (content and content.strip()) else (screenplay or '')
    if not resolved_text.strip():
        raise ValueError('请提供非空的导演剧本正文 content（或 screenplay）')
    return runtime.change_receipt(
        await ctx.deps.changes.revise_episode_script(
            chapter_id, resolved_text, name, ctx.tool_call_id or '', episode_number=episode_number
        )
    )


async def update_project_profile(
    ctx: RunContext,
    name: Annotated[str | None, Field(min_length=1, max_length=255)] = None,
    story_outline: Annotated[str | None, Field(max_length=32000)] = None,
    project_setting: Annotated[str | None, Field(max_length=32000)] = None,
    audiovisual_guidance: Annotated[str | None, Field(max_length=4000)] = None,
    aspect_ratio: Annotated[str | None, Field(min_length=1, max_length=32)] = None,
    resolution: Annotated[str | None, Field(min_length=1, max_length=32)] = None,
    style_key: Annotated[str | None, Field(max_length=64)] = None,
    custom_style_prompt: Annotated[str | None, Field(max_length=4000)] = None,
    shot_duration_max: Annotated[int | None, Field(ge=1, le=45)] = None,
    storyboard_enabled: bool | None = None,
) -> dict:
    """更新当前短剧项目的画面比例(aspect_ratio，如 9:16、16:9、1:1)、清晰度(resolution，如 720p、1080p)、视觉风格(style_key 或 custom_style_prompt)、单分镜最长时长(shot_duration_max)、故事大纲(story_outline)、世界观与人物总设定(project_setting)、全片视听约定(audiovisual_guidance)或项目名称(name)，记录变更并支持撤销。"""
    return runtime.change_receipt(
        await ctx.deps.changes.update_project_profile(
            name=name,
            story_outline=story_outline,
            project_setting=project_setting,
            audiovisual_guidance=audiovisual_guidance,
            aspect_ratio=aspect_ratio,
            resolution=resolution,
            style_key=style_key,
            custom_style_prompt=custom_style_prompt,
            shot_duration_max=shot_duration_max,
            storyboard_enabled=storyboard_enabled,
            tool_call_id=ctx.tool_call_id or '',
        )
    )


def _skill_entry_path(task: str, entry: dict) -> str:
    if entry.get('builtin'):
        if task == 'storyboard' and entry.get('id') == -1:
            return '/skills/novelvids-storyboard-v15/SKILL.md'
        if task == 'video' and entry.get('id', 0) < 0:
            from prompts.text_tasks import VIDEO_BUILTIN_PRESETS
            import posixpath
            matched = next((p for p in VIDEO_BUILTIN_PRESETS if p['id'] == entry.get('id')), None)
            if matched:
                return f"/skills/{posixpath.basename(matched['package_folder'])}/SKILL.md"
            return f"/skills/video-preset-{abs(int(entry['id']))}/SKILL.md"
        return f'/skills/novelvids-{task}/SKILL.md'
    return f"/user_skills/skill-{entry['id']}/SKILL.md"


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
    batch_format_hints = {
        'actions': "字符串数组，每项格式 '0s-3s: @{角色名}具体动作'",
        'dialogue': "字符串数组，每项格式 '0s-3s: 角色名（语气）：台词正文'（正文勿含@{...}），无台词传 []",
        'narration': "字符串数组，每项格式 '0s-3s: 旁白（语气）：正文'（正文勿含@{...}），无旁白传 []",
        'effect_restrictions': "字符串数组，如 ['禁止夸张特效']",
        'allowed_effects': "字符串数组，如 ['自然光写实拍摄']",
        'assets': '本镜头实际出镜的人物、场景(地点)与道具资产 ID 或 client_ref 数组',
    }

    def simplify(node, prop_name: str | None = None):
        if isinstance(node, dict):
            for key in noisy_keys:
                node.pop(key, None)
            if is_batch:
                node.pop('description', None)
                if prop_name in batch_format_hints:
                    node['description'] = batch_format_hints[prop_name]
            if node.get('default') is None or node.get('default') == []:
                node.pop('default', None)
            any_of = node.get('anyOf')
            if isinstance(any_of, list):
                non_null = [item for item in any_of if item != {'type': 'null'}]
                if len(non_null) == 1 and isinstance(non_null[0], dict):
                    keep_desc = node.get('description')
                    node.pop('anyOf')
                    node.update(non_null[0])
                    if keep_desc:
                        node['description'] = keep_desc
                elif len(non_null) < len(any_of):
                    node['anyOf'] = non_null
            props = node.get('properties')
            if isinstance(props, dict):
                for child_name, child_node in list(props.items()):
                    simplify(child_node, prop_name=child_name)
            for child_key, child in list(node.items()):
                if child_key != 'properties':
                    simplify(child)
        elif isinstance(node, list):
            for item in node:
                simplify(item)

    simplify(compacted)
    return compacted


async def business_tools(deps, model, before_request):
    has_attachments = bool(getattr(deps, 'attachment_store', None) and deps.attachment_store.has_any)
    attachment_tools = ('read_uploaded_attachment', 'import_uploaded_document') if has_attachments else ()
    names = (
        'get_creation_context', 'query_creation_objects', 'get_creation_prompt_rules',
        'read_creation_objects', 'read_creation_history', 'list_available_skills',
        *attachment_tools,
        'create_episode', 'update_project_profile',
        'apply_creation_changes', 'patch_creation_prompts',
        'create_creation_setting', 'undo_creation_change', 'link_scene_references', 'read_episode_script', 'revise_episode_script',
        'read_storyboard_sheet', 'edit_storyboard_sheet', 'modify_creation_image', 'read_story_memory',
        'revise_creation_object', 'get_production_context', 'submit_production', 'remember_creation_constraints',
    ) if deps.changes else ('get_creation_context', 'read_story_memory', 'list_available_skills', 'update_image_prompt', 'update_storyboard_prompt')
    if deps.changes and deps.changes.request.write_scope == 'read_only':
        names = tuple(name for name in names if is_read_only_allowed(name))
    local = {
        'remember_creation_constraints': remember_creation_constraints,
        'link_scene_references': link_scene_references,
        'read_episode_script': read_episode_script,
        'read_uploaded_attachment': read_uploaded_attachment,
        'import_uploaded_document': import_uploaded_document,
        'create_episode': create_episode,
        'revise_episode_script': revise_episode_script,
        'update_project_profile': update_project_profile,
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
                repair_tracker = getattr(model, 'repair_tracker', None)
                try:
                    if '__json_decode_error__' in arguments:
                        raise ValueError(
                            '工具参数 JSON 格式无效（请勿在字符串值中使用未转义的英文双引号，可改用中文引号「」或使用结构化字段）：'
                            + str(arguments['__json_decode_error__'])
                        )
                    parsed = original.function_schema.validator.validate_python(arguments)
                    result = await original.function_schema.call(parsed, context)
                    if repair_tracker is not None:
                        repair_tracker.record_success(definition.name)
                    return result
                except ValidationError as error:
                    errs = error.errors(include_input=False)
                    raw = str(errs)
                    extra_locs = [
                        '.'.join(str(p) for p in item.get('loc', ()))
                        for item in errs
                        if item.get('type') == 'extra_forbidden'
                    ]
                    if extra_locs:
                        raw = (
                            f"{raw}（存在未定义字段：{', '.join(extra_locs[:6])}；"
                            "请注意 update_scene / update_setting 的修改项必须放在 fields 内，"
                            "create_scene 的结构化镜头字段放在 structure 内且不要同时传空 prompt）"
                        )
                    if definition.name == 'apply_creation_changes' and isinstance(arguments.get('operations'), list) and len(arguments['operations']) > 1:
                        raw += '（注意：本次 apply_creation_changes 整批原子回滚，本批次所有操作均未保存；修正后请重新提交本批全部待保存项）'
                    msg = await repair_tracker.record_failure(definition.name, raw) if repair_tracker is not None else raw
                    raise ToolException(msg) from None
                except HTTPException as error:
                    raw = str(error.detail)
                    msg = await repair_tracker.record_failure(definition.name, raw) if repair_tracker is not None else raw
                    raise ToolException(msg) from None
                except (ModelRetry, ValueError) as error:
                    raw = str(error)
                    if definition.name == 'apply_creation_changes' and isinstance(arguments.get('operations'), list) and len(arguments['operations']) > 1:
                        raw += '（注意：本次 apply_creation_changes 整批原子回滚，本批次所有操作均未保存；修正后请重新提交本批全部待保存项）'
                    msg = await repair_tracker.record_failure(definition.name, raw) if repair_tracker is not None else raw
                    raise ToolException(msg) from None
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
