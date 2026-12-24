"""Preserve standard Chat Completions totals across usage-library versions."""

import httpx
from dataclasses import replace

from openai.types import CompletionUsage
from openai.types.chat import ChatCompletion, ChatCompletionChunk
from pydantic_ai.models.openai import OpenAIChatModel, OpenAIStreamedResponse, OpenAIResponsesModel, OpenAIResponsesStreamedResponse
from pydantic_ai.models import ModelRequestParameters
from pydantic_ai.settings import ModelSettings
from pydantic_ai.usage import RequestUsage
from pydantic_ai.messages import PartStartEvent, PartDeltaEvent, ThinkingPart, ThinkingPartDelta
from services.llm.usage import completion_cache_usage


def preserve_responses_usage(mapped, raw):
    if raw is not None:
        mapped.input_tokens = raw.input_tokens
        mapped.output_tokens = raw.output_tokens
        if raw.input_tokens_details is not None:
            mapped.cache_read_tokens = raw.input_tokens_details.cached_tokens
            mapped.details['cache_usage_reported'] = 1
    return mapped


class UsagePreservingResponsesStream(OpenAIResponsesStreamedResponse):
    def _map_usage(self, response):
        return preserve_responses_usage(super()._map_usage(response), response.usage)

    async def _get_event_iterator(self):
        from openai.types import responses

        original_response = self._response

        async def _checked_chunks():
            async for chunk in original_response:
                chunk_type = getattr(chunk, 'type', None)
                if chunk_type in {'response.queued', 'response.audio.done'}:
                    continue
                if isinstance(chunk, responses.ResponseErrorEvent):
                    detail = (chunk.message or chunk.code or 'Upstream stream error').strip()
                    raise RuntimeError(f'Upstream response stream error: {detail}')
                if isinstance(chunk, responses.ResponseFailedEvent):
                    self._usage += self._map_usage(chunk.response)
                    err = getattr(chunk.response, 'error', None)
                    code = getattr(err, 'code', None) or ''
                    detail = (getattr(err, 'message', None) or code or 'Upstream response failed').strip()
                    raise RuntimeError(f'Upstream response failed ({code}): {detail}')
                if isinstance(chunk, responses.ResponseIncompleteEvent):
                    self._usage += self._map_usage(chunk.response)
                    reason = getattr(getattr(chunk.response, 'incomplete_details', None), 'reason', None) or 'incomplete'
                    if 'max_output_tokens' in reason or 'length' in reason:
                        self.provider_details = {**(self.provider_details or {}), 'finish_reason': reason}
                        self.finish_reason = 'length'
                        continue
                    if 'content_filter' in reason:
                        self.provider_details = {**(self.provider_details or {}), 'finish_reason': reason}
                        self.finish_reason = 'content_filter'
                        continue
                    raise RuntimeError(f'Upstream response stream was interrupted ({reason})')
                yield chunk

        self._response = _checked_chunks()
        async for event in super()._get_event_iterator():
            # The SDK stores emitted reasoning_text separately from summaries.
            # Project its plaintext for live display without changing native history.
            if isinstance(event, PartStartEvent) and isinstance(event.part, ThinkingPart) and not event.part.content:
                text = ''.join((event.part.provider_details or {}).get('raw_content') or [])
                if text:
                    event = replace(event, part=replace(event.part, content=text))
            elif isinstance(event, PartDeltaEvent) and isinstance(event.delta, ThinkingPartDelta) and not event.delta.content_delta:
                details = event.delta.provider_details
                details = details(None) if callable(details) else details
                text = ''.join((details or {}).get('raw_content') or [])
                if text:
                    event = replace(event, delta=replace(event.delta, content_delta=text))
            yield event
        if self.finish_reason is None and not getattr(self, '_refusal_text', None):
            raise RuntimeError('Upstream response stream was interrupted before completion')


class UsagePreservingResponsesModel(OpenAIResponsesModel):
    async def _map_messages(self, messages, model_settings, model_request_parameters):
        from openai import omit as OMIT
        from openai.types import responses

        instructions, openai_messages = await super()._map_messages(messages, model_settings, model_request_parameters)
        extra_body = (model_settings or {}).get('extra_body') or {}
        text_cfg = extra_body.get('text') if isinstance(extra_body, dict) else None
        fmt = text_cfg.get('format') if isinstance(text_cfg, dict) else None
        if (
            isinstance(fmt, dict)
            and fmt.get('type') == 'json_object'
            and model_request_parameters.output_mode != 'prompted'
        ):
            # Responses API requires the word "json" inside input messages (not only top-level instructions).
            if isinstance(instructions, str) and instructions:
                content = instructions if 'json' in instructions.lower() else f'{instructions}\nReturn valid JSON.'
                system_prompt_count = sum(1 for m in openai_messages if m.get('role') == 'system')
                openai_messages.insert(
                    system_prompt_count,
                    responses.EasyInputMessageParam(role='system', content=content),
                )
                instructions = OMIT
            elif not any('json' in str(m.get('content', '')).lower() for m in openai_messages):
                openai_messages.insert(
                    0,
                    responses.EasyInputMessageParam(role='system', content='Return valid JSON.'),
                )
        return instructions, openai_messages

    def _process_response(self, response, model_settings, model_request_parameters):
        result = super()._process_response(response, model_settings, model_request_parameters)
        preserve_responses_usage(result.usage, response.usage)
        return result

    async def _process_streamed_response(self, response, model_settings, model_request_parameters):
        from openai.types import responses
        from pydantic_ai import _utils
        from pydantic_ai.exceptions import UnexpectedModelBehavior

        peekable_response = _utils.PeekableAsyncStream(response)
        first_chunk = await peekable_response.peek()
        if isinstance(first_chunk, _utils.Unset):
            raise UnexpectedModelBehavior('Streamed response ended without content or tool calls')

        if isinstance(first_chunk, responses.ResponseErrorEvent):
            detail = (first_chunk.message or first_chunk.code or 'Upstream stream error').strip()
            raise UnexpectedModelBehavior(detail)
        if isinstance(first_chunk, responses.ResponseFailedEvent):
            err = getattr(first_chunk.response, 'error', None)
            detail = (getattr(err, 'message', None) or getattr(err, 'code', None) or 'Upstream response failed').strip()
            raise UnexpectedModelBehavior(detail)

        chunk_response = getattr(first_chunk, 'response', None)
        model_name = getattr(chunk_response, 'model', None) or self.model_name
        created_at = getattr(chunk_response, 'created_at', None)
        return UsagePreservingResponsesStream(
            model_request_parameters=model_request_parameters,
            _model_name=model_name,
            _model_settings=model_settings,
            _response=peekable_response,
            _provider_name=self._provider.name,
            _provider_url=self._provider.base_url,
            _provider_timestamp=_utils.number_to_datetime(created_at) if created_at else None,
        )


def preserve_chat_usage(mapped: RequestUsage, raw: CompletionUsage | None) -> RequestUsage:
    # genai-prices can emit fields absent from this Pydantic AI version (e.g.
    # output_reasoning_tokens), causing its extractor to return zero totals.
    # Standard provider totals remain authoritative; reasoning is already part
    # of completion_tokens and must not be charged a second time.
    if raw is not None:
        mapped.input_tokens = raw.prompt_tokens
        mapped.output_tokens = raw.completion_tokens
        cache = completion_cache_usage(raw)
        if cache:
            mapped.cache_read_tokens = cache['cache_read_tokens']
            mapped.details['cache_usage_reported'] = 1
        elif mapped.cache_read_tokens:
            mapped.details['cache_usage_reported'] = 1
    return mapped


class StrictUsagePreservingStreamedResponse(OpenAIStreamedResponse):
    def _map_usage(self, response: ChatCompletionChunk) -> RequestUsage:
        return preserve_chat_usage(super()._map_usage(response), response.usage)


class UsagePreservingStreamedResponse(StrictUsagePreservingStreamedResponse):
    async def _get_event_iterator(self):
        try:
            async for event in super()._get_event_iterator():
                yield event
        except httpx.RemoteProtocolError:
            # A provider finish marker confirms the content ended; a missing HTTP
            # trailer must not discard it. Schema/content validation still runs.
            if self.finish_reason not in {'stop', 'tool_call'}:
                raise
            self.provider_details = {**(self.provider_details or {}), 'stream_transport_interrupted': True}


class UsagePreservingChatModel(OpenAIChatModel):
    """Use the SDK's documented response hooks without replacing its tool loop."""

    strict_streaming = False

    async def _map_video_url_item(self, item):
        return {"type": "video_url", "video_url": {"url": item.url, **(item.vendor_metadata or {})}}

    async def _map_binary_content_item(self, item):
        if item.media_type.startswith("video/"):
            # Preserve the existing OpenAI-compatible video-input contract.
            metadata = item.vendor_metadata or {}
            video = {"url": item.data_uri}
            if "fps" in metadata:
                video["fps"] = metadata["fps"]
            return {"type": "video_url", "video_url": video}
        return await super()._map_binary_content_item(item)

    def prepare_request(self, model_settings: ModelSettings | None, model_request_parameters: ModelRequestParameters):
        settings, parameters = super().prepare_request(model_settings, model_request_parameters)
        settings = dict(settings or {})
        # Match the existing services.llm Chat Completions contract. Pydantic AI
        # renames this to max_completion_tokens, which compatible endpoints can
        # silently ignore. Keep the cap under its original wire parameter.
        output_limit = settings.pop('max_tokens', None)
        if output_limit is not None:
            settings['extra_body'] = {**settings.get('extra_body', {}), 'max_tokens': output_limit}
        return settings, parameters

    @property
    def _streamed_response_cls(self) -> type[OpenAIStreamedResponse]:
        return StrictUsagePreservingStreamedResponse if self.strict_streaming else UsagePreservingStreamedResponse

    def _map_usage(self, response: ChatCompletion) -> RequestUsage:
        return preserve_chat_usage(super()._map_usage(response), response.usage)
