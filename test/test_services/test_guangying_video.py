import json

import httpx
import pytest
from fastapi import HTTPException

from models.config import AiModelConfig
from services.billing.catalog import VIDEO_PRICING
from services.billing.pricing import compute_video_cost
from services.video import get_generator
from services.video.base import VideoProviderError
from services.video.capabilities import capabilities_for_config
from utils.enums import TaskStatusEnum


@pytest.fixture
def config():
    return AiModelConfig(name="光影", model="gy-model-100", api_key="test-only",
                         base_url="https://api.guangying.store/v1", api_protocol="guangying",
                         video_model_type="guangying_100", pricing=VIDEO_PRICING["guangying_100"])


def mock_provider(monkeypatch, handler):
    client = httpx.AsyncClient
    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(httpx, "AsyncClient", lambda **options: client(transport=transport, **options))


async def test_submit_and_poll(monkeypatch, config):
    states = iter([{"status": "queued"}, {"status": "processing", "estimatedProgress": 32},
                   {"status": "succeeded", "results": [{"url": "https://files.example/clip.mp4"}]}])

    def respond(request):
        assert request.headers["Authorization"] == "Bearer test-only"
        if request.method == "POST":
            assert str(request.url) == "https://api.guangying.store/v1/video/generations"
            assert request.headers["idempotency-key"] == "logical-job-1"
            assert json.loads(request.content) == {"model": "gy-model-100", "prompt": "橘猫走过窗台", "ratio": "9:16",
                "duration": 5, "resolution": "720p", "assets": [], "nativeFace": False}
            return httpx.Response(200, json={"data": {"id": "job/1"}})
        assert request.url.raw_path == b"/v1/tasks/job%2F1"
        return httpx.Response(200, json={"data": next(states)})

    mock_provider(monkeypatch, respond)
    adapter = get_generator(config)
    task = await adapter.submit("橘猫走过窗台", provider_request_key="logical-job-1")
    assert (await adapter.query(task))["status"] == TaskStatusEnum.queued
    assert (await adapter.query(task))["progress"] == 32
    assert (await adapter.query(task))["url"] == "https://files.example/clip.mp4"


async def test_upload_before_generation(monkeypatch, config):
    def respond(request):
        if request.url.path == "/v1/media/uploads":
            assert b'image1.png' in request.content
            return httpx.Response(200, json={"data": {"id": "file-1"}})
        body = json.loads(request.content)
        assert body["assets"] == [{"fileId": "file-1", "name": "image1", "type": "image"}]
        assert body["prompt"] == "@image1"
        return httpx.Response(200, json={"data": {"id": "job-1"}})
    mock_provider(monkeypatch, respond)
    assert await get_generator(config).submit("@{橘猫}", subjects=[{"name": "橘猫", "images": ["data:image/png;base64,QQ=="]}]) == "job-1"


async def test_public_references_upload_bytes_then_submit_file_ids(monkeypatch, config):
    formats = {"image": "image/png", "video": "video/mp4", "audio": "audio/wav"}
    uploaded = []
    def respond(request):
        if request.method == "GET":
            assert "authorization" not in request.headers
            kind = request.url.path.lstrip("/")
            return httpx.Response(200, content=f"{kind}-bytes".encode(), headers={"content-type": formats[kind]})
        assert request.headers["authorization"] == f"Bearer {config.api_key}"
        if request.url.path == "/v1/media/uploads":
            kind = next(kind for kind in formats if f"{kind}-bytes".encode() in request.content)
            assert f"Content-Type: {formats[kind]}".encode() in request.content
            uploaded.append(kind)
            return httpx.Response(200, json={"data": {"id": f"file-{kind}"}})
        assert request.url.path == "/v1/video/generations"
        assert json.loads(request.content)["assets"] == [
            {"fileId": f"file-{kind}", "type": kind, "name": f"{kind}1"} for kind in formats
        ]
        return httpx.Response(200, json={"data": {"id": "job-1"}})

    mock_provider(monkeypatch, respond)
    adapter = get_generator(config)
    task = await adapter.submit("按素材生成视频", reference_images=["https://8.8.8.8/image"],
        reference_videos=["https://8.8.8.8/video"], reference_audios=["https://8.8.8.8/audio"])
    assert task == "job-1" and uploaded == list(formats)


async def test_own_oss_https_reference_uses_internal_storage(monkeypatch, tmp_path, config):
    from contextlib import asynccontextmanager
    from services.resource_storage import resource_storage

    source = "https://bucket.example/uploads/frame.png"
    monkeypatch.setattr("services.video.guangying.normalize_media_url", lambda value: "uploads/frame.png")
    local = tmp_path / "frame.png"
    local.write_bytes(b"from-internal-storage")

    @asynccontextmanager
    async def materialize(value):
        assert value == source
        yield local

    monkeypatch.setattr(resource_storage, "materialize", materialize)
    def respond(request):
        assert request.method == "POST"
        if request.url.path == "/v1/media/uploads":
            assert b"from-internal-storage" in request.content
            return httpx.Response(200, json={"data": {"id": "file-1"}})
        assert json.loads(request.content)["assets"][0]["fileId"] == "file-1"
        return httpx.Response(200, json={"data": {"id": "job-1"}})

    mock_provider(monkeypatch, respond)
    assert await get_generator(config).submit("参考图生成", reference_images=[source]) == "job-1"


async def test_resolution_and_pricing(config):
    caps = capabilities_for_config(config)
    assert caps.resolutions == ("720p",)
    assert (caps.duration_min, caps.duration_max) == (5, 30)
    for seconds in range(5, 31):
        assert compute_video_cost(seconds, "720p", config.pricing, 12, True, 4) == 5
    assert compute_video_cost(0, "720p", config.pricing, video_count=0) == 0
    for selection in ({"resolution": "1080p"}, {"duration": 4}, {"duration": 31}, {"duration": -1}):
        with pytest.raises(HTTPException):
            await get_generator(config).submit("测试", **selection)


@pytest.mark.parametrize("status, data, uncertain", [(401, {"error": "test-only"}, False),
    (500, {}, True), (200, {"data": {}}, True)])
async def test_submit_errors(monkeypatch, config, status, data, uncertain):
    mock_provider(monkeypatch, lambda request: httpx.Response(status, json=data))
    with pytest.raises(VideoProviderError) as error:
        await get_generator(config).submit("测试")
    assert error.value.submission_uncertain == uncertain
    assert config.api_key not in str(error.value)


async def test_network_error_explains_the_cause_without_exposing_the_provider_address(monkeypatch, config):
    def fail(request):
        raise httpx.ConnectTimeout("timed out", request=request)

    mock_provider(monkeypatch, fail)
    with pytest.raises(VideoProviderError) as error:
        await get_generator(config).submit("测试")
    message = str(error.value)
    assert message.startswith("接口网络请求失败：")
    assert "连接接口超时" in message and "ConnectTimeout" in message
    assert "timed out" in message
    assert "api.guangying.store" not in message
    assert "http" not in message
    assert error.value.submission_uncertain is False


async def test_network_error_redacts_credentials_from_the_transport_message(monkeypatch, config):
    def fail(request):
        raise httpx.ConnectError(f"failed with {config.api_key}", request=request)

    mock_provider(monkeypatch, fail)
    with pytest.raises(VideoProviderError) as error:
        await get_generator(config).submit("测试")
    message = str(error.value)
    assert "无法连接接口" in message
    assert "[已隐去]" in message
    assert config.api_key not in message


@pytest.mark.parametrize(("state", "expected"), [("succeeded", 5), ("failed", 0)])
async def test_manual_generation_records_once(monkeypatch, config, state, expected):
    from unittest.mock import AsyncMock
    from models.chapter import Chapter
    from models.novel import Novel
    from models.scene import Scene
    from models.usage_record import ModelUsageRecord
    from schemas.video import VideoGenerateRequest
    from controllers.video import video_controller

    config.task_type, config.task_types, config.is_active = 4, [4], True
    await config.save()
    project = await Novel.create(name="光影测试", author="test")
    chapter = await Chapter.create(novel=project, number=1, name="测试", content="测试")
    scene = await Scene.create(chapter=chapter, sequence=1, description="橘猫走过窗台", prompt="橘猫走过窗台", duration=5)
    calls = []
    def respond(request):
        calls.append(request.method)
        if request.method == "POST":
            body = json.loads(request.content)
            assert (body["ratio"], body["resolution"], body["duration"]) == ("9:16", "720p", 5)
            return httpx.Response(200, json={"data": {"id": "job-1"}})
        return httpx.Response(200, json={"data": {"status": state, "downloadUrl": "https://files.example/out.mp4"}})
    mock_provider(monkeypatch, respond)
    monkeypatch.setattr("controllers.video._download_video", AsyncMock(return_value="/media/videos/test.mp4"))
    req = VideoGenerateRequest(scene_id=scene.id, model_config_id=config.id, resolution="720p", aspect_ratio="9:16", duration=5)
    video = await video_controller.generate(req)
    from models.ai_task import AiTask
    from services.creation_agent.video_jobs import VideoProductionHandler
    from services.creation_agent.waiting import WaitingForMedia
    from services.media_tasks import run_media_task

    task = await AiTask.get(id=video.metadata["agent_run_id"])
    task.status = TaskStatusEnum.running.value
    await task.save()
    with pytest.raises(WaitingForMedia):
        await run_media_task(task, VideoProductionHandler())
    await video.refresh_from_db()
    assert video.metadata["provider_request_key"]
    await video_controller.query_status(video.id)
    await video_controller.query_status(video.id)
    costs = await ModelUsageRecord.filter(video_id=video.id).values_list("cost", flat=True)
    assert calls == ["POST", "GET"]
    assert costs == [expected]
    usage = (await ModelUsageRecord.get(video_id=video.id)).usage
    assert usage["video_count"] == int(state == "succeeded")
    assert not usage["missing_usage"]
