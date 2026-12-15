import { tr } from '@/i18n'
import type { VisualStyleCategory, VisualStyleItem } from '@/types'

interface BuiltinStyleSeed {
  key: string
  label: string
  category: Exclude<VisualStyleCategory, 'custom' | 'auto'>
}

const BUILTIN_STYLE_SEEDS: BuiltinStyleSeed[] = [
  { key: 'realistic-general', label: '写实通用', category: 'realistic' },
  { key: 'realistic-urban', label: '写实都市', category: 'realistic' },
  { key: 'realistic-cinematic', label: '写实电影感', category: 'realistic' },
  { key: 'realistic-ancient-elegant', label: '古韵写实雅致风', category: 'realistic' },
  { key: 'realistic-ancient-romance', label: '古偶唯美柔光', category: 'realistic' },
  { key: 'realistic-palace-intrigue', label: '宫斗权谋冷峻风', category: 'realistic' },
  { key: 'realistic-suspense-cool', label: '国产悬疑冷调风', category: 'realistic' },
  { key: 'realistic-kdrama-urban', label: '韩剧都市柔光', category: 'realistic' },
  { key: 'realistic-american', label: '美式真人通用', category: 'realistic' },
  { key: 'realistic-retro-hollywood', label: '美式复古好莱坞', category: 'realistic' },
  { key: 'realistic-90s-rural', label: '90年代中国农村电影', category: 'realistic' },
  { key: 'chinese-3d', label: '3D写实国风', category: '3d' },
  { key: 'xianxia-3d', label: '3D仙侠', category: '3d' },
  { key: 'urban-3d', label: '3D都市动画', category: '3d' },
  { key: 'cg', label: 'CG风格', category: '3d' },
  { key: 'cartoon-3d', label: '3D卡通', category: '3d' },
  { key: 'cyberpunk-cg', label: 'CG赛博朋克', category: '3d' },
  { key: 'anime-japanese', label: '2D日漫', category: '2d' },
  { key: 'manhwa-urban', label: '2D韩漫都市', category: '2d' },
  { key: 'manhwa-2d', label: '2D韩漫', category: '2d' },
  { key: 'otome-2d', label: '2D乙女', category: '2d' },
  { key: 'chinese-animation-2d', label: '2D国漫', category: '2d' },
  { key: 'gongbi', label: '工笔画', category: '2d' },
]

export function builtinStyleMedia(key: string): { thumbnailUrl: string; featureImageUrls: string[] } {
  const base = `/style-library/${key}`
  const charUrl = `${base}/char.webp`
  return {
    thumbnailUrl: charUrl,
    featureImageUrls: [charUrl, `${base}/scene.webp`, `${base}/prop.webp`],
  }
}

const BUILTIN_LOOKUP = new Map<string, BuiltinStyleSeed>(
  BUILTIN_STYLE_SEEDS.map(seed => [seed.key, seed]),
)

export function createFallbackVisualStyles(): VisualStyleItem[] {
  return BUILTIN_STYLE_SEEDS.map(seed => {
    const media = builtinStyleMedia(seed.key)
    return {
      key: seed.key,
      get label() { return tr(seed.label) },
      category: seed.category,
      source: 'system',
      thumbnail_url: media.thumbnailUrl,
      feature_image_urls: media.featureImageUrls,
    }
  })
}

export function normalizeVisualStyles(items: VisualStyleItem[] | undefined | null): VisualStyleItem[] {
  if (!items || !items.length) return createFallbackVisualStyles()
  return items.map(item => {
    if (item.key === 'auto') {
      return {
        ...item,
        category: 'auto',
        source: 'system',
        thumbnail_url: '',
        feature_image_urls: [],
      }
    }
    const isCustom = item.source === 'custom' || item.category === 'custom' || item.key.startsWith('custom:')
    if (isCustom) {
      const parsedId = item.id ?? (item.key.startsWith('custom:') ? Number(item.key.slice('custom:'.length)) || undefined : undefined)
      const features = (item.feature_image_urls ?? []).filter(Boolean)
      return {
        ...item,
        id: parsedId,
        category: 'custom',
        source: 'custom',
        thumbnail_url: item.thumbnail_url || features[0] || '',
        feature_image_urls: features,
      }
    }
    const seed = BUILTIN_LOOKUP.get(item.key)
    const fallbackMedia = seed ? builtinStyleMedia(item.key) : { thumbnailUrl: '', featureImageUrls: [] }
    const features = item.feature_image_urls?.length ? item.feature_image_urls : fallbackMedia.featureImageUrls
    return {
      ...item,
      category: item.category ?? seed?.category ?? 'realistic',
      source: item.source ?? 'system',
      thumbnail_url: item.thumbnail_url || fallbackMedia.thumbnailUrl,
      feature_image_urls: features,
    }
  })
}
