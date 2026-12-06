import json
import traceback
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import HTTPException

from models.config import AiModelConfig
from services.video import get_generator
from services.video.capabilities import capabilities_for, validate_protocol, validate_selection
from services.video.base import VideoProviderError
from utils.enums import TaskStatusEnum


async def config_for(model_type="seedance_2_5", base_url="https://video.example.test"):
    return await AiModelConfig.create(task_type=4, name="视频服务", base_url=base_url,
        api_key="private-key", model="configured-model", api_protocol="unified_video",
        video_model_type=model_type, is_active=True)


def test_protocol_capabilities_preserve_ark_and_restrict_unconfirmed_options():
    ark = capabilities_for("seedance_2_5")
    unified = capabilities_for("seedance_2_5", "unified_video")
    assert ark.supports_auto_duration and "mov" in ark.output_formats
    assert not unified.supports_auto_duration
    assert unified.output_formats == ("mp4",)
    assert unified.supports_return_last_frame
    assert not unified.supports_audio_data_uri
    assert capabilities_for("seedance_2", "unified_video").resolutions == ("480p", "720p", "1080p")
    with pytest.raises(HTTPException):
        validate_protocol("seedance_2", "unified_video")
    with pytest.raises(HTTPException):
        validate_protocol("wan_3", "unified_video")
    for override in ({"duration": -1}, {"output_format": "mov"}, {"resolution": "4k"}):
        with pytest.raises(HTTPException):
            validate_selection("seedance_2_5", api_protocol="unified_video", **{
                "generation_mode": "reference", "resolution": "720p", "aspect_ratio": "16:9",
                "duration": 6, "output_format": "mp4", "generate_audio": None, **override})


@pytest.mark.parametrize(("state", "expected"), [("queued", TaskStatusEnum.queued), ("in_progress", TaskStatusEnum.running), ("completed", TaskStatusEnum.completed), ("failed", TaskStatusEnum.failed)])
async def test_query_maps_progress_and_metadata_url_without_exposing_provider(monkeypatch, state, expected):
    config = await config_for()
    client_type = httpx.AsyncClient

    def handler(request):
        assert request.url.path == "/v1/videos/task-1"
        return httpx.Response(200, json={"id": "task-1", "status": state, "progress": 65,
            "metadata": {"url": "https://cdn.example.test/result.mp4", "provider": "private-vendor"},
            "error": {"message": "private-vendor https://private.example.test private-key", "code": "internal"} if state == "failed" else None})

    monkeypatch.setattr("services.video.unified.httpx.AsyncClient", lambda **kw: client_type(transport=httpx.MockTransport(handler), **kw))
    result = await get_generator(config).query("task-1")
    assert result["status"] == expected
    assert "private" not in json.dumps(result)
    if state == "completed":
        assert result["url"] == "https://cdn.example.test/result.mp4"
        assert result["progress"] == 100
        assert "last_frame_url" not in result["metadata"]
    elif state == "in_progress":
        assert result["progress"] == 65


async def test_query_preserves_output_moderation_code_without_exposing_provider_details(monkeypatch):
    config = await config_for()
    client_type = httpx.AsyncClient

    def handler(request):
        return httpx.Response(200, json={"id": "task-1", "status": "failed", "error": {
            "code": "OutputVideoSensitiveContentDetected",
            "message": "private-vendor private-key https://private.example.test?token=secret",
        }})

    monkeypatch.setattr("services.video.unified.httpx.AsyncClient", lambda **kw: client_type(transport=httpx.MockTransport(handler), **kw))
    result = await get_generator(config).query("task-1")
    assert result["status"] == TaskStatusEnum.failed
    assert "OutputVideoSensitiveContentDetected" in result["metadata"]["error"]
    assert "private" not in json.dumps(result)
    assert "secret" not in json.dumps(result)


@pytest.mark.parametrize("phase", ["failed_task"])
@pytest.mark.parametrize("kind", ["privacy", "wrapped_privacy", "image_download", "video_download", "output"])
async def test_public_error_extraction_is_shared_by_submission_and_polling(monkeypatch, phase, kind):
    config = await config_for()
    client_type = httpx.AsyncClient
    if kind in {"privacy", "wrapped_privacy"}:
        code = "InputImageSensitiveContentDetected.PrivacyInformation"
        message = "input image 'content[2]' may contain real person"
    elif kind == "output":
        code = "OutputVideoSensitiveContentDetected"
        message = "The output video may contain sensitive information"
    else:
        code = "InvalidParameterValue"
        param = "content[1].video_url" if kind == "video_download" else "content[1].image_uri"
        message = f"The parameter {param} is not valid: resource download failed"
    error = {"code": code, "message": message + " private-vendor private-key https://private.example.test?token=secret Request id: upstream-123"}
    if kind == "wrapped_privacy":
        error = {"code": "video_generation_failed", "message": "上游 HTTP 400: " + json.dumps({"error": error})}

    def handler(request):
        return httpx.Response(400 if phase == "http_rejection" else 200,
            json={"id": "task-1", "status": "failed", "error": error}, headers={"x-request-id": "gateway-456"})

    monkeypatch.setattr("services.video.unified.httpx.AsyncClient", lambda **kw: client_type(transport=httpx.MockTransport(handler), **kw))
    generator = get_generator(config)
    if phase == "failed_task":
        result = await generator.query("task-1")
        assert result["status"] == TaskStatusEnum.failed
        detail = result["metadata"]["error"]
    else:
        with pytest.raises(VideoProviderError) as exc:
            await generator.submit(prompt="A forest", duration=6)
        assert not exc.value.submission_uncertain
        detail = str(exc.value)
    assert code in detail
    assert "upstream-123" in detail
    assert "private" not in detail and "secret" not in detail
    if kind in {"privacy", "wrapped_privacy"}:
        assert "content[2]" in detail and "may contain real person" in detail
    elif kind.endswith("download"):
        assert param in detail and "resource download failed" in detail
    if phase == "http_rejection" or kind == "wrapped_privacy":
        assert "HTTP 400" in detail


@pytest.mark.parametrize("identifier", ["private-key", "sk-" + "s" * 24, "https://private.example.test?token=secret"])
def test_public_error_extraction_never_uses_credentials_as_a_request_id(identifier):
    from services.video.provider_http import public_provider_error

    message = public_provider_error({"error": {
        "code": "InputImageSensitiveContentDetected.PrivacyInformation",
        "message": "input image may contain real person Request id: " + identifier,
        "param": "content[2]", "request_id": identifier,
    }}, transport_request_id=identifier, secrets=("private-key",))
    assert "content[2]" in message
    assert "PrivacyInformation" in message
    assert identifier not in message
    assert "Request id" not in message


@pytest.mark.parametrize("credentials", [
    {"base_url": "https://custom.example/v1", "api_key": "nv_custom"},
    {"base_url": "", "api_key": ""},
])
@pytest.mark.parametrize("model", ["nv-custom", "nv-26"])
async def test_custom_video_media_never_requests_cat_tickets(monkeypatch, credentials, model):
    from types import SimpleNamespace
    from services.video.public_media import PublicMediaResolver

    def unexpected_cat_client(*args, **kwargs):
        pytest.fail("Custom video references must stay on the provider's own storage path")

    monkeypatch.setattr("services.oss.studio_client.studio_client", unexpected_cat_client)
    monkeypatch.setattr("services.video.public_media.settings.STUDIO_PLATFORM_BASE_URL", "https://cat.example/v1")
    monkeypatch.setattr("services.video.public_media.settings.STUDIO_PLATFORM_API_KEY", "nv_platform")
    storage = SimpleNamespace(enabled=True, put_bytes=AsyncMock(),
                              public_url=lambda key: f"https://custom-cdn.example/{key}")
    monkeypatch.setattr("services.video.public_media.oss", storage)
    config = SimpleNamespace(api_protocol="volcengine_ark", model=model, **credentials)
    resolver = PublicMediaResolver(team_id=9, model_config=config)
    assert (await resolver.resolve("data:image/png;base64,YQ==")).startswith("https://custom-cdn.example/")
    storage.put_bytes.assert_awaited_once()
    assert await resolver.resolve("http://custom-cdn.example/image.png") == "http://custom-cdn.example/image.png"


async def test_unified_uploads_local_images_through_existing_object_storage(monkeypatch):
    from services.video.public_media import PublicMediaResolver

    storage = type("Storage", (), {"enabled": True, "put_bytes": AsyncMock(), "public_url": lambda self, key: "https://cdn.example.test/" + key})()
    monkeypatch.setattr("services.video.public_media.oss", storage)
    resolver = PublicMediaResolver(team_id=9)
    source = "data:image/png;base64,aW1hZ2U="
    url = await resolver.resolve(source)
    assert url.startswith("https://cdn.example.test/uploads/9/")
    assert await resolver.resolve(source) == url
    storage.put_bytes.assert_awaited_once()
    assert storage.put_bytes.call_args.args[1:] == (b"image", "image/png")


async def test_local_media_without_model_uses_configured_default_studio(monkeypatch):
    from services.oss.studio_client import StudioMediaClient
    from services.video.public_media import PublicMediaResolver

    monkeypatch.setattr("services.video.public_media.settings.DEPLOYMENT_ROLE", "studio")
    monkeypatch.setattr("services.video.public_media.settings.STUDIO_PLATFORM_BASE_URL", "https://cat.example/v1")
    monkeypatch.setattr("services.video.public_media.settings.STUDIO_PLATFORM_API_KEY", "nv_fixture")
    ref = "https://cat-media.invalid/studio-temporary/v1/1/0123456789abcdef0123456789abcdef.png"
    resolve = AsyncMock(return_value=ref)
    monkeypatch.setattr(StudioMediaClient, "resolve", resolve)
    assert await PublicMediaResolver(team_id=2).resolve("/media/default.png") == ref
    resolve.assert_awaited_once_with("/media/default.png")


async def test_cat_video_posts_only_ticket_references_for_frames_video_and_voice(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import Mock

    config = await config_for()
    config.api_protocol = "novelvids"
    generator = get_generator(config)
    post = AsyncMock(return_value={"id": "job"})
    monkeypatch.setattr(generator, "_request", post)
    sources = ["https://cdn.example/frame.png", "/media/clip.mp4", "data:audio/wav;base64,YQ=="]
    refs = [f"https://cat-media.invalid/studio-temporary/v1/1/{index:032x}.{ext}"
            for index, ext in enumerate(("png", "mp4", "wav"), 1)]
    resolve = AsyncMock(side_effect=dict(zip(sources, refs)).__getitem__)
    factory = Mock(return_value=SimpleNamespace(resolve=resolve))
    monkeypatch.setattr("services.oss.studio_client.studio_client", factory)

    await generator.submit("edit", reference_images=sources[:1], reference_videos=sources[1:2], reference_audios=sources[2:])
    assert post.await_args.kwargs["payload"]["references"] == [
        {"type": kind, "role": "reference", "url": ref}
        for kind, ref in zip(("image", "video", "audio"), refs)]
    await generator.submit("transition", generation_mode="keyframes", aspect_ratio="adaptive",
                           first_frame_url=sources[0], last_frame_url=sources[0])
    assert post.await_args.kwargs["payload"]["references"] == [
        {"type": "image", "role": role, "url": refs[0]} for role in ("first_frame", "last_frame")]
    assert resolve.await_count == 4


@pytest.mark.parametrize(("kind", "protocol", "resolution", "path"), [
    ("seedance_2", "volcengine_ark", "720p", "/v1/contents/generations/tasks"),
    ("minimax_h3", "minimax", "768p", "/v1/v2/video_generation"),
    ("wan_3", "dashscope", "720p", "/v1/api/v1/services/aigc/video-generation/video-synthesis"),
    ("minimax_h3_autodl", "autodl", "768p", "/v1/api/v1/comfyui/comfyui_workflow/nv-10"),
])
async def test_native_video_adapters_upload_on_cat_channels(monkeypatch, kind, protocol, resolution, path):
    from types import SimpleNamespace

    monkeypatch.setattr("config.settings.STUDIO_PLATFORM_BASE_URL", "https://cat.example/v1")
    config = await config_for(kind, "https://cat.example/v1")
    config.api_protocol, config.model, config.api_key = protocol, "nv-10", "nv_fixture"
    media_ref = "https://cat-media.invalid/studio-temporary/v1/1/0123456789abcdef0123456789abcdef.png"
    source = "data:image/png;base64,cG5n"
    resolve = AsyncMock(return_value=media_ref)
    monkeypatch.setattr("services.oss.studio_client.studio_client", lambda *args, **kw: SimpleNamespace(resolve=resolve))
    def respond(request):
        assert str(request.url) == "https://cat.example" + path and request.method == "POST"
        assert media_ref in request.content.decode() and source not in request.content.decode()
        return httpx.Response(200, json={"id":"job", "task_id":"job", "output":{"task_id":"job"},
                                         "code":"Success", "data":{"task_id":"job"}})
    original = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: original(**kw, transport=httpx.MockTransport(respond)))
    assert await get_generator(config).submit("pan", duration=6, resolution=resolution, reference_images=[source]) == "job"
    resolve.assert_awaited_once_with(source)


async def test_direct_seedance_rejects_private_cat_reference_before_submission():
    config = await config_for("seedance_2")
    config.api_protocol = "volcengine_ark"
    ref = "https://cat-media.invalid/studio-temporary/v1/1/0123456789abcdef0123456789abcdef.png"
    with pytest.raises(VideoProviderError, match="CAT"):
        await get_generator(config).submit("shot", reference_images=[ref])


@pytest.mark.parametrize("status", [200, 422])
async def test_studio_keeps_concrete_cat_api_video_error(monkeypatch, status):
    config = await config_for("minimax_h3")
    config.api_protocol = "novelvids"
    client_type = httpx.AsyncClient
    error = {"code": "ReferenceMediaTotalSizeExceeded", "message": "Reference media exceeds 50 MB"}
    body = {"id": "cat-task-123", "status": "failed", "error": error}
    transport = httpx.MockTransport(lambda _: httpx.Response(status, json=body))
    monkeypatch.setattr("services.video.unified.httpx.AsyncClient",
                        lambda **kw: client_type(**{**kw, "transport": transport}))
    generator = get_generator(config)
    if status == 422:
        with pytest.raises(VideoProviderError) as rejected:
            await generator.submit(prompt="A forest", duration=6)
        detail = str(rejected.value)
    else:
        failed = await generator.query("cat-task-123")
        assert failed["status"] == TaskStatusEnum.failed
        detail = failed["metadata"]["error"]
    assert "Reference media exceeds 50 MB" in detail
    assert "ReferenceMediaTotalSizeExceeded" in detail and "cat-task-123" in detail


async def test_unified_rejects_base64_without_object_storage(monkeypatch):
    from services.video.public_media import PublicMediaResolver

    monkeypatch.setattr("services.video.public_media.oss", type("Storage", (), {"enabled": False})())
    with pytest.raises(VideoProviderError, match="公网"):
        await PublicMediaResolver(team_id=None).resolve("data:image/png;base64,aW1hZ2U=")


@pytest.mark.parametrize("body", [
    {"id": "task", "status": "completed", "metadata": {}},
    {"id": "task", "status": "unknown"},
    {"id": "task", "status": "completed", "metadata": {"url": "file:///private/video.mp4"}},
])
async def test_invalid_query_results_are_not_marked_as_completed(monkeypatch, body):
    config = await config_for()
    client_type = httpx.AsyncClient
    monkeypatch.setattr("services.video.unified.httpx.AsyncClient", lambda **kw: client_type(transport=httpx.MockTransport(lambda request: httpx.Response(200, json=body)), **kw))
    with pytest.raises(VideoProviderError):
        await get_generator(config).query("task")


async def test_local_file_upload_is_scoped_and_rejects_traversal(monkeypatch, tmp_path):
    from services.video.public_media import PublicMediaResolver

    monkeypatch.setattr("services.video.public_media.settings.MEDIA_PATH", str(tmp_path))
    (tmp_path / "image.png").write_bytes(b"image")
    storage = type("Storage", (), {"enabled": True, "put_file": AsyncMock(), "public_url": lambda self, key: "https://cdn.example.test/" + key})()
    monkeypatch.setattr("services.video.public_media.oss", storage)
    assert (await PublicMediaResolver(team_id=7).resolve("/media/image.png")).startswith("https://cdn.example.test/uploads/7/")
    storage.put_file.assert_awaited_once()
    with pytest.raises(VideoProviderError):
        await PublicMediaResolver(team_id=7).resolve("/media/../outside.png")


@pytest.mark.parametrize("source", ["data:image/png,invalid", "data:text/plain;base64,aGVsbG8=", "data:image/png;base64,!!!", "data:image/png;base64,", "https://user:password@example.test/image.png"])
async def test_invalid_media_does_not_reach_storage(monkeypatch, source):
    from services.video.public_media import PublicMediaResolver

    storage = type("Storage", (), {"enabled": True, "put_bytes": AsyncMock()})()
    monkeypatch.setattr("services.video.public_media.oss", storage)
    with pytest.raises(VideoProviderError):
        await PublicMediaResolver(team_id=None).resolve(source)
    storage.put_bytes.assert_not_awaited()


async def test_storage_failure_is_safe_to_retry_and_does_not_leak_details(monkeypatch):
    from services.video.public_media import PublicMediaResolver

    storage = type("Storage", (), {"enabled": True, "put_bytes": AsyncMock(side_effect=RuntimeError("private-vendor private-key"))})()
    monkeypatch.setattr("services.video.public_media.oss", storage)
    with pytest.raises(VideoProviderError) as exc:
        await PublicMediaResolver(team_id=None).resolve("data:image/png;base64,aW1hZ2U=")
    assert not exc.value.submission_uncertain
    assert "private-key" not in "".join(traceback.format_exception(exc.value))
    assert "private" not in str(exc.value)


@pytest.mark.parametrize("status", [200, 422])
async def test_cat_api_diagnostics_preserve_multiline_reason_and_unknown_code(monkeypatch, status):
    config = await config_for("minimax_h3")
    config.api_protocol = "novelvids"
    message = "参考音频合计 16.44 秒，最多 15 秒。\n参考素材总大小 54.3 MB，不能超过 50 MB。"
    body = {"id":"cat-task-123", "status":"failed","error":{"code":"NewValidatorV7","message":message}}
    transport = httpx.MockTransport(lambda _: httpx.Response(status,json=body,headers={"x-cat-request-id":"cat-task-123"}))
    client = httpx.AsyncClient
    monkeypatch.setattr(httpx,"AsyncClient",lambda **kw:client(**{**kw, "transport":transport}))
    if status == 422:
        with pytest.raises(VideoProviderError) as exc:
            await get_generator(config).submit("pan", duration=6)
        detail = str(exc.value)
    else:
        detail = (await get_generator(config).query("cat-task-123"))["metadata"]["error"]
    assert detail.partition("\n\n")[0] == message
    assert "error_code=NewValidatorV7" in detail and "request_id=cat-task-123" in detail
