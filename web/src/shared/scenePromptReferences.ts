
import { tr } from '@/i18n'
import type { VideoInputImageReference, VideoReferenceMedia } from '@/types'
import { extractMentionedReferenceNames } from './referenceMediaNaming'

const BRACED_ASSET_MENTION_PATTERN = /@\{([^}]+)\}/gu

export interface VideoInputAssetImageSource {
  assetId: number
  variantId?: number | null
  label: string
  mentionNames: string[]
  imageUrls: string[]
}

export function videoReferenceMentionSyntax(reference: Pick<VideoReferenceMedia, 'type' | 'url' | 'mention_url'>) {
  const label = reference.type === 'image' ? '参考图片' : reference.type === 'audio' ? '参考音频' : '参考视频'
  return `@{${label}:${encodeURIComponent(reference.mention_url || reference.url)}}`
}

export function referencedVideoMedia(prompt: string, media: VideoReferenceMedia[]) {
  const seen = new Set<string>()
  return media.filter((reference) => {
    const identity = `${reference.type}:${reference.url}`
    const mentionName = reference.mention_name || (reference.type === 'audio' ? reference.name : undefined)
    const hasNamedMention = Boolean(mentionName && extractMentionedReferenceNames(prompt, [mentionName]).length > 0)
    if (seen.has(identity) || (!prompt.includes(videoReferenceMentionSyntax(reference)) && !hasNamedMention)) return false
    seen.add(identity)
    return true
  })
}

/**
 * 按视频供应商实际 content 顺序构建参考图清单：先放 prompt 首次引用的资产图，
 * 再放 prompt 显式引用的上传图片。content[0] 是文本，因此图片序号从 1 开始。
 */
export function buildVideoInputImageReferences(
  prompt: string,
  assets: VideoInputAssetImageSource[],
  media: VideoReferenceMedia[],
  maxImages = Infinity,
  includeSelected = false,
  mediaPrompt = prompt,
): VideoInputImageReference[] {
  const sourcesByName = new Map<string, VideoInputAssetImageSource[]>()
  for (const source of assets) {
    for (const name of source.mentionNames) sourcesByName.set(name, [...(sourcesByName.get(name) || []), source])
  }

  const orderedAssets: VideoInputAssetImageSource[] = []
  const seenAssetIds = new Set<string>()
  const identity = (source: VideoInputAssetImageSource) => `${source.assetId}:${source.variantId ?? 'base'}`
  const bracedRanges: Array<[number, number]> = []
  const occurrences = new Map<number, { name: string; length: number }>()
  for (const match of prompt.matchAll(BRACED_ASSET_MENTION_PATTERN)) {
    const index = match.index
    bracedRanges.push([index, index + match[0].length])
    const name = match[1] || ''
    const resolved = sourcesByName.has(name) || assets.some(source => source.variantId !== undefined)
      ? name : name.split('#')[0]!
    if (sourcesByName.has(resolved)) occurrences.set(index, { name: resolved, length: match[0].length })
  }
  for (const name of sourcesByName.keys()) {
    const syntax = `@${name}`
    let index = prompt.indexOf(syntax)
    while (index >= 0) {
      const insideBracedMention = bracedRanges.some(([from, to]) => index >= from && index < to)
      const existing = occurrences.get(index)
      if (!insideBracedMention && (!existing || syntax.length > existing.length)) {
        occurrences.set(index, { name, length: syntax.length })
      }
      index = prompt.indexOf(syntax, index + syntax.length)
    }
  }
  for (const [, occurrence] of [...occurrences.entries()].sort(([left], [right]) => left - right)) {
    for (const source of sourcesByName.get(occurrence.name) || []) {
      if (seenAssetIds.has(identity(source))) continue
      seenAssetIds.add(identity(source))
      orderedAssets.push(source)
    }
  }

  if (includeSelected) {
    orderedAssets.push(...assets.filter(asset => !seenAssetIds.has(identity(asset)))
      .sort((left, right) => left.assetId - right.assetId))
  }

  const referencedUploads = new Set(
    referencedVideoMedia(mediaPrompt, media)
      .filter(reference => reference.type === 'image')
      .map(reference => reference.url),
  )
  const selectedUrls = new Set(referencedUploads)
  const references: VideoInputImageReference[] = []
  const emittedUrls = new Set<string>()
  for (const source of orderedAssets) {
    source.imageUrls.forEach((url, assetImageIndex) => {
      if (!url || emittedUrls.has(url)) return
      if (!selectedUrls.has(url) && selectedUrls.size >= maxImages) return
      selectedUrls.add(url)
      emittedUrls.add(url)
      references.push({
        number: references.length + 1,
        url,
        label: source.label,
        source: 'asset',
        assetId: source.assetId,
        assetImageIndex,
      })
    })
  }

  media.forEach((reference, mediaIndex) => {
    if (reference.type !== 'image' || !referencedUploads.has(reference.url) || emittedUrls.has(reference.url)) return
    emittedUrls.add(reference.url)
    references.push({
      number: references.length + 1,
      url: reference.url,
      label: reference.name || tr('参考图片 {p0}', { p0: mediaIndex + 1 }),
      source: 'upload',
      mediaIndex,
    })
  })

  return references
}

export function readVideoReferenceMedia(value: unknown): VideoReferenceMedia[] {
  if (!Array.isArray(value)) return []
  return value.flatMap(item => {
    if (!item || typeof item !== 'object') return []
    const media = item as Record<string, unknown>
    if ((media.type !== 'image' && media.type !== 'video' && media.type !== 'audio') || typeof media.url !== 'string' || !media.url) return []
    return [{
      library_resource_id: typeof media.library_resource_id === 'number' && Number.isInteger(media.library_resource_id) && media.library_resource_id > 0 ? media.library_resource_id : undefined,
      mention_name: typeof media.mention_name === 'string' ? media.mention_name : undefined,
      type: media.type,
      url: media.url,
      mention_url: typeof media.mention_url === 'string' ? media.mention_url : undefined,
      name: typeof media.name === 'string' ? media.name : undefined,
      content_type: typeof media.content_type === 'string' ? media.content_type : undefined,
      size_bytes: typeof media.size_bytes === 'number' ? media.size_bytes : undefined,
      width: typeof media.width === 'number' ? media.width : undefined,
      height: typeof media.height === 'number' ? media.height : undefined,
      duration: typeof media.duration === 'number' ? media.duration : undefined,
      fps: typeof media.fps === 'number' ? media.fps : undefined,
      codec: typeof media.codec === 'string' ? media.codec : undefined,
      source: typeof media.source === 'string' ? media.source : undefined,
      source_scene_id: typeof media.source_scene_id === 'number' && Number.isInteger(media.source_scene_id) ? media.source_scene_id : undefined,
      source_video_id: typeof media.source_video_id === 'number' && Number.isInteger(media.source_video_id) ? media.source_video_id : undefined,
    } satisfies VideoReferenceMedia]
  })
}
