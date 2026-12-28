from decimal import Decimal

import pytest

from services.billing.pricing import (
    compute_image_cost,
    compute_input_image_cost,
    compute_text_cost,
    compute_video_cost,
    normalize_token_usage,
)

TEXT_PRICING = {
    "type": "text",
    "currency": "CNY",
    "input_price_per_1m": 1.0,
    "output_price_per_1m": 2.0,
}
IMAGE_PRICING = {"type": "image", "currency": "CNY", "prices": {"1K": 0.10, "2K": 0.20}}
VIDEO_PRICING = {
    "type": "video",
    "currency": "CNY",
    "prices": {"480p": 46.0, "720p": 46.0, "1080p": 51.0, "4k": 26.0},
}


def test_normalize_token_usage_prompt_completion_keys():
    usage = {"prompt_tokens": 1500, "completion_tokens": 500, "total_tokens": 2000}
    assert normalize_token_usage(usage) == {"input_tokens": 1500, "output_tokens": 500}


def test_normalize_token_usage_new_keys_and_empty():
    assert normalize_token_usage({"input_tokens": 10, "output_tokens": 20}) == {
        "input_tokens": 10,
        "output_tokens": 20,
    }
    assert normalize_token_usage(None) == {"input_tokens": 0, "output_tokens": 0}
    assert normalize_token_usage({}) == {"input_tokens": 0, "output_tokens": 0}


def test_compute_text_cost_rounds_to_six_decimals():
    usage = {"prompt_tokens": 1500, "completion_tokens": 500}
    # 1500/1e6*1 + 500/1e6*2 = 0.0015 + 0.001 = 0.0025
    assert compute_text_cost(usage, TEXT_PRICING) == Decimal("0.002500")


def test_compute_text_cost_uses_optional_provider_reported_cache_price():
    pricing = {**TEXT_PRICING, "input_price_per_1m": 4.5, "cache_input_price_per_1m": 0.15,
               "output_price_per_1m": 13.5}
    usage = {"input_tokens": 3000, "output_tokens": 100, "calls": [
        {"usage": {"cache_read_tokens": 2400}}, {"usage": {"cache_read_tokens": 300}},
    ]}
    # 300 full-price input + 2700 cached input + 100 output tokens.
    assert compute_text_cost(usage, pricing) == Decimal("0.003105")


def test_compute_text_cost_never_bills_more_cached_tokens_than_total_input():
    pricing = {**TEXT_PRICING, "cache_input_price_per_1m": 0.1}
    usage = {"input_tokens": 10, "output_tokens": 0, "cache_read_tokens": 999}
    assert compute_text_cost(usage, pricing) == Decimal("0.000001")


def test_compute_text_cost_missing_pricing_is_zero():
    assert compute_text_cost({"prompt_tokens": 100}, None) == Decimal("0")
    assert compute_text_cost({}, {"type": "image", "prices": {}}) == Decimal("0")


@pytest.mark.parametrize('cache_price,expected', [(None, '0.560000'), (0, '0.160000'), (0.04, '0.168000')])
def test_cache_price_optional_or_free_and_multiplier_applies_to_all_tokens(cache_price, expected):
    pricing = {**TEXT_PRICING, 'input_price_per_1m': 2, 'output_price_per_1m': 8, 'discount': 2}
    if cache_price is not None:
        pricing['cache_input_price_per_1m'] = cache_price
    # 100K input (all cached), 10K output; missing cache price uses normal input price.
    assert compute_text_cost({'input_tokens': 100000, 'cache_read_tokens': 100000,
                              'output_tokens': 10000}, pricing) == Decimal(expected)


def test_compute_image_cost_multiplies_count_by_tier():
    assert compute_image_cost(3, "1K", IMAGE_PRICING) == Decimal("0.300000")
    assert compute_image_cost(1, "2K", IMAGE_PRICING) == Decimal("0.200000")


def test_compute_image_cost_missing_tier_is_zero():
    assert compute_image_cost(3, "4K", IMAGE_PRICING) == Decimal("0")
    assert compute_image_cost(3, "1K", None) == Decimal("0")


def test_compute_video_cost_token_based():
    # 720p: 21600 token/s × 5s = 108000 tokens；46 × 108000 / 1e6 = 4.968
    assert compute_video_cost(5.0, "720p", VIDEO_PRICING) == Decimal("4.968000")
    # 4k: 194400 token/s × 5s = 972000；26 × 972000 / 1e6 = 25.272
    assert compute_video_cost(5.0, "4k", VIDEO_PRICING) == Decimal("25.272000")


def test_compute_video_cost_missing_resolution_is_zero():
    assert compute_video_cost(5.0, "8k", VIDEO_PRICING) == Decimal("0")
    assert compute_video_cost(5.0, "720p", None) == Decimal("0")


def test_compute_input_image_cost_first_free_then_per_image():
    pricing = {
        "type": "image",
        "currency": "CNY",
        "prices": {"1K": 0.3},
        "input_image": {"first_free": 1, "price_per_image": 0.02},
    }
    assert compute_input_image_cost(0, pricing) == Decimal("0")
    assert compute_input_image_cost(1, pricing) == Decimal("0")
    assert compute_input_image_cost(2, pricing) == Decimal("0.020000")
    assert compute_input_image_cost(5, pricing) == Decimal("0.080000")


def test_compute_input_image_cost_missing_fee_is_zero():
    assert compute_input_image_cost(5, {"type": "image", "prices": {"1K": 0.3}}) == Decimal("0")
    assert compute_input_image_cost(5, None) == Decimal("0")


def test_compute_video_cost_uses_video_reference_prices():
    pricing = {
        "type": "video",
        "currency": "CNY",
        "prices": {"720p": 46.0},
        "video_reference_prices": {"720p": 28.0},
    }
    assert compute_video_cost(5.0, "720p", pricing, has_video_reference=False) == Decimal("4.968000")
    # 含视频 3 秒：28 × 21600 × (5+3) / 1e6 = 4.8384
    assert compute_video_cost(
        5.0, "720p", pricing, input_video_seconds=3.0, has_video_reference=True
    ) == Decimal("4.838400")


def test_compute_video_cost_video_reference_falls_back_to_prices():
    pricing = {"type": "video", "currency": "CNY", "prices": {"720p": 46.0}}
    assert compute_video_cost(5.0, "720p", pricing, has_video_reference=True) == Decimal("4.968000")


def test_compute_minimax_h3_cost_per_second_with_input_media():
    pricing = {
        "type": "video",
        "currency": "CNY",
        "billing_unit": "second",
        "prices": {"768P": 0.50, "2K": 0.80},
        "video_reference_prices": {"768P": 0.50, "2K": 0.80},
        "input_image": {"first_free": 5, "price_per_image": 0.20},
    }
    assert compute_video_cost(5, "768P", pricing) == Decimal("2.500000")
    assert compute_video_cost(
        5,
        "768P",
        pricing,
        input_video_seconds=3,
        has_video_reference=True,
        input_image_count=7,
    ) == Decimal("4.400000")
    assert compute_video_cost(5, "2K", pricing) == Decimal("4.000000")


def test_compute_cost_applies_discount():
    text_pricing = {
        "type": "text", "currency": "CNY",
        "input_price_per_1m": 1.0, "output_price_per_1m": 2.0, "discount": 0.9,
    }
    usage = {"prompt_tokens": 1500, "completion_tokens": 500}
    # 无折扣 0.0025；0.9 折 = 0.00225
    assert compute_text_cost(usage, text_pricing) == Decimal("0.002250")

    image_pricing = {"type": "image", "currency": "CNY", "prices": {"1K": 0.30}, "discount": 0.9}
    assert compute_image_cost(2, "1K", image_pricing) == Decimal("0.540000")

    video_pricing = {"type": "video", "currency": "CNY", "prices": {"720p": 46.0}, "discount": 0.9}
    # 46 × 21600 × 5 / 1e6 = 4.968；× 0.9 = 4.4712
    assert compute_video_cost(5.0, "720p", video_pricing) == Decimal("4.471200")


def test_compute_cost_multiplier_over_one():
    image_pricing = {"type": "image", "currency": "CNY", "prices": {"1K": 0.30}, "discount": 1.5}
    assert compute_image_cost(1, "1K", image_pricing) == Decimal("0.450000")


def test_compute_cost_no_discount_is_unchanged():
    image_pricing = {"type": "image", "currency": "CNY", "prices": {"1K": 0.30}}
    assert compute_image_cost(1, "1K", image_pricing) == Decimal("0.300000")


@pytest.mark.parametrize("size,tier,amount", [
    ("2610x1000", "low", "0.23"), ("2611x1000", "high_capped", "0.33"),
])
def test_seedream_pixel_boundary_and_references(size, tier, amount):
    from types import SimpleNamespace
    from services.billing.pricing import image_price_tier, pixel_receipt_cost
    pricing = {"type": "image", "billing_unit": "pixel_tier", "prices": {"low": .13, "high_capped": .23},
               "input_image": {"first_free": 0, "price_per_image": .05}}
    assert image_price_tier(pricing, SimpleNamespace(provider_size=size)) == tier
    assert pixel_receipt_cost({"output_tier_counts": {tier: 1}, "input_image_count": 2}, pricing) == Decimal(amount)


def test_pro_layer_pixel_receipt_bills_references_once():
    from services.billing.pricing import pixel_receipt_cost
    pricing = {"type": "image", "discount": .5, "prices": {"layer_low": .15, "layer_high": .3},
               "input_image": {"first_free": 1, "price_per_image": .02}}
    assert pixel_receipt_cost({"output_tier_counts": {"layer_low": 1, "layer_high": 1},
                              "input_image_count": 2}, pricing) == Decimal(".235")
    with pytest.raises(ValueError):
        pixel_receipt_cost({"image_count": 1, "input_image_count": 0}, pricing)


def test_compute_video_cost_c26_15s_matrix_with_multiplier_ref_video_and_paid_images():
    from services.platform.catalog import public_tariff

    base_pricing = {
        "type": "video",
        "currency": "CNY",
        "billing_unit": "second",
        "reference_video_rounding": "nearest_second",
        "prices": {"720p": 0.18, "1080p": 0.36},
        "video_reference_prices": {"720p": 0.18, "1080p": 0.36},
        "input_image": {"first_free": 2, "price_per_image": 0.20},
    }
    # 15s * 0.18 = 2.70（含 2 张免费参考图以内不加收）
    assert compute_video_cost(15, "720P", base_pricing, input_image_count=2) == Decimal("2.700000")
    # 倍率 1.2x：2.70 * 1.2 = 3.24（只乘一次）
    assert compute_video_cost(15, "720P", {**base_pricing, "discount": 1.2}, input_image_count=2) == Decimal("3.240000")
    # 含 4.6s 参考视频（四舍五入按 5s 计 = 0.90）+ 5 张参考图（超 3 张 = 0.60）：(2.70 + 0.90 + 0.60) = 4.20；1.2x = 5.04
    assert compute_video_cost(
        15, "720p", base_pricing, input_video_seconds=4.6, has_video_reference=True, input_image_count=5
    ) == Decimal("4.200000")
    assert compute_video_cost(
        15, "720p", {**base_pricing, "discount": 1.2}, input_video_seconds=4.6, has_video_reference=True, input_image_count=5
    ) == Decimal("5.040000")

    # 上游标记 reference_video_free=True 时：同步保留标记，且参考视频不重复计费
    free_ref_raw = {
        "type": "video",
        "currency": "CNY",
        "billing_unit": "second",
        "prices": {"720p": 0.18},
        "reference_video_free": True,
        "input_image": {"first_free": 2, "price_per_image": 0.20},
    }
    synced_tariff = public_tariff(free_ref_raw)
    assert synced_tariff.get("reference_video_free") is True
    assert compute_video_cost(
        15, "720p", synced_tariff, input_video_seconds=8.0, has_video_reference=True, input_image_count=4
    ) == Decimal("3.100000")

    # token 计费下 reference_video_free=True 同样不累加参考视频秒数
    free_ref_token = {
        "type": "video",
        "currency": "CNY",
        "billing_unit": "token",
        "prices": {"720p": 23.0},
        "reference_video_free": True,
    }
    assert compute_video_cost(
        10, "720P", free_ref_token, input_video_seconds=6.0, has_video_reference=True
    ) == compute_video_cost(10, "720p", free_ref_token, has_video_reference=False)
