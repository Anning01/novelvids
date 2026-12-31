from types import SimpleNamespace

from pydantic import ValidationError
import pytest

from schemas.creation_agent import AgentConfiguration, LEGACY_AGENT_DEFAULTS, stored_agent_configuration


def test_creation_agent_defaults_use_deepseek_long_context_envelope():
    configuration = AgentConfiguration()

    assert configuration.request_limit is None
    assert configuration.tool_calls_limit is None
    assert configuration.max_targets == 32
    assert configuration.timeout_seconds is None
    assert configuration.working_input_tokens == 840_000
    assert configuration.max_context_characters is None
    assert configuration.context_page_characters == 4_000
    assert configuration.max_output_tokens is None
    assert configuration.total_tokens_limit is None
    assert configuration.compaction_trigger_ratio == 0.70
    assert configuration.compaction_target_ratio == 0.45


def test_creation_agent_accepts_deepseek_published_output_maximum():
    configuration = AgentConfiguration(max_output_tokens=384_000)

    assert configuration.max_output_tokens == 384_000
    with pytest.raises(ValidationError):
        AgentConfiguration(max_output_tokens=384_001)


def test_untouched_legacy_defaults_upgrade_without_overwriting_custom_profiles():
    upgraded = stored_agent_configuration({'enabled': True, **LEGACY_AGENT_DEFAULTS})
    custom = stored_agent_configuration({'enabled': True, **LEGACY_AGENT_DEFAULTS, 'request_limit': 9})

    assert upgraded.enabled is True
    assert upgraded.working_input_tokens == 840_000
    assert upgraded.max_output_tokens is None
    assert custom.request_limit is None  # Retired caps do not survive old snapshots.
    assert custom.working_input_tokens == 12_000


def test_sparse_legacy_defaults_do_not_keep_an_obsolete_character_cap():
    configuration = stored_agent_configuration({
        'enabled': True, 'request_limit': 6, 'tool_calls_limit': 8,
        'max_targets': 8, 'timeout_seconds': 180,
        'max_context_characters': 64000, 'history_runs': 6,
        'max_output_tokens': 8000, 'total_tokens_limit': 100000,
    })
    assert configuration.max_context_characters is None
    assert configuration.enabled
    assert configuration.working_input_tokens == 840000


def test_optional_character_cap_preserves_explicit_admin_values():
    assert AgentConfiguration().max_context_characters is None
    assert AgentConfiguration(max_context_characters=None).max_context_characters is None
    assert AgentConfiguration(max_context_characters=64000).max_context_characters == 64000
    assert stored_agent_configuration({'request_limit': 9, **{key: value for key, value in LEGACY_AGENT_DEFAULTS.items() if key != 'request_limit'}}).max_context_characters == 64000


@pytest.mark.parametrize('assistant_limit,model_limit,expected', [
    (None, None, None), (None, 64000, 64000), (100000, None, 100000),
    (100000, 64000, 64000), (64000, 100000, 64000),
])
def test_only_explicit_model_or_assistant_character_caps_apply(assistant_limit, model_limit, expected):
    assert AgentConfiguration(max_context_characters=assistant_limit).context_character_limit(model_limit) == expected


def test_unconfigured_output_sends_default_without_overriding_explicit_limits():
    from utils.model_limits import (
        clear_learned_model_max_tokens,
        output_token_settings,
        remember_model_max_tokens,
        resolve_rejected_max_tokens,
    )

    clear_learned_model_max_tokens()
    assert AgentConfiguration().output_model_settings() == {'max_tokens': 128000}
    assert AgentConfiguration(max_output_tokens=None).output_model_settings() == {'max_tokens': 128000}
    assert AgentConfiguration().output_model_settings(SimpleNamespace(max_tokens=262144)) == {'max_tokens': 262144}
    assert AgentConfiguration().output_model_settings(SimpleNamespace(max_tokens=12000)) == {'max_tokens': 12000}
    assert AgentConfiguration(max_output_tokens=4000).output_model_settings(SimpleNamespace(max_tokens=12000)) == {'max_tokens': 4000}
    # Platform / sub2API models (e.g. gemini-4-neon, gpt-6.3-astra) MUST also explicitly send 128000 by default
    cat_gemini = SimpleNamespace(
        api_protocol='novelvids',
        scope='studio_platform',
        base_url='https://shortdramas.example/v1',
        api_key='sk-cat',
        model='gemini-4-neon',
        max_tokens=None,
    )
    assert AgentConfiguration().output_model_settings(cat_gemini) == {'max_tokens': 128000}
    assert output_token_settings(cat_gemini) == {'max_tokens': 128000}

    # Adaptive ceiling resolution parses provider caps and combined context-window sums
    err_cap = SimpleNamespace(status_code=400, body={'error': {'message': 'max_tokens must be in [1, 65536]'}})

    class FakeHttpErr(Exception):
        def __init__(self, status_code: int, body: object, msg: str = ''):
            super().__init__(msg or str(body))
            self.status_code = status_code
            self.body = body

    assert resolve_rejected_max_tokens(
        FakeHttpErr(400, {'error': {'message': 'max_tokens must be in [1, 65536]'}}),
        128000,
    ) == (65536, True)
    assert resolve_rejected_max_tokens(
        FakeHttpErr(422, {'detail': 'max_output_tokens: Input should be less than or equal to 64000'}),
        128000,
    ) == (64000, True)
    assert resolve_rejected_max_tokens(
        FakeHttpErr(
            400,
            {
                'error': {
                    'message': (
                        "This model's maximum context length is 131072 tokens. "
                        'However, you requested 148000 tokens (20000 in the messages, 128000 in the completion).'
                    )
                }
            },
        ),
        128000,
    ) == (131072 - 20000 - 512, False)
    assert err_cap.status_code == 400

    remember_model_max_tokens('https://shortdramas.example/v1', 'gemini-4-neon', 65536)
    assert output_token_settings(cat_gemini) == {'max_tokens': 65536}
    clear_learned_model_max_tokens()


@pytest.mark.asyncio
async def test_recorded_agent_model_adapts_when_upstream_rejects_default_128k_max_tokens():
    import httpx
    from pydantic_ai.messages import ModelRequest, UserPromptPart
    from pydantic_ai.models import ModelRequestParameters
    from services.creation_agent.handler import configured_model
    from services.creation_agent.model_boundary import RecordedAgentModel
    from utils.model_limits import clear_learned_model_max_tokens, output_token_settings

    clear_learned_model_max_tokens()
    seen_max_tokens: list[int | None] = []

    def transport(request: httpx.Request) -> httpx.Response:
        payload = __import__('json').loads(request.content)
        mt = payload.get('max_tokens')
        seen_max_tokens.append(mt)
        if mt and mt > 65536:
            return httpx.Response(
                400,
                json={'error': {'message': f'Invalid max_tokens {mt}: maximum supported completion_tokens is 65536'}},
            )
        return httpx.Response(
            200,
            json={
                'id': 'chatcmpl-1',
                'object': 'chat.completion',
                'created': 1,
                'model': 'custom-64k-model',
                'choices': [{'index': 0, 'message': {'role': 'assistant', 'content': '{"summary":"ok"}'}, 'finish_reason': 'stop'}],
                'usage': {'prompt_tokens': 50, 'completion_tokens': 8, 'total_tokens': 58},
            },
        )

    class DummyAgentMessage:
        id = 1
        task_id = None
        conversation_id = 1
        usage = {}
        model_snapshot = {'id': 99, 'model': 'custom-64k-model', 'pricing': {}}

    from unittest.mock import AsyncMock, patch

    cfg = SimpleNamespace(
        id=99,
        api_protocol='novelvids',
        scope='studio_platform',
        text_api='chat_completions',
        base_url='https://cat.example/v1',
        api_key='sk-test',
        model='custom-64k-model',
        max_tokens=None,
        max_context_characters=None,
        supports_json_output=False,
        thinking=None,
        reasoning_effort=None,
    )
    limits = AgentConfiguration()
    async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as http:
        model = configured_model(cfg, limits, structured_output=False, http_client=http)
        recorded = RecordedAgentModel(
            model,
            message=DummyAgentMessage(),
            before_request=AsyncMock(),
            max_characters=None,
            limits=limits,
            manage_context=False,
        )
        with (
            patch.object(recorded, '_checkpoint', AsyncMock()),
            patch.object(recorded, '_save_messages', AsyncMock()),
            patch.object(recorded, '_save_response', AsyncMock()),
        ):
            resp = await recorded.request(
                [ModelRequest(parts=[UserPromptPart('hello')])],
                limits.output_model_settings(cfg),
                ModelRequestParameters(),
            )
            assert resp.parts[0].content == '{"summary":"ok"}'

    assert seen_max_tokens == [128000, 65536]
    # Subsequent requests to the same model automatically start at the learned 65536 ceiling!
    assert output_token_settings(cfg) == {'max_tokens': 65536}
    clear_learned_model_max_tokens()
