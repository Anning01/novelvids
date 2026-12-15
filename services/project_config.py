
from utils.messages import localized_message
from fastapi import HTTPException

from prompts.styles import AUTO_STYLE_KEY, list_styles
from services.video.capabilities import CAPABILITIES, COMMON_RATIOS


def project_aspect_ratios() -> tuple[str, ...]:
    """返回有确定画幅的项目级比例，复用视频能力注册表。"""
    supported = {
        ratio
        for capabilities in CAPABILITIES.values()
        for ratio in capabilities.aspect_ratios
    }
    return tuple(
        ratio for ratio in COMMON_RATIOS if ratio != "adaptive" and ratio in supported
    )


def project_resolutions() -> tuple[str, ...]:
    """按模型注册顺序返回所有项目级清晰度选项。"""
    values: list[str] = []
    for capabilities in CAPABILITIES.values():
        for resolution in capabilities.resolutions:
            if resolution not in values:
                values.append(resolution)
    return tuple(values)


def validate_project_config(
    data: dict,
    *,
    current=None,
    allow_custom_style_key: bool = False,
) -> dict:
    """校验并规范化项目默认值；返回可直接持久化的新字典。"""
    from services.visual_styles import parse_custom_style_id

    normalized = dict(data)
    blank_custom_style = False
    if "custom_style_prompt" in normalized:
        custom = normalized["custom_style_prompt"]
        stripped = custom.strip() if custom else ""
        blank_custom_style = custom is not None and not stripped
        normalized["custom_style_prompt"] = stripped or None

    aspect_ratio = normalized.get(
        "aspect_ratio",
        getattr(current, "aspect_ratio", None),
    )
    resolution = normalized.get(
        "resolution",
        getattr(current, "resolution", None),
    )
    requested_style_key = normalized.get(
        "style_key",
        getattr(current, "style_key", None),
    )
    custom_style_prompt = normalized.get(
        "custom_style_prompt",
        getattr(current, "custom_style_prompt", None),
    )

    if aspect_ratio is not None and aspect_ratio not in project_aspect_ratios():
        raise HTTPException(status_code=422, detail=localized_message('项目画面比例不受支持'))
    if resolution is not None and resolution not in project_resolutions():
        raise HTTPException(status_code=422, detail=localized_message('项目清晰度不受支持'))
    if requested_style_key and custom_style_prompt:
        raise HTTPException(status_code=422, detail=localized_message('系统风格与自定义风格只能选择一种'))
    style_key = None if requested_style_key == AUTO_STYLE_KEY else requested_style_key
    if requested_style_key == AUTO_STYLE_KEY:
        normalized["style_key"] = None
    is_custom_key = allow_custom_style_key and parse_custom_style_id(style_key) is not None
    if style_key and not is_custom_key and style_key not in {style["key"] for style in list_styles()}:
        raise HTTPException(status_code=422, detail=localized_message('视觉风格不存在'))
    if blank_custom_style:
        raise HTTPException(status_code=422, detail=localized_message('自定义风格不能为空'))
    return normalized


async def validate_project_config_for_team(
    data: dict,
    *,
    current=None,
    team_id: int | None = None,
) -> dict:
    """支持团队自定义风格 key（custom:<id>）的异步项目配置校验。"""
    from services.visual_styles import parse_custom_style_id, visual_style_service

    normalized = validate_project_config(data, current=current, allow_custom_style_key=True)
    style_key = normalized.get("style_key", getattr(current, "style_key", None))
    if parse_custom_style_id(style_key) is not None:
        effective_team_id = team_id if team_id is not None else getattr(current, "team_id", None)
        same_as_current = current is not None and getattr(current, "style_key", None) == style_key
        if not same_as_current and not await visual_style_service.ensure_accessible_style_key(
            style_key,
            team_id=effective_team_id,
        ):
            raise HTTPException(status_code=422, detail=localized_message('视觉风格不存在'))
    return normalized
