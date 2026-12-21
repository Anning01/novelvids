import pytest
from fastapi import HTTPException

from services.video.capabilities import capabilities_for
from schemas.video import VideoReferenceMedia
from services.video.reference_media import (
    _validate_probe,
    reference_mention_syntax,
    render_reference_mentions,
    select_referenced_media,
)


def test_只选择提示词显式引用的上传素材():
    image = VideoReferenceMedia(type="image", url="/media/video-references/look 1.png", name="造型图")
    video = VideoReferenceMedia(type="video", url="/media/video-references/motion.mp4", name="动作.mp4")
    prompt = f"使用 {reference_mention_syntax('video', video.url)} 的动作"

    assert select_referenced_media(prompt, [image, video]) == [video]
    assert render_reference_mentions(prompt, [video]) == "使用 【参考视频：动作.mp4】 的动作"


def test_已删除素材遗留的内部标记不会进入供应商提示词():
    stale = reference_mention_syntax("image", "/media/video-references/deleted.png")

    assert render_reference_mentions(f"画面参考 {stale}", []) == "画面参考 "


def test_签名展示地址通过稳定地址匹配_prompt_引用():
    image = VideoReferenceMedia(
        type="image",
        url="https://oss.example.com/last.png?signature=renewed",
        mention_url="uploads/1/last.png",
        name="上一镜头尾帧.png",
    )
    mention = reference_mention_syntax("image", image.mention_url)
    prompt = f"{mention} 作为本镜头首帧"

    assert select_referenced_media(prompt, [image]) == [image]
    assert render_reference_mentions(prompt, [image]) == (
        "【参考图片：上一镜头尾帧.png】 作为本镜头首帧"
    )


def _video_probe(*, duration: float = 10, fps: str = "30/1", codec: str = "h264", audio: str = "aac"):
    return {
        "format": {"duration": str(duration), "format_name": "mov,mp4,m4a,3gp,3g2,mj2"},
        "streams": [
            {
                "codec_type": "video",
                "codec_name": codec,
                "width": 1280,
                "height": 720,
                "avg_frame_rate": fps,
            },
            {"codec_type": "audio", "codec_name": audio},
        ],
    }


def test_reference_video_probe_enforces_seedance_media_contract():
    metadata = _validate_probe("video", _video_probe(), 20 * 1024 * 1024, capabilities_for("seedance_2"))

    assert metadata == {
        "width": 1280,
        "height": 720,
        "duration": 10.0,
        "fps": 30.0,
        "codec": "h264",
    }


@pytest.mark.parametrize(
    ("probe", "message"),
    [
        (_video_probe(duration=16), "2-15 秒"),
        (_video_probe(fps="23/1"), "24-60 FPS"),
        (_video_probe(codec="vp9"), "H.264/AVC"),
        (_video_probe(audio="opus"), "AAC 或 MP3"),
    ],
)
def test_reference_video_probe_rejects_invalid_media(probe, message):
    with pytest.raises(HTTPException, match=message):
        _validate_probe("video", probe, 1024, capabilities_for("seedance_2"))


def test_seedance_2_5_accepts_longer_reference_video_than_2_0():
    metadata = _validate_probe("video", _video_probe(duration=25), 1024, capabilities_for("seedance_2_5"))
    assert metadata["duration"] == 25


def test_wan3_uses_different_side_limits_for_images_and_videos():
    image_probe = _video_probe(duration=1)
    image_probe["streams"][0].update(width=5000, height=1000)
    assert _validate_probe("image", image_probe, 1024, capabilities_for("wan_3"))["width"] == 5000

    video_probe = _video_probe(duration=1)
    video_probe["streams"][0].update(width=5000, height=1000)
    with pytest.raises(HTTPException, match="240-4096px"):
        _validate_probe("video", video_probe, 1024, capabilities_for("wan_3"))


def test_sequential_mention_name_and_bracket_sanitization_preserve_video_reference_mapping():
    from prompts.image_references import render_image_reference_mentions
    from services.video.content import prepare_video_content, render_reference_prompt
    from services.video.reference_media import validate_reference_metadata

    video = VideoReferenceMedia(
        type="video",
        url="/media/video-references/action.mp4",
        name="【原片】微信视频_2026.mp4",
        mention_name="视频1",
        duration=4.5,
    )
    prompt = f"动作与镜头节奏参考 {reference_mention_syntax('video', video.url)}"
    rendered = render_reference_mentions(prompt, [video])
    assert rendered == "动作与镜头节奏参考 【参考视频：视频1】"
    prepared = prepare_video_content(
        prompt=rendered,
        subjects=None,
        generation_mode="reference",
        max_reference_images=9,
        reference_videos=[video.url],
    )
    assert render_reference_prompt(prepared, [], [video.url], ["视频1"]) == "动作与镜头节奏参考 @video1"

    validated = validate_reference_metadata(
        "video",
        width=1280,
        height=720,
        size_bytes=5 * 1024 * 1024,
        duration=4.5,
        capabilities=capabilities_for("seedance_2"),
    )
    assert validated == {"width": 1280, "height": 720, "duration": 4.5}

    assert render_image_reference_mentions("结合 @{图片1} 与 @{参考图2}", 2, "zh") == "结合 参考图 1 与 参考图 2"
    assert render_image_reference_mentions("Combine @{图片1} and @{参考图2}", 2, "en") == "Combine reference image 1 and reference image 2"


def test_video_generate_request_accepts_previous_scene_last_frame_source_fields():
    from pydantic import ValidationError
    from schemas.video import VideoGenerateRequest

    req = VideoGenerateRequest(
        scene_id=3,
        model_config_id=12,
        reference_media=[
            {
                "type": "image",
                "url": "/media/videos/last_frame_2.png",
                "mention_url": "/media/videos/last_frame_2.png",
                "name": "分镜2生成尾帧.png",
                "content_type": "image/png",
                "source": "previous_scene_last_frame",
                "source_scene_id": 2,
                "source_video_id": 99,
            }
        ],
    )
    assert req.reference_media[0].source == "previous_scene_last_frame"
    assert req.reference_media[0].source_scene_id == 2
    assert req.reference_media[0].source_video_id == 99

    with pytest.raises(ValidationError):
        VideoGenerateRequest(
            scene_id=3,
            model_config_id=12,
            reference_media=[
                {
                    "type": "image",
                    "url": "/media/videos/last_frame_2.png",
                    "unexpected_field": "boom",
                }
            ],
        )


def test_reference_audio_probe_metadata_and_prompt_mentions():
    from dataclasses import replace
    from services.video.content import prepare_video_content, render_reference_prompt
    from services.video.reference_media import media_kind_for_extension, validate_reference_metadata

    caps = capabilities_for("seedance_2")
    assert media_kind_for_extension("bgm.mp3", caps) == "audio"
    assert media_kind_for_extension("voice.WAV", caps) == "audio"

    no_audio_caps = replace(caps, max_reference_audios=0)
    with pytest.raises(HTTPException, match="不支持参考音频"):
        media_kind_for_extension("bgm.mp3", no_audio_caps)

    audio_probe = {
        "format": {"duration": "6.4", "format_name": "mp3"},
        "streams": [{"codec_type": "audio", "codec_name": "mp3"}],
    }
    assert _validate_probe("audio", audio_probe, 2 * 1024 * 1024, caps) == {
        "duration": 6.4,
        "codec": "mp3",
    }
    with pytest.raises(HTTPException, match="15MB"):
        _validate_probe("audio", audio_probe, 16 * 1024 * 1024, caps)
    with pytest.raises(HTTPException, match="2-15 秒"):
        _validate_probe("audio", {**audio_probe, "format": {"duration": "1.2"}}, 1024, caps)
    with pytest.raises(HTTPException, match="音频流"):
        _validate_probe("audio", {"format": {"duration": "5.0"}, "streams": []}, 1024, caps)

    assert validate_reference_metadata(
        "audio",
        size_bytes=1024 * 1024,
        duration=5.25,
        capabilities=caps,
    ) == {"duration": 5.25}

    audio1 = VideoReferenceMedia(
        type="audio",
        url="/media/video-references/unused.mp3",
        name="音频1",
        mention_name="音频1",
        duration=4.0,
    )
    audio2 = VideoReferenceMedia(
        type="audio",
        url="/media/video-references/theme.wav",
        name="音频2",
        mention_name="音频2",
        duration=6.5,
    )
    syntax_prompt = f"背景节奏跟随 {reference_mention_syntax('audio', audio2.url)} 推进"
    assert select_referenced_media(syntax_prompt, [audio1, audio2]) == [audio2]
    rendered = render_reference_mentions(
        syntax_prompt,
        [audio2],
        audio_indices={audio2.url: 2},
        audio_format="@音频{}",
    )
    assert rendered == "背景节奏跟随 @音频2 推进"

    # Hand-typed @音频2 on canvas/home also binds cleanly without matching @音频20
    typed_prompt = "按 @音频2 的鼓点剪辑，忽略 @音频20"
    assert select_referenced_media(typed_prompt, [audio1, audio2]) == [audio2]
    h3_rendered = render_reference_mentions(
        typed_prompt,
        [audio2],
        audio_indices={audio2.url: 1},
        audio_format="<Audio {}>",
    )
    assert h3_rendered == "按 <Audio 1> 的鼓点剪辑，忽略 @音频20"
    prepared = prepare_video_content(
        prompt=h3_rendered,
        subjects=None,
        generation_mode="reference",
        max_reference_images=9,
        reference_audios=[audio2.url],
    )
    assert render_reference_prompt(prepared, [], [], []) == "按 @audio1 的鼓点剪辑，忽略 @audio20"
