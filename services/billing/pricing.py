"""计费规则：token 归一化与三种维度的成本计算。"""

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from math import isfinite

MONEY_QUANT = Decimal("0.000001")
_TOKEN_DIVISOR = Decimal("1_000_000")


def _money(value: Decimal) -> Decimal:
    return value.quantize(MONEY_QUANT, rounding=ROUND_HALF_UP)


def _as_decimal(value: object) -> Decimal:
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return Decimal("0")


def _as_int(value: object) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _discount(pricing: dict | None) -> Decimal:
    """读取模型级折扣倍数（默认 1 无折扣；<=0 视为无效回退到 1）。"""
    if not isinstance(pricing, dict):
        return Decimal("1")
    discount = _as_decimal(pricing.get("discount"))
    return discount if discount > 0 else Decimal("1")


def normalize_token_usage(usage: dict | None) -> dict[str, int]:
    """归一化 token 用量键：兼容 prompt_tokens/completion_tokens 命名。"""
    if not isinstance(usage, dict):
        return {"input_tokens": 0, "output_tokens": 0}

    def _int(value: object) -> int:
        try:
            return int(value or 0)
        except (TypeError, ValueError):
            return 0

    input_tokens = usage.get("input_tokens", usage.get("prompt_tokens", 0))
    output_tokens = usage.get("output_tokens", usage.get("completion_tokens", 0))
    return {"input_tokens": _int(input_tokens), "output_tokens": _int(output_tokens)}


def compute_text_cost(usage: dict | None, pricing: dict | None) -> Decimal:
    if not isinstance(pricing, dict) or pricing.get("type") != "text":
        return Decimal("0")
    tokens = normalize_token_usage(usage)
    input_price = _as_decimal(pricing.get("input_price_per_1m"))
    output_price = _as_decimal(pricing.get("output_price_per_1m"))
    cache_price = _as_decimal(pricing.get("cache_input_price_per_1m"))
    cache_tokens = 0
    if isinstance(usage, dict):
        cache_tokens = _as_int(usage.get("cache_read_tokens"))
        if not cache_tokens and isinstance(usage.get("calls"), list):
            cache_tokens = sum(
                _as_int(call.get("usage", {}).get("cache_read_tokens"))
                for call in usage["calls"] if isinstance(call, dict)
            )
    has_cache_price = pricing.get("cache_input_price_per_1m") is not None and cache_price >= 0
    cache_tokens = min(tokens["input_tokens"], max(0, cache_tokens)) if has_cache_price else 0
    full_price_input_tokens = tokens["input_tokens"] - cache_tokens
    cost = (
        (Decimal(full_price_input_tokens) / _TOKEN_DIVISOR) * input_price
        + (Decimal(cache_tokens) / _TOKEN_DIVISOR) * cache_price
        + (Decimal(tokens["output_tokens"]) / _TOKEN_DIVISOR) * output_price
    )
    return _money(cost * _discount(pricing))


def image_price_tier(pricing, selection):
    if not pricing or pricing.get("billing_unit") != "pixel_tier":
        return selection.clarity
    width, height = map(int, selection.provider_size.split("x"))
    pixels = width * height
    prices = pricing.get("prices") or {}
    if "single_low" in prices:
        return "single_low" if pixels <= 2_610_000 else "single_high"
    if pixels > 4_630_000:
        raise ValueError("图片尺寸超出像素计价范围")
    return "low" if pixels <= 2_610_000 else "high_capped"


def pixel_receipt_cost(usage, pricing):
    counts = usage.get("output_tier_counts")
    inputs = usage.get("input_image_count")
    if not isinstance(counts, dict) or not counts or type(inputs) is not int or inputs < 0:
        raise ValueError("Incomplete pixel-tier image usage")
    prices = pricing.get("prices") or {}
    for tier, count in counts.items():
        if tier not in prices or type(count) is not int or count < 0:
            raise ValueError("Invalid output tier or count")
    total_count = sum(counts.values())
    if total_count < 1 or usage.get("image_count", total_count) != total_count:
        raise ValueError("Inconsistent output image count")
    return sum(compute_image_cost(count, tier, pricing) for tier, count in counts.items()) + compute_input_image_cost(inputs, pricing)


def compute_image_token_cost(usage: dict | None, pricing: dict | None) -> Decimal:
    if not isinstance(pricing, dict) or pricing.get("type") != "image" or pricing.get("billing_unit") != "token":
        return Decimal("0")
    tokens = normalize_token_usage(usage)
    input_price = _as_decimal(pricing.get("input_price_per_1m"))
    output_price = _as_decimal(pricing.get("output_price_per_1m"))
    cache_price = _as_decimal(pricing.get("cache_input_price_per_1m"))
    cache_tokens = _as_int(usage.get("cache_read_tokens")) if isinstance(usage, dict) else 0
    has_cache_price = pricing.get("cache_input_price_per_1m") is not None and cache_price >= 0
    cache_tokens = min(tokens["input_tokens"], max(0, cache_tokens)) if has_cache_price else 0
    full_price_input_tokens = tokens["input_tokens"] - cache_tokens
    cost = (
        (Decimal(full_price_input_tokens) / _TOKEN_DIVISOR) * input_price
        + (Decimal(cache_tokens) / _TOKEN_DIVISOR) * cache_price
        + (Decimal(tokens["output_tokens"]) / _TOKEN_DIVISOR) * output_price
    )
    return _money(cost * _discount(pricing))


def compute_image_cost(image_count: int, clarity: str | None, pricing: dict | None) -> Decimal:
    if not isinstance(pricing, dict) or pricing.get("type") != "image":
        return Decimal("0")
    if pricing.get("billing_unit") == "token":
        return Decimal("0")
    prices = pricing.get("prices") or {}
    if not isinstance(prices, dict):
        return Decimal("0")
    key = clarity if clarity in prices else next(
        (k for k in prices if str(k).lower() == str(clarity or "").lower()),
        "default" if "default" in prices else None,
    )
    if key is None:
        return Decimal("0")
    return _money(_as_decimal(prices[key]) * Decimal(int(image_count or 0)) * _discount(pricing))


def compute_input_image_cost(input_image_count: int, pricing: dict | None) -> Decimal:
    """图生图输入参考图费用：前 first_free 张免费，超出按 price_per_image 计。"""
    if not isinstance(pricing, dict):
        return Decimal("0")
    input_fee = pricing.get("input_image")
    if not isinstance(input_fee, dict):
        return Decimal("0")
    first_free = _as_int(input_fee.get("first_free"))
    price_per_image = _as_decimal(input_fee.get("price_per_image"))
    billable = max(0, int(input_image_count or 0) - first_free)
    return _money(Decimal(billable) * price_per_image * _discount(pricing))


# 每个分辨率档位每秒的 token 数（帧率固定 24fps）：
# 宽 × 高 × 24 / 1024。480p 为 864×496，720p 为 1280×720，1080p 为 1920×1080，
# 4k 为 3840×2160。用这些系数反算文档「价格示例」的元/个 完全吻合。
TOKENS_PER_SECOND: dict[str, int] = {
    "480p": 10044,
    "720p": 21600,
    "768p": 27648,
    "1080p": 48600,
    "2k": 86400,
    "4k": 194400,
}


def compute_video_cost(
    seconds: float,
    resolution: str | None,
    pricing: dict | None,
    input_video_seconds: float = 0.0,
    has_video_reference: bool = False,
    input_image_count: int = 0,
    *, video_count: int = 1,
) -> Decimal:
    """计算按条、按秒或按 token 计费的视频费用。

    ``billing_unit=second`` 时，输出视频与输入参考视频分别按秒计费；
    per_video 按成片数量计费，与时长无关。
    """
    if not isinstance(pricing, dict) or pricing.get("type") != "video":
        return Decimal("0")
    output_prices = pricing.get("prices")
    if not isinstance(output_prices, dict):
        return Decimal("0")
    res_key = resolution if resolution in output_prices else next(
        (k for k in output_prices if str(k).lower() == str(resolution or "").lower()),
        None,
    )
    if res_key is None:
        return Decimal("0")
    if pricing.get("billing_unit") == "per_video":
        return _money(video_count * _as_decimal(output_prices[res_key]) * _discount(pricing))
    ref_video_free = pricing.get("reference_video_free") is True
    reference_prices = pricing.get("video_reference_prices") or output_prices
    if not isinstance(reference_prices, dict):
        reference_prices = output_prices
    ref_key = resolution if resolution in reference_prices else next(
        (k for k in reference_prices if str(k).lower() == str(resolution or "").lower()),
        res_key if res_key in reference_prices else None,
    )
    image_cost = compute_input_image_cost(input_image_count, pricing)
    if pricing.get("billing_unit") == "second":
        output_cost = _as_decimal(output_prices[res_key]) * _as_decimal(seconds)
        input_video_cost = Decimal("0")
        if has_video_reference and not ref_video_free and ref_key is not None and ref_key in reference_prices:
            reference_seconds = _as_decimal(input_video_seconds)
            if pricing.get("reference_video_rounding") == "nearest_second":
                reference_seconds = reference_seconds.to_integral_value(rounding=ROUND_HALF_UP)
            input_video_cost = _as_decimal(reference_prices[ref_key]) * reference_seconds
        return _money((output_cost + input_video_cost) * _discount(pricing) + image_cost)

    effective_has_video_ref = bool(has_video_reference and not ref_video_free)
    prices = reference_prices if effective_has_video_ref else output_prices
    active_key = ref_key if effective_has_video_ref else res_key
    if active_key is None or active_key not in prices:
        return Decimal("0")
    tokens_per_second = TOKENS_PER_SECOND.get(str(resolution or "").lower(), 0)
    billed_input_seconds = _as_decimal(input_video_seconds) if effective_has_video_ref else Decimal("0")
    total_seconds = _as_decimal(seconds) + billed_input_seconds
    tokens = Decimal(tokens_per_second) * total_seconds
    token_cost = (
        _as_decimal(prices[active_key])
        * tokens
        / Decimal("1_000_000")
        * _discount(pricing)
    )
    return _money(token_cost + image_cost)


def compute_asr_cost(seconds: float, pricing: dict | None) -> Decimal:
    """按配置的单价计算语音识别（ASR）费用。

    默认 pricing 格式：
    {"type": "asr", "currency": "CNY", "billing_unit": "minute", "price_per_minute": 0.015}
    按实际秒数折算分钟：seconds / 60。
    """
    if not isinstance(pricing, dict) or pricing.get("type") != "asr":
        return Decimal("0")
    price_per_minute = _as_decimal(pricing.get("price_per_minute"))
    minutes = _as_decimal(seconds) / Decimal("60")
    cost = minutes * price_per_minute
    return _money(cost * _discount(pricing))


def validate_voice_design_pricing(pricing: dict | None) -> dict:
    price = pricing.get("price_per_second") if isinstance(pricing, dict) else None
    if (type(price) not in {int, float} or not isfinite(price) or price < 0
            or pricing.get("type") != "voice_design" or pricing.get("billing_unit") != "second"):
        raise ValueError("Invalid voice design pricing")
    discount = pricing.get("discount", 1)
    if type(discount) not in {int, float} or not isfinite(discount) or discount <= 0:
        raise ValueError("Invalid voice design discount")
    return pricing


def compute_voice_design_cost(seconds: float, pricing: dict) -> Decimal:
    validate_voice_design_pricing(pricing)
    if type(seconds) not in {int, float} or not isfinite(seconds) or seconds <= 0:
        raise ValueError("Invalid voice design duration")
    return _money(_as_decimal(seconds) * _as_decimal(pricing["price_per_second"]) * _discount(pricing))


ERASURE_PRICING_TYPES = {"remove_watermark", "remove_subtitles"}


def validate_erasure_pricing(pricing: dict | None, *, expected_type: str | None = None) -> dict:
    """Validate unified per-second pricing for AI watermark/subtitle removal."""
    if not isinstance(pricing, dict):
        raise ValueError("费用配置必须是对象")
    kind = pricing.get("type")
    if kind not in ERASURE_PRICING_TYPES or (expected_type and kind != expected_type):
        raise ValueError("去水印/去字幕费用类型不匹配")
    if pricing.get("billing_unit") != "second" or pricing.get("currency", "CNY") != "CNY":
        raise ValueError("去水印/去字幕必须按人民币每秒计费")
    price = pricing.get("price_per_second")
    if type(price) not in {int, float} or not isfinite(price) or price < 0:
        raise ValueError("请填写有效的每秒单价")
    discount = pricing.get("discount", 1)
    if type(discount) not in {int, float} or not isfinite(discount) or discount <= 0:
        raise ValueError("折扣倍数 discount 必须为正数")
    return pricing


def compute_erasure_cost(seconds: float, pricing: dict | None, *, expected_type: str | None = None) -> Decimal:
    """Compute per-second cost for watermark or subtitle removal."""
    validate_erasure_pricing(pricing, expected_type=expected_type)
    if type(seconds) not in {int, float} or not isfinite(seconds) or seconds <= 0:
        raise ValueError("缺少有效的视频处理时长")
    return _money(_as_decimal(seconds) * _as_decimal(pricing["price_per_second"]) * _discount(pricing))


SEED_AUDIO_PRICING_TYPES = {"audio_enhancement", "drama_dubbing"}


def validate_seed_audio_pricing(pricing: dict | None, *, expected_type: str | None = None) -> dict:
    """校验 SeedAudio-1.5 音频增强 / 短剧出海按分钟计费配置。"""
    if not isinstance(pricing, dict):
        raise ValueError("费用配置必须是对象")
    kind = pricing.get("type")
    if kind not in SEED_AUDIO_PRICING_TYPES or (expected_type and kind != expected_type):
        raise ValueError("音频增强/短剧出海费用类型不匹配")
    if pricing.get("billing_unit") != "minute" or pricing.get("currency", "CNY") != "CNY":
        raise ValueError("音频增强/短剧出海必须按人民币每分钟计费")
    price = pricing.get("price_per_minute")
    if isinstance(price, bool) or not isinstance(price, (int, float)) or not isfinite(price) or price < 0:
        raise ValueError("请填写有效的每分钟单价")
    discount = pricing.get("discount", 1)
    if isinstance(discount, bool) or not isinstance(discount, (int, float)) or not isfinite(discount) or discount <= 0:
        raise ValueError("折扣倍数 discount 必须为正数")
    return pricing


def compute_seed_audio_cost(seconds: float, pricing: dict | None, *, expected_type: str | None = None) -> Decimal:
    """按实际输出时长（秒折算分钟）计算 SeedAudio-1.5 音频增强或短剧出海费用。"""
    validate_seed_audio_pricing(pricing, expected_type=expected_type)
    if isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or not isfinite(seconds) or seconds <= 0:
        raise ValueError("缺少有效的音频处理时长")
    minutes = _as_decimal(seconds) / Decimal("60")
    return _money(minutes * _as_decimal(pricing["price_per_minute"]) * _discount(pricing))
