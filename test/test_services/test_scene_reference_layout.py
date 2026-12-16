import pytest

from models.asset import Asset
from models.novel import Novel
from prompts.reference import (
    SCENE_FOUR_VIEW,
    SCENE_SINGLE_VIEW,
    apply_scene_reference_layout,
    detect_scene_reference_layout,
    extract_scene_core_description,
    is_complete_reference_prompt,
)
from prompts.skill_pack import snapshot_skills
from services.creation_agent.prompt_standards import CreationPromptStandards
from services.creation_agent.skill_execution import SkillExecution, current_execution


def test_scene_reference_layout_round_trip_zh():
    core = (
        "天衍宗宫殿内部是一处宽阔而幽静的东方修真宗门上位者寝殿，空间开阔、纵深感强，层高约六米。"
        "殿内偏里侧设有低矮宽敞的木质地台，台上摆放一张深色硬木雕花床榻。"
    )
    four_view = apply_scene_reference_layout(core, layout=SCENE_FOUR_VIEW, aspect_ratio="16:9", language="zh")
    assert four_view.startswith("生成四宫格画面，展示同一个空场景的四个环境机位，画幅 16:9。")
    assert "场景描述:\n\n" + core in four_view
    assert four_view.endswith("四格都是空场景：只保留环境与固定陈设。包括远景、门窗及反射在内，画面中没有人物、动物、剪影或角色倒影。")
    assert detect_scene_reference_layout(four_view) == SCENE_FOUR_VIEW
    assert is_complete_reference_prompt(four_view)

    single_view = apply_scene_reference_layout(four_view, layout=SCENE_SINGLE_VIEW, aspect_ratio="16:9", language="zh")
    assert single_view.startswith("生成单幅空场景画面，画幅 16:9。")
    assert "四宫格" not in single_view
    assert "四个环境机位" not in single_view
    assert "四格" not in single_view
    assert core in single_view
    assert extract_scene_core_description(single_view) == core
    assert detect_scene_reference_layout(single_view) == SCENE_SINGLE_VIEW
    assert is_complete_reference_prompt(single_view)

    restored = apply_scene_reference_layout(single_view, layout=SCENE_FOUR_VIEW, aspect_ratio="16:9", language="zh")
    assert restored == four_view


def test_scene_reference_layout_round_trip_en_and_single_newline_compat():
    core_en = "Ancient stone courtyard surrounded by pine trees, soft misty dawn lighting, wet flagstones."
    four_en = apply_scene_reference_layout(core_en, layout=SCENE_FOUR_VIEW, aspect_ratio="9:16", language="en")
    assert four_en.startswith("Create a four-panel environment reference sheet of the same unoccupied location in a 9:16 frame.")
    single_en = apply_scene_reference_layout(four_en, layout=SCENE_SINGLE_VIEW, aspect_ratio="9:16", language="en")
    assert single_en.startswith("Create a single-frame unoccupied environment image in a 9:16 frame.")
    assert "four-panel" not in single_en
    assert "four views" not in single_en.lower()
    assert extract_scene_core_description(single_en) == core_en
    assert apply_scene_reference_layout(single_en, layout=SCENE_FOUR_VIEW, aspect_ratio="9:16", language="en") == four_en

    legacy = "生成四宫格画面，展示同一个场景\n场景描述：青石桥面与薄雾河岸"
    assert extract_scene_core_description(legacy) == "青石桥面与薄雾河岸"
    # Explicit wrapper text takes precedence over stale metadata so UI and prompt never diverge.
    assert detect_scene_reference_layout(four_en, {"reference_layout": SCENE_SINGLE_VIEW}) == SCENE_FOUR_VIEW
    assert detect_scene_reference_layout(single_en, {"reference_layout": SCENE_FOUR_VIEW}) == SCENE_SINGLE_VIEW
    assert detect_scene_reference_layout("纯文本空景描述", {"reference_layout": SCENE_SINGLE_VIEW}) == SCENE_SINGLE_VIEW


@pytest.mark.asyncio
async def test_creation_prompt_standards_resolves_single_scene_contract():
    novel = await Novel.create(name="场景单图规范项目", aspect_ratio="16:9")
    single_scene = await Asset.create(
        novel=novel,
        canonical_name="摘星峰山脚",
        asset_type=2,
        base_traits="生成单幅空场景画面，画幅 16:9。",
        metadata={"reference_layout": SCENE_SINGLE_VIEW},
    )
    four_scene = await Asset.create(
        novel=novel,
        canonical_name="天衍宫大殿",
        asset_type=2,
        base_traits="生成四宫格画面，展示同一个空场景的四个环境机位，画幅 16:9。",
    )
    standards = CreationPromptStandards(novel.id)
    assert await standards.asset_kind(single_scene) == ("scene", SCENE_SINGLE_VIEW)
    assert await standards.asset_kind(four_scene) == ("scene", SCENE_FOUR_VIEW)

    from unittest.mock import AsyncMock

    execution = SkillExecution(
        params={"skill_snapshot": snapshot_skills(), "prompt_language": "zh"},
        message=None,
        before_request=AsyncMock(),
    )
    token = current_execution.set(execution)
    try:
        single_contract = await standards.contract("scene", SCENE_SINGLE_VIEW)
        assert single_contract["reference_layout"] == SCENE_SINGLE_VIEW
        assert single_contract["asset_contract"]["task"].startswith("生成单幅空场景画面，画幅 16:9。")
        assert "四宫格" not in single_contract["asset_contract"]["task"]
        assert "四格" not in single_contract["asset_contract"]["suffix"]

        four_contract = await standards.contract("scene", SCENE_FOUR_VIEW)
        assert four_contract["reference_layout"] == SCENE_FOUR_VIEW
        assert four_contract["asset_contract"]["task"].startswith("生成四宫格画面")
    finally:
        current_execution.reset(token)
