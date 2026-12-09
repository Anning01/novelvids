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
