
import { tr } from '@/i18n'
import type { Asset, ImageGenerationCapabilities } from '@/types'
import type { ImageAnnotation, WorkbenchNode } from '../types/workbenchTypes'
import { AssetTypeEnum } from '@/types'

export interface AssetWorkbenchConfig {
  modelConfigId: number | null
  generationCount: 1 | 2 | 4
  clarity: string
  resolution: string
  aspectRatio: string
  size: string
  outputFormat: string
  format: string
  digitalHumanAssetId: string
  digitalHumanPreviewUrl: string
}

export interface AssetImageCandidate {
  key: string
  url: string
  thumbnailUrl?: string
  previewUrl?: string
  isMain: boolean
  displayIndex: number
  label?: string
  source?: 'asset' | 'digital_human'
}

export interface AssetImageMediaMetadata {
  source?: 'upload' | 'generation'
  assetTypeExplicit?: boolean
  filename?: string
  originalFilename?: string
  mimeType?: string
  width?: number
  height?: number
  annotations?: ImageAnnotation[]
}

export const ASSET_TYPE_OPTIONS = [
  { value: AssetTypeEnum.PERSON, get label() { return tr('人物') } },
  { value: AssetTypeEnum.ITEM, get label() { return tr('物品') } },
  { value: AssetTypeEnum.SCENE, get label() { return tr('场景') } },
  { value: AssetTypeEnum.PRODUCT, get label() { return tr('商品') } },
  { value: AssetTypeEnum.STYLE, get label() { return tr('风格') } },
] as const

export function assetTypeLabel(type: AssetTypeEnum) {
  return ASSET_TYPE_OPTIONS.find(item => item.value === type)?.label || tr('资产')
}

export const DEFAULT_ASSET_ASPECT_RATIO = '16:9'

const DEFAULT_CONFIG: AssetWorkbenchConfig = {
  modelConfigId: null,
  generationCount: 1,
  resolution: '1K',
  clarity: '1K',
  aspectRatio: DEFAULT_ASSET_ASPECT_RATIO,
  size: '1424x800',
  outputFormat: 'png',
  format: 'PNG',
  digitalHumanAssetId: '',
  digitalHumanPreviewUrl: '',
}

function recordValue(value: unknown): Record<string, unknown> {
  return value && typeof value === 'object' && !Array.isArray(value) ? value as Record<string, unknown> : {}
}

export const REUSABLE_ASSET_PLACEHOLDER_KEY = 'workbench_reusable_placeholder'

export function isReusableAssetPlaceholder(asset: Asset) {
  const metadata = recordValue(asset.metadata)
  if (metadata[REUSABLE_ASSET_PLACEHOLDER_KEY] === true) return true
  return !asset.main_image
    && !asset.description
    && !asset.base_traits
    && /^资产\s+\d+$/.test(asset.canonical_name)
}

export function assetImageMediaMetadata(asset: Pick<Asset, 'metadata'>): AssetImageMediaMetadata {
  const image = recordValue(recordValue(asset.metadata).workbenchImage)
  return {
    source: image.source === 'upload' || image.source === 'generation' ? image.source : undefined,
    assetTypeExplicit: image.assetTypeExplicit === true,
    filename: typeof image.filename === 'string' ? image.filename : undefined,
    originalFilename: typeof image.originalFilename === 'string' ? image.originalFilename : undefined,
    mimeType: typeof image.mimeType === 'string' ? image.mimeType : undefined,
    width: typeof image.width === 'number' && Number.isFinite(image.width) ? image.width : undefined,
    height: typeof image.height === 'number' && Number.isFinite(image.height) ? image.height : undefined,
    annotations: Array.isArray(image.annotations) ? image.annotations as ImageAnnotation[] : [],
  }
}

export function assetVariantView(asset: Asset, variantId?: number): Asset {
  if (variantId === undefined) return asset
  const variant = asset.variants?.find(item => item.id === variantId)
  const metadata = recordValue(variant?.metadata)
  return {
    ...asset,
    description: variant?.description || '',
    base_traits: variant?.base_traits || '',
    main_image: variant?.images[0],
    main_image_thumbnail: variant?.image_thumbnails?.[0],
    main_image_preview: variant?.image_previews?.[0],
    angle_image_1: undefined, angle_image_1_thumbnail: undefined, angle_image_1_preview: undefined,
    angle_image_2: undefined, angle_image_2_thumbnail: undefined, angle_image_2_preview: undefined,
    variants: [],
    metadata: {
      ...recordValue(asset.metadata), ...metadata,
      workbenchImage: recordValue(metadata.workbenchImage),
      selected_image_urls: metadata.selected_image_urls,
      image_gallery: variant?.images || [],
      image_gallery_thumbnails: variant?.image_thumbnails || [],
      image_gallery_previews: variant?.image_previews || [],
    },
  }
}

export function assetNodeKey(assetId: number, variantId?: number) {
  return variantId === undefined ? `asset-${assetId}` : `asset-${assetId}-variant-${variantId}`
}

export function assetForWorkbenchNode(node: Pick<WorkbenchNode, 'data'>): Asset | undefined {
  const asset = node.data.asset as Asset | undefined
  return asset && assetVariantView(asset, typeof node.data.variant_id === 'number' ? node.data.variant_id : undefined)
}

export function patchAssetImageMediaMetadata(
  metadata: Asset['metadata'],
  patch: Partial<AssetImageMediaMetadata>,
): Record<string, unknown> {
  const current = recordValue(metadata)
  const image = recordValue(current.workbenchImage)
  return {
    ...current,
    workbenchImage: {
      ...image,
      ...patch,
    },
  }
}

function validSize(value: unknown): value is string {
  if (typeof value !== 'string') return false
  const match = value.trim().match(/^(\d{2,5})x(\d{2,5})$/)
  return Boolean(match && Number(match[1]) >= 64 && Number(match[2]) >= 64)
}

export function normalizeAssetConfig(asset: Pick<Asset, 'metadata'>, projectDefaults?: { aspectRatio?: string }): AssetWorkbenchConfig {
  const metadata = recordValue(asset.metadata)
  const workbench = recordValue(recordValue(asset.metadata).workbench)
  const modelConfigId = Number(metadata.model_config_id ?? workbench.modelConfigId)
  const resolution = typeof workbench.resolution === 'string' ? workbench.resolution : DEFAULT_CONFIG.resolution
  const clarity = typeof workbench.clarity === 'string' ? workbench.clarity : resolution
  const aspectRatio = typeof workbench.aspectRatio === 'string'
    ? workbench.aspectRatio
    : typeof metadata.aspect_ratio === 'string'
      ? metadata.aspect_ratio
      : projectDefaults?.aspectRatio || DEFAULT_CONFIG.aspectRatio
  const outputFormat = typeof workbench.outputFormat === 'string'
    ? workbench.outputFormat.toLowerCase()
    : typeof workbench.format === 'string'
      ? workbench.format.toLowerCase()
      : DEFAULT_CONFIG.outputFormat
  return {
    modelConfigId: Number.isInteger(modelConfigId) && modelConfigId > 0 ? modelConfigId : null,
    generationCount: 1,
    resolution,
    clarity,
    aspectRatio,
    size: validSize(workbench.size) ? workbench.size.trim() : DEFAULT_CONFIG.size,
    outputFormat,
    format: outputFormat.toUpperCase(),
    digitalHumanAssetId: typeof workbench.digitalHumanAssetId === 'string' ? workbench.digitalHumanAssetId : '',
    digitalHumanPreviewUrl: typeof workbench.digitalHumanPreviewUrl === 'string' ? workbench.digitalHumanPreviewUrl : '',
  }
}

export function imageGenerationParameters(config: AssetWorkbenchConfig, caps?: ImageGenerationCapabilities) {
  const { clarity, aspectRatio, outputFormat, generationCount } = config
  if (!caps) return { clarity, aspectRatio, outputFormat, generationCount }
  const format = caps.output_formats.includes(outputFormat) ? outputFormat : caps.default_output_format
  const clarities = caps.clarities_by_format?.[format] ?? caps.clarities
  const defaultClarity = clarities.includes(caps.default_clarity) ? caps.default_clarity : clarities[0]!
  return {
    clarity: clarities.includes(clarity) ? clarity : defaultClarity,
    aspectRatio: caps.aspect_ratios.includes(aspectRatio) ? aspectRatio : caps.default_aspect_ratio,
    outputFormat: format,
    generationCount: caps.generation_counts.includes(generationCount) ? generationCount : caps.default_generation_count,
  }
}

export function patchAssetWorkbenchConfig(
  metadata: Asset['metadata'],
  config: AssetWorkbenchConfig,
): Record<string, unknown> {
  const normalizedConfig = { ...config, generationCount: 1 as const }
  return {
    ...recordValue(metadata),
    model_config_id: config.modelConfigId,
    clarity: config.clarity,
    resolution: config.clarity,
    aspect_ratio: config.aspectRatio,
    output_format: config.outputFormat,
    generation_count: 1,
    workbench: normalizedConfig,
  }
}

export function assetImageCandidates(asset: Asset): AssetImageCandidate[] {
  const baseValues: Array<[AssetImageCandidate['key'], string | undefined, string?, string?, string?]> = asset.angle_image_1 || asset.angle_image_2
    ? [
        ['angle_image_1', asset.angle_image_1, undefined, asset.angle_image_1_thumbnail || undefined, asset.angle_image_1_preview || undefined],
        ['angle_image_2', asset.angle_image_2, undefined, asset.angle_image_2_thumbnail || undefined, asset.angle_image_2_preview || undefined],
        ['main_image', asset.main_image, undefined, asset.main_image_thumbnail || undefined, asset.main_image_preview || undefined],
      ]
    : [[
        'main_image',
        asset.main_image,
        undefined,
        asset.main_image_thumbnail || undefined,
        asset.main_image_preview || undefined,
      ]]
  const metadata = recordValue(asset.metadata)
  const gallery = Array.isArray(metadata.image_gallery)
    ? metadata.image_gallery as unknown[]
    : []
  const galleryThumbnails = Array.isArray(metadata.image_gallery_thumbnails)
    ? metadata.image_gallery_thumbnails as unknown[]
    : []
  const galleryPreviews = Array.isArray(metadata.image_gallery_previews)
    ? metadata.image_gallery_previews as unknown[]
    : []
  const values: Array<[string, string | undefined, string?, string?, string?]> = [
    ...baseValues,
    ...gallery.flatMap((url, index) => typeof url === 'string'
      ? [[
          `gallery-${index}`,
          url,
          tr('生成图 {p0}', { p0: index + 1 }),
          typeof galleryThumbnails[index] === 'string' ? galleryThumbnails[index] : undefined,
          typeof galleryPreviews[index] === 'string' ? galleryPreviews[index] : undefined,
        ] as [string, string, string, string?, string?]]
      : []),
    ...(asset.variants || []).flatMap(variant => variant.images.map((url, index): [string, string, string, string?, string?] => [
      `variant-${variant.id}-${index}`,
      url,
      variant.name,
      variant.image_thumbnails?.[index] || undefined,
      variant.image_previews?.[index] || undefined,
    ])),
  ]
  const seen = new Set<string>()
  return values.flatMap(([key, url, label, thumbnailUrl, previewUrl]) => {
    if (!url || seen.has(url)) return []
    seen.add(url)
    return [{
      key,
      url,
      ...(thumbnailUrl ? { thumbnailUrl } : {}),
      ...(previewUrl ? { previewUrl } : {}),
      ...(label ? { label } : {}),
      isMain: url === asset.main_image,
      displayIndex: seen.size - 1,
      source: 'asset' as const,
    }]
  })
}

export function assetSelectedImageCandidates(asset: Asset): AssetImageCandidate[] {
  const candidates = assetImageCandidates(asset)
  const selectedValue = recordValue(asset.metadata).selected_image_urls
  if (!Array.isArray(selectedValue)) {
    const primary = candidates.find(candidate => candidate.isMain)
    return primary ? [primary] : candidates.slice(0, 1)
  }
  const selected = new Set(selectedValue.filter((value): value is string => typeof value === 'string' && Boolean(value.trim())))
  return candidates.filter(candidate => selected.has(candidate.url.trim()))
}
