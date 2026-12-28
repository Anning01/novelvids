"""Read-only clip estimates, using the same pricing math as settlement."""
from utils.messages import localized_message

from decimal import Decimal, InvalidOperation
import math

from fastapi import HTTPException
from pydantic import BaseModel

from auth.deps import AuthContext
from config import settings
from controllers.config import ai_model_config_controller
from prompts.experience import render_named_references, with_references
from schemas.experience import ExperienceQuoteIn, ExperienceGenerateIn
from services.billing.pricing import (
    compute_image_cost,
    compute_image_token_cost,
    compute_input_image_cost,
    compute_video_cost,
    image_price_tier,
    TOKENS_PER_SECOND,
)
from services.image_generation.capabilities import validate_selection as image_selection
from services.video.capabilities import capabilities_for_config, validate_selection as video_selection
from services.video.reference_media import reference_mention_syntax, select_referenced_media


class ClipQuote(BaseModel):
    estimated_cost: Decimal | None = None
    original_cost: Decimal | None = None
    discount: Decimal | None = None
    discount_description: str | None = None
    available_balance: Decimal | None = None
    shortfall: Decimal | None = None
    currency: str = 'CNY'
    allowed: bool = False
    reason: str = ''
    note: str = ''


def _resolve_tier_key(prices: object, tier: object) -> str | None:
    if not isinstance(prices, dict):
        return None
    if tier in prices:
        return tier
    target = str(tier or '').lower()
    return next((k for k in prices if str(k).lower() == target), None)


def _validate_image_token_pricing(pricing) -> dict:
    if not isinstance(pricing, dict) or pricing.get('type') != 'image' or pricing.get('billing_unit') != 'token':
        raise ValueError(localized_message('当前模型尚未配置该档位价格，请联系管理员'))
    if pricing.get('currency', 'CNY') != 'CNY':
        raise ValueError(localized_message('当前价格币种无法与人民币余额核对，请联系管理员'))
    try:
        out_price = Decimal(str(pricing.get('output_price_per_1m', 0)))
        discount = Decimal(str(pricing['discount'] if pricing.get('discount') is not None else 1))
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError(localized_message('模型价格配置无效，请联系管理员')) from None
    if not out_price.is_finite() or out_price < 0 or not discount.is_finite() or discount <= 0:
        raise ValueError(localized_message('模型价格配置无效，请联系管理员'))
    fee = pricing.get('input_image')
    if fee is not None:
        try:
            unit = Decimal(str(fee['price_per_image']))
            free = Decimal(str(fee.get('first_free', 0)))
        except (InvalidOperation, TypeError, ValueError, KeyError):
            raise ValueError(localized_message('参考图片价格配置无效，请联系管理员')) from None
        if not unit.is_finite() or unit < 0 or not free.is_finite() or free < 0 or free != free.to_integral_value():
            raise ValueError(localized_message('参考图片价格配置无效，请联系管理员'))
    return pricing


def _estimate_single_image_cost(pricing, selected, input_image_count: int = 0) -> tuple[Decimal, Decimal, dict]:
    if isinstance(pricing, dict) and pricing.get('billing_unit') == 'token':
        validated = _validate_image_token_pricing(pricing)
        clarity_upper = str(getattr(selected, 'clarity', '') or '').upper()
        approx_out_tokens = 4096 if clarity_upper == '4K' else 2048 if clarity_upper == '2K' else 1290
        usage = {'input_tokens': 0, 'output_tokens': approx_out_tokens}
        total = compute_image_token_cost(usage, validated) + compute_input_image_cost(input_image_count, validated)
        undiscounted = {**validated, 'discount': 1}
        original = compute_image_token_cost(usage, undiscounted) + compute_input_image_cost(input_image_count, undiscounted)
        return total, original, validated
    tier = image_price_tier(pricing, selected)
    validated = _price(pricing, 'image', tier)
    total = compute_image_cost(1, tier, validated) + compute_input_image_cost(input_image_count, validated)
    undiscounted = {**validated, 'discount': 1}
    original = compute_image_cost(1, tier, undiscounted) + compute_input_image_cost(input_image_count, undiscounted)
    return total, original, validated


def _price(pricing, kind, tier):
    prices = pricing.get('prices') if isinstance(pricing, dict) else None
    tier_key = _resolve_tier_key(prices, tier)
    if not isinstance(pricing, dict) or pricing.get('type') != kind or tier_key is None:
        raise ValueError(localized_message('当前模型尚未配置该档位价格，请联系管理员'))
    if pricing.get('currency', 'CNY') != 'CNY':
        raise ValueError(localized_message('当前价格币种无法与人民币余额核对，请联系管理员'))
    try:
        value = Decimal(str(prices[tier_key]))
        discount = Decimal(str(pricing['discount'] if pricing.get('discount') is not None else 1))
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError(localized_message('模型价格配置无效，请联系管理员')) from None
    if not value.is_finite() or value < 0 or not discount.is_finite() or discount <= 0:
        raise ValueError(localized_message('模型价格配置无效，请联系管理员'))
    fee = pricing.get('input_image')
    if fee is not None:
        try:
            unit = Decimal(str(fee['price_per_image']))
            free = Decimal(str(fee.get('first_free', 0)))
        except (InvalidOperation, TypeError, ValueError, KeyError):
            raise ValueError(localized_message('参考图片价格配置无效，请联系管理员')) from None
        if not unit.is_finite() or unit < 0 or not free.is_finite() or free < 0 or free != free.to_integral_value():
            raise ValueError(localized_message('参考图片价格配置无效，请联系管理员'))
    return pricing


def compile_clip_video_prompt(prompt: str, reference_media, reference_binding: str = 'all') -> str:
    compiled = render_named_references(prompt, {
        item.mention_name: reference_mention_syntax(item.type, item.mention_url or item.url)
        for item in reference_media
        if item.mention_name
    })
    if reference_binding == 'mentions':
        return compiled
    missing = [
        syntax
        for item in reference_media
        if (syntax := reference_mention_syntax(item.type, item.mention_url or item.url)) not in compiled
    ]
    return with_references(compiled, missing)


def resolve_clip_references(payload: ExperienceGenerateIn):
    prompt = compile_clip_video_prompt(payload.prompt, payload.reference_media, payload.reference_binding)
    return select_referenced_media(prompt, payload.reference_media)


async def clip_quote(payload: ExperienceQuoteIn | ExperienceGenerateIn, ctx: AuthContext, *, reference_image_config_id: int | None = None) -> ClipQuote:
    note = localized_message('按当前参数估算，最终按实际用量结算。')
    if payload.mode != 'direct':
        note = localized_message('图片/视频按当前参数估算，助手费用按实际用量另计。')
    quote = ClipQuote(note=note)
    config = await ai_model_config_controller.get_active(4 if payload.task_type == 'video' else 2,
        payload.model_config_id, team_id=ctx.team_id)
    try:
        if payload.task_type == 'video':
            caps = capabilities_for_config(config)
            selected = video_selection(caps, generation_mode='reference', resolution=payload.resolution,
                aspect_ratio=payload.aspect_ratio, duration=payload.duration, output_format=None, generate_audio=None)
            pricing = _price(config.pricing, 'video', selected.resolution)
            if pricing.get('billing_unit') not in {'second', 'per_video'} and str(selected.resolution).lower() not in TOKENS_PER_SECOND:
                raise ValueError(localized_message('当前档位无法计算预计价格，请联系管理员'))
            references = resolve_clip_references(payload)
            videos = [item for item in references if item.type == 'video']
            audios = [item for item in references if item.type == 'audio']
            image_count = sum(item.type == 'image' for item in references) + int(payload.mode == 'reference')
            if caps.max_reference_images is not None and image_count > caps.max_reference_images:
                raise ValueError(localized_message('当前模型最多接收 {p1} 张参考图片', p1=caps.max_reference_images))
            if caps.max_reference_videos is not None and len(videos) > caps.max_reference_videos:
                raise ValueError(localized_message('当前模型最多接收 {p1} 个参考视频', p1=caps.max_reference_videos))
            if caps.max_reference_audios is not None and len(audios) > caps.max_reference_audios:
                if caps.max_reference_audios <= 0:
                    raise ValueError(localized_message('当前模型不支持参考音频'))
                raise ValueError(localized_message('当前模型最多接收 {p1} 段参考音频', p1=caps.max_reference_audios))
            total_audio_seconds = 0.0
            for item in audios:
                if item.duration is not None and math.isfinite(item.duration) and item.duration > 0:
                    aud_max = caps.reference_audio_duration_max
                    if item.duration < caps.reference_audio_duration_min or (aud_max is not None and item.duration > aud_max):
                        raise ValueError(localized_message(
                            '当前模型要求单段参考音频时长为 {p1}-{p3} 秒',
                            p1=caps.reference_audio_duration_min,
                            p3=aud_max if aud_max is not None else '∞',
                        ))
                    total_audio_seconds += item.duration
            if (
                caps.reference_audio_total_duration_max is not None
                and total_audio_seconds > caps.reference_audio_total_duration_max + 0.001
            ):
                raise ValueError(localized_message(
                    '当前模型参考音频总时长不能超过 {p1} 秒',
                    p1=caps.reference_audio_total_duration_max,
                ))
            if pricing.get("billing_unit") != "per_video" and any(item.duration is None or not math.isfinite(item.duration) or item.duration <= 0 for item in videos):
                raise ValueError(localized_message('参考视频时长尚未确认，暂时无法报价'))
            reference_prices = pricing.get('video_reference_prices')
            if videos and reference_prices and pricing.get('reference_video_free') is not True:
                _price({**pricing, 'prices': reference_prices}, 'video', selected.resolution)
            input_seconds = sum(item.duration or 0 for item in videos)
            total = compute_video_cost(payload.duration, selected.resolution, pricing,
                input_video_seconds=input_seconds, has_video_reference=bool(videos),
                input_image_count=image_count)
            pricing_undiscounted = {**pricing, 'discount': 1}
            original_total = compute_video_cost(payload.duration, selected.resolution, pricing_undiscounted,
                input_video_seconds=input_seconds, has_video_reference=bool(videos),
                input_image_count=image_count)
        else:
            selected = image_selection(config, clarity=payload.resolution, aspect_ratio=payload.aspect_ratio,
                output_format=payload.output_format, generation_count=1, frame_count=payload.frame_count, frame_duration_ms=payload.frame_duration_ms)
            references = resolve_clip_references(payload)
            input_image_count = sum(item.type == 'image' for item in references)
            total, original_total, image_pricing = _estimate_single_image_cost(config.pricing, selected, input_image_count)
        if payload.mode == 'reference':
            reference_config = await ai_model_config_controller.get_active(2, reference_image_config_id, team_id=ctx.team_id)
            reference_selection = image_selection(reference_config, clarity=None, aspect_ratio=payload.aspect_ratio,
                output_format='png', generation_count=1)
            reference_total, reference_original, _ = _estimate_single_image_cost(reference_config.pricing, reference_selection, 0)
            total += reference_total
            original_total += reference_original
        if not total.is_finite() or total < 0:
            raise ValueError(localized_message('无法确认预计价格，请联系管理员'))
        target_pricing = pricing if payload.task_type == 'video' else image_pricing
        model_discount = Decimal(str(target_pricing.get('discount') or 1)) if isinstance(target_pricing, dict) else Decimal('1')
        quote.discount = model_discount
        quote.discount_description = target_pricing.get('discount_description') if isinstance(target_pricing, dict) else None
        quote.original_cost = original_total if model_discount < Decimal('1') else total
    except ValueError as error:
        quote.reason = str(error)
        return quote
    except InvalidOperation:
        quote.reason = localized_message('无法确认预计价格，请联系管理员')
        return quote
    quote.estimated_cost = total
    if not settings.AUTH_ENABLED:
        quote.allowed = True
        return quote
    if ctx.team_id is None:
        quote.reason = localized_message('请先切换到要创建作品的团队')
        return quote
    from auth.models import Team, TeamMember
    team = await Team.get_or_none(id=ctx.team_id)
    if team is None:
        raise HTTPException(404, localized_message('团队不存在'))
    balance = Decimal(str(team.balance))
    member = await TeamMember.get_or_none(team_id=ctx.team_id, user_id=ctx.user.id) if ctx.user else None
    remaining = None
    if member and member.cost_limit is not None:
        remaining = max(Decimal('0'), Decimal(str(member.cost_limit)) - Decimal(str(member.total_cost)))
    quote.available_balance = min(balance, remaining) if remaining is not None else balance
    quote.shortfall = max(Decimal('0'), total - quote.available_balance)
    if not ctx.is_super_admin and (member is None or member.role not in ('admin', 'creator')):
        quote.reason = localized_message('当前账号没有创作权限')
    elif balance < total or balance <= 0:
        quote.reason = localized_message('团队余额不足，请先充值')
    elif remaining is not None and (remaining < total or remaining <= 0):
        quote.reason = localized_message('个人消费限额不足，请联系管理员调整')
    else:
        quote.allowed = True
    return quote


async def require_clip_funds(payload: ExperienceGenerateIn, ctx: AuthContext, *, reference_image_config_id: int | None = None) -> None:
    quote = await clip_quote(payload, ctx, reference_image_config_id=reference_image_config_id)
    if not quote.allowed:
        raise HTTPException(402 if quote.estimated_cost is not None and quote.available_balance is not None else 409, quote.reason)
