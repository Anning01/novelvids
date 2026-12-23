from decimal import Decimal
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import HTTPException

from controllers.asset import asset_controller
from models.ai_task import AiTask
from models.asset import Asset
from models.audio_reference import AudioReference
from models.chapter import Chapter
from models.config import AiModelConfig
from models.novel import Novel
from models.scene import Scene
from models.usage_record import ModelUsageRecord
from models.video import Video
from schemas.video import VideoGenerateRequest, VideoReferenceMedia
from services.ai_task_executor import AiTaskExecutor
from services.billing import aggregation
from services.creation_agent.video_jobs import submit_video
from services.image_generation.capabilities import capabilities_for_config as image_capabilities_for_config
from services.video import get_generator
from services.video.base import VideoProviderError
from services.video.capabilities import capabilities_for, capabilities_for_config
from services.video.reference_media import reference_mention_syntax
from utils.enums import AiTaskTypeEnum, AssetTypeEnum, TaskStatusEnum, VideoModelTypeEnum
from utils.page import QueryParams


def test_happywan_base_limits_and_channel_overrides_including_unlimited():
    happy = capabilities_for("happywan")
    assert happy.reference_audio_duration_min == 2
    assert happy.reference_audio_duration_max == 45
    assert happy.reference_audio_total_duration_max == 45
    assert happy.max_total_references == 70
    assert happy.reference_audio_max_size_mb == 15

    video_cfg = AiModelConfig(
        task_type=AiTaskTypeEnum.video.value,
        name="HappyWan-Channel",
        base_url="",
        api_key="",
        model="happywan-pro",
        api_protocol="novelvids",
        video_model_type="happywan",
        processing_options={
            "video_capabilities": {
                "max_reference_images": 5,
                "max_total_references": None,
                "reference_image_max_size_mb": None,
                "reference_audio_duration_min": 2,
                "reference_audio_duration_max": 45,
            }
        },
    )
    resolved_v = capabilities_for_config(video_cfg)
    assert resolved_v.max_reference_images == 5
    assert resolved_v.max_total_references is None
    assert resolved_v.reference_image_max_size_mb is None

    image_cfg = AiModelConfig(
        task_type=AiTaskTypeEnum.reference_image.value,
        name="Image-Channel",
        base_url="",
        api_key="",
        model="seedream-custom",
        api_protocol="novelvids",
        image_model_type="seedream_5_lite",
        processing_options={
            "image_capabilities": {
                "max_reference_images": 15,
                "reference_image_max_size_mb": None,
            }
        },
    )
    resolved_i = image_capabilities_for_config(image_cfg)
    assert resolved_i.max_reference_images == 15
    assert resolved_i.reference_image_max_size_mb is None

    # studio_platform catalog omitting max_total_references inherits foundation limit (12 for minimax_h3),
    # while explicit null keeps unlimited (None).
    raw_h3 = capabilities_for("minimax_h3", "novelvids").public_dict()
    raw_h3.pop("max_total_references", None)
    platform_h3 = AiModelConfig(
        task_type=AiTaskTypeEnum.video.value,
        name="MiniMax H3 标准视频",
        base_url="",
        api_key="",
        model="h3_video",
        scope="studio_platform",
        api_protocol="novelvids",
        video_model_type="minimax_h3",
        processing_options={"video_capabilities": raw_h3},
    )
    assert capabilities_for_config(platform_h3).max_total_references == 12
    platform_h3_unlimited = AiModelConfig(
        task_type=AiTaskTypeEnum.video.value,
        name="MiniMax H3 无上限渠道",
        base_url="",
        api_key="",
        model="h3_video_unlim",
        scope="studio_platform",
        api_protocol="novelvids",
        video_model_type="minimax_h3",
        processing_options={"video_capabilities": {**raw_h3, "max_total_references": None}},
    )
    assert capabilities_for_config(platform_h3_unlimited).max_total_references is None


@pytest.mark.asyncio
async def test_unified_video_preserves_502_submit_reason_and_flattens_dict_error(monkeypatch):
    config = await AiModelConfig.create(
        task_type=AiTaskTypeEnum.video.value,
        name="HappyWan-JM",
        base_url="https://platform.example.test/v1",
        api_key="nv-secret",
        model="happywan-jm",
        api_protocol="novelvids",
        video_model_type="happywan",
        is_active=True,
    )
    client_type = httpx.AsyncClient
    upstream_msg = "***.wav 时长为 1.16s, audio 需在 2–45.2s 之间, 请裁剪后重新提交"

    def submit_502_handler(_request):
        return httpx.Response(
            502,
            json={"error": {"code": "InvalidParameter.AudioDuration", "message": upstream_msg}},
        )

    monkeypatch.setattr(
        "services.video.unified.httpx.AsyncClient",
        lambda **kw: client_type(
            transport=httpx.MockTransport(submit_502_handler),
            **{k: v for k, v in kw.items() if k != "transport"},
        ),
    )
    with pytest.raises(VideoProviderError) as exc:
        await get_generator(config).submit(prompt="A character speaking", duration=5)
    assert not exc.value.submission_uncertain
    assert "1.16s" in str(exc.value)
    assert "2–45.2s" in str(exc.value)

    def failed_poll_handler(_request):
        return httpx.Response(
            200,
            json={
                "id": "vid-1",
                "status": "failed",
                "error": {"code": "InvalidAudioDuration", "message": upstream_msg},
            },
        )

    monkeypatch.setattr(
        "services.video.unified.httpx.AsyncClient",
        lambda **kw: client_type(
            transport=httpx.MockTransport(failed_poll_handler),
            **{k: v for k, v in kw.items() if k != "transport"},
        ),
    )
    polled = await get_generator(config).query("vid-1")
    assert polled["status"] == TaskStatusEnum.failed
    assert isinstance(polled["metadata"]["error"], str)
    assert "1.16s" in polled["metadata"]["error"]


@pytest.mark.asyncio
async def test_billing_record_view_surfaces_video_and_dict_errors_and_redacts_urls():
    novel = await Novel.create(name="异常展示项目", author="tester")
    chapter = await Chapter.create(novel=novel, number=1, name="第1集", content="正文")
    scene = await Scene.create(chapter=chapter, sequence=1, prompt="镜头", duration=5)

    vid_str = await Video.create(
        scene=scene,
        model_type=VideoModelTypeEnum.wan.value,
        status=TaskStatusEnum.failed.value,
        metadata={
            "error": "https://private-supplier.example/v1/audio?token=secret123 ***.wav 时长为 1.16s, audio 需在 2–45.2s 之间, 请裁剪后重新提交"
        },
    )
    vid_dict = await Video.create(
        scene=scene,
        model_type=VideoModelTypeEnum.wan.value,
        status=TaskStatusEnum.failed.value,
        metadata={
            "error": {"code": "InvalidReference", "message": "参考图片尺寸不符合要求"}
        },
    )

    rec1 = await ModelUsageRecord.create(
        novel_id=novel.id,
        task_type=AiTaskTypeEnum.video.value,
        billing_type="video",
        model="happywan-jm",
        model_name="HappyWan-JM",
        video_id=vid_str.id,
        usage={},
        cost=Decimal("0"),
        status=TaskStatusEnum.failed.value,
    )
    rec2 = await ModelUsageRecord.create(
        novel_id=novel.id,
        task_type=AiTaskTypeEnum.video.value,
        billing_type="video",
        model="happywan-jm",
        model_name="HappyWan-JM",
        video_id=vid_dict.id,
        usage={},
        cost=Decimal("0"),
        status=TaskStatusEnum.failed.value,
    )

    listed = await aggregation.list_records(QueryParams(page=1, page_size=10, filters={"novel_id": novel.id}))
    by_id = {row.id: row for row in listed["items"]}

    err1 = by_id[rec1.id].error_message or ""
    assert "1.16s, audio 需在 2–45.2s 之间" in err1
    assert "private-supplier.example" not in err1
    assert "secret123" not in err1
    assert "[地址已隐去]" in err1

    err2 = by_id[rec2.id].error_message or ""
    assert "参考图片尺寸不符合要求" in err2


@pytest.mark.asyncio
async def test_ai_task_executor_fail_marks_reserved_video_row_failed():
    novel = await Novel.create(name="预留视频失败回写", author="tester")
    chapter = await Chapter.create(novel=novel, number=1, name="第1集", content="正文")
    scene = await Scene.create(chapter=chapter, sequence=1, prompt="镜头", duration=5)
    video = await Video.create(
        scene=scene,
        model_type=VideoModelTypeEnum.wan.value,
        status=TaskStatusEnum.queued.value,
        metadata={},
    )
    task = await AiTask.create(
        task_type=AiTaskTypeEnum.video.value,
        status=TaskStatusEnum.running.value,
        request_params={"video_id": video.id, "scene_id": scene.id},
        response_data={"video_id": video.id},
    )

    await AiTaskExecutor()._fail(task, "当前模型要求单段参考音频时长为 2-45 秒")
    await video.refresh_from_db()
    assert video.status == TaskStatusEnum.failed.value
    assert "2-45 秒" in (video.metadata or {}).get("error", "")


@pytest.mark.asyncio
async def test_submit_video_and_asset_preflight_intercept_limits_and_respect_unlimited(monkeypatch, tmp_path):
    monkeypatch.setattr("config.settings.MEDIA_PATH", str(tmp_path))
    monkeypatch.setattr("services.video.voice_references.settings.MEDIA_PATH", str(tmp_path))
    monkeypatch.setattr("services.video.reference_media.settings.MEDIA_PATH", str(tmp_path))
    monkeypatch.setattr("services.balance.ensure_solvent", AsyncMock())

    audio_dir = tmp_path / "audio-references"
    audio_dir.mkdir(parents=True)
    short_wav = audio_dir / "short.wav"
    short_wav.write_bytes(b"RIFF-short-wav")

    img_dir = tmp_path / "video-references"
    img_dir.mkdir(parents=True)
    big_img = img_dir / "oversized.png"
    big_img.write_bytes(b"x" * (2 * 1024 * 1024))

    monkeypatch.setattr(
        "services.video.reference_media._probe",
        lambda _path: {
            "format": {"duration": "1.16"},
            "streams": [{"codec_type": "audio", "codec_name": "pcm_s16le"}],
        },
    )

    voice = await AudioReference.create(
        nickname="短音色",
        gender="女",
        audio_url="/media/audio-references/short.wav",
        avatar_url="",
        asset_id="short-voice",
        source="upload",
        duration=None,
    )
    novel = await Novel.create(
        name="发送前拦截测试",
        author="tester",
        narrator_audio_reference_id=voice.id,
    )
    chapter = await Chapter.create(novel=novel, number=1, name="第1集", content="正文")
    scene = await Scene.create(
        chapter=chapter,
        sequence=1,
        prompt="清晨街道。",
        prompt_params={"narration": ["0s-2s: 旁白：天亮了。"]},
        duration=5,
    )
    happy_cfg = await AiModelConfig.create(
        task_type=AiTaskTypeEnum.video.value,
        name="HappyWan",
        base_url="https://platform.example.test/v1",
        api_key="nv-key",
        model="happywan",
        api_protocol="novelvids",
        video_model_type="happywan",
        processing_options={
            "video_capabilities": {
                "max_total_references": 2,
                "reference_image_max_size_mb": 1,
                "reference_audio_duration_min": 2,
                "reference_audio_duration_max": 45,
            }
        },
        is_active=True,
    )

    # 1. Intercept 1.16s AudioReference (even with duration=None in DB) BEFORE creating Video/AiTask
    with pytest.raises(HTTPException) as audio_exc:
        await submit_video(
            VideoGenerateRequest(scene_id=scene.id, model_config_id=happy_cfg.id, generate_audio=True)
        )
    assert audio_exc.value.status_code == 400
    assert "2-45" in str(audio_exc.value.detail)
    assert await Video.filter(scene_id=scene.id).count() == 0
    await voice.refresh_from_db()
    assert voice.duration == pytest.approx(1.16)

    # 2. Clear narration so audio passes, then test oversized image (> 1MB)
    scene.prompt_params = {"narration": []}
    scene.prompt = f"画面参考 {reference_mention_syntax('image', '/media/video-references/oversized.png')}"
    await scene.save()

    monkeypatch.setattr(
        "services.video.reference_media._probe",
        lambda _path: {
            "format": {},
            "streams": [{"codec_type": "video", "codec_name": "png", "width": 800, "height": 800}],
        },
    )

    with pytest.raises(HTTPException) as size_exc:
        await submit_video(
            VideoGenerateRequest(
                scene_id=scene.id,
                model_config_id=happy_cfg.id,
                generate_audio=False,
                reference_media=[
                    VideoReferenceMedia(
                        type="image",
                        url="/media/video-references/oversized.png",
                        mention_url="/media/video-references/oversized.png",
                        name="oversized.png",
                    )
                ],
            )
        )
    assert size_exc.value.status_code == 400
    assert "1MB" in str(size_exc.value.detail)
    assert await Video.filter(scene_id=scene.id).count() == 0

    # 3. Total references > max_total_references=2 blocked pre-flight
    happy_cfg.processing_options = {
        "video_capabilities": {
            "max_total_references": 2,
            "reference_image_max_size_mb": None,
        }
    }
    await happy_cfg.save()
    scene.prompt = (
        f"参考 {reference_mention_syntax('image', 'https://cdn.example/1.png')} "
        f"{reference_mention_syntax('image', 'https://cdn.example/2.png')} "
        f"{reference_mention_syntax('video', 'https://cdn.example/3.mp4')}"
    )
    await scene.save()
    with pytest.raises(HTTPException) as total_exc:
        await submit_video(
            VideoGenerateRequest(
                scene_id=scene.id,
                model_config_id=happy_cfg.id,
                generate_audio=False,
                reference_media=[
                    VideoReferenceMedia(type="image", url="https://cdn.example/1.png", mention_url="https://cdn.example/1.png", name="1.png"),
                    VideoReferenceMedia(type="image", url="https://cdn.example/2.png", mention_url="https://cdn.example/2.png", name="2.png"),
                    VideoReferenceMedia(type="video", url="https://cdn.example/3.mp4", mention_url="https://cdn.example/3.mp4", name="3.mp4", duration=3.0),
                ],
            )
        )
    assert total_exc.value.status_code == 400
    assert "2" in str(total_exc.value.detail)
    assert await Video.filter(scene_id=scene.id).count() == 0

    # 4. Asset image generation enforces channel override max_reference_images=1 & reference_image_max_size_mb=1
    asset = await Asset.create(
        novel=novel,
        asset_type=AssetTypeEnum.person.value,
        canonical_name="林逸",
        description="青衣少年",
    )
    img_cfg = await AiModelConfig.create(
        task_type=AiTaskTypeEnum.reference_image.value,
        name="ImageLimited",
        base_url="https://platform.example.test/v1",
        api_key="nv-key",
        model="seedream",
        api_protocol="novelvids",
        image_model_type="seedream_5_lite",
        processing_options={"image_capabilities": {"max_reference_images": 1, "reference_image_max_size_mb": 1}},
        is_active=True,
    )
    with pytest.raises(HTTPException) as asset_cnt_exc:
        await asset_controller.reference(
            asset.id,
            media_model_config_id=img_cfg.id,
            reference_images=["https://cdn.example/a.png", "https://cdn.example/b.png"],
        )
    assert asset_cnt_exc.value.status_code == 400
    assert "1" in str(asset_cnt_exc.value.detail)

    with pytest.raises(HTTPException) as asset_size_exc:
        await asset_controller.reference(
            asset.id,
            media_model_config_id=img_cfg.id,
            reference_images=["/media/video-references/oversized.png"],
        )
    assert asset_size_exc.value.status_code == 400
    assert "1MB" in str(asset_size_exc.value.detail)


@pytest.mark.asyncio
async def test_sync_platform_models_accepts_sub2api_models_contract_and_nullable_duration_overrides(monkeypatch):
    from services import studio_platform

    sub2api_catalog = {
        "object": "list",
        "groups": [{"id": 38, "key": "grp-38", "name": "自营视频与生图", "platform": "openai"}],
        "data": [
            {
                "id": "happywan-jm",
                "name": "HappyWan-JM",
                "group_id": 38,
                "group_key": "grp-38",
                "group_name": "自营视频与生图",
                "is_active": True,
                "task_types": [4],
                "video_model_type": "happywan",
                "pricing": {
                    "type": "video",
                    "currency": "CNY",
                    "billing_unit": "second",
                    "prices": {"720p": 0.25, "1080p": 0.40},
                },
                "video_capabilities": {
                    **capabilities_for("happywan", "novelvids").public_dict(),
                    "resolutions": ["720p", "1080p"],
                    "default_resolution": "720p",
                    "max_reference_images": 6,
                    "max_total_references": None,
                    "reference_audio_duration_max": None,
                },
                "capability_overrides": {
                    "max_reference_images": 6,
                    "max_total_references": None,
                    "reference_audio_duration_max": None,
                },
            },
            {
                "id": "gpt-image-1.5",
                "name": "GPT Image 1.5",
                "group_id": 38,
                "group_key": "grp-38",
                "group_name": "自营视频与生图",
                "is_active": True,
                "task_types": [2],
                "image_model_type": "gpt_image_1_5",
                "reference_image_urls": True,
                "pricing": {
                    "type": "image",
                    "currency": "CNY",
                    "prices": {"1K": 0.12, "2K": 0.24},
                },
                "image_capabilities": {
                    "clarities": ["1K", "2K"],
                    "default_clarity": "1K",
                    "aspect_ratios": ["1:1", "16:9", "9:16", "4:3", "3:4", "3:2", "2:3", "21:9"],
                    "default_aspect_ratio": "16:9",
                    "output_formats": ["png", "jpeg", "webp"],
                    "default_output_format": "png",
                    "generation_counts": [1, 2, 3, 4],
                    "default_generation_count": 1,
                    "max_reference_images": 10,
                    "reference_image_max_size_mb": None,
                },
            },
        ],
    }

    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        studio_platform.httpx,
        "AsyncClient",
        lambda **kw: real_client(**kw, transport=httpx.MockTransport(lambda _: httpx.Response(200, json=sub2api_catalog))),
    )
    res = await studio_platform.sync_platform_models("nv_joint_test")
    assert res["synced"] == 2
    assert res.get("unsupported", {}) == {}

    vid_row = await AiModelConfig.get(model="happywan-jm", group_key="grp-38")
    vid_caps = capabilities_for_config(vid_row)
    assert vid_caps.max_reference_images == 6
    assert vid_caps.max_total_references is None
    assert vid_caps.reference_audio_duration_max is None
    assert vid_caps.reference_audio_duration_min == 2

    img_row = await AiModelConfig.get(model="gpt-image-1.5", group_key="grp-38")
    img_caps = image_capabilities_for_config(img_row)
    assert img_caps.max_reference_images == 10
    assert img_caps.reference_image_max_size_mb is None


@pytest.mark.asyncio
async def test_unified_video_400_with_cat_request_id_rejects_and_settles_usage_record(monkeypatch):
    from models.studio_call import StudioCall

    novel = await Novel.create(name="400回执结算", author="tester")
    chapter = await Chapter.create(novel=novel, number=1, name="第1集", content="正文")
    scene = await Scene.create(chapter=chapter, sequence=1, prompt="镜头", duration=5)
    video = await Video.create(scene=scene, model_type=VideoModelTypeEnum.wan.value, status=TaskStatusEnum.queued.value, metadata={})
    config = await AiModelConfig.create(
        task_type=AiTaskTypeEnum.video.value,
        name="HappyWan（OB 渠道）",
        base_url="https://platform.example.test/v1",
        api_key="nv-secret",
        model="happywan-ob",
        scope="studio_platform",
        api_protocol="novelvids",
        video_model_type="happywan",
        pricing={"currency": "CNY", "type": "video", "billing_unit": "second", "prices": {"720p": 0.2}},
        platform_pricing={"currency": "CNY", "type": "video", "billing_unit": "second", "prices": {"720p": 0.2}},
        is_active=True,
    )
    monkeypatch.setattr("services.balance.ensure_solvent", AsyncMock())
    client_type = httpx.AsyncClient

    def submit_400_handler(_request):
        return httpx.Response(
            400,
            headers={"X-Cat-Request-Id": "77fc89cd-23d0-4f92-ae2e-d2a9f0e092e3"},
            json={
                "error": {
                    "code": "InvalidParameter.AudioDuration",
                    "message": "参考音频时长为 13.20s，当前模型要求 2–10s，请裁剪后重新提交",
                }
            },
        )

    monkeypatch.setattr(
        "services.video.unified.httpx.AsyncClient",
        lambda **kw: client_type(
            transport=httpx.MockTransport(submit_400_handler),
            **{k: v for k, v in kw.items() if k != "transport"},
        ),
    )
    with pytest.raises(VideoProviderError) as exc:
        await get_generator(config).submit(prompt="镜头", duration=5, billing_video_id=video.id)
    assert exc.value.status_code == 400
    assert not exc.value.submission_uncertain
    assert "2–10s" in str(exc.value)

    call = await StudioCall.all().first()
    assert call is not None and call.state == "rejected"
    usage = await ModelUsageRecord.get(id=call.usage_record_id)
    assert usage.status == TaskStatusEnum.failed.value
    assert usage.settlement_status == "settled"
    assert usage.cost == Decimal("0")
