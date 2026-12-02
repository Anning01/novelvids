from dataclasses import replace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from config import settings
from controllers.config import ai_model_config_controller
from models.config import AiModelConfig, StudioPlatformConnection
from schemas.config import AiModelConfigOut, VideoGenerationModelOut
from services import studio_platform
from services.video import get_generator, get_record_model_type
from services.video.capabilities import capabilities_for, capabilities_for_config
from services.video.unified import UnifiedVideoGenerator
from utils.enums import VideoModelTypeEnum


@pytest.mark.asyncio
async def test_unknown_video_type_syncs_generates_and_refreshes(monkeypatch):
    monkeypatch.setattr(settings, "DEPLOYMENT_ROLE", "studio")
    connection = await StudioPlatformConnection.create(id=1, api_key="studio-test")
    profile = replace(capabilities_for("seedance_2", "novelvids"), resolutions=("720p",),
                      duration_min=5, duration_max=10, duration_choices=(5, 8, 10),
                      max_reference_images=1, max_reference_videos=0, max_reference_audios=0,
                      supports_audio=False, default_generate_audio=False).public_dict()
    entry = studio_platform.CatalogModel(
        id="nv-812", name="New catalog model", task_types=[4], video_model_type="unknown_future_video",
        video_capabilities=profile, pricing={"type":"video","billing_unit":"second","prices":{"720p":1}},
    )
    catalog = studio_platform.Catalog(data=[entry])
    monkeypatch.setattr(studio_platform, "_read_platform_catalog", AsyncMock(return_value=(
        connection, "https://cat.example/v1", "studio-test", catalog)))
    assert (await studio_platform.sync_platform_models())["synced"] == 1
    cfg = await AiModelConfig.get(model="nv-812")
    assert AiModelConfigOut.model_validate(cfg).video_model_type == "unknown_future_video"
    listed = await ai_model_config_controller.list_active_video_models()
    current = VideoGenerationModelOut.model_validate(next(row for row in listed if row["config_id"] == cfg.id))
    assert current.capabilities.duration_choices == [5, 8, 10]
    assert get_record_model_type(cfg) == VideoModelTypeEnum.platform_video
    gen = get_generator(cfg)
    assert isinstance(gen, UnifiedVideoGenerator)
    request = AsyncMock(return_value={"id": "platform-task"})
    monkeypatch.setattr(gen, "_request", request)
    with pytest.raises(HTTPException):
        await gen.submit("pan", duration=6, resolution="720p")
    assert await gen.submit("pan", duration=8, resolution="720p") == "platform-task"
    assert request.await_args.kwargs["payload"]["model"] == "nv-812"

    old_profile = {k: v for k, v in profile.items() if k != "reference_audio_without_output_toggle"}
    cfg.processing_options = {"video_capabilities": old_profile}
    await studio_platform.validate_model_activation(cfg)

    entry.video_capabilities = {**profile, "duration_choices": [5, 10]}
    with pytest.raises(HTTPException):
        await studio_platform.validate_model_activation(cfg)
    await studio_platform.sync_platform_models()
    await cfg.refresh_from_db()
    assert capabilities_for_config(cfg).duration_choices == (5, 10)
    await studio_platform.validate_model_activation(cfg)

    entry.video_capabilities = {**profile, "duration_max": 0}
    assert "nv-812" in (await studio_platform.sync_platform_models())["unsupported"]
    await cfg.refresh_from_db()
    assert not cfg.is_active
    entry.video_capabilities = None
    assert "nv-812" in (await studio_platform.sync_platform_models())["unsupported"]


@pytest.mark.asyncio
@pytest.mark.parametrize(('name', 'model_id', 'family', 'prices', 'seconds', 'expected'), [
    ('JM SD 2.5', 'jm-sd-2.5', 'seedance_2_5', {'720p': .35, '1080p': .8, '4k': 1.5}, 4, '3.15'),
    ('JM SD 2.5 Flash', 'jm-sd-2.5-flash', 'seedance_2_5_flash', {'480p': .17, '720p': .25}, 4, '2.25'),
    ('SD 2.5 满血全参特价', 'sd-2.5-full', 'seedance_2_5', {'720p': 3}, 5, '3'),
])
async def test_sd25_catalog_submission_result_and_tariff(monkeypatch, name, model_id, family, prices, seconds, expected):
    import json
    from decimal import Decimal

    import httpx
    from services.billing.pricing import compute_video_cost

    monkeypatch.setattr(settings, 'DEPLOYMENT_ROLE', 'studio')
    monkeypatch.setattr(settings, 'STUDIO_PLATFORM_BASE_URL', 'https://cat.example/v1')
    flat = model_id == 'sd-2.5-full'
    caps = replace(capabilities_for(family, 'novelvids'), resolutions=tuple(prices), default_resolution='720p',
                   supports_audio=not flat, default_generate_audio=not flat, reference_audio_without_output_toggle=flat,
                   duration_min=5 if flat else 4, supports_return_last_frame=False).public_dict()
    tariff = {'type': 'video', 'currency': 'CNY', 'billing_unit': 'call' if flat else 'second', 'prices': prices}
    if not flat:
        tariff.update(reference_video_rounding='nearest_second', video_reference_prices=prices)
    entry = {'id': 'nv-931', 'name': name, 'model_id': model_id, 'task_types': [4], 'video_model_type': family,
             'video_capabilities': caps, 'pricing': tariff}
    requests = []
    result_url = 'https://cat.example/v1/videos/cat-task/file?expires=3600&sig=fixture'

    def handle(request):
        assert request.url.host == 'cat.example'
        assert request.headers['Authorization'] == 'Bearer test-only'
        route = request.method, request.url.path
        requests.append(route)
        if route == ('GET', '/v1/models'):
            return httpx.Response(200, json={'data': [entry]})
        if route == ('POST', '/v1/videos'):
            payload = json.loads(request.content)
            assert payload['model'] == entry['id'] and payload['generate_audio'] is (not flat)
            assert payload['duration'] == seconds and payload['resolution'] == '720p'
            assert [r['type'] for r in payload['references']] == ['audio' if flat else 'video']
            return httpx.Response(200, json={'id': 'cat-task', 'status': 'queued'})
        assert route == ('GET', '/v1/videos/cat-task')
        return httpx.Response(200, json={'id': 'cat-task', 'status': 'completed', 'metadata': {'url': result_url}})

    client = httpx.AsyncClient
    monkeypatch.setattr(httpx, 'AsyncClient', lambda **kw: client(**{**kw, 'transport': httpx.MockTransport(handle)}))
    monkeypatch.setattr('services.video.public_media.PublicMediaResolver.resolve', AsyncMock(return_value='https://media.example/ref'))
    assert (await studio_platform.sync_platform_models('test-only'))['synced'] == 1
    cfg = await AiModelConfig.get(model=entry['id'])
    assert cfg.api_protocol == 'novelvids' and cfg.base_url == settings.STUDIO_PLATFORM_BASE_URL
    assert capabilities_for_config(cfg).reference_audio_without_output_toggle is flat
    assert compute_video_cost(seconds, '720p', cfg.pricing, 4.5, not flat) == Decimal(expected)
    from schemas.config import AiModelConfigPatch
    local = {k: v for k, v in cfg.pricing.items() if k != 'reference_video_rounding'}
    cfg = await ai_model_config_controller.patch(cfg.id, AiModelConfigPatch(pricing={**local, 'discount': 1.125}))
    assert compute_video_cost(seconds, '720p', cfg.pricing, 4.5, not flat) == Decimal(expected) * Decimal('1.125')
    generator = get_generator(cfg)
    refs = {'reference_audios': ['voice.wav']} if flat else {'reference_videos': ['clip.mp4']}
    task_id = await generator.submit('pan', duration=seconds, resolution='720p', aspect_ratio='16:9', **refs)
    assert (await generator.query(task_id))['url'] == result_url
    assert requests == [('GET', '/v1/models'), ('POST', '/v1/videos'), ('GET', '/v1/videos/cat-task')]


@pytest.mark.asyncio
async def test_retired_video_routes_remain_readable_without_dispatching(monkeypatch):
    monkeypatch.setattr(settings, 'DEPLOYMENT_ROLE', 'studio')
    cfg = await AiModelConfig.create(task_type=4, task_types=[4], name='Old saved channel', model='old-model',
        api_protocol='retired_example', video_model_type='seedance_2_5', is_active=True,
        base_url='https://unused.example/v1', api_key='test-only')
    assert AiModelConfigOut.model_validate(cfg).api_protocol == 'retired_example'
    assert all(row['config_id'] != cfg.id for row in await ai_model_config_controller.list_active_video_models())
    with pytest.raises(HTTPException):
        get_generator(cfg)
    cfg.scope, cfg.api_protocol = 'studio_platform', 'volcengine_ark'
    with pytest.raises(HTTPException):
        get_generator(cfg)


@pytest.mark.asyncio
async def test_failed_cat_review_returns_the_public_receipt_id(monkeypatch):
    cfg = await AiModelConfig.create(task_type=4, name='CAT channel', model='nv-931', video_model_type='seedance_2_5',
        scope='studio_platform', api_protocol='novelvids', base_url='https://cat.example/v1', api_key='test-only')
    gen = get_generator(cfg)
    monkeypatch.setattr(gen, '_request', AsyncMock(return_value={
        'id': 'receipt-1', 'status': 'failed', 'billing_status': 'review', 'error': None, 'metadata': {},
    }))
    result = await gen.query('req-test')
    assert 'receipt-1' in result['metadata']['error']
    assert '费用待核对' in result['metadata']['error']
