<script setup lang="ts">
import TaskSkillPicker from '@/features/creation-agent/TaskSkillPicker.vue'
import StageModelSelect from '@/components/StageModelSelect.vue'
import { tr } from '@/i18n'

import { computed, nextTick, onBeforeUnmount, onMounted, ref, shallowReactive, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  BookOpenText,
  Bot,
  Boxes,
  Check,
  Clapperboard,
  FolderPlus,
  ImagePlus,
  Layers3,
  LoaderCircle,
  Merge as MergeIcon,
  Pencil,
  Plus,
  RefreshCw,
  Search,
  Trash2,
  Upload,
  UsersRound,
  Volume2,
  X,
} from 'lucide-vue-next'
import AppBadge from '@/components/AppBadge.vue'
import AssetCreateDialog from '@/components/AssetCreateDialog.vue'
import AssetBatchGenerateDialog from '@/components/AssetBatchGenerateDialog.vue'
import ChapterAssetReuseDialog from '@/components/ChapterAssetReuseDialog.vue'
import AppButton from '@/components/AppButton.vue'
import ShortDramaWorkspaceShell from '@/components/ShortDramaWorkspaceShell.vue'
import { useCreationAgentStore } from '@/features/creation-agent/store'
import { parseGenerationError } from '@/shared/generationError'
import { dismissWorkbenchNotice, isWorkbenchNoticeDismissed } from '@/features/workbench/interaction/dismissedNotices'
import type { AgentChange } from '@/features/creation-agent/types'
import { api, sleep, statusLabel } from '@/api'
import { confirmAssetDeletion } from '@/shared/confirmCreativeDeletion'
import { appConfirmState } from '@/shared/confirmDialog'
import { notice } from '@/shared/notice'
import { fallbackImage } from '@/shared/mediaFallback'
import { readShortDramaSettings } from '@/shared/shortDramaProject'
import { AssetTypeEnum, TaskStatusEnum, type AiTask, type Asset, type AssetActiveGeneration, type Chapter } from '@/types'

type AssetTab = 'character' | 'scene' | 'prop'
type AssetScope = 'project' | 'chapter'

interface ManualProjectMeta {
  projectId?: number
  name: string
  aspectRatio: string
  resolution: string
  style: string
  workflowKind?: 'script' | 'remake'
  creationMode: 'agent' | 'manual'
}

const fallbackProject: ManualProjectMeta = {
  name: tr('新项目'),
  aspectRatio: '9:16',
  resolution: '720p',
  style: tr('写实通用'),
  creationMode: 'agent',
}

function readProjectMeta(): ManualProjectMeta {
  try {
    const stored = sessionStorage.getItem('short-drama-manual-project')
    return stored ? { ...fallbackProject, ...JSON.parse(stored), creationMode: 'agent' } : fallbackProject
  } catch {
    return fallbackProject
  }
}

const route = useRoute()
const router = useRouter()
const agentStore = useCreationAgentStore()
const assetSkillId = ref<number>()
const stageModelId = ref('')
const projectId = computed(() => Number(route.params.projectId))
const workspaceShell = ref<InstanceType<typeof ShortDramaWorkspaceShell> | null>(null)
const selectedChapterId = computed(() => Number(route.query.chapter))
const project = ref(readProjectMeta())
const chapters = ref<Chapter[]>([])
const selectedChapter = ref<Chapter | null>(null)
const assets = ref<Asset[]>([])
const activeTab = ref<AssetTab>('character')
const assetScope = ref<AssetScope>('project')
const editingName = ref(false)
const nameDraft = ref('')
const loading = ref(true)
const showAssetDialog = ref(false)
const showChapterAssetPicker = ref(false)
const editingAsset = ref<Asset | null>(null)
const editingVariantId = ref<number>()
const assetDrawerMode = ref<'ai' | 'library' | 'upload'>('ai')
const assetModeTrigger = ref(0)
const assetSearchQuery = ref('')
const splitPaneDismissed = ref(false)
const SPLIT_STORAGE_KEY = 'novelvids:short-drama-assets:left-split-percent'
const DEFAULT_SPLIT_PERCENT = 60
const MIN_SPLIT_PERCENT = 26
const MAX_SPLIT_PERCENT = 74
function clampSplitPercent(value: number) {
  return Math.min(MAX_SPLIT_PERCENT, Math.max(MIN_SPLIT_PERCENT, Math.round(value * 10) / 10))
}
function readSavedSplitPercent() {
  try {
    const raw = Number(localStorage.getItem(SPLIT_STORAGE_KEY))
    return Number.isFinite(raw) && raw >= MIN_SPLIT_PERCENT && raw <= MAX_SPLIT_PERCENT
      ? clampSplitPercent(raw)
      : DEFAULT_SPLIT_PERCENT
  } catch {
    return DEFAULT_SPLIT_PERCENT
  }
}
function persistSplitPercent(value: number) {
  try {
    localStorage.setItem(SPLIT_STORAGE_KEY, String(clampSplitPercent(value)))
  } catch { /* ignore unavailable storage */ }
}
const splitPercent = ref(readSavedSplitPercent())
const isResizingSplit = ref(false)
const splitShellRef = ref<HTMLElement | null>(null)
const showBatchDialog = ref(false)
const batchGenerating = ref(false)
const batchSelectMode = ref(false)
const batchDeleting = ref(false)
const selectedBatchIds = ref(new Set<number>())
const lastBatchToggledId = ref<number | null>(null)
const submittingExtraction = ref(false)
const extractionCompleted = ref(false)
const extractionTask = ref<AiTask | null>(null)
const extractionSubmissionError = ref('')
const dismissedExtractionId = ref('')
const refreshAssetButton = ref<InstanceType<typeof AppButton> | null>(null)
const generatingAssetIds = ref(new Set<number>())
const failedAssetIds = ref(new Set<number>())
const failedAssetErrors = ref<Record<number, string>>({})
const mergingAssetIds = ref(new Set<number>())
const draggingAssetId = ref<number | null>(null)
const mergeHoverTargetId = ref<number | null>(null)
const mergeArmedTargetId = ref<number | null>(null)
const mergeProgressKey = ref(0)
let pageAlive = true
let extractionPollVersion = 0
let workspaceRefreshVersion = 0
let refreshingWorkspace = false
let discoveringGenerations = false
let generationDiscoveryTimer: ReturnType<typeof setInterval> | undefined
const generationMonitors = shallowReactive(new Map<string, { assetId: number; targetKey: string; stage?: string | null; result: Promise<boolean> }>())
const generatingTargets = computed(() => new Set([...generationMonitors.values()].map(item => item.targetKey)))
const waitingTargets = computed(() => new Set([...generationMonitors.values()].filter(item => item.stage === 'waiting_dependencies').map(item => item.targetKey)))
const assetWaitingForReference = (assetId: number) => {
  const tasks = [...generationMonitors.values()].filter(task => task.assetId === assetId)
  return tasks.length > 0 && tasks.every(task => task.stage === 'waiting_dependencies')
}
const failedTargets = ref(new Set<string>())
let mergeHoverTimer: ReturnType<typeof setTimeout> | null = null
let suppressAssetClickUntil = 0

const terminalTaskStatuses = new Set([
  TaskStatusEnum.COMPLETED,
  TaskStatusEnum.FAILED,
  TaskStatusEnum.CANCELLED,
])

const tabs = [
  { value: 'character' as const, label: tr('角色'), icon: UsersRound, type: AssetTypeEnum.PERSON },
  { value: 'scene' as const, label: tr('场景'), icon: ImagePlus, type: AssetTypeEnum.SCENE },
  { value: 'prop' as const, label: tr('道具'), icon: Boxes, type: AssetTypeEnum.ITEM },
]

const activeTabConfig = computed(() => tabs.find(item => item.value === activeTab.value) ?? tabs[0])
const visibleAssets = computed(() => assets.value.filter(item => item.asset_type === activeTabConfig.value.type))
const filteredVisibleAssets = computed(() => {
  const query = assetSearchQuery.value.trim().toLocaleLowerCase()
  if (!query) return visibleAssets.value
  return visibleAssets.value.filter((item) => {
    const haystack = [item.canonical_name, item.description, ...(item.aliases || [])]
      .filter(Boolean)
      .join(' ')
      .toLocaleLowerCase()
    return haystack.includes(query)
  })
})
const selectableFilteredAssets = computed(() => (
  filteredVisibleAssets.value.filter(item => !mergingAssetIds.value.has(item.id))
))
const selectedBatchAssets = computed(() => (
  visibleAssets.value.filter(item => selectedBatchIds.value.has(item.id))
))
const selectedBatchCount = computed(() => selectedBatchAssets.value.length)
const allFilteredAssetsSelected = computed(() => (
  selectableFilteredAssets.value.length > 0
  && selectableFilteredAssets.value.every(item => selectedBatchIds.value.has(item.id))
))
const currentSelectedIndex = computed(() => (
  editingAsset.value
    ? filteredVisibleAssets.value.findIndex(item => item.id === editingAsset.value?.id)
    : -1
))
const canPrevAsset = computed(() => currentSelectedIndex.value > 0)
const canNextAsset = computed(() => (
  currentSelectedIndex.value >= 0 && currentSelectedIndex.value < filteredVisibleAssets.value.length - 1
))
function pendingVariantCount(asset: Asset) {
  return (asset.variants || []).filter(variant => !variant.images?.length).length
}
function assetVoiceName(asset: Asset) {
  const voice = asset.metadata && typeof asset.metadata === 'object'
    ? (asset.metadata as Record<string, unknown>).voice
    : ''
  return typeof voice === 'string' ? voice.trim() : ''
}
function setSplitPercent(nextValue: number, persist = false) {
  splitPercent.value = clampSplitPercent(nextValue)
  if (persist) persistSplitPercent(splitPercent.value)
}
function resetSplitPercent() {
  setSplitPercent(DEFAULT_SPLIT_PERCENT, true)
}
function onWindowSplitPointerMove(event: PointerEvent) {
  if (!isResizingSplit.value || !splitShellRef.value) return
  const rect = splitShellRef.value.getBoundingClientRect()
  if (rect.width <= 0) return
  setSplitPercent(((event.clientX - rect.left) / rect.width) * 100)
}
function stopSplitResize() {
  if (!isResizingSplit.value) return
  isResizingSplit.value = false
  window.removeEventListener('pointermove', onWindowSplitPointerMove)
  window.removeEventListener('pointerup', stopSplitResize)
  window.removeEventListener('pointercancel', stopSplitResize)
  persistSplitPercent(splitPercent.value)
}
function startSplitResize(event: PointerEvent) {
  if (event.button !== 0) return
  event.preventDefault()
  ;(event.currentTarget as HTMLElement | null)?.setPointerCapture?.(event.pointerId)
  isResizingSplit.value = true
  window.addEventListener('pointermove', onWindowSplitPointerMove)
  window.addEventListener('pointerup', stopSplitResize)
  window.addEventListener('pointercancel', stopSplitResize)
}
function onSplitKeydown(event: KeyboardEvent) {
  const step = event.shiftKey ? 8 : 3
  if (event.key === 'ArrowLeft') {
    event.preventDefault()
    setSplitPercent(splitPercent.value - step, true)
  } else if (event.key === 'ArrowRight') {
    event.preventDefault()
    setSplitPercent(splitPercent.value + step, true)
  } else if (event.key === 'Home') {
    event.preventDefault()
    setSplitPercent(MIN_SPLIT_PERCENT, true)
  } else if (event.key === 'End') {
    event.preventDefault()
    setSplitPercent(MAX_SPLIT_PERCENT, true)
  } else if (event.key === 'Enter' || event.key === ' ') {
    event.preventDefault()
    resetSplitPercent()
  }
}
function ensureDefaultSplitSelection() {
  if (splitPaneDismissed.value || Number(route.query.asset) > 0) return
  if (showAssetDialog.value && !editingAsset.value) return
  const list = filteredVisibleAssets.value
  if (!list.length) {
    if (showAssetDialog.value && editingAsset.value) {
      showAssetDialog.value = false
      editingAsset.value = null
      editingVariantId.value = undefined
    }
    return
  }
  if (!editingAsset.value || !list.some(item => item.id === editingAsset.value?.id)) {
    editingAsset.value = list[0]!
    editingVariantId.value = undefined
    assetDrawerMode.value = 'ai'
    showAssetDialog.value = true
  } else if (!showAssetDialog.value) {
    showAssetDialog.value = true
  }
}
function selectAdjacentAsset(delta: -1 | 1) {
  const next = filteredVisibleAssets.value[currentSelectedIndex.value + delta]
  if (next) openAssetDialog(next)
}
const completedCount = computed(() => visibleAssets.value.filter(item => item.main_image).length)
const generatingCount = computed(() => visibleAssets.value.filter(item => generatingAssetIds.value.has(item.id)).length)
const failedCount = computed(() => visibleAssets.value.filter(item => failedAssetIds.value.has(item.id)).length)
const draggingAsset = computed(() => assets.value.find(item => item.id === draggingAssetId.value) ?? null)
const mergeTargetAsset = computed(() => assets.value.find(item => item.id === mergeHoverTargetId.value) ?? null)
const mergeDataAsset = computed(() => {
  const source = draggingAsset.value
  const target = mergeTargetAsset.value
  if (!source || !target) return null
  const rank = (asset: Asset) => [
    asset.last_updated_chapter ?? -1,
    Date.parse(asset.updated_at || '') || 0,
    asset.id,
  ]
  const sourceRank = rank(source)
  const targetRank = rank(target)
  for (let index = 0; index < sourceRank.length; index++) {
    if (sourceRank[index] !== targetRank[index]) {
      return sourceRank[index] > targetRank[index] ? source : target
    }
  }
  return target
})
const mergeImageCount = computed(() => {
  const urls = new Set<string>()
  for (const asset of [draggingAsset.value, mergeTargetAsset.value]) {
    if (!asset) continue
    for (const image of [asset.main_image, asset.angle_image_1, asset.angle_image_2]) {
      if (image) urls.add(image)
    }
  }
  return urls.size
})
const extractionTaskActive = computed(() => {
  const status = extractionTask.value?.status
  return status === TaskStatusEnum.PENDING || status === TaskStatusEnum.PROCESSING || status === TaskStatusEnum.QUEUED
})
const extractionBusy = computed(() => submittingExtraction.value || extractionTaskActive.value)
const chapterHasAssets = computed(() => {
  const chapter = selectedChapter.value
  if (!chapter) return assets.value.length > 0
  return assetScope.value === 'chapter'
    ? assets.value.length > 0
    : assets.value.some(item => item.source_chapters?.includes(chapter.number))
})
const chapterExtracted = computed(() => extractionCompleted.value)
const showToolbarExtraction = computed(() => (
  project.value.creationMode === 'agent' && (chapterExtracted.value || Boolean(visibleAssets.value.length) || loading.value)
))
function hasExtractedChapter(task: AiTask | null | undefined, hasAssets: boolean) {
  if (!task) return false
  return task.status === TaskStatusEnum.COMPLETED || hasAssets
}
const extractionTaskFailed = computed(() => extractionTask.value?.status === TaskStatusEnum.FAILED
  || extractionTask.value?.status === TaskStatusEnum.CANCELLED)
const extractionStatusVisible = computed(() => {
  if (extractionTask.value?.status === TaskStatusEnum.COMPLETED) return false
  if (extractionBusy.value || extractionSubmissionError.value) return true
  const task = extractionTask.value
  return Boolean(task && extractionTaskFailed.value && task.id !== dismissedExtractionId.value
    && !isWorkbenchNoticeDismissed(`asset-extraction:${task.id}`))
})
function dismissExtractionStatus() {
  if (extractionTask.value && extractionTaskFailed.value) {
    dismissedExtractionId.value = extractionTask.value.id
    dismissWorkbenchNotice(`asset-extraction:${dismissedExtractionId.value}`)
  }
  extractionSubmissionError.value = ''
  void nextTick(() => refreshAssetButton.value?.$el.focus())
}
const extractionStatusText = computed(() => (
  extractionSubmissionError.value
    ? tr('提交失败')
    : submittingExtraction.value && !extractionTask.value
      ? tr('提交中')
    : statusLabel(extractionTask.value?.status)
))
const extractionStatusMessage = computed(() => {
  if (extractionSubmissionError.value) return extractionSubmissionError.value
  const task = extractionTask.value
  if (!task) return submittingExtraction.value ? tr('正在创建本章资产提取任务。') : ''
  if (task.status === TaskStatusEnum.PENDING) return tr('任务已提交，正在等待模型执行。')
  if (task.status === TaskStatusEnum.QUEUED) return tr('任务正在队列中等待处理。')
  if (task.status === TaskStatusEnum.PROCESSING) return tr('正在分析本章人物、场景和道具，并与项目资产增量合并。')
  if (task.status === TaskStatusEnum.CANCELLED) return tr('任务已取消，可以重新提取本章资产。')
  return extractionErrorMessage(new Error(task.error_message || tr('本章资产提取失败')))
})
const extractionStatusClass = computed(() => ({
  'is-running': extractionTaskActive.value || submittingExtraction.value,
  'is-error': Boolean(extractionSubmissionError.value)
    || extractionTaskFailed.value,
}))

async function loadProject(chapterId = selectedChapterId.value) {
  if (!Number.isFinite(projectId.value) || projectId.value <= 0) return
  loading.value = true
  try {
    const [projectResponse, chapterListResponse] = await Promise.all([
      api.novelMeta(projectId.value),
      api.chapters(projectId.value),
    ])
    if (projectResponse.data.workflow_kind === 'remake') {
      const progress = (await api.remakeProjectProgress(projectId.value)).data
      if (progress.aggregate_status !== 'completed') {
        await router.replace({ name: 'remake-progress', params: { projectId: projectId.value } })
        return
      }
    }
    chapters.value = chapterListResponse.data.items
    const targetChapter = chapters.value.find(item => item.id === chapterId) ?? chapters.value[0] ?? null
    if (targetChapter && targetChapter.id !== selectedChapterId.value) {
      await router.replace({ query: { ...route.query, chapter: String(targetChapter.id) } })
    }
    const scopedChapterId = assetScope.value === 'chapter' ? targetChapter?.id : undefined
    const [assetResponse, chapterResponse, extractionResponse] = await Promise.all([
      api.assets(projectId.value, 1, 100, scopedChapterId),
      targetChapter ? api.chapter(targetChapter.id) : Promise.resolve(null),
      targetChapter ? api.latestExtraction(targetChapter.id) : Promise.resolve(null),
    ])
    const settings = readShortDramaSettings(projectResponse.data)
    project.value = {
      ...project.value,
      projectId: projectResponse.data.id,
      name: projectResponse.data.name,
      aspectRatio: settings.aspectRatio || project.value.aspectRatio,
      resolution: settings.resolution || project.value.resolution,
      style: settings.style || project.value.style,
      workflowKind: projectResponse.data.workflow_kind,
      creationMode: 'agent',
    }
    selectedChapter.value = chapterResponse?.data ?? null
    assets.value = assetResponse.data.items
    extractionCompleted.value = hasExtractedChapter(extractionResponse?.data, chapterHasAssets.value)
    extractionTask.value = extractionResponse?.data?.status === TaskStatusEnum.COMPLETED
      ? null
      : extractionResponse?.data ?? null
    extractionSubmissionError.value = ''
    if (extractionTaskActive.value && extractionTask.value) {
      void monitorExtractionTask(extractionTask.value.id)
    }
    // 刷新后恢复仍在生成中的资产参考图状态（spinner + 轮询）
    void resumeActiveGenerations()
    ensureDefaultSplitSelection()
  } catch (error) {
    notice.error((error as Error).message)
  } finally {
    loading.value = false
  }
}

async function selectChapter(chapter: Chapter) {
  if (chapter.id === selectedChapter.value?.id) return
  exitBatchSelectMode()
  extractionPollVersion++
  extractionCompleted.value = false
  extractionTask.value = null
  extractionSubmissionError.value = ''
  await router.replace({ query: { ...route.query, chapter: String(chapter.id) } })
  await loadProject(chapter.id)
}

function extractionErrorMessage(error: unknown) {
  const message = (error as Error).message || tr('本章资产提取失败')
  return /insufficient balance/i.test(message)
    ? tr('模型余额不足，请充值或切换可用模型后重试')
    : message
}

async function refreshAssets() {
  const chapterId = assetScope.value === 'chapter' ? selectedChapter.value?.id : undefined
  assets.value = (await api.assets(projectId.value, 1, 100, chapterId)).data.items
  if (editingAsset.value) {
    editingAsset.value = assets.value.find(item => item.id === editingAsset.value?.id) || null
  }
  ensureDefaultSplitSelection()
}

async function refreshWorkspaceState() {
  if (!pageAlive || loading.value || submittingExtraction.value || refreshingWorkspace) return
  refreshingWorkspace = true
  const revision = ++workspaceRefreshVersion
  const pollRevision = extractionPollVersion
  const projectIdAtStart = projectId.value
  const chapterId = selectedChapter.value?.id
  const scope = assetScope.value
  try {
    const [latest, currentAssets] = await Promise.all([
      chapterId ? api.latestExtraction(chapterId) : Promise.resolve(null),
      api.assets(projectIdAtStart, 1, 100, scope === 'chapter' ? chapterId : undefined),
    ])
    if (!pageAlive || revision !== workspaceRefreshVersion || pollRevision !== extractionPollVersion
      || projectIdAtStart !== projectId.value || chapterId !== selectedChapter.value?.id || scope !== assetScope.value) return
    extractionPollVersion++
    // Keep an open editor's draft; refresh the saved cards and current task only.
    assets.value = currentAssets.data.items
    extractionCompleted.value = hasExtractedChapter(latest?.data, chapterHasAssets.value)
    extractionTask.value = latest?.data?.status === TaskStatusEnum.COMPLETED ? null : latest?.data ?? null
    extractionSubmissionError.value = ''
    void resumeActiveGenerations()
    if (extractionTaskActive.value && extractionTask.value) void monitorExtractionTask(extractionTask.value.id)
  } catch (error) {
    if (pageAlive && revision === workspaceRefreshVersion) notice.error(extractionErrorMessage(error))
  } finally { refreshingWorkspace = false }
}

function refreshVisibleWorkspace() {
  if (!document.hidden) void refreshWorkspaceState()
}

async function refreshAgentChanges(changes: AgentChange[]) {
  const targets = changes.flatMap(change => change.changes)
  const changedAssets = targets.filter(target => target.kind === 'asset').map(target => target.target_id)
  const changedVariants = new Set(targets.filter(target => target.kind === 'variant').map(target => target.target_id))
  const ids = new Set([...changedAssets, ...assets.value.filter(asset => asset.variants?.some(variant => changedVariants.has(variant.id))).map(asset => asset.id)])
  try {
    if (targets.some(target => target.operation)) {
      const editingId = editingAsset.value?.id
      // Refresh membership as well as content; retain an open editor's draft.
      const chapterId = assetScope.value === 'chapter' ? selectedChapter.value?.id : undefined
      assets.value = (await api.assets(projectId.value, 1, 100, chapterId)).data.items
      if (editingId && !assets.value.some(asset => asset.id === editingId)) {
        notice.info(tr('当前编辑的设定已移除，草稿保留在编辑框中；可先撤销恢复再保存。'))
      } else if (editingId && ids.has(editingId)) notice.info(tr('助手已保存设定调整。当前编辑草稿已保留，请检查后再保存。'))
      return
    }
    const updated = await Promise.all([...ids].map(async id => (await api.asset(id)).data))
    assets.value = assets.value.map(asset => updated.find(item => item.id === asset.id) || asset)
    if (editingAsset.value && ids.has(editingAsset.value.id)) notice.info(tr('助手已保存新的提示词。当前编辑草稿已保留，重新打开设定可查看最新内容。'))
  } catch (error) { notice.error((error as Error).message) }
}

async function setAssetScope(nextScope: AssetScope) {
  if (nextScope === assetScope.value) return
  exitBatchSelectMode()
  const previousScope = assetScope.value
  assetScope.value = nextScope
  loading.value = true
  try {
    await refreshAssets()
  } catch (error) {
    assetScope.value = previousScope
    notice.error((error as Error).message)
  } finally {
    loading.value = false
  }
}

async function monitorExtractionTask(taskId: string, notifyWhenComplete = false) {
  const pollVersion = ++extractionPollVersion
  try {
    let task = extractionTask.value?.id === taskId
      ? extractionTask.value
      : (await api.task(taskId)).data
    if (!pageAlive || pollVersion !== extractionPollVersion) return
    extractionTask.value = task
    while (pageAlive && pollVersion === extractionPollVersion && !terminalTaskStatuses.has(task.status)) {
      await sleep(1500)
      task = (await api.task(task.id)).data
      if (!pageAlive || pollVersion !== extractionPollVersion) return
      extractionTask.value = task
    }
    if (!pageAlive || pollVersion !== extractionPollVersion) return
    if (task.status === TaskStatusEnum.COMPLETED) {
      extractionTask.value = null
      await refreshAssets()
      extractionCompleted.value = true
      if (notifyWhenComplete) notice.success(tr('第 {p0} 章资产提取完成', { p0: selectedChapter.value?.number || '-' }))
    }
  } catch (error) {
    if (!pageAlive || pollVersion !== extractionPollVersion) return
    extractionSubmissionError.value = tr('任务状态读取失败：{p0}', { p0: extractionErrorMessage(error) })
    notice.error(extractionSubmissionError.value)
  }
}

async function extractSelectedChapterAssets() {
  const chapter = selectedChapter.value
  if (!chapter || !stageModelId.value || extractionBusy.value) return
  submittingExtraction.value = true
  extractionSubmissionError.value = ''
  try {
    const conversationId = agentStore.projectId === projectId.value ? agentStore.conversationId : null
    const task = (await api.extract(chapter.id, conversationId ?? undefined, Number(stageModelId.value), assetSkillId.value)).data
    extractionTask.value = task
    await monitorExtractionTask(task.id, true)
  } catch (error) {
    const message = (error as Error).message || ''
    const existingTaskId = message.match(/\(([0-9a-f-]{36})\)/i)?.[1]
    if (existingTaskId) {
      try {
        extractionTask.value = (await api.task(existingTaskId)).data
        await monitorExtractionTask(existingTaskId, true)
        return
      } catch (taskError) {
        extractionSubmissionError.value = extractionErrorMessage(taskError)
      }
    } else {
      extractionSubmissionError.value = extractionErrorMessage(error)
    }
    notice.error(extractionSubmissionError.value)
  } finally {
    submittingExtraction.value = false
  }
}

function startRename() {
  nameDraft.value = project.value.name
  editingName.value = true
}

async function saveName() {
  const nextName = nameDraft.value.trim()
  if (!nextName || nextName === project.value.name) {
    editingName.value = false
    return
  }
  try {
    const response = await api.updateNovel(projectId.value, { name: nextName })
    project.value.name = response.data.name
    editingName.value = false
    notice.success(tr('项目名称已更新'))
  } catch (error) {
    notice.error((error as Error).message)
  }
}

function openAssetDialog(asset?: Asset, initialMode: 'ai' | 'library' | 'upload' = 'ai') {
  splitPaneDismissed.value = false
  editingAsset.value = asset || null
  editingVariantId.value = undefined
  assetDrawerMode.value = initialMode
  assetModeTrigger.value++
  showAssetDialog.value = true
}

function closeAssetDialog() {
  splitPaneDismissed.value = true
  showAssetDialog.value = false
  if (route.query.asset) {
    const { asset: _asset, variant: _variant, ...query } = route.query
    void router.replace({ query })
  }
}

watch(() => [loading.value, route.query.asset, route.query.variant, projectId.value], async (_, __, onCleanup) => {
  const assetId = Number(route.query.asset)
  if (loading.value || !Number.isSafeInteger(assetId) || assetId <= 0) return
  if (showAssetDialog.value && !editingAsset.value) {
    notice.info(tr('请先关闭当前设定，再定位修改结果；当前草稿已保留。'))
    return
  }
  let stale = false
  onCleanup(() => { stale = true })
  try {
    const asset = (await api.asset(assetId)).data
    if (stale || !pageAlive) return
    if (asset.novel_id !== projectId.value) throw new Error(tr('该资产不属于当前项目'))
    const variantId = Number(route.query.variant) || undefined
    if (variantId && !asset.variants?.some(variant => variant.id === variantId)) throw new Error(tr('该衍生形象已不存在'))
    activeTab.value = tabs.find(tab => tab.type === asset.asset_type)?.value ?? 'character'
    openAssetDialog(asset)
    editingVariantId.value = variantId
  } catch (error) {
    if (!stale) notice.error(error instanceof Error ? error.message : tr('无法定位资产'))
  }
})

function addCreatedAsset(asset: Asset) {
  assets.value.unshift(asset)
  splitPaneDismissed.value = false
  editingAsset.value = asset
  editingVariantId.value = undefined
  assetDrawerMode.value = 'ai'
  showAssetDialog.value = true
}

function saveEditedAsset(asset: Asset) {
  assets.value = assets.value.map(item => item.id === asset.id ? asset : item)
  if (editingAsset.value?.id === asset.id) editingAsset.value = asset
}

function addReusedAsset(asset: Asset, chapter: Chapter) {
  if (asset.novel_id !== projectId.value || chapter.id !== selectedChapter.value?.id) return
  workspaceRefreshVersion++
  if (assetScope.value === 'chapter' && !assets.value.some(item => item.id === asset.id)) {
    addCreatedAsset(asset)
  } else {
    saveEditedAsset(asset)
  }
  notice.success(tr('已将「{p0}」加入第 {p1} 章', { p0: asset.canonical_name, p1: chapter.number }))
}

function truncateText(value: string | undefined, maxLength: number) {
  const normalized = value?.trim() || ''
  if (normalized.length <= maxLength) return normalized
  const truncated = normalized.slice(0, maxLength)
  const lastCodeUnit = truncated.charCodeAt(truncated.length - 1)
  const nextCodeUnit = normalized.charCodeAt(truncated.length)
  const cutsSurrogatePair = lastCodeUnit >= 0xD800 && lastCodeUnit <= 0xDBFF
    && nextCodeUnit >= 0xDC00 && nextCodeUnit <= 0xDFFF
  return `${(cutsSurrogatePair ? truncated.slice(0, -1) : truncated).trimEnd()}...`
}

async function removeAsset(asset: Asset) {
  try {
    if (!await confirmAssetDeletion([{ id: asset.id, name: asset.canonical_name }])) return
    await api.deleteAsset(asset.id)
    const wasSelected = editingAsset.value?.id === asset.id
    assets.value = assets.value.filter(item => item.id !== asset.id)
    setAssetGenerating(asset.id, false)
    setAssetFailed(asset.id, false)
    if (wasSelected) {
      showAssetDialog.value = false
      editingAsset.value = null
      editingVariantId.value = undefined
      ensureDefaultSplitSelection()
    }
    notice.success(tr('资产已删除'))
  } catch (error) {
    notice.error((error as Error).message)
  }
}

function enterBatchSelectMode() {
  if (batchDeleting.value) return
  clearMergeHover(true)
  selectedBatchIds.value = new Set()
  lastBatchToggledId.value = null
  batchSelectMode.value = true
}

function exitBatchSelectMode() {
  if (batchDeleting.value) return
  batchSelectMode.value = false
  selectedBatchIds.value = new Set()
  lastBatchToggledId.value = null
}

function toggleBatchAssetSelection(asset: Asset, event?: MouseEvent) {
  if (batchDeleting.value || mergingAssetIds.value.has(asset.id)) return
  const nextChecked = !selectedBatchIds.value.has(asset.id)
  const next = new Set(selectedBatchIds.value)
  if (event?.shiftKey && lastBatchToggledId.value !== null) {
    const list = filteredVisibleAssets.value
    const startIndex = list.findIndex(item => item.id === lastBatchToggledId.value)
    const endIndex = list.findIndex(item => item.id === asset.id)
    if (startIndex >= 0 && endIndex >= 0) {
      const from = Math.min(startIndex, endIndex)
      const to = Math.max(startIndex, endIndex)
      for (let index = from; index <= to; index++) {
        const candidate = list[index]
        if (!candidate || mergingAssetIds.value.has(candidate.id)) continue
        nextChecked ? next.add(candidate.id) : next.delete(candidate.id)
      }
      selectedBatchIds.value = next
      lastBatchToggledId.value = asset.id
      return
    }
  }
  nextChecked ? next.add(asset.id) : next.delete(asset.id)
  selectedBatchIds.value = next
  lastBatchToggledId.value = asset.id
}

function toggleSelectAllFilteredAssets() {
  if (batchDeleting.value || !selectableFilteredAssets.value.length) return
  const next = new Set(selectedBatchIds.value)
  if (allFilteredAssetsSelected.value) {
    for (const asset of selectableFilteredAssets.value) next.delete(asset.id)
  } else {
    for (const asset of selectableFilteredAssets.value) next.add(asset.id)
  }
  selectedBatchIds.value = next
}

async function removeSelectedAssets() {
  const targets = selectedBatchAssets.value.filter(item => !mergingAssetIds.value.has(item.id))
  if (!targets.length || batchDeleting.value) return
  try {
    if (!await confirmAssetDeletion(targets.map(item => ({ id: item.id, name: item.canonical_name })))) return
  } catch (error) {
    notice.error((error as Error).message)
    return
  }

  batchDeleting.value = true
  const deletedIds = new Set<number>()
  let firstError: Error | null = null
  try {
    for (const target of targets) {
      try {
        await api.deleteAsset(target.id)
        deletedIds.add(target.id)
      } catch (error) {
        firstError = error as Error
        break
      }
    }
    if (deletedIds.size > 0) {
      const wasSelected = Boolean(editingAsset.value && deletedIds.has(editingAsset.value.id))
      assets.value = assets.value.filter(item => !deletedIds.has(item.id))
      for (const id of deletedIds) {
        setAssetGenerating(id, false)
        setAssetFailed(id, false)
      }
      const nextSelected = new Set(selectedBatchIds.value)
      for (const id of deletedIds) nextSelected.delete(id)
      selectedBatchIds.value = nextSelected
      if (wasSelected) {
        showAssetDialog.value = false
        editingAsset.value = null
        editingVariantId.value = undefined
        ensureDefaultSplitSelection()
      }
    }
  } finally {
    batchDeleting.value = false
  }

  if (firstError) {
    notice.error(
      deletedIds.size > 0
        ? tr('已删除 {p0} 项，剩余资产删除失败：{p1}', { p0: deletedIds.size, p1: firstError.message })
        : firstError.message,
    )
    return
  }
  const deletedCount = deletedIds.size
  const label = activeTabConfig.value.label
  exitBatchSelectMode()
  notice.success(tr('已删除 {p0} 项{p1}', { p0: deletedCount, p1: label }))
}

function onBatchKeydown(event: KeyboardEvent) {
  if (event.key !== 'Escape' || event.defaultPrevented || !batchSelectMode.value || batchDeleting.value) return
  if (appConfirmState.open || showBatchDialog.value || showChapterAssetPicker.value) return
  const target = event.target as HTMLElement | null
  if (target?.classList?.contains('asset-search-bar__input') && assetSearchQuery.value) return
  event.preventDefault()
  exitBatchSelectMode()
}

function setAssetMerging(assetId: number, value: boolean) {
  const next = new Set(mergingAssetIds.value)
  value ? next.add(assetId) : next.delete(assetId)
  mergingAssetIds.value = next
}

function clearMergeHover(clearSource = false) {
  if (mergeHoverTimer) clearTimeout(mergeHoverTimer)
  mergeHoverTimer = null
  mergeHoverTargetId.value = null
  mergeArmedTargetId.value = null
  if (clearSource) draggingAssetId.value = null
}

function startAssetDrag(event: DragEvent, asset: Asset) {
  if (batchSelectMode.value || generatingAssetIds.value.has(asset.id) || mergingAssetIds.value.has(asset.id)) {
    event.preventDefault()
    return
  }
  clearMergeHover(true)
  draggingAssetId.value = asset.id
  suppressAssetClickUntil = Date.now() + 600
  event.dataTransfer?.setData('text/plain', String(asset.id))
  if (event.dataTransfer) event.dataTransfer.effectAllowed = 'move'
}

function enterMergeTarget(target: Asset) {
  const sourceId = draggingAssetId.value
  if (!sourceId || sourceId === target.id || mergingAssetIds.value.has(target.id)) return
  if (mergeHoverTargetId.value === target.id) return
  clearMergeHover()
  mergeHoverTargetId.value = target.id
  mergeProgressKey.value++
  mergeHoverTimer = setTimeout(() => {
    if (draggingAssetId.value === sourceId && mergeHoverTargetId.value === target.id) {
      mergeArmedTargetId.value = target.id
    }
  }, 2000)
}

function leaveMergeTarget(event: DragEvent, target: Asset) {
  const nextElement = event.relatedTarget
  if (nextElement instanceof Node && event.currentTarget instanceof Node && event.currentTarget.contains(nextElement)) return
  if (mergeHoverTargetId.value === target.id) clearMergeHover()
}

function allowAssetDrop(event: DragEvent, target: Asset) {
  if (!draggingAssetId.value || draggingAssetId.value === target.id) return
  event.preventDefault()
  if (event.dataTransfer) event.dataTransfer.dropEffect = 'move'
}

async function dropAsset(event: DragEvent, target: Asset) {
  event.preventDefault()
  event.stopPropagation()
  const sourceId = draggingAssetId.value || Number(event.dataTransfer?.getData('text/plain'))
  const armed = mergeArmedTargetId.value === target.id
  suppressAssetClickUntil = Date.now() + 600
  clearMergeHover(true)
  if (!sourceId || sourceId === target.id) return
  if (!armed) {
    notice.info(tr('请在目标资产上停留 2 秒，出现“释放合并”后再放手'))
    return
  }

  const sourceIndex = assets.value.findIndex(item => item.id === sourceId)
  const targetIndex = assets.value.findIndex(item => item.id === target.id)
  const insertionIndex = targetIndex - (
    sourceIndex >= 0 && sourceIndex < targetIndex ? 1 : 0
  )
  setAssetMerging(sourceId, true)
  setAssetMerging(target.id, true)
  try {
    const result = (await api.mergeAssets(sourceId, target.id)).data
    const remaining = assets.value.filter(item => item.id !== sourceId && item.id !== target.id)
    remaining.splice(Math.min(Math.max(insertionIndex, 0), remaining.length), 0, result.asset)
    assets.value = remaining
    if (editingAsset.value && (editingAsset.value.id === sourceId || editingAsset.value.id === target.id)) {
      editingAsset.value = result.asset
    }
    setAssetFailed(sourceId, false)
    setAssetFailed(target.id, false)
    notice.success(result.summary.length ? result.summary.join('，') : tr('资产已增量合并'))
  } catch (error) {
    notice.error((error as Error).message)
  } finally {
    setAssetMerging(sourceId, false)
    setAssetMerging(target.id, false)
  }
}

function finishAssetDrag() {
  suppressAssetClickUntil = Date.now() + 600
  clearMergeHover(true)
}

function handleAssetClick(asset: Asset, event?: MouseEvent) {
  if (Date.now() < suppressAssetClickUntil || mergingAssetIds.value.has(asset.id)) return
  if (batchSelectMode.value) {
    toggleBatchAssetSelection(asset, event)
    return
  }
  openAssetDialog(asset)
}

function setAssetGenerating(assetId: number, value: boolean) {
  const next = new Set(generatingAssetIds.value)
  value ? next.add(assetId) : next.delete(assetId)
  generatingAssetIds.value = next
}

function setAssetFailed(assetId: number, value: boolean, reason = '') {
  const next = new Set(failedAssetIds.value)
  value ? next.add(assetId) : next.delete(assetId)
  failedAssetIds.value = next
  const nextErrors = { ...failedAssetErrors.value }
  if (value && reason.trim()) nextErrors[assetId] = reason.trim()
  else delete nextErrors[assetId]
  failedAssetErrors.value = nextErrors
}

async function monitorAssetGeneration(assetId: number, taskId: string, variantId?: number | null): Promise<boolean> {
  const existing = generationMonitors.get(taskId)
  if (existing) return existing.result
  setAssetGenerating(assetId, true)
  setAssetFailed(assetId, false)
  const targetKey = variantId == null ? `asset:${assetId}` : `variant:${variantId}`
  failedTargets.value.delete(targetKey)
  const projectAtStart = projectId.value
  const current = () => pageAlive && projectAtStart === projectId.value
  const result = pollAssetGeneration()
  generationMonitors.set(taskId, { assetId, targetKey, result })
  return result

  async function pollAssetGeneration(): Promise<boolean> {
    try {
      let task = (await api.task(taskId)).data
      while (current() && !terminalTaskStatuses.has(task.status)) {
        const monitor = generationMonitors.get(taskId)
        if (monitor) generationMonitors.set(taskId, { ...monitor, stage: task.stage })
        await sleep(2000)
        if (!current()) return false
        task = (await api.task(task.id)).data
      }
      if (!current()) return false
      const completed = task.status === TaskStatusEnum.COMPLETED
      if (!completed) {
        failedTargets.value.add(targetKey)
        const reason = (task.error_message || '').trim() || tr('参考图生成失败，请检查提示词或模型参数')
        setAssetFailed(assetId, true, reason)
        notice.error(reason)
      } else {
        setAssetFailed(assetId, false)
        await refreshAssets()
      }
      return completed
    } catch (error) {
      if (current()) {
        const reason = error instanceof Error && error.message.trim()
          ? error.message.trim()
          : tr('参考图生成失败，请检查提示词或模型参数')
        setAssetFailed(assetId, true, reason)
        failedTargets.value.add(targetKey)
      }
      return false
    } finally {
      generationMonitors.delete(taskId)
      if (current() && ![...generationMonitors.values()].some(item => item.assetId === assetId)) {
        setAssetGenerating(assetId, false)
      }
    }
  }
}

function trackAssetGeneration(generation: AssetActiveGeneration) {
  void monitorAssetGeneration(generation.asset_id, generation.task_id, generation.variant_id)
}

async function resumeActiveGenerations() {
  if (!pageAlive || discoveringGenerations || !Number.isFinite(projectId.value) || projectId.value <= 0) return
  discoveringGenerations = true
  const projectAtStart = projectId.value
  try {
    const response = await api.activeAssetGenerations(projectAtStart)
    if (!pageAlive || projectAtStart !== projectId.value) return
    for (const item of response.data) {
      if (!assets.value.some(asset => asset.id === item.asset_id)) continue
      void monitorAssetGeneration(item.asset_id, item.task_id, item.variant_id)
    }
  } catch (error) {
    notice.error((error as Error).message)
  } finally { discoveringGenerations = false }
}

async function batchGenerateAssets(options: { assetIds: number[]; variantIds?: number[]; modelConfigId: number; concurrency: number; clarity: string; ratio: string; outputFormat: string; generationCount: number; sceneReferenceLayout?: 'scene_four_view' | 'scene_single_view'; regenerateExisting?: boolean }) {
  if (batchGenerating.value) return
  const allowExisting = Boolean(options.regenerateExisting)
  const selected = new Set(options.assetIds)
  const targets = assets.value.filter(asset => selected.has(asset.id) && (allowExisting || !asset.main_image) && !generatingTargets.value.has(`asset:${asset.id}`))
  const selectedVariants = new Set(options.variantIds || [])
  const variants = assets.value.flatMap(asset => (asset.variants || []).filter(variant => selectedVariants.has(variant.id)
    && (allowExisting || !variant.images.length) && !generatingTargets.value.has(`variant:${variant.id}`)))
  if (!targets.length && !variants.length) return
  const targetAssetIds = new Set([...targets.map(asset => asset.id), ...variants.map(variant => variant.asset_id)])

  showBatchDialog.value = false
  batchGenerating.value = true
  for (const id of targetAssetIds) {
    setAssetGenerating(id, true)
    setAssetFailed(id, false)
  }
  try {
    const response = await api.generateAssetBatch({
      novel_id: projectId.value,
      asset_ids: targets.map(asset => asset.id),
      ...(variants.length ? { variant_ids: variants.map(variant => variant.id) } : {}),
      ...(options.sceneReferenceLayout ? { scene_reference_layout: options.sceneReferenceLayout } : {}),
      ...(allowExisting ? { regenerate_existing: true } : {}),
      model_config_id: options.modelConfigId,
      clarity: options.clarity,
      aspect_ratio: options.ratio,
      output_format: options.outputFormat,
    })
    if (!pageAlive) return
    for (const task of response.data.tasks) {
      const assetId = Number(task.request_params?.asset_id)
      const variantId = task.request_params?.variant_id as number | null | undefined
      if (Number.isFinite(assetId)) void monitorAssetGeneration(assetId, task.id, variantId)
    }
    for (const id of targetAssetIds) {
      if (![...generationMonitors.values()].some(item => item.assetId === id)) setAssetGenerating(id, false)
    }
    await refreshAssets()
    notice.info(tr('任务已提交，正在等待模型执行。'))
    void resumeActiveGenerations()
  } catch (error) {
    for (const id of targetAssetIds) setAssetGenerating(id, false)
    notice.error((error as Error).message)
  } finally {
    batchGenerating.value = false
  }
}

function goToStoryboard() {
  void router.push({
    path: `/create/short-drama/storyboard/${projectId.value}`,
    query: route.query.chapter ? { chapter: String(route.query.chapter) } : undefined,
  })
}

onMounted(() => {
  void loadProject()
  generationDiscoveryTimer = setInterval(() => {
    if (!document.hidden && !loading.value) void resumeActiveGenerations()
  }, 5000)
  window.addEventListener('focus', refreshVisibleWorkspace)
  window.addEventListener('keydown', onBatchKeydown)
  document.addEventListener('visibilitychange', refreshVisibleWorkspace)
})
watch(activeTab, () => {
  clearMergeHover(true)
  exitBatchSelectMode()
  assetSearchQuery.value = ''
  ensureDefaultSplitSelection()
})
watch(visibleAssets, (list) => {
  if (selectedBatchIds.value.size) {
    const validIds = new Set(list.map(item => item.id))
    const pruned = new Set([...selectedBatchIds.value].filter(id => validIds.has(id)))
    if (pruned.size !== selectedBatchIds.value.size) selectedBatchIds.value = pruned
  }
  if (!list.length && batchSelectMode.value && !batchDeleting.value) {
    exitBatchSelectMode()
  }
})
onBeforeUnmount(() => {
  pageAlive = false
  workspaceRefreshVersion++
  extractionPollVersion++
  clearInterval(generationDiscoveryTimer)
  stopSplitResize()
  window.removeEventListener('focus', refreshVisibleWorkspace)
  window.removeEventListener('keydown', onBatchKeydown)
  document.removeEventListener('visibilitychange', refreshVisibleWorkspace)
  clearMergeHover(true)
})
</script>

<template>
  <main class="manual-page">
    <ShortDramaWorkspaceShell
      ref="workspaceShell"
      :project-id="projectId"
      :project-name="project.name"
      :aspect-ratio="project.aspectRatio"
      :resolution="project.resolution"
      :style-name="project.style"
      active-phase="settings"
      :show-script-phase="project?.workflowKind !== 'remake'"
      :chapters="chapters"
      :active-chapter-id="selectedChapter?.id || 0"
      :agent-targets="showAssetDialog ? (editingVariantId ? [{ kind: 'variant', id: editingVariantId }] : editingAsset ? [{ kind: 'asset', id: editingAsset.id }] : []) : []"
      :assistant-busy="extractionBusy || batchGenerating || generatingAssetIds.size > 0"
      :assistant-status="extractionBusy ? tr('正在提取资产…') : tr('正在生成设定图…')"
      @select-chapter="selectChapter"
      @prompts-changed="refreshAgentChanges"
    >
      <template #project-name>
        <div class="project-name-line">
            <template v-if="editingName">
              <input v-model="nameDraft" maxlength="80" autofocus @keyup.enter="saveName" @keyup.esc="editingName = false" @blur="saveName" />
            </template>
            <template v-else>
              <strong>{{ project.name }}</strong>
              <AppButton type="button" variant="ghost" size="xs" icon-only :aria-label="tr('编辑项目名称')" @click="startRename"><Pencil :size="13" /></AppButton>
            </template>
        </div>
      </template>

      <div
        ref="splitShellRef"
        class="manual-split-shell"
        :class="{
          'is-split-open': showAssetDialog,
          'is-resizing': isResizingSplit,
        }"
        :style="{
          '--manual-left-pane-width': `${splitPercent}%`,
          '--manual-right-pane-width': `${Math.round((100 - splitPercent) * 10) / 10}%`,
          '--manual-right-pane-percent': String(Math.round((100 - splitPercent) * 10) / 10),
        }"
      >
        <div class="manual-left-pane">
          <section class="manual-workspace">
            <header class="asset-toolbar">
              <div class="asset-toolbar-heading">
                <nav :aria-label="tr('项目资产类型')">
                  <AppButton v-for="tab in tabs" :key="tab.value" type="button" variant="ghost" size="sm" :active="activeTab === tab.value" @click="activeTab = tab.value">
                    <component :is="tab.icon" :size="17" />{{ tab.label }}
                  </AppButton>
                </nav>
                <AppButton v-if="selectedChapter" type="button" variant="secondary" size="sm" aria-haspopup="dialog" :disabled="loading" @click="showChapterAssetPicker = true">
                  <FolderPlus :size="15" aria-hidden="true" />{{ tr('从项目加入本章') }}
                </AppButton>
              </div>
              <div class="asset-summary">
                <div v-if="selectedChapter || project.creationMode === 'agent'" class="asset-chapter-controls">
                  <span class="chapter-context"><BookOpenText :size="13" />{{ selectedChapter ? tr('当前第 {p0} 章', { p0: selectedChapter.number }) : tr('未选择章节') }}</span>
                  <div v-if="selectedChapter" class="asset-scope-switch" role="group" :aria-label="tr('资产范围')">
                    <AppButton type="button" variant="ghost" size="xs" :active="assetScope === 'project'" :aria-pressed="assetScope === 'project'" @click="setAssetScope('project')">{{ tr('全部项目') }}</AppButton>
                    <AppButton type="button" variant="ghost" size="xs" :active="assetScope === 'chapter'" :aria-pressed="assetScope === 'chapter'" @click="setAssetScope('chapter')">{{ tr('当前章节') }}</AppButton>
                  </div>
                </div>
                <TaskSkillPicker v-if="showToolbarExtraction" v-model="assetSkillId" task="assets" :disabled="extractionBusy" class="asset-skill-picker" />
                <StageModelSelect v-if="showToolbarExtraction" v-model="stageModelId" :project-id="projectId" stage="assets" :label="tr('选择资产提取模型')" :disabled="extractionBusy" />
                <AppButton
                  v-if="showToolbarExtraction"
                  type="button"
                  variant="secondary"
                  size="sm"
                  :loading="extractionBusy"
                  :disabled="!selectedChapter || !stageModelId || extractionBusy"
                  :aria-label="chapterExtracted ? tr('重新提取本章资产') : tr('提取本章资产')"
                  :title="selectedChapter ? tr(chapterExtracted ? '重新提取第 {p0} 章资产' : '提取第 {p0} 章资产', { p0: selectedChapter.number }) : tr('请先在剧本阶段选择章节')"
                  @click="extractSelectedChapterAssets"
                >
                  <Boxes v-if="!extractionBusy" :size="15" />
                  {{ extractionBusy ? tr('正在提取本章') : chapterExtracted ? tr('重新提取本章资产') : tr('提取本章资产') }}
                </AppButton>
                <i v-if="showToolbarExtraction" />
                <span>{{ activeTabConfig.label }}{{ tr('总计') }} <strong>{{ visibleAssets.length }}</strong></span>
                <i />
                <span><Check :size="13" />{{ tr('已完成') }} {{ completedCount }}</span>
                <span><i v-if="generatingCount" class="generating-summary-dot" />{{ tr('生成中') }} {{ generatingCount }}</span>
                <span>{{ tr('失败') }} {{ failedCount }}</span>
                <AppButton ref="refreshAssetButton" type="button" variant="secondary" size="sm" icon-only :aria-label="tr('刷新')" @click="refreshWorkspaceState"><RefreshCw :size="14" /></AppButton>
                <AppButton type="button" variant="primary" size="sm" @click="openAssetDialog()"><Plus :size="15" />{{ tr('添加') }}{{ activeTabConfig.label }}</AppButton>
                <AppButton type="button" variant="soft" size="sm" :loading="batchGenerating" :disabled="batchGenerating" @click="assets.length ? showBatchDialog = true : notice.info(tr('请先添加角色、场景或道具资产'))"><Layers3 v-if="!batchGenerating" :size="15" />{{ batchGenerating ? tr('批量生成中') : tr('批量生成') }}</AppButton>
              </div>
            </header>

            <div
              v-if="project.creationMode === 'agent' && extractionStatusVisible"
              class="extraction-task-status"
              :class="extractionStatusClass"
            >
              <span aria-hidden="true">
                <LoaderCircle v-if="extractionBusy" :size="19" />
                <RefreshCw v-else :size="19" />
              </span>
              <div role="status" aria-atomic="true">
                <strong>{{ tr('第') }} {{ selectedChapter?.number || '-' }} {{ tr('章资产提取 ·') }} {{ extractionStatusText }}</strong>
                <p>{{ extractionStatusMessage }}</p>
              </div>
              <div v-if="extractionStatusClass['is-error'] && !extractionBusy" class="extraction-status-actions">
                <AppButton type="button" variant="secondary" size="sm" :disabled="!selectedChapter || !stageModelId"
                  @click="extractSelectedChapterAssets">{{ tr('重新提取本章资产') }}</AppButton>
                <AppButton type="button" variant="ghost" size="sm" icon-only :aria-label="tr('关闭资产提取提示')"
                  :title="tr('关闭资产提取提示')" @click="dismissExtractionStatus"><X :size="16" aria-hidden="true" /></AppButton>
              </div>
            </div>

            <div v-if="!loading && visibleAssets.length" class="asset-search-bar" :class="{ 'is-batch-mode': batchSelectMode }">
              <div class="asset-search-bar__field">
                <Search class="asset-search-bar__icon" :size="15" aria-hidden="true" />
                <input
                  v-model="assetSearchQuery"
                  class="asset-search-bar__input"
                  type="search"
                  :placeholder="tr('搜索资产名称、描述…')"
                  :aria-label="tr('搜索资产名称、描述…')"
                />
                <AppButton
                  v-if="assetSearchQuery"
                  type="button"
                  variant="ghost"
                  size="xs"
                  icon-only
                  :aria-label="tr('清除搜索')"
                  :title="tr('清除搜索')"
                  @click="assetSearchQuery = ''"
                >
                  <X :size="14" />
                </AppButton>
              </div>
              <i class="asset-search-bar__divider" aria-hidden="true" />
              <AppButton
                v-if="!batchSelectMode"
                type="button"
                variant="ghost"
                size="xs"
                class="asset-batch-toggle"
                :disabled="extractionBusy || batchDeleting"
                @click="enterBatchSelectMode"
              >
                <Trash2 :size="13" aria-hidden="true" />{{ tr('批量删除') }}
              </AppButton>
              <div v-else class="asset-batch-actions" role="toolbar" :aria-label="tr('批量删除操作')">
                <span class="asset-batch-count" role="status" aria-live="polite">{{ tr('已选择 {p0} 项', { p0: selectedBatchCount }) }}</span>
                <AppButton
                  type="button"
                  variant="ghost"
                  size="xs"
                  :disabled="!selectableFilteredAssets.length || batchDeleting"
                  @click="toggleSelectAllFilteredAssets"
                >
                  {{ allFilteredAssetsSelected ? tr('取消全选') : tr('全选') }}
                </AppButton>
                <AppButton
                  type="button"
                  variant="danger"
                  size="xs"
                  class="asset-batch-delete-confirm"
                  :loading="batchDeleting"
                  :disabled="!selectedBatchCount || batchDeleting"
                  @click="removeSelectedAssets"
                >
                  <Trash2 v-if="!batchDeleting" :size="13" aria-hidden="true" />
                  {{ batchDeleting ? tr('删除中…') : selectedBatchCount ? tr('删除 ({p0})', { p0: selectedBatchCount }) : tr('删除') }}
                </AppButton>
                <AppButton
                  type="button"
                  variant="ghost"
                  size="xs"
                  :disabled="batchDeleting"
                  @click="exitBatchSelectMode"
                >
                  {{ tr('取消') }}
                </AppButton>
              </div>
            </div>

            <div v-if="loading" class="workspace-state"><RefreshCw class="is-spinning" :size="28" /><span>{{ tr('正在加载项目…') }}</span></div>
            <div v-else-if="!visibleAssets.length" class="workspace-state empty-state">
              <span class="empty-icon"><component :is="activeTabConfig.icon" :size="32" /></span>
              <strong>{{ tr('暂无') }}{{ activeTabConfig.label }}</strong>
              <p>{{ assetScope === 'chapter' ? tr('可从项目加入已有{p0}。', { p0: activeTabConfig.label }) : project.creationMode === 'agent' && !chapterExtracted ? tr('从本章正文提取角色、场景与道具，再和助手一起完善画面。') : tr('添加第一个{p0}，开始搭建你的短剧世界。', { p0: activeTabConfig.label }) }}</p>
              <div v-if="project.creationMode === 'agent' && !chapterExtracted" class="stage-actions">
                <TaskSkillPicker v-model="assetSkillId" task="assets" :disabled="extractionBusy" class="asset-skill-picker" />
                <StageModelSelect v-model="stageModelId" :project-id="projectId" stage="assets" :label="tr('选择资产提取模型')" :disabled="extractionBusy" />
                <AppButton type="button" variant="primary" size="sm" :loading="extractionBusy" :disabled="!selectedChapter || !stageModelId || extractionBusy" @click="extractSelectedChapterAssets"><Boxes :size="15" />{{ tr('提取本章资产') }}</AppButton>
              </div>
              <AppButton v-else type="button" variant="primary" size="sm" @click="openAssetDialog()"><Plus :size="15" />{{ tr('添加') }}{{ activeTabConfig.label }}</AppButton>
            </div>
            <div v-else-if="!filteredVisibleAssets.length" class="workspace-state asset-search-empty" role="status">
              <strong>{{ tr('未找到匹配的{p0}', { p0: activeTabConfig.label }) }}</strong>
              <AppButton type="button" variant="secondary" size="sm" @click="assetSearchQuery = ''">{{ tr('清除搜索') }}</AppButton>
            </div>
            <div v-else class="asset-grid">
              <article
                v-for="asset in filteredVisibleAssets"
                :key="asset.id"
                class="asset-card"
                :class="{
                  'is-selected': !batchSelectMode && showAssetDialog && editingAsset?.id === asset.id,
                  'is-batch-mode': batchSelectMode,
                  'is-batch-checked': batchSelectMode && selectedBatchIds.has(asset.id),
                  'is-drag-source': draggingAssetId === asset.id,
                  'is-merge-target': mergeHoverTargetId === asset.id,
                  'is-merge-armed': mergeArmedTargetId === asset.id,
                  'is-merging': mergingAssetIds.has(asset.id),
                }"
                :draggable="!batchSelectMode && !generatingAssetIds.has(asset.id) && !mergingAssetIds.has(asset.id)"
                :aria-grabbed="draggingAssetId === asset.id"
                @dragstart="startAssetDrag($event, asset)"
                @dragenter.prevent="enterMergeTarget(asset)"
                @dragover="allowAssetDrop($event, asset)"
                @dragleave="leaveMergeTarget($event, asset)"
                @drop="dropAsset($event, asset)"
                @dragend="finishAssetDrag"
              >
                <button
                  class="asset-card-open"
                  type="button"
                  :aria-label="batchSelectMode ? tr('选择{p0}：{p1}', { p0: activeTabConfig.label, p1: asset.canonical_name }) : tr('查看并编辑{p0}：{p1}', { p0: activeTabConfig.label, p1: asset.canonical_name })"
                  :aria-pressed="batchSelectMode ? selectedBatchIds.has(asset.id) : undefined"
                  @click="handleAssetClick(asset, $event)"
                >
                  <div class="asset-visual" :class="{ 'is-generating': generatingAssetIds.has(asset.id), 'is-empty': !asset.main_image }">
                    <div v-if="generatingAssetIds.has(asset.id)" class="asset-generating-placeholder" role="status" aria-live="polite">
                      <span><LoaderCircle :size="24" /></span>
                      <strong>{{ assetWaitingForReference(asset.id) ? tr('等待参考图') : tr('正在生成参考图') }}</strong>
                      <small>{{ tr('完成后将在这里自动显示') }}</small>
                    </div>
                    <img
                      v-else-if="asset.main_image"
                      :src="asset.main_image_thumbnail || asset.main_image"
                      :alt="asset.canonical_name"
                      loading="lazy"
                      decoding="async"
                      @error="fallbackImage($event, asset.main_image)"
                    />
                    <component v-else :is="activeTabConfig.icon" :size="30" />
                    <AppBadge v-if="generatingAssetIds.has(asset.id)" class="asset-state-badge is-running" tone="accent" size="sm"><LoaderCircle :size="12" />{{ assetWaitingForReference(asset.id) ? tr('等待参考图') : tr('生成中') }}</AppBadge>
                    <AppBadge v-else-if="failedAssetIds.has(asset.id)" class="asset-state-badge" tone="danger" size="sm">{{ tr('生成失败') }}</AppBadge>
                    <span
                      v-if="!generatingAssetIds.has(asset.id) && pendingVariantCount(asset) > 0"
                      class="asset-pending-variants-badge"
                    >
                      {{ pendingVariantCount(asset) }} {{ tr('个衍生待生成') }}
                    </span>
                    <div v-if="!generatingAssetIds.has(asset.id)" class="asset-card-info">
                      <strong v-if="asset.main_image">{{ truncateText(asset.canonical_name, 16) }}</strong>
                      <p>{{ truncateText(asset.description || tr('尚未填写{p0}描述', { p0: activeTabConfig.label }), 32) }}</p>
                    </div>
                  </div>
                </button>
                <div class="asset-card-body" @click="handleAssetClick(asset, $event)">
                  <strong class="asset-card-title" :title="asset.canonical_name">{{ asset.canonical_name }}</strong>
                  <p
                    v-if="failedAssetErrors[asset.id]"
                    class="asset-card-error"
                    role="alert"
                    :title="parseGenerationError(failedAssetErrors[asset.id]!).detail"
                  >
                    {{ parseGenerationError(failedAssetErrors[asset.id]!).summary }}
                  </p>
                  <p class="asset-card-summary">
                    <span>{{ 1 + (asset.variants?.length || 0) }} {{ tr('个形象') }}</span>
                    <i aria-hidden="true" />
                    <span>{{ asset.description || tr('尚未填写{p0}描述', { p0: activeTabConfig.label }) }}</span>
                  </p>
                </div>
                <div class="asset-assistant-action" @click="batchSelectMode && handleAssetClick(asset, $event)">
                  <button
                    v-if="activeTab === 'character'"
                    type="button"
                    class="asset-voice-chip"
                    :class="{ 'has-voice': Boolean(assetVoiceName(asset)) }"
                    :disabled="batchSelectMode"
                    @click="openAssetDialog(asset)"
                  >
                    <Volume2 :size="13" aria-hidden="true" />
                    <span>{{ assetVoiceName(asset) || tr('未配置音色') }}</span>
                  </button>
                  <span v-else class="asset-type-meta">{{ 1 + (asset.variants?.length || 0) }} {{ tr('个形象') }}</span>
                  <AppButton variant="soft" size="xs" :disabled="batchSelectMode" :aria-label="tr('用助手修改{p0}', { p0: asset.canonical_name })" @click="workspaceShell?.editWithAssistant([{ target: { kind: 'asset', id: asset.id }, label: asset.canonical_name }])"><Bot :size="14" />{{ tr('用助手修改') }}</AppButton>
                </div>
                <button
                  v-if="batchSelectMode"
                  type="button"
                  class="asset-batch-check"
                  :class="{ 'is-checked': selectedBatchIds.has(asset.id) }"
                  role="checkbox"
                  :aria-checked="selectedBatchIds.has(asset.id)"
                  :aria-label="tr('选择{p0}', { p0: asset.canonical_name })"
                  :disabled="batchDeleting || mergingAssetIds.has(asset.id)"
                  @click.stop="toggleBatchAssetSelection(asset, $event)"
                >
                  <Check v-if="selectedBatchIds.has(asset.id)" :size="13" aria-hidden="true" />
                </button>
                <div v-else class="asset-card-actions" :aria-label="tr('资产操作')">
                  <AppButton class="asset-card-action" type="button" variant="ghost" size="xs" icon-only :data-tooltip="tr('编辑')" :title="tr('编辑')" :disabled="mergingAssetIds.has(asset.id)" :aria-label="tr('编辑{p0}', { p0: asset.canonical_name })" @click="openAssetDialog(asset)"><Pencil :size="14" /></AppButton>
                  <AppButton class="asset-card-action" type="button" variant="ghost" size="xs" icon-only :data-tooltip="tr('本地上传')" :title="tr('本地上传')" :disabled="mergingAssetIds.has(asset.id)" :aria-label="tr('为{p0}本地上传图片', { p0: asset.canonical_name })" @click="openAssetDialog(asset, 'upload')"><Upload :size="14" /></AppButton>
                  <AppButton class="asset-card-action is-danger" type="button" variant="ghost" size="xs" icon-only :data-tooltip="tr('删除')" :title="tr('删除')" :disabled="mergingAssetIds.has(asset.id)" :aria-label="tr('删除{p0}', { p0: asset.canonical_name })" @click="removeAsset(asset)"><Trash2 :size="14" /></AppButton>
                </div>
                <div
                  v-if="mergeHoverTargetId === asset.id"
                  :key="mergeProgressKey"
                  class="asset-merge-overlay"
                  aria-hidden="true"
                >
                  <span><MergeIcon :size="22" /></span>
                  <strong>{{ mergeArmedTargetId === asset.id ? tr('释放鼠标，立即合并') : tr('停留 2 秒准备合并') }}</strong>
                  <small>{{ mergeArmedTargetId === asset.id ? tr('保留较新资料，并继承双方图片') : tr('继续停留即可进入合并状态') }}</small>
                  <i />
                </div>
              </article>
            </div>
          </section>

          <div class="manual-stage-footer">
            <span>{{ tr('确认人物与场景设定后，继续制作本章分镜') }}</span>
            <AppButton class="manual-next-step" type="button" variant="dark" size="lg" @click="goToStoryboard">
              <Clapperboard :size="17" />{{ tr('前往分镜制作') }}
            </AppButton>
          </div>
        </div>

        <div
          class="manual-split-resizer"
          :class="{ 'is-collapsed': !showAssetDialog }"
          role="separator"
          aria-orientation="vertical"
          :tabindex="showAssetDialog ? 0 : -1"
          :aria-hidden="!showAssetDialog || undefined"
          :aria-label="tr('拖动调整左右面板宽度')"
          :title="tr('双击恢复默认分栏比例')"
          :aria-valuemin="MIN_SPLIT_PERCENT"
          :aria-valuemax="MAX_SPLIT_PERCENT"
          :aria-valuenow="Math.round(splitPercent)"
          @pointerdown="showAssetDialog && startSplitResize($event)"
          @keydown="showAssetDialog && onSplitKeydown($event)"
          @dblclick="showAssetDialog && resetSplitPercent()"
        >
          <span class="manual-split-resizer__grip" aria-hidden="true" />
        </div>

        <aside class="manual-right-pane" :aria-hidden="!showAssetDialog || undefined">
          <div class="manual-right-pane__inner">
            <AssetCreateDialog
              presentation="panel"
              :preview-assets="assets"
              :open="showAssetDialog"
              :kind="activeTab"
              :novel-id="projectId"
              :asset="editingAsset"
              :initial-variant-id="editingVariantId"
              :chapter-id="selectedChapter?.id"
              :chapter-number="selectedChapter?.number"
              :episode-numbers="chapters.map(item => item.number)"
              :initial-mode="assetDrawerMode"
              :mode-trigger="assetModeTrigger"
              :external-generating="Boolean(editingAsset && generatingAssetIds.has(editingAsset.id))"
              :can-prev-asset="canPrevAsset"
              :can-next-asset="canNextAsset"
              @close="closeAssetDialog"
              @created="addCreatedAsset"
              @saved="saveEditedAsset"
              @generation-started="trackAssetGeneration"
              @prev-asset="selectAdjacentAsset(-1)"
              @next-asset="selectAdjacentAsset(1)"
            />
          </div>
        </aside>
      </div>

      <Transition name="merge-ready">
        <aside v-if="mergeArmedTargetId && draggingAsset && mergeTargetAsset" class="asset-merge-ready" role="status" aria-live="assertive">
          <span><MergeIcon :size="20" /></span>
          <div>
            <strong>{{ tr('释放后合并至「') }}{{ mergeTargetAsset.canonical_name }}」</strong>
            <p>{{ tr('资料采用「') }}{{ mergeDataAsset?.canonical_name }}{{ tr('」的较新版本') }}<span v-if="mergeImageCount">{{ tr('，保留双方') }} {{ mergeImageCount }} {{ tr('张图片') }}</span></p>
          </div>
        </aside>
      </Transition>

      <ChapterAssetReuseDialog
        v-if="showChapterAssetPicker && selectedChapter"
        :chapter="selectedChapter"
        :chapters="chapters"
        :asset-type="activeTabConfig.type"
        :type-label="activeTabConfig.label"
        @close="showChapterAssetPicker = false"
        @added="addReusedAsset"
      />

      <AssetBatchGenerateDialog
        :open="showBatchDialog"
        :assets="assets"
        :generating-ids="generatingAssetIds"
        :failed-ids="failedAssetIds"
        :submitting="batchGenerating"
        :generating-targets="generatingTargets"
        :failed-targets="failedTargets"
        :waiting-targets="waitingTargets"
        @close="showBatchDialog = false"
        @generate="batchGenerateAssets"
      />
    </ShortDramaWorkspaceShell>
  </main>
</template>

<style scoped>
.stage-actions { display: flex; align-items: flex-start; justify-content: center; flex-wrap: wrap; gap: 8px; max-inline-size: 100%; }
.manual-page { min-height: 100%; color: var(--app-text); background: var(--app-canvas); }
.project-name-line { display: flex; align-items: center; gap: 5px; min-height: 25px; }
.project-name-line strong { max-width: 360px; overflow: hidden; font-size: 14px; text-overflow: ellipsis; white-space: nowrap; }
.project-name-line button { display: grid; place-items: center; color: var(--app-text-muted); background: transparent; }
.project-name-line input { width: min(320px,45vw); height: 30px; padding: 0 9px; color: var(--app-text); border: 1px solid var(--app-accent); border-radius: 7px; background: var(--app-surface); outline: none; font: inherit; }

.manual-split-shell {
  display: flex;
  align-items: stretch;
  width: 100%;
  height: calc(100dvh - var(--short-drama-header-height, 72px));
  min-height: 0;
  overflow: hidden;
  background: var(--app-canvas);
  container: manual-split-shell / inline-size;
}
.manual-split-shell.is-resizing {
  cursor: col-resize;
  user-select: none;
}
.manual-left-pane {
  display: flex;
  flex: 1 1 0%;
  flex-direction: column;
  min-width: 260px;
  min-height: 0;
  height: 100%;
  overflow: hidden;
  container: manual-left-pane / inline-size;
}
.manual-right-pane {
  flex: 0 0 0px;
  width: 0px;
  min-width: 0;
  min-height: 0;
  height: 100%;
  overflow: hidden;
  opacity: 0;
  pointer-events: none;
  background: var(--app-surface);
  transition:
    flex-basis .32s cubic-bezier(.22, 1, .36, 1),
    width .32s cubic-bezier(.22, 1, .36, 1),
    opacity .24s ease;
  will-change: flex-basis, width, opacity;
}
.manual-split-shell.is-split-open .manual-right-pane {
  flex-basis: calc(var(--manual-right-pane-width, 40%) - 10px);
  width: calc(var(--manual-right-pane-width, 40%) - 10px);
  opacity: 1;
  pointer-events: auto;
}
.manual-right-pane__inner {
  width: max(300px, calc(var(--manual-right-pane-percent, 40) * 1cqi - 10px));
  min-width: 0;
  height: 100%;
  min-height: 0;
  transform: translateX(24px);
  transition: transform .32s cubic-bezier(.22, 1, .36, 1);
  container: manual-right-pane / inline-size;
}
.manual-split-shell.is-split-open .manual-right-pane__inner {
  transform: translateX(0);
}
.manual-split-resizer {
  position: relative;
  display: grid;
  flex: 0 0 10px;
  place-items: center;
  width: 10px;
  height: 100%;
  overflow: hidden;
  outline: none;
  background: var(--app-canvas);
  cursor: col-resize;
  touch-action: none;
  transition:
    flex-basis .32s cubic-bezier(.22, 1, .36, 1),
    width .32s cubic-bezier(.22, 1, .36, 1),
    opacity .2s ease;
}
.manual-split-resizer.is-collapsed {
  flex-basis: 0px;
  width: 0px;
  opacity: 0;
  pointer-events: none;
}
.manual-split-shell.is-resizing .manual-right-pane,
.manual-split-shell.is-resizing .manual-right-pane__inner,
.manual-split-shell.is-resizing .manual-split-resizer {
  transition: none !important;
}
.manual-split-resizer::before {
  position: absolute;
  top: 0;
  bottom: 0;
  left: 50%;
  width: 1px;
  background: var(--app-border);
  content: '';
  transform: translateX(-50%);
  transition: background-color .16s ease, width .16s ease;
}
.manual-split-resizer__grip {
  position: relative;
  z-index: 1;
  width: 4px;
  height: 40px;
  border-radius: 999px;
  background: var(--app-border-strong);
  transition: background-color .16s ease, height .16s ease, box-shadow .16s ease;
}
.manual-split-resizer:hover::before,
.manual-split-resizer:focus-visible::before,
.manual-split-shell.is-resizing .manual-split-resizer::before {
  width: 2px;
  background: var(--app-accent);
}
.manual-split-resizer:hover .manual-split-resizer__grip,
.manual-split-resizer:focus-visible .manual-split-resizer__grip,
.manual-split-shell.is-resizing .manual-split-resizer__grip {
  height: 56px;
  background: var(--app-accent);
  box-shadow: 0 0 0 3px var(--app-accent-soft);
}

.manual-workspace {
  flex: 1 1 0;
  min-height: 0;
  overflow-y: auto;
  padding: 20px 24px 28px;
}
.asset-skill-picker { width: auto; max-inline-size: 100%; text-align: start; }
.asset-toolbar { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 12px 20px; min-height: 46px; }
.asset-toolbar-heading { display: flex; flex: 1 0 auto; max-inline-size: 100%; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px 16px; }
.asset-toolbar nav { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; }
.asset-toolbar nav button { position: relative; display: flex; align-items: center; gap: 6px; height: 38px; color: var(--app-text-secondary); background: transparent; font-size: 15px; font-weight: 700; }
.asset-toolbar nav button::after { position: absolute; right: 6px; bottom: 0; left: 6px; height: 2px; border-radius: 2px; background: var(--app-accent); content: ''; opacity: 0; transform: scaleX(.6); transition: .18s ease; }
.asset-toolbar nav button.is-active { color: var(--app-accent); }
.asset-toolbar nav button.is-active::after { opacity: 1; transform: scaleX(1); }
.asset-summary { display: flex; min-width: 0; flex-wrap: wrap; align-items: center; gap: 8px; color: var(--app-text-muted); font-size: 12px; }
.asset-summary span { display: flex; align-items: center; gap: 4px; white-space: nowrap; }
.asset-chapter-controls { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.asset-summary .chapter-context { color: var(--app-accent); font-weight: 700; }
.asset-scope-switch { display: inline-flex; align-items: center; gap: 2px; padding: 2px; border: 1px solid var(--app-border); border-radius: 10px; background: var(--app-surface-muted); }
.asset-scope-switch button { min-height: 27px; padding: 0 9px; color: var(--app-text-secondary); border-radius: 7px; }
.asset-scope-switch button.is-active { color: var(--app-accent); background: var(--app-surface); box-shadow: 0 2px 7px rgb(45 49 72 / 8%); }
.asset-summary > i { width: 1px; height: 13px; background: var(--app-border); }
.asset-summary strong { color: var(--app-text); }
.generating-summary-dot { width: 6px; height: 6px; border-radius: 999px; background: var(--app-accent); box-shadow: 0 0 0 0 rgb(104 106 245 / 32%); animation: generation-pulse 1.6s ease-out infinite; }

.asset-search-bar {
  display: flex;
  align-items: center;
  gap: 8px;
  min-height: 38px;
  margin-top: 14px;
  padding: 0 8px 0 12px;
  border: 1px solid var(--app-border);
  border-radius: 10px;
  background: var(--app-surface);
  transition: border-color .16s ease, box-shadow .16s ease;
}
.asset-search-bar:focus-within {
  border-color: var(--app-accent);
  box-shadow: 0 0 0 3px var(--app-accent-soft);
}
.asset-search-bar.is-batch-mode {
  border-color: color-mix(in srgb, var(--creation-danger) 36%, var(--app-border));
}
.asset-search-bar.is-batch-mode:focus-within {
  border-color: var(--app-accent);
}
.asset-search-bar__field {
  display: flex;
  flex: 1 1 0;
  align-items: center;
  gap: 8px;
  min-width: 120px;
  height: 36px;
}
.asset-search-bar__icon {
  flex-shrink: 0;
  color: var(--app-text-muted);
}
.asset-search-bar__input {
  flex: 1 1 0;
  min-width: 0;
  height: 100%;
  padding: 0;
  border: 0;
  outline: none;
  color: var(--app-text);
  background: transparent;
  font: inherit;
  font-size: 13px;
}
.asset-search-bar__input::placeholder {
  color: var(--app-text-muted);
}
.asset-search-bar__input::-webkit-search-cancel-button {
  display: none;
}
.asset-search-bar__divider {
  width: 1px;
  height: 16px;
  flex-shrink: 0;
  background: var(--app-border);
}
.asset-batch-toggle {
  flex-shrink: 0;
  color: var(--app-text-secondary);
}
.asset-search-bar :deep(.asset-batch-toggle.app-button--ghost:hover:not(:disabled)),
.asset-search-bar :deep(.asset-batch-toggle.app-button--ghost:focus-visible) {
  color: var(--creation-danger);
  background: color-mix(in srgb, var(--creation-danger) 10%, transparent);
}
.asset-batch-actions {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  flex-shrink: 0;
}
.asset-batch-count {
  padding: 0 6px;
  color: var(--app-text-secondary);
  font-size: 12px;
  font-weight: 600;
  white-space: nowrap;
}

.extraction-task-status { display: grid; grid-template-columns: 38px minmax(0, 1fr) auto; align-items: center; gap: 12px; margin-top: 14px; padding: 13px 15px; border: 1px solid var(--app-border); border-radius: 12px; color: var(--app-text-secondary); background: var(--app-surface); }
.extraction-task-status > span { display: grid; width: 38px; height: 38px; place-items: center; border-radius: 10px; color: var(--app-accent); background: var(--app-accent-soft); }
.extraction-task-status > [role="status"] { display: grid; min-width: 0; gap: 3px; overflow-wrap: anywhere; }
.extraction-status-actions { display: flex; align-items: center; gap: 6px; }
@media (max-width: 600px) {
  .extraction-task-status { grid-template-columns: 38px minmax(0, 1fr); }
  .extraction-status-actions { grid-column: 2; justify-content: flex-start; flex-wrap: wrap; }
}
.extraction-task-status strong { color: var(--app-text); font-size: 12px; }
.extraction-task-status p { margin: 0; font-size: 11px; line-height: 1.5; }
.extraction-task-status small { overflow: hidden; color: var(--app-text-muted); font-size: 9px; text-overflow: ellipsis; white-space: nowrap; }
.extraction-task-status.is-running { border-color: color-mix(in srgb, var(--app-accent) 32%, var(--app-border)); background: color-mix(in srgb, var(--app-accent-soft) 40%, var(--app-surface)); }
.extraction-task-status.is-running > span svg { animation: spin .8s linear infinite; }
.extraction-task-status.is-error { border-color: #f1cfd3; background: #fff7f8; }
.extraction-task-status.is-error > span { color: #bd5f6b; background: #fdebed; }

.workspace-state { display: flex; flex-direction: column; align-items: center; justify-content: center; min-height: min(420px, 55dvh); gap: 10px; color: var(--app-text-muted); text-align: center; }
.workspace-state span:not(.empty-icon) { margin-top: 4px; font-size: 13px; }
.empty-state .empty-icon { display: grid; place-items: center; width: 64px; height: 64px; color: var(--app-text-muted); border: 1px solid var(--app-border); border-radius: 20px; background: var(--app-surface); box-shadow: 0 10px 26px rgba(49,54,76,.06); }
.empty-state strong, .asset-search-empty strong { margin-top: 6px; color: var(--app-text-secondary); font-size: 14px; }
.empty-state p { margin: 0 0 8px; font-size: 12px; }

.asset-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(220px, 100%), 1fr)); gap: 14px; padding-top: 16px; }
.asset-card { position: relative; display: flex; flex-direction: column; overflow: hidden; border: 1px solid var(--app-border); border-radius: 14px; outline: 0; background: var(--app-surface); cursor: grab; transition: transform .2s cubic-bezier(.2,.72,.2,1), box-shadow .2s ease, border-color .2s ease, opacity .18s ease; }
.asset-card:active { cursor: grabbing; }
.asset-card:hover,.asset-card:focus-within { border-color: var(--app-border-strong); box-shadow: var(--app-shadow); transform: translateY(-2px); }
.asset-card.is-selected {
  border-color: var(--app-accent);
  box-shadow: 0 0 0 2px color-mix(in srgb, var(--app-accent) 24%, transparent), var(--app-shadow);
}
.asset-card.is-batch-mode {
  cursor: pointer;
}
.asset-card.is-batch-mode:active {
  cursor: pointer;
}
.asset-card.is-batch-checked {
  border-color: var(--creation-danger);
  box-shadow: 0 0 0 2px color-mix(in srgb, var(--creation-danger) 24%, transparent), var(--app-shadow);
}
.asset-card.is-batch-mode .asset-assistant-action {
  cursor: pointer;
}
.asset-card.is-batch-mode .asset-voice-chip:disabled {
  opacity: .55;
  pointer-events: none;
}
.asset-card.is-batch-mode .asset-assistant-action :deep(.app-button:disabled) {
  pointer-events: none;
}
.asset-batch-check {
  position: absolute;
  top: 8px;
  right: 8px;
  z-index: 4;
  display: grid;
  width: 24px;
  height: 24px;
  place-items: center;
  padding: 0;
  border: 1.5px solid var(--app-border-strong);
  border-radius: 7px;
  outline: 0;
  color: transparent;
  background: var(--app-surface-raised);
  box-shadow: 0 4px 12px rgb(20 22 28 / 16%);
  backdrop-filter: blur(8px);
  cursor: pointer;
  transition: border-color .16s ease, background-color .16s ease, color .16s ease, transform .14s ease;
}
.asset-batch-check:hover:not(:disabled),
.asset-card.is-batch-mode:hover .asset-batch-check:not(.is-checked):not(:disabled) {
  border-color: var(--creation-danger);
}
.asset-batch-check:focus-visible {
  border-color: var(--creation-danger);
  box-shadow: 0 0 0 3px color-mix(in srgb, var(--creation-danger) 26%, transparent);
}
.asset-batch-check.is-checked {
  border-color: #c94a58;
  color: #fff;
  background: #c94a58;
}
.asset-batch-check:disabled {
  opacity: .45;
  cursor: not-allowed;
}
.asset-card.is-drag-source { opacity: .38; transform: scale(.985); }
.asset-card.is-merge-target { border-color: var(--app-accent); box-shadow: 0 0 0 3px var(--app-accent-soft),var(--app-shadow); transform: translateY(-2px); }
.asset-card.is-merging { pointer-events: none; opacity: .62; }
.asset-card-open { display: block; width: 100%; padding: 0; border: 0; outline: 0; color: inherit; background: transparent; text-align: left; cursor: pointer; }
.asset-card-open:focus-visible { box-shadow: inset 0 0 0 3px color-mix(in srgb,var(--app-accent) 38%,transparent); }
.asset-visual { position: relative; display: grid; width: 100%; aspect-ratio: 16 / 9; place-items: center; overflow: hidden; color: var(--app-text-secondary); background: var(--app-surface-muted); }
.asset-visual.is-empty > svg { transform: translateY(-12px); }
.asset-visual.is-generating { color: var(--app-accent); background: color-mix(in srgb,var(--app-accent-soft) 55%,var(--app-surface-muted)); }
.asset-visual.is-generating::before { position: absolute; inset: 0; background: linear-gradient(105deg,transparent 28%,color-mix(in srgb,var(--app-surface-raised) 74%,transparent) 48%,transparent 68%); content: ''; transform: translateX(-100%); animation: generation-shimmer 1.8s ease-in-out infinite; }
.asset-visual img { width: 100%; height: 100%; object-fit: cover; }
.asset-visual::after { position: absolute; inset: 0; pointer-events: none; background: linear-gradient(180deg,transparent 48%,rgb(24 27 34 / 18%) 64%,rgb(20 22 28 / 94%) 100%); content: ''; opacity: 0; transition: opacity .24s ease; }
.asset-visual.is-empty::after { background: linear-gradient(180deg,transparent 42%,color-mix(in srgb,var(--app-surface) 76%,transparent) 66%,var(--app-surface) 100%); opacity: 1; }
.asset-generating-placeholder { position: relative; z-index: 1; display: grid; place-items: center; gap: 6px; text-align: center; }
.asset-generating-placeholder > span { display: grid; width: 42px; height: 42px; place-items: center; border: 1px solid var(--app-border); border-radius: 14px; background: var(--app-surface-raised); box-shadow: var(--app-shadow); }
.asset-generating-placeholder svg { animation: spin 1s linear infinite; }
.asset-generating-placeholder strong { color: var(--app-accent); font-size: 12px; }
.asset-generating-placeholder small { color: var(--app-text-secondary); font-size: 10px; }
.asset-state-badge { position: absolute; top: 8px; left: 8px; z-index: 2; box-shadow: 0 5px 14px rgba(43,46,80,.08); }
.asset-state-badge.is-running svg { animation: spin .8s linear infinite; }
.asset-pending-variants-badge {
  position: absolute;
  bottom: 8px;
  left: 50%;
  z-index: 3;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  max-width: calc(100% - 20px);
  padding: 4px 10px;
  border-radius: 999px;
  color: #fff;
  background: rgb(20 22 28 / 78%);
  backdrop-filter: blur(6px);
  font-size: 11px;
  font-weight: 600;
  white-space: nowrap;
  transform: translateX(-50%);
  transition: opacity .18s ease;
}
.asset-pending-variants-badge::before {
  width: 6px;
  height: 6px;
  border-radius: 999px;
  background: #f5a524;
  content: '';
}
.asset-card:hover .asset-pending-variants-badge,
.asset-card:focus-within .asset-pending-variants-badge {
  opacity: 0;
}
.asset-card-info { position: absolute; right: 0; bottom: 0; left: 0; z-index: 2; display: grid; gap: 4px; padding: 24px 12px 10px; color: #f7f8fb; opacity: 0; transform: translateY(10px); transition: opacity .22s ease,transform .26s cubic-bezier(.2,.72,.2,1); text-shadow: 0 1px 2px rgb(0 0 0 / 48%); }
.asset-card-info strong { overflow: hidden; color: #f7f8fb; font-size: 12px; font-weight: 750; text-overflow: ellipsis; white-space: nowrap; }
.asset-card-info p { margin: 0; color: #e1e4eb; font-size: 10px; font-weight: 500; line-height: 1.45; }
.asset-visual.is-empty .asset-card-info { color: var(--app-text); opacity: 1; text-shadow: none; transform: translateY(0); }
.asset-visual.is-empty .asset-card-info :is(strong,p) { color: var(--app-text); }
.asset-visual.is-empty .asset-card-info p { color: var(--app-text-secondary); }

.asset-card-body {
  display: grid;
  gap: 5px;
  padding: 10px 12px 6px;
  cursor: pointer;
}
.asset-card-title {
  overflow: hidden;
  color: var(--app-text);
  font-size: 13px;
  font-weight: 700;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.asset-card-summary {
  display: -webkit-box;
  margin: 0;
  min-height: 34px;
  overflow: hidden;
  color: var(--app-text-muted);
  font-size: 11px;
  line-height: 1.55;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
}
.asset-card-summary > i {
  display: inline-block;
  width: 1px;
  height: 10px;
  margin: 0 6px;
  vertical-align: -1px;
  background: var(--app-border-strong);
}

.asset-card-actions { position: absolute; top: 8px; right: 8px; z-index: 4; display: flex; flex-direction: row-reverse; gap: 5px; opacity: 0; pointer-events: none; transform: translateX(12px); transition: opacity .18s ease,transform .24s cubic-bezier(.2,.72,.2,1); }
.asset-card .asset-card-actions :deep(.asset-card-action.app-button--ghost) { position: relative; width: 30px; height: 30px; color: var(--app-text); border: 1px solid var(--app-border-strong); border-radius: 9px; background: var(--app-surface-raised); box-shadow: 0 6px 16px rgb(36 39 54 / 18%); backdrop-filter: blur(9px); transform: translateX(7px); transition: color .16s ease,background .16s ease,transform .22s cubic-bezier(.2,.72,.2,1); }
.asset-card .asset-card-actions :deep(.asset-card-action.app-button--ghost:hover),.asset-card .asset-card-actions :deep(.asset-card-action.app-button--ghost:focus-visible) { color: var(--app-accent); background: var(--app-surface); }
.asset-card .asset-card-actions :deep(.asset-card-action.is-danger:hover),.asset-card .asset-card-actions :deep(.asset-card-action.is-danger:focus-visible) { color: #d65d6d; }
.asset-card-action::after { position: absolute; top: 38px; left: 50%; width: max-content; max-width: 120px; padding: 5px 7px; border-radius: 6px; color: #fff; background: rgb(42 45 54 / 92%); content: attr(data-tooltip); font-size: 9px; line-height: 1; opacity: 0; pointer-events: none; transform: translate(-50%,-4px); transition: opacity .14s ease,transform .14s ease; white-space: nowrap; }
.asset-card-action:hover::after,.asset-card-action:focus-visible::after { opacity: 1; transform: translate(-50%,0); }
.asset-card-action:nth-child(2) { transition-delay: .025s; }
.asset-card-action:nth-child(3) { transition-delay: .05s; }
.asset-card-action:nth-child(4) { transition-delay: .075s; }
.asset-card:hover .asset-visual::after,.asset-card:has(:focus-visible) .asset-visual::after,.asset-card:hover .asset-card-info,.asset-card:has(:focus-visible) .asset-card-info { opacity: 1; }
.asset-card:hover .asset-card-info,.asset-card:has(:focus-visible) .asset-card-info,.asset-card:hover .asset-card-actions,.asset-card:focus-within .asset-card-actions { transform: translate(0); }
.asset-card:hover .asset-card-actions,.asset-card:focus-within .asset-card-actions { opacity: 1; pointer-events: auto; }
.asset-card:hover .asset-card-action,.asset-card:focus-within .asset-card-action { transform: translateX(0); }
.asset-merge-overlay { position: absolute; inset: 0; z-index: 5; display: flex; align-items: center; justify-content: center; flex-direction: column; gap: 7px; padding: 18px; color: var(--app-text); background: var(--app-surface-raised); text-align: center; }
.asset-merge-overlay > span { display: grid; width: 44px; height: 44px; place-items: center; color: var(--app-accent); border: 1px solid var(--app-border-strong); border-radius: 14px; background: var(--app-accent-soft); }
.asset-merge-overlay strong { font-size: 13px; }
.asset-merge-overlay small { color: var(--app-text-muted); font-size: 10px; }
.asset-merge-overlay > i { position: absolute; right: 0; bottom: 0; left: 0; height: 3px; background: var(--app-accent); transform-origin: left; animation: merge-hold-progress 2s linear both; }
.asset-card.is-merge-armed .asset-merge-overlay { color: var(--app-accent); background: var(--app-accent-soft); }
.asset-card.is-merge-armed .asset-merge-overlay > i { animation: none; transform: scaleX(1); }
.asset-merge-ready { position: fixed; top: 88px; right: 24px; z-index: 42; display: grid; grid-template-columns: 40px minmax(0,1fr); align-items: center; gap: 11px; width: min(380px,calc(100vw - 32px)); padding: 12px 14px; color: var(--app-text); border: 1px solid var(--app-border-strong); border-radius: 13px; background: var(--app-surface-raised); box-shadow: var(--app-shadow); }
.asset-merge-ready > span { display: grid; width: 40px; height: 40px; place-items: center; color: var(--app-accent); border-radius: 11px; background: var(--app-accent-soft); }
.asset-merge-ready strong { font-size: 12px; }
.asset-merge-ready p { margin: 3px 0 0; color: var(--app-text-muted); font-size: 10px; line-height: 1.45; }
.merge-ready-enter-active,.merge-ready-leave-active { transition: opacity .16s ease,transform .16s ease; }
.merge-ready-enter-from,.merge-ready-leave-to { opacity: 0; transform: translateY(-7px); }
.manual-stage-footer { flex-shrink: 0; display: flex; flex-wrap: wrap; justify-content: flex-end; align-items: center; gap: 12px; padding: 12px 24px; border-top: 1px solid var(--app-border); background: var(--app-surface-raised); }
.manual-stage-footer > span { margin-right: auto; color: var(--app-text-secondary); font-size: 12px; }
.manual-next-step { display: flex; align-items: center; gap: 8px; border-radius: 12px; }
.asset-assistant-action { margin-top: auto; display: flex; align-items: center; justify-content: space-between; gap: 8px; padding: 6px 12px 11px; background: var(--app-surface); cursor: default; }
.asset-voice-chip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  min-width: 0;
  max-width: 58%;
  height: 26px;
  padding: 0 9px;
  border: 1px solid var(--app-border);
  border-radius: 8px;
  color: var(--app-text-secondary);
  background: var(--app-surface-muted);
  font: inherit;
  font-size: 11px;
  font-weight: 600;
  cursor: pointer;
  transition: border-color .16s ease, color .16s ease, background-color .16s ease;
}
.asset-voice-chip > span {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.asset-voice-chip.has-voice {
  color: var(--app-accent);
  border-color: color-mix(in srgb, var(--app-accent) 28%, var(--app-border));
  background: var(--app-accent-soft);
}
.asset-voice-chip:hover,
.asset-voice-chip:focus-visible {
  border-color: var(--app-accent);
  color: var(--app-accent);
}
.asset-type-meta {
  min-width: 0;
  overflow: hidden;
  color: var(--app-text-muted);
  font-size: 11px;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.asset-assistant-action > button { flex-shrink: 0; }

@container manual-left-pane (max-width: 560px) {
  .manual-workspace { padding: 14px 16px 20px; }
  .asset-toolbar { gap: 10px; }
  .asset-summary { width: 100%; }
  .asset-search-bar.is-batch-mode {
    flex-wrap: wrap;
    padding-top: 4px;
    padding-bottom: 6px;
  }
  .asset-search-bar.is-batch-mode .asset-search-bar__divider {
    display: none;
  }
  .asset-search-bar.is-batch-mode .asset-batch-actions {
    width: 100%;
    justify-content: flex-end;
    padding-top: 4px;
    border-top: 1px solid var(--app-border);
  }
  .manual-stage-footer { padding: 10px 16px; }
  .manual-stage-footer > span { display: none; }
}
@container creation-workspace (max-width: 760px) {
  .manual-split-shell {
    flex-direction: column;
    height: auto;
    overflow: visible;
  }
  .manual-left-pane {
    min-width: 0;
    height: auto;
    overflow: visible;
  }
  .manual-right-pane,
  .manual-split-shell.is-split-open .manual-right-pane {
    flex-basis: auto;
    width: 100%;
    height: auto;
    overflow: visible;
  }
  .manual-split-shell:not(.is-split-open) .manual-right-pane {
    height: 0;
    overflow: hidden;
  }
  .manual-right-pane__inner {
    width: 100%;
    height: auto;
    transform: none;
  }
  .manual-split-shell.is-split-open .manual-right-pane {
    border-top: 1px solid var(--app-border);
  }
  .manual-split-resizer {
    display: none;
  }
}

.is-spinning { animation: spin .8s linear infinite; }
.asset-card-error {
  margin: 4px 0 4px;
  padding: 5px 8px;
  border-radius: 8px;
  border: 1px solid color-mix(in srgb, var(--app-danger, #dc2626) 24%, transparent);
  background: color-mix(in srgb, var(--app-danger, #dc2626) 7%, var(--app-surface));
  color: var(--app-danger, #dc2626);
  font-size: 12px;
  line-height: 1.45;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  overflow-wrap: anywhere;
}
:root[data-app-theme='dark'] .asset-card-error {
  border-color: color-mix(in srgb, #f87171 28%, transparent);
  background: color-mix(in srgb, #ef4444 12%, var(--app-surface));
  color: #fca5a5;
}
@keyframes spin { to { transform: rotate(360deg); } }
@keyframes generation-shimmer { 55%,100% { transform: translateX(100%); } }
@keyframes generation-pulse { 70%,100% { box-shadow: 0 0 0 7px rgb(104 106 245 / 0%); } }
@keyframes merge-hold-progress { from { transform: scaleX(0); } to { transform: scaleX(1); } }

@media (max-width: 900px) {
  .manual-split-shell {
    flex-direction: column;
    height: auto;
    overflow: visible;
  }
  .manual-left-pane {
    min-width: 0;
    height: auto;
    overflow: visible;
  }
  .manual-right-pane,
  .manual-split-shell.is-split-open .manual-right-pane {
    flex-basis: auto;
    width: 100%;
    height: auto;
    overflow: visible;
  }
  .manual-split-shell:not(.is-split-open) .manual-right-pane {
    height: 0;
    overflow: hidden;
  }
  .manual-right-pane__inner {
    width: 100%;
    height: auto;
    transform: none;
  }
  .manual-split-shell.is-split-open .manual-right-pane {
    border-top: 1px solid var(--app-border);
  }
  .manual-split-resizer {
    display: none;
  }
  .manual-workspace { padding: 16px 16px 28px; }
  .asset-toolbar { align-items: flex-start; flex-direction: column; gap: 8px; }
  .asset-toolbar-heading { align-self: stretch; }
  .asset-summary { width: 100%; overflow-x: auto; padding-bottom: 4px; }
  .asset-grid { grid-template-columns: 1fr; }
  .asset-merge-ready { top: auto; right: 16px; bottom: 78px; }
}
@media (prefers-reduced-motion: reduce) {
  .asset-visual.is-generating::before,.asset-generating-placeholder svg,.generating-summary-dot { animation: none; }
  .asset-visual.is-generating::before { opacity: .3; transform: none; }
  .asset-merge-overlay > i { animation-timing-function: steps(4,end); }
  .asset-card,.asset-card-info,.asset-card-actions,.asset-card-action,.asset-card-action::after,.asset-visual::after,.manual-right-pane,.manual-right-pane__inner,.manual-split-resizer { transition-duration: .01ms; }
}
</style>
