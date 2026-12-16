import pytest
from unittest.mock import patch, AsyncMock
from httpx import AsyncClient

from models.novel import Novel
from models.chapter import Chapter
from models.scene import Scene
from models.video import Video
from models.asset import Asset
from models.ai_task import AiTask
from models.config import AiModelConfig
from services.ai_task_executor import ai_task_executor
from utils.enums import AiTaskTypeEnum, AssetTypeEnum, TaskStatusEnum
from api.scene import get_storyboard_strategies


# ---- Mock Handler ----

async def _mock_handler_execute(self, request_params: dict) -> dict:
    """Mock handler.execute: 直接写入 Scene 记录，跳过 OpenAI 调用。"""
    chapter_id = request_params["chapter_id"]

    s1 = await Scene.create(
        chapter_id=chapter_id,
        sequence=1,
        description="The Awakening",
        prompt="visual prose test 1",
        duration=4.0,
        metadata={
            "shot_title": "The Awakening",
            "api_metadata": {"model": "mock-model"},
            "token_usage": {"prompt_tokens": 500, "completion_tokens": 300, "total_tokens": 800},
            "request_duration": 1.23,
        },
    )
    s2 = await Scene.create(
        chapter_id=chapter_id,
        sequence=2,
        description="The Revelation",
        prompt="visual prose test 2",
        duration=8.0,
        metadata={
            "shot_title": "The Revelation",
            "api_metadata": {"model": "mock-model"},
            "token_usage": {"prompt_tokens": 500, "completion_tokens": 300, "total_tokens": 800},
            "request_duration": 1.23,
        },
    )

    return {
        "chapter_id": chapter_id,
        "scenes_created": 2,
        "scene_ids": [s1.id, s2.id],
        "total_shots": 2,
        "request_duration": 1.23,
        "token_usage": {"prompt_tokens": 500, "completion_tokens": 300, "total_tokens": 800},
    }


# ---- 辅助函数 ----


@pytest.mark.asyncio
async def test_storyboard_strategy_options_are_backend_driven():
    response = await get_storyboard_strategies(None)

    assert [strategy.key for strategy in response.data] == ["cinematic", "narration"]
    assert [strategy.name for strategy in response.data] == ["电影感叙事", "旁白叙事"]
    assert [strategy.key for strategy in response.data if strategy.is_default] == ["cinematic"]

async def _setup_scene_env():
    """创建测试用的 novel、chapter、config。"""
    novel = await Novel.create(name="分镜测试小说", author="测试作者")
    chapter = await Chapter.create(
        novel_id=novel.id,
        number=1,
        name="第1章 开始",
        content="张三身穿白袍走进了皇宫大殿，望着面前的龙椅陷入沉思。",
    )
    config = await AiModelConfig.create(
        task_type=AiTaskTypeEnum.storyboard.value,
        name="test-storyboard",
        base_url="https://mock.api.com/v1",
        api_key="sk-test-mock",
        model="mock-model",
        is_active=True,
    )
    return novel, chapter, config


# =====================================================================
# CRUD API 测试
# =====================================================================

@pytest.mark.asyncio
async def test_api_create_scene(client: AsyncClient):
    """手动创建分镜。"""
    novel = await Novel.create(name="API Scene Novel", author="Author")
    chapter = await Chapter.create(
        novel_id=novel.id, number=1, name="Ch1", content="Content"
    )

    payload = {
        "chapter_id": chapter.id,
        "sequence": 1,
        "prompt": "test prompt",
        "description": "Test Shot",
    }

    response = await client.post("/api/scene/", json=payload)
    assert response.status_code == 200, response.text

    # 验证 DB 写入
    scene = await Scene.get(chapter_id=chapter.id, sequence=1)
    assert scene.description == "Test Shot"
    assert scene.prompt == "test prompt"
    print(f"    POST /api/scene/ -> 200, 写入分镜 id={scene.id}, description='{scene.description}'")


@pytest.mark.asyncio
async def test_api_scene_assets_can_be_bound_and_cleared(client: AsyncClient):
    """分镜支持绑定项目资产，并可通过局部更新清空。"""
    novel = await Novel.create(name="Scene Asset Novel", author="Author")
    chapter = await Chapter.create(
        novel_id=novel.id, number=1, name="Ch1", content="Content"
    )
    asset = await Asset.create(
        novel_id=novel.id,
        asset_type=AssetTypeEnum.person.value,
        canonical_name="主角",
        main_image="/uploads/hero.png",
    )

    response = await client.post("/api/scene/", json={
        "chapter_id": chapter.id,
        "sequence": 1,
        "prompt": "hero enters",
        "asset_ids": [asset.id],
    })
    assert response.status_code == 200, response.text
    created = response.json()["data"]
    assert created["assets"][0]["id"] == asset.id
    assert created["assets"][0]["canonical_name"] == "主角"

    response = await client.patch(
        f"/api/scene/{created['id']}", json={"asset_ids": []}
    )
    assert response.status_code == 200, response.text
    assert response.json()["data"]["assets"] == []


@pytest.mark.asyncio
async def test_api_get_scene_detail(client: AsyncClient):
    """获取分镜详情。"""
    novel = await Novel.create(name="Detail Scene Novel", author="Author")
    chapter = await Chapter.create(
        novel_id=novel.id, number=1, name="Ch1", content="Content"
    )
    scene = await Scene.create(
        chapter_id=chapter.id, sequence=1, description="Detail Shot", prompt="prompt"
    )

    response = await client.get(f"/api/scene/{scene.id}")
    assert response.status_code == 200, response.text
    print(f"    GET /api/scene/{scene.id} -> 200")


@pytest.mark.asyncio
async def test_api_update_scene(client: AsyncClient):
    """全量更新分镜。"""
    novel = await Novel.create(name="Update Scene Novel", author="Author")
    chapter = await Chapter.create(
        novel_id=novel.id, number=1, name="Ch1", content="Content"
    )
    scene = await Scene.create(
        chapter_id=chapter.id, sequence=1, description="Old", prompt="old"
    )

    payload = {
        "chapter_id": chapter.id,
        "sequence": 1,
        "prompt": "updated prompt",
        "description": "Updated Shot",
    }

    response = await client.put(f"/api/scene/{scene.id}", json=payload)
    assert response.status_code == 200, response.text

    # 验证 DB 更新
    await scene.refresh_from_db()
    assert scene.description == "Updated Shot"
    assert scene.prompt == "updated prompt"
    print(f"    PUT /api/scene/{scene.id} -> 200, description='Old' -> 'Updated Shot', prompt='old' -> 'updated prompt'")


@pytest.mark.asyncio
async def test_api_patch_scene(client: AsyncClient):
    """局部更新分镜。"""
    novel = await Novel.create(name="Patch Scene Novel", author="Author")
    chapter = await Chapter.create(
        novel_id=novel.id, number=1, name="Ch1", content="Content"
    )
    scene = await Scene.create(
        chapter_id=chapter.id, sequence=1, description="Original", prompt="original"
    )

    response = await client.patch(
        f"/api/scene/{scene.id}",
        json={"description": "Patched"},
    )
    assert response.status_code == 200, response.text

    # 验证 DB 局部更新
    await scene.refresh_from_db()
    assert scene.description == "Patched"
    assert scene.prompt == "original"  # 未改动
    print(f"    PATCH /api/scene/{scene.id} -> 200, description='Original' -> 'Patched', prompt 未变='original'")


@pytest.mark.asyncio
async def test_api_get_scene_list(client: AsyncClient):
    """获取分镜列表。"""
    novel = await Novel.create(name="List Scene Novel", author="Author")
    chapter = await Chapter.create(
        novel_id=novel.id, number=1, name="Ch1", content="Content"
    )
    await Scene.create(chapter_id=chapter.id, sequence=1, description="S1", prompt="p1")
    await Scene.create(chapter_id=chapter.id, sequence=2, description="S2", prompt="p2")

    response = await client.get("/api/scene")
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    total = data["pagination"]["total"]
    assert total >= 2
    print(f"    GET /api/scene -> 200, 列表总数={total}")


@pytest.mark.asyncio
async def test_api_delete_scene(client: AsyncClient):
    """删除分镜。"""
    novel = await Novel.create(name="Delete Scene Novel", author="Author")
    chapter = await Chapter.create(
        novel_id=novel.id, number=1, name="Ch1", content="Content"
    )
    scene = await Scene.create(
        chapter_id=chapter.id, sequence=1, description="Delete", prompt="p"
    )
    scene_id = scene.id

    response = await client.delete(f"/api/scene/{scene_id}")
    assert response.status_code == 200, response.text

    exists = await Scene.filter(id=scene_id).exists()
    assert not exists
    print(f"    DELETE /api/scene/{scene_id} -> 200, 已确认不存在")


@pytest.mark.asyncio
async def test_api_insert_scene_after_renumbers_following_scenes(client: AsyncClient):
    novel = await Novel.create(name="Insert Scene Novel", author="Author")
    chapter = await Chapter.create(
        novel_id=novel.id, number=1, name="Ch1", content="Content"
    )
    first = await Scene.create(chapter_id=chapter.id, sequence=1, description="S1", prompt="p1")
    second = await Scene.create(chapter_id=chapter.id, sequence=2, description="S2", prompt="p2")
    third = await Scene.create(chapter_id=chapter.id, sequence=3, description="S3", prompt="p3")

    response = await client.post(f"/api/scene/{first.id}/insert-after")

    assert response.status_code == 200, response.text
    created = response.json()["data"]
    assert created["sequence"] == 2
    ordered = await Scene.filter(chapter_id=chapter.id).order_by("sequence")
    assert [scene.id for scene in ordered] == [first.id, created["id"], second.id, third.id]
    assert [scene.sequence for scene in ordered] == [1, 2, 3, 4]


@pytest.mark.asyncio
async def test_api_get_nonexistent_scene(client: AsyncClient):
    """查询不存在的分镜返回 404。"""
    response = await client.get("/api/scene/99999")
    body = response.json()
    assert body["code"] == 404
    print(f"    GET /api/scene/99999 -> 404: {body['message']}")


# =====================================================================
# AI 生成分镜 API 测试 (Mock handler.execute)
# =====================================================================

@pytest.mark.asyncio
@patch(
    "services.storyboard.handler.StoryboardTaskHandler.execute",
    new=_mock_handler_execute,
)
async def test_generate_creates_task_and_scenes(client: AsyncClient, configured_creation_agent):
    """生成接口：创建任务 + BackgroundTask 写入分镜。"""
    novel, chapter, config = await _setup_scene_env()

    response = await client.post(
        "/api/scene/generate/",
        json={"chapter_id": chapter.id, "model": 1},
    )
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["task_type"] == AiTaskTypeEnum.storyboard.value
    assert data["status"] == TaskStatusEnum.pending.value
    task_id = data["id"]
    print(f"    POST /api/scene/generate/ -> 200, 任务已提交 id={task_id}, status=pending")

    # 手动执行任务（BackgroundTask 在测试中不会自动运行）
    task = await AiTask.get(id=task_id)
    await ai_task_executor.run(task)

    # 验证任务完成
    await task.refresh_from_db()
    assert task.status == TaskStatusEnum.completed.value
    assert task.response_data is not None
    assert task.response_data["scenes_created"] == 2
    assert task.response_data["token_usage"]["total_tokens"] == 800
    print(f"    任务执行完成: status=completed, 创建分镜数={task.response_data['scenes_created']}, token消耗={task.response_data['token_usage']['total_tokens']}")

    # 验证分镜写入
    scenes = await Scene.filter(chapter_id=chapter.id).order_by("sequence")
    assert len(scenes) == 2
    assert scenes[0].description == "The Awakening"
    assert scenes[0].sequence == 1
    assert scenes[0].duration == 4.0
    assert scenes[1].description == "The Revelation"
    assert scenes[1].sequence == 2
    assert scenes[1].duration == 8.0

    # 验证 metadata 包含 token 使用信息
    assert scenes[0].metadata["token_usage"]["total_tokens"] == 800
    assert scenes[0].metadata["api_metadata"]["model"] == "mock-model"
    assert scenes[0].metadata["request_duration"] == 1.23
    print(f"    分镜验证: [{scenes[0].sequence}] '{scenes[0].description}' {scenes[0].duration}s, [{scenes[1].sequence}] '{scenes[1].description}' {scenes[1].duration}s")
    print(f"    元数据验证: model={scenes[0].metadata['api_metadata']['model']}, tokens={scenes[0].metadata['token_usage']['total_tokens']}, duration={scenes[0].metadata['request_duration']}s")


@pytest.mark.asyncio
async def test_generate_duplicate_returns_existing_task(client: AsyncClient, configured_creation_agent):
    """重复提交同一章节返回已有任务（离开页面再返回不再报错）。"""
    novel, chapter, config = await _setup_scene_env()

    # 创建一个 pending 的任务
    existing = await AiTask.create(
        task_type=AiTaskTypeEnum.storyboard.value,
        status=TaskStatusEnum.pending.value,
        request_params={"chapter_id": chapter.id},
    )

    response = await client.post(
        "/api/scene/generate/",
        json={"chapter_id": chapter.id, "model": 1},
    )
    body = response.json()
    assert body["code"] == 0, body
    assert str(body["data"]["id"]) == str(existing.id)


@pytest.mark.asyncio
async def test_generate_no_config(client: AsyncClient):
    """缺少可用助手模型时返回配置错误。"""
    novel = await Novel.create(name="No Config Novel", author="Author")
    chapter = await Chapter.create(
        novel_id=novel.id, number=1, name="Ch1", content="content"
    )

    response = await client.post(
        "/api/scene/generate/",
        json={"chapter_id": chapter.id, "model": 1},
    )
    body = response.json()
    assert body["code"] == 422
    assert "json schema" in body["message"].lower()


@pytest.mark.asyncio
@patch(
    "services.storyboard.handler.StoryboardTaskHandler.execute",
    new=_mock_handler_execute,
)
async def test_generate_stale_task_cleaned(client: AsyncClient, configured_creation_agent):
    """超时异常任务被清理后可重新提交。"""
    from datetime import datetime, timezone, timedelta

    novel, chapter, config = await _setup_scene_env()

    # 创建超时的 running 任务
    stale_task = await AiTask.create(
        task_type=AiTaskTypeEnum.storyboard.value,
        status=TaskStatusEnum.running.value,
        request_params={"chapter_id": chapter.id},
        started_at=datetime.now(timezone.utc) - timedelta(seconds=1000),
    )

    # 提交新任务应先清理超时任务再通过
    response = await client.post(
        "/api/scene/generate/",
        json={"chapter_id": chapter.id, "model": 1},
    )
    assert response.status_code == 200, response.text

    # 旧任务应被标记为 failed
    await stale_task.refresh_from_db()
    assert stale_task.status == TaskStatusEnum.failed.value
    assert "Stale task expired" in stale_task.error_message
    print(f"    超时任务 id={stale_task.id} 已清理: '{stale_task.error_message}'")
    print(f"    新任务提交成功: {response.json()['data']['id']}")


@pytest.mark.asyncio
@patch(
    "services.storyboard.handler.StoryboardTaskHandler.execute",
    side_effect=Exception("LLM API error"),
)
async def test_generate_llm_failure_marks_task_failed(mock_exec, client: AsyncClient, configured_creation_agent):
    """LLM 调用失败时任务标记为 failed。"""
    novel, chapter, config = await _setup_scene_env()

    resp = await client.post(
        "/api/scene/generate/",
        json={"chapter_id": chapter.id, "model": 1},
    )
    task = await AiTask.get(id=resp.json()["data"]["id"])
    await ai_task_executor.run(task)

    await task.refresh_from_db()
    assert task.status == TaskStatusEnum.failed.value
    assert "LLM API error" in task.error_message
    print(f"    任务 id={task.id} 执行失败: status=failed, error='{task.error_message}'")


@pytest.mark.asyncio
async def test_extraction_and_storyboard_accept_independent_models(client, configured_creation_agent, monkeypatch):
    novel = await Novel.create(name="分步选模型")
    chapter = await Chapter.create(novel=novel, number=1, name="第一集", content="原文")
    other = await AiModelConfig.create(name='Storyboard', model='storyboard', task_type=7,
        base_url='https://example.invalid', api_key='test', supports_tool_calls=True, supports_strict_output=True, is_active=True)
    monkeypatch.setattr(ai_task_executor, "run", AsyncMock())
    stages = [(f"/api/chapter/extract/{chapter.id}", {}, configured_creation_agent.id),
              ("/api/scene/generate/", {"chapter_id": chapter.id}, other.id)]
    for url, body, chosen in stages:
        response = await client.post(url, json={**body, "assistant_model_config_id": chosen})
        assert response.json()["code"] == 0
        task = await AiTask.get(id=response.json()["data"]["id"])
        assert task.request_params["model_config_id"] == task.request_params["assistant_model_config_id"] == chosen
        different = other.id if chosen == configured_creation_agent.id else configured_creation_agent.id
        conflict = await client.post(url, json={**body, "assistant_model_config_id": different})
        assert conflict.json()["code"] == 409


@pytest.mark.asyncio
@pytest.mark.parametrize('enabled', [None, False, True])
async def test_generate_freezes_blocking_map_option_without_starting_models(client, configured_creation_agent, enabled):
    _, chapter, _ = await _setup_scene_env()
    payload = {'chapter_id': chapter.id}
    if enabled is not None:
        payload['generate_blocking_maps'] = enabled
    with patch.object(ai_task_executor, 'run', AsyncMock()):
        body = (await client.post('/api/scene/generate/', json=payload)).json()
    assert body['code'] == 0, body
    task = await AiTask.get(id=body['data']['id'])
    assert task.request_params['generate_blocking_maps'] is (enabled is True)
    with patch.object(ai_task_executor, 'run', AsyncMock()):
        conflict = (await client.post('/api/scene/generate/', json={
            'chapter_id': chapter.id, 'generate_blocking_maps': not (enabled is True)})).json()
    assert conflict['code'] == 409


@pytest.mark.asyncio
async def test_canvas_archive_history_preserves_scene_order_videos_and_atomicity(client: AsyncClient):
    novel = await Novel.create(name="画布撤销", author="test")
    chapter = await Chapter.create(novel=novel, number=1, name="第一集", content="")
    scenes = [await Scene.create(chapter=chapter, sequence=i, prompt=f"提示词{i}", duration=6) for i in range(1, 5)]
    first, second, third, fourth = scenes
    video = await Video.create(scene=second, model_type=1, status=TaskStatusEnum.completed.value, url="/media/result.mp4")
    asset = await Asset.create(novel=novel, asset_type=1, canonical_name="角色")
    await second.assets.add(asset)
    route = f"/api/scene/chapter/{chapter.id}/archive-history"
    ids = [second.id, third.id]
    archived = (await client.post(route, json={"scene_ids": ids, "action": "archive"})).json()
    assert [row["id"] for row in archived["data"]] == [first.id, fourth.id]
    restored = (await client.post(route, json={"scene_ids": ids, "action": "restore"})).json()
    assert [(row["id"], row["sequence"]) for row in restored["data"]] == [(s.id, n) for n, s in enumerate(scenes, 1)]
    assert restored["data"][1]["prompt"] == "提示词2"
    assert [a["id"] for a in restored["data"][1]["assets"]] == [asset.id]
    result = await Video.get(id=video.id)
    assert result.scene_id == second.id and result.url == "/media/result.mp4"
    # The third scene would be archived first; an active video on the second must roll back both.
    await Video.filter(id=video.id).update(status=TaskStatusEnum.running.value)
    rejected = (await client.post(route, json={"scene_ids": ids, "action": "archive"})).json()
    assert rejected["code"] == 409
    assert await Scene.filter(chapter=chapter).order_by("sequence").values_list("id", flat=True) == [s.id for s in scenes]


@pytest.mark.asyncio
async def test_generate_scene_blocking_map_and_chapter_fill(client: AsyncClient, configured_creation_agent):
    from schemas.scene import BlockingMap
    from services.creation_agent.skill_execution import current_execution
    from services.storyboard.blocking_plans import fill_saved_shots
    from services.storyboard.blocking_staging import prompt_signature

    novel, chapter, _ = await _setup_scene_env()
    first = await Scene.create(chapter=chapter, sequence=1, description="方平在教室回神", prompt="方平坐在课桌前环顾教室", duration=12)
    second = await Scene.create(chapter=chapter, sequence=2, description="同桌搭话", prompt="陈凡转头看向方平", duration=8)

    with patch.object(ai_task_executor, "run", AsyncMock()):
        res = (await client.post(f"/api/scene/{first.id}/blocking-map")).json()
        assert res["code"] == 0, res
        task = await AiTask.get(id=res["data"]["id"])
        assert task.request_params["operation"] == "blocking_maps"
        assert task.request_params["scene_id"] == first.id
        assert task.request_params["generate_blocking_maps"] is True
        assert task.request_params["force"] is True
        assert "blocking_guide" in task.request_params["skill_snapshot"]["contents"]

        reused = (await client.post(f"/api/scene/{first.id}/blocking-map")).json()
        assert reused["code"] == 0
        assert reused["data"]["id"] == str(task.id)

        blocked_gen = (await client.post("/api/scene/generate/", json={"chapter_id": chapter.id})).json()
        assert blocked_gen["code"] == 409

    await AiTask.filter(id=task.id).update(status=TaskStatusEnum.completed.value)

    sample_plan = BlockingMap.model_validate({
        "orientation": "北",
        "layout": {
            "id": "classroom",
            "name": "高三教室",
            "orientation": "北",
            "features": [{"name": "黑板", "kind": "wall", "points": [{"x": 10, "y": 10}, {"x": 90, "y": 10}]}],
        },
        "assets": [{"name": "方平", "kind": "person", "x": 50, "y": 50, "heading": 0}],
        "cameras": [{
            "x": 50,
            "y": 80,
            "target": "方平",
            "framing": "MS",
            "frame": [{"x": 20, "y": 20}, {"x": 80, "y": 20}],
        }],
    })

    async def fake_place_shot(_execution, shot, _entities, layouts, _previous, _source, _segment, **_kwargs):
        layouts[sample_plan.layout.id] = sample_plan.layout.model_dump()
        return shot.model_copy(update={"blocking_map": sample_plan})

    fake_execution = type("Exec", (), {"before_request": AsyncMock()})()
    token = current_execution.set(fake_execution)
    try:
        with patch("services.storyboard.blocking_plans.place_shot", side_effect=fake_place_shot):
            result = await fill_saved_shots({
                "chapter_id": chapter.id,
                "novel_id": novel.id,
                "scene_id": first.id,
                "force": True,
            })
    finally:
        current_execution.reset(token)

    assert result == {"scene_ids": [first.id], "blocking_maps": 1}
    first_detail = (await client.get(f"/api/scene/{first.id}")).json()
    assert first_detail["code"] == 0
    assert first_detail["data"]["blocking_reference"]["url"] == f"/api/scene/{first.id}/blocking-map.svg"

    # Chapter fill should queue a task because the second shot still lacks a blocking map.
    with patch.object(ai_task_executor, "run", AsyncMock()):
        chapter_res = (await client.post(f"/api/scene/chapter/{chapter.id}/blocking-maps")).json()
        assert chapter_res["code"] == 0, chapter_res
        assert chapter_res["data"] is not None
        chapter_task = await AiTask.get(id=chapter_res["data"]["id"])
        assert chapter_task.request_params["operation"] == "blocking_maps"
        assert "scene_id" not in chapter_task.request_params
        assert chapter_task.request_params["force"] is False

    await AiTask.filter(id=chapter_task.id).update(status=TaskStatusEnum.completed.value)

    # Once every shot has a valid, up-to-date blocking map, chapter fill returns None.
    second.prompt_params = {
        "blocking_map": sample_plan.model_dump(exclude_none=True),
        "blocking_prompt_signature": prompt_signature(second.prompt),
    }
    await second.save(update_fields=["prompt_params"])
    with patch.object(ai_task_executor, "run", AsyncMock()):
        noop = (await client.post(f"/api/scene/chapter/{chapter.id}/blocking-maps")).json()
        assert noop["code"] == 0
        assert noop["data"] is None


@pytest.mark.asyncio
async def test_generate_scene_blocking_map_rejects_empty_scene(client: AsyncClient, configured_creation_agent):
    _, chapter, _ = await _setup_scene_env()
    empty_scene = await Scene.create(chapter=chapter, sequence=1, description="", prompt="", duration=6)
    res = (await client.post(f"/api/scene/{empty_scene.id}/blocking-map")).json()
    assert res["code"] == 422
