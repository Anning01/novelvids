import base64
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from config import settings
from models.asset import Asset
from models.chapter import Chapter
from models.config import AiModelConfig
from models.novel import Novel
from models.scene import Scene
from services.image_generation.gateway import ImageGenerationError
from services.image_generation.reference_diagnostics import (
    ReferenceImageDescriptor,
    format_reference_image_error,
)
from services.storyboard.sheets import execute_sheet, scene_fingerprint
from utils.enums import AssetTypeEnum


def test_format_reference_image_error_identifies_oversized_asset_and_excess(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "MEDIA_PATH", str(tmp_path))
    assets_dir = tmp_path / "assets"
    assets_dir.mkdir(parents=True)
    ok_file = assets_dir / "char.png"
    ok_file.write_bytes(b"\x89PNG" + b"\x00" * (6 * 1024 * 1024))
    big_file = assets_dir / "scene.png"
    big_file.write_bytes(b"\x89PNG" + b"\x00" * (int(8.91 * 1024 * 1024) - 4))

    descriptors = [
        ReferenceImageDescriptor(category="出镜角色", name="苏玄", source="/media/assets/char.png"),
        ReferenceImageDescriptor(category="场景", name="杂役峰山脚夜景", source="/media/assets/scene.png"),
    ]
    raw = "单张参考图不能超过 8 MB。\n\nerror_code=image_generation_failed\nrequest_id=req-1\nHTTP 502"
    formatted = format_reference_image_error(raw, descriptors)
    assert formatted is not None
    assert "场景「杂役峰山脚夜景」" in formatted
    assert "8.91 MB" in formatted
    assert "超出 0.91 MB" in formatted
    assert "苏玄" not in formatted
    assert "error_code=" not in formatted
    assert "HTTP 502" not in formatted


def test_format_reference_image_error_handles_data_uri_and_count_limit():
    big_b64 = "data:image/png;base64," + base64.b64encode(b"x" * (9 * 1024 * 1024)).decode("ascii")
    descriptors = [
        ReferenceImageDescriptor(category="道具", name="青铜古剑", source=big_b64),
    ]
    formatted = format_reference_image_error("单张参考图不能超过 8 MB。", descriptors)
    assert formatted is not None
    assert "道具「青铜古剑」" in formatted
    assert "9.00 MB" in formatted
    assert "超出 1.00 MB" in formatted

    many = [
        ReferenceImageDescriptor(category="出镜角色", name=f"角色{i}", source=f"https://cdn.example/{i}.png")
        for i in range(1, 7)
    ]
    count_msg = format_reference_image_error("参考图需为 1 至 4 张有效图片。 error_code=image_generation_failed", many)
    assert count_msg is not None
    assert "当前携带 6 张参考图" in count_msg
    assert "单次 4 张上限（多出 2 张）" in count_msg
    assert "出镜角色「角色1」" in count_msg
    assert "error_code=" not in count_msg


@pytest.mark.asyncio
async def test_execute_sheet_rewrites_size_error_with_specific_asset_info(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "MEDIA_PATH", str(tmp_path))
    monkeypatch.setattr("config.settings.AUTH_ENABLED", False)
    assets_dir = tmp_path / "assets"
    assets_dir.mkdir(parents=True)
    (assets_dir / "hero.png").write_bytes(b"\x89PNG" + b"\x00" * (5 * 1024 * 1024))
    (assets_dir / "night.png").write_bytes(b"\x89PNG" + b"\x00" * (int(8.91 * 1024 * 1024) - 4))

    config = await AiModelConfig.create(
        name="gpt-image-2.6-sunburst",
        model="gpt-image-2.6-sunburst",
        task_type=2,
        is_active=True,
        image_model_type="gpt_image_2_6_sunburst",
        api_protocol="openai_compatible",
        api_key="test-key",
        base_url="https://api.example/v1",
    )
    novel = await Novel.create(name="测试项目", storyboard_enabled=True, aspect_ratio="16:9")
    chapter = await Chapter.create(novel=novel, number=1, name="第1章", content="正文")
    scene = await Scene.create(chapter=chapter, sequence=1, description="夜色", prompt="分镜描述")
    person = await Asset.create(
        novel=novel,
        asset_type=AssetTypeEnum.person.value,
        canonical_name="苏玄",
        main_image="/media/assets/hero.png",
    )
    location = await Asset.create(
        novel=novel,
        asset_type=AssetTypeEnum.scene.value,
        canonical_name="杂役峰山脚夜景",
        main_image="/media/assets/night.png",
    )
    await scene.assets.add(person, location)

    monkeypatch.setattr(
        "services.reference.generator.generate_for_sora_consistency",
        AsyncMock(side_effect=ImageGenerationError("单张参考图不能超过 8 MB。 error_code=image_generation_failed HTTP 502")),
    )

    with pytest.raises(ImageGenerationError) as exc_info:
        await execute_sheet({
            "task_id": "task-1",
            "scene_id": scene.id,
            "novel_id": novel.id,
            "model_config_id": config.id,
            "clarity": "1K",
            "aspect_ratio": "16:9",
            "sheet": {"image_prompt": "线稿分镜"},
            "scene_fingerprint": scene_fingerprint(scene),
        })

    message = str(exc_info.value)
    assert "场景「杂役峰山脚夜景」" in message
    assert "8.91 MB" in message
    assert "超出 0.91 MB" in message
    assert "error_code=" not in message
