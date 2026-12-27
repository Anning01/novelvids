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

export interface BareOrdinalBindingMatch {
  rawTokens: string[]
  targetName: string
}

export interface PromptOrdinalInspection {
  unboundUploaded: BareOrdinalBindingMatch[]
  rewrittenPrompt: string
  missingNames: string[]
}

const CN_DIGIT_MAP: Record<string, number> = {
  一: 1, 二: 2, 三: 3, 四: 4, 五: 5, 六: 6, 七: 7, 八: 8, 九: 9,
}

function parseChineseOrdinal(raw: string): number | null {
  if (raw === '十') return 10
  if (raw === '二十') return 20
  if (raw.length === 1) return CN_DIGIT_MAP[raw] ?? null
  if (raw.length === 2 && raw.startsWith('十')) {
    const ones = CN_DIGIT_MAP[raw[1]!]
    return ones ? 10 + ones : null
  }
  return null
}

function parseMediaKind(prefix: string, uploadedOnly = false): 'image' | 'video' | 'audio' | null {
  const lower = prefix.toLowerCase()
  if (prefix === '图片' || prefix === '图' || prefix === '参考图' || prefix === '参考图片' || lower === 'image' || lower === 'img') return 'image'
  if (prefix === '视频' || prefix === '参考视频' || lower === 'video') return 'video'
  if (prefix === '音频' || prefix === '参考音频' || lower === 'audio') return 'audio'
  if (uploadedOnly && (prefix === '参考音' || prefix === '音色' || prefix === '声音' || prefix === '配音' || prefix === '配乐')) return 'audio'
  return null
}

function parseOrdinalNumber(raw: string): number | null {
  const trimmed = raw.trim()
  if (/^[1-9]\d?$/.test(trimmed)) return Number(trimmed)
  return parseChineseOrdinal(trimmed)
}

function parseOrdinalReferenceName(name: string, uploadedOnly = false): { kind: 'image' | 'video' | 'audio'; number: number } | null {
  const trimmed = name.trim()
  const direct = /^(参考图片|参考视频|参考音频|参考图|参考音|图片|视频|音频|音色|声音|配音|配乐|图|Image|Img|Video|Audio)\s*([1-9]\d?|[一二三四五六七八九十]{1,2})$/i.exec(trimmed)
  if (direct) {
    const kind = parseMediaKind(direct[1]!, uploadedOnly)
    const num = parseOrdinalNumber(direct[2]!)
    return kind && num ? { kind, number: num } : null
  }
  const nth = /^第\s*([1-9]\d?|[一二三四五六七八九十]{1,2})\s*(?:(?:张|幅)(?:参考)?(图片|图)|(?:个|段|条)(?:参考)?(视频)|(?:段|个|首|条)(?:参考)?(音频))$/i.exec(trimmed)
  if (nth) {
    const num = parseOrdinalNumber(nth[1]!)
    const kind = nth[2] ? 'image' : nth[3] ? 'video' : nth[4] ? 'audio' : null
    return kind && num ? { kind, number: num } : null
  }
  return null
}

const EXPLICIT_MENTION_SPAN_RE = /@\{([^}\n]+)\}|【@([^】\n]+)】|@((?:参考图片|参考视频|参考音频|参考图|参考音|图片|视频|音频|音色|声音|配音|配乐|图|Image|Img|Video|Audio)\s*(?:[1-9]\d?|[一二三四五六七八九十]{1,2}))(?![0-9A-Za-z_])/gi
const BARE_NTH_ORDINAL_RE = /第\s*([1-9]\d?|[一二三四五六七八九十]{1,2})\s*(?:(?:张|幅)(?:参考)?(图片|图)|(?:个|段|条)(?:参考)?(视频)|(?:段|个|首|条)(?:参考)?(音频))/g
const BARE_ARABIC_ORDINAL_RE = /(?<![@A-Za-z0-9_试企意构地宏版贪])(图片|视频|音频|音色|声音|配音|配乐|参考音|图|Image|Img|Video|Audio)\s*([1-9]\d?)(?![0-9A-Za-z_.:/]|\s*(?:秒|分钟?|小时|天|周|年|月|日|张|幅|帧|段|条|个|集|部|首|曲|轨|次|倍|版|种|类|组|套|路|位|名|人|分贝|号楼|世纪|年代|%))/gi
const BARE_CHINESE_ORDINAL_RE = /(?<![@A-Za-z0-9_试企意构地宏版贪])(图片|视频|音频|音色|声音|配音|配乐|参考音|图)([一二三四五六七八九十]{1,2})(?![一二三四五六七八九十百千万亿零〇两样致直起般旦瞬闪镜角侧边片幕览体律定共同齐并再贯度带流线维周季官卦分足全开始出响动转变举统展次倍秒钟小时天周年月日张幅帧段条个集部首曲轨位名人只匹头辆座栋间扇把支根块朵棵双对群批场])/g

export function inspectPromptOrdinalReferences(prompt: string, uploadedNames: readonly string[]): PromptOrdinalInspection {
  if (!prompt) return { unboundUploaded: [], rewrittenPrompt: prompt, missingNames: [] }
  const uniqueUploaded = [...new Set(uploadedNames.filter(Boolean))]
  const uploadedSet = new Set(uniqueUploaded)
  const alreadyMentioned = new Set(extractMentionedReferenceNames(prompt, uniqueUploaded))
  const uploadedByKey = new Map<string, string>()
  for (const name of uniqueUploaded) {
    const parsed = parseOrdinalReferenceName(name)
    if (parsed) uploadedByKey.set(`${parsed.kind}:${parsed.number}`, name)
  }

  const occupiedSpans: Array<[number, number]> = []
  const overlaps = (start: number, end: number) =>
    occupiedSpans.some(([from, to]) => start < to && end > from)

  const replacements: Array<{ start: number; end: number; raw: string; target: string }> = []
  const missingSet = new Set<string>()

  const recordOrdinalHit = (
    start: number,
    end: number,
    raw: string,
    kind: 'image' | 'video' | 'audio',
    num: number,
    allowMissing: boolean,
  ) => {
    occupiedSpans.push([start, end])
    const target = uploadedByKey.get(`${kind}:${num}`)
    if (target) {
      if (!alreadyMentioned.has(target)) {
        replacements.push({ start, end, raw, target })
      }
    } else if (allowMissing) {
      missingSet.add(sequentialReferenceLabel(kind, num))
    }
  }

  for (const match of prompt.matchAll(EXPLICIT_MENTION_SPAN_RE)) {
    const start = match.index ?? 0
    const end = start + match[0].length
    const inner = (match[1] || match[2] || match[3] || '').trim()
    if (uploadedSet.has(inner)) {
      occupiedSpans.push([start, end])
      continue
    }
    const strictParsed = parseOrdinalReferenceName(inner, false)
    const looseParsed = strictParsed ?? parseOrdinalReferenceName(inner, true)
    if (!looseParsed) {
      occupiedSpans.push([start, end])
      continue
    }
    recordOrdinalHit(start, end, match[0], looseParsed.kind, looseParsed.number, Boolean(strictParsed))
  }

  for (const match of prompt.matchAll(BARE_NTH_ORDINAL_RE)) {
    const start = match.index ?? 0
    const end = start + match[0].length
    if (overlaps(start, end)) continue
    const num = parseOrdinalNumber(match[1]!)
    const kind = match[2] ? 'image' : match[3] ? 'video' : match[4] ? 'audio' : null
    if (!kind || !num) continue
    recordOrdinalHit(start, end, match[0], kind, num, true)
  }

  for (const match of prompt.matchAll(BARE_ARABIC_ORDINAL_RE)) {
    const start = match.index ?? 0
    const end = start + match[0].length
    if (overlaps(start, end)) continue
    const strictKind = parseMediaKind(match[1]!, false)
    const kind = strictKind ?? parseMediaKind(match[1]!, true)
    const num = Number(match[2])
    if (!kind || !(num >= 1)) continue
    recordOrdinalHit(start, end, match[0], kind, num, Boolean(strictKind))
  }

  for (const match of prompt.matchAll(BARE_CHINESE_ORDINAL_RE)) {
    const start = match.index ?? 0
    const end = start + match[0].length
    if (overlaps(start, end)) continue
    const strictKind = parseMediaKind(match[1]!, false)
    const kind = strictKind ?? parseMediaKind(match[1]!, true)
    const num = parseChineseOrdinal(match[2]!)
    if (!kind || !num) continue
    recordOrdinalHit(start, end, match[0], kind, num, Boolean(strictKind))
  }

  replacements.sort((a, b) => a.start - b.start)
  let rewrittenPrompt = ''
  let cursor = 0
  const rawByTarget = new Map<string, string[]>()
  for (const rep of replacements) {
    rewrittenPrompt += prompt.slice(cursor, rep.start) + `@{${rep.target}}`
    cursor = rep.end
    const list = rawByTarget.get(rep.target) ?? []
    if (!list.includes(rep.raw)) list.push(rep.raw)
    rawByTarget.set(rep.target, list)
  }
  rewrittenPrompt += prompt.slice(cursor)

  const orderedTargets = uniqueUploaded.filter(name => rawByTarget.has(name))
  const unboundUploaded: BareOrdinalBindingMatch[] = orderedTargets.map(targetName => ({
    targetName,
    rawTokens: rawByTarget.get(targetName)!,
  }))

  return {
    unboundUploaded,
    rewrittenPrompt,
    missingNames: [...missingSet],
  }
}
