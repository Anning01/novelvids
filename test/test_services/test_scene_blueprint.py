import json
import subprocess
import sys
from pathlib import Path
from xml.etree.ElementTree import fromstring, tostring

import pytest
from schemas.scene import BlockingMap
from prompts.skills.scripts.draw_blocking import draw
from services.storyboard.blocking_reference import blocking_source, standalone_svg

LAYOUT = {"id": "hall-a", "name": "展厅", "orientation": "北在上", "features": [
    {"name": "展台", "kind": "footprint", "points": [{"x": 20,"y": 20},{"x": 20,"y": 60},{"x": 40,"y": 40}]}]}
SHOT = {"orientation": "北在上", "assets": [{"name": "访客", "x": 28, "y": 40, "kind": "person", "heading": 90}],
        "cameras": [{"x": 30, "y": 60, "target": "访客", "frame": [{"x": 17,"y": 30},{"x": 40,"y": 30}],
                     "framing":"平视中景","beat":"访客趋近展台。"}]}


def test_portable_shared_base_has_identical_geometry_and_labels(tmp_path):
    script = Path("prompts/skills/scripts/draw_blocking.py").resolve()
    (tmp_path/"layout.json").write_text(json.dumps(LAYOUT))
    (tmp_path/"shot.json").write_text(json.dumps(SHOT))
    def render(*args):
        subprocess.run([sys.executable,"-I","-S",script,"shot.json","shot.svg","--layout","layout.json",*args],
                       cwd=tmp_path,check=True)
        return fromstring((tmp_path/"shot.svg").read_bytes())
    base, shot = render("--base-only"), render()
    assert tostring(base.find(".//*[@id='scene-layout']")) == tostring(shot.find(".//*[@id='scene-layout']"))
    assert not list(base.find(".//*[@id='shot-overlay']"))
    assert shot.find(".//*[@id='shot-overlay']/{*}polygon") is not None
    plan = BlockingMap.model_validate({**SHOT,"layout":LAYOUT})
    assert standalone_svg(draw(plan.model_dump(exclude_none=True)).encode())
    assert blocking_source(9, {}, {"blocking_map":plan.model_dump(),"segments":[]}) == "/api/scene/9/blocking-map.svg"
    with pytest.raises(ValueError, match="different layout"):
        draw(plan.model_dump(), {**LAYOUT,"id":"another"})


@pytest.mark.asyncio
async def test_next_episode_reads_only_its_location_layout():
    from models.asset import Asset
    from models.chapter import Chapter
    from models.novel import Novel
    from models.scene import Scene
    from schemas.scene import SceneEntity
    from services.storyboard.appearances import existing_scene_layouts

    novel = await Novel.create(name="场地图")
    first = await Chapter.create(novel=novel, number=1, name="一", content="开场")
    second = await Chapter.create(novel=novel, number=2, name="二", content="重返")
    asset = await Asset.create(novel=novel, canonical_name=LAYOUT["name"], asset_type=2)
    scene = await Scene.create(chapter=first, sequence=1, prompt_params={"blocking_map": {**SHOT, "layout": LAYOUT}})
    await scene.assets.add(asset)
    location = SceneEntity(name=asset.canonical_name, description="室内", aliases=[], asset_type="场景", asset_id=asset.id)
    assert await existing_scene_layouts(second, [location]) == {"hall-a": LAYOUT}
    assert await existing_scene_layouts(second, [location.model_copy(update={"name": "另一形态"})]) == {}


def test_model_plan_is_normalized_before_the_storyboard_is_saved():
    """Repeats and stray targets used to reach storage, then failed video generation."""
    from services.storyboard.strict_result import blocking_map
    plan = blocking_map({"orientation": "北在上", "layout": LAYOUT,
        "assets": [{"name": "访客", "x": 28, "y": 40, "kind": "person"},
                   {"name": "访客", "x": 60, "y": 130, "kind": "person"}],
        "cameras": [{"x": 30, "y": 60, "target": "访客", "frame": {"left": {"x": 17, "y": 30}, "right": {"x": 40, "y": 30}},
                     "framing": "平视中景", "beat": "访客趋近展台。"}]})
    assert [asset.name for asset in plan.assets] == ["访客", "访客#2"]
    assert [asset.x for asset in plan.assets] == [28, 60]
    assert plan.assets[1].y == 100
    assert plan.cameras[0].target == "访客" and plan.cameras[0].frame[0].x == 17
    assert draw(plan.model_dump(exclude_none=True))


def test_plan_that_cannot_be_drawn_is_dropped_not_stored():
    from services.storyboard.strict_result import blocking_map
    assert blocking_map(None) is None
    assert blocking_map({"orientation": "", "assets": [], "cameras": [{"x": 1, "y": 1, "target": "谁"}]}) is None


@pytest.mark.parametrize("change", [{"id":"another-id"}, {"features": LAYOUT["features"] * 2}])
def test_generation_cannot_redraw_same_location(change):
    from types import SimpleNamespace
    from prompts.skill_pack import SkillSnapshot, snapshot_skills
    from services.storyboard.validation import prepare_skill_storyboard
    plan = BlockingMap.model_validate({**SHOT,"layout": {**LAYOUT, **change}})
    result = SimpleNamespace(shots=[SimpleNamespace(blocking_map=plan, duration_split_part=2)])
    with pytest.raises(ValueError, match="复用"):
        prepare_skill_storyboard(result, SkillSnapshot.model_validate(snapshot_skills()), "zh", [], "cinematic",
                                 scene_layouts={"hall-a": LAYOUT})


@pytest.mark.asyncio
async def test_model_supplies_distinct_shot_positions_and_receives_previous_camera():
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from schemas.scene import SceneEntity
    from services.storyboard.blocking_plans import place_shot, NewLocationPlacement, ShotPlacement
    from prompts.skill_pack import SkillSnapshot, snapshot_skills
    from test.test_services.test_prompt_language import _shot

    first = NewLocationPlacement.model_validate({**SHOT,'layout':LAYOUT})
    reverse = ShotPlacement.model_validate({**SHOT,'cameras':[{**SHOT['cameras'][0], 'x':65, 'framing':'反打近景'}]})
    execution = SimpleNamespace(snapshot=SkillSnapshot.model_validate(snapshot_skills()),
        generate=AsyncMock(side_effect=[first, reverse]))
    layouts = {}
    shot = _shot()
    shot.visible_asset_names = ['展厅','访客']
    entities = [SceneEntity(name='展厅', asset_type='场景', aliases=[],description='展厅'),
                SceneEntity(name='访客', asset_type='人物',aliases=[],description='访客')]
    wide = await place_shot(execution, shot, entities, layouts, None, '剧本', 'one')
    state = {'map':wide.blocking_map.model_dump(), 'actions':wide.actions, 'transition':wide.transition}
    close = await place_shot(execution, shot, entities, layouts, state, '剧本', 'two')
    calls = execution.generate.await_args_list
    assert [c.args[2] for c in calls] == [NewLocationPlacement, ShotPlacement]
    assert all(c.kwargs['activity_label'] == f'补充第 {shot.sequence} 镜空间定位图' for c in calls)
    assert calls[1].args[1]['previous_shot'] == state
    assert wide.blocking_map.layout == close.blocking_map.layout
    assert wide.blocking_map.cameras != close.blocking_map.cameras
    assert draw(wide.blocking_map.model_dump(exclude_none=True)) != draw(close.blocking_map.model_dump(exclude_none=True))
