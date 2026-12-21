import uuid

import pytest
from fastapi import HTTPException

from controllers.ai_task import ai_task_controller
from models.ai_task import AiTask
from utils.enums import AiTaskTypeEnum, TaskStatusEnum


@pytest.mark.asyncio
async def test_查询存在的任务():
    """根据 UUID 查询已存在的任务。"""
    task = await AiTask.create(
        task_type=AiTaskTypeEnum.extraction.value,
        status=TaskStatusEnum.pending.value,
        request_params={"chapter_id": 1},
    )

    result = await ai_task_controller.get(task.id)
    assert result.id == task.id
    assert result.task_type == AiTaskTypeEnum.extraction.value
    assert result.status == TaskStatusEnum.pending.value


@pytest.mark.asyncio
async def test_查询不存在的任务_抛出404():
    """查询一个不存在的 UUID 应抛出 HTTPException 404。"""
    fake_id = uuid.uuid4()
    with pytest.raises(HTTPException) as exc_info:
        await ai_task_controller.get(fake_id)
    assert exc_info.value.status_code == 404


@pytest.mark.asyncio
async def test_取消pending任务():
    """pending 状态的任务可以取消。"""
    task = await AiTask.create(
        task_type=AiTaskTypeEnum.extraction.value,
        status=TaskStatusEnum.pending.value,
        request_params={"chapter_id": 1},
    )

    result = await ai_task_controller.cancel(task.id)
    assert result.status == TaskStatusEnum.cancelled.value

    # 数据库也应更新
    await task.refresh_from_db()
    assert task.status == TaskStatusEnum.cancelled.value


@pytest.mark.asyncio
async def test_取消running任务():
    """running 状态的任务可以取消。"""
    task = await AiTask.create(
        task_type=AiTaskTypeEnum.extraction.value,
        status=TaskStatusEnum.running.value,
        request_params={"chapter_id": 1},
    )

    result = await ai_task_controller.cancel(task.id)
    assert result.status == TaskStatusEnum.cancelled.value


@pytest.mark.asyncio
async def test_取消已完成任务_抛出400():
    """completed 状态的任务不能取消。"""
    task = await AiTask.create(
        task_type=AiTaskTypeEnum.extraction.value,
        status=TaskStatusEnum.completed.value,
        request_params={"chapter_id": 1},
    )

    with pytest.raises(HTTPException) as exc_info:
        await ai_task_controller.cancel(task.id)
    assert exc_info.value.status_code == 400
    assert "不可取消" in exc_info.value.detail


@pytest.mark.asyncio
async def test_取消已失败任务_抛出400():
    """failed 状态的任务不能取消。"""
    task = await AiTask.create(
        task_type=AiTaskTypeEnum.extraction.value,
        status=TaskStatusEnum.failed.value,
        request_params={"chapter_id": 1},
        error_message="some error",
    )

    with pytest.raises(HTTPException) as exc_info:
        await ai_task_controller.cancel(task.id)
    assert exc_info.value.status_code == 400


@pytest.mark.asyncio
async def test_取消已取消任务_抛出400():
    """cancelled 状态的任务不能再次取消。"""
    task = await AiTask.create(
        task_type=AiTaskTypeEnum.extraction.value,
        status=TaskStatusEnum.cancelled.value,
        request_params={"chapter_id": 1},
    )

    with pytest.raises(HTTPException) as exc_info:
        await ai_task_controller.cancel(task.id)
    assert exc_info.value.status_code == 400


@pytest.mark.asyncio
async def test_取消不存在任务_抛出404():
    """取消不存在的任务应抛出 404。"""
    fake_id = uuid.uuid4()
    with pytest.raises(HTTPException) as exc_info:
        await ai_task_controller.cancel(fake_id)
    assert exc_info.value.status_code == 404


@pytest.mark.asyncio
async def test_batch_task_endpoint_filters_team_boundaries_and_validates_inputs(monkeypatch):
    import httpx
    from fastapi import FastAPI
    from api.ai_task import router
    from auth.deps import AuthContext, get_auth_context
    from auth.models import Team, TeamMember, User
    from config import settings
    from models.chapter import Chapter
    from models.novel import Novel

    monkeypatch.setattr(settings, "AUTH_ENABLED", True)
    user_a = await User.create(username="batch-user-a")
    team_a = await Team.create(name="Batch Team A")
    member_a = await TeamMember.create(user=user_a, team=team_a, role="creator")
    team_b = await Team.create(name="Batch Team B")

    novel_a = await Novel.create(name="Novel A", author="A", team_id=team_a.id, created_by=user_a.id)
    chapter_a = await Chapter.create(novel=novel_a, number=1, name="Ep 1", content="正文")
    novel_b = await Novel.create(name="Novel B", author="B", team_id=team_b.id)
    chapter_b = await Chapter.create(novel=novel_b, number=1, name="Ep B1", content="正文B")

    t_direct = await AiTask.create(
        task_type=AiTaskTypeEnum.reference_image.value,
        status=TaskStatusEnum.running.value,
        request_params={"novel_id": novel_a.id},
    )
    t_chapter = await AiTask.create(
        task_type=AiTaskTypeEnum.storyboard.value,
        status=TaskStatusEnum.completed.value,
        request_params={"chapter_id": chapter_a.id},
    )
    t_other_team = await AiTask.create(
        task_type=AiTaskTypeEnum.storyboard.value,
        status=TaskStatusEnum.running.value,
        request_params={"chapter_id": chapter_b.id},
    )
    missing_id = uuid.uuid4()

    app = FastAPI()
    app.include_router(router, prefix="/api/task")
    app.dependency_overrides[get_auth_context] = lambda: AuthContext(
        user=user_a,
        membership=member_a,
        team_id=team_a.id,
    )

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        empty_resp = await client.get("/api/task/batch", params={"ids": ""})
        assert empty_resp.status_code == 200 and empty_resp.json()["data"] == {}

        ids_csv = ",".join([str(t_direct.id), str(t_chapter.id), str(t_direct.id), str(t_other_team.id), str(missing_id)])
        resp = await client.get("/api/task/batch", params={"ids": ids_csv})
        assert resp.status_code == 200, resp.text
        data = resp.json()["data"]
        assert set(data.keys()) == {str(t_direct.id), str(t_chapter.id)}
        assert data[str(t_direct.id)]["status"] == TaskStatusEnum.running.value
        assert data[str(t_chapter.id)]["status"] == TaskStatusEnum.completed.value

        bad_uuid = await client.get("/api/task/batch", params={"ids": f"{t_direct.id},not-a-uuid"})
        assert bad_uuid.status_code == 422

        too_many = ",".join(str(uuid.uuid4()) for _ in range(101))
        over_limit = await client.get("/api/task/batch", params={"ids": too_many})
        assert over_limit.status_code == 422


@pytest.mark.asyncio
async def test_video_erasure_direct_upload_streams_slices_without_full_read(monkeypatch, tmp_path):
    from pathlib import Path
    import httpx
    from services.video_erasure import handler as erasure_handler

    payload = b"0123456789ABCDEF" * 64  # 1024 bytes
    video_file = tmp_path / "source.mp4"
    video_file.write_bytes(payload)

    monkeypatch.setattr(erasure_handler, "_UPLOAD_CHUNK_BYTES", 128)
    monkeypatch.setattr(Path, "read_bytes", lambda self: (_ for _ in ()).throw(AssertionError("read_bytes forbidden")))

    received_single: list[tuple[bytes, dict[str, str]]] = []
    received_parts: list[tuple[str, bytes, dict[str, str]]] = []
    mode = {"multipart": False}

    async def route(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path == "/api/v1/upload/sign":
            if mode["multipart"]:
                return httpx.Response(
                    201,
                    json={
                        "upload_id": "up-multi",
                        "part_size_bytes": 400,
                        "parts": [
                            {"part_number": 1, "upload_url": "https://upload.example/p1"},
                            {"part_number": 2, "upload_url": "https://upload.example/p2"},
                            {"part_number": 3, "upload_url": "https://upload.example/p3"},
                        ],
                    },
                )
            return httpx.Response(
                201,
                json={
                    "upload_id": "up-single",
                    "upload_url": "https://upload.example/single",
                },
            )
        body = await request.aread()
        if str(request.url) == "https://upload.example/single":
            received_single.append((body, dict(request.headers)))
            return httpx.Response(200)
        received_parts.append((str(request.url), body, dict(request.headers)))
        return httpx.Response(200)

    async with httpx.AsyncClient(transport=httpx.MockTransport(route)) as http:
        uid_single = await erasure_handler._upload_direct_wenew(http, "https://api.wenew.tv", "sk-1", video_file, "source.mp4")
        assert uid_single == "up-single"
        assert len(received_single) == 1
        assert received_single[0][0] == payload
        assert received_single[0][1]["content-length"] == str(len(payload))

        mode["multipart"] = True
        uid_multi = await erasure_handler._upload_direct_wenew(http, "https://api.wenew.tv", "sk-1", video_file, "source.mp4")
        assert uid_multi == "up-multi"
        assert [len(item[1]) for item in received_parts] == [400, 400, 224]
        assert [item[2]["content-length"] for item in received_parts] == ["400", "400", "224"]
        assert b"".join(item[1] for item in received_parts) == payload
