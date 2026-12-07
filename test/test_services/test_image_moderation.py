"""内容审核拦截要变成用户能照着改的中文提示，而不是英文原文。"""

import httpx
import pytest

from services.image_generation.gateway import ImageGenerationError, generate_images
from services.image_generation.moderation import explanation, is_rejection, matched_terms

# 线上两条真实报文
GUARDRAIL_EN = ("We’re so sorry, but the image we created may violate our guardrails around violence. "
                "If you think we got it wrong, please retry or edit your prompt.")
POLICY_ZH = "非常抱歉，该提示可能违反了我们的内容政策。如果你认为此判断有误，请重试或修改提示语。"

PROMPT = ("十七岁徽州少年，靛青粗布交领短褐。额角破皮渗血，左颊一道浅浅血痕，"
          "嘴角有干涸血渍，右手抹血、左手指向供桌。靛青粗布交领短褐，衣襟沾灰。"
          "血脉与血统的说法不在此列。")


@pytest.mark.parametrize("provider_error", [GUARDRAIL_EN, POLICY_ZH])
def test_guardrail_reply_is_recognized_as_a_content_rejection(provider_error):
    assert is_rejection(provider_error)


@pytest.mark.parametrize("provider_error", [
    "账户余额不足，请充值后再试（Arrearage）",
    "本次参考素材总计 54.3 MB，最多 50 MB。",
    "model_not_found",
])
def test_technical_faults_are_not_reported_as_moderation(provider_error):
    assert not is_rejection(provider_error)


def test_matched_terms_point_at_the_words_to_rewrite():
    terms = matched_terms(PROMPT)
    assert {"渗血", "血痕", "血渍", "抹血"} <= set(terms)
    # 血统、血脉不是敏感写法，不能被误报
    assert "血" not in terms and "血脉" not in terms and "血统" not in terms


def test_explanation_names_the_terms_and_says_retrying_is_useless():
    message = explanation(GUARDRAIL_EN, PROMPT)
    assert "生图被内容审核拦截" in message
    assert "模型生成的画面被判为含暴力内容" in message
    for term in ("渗血", "血痕", "血渍", "抹血"):
        assert term in message
    assert "直接重试仍会被拦" in message
    assert GUARDRAIL_EN[:40] in message


def test_explanation_falls_back_to_reference_images_without_matching_terms():
    message = explanation(POLICY_ZH, "一位明代书生站在祠堂前，神情克制。")
    assert "提示词未通过内容审核" in message
    assert "参考图" in message


@pytest.mark.asyncio
async def test_gateway_replaces_guardrail_400_with_actionable_chinese(monkeypatch):
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"error": {"message": GUARDRAIL_EN, "type": "invalid_request_error"}})

    real_client = httpx.AsyncClient
    monkeypatch.setattr("services.image_generation.gateway.httpx.AsyncClient",
        lambda **kwargs: real_client(**kwargs, transport=httpx.MockTransport(handler)))

    with pytest.raises(ImageGenerationError) as error:
        await generate_images(base_url="https://img.example.com/v1", api_key="secret",
                              model="gpt-image-2.6-1k", prompt=PROMPT)
    message = str(error.value)
    assert "生图被内容审核拦截" in message
    assert all(term in message for term in ("渗血", "血痕", "血渍", "抹血"))
    assert "HTTP 400" in message


@pytest.mark.asyncio
async def test_gateway_keeps_plain_provider_detail_for_other_4xx(monkeypatch):
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, json={"error": {"message": "模型并发已满，请稍后重试", "code": "rate_limit_exceeded"}})

    real_client = httpx.AsyncClient
    monkeypatch.setattr("services.image_generation.gateway.httpx.AsyncClient",
        lambda **kwargs: real_client(**kwargs, transport=httpx.MockTransport(handler)))

    with pytest.raises(ImageGenerationError) as error:
        await generate_images(base_url="https://img.example.com/v1", api_key="secret",
                              model="gpt-image-2.6-1k", prompt="一位明代书生站在祠堂前。")
    assert str(error.value).startswith("生图供应商请求失败：模型并发已满")
