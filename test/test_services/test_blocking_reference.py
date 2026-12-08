from types import SimpleNamespace

import pytest
from config import settings
from fastapi import HTTPException

from services.storyboard.blocking_reference import blocking_source, drawable_plan, provider_image
from prompts.storyboard_sheet_binding import bind_blocking, blocking_rules, unbind_blocking


@pytest.mark.asyncio
async def test_structured_plan_or_archived_image(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, 'MEDIA_PATH', str(tmp_path))
    scene = SimpleNamespace(id=5, prompt_params={'segments': [{}, {}], 'blocking_map': {
        'orientation': '北', 'assets': [{'name': '门', 'x': 88, 'y': 24}],
        'cameras': [{'x': 57, 'y': 94, 'target': '门'}]}})
    source = blocking_source(5, {}, scene.prompt_params)
    result = await provider_image(scene, source)
    assert (tmp_path / result.removeprefix('/media/')).read_bytes().startswith(b'\x89PNG')
    assert await provider_image(scene, source) == result
    assert blocking_source(5, None, {}) is None
    url = '/media/work-packages/' + ('a' * 64) + '.png'
    (tmp_path / "work-packages").mkdir()
    imported = tmp_path / url.removeprefix("/media/")
    imported.write_bytes((tmp_path / result.removeprefix('/media/')).read_bytes())
    source = blocking_source(5, {'imported_media': [{'role': 'blocking', 'url': url}]}, scene.prompt_params)
    assert await provider_image(scene, source) == url
    imported.unlink()
    assert blocking_source(5, {'imported_media': [{'role': 'blocking', 'url': url}]}, scene.prompt_params) == '/api/scene/5/blocking-map.svg'
    with pytest.raises(HTTPException):
        await provider_image(scene, '/media/other.svg')


@pytest.mark.parametrize('language,model,word', [('zh', 'general', '机位'), ('zh', 'minimax_h3', 'camera'), ('en', 'wan_3', 'camera')])
def test_blocking_reference_is_inserted_once(language, model, word):
    rule = blocking_rules(language)[model]
    text = bind_blocking(rule['headings'][0] + '\nAction', rule, 'IMAGE')
    assert text.splitlines()[1].startswith('IMAGE') and word in text
    assert bind_blocking(text, rule, 'IMAGE') == text
    assert unbind_blocking(text, 'IMAGE') == rule['headings'][0] + '\nAction'


def test_stored_plan_with_repeated_labels_still_draws():
    """A text model may list one subject twice; that must not remove the diagram."""
    params = {'blocking_map': {'orientation': '俯视',
        'assets': [{'name': '阿澈', 'x': 40, 'y': 50, 'kind': 'person'},
                   {'name': '阿澈', 'x': 70, 'y': 50, 'kind': 'person'}],
        'cameras': [{'x': 10, 'y': 90, 'target': '阿澈'}, {'x': 90, 'y': 130, 'target': '阿澈#2'}]}}
    plan = drawable_plan(params)
    assert [asset.name for asset in plan.assets] == ['阿澈', '阿澈#2']
    assert [camera.target for camera in plan.cameras] == ['阿澈', '阿澈#2']
    assert [camera.y for camera in plan.cameras] == [90, 100]
    assert blocking_source(7, {}, params) == '/api/scene/7/blocking-map.svg'


@pytest.mark.parametrize('changes', [
    {'assets': 7}, {'cameras': True},
    {'cameras': [{'x': 'Infinity', 'y': 90, 'target': '门'}]},
    {'assets': [{'name': '门', 'x': 'NaN', 'y': 50}]},
    {'cameras': [{'x': 10, 'y': 90, 'target': '未登记的目标'}]},
])
def test_invalid_legacy_values_do_not_escape_diagram_validation(changes):
    plan = {'orientation': '俯视', 'assets': [{'name': '门', 'x': 40, 'y': 50}],
            'cameras': [{'x': 10, 'y': 90, 'target': '门'}], **changes}
    assert blocking_source(7, {}, {'blocking_map': plan}) is None


@pytest.mark.asyncio
async def test_unusable_plan_never_fails_the_video_request():
    """A plan that cannot be repaired is skipped instead of raising pydantic text."""
    params = {'blocking_map': {'orientation': '', 'assets': [],
                               'cameras': [{'x': 10, 'y': 10, 'target': '某人'}]}}
    assert drawable_plan(params) is None
    assert blocking_source(9, {}, params) is None
    with pytest.raises(HTTPException) as error:
        await provider_image(SimpleNamespace(id=9, prompt_params=params), '/api/scene/9/blocking-map.svg')
    assert error.value.status_code == 422 and '空间定位图数据无效' in error.value.detail
