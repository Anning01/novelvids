import json
from types import SimpleNamespace

import httpx
import pytest
from pydantic_ai import AudioUrl, BinaryContent, ImageUrl, VideoUrl
from pydantic_ai.messages import ModelRequest, UserPromptPart
from pydantic_ai.models import ModelRequestParameters

from schemas.creation_agent import AgentConfiguration
from services.creation_agent.handler import configured_model


@pytest.mark.asyncio
@pytest.mark.parametrize(("api_protocol", "model_id"), [
    ("novelvids", "nv-1"), ("openai_compatible", "nv-1"), ("openai_compatible", "catalog-alias"),
])
@pytest.mark.parametrize("protocol", ["chat_completions", "responses"])
async def test_platform_model_submits_url_parts_for_mixed_media(monkeypatch, protocol, api_protocol, model_id):
    monkeypatch.setattr("config.settings.STUDIO_PLATFORM_BASE_URL", "https://cat.example/v1")
    reference = "https://cat-media.invalid/studio-temporary/v1/7/"
    public_image = "https://example.invalid/assets/reference.png"
    uploads = []

    async def resolve(source):
        if isinstance(source, str) and source.startswith(reference):
            return source
        if isinstance(source, str):
            uploads.append(source)
            return reference + ("4" * 32 + ".png" if source == public_image else "1" * 32 + ".mp4")
        uploads.append((source.content, source.content_type))
        suffix = source.content_type.split("/")[1]
        return reference + "2" * 32 + "." + suffix

    monkeypatch.setattr("services.oss.studio_client.studio_client", lambda *a, **kw: SimpleNamespace(resolve=resolve))
    async def block_download(*args, **kwargs):
        pytest.fail("The SDK tried to download a CAT attachment")

    monkeypatch.setattr("pydantic_ai.models.openai.download_item", block_download)
    body = {}

    def transport(request):
        body.update(json.loads(request.content))
        if protocol == "responses":
            return httpx.Response(200, json={"id": "r", "object": "response", "created_at": 1,
                "status": "completed", "model": "nv-1", "output": [{"id": "m", "type": "message",
                "role": "assistant", "status": "completed",
                "content": [{"type": "output_text", "text": "ok", "annotations": []}]}]})
        return httpx.Response(200, json={"id": "r", "object": "chat.completion", "created": 1, "model": "nv-1",
            "choices": [{"index": 0, "message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}]})

    original_audio = reference + "3" * 32 + ".wav"
    items = ["保留提示中的 /media/input.mp4", ImageUrl(public_image),
             BinaryContent(data=b"image", media_type="image/png", vendor_metadata={"detail": "high"}),
             VideoUrl("/media/input.mp4", vendor_metadata={"fps": 2, "url": "/media/stale.mp4"}),
             BinaryContent(data=b"video", media_type="video/mp4"),
             BinaryContent(data=b"audio", media_type="audio/wav"), AudioUrl(original_audio)]
    async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as http:
        config = SimpleNamespace(api_protocol=api_protocol, text_api=protocol, base_url="https://cat.example/v1",
            api_key="nv_fixture", model=model_id)
        model = configured_model(config, AgentConfiguration(), http_client=http)
        await model.request([ModelRequest(parts=[UserPromptPart(items)])], None, ModelRequestParameters())

    expected_limit_key = "max_output_tokens" if protocol == "responses" else "max_tokens"
    assert body[expected_limit_key] == 128000
    image, video, audio = (reference + digit * 32 + suffix for digit, suffix in
                           [("2", ".png"), ("1", ".mp4"), ("2", ".wav")])
    public_image_ref = reference + "4" * 32 + ".png"
    uploaded_video = reference + "2" * 32 + ".mp4"
    if protocol == "chat_completions":
        parts = body["messages"][0]["content"]
        assert parts == [{"type": "text", "text": items[0]}, {"type": "image_url", "image_url": {"url": public_image_ref}},
            {"type": "image_url", "image_url": {"url": image, "detail": "high"}},
            {"type": "video_url", "video_url": {"url": video, "fps": 2}},
            {"type": "video_url", "video_url": {"url": uploaded_video}},
            {"type": "audio_url", "audio_url": {"url": audio}}, {"type": "audio_url", "audio_url": {"url": original_audio}}]
    else:
        parts = body["input"][0]["content"]
        assert parts == [{"type": "input_text", "text": items[0]},
            {"type": "input_image", "image_url": public_image_ref, "detail": "auto"},
            {"type": "input_image", "image_url": image, "detail": "high"},
            {"type": "input_video", "video_url": video, "fps": 2},
            {"type": "input_video", "video_url": uploaded_video}, {"type": "input_file", "file_url": audio},
            {"type": "input_file", "file_url": original_audio}]
    assert uploads == [public_image, (b"image", "image/png"), "/media/input.mp4",
                       (b"video", "video/mp4"), (b"audio", "audio/wav")]


@pytest.mark.asyncio
async def test_direct_chat_model_keeps_binary_media_inline(monkeypatch):
    def no_studio(*args, **kwargs):
        pytest.fail("Direct model contacted CAT media")
    monkeypatch.setattr("services.oss.studio_client.studio_client", no_studio)
    config = SimpleNamespace(api_protocol="openai_compatible", base_url="https://vendor.example/v1",
                             api_key="vendor-key", model="nv-1")
    async with httpx.AsyncClient() as http:
        model = configured_model(config, AgentConfiguration(), http_client=http)
        part = await model._map_user_prompt(UserPromptPart([BinaryContent(data=b"x", media_type="image/png")]))
    assert part["content"][0]["image_url"]["url"] == "data:image/png;base64,eA=="


@pytest.mark.asyncio
async def test_upload_failure_precedes_platform_chat_submission(monkeypatch):
    from services.video.base import VideoProviderError

    async def unavailable(source):
        raise VideoProviderError("参考素材直传失败")
    monkeypatch.setattr("services.oss.studio_client.studio_client", lambda *a, **kw: SimpleNamespace(resolve=unavailable))
    config = SimpleNamespace(api_protocol="novelvids", base_url="https://cat.example/v1", api_key="nv_fixture", model="nv-1")
    transport = httpx.MockTransport(lambda _: pytest.fail("Model request submitted despite failed media upload"))
    async with httpx.AsyncClient(transport=transport) as http:
        model = configured_model(config, AgentConfiguration(), http_client=http)
        with pytest.raises(VideoProviderError, match="直传失败"):
            await model.request([ModelRequest(parts=[UserPromptPart([VideoUrl("/media/bad.mp4")])])], None, ModelRequestParameters())
