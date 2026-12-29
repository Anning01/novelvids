<script setup lang="ts">
import { modelDuration } from '@/shared/videoDuration'
import { provide } from 'vue'
import { useCreationAgentStore } from '@/features/creation-agent/store'
import { skillsApi } from '@/features/creation-agent/skillsApi'
import ImageModelSelect from '@/components/ImageModelSelect.vue'
import StoryboardGeneratePanel, { type StoryboardGenerateConfirmPayload } from '@/components/StoryboardGeneratePanel.vue'
import BillingPriceTag from '@/components/BillingPriceTag.vue'
import { estimateVideoCost, matchSupportedOption } from '@/shared/modelPricing'
import { money } from '@/features/billing/recordDisplay'
import { tr } from '@/i18n'
import VideoEnhanceButton from '@/features/video-export/VideoEnhanceButton.vue'
import VideoAudioEnhanceButton from '@/features/video-export/VideoAudioEnhanceButton.vue'
import VideoLastFrameButton from '@/components/VideoLastFrameButton.vue'

import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  Boxes,
  Bot,
  Clapperboard,
  Compass,
  Copy,
  GripVertical,
  ImageIcon,
  LoaderCircle,
  Maximize2,
  MonitorPlay,
  PanelsTopLeft,
  Plus,
  RefreshCw,
  Sparkles,
  Trash2,
  Upload,
  UsersRound,
  Workflow,
  WandSparkles,
} from 'lucide-vue-next'
import AppSelect from '@/components/AppSelect.vue'
import { toGroupedSelectOption } from '@/shared/groupedModelOptions'
import AssetCreateDialog from '@/components/AssetCreateDialog.vue'
import AudioReferencePicker from '@/components/AudioReferencePicker.vue'
import ChapterDetailDrawer from '@/components/ChapterDetailDrawer.vue'
import DeferredVideoPlayer from '@/components/DeferredVideoPlayer.vue'
import StoryboardAssetCard from '@/components/StoryboardAssetCard.vue'
import ImageLightbox from '@/components/ImageLightbox.vue'
import SceneAssetVariantPicker, { type SceneAssetVariantSelection } from '@/components/SceneAssetVariantPicker.vue'
import { boundPrompt, cachedModelPrompt, genericPrompt, modelPromptTexts, plainPrompt, resolveModelPrompt } from '@/shared/sceneModelPrompt'
import { bindBlocking, unbindBlocking, withBlockingReference } from '@/shared/sceneBlockingReference'
import { bindSheet, unbindSheet, includeSheet, sheetReference, SHEET_ID } from '@/shared/storyboardSheetReference'
import SceneBlockingMapAction from '@/components/SceneBlockingMapAction.vue'
import StoryboardSheetCard from '@/components/StoryboardSheetCard.vue'
import { storyboardGallery, storyboardGalleryKey, type PreviewImage } from '@/shared/imageGallery'
import { modelImageMentions } from '@/shared/modelImageMentions'
import {
  stripTrailingTotalDurationLine,
  sumPromptSegmentDurations,
  syncStoryboardSegmentTimeRanges,
} from '@/shared/directorPromptTokens'
import ScenePromptEditor, { type ScenePromptMentionOption } from '@/components/ScenePromptEditor.vue'
import ScenePromptFocusDialog from '@/components/ScenePromptFocusDialog.vue'
import SaveVideoToLibrary from '@/features/resource-library/SaveVideoToLibrary.vue'
import SceneReferenceMediaBar from '@/components/SceneReferenceMediaBar.vue'
import SceneVideoParameterPicker from '@/components/SceneVideoParameterPicker.vue'
import ShortDramaBatchVideoDialog, { type BatchVideoGenerationRequest, type BatchVideoSceneOption } from '@/components/ShortDramaBatchVideoDialog.vue'
import ShortDramaSceneStatusRail from '@/components/ShortDramaSceneStatusRail.vue'
import AppButton from '@/components/AppButton.vue'
import ShortDramaWorkspaceShell from '@/components/ShortDramaWorkspaceShell.vue'
import type { AgentChange, AgentTarget } from '@/features/creation-agent/types'
import SceneVideoGenerationHistory from '@/components/SceneVideoGenerationHistory.vue'
import VideoGenerationErrorState from '@/components/VideoGenerationErrorState.vue'
import VideoGenerationProgress from '@/components/VideoGenerationProgress.vue'
import { extractVideoErrorText } from '@/shared/videoGenerationError'
import CreativeCanvas from '@/features/workbench/pages/CreativeCanvas.vue'
import WorkbenchCanvasIdentity from '@/features/workbench/components/WorkbenchCanvasIdentity.vue'
import { videoCoverUrl } from '@/features/workbench/graph/videoMedia'
import { useWorkbenchStore } from '@/features/workbench/store/workbenchStore'
import { api, ApiRequestError, mediaUrl, sleep, retryableStatusError } from '@/api'
import { isAbortError, pollUntilTerminal } from '@/features/workbench/execution/workbenchAsync'
import { appConfirm } from '@/shared/confirmDialog'
import { useAuthStore } from '@/features/auth/authStore'
import { notice } from '@/shared/notice'
import { episodeDisplayLabel, stripChapterOrdinal } from '@/shared/chapterTitle'
import { chapterHasCompletedVideo } from '@/shared/chapterVideoTimeline'
import { resolveSceneGenerationState, type SceneStatusRailItem } from '@/shared/sceneGenerationStatus'
import { replaceSceneAssetSelection, updateSceneAssetSelection, selectedVariantIds, readSceneVariantBindings, type SceneVariantBindings } from '@/shared/sceneAssetSelection'
import { readVideoReferenceMedia as readReferenceMedia, buildVideoInputImageReferences, referencedVideoMedia, videoReferenceMentionSyntax } from '@/shared/scenePromptReferences'
import { isSystemReferenceMedia, normalizeSequentialReferenceMedia } from '@/shared/referenceMediaNaming'
import { readShortDramaSettings } from '@/shared/shortDramaProject'
import { readAutoEnhancement, readAutoAudioEnhancement, audioEnhancementEstimate, isVideoGenerationActive, autoEnhancementLabel, preserveAutoEnhancement, autoEnhancementAvailable, currentAutoEnhancement, enhancementEstimate } from '@/shared/autoEnhancement'
import { exportApi, type EnhancementModel } from '@/features/video-export/api'
import { analysisGate } from '@/shared/analysisGate'
import { nextManualSceneSequence } from '@/shared/manualSceneSequence'
import { formatVideoGenerationError } from '@/shared/videoGenerationError'
import {
  hasLastFrameContinuity,
  injectLastFrameContinuityInstruction,
  isPreviousSceneTailReference,
  rebaseLastFrameContinuity,
  stripLastFrameContinuityInstruction,
  transitionTailFrameBetweenModes,
  type FirstFrameSource,
} from '@/shared/lastFrameContinuity'
import { buildVoiceReferenceMappings, injectEditableVoiceReferenceInstruction } from '@/shared/voiceReferencePrompt'
import { referenceAudioUsage } from '@/shared/referenceAudioUsage'
import { AssetTypeEnum, TaskStatusEnum } from '@/types'
import type { AiTask, Asset, AssetVariant, AudioReference, Chapter, Novel, Scene, Video as VideoResult, VideoGenerationModel, VideoInputImageReference, VideoReferenceMedia, AutoEnhancement, AutoAudioEnhancement, SeedAudioModelOption, VideoDefaults } from '@/types'

interface ProjectView extends Novel {
  aspectRatio: string
  resolution: string
  style: string
  workflowKind?: 'script' | 'remake'
  creationMode: 'agent' | 'manual'
}
const workspaceShell = ref<InstanceType<typeof ShortDramaWorkspaceShell> | null>(null)

type SceneAssetAppearance = Asset & { sceneVariantId?: number | null }

interface SceneDraft {
  description: string
  prompt: string
  promptModel: string
  generic: string
  modelVersions: Record<string, { prompt: string; input: string }>
  sheetExcluded: boolean
  basePrompt: string | null
  duration: number
  selectedAssetIds: number[]
  selectedVariantIds: SceneVariantBindings
  videoGenerationMode: 'reference' | 'keyframes'
  firstFrameUrl: string
  firstFrameSource: FirstFrameSource | null
  lastFrameUrl: string
  previousSceneTailFrame: VideoReferenceMedia | null
  previousSceneTailInstruction: string
  referenceMedia: VideoReferenceMedia[]
  videoResolution: string
  videoAspectRatio: string
  videoOutputFormat: string
  returnLastFrame: boolean
  autoEnhancement: AutoEnhancement | null
  autoAudioEnhancement: AutoAudioEnhancement | null
}

interface SceneVideoGenerationSettings {
  model: VideoGenerationModel
  resolution: string
  aspectRatio: string
  outputFormat?: string
  returnLastFrame: boolean
  autoEnhancement?: AutoEnhancement | null
  autoAudioEnhancement?: AutoAudioEnhancement | null
  continuityTargetSceneId?: number
}

interface AssetVoicePickerTarget {
  sceneId: number
  assetId: number
  variantId: number | null
}

const terminalTaskStatuses = new Set([
  TaskStatusEnum.COMPLETED,
  TaskStatusEnum.FAILED,
  TaskStatusEnum.CANCELLED,
])

const route = useRoute()
const router = useRouter()
const storyboardSkillId = ref<number>()
const stageModelId = ref('')
const sheetModelId = ref('')
const generateBlockingMaps = ref(false)
const shotDurationMax = ref(15)
const autoOptimizeVideoPrompts = ref(false)
const regenerateSetupOpen = ref(false)
const storyboardExtraOptions = ref<{ videoModelConfigId?: number; shotDurationMax?: number; autoOptimizeVideoPrompts?: boolean }>({})
const updatingSheetOptions = ref(false)
const submittingSheets = ref(false)
const submittingBlockingMaps = ref(false)
let blockingMapsController: AbortController | null = null
const missingGenerationOptions = computed(() => !stageModelId.value || updatingSheetOptions.value ||
  (project.value?.storyboard_enabled && !sheetModelId.value))

async function toggleSheets(enabled: boolean) {
  if (!project.value || updatingSheetOptions.value) return
  updatingSheetOptions.value = true
  try {
    await api.updateNovel(projectId.value, { storyboard_enabled: enabled })
    project.value.storyboard_enabled = enabled
  } catch (error) { notice.error((error as Error).message) }
  finally { updatingSheetOptions.value = false }
}

async function fillChapterSheets() {
  const chapterId = activeChapterId.value
  if (!chapterId || !sheetModelId.value || submittingSheets.value) return
  submittingSheets.value = true
  try {
    const {data} = await api.generateChapterSheets(chapterId, Number(sheetModelId.value))
    const rows = await fetchChapterScenes(chapterId)
    if (activeChapterId.value === chapterId) showChapterScenes(rows)
    notice.success(data.length ? tr('已排队生成 {p0} 张故事版', {p0: data.length}) : tr('本集故事版已齐全'))
  } catch (error) { notice.error((error as Error).message) }
  finally { submittingSheets.value = false }
}

async function fillChapterBlockingMaps() {
  const chapterId = activeChapterId.value
  if (!chapterId || submittingBlockingMaps.value) return
  submittingBlockingMaps.value = true
  const current = new AbortController()
  blockingMapsController?.abort()
  blockingMapsController = current
  try {
    await flushPendingSceneSaves()
    const { data: task } = await api.generateChapterBlockingMaps(
      chapterId,
      stageModelId.value ? Number(stageModelId.value) : undefined,
    )
    if (!task) {
      notice.success(tr('本集空间定位图已齐全'))
      return
    }
    for (;;) {
      const latest = (await api.task(task.id, current.signal)).data
      if ([3, 4, 5].includes(latest.status)) {
        if (latest.status !== 3) {
          throw new Error(latest.error_message || tr('空间定位图未完成，可重新生成。'))
        }
        const rows = await fetchChapterScenes(chapterId)
        if (activeChapterId.value === chapterId) {
          for (const updated of rows.scenes) replaceBlockingScene(updated)
        }
        const count = Number(latest.response_data?.blocking_maps ?? (Array.isArray(latest.response_data?.scene_ids) ? latest.response_data.scene_ids.length : 0))
        notice.success(count ? tr('已补齐 {p0} 个分镜的空间定位图', { p0: count }) : tr('本集空间定位图已齐全'))
        break
      }
      await sleep(1500, current.signal)
      if (current.signal.aborted) return
    }
  } catch (error) {
    if (!current.signal.aborted) notice.error((error as Error).message)
  } finally {
    if (blockingMapsController === current) submittingBlockingMaps.value = false
  }
}
const projectId = computed(() => Number(route.params.projectId))
const project = ref<ProjectView | null>(null)
const chapters = ref<Chapter[]>([])
const activeChapterId = ref(0)
const activeChapter = ref<Chapter | null>(null)
const assets = ref<Asset[]>([])
const scenes = ref<Scene[]>([])
provide(storyboardGalleryKey, computed(() => storyboardGallery(scenes.value)))
const activeSceneId = ref(0)
const chapterToolbarHeight = ref(104)
const videoModels = ref<VideoGenerationModel[]>([])
const selectedVideoModel = ref('')
const enhancementModels = ref<EnhancementModel[]>([])
const audioEnhancementModels = ref<SeedAudioModelOption[]>([])
const batchParametersOnly = ref(false)
const savingVideoDefaults = ref(false)
const persistedVideoModelId = ref<number | null>(null)
let videoModelPreferenceSaveQueue: Promise<void> = Promise.resolve()
const videos = ref<Record<number, VideoResult[]>>({})
const auth = useAuthStore()
const canDeleteVideos = computed(() => !auth.enabled || ['admin', 'creator', 'super'].includes(auth.role || ''))
const videoPageEnabled = computed(() => chapterHasCompletedVideo(scenes.value, videos.value))
const loading = ref(true)
const generatingChapterIds = ref<Set<number>>(new Set())
const generatingVideoSceneIds = ref<Set<number>>(new Set())
const refreshingVideoHistorySceneIds = ref<Set<number>>(new Set())
const generationErrors = ref<Record<number, string>>({})
const disconnectedStoryboardTasks = ref<Record<number, string>>({})
const videoGenerationErrors = ref<Record<number, string>>({})
const videoSyncErrors = ref<Record<number, { message: string; stopped: boolean }>>({})
const videoPolls = new Map<number, { controller: AbortController; promise: Promise<VideoResult | null>; generated: Promise<VideoResult | null> }>()
const submittingVideoSceneIds = ref<Set<number>>(new Set())
const focusedVideoSyncs = new Set<number>()
const sceneDrafts = ref<Record<number, SceneDraft>>({})
const focusedPromptSceneId = ref(0)
const highlightedReferenceKey = ref('')
const openAssetPickerKey = ref('')
const assetPickerFocusIds = ref<Record<string, number>>({})
const assetPickerReplaceAssetIds = ref<Record<string, number>>({})
const assetPickerReplaceVariantIds = ref<Record<string, number | null>>({})
const openAssetActionKey = ref('')
const editingAsset = ref<Asset | null>(null)
const assetVoicePickerTarget = ref<AssetVoicePickerTarget | null>(null)
const savingAssetVoiceKey = ref('')
const audioReferencesById = ref<Record<number, AudioReference>>({})
const audioReferenceRequests = new Map<number, Promise<void>>()

// 分镜拆解任务持久化（sessionStorage）：切页/刷新后恢复“生成中”状态，
// 配合后端“同章节唯一进行中任务”保证一个章节同时只有一个拆解任务。
const pollingStoryboardTaskIds = new Set<number>()
const STORYBOARD_TASKS_KEY = () => `novelvids_storyboard_tasks_${projectId.value}`
function readPersistedStoryboardTasks(): Record<string, string> {
  try {
    return JSON.parse(sessionStorage.getItem(STORYBOARD_TASKS_KEY()) || '{}') as Record<string, string>
  } catch {
    return {}
  }
}
function persistStoryboardTask(chapterId: number, taskId: string) {
  const next = { ...readPersistedStoryboardTasks(), [String(chapterId)]: taskId }
  sessionStorage.setItem(STORYBOARD_TASKS_KEY(), JSON.stringify(next))
}
function clearPersistedStoryboardTask(chapterId: number) {
  const tasks = readPersistedStoryboardTasks()
  if (!(String(chapterId) in tasks)) return
  const next = { ...tasks }
  delete next[String(chapterId)]
  sessionStorage.setItem(STORYBOARD_TASKS_KEY(), JSON.stringify(next))
}
const uploadingFrameKey = ref('')
const uploadingReferenceSceneIds = ref<Set<number>>(new Set())
const savingCanvasIdentity = ref(false)
const chapterDetailOpen = ref(false)
const savingChapterDetails = ref(false)
const regeneratingChapterScreenplay = ref(false)
const chapterScreenplayAbort = new AbortController()
const batchGeneratingVideos = ref(false)
let batchMonitor: AbortController | null = null
const batchVideoDialogOpen = ref(false)
let alive = true
let chapterLoadVersion = 0
let chapterToolbarObserver: ResizeObserver | undefined
let sceneScrollContainer: HTMLElement | null = null
let sceneScrollFrame = 0
let sceneScrollUnlockTimer: ReturnType<typeof setTimeout> | undefined
let programmaticSceneId = 0
const sceneAutoSaveTimers = new Map<number, ReturnType<typeof setTimeout>>()
const sceneSaveQueues = new Map<number, Promise<boolean>>()
// Autosave preference is per browser, not per project; manual mode parks edited scenes here until the user clicks save.
const SCENE_AUTOSAVE_STORAGE_KEY = 'storyboard-scene-autosave'
const sceneAutoSaveEnabled = ref((typeof localStorage !== 'undefined' ? localStorage.getItem(SCENE_AUTOSAVE_STORAGE_KEY) : null) !== 'off')
const manualSaveSceneIds = reactive(new Set<number>())
function sceneSavePending(sceneId: number) { return sceneAutoSaveTimers.has(sceneId) || manualSaveSceneIds.has(sceneId) }
function updateSceneAutoSave(value: boolean) {
  sceneAutoSaveEnabled.value = value
  try { localStorage.setItem(SCENE_AUTOSAVE_STORAGE_KEY, value ? 'on' : 'off') } catch { /* Storage may be disabled. */ }
  if (value) for (const sceneId of [...manualSaveSceneIds]) {
    manualSaveSceneIds.delete(sceneId)
    const scene = scenes.value.find(item => item.id === sceneId)
    if (scene) scheduleSceneSave(scene)
  }
}

const isAgent = computed(() => true)
const workspaceView = computed<'workflow' | 'storyboard'>(() => route.query.view === 'workflow' ? 'workflow' : 'storyboard')
const workbenchStore = useWorkbenchStore()
const assistantTargets = computed<AgentTarget[]>(() => {
  if (workspaceView.value === 'workflow') {
    const targets: AgentTarget[] = []
    for (const key of workbenchStore.selectedNodeKeys) {
      const node = workbenchStore.nodeByKey(key)
      if (node?.kind === 'shot') targets.push({ kind: 'scene', id: node.id })
      else if (node?.kind === 'asset') targets.push(typeof node.data.variant_id === 'number'
        ? { kind: 'variant', id: node.data.variant_id } : { kind: 'asset', id: node.id })
    }
    return targets
  }
  return activeSceneId.value && scenes.value.some(scene => scene.id === activeSceneId.value)
    ? [{ kind: 'scene', id: activeSceneId.value }]
    : []
})

async function refreshAgentChanges(changes: AgentChange[]) {
  const targets = changes.flatMap(change => change.changes)
  try {
    if (targets.some(target => target.operation)) {
      const chapterId = activeChapterId.value
      const version = chapterLoadVersion
      const result = await fetchChapterScenes(chapterId)
      if (chapterId !== activeChapterId.value || version !== chapterLoadVersion) return
      const previous = new Map(scenes.value.map(scene => [scene.id, scene]))
      const changedIds = new Set(targets.filter(target => target.kind === 'scene').map(target => target.target_id))
      const conflicts: string[] = []
      for (const scene of result.scenes) {
        const old = previous.get(scene.id)
        const draft = sceneDrafts.value[scene.id]
        if (draft && (!old || JSON.stringify(draft) !== JSON.stringify(makeSceneDraft(old)))) {
          if (changedIds.has(scene.id)) {
            const timer = sceneAutoSaveTimers.get(scene.id)
            if (timer) clearTimeout(timer)
            sceneAutoSaveTimers.delete(scene.id)
            manualSaveSceneIds.delete(scene.id)
            conflicts.push(tr('分镜 {p0}', { p0: scene.sequence }))
          }
        } else sceneDrafts.value[scene.id] = makeSceneDraft(scene)
      }
      for (const old of previous.values()) {
        if (result.scenes.some(scene => scene.id === old.id)) continue
        const timer = sceneAutoSaveTimers.get(old.id)
        if (timer) clearTimeout(timer)
        sceneAutoSaveTimers.delete(old.id)
        manualSaveSceneIds.delete(old.id)
        // Retain orphaned drafts for a subsequent restore; never autosave them.
      }
      const isReverted = changes.every(change => Boolean(change.reverted_at))
      const createdSceneIds = isReverted
        ? []
        : targets.filter(target => target.kind === 'scene' && target.operation === 'create').map(target => target.target_id)
      assets.value = result.assets; scenes.value = result.scenes; videos.value = result.videos
      if (createdSceneIds.length) {
        const firstCreated = scenes.value.find(scene => createdSceneIds.includes(scene.id))
        if (firstCreated) {
          activeSceneId.value = firstCreated.id
          const createdSeqs = scenes.value.filter(scene => createdSceneIds.includes(scene.id)).map(scene => scene.sequence).join('、')
          notice.success(tr('已新增分镜 {p0}，原有分镜已完整保留并自动顺延', { p0: createdSeqs }))
        }
      } else if (!scenes.value.some(scene => scene.id === activeSceneId.value)) {
        activeSceneId.value = scenes.value[0]?.id || 0
      }
      if (conflicts.length) notice.info(tr('{p0} 的调整已保存，本地编辑草稿已保留，请检查后再保存。', { p0: conflicts.join('、') }))
      if (workspaceView.value === 'workflow') await workbenchStore.refreshAgentObjects()
      void nextTick(setupSceneTracking)
      return
    }
    for (const id of new Set(targets.filter(target => target.kind === 'scene').map(target => target.target_id))) {
      const current = scenes.value.find(scene => scene.id === id)
      if (!current) continue
      const updated = (await api.scene(id)).data
      const draft = sceneDrafts.value[id]
      if (draft && draft.prompt !== (current.prompt || '')) {
        const timer = sceneAutoSaveTimers.get(id)
        if (timer) clearTimeout(timer)
        sceneAutoSaveTimers.delete(id)
        manualSaveSceneIds.delete(id)
        notice.info(tr('分镜 {p0} 的助手修改已保存。你的本地草稿已保留，请检查后再保存。', { p0: current.sequence }))
      } else if (draft) { draft.prompt = updated.prompt || ''; draft.basePrompt = updated.prompt ?? null }
      scenes.value = scenes.value.map(scene => scene.id === id ? updated : scene)
    }
    const variantIds = new Set(targets.filter(target => target.kind === 'variant').map(target => target.target_id))
    const assetIds = new Set([...targets.filter(target => target.kind === 'asset').map(target => target.target_id),
      ...assets.value.filter(asset => asset.variants?.some(variant => variantIds.has(variant.id))).map(asset => asset.id)])
    for (const id of assetIds) {
      const updated = (await api.asset(id)).data
      assets.value = assets.value.map(asset => asset.id === id ? updated : asset)
    }
    if (workspaceView.value === 'workflow') {
      const conflicts = await workbenchStore.refreshAgentPrompts(targets)
      if (conflicts?.length) notice.info(tr('助手修改已保存；{p0} 正在编辑，本地草稿已保留。', { p0: conflicts.join('、') }))
    }
  } catch (error) { notice.error((error as Error).message) }
}
const generatingStoryboard = computed(() => generatingChapterIds.value.has(activeChapterId.value))
const waitingAnalysis = ref(false)
const creatingManualScene = ref(false)

async function waitForAnalysisThenGenerate(chapterId: number, replaceExisting = false) {
  const loadVersion = chapterLoadVersion
  waitingAnalysis.value = true
  try {
    // 分析未完成时等待其结束；失败/取消则报错引导回剧本页
    for (;;) {
      if (!alive || chapterLoadVersion !== loadVersion) return
      const task = (await api.novelAnalysis(projectId.value)).data
      const gate = analysisGate(task?.status, task?.response_data?.analysis_completed === true)
      if (gate === 'generate') break
      if (gate === 'failed') {
        throw new Error(task?.error_message || tr('项目分析失败，请回到剧本页重新分析'))
      }
      await sleep(3000)
    }
    if (!alive || chapterLoadVersion !== loadVersion) return
    waitingAnalysis.value = false
    await generateChapterStoryboard(chapterId, replaceExisting)
  } catch (error) {
    if (chapterLoadVersion === loadVersion) {
      const message = (error as Error).message
      setGenerationError(chapterId, message)
      notice.error(message)
    }
  } finally {
    if (chapterLoadVersion === loadVersion) waitingAnalysis.value = false
  }
}
const generationError = computed(() => generationErrors.value[activeChapterId.value] || '')
const canReconnectStoryboard = computed(() => Boolean(disconnectedStoryboardTasks.value[activeChapterId.value]))

async function retryStoryboard() {
  const chapterId = activeChapterId.value
  const taskId = readPersistedStoryboardTasks()[chapterId]
  if (taskId) await pollStoryboardTask(chapterId, taskId)
  else await waitForAnalysisThenGenerate(chapterId)
}

function returnToScript() {
  void router.push({ name: 'short-drama-agent', params: { projectId: projectId.value }, query: { chapter: String(activeChapterId.value) } })
}
const fallbackVideoModel = computed(() => {
  const defaults = project.value?.video_generation_defaults
  return defaults && !defaults.model_config_id ? '' : videoModels.value[0]?.config_id ?? ''
})
const videoModelOptions = computed(() => [
  ...(!selectedVideoModel.value ? [{ value: '', label: tr('未选择视频模型') }] : []),
  ...videoModels.value.map(item => toGroupedSelectOption(item)),
])
const videoModelSelectWidth = computed(() => {
  const current = videoModelOptions.value.find(option => option.value === selectedVideoModel.value) ?? videoModelOptions.value[0]
  if (!current) return 210
  const estimated = Math.ceil(Array.from(current.label).reduce(
    (width, character) => width + (/^[\x00-\x7F]$/.test(character) ? 7.2 : 13),
    42,
  ))
  return Math.min(248, Math.max(180, estimated))
})
const selectedVideoModelConfig = computed(() => videoModels.value.find(item => String(item.config_id) === selectedVideoModel.value) || null)
const selectedVideoModelInput = computed({
  get: () => selectedVideoModel.value,
  set: (value: string) => {
    const modelId = Number(value)
    if (!Number.isInteger(modelId) || modelId < 1 || String(modelId) === selectedVideoModel.value) return
    cancelSinglePromptOptimizations()
    selectedVideoModel.value = String(modelId)
    for (const scene of scenes.value) {
      const draft = draftFor(scene)
      if (draft.promptModel && draft.promptModel !== selectedVideoModelConfig.value?.model_type && draft.generic) {
        selectPromptVersion(scene, draft.generic, '')
      }
    }
    videoModelPreferenceSaveQueue = videoModelPreferenceSaveQueue.then(() => persistVideoModelPreference(modelId))
  },
})
const sceneStatusItems = computed<SceneStatusRailItem[]>(() => scenes.value.map(scene => ({
  sceneId: scene.id,
  sequence: scene.sequence,
  state: resolveSceneGenerationState(selectedVideoFor(scene), Boolean(sceneVideoError(scene))),
})))
const batchVideoSceneOptions = computed<BatchVideoSceneOption[]>(() => scenes.value.map(scene => {
  const draft = draftFor(scene)
  const referencedVideos = draft.videoGenerationMode === 'reference'
    ? referencedVideoMedia(referencePrompt(draft), draft.referenceMedia).filter(item => item.type === 'video')
    : []
  const disabledReason = batchVideoBaseDisabledReason(scene)
  return {
    id: scene.id,
    sequence: scene.sequence,
    mode: draft.videoGenerationMode,
    duration: Math.max(1, Math.round(Number(draft.duration) || 0)),
    hasVideoReference: referencedVideos.length > 0,
    inputVideoSeconds: referencedVideos.reduce(
      (sum, item) => sum + (Number(item.duration) || 0),
      0,
    ),
    inputImageCount: draft.videoGenerationMode === 'keyframes'
      ? Number(Boolean(draft.firstFrameUrl)) + Number(Boolean(draft.lastFrameUrl))
      : videoInputImageReferences(scene, Infinity).length,
    disabled: Boolean(disabledReason),
    disabledReason,
  }
}))
const assetGroups = computed(() => [
  { type: AssetTypeEnum.PERSON, get label() { return tr('出镜角色') }, icon: UsersRound, items: assets.value.filter(item => item.asset_type === AssetTypeEnum.PERSON) },
  { type: AssetTypeEnum.SCENE, get label() { return tr('分镜场景') }, icon: ImageIcon, items: assets.value.filter(item => item.asset_type === AssetTypeEnum.SCENE) },
  { type: AssetTypeEnum.ITEM, get label() { return tr('场景道具') }, icon: Boxes, items: assets.value.filter(item => item.asset_type === AssetTypeEnum.ITEM) },
])

async function persistVideoModelPreference(modelId: number) {
  try {
    const saved = (await api.updateNovel(projectId.value, { video_model_config_id: modelId })).data
    persistedVideoModelId.value = saved.video_model_config_id ?? modelId
    if (project.value) project.value = { ...project.value, video_model_config_id: persistedVideoModelId.value }
  } catch (error) {
    if (selectedVideoModel.value === String(modelId)) {
      const persisted = videoModels.value.find(item => item.config_id === persistedVideoModelId.value)
      selectedVideoModel.value = String(persisted?.config_id || fallbackVideoModel.value)
    }
    notice.error(error instanceof Error ? error.message : tr('视频模型偏好保存失败'))
  }
}

function makeSceneDraft(scene: Scene): SceneDraft {
  const metadata = scene?.metadata && typeof scene.metadata === 'object' ? scene.metadata : {}
  const defaults = project.value?.video_generation_defaults
  // 资产引用统一以持久化的 scene.assets / asset_ids 为准，与画布工作流共用同一份数据。
  const linkedAssetIds = scene.assets?.map(item => item.id) ?? scene.asset_ids ?? []
  const sheet = sheetReference(scene)
  const sheetExcluded = metadata.storyboard_sheet_excluded === true
  let prompt = scene.prompt || ''
  const promptModel = typeof metadata.video_prompt_model === 'string' ? metadata.video_prompt_model :
    modelDrafts(scene).find(v => v.text === prompt)?.model || ''
  const imported = metadata.imported_media
  const importedImages: VideoReferenceMedia[] = Array.isArray(imported)
    ? imported.filter(m => m?.role === 'reference' && typeof m.url === 'string' && /\.(?:png|jpe?g|webp|gif)$/i.test(m.path || ''))
        .map(m => ({type: 'image', url: m.url, name: String(m.path).split('/').pop()}))
    : []
  const savedMedia = Array.isArray(metadata.video_reference_media) ? readReferenceMedia(metadata.video_reference_media) : importedImages
  const previousSheet = sheet && savedMedia.find(item => item.url === sheet.url)
  if (sheet && previousSheet) prompt = prompt.split(videoReferenceMentionSyntax(previousSheet)).join(videoReferenceMentionSyntax(sheet))
  const media = sheet && !sheetExcluded ? includeSheet(savedMedia, sheet) : savedMedia
  const cleanedPrompt = stripTrailingTotalDurationLine(prompt)
  const firstFrameUrl = typeof metadata.first_frame_url === 'string' ? metadata.first_frame_url : ''
  const firstFrameSource: FirstFrameSource | null = !firstFrameUrl
    ? null
    : metadata.first_frame_source === 'previous_scene_last_frame'
      ? 'previous_scene_last_frame'
      : 'manual'
  const savedTailRef = readReferenceMedia(
    metadata.previous_scene_last_frame_reference ? [metadata.previous_scene_last_frame_reference] : [],
  )[0] || media.find(item => isPreviousSceneTailReference(item)) || null
  const previousSceneTailInstruction = typeof metadata.previous_scene_last_frame_prompt_instruction === 'string'
    ? metadata.previous_scene_last_frame_prompt_instruction
    : ''
  return {
    description: scene.description || '',
    prompt: metadata.video_generation_mode === 'keyframes' ? unbindBlocking(cleanedPrompt, scene) : boundPrompt(cleanedPrompt, scene, promptModel, sheetExcluded),
    promptModel, sheetExcluded,
    generic: stripTrailingTotalDurationLine(genericPrompt(scene)),
    modelVersions: { ...(metadata.video_prompt_versions as SceneDraft['modelVersions'] || {}) },
    basePrompt: scene.prompt ?? null,
    duration: scene.duration || 6,
    selectedAssetIds: [...new Set(linkedAssetIds)],
    selectedVariantIds: readSelectedVariantIds(metadata.asset_variant_ids),
    videoGenerationMode: metadata.video_generation_mode === 'keyframes' ? 'keyframes' : 'reference',
    firstFrameUrl,
    firstFrameSource,
    lastFrameUrl: typeof metadata.last_frame_url === 'string' ? metadata.last_frame_url : '',
    previousSceneTailFrame: savedTailRef,
    previousSceneTailInstruction,
    referenceMedia: media,
    videoResolution: typeof metadata.video_resolution === 'string' ? metadata.video_resolution : defaults?.resolution || '',
    videoAspectRatio: typeof metadata.video_aspect_ratio === 'string' ? metadata.video_aspect_ratio : defaults?.aspect_ratio || '',
    videoOutputFormat: typeof metadata.video_output_format === 'string' ? metadata.video_output_format : defaults?.output_format || 'mp4',
    returnLastFrame: typeof metadata.return_last_frame === 'boolean' ? metadata.return_last_frame : defaults?.return_last_frame === true,
    autoEnhancement: readAutoEnhancement('auto_enhancement' in metadata ? metadata.auto_enhancement : defaults?.auto_enhancement),
    autoAudioEnhancement: readAutoAudioEnhancement('auto_audio_enhancement' in metadata ? metadata.auto_audio_enhancement : defaults?.auto_audio_enhancement),
  }
}


function readSelectedVariantIds(value: unknown): SceneVariantBindings {
  return readSceneVariantBindings(value)
}

function draftFor(scene: Scene) {
  if (!sceneDrafts.value[scene.id]) sceneDrafts.value[scene.id] = makeSceneDraft(scene)
  return sceneDrafts.value[scene.id]
}

const focusedPromptScene = computed(() => scenes.value.find(scene => scene.id === focusedPromptSceneId.value) || null)
const focusedPromptValue = computed(() => focusedPromptScene.value ? draftFor(focusedPromptScene.value).prompt : '')
const focusedPromptOptions = computed(() => focusedPromptScene.value ? promptMentionOptions(focusedPromptScene.value) : [])

function initializeSceneDrafts(items: Scene[]) {
  sceneDrafts.value = Object.fromEntries(items.map(scene => [scene.id, makeSceneDraft(scene)]))
}

function setSceneBusy(target: typeof generatingVideoSceneIds, sceneId: number, value: boolean) {
  const next = new Set(target.value)
  value ? next.add(sceneId) : next.delete(sceneId)
  target.value = next
}

function updateVideoSnapshot(current: VideoResult) {
  const records = videos.value[current.scene_id] || []
  const previous = records.find(item => item.id === current.id)
  // Status polling omits creation timestamps; retain the server's original clock.
  current = { ...previous, ...current, created_at: current.created_at || previous?.created_at || '' }
  current = preserveAutoEnhancement(previous, current)
  // A late processing response must not replace a completion obtained on focus.
  if (previous && terminalTaskStatuses.has(previous.status) && !terminalTaskStatuses.has(current.status)) return previous
  videos.value[current.scene_id] = records.map(item => item.id === current.id ? current : item)
  delete videoSyncErrors.value[current.scene_id]
  if (current.status === TaskStatusEnum.COMPLETED) {
    setSceneVideoError(current.scene_id)
    syncInjectedLastFrame(current)
  }
  if (!submittingVideoSceneIds.value.has(current.scene_id) && !videos.value[current.scene_id].some(isVideoGenerationActive)) setSceneBusy(generatingVideoSceneIds, current.scene_id, false)
  return current
}

function pollVideo(sceneId: number, videoId: number, waitForEnhancement = true): Promise<VideoResult | null> {
  const existing = videoPolls.get(videoId)
  if (existing) return waitForEnhancement ? existing.promise : existing.generated
  let resolveGenerated!: (video: VideoResult | null) => void
  const generated = new Promise<VideoResult | null>(resolve => { resolveGenerated = resolve })
  const version = chapterLoadVersion
  const controller = new AbortController()
  setSceneBusy(generatingVideoSceneIds, sceneId, true)
  const currentScope = () => alive && !controller.signal.aborted && version === chapterLoadVersion
  const promise = (async () => {
    try {
      return await pollUntilTerminal(async signal => {
        const current = (await api.queryVideo(videoId, signal)).data
        if (!currentScope()) throw new DOMException('Video view changed', 'AbortError')
        const updated = updateVideoSnapshot(current)
        // Release generation capacity while this same poll keeps tracking the HD result.
        if (terminalTaskStatuses.has(updated.status)) resolveGenerated(updated)
        const followup = updated.metadata?.auto_enhancement as { stage?: string; applied_to_scene?: boolean; result_video_id?: number } | undefined
        if (followup?.stage === 'completed' && followup.applied_to_scene && followup.result_video_id) {
          const scene = scenes.value.find(item => item.id === sceneId)
          if (scene) await refreshVideoHistory(scene)
        }
        const audioFollowup = updated.metadata?.auto_audio_enhancement as { stage?: string; result_video_id?: number } | undefined
        if (audioFollowup?.stage === 'completed' && audioFollowup.result_video_id && !(videos.value[sceneId] || []).some(item => item.id === audioFollowup.result_video_id)) {
          const scene = scenes.value.find(item => item.id === sceneId)
          if (scene) await refreshVideoHistory(scene)
        }
        return isVideoGenerationActive(updated) ? { ...updated, status: TaskStatusEnum.PROCESSING } : updated
      }, { signal: controller.signal, intervalMs: 3000, terminalStatuses: terminalTaskStatuses,
        requestTimeoutMs: 45_000, retryOnError: retryableStatusError,
        onRetry: () => { if (currentScope()) videoSyncErrors.value[sceneId] = { message: tr('连接暂时中断，正在重新同步；后台任务会继续。'), stopped: false } },
      })
    } catch (error) {
      if (!isAbortError(error) && currentScope()) videoSyncErrors.value[sceneId] = { message: (error as Error).message, stopped: true }
      return null
    } finally {
      resolveGenerated(null)
      if (videoPolls.get(videoId)?.controller === controller) videoPolls.delete(videoId)
      if (currentScope() && (videoSyncErrors.value[sceneId]?.stopped || !(videos.value[sceneId] || []).some(isVideoGenerationActive))) setSceneBusy(generatingVideoSceneIds, sceneId, false)
    }
  })()
  videoPolls.set(videoId, { controller, promise, generated })
  return waitForEnhancement ? promise : generated
}

function stopVideoPolling() {
  for (const entry of videoPolls.values()) entry.controller.abort()
  videoPolls.clear()
}

function resumeVideoPolling() {
  for (const scene of scenes.value) {
    for (const video of videos.value[scene.id] || []) {
      if (isVideoGenerationActive(video)) void pollVideo(scene.id, video.id)
    }
  }
}

function syncVisibleVideoTasks() {
  if (document.visibilityState === 'hidden') return
  const version = chapterLoadVersion
  for (const records of Object.values(videos.value)) {
    for (const video of records.filter(isVideoGenerationActive)) {
      if (focusedVideoSyncs.has(video.id)) continue
      focusedVideoSyncs.add(video.id)
      void api.queryVideo(video.id, videoPolls.get(video.id)?.controller.signal).then(response => {
        if (alive && version === chapterLoadVersion) updateVideoSnapshot(response.data)
      }).catch(() => { /* The active poller owns reconnect feedback and retries. */ })
        .finally(() => focusedVideoSyncs.delete(video.id))
    }
  }
  resumeVideoPolling()
}

function currentVideoId(scene: Scene) {
  const records = videos.value[scene.id] || []
  const configuredId = Number(scene.metadata?.current_video_id)
  if (Number.isInteger(configuredId) && records.some(record => record.id === configuredId)) return configuredId
  return records[0]?.id
}

function selectedVideoFor(scene: Scene) {
  const records = videos.value[scene.id] || []
  const selectedId = currentVideoId(scene)
  return records.find(record => record.id === selectedId) || records[0]
}

function setSceneVideoError(sceneId: number, message = '') {
  const next = { ...videoGenerationErrors.value }
  if (message) next[sceneId] = message
  else delete next[sceneId]
  videoGenerationErrors.value = next
}

function sceneVideoError(scene: Scene) {
  const localError = videoGenerationErrors.value[scene.id]
  if (localError) return localError
  const video = selectedVideoFor(scene)
  if (!video || (video.status !== TaskStatusEnum.FAILED && video.status !== TaskStatusEnum.CANCELLED)) return ''
  const defaultMsg = video.status === TaskStatusEnum.CANCELLED ? tr('视频生成任务已取消') : tr('视频生成失败，请检查生成参数后重试')
  return extractVideoErrorText(video.metadata, defaultMsg)
}

function canGenerateSceneVideo(scene: Scene) {
  const draft = draftFor(scene)
  const model = selectedVideoModelConfig.value
  return Boolean(model
    && autoEnhancementAvailable(draft.autoEnhancement, enhancementModels.value, sceneResolution(scene, model))
    && model.capabilities.generation_modes.includes(draft.videoGenerationMode)
    && !referenceLimitError(scene, model)
    && draft.prompt.trim()
    && (draft.videoGenerationMode === 'reference' || (draft.firstFrameUrl && draft.lastFrameUrl)))
}

function modelResolution(model: VideoGenerationModel | null) {
  if (!model) return project.value?.resolution || '720p'
  const projectResolution = project.value?.resolution || ''
  return matchSupportedOption(model.capabilities.resolutions, projectResolution)
    ?? matchSupportedOption(model.capabilities.resolutions, model.capabilities.default_resolution)
    ?? model.capabilities.default_resolution
}

function modelAspectRatio(model: VideoGenerationModel, mode: SceneDraft['videoGenerationMode']) {
  const supported = model.capabilities.aspect_ratios_by_mode[mode] || model.capabilities.aspect_ratios
  const projectRatio = project.value?.aspectRatio || ''
  if (supported.includes(projectRatio)) return projectRatio
  if (supported.includes(model.capabilities.default_aspect_ratio)) return model.capabilities.default_aspect_ratio
  return supported[0] || 'adaptive'
}

function sceneResolution(scene: Scene, model: VideoGenerationModel | null = selectedVideoModelConfig.value) {
  const saved = draftFor(scene).videoResolution
  const matched = matchSupportedOption(model?.capabilities.resolutions, saved)
  if (matched) return matched
  return modelResolution(model)
}

function sceneAspectRatio(scene: Scene, model: VideoGenerationModel | null = selectedVideoModelConfig.value) {
  if (!model) return draftFor(scene).videoAspectRatio || project.value?.aspectRatio || 'adaptive'
  const draft = draftFor(scene)
  const supported = model.capabilities.aspect_ratios_by_mode[draft.videoGenerationMode]
    || model.capabilities.aspect_ratios
  if (supported.includes(draft.videoAspectRatio)) return draft.videoAspectRatio
  return modelAspectRatio(model, draft.videoGenerationMode)
}

function sceneOutputFormat(scene: Scene, model: VideoGenerationModel | null = selectedVideoModelConfig.value) {
  const saved = (draftFor(scene).videoOutputFormat || '').toLowerCase()
  const supported = model?.capabilities.output_formats?.map(item => item.toLowerCase()) || ['mp4']
  if (supported.includes(saved)) return saved
  return (model?.capabilities.default_output_format || 'mp4').toLowerCase()
}

function sceneDuration(scene: Scene, model: VideoGenerationModel | null = selectedVideoModelConfig.value) {
  const draftDuration = Math.round(Number(draftFor(scene).duration) || 0)
  if (!model) return Math.max(1, draftDuration)
  return modelDuration(draftDuration, model.capabilities, sceneResolution(scene, model))
}

function sceneVideoEstimate(scene: Scene) {
  const model = selectedVideoModelConfig.value
  if (!model) return 0
  const draft = draftFor(scene)
  const referencedVideos = draft.videoGenerationMode === 'reference'
    ? referencedVideoMedia(referencePrompt(draft), draft.referenceMedia).filter(item => item.type === 'video')
    : []
  const hasVideoReference = referencedVideos.length > 0
  const inputVideoSeconds = referencedVideos.reduce(
    (sum, item) => sum + (Number(item.duration) || 0),
    0,
  )
  return estimateVideoCost(
    model.pricing,
    sceneResolution(scene, model),
    sceneDuration(scene, model),
    hasVideoReference,
    inputVideoSeconds,
    draft.videoGenerationMode === 'keyframes'
      ? Number(Boolean(draft.firstFrameUrl)) + Number(Boolean(draft.lastFrameUrl))
      : videoInputImageReferences(scene).length,
  )
}

function sceneEnhancementEstimate(scene: Scene) {
  const parts: string[] = []
  const setting = draftFor(scene).autoEnhancement
  if (setting) {
    const model = enhancementModels.value.find(item => item.id === setting.model_config_id)
    const target = model?.resolutions.find(item => item.value === setting.resolution)
    const estimate = target ? enhancementEstimate(model?.pricing, target.short_side, sceneDuration(scene)) : null
    parts.push(estimate ? tr('另计高清化 {p0}–{p1}', { p0: money(estimate.min), p1: money(estimate.max) }) : tr('高清化费用待结算'))
  }
  const audioSetting = draftFor(scene).autoAudioEnhancement
  if (audioSetting?.enabled) {
    const audioFee = audioEnhancementEstimate(audioEnhancementModels.value, sceneDuration(scene), audioSetting.model_config_id)
    parts.push(audioFee > 0 ? tr('音频增强 {p0}', { p0: money(audioFee) }) : tr('含音频增强'))
  }
  return parts.join(' · ')
}

function selectedAssetsFor(scene: Scene, group: (typeof assetGroups.value)[number]) {
  const selectedIds = draftFor(scene).selectedAssetIds
  const bindings = resolvedSelectedVariantIdsFor(scene)
  return group.items.filter(item => selectedIds.includes(item.id))
    .flatMap(asset => selectedVariantIds(bindings[asset.id]).map(sceneVariantId => ({ ...asset, sceneVariantId })))
}

function assetPickerKey(scene: Scene, type: number) {
  return `${scene.id}:${type}`
}

function assetRowPickerAnchorId(scene: Scene, asset: Asset) {
  return `asset-row-picker-trigger-${scene.id}-${asset.id}-${selectedVariantFor(scene, asset)?.id ?? 'base'}`
}

function assetPickerAnchorId(scene: Scene, type: number) {
  const key = assetPickerKey(scene, type)
  const replaceAssetId = assetPickerReplaceAssetIds.value[key]
  return replaceAssetId
    ? `asset-row-picker-trigger-${scene.id}-${replaceAssetId}-${assetPickerReplaceVariantIds.value[key] ?? 'base'}`
    : `asset-picker-trigger-${key}`
}

function assetActionKey(scene: Scene, asset: Asset) {
  return `${scene.id}:${asset.id}:${selectedVariantFor(scene, asset)?.id ?? 'base'}`
}

function toggleAssetActionMenu(scene: Scene, asset: Asset) {
  const key = assetActionKey(scene, asset)
  openAssetActionKey.value = openAssetActionKey.value === key ? '' : key
}

function closeAssetActionsFromOutside(event: PointerEvent) {
  if (!openAssetActionKey.value) return
  const target = event.target
  if (!(target instanceof Element) || !target.closest('.scene-asset-actions')) openAssetActionKey.value = ''
}

function closeAssetActionsFromEscape(event: KeyboardEvent) {
  if (event.key === 'Escape') openAssetActionKey.value = ''
}

function editSceneAsset(asset: Asset) {
  openAssetActionKey.value = ''
  editingAsset.value = asset
}

function closeAssetEditor() {
  editingAsset.value = null
}

function saveEditedAsset(asset: Asset) {
  assets.value = assets.value.map(item => item.id === asset.id ? asset : item)
  if (editingAsset.value?.id === asset.id) editingAsset.value = asset
  ensureVoiceReferencePromptsForAsset(asset.id)
}

async function removeAssetFromScene(scene: Scene, asset: Asset) {
  const confirmed = await appConfirm({
    title: tr('移除「{p0}」？', { p0: selectedAssetLabel(scene, asset) }),
    get message() { return tr('只会从当前分镜移除，不会删除项目资产及其衍生状态。') },
    get confirmLabel() { return tr('确认移除') },
    tone: 'danger',
  })
  if (!confirmed) return
  updateAssetSelection(scene, { assetId: asset.id, variantId: selectedVariantFor(scene, asset)?.id ?? null, selected: false })
  openAssetActionKey.value = ''
  notice.success(tr('已从当前分镜移除「{p0}」', { p0: selectedAssetLabel(scene, asset) }))
}

function editingAssetKind(asset: Asset | null): 'character' | 'scene' | 'prop' {
  if (asset?.asset_type === AssetTypeEnum.SCENE) return 'scene'
  if (asset?.asset_type === AssetTypeEnum.ITEM) return 'prop'
  return 'character'
}

function toggleAssetPicker(scene: Scene, type: number) {
  const key = assetPickerKey(scene, type)
  const isSameAddPicker = openAssetPickerKey.value === key && !assetPickerReplaceAssetIds.value[key]
  assetPickerFocusIds.value = { ...assetPickerFocusIds.value, [key]: 0 }
  assetPickerReplaceAssetIds.value = { ...assetPickerReplaceAssetIds.value, [key]: 0 }
  openAssetPickerKey.value = isSameAddPicker ? '' : key
}

function toggleAssetReplacementPicker(scene: Scene, type: number, asset: Asset) {
  const key = assetPickerKey(scene, type)
  const isSameReplacement = openAssetPickerKey.value === key && assetPickerReplaceAssetIds.value[key] === asset.id
    && assetPickerReplaceVariantIds.value[key] === (selectedVariantFor(scene, asset)?.id ?? null)
  assetPickerReplaceVariantIds.value = { ...assetPickerReplaceVariantIds.value, [key]: selectedVariantFor(scene, asset)?.id ?? null }
  assetPickerFocusIds.value = { ...assetPickerFocusIds.value, [key]: asset.id }
  assetPickerReplaceAssetIds.value = { ...assetPickerReplaceAssetIds.value, [key]: asset.id }
  openAssetPickerKey.value = isSameReplacement ? '' : key
}

function closeAssetPicker(key: string) {
  if (openAssetPickerKey.value === key) openAssetPickerKey.value = ''
}

function updateAssetSelection(scene: Scene, selection: SceneAssetVariantSelection) {
  const draft = draftFor(scene)
  const next = updateSceneAssetSelection({ ...draft, selectedVariantIds: resolvedSelectedVariantIdsFor(scene) }, selection)
  draft.selectedAssetIds = next.selectedAssetIds
  draft.selectedVariantIds = next.selectedVariantIds
  ensureSceneVoiceReferencePrompt(scene)
  scheduleSceneSave(scene)
}

function replaceAssetSelection(scene: Scene, replaceAssetId: number, selection: SceneAssetVariantSelection, replaceVariantId: number | null) {
  const draft = draftFor(scene)
  const replacement = replaceSceneAssetSelection({ ...draft, selectedVariantIds: resolvedSelectedVariantIdsFor(scene) }, replaceAssetId, selection, replaceVariantId)
  draft.selectedAssetIds = replacement.selectedAssetIds
  draft.selectedVariantIds = replacement.selectedVariantIds
  ensureSceneVoiceReferencePrompt(scene)
  scheduleSceneSave(scene)
}

function handleAssetPickerSelection(scene: Scene, type: number, selection: SceneAssetVariantSelection) {
  const key = assetPickerKey(scene, type)
  const replaceAssetId = assetPickerReplaceAssetIds.value[key]
  if (!replaceAssetId) {
    updateAssetSelection(scene, selection)
    return
  }
  replaceAssetSelection(scene, replaceAssetId, selection, assetPickerReplaceVariantIds.value[key] ?? null)
  closeAssetPicker(key)
}

function selectedVariantFor(scene: Scene, asset: SceneAssetAppearance) {
  if (Object.hasOwn(asset, 'sceneVariantId')) {
    return asset.variants?.find(variant => variant.id === asset.sceneVariantId) || null
  }
  const draft = draftFor(scene)
  if (Object.prototype.hasOwnProperty.call(draft.selectedVariantIds, asset.id)) {
    const variantId = selectedVariantIds(draft.selectedVariantIds[asset.id])[0]
    return variantId === null ? null : asset.variants?.find(variant => variant.id === variantId) || null
  }
  const chapterNumber = activeChapter.value?.number
  const matching = (asset.variants || []).filter(variant => chapterNumber && variant.chapter_numbers?.includes(chapterNumber))
  return matching.reduce((latest, variant) => !latest || variant.id > latest.id ? variant : latest, null as NonNullable<Asset['variants']>[number] | null)
}

function resolvedSelectedVariantIdsFor(scene: Scene) {
  const draft = draftFor(scene)
  return Object.fromEntries(draft.selectedAssetIds.flatMap(assetId => {
    const asset = assets.value.find(item => item.id === assetId)
    if (!asset) return []
    return [[assetId, Object.hasOwn(draft.selectedVariantIds, assetId)
      ? draft.selectedVariantIds[assetId]!
      : selectedVariantFor(scene, asset)?.id ?? null]]
  })) as SceneVariantBindings
}

function selectedAssetLabel(scene: Scene, asset: Asset) {
  const variant = selectedVariantFor(scene, asset)
  return variant ? `${asset.canonical_name} · ${variant.name}` : asset.canonical_name
}

function metadataRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === 'object' && !Array.isArray(value)
    ? value as Record<string, unknown>
    : {}
}

function assetVoiceMetadata(scene: Scene, asset: Asset) {
  return metadataRecord(selectedVariantFor(scene, asset)?.metadata || asset.metadata)
}

function positiveVoiceReferenceId(value: unknown) {
  const referenceId = Number(value)
  return Number.isInteger(referenceId) && referenceId > 0 ? referenceId : null
}

function resolvedAssetVoiceReferenceId(scene: Scene, asset: Asset) {
  const variantReferenceId = positiveVoiceReferenceId(
    selectedVariantFor(scene, asset)?.metadata?.voice_reference_id,
  )
  return variantReferenceId || positiveVoiceReferenceId(asset.metadata?.voice_reference_id)
}

function sceneVoiceReferenceMappings(scene: Scene) {
  const draft = draftFor(scene)
  return buildVoiceReferenceMappings({
    prompt: draft.prompt,
    promptParams: scene.prompt_params,
    narratorReferenceId: project.value?.narrator_audio_reference_id,
    assets: assetGroups.value.filter(group => group.type === AssetTypeEnum.PERSON).flatMap(group => selectedAssetsFor(scene, group)).flatMap(asset => {
      const referenceId = resolvedAssetVoiceReferenceId(scene, asset)
      if (!referenceId) return []
      return [{
        assetId: asset.id,
        variantId: selectedVariantFor(scene, asset)?.id ?? null,
        name: selectedVariantIds(resolvedSelectedVariantIdsFor(scene)[asset.id]).length > 1 && selectedVariantFor(scene, asset) ? `${asset.canonical_name}#${selectedVariantFor(scene, asset)!.name}` : asset.canonical_name,
        aliases: [asset.canonical_name, ...(asset.aliases || []), ...(selectedVariantFor(scene, asset) ? [`${asset.canonical_name}#${selectedVariantFor(scene, asset)!.name}`] : [])],
        referenceId,
      }]
    }),
  })
}

function cacheAudioReference(reference: AudioReference) {
  audioReferencesById.value = {
    ...audioReferencesById.value,
    [reference.id]: reference,
  }
}

function sceneAudioDurations(scene: Scene, model = selectedVideoModelConfig.value): Array<number | null> {
  if (!model?.capabilities.supports_audio || draftFor(scene).videoGenerationMode !== 'reference') return []
  return sceneVoiceReferenceMappings(scene).map(mapping => audioReferencesById.value[mapping.referenceId]?.duration ?? null)
}

function loadAudioReference(referenceId: number) {
  if (audioReferencesById.value[referenceId]) return Promise.resolve()
  const pending = audioReferenceRequests.get(referenceId)
  if (pending) return pending
  const request = api.audioReferences(1, '', { id: referenceId }, projectId.value)
    .then(response => {
      const reference = response.data.items.find(item => item.id === referenceId)
      if (reference) cacheAudioReference(reference)
    })
    .catch(() => undefined)
    .finally(() => audioReferenceRequests.delete(referenceId))
  audioReferenceRequests.set(referenceId, request)
  return request
}

function hydrateSceneAudioReferences(sceneItems = scenes.value) {
  const referenceIds = new Set(sceneItems.flatMap(scene => (
    sceneVoiceReferenceMappings(scene).map(mapping => mapping.referenceId)
  )))
  return Promise.all([...referenceIds].map(loadAudioReference))
}

watch(() => [...new Set(scenes.value.flatMap(scene => (
  sceneVoiceReferenceMappings(scene).map(mapping => mapping.referenceId)
)))].sort((left, right) => left - right).join(','), () => {
  void hydrateSceneAudioReferences()
}, { flush: 'post' })

function ensureSceneVoiceReferencePrompt(scene: Scene) {
  const draft = draftFor(scene)
  const nextPrompt = injectEditableVoiceReferenceInstruction(
    draft.prompt,
    sceneVoiceReferenceMappings(scene),
  )
  if (nextPrompt === draft.prompt) return false
  draft.prompt = nextPrompt
  scene.prompt = nextPrompt
  return true
}

function ensureVoiceReferencePromptsForAsset(assetId: number) {
  for (const scene of scenes.value) {
    if (!draftFor(scene).selectedAssetIds.includes(assetId)) continue
    if (ensureSceneVoiceReferencePrompt(scene)) scheduleSceneSave(scene)
  }
}

function selectedAssetVoiceLabel(scene: Scene, asset: Asset) {
  const metadata = assetVoiceMetadata(scene, asset)
  return typeof metadata?.voice === 'string' && metadata.voice.trim()
    ? metadata.voice.trim()
    : tr('未配置音色')
}

function assetVoicePickerKey(scene: Scene, asset: Asset) {
  return `${scene.id}:${asset.id}:${selectedVariantFor(scene, asset)?.id || 'base'}`
}

function openAssetVoicePicker(scene: Scene, asset: Asset) {
  assetVoicePickerTarget.value = {
    sceneId: scene.id,
    assetId: asset.id,
    variantId: selectedVariantFor(scene, asset)?.id || null,
  }
}

function closeAssetVoicePicker() {
  if (!savingAssetVoiceKey.value) assetVoicePickerTarget.value = null
}

const selectedAssetVoiceReferenceId = computed(() => {
  const target = assetVoicePickerTarget.value
  if (!target) return null
  const asset = assets.value.find(item => item.id === target.assetId)
  if (!asset) return null
  const metadata = target.variantId
    ? metadataRecord(asset.variants?.find(item => item.id === target.variantId)?.metadata)
    : metadataRecord(asset.metadata)
  const referenceId = Number(metadata.voice_reference_id)
  return Number.isInteger(referenceId) && referenceId > 0 ? referenceId : null
})

const selectedAssetVoiceDefaultName = computed(() => {
  const target = assetVoicePickerTarget.value
  if (!target) return ''
  const asset = assets.value.find(item => item.id === target.assetId)
  if (!asset) return ''
  const variant = target.variantId ? asset.variants?.find(item => item.id === target.variantId) : null
  return variant ? `${asset.canonical_name}·${variant.name}` : asset.canonical_name
})

const selectedAssetVoiceDefaultGender = computed(() => {
  const target = assetVoicePickerTarget.value
  if (!target) return ''
  const asset = assets.value.find(item => item.id === target.assetId)
  if (!asset) return ''
  const variantMeta = target.variantId
    ? metadataRecord(asset.variants?.find(item => item.id === target.variantId)?.metadata)
    : {}
  const variantForm = metadataRecord(variantMeta.editor_form)
  const assetMeta = metadataRecord(asset.metadata)
  const raw = variantForm.gender || variantMeta.gender || assetMeta.gender
  return typeof raw === 'string' ? raw : ''
})

function replaceAssetVariant(asset: Asset, variant: AssetVariant) {
  const variants = asset.variants || []
  const nextAsset = {
    ...asset,
    variants: variants.map(item => item.id === variant.id ? variant : item),
  }
  saveEditedAsset(nextAsset)
}

async function selectAssetVoiceReference(reference: AudioReference) {
  const target = assetVoicePickerTarget.value
  if (!target || savingAssetVoiceKey.value) return
  const asset = assets.value.find(item => item.id === target.assetId)
  if (!asset) {
    notice.error(tr('角色资产不存在，请刷新后重试'))
    assetVoicePickerTarget.value = null
    return
  }

  const savingKey = `${target.sceneId}:${target.assetId}:${target.variantId || 'base'}`
  savingAssetVoiceKey.value = savingKey
  try {
    cacheAudioReference(reference)
    if (target.variantId) {
      const variant = asset.variants?.find(item => item.id === target.variantId)
      if (!variant) throw new Error(tr('当前衍生形态不存在，请重新选择'))
      const metadata = metadataRecord(variant.metadata)
      const editorForm = metadataRecord(metadata.editor_form)
      const updated = (await api.updateAssetVariant(asset.id, variant.id, {
        metadata: {
          ...metadata,
          voice: reference.nickname,
          voice_reference_id: reference.id,
          editor_form: {
            ...editorForm,
            voice: reference.nickname,
            voice_reference_id: reference.id,
          },
        },
      })).data
      replaceAssetVariant(asset, updated)
    } else {
      const updated = (await api.updateAsset(asset.id, {
        metadata: {
          ...metadataRecord(asset.metadata),
          voice: reference.nickname,
          voice_reference_id: reference.id,
        },
      })).data
      saveEditedAsset({
        ...asset,
        ...updated,
        variants: updated.variants || asset.variants,
      })
    }
    assetVoicePickerTarget.value = null
    notice.success(tr('已为“{p0}”设置音色', { p0: asset.canonical_name }))
  } catch (error) {
    notice.error(tr('音色保存失败：{p0}', { p0: error instanceof Error ? error.message : '未知错误' }))
  } finally {
    savingAssetVoiceKey.value = ''
  }
}

function selectedAssetImage(scene: Scene, asset: Asset) {
  const variant = selectedVariantFor(scene, asset)
  if (variant) return mediaUrl(variant.images[0] || '')
  return mediaUrl(asset.main_image || asset.angle_image_1 || asset.angle_image_2 || '')
}

function selectedAssetThumbnail(scene: Scene, asset: Asset) {
  const variant = selectedVariantFor(scene, asset)
  if (variant) return mediaUrl(variant.image_thumbnails?.[0] || variant.images[0] || '')
  if (asset.main_image) return mediaUrl(asset.main_image_thumbnail || asset.main_image)
  if (asset.angle_image_1) return mediaUrl(asset.angle_image_1_thumbnail || asset.angle_image_1)
  if (asset.angle_image_2) return mediaUrl(asset.angle_image_2_thumbnail || asset.angle_image_2)
  return mediaUrl(asset.main_image_thumbnail || asset.angle_image_1_thumbnail || asset.angle_image_2_thumbnail)
}

const assetPreview = ref<{ current: PreviewImage; images: PreviewImage[] } | null>(null)

function openAssetPreview(scene: Scene, asset: Asset) {
  const imageFor = (item: Asset): PreviewImage => ({
    src: selectedAssetImage(scene, item) || selectedAssetThumbnail(scene, item),
    alt: selectedAssetLabel(scene, item),
  })
  const images = assetGroups.value.flatMap(group => selectedAssetsFor(scene, group).map(imageFor)).filter(image => image.src)
  openAssetPickerKey.value = ''
  openAssetActionKey.value = ''
  assetPreview.value = { current: imageFor(asset), images }
}

function selectedAssetReferenceImages(scene: Scene, asset: Asset) {
  const variant = selectedVariantFor(scene, asset)
  if (variant) return [...new Set(variant.images.filter(Boolean))]

  const gallery = Array.isArray(asset.metadata?.image_gallery)
    ? asset.metadata.image_gallery.filter(
        (value): value is string => typeof value === 'string' && Boolean(value.trim()),
      )
    : []
  let sources = [asset.main_image, asset.angle_image_1, asset.angle_image_2, ...gallery]
    .filter((value): value is string => Boolean(value))
  const selected = asset.metadata?.selected_image_urls
  if (Array.isArray(selected)) {
    const selectedUrls = new Set(
      selected.filter(
        (value): value is string => typeof value === 'string' && Boolean(value.trim()),
      ),
    )
    sources = sources.filter(source => selectedUrls.has(source))
  } else {
    sources = sources.slice(0, 1)
  }
  return [...new Set(sources)]
}

function referencePrompt(draft: SceneDraft) {
  return draft.promptModel ? draft.generic + '\n' + draft.prompt : draft.prompt
}

function videoInputImageReferences(scene: Scene, maxImages: number | null | undefined = selectedVideoModelConfig.value?.capabilities.max_reference_images,
  includeSelected = Boolean(draftFor(scene).promptModel)) {
  const effectiveMaxImages = maxImages == null ? Infinity : maxImages
  const draft = draftFor(scene)
  const selectedAssets = assetGroups.value.flatMap(group => selectedAssetsFor(scene, group))
  return buildVideoInputImageReferences(
    draft.promptModel ? draft.generic || draft.prompt : draft.prompt,
    selectedAssets.map(asset => ({
      assetId: asset.id,
      label: selectedAssetLabel(scene, asset),
      variantId: selectedVariantFor(scene, asset)?.id ?? null,
      mentionNames: selectedVariantFor(scene, asset)
        ? [asset.canonical_name, ...(asset.aliases || []), ...[asset.canonical_name, ...(asset.aliases || [])].map(name => `${name}#${selectedVariantFor(scene, asset)!.name}`)]
        : [asset.canonical_name, ...(asset.aliases || [])],
      imageUrls: selectedAssetReferenceImages(scene, asset),
    })),
    withBlockingReference(scene, draft.referenceMedia),
    effectiveMaxImages,
    includeSelected,
    referencePrompt(draft),
  )
}

function problemImageReference(scene: Scene): VideoInputImageReference | undefined {
  const error = sceneVideoError(scene)
  if (!error) return undefined
  const number = formatVideoGenerationError(error).referenceImageNumber
  return number
    ? videoInputImageReferences(scene).find(reference => reference.number === number)
    : undefined
}

function highlightedMediaIndex(scene: Scene) {
  const prefix = `media:${scene.id}:`
  return highlightedReferenceKey.value.startsWith(prefix)
    ? Number(highlightedReferenceKey.value.slice(prefix.length))
    : undefined
}

async function locateProblemImageReference(scene: Scene, number: number) {
  const reference = videoInputImageReferences(scene).find(item => item.number === number)
  if (!reference) return
  const key = reference.source === 'asset'
    ? `asset:${scene.id}:${reference.assetId}`
    : `media:${scene.id}:${reference.mediaIndex}`
  highlightedReferenceKey.value = key
  await nextTick()
  const sceneElement = document.getElementById(`scene-${scene.id}`)
  const selector = reference.source === 'asset'
    ? `[data-reference-asset-id="${reference.assetId}"]`
    : `[data-reference-media-index="${reference.mediaIndex}"]`
  sceneElement?.querySelector<HTMLElement>(selector)?.scrollIntoView({
    behavior: 'smooth',
    block: 'center',
    inline: 'center',
  })
  window.setTimeout(() => {
    if (highlightedReferenceKey.value === key) highlightedReferenceKey.value = ''
  }, 1800)
}

function selectedAssetReferenceImageCount(scene: Scene) {
  const uploaded = new Set(draftFor(scene).referenceMedia.filter(item => item.type === 'image').map(item => mediaUrl(item.url)))
  return videoInputImageReferences(scene)
    .filter(reference => reference.source === 'asset' && !uploaded.has(mediaUrl(reference.url))).length
}

function referencePreview(scene: Scene, url: string) {
  if (url.startsWith('/api/')) return { blockingPreview: url === scene.blocking_reference?.url }
  const previewUrl = mediaUrl(url)
  return { previewUrl, thumbnailUrl: previewUrl }
}

function promptMentionOptions(scene: Scene): ScenePromptMentionOption[] {
  const assetOptions = assetGroups.value
    .filter(group => [AssetTypeEnum.PERSON, AssetTypeEnum.SCENE, AssetTypeEnum.ITEM].includes(group.type))
    .flatMap(group => selectedAssetsFor(scene, group).map(asset => ({
    id: `asset-${asset.id}-${selectedVariantFor(scene, asset)?.id ?? 'base'}`,
    kind: asset.asset_type === AssetTypeEnum.PERSON
      ? 'person' as const
      : asset.asset_type === AssetTypeEnum.SCENE
        ? 'scene' as const
        : 'item' as const,
    label: selectedAssetLabel(scene, asset),
    syntax: `@{${asset.canonical_name}${selectedVariantFor(scene, asset) ? `#${selectedVariantFor(scene, asset)!.name}` : ''}}`,
    group: asset.asset_type === AssetTypeEnum.PERSON ? tr('角色') : asset.asset_type === AssetTypeEnum.SCENE ? tr('场景') : tr('道具'),
    previewUrl: selectedAssetImage(scene, asset) || undefined,
    thumbnailUrl: selectedAssetThumbnail(scene, asset) || undefined,
    fallbackUrl: selectedAssetImage(scene, asset) || undefined,
    description: asset.description || asset.canonical_name,
    aliases: asset.aliases || [],
  })))
  const draft = draftFor(scene)
  const voiceMappings = sceneVoiceReferenceMappings(scene)
  const mediaOptions: ScenePromptMentionOption[] = normalizeSequentialReferenceMedia(
    withBlockingReference(scene, draft.referenceMedia),
    { audioOffset: voiceMappings.length },
  ).map((reference, index) => {
    const label = reference.name || tr('{p0} {p1}', {
      p0: reference.type === 'image' ? '参考图片' : reference.type === 'audio' ? '参考音频' : '参考视频',
      p1: index + 1,
    })
    if (reference.type === 'audio') {
      return {
        id: `reference-audio-${reference.url}`,
        kind: 'audio' as const,
        label,
        syntax: videoReferenceMentionSyntax(reference),
        aliases: !draft.promptModel && !isSystemReferenceMedia(reference) ? [label] : undefined,
        group: tr('参考音频'),
        audioUrl: mediaUrl(reference.url),
        description: tr('已上传参考音频，点击播放'),
      }
    }
    return {
      id: `reference-${reference.type}-${reference.url}`,
      kind: reference.type,
      label,
      syntax: videoReferenceMentionSyntax(reference),
      aliases: !draft.promptModel && !isSystemReferenceMedia(reference) ? [label] : undefined,
      group: reference.type === 'image' ? tr('参考图片') : tr('参考视频'),
      ...referencePreview(scene, reference.url),
      description: reference.type === 'image' ? tr('已上传参考图片') : tr('已上传参考视频'),
    }
  })
  const audioOptions: ScenePromptMentionOption[] = voiceMappings.map((mapping, index) => {
    const reference = audioReferencesById.value[mapping.referenceId]
    const subject = mapping.kind === 'narrator' ? tr('旁白') : mapping.subjects.join('、')
    return {
      id: `audio-${scene.id}-${mapping.referenceId}-${index + 1}`,
      kind: 'audio',
      label: reference?.nickname ? tr('音频{p0} · {p1}', { p0: index + 1, p1: reference.nickname }) : tr('音频{p0}', { p0: index + 1 }),
      syntax: tr('@音频{p0}', { p0: index + 1 }),
      get group() { return tr('角色音色参考') },
      audioUrl: reference?.audio_url ? mediaUrl(reference.audio_url) : undefined,
      description: tr('仅用于参考{p0}的音色，点击播放', { p0: subject }),
    }
  })
  const numbered: ScenePromptMentionOption[] = draft.promptModel && draft.videoGenerationMode === 'reference'
    ? modelImageMentions(draft.prompt, videoInputImageReferences(scene)).map(({syntax, image}) => ({
        id: `numbered-${syntax}`, kind: 'image', syntax, label: `${syntax.startsWith('<') ? syntax.slice(1, -1) : syntax} · ${image.label}`,
        group: tr('参考图片'), displayOnly: true,
        ...referencePreview(scene, image.url),
      }))
    : []
  return [
    ...assetOptions,
    ...numbered,
    ...mediaOptions,
    ...audioOptions,
    {
      id: `duration-${scene.id}`,
      kind: 'duration',
      get label() { return tr('请设置时长') },
      get syntax() { return tr('@{镜头时长}') },
      get group() { return tr('镜头参数') },
      get description() { return tr('设置 1–30 秒') },
    },
  ]
}

function referenceLimitError(scene: Scene, model = selectedVideoModelConfig.value) {
  if (!model || draftFor(scene).videoGenerationMode !== 'reference') return ''
  const caps = model.capabilities
  const draft = draftFor(scene)
  const referencedMedia = referencedVideoMedia(referencePrompt(draft), draft.referenceMedia)
  const imageCount = videoInputImageReferences(scene, caps.max_reference_images).length
  const videos = referencedMedia.filter(item => item.type === 'video')
  const duration = videos.reduce((total, item) => total + (item.duration || 0), 0)
  if (caps.max_reference_images != null && imageCount > caps.max_reference_images) {
    return tr('参考图片超过 {p0} 张（包含资产图）', { p0: caps.max_reference_images })
  }
  if (caps.max_reference_videos != null && videos.length > caps.max_reference_videos) {
    return tr('参考视频超过 {p0} 个', { p0: caps.max_reference_videos })
  }
  if (duration > caps.reference_video_total_duration_max + 0.001) {
    return tr('参考视频总时长超过 {p0} 秒', { p0: caps.reference_video_total_duration_max })
  }
  for (const item of referencedMedia) {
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
  const audioUsage = referenceAudioUsage(
    [
      ...sceneAudioDurations(scene, model),
      ...referencedMedia.filter(item => item.type === 'audio').map(item => item.duration ?? null),
    ],
    caps,
  )
  if (audioUsage.error) return audioUsage.error
  const totalCount = imageCount + videos.length + audioUsage.count
  if (caps.max_total_references != null && totalCount > caps.max_total_references) {
    return tr('参考素材总数超过 {p0} 个（当前共 {p1} 个）', { p0: caps.max_total_references, p1: totalCount })
  }
  return ''
}

function fileExtension(file: File) {
  return file.name.split('.').pop()?.toLowerCase() || ''
}

function inspectVideoFile(file: File): Promise<{ duration: number; width: number; height: number }> {
  return new Promise((resolve, reject) => {
    const video = document.createElement('video')
    const url = URL.createObjectURL(file)
    const cleanup = () => URL.revokeObjectURL(url)
    video.preload = 'metadata'
    video.onloadedmetadata = () => {
      const result = { duration: video.duration, width: video.videoWidth, height: video.videoHeight }
      cleanup()
      resolve(result)
    }
    video.onerror = () => {
      cleanup()
      reject(new Error(tr('无法读取视频“{p0}”，请确认文件未损坏且编码受支持', { p0: file.name })))
    }
    video.src = url
  })
}

function inspectAudioFile(file: File): Promise<{ duration: number }> {
  return new Promise((resolve, reject) => {
    const audio = document.createElement('audio')
    const url = URL.createObjectURL(file)
    const cleanup = () => URL.revokeObjectURL(url)
    audio.preload = 'metadata'
    audio.onloadedmetadata = () => {
      const result = { duration: audio.duration }
      cleanup()
      resolve(result)
    }
    audio.onerror = () => {
      cleanup()
      reject(new Error(tr('无法读取音频“{p0}”，请确认文件未损坏且格式受支持', { p0: file.name })))
    }
    audio.src = url
  })
}

async function validateReferenceFiles(scene: Scene, files: File[], model: VideoGenerationModel) {
  const capabilities = model.capabilities
  const existingImages = withBlockingReference(scene, draftFor(scene).referenceMedia).filter(item => item.type === 'image').length
  const existingVideos = draftFor(scene).referenceMedia.filter(item => item.type === 'video')
  const existingAudioDurations = [
    ...sceneAudioDurations(scene, model),
    ...draftFor(scene).referenceMedia.filter(item => item.type === 'audio').map(item => item.duration ?? null),
  ]
  const imageFiles = files.filter(file => capabilities.reference_image_formats.includes(fileExtension(file)))
  const videoFiles = files.filter(file => capabilities.reference_video_formats.includes(fileExtension(file)))
  const audioFiles = files.filter(file => ['mp3', 'wav'].includes(fileExtension(file)))
  if (imageFiles.length + videoFiles.length + audioFiles.length !== files.length) {
    throw new Error(tr('仅支持当前模型配置允许的参考图片、MP4/MOV 视频及 MP3/WAV 音频'))
  }
  if (capabilities.max_reference_images != null && existingImages + imageFiles.length > capabilities.max_reference_images) {
    throw new Error(tr('当前模型最多接收 {p0} 张参考图片，已包含分镜所选资产图', { p0: capabilities.max_reference_images }))
  }
  if (capabilities.max_reference_videos != null && existingVideos.length + videoFiles.length > capabilities.max_reference_videos) {
    throw new Error(tr('当前模型最多接收 {p0} 个参考视频', { p0: capabilities.max_reference_videos }))
  }
  if (audioFiles.length && capabilities.max_reference_audios != null && capabilities.max_reference_audios <= 0) {
    throw new Error(tr('当前模型不支持参考音频，请切换支持参考音频的模型'))
  }
  if (capabilities.max_reference_audios != null && existingAudioDurations.length + audioFiles.length > capabilities.max_reference_audios) {
    throw new Error(tr('参考音频超过 {p0} 个（包含角色和旁白音色）', { p0: capabilities.max_reference_audios }))
  }
  const nextTotal = (existingImages + imageFiles.length) + (existingVideos.length + videoFiles.length) + (existingAudioDurations.length + audioFiles.length)
  if (capabilities.max_total_references != null && nextTotal > capabilities.max_total_references) {
    throw new Error(tr('参考素材总数超过 {p0} 个（当前共 {p1} 个）', { p0: capabilities.max_total_references, p1: nextTotal }))
  }
  for (const file of imageFiles) {
    if (capabilities.reference_image_max_size_mb != null && file.size > capabilities.reference_image_max_size_mb * 1024 * 1024) {
      throw new Error(tr('单张参考图片不能超过 {p0}MB', { p0: capabilities.reference_image_max_size_mb }))
    }
  }
  let totalDuration = existingVideos.reduce((total, item) => total + (item.duration || 0), 0)
  for (const file of videoFiles) {
    if (capabilities.reference_video_max_size_mb != null && file.size > capabilities.reference_video_max_size_mb * 1024 * 1024) {
      throw new Error(tr('单个参考视频不能超过 {p0}MB', { p0: capabilities.reference_video_max_size_mb }))
    }
    const metadata = await inspectVideoFile(file)
    if (metadata.duration < capabilities.reference_media_duration_min || metadata.duration > capabilities.reference_video_duration_max) {
      throw new Error(tr('当前模型要求单个参考视频时长为 {p0}-{p1} 秒', { p0: capabilities.reference_media_duration_min, p1: capabilities.reference_video_duration_max }))
    }
    const ratio = metadata.width / metadata.height
    const pixels = metadata.width * metadata.height
    const sideMin = capabilities.reference_video_side_min ?? capabilities.reference_media_side_min
    const sideMax = capabilities.reference_video_side_max ?? capabilities.reference_media_side_max
    if (metadata.width < sideMin || metadata.width > sideMax
      || metadata.height < sideMin || metadata.height > sideMax
      || ratio < capabilities.reference_media_ratio_min || ratio > capabilities.reference_media_ratio_max
      || pixels < capabilities.reference_video_pixels_min || pixels > capabilities.reference_video_pixels_max) {
      throw new Error(tr('视频“{p0}”的尺寸或宽高比不符合当前模型要求', { p0: file.name }))
    }
    totalDuration += metadata.duration
  }
  if (totalDuration > capabilities.reference_video_total_duration_max + 0.001) {
    throw new Error(tr('当前模型参考视频总时长不能超过 {p0} 秒', { p0: capabilities.reference_video_total_duration_max }))
  }
  const minAudioDuration = capabilities.reference_audio_duration_min ?? 2
  const maxAudioSizeMb = capabilities.reference_audio_max_size_mb === undefined ? 15 : capabilities.reference_audio_max_size_mb
  let totalAudioDuration = existingAudioDurations.reduce<number>((total, item) => total + (item ?? 0), 0)
  for (const file of audioFiles) {
    if (maxAudioSizeMb != null && file.size > maxAudioSizeMb * 1024 * 1024) {
      throw new Error(tr('单段参考音频不能超过 {p0}MB', { p0: maxAudioSizeMb }))
    }
    const metadata = await inspectAudioFile(file)
    if (metadata.duration < minAudioDuration || metadata.duration > capabilities.reference_audio_duration_max) {
      throw new Error(tr('单条参考音频需为 {p0}–{p1} 秒', { p0: minAudioDuration, p1: capabilities.reference_audio_duration_max }))
    }
    totalAudioDuration += metadata.duration
  }
  if (audioFiles.length && totalAudioDuration > capabilities.reference_audio_total_duration_max + 0.001) {
    throw new Error(tr('参考音频总时长超过 {p0} 秒', { p0: capabilities.reference_audio_total_duration_max }))
  }
}

async function uploadReferenceMedia(scene: Scene, files: File[]) {
  const model = selectedVideoModelConfig.value
  if (!model || !files.length || uploadingReferenceSceneIds.value.has(scene.id)) return
  setSceneBusy(uploadingReferenceSceneIds, scene.id, true)
  try {
    await validateReferenceFiles(scene, files, model)
    const uploaded: VideoReferenceMedia[] = []
    for (const file of files) uploaded.push(await api.uploadVideoReference(file, model.config_id))
    const draft = draftFor(scene)
    const existingKeys = new Set(draft.referenceMedia.map(item => `${item.type}:${item.mention_url || item.url}`))
    const additions = uploaded.filter(item => !existingKeys.has(`${item.type}:${item.mention_url || item.url}`))
    draft.referenceMedia = normalizeSequentialReferenceMedia([...draft.referenceMedia, ...additions], {
      audioOffset: sceneVoiceReferenceMappings(scene).length,
    })
    await saveScene(scene, false)
    notice.success(tr('已添加 {p0} 个参考素材', { p0: uploaded.length }))
  } catch (error) {
    notice.error((error as Error).message)
  } finally {
    setSceneBusy(uploadingReferenceSceneIds, scene.id, false)
  }
}

async function addLibraryReferences(scene: Scene, references: VideoReferenceMedia[]) {
  const model = selectedVideoModelConfig.value
  if (!model) return
  const draft = draftFor(scene)
  const additions = references.filter(item => !draft.referenceMedia.some(current => (item.library_resource_id != null && current.library_resource_id === item.library_resource_id) || current.url === item.url))
  const combined = normalizeSequentialReferenceMedia([...draft.referenceMedia, ...additions], {
    audioOffset: sceneVoiceReferenceMappings(scene).length,
  })
  const videos = combined.filter(item => item.type === 'video')
  const combinedImages = withBlockingReference(scene, combined).filter(item => item.type === 'image').length
  if (model.capabilities.max_reference_images != null && combinedImages > model.capabilities.max_reference_images) { notice.error(tr('参考图片数量超过当前模型限制')); return }
  if ((model.capabilities.max_reference_videos != null && videos.length > model.capabilities.max_reference_videos) || videos.reduce((total, item) => total + (item.duration || 0), 0) > model.capabilities.reference_video_total_duration_max + 0.001) {
    notice.error(tr('参考视频数量或总时长超过当前模型限制'))
    return
  }
  const combinedAudios = referenceAudioUsage(
    [...sceneAudioDurations(scene, model), ...combined.filter(item => item.type === 'audio').map(item => item.duration ?? null)],
    model.capabilities,
  )
  if (combinedAudios.error) {
    notice.error(combinedAudios.error)
    return
  }
  if (model.capabilities.max_total_references != null && (combinedImages + videos.length + combinedAudios.count) > model.capabilities.max_total_references) {
    notice.error(tr('参考素材总数超过 {p0} 个（当前共 {p1} 个）', { p0: model.capabilities.max_total_references, p1: combinedImages + videos.length + combinedAudios.count }))
    return
  }
  draft.referenceMedia = combined
  await saveScene(scene, false)
}

async function removeReferenceMedia(scene: Scene, index: number) {
  const draft = draftFor(scene)
  const removed = draft.referenceMedia[index]
  if (removed?.mention_url === SHEET_ID) {
    draft.sheetExcluded = true
    draft.prompt = unbindSheet(draft.prompt, scene)
  } else if (removed) {
    const syntax = videoReferenceMentionSyntax(removed)
    draft.prompt = draft.prompt.split(syntax).join('').replace(/[ \t]{2,}/g, ' ').trim()
    if (draft.generic.includes(syntax)) {
      draft.generic = draft.generic.split(syntax).join('').replace(/[ \t]{2,}/g, ' ').trim()
    }
  }
  draft.referenceMedia.splice(index, 1)
  draft.referenceMedia = normalizeSequentialReferenceMedia(draft.referenceMedia, {
    audioOffset: sceneVoiceReferenceMappings(scene).length,
  })
  await saveScene(scene, false)
}

function scenePromptLanguage(scene: Scene): string {
  const lang = (scene.prompt_params as Record<string, unknown> | undefined)?.prompt_language
    ?? scene.metadata?.prompt_language
  return lang === 'en' ? 'en' : 'zh'
}

function nextOrderedSceneFor(scene: Scene): Scene | null {
  const ordered = [...scenes.value].sort((left, right) => left.sequence - right.sequence || left.id - right.id)
  const index = ordered.findIndex(item => item.id === scene.id)
  return index >= 0 && index + 1 < ordered.length ? ordered[index + 1]! : null
}

function resolvePreviousSceneTailReference(scene: Scene, draft: SceneDraft): VideoReferenceMedia | null {
  const ordered = [...scenes.value].sort((left, right) => left.sequence - right.sequence || left.id - right.id)
  const index = ordered.findIndex(item => item.id === scene.id)
  if (index > 0) {
    const prevScene = ordered[index - 1]!
    const prevVideo = selectedVideoFor(prevScene)
    const prevMeta = prevVideo?.metadata
    if (
      prevVideo?.status === TaskStatusEnum.COMPLETED
      && prevMeta
      && typeof prevMeta.last_frame_url === 'string'
      && prevMeta.last_frame_url
      && ['provider', 'ffmpeg'].includes(String(prevMeta.last_frame_source))
      && !prevMeta.last_frame_extraction_error
    ) {
      const existingRef = readReferenceMedia([prevMeta.last_frame_reference])[0]
      return existingRef
        ? {
            ...existingRef,
            url: prevMeta.last_frame_url,
            source: 'previous_scene_last_frame',
            source_scene_id: prevScene.id,
            source_video_id: prevVideo.id,
          }
        : {
            type: 'image',
            url: prevMeta.last_frame_url,
            name: tr('分镜{p0}生成尾帧.png', { p0: prevScene.sequence }),
            content_type: 'image/png',
            source: 'previous_scene_last_frame',
            source_scene_id: prevScene.id,
            source_video_id: prevVideo.id,
          }
    }
    const prevDraft = sceneDrafts.value[prevScene.id] || makeSceneDraft(prevScene)
    if (prevDraft.videoGenerationMode === 'keyframes' && prevDraft.lastFrameUrl) {
      return {
        type: 'image',
        url: prevDraft.lastFrameUrl,
        name: tr('分镜{p0}生成尾帧.png', { p0: prevScene.sequence }),
        content_type: 'image/png',
        source: 'previous_scene_last_frame',
        source_scene_id: prevScene.id,
      }
    }
  }
  return draft.referenceMedia.find(item => isPreviousSceneTailReference(item))
    || draft.previousSceneTailFrame
    || null
}

async function uploadFrame(scene: Scene, kind: 'first' | 'last', event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file) return
  if (!file.type.startsWith('image/')) {
    notice.error(tr('首尾帧仅支持图片文件'))
    return
  }
  const frameLimitMb = selectedVideoModelConfig.value?.capabilities.reference_image_max_size_mb
  if (frameLimitMb !== null && file.size > (frameLimitMb ?? 20) * 1024 * 1024) {
    notice.error(tr('单张参考图片不能超过 {p0}MB', { p0: frameLimitMb ?? 20 }))
    return
  }
  const uploadKey = `${scene.id}:${kind}`
  uploadingFrameKey.value = uploadKey
  try {
    const uploaded = await api.upload(file, selectedVideoModelConfig.value?.config_id)
    const url = uploaded.url || `/media/${uploaded.filename}`
    const draft = draftFor(scene)
    if (kind === 'first') {
      draft.firstFrameUrl = url
      draft.firstFrameSource = 'manual'
    } else {
      draft.lastFrameUrl = url
    }
    await saveScene(scene, false)
    if (kind === 'last') {
      const nextScene = nextOrderedSceneFor(scene)
      if (nextScene) {
        const nextDraft = draftFor(nextScene)
        const resolvedTail = resolvePreviousSceneTailReference(nextScene, nextDraft)
        if (resolvedTail && resolvedTail.url === url && nextDraft.videoGenerationMode === 'keyframes') {
          const transitioned = transitionTailFrameBetweenModes({
            targetMode: 'keyframes',
            prompt: nextDraft.prompt,
            firstFrameUrl: nextDraft.firstFrameUrl,
            firstFrameSource: nextDraft.firstFrameSource,
            referenceMedia: nextDraft.referenceMedia,
            previousSceneTailFrame: nextDraft.previousSceneTailFrame,
            livePreviousSceneTailFrame: resolvedTail,
            promptInstruction: nextDraft.previousSceneTailInstruction,
            language: scenePromptLanguage(nextScene),
          })
          nextDraft.prompt = transitioned.prompt
          nextDraft.firstFrameUrl = transitioned.firstFrameUrl
          nextDraft.firstFrameSource = transitioned.firstFrameSource
          nextDraft.referenceMedia = transitioned.referenceMedia
          nextDraft.previousSceneTailFrame = transitioned.previousSceneTailFrame
          nextDraft.previousSceneTailInstruction = transitioned.previousSceneTailInstruction
          await saveScene(nextScene, false)
        }
      }
    }
    notice.success(kind === 'first' ? tr('首帧已上传') : tr('尾帧已上传'))
  } catch (error) {
    notice.error((error as Error).message)
  } finally {
    if (uploadingFrameKey.value === uploadKey) uploadingFrameKey.value = ''
  }
}

async function clearFrame(scene: Scene, kind: 'first' | 'last') {
  const draft = draftFor(scene)
  if (kind === 'first') {
    draft.firstFrameUrl = ''
    draft.firstFrameSource = null
  } else {
    draft.lastFrameUrl = ''
  }
  await saveScene(scene, false)
}

async function setVideoGenerationMode(scene: Scene, mode: 'reference' | 'keyframes') {
  const draft = draftFor(scene)
  if (draft.videoGenerationMode === mode) return
  draft.videoGenerationMode = mode
  const modeAdjustedPrompt = mode === 'reference'
    ? boundPrompt(draft.prompt, scene, draft.promptModel, draft.sheetExcluded)
    : plainPrompt(draft.prompt, scene)
  const transitioned = transitionTailFrameBetweenModes({
    targetMode: mode,
    prompt: modeAdjustedPrompt,
    firstFrameUrl: draft.firstFrameUrl,
    firstFrameSource: draft.firstFrameSource,
    referenceMedia: draft.referenceMedia,
    previousSceneTailFrame: draft.previousSceneTailFrame,
    livePreviousSceneTailFrame: resolvePreviousSceneTailReference(scene, draft),
    promptInstruction: draft.previousSceneTailInstruction,
    language: scenePromptLanguage(scene),
  })
  draft.prompt = transitioned.prompt
  draft.firstFrameUrl = transitioned.firstFrameUrl
  draft.firstFrameSource = transitioned.firstFrameSource
  draft.referenceMedia = transitioned.referenceMedia
  draft.previousSceneTailFrame = transitioned.previousSceneTailFrame
  draft.previousSceneTailInstruction = transitioned.previousSceneTailInstruction
  await saveScene(scene, false)
}

function setChapterGenerating(chapterId: number, value: boolean) {
  const next = new Set(generatingChapterIds.value)
  value ? next.add(chapterId) : next.delete(chapterId)
  generatingChapterIds.value = next
}

function setGenerationError(chapterId: number, message = '') {
  generationErrors.value = { ...generationErrors.value, [chapterId]: message }
}

async function fetchChapterScenes(chapterId: number) {
  const response = await api.workbenchBootstrap(projectId.value, chapterId)
  return {
    chapter: response.data.chapter,
    assets: response.data.assets,
    scenes: response.data.scenes,
    videos: response.data.videos as Record<number, VideoResult[]>,
  }
}

function showChapterScenes(result: Awaited<ReturnType<typeof fetchChapterScenes>>) {
  focusedPromptSceneId.value = 0
  activeChapter.value = result.chapter
  assets.value = result.assets
  scenes.value = result.scenes
  videos.value = result.videos
  const chapterModelId = Number(result.scenes[0]?.metadata?.video_model_config_id)
  const chapterModel = videoModels.value.find(item => item.config_id === chapterModelId)
  const projectModel = videoModels.value.find(item => item.config_id === project.value?.video_model_config_id)
  selectedVideoModel.value = String(chapterModel?.config_id || projectModel?.config_id || fallbackVideoModel.value)
  videoGenerationErrors.value = {}
  const requestedSceneId = Number(route.query.scene)
  const requestedScene = result.scenes.find(scene => scene.id === requestedSceneId)
  activeSceneId.value = requestedScene?.id || result.scenes[0]?.id || 0
  initializeSceneDrafts(result.scenes)
  resumeVideoPolling()
  result.scenes.forEach(scene => ensureSceneVoiceReferencePrompt(scene))
  void hydrateSceneAudioReferences(result.scenes)
  void nextTick(() => {
    setupSceneTracking()
    if (requestedScene) selectSceneById(requestedScene.id)
  })
}

async function ensureFirstChapter() {
  // 人工项目可能尚未创建任何章节：先建「第一章」，保证分镜有归属
  const created = (await api.createChapter({
    novel_id: projectId.value,
    number: 1,
    get name() { return tr('第一章') },
    content: '',
  })).data
  chapters.value = [created]
  return created
}

async function createManualScene(chapterId = activeChapterId.value) {
  if (creatingManualScene.value) return
  creatingManualScene.value = true
  let chapter = chapterId
    ? chapters.value.find(item => item.id === chapterId)
    : chapters.value[0]
  if (!chapter) {
    try {
      chapter = await ensureFirstChapter()
    } catch (error) {
      notice.error((error as Error).message)
      creatingManualScene.value = false
      return
    }
    activeChapterId.value = chapter.id
    activeChapter.value = chapter
  }
  try {
    const created = (await api.createScene({
      chapter_id: chapter.id,
      sequence: nextManualSceneSequence(scenes.value),
      description: '',
      prompt: '',
      duration: 6,
    })).data
    if (activeChapterId.value !== chapter.id) return
    if (!scenes.value.length) {
      scenes.value = [created]
    } else {
      scenes.value = [...scenes.value, created]
    }
    activeSceneId.value = created.id
    regenerateSetupOpen.value = false
    videos.value[created.id] = []
    sceneDrafts.value[created.id] = makeSceneDraft(created)
    void nextTick(setupSceneTracking)
    // 人工模式创建分镜后切到故事板视图，直接展示空白分镜操作框
    if (workspaceView.value === 'workflow') selectWorkspaceView('storyboard')
  } catch (error) {
    notice.error((error as Error).message)
  } finally {
    creatingManualScene.value = false
  }
}

async function fetchTaskOrNull(taskId: string) {
  // 查询任务；仅当任务不存在（404，如服务端重启清库）时返回 null 以便静默，
  // 其它错误（网络等）原样抛出。任务执行失败的错误在 error_message 里，不在此处。
  try {
    return (await api.task(taskId)).data
  } catch (error) {
    const message = (error as Error).message
    if (/404|不存在|not found/i.test(message)) return null
    throw error
  }
}

async function pollStoryboardTask(chapterId: number, taskId: string) {
  // 轮询某个分镜拆解任务直到终态；拿到终态后才清理持久化状态，
  // 组件卸载（切页/刷新）时保留持久化，下次进入自动恢复“生成中”。
  if (pollingStoryboardTaskIds.has(chapterId)) return
  pollingStoryboardTaskIds.add(chapterId)
  delete disconnectedStoryboardTasks.value[chapterId]
  setChapterGenerating(chapterId, true)
  setGenerationError(chapterId)
  try {
    let current = await fetchTaskOrNull(taskId)
    if (current === null) {
      clearPersistedStoryboardTask(chapterId)
      throw new Error(tr('生成任务已不可用，请重新生成分镜'))
    }
    while (alive && !terminalTaskStatuses.has(current.status)) {
      await sleep(2200)
      current = await fetchTaskOrNull(taskId)
      if (current === null) {
        clearPersistedStoryboardTask(chapterId)
        throw new Error(tr('生成任务已不可用，请重新生成分镜'))
      }
    }
    if (!alive) return // 组件卸载：任务可能仍在跑，保留持久化，下次进入自动恢复
    if (current.status !== TaskStatusEnum.COMPLETED) {
      clearPersistedStoryboardTask(chapterId)
      throw new Error(current.error_message || tr('Agent 分镜生成失败'))
    }
    const result = await fetchChapterScenes(chapterId)
    clearPersistedStoryboardTask(chapterId)
    if (activeChapterId.value === chapterId) showChapterScenes(result)
    const chapterNumber = chapters.value.find(item => item.id === chapterId)?.number || ''
    notice.success(tr('第 {p0} 集分镜已生成', { p0: chapterNumber }))
  } catch (error) {
    if (!alive) return
    const pendingTask = readPersistedStoryboardTasks()[chapterId]
    if (pendingTask) disconnectedStoryboardTasks.value[chapterId] = pendingTask
    const message = pendingTask ? tr('暂时无法获取生成进度，已保留这次任务。重新连接后继续查看结果。') : (error as Error).message
    setGenerationError(chapterId, message)
    notice.error(message)
  } finally {
    pollingStoryboardTaskIds.delete(chapterId)
    if (alive) setChapterGenerating(chapterId, false)
  }
}

function restorePersistedStoryboardTasks() {
  // 进入页面时恢复切页/刷新前未完成的分镜拆解任务（sessionStorage 持久化）
  const tasks = readPersistedStoryboardTasks()
  for (const [chapterId, taskId] of Object.entries(tasks)) {
    const id = Number(chapterId)
    if (!Number.isInteger(id) || id < 1 || !taskId) continue
    void pollStoryboardTask(id, taskId)
  }
}

async function generateChapterStoryboard(chapterId: number, replaceExisting = false) {
  if (!chapterId || generatingChapterIds.value.has(chapterId)) return
  const pendingTask = readPersistedStoryboardTasks()[chapterId]
  if (pendingTask) { await pollStoryboardTask(chapterId, pendingTask); return }
  if (missingGenerationOptions.value) return
  setChapterGenerating(chapterId, true)
  setGenerationError(chapterId)
  try {
    const task = (await api.generateScenes(
      chapterId,
      replaceExisting,
      Number(stageModelId.value),
      project.value?.storyboard_enabled ? Number(sheetModelId.value) : undefined,
      generateBlockingMaps.value,
      storyboardSkillId.value,
      storyboardExtraOptions.value,
    )).data
    // 后端保证同章节唯一进行中任务：若已有任务在跑，这里拿到的就是同一任务。
    persistStoryboardTask(chapterId, task.id)
    await pollStoryboardTask(chapterId, task.id)
  } catch (error) {
    if (!alive) return
    const message = (error as Error).message
    setGenerationError(chapterId, message)
    notice.error(message)
    setChapterGenerating(chapterId, false)
  }
}

function toggleRegenerateSetup() {
  const chapterId = activeChapterId.value
  if (!chapterId || generatingChapterIds.value.has(chapterId) || waitingAnalysis.value) return
  if (canReconnectStoryboard.value) {
    void retryStoryboard()
    return
  }
  regenerateSetupOpen.value = !regenerateSetupOpen.value
}

async function confirmStoryboardGenerate(payload: StoryboardGenerateConfirmPayload) {
  const chapterId = activeChapterId.value
  if (!chapterId || generatingChapterIds.value.has(chapterId)) return
  storyboardSkillId.value = payload.skillId
  stageModelId.value = String(payload.assistantModelConfigId)
  generateBlockingMaps.value = payload.generateBlockingMaps
  shotDurationMax.value = payload.shotDurationMax
  autoOptimizeVideoPrompts.value = payload.autoOptimizeVideoPrompts
  if (payload.sheetModelConfigId) sheetModelId.value = String(payload.sheetModelConfigId)
  if (payload.videoModelConfigId) {
    selectedVideoModel.value = String(payload.videoModelConfigId)
    persistedVideoModelId.value = payload.videoModelConfigId
  }
  if (project.value) {
    project.value = {
      ...project.value,
      shot_duration_max: payload.shotDurationMax,
      ...(payload.videoModelConfigId ? { video_model_config_id: payload.videoModelConfigId } : {}),
    }
  }
  if (Boolean(project.value?.storyboard_enabled) !== payload.storyboardEnabled) {
    await toggleSheets(payload.storyboardEnabled)
    if (Boolean(project.value?.storyboard_enabled) !== payload.storyboardEnabled) return
  }
  storyboardExtraOptions.value = {
    videoModelConfigId: payload.videoModelConfigId,
    shotDurationMax: payload.shotDurationMax,
    autoOptimizeVideoPrompts: payload.autoOptimizeVideoPrompts,
  }
  regenerateSetupOpen.value = false
  if (payload.replaceExisting) {
    const analysis = (await api.novelAnalysis(projectId.value)).data
    const gate = analysisGate(analysis?.status, analysis?.response_data?.analysis_completed === true)
    if (gate === 'failed') {
      const msg = analysis?.error_message || tr('项目分析失败，请回到剧本页重新分析')
      setGenerationError(chapterId, msg)
      notice.error(msg)
      return
    }
    if (gate === 'wait') {
      notice.info(tr('项目分析尚未完成，完成后将自动生成本集分镜'))
      await waitForAnalysisThenGenerate(chapterId, true)
      return
    }
    await generateChapterStoryboard(chapterId, true)
    return
  }
  await waitForAnalysisThenGenerate(chapterId, false)
}

async function loadChapter(chapterId: number) {
  cancelPromptOptimizations()
  chapterScreenplayAbort.abort()
  batchMonitor?.abort()
  blockingMapsController?.abort()
  batchGeneratingVideos.value = false
  const loadVersion = ++chapterLoadVersion
  stopVideoPolling()
  submittingVideoSceneIds.value.clear()
  generatingVideoSceneIds.value = new Set()
  videoSyncErrors.value = {}
  focusedPromptSceneId.value = 0
  regenerateSetupOpen.value = false
  activeChapterId.value = chapterId
  activeChapter.value = chapters.value.find(item => item.id === chapterId) ?? null
  scenes.value = []
  videos.value = {}
  activeSceneId.value = 0
  sceneDrafts.value = {}
  loading.value = true
  setGenerationError(chapterId)
  try {
    const result = await fetchChapterScenes(chapterId)
    if (loadVersion !== chapterLoadVersion || activeChapterId.value !== chapterId) return
    showChapterScenes(result)
    loading.value = false
    restorePromptBatch()
    void api.latestVideoBatch(chapterId).then(response => {
      if (alive && loadVersion === chapterLoadVersion && response.data) void monitorVideoBatch(response.data.id)
    }).catch(() => { /* Video polling remains available if batch status is temporarily unavailable. */ })
  } catch (error) {
    if (loadVersion !== chapterLoadVersion || activeChapterId.value !== chapterId) return
    const message = (error as Error).message
    setGenerationError(chapterId, message)
    notice.error(message)
  } finally {
    if (loadVersion === chapterLoadVersion && activeChapterId.value === chapterId) loading.value = false
  }
}

async function load() {
  loading.value = true
  try {
    const [novelResponse, chapterResponse, videoModelResponse] = await Promise.all([
      api.novelMeta(projectId.value),
      api.chapters(projectId.value),
      api.videoGenerationModels(),
    ])
    const settings = readShortDramaSettings(novelResponse.data)
    project.value = {
      ...novelResponse.data,
      aspectRatio: settings.aspectRatio || '9:16',
      resolution: settings.resolution || '720p',
      style: settings.style || tr('写实通用'),
      workflowKind: novelResponse.data.workflow_kind,
      creationMode: 'agent',
    }
    shotDurationMax.value = novelResponse.data.shot_duration_max ?? 15
    chapters.value = chapterResponse.data.items
    videoModels.value = videoModelResponse.data
    void exportApi.models().then(response => { if (alive) enhancementModels.value = response.data }).catch(() => { enhancementModels.value = [] })
    void api.audioEnhancementModels?.()?.then(response => { if (alive) audioEnhancementModels.value = response.data || [] }).catch(() => { audioEnhancementModels.value = [] })
    const savedVideoModel = videoModels.value.find(item => item.config_id === novelResponse.data.video_model_config_id)
    persistedVideoModelId.value = savedVideoModel?.config_id ?? null
    selectedVideoModel.value = String(savedVideoModel?.config_id || fallbackVideoModel.value)
    const preferredChapter = Number(route.query.chapter)
    const firstChapter = chapters.value.find(item => item.id === preferredChapter) ?? chapters.value[0]
    if (firstChapter) {
      if (preferredChapter !== firstChapter.id) {
        void router.replace({ query: { ...route.query, chapter: String(firstChapter.id) } })
      }
      await loadChapter(firstChapter.id)
    }
    else loading.value = false
    // 恢复切页/刷新前未完成的分镜拆解任务（sessionStorage 持久化）
    restorePersistedStoryboardTasks()
  } catch (error) {
    const message = (error as Error).message
    setGenerationError(activeChapterId.value, message)
    notice.error(message)
    loading.value = false
  }
}

function sceneViewportAnchor() {
  const fixedHeaderHeight = document.querySelector<HTMLElement>('.short-drama-workspace-header')?.getBoundingClientRect().height || 72
  return Math.ceil(fixedHeaderHeight + chapterToolbarHeight.value + 12)
}

function syncActiveSceneFromViewport() {
  if (programmaticSceneId) return
  const elements = [...document.querySelectorAll<HTMLElement>('[data-scene-id]')]
  if (!elements.length) return
  const container = sceneScrollContainer
  if (container && container.scrollTop + container.clientHeight >= container.scrollHeight - 2) {
    activeSceneId.value = Number(elements.at(-1)?.dataset.sceneId) || activeSceneId.value
    return
  }
  const anchor = sceneViewportAnchor()
  let active = elements[0]
  for (const element of elements) {
    if (element.getBoundingClientRect().top > anchor) break
    active = element
  }
  activeSceneId.value = Number(active?.dataset.sceneId) || activeSceneId.value
}

function scheduleProgrammaticSceneUnlock(delay: number) {
  if (sceneScrollUnlockTimer) clearTimeout(sceneScrollUnlockTimer)
  sceneScrollUnlockTimer = setTimeout(() => {
    programmaticSceneId = 0
    syncActiveSceneFromViewport()
  }, delay)
}

function handleSceneScroll() {
  if (programmaticSceneId) {
    scheduleProgrammaticSceneUnlock(180)
    return
  }
  if (sceneScrollFrame) return
  sceneScrollFrame = requestAnimationFrame(() => {
    sceneScrollFrame = 0
    syncActiveSceneFromViewport()
  })
}

function selectScene(scene: Scene) {
  programmaticSceneId = scene.id
  activeSceneId.value = scene.id
  document.getElementById(`scene-${scene.id}`)?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  scheduleProgrammaticSceneUnlock(700)
}

function selectSceneById(sceneId: number) {
  const scene = scenes.value.find(item => item.id === sceneId)
  if (scene) selectScene(scene)
}

// Result cards can change only the query while Vue keeps this page mounted.
// Wait for the storyboard view to render before revealing its target.
watch(() => [route.query.scene, route.query.chapter, workspaceView.value], async ([, , currentView], [, , previousView]) => {
  const chapterId = Number(route.query.chapter)
  let chapterReloaded = false
  if (chapterId && chapterId !== activeChapterId.value && chapters.value.some(item => item.id === chapterId)) {
    await flushPendingSceneSaves()
    if (chapterId !== activeChapterId.value) {
      await loadChapter(chapterId)
      chapterReloaded = true
    }
  }
  if (!chapterReloaded && previousView === 'workflow' && currentView === 'storyboard' && activeChapterId.value) {
    const targetChapterId = activeChapterId.value
    const loadVersion = chapterLoadVersion
    const previousSceneId = activeSceneId.value
    await workbenchStore.flushPendingSceneSaves()
    if (alive && loadVersion === chapterLoadVersion && activeChapterId.value === targetChapterId && workspaceView.value === 'storyboard') {
      try {
        const rows = await fetchChapterScenes(targetChapterId)
        if (alive && loadVersion === chapterLoadVersion && activeChapterId.value === targetChapterId && workspaceView.value === 'storyboard') {
          showChapterScenes(rows)
          if (!Number(route.query.scene) && rows.scenes.some(item => item.id === previousSceneId)) {
            activeSceneId.value = previousSceneId
          }
        }
      } catch (error) {
        if (alive) notice.error(error instanceof Error ? error.message : tr('刷新分镜数据失败'))
      }
    }
  }
  await nextTick()
  if (workspaceView.value === 'storyboard' && !loading.value) {
    setupSceneTracking()
    selectSceneById(Number(route.query.scene))
  }
}, { flush: 'post' })

function setupChapterToolbarObserver() {
  chapterToolbarObserver?.disconnect()
  const toolbar = document.querySelector<HTMLElement>('.chapter-toolbar')
  if (!toolbar) return
  const syncHeight = () => {
    chapterToolbarHeight.value = Math.max(1, Math.ceil(toolbar.getBoundingClientRect().height))
  }
  syncHeight()
  if (typeof ResizeObserver !== 'undefined') {
    chapterToolbarObserver = new ResizeObserver(syncHeight)
    chapterToolbarObserver.observe(toolbar)
  }
}

async function selectChapter(chapter: Chapter) {
  if (chapter.id === activeChapterId.value) return
  chapterDetailOpen.value = false
  focusedPromptSceneId.value = 0
  await flushPendingSceneSaves()
  await loadChapter(chapter.id)
  await router.replace({ query: { ...route.query, chapter: String(chapter.id), scene: undefined } })
}

function setupSceneTracking() {
  setupChapterToolbarObserver()
  const nextContainer = document.querySelector<HTMLElement>('.app-content')
  if (sceneScrollContainer !== nextContainer) {
    sceneScrollContainer?.removeEventListener('scroll', handleSceneScroll)
    sceneScrollContainer = nextContainer
    sceneScrollContainer?.addEventListener('scroll', handleSceneScroll, { passive: true })
  }
  syncActiveSceneFromViewport()
}

function scheduleSceneSave(scene: Scene, delay = 600) {
  if (!sceneAutoSaveEnabled.value) {
    manualSaveSceneIds.add(scene.id)
    return
  }
  const existing = sceneAutoSaveTimers.get(scene.id)
  if (existing) clearTimeout(existing)
  sceneAutoSaveTimers.set(scene.id, setTimeout(() => {
    sceneAutoSaveTimers.delete(scene.id)
    void saveScene(scene)
  }, delay))
}

function updateSceneText(scene: Scene, field: 'description' | 'prompt', event: Event) {
  draftFor(scene)[field] = (event.target as HTMLTextAreaElement).value
  scheduleSceneSave(scene)
}

function restoreSheet(scene: Scene) {
  const sheet = sheetReference(scene)
  if (!sheet) return
  const draft = draftFor(scene)
  draft.sheetExcluded = false
  draft.referenceMedia = includeSheet(draft.referenceMedia, sheet)
  if (draft.videoGenerationMode === 'reference') draft.prompt = bindSheet(draft.prompt, scene, draft.promptModel)
}

function replaceSheetScene(updated: Scene) {
  const excluded = draftFor(updated).sheetExcluded
  scenes.value = scenes.value.map(scene => scene.id === updated.id ? updated : scene)
  if (!excluded) restoreSheet(updated)
}

function replaceBlockingScene(updated: Scene) {
  scenes.value = scenes.value.map(scene => scene.id === updated.id ? updated : scene)
  const draft = draftFor(updated)
  if (draft.videoGenerationMode === 'reference' && updated.blocking_reference) {
    draft.prompt = bindBlocking(draft.prompt, updated, draft.promptModel)
  }
}

async function flushSceneBeforeAuxGenerate(scene: Scene) {
  if (sceneSavePending(scene.id)) {
    clearTimeout(sceneAutoSaveTimers.get(scene.id))
    sceneAutoSaveTimers.delete(scene.id)
    await saveScene(scene, false)
  } else if (sceneSaveQueues.has(scene.id)) {
    await sceneSaveQueues.get(scene.id)
  }
}
const agentStore = useCreationAgentStore()
const sheetReceipts = computed(() => agentStore.projectId === projectId.value
  ? agentStore.messages.flatMap(message => message.production || []).filter(receipt =>
    receipt.operation === 'storyboard_sheet_edit' && receipt.scene_id && scenes.value.some(scene => scene.id === receipt.scene_id)) : [])
watch(() => sheetReceipts.value.map(receipt => `${receipt.task_id}:${receipt.status}`).join('|'), async () => {
  const chapterId = activeChapterId.value
  for (const id of new Set(sheetReceipts.value.map(receipt => receipt.scene_id!))) {
    try {
      const updated = (await api.scene(id)).data
      if (activeChapterId.value === chapterId) replaceSheetScene(updated)
    } catch { /* The task receipt remains available; a page reload can retry the scene read. */ }
  }
})

function useSavedSheet(scene: Scene) {
  restoreSheet(scene)
  scheduleSceneSave(scene)
}

function modelDrafts(scene: Scene) {
  return Array.from(modelPromptTexts(scene), ([model, text]) => ({model, text,
    label: videoModels.value.find(item => item.model_type === model)?.name || model}))
}

function selectPromptVersion(scene: Scene, prompt: string, model: string) {
  const draft = draftFor(scene)
  const previous = draft.modelVersions[draft.promptModel]
  if (previous) previous.prompt = plainPrompt(draft.prompt, scene)
  draft.promptModel = model
  updateScenePrompt(scene, draft.videoGenerationMode === 'reference' ? boundPrompt(prompt, scene, model, draft.sheetExcluded) : plainPrompt(prompt, scene))
}

const promptOptimizations = ref(new Map<number, AbortController>())
const batchPromptProgress = ref<{ total: number; finished: number; failed: number; running: boolean; error?: string } | null>(null)
let batchPromptController: AbortController | null = null
const pendingModelPrompts = computed(() => scenes.value.filter(scene => {
  const draft = draftFor(scene)
  return draft.prompt.trim() && draft.promptModel !== selectedVideoModelConfig.value?.model_type
}))

async function monitorPromptBatch(task: AiTask, controller: AbortController) {
  const refreshed = new Set<number>()
  async function show(state: AiTask) {
    if (controller.signal.aborted) return
    const ids = (state.response_data?.saved_scene_ids ?? []) as number[]
    const failures = (state.response_data?.failed_scene_ids ?? []) as number[]
    batchPromptProgress.value = {
      total: Number(state.response_data?.total ?? state.request_params?.total ?? 0),
      finished: ids.length + failures.length, failed: failures.length,
      running: !terminalTaskStatuses.has(state.status), error: state.error_message || undefined,
    }
    for (const id of ids) {
      if (refreshed.has(id)) continue
      const before = scenes.value.find(scene => scene.id === id)
      if (!before || sceneSaveQueues.has(id) || sceneSavePending(id)) continue
      if (state.request_params?.model_type && before.metadata?.video_prompt_model === state.request_params.model_type) {
        refreshed.add(id)
        continue
      }
      const draft = draftFor(before)
      if (JSON.stringify(draft) !== JSON.stringify(makeSceneDraft(before))) continue
      const original = JSON.stringify(draft)
      const updated = (await api.scene(id)).data
      if (controller.signal.aborted || original !== JSON.stringify(draft) || sceneSaveQueues.has(id) || sceneSavePending(id)) continue
      scenes.value = scenes.value.map(scene => scene.id === id ? updated : scene)
      sceneDrafts.value[id] = makeSceneDraft(updated)
      refreshed.add(id)
    }
  }
  await show(task)
  if (terminalTaskStatuses.has(task.status)) return
  await pollUntilTerminal(async signal => {
    const state = (await api.task(task.id, signal)).data
    await show(state)
    return state
  }, {signal: controller.signal, intervalMs: 2000, terminalStatuses: terminalTaskStatuses,
    requestTimeoutMs: 45000, retryOnError: retryableStatusError})
}

async function trackPromptBatch(load: () => Promise<AiTask | null>) {
  batchPromptController?.abort()
  const controller = new AbortController()
  batchPromptController = controller
  try {
    const task = await load()
    if (controller.signal.aborted) return
    if (task) await monitorPromptBatch(task, controller)
    else batchPromptProgress.value = null
  } catch (error) {
    if (!controller.signal.aborted) {
      const message = (error as Error).message
      batchPromptProgress.value = {total: 0, finished: 0, failed: 0, running: false, error: message}
    }
  }
}

function restorePromptBatch() {
  const chapterId = activeChapterId.value
  if (alive && chapterId) void trackPromptBatch(async () => (await api.latestPromptBatch(chapterId)).data)
}

function reconnectPromptBatch() {
  if (!document.hidden && batchPromptProgress.value?.error) restorePromptBatch()
}

function optimizeChapterPrompts() {
  const model = selectedVideoModelConfig.value
  if (!model || batchPromptProgress.value?.running || promptOptimizations.value.size || !pendingModelPrompts.value.length) return
  const chapterId = activeChapterId.value
  const targets = pendingModelPrompts.value.map(scene => {
    const facts = optimizationInput(scene, model)
    const draft = draftFor(scene)
    return {draft, input: {scene_id: scene.id, model_config_id: model.config_id, ...facts,
      cached_prompt: cachedModelPrompt(scene, model, facts, draft.modelVersions)}}
  })
  batchPromptProgress.value = {total: targets.length, finished: 0, failed: 0, running: true}
  void trackPromptBatch(async () => {
    if ((sceneAutoSaveTimers.size || manualSaveSceneIds.size || sceneSaveQueues.size) && !await flushPendingSceneSaves()) {
      throw new Error(tr('分镜内容已修改，请按当前内容重新优化'))
    }
    const shots = targets.map(({draft, input}) => ({...input, expected_prompt: draft.basePrompt}))
    return (await api.optimizeChapterPrompts(chapterId, shots)).data
  })
}

function cancelPromptOptimizations() {
  batchPromptController?.abort()
  batchPromptController = null
  batchPromptProgress.value = null
  cancelSinglePromptOptimizations()
}

function cancelSinglePromptOptimizations() {
  for (const controller of promptOptimizations.value.values()) controller.abort()
  promptOptimizations.value.clear()
}

function optimizationInput(scene: Scene, model: VideoGenerationModel) {
  const draft = draftFor(scene)
  const submitted: { type: 'image' | 'video' | 'audio'; label: string }[] = []
  if (draft.videoGenerationMode === 'keyframes') {
    if (draft.firstFrameUrl) submitted.push({ type: 'image', label: tr('首帧') })
    if (draft.lastFrameUrl) submitted.push({ type: 'image', label: tr('尾帧') })
  } else {
    for (const ref of videoInputImageReferences(scene, model.capabilities.max_reference_images, true)) submitted.push({ type: 'image', label: ref.label })
    for (const ref of referencedVideoMedia(draft.prompt, draft.referenceMedia).filter(item => item.type === 'video')) {
      submitted.push({ type: 'video', label: ref.name || tr('参考视频') })
    }
    if (model.capabilities.supports_audio) {
      for (const mapping of sceneVoiceReferenceMappings(scene)) submitted.push({ type: 'audio', label: mapping.subjects.join('、') || tr('旁白') })
    }
  }
  return { generic_prompt: plainPrompt(draft.prompt, scene), duration: sceneDuration(scene, model),
    aspect_ratio: sceneAspectRatio(scene, model), generation_mode: draft.videoGenerationMode, submitted_media: submitted }
}

async function toggleModelPrompt(scene: Scene) {
  const draft = draftFor(scene)
  if (draft.promptModel) {
    selectPromptVersion(scene, draft.generic, '')
    return
  }
  const model = selectedVideoModelConfig.value
  if (!model) return
  await optimizeModelPrompt(scene, model)
}

function reusableModelPrompt(scene: Scene) {
  const model = selectedVideoModelConfig.value
  const draft = draftFor(scene)
  if (!model || draft.promptModel) return undefined
  return cachedModelPrompt(scene, model, optimizationInput(scene, model), draft.modelVersions)
}

async function optimizeModelPrompt(scene: Scene, model: VideoGenerationModel, reportError = true): Promise<boolean> {
  const draft = draftFor(scene)
  if (!draft.prompt.trim() || promptOptimizations.value.has(scene.id)) return false
  const facts = optimizationInput(scene, model)
  const input = JSON.stringify(facts)
  const cached = cachedModelPrompt(scene, model, facts, draft.modelVersions)
  const controller = new AbortController()
  if (!cached) promptOptimizations.value.set(scene.id, controller)
  try {
    const optimized = cached ?? await resolveModelPrompt(scene, model, facts, draft.modelVersions, controller.signal)
    if (controller.signal.aborted || selectedVideoModelConfig.value?.config_id !== model.config_id) return false
    if (JSON.stringify(optimizationInput(scene, model)) !== input) {
      if (reportError) notice.info(tr('分镜内容已修改，请按当前内容重新优化'))
      return false
    }
    draft.generic = facts.generic_prompt
    draft.modelVersions[model.model_type] = { prompt: optimized, input }
    selectPromptVersion(scene, optimized, model.model_type)
    return true
  } catch (error) {
    if (!controller.signal.aborted && reportError) notice.error((error as Error).message)
    return false
  } finally {
    if (promptOptimizations.value.get(scene.id) === controller) promptOptimizations.value.delete(scene.id)
  }
}

function updateScenePrompt(scene: Scene, value: string) {
  const draft = draftFor(scene)
  const synced = syncStoryboardSegmentTimeRanges(value)
  draft.prompt = synced
  const summed = sumPromptSegmentDurations(synced)
  if (summed !== null) {
    draft.duration = Math.max(1, Math.round(summed))
  }
  scheduleSceneSave(scene)
}

function openPromptFocus(scene: Scene) {
  activeSceneId.value = scene.id
  focusedPromptSceneId.value = scene.id
}

function closePromptFocus() {
  focusedPromptSceneId.value = 0
}

function updateFocusedPrompt(value: string) {
  if (focusedPromptScene.value) updateScenePrompt(focusedPromptScene.value, value)
}

function updateSceneDraft<K extends keyof SceneDraft>(scene: Scene, field: K, value: SceneDraft[K]) {
  draftFor(scene)[field] = value
  scheduleSceneSave(scene)
}

async function saveScene(
  scene: Scene,
  showNotice = false,
  model: VideoGenerationModel | null = selectedVideoModelConfig.value,
) {
  const pendingTimer = sceneAutoSaveTimers.get(scene.id)
  if (pendingTimer) clearTimeout(pendingTimer)
  sceneAutoSaveTimers.delete(scene.id)

  const previous = sceneSaveQueues.get(scene.id) ?? Promise.resolve()
  const queued = previous.then(async () => {
    const draft = draftFor(scene)
    let currentScene = scenes.value.find(item => item.id === scene.id) ?? scene
    const duration = sceneDuration(currentScene, model)
    draft.duration = duration
    try {
      const persist = () => api.updateScene(scene.id, {
        description: draft.description,
        prompt: draft.prompt,
        duration,
        asset_ids: draft.selectedAssetIds,
        metadata: {
          ...(currentScene.metadata || {}),
          video_generation_mode: draft.videoGenerationMode,
          first_frame_url: draft.firstFrameUrl || undefined,
          first_frame_source: draft.firstFrameUrl ? (draft.firstFrameSource || 'manual') : undefined,
          last_frame_url: draft.lastFrameUrl || undefined,
          previous_scene_last_frame_reference: draft.previousSceneTailFrame || undefined,
          previous_scene_last_frame_prompt_instruction: draft.previousSceneTailInstruction || undefined,
          asset_variant_ids: draft.selectedVariantIds,
          video_prompt_model: draft.promptModel,
          ...(draft.generic ? {generic_video_prompt: draft.generic} : {}),
          ...(Object.keys(draft.modelVersions).length ? {video_prompt_versions: draft.modelVersions} : {}),
          storyboard_sheet_excluded: draft.sheetExcluded,
          video_reference_media: draft.referenceMedia,
          video_resolution: sceneResolution(currentScene, model),
          video_aspect_ratio: sceneAspectRatio(currentScene, model),
          video_output_format: sceneOutputFormat(currentScene, model),
          return_last_frame: draft.returnLastFrame,
          auto_enhancement: draft.autoEnhancement,
          auto_audio_enhancement: draft.autoAudioEnhancement,
        },
      }, draft.basePrompt)
      let updated: Scene
      try {
        updated = (await persist()).data
      } catch (error) {
        if (!(error instanceof ApiRequestError) || error.code !== 409) throw error
        const latest = (await api.scene(scene.id)).data
        const instruction = latest.metadata?.previous_scene_last_frame_prompt_instruction
        const rebased = typeof instruction === 'string'
          ? rebaseLastFrameContinuity(draft.basePrompt, draft.prompt, latest.prompt, instruction) : null
        if (!rebased || typeof instruction !== 'string') throw error
        Object.assign(draft, rebased)
        const tailReferences = readReferenceMedia(latest.metadata?.video_reference_media)
          .filter(reference => instruction.includes(videoReferenceMentionSyntax(reference)))
        draft.referenceMedia = [...tailReferences, ...draft.referenceMedia.filter(reference =>
          !tailReferences.some(tail => tail.type === reference.type && (tail.mention_url || tail.url) === (reference.mention_url || reference.url)))]
        currentScene = latest
        updated = (await persist()).data
      }
      draft.basePrompt = updated.prompt ?? null
      manualSaveSceneIds.delete(scene.id)
      scenes.value = scenes.value.map(item => item.id === updated.id ? updated : item)
      if (showNotice) notice.success(tr('分镜已保存'))
      return true
    } catch (error) {
      notice.error(tr('自动保存失败：{p0}', { p0: (error as Error).message }))
      return false
    }
  })
  sceneSaveQueues.set(scene.id, queued)
  const saved = await queued
  if (sceneSaveQueues.get(scene.id) === queued) sceneSaveQueues.delete(scene.id)
  return saved
}

function guardReleaseRefresh(event: Event) {
  if (promptOptimizations.value.size || sceneSaveQueues.size || sceneAutoSaveTimers.size || manualSaveSceneIds.size || scenes.value.some(scene => {
    const draft = sceneDrafts.value[scene.id]
    return draft && JSON.stringify(draft) !== JSON.stringify(makeSceneDraft(scene))
  })) event.preventDefault()
}
onMounted(() => window.addEventListener('studio-before-refresh', guardReleaseRefresh))
onBeforeUnmount(() => window.removeEventListener('studio-before-refresh', guardReleaseRefresh))

async function flushPendingSceneSaves() {
  const activeIds = new Set(scenes.value.map(scene => scene.id))
  for (const id of [...manualSaveSceneIds]) {
    if (!activeIds.has(id)) manualSaveSceneIds.delete(id)
  }
  const pendingScenes = [...new Set([...sceneAutoSaveTimers.keys(), ...manualSaveSceneIds])]
    .map(sceneId => scenes.value.find(scene => scene.id === sceneId))
    .filter((scene): scene is Scene => Boolean(scene))
  for (const timer of sceneAutoSaveTimers.values()) clearTimeout(timer)
  sceneAutoSaveTimers.clear()
  const saved = await Promise.all([...sceneSaveQueues.values(), ...pendingScenes.map(scene => saveScene(scene))])
  return saved.every(Boolean)
}

async function insertSceneAfter(scene: Scene) {
  if (!scene || !activeChapter.value) return
  try {
    const created = (await api.insertSceneAfter(scene.id)).data
    const insertIndex = scenes.value.findIndex(item => item.id === scene.id) + 1
    scenes.value = [
      ...scenes.value.slice(0, insertIndex),
      created,
      ...scenes.value.slice(insertIndex).map(item => ({ ...item, sequence: item.sequence + 1 })),
    ]
    videos.value[created.id] = []
    sceneDrafts.value[created.id] = makeSceneDraft(created)
    await nextTick()
    setupSceneTracking()
    selectScene(created)
    notice.success(tr('已在分镜 {p0} 下方添加新分镜', { p0: scene.sequence }))
  } catch (error) {
    notice.error((error as Error).message)
  }
}

async function duplicateScene(scene: Scene) {
  if (!scene || !activeChapter.value) return
  const draft = draftFor(scene)
  try {
    const created = (await api.createScene({
      chapter_id: activeChapter.value.id,
      sequence: Math.max(0, ...scenes.value.map(item => item.sequence)) + 1,
      description: draft.description,
      prompt: draft.prompt,
      duration: sceneDuration(scene),
      asset_ids: draft.selectedAssetIds,
      metadata: {
        ...(scene.metadata || {}),
        asset_variant_ids: draft.selectedVariantIds,
        video_generation_mode: draft.videoGenerationMode,
        first_frame_url: draft.firstFrameUrl || undefined,
        first_frame_source: draft.firstFrameUrl ? (draft.firstFrameSource || 'manual') : undefined,
        last_frame_url: draft.lastFrameUrl || undefined,
        previous_scene_last_frame_reference: draft.previousSceneTailFrame || undefined,
        previous_scene_last_frame_prompt_instruction: draft.previousSceneTailInstruction || undefined,
        video_prompt_model: draft.promptModel,
          storyboard_sheet_excluded: draft.sheetExcluded,
          video_reference_media: draft.referenceMedia,
        video_resolution: sceneResolution(scene),
        video_aspect_ratio: sceneAspectRatio(scene),
        video_output_format: sceneOutputFormat(scene),
        return_last_frame: draft.returnLastFrame,
        auto_audio_enhancement: draft.autoAudioEnhancement,
      },
    })).data
    scenes.value.push(created)
    videos.value[created.id] = []
    sceneDrafts.value[created.id] = makeSceneDraft(created)
    await nextTick()
    setupSceneTracking()
    selectScene(created)
    notice.success(tr('分镜已复制'))
  } catch (error) {
    notice.error((error as Error).message)
  }
}

async function removeScene(scene: Scene) {
  if (!scene || !await appConfirm({
    title: tr('删除分镜 {p0}？', { p0: scene.sequence }),
    get message() { return tr('删除后无法恢复，后续分镜序号不会自动调整。') },
    get confirmLabel() { return tr('删除分镜') },
    tone: 'danger',
  })) return
  try {
    if (focusedPromptSceneId.value === scene.id) closePromptFocus()
    await api.deleteScene(scene.id)
    scenes.value = scenes.value.filter(item => item.id !== scene.id)
    delete sceneDrafts.value[scene.id]
    setSceneVideoError(scene.id)
    const next = scenes.value.find(item => item.sequence > scene.sequence) ?? scenes.value.at(-1)
    activeSceneId.value = next?.id || 0
    await nextTick()
    setupSceneTracking()
    if (next) selectScene(next)
    notice.success(tr('分镜已删除'))
  } catch (error) {
    notice.error((error as Error).message)
  }
}

async function generateVideo(
  scene: Scene,
  showNotice = true,
  settings?: SceneVideoGenerationSettings,
): Promise<boolean> {
  if (!alive || scene.chapter_id !== activeChapterId.value || !scenes.value.some(item => item.id === scene.id)) return false
  const draft = draftFor(scene)
  const selectedModel = settings?.model || selectedVideoModelConfig.value
  if (!selectedModel) {
    if (showNotice) notice.error(tr('请先在设置中启用一个视频模型'))
    return false
  }
  if (draft.promptModel && draft.promptModel !== selectedModel.model_type) {
    notice.error(tr('请恢复通用稿或选择与专项稿匹配的视频模型'))
    return false
  }
  if (submittingVideoSceneIds.value.has(scene.id)) return false
  setSceneVideoError(scene.id)
  setSceneBusy(generatingVideoSceneIds, scene.id, true)
  submittingVideoSceneIds.value.add(scene.id)
  const version = chapterLoadVersion
  let submitted = false
  try {
    ensureSceneVoiceReferencePrompt(scene)
    if (!await saveScene(scene, false, selectedModel)) return false
    if (!alive || version !== chapterLoadVersion) return false
    let result = (await api.generateVideo(scene.id, selectedModel.config_id, {
      generation_mode: draft.videoGenerationMode,
      first_frame_url: draft.firstFrameUrl || undefined,
      last_frame_url: draft.lastFrameUrl || undefined,
      duration: sceneDuration(scene, selectedModel),
      resolution: settings?.resolution || sceneResolution(scene, selectedModel),
      aspect_ratio: settings?.aspectRatio || sceneAspectRatio(scene, selectedModel),
      output_format: settings?.outputFormat || sceneOutputFormat(scene, selectedModel),
      generate_audio: selectedModel.capabilities.default_generate_audio,
      return_last_frame: settings?.returnLastFrame ?? draft.returnLastFrame,
      auto_enhancement: currentAutoEnhancement(settings?.autoEnhancement === undefined ? draft.autoEnhancement : settings.autoEnhancement, enhancementModels.value),
      auto_audio_enhancement: settings?.autoAudioEnhancement === undefined ? draft.autoAudioEnhancement : settings.autoAudioEnhancement,
      reference_media: draft.videoGenerationMode === 'reference'
        ? referencedVideoMedia(referencePrompt(draft), draft.referenceMedia)
        : [],
    })).data
    submitted = true
    if (!alive || version !== chapterLoadVersion) return false
    submittingVideoSceneIds.value.delete(scene.id)
    videos.value[scene.id] = [result, ...(videos.value[scene.id] || []).filter(item => item.id !== result.id)]
    scenes.value = scenes.value.map(item => item.id === scene.id
      ? { ...item, metadata: { ...(item.metadata || {}), current_video_id: result.id } } : item)
    if (isVideoGenerationActive(result)) {
      const finished = await pollVideo(scene.id, result.id, false)
      if (!finished) return false
      result = finished
    }
    if (!alive || version !== chapterLoadVersion) return false
    const completed = result.status === TaskStatusEnum.COMPLETED
    const autoSetting = settings?.autoEnhancement === undefined ? draft.autoEnhancement : settings.autoEnhancement
    const autoStage = (result.metadata?.auto_enhancement as { stage?: string } | undefined)?.stage
    const enhancementCompleted = !autoSetting || autoStage === 'completed' || autoStage === 'skipped'
    const continuityCompleted = !(settings?.returnLastFrame ?? draft.returnLastFrame)
      || hasLastFrameContinuity(result, settings?.continuityTargetSceneId)
    if (completed) {
      setSceneVideoError(scene.id, continuityCompleted ? '' : tr('视频已生成，但尾帧衔接未完成，后续分镜已停止'))
      syncInjectedLastFrame(result)
    } else {
      setSceneVideoError(scene.id, sceneVideoError(scenes.value.find(item => item.id === scene.id) || scene))
    }
    if (showNotice) {
      if (completed && !continuityCompleted) notice.error(tr('视频已生成，但尾帧衔接未完成，后续分镜已停止'))
      else if (completed && isVideoGenerationActive(result)) notice.success(tr('视频已生成，正在后台高清化'))
      else if (completed && !enhancementCompleted) notice.info(tr('视频已生成，但自动高清化未完成，原视频已保留'))
      else completed
        ? notice.success(tr('分镜视频生成完成'))
        : notice.error(tr('视频生成失败，详情已显示在预览区'))
    }
    return completed && continuityCompleted
  } catch (error) {
    if (!alive || version !== chapterLoadVersion) return false
    const message = error instanceof Error ? error.message : tr('视频生成失败')
    setSceneVideoError(scene.id, message)
    if (showNotice) notice.error(tr('视频生成失败，详情已显示在预览区'))
    return false
  } finally {
    if (!submitted) submittingVideoSceneIds.value.delete(scene.id)
    if (alive && version === chapterLoadVersion) {
      if (!(videos.value[scene.id] || []).some(isVideoGenerationActive)) setSceneBusy(generatingVideoSceneIds, scene.id, false)
    }
  }
}

async function refreshVideoHistory(scene: Scene) {
  if (refreshingVideoHistorySceneIds.value.has(scene.id)) return
  const version = chapterLoadVersion
  setSceneBusy(refreshingVideoHistorySceneIds, scene.id, true)
  try {
    const records = videos.value[scene.id] || []
    const pendingRecords = records.filter(isVideoGenerationActive)
    if (pendingRecords.length) {
      await Promise.allSettled(pendingRecords.map(record => api.queryVideo(record.id)))
    }
    const [history, current] = await Promise.all([api.videoGenerationHistory(scene.id), api.scene(scene.id)])
    if (!alive || version !== chapterLoadVersion) return
    videos.value[scene.id] = history.data
    scenes.value = scenes.value.map(item => item.id === scene.id ? { ...item, metadata: current.data.metadata } : item)
    setSceneVideoError(scene.id)
    delete videoSyncErrors.value[scene.id]
    resumeVideoPolling()
  } catch (error) {
    if (!alive || version !== chapterLoadVersion) return
    notice.error(tr('刷新生成记录失败：{p0}', { p0: (error as Error).message }))
  } finally {
    if (alive && version === chapterLoadVersion) setSceneBusy(refreshingVideoHistorySceneIds, scene.id, false)
  }
}

async function selectVideoHistoryRecord(scene: Scene, record: VideoResult) {
  if (record.status !== TaskStatusEnum.COMPLETED || !record.url || record.id === currentVideoId(scene)) return
  try {
    await api.selectCurrentVideo(record.id)
    scene.metadata = { ...(scene.metadata || {}), current_video_id: record.id }
    setSceneVideoError(scene.id)
    notice.success(tr('已切换为该次视频生成结果'))
  } catch (error) {
    notice.error((error as Error).message)
  }
}

function removeVideoHistoryRecord(scene: Scene, record: VideoResult) {
  videoPolls.get(record.id)?.controller.abort()
  videos.value[scene.id] = (videos.value[scene.id] || []).filter(item => item.id !== record.id)
  void refreshVideoHistory(scene)
}

function syncInjectedLastFrame(result: VideoResult) {
  const metadata = result.metadata
  if (!metadata || typeof metadata !== 'object') return
  const targetSceneId = Number(metadata.last_frame_injected_scene_id)
  if (!Number.isInteger(targetSceneId) || targetSceneId < 1) return
  const rawReference = readReferenceMedia([metadata.last_frame_reference])[0]
  const promptInstruction = typeof metadata.last_frame_prompt_instruction === 'string'
    ? metadata.last_frame_prompt_instruction
    : ''
  const targetScene = scenes.value.find(item => item.id === targetSceneId)
  if (!rawReference || !targetScene) return
  const reference: VideoReferenceMedia = {
    ...rawReference,
    source: rawReference.source || 'previous_scene_last_frame',
    source_scene_id: rawReference.source_scene_id ?? result.scene_id,
    source_video_id: rawReference.source_video_id ?? result.id,
  }
  const draft = draftFor(targetScene)
  const transitioned = transitionTailFrameBetweenModes({
    targetMode: draft.videoGenerationMode,
    prompt: draft.prompt,
    firstFrameUrl: draft.firstFrameUrl,
    firstFrameSource: draft.firstFrameSource,
    referenceMedia: draft.referenceMedia,
    previousSceneTailFrame: draft.previousSceneTailFrame,
    livePreviousSceneTailFrame: reference,
    promptInstruction,
    language: scenePromptLanguage(targetScene),
  })
  draft.prompt = transitioned.prompt
  draft.firstFrameUrl = transitioned.firstFrameUrl
  draft.firstFrameSource = transitioned.firstFrameSource
  draft.referenceMedia = transitioned.referenceMedia
  draft.previousSceneTailFrame = transitioned.previousSceneTailFrame
  draft.previousSceneTailInstruction = transitioned.previousSceneTailInstruction
  if (draft.videoGenerationMode === 'keyframes') {
    draft.basePrompt = stripLastFrameContinuityInstruction(draft.basePrompt || '')
    targetScene.prompt = stripLastFrameContinuityInstruction(targetScene.prompt || '')
  } else if (transitioned.previousSceneTailInstruction) {
    draft.basePrompt = injectLastFrameContinuityInstruction(draft.basePrompt || '', transitioned.previousSceneTailInstruction)
    targetScene.prompt = injectLastFrameContinuityInstruction(targetScene.prompt || '', transitioned.previousSceneTailInstruction)
  }
  targetScene.metadata = {
    ...(targetScene.metadata || {}),
    video_generation_mode: draft.videoGenerationMode,
    first_frame_url: draft.firstFrameUrl || undefined,
    first_frame_source: draft.firstFrameUrl ? (draft.firstFrameSource || 'manual') : undefined,
    previous_scene_last_frame_reference: draft.previousSceneTailFrame || undefined,
    previous_scene_last_frame_prompt_instruction: draft.previousSceneTailInstruction || undefined,
    video_prompt_model: draft.promptModel,
    storyboard_sheet_excluded: draft.sheetExcluded,
    video_reference_media: draft.referenceMedia,
  }
}

function batchVideoBaseDisabledReason(scene: Scene) {
  const draft = draftFor(scene)
  const video = selectedVideoFor(scene)
  if (video?.status === TaskStatusEnum.COMPLETED) return tr('已完成')
  if (!draft.prompt.trim()) return tr('提示词不完整')
  if (draft.videoGenerationMode === 'keyframes' && (!draft.firstFrameUrl || !draft.lastFrameUrl)) return tr('请先补全首尾帧')
  return ''
}

function batchVideoDisabledReason(
  scene: Scene,
  model: VideoGenerationModel | null,
  settings?: Pick<BatchVideoGenerationRequest, 'resolution' | 'aspectRatio'>,
) {
  const baseReason = batchVideoBaseDisabledReason(scene)
  if (baseReason) return baseReason
  const draft = draftFor(scene)
  if (!model) return tr('未配置视频模型')
  if (!model.capabilities.generation_modes.includes(draft.videoGenerationMode)) return tr('所选模型不支持该生成方式')
  if (settings && !model.capabilities.resolutions.includes(settings.resolution)) return tr('所选模型不支持该分辨率')
  const ratios = model.capabilities.aspect_ratios_by_mode[draft.videoGenerationMode] || model.capabilities.aspect_ratios
  if (settings && !ratios.includes(settings.aspectRatio)) return tr('所选模型不支持该画面比例')
  if (referenceLimitError(scene, model)) return referenceLimitError(scene, model)
  return ''
}

function openBatchVideoDialog() {
  batchParametersOnly.value = false
  if (!videoModels.value.length || batchGeneratingVideos.value) {
    if (!videoModels.value.length) notice.error(tr('请先在设置中启用一个视频模型'))
    return
  }
  if (!batchVideoSceneOptions.value.some(scene => !scene.disabled)) {
    notice.info(tr('当前没有需要批量生成的视频'))
    return
  }
  batchVideoDialogOpen.value = true
}

function openVideoDefaults() { batchParametersOnly.value = true; batchVideoDialogOpen.value = true }

async function applyVideoDefaults(settings: VideoDefaults, remember: boolean) {
  if (savingVideoDefaults.value || !activeChapterId.value) return
  const version = chapterLoadVersion, chapterId = activeChapterId.value
  savingVideoDefaults.value = true
  try {
    // Drain existing autosaves before atomically merging parameters; prompts remain untouched.
    for (const scene of scenes.value.filter(item => sceneSavePending(item.id))) {
      if (!await saveScene(scene)) throw new Error(tr('请先保存或检查未保存的分镜修改'))
    }
    await Promise.all([...sceneSaveQueues.values()])
    const response = await api.applyVideoDefaults(projectId.value, chapterId, settings, remember)
    if (!alive || version !== chapterLoadVersion) return
    for (const scene of scenes.value) {
      const draft = draftFor(scene)
      draft.videoResolution = settings.resolution; draft.videoAspectRatio = settings.aspect_ratio
      if (settings.output_format) draft.videoOutputFormat = settings.output_format
      draft.returnLastFrame = settings.return_last_frame; draft.autoEnhancement = settings.auto_enhancement
      draft.autoAudioEnhancement = settings.auto_audio_enhancement ?? null
      scene.metadata = { ...(scene.metadata || {}), video_model_config_id: settings.model_config_id,
        video_resolution: settings.resolution, video_aspect_ratio: settings.aspect_ratio,
        ...(settings.output_format ? { video_output_format: settings.output_format } : {}),
        return_last_frame: settings.return_last_frame, auto_enhancement: settings.auto_enhancement,
        auto_audio_enhancement: settings.auto_audio_enhancement ?? null }
    }
    selectedVideoModel.value = String(settings.model_config_id)
    if (remember && project.value) project.value = { ...project.value, video_model_config_id: settings.model_config_id, video_generation_defaults: settings }
    batchVideoDialogOpen.value = false
    notice.success(tr('已更新本章 {p0} 个分镜的生成参数', { p0: response.data.scene_count }))
  } catch (error) { notice.error((error as Error).message) }
  finally { savingVideoDefaults.value = false }
}

async function monitorVideoBatch(taskId: string) {
  batchMonitor?.abort()
  const controller = new AbortController()
  batchMonitor = controller
  batchGeneratingVideos.value = true
  const chapterId = activeChapterId.value
  try {
    const result = await pollUntilTerminal(async signal => {
      const task = (await api.task(taskId, signal)).data
      const bootstrap = (await api.workbenchBootstrap(projectId.value, chapterId, signal)).data
      if (controller.signal.aborted || !alive || chapterId !== activeChapterId.value) throw new DOMException('View changed', 'AbortError')
      for (const scene of scenes.value) {
        const records = bootstrap.videos[scene.id] || []
        videos.value[scene.id] = records
        const completed = records.find(video => video.status === TaskStatusEnum.COMPLETED)
        if (completed) syncInjectedLastFrame(completed)
      }
      resumeVideoPolling()
      return task
    }, { signal: controller.signal, intervalMs: 3000, terminalStatuses: terminalTaskStatuses,
      requestTimeoutMs: 45_000, retryOnError: retryableStatusError })
    if (result.status === TaskStatusEnum.COMPLETED && Number(result.response_data?.failed_count) > 0) {
      notice.error(tr('批量生成完成：成功 {p0} 条，失败 {p1} 条', {
        p0: Number(result.response_data?.completed_count || 0), p1: Number(result.response_data?.failed_count),
      }))
    } else if (result.status === TaskStatusEnum.COMPLETED) notice.success(tr('批量生成完成'))
    else notice.error(result.error_message || tr('连续生成已停止，后续分镜未提交'))
  } catch (error) {
    if (!isAbortError(error)) notice.error((error as Error).message)
  } finally {
    if (batchMonitor === controller) {
      batchMonitor = null
      batchGeneratingVideos.value = false
    }
  }
}

async function batchGenerateVideos(request: BatchVideoGenerationRequest) {
  const model = videoModels.value.find(item => item.config_id === request.modelConfigId) || null
  if (!model || batchGeneratingVideos.value) return
  const selectedIdSet = new Set(request.sceneIds)
  const targets = scenes.value
    .filter(scene => selectedIdSet.has(scene.id))
    .sort((left, right) => left.sequence - right.sequence)
  if (!targets.length) {
    notice.info(tr('所选分镜当前无法生成视频'))
    return
  }

  if (targets.some(scene => draftFor(scene).promptModel && draftFor(scene).promptModel !== model.model_type)) {
    notice.error(tr('请恢复通用稿或选择与专项稿匹配的视频模型'))
    return
  }
  batchVideoDialogOpen.value = false
  batchGeneratingVideos.value = true
  for (const scene of targets) {
    const draft = draftFor(scene)
    draft.videoResolution = request.resolution
    draft.videoAspectRatio = request.aspectRatio
    if (request.outputFormat) draft.videoOutputFormat = request.outputFormat
    draft.returnLastFrame = request.returnLastFrame
    draft.autoEnhancement = request.autoEnhancement || null
    draft.autoAudioEnhancement = request.autoAudioEnhancement || null
  }
  const chapterId = activeChapterId.value
  try {
    for (const scene of targets) {
      const blocked = batchVideoDisabledReason(scene, model, request)
      if (blocked) throw new Error(blocked)
      ensureSceneVoiceReferencePrompt(scene)
      if (!await saveScene(scene, false, model)) return
    }
    const requests = targets.map(scene => {
      const draft = draftFor(scene)
      return { scene_id: scene.id, model_config_id: model.config_id,
        generation_mode: draft.videoGenerationMode, first_frame_url: draft.firstFrameUrl || undefined,
        last_frame_url: draft.lastFrameUrl || undefined, duration: sceneDuration(scene, model),
        resolution: request.resolution, aspect_ratio: request.aspectRatio,
        output_format: request.outputFormat || sceneOutputFormat(scene, model),
        generate_audio: model.capabilities.default_generate_audio,
        return_last_frame: request.returnLastFrame,
        auto_enhancement: request.autoEnhancement || null,
        auto_audio_enhancement: request.autoAudioEnhancement || null,
        reference_media: draft.videoGenerationMode === 'reference' ? referencedVideoMedia(referencePrompt(draft), draft.referenceMedia) : [] }
    })
    const task = (await api.generateVideoBatch(requests)).data
    if (alive && chapterId === activeChapterId.value) {
      notice.info(tr('任务已提交，正在等待模型执行。'))
      void monitorVideoBatch(task.id)
    }
  } catch (error) {
    notice.error((error as Error).message)
  } finally {
    if (chapterId === activeChapterId.value && !batchMonitor) batchGeneratingVideos.value = false
  }
}

async function selectWorkspaceView(view: 'workflow' | 'storyboard') {
  if (workspaceView.value === view) return
  if (view === 'workflow') await flushPendingSceneSaves()
  const query = { ...route.query }
  if (view === 'workflow') query.view = 'workflow'
  else delete query.view
  await router.replace({ query })
}

async function renameCanvas(name: string) {
  if (!activeChapter.value || savingCanvasIdentity.value) return
  savingCanvasIdentity.value = true
  try {
    const updated = (await api.updateChapter(activeChapter.value.id, { name })).data
    activeChapter.value = updated
    chapters.value = chapters.value.map(chapter => chapter.id === updated.id ? updated : chapter)
    notice.success(tr('画布名称已保存'))
  } catch (error) {
    notice.error(error instanceof Error ? error.message : tr('画布名称保存失败'))
  } finally {
    savingCanvasIdentity.value = false
  }
}

function openChapterDetails() {
  if (activeChapter.value) chapterDetailOpen.value = true
}

async function saveChapterDetails(value: { name: string; content: string; screenplay?: string }) {
  if (!activeChapter.value || savingChapterDetails.value || regeneratingChapterScreenplay.value) return
  savingChapterDetails.value = true
  try {
    const patch = {
      name: value.name,
      content: value.content,
      ...(value.screenplay !== undefined ? { screenplay: value.screenplay } : {}),
    }
    const updated = (await api.updateChapter(activeChapter.value.id, patch)).data
    activeChapter.value = updated
    chapters.value = chapters.value.map(chapter => chapter.id === updated.id ? updated : chapter)
    chapterDetailOpen.value = false
    notice.success(tr('章节详情已保存'))
  } catch (error) {
    notice.error(error instanceof Error ? error.message : tr('章节详情保存失败'))
  } finally {
    savingChapterDetails.value = false
  }
}

async function regenerateChapterScreenplayFromDrawer(value: { name: string; content: string }) {
  const target = activeChapter.value
  if (!target || savingChapterDetails.value || regeneratingChapterScreenplay.value || !value.content.trim()) return
  const previousScreenplay = target.screenplay
  if (previousScreenplay && !await appConfirm({
    title: tr('重新生成本集剧本'),
    message: tr('将根据本集原文重新改编，成功后替换当前导演剧本。'),
    confirmLabel: tr('重新生成'),
  })) return

  regeneratingChapterScreenplay.value = true
  try {
    const models = (await skillsApi.models()).data
    const chosenModel = models.find(item => item.is_default) ?? models[0]
    if (!chosenModel) {
      throw new Error(tr('暂无可用的剧本改编模型，请先在设置中启用支持 JSON Schema 严格输出的文本模型'))
    }
    let current = target
    if (value.name !== stripChapterOrdinal(target.name) || value.content !== (target.content || '').trim()) {
      current = (await api.updateChapter(target.id, { name: value.name, content: value.content })).data
      activeChapter.value = current
      chapters.value = chapters.value.map(chapter => chapter.id === current.id ? current : chapter)
    }
    const taskId = (await api.generateScreenplay(current.id, current.screenplay || undefined, chosenModel.id)).data.id
    const task = await pollUntilTerminal<AiTask>(async signal => (await api.task(taskId, signal)).data, {
      signal: chapterScreenplayAbort.signal,
      intervalMs: 1200,
      terminalStatuses: new Set([TaskStatusEnum.COMPLETED, TaskStatusEnum.FAILED, TaskStatusEnum.CANCELLED]),
    })
    if (task.status !== TaskStatusEnum.COMPLETED) {
      throw new Error(task.error_message || tr('剧本生成未完成'))
    }
    const refreshed = (await api.chapter(current.id)).data
    activeChapter.value = refreshed
    chapters.value = chapters.value.map(chapter => chapter.id === refreshed.id ? refreshed : chapter)
    notice.success(tr('导演剧本已重新生成'))
  } catch (error) {
    notice.error(error instanceof Error ? error.message : tr('剧本生成未完成'))
  } finally {
    regeneratingChapterScreenplay.value = false
  }
}

onMounted(load)
onMounted(() => {
  window.addEventListener('focus', reconnectPromptBatch)
  window.addEventListener('online', reconnectPromptBatch)
  window.addEventListener('focus', syncVisibleVideoTasks)
  document.addEventListener('visibilitychange', syncVisibleVideoTasks)
  window.addEventListener('pointerdown', closeAssetActionsFromOutside)
  window.addEventListener('keydown', closeAssetActionsFromEscape)
})
onBeforeUnmount(() => {
  cancelPromptOptimizations()
  chapterScreenplayAbort.abort()
  batchMonitor?.abort()
  blockingMapsController?.abort()
  void flushPendingSceneSaves()
  alive = false
  stopVideoPolling()
  window.removeEventListener('focus', reconnectPromptBatch)
  window.removeEventListener('online', reconnectPromptBatch)
  window.removeEventListener('focus', syncVisibleVideoTasks)
  document.removeEventListener('visibilitychange', syncVisibleVideoTasks)
  chapterToolbarObserver?.disconnect()
  sceneScrollContainer?.removeEventListener('scroll', handleSceneScroll)
  if (sceneScrollFrame) cancelAnimationFrame(sceneScrollFrame)
  if (sceneScrollUnlockTimer) clearTimeout(sceneScrollUnlockTimer)
  window.removeEventListener('pointerdown', closeAssetActionsFromOutside)
  window.removeEventListener('keydown', closeAssetActionsFromEscape)
})
</script>

<template>
  <main class="storyboard-page" :class="{ 'is-workflow-view': workspaceView === 'workflow' }">
    <ShortDramaWorkspaceShell
      ref="workspaceShell"
      :project-id="projectId"
      :project-name="project?.name || tr('短剧项目')"
      :aspect-ratio="project?.aspectRatio || '9:16'"
      :resolution="project?.resolution || '720p'"
      :style-name="project?.style || tr('写实通用')"
      active-phase="storyboard"
      :show-script-phase="project?.workflowKind !== 'remake'"
      :chapters="chapters"
      :active-chapter-id="activeChapterId"
      :video-enabled="videoPageEnabled"
      :show-episode-rail="workspaceView === 'storyboard'"
      :show-project-meta="workspaceView === 'storyboard'"
      :immersive="workspaceView === 'workflow'"
      :agent-targets="assistantTargets"
      :assistant-busy="generatingChapterIds.size > 0 || waitingAnalysis || promptOptimizations.size > 0 || submittingBlockingMaps || submittingSheets"
      :assistant-status="(generatingStoryboard || generatingChapterIds.size > 0) ? tr('正在生成分镜…') : waitingAnalysis ? tr('项目分析尚未完成') : promptOptimizations.size > 0 ? tr('正在优化提示词…') : submittingBlockingMaps ? tr('定位图生成中') : submittingSheets ? tr('正在生成故事版…') : ''"
      @select-chapter="selectChapter"
      @prompts-changed="refreshAgentChanges"
    >
      <template v-if="workspaceView === 'workflow' && activeChapter" #project-name>
        <WorkbenchCanvasIdentity :name="stripChapterOrdinal(activeChapter.name) || tr('未命名')" :chapter-number="activeChapter.number" :saving="savingCanvasIdentity" @rename="renameCanvas" />
      </template>
      <template #header-end>
        <nav class="workspace-view-switch" :aria-label="tr('工作区视图切换')">
          <AppButton variant="ghost" size="sm" :active="workspaceView === 'workflow'" :aria-pressed="workspaceView === 'workflow'" @click="selectWorkspaceView('workflow')"><Workflow :size="14" />{{ tr('工作流') }}</AppButton>
          <AppButton variant="ghost" size="sm" :active="workspaceView === 'storyboard'" :aria-pressed="workspaceView === 'storyboard'" @click="selectWorkspaceView('storyboard')"><PanelsTopLeft :size="14" />{{ tr('故事板') }}</AppButton>
        </nav>
      </template>

      <div class="storyboard-shell">

      <section class="storyboard-main" :class="{ 'is-workflow-view': workspaceView === 'workflow' }">
        <ShortDramaSceneStatusRail
          v-if="workspaceView === 'storyboard'"
          :items="sceneStatusItems"
          :active-scene-id="activeSceneId"
          :style="{ '--short-drama-scene-status-offset': `${chapterToolbarHeight}px` }"
          @select="selectSceneById"
        />
        <header v-if="workspaceView === 'storyboard'" class="chapter-toolbar">
          <button type="button" class="chapter-summary" :disabled="!activeChapter" :aria-label="tr('查看并编辑当前章节详情')" @click="openChapterDetails">
            <span class="is-agent">AGENT STORYBOARD</span>
            <h1>{{ activeChapter ? episodeDisplayLabel(activeChapter) : tr('分镜制作') }}</h1>
            <p>{{ (activeChapter?.screenplay || activeChapter?.content)?.slice(0, 120) }}</p>
            <small>{{ tr('点击查看详情') }}</small>
          </button>
          <div class="chapter-actions">
            <AppButton variant="secondary" size="sm" @click="openVideoDefaults">{{ tr('批量参数') }}</AppButton>
            <AppButton class="batch-skills-optimize" variant="secondary" size="sm" :loading="batchPromptProgress?.running"
              :disabled="loading || generatingStoryboard || waitingAnalysis || !selectedVideoModelConfig || !pendingModelPrompts.length || Boolean(promptOptimizations.size)"
              @click="optimizeChapterPrompts"><WandSparkles v-if="!batchPromptProgress?.running" :size="15" aria-hidden="true" />{{ tr('一键 Skills 优化') }}</AppButton>
            <AppButton v-if="isAgent && scenes.length" variant="secondary" size="sm" :active="regenerateSetupOpen" :loading="generatingStoryboard || waitingAnalysis" @click="toggleRegenerateSetup"><Sparkles v-if="!generatingStoryboard" :size="15" />{{ generatingStoryboard ? tr('Agent 生成中') : canReconnectStoryboard ? tr('重新连接') : tr('重新生成分镜') }}</AppButton>
            <AppButton v-if="scenes.length" variant="secondary" size="sm" :aria-label="tr('补齐本集空间定位图')" :disabled="loading || generatingStoryboard || waitingAnalysis" :loading="submittingBlockingMaps" @click="fillChapterBlockingMaps"><Compass v-if="!submittingBlockingMaps" :size="15" aria-hidden="true" />{{ submittingBlockingMaps ? tr('定位图生成中') : tr('补齐本集定位图') }}</AppButton>
            <ImageModelSelect v-if="isAgent && scenes.length && project?.storyboard_enabled" v-model="sheetModelId" :label="tr('线稿生图模型')" :empty-label="tr('选择故事版生图模型')" :disabled="updatingSheetOptions || generatingStoryboard || waitingAnalysis || submittingSheets" />
            <AppButton v-if="isAgent && scenes.length && project?.storyboard_enabled" variant="secondary" size="sm" :disabled="!sheetModelId || generatingStoryboard || waitingAnalysis || updatingSheetOptions" :loading="submittingSheets" @click="fillChapterSheets">{{ tr('补齐本集故事版') }}</AppButton>
            <AppButton variant="secondary" size="sm" type="button" :disabled="loading || generatingStoryboard || waitingAnalysis" :loading="creatingManualScene" @click="createManualScene()"><Plus v-if="!creatingManualScene" :size="15" aria-hidden="true" />{{ creatingManualScene ? tr('创建中') : tr('创建分镜') }}</AppButton>
            <AppButton variant="primary" size="sm" :loading="batchGeneratingVideos" @click="openBatchVideoDialog"><Clapperboard v-if="!batchGeneratingVideos" :size="15" />{{ batchGeneratingVideos ? tr('批量生成中') : tr('批量生视频') }}</AppButton>
          </div>
        </header>
        <div v-if="batchPromptProgress" class="batch-skills-progress">
          <progress v-if="batchPromptProgress.running" :value="batchPromptProgress.finished" :max="batchPromptProgress.total" :aria-label="tr('Skills 优化进度')" />
          <span>{{ batchPromptProgress.error || (batchPromptProgress.running ? tr('Skills 优化进度：{p0}/{p1} 镜', { p0: batchPromptProgress.finished, p1: batchPromptProgress.total }) : tr('Skills 优化完成：成功 {p0} 镜，失败 {p1} 镜', { p0: batchPromptProgress.finished - batchPromptProgress.failed, p1: batchPromptProgress.failed })) }}</span>
          <span v-if="batchPromptProgress.failed">{{ tr('未完成的镜头可再次一键优化') }}</span>
        </div>

        <div v-if="loading || generatingStoryboard || waitingAnalysis" class="storyboard-state"><LoaderCircle class="storyboard-state__spinner" :size="28" /><strong>{{ generatingStoryboard ? tr('Agent 正在生成第 {p0} 集的全部分镜', { p0: activeChapter?.number || '-' }) : waitingAnalysis ? tr('项目分析尚未完成') : tr('正在读取第 {p0} 集分镜', { p0: activeChapter?.number || '-' }) }}</strong><p>{{ generatingStoryboard ? tr('仅处理当前选中的这一集，不会自动生成其他集。') : waitingAnalysis ? tr('AI 正在理解书稿并生成封面，完成后将自动生成本集分镜，请稍候…') : tr('正在准备本集章节、资产和视频信息。') }}</p></div>
        <div v-else-if="generationError && !scenes.length && canReconnectStoryboard" class="storyboard-state is-error"><Clapperboard :size="28" /><strong>{{ tr('生成进度暂时断开') }}</strong><p>{{ generationError }}</p><div class="stage-actions"><AppButton variant="primary" size="sm" @click="retryStoryboard()">{{ tr('重新连接') }}</AppButton></div></div>
        <StoryboardGeneratePanel
          v-else-if="!scenes.length || regenerateSetupOpen"
          :project-id="projectId"
          :chapter="activeChapter"
          :video-models="videoModels"
          :initial-skill-id="storyboardSkillId"
          :initial-assistant-model-id="stageModelId"
          :initial-video-model-id="selectedVideoModel"
          :initial-shot-duration-max="shotDurationMax"
          :initial-auto-optimize="autoOptimizeVideoPrompts"
          :initial-blocking-maps="generateBlockingMaps"
          :initial-storyboard-enabled="Boolean(project?.storyboard_enabled)"
          :initial-sheet-model-id="sheetModelId"
          :replace-existing="scenes.length > 0"
          :existing-scene-count="scenes.length"
          :error-message="!scenes.length ? generationError : ''"
          :submitting="generatingStoryboard || waitingAnalysis || updatingSheetOptions"
          @cancel="regenerateSetupOpen = false"
          @inspect-chapter="openChapterDetails()"
          @return-script="returnToScript"
          @confirm="confirmStoryboardGenerate"
        />
        <div v-else-if="workspaceView === 'workflow'" class="workflow-canvas-shell">
          <CreativeCanvas assistant :key="`workflow-${activeChapterId}`" :novel-id="projectId" :chapter-id="activeChapterId" :aspect-ratio="project?.aspectRatio || '9:16'" :resolution="project?.resolution || '720p'" />
        </div>
        <div v-else class="shot-editor-list">
          <article v-for="scene in scenes" :id="`scene-${scene.id}`" :key="scene.id" class="shot-editor" :class="{ 'is-active': activeSceneId === scene.id }" :data-scene-id="scene.id">
            <header class="shot-editor-header">
              <div class="shot-editor-heading">
                <GripVertical class="drag-mark" :size="16" /><strong>{{ tr('分镜') }} {{ scene.sequence }}</strong>
                <nav :aria-label="tr('视频生成方式')">
                  <AppButton variant="soft" size="sm" :active="draftFor(scene).videoGenerationMode === 'reference'" :aria-pressed="draftFor(scene).videoGenerationMode === 'reference'" @click="setVideoGenerationMode(scene, 'reference')"><span class="mode-dot" />{{ tr('全能参考生视频') }}</AppButton>
                  <AppButton variant="soft" size="sm" :active="draftFor(scene).videoGenerationMode === 'keyframes'" :aria-pressed="draftFor(scene).videoGenerationMode === 'keyframes'" @click="setVideoGenerationMode(scene, 'keyframes')"><span class="mode-dot" />{{ tr('首尾帧生视频') }}</AppButton>
                </nav>
              </div>
              <div>
                <AppButton variant="soft" size="sm" :aria-label="tr('用助手修改分镜 {p0}', { p0: scene.sequence })" @click="workspaceShell?.editWithAssistant([{ target: { kind: 'scene', id: scene.id }, label: tr('分镜 {p0} · {p1}', { p0: scene.sequence, p1: scene.description || '未命名' }) }])"><Bot :size="14" />{{ tr('用助手修改') }}</AppButton>
                <AppButton variant="ghost" size="sm" icon-only :aria-label="tr('在分镜 {p0} 下方添加分镜', { p0: scene.sequence })" :title="tr('在下方添加分镜')" @click="insertSceneAfter(scene)"><Plus :size="15" /></AppButton>
                <AppButton variant="ghost" size="sm" icon-only :aria-label="tr('复制分镜')" :title="tr('复制分镜')" @click="duplicateScene(scene)"><Copy :size="15" /></AppButton>
                <AppButton variant="danger" size="sm" icon-only :aria-label="tr('删除分镜')" :title="tr('删除分镜')" @click="removeScene(scene)"><Trash2 :size="15" /></AppButton>
              </div>
            </header>

            <div class="shot-editor-grid">
              <aside class="shot-info-panel">
                <h2>{{ tr('分镜信息') }}</h2>
                <label><span>{{ tr('分镜描述') }}</span><textarea :value="draftFor(scene).description" rows="5" :placeholder="tr('请输入分镜描述')" @input="updateSceneText(scene, 'description', $event)" /></label>
                <section v-for="group in assetGroups" :key="group.type" class="shot-assets">
                  <header><span><component :is="group.icon" :size="15" />{{ group.label }}</span><span><small>{{ selectedAssetsFor(scene, group).length }}/{{ group.items.reduce((sum, asset) => sum + 1 + (asset.variants?.length || 0), 0) }}</small><AppButton :id="`asset-picker-trigger-${assetPickerKey(scene, group.type)}`" variant="ghost" size="sm" icon-only :aria-label="tr('选择{p0}及衍生状态', { p0: group.label })" @click="toggleAssetPicker(scene, group.type)"><Plus :size="15" /></AppButton></span></header>
                  <div v-if="selectedAssetsFor(scene, group).length" class="selected-assets">
                    <StoryboardAssetCard v-for="asset in selectedAssetsFor(scene, group)" :key="assetActionKey(scene, asset)"
                      :asset-id="asset.id" :label="selectedAssetLabel(scene, asset)" :icon="group.icon"
                      :thumbnail="selectedAssetThumbnail(scene, asset)" :original="selectedAssetImage(scene, asset)"
                      :highlighted="highlightedReferenceKey === `asset:${scene.id}:${asset.id}`"
                      :anchor-id="assetRowPickerAnchorId(scene, asset)"
                      :replacing="openAssetPickerKey === assetPickerKey(scene, group.type) && assetPickerAnchorId(scene, group.type) === assetRowPickerAnchorId(scene, asset)"
                      :menu-open="openAssetActionKey === assetActionKey(scene, asset)"
                      :voice-label="group.type === AssetTypeEnum.PERSON ? selectedAssetVoiceLabel(scene, asset) : undefined"
                      :voice-open="assetVoicePickerTarget?.sceneId === scene.id && assetVoicePickerTarget?.assetId === asset.id && assetVoicePickerTarget?.variantId === asset.sceneVariantId"
                      :saving-voice="savingAssetVoiceKey === assetVoicePickerKey(scene, asset)" :voice-disabled="Boolean(savingAssetVoiceKey)"
                      @preview="openAssetPreview(scene, asset)" @replace="toggleAssetReplacementPicker(scene, group.type, asset)"
                      @voice="openAssetVoicePicker(scene, asset)" @menu="toggleAssetActionMenu(scene, asset)"
                      @edit="editSceneAsset(asset)" @remove="removeAssetFromScene(scene, asset)"
                    />
                  </div>
                  <p v-else>{{ tr('暂未选择') }}{{ group.label.replace('分镜', '').replace('出镜', '') }}</p>
                  <SceneAssetVariantPicker
                    :open="openAssetPickerKey === assetPickerKey(scene, group.type)"
                    :anchor-id="assetPickerAnchorId(scene, group.type)"
                    :label="group.label"
                    :assets="group.items"
                    :chapter-number="activeChapter?.number"
                    :selected-asset-ids="draftFor(scene).selectedAssetIds"
                    :selected-variant-ids="resolvedSelectedVariantIdsFor(scene)"
                    :initial-asset-id="assetPickerFocusIds[assetPickerKey(scene, group.type)] || 0"
                    :selection-mode="assetPickerReplaceAssetIds[assetPickerKey(scene, group.type)] ? 'replace' : 'add'"
                    :placement="assetPickerReplaceAssetIds[assetPickerKey(scene, group.type)] ? 'below' : 'auto'"
                    @close="closeAssetPicker(assetPickerKey(scene, group.type))"
                    @select="handleAssetPickerSelection(scene, group.type, $event)"
                  />
                </section>
              </aside>

              <section class="prompt-panel" :class="{ 'has-keyframes': draftFor(scene).videoGenerationMode === 'keyframes' }">
                <header>
                  <div><span><strong>{{ tr('分镜视频生成') }}</strong><small>{{ tr('组合角色、场景和动作，生成连续镜头') }}</small></span></div>
                  <div class="prompt-header-actions">
                    <SceneBlockingMapAction
                      :scene="scene"
                      :assistant-model-config-id="stageModelId ? Number(stageModelId) : undefined"
                      :disabled="generatingStoryboard || waitingAnalysis || submittingBlockingMaps"
                      :before-generate="() => flushSceneBeforeAuxGenerate(scene)"
                      @updated="replaceBlockingScene"
                    />
                    <StoryboardSheetCard v-if="project?.storyboard_enabled || scene.metadata?.storyboard_sheet" :scene="scene"
                      :enabled="project?.storyboard_enabled ?? false" :can-use="draftFor(scene).sheetExcluded"
                      :before-generate="() => flushSceneBeforeAuxGenerate(scene)"
                      @updated="replaceSheetScene" @use="useSavedSheet(scene)" />
                  <AppButton
                    variant="ghost"
                    size="sm"
                    icon-only
                    class="prompt-focus-trigger"
                    :aria-label="tr('放大编辑分镜 {p0} 提示词', { p0: scene.sequence })"
                    :title="tr('专注编辑')"
                    @click="openPromptFocus(scene)"
                  ><Maximize2 :size="16" /></AppButton>
                  </div>
                </header>
                <div v-if="draftFor(scene).videoGenerationMode === 'keyframes'" class="keyframe-inputs">
                  <label :class="{ 'has-image': draftFor(scene).firstFrameUrl }"><input type="file" accept="image/png,image/jpeg,image/webp" @change="uploadFrame(scene, 'first', $event)" /><img v-if="draftFor(scene).firstFrameUrl" :src="mediaUrl(draftFor(scene).firstFrameUrl)" :alt="tr('首帧')" /><span v-else><LoaderCircle v-if="uploadingFrameKey === `${scene.id}:first`" :size="18" /><Upload v-else :size="18" /><strong>{{ tr('上传首帧') }}</strong><small>{{ tr('视频开始画面') }}</small></span><i>{{ draftFor(scene).firstFrameUrl && draftFor(scene).firstFrameSource === 'previous_scene_last_frame' ? tr('首帧 · 上镜尾帧') : tr('首帧') }}</i><button v-if="draftFor(scene).firstFrameUrl" type="button" class="keyframe-clear-btn" :aria-label="tr('清除首帧')" :title="tr('清除首帧')" @click.prevent.stop="clearFrame(scene, 'first')">×</button></label>
                  <span>→</span>
                  <label :class="{ 'has-image': draftFor(scene).lastFrameUrl }"><input type="file" accept="image/png,image/jpeg,image/webp" @change="uploadFrame(scene, 'last', $event)" /><img v-if="draftFor(scene).lastFrameUrl" :src="mediaUrl(draftFor(scene).lastFrameUrl)" :alt="tr('尾帧')" /><span v-else><LoaderCircle v-if="uploadingFrameKey === `${scene.id}:last`" :size="18" /><Upload v-else :size="18" /><strong>{{ tr('上传尾帧') }}</strong><small>{{ tr('视频结束画面') }}</small></span><i>{{ tr('尾帧') }}</i><button v-if="draftFor(scene).lastFrameUrl" type="button" class="keyframe-clear-btn" :aria-label="tr('清除尾帧')" :title="tr('清除尾帧')" @click.prevent.stop="clearFrame(scene, 'last')">×</button></label>
                </div>
                <p v-if="draftFor(scene).videoGenerationMode === 'keyframes' && selectedVideoModelConfig && !selectedVideoModelConfig.capabilities.generation_modes.includes('keyframes')" class="keyframe-unsupported-note" role="status">{{ tr('当前所选视频模型不支持首尾帧模式，请切换支持首尾帧的模型后生成') }}</p>
                <SceneReferenceMediaBar
                  :scene-id="scene.id"
                  :model="selectedVideoModelConfig"
                  :media="draftFor(scene).referenceMedia"
                  :scene="scene"
                  sequential-labels
                  :asset-image-count="selectedAssetReferenceImageCount(scene)"
                  :assets-use-descriptions="videoInputImageReferences(scene, Infinity).length > videoInputImageReferences(scene).length"
                  :audio-durations="sceneAudioDurations(scene)"
                  :audio-offset="sceneVoiceReferenceMappings(scene).length"
                  :highlighted-media-index="highlightedMediaIndex(scene)"
                  :disabled="draftFor(scene).videoGenerationMode === 'keyframes'"
                  :uploading="uploadingReferenceSceneIds.has(scene.id)"
                  @upload="uploadReferenceMedia(scene, $event)"
                  @choose-library="addLibraryReferences(scene, $event)"
                  @remove="removeReferenceMedia(scene, $event)"
                />
                <ScenePromptEditor
                  :model-value="draftFor(scene).prompt"
                  :options="promptMentionOptions(scene)"
                  :scene="scene"
                  embedded
                  @update:model-value="updateScenePrompt(scene, $event)"
                />
                <footer>
                  <div>
                    <AppSelect v-model="selectedVideoModelInput" class="video-model-select" density="compact" :ariaLabel="tr('视频模型')" :options="videoModelOptions" :style="{ width: `${videoModelSelectWidth}px`, minWidth: `${videoModelSelectWidth}px` }" />
                    <SceneVideoParameterPicker
                      :model="selectedVideoModelConfig"
                      :mode="draftFor(scene).videoGenerationMode"
                      :duration="sceneDuration(scene)"
                      :resolution="sceneResolution(scene)"
                      :aspect-ratio="sceneAspectRatio(scene)"
                      :output-format="sceneOutputFormat(scene)"
                      :return-last-frame="draftFor(scene).returnLastFrame"
                      :auto-enhancement="draftFor(scene).autoEnhancement"
                      :enhancement-models="enhancementModels"
                      :auto-audio-enhancement="draftFor(scene).autoAudioEnhancement"
                      :audio-enhancement-models="audioEnhancementModels"
                      @update:duration="updateSceneDraft(scene, 'duration', $event)"
                      @update:resolution="updateSceneDraft(scene, 'videoResolution', $event)"
                      @update:aspect-ratio="updateSceneDraft(scene, 'videoAspectRatio', $event)"
                      @update:output-format="updateSceneDraft(scene, 'videoOutputFormat', $event)"
                      @update:return-last-frame="updateSceneDraft(scene, 'returnLastFrame', $event)"
                      @update:auto-enhancement="updateSceneDraft(scene, 'autoEnhancement', $event)"
                      @update:auto-audio-enhancement="updateSceneDraft(scene, 'autoAudioEnhancement', $event)"
                    />
                  </div>
                  <div class="prompt-actions">
                    <AppButton v-if="!sceneAutoSaveEnabled && manualSaveSceneIds.has(scene.id)" class="prompt-manual-save" variant="soft" size="md" :aria-label="tr('保存分镜修改')" @click="saveScene(scene, true)">{{ tr('保存') }}</AppButton>
                    <span v-if="draftFor(scene).autoEnhancement || draftFor(scene).autoAudioEnhancement?.enabled" class="scene-video-cost">{{ sceneEnhancementEstimate(scene) }}</span>
                    <AppButton class="prompt-version-toggle" variant="soft" size="md"
                      :aria-pressed="Boolean(draftFor(scene).promptModel)" :loading="promptOptimizations.has(scene.id)"
                      :disabled="draftFor(scene).promptModel ? !draftFor(scene).generic : !selectedVideoModelConfig || !draftFor(scene).prompt.trim()"
                      @click="toggleModelPrompt(scene)">
                      <WandSparkles v-if="!promptOptimizations.has(scene.id)" :size="15" aria-hidden="true" />
                      {{ promptOptimizations.has(scene.id) ? tr('优化中') : draftFor(scene).promptModel ? tr('使用通用 Prompt') : reusableModelPrompt(scene) ? tr('使用优化稿') : tr('模型 Skills 优化') }}
                    </AppButton>
                    <AppButton variant="primary" size="md" :aria-label="tr('生成视频')" :disabled="promptOptimizations.has(scene.id) || !canGenerateSceneVideo(scene)" :loading="submittingVideoSceneIds.has(scene.id)" @click="generateVideo(scene)"><Sparkles v-if="!submittingVideoSceneIds.has(scene.id)" :size="14" />{{ submittingVideoSceneIds.has(scene.id) ? tr('提交中') : tr('生成') }}<BillingPriceTag v-if="!submittingVideoSceneIds.has(scene.id)" :cost="sceneVideoEstimate(scene)" :pricing="selectedVideoModelConfig?.pricing" /></AppButton>
                  </div>
                </footer>
              </section>

              <aside class="preview-panel">
                <header>
                  <strong>{{ tr('视频预览') }}</strong>
                  <div class="preview-header-actions">
                    <SaveVideoToLibrary v-if="selectedVideoFor(scene)?.url" :source="{ source: 'video', source_id: selectedVideoFor(scene)!.id, name: tr('分镜 {p0} 视频', { p0: scene.sequence }) }" />
                    <VideoLastFrameButton v-if="selectedVideoFor(scene)" :key="selectedVideoFor(scene)!.id" :video="selectedVideoFor(scene)!" @extracted="updateVideoSnapshot" />
                    <VideoAudioEnhanceButton
                      v-if="selectedVideoFor(scene)"
                      :video="selectedVideoFor(scene)!"
                      :scene-sequence="scene.sequence"
                      @submitted="updateVideoSnapshot($event); void pollVideo(scene.id, $event.id)"
                      @applied="refreshVideoHistory(scene)"
                    />
                    <VideoEnhanceButton v-if="selectedVideoFor(scene)" :video="selectedVideoFor(scene)!" :scene-sequence="scene.sequence" @applied="refreshVideoHistory(scene)" />
                    <AppButton variant="ghost" icon-only size="xs" :aria-label="tr('刷新视频状态')" :disabled="refreshingVideoHistorySceneIds.has(scene.id)" @click="refreshVideoHistory(scene)"><RefreshCw :size="14" /></AppButton>
                  </div>
                </header>
                <div class="preview-stage">
                  <VideoGenerationErrorState
                    v-if="sceneVideoError(scene)"
                    :error="sceneVideoError(scene)"
                    :recovery-expired="selectedVideoFor(scene)?.metadata?.recovery_expired === true"
                    :busy="generatingVideoSceneIds.has(scene.id)"
                    :reference="problemImageReference(scene)"
                    :video="selectedVideoFor(scene)"
                    :models="videoModels"
                    @retry="generateVideo(scene)"
                    @locate-reference="locateProblemImageReference(scene, $event)"
                  />
                  <DeferredVideoPlayer
                    v-else-if="selectedVideoFor(scene)?.url"
                    :src="selectedVideoFor(scene)?.url"
                    :poster="videoCoverUrl(selectedVideoFor(scene)!)"
                    :title="tr('分镜 {p0} 视频预览', { p0: scene.sequence })"
                  />
                  <VideoGenerationProgress v-else-if="videoSyncErrors[scene.id]?.stopped || generatingVideoSceneIds.has(scene.id) || (selectedVideoFor(scene) && !terminalTaskStatuses.has(selectedVideoFor(scene)!.status))" :video="selectedVideoFor(scene)" :models="videoModels" :sync-delayed="videoSyncErrors[scene.id]?.stopped" :retrying="refreshingVideoHistorySceneIds.has(scene.id)" @retry="refreshVideoHistory(scene)" />
                  <div v-else class="preview-empty"><MonitorPlay :size="32" /><strong>{{ tr('等待生成视频') }}</strong><span>{{ tr('完善提示词后点击“生成视频”') }}</span></div>
                </div>
                <p v-if="videoSyncErrors[scene.id]" class="video-sync-note" role="status">{{ videoSyncErrors[scene.id].message }}</p>
                <p v-if="autoEnhancementLabel(selectedVideoFor(scene))" class="video-sync-note" role="status">{{ autoEnhancementLabel(selectedVideoFor(scene)) }}</p>
                <SceneVideoGenerationHistory
                  :records="videos[scene.id] || []"
                  :current-id="currentVideoId(scene)"
                  :busy="refreshingVideoHistorySceneIds.has(scene.id)"
                  :can-delete="canDeleteVideos"
                  @refresh="refreshVideoHistory(scene)"
                  @select="selectVideoHistoryRecord(scene, $event)"
                  @deleted="removeVideoHistoryRecord(scene, $event)"
                  @retry="generateVideo(scene)"
                />
              </aside>
            </div>
          </article>
        </div>
      </section>
      <ChapterDetailDrawer
        :open="chapterDetailOpen"
        :chapter-number="activeChapter?.number || 0"
        :title="activeChapter ? stripChapterOrdinal(activeChapter.name) : ''"
        :content="activeChapter?.content || ''"
        :screenplay="activeChapter?.screenplay ?? ''"
        :can-regenerate-screenplay="true"
        :saving="savingChapterDetails"
        :regenerating="regeneratingChapterScreenplay"
        @close="chapterDetailOpen = false"
        @save="saveChapterDetails"
        @regenerate="regenerateChapterScreenplayFromDrawer"
      />
      </div>
    </ShortDramaWorkspaceShell>
    <ShortDramaBatchVideoDialog
      :open="batchVideoDialogOpen"
      :scenes="batchVideoSceneOptions"
      :models="videoModels"
      :parameters-only="batchParametersOnly"
      :saving="savingVideoDefaults"
      :auto-save="sceneAutoSaveEnabled"
      @update:auto-save="updateSceneAutoSave"
      :enhancement-models="enhancementModels"
      :audio-enhancement-models="audioEnhancementModels"
      :initial-output-format="project?.video_generation_defaults?.output_format || undefined"
      :initial-auto-audio-enhancement="project?.video_generation_defaults?.auto_audio_enhancement"
      :initial-return-last-frame="project?.video_generation_defaults?.return_last_frame"
      :initial-auto-enhancement="project?.video_generation_defaults?.auto_enhancement"
      :initial-model-config-id="selectedVideoModelConfig?.config_id"
      :initial-resolution="project?.video_generation_defaults?.resolution || (selectedVideoModelConfig ? modelResolution(selectedVideoModelConfig) : project?.resolution)"
      :initial-aspect-ratio="project?.video_generation_defaults?.aspect_ratio || (selectedVideoModelConfig ? modelAspectRatio(selectedVideoModelConfig, 'reference') : project?.aspectRatio)"
      @close="batchVideoDialogOpen = false"
      @generate="batchGenerateVideos"
      @apply-defaults="applyVideoDefaults"
    />
    <AssetCreateDialog
      :preview-assets="assets"
      :open="Boolean(editingAsset)"
      :kind="editingAssetKind(editingAsset)"
      :novel-id="projectId"
      :asset="editingAsset"
      :chapter-id="activeChapter?.id"
      :chapter-number="activeChapter?.number"
      :episode-numbers="chapters.map(item => item.number)"
      @close="closeAssetEditor"
      @saved="saveEditedAsset"
    />
    <AudioReferencePicker
      :open="Boolean(assetVoicePickerTarget)"
      :selected-id="selectedAssetVoiceReferenceId"
      :novel-id="projectId"
      :default-name="selectedAssetVoiceDefaultName"
      :default-gender="selectedAssetVoiceDefaultGender"
      :initial-chapter-id="activeChapter?.id ?? null"
      :initial-scene-id="assetVoicePickerTarget?.sceneId ?? null"
      @close="closeAssetVoicePicker"
      @choose="selectAssetVoiceReference"
    />
    <ScenePromptFocusDialog
      :open="Boolean(focusedPromptScene)"
      :scene-sequence="focusedPromptScene?.sequence || 0"
      :model-value="focusedPromptValue"
      :options="focusedPromptOptions"
      :scene="focusedPromptScene || undefined"
      @close="closePromptFocus"
      @update:model-value="updateFocusedPrompt"
    />
    <ImageLightbox v-if="assetPreview" open :src="assetPreview.current.src" :alt="assetPreview.current.alt"
      :images="assetPreview.images" @close="assetPreview = null" />
  </main>
</template>

<style scoped>
.stage-actions { display: flex; align-items: center; justify-content: center; flex-wrap: wrap; gap: 8px; max-inline-size: 100%; }
.storyboard-skill-picker { width: auto; max-inline-size: 100%; text-align: start; }
.prompt-panel > header .prompt-header-actions { display:flex; flex:0 0 auto; align-items:center; gap:6px; }
.model-optimized-prompt { min-width: 0; color: var(--app-text); }
.model-optimized-prompt summary { padding: 8px 0; cursor: pointer; font-size: 13px; }
.model-optimized-prompt summary:focus-visible { outline: 2px solid var(--app-accent); outline-offset: 2px; }
.model-optimized-prompt p { max-height: 260px; overflow: auto; white-space: pre-wrap; overflow-wrap: anywhere; padding: 12px; border: 1px solid var(--app-border); border-radius: 8px; background: var(--app-surface-muted); color: var(--app-text-secondary); font-size: 12px; line-height: 1.65; }

.video-sync-note { margin:8px 12px; color:var(--app-text-secondary); font-size:12px; line-height:1.5; overflow-wrap:anywhere; }
.storyboard-page { min-width: 0; min-height: 100%; overflow-x: clip; color: #303442; background: #f7f8fb; }
.storyboard-page.is-workflow-view { height: 100vh; overflow: hidden; }
.storyboard-shell { min-height: calc(100vh - 72px); }
.storyboard-page.is-workflow-view .storyboard-shell { height: 100vh; min-height: 0; }
.storyboard-main { --storyboard-right-gutter: 2px; min-width: 0; padding: 16px var(--storyboard-right-gutter) 42px 16px; }
.storyboard-main.is-workflow-view { display: flex; flex-direction: column; height: 100%; padding: 0; }
.storyboard-main.is-workflow-view > .batch-skills-progress { flex: none; margin: 62px 16px 8px; }
.batch-skills-progress { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; margin-block: 8px 16px; color: var(--app-text-secondary); font-size: 13px; }
.batch-skills-progress progress { width: 120px; height: 8px; accent-color: var(--app-accent); }
.chapter-toolbar { position: sticky; top: var(--short-drama-header-height,72px); z-index: 19; display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 2fr); min-width: 0; align-items: center; gap: 24px; margin: -16px calc(-1 * var(--storyboard-right-gutter)) 2px -16px; padding: 5px; background: var(--app-surface-muted, #f7f8fb); color: var(--app-text, #303442); }
.chapter-summary { position: relative; display: block; min-width: 0; width: 100%; padding: 4px 30px 4px 5px; overflow: hidden; border: 0; border-radius: 10px; outline: 0; color: inherit; background: transparent; font: inherit; text-align: left; cursor: pointer; transition: background-color .16s ease,box-shadow .16s ease; }
.chapter-summary:hover { background: color-mix(in srgb,var(--app-surface) 72%,transparent); box-shadow: inset 0 0 0 1px var(--app-border); }
.chapter-summary:focus-visible { outline: 3px solid rgb(91 92 246 / 18%); outline-offset: 1px; }
.chapter-summary:disabled { cursor: default; }
.chapter-summary > span { color: #8c91a0; font-size: 8px; font-weight: 750; letter-spacing: .15em; }
.chapter-summary > span.is-agent { color: #6163ef; }
.chapter-summary > small { position: absolute; top: 9px; right: 8px; color: #7379ef; font-size: 8px; font-weight: 650; opacity: 0; transform: translateX(4px); transition: opacity .16s ease,transform .16s ease; }
.chapter-summary:hover > small,.chapter-summary:focus-visible > small { opacity: 1; transform: translateX(0); }
.chapter-toolbar h1 { margin: 5px 0 6px; font-size: 19px; color: var(--app-text, #303442); }
.chapter-toolbar p { max-width: 760px; margin: 0; overflow: hidden; color: var(--app-text-muted, #898f9e); font-size: 10px; line-height: 1.6; text-overflow: ellipsis; white-space: nowrap; }
.chapter-actions { display: flex; flex-wrap: wrap; min-width: 0; align-items: center; justify-content: flex-end; gap: 8px; }
.video-model-select { max-width: min(420px, 48vw); }
.video-model-select :deep(.app-select__value) { overflow: visible; text-overflow: clip; }
.workspace-view-switch { grid-column: 3; display: flex; justify-self: end; align-items: center; gap: 3px; padding: 3px; border-radius: 11px; background: #f1f2f7; box-shadow: inset 0 0 0 1px #e5e7ef; }
.workspace-view-switch button { min-height: 32px; gap: 6px; padding-inline: 11px; border-radius: 8px; color: #777d8d; background: transparent; box-shadow: none; font-size: 11px; }
.workspace-view-switch button:hover { color: #575d6d; background: rgb(255 255 255 / 68%); }
.workspace-view-switch button.is-active { color: #5759eb; background: #fff; box-shadow: 0 3px 10px rgb(47 50 80 / 9%); }
.workspace-view-switch button:focus-visible { outline: 2px solid rgb(91 92 246 / 22%); outline-offset: 1px; }
.storyboard-page.is-workflow-view .workspace-view-switch { grid-column: 2; pointer-events: auto; background: var(--app-surface); box-shadow: inset 0 0 0 1px var(--app-border-strong); }
.storyboard-page.is-workflow-view .workspace-view-switch button { color: var(--app-text-secondary); }
.storyboard-page.is-workflow-view .workspace-view-switch button:hover { color: var(--app-text); background: var(--app-surface-hover); }
.storyboard-page.is-workflow-view .workspace-view-switch button.is-active { color: var(--app-accent); background: var(--app-accent-soft); box-shadow: none; }
.storyboard-page.is-workflow-view .workspace-view-switch button:focus-visible { outline-color: var(--app-accent); }
.workflow-canvas-shell { width: 100%; flex: 1 1 0; min-height: 0; overflow: hidden; background: var(--app-canvas); }
.storyboard-state { display: grid; min-height: calc(100vh - 210px); place-items: center; align-content: center; gap: 8px; color: #686ef1; text-align: center; }
.storyboard-state__spinner { animation: spin 1s linear infinite; }
.storyboard-state strong { color: #454a59; font-size: 14px; }
.storyboard-state p { max-width: 460px; margin: 0; color: #9297a6; font-size: 11px; }
.storyboard-state.is-error svg { color: #bf6470; animation: none; }
.storyboard-state > button, .storyboard-state > .stage-actions { margin-top: 8px; }
.shot-editor-list { display: grid; gap: 12px; }
.shot-editor { overflow: hidden; scroll-margin-top: calc(var(--short-drama-header-height,72px) + 116px); border-radius: 16px; background: #fff; box-shadow: inset 0 0 0 1px #e9ebf2; }
.shot-editor.is-active { box-shadow: inset 0 0 0 1px #dfe1f5; }
.shot-editor-header { flex-wrap: wrap; display: flex; min-height: 48px; align-items: center; justify-content: space-between; padding: 0 12px; background: #fbfbfd; }
.shot-editor-header > div { display: flex; align-items: center; gap: 7px; }
.shot-editor-heading > nav { display: flex; flex-wrap: wrap; align-items: center; gap: 2px; margin-left: 8px; padding: 3px; border-radius: 9px; background: #f1f2f7; }
.shot-editor-heading > nav button { min-height: 28px; padding-inline: 9px; color: #747a89; background: transparent; box-shadow: none; font-size: 9px; }
.shot-editor-heading > nav button.is-active { color: #5658ea; background: #fff; box-shadow: 0 2px 8px rgb(46 49 70 / 7%); }
.mode-dot { width: 11px; height: 11px; border: 1px solid #d9dce6; border-radius: 50%; background: #fff; }
.shot-editor-heading > nav button.is-active .mode-dot { border: 3px solid #6264ef; }
.shot-editor-header strong { font-size: 12px; }
.shot-editor-header small { padding: 3px 5px; border-radius: 5px; color: #7476df; background: #efefff; font-size: 8px; }
.drag-mark { color: #9ba0ae; font-size: 17px; }
.shot-editor-grid { display: grid; min-height: 630px; grid-template-columns: minmax(220px,0.95fr) minmax(320px,1.9fr) minmax(335px,1.15fr); gap: 12px; padding: 12px; background: #f8f9fc; }
.shot-info-panel,.prompt-panel,.preview-panel { min-width: 0; border-radius: 12px; background: #fff; box-shadow: inset 0 0 0 1px #e7e9f0; }
.shot-info-panel { display: grid; align-content: start; gap: 16px; padding: 16px; overflow-y: auto; scrollbar-width: none; }
.shot-info-panel::-webkit-scrollbar { display: none; }
.shot-info-panel h2,.prompt-panel strong,.preview-panel strong { margin: 0; font-size: 13px; }
.shot-info-panel label { display: grid; gap: 7px; color: #686e7d; font-size: 10px; }
.shot-info-panel textarea,.prompt-panel textarea { width: 100%; border: 0; outline: 0; color: #3e4351; background: #f7f8fb; font: inherit; resize: none; }
.shot-info-panel textarea { padding: 11px; border-radius: 9px; font-size: 11px; line-height: 1.65; box-shadow: inset 0 0 0 1px #e1e4ec; }
.shot-info-panel textarea:focus,.prompt-panel textarea:focus { box-shadow: inset 0 0 0 2px rgb(91 92 246 / 14%); }
.shot-assets { display: grid; gap: 8px; }
.shot-assets > header { display: flex; align-items: center; justify-content: space-between; color: var(--app-text-secondary); font-size: 11px; font-weight: 650; }
.shot-assets > header > span { display: inline-flex; align-items: center; gap: 6px; }
.shot-assets > header > span:last-child { display: flex; align-items: center; gap: 2px; }
.shot-assets > header small { color: var(--app-text-muted); font-weight: 400; }
.shot-assets > header button { width: 26px; min-height: 26px; padding: 0; }
.selected-assets { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(100%, 5.5rem), 1fr)); gap: 12px 8px; }
.shot-assets > p { display: grid; min-height: 52px; margin: 0; place-items: center; border-radius: 9px; color: #a1a6b3; background: #f7f8fb; font-size: 9px; }
.asset-picker { display: grid; max-height: 180px; gap: 4px; overflow-y: auto; padding: 6px; border-radius: 10px; background: #f7f8fb; }
.asset-picker button { width: 100%; justify-content: flex-start; color: #646a79; }
.asset-picker button > span:nth-child(2) { min-width: 0; flex: 1; overflow: hidden; text-align: left; text-overflow: ellipsis; white-space: nowrap; }
.asset-picker-thumb { display: grid; width: 26px; height: 26px; overflow: hidden; place-items: center; border-radius: 6px; background: #e8eaf0; }
.asset-picker-thumb img { width: 100%; height: 100%; object-fit: cover; }
.prompt-panel { display: grid; grid-template-rows: auto auto minmax(0,1fr) auto; overflow: hidden; border: 1px solid var(--app-border); background: var(--app-surface); box-shadow: 0 8px 24px rgb(25 30 46 / 3%); transition: border-color .18s ease,box-shadow .18s ease; }
.prompt-panel:focus-within { border-color: color-mix(in srgb,var(--app-accent) 52%,var(--app-border)); box-shadow: 0 0 0 3px color-mix(in srgb,var(--app-accent) 8%,transparent),0 10px 28px rgb(25 30 46 / 4%); }
.prompt-panel.has-keyframes { grid-template-rows: auto auto auto minmax(0,1fr) auto; }
.prompt-panel.has-keyframes:has(.keyframe-unsupported-note) { grid-template-rows: auto auto auto auto minmax(0,1fr) auto; }
.prompt-panel > header { display: flex; flex-wrap: wrap; min-height: 62px; align-items: center; justify-content: space-between; gap: 8px 12px; padding: 10px 16px; }
.prompt-panel > header > div { display: flex; min-width: 0; align-items: center; gap: 10px; color: var(--app-text); }
.prompt-panel > header > div:first-child { flex: 1 1 180px; min-width: 150px; }
.prompt-panel > header > .prompt-header-actions { flex: 1 1 auto; flex-wrap: wrap; justify-content: flex-end; gap: 6px; max-width: 100%; }
.prompt-panel > header span { display: grid; min-width: 0; gap: 3px; }
.prompt-panel > header > div:first-child small { color: var(--app-text-muted); font-size: 9px; font-weight: 400; }
.prompt-focus-trigger { color: var(--app-text-muted); background: var(--app-surface-muted); box-shadow: inset 0 0 0 1px var(--app-border); }
.prompt-focus-trigger:hover:not(:disabled) { color: var(--app-accent); background: var(--app-accent-soft); box-shadow: inset 0 0 0 1px color-mix(in srgb,var(--app-accent) 24%,var(--app-border)); }
.keyframe-inputs { display: grid; grid-template-columns: minmax(0,1fr) auto minmax(0,1fr); align-items: center; gap: 10px; padding: 0 16px 14px; }
.keyframe-inputs > span { color: #a0a5b2; font-size: 16px; }
.keyframe-inputs label { position: relative; display: grid; min-height: 112px; overflow: hidden; place-items: center; border-radius: 12px; color: #858b9a; background: #f7f8fb; box-shadow: inset 0 0 0 1px #e8eaf1; cursor: pointer; }
.keyframe-inputs label:hover { color: #5d5fee; background: #f4f4ff; box-shadow: inset 0 0 0 1px #cdcffa; }
.keyframe-inputs input { position: absolute; width: 1px; height: 1px; opacity: 0; }
.keyframe-inputs img { width: 100%; height: 112px; object-fit: cover; }
.keyframe-inputs label > span { display: grid; place-items: center; gap: 4px; }
.keyframe-inputs label > span svg { margin-bottom: 2px; }
.keyframe-inputs label > span strong { color: currentColor; font-size: 11px; }
.keyframe-inputs label > span small { color: #a1a6b3; font-size: 9px; }
.keyframe-inputs label > i { position: absolute; top: 8px; left: 8px; padding: 4px 7px; border-radius: 7px; color: #5e60e9; background: rgb(255 255 255 / 92%); box-shadow: 0 3px 10px rgb(37 40 58 / 8%); font-size: 9px; font-style: normal; font-weight: 700; }
.keyframe-clear-btn { position: absolute; top: 8px; right: 8px; z-index: 2; display: grid; place-items: center; width: 22px; height: 22px; padding: 0; border: 1px solid var(--app-border); border-radius: 50%; background: color-mix(in srgb, var(--app-surface) 92%, transparent); color: var(--app-text-secondary); font-size: 14px; line-height: 1; cursor: pointer; transition: color .14s ease, background-color .14s ease, border-color .14s ease; }
.keyframe-clear-btn:hover { color: var(--app-accent); background: var(--app-surface); border-color: var(--app-border-strong); }
.keyframe-clear-btn:focus-visible { outline: 2px solid var(--app-accent); outline-offset: 1px; }
.keyframe-unsupported-note { margin: -4px 16px 10px; padding: 7px 10px; border: 1px solid color-mix(in srgb, #d97706 32%, var(--app-border)); border-radius: 8px; background: color-mix(in srgb, #f59e0b 10%, var(--app-surface-muted)); color: var(--app-text-secondary); font-size: 11px; line-height: 1.5; }
.prompt-panel > textarea { min-height: 420px; padding: 8px 16px 18px; background: #fff; font-size: 11px; line-height: 1.8; white-space: pre-wrap; }
.prompt-panel > footer { display: flex; flex-wrap: wrap; min-height: 58px; align-items: center; justify-content: space-between; gap: 10px; padding: 8px 14px 12px; border-top: 0; background: transparent; }
.prompt-panel > footer > div { display: flex; min-width: 0; align-items: center; gap: 6px; }
.prompt-panel > footer > .prompt-actions { margin-inline-start: auto; flex-wrap: wrap; justify-content: flex-end; overflow: visible; }
.prompt-panel > footer > div > span { display: inline-flex; min-height: 34px; align-items: center; gap: 4px; padding: 0 10px; border-radius: 9px; color: #777d8d; background: #fff; box-shadow: 0 1px 3px rgb(35 39 55 / 8%); font-size: 10px; }
.prompt-panel input { width: 23px; padding: 0; border: 0; outline: 0; color: #555b6a; background: transparent; font: inherit; text-align: right; }
.preview-panel { display: grid; grid-template-rows: minmax(46px,auto) minmax(0,1fr) auto; overflow: hidden; }
.preview-panel > header { display: flex; align-items: center; justify-content: space-between; flex-wrap: nowrap; gap: 6px; padding: 7px 11px; min-width: 0; }
.preview-panel > header > strong { flex: 0 0 auto; white-space: nowrap; }
.preview-header-actions { display: flex; align-items: center; justify-content: flex-end; flex-wrap: nowrap; gap: 4px; min-width: 0; overflow-x: auto; scrollbar-width: none; }
.preview-header-actions::-webkit-scrollbar { display: none; }
.preview-header-actions :deep(.app-button) { min-height: 27px; padding: 0 7px; gap: 3.5px; border-radius: 7px; font-size: 11px; flex: 0 0 auto; }
.preview-header-actions :deep(.app-button.is-icon-only) { width: 27px; padding: 0; }
.preview-header-actions :deep(.app-button svg) { width: 13px; height: 13px; flex-shrink: 0; }
.preview-panel > header svg { color: #9197a6; }
.preview-stage { display: grid; min-height: 520px; overflow: hidden; place-items: center; background: #292e39; }
.preview-stage :deep(.deferred-video-player),.preview-stage video { width: 100%; height: 100%; object-fit: contain; }
.preview-empty { display: grid; place-items: center; gap: 8px; color: #7f8798; text-align: center; }
.preview-empty svg { color: #8e96a8; }
.preview-empty strong { color: #c8ccd4; font-size: 12px; }
.preview-empty span { font-size: 9px; }
.preview-empty.is-running svg { color: #8587ff; animation: spin 1s linear infinite; }
@keyframes spin { to { transform: rotate(360deg); } }
@container creation-workspace (max-width: 1180px) { .shot-editor-grid { grid-template-columns: 260px minmax(380px,1fr); }.preview-panel { grid-column: 1 / -1; }.preview-stage { min-height: 420px; max-height: 560px; } }
@container creation-workspace (max-width: 820px) { .workspace-view-switch { flex: 0 0 auto; }.storyboard-page.is-workflow-view .storyboard-shell { height: 100vh; }.storyboard-main { padding: 16px 14px 36px; }.storyboard-main.is-workflow-view { height: 100%; padding: 0; }.chapter-toolbar { margin-inline: -14px; padding-inline: 14px; }.chapter-actions { padding-bottom: 4px; }.shot-editor { scroll-margin-top: calc(var(--short-drama-header-height,124px) + 180px); }.shot-editor-header { flex-wrap: wrap; gap: 6px; padding-block: 7px; }.shot-editor-header > nav { order: 3; width: 100%; }.shot-editor-grid { grid-template-columns: 1fr; }.preview-panel { grid-column: 1; }.shot-info-panel { max-height: none; }.prompt-panel > footer { align-items: stretch; flex-direction: column; }.prompt-panel > footer > div { overflow-x: auto; }.prompt-panel > footer > button { width: 100%; } }
@container creation-workspace (max-width: 520px) { .chapter-toolbar { grid-template-columns: minmax(0, 1fr); gap: 12px; }.chapter-actions { justify-content: flex-start; }.chapter-toolbar p { white-space: normal; }.shot-editor-grid { padding: 7px; }.prompt-panel > textarea { min-height: 320px; }.preview-stage { min-height: 360px; } }
@media (prefers-reduced-motion: reduce) { .storyboard-state svg,.preview-empty.is-running svg { animation-duration: 1.8s; } }
.scene-video-cost { margin-left: 6px; font-size: 10px; font-weight: 600; opacity: .85; }
</style>
