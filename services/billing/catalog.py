"""官方模型计费目录：按模型类型/名称提供默认定价。

价格来源：各模型供应商刊例价。Seedance 视频按 token 计费，MiniMax H3
按生成/输入视频秒数计费；限时折扣需人工调整。
"""

from models.config import AiModelConfig

# 文本模型：输入/输出单价（元 / 百万 token）。仅收录一口价模型；
# 分段计费（按输入长度分档）模型暂不收录。
LLM_PRICING: dict[str, dict] = {
    # 官方高峰价；运行时仅使用管理员保存的配置，不按时间切换。
    # https://api-docs.deepseek.com/zh-cn/quick_start/pricing/ (2026-11-04)
    "deepseek-v4-pro": {"input_price_per_1m": 9.00, "cache_input_price_per_1m": 0.30, "output_price_per_1m": 27.00},
    "deepseek-flash": {"input_price_per_1m": 2.00, "cache_input_price_per_1m": 0.04, "output_price_per_1m": 8.00},
    "deepseek-v4-flash": {"input_price_per_1m": 2.00, "cache_input_price_per_1m": 0.04, "output_price_per_1m": 8.00},
    "glm-5.2": {"input_price_per_1m": 8.00, "output_price_per_1m": 28.00},
}

# 生图模型：输出图按清晰度（元/张）；input_image 为图生图输入图费用。
IMAGE_PRICING: dict[str, dict] = {
    "seedream_5_pro": {
        "type": "image",
        "currency": "CNY",
        "prices": {"1K": 0.30, "1.5K": 0.30, "2K": 0.60},
        "input_image": {"first_free": 1, "price_per_image": 0.02},
    },
    "seedream_5_flash": {
        "type": "image",
        "currency": "CNY",
        "prices": {"1K": 0.12, "1.5K": 0.12, "2K": 0.12},
    },
    "seedream_5_lite": {
        "type": "image",
        "currency": "CNY",
        "prices": {"2K": 0.22, "3K": 0.22, "4K": 0.22},
    },
}

# 视频模型：billing_unit 决定 prices / video_reference_prices 的单位。
# token = 元/百万 token；second = 元/秒。
VIDEO_PRICING: dict[str, dict] = {
    "seedance_2": {
        "type": "video",
        "currency": "CNY",
        "prices": {"480p": 46.00, "720p": 46.00, "1080p": 51.00, "4k": 26.00},
        "video_reference_prices": {"480p": 28.00, "720p": 28.00, "1080p": 31.00, "4k": 16.00},
    },
    "seedance_2_fast": {
        "type": "video",
        "currency": "CNY",
        "prices": {"480p": 37.00, "720p": 37.00},
        "video_reference_prices": {"480p": 22.00, "720p": 22.00},
    },
    "seedance_2_mini": {
        "type": "video",
        "currency": "CNY",
        "prices": {"480p": 23.00, "720p": 23.00},
        "video_reference_prices": {"480p": 14.00, "720p": 14.00},
    },
    "seedance_2_5": {
        "type": "video",
        "currency": "CNY",
        "prices": {"480p": 70.00, "720p": 70.00, "1080p": 77.00},
        "video_reference_prices": {"480p": 42.00, "720p": 42.00, "1080p": 46.00},
    },
    "minimax_h3": {
        "type": "video",
        "currency": "CNY",
        "billing_unit": "second",
        "prices": {"768P": 0.50, "2K": 0.80},
        "video_reference_prices": {"768P": 0.50, "2K": 0.80},
        "input_image": {"first_free": 5, "price_per_image": 0.20},
    },
    # AutoDL 峰谷价格由后台按实际合同填写，不套用官方 MiniMax 价格。
    "minimax_h3_autodl": {
        "type": "video",
        "currency": "CNY",
        "billing_unit": "second",
        "prices": {"480p": 0.0, "768p": 0.0},
        "video_reference_prices": {"480p": 0.0, "768p": 0.0},
    },
    "guangying_100": {"type": "video", "currency": "CNY", "billing_unit": "per_video", "prices": {"720p": 5.0}},
    # Wan 3 刊例价未随接口文档提供，先以零价档位初始化，由后台按实际合同价填写。
    "wan_3": {
        "type": "video",
        "currency": "CNY",
        "billing_unit": "second",
        "prices": {"480P": 0.0, "720P": 0.0, "1080P": 0.0},
        "video_reference_prices": {"480P": 0.0, "720P": 0.0, "1080P": 0.0},
    },
    "happywan": {
        "type": "video",
        "currency": "CNY",
        "billing_unit": "second",
        "reference_video_rounding": "nearest_second",
        "prices": {"480p": 0.0, "720p": 0.0, "1080p": 0.0},
        "video_reference_prices": {"480p": 0.0, "720p": 0.0, "1080p": 0.0},
    },
}

# 语音识别模型：按分钟计费（元 / 分钟）
ASR_PRICING: dict[str, dict] = {
    "volc.seedasr.auc": {
        "type": "asr",
        "currency": "CNY",
        "billing_unit": "minute",
        "price_per_minute": 0.015,
    },
    "volc.seedasr.sauc.duration": {
        "type": "asr",
        "currency": "CNY",
        "billing_unit": "minute",
        "price_per_minute": 0.016667,
    },
}

# SeedAudio-1.5 模型（火山方舟刊例价：含视频多模态参考生音频 6.00 元/分钟，视频翻配 4.00 元/分钟）
SEED_AUDIO_PRICING: dict[int, dict] = {
    15: {
        "type": "audio_enhancement",
        "currency": "CNY",
        "billing_unit": "minute",
        "price_per_minute": 6.00,
    },
    16: {
        "type": "drama_dubbing",
        "currency": "CNY",
        "billing_unit": "minute",
        "price_per_minute": 4.00,
    },
}


def pricing_for(config: AiModelConfig) -> dict | None:
    """返回给定模型的官方默认定价；未知模型返回 None。"""
    if config.image_model_type and config.image_model_type in IMAGE_PRICING:
        return IMAGE_PRICING[config.image_model_type]
    if config.video_model_type and config.video_model_type in VIDEO_PRICING:
        return VIDEO_PRICING[config.video_model_type]
    tasks = list(getattr(config, "task_types", None) or [])
    if getattr(config, "task_type", None) is not None and config.task_type not in tasks:
        tasks.append(config.task_type)
    for seed_task, default_pricing in SEED_AUDIO_PRICING.items():
        if seed_task in tasks and "seed-audio" in (config.model or "").lower():
            return dict(default_pricing)
    if 9 in tasks:
        model = (config.model or "").lower()
        for key, prices in ASR_PRICING.items():
            if key in model:
                return prices
        return None
    model = (config.model or "").lower()
    for key, prices in LLM_PRICING.items():
        if key in model:
            return {"type": "text", "currency": "CNY", **prices}
    return None
