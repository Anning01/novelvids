import { mediaUrl } from '@/api'
import { tr } from '@/i18n'
import { readVideoReferenceMedia, videoReferenceMentionSyntax } from '@/shared/scenePromptReferences'
import { includeSheet, SHEET_ID, sheetReference } from '@/shared/storyboardSheetReference'
import { TaskStatusEnum, type Scene, type Video, type VideoReferenceMedia } from '@/types'
import type { Point, WorkbenchEdge, WorkbenchNode } from '../types/workbenchTypes'
import { videoPixelSize } from './videoMedia'
import { activeVideoForScene } from './videoVersions'

export interface MaterializedSceneReferences {
  nodes: WorkbenchNode[]
  edges: WorkbenchEdge[]
}

function positiveNumber(value: unknown): number | undefined {
  const num = Number(value)
  return Number.isFinite(num) && num > 0 ? num : undefined
}

function positiveInteger(value: unknown): number | undefined {
  const num = Number(value)
  return Number.isInteger(num) && num > 0 ? num : undefined
}

function stableHash(value: string): string {
  let hash = 2166136261
  for (let index = 0; index < value.length; index++) {
    hash ^= value.charCodeAt(index)
    hash = Math.imul(hash, 16777619)
  }
  return (hash >>> 0).toString(36)
}

function compactReference(reference: VideoReferenceMedia): VideoReferenceMedia {
  return Object.fromEntries(
    Object.entries(reference).filter(([, value]) => value !== undefined),
  ) as VideoReferenceMedia
}

export function isAutoSceneReferenceNode(node: Pick<WorkbenchNode, 'data'> | null | undefined): boolean {
  return node?.data?.auto_scene_reference === true
}

export function isAutoSceneReferenceEdge(edge: Pick<WorkbenchEdge, 'key'> | null | undefined): boolean {
  return Boolean(edge?.key.startsWith('scene-ref-edge-'))
}

export function shotCompletedActiveVideo(
  node: Pick<WorkbenchNode, 'kind' | 'data'>,
  videosByScene?: Readonly<Record<number, readonly Video[]>>,
): Video | null {
  if (node.kind !== 'shot') return null
  const scene = node.data.scene as Scene | undefined
  const videos = (scene ? videosByScene?.[scene.id] : undefined)
    ?? (Array.isArray(node.data.videos) ? node.data.videos as Video[] : [])
  const active = scene ? activeVideoForScene(scene, videos) : videos[0] ?? null
  return active?.status === TaskStatusEnum.COMPLETED && active.url ? active : null
}

export function sceneReferenceFromNode(
  node: Pick<WorkbenchNode, 'id' | 'kind' | 'title' | 'data'>,
  videosByScene?: Readonly<Record<number, readonly Video[]>>,
): VideoReferenceMedia | null {
  if (node.kind === 'image_media' || node.kind === 'video_media' || node.kind === 'audio_media') {
    const rawUrl = String(node.data.storage_ref || node.data.url || '')
    if (!rawUrl) return null
    const type = node.kind === 'video_media' ? 'video' : node.kind === 'audio_media' ? 'audio' : 'image'
    const libraryResourceId = positiveInteger(node.data.library_resource_id)
    const mentionUrl = typeof node.data.mention_url === 'string' && node.data.mention_url
      ? node.data.mention_url
      : rawUrl
    const name = node.title.trim()
      || (typeof node.data.originalFilename === 'string' ? node.data.originalFilename.trim() : '')
      || undefined
    return compactReference({
      type,
      url: rawUrl,
      mention_url: mentionUrl,
      name,
      mention_name: (type === 'video' || type === 'audio') && libraryResourceId ? name : undefined,
      content_type: typeof node.data.mimeType === 'string' && node.data.mimeType ? node.data.mimeType : undefined,
      width: positiveNumber(node.data.width),
      height: positiveNumber(node.data.height),
      duration: (type === 'video' || type === 'audio') ? positiveNumber(node.data.durationSeconds) : undefined,
      library_resource_id: libraryResourceId,
    })
  }
  if (node.kind === 'audio_reference') {
    const resource = node.data.resource as { audio_url?: string; nickname?: string; duration?: number } | null | undefined
    if (!resource?.audio_url) return null
    const mentionUrl = typeof node.data.mention_url === 'string' && node.data.mention_url
      ? node.data.mention_url
      : resource.audio_url
    const name = node.title.trim() || resource.nickname?.trim() || undefined
    return compactReference({
      type: 'audio',
      url: resource.audio_url,
      mention_url: mentionUrl,
      name,
      duration: positiveNumber(resource.duration),
    })
  }
  if (node.kind === 'video_result') {
    const video = node.data.video as Video | undefined
    if (!video?.url || video.status !== TaskStatusEnum.COMPLETED) return null
    const mentionUrl = typeof node.data.mention_url === 'string' && node.data.mention_url
      ? node.data.mention_url
      : video.url.startsWith('/media/') ? video.url : `video-result:${video.id}`
    const size = videoPixelSize(video)
    return compactReference({
      type: 'video',
      url: video.url,
      mention_url: mentionUrl,
      name: node.title.trim() || tr('视频结果 · #{p0}', { p0: video.id }),
      duration: positiveNumber(video.metadata?.duration),
      width: size?.width,
      height: size?.height,
    })
  }
  if (node.kind === 'shot') {
    const active = shotCompletedActiveVideo(node, videosByScene)
    const activeUrl = active?.url
    if (!active || !activeUrl) return null
    const scene = node.data.scene as Scene | undefined
    const size = videoPixelSize(active)
    const mentionUrl = activeUrl.startsWith('/media/') ? activeUrl : `video-result:${active.id}`
    return compactReference({
      type: 'video',
      url: activeUrl,
      mention_url: mentionUrl,
      name: node.title.trim() || tr('视频 {p0}', { p0: String(scene?.sequence ?? node.id).padStart(2, '0') }),
      duration: positiveNumber(active.metadata?.duration) ?? positiveNumber(scene?.duration),
      width: size?.width,
      height: size?.height,
    })
  }
  return null
}

export function referencesMatch(left: VideoReferenceMedia, right: VideoReferenceMedia): boolean {
  if (left.type !== right.type) return false
  if (left.mention_url && right.mention_url && left.mention_url === right.mention_url) return true
  if (left.library_resource_id && right.library_resource_id && left.library_resource_id === right.library_resource_id) return true
  return left.url === right.url || mediaUrl(left.url) === mediaUrl(right.url)
}

export function deduplicateReferenceMedia(items: readonly VideoReferenceMedia[]): VideoReferenceMedia[] {
  const result: VideoReferenceMedia[] = []
  for (const item of items) {
    const normalized = compactReference(item)
    if (!result.some(existing => referencesMatch(existing, normalized))) {
      result.push(normalized)
    }
  }
  return result
}

export function sceneSavedReferenceMedia(scene: Scene): VideoReferenceMedia[] {
  const sheetExcluded = scene.metadata?.storyboard_sheet_excluded === true
  const sheet = !sheetExcluded ? sheetReference(scene) : undefined
  const saved = readVideoReferenceMedia(scene.metadata?.video_reference_media)
    .filter(item => !sheetExcluded || item.mention_url !== SHEET_ID)
  const combined = sheet ? includeSheet(saved, sheet) : saved
  return combined.filter(item => !item.url.startsWith('/api/'))
}

export function autoSceneReferenceNodeKey(sceneId: number, reference: VideoReferenceMedia): string {
  if (reference.mention_url === SHEET_ID) return `scene-ref-sheet-${sceneId}`
  const identity = `${reference.type}:${reference.library_resource_id ?? reference.mention_url ?? reference.url}`
  return `scene-ref-${sceneId}-${stableHash(identity)}`
}

export function autoSceneReferenceEdgeKey(sourceKey: string, sceneId: number): string {
  return `scene-ref-edge-${sourceKey}-shot-${sceneId}`
}

function deterministicNegativeId(key: string): number {
  let hash = 2166136261
  for (let index = 0; index < key.length; index++) {
    hash ^= key.charCodeAt(index)
    hash = Math.imul(hash, 16777619)
  }
  return -((hash >>> 0) % 900_000_000 + 1_000_000)
}

function matchingExistingNode(
  reference: VideoReferenceMedia,
  candidates: readonly WorkbenchNode[],
  videosByScene?: Readonly<Record<number, readonly Video[]>>,
): WorkbenchNode | undefined {
  const prioritized = [
    ...candidates.filter(item => item.kind === 'image_media' || item.kind === 'video_media' || item.kind === 'audio_media' || item.kind === 'audio_reference'),
    ...candidates.filter(item => item.kind === 'shot'),
    ...candidates.filter(item => item.kind === 'video_result'),
  ]
  return prioritized.find((candidate) => {
    const converted = sceneReferenceFromNode(candidate, videosByScene)
    return converted ? referencesMatch(converted, reference) : false
  })
}

export function materializeSceneReferenceNodes(
  scenes: readonly Scene[],
  existingNodes: readonly WorkbenchNode[],
  existingEdges: readonly WorkbenchEdge[],
  videosByScene: Readonly<Record<number, readonly Video[]>>,
  options: {
    shotColumnX: number
    mediaRowStep: number
    existingPositionFor?: (key: string) => Point | undefined
    timestamp: string
  },
): MaterializedSceneReferences {
  const nodes: WorkbenchNode[] = []
  const edges: WorkbenchEdge[] = []
  const nodeKeys = new Set(existingNodes.map(item => item.key))
  const candidates = existingNodes.filter(item => (
    !isAutoSceneReferenceNode(item)
    && ['image_media', 'video_media', 'audio_media', 'audio_reference', 'shot', 'video_result'].includes(item.kind)
  ))

  scenes.forEach((scene, sceneIndex) => {
    const targetKey = `shot-${scene.id}`
    const shotPosition = options.existingPositionFor?.(targetKey) ?? {
      x: options.shotColumnX,
      y: 80 + sceneIndex * options.mediaRowStep,
    }
    const references = sceneSavedReferenceMedia(scene)
    let autoOffset = 0

    for (const reference of references) {
      const matched = matchingExistingNode(reference, candidates, videosByScene)
      if (matched) {
        const matchedRef = sceneReferenceFromNode(matched, videosByScene)
        const alreadyLinked = existingEdges.some((edge) => {
          if (edge.type !== 'asset_reference' || edge.target !== targetKey) return false
          if (edge.source === matched.key) return true
          const sourceNode = existingNodes.find(item => item.key === edge.source)
          const sourceRef = sourceNode ? sceneReferenceFromNode(sourceNode, videosByScene) : null
          return Boolean(sourceRef && matchedRef && referencesMatch(sourceRef, matchedRef))
        })
        if (!alreadyLinked && matched.key !== targetKey) {
          const edgeKey = autoSceneReferenceEdgeKey(matched.key, scene.id)
          edges.push({
            id: deterministicNegativeId(edgeKey),
            key: edgeKey,
            source: matched.key,
            target: targetKey,
            type: 'asset_reference',
            backendType: 'asset_reference',
            sourceHandle: 'asset-output',
            targetHandle: 'asset-input',
            orderIndex: edges.length,
            config: null,
            createdAt: options.timestamp,
            updatedAt: options.timestamp,
          })
        }
        continue
      }

      const nodeKey = autoSceneReferenceNodeKey(scene.id, reference)
      const kind = reference.type === 'video'
        ? 'video_media'
        : reference.type === 'audio'
          ? 'audio_media'
          : 'image_media'
      const defaultTitle = reference.mention_url === SHEET_ID
        ? tr('逐镜线稿故事版')
        : reference.type === 'video'
          ? tr('参考视频')
          : reference.type === 'audio'
            ? tr('参考音频')
            : tr('参考图片')
      const title = reference.name?.trim() || defaultTitle
      if (!nodeKeys.has(nodeKey)) {
        nodeKeys.add(nodeKey)
        const position = options.existingPositionFor?.(nodeKey) ?? {
          x: shotPosition.x - 424,
          y: shotPosition.y + autoOffset * 372,
        }
        autoOffset += 1
        nodes.push({
          id: deterministicNegativeId(nodeKey),
          key: nodeKey,
          kind,
          backendKind: 'scene_reference',
          title,
          position,
          size: kind === 'audio_media' ? { width: 420, height: 170 } : null,
          zIndex: 1,
          activeVersionId: null,
          status: 'ready',
          data: {
            auto_scene_reference: true,
            scene_id: scene.id,
            url: mediaUrl(reference.url),
            storage_ref: reference.url,
            mention_url: reference.mention_url || reference.url,
            reference_syntax: videoReferenceMentionSyntax(reference),
            originalFilename: title,
            mimeType: reference.content_type || '',
            width: reference.width,
            height: reference.height,
            durationSeconds: reference.duration,
            library_resource_id: reference.library_resource_id,
            media_type: kind === 'video_media' ? tr('视频') : kind === 'audio_media' ? tr('音频') : tr('图片'),
            layout_family: 'asset',
            layout_lane: `asset:${kind}`,
            ui: {},
          },
          createdAt: options.timestamp,
          updatedAt: options.timestamp,
        })
      }

      const edgeKey = autoSceneReferenceEdgeKey(nodeKey, scene.id)
      const alreadyConnected = existingEdges.some(edge => edge.target === targetKey && edge.source === nodeKey && edge.type === 'asset_reference')
        || edges.some(edge => edge.key === edgeKey)
      if (!alreadyConnected) {
        edges.push({
          id: deterministicNegativeId(edgeKey),
          key: edgeKey,
          source: nodeKey,
          target: targetKey,
          type: 'asset_reference',
          backendType: 'asset_reference',
          sourceHandle: 'asset-output',
          targetHandle: 'asset-input',
          orderIndex: edges.length,
          config: null,
          createdAt: options.timestamp,
          updatedAt: options.timestamp,
        })
      }
    }

    const sheetNodeKey = `scene-ref-sheet-${scene.id}`
    const sheetActive = !scene.metadata?.storyboard_sheet_excluded
      && Boolean(sheetReference(scene))
      && nodeKeys.has(sheetNodeKey)
    if (sheetActive) {
      for (const edge of existingEdges) {
        if (edge.type !== 'asset_reference' || edge.target !== targetKey || edge.source === sheetNodeKey) continue
        const sourceNode = existingNodes.find(item => item.key === edge.source)
        if (!sourceNode || (sourceNode.kind !== 'asset' && sourceNode.kind !== 'digital_human')) continue
        const sheetEdgeKey = `scene-ref-edge-${edge.source}-${sheetNodeKey}`
        const alreadySheetConnected = existingEdges.some(item => item.source === edge.source && item.target === sheetNodeKey && item.type === 'asset_reference')
          || edges.some(item => item.source === edge.source && item.target === sheetNodeKey && item.type === 'asset_reference')
        if (alreadySheetConnected) continue
        edges.push({
          id: deterministicNegativeId(sheetEdgeKey),
          key: sheetEdgeKey,
          source: edge.source,
          target: sheetNodeKey,
          type: 'asset_reference',
          backendType: 'asset_reference',
          sourceHandle: 'asset-output',
          targetHandle: 'asset-input',
          orderIndex: edges.length,
          config: null,
          createdAt: options.timestamp,
          updatedAt: options.timestamp,
        })
      }
    }
  })

  return { nodes, edges }
}
