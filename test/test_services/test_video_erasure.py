"""Regression tests for AI watermark & subtitle removal sync, API, execution, and per-second billing."""
from __future__ import annotations

from decimal import Decimal
import json
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from fastapi import HTTPException
from httpx import ASGITransport, AsyncClient

from auth.deps import AuthContext, get_auth_context
from auth.models import BalanceTransaction, Team, TeamMember, User
from config import settings
from main import app
from models.ai_task import AiTask
from models.config import AiModelConfig, StudioPlatformConnection
from models.usage_record import ModelUsageRecord
from models.video_erasure import VideoErasureTask
from services.ai_task_executor import ai_task_executor
from services.balance import top_up
from services.studio_platform import sync_platform_models
from services.video_erasure import handler as erasure_handler_mod
from utils.enums import AiTaskTypeEnum


@pytest.mark.parametrize("kind,task_type", [
    ("remove_watermark", 13),
    ("remove_subtitles", 14),
])
async def test_platform_sync_imports_erasure_models_with_per_second_pricing(monkeypatch, kind: str, task_type: int):
    await StudioPlatformConnection.update_or_create(id=1, defaults={"api_key": "nv_test_key"})

    def route(req: httpx.Request) -> httpx.Response:
        assert req.url.path.endswith("/models")
        return httpx.Response(200, json={
            "data": [{
                "id": f"nv-9{task_type}",
                "name": f"WeNew {kind}",
                "task_types": [task_type],
                "concurrency": 2,
                "is_active": True,
                "pricing": {
                    "type": kind,
                    "currency": "CNY",
                    "billing_unit": "second",
                    "price_per_second": 0.015,
                    "discount": 0.8,
                },
            }]
        })

    original = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: original(**kw, transport=httpx.MockTransport(route)))
    result = await sync_platform_models()
    assert result["synced"] == 1
    cfg = await AiModelConfig.get(model=f"nv-9{task_type}")
    assert cfg.task_type == task_type
    assert cfg.api_protocol == "novelvids"
    assert cfg.pricing["price_per_second"] == 0.015
    assert cfg.pricing["billing_unit"] == "second"


@pytest.mark.parametrize("kind,task_type", [
    ("remove_watermark", 13),
    ("remove_subtitles", 14),
])
async def test_erasure_upload_submit_platform_execution_and_per_second_settlement(monkeypatch, tmp_path, kind: str, task_type: int):
    monkeypatch.setattr(settings, "MEDIA_PATH", str(tmp_path / "media"))
    monkeypatch.setattr(erasure_handler_mod, "POLL_INTERVAL_SECONDS", 0.01)

    user = await User.create(username=f"creator-{kind}")
    team = await Team.create(name=f"Team-{kind}")
    membership = await TeamMember.create(team=team, user=user, role="creator")
    await top_up(team.id, Decimal("5.00"), operator_user_id=user.id)

    cfg = await AiModelConfig.create(
        task_type=task_type,
        task_types=[task_type],
        name=f"WeNew-{kind}",
        base_url="https://cat.example/v1",
        api_key="nv_studio_key",
        model="nv-88",
        api_protocol="novelvids",
        scope="studio_platform",
        is_active=True,
        concurrency=2,
        pricing={"type": kind, "currency": "CNY", "billing_unit": "second", "price_per_second": 0.02, "discount": 0.5},
    )

    async def fake_probe(path: Path):
        assert path.exists()
        return 10.5, 1080, 1920

    monkeypatch.setattr("services.video_erasure.service.probe_video_file", fake_probe)

    class FakeStudioClient:
        async def resolve(self, source):
            assert Path(source).is_file()
            return "https://cat-media.invalid/studio-temporary/v1/1/abc.mp4"

    monkeypatch.setattr("services.video_erasure.handler.studio_client", lambda *a, **kw: FakeStudioClient())

    platform_uuid = str(uuid4())
    poll_count = {"n": 0}

    def route(req: httpx.Request) -> httpx.Response:
        if req.method == "POST" and req.url.path == "/v1/api/v1/tasks":
            body = json.loads(req.content)
            assert body == {
                "product": kind,
                "source_url": "https://cat-media.invalid/studio-temporary/v1/1/abc.mp4",
                "params": {"mode": "auto"},
            }
            assert req.headers["X-Cat-Model"] == "nv-88"
            return httpx.Response(
                202,
                json={"id": f"upstream-{kind}-1", "status": "queued"},
                headers={"X-Cat-Request-Id": platform_uuid},
            )
        if req.method == "GET" and req.url.path == f"/v1/api/v1/tasks/upstream-{kind}-1":
            poll_count["n"] += 1
            if poll_count["n"] == 1:
                return httpx.Response(200, json={"id": f"upstream-{kind}-1", "status": "processing", "progress": 0.5})
            return httpx.Response(200, json={
                "id": f"upstream-{kind}-1",
                "status": "succeeded",
                "progress": 1.0,
                "result": {"download_url": "https://cdn.example/erased.mp4"},
            })
        if req.method == "GET" and str(req.url) == "https://cdn.example/erased.mp4":
            return httpx.Response(200, content=b"clean-mp4-output")
        if req.method == "GET" and req.url.path == "/v1/requests":
            return httpx.Response(200, json={
                "id": platform_uuid,
                "model": "nv-88",
                "status": "completed",
                "usage": {"seconds": 10.5},
                "settlement": {"status": "settled", "amount": "0.105000", "currency": "CNY"},
                "pricing": cfg.pricing,
            })
        raise AssertionError(f"Unexpected HTTP call: {req.method} {req.url}")

    original = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: original(**kw, transport=httpx.MockTransport(route)))

    app.dependency_overrides[get_auth_context] = lambda: AuthContext(user=user, membership=membership, team_id=team.id)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            caps = await client.get(f"/api/video-erasure/capabilities?kind={kind}")
            assert caps.status_code == 200
            assert caps.json()["data"]["models"][0]["price_per_second"] == 0.02

            up = await client.post(
                "/api/video-erasure/upload",
                files={"file": ("clip.mp4", b"fake-video-payload", "video/mp4")},
            )
            assert up.status_code == 200
            upload_data = up.json()["data"]
            assert upload_data["duration_seconds"] == 10.5
            assert upload_data["width"] == 1080 and upload_data["height"] == 1920

            created = await client.post("/api/video-erasure/tasks", json={
                "kind": kind,
                "model_config_id": cfg.id,
                "source_media_ref": upload_data["source_media_ref"],
                "source_filename": upload_data["source_filename"],
                "size_bytes": upload_data["size_bytes"],
                "duration_seconds": upload_data["duration_seconds"],
                "width": upload_data["width"],
                "height": upload_data["height"],
            })
            assert created.status_code == 200
            task_out = created.json()["data"]
            # 10.5 * 0.02 * 0.5 = 0.105
            assert Decimal(str(task_out["estimated_cost"])) == Decimal("0.105")

        erasure = await VideoErasureTask.get(id=task_out["id"])
        ai_task = await AiTask.get(id=erasure.ai_task_id)
        await ai_task_executor.run(ai_task)

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            detail = (await client.get(f"/api/video-erasure/tasks/{erasure.id}")).json()["data"]
            assert detail["status"] == 3
            assert detail["stage"] == "completed"
            assert detail["progress"] == 100
            assert Decimal(str(detail["actual_cost"])) == Decimal("0.105")
            assert detail["result_url"].startswith("/media/video-erasure/results/")

            dl = await client.get(f"/api/video-erasure/tasks/{erasure.id}/download")
            assert dl.status_code == 200 and dl.content == b"clean-mp4-output"

            listed = (await client.get(f"/api/video-erasure/tasks?kind={kind}")).json()["data"]
            assert len(listed["items"]) == 1
            listed_all = (await client.get("/api/video-erasure/tasks")).json()["data"]
            assert any(item["id"] == str(erasure.id) for item in listed_all["items"])

            # Team isolation check
            other_user = await User.create(username=f"other-{kind}")
            other_team = await Team.create(name=f"OtherTeam-{kind}")
            other_membership = await TeamMember.create(team=other_team, user=other_user, role="creator")
            app.dependency_overrides[get_auth_context] = lambda: AuthContext(user=other_user, membership=other_membership, team_id=other_team.id)
            denied = await client.get(f"/api/video-erasure/tasks/{erasure.id}")
            assert denied.json()["code"] == 403

            app.dependency_overrides[get_auth_context] = lambda: AuthContext(user=user, membership=membership, team_id=team.id)
            assert (await client.delete(f"/api/video-erasure/tasks/{erasure.id}")).status_code == 200
            assert await VideoErasureTask.get_or_none(id=erasure.id) is None

        await team.refresh_from_db()
        assert team.balance == Decimal("4.895000")
        usage = await ModelUsageRecord.get(ai_task_id=ai_task.id)
        assert usage.billing_type == kind
        assert usage.task_type == task_type
        assert usage.local_charge == Decimal("0.105000")
        tx = await BalanceTransaction.get(usage_record_id=usage.id)
        assert tx.change_amount == Decimal("-0.105000")
    finally:
        app.dependency_overrides.clear()


async def test_erasure_failure_does_not_charge_team_balance(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "MEDIA_PATH", str(tmp_path / "media"))
    monkeypatch.setattr(erasure_handler_mod, "POLL_INTERVAL_SECONDS", 0.01)

    user = await User.create(username="fail-creator")
    team = await Team.create(name="FailTeam")
    membership = await TeamMember.create(team=team, user=user, role="creator")
    await top_up(team.id, Decimal("3.00"), operator_user_id=user.id)

    cfg = await AiModelConfig.create(
        task_type=13, task_types=[13], name="WeNew-Fail",
        base_url="https://cat.example/v1", api_key="nv_studio_key", model="nv-89",
        api_protocol="novelvids", scope="studio_platform", is_active=True, concurrency=1,
        pricing={"type": "remove_watermark", "currency": "CNY", "billing_unit": "second", "price_per_second": 0.03},
    )
    src = tmp_path / "media" / "video-erasure" / "sources" / str(team.id) / "clip.mp4"
    src.parent.mkdir(parents=True, exist_ok=True)
    src.write_bytes(b"video-bytes")

    class FakeStudioClient:
        async def resolve(self, source):
            return "https://cat-media.invalid/studio-temporary/v1/1/fail.mp4"

    monkeypatch.setattr("services.video_erasure.handler.studio_client", lambda *a, **kw: FakeStudioClient())
    platform_uuid = str(uuid4())

    def route(req: httpx.Request) -> httpx.Response:
        if req.method == "POST" and req.url.path == "/v1/api/v1/tasks":
            return httpx.Response(202, json={"id": "upstream-fail-1", "status": "queued"}, headers={"X-Cat-Request-Id": platform_uuid})
        if req.method == "GET" and req.url.path == "/v1/api/v1/tasks/upstream-fail-1":
            return httpx.Response(200, json={"id": "upstream-fail-1", "status": "failed", "error": {"message": "视频损坏"}})
        if req.method == "GET" and req.url.path == "/v1/requests":
            return httpx.Response(200, json={
                "id": platform_uuid, "model": "nv-89", "status": "failed",
                "usage": {}, "settlement": {"status": "not_charged", "amount": "0", "currency": "CNY"},
                "pricing": cfg.pricing,
            })
        raise AssertionError(f"Unexpected HTTP call: {req.method} {req.url}")

    original = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: original(**kw, transport=httpx.MockTransport(route)))

    from schemas.video_erasure import ErasureTaskCreateIn
    from services.video_erasure.service import create_erasure_task
    ctx = AuthContext(user=user, membership=membership, team_id=team.id)
    erasure, ai_task = await create_erasure_task(
        ErasureTaskCreateIn(
            kind="remove_watermark",
            model_config_id=cfg.id,
            source_media_ref=f"/media/video-erasure/sources/{team.id}/clip.mp4",
            source_filename="clip.mp4",
            size_bytes=11,
            duration_seconds=5.0,
            width=720,
            height=1280,
        ),
        ctx,
    )
    await ai_task_executor.run(ai_task)
    await erasure.refresh_from_db()
    assert erasure.status == 4
    assert "视频损坏" in (erasure.error_message or "")
    await team.refresh_from_db()
    assert team.balance == Decimal("3.000000")


async def test_erasure_history_lists_completed_projects_and_stages_video(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "AUTH_ENABLED", True)
    monkeypatch.setattr(settings, "MEDIA_PATH", str(tmp_path / "media"))
    monkeypatch.setattr(settings, "CHAPTER_EXPORT_PATH", str(tmp_path / "exports"))

    from models.chapter import Chapter
    from models.chapter_export import ChapterExport
    from models.novel import Novel
    from models.scene import Scene
    from models.video import Video
    from services.video.merge import video_merger

    user = await User.create(username="hist-creator")
    team = await Team.create(name="HistTeam")
    membership = await TeamMember.create(team=team, user=user, role="creator")

    other_user = await User.create(username="hist-other")
    other_team = await Team.create(name="OtherHistTeam")
    other_membership = await TeamMember.create(team=other_team, user=other_user, role="creator")

    # Project 1: completed episode export
    novel_export = await Novel.create(name="成片短剧", team_id=team.id, user_id=user.id)
    ch1 = await Chapter.create(novel=novel_export, number=1, name="第1集", content="")
    export_ai_task = await AiTask.create(task_type=4, status=3, stage="completed", progress=100)
    export_dir = tmp_path / "exports" / "9"
    export_dir.mkdir(parents=True, exist_ok=True)
    export_file = export_dir / "ep1.mp4"
    export_file.write_bytes(b"exported-mp4-bytes")
    await ChapterExport.create(
        novel_id=novel_export.id,
        chapter_id=ch1.id,
        team_id=team.id,
        identity_key=f"exp-{uuid4().hex[:8]}",
        source_version="v1",
        media_ref="/media/exports/9/ep1.mp4",
        output_probe={"duration": 14.5, "width": 1080, "height": 1920, "size_bytes": 18},
        collection_complete=True,
        task=export_ai_task,
    )

    # Project 2: scene videos without ChapterExport
    novel_scenes = await Novel.create(name="分镜短剧", team_id=team.id, user_id=user.id)
    ch2 = await Chapter.create(novel=novel_scenes, number=2, name="第2集", content="")
    scene_file = tmp_path / "media" / "videos" / "s1.mp4"
    scene_file.parent.mkdir(parents=True, exist_ok=True)
    scene_file.write_bytes(b"scene-mp4")
    sc = await Scene.create(chapter=ch2, sequence=1, duration=8)
    await Video.create(scene=sc, status=3, model_type=3, url="/media/videos/s1.mp4")

    # Team 2 project must stay hidden from Team 1
    foreign_novel = await Novel.create(name="别队项目", team_id=other_team.id, user_id=other_user.id)
    f_ch = await Chapter.create(novel=foreign_novel, number=1, name="第1集", content="")
    f_sc = await Scene.create(chapter=f_ch, sequence=1, duration=5)
    f_file = tmp_path / "media" / "videos" / "foreign.mp4"
    f_file.write_bytes(b"foreign")
    await Video.create(scene=f_sc, status=3, model_type=3, url="/media/videos/foreign.mp4")

    async def fake_probe(path: Path):
        return (14.5, 1080, 1920) if path.read_bytes() == b"exported-mp4-bytes" else (8.0, 720, 1280)

    monkeypatch.setattr("services.video_erasure.history.probe_video_file", fake_probe)
    monkeypatch.setattr(video_merger, "merge_paths", lambda paths, out: Path(out).write_bytes(b"merged-scene-mp4"))

    app.dependency_overrides[get_auth_context] = lambda: AuthContext(user=user, membership=membership, team_id=team.id)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            proj_resp = await client.get("/api/video-erasure/history/projects")
            assert proj_resp.status_code == 200
            names = {item["name"] for item in proj_resp.json()["data"]["items"]}
            assert names == {"成片短剧", "分镜短剧"}

            eps_resp = await client.get(f"/api/video-erasure/history/projects/{novel_export.id}/episodes")
            assert eps_resp.status_code == 200
            assert eps_resp.json()["data"][0]["has_export"] is True
            assert eps_resp.json()["data"][0]["available"] is True

            stage_export = await client.post("/api/video-erasure/history/stage", json={"chapter_id": ch1.id})
            assert stage_export.status_code == 200
            assert stage_export.json()["data"]["duration_seconds"] == 14.5
            assert stage_export.json()["data"]["source_media_ref"].startswith("/media/video-erasure/sources/")

            stage_scene = await client.post("/api/video-erasure/history/stage", json={"chapter_id": ch2.id})
            assert stage_scene.status_code == 200
            assert stage_scene.json()["data"]["duration_seconds"] == 8.0

            foreign_deny = await client.post("/api/video-erasure/history/stage", json={"chapter_id": f_ch.id})
            assert foreign_deny.json()["code"] == 404
    finally:
        app.dependency_overrides.clear()


async def test_erasure_validates_persists_and_forwards_region_params(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "MEDIA_PATH", str(tmp_path / "media"))
    monkeypatch.setattr(erasure_handler_mod, "POLL_INTERVAL_SECONDS", 0.01)

    user = await User.create(username="region-creator")
    team = await Team.create(name="RegionTeam")
    membership = await TeamMember.create(team=team, user=user, role="creator")
    await top_up(team.id, Decimal("5.00"), operator_user_id=user.id)

    cfg = await AiModelConfig.create(
        task_type=AiTaskTypeEnum.subtitle_removal.value,
        task_types=[AiTaskTypeEnum.subtitle_removal.value],
        name="WeNew Direct Subtitles",
        base_url="https://api.wenew.tv",
        api_key="wj-direct-secret",
        model="remove_subtitles",
        api_protocol="wenew_erasure",
        is_active=True,
        pricing={"type": "remove_subtitles", "currency": "CNY", "billing_unit": "second", "price_per_second": 0.02},
    )

    src_dir = tmp_path / "media" / "video-erasure" / "sources"
    src_dir.mkdir(parents=True, exist_ok=True)
    src_file = src_dir / "ep.mp4"
    src_file.write_bytes(b"direct-mp4-bytes")

    submitted_payloads = []

    def route(req: httpx.Request) -> httpx.Response:
        if req.method == "POST" and req.url.path == "/api/v1/upload/sign":
            return httpx.Response(201, json={
                "upload_id": "up-direct-1",
                "upload_url": "https://upload.wenew.tv/put",
                "upload_headers": {"Content-Type": "video/mp4"},
            })
        if req.method == "PUT" and str(req.url) == "https://upload.wenew.tv/put":
            return httpx.Response(200)
        if req.method == "POST" and req.url.path == "/api/v1/tasks":
            submitted_payloads.append(json.loads(req.content))
            return httpx.Response(202, json={"id": "wenew-direct-1", "status": "queued"})
        if req.method == "GET" and req.url.path == "/api/v1/tasks/wenew-direct-1":
            return httpx.Response(200, json={
                "id": "wenew-direct-1",
                "status": "succeeded",
                "progress": 1.0,
                "source": {"duration_ms": 12000},
                "result": {"download_url": "https://cdn.wenew.tv/direct-out.mp4"},
            })
        if req.method == "GET" and str(req.url) == "https://cdn.wenew.tv/direct-out.mp4":
            return httpx.Response(200, content=b"clean-direct-mp4")
        raise AssertionError(f"Unexpected direct HTTP call: {req.method} {req.url}")

    original = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: original(**kw, transport=httpx.MockTransport(route)))

    base_payload = {
        "kind": "remove_subtitles",
        "model_config_id": cfg.id,
        "source_media_ref": "/media/video-erasure/sources/ep.mp4",
        "source_filename": "ep.mp4",
        "size_bytes": 16,
        "duration_seconds": 12.0,
        "width": 1080,
        "height": 1920,
    }
    app.dependency_overrides[get_auth_context] = lambda: AuthContext(user=user, membership=membership, team_id=team.id)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            for bad_params in [
                {"mode": "auto", "regions": [{"x": 0.1, "y": 0.7, "width": 0.8, "height": 0.2}]},
                {"mode": "regions", "regions": []},
                {"mode": "regions", "regions": [{"x": 0.05, "y": 0.75, "width": 0.9, "height": 0.2, "start_ms": 2000, "end_ms": 1500}]},
                {"mode": "regions", "regions": [{"x": 0.05, "y": 0.75, "width": 0.9, "height": 0.2, "end_ms": 20000}]},
            ]:
                bad = await client.post("/api/video-erasure/tasks", json={**base_payload, "params": bad_params})
                assert bad.json()["code"] == 422 or bad.status_code == 422

            ok = await client.post("/api/video-erasure/tasks", json={
                **base_payload,
                "params": {
                    "mode": "regions",
                    "regions": [{"x": 0.05, "y": 0.76, "width": 0.9, "height": 0.18, "start_ms": 500, "end_ms": 12000}],
                    "force_regions": [{"unit": "px", "x": 40, "y": 40, "width": 180, "height": 60}],
                    "protect_regions": [{"x": 0.3, "y": 0.2, "width": 0.4, "height": 0.5}],
                },
            })
            assert ok.status_code == 200
            out = ok.json()["data"]
            assert out["params"]["mode"] == "regions"
            assert len(out["params"]["regions"]) == 1
            assert len(out["params"]["force_regions"]) == 1
            assert len(out["params"]["protect_regions"]) == 1

        erasure = await VideoErasureTask.get(id=out["id"])
        ai_task = await AiTask.get(id=erasure.ai_task_id)
        await ai_task_executor.run(ai_task)

        assert len(submitted_payloads) == 1
        assert submitted_payloads[0]["upload_id"] == "up-direct-1"
        assert submitted_payloads[0]["params"] == {
            "mode": "regions",
            "regions": [{"unit": "ratio", "x": 0.05, "y": 0.76, "width": 0.9, "height": 0.18, "start_ms": 500, "end_ms": 12000}],
            "force_regions": [{"unit": "px", "x": 40.0, "y": 40.0, "width": 180.0, "height": 60.0}],
            "protect_regions": [{"unit": "ratio", "x": 0.3, "y": 0.2, "width": 0.4, "height": 0.5}],
        }
    finally:
        app.dependency_overrides.clear()


def test_build_episode_seed_audio_enhancement_script_renders_zh_and_en_contracts():
    from prompts.seed_audio import build_episode_seed_audio_enhancement_script

    zh_prompt = build_episode_seed_audio_enhancement_script(
        [
            (1, 5.0, "台词：[冷峻]苏玄：这一剑，你接得住吗？\n音效：长剑出鞘金属铮鸣"),
            (2, 4.0, "环境音：山巅狂风呼啸"),
        ],
        total_duration_seconds=9.0,
        language="zh",
    )
    assert "总时长 9 秒" in zh_prompt
    assert "这一剑，你接得住吗？" in zh_prompt
    assert "长剑出鞘金属铮鸣" in zh_prompt
    assert "山巅狂风呼啸" in zh_prompt

    en_empty = build_episode_seed_audio_enhancement_script([], total_duration_seconds=12.0, language="en")
    assert "Synchronize sound design" in en_empty


async def test_standalone_video_enhancement_supports_long_videos_and_settles_minute_tier(monkeypatch, tmp_path):
    from services.video_enhancement.contract import ENHANCEMENT_PRESET
    from services.video_erasure import enhancers as enhancers_mod

    monkeypatch.setattr(settings, "MEDIA_PATH", str(tmp_path / "media"))
    monkeypatch.setattr(enhancers_mod, "VIDEO_ENHANCE_POLL_SECONDS", 0.01)

    user = await User.create(username="ve-creator")
    team = await Team.create(name="VETeam")
    membership = await TeamMember.create(team=team, user=user, role="creator")
    await top_up(team.id, Decimal("100.00"), operator_user_id=user.id)

    cfg = await AiModelConfig.create(
        task_type=AiTaskTypeEnum.video_enhancement.value,
        task_types=[AiTaskTypeEnum.video_enhancement.value],
        name="MediaKit HD",
        base_url="https://cat.example/v1",
        api_key="nv_studio_key",
        model="nv-mediakit-hd",
        api_protocol="novelvids",
        scope="studio_platform",
        is_active=True,
        concurrency=4,
        processing_options=ENHANCEMENT_PRESET["processing_options"],
        pricing=ENHANCEMENT_PRESET["pricing"],
    )

    src_file = tmp_path / "media" / "video-erasure" / "sources" / str(team.id) / "long_ep.mp4"
    src_file.parent.mkdir(parents=True, exist_ok=True)
    src_file.write_bytes(b"long-720p-video")

    class FakeStudioClient:
        async def resolve(self, source):
            return "https://cat-media.invalid/studio-temporary/v1/1/long_ep.mp4"

    monkeypatch.setattr("services.oss.studio_client.studio_client", lambda *a, **kw: FakeStudioClient())

    async def fake_probe(path: Path):
        return 480.0, 1920, 1080

    monkeypatch.setattr("services.video_erasure.enhancers.probe_video_file", fake_probe)
    platform_uuid = str(uuid4())

    def route(req: httpx.Request) -> httpx.Response:
        if req.method == "POST" and req.url.path == "/v1/api/v1/tools/enhance-video-generative":
            body = json.loads(req.content)
            assert body["resolution"] == "1080p"
            return httpx.Response(
                200,
                json={"success": True, "task_id": "mk-long-1"},
                headers={"X-Cat-Request-Id": platform_uuid},
            )
        if req.method == "GET" and req.url.path == "/v1/api/v1/tasks/mk-long-1":
            return httpx.Response(200, json={
                "success": True,
                "task_id": "mk-long-1",
                "status": "completed",
                "result": {
                    "video_url": "https://cdn.example/long-1080p.mp4",
                    "duration": 480.0,
                    "fps": 30,
                    "resolution": "1080p",
                },
            })
        if req.method == "GET" and str(req.url) == "https://cdn.example/long-1080p.mp4":
            return httpx.Response(200, content=b"enhanced-1080p-bytes")
        if req.method == "GET" and req.url.path == "/v1/requests":
            return httpx.Response(200, json={
                "id": platform_uuid,
                "model": "nv-mediakit-hd",
                "status": "completed",
                "usage": {"seconds": 480.0, "short_side": 1080, "fps": 30},
                "settlement": {"status": "settled", "amount": "40.000000", "currency": "CNY"},
                "pricing": cfg.pricing,
            })
        raise AssertionError(f"Unexpected HTTP call: {req.method} {req.url}")

    original = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: original(**kw, transport=httpx.MockTransport(route)))

    app.dependency_overrides[get_auth_context] = lambda: AuthContext(user=user, membership=membership, team_id=team.id)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            caps = (await client.get("/api/video-erasure/capabilities?kind=enhance_video")).json()["data"]
            assert caps["models"][0]["billing_unit"] == "minute"
            assert "1080p" in caps["models"][0]["output_resolutions"]

            # Reject target resolution not exceeding source short side (720p -> 720p)
            no_upscale = await client.post("/api/video-erasure/tasks", json={
                "kind": "enhance_video",
                "model_config_id": cfg.id,
                "source_media_ref": f"/media/video-erasure/sources/{team.id}/long_ep.mp4",
                "source_filename": "long_ep.mp4",
                "size_bytes": 15,
                "duration_seconds": 480.0,
                "width": 1280,
                "height": 720,
                "params": {"resolution": "720p", "source_fps": 30.0},
            })
            assert no_upscale.status_code == 422 or no_upscale.json()["code"] == 422

            # 8-minute (480s) video succeeds on enhance_video: 8 min * 5.00 CNY/min = 40.00 CNY
            created = await client.post("/api/video-erasure/tasks", json={
                "kind": "enhance_video",
                "model_config_id": cfg.id,
                "source_media_ref": f"/media/video-erasure/sources/{team.id}/long_ep.mp4",
                "source_filename": "long_ep.mp4",
                "size_bytes": 15,
                "duration_seconds": 480.0,
                "width": 1280,
                "height": 720,
                "params": {"resolution": "1080p", "source_fps": 30.0},
            })
            assert created.status_code == 200
            task_out = created.json()["data"]
            assert Decimal(str(task_out["estimated_cost"])) == Decimal("40")

        erasure = await VideoErasureTask.get(id=task_out["id"])
        ai_task = await AiTask.get(id=erasure.ai_task_id)
        await ai_task_executor.run(ai_task)

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            detail = (await client.get(f"/api/video-erasure/tasks/{erasure.id}")).json()["data"]
            assert detail["status"] == 3
            assert detail["result_width"] == 1920 and detail["result_height"] == 1080
            assert Decimal(str(detail["actual_cost"])) == Decimal("40")
            dl = await client.get(f"/api/video-erasure/tasks/{erasure.id}/download")
            assert dl.status_code == 200
            assert "long_ep-enhanced-1080p.mp4" in dl.headers.get("content-disposition", "")

        await team.refresh_from_db()
        assert team.balance == Decimal("60.000000")
    finally:
        app.dependency_overrides.clear()


async def test_standalone_audio_enhancement_enforces_6min_limit_editable_prompt_versions_and_safe_delete(monkeypatch, tmp_path):
    from contextlib import asynccontextmanager
    from models.media_deletion import MediaDeletion
    from services.seed_audio import provider as seed_provider_mod
    from services.seed_audio.media import PreparedSeedVideo

    monkeypatch.setattr(settings, "MEDIA_PATH", str(tmp_path / "media"))
    monkeypatch.setattr(seed_provider_mod, "POLL_INTERVAL_SECONDS", 0.01)

    user = await User.create(username="ae-creator")
    team = await Team.create(name="AETeam")
    membership = await TeamMember.create(team=team, user=user, role="creator")
    await top_up(team.id, Decimal("30.00"), operator_user_id=user.id)

    cfg = await AiModelConfig.create(
        task_type=AiTaskTypeEnum.audio_enhancement.value,
        task_types=[AiTaskTypeEnum.audio_enhancement.value],
        name="SeedAudio 1.5",
        base_url="https://cat.example/v1",
        api_key="nv_studio_key",
        model="doubao-seed-audio-1-5-261128",
        api_protocol="novelvids",
        scope="studio_platform",
        is_active=True,
        concurrency=2,
        pricing={"type": "audio_enhancement", "currency": "CNY", "billing_unit": "minute", "price_per_minute": 6.0, "discount": 1.0},
    )

    src_rel = f"/media/video-erasure/sources/{team.id}/short_drama.mp4"
    src_file = tmp_path / "media" / "video-erasure" / "sources" / str(team.id) / "short_drama.mp4"
    src_file.parent.mkdir(parents=True, exist_ok=True)
    src_file.write_bytes(b"source-drama-bytes")

    @asynccontextmanager
    async def fake_prepare(source_path: Path):
        yield PreparedSeedVideo(
            provider_path=source_path,
            original_path=source_path,
            original_duration=30.0,
            original_width=1080,
            original_height=1920,
            needs_local_remux=False,
        )

    async def fake_resolve_url(_cfg, _team_id, _path):
        return "https://cat-media.invalid/studio-temporary/v1/1/short_drama.mp4"

    async def fake_finalize(_prepared, *, result_video_url, result_audio_url, output_ext):
        assert result_video_url == "https://cdn.example/seed-out.mp4"
        out = tmp_path / f"seed-final-{uuid4().hex}{output_ext}"
        out.write_bytes(b"seed-audio-enhanced-mp4")
        return out, 23

    monkeypatch.setattr("services.video_erasure.enhancers.prepare_seed_audio_video", fake_prepare)
    monkeypatch.setattr("services.video_erasure.enhancers.resolve_seed_input_url", fake_resolve_url)
    monkeypatch.setattr("services.video_erasure.enhancers.finalize_seed_video_output", fake_finalize)

    seen_prompts: list[str] = []

    def route(req: httpx.Request) -> httpx.Response:
        if req.method == "POST" and req.url.path == "/v1/api/v3/audio/tasks":
            body = json.loads(req.content)
            seen_prompts.append(body["content"][0]["text"])
            req_uuid = str(uuid4())
            return httpx.Response(200, json={"id": f"sa-task-{len(seen_prompts)}"}, headers={"X-Cat-Request-Id": req_uuid})
        if req.method == "GET" and req.url.path.startswith("/v1/api/v3/audio/tasks/sa-task-"):
            return httpx.Response(200, json={
                "status": "succeeded",
                "content": {"video_url": "https://cdn.example/seed-out.mp4"},
                "usage": {"duration_ms": 30000, "final_duration_ms": 30000},
            })
        if req.method == "GET" and req.url.path == "/v1/requests":
            return httpx.Response(200, json={
                "id": str(uuid4()),
                "model": cfg.model,
                "status": "completed",
                "usage": {"duration_ms": 30000},
                "settlement": {"status": "settled", "amount": "3.000000", "currency": "CNY"},
                "pricing": cfg.pricing,
            })
        raise AssertionError(f"Unexpected HTTP call: {req.method} {req.url}")

    original = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: original(**kw, transport=httpx.MockTransport(route)))

    app.dependency_overrides[get_auth_context] = lambda: AuthContext(user=user, membership=membership, team_id=team.id)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            caps = (await client.get("/api/video-erasure/capabilities?kind=enhance_audio")).json()["data"]
            assert caps["max_duration_seconds"] == 360.0
            assert caps["default_prompt"]

            # Reject > 360s (6 minutes)
            too_long = await client.post("/api/video-erasure/tasks", json={
                "kind": "enhance_audio",
                "model_config_id": cfg.id,
                "source_media_ref": src_rel,
                "source_filename": "short_drama.mp4",
                "size_bytes": 18,
                "duration_seconds": 365.0,
                "width": 1080,
                "height": 1920,
                "params": {"prompt": "增强环境风声"},
            })
            assert too_long.status_code == 422 or too_long.json()["code"] == 422

            # Submit V1 with custom prompt
            v1_resp = await client.post("/api/video-erasure/tasks", json={
                "kind": "enhance_audio",
                "model_config_id": cfg.id,
                "source_media_ref": src_rel,
                "source_filename": "short_drama.mp4",
                "size_bytes": 18,
                "duration_seconds": 30.0,
                "width": 1080,
                "height": 1920,
                "params": {"prompt": "自定义提示词 V1：雨夜竹林风声与脚步声", "output_format": "wav", "sample_rate": 48000},
            })
            assert v1_resp.status_code == 200
            v1_data = v1_resp.json()["data"]
            assert Decimal(str(v1_data["estimated_cost"])) == Decimal("3")

            # Re-edit from V1 config ("基于此配置重新编辑") -> V2 sharing source_media_ref
            v2_resp = await client.post("/api/video-erasure/tasks", json={
                "kind": "enhance_audio",
                "model_config_id": cfg.id,
                "source_media_ref": src_rel,
                "source_filename": "short_drama.mp4",
                "size_bytes": 18,
                "duration_seconds": 30.0,
                "width": 1080,
                "height": 1920,
                "params": {
                    "prompt": "自定义提示词 V2：加强拔剑金属声与远雷声",
                    "output_format": "mp3",
                    "sample_rate": 44100,
                    "parent_task_id": v1_data["id"],
                },
            })
            assert v2_resp.status_code == 200
            v2_data = v2_resp.json()["data"]
            assert v2_data["parent_task_id"] == v1_data["id"]
            assert v2_data["root_task_id"] == v1_data["id"]

        for tid in (v1_data["id"], v2_data["id"]):
            row = await VideoErasureTask.get(id=tid)
            await ai_task_executor.run(await AiTask.get(id=row.ai_task_id))

        assert seen_prompts == [
            "自定义提示词 V1：雨夜竹林风声与脚步声",
            "自定义提示词 V2：加强拔剑金属声与远雷声",
        ]

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            versions = (await client.get(f"/api/video-erasure/tasks/{v2_data['id']}/versions")).json()["data"]
            assert [item["id"] for item in versions] == [v1_data["id"], v2_data["id"]]
            assert [item["version_number"] for item in versions] == [1, 2]
            assert versions[1]["status"] == 3

            v1_result_ref = (await VideoErasureTask.get(id=v1_data["id"])).result_media_ref
            assert v1_result_ref

            # Deleting V1 must NOT enqueue the shared source_media_ref while V2 still uses it
            assert (await client.delete(f"/api/video-erasure/tasks/{v1_data['id']}")).status_code == 200
            queued_after_v1 = set(await MediaDeletion.all().values_list("reference", flat=True))
            assert src_rel not in queued_after_v1
            assert v1_result_ref in queued_after_v1

            # Deleting V2 (the last version) now enqueues the shared source_media_ref
            assert (await client.delete(f"/api/video-erasure/tasks/{v2_data['id']}")).status_code == 200
            queued_after_v2 = set(await MediaDeletion.all().values_list("reference", flat=True))
            assert src_rel in queued_after_v2
    finally:
        app.dependency_overrides.clear()


def test_seed_audio_pe_runtime_skill_loader_and_prompt_contract():
    from prompts.seed_audio import (
        clean_optimized_seed_audio_prompt,
        is_generic_default_audio_prompt,
        render_seed_audio_pe_optimization_prompt,
    )
    from services.video_erasure.audio_prompt_agent import SeedAudioPromptSkillLoader

    skill_files = SeedAudioPromptSkillLoader().load_files()
    assert {
        "SKILL.md",
        "references/api-rules.md",
        "references/sound-writing-guide.md",
        "references/troubleshooting.md",
    }.issubset(skill_files.keys())

    assert is_generic_default_audio_prompt("")
    assert is_generic_default_audio_prompt(
        "依据参考视频中的画面动作、空间纵深与节奏补充细腻的材质接触音效与环境底声，修复原音轨瑕疵。"
    )
    assert not is_generic_default_audio_prompt("少年说：“师弟师弟，你看！”")

    sys_zh, usr_zh = render_seed_audio_pe_optimization_prompt(
        skill_files=skill_files,
        user_input="古风烛火夜风，男主说：“终究还是来晚了。”不要音乐。",
        intent_preset="clean_dialogue",
        duration_seconds=26.08,
        output_format="wav",
        sample_rate=24000,
        has_visual_frames=True,
        language="zh",
    )
    assert "seed-audio-1-5-pe/SKILL.md" in sys_zh
    assert "严禁" in sys_zh
    assert "终究还是来晚了" in usr_zh
    assert "26.08" in usr_zh
    assert "24000" in usr_zh

    sys_en, usr_en = render_seed_audio_pe_optimization_prompt(
        skill_files=skill_files,
        user_input="",
        intent_preset="cinematic_bgm",
        duration_seconds=15.0,
        output_format="mp3",
        sample_rate=48000,
        has_visual_frames=False,
        language="en",
    )
    assert "seed-audio-1-5-pe/references/sound-writing-guide.md" in sys_en
    assert "15.0" in usr_en

    dirty = (
        "```\n"
        "本次未能自动升级 seed-audio-1-5-pe，将按当前本地版本继续。\n"
        "总时长 26.08 秒。室内烛火轻微摇曳，说话者以低沉克制的语气说：“终究还是来晚了。”不要音乐。\n"
        "```"
    )
    assert clean_optimized_seed_audio_prompt(dirty) == (
        "总时长 26.08 秒。室内烛火轻微摇曳，说话者以低沉克制的语气说：“终究还是来晚了。”不要音乐。"
    )


async def test_audio_prompt_optimize_endpoint_streams_sse_with_visual_frames_and_records_usage(monkeypatch, tmp_path):
    from types import SimpleNamespace
    from services.video_erasure import audio_prompt_agent as agent_mod

    monkeypatch.setattr(settings, "MEDIA_PATH", str(tmp_path / "media"))
    user = await User.create(username="pe-user")
    team = await Team.create(name="PETeam")
    membership = await TeamMember.create(team=team, user=user, role="creator")
    await top_up(team.id, Decimal("20.00"), operator_user_id=user.id)

    llm_cfg = await AiModelConfig.create(
        task_type=AiTaskTypeEnum.creation_agent.value,
        task_types=[AiTaskTypeEnum.creation_agent.value],
        name="Doubao Vision Agent",
        base_url="https://llm.example/v1",
        api_key="sk-test-llm",
        model="doubao-seed-1-6",
        api_protocol="openai_compatible",
        scope="official",
        is_active=True,
        concurrency=2,
        pricing={
            "type": "text",
            "currency": "CNY",
            "billing_unit": "token",
            "input_price_per_1m": 2.0,
            "output_price_per_1m": 8.0,
            "discount": 1.0,
        },
    )

    src_rel = f"/media/video-erasure/sources/{team.id}/139.mp4"
    src_file = tmp_path / "media" / "video-erasure" / "sources" / str(team.id) / "139.mp4"
    src_file.parent.mkdir(parents=True, exist_ok=True)
    src_file.write_bytes(b"fake-video")

    async def fake_sample_frames(self, ref, *, duration_seconds, ctx):
        assert ref == src_rel
        return [b"\xff\xd8\xff\xe0frame1", b"\xff\xd8\xff\xe0frame2"]

    class FakePublicEvent:
        def __init__(self, event_type: str, delta: str):
            self.type = event_type
            self.delta = delta

    class FakeProtocol:
        def __init__(self, **_kwargs):
            pass

        async def handle_event(self, item):
            yield item

    class FakeStream:
        def __init__(self):
            self.finish_reason = "stop"

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

        def __aiter__(self):
            async def _gen():
                yield FakePublicEvent("THINKING_TEXT_MESSAGE_CONTENT", "观察到屏风烛光与古装青年抚胸静立。")
                yield FakePublicEvent(
                    "TEXT_MESSAGE_CONTENT",
                    "本次未能自动升级 seed-audio-1-5-pe，将按当前本地版本继续。\n",
                )
                yield FakePublicEvent(
                    "TEXT_MESSAGE_CONTENT",
                    "总时长 26.08 秒。古雅室内烛火细微跳动，伴随青年抚胸动作响起轻柔衣料摩擦声，窗外夜风低回，结尾自然收束。",
                )
            return _gen()

        def usage(self):
            return SimpleNamespace(
                requests=1,
                input_tokens=1000,
                output_tokens=200,
                cache_read_tokens=0,
                cache_write_tokens=0,
                input_audio_tokens=0,
                cache_audio_read_tokens=0,
                output_audio_tokens=0,
                details={},
            )

    class FakeClient:
        async def close(self):
            return None

    class FakeModel:
        def __init__(self):
            self.client = FakeClient()

        def request_stream(self, messages, *_args, **_kwargs):
            # Verify both system skill instructions and multimodal BinaryContent frames were passed
            assert len(messages) == 1
            user_parts = [p for p in messages[0].parts if p.__class__.__name__ == "UserPromptPart"]
            assert isinstance(user_parts[0].content, list)
            assert len(user_parts[0].content) == 3  # 1 JSON text + 2 JPEG frames
            return FakeStream()

    monkeypatch.setattr(agent_mod.VideoKeyframeSampler, "sample_frames", fake_sample_frames)
    monkeypatch.setattr(agent_mod, "AGUIEventStream", FakeProtocol)
    monkeypatch.setattr(agent_mod, "configured_model", lambda *_a, **_kw: FakeModel())

    app.dependency_overrides[get_auth_context] = lambda: AuthContext(user=user, membership=membership, team_id=team.id)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.post(
                "/api/video-erasure/audio-prompt/optimize",
                json={
                    "source_media_ref": src_rel,
                    "duration_seconds": 26.08,
                    "intent_preset": "auto_foley",
                    "output_format": "wav",
                    "sample_rate": 24000,
                    "user_prompt": "",
                },
            )
            assert resp.status_code == 200
            events = [
                json.loads(line.removeprefix("data:").strip())
                for line in resp.text.splitlines()
                if line.startswith("data:")
            ]

        types = [e["type"] for e in events]
        assert "step" in types
        assert "thinking" in types
        assert "output" in types
        assert types[-1] == "done"

        done_evt = events[-1]
        assert done_evt["skill"] == "seed-audio-1-5-pe"
        assert done_evt["used_visual_frames"] is True
        assert "本次未能自动升级" not in done_evt["prompt"]
        assert "总时长 26.08 秒" in done_evt["prompt"]
        assert "烛火" in done_evt["prompt"]

        records = await ModelUsageRecord.filter(task_type=AiTaskTypeEnum.prompt_optimization.value)
        assert len(records) == 1
        assert records[0].model_config_id == llm_cfg.id
    finally:
        app.dependency_overrides.clear()


async def test_audio_draft_workbench_right_agent_turn_undo_manual_edit_and_confirm_start(monkeypatch, tmp_path):
    from contextlib import asynccontextmanager
    from types import SimpleNamespace
    from prompts.seed_audio import parse_agent_audio_turn_output, render_seed_audio_agent_turn_prompt
    from services.seed_audio import provider as seed_provider_mod
    from services.seed_audio.media import PreparedSeedVideo
    from services.video_erasure import audio_prompt_agent as agent_mod
    from services.video_erasure.audio_prompt_agent import SeedAudioPromptSkillLoader

    monkeypatch.setattr(settings, "MEDIA_PATH", str(tmp_path / "media"))
    monkeypatch.setattr(seed_provider_mod, "POLL_INTERVAL_SECONDS", 0.01)
    skill_files = SeedAudioPromptSkillLoader().load_files()
    for lang in ("zh", "en"):
        sys_p, usr_p = render_seed_audio_agent_turn_prompt(
            skill_files=skill_files,
            current_prompt="",
            user_message="",
            conversation_history=[],
            auto_initial=True,
            intent_preset="auto_foley",
            initial_wish="古风烛火",
            duration_seconds=20.0,
            output_format="wav",
            sample_rate=48000,
            has_visual_frames=True,
            language=lang,
        )
        assert "<updated_prompt>" in sys_p
        assert "seed-audio-1-5-pe/SKILL.md" in sys_p
        assert "20.0" in usr_p

    parsed_prompt, parsed_reply = parse_agent_audio_turn_output(
        "<updated_prompt>\n总时长 20 秒。室内烛火摇曳，轻柔衣料摩擦声，不要音乐。\n</updated_prompt>\n已根据画面生成提示词。"
    )
    assert parsed_prompt == "总时长 20 秒。室内烛火摇曳，轻柔衣料摩擦声，不要音乐。"
    assert parsed_reply == "已根据画面生成提示词。"

    user = await User.create(username="workbench-audio-user")
    team = await Team.create(name="WorkbenchAudioTeam")
    membership = await TeamMember.create(team=team, user=user, role="creator")
    await top_up(team.id, Decimal("50.00"), operator_user_id=user.id)

    audio_cfg = await AiModelConfig.create(
        task_type=AiTaskTypeEnum.audio_enhancement.value,
        task_types=[AiTaskTypeEnum.audio_enhancement.value],
        name="SeedAudio 1.5",
        base_url="https://platform.example/v1",
        api_key="sk-platform",
        model="doubao-seed-audio-1-5-260309",
        api_protocol="novelvids",
        scope="studio_platform",
        is_active=True,
        is_default=True,
        concurrency=2,
        pricing={
            "type": "audio_enhancement",
            "currency": "CNY",
            "billing_unit": "minute",
            "price_per_minute": 6.0,
            "discount": 1.0,
        },
    )
    llm_cfg = await AiModelConfig.create(
        task_type=AiTaskTypeEnum.creation_agent.value,
        task_types=[AiTaskTypeEnum.creation_agent.value],
        name="gpt-6.3-astra",
        base_url="https://llm.example/v1",
        api_key="sk-test-llm",
        model="gpt-6.3-astra",
        api_protocol="openai_compatible",
        text_api="responses",
        supports_json_output=True,
        scope="official",
        is_active=True,
        is_default=True,
        concurrency=2,
        pricing={
            "type": "text",
            "currency": "CNY",
            "billing_unit": "token",
            "input_price_per_1m": 0.0,
            "output_price_per_1m": 0.0,
            "discount": 1.0,
        },
    )

    src_rel = f"/media/video-erasure/sources/{team.id}/candle-room.mp4"
    src_file = tmp_path / "media" / "video-erasure" / "sources" / str(team.id) / "candle-room.mp4"
    src_file.parent.mkdir(parents=True, exist_ok=True)
    src_file.write_bytes(b"fake-video-bytes")

    async def fake_sample_frames(self, ref, *, duration_seconds, ctx):
        return [b"\xff\xd8\xff\xe0frame1"]

    turn_outputs = [
        (
            "<updated_prompt>\n"
            "总时长 30 秒。古雅室内烛火细微跳动，伴随青年抚胸动作响起轻柔衣料摩擦声，轻柔古琴背景配乐铺底，结尾自然收束。\n"
            "</updated_prompt>\n"
            "已结合视频画面生成第一版声音增强提示词，请在左侧查看确认。"
        ),
        (
            "<updated_prompt>\n"
            "总时长 30 秒。古雅室内烛火细微跳动，伴随青年抚胸动作响起轻柔衣料摩擦声，窗外夜风低回，不要音乐。\n"
            "</updated_prompt>\n"
            "已按你的要求去掉背景配乐并补充窗外夜风声。"
        ),
    ]
    turn_idx = 0

    class FakePublicEvent:
        def __init__(self, event_type: str, delta: str):
            self.type = event_type
            self.delta = delta

    class FakeProtocol:
        def __init__(self, **_kwargs):
            pass

        async def handle_event(self, item):
            yield item

    class FakeStream:
        def __init__(self, text_body: str):
            self.finish_reason = "stop"
            self._text_body = text_body

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

        def __aiter__(self):
            import asyncio

            async def _gen():
                await asyncio.sleep(0.025)
                yield FakePublicEvent("THINKING_TEXT_MESSAGE_CONTENT", "分析画面空间与动作细节。")
                yield FakePublicEvent("TEXT_MESSAGE_CONTENT", self._text_body)
            return _gen()

        def usage(self):
            return SimpleNamespace(
                requests=1,
                input_tokens=500,
                output_tokens=120,
                cache_read_tokens=0,
                cache_write_tokens=0,
                input_audio_tokens=0,
                cache_audio_read_tokens=0,
                output_audio_tokens=0,
                details={},
            )

    class FakeClient:
        async def close(self):
            return None

    class FakeModel:
        def __init__(self):
            self.client = FakeClient()

        def request_stream(self, messages, *_args, **_kwargs):
            nonlocal turn_idx
            text = turn_outputs[min(turn_idx, len(turn_outputs) - 1)]
            turn_idx += 1
            return FakeStream(text)

    @asynccontextmanager
    async def fake_prepare(source_path: Path):
        yield PreparedSeedVideo(
            provider_path=source_path,
            original_path=source_path,
            original_duration=30.0,
            original_width=1080,
            original_height=1920,
            needs_local_remux=False,
        )

    async def fake_resolve_url(_cfg, _team_id, _path):
        return "https://cat-media.invalid/studio-temporary/v1/1/candle-room.mp4"

    async def fake_finalize(_prepared, *, result_video_url, result_audio_url, output_ext):
        out = tmp_path / f"seed-final-{uuid4().hex}{output_ext}"
        out.write_bytes(b"enhanced-audio-mp4")
        return out, 18

    seen_synth_prompts: list[str] = []
    last_req_uuid = ""

    def route(req: httpx.Request) -> httpx.Response:
        nonlocal last_req_uuid
        if req.method == "POST" and req.url.path == "/v1/api/v3/audio/tasks":
            body = json.loads(req.content)
            seen_synth_prompts.append(body["content"][0]["text"])
            last_req_uuid = str(uuid4())
            return httpx.Response(
                200,
                json={"id": f"sa-task-{len(seen_synth_prompts)}"},
                headers={"X-Cat-Request-Id": last_req_uuid},
            )
        if req.method == "GET" and req.url.path.startswith("/v1/api/v3/audio/tasks/sa-task-"):
            return httpx.Response(
                200,
                json={
                    "status": "succeeded",
                    "content": {"video_url": "https://cdn.example/seed-out.mp4"},
                    "usage": {"duration_ms": 30000, "final_duration_ms": 30000},
                },
            )
        if req.method == "GET" and req.url.path == "/v1/requests":
            return httpx.Response(
                200,
                json={
                    "id": last_req_uuid,
                    "model": audio_cfg.model,
                    "status": "completed",
                    "usage": {"duration_ms": 30000},
                    "settlement": {"status": "settled", "amount": "3.000000", "currency": "CNY"},
                    "pricing": audio_cfg.pricing,
                },
            )
        raise AssertionError(f"Unexpected HTTP call: {req.method} {req.url}")

    original_httpx = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: original_httpx(**kw, transport=httpx.MockTransport(route)))
    seen_structured_flags: list[bool] = []

    def fake_configured_model(*_a, **kw):
        seen_structured_flags.append(bool(kw.get("structured_output", True)))
        return FakeModel()

    monkeypatch.setattr("services.video_erasure.enhancers.prepare_seed_audio_video", fake_prepare)
    monkeypatch.setattr("services.video_erasure.enhancers.resolve_seed_input_url", fake_resolve_url)
    monkeypatch.setattr("services.video_erasure.enhancers.finalize_seed_video_output", fake_finalize)
    monkeypatch.setattr(agent_mod.VideoKeyframeSampler, "sample_frames", fake_sample_frames)
    monkeypatch.setattr(agent_mod, "AGUIEventStream", FakeProtocol)
    monkeypatch.setattr(agent_mod, "configured_model", fake_configured_model)
    monkeypatch.setattr(agent_mod, "SSE_KEEPALIVE_SECONDS", 0.01)

    app.dependency_overrides[get_auth_context] = lambda: AuthContext(user=user, membership=membership, team_id=team.id)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # 1. Entry page creates an enhance_audio DRAFT (start_immediately=False) -> zero SeedAudio synthesis charge!
            draft_resp = await client.post(
                "/api/video-erasure/tasks",
                json={
                    "kind": "enhance_audio",
                    "model_config_id": audio_cfg.id,
                    "source_media_ref": src_rel,
                    "source_filename": "candle-room.mp4",
                    "size_bytes": 16,
                    "duration_seconds": 30.0,
                    "width": 1080,
                    "height": 1920,
                    "start_immediately": False,
                    "params": {
                        "intent_preset": "cinematic_bgm",
                        "initial_wish": "古雅烛火屏风",
                        "agent_model_config_id": llm_cfg.id,
                        "output_format": "wav",
                        "sample_rate": 48000,
                    },
                },
            )
            assert draft_resp.status_code == 200
            draft_data = draft_resp.json()["data"]
            task_id = draft_data["id"]
            assert draft_data["stage"] == "draft"
            assert draft_data["status"] == 1
            db_draft = await VideoErasureTask.get(id=task_id)
            assert db_draft.ai_task_id is None
            assert (await Team.get(id=team.id)).balance == Decimal("50.00")

            # 2. Check right-side Agent capabilities
            cap_resp = await client.get("/api/video-erasure/audio-agent/capabilities")
            assert cap_resp.status_code == 200
            assert cap_resp.json()["data"]["enabled"] is True
            assert any(m["id"] == llm_cfg.id for m in cap_resp.json()["data"]["models"])

            # 3. Initial auto-run on entering detail workbench
            run1_resp = await client.post(
                f"/api/video-erasure/tasks/{task_id}/agent/runs",
                json={"auto_initial": True, "current_prompt": ""},
            )
            assert run1_resp.status_code == 200
            assert ": keepalive" in run1_resp.text
            run1_events = [
                json.loads(line.removeprefix("data:").strip())
                for line in run1_resp.text.splitlines()
                if line.startswith("data:")
            ]
            assert any(e["type"] == "prompt_delta" for e in run1_events)
            assert run1_events[-1]["type"] == "done"
            first_prompt = run1_events[-1]["prompt"]
            assert "轻柔古琴背景配乐铺底" in first_prompt
            # Regression guard: configured_model MUST be invoked with structured_output=False
            # so supports_json_output=True + text_api='responses' never locks output into json_object!
            assert seen_structured_flags == [False]

            # 4. Follow-up conversational edit from right-side Agent
            run2_resp = await client.post(
                f"/api/video-erasure/tasks/{task_id}/agent/runs",
                json={"message": "去掉背景配乐，补充窗外夜风", "current_prompt": first_prompt},
            )
            assert run2_resp.status_code == 200
            run2_events = [
                json.loads(line.removeprefix("data:").strip())
                for line in run2_resp.text.splitlines()
                if line.startswith("data:")
            ]
            second_msg = run2_events[-1]["message"]
            second_change_id = second_msg["prompt_change"]["id"]
            assert "不要音乐" in run2_events[-1]["prompt"]

            # 5. Undo the second change -> restores first_prompt
            undo_resp = await client.post(
                f"/api/video-erasure/tasks/{task_id}/agent/changes/{second_change_id}/undo"
            )
            assert undo_resp.status_code == 200
            assert undo_resp.json()["data"]["prompt"] == first_prompt

            # 6. User manually tweaks the prompt in the left/center textarea
            manual_prompt = "总时长 30 秒。用户手动微调后的烛火、抚胸衣料摩擦与窗外夜风声，不要音乐。"
            patch_resp = await client.patch(
                f"/api/video-erasure/tasks/{task_id}/draft",
                json={"prompt": manual_prompt, "sample_rate": 44100},
            )
            assert patch_resp.status_code == 200
            assert patch_resp.json()["data"]["params"]["prompt"] == manual_prompt
            assert "agent_messages" not in patch_resp.json()["data"]["params"]

            # 7. User confirms prompt and clicks Start -> draft transitions in-place to queued & runs SeedAudio!
            start_resp = await client.post(
                f"/api/video-erasure/tasks/{task_id}/start",
                json={"prompt": manual_prompt, "output_format": "wav", "sample_rate": 44100},
            )
            assert start_resp.status_code == 200
            started_v1 = start_resp.json()["data"]
            assert started_v1["id"] == task_id
            assert started_v1["stage"] == "queued"

        row_v1 = await VideoErasureTask.get(id=task_id)
        assert row_v1.ai_task_id is not None
        await ai_task_executor.run(await AiTask.get(id=row_v1.ai_task_id))
        assert seen_synth_prompts == [manual_prompt]
        assert (await Team.get(id=team.id)).balance == Decimal("47.00")

        # 8. Clicking Start again on completed V1 with a tweaked prompt spawns linked V2!
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            v2_prompt = "总时长 30 秒。第二版对比：加入克制古琴尾音。"
            start_v2_resp = await client.post(
                f"/api/video-erasure/tasks/{task_id}/start",
                json={"prompt": v2_prompt, "output_format": "mp3", "sample_rate": 48000},
            )
            assert start_v2_resp.status_code == 200
            v2_data = start_v2_resp.json()["data"]
            assert v2_data["id"] != task_id
            assert v2_data["parent_task_id"] == task_id
            assert v2_data["version_number"] == 2
    finally:
        app.dependency_overrides.clear()
