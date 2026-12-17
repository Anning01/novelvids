import json

import httpx
import pytest
from fastapi import HTTPException

from models.config import AiModelConfig
from services.video import get_generator
from services.video.base import VideoProviderError
from services.video.capabilities import capabilities_for_config
from utils.enums import TaskStatusEnum


@pytest.fixture
def direct():
    return AiModelConfig(name="本地", model="example", api_key="test-only", scope="team",
        base_url="https://example.org/v1", api_protocol="video_tasks", video_model_type="seedance_2_5")


async def test_direct_video(monkeypatch, direct):
    states = iter(["queued", "running", "failed", "succeeded"])
    def respond(request):
        assert request.headers["Authorization"] == "Bearer test-only"
        if request.url.path == "/v1/input-assets":
            assert request.url.params["kind"] == "image" and b'name="files"' in request.content
            return httpx.Response(201, json={"data": [{"url": "https://files.example/reference"}]})
        if request.method == "POST":
            assert request.url.path == "/v1/videos/generations"
            assert request.headers["Idempotency-Key"] == "test-task"
            assert json.loads(request.content) == dict(model="example", prompt="图片1", images=["https://files.example/reference"],
                aspect_ratio="9:16", duration=5, resolution="720p")
            return httpx.Response(200, json={"id": "job"})
        assert request.url.path == "/v1/videos/job"
        return httpx.Response(200, json={"status": next(states), "download_url": "/v1/videos/job/content"})
    client = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **opts: client(transport=httpx.MockTransport(respond), **opts))
    adapter = get_generator(direct)
    task = await adapter.submit("[图片1]", reference_images=["data:image/png;base64,YWJj"], provider_request_key="test-task")
    for state in (TaskStatusEnum.queued, TaskStatusEnum.running, TaskStatusEnum.failed):
        assert (await adapter.query(task))["status"] == state
    result = await adapter.query(task)
    assert result["status"] == TaskStatusEnum.completed
    assert adapter.download(result["url"]) == ("https://example.org/v1/videos/job/content", {"Authorization": "Bearer test-only"})
    assert adapter.download("https://files.example/video") == ("https://files.example/video", {})
    for url in ("//other.example", "/\\other.example", "http://other.example", "/v1/keys"):
        with pytest.raises(VideoProviderError):
            adapter.download(url)
    with pytest.raises(HTTPException):
        await adapter.submit("猫", resolution="1080p")


def test_local_video_options(direct):
    direct.api_protocol = "guangying"
    direct.video_model_type = "guangying_100"
    direct.processing_options = {"video_limits": {"resolutions": ["720p", "1080p"], "duration_min": 4,
        "aspect_ratios": ["9:16", "21:9"]}}
    caps = capabilities_for_config(direct)
    assert caps.duration_min == 4 and caps.resolutions == ("720p", "1080p")
    assert caps.aspect_ratios_by_mode["reference"] == ("9:16", "21:9")


async def test_team_options_preserve_default_and_scope(direct):
    from auth.models import Team
    from controllers.config import ai_model_config_controller as controller

    team = await Team.create(name="个人", model_config_source="custom")
    default = await AiModelConfig.create(task_type=4, task_types=[4], name="默认", model="default",
        base_url="https://example.org", api_key="test-only", video_model_type="seedance_2_5",
        api_protocol="volcengine_ark", is_active=True, is_default=True)
    direct.team_id, direct.task_type, direct.task_types, direct.is_active = team.id, 4, [4], True
    direct.processing_options = {"supplemental": True, "request_model": "private-model"}
    await direct.save()
    assert get_generator(direct).request_model == "private-model"
    options = await controller.list_active_video_models(team.id)
    assert [row["config_id"] for row in options] == [default.id, direct.id]
    assert "private-model" not in str(options)
    assert [row["config_id"] for row in await controller.list_active_video_models()] == [default.id]
    assert (await controller.get_active(4, team_id=team.id)).id == default.id
    with pytest.raises(HTTPException):
        await controller.get_active(4, direct.id, team_id=team.id + 1)


async def test_direct_upload_limits_and_private_errors(monkeypatch, direct):
    direct.api_protocol = "guangying"
    direct.processing_options = {"request_model": "private-route", "video_limits": {
        "resolutions": ["720p", "4k"], "aspect_ratios": ["9:16"], "duration_min": 4, "max_prompt_length": 4}}
    def respond(request):
        assert request.url.path == "/v1/video/generations"
        payload = json.loads(request.content)
        assert (payload["resolution"], payload["duration"], payload["model"]) == ("4k", 4, "private-route")
        return httpx.Response(401, json={"error": {"message": "private-route https://example.org test-only"}})
    client = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **opts: client(transport=httpx.MockTransport(respond), **opts))
    adapter = get_generator(direct)
    with pytest.raises(VideoProviderError, match="提示词"):
        await adapter.submit("12345")
    with pytest.raises(VideoProviderError) as error:
        await adapter.submit("测试", resolution="4K", duration=4)
    assert error.value.status_code == 401
    assert not any(secret in str(error.value) for secret in ("private-route", "example.org", "test-only"))


def test_pricing_uses_configured_resolution_tiers(direct):
    from controllers.config import ai_model_config_controller as controller

    direct.task_type, direct.task_types = 4, [4]
    direct.api_protocol = "guangying"
    direct.processing_options = {"video_limits": {"resolutions": ["720p", "2k", "4k"],
        "aspect_ratios": ["9:16"], "duration_min": 4}}
    pricing = {"type": "video", "billing_unit": "per_video", "prices": {"720p": 1, "2k": 2, "4k": 3}}
    controller._validate_pricing({"pricing": pricing}, direct)
    with pytest.raises(HTTPException):
        controller._validate_pricing({"pricing": {**pricing, "prices": {"480p": 1}}}, direct)
