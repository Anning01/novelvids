"""Correlate native CAT submissions and read their canonical result with the API key."""

from uuid import UUID

from models.video import Video
from services.video.unified import UnifiedVideoGenerator
from utils.image_protocol import cat_api_root, is_cat_media_model


def submission_options(config, options: dict) -> dict:
    key, video_id = options.get("platform_request_key"), options.get("billing_video_id")
    if not key or not video_id or not is_cat_media_model(config):
        return {}

    async def before_request(request):
        request.headers["Idempotency-Key"] = str(key)
        if getattr(config, "group_id", None):
            request.headers["X-Cat-Group-Id"] = str(config.group_id)

    async def after_response(response):
        value = response.headers.get("X-Cat-Request-Id")
        if not value:
            return
        try:
            identifier = str(UUID(value))
        except ValueError:
            return
        video = await Video.get_or_none(id=video_id)
        if video:
            await Video.filter(id=video.id, metadata=video.metadata).update(
                metadata={**video.metadata, "platform_request_id": identifier})

    return {"event_hooks": {"request": [before_request], "response": [after_response]}}


async def query_result(config, video: Video) -> dict:
    """Native and catalog orders share the same account-scoped result endpoint."""
    from copy import copy

    metadata = video.metadata or {}
    root = cat_api_root(config.base_url)
    identifier = metadata.get("platform_request_id")
    if not identifier and metadata.get("platform_request_key"):
        identifier = "req-" + metadata["platform_request_key"]
    identifier = identifier or video.external_task_id
    bridge_config = copy(config)
    bridge_config.base_url, bridge_config.api_protocol = root, "novelvids"
    return await UnifiedVideoGenerator(bridge_config).query(
        identifier, refresh=bool(metadata.get("download_retry_pending")))
