from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from services.reference.generator import generate_for_sora_consistency


@pytest.mark.asyncio
async def test_generation_count_runs_supported_single_image_requests_and_collects_all_results():
    generated = AsyncMock(side_effect=[
        [SimpleNamespace(url="https://cdn.example.com/1.png")],
        [SimpleNamespace(url="https://cdn.example.com/2.png")],
        [SimpleNamespace(url="https://cdn.example.com/3.png")],
        [SimpleNamespace(url="https://cdn.example.com/4.png")],
    ])
    stored_prompt = "用户保存的山间古寺场景 Prompt"
    with patch("services.reference.generator.generate_images", new=generated):
        result = await generate_for_sora_consistency(
            {
                "type": "scene",
                "base_traits": stored_prompt,
                "description": "不应发送的剧情描述",
            },
            base_url="https://image.example.com/v1",
            api_key="secret",
            model="configured-model",
            count=4,
            output_format="jpeg",
        )

    assert [image.url for image in result] == [
        "https://cdn.example.com/1.png",
        "https://cdn.example.com/2.png",
        "https://cdn.example.com/3.png",
        "https://cdn.example.com/4.png",
    ]
    assert generated.await_count == 4
    assert all(
        call.kwargs["prompt"] == stored_prompt
        for call in generated.await_args_list
    )
    assert all(call.kwargs["count"] == 1 for call in generated.await_args_list)
    assert all(call.kwargs["output_format"] == "jpeg" for call in generated.await_args_list)


@pytest.mark.asyncio
async def test_generation_forwards_image_inputs_to_the_configured_protocol():
    generated = AsyncMock(return_value=[SimpleNamespace(url="https://cdn.example.com/result.png")])
    references = ["data:image/png;base64,aW1hZ2U="]

    with patch("services.reference.generator.generate_images", new=generated):
        await generate_for_sora_consistency(
            {"type": "person", "base_traits": "保持参考人物一致并生成角色设定图"},
            base_url="https://ark.example.com/api/v3",
            api_key="secret",
            api_protocol="volcengine_ark",
            model="doubao-seedream-5-0-lite",
            reference_images=references,
        )

    assert generated.await_args.kwargs["extra_body"] == {"image": references}


@pytest.mark.parametrize("language, expected", [("zh", "参考图 2 的衣服和参考图 1 的脸"),
                                                ("en", "reference image 2 的衣服和reference image 1 的脸")])
async def test_reference_mentions_follow_submitted_image_order(language, expected):
    from prompts.image_references import render_image_reference_mentions

    prompt = "@{参考图2} 的衣服和@{参考图1} 的脸"
    assert render_image_reference_mentions(prompt, 2, language) == expected
    references = ["https://example.com/face.png", "https://example.com/clothes.png"]
    generated = AsyncMock(return_value=[])
    with patch("services.reference.generator.generate_images", generated):
        await generate_for_sora_consistency({"base_traits":prompt}, base_url="https://example.com/v1", api_key="test",
            reference_images=references, prompt_language=language)
    assert generated.await_args.kwargs["prompt"] == expected
    assert generated.await_args.kwargs["extra_body"]["image"] == references


async def test_removed_reference_is_rejected_before_calling_image_provider():
    generated = AsyncMock()
    with patch("services.reference.generator.generate_images", generated):
        with pytest.raises(ValueError, match="参考图片已移除"):
            await generate_for_sora_consistency({"base_traits":"参考 @{参考图2}"}, base_url="https://example.com/v1",
                api_key="test", reference_images=["https://example.com/one.png"])
    generated.assert_not_awaited()


@pytest.mark.asyncio
async def test_wysiwyg_explicit_mention_and_omitted_flag_prevent_secret_append():
    generated = AsyncMock(return_value=[])
    bindings = [{"asset_id": 1, "variant_id": None, "image_number": 1, "name": "薯根"}]
    with patch("services.reference.generator.generate_images", generated):
        await generate_for_sora_consistency(
            {
                "type": "item",
                "base_traits": "两块刚掰开的薯根。\n\n道具一致性参考：@{参考图1}：薯根。",
                "image_reference_bindings": bindings,
            },
            base_url="https://example.com/v1",
            api_key="test",
            reference_images=["/media/root.png"],
            prompt_language="zh",
        )
        assert generated.await_args.kwargs["prompt"] == "两块刚掰开的薯根。\n\n道具一致性参考：参考图 1：薯根。"

        await generate_for_sora_consistency(
            {
                "type": "item",
                "base_traits": "完全自定义的道具提示词",
                "metadata": {"identity_reference_omitted": True},
                "image_reference_bindings": bindings,
            },
            base_url="https://example.com/v1",
            api_key="test",
            reference_images=["/media/root.png"],
            prompt_language="zh",
        )
        assert generated.await_args.kwargs["prompt"] == "完全自定义的道具提示词"

        await generate_for_sora_consistency(
            {
                "type": "item",
                "base_traits": "未打开编辑器直接批量生成的道具",
                "image_reference_bindings": bindings,
            },
            base_url="https://example.com/v1",
            api_key="test",
            reference_images=["/media/root.png"],
            prompt_language="zh",
        )
        sent = generated.await_args.kwargs["prompt"]
        assert "道具一致性参考：参考图 1：薯根" in sent
        assert "年龄" not in sent and "装束" not in sent


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("asset_type", "name", "change_reason", "expected_prefix", "expected_discard"),
    [
        (
            "person",
            "余白",
            "回忆中的十四岁少年，年龄体态与装束与成年逃荒期明显不同",
            "资产一致性参考：参考图 1：余白",
            "彻底废弃参考图原有的年龄感、身高头身比、体态、旧发型轮廓与旧装束",
        ),
        (
            "scene",
            "破败山神庙",
            "右侧屋顶梁柱被剑气劈塌、神像拦腰断成两截",
            "场景一致性参考：参考图 1：破败山神庙",
            "严禁照搬参考图原有的完整地形、建筑、陈设轮廓或旧光影状态",
        ),
        (
            "item",
            "薯根",
            "半块薯根掰成一大一小两块并露出浅米黄新断面",
            "道具一致性参考：参考图 1：薯根",
            "严禁照搬参考图原有的完整几何轮廓、数量或摆放做局部修补",
        ),
    ],
)
async def test_variant_reference_directive_prepends_with_change_reason_and_redraw_instruction(
    asset_type, name, change_reason, expected_prefix, expected_discard
):
    generated = AsyncMock(return_value=[])
    bindings = [{"asset_id": 1, "variant_id": None, "image_number": 1, "name": name}]
    body = "目标形态完整设定正文"
    with patch("services.reference.generator.generate_images", generated):
        await generate_for_sora_consistency(
            {
                "type": asset_type,
                "base_traits": body,
                "metadata": {"change_reason": change_reason},
                "image_reference_bindings": bindings,
            },
            base_url="https://example.com/v1",
            api_key="test",
            reference_images=["/media/base.png"],
            prompt_language="zh",
        )
    sent = generated.await_args.kwargs["prompt"]
    assert sent.startswith(expected_prefix)
    assert f"本次形态变化：{change_reason}。" in sent
    assert expected_discard in sent
    assert "未要求改变的特征保持一致" not in sent
    assert sent.endswith(body)
