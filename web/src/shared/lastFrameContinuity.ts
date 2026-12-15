import type { Video, VideoReferenceMedia } from '@/types'
import { videoReferenceMentionSyntax } from './scenePromptReferences'

const LAST_FRAME_CONTINUITY_TITLES = ['【首帧衔接】', '[First-frame continuity]']
const LAST_FRAME_CONTINUITY_SECTION = /^(?:(?:【首帧衔接】|\[First-frame continuity\])\n[^\n]*|\{"first_frame_reference": [^\n]*\})(?:\n+|$)/u
const LEGACY_TAIL_NAME_PATTERN = /^(?:分镜\s*\d+\s*生成尾帧|Shot\s*\d+\s*tail frame)\.[a-z0-9]+$/iu
const LEGACY_TAIL_URL_PATTERN = /\/last-frames\/last-frame-\d+\.[a-z0-9]+(?:[?#]|$)/iu

export type FirstFrameSource = 'previous_scene_last_frame' | 'manual'

export interface TailFrameModeTransitionInput {
  targetMode: 'reference' | 'keyframes'
  prompt: string
  firstFrameUrl: string
  firstFrameSource?: FirstFrameSource | null
  referenceMedia: VideoReferenceMedia[]
  previousSceneTailFrame?: VideoReferenceMedia | null
  livePreviousSceneTailFrame?: VideoReferenceMedia | null
  promptInstruction?: string
  language?: string
}

export interface TailFrameModeTransitionResult {
  prompt: string
  firstFrameUrl: string
  firstFrameSource: FirstFrameSource | null
  referenceMedia: VideoReferenceMedia[]
  previousSceneTailFrame: VideoReferenceMedia | null
  previousSceneTailInstruction: string
}

export function hasLastFrameContinuity(video: Pick<Video, 'metadata'>, nextSceneId?: number) {
  const metadata = video.metadata || {}
  if (!metadata.last_frame_url || !['provider', 'ffmpeg'].includes(String(metadata.last_frame_source))
    || metadata.last_frame_extraction_error || metadata.last_frame_propagation_error) return false
  if (nextSceneId === undefined) return true
  const reference = metadata.last_frame_reference as { type?: string; url?: string } | undefined
  return Number(metadata.last_frame_injected_scene_id) === nextSceneId
    && reference?.type === 'image' && reference.url === metadata.last_frame_url
    && Boolean(metadata.last_frame_prompt_instruction)
}

export function stripLastFrameContinuityInstruction(prompt: string) {
  return (prompt || '').trim().replace(LAST_FRAME_CONTINUITY_SECTION, '').trim()
}

export function buildLastFrameContinuityInstruction(mentionSyntax: string, language = 'zh') {
  const mention = mentionSyntax.trim()
  if (!mention) return ''
  return language === 'en'
    ? `[First-frame continuity]\nFirst-frame reference: ${mention}`
    : `【首帧衔接】\n首帧参考：${mention}`
}

export function isPreviousSceneTailReference(item: VideoReferenceMedia | null | undefined, previousSceneId?: number): boolean {
  if (!item || item.type !== 'image' || !item.url) return false
  if (item.source === 'previous_scene_last_frame') {
    return previousSceneId === undefined || item.source_scene_id === undefined || item.source_scene_id === previousSceneId
  }
  return LEGACY_TAIL_NAME_PATTERN.test(item.name || '') || LEGACY_TAIL_URL_PATTERN.test(item.url)
}

export function injectLastFrameContinuityInstruction(prompt: string, instruction: string) {
  const normalizedInstruction = instruction.trim()
  const body = stripLastFrameContinuityInstruction(prompt)
  if (!LAST_FRAME_CONTINUITY_TITLES.some(title => normalizedInstruction.startsWith(`${title}\n`))) return body
  return body ? `${normalizedInstruction}\n\n${body}` : normalizedInstruction
}

export function rebaseLastFrameContinuity(basePrompt: string | null, draftPrompt: string, savedPrompt: string | null | undefined, instruction: string) {
  if (!LAST_FRAME_CONTINUITY_TITLES.some(title => instruction.trim().startsWith(`${title}\n`))) return null
  // Only the known automatic prefix may change; never accept unrelated remote edits as the draft's base.
  if (savedPrompt !== injectLastFrameContinuityInstruction(basePrompt || '', instruction)) return null
  return { basePrompt: savedPrompt, prompt: injectLastFrameContinuityInstruction(draftPrompt, instruction) }
}

export function transitionTailFrameBetweenModes(input: TailFrameModeTransitionInput): TailFrameModeTransitionResult {
  const mediaTail = input.referenceMedia.find(item => isPreviousSceneTailReference(item)) || null
  const rawTail = input.livePreviousSceneTailFrame || mediaTail || input.previousSceneTailFrame || null
  const tail: VideoReferenceMedia | null = rawTail
    ? {
        ...rawTail,
        type: 'image',
        source: rawTail.source || 'previous_scene_last_frame',
      }
    : null

  const mediaWithoutTail = input.referenceMedia.filter(item => {
    if (isPreviousSceneTailReference(item)) return false
    if (tail && item.type === 'image' && (item.mention_url || item.url) === (tail.mention_url || tail.url)) return false
    return true
  })

  const instructionForTail = (ref: VideoReferenceMedia) => {
    const syntax = videoReferenceMentionSyntax(ref)
    if (input.promptInstruction && input.promptInstruction.includes(syntax)) {
      return input.promptInstruction.trim()
    }
    return buildLastFrameContinuityInstruction(syntax, input.language)
  }

  if (input.targetMode === 'keyframes') {
    const nextPrompt = stripLastFrameContinuityInstruction(input.prompt)
    const hasManualCustomFirstFrame = Boolean(input.firstFrameUrl)
      && input.firstFrameSource !== 'previous_scene_last_frame'
      && (!tail || input.firstFrameUrl !== tail.url)

    if (!tail) {
      return {
        prompt: nextPrompt,
        firstFrameUrl: input.firstFrameUrl,
        firstFrameSource: input.firstFrameUrl ? (input.firstFrameSource || 'manual') : null,
        referenceMedia: mediaWithoutTail,
        previousSceneTailFrame: null,
        previousSceneTailInstruction: input.promptInstruction || '',
      }
    }

    return {
      prompt: nextPrompt,
      firstFrameUrl: hasManualCustomFirstFrame ? input.firstFrameUrl : tail.url,
      firstFrameSource: hasManualCustomFirstFrame ? 'manual' : 'previous_scene_last_frame',
      referenceMedia: mediaWithoutTail,
      previousSceneTailFrame: tail,
      previousSceneTailInstruction: instructionForTail(tail),
    }
  }

  // targetMode === 'reference'
  if (!tail) {
    const clearAutoFirstFrame = input.firstFrameSource === 'previous_scene_last_frame'
    const nextFirstFrameUrl = clearAutoFirstFrame ? '' : input.firstFrameUrl
    return {
      prompt: clearAutoFirstFrame ? stripLastFrameContinuityInstruction(input.prompt) : input.prompt,
      firstFrameUrl: nextFirstFrameUrl,
      firstFrameSource: nextFirstFrameUrl ? 'manual' : null,
      referenceMedia: mediaWithoutTail,
      previousSceneTailFrame: null,
      previousSceneTailInstruction: '',
    }
  }

  const isAutoInjectedFirstFrame = !input.firstFrameUrl
    || input.firstFrameSource === 'previous_scene_last_frame'
    || input.firstFrameUrl === tail.url
  const nextFirstFrameUrl = isAutoInjectedFirstFrame ? '' : input.firstFrameUrl
  const instruction = instructionForTail(tail)

  return {
    prompt: injectLastFrameContinuityInstruction(input.prompt, instruction),
    firstFrameUrl: nextFirstFrameUrl,
    firstFrameSource: nextFirstFrameUrl ? 'manual' : null,
    referenceMedia: [tail, ...mediaWithoutTail],
    previousSceneTailFrame: tail,
    previousSceneTailInstruction: instruction,
  }
}
