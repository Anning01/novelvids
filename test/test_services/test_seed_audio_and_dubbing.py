"""Regression tests for SeedAudio-1.5 audio enhancement, drama dubbing, SRT validation, and Seedance 2.5 mov format."""
from __future__ import annotations

from decimal import Decimal
import json
from pathlib import Path
from uuid import uuid4

import httpx
import pytest

from auth.deps import AuthContext
from auth.models import Team, TeamMember, User
from config import settings
from main import app as _novelvids_app  # noqa: F401 - registers task handlers on ai_task_executor
from models.ai_task import AiTask
from models.audio_reference import AudioReference
from models.chapter import Chapter
from models.chapter_export import ChapterExport
from models.config import AiModelConfig, StudioPlatformConnection
from models.drama_dubbing import DramaDubbingTask
from models.novel import Novel
from models.scene import Scene
from models.usage_record import ModelUsageRecord
from models.video import Video
from prompts.seed_audio import build_seed_audio_enhancement_script
from schemas.drama_dubbing import DubbingBatchCreateIn, DubbingSourceItemIn, VideoAudioEnhanceIn
from services.ai_task_executor import ai_task_executor
from services.balance import top_up
from services.billing.pricing import compute_seed_audio_cost, validate_seed_audio_pricing
from services.billing.record_view import BillingRecordView
from services.schema_compat import ensure_drama_dubbing_schema
from services.seed_audio import provider as seed_provider_mod
from services.seed_audio.audio_enhancement import (
     build_video_audio_enhancement_draft,
    enhance_existing_video_audio,
)
from services.seed_audio.constants import validate_srt_bytes
from services.seed_audio.dubbing import create_dubbing_batch, get_dubbing_capabilities
from services.seed_audio.media import PreparedSeedVideo
from services.studio_platform import sync_platform_models
from services.video.capabilities import capabilities_for_config
from utils.enums import AiTaskTypeEnum, TaskStatusEnum
from utils.page import QueryParams


def test_seed_audio_prompt_converter_preserves_verbatim_dialogue_and_voice_bindings_without_asr():
    director_prompt = (
        "画风：电影感\n"
        "[画面美学风格]：Shot on ARRI Alexa Mini LF, Cooke lens.\n"
        "[环境光影]：暖黄烛火从侧逆方向打来。\n"
        "镜号：1 | 场次：夜晚 | @{天衍宗宫殿·内殿} | @{镜头时长:3s} | 近景 | 平视 | 固定 | "
        "（@{凌清寒}指间夹着@{炼气丹}）放入@{锦绣玉盒}递向@{苏玄}。 | 备注：无\n"
        "台词：[含笑递出] @{凌清寒}：这一枚炼气丹，算是奖励你的！\n"
        "音效：玉盒闭合的清响\n"
        "镜号：2 | 场次：夜晚 | @{天衍宗宫殿·内殿} | @{镜头时长:2s} | 近景 | 平视 | 固定 | "
        "@{苏玄}停步侧头回了一句。 | 备注：无\n"
        "台词：[冷硬] @{苏玄}：不用你管！\n"
        "音效：靴底踏过石砖的回声\n"
        "强约束内容：\n"
        "【禁止字幕、配乐】：视频全程禁止出现任何字幕。"
    )
    voices = [
        {"nickname": "清雅女声", "subjects": ["凌清寒"]},
        {"nickname": "冷冽少年", "subjects": ["苏玄"]},
    ]
    zh_script = build_seed_audio_enhancement_script(
        director_prompt,
        duration_seconds=5.0,
        voice_bindings=voices,
        language="zh",
    )
    assert "这一枚炼气丹，算是奖励你的！" in zh_script
    assert "不用你管！" in zh_script
    assert "凌清寒（@音频1）" in zh_script
    assert "苏玄（@音频2）" in zh_script
    assert "玉盒闭合的清响" in zh_script
    assert "靴底踏过石砖的回声" in zh_script
    assert "Shot on ARRI" not in zh_script
    assert "禁止字幕" not in zh_script

    en_script = build_seed_audio_enhancement_script(
        "Shot: 1 | Scene: Night | Hall | 3s | Close shot | Eye level | Static | Alex steps back.\n"
        "Dialogue: [firm] Alex: Do not follow me!\n"
        "Sound Effects: Rain hitting stone",
        duration_seconds=3.0,
        voice_bindings=[{"nickname": "AlexVoice", "subjects": ["Alex"]}],
        language="en",
    )
    assert 'Alex (@音频1) says in a firm tone: "Do not follow me!"' in en_script
    assert "Rain hitting stone" in en_script


def test_srt_validation_enforces_utf8_non_overlapping_and_15s_ceiling():
    valid_srt = (
        "1\n"
        "00:00:00,500 --> 00:00:03,200\n"
        "What is happening here?\n\n"
        "2\n"
        "00:00:03,400 --> 00:00:06,800\n"
        "Stay behind me!\n"
    ).encode("utf-8")
    cues, max_end = validate_srt_bytes(valid_srt)
    assert cues == 2
    assert max_end == 6.8

    # Non-UTF8 rejected
    with pytest.raises(ValueError, match="UTF-8"):
        validate_srt_bytes(b"\xff\xfe\x00\x00invalid")

    # Overlapping cue rejected
    overlapping = (
        "1\n00:00:01,000 --> 00:00:04,000\nLine A\n\n"
        "2\n00:00:03,000 --> 00:00:05,000\nLine B\n"
    ).encode("utf-8")
    with pytest.raises(ValueError, match="不可重叠"):
        validate_srt_bytes(overlapping)

    # >15s single cue rejected
    too_long = "1\n00:00:00,000 --> 00:00:16,500\nToo long cue\n".encode("utf-8")
    with pytest.raises(ValueError, match="15 秒"):
        validate_srt_bytes(too_long)


async def test_platform_sync_imports_seed_audio_models_and_seedance25_mov_format(monkeypatch):
    await ensure_drama_dubbing_schema()
    await ensure_drama_dubbing_schema()  # Idempotent on repeated startup

    pricing_ae = validate_seed_audio_pricing(
        {"type": "audio_enhancement", "currency": "CNY", "billing_unit": "minute", "price_per_minute": 6.0, "discount": 0.8},
        expected_type="audio_enhancement",
    )
    assert compute_seed_audio_cost(15.0, pricing_ae, expected_type="audio_enhancement") == Decimal("1.200000")

    await StudioPlatformConnection.update_or_create(id=1, defaults={"api_key": "nv_test_key"})

    from services.video.capabilities import CAPABILITIES
    from utils.enums import VideoGenerationModelTypeEnum
    seedance25_caps = CAPABILITIES[VideoGenerationModelTypeEnum.seedance_2_5].public_dict()

    def route(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={
            "data": [
                {
                    "id": "doubao-seed-audio-1-5-261128",
                    "name": "火山 SeedAudio-1.5 音频质感增强",
                    "task_types": [15],
                    "group_id": 25,
                    "group_key": "grp-25",
                    "group_name": "25 火山官方8折",
                    "group_multiplier": 0.8,
                    "concurrency": 5,
                    "is_active": True,
                    "recommended_default": True,
                    "pricing": {
                        "type": "audio_enhancement",
                        "currency": "CNY",
                        "billing_unit": "minute",
                        "price_per_minute": 4.8,
                    },
                },
                {
                    "id": "doubao-seed-audio-1-5-dubbing",
                    "name": "火山 SeedAudio-1.5 短剧出海翻译",
                    "task_types": [16],
                    "group_id": 25,
                    "group_key": "grp-25",
                    "group_name": "25 火山官方8折",
                    "group_multiplier": 0.8,
                    "concurrency": 5,
                    "is_active": True,
                    "recommended_default": True,
                    "pricing": {
                        "type": "drama_dubbing",
                        "currency": "CNY",
                        "billing_unit": "minute",
                        "price_per_minute": 3.2,
                    },
                },
                {
                    "id": "doubao-seedance-2-5-260817",
                    "name": "即梦 Seedance 2.5",
                    "task_types": [4],
                    "video_model_type": "seedance_2_5",
                    "video_capabilities": seedance25_caps,
                    "concurrency": 2,
                    "is_active": True,
                    "pricing": {
                        "type": "video",
                        "currency": "CNY",
                        "billing_unit": "token",
                        "prices": {"480p": 70.0, "720p": 70.0, "1080p": 77.0},
                        "video_reference_prices": {"480p": 42.0, "720p": 42.0, "1080p": 46.0},
                    },
                },
            ]
        })

    original = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: original(**kw, transport=httpx.MockTransport(route)))
    result = await sync_platform_models()
    assert result["synced"] == 3

    ae_cfg = await AiModelConfig.get(model="doubao-seed-audio-1-5-261128")
    assert ae_cfg.task_type == AiTaskTypeEnum.audio_enhancement.value
    assert ae_cfg.pricing["price_per_minute"] == 4.8

    dub_cfg = await AiModelConfig.get(model="doubao-seed-audio-1-5-dubbing")
    assert dub_cfg.task_type == AiTaskTypeEnum.drama_dubbing.value
    assert dub_cfg.pricing["price_per_minute"] == 3.2

    vid_cfg = await AiModelConfig.get(model="doubao-seedance-2-5-260817")
    caps = capabilities_for_config(vid_cfg)
    assert list(caps.output_formats) == ["mp4", "mov"]


async def test_audio_enhancement_replaces_video_in_place_and_keeps_raw_video_in_billing_records(monkeypatch, tmp_path):
    media_root = tmp_path / "media"
    (media_root / "videos").mkdir(parents=True, exist_ok=True)
    raw_file = media_root / "videos" / "shot1-raw.mp4"
    raw_file.write_bytes(b"FAKE_RAW_MP4_DATA" * 64)
    monkeypatch.setattr(settings, "MEDIA_PATH", str(media_root))
    monkeypatch.setattr(seed_provider_mod, "POLL_INTERVAL_SECONDS", 0.01)

    user = await User.create(username="ae-creator")
    team = await Team.create(name="AE-Team")
    membership = await TeamMember.create(team=team, user=user, role="creator")
    await top_up(team.id, Decimal("20.00"), operator_user_id=user.id)

    cfg = await AiModelConfig.create(
        task_type=AiTaskTypeEnum.audio_enhancement.value,
        task_types=[AiTaskTypeEnum.audio_enhancement.value],
        name="SeedAudio-1.5 音频增强",
        base_url="https://cat.example/v1",
        api_key="nv_studio_key",
        model="doubao-seed-audio-1-5-261128",
        api_protocol="novelvids",
        scope="studio_platform",
        is_active=True,
        concurrency=3,
        pricing={"type": "audio_enhancement", "currency": "CNY", "billing_unit": "minute", "price_per_minute": 4.8},
    )

    voice = await AudioReference.create(
        nickname="清冷男声",
        gender="male",
        audio_url="/media/voices/suxuan.wav",
        avatar_url="",
        asset_id="voice-sx",
        is_active=True,
    )
    (media_root / "voices").mkdir(parents=True, exist_ok=True)
    (media_root / "voices" / "suxuan.wav").write_bytes(b"RIFF_FAKE_WAV_DATA")

    novel = await Novel.create(name="吞天鼎", team_id=team.id)
    chapter = await Chapter.create(novel=novel, number=1, name="断情绝义", content="正文")
    scene = await Scene.create(
        chapter=chapter,
        sequence=1,
        duration=15,
        prompt="镜号：1 | 场次：夜晚 | 内殿 | 15s | 近景 | 平视 | 固定 | 苏玄侧头。\n台词：[冷硬] 苏玄：不用你管！\n音效：玉盒轻响",
    )
    video = await Video.create(
        scene=scene,
        model_type=4,
        url="/media/videos/shot1-raw.mp4",
        status=TaskStatusEnum.completed.value,
        metadata={
            "novel_id": novel.id,
            "team_id": team.id,
            "user_id": user.id,
            "duration": 15,
            "source_prompt": scene.prompt,
            "voice_references": [{"reference_id": voice.id, "nickname": "清冷男声", "kind": "character", "subjects": ["苏玄"]}],
        },
    )

    ctx = AuthContext(user=user, team_id=team.id, membership=membership)
    draft = await build_video_audio_enhancement_draft(video.id, ctx)
    assert "不用你管！" in draft.default_prompt
    assert "@音频1" in draft.default_prompt

    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def fake_prepare(src_path: Path):
        yield PreparedSeedVideo(
            provider_path=src_path,
            original_path=src_path,
            original_duration=15.0,
            original_width=1280,
            original_height=720,
            needs_local_remux=False,
        )

    async def fake_resolve(config_arg, team_arg, source):
        return f"https://cat-media.invalid/{Path(str(source)).name}"

    async def fake_poster(*args, **kwargs):
        return None

    monkeypatch.setattr("services.seed_audio.audio_enhancement.prepare_seed_audio_video", fake_prepare)
    monkeypatch.setattr("services.seed_audio.audio_enhancement.resolve_seed_input_url", fake_resolve)
    monkeypatch.setattr("services.seed_audio.audio_enhancement.try_extract_erasure_poster", fake_poster)

    req_id = str(uuid4())
    captured_submit: dict = {}

    def transport_handler(req: httpx.Request) -> httpx.Response:
        if req.method == "POST" and req.url.path.endswith("/api/v3/audio/tasks"):
            captured_submit.update(json.loads(req.content))
            return httpx.Response(200, headers={"X-Cat-Request-Id": req_id}, json={"id": "sa-task-1", "status": "queued"})
        if req.method == "GET" and "/api/v3/audio/tasks/sa-task-1" in req.url.path:
            return httpx.Response(200, json={
                "id": "sa-task-1",
                "status": "succeeded",
                "result": {
                    "id": "cg-ark-1",
                    "content": {"video_url": "https://ark-out.example/enhanced.mp4", "audios": [{"url": "https://ark-out.example/enhanced.wav"}]},
                    "usage": {"duration_ms": 15000, "final_duration_ms": 15000},
                },
            })
        if req.method == "GET" and req.url.host == "ark-out.example":
            return httpx.Response(200, content=b"ENHANCED_MP4_STREAM_BYTES" * 80)
        if req.method == "GET" and req.url.path.endswith("/requests"):
            rk = req.url.params.get("request_key")
            return httpx.Response(200, json={
                "id": req_id,
                "request_key": rk,
                "model": cfg.model,
                "status": "completed",
                "usage": {"duration_ms": 15000, "final_duration_ms": 15000, "seconds": 15.0},
                "pricing": cfg.pricing,
                "settlement": {"status": "settled", "amount": "1.200000", "currency": "CNY"},
            })
        raise AssertionError(f"Unexpected HTTP call: {req.method} {req.url}")

    original_http = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: original_http(**kw, transport=httpx.MockTransport(transport_handler)))

    _, ai_task = await enhance_existing_video_audio(
        video.id,
        VideoAudioEnhanceIn(
            model_config_id=cfg.id,
            prompt="总时长约 15 秒。苏玄（@音频1）以冷硬语气说：“天衍宗的事，不用你管！”",
        ),
        ctx,
    )
    await ai_task_executor.run(ai_task)
    await ai_task.refresh_from_db()
    assert ai_task.status == TaskStatusEnum.completed.value, f"status={ai_task.status} err={ai_task.error_message}"

    # Verify outbound payload preserved corrected text and bound reference_video + reference_audio
    roles = [c.get("role") or c.get("type") for c in captured_submit["content"]]
    assert roles == ["text", "reference_video", "reference_audio"]
    assert "天衍宗的事，不用你管！" in captured_submit["content"][0]["text"]

    # Verify recoverable versioned behavior (matching HD video enhancement):
    # original Video row remains 100% untouched, while a new audio-enhanced Video version is created and selected!
    assert await Video.filter(scene_id=scene.id).count() == 2
    original_video = await Video.get(id=video.id)
    assert original_video.url == "/media/videos/shot1-raw.mp4"
    result_vid_id = original_video.metadata["auto_audio_enhancement"]["result_video_id"]
    assert result_vid_id != original_video.id

    enhanced_video = await Video.get(id=result_vid_id)
    assert enhanced_video.url.startswith("/media/seed-audio/enhanced/")
    assert enhanced_video.metadata["raw_video_url"] == "/media/videos/shot1-raw.mp4"
    assert enhanced_video.metadata["audio_enhanced"] is True
    assert enhanced_video.metadata["audio_enhancement_source_video_id"] == original_video.id

    await scene.refresh_from_db()
    assert scene.metadata["current_video_id"] == enhanced_video.id

    # Draft queried from the enhanced version includes both original & enhanced versions so user can reject/restore original!
    draft_after = await build_video_audio_enhancement_draft(enhanced_video.id, ctx)
    assert draft_after.root_source_video_id == original_video.id
    assert len(draft_after.versions) == 2
    assert draft_after.versions[0].is_original is True and draft_after.versions[0].applied_to_scene is False
    assert draft_after.versions[1].is_original is False and draft_after.versions[1].applied_to_scene is True

    # User chooses NOT to use the enhanced result -> restores original video in one click while keeping enhanced version in history
    from controllers.video import video_controller
    await video_controller.select_current(original_video.id)
    await scene.refresh_from_db()
    assert scene.metadata["current_video_id"] == original_video.id
    draft_restored = await build_video_audio_enhancement_draft(original_video.id, ctx)
    assert draft_restored.versions[0].applied_to_scene is True
    assert draft_restored.versions[1].applied_to_scene is False

    # Billing ledger charged 15s / 60 * 4.8 = 1.20 CNY, flipped status to COMPLETED (3), and exposes both enhanced & raw video URLs
    refreshed_team = await Team.get(id=team.id)
    assert refreshed_team.balance == Decimal("18.800000")
    ae_ledger = await ModelUsageRecord.get(ai_task_id=ai_task.id)
    assert ae_ledger.status == TaskStatusEnum.completed.value
    assert ae_ledger.video_id == enhanced_video.id
    assert ae_ledger.settlement_status == "settled"
    assert ae_ledger.duration_seconds is not None and ae_ledger.duration_seconds >= 0
    view = await BillingRecordView(ModelUsageRecord.filter(ai_task_id=ai_task.id)).list(QueryParams(page=1, page_size=10))
    item = view["items"][0]
    assert item.billing_type == "audio_enhancement"
    assert item.status == TaskStatusEnum.completed.value
    assert item.source_media_url == "/media/videos/shot1-raw.mp4"
    assert enhanced_video.url in item.media_urls


async def test_drama_dubbing_multi_episode_batch_and_failure_zero_charge(monkeypatch, tmp_path):
    media_root = tmp_path / "media"
    media_root.mkdir(parents=True, exist_ok=True)
    export_root = tmp_path / "chapter_exports"
    export_root.mkdir(parents=True, exist_ok=True)
    ep1_file = export_root / "ep1.mp4"
    ep2_file = export_root / "ep2.mp4"
    ep1_file.write_bytes(b"EP1_VIDEO_DATA" * 80)
    ep2_file.write_bytes(b"EP2_VIDEO_DATA" * 80)
    monkeypatch.setattr(settings, "MEDIA_PATH", str(media_root))
    monkeypatch.setattr(settings, "CHAPTER_EXPORT_PATH", str(export_root))
    monkeypatch.setattr(seed_provider_mod, "POLL_INTERVAL_SECONDS", 0.01)

    user = await User.create(username="dub-creator")
    team = await Team.create(name="Dub-Team")
    dub_membership = await TeamMember.create(team=team, user=user, role="creator")
    await top_up(team.id, Decimal("30.00"), operator_user_id=user.id)

    cfg = await AiModelConfig.create(
        task_type=AiTaskTypeEnum.drama_dubbing.value,
        task_types=[AiTaskTypeEnum.drama_dubbing.value],
        name="SeedAudio-1.5 短剧出海",
        base_url="https://cat.example/v1",
        api_key="nv_studio_key",
        model="doubao-seed-audio-1-5-dubbing",
        api_protocol="novelvids",
        scope="studio_platform",
        is_active=True,
        concurrency=3,
        pricing={"type": "drama_dubbing", "currency": "CNY", "billing_unit": "minute", "price_per_minute": 3.0},
    )

    novel = await Novel.create(name="山洞奇遇", team_id=team.id)
    ch1 = await Chapter.create(novel=novel, number=1, name="第1集", content="a")
    ch2 = await Chapter.create(novel=novel, number=2, name="第2集", content="b")
    t1 = await AiTask.create(task_type=4, status=TaskStatusEnum.completed.value, request_params={})
    t2 = await AiTask.create(task_type=4, status=TaskStatusEnum.completed.value, request_params={})
    await ChapterExport.create(
        novel_id=novel.id, chapter_id=ch1.id, task=t1, source_version="v1", recipe={"kind": "compose"}, identity_key="exp-ep1",
        media_ref="/media/exports/ep1.mp4", collection_complete=True, output_probe={"duration": 30.0, "size_bytes": 1024},
    )
    await ChapterExport.create(
        novel_id=novel.id, chapter_id=ch2.id, task=t2, source_version="v1", recipe={"kind": "compose"}, identity_key="exp-ep2",
        media_ref="/media/exports/ep2.mp4", collection_complete=True, output_probe={"duration": 30.0, "size_bytes": 1024},
    )

    ctx = AuthContext(user=user, team_id=team.id, membership=dub_membership)
    caps = await get_dubbing_capabilities(ctx)
    assert caps.available is True
    assert len(caps.languages) == 30

    async def fake_probe(path: Path):
        return 30.0, 1080, 1920

    async def fake_poster(*args, **kwargs):
        return None

    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def fake_prepare(src_path: Path):
        yield PreparedSeedVideo(
            provider_path=src_path,
            original_path=src_path,
            original_duration=30.0,
            original_width=1080,
            original_height=1920,
            needs_local_remux=False,
        )

    async def fake_resolve(config_arg, team_arg, source):
        return f"https://cat-media.invalid/{Path(str(source)).name}"

    monkeypatch.setattr("services.video_erasure.history.probe_video_file", fake_probe)
    monkeypatch.setattr("services.video_erasure.history.try_extract_erasure_poster", fake_poster)
    monkeypatch.setattr("services.seed_audio.dubbing.prepare_seed_audio_video", fake_prepare)
    monkeypatch.setattr("services.seed_audio.dubbing.resolve_seed_input_url", fake_resolve)
    monkeypatch.setattr("services.seed_audio.dubbing.try_extract_erasure_poster", fake_poster)

    pairs = await create_dubbing_batch(
        DubbingBatchCreateIn(
            items=[DubbingSourceItemIn(chapter_id=ch1.id), DubbingSourceItemIn(chapter_id=ch2.id)],
            target_languages=["en", "id"],
            model_config_id=cfg.id,
            mode="auto",
            dialogue_enhancement="medium",
            output_format="wav",
            sample_rate=44100,
            glossaries=[{"source": "苏玄", "target": "Su Xuan"}],
            include_subtitles=True,
            include_source_subtitles=True,
        ),
        ctx,
    )
    # 2 episodes × 2 languages = 4 batch tasks
    assert len(pairs) == 4

    # Task 0 succeeds (30s @ 3.0 CNY/min = 1.50 CNY); Task 1 fails upstream -> MUST charge 0 CNY!
    req_id_ok = str(uuid4())
    req_id_fail = str(uuid4())
    call_counter = {"n": 0}
    submitted_payloads: list[dict] = []

    def transport_handler(req: httpx.Request) -> httpx.Response:
        if req.method == "POST" and req.url.path.endswith("/api/v3/audio/tasks"):
            call_counter["n"] += 1
            body = json.loads(req.content)
            submitted_payloads.append(body)
            if call_counter["n"] == 1:
                return httpx.Response(200, headers={"X-Cat-Request-Id": req_id_ok}, json={"id": "dub-ok", "status": "queued"})
            return httpx.Response(200, headers={"X-Cat-Request-Id": req_id_fail}, json={"id": "dub-fail", "status": "queued"})
        if req.method == "GET" and "/api/v3/audio/tasks/dub-ok" in req.url.path:
            return httpx.Response(200, json={
                "id": "dub-ok",
                "status": "succeeded",
                "result": {
                    "id": "cg-dub-ok",
                    "content": {
                        "video_url": "https://ark-out.example/dub.mp4",
                        "audios": [{"url": "https://ark-out.example/dub.wav"}],
                        "subtitles": [{"format": "srt", "url": "https://ark-out.example/target.srt"}],
                        "subtitles_source": [{"format": "srt", "url": "https://ark-out.example/source.srt"}],
                    },
                    "usage": {"duration_ms": 30000, "final_duration_ms": 30000},
                },
            })
        if req.method == "GET" and "/api/v3/audio/tasks/dub-fail" in req.url.path:
            return httpx.Response(200, json={
                "id": "dub-fail",
                "status": "failed",
                "error": {"message": "Upstream dubbing failed"},
            })
        if req.method == "GET" and req.url.host == "ark-out.example":
            return httpx.Response(200, content=b"DUBBED_OUTPUT_CONTENT" * 40)
        if req.method == "GET" and req.url.path.endswith("/requests"):
            rk = req.url.params.get("request_key")
            if rk == str(pairs[0][0].id):
                return httpx.Response(200, json={
                    "id": req_id_ok,
                    "request_key": rk,
                    "model": cfg.model,
                    "status": "completed",
                    "usage": {"duration_ms": 30000, "final_duration_ms": 30000, "seconds": 30.0},
                    "pricing": cfg.pricing,
                    "settlement": {"status": "settled", "amount": "1.500000", "currency": "CNY"},
                })
            return httpx.Response(200, json={
                "id": req_id_fail,
                "request_key": rk,
                "model": cfg.model,
                "status": "failed",
                "usage": {},
                "pricing": cfg.pricing,
                "settlement": {"status": "not_charged", "amount": "0", "currency": "CNY"},
            })
        raise AssertionError(f"Unexpected HTTP call: {req.method} {req.url}")

    original_http = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: original_http(**kw, transport=httpx.MockTransport(transport_handler)))

    await ai_task_executor.run(pairs[0][1])
    await ai_task_executor.run(pairs[1][1])

    # Verify strict dubbing payload contract (ONLY dubbing_video role, glossaries forwarded, subtitles requested)
    first_payload = submitted_payloads[0]
    assert first_payload["content"] == [
        {"type": "video_url", "role": "dubbing_video", "video_url": {"url": first_payload["content"][0]["video_url"]["url"]}}
    ]
    assert first_payload["dubbing_config"]["target_language"] == "en"
    assert first_payload["dubbing_config"]["glossaries"] == [{"source": "苏玄", "target": "Su Xuan"}]
    assert "subtitles.srt" in first_payload["include"]

    row_ok = await DramaDubbingTask.get(id=pairs[0][0].id)
    assert row_ok.status == TaskStatusEnum.completed.value
    assert row_ok.result_video_ref and row_ok.result_audio_ref and row_ok.result_subtitle_ref
    assert row_ok.actual_cost == Decimal("1.500000")

    row_fail = await DramaDubbingTask.get(id=pairs[1][0].id)
    assert row_fail.status == TaskStatusEnum.failed.value

    # Team balance only deducted 1.50 CNY for the succeeded task; failed task charged 0 CNY!
    refreshed_team = await Team.get(id=team.id)
    assert refreshed_team.balance == Decimal("28.500000")
    failed_ledger = await ModelUsageRecord.get(ai_task_id=pairs[1][1].id)
    assert failed_ledger.cost == Decimal("0")


async def test_schema_compat_repeated_startup_and_api_routes(monkeypatch):
    from httpx import ASGITransport, AsyncClient
    from auth.deps import get_auth_context
    from config import settings
    from services.schema_compat import ensure_usage_record_schema

    monkeypatch.setattr(settings, "AUTH_ENABLED", True)

    # Repeated startup compatibility must be idempotent and preserve existing rows
    await ensure_usage_record_schema()
    await ensure_drama_dubbing_schema()

    user = await User.create(username="route-creator")
    team = await Team.create(name="Route-Team")
    membership = await TeamMember.create(team=team, user=user, role="creator")

    await AiModelConfig.create(
        task_type=AiTaskTypeEnum.drama_dubbing.value,
        task_types=[AiTaskTypeEnum.drama_dubbing.value],
        name="SeedAudio 出海路由测试",
        base_url="https://cat.example/v1",
        api_key="nv_studio_key",
        model="doubao-seed-audio-1-5-dubbing",
        api_protocol="novelvids",
        scope="studio_platform",
        is_active=True,
        concurrency=2,
        pricing={"type": "drama_dubbing", "currency": "CNY", "billing_unit": "minute", "price_per_minute": 3.2},
    )
    await AiModelConfig.create(
        task_type=AiTaskTypeEnum.audio_enhancement.value,
        task_types=[AiTaskTypeEnum.audio_enhancement.value],
        name="SeedAudio 增强路由测试",
        base_url="https://cat.example/v1",
        api_key="nv_studio_key",
        model="doubao-seed-audio-1-5-261128",
        api_protocol="novelvids",
        scope="studio_platform",
        is_active=True,
        concurrency=2,
        pricing={"type": "audio_enhancement", "currency": "CNY", "billing_unit": "minute", "price_per_minute": 4.8},
    )

    novel = await Novel.create(name="路由项目", team_id=team.id)
    chapter = await Chapter.create(novel=novel, number=1, name="第1集", content="正文")
    scene = await Scene.create(chapter=chapter, sequence=1, duration=10, prompt="台词：[激动] 林云风：快跑！")
    video = await Video.create(
        scene=scene,
        model_type=4,
        url="/media/videos/route-shot.mp4",
        status=TaskStatusEnum.completed.value,
        metadata={"novel_id": novel.id, "team_id": team.id, "duration": 10, "source_prompt": scene.prompt},
    )

    # Repeated schema migration after data exists must keep all existing rows intact
    await ensure_usage_record_schema()
    await ensure_drama_dubbing_schema()

    ctx = AuthContext(user=user, team_id=team.id, membership=membership)
    _novelvids_app.dependency_overrides[get_auth_context] = lambda: ctx
    try:
        async with AsyncClient(transport=ASGITransport(app=_novelvids_app), base_url="http://testserver") as client:
            cap_resp = await client.get("/api/drama-dubbing/capabilities")
            assert cap_resp.status_code == 200
            cap_body = cap_resp.json()["data"]
            assert cap_body["available"] is True
            assert len(cap_body["languages"]) == 30

            list_resp = await client.get("/api/drama-dubbing/tasks")
            assert list_resp.status_code == 200
            assert list_resp.json()["data"]["pagination"]["total"] == 0

            ae_models_resp = await client.get("/api/video/audio-enhancement/models")
            assert ae_models_resp.status_code == 200
            assert len(ae_models_resp.json()["data"]) == 1

            draft_resp = await client.get(f"/api/video/{video.id}/audio-enhancement/draft")
            assert draft_resp.status_code == 200
            draft_body = draft_resp.json()["data"]
            assert "快跑！" in draft_body["default_prompt"]
            assert len(draft_body["models"]) == 1
    finally:
        _novelvids_app.dependency_overrides.pop(get_auth_context, None)


async def test_catapi_dubbing_and_erasure_persist_to_local_disk_even_when_oss_enabled(monkeypatch, tmp_path):
    """Temporary cloud/CatAPI links must always be downloaded to local MEDIA_PATH, never kept or re-uploaded to OSS."""
    from contextlib import asynccontextmanager
    from httpx import ASGITransport, AsyncClient
    from auth.deps import get_auth_context
    from main import app as _novelvids_app
    from models.video_erasure import VideoErasureTask
    from schemas.drama_dubbing import DubbingBatchCreateIn, DubbingSourceItemIn
    from schemas.video_erasure import ErasureTaskCreateIn
    from services.oss.base import OSSProvider, oss as dynamic_oss
    from services.seed_audio.dubbing import create_dubbing_batch
    from services.video_erasure.service import create_erasure_task

    media_root = tmp_path / "media"
    media_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(settings, "MEDIA_PATH", str(media_root))
    monkeypatch.setattr(seed_provider_mod, "POLL_INTERVAL_SECONDS", 0.01)

    oss_writes: list[str] = []

    class TrapOSSProvider(OSSProvider):
        name = "trap"

        @property
        def enabled(self) -> bool:
            return True

        def public_url(self, key: str) -> str:
            return f"https://temp-cdn.invalid/{key}"

        async def put_bytes(self, key: str, data: bytes, content_type: str, *, cache_control: str | None = None) -> None:
            oss_writes.append(key)

        async def put_file(self, key: str, source: Path, content_type: str) -> None:
            oss_writes.append(key)

    previous_delegate = dynamic_oss.delegate
    previous_studio_direct = dynamic_oss.studio_direct_enabled
    dynamic_oss.set_delegate(TrapOSSProvider(), studio_direct=True)

    try:
        user = await User.create(username="local-persist-user")
        team = await Team.create(name="LocalPersistTeam")
        membership = await TeamMember.create(team=team, user=user, role="creator")
        await top_up(team.id, Decimal("50.00"), operator_user_id=user.id)

        dub_cfg = await AiModelConfig.create(
            task_type=AiTaskTypeEnum.drama_dubbing.value,
            task_types=[AiTaskTypeEnum.drama_dubbing.value],
            name="CatAPI 短剧出海",
            base_url="https://cat.example/v1",
            api_key="sk-cat-studio-key",
            model="doubao-seed-audio-1-5-dubbing",
            api_protocol="novelvids",
            scope="studio_platform",
            is_active=True,
            concurrency=2,
            pricing={"type": "drama_dubbing", "currency": "CNY", "billing_unit": "minute", "price_per_minute": 4.0},
        )
        erase_cfg = await AiModelConfig.create(
            task_type=AiTaskTypeEnum.watermark_removal.value,
            task_types=[AiTaskTypeEnum.watermark_removal.value],
            name="CatAPI 去水印",
            base_url="https://cat.example/v1",
            api_key="sk-cat-studio-key",
            model="remove_watermark",
            api_protocol="novelvids",
            scope="studio_platform",
            is_active=True,
            concurrency=2,
            pricing={"type": "remove_watermark", "currency": "CNY", "billing_unit": "second", "price_per_second": 0.03},
        )

        @asynccontextmanager
        async def fake_prepare(src_path: Path):
            yield PreparedSeedVideo(
                provider_path=src_path,
                original_path=src_path,
                original_duration=12.0,
                original_width=854,
                original_height=480,
                needs_local_remux=False,
            )

        async def fake_probe(_path: Path):
            return 12.0, 854, 480

        async def fake_poster(*_args, **_kwargs):
            return None

        async def fake_resolve(_cfg, _team_id, source):
            return f"https://cat-media.invalid/studio-temporary/v1/1/{ 'a' * 32 }.mp4"

        class FakeStudioClient:
            async def resolve(self, _src):
                return f"https://cat-media.invalid/studio-temporary/v1/1/{ 'b' * 32 }.mp4"

        async def fake_fps(*_args, **_kwargs):
            return 25.0

        monkeypatch.setattr("services.seed_audio.dubbing.probe_video_file", fake_probe)
        monkeypatch.setattr("services.video_erasure.service.probe_video_file", fake_probe)
        monkeypatch.setattr("services.video_erasure.service.probe_video_fps_safe", fake_fps)
        monkeypatch.setattr("services.seed_audio.dubbing.prepare_seed_audio_video", fake_prepare)
        monkeypatch.setattr("services.seed_audio.dubbing.resolve_seed_input_url", fake_resolve)
        monkeypatch.setattr("services.seed_audio.dubbing.try_extract_erasure_poster", fake_poster)
        monkeypatch.setattr("services.video_erasure.service.try_extract_erasure_poster", fake_poster)
        monkeypatch.setattr("services.video_erasure.handler.try_extract_erasure_poster", fake_poster)
        monkeypatch.setattr("services.video_erasure.handler.studio_client", lambda *_a, **_k: FakeStudioClient())
        monkeypatch.setattr("services.video_erasure.handler.POLL_INTERVAL_SECONDS", 0.01)

        dub_req_id = str(uuid4())
        er_req_id = str(uuid4())

        def mock_transport(req: httpx.Request) -> httpx.Response:
            if req.method == "POST" and req.url.path.endswith("/api/v3/audio/tasks"):
                return httpx.Response(200, headers={"X-Cat-Request-Id": dub_req_id}, json={"id": "dub-remote-1", "status": "queued"})
            if req.method == "GET" and "/api/v3/audio/tasks/dub-remote-1" in req.url.path:
                return httpx.Response(200, json={
                    "id": "dub-remote-1",
                    "status": "succeeded",
                    "result": {
                        "id": "ark-dub-1",
                        "content": {
                            "video_url": "https://temp-upstream.example/dubbed.mp4?exp=60",
                            "audios": [{"url": "https://temp-upstream.example/dubbed.wav?exp=60"}],
                            "subtitles": [
                                {"format": "srt", "url": "https://temp-upstream.example/target.srt?exp=60"},
                            ],
                            "subtitles_source": [
                                {"format": "srt", "url": "https://temp-upstream.example/source.srt?exp=60"},
                            ],
                        },
                        "usage": {"duration_ms": 12000, "final_duration_ms": 12000},
                    },
                })
            if req.method == "POST" and req.url.path.endswith("/api/v1/tasks"):
                return httpx.Response(200, headers={"X-Cat-Request-Id": er_req_id}, json={"id": "er-remote-1", "status": "queued"})
            if req.method == "GET" and "/api/v1/tasks/er-remote-1" in req.url.path:
                return httpx.Response(200, json={
                    "id": "er-remote-1",
                    "status": "succeeded",
                    "result": {"download_url": "https://temp-upstream.example/clean.mp4?exp=60"},
                })
            if req.method == "GET" and req.url.host == "temp-upstream.example":
                payload_map = {
                    "/dubbed.mp4": b"LOCAL_DUBBED_MP4_BYTES",
                    "/dubbed.wav": b"LOCAL_DUBBED_WAV_BYTES",
                    "/target.srt": "1\n00:00:00,000 --> 00:00:02,000\nHello!\n".encode("utf-8"),
                    "/source.srt": "1\n00:00:00,000 --> 00:00:02,000\n你好！\n".encode("utf-8"),
                    "/clean.mp4": b"LOCAL_CLEAN_ERASURE_MP4_BYTES",
                }
                return httpx.Response(200, content=payload_map[req.url.path])
            if req.method == "GET" and req.url.path.endswith("/requests"):
                rk = req.url.params.get("request_key")
                return httpx.Response(200, json={
                    "id": dub_req_id,
                    "request_key": rk,
                    "model": "cat-model",
                    "status": "completed",
                    "usage": {"seconds": 12.0},
                    "pricing": dub_cfg.pricing,
                    "settlement": {"status": "settled", "amount": "0.800000", "currency": "CNY"},
                })
            raise AssertionError(f"Unexpected HTTP call: {req.method} {req.url}")

        original_http = httpx.AsyncClient
        monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: original_http(**kw, transport=httpx.MockTransport(mock_transport)))

        ctx = AuthContext(user=user, team_id=team.id, membership=membership)
        _novelvids_app.dependency_overrides[get_auth_context] = lambda: ctx
        try:
            async with AsyncClient(transport=ASGITransport(app=_novelvids_app), base_url="http://testserver") as client:
                up_resp = await client.post(
                    "/api/drama-dubbing/upload",
                    files={"file": ("139.mp4", b"SOURCE_LOCAL_VIDEO_BYTES", "video/mp4")},
                )
                assert up_resp.status_code == 200
                src_ref = up_resp.json()["data"]["source_media_ref"]
                assert src_ref.startswith("/media/drama-dubbing/sources/")
                assert (media_root / src_ref.removeprefix("/media/")).read_bytes() == b"SOURCE_LOCAL_VIDEO_BYTES"

                pairs = await create_dubbing_batch(
                    DubbingBatchCreateIn(
                        items=[DubbingSourceItemIn(source_media_ref=src_ref, source_filename="139.mp4")],
                        target_languages=["en"],
                        model_config_id=dub_cfg.id,
                    ),
                    ctx,
                )
                dub_row, dub_ai_task = pairs[0]
                await ai_task_executor.run(dub_ai_task)
                await dub_row.refresh_from_db()

                assert dub_row.status == TaskStatusEnum.completed.value
                assert dub_row.result_video_ref and dub_row.result_video_ref.startswith("/media/drama-dubbing/results/")
                assert dub_row.result_audio_ref and dub_row.result_audio_ref.startswith("/media/drama-dubbing/results/")
                assert dub_row.result_subtitle_ref and dub_row.result_subtitle_ref.startswith("/media/drama-dubbing/results/")
                assert dub_row.result_source_subtitle_ref and dub_row.result_source_subtitle_ref.startswith("/media/drama-dubbing/results/")
                assert (media_root / dub_row.result_video_ref.removeprefix("/media/")).read_bytes() == b"LOCAL_DUBBED_MP4_BYTES"

                # Direct local download must return 200 FileResponse even while oss.enabled is True
                dl_vid = await client.get(f"/api/drama-dubbing/tasks/{dub_row.id}/download?artifact=video")
                assert dl_vid.status_code == 200
                assert dl_vid.content == b"LOCAL_DUBBED_MP4_BYTES"
                assert "139-en.mp4" in dl_vid.headers.get("content-disposition", "")

                # Watermark removal via CatAPI also persists locally and downloads directly from disk
                er_up = await client.post(
                    "/api/video-erasure/upload",
                    files={"file": ("clip.mp4", b"SOURCE_ERASURE_BYTES", "video/mp4")},
                )
                assert er_up.status_code == 200
                er_src_ref = er_up.json()["data"]["source_media_ref"]
                assert er_src_ref.startswith("/media/video-erasure/sources/")

                er_row, er_ai_task = await create_erasure_task(
                    ErasureTaskCreateIn(
                        kind="remove_watermark",
                        model_config_id=erase_cfg.id,
                        source_media_ref=er_src_ref,
                        source_filename="clip.mp4",
                        size_bytes=len(b"SOURCE_ERASURE_BYTES"),
                        duration_seconds=12.0,
                        width=854,
                        height=480,
                    ),
                    ctx,
                )
                await ai_task_executor.run(er_ai_task)
                await er_row.refresh_from_db()
                assert er_row.status == TaskStatusEnum.completed.value
                assert er_row.result_media_ref and er_row.result_media_ref.startswith("/media/video-erasure/results/")
                assert (media_root / er_row.result_media_ref.removeprefix("/media/")).read_bytes() == b"LOCAL_CLEAN_ERASURE_MP4_BYTES"

                dl_er = await client.get(f"/api/video-erasure/tasks/{er_row.id}/download")
                assert dl_er.status_code == 200
                assert dl_er.content == b"LOCAL_CLEAN_ERASURE_MP4_BYTES"

                # Zero writes went to remote OSS
                assert oss_writes == []
        finally:
            _novelvids_app.dependency_overrides.pop(get_auth_context, None)
    finally:
        dynamic_oss.set_delegate(previous_delegate, studio_direct=previous_studio_direct)
