"""Public labels and tariffs come from active platform-owned configurations."""
from math import isfinite
from models.config import AiModelConfig
from utils.enums import AiTaskTypeEnum


PUBLIC_KINDS = {
    AiTaskTypeEnum.extraction: "text",
    AiTaskTypeEnum.reference_image: "image",
    AiTaskTypeEnum.storyboard: "text",
    AiTaskTypeEnum.video: "video",
    AiTaskTypeEnum.project_analysis: "text",
    AiTaskTypeEnum.remake_decomposition: "text",
    AiTaskTypeEnum.creation_agent: "text",
    AiTaskTypeEnum.screenplay: "text",
    AiTaskTypeEnum.prompt_optimization: "text",
    AiTaskTypeEnum.voice_design: "voice_design",
    AiTaskTypeEnum.watermark_removal: "remove_watermark",
    AiTaskTypeEnum.subtitle_removal: "remove_subtitles",
    AiTaskTypeEnum.audio_enhancement: "audio_enhancement",
    AiTaskTypeEnum.drama_dubbing: "drama_dubbing",
}


def public_tariff(raw):
    if not isinstance(raw, dict):
        return {}
    def number(v):
        return isinstance(v, (float, int)) and not isinstance(v, bool) and isfinite(v) and v >= 0
    data = {k: v for k,v in raw.items() if k in {
        "input_price_per_1m","cache_input_price_per_1m","output_price_per_1m","price_per_minute","price_per_second","discount"
    } and number(v)}
    data["currency"] = "CNY"
    if raw.get("type") in {
        "text", "image", "video", "asr", "media_processing", "voice_design",
        "remove_watermark", "remove_subtitles", "audio_enhancement", "drama_dubbing",
    }:
        data["type"] = raw["type"]
    if raw.get("billing_unit") in {"token", "second", "per_video", "minute", "pixel_tier"}:
        data["billing_unit"] = raw["billing_unit"]
    if raw.get("reference_video_rounding") == "nearest_second":
        data["reference_video_rounding"] = "nearest_second"
    if raw.get("reference_video_free") is True:
        data["reference_video_free"] = True
    for k in ("prices","video_reference_prices"):
        if isinstance(raw.get(k), dict):
            data[k] = {str(tier):v for tier,v in raw[k].items() if number(v)}
    if isinstance(raw.get("input_image"), dict):
        data["input_image"] = {k:v for k,v in raw["input_image"].items() if k in {"first_free","price_per_image"} and number(v)}
    if isinstance(raw.get("tiers"), list):
        data["tiers"] = [{k:v for k,v in tier.items() if k in {"short_side_max","fps_max","price"} and number(v)}
                         for tier in raw["tiers"] if isinstance(tier, dict)]
    return data


async def model_catalog():
    from dataclasses import replace
    from fastapi import HTTPException
    from services.image_generation.capabilities import capabilities_for_config as image_capabilities_for_config
    from services.video.capabilities import capabilities_for_config as video_capabilities_for_config
    from types import SimpleNamespace

    rows = await AiModelConfig.filter(scope="official", team_id__isnull=True, is_active=True).exclude(api_protocol="novelvids").order_by("id").values(
        "id","name","created_at","image_model_type","video_model_type","api_protocol","task_type","task_types","pricing","processing_options","supports_tool_calls","supports_json_output","supports_strict_output","schema_in_prompt")
    models = []
    for row in rows:
        task_types = row["task_types"] or [row["task_type"]]
        kinds = list(dict.fromkeys(PUBLIC_KINDS[task] for task in task_types if task in PUBLIC_KINDS))
        if not kinds:
            continue
        item = {
            "id": f"nv-{row['id']}", "name": row["name"], "kinds": kinds,
            "task_types": [task for task in task_types if task in PUBLIC_KINDS],
            "created": int(row["created_at"].timestamp()),
            "image_model_type": row["image_model_type"], "video_model_type": row["video_model_type"],
            "reference_image_urls": bool(row["image_model_type"] and row["api_protocol"] in {"openai_compatible", "volcengine_ark", "openrouter_compatible"}),
            "pricing": public_tariff(row["pricing"]), "tool_calls": row["supports_tool_calls"],
            "json_output": row["supports_json_output"],
            "strict_output": row["supports_strict_output"], "schema_in_prompt": row["schema_in_prompt"],
        }
        if "image" in kinds and row["image_model_type"]:
            try:
                img_caps = image_capabilities_for_config(row)
                item["reference_image_urls"] = bool(
                    item["reference_image_urls"] and (img_caps.max_reference_images is None or img_caps.max_reference_images > 0)
                )
                item["image_capabilities"] = img_caps.public_dict()
            except HTTPException:
                pass
        if "video" in kinds and row["video_model_type"]:
            try:
                vid_caps = video_capabilities_for_config(SimpleNamespace(**row, scope="official"))
                prices = item["pricing"].get("prices", {})
                resolutions = [r for r in vid_caps.resolutions if prices.get(r, 0) > 0] or list(vid_caps.resolutions)
                item["video_capabilities"] = replace(
                    vid_caps,
                    resolutions=tuple(resolutions),
                    default_resolution=vid_caps.default_resolution if vid_caps.default_resolution in resolutions else resolutions[0],
                    output_formats=("mp4",),
                    supports_auto_duration=False,
                    supports_return_last_frame=True,
                    supports_temporary_file_upload=True,
                    supports_audio_data_uri=False,
                    system_audio_asset_scheme=None,
                ).public_dict()
            except HTTPException:
                pass
        models.append(item)
    return models
