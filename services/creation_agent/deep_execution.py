"""Run the production conversation with Deep Agents and the existing task/event services."""

from functools import partial
from pathlib import Path
import posixpath
import re
import yaml

from deepagents.backends.utils import create_file_data
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from config import settings
from models.creation_agent import AgentMessage
from prompts.deep_agent import instructions, summary_instructions, user_request
from services.creation_agent.deep_model import RecordedChatModel, working_context_tokens
from services.creation_agent.deep_runtime import create_runtime, public_events
from services.creation_agent.deep_tools import business_tools
from services.creation_agent.project_facts import CATALOG_PATH, load_project_facts
from utils.enums import TaskStatusEnum
from utils.skill_package import entry_metadata

_VALID_SKILL_SLUG_RE = re.compile(r'^[a-z0-9]+(?:-[a-z0-9]+)*$')


def _align_frontmatter_name(content: str, expected_slug: str, fallback_description: str = '') -> str:
    try:
        meta, body = entry_metadata(content)
    except Exception:
        meta, body = {}, content
    updated = dict(meta)
    updated['name'] = expected_slug
    if not str(updated.get('description') or '').strip():
        updated['description'] = fallback_description or expected_slug
    header = yaml.safe_dump(updated, allow_unicode=True, sort_keys=False)
    return f'---\n{header}---\n\n{body.lstrip()}'


def skill_files(snapshot=None) -> dict:
    """Mount all core builtin creative skills under /skills/<name>/SKILL.md for Codex-style discovery."""
    del snapshot
    from prompts.skill_packages import builtin_package

    builtin_specs = (
        ('story', 'novelvids-story', 'novelvids-story'),
        ('screenplay', None, 'novelvids-screenplay'),
        ('assets', None, 'novelvids-assets'),
        ('storyboard', None, 'novelvids-storyboard'),
        ('storyboard', 'storyboard-presets/novelvids-storyboard-v15', 'novelvids-storyboard-v15'),
        ('image', None, 'novelvids-image'),
        ('video', None, 'novelvids-video'),
    )
    files: dict = {}
    for task, folder_override, mount_slug in builtin_specs:
        pkg = builtin_package(task, folder_override=folder_override)
        for file in pkg.files:
            if file.get('encoding') == 'utf-8' and isinstance(file.get('content'), str):
                content = file['content']
                if file['path'] == 'SKILL.md':
                    content = _align_frontmatter_name(content, mount_slug)
                files[f"/skills/{mount_slug}/{file['path']}"] = create_file_data(content)
    return files


async def runtime_extra_skill_files(user_id: int, reserved_paths: set[str] | None = None) -> dict:
    """Mount builtin video optimizers and active user/GitHub skills cleanly for auto-triggering."""
    from models.user_skill import UserSkill
    from prompts.skill_packages import builtin_package, legacy_package
    from prompts.text_tasks import VIDEO_BUILTIN_PRESETS

    extra: dict = {}
    occupied = set(reserved_paths or ())
    for preset in VIDEO_BUILTIN_PRESETS:
        if preset['id'] == 0:
            continue
        v_pkg = builtin_package('video', folder_override=preset['package_folder'])
        mount_slug = posixpath.basename(preset['package_folder'])
        for file in v_pkg.files:
            if file.get('encoding') == 'utf-8' and isinstance(file.get('content'), str):
                content = file['content']
                if file['path'] == 'SKILL.md':
                    content = _align_frontmatter_name(content, mount_slug, preset.get('description') or '')
                vpath = f"/skills/{mount_slug}/{file['path']}"
                extra[vpath] = create_file_data(content)
                occupied.add(vpath)

    for row in await UserSkill.filter(owner_id=user_id, is_active=True):
        pkg_files = row.files or legacy_package(row.task, row.instructions, row.references, row.description).files
        entry_file = next((f for f in pkg_files if f.get('path') == 'SKILL.md' and isinstance(f.get('content'), str)), None)
        candidate_slug = ''
        if entry_file is not None:
            try:
                meta, _ = entry_metadata(entry_file['content'])
                raw_name = str(meta.get('name') or '').strip().lower()
                if _VALID_SKILL_SLUG_RE.fullmatch(raw_name):
                    candidate_slug = raw_name
            except Exception:
                candidate_slug = ''
        if not candidate_slug or f'/skills/{candidate_slug}/SKILL.md' in occupied:
            candidate_slug = f'custom-skill-{row.id}'

        for file in pkg_files:
            if file.get('encoding') == 'utf-8' and isinstance(file.get('content'), str):
                raw_content = file['content']
                extra[f"/user_skills/skill-{row.id}/{file['path']}"] = create_file_data(raw_content)
                mounted_content = (
                    _align_frontmatter_name(raw_content, candidate_slug, row.description or row.name)
                    if file['path'] == 'SKILL.md'
                    else raw_content
                )
                vpath = f"/skills/{candidate_slug}/{file['path']}"
                extra[vpath] = create_file_data(mounted_content)
                occupied.add(vpath)
    return extra


_PHASE_TO_TASK = {
    'script': 'screenplay',
    'settings': 'assets',
    'storyboard': 'storyboard',
    'video': 'video',
}


async def resolve_active_step_skill(user_id: int, ws_phase: str | None, request) -> tuple[dict | None, dict]:
    """Resolve a Skill ONLY when the user explicitly specified `request.skill_id` for this turn.

    When `request.skill_id` is None, no skill is force-injected; the agent relies on
    Codex-style keyword/intent auto-triggering over `/skills/*/SKILL.md`.
    """
    from fastapi import HTTPException
    from models.user_skill import UserSkill
    from services import user_skills

    explicit_id = getattr(request, 'skill_id', None)
    if explicit_id is None:
        return None, {}

    step_task = getattr(request, 'skill_task', None)
    if not step_task and explicit_id > 0:
        row = await UserSkill.filter(id=explicit_id, owner_id=user_id, is_active=True).only('id', 'task').first()
        if row is not None:
            step_task = row.task
    if not step_task:
        step_task = _PHASE_TO_TASK.get(ws_phase or '')
    if not step_task:
        targets = list(request.targets) or list(getattr(request, 'focus_targets', ()))
        step_task = ('storyboard' if targets[0].kind == 'scene' else 'assets') if targets else 'screenplay'

    try:
        method = await user_skills.snapshot_method(user_id, step_task, explicit_id)
    except HTTPException:
        return None, {}

    mounted = {}
    instructions_text = method.get('instructions') or ''
    if instructions_text:
        mounted['/pinned_skill/SKILL.md'] = create_file_data(instructions_text)
    ref_paths: list[str] = []
    for ref in method.get('references') or []:
        ref_name = ref.get('name')
        ref_content = ref.get('content')
        if isinstance(ref_name, str) and isinstance(ref_content, str):
            vpath = f'/pinned_skill/{ref_name}'
            mounted[vpath] = create_file_data(ref_content)
            ref_paths.append(vpath)

    active_summary = {
        'task': step_task,
        'id': method.get('id'),
        'name': method.get('name'),
        'description': method.get('description'),
        'builtin': bool(method.get('builtin')),
        'explicitly_selected': True,
        'entry_path': '/pinned_skill/SKILL.md',
        'instructions': instructions_text[:12000],
        'instructions_truncated': len(instructions_text) > 12000,
        'reference_paths': ref_paths,
    }
    return active_summary, mounted


async def stream_deep_agent(*, request, conversation, assistant, deps, recorded, execution, before_request, model_settings):
    from services.creation_agent.attachments import ConversationAttachmentStore

    await before_request()
    attachment_store = await ConversationAttachmentStore.load_for_conversation(
        conversation_id=conversation.id,
        current_task_id=assistant.task_id,
        current_attachments=getattr(request, 'attachments', None),
        current_message_id=assistant.id,
    )
    deps.attachment_store = attachment_store
    if deps.changes is not None:
        deps.changes.attachment_store = attachment_store
    facts, manifest = await load_project_facts(novel_id=conversation.novel_id, chapter_id=request.chapter_id,
        page_size=deps.limits.max_targets, character_budget=deps.limits.context_page_characters, authorize=before_request)
    tools = await business_tools(deps, recorded, before_request)
    model = RecordedChatModel(recorded=recorded,
        profile={'max_input_tokens': deps.limits.working_input_tokens, 'tool_calling': True},
        settings=model_settings)
    path = Path(settings.CREATION_AGENT_CHECKPOINT_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    ws_ctx = getattr(request, 'workspace_context', None)
    ws_phase = ws_ctx.get('phase') if isinstance(ws_ctx, dict) else getattr(ws_ctx, 'phase', None)
    scope = {
        'write_scope': request.write_scope,
        'chapter_id': request.chapter_id,
        'selected_targets': [target.model_dump() for target in request.targets],
        **({'focused_targets': [target.model_dump() for target in request.focus_targets]} if getattr(request, 'focus_targets', None) else {}),
        **({'workspace_phase': ws_phase} if ws_phase else {}),
        **({'authorized_production': [item.model_dump(mode='json', exclude_unset=True) for item in request.production_intents]} if request.production_intents else {}),
    }
    turn_ids = await AgentMessage.filter(conversation_id=conversation.id, role='user', id__lt=assistant.id).exclude(task_id=assistant.task_id).order_by('-id').limit(deps.limits.history_runs).values_list('task_id', flat=True)
    recent = await AgentMessage.filter(conversation_id=conversation.id, role='assistant', task_id__in=turn_ids).order_by('-id').select_related('task')
    lifecycle = [{'run_id': str(item.task_id), 'status': TaskStatusEnum(item.task.status).name}
                 for item in recent if not (item.run_input or {}).get('internal_production_step')]
    optimizer = execution.params.get('video_optimizer', {})
    user_id = execution.params.get('user_id') or 0
    active_skill_context, active_skill_mounted = await resolve_active_step_skill(user_id, ws_phase, request)
    base_context = dict(deps.context)
    if base_context.get('focused_objects'):
        base_context['focused_objects'] = [
            {k: v for k, v in item.items() if k not in {'entities', 'references'}}
            for item in base_context['focused_objects']
        ]
    attachment_summary = attachment_store.context_summary(page_chars=deps.limits.context_page_characters)
    context = {**base_context, 'video_optimizer': {key: value for key, value in optimizer.items() if key != 'files'}, 'project_facts': facts,
        **({'active_step_skill': active_skill_context} if active_skill_context else {}),
        **({'uploaded_attachments': attachment_summary} if attachment_summary else {}),
        'current_turn': {'run_id': str(assistant.task_id), 'user_request': request.message, 'authorized_scope': scope},
        'recent_run_states': lifecycle}
    async with AsyncSqliteSaver.from_conn_string(str(path)) as saver:
        graph = create_runtime(model=model, tools=tools, instructions=instructions(execution.language, context),
            checkpointer=saver, repair_tracker=getattr(recorded, 'repair_tracker', None), summarization={
                'summary_prompt': summary_instructions(execution.language),
                'token_counter': partial(working_context_tokens, token_budget=deps.limits.working_input_tokens, character_limit=recorded.max_characters),
                'trim_tokens_to_summarize': int(deps.limits.working_input_tokens * deps.limits.compaction_trigger_ratio),
                'trigger': ('tokens', int(deps.limits.working_input_tokens * deps.limits.compaction_trigger_ratio)),
                'keep': ('tokens', int(deps.limits.working_input_tokens * deps.limits.compaction_target_ratio)),
            })
        thread_id = f'conversation:{conversation.id}'
        state = await graph.aget_state({'configurable': {'thread_id': thread_id}})
        history = []
        if not state.values:
            previous = await AgentMessage.filter(conversation_id=conversation.id, id__lt=assistant.id).exclude(task_id=assistant.task_id).order_by('id')
            history = [(HumanMessage if item.role == 'user' else AIMessage)(content=item.content)
                       for item in previous if item.content and not (item.run_input or {}).get('internal_production_step')]
        base_skills = skill_files(execution.snapshot)
        extra_skills = await runtime_extra_skill_files(user_id, reserved_paths=set(base_skills))
        attachment_files = {
            vpath: create_file_data(content)
            for vpath, content in attachment_store.virtual_files().items()
        }
        vision_blocks = attachment_store.current_vision_blocks()
        user_msg_content: str | list[dict] = (
            [{'type': 'text', 'text': user_request(request.message, scope)}, *vision_blocks]
            if vision_blocks
            else user_request(request.message, scope)
        )
        inputs = {'messages': [*history, HumanMessage(content=user_msg_content)],
                  'files': {**base_skills, **extra_skills, **active_skill_mounted, **attachment_files,
                    **{f'/skills/{optimizer["skill"]}/{name}': create_file_data(content) for name, content in optimizer.get('files', {}).items()}, CATALOG_PATH: create_file_data(manifest)}}
        try:
            async for event in public_events(graph, inputs, thread_id=thread_id, run_id=str(assistant.task_id)):
                if 'threadId' in event:
                    event['threadId'] = str(conversation.id)
                yield event
        except Exception as error:
            # The task handler applies the same public-error redaction as the legacy adapter.
            yield {'type': 'RUN_ERROR', 'message': str(error)}
