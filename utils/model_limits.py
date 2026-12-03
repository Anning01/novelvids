"""Resolve explicit output limits and defer CAT defaults to the platform."""

from utils.image_protocol import is_cat_media_model

DEFAULT_OUTPUT_TOKENS = 128_000


def output_token_settings(model_config, task_limit: int | None = None) -> dict[str, int]:
    limits = [value for value in (getattr(model_config, "max_tokens", None), task_limit) if value is not None]
    if limits:
        return {"max_tokens": min(limits)}
    if is_cat_media_model(model_config):
        return {}
    return {"max_tokens": DEFAULT_OUTPUT_TOKENS}
