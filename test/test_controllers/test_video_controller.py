import asyncio

import pytest
from unittest.mock import AsyncMock, patch
from decimal import Decimal
from fastapi import HTTPException

from controllers.video import video_controller
from models.novel import Novel
from models.chapter import Chapter
from models.scene import Scene
from models.asset import Asset
from models.audio_reference import AudioReference
from models.asset_variant import AssetVariant
from models.usage_record import ModelUsageRecord
from models.video import Video
from models.config import AiModelConfig
from schemas.video import VideoGenerateRequest, VideoReferenceMedia
from services.video.base import VideoProviderError
from services.video.reference_media import reference_mention_syntax, select_referenced_media
from utils.enums import (
    AiTaskTypeEnum,
    AssetTypeEnum,
    TaskStatusEnum,
    VideoModelTypeEnum,
)


# =====================================================================
# 辅助函数
# =====================================================================

async def _create_scene_with_config(
    prompt: str = "测试提示词",
    model_name: str = "seedance-2",
    video_model_type: str = "seedance_2",
    api_protocol: str = "volcengine_ark",
    base_url: str = "https://ark.cn-beijing.volces.com/api/v3",
) -> tuple[Scene, AiModelConfig]:
    """创建完整的 Scene + AiModelConfig 测试数据。"""
    novel = await Novel.create(name="Video Test Novel", author="Author")
    chapter = await Chapter.create(novel=novel, number=1, name="第1章", content="内容")
    scene = await Scene.create(chapter=chapter, sequence=1, prompt=prompt, duration=6.0)
    config = await AiModelConfig.create(
        task_type=AiTaskTypeEnum.video.value,
        name=model_name,
        base_url=base_url,
        api_key="sk-test",
        model="mock-model",
        api_protocol=api_protocol,
        video_model_type=video_model_type,
        is_active=True,
    )
    return scene, config


@pytest.mark.asyncio
@pytest.mark.parametrize('language', ['zh', 'en'])
@pytest.mark.parametrize('video_model_type', ['seedance_2', 'seedance_2_fast', 'seedance_2_mini'])
async def test_previous_tail_frame_has_an_exact_reference_number_in_the_outbound_payload(monkeypatch, language, video_model_type):
    import json
    import httpx
    from models.config import GeneralConfig

    frame = 'https://cdn.example.com/previous-tail.png'
    mention = reference_mention_syntax('image', frame)
    saved = json.dumps({'first_frame_reference': mention}) + '\n\n@{甲}与@{乙}继续向前。'
    scene, config = await _create_scene_with_config(prompt=saved, video_model_type=video_model_type)
    await GeneralConfig.create(id=1, prompt_language=language)
    shared_image = 'https://cdn.example.com/shared-character.png'
    monkeypatch.setattr('controllers.video.resolve_assets', AsyncMock(return_value=[
        {'name':'甲','images':[shared_image],'description':'角色甲'},
        {'name':'乙','images':[shared_image],'description':'角色乙'},
    ]))
    outbound = []
    real_client = httpx.AsyncClient

    def respond(request):
        outbound.append(json.loads(request.content))
        return httpx.Response(200, json={'id':'mock-accepted'})

    def client_factory(*args, **kwargs):
        kwargs['transport'] = httpx.MockTransport(respond)
        return real_client(*args, **kwargs)

    monkeypatch.setattr('services.video.seedance.httpx.AsyncClient', client_factory)
    await video_controller._submit_generation(VideoGenerateRequest(scene_id=scene.id, model_config_id=config.id,
        generate_audio=False, reference_media=[VideoReferenceMedia(type='image',url=frame,name='前一镜头尾帧.png')]))
    assert len(outbound) == 1
    content = outbound[0]['content']
    assert [item['image_url']['url'] for item in content if item['type']=='image_url'] == [shared_image, frame]
    assert all(item['role']=='reference_image' for item in content if item['type']=='image_url')
    assert ('首帧参考：[图2]' if language=='zh' else 'First-frame reference: [图2]') in content[0]['text']
    assert '[图1]与[图1]继续向前' in content[0]['text']
    assert 'first_frame_reference' not in content[0]['text']
    assert frame not in content[0]['text']
    await scene.refresh_from_db()
    assert scene.prompt == saved


# =====================================================================
# generate 方法
# =====================================================================

@pytest.mark.asyncio
async def test_overflow_asset_images_use_descriptions_and_keep_uploaded_image_numbers(monkeypatch):
    import json
    import httpx
    from services.video.seedance import SeedanceGenerator

    upload = 'https://cdn.example.com/continuity.png'
    prompt = '、'.join(f'@{{角色{i}}}' for i in range(10)) + reference_mention_syntax('image', upload)
    scene, config = await _create_scene_with_config(prompt=prompt)
    subjects = [dict(name=f'角色{i}', images=[f'https://cdn.example.com/{i}.png'],
        description=f'角色{i}的外貌描述') for i in range(10)]
    monkeypatch.setattr('controllers.video.resolve_assets', AsyncMock(return_value=subjects))
    outbound = []
    real_client = httpx.AsyncClient

    def respond(request):
        if request.method == 'GET':
            return httpx.Response(200, json={'status': 'running'})
        outbound.append(json.loads(request.content))
        return httpx.Response(200, json={'id': 'overflow-accepted'})

    def client_factory(*args, **kwargs):
        assert kwargs['timeout'] == 600
        kwargs['transport'] = httpx.MockTransport(respond)
        return real_client(*args, **kwargs)

    monkeypatch.setattr('services.video.seedance.httpx.AsyncClient', client_factory)
    video = await video_controller._submit_generation(VideoGenerateRequest(scene_id=scene.id,
        model_config_id=config.id, generate_audio=False,
        reference_media=[VideoReferenceMedia(type='image', url=upload)]))
    content = outbound[0]['content']
    assert [item['image_url']['url'] for item in content[1:]] == [
        *(f'https://cdn.example.com/{i}.png' for i in range(8)), upload]
    assert '[图8]' in content[0]['text']
    assert '[图9]' in content[0]['text']
    assert '角色8的外貌描述' in content[0]['text']
    assert '角色9的外貌描述' in content[0]['text']
    assert '@{角色8}' not in content[0]['text']
    assert video.metadata['input_image_count'] == 9
    assert subjects[9]['images']  # Transport copies do not change the stored asset selection.
    await scene.refresh_from_db()
    assert scene.prompt == prompt
    await SeedanceGenerator(config).query('overflow-accepted')

@pytest.mark.asyncio
async def test_生成视频_提交成功():
    """正常提交视频生成，返回 Video 记录。"""
    scene, config = await _create_scene_with_config()
    req = VideoGenerateRequest(
        scene_id=scene.id,
        model_config_id=config.id,
    )

    with patch("controllers.video.get_generator") as mock_factory:
        mock_gen = AsyncMock()
        mock_gen.submit.return_value = "ext-task-001"
        mock_factory.return_value = mock_gen

        video = await video_controller._submit_generation(req)

    assert video.id is not None
    assert video.scene_id == scene.id
    assert video.model_type == VideoModelTypeEnum.seedance.value
    assert video.metadata["model_config_id"] == config.id
    assert video.metadata["model_name"] == config.name
    assert video.metadata["model"] == config.model
    assert video.metadata["video_model_type"] == "seedance_2"
    assert video.metadata["api_protocol"] == config.api_protocol
    assert video.metadata["group_name"] == config.group_name
    assert video.external_task_id == "ext-task-001"
    assert video.status == TaskStatusEnum.pending.value
    await scene.refresh_from_db()
    assert scene.metadata["current_video_id"] == video.id
    print(f"    生成视频成功: video_id={video.id}, task_id={video.external_task_id}")


@pytest.mark.asyncio
@pytest.mark.parametrize("model_type,protocol,base_url", [
    ("minimax_h3", "minimax", "https://api.minimaxi.com"),
    ("minimax_h3_autodl", "autodl", "https://autodl.art/api/v1/comfyui"),
])
async def test_生成_minimax_h3_视频记录正确供应商类型(model_type, protocol, base_url):
    scene, config = await _create_scene_with_config(
        model_name="minimax-h3",
        video_model_type=model_type,
        api_protocol=protocol,
        base_url=base_url,
    )
    req = VideoGenerateRequest(
        scene_id=scene.id,
        model_config_id=config.id,
        resolution="768P",
        aspect_ratio="16:9",
    )

    with patch("controllers.video.get_generator") as mock_factory:
        mock_gen = AsyncMock()
        mock_gen.submit.return_value = "minimax-task-001"
        mock_factory.return_value = mock_gen
        video = await video_controller._submit_generation(req)

    assert video.model_type == VideoModelTypeEnum.minimax.value
    assert video.metadata["video_model_type"] == model_type


@pytest.mark.asyncio
async def test_wan3_输入参考视频与输出视频总时长不能超过30秒():
    reference_url = "https://cdn.example.com/reference.mp4"
    mention = reference_mention_syntax("video", reference_url)
    scene, config = await _create_scene_with_config(
        prompt=f"{mention} 作为动作参考",
        model_name="wan3",
        video_model_type="wan_3",
        api_protocol="dashscope",
        base_url="https://workspace.cn-beijing.maas.aliyuncs.com",
    )
    req = VideoGenerateRequest(
        scene_id=scene.id,
        model_config_id=config.id,
        resolution="1080P",
        aspect_ratio="adaptive",
        duration=21,
        reference_media=[VideoReferenceMedia(
            type="video",
            url=reference_url,
            name="动作参考.mp4",
            duration=10,
        )],
    )

    with pytest.raises(HTTPException, match="输入参考视频与输出视频总时长不超过 30 秒"):
        await video_controller._submit_generation(req)


@pytest.mark.asyncio
async def test_生成视频_供应商提交失败时持久化异常记录():
    """供应商同步拒绝请求时，失败详情仍能在预览区与状态轨道中恢复。"""
    scene, config = await _create_scene_with_config()
    req = VideoGenerateRequest(scene_id=scene.id, model_config_id=config.id)

    with patch("controllers.video.get_generator") as mock_factory:
        mock_gen = AsyncMock()
        mock_gen.submit.side_effect = VideoProviderError(
            "视频供应商请求失败：参考图片格式不受支持（HTTP 400，request_id=req-test）"
        )
        mock_factory.return_value = mock_gen
        video = await video_controller._submit_generation(req)

    assert video.status == TaskStatusEnum.failed.value
    assert video.external_task_id is None
    assert video.metadata["error"] == (
        "视频供应商请求失败：参考图片格式不受支持（HTTP 400，request_id=req-test）"
    )
    persisted = await Video.get(id=video.id)
    assert persisted.status == TaskStatusEnum.failed.value
    assert persisted.metadata["error"] == video.metadata["error"]


@pytest.mark.asyncio
async def test_failed_video_submission_is_preserved_and_user_can_start_a_new_attempt(monkeypatch):
    from services.creation_agent.video_jobs import submit_video
    from test.test_services.test_skill_workflow import enabled_project

    await enabled_project()
    scene, config = await _create_scene_with_config()
    request = VideoGenerateRequest(scene_id=scene.id, model_config_id=config.id)
    generator = AsyncMock()
    generator.submit.side_effect = VideoProviderError('response lost', submission_uncertain=True)
    monkeypatch.setattr('controllers.video.get_generator', lambda config: generator)
    video = await video_controller._submit_generation(request)
    assert video.status == TaskStatusEnum.failed.value
    assert video.metadata['submission_uncertain'] is True
    assert '可以重新生成' in video.metadata['error']
    retry = await submit_video(request)
    assert retry.id != video.id
    await video.refresh_from_db()
    assert video.status == TaskStatusEnum.failed.value and video.metadata['submission_uncertain'] is True
    generator.submit.assert_awaited_once()


@pytest.mark.asyncio
async def test_进行中的视频不会阻止用户立即提交新的生成():
    from models.ai_task import AiTask
    from services.creation_agent.video_jobs import submit_video
    from test.test_services.test_skill_workflow import enabled_project

    await enabled_project()
    scene, config = await _create_scene_with_config()
    request = VideoGenerateRequest(scene_id=scene.id, model_config_id=config.id)

    first = await submit_video(request)
    second = await submit_video(request)

    assert first.id != second.id
    assert first.metadata["agent_run_id"] != second.metadata["agent_run_id"]
    assert first.metadata["model_name"] == config.name
    assert first.metadata["api_protocol"] == config.api_protocol
    assert await Video.filter(id__in=[first.id, second.id], status=TaskStatusEnum.queued.value).count() == 2
    assert await AiTask.filter(id__in=[first.metadata["agent_run_id"], second.metadata["agent_run_id"]]).count() == 2


@pytest.mark.asyncio
async def test_同一请求标识仍复用进行中的视频():
    from uuid import uuid4
    from models.ai_task import AiTask
    from services.creation_agent.video_jobs import submit_video
    from test.test_services.test_skill_workflow import enabled_project

    await enabled_project()
    scene, config = await _create_scene_with_config()
    request = VideoGenerateRequest(scene_id=scene.id, model_config_id=config.id, request_id=uuid4())

    first = await submit_video(request)
    repeat = await submit_video(request)

    assert repeat.id == first.id
    assert await AiTask.all().count() == 1


@pytest.mark.asyncio
async def test_生成视频_传递并记录参考图片和视频():
    image = VideoReferenceMedia(type="image", url="https://cdn.example.com/look.png", width=1024, height=1024)
    motion = VideoReferenceMedia(type="video", url="https://cdn.example.com/motion.mp4", duration=8, width=1280, height=720)
    scene, config = await _create_scene_with_config(
        prompt=f"使用 {reference_mention_syntax('image', image.url)} 和 {reference_mention_syntax('video', motion.url)}"
    )
    req = VideoGenerateRequest(
        scene_id=scene.id,
        model_config_id=config.id,
        reference_media=[image, motion],
    )

    with patch("controllers.video.get_generator") as mock_factory:
        mock_gen = AsyncMock()
        mock_gen.submit.return_value = "reference-task"
        mock_factory.return_value = mock_gen
        video = await video_controller._submit_generation(req)

    kwargs = mock_gen.submit.call_args.kwargs
    assert kwargs["reference_images"] == ["https://cdn.example.com/look.png"]
    assert kwargs["reference_videos"] == ["https://cdn.example.com/motion.mp4"]
    assert video.metadata["reference_media"][1]["duration"] == 8.0


@pytest.mark.asyncio
@pytest.mark.parametrize(("model_type", "protocol", "base"), [
    ("wan_3", "dashscope", "https://workspace.cn-beijing.maas.aliyuncs.com"),
    ("seedance_2", "volcengine_ark", "https://cat.example/v1"),
])
async def test_本地参考视频交给适配器临时上传而不依赖媒体公网地址(monkeypatch, model_type, protocol, base):
    monkeypatch.setattr("config.settings.STUDIO_PLATFORM_BASE_URL", "https://cat.example/v1")
    local_url = "/media/video-references/motion.mp4"
    scene, config = await _create_scene_with_config(
        prompt=f"使用 {reference_mention_syntax('video', local_url)} 作为动作参考",
        video_model_type=model_type,
        api_protocol=protocol,
        base_url=base,
    )
    if model_type == "seedance_2":
        config.model, config.api_key = "nv-10", "nv_fixture"
        await config.save()
    req = VideoGenerateRequest(
        scene_id=scene.id,
        model_config_id=config.id,
        reference_media=[VideoReferenceMedia(
            type="video",
            url=local_url,
            duration=8,
            width=1280,
            height=720,
        )],
    )

    with (
        patch("controllers.video.verify_local_reference", new_callable=AsyncMock) as verify,
        patch("controllers.video.get_generator") as mock_factory,
    ):
        verify.return_value = {"duration": 8.0}
        mock_gen = AsyncMock()
        mock_gen.submit.return_value = "wan-local-video"
        mock_factory.return_value = mock_gen
        await video_controller._submit_generation(req)

    assert mock_gen.submit.call_args.kwargs["reference_videos"] == [local_url]


@pytest.mark.asyncio
async def test_生成视频_未在提示词引用的上传素材不会提交供应商():
    scene, config = await _create_scene_with_config(prompt="只生成空镜头")
    req = VideoGenerateRequest(
        scene_id=scene.id,
        model_config_id=config.id,
        reference_media=[
            VideoReferenceMedia(type="image", url="https://cdn.example.com/person.png"),
            VideoReferenceMedia(type="video", url="https://cdn.example.com/motion.mp4", duration=8),
        ],
    )

    with patch("controllers.video.get_generator") as mock_factory:
        mock_gen = AsyncMock()
        mock_gen.submit.return_value = "no-reference-task"
        mock_factory.return_value = mock_gen
        video = await video_controller._submit_generation(req)

    kwargs = mock_gen.submit.call_args.kwargs
    assert kwargs["reference_images"] == []
    assert kwargs["reference_videos"] == []
    assert video.metadata["reference_media"] == []


@pytest.mark.asyncio
async def test_首尾帧模式_拒绝全模态参考素材():
    scene, config = await _create_scene_with_config()
    req = VideoGenerateRequest(
        scene_id=scene.id,
        model_config_id=config.id,
        generation_mode="keyframes",
        first_frame_url="https://cdn.example.com/first.png",
        last_frame_url="https://cdn.example.com/last.png",
        reference_media=[VideoReferenceMedia(type="image", url="https://cdn.example.com/reference.png")],
    )

    with pytest.raises(HTTPException, match="不能同时"):
        await video_controller._submit_generation(req)


@pytest.mark.asyncio
async def test_生成视频_分镜不存在():
    """分镜ID不存在时报 404。"""
    req = VideoGenerateRequest(
        scene_id=99999,
        model_config_id=1,
    )
    with pytest.raises(HTTPException) as exc_info:
        await video_controller._submit_generation(req)
    assert exc_info.value.status_code == 404
    assert "分镜" in exc_info.value.detail
    print(f"    分镜不存在: {exc_info.value.detail}")


@pytest.mark.asyncio
async def test_生成视频_未选择可用配置报400():
    """提交不存在或未启用的视频配置时报 400。"""
    novel = await Novel.create(name="No Config Novel", author="Author")
    chapter = await Chapter.create(novel=novel, number=1, name="第1章", content="内容")
    scene = await Scene.create(chapter=chapter, sequence=1, prompt="test", duration=6.0)

    req = VideoGenerateRequest(
        scene_id=scene.id,
        model_config_id=99999,
    )
    with pytest.raises(HTTPException) as exc_info:
        await video_controller._submit_generation(req)
    assert exc_info.value.status_code == 400
    assert "未启用或已被删除" in exc_info.value.detail
    print(f"    无配置: {exc_info.value.detail}")


@pytest.mark.asyncio
async def test_生成视频_解析资产引用():
    """prompt 含 @资产昵称 时解析并传递 subjects。"""
    novel = await Novel.create(name="Asset Resolve Novel", author="Author")
    chapter = await Chapter.create(novel=novel, number=1, name="第1章", content="内容")
    asset = await Asset.create(
        novel=novel,
        asset_type=AssetTypeEnum.person.value,
        canonical_name="张三",
        aliases=["小张"],
    )
    scene = await Scene.create(
        chapter=chapter, sequence=1,
        prompt="@张三 在大殿中行走",
        duration=6.0,
    )
    await scene.assets.add(asset)
    config = await AiModelConfig.create(
        task_type=AiTaskTypeEnum.video.value,
        name="seedance-2",
        base_url="https://ark.cn-beijing.volces.com/api/v3",
        api_key="sk-test",
        model="mock-model",
        api_protocol="volcengine_ark",
        video_model_type="seedance_2",
        is_active=True,
    )
    req = VideoGenerateRequest(
        scene_id=scene.id,
        model_config_id=config.id,
    )

    with patch("controllers.video.get_generator") as mock_factory:
        mock_gen = AsyncMock()
        mock_gen.submit.return_value = "ext-task-002"
        mock_factory.return_value = mock_gen

        video = await video_controller._submit_generation(req)

        # 验证 submit 被调用时传递了 subjects
        call_kwargs = mock_gen.submit.call_args
        subjects = call_kwargs.kwargs.get("subjects") or call_kwargs[1].get("subjects")
        assert subjects is not None
        assert len(subjects) == 1
        assert subjects[0]["name"] == "张三"

    assert video.external_task_id == "ext-task-002"
    print(f"    解析资产引用: subjects={[s['name'] for s in subjects]}")


@pytest.mark.asyncio
async def test_生成视频_提交角色与旁白音频并添加显式映射():
    character_voice = await AudioReference.create(
        nickname="张三音色", gender="男",
        audio_url="https://example.com/zhangsan.mp3", avatar_url="",
        asset_id="voice-zhangsan",
    )
    narrator_voice = await AudioReference.create(
        nickname="旁白音色", gender="女",
        audio_url="https://example.com/narrator.mp3", avatar_url="",
        asset_id="voice-narrator",
    )
    novel = await Novel.create(
        name="Voice Resolve Novel", author="Author",
        narrator_audio_reference_id=narrator_voice.id,
        storyboard_strategy="narration",
    )
    chapter = await Chapter.create(novel=novel, number=1, name="第1章", content="内容")
    asset = await Asset.create(
        novel=novel,
        asset_type=AssetTypeEnum.person.value,
        canonical_name="张三",
        aliases=[],
        metadata={"voice_reference_id": character_voice.id, "voice": "张三音色"},
    )
    scene = await Scene.create(
        chapter=chapter, sequence=1,
        prompt="@张三（低声）：天亮了。",
        prompt_params={"narration": ["0.0s-1.0s: 旁白（克制）：清晨降临。"]},
        duration=6.0,
    )
    await scene.assets.add(asset)
    config = await AiModelConfig.create(
        task_type=AiTaskTypeEnum.video.value,
        name="seedance-2-voice",
        base_url="https://ark.cn-beijing.volces.com/api/v3",
        api_key="sk-test",
        model="mock-model",
        api_protocol="volcengine_ark",
        video_model_type="seedance_2",
        is_active=True,
    )

    with patch("controllers.video.get_generator") as mock_factory:
        mock_gen = AsyncMock()
        mock_gen.submit.return_value = "voice-task"
        mock_factory.return_value = mock_gen
        video = await video_controller._submit_generation(VideoGenerateRequest(
            scene_id=scene.id,
            model_config_id=config.id,
        ))

    kwargs = mock_gen.submit.call_args.kwargs
    assert kwargs["reference_audios"] == [
        "https://example.com/narrator.mp3", "https://example.com/zhangsan.mp3",
    ]
    assert kwargs["prompt"].startswith("@张三（低声）：天亮了。")
    import json
    bindings = json.loads(kwargs["prompt"].split("\n\n", 1)[1])["voice_bindings"]
    assert bindings[0] == {"subjects": ["旁白"], "role": "narrator", "reference": "[音频1]"}
    assert bindings[1] == {"subjects": ["张三"], "role": "character", "reference": "[音频2]"}
    assert video.metadata["prompt_language"] == "en"
    assert "【音色参考】" not in kwargs["prompt"]
    assert [item["reference_id"] for item in video.metadata["voice_references"]] == [
        narrator_voice.id, character_voice.id,
    ]


@pytest.mark.asyncio
async def test_生成视频_关闭声音时不提交音色参考():
    voice = await AudioReference.create(
        nickname="静音测试音色", gender="男",
        audio_url="https://example.com/voice.mp3", avatar_url="",
        asset_id="voice-muted",
    )
    novel = await Novel.create(name="Muted Voice Novel", author="Author")
    chapter = await Chapter.create(novel=novel, number=1, name="第1章", content="内容")
    asset = await Asset.create(
        novel=novel,
        asset_type=AssetTypeEnum.person.value,
        canonical_name="张三",
        metadata={"voice_reference_id": voice.id},
    )
    scene = await Scene.create(
        chapter=chapter, sequence=1, prompt="@张三说话。", duration=6.0,
    )
    await scene.assets.add(asset)
    config = await AiModelConfig.create(
        task_type=AiTaskTypeEnum.video.value,
        name="seedance-muted-voice",
        base_url="https://ark.cn-beijing.volces.com/api/v3",
        api_key="sk-test",
        model="mock-model",
        api_protocol="volcengine_ark",
        video_model_type="seedance_2",
        is_active=True,
    )

    with patch("controllers.video.get_generator") as mock_factory:
        mock_gen = AsyncMock()
        mock_gen.submit.return_value = "muted-voice-task"
        mock_factory.return_value = mock_gen
        video = await video_controller._submit_generation(VideoGenerateRequest(
            scene_id=scene.id,
            model_config_id=config.id,
            generate_audio=False,
        ))

    assert mock_gen.submit.call_args.kwargs["reference_audios"] == []
    assert "【音色参考】" not in mock_gen.submit.call_args.kwargs["prompt"]
    assert video.metadata["voice_references"] == []


@pytest.mark.asyncio
async def test_生成视频_采用分镜选择的资产衍生状态():
    """分镜 metadata 中的形态选择决定实际提交的参考图片。"""
    novel = await Novel.create(name="Scene Variant Novel", author="Author")
    chapter = await Chapter.create(novel=novel, number=3, name="第3章", content="内容")
    asset = await Asset.create(
        novel=novel,
        asset_type=AssetTypeEnum.person.value,
        canonical_name="艾伦",
        main_image="https://example.com/base.png",
    )
    variant = await AssetVariant.create(
        asset=asset,
        name="负伤形态",
        images=["https://example.com/injured.png"],
    )
    scene = await Scene.create(
        chapter=chapter,
        sequence=1,
        prompt="@艾伦 走入画面",
        duration=6.0,
        metadata={"asset_variant_ids": {str(asset.id): variant.id}},
    )
    await scene.assets.add(asset)
    config = await AiModelConfig.create(
        task_type=AiTaskTypeEnum.video.value,
        name="seedance-2-variant",
        base_url="https://ark.cn-beijing.volces.com/api/v3",
        api_key="sk-test",
        model="mock-model",
        api_protocol="volcengine_ark",
        video_model_type="seedance_2",
        is_active=True,
    )

    with patch("controllers.video.get_generator") as mock_factory:
        mock_gen = AsyncMock()
        mock_gen.submit.return_value = "variant-task-001"
        mock_factory.return_value = mock_gen
        await video_controller._submit_generation(VideoGenerateRequest(
            scene_id=scene.id,
            model_config_id=config.id,
        ))

    subjects = mock_gen.submit.call_args.kwargs["subjects"]
    assert subjects[0]["variant_name"] == "负伤形态"
    assert subjects[0]["images"] == ["https://example.com/injured.png"]


@pytest.mark.asyncio
async def test_同一分镜同时传入基础和两个衍生形态的图片():
    from services.video.seedance import SeedanceGenerator
    novel = await Novel.create(name='多形态同框')
    chapter = await Chapter.create(novel=novel, number=1, name='同框', content='正文')
    asset = await Asset.create(novel=novel, asset_type=1, canonical_name='苏玄', main_image='https://example.com/base.png')
    young = await AssetVariant.create(asset=asset, name='少年', images=['https://example.com/young.png'])
    adult = await AssetVariant.create(asset=asset, name='成年', images=['https://example.com/adult.png'])
    prompt = '@{苏玄}、@{苏玄#少年}与@{苏玄#成年}同框。'
    scene = await Scene.create(chapter=chapter, sequence=1, prompt=prompt, duration=6,
        metadata={'asset_variant_ids': {str(asset.id): adult.id}})
    await scene.assets.add(asset)
    config = await AiModelConfig.create(task_type=4, name='test-video', model='mock', base_url='https://example.invalid',
        api_key='test', api_protocol='volcengine_ark', video_model_type='seedance_2', is_active=True)
    with patch('controllers.video.get_generator') as factory:
        provider = AsyncMock()
        provider.submit.return_value = 'local-multi-variant'
        factory.return_value = provider
        await video_controller._submit_generation(VideoGenerateRequest(scene_id=scene.id, model_config_id=config.id))
    subjects = provider.submit.call_args.kwargs['subjects']
    assert [subject['images'] for subject in subjects] == [[asset.main_image], list(young.images), list(adult.images)]
    rendered, images = SeedanceGenerator._process_prompt(prompt, subjects, 9)
    assert images == [asset.main_image, young.images[0], adult.images[0]]
    assert rendered == '[图1]、[图2]与[图3]同框。'


@pytest.mark.asyncio
async def test_首尾帧生成_必须同时提供两张图片():
    """首尾帧模式缺少任意一帧时，不提交外部生成任务。"""
    scene, config = await _create_scene_with_config()
    req = VideoGenerateRequest(
        scene_id=scene.id,
        model_config_id=config.id,
        generation_mode="keyframes",
        first_frame_url="https://cdn.example.com/first.png",
    )

    with pytest.raises(HTTPException) as exc_info:
        await video_controller._submit_generation(req)

    assert exc_info.value.status_code == 400
    assert "首帧和尾帧" in exc_info.value.detail


@pytest.mark.asyncio
async def test_首尾帧生成_传递关键帧并记录模式():
    """首尾帧地址传给视频生成器，并写入视频元数据。"""
    scene, config = await _create_scene_with_config()
    req = VideoGenerateRequest(
        scene_id=scene.id,
        model_config_id=config.id,
        generation_mode="keyframes",
        first_frame_url="https://cdn.example.com/first.png",
        last_frame_url="https://cdn.example.com/last.png",
    )

    with patch("controllers.video.get_generator") as mock_factory:
        mock_gen = AsyncMock()
        mock_gen.submit.return_value = "keyframe-task-001"
        mock_factory.return_value = mock_gen

        video = await video_controller._submit_generation(req)

    kwargs = mock_gen.submit.call_args.kwargs
    assert kwargs["generation_mode"] == "keyframes"
    assert kwargs["first_frame_url"] == "https://cdn.example.com/first.png"
    assert kwargs["last_frame_url"] == "https://cdn.example.com/last.png"
    assert kwargs["subjects"] is None
    assert video.metadata["generation_mode"] == "keyframes"


# =====================================================================
# query_status 方法
# =====================================================================

@pytest.mark.asyncio
async def test_查询视频状态_进行中():
    """查询进行中的任务，返回进度。"""
    scene, config = await _create_scene_with_config()
    video = await Video.create(
        scene=scene,
        model_type=VideoModelTypeEnum.viduq2.value,
        external_task_id="ext-query-001",
        status=TaskStatusEnum.pending.value,
    )

    with patch("controllers.video.get_generator") as mock_factory:
        mock_gen = AsyncMock()
        mock_gen.query.return_value = {
            "status": TaskStatusEnum.running,
            "progress": 50,
            "url": None,
            "metadata": {},
        }
        mock_factory.return_value = mock_gen

        result = await video_controller.query_status(video.id)

    assert result.status == TaskStatusEnum.running.value
    assert result.progress == 50
    from schemas.video import VideoOut, VideoQueryOut
    assert VideoQueryOut.model_validate(result).progress == 50
    assert VideoOut.model_validate(result).progress == 50
    print(f"    查询进行中: status={result.status}, progress={result.progress}, video_id={result.id}")


@pytest.mark.asyncio
async def test_查询视频状态_已完成():
    """任务完成时更新 url 和 status。"""
    scene, config = await _create_scene_with_config()
    video = await Video.create(
        scene=scene,
        model_type=VideoModelTypeEnum.viduq2.value,
        external_task_id="ext-query-002",
        status=TaskStatusEnum.running.value,
    )

    with patch("controllers.video.get_generator") as mock_factory, \
         patch("controllers.video._download_video", new_callable=AsyncMock) as mock_dl:
        mock_gen = AsyncMock()
        mock_gen.query.return_value = {
            "status": TaskStatusEnum.completed,
            "progress": 100,
            "url": "https://cdn.example.com/video.mp4",
            "metadata": {"duration": 6.0},
        }
        mock_factory.return_value = mock_gen
        mock_dl.return_value = (
            f"./media/videos/{video.id}.mp4",
            {
                "poster_thumbnail_url": f"/media/videos/posters/{video.id}-thumbnail.webp",
                "poster_url": f"/media/videos/posters/{video.id}-preview.webp",
            },
        )

        result = await video_controller.query_status(video.id)

    assert result.status == TaskStatusEnum.completed.value
    assert result.url == f"./media/videos/{video.id}.mp4"
    assert result.metadata["poster_url"].endswith("-preview.webp")
    mock_dl.assert_called_once_with("https://cdn.example.com/video.mp4", video.id)
    print(f"    查询已完成: url={result.url}")


@pytest.mark.asyncio
async def test_并发查询同一完成任务只收口一次():
    """页面轮询与后台收口并发时，不重复查询、下载或计费。"""
    scene, config = await _create_scene_with_config()
    video = await Video.create(
        scene=scene,
        model_type=VideoModelTypeEnum.seedance.value,
        external_task_id="ext-concurrent-completed",
        status=TaskStatusEnum.running.value,
        metadata={"model_config_id": config.id},
    )

    with patch("controllers.video.get_generator") as mock_factory, \
         patch("controllers.video._download_video", new_callable=AsyncMock) as mock_download:
        generator = AsyncMock()
        generator.query.return_value = {
            "status": TaskStatusEnum.completed,
            "progress": 100,
            "url": "https://cdn.example.com/concurrent.mp4",
            "metadata": {"duration": 6.0},
        }
        mock_factory.return_value = generator
        mock_download.return_value = f"/media/videos/{video.id}.mp4"

        first, second = await asyncio.gather(
            video_controller.query_status(video.id),
            video_controller.query_status(video.id),
        )

    assert first.status == TaskStatusEnum.completed.value
    assert second.status == TaskStatusEnum.completed.value
    generator.query.assert_awaited_once_with(video.external_task_id)
    mock_download.assert_awaited_once_with(
        "https://cdn.example.com/concurrent.mp4",
        video.id,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("requested", [False, None, True])
async def test_返回尾帧_注入同章下一分镜参考图(requested):
    scene, config = await _create_scene_with_config()
    next_scene = await Scene.create(
        chapter_id=scene.chapter_id,
        sequence=2,
        prompt="下一镜头",
        duration=6.0,
        metadata={"video_reference_media": [{"type": "image", "url": "https://cdn.example.com/manual.png"}]},
    )
    video = await Video.create(
        scene=scene,
        model_type=VideoModelTypeEnum.seedance.value,
        external_task_id="return-last-frame-task",
        status=TaskStatusEnum.running.value,
        metadata={
            "model_config_id": config.id,
            "video_model_type": "seedance_2",
            **({"return_last_frame": requested} if requested is not None else {}),
        },
    )

    with patch("controllers.video.get_generator") as mock_factory, \
         patch("controllers.video._download_video", new_callable=AsyncMock) as mock_video_download, \
         patch("controllers.video._download_last_frame", new_callable=AsyncMock) as mock_frame_download:
        mock_gen = AsyncMock()
        mock_gen.query.return_value = {
            "status": TaskStatusEnum.completed,
            "progress": 100,
            "url": "https://cdn.example.com/video.mp4",
            "metadata": {"last_frame_url": "https://cdn.example.com/last.png"},
        }
        mock_factory.return_value = mock_gen
        mock_video_download.return_value = f"/media/videos/{video.id}.mp4"
        mock_frame_download.return_value = f"/media/video-references/last-frame-{video.id}.png"
        result = await video_controller.query_status(video.id)

    await next_scene.refresh_from_db()
    if not requested:
        assert next_scene.prompt == "下一镜头"
        assert next_scene.metadata["video_reference_media"] == [{"type": "image", "url": "https://cdn.example.com/manual.png"}]
        mock_frame_download.assert_not_awaited()
        return
    references = next_scene.metadata["video_reference_media"]
    assert references[0]["url"] == f"/media/video-references/last-frame-{video.id}.png"
    assert references[0]["source_scene_id"] == scene.id
    assert references[1]["url"] == "https://cdn.example.com/manual.png"
    assert result.metadata["last_frame_injected_scene_id"] == next_scene.id
    mention = reference_mention_syntax("image", references[0]["url"])
    assert next_scene.prompt.startswith(f'【首帧衔接】\n首帧参考：{mention}')
    assert next_scene.prompt.endswith("下一镜头")
    assert result.metadata["last_frame_prompt_instruction"] in next_scene.prompt
    assert select_referenced_media(
        next_scene.prompt,
        [VideoReferenceMedia(
            type=references[0]["type"],
            url=references[0]["url"],
            mention_url=references[0]["mention_url"],
            name=references[0]["name"],
        )],
    )[0].url == references[0]["url"]


@pytest.mark.asyncio
@pytest.mark.parametrize(("model_type", "protocol"), [("minimax_h3", "minimax"), ("seedance_2_5", "volcengine_ark")])
async def test_供应商未返回尾帧时_ffmpeg_提取并注入下一分镜(model_type, protocol):
    scene, config = await _create_scene_with_config(
        model_name="minimax-h3",
        video_model_type=model_type,
        api_protocol=protocol,
        base_url="https://api.minimaxi.com",
    )
    next_scene = await Scene.create(
        chapter_id=scene.chapter_id,
        sequence=2,
        prompt="下一镜头",
        duration=6.0,
    )
    video = await Video.create(
        scene=scene,
        model_type=VideoModelTypeEnum.seedance.value if protocol == "volcengine_ark" else VideoModelTypeEnum.minimax.value,
        external_task_id="minimax-no-last-frame",
        status=TaskStatusEnum.running.value,
        metadata={
            "model_config_id": config.id,
            "video_model_type": model_type,
            "return_last_frame": True,
            "team_id": 7,
        },
    )

    with patch("controllers.video.get_generator") as mock_factory, \
         patch("controllers.video._download_video", new_callable=AsyncMock) as mock_video_download, \
         patch(
             "controllers.video.last_frame_service.extract_and_store",
             new_callable=AsyncMock,
         ) as mock_extract:
        mock_gen = AsyncMock()
        mock_gen.query.return_value = {
            "status": TaskStatusEnum.completed,
            "progress": 100,
            "url": "https://cdn.example.com/minimax.mp4",
            "metadata": {"duration": 6},
        }
        mock_factory.return_value = mock_gen
        mock_video_download.return_value = "uploads/7/videos/minimax.mp4"
        mock_extract.return_value = "uploads/7/video-references/last-frame.png"

        result = await video_controller.query_status(video.id)

    mock_extract.assert_awaited_once_with(
        "uploads/7/videos/minimax.mp4",
        video.id,
        team_id=7,
    )
    await next_scene.refresh_from_db()
    assert next_scene.metadata["video_reference_media"][0]["url"] == (
        "uploads/7/video-references/last-frame.png"
    )
    assert result.metadata["last_frame_source"] == "ffmpeg"
    assert result.metadata["last_frame_url"] == "uploads/7/video-references/last-frame.png"


@pytest.mark.asyncio
async def test_返回尾帧_章节末镜头注入下一章首镜头():
    scene, config = await _create_scene_with_config()
    chapter = await Chapter.get(id=scene.chapter_id)
    next_chapter = await Chapter.create(
        novel_id=chapter.novel_id,
        number=chapter.number + 1,
        name="下一章",
        content="内容",
    )
    next_scene = await Scene.create(
        chapter=next_chapter,
        sequence=1,
        prompt="跨章镜头",
        duration=6.0,
    )
    video = await Video.create(
        scene=scene,
        model_type=VideoModelTypeEnum.seedance.value,
        external_task_id="cross-chapter-last-frame-task",
        status=TaskStatusEnum.running.value,
        metadata={
            "model_config_id": config.id,
            "video_model_type": "seedance_2",
            "return_last_frame": True,
        },
    )

    with patch("controllers.video.get_generator") as mock_factory, \
         patch("controllers.video._download_video", new_callable=AsyncMock) as mock_video_download, \
         patch("controllers.video._download_last_frame", new_callable=AsyncMock) as mock_frame_download:
        mock_gen = AsyncMock()
        mock_gen.query.return_value = {
            "status": TaskStatusEnum.completed,
            "progress": 100,
            "url": "https://cdn.example.com/video.mp4",
            "metadata": {"last_frame_url": "https://cdn.example.com/cross-last.png"},
        }
        mock_factory.return_value = mock_gen
        mock_video_download.return_value = f"/media/videos/{video.id}.mp4"
        mock_frame_download.return_value = f"/media/video-references/last-frame-{video.id}.png"
        await video_controller.query_status(video.id)

    await next_scene.refresh_from_db()
    assert next_scene.metadata["video_reference_media"][0]["source_scene_id"] == scene.id
    assert next_scene.prompt.startswith('【首帧衔接】\n首帧参考：')


@pytest.mark.asyncio
async def test_查询视频状态_已完成不再查询():
    """已完成的视频不再调用外部 API。"""
    scene, config = await _create_scene_with_config()
    video = await Video.create(
        scene=scene,
        model_type=VideoModelTypeEnum.viduq2.value,
        external_task_id="ext-query-003",
        status=TaskStatusEnum.completed.value,
        url="https://cdn.example.com/done.mp4",
    )

    # 不应调用 get_generator
    result = await video_controller.query_status(video.id)
    assert result.status == TaskStatusEnum.completed.value
    assert result.url == "https://cdn.example.com/done.mp4"
    print(f"    已完成不再查询: url={result.url}")


@pytest.mark.asyncio
async def test_查询视频状态_失败():
    """任务失败时更新 status。"""
    scene, config = await _create_scene_with_config()
    video = await Video.create(
        scene=scene,
        model_type=VideoModelTypeEnum.viduq2.value,
        external_task_id="ext-query-004",
        status=TaskStatusEnum.running.value,
    )

    with patch("controllers.video.get_generator") as mock_factory:
        mock_gen = AsyncMock()
        mock_gen.query.return_value = {
            "status": TaskStatusEnum.failed,
            "progress": None,
            "url": None,
            "metadata": {"err_code": "timeout"},
        }
        mock_factory.return_value = mock_gen

        result = await video_controller.query_status(video.id)

    assert result.status == TaskStatusEnum.failed.value
    print(f"    查询失败: status={result.status}")


@pytest.mark.asyncio
async def test_查询视频状态_配置停用后仍使用任务原配置():
    scene, config = await _create_scene_with_config()
    video = await Video.create(
        scene=scene,
        model_type=VideoModelTypeEnum.seedance.value,
        external_task_id="disabled-config-task",
        status=TaskStatusEnum.running.value,
        metadata={"model_config_id": config.id, "video_model_type": "seedance_2"},
    )
    config.is_active = False
    await config.save(update_fields=["is_active"])

    with patch("controllers.video.get_generator") as mock_factory:
        mock_gen = AsyncMock()
        mock_gen.query.return_value = {
            "status": TaskStatusEnum.running,
            "progress": 50,
            "url": None,
            "metadata": {},
        }
        mock_factory.return_value = mock_gen

        result = await video_controller.query_status(video.id)

    assert result.status == TaskStatusEnum.running.value
    assert mock_factory.call_args.args[0].id == config.id


# =====================================================================
# 边界情况
# =====================================================================

@pytest.mark.asyncio
async def test_查询视频_无外部任务ID():
    """无 external_task_id 时报 400。"""
    scene, _ = await _create_scene_with_config()
    video = await Video.create(
        scene=scene,
        model_type=VideoModelTypeEnum.viduq2.value,
        status=TaskStatusEnum.pending.value,
        external_task_id=None,
    )

    with pytest.raises(HTTPException) as exc_info:
        await video_controller.query_status(video.id)
    assert exc_info.value.status_code == 400
    assert "外部任务ID" in exc_info.value.detail
    print(f"    无外部任务ID: {exc_info.value.detail}")


@pytest.mark.asyncio
async def test_查询视频_配置不存在():
    """查询时配置已被删除报 404。"""
    novel = await Novel.create(name="No Cfg Query Novel", author="Author")
    chapter = await Chapter.create(novel=novel, number=1, name="第1章", content="内容")
    scene = await Scene.create(chapter=chapter, sequence=1, prompt="test", duration=6.0)
    # 不创建 AiModelConfig
    video = await Video.create(
        scene=scene,
        model_type=VideoModelTypeEnum.viduq2.value,
        external_task_id="orphan-task",
        status=TaskStatusEnum.pending.value,
    )

    with pytest.raises(HTTPException) as exc_info:
        await video_controller.query_status(video.id)
    assert exc_info.value.status_code == 404
    assert "启用一个模型" in exc_info.value.detail
    print(f"    配置不存在: {exc_info.value.detail}")


# =====================================================================
# CRUD
# =====================================================================

@pytest.mark.asyncio
async def test_视频生成记录按时间倒序并可恢复成功版本():
    scene, _ = await _create_scene_with_config()
    completed = await Video.create(
        scene=scene,
        model_type=VideoModelTypeEnum.seedance.value,
        status=TaskStatusEnum.completed.value,
        url="/media/videos/completed.mp4",
    )
    failed = await Video.create(
        scene=scene,
        model_type=VideoModelTypeEnum.seedance.value,
        status=TaskStatusEnum.failed.value,
        metadata={"error": "provider rejected"},
    )
    scene.metadata = {"current_video_id": failed.id, "preserved": True}
    await scene.save(update_fields=["metadata", "updated_at"])

    history = await video_controller.generation_history(scene.id)
    selected = await video_controller.select_current(completed.id)

    assert [record.id for record in history] == [failed.id, completed.id]
    assert selected.id == completed.id
    await scene.refresh_from_db()
    assert scene.metadata == {"current_video_id": completed.id, "preserved": True}


@pytest.mark.asyncio
async def test_未完成视频不能设为当前版本():
    scene, _ = await _create_scene_with_config()
    pending = await Video.create(
        scene=scene,
        model_type=VideoModelTypeEnum.seedance.value,
        status=TaskStatusEnum.pending.value,
    )

    with pytest.raises(HTTPException) as exc_info:
        await video_controller.select_current(pending.id)

    assert exc_info.value.status_code == 400
    assert "已完成" in exc_info.value.detail


@pytest.mark.asyncio
async def test_章节合并按分镜顺序使用当前已有视频并跳过缺失分镜():
    novel = await Novel.create(name="章节合并", author="Author", team_id=7)
    chapter = await Chapter.create(novel=novel, number=1, name="第1章", content="内容")
    scene_3 = await Scene.create(chapter=chapter, sequence=3, prompt="3", duration=6.0)
    scene_1 = await Scene.create(chapter=chapter, sequence=1, prompt="1", duration=4.0)
    await Scene.create(chapter=chapter, sequence=2, prompt="2", duration=5.0)
    selected = await Video.create(
        scene=scene_1,
        model_type=VideoModelTypeEnum.seedance.value,
        status=TaskStatusEnum.completed.value,
        url="/media/videos/selected.mp4",
    )
    await Video.create(
        scene=scene_1,
        model_type=VideoModelTypeEnum.seedance.value,
        status=TaskStatusEnum.completed.value,
        url="/media/videos/newer.mp4",
    )
    scene_1.metadata = {"current_video_id": selected.id}
    await scene_1.save(update_fields=["metadata", "updated_at"])
    third = await Video.create(
        scene=scene_3,
        model_type=VideoModelTypeEnum.seedance.value,
        status=TaskStatusEnum.completed.value,
        url="/media/videos/third.mp4",
    )

    with patch(
        "controllers.video.video_merger.merge_videos_from_storage",
        new_callable=AsyncMock,
        return_value="/media/videos/merged/chapter.mp4",
    ) as merge, patch(
        "controllers.video.video_poster_service.extract_and_store",
        new_callable=AsyncMock,
        return_value={
            "poster_url": "/media/videos/merged/posters/chapter-preview.webp",
            "poster_thumbnail_url": "/media/videos/merged/posters/chapter-thumbnail.webp",
        },
    ) as posters:
        result = await video_controller._compose_chapter(chapter.id)

    assert [video.id for video in merge.call_args.args[0]] == [selected.id, third.id]
    assert merge.call_args.args[1] == chapter.id
    assert merge.call_args.kwargs == {"team_id": 7}
    posters.assert_awaited_once_with(
        "/media/videos/merged/chapter.mp4",
        chapter.id,
    )
    assert result == {
        "chapter_id": chapter.id,
        "merged_url": "/media/videos/merged/chapter.mp4",
        "poster_url": "/media/videos/merged/posters/chapter-preview.webp",
        "poster_thumbnail_url": "/media/videos/merged/posters/chapter-thumbnail.webp",
        "video_count": 2,
        "total_duration": 10.0,
    }


@pytest.mark.asyncio
async def test_章节没有已生成视频时不能合并():
    novel = await Novel.create(name="空章节合并", author="Author")
    chapter = await Chapter.create(novel=novel, number=1, name="第1章", content="内容")
    await Scene.create(chapter=chapter, sequence=1, prompt="1", duration=4.0)

    with pytest.raises(HTTPException) as exc_info:
        await video_controller._compose_chapter(chapter.id)

    assert exc_info.value.status_code == 400
    assert "还没有已生成的视频" in exc_info.value.detail


@pytest.mark.asyncio
async def test_严格章节合并要求每个分镜当前版本均已完成():
    novel = await Novel.create(name="严格章节合并", author="Author")
    chapter = await Chapter.create(novel=novel, number=1, name="第1章", content="内容")
    first = await Scene.create(chapter=chapter, sequence=1, prompt="1", duration=4.0)
    second = await Scene.create(chapter=chapter, sequence=2, prompt="2", duration=5.0)
    completed = await Video.create(
        scene=first,
        model_type=VideoModelTypeEnum.seedance.value,
        status=TaskStatusEnum.completed.value,
        url="/media/videos/first.mp4",
    )
    pending = await Video.create(
        scene=second,
        model_type=VideoModelTypeEnum.seedance.value,
        status=TaskStatusEnum.running.value,
        url=None,
    )
    first.metadata = {"workbench": {"activeVideoId": completed.id}}
    second.metadata = {"workbench": {"activeVideoId": pending.id}}
    await first.save(update_fields=["metadata", "updated_at"])
    await second.save(update_fields=["metadata", "updated_at"])

    with pytest.raises(HTTPException) as exc_info:
        await video_controller._compose_chapter(chapter.id, strict=True)

    assert exc_info.value.status_code == 400
    assert "镜头 2" in exc_info.value.detail
    assert "全部生成完成" in exc_info.value.detail

@pytest.mark.asyncio
async def test_删除视频():
    """删除视频后不再存在。"""
    scene, _ = await _create_scene_with_config()
    video = await Video.create(
        scene=scene,
        model_type=VideoModelTypeEnum.viduq2.value,
        status=TaskStatusEnum.pending.value,
    )

    await video_controller.remove(video.id)
    exists = await Video.filter(id=video.id).exists()
    assert not exists
    print(f"    删除视频: video_id={video.id}")


class FakeCompletedGenerator:
    async def query(self, external_task_id: str) -> dict:
        return {
            "status": TaskStatusEnum.completed,
            "progress": 100,
            "url": "https://example.com/v.mp4",
            "metadata": {"duration": 5},
        }


@pytest.mark.asyncio
async def test_query_status_completed_落视频流水():
    novel = await Novel.create(name="视频计费小说", author="a")
    chapter = await Chapter.create(novel_id=novel.id, number=1, name="第1章", content="c")
    scene = await Scene.create(chapter_id=chapter.id, sequence=1, description="d", prompt="p", duration=6)
    config = await AiModelConfig.create(
        task_type=AiTaskTypeEnum.video.value,
        name="video", base_url="https://ark.cn-beijing.volces.com/api/v3", api_key="k", model="v",
        api_protocol="volcengine_ark", video_model_type="seedance_2",
        pricing={"type": "video", "currency": "CNY", "prices": {"720p": 46.0}},
        is_active=True,
    )
    video = await Video.create(
        scene_id=scene.id,
        model_type=VideoModelTypeEnum.seedance.value,
        external_task_id="ext-1",
        status=TaskStatusEnum.pending.value,
        metadata={"model_config_id": config.id, "novel_id": novel.id, "resolution": "720p", "duration": 5},
    )
    with (
        patch("controllers.video.get_generator", return_value=FakeCompletedGenerator()),
        patch("controllers.video._download_video", new=AsyncMock(return_value="/media/videos/1.mp4")),
    ):
        await video_controller.query_status(video.id)

    record = await ModelUsageRecord.filter(video_id=video.id).first()
    assert record is not None
    assert record.billing_type == "video"
    assert record.status == TaskStatusEnum.completed.value
    assert record.cost == Decimal("4.968000")  # 46 × 21600 token/s × 5s / 1e6


@pytest.mark.asyncio
async def test_query_status_completed_video_reference_uses_ref_price():
    novel = await Novel.create(name="视频参考计费小说", author="a")
    chapter = await Chapter.create(novel_id=novel.id, number=1, name="第1章", content="c")
    scene = await Scene.create(chapter_id=chapter.id, sequence=1, description="d", prompt="p", duration=6)
    config = await AiModelConfig.create(
        task_type=AiTaskTypeEnum.video.value,
        name="video", base_url="https://ark.cn-beijing.volces.com/api/v3", api_key="k", model="v",
        api_protocol="volcengine_ark", video_model_type="seedance_2",
        pricing={"type": "video", "currency": "CNY", "prices": {"720p": 46.0}, "video_reference_prices": {"720p": 28.0}},
        is_active=True,
    )
    video = await Video.create(
        scene_id=scene.id,
        model_type=VideoModelTypeEnum.seedance.value,
        external_task_id="ext-2",
        status=TaskStatusEnum.pending.value,
        metadata={"model_config_id": config.id, "novel_id": novel.id, "resolution": "720p", "duration": 5, "has_video_reference": True, "input_video_seconds": 3},
    )
    with (
        patch("controllers.video.get_generator", return_value=FakeCompletedGenerator()),
        patch("controllers.video._download_video", new=AsyncMock(return_value="/media/videos/2.mp4")),
    ):
        await video_controller.query_status(video.id)

    record = await ModelUsageRecord.filter(video_id=video.id).first()
    assert record is not None
    assert record.usage["has_video_reference"] is True
    assert record.usage["input_video_seconds"] == 3
    assert record.cost == Decimal("4.838400")  # 28 × 21600 token/s × (5+3)s / 1e6


@pytest.mark.asyncio
async def test_query_status_completed_minimax_h3_按秒与输入素材计费():
    novel = await Novel.create(name="MiniMax H3 计费小说", author="a")
    chapter = await Chapter.create(novel_id=novel.id, number=1, name="第1章", content="c")
    scene = await Scene.create(chapter_id=chapter.id, sequence=1, description="d", prompt="p", duration=5)
    config = await AiModelConfig.create(
        task_type=AiTaskTypeEnum.video.value,
        name="minimax-h3",
        base_url="https://api.minimaxi.com",
        api_key="k",
        model="MiniMax-H3",
        api_protocol="minimax",
        video_model_type="minimax_h3",
        pricing={
            "type": "video",
            "currency": "CNY",
            "billing_unit": "second",
            "prices": {"768P": 0.5, "2K": 0.8},
            "video_reference_prices": {"768P": 0.5, "2K": 0.8},
            "input_image": {"first_free": 5, "price_per_image": 0.2},
        },
        is_active=True,
    )
    video = await Video.create(
        scene_id=scene.id,
        model_type=VideoModelTypeEnum.minimax.value,
        external_task_id="minimax-ext-1",
        status=TaskStatusEnum.pending.value,
        metadata={
            "model_config_id": config.id,
            "novel_id": novel.id,
            "resolution": "768P",
            "duration": 5,
            "has_video_reference": True,
            "input_video_seconds": 3,
            "input_image_count": 7,
        },
    )
    with (
        patch("controllers.video.get_generator", return_value=FakeCompletedGenerator()),
        patch("controllers.video._download_video", new=AsyncMock(return_value="/media/videos/h3.mp4")),
    ):
        await video_controller.query_status(video.id)

    record = await ModelUsageRecord.filter(video_id=video.id).first()
    assert record is not None
    assert record.usage["input_image_count"] == 7
    assert record.cost == Decimal("4.400000")


@pytest.mark.asyncio
@pytest.mark.parametrize(('model', 'protocol', 'expected'), [
    ('seedance_2', 'volcengine_ark', '@图片3'), ('minimax_h3', 'minimax', '<Picture 3>')])
async def test_specialized_storyboard_sheet_is_the_third_image_on_the_wire(monkeypatch, model, protocol, expected):
    import json
    import httpx
    sheet = 'https://cdn.example.com/sheet.png'
    identity = 'novelvids:storyboard-sheet'
    stable = reference_mention_syntax('image', identity)
    scene, config = await _create_scene_with_config(prompt=f'Use {stable} for staging.', video_model_type=model,
                                                   api_protocol=protocol, base_url='https://example.com')
    scene.metadata = {'video_prompt_model': model, 'generic_video_prompt': '主角进入房间',
                      'work_package': {'drafts': {'general': '@{旧场景}'}}}
    await scene.save(update_fields=['metadata'])
    inputs = ['https://cdn.example.com/hero.png', 'https://cdn.example.com/set.png', sheet]
    from models.asset import Asset
    chapter = await scene.chapter
    for name, url in zip(('主角', '房间'), inputs):
        asset = await Asset.create(novel_id=chapter.novel_id, asset_type=1, canonical_name=name, main_image=url)
        await scene.assets.add(asset)
    payloads = []
    real = httpx.AsyncClient
    def reply(request):
        payloads.append(json.loads(request.content))
        return httpx.Response(200, json={'id':'mock','task_id':'mock'})
    def client(*args,**kwargs):
        return real(*args, **kwargs, transport=httpx.MockTransport(reply))
    monkeypatch.setattr(httpx,'AsyncClient',client)
    await video_controller._submit_generation(VideoGenerateRequest(scene_id=scene.id, model_config_id=config.id,
        generate_audio=False, reference_media=[VideoReferenceMedia(type='image',url=sheet,mention_url=identity)]))
    parts=payloads[0]['content']
    assert [p['image_url']['url'] for p in parts if p['type']=='image_url'] == inputs
    assert expected in parts[0]['text'] and identity not in parts[0]['text']


@pytest.mark.asyncio
@pytest.mark.parametrize("model,protocol,tag", [("seedance_2_5","volcengine_ark","@图片2"), ("minimax_h3","minimax","<Picture 2>")])
async def test_blocking_map_sent_as_image_with_its_actual_number(monkeypatch, tmp_path, model, protocol, tag):
    import base64
    import hashlib
    import httpx
    import json
    from config import settings

    monkeypatch.setattr(settings, "MEDIA_PATH", str(tmp_path))
    svg = b'<svg xmlns="http://www.w3.org/2000/svg" width="736" height="420"><rect width="736" height="420" fill="white"/><circle cx="70" cy="49" r="6"/></svg>'
    file = tmp_path / "work-packages" / (hashlib.sha256(svg).hexdigest() + ".svg")
    file.parent.mkdir()
    file.write_bytes(svg)
    scene, config = await _create_scene_with_config(prompt="门前递窝头", video_model_type=model, api_protocol=protocol)
    scene.metadata = {"video_prompt_model": model, "imported_media":[{"role":"blocking","url":"/media/work-packages/" + file.name}]}
    await scene.save()
    image = "https://cdn.example.com/hero.png"
    monkeypatch.setattr("controllers.video.resolve_assets", AsyncMock(return_value=[{"name":"徐长寿","images":[image],"description":"放牛娃"}]))
    bodies = []
    real = httpx.AsyncClient
    def reply(request):
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json={"id":"mock", "task_id":"mock"})
    monkeypatch.setattr(httpx, "AsyncClient", lambda *a,**kw: real(*a, **kw, transport=httpx.MockTransport(reply)))
    await video_controller._submit_generation(VideoGenerateRequest(scene_id=scene.id, model_config_id=config.id, generate_audio=False))
    parts = bodies[0]["content"]
    images = [p["image_url"]["url"] for p in parts if p["type"]=="image_url"]
    assert len(images) == 2 and images[0] == image
    assert images[1].startswith("data:image/png;base64,") and base64.b64decode(images[1].split(",")[1]).startswith(b"\x89PNG\r\n\x1a\n")
    assert tag in parts[0]["text"] and ("机位" in parts[0]["text"] or "camera" in parts[0]["text"])


@pytest.mark.asyncio
@pytest.mark.parametrize('imported_kind', ['missing', 'invalid_svg', 'invalid_png'])
@pytest.mark.parametrize('with_drawable_plan', [False, True])
async def test_video_falls_back_when_an_imported_blocking_image_cannot_be_used(
    monkeypatch, tmp_path, imported_kind, with_drawable_plan,
):
    import json
    import httpx
    from config import settings
    from prompts.storyboard_sheet_binding import bind_blocking, blocking_rules
    from services.storyboard.blocking_reference import BLOCKING_ID

    monkeypatch.setattr(settings, 'MEDIA_PATH', str(tmp_path))
    ext = 'svg' if imported_kind == 'invalid_svg' else 'png'
    source = '/media/work-packages/' + 'b' * 64 + '.' + ext
    if imported_kind != 'missing':
        imported = tmp_path / source.removeprefix('/media/')
        imported.parent.mkdir()
        imported.write_bytes(b'not an image')

    marker = reference_mention_syntax('image', BLOCKING_ID)
    rule = blocking_rules('zh')['general']
    prompt = bind_blocking('门前递窝头', rule, marker)
    scene, config = await _create_scene_with_config(prompt=prompt)
    scene.metadata = {'imported_media': [{'role': 'blocking', 'url': source}]}
    scene.prompt_params = {'blocking_map': {
        'orientation': '俯视', 'assets': [{'name': '门', 'x': 40, 'y': 50}] if with_drawable_plan else 7,
        'cameras': [{'x': 10, 'y': 90, 'target': '门'}],
    }}
    await scene.save()

    bodies = []
    real_client = httpx.AsyncClient

    def upstream(request):
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json={'id': 'accepted'})

    monkeypatch.setattr(httpx, 'AsyncClient', lambda **kw: real_client(
        **kw, transport=httpx.MockTransport(upstream)))
    await video_controller._submit_generation(VideoGenerateRequest(
        scene_id=scene.id, model_config_id=config.id, generate_audio=False,
        reference_media=[VideoReferenceMedia(type='image', url=source, mention_url=BLOCKING_ID)],
    ))
    parts = bodies[0]['content']
    images = [part['image_url']['url'] for part in parts if part['type'] == 'image_url']
    if with_drawable_plan:
        assert len(images) == 1 and images[0].startswith('data:image/png;base64,')
        assert '机位' in parts[0]['text']
    else:
        assert not images
        assert '机位' not in parts[0]['text']
    assert '门前递窝头' in parts[0]['text']
    assert marker not in parts[0]['text'] and source not in parts[0]['text']
    await scene.refresh_from_db()
    assert scene.prompt == prompt


@pytest.mark.asyncio
@pytest.mark.parametrize(('model', 'protocol', 'expected_tag'), [
    ('seedance_2_5', 'volcengine_ark', '@音频2'),
    ('minimax_h3', 'minimax', '<Audio 2>'),
])
async def test_uploaded_reference_audio_combines_with_character_voice_in_wire_order(
    monkeypatch, model, protocol, expected_tag,
):
    import json
    import httpx
    from services.video.voice_references import ResolvedVoiceReference

    bgm_url = 'https://cdn.example.com/bgm.mp3'
    voice_url = 'https://cdn.example.com/hero-voice.mp3'
    marker = reference_mention_syntax('audio', bgm_url)
    scene, config = await _create_scene_with_config(
        prompt=f'主角开口说话，背景音乐跟随 {marker} 渐强。',
        video_model_type=model,
        api_protocol=protocol,
        base_url='https://example.com',
    )
    monkeypatch.setattr(
        'controllers.video.resolve_voice_references',
        AsyncMock(return_value=[
            ResolvedVoiceReference(
                reference_id=11,
                nickname='男主音色',
                kind='character',
                subjects=('主角',),
                url=voice_url,
                source='system',
                duration=4.0,
            ),
        ]),
    )
    bodies = []
    real_client = httpx.AsyncClient

    def upstream(request):
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json={'id': 'accepted', 'task_id': 'accepted'})

    monkeypatch.setattr(httpx, 'AsyncClient', lambda *a, **kw: real_client(*a, **kw, transport=httpx.MockTransport(upstream)))
    await video_controller._submit_generation(VideoGenerateRequest(
        scene_id=scene.id,
        model_config_id=config.id,
        generate_audio=True,
        reference_media=[
            VideoReferenceMedia(type='audio', url=bgm_url, name='音频2', mention_name='音频2', duration=6.0),
            VideoReferenceMedia(type='audio', url='https://cdn.example.com/unused.mp3', name='未引用', duration=5.0),
        ],
    ))
    parts = bodies[0]['content']
    audios = [part['audio_url']['url'] for part in parts if part['type'] == 'audio_url']
    assert audios == [voice_url, bgm_url]
    assert expected_tag in parts[0]['text']
    assert bgm_url not in parts[0]['text']
