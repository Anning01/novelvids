"""Universal 128K output-token default with adaptive per-model ceiling fallback."""

from __future__ import annotations

import re

DEFAULT_OUTPUT_TOKENS = 128_000
MIN_ADAPTIVE_OUTPUT_TOKENS = 4_096
STANDARD_OUTPUT_TIERS = (65_536, 64_000, 32_768, 16_384, 8_192, 4_096)

_OUTPUT_PARAM_MARKERS = (
    "max_tokens",
    "max_output_tokens",
    "max_completion_tokens",
    "completion_tokens",
    "output_tokens",
    "in the completion",
    "for completion",
)
_CONTEXT_SUM_MARKERS = (
    "maximum context length",
    "context_length_exceeded",
    "context length",
    "context window",
)

# Process-local cache of discovered provider output-token ceilings: (base_url, model) -> max_tokens.
_learned_model_ceilings: dict[tuple[str, str], int] = {}


def _model_cache_key(base_url: str | None, model_name: str | None) -> tuple[str, str] | None:
    url = (base_url or "").strip().rstrip("/").lower()
    model = (model_name or "").strip()
    if not model:
        return None
    return (url, model)


def remember_model_max_tokens(base_url: str | None, model_name: str | None, limit: int) -> None:
    key = _model_cache_key(base_url, model_name)
    if key is None or limit < MIN_ADAPTIVE_OUTPUT_TOKENS:
        return
    previous = _learned_model_ceilings.get(key)
    if previous is None or limit < previous:
        _learned_model_ceilings[key] = limit


def clear_learned_model_max_tokens() -> None:
    _learned_model_ceilings.clear()


def output_token_settings(model_config, task_limit: int | None = None) -> dict[str, int]:
    explicit = [
        value
        for value in (getattr(model_config, "max_tokens", None), task_limit)
        if value is not None
    ]
    if explicit:
        return {"max_tokens": min(explicit)}
    default_limit = DEFAULT_OUTPUT_TOKENS
    if model_config is not None:
        key = _model_cache_key(
            getattr(model_config, "base_url", None),
            getattr(model_config, "model", None),
        )
        if key is not None and key in _learned_model_ceilings:
            default_limit = min(default_limit, _learned_model_ceilings[key])
    return {"max_tokens": default_limit}


def _next_tier_below(attempted: int) -> int | None:
    for tier in STANDARD_OUTPUT_TIERS:
        if tier < attempted:
            return tier
    return None


def _error_status_and_text(exc: BaseException) -> tuple[int | None, str]:
    status = getattr(exc, "status_code", None)
    if status is None and hasattr(exc, "response"):
        status = getattr(getattr(exc, "response", None), "status_code", None)
    parts = [str(exc)]
    body = getattr(exc, "body", None)
    if body is not None:
        parts.append(str(body))
    return status, " ".join(parts)


def resolve_rejected_max_tokens(
    exc: BaseException,
    attempted_limit: int | None,
) -> tuple[int, bool] | None:
    """Inspect a 400/422 rejection and return `(new_max_tokens, cacheable_for_model)` if caused by output limit."""
    if attempted_limit is None or attempted_limit <= MIN_ADAPTIVE_OUTPUT_TOKENS:
        return None
    status, text = _error_status_and_text(exc)
    if status not in {400, 422}:
        return None
    lowered = text.lower()
    mentions_output = any(marker in lowered for marker in _OUTPUT_PARAM_MARKERS)
    mentions_context_sum = any(marker in lowered for marker in _CONTEXT_SUM_MARKERS)
    if not mentions_output:
        return None

    # Case 1: Combined input + completion exceeds model context window
    # e.g. "This model's maximum context length is 131072 tokens. However, you requested 148000 tokens (20000 in the messages, 128000 in the completion)"
    if mentions_context_sum:
        ctx_match = re.search(r"maximum context length is\s+(\d+)", lowered)
        msg_match = re.search(r"(\d+)\s+in the (?:messages|prompt|input)", lowered)
        if ctx_match and msg_match:
            ctx_limit = int(ctx_match.group(1))
            prompt_tokens = int(msg_match.group(1))
            available = ctx_limit - prompt_tokens - 512
            if MIN_ADAPTIVE_OUTPUT_TOKENS <= available < attempted_limit:
                return available, False
        stepped = _next_tier_below(attempted_limit)
        return (stepped, False) if stepped is not None else None

    # Case 2: Fixed model output-token parameter range rejection
    # e.g. "max_tokens must be in [1, 65536]", "less than or equal to 64000", "at most 32768 completion tokens"
    numbers = [
        int(raw)
        for raw in re.findall(r"\b(\d{4,6})\b", lowered)
        if MIN_ADAPTIVE_OUTPUT_TOKENS <= int(raw) < attempted_limit
    ]
    if numbers:
        return max(numbers), True

    stepped = _next_tier_below(attempted_limit)
    return (stepped, True) if stepped is not None else None
