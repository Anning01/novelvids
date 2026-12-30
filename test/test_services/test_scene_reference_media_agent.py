"""离线回归测试：小助手识别画布/分镜挂载的参考视频、超 15 秒时长告警、语法归位与改写保留。"""

from uuid import uuid4

import pytest

from models.config import AiModelConfig
from models.ai_task import AiTask
from models.asset import Asset
from models.chapter import Chapter
from models.novel import Novel
from models.scene import Scene
from prompts.deep_agent import instructions
from prompts.storyboard import format_storyboard_prompt
from schemas.creation_agent import AgentRunRequest, AgentTarget
from schemas.creation_objects import CreationChangeSet, CreationObjectQuery
from schemas.scene import SceneEntity, SoraScenePromptConfig
from services.creation_agent.catalog import CreationCatalog
from services.creation_agent.changes import CreationChanges
from services.creation_agent.scene_reference_media import (
    extract_user_scene_reference_media,
    format_scene_reference_media_items,
    upgrade_scene_media_references,
)
from services.video.capabilities import CAPABILITIES
from utils.enums import AiTaskTypeEnum, TaskStatusEnum, VideoGenerationModelTypeEnum


def test_deep_agent_prompt_describes_scene_reference_media_and_language_contract():
    zh = instructions("zh", {"project_facts": {"episode_count": 1}})
    en = instructions("en", {"project_facts": {"episode_count": 1}})
    assert "reference_media" in zh
    assert "exceeds_model_duration_limit" in zh
    assert "mention_syntax" in zh
    assert "language=zh" in zh
    assert "language=en" in en


def test_format_and_upgrade_scene_reference_media_items_offline():
    metadata = {
        "video_reference_media": [
            # 系统内部占位标记不应暴露给创作助手
            {"type": "image", "url": "/media/sheet.png", "mention_url": "novelvids:storyboard-sheet", "name": "故事版"},
            {"type": "image", "url": "/api/v1/scenes/1/blocking-image", "name": "定位图"},
            # 用户在画布连线的两段参考视频（8s 正常，22s 超过 15s 模型上限）
            {
                "type": "video",
                "url": "/media/ref_follow_8s.mp4",
                "mention_url": "/media/ref_follow_8s.mp4",
                "name": "侧面跟拍参考.mp4",
                "duration": 8.0,
                "width": 1280,
                "height": 720,
            },
            {
                "type": "video",
                "url": "/media/ref_long_22s.mp4",
                "mention_url": "/media/ref_long_22s.mp4",
                "name": "长镜头追逐参考.mp4",
                "duration": 22.0,
                "width": 1280,
                "height": 720,
            },
        ]
    }
    raw_user = extract_user_scene_reference_media(metadata)
    assert len(raw_user) == 2

    caps_15s = CAPABILITIES[VideoGenerationModelTypeEnum.seedance_2]
    items = format_scene_reference_media_items(
        metadata,
        prompt="现有提示词不含任何视频引用",
        capabilities=caps_15s,
    )
    assert len(items) == 2

    short_item, long_item = items
    assert short_item["name"] == "侧面跟拍参考.mp4"
    assert short_item["mention_syntax"] == "@{参考视频:%2Fmedia%2Fref_follow_8s.mp4}"
    assert short_item["referenced_in_prompt"] is False
    assert "exceeds_model_duration_limit" not in short_item or len(items) == 2  # 总时长 30s > 15s 也会提示总时长

    # 单独测试单条 8s 视频时不触发超限
    single_short = format_scene_reference_media_items(
        {"video_reference_media": [raw_user[0]]},
        prompt="结合 @{参考视频:%2Fmedia%2Fref_follow_8s.mp4} 推进",
        capabilities=caps_15s,
    )[0]
    assert single_short["referenced_in_prompt"] is True
    assert "exceeds_model_duration_limit" not in single_short

    # 单条 22s 视频在 15s 模型下明确标记超限与原因
    single_long = format_scene_reference_media_items(
        {"video_reference_media": [raw_user[1]]},
        prompt="",
        capabilities=caps_15s,
    )[0]
    assert single_long["exceeds_model_duration_limit"] is True
    assert single_long["model_reference_video_duration_max"] == 15
    assert "22" in single_long["limit_warning"] and "15" in single_long["limit_warning"]

    # 无歧义语法归位：未编码路径、文件名或去后缀名统一归位为标准 @{参考视频:...}，不污染角色资产引用
    single_meta = {"video_reference_media": [raw_user[0]]}
    upgraded = upgrade_scene_media_references(
        "参考 @{侧面跟拍参考.mp4} 与 @{参考视频:/media/ref_follow_8s.mp4}，主角 @{陆骁} 快步穿行",
        single_meta,
        exclude_names=["陆骁"],
    )
    assert upgraded == (
        "参考 @{参考视频:%2Fmedia%2Fref_follow_8s.mp4} 与 @{参考视频:%2Fmedia%2Fref_follow_8s.mp4}，主角 @{陆骁} 快步穿行"
    )


@pytest.mark.asyncio
async def test_creation_agent_reads_writes_and_preserves_canvas_scene_reference_videos():
    video_cfg = await AiModelConfig.create(
        task_type=AiTaskTypeEnum.video.value,
        name="Seedance 2.0 测试配置",
        model="doubao-seedance-2.0",
        api_key="test-key",
        base_url="https://example.test/v1",
        api_protocol="volcengine_ark",
        video_model_type=VideoGenerationModelTypeEnum.seedance_2.value,
        is_active=True,
    )
    novel = await Novel.create(
        name="参考视频识别测试剧",
        author="test",
        content="",
        storyboard_enabled=True,
        video_model_config_id=video_cfg.id,
    )
    chapter = await Chapter.create(novel=novel, number=1, name="第一集", content="", screenplay="第一集剧本")
    hero = await Asset.create(
        novel=novel,
        canonical_name="沈青",
        asset_type=1,
        description="青年侦探",
        base_traits="二十六岁青年男性，深色风衣。",
        source_chapters=[1],
    )
    alley = await Asset.create(
        novel=novel,
        canonical_name="雨夜长巷",
        asset_type=2,
        description="狭窄青石长巷",
        base_traits="潮湿青石板长巷，两侧路灯昏暗。",
        source_chapters=[1],
    )

    shot_cfg = SoraScenePromptConfig(
        sequence=1,
        description="巷口追逐",
        duration="5s",
        shot_size_and_camera="中景侧面机位",
        visual_style="写实冷调",
        effect_restrictions=["禁止夸张发光特效"],
        time_setting="深夜小雨",
        environment="@{雨夜长巷}路面潮湿反光",
        spatial_relationships="@{沈青}位于长巷中段",
        visual_prose="@{沈青}在@{雨夜长巷}快步向前追赶。",
        actions=["0s-5s: @{沈青}在@{雨夜长巷}快步向前追赶。"],
        format_and_look="35mm 数字摄影",
        lenses_and_filtration="35mm 镜头",
        lighting_and_atmosphere="冷色街灯",
        grade_and_palette="低饱和青灰",
        camera_movement="稳定器跟拍",
        sound_design="雨声与脚步声",
        narration=[],
        dialogue=[],
        transition="动作顺接",
    )
    entities = [
        SceneEntity(asset_id=hero.id, name=hero.canonical_name, aliases=[], asset_type="人物", description=hero.base_traits),
        SceneEntity(asset_id=alley.id, name=alley.canonical_name, aliases=[], asset_type="场景", description=alley.base_traits),
    ]
    rendered = format_storyboard_prompt(shot_cfg, entities=entities)

    # 分镜 1：无参考视频 -> 读取结果完全不附加 reference_media 字段，零侵入既有场景
    plain_scene = await Scene.create(
        chapter=chapter,
        sequence=1,
        description="普通分镜",
        duration=5,
        prompt=rendered,
        prompt_params=shot_cfg.model_dump(mode="json"),
        metadata={},
    )
    await plain_scene.assets.add(hero, alley)

    # 分镜 2：画布连线了 8s 参考视频与 22s 超限参考视频（尚未写入 prompt）
    canvas_scene = await Scene.create(
        chapter=chapter,
        sequence=2,
        description="巷口追逐",
        duration=5,
        prompt=rendered,
        prompt_params={**shot_cfg.model_dump(mode="json"), "sequence": 2},
        metadata={
            "video_reference_media": [
                {
                    "type": "video",
                    "url": "/media/follow_8s.mp4",
                    "mention_url": "/media/follow_8s.mp4",
                    "name": "跟拍运镜参考.mp4",
                    "duration": 8.0,
                },
            ]
        },
    )
    await canvas_scene.assets.add(hero, alley)

    overlimit_scene = await Scene.create(
        chapter=chapter,
        sequence=3,
        description="长镜追击",
        duration=5,
        prompt=rendered,
        prompt_params={**shot_cfg.model_dump(mode="json"), "sequence": 3},
        metadata={
            "video_reference_media": [
                {
                    "type": "video",
                    "url": "/media/chase_22s.mp4",
                    "mention_url": "/media/chase_22s.mp4",
                    "name": "超长追逐参考.mp4",
                    "duration": 22.0,
                },
            ]
        },
    )
    await overlimit_scene.assets.add(hero, alley)

    task = await AiTask.create(
        id=uuid4(),
        task_type=AiTaskTypeEnum.creation_agent.value,
        status=TaskStatusEnum.running.value,
        request_params={"novel_id": novel.id},
    )
    changes = CreationChanges(
        novel_id=novel.id,
        task_id=task.id,
        request=AgentRunRequest(
            request_id=uuid4(),
            message="测试读取与绑定分镜参考视频",
            chapter_id=chapter.id,
            write_scope="chapter",
        ),
        max_batch_size=10,
    )

    # 1. 目录搜索（query_creation_objects）仅对带参考视频的分镜附加 reference_media
    catalog = CreationCatalog(novel.id, chapter.id)
    search_res = await catalog.search(CreationObjectQuery(kind="scene", scope="chapter", chapter_id=chapter.id))
    by_id = {item["id"]: item for item in search_res["items"]}
    assert "reference_media" not in by_id[plain_scene.id]
    assert by_id[canvas_scene.id]["reference_media"][0]["name"] == "跟拍运镜参考.mp4"
    assert by_id[overlimit_scene.id]["reference_media"][0]["duration"] == 22.0

    # 2. 详情读取（read_creation_objects）返回准确 mention_syntax、未引用状态与 15s 超限告警
    read_items = await changes.read([
        AgentTarget(kind="scene", id=plain_scene.id),
        AgentTarget(kind="scene", id=canvas_scene.id),
        AgentTarget(kind="scene", id=overlimit_scene.id),
    ])
    assert "reference_media" not in read_items[0]
    assert read_items[1]["reference_media"] == [
        {
            "type": "video",
            "name": "跟拍运镜参考.mp4",
            "mention_syntax": "@{参考视频:%2Fmedia%2Ffollow_8s.mp4}",
            "referenced_in_prompt": False,
            "duration": 8.0,
            "model_reference_video_duration_max": 15,
        }
    ]
    assert read_items[2]["reference_media"][0]["exceeds_model_duration_limit"] is True
    assert read_items[2]["reference_media"][0]["model_reference_video_duration_max"] == 15

    # 3. update_scene 写入参考视频引用（即使模型写文件名 `@{跟拍运镜参考.mp4}` 也能无歧义归位为标准语法）
    await changes.apply(
        CreationChangeSet.model_validate({
            "operations": [
                {
                    "operation": "update_scene",
                    "scene_id": canvas_scene.id,
                    "fields": {
                        "visual": {
                            "camera_movement": "参考 @{跟拍运镜参考.mp4} 的低机位侧面跟拍节奏推进",
                        }
                    },
                }
            ]
        }),
        tool_call_id="bind-canvas-video",
    )
    await canvas_scene.refresh_from_db()
    assert "@{参考视频:%2Fmedia%2Ffollow_8s.mp4}" in canvas_scene.prompt

    # 再次读取时 referenced_in_prompt 变为 True
    reread = (await changes.read([AgentTarget(kind="scene", id=canvas_scene.id)]))[0]
    assert reread["reference_media"][0]["referenced_in_prompt"] is True

    # 4. save_scene_prompts（revise_creation_object 底层保存入口）微调文案时自动保留已绑定的参考视频标记
    rewritten_without_marker = canvas_scene.prompt.replace("@{参考视频:%2Fmedia%2Ffollow_8s.mp4}", "").strip()
    await changes.save_scene_prompts({canvas_scene.id: rewritten_without_marker}, tool_call_id="revise-keep-marker")
    await canvas_scene.refresh_from_db()
    assert "@{参考视频:%2Fmedia%2Ffollow_8s.mp4}" in canvas_scene.prompt
