from io import BytesIO
from uuid import uuid4

import pytest
from fastapi import UploadFile

from exceptions.remake import RemakeError
from models.ai_task import AiTask
from models.chapter import Chapter
from models.novel import Novel
from models.remake_source import RemakeSource
from schemas.remake import RemakeProjectCreate
from services.remake.media import ValidatedRemakeMedia
from services.remake.history_snapshot import HistorySnapshot
from services.remake.projects import RemakeProjectService
from services.remake.uploads import RemakeUploadService
from utils.enums import AiTaskTypeEnum, TaskStatusEnum


class FakeValidator:
    def validate_extension(self, filename):
        return None

    def validate_path(self, path, *, original_filename, mime_type=None):
        return ValidatedRemakeMedia(
            original_filename=original_filename,
            mime_type=mime_type,
            size_bytes=path.stat().st_size,
            duration_seconds=10,
            width=1280,
            height=720,
            container_format="mp4",
            checksum="d" * 64,
        )


class LocalProvider:
    enabled = False
    name = "local"


class CleanupFailingUploadService(RemakeUploadService):
    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self.rollback_calls = 0

    async def rollback_promotion(self, promotion) -> None:
        self.rollback_calls += 1
        await super().rollback_promotion(promotion)
        if self.rollback_calls == 1:
            raise RuntimeError("simulated cleanup failure")


class FakeHistorySnapshotService:
    def __init__(self, *, fail: RemakeError | None = None) -> None:
        self.fail = fail
        self.created: list[tuple[int, int | None]] = []
        self.cleaned: list[HistorySnapshot] = []

    async def create(self, chapter, *, team_id):
        self.created.append((chapter.id, team_id))
        if self.fail is not None:
            raise self.fail
        media = ValidatedRemakeMedia(
            original_filename=f"第{chapter.number}集-历史快照.mp4",
            mime_type="video/mp4",
            size_bytes=12,
            duration_seconds=9,
            width=1080,
            height=1920,
            container_format="mp4",
            checksum="e" * 64,
        )
        return HistorySnapshot(
            storage_provider="local",
            object_key=f"remake/sources/history/{chapter.id}.mp4",
            original_filename=media.original_filename,
            media=media,
            source_novel_id=chapter.novel_id,
            source_chapter_id=chapter.id,
            manifest={
                "source_novel_id": chapter.novel_id,
                "source_chapter_id": chapter.id,
                "components": [{"scene_id": 7, "video_id": 9, "sequence": 1}],
            },
        )

    async def cleanup(self, snapshot):
        self.cleaned.append(snapshot)


async def ready_upload(service: RemakeUploadService, filename: str = "demo.mp4"):
    return await service.stage_local(
        UploadFile(
            filename=filename,
            file=BytesIO(b"video"),
            headers={"content-type": "video/mp4"},
        ),
        team_id=3,
        user_id=5,
    )


def payload(upload_id, *, key=None, name="单视频重制", style_key="realistic-general"):
    return RemakeProjectCreate(
        name=name,
        source_mode="single_upload",
        aspect_ratio="9:16",
        resolution="720p",
        style_key=style_key,
        custom_style_prompt=None,
        idempotency_key=key or uuid4(),
        sources=[{"episode_number": 1, "upload_token": upload_id}],
    )


def history_payload(chapter_id, *, key=None, name="历史视频重制"):
    return RemakeProjectCreate(
        name=name,
        source_mode="history",
        aspect_ratio="9:16",
        resolution="720p",
        style_key="realistic-general",
        custom_style_prompt=None,
        idempotency_key=key or uuid4(),
        sources=[{"source_chapter_id": chapter_id}],
    )


def folder_payload(sources, *, key=None, name="文件夹重制", limit=None):
    return RemakeProjectCreate(
        name=name,
        source_mode="folder_upload",
        shot_duration_max=limit,
        aspect_ratio="9:16",
        resolution="720p",
        style_key="realistic-general",
        custom_style_prompt=None,
        idempotency_key=key or uuid4(),
        sources=sources,
    )


@pytest.mark.asyncio
async def test_single_upload_creation_is_atomic_and_creates_one_decomposition_task(tmp_path, configured_creation_agent):
    upload_service = RemakeUploadService(
        validator=FakeValidator(),
        provider=LocalProvider(),
        media_root=tmp_path,
    )
    upload = await ready_upload(upload_service)
    service = RemakeProjectService(upload_service=upload_service)

    result = await service.create(payload(upload.id), team_id=3, user_id=5)

    novel = await Novel.get(id=result["novel_id"])
    chapter = await Chapter.get(novel=novel)
    source = await RemakeSource.get(novel=novel)
    task = await AiTask.get(id=source.analysis_task_id)
    await upload.refresh_from_db()

    assert novel.workflow_kind == "remake"
    assert novel.total_chapters == 1
    assert chapter.number == 1
    assert source.episode_number == 1
    assert source.object_key.startswith("remake/sources/")
    assert task.task_type == AiTaskTypeEnum.remake_decomposition.value
    assert task.status == TaskStatusEnum.queued.value
    assert task.stage == "queued"
    assert task.request_params["ai_task_id"] == str(task.id)
    assert upload.status == "committed"
    assert (tmp_path / source.object_key).exists()


@pytest.mark.parametrize("style_key", [None, "auto"])
@pytest.mark.asyncio
async def test_auto_style_creates_remake_without_fixed_style_override(
    tmp_path,
    style_key,
    configured_creation_agent,
):
    upload_service = RemakeUploadService(
        validator=FakeValidator(),
        provider=LocalProvider(),
        media_root=tmp_path,
    )
    upload = await ready_upload(upload_service)
    service = RemakeProjectService(upload_service=upload_service)

    result = await service.create(
        payload(upload.id, style_key=style_key, name="AI 自动识别风格重制"),
        team_id=3,
        user_id=5,
    )

    novel = await Novel.get(id=result["novel_id"])
    assert novel.style_key is None
    assert novel.custom_style_prompt is None


@pytest.mark.asyncio
async def test_project_creation_checks_balance_before_committing_media(tmp_path, configured_creation_agent):
    upload_service = RemakeUploadService(
        validator=FakeValidator(),
        provider=LocalProvider(),
        media_root=tmp_path,
    )
    upload = await ready_upload(upload_service)
    calls = []

    async def check_balance(team_id, user_id):
        calls.append((team_id, user_id))

    service = RemakeProjectService(
        upload_service=upload_service,
        balance_checker=check_balance,
    )

    await service.create(payload(upload.id), team_id=3, user_id=5)

    assert calls == [(3, 5)]


@pytest.mark.asyncio
async def test_same_idempotency_key_returns_original_project_and_conflicting_payload_is_rejected(
    tmp_path,
    configured_creation_agent,
):
    upload_service = RemakeUploadService(
        validator=FakeValidator(),
        provider=LocalProvider(),
        media_root=tmp_path,
    )
    upload = await ready_upload(upload_service)
    service = RemakeProjectService(upload_service=upload_service)
    key = uuid4()
    request = payload(upload.id, key=key)

    first = await service.create(request, team_id=3, user_id=5)
    second = await service.create(request, team_id=3, user_id=5)

    assert first == second
    assert await Novel.filter(workflow_kind="remake").count() == 1
    assert await RemakeSource.all().count() == 1

    with pytest.raises(RemakeError) as exc_info:
        await service.create(
            payload(upload.id, key=key, name="不同名称"),
            team_id=3,
            user_id=5,
        )
    assert exc_info.value.error_code == "REMAKE_IDEMPOTENCY_CONFLICT"


@pytest.mark.asyncio
async def test_single_mode_rejects_multiple_or_unowned_uploads(tmp_path):
    upload_service = RemakeUploadService(
        validator=FakeValidator(),
        provider=LocalProvider(),
        media_root=tmp_path,
    )
    upload = await ready_upload(upload_service)
    service = RemakeProjectService(upload_service=upload_service)

    request = payload(upload.id)
    request.sources.append(request.sources[0].model_copy())
    with pytest.raises(RemakeError) as mismatch:
        await service.create(request, team_id=3, user_id=5)
    assert mismatch.value.error_code == "REMAKE_SOURCE_MODE_MISMATCH"

    with pytest.raises(RemakeError) as forbidden:
        await service.create(payload(upload.id), team_id=3, user_id=6)
    assert forbidden.value.error_code == "REMAKE_UPLOAD_NOT_FOUND"


@pytest.mark.asyncio
async def test_history_creation_persists_snapshot_audit_and_uses_source_episode_number(
    tmp_path,
    configured_creation_agent,
):
    source_novel = await Novel.create(name="旧项目", author="作者", team_id=3)
    source_chapter = await Chapter.create(
        novel=source_novel,
        number=4,
        name="第4集",
        content="",
    )
    snapshots = FakeHistorySnapshotService()
    service = RemakeProjectService(history_snapshot_service=snapshots)

    result = await service.create(
        history_payload(source_chapter.id),
        team_id=3,
        user_id=5,
    )

    novel = await Novel.get(id=result["novel_id"])
    chapter = await Chapter.get(novel=novel)
    source = await RemakeSource.get(novel=novel)
    assert novel.description == "重制工坊 · 历史项目"
    assert chapter.number == 4
    assert source.source_kind == "history"
    assert source.storage_provider == "local"
    assert source.source_novel_id == source_novel.id
    assert source.source_chapter_id == source_chapter.id
    assert source.source_video_manifest["components"][0]["video_id"] == 9
    assert snapshots.created == [(source_chapter.id, 3)]


@pytest.mark.asyncio
async def test_history_creation_rejects_cross_team_source_before_snapshot(tmp_path):
    source_novel = await Novel.create(name="其他团队项目", author="作者", team_id=8)
    source_chapter = await Chapter.create(
        novel=source_novel,
        number=1,
        name="第1集",
        content="",
    )
    snapshots = FakeHistorySnapshotService()
    service = RemakeProjectService(history_snapshot_service=snapshots)

    with pytest.raises(RemakeError) as caught:
        await service.create(
            history_payload(source_chapter.id),
            team_id=3,
            user_id=5,
        )

    assert caught.value.error_code == "REMAKE_HISTORY_PROJECT_FORBIDDEN"
    assert caught.value.status_code == 403
    assert snapshots.created == []


@pytest.mark.asyncio
async def test_history_snapshot_is_cleaned_when_project_transaction_fails(tmp_path, configured_creation_agent):
    await Novel.create(name="名称冲突", author="作者", team_id=3)
    source_novel = await Novel.create(name="事务旧项目", author="作者", team_id=3)
    source_chapter = await Chapter.create(
        novel=source_novel,
        number=1,
        name="第1集",
        content="",
    )
    snapshots = FakeHistorySnapshotService()
    service = RemakeProjectService(history_snapshot_service=snapshots)

    with pytest.raises(RemakeError) as caught:
        await service.create(
            history_payload(source_chapter.id, name="名称冲突"),
            team_id=3,
            user_id=5,
        )

    assert caught.value.error_code == "REMAKE_PROJECT_CONFIG_INVALID"
    assert len(snapshots.cleaned) == 1
    assert await RemakeSource.all().count() == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("limit", [None, 45])
async def test_folder_creation_sorts_three_episodes_and_creates_independent_tasks(tmp_path, configured_creation_agent, limit):
    upload_service = RemakeUploadService(
        validator=FakeValidator(),
        provider=LocalProvider(),
        media_root=tmp_path,
    )
    third = await ready_upload(upload_service, "第3集.mp4")
    first = await ready_upload(upload_service, "EP01.mov")
    second = await ready_upload(upload_service, "第2话.mp4")
    service = RemakeProjectService(upload_service=upload_service)

    from models.config import AiModelConfig
    selected = await AiModelConfig.create(name='chosen', model='video-reader', task_type=6,
        supports_json_output=True, base_url='https://example.test', api_key='test', is_active=True)
    result = await service.create(
        folder_payload([
            {"episode_number": 3, "upload_token": third.id},
            {"episode_number": 1, "upload_token": first.id},
            {"episode_number": 2, "upload_token": second.id},
        ], limit=limit).model_copy(update={"model_config_id": selected.id}),
        team_id=3,
        user_id=5,
    )

    assert [item["episode_number"] for item in result["sources"]] == [1, 2, 3]
    assert result["warnings"] == []
    assert await Chapter.filter(novel_id=result["novel_id"]).count() == 3
    assert await RemakeSource.filter(novel_id=result["novel_id"]).count() == 3
    assert len({item["task_id"] for item in result["sources"]}) == 3
    for item in result["sources"]:
        params = (await AiTask.get(id=item["task_id"])).request_params
        assert params["model_config_id"] == selected.id
        assert params["remake_context_version"] == 6
        assert params["remake_batch_shots"] == 1
        assert params["remake_action_memory"] == "timeline"
        assert params["remake_shot_limit"] == (await Novel.get(id=result["novel_id"])).shot_duration_max == (limit or 15)
        assert params["remake_short_storyboard"] is False
        assert params["remake_assets_first"] is True
        assert params["remake_cast_appearances"] is True
        assert params["remake_asset_appearances"] is True
        assert "catalog_seed_task_id" not in params and "remake_deadline_at" not in params
        assert "remake_block_size" not in params
    for upload in (first, second, third):
        await upload.refresh_from_db()
        assert upload.status == "committed"


@pytest.mark.asyncio
async def test_folder_creation_returns_gap_warning_without_blocking(tmp_path, configured_creation_agent):
    upload_service = RemakeUploadService(
        validator=FakeValidator(), provider=LocalProvider(), media_root=tmp_path
    )
    first = await ready_upload(upload_service, "第1集.mp4")
    third = await ready_upload(upload_service, "第3集.mp4")
    service = RemakeProjectService(upload_service=upload_service)

    result = await service.create(
        folder_payload([
            {"episode_number": 3, "upload_token": third.id},
            {"episode_number": 1, "upload_token": first.id},
        ]),
        team_id=3,
        user_id=5,
    )

    assert result["warnings"] == [{
        "code": "REMAKE_EPISODE_GAPS",
        "missing_episode_numbers": [2],
    }]


@pytest.mark.asyncio
async def test_folder_creation_revalidates_filename_episode_and_duplicate_batch(tmp_path):
    upload_service = RemakeUploadService(
        validator=FakeValidator(), provider=LocalProvider(), media_root=tmp_path
    )
    first = await ready_upload(upload_service, "第1集.mp4")
    duplicate = await ready_upload(upload_service, "EP01.mov")
    service = RemakeProjectService(upload_service=upload_service)

    with pytest.raises(RemakeError) as duplicated:
        await service.create(
            folder_payload([
                {"episode_number": 1, "upload_token": first.id},
                {"episode_number": 1, "upload_token": duplicate.id},
            ]),
            team_id=3,
            user_id=5,
        )
    assert duplicated.value.error_code == "REMAKE_EPISODE_DUPLICATED"

    with pytest.raises(RemakeError) as mismatch:
        await service.create(
            folder_payload([{"episode_number": 2, "upload_token": first.id}]),
            team_id=3,
            user_id=5,
        )
    assert mismatch.value.error_code == "REMAKE_SOURCE_MODE_MISMATCH"
    await first.refresh_from_db()
    assert first.status == "ready"


@pytest.mark.asyncio
async def test_folder_transaction_failure_rolls_back_every_promoted_upload(tmp_path, configured_creation_agent):
    await Novel.create(name="多集名称冲突", author="作者", team_id=3, created_by=5)
    upload_service = RemakeUploadService(
        validator=FakeValidator(), provider=LocalProvider(), media_root=tmp_path
    )
    first = await ready_upload(upload_service, "第1集.mp4")
    second = await ready_upload(upload_service, "第2集.mp4")
    original_keys = {first.id: first.object_key, second.id: second.object_key}
    service = RemakeProjectService(upload_service=upload_service)

    with pytest.raises(RemakeError):
        await service.create(
            folder_payload(
                [
                    {"episode_number": 1, "upload_token": first.id},
                    {"episode_number": 2, "upload_token": second.id},
                ],
                name="多集名称冲突",
            ),
            team_id=3,
            user_id=5,
        )

    for upload in (first, second):
        await upload.refresh_from_db()
        assert upload.status == "ready"
        assert upload.object_key == original_keys[upload.id]
        assert (tmp_path / upload.object_key).exists()
    assert await RemakeSource.all().count() == 0


@pytest.mark.asyncio
async def test_cleanup_failure_does_not_mask_transaction_error_or_skip_siblings(tmp_path, configured_creation_agent):
    await Novel.create(name="清理失败名称冲突", author="作者", team_id=3, created_by=5)
    upload_service = CleanupFailingUploadService(
        validator=FakeValidator(), provider=LocalProvider(), media_root=tmp_path
    )
    first = await ready_upload(upload_service, "第1集.mp4")
    second = await ready_upload(upload_service, "第2集.mp4")
    service = RemakeProjectService(upload_service=upload_service)

    with pytest.raises(RemakeError) as caught:
        await service.create(
            folder_payload(
                [
                    {"episode_number": 1, "upload_token": first.id},
                    {"episode_number": 2, "upload_token": second.id},
                ],
                name="清理失败名称冲突",
            ),
            team_id=3,
            user_id=5,
        )

    assert caught.value.error_code == "REMAKE_PROJECT_CONFIG_INVALID"
    assert upload_service.rollback_calls == 2
    for upload in (first, second):
        await upload.refresh_from_db()
        assert upload.status == "ready"
        assert (tmp_path / upload.object_key).exists()


@pytest.mark.asyncio
async def test_one_folder_episode_failure_and_retry_does_not_change_sibling_task(tmp_path, configured_creation_agent):
    upload_service = RemakeUploadService(
        validator=FakeValidator(), provider=LocalProvider(), media_root=tmp_path
    )
    first = await ready_upload(upload_service, "第1集.mp4")
    second = await ready_upload(upload_service, "第2集.mp4")
    service = RemakeProjectService(upload_service=upload_service)
    result = await service.create(
        folder_payload([
            {"episode_number": 1, "upload_token": first.id},
            {"episode_number": 2, "upload_token": second.id},
        ]),
        team_id=3,
        user_id=5,
    )
    failed_source = await RemakeSource.get(id=result["sources"][0]["source_id"])
    sibling_source = await RemakeSource.get(id=result["sources"][1]["source_id"])
    failed_task = await AiTask.get(id=failed_source.analysis_task_id)
    sibling_task_id = sibling_source.analysis_task_id
    failed_task.status = TaskStatusEnum.failed.value
    await failed_task.save(update_fields=["status", "updated_at"])
    failed_source.media_status = "failed"
    await failed_source.save(update_fields=["media_status", "updated_at"])

    retried = await service.retry(failed_source.id, team_id=3, user_id=5)

    await sibling_source.refresh_from_db()
    assert retried["task_id"] != failed_task.id
    assert sibling_source.analysis_task_id == sibling_task_id
    assert (await AiTask.get(id=sibling_task_id)).status == TaskStatusEnum.queued.value


@pytest.mark.asyncio
@pytest.mark.parametrize('media_status', ['failed', 'processing'])
@pytest.mark.parametrize('has_uncertain_clip', [False, True])
@pytest.mark.parametrize("continuity_version", [0, 1])
async def test_failed_decomposition_can_retry_once_with_incremented_attempt(tmp_path, configured_creation_agent, has_uncertain_clip, media_status, continuity_version):
    upload_service = RemakeUploadService(
        validator=FakeValidator(),
        provider=LocalProvider(),
        media_root=tmp_path,
    )
    upload = await ready_upload(upload_service)
    service = RemakeProjectService(upload_service=upload_service)
    created = await service.create(payload(upload.id), team_id=3, user_id=5)
    source = await RemakeSource.get(id=created["sources"][0]["source_id"])
    old_task = await AiTask.get(id=source.analysis_task_id)
    old_task.request_params["remake_deadline_at"] = 1
    if not continuity_version:
        old_task.request_params.pop("remake_context_version")
    await old_task.save(update_fields=["request_params"])
    old_task.status = TaskStatusEnum.failed.value
    await old_task.save(update_fields=["status", "updated_at"])
    source.media_status = media_status
    await source.save(update_fields=["media_status", "updated_at"])

    from models.agent_operation import AgentOperation
    from services.remake.checkpoints import write_scene_manifest
    from unittest.mock import patch
    paths = [tmp_path / f'clip-{index}.mp4' for index in range(4)]
    for path in paths:
        path.write_bytes(b'clip')
    write_scene_manifest(tmp_path, paths, [1.0]*4)
    for key in ('RemakeAssets:1', 'RemakeShot:1', 'RemakeShot:3'):
        await AgentOperation.create(task=old_task, key='model:remake:'+key, state='completed', result={})
    if has_uncertain_clip:
        await AgentOperation.create(task=old_task,key='model:remake:RemakeShot:2',state='uncertain',external=True)
    with patch('services.remake.checkpoints.scene_cache_directory', return_value=tmp_path):
        if continuity_version and has_uncertain_clip:
            with pytest.raises(RemakeError) as error:
                await service.retry(source.id, team_id=3, user_id=5)
            assert error.value.error_code == "REMAKE_AWAITING_RECEIPT"
            await source.refresh_from_db()
            assert source.analysis_task_id == old_task.id
            return
        result = await service.retry(source.id, team_id=3, user_id=5)

    await source.refresh_from_db()
    task = await AiTask.get(id=result["task_id"])
    assert 'remake_deadline_at' not in task.request_params
    assert task.request_params.get('held_shots', []) == []
    assert task.id != old_task.id
    assert (task.stage,task.progress) == ('generating_storyboards', 71)
    assert task.status == TaskStatusEnum.queued.value
    assert task.request_params["attempt"] == 2
    assert task.request_params["ai_task_id"] == str(task.id)
    assert task.request_params["retry_of_task_id"] == str(old_task.id)
    assert task.request_params.get("remake_assets_first") == old_task.request_params.get("remake_assets_first")
    assert source.analysis_task_id == task.id
    assert source.media_status == "ready"

    with pytest.raises(RemakeError) as exc_info:
        await service.retry(source.id, team_id=3, user_id=5)
    assert exc_info.value.error_code == "REMAKE_ANALYSIS_NOT_RETRYABLE"


@pytest.mark.asyncio
async def test_remake_keeps_a_title_already_used_by_a_different_team(tmp_path, configured_creation_agent):
    existing = await Novel.create(name="可复用重制标题", team_id=8, created_by=5)
    upload_service = RemakeUploadService(
        validator=FakeValidator(), provider=LocalProvider(), media_root=tmp_path,
    )
    upload = await ready_upload(upload_service)
    result = await RemakeProjectService(upload_service=upload_service).create(
        payload(upload.id, name="可复用重制标题"), team_id=3, user_id=5,
    )
    created = await Novel.get(id=result["novel_id"])
    assert created.name == existing.name
    assert created.id != existing.id
    assert created.team_id == 3
    assert await Novel.filter(id=existing.id, team_id=8).exists()


@pytest.mark.asyncio
async def test_retry_collects_completed_steps_across_multiple_attempts_without_replaying_failures():
    from models.agent_operation import AgentOperation
    from services.remake.checkpoints import completed_outputs
    scope = dict(remake_source_id=7, chapter_id=9, novel_id=3, team_id=4, user_id=5,
                 prompt_language='zh', model_config_id=20)
    first = await AiTask.create(task_type=6,status=4,request_params=scope)
    second = await AiTask.create(task_type=6,status=4,request_params={**scope,'retry_of_task_id':str(first.id)})
    for task,key,state,value in [
        (first,'RemakeAssets:1','completed','global'), (first,'RemakeShot:1','completed','first'),
        (second,'RemakeShot:2','completed','second'), (second,'RemakeShot:3','failed','partial')]:
        await AgentOperation.create(task=task,key='model:remake:'+key,state=state,result={'value':value})
    retry = {**scope, 'retry_of_task_id':str(second.id)}
    assert await completed_outputs(retry) == {
        'model:remake:RemakeAssets:1':{'value':'global'}, 'model:remake:RemakeShot:1':{'value':'first'},
        'model:remake:RemakeShot:2':{'value':'second'}}
    assert await completed_outputs({**retry, 'remake_source_id':8}) == {}
