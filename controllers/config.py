
from utils.messages import localized_message
import math
from fastapi import HTTPException
from tortoise.transactions import in_transaction

from models.config import AiModelConfig, GeneralConfig
from schemas.config import AiModelConfigCreate, AiModelConfigUpdate, GeneralConfigUpdate
from services.billing.catalog import LLM_PRICING, VIDEO_PRICING
from services.image_generation.capabilities import (
    PROTOCOLS as IMAGE_PROTOCOLS,
    GPT_IMAGE_MODELS,
    capabilities_for as image_capabilities_for,
    capabilities_for_config as configured_image_capabilities,
    validate_protocol as validate_image_protocol,
)
from services.model_resolution import resolve_scope_configs
from services.studio_platform import SYNC_SCOPE
from services.video.capabilities import (
    capabilities_for as video_capabilities_for,
    capabilities_for_config as configured_video_capabilities,
    protocol_options as video_protocol_options,
    validate_protocol as validate_video_protocol,
)
from services.video.factory import video_generator_factory
from utils.crud import CRUDBase
from utils.enums import AiTaskTypeEnum, ImageModelTypeEnum, VideoGenerationModelTypeEnum


def _validate_text_pricing(pricing: dict) -> None:
    if pricing.get("type") != "text":
        raise HTTPException(status_code=400, detail=localized_message('文本模型的费用配置 type 必须为 text'))
    for key in ("input_price_per_1m", "output_price_per_1m"):
        value = pricing.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
            raise HTTPException(status_code=400, detail=localized_message('文本费用缺少合法的 {p1}', p1=f'{key}'))
    cache_price = pricing.get("cache_input_price_per_1m")
    if cache_price is not None and (isinstance(cache_price, bool) or not isinstance(cache_price, (int, float)) or not math.isfinite(cache_price) or cache_price < 0):
        raise HTTPException(status_code=400, detail=localized_message('文本费用缺少合法的 {p1}', p1='cache_input_price_per_1m'))


def _validate_image_pricing(pricing: dict, model_type, instance=None) -> None:
    if pricing.get("type") != "image":
        raise HTTPException(status_code=400, detail=localized_message('生图模型的费用配置 type 必须为 image'))
    if pricing.get("billing_unit") == "token":
        for key in ("input_price_per_1m", "output_price_per_1m"):
            value = pricing.get(key)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
                raise HTTPException(status_code=400, detail=localized_message('生图 Token 费用缺少合法的 {p1}', p1=f'{key}'))
        cache_price = pricing.get("cache_input_price_per_1m")
        if cache_price is not None and (isinstance(cache_price, bool) or not isinstance(cache_price, (int, float)) or not math.isfinite(cache_price) or cache_price < 0):
            raise HTTPException(status_code=400, detail=localized_message('生图 Token 费用缺少合法的 {p1}', p1='cache_input_price_per_1m'))
        _validate_input_image_pricing(pricing, "生图")
        return

    prices = pricing.get("prices")
    if not isinstance(prices, dict):
        raise HTTPException(status_code=400, detail=localized_message('生图费用需要 prices 档位对象'))
    is_synced = bool(instance and instance.scope == SYNC_SCOPE)
    caps = configured_image_capabilities(instance) if is_synced else image_capabilities_for(model_type)
    allowed = set(caps.clarities)
    if is_synced:
        allowed |= set(((instance.pricing or {}).get("prices") or {}).keys())
        allowed |= set(((getattr(instance, "platform_pricing", None) or {}).get("prices") or {}).keys())
        allowed |= {"default", "1K", "1.5K", "2K", "3K", "4K"}
    if pricing.get("billing_unit") == "pixel_tier":
        allowed = {"seedream_5_5": {"low", "high_capped"},
                   "seedream_5_pro": {"single_low", "single_high", "layer_low", "layer_high"}}.get(model_type)
        if not allowed or prices.keys() != allowed:
            raise HTTPException(400, "请配置该模型的全部像素价格档位")
    for tier, value in prices.items():
        if tier not in allowed:
            raise HTTPException(status_code=400, detail=localized_message('生图费用包含不支持的清晰度档位：{p1}', p1=f'{tier}'))
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
            raise HTTPException(status_code=400, detail=localized_message('清晰度档位 {p1} 的费用必须为非负数字', p1=f'{tier}'))
    if not is_synced and model_type in GPT_IMAGE_MODELS and not allowed.issubset(prices):
        raise HTTPException(status_code=400, detail=localized_message('请配置全部清晰度档位的输出图单价'))
    _validate_input_image_pricing(pricing, "生图")


def _validate_input_image_pricing(pricing: dict, label: str) -> None:
    input_fee = pricing.get("input_image")
    if input_fee is not None:
        if not isinstance(input_fee, dict):
            raise HTTPException(status_code=400, detail=localized_message('{p0}输入图费用必须是对象', p0=f'{label}'))
        if not isinstance(input_fee.get("first_free"), (int, float)) or input_fee["first_free"] < 0:
            raise HTTPException(status_code=400, detail=localized_message('输入图免费张数 first_free 必须为非负数字'))
        if not isinstance(input_fee.get("price_per_image"), (int, float)) or input_fee["price_per_image"] < 0:
            raise HTTPException(status_code=400, detail=localized_message('输入图超出单价 price_per_image 必须为非负数字'))


def _validate_video_pricing(pricing: dict, model_type, instance=None) -> None:
    if pricing.get("type") != "video":
        raise HTTPException(status_code=400, detail=localized_message('视频模型的费用配置 type 必须为 video'))
    prices = pricing.get("prices")
    if not isinstance(prices, dict):
        raise HTTPException(status_code=400, detail=localized_message('视频费用需要 prices 档位对象'))
    is_synced = bool(instance and instance.scope == SYNC_SCOPE)
    has_limits = instance and instance.video_model_type == model_type and (instance.processing_options or {}).get("video_limits")
    caps = configured_video_capabilities(instance) if is_synced or has_limits else video_capabilities_for(model_type)
    allowed = set(caps.resolutions)
    if is_synced:
        allowed |= set(((instance.pricing or {}).get("prices") or {}).keys())
        allowed |= set(((getattr(instance, "platform_pricing", None) or {}).get("prices") or {}).keys())
        allowed |= {"default", "480p", "720p", "768p", "1080p", "2k", "4k", "480P", "720P", "1080P", "2K", "4K"}
    allowed_lower = {str(r).lower() for r in allowed}
    for tier, value in prices.items():
        if tier not in allowed and str(tier).lower() not in allowed_lower:
            raise HTTPException(status_code=400, detail=localized_message('视频费用包含不支持的分辨率档位：{p1}', p1=f'{tier}'))
        if not isinstance(value, (int, float)) or value < 0:
            raise HTTPException(status_code=400, detail=localized_message('分辨率档位 {p1} 的费用必须为非负数字', p1=f'{tier}'))
    ref_prices = pricing.get("video_reference_prices")
    if ref_prices is not None:
        if not isinstance(ref_prices, dict):
            raise HTTPException(status_code=400, detail=localized_message('视频参考价格必须是档位对象'))
        for tier, value in ref_prices.items():
            if tier not in allowed and str(tier).lower() not in allowed_lower:
                raise HTTPException(status_code=400, detail=localized_message('视频参考价格包含不支持的分辨率档位：{p1}', p1=f'{tier}'))
            if not isinstance(value, (int, float)) or value < 0:
                raise HTTPException(status_code=400, detail=localized_message('视频参考分辨率档位 {p1} 的费用必须为非负数字', p1=f'{tier}'))
    model_key = str(model_type)
    default_unit = VIDEO_PRICING.get(model_key, {}).get("billing_unit", "token")
    if is_synced:
        tariff = instance.pricing or {}
        base_tariff = getattr(instance, "platform_pricing", None) or tariff
        default_unit = tariff.get("billing_unit", default_unit)
        if base_tariff.get("reference_video_rounding") == "nearest_second" and "reference_video_rounding" not in pricing:
            pricing["reference_video_rounding"] = "nearest_second"
        if (
            base_tariff.get("reference_video_free") is True
            and "video_reference_prices" not in pricing
            and "reference_video_free" not in pricing
        ):
            pricing["reference_video_free"] = True
    billing_unit = pricing.get("billing_unit") or default_unit
    pricing["billing_unit"] = billing_unit
    if billing_unit not in {"token", "second", "per_video"}:
        raise HTTPException(status_code=400, detail=localized_message('视频计费单位 billing_unit 仅支持 token、second 或 per_video'))
    _validate_input_image_pricing(pricing, "视频")


def _validate_asr_pricing(pricing: dict) -> None:
    if pricing.get("type") != "asr":
        raise HTTPException(status_code=400, detail=localized_message('语音识别模型的费用配置 type 必须为 asr'))
    price_per_minute = pricing.get("price_per_minute")
    if price_per_minute is None or isinstance(price_per_minute, bool) or not isinstance(price_per_minute, (int, float)) or not math.isfinite(price_per_minute) or price_per_minute < 0:
        raise HTTPException(status_code=400, detail=localized_message('语音识别费用缺少合法的 price_per_minute'))


class AiModelConfigController(CRUDBase[AiModelConfig, AiModelConfigCreate, AiModelConfigUpdate]):
    def __init__(self):
        super().__init__(model=AiModelConfig)

    @staticmethod
    def _capabilities(config: AiModelConfig) -> set[int]:
        return {int(value) for value in (config.task_types or [config.task_type])}

    @staticmethod
    def _normalize_payload(obj_in) -> dict:
        data = obj_in.model_dump(exclude_unset=True, exclude={"id", "scope", "team_id"})
        if "task_types" in data:
            values = list(dict.fromkeys(int(value) for value in (data["task_types"] or [])))
            if not values:
                values = [int(data.get("task_type"))]
            data["task_types"] = values
            data["task_type"] = values[0]
        elif "task_type" in data:
            data["task_types"] = [int(data["task_type"])]
        return data

    @staticmethod
    def _validate_image_payload(data: dict, instance: AiModelConfig | None = None) -> None:
        task_types = data.get("task_types")
        if task_types is None and instance is not None:
            task_types = instance.task_types or [instance.task_type]
        if AiTaskTypeEnum.reference_image.value not in (task_types or []):
            return
        model_type = data.get("image_model_type")
        if model_type is None and instance is not None:
            model_type = instance.image_model_type
        protocol = data.get("api_protocol")
        if protocol is None and instance is not None:
            protocol = instance.api_protocol
        if instance and instance.scope == SYNC_SCOPE and protocol == "novelvids":
            configured_image_capabilities(instance)
            if "pricing" in data and data["pricing"] is not None:
                _validate_image_pricing(data["pricing"], model_type, instance)
            return
        image_capabilities_for(model_type)
        validate_image_protocol(model_type, str(protocol))
        pricing = data.get("pricing", instance.pricing if instance else None)
        if pricing is not None:
            if pricing.get("billing_unit") == "pixel_tier" and str(protocol) != "novelvids":
                raise HTTPException(400, "像素分档结算需要平台用量回执")
            _validate_image_pricing(pricing, model_type, instance)

    @staticmethod
    def _validate_video_payload(data: dict, instance: AiModelConfig | None = None) -> None:
        task_types = data.get("task_types")
        if task_types is None and instance is not None:
            task_types = instance.task_types or [instance.task_type]
        if AiTaskTypeEnum.video.value not in (task_types or []):
            return
        model_type = data.get("video_model_type")
        if model_type is None and instance is not None:
            model_type = instance.video_model_type
        protocol = data.get("api_protocol")
        if protocol is None and instance is not None:
            protocol = instance.api_protocol
        if instance and instance.scope == SYNC_SCOPE and protocol == "novelvids":
            configured_video_capabilities(instance)
            return
        video_capabilities_for(model_type)
        validate_video_protocol(model_type, str(protocol))
        video_generator_factory.validate_model_type(model_type)

    @staticmethod
    def _validate_pricing(data: dict, instance: AiModelConfig | None = None) -> None:
        pricing = data.get("pricing")
        if pricing is None:
            return
        if not isinstance(pricing, dict):
            raise HTTPException(status_code=400, detail=localized_message('费用配置必须是对象'))
        discount = pricing.get("discount")
        if discount is not None and (isinstance(discount, bool) or not isinstance(discount, (int, float)) or not math.isfinite(discount) or discount <= 0):
            raise HTTPException(status_code=400, detail=localized_message('折扣倍数 discount 必须为正数'))
        description = pricing.get("discount_description")
        if description is not None and not isinstance(description, str):
            raise HTTPException(status_code=400, detail=localized_message('折扣描述 discount_description 必须是字符串'))
        task_types = data.get("task_types")
        if task_types is None and instance is not None:
            task_types = instance.task_types or [instance.task_type]
        task_types = [int(value) for value in (task_types or [])]
        if AiTaskTypeEnum.reference_image.value in task_types:
            return
        if AiTaskTypeEnum.video.value in task_types:
            model_type = data.get("video_model_type") or (
                instance.video_model_type if instance else None
            )
            _validate_video_pricing(pricing, model_type, instance)
            return
        if AiTaskTypeEnum.audio_recognition.value in task_types:
            _validate_asr_pricing(pricing)
            return
        _validate_text_pricing(pricing)

    @classmethod
    def _validate_generation_payload(cls, data: dict, instance: AiModelConfig | None = None) -> None:
        tasks = data.get('task_types', (instance.task_types or [instance.task_type]) if instance else [])
        if any(task in {AiTaskTypeEnum.audio_enhancement.value, AiTaskTypeEnum.drama_dubbing.value} for task in tasks):
            from services.billing.pricing import validate_seed_audio_pricing
            if len(tasks) != 1:
                raise HTTPException(400, localized_message("音频质感增强与短剧出海翻译须各自独立配置"))
            expected_kind = "audio_enhancement" if tasks[0] == AiTaskTypeEnum.audio_enhancement.value else "drama_dubbing"
            protocol = str(data.get("api_protocol", instance.api_protocol if instance else "novelvids"))
            if protocol not in {"novelvids", "volcengine_ark", "volcengine_seed_audio"}:
                raise HTTPException(400, localized_message("请选择火山方舟或平台托管的 SeedAudio 协议"))
            pricing = data.get("pricing", instance.pricing if instance else None)
            if pricing is not None or data.get("is_active", instance.is_active if instance else False):
                try:
                    validate_seed_audio_pricing(pricing, expected_type=expected_kind)
                except ValueError as exc:
                    raise HTTPException(400, str(exc)) from None
            return
        if any(task in {AiTaskTypeEnum.watermark_removal.value, AiTaskTypeEnum.subtitle_removal.value} for task in tasks):
            from services.billing.pricing import validate_erasure_pricing
            if len(tasks) != 1:
                raise HTTPException(400, localized_message("AI去水印与AI去字幕须各自独立配置"))
            expected_kind = "remove_watermark" if tasks[0] == AiTaskTypeEnum.watermark_removal.value else "remove_subtitles"
            protocol = str(data.get("api_protocol", instance.api_protocol if instance else "novelvids"))
            if protocol not in {"novelvids", "wenew_erasure"}:
                raise HTTPException(400, localized_message("请选择受支持的视频擦除协议"))
            pricing = data.get("pricing", instance.pricing if instance else None)
            if pricing is not None or data.get("is_active", instance.is_active if instance else False):
                try:
                    validate_erasure_pricing(pricing, expected_type=expected_kind)
                except ValueError as exc:
                    raise HTTPException(400, str(exc)) from None
            return
        if AiTaskTypeEnum.voice_design.value in tasks:
            from services.billing.pricing import validate_voice_design_pricing
            from services.voice_design_protocol import VOICE_PROTOCOLS

            protocol = data.get("api_protocol", instance.api_protocol if instance else "openai_compatible")
            if list(tasks) != [AiTaskTypeEnum.voice_design.value] or str(protocol) not in VOICE_PROTOCOLS:
                raise HTTPException(400, localized_message("请选择独立的音色设计协议"))
            try:
                validate_voice_design_pricing(data.get("pricing", instance.pricing if instance else None))
            except ValueError:
                raise HTTPException(400, localized_message("请填写有效的音色设计每秒价格")) from None
            return
        if AiTaskTypeEnum.video_enhancement.value in tasks:
            from pydantic import ValidationError
            from services.video_enhancement.contract import EnhancementOptions, EnhancementPricing, enhancement_cost, RESOLUTION_SHORT_SIDE
            if tasks != [AiTaskTypeEnum.video_enhancement.value]:
                raise HTTPException(400, localized_message('媒体处理配置不能与生成模型共用'))
            protocol = data.get('api_protocol', instance.api_protocol if instance else None)
            model = data.get('model', instance.model if instance else None)
            if str(protocol) not in {'volcengine_mediakit', 'novelvids'} or (str(protocol) == 'volcengine_mediakit' and model != 'enhance-video-generative'):
                raise HTTPException(400, localized_message('请选择 MediaKit 大模型画质增强协议'))
            try:
                data['processing_options'] = EnhancementOptions.model_validate(
                    data.get('processing_options', instance.processing_options if instance else None) or {}
                ).model_dump(mode='json')
                pricing = data.get('pricing', instance.pricing if instance else None)
                if pricing is not None:
                    EnhancementPricing.model_validate(pricing)
                    for resolution in data['processing_options']['output_resolutions']:
                        for fps in (30, 60, 120):
                            enhancement_cost(1, RESOLUTION_SHORT_SIDE[resolution], fps, pricing)
                elif data.get('is_active', instance.is_active if instance else False):
                    raise ValueError('missing media processing pricing')
            except (ValueError, ValidationError):
                raise HTTPException(400, localized_message('画质增强能力或价格配置不完整')) from None
            return
        cls._validate_image_payload(data, instance)
        cls._validate_video_payload(data, instance)
        cls._validate_pricing(data, instance)

    async def create(self, obj_in: AiModelConfigCreate, **kwargs) -> AiModelConfig:
        data = self._normalize_payload(obj_in)
        self._validate_generation_payload(data)
        async with in_transaction():
            instance = await super().create(data, **kwargs)
            if instance.is_active:
                await self._use_team_source(instance)
            return instance

    async def update(self, config_id: int, obj_in: AiModelConfigUpdate) -> AiModelConfig:
        instance = await self.get(config_id)
        data = self._normalize_payload(obj_in)
        from services.video.ark_migration import LEGACY_ROUTE
        old_route = (instance.processing_options or {}).get(LEGACY_ROUTE)
        if old_route and "processing_options" in data:
            data["processing_options"] = {**(data["processing_options"] or {}), LEGACY_ROUTE: old_route}
        self._validate_generation_payload(data, instance)
        async with in_transaction():
            instance = await super().update(instance, data)
            if data.get('is_active') is True:
                await self._use_team_source(instance)
            return instance

    async def patch(self, config_id: int, obj_in) -> AiModelConfig:
        instance = await self.get(config_id)
        data = self._normalize_payload(obj_in)
        from services.video.ark_migration import LEGACY_ROUTE
        old_route = (instance.processing_options or {}).get(LEGACY_ROUTE)
        if old_route and "processing_options" in data:
            data["processing_options"] = {**(data["processing_options"] or {}), LEGACY_ROUTE: old_route}
        self._validate_generation_payload(data, instance)
        async with in_transaction():
            instance = await super().patch(instance, data)
            if data.get('is_active') is True:
                await self._use_team_source(instance)
            return instance

    async def _use_team_source(self, instance: AiModelConfig) -> None:
        if instance.team_id is not None:
            await self.set_model_config_source(instance.team_id, 'custom')

    async def remove(self, config_id: int) -> None:
        instance = await self.get(config_id)
        await super().remove(instance)

    async def activate(self, config_id: int) -> AiModelConfig:
        """独立启用当前渠道配置，同类型的其他渠道可同时运行。"""
        instance = await self.get(config_id)
        self._validate_generation_payload({'is_active': True} if instance.task_type in {8, 13, 14} else {}, instance)
        return await self._save_activation(instance, True)

    async def _save_activation(self, instance: AiModelConfig, active: bool) -> AiModelConfig:
        instance.is_active = active
        fields = ["is_active", "updated_at"]
        if instance.scope == SYNC_SCOPE:
            instance.local_enabled = active
            fields.append('local_enabled')
        async with in_transaction():
            await instance.save(update_fields=fields)
            if active:
                await self._use_team_source(instance)
        return instance

    async def list_active_image_models(self, team_id: int | None = None) -> list[dict]:
        configs = await resolve_scope_configs(
            AiTaskTypeEnum.reference_image.value,
            team_id=team_id,
        )
        result = []
        for config in configs:
            if not config.image_model_type:
                continue
            try:
                self._validate_image_payload({}, config)
                capabilities = configured_image_capabilities(config)
            except HTTPException:
                continue
            result.append({
                "config_id": config.id,
                "name": config.name,
                "model": config.model,
                "model_type": config.image_model_type,
                "concurrency": config.concurrency,
                "pricing": config.pricing,
                "group_id": config.group_id,
                "group_key": config.group_key,
                "group_name": config.group_name,
                "group_multiplier": config.group_multiplier,
                "group_description": config.group_description,
                "is_default": bool(config.is_default),
                "sort_order": config.sort_order,
                "popularity_tag": config.popularity_tag,
                "capabilities": capabilities.public_dict(),
            })
        return result

    async def list_active_video_models(self, team_id: int | None = None) -> list[dict]:
        configs = await resolve_scope_configs(
            AiTaskTypeEnum.video.value,
            team_id=team_id,
        )
        result = []
        for config in configs:
            if not config.video_model_type:
                continue
            try:
                self._validate_video_payload({}, config)
                capabilities = configured_video_capabilities(config)
            except HTTPException:
                continue
            from services.creation_agent.video_optimizer import optimizer_skill_for_config
            result.append({
                "config_id": config.id,
                "name": config.name,
                "model": config.model,
                "model_type": config.video_model_type,
                "concurrency": config.concurrency,
                "pricing": config.pricing,
                "group_id": config.group_id,
                "group_key": config.group_key,
                "group_name": config.group_name,
                "group_multiplier": config.group_multiplier,
                "group_description": config.group_description,
                "is_default": bool(config.is_default),
                "sort_order": config.sort_order,
                "popularity_tag": config.popularity_tag,
                "optimizer_skill": optimizer_skill_for_config(config),
                "capabilities": capabilities.public_dict(),
            })
        return result

    async def list_visual_styles(self, *, team_id: int | None = None) -> list[dict]:
        """视觉风格清单（内置图片技能 styles.json + 当前团队可复用自定义风格）。"""
        from services.visual_styles import visual_style_service

        return await visual_style_service.list_styles(team_id=team_id)

    async def create_custom_visual_style(
        self,
        payload,
        *,
        team_id: int | None = None,
        created_by: int | None = None,
    ) -> dict:
        from services.visual_styles import visual_style_service

        return await visual_style_service.create_custom_style(
            payload,
            team_id=team_id,
            created_by=created_by,
        )

    async def update_custom_visual_style(
        self,
        style_id: int,
        payload,
        *,
        team_id: int | None = None,
    ) -> dict:
        from services.visual_styles import visual_style_service

        return await visual_style_service.update_custom_style(
            style_id,
            payload,
            team_id=team_id,
        )

    async def delete_custom_visual_style(
        self,
        style_id: int,
        *,
        team_id: int | None = None,
    ) -> None:
        from services.visual_styles import visual_style_service

        await visual_style_service.delete_custom_style(style_id, team_id=team_id)

    async def list_generation_capabilities(self) -> dict:
        from services.video_enhancement.contract import ENHANCEMENT_PRESET, RESOLUTION_SHORT_SIDE
        from services.model_config_seed import DEFAULT_MODELS
        return {
            'audio_recognition': {key: value for key, value in next(item for item in DEFAULT_MODELS if item['task_type'] == 9).items() if key in {'base_url', 'model', 'api_protocol', 'pricing'}},
            'media_processing': {**ENHANCEMENT_PRESET, 'resolutions': [
                {'value': value, 'short_side': short} for value, short in RESOLUTION_SHORT_SIDE.items()]},
            "image": {
                model_type.value: list(image_capabilities_for(model_type.value).clarities)
                for model_type in ImageModelTypeEnum
            },
            "image_protocols": {model_type.value: [protocol.value for protocol in protocols]
                for model_type, protocols in IMAGE_PROTOCOLS.items()},
            "video": {
                model_type.value: list(video_capabilities_for(model_type.value).resolutions)
                for model_type in VideoGenerationModelTypeEnum
            },
            "video_protocols": video_protocol_options(),
            "video_pricing": VIDEO_PRICING,
            "text_pricing": {model: {"type": "text", "currency": "CNY", **prices} for model, prices in LLM_PRICING.items()},
        }

    async def deactivate(self, config_id: int) -> AiModelConfig:
        """停用指定配置，不影响同用途下的其他运行配置。"""
        instance = await self.get(config_id)
        return await self._save_activation(instance, False)

    async def set_default(self, config_id: int) -> AiModelConfig:
        """将指定模型设为所属任务类别的默认优先模型（并确保已启用）。"""
        instance = await self.get(config_id)
        caps = self._capabilities(instance)
        async with in_transaction() as db:
            peers = await AiModelConfig.filter(team_id=instance.team_id, is_default=True).exclude(id=instance.id).using_db(db)
            clear_ids = [p.id for p in peers if self._capabilities(p) & caps]
            if clear_ids:
                await AiModelConfig.filter(id__in=clear_ids).using_db(db).update(is_default=False)
            instance.is_default = True
            instance.is_active = True
            fields = ["is_default", "is_active", "updated_at"]
            if instance.scope == SYNC_SCOPE:
                instance.local_enabled = True
                fields.append("local_enabled")
            await instance.save(using_db=db, update_fields=fields)
        return instance

    async def toggle_group(self, group_key: str, active: bool, *, team_id: int | None = None) -> int:
        """一键启用或停用整个分组下的全部模型配置。"""
        query = AiModelConfig.filter(group_key=group_key, team_id=team_id)
        rows = await query
        if not rows:
            raise HTTPException(404, "未找到该渠道分组的模型配置")
        update_vals: dict = {"is_active": active}
        if any(r.scope == SYNC_SCOPE for r in rows):
            update_vals["local_enabled"] = active
        return await query.update(**update_vals)

    async def batch_toggle(self, config_ids: list[int], active: bool) -> list[int]:
        """事务内批量启用或停用指定模型配置。"""
        async with in_transaction() as db:
            rows = await AiModelConfig.filter(id__in=config_ids).using_db(db)
            if not rows:
                return []
            sync_ids = [row.id for row in rows if row.scope == SYNC_SCOPE]
            other_ids = [row.id for row in rows if row.scope != SYNC_SCOPE]
            if sync_ids:
                await AiModelConfig.filter(id__in=sync_ids).using_db(db).update(
                    is_active=active,
                    local_enabled=active,
                )
            if other_ids:
                await AiModelConfig.filter(id__in=other_ids).using_db(db).update(
                    is_active=active,
                )
            return [row.id for row in rows]

    async def batch_set_discount(self, config_ids: list[int], discount: float) -> list[int]:
        """事务内批量统一设置收费倍率（仅更新 pricing.discount，不覆盖平台同步基准价标记）。"""
        if isinstance(discount, bool) or not isinstance(discount, (int, float)) or not math.isfinite(discount) or discount <= 0:
            raise HTTPException(status_code=400, detail=localized_message('折扣倍数 discount 必须为正数'))
        async with in_transaction() as db:
            rows = await AiModelConfig.filter(id__in=config_ids).using_db(db)
            updated_ids: list[int] = []
            for row in rows:
                base_pricing = (
                    row.pricing
                    if isinstance(row.pricing, dict) and row.pricing.get("type")
                    else (
                        row.platform_pricing
                        if isinstance(row.platform_pricing, dict) and row.platform_pricing.get("type")
                        else None
                    )
                )
                if base_pricing is None:
                    continue
                pricing = dict(base_pricing)
                pricing["discount"] = discount
                row.pricing = pricing
                await row.save(using_db=db, update_fields=["pricing", "updated_at"])
                updated_ids.append(row.id)
            return updated_ids

    async def get_active(
        self,
        task_type: int,
        config_id: int | None = None,
        team_id: int | None = None,
    ) -> AiModelConfig:
        """获取可用于任务的启用配置；未指定时使用作用域内最近启用的一项。

        作用域规则（见 services/model_resolution.py）：团队自定义优先，
        该任务类型无团队配置时回退官方配置；team_id=None 仅解析官方配置。
        """
        if config_id is not None:
            selected = await AiModelConfig.get_or_none(
                id=config_id, is_active=True
            )
            if selected is None:
                raise HTTPException(status_code=400, detail=localized_message('所选模型未启用或已被删除'))
            # 团队只能显式使用官方配置或本团队配置；关闭团队自配模型时禁止显式调用历史团队模型
            if selected.team_id is not None:
                from services.system_settings import is_team_model_config_enabled

                if not await is_team_model_config_enabled():
                    raise HTTPException(status_code=400, detail=localized_message('所选模型不可用'))
                if team_id is not None and selected.team_id != team_id:
                    raise HTTPException(status_code=400, detail=localized_message('所选模型不可用'))
            if task_type not in self._capabilities(selected):
                raise HTTPException(status_code=400, detail=localized_message('所选模型不支持当前生成任务'))
            if task_type == AiTaskTypeEnum.reference_image.value:
                self._validate_image_payload({}, selected)
            if task_type == AiTaskTypeEnum.video.value:
                self._validate_video_payload({}, selected)
            return selected
        config = await self.find_active_default(task_type, team_id=team_id)
        if config is None:
            try:
                name = AiTaskTypeEnum(task_type).nickname
            except ValueError:
                name = str(task_type)
            raise HTTPException(
                status_code=404,
                detail=localized_message('请先在「配置」中为「{p1}」启用一个模型', p1=f'{name}'),
            )
        return config

    async def find_active_default(self, task_type: int, team_id: int | None = None) -> AiModelConfig | None:
        """Return the first usable scoped default when this capability is configured."""
        candidates = await resolve_scope_configs(task_type, team_id=team_id)
        for candidate in candidates:
            if task_type == AiTaskTypeEnum.reference_image.value:
                try:
                    self._validate_image_payload({}, candidate)
                except HTTPException:
                    continue
            if task_type == AiTaskTypeEnum.video.value:
                try:
                    self._validate_video_payload({}, candidate)
                except HTTPException:
                    continue
            return candidate
        return None

    async def get_active_with_legacy_fallback(
        self,
        task_type: int,
        legacy_task_type: int,
        team_id: int | None = None,
    ) -> AiModelConfig:
        """优先读取目标能力；未配置时兼容升级前复用的历史能力。"""
        try:
            return await self.get_active(task_type, team_id=team_id)
        except HTTPException as error:
            if error.status_code != 404:
                raise
        return await self.get_active(legacy_task_type, team_id=team_id)

    async def get_configured_for_task(
        self,
        task_type: int,
        config_id: int,
        team_id: int | None = None,
    ) -> AiModelConfig:
        """读取任务创建时使用的配置，不要求它仍处于启用状态。

        新任务只能使用启用配置；已有异步任务即使随后被停用，仍需使用原配置查询结果。
        """
        selected = await self.get(config_id)
        if (
            team_id is not None
            and selected.team_id is not None
            and selected.team_id != team_id
        ):
            raise HTTPException(status_code=400, detail=localized_message('所选模型不可用'))
        if task_type not in self._capabilities(selected):
            raise HTTPException(status_code=400, detail=localized_message('所选模型不支持当前生成任务'))
        if task_type == AiTaskTypeEnum.reference_image.value:
            self._validate_image_payload({}, selected)
        if task_type == AiTaskTypeEnum.video.value:
            self._validate_video_payload({}, selected)
        return selected

    async def get_model_config_source(self, team_id: int) -> str:
        """读取团队的模型配置来源模式。"""
        from auth.models import Team

        team = await Team.get_or_none(id=team_id)
        if team is None:
            raise HTTPException(status_code=404, detail=localized_message('团队不存在'))
        return team.model_config_source

    async def set_model_config_source(self, team_id: int, source: str) -> str:
        """切换团队模型配置来源：official 官方配置 / custom 团队自定义。"""
        from auth.models import Team

        if source not in ("official", "custom"):
            raise HTTPException(status_code=422, detail=localized_message('配置来源必须是 official 或 custom'))
        team = await Team.get_or_none(id=team_id)
        if team is None:
            raise HTTPException(status_code=404, detail=localized_message('团队不存在'))
        team.model_config_source = source
        await team.save(update_fields=["model_config_source", "updated_at"])
        return team.model_config_source


ai_model_config_controller = AiModelConfigController()


class GeneralConfigController:
    """管理应用级单例配置。"""

    async def get(self) -> GeneralConfig:
        default_lang = "zh"
        try:
            from models.system_setting import SystemSetting

            row = await SystemSetting.get_or_none(key="global_config")
            if row and isinstance(row.value, dict) and row.value.get("prompt_language") in ("zh", "en"):
                default_lang = row.value["prompt_language"]
        except Exception:
            pass
        config, _ = await GeneralConfig.get_or_create(
            id=1,
            defaults={"prompt_language": default_lang},
        )
        return config

    async def update(self, obj_in: GeneralConfigUpdate) -> GeneralConfig:
        config = await self.get()
        values = obj_in.model_dump(exclude_unset=True, exclude_none=True)
        config.update_from_dict(values)
        await config.save(update_fields=[*values, "updated_at"])
        if "prompt_language" in values and config.prompt_language in ("zh", "en"):
            try:
                from models.system_setting import SystemSetting

                row = await SystemSetting.get_or_none(key="global_config")
                if row and isinstance(row.value, dict) and row.value.get("prompt_language") != config.prompt_language:
                    row.value = {**row.value, "prompt_language": config.prompt_language}
                    await row.save(update_fields=["value", "updated_at"])
            except Exception:
                pass
        return config

    async def get_prompt_language(self) -> str:
        from services.language import configured_language

        return await configured_language()


general_config_controller = GeneralConfigController()
