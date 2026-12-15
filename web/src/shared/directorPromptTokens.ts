import { DURATION_MENTION_SOURCE, parseDurationMention } from './durationMention'

const EMPTY_DIALOGUE_VALUES = new Set(['无对白', '无', 'none', 'n/a', '-'])
const DIALOGUE_HEADER_RE = /^(\s*(?:台词|Dialogue)\s*[：:]\s*)/i
const LEADING_TONE_RE = /^(?:\[[^\]\n]*\]|【[^】\n]*】)\s*/
const CUT_LINE_PREFIX_RE = /^\s*(?:镜号|Shot)\s*[：:]\s*\d+\s*[|｜]/i
const PLAIN_SECONDS_RE = /^(\d+(?:\.\d+)?)(?:s|秒)$/i
const STORYBOARD_SEGMENT_HEADER_RE = /(?:【镜头|\[Shot\s*)\d+\s*[·•|｜]\s*(?:@\{(?:镜头|视频)时长:(\d+(?:\.\d+)?)s?\}|(\d+(?:\.\d+)?)(?:s|秒))/gi
const STORYBOARD_SEGMENT_LINE_RE = /^\s*(?:【镜头|\[Shot\s*)\d+\s*[·•|｜]\s*(?:@\{(?:镜头|视频)时长:(\d+(?:\.\d+)?)s?\}|(\d+(?:\.\d+)?)(?:s|秒))/i
const STORYBOARD_TIME_RANGE_LINE_RE = /^(\s*(?:时间范围|Time range)\s*[：:]\s*)\d+(?:\.\d+)?s\s*[-–—]\s*\d+(?:\.\d+)?s(\s*)$/i
const TRAILING_TOTAL_DURATION_LINE_RE = /\n+[ \t]*(?:总时长|Total duration)\s*[：:]\s*(?:@\{(?:镜头|视频)时长(?::[^{}\n]+)?\}|\d+(?:\.\d+)?(?:s|秒)?)[ \t]*$/i
const TOTAL_DURATION_LINE_PREFIX_RE = /^\s*(?:总时长|Total duration)\s*[：:]/i

export interface DirectorDialogueSplit {
  prefix: string
  speech: string
}

export interface PlainCutDurationMatch {
  index: number
  length: number
  seconds: number
  raw: string
}

function isEmptySpeech(value: string): boolean {
  const trimmed = value.trim()
  return !trimmed || EMPTY_DIALOGUE_VALUES.has(trimmed.toLowerCase())
}

/**
 * Split a Director 1.5 `台词：` / `Dialogue:` line into `{ prefix, speech }`
 * while guaranteeing `prefix + speech === line` character-for-character.
 */
export function splitDirectorDialogueLine(line: string): DirectorDialogueSplit | null {
  const headerMatch = DIALOGUE_HEADER_RE.exec(line)
  if (!headerMatch) return null

  let cursor = headerMatch[1]!.length
  const remainder = line.slice(cursor)
  if (isEmptySpeech(remainder)) return null

  const toneMatch = LEADING_TONE_RE.exec(remainder)
  if (toneMatch) {
    cursor += toneMatch[0].length
  }

  let braceDepth = 0
  let parenDepth = 0
  let speakerColonIndex = -1
  for (let index = cursor; index < line.length; index += 1) {
    const ch = line[index]!
    if (ch === '{') braceDepth += 1
    else if (ch === '}') braceDepth = Math.max(0, braceDepth - 1)
    else if (ch === '(' || ch === '（') parenDepth += 1
    else if (ch === ')' || ch === '）') parenDepth = Math.max(0, parenDepth - 1)
    else if ((ch === ':' || ch === '：') && braceDepth === 0 && parenDepth === 0) {
      speakerColonIndex = index
      break
    }
  }

  if (speakerColonIndex >= 0) {
    let speechStart = speakerColonIndex + 1
    while (speechStart < line.length && (line[speechStart] === ' ' || line[speechStart] === '\t')) {
      speechStart += 1
    }
    const speech = line.slice(speechStart)
    if (isEmptySpeech(speech)) return null
    return {
      prefix: line.slice(0, speechStart),
      speech,
    }
  }

  const speech = line.slice(cursor)
  if (isEmptySpeech(speech)) return null
  return {
    prefix: line.slice(0, cursor),
    speech,
  }
}

/**
 * Match a bare `<seconds>s` token in the 4th pipe-delimited column of a
 * Director 1.5 `镜号：N | 场次 | 地点 | 2.5s | ...` line (when not already `@{镜头时长:2.5s}`).
 */
export function findPlainDirectorCutDuration(line: string): PlainCutDurationMatch | null {
  if (!CUT_LINE_PREFIX_RE.test(line)) return null
  let pipeCount = 0
  let colStart = -1
  let colEnd = -1
  for (let index = 0; index < line.length; index += 1) {
    if (line[index] === '|' || line[index] === '｜') {
      pipeCount += 1
      if (pipeCount === 3) {
        colStart = index + 1
      } else if (pipeCount === 4) {
        colEnd = index
        break
      }
    }
  }
  if (colStart < 0 || colEnd < 0 || colEnd <= colStart) return null
  const rawSlice = line.slice(colStart, colEnd)
  const trimmed = rawSlice.trim()
  const match = PLAIN_SECONDS_RE.exec(trimmed)
  if (!match) return null
  const seconds = Number(match[1])
  if (!Number.isFinite(seconds) || seconds <= 0) return null
  const leadingSpaces = rawSlice.indexOf(trimmed)
  return {
    index: colStart + leadingSpaces,
    length: trimmed.length,
    seconds,
    raw: trimmed,
  }
}

/**
 * Strip legacy 1.0 trailing `总时长：@{镜头时长:Xs}` / `Total duration: @{镜头时长:Xs}` line.
 */
export function stripTrailingTotalDurationLine(prompt: string): string {
  if (!prompt) return prompt
  return prompt.replace(TRAILING_TOTAL_DURATION_LINE_RE, '')
}

function formatCompactSeconds(value: number): string {
  return String(Number(value.toFixed(3)))
}

/**
 * Keep 1.0 multi-segment `时间范围：0s-2s` / `Time range: 0s-2s` lines aligned
 * when the user edits individual `【镜头N · @{镜头时长:Xs}】` segment durations.
 */
export function syncStoryboardSegmentTimeRanges(prompt: string): string {
  if (!prompt || !/(?:时间范围|Time range)\s*[：:]/i.test(prompt)) return prompt
  const lines = prompt.split('\n')
  let elapsed = 0
  let pendingSegmentDuration: number | null = null
  let changed = false

  for (let index = 0; index < lines.length; index += 1) {
    const line = lines[index]!
    const segMatch = STORYBOARD_SEGMENT_LINE_RE.exec(line)
    if (segMatch) {
      const dur = Number(segMatch[1] ?? segMatch[2])
      pendingSegmentDuration = Number.isFinite(dur) && dur > 0 ? dur : null
      continue
    }
    if (pendingSegmentDuration !== null) {
      const rangeMatch = STORYBOARD_TIME_RANGE_LINE_RE.exec(line)
      if (rangeMatch) {
        const start = elapsed
        const end = elapsed + pendingSegmentDuration
        elapsed = end
        pendingSegmentDuration = null
        const nextLine = `${rangeMatch[1]}${formatCompactSeconds(start)}s-${formatCompactSeconds(end)}s${rangeMatch[2]}`
        if (nextLine !== line) {
          lines[index] = nextLine
          changed = true
        }
        continue
      }
      if (line.trim()) {
        pendingSegmentDuration = null
      }
    }
  }
  return changed ? lines.join('\n') : prompt
}

/**
 * Sum all Director 1.5 sub-cut durations (`@{镜头时长:2.5s}` or bare `2.5s` in column 4).
 * Returns `null` when the prompt does not contain Director 1.5 sub-cut lines.
 */
export function sumDirectorSubcutDurations(prompt: string): number | null {
  if (!prompt) return null
  let total = 0
  let count = 0
  for (const line of prompt.split('\n')) {
    if (!CUT_LINE_PREFIX_RE.test(line)) continue
    const columns = line.split(/[|｜]/)
    if (columns.length < 5) continue
    const cell = columns[3]!.trim()
    const mention = parseDurationMention(cell)
    if (mention && mention.seconds !== null && Number.isFinite(mention.seconds) && mention.seconds > 0) {
      total += mention.seconds
      count += 1
      continue
    }
    const plain = PLAIN_SECONDS_RE.exec(cell)
    if (plain) {
      const seconds = Number(plain[1])
      if (Number.isFinite(seconds) && seconds > 0) {
        total += seconds
        count += 1
      }
    }
  }
  return count > 0 ? total : null
}

/**
 * Sum all segment durations across Director 1.5 (`镜号：N | ...`), Storyboard 1.0
 * (`【镜头N · @{镜头时长:Xs}】`), or inline `@{镜头时长:Xs}` tokens so total video
 * duration updates automatically whenever any segment duration is edited.
 */
export function sumPromptSegmentDurations(prompt: string): number | null {
  if (!prompt) return null
  const directorSum = sumDirectorSubcutDurations(prompt)
  if (directorSum !== null) return directorSum

  let segmentSum = 0
  let segmentCount = 0
  STORYBOARD_SEGMENT_HEADER_RE.lastIndex = 0
  for (const match of prompt.matchAll(STORYBOARD_SEGMENT_HEADER_RE)) {
    const seconds = Number(match[1] ?? match[2])
    if (Number.isFinite(seconds) && seconds > 0) {
      segmentSum += seconds
      segmentCount += 1
    }
  }
  if (segmentCount > 0) return segmentSum

  const mentionPattern = new RegExp(DURATION_MENTION_SOURCE, 'g')
  let mentionSum = 0
  let mentionCount = 0
  for (const line of prompt.split('\n')) {
    if (TOTAL_DURATION_LINE_PREFIX_RE.test(line)) continue
    mentionPattern.lastIndex = 0
    for (const match of line.matchAll(mentionPattern)) {
      const parsed = parseDurationMention(match[0])
      if (parsed && parsed.seconds !== null && Number.isFinite(parsed.seconds) && parsed.seconds > 0) {
        mentionSum += parsed.seconds
        mentionCount += 1
      }
    }
  }
  return mentionCount > 0 ? mentionSum : null
}
