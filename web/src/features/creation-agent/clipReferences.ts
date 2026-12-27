import { mediaUrl } from '@/api'
import { videoReferenceMentionSyntax } from '@/shared/scenePromptReferences'
import {
  extractMentionedReferenceNames,
  inspectPromptOrdinalReferences,
  normalizeSequentialReferenceMedia,
} from '@/shared/referenceMediaNaming'
import type { MaterialMention } from '@/features/workbench/components/materialMentionTypes'
import type { VideoReferenceMedia } from '@/types'

export { extractMentionedReferenceNames, inspectPromptOrdinalReferences, normalizeSequentialReferenceMedia }

export function nameClipReference(reference: VideoReferenceMedia, existing: VideoReferenceMedia[]): VideoReferenceMedia {
  return normalizeSequentialReferenceMedia([...existing, reference]).at(-1)!
}

export function clipReferenceMentions(references: VideoReferenceMedia[]): MaterialMention[] {
  const normalized = normalizeSequentialReferenceMedia(references)
  return normalized.map((reference) => {
    const key = `${reference.type}:${reference.mention_url || reference.url}`
    const name = reference.mention_name || reference.name || ''
    return {
      edgeKey: key,
      connectionKey: key,
      nodeKey: key,
      name,
      sourceName: name,
      prompt: '',
      previewUrl: mediaUrl(reference.url),
      hasImage: reference.type === 'image',
      mediaKind: reference.type,
      mode: reference.type === 'image'
        ? 'reference_image'
        : reference.type === 'audio'
          ? 'reference_audio'
          : 'reference_video',
    }
  })
}

export function displayClipPrompt(prompt: string, references: VideoReferenceMedia[]): string {
  const fallbackMentions = clipReferenceMentions(references)
  return references.reduce((text, reference, index) => {
    const displayName = reference.mention_name || reference.name || fallbackMentions[index]!.name
    return text.split(videoReferenceMentionSyntax(reference)).join(`@{${displayName}}`)
  }, prompt)
}
