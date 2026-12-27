from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import httpx
import pytest

from controllers.video import VideoController, video_controller
from models.video import Video
from schemas.video import VideoGenerateRequest, VideoOut
from services.video import recovery
from services.video.reconciler import VideoTaskReconciler
from test.test_controllers.test_video_controller import _create_scene_with_config
from utils.enums import TaskStatusEnum


async def accepted(*, metadata=None, status=2):
    from models.scene import Scene
    from models.config import AiModelConfig
    scene, config = await Scene.first(), await AiModelConfig.first()
    if scene is None:
        scene, config = await _create_scene_with_config()
    video = await Video.create(scene=scene, model_type=1, external_task_id="accepted-task", status=status,
                               metadata={"model_config_id": config.id, **(metadata or {})})
    return video


def completed():
    return {"status": TaskStatusEnum.completed, "url": "https://cdn.example/video.mp4", "metadata": {"duration": 6}}


@pytest.mark.asyncio
@pytest.mark.parametrize("remaining", [-1, 0, 1])
async def test_recovery_stops_at_original_seven_day_deadline(monkeypatch, remaining):
    now = datetime.now(timezone.utc)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return now

    monkeypatch.setattr("controllers.video.datetime", Clock)
    monkeypatch.setattr(recovery, "datetime", Clock)
    video = await accepted(metadata={"recovery_deadline_at": (now + timedelta(days=365)).isoformat()})
    await Video.filter(id=video.id).update(created_at=now - recovery.RECOVERY_WINDOW + timedelta(seconds=remaining))
    generator = AsyncMock()
    generator.query.return_value = completed()
    monkeypatch.setattr("controllers.video.get_generator", lambda _: generator)
    download = AsyncMock(return_value="/media/videos/saved.mp4")
    monkeypatch.setattr("controllers.video._download_video", download)
    result = await video_controller.query_status(video.id)
    if remaining > 0:
        assert result.status == 3 and result.url
        generator.query.assert_awaited_once()
    else:
        assert result.status == 4 and result.metadata["sync_state"] == "expired"
        assert "费用单独核对" in result.metadata["error"]
        generator.query.assert_not_awaited()
        download.assert_not_awaited()
        await video_controller.query_status(video.id)
        generator.query.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [3, 4, 5])
async def test_confirmed_terminal_tasks_never_query_or_download_again(monkeypatch, status):
    video = await accepted(status=status, metadata={"provider_terminal": True})
    factory = AsyncMock()
    monkeypatch.setattr("controllers.video.get_generator", factory)
    for _ in range(2):
        assert (await video_controller.query_status(video.id)).status == status
    factory.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [TaskStatusEnum.failed, TaskStatusEnum.cancelled])
async def test_provider_terminal_response_immediately_ends_recovery(monkeypatch, status):
    video = await accepted()
    generator = AsyncMock()
    generator.query.return_value = {"status": status, "url": None, "metadata": {"error": "confirmed terminal"}}
    monkeypatch.setattr("controllers.video.get_generator", lambda _: generator)
    download = AsyncMock()
    monkeypatch.setattr("controllers.video._download_video", download)
    first = await video_controller.query_status(video.id)
    assert first.status == status.value and first.metadata["provider_terminal"] is True
    await VideoController().query_status(video.id)
    generator.query.assert_awaited_once()
    download.assert_not_awaited()


@pytest.mark.asyncio
async def test_successful_cloud_result_retries_only_download_and_keeps_original_deadline(monkeypatch):
    video = await accepted()
    generator = AsyncMock()
    generator.query.return_value = completed()
    monkeypatch.setattr("controllers.video.get_generator", lambda _: generator)
    download = AsyncMock(side_effect=[OSError("disk full"), "/media/videos/recovered.mp4"])
    monkeypatch.setattr("controllers.video._download_video", download)
    first = await video_controller.query_status(video.id)
    assert first.status == 2 and first.metadata["cloud_generation_status"] == "completed"
    assert first.metadata["download_retry_pending"]
    assert "cloud_result" not in VideoOut.model_validate(first).metadata
    original_deadline = first.metadata["recovery_deadline_at"]
    # An ordinary refresh cannot bypass backoff.
    await video_controller.query_status(video.id)
    assert download.await_count == 1
    await first.refresh_from_db()
    metadata = {**first.metadata, "recovery_next_check_at": datetime.now(timezone.utc).isoformat()}
    await Video.filter(id=video.id).update(metadata=metadata)
    second = await VideoController().query_status(video.id)
    assert second.status == 3 and second.url == "/media/videos/recovered.mp4"
    assert second.metadata["recovery_deadline_at"] == original_deadline
    generator.query.assert_awaited_once()
    assert download.await_count == 2
    assert "cloud_result" not in VideoOut.model_validate(second).metadata


@pytest.mark.asyncio
async def test_historical_false_failure_recovers_but_real_failure_and_cancel_do_not(monkeypatch):
    false_failure = await accepted(status=4, metadata={"submission_uncertain": True})
    real_failure = await accepted(status=4, metadata={"provider_terminal": True, "submission_uncertain": True})
    cancelled = await accepted(status=5, metadata={"submission_uncertain": True})
    old = await accepted(status=4, metadata={"submission_uncertain": True})
    await Video.filter(id=old.id).update(created_at=datetime.now(timezone.utc) - timedelta(days=8))
    query = AsyncMock()
    worker = VideoTaskReconciler(query)
    assert await worker.reconcile_once() == 1
    query.assert_awaited_once_with(false_failure.id)
    assert (await Video.get(id=false_failure.id)).status == 1
    assert (await Video.get(id=real_failure.id)).status == 4
    assert (await Video.get(id=cancelled.id)).status == 5
    assert (await Video.get(id=old.id)).status == 4


@pytest.mark.asyncio
async def test_lost_native_cat_response_recovers_same_request_without_second_post(monkeypatch):
    from uuid import uuid4

    monkeypatch.setattr("config.settings.STUDIO_PLATFORM_BASE_URL", "https://cat.example/v1")
    scene, config = await _create_scene_with_config(base_url="https://cat.example/v1")
    config.api_key, config.model = "nv_fixture", "nv-20"
    await config.save()
    requests = []
    real_client = httpx.AsyncClient

    def respond(request):
        requests.append(request)
        if request.method == "POST":
            raise httpx.ReadTimeout("response lost", request=request)
        assert request.url.path.startswith("/v1/videos/req-")
        return httpx.Response(200, json={"id": str(uuid4()), "status": "completed",
            "metadata": {"url": "https://cdn.example/video.mp4", "duration": 6}})

    def client(**options):
        options["transport"] = httpx.MockTransport(respond)
        return real_client(**options)

    monkeypatch.setattr(httpx, "AsyncClient", client)
    monkeypatch.setattr("controllers.video._download_video", AsyncMock(return_value="/media/videos/cat.mp4"))
    video = await video_controller._submit_generation(VideoGenerateRequest(scene_id=scene.id, model_config_id=config.id))
    assert video.status == 1 and video.metadata["submission_uncertain"]
    key = video.metadata["platform_request_key"]
    assert requests[0].headers["Idempotency-Key"] == key
    assert video.external_task_id == "req-" + key
    result = await video_controller.query_status(video.id)
    assert result.status == 3 and result.url
    await video_controller.query_status(video.id)
    assert [request.method for request in requests] == ["POST", "GET"]


@pytest.mark.asyncio
async def test_request_not_found_is_uncertain_and_uses_backoff(monkeypatch):
    from models.config import AiModelConfig
    from services.video.base import VideoProviderError

    video = await accepted()
    config = await AiModelConfig.get(id=video.metadata["model_config_id"])
    config.api_protocol = "novelvids"
    await config.save()
    generator = AsyncMock()
    generator.query.side_effect = VideoProviderError("暂未查到原请求", status_code=404)
    monkeypatch.setattr("controllers.video.get_generator", lambda _: generator)
    with pytest.raises(Exception):
        await video_controller.query_status(video.id)
    pending = await Video.get(id=video.id)
    assert pending.status == 2 and pending.metadata["recovery_next_check_at"]
    await video_controller.query_status(video.id)
    generator.query.assert_awaited_once()


@pytest.mark.asyncio
async def test_different_workers_share_lease_and_cancellation_wins_download(monkeypatch):
    video = await accepted()
    generator = AsyncMock()
    generator.query.return_value = completed()
    monkeypatch.setattr("controllers.video.get_generator", lambda _: generator)
    second_worker = VideoController()

    async def download(*args, **kwargs):
        current = await second_worker.query_status(video.id)
        assert current.status == 2
        await Video.filter(id=video.id).update(status=5)
        return "/media/videos/cancelled.mp4"

    monkeypatch.setattr("controllers.video._download_video", download)
    result = await video_controller.query_status(video.id)
    assert result.status == 5 and result.url is None
    generator.query.assert_awaited_once()


@pytest.mark.asyncio
async def test_background_scan_does_not_starve_due_tasks_behind_backoff():
    future = datetime.now(timezone.utc) + timedelta(hours=1)
    await accepted(metadata={"recovery_next_check_at": future.isoformat()})
    due = await accepted()
    query = AsyncMock()
    worker = VideoTaskReconciler(query, batch_size=1)
    assert await worker.reconcile_once() == 0
    assert await worker.reconcile_once() == 1
    query.assert_awaited_once_with(due.id)


@pytest.mark.asyncio
async def test_native_cat_receipt_id_is_saved_before_submit_returns(monkeypatch):
    from uuid import uuid4

    monkeypatch.setattr("config.settings.STUDIO_PLATFORM_BASE_URL", "https://cat.example/v1")
    scene, config = await _create_scene_with_config(base_url="https://cat.example/v1")
    config.api_key, config.model = "nv_fixture", "nv-20"
    await config.save()
    identifier = str(uuid4())
    real_client = httpx.AsyncClient
    requests = []

    def respond(request):
        requests.append(request)
        return httpx.Response(200, json={"id": identifier}, headers={"X-Cat-Request-Id": identifier})

    def client(**options):
        options["transport"] = httpx.MockTransport(respond)
        return real_client(**options)

    monkeypatch.setattr(httpx, "AsyncClient", client)
    video = await video_controller._submit_generation(VideoGenerateRequest(scene_id=scene.id, model_config_id=config.id))
    assert video.metadata["platform_request_id"] == video.external_task_id == identifier
    assert requests[0].headers["idempotency-key"] == video.metadata["platform_request_key"]


@pytest.mark.asyncio
async def test_original_platform_connection_must_not_be_replaced_during_recovery(monkeypatch):
    video = await accepted(metadata={"platform_base_url": "https://original.example/v1"})
    factory = AsyncMock()
    monkeypatch.setattr("controllers.video.get_generator", factory)
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as error:
        await video_controller.query_status(video.id)
    assert error.value.status_code == 409
    factory.assert_not_called()
    assert (await Video.get(id=video.id)).status == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("status,operation,expected", [(4, "video", 2), (5, "video", 5), (4, "video_batch", 4)])
async def test_recovery_restores_only_original_uncertain_media_wait(status, operation, expected):
    from models.ai_task import AiTask

    video = await accepted(metadata={"recovery_from_uncertain": True})
    task = await AiTask.create(task_type=4, status=status, stage="needs_review",
        request_params={"workflow_version": "agent-skills-v1", "operation": operation, "video_id": video.id})
    video.metadata["agent_run_id"] = str(task.id)
    await recovery.resume_waiting_parent(video)
    await task.refresh_from_db()
    assert task.status == expected
    if expected == 2:
        assert task.stage == "waiting_media" and task.response_data == {"video_id": video.id}


@pytest.mark.asyncio
async def test_cancelled_parent_batch_does_not_resume_paid_continuations():
    from models.ai_task import AiTask

    video = await accepted(metadata={"recovery_from_uncertain": True})
    parent = await AiTask.create(task_type=4, status=5)
    child = await AiTask.create(task_type=4, status=4, stage="needs_review",
        request_params={"workflow_version": "agent-skills-v1", "operation": "video", "video_id": video.id,
                        "parent_task_id": str(parent.id)})
    video.metadata["agent_run_id"] = str(child.id)
    await recovery.resume_waiting_parent(video)
    await child.refresh_from_db()
    assert child.status == 4


@pytest.mark.asyncio
@pytest.mark.parametrize("headers", [{"content-type": "text/html"}, {"content-type": "video/mp4", "content-length": "100"}])
async def test_invalid_download_never_replaces_saved_video(monkeypatch, tmp_path, headers):
    from controllers.video import _download_video
    directory = tmp_path / "videos"
    directory.mkdir()
    saved = directory / "42.mp4"
    saved.write_bytes(b"previous valid video")
    real_client = httpx.AsyncClient
    monkeypatch.setattr("controllers.video.settings.MEDIA_PATH", str(tmp_path))
    monkeypatch.setattr(httpx, "AsyncClient", lambda **options: real_client(
        **options, transport=httpx.MockTransport(lambda _: httpx.Response(200, content=b"bad", headers=headers))))
    with pytest.raises(ValueError):
        await _download_video("https://cdn.example/video.mp4", 42, keep_local=True)
    assert saved.read_bytes() == b"previous valid video"
    assert list(directory.iterdir()) == [saved]


@pytest.mark.asyncio
async def test_interrupted_video_download_resumes_from_partial_file_with_http_range(monkeypatch, tmp_path):
    from controllers.video import _download_video

    full_payload = b"ftypisom" + b"A" * 2048 + b"B" * 3072
    split_at = 2056
    monkeypatch.setattr("controllers.video.settings.MEDIA_PATH", str(tmp_path))
    monkeypatch.setattr("services.video.duration.measure_video_duration", lambda _path: 30.0)
    monkeypatch.setattr(
        "controllers.video.video_poster_service.extract_file_and_store",
        AsyncMock(return_value={"poster_url": "/media/videos/posters/99-preview.webp"}),
    )

    real_client = httpx.AsyncClient
    seen_ranges: list[str | None] = []
    attempt = 0

    class InterruptedStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield full_payload[:split_at]
            raise httpx.ReadTimeout("stream stalled mid-transfer")

    def respond(request: httpx.Request) -> httpx.Response:
        nonlocal attempt
        attempt += 1
        range_header = request.headers.get("Range")
        seen_ranges.append(range_header)
        if attempt == 1:
            return httpx.Response(
                200,
                headers={"content-type": "video/mp4", "content-length": str(len(full_payload))},
                stream=InterruptedStream(),
            )
        assert range_header == f"bytes={split_at}-"
        tail = full_payload[split_at:]
        return httpx.Response(
            206,
            content=tail,
            headers={
                "content-type": "video/mp4",
                "content-length": str(len(tail)),
                "content-range": f"bytes {split_at}-{len(full_payload) - 1}/{len(full_payload)}",
            },
        )

    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **options: real_client(**options, transport=httpx.MockTransport(respond)),
    )

    with pytest.raises(httpx.ReadTimeout):
        await _download_video("https://cdn.example/large-30s.mp4", 99, keep_local=True)

    part_file = tmp_path / "videos" / ".99.mp4.part"
    assert part_file.is_file() and part_file.stat().st_size == split_at

    url, posters = await _download_video("https://cdn.example/large-30s.mp4", 99, keep_local=True)
    saved_file = tmp_path / "videos" / "99.mp4"
    assert url == "/media/videos/99.mp4"
    assert posters["duration_seconds"] == 30.0
    assert saved_file.read_bytes() == full_payload
    assert not part_file.exists()
    assert seen_ranges == [None, f"bytes={split_at}-"]


@pytest.mark.asyncio
async def test_crash_after_saving_result_retains_settlement_receipt_without_requerying_provider(monkeypatch):
    from models.ai_task import AiTask
    from models.agent_operation import AgentOperation

    video = await accepted()
    task = await AiTask.create(task_type=4, status=2, stage="waiting_media", request_params={"video_id": video.id})
    await Video.filter(id=video.id).update(metadata={**video.metadata, "agent_run_id": str(task.id)})
    generator = AsyncMock()
    generator.query.return_value = completed()
    monkeypatch.setattr("controllers.video.get_generator", lambda _: generator)
    download = AsyncMock(return_value="/media/videos/settled.mp4")
    monkeypatch.setattr("controllers.video._download_video", download)
    settle = AsyncMock(side_effect=RuntimeError("simulated worker crash"))
    monkeypatch.setattr("services.creation_agent.video_settlement.settle_video", settle)
    with pytest.raises(RuntimeError, match="simulated worker crash"):
        await video_controller.query_status(video.id)
    saved = await Video.get(id=video.id)
    assert saved.status == 3 and saved.url and saved.metadata["billing_pending"]
    assert saved.metadata["provider_accounting"]["status"] == 3
    assert await AgentOperation.filter(task=task, key="billing:video", state="pending").exists()
    settle.side_effect = None
    await VideoController().query_status(video.id)
    generator.query.assert_awaited_once()
    download.assert_awaited_once()
    assert settle.await_count == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("lost_response", [False, True])
async def test_late_submission_response_cannot_overwrite_result_already_recovered_in_background(monkeypatch, lost_response):
    from services.video.base import VideoProviderError

    monkeypatch.setattr("config.settings.STUDIO_PLATFORM_BASE_URL", "https://cat.example/v1")
    scene, config = await _create_scene_with_config(base_url="https://cat.example/v1")
    config.api_key = "nv_fixture"
    await config.save()
    generator = AsyncMock()

    async def submit(**options):
        video = await Video.get(id=options["billing_video_id"])
        await Video.filter(id=video.id).update(status=3, url="/media/videos/already-recovered.mp4",
            metadata={**video.metadata, "submission_pending": False, "cloud_generation_status": "completed", "sync_state": "completed"})
        if lost_response:
            raise VideoProviderError("response lost", submission_uncertain=True)
        return "accepted-task"

    generator.submit.side_effect = submit
    monkeypatch.setattr("controllers.video.get_generator", lambda _: generator)
    video = await video_controller._submit_generation(VideoGenerateRequest(scene_id=scene.id, model_config_id=config.id))
    assert video.status == 3 and video.url == "/media/videos/already-recovered.mp4"
    await VideoController().query_status(video.id)
    generator.query.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("code", ["video_submit_failed", "gateway_timeout"])
async def test_platform_502_distinguishes_rejection_from_lost_ack(monkeypatch, code):
    from uuid import uuid4
    from models.studio_call import StudioCall
    from models.usage_record import ModelUsageRecord

    scene, config = await _create_scene_with_config(api_protocol="novelvids", base_url="https://platform.example/v1")
    requests = []
    trace = str(uuid4())

    def respond(request):
        requests.append(request.method)
        return httpx.Response(502, headers={"X-Cat-Request-Id": trace},
                              json={"error": {"code": code, "message": "internal-trace-only"}})

    client = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: client(**{**kw, "transport": httpx.MockTransport(respond)}))
    video = await video_controller._submit_generation(VideoGenerateRequest(scene_id=scene.id, model_config_id=config.id))
    call = await StudioCall.get(request_key=video.metadata["platform_request_key"])
    ledger = await ModelUsageRecord.get(id=call.usage_record_id)
    if code == "video_submit_failed":
        assert video.status == 4 and not video.external_task_id
        assert video.metadata["error"] and "internal-trace-only" not in video.metadata["error"]
        assert call.state == "rejected" and call.platform_request_id is None
        assert ledger.status == 4 and ledger.settlement_status == "settled" and ledger.local_charge == 0
        assert (await video_controller.query_status(video.id)).status == 4
    else:
        assert video.status == 1 and video.external_task_id == "req-" + str(call.request_key)
        assert call.state == "pending" and str(call.platform_request_id) == trace
    assert requests == ["POST"]


@pytest.mark.asyncio
@pytest.mark.parametrize("confirmed", [False, True])
async def test_only_unacknowledged_requests_stop_after_repeated_missing_task(monkeypatch, confirmed):
    from uuid import uuid4
    from fastapi import HTTPException
    from models.config import AiModelConfig

    key = str(uuid4())
    video = await accepted(status=1, metadata={"platform_request_key": key, "reconcile_error_count": 7,
        **({"cloud_generation_status": "queued"} if confirmed else {})})
    await AiModelConfig.filter(id=video.metadata["model_config_id"]).update(api_protocol="novelvids")
    await Video.filter(id=video.id).update(external_task_id="req-" + key,
        created_at=datetime.now(timezone.utc) - timedelta(minutes=95))
    methods = []

    def respond(request):
        methods.append(request.method)
        return httpx.Response(404, json={"error": {"code": "video_not_found"}})

    client = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: client(**{**kw, "transport": httpx.MockTransport(respond)}))
    with pytest.raises(HTTPException):
        await video_controller.query_status(video.id)
    await video.refresh_from_db()
    assert video.status == 1
    saved = dict(video.metadata)
    next_check = datetime.fromisoformat(saved.pop("recovery_next_check_at"))
    if not confirmed:
        assert next_check == datetime.fromisoformat(saved["request_missing_since"]) + timedelta(minutes=10)
        saved["request_missing_since"] = (datetime.now(timezone.utc) - timedelta(minutes=11)).isoformat()
    await Video.filter(id=video.id).update(metadata=saved)
    if confirmed:
        with pytest.raises(HTTPException):
            await video_controller.query_status(video.id)
        assert (await Video.get(id=video.id)).status == 1
    else:
        result = await video_controller.query_status(video.id)
        assert result.status == 4 and result.metadata["provider_terminal"] and result.metadata["error"]
        assert (await video_controller.query_status(video.id)).status == 4
    assert methods == ["GET", "GET"]


@pytest.mark.asyncio
async def test_download_video_follows_302_redirect_and_parallel_ranges_large_r2_files(monkeypatch, tmp_path):
    from controllers.video import _download_video

    full_payload = b"ftypisom" + bytes((idx % 251 for idx in range(2 * 1024 * 1024 + 321)))
    monkeypatch.setattr("controllers.video.settings.MEDIA_PATH", str(tmp_path))
    monkeypatch.setattr("services.video.duration.measure_video_duration", lambda _path: 15.0)
    monkeypatch.setattr(
        "controllers.video.video_poster_service.extract_file_and_store",
        AsyncMock(return_value={"poster_url": "/media/videos/posters/269-preview.webp"}),
    )

    real_client = httpx.AsyncClient
    seen_requests: list[tuple[str, str | None]] = []
    injected_drop = False

    def respond(request: httpx.Request) -> httpx.Response:
        nonlocal injected_drop
        range_header = request.headers.get("Range")
        seen_requests.append((str(request.url), range_header))
        if request.url.host == "shortdramas.example":
            return httpx.Response(
                302,
                headers={"Location": "https://cdn.xiazq.example/catapi-generated/269.mp4", "content-type": "text/html"},
                content=b'<a href="https://cdn.xiazq.example/catapi-generated/269.mp4">Found</a>',
            )
        if range_header and range_header.startswith("bytes="):
            start_s, end_s = range_header.removeprefix("bytes=").split("-", 1)
            start = int(start_s)
            end = int(end_s) if end_s else len(full_payload) - 1
            body = full_payload[start : end + 1]
            if start > 0 and not injected_drop:
                injected_drop = True
                return httpx.Response(
                    206,
                    content=body[:512],
                    headers={
                        "content-type": "video/mp4",
                        "content-length": str(len(body)),
                        "content-range": f"bytes {start}-{end}/{len(full_payload)}",
                    },
                )
            return httpx.Response(
                206,
                content=body,
                headers={
                    "content-type": "video/mp4",
                    "content-length": str(len(body)),
                    "content-range": f"bytes {start}-{end}/{len(full_payload)}",
                },
            )
        # Simulate Tengine CDN omitting Accept-Ranges on initial 200 MISS response.
        return httpx.Response(
            200,
            content=full_payload,
            headers={
                "content-type": "video/mp4",
                "content-length": str(len(full_payload)),
            },
        )

    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **options: real_client(**options, transport=httpx.MockTransport(respond)),
    )

    url, posters = await _download_video("https://shortdramas.example/v1/videos/269/file?token=abc", 269, keep_local=True)
    saved_file = tmp_path / "videos" / "269.mp4"
    assert url == "/media/videos/269.mp4"
    assert posters["duration_seconds"] == 15.0
    assert saved_file.read_bytes() == full_payload
    range_calls = [rng for host_url, rng in seen_requests if "cdn.xiazq.example" in host_url and rng]
    assert len(range_calls) == 4  # 3 slices (0..1M, 1M..2M, 2M..end) + 1 retry on truncated slice


@pytest.mark.asyncio
async def test_download_video_falls_back_to_single_stream_when_origin_ignores_range(monkeypatch, tmp_path):
    from controllers.video import _download_video

    full_payload = b"ftypisom" + bytes((idx % 239 for idx in range(2 * 1024 * 1024 + 17)))
    monkeypatch.setattr("controllers.video.settings.MEDIA_PATH", str(tmp_path))
    monkeypatch.setattr("services.video.duration.measure_video_duration", lambda _path: 10.0)
    monkeypatch.setattr(
        "controllers.video.video_poster_service.extract_file_and_store",
        AsyncMock(return_value={"poster_url": "/media/videos/posters/270-preview.webp"}),
    )

    real_client = httpx.AsyncClient
    seen_ranges: list[str | None] = []

    def respond(request: httpx.Request) -> httpx.Response:
        seen_ranges.append(request.headers.get("Range"))
        return httpx.Response(
            200,
            content=full_payload,
            headers={
                "content-type": "video/mp4",
                "content-length": str(len(full_payload)),
            },
        )

    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **options: real_client(**options, transport=httpx.MockTransport(respond)),
    )

    url, posters = await _download_video("https://legacy.example/270.mp4", 270, keep_local=True)
    saved_file = tmp_path / "videos" / "270.mp4"
    assert url == "/media/videos/270.mp4"
    assert posters["duration_seconds"] == 10.0
    assert saved_file.read_bytes() == full_payload
    assert seen_ranges == [None, "bytes=0-1048575", None]


@pytest.mark.asyncio
async def test_download_retry_pending_uses_short_initial_backoff():
    now = datetime.now(timezone.utc)
    video = await accepted(metadata={"download_retry_pending": True})
    await Video.filter(id=video.id).update(created_at=now - timedelta(minutes=25))
    await video.refresh_from_db()
    assert recovery.retry_delay(video, now, errors=0) == 10
    assert recovery.retry_delay(video, now, errors=1) == 20
    assert recovery.retry_delay(video, now, errors=2) == 40


@pytest.mark.asyncio
async def test_video_download_keeps_partial_on_http_error(monkeypatch, tmp_path):
    from controllers.video import _download_video

    directory = tmp_path / "videos"
    directory.mkdir()
    part_file = directory / ".88.mp4.part"
    part_file.write_bytes(b"already-downloaded")
    monkeypatch.setattr("controllers.video.settings.MEDIA_PATH", str(tmp_path))
    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **options: real_client(
            **options,
            transport=httpx.MockTransport(lambda _: httpx.Response(403)),
        ),
    )

    with pytest.raises(httpx.HTTPStatusError):
        await _download_video("https://cdn.example/expired.mp4", 88, keep_local=True)
    assert part_file.read_bytes() == b"already-downloaded"
    assert not (directory / "88.mp4").exists()


@pytest.mark.asyncio
async def test_video_download_reuses_existing_local_file(monkeypatch, tmp_path):
    from controllers.video import _download_video

    directory = tmp_path / "videos"
    directory.mkdir()
    saved = directory / "66.mp4"
    saved.write_bytes(b"complete-video")
    monkeypatch.setattr("controllers.video.settings.MEDIA_PATH", str(tmp_path))
    monkeypatch.setattr("services.video.duration.measure_video_duration", lambda _path: 6.0)
    monkeypatch.setattr(
        "controllers.video.video_poster_service.extract_file_and_store",
        AsyncMock(return_value={"poster_url": "/media/videos/posters/66-preview.webp"}),
    )

    def explode(**options):
        raise AssertionError("download must not start when a local complete file exists")

    monkeypatch.setattr(httpx, "AsyncClient", explode)
    url, posters = await _download_video("https://cdn.example/clip.mp4", 66, keep_local=True)
    assert url == "/media/videos/66.mp4"
    assert posters["duration_seconds"] == 6.0
    assert saved.read_bytes() == b"complete-video"
