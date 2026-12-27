
from utils.messages import localized_message
import math
import re
from fastapi import APIRouter, Body, Depends, Header, HTTPException, Response
from pydantic import BaseModel, Field, SecretStr, field_validator

from auth.deps import AuthContext, get_auth_context, require_roles, require_super_admin
from config import settings
from controllers.config import ai_model_config_controller, general_config_controller
from models.config import AiModelConfig
from services.studio_platform import (
    SYNC_SCOPE,
    platform_account,
    platform_connection_status,
    poll_platform_authorization,
    start_platform_authorization,
    sync_platform_models,
)
from schemas.config import (
    AiModelConfigCreate,
    AiModelConfigOut,
    AiModelConfigPatch,
    AiModelConfigUpdate,
    GeneralConfigOut,
    GeneralConfigUpdate,
    LocaleOut,
    ImageGenerationModelOut,
    ModelConfigSourceOut,
    ModelConfigSourceUpdate,
    VideoGenerationModelOut,
)
from tortoise.expressions import Q
from utils.enums import (
    AssetTypeEnum,
    AiTaskTypeEnum,
    ImageSourceEnum,
    TaskStatusEnum,
    VideoGenerationModelTypeEnum,
    ImageModelTypeEnum,
    WorkflowStatus,
)
from utils.page import QueryParams, get_list_params
from utils.response_format import PaginationResponse, ResponseSchema
from schemas.platform_billing import PlatformAccountOut
from schemas.visual_style import CustomVisualStyleInput

router = APIRouter()

# 模型能力/枚举清单不含密钥，登录用户（含创作者/查看者）可读，供工作台使用
_LOGGED_IN = Depends(get_auth_context)
# 设置类接口（模型配置 CRUD 与通用配置）仅团队管理员与超管可访问
_ADMIN = Depends(require_roles("admin"))
# 团队可复用自定义视觉风格供创作者与管理员维护
_EDITOR = Depends(require_roles("admin", "creator"))


def _check_config_ownership(instance: AiModelConfig, ctx: AuthContext) -> None:
    """团队管理员只能修改本团队自定义配置；官方配置对其只读（404 不泄露）。"""
    if instance.scope == SYNC_SCOPE:
        raise HTTPException(409, localized_message("请通过平台同步管理此模型"))
    if ctx.user is None or ctx.is_super_admin:
        return
    if instance.team_id is None or instance.team_id != ctx.team_id:
        raise HTTPException(status_code=404, detail=localized_message('配置不存在或无权操作'))


async def _require_team_model_config_allowed(ctx: AuthContext) -> None:
    """超管关闭团队自定义模型开关后，禁止非超管新增或变更团队模型配置。"""
    if ctx.user is None or ctx.is_super_admin or settings.DEPLOYMENT_ROLE == "platform":
        return
    from services.system_settings import is_team_model_config_enabled

    if not await is_team_model_config_enabled():
        raise HTTPException(
            status_code=403,
            detail=localized_message("管理员已关闭团队自定义模型配置，当前统一使用平台模型"),
        )


def _check_config_read_access(instance: AiModelConfig, ctx: AuthContext) -> None:
    """平台级配置仅超管可见；团队管理员只可读本团队自定义配置。"""
    if ctx.user is None or ctx.is_super_admin:
        return
    if instance.team_id != ctx.team_id:
        raise HTTPException(status_code=404, detail=localized_message('配置不存在或无权操作'))


def _mask_official_key(item: AiModelConfigOut, ctx: AuthContext) -> AiModelConfigOut:
    """平台级配置不向团队暴露（列表/详情均已隔离）；超管可看全量。保留掩码以防他处复用。"""
    if item.scope == SYNC_SCOPE or (ctx.user is not None and not ctx.is_super_admin and item.scope == "official"):
        item.api_key = None
    return item


class PlatformKeyInput(BaseModel):
    api_key: SecretStr

    @field_validator("api_key")
    @classmethod
    def validate_api_key(cls, value: SecretStr) -> SecretStr:
        raw = value.get_secret_value().strip()
        if not re.fullmatch(r"(?:sk-|nv_)[A-Za-z0-9._-]{4,240}", raw):
            raise ValueError("Invalid platform API Key")
        return SecretStr(raw)


class GroupToggleInput(BaseModel):
    is_active: bool


class BatchToggleConfigsInput(BaseModel):
    config_ids: list[int] = Field(..., min_length=1, max_length=500)
    is_active: bool

    @field_validator("config_ids")
    @classmethod
    def validate_config_ids(cls, value: list[int]) -> list[int]:
        deduped = list(dict.fromkeys(value))
        if not deduped or any(item <= 0 for item in deduped):
            raise ValueError("config_ids must contain positive integers")
        return deduped


class BatchDiscountInput(BaseModel):
    config_ids: list[int] = Field(..., min_length=1, max_length=500)
    discount: float

    @field_validator("config_ids")
    @classmethod
    def validate_config_ids(cls, value: list[int]) -> list[int]:
        deduped = list(dict.fromkeys(value))
        if not deduped or any(item <= 0 for item in deduped):
            raise ValueError("config_ids must contain positive integers")
        return deduped

    @field_validator("discount")
    @classmethod
    def validate_discount(cls, value: float) -> float:
        if isinstance(value, bool) or not math.isfinite(value) or value <= 0:
            raise ValueError("discount must be a positive finite number")
        return value


async def _load_and_authorize_batch(config_ids: list[int], ctx: AuthContext) -> list[AiModelConfig]:
    rows = await AiModelConfig.filter(id__in=config_ids)
    if len(rows) != len(config_ids):
        raise HTTPException(status_code=404, detail=localized_message("配置不存在或无权操作"))
    checked_studio_owner = False
    for row in rows:
        if row.scope == SYNC_SCOPE:
            if not checked_studio_owner:
                if settings.AUTH_ENABLED:
                    await require_studio_owner(ctx)
                elif settings.DEPLOYMENT_ROLE != "studio":
                    raise HTTPException(404)
                checked_studio_owner = True
        else:
            _check_config_ownership(row, ctx)
    return rows


class PlatformAuthorizeStartInput(BaseModel):
    return_to: str | None = Field(default=None, max_length=1024)
    device_label: str | None = Field(default=None, max_length=120)


class PlatformAuthorizePollInput(BaseModel):
    session_id: str = Field(min_length=8, max_length=128)


async def require_studio_owner(ctx: AuthContext = Depends(require_super_admin)) -> None:
    if settings.DEPLOYMENT_ROLE != "studio":
        raise HTTPException(404)
    if not ctx.is_super_admin:
        raise HTTPException(403, localized_message("仅超级管理员可执行此操作"))


_STUDIO_OWNER = Depends(require_studio_owner)


@router.get("/studio-platform", dependencies=[_STUDIO_OWNER])
async def get_studio_platform(response: Response):
    response.headers["Cache-Control"] = "no-store"
    return ResponseSchema(data=await platform_connection_status())


@router.get("/studio-platform/account", dependencies=[_STUDIO_OWNER], response_model=ResponseSchema[PlatformAccountOut])
async def get_platform_account(response: Response):
    response.headers["Cache-Control"] = "no-store"
    return ResponseSchema(data=await platform_account())


@router.put("/studio-platform", dependencies=[_STUDIO_OWNER])
async def set_studio_platform(payload: PlatformKeyInput, response: Response):
    response.headers["Cache-Control"] = "no-store"
    return ResponseSchema(data=await sync_platform_models(payload.api_key.get_secret_value()))


@router.get("/studio-platform/image-tariff/{config_id}", dependencies=[_STUDIO_OWNER])
async def get_platform_image_tariff(config_id: int):
    from services.studio_platform import platform_image_tariff
    return ResponseSchema(data=await platform_image_tariff(config_id))


@router.post("/studio-platform/sync", dependencies=[_STUDIO_OWNER])
async def sync_studio_platform(response: Response):
    response.headers["Cache-Control"] = "no-store"
    return ResponseSchema(data=await sync_platform_models())


@router.post("/studio-platform/authorize/start", dependencies=[_STUDIO_OWNER])
async def start_studio_platform_authorize(
    response: Response,
    payload: PlatformAuthorizeStartInput | None = Body(default=None),
):
    response.headers["Cache-Control"] = "no-store"
    return ResponseSchema(
        data=await start_platform_authorization(
            payload.return_to if payload else None,
            device_label=payload.device_label if payload else None,
        )
    )


@router.post("/studio-platform/authorize/poll", dependencies=[_STUDIO_OWNER])
async def poll_studio_platform_authorize(payload: PlatformAuthorizePollInput, response: Response):
    response.headers["Cache-Control"] = "no-store"
    return ResponseSchema(data=await poll_platform_authorization(payload.session_id))


def _serialize_enum(enum_cls) -> list[dict]:
    """将 NicknameIntEnum 序列化为 [{value, label, name}]。"""
    return [
        {"value": m.value, "label": m.nickname, "name": m.name}
        for m in enum_cls
    ]


@router.get("/enums/all", summary="获取所有枚举配置", response_model=ResponseSchema)
async def get_all_enums(_: AuthContext = _LOGGED_IN):
    """返回前端需要的所有枚举定义，避免前端维护重复的枚举。"""
    return ResponseSchema(data={
        "task_status": _serialize_enum(TaskStatusEnum),
        "asset_type": _serialize_enum(AssetTypeEnum),
        "image_source": _serialize_enum(ImageSourceEnum),
        "workflow_status": _serialize_enum(WorkflowStatus),
        "ai_task_type": _serialize_enum(AiTaskTypeEnum),
        "video_model_type": _serialize_enum(VideoGenerationModelTypeEnum),
        "image_model_type": _serialize_enum(ImageModelTypeEnum),
    })


@router.get(
    "/image-generation/models",
    summary="获取当前可用的生图模型及参数能力",
    response_model=ResponseSchema[list[ImageGenerationModelOut]],
)
async def get_image_generation_models(ctx: AuthContext = _LOGGED_IN):
    return ResponseSchema(
        data=await ai_model_config_controller.list_active_image_models(ctx.team_id)
    )


@router.get(
    "/video-generation/models",
    summary="获取当前可用的视频模型及参数能力",
    response_model=ResponseSchema[list[VideoGenerationModelOut]],
)
async def get_video_generation_models(ctx: AuthContext = _LOGGED_IN):
    return ResponseSchema(
        data=await ai_model_config_controller.list_active_video_models(ctx.team_id)
    )


@router.get(
    "/generation/capabilities",
    summary="获取各模型类型的清晰度/分辨率档位",
    response_model=ResponseSchema,
)
async def get_generation_capabilities(_: AuthContext = _LOGGED_IN):
    return ResponseSchema(data=await ai_model_config_controller.list_generation_capabilities())


@router.get(
    "/visual-styles",
    summary="获取视觉风格清单（生图/生视频提示词注册表 + 团队自定义风格）",
    response_model=ResponseSchema,
)
async def get_visual_styles(ctx: AuthContext = _LOGGED_IN):
    return ResponseSchema(data=await ai_model_config_controller.list_visual_styles(team_id=ctx.team_id))


@router.post(
    "/visual-styles/custom",
    summary="创建团队自定义视觉风格",
    response_model=ResponseSchema,
)
async def create_custom_visual_style(
    payload: CustomVisualStyleInput,
    ctx: AuthContext = _EDITOR,
):
    data = await ai_model_config_controller.create_custom_visual_style(
        payload,
        team_id=ctx.team_id,
        created_by=ctx.user.id if ctx.user else None,
    )
    return ResponseSchema(data=data)


@router.put(
    "/visual-styles/custom/{style_id}",
    summary="更新团队自定义视觉风格",
    response_model=ResponseSchema,
)
async def update_custom_visual_style(
    style_id: int,
    payload: CustomVisualStyleInput,
    ctx: AuthContext = _EDITOR,
):
    data = await ai_model_config_controller.update_custom_visual_style(
        style_id,
        payload,
        team_id=ctx.team_id,
    )
    return ResponseSchema(data=data)


@router.delete(
    "/visual-styles/custom/{style_id}",
    summary="删除团队自定义视觉风格",
    response_model=ResponseSchema,
)
async def delete_custom_visual_style(
    style_id: int,
    ctx: AuthContext = _EDITOR,
):
    await ai_model_config_controller.delete_custom_visual_style(
        style_id,
        team_id=ctx.team_id,
    )
    return ResponseSchema(data=None)


@router.post("", summary="创建模型配置", response_model=ResponseSchema[AiModelConfigOut])
async def create_config(config: AiModelConfigCreate, ctx: AuthContext = _ADMIN):
    await _require_team_model_config_allowed(ctx)
    # 开放平台模型归属平台，侧边栏选中的团队只影响用量等团队页面。
    team_id = None if settings.DEPLOYMENT_ROLE == "platform" else ctx.team_id
    instance = await ai_model_config_controller.create(
        config,
        team_id=team_id,
        scope="team" if team_id else "official",
    )
    return ResponseSchema(data=_mask_official_key(AiModelConfigOut.model_validate(instance), ctx))


@router.get(
    "", summary="获取模型配置列表", response_model=ResponseSchema[PaginationResponse[AiModelConfigOut]]
)
async def get_config_list(
    params: QueryParams = Depends(get_list_params),
    ctx: AuthContext = _ADMIN,
):
    base_query = None
    if ctx.user is not None and not ctx.is_super_admin:
        # 团队管理员仅可见本团队自定义配置；平台级配置只有超管可见
        base_query = AiModelConfig.filter(team_id=ctx.team_id)
    result = await ai_model_config_controller.list(
        params, AiModelConfigOut, base_query=base_query
    )
    for item in result["items"]:
        _mask_official_key(item, ctx)
    return ResponseSchema(data=result)


@router.get("/locale", response_model=ResponseSchema[LocaleOut])
async def get_locale(
    accept_language: str | None = Header(default=None, alias="Accept-Language"),
):
    """Public display preference only; never expose the admin configuration."""
    from services.language import resolve_public_locale
    header_value = accept_language if isinstance(accept_language, str) else None
    return ResponseSchema(data=LocaleOut(locale=await resolve_public_locale(header_value)))


@router.get(
    "/general",
    summary="获取通用配置",
    response_model=ResponseSchema[GeneralConfigOut],
)
async def get_general_config(_: AuthContext = _ADMIN):
    instance = await general_config_controller.get()
    return ResponseSchema(data=instance)


@router.put(
    "/general",
    summary="更新通用配置",
    response_model=ResponseSchema[GeneralConfigOut],
)
async def update_general_config(config: GeneralConfigUpdate, ctx: AuthContext = _ADMIN):
    instance = await general_config_controller.update(config)
    return ResponseSchema(data=instance)


# ---- 平台已启用能力概览 & 团队模型配置来源模式 ----


@router.get(
    "/platform-summary",
    summary="获取平台已启用模型能力概览（不含密钥与供应商参数）",
    response_model=ResponseSchema[dict],
)
async def get_platform_model_summary(_: AuthContext = _LOGGED_IN):
    from services.system_settings import is_team_model_config_enabled

    official_rows = await AiModelConfig.filter(is_active=True, team_id=None).values("task_type", "task_types")
    active_task_groups: list[list[int]] = []
    for row in official_rows:
        raw_types = row.get("task_types") or ([row["task_type"]] if row.get("task_type") else [])
        cleaned = sorted({int(item) for item in raw_types if item is not None})
        if cleaned:
            active_task_groups.append(cleaned)
    return ResponseSchema(
        data={
            "team_model_config_enabled": await is_team_model_config_enabled(),
            "official_active_count": len(active_task_groups),
            "official_active_task_groups": active_task_groups,
        }
    )


@router.get(
    "/team/model-source",
    summary="获取团队模型配置来源模式",
    response_model=ResponseSchema[ModelConfigSourceOut],
)
async def get_model_source(ctx: AuthContext = _ADMIN):
    if ctx.user is None:
        return ResponseSchema(data={"source": "official"})
    if ctx.is_super_admin:
        raise HTTPException(status_code=403, detail=localized_message('超级管理员无团队配置模式'))
    return ResponseSchema(
        data={
            "source": await ai_model_config_controller.get_model_config_source(
                ctx.team_id
            )
        }
    )


@router.put(
    "/team/model-source",
    summary="切换团队模型配置来源（official/custom）",
    response_model=ResponseSchema[ModelConfigSourceOut],
)
async def set_model_source(payload: ModelConfigSourceUpdate, ctx: AuthContext = _ADMIN):
    if ctx.user is None:
        return ResponseSchema(data={"source": payload.source})
    if ctx.is_super_admin:
        raise HTTPException(status_code=403, detail=localized_message('超级管理员无团队配置模式'))
    if payload.source == "custom":
        await _require_team_model_config_allowed(ctx)
    source = await ai_model_config_controller.set_model_config_source(
        ctx.team_id, payload.source
    )
    return ResponseSchema(data={"source": source})


@router.get("/{config_id}", summary="获取模型配置详情", response_model=ResponseSchema[AiModelConfigOut])
async def get_config(config_id: int, ctx: AuthContext = _ADMIN):
    instance = await ai_model_config_controller.get(config_id)
    _check_config_read_access(instance, ctx)
    return ResponseSchema(
        data=_mask_official_key(AiModelConfigOut.model_validate(instance), ctx)
    )


@router.put("/{config_id}", summary="全量更新模型配置", response_model=ResponseSchema[AiModelConfigOut])
async def update_config(config_id: int, config: AiModelConfigUpdate, ctx: AuthContext = _ADMIN):
    await _require_team_model_config_allowed(ctx)
    _check_config_ownership(await ai_model_config_controller.get(config_id), ctx)
    instance = await ai_model_config_controller.update(config_id, config)
    return ResponseSchema(data=_mask_official_key(AiModelConfigOut.model_validate(instance), ctx))


@router.patch("/{config_id}", summary="局部更新模型配置", response_model=ResponseSchema[AiModelConfigOut])
async def patch_config(config_id: int, config: AiModelConfigPatch, ctx: AuthContext = _ADMIN):
    await _require_team_model_config_allowed(ctx)
    instance = await ai_model_config_controller.get(config_id)
    is_synced_override = (
        instance.scope == SYNC_SCOPE
        and config.model_fields_set
        and config.model_fields_set <= {"pricing", "thinking", "reasoning_effort", "processing_options", "local_pricing_override", "schema_in_prompt"}
    )
    if is_synced_override:
        if settings.AUTH_ENABLED:
            await require_studio_owner(ctx)
        elif settings.DEPLOYMENT_ROLE != "studio":
            raise HTTPException(404)
        if "pricing" in config.model_fields_set and instance.platform_pricing is None and instance.pricing:
            instance.platform_pricing = dict(instance.pricing)
            await instance.save(update_fields=["platform_pricing", "updated_at"])
    else:
        _check_config_ownership(instance, ctx)
    previous_base = (
        {k: v for k, v in (instance.pricing or {}).items() if k not in {"discount", "discount_description"}}
        if isinstance(instance.pricing, dict)
        else None
    )
    instance = await ai_model_config_controller.patch(config_id, config)
    if is_synced_override and "pricing" in config.model_fields_set and "local_pricing_override" not in config.model_fields_set:
        current_base = (
            {k: v for k, v in (instance.pricing or {}).items() if k not in {"discount", "discount_description"}}
            if isinstance(instance.pricing, dict)
            else None
        )
        platform_base = (
            {k: v for k, v in (instance.platform_pricing or {}).items() if k not in {"discount", "discount_description"}}
            if isinstance(instance.platform_pricing, dict)
            else previous_base
        )
        if current_base != platform_base:
            instance.local_pricing_override = True
            await instance.save(update_fields=["local_pricing_override", "updated_at"])
    return ResponseSchema(data=_mask_official_key(AiModelConfigOut.model_validate(instance), ctx))


@router.post("/{config_id}/reset-platform-pricing", summary="恢复平台同步模型的默认基准价格", dependencies=[_STUDIO_OWNER], response_model=ResponseSchema[AiModelConfigOut])
async def reset_platform_model_pricing(config_id: int, ctx: AuthContext = _ADMIN):
    instance = await ai_model_config_controller.get(config_id)
    if instance.scope != SYNC_SCOPE:
        raise HTTPException(409, "仅平台同步模型可恢复平台基准价格")
    restored = instance.platform_pricing
    if not restored:
        from services.platform.catalog import public_tariff
        from services.studio_platform import _entry_group_key, _read_platform_catalog

        _, _, _, catalog = await _read_platform_catalog()
        matched = next(
            (
                entry
                for entry in catalog.data
                if entry.id == instance.model
                and (not instance.group_key or instance.group_key == "default" or _entry_group_key(entry) == instance.group_key)
            ),
            None,
        )
        if matched and matched.pricing:
            restored = public_tariff(matched.pricing)
            if matched.video_model_type and (matched.pricing or {}).get("type") == "video":
                unit = (matched.pricing or {}).get("billing_unit", "token")
                restored["billing_unit"] = "per_video" if unit == "call" else unit
    if not restored:
        raise HTTPException(409, "暂未记录该渠道的平台基准价格，请点击上方「同步模型」后再试")
    instance.platform_pricing = dict(restored)
    instance.pricing = dict(restored)
    instance.local_pricing_override = False
    await instance.save(update_fields=["platform_pricing", "pricing", "local_pricing_override", "updated_at"])
    return ResponseSchema(data=_mask_official_key(AiModelConfigOut.model_validate(instance), ctx))


@router.delete("/{config_id}", summary="删除模型配置", response_model=ResponseSchema)
async def delete_config(config_id: int, ctx: AuthContext = _ADMIN):
    await _require_team_model_config_allowed(ctx)
    _check_config_ownership(await ai_model_config_controller.get(config_id), ctx)
    await ai_model_config_controller.remove(config_id)
    return ResponseSchema()


@router.post("/{config_id}/activate", summary="启用模型配置", response_model=ResponseSchema[AiModelConfigOut])
async def activate_config(config_id: int, ctx: AuthContext = _ADMIN):
    await _require_team_model_config_allowed(ctx)
    instance = await ai_model_config_controller.get(config_id)
    if instance.scope == SYNC_SCOPE:
        await require_studio_owner(ctx)
        from services.studio_platform import validate_model_activation
        await validate_model_activation(instance)
    else:
        _check_config_ownership(instance, ctx)
    instance = await ai_model_config_controller.activate(config_id)
    return ResponseSchema(data=_mask_official_key(AiModelConfigOut.model_validate(instance), ctx))


@router.post("/batch-toggle", summary="批量启用或停用模型配置", response_model=ResponseSchema)
async def batch_toggle_configs(payload: BatchToggleConfigsInput, ctx: AuthContext = _ADMIN):
    await _require_team_model_config_allowed(ctx)
    await _load_and_authorize_batch(payload.config_ids, ctx)
    updated_ids = await ai_model_config_controller.batch_toggle(payload.config_ids, payload.is_active)
    return ResponseSchema(data={"is_active": payload.is_active, "updated": len(updated_ids), "updated_ids": updated_ids})


@router.post("/batch-discount", summary="批量统一设置模型收费倍率", response_model=ResponseSchema)
async def batch_set_config_discount(payload: BatchDiscountInput, ctx: AuthContext = _ADMIN):
    await _require_team_model_config_allowed(ctx)
    await _load_and_authorize_batch(payload.config_ids, ctx)
    updated_ids = await ai_model_config_controller.batch_set_discount(payload.config_ids, payload.discount)
    return ResponseSchema(data={"discount": payload.discount, "updated": len(updated_ids), "updated_ids": updated_ids})


@router.post("/groups/{group_key}/toggle", summary="一键启用或停用整组模型", response_model=ResponseSchema)
async def toggle_config_group(group_key: str, payload: GroupToggleInput, ctx: AuthContext = _ADMIN):
    await _require_team_model_config_allowed(ctx)
    sample = await AiModelConfig.filter(group_key=group_key).first()
    if sample is None:
        raise HTTPException(404, "未找到对应的渠道分组")
    if sample.scope == SYNC_SCOPE:
        await require_studio_owner(ctx)
        team_id = None
    else:
        _check_config_ownership(sample, ctx)
        team_id = None if ctx.is_super_admin else ctx.team_id
    updated = await ai_model_config_controller.toggle_group(group_key, payload.is_active, team_id=team_id)
    return ResponseSchema(data={"group_key": group_key, "is_active": payload.is_active, "updated": updated})


@router.post("/{config_id}/set-default", summary="设为默认优先模型", response_model=ResponseSchema[AiModelConfigOut])
async def set_default_config(config_id: int, ctx: AuthContext = _ADMIN):
    await _require_team_model_config_allowed(ctx)
    instance = await ai_model_config_controller.get(config_id)
    if instance.scope == SYNC_SCOPE:
        await require_studio_owner(ctx)
    else:
        _check_config_ownership(instance, ctx)
    instance = await ai_model_config_controller.set_default(config_id)
    return ResponseSchema(data=_mask_official_key(AiModelConfigOut.model_validate(instance), ctx))


@router.post("/{config_id}/deactivate", summary="停用模型配置", response_model=ResponseSchema[AiModelConfigOut])
async def deactivate_config(config_id: int, ctx: AuthContext = _ADMIN):
    await _require_team_model_config_allowed(ctx)
    instance = await ai_model_config_controller.get(config_id)
    if instance.scope == SYNC_SCOPE:
        await require_studio_owner(ctx)
    else:
        _check_config_ownership(instance, ctx)
    instance = await ai_model_config_controller.deactivate(config_id)
    return ResponseSchema(data=_mask_official_key(AiModelConfigOut.model_validate(instance), ctx))
