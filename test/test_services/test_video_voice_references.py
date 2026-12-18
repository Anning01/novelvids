import base64
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from models.audio_reference import AudioReference
from models.chapter import Chapter
from models.novel import Novel
from models.scene import Scene
from models.asset import Asset
from models.asset_variant import AssetVariant
from services.video.capabilities import capabilities_for
from services.video.voice_references import resolve_voice_references
from utils.enums import AssetTypeEnum


async def _scene(novel: Novel, *, narration=None) -> Scene:
    chapter = await Chapter.create(novel=novel, number=1, name="第一章", content="正文")
    return await Scene.create(
        chapter=chapter,
        sequence=1,
        prompt="@羽宁说话。",
        prompt_params={"narration": narration or []},
        duration=6,
    )


@pytest.mark.asyncio
async def test_same_character_forms_keep_separate_voices_in_subject_order():
    voices = [await AudioReference.create(nickname=f'Form voice {i}', gender='男',
        audio_url=f'https://cdn.example.com/{i}.wav', avatar_url='', asset_id=f'form-{i}') for i in range(3)]
    novel = await Novel.create(name='同角色多音色')
    scene = await _scene(novel)
    asset = await Asset.create(novel=novel, asset_type=1, canonical_name='苏玄', metadata={'voice_reference_id': voices[0].id})
    young = await AssetVariant.create(asset=asset, name='少年', metadata={'voice_reference_id': voices[1].id})
    baby = await AssetVariant.create(asset=asset, name='婴儿', metadata={'voice_reference_id': voices[2].id})
    await scene.assets.add(asset)
    scene.metadata = {'asset_variant_ids': {str(asset.id): [None, young.id, baby.id]}}
    await scene.save()
    references = await resolve_voice_references(scene=scene, novel=novel,
        subjects=[{'name': '苏玄#婴儿', 'variant_name': '婴儿'}, {'name': '苏玄'}, {'name': '苏玄#少年', 'variant_name': '少年'}],
        capabilities=capabilities_for('seedance_2'))
    assert [reference.subjects for reference in references] == [('苏玄#婴儿',), ('苏玄',), ('苏玄#少年',)]
    assert [reference.url for reference in references] == [voices[2].audio_url, voices[0].audio_url, voices[1].audio_url]


@pytest.mark.asyncio
@pytest.mark.parametrize("variant_metadata", [{}, {"voice_reference_id": None}])
async def test_explicitly_cleared_variant_voice_does_not_inherit_or_reuse_stale_subject_voice(variant_metadata):
    voice = await AudioReference.create(nickname="主形象音色", gender="女",
        audio_url="https://cdn.example.com/voice.wav", avatar_url="", asset_id="base-voice")
    novel = await Novel.create(name="清除音色")
    scene = await _scene(novel)
    asset = await Asset.create(novel=novel, asset_type=1, canonical_name="羽宁",
        metadata={"voice_reference_id": voice.id})
    variant = await AssetVariant.create(asset=asset, name="青年", metadata=variant_metadata)
    await scene.assets.add(asset)
    scene.metadata = {"asset_variant_ids": {str(asset.id): variant.id}}
    await scene.save(update_fields=["metadata"])
    references = await resolve_voice_references(scene=scene, novel=novel,
        subjects=[{"name": "羽宁", "voice_reference_id": voice.id}], capabilities=capabilities_for("seedance_2"))
    assert len(references) == (0 if "voice_reference_id" in variant_metadata else 1)


@pytest.mark.asyncio
async def test_seedance_system_voice_uses_public_url_and_narrator_is_conditional():
    character_voice = await AudioReference.create(
        nickname="羽宁音色", gender="女",
        audio_url="https://cdn.example.com/yuning.wav", avatar_url="",
        asset_id="asset-yuning",
    )
    narrator_voice = await AudioReference.create(
        nickname="旁白音色", gender="男",
        audio_url="https://cdn.example.com/narrator.wav", avatar_url="",
        asset_id="asset-narrator",
    )
    novel = await Novel.create(
        name="音色项目", author="作者",
        narrator_audio_reference_id=narrator_voice.id,
    )
    scene = await _scene(novel, narration=["0.0s-2.0s: 旁白（克制）：清晨降临。"])

    references = await resolve_voice_references(
        scene=scene,
        novel=novel,
        subjects=[{"name": "羽宁", "voice_reference_id": character_voice.id}],
        capabilities=capabilities_for("seedance_2"),
    )

    assert [item.url for item in references] == [
        "https://cdn.example.com/narrator.wav", "https://cdn.example.com/yuning.wav",
    ]
    assert references[0].kind == "narrator"
    assert references[1].subjects == ("羽宁",)


@pytest.mark.asyncio
async def test_local_upload_voice_uses_lowercase_audio_base64(monkeypatch, tmp_path):
    audio_dir = tmp_path / "audio-references"
    audio_dir.mkdir()
    audio_path = audio_dir / "voice.WAV"
    audio_path.write_bytes(b"voice-bytes")
    monkeypatch.setattr("services.video.voice_references.settings.MEDIA_PATH", str(tmp_path))
    voice = await AudioReference.create(
        nickname="本地音色", gender="女",
        audio_url="/media/audio-references/voice.WAV", avatar_url="",
        asset_id="upload-local", source="upload", duration=3,
    )
    novel = await Novel.create(name="本地音色项目", author="作者")
    scene = await _scene(novel)

    references = await resolve_voice_references(
        scene=scene,
        novel=novel,
        subjects=[{"name": "羽宁", "voice_reference_id": voice.id}],
        capabilities=capabilities_for("minimax_h3"),
    )

    assert references[0].url == (
        "data:audio/wav;base64," + base64.b64encode(b"voice-bytes").decode("ascii")
    )
    cat_refs = await resolve_voice_references(
        scene=scene, novel=novel, subjects=[{"name": "羽宁", "voice_reference_id": voice.id}],
        capabilities=capabilities_for("minimax_h3", "novelvids"),
    )
    assert cat_refs[0].url == voice.audio_url
    for source in (voice.audio_url, "data:audio/wav;base64,YQ=="):
        voice.audio_url = source
        await voice.save()
        cat_refs = await resolve_voice_references(
            scene=scene, novel=novel, subjects=[{"name": "羽宁", "voice_reference_id": voice.id}],
            capabilities=capabilities_for("minimax_h3_autodl"), cat_media=True,
        )
        assert cat_refs[0].url == source


@pytest.mark.asyncio
async def test_cat_local_voice_uses_ticket_even_when_model_requires_urls():
    from dataclasses import replace
    from services.video.voice_references import _provider_audio_url

    caps = replace(capabilities_for("minimax_h3", "novelvids"),
                   supports_audio_data_uri=False, supports_temporary_file_upload=False)
    source = "/media/audio-references/voice.mp3"
    assert await _provider_audio_url(AudioReference(audio_url=source), caps, team_id=None, cat_media=True) == source


@pytest.mark.asyncio
async def test_wan3_local_voice_is_prepared_for_temporary_file_upload(monkeypatch, tmp_path):
    audio_dir = tmp_path / "audio-references"
    audio_dir.mkdir()
    (audio_dir / "voice.mp3").write_bytes(b"voice-bytes")
    monkeypatch.setattr("services.video.voice_references.settings.MEDIA_PATH", str(tmp_path))
    voice = await AudioReference.create(
        nickname="本地音色", gender="女",
        audio_url="/media/audio-references/voice.mp3", avatar_url="",
        asset_id="upload-local", source="upload", duration=3,
    )
    novel = await Novel.create(name="Wan 本地音色项目", author="作者")
    scene = await _scene(novel)

    references = await resolve_voice_references(
        scene=scene,
        novel=novel,
        subjects=[{"name": "羽宁", "voice_reference_id": voice.id}],
        capabilities=capabilities_for("wan_3"),
    )

    assert references[0].url == (
        "data:audio/mp3;base64," + base64.b64encode(b"voice-bytes").decode("ascii")
    )


@pytest.mark.asyncio
async def test_wan3在oss开启时自动迁移历史本地音色并传公网url(monkeypatch, tmp_path):
    audio_dir = tmp_path / "audio-references"
    audio_dir.mkdir()
    audio_path = audio_dir / "legacy.mp3"
    audio_path.write_bytes(b"voice-bytes")
    monkeypatch.setattr("services.video.voice_references.settings.MEDIA_PATH", str(tmp_path))
    uploaded = AsyncMock()
    fake_oss = type("FakeOSS", (), {"enabled": True, "put_file": uploaded})()
    monkeypatch.setattr("services.video.voice_references.oss", fake_oss)
    monkeypatch.setattr(
        "services.video.voice_references.make_upload_key",
        lambda team_id, filename: f"uploads/{team_id}/{filename}",
    )
    monkeypatch.setattr(
        "services.video.voice_references.resolve_media_url",
        lambda raw: f"https://cdn.example.com/{raw}" if raw.startswith("uploads/") else raw,
    )
    voice = await AudioReference.create(
        nickname="历史本地音色",
        gender="男",
        audio_url="/media/audio-references/legacy.mp3",
        avatar_url="",
        asset_id="upload-legacy-local",
        source="upload",
        duration=3,
        team_id=None,
        created_by=7,
    )
    novel = await Novel.create(
        name="Wan OSS 音色项目",
        author="作者",
        team_id=3,
        created_by=7,
    )
    scene = await _scene(novel)

    references = await resolve_voice_references(
        scene=scene,
        novel=novel,
        subjects=[{"name": "羽宁", "voice_reference_id": voice.id}],
        capabilities=capabilities_for("wan_3"),
    )

    assert references[0].url == "https://cdn.example.com/uploads/3/legacy.mp3"
    uploaded.assert_awaited_once_with(
        "uploads/3/legacy.mp3",
        audio_path.resolve(),
        "audio/mpeg",
    )
    await voice.refresh_from_db()
    assert voice.audio_url == "uploads/3/legacy.mp3"
    assert voice.team_id == 3


@pytest.mark.asyncio
async def test_台词角色漏掉at标注时从分镜绑定资产兜底音色():
    voice = await AudioReference.create(
        nickname="兜底音色", gender="男",
        audio_url="https://cdn.example.com/fallback.mp3", avatar_url="",
        asset_id="asset-fallback",
    )
    novel = await Novel.create(name="兜底项目", author="作者")
    scene = await _scene(novel)
    scene.prompt = "李七夜（沉声）：我们走——"
    await scene.save(update_fields=["prompt"])
    asset = await Asset.create(
        novel=novel,
        asset_type=AssetTypeEnum.person.value,
        canonical_name="李七夜",
        aliases=["七夜"],
        metadata={"voice_reference_id": voice.id},
    )
    await scene.assets.add(asset)

    references = await resolve_voice_references(
        scene=scene,
        novel=novel,
        subjects=[],
        capabilities=capabilities_for("seedance_2"),
    )

    assert len(references) == 1
    assert references[0].url == "https://cdn.example.com/fallback.mp3"
    assert references[0].subjects == ("李七夜",)


@pytest.mark.asyncio
async def test_兼容项目创建人历史上传的无团队音色():
    voice = await AudioReference.create(
        nickname="老头声音",
        gender="男",
        audio_url="https://cdn.example.com/old-man.mp3",
        avatar_url="",
        asset_id="upload-super-admin-legacy",
        source="upload",
        duration=5,
        team_id=None,
        created_by=7,
    )
    novel = await Novel.create(
        name="历史音色项目",
        author="作者",
        team_id=3,
        created_by=7,
    )
    scene = await _scene(novel)
    scene.prompt = "总工程师（叹气）：你还是要走？"
    await scene.save(update_fields=["prompt"])
    asset = await Asset.create(
        novel=novel,
        asset_type=AssetTypeEnum.person.value,
        canonical_name="总工程师",
        metadata={"voice_reference_id": voice.id},
    )
    await scene.assets.add(asset)

    references = await resolve_voice_references(
        scene=scene,
        novel=novel,
        subjects=[],
        capabilities=capabilities_for("minimax_h3"),
    )

    assert len(references) == 1
    assert references[0].nickname == "老头声音"


@pytest.mark.asyncio
async def test_拒绝其他项目创建人的历史无团队音色():
    voice = await AudioReference.create(
        nickname="其他人的音色",
        gender="男",
        audio_url="https://cdn.example.com/other.mp3",
        avatar_url="",
        asset_id="upload-other-owner",
        source="upload",
        duration=5,
        team_id=None,
        created_by=8,
    )
    novel = await Novel.create(
        name="不同创建人项目",
        author="作者",
        team_id=3,
        created_by=7,
    )
    scene = await _scene(novel)

    with pytest.raises(HTTPException, match="音色不存在"):
        await resolve_voice_references(
            scene=scene,
            novel=novel,
            subjects=[{"name": "羽宁", "voice_reference_id": voice.id}],
            capabilities=capabilities_for("minimax_h3"),
        )


@pytest.mark.asyncio
async def test_20秒音频仅seedance25允许使用():
    voice = await AudioReference.create(
        nickname="20秒音色", gender="女",
        audio_url="https://cdn.example.com/voice-20s.mp3", avatar_url="",
        asset_id="upload-20s", source="upload", duration=20,
    )
    novel = await Novel.create(name="模型时长项目", author="作者")
    scene = await _scene(novel)
    subjects = [{"name": "羽宁", "voice_reference_id": voice.id}]

    with pytest.raises(HTTPException, match="2-15 秒"):
        await resolve_voice_references(
            scene=scene,
            novel=novel,
            subjects=subjects,
            capabilities=capabilities_for("seedance_2"),
        )

    references = await resolve_voice_references(
        scene=scene,
        novel=novel,
        subjects=subjects,
        capabilities=capabilities_for("seedance_2_5"),
    )
    assert references[0].duration == 20


@pytest.mark.asyncio
async def test_minimax参考音频总时长不能超过15秒():
    first = await AudioReference.create(
        nickname="音色一", gender="女",
        audio_url="https://cdn.example.com/first.mp3", avatar_url="",
        asset_id="upload-first", source="upload", duration=8,
    )
    second = await AudioReference.create(
        nickname="音色二", gender="男",
        audio_url="https://cdn.example.com/second.mp3", avatar_url="",
        asset_id="upload-second", source="upload", duration=8,
    )
    novel = await Novel.create(name="总时长项目", author="作者")
    scene = await _scene(novel)

    with pytest.raises(HTTPException, match="总时长为 16 秒"):
        await resolve_voice_references(
            scene=scene,
            novel=novel,
            subjects=[
                {"name": "羽宁", "voice_reference_id": first.id},
                {"name": "羽安", "voice_reference_id": second.id},
            ],
            capabilities=capabilities_for("minimax_h3"),
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("imported", [False, True])
async def test_offscreen_voice_uses_audio_without_binding_a_character_image(imported):
    novel = await Novel.create(name="门外的声音")
    scene = await _scene(novel)
    voice = await AudioReference.create(nickname="门外嗓音", gender="女",
        audio_url="https://cdn.example.com/outside.wav", avatar_url="", asset_id="outside")
    woman = await Asset.create(novel=novel, asset_type=1, canonical_name="柳姨", metadata={"voice_reference_id": voice.id})
    if imported:
        scene.metadata = {"voice_asset_ids": {"woman": woman.id}, "work_package": {"voices": [
            {"asset_id": "woman", "mode": "offscreen", "start": 1, "end": 3, "text": "回来！"}]}}
    else:
        scene.prompt_params = {"dialogue": ["1s-3s: @{柳姨}（棚外喊）：“回来！”"]}
    references = await resolve_voice_references(scene=scene, novel=novel, subjects=[],
                                                capabilities=capabilities_for("seedance_2"))
    assert [r.subjects for r in references] == [("柳姨",)]
    assert not await scene.assets.all().exists()


@pytest.mark.asyncio
async def test_wan3_and_seedance_preserve_audio_when_generate_audio_is_none(monkeypatch):
    import json
    from types import SimpleNamespace
    import httpx
    from services.video.seedance import SeedanceGenerator
    from services.video.wan import Wan3Generator

    wan_payloads: list[dict] = []
    seedance_payloads: list[dict] = []

    def dispatch(request: httpx.Request) -> httpx.Response:
        if request.url.host == "dashscope.aliyuncs.com":
            wan_payloads.append(json.loads(request.content))
            return httpx.Response(200, json={"output": {"task_id": "wan-task-1"}})
        seedance_payloads.append(json.loads(request.content))
        return httpx.Response(200, json={"id": "sd-task-1"})

    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kw: real_client(**{**kw, "transport": httpx.MockTransport(dispatch)}),
    )

    wan_cfg = SimpleNamespace(
        model="HappyWan",
        base_url="https://dashscope.aliyuncs.com",
        api_key="test-wan-key",
        video_model_type="wan_3",
        api_protocol="dashscope",
        team_id=0,
    )
    wan_gen = Wan3Generator(wan_cfg)
    await wan_gen.submit(
        prompt="店员音色参考 @{音频1} 和 [音频1]，画面参考 @{图片1}",
        duration=5,
        aspect_ratio="16:9",
        resolution="720P",
        generate_audio=None,
        reference_images=["https://cdn.example.com/frame.png"],
        reference_audios=["https://cdn.example.com/voice.mp3"],
    )
    await wan_gen.submit(
        prompt="静音镜头",
        duration=5,
        aspect_ratio="16:9",
        resolution="720P",
        generate_audio=False,
        reference_audios=["https://cdn.example.com/voice.mp3"],
    )

    assert len(wan_payloads) == 2
    assert wan_payloads[0]["parameters"]["audio"] is True
    assert wan_payloads[0]["input"]["prompt"] == "店员音色参考 音频1 和 音频1，画面参考 图1"
    assert {"type": "reference_audio", "url": "https://cdn.example.com/voice.mp3"} in wan_payloads[0]["input"]["media"]
    assert wan_payloads[1]["parameters"]["audio"] is False

    sd_cfg = SimpleNamespace(
        model="seedance-2-5",
        base_url="https://ark.example/api/v3",
        api_key="test-sd-key",
        video_model_type="seedance_2_5",
        api_protocol="volcengine_ark",
        team_id=0,
    )
    sd_gen = SeedanceGenerator(sd_cfg)
    await sd_gen.submit(
        prompt="音色参考 [音频1]",
        duration=5,
        aspect_ratio="16:9",
        resolution="720p",
        generate_audio=None,
        reference_audios=["https://cdn.example.com/voice.mp3"],
    )
    assert len(seedance_payloads) == 1
    assert seedance_payloads[0]["generate_audio"] is True
    assert {
        "type": "audio_url",
        "audio_url": {"url": "https://cdn.example.com/voice.mp3"},
        "role": "reference_audio",
    } in seedance_payloads[0]["content"]


def test_guangying_enables_reference_audio_without_output_toggle():
    assert capabilities_for("guangying_100").reference_audio_without_output_toggle is True


@pytest.mark.asyncio
async def test_platform_submit_video_defaults_generate_audio_for_wan3(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from models.config import AiModelConfig
    from services.platform.videos import VideoRequest, submit_video

    config = await AiModelConfig.create(
        name="HappyWan",
        model="HappyWan",
        task_type=4,
        is_active=True,
        video_model_type="wan_3",
        api_protocol="dashscope",
        api_key="test-key",
        base_url="https://dashscope.aliyuncs.com",
        pricing={"type": "video", "prices": {"720P": 1}},
    )
    submitted: dict = {}

    class StubGenerator:
        async def submit(self, **kwargs):
            submitted.update(kwargs)
            return "wan-job-1"

    receipt = SimpleNamespace(
        id=1,
        public_id="pub-1",
        model="HappyWan",
        created_at=SimpleNamespace(timestamp=lambda: 1),
    )
    monkeypatch.setattr("services.platform.videos.admit", AsyncMock(return_value=(config, receipt)))
    monkeypatch.setattr("services.platform.videos.PlatformVideoJob.create", AsyncMock(return_value=SimpleNamespace(
        status="queued", progress=0, inputs={"duration": 5, "size": "1280x720"}, output=None,
    )))
    monkeypatch.setattr("services.platform.videos.PlatformCallReceipt.filter", lambda **_: SimpleNamespace(update=AsyncMock()))
    monkeypatch.setattr("services.platform.videos.get_generator", lambda _: StubGenerator())

    req = VideoRequest(
        model="HappyWan",
        prompt="音色参考 @audio1",
        duration=5,
        resolution="720P",
        aspect_ratio="16:9",
        references=[{"type": "audio", "role": "reference", "url": "https://cdn.example.com/voice.mp3"}],
    )
    assert req.generate_audio is None
    await submit_video(SimpleNamespace(team_id=0), req, None)
    assert submitted["generate_audio"] is True
    assert submitted["reference_audios"] == ["https://cdn.example.com/voice.mp3"]
    assert "@音频1" in submitted["prompt"]
