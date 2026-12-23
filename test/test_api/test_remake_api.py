from io import BytesIO
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from models.ai_task import AiTask
from models.chapter import Chapter
from models.novel import Novel
from models.remake_source import RemakeSource
from models.scene import Scene
from models.video import Video
from services.remake.media import ValidatedRemakeMedia
from services.remake.history import RemakeHistoryCatalog
from services.remake.history_snapshot import RemakeHistorySnapshotService
from services.remake.projects import RemakeProjectService
from services.remake.uploads import RemakeUploadService
from utils.enums import AiTaskTypeEnum, TaskStatusEnum, VideoModelTypeEnum


def expected_analysis_model(config):
    return {key: getattr(config, key) for key in (
        "id", "name", "model", "pricing", "group_id", "group_key", "group_name",
        "group_multiplier", "group_description", "is_default",
    )}


@pytest.mark.asyncio
@pytest.mark.parametrize("is_super_admin,selected_team,actor_id,allowed", [
    (True, None, 3, True),
    (True, 2, 3, True),
    (True, 4, 3, False),
    (True, None, 4, False),
    (False, None, 3, False),
])
async def test_retry_uses_source_team_for_global_admin_without_changing_ownership(
    monkeypatch, is_super_admin, selected_team, actor_id, allowed,
):
    from types import SimpleNamespace
    from fastapi import BackgroundTasks, HTTPException
    from auth.deps import AuthContext
    from config import settings
    from exceptions.remake import RemakeError
    import api.remake as remake_api

    monkeypatch.setattr(settings, "AUTH_ENABLED", True)
    project = await Novel.create(name="重试团队上下文", workflow_kind="remake", team_id=2, created_by=3)
    chapter = await Chapter.create(novel=project, number=1, name="第1集", content="")
    previous = await AiTask.create(task_type=6, status=TaskStatusEnum.failed.value, request_params={})
    source = await RemakeSource.create(
        novel=project, chapter=chapter, episode_number=1, source_kind="upload",
        storage_provider="local", object_key="remake/source.mp4", original_filename="source.mp4",
        size_bytes=5, duration_seconds=5, width=720, height=1280, container_format="mp4",
        checksum="a" * 64, media_status="failed", analysis_task=previous, team_id=2, created_by=3,
    )
    balance = AsyncMock()
    monkeypatch.setattr(remake_api, "remake_project_service", RemakeProjectService(balance_checker=balance))
    tasks = BackgroundTasks()
    ctx = AuthContext(user=SimpleNamespace(id=actor_id), team_id=selected_team, is_super_admin=is_super_admin)
    if not allowed:
        with pytest.raises((RemakeError, HTTPException)):
            await remake_api.retry_source(project.id, source.id, tasks, ctx, ctx)
        await source.refresh_from_db()
        assert source.analysis_task_id == previous.id
        assert not tasks.tasks
        return

    result = await remake_api.retry_source(project.id, source.id, tasks, ctx, ctx)
    task = await AiTask.get(id=result.data["task_id"])
    assert task.request_params["team_id"] == 2
    assert task.request_params["user_id"] == actor_id
    balance.assert_awaited_once_with(2, actor_id)
    assert len(tasks.tasks) == 1


@pytest.mark.asyncio
async def test_retry_model_choices_use_project_team_for_unscoped_admin(monkeypatch):
    from types import SimpleNamespace
    from auth.deps import AuthContext
    from config import settings
    from models.config import AiModelConfig
    import api.remake as remake_api

    monkeypatch.setattr(settings, "AUTH_ENABLED", True)
    project = await Novel.create(name="重试团队候选", workflow_kind="remake", team_id=2, created_by=3)
    reader = await AiModelConfig.create(name="project reader", model="team-reader", task_type=6,
        team_id=2, supports_tool_calls=True, base_url="https://example.test", api_key="test", is_active=True)
    ctx = AuthContext(user=SimpleNamespace(id=3), is_super_admin=True)
    result = await remake_api.get_capabilities(ctx, novel_id=project.id)
    assert result.data["analysis_models"] == [expected_analysis_model(reader)]


class FakeValidator:
    def validate_extension(self, filename: str) -> None:
        if Path(filename).suffix.lower() not in {".mp4", ".mov"}:
            from exceptions.remake import RemakeError

            raise RemakeError(
                422,
                "REMAKE_MEDIA_EXTENSION_UNSUPPORTED",
                "来源视频仅支持 MP4 或 MOV 格式",
            )

    def validate_path(self, path, *, original_filename, mime_type=None):
        return ValidatedRemakeMedia(
            original_filename=original_filename,
            mime_type=mime_type,
            size_bytes=path.stat().st_size,
            duration_seconds=18.25,
            width=1080,
            height=1920,
            container_format=Path(original_filename).suffix.lower().lstrip("."),
            checksum="a" * 64,
        )


class LocalProvider:
    enabled = False
    name = "local"


class OssProvider:
    enabled = True
    name = "aliyun"

    def __init__(self, payload: bytes = b"oss-video") -> None:
        self.payload = payload
        self.deleted: list[str] = []

    def sign_form_upload(self, key, content_type, max_size):
        return {
            "url": "https://upload.example.test",
            "fields": {
                "key": key,
                "Content-Type": content_type,
                "policy": "signed",
            },
        }

    async def download_to_file(self, key, destination):
        destination.write_bytes(self.payload)

    async def delete(self, key):
        self.deleted.append(key)


class FakeMerger:
    def merge_paths(self, video_paths, output_path):
        Path(output_path).write_bytes(
            b"".join(Path(path).read_bytes() for path in video_paths)
        )


def install_services(monkeypatch, tmp_path, provider):
    import api.remake as remake_api

    upload_service = RemakeUploadService(
        validator=FakeValidator(),
        provider=provider,
        media_root=tmp_path,
    )
    project_service = RemakeProjectService(upload_service=upload_service)
    monkeypatch.setattr(remake_api, "remake_upload_service", upload_service)
    monkeypatch.setattr(remake_api, "remake_project_service", project_service)
    return upload_service


@pytest.mark.asyncio
async def test_capabilities_are_backend_managed(client):
    from models.config import AiModelConfig
    selected = await AiModelConfig.create(name='分析模型', model='reader', task_type=6,
        supports_json_output=True, base_url='https://example.test', api_key='test', is_active=True)
    response = await client.get("/api/remake/capabilities")
    body = response.json()

    assert body["code"] == 0
    assert expected_analysis_model(selected) in body["data"]["analysis_models"]
    assert body["data"]["shot_duration"] == {"default": 15, "minimum": 1, "maximum": 45}
    assert body["data"]["media"] == {
        "extensions": ["mp4", "mov"],
        "max_bytes": 500 * 1024 * 1024,
        "max_duration_seconds": 1200,
    }
    assert "9:16" in body["data"]["aspect_ratios"]
    assert "720p" in body["data"]["resolutions"]
    assert body["data"]["styles"][0] == {
        "key": "auto",
        "label": "AI 识别风格",
        "category": "auto",
        "source": "system",
        "thumbnail_url": "",
        "feature_image_urls": [],
        "image_prompt_preview": "",
        "video_prompt_preview": "",
    }
    assert ("realistic-general", "写实通用") in [(style["key"], style["label"]) for style in body["data"]["styles"]]
    assert body["data"]["source_modes"]["single_upload"] is True
    assert body["data"]["source_modes"]["history"] is True
    assert body["data"]["source_modes"]["folder_upload"] is True
    assert body["data"]["episode_patterns"] == [
        "第12集", "第12话", "EP12", "E12", "12集"
    ]


@pytest.mark.asyncio
async def test_history_catalog_and_episode_availability_are_exposed(client):
    novel = await Novel.create(name="可重制历史项目", author="作者")
    ready = await Chapter.create(
        novel=novel,
        number=1,
        name="第1集",
        content="",
    )
    ready_scene = await Scene.create(
        chapter=ready,
        sequence=1,
        prompt="镜头",
        duration=5,
    )
    ready_video = await Video.create(
        scene=ready_scene,
        model_type=VideoModelTypeEnum.seedance.value,
        status=TaskStatusEnum.completed.value,
        url="/media/videos/ready.mp4",
        metadata={"size_bytes": 1024},
    )
    ready_scene.metadata = {"workbench": {"activeVideoId": ready_video.id}}
    await ready_scene.save(update_fields=["metadata", "updated_at"])

    pending = await Chapter.create(
        novel=novel,
        number=2,
        name="第2集",
        content="",
    )
    await Scene.create(chapter=pending, sequence=1, prompt="镜头", duration=5)

    projects = await client.get(
        "/api/remake/history/projects",
        params={"keyword": "历史", "page": 1, "page_size": 10},
    )
    project_data = projects.json()["data"]
    assert project_data["items"] == [{
        "id": novel.id,
        "name": novel.name,
        "cover": None,
        "available_episode_count": 1,
    }]
    assert project_data["pagination"]["total"] == 1

    episodes = await client.get(
        f"/api/remake/history/projects/{novel.id}/episodes"
    )
    episode_data = episodes.json()["data"]
    assert episode_data[0]["available"] is True
    assert episode_data[1]["available"] is False
    assert "已完成视频" in episode_data[1]["unavailable_reason"]


@pytest.mark.asyncio
async def test_remake_projects_cannot_be_reused_as_history_sources(client):
    remake = await Novel.create(
        name="已经重制的项目",
        author="作者",
        workflow_kind="remake",
    )
    chapter = await Chapter.create(
        novel=remake,
        number=1,
        name="第1集",
        content="",
    )

    episodes = await client.get(
        f"/api/remake/history/projects/{remake.id}/episodes"
    )
    assert episodes.json()["code"] == 404
    assert episodes.json()["data"]["error_code"] == "REMAKE_HISTORY_PROJECT_NOT_FOUND"

    created = await client.post(
        "/api/remake/projects",
        json={
            "name": "禁止二次套娃",
            "source_mode": "history",
            "aspect_ratio": "9:16",
            "resolution": "720p",
            "style_key": None,
            "custom_style_prompt": None,
            "idempotency_key": "01916f1a-41aa-7000-8000-000000000103",
            "sources": [{"source_chapter_id": chapter.id}],
        },
    )
    assert created.json()["code"] == 422
    assert created.json()["data"]["error_code"] == "REMAKE_HISTORY_EPISODE_UNAVAILABLE"
    assert "short drama projects" in created.json()["message"]


@pytest.mark.asyncio
async def test_history_episode_can_create_project_from_immutable_snapshot(
    client, monkeypatch, tmp_path,
    configured_creation_agent,
):
    import api.remake as remake_api

    novel = await Novel.create(name="待快照旧项目", author="作者")
    chapter = await Chapter.create(
        novel=novel,
        number=3,
        name="第3集",
        content="",
    )
    source_path = tmp_path / "videos" / "old.mp4"
    source_path.parent.mkdir(parents=True, exist_ok=True)
    source_path.write_bytes(b"old-version")
    scene = await Scene.create(chapter=chapter, sequence=1, prompt="镜头", duration=5)
    video = await Video.create(
        scene=scene,
        model_type=VideoModelTypeEnum.seedance.value,
        status=TaskStatusEnum.completed.value,
        url="/media/videos/old.mp4",
        metadata={"size_bytes": source_path.stat().st_size},
    )
    scene.metadata = {"workbench": {"activeVideoId": video.id}}
    await scene.save(update_fields=["metadata", "updated_at"])

    snapshot_service = RemakeHistorySnapshotService(
        catalog=RemakeHistoryCatalog(),
        merger=FakeMerger(),
        validator=FakeValidator(),
        provider=LocalProvider(),
        media_root=tmp_path,
    )
    project_service = RemakeProjectService(
        history_snapshot_service=snapshot_service
    )
    monkeypatch.setattr(remake_api, "remake_project_service", project_service)
    run = AsyncMock()
    monkeypatch.setattr(remake_api.ai_task_executor, "run", run)

    created = await client.post(
        "/api/remake/projects",
        json={
            "name": "API 历史重制",
            "source_mode": "history",
            "aspect_ratio": "9:16",
            "resolution": "720p",
            "style_key": "realistic-general",
            "custom_style_prompt": None,
            "idempotency_key": "01916f1a-41aa-7000-8000-000000000003",
            "sources": [{"source_chapter_id": chapter.id}],
        },
    )

    assert created.json()["code"] == 0, created.text
    source = await RemakeSource.get(
        id=created.json()["data"]["sources"][0]["source_id"]
    )
    snapshot_path = tmp_path / source.object_key
    assert source.source_kind == "history"
    assert source.source_novel_id == novel.id
    assert source.source_chapter_id == chapter.id
    assert snapshot_path.read_bytes() == b"old-version"

    source_path.write_bytes(b"new-version")
    await novel.delete()
    assert snapshot_path.read_bytes() == b"old-version"


@pytest.mark.asyncio
async def test_local_upload_rejects_bad_extension_with_stable_error(
    client, monkeypatch, tmp_path
):
    install_services(monkeypatch, tmp_path, LocalProvider())

    response = await client.post(
        "/api/remake/uploads",
        files={"file": ("demo.avi", BytesIO(b"video"), "video/x-msvideo")},
    )
    body = response.json()

    assert response.status_code == 200
    assert body["code"] == 422
    assert body["data"]["error_code"] == "REMAKE_MEDIA_EXTENSION_UNSUPPORTED"
    assert "traceback" not in response.text.lower()


@pytest.mark.asyncio
async def test_local_upload_create_project_and_read_sources(
    client, monkeypatch, tmp_path,
    configured_creation_agent,
):
    install_services(monkeypatch, tmp_path, LocalProvider())

    uploaded = await client.post(
        "/api/remake/uploads",
        files={"file": ("第1集.mp4", BytesIO(b"video"), "video/mp4")},
    )
    upload_data = uploaded.json()["data"]
    assert upload_data["status"] == "ready"
    assert upload_data["duration_seconds"] == 18.25

    created = await client.post(
        "/api/remake/projects",
        json={
            "name": "API 单视频重制",
            "source_mode": "single_upload",
            "aspect_ratio": "9:16",
            "resolution": "720p",
            "style_key": "realistic-general",
            "custom_style_prompt": None,
            "idempotency_key": "01916f1a-41aa-7000-8000-000000000001",
            "sources": [
                {"episode_number": 1, "upload_token": upload_data["upload_token"]}
            ],
        },
    )
    created_body = created.json()
    assert created_body["code"] == 0
    novel_id = created_body["data"]["novel_id"]
    assert created_body["data"]["entry_path"] == f"/create/remake/{novel_id}/progress"

    project = (await client.get(f"/api/remake/projects/{novel_id}")).json()
    assert project["data"]["workflow_kind"] == "remake"
    assert project["data"]["aspect_ratio"] == "9:16"

    sources = (await client.get(f"/api/remake/projects/{novel_id}/sources")).json()
    assert len(sources["data"]) == 1
    assert sources["data"][0]["episode_number"] == 1
    assert sources["data"][0]["original_filename"] == "第1集.mp4"


@pytest.mark.asyncio
@pytest.mark.parametrize('has_task', [True, False])
async def test_completed_project_progress_is_available_as_snapshot_and_sse(client, has_task):
    novel = await Novel.create(
        name="SSE 重制项目",
        author="重制工坊",
        workflow_kind="remake",
    )
    chapter = await Chapter.create(
        novel=novel,
        number=1,
        name="第1集",
        content="",
    )
    task = await AiTask.create(
        task_type=AiTaskTypeEnum.remake_decomposition.value,
        status=TaskStatusEnum.completed.value,
        stage="completed",
        progress=100,
    ) if has_task else None
    await RemakeSource.create(
        novel=novel,
        chapter=chapter,
        episode_number=1,
        source_kind="upload",
        storage_provider="local",
        object_key="remake/sse.mp4",
        original_filename="第1集.mp4",
        mime_type="video/mp4",
        size_bytes=1024,
        duration_seconds=12,
        width=1080,
        height=1920,
        container_format="mp4",
        checksum="a" * 64,
        media_status="completed",
        analysis_task=task,
    )

    snapshot = await client.get(f"/api/remake/projects/{novel.id}/progress")
    assert snapshot.json()["data"]["aggregate_status"] == "completed"

    events = await client.get(f"/api/remake/projects/{novel.id}/events")
    assert events.headers["content-type"].startswith("text/event-stream")
    assert "event: complete" in events.text
    assert '"overall_progress":100' in events.text


@pytest.mark.asyncio
async def test_oss_policy_finalize_and_release(client, monkeypatch, tmp_path):
    provider = OssProvider()
    install_services(monkeypatch, tmp_path, provider)

    policy = await client.get(
        "/api/remake/uploads/policy",
        params={
            "filename": "第1集.mov",
            "content_type": "video/quicktime",
            "size_bytes": len(provider.payload),
        },
    )
    policy_data = policy.json()["data"]
    assert policy_data["direct"] is True
    assert policy_data["upload_url"] == "https://upload.example.test"
    assert policy_data["fields"]["key"] == policy_data["object_key"]

    finalized = await client.post(
        "/api/remake/uploads/finalize",
        json={
            "object_key": policy_data["object_key"],
            "original_filename": "第1集.mov",
        },
    )
    upload_data = finalized.json()["data"]
    assert upload_data["status"] == "ready"

    released = await client.delete(
        f"/api/remake/uploads/{upload_data['upload_token']}"
    )
    assert released.json()["code"] == 0
    assert provider.deleted == [policy_data["object_key"]]


@pytest.mark.asyncio
async def test_oss_upload_project_normalizes_source_storage_provider(
    client, monkeypatch, tmp_path,
    configured_creation_agent,
):
    provider = OssProvider()
    install_services(monkeypatch, tmp_path, provider)
    policy = (
        await client.get(
            "/api/remake/uploads/policy",
            params={
                "filename": "第1集.mp4",
                "content_type": "video/mp4",
                "size_bytes": len(provider.payload),
            },
        )
    ).json()["data"]
    upload = (
        await client.post(
            "/api/remake/uploads/finalize",
            json={
                "object_key": policy["object_key"],
                "original_filename": "第1集.mp4",
            },
        )
    ).json()["data"]

    created = await client.post(
        "/api/remake/projects",
        json={
            "name": "OSS 单视频重制",
            "source_mode": "single_upload",
            "aspect_ratio": "9:16",
            "resolution": "720p",
            "style_key": "realistic-general",
            "custom_style_prompt": None,
            "idempotency_key": "01916f1a-41aa-7000-8000-000000000004",
            "sources": [{"episode_number": 1, "upload_token": upload["upload_token"]}],
        },
    )

    source = await RemakeSource.get(
        id=created.json()["data"]["sources"][0]["source_id"]
    )
    assert source.storage_provider == "oss"


@pytest.mark.asyncio
async def test_folder_upload_creates_sorted_chapters_and_dispatches_each_task(
    client, monkeypatch, tmp_path,
    configured_creation_agent,
):
    import api.remake as remake_api

    install_services(monkeypatch, tmp_path, LocalProvider())
    run = AsyncMock()
    monkeypatch.setattr(remake_api.ai_task_executor, "run", run)
    uploads = {}
    for filename in ("第3集.mp4", "EP01.mov", "第2话.mp4"):
        response = await client.post(
            "/api/remake/uploads",
            files={"file": (filename, BytesIO(b"video"), "video/mp4")},
        )
        uploads[filename] = response.json()["data"]["upload_token"]

    created = await client.post(
        "/api/remake/projects",
        json={
            "name": "API 文件夹重制",
            "source_mode": "folder_upload",
            "aspect_ratio": "9:16",
            "resolution": "720p",
            "style_key": "realistic-general",
            "custom_style_prompt": None,
            "idempotency_key": "01916f1a-41aa-7000-8000-000000000005",
            "sources": [
                {"episode_number": 3, "upload_token": uploads["第3集.mp4"]},
                {"episode_number": 1, "upload_token": uploads["EP01.mov"]},
                {"episode_number": 2, "upload_token": uploads["第2话.mp4"]},
            ],
        },
    )

    assert created.json()["code"] == 0, created.text
    data = created.json()["data"]
    assert [item["episode_number"] for item in data["sources"]] == [1, 2, 3]
    assert await Chapter.filter(novel_id=data["novel_id"]).count() == 3
    assert run.await_count == 3

    project = (
        await client.get(f"/api/remake/projects/{data['novel_id']}")
    ).json()["data"]
    assert project["aggregate_status"] == "queued"
    assert project["source_summary"] == {
        "total": 3,
        "queued": 3,
        "processing": 0,
        "completed": 0,
        "failed": 0,
    }

    tasks = [await AiTask.get(id=item["task_id"]) for item in data["sources"]]
    tasks[0].status = TaskStatusEnum.completed.value
    tasks[1].status = TaskStatusEnum.failed.value
    tasks[2].status = TaskStatusEnum.running.value
    for task in tasks:
        await task.save(update_fields=["status", "updated_at"])
    partial = (
        await client.get(f"/api/remake/projects/{data['novel_id']}")
    ).json()["data"]
    assert partial["aggregate_status"] == "partial_failed"
    assert partial["source_summary"]["completed"] == 1
    assert partial["source_summary"]["failed"] == 1
    assert partial["source_summary"]["processing"] == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("retry_model", ["legacy", "original", "replacement"])
async def test_create_dispatches_background_decomposition_and_failed_source_can_retry(
    client, monkeypatch, tmp_path,
    configured_creation_agent, retry_model,
):
    import api.remake as remake_api
    from models.agent_operation import AgentOperation
    from models.config import AiModelConfig
    from services.remake.checkpoints import completed_outputs

    install_services(monkeypatch, tmp_path, LocalProvider())
    run = AsyncMock()
    monkeypatch.setattr(remake_api.ai_task_executor, "run", run)
    uploaded = await client.post(
        "/api/remake/uploads",
        files={"file": ("第1集.mp4", BytesIO(b"video"), "video/mp4")},
    )
    upload_token = uploaded.json()["data"]["upload_token"]

    reader = await AiModelConfig.create(name="reader", model="video-reader", task_type=6,
        supports_json_output=True, base_url="https://example.test", api_key="test", is_active=True)
    selection = {} if retry_model == "legacy" else {"model_config_id": reader.id}
    created = await client.post(
        "/api/remake/projects",
        json={
            "name": "后台拆解 API",
            "source_mode": "single_upload",
            "aspect_ratio": "9:16",
            "resolution": "720p",
            "style_key": "realistic-general",
            "custom_style_prompt": None,
            "idempotency_key": "01916f1a-41aa-7000-8000-000000000002",
            "sources": [{"episode_number": 1, "upload_token": upload_token}],
            **selection,
        },
    )

    assert created.json()["code"] == 0
    first_task = run.await_args.args[0]
    source = await RemakeSource.get(id=created.json()["data"]["sources"][0]["source_id"])
    first_task.status = TaskStatusEnum.failed.value
    await first_task.save(update_fields=["status", "updated_at"])
    source.media_status = "failed"
    await source.save(update_fields=["media_status", "updated_at"])

    retry_url = f"/api/remake/projects/{source.novel_id}/sources/{source.id}/retry"
    progress = await client.get(f"/api/remake/projects/{source.novel_id}/progress")
    assert progress.json()["data"]["sources"][0]["task"]["model_config_id"] == selection.get("model_config_id")
    await AgentOperation.create(task=first_task, key="model:remake:RemakeShot:1", state="completed",
                                result={"prompt": "保留已完成分镜"})
    if retry_model == "replacement":
        await AiModelConfig.filter(id=reader.id).update(task_types=[1, 7])
        foreign = await AiModelConfig.create(name="other team", model="team-reader", task_type=6,
            team_id=8, supports_tool_calls=True, base_url="https://example.test", api_key="test", is_active=True)
        for request in ({}, {"json": {"model_config_id": foreign.id}}):
            rejected = (await client.post(retry_url, **request)).json()
            assert rejected["data"]["error_code"] == "REMAKE_MODEL_UNAVAILABLE"
        await source.refresh_from_db()
        assert source.analysis_task_id == first_task.id
        assert run.await_count == 1
        replacement = await AiModelConfig.create(name="replacement", model="new-reader", task_type=6,
            supports_json_output=True, base_url="https://example.test", api_key="test", is_active=True)
        selection = {"model_config_id": replacement.id}
        retried = await client.post(retry_url, json=selection)
    else:
        retried = await client.post(retry_url)

    assert retried.json()["code"] == 0
    assert run.await_count == 2
    second_task = run.await_args.args[0]
    assert second_task.id != first_task.id
    assert second_task.request_params["attempt"] == 2
    assert second_task.request_params.get("model_config_id") == selection.get("model_config_id")
    assert second_task.request_params["assistant_model_config_id"] == configured_creation_agent.id
    assert (await completed_outputs(second_task.request_params))["model:remake:RemakeShot:1"] == {"prompt": "保留已完成分镜"}
    assert await AiTask.filter(id=second_task.id).exists()


@pytest.mark.asyncio
async def test_stream_publishes_clip_changes_even_when_timestamp_does_not_change(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from api.remake import stream_project_progress
    from auth.deps import AuthContext
    base = {"updated_at": "same-time", "aggregate_status": "processing", "terminal": False,
            "overall_progress": 73, "sources": [{"completed_clips": 57}]}
    changed = {**base, "sources": [{"completed_clips": 58}]}
    terminal = {**changed, "aggregate_status": "failed", "terminal": True}
    monkeypatch.setattr("api.remake._get_remake_novel", AsyncMock(return_value=SimpleNamespace()))
    monkeypatch.setattr("api.remake.remake_progress_service.snapshot",
                        AsyncMock(side_effect=[base, base, changed, terminal]))
    monkeypatch.setattr("api.remake.asyncio.sleep", AsyncMock())
    response = await stream_project_progress(2, SimpleNamespace(is_disconnected=AsyncMock(return_value=False)), AuthContext())
    events = [item async for item in response.body_iterator if not item.startswith(":")]
    assert len(events) == 3
    assert '"completed_clips":57' in events[0]
    assert '"completed_clips":58' in events[1]
    assert "event: terminal" in events[2]


@pytest.mark.asyncio
async def test_remake_upload_policy_supports_both_aliyun_oss_post_and_cloudflare_r2_put(
    client, tmp_path, monkeypatch,
):
    import api.remake as remake_api
    from config import settings
    from services.oss.aliyun import AliyunProvider
    from services.oss.base import _build_provider
    from services.oss.s3 import S3Provider
    from services.remake.materializer import RemakeMediaMaterializer

    aliyun = AliyunProvider(
        bucket="my-oss-bucket",
        endpoint="oss-cn-beijing.aliyuncs.com",
        internal_endpoint="oss-cn-beijing-internal.aliyuncs.com",
        public_base="https://oss-cdn.example.com",
        access_key_id="ali-ak",
        access_key_secret="ali-sk",
    )
    monkeypatch.setattr(
        remake_api,
        "remake_upload_service",
        RemakeUploadService(validator=FakeValidator(), provider=aliyun, media_root=tmp_path),
    )
    oss_res = await client.get(
        "/api/remake/uploads/policy",
        params={"filename": "ep01.mp4", "content_type": "video/mp4", "size_bytes": 1048576},
    )
    oss_data = oss_res.json()["data"]
    assert oss_data["direct"] is True
    assert oss_data["provider"] == "aliyun"
    assert oss_data["method"] == "POST"
    assert oss_data["upload_url"] == "https://my-oss-bucket.oss-cn-beijing.aliyuncs.com"
    assert oss_data["fields"]["OSSAccessKeyId"] == "ali-ak"
    assert oss_data["fields"]["key"] == oss_data["object_key"]

    r2 = S3Provider(
        endpoint="https://acct123.r2.cloudflarestorage.com",
        bucket="my-r2-bucket",
        access_key_id="r2-ak",
        secret_access_key="r2-sk",
        region="auto",
        public_base="https://r2-cdn.example.com",
    )
    monkeypatch.setattr(
        remake_api,
        "remake_upload_service",
        RemakeUploadService(validator=FakeValidator(), provider=r2, media_root=tmp_path),
    )
    r2_res = await client.get(
        "/api/remake/uploads/policy",
        params={"filename": "ep02.mp4", "content_type": "video/mp4", "size_bytes": 2097152},
    )
    r2_data = r2_res.json()["data"]
    assert r2_data["direct"] is True
    assert r2_data["provider"] == "s3"
    assert r2_data["method"] == "PUT"
    assert r2_data["headers"] == {"Content-Type": "video/mp4"}
    assert r2_data["fields"] == {}
    assert "acct123.r2.cloudflarestorage.com/my-r2-bucket/remake/sources/" in r2_data["upload_url"]
    assert "X-Amz-Signature=" in r2_data["upload_url"]

    # RemakeMediaMaterializer accepts 's3' storage_provider records
    async def fake_download(key: str, dest: Path) -> None:
        dest.write_bytes(b"fake-mp4-data")

    monkeypatch.setattr(r2, "download_to_file", fake_download)
    materializer = RemakeMediaMaterializer(media_root=tmp_path, provider=r2)
    from types import SimpleNamespace
    source_path = await materializer.materialize(
        SimpleNamespace(
            storage_provider="s3",
            object_key=r2_data["object_key"],
            original_filename="ep02.mp4",
        ),
        tmp_path / "work",
    )
    assert source_path.read_bytes() == b"fake-mp4-data"

    # Env-based R2 startup builder works when DEPLOYMENT_ROLE != 'studio'
    monkeypatch.setattr(settings, "DEPLOYMENT_ROLE", "commercial")
    monkeypatch.setattr(settings, "OSS_PROVIDER", "r2")
    monkeypatch.setattr(settings, "S3_ENDPOINT", "https://acct123.r2.cloudflarestorage.com")
    monkeypatch.setattr(settings, "S3_BUCKET", "my-r2-bucket")
    monkeypatch.setattr(settings, "S3_ACCESS_KEY_ID", "r2-ak")
    monkeypatch.setattr(settings, "S3_SECRET_ACCESS_KEY", "r2-sk")
    built = _build_provider()
    assert isinstance(built, S3Provider)
    assert built.is_cloudflare_r2 is True
