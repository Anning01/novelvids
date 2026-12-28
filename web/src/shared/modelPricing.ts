import type { ImageGenerationModel, ModelPricing } from '@/types'

export function defaultPricing(category: 'llm' | 'image' | 'video' | 'asr', tiers: string[] = []): ModelPricing {
  if (category === 'llm') {
    return { type: 'text', currency: 'CNY', input_price_per_1m: 0, output_price_per_1m: 0 }
  }
  if (category === 'asr') {
    return { type: 'asr', currency: 'CNY', billing_unit: 'minute', price_per_minute: 0 }
  }
  const prices: Record<string, number> = {}
  tiers.forEach(tier => { prices[tier] = 0 })
  return { type: category === 'image' ? 'image' : 'video', currency: 'CNY', prices }
}

export function pricingTiers(pricing: ModelPricing | null | undefined): string[] {
  return pricing?.prices ? Object.keys(pricing.prices) : []
}

export function matchSupportedOption(supported: readonly string[] | null | undefined, candidate: string | null | undefined): string | undefined {
  if (!supported?.length || !candidate) return undefined
  if (supported.includes(candidate)) return candidate
  const lower = candidate.toLowerCase()
  return supported.find(item => item.toLowerCase() === lower)
}

function lookupTierPrice(prices: Record<string, number> | null | undefined, tier: string | null | undefined): number | undefined {
  if (!prices || !tier) return undefined
  if (Object.hasOwn(prices, tier)) return prices[tier]
  const matchedKey = matchSupportedOption(Object.keys(prices), tier)
  return matchedKey !== undefined ? prices[matchedKey] : undefined
}

export function estimateImageCost(
  pricing: ModelPricing | null | undefined,
  clarity: string | null | undefined,
  count = 1,
  inputCount = 0,
  pixels?: number,
): number {
  if (!pricing || pricing.type !== 'image') return 0
  const mult = pricingDiscount(pricing)
  const applyMult = (v: number) => (mult === 1 ? v : v * mult)
  const input = pricing.input_image
  const fee = input ? Math.max(0, inputCount - input.first_free) * input.price_per_image : 0
  if (pricing.billing_unit === 'token') {
    const normalizedClarity = (clarity ?? '').toUpperCase()
    const approxOutTokens = (normalizedClarity === '4K' ? 4096 : normalizedClarity === '2K' ? 2048 : 1290) * count
    const outCost = ((Number(pricing.output_price_per_1m) || 0) * approxOutTokens) / 1_000_000
    return applyMult(outCost + fee)
  }
  let tier = clarity ?? ''
  if (pricing.billing_unit === 'pixel_tier') {
    if (!pixels) return NaN
    const low = pixels <= 2_610_000
    if ('single_low' in (pricing.prices || {})) tier = low ? 'single_low' : 'single_high'
    else if (pixels <= 4_630_000) tier = low ? 'low' : 'high_capped'
    else return NaN
  }
  const unit = lookupTierPrice(pricing.prices, tier) ?? pricing.prices?.['default'] ?? (pricing.billing_unit === 'pixel_tier' ? NaN : 0)
  return applyMult(unit * count + fee)
}

export function estimateAssetImageCost(
  model: ImageGenerationModel | null, params: { clarity: string; aspectRatio: string; generationCount: number }, inputs: number,
) {
  if (model?.pricing?.type !== 'image') return NaN
  if (model.pricing.billing_unit === 'token') {
    return estimateImageCost(model.pricing, params.clarity, params.generationCount, inputs)
  }
  if (model.pricing.billing_unit !== 'pixel_tier' && lookupTierPrice(model.pricing.prices, params.clarity) == null && model.pricing.prices?.['default'] == null) return NaN
  const caps = model.capabilities
  const clarityKey = (caps?.sizes ? matchSupportedOption(Object.keys(caps.sizes), params.clarity) : undefined) ?? params.clarity
  const size = caps?.sizes?.[clarityKey]?.[caps.aspect_ratios.indexOf(params.aspectRatio)]
  const [width, height] = size?.split('x').map(Number) ?? []
  return estimateImageCost(model?.pricing, params.clarity, params.generationCount, inputs, width && height ? width * height : undefined)
}

export function pricingDiscount(pricing: ModelPricing | null | undefined): number {
  const value = Number(pricing?.discount)
  return value > 0 ? value : 1
}

export function pricingDiscountDescription(pricing: ModelPricing | null | undefined): string {
  return pricing?.discount_description || ''
}

const VIDEO_TOKENS_PER_SECOND: Record<string, number> = {
  '480p': 10044,
  '720p': 21600,
  '768p': 27648,
  '1080p': 48600,
  '2k': 86400,
  '4k': 194400,
}

export function estimateVideoCost(
  pricing: ModelPricing | null | undefined,
  resolution: string | null | undefined,
  durationSeconds = 0,
  hasVideoReference = false,
  inputVideoSeconds = 0,
  inputImageCount = 0,
): number {
  if (!pricing || pricing.type !== 'video') return 0
  const mult = pricingDiscount(pricing)
  const applyMult = (v: number) => (mult === 1 ? v : v * mult)
  const resolutionKey = resolution ?? ''
  const outputPrice = lookupTierPrice(pricing.prices, resolutionKey) ?? 0
  if (pricing.billing_unit === 'per_video') return applyMult(outputPrice)
  const refVideoFree = pricing.reference_video_free === true
  const referencePrice = lookupTierPrice(pricing.video_reference_prices, resolutionKey) ?? outputPrice
  const imageFee = pricing.input_image
    ? applyMult(Math.max(0, Number(inputImageCount || 0) - pricing.input_image.first_free) * pricing.input_image.price_per_image)
    : 0
  if (pricing.billing_unit === 'second') {
    const outputCost = Number(outputPrice || 0) * Number(durationSeconds || 0)
    const billedInputSeconds = pricing.reference_video_rounding === 'nearest_second' ? Math.round(inputVideoSeconds) : inputVideoSeconds
    const inputVideoCost = hasVideoReference && !refVideoFree
      ? Number(referencePrice || 0) * Number(billedInputSeconds || 0)
      : 0
    return applyMult(outputCost + inputVideoCost) + imageFee
  }
  const effectiveHasVideoRef = Boolean(hasVideoReference && !refVideoFree)
  const table = effectiveHasVideoRef ? (pricing.video_reference_prices || pricing.prices) : pricing.prices
  const tokenPrice = lookupTierPrice(table, resolutionKey) ?? 0
  const tokensPerSecond = VIDEO_TOKENS_PER_SECOND[resolutionKey.toLowerCase()] ?? 0
  const billedInputSeconds = effectiveHasVideoRef ? Number(inputVideoSeconds || 0) : 0
  const tokens = tokensPerSecond * (Number(durationSeconds || 0) + billedInputSeconds)
  return applyMult(Number(tokenPrice || 0) * tokens / 1_000_000) + imageFee
}
