import json

import pytest

from config import settings
from controllers.scene import scene_controller
from models.asset import Asset
from models.chapter import Chapter
from models.config import AiModelConfig, GeneralConfig
from models.novel import Novel
from models.scene import Scene
from schemas.user_skill import UserSkillInput
from services import user_skills
from services.ai_task_executor import ai_task_executor
from services.creation_agent.video_optimizer import (
    RUNTIME_OPTIMIZERS_ROOT,
    optimizer_skill_for_config,
    snapshot_optimizer,
)
from test.test_services.test_strict_text_tasks import mock_model, strict_model  # noqa: F401


@pytest.fixture(autouse=True)
def _disable_local_auth_requirement(monkeypatch):
    monkeypatch.setattr(settings, "AUTH_ENABLED", False)


@pytest.mark.asyncio
async def test_storyboard_builtin_versions_and_user_skill_listing():
    custom = await user_skills.save_skill(
        7,
        UserSkillInput(task="storyboard", name="爽剧快切版", description="三秒一反转", instructions="强化冲突节奏。"),
    )
    listing = await user_skills.list_skills(7, "storyboard")
    items = listing["items"]
    builtins = [item for item in items if item["builtin"]]
    assert [(item["id"], item["version_label"], item["name"]) for item in builtins] == [
        (-1, "1.5", "分镜解析 1.5"),
        (0, "1.0", "分镜解析 1.0"),
    ]
    assert listing["default_skill_id"] == -1
    custom_item = next(item for item in items if item["id"] == custom["id"])
    assert custom_item["version_label"] == "v1"

    detail_15 = await user_skills.detail_skill(7, "storyboard", -1)
    assert detail_15["version_label"] == "1.5"
    assert detail_15["rendering_profile"] == "director_1_5"
    assert any(ref["name"] == "references/director_planning.md" for ref in detail_15["references"])

    detail_10 = await user_skills.detail_skill(7, "storyboard", 0)
    assert detail_10["version_label"] == "1.0"
    assert any(ref["name"] == "references/storyboard.md" for ref in detail_10["references"])

    await user_skills.set_default(7, "storyboard", custom["id"])
    snap = await user_skills.snapshot_method(7, "storyboard")
    assert snap["id"] == custom["id"]
    assert snap["version_label"] == "v1"


@pytest.mark.asyncio
async def test_happywan_optimizer_resolution_and_runtime_fallback():
    direct = snapshot_optimizer("happywan", RUNTIME_OPTIMIZERS_ROOT)
    assert direct["mode"] == "optimize"
    assert direct["skill"] == "happywan-pe"
    assert "HappyWan PE" in direct["files"]["SKILL.md"]

    cfg = await AiModelConfig.create(
        task_type=4,
        name="HappyWan 2.6 官方渠道",
        model="happywan-2.6-i2v",
        video_model_type="wan_3",
        api_protocol="dashscope",
        base_url="https://example.invalid",
        api_key="test-key",
        is_active=True,
    )
    assert optimizer_skill_for_config(cfg) == "happywan-pe"


@pytest.mark.asyncio
async def test_single_pass_fused_storyboard_injects_full_skills_and_persists_dual_prompts(
    strict_model,  # noqa: F811
    monkeypatch,
):
    await GeneralConfig.update_or_create(defaults={"prompt_language": "zh"}, id=1)
    novel = await Novel.create(name="吞天鼎测试", aspect_ratio="16:9", shot_duration_max=15)
    chapter = await Chapter.create(
        novel=novel,
        number=1,
        name="大殿对峙",
        content="苏玄踏入天衍宗宫殿，抬头冷冷看向殿上。",
        screenplay="1-1 天衍宗宫殿 内 夜\n△ 苏玄踏入大殿，冷冷抬头。",
    )
    await Asset.create(
        novel=novel,
        canonical_name="苏玄",
        asset_type=1,
        description="黑衣杂役弟子",
        base_traits="黑发高马尾青年",
        source_chapters=[1],
    )
    await Asset.create(
        novel=novel,
        canonical_name="天衍宗宫殿",
        asset_type=2,
        description="宗门上位者大殿",
        base_traits="青灰石砖与铜烛台大殿",
        source_chapters=[1],
    )
    video_cfg = await AiModelConfig.create(
        task_type=4,
        name="Seedance 2.5 主力",
        model="doubao-seedance-2-5",
        video_model_type="seedance_2_5",
        api_protocol="volcengine_ark",
        base_url="https://example.invalid",
        api_key="test-key",
        is_active=True,
    )

    shot_payload = {
        "duration": 18,
        "description": "苏玄踏入天衍宗宫殿抬头对视",
        "shot_size_and_camera": "中全景低机位仰拍转近景",
        "visual_style": "写实仙侠电影质感",
        "time_setting": "夜",
        "environment": "天衍宗宫殿",
        "spatial_relationships": "苏玄位于殿门内侧中轴线，朝向殿内深处地台",
        "visual_prose": "苏玄推门踏入幽暗的天衍宗宫殿，冷冷抬头望向深处。",
        "format_and_look": "电影级宽银幕景深",
        "lenses_and_filtration": "35mm 变形宽银幕镜头",
        "lighting_and_atmosphere": "青铜烛台暖光与殿门冷月光交织",
        "grade_and_palette": "冷青与暗金对比色调",
        "camera_movement": "跟随苏玄脚步缓推至近景",
        "sound_design": "沉重木门开启声与衣袂风声",
        "transition": "在苏玄抬眸定格处切下一镜",
        "effect_restrictions": ["禁止字幕水印"],
        "allowed_effects": [],
        "visible_asset_names": ["苏玄", "天衍宗宫殿"],
        "actions": [{"start": 0, "end": 18, "text": "苏玄推开殿门迈入并抬头直视前方"}],
        "dialogue": [],
        "narration": [],
        "source_scene_number": "1-1",
        "duration_split_part": None,
        "segments": [],
        "blocking_map": None,
        # Intentionally write bare @苏玄 without braces to verify deterministic marker restoration
        "model_prompt": (
            "【生成目标】\n生成一段古风修真大殿对峙视频。\n\n"
            "【参考素材职责】\n@图片1用于 @苏玄 的五官与黑衣造型；@图片2用于 @{天衍宗宫殿} 的空间布局与冷暖烛火。\n\n"
            "【事件脚本】\n阶段一：@苏玄 推门踏入 @{天衍宗宫殿} 中轴线，镜头缓推至近景收束于抬眸冷视。"
        ),
    }
    requests = mock_model(monkeypatch, {"shots": [shot_payload]})

    task = await scene_controller.generate(
        chapter.id,
        assistant_model_config_id=strict_model.id,
        skill_id=0,
        video_model_config_id=video_cfg.id,
        shot_duration_max=20,
        auto_optimize_video_prompts=True,
    )
    await ai_task_executor.run(task)
    await task.refresh_from_db()
    assert task.status == 3, task.error_message
    # CRITICAL: Strictly ONE LLM request for both storyboard splitting and PE optimization!
    assert len(requests) == 1

    _, user_msg = requests[0]["messages"]
    wire = json.loads(user_msg["content"])
    ref_map = {ref["name"]: ref["content"] for ref in wire["creative_method"]["references"]}
    assert "references/storyboard.md" in ref_map
    assert "video-optimizer/sd25-pe/SKILL.md" in ref_map
    assert "# Seedance 2.5 Prompt Optimizer" in ref_map["video-optimizer/sd25-pe/SKILL.md"]
    assert wire["task_context"]["input"]["shot_duration_range"] == [4, 20]

    schema_props = requests[0]["response_format"]["json_schema"]["schema"]["properties"]["shots"]["items"]["properties"]
    assert "model_prompt" in schema_props

    await novel.refresh_from_db()
    assert novel.video_model_config_id == video_cfg.id
    assert novel.shot_duration_max == 20

    saved_scenes = await Scene.filter(chapter_id=chapter.id).order_by("sequence")
    assert len(saved_scenes) == 1
    saved = saved_scenes[0]
    assert saved.prompt.startswith("【生成目标】")
    assert "@{苏玄}" in saved.prompt
    assert "@{天衍宗宫殿}" in saved.prompt
    assert saved.metadata["video_prompt_model"] == "seedance_2_5"
    assert saved.metadata["generic_video_prompt"].startswith("【")
    assert saved.metadata["video_prompt_versions"]["seedance_2_5"]["prompt"] == saved.prompt
    assert saved.metadata["storyboard_skill"] == {
        "id": 0,
        "name": "分镜解析 1.0",
        "version_label": "1.0",
    }


@pytest.mark.asyncio
async def test_director_1_5_contract_continuous_numbering_os_and_fork_preservation(
    strict_model,  # noqa: F811
    monkeypatch,
):
    from prompts.text_tasks import is_director_1_5_method
    from schemas.text_task_contracts import output_contract

    # 1. Verify strict closed contract compliance for director_1_5
    contract = output_contract("storyboard", duration_range=(1, 30), blocking_maps=False, director_1_5=True)
    assert contract["rendering_profile"] == "director_1_5"

    def check_closed(node):
        if isinstance(node, dict):
            if node.get("type") == "object":
                assert node["additionalProperties"] is False
                assert node["required"] == list(node["properties"])
            for val in node.values():
                check_closed(val)
        elif isinstance(node, list):
            for item in node:
                check_closed(item)

    check_closed(contract["schema"])

    # 2. Forking builtin 1.5 preserves director_1_5 rendering_profile
    detail_15 = await user_skills.detail_skill(9, "storyboard", -1)
    forked = await user_skills.save_skill(
        9,
        UserSkillInput(
            task="storyboard",
            name="我的导演 1.5 特调",
            description="保留 1.5 结构",
            files=detail_15["files"],
        ),
    )
    snap_forked = await user_skills.snapshot_method(9, "storyboard", forked["id"])
    assert is_director_1_5_method(snap_forked) is True

    # 3. End-to-end persistence of split scene continuous cut numbering, OS note, and omitted props block
    await GeneralConfig.update_or_create(defaults={"prompt_language": "zh"}, id=1)
    novel = await Novel.create(name="断情绝义导演版", aspect_ratio="16:9", shot_duration_max=30)
    chapter = await Chapter.create(
        novel=novel,
        number=1,
        name="断情绝义",
        content="苏玄递出炼气丹遭决裂，重伤立誓。",
        screenplay="1-1 杂役峰山脚 外 夜\n△ 苏玄递出玉盒。\n1-2 天衍宗宫殿外 外 夜\n△ 苏玄带伤叩门。",
    )
    await Asset.create(novel=novel, canonical_name="苏玄", asset_type=1, description="杂役弟子", source_chapters=[1, 2])
    await Asset.create(novel=novel, canonical_name="林月儿", asset_type=1, description="外门女修", source_chapters=[1])
    await Asset.create(novel=novel, canonical_name="杂役峰山脚", asset_type=2, description="山脚空地", source_chapters=[1])
    await Asset.create(novel=novel, canonical_name="天衍宗宫殿外", asset_type=2, description="山巅殿门", source_chapters=[1, 2])
    await Asset.create(novel=novel, canonical_name="锦绣玉盒", asset_type=3, description="丹药玉盒", source_chapters=[1])

    payload = {
        "visual_style_anchor": "Feature-grade realistic 3D CG animation, virtual spherical prime lens, stylized PBR rendering",
        "shots": [
            {
                "duration": 10,
                "title": "赠丹决裂",
                "source_scene_number": "1-1",
                "duration_split_part": None,
                "style_label": "电影感",
                "visual_aesthetic": "cold silver moonlight, dramatic contrast, weathered stone textures",
                "environment_lighting": "冷色调月光侧逆光勾勒轮廓，地面阴影浓重。",
                "character_blocking": "林月儿站在山脚中央，苏玄双手捧着锦绣玉盒立于正前方。",
                "content_summary": "苏玄递上锦绣玉盒，林月儿冷声提出断交。",
                "emotional_tone": "清冷、期待、决绝",
                "continuity_requirements": "保持轴线和视线方向一致，画面干净。",
                "visible_asset_names": ["苏玄", "林月儿", "杂役峰山脚", "锦绣玉盒"],
                "cuts": [
                    {
                        "cut_number": 1,
                        "time_of_day": "夜晚",
                        "location": "杂役峰山脚",
                        "duration": 2.5,
                        "shot_size": "全景",
                        "camera_angle": "侧视",
                        "camera_movement": "固定",
                        "opening_state": "林月儿双臂环抱站在山脚",
                        "visual_action": "苏玄快步走入，双手捧着锦绣玉盒递出。",
                        "note": "无",
                        "dialogue_speaker": None,
                        "offscreen_source": None,
                        "dialogue_mode": "none",
                        "dialogue_tone": "",
                        "dialogue_text": "",
                        "sound_effects": "急促的脚步声",
                    },
                    {
                        "cut_number": 2,
                        "time_of_day": "夜晚",
                        "location": "杂役峰山脚",
                        "duration": 3.5,
                        "shot_size": "近景",
                        "camera_angle": "平视",
                        "camera_movement": "固定",
                        "opening_state": "林月儿的面部",
                        "visual_action": "林月儿眼神转冷，嘴唇清晰开合。",
                        "note": "无",
                        "dialogue_speaker": "林月儿",
                        "offscreen_source": None,
                        "dialogue_mode": "onscreen",
                        "dialogue_tone": "冷淡、生硬",
                        "dialogue_text": "从今以后，我们不要再来往了。",
                        "sound_effects": "无",
                    },
                ],
                "transition": "切苏玄僵在原地的反应。",
                "blocking_map": None,
            },
            {
                "duration": 8,
                "title": "重伤立誓",
                "source_scene_number": "1-1",
                "duration_split_part": 2,
                "style_label": "电影感",
                "visual_aesthetic": "cold silver moonlight, dramatic contrast, weathered stone textures",
                "environment_lighting": "冷白月光从右后方逆光落下，泥地落在深影里。",
                "character_blocking": "苏玄独自站在杂役峰山脚泥地上，右手按着胸口望向山巅。",
                "content_summary": "苏玄擦去血迹立誓变强。",
                "emotional_tone": "清冷、决绝、孤绝",
                "continuity_requirements": "保持轴线和视线方向一致，画面干净。",
                "visible_asset_names": ["苏玄", "杂役峰山脚"],
                "cuts": [
                    {
                        "cut_number": 1,  # Deliberately 1 to test deterministic continuous renumbering -> 3
                        "time_of_day": "夜晚",
                        "location": "杂役峰山脚",
                        "duration": 3.5,
                        "shot_size": "近景",
                        "camera_angle": "平视",
                        "camera_movement": "推进",
                        "opening_state": "苏玄的脸部",
                        "visual_action": "镜头缓慢推近，苏玄紧闭双唇，目光锁定前方山巅。",
                        "note": "无",
                        "dialogue_speaker": "苏玄",
                        "offscreen_source": None,
                        "dialogue_mode": "os",
                        "dialogue_tone": "低沉坚定",
                        "dialogue_text": "从今往后，修炼资源都用在我自己身上。",
                        "sound_effects": "无",
                    },
                ],
                "transition": "苏玄转身走向山巅。",
                "blocking_map": None,
            },
            {
                "duration": 5,
                "title": "殿前叩门",
                "source_scene_number": "1-2",
                "duration_split_part": None,
                "style_label": "电影感",
                "visual_aesthetic": "warm candlelit doorway spill against cool moonlight, soft highlight bloom",
                "environment_lighting": "月光与门缝暖黄烛光冷暖对比。",
                "character_blocking": "苏玄立在殿门前石阶上。",
                "content_summary": "苏玄带伤叩响殿门。",
                "emotional_tone": "夜色清冷、暗流涌动",
                "continuity_requirements": "保持轴线和视线方向一致，画面干净。",
                "visible_asset_names": ["苏玄", "天衍宗宫殿外"],
                "cuts": [
                    {
                        "cut_number": 99,  # New scene 1-2 resets deterministically to 1
                        "time_of_day": "夜晚",
                        "location": "天衍宗宫殿外",
                        "duration": 2.5,
                        "shot_size": "全景",
                        "camera_angle": "平视",
                        "camera_movement": "跟随",
                        "opening_state": "苏玄背对镜头立在石阶下",
                        "visual_action": "苏玄迈上石阶重重拍在门环上。",
                        "note": "无",
                        "dialogue_speaker": None,
                        "offscreen_source": None,
                        "dialogue_mode": "none",
                        "dialogue_tone": "",
                        "dialogue_text": "",
                        "sound_effects": "沉重的叩门声",
                    },
                ],
                "transition": "殿门缓缓开启。",
                "blocking_map": None,
            },
        ]
    }
    mock_model(monkeypatch, payload)
    task = await scene_controller.generate(
        chapter.id,
        assistant_model_config_id=strict_model.id,
        skill_id=-1,
        shot_duration_max=30,
        auto_optimize_video_prompts=False,
    )
    await ai_task_executor.run(task)
    await task.refresh_from_db()
    assert task.status == 3, task.error_message

    scenes = await Scene.filter(chapter_id=chapter.id).order_by("sequence")
    assert len(scenes) == 3

    # Scene 1: includes 【道具】 @{锦绣玉盒}, inline asset mentions, duration tokens, and speaker mentions
    assert "### 素材引用" in scenes[0].prompt
    assert "<苏玄>对应@{苏玄}，只采用外貌、发型和服装。" in scenes[0].prompt
    assert "<杂役峰山脚>参考@{杂役峰山脚}，只采用空间布局、建筑和光线，不采用图中人物。" in scenes[0].prompt
    assert "【道具】\n<锦绣玉盒>对应@{锦绣玉盒}，只采用结构、材质和颜色。" in scenes[0].prompt
    assert "镜号：1 | 场次：夜晚 | @{杂役峰山脚} | @{镜头时长:2.5s} | 全景 | 侧视 | 固定 |" in scenes[0].prompt
    assert "台词：[冷淡、生硬] @{林月儿}: 从今以后，我们不要再来往了。" in scenes[0].prompt

    # Outbound video submission unwraps @{镜头时长:2.5s} cleanly to 2.5s while mapping @{资产} to [图N]
    from services.video.content import process_subject_prompt
    outbound_prompt, _ = process_subject_prompt(
        scenes[0].prompt,
        [
            {"name": "苏玄", "images": ["/media/su.png"]},
            {"name": "林月儿", "images": ["/media/lin.png"]},
            {"name": "杂役峰山脚", "images": ["/media/peak.png"]},
            {"name": "锦绣玉盒", "images": ["/media/box.png"]},
        ],
        10,
    )
    assert "<苏玄>对应[图1]，只采用外貌、发型和服装。" in outbound_prompt
    assert "镜号：1 | 场次：夜晚 | [图3] | 2.5s | 全景 | 侧视 | 固定 |" in outbound_prompt
    assert "镜头时长:" not in outbound_prompt

    # Scene 2 (same 1-1 split): omits 【道具】, continues cut_number at 3, formats OS & note without hardcoded spatial bias
    assert "【道具】" not in scenes[1].prompt
    assert "镜号：3 | 场次：夜晚 | @{杂役峰山脚} | @{镜头时长:3.5s} | 近景 | 平视 | 推进 |" in scenes[1].prompt
    assert "| 备注：内心独白（OS）" in scenes[1].prompt
    assert "台词：[低沉坚定] @{苏玄}(内心OS): 从今往后，修炼资源都用在我自己身上。" in scenes[1].prompt
    assert "位于画面右侧外" not in scenes[1].prompt

    # Scene 3 (new scene 1-2): resets cut_number back to 1 and keeps identical visual_style_anchor prefix
    assert "镜号：1 | 场次：夜晚 | @{天衍宗宫殿外} | @{镜头时长:2.5s} | 全景 | 平视 | 跟随 |" in scenes[2].prompt
    assert "强约束内容：" in scenes[2].prompt
    expected_prefix = (
        "[画面美学风格]：Feature-grade realistic 3D CG animation, virtual spherical prime lens, stylized PBR rendering, "
    )
    assert all(expected_prefix in sc.prompt for sc in scenes)
    assert "warm candlelit doorway spill" in scenes[2].prompt

    # Cross-episode persistence: Episode 2 automatically inherits Episode 1's visual_style_anchor when style_key is unchanged
    chapter2 = await Chapter.create(
        novel=novel,
        number=2,
        name="第二集",
        content="苏玄推门步入殿内。",
        screenplay="2-1 天衍宗宫殿外 外 晨\n△ 清晨苏玄推门而出。",
    )
    drifted_ep2_payload = {
        "visual_style_anchor": "Some Drifted Horror Cinema Anchor",
        "shots": [
            {
                **payload["shots"][2],
                "source_scene_number": "2-1",
                "visual_aesthetic": "crisp dawn mist, pale golden rim light, dewy stone steps",
            }
        ],
    }
    ep2_requests = mock_model(monkeypatch, drifted_ep2_payload)
    task_ep2 = await scene_controller.generate(
        chapter2.id,
        assistant_model_config_id=strict_model.id,
        skill_id=-1,
        shot_duration_max=30,
        auto_optimize_video_prompts=False,
    )
    await ai_task_executor.run(task_ep2)
    await task_ep2.refresh_from_db()
    assert task_ep2.status == 3, task_ep2.error_message
    ep2_wire = json.loads(ep2_requests[0]["messages"][1]["content"])
    assert (
        ep2_wire["task_context"]["project"]["visual_style_anchor"]
        == "Feature-grade realistic 3D CG animation, virtual spherical prime lens, stylized PBR rendering"
    )
    ep2_scene = await Scene.get(chapter_id=chapter2.id, sequence=1)
    assert expected_prefix in ep2_scene.prompt
    assert "Some Drifted Horror Cinema Anchor" not in ep2_scene.prompt
    assert "crisp dawn mist" in ep2_scene.prompt

    # Changing project style_key OR editing a Style Library custom style's prompt text invalidates the old anchor
    from models.visual_style import CustomVisualStyle
    from services.storyboard.generator import locked_project_visual_anchor, project_style_signature

    novel.style_key = "anime-japanese"
    await novel.save(update_fields=["style_key"])
    assert await locked_project_visual_anchor(novel, chapter2.id) == ""

    custom_style = await CustomVisualStyle.create(
        team_id=novel.team_id or 0,
        name="水墨赛博",
        image_prompt="水墨与霓虹线条",
        video_prompt="水墨流动与霓虹频闪 v1",
    )
    novel.style_key = f"custom:{custom_style.id}"
    await novel.save(update_fields=["style_key"])
    sig_v1 = await project_style_signature(novel)
    ep2_scene.prompt_params = {
        **(ep2_scene.prompt_params or {}),
        "visual_style_anchor": "Stylized ink-neon animation, crisp brush strokes",
        "visual_style_anchor_sig": sig_v1,
    }
    await ep2_scene.save(update_fields=["prompt_params"])
    assert await locked_project_visual_anchor(novel, chapter.id) == "Stylized ink-neon animation, crisp brush strokes"

    # Edit custom style content in library without changing custom:<id> -> stale anchor automatically invalidated!
    custom_style.video_prompt = "厚涂油画笔触与暖金胶片动态 v2"
    await custom_style.save(update_fields=["video_prompt"])
    assert await locked_project_visual_anchor(novel, chapter.id) == ""

    # 4. Verify English prompt_language="en" rendering matches EnShotExample structure
    from types import SimpleNamespace
    from prompts.storyboard import format_director_1_5_prompt

    en_rendered = format_director_1_5_prompt(
        {
            "style_label": "Cinematic",
            "visual_aesthetic": "Shot on ARRI Alexa 65, sharp spherical lens.",
            "environment_lighting": "The blazing midday sun shines directly from overhead.",
            "character_blocking": "At the center of the Sacrificial Platform, Yun Che kneels.",
            "content_summary": "Heavenly Lord Tianxuan publicly sentences Yun Che.",
            "emotional_tone": "Ominous, oppressive, authoritative",
            "continuity_requirements": "Maintain a consistent axis and eyeline direction. Keep the frame clean.",
        },
        [
            {
                "cut_number": 1,
                "time_of_day": "Day",
                "location": "Xuantian Sect - Sacrificial Platform",
                "duration": 2.5,
                "shot_size": "Medium shot",
                "camera_angle": "High angle",
                "camera_movement": "Static",
                "opening_state": "Yun Che kneels between the light chains",
                "visual_action": "The golden formation chains tighten around his worn robes.",
                "note": "None",
                "dialogue_speaker": None,
                "dialogue_mode": "none",
                "dialogue_tone": "",
                "dialogue_text": "",
                "sound_effects": "Low hum of tightening light chains",
            }
        ],
        [
            SimpleNamespace(name="Yun Che", asset_type="人物", aliases=()),
            SimpleNamespace(name="Xuantian Sect - Sacrificial Platform", asset_type="场景", aliases=()),
        ],
        prompt_language="en",
    )
    assert "Visual Style: Cinematic" in en_rendered
    assert "### Asset References" in en_rendered
    assert "[Props]" not in en_rendered
    assert "[Visual Aesthetic]: Shot on ARRI Alexa 65" in en_rendered
    assert "[Environment and Lighting]:" in en_rendered
    assert "[Character Blocking]:" in en_rendered
    assert "[Content Summary]:" in en_rendered
    assert "[Emotional Tone]: Ominous, oppressive, authoritative" in en_rendered
    assert "[Requirements]: Maintain a consistent axis and eyeline direction. Keep the frame clean." in en_rendered
    assert (
        "Shot: 1 | Scene: Day | @{Xuantian Sect - Sacrificial Platform} | @{镜头时长:2.5s} | Medium shot | High angle | Static | "
        "(@{Yun Che} kneels between the light chains) The golden formation chains tighten around his worn robes. | Note: None"
    ) in en_rendered
    assert "Dialogue: None" in en_rendered
    assert "Sound Effects: Low hum of tightening light chains" in en_rendered
    assert "Strong Constraints:" in en_rendered

    # 5. Online skill trial & custom default disable/delete preserve 1.5 contract and -1 default
    from schemas.user_skill import SkillStatusInput, SkillTrialInput
    from services.skill_trial import prepare_trial

    ctx = SimpleNamespace(team_id=None, user=SimpleNamespace(id=9))
    _, _, _, trial_contract_15 = await prepare_trial(
        SkillTrialInput(
            skill=UserSkillInput(
                task="storyboard",
                name="导演 1.5 试运行",
                description="试运行契约检查",
                files=detail_15["files"],
            ),
            input="1-1 外 山脚 夜\n△ 苏玄站起。",
            model_config_id=strict_model.id,
        ),
        ctx,
    )
    assert trial_contract_15["rendering_profile"] == "director_1_5"
    assert "cuts" in trial_contract_15["schema"]["properties"]["shots"]["items"]["properties"]

    await user_skills.set_default(9, "storyboard", forked["id"])
    assert (await user_skills.list_skills(9, "storyboard"))["default_skill_id"] == forked["id"]
    await user_skills.set_active(9, forked["id"], SkillStatusInput(is_active=False, expected_version=1))
    assert (await user_skills.list_skills(9, "storyboard"))["default_skill_id"] == -1

    # 6. Anti-overfitting & missing time_of_day / narration checks
    zh_empty_tod = format_director_1_5_prompt(
        {"style_label": "写实都市"},
        [
            {
                "cut_number": 1,
                "time_of_day": "",
                "location": "街道拐角",
                "duration": 3,
                "shot_size": "全景",
                "camera_angle": "平视",
                "camera_movement": "跟随",
                "opening_state": "行人匆匆走过路口",
                "visual_action": "红绿灯切换，车流起步。",
                "note": "无",
                "dialogue_speaker": "旁白",
                "dialogue_mode": "narration",
                "dialogue_tone": "平静叙述",
                "dialogue_text": "这座县城的清晨总是从早点摊开始。",
                "sound_effects": "车流声",
            }
        ],
        [],
        prompt_language="zh",
    )
    assert "镜号：1 | 场次： | 街道拐角 |" in zh_empty_tod
    assert "夜晚" not in zh_empty_tod
    assert "台词：[平静叙述] 旁白: 这座县城的清晨总是从早点摊开始。" in zh_empty_tod

    # Strict enum speaker integrity for onscreen/OS, while offscreen_source handles uncarded offscreen voice sources
    from schemas.text_task_contracts import bind_storyboard_candidates
    from services.storyboard.strict_result import storyboard_result

    bound_15 = bind_storyboard_candidates(contract, [{"name": "周岚", "asset_type": "人物"}])
    speaker_schema = bound_15["schema"]["properties"]["shots"]["items"]["properties"]["cuts"]["items"]["properties"]["dialogue_speaker"]
    assert speaker_schema["enum"] == ["周岚", "旁白", "Narrator", None]

    # Unregistered speaker on onscreen or os must fail reference integrity validation
    bad_onscreen_payload = {
        "shots": [
            {
                **payload["shots"][0],
                "cuts": [
                    {
                        **payload["shots"][0]["cuts"][1],
                        "dialogue_speaker": None,
                        "offscreen_source": "路人甲",
                        "dialogue_mode": "onscreen",
                    }
                ],
            }
        ]
    }
    with pytest.raises(ValueError, match="画内对白或内心独白必须引用已登记角色"):
        storyboard_result(
            bad_onscreen_payload,
            "zh",
            [
                SimpleNamespace(name="苏玄", asset_type="人物", aliases=()),
                SimpleNamespace(name="林月儿", asset_type="人物", aliases=()),
                SimpleNamespace(name="杂役峰山脚", asset_type="场景", aliases=()),
                SimpleNamespace(name="锦绣玉盒", asset_type="物品", aliases=()),
            ],
            None,
        )

    zh_offscreen = format_director_1_5_prompt(
        {"style_label": "写实都市"},
        [
            {
                "cut_number": 1,
                "time_of_day": "白天",
                "location": "走廊",
                "duration": 3,
                "shot_size": "近景",
                "camera_angle": "平视",
                "camera_movement": "固定",
                "opening_state": "周岚停步侧听",
                "visual_action": "周岚眉头微挑，闭口听着扬声器。",
                "note": "无",
                "dialogue_speaker": None,
                "offscreen_source": "电台播音",
                "dialogue_mode": "offscreen",
                "dialogue_tone": "平稳播报",
                "dialogue_text": "早高峰路段通行顺畅。",
                "sound_effects": "无",
            }
        ],
        [SimpleNamespace(name="周岚", asset_type="人物", aliases=())],
        prompt_language="zh",
    )
    assert "台词：[平稳播报] 电台播音(画外): 早高峰路段通行顺畅。" in zh_offscreen
    assert "@{电台播音}" not in zh_offscreen

    combined_corpus = json.dumps(contract["schema"], ensure_ascii=False) + "\n" + "\n".join(
        f["content"] for f in detail_15["files"] if f["encoding"] == "utf-8"
    )
    for leaked in (
        "苏玄", "林月儿", "凌清寒", "天衍宗", "杂役峰", "锦绣玉盒", "炼气丹", "微型玉鼎", "不用你管", "是又怎样", "沈舟", "顾绯",
        "羽宁", "腕式终端", "雾港", "陆明", "豆包", "鱼竿", "朱由校", "懋德殿", "耳鸣",
        "林云风", "极彩虹", "铁锹", "东方胜", "食铁兽", "觉醒石",
    ):
        assert leaked not in combined_corpus, f"Overfitted token leaked into 1.5 skill/contract: {leaked}"
