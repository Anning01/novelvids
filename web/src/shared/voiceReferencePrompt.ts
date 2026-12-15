
import { tr } from '@/i18n'
const ASSET_REFERENCE_TITLE = '【角色 / 道具 / 场景引用】'
const VOICE_REFERENCE_LABEL = '角色音色参考：'
const VOICE_REFERENCE_LABEL_PATTERN = /^(?:角色音色参考|Voice references)[：:]/mu
const LEGACY_VOICE_REFERENCE_PATTERN = /(?:^|\n{2,})【音色参考】\n[\s\S]*$/u

export interface VoiceReferenceAsset {
  assetId: number
  variantId?: number | null
  name: string
  aliases: string[]
  referenceId: number
}

export interface VoiceReferenceMapping {
  referenceId: number
  kind: 'narrator' | 'character'
  subjects: string[]
}

interface VoiceReferenceContext {
  prompt: string
  promptParams?: Record<string, unknown>
  narratorReferenceId?: number | null
  assets: VoiceReferenceAsset[]
}

function escapePattern(value: string) {
  return value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
}

function hasNarrator(context: VoiceReferenceContext) {
  if (!context.narratorReferenceId || context.narratorReferenceId < 1) return false
  const narration = context.promptParams?.narration
  if (Array.isArray(narration) && narration.some(line => typeof line === 'string' && /(?:旁白|\bNarrator\b|\bVoice[ -]?over\b)\s*(?:[（(][^\n）)]*[）)])?\s*[:：]/iu.test(line))) {
    return true
  }
  return /(?:旁白|\bNarrator\b|\bVoice[ -]?over\b)\s*(?:[（(][^\n）)]*[）)])?\s*[:：]/iu.test(context.prompt)
}

function characterHasDialogue(prompt: string, asset: VoiceReferenceAsset) {
  return [asset.name, ...asset.aliases].some(name => {
    const escaped = escapePattern(name)
    return new RegExp(`(?:@\\{?${escaped}\\}?|${escaped})\\s*(?:[（(][^\\n）)]*[）)])?\\s*[:：]`, 'u').test(prompt)
  })
}

function firstMention(prompt: string, asset: VoiceReferenceAsset) {
  let match: { index: number; length: number } | null = null
  for (const name of [asset.name, ...asset.aliases]) {
    for (const pattern of [
      new RegExp(`@\\{${escapePattern(name)}${asset.variantId === undefined ? '(?:#[^}]*)?' : ''}\\}`, 'gu'),
      new RegExp(`@${escapePattern(name)}${asset.variantId === undefined ? '' : '(?!#)'}`, 'gu'),
    ]) {
      const occurrence = pattern.exec(prompt)
      if (!occurrence) continue
      if (!match || occurrence.index < match.index || (
        occurrence.index === match.index && occurrence[0].length > match.length
      )) {
        match = { index: occurrence.index, length: occurrence[0].length }
      }
    }
  }
  return match
}

export function buildVoiceReferenceMappings(context: VoiceReferenceContext): VoiceReferenceMapping[] {
  const assignments: Array<{ referenceId: number; kind: 'narrator' | 'character'; subject: string }> = []
  if (hasNarrator(context)) {
    assignments.push({
      referenceId: Number(context.narratorReferenceId),
      kind: 'narrator',
      get subject() { return tr('旁白') },
    })
  }

  const mentioned = context.assets
    .flatMap(asset => {
      const occurrence = firstMention(context.prompt, asset)
      return occurrence ? [{ asset, ...occurrence }] : []
    })
    .sort((left, right) => left.index - right.index || right.length - left.length)
  const assignedAssetIds = new Set<string>()
  const identity = (asset: VoiceReferenceAsset) => `${asset.assetId}:${asset.variantId ?? 'base'}`
  for (const { asset } of mentioned) {
    if (assignedAssetIds.has(identity(asset))) continue
    assignedAssetIds.add(identity(asset))
    assignments.push({
      referenceId: asset.referenceId,
      kind: 'character',
      subject: asset.name,
    })
  }
  for (const asset of context.assets) {
    if (assignedAssetIds.has(identity(asset)) || !characterHasDialogue([context.prompt, ...(['dialogue', 'narration'].flatMap(key => Array.isArray(context.promptParams?.[key]) ? context.promptParams[key] as string[] : []))].join('\n'), asset)) continue
    assignedAssetIds.add(identity(asset))
    assignments.push({
      referenceId: asset.referenceId,
      kind: 'character',
      subject: asset.name,
    })
  }

  const grouped = new Map<number, VoiceReferenceMapping>()
  for (const assignment of assignments) {
    const current = grouped.get(assignment.referenceId)
    if (!current) {
      grouped.set(assignment.referenceId, {
        referenceId: assignment.referenceId,
        kind: assignment.kind,
        subjects: [assignment.subject],
      })
    } else if (!current.subjects.includes(assignment.subject)) {
      current.subjects.push(assignment.subject)
    }
  }
  return [...grouped.values()]
}

export function renderVoiceReferenceInstruction(mappings: VoiceReferenceMapping[]) {
  if (!mappings.length) return ''
  const lines = [VOICE_REFERENCE_LABEL]
  mappings.forEach((mapping, index) => {
    const target = mapping.kind === 'narrator'
      ? tr('对应旁白')
      : tr('对应角色 {p0}', { p0: mapping.subjects.map(name => `@{${name}}`).join('、') })
    const referenceTarget = mapping.kind === 'narrator' ? tr('旁白') : tr('对应角色')
    const content = mapping.kind === 'narrator' ? tr('实际旁白内容') : tr('实际台词内容')
    lines.push(
      tr('@音频{p0} {p1}；该音频仅用于参考{p2}的音色、音域、语速和说话质感；', { p0: index + 1, p1: target, p2: referenceTarget }) +
      tr('不得复述样本原话，{p0}严格按本镜头提示词生成。', { p0: content }),
    )
  })
  return lines.join('\n')
}

function synchronizeExistingVoiceReferences(
  prompt: string,
  mappings: VoiceReferenceMapping[],
) {
  const lines = prompt.split('\n')
  mappings.forEach((mapping, index) => {
    const number = index + 1
    const lineIndex = lines.findIndex(line => new RegExp(`^(?:\\[音频${number}\\]|@音频${number})(?:\\s|$)`, 'u').test(line.trim()))
    if (lineIndex < 0) return
    const current = lines[lineIndex]!.trim()
      .replace(new RegExp(`^(?:\\[音频${number}\\]|@音频${number})\\s*`, 'u'), '')
    if (current.includes('对应角色') || current.includes('对应旁白')) {
      lines[lineIndex] = tr('@音频{p0} {p1}', { p0: number, p1: current })
      return
    }
    const target = mapping.kind === 'narrator'
      ? tr('对应旁白')
      : tr('对应角色 {p0}', { p0: mapping.subjects.map(name => `@{${name}}`).join('、') })
    const normalized = current
      .replace(/^仅用于参考旁白的/u, '该音频仅用于参考旁白的')
      .replace(/^仅用于参考角色“[^\n”]+”(?:、角色“[^\n”]+”)*的/u, '该音频仅用于参考对应角色的')
    lines[lineIndex] = tr('@音频{p0} {p1}；{p2}', { p0: number, p1: target, p2: normalized })
  })
  return lines.join('\n')
}

function insertIntoAssetReferenceSection(prompt: string, instruction: string) {
  const lines = prompt.split('\n')
  const directorSectionIndex = lines.findIndex(line => ['### 素材引用', '### Asset References'].includes(line.trim()))
  if (directorSectionIndex >= 0) {
    let sectionEnd = lines.length
    for (let index = directorSectionIndex + 1; index < lines.length; index += 1) {
      if (/^###\s+/u.test(lines[index]?.trim() || '')) {
        sectionEnd = index
        break
      }
    }
    while (sectionEnd > directorSectionIndex + 1 && !lines[sectionEnd - 1]?.trim()) {
      sectionEnd -= 1
    }
    lines.splice(sectionEnd, 0, instruction)
    return lines.join('\n').trim()
  }
  const sectionIndex = lines.findIndex(line => [ASSET_REFERENCE_TITLE, '[Character / Prop / Location references]'].includes(line.trim()))
  if (sectionIndex < 0) {
    return `${ASSET_REFERENCE_TITLE}\n${instruction}\n\n${prompt}`.trim()
  }

  let sectionEnd = lines.length
  for (let index = sectionIndex + 1; index < lines.length; index += 1) {
    if (/^(?:【[^\n]+】|\[[^\n]+\])$/u.test(lines[index]?.trim() || '')) {
      sectionEnd = index
      break
    }
  }
  const roleReferenceIndex = lines.findIndex((line, index) => (
    index > sectionIndex
    && index < sectionEnd
    && /^角色参考[：:]/u.test(line.trim())
  ))
  lines.splice(roleReferenceIndex >= 0 ? roleReferenceIndex + 1 : sectionIndex + 1, 0, instruction)
  return lines.join('\n').trim()
}

export function injectEditableVoiceReferenceInstruction(
  prompt: string,
  mappings: VoiceReferenceMapping[],
) {
  const body = prompt.trim()
  if (!mappings.length) return body
  if (VOICE_REFERENCE_LABEL_PATTERN.test(body)) {
    return synchronizeExistingVoiceReferences(body, mappings)
  }
  const instruction = renderVoiceReferenceInstruction(mappings)
  const withoutLegacySection = body.replace(LEGACY_VOICE_REFERENCE_PATTERN, '').trim()
  return insertIntoAssetReferenceSection(withoutLegacySection, instruction)
}
