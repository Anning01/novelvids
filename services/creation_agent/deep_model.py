"""LangChain model interface over the application's existing authorized usage boundary."""

import asyncio
import json
import math
from contextvars import ContextVar
from collections.abc import AsyncIterator

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages.utils import count_tokens_approximately
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage, SystemMessage, ToolMessage, message_chunk_to_message
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from langchain_core.utils.function_calling import convert_to_openai_tool
from pydantic import Field
from pydantic_ai.messages import (
    ModelRequest, ModelResponse, PartStartEvent, PartDeltaEvent, SystemPromptPart,
    RetryPromptPart, TextPart, TextPartDelta, ToolCallPart, ToolCallPartDelta, ToolReturnPart, UserPromptPart,
)
from pydantic_ai.models import ModelRequestParameters
from pydantic_ai.tools import ToolDefinition

from services.creation_agent.model_boundary import RecordedAgentModel
from services.creation_agent.tool_policy import is_observation_tool


_internal_call = ContextVar('deep_agent_internal_call', default=False)

def internal_call(config):
    metadata = (config or {}).get('metadata', {})
    return bool(metadata.get('lc_internal_call') or metadata.get('lc_source') == 'summarization')

def native_messages(messages):
    result = []
    pending_tool_calls: list[tuple[str, str]] = []

    def _flush_orphaned_tool_calls():
        if not pending_tool_calls:
            return
        result.append(
            ModelRequest(
                parts=[
                    ToolReturnPart(
                        tool_name=t_name,
                        content="[上次工具调用已中止]",
                        tool_call_id=t_id,
                    )
                    for t_id, t_name in pending_tool_calls
                ]
            )
        )
        pending_tool_calls.clear()

    for message in messages:
        if isinstance(message, SystemMessage):
            _flush_orphaned_tool_calls()
            result.append(ModelRequest(parts=[SystemPromptPart(message.text)]))
        elif isinstance(message, HumanMessage):
            _flush_orphaned_tool_calls()
            result.append(ModelRequest(parts=[UserPromptPart(message.text)]))
        elif isinstance(message, AIMessage):
            _flush_orphaned_tool_calls()
            parts = [TextPart(message.text)] if message.text else []
            parts.extend(ToolCallPart(call['name'], call['args'], call['id']) for call in message.tool_calls)
            if parts:
                result.append(ModelResponse(parts=parts))
                pending_tool_calls.extend((call['id'], call['name']) for call in message.tool_calls)
        elif isinstance(message, ToolMessage):
            pending_tool_calls[:] = [(t_id, t_name) for t_id, t_name in pending_tool_calls if t_id != message.tool_call_id]
            is_write_retry = message.status == 'error' and not is_observation_tool(message.name)
            part = (RetryPromptPart(content=message.content, tool_name=message.name, tool_call_id=message.tool_call_id)
                    if is_write_retry else ToolReturnPart(tool_name=message.name or '', content=message.content, tool_call_id=message.tool_call_id))
            result.append(ModelRequest(parts=[part]))
    _flush_orphaned_tool_calls()
    return result


def request_parameters(tools):
    functions = [convert_to_openai_tool(tool)['function'] for tool in tools]
    return ModelRequestParameters(function_tools=[ToolDefinition(
        name=tool['name'], description=tool.get('description', ''), parameters_json_schema=tool.get('parameters', {}),
    ) for tool in functions], allow_text_output=True)


def working_context_tokens(messages, *, tools=None, token_budget, character_limit):
    """Map both configured budgets onto the SDK counter; the SDK still chooses compaction."""
    tokens = count_tokens_approximately(messages, tools=tools)
    if character_limit is None:
        return tokens
    from services.creation_agent.context_budget import wire_size
    characters = wire_size(native_messages(messages), request_parameters(tools or []))['total_characters']
    return max(tokens, math.ceil(characters * token_budget / character_limit))


def _repair_unescaped_json_quotes(raw: str) -> str | None:
    """Repair unescaped inner quotes, control newlines, and trailing commas in LLM tool JSON."""
    out: list[str] = []
    containers: list[str] = []
    expecting_key = False
    in_string = False
    string_is_key = False
    escaped = False
    length = len(raw)

    def _drop_trailing_comma() -> None:
        idx_out = len(out) - 1
        while idx_out >= 0 and out[idx_out] in {' ', '\t', '\r', '\n'}:
            idx_out -= 1
        if idx_out >= 0 and out[idx_out] == ',':
            out.pop(idx_out)

    for idx, ch in enumerate(raw):
        if not in_string:
            if ch == '"':
                in_string = True
                string_is_key = expecting_key
                out.append(ch)
            elif ch == '{':
                containers.append('{')
                expecting_key = True
                out.append(ch)
            elif ch == '[':
                containers.append('[')
                expecting_key = False
                out.append(ch)
            elif ch in {'}', ']'}:
                _drop_trailing_comma()
                if containers:
                    containers.pop()
                expecting_key = False
                out.append(ch)
            elif ch == ':':
                expecting_key = False
                out.append(ch)
            elif ch == ',':
                expecting_key = bool(containers and containers[-1] == '{')
                out.append(ch)
            else:
                out.append(ch)
            continue
        if escaped:
            escaped = False
            out.append(ch)
            continue
        if ch == '\\':
            escaped = True
            out.append(ch)
        elif ch == '\n':
            out.append('\\n')
        elif ch == '\r':
            out.append('\\r')
        elif ch == '\t':
            out.append('\\t')
        elif ch == '"':
            probe = idx + 1
            while probe < length and raw[probe] in ' \t\r\n':
                probe += 1
            next_char = raw[probe] if probe < length else ''
            closes_string = False
            if string_is_key:
                closes_string = next_char == ':'
            elif next_char in {'', '}', ']'}:
                closes_string = True
            elif next_char == ',':
                probe2 = probe + 1
                while probe2 < length and raw[probe2] in ' \t\r\n':
                    probe2 += 1
                after_comma = raw[probe2] if probe2 < length else ''
                if containers and containers[-1] == '{':
                    closes_string = after_comma in {'"', '}'}
                else:
                    closes_string = (
                        after_comma in {'"', '{', '[', ']', '-'}
                        or after_comma.isdigit()
                        or raw[probe2:].startswith(('true', 'false', 'null'))
                    )
            if closes_string:
                in_string = False
                expecting_key = False
                out.append('"')
            else:
                out.append('\\"')
        else:
            out.append(ch)
    candidate = ''.join(out)
    try:
        parsed = json.loads(candidate)
    except json.JSONDecodeError:
        return None
    return candidate if isinstance(parsed, dict) else None


def _is_transient_stream_drop(exc: BaseException) -> bool:
    import httpx
    from openai import APIConnectionError, APITimeoutError, InternalServerError, RateLimitError
    from pydantic_ai.exceptions import ModelHTTPError

    lowered = str(exc).lower()
    if any(
        permanent in lowered
        for permanent in (
            'no available accounts',
            'incorrect api key',
            'invalid_api_key',
            'insufficient_quota',
            'model_not_found',
            'content_filter',
        )
    ):
        return False
    if isinstance(exc, ModelHTTPError) and getattr(exc, 'status_code', None) in {408, 429, 500, 502, 503, 504}:
        return True
    if isinstance(
        exc,
        (
            httpx.RemoteProtocolError,
            httpx.ReadError,
            httpx.ConnectError,
            httpx.ReadTimeout,
            httpx.WriteError,
            httpx.PoolTimeout,
            APIConnectionError,
            APITimeoutError,
            InternalServerError,
            RateLimitError,
        ),
    ):
        return True
    return any(
        marker in lowered
        for marker in (
            'incomplete chunked read',
            'peer closed connection',
            'server disconnected',
            'connection reset by peer',
            'broken pipe',
            'remoteprotocolerror',
            'stream was interrupted',
            'upstream response stream error',
            'upstream response failed',
            'upstream service temporarily',
            'upstream request failed',
            'service temporarily unavailable',
            'concurrency limit exceeded',
            'streamed response ended without content',
            'bad gateway',
            'gateway timeout',
            'unexpected eof',
            'connection closed',
        )
    )


def _finalize_tool_args_json(entry: dict) -> str:
    if not entry['args_parts'] and 'dict_args' in entry:
        return json.dumps(entry['dict_args'], ensure_ascii=False)
    raw = ''.join(entry['args_parts']).strip()
    if not raw:
        return json.dumps(entry.get('dict_args') or {}, ensure_ascii=False)
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            return raw
        return json.dumps({'__json_decode_error__': '工具参数顶层必须是 JSON 对象'}, ensure_ascii=False)
    except json.JSONDecodeError as error:
        repaired = _repair_unescaped_json_quotes(raw)
        if repaired is not None:
            return repaired
        return json.dumps({'__json_decode_error__': str(error)}, ensure_ascii=False)


class RecordedChatModel(BaseChatModel):
    """Delegate HTTP, authorization, auditing and token accounting without another model client."""

    recorded: RecordedAgentModel = Field(exclude=True, repr=False)
    settings: dict = Field(default_factory=dict)
    profile: dict = Field(default_factory=dict)

    @property
    def _llm_type(self):
        return 'novelvids-recorded'

    def bind_tools(self, tools, **kwargs):
        return self.bind(tools=[convert_to_openai_tool(tool) for tool in tools], **kwargs)

    async def ainvoke(self, input, config=None, **kwargs):
        token = _internal_call.set(internal_call(config))
        try:
            return await super().ainvoke(input, config, **kwargs)
        finally:
            _internal_call.reset(token)

    async def astream(self, input, config=None, **kwargs):
        token = _internal_call.set(internal_call(config))
        try:
            async for chunk in super().astream(input, config, **kwargs):
                yield chunk
        finally:
            _internal_call.reset(token)

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        raise RuntimeError('Creation agents use the asynchronous model boundary')

    async def _agenerate(self, messages, stop=None, run_manager=None, **kwargs):
        combined = None
        async for chunk in self._astream(messages, stop=stop, run_manager=run_manager, **kwargs):
            combined = chunk.message if combined is None else combined + chunk.message
        return ChatResult(generations=[ChatGeneration(message=message_chunk_to_message(combined))])

    async def _astream(self, messages, stop=None, run_manager=None, **kwargs) -> AsyncIterator[ChatGenerationChunk]:
        parameters = request_parameters(kwargs.get('tools', []))
        previous_phase = self.recorded.phase
        metadata = getattr(run_manager, 'metadata', None) or {}
        internal = _internal_call.get() or bool(metadata.get('lc_internal_call') or metadata.get('lc_source') == 'summarization')
        if internal:
            self.recorded.phase = 'summary'
            self.recorded.budget.compactions += 1
            if self.recorded.budget.on_compact:
                await self.recorded.budget.on_compact()
        settings = dict(self.settings)
        if internal:
            settings['max_tokens'] = min(self.recorded.budget.limits.summary_output_tokens,
                settings.get('max_tokens') or self.recorded.budget.limits.summary_output_tokens)
        try:
            native_msgs = native_messages(messages)
            already_yielded_text = ''
            max_attempts = 4
            for attempt in range(1, max_attempts + 1):
                buffered_tool_calls: dict[int, dict] = {}
                retry_text_parts: list[str] = []
                buffering_retry_text = bool(already_yielded_text)
                try:
                    async with self.recorded.request_stream(native_msgs, settings, parameters) as response:
                        async for event in response:
                            text_piece: str | None = None
                            if isinstance(event, PartStartEvent):
                                if isinstance(event.part, TextPart) and event.part.content:
                                    text_piece = event.part.content
                                elif isinstance(event.part, ToolCallPart):
                                    entry = buffered_tool_calls.setdefault(
                                        event.index, {'name': '', 'args_parts': [], 'id': None}
                                    )
                                    if event.part.tool_name:
                                        entry['name'] = event.part.tool_name
                                    if event.part.tool_call_id:
                                        entry['id'] = event.part.tool_call_id
                                    if isinstance(event.part.args, dict):
                                        entry['dict_args'] = event.part.args
                                    elif isinstance(event.part.args, str) and event.part.args:
                                        entry['args_parts'].append(event.part.args)
                            elif isinstance(event, PartDeltaEvent):
                                if isinstance(event.delta, TextPartDelta) and event.delta.content_delta:
                                    text_piece = event.delta.content_delta
                                elif isinstance(event.delta, ToolCallPartDelta):
                                    entry = buffered_tool_calls.setdefault(
                                        event.index, {'name': '', 'args_parts': [], 'id': None}
                                    )
                                    if event.delta.tool_name_delta:
                                        entry['name'] += event.delta.tool_name_delta
                                    if event.delta.tool_call_id and not entry['id']:
                                        entry['id'] = event.delta.tool_call_id
                                    args = event.delta.args_delta
                                    if isinstance(args, dict):
                                        entry['dict_args'] = {**(entry.get('dict_args') or {}), **args}
                                    elif isinstance(args, str) and args:
                                        entry['args_parts'].append(args)
                            # ThinkingPart and encrypted/provider reasoning are never public message content.
                            if text_piece:
                                if buffering_retry_text:
                                    retry_text_parts.append(text_piece)
                                else:
                                    already_yielded_text += text_piece
                                    yield ChatGenerationChunk(message=AIMessageChunk(content=text_piece))
                        if buffering_retry_text and not buffered_tool_calls and retry_text_parts:
                            full_retry = ''.join(retry_text_parts)
                            tail = (
                                full_retry[len(already_yielded_text):]
                                if full_retry.startswith(already_yielded_text)
                                else ('\n\n' + full_retry)
                            )
                            if tail:
                                already_yielded_text += tail
                                yield ChatGenerationChunk(message=AIMessageChunk(content=tail))
                        if buffered_tool_calls:
                            yield ChatGenerationChunk(
                                message=AIMessageChunk(
                                    content='',
                                    tool_call_chunks=[
                                        {
                                            'name': entry['name'],
                                            'args': _finalize_tool_args_json(entry),
                                            'id': entry['id'],
                                            'index': idx,
                                        }
                                        for idx, entry in buffered_tool_calls.items()
                                    ],
                                )
                            )
                        usage = response.usage()
                        yield ChatGenerationChunk(message=AIMessageChunk(content='', usage_metadata={
                            'input_tokens': usage.input_tokens, 'output_tokens': usage.output_tokens,
                            'total_tokens': usage.input_tokens + usage.output_tokens,
                        }, response_metadata={'finish_reason': response.finish_reason, 'model_provider': self._llm_type}))
                    if not internal and response.finish_reason == 'length':
                        raise ValueError('模型本次输出达到上限，未能完成要求')
                    if not internal and not already_yielded_text and not retry_text_parts and not buffered_tool_calls:
                        raise RuntimeError('Streamed response ended without content or tool calls')
                    break
                except Exception as exc:
                    if attempt < max_attempts and _is_transient_stream_drop(exc):
                        if self.recorded.calls:
                            self.recorded.calls[-1]['transient_error'] = True
                        await asyncio.sleep(min(4.0, 1.0 * attempt))
                        continue
                    raise
        finally:
            self.recorded.phase = previous_phase
