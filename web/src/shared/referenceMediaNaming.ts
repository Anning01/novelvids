import { tr } from '@/i18n'
import { SHEET_ID } from './storyboardSheetReference'
import type { VideoReferenceMedia } from '@/types'

export const BLOCKING_REFERENCE_PREFIX = 'novelvids:'

export function isSystemReferenceMedia(reference: Pick<VideoReferenceMedia, 'url' | 'mention_url' | 'source' | 'name'>): boolean {
  if (reference.source === 'previous_scene_last_frame') return true
  if (reference.name && /^分镜\d+生成尾帧(?:\.[a-z0-9]+)?$/i.test(reference.name)) return true
  if (reference.mention_url === SHEET_ID) return true
  if (typeof reference.mention_url === 'string' && reference.mention_url.startsWith(BLOCKING_REFERENCE_PREFIX)) return true
  return reference.url.startsWith('/api/') && reference.url.endsWith('/blocking-image')
}

export function sequentialReferenceLabel(kind: 'image' | 'video' | 'audio', number: number): string {
  return `${kind === 'image' ? tr('图片') : kind === 'audio' ? tr('音频') : tr('视频')}${number}`
}

/**
 * Normalize uploaded/selected reference media so user items are always named sequentially
 * by type (图片1, 图片2... / 视频1, 视频2... / 音频1, 音频2...), never exposing raw OS/chat filenames.
 */
export function normalizeSequentialReferenceMedia<T extends VideoReferenceMedia = VideoReferenceMedia>(
  items: readonly T[],
  options: { audioOffset?: number } = {},
): Array<T & Pick<VideoReferenceMedia, 'name' | 'mention_name'>> {
  let imageNumber = 0
  let videoNumber = 0
  let audioNumber = Math.max(0, Math.trunc(options.audioOffset ?? 0))
  return items.map((item) => {
    if (isSystemReferenceMedia(item)) return item
    const nextNumber = item.type === 'video'
      ? ++videoNumber
      : item.type === 'audio'
        ? ++audioNumber
        : ++imageNumber
    const label = sequentialReferenceLabel(item.type, nextNumber)
    if (item.name === label && item.mention_name === label) return item
    return {
      ...item,
      name: label,
      mention_name: label,
    }
  })
}

function escapeRegExp(value: string): string {
  return value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
}

export function extractMentionedReferenceNames(prompt: string, names: readonly string[]): string[] {
  const unique = [...new Set(names.filter(Boolean))]
  if (!prompt || !unique.length) return []
  const sorted = [...unique].sort((left, right) => right.length - left.length)
  const escaped = sorted.map(escapeRegExp).join('|')
  const pattern = new RegExp(`@\\{(${escaped})\\}|【@(${escaped})】|@(${escaped})(?![0-9#])`, 'g')
  const matched = new Set<string>()
  for (const match of prompt.matchAll(pattern)) {
    const name = match[1] || match[2] || match[3]
    if (name) matched.add(name)
  }
  return unique.filter(name => matched.has(name))
}
