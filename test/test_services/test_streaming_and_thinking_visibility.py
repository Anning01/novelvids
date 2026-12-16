import asyncio
import json

import httpx
import pytest
from openai import AsyncOpenAI
from pydantic_ai.models.function import DeltaThinkingPart, FunctionModel

from auth.deps import AuthContext
from controllers.creation_agent import creation_agent_controller
from models.ai_task import AiTask
from models.config import AiModelConfig
from models.creation_agent import AgentMessage
from models.chapter import Chapter
from models.novel import Novel
from services.ai_task_executor import AiTaskExecutor, ai_task_executor
from services.chapter_screenplay import submit_screenplay
from services.creation_agent.activity import activity_from_events
from services.creation_agent.event_log import agent_event_log
from services.creation_agent.handler import CreationAgentTaskHandler
from services.creation_agent.sessions import agent_sessions
from test.test_services.test_creation_agent_sessions import session_fixture
from utils.enums import AiTaskTypeEnum
from utils.model_reasoning import reasoning_parameters


def test_responses_protocol_requests_public_reasoning_summary_unless_disabled():
    # chat_completions keeps explicit-only behavior so non-reasoning endpoints never break
    assert reasoning_parameters(None, None, text_api='chat_completions') == {}
    assert reasoning_parameters('disabled', None, text_api='chat_completions') == {'thinking': {'type': 'disabled'}}

    # responses protocol requests detailed public reasoning summaries unless disabled
    assert reasoning_parameters(None, None, text_api='responses') == {'reasoning': {'summary': 'detailed'}}
    assert reasoning_parameters('enabled', None, text_api='responses') == {'reasoning': {'summary': 'detailed'}}
    assert reasoning_parameters('enabled', 'medium', text_api='responses') == {
        'reasoning': {'effort': 'medium', 'summary': 'detailed'},
    }
    assert reasoning_parameters('disabled', 'high', text_api='responses') == {'reasoning': {'effort': 'none'}}
    assert reasoning_parameters(None, 'none', text_api='responses') == {'reasoning': {'effort': 'none'}}


@pytest.mark.asyncio
async def test_production_run_streams_thinking_and_live_text_over_parent_sse_before_completion(monkeypatch):
    await AiModelConfig.create(
        name='responses-streamer',
        model='gpt-6.3-astra',
        task_type=7,
        text_api='responses',
        base_url='https://model.invalid/v1',
        api_key='synthetic',
        is_active=True,
        supports_json_output=True,
        supports_strict_output=True,
        supports_tool_calls=True,
    )
    novel = await Novel.create(name='流式剧本验证')
    chapter = await Chapter.create(novel=novel, number=1, name='没有灵根', content='少年站在测灵碑前。')
    outbound_requests = []
    mid_stream_snapshots = []
    task_ref: list[AiTask] = []

    class LiveResponsesStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            resp_base = {
                'id': 'resp-live',
                'object': 'response',
                'created_at': 1,
                'model': 'gpt-6.3-astra',
                'status': 'in_progress',
                'output': [],
                'usage': None,
            }
            msg_item = {'id': 'msg-1', 'type': 'message', 'role': 'assistant', 'status': 'in_progress', 'content': []}
            first_half = [
                {'type': 'response.created', 'response': resp_base},
                {
                    'type': 'response.output_item.added',
                    'output_index': 0,
                    'item': {'id': 'rs-1', 'type': 'reasoning', 'summary': [], 'encrypted_content': 'enc-secret-999'},
                },
                {
                    'type': 'response.reasoning_summary_text.delta',
                    'item_id': 'rs-1',
                    'output_index': 0,
                    'summary_index': 0,
                    'delta': '先梳理测灵碑冲突场次。',
                },
                {'type': 'response.output_item.added', 'output_index': 1, 'item': msg_item},
                {
                    'type': 'response.content_part.added',
                    'item_id': 'msg-1',
                    'output_index': 1,
                    'content_index': 0,
                    'part': {'type': 'output_text', 'text': '', 'annotations': []},
                },
                {
                    'type': 'response.output_text.delta',
                    'item_id': 'msg-1',
                    'output_index': 1,
                    'content_index': 0,
                    'delta': '{"screenplay": "1-1 测灵广场 日 外\\n△ 林凡按住测灵碑',
                },
            ]
            for seq, payload in enumerate(first_half):
                yield ('data: ' + json.dumps({**payload, 'sequence_number': seq}, ensure_ascii=False) + '\n\n').encode()
            # HTTP stream is STILL open here (before response.completed is sent)
            parent_assistant = await AgentMessage.get(task_id=task_ref[0].id, role='assistant')
            mid_stream_snapshots.append(await agent_event_log.page(parent_assistant, 0, 200))
            second_half = [
                {
                    'type': 'response.output_text.delta',
                    'item_id': 'msg-1',
                    'output_index': 1,
                    'content_index': 0,
                    'delta': '，碑面微光闪烁。"}',
                },
                {
                    'type': 'response.completed',
                    'response': {
                        **resp_base,
                        'status': 'completed',
                        'usage': {
                            'input_tokens': 50,
                            'output_tokens': 30,
                            'total_tokens': 80,
                            'input_tokens_details': {'cached_tokens': 0},
                            'output_tokens_details': {'reasoning_tokens': 12},
                        },
                    },
                },
            ]
            for offset, payload in enumerate(second_half, start=len(first_half)):
                yield ('data: ' + json.dumps({**payload, 'sequence_number': offset}, ensure_ascii=False) + '\n\n').encode()

    def respond(request):
        outbound_requests.append(json.loads(request.content))
        return httpx.Response(200, headers={'content-type': 'text/event-stream'}, stream=LiveResponsesStream())

    monkeypatch.setattr(
        'services.creation_agent.handler.AsyncOpenAI',
        lambda **kwargs: AsyncOpenAI(**kwargs, http_client=httpx.AsyncClient(transport=httpx.MockTransport(respond))),
    )

    task = await submit_screenplay(chapter.id, AuthContext())
    task_ref.append(task)
    await ai_task_executor.run(task)

    assert outbound_requests[0]['reasoning'] == {'summary': 'detailed'}
    live_sse_events = mid_stream_snapshots[0]
    assert live_sse_events and live_sse_events[0]['type'] == 'RUN_STARTED'
    assert 'enc-secret-999' not in json.dumps(live_sse_events, ensure_ascii=False)

    live_steps = activity_from_events(live_sse_events, 2)
    thinking_step = next(item for item in live_steps if item['kind'] == 'thinking')
    assert '先梳理测灵碑冲突场次。' in thinking_step['detail']

    status_step = next(item for item in live_steps if item['kind'] == 'status')
    assert '1-1 测灵广场 日 外\n△ 林凡按住测灵碑' in (status_step.get('detail') or '')
    assert '{"screenplay"' not in (status_step.get('detail') or '')

    await task.refresh_from_db()
    assert task.status == 3, task.error_message
    parent_assistant = await AgentMessage.get(task_id=task.id, role='assistant')
    final_events = await agent_event_log.page(parent_assistant, 0, 200)
    assert final_events[-1]['type'] == 'RUN_FINISHED'

    snap = await creation_agent_controller.snapshot(task.id, AuthContext())
    step_ids = [item.id for item in snap.activity]
    assert len(step_ids) == len(set(step_ids))
    final_status = next(item for item in snap.activity if item.kind == 'status')
    assert final_status.status == 'completed'
    assert '碑面微光闪烁。' in (final_status.detail or '')


@pytest.mark.asyncio
async def test_assets_extraction_streams_structured_entities_readably_without_json_noise(monkeypatch):
    from services.creation_agent.strict_text import _JsonCreativeStreamProjector

    raw = json.dumps({
        'persons': [{
            'name': '林凡',
            'aliases': ['小凡'],
            'label': '人物',
            'description': '十七岁外门少年，眉眼坚毅。',
            'design': '角色全身三视图，16:9横版构图。',
            'visual_fields': {'服装': '青灰粗布弟子服'},
        }],
        'scenes': [{
            'name': '天衍宗测灵广场',
            'aliases': [],
            'description': '白玉石铺就的宗门广场，中央立着青石测灵碑。',
            'design': '空场景四视图，无人物。',
            'visual_fields': None,
        }],
        'items': [],
    }, ensure_ascii=True)  # force \uXXXX escapes across arbitrary 7-byte chunks

    projector = _JsonCreativeStreamProjector()
    pieces = [projector.feed(raw[idx:idx + 7]) for idx in range(0, len(raw), 7)]
    rendered = ''.join(pieces)
    assert '【林凡】' in rendered
    assert '十七岁外门少年，眉眼坚毅。' in rendered
    assert '【天衍宗测灵广场】' in rendered
    assert '白玉石铺就的宗门广场' in rendered
    assert '"persons"' not in rendered
    assert 'visual_fields' not in rendered
    assert '小凡' not in rendered

