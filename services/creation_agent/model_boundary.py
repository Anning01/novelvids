"""Check execution limits and checkpoint each real model request's usage."""

from utils.messages import localized_message

import dataclasses
import time
from datetime import datetime, timezone
from contextlib import asynccontextmanager

from services.creation_agent.context_budget import ContextBudget, wire_size
from services.model_concurrency import model_slots
from schemas.creation_agent import AgentConfiguration
from pydantic_ai.models.wrapper import WrapperModel

from models.creation_agent import AgentMessage
from services.billing.platform import active_model_call, finish_model_call


class ModelOutputLimitError(ValueError):
    """The provider stopped the response at its output limit."""


def main_request_count(calls) -> int:
    """Requests charged against request_limit; summary compression and transient transport drops do not consume it."""
    return sum(
        call.get('phase', 'main') != 'summary' and not call.get('transient_error')
        for call in calls
    )


class RecordedAgentModel(WrapperModel):
    def __init__(self, model, *, message: AgentMessage, before_request, max_characters: int | None,
                 request_limit: int | None = None, total_tokens_limit: int | None = None, limits: AgentConfiguration | None = None, on_compact=None, on_activity=None, repair_root=None, stage='conversation', manage_context=True, repair_attempts=1, repair_tracker=None):
        super().__init__(model)
        self.manage_context = manage_context
        self.message = message
        self.on_activity = on_activity
        self.repair_root = repair_root
        self.stage = stage
        self.repair_attempts = repair_attempts
        self.repair_tracker = repair_tracker
        self.before_request = before_request
        self.max_characters = max_characters
        self.calls = list((message.usage or {}).get("calls", []))
        self.request_limit = request_limit
        self.total_tokens_limit = total_tokens_limit
        self.phase = 'main'
        self.overflow_retried = False
        self.budget = ContextBudget(limits or AgentConfiguration(max_context_characters=max_characters), message, on_compact)
        self.budget.limits = self.budget.limits.model_copy(update={'max_context_characters': max_characters})

    @property
    def main_requests(self) -> int:
        """Requests charged against request_limit; summary compression runs on a separate budget."""
        return main_request_count(self.calls)

    async def _begin(self, messages, parameters):
        await self.before_request()
        if self.phase != 'summary':
            await self._save_messages(messages)
            if self.repair_root:
                from services.creation_agent.reliability import retry_issues, failure_checkpoint, claim_repair
                issues = retry_issues(messages)
                if issues:
                    last_main = next((call for call in reversed(self.calls) if call.get('phase', 'main') != 'summary'), None)
                    if last_main and last_main.get('finish_reason') == 'length' and self.stage != 'remake':
                        await failure_checkpoint(self.repair_root, self.message.id,
                            [{'code': 'output_length'}], stage=self.stage)
                        raise ModelOutputLimitError(localized_message('模型本次输出达到上限，未能完成要求。请在助手设置提高单次输出上限，或切换模型后重试。'))
                    if self.repair_tracker is None:
                        await failure_checkpoint(self.repair_root, self.message.id, issues, stage=self.stage)
                        await claim_repair(self.repair_root, issues, attempts=self.repair_attempts)
            if self.repair_tracker is not None:
                self.repair_tracker.raise_if_exhausted()
        if self.request_limit is not None and self.main_requests >= self.request_limit:
            raise ValueError(localized_message('本轮模型调用次数已达到配置上限'))
        used = sum(call.get('usage', {}).get('input_tokens', 0) + call.get('usage', {}).get('output_tokens', 0) for call in self.calls)
        if self.total_tokens_limit is not None and used >= self.total_tokens_limit:
            raise ValueError(localized_message('本轮 token 消耗已达到配置上限'))
        report = wire_size(messages, parameters)
        if self.max_characters is not None and report['total_characters'] > self.max_characters:
            raise ValueError(localized_message('上下文超过配置上限，请分段读取当前对象'))
        call = {"index": len(self.calls) + 1, "status": "in_progress", "usage_reported": False,
                "started_at": datetime.now(timezone.utc).isoformat(), "phase": self.phase, "context": self.budget.report(messages, parameters)}
        self.calls.append(call)
        await self._checkpoint()
        if self.on_activity:
            await self.on_activity(call)
        return call, time.monotonic()

    async def _finish(self, call, started, usage, completed, finish_reason=None):
        call.update(status="completed" if completed else "failed", finished_at=datetime.now(timezone.utc).isoformat(), duration_seconds=round(time.monotonic() - started, 3))
        if finish_reason is not None:
            call['finish_reason'] = finish_reason
        if usage is not None:
            call["usage"] = dataclasses.asdict(usage)
            call["usage_reported"] = bool(usage.input_tokens or usage.output_tokens)
            call["cache_usage_reported"] = bool(usage.details.get('cache_usage_reported', False) or usage.cache_read_tokens or usage.cache_write_tokens)
            self.budget.observe(call['context'], usage)
        await finish_model_call(call, completed=completed, usage=call.get('usage'), duration=call['duration_seconds'])
        await self._checkpoint()
        if self.on_activity:
            await self.on_activity(call)

    async def _checkpoint(self):
        usage = {
            **(self.message.usage or {}),
            "calls": self.calls,
            "requests": len(self.calls),
            "missing_usage": any(not call["usage_reported"] for call in self.calls),
            "input_tokens": sum(call.get("usage", {}).get("input_tokens", 0) for call in self.calls),
            "output_tokens": sum(call.get("usage", {}).get("output_tokens", 0) for call in self.calls),
        }
        usage.update(
            cache_read_tokens=sum(c.get('usage', {}).get('cache_read_tokens', 0) for c in self.calls),
            cache_write_tokens=sum(c.get('usage', {}).get('cache_write_tokens', 0) for c in self.calls),
            cache_usage_reported=bool(self.calls) and all(c.get('cache_usage_reported', False) for c in self.calls),
            summary_requests=sum(c.get('phase') == 'summary' for c in self.calls),
            summary_input_tokens=sum(c.get('usage', {}).get('input_tokens', 0) for c in self.calls if c.get('phase') == 'summary'),
            summary_output_tokens=sum(c.get('usage', {}).get('output_tokens', 0) for c in self.calls if c.get('phase') == 'summary'),
            compactions=self.budget.compactions,
        )
        pricing = (getattr(self.message, 'model_snapshot', None) or {}).get('pricing') or {}
        usage['cache_price_configured'] = pricing.get('cache_input_price_per_1m') is not None
        self.message.usage = usage
        await AgentMessage.filter(id=self.message.id).update(usage=usage)

    async def _save_messages(self, messages):
        from services.creation_agent.skill_execution import _audit_messages
        await AgentMessage.filter(id=self.message.id).update(native_messages=_audit_messages(messages))

    async def _save_response(self, call, response):
        from models.agent_operation import AgentOperation
        from services.creation_agent.skill_execution import _audit_messages
        if getattr(self.message, 'task_id', None):
            # Retry-history compaction must never erase the original response.
            await AgentOperation.update_or_create(task_id=self.message.task_id,
                key=f'model-response:{self.message.id}:{call["index"]}',
                defaults={'state': 'completed', 'result': {'messages': _audit_messages([response]),
                    'stage': self.stage, 'call_index': call['index']}})

    def _is_context_overflow(self, exc):
        from pydantic_ai.exceptions import ModelHTTPError
        from openai import BadRequestError
        if not isinstance(exc, (ModelHTTPError, BadRequestError)) or getattr(exc, 'status_code', None) not in (400, 413):
            return False
        body = str(getattr(exc, 'body', '')).lower()
        return any(code in body for code in ('context_length_exceeded', 'context_window_exceeded', 'maximum context length'))

    def _current_output_limit(self, model_settings) -> int | None:
        if isinstance(model_settings, dict) and isinstance(model_settings.get('max_tokens'), int):
            return model_settings['max_tokens']
        wrapped_settings = getattr(self.wrapped, 'settings', None)
        if isinstance(wrapped_settings, dict) and isinstance(wrapped_settings.get('max_tokens'), int):
            return wrapped_settings['max_tokens']
        return None

    def _adjust_rejected_output_limit(self, exc: BaseException, model_settings):
        from utils.model_limits import remember_model_max_tokens, resolve_rejected_max_tokens

        attempted = self._current_output_limit(model_settings)
        resolved = resolve_rejected_max_tokens(exc, attempted)
        if resolved is None:
            return None
        new_limit, cacheable = resolved
        if cacheable:
            provider = getattr(self.wrapped, '_provider', None)
            base_url = getattr(provider, 'base_url', None)
            model_name = getattr(self.wrapped, 'model_name', None) or (
                (getattr(self.message, 'model_snapshot', None) or {}).get('model')
            )
            remember_model_max_tokens(str(base_url) if base_url else None, model_name, new_limit)
        return {**(model_settings or {}), 'max_tokens': new_limit}

    async def request(self, messages, model_settings, model_request_parameters):
        import asyncio
        from services.creation_agent.deep_model import _is_transient_stream_drop

        messages = await self.budget.prepare(messages, model_request_parameters) if self.manage_context else messages
        transient_attempts = 0
        max_transient_attempts = 4
        output_clamp_attempts = 0
        while True:
            call = billing_context = None
            response = None
            try:
                async with model_slots.hold((getattr(self.message, 'model_snapshot', None) or {}).get('id')):
                    call, started = await self._begin(messages, model_request_parameters)
                    billing_context = active_model_call.set((self.message, call))
                    candidate = await self.wrapped.request(messages, model_settings, model_request_parameters)
                    if (
                        not getattr(candidate, 'parts', None)
                        and getattr(candidate, 'finish_reason', None) not in {'length', 'content_filter'}
                    ):
                        raise RuntimeError('Streamed response ended without content or tool calls')
                    response = candidate
                    return response
            except Exception as exc:
                if output_clamp_attempts < 4:
                    adjusted_settings = self._adjust_rejected_output_limit(exc, model_settings)
                    if adjusted_settings is not None:
                        output_clamp_attempts += 1
                        if call is not None:
                            call['transient_error'] = True
                        model_settings = adjusted_settings
                        continue
                if self.manage_context and not self.overflow_retried and self._is_context_overflow(exc):
                    self.overflow_retried = True
                    messages = await self.budget.prepare(messages, model_request_parameters, force=True)
                    continue
                transient_attempts += 1
                if transient_attempts < max_transient_attempts and _is_transient_stream_drop(exc):
                    if call is not None:
                        call['transient_error'] = True
                    await asyncio.sleep(min(4.0, 1.0 * transient_attempts))
                    continue
                raise
            finally:
                if billing_context is not None:
                    active_model_call.reset(billing_context)
                if response is not None and self.phase != 'summary':
                    await self._save_response(call, response)
                if call is not None:
                    await self._finish(call, started, response.usage if response else None, response is not None,
                                       response.finish_reason if response else None)
                if response is not None and self.phase != 'summary':
                    await self._save_messages([*messages, response])

    @asynccontextmanager
    async def request_stream(self, messages, model_settings, model_request_parameters, run_context=None):
        messages = await self.budget.prepare(messages, model_request_parameters) if self.manage_context else messages
        output_clamp_attempts = 0
        while True:
            call = billing_context = None
            response = None
            entered = completed = False
            try:
                async with model_slots.hold((getattr(self.message, 'model_snapshot', None) or {}).get('id')):
                    call, started = await self._begin(messages, model_request_parameters)
                    billing_context = active_model_call.set((self.message, call))
                    async with self.wrapped.request_stream(messages, model_settings, model_request_parameters, run_context) as response:
                        entered = True
                        yield response
                    completed = True
                return
            except Exception as exc:
                if not entered and output_clamp_attempts < 4:
                    adjusted_settings = self._adjust_rejected_output_limit(exc, model_settings)
                    if adjusted_settings is not None:
                        output_clamp_attempts += 1
                        if call is not None:
                            call['transient_error'] = True
                        model_settings = adjusted_settings
                        continue
                # Once streaming starts the caller may have seen tool deltas.
                # Never replay a partially consumed model response.
                if not self.manage_context or entered or self.overflow_retried or not self._is_context_overflow(exc):
                    raise
                self.overflow_retried = True
                messages = await self.budget.prepare(messages, model_request_parameters, force=True)
            finally:
                if billing_context is not None:
                    active_model_call.reset(billing_context)
                if response is not None and self.phase != 'summary':
                    await self._save_response(call, response.get())
                if call is not None:
                    await self._finish(call, started, response.usage() if response else None, completed,
                                       response.finish_reason if response else None)
                if response is not None and self.phase != 'summary':
                    await self._save_messages([*messages, response.get()])
