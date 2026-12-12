"""关键帧网格拼图、SeedASR 前置音轨证据、拆解精简指令与 v6 微批重制流水线回归测试。"""

from __future__ import annotations

import json
import subprocess
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import cv2
import numpy as np
import pytest

from models.agent_operation import AgentOperation
from models.ai_task import AiTask
from models.asset import Asset
from models.chapter import Chapter
from models.config import AiModelConfig
from models.novel import Novel
from models.remake_source import RemakeSource
from models.scene import Scene
from models.usage_record import ModelUsageRecord
from prompts.remake import (
    frame_sheet_assets_instruction,
    frame_sheet_storyboard_instruction,
)
from prompts.skill_pack import SkillSnapshot, instructions, snapshot_skills
from schemas.remake_media import MediaSheets, MediaWorkerRequest
from services.creation_agent.skill_execution import _audit_messages, current_execution
from services.remake.audio_evidence import (
    ExtractedRemakeAudio,
    collect_remake_audio_evidence,
    extract_remake_audio_sync,
    normalize_asr_utterances,
    slice_shot_audio,
)
from services.remake.checkpoints import write_scene_manifest
from services.remake.frame_sheets import (
    MAX_SHEET_PIXELS,
    MAX_SHEET_SIDE,
    MAX_TAIL_SIDE,
    RemakeSheetsBundle,
    build_remake_sheets,
    encode_lowres_clip,
)
from services.remake.gateway import RemakeVideoAnalysisError, RemakeVideoAnalysisGateway
from services.remake.media_worker import execute as execute_worker
from services.remake.persistence import remake_result_persistence
from services.remake.pipeline import RemakeDecompositionPipeline
from services.remake.remote_media import MediaWorkerConnection, RemoteMediaError, RemoteMediaSession
from test.remake_fixtures import design_fields, remake_shot, synthetic_snapshot
from test.test_services.test_remake_gateway import _Client, _completion, _config
from utils.enums import AiTaskTypeEnum


def _make_multi_scene_video(path: Path, *, portrait: bool = True, with_audio: bool = True) -> Path:
    size = "360x640" if portrait else "640x360"
    audio_inputs = ["-f", "lavfi", "-i", "sine=frequency=440:sample_rate=16000:duration=6.0"] if with_audio else []
    audio_maps = ["-map", "3:a", "-c:a", "aac"] if with_audio else ["-an"]
    subprocess.run(
        [
            "ffmpeg", "-v", "error", "-nostdin", "-y",
            "-f", "lavfi", "-i", f"color=c=navy:s={size}:r=16:d=2.0",
            "-f", "lavfi", "-i", f"color=c=darkred:s={size}:r=16:d=2.0",
            "-f", "lavfi", "-i", f"color=c=darkgreen:s={size}:r=16:d=2.0",
            *audio_inputs,
            "-filter_complex", "[0:v][1:v][2:v]concat=n=3:v=1:a=0[v]",
            "-map", "[v]", *audio_maps,
            "-pix_fmt", "yuv420p", "-c:v", "libx264",
            str(path),
        ],
        check=True,
        capture_output=True,
    )
    return path


def _make_panning_video(path: Path) -> Path:
    w, h, fps, n_frames = 320, 180, 12, 24
    raw = bytearray()
    canvas = np.zeros((h, w * 2, 3), dtype=np.uint8)
    for x in range(0, w * 2, 24):
        canvas[:, x:x + 10] = (40, 200, 240)
    canvas[40:140, 80:160] = (230, 60, 50)
    canvas[50:120, 260:340] = (60, 220, 90)
    for idx in range(n_frames):
        offset = idx * 6  # 镜头向右平移扫描
        frame = canvas[:, offset:offset + w]
        raw.extend(frame.tobytes())
    subprocess.run(
        [
            "ffmpeg", "-v", "error", "-nostdin", "-y",
            "-f", "rawvideo", "-pixel_format", "rgb24",
            "-video_size", f"{w}x{h}", "-framerate", str(fps), "-i", "pipe:0",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path),
        ],
        input=bytes(raw),
        check=True,
    )
    return path


@pytest.mark.parametrize("portrait", [True, False])
def test_frame_sheets_detect_sub_four_second_cuts_and_bound_sheet_pixels(tmp_path: Path, portrait: bool):
    video = _make_multi_scene_video(tmp_path / "drama.mp4", portrait=portrait, with_audio=False)
    bundle = build_remake_sheets(video, tmp_path / "sheets", shot_limit=15, natural_cuts=True)

    assert len(bundle.shot_sheet_paths) == 1
    assert len(bundle.overview_paths) == 1
    assert len(bundle.overview_timeline) == 3  # 蓝、红、绿三个 2s 子场景全部被去重保留

    sheet_img = cv2.imread(str(bundle.shot_sheet_paths[0]))
    assert sheet_img is not None
    sh, sw = sheet_img.shape[:2]
    assert max(sh, sw) <= MAX_SHEET_SIDE
    assert sh * sw <= MAX_SHEET_PIXELS

    tail_img = cv2.imread(str(bundle.tail_frame_paths[0]))
    assert tail_img is not None
    assert max(tail_img.shape[:2]) <= MAX_TAIL_SIDE

    meta = bundle.boundaries["shot-001.jpg"]
    detected_cuts = meta["visual_hints"]["detected_cuts"]
    assert len(detected_cuts) == 2
    assert any(abs(c - 2.0) <= 0.2 for c in detected_cuts)
    assert any(abs(c - 4.0) <= 0.2 for c in detected_cuts)


def test_frame_sheets_measure_camera_pan_and_encode_lowres_proxy(tmp_path: Path):
    video = _make_panning_video(tmp_path / "pan.mp4")
    bundle = build_remake_sheets(video, tmp_path / "sheets", shot_limit=15, natural_cuts=True)
    hints = bundle.boundaries["shot-001.jpg"]["visual_hints"]
    assert hints["camera_hint"] == "pan_right"

    proxy = encode_lowres_clip(video, 0.0, 1.5, tmp_path / "proxy.mp4", include_audio=False)
    assert proxy.is_file() and proxy.stat().st_size > 0


def test_audio_extraction_and_cross_cut_utterance_slicing(tmp_path: Path):
    silent_video = _make_multi_scene_video(tmp_path / "silent.mp4", with_audio=False)
    no_audio = extract_remake_audio_sync(silent_video, tmp_path / "no_audio")
    assert not no_audio.has_audio and no_audio.is_silent

    voiced_video = _make_multi_scene_video(tmp_path / "voiced.mp4", with_audio=True)
    has_audio = extract_remake_audio_sync(voiced_video, tmp_path / "voiced")
    assert has_audio.has_audio and not has_audio.is_silent and len(has_audio.mp3_bytes) > 100

    utterances = normalize_asr_utterances([
        {"text": "第一句完整台词。", "start_time": 400, "end_time": 4120, "additions": {"speaker": "1"}},
        {"text": "跨切点继续说的长句。", "start_time": 3600, "end_time": 5400, "speaker": "2"},
    ])
    evidence = {
        "asr_status": "ok",
        "has_audio": True,
        "window_db": [-22.0] * 80,
        "transients": [1.5, 4.8],
        "utterances": utterances,
    }
    # 第 2 镜 [4.0s, 8.0s)：第一句仅 0.12s 尾音滑过 4.0s 切点，必须被自动过滤；第二句真实跨切点保留并标记
    sliced = slice_shot_audio(evidence, 4.0, 8.0)
    assert len(sliced["heard_utterances"]) == 1
    line = sliced["heard_utterances"][0]
    assert line["text"] == "跨切点继续说的长句。"
    assert line["speaker_hint"] == "S2"
    assert line["crosses_from_previous"] is True
    assert line["utterance_onset_seconds"] == 3.6
    assert sliced["audio_cues"]["transient_seconds"] == [4.8]


@pytest.mark.asyncio
async def test_collect_audio_evidence_bills_once_checkpoints_and_degrades_gracefully(tmp_path: Path, monkeypatch):
    novel = await Novel.create(name="ASR重制计费", workflow_kind="remake")
    asr_cfg = await AiModelConfig.create(
        task_type=AiTaskTypeEnum.audio_recognition.value,
        task_types=[AiTaskTypeEnum.audio_recognition.value],
        name="seedasr",
        base_url="https://openspeech.example.test/api/v3/auc/bigmodel",
        api_key="app:token",
        model="volc.seedasr.auc",
        api_protocol="volcengine_openspeech",
        is_active=True,
        pricing={"type": "asr", "currency": "CNY", "billing_unit": "minute", "price_per_minute": 0.06},
    )

    fake_extracted = ExtractedRemakeAudio(
        has_audio=True,
        is_silent=False,
        duration_seconds=30.0,
        mp3_bytes=b"MP3DATA",
        window_db=[-20.0] * 300,
        transients=[2.1],
    )
    recognize_mock = AsyncMock(
        return_value=[{"text": "住手！", "start_time": 1000, "end_time": 2200, "additions": {"speaker": "1"}}]
    )
    monkeypatch.setattr("services.remake.audio_evidence.VolcSeedAsrClient.recognize", recognize_mock)

    saved: dict = {}

    async def checkpoint(key, fn):
        if key not in saved:
            saved[key] = await fn()
        return saved[key]

    first = await collect_remake_audio_evidence(
        tmp_path / "src.mp4",
        tmp_path / "work",
        novel_id=novel.id,
        team_id=None,
        user_id=None,
        saved=saved,
        checkpoint=checkpoint,
        extractor=lambda *_: fake_extracted,
    )
    assert first["asr_status"] == "ok"
    assert first["utterances"][0]["text"] == "住手！"
    assert first["utterances"][0]["speaker_hint"] == "S1"
    assert recognize_mock.await_count == 1
    assert recognize_mock.await_args.kwargs["enable_speaker_info"] is True
    assert await ModelUsageRecord.filter(novel_id=novel.id, task_type=AiTaskTypeEnum.audio_recognition.value).count() == 1

    # 重试复用 saved["remake:asr"]，绝不二次调用或重复计费
    second = await collect_remake_audio_evidence(
        tmp_path / "src.mp4",
        tmp_path / "work",
        novel_id=novel.id,
        team_id=None,
        user_id=None,
        saved=saved,
        checkpoint=checkpoint,
        extractor=lambda *_: pytest.fail("must reuse saved ASR receipt"),
    )
    assert second == first
    assert recognize_mock.await_count == 1
    assert await ModelUsageRecord.filter(novel_id=novel.id, task_type=AiTaskTypeEnum.audio_recognition.value).count() == 1

    # 未启用 ASR 模型时不报错阻塞，优雅降级为 not_configured
    asr_cfg.is_active = False
    await asr_cfg.save()
    degraded = await collect_remake_audio_evidence(
        tmp_path / "src.mp4",
        tmp_path / "work2",
        novel_id=novel.id,
        team_id=None,
        user_id=None,
        saved={},
        checkpoint=lambda _k, fn: fn(),
        extractor=lambda *_: fake_extracted,
    )
    assert degraded["asr_status"] == "not_configured"
    assert degraded["utterances"] == []


@pytest.mark.parametrize("language", ["zh", "en"])
def test_frame_sheet_storyboard_prompt_slims_unrelated_guides_while_retaining_sections(language: str):
    snapshot = SkillSnapshot.model_validate(snapshot_skills())
    legacy = instructions(snapshot, language, "remake", output_kind="professional_video_prompt_material")
    slim = instructions(snapshot, language, "remake", output_kind="frame_sheet_storyboard")

    assert len(slim) < len(legacy) * 0.5
    assert snapshot.read("blocking_guide") not in slim
    assert snapshot.read("storyboard") not in slim
    assert snapshot.read("speech_pacing") in slim
    assert ("核心生成指令" in slim) or ("Primary generation instruction" in slim)

    from schemas.agent_workflow import RemakeTimedAssets
    from schemas.remake_strict_assets import build_v6_remake_asset_schema

    contracts = json.loads(snapshot.read("asset_contract"))[language]
    person_contract = contracts["person"]["task"]
    item_contract = contracts["item"]
    assert item_contract["suffix"] == ""
    assert "三视图" not in item_contract["task"] and "three-view" not in item_contract["task"]
    assets_schema_text = json.dumps(RemakeTimedAssets.model_json_schema(), ensure_ascii=False)
    assert "双手空手" in assets_schema_text and "白底静置独立道具" in assets_schema_text

    strict_v6 = build_v6_remake_asset_schema(snapshot, language)
    assert strict_v6.__name__ == "RemakeTimedAssets"
    v6_schema = strict_v6.model_json_schema()
    v6_schema_text = json.dumps(v6_schema, ensure_ascii=False)
    for field_name in contracts["person"]["fields"]:
        assert field_name in v6_schema_text
    for field_name in contracts["item"]["fields"]:
        assert field_name in v6_schema_text
    assert "variants" in v6_schema_text and "design" in v6_schema_text

    assets_prompt_asr = frame_sheet_assets_instruction(language, has_asr=True)
    assets_prompt_no_asr = frame_sheet_assets_instruction(language, has_asr=False)
    assert "overview_timeline" in assets_prompt_asr
    assert "asset_contract" in assets_prompt_asr and "asset_contract" in assets_prompt_no_asr
    if language == "zh":
        assert "双手空手自然放松下垂" in person_contract
        assert "严禁出现任何人物、手部" in assets_prompt_asr
        assert "静态空场景" in assets_prompt_asr
        assert "所有手持道具必须拆分到 objects 单独建卡" in assets_prompt_asr
        assert "variants 数组" in assets_prompt_asr
        assert "14 项必填 visual_fields" in assets_prompt_asr
        assert "visual_description 只写无人空环境或独立器物静态外观" in frame_sheet_storyboard_instruction(
            language, has_asr=True, has_previous_tail=True
        )
    else:
        assert "both hands empty and naturally relaxed at the sides" in person_contract
        assert "strictly exclude" not in assets_prompt_asr or "strictly excluding people, hands" in assets_prompt_asr
        assert "unoccupied empty environment plate without people, animals, standalone props" in assets_prompt_asr
        assert "extract every handheld object into objects" in assets_prompt_asr
        assert "variants" in assets_prompt_asr
        assert "14 required person visual_fields" in assets_prompt_asr
        assert "standalone static object appearance" in frame_sheet_storyboard_instruction(
            language, has_asr=True, has_previous_tail=True
        )
    assert "CUT" in frame_sheet_storyboard_instruction(language, has_asr=True, has_previous_tail=True)
    assert "CUT" in frame_sheet_storyboard_instruction(language, has_asr=False, has_previous_tail=False)


@pytest.mark.asyncio
async def test_gateway_supports_multi_image_urls_redacts_platform_image_audit_and_falls_back_from_video(tmp_path: Path, monkeypatch):
    from pydantic_ai.messages import ImageUrl, ModelRequest, UserPromptPart

    img1 = tmp_path / "tail-001.jpg"
    img2 = tmp_path / "shot-002.jpg"
    img1.write_bytes(b"JPEG-1")
    img2.write_bytes(b"JPEG-2")

    # 1) Standalone OpenAI-compatible Chat Completions 发送标准 image_url
    client = _Client([_completion({"shots": []})])
    gateway = RemakeVideoAnalysisGateway(_config(), client=client)
    await gateway.analyze_one(
        index=1,
        path=img2,
        media_paths=[img1, img2],
        prompt="拆解拼图",
        schema_name="frame_sheet_storyboard",
        response_schema={"type": "object"},
        include_segment_metadata=False,
    )
    sent_content = client.endpoint.requests[0]["messages"][0]["content"]
    assert [part["type"] for part in sent_content] == ["text", "image_url", "image_url"]
    assert all(part["image_url"]["url"].startswith("data:image/jpeg;base64,") for part in sent_content[1:])

    # 2) CAT 平台临时签名图片 URL 不写入审计历史明文
    secret_url = "https://cat-signed.example.test/media/temp-sheet.jpg?token=secret123"
    audited = _audit_messages([ModelRequest(parts=[UserPromptPart([ImageUrl(url=secret_url, media_type="image/jpeg")])])])
    assert secret_url not in json.dumps(audited)
    assert "temporary image" in json.dumps(audited)

    # 3) 可选低清视频模式遇到不支持 video_url (HTTP 400) 时自动无缝回退到拼图 image_url
    bad_video = tmp_path / "batch-001.mp4"
    bad_video.write_bytes(b"MP4")
    calls = []

    async def fake_request_one(**kwargs):
        calls.append(kwargs["media_paths"])
        if kwargs["media_paths"] == [bad_video]:
            raise RemakeVideoAnalysisError("Invalid content type: video_url", error_code="REMAKE_ANALYSIS_REQUEST_INVALID")
        return {"looks": [], "shots": []}

    monkeypatch.setattr(gateway, "_request_one", fake_request_one)
    fallback_out = await gateway.analyze_one(
        index=1,
        path=bad_video,
        media_paths=[bad_video],
        fallback_media_paths=[img1, img2],
        prompt="",
        schema_name="frame_sheet_storyboard",
        response_schema={},
        include_segment_metadata=False,
    )
    assert fallback_out == {"looks": [], "shots": []}
    assert calls == [[bad_video], [img1, img2]]


@pytest.mark.asyncio
async def test_v6_pipeline_batches_seven_shots_into_two_sheet_requests_and_resumes_unfinished_batch(tmp_path: Path, monkeypatch):
    novel = await Novel.create(name="v6微批重制", workflow_kind="remake", shot_duration_max=15)
    chapter = await Chapter.create(novel=novel, number=1, name="第1集", content="")
    source = await RemakeSource.create(
        novel=novel,
        chapter=chapter,
        episode_number=1,
        source_kind="upload",
        storage_provider="local",
        object_key="remake/sources/ep1.mp4",
        original_filename="ep1.mp4",
        mime_type="video/mp4",
        size_bytes=120,
        duration_seconds=28.0,
        width=720,
        height=1280,
        container_format="mp4",
        checksum="f" * 64,
    )
    task = await AiTask.create(task_type=AiTaskTypeEnum.remake_decomposition.value, status=2)
    video = tmp_path / "ep1.mp4"
    video.write_bytes(b"raw-source-never-reencoded")

    monkeypatch.setattr("services.remake.pipeline.media_session", lambda: nullcontext(None))

    def build_fake_sheets(_video_path: Path, output_dir: Path, **_kwargs) -> RemakeSheetsBundle:
        output_dir.mkdir(parents=True, exist_ok=True)
        overview = output_dir / "overview-01.jpg"
        overview.write_bytes(b"OVERVIEW-JPEG")
        shots, tails, durations, boundaries = [], [], [], {}
        for idx in range(1, 8):
            s_path = output_dir / f"shot-{idx:03d}.jpg"
            t_path = output_dir / f"tail-{idx:03d}.jpg"
            s_path.write_bytes(f"SHOT-{idx}".encode())
            t_path.write_bytes(f"TAIL-{idx}".encode())
            shots.append(s_path)
            tails.append(t_path)
            durations.append(4.0)
            boundaries[s_path.name] = {
                "start_seconds": (idx - 1) * 4.0,
                "end_seconds": idx * 4.0,
                "output_seconds": 4,
                "internal_cuts": [],
                "visual_hints": {"camera_hint": "static", "motion_level": "medium", "tile_seconds": [(idx - 1) * 4.0]},
                "tail_file": t_path.name,
            }
        (output_dir / "boundaries.json").write_text(json.dumps(boundaries))
        timeline = [{"tile": 1, "frame_seconds": 0.0, "observed_intervals": [{"start_seconds": 0.0, "end_seconds": 28.0}]}]
        (output_dir / "overview.json").write_text(json.dumps({"files": ["overview-01.jpg"], "timeline": timeline}))
        return RemakeSheetsBundle([overview], shots, tails, durations, boundaries, timeline)

    async def fake_audio(*_args, **_kwargs):
        return {
            "asr_status": "ok",
            "has_audio": True,
            "is_silent": False,
            "duration_seconds": 28.0,
            "window_db": [-20.0] * 280,
            "transients": [5.2],
            "utterances": [
                {"start_seconds": (idx - 1) * 4.0 + 0.5, "end_seconds": (idx - 1) * 4.0 + 2.2, "speaker_hint": "S1", "text": f"第{idx}镜台词"}
                for idx in range(1, 8)
            ],
        }

    recorded_calls: list[dict] = []
    fail_second_batch = True

    class BatchGateway:
        def __init__(self, config):
            self.config = config
            self.usage = {"prompt_tokens": 420, "completion_tokens": 180, "total_tokens": 600}
            self.timings = []

        async def analyze_one(self, **kwargs):
            recorded_calls.append(kwargs)
            self.timings.append({"index": kwargs["index"], "schema_name": kwargs["schema_name"], "duration_ms": 500, "attempts": 1, "status": "completed"})
            if kwargs["schema_name"] == "global_key_assets":
                assert [p.name for p in kwargs["media_paths"]] == ["overview-01.jpg"]
                assert len(kwargs["context"]["audio_transcript"]) == 7
                return {
                    "characters": [{"name": "沈青", "label": "人物", "description": "玄衣剑客", "visual_fields": design_fields(), "appearances": [{"start_seconds": 0, "end_seconds": 28}]}],
                    "scenes": [{"name": "竹林", "description": "雨夜竹林", "visual_fields": design_fields("scene"), "appearances": [{"start_seconds": 0, "end_seconds": 28}]}],
                    "objects": [],
                }
            assert kwargs["schema_name"] == "frame_sheet_storyboard"
            if kwargs["index"] == 2 and fail_second_batch:
                raise RemakeVideoAnalysisError("upstream temporary disconnect")
            batch_shots = []
            for span in kwargs["context"]["intervals"]:
                seq = span["sequence"]
                start_s = span["start_seconds"]
                base = remake_shot(seq, 4)
                batch_shots.append({
                    "sequence": seq,
                    "look": 1,
                    "description": f"沈青在竹林驻足观察第{seq}幕。",
                    "shot_size_and_camera": base["shot_size_and_camera"],
                    "time_setting": base["time_setting"],
                    "environment": "深夜竹林，冷雨密集落下。",
                    "spatial_relationships": "沈青站在竹林中央，镜头正对沈青。",
                    "visual_prose": "沈青立于竹林雨幕中。",
                    "actions": [{"start": start_s, "end": start_s + 4.0, "text": "@沈青缓缓按住剑柄。"}],
                    "camera_movement": "固定机位",
                    "dialogue": [f"{start_s + 0.5:g}s-{start_s + 2.2:g}: @沈青（冷峻）：第{seq}镜台词"],
                    "narration": [],
                    "sound_design": {"ambience": "雨声", "cues": []},
                    "last_visible_state": "沈青右手按在剑柄上。",
                    "asset_refs": [
                        {"asset_id": "character-001", "asset_name": "沈青", "asset_type": "character"},
                        {"asset_id": "scene-001", "asset_name": "竹林", "asset_type": "scene"},
                    ],
                })
            from schemas.remake_short import ShotLook

            sample_shot = remake_shot(1, 4)
            look = {k: sample_shot[k] for k in ShotLook.model_fields}
            return {"looks": [look], "shots": batch_shots}

    params = {
        "task_id": str(task.id),
        "novel_id": novel.id,
        "remake_context_version": 6,
        "remake_shot_limit": 15,
        "remake_action_memory": "timeline",
        "remake_visible_references": True,
        "remake_identity_evidence": True,
        "remake_cast_appearances": True,
        "remake_asset_appearances": True,
        "remake_assets_first": True,
        "remake_batch_shots": 4,
    }
    cache_dir = tmp_path / "scene-cache"
    pipeline = RemakeDecompositionPipeline(
        gateway_factory=BatchGateway,
        prepare_video=lambda *_a, **_kw: pytest.fail("v6 frames mode must not run full-video re-encode"),
        sheet_builder=build_fake_sheets,
        audio_collector=fake_audio,
    )

    # 第一次运行：Batch 1 (镜头 1~4) 成功落库，Batch 2 (镜头 5~7) 失败
    token = current_execution.set(SimpleNamespace(params=params, snapshot=synthetic_snapshot(), language="zh"))
    try:
        with pytest.raises(RemakeVideoAnalysisError, match="disconnect"):
            await pipeline.run(
                source=source,
                source_path=video,
                model_config=SimpleNamespace(id=11, model="gpt-4o-vision", concurrency=4),
                work_dir=tmp_path / "run1",
                scene_cache=cache_dir,
            )
    finally:
        current_execution.reset(token)

    assert await AgentOperation.filter(task=task, key__startswith="model:remake:RemakeShot:", state="completed").count() == 4
    # 验证第 2 批请求首张图携带了上一批末尾的 tail-004.jpg，后接 shot-005..007.jpg
    batch2_call = next(c for c in recorded_calls if c["schema_name"] == "frame_sheet_storyboard" and c["index"] == 2)
    assert [p.name for p in batch2_call["media_paths"]] == ["tail-004.jpg", "shot-005.jpg", "shot-006.jpg", "shot-007.jpg"]

    # 第二次重试：复用缓存拼图、已完成资产与前 4 镜，仅补发 Batch 2 的 1 次请求
    fail_second_batch = False
    recorded_calls.clear()
    await AiTask.filter(id=task.id).update(
        request_params={**params, "model_config_id": 11}
    )
    # 写入上一轮资产完成凭据以验证断点续跑
    await AgentOperation.create(
        task=task,
        key="model:remake:RemakeTimedAssets:1",
        state="completed",
        result={
            "characters": [{"name": "沈青", "label": "人物", "description": "玄衣剑客", "visual_fields": design_fields(), "appearances": [{"start_seconds": 0, "end_seconds": 28}]}],
            "scenes": [{"name": "竹林", "description": "雨夜竹林", "visual_fields": design_fields("scene"), "appearances": [{"start_seconds": 0, "end_seconds": 28}]}],
            "objects": [],
        },
    )
    retry_task = await AiTask.create(task_type=AiTaskTypeEnum.remake_decomposition.value, status=2)
    retry_params = {**params, "task_id": str(retry_task.id), "retry_of_task_id": str(task.id), "model_config_id": 11}
    await AiTask.filter(id=retry_task.id).update(request_params=retry_params)
    retry_pipeline = RemakeDecompositionPipeline(
        gateway_factory=BatchGateway,
        prepare_video=lambda *_a, **_kw: pytest.fail("must not re-encode"),
        sheet_builder=lambda *_a, **_kw: pytest.fail("retry must reuse cached sheets without decoding video"),
        audio_collector=fake_audio,
    )
    token = current_execution.set(SimpleNamespace(params=retry_params, snapshot=synthetic_snapshot(), language="zh"))
    try:
        result = await retry_pipeline.run(
            source=source,
            source_path=video,
            model_config=SimpleNamespace(id=11, model="gpt-4o-vision", concurrency=4),
            work_dir=tmp_path / "run2",
            scene_cache=cache_dir,
        )
        summary = await remake_result_persistence.persist(
            source=source,
            assets=result.assets,
            prompt_document=result.prompt_document,
            pipeline_metadata=result.metadata,
        )
    finally:
        current_execution.reset(token)

    # 重试仅发出 Batch 2 这一条分镜微批调用！
    assert len(recorded_calls) == 1
    assert recorded_calls[0]["schema_name"] == "frame_sheet_storyboard" and recorded_calls[0]["index"] == 2
    assert summary == {"asset_count": 2, "scene_count": 7}
    assert result.metadata["pipeline"] == "frame_sheets_micro_batch_v6"
    assert result.metadata["media_mode"] == "frames"
    assert result.metadata["asr_status"] == "ok"

    scenes = await Scene.filter(chapter_id=chapter.id).order_by("sequence")
    assert len(scenes) == 7
    assert "[0.0s-4.0s]" in scenes[0].description and "沈青" in scenes[0].description
    assert scenes[0].metadata["source_range"] == {"start": 0.0, "end": 4.0}
    assert await Asset.filter(novel_id=novel.id).count() == 2


@pytest.mark.asyncio
async def test_remote_worker_build_sheets_action_and_session_transfer(tmp_path: Path, monkeypatch):
    from uuid import uuid4

    job_id = uuid4()
    execute_worker(MediaWorkerRequest(action="create", job_id=job_id), tmp_path)
    work = tmp_path / "jobs" / job_id.hex
    _make_multi_scene_video(work / "source.mp4", with_audio=False)
    out = execute_worker(
        MediaWorkerRequest(action="build_sheets", job_id=job_id, shot_limit=15, natural_cuts=True),
        tmp_path,
    )
    parsed = MediaSheets.model_validate(out)
    assert parsed.overview_files == ["overview-01.jpg"]
    assert parsed.shots[0].filename == "shot-001.jpg"
    assert parsed.shots[0].tail_filename == "tail-001.jpg"

    # 未升级工作机时给出明确错误指引
    session = RemoteMediaSession(MediaWorkerConnection(host="worker.example"))
    with pytest.raises(RemoteMediaError, match="关键帧拼图"):
        await session.build_sheets(work / "source.mp4", tmp_path / "dl")


@pytest.mark.asyncio
async def test_single_episode_promotes_lone_form_without_duplicate_variant_while_keeping_multi_outfits():
    from models.asset_variant import AssetVariant
    from services.remake.pipeline import _promote_single_episode_base_forms
    from services.remake.prompt_render import normalize_global_assets
    from services.remake.single_wave import bind_shot_references

    novel = await Novel.create(name="防重复子形态测试", workflow_kind="remake")
    chapter = await Chapter.create(novel=novel, number=1, name="第1集", content="")
    source = await RemakeSource.create(
        novel=novel,
        chapter=chapter,
        episode_number=1,
        source_kind="upload",
        storage_provider="local",
        object_key="remake/sources/form.mp4",
        original_filename="form.mp4",
        mime_type="video/mp4",
        size_bytes=64,
        duration_seconds=12.0,
        width=720,
        height=1280,
        container_format="mp4",
        checksum="e" * 64,
    )
    raw = {
        "characters": [
            {"name": "红衣女子#狐妖化身", "label": "人物", "description": "红裙白毛领斗篷造型"},
            {"name": "男主#雪山棕衣", "label": "人物", "description": "棕色粗麻交领短袍造型"},
            {"name": "男主#樵夫装", "label": "人物", "description": "灰蓝色交领短襦配深灰围裙造型"},
        ],
        "scenes": [],
        "objects": [],
    }
    normalized = normalize_global_assets(raw, "zh", separate_conflicts=True)
    raw_names = {item["id"]: item["name"] for item in normalized["characters"]}
    promoted = _promote_single_episode_base_forms(normalized, [])
    bound = await remake_result_persistence.bind_assets(source, promoted, [])
    for item in bound["characters"]:
        item["source_names"] = list(dict.fromkeys([item["name"], raw_names[item["id"]]]))

    red_woman = await Asset.get(novel_id=novel.id, canonical_name="红衣女子")
    assert await AssetVariant.filter(asset_id=red_woman.id).count() == 0

    hero = await Asset.get(novel_id=novel.id, canonical_name="男主")
    assert "棕色粗麻" in hero.base_traits
    hero_variants = await AssetVariant.filter(asset_id=hero.id)
    assert len(hero_variants) == 1
    assert hero_variants[0].name == "樵夫装"
    assert "灰蓝色交领短襦" in hero_variants[0].base_traits

    # 分镜即使仍用原模型输出的 # 名称引用，也能无损绑定回主卡或对应换装形态
    resolved_shots = bind_shot_references(
        [{"asset_refs": [{"asset_id": "character-001", "asset_name": "红衣女子#狐妖化身", "asset_type": "character"}]}],
        bound,
        registered_ids=True,
    )
    assert resolved_shots[0]["asset_refs"][0]["asset_name"] == "红衣女子"


@pytest.mark.asyncio
async def test_v6_strict_assets_separate_summary_from_prompt_populate_14_fields_and_create_four_costume_versions():
    from models.asset_variant import AssetVariant
    from services.remake.delivered_output import delivered_assets
    from services.remake.prompt_render import normalize_global_assets
    from services.remake.single_wave import bind_shot_references

    snapshot = SkillSnapshot.model_validate(snapshot_skills())
    contracts = json.loads(snapshot.read("asset_contract"))["zh"]
    person_fields_14 = {name: f"{name}具体设定" for name in contracts["person"]["fields"]}
    person_fields_14["性别"] = "男性"
    person_fields_14["年龄"] = "约22岁青年"
    prop_fields_8 = {name: f"{name}静物细节" for name in contracts["item"]["fields"]}

    raw_reply = {
        "characters": [
            {
                "name": "男主",
                "label": "人物",
                "description": "经历多次死亡轮回的青年男主。",
                "design": "高品质写实3D国漫风格，22岁东亚青年男子，清秀俊朗，剑眉星目，身穿棕色粗麻交领短袍与黑布鞋，双手自然下垂。",
                "visual_fields": {**person_fields_14, "上身着装": "棕色粗麻交领短袍"},
                "appearances": [{"start_seconds": 0.0, "end_seconds": 3.7}],
                "variants": [
                    {
                        "name": "樵夫形态",
                        "description": "茅屋院内劈柴时的樵夫装束。",
                        "change_reason": "3.7s切入农家院换穿灰蓝短襦与围裙",
                        "design": "高品质写实3D国漫风格，与男主完全相同的22岁清秀五官与体态，戴浅褐软布帽，穿灰蓝短襦与深灰围裙。",
                        "visual_fields": {**person_fields_14, "上身着装": "灰蓝短襦配深灰围裙"},
                        "appearances": [{"start_seconds": 3.7, "end_seconds": 13.4}],
                    },
                    {
                        "name": "白衣书生形态",
                        "description": "第三轮回的白衣书生装束。",
                        "change_reason": "29.0s轮回换穿月白宽袖长袍",
                        "design": "高品质写实3D国漫风格，与男主完全相同的五官体态，黑发半束白发带，穿月白宽袖长袍。",
                        "visual_fields": {**person_fields_14, "上身着装": "月白宽袖长袍"},
                        "appearances": [{"start_seconds": 29.0, "end_seconds": 39.3}],
                    },
                    {
                        "name": "浅黄衣形态",
                        "description": "末轮竹林庭院的浅黄衣装束。",
                        "change_reason": "49.1s竹林段落换穿米浅黄长袍",
                        "design": "高品质写实3D国漫风格，与男主完全相同的五官体态，穿米浅黄色交领长袍配白靴。",
                        "visual_fields": {**person_fields_14, "上身着装": "米浅黄色交领长袍"},
                        "appearances": [{"start_seconds": 49.1, "end_seconds": 58.8}],
                    },
                ],
            }
        ],
        "scenes": [
            {
                "name": "雪山雪地",
                "description": "男主轮回起点的严寒高山雪谷。",
                "design": "高品质写实3D国漫风格，户外高山雪谷空景，近景为覆雪深色粗粝岩石与厚实积雪地面，中景为缓坡雪道，远景层叠陡峭青灰雪峰，冷调蓝白日光侧照。",
                "appearances": [{"start_seconds": 0.0, "end_seconds": 3.7}],
            }
        ],
        "objects": [
            {
                "name": "手枪",
                "description": "第一轮回对峙时出现的现代半自动手枪。",
                "design": "高品质写实3D国漫材质精度，单把哑光黑色紧凑型现代半自动手枪，金属套筒棱角分明，握把带细密防滑菱形纹路。",
                "visual_fields": prop_fields_8,
                "appearances": [{"start_seconds": 12.9, "end_seconds": 13.4}],
            }
        ],
    }

    novel = await Novel.create(name="短剧标准对齐验证", workflow_kind="remake", aspect_ratio="9:16")
    chapter = await Chapter.create(novel=novel, number=1, name="第1集", content="")
    source = await RemakeSource.create(
        novel=novel,
        chapter=chapter,
        episode_number=1,
        source_kind="upload",
        storage_provider="local",
        object_key="remake/sources/strict_v6.mp4",
        original_filename="strict_v6.mp4",
        mime_type="video/mp4",
        size_bytes=96,
        duration_seconds=58.8,
        width=720,
        height=1280,
        container_format="mp4",
        checksum="d" * 64,
    )

    rendered = delivered_assets(raw_reply, snapshot, "zh", "9:16")
    normalized = normalize_global_assets(rendered, "zh", separate_conflicts=True)
    bound = await remake_result_persistence.bind_assets(source, normalized, [])

    hero = await Asset.get(novel_id=novel.id, canonical_name="男主")
    # 1) 简介框与生图提示词彻底分离，14 个角色维度与性别/年龄元数据完整写入
    assert hero.description == "经历多次死亡轮回的青年男主。"
    assert "任务：完成角色的上半身正面平视特写" in hero.base_traits
    for field_name in contracts["person"]["fields"]:
        assert f"**{field_name}**：" in hero.base_traits
    assert hero.metadata["gender"] == "男"
    assert hero.metadata["age_group"] == "青年"

    # 2) 4 种服装造型自动生成：1 个主形象 + 3 个变装衍生形态 = 4 个独立版本
    variants = await AssetVariant.filter(asset_id=hero.id).order_by("id")
    assert [v.name for v in variants] == ["樵夫形态", "白衣书生形态", "浅黄衣形态"]
    assert variants[0].description == "茅屋院内劈柴时的樵夫装束。"
    assert "灰蓝短襦配深灰围裙" in variants[0].base_traits
    assert variants[0].metadata["gender"] == "男" and variants[0].metadata["age_group"] == "青年"
    assert "3.7s" in variants[0].metadata["change_reason"]

    # 3) 道具与场景：简介与生图提示词分离，道具无“三视图/四视图/仅保留剧本”废话，场景无杂乱键值标签
    pistol = await Asset.get(novel_id=novel.id, canonical_name="手枪")
    assert pistol.description == "第一轮回对峙时出现的现代半自动手枪。"
    assert "单一视角居中完整展示一件道具" in pistol.base_traits
    assert "三视图" not in pistol.base_traits and "仅保留剧本" not in pistol.base_traits
    for field_name in contracts["item"]["fields"]:
        assert f"**{field_name}**：" in pistol.base_traits

    snow_scene = await Asset.get(novel_id=novel.id, canonical_name="雪山雪地")
    assert snow_scene.description == "男主轮回起点的严寒高山雪谷。"
    assert "近景为覆雪深色粗粝岩石" in snow_scene.base_traits
    assert "**" not in snow_scene.base_traits

    # 4) 按时间轴自动将第 3 轮回镜头 [30.0s, 38.0s] 绑定到「男主#白衣书生形态」
    bound_shots = bind_shot_references(
        [{"asset_refs": [], "source_interval": {"start_seconds": 30.0, "end_seconds": 38.0}}],
        bound,
        registered_ids=True,
    )
    assert any(ref["asset_name"] == "男主#白衣书生形态" for ref in bound_shots[0]["asset_refs"])


@pytest.mark.asyncio
async def test_frame_sheet_batch_splits_into_single_shots_on_output_validation_truncation(tmp_path):
    """当多镜微批因思考过长触发 output validation 截断失败时，自动降级拆为单镜并发完成。"""
    from types import SimpleNamespace
    from services.remake.gateway import RemakeVideoAnalysisError
    from models.agent_operation import AgentOperation
    from models.ai_task import AiTask
    from schemas.remake_short import ShotLook
    from services.creation_agent.operation_receipts import execute_step
    from services.remake.single_wave import analyze_frame_sheet_batches
    from utils.enums import AiTaskTypeEnum

    task = await AiTask.create(task_type=AiTaskTypeEnum.remake_decomposition.value, status=2)
    shot1 = tmp_path / "shot-001.jpg"
    shot2 = tmp_path / "shot-002.jpg"
    shot1.write_bytes(b"s1")
    shot2.write_bytes(b"s2")
    evidence = {
        "shot-001.jpg": {"sha256": "11", "duration": 10.0, "interval": {"start_seconds": 0.0, "end_seconds": 10.0, "output_seconds": 10}},
        "shot-002.jpg": {"sha256": "22", "duration": 10.0, "interval": {"start_seconds": 10.0, "end_seconds": 20.0, "output_seconds": 10}},
    }

    calls: list[tuple[list[int], str | None]] = []

    class SplitFallbackGateway:
        config = SimpleNamespace(id=66, model="DeepSeek-V4.1-Flash-1017", api_protocol="openai")

        async def analyze_one(self, **kwargs):
            seqs = [item["sequence"] for item in kwargs["context"]["intervals"]]
            seg = kwargs.get("readmission_segment")
            calls.append((seqs, seg))
            if len(seqs) > 1:
                raise RemakeVideoAnalysisError(
                    "第 1 个视频片段分析失败：Exceeded maximum retries (0) for output validation"
                )
            seq = seqs[0]
            start_s = kwargs["context"]["intervals"][0]["start_seconds"]
            base = remake_shot(seq, 10)
            look = {k: base[k] for k in ShotLook.model_fields}
            return {
                "looks": [look],
                "shots": [
                    {
                        "sequence": seq,
                        "look": 1,
                        "description": f"第{seq}镜画面。",
                        "shot_size_and_camera": base["shot_size_and_camera"],
                        "time_setting": base["time_setting"],
                        "environment": "雪山空地。",
                        "spatial_relationships": "男主站在画面中央。",
                        "visual_prose": "男主独立雪中。",
                        "actions": [{"start": start_s, "end": start_s + 5.0, "text": "@男主抬头望向山顶。"}],
                        "camera_movement": "固定机位",
                        "dialogue": [],
                        "narration": [],
                        "sound_design": {"ambience": "风声", "cues": []},
                        "last_visible_state": "男主保持站立。",
                        "asset_refs": [{"asset_id": "character-001", "asset_name": "男主", "asset_type": "character"}],
                    }
                ],
            }

    async def checkpoint(key, fn):
        return await execute_step(str(task.id), key, fn, atomic=True)

    rows = await analyze_frame_sheet_batches(
        source_path=tmp_path / "src.mp4",
        paths=[shot1, shot2],
        tail_paths=[None, None],
        evidence=evidence,
        audio_evidence={"asr_status": "skipped", "utterances": [], "windows": []},
        gateway=SplitFallbackGateway(),
        strategy="cinematic",
        saved={},
        checkpoint=checkpoint,
        report=None,
        catalog=[{"id": "character-001", "name": "男主", "type": "character", "description": "男主"}],
        params={
            "task_id": str(task.id),
            "remake_context_version": 6,
            "remake_action_memory": "timeline",
            "remake_batch_shots": 2,
        },
        work_dir=tmp_path,
    )

    assert [row["shot_index"] for row in rows] == [1, 2]
    assert ([1, 2], None) in calls
    assert ([1], "1-s1") in calls and ([2], "1-s2") in calls
    assert await AgentOperation.filter(
        task=task, key__startswith="model:remake:RemakeShot:", state="completed"
    ).count() == 2


@pytest.mark.parametrize("language", ["zh", "en"])
def test_remake_storyboard_prompts_and_schemas_decouple_story_from_asset_appearance(language: str):
    """分镜提示词与 JSON Schema 必须严格禁止描写角色服装/帽子头饰/外貌，确保替换设定形象后不冲突。"""
    from prompts.remake import short_storyboard_instruction, timeline_instruction
    from schemas.remake_motion import shot_contracts

    snapshot = SkillSnapshot.model_validate(snapshot_skills())
    sys_text = instructions(snapshot, language, "remake", output_kind="frame_sheet_storyboard")
    assert "设定与分镜严格分工" in sys_text
    assert "严禁在分镜任何字段描写已登记角色的外貌、服装、帽子头巾" in sys_text

    frame_inst = frame_sheet_storyboard_instruction(language, has_asr=True, has_previous_tail=True)
    tl_inst = timeline_instruction(language, batch=False)
    short_inst = short_storyboard_instruction(language)

    if language == "zh":
        assert "设定管外观长相" in frame_inst
        assert "帽子/头巾" in frame_inst
        assert "严禁列举任何角色的服装/头饰颜色" in frame_inst
        assert "严禁描写人物穿什么衣服、戴什么帽子头巾" in tl_inst
        assert "帽子头巾" in short_inst
    else:
        assert "STRICT APPEARANCE DECOUPLING" in frame_inst
        assert "hats/headscarves/headwear" in frame_inst
        assert "NEVER list character outfit/headwear colors" in frame_inst
        assert "hats/headwear" in tl_inst
        assert "hats/headwear" in short_inst

    _, batch_cls = shot_contracts(
        {"remake_context_version": 6, "remake_action_memory": "timeline", "remake_visible_references": True}
    )
    schema_text = json.dumps(batch_cls.model_json_schema(), ensure_ascii=False)
    assert "帽子头巾" in schema_text
    assert "严禁列举任何角色的服装" in schema_text
    assert "<起秒>s-<止秒>s" in schema_text
    assert "严禁在此重复填写“某某角色同期对白”" in schema_text


def test_dialogue_timestamps_auto_align_from_inline_brackets_and_asr_utterances():
    """模型漏写行首起止秒数或写成括号时间时，自动对齐到标准镜内人声时间轴。"""
    from services.remake.handoff import finalize_generation_shots
    from services.remake.single_wave import _attach_asr_dialogue_timestamps

    utterances = [
        {"start_seconds": 7.89, "end_seconds": 12.73, "text": "这一批草帽本来要送去集市卖，藤条断了，全都没法交货了。"},
        {"start_seconds": 14.44, "end_seconds": 18.84, "text": "刚才就你一个人在这边摆弄，不是你扯断的，那还能是谁？"},
        {"start_seconds": 21.29, "end_seconds": 25.45, "text": "有没有人亲眼看到是我妈剪断藤条的？帮说句公道话。"},
        {"start_seconds": 26.45, "end_seconds": 29.93, "text": "谁要是敢多嘴作证，我绝不轻饶！"},
    ]
    raw_dialogue = [
        "@年轻女子：这一批草帽本来要送去集市卖，藤条断了，全都没法交货了。",
        "@{老年妇女}（0:14.44–0:18.84）：刚才就你一个人在这边摆弄，不是你扯断的，那还能是谁？",
        "@年轻男子：有没有人亲眼看到是我妈剪断藤条的？",
        "@年轻男子：帮说句公道话。",
        "@老年妇女：谁要是敢多嘴作证，我绝不轻饶！",
    ]
    aligned = _attach_asr_dialogue_timestamps(raw_dialogue, utterances)
    assert aligned[0].startswith("7.89s-12.73s: @年轻女子：")
    assert aligned[1].startswith("14.44s-18.84s: @{老年妇女}：")
    assert aligned[2].startswith("21.29s-") and "有没有人亲眼看到" in aligned[2]
    assert aligned[3].endswith("@年轻男子：帮说句公道话。") and "-25.45s:" in aligned[3]
    assert aligned[4].startswith("26.45s-29.93s: @老年妇女：")

    shot = {
        **remake_shot(1, 30),
        "actions": [{"start": 0.0, "end": 30.0, "text": "@老年妇女与@年轻女子对峙。"}],
        "sound_design": {"ambience": "院坝风声", "cues": []},
        "dialogue": aligned,
        "narration": [],
        "source_interval": {"start_seconds": 0.0, "end_seconds": 30.0, "output_seconds": 30},
    }
    finalized, = finalize_generation_shots([shot], "zh")
    assert all(line.split(":", 1)[0].endswith("s") for line in finalized["dialogue"])
