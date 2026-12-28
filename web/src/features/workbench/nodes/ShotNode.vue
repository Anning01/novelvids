<script setup lang="ts">
import { modelDuration } from '@/shared/videoDuration'
import {
  stripTrailingTotalDurationLine,
  sumPromptSegmentDurations,
  syncStoryboardSegmentTimeRanges,
} from '@/shared/directorPromptTokens'
import { tr } from '@/i18n'
import { referenceAudioUsage } from '@/shared/referenceAudioUsage'
import { extractVideoErrorText } from '@/shared/videoGenerationError'
import { videoRecoveryLabel } from '@/shared/videoRecovery'

import type { NodeProps } from '@vue-flow/core'
import type { MaterialMention, MaterialMentionMode, MaterialMentionOption } from '../components/materialMentionTypes'
import StoryboardSheetCard from '@/components/StoryboardSheetCard.vue'
import { boundPrompt, cachedModelPrompt, genericPrompt, modelPromptTexts, plainPrompt, resolveModelPrompt, type ModelPromptVersions, type OptimizationFacts } from '@/shared/sceneModelPrompt'
import { includeSheet, sheetReference } from '@/shared/storyboardSheetReference'
import { useSceneBlockingMap } from '@/shared/useSceneBlockingMap'
import { withBlockingReference } from '@/shared/sceneBlockingReference'
import type { AssetReferenceEdgeConfig, WorkbenchEdge, WorkbenchNode } from '../types/workbenchTypes'
import { computed, inject, markRaw, onScopeDispose, ref, watch } from 'vue'
import { Film, LoaderCircle, WandSparkles } from 'lucide-vue-next'
import type { Asset, Scene, Video, VideoGenerationModel } from '@/types'
import ResourceLibraryPicker from '@/features/resource-library/ResourceLibraryPicker.vue'
import type { VideoResource } from '@/features/resource-library/types'
import { notice } from '@/shared/notice'
import SceneVideoParameterPicker from '@/components/SceneVideoParameterPicker.vue'
import { disambiguateMaterialMentionNames, materialMentionAssetCategory } from '../components/materialMentionTypes'
import MediaGenerationModelSelector from '../components/MediaGenerationModelSelector.vue'
import WorkbenchNodeFrame from '../components/WorkbenchNodeFrame.vue'
import WorkbenchPromptEditorPanel from '../components/WorkbenchPromptEditorPanel.vue'
import WorkbenchVideoMedia from '../components/WorkbenchVideoMedia.vue'
import { assetSelectedImageCandidates, assetForWorkbenchNode } from '../config/assetConfig'
import {
  normalizeShotConfig,
  normalizeShotDuration,
  patchShotWorkbenchConfig,
  shotGenerationOptions,
  type ShotProjectDefaults,
  type ShotWorkbenchConfig,
} from '../config/shotConfig'
import { rememberVideoSettings } from '../config/generationPreferences'
import { registerWorkbenchPromptAction } from '../prompt/promptActionRegistry'
import { registerWorkbenchNodeRun } from '../run/nodeRunRegistry'
import { promptEditorFromData, workbenchPromptEditorKey } from '../prompt/promptEditor'
import { sceneHasRunningVideo } from '../graph/videoVersions'
import { deduplicateReferenceMedia, referencesMatch, sceneReferenceFromNode, shotCompletedActiveVideo } from '../graph/sceneReferenceMediaSync'
import { videoAspectRatio, videoCoverUrl, videoPixelSize, videoResolution } from '../graph/videoMedia'
import { useWorkbenchStore } from '../store/workbenchStore'
import { estimateVideoCost, matchSupportedOption } from '@/shared/modelPricing'
import { toGroupedWorkbenchOption } from '@/shared/groupedModelOptions'
import { buildVideoInputImageReferences, readVideoReferenceMedia, referencedVideoMedia, videoReferenceMentionSyntax } from '@/shared/scenePromptReferences'
import { normalizeSequentialReferenceMedia } from '@/shared/referenceMediaNaming'
import { TaskStatusEnum } from '@/types'

const props = defineProps<NodeProps>()
const store = useWorkbenchStore()
const promptEditor = inject(workbenchPromptEditorKey, null)
const scene = computed(() => props.data.scene as Scene)
const videos = computed(() => (props.data.videos || []) as Video[])
const videoModels = computed(() => (props.data.videoModelOptions || []) as VideoGenerationModel[])
const videoModelOptions = computed(() => videoModels.value.map(model => toGroupedWorkbenchOption(model)))
const selectedModel = computed(() => videoModels.value.find(item => item.config_id === config.value.modelType) || null)
const projectDefaults = computed<ShotProjectDefaults>(() => (
  props.data.project_defaults as ShotProjectDefaults | undefined
) || { aspectRatio: '9:16', resolution: '720p' })
const description = ref('')
const prompt = ref('')
const config = ref<ShotWorkbenchConfig>(normalizeShotConfig(scene.value, projectDefaults.value, videoModels.value))
const saving = ref(false)
const optimizing = ref(false)
let optimization: AbortController | undefined
onScopeDispose(() => optimization?.abort())
const activePromptModel = computed(() => {
  const saved = scene.value.metadata?.video_prompt_model
  if (typeof saved === 'string') return saved
  return [...modelPromptTexts(scene.value)].find(([, text]) => text === scene.value.prompt)?.[0] || ''
})
const sheetExcluded = computed(() => scene.value.metadata?.storyboard_sheet_excluded === true)
const hasSheetImage = computed(() => Boolean(sheetReference(scene.value)))
function renderPrompt(value: string, model: string, source = scene.value, excluded = sheetExcluded.value) {
  const cleaned = stripTrailingTotalDurationLine(value)
  return config.value.useLastFrame ? plainPrompt(cleaned, source) : boundPrompt(cleaned, source, model, excluded)
}
function sceneMedia(source: Scene, excluded: boolean) {
  const saved = readVideoReferenceMedia(source.metadata?.video_reference_media)
  const sheet = sheetReference(source)
  return sheet && !excluded ? includeSheet(saved, sheet) : saved
}

const measuredVideoSize = ref<{ width: number; height: number } | null>(null)

watch([scene, projectDefaults], ([value, defaults], [previous]) => {
  const preserveInput = previous?.id === value.id && previous.prompt === value.prompt &&
    previous.metadata?.video_prompt_model === value.metadata?.video_prompt_model
  description.value = value.description || ''
  const next = normalizeShotConfig(value, defaults, videoModels.value)
  if (!videoModels.value.some(item => item.config_id === next.modelType)) next.modelType = videoModels.value[0]?.config_id || null
  config.value = next
  if (!preserveInput) prompt.value = renderPrompt(value.prompt || '', activePromptModel.value, value)
}, { immediate: true })
watch(prompt, value => store.updateNodeDraft(props.id, { prompt_dirty: value !== (scene.value.prompt || '') }))
watch(videoModels, value => {
  if (!value.some(item => item.config_id === config.value.modelType)) {
    config.value.modelType = value[0]?.config_id || null
  }
}, { immediate: true })

const busy = computed(() => store.busySceneIds.includes(scene.value.id) || sceneHasRunningVideo(videos.value))
const promptEditorDefinition = computed(() => promptEditorFromData(props.data.prompt_editor))
const referenceLimits = computed(() => {
  const caps = selectedModel.value?.capabilities
  return caps ? {
    image: caps.max_reference_images, video: caps.max_reference_videos, audio: caps.max_reference_audios,
  } : promptEditorDefinition.value?.referenceLimits
})
const promptEditorConfig = computed(() => {
  const editor = promptEditorDefinition.value
  return editor && referenceLimits.value ? { ...editor, referenceLimits: referenceLimits.value } : editor
})
const promptEditorOpen = computed(() => props.data.prompt_editor_open === true && Boolean(promptEditorConfig.value))
const blockingMap = useSceneBlockingMap(() => promptEditorOpen.value ? scene.value : undefined)
const backendCanGenerate = computed(() => props.data.generate_capability === true)
const keyframesReady = computed(() => !config.value.useLastFrame || Boolean(config.value.firstFrameUrl && config.value.lastFrameUrl))
const generationMode = computed(() => config.value.useLastFrame ? 'keyframes' : 'reference')
const shotSubmitError = ref('')
const canGenerate = computed(() => Boolean(backendCanGenerate.value
  && selectedModel.value?.capabilities.generation_modes.includes(generationMode.value)
  && keyframesReady.value
  && !busy.value
  && !saving.value && !optimizing.value
  && (!activePromptModel.value || activePromptModel.value === selectedModel.value?.model_type)))
const activeVideoId = computed(() => {
  const configured = config.value.activeVideoId
  return configured && videos.value.some(video => video.id === configured) ? configured : videos.value[0]?.id || null
})
const activeVideo = computed(() => videos.value.find(video => video.id === activeVideoId.value) || videos.value[0] || null)
const activeVideoRunning = computed(() => Boolean(activeVideo.value
  && ![TaskStatusEnum.COMPLETED, TaskStatusEnum.FAILED, TaskStatusEnum.CANCELLED].includes(activeVideo.value.status)))
const activeVideoProgress = computed(() => {
  const current = activeVideo.value
  if (!current) return 0
  if (current.metadata?.cloud_generation_status === 'completed') return 100
  const raw = typeof current.progress === 'number' && Number.isFinite(current.progress)
    ? current.progress
    : (typeof current.metadata?.progress === 'number' && Number.isFinite(current.metadata.progress) ? current.metadata.progress : 0)
  return Math.max(0, Math.min(100, Math.round(raw)))
})
const activeVideoFailed = computed(() => Boolean(activeVideo.value
  && [TaskStatusEnum.FAILED, TaskStatusEnum.CANCELLED].includes(activeVideo.value.status)))
watch([activeVideoId, prompt, () => config.value.modelType], () => { shotSubmitError.value = '' })
watch(activeVideoRunning, (running) => { if (running) shotSubmitError.value = '' })
watch(activeVideoId, () => { measuredVideoSize.value = null })

const displayedVideoRatio = computed(() => {
  const measured = measuredVideoSize.value
  if (measured) return `${measured.width}:${measured.height}`
  return activeVideo.value ? videoAspectRatio(activeVideo.value) || config.value.aspectRatio : config.value.aspectRatio
})
const displayedVideoSize = computed(() => measuredVideoSize.value
  || (activeVideo.value ? videoPixelSize(activeVideo.value) : null))
const mediaSizeLabel = computed(() => {
  const resolution = activeVideo.value ? videoResolution(activeVideo.value) || config.value.resolution : config.value.resolution
  const declaredRatio = activeVideo.value ? videoAspectRatio(activeVideo.value) || config.value.aspectRatio : config.value.aspectRatio
  const size = displayedVideoSize.value
  const pixelSize = size ? `${Math.round(size.width)} × ${Math.round(size.height)}` : ''
  return [resolution, declaredRatio, pixelSize].filter(Boolean).join(' · ')
})
function mediaKindForNode(node: WorkbenchNode): MaterialMentionOption['mediaKind'] {
  if (node.kind === 'video_media' || node.kind === 'video_result' || node.kind === 'shot') return 'video'
  if (node.kind === 'audio_media' || node.kind === 'audio_reference') return 'audio'
  if (node.kind === 'image_media' || node.kind === 'digital_human') return 'image'
  if (node.kind === 'asset') {
    const linkedAsset = assetForWorkbenchNode(node)
    return linkedAsset && assetSelectedImageCandidates(linkedAsset).length > 0 ? 'image' : 'text'
  }
  return 'text'
}

function previewUrlForNode(node: WorkbenchNode) {
  if (node.kind === 'asset') {
    const asset = assetForWorkbenchNode(node)
    const image = asset ? assetSelectedImageCandidates(asset).at(0) : undefined
    return image?.previewUrl || image?.thumbnailUrl || image?.url || ''
  }
  if (node.kind === 'shot') return shotCompletedActiveVideo(node, store.videos)?.url || ''
  if (node.kind === 'video_result') return (node.data.video as Video | undefined)?.url || ''
  if (node.kind === 'digital_human')
    return (node.data.resource as { image_url?: string } | undefined)?.image_url || ''
  if (node.kind === 'audio_reference')
    return (node.data.resource as { avatar_url?: string } | undefined)?.avatar_url || ''
  return typeof node.data.url === 'string' ? node.data.url : ''
}

function promptForNode(node: WorkbenchNode) {
  if (node.kind === 'asset') {
    const asset = assetForWorkbenchNode(node)
    return asset?.description || asset?.base_traits || ''
  }
  return typeof node.data.prompt === 'string' ? node.data.prompt : ''
}

function referenceMode(edge: WorkbenchEdge, node: WorkbenchNode): MaterialMentionMode {
  const configured = (edge.config as AssetReferenceEdgeConfig | null)?.inputMode
  if (configured && configured !== 'auto') return configured
  if (node.kind === 'asset') {
    const localMode = config.value.referenceModes[String(node.id)]
    if (localMode === 'prompt') return 'prompt_injection'
    if (localMode === 'image') return 'reference_image'
  }
  const mediaKind = mediaKindForNode(node)
  if (mediaKind === 'video') return 'reference_video'
  if (mediaKind === 'audio') return 'reference_audio'
  if (mediaKind === 'image') return 'reference_image'
  return 'prompt_injection'
}

const referenceEdges = computed(() => store.edges
  .filter(edge => edge.type === 'asset_reference' && edge.target === props.id)
  .sort((left, right) => left.orderIndex - right.orderIndex || left.id - right.id))

const materialOptions = computed<MaterialMentionOption[]>(() => disambiguateMaterialMentionNames(
  referenceEdges.value.flatMap((edge) => {
    const source = store.nodeByKey(edge.source)
    if (!source) return []
    const mediaKind = mediaKindForNode(source)
    const previewUrl = previewUrlForNode(source)
    const reference = sceneReferenceFromNode(source, store.videos)
    const syntax = typeof source.data.reference_syntax === 'string' && source.data.reference_syntax
      ? source.data.reference_syntax
      : reference ? videoReferenceMentionSyntax(reference) : undefined
    const base = {
      nodeKey: source.key,
      ...(syntax ? { syntax } : {}),
      name: source.title.trim() || source.key,
      sourceName: source.title.trim() || source.key,
      prompt: promptForNode(source),
      previewUrl,
      hasImage: mediaKind === 'image' && Boolean(previewUrl),
      mediaKind,
      assetCategory: source.kind === 'asset'
        ? materialMentionAssetCategory((source.data.asset as Asset | undefined)?.asset_type)
        : source.kind === 'digital_human' ? 'person' as const : undefined,
    }
    if (source.kind !== 'asset' || referenceMode(edge, source) !== 'reference_image') return [base]
    const candidates = assetSelectedImageCandidates(assetForWorkbenchNode(source)!)
    if (candidates.length <= 1) return [base]
    return candidates.map(candidate => ({
      ...base,
      mentionKey: `${source.key}:image:${candidate.displayIndex}`,
      name: tr('{p0}-图{p1}', { p0: base.name, p1: candidate.displayIndex + 1 }),
      previewUrl: candidate.previewUrl || candidate.thumbnailUrl || candidate.url,
      hasImage: true,
      mediaKind: 'image' as const,
    }))
  }),
))

const materialMentions = computed<MaterialMention[]>(() => {
  const connected = disambiguateMaterialMentionNames(referenceEdges.value.flatMap((edge) => {
    const source = store.nodeByKey(edge.source)
    if (!source) return []
    return materialOptions.value
      .filter(option => option.nodeKey === edge.source)
      .map((option, index) => ({
        ...option,
        edgeKey: `${edge.key}:${option.mentionKey || index}`,
        connectionKey: edge.key,
        mode: referenceMode(edge, source),
      }))
  }))
  const connectedRefs = referenceEdges.value.flatMap((edge) => {
    const source = store.nodeByKey(edge.source)
    const reference = source ? sceneReferenceFromNode(source, store.videos) : null
    return reference ? [reference] : []
  })
  const refs = normalizeSequentialReferenceMedia(
    withBlockingReference(scene.value, sceneMedia(scene.value, sheetExcluded.value))
      .filter(reference => !connectedRefs.some(item => referencesMatch(item, reference))),
  )
  const text = activePromptModel.value ? genericPrompt(scene.value) + '\n' + prompt.value : prompt.value
  const saved = referencedVideoMedia(text, refs)
    .map(reference => ({
      nodeKey: props.id,
      edgeKey: `saved:${videoReferenceMentionSyntax(reference)}`,
      syntax: videoReferenceMentionSyntax(reference),
      name: reference.name || (reference.type === 'image' ? tr('参考图片') : reference.type === 'audio' ? tr('参考音频') : tr('参考视频')),
      prompt: '',
      previewUrl: reference.mention_url === scene.value.blocking_reference?.mention_url && scene.value.blocking_reference ? blockingMap.image.value : reference.url,
      hasImage: reference.type === 'image',
      mediaKind: reference.type,
      mode: reference.type === 'image'
        ? 'reference_image' as const
        : reference.type === 'audio'
          ? 'reference_audio' as const
          : 'reference_video' as const,
    }))
  return [...connected, ...saved]
})
const editorMaterials = computed(() => [
  ...materialOptions.value,
  ...materialMentions.value.filter(item => item.syntax && item.edgeKey.startsWith('saved:')),
])
const referenceImageCount = computed(() => materialMentions.value.filter(item => item.mode === 'reference_image').length)
const referenceVideoCount = computed(() => materialMentions.value.filter(item => item.mode === 'reference_video').length)
const referenceAudioCount = computed(() => materialMentions.value.filter(item => item.mode === 'reference_audio').length)
const promptInjectionCount = computed(() => materialMentions.value.filter(item => item.mode === 'prompt_injection').length)
const assetInputSummary = computed(() => {
  const limits = referenceLimits.value
  return tr('图片 {p0}/{p1} · 视频 {p2}/{p3} · 音频 {p4}/{p5} · 提示词 {p6}', {
    p0: referenceImageCount.value, p1: !limits ? '–' : (limits.image ?? '∞'),
    p2: referenceVideoCount.value, p3: !limits ? '–' : (limits.video ?? '∞'),
    p4: referenceAudioCount.value, p5: !limits ? '–' : (limits.audio ?? '∞'), p6: promptInjectionCount.value,
  })
})

const shotReferenceLimitError = computed(() => {
  const caps = selectedModel.value?.capabilities
  if (!caps || generationMode.value !== 'reference') return ''
  if (caps.max_reference_images != null && referenceImageCount.value > caps.max_reference_images) {
    return tr('参考图片超过 {p0} 张（包含资产图）', { p0: caps.max_reference_images })
  }
  if (caps.max_reference_videos != null && referenceVideoCount.value > caps.max_reference_videos) {
    return tr('参考视频超过 {p0} 个', { p0: caps.max_reference_videos })
  }
  const connectedRefs = referenceEdges.value.flatMap((edge) => {
    const source = store.nodeByKey(edge.source)
    const reference = source ? sceneReferenceFromNode(source, store.videos) : null
    return reference ? [reference] : []
  })
  const text = activePromptModel.value ? genericPrompt(scene.value) + '\n' + prompt.value : prompt.value
  const savedRefs = referencedVideoMedia(
    text,
    normalizeSequentialReferenceMedia(
      withBlockingReference(scene.value, sceneMedia(scene.value, sheetExcluded.value))
        .filter(reference => !connectedRefs.some(item => referencesMatch(item, reference))),
    ),
  )
  const allMedia = [...connectedRefs, ...savedRefs]
  const videoDuration = allMedia
    .filter(item => item.type === 'video')
    .reduce((total, item) => total + (item.duration || 0), 0)
  if (videoDuration > caps.reference_video_total_duration_max + 0.001) {
    return tr('参考视频总时长超过 {p0} 秒', { p0: caps.reference_video_total_duration_max })
  }
  for (const item of allMedia) {
    if (!item.size_bytes) continue
    if (item.type === 'image' && caps.reference_image_max_size_mb != null && item.size_bytes > caps.reference_image_max_size_mb * 1024 * 1024) {
      return tr('单张参考图片不能超过 {p0}MB', { p0: caps.reference_image_max_size_mb })
    }
    if (item.type === 'video' && caps.reference_video_max_size_mb != null && item.size_bytes > caps.reference_video_max_size_mb * 1024 * 1024) {
      return tr('单个参考视频不能超过 {p0}MB', { p0: caps.reference_video_max_size_mb })
    }
    if (item.type === 'audio' && caps.reference_audio_max_size_mb != null && item.size_bytes > caps.reference_audio_max_size_mb * 1024 * 1024) {
      return tr('单段参考音频不能超过 {p0}MB', { p0: caps.reference_audio_max_size_mb })
    }
  }
  const audioDurations = allMedia
    .filter(item => item.type === 'audio')
    .map(item => item.duration ?? null)
  while (audioDurations.length < referenceAudioCount.value) audioDurations.push(null)
  const audioCheck = referenceAudioUsage(audioDurations, caps)
  if (audioCheck.error) return audioCheck.error
  const totalRefs = referenceImageCount.value + referenceVideoCount.value + Math.max(referenceAudioCount.value, audioCheck.count)
  if (caps.max_total_references != null && totalRefs > caps.max_total_references) {
    return tr('参考素材总数超过 {p0} 个（当前共 {p1} 个）', { p0: caps.max_total_references, p1: totalRefs })
  }
  return ''
})
function normalizedDraftConfig(): ShotWorkbenchConfig {
  const duration = normalizeShotDuration(config.value.duration, selectedModel.value?.capabilities)
  return {
    ...config.value,
    duration,
    modelType: config.value.modelType === null ? null : Number(config.value.modelType),
  }
}

async function save(metadata: Scene['metadata'] = {}, nextPrompt = prompt.value, source = scene.value) {
  saving.value = true
  try {
    const nextConfig = normalizedDraftConfig()
    config.value = nextConfig
    const baseMetadata = source === scene.value
      ? (store.scenes.find(item => item.id === scene.value.id)?.metadata ?? source.metadata)
      : source.metadata
    await store.saveScene(scene.value.id, {
      description: description.value,
      prompt: nextPrompt,
      duration: nextConfig.duration,
      asset_ids: referenceEdges.value
        .map(edge => store.nodeByKey(edge.source))
        .filter((node): node is WorkbenchNode => node?.kind === 'asset')
        .map(node => node.id),
      metadata: patchShotWorkbenchConfig({ ...baseMetadata, ...metadata }, nextConfig),
    })
  } finally {
    saving.value = false
  }
}

function optimizationFacts(): OptimizationFacts {
  const cfg = config.value
  const submitted: OptimizationFacts['submitted_media'] = []
  if (cfg.useLastFrame) {
    if (cfg.firstFrameUrl) submitted.push({type: 'image', label: tr('首帧')})
    if (cfg.lastFrameUrl) submitted.push({type: 'image', label: tr('尾帧')})
  } else {
    const imageSources = referenceEdges.value.flatMap(edge => {
      const node = store.nodeByKey(edge.source)
      const asset = node?.kind === 'asset' && assetForWorkbenchNode(node)
      if (!asset) return []
      return [{assetId: asset.id, label: asset.canonical_name, mentionNames: [asset.canonical_name, ...(asset.aliases || [])],
        imageUrls: assetSelectedImageCandidates(asset).map(item => item.url)}]
    })
    const references = deduplicateReferenceMedia([
      ...withBlockingReference(scene.value, sceneMedia(scene.value, sheetExcluded.value)),
      ...store.connectedShotReferenceMedia(scene.value.id),
    ])
    const maxImages = selectedModel.value?.capabilities.max_reference_images
    for (const image of buildVideoInputImageReferences(prompt.value, imageSources, references, maxImages == null ? Infinity : maxImages)) {
      submitted.push({type: 'image', label: image.label})
    }
    for (const ref of materialMentions.value) {
      if (ref.mode === 'reference_video') submitted.push({type: 'video', label: ref.name})
      if (ref.mode === 'reference_audio') submitted.push({type: 'audio', label: ref.name})
    }
  }
  return {generic_prompt: plainPrompt(prompt.value, scene.value), duration: cfg.duration,
    aspect_ratio: cfg.aspectRatio, generation_mode: generationMode.value, submitted_media: submitted}
}

function promptVersions(): ModelPromptVersions {
  return {...(scene.value.metadata?.video_prompt_versions as ModelPromptVersions || {})}
}

const reusablePrompt = computed(() => {
  const model = selectedModel.value
  if (!model || activePromptModel.value) return undefined
  return cachedModelPrompt(scene.value, model, optimizationFacts(), promptVersions())
})

async function restoreGeneric() {
  const versions = promptVersions()
  const model = activePromptModel.value
  if (versions[model]) versions[model] = {...versions[model], prompt: plainPrompt(prompt.value, scene.value)}
  const generic = genericPrompt(scene.value)
  const text = renderPrompt(generic, '')
  await save({video_prompt_model: '', video_prompt_versions: versions}, text)
  prompt.value = text
}

async function togglePrompt() {
  if (saving.value || optimizing.value) return
  const controller = new AbortController()
  optimization = controller
  try {
    if (activePromptModel.value) { await restoreGeneric(); return }
    const model = selectedModel.value
    if (!model || !prompt.value.trim()) return
    const facts = optimizationFacts()
    const input = JSON.stringify(facts)
    const versions = promptVersions()
    const sourceId = scene.value.id
    const cached = reusablePrompt.value
    optimizing.value = !cached
    const draft = cached ?? await resolveModelPrompt(scene.value, model, facts, versions, controller.signal)
    if (controller.signal.aborted || sourceId !== scene.value.id || model.config_id !== selectedModel.value?.config_id) return
    if (input !== JSON.stringify(optimizationFacts())) {
      notice.info(tr('分镜内容已修改，请按当前内容重新优化'))
      return
    }
    versions[model.model_type] = {prompt: draft, input}
    const text = renderPrompt(draft, model.model_type)
    await save({generic_video_prompt: facts.generic_prompt, video_prompt_model: model.model_type, video_prompt_versions: versions}, text)
    prompt.value = text
  } catch (error) {
    if (!controller.signal.aborted) notice.error((error as Error).message)
  } finally {
    optimizing.value = false
  }
}

function rememberSheetTask(taskId: string) {
  // Closing the floating panel stops its poll. Reopening resumes from this task.
  const current = store.scenes.find(item => item.id === scene.value.id)
  if (!current) return
  const sheet = current.metadata?.storyboard_sheet as Record<string, unknown> | undefined
  current.metadata = {...current.metadata, storyboard_sheet: {...sheet, task_id: taskId, status: 'pending'}}
}

async function useSheet(source: Scene) {
  try {
    const text = renderPrompt(prompt.value, activePromptModel.value, source, false)
    await save({ storyboard_sheet_excluded: false, video_reference_media: sceneMedia(source, false) }, text, source)
    prompt.value = text
  } catch (error) { notice.error((error as Error).message) }
}

const libraryOpen = ref(false)
async function addLibraryReferences(items: VideoResource[]) {
  const existing = store.libraryVideoReferences(scene.value.id)
  const additions = items.filter(item => !existing.some(current => current.library_resource_id === item.id))
  const caps = selectedModel.value?.capabilities
  if (!caps || (caps.max_reference_videos != null && existing.length + additions.length > caps.max_reference_videos) || existing.reduce((total, item) => total + (item.duration || 0), 0) + additions.reduce((total, item) => total + item.duration, 0) > caps.reference_video_total_duration_max + 0.001) {
    notice.error(tr('参考视频数量或总时长超过当前模型限制'))
    return
  }
  for (const resource of additions) {
    const target = store.nodeByKey(props.id)
    const item = store.addLibraryVideo(resource, { x: (target?.position.x || 0) - 430, y: (target?.position.y || 0) + existing.length * 60 })
    store.connectMediaNode(item.key, props.id)
  }
  libraryOpen.value = false
  notice.info(tr('视频已连接，请在提示词中通过 @ 选择引用'))
}

async function generate() {
  if (!canGenerate.value || config.value.modelType === null) return
  if (shotReferenceLimitError.value) {
    shotSubmitError.value = shotReferenceLimitError.value
    notice.error(shotReferenceLimitError.value)
    return
  }
  shotSubmitError.value = ''
  rememberVideoSettings(config.value, selectedModel.value?.capabilities)
  try {
    await save()
    await store.generateVideo(
      scene.value.id,
      config.value.modelType,
      shotGenerationOptions(config.value, selectedModel.value?.capabilities),
    )
  } catch (error) {
    const message = error instanceof Error && error.message.trim() ? error.message.trim() : tr('视频生成失败')
    shotSubmitError.value = message
    notice.error(message)
  }
}

const shotEstimateInputs = computed(() => {
  const effectiveDuration = normalizeShotDuration(
    config.value.duration,
    selectedModel.value?.capabilities,
    config.value.resolution,
  )
  if (generationMode.value === 'keyframes') {
    return {
      duration: effectiveDuration,
      hasVideoReference: false,
      inputVideoSeconds: 0,
      inputImageCount: Number(Boolean(config.value.firstFrameUrl)) + Number(Boolean(config.value.lastFrameUrl)),
    }
  }
  const imageSources = referenceEdges.value.flatMap((edge) => {
    const node = store.nodeByKey(edge.source)
    if (!node || node.kind !== 'asset' || referenceMode(edge, node) !== 'reference_image') return []
    const asset = assetForWorkbenchNode(node)
    if (!asset) return []
    return [{
      assetId: asset.id,
      label: asset.canonical_name,
      mentionNames: [asset.canonical_name, ...(asset.aliases || [])],
      imageUrls: assetSelectedImageCandidates(asset).map(item => item.url),
    }]
  })
  const nonLibraryConnected = store.connectedShotReferenceMedia(scene.value.id)
    .filter(item => !item.library_resource_id)
  const savedReferences = sceneMedia(scene.value, sheetExcluded.value)
    .filter(item => !item.library_resource_id)
  const mergedNonLibrary = normalizeSequentialReferenceMedia(
    deduplicateReferenceMedia([
      ...withBlockingReference(scene.value, savedReferences),
      ...nonLibraryConnected,
    ]),
  )
  const candidateMedia = deduplicateReferenceMedia([
    ...mergedNonLibrary,
    ...store.libraryVideoReferences(scene.value.id),
  ])
  const referenceText = activePromptModel.value
    ? `${genericPrompt(scene.value)}\n${prompt.value}`
    : prompt.value
  const assetPrompt = activePromptModel.value
    ? (genericPrompt(scene.value) || prompt.value)
    : prompt.value
  const referencedVideos = referencedVideoMedia(referenceText, candidateMedia)
    .filter(item => item.type === 'video')
  const maxImages = selectedModel.value?.capabilities.max_reference_images
  const referencedImages = buildVideoInputImageReferences(
    assetPrompt,
    imageSources,
    candidateMedia,
    maxImages == null ? Infinity : maxImages,
    Boolean(activePromptModel.value),
    referenceText,
  )
  return {
    duration: effectiveDuration,
    hasVideoReference: referencedVideos.length > 0,
    inputVideoSeconds: referencedVideos.reduce((sum, item) => sum + (Number(item.duration) || 0), 0),
    inputImageCount: referencedImages.length,
  }
})

registerWorkbenchPromptAction(props.id, {
  id: 'shot-video-generation',
  get label() { return tr('生成视频') },
  get busyLabel() { return tr('提交生成中') },
  enabled: canGenerate,
  busy,
  progress: computed(() => activeVideoRunning.value ? activeVideoProgress.value : null),
  cost: computed(() => estimateVideoCost(
    selectedModel.value?.pricing,
    config.value.resolution,
    shotEstimateInputs.value.duration,
    shotEstimateInputs.value.hasVideoReference,
    shotEstimateInputs.value.inputVideoSeconds,
    shotEstimateInputs.value.inputImageCount,
  )),
  costPricing: computed(() => selectedModel.value?.pricing),
  controls: [
    {
      id: 'shot-video-generation-model',
      component: markRaw(MediaGenerationModelSelector),
      props: computed(() => ({
        options: videoModelOptions.value,
        get label() { return tr('视频模型') },
      })),
      modelValue: computed(() => config.value.modelType),
      updateModelValue(value) {
        const modelType = Number(value)
        if (!Number.isFinite(modelType) || config.value.modelType === modelType) return
        optimization?.abort()
        config.value.modelType = modelType
        rememberVideoSettings(config.value, selectedModel.value?.capabilities)
        if (activePromptModel.value && activePromptModel.value !== selectedModel.value?.model_type && genericPrompt(scene.value)) {
          void restoreGeneric().catch(error => notice.error(error.message))
        }
      },
    },
    {
      id: 'shot-video-generation-parameters',
      component: markRaw(SceneVideoParameterPicker),
      props: computed(() => ({
        model: selectedModel.value,
        mode: generationMode.value,
        duration: config.value.duration,
        aspectRatio: config.value.aspectRatio,
        resolution: config.value.resolution,
        outputFormat: config.value.outputFormat,
        returnLastFrame: false,
        showReturnLastFrame: false,
        showAudioEnhancement: false,
      })),
      modelValue: computed(() => ({
        duration: config.value.duration,
        aspectRatio: config.value.aspectRatio,
        resolution: config.value.resolution,
        outputFormat: config.value.outputFormat,
      })),
      updateModelValue() {},
      events: {
        'update:duration': (value) => {
          const duration = Number(value)
          if (!Number.isFinite(duration)) return
          config.value.duration = duration
          rememberVideoSettings(config.value, selectedModel.value?.capabilities)
        },
        'update:aspectRatio': (value) => {
          if (typeof value !== 'string') return
          config.value.aspectRatio = value
          rememberVideoSettings(config.value, selectedModel.value?.capabilities)
        },
        'update:resolution': (value) => {
          if (typeof value !== 'string') return
          config.value.resolution = value
          rememberVideoSettings(config.value, selectedModel.value?.capabilities)
        },
        'update:outputFormat': (value) => {
          if (typeof value !== 'string') return
          config.value.outputFormat = value
          rememberVideoSettings(config.value, selectedModel.value?.capabilities)
        },
      },
    },
  ],
  run: generate,
})
registerWorkbenchNodeRun(props.id, { enabled: canGenerate, run: generate })

function updatePrompt(value: string) {
  const synced = syncStoryboardSegmentTimeRanges(value)
  prompt.value = synced
  const summed = sumPromptSegmentDurations(synced)
  if (summed !== null) {
    const nextSeconds = Math.max(1, Math.round(summed))
    config.value.duration = selectedModel.value
      ? modelDuration(nextSeconds, selectedModel.value.capabilities, config.value.resolution)
      : nextSeconds
  }
}

function addMaterialReference(material: MaterialMentionOption, nextPrompt: string) {
  if (!referenceEdges.value.some(edge => edge.source === material.nodeKey)
    && !materialMentions.value.some(item => item.syntax && item.syntax === material.syntax)) return
  updatePrompt(nextPrompt)
}

function handlePromptFocusOut(event: FocusEvent) {
  const panel = event.currentTarget as HTMLElement | null
  if (event.relatedTarget instanceof Node && panel?.contains(event.relatedTarget)) return
  void save()
}

watch([selectedModel, generationMode], ([model]) => {
  const capabilities = model?.capabilities
  if (!capabilities) return
  const ratios = capabilities.aspect_ratios_by_mode[generationMode.value] || capabilities.aspect_ratios
  const matchedRes = matchSupportedOption(capabilities.resolutions, config.value.resolution)
  if (matchedRes) {
    config.value.resolution = matchedRes as ShotWorkbenchConfig['resolution']
  } else {
    config.value.resolution = (matchSupportedOption(capabilities.resolutions, capabilities.default_resolution)
      ?? capabilities.resolutions[0]) as ShotWorkbenchConfig['resolution']
  }
  if (!ratios.includes(config.value.aspectRatio)) {
    config.value.aspectRatio = (ratios.includes(capabilities.default_aspect_ratio)
      ? capabilities.default_aspect_ratio
      : ratios[0]) as ShotWorkbenchConfig['aspectRatio']
  }
  config.value.duration = modelDuration(config.value.duration, capabilities, config.value.resolution)
  if (!capabilities.output_formats.includes(config.value.outputFormat)) {
    config.value.outputFormat = capabilities.default_output_format
  }
  if (!capabilities.supports_audio) config.value.generateAudio = false
}, { immediate: true })

</script>

<template>
  <div class="workbench-node-component">
    <ResourceLibraryPicker v-if="libraryOpen" :open="libraryOpen" :model-config-id="selectedModel?.config_id" :max-selection="selectedModel?.capabilities.max_reference_videos == null ? 99 : selectedModel.capabilities.max_reference_videos" @close="libraryOpen = false" @choose="addLibraryReferences" />
    <WorkbenchNodeFrame
      v-bind="props"
      :data="{
        ...data,
        kind: 'shot',
        title: tr('视频 {p0}', { p0: String(scene.sequence).padStart(2, '0') }),
        status: busy ? 'running' : ((activeVideoFailed || Boolean(shotSubmitError)) ? 'failed' : 'ready'),
        body_flush: true,
        body_draggable: true,
        floating_header: true,
        borderless_media: true,
      }"
    >
      <template #toolbar-actions>
        <button
          type="button"
          :disabled="busy || config.useLastFrame || (selectedModel?.capabilities.max_reference_videos != null && selectedModel.capabilities.max_reference_videos <= 0)"
          :aria-label="tr('从资源库选择视频')"
          :title="tr('从资源库选择视频')"
          @click.stop="libraryOpen = true"
        >
          <Film :size="16" aria-hidden="true" />
        </button>
      </template>
      <template #meta>
        <span class="workbench-node-frame__media-size">{{ mediaSizeLabel }}</span>
        <span class="workbench-shot-media__asset-summary" :aria-label="tr('资产输入 {p0} 个，{p1}', { p0: referenceEdges.length, p1: assetInputSummary })">
          <strong>{{ tr('资产输入') }}</strong>
          <small>{{ referenceEdges.length }} {{ tr('个') }}</small>
          <span>{{ assetInputSummary }}</span>
        </span>
      </template>
      <div class="workbench-node-content workbench-media-node workbench-video-production">
        <WorkbenchVideoMedia
          :src="activeVideo?.url || ''"
          :poster="activeVideo ? videoCoverUrl(activeVideo) : ''"
          :title="tr('视频 {p0}', { p0: String(scene.sequence).padStart(2, '0') })"
          :ratio="displayedVideoRatio"
          :running="activeVideoRunning"
          :running-label="videoRecoveryLabel(activeVideo)"
          :failure-label="videoRecoveryLabel(activeVideo)"
          :failed="activeVideoFailed || Boolean(shotSubmitError)"
          :error="shotSubmitError || (activeVideoFailed ? extractVideoErrorText(activeVideo?.metadata, tr('视频生成失败')) : '')"
          :progress="activeVideoProgress"
          :empty-label="tr('视频尚未生成')"
          @metadata="measuredVideoSize = $event"
        />
      </div>
    </WorkbenchNodeFrame>

    <WorkbenchPromptEditorPanel
      v-if="promptEditorConfig"
      :open="promptEditorOpen"
      :node-key="props.id"
      :config="promptEditorConfig"
      :model-value="prompt"
      :materials="editorMaterials"
      :mentions="materialMentions"
      @update:model-value="updatePrompt"
      @add="addMaterialReference"
      @close="promptEditor?.close(props.id)"
      @focus-reference="promptEditor?.focusReference($event)"
      @remove-reference="promptEditor?.removeReference($event)"
      @focusout="handlePromptFocusOut"
    >
      <template #header-actions>
        <StoryboardSheetCard v-if="(store.projectConfig.storyboard_enabled && !hasSheetImage) || (hasSheetImage && sheetExcluded)"
          :scene="scene" :enabled="Boolean(store.projectConfig.storyboard_enabled)" :can-use="sheetExcluded"
          :before-generate="() => save()" @submitted="rememberSheetTask" @updated="useSheet" @use="useSheet(scene)" />
      </template>
      <template #footer-actions>
        <button type="button" class="workbench-prompt-panel__secondary-action"
          :aria-pressed="Boolean(activePromptModel)" :aria-busy="saving || optimizing"
          :disabled="saving || optimizing || (activePromptModel ? !genericPrompt(scene) : !selectedModel || !prompt.trim())"
          @click="togglePrompt">
          <LoaderCircle v-if="optimizing" class="workbench-prompt-panel__action-spinner" :size="13" />
          <WandSparkles v-else :size="13" />
          {{ optimizing ? tr('优化中') : saving ? tr('切换中') : activePromptModel ? tr('使用通用 Prompt') : reusablePrompt ? tr('使用优化稿') : tr('模型 Skills 优化') }}
        </button>
      </template>
    </WorkbenchPromptEditorPanel>
  </div>
</template>

<style scoped>
.workbench-video-production {
  position: relative;
  overflow: hidden;
  border-radius: 14px;
  background: transparent;
  gap: 0;
}
</style>
