import type { ModelPricing } from '@/types'

export type DiscountTone = 'emerald' | 'sky' | 'amber' | 'neutral'
export type PopularityTone = 'hot' | 'popular' | 'recommended'

export interface PricingToken {
  kind: 'amount' | 'official' | 'sep' | 'text'
  text: string
}

export interface GroupedModelLike {
  id?: number
  config_id?: number
  name?: string | null
  model?: string | null
  pricing?: ModelPricing | Record<string, unknown> | null
  group_id?: number | null
  group_key?: string | null
  group_name?: string | null
  group_multiplier?: number | null
  group_description?: string | null
  is_default?: boolean
  sort_order?: number | null
  popularity_tag?: string | null
}

export interface GroupedOptionMeta {
  value: string
  label: string
  sublabel?: string
  searchKeywords?: string
  groupKey?: string
  groupName?: string
  groupPillLabel?: string
  groupBadge?: string
  discountBadge?: string
  discountTone?: DiscountTone
  discountSort?: number
  billingModeBadge?: string
  pricingDetail?: string
  perkNote?: string
  priceBadge?: string
  isDefault?: boolean
  popularityBadge?: string
  popularityTone?: PopularityTone
}

export interface GroupedWorkbenchOptionMeta {
  value: number
  label: string
  description?: string
  searchKeywords?: string
  groupKey?: string
  groupName?: string
  groupPillLabel?: string
  discountBadge?: string
  discountTone?: DiscountTone
  discountSort?: number
  billingModeBadge?: string
  pricingDetail?: string
  perkNote?: string
  priceBadge?: string
  isDefault?: boolean
  popularityBadge?: string
  popularityTone?: PopularityTone
}

const IMAGE_TIER_ORDER = ['512', '1k', '1.5k', '2k', '3k', '4k']
const VIDEO_TIER_ORDER = ['360p', '480p', '540p', '720p', '768p', '1080p', '1440p', '2k', '2160p', '4k']
const OFFICIAL_PRICE_RE = /¥([0-9.]+)(?:\/(?:张|秒|条|分钟|百万Token))?\s*[（(]官价\s*¥([0-9.]+)[^）)]*[）)]/g
const PRICING_TOKEN_RE = /(¥[0-9.]+(?:\/(?:张|秒|条|分钟|百万Token))?|公测免费|免费|[（(]官价[^）)]+[）)]|\s*｜\s*)/g

function fmtNum(v: number): string {
  if (!Number.isFinite(v) || v === 0) return '0'
  if (v >= 10) return Number(v.toFixed(2)).toString()
  if (v >= 1) return Number(v.toFixed(3)).toString()
  return Number(v.toFixed(4)).toString()
}

function normalizeTierDisplay(key: string): string {
  const lower = key.trim().toLowerCase()
  if (lower.endsWith('p')) return lower
  if (lower.endsWith('k')) return lower.toUpperCase()
  return key.trim()
}

function tierRank(key: string, order: string[]): number {
  const idx = order.indexOf(key.trim().toLowerCase())
  return idx === -1 ? 999 : idx
}

export function extractOfficialPriceMap(groupDescription?: string | null): Map<string, string> {
  const map = new Map<string, string>()
  if (!groupDescription) return map
  for (const match of groupDescription.matchAll(OFFICIAL_PRICE_RE)) {
    const cur = Number(match[1])
    const off = match[2]
    if (Number.isFinite(cur) && off) {
      map.set(cur.toFixed(4), `¥${off}`)
    }
  }
  return map
}

function formatCoalescedTiers(
  entries: Array<readonly [string, number]>,
  unit: string,
  order: string[],
  officialMap: Map<string, string>,
): string {
  const sorted = [...entries].sort((a, b) => {
    const rDiff = tierRank(a[0], order) - tierRank(b[0], order)
    return rDiff !== 0 ? rDiff : a[1] - b[1]
  })
  const groups: Array<{ tiers: string[]; price: number }> = []
  for (const [rawTier, price] of sorted) {
    const tier = normalizeTierDisplay(rawTier)
    const existing = groups.find(g => Math.abs(g.price - price) < 1e-6)
    if (existing) {
      if (!existing.tiers.includes(tier)) existing.tiers.push(tier)
    } else {
      groups.push({ tiers: [tier], price })
    }
  }
  return groups
    .map(g => {
      const off = officialMap.get(g.price.toFixed(4))
      const priceText = `¥${fmtNum(g.price)}${unit}${off ? ` (官价${off})` : ''}`
      return `${g.tiers.join('/')} ${priceText}`
    })
    .join(' ｜ ')
}

function isFreePricing(raw?: ModelPricing | Record<string, unknown> | null): boolean {
  if (!raw || typeof raw !== 'object') return false
  const p = raw as ModelPricing
  if (p.type === 'text') {
    const hasFields = p.input_price_per_1m !== undefined || p.output_price_per_1m !== undefined
    return hasFields && (Number(p.input_price_per_1m) || 0) === 0 && (Number(p.output_price_per_1m) || 0) === 0
  }
  if (p.type === 'voice_design' || p.type === 'remove_watermark' || p.type === 'remove_subtitles') {
    return typeof p.price_per_second === 'number' && p.price_per_second === 0
  }
  if (p.type === 'audio_enhancement' || p.type === 'drama_dubbing') {
    return typeof p.price_per_minute === 'number' && p.price_per_minute === 0
  }
  return false
}

export function extractDiscountMeta(item: GroupedModelLike): {
  badge: string
  shortBadge: string
  tone: DiscountTone
  sort: number
} | null {
  const groupName = (item.group_name || '').trim()
  const mult = item.group_multiplier
  const rawPricing = item.pricing as ModelPricing | undefined

  if (isFreePricing(item.pricing) || groupName.includes('官方免费')) {
    return { badge: '官方免费', shortBadge: '免费', tone: 'emerald', sort: 0 }
  }

  // Only show 官方X折 when the group title itself explicitly declares a verified CNY official discount
  // (e.g. 生图 / 按秒视频 / DeepSeek 人民币渠道). Token multiplier groups (#03..#20, #22) must show their true 0.075x 倍率!
  const zheMatch = groupName.match(/官方\s*([0-9.]+)\s*折/)
  if (zheMatch?.[1]) {
    const zhe = Number(zheMatch[1])
    const tone: DiscountTone = zhe <= 2 ? 'emerald' : zhe <= 5 ? 'sky' : 'amber'
    const sort = typeof mult === 'number' && Number.isFinite(mult) && mult > 0 ? mult : zhe / 10
    return { badge: `官方${zheMatch[1]}折`, shortBadge: `${zheMatch[1]}折`, tone, sort }
  }

  if (groupName.includes('官方直连')) {
    return { badge: '官方直连', shortBadge: '直连', tone: 'neutral', sort: 1 }
  }

  if (typeof mult === 'number' && Number.isFinite(mult) && mult > 0) {
    const mStr = Number(mult.toFixed(4)).toString()
    const tone: DiscountTone = mult <= 0.2 ? 'emerald' : mult <= 0.5 ? 'sky' : mult < 1 ? 'amber' : 'neutral'
    return {
      badge: `${mStr}x 倍率`,
      shortBadge: `${mStr}x`,
      tone,
      sort: mult,
    }
  }

  if (rawPricing && typeof rawPricing.discount === 'number' && rawPricing.discount > 0 && rawPricing.discount < 1) {
    const zhe = Number((rawPricing.discount * 10).toFixed(2))
    const tone: DiscountTone = zhe <= 2 ? 'emerald' : zhe <= 5 ? 'sky' : 'amber'
    return { badge: `${zhe}折`, shortBadge: `${zhe}折`, tone, sort: rawPricing.discount }
  }

  if (item.pricing && typeof item.pricing === 'object' && Object.keys(item.pricing).length > 0) {
    return { badge: '直连原价', shortBadge: '直连', tone: 'neutral', sort: 1 }
  }

  return null
}

export function formatDetailedModelPricing(
  raw?: ModelPricing | Record<string, unknown> | null,
  groupDescription?: string | null,
): { billingModeBadge: string; pricingDetail: string; summaryBadge: string } {
  if (!raw || typeof raw !== 'object') {
    return { billingModeBadge: '', pricingDetail: '', summaryBadge: '' }
  }
  const p = raw as ModelPricing
  const mult = typeof p.discount === 'number' && p.discount > 0 ? p.discount : 1
  const officialMap = extractOfficialPriceMap(groupDescription)
  const withOff = (val: number, unit: string) => {
    const off = officialMap.get(val.toFixed(4))
    return `¥${fmtNum(val)}${unit}${off ? ` (官价${off})` : ''}`
  }

  if (p.type === 'text') {
    const inP = (Number(p.input_price_per_1m) || 0) * mult
    const outP = (Number(p.output_price_per_1m) || 0) * mult
    const cacheP = p.cache_input_price_per_1m !== undefined ? (Number(p.cache_input_price_per_1m) || 0) * mult : 0
    if (inP === 0 && outP === 0) {
      return { billingModeBadge: '按Token', pricingDetail: '免费 ¥0/百万Token', summaryBadge: '免费 ¥0' }
    }
    const parts = [`输入 ${withOff(inP, '')}`, `输出 ${withOff(outP, '/百万Token')}`]
    if (cacheP > 0) parts.push(`缓存 ¥${fmtNum(cacheP)}`)
    return {
      billingModeBadge: '按Token',
      pricingDetail: parts.join(' ｜ '),
      summaryBadge: `¥${fmtNum(inP)} / ¥${fmtNum(outP)} /百万Token`,
    }
  }

  if (p.type === 'image' && p.billing_unit === 'token') {
    const inP = (Number(p.input_price_per_1m) || 0) * mult
    const outP = (Number(p.output_price_per_1m) || 0) * mult
    const cacheP = p.cache_input_price_per_1m !== undefined ? (Number(p.cache_input_price_per_1m) || 0) * mult : 0
    const parts = [`输入 ${withOff(inP, '')}`, `输出 ${withOff(outP, '/百万Token')}`]
    if (cacheP > 0) parts.push(`缓存 ¥${fmtNum(cacheP)}`)
    return {
      billingModeBadge: '按Token',
      pricingDetail: parts.join(' ｜ '),
      summaryBadge: `¥${fmtNum(inP)} / ¥${fmtNum(outP)} /百万Token`,
    }
  }

  if (p.type === 'image' && p.prices) {
    const entries = Object.entries(p.prices)
      .map(([k, v]) => [k, (Number(v) || 0) * mult] as const)
      .filter(([, v]) => Number.isFinite(v))
    if (!entries.length) return { billingModeBadge: '', pricingDetail: '', summaryBadge: '' }
    const vals = entries.map(([, v]) => v)
    const minV = Math.min(...vals)
    const maxV = Math.max(...vals)
    const summaryBadge = minV === maxV ? `¥${fmtNum(minV)}/张` : `¥${fmtNum(minV)}~${fmtNum(maxV)}/张`
    return {
      billingModeBadge: '按张计费',
      pricingDetail: formatCoalescedTiers(entries, '/张', IMAGE_TIER_ORDER, officialMap),
      summaryBadge,
    }
  }

  if (p.type === 'video' && p.prices) {
    const unit = p.billing_unit === 'second' ? '/秒' : p.billing_unit === 'per_video' ? '/条' : '/百万Token'
    const billingModeBadge = p.billing_unit === 'second'
      ? '按秒计费'
      : p.billing_unit === 'per_video'
        ? '按条一口价'
        : '按Token'
    const entries = Object.entries(p.prices)
      .map(([k, v]) => [k, (Number(v) || 0) * mult] as const)
      .filter(([, v]) => Number.isFinite(v))
    if (!entries.length) return { billingModeBadge: '', pricingDetail: '', summaryBadge: '' }
    const preferred = p.prices['720p'] ?? p.prices['720P'] ?? p.prices['768p'] ?? p.prices['768P'] ?? entries[0]![1] / mult
    const tierKey = p.prices['720p'] !== undefined || p.prices['720P'] !== undefined
      ? '720p'
      : p.prices['768p'] !== undefined || p.prices['768P'] !== undefined
        ? '768p'
        : normalizeTierDisplay(entries[0]![0])
    const summaryBadge = entries.length === 1
      ? `¥${fmtNum(Number(preferred) * mult)}${unit}`
      : `${tierKey} ¥${fmtNum(Number(preferred) * mult)}${unit}`
    return {
      billingModeBadge,
      pricingDetail: formatCoalescedTiers(entries, unit, VIDEO_TIER_ORDER, officialMap),
      summaryBadge,
    }
  }

  if ((p.type === 'voice_design' || p.type === 'remove_watermark' || p.type === 'remove_subtitles') && typeof p.price_per_second === 'number') {
    const v = p.price_per_second * mult
    const summaryBadge = v === 0 ? '免费 ¥0/秒' : `¥${fmtNum(v)}/秒`
    return {
      billingModeBadge: '按秒计费',
      pricingDetail: v === 0 ? '公测免费 ¥0/秒' : withOff(v, '/秒'),
      summaryBadge,
    }
  }

  if ((p.type === 'asr' || p.type === 'audio_enhancement' || p.type === 'drama_dubbing') && typeof p.price_per_minute === 'number') {
    const v = p.price_per_minute * mult
    return {
      billingModeBadge: '按分钟',
      pricingDetail: withOff(v, '/分钟'),
      summaryBadge: `¥${fmtNum(v)}/分钟`,
    }
  }

  if (p.type === 'media_processing' && Array.isArray(p.tiers) && p.tiers.length) {
    const byShortSide = new Map<number, number>()
    for (const t of p.tiers) {
      const price = Number(t.price) * mult
      const side = Number(t.short_side_max)
      if (!Number.isFinite(price) || price <= 0) continue
      const prev = byShortSide.get(side)
      if (prev === undefined || price < prev) byShortSide.set(side, price)
    }
    const prices = [...byShortSide.values()]
    if (prices.length) {
      const sideLabel = (s: number) => (s <= 720 ? '720p' : s <= 1080 ? '1080p' : s <= 1440 ? '2K' : '4K')
      const tierText = [...byShortSide.entries()]
        .sort((a, b) => a[0] - b[0])
        .map(([side, pr]) => `${sideLabel(side)} ¥${fmtNum(pr)}/分钟起`)
        .join(' ｜ ')
      return {
        billingModeBadge: '按分钟',
        pricingDetail: tierText,
        summaryBadge: `¥${fmtNum(Math.min(...prices))}~${fmtNum(Math.max(...prices))}/分钟`,
      }
    }
  }

  return { billingModeBadge: '', pricingDetail: '', summaryBadge: '' }
}

export function formatModelPricingSummary(raw?: ModelPricing | Record<string, unknown> | null): string {
  return formatDetailedModelPricing(raw).summaryBadge
}

export function extractPerkNote(
  raw?: ModelPricing | Record<string, unknown> | null,
  groupDescription?: string | null,
): string {
  const perks: string[] = []
  const desc = groupDescription || ''
  const freeImgMatch = desc.match(/前\s*(\d+)\s*张参考图免费/)
  if (freeImgMatch?.[1]) {
    perks.push(`前${freeImgMatch[1]}张参考图免费`)
  } else if (raw && typeof raw === 'object') {
    const inputImg = (raw as { input_image?: { first_free?: number } }).input_image
    if (typeof inputImg?.first_free === 'number' && inputImg.first_free > 1) {
      perks.push(`前${inputImg.first_free}张参考图免费`)
    }
  }
  const refVideoFree = Boolean(raw && typeof raw === 'object' && (raw as ModelPricing).reference_video_free === true)
  if (refVideoFree || desc.includes('参考视频不额外加价') || desc.includes('参考视频不加价')) {
    perks.push('参考视频不加价')
  }
  if (desc.includes('不降智')) {
    perks.push('原生不降智')
  }
  const cacheMatch = desc.match(/(\d+%\+\s*高缓存命中)/)
  if (cacheMatch?.[1] && perks.length < 2) {
    perks.push(cacheMatch[1].replace(/\s+/g, ''))
  }
  return perks.slice(0, 2).join(' · ')
}

export function tokenizePricingDetail(detail?: string | null): PricingToken[] {
  if (!detail) return []
  const tokens: PricingToken[] = []
  let lastIdx = 0
  for (const match of detail.matchAll(PRICING_TOKEN_RE)) {
    const idx = match.index ?? 0
    if (idx > lastIdx) {
      tokens.push({ kind: 'text', text: detail.slice(lastIdx, idx) })
    }
    const val = match[0]
    if (val.includes('｜')) {
      tokens.push({ kind: 'sep', text: ' ｜ ' })
    } else if (val.startsWith('(') || val.startsWith('（')) {
      tokens.push({ kind: 'official', text: val })
    } else {
      tokens.push({ kind: 'amount', text: val })
    }
    lastIdx = idx + val.length
  }
  if (lastIdx < detail.length) {
    tokens.push({ kind: 'text', text: detail.slice(lastIdx) })
  }
  return tokens
}

export function formatGroupShortName(groupName?: string | null): string {
  if (!groupName) return ''
  return groupName
    .replace(/（官方[^）]*）/g, '')
    .replace(/\s*·\s*按(秒|张|分钟|量)[^·]*/g, '')
    .trim()
}

export function formatGroupRateBadge(groupName?: string | null, groupMultiplier?: number | null): string {
  const gn = (groupName || '').trim()
  if (gn.includes('官方免费')) return '官方免费'
  if (typeof groupMultiplier === 'number' && Number.isFinite(groupMultiplier) && groupMultiplier > 0) {
    if (groupMultiplier === 1 && gn.includes('官方直连')) return '1x 官方直连'
    return `${Number(groupMultiplier.toFixed(4))}x 倍率`
  }
  const zheMatch = gn.match(/官方\s*([0-9.]+)\s*折/)
  if (zheMatch?.[1]) return `官方${zheMatch[1]}折`
  return ''
}

export function formatPopularityBadge(tag?: string | null): { label: string; tone: PopularityTone } | null {
  const normalized = (tag || '').trim().toLowerCase()
  if (!normalized) return null
  if (normalized === 'hot' || normalized === '热门') {
    return { label: '🔥 热门', tone: 'hot' }
  }
  if (normalized === 'popular' || normalized === '常用') {
    return { label: '常用', tone: 'popular' }
  }
  if (normalized === 'recommended' || normalized === '推荐') {
    return { label: '推荐', tone: 'recommended' }
  }
  return null
}

export function toGroupedSelectOption(item: GroupedModelLike, fallbackLabel = ''): GroupedOptionMeta {
  const id = item.config_id ?? item.id ?? ''
  const rawName = (item.name || item.model || fallbackLabel).trim()
  const modelId = (item.model || '').trim()
  const groupName = (item.group_name || '').trim()
  const rawGroupKey = (item.group_key || (item.group_id ? `grp-${item.group_id}` : '')).trim()
  const groupKey = rawGroupKey === 'default' && !groupName ? '' : rawGroupKey
  const discountMeta = extractDiscountMeta(item)
  const popularityMeta = formatPopularityBadge(item.popularity_tag)
  const { billingModeBadge, pricingDetail, summaryBadge } = formatDetailedModelPricing(item.pricing, item.group_description)
  const perkNote = extractPerkNote(item.pricing, item.group_description)
  const shortGroup = formatGroupShortName(groupName) || groupName
  const resolvedGroupName = shortGroup || (summaryBadge ? '直连渠道' : '')
  const groupPillLabel = resolvedGroupName
    ? (discountMeta?.shortBadge && !resolvedGroupName.includes(discountMeta.shortBadge)
      ? `${resolvedGroupName} · ${discountMeta.shortBadge}`
      : resolvedGroupName)
    : ''
  const hasRichMeta = Boolean(groupKey || resolvedGroupName || summaryBadge || pricingDetail || item.is_default || popularityMeta)

  if (!hasRichMeta) {
    return {
      value: String(id),
      label: rawName,
    }
  }

  return {
    value: String(id),
    label: rawName,
    ...(modelId && modelId !== rawName ? { searchKeywords: modelId } : {}),
    ...(groupKey ? { groupKey } : (resolvedGroupName ? { groupKey: 'direct-config' } : {})),
    ...(resolvedGroupName ? { groupName: resolvedGroupName } : {}),
    ...(groupPillLabel ? { groupPillLabel } : {}),
    ...(discountMeta ? {
      groupBadge: discountMeta.badge,
      discountBadge: discountMeta.badge,
      discountTone: discountMeta.tone,
      discountSort: discountMeta.sort,
    } : {}),
    ...(billingModeBadge ? { billingModeBadge } : {}),
    ...(pricingDetail ? { pricingDetail } : {}),
    ...(perkNote ? { perkNote } : {}),
    ...(summaryBadge ? { priceBadge: summaryBadge } : {}),
    ...(item.is_default ? { isDefault: true } : {}),
    ...(popularityMeta ? { popularityBadge: popularityMeta.label, popularityTone: popularityMeta.tone } : {}),
  }
}

export function toGroupedWorkbenchOption(item: GroupedModelLike): GroupedWorkbenchOptionMeta {
  const id = Number(item.config_id ?? item.id ?? 0)
  const rawName = (item.name || item.model || '').trim()
  const modelId = (item.model || '').trim()
  const groupName = (item.group_name || '').trim()
  const rawGroupKey = (item.group_key || (item.group_id ? `grp-${item.group_id}` : '')).trim()
  const groupKey = rawGroupKey === 'default' && !groupName ? '' : rawGroupKey
  const discountMeta = extractDiscountMeta(item)
  const popularityMeta = formatPopularityBadge(item.popularity_tag)
  const { billingModeBadge, pricingDetail, summaryBadge } = formatDetailedModelPricing(item.pricing, item.group_description)
  const perkNote = extractPerkNote(item.pricing, item.group_description)
  const shortGroup = formatGroupShortName(groupName) || groupName
  const resolvedGroupName = shortGroup || (summaryBadge ? '直连渠道' : '')
  const groupPillLabel = resolvedGroupName
    ? (discountMeta?.shortBadge && !resolvedGroupName.includes(discountMeta.shortBadge)
      ? `${resolvedGroupName} · ${discountMeta.shortBadge}`
      : resolvedGroupName)
    : ''
  const parts = [discountMeta?.badge, billingModeBadge, pricingDetail || summaryBadge, resolvedGroupName].filter(Boolean)

  return {
    value: id,
    label: rawName,
    ...(parts.length ? { description: parts.join(' · ') } : {}),
    ...(modelId && modelId !== rawName ? { searchKeywords: modelId } : {}),
    ...(groupKey ? { groupKey } : (resolvedGroupName ? { groupKey: 'direct-config' } : {})),
    ...(resolvedGroupName ? { groupName: resolvedGroupName } : {}),
    ...(groupPillLabel ? { groupPillLabel } : {}),
    ...(discountMeta ? {
      discountBadge: discountMeta.badge,
      discountTone: discountMeta.tone,
      discountSort: discountMeta.sort,
    } : {}),
    ...(billingModeBadge ? { billingModeBadge } : {}),
    ...(pricingDetail ? { pricingDetail } : {}),
    ...(perkNote ? { perkNote } : {}),
    ...(summaryBadge ? { priceBadge: summaryBadge } : {}),
    ...(item.is_default ? { isDefault: true } : {}),
    ...(popularityMeta ? { popularityBadge: popularityMeta.label, popularityTone: popularityMeta.tone } : {}),
  }
}
