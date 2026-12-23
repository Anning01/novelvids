import pytest
from httpx import AsyncClient

from models.asset import Asset
from models.chapter import Chapter
from models.config import GeneralConfig
from models.novel import Novel
from models.portfolio import PortfolioEpisode, PortfolioWork
from models.scene import Scene
from models.video import Video
from test.test_services.test_finished_episodes import finished
from utils.enums import TaskStatusEnum


@pytest.mark.asyncio
async def test_project_episodes_api_aggregates_episode_states_exports_and_portfolio(
    client: AsyncClient,
):
    project = await Novel.create(name="我的功法能自动修炼")
    await Asset.create(novel=project, asset_type=1, canonical_name="林逸")
    await Asset.create(novel=project, asset_type=2, canonical_name="青云宗测试大殿")

    # EP1: finished + published to portfolio
    ep1 = await Chapter.create(
        novel=project, number=1, name="第一章 零悟性", content="原文1", screenplay="剧本1"
    )
    ep1_shot = await Scene.create(chapter=ep1, sequence=1, duration=8)
    await Video.create(
        scene=ep1_shot,
        model_type=1,
        status=TaskStatusEnum.completed.value,
        url="/media/ep1-s1.mp4",
    )
    ep1_export = await finished(ep1, revision=2, seconds=24.5)

    archive = await PortfolioWork.create(
        novel_id=project.id,
        title=project.name,
        status="public",
        featured=True,
        featured_order=3,
        revision=4,
    )
    await PortfolioEpisode.create(
        work=archive,
        chapter_id=ep1.id,
        export_id=ep1_export.id,
    )

    # EP2: failed (1 ready shot, 1 failed shot)
    ep2 = await Chapter.create(
        novel=project, number=2, name="第二章 杂役房", content="原文2", screenplay="剧本2"
    )
    ep2_s1 = await Scene.create(chapter=ep2, sequence=1, duration=5)
    ep2_s2 = await Scene.create(chapter=ep2, sequence=2, duration=6)
    await Video.create(
        scene=ep2_s1,
        model_type=1,
        status=TaskStatusEnum.completed.value,
        url="/media/ep2-s1.mp4",
    )
    await Video.create(
        scene=ep2_s2,
        model_type=1,
        status=TaskStatusEnum.failed.value,
        url="",
    )

    # EP3: generating (1 processing shot)
    ep3 = await Chapter.create(
        novel=project, number=3, name="第三章 吐纳术", content="原文3", screenplay="剧本3"
    )
    ep3_s1 = await Scene.create(chapter=ep3, sequence=1, duration=7)
    await Video.create(
        scene=ep3_s1,
        model_type=1,
        status=TaskStatusEnum.running.value,
        url="",
    )

    # EP4: ready_to_compose (all shots ready, not composed yet)
    ep4 = await Chapter.create(
        novel=project, number=4, name="第四章 突破", content="原文4", screenplay="剧本4"
    )
    ep4_s1 = await Scene.create(chapter=ep4, sequence=1, duration=10)
    await Video.create(
        scene=ep4_s1,
        model_type=1,
        status=TaskStatusEnum.completed.value,
        url="/media/ep4-s1.mp4",
    )

    # EP5: in_progress (screenplay ready, 0 shots)
    await Chapter.create(
        novel=project, number=5, name="第五章 药园", content="原文5", screenplay="剧本5"
    )

    # EP6: not_started (text only, blank title falls back to localized episode number)
    await Chapter.create(
        novel=project, number=6, name="   ", content="原文6", screenplay=""
    )

    await GeneralConfig.create(id=1, prompt_language="zh")
    res = await client.get(f"/api/novel/{project.id}/episodes")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["code"] == 0
    data = body["data"]

    assert data["novel_id"] == project.id
    assert data["asset_count"] == 2
    assert data["completed_episode_count"] == 1
    assert data["total_chapter_count"] == 6
    assert data["failed_shot_total"] == 1
    assert data["active_shot_total"] == 1
    assert data["portfolio_status"] == "public"
    assert data["portfolio_featured"] is True
    assert data["portfolio_featured_order"] == 3
    assert data["portfolio_revision"] == 4

    states = [(ep["number"], ep["state"]) for ep in data["episodes"]]
    assert states == [
        (1, "finished"),
        (2, "failed"),
        (3, "generating"),
        (4, "ready_to_compose"),
        (5, "in_progress"),
        (6, "not_started"),
    ]
    assert data["episodes"][0]["latest_export"]["id"] == ep1_export.id
    assert data["episodes"][0]["latest_export"]["published"] is True
    assert data["episodes"][0]["duration_seconds"] == 24.5
    assert data["episodes"][1]["segments"] == ["ready", "failed"]
    assert data["episodes"][5]["title"] == "第 6 集"

    # Overview API also exposes portfolio_status and portfolio_featured
    overview_res = await client.get("/api/novel/overview")
    assert overview_res.status_code == 200
    overview_item = next(
        i for i in overview_res.json()["data"]["items"] if i["id"] == project.id
    )
    assert overview_item["portfolio_status"] == "public"
    assert overview_item["portfolio_featured"] is True


@pytest.mark.asyncio
async def test_project_episodes_api_downsamples_long_episodes_and_handles_empty_or_404(
    client: AsyncClient,
):
    missing = await client.get("/api/novel/999999/episodes")
    assert missing.json()["code"] == 404

    empty = await Novel.create(name="Empty Project")
    empty_res = await client.get(f"/api/novel/{empty.id}/episodes")
    assert empty_res.status_code == 200
    assert empty_res.json()["data"]["episodes"] == []

    # 30 shots with 1 failed shot -> compacted to 24 segments while preserving 'failed'
    long_proj = await Novel.create(name="Long Episode")
    chapter = await Chapter.create(novel=long_proj, number=1, name="", content="")
    for seq in range(1, 31):
        sc = await Scene.create(chapter=chapter, sequence=seq, duration=3)
        await Video.create(
            scene=sc,
            model_type=1,
            status=(
                TaskStatusEnum.failed.value
                if seq == 17
                else TaskStatusEnum.completed.value
            ),
            url="" if seq == 17 else f"/media/s-{seq}.mp4",
        )

    en_res = await client.get(
        f"/api/novel/{long_proj.id}/episodes",
        headers={"Accept-Language": "en-US,en;q=0.9"},
    )
    ep = en_res.json()["data"]["episodes"][0]
    assert ep["title"] == "Episode 1"
    assert len(ep["segments"]) == 24
    assert "failed" in ep["segments"]
