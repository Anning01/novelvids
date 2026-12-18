"""ImagineArt 协议的离线测试：全部用 MockTransport，不发真实请求。"""

import json
from types import SimpleNamespace

import httpx
import pytest
from fastapi import HTTPException

from services import imagineart
from services.image_generation.adapters import (
    ImageGenerationInput,
    ImageProtocolAdapterError,
    image_protocol_adapter,
)
from services.image_generation.capabilities import validate_protocol as validate_image_protocol
from services.image_generation.gateway import generate_images
from services.video.capabilities import (
    capabilities_for,
    protocol_options,
    validate_protocol as validate_video_protocol,
)
from services.video.imagineart import ImagineArtVideoGenerator
from utils.enums import TaskStatusEnum

BASE_URL = "https://api.imagine.art/v1"


def mock_client(monkeypatch, module, handler):
    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        f"{module}.httpx.AsyncClient",
        lambda **kwargs: real_client(transport=httpx.MockTransport(handler), **kwargs),
    )


def video_config(model="seedance-2.0", model_type="seedance_2"):
    return SimpleNamespace(
        api_protocol="imagineart", scope="official", team_id=None,
        base_url=BASE_URL, api_key="test-key", model=model,
        video_model_type=model_type, group_id=None, pricing=None,
        processing_options=None,
    )


def test_image_adapter_only_sends_declared_inputs():
    adapter = image_protocol_adapter("imagineart")
    prepared = adapter.prepare(ImageGenerationInput(
        model="gpt-image-2.0", prompt="a mug", resolution="4096x4096",
        aspect_ratio="16:9", output_format="png", quality="high",
    ))
    assert prepared.path == "/image/generate"
    # gpt-image-2.0 只声明了 1K；quality/output_format 未声明，不发送。
    assert prepared.payload == {
        "model": "gpt-image-2.0",
        "input": {"prompt": "a mug", "aspect_ratio": "16:9", "resolution": "1K"},
    }

    edited = adapter.prepare(ImageGenerationInput(
        model="seedream-5.5", prompt="same character, smiling",
        resolution="1.5K", aspect_ratio="9:16",
        extra_body={"image": ["https://example.com/ref.png"]},
    ))
    assert edited.payload == {
        "model": "seedream-5.5-edit",
        "input": {
            "prompt": "same character, smiling",
            "image_urls": ["https://example.com/ref.png"],
            "aspect_ratio": "9:16",
            "resolution": "1.5K",
        },
    }


def test_image_adapter_rejects_what_the_catalog_cannot_do():
    adapter = image_protocol_adapter("imagineart")
    with pytest.raises(ImageProtocolAdapterError, match="GIF"):
        adapter.prepare(ImageGenerationInput(
            model="gpt-image-2.6", prompt="loop", output_format="gif"))
    with pytest.raises(ImageProtocolAdapterError, match="2000"):
        adapter.prepare(ImageGenerationInput(model="gpt-image-2.6", prompt="x" * 2001))
    with pytest.raises(ImageProtocolAdapterError, match="参考图片"):
        adapter.prepare(ImageGenerationInput(model="gpt-image-2.6-edit", prompt="edit"))
    with pytest.raises(ImageProtocolAdapterError, match="不接受参考图片"):
        adapter.prepare(ImageGenerationInput(
            model="imagineart-1.5", prompt="edit",
            extra_body={"image": ["https://example.com/ref.png"]}))


def test_image_protocol_only_for_catalog_models():
    validate_image_protocol("seedream_5_5", "imagineart")
    validate_image_protocol("gpt_image_2_6_flare", "imagineart")
    with pytest.raises(HTTPException):
        validate_image_protocol("seedream_5_pro", "imagineart")


async def test_image_generation_submits_and_polls(monkeypatch):
    monkeypatch.setattr(imagineart, "GENERATION_POLL_INTERVAL", 0)
    calls = []

    def handler(request):
        calls.append((request.method, str(request.url)))
        assert request.headers["authorization"] == "Bearer test-key"
        if request.method == "POST":
            assert json.loads(request.content) == {
                "model": "gpt-image-2.6-flare",
                "input": {"prompt": "a lighthouse", "aspect_ratio": "16:9",
                          "resolution": "2K"},
            }
            return httpx.Response(202, json={"status": "success", "data": {
                "id": "img-1", "status": "pending"}})
        return httpx.Response(200, json={"status": "success", "data": {
            "id": "img-1", "status": "completed",
            "images": [{"url": "https://cdn.example.com/out.png"}]}})

    mock_client(monkeypatch, "services.image_generation.gateway", handler)
    images = await generate_images(
        base_url=BASE_URL, api_key="test-key", model="gpt-image-2.6-flare",
        api_protocol="imagineart", prompt="a lighthouse",
        resolution="2K", aspect_ratio="16:9",
    )
    assert [image.url for image in images] == ["https://cdn.example.com/out.png"]
    assert calls == [
        ("POST", f"{BASE_URL}/image/generate"),
        ("GET", f"{BASE_URL}/generations/img-1/status"),
    ]


async def test_image_reference_uploads_local_data_uri(monkeypatch):
    monkeypatch.setattr(imagineart, "GENERATION_POLL_INTERVAL", 0)
    monkeypatch.setattr(imagineart, "ASSET_POLL_INTERVAL", 0)
    submitted = {}

    def handler(request):
        path = request.url.path
        if path == "/v1/assets/files/uploads":
            assert "authorization" in request.headers
            return httpx.Response(200, json={"data": {
                "id": "asset-1", "upload_url": "https://storage.example.com/put"}})
        if str(request.url) == "https://storage.example.com/put":
            assert "authorization" not in request.headers  # 签名地址不带 API Key
            return httpx.Response(200)
        if path == "/v1/assets/files/asset-1/status":
            return httpx.Response(200, json={"data": {"id": "asset-1", "status": "finished"}})
        if path == "/v1/image/generate":
            submitted.update(json.loads(request.content))
            return httpx.Response(202, json={"data": {"id": "img-2", "status": "pending"}})
        return httpx.Response(200, json={"data": {
            "id": "img-2", "status": "completed",
            "images": [{"url": "https://cdn.example.com/edit.png"}]}})

    mock_client(monkeypatch, "services.image_generation.gateway", handler)
    images = await generate_images(
        base_url=BASE_URL, api_key="test-key", model="imagineart-2.0",
        api_protocol="imagineart", prompt="same character, smiling",
        aspect_ratio="9:16",
        extra_body={"image": ["data:image/png;base64,YQ=="]},
    )
    assert images[0].url == "https://cdn.example.com/edit.png"
    assert submitted["model"] == "imagineart-2.0-edit"
    assert submitted["input"]["image_urls"] == [
        "https://asset.imagine.art/processed/asset-1"]


def test_video_capabilities_match_the_catalog():
    seedance = capabilities_for("seedance_2", "imagineart")
    assert seedance.resolutions == ("480p", "720p", "1080p")  # 没有 4k
    assert seedance.max_reference_images == 9
    assert seedance.max_reference_videos == 0
    assert seedance.max_reference_audios == 3
    assert seedance.output_formats == ("mp4",)

    minimax = capabilities_for("minimax_h3", "imagineart")
    assert minimax.resolutions == ("480P", "768P")
    assert minimax.duration_min == 5
    assert minimax.max_reference_images == 0
    assert "adaptive" not in minimax.aspect_ratios

    validate_video_protocol("seedance_2_5", "imagineart")
    with pytest.raises(HTTPException):
        validate_video_protocol("wan_3", "imagineart")
    options = protocol_options()
    assert "imagineart" in [option["value"] for option in options["seedance_2"]]
    assert "imagineart" not in [option["value"] for option in options["wan_3"]]


async def test_video_reference_mode_uses_references_variant(monkeypatch):
    submitted = {}

    def handler(request):
        assert str(request.url) == f"{BASE_URL}/video/generate"
        submitted.update(json.loads(request.content))
        return httpx.Response(202, json={"data": {"id": "vid-1", "status": "pending"}})

    mock_client(monkeypatch, "services.video.imagineart", handler)
    generator = ImagineArtVideoGenerator(video_config())
    task_id = await generator.submit(
        "hero walks in", duration=8, aspect_ratio="9:16",
        generation_mode="reference", resolution="720p", generate_audio=True,
        reference_images=["https://example.com/hero.png"],
        reference_audios=["https://example.com/voice.mp3"],
    )
    assert task_id == "vid-1"
    assert submitted["model"] == "seedance-2.0-references"
    assert submitted["input"]["reference_image_urls"] == ["https://example.com/hero.png"]
    assert submitted["input"]["reference_audio_urls"] == ["https://example.com/voice.mp3"]
    assert submitted["input"]["resolution"] == "720P"
    assert submitted["input"]["duration"] == 8
    assert submitted["input"]["generate_audio"] is True


async def test_video_keyframes_and_text_modes_pick_the_right_variant(monkeypatch):
    submitted = []

    def handler(request):
        submitted.append(json.loads(request.content))
        return httpx.Response(202, json={"data": {"id": "vid-2", "status": "pending"}})

    mock_client(monkeypatch, "services.video.imagineart", handler)
    generator = ImagineArtVideoGenerator(video_config())
    await generator.submit(
        "slow pan", duration=5, aspect_ratio="16:9", generation_mode="keyframes",
        resolution="1080p", generate_audio=False,
        first_frame_url="https://example.com/first.png",
        last_frame_url="https://example.com/last.png",
    )
    assert submitted[-1]["model"] == "seedance-2.0-frames"
    assert submitted[-1]["input"]["image_url"] == "https://example.com/first.png"
    assert submitted[-1]["input"]["end_image_url"] == "https://example.com/last.png"
    # -frames 变体没有声明 generate_audio，不发送。
    assert "generate_audio" not in submitted[-1]["input"]

    await generator.submit(
        "waves", duration=-1, aspect_ratio="16:9", generation_mode="reference",
        resolution="720p",
    )
    assert submitted[-1]["model"] == "seedance-2.0"
    assert "duration" not in submitted[-1]["input"]  # 自动时长 = 不传 duration
    assert "generate_audio" not in submitted[-1]["input"]


async def test_video_minimax_rejects_reference_media(monkeypatch):
    generator = ImagineArtVideoGenerator(
        video_config(model="minimax-h3", model_type="minimax_h3"))
    with pytest.raises(Exception, match="没有参考素材变体"):
        await generator.submit(
            "hero walks in", duration=6, aspect_ratio="16:9",
            generation_mode="reference", resolution="768P",
            reference_images=["https://example.com/hero.png"],
        )


async def test_video_query_maps_statuses(monkeypatch):
    def handler(request):
        assert str(request.url) == f"{BASE_URL}/generations/vid-3/status"
        return httpx.Response(200, json={"data": {
            "id": "vid-3", "status": "completed",
            "videos": [{"url": "https://cdn.example.com/clip.mp4"}]}})

    mock_client(monkeypatch, "services.video.imagineart", handler)
    generator = ImagineArtVideoGenerator(video_config())
    result = await generator.query("vid-3")
    assert result["status"] == TaskStatusEnum.completed
    assert result["url"] == "https://cdn.example.com/clip.mp4"
    assert result["progress"] == 100
