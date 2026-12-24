"""One JSON model request, with existing task events, receipts and accounting."""

from datetime import datetime, timezone
import json
import re
from time import monotonic
from uuid import UUID, uuid5

from pydantic_ai.messages import ModelRequest, SystemPromptPart, UserPromptPart, TextPart
from pydantic_ai.models import ModelRequestParameters
from pydantic_ai.exceptions import ModelHTTPError

from models.ai_task import AiTask
from models.creation_agent import AgentMessage
from models.novel import Novel
from prompts.text_tasks import render_text_task
from schemas.text_task_contracts import output_contract
from services.creation_agent.model_boundary import RecordedAgentModel
from services.creation_agent.operation_receipts import execute_step
from services.creation_agent.skill_execution import current_execution, require_agent, require_workflow_model, WORKFLOW_VERSION
from services.creation_agent.skill_stream import SkillRunActivity, skill_activity_label
from services.user_skills import snapshot_method
from utils.messages import localized_message


_STREAMABLE_CREATIVE_KEYS = frozenset({
    'screenplay',
    'story_outline',
    'name',
    'description',
    'design',
    'title',
    'content_summary',
    'character_blocking',
    'environment_lighting',
    'opening_state',
    'visual_action',
    'dialogue_text',
    'visual_prose',
    'model_prompt',
})
_HEADING_KEYS = frozenset({'name', 'title'})
_JSON_ESCAPES = {'n': '\n', 'r': '', 't': '\t', '"': '"', '\\': '\\', '/': '/', 'b': '', 'f': ''}


class _JsonCreativeStreamProjector:
    """Extract user-facing creative text incrementally from a streaming JSON payload without buffering."""

    def __init__(self):
        self.containers: list[str] = []
        self.expecting_key: list[bool] = []
        self.in_string = False
        self.reading_key = False
        self.current_key = ''
        self.key_buf: list[str] = []
        self.escape = False
        self.unicode_hex: str | None = None
        self.emit_value = False
        self.has_emitted_any = False
        self.emitted_in_string = False

    def feed(self, raw_chunk: str) -> str:
        out: list[str] = []

        def emit_char(ch: str):
            if not ch:
                return
            if self.reading_key:
                self.key_buf.append(ch)
            elif self.emit_value:
                if not self.emitted_in_string:
                    self.emitted_in_string = True
                    if self.current_key in _HEADING_KEYS:
                        out.append('\n【' if self.has_emitted_any else '【')
                self.has_emitted_any = True
                out.append(ch)

        for c in raw_chunk:
            if self.in_string:
                if self.unicode_hex is not None:
                    self.unicode_hex += c
                    if len(self.unicode_hex) == 4:
                        try:
                            emit_char(chr(int(self.unicode_hex, 16)))
                        except ValueError:
                            pass
                        self.unicode_hex = None
                elif self.escape:
                    self.escape = False
                    if c == 'u':
                        self.unicode_hex = ''
                    else:
                        emit_char(_JSON_ESCAPES.get(c, c))
                elif c == '\\':
                    self.escape = True
                elif c == '"':
                    self.in_string = False
                    if self.reading_key:
                        self.current_key = ''.join(self.key_buf)
                        self.key_buf.clear()
                    else:
                        if self.emit_value and self.emitted_in_string:
                            if self.current_key in _HEADING_KEYS:
                                out.append('】\n')
                            elif self.current_key != 'screenplay':
                                out.append('\n')
                        self.emit_value = False
                        self.emitted_in_string = False
                else:
                    emit_char(c)
            else:
                if c == '{':
                    self.containers.append('{')
                    self.expecting_key.append(True)
                elif c == '[':
                    self.containers.append('[')
                    self.expecting_key.append(False)
                elif c in ('}', ']'):
                    if self.containers:
                        self.containers.pop()
                        self.expecting_key.pop()
                elif c == ':':
                    if self.expecting_key:
                        self.expecting_key[-1] = False
                elif c == ',':
                    if self.containers and self.containers[-1] == '{':
                        self.expecting_key[-1] = True
                elif c == '"' and self.containers:
                    self.in_string = True
                    self.reading_key = bool(self.containers[-1] == '{' and self.expecting_key[-1])
                    if self.reading_key:
                        self.key_buf.clear()
                    else:
                        self.emit_value = self.current_key in _STREAMABLE_CREATIVE_KEYS
                        self.emitted_in_string = False
        return ''.join(out)


def parse_strict_json(raw: str):
    text = raw.strip()
    fenced = re.fullmatch(r'```(?:json)?\s*([\s\S]*?)\s*```', text, re.IGNORECASE)
    body = (fenced[1] if fenced else text).strip()
    try:
        return json.loads(body)
    except json.JSONDecodeError as err:
        # Repair an unambiguous extra `}` right before a trailing top-level key: `{"prompts":{...}}, "reply":"..."}`
        if 'Extra data' in err.msg and err.pos > 0 and body[err.pos - 1] == '}' and body[err.pos:].lstrip().startswith(','):
            repaired = body[:err.pos - 1] + body[err.pos:]
            try:
                parsed = json.loads(repaired)
                if isinstance(parsed, dict):
                    return parsed
            except json.JSONDecodeError:
                pass
        raise


def parse_strict_json_parts(parts) -> dict:
    """Decode strict JSON from model TextParts, tolerating leading Responses commentary items."""
    text_parts = [part.content for part in parts if isinstance(part, TextPart) and part.content and part.content.strip()]
    joined = ''.join(text_parts)
    try:
        return parse_strict_json(joined)
    except json.JSONDecodeError:
        if len(text_parts) > 1:
            # OpenAI Responses models may emit a leading `commentary` message TextPart before the final JSON message TextPart.
            for candidate in reversed(text_parts):
                try:
                    parsed = parse_strict_json(candidate)
                except json.JSONDecodeError:
                    continue
                if isinstance(parsed, dict):
                    return parsed
        raise


def require_text_execution(params):
    execution = current_execution.get()
    if execution is None or not params.get('output_contract'):
        raise ValueError(localized_message('旧版文本任务已停用，请重新发起生成；历史结果和用量记录仍保留。'))
    return execution


async def prepare_text_workflow(params: dict, task: str, skill_id: int | None = None) -> dict:
    chosen, limits = await require_agent(params.get('team_id'), params.get('assistant_model_config_id'), strict_output=True)
    from services.language import generation_language
    from services.creation_agent.submissions import submission
    parent = current_execution.get()
    inherited = {}
    if parent:
        inherited = {key: parent.params[key] for key in ('conversation_id', 'instruction_message_id', 'creation_run_id') if key in parent.params}
        inherited['origin_run_id'] = parent.params['task_id']
        if 'instruction_message_id' not in inherited:
            source = await AgentMessage.get_or_none(task_id=parent.params['task_id'], role='user')
            if source:
                inherited['instruction_message_id'] = source.id
        if task in {'assets', 'storyboard'}:
            inherited.update({key: parent.params[key] for key in ('creation_plan_id', 'creation_step_id') if key in parent.params})
    language = params.get('prompt_language') or await generation_language()
    rendering = {}
    if task in {'assets', 'storyboard'}:
        from models.chapter import Chapter
        from prompts.skill_pack import read_skill
        from services.creation_agent.plan_sources import fingerprint
        chapter = await Chapter.get(id=params['chapter_id'], novel_id=params['novel_id']).prefetch_related('novel')
        if task == 'assets':
            params = {**params, 'chapter_asset_input_version': fingerprint([chapter.name, chapter.production_text])}
            rendering = {'asset_specifications': json.loads(read_skill('asset_contract'))[language],
                         'aspect_ratio': chapter.novel.aspect_ratio or '16:9'}
        else:
            params = {**params, 'chapter_input_version': fingerprint([chapter.name, chapter.production_text, chapter.episode_pacing])}
    optimizer = params.get('video_optimizer') if task == 'storyboard' else None
    has_fused_optimizer = isinstance(optimizer, dict) and optimizer.get('mode') == 'optimize' and bool(optimizer.get('files'))
    creative_method = await snapshot_method(
        params.get('user_id') or 0,
        task,
        skill_id,
        blocking_maps=params.get('generate_blocking_maps', False),
    )
    from prompts.text_tasks import is_director_1_5_method
    director_1_5 = task == 'storyboard' and is_director_1_5_method(creative_method)
    contract = output_contract(
        task,
        asset_specifications=rendering.get('asset_specifications'),
        duration_range=params.get('shot_duration_range', (1, 30)),
        blocking_maps=params.get('generate_blocking_maps', False),
        include_model_prompt=has_fused_optimizer,
        director_1_5=director_1_5,
    )
    if rendering:
        contract['rendering'] = rendering
    if has_fused_optimizer:
        from prompts.video_optimizer import fuse_storyboard_method_with_optimizer
        creative_method = fuse_storyboard_method_with_optimizer(creative_method, optimizer)
    return {**params, **(submission.get() or {}), **inherited,
            'workflow_version': WORKFLOW_VERSION, 'assistant_model_config_id': chosen.id,
            'agent_configuration': limits.model_dump(),
            'prompt_language': language,
            'creative_method': creative_method,
            'output_contract': contract}


async def verify_chapter_input(params):
    from services.story_memory.context import verify_bindings
    await verify_bindings(params)
    asset_version = params.get('chapter_asset_input_version')
    version = asset_version or params.get('chapter_input_version')
    if version is None:
        return
    from models.chapter import Chapter
    from services.creation_agent.plan_sources import fingerprint
    chapter = await Chapter.get(id=params['chapter_id'], novel_id=params['novel_id'])
    source = [chapter.name, chapter.production_text]
    if asset_version is None:
        source.append(chapter.episode_pacing)
    if version != fingerprint(source):
        raise ValueError(localized_message('本集原文或剧本已修改，请刷新后查看'))


async def generate(execution, facts: dict) -> dict:
    from services.creation_agent.handler import configured_model
    from services.billing.recorder import record_ai_task_usage
    from services.creation_agent.skill_execution import user_instruction
    from schemas.creation_agent import AgentConfiguration

    params = execution.params
    chosen, _ = await require_workflow_model(params)
    limits = AgentConfiguration.model_validate(params['agent_configuration'])
    contract = params['output_contract']
    operation = contract['name']
    if operation == 'storyboard':
        from schemas.text_task_contracts import bind_storyboard_candidates
        contract = bind_storyboard_candidates(contract, facts['entities'])
        task = await AiTask.get(id=params['task_id'])
        task.request_params = {**task.request_params, 'output_contract': contract}
        await task.save(update_fields=['request_params'])
        params = {**params, 'output_contract': contract}
    key = f'model:strict:{operation}'
    project = await Novel.get(id=params['novel_id'])
    from services.visual_styles import parse_custom_style_id, visual_style_service
    resolved_custom = (
        await visual_style_service.resolve_style(project.style_key, team_id=project.team_id, language=execution.language)
        if parse_custom_style_id(project.style_key) is not None
        else None
    )
    project_facts = {
        'name': project.name,
        'setting': project.project_setting,
        'style': project.custom_style_prompt or (resolved_custom.image_prompt if resolved_custom else project.style_key),
    }
    if operation in {'assets', 'storyboard'}:
        from prompts.skill_pack import read_skill
        from prompts.project_settings import audiovisual_guidance
        styles = json.loads(read_skill('styles'))
        style_kind = 'image' if operation == 'assets' else 'video'
        custom_kind_prompt = (
            (resolved_custom.image_prompt if style_kind == 'image' else resolved_custom.video_prompt)
            if resolved_custom is not None
            else ''
        )
        style_entry = styles.get(project.style_key, {}) if project.style_key else {}
        style_label = (
            resolved_custom.label
            if resolved_custom is not None
            else ('自定义风格' if project.custom_style_prompt else style_entry.get('label', ''))
        )
        project_facts.update(
            aspect_ratio=project.aspect_ratio,
            style_label=style_label,
            style=(project.custom_style_prompt or custom_kind_prompt or style_entry.get(style_kind, '')),
            audiovisual_guidance=audiovisual_guidance(project.audiovisual_guidance, execution.language),
        )
        if operation == 'storyboard':
            project_facts['storyboard_strategy'] = json.loads(read_skill('strategies'))[params.get('storyboard_strategy') or project.storyboard_strategy or 'cinematic']
            if contract.get('rendering_profile') == 'director_1_5':
                from services.storyboard.generator import locked_project_visual_anchor
                existing_anchor = await locked_project_visual_anchor(project, params.get('chapter_id'))
                if existing_anchor:
                    project_facts['visual_style_anchor'] = existing_anchor
    # 原生 response_format 已随请求下发；部分第三方网关不实际执行 strict 约束，
    # 模型仍会自造字段名。这类模型可开启 schema_in_prompt，让字段定义同时进入提示词。
    instructions, content = render_text_task(language=execution.language,
        skill=params['creative_method'], context={
            'input': facts, 'user_request': await user_instruction(params),
            'project': project_facts},
        output_schema=contract['schema'] if chosen.schema_in_prompt else None)
    messages = [ModelRequest(parts=[SystemPromptPart(instructions), UserPromptPart(content)])]
    request = ModelRequestParameters()
    if operation in {'assets', 'storyboard', 'screenplay'}:
        from services.creation_agent.context_budget import wire_size
        from services.story_memory.context import MAX_GENERATION_MEMORY_CHARACTERS, generation_memory
        limit = limits.context_character_limit(chosen.max_context_characters)
        budget = MAX_GENERATION_MEMORY_CHARACTERS
        if limit is not None:
            available = limit - wire_size(messages, request)['total_characters'] - len(', "story_memory": ')
            budget = min(budget, available)
        memory = await generation_memory(execution, operation, budget)
        if memory is not None:
            payload = json.loads(content)
            payload['task_context']['input']['story_memory'] = memory
            messages[0].parts[1] = UserPromptPart(json.dumps(payload, ensure_ascii=False))

    child, _ = await AiTask.get_or_create(id=uuid5(UUID(params['task_id']), key), defaults={
        'task_type': 7, 'status': 2, 'request_params': {**params, 'parent_task_id': params['task_id'], 'model_config_id': chosen.id}})
    message, _ = await AgentMessage.get_or_create(task=child, role='assistant', defaults={
        'conversation_id': execution.message.conversation_id, 'request_id': child.id,
        'request_hash': str(child.id), 'run_input': {'internal_production_step': True},
        'model_snapshot': {'id': chosen.id, 'name': chosen.name, 'model': chosen.model, 'scope': chosen.scope, 'pricing': chosen.pricing}})
    model = configured_model(chosen, limits, output_contract=contract)
    model.strict_streaming = True
    stream_creative = operation in {'story', 'screenplay', 'assets', 'storyboard'}
    projector = _JsonCreativeStreamProjector() if stream_creative else None
    active_step: dict | None = None
    projected_detail = ''
    pending_detail: list[str] = []
    last_detail_flush = 0.0

    async def flush_output_detail():
        nonlocal projected_detail, last_detail_flush
        if not pending_detail or active_step is None:
            return
        delta = ''.join(pending_detail)
        pending_detail.clear()
        offset = len(projected_detail.encode('utf-16-le')) // 2
        projected_detail += delta
        last_detail_flush = monotonic()
        await activity.publish_event({
            'type': 'CUSTOM',
            'name': 'agent_activity_delta',
            'timestamp': int(datetime.now(timezone.utc).timestamp() * 1000),
            'value': {**active_step, 'detail_delta': delta, 'detail_offset': offset},
        })

    async def on_text_chunk(raw_chunk: str):
        if projector is None:
            return
        piece = projector.feed(raw_chunk)
        if not piece:
            return
        pending_detail.append(piece)
        if monotonic() - last_detail_flush >= 0.2:
            await flush_output_detail()

    activity = SkillRunActivity(message, params['task_id'], on_text_delta=on_text_chunk if stream_creative else None)

    async def report(call):
        nonlocal active_step
        await flush_output_detail()
        step_item = {
            'id': f'model:{child.id}:{call["index"]}',
            'kind': 'status',
            'label': skill_activity_label(operation, execution.language),
            'status': 'running' if call['status'] == 'in_progress' else call['status'],
            'started_at': call['started_at'],
            'finished_at': call.get('finished_at'),
        }
        if call['status'] == 'in_progress':
            active_step = dict(step_item)
        if projected_detail:
            step_item['detail'] = projected_detail
        await activity.publish(step_item)

    recorded = RecordedAgentModel(model, message=message, before_request=execution.before_request,
        max_characters=limits.context_character_limit(chosen.max_context_characters),
        limits=limits, on_activity=report, manage_context=False, stage=operation)
    rejected = False

    async def invoke():
        nonlocal rejected, projected_detail
        import asyncio
        from services.creation_agent.deep_model import _is_transient_stream_drop

        max_attempts = 4
        for attempt in range(1, max_attempts + 1):
            if attempt > 1:
                pending_detail.clear()
                projected_detail = ''
                if projector is not None:
                    projector.__init__()
            try:
                async with recorded.request_stream(messages, limits.output_model_settings(chosen), request) as stream:
                    await activity(None, stream)
                    response = stream.get()
                if response.finish_reason not in {'stop', 'content_filter', 'length'}:
                    if attempt < max_attempts:
                        if recorded.calls:
                            recorded.calls[-1]['transient_error'] = True
                        await asyncio.sleep(min(4.0, 1.0 * attempt))
                        continue
                break
            except ModelHTTPError as error:
                if attempt < max_attempts and _is_transient_stream_drop(error):
                    if recorded.calls:
                        recorded.calls[-1]['transient_error'] = True
                    await asyncio.sleep(min(4.0, 1.0 * attempt))
                    continue
                rejected = 400 <= error.status_code < 500 and error.status_code not in {408, 409, 429}
                raise
            except Exception as error:
                if attempt < max_attempts and _is_transient_stream_drop(error):
                    if recorded.calls:
                        recorded.calls[-1]['transient_error'] = True
                    await asyncio.sleep(min(4.0, 1.0 * attempt))
                    continue
                raise
        if response.finish_reason == 'content_filter':
            raise ValueError(localized_message('模型未完成本次请求，请调整内容后重试'))
        if response.finish_reason == 'length':
            raise ValueError(localized_message('模型未完整返回结果，请调整输出上限或模型后重试'))
        if response.finish_reason != 'stop':
            raise ValueError(localized_message('上游流式连接超时或被网关提前截断（结果未完整返回），请重试'))
        # Decode JSON once; field instructions are supplied up front, without output validators or repairs.
        return parse_strict_json_parts(response.parts)

    try:
        payload = await execute_step(params['task_id'], key, invoke, external=True,
            external_started=lambda: not rejected and any(
                call['status'] != 'completed' and not call.get('transient_error')
                for call in recorded.calls
            ))
        child.status, child.response_data = 3, payload
        await child.save(update_fields=['status', 'response_data'])
        return payload
    except BaseException:
        child.status = 4
        await child.save(update_fields=['status'])
        raise
    finally:
        try:
            await record_ai_task_usage(child, result=child.response_data)
        except Exception:
            await AiTask.filter(id=child.id).update(stage='billing_pending')
        finally:
            await model.client.close()
