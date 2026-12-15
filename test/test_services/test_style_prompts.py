"""视觉风格提示词注册表、基准示例图片与团队自定义风格链路测试。"""

import json
from pathlib import Path

import pytest
from httpx import AsyncClient

from controllers.video import _compose_video_prompt
from prompts.styles import (
    AUTO_STYLE_KEY,
    AUTO_STYLE_LABEL,
    STYLE_CATEGORIES,
    STYLE_KEYS,
    STYLE_PROMPTS,
    get_style,
    image_project_style_suffix,
    image_style_suffix,
    list_remake_styles,
    list_styles,
    video_project_style_suffix,
    video_style_suffix,
)
from services.schema_compat import ensure_custom_visual_style_schema
from services.visual_styles import visual_style_service

ROOT = Path(__file__).resolve().parents[2]

EXPECTED_KEYS = {
    # 真人 (11)
    "realistic-general",
    "realistic-urban",
    "realistic-cinematic",
    "realistic-ancient-elegant",
    "realistic-ancient-romance",
    "realistic-palace-intrigue",
    "realistic-suspense-cool",
    "realistic-kdrama-urban",
    "realistic-american",
    "realistic-retro-hollywood",
    "realistic-90s-rural",
    # 3D (6)
    "chinese-3d",
    "xianxia-3d",
    "urban-3d",
    "cg",
    "cartoon-3d",
    "cyberpunk-cg",
    # 2D (6)
    "anime-japanese",
    "manhwa-urban",
    "manhwa-2d",
    "otome-2d",
    "chinese-animation-2d",
    "gongbi",
}


def test_registry_covers_all_builtin_styles_and_categories():
    assert set(STYLE_KEYS) == EXPECTED_KEYS
    assert set(STYLE_PROMPTS) == EXPECTED_KEYS
    styles = list_styles()
    assert {item["key"] for item in styles} == EXPECTED_KEYS
    by_cat = {cat: [s for s in styles if s["category"] == cat] for cat in STYLE_CATEGORIES}
    assert len(by_cat["realistic"]) == 11
    assert len(by_cat["3d"]) == 6
    assert len(by_cat["2d"]) == 6


@pytest.mark.parametrize("key", sorted(EXPECTED_KEYS))
def test_each_style_has_prompts_and_committed_benchmark_webp_images(key):
    style = get_style(key)
    assert style is not None
    assert style.label.strip()
    assert style.category in STYLE_CATEGORIES
    assert len(style.image_prompt) >= 20
    assert len(style.video_prompt) >= 20
    assert style.image_prompt != style.video_prompt

    for slot in ("char", "scene", "prop"):
        img_path = ROOT / "web" / "public" / "style-library" / key / f"{slot}.webp"
        assert img_path.is_file(), f"缺少基准示例图：{img_path}"
        assert img_path.stat().st_size > 1024, f"基准示例图文件异常过小：{img_path}"


def test_benchmark_seed_matches_builtin_styles():
    spec = json.loads((ROOT / "seeds" / "style_library_benchmarks.json").read_text(encoding="utf-8"))
    assert set(spec["styles"]) == EXPECTED_KEYS
    for key, slots in spec["styles"].items():
        assert set(slots) == {"char", "scene", "prop"}, key
        assert all(len(prompt.strip()) >= 15 for prompt in slots.values()), key


def test_suffixes_include_style_label():
    suffix = image_style_suffix("gongbi")
    assert "工笔画" in suffix
    suffix = video_style_suffix("gongbi")
    assert "工笔画" in suffix


def test_unknown_style_renders_empty():
    assert get_style("not-exist") is None
    assert image_style_suffix("not-exist") == ""
    assert video_style_suffix("not-exist") == ""
    assert image_style_suffix(None) == ""
    assert video_style_suffix(None) == ""


def test_custom_project_style_is_injected_without_a_registry_key():
    custom = "低饱和复古胶片，暖色高反差，保留细密颗粒"

    assert custom in image_project_style_suffix(None, custom)
    assert custom in video_project_style_suffix(None, custom)
    assert image_project_style_suffix("gongbi", None) == image_style_suffix("gongbi")
    assert video_project_style_suffix("gongbi", None) == video_style_suffix("gongbi")


def test_list_styles_shape():
    styles = list_styles()
    assert len(styles) == len(EXPECTED_KEYS)
    assert styles[0]["key"] == "realistic-general"
    assert styles[0]["label"] == "写实通用"
    assert styles[0]["category"] == "realistic"
    assert styles[0]["source"] == "system"
    assert styles[0]["thumbnail_url"] == "/style-library/realistic-general/char.webp"
    assert len(styles[0]["feature_image_urls"]) == 3
    required_fields = {
        "key",
        "label",
        "category",
        "source",
        "thumbnail_url",
        "feature_image_urls",
        "image_prompt_preview",
        "video_prompt_preview",
    }
    assert all(set(item) == required_fields for item in styles)


def test_remake_styles_prepend_ai_recognition_without_changing_builtin_registry():
    styles = list_remake_styles()

    assert len(styles) == len(EXPECTED_KEYS) + 1
    assert styles[0]["key"] == AUTO_STYLE_KEY
    assert styles[0]["label"] == AUTO_STYLE_LABEL
    assert styles[0]["category"] == "auto"
    assert styles[1:] == list_styles()


def test_video_prompt_composition_appends_style():
    prompt = _compose_video_prompt("女主回头，镜头缓慢推进", [], "anime-japanese")
    assert "女主回头" in prompt
    assert "2D日漫" in prompt

    unchanged = _compose_video_prompt("女主回头", [], None)
    assert unchanged == "女主回头"
    unknown = _compose_video_prompt("女主回头", [], "no-such-style")
    assert unknown == "女主回头"
    custom = _compose_video_prompt("女主回头", [], None, "低饱和复古胶片")
    assert "低饱和复古胶片" in custom


@pytest.mark.asyncio
async def test_reference_generator_injects_style_prompt(monkeypatch):
    """生图链路：style_prompt 追加进最终提示词。"""
    from services.reference import generator

    captured: dict = {}

    async def fake_generate_images(**kwargs):
        captured.update(kwargs)
        return []

    monkeypatch.setattr(generator, "generate_images", fake_generate_images)

    await generator.generate_for_sora_consistency(
        {"base_traits": "一位白发剑客，站姿"},
        base_url="https://x",
        api_key="k",
        model="m",
        style_prompt=image_style_suffix("xianxia-3d"),
    )
    assert "白发剑客" in captured["prompt"]
    assert "3D仙侠" in captured["prompt"]

    captured.clear()
    await generator.generate_for_sora_consistency(
        {"base_traits": "一位白发剑客，站姿"},
        base_url="https://x",
        api_key="k",
        model="m",
    )
    assert "画面风格遵循" not in captured["prompt"]


@pytest.mark.asyncio
async def test_custom_visual_style_schema_repeated_startup_is_idempotent(
    client: AsyncClient,
    editor_headers: dict[str, str],
):
    """重复执行数据库兼容初始化不应报错或破坏已有记录。"""
    await ensure_custom_visual_style_schema()
    await ensure_custom_visual_style_schema()
    response = await client.get("/api/config/visual-styles", headers=editor_headers)
    assert response.status_code == 200
    assert len(response.json()["data"]) >= len(EXPECTED_KEYS)


@pytest.mark.asyncio
async def test_visual_styles_endpoint_and_custom_style_lifecycle(
    client: AsyncClient,
    editor_headers: dict[str, str],
):
    """内置风格 + 团队自定义风格创建、编辑、绑定项目与删除快照保留全链路。"""
    from models.novel import Novel

    initial = await client.get("/api/config/visual-styles", headers=editor_headers)
    assert initial.status_code == 200, initial.text
    items = initial.json()["data"]
    assert len(items) == len(EXPECTED_KEYS)
    assert items[0]["key"] == "realistic-general"
    assert any(item["key"] == "gongbi" and item["category"] == "2d" for item in items)

    # 拒绝危险协议 URL
    bad_url = await client.post(
        "/api/config/visual-styles/custom",
        headers=editor_headers,
        json={
            "name": "危险链接风格",
            "image_prompt": "高反差黑白胶片质感",
            "cover_url": "javascript:alert(1)",
        },
    )
    assert bad_url.json()["code"] == 422

    # 1. 创建自定义风格
    created_resp = await client.post(
        "/api/config/visual-styles/custom",
        headers=editor_headers,
        json={
            "name": "暗黑水墨武侠",
            "image_prompt": "浓墨飞白与冷冽刀光，宣纸水墨粗粝留白，局部暗红点缀",
            "video_prompt": "武侠快切与水墨残影，衣袂凌厉摆动，镜头低机位推进",
            "feature_image_urls": ["/media/demo-char.webp", "https://cdn.example.com/demo-scene.webp"],
        },
    )
    assert created_resp.status_code == 200, created_resp.text
    custom_item = created_resp.json()["data"]
    custom_id = custom_item["id"]
    custom_key = custom_item["key"]
    assert custom_key == f"custom:{custom_id}"
    assert custom_item["category"] == "custom"
    assert custom_item["source"] == "custom"
    assert custom_item["thumbnail_url"] == "/media/demo-char.webp"

    # 同名冲突返回 409
    dup_resp = await client.post(
        "/api/config/visual-styles/custom",
        headers=editor_headers,
        json={"name": "暗黑水墨武侠", "image_prompt": "重复名称"},
    )
    assert dup_resp.json()["code"] == 409

    # 2. 创建项目绑定该自定义风格 key
    novel_resp = await client.post(
        "/api/novel",
        headers=editor_headers,
        json={"name": "自定义风格短剧", "author": "tester", "style_key": custom_key},
    )
    assert novel_resp.status_code == 200, novel_resp.text
    novel = await Novel.get(name="自定义风格短剧")
    assert novel.style_key == custom_key
    assert "浓墨飞白" in await visual_style_service.resolve_project_prompt(novel, kind="image")
    assert "水墨残影" in await visual_style_service.resolve_project_prompt(novel, kind="video")

    # 3. 更新自定义风格后项目自动读取最新提示词
    updated_resp = await client.put(
        f"/api/config/visual-styles/custom/{custom_id}",
        headers=editor_headers,
        json={
            "name": "暗黑水墨武侠·精修",
            "image_prompt": "精修苍劲焦墨线条与金箔微光，冷青留白",
            "video_prompt": "",
        },
    )
    assert updated_resp.status_code == 200, updated_resp.text
    assert updated_resp.json()["data"]["label"] == "暗黑水墨武侠·精修"
    assert "金箔微光" in await visual_style_service.resolve_project_prompt(novel, kind="image")
    assert "金箔微光" in await visual_style_service.resolve_project_prompt(novel, kind="video")

    # 4. 删除自定义风格时，已绑定项目自动快照为 custom_style_prompt，不丢失风格
    del_resp = await client.delete(
        f"/api/config/visual-styles/custom/{custom_id}",
        headers=editor_headers,
    )
    assert del_resp.status_code == 200, del_resp.text
    await novel.refresh_from_db()
    assert novel.style_key is None
    assert novel.custom_style_prompt is not None
    assert "金箔微光" in novel.custom_style_prompt


@pytest.mark.asyncio
async def test_novel_style_key_persisted(
    client: AsyncClient,
    editor_headers: dict[str, str],
):
    """创建项目时提交内置 style_key 并持久化。"""
    from models.novel import Novel

    response = await client.post(
        "/api/novel",
        headers=editor_headers,
        json={"name": "风格项目", "author": "x", "style_key": "chinese-3d"},
    )
    assert response.json()["code"] == 0, response.text
    novel = await Novel.get(name="风格项目")
    assert novel.style_key == "chinese-3d"
