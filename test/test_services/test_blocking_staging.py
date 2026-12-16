from types import SimpleNamespace
from unittest.mock import AsyncMock
from xml.etree import ElementTree as ET

import pytest

from prompts.skills.scripts.draw_blocking import draw
from schemas.scene import SceneEntity
from services.storyboard.blocking_reference import standalone_svg
from test.test_services.test_scene_blueprint import SHOT, LAYOUT


def pt(x, y):
    return {'x': x, 'y': y}


def actor(name, x, y, **kw):
    return dict(name=name, kind='person', x=x, y=y, **kw)


def camera(x, y, target='甲', **kw):
    return dict(x=x, y=y, target=target, framing='中景', **kw)


def test_prompt_is_primary_even_with_a_previous_plan():
    from services.storyboard.blocking_staging import apply_prompt
    original = {**SHOT, 'layout': LAYOUT}
    out = apply_prompt(original, '@{访客}站在展台右侧，面向左方。C1 对准访客。')
    assert out['assets'][0]['x'] > 40 and out['assets'][0]['heading'] == 270
    assert original['assets'][0]['x'] == 28


@pytest.mark.asyncio
async def test_saved_placement_includes_shot_prompt_and_asset_descriptions():
    from services.storyboard.blocking_plans import place_shot, NewLocationPlacement
    from prompts.skill_pack import SkillSnapshot, snapshot_skills
    from test.test_services.test_prompt_language import _shot
    execution = SimpleNamespace(snapshot=SkillSnapshot.model_validate(snapshot_skills()),
                                generate=AsyncMock(return_value=NewLocationPlacement.model_validate({**SHOT, 'layout': LAYOUT})))
    shot = _shot().model_copy(update={'prompt': '访客站在展台右侧。', 'visible_asset_names': ['展厅', '访客']})
    entities = [SceneEntity(name='展厅', asset_type='场景', aliases=[], description='西侧有展台'),
                SceneEntity(name='访客', asset_type='人物', aliases=[], description='穿灰衣')]
    result = await place_shot(execution, shot, entities, {}, None, '访客原来在左侧。', 'test')
    facts = execution.generate.await_args.args[1]
    assert facts['shot']['prompt'] == shot.prompt
    assert [e['description'] for e in facts['entities']] == ['西侧有展台', '穿灰衣']
    assert result.blocking_map.assets[0].x > 40
    guide = execution.generate.await_args.kwargs['additional_instructions']
    assert 'shot.prompt' in guide and 'model_prompt' in guide and '分镜提示词' in guide


def test_coverage_includes_off_axis_target_and_costar():
    from prompts.skills.scripts.blocking_geometry import solve, contains
    plan = {'assets': [actor('甲', 85, 50), actor('乙', 41, 48)],
            'cameras': [camera(50, 90, subjects=['乙'], frame=[pt(30, 10), pt(70, 10)])]}
    solved = solve(plan)
    cam = solved['cameras'][0]
    assert all(contains(cam, item) for item in plan['assets'])
    assert cam['target'] == '甲'


def test_wall_occlusion_axis_and_path():
    from prompts.skills.scripts.blocking_geometry import solve, clear, contains
    wall = dict(kind='wall', name='隔墙', points=[pt(45, 22), pt(45, 80)])
    plan = {'layout': {**LAYOUT, 'features': [wall]}, 'axis': ['甲', '乙'],
            'assets': [actor('甲', 65, 40, end=pt(28, 40)), actor('乙', 80, 40)],
            'cameras': [camera(22, 66), camera(88, 14, '乙')]}
    solved = solve(plan)
    first, second = solved['cameras']
    assert (first['y'] - 40) * (second['y'] - 40) > 0
    assert clear(first, solved['assets'][0], [wall])
    assert contains(first, solved['assets'][0])
    person = solved['assets'][0]
    steps = [person, *person['route'], person['end']]
    assert len(steps) > 2 and all(clear(a, b, [wall]) for a, b in zip(steps, steps[1:]))


def test_legacy_svg_has_real_camera_and_walk_layers():
    plan = dict(orientation='北', assets=[actor('甲', 55, 50, end=pt(67, 47))], cameras=[camera(50, 90)])
    root = ET.fromstring(standalone_svg(draw(plan).encode()))
    assert root.find(".//*[@id='shot-overlay']/{*}polygon") is not None
    assert root.find(".//*[@id='camera-1']") is not None
    assert root.find(".//*[@id='walk-1']") is not None
    assert 'C1' in ''.join(root.itertext())


def test_screen_left_and_right_follow_camera_not_map_and_allow_explicit_cross():
    from prompts.skills.scripts.blocking_geometry import solve, cross
    from services.storyboard.blocking_staging import apply_prompt
    plan = {'assets': [actor('甲', 30, 50), actor('乙', 70, 50)], 'axis': ['甲', '乙'],
            'cameras': [camera(52, 22), camera(50, 91, cross_axis=True)]}
    edited = apply_prompt(plan, '镜头1：甲在画面左侧，乙在画面右侧。镜头2：甲在画面右侧，乙在画面左侧。')
    solved = solve(edited)
    c1, c2 = solved['cameras']
    assert cross(c1, *plan['assets']) > 0 and cross(c2, *plan['assets']) < 0
    assert solved['assets'][0]['x'] == 30


def test_move_camera_selects_correct_position_at_each_cut():
    from prompts.skills.scripts.blocking_geometry import solve, contains
    person = actor('甲', 18, 40, end=pt(83, 40), move_camera=2)
    plan = {'assets':[person], 'cameras':[camera(20, 70), camera(50, 88, phase='move'), camera(80, 70)]}
    first, moving, last = solve(plan)['cameras']
    assert contains(first, person) and not contains(first, person['end'])
    assert contains(moving, person) and contains(moving, person['end'])
    assert contains(last, person['end']) and not contains(last, person)


def test_disconnected_route_warns_without_drawing_through_a_wall():
    from prompts.skills.scripts.blocking_geometry import solve
    wall = dict(kind='wall', name='墙', points=[pt(40, 0), pt(40, 100)])
    plan = dict(layout={'features': [wall]}, assets=[actor('甲', 22, 50, end=pt(60, 50))], cameras=[camera(22, 80)])
    staged = solve(plan)
    assert staged['warnings'] and staged['assets'][0]['end'] is None
    assert plan['assets'][0]['end'] == pt(60, 50)


@pytest.mark.parametrize('director', [True, False])
@pytest.mark.parametrize('language', ['zh', 'en'])
def test_wire_schema_and_prompt_priority(director, language):
    from prompts.skill_pack import SkillSnapshot, instructions, snapshot_skills
    from schemas.text_task_contracts import output_contract
    contract = output_contract('storyboard', duration_range=(1, 30), blocking_maps=True,
                               director_1_5=director, include_model_prompt=True)
    fields = contract['schema']['properties']['shots']['items']['properties']
    assert list(fields).index('model_prompt') < list(fields).index('blocking_map')
    props = fields['blocking_map']['properties']
    assert 'light' in props['assets']['items']['properties']['kind']['enum']
    assert {'subjects', 'screen_order', 'phase', 'cross_axis'} <= set(props['cameras']['items']['required'])
    guide = SkillSnapshot.model_validate(snapshot_skills())
    assert 'shot.prompt' in instructions(guide, language, 'storyboard')
    assert '不得猜测' in guide.read('blocking_guide')


def test_solid_limits_coverage_and_labels_are_escaped():
    from prompts.skills.scripts.blocking_geometry import visible_fan
    wall = dict(kind='wall', name='隔墙', points=[pt(0, 45), pt(100, 45)])
    fan = visible_fan(pt(50, 80), pt(22, 25), pt(80, 25), [wall])
    assert min(p['y'] for p in fan) == 45
    src = draw({**SHOT, 'layout': {**LAYOUT, 'name': '<script> & 展厅'}})
    assert '<script>' not in src and standalone_svg(src.encode())


@pytest.mark.asyncio
async def test_saved_diagram_honors_current_prompt_and_keeps_one_location(tmp_path, monkeypatch):
    from models.novel import Novel
    from models.chapter import Chapter
    from models.scene import Scene
    from models.asset import Asset
    from prompts.skill_pack import SkillSnapshot, snapshot_skills
    from services.creation_agent.skill_execution import current_execution
    from services.storyboard.blocking_plans import fill_saved_shots, ShotPlacement
    from services.storyboard.blocking_reference import provider_image
    from config import settings
    from test.test_services.test_prompt_language import _shot

    monkeypatch.setattr(settings, 'MEDIA_PATH', str(tmp_path))
    novel = await Novel.create(name='调度测试')
    chapter = await Chapter.create(novel=novel, name='第一集', number=1, content='原文',
                                   screenplay='1-1 展厅 内 日\n访客入场。\n1-2 门口 外 日\n其他剧情。')
    person = await Asset.create(novel=novel, canonical_name='访客', asset_type=1, base_traits='戴眼镜')
    hall = await Asset.create(novel=novel, canonical_name='展厅', asset_type=2, description='有展台')
    data = _shot().model_dump(exclude={'prompt', 'blocking_map'})
    data.update(source_scene_number='1-1', visible_asset_names=['访客', '展厅'])
    await Scene.create(chapter=chapter, sequence=1, description='第一段', duration=4,
                       prompt='访客从门口进来。', prompt_params=data)
    scene = await Scene.create(chapter=chapter, sequence=2, description='第二段', duration=4,
        prompt='访客站在展台右侧。', prompt_params={**data, 'blocking_map':{**SHOT, 'layout':LAYOUT}})
    await scene.assets.add(hall, person)
    model = AsyncMock(return_value=ShotPlacement.model_validate(SHOT))
    execution = SimpleNamespace(snapshot=SkillSnapshot.model_validate(snapshot_skills()), generate=model, before_request=AsyncMock())
    token = current_execution.set(execution)
    try:
        params = dict(chapter_id=chapter.id, novel_id=novel.id, scene_id=scene.id)
        assert await fill_saved_shots(params) == {'scene_ids': [scene.id], 'blocking_maps': 1}
        await scene.refresh_from_db()
        facts = model.await_args.args[1]
        assert facts['shot']['prompt'] == scene.prompt and facts['fixed_layout'] == LAYOUT
        assert facts['previous_shot']['prompt'] == '访客从门口进来。'
        assert '其他剧情' not in facts['screenplay']
        assert any('戴眼镜' in e['description'] for e in facts['entities'])
        assert scene.prompt_params['blocking_map']['assets'][0]['x'] > 40
        await fill_saved_shots(params)
        assert model.await_count == 1
        source = f'/api/scene/{scene.id}/blocking-map.svg'
        before = await provider_image(scene, source)
        scene.prompt = '访客站在展台左侧。'
        await scene.save(update_fields=['prompt'])
        after = await provider_image(scene, source)
        assert before != after
        await fill_saved_shots(params)
        await scene.refresh_from_db()
        assert model.await_count == 2 and scene.prompt_params['blocking_map']['assets'][0]['x'] < 20
    finally:
        current_execution.reset(token)


@pytest.mark.asyncio
async def test_fused_prompt_drives_stored_map_preview_and_video(client, monkeypatch, tmp_path):
    from config import settings
    from models.chapter import Chapter
    from models.novel import Novel
    from schemas.scene import BlockingMap, Storyboard
    from services.storyboard.handler import StoryboardTaskHandler
    from services.storyboard.blocking_reference import provider_image
    from test.test_services.test_prompt_language import _shot

    monkeypatch.setattr(settings, 'MEDIA_PATH', str(tmp_path))
    novel = await Novel.create(name='展厅调度')
    chapter = await Chapter.create(novel=novel, name='展厅', number=1, content='访客从左侧进门')
    shot = _shot().model_copy(update={'sequence': 1, 'prompt': '访客站在展台左侧。',
        'blocking_map': BlockingMap.model_validate({**SHOT, 'layout': LAYOUT})})
    optimized = {1: {'prompt': '访客站在展台右侧，面向左方。', 'model_type': 'general'}}
    scene, = await StoryboardTaskHandler()._persist_scenes(
        chapter, Storyboard(shots=[shot]), {}, .1, optimized_prompts=optimized)
    assert scene.prompt == optimized[1]['prompt']
    actor_data = scene.prompt_params['blocking_map']['assets'][0]
    assert actor_data['x'] > 40 and actor_data['heading'] == 270
    url = f'/api/scene/{scene.id}/blocking-map.svg'
    preview = await client.get(url)
    assert preview.status_code == 200
    recorded = []

    async def capture(vector, image):
        recorded.append(vector.read_bytes())
        image.write_bytes(b'png')

    monkeypatch.setattr('services.storyboard.blocking_reference.rasterize', capture)
    await provider_image(scene, url)
    assert recorded == [standalone_svg(preview.content)]


def test_illustrated_camp_is_deterministic_and_portable():
    from schemas.scene import BlockingMap

    def box(name, x, y, w, h):
        return {'name': name, 'kind': 'solid' if name == '房车' else 'footprint',
                'points': [pt(x,y), pt(x+w,y), pt(x+w,y+h), pt(x,y+h)]}

    features = [box('房车', 5, 20, 13, 38), box('松树', 68, 7, 10, 10),
                box('树林', 80, 10, 12, 33), box('篝火', 47, 44, 7, 7),
                box('长椅', 42, 18, 15, 6), box('床', 20, 12, 13, 22),
                box('木平台', 64, 75, 18, 10),
                {'name': '14 m', 'kind': 'dimension', 'points': [pt(1, 5), pt(99, 5)]},
                {'name': '入口', 'kind': 'opening', 'points': [pt(20, 90), pt(35, 90)]}]
    plan = BlockingMap.model_validate({
        'layout': {**LAYOUT, 'name':'营地', 'features': features}, 'orientation': '北在上',
        'axis': ['甲', '乙'],
        'assets': [actor('甲', 37, 43, end=pt(40, 49), move_camera=1, heading=90),
                   actor('乙', 60, 44, facing='坐姿', heading=270),
                   {'kind': 'light', 'name': '营灯', 'heading': 180, **pt(35, 25)}],
        'cameras': [dict(camera(50, 80, subjects=['乙'], phase='move'), framing='35mm 双人中景',
                         beat='甲走到篝火旁，乙抬头。', frame=[pt(45, 12),pt(52, 12)])],
    }).model_dump(exclude_none=True)
    svg = draw(plan)
    assert draw(plan) == svg
    root = ET.fromstring(standalone_svg(svg.encode()))
    assert all(root.find(f".//*[@id='{name}']") is not None for name in
               ('camera-1', 'view-1', 'light-1', 'beam-1', 'walk-1', 'plan-notes'))
    assert '14 m' in svg and '关键节拍' in svg and '需复核' not in svg
    assert '14 m' in draw(plan, base_only=True)


def test_actor_facing_uses_resolved_partner_position():
    from services.storyboard.blocking_staging import stage
    from schemas.scene import BlockingMap
    plan = BlockingMap.model_validate(dict(orientation='北', assets=[actor('甲', 34, 55, heading=270),
        actor('乙', 68, 55)], cameras=[camera(50, 90)]))
    corrected = stage(plan, '@{甲}面向@{乙}。')
    assert corrected.assets[0].heading == 90
    assert plan.assets[0].heading == 270


def test_camera_checks_visibility_between_walk_endpoints():
    from prompts.skills.scripts.blocking_geometry import clear, contains, solve
    pillar = dict(kind='solid', name='柱子', points=[pt(49,54),pt(51,54),pt(51,58),pt(49,58)])
    plan = dict(assets=[actor('甲', 30, 34, end=pt(70, 34))], cameras=[camera(50, 79, phase='move')],
                layout={'features': [pillar]})
    corrected = solve(plan)['cameras'][0]
    for x in range(30, 71):
        assert clear(corrected, pt(x, 34), [pillar])
        assert contains(corrected, pt(x, 34))
