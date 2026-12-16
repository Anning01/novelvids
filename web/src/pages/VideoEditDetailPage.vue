<script setup lang="ts">
import { computed, getCurrentInstance, inject, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { routeLocationKey, routerKey } from 'vue-router'
import {
  ArrowLeft,
  Bot,
  Captions,
  ChevronsLeftRight,
  Coins,
  Columns2,
  Download,
  Eraser,
  FileText,
  GripHorizontal,
  Maximize2,
  Minimize2,
  RefreshCcw,
  RotateCcw,
  Sparkles,
  SplitSquareHorizontal,
  Volume2,
  ZoomIn,
  ZoomOut,
} from 'lucide-vue-next'
import AppBadge from '@/components/AppBadge.vue'
import AppButton from '@/components/AppButton.vue'
import AppSelect from '@/components/AppSelect.vue'
import AppThemeToggle from '@/components/AppThemeToggle.vue'
import { api, mediaUrl, statusLabel } from '@/api'
import { money } from '@/features/billing/recordDisplay'
import {
  erasureKindLabel,
  erasureTaskStatusLabel,
  isErasureTaskActive,
  isErasureTaskDraft,
} from '@/features/projects/projectDisplay'
import VideoEditAgentPanel from '@/features/video-erasure/VideoEditAgentPanel.vue'
import { describeErasureParamsSummary } from '@/features/video-erasure/erasureRegions'
import { tr } from '@/i18n'
import { notice } from '@/shared/notice'
import { projectDate } from '@/shared/projectOverview'
import { useStableMediaUrl } from '@/shared/stableMediaUrl'
import { TaskStatusEnum, type ErasureKind, type ErasureTaskItem, type SeedAudioOutputFormat } from '@/types'

type CompareMode = 'overlay' | 'side-by-side'
type AudioSource = 'result' | 'source'

const DEFAULT_PROMPT_PANE_PERCENT = 44
const EXPANDED_PROMPT_PANE_PERCENT = 64
const MIN_PROMPT_PANE_PERCENT = 28
const MAX_PROMPT_PANE_PERCENT = 68

const injectedRoute = inject(routeLocationKey, null)
const injectedRouter = inject(routerKey, null)
const fallbackRouter = getCurrentInstance()?.appContext.config.globalProperties.$router as
  | {
      push: (to: string | { path: string; query?: Record<string, string> }) => Promise<unknown> | unknown
      replace?: (to: string | { path: string; query?: Record<string, string> }) => Promise<unknown> | unknown
    }
  | undefined
const router = injectedRouter ?? fallbackRouter

const routeTaskId = computed(() => {
  const raw = injectedRoute?.params?.taskId
  const value = Array.isArray(raw) ? raw[0] : raw
  return typeof value === 'string' ? value : ''
})

const currentTask = ref<ErasureTaskItem | null>(null)
const versions = ref<ErasureTaskItem[]>([])
const loading = ref(true)
const loadError = ref('')
const downloading = ref(false)

// Audio workbench & right-side Creation Agent collaboration state
const assistantOpen = ref(true)
const agentRunning = ref(false)
const editableAudioPrompt = ref('')
const editableOutputFormat = ref<SeedAudioOutputFormat>('wav')
const editableSampleRate = ref<number>(48000)
const draftSaving = ref(false)
const draftSaved = ref(false)
const startingAudioTask = ref(false)
const promptTextareaRef = ref<HTMLTextAreaElement | null>(null)
const detailStageRef = ref<HTMLElement | null>(null)
const promptPanePercent = ref(DEFAULT_PROMPT_PANE_PERCENT)
const isDraggingPromptPane = ref(false)
let syncedEditorTaskId = ''
let draftSaveTimer: ReturnType<typeof setTimeout> | null = null

// Stage comparison controls
const compareMode = ref<CompareMode>('overlay')
const splitPercent = ref(50)
const zoom = ref(1)
const panX = ref(0)
const panY = ref(0)
const isDraggingSplit = ref(false)
const isPanning = ref(false)

// Native HTML5 video refs & active A/B audio track
const videoARef = ref<HTMLVideoElement | null>(null)
const videoBRef = ref<HTMLVideoElement | null>(null)
const overlayBoxRef = ref<HTMLDivElement | null>(null)
const audioSource = ref<AudioSource>('result')

let loadRevision = 0
let pollTimer: ReturnType<typeof setInterval> | null = null
let panOrigin = { startX: 0, startY: 0, baseX: 0, baseY: 0 }
let syncDriving = false
let syncingMute = false

const hasResultVideo = computed(() => Boolean(currentTask.value?.result_url))
const stableSourceVideoUrl = useStableMediaUrl(() => (
  currentTask.value?.source_url ? mediaUrl(currentTask.value.source_url) : ''
))
const stableResultVideoUrl = useStableMediaUrl(() => (
  currentTask.value?.result_url ? mediaUrl(currentTask.value.result_url) : ''
))
const stableSourcePosterUrl = useStableMediaUrl(() => (
  currentTask.value?.source_poster_url ? mediaUrl(currentTask.value.source_poster_url) : ''
))
const stableResultPosterUrl = useStableMediaUrl(() => (
  currentTask.value?.poster_url ? mediaUrl(currentTask.value.poster_url) : ''
))
const isDraftTask = computed(() => Boolean(currentTask.value && isErasureTaskDraft(currentTask.value)))
const isAudioKind = computed(() => currentTask.value?.kind === 'enhance_audio')
const isTaskRunning = computed(() => Boolean(currentTask.value && isErasureTaskActive(currentTask.value)))
const anyVersionRunning = computed(() => (
  isTaskRunning.value || versions.value.some(item => isErasureTaskActive(item))
))

const audioFormatSelectOptions = computed(() => [
  { value: 'wav', label: tr('WAV 无损') },
  { value: 'mp3', label: tr('MP3 通用') },
  { value: 'ogg_opus', label: tr('OGG 压缩') },
])

const audioSampleRateSelectOptions = computed(() => (
  [16000, 24000, 32000, 44100, 48000].map(rate => ({
    value: String(rate),
    label: `${Number((rate / 1000).toFixed(1))} kHz`,
  }))
))

const editableSampleRateString = computed({
  get: () => String(editableSampleRate.value),
  set: (val: string) => {
    const parsed = Number(val)
    if (Number.isFinite(parsed) && parsed > 0) {
      editableSampleRate.value = parsed
      scheduleAudioDraftSave()
    }
  },
})

const canConfirmStartAudio = computed(() => Boolean(
  isAudioKind.value
  && editableAudioPrompt.value.trim()
  && !agentRunning.value
  && !startingAudioTask.value
  && !isTaskRunning.value
))

const isPromptExpanded = computed(() => promptPanePercent.value >= 58)
const promptCharCount = computed(() => editableAudioPrompt.value.trim().length)

const promptWorkbenchStyle = computed(() => ({
  height: `${promptPanePercent.value}%`,
}))

const stageAspectCss = computed(() => {
  const t = currentTask.value
  const w = t?.result_width || t?.source_width || 16
  const h = t?.result_height || t?.source_height || 9
  return `${w > 0 ? w : 16} / ${h > 0 ? h : 9}`
})

const stageMaxWidthStyle = computed(() => {
  const t = currentTask.value
  const w = t?.result_width || t?.source_width || 16
  const h = t?.result_height || t?.source_height || 9
  const safeW = w > 0 ? w : 16
  const safeH = h > 0 ? h : 9
  const ratio = Number((safeW / safeH).toFixed(5))
  return {
    aspectRatio: `${safeW} / ${safeH}`,
    '--stage-aspect-ratio': `${safeW} / ${safeH}`,
    '--stage-aspect-num': String(ratio),
  }
})

const mediaTransformStyle = computed(() => ({
  transform: `translate3d(${panX.value}px, ${panY.value}px, 0) scale(${zoom.value})`,
}))

const sortedVersions = computed(() => {
  if (versions.value.length) return versions.value
  return currentTask.value ? [currentTask.value] : []
})

const activeVersionNumber = computed(() => {
  if (!currentTask.value) return 1
  if (currentTask.value.version_number) return currentTask.value.version_number
  const idx = sortedVersions.value.findIndex(item => item.id === currentTask.value?.id)
  return idx >= 0 ? idx + 1 : 1
})

const sourceSpecText = computed(() => {
  const t = currentTask.value
  if (!t) return ''
  return `${formatClock(t.source_duration_seconds)} · ${t.source_width}×${t.source_height}`
})

const resultSpecText = computed(() => {
  const t = currentTask.value
  if (!t) return ''
  if (!t.result_url) return stageLabel(t.stage, t.kind)
  const w = t.result_width || t.source_width
  const h = t.result_height || t.source_height
  const dur = t.result_duration_seconds || t.source_duration_seconds
  return `${formatClock(dur)} · ${w}×${h}`
})

const modelDisplay = computed(() => {
  const t = currentTask.value
  if (!t) return ''
  const cleaned = (t.model_name || '').trim()
  if (!cleaned) return erasureKindLabel(t.kind)
  if (/wenew|https?:\/\//i.test(cleaned)) {
    return t.kind === 'remove_watermark' ? tr('AI 视频去水印') : tr('AI 视频去字幕')
  }
  return cleaned
})

function kindIcon(kind: ErasureKind) {
  if (kind === 'remove_watermark') return Eraser
  if (kind === 'remove_subtitles') return Captions
  if (kind === 'enhance_video') return Sparkles
  return Volume2
}

function badgeTone(task: Pick<ErasureTaskItem, 'status' | 'stage'>): 'accent' | 'success' | 'danger' | 'neutral' {
  if (isErasureTaskDraft(task)) return 'neutral'
  if (task.status === TaskStatusEnum.COMPLETED) return 'success'
  if (task.status === TaskStatusEnum.FAILED) return 'danger'
  if (isErasureTaskActive(task)) return 'accent'
  return 'neutral'
}

function stageLabel(stage: string, kind?: ErasureKind): string {
  const map: Record<string, string> = {
    draft: tr('待确认提示词后启动合成'),
    queued: tr('排队等待处理…'),
    uploading: tr('正在上传媒体至处理节点…'),
    processing: kind === 'enhance_video'
      ? tr('AI 正在超分修复画面细节…')
      : kind === 'enhance_audio'
        ? tr('AI 正在生成并混音增强音轨…')
        : tr('AI 正在自动检测并消除…'),
    saving: tr('正在封装并保存结果成片…'),
    completed: tr('处理完成'),
    failed: tr('处理失败'),
  }
  return map[stage] || stage
}

function formatClock(seconds: number | null | undefined): string {
  const safe = Number.isFinite(seconds) && (seconds ?? 0) > 0 ? Number(seconds) : 0
  const whole = Math.floor(safe)
  const mins = Math.floor(whole / 60)
  const secs = whole % 60
  return `${String(mins).padStart(2, '0')}:${String(secs).padStart(2, '0')}`
}

function syncAudioMuteStates() {
  const a = videoARef.value
  const b = videoBRef.value
  syncingMute = true
  try {
    if (!hasResultVideo.value) {
      if (a) a.muted = false
      return
    }
    if (a) a.muted = audioSource.value !== 'source'
    if (b) b.muted = audioSource.value !== 'result'
  } finally {
    syncingMute = false
  }
}

watch([audioSource, hasResultVideo], () => {
  syncAudioMuteStates()
}, { flush: 'post' })

watch(hasResultVideo, async (ready, wasReady) => {
  if (!ready || wasReady) return
  audioSource.value = 'result'
  await nextTick()
  const a = videoARef.value
  const b = videoBRef.value
  if (b && a && Number.isFinite(a.currentTime) && a.currentTime > 0) {
    try { b.currentTime = a.currentTime } catch { /* ignore */ }
  }
  syncAudioMuteStates()
  if (a && !a.paused && b && b.paused) {
    await b.play().catch(() => undefined)
  }
})

watch(compareMode, async () => {
  const savedTime = videoARef.value?.currentTime || videoBRef.value?.currentTime || 0
  videoARef.value?.pause()
  videoBRef.value?.pause()
  await nextTick()
  syncAudioMuteStates()
  if (savedTime > 0) {
    if (videoARef.value) {
      try { videoARef.value.currentTime = savedTime } catch { /* ignore */ }
    }
    if (videoBRef.value) {
      try { videoBRef.value.currentTime = savedTime } catch { /* ignore */ }
    }
  }
})

function setZoom(next: number) {
  const clamped = Math.min(4, Math.max(1, Number(next.toFixed(2))))
  zoom.value = clamped
  if (clamped <= 1) {
    panX.value = 0
    panY.value = 0
  }
}

function resetZoom() {
  zoom.value = 1
  panX.value = 0
  panY.value = 0
}

function onZoomSliderInput(event: Event) {
  const raw = Number((event.target as HTMLInputElement).value)
  if (Number.isFinite(raw)) setZoom(raw)
}

function updateSplitFromClientX(clientX: number) {
  const el = overlayBoxRef.value
  if (!el) return
  const rect = el.getBoundingClientRect()
  if (rect.width <= 0) return
  const ratio = ((clientX - rect.left) / rect.width) * 100
  splitPercent.value = Math.min(98, Math.max(2, Number(ratio.toFixed(2))))
}

function startSplitDrag(event: PointerEvent) {
  event.preventDefault()
  event.stopPropagation()
  isDraggingSplit.value = true
  updateSplitFromClientX(event.clientX)
  window.addEventListener('pointermove', onGlobalPointerMove)
  window.addEventListener('pointerup', stopGlobalDrag)
  window.addEventListener('pointercancel', stopGlobalDrag)
}

function onSplitKeydown(event: KeyboardEvent) {
  if (event.key === 'ArrowLeft') {
    event.preventDefault()
    splitPercent.value = Math.max(2, splitPercent.value - 3)
  } else if (event.key === 'ArrowRight') {
    event.preventDefault()
    splitPercent.value = Math.min(98, splitPercent.value + 3)
  } else if (event.key === 'Home') {
    event.preventDefault()
    splitPercent.value = 50
  }
}

function startStagePan(event: PointerEvent) {
  if (zoom.value <= 1 || isDraggingSplit.value || event.button !== 0) return
  isPanning.value = true
  panOrigin = {
    startX: event.clientX,
    startY: event.clientY,
    baseX: panX.value,
    baseY: panY.value,
  }
  window.addEventListener('pointermove', onGlobalPointerMove)
  window.addEventListener('pointerup', stopGlobalDrag)
  window.addEventListener('pointercancel', stopGlobalDrag)
}

function togglePromptExpand() {
  promptPanePercent.value = isPromptExpanded.value
    ? DEFAULT_PROMPT_PANE_PERCENT
    : EXPANDED_PROMPT_PANE_PERCENT
}

function updatePromptPaneFromClientY(clientY: number) {
  const stageEl = detailStageRef.value
  if (!stageEl) return
  const rect = stageEl.getBoundingClientRect()
  if (rect.height <= 0) return
  const rawPct = ((rect.bottom - clientY) / rect.height) * 100
  promptPanePercent.value = Math.min(
    MAX_PROMPT_PANE_PERCENT,
    Math.max(MIN_PROMPT_PANE_PERCENT, Number(rawPct.toFixed(1))),
  )
}

function startPromptPaneDrag(event: PointerEvent) {
  if (event.button !== 0) return
  event.preventDefault()
  isDraggingPromptPane.value = true
  updatePromptPaneFromClientY(event.clientY)
  window.addEventListener('pointermove', onGlobalPointerMove)
  window.addEventListener('pointerup', stopGlobalDrag)
  window.addEventListener('pointercancel', stopGlobalDrag)
}

function onPromptResizerKeydown(event: KeyboardEvent) {
  if (event.key === 'ArrowUp') {
    event.preventDefault()
    promptPanePercent.value = Math.min(MAX_PROMPT_PANE_PERCENT, promptPanePercent.value + 4)
  } else if (event.key === 'ArrowDown') {
    event.preventDefault()
    promptPanePercent.value = Math.max(MIN_PROMPT_PANE_PERCENT, promptPanePercent.value - 4)
  } else if (event.key === 'Home') {
    event.preventDefault()
    promptPanePercent.value = DEFAULT_PROMPT_PANE_PERCENT
  }
}

function onGlobalPointerMove(event: PointerEvent) {
  if (isDraggingPromptPane.value) {
    updatePromptPaneFromClientY(event.clientY)
    return
  }
  if (isDraggingSplit.value) {
    updateSplitFromClientX(event.clientX)
    return
  }
  if (isPanning.value) {
    const maxOffset = Math.max(120, (zoom.value - 1) * 260)
    const nextX = panOrigin.baseX + (event.clientX - panOrigin.startX)
    const nextY = panOrigin.baseY + (event.clientY - panOrigin.startY)
    panX.value = Math.min(maxOffset, Math.max(-maxOffset, nextX))
    panY.value = Math.min(maxOffset, Math.max(-maxOffset, nextY))
  }
}

function stopGlobalDrag() {
  isDraggingPromptPane.value = false
  isDraggingSplit.value = false
  isPanning.value = false
  window.removeEventListener('pointermove', onGlobalPointerMove)
  window.removeEventListener('pointerup', stopGlobalDrag)
  window.removeEventListener('pointercancel', stopGlobalDrag)
}

function selectMediaCard(which: AudioSource) {
  if (which === 'source') {
    audioSource.value = 'source'
    syncAudioMuteStates()
    return
  }
  if (hasResultVideo.value) {
    audioSource.value = 'result'
    syncAudioMuteStates()
    return
  }
  if (isAudioKind.value && isDraftTask.value) {
    if (agentRunning.value) {
      notice.info(tr('右侧创作助手正在生成声音提示词，完成后确认即可合成音频增强版 B'))
    } else {
      promptTextareaRef.value?.focus()
      notice.info(tr('确认下方声音增强提示词无误后，点击「确认提示词，开始音频增强」即可合成增强版 B'))
    }
  }
}

function onOverlayVideoAPlay() {
  syncAudioMuteStates()
  const a = videoARef.value
  const b = videoBRef.value
  if (!hasResultVideo.value || !a || !b) return
  if (Math.abs((b.currentTime || 0) - (a.currentTime || 0)) > 0.08) {
    try { b.currentTime = a.currentTime || 0 } catch { /* ignore */ }
  }
  syncDriving = true
  void b.play().catch(() => undefined).finally(() => {
    syncDriving = false
  })
}

function onOverlayVideoAPause() {
  videoBRef.value?.pause()
}

function onOverlayVideoASyncTime() {
  const a = videoARef.value
  const b = videoBRef.value
  if (!hasResultVideo.value || !a || !b) return
  if (Math.abs((b.currentTime || 0) - (a.currentTime || 0)) > 0.14) {
    try { b.currentTime = a.currentTime } catch { /* ignore */ }
  }
}

function onOverlayVideoARateChange() {
  if (videoARef.value && videoBRef.value) {
    videoBRef.value.playbackRate = videoARef.value.playbackRate
  }
}

function onOverlayVideoAVolumeChange() {
  if (syncingMute) return
  const a = videoARef.value
  const b = videoBRef.value
  if (!a || !b || !hasResultVideo.value) return
  b.volume = a.volume
}

function onIndependentPanePlay(which: AudioSource) {
  if (syncDriving || compareMode.value !== 'side-by-side') return
  audioSource.value = which
  if (which === 'source') {
    if (videoARef.value) videoARef.value.muted = false
    if (videoBRef.value && !videoBRef.value.paused) videoBRef.value.pause()
  } else {
    if (videoBRef.value) videoBRef.value.muted = false
    if (videoARef.value && !videoARef.value.paused) videoARef.value.pause()
  }
}

function clearDraftSaveTimer() {
  if (draftSaveTimer) {
    clearTimeout(draftSaveTimer)
    draftSaveTimer = null
  }
}

function syncAudioEditorFromTask(task: ErasureTaskItem, force = false) {
  if (task.kind !== 'enhance_audio') return
  if (!force && syncedEditorTaskId === task.id) return
  syncedEditorTaskId = task.id
  clearDraftSaveTimer()
  draftSaved.value = false
  editableAudioPrompt.value = task.params?.prompt ?? ''
  editableOutputFormat.value = task.params?.output_format ?? 'wav'
  editableSampleRate.value = task.params?.sample_rate ?? 48000
  void nextTick(() => {
    if (promptTextareaRef.value) {
      promptTextareaRef.value.scrollTop = 0
    }
  })
}

function applyLocalAudioParamsPatch(promptText: string) {
  if (!currentTask.value || currentTask.value.kind !== 'enhance_audio') return
  currentTask.value = {
    ...currentTask.value,
    params: {
      ...(currentTask.value.params ?? {}),
      prompt: promptText,
      output_format: editableOutputFormat.value,
      sample_rate: editableSampleRate.value,
    },
  }
  const idx = versions.value.findIndex(v => v.id === currentTask.value?.id)
  if (idx >= 0 && currentTask.value) {
    versions.value.splice(idx, 1, currentTask.value)
  }
}

function scheduleAudioDraftSave() {
  clearDraftSaveTimer()
  const task = currentTask.value
  if (!task || task.kind !== 'enhance_audio' || !isErasureTaskDraft(task)) return
  draftSaved.value = false
  const targetTaskId = task.id
  draftSaveTimer = setTimeout(async () => {
    draftSaveTimer = null
    if (!currentTask.value || currentTask.value.id !== targetTaskId || !isErasureTaskDraft(currentTask.value)) return
    draftSaving.value = true
    try {
      const { data } = await api.patchErasureAudioDraft(targetTaskId, {
        prompt: editableAudioPrompt.value,
        output_format: editableOutputFormat.value,
        sample_rate: editableSampleRate.value,
      })
      if (currentTask.value?.id === targetTaskId) {
        currentTask.value = data
        const idx = versions.value.findIndex(v => v.id === targetTaskId)
        if (idx >= 0) versions.value.splice(idx, 1, data)
        draftSaved.value = true
      }
    } catch {
      // Non-blocking autosave; final prompt is sent explicitly on Start
    } finally {
      draftSaving.value = false
    }
  }, 450)
}

function onManualPromptInput(event: Event) {
  editableAudioPrompt.value = (event.target as HTMLTextAreaElement).value
  applyLocalAudioParamsPatch(editableAudioPrompt.value)
  scheduleAudioDraftSave()
}

function onOutputFormatChange(nextFormat: string) {
  editableOutputFormat.value = nextFormat as SeedAudioOutputFormat
  applyLocalAudioParamsPatch(editableAudioPrompt.value)
  scheduleAudioDraftSave()
}

function onAgentUpdatePrompt(nextPrompt: string, fromStream = false) {
  editableAudioPrompt.value = nextPrompt
  applyLocalAudioParamsPatch(nextPrompt)
  if (fromStream) {
    void nextTick(() => {
      const el = promptTextareaRef.value
      if (el) el.scrollTop = el.scrollHeight
    })
  } else {
    draftSaved.value = true
    void nextTick(() => {
      const el = promptTextareaRef.value
      if (el) el.scrollTop = 0
    })
  }
}

async function confirmAndStartAudioTask() {
  const task = currentTask.value
  if (!task || !canConfirmStartAudio.value) return
  clearDraftSaveTimer()
  startingAudioTask.value = true
  try {
    const wasDraft = isErasureTaskDraft(task)
    const { data: started } = await api.startErasureAudioTask(task.id, {
      model_config_id: task.model_config_id ?? undefined,
      prompt: editableAudioPrompt.value.trim(),
      output_format: editableOutputFormat.value,
      sample_rate: editableSampleRate.value,
    })
    currentTask.value = started
    syncedEditorTaskId = started.id
    const existingIdx = versions.value.findIndex(v => v.id === started.id)
    if (existingIdx >= 0) {
      versions.value.splice(existingIdx, 1, started)
    } else {
      versions.value = [...versions.value, started]
      if (router?.replace) {
        await router.replace(`/video-edit/${started.id}`)
      }
    }
    syncPolling()
    notice.success(
      wasDraft
        ? tr('已确认提示词并开始音频增强合成')
        : tr('已基于最新提示词创建新版本 V{p0} 并开始合成', { p0: started.version_number ?? sortedVersions.value.length }),
    )
  } catch (error) {
    notice.error(error instanceof Error ? error.message : tr('启动音频增强失败'))
  } finally {
    startingAudioTask.value = false
  }
}

function stopPolling() {
  if (pollTimer) {
    clearInterval(pollTimer)
    pollTimer = null
  }
}

function syncPolling() {
  if (anyVersionRunning.value) {
    if (!pollTimer) {
      pollTimer = setInterval(() => {
        if (routeTaskId.value) void loadTaskBundle(routeTaskId.value, true)
      }, 2500)
    }
  } else {
    stopPolling()
  }
}

async function loadTaskBundle(taskId: string, background = false) {
  if (!taskId) return
  const rev = ++loadRevision
  if (!background) {
    loading.value = true
    loadError.value = ''
  }
  try {
    const [detailRes, versionsRes] = await Promise.all([
      api.erasureTask(taskId),
      api.erasureTaskVersions(taskId).catch(() => ({ code: 0, message: 'ok', data: [] as ErasureTaskItem[] })),
    ])
    if (rev !== loadRevision) return
    currentTask.value = detailRes.data
    versions.value = versionsRes.data.length ? versionsRes.data : [detailRes.data]
    syncAudioEditorFromTask(detailRes.data, !background)
    loadError.value = ''
    syncPolling()
  } catch (error) {
    if (rev !== loadRevision) return
    if (!background) {
      loadError.value = error instanceof Error ? error.message : tr('详情加载失败')
    }
  } finally {
    if (rev === loadRevision && !background) {
      loading.value = false
    }
  }
}

async function selectVersion(item: ErasureTaskItem) {
  if (item.id === currentTask.value?.id) return
  videoARef.value?.pause()
  videoBRef.value?.pause()
  currentTask.value = item
  syncAudioEditorFromTask(item, true)
  if (router?.replace) {
    await router.replace(`/video-edit/${item.id}`)
  } else if (router) {
    await router.push(`/video-edit/${item.id}`)
  }
}

async function goBack() {
  if (router) {
    await router.push({ path: '/projects', query: { source: 'erasure' } })
  }
}

async function reEditFromCurrentConfig() {
  if (!currentTask.value || !router) return
  await router.push({
    path: '/create/video-edit',
    query: {
      from: currentTask.value.id,
      kind: currentTask.value.kind,
    },
  })
}

function buildDownloadFilename(task: ErasureTaskItem): string {
  const stem = task.source_filename.replace(/\.[^.]+$/, '') || 'video'
  if (task.kind === 'remove_watermark') return `${stem}-no-watermark.mp4`
  if (task.kind === 'remove_subtitles') return `${stem}-no-subtitles.mp4`
  if (task.kind === 'enhance_video') {
    const res = String(task.params?.resolution || '1080p').toLowerCase()
    return `${stem}-enhanced-${res}.mp4`
  }
  return `${stem}-audio-enhanced.mp4`
}

async function downloadCurrentResult() {
  const task = currentTask.value
  if (!task?.result_url || downloading.value) return
  downloading.value = true
  try {
    await api.downloadErasureVideo(task.id, buildDownloadFilename(task))
  } catch (error) {
    notice.error(error instanceof Error ? error.message : tr('下载失败'))
  } finally {
    downloading.value = false
  }
}

watch(routeTaskId, nextId => {
  if (nextId && nextId !== currentTask.value?.id) {
    videoARef.value?.pause()
    videoBRef.value?.pause()
    void loadTaskBundle(nextId)
  }
})

onMounted(() => {
  if (routeTaskId.value) {
    void loadTaskBundle(routeTaskId.value)
  } else {
    loading.value = false
    loadError.value = tr('未指定视频编辑任务')
  }
})

onBeforeUnmount(() => {
  loadRevision += 1
  clearDraftSaveTimer()
  stopPolling()
  stopGlobalDrag()
})
</script>

<template>
  <main class="video-edit-detail" :aria-label="tr('视频编辑前后对比详情')">
    <!-- Top Workbench Header -->
    <header class="detail-header">
      <div class="detail-header__left">
        <button
          type="button"
          class="detail-back-btn"
          data-test="detail-back"
          :aria-label="tr('返回我的创作')"
          @click="goBack"
        >
          <ArrowLeft :size="18" />
        </button>
        <div class="detail-header__titles">
          <h1>
            {{ currentTask
              ? `${erasureKindLabel(currentTask.kind)} · ${isDraftTask ? tr('提示词与效果工作台') : tr('效果对比')}`
              : tr('视频效果对比') }}
          </h1>
          <div v-if="currentTask" class="detail-header__sub">
            <span class="detail-filename" :title="currentTask.source_filename">{{ currentTask.source_filename }}</span>
            <AppBadge size="sm" :tone="badgeTone(currentTask)">{{ erasureTaskStatusLabel(currentTask, statusLabel) }}</AppBadge>
            <span class="detail-version-pill">V{{ activeVersionNumber }}</span>
          </div>
        </div>
      </div>

      <div class="detail-header__actions">
        <AppButton
          v-if="isAudioKind"
          variant="soft"
          size="sm"
          :active="assistantOpen"
          data-test="toggle-agent-panel"
          :aria-pressed="assistantOpen"
          @click="assistantOpen = !assistantOpen"
        >
          <Bot :size="15" />{{ tr('创作助手') }}
        </AppButton>
        <AppButton
          v-if="currentTask"
          variant="secondary"
          size="sm"
          data-test="header-reedit-btn"
          @click="reEditFromCurrentConfig"
        >
          <RotateCcw :size="14" />{{ tr('基于此配置重新编辑') }}
        </AppButton>
        <AppButton
          v-if="currentTask?.result_url"
          variant="primary"
          size="sm"
          data-test="download-result-btn"
          :loading="downloading"
          @click="downloadCurrentResult"
        >
          <Download :size="14" />{{ tr('下载成片') }}
        </AppButton>
        <AppThemeToggle placement="topbar" />
      </div>
    </header>

    <!-- Loading / Error States -->
    <section v-if="loading && !currentTask" class="detail-state" role="status">
      <RefreshCcw class="spin" :size="22" />
      <span>{{ tr('正在加载视频对比详情与历史版本…') }}</span>
    </section>

    <section v-else-if="loadError && !currentTask" class="detail-state is-error" role="alert">
      <strong>{{ loadError }}</strong>
      <div class="detail-state__actions">
        <AppButton variant="secondary" size="sm" @click="goBack">{{ tr('返回我的创作') }}</AppButton>
        <AppButton v-if="routeTaskId" variant="primary" size="sm" @click="loadTaskBundle(routeTaskId)">{{ tr('重新加载') }}</AppButton>
      </div>
    </section>

    <!-- Main Split Workbench (Left: A/B Media, Versions & Parameters | Center: Stage & Audio Prompt | Right: Creation Agent) -->
    <div
      v-else-if="currentTask"
      class="detail-body"
      :class="{ 'is-with-agent': isAudioKind && assistantOpen }"
    >
      <aside class="detail-sidebar" :aria-label="tr('对比版本与配置参数')">
        <!-- A / B Source vs Result Media Summary (Reference Image Style, No Upload Box) -->
        <section class="sidebar-section">
          <h2 class="sidebar-section__title">{{ tr('对比媒体') }}</h2>
          <div class="media-pair-list">
            <button
              type="button"
              class="media-pair-card"
              :class="{ 'is-active': !hasResultVideo || audioSource === 'source' }"
              data-test="media-card-a"
              @click="selectMediaCard('source')"
            >
              <div class="media-pair-card__thumb">
                <span class="media-tag is-a">A</span>
                <img
                  v-if="currentTask.source_poster_thumbnail_url || currentTask.source_poster_url || currentTask.poster_thumbnail_url"
                  :src="mediaUrl((currentTask.source_poster_thumbnail_url || currentTask.source_poster_url || currentTask.poster_thumbnail_url)!)"
                  alt=""
                />
                <span v-else class="media-pair-card__placeholder">{{ tr('原片') }}</span>
              </div>
              <div class="media-pair-card__info">
                <strong :title="currentTask.source_filename">{{ tr('原片') }} · {{ currentTask.source_filename }}</strong>
                <small>{{ sourceSpecText }}</small>
              </div>
            </button>

            <button
              type="button"
              class="media-pair-card"
              :class="{
                'is-active': hasResultVideo && audioSource === 'result',
                'is-pending': !hasResultVideo,
              }"
              data-test="media-card-b"
              @click="selectMediaCard('result')"
            >
              <div class="media-pair-card__thumb">
                <span class="media-tag is-b">B</span>
                <img
                  v-if="currentTask.poster_thumbnail_url || currentTask.poster_url || currentTask.source_poster_thumbnail_url"
                  :src="mediaUrl((currentTask.poster_thumbnail_url || currentTask.poster_url || currentTask.source_poster_thumbnail_url)!)"
                  alt=""
                />
                <span v-else class="media-pair-card__placeholder">V{{ activeVersionNumber }}</span>
              </div>
              <div class="media-pair-card__info">
                <strong>V{{ activeVersionNumber }} · {{ erasureKindLabel(currentTask.kind) }}</strong>
                <small>{{ resultSpecText }}</small>
              </div>
            </button>
          </div>
        </section>

        <!-- Version History List -->
        <section class="sidebar-section">
          <div class="sidebar-section__head">
            <h2 class="sidebar-section__title">{{ tr('版本列表') }}</h2>
            <span class="sidebar-count">{{ tr('共 {p0} 版', { p0: sortedVersions.length }) }}</span>
          </div>
          <div class="version-list" role="listbox" :aria-label="tr('生成版本列表')">
            <button
              v-for="(ver, idx) in sortedVersions"
              :key="ver.id"
              type="button"
              role="option"
              class="version-item"
              :class="{ 'is-selected': ver.id === currentTask.id }"
              :aria-selected="ver.id === currentTask.id"
              :data-version-id="ver.id"
              @click="selectVersion(ver)"
            >
              <div class="version-item__top">
                <span class="version-item__badge">V{{ ver.version_number ?? (idx + 1) }}</span>
                <span class="version-item__kind">
                  <component :is="kindIcon(ver.kind)" :size="12" aria-hidden="true" />
                  {{ erasureKindLabel(ver.kind) }}
                </span>
                <AppBadge size="sm" :tone="badgeTone(ver)">{{ erasureTaskStatusLabel(ver, statusLabel) }}</AppBadge>
              </div>
              <p class="version-item__summary">{{ describeErasureParamsSummary(ver.params, tr, ver.kind) }}</p>
              <div class="version-item__foot">
                <time :datetime="ver.created_at">{{ projectDate(ver.created_at) }}</time>
                <span>{{ money(ver.actual_cost ?? ver.estimated_cost ?? 0) }}</span>
              </div>
            </button>
          </div>
        </section>

        <!-- Configuration Parameters Snapshot -->
        <section class="sidebar-section">
          <h2 class="sidebar-section__title">{{ tr('当前版本参数') }}</h2>
          <dl class="param-list">
            <div class="param-row">
              <dt>{{ tr('处理模式') }}</dt>
              <dd>{{ erasureKindLabel(currentTask.kind) }}</dd>
            </div>
            <div class="param-row">
              <dt>{{ tr('处理模型') }}</dt>
              <dd>{{ modelDisplay }}</dd>
            </div>
            <div v-if="currentTask.kind === 'enhance_video'" class="param-row">
              <dt>{{ tr('目标清晰度') }}</dt>
              <dd>{{ String(currentTask.params?.resolution || '1080p').toUpperCase() }}</dd>
            </div>
            <div v-else-if="currentTask.kind === 'enhance_audio'" class="param-row">
              <dt>{{ tr('输出音轨规格') }}</dt>
              <dd>
                {{ currentTask.params?.output_format === 'ogg_opus' ? 'OGG' : String(currentTask.params?.output_format || 'wav').toUpperCase() }}
                <template v-if="currentTask.params?.sample_rate"> · {{ Number((currentTask.params.sample_rate / 1000).toFixed(1)) }} kHz</template>
              </dd>
            </div>
            <div v-else class="param-row">
              <dt>{{ tr('识别配置') }}</dt>
              <dd>{{ describeErasureParamsSummary(currentTask.params, tr, currentTask.kind) }}</dd>
            </div>
            <div class="param-row">
              <dt>{{ tr('分辨率变化') }}</dt>
              <dd>
                {{ currentTask.source_width }}×{{ currentTask.source_height }}
                <template v-if="currentTask.result_width && currentTask.result_height">
                  → {{ currentTask.result_width }}×{{ currentTask.result_height }}
                </template>
              </dd>
            </div>
            <div class="param-row">
              <dt>{{ tr('视频时长') }}</dt>
              <dd>{{ currentTask.source_duration_seconds.toFixed(2) }} {{ tr('秒') }}</dd>
            </div>
            <div class="param-row">
              <dt>{{ tr('任务费用') }}</dt>
              <dd class="is-cost">
                <Coins :size="12" aria-hidden="true" />
                {{ currentTask.actual_cost != null ? `${tr('实扣')} ${money(currentTask.actual_cost)}` : `${tr('预估')} ${money(currentTask.estimated_cost)}` }}
              </dd>
            </div>
          </dl>

          <div v-if="currentTask.kind === 'enhance_audio'" class="prompt-snapshot" data-test="audio-prompt-snapshot">
            <span>{{ tr('声音增强提示词') }}</span>
            <p>{{ editableAudioPrompt || currentTask.params?.prompt || tr('待右侧创作助手生成提示词…') }}</p>
          </div>
        </section>

        <div class="sidebar-cta">
          <AppButton
            variant="primary"
            size="md"
            block
            data-test="sidebar-reedit-btn"
            @click="reEditFromCurrentConfig"
          >
            <RotateCcw :size="15" />{{ tr('基于此配置重新编辑') }}
          </AppButton>
          <small>{{ tr('将自动复制原视频与当前参数回到编辑页，微调后可生成新版本') }}</small>
        </div>
      </aside>

      <!-- Right Comparison Stage -->
      <section
        ref="detailStageRef"
        class="detail-stage"
        :class="{
          'is-audio-split': isAudioKind,
          'is-resizing-prompt': isDraggingPromptPane,
        }"
        :aria-label="tr('生成前后画面与音轨对比')"
      >
        <!-- Single-Row Compact Stage Toolbar: Compare Mode + Inline Step/Progress + A/B Audio Switch + Zoom -->
        <div class="stage-toolbar">
          <div class="stage-toolbar__left">
            <div class="compare-mode-group" role="tablist" :aria-label="tr('对比模式')">
              <button
                type="button"
                role="tab"
                class="compare-mode-btn"
                :class="{ 'is-active': compareMode === 'overlay' }"
                :aria-selected="compareMode === 'overlay'"
                data-compare-mode="overlay"
                :disabled="!hasResultVideo"
                @click="compareMode = 'overlay'"
              >
                <SplitSquareHorizontal :size="14" />
                <span>{{ tr('重叠对比') }}</span>
              </button>
              <button
                type="button"
                role="tab"
                class="compare-mode-btn"
                :class="{ 'is-active': compareMode === 'side-by-side' }"
                :aria-selected="compareMode === 'side-by-side'"
                data-compare-mode="side-by-side"
                :disabled="!hasResultVideo"
                @click="compareMode = 'side-by-side'"
              >
                <Columns2 :size="14" />
                <span>{{ tr('独立对比') }}</span>
              </button>
            </div>

            <span
              v-if="!hasResultVideo && isTaskRunning"
              class="toolbar-status-pill is-running"
              role="status"
              aria-live="polite"
            >
              <RefreshCcw class="spin" :size="11" aria-hidden="true" />
              <span>{{ stageLabel(currentTask.stage, currentTask.kind) }}</span>
              <strong>{{ currentTask.progress }}%</strong>
            </span>

            <span
              v-else-if="!hasResultVideo && isAudioKind && isDraftTask"
              class="toolbar-status-pill"
              :class="{ 'is-ready': canConfirmStartAudio }"
              data-test="draft-step-banner"
              role="status"
              aria-live="polite"
            >
              <span class="toolbar-step-tag">
                {{ agentRunning || !editableAudioPrompt.trim() ? tr('步骤 1 / 2') : tr('步骤 2 / 2') }}
              </span>
              <span>
                {{ agentRunning
                  ? tr('生成提示词中…')
                  : editableAudioPrompt.trim()
                    ? tr('提示词就绪，确认下方后合成 B')
                    : tr('待填写提示词') }}
              </span>
            </span>
          </div>

          <div class="stage-toolbar__right">
            <div
              v-if="hasResultVideo || isAudioKind"
              class="audio-switch-group"
              role="group"
              :aria-label="tr('试听音轨切换')"
            >
              <button
                type="button"
                class="audio-switch-btn"
                :class="{ 'is-active': !hasResultVideo || audioSource === 'source' }"
                data-audio-source="source"
                @click="audioSource = 'source'"
              >
                {{ tr('原片音轨 A') }}
              </button>
              <button
                type="button"
                class="audio-switch-btn"
                :class="{ 'is-active': hasResultVideo && audioSource === 'result' }"
                data-audio-source="result"
                :disabled="!hasResultVideo"
                @click="hasResultVideo && (audioSource = 'result')"
              >
                {{ hasResultVideo
                  ? tr('成片音轨 B')
                  : isTaskRunning
                    ? tr('增强音轨 B · 合成中')
                    : tr('增强音轨 B · 待合成') }}
              </button>
            </div>

            <div class="zoom-controls" :aria-label="tr('画面缩放')">
              <button
                type="button"
                class="zoom-icon-btn"
                data-test="zoom-out"
                :disabled="zoom <= 1"
                :aria-label="tr('缩小画面')"
                @click="setZoom(zoom - 0.25)"
              >
                <ZoomOut :size="14" />
              </button>
              <input
                type="range"
                class="zoom-slider"
                data-test="zoom-slider"
                min="1"
                max="4"
                step="0.05"
                :value="zoom"
                :aria-label="tr('缩放比例')"
                @input="onZoomSliderInput"
              />
              <button
                type="button"
                class="zoom-icon-btn"
                data-test="zoom-in"
                :disabled="zoom >= 4"
                :aria-label="tr('放大画面')"
                @click="setZoom(zoom + 0.25)"
              >
                <ZoomIn :size="14" />
              </button>
              <button
                type="button"
                class="zoom-reset-btn"
                :class="{ 'is-active': zoom === 1 }"
                data-test="zoom-reset"
                :title="tr('恢复 1:1 原始比例')"
                @click="resetZoom"
              >
                <Maximize2 v-if="zoom > 1" :size="12" />
                <span>1:1</span>
              </button>
            </div>
          </div>
        </div>

        <!-- Center Video Comparison Viewport -->
        <div class="stage-viewport">
          <!-- Failed Task Banner -->
          <div v-if="currentTask.status === TaskStatusEnum.FAILED" class="stage-status-card is-failed" role="alert">
            <strong>{{ tr('当前版本处理失败') }}</strong>
            <p>{{ currentTask.error_message || tr('处理未成功完成，本次任务未扣除任何费用。') }}</p>
            <AppButton variant="primary" size="sm" @click="reEditFromCurrentConfig">
              <RotateCcw :size="14" />{{ tr('基于此配置重新编辑') }}
            </AppButton>
          </div>

          <!-- Comparison Canvas (Native HTML5 Video Controls!) -->
          <div
            v-else
            class="compare-stage-card"
            :class="{
              'is-side-by-side': hasResultVideo && compareMode === 'side-by-side',
              'is-zoomed': zoom > 1,
              'is-panning': isPanning,
            }"
            @pointerdown="startStagePan"
          >
            <!-- Single or Overlay Stacked Frame -->
            <div
              v-if="!hasResultVideo || compareMode === 'overlay'"
              ref="overlayBoxRef"
              class="overlay-frame"
              :style="stageMaxWidthStyle"
            >
              <!-- Layer A: Original Video (Native HTML5 Controls) -->
              <div class="compare-layer is-layer-a">
                <div class="compare-media-transform" :style="mediaTransformStyle">
                  <video
                    ref="videoARef"
                    class="compare-video is-interactive"
                    controls
                    playsinline
                    preload="auto"
                    :poster="stableSourcePosterUrl || undefined"
                    :src="stableSourceVideoUrl"
                    @loadedmetadata="syncAudioMuteStates"
                    @play="onOverlayVideoAPlay"
                    @pause="onOverlayVideoAPause"
                    @seeking="onOverlayVideoASyncTime"
                    @seeked="onOverlayVideoASyncTime"
                    @timeupdate="onOverlayVideoASyncTime"
                    @ratechange="onOverlayVideoARateChange"
                    @volumechange="onOverlayVideoAVolumeChange"
                    @ended="onOverlayVideoAPause"
                  />
                </div>
              </div>

              <!-- Layer B: Processed Result Video (Clipped to right side of splitPercent, synced with native A controls) -->
              <div
                v-if="hasResultVideo"
                class="compare-layer is-layer-b"
                data-test="overlay-layer-b"
                :style="{ clipPath: `inset(0 0 0 ${splitPercent}%)` }"
              >
                <div class="compare-media-transform" :style="mediaTransformStyle">
                  <video
                    ref="videoBRef"
                    class="compare-video"
                    controls
                    tabindex="-1"
                    playsinline
                    preload="auto"
                    :poster="stableResultPosterUrl || undefined"
                    :src="stableResultVideoUrl"
                    @loadedmetadata="syncAudioMuteStates"
                  />
                </div>
              </div>

              <span class="corner-badge is-top-left">A · {{ tr('原片') }}</span>
              <span v-if="hasResultVideo" class="corner-badge is-top-right">B · V{{ activeVersionNumber }} {{ tr('成片') }}</span>

              <!-- Draggable Split Wipe Divider (< | >) -->
              <div
                v-if="hasResultVideo"
                class="split-divider"
                :style="{ left: `${splitPercent}%` }"
                data-test="split-handle"
                role="slider"
                tabindex="0"
                :aria-label="tr('拖动对比分割线')"
                :aria-valuemin="2"
                :aria-valuemax="98"
                :aria-valuenow="Math.round(splitPercent)"
                @pointerdown="startSplitDrag"
                @keydown="onSplitKeydown"
              >
                <span class="split-divider__line" />
                <span class="split-divider__knob">
                  <ChevronsLeftRight :size="16" />
                </span>
              </div>
            </div>

            <!-- Side-by-Side Independent Comparison Mode (Native HTML5 Controls) -->
            <div
              v-else
              class="side-by-side-grid"
              data-test="side-by-side-grid"
            >
              <div class="side-pane">
                <div class="side-pane__frame" :style="{ aspectRatio: stageAspectCss }">
                  <div class="compare-media-transform" :style="mediaTransformStyle">
                    <video
                      ref="videoARef"
                      class="compare-video is-interactive"
                      controls
                      playsinline
                      preload="auto"
                      :poster="stableSourcePosterUrl || undefined"
                      :src="stableSourceVideoUrl"
                      @play="onIndependentPanePlay('source')"
                    />
                  </div>
                  <span class="corner-badge is-top-left">A · {{ tr('原片') }} ({{ currentTask.source_width }}×{{ currentTask.source_height }})</span>
                </div>
              </div>

              <div class="side-pane">
                <div class="side-pane__frame" :style="{ aspectRatio: stageAspectCss }">
                  <div class="compare-media-transform" :style="mediaTransformStyle">
                    <video
                      ref="videoBRef"
                      class="compare-video is-interactive"
                      controls
                      playsinline
                      preload="auto"
                      :poster="stableResultPosterUrl || undefined"
                      :src="stableResultVideoUrl"
                      @play="onIndependentPanePlay('result')"
                      @loadedmetadata="syncAudioMuteStates"
                    />
                  </div>
                  <span class="corner-badge is-top-left is-accent">
                    B · V{{ activeVersionNumber }} {{ tr('成片') }} ({{ currentTask.result_width || currentTask.source_width }}×{{ currentTask.result_height || currentTask.source_height }})
                  </span>
                </div>
              </div>
            </div>
          </div>
        </div>

        <!-- Vertical Draggable Splitter Between Video Preview & Audio Prompt Studio -->
        <div
          v-if="isAudioKind"
          class="prompt-pane-resizer"
          :class="{ 'is-dragging': isDraggingPromptPane }"
          data-test="prompt-pane-resizer"
          role="separator"
          aria-orientation="horizontal"
          tabindex="0"
          :title="tr('上下拖动调整视频与提示词空间比例（双击切换放大）')"
          :aria-label="tr('上下拖动调整视频与提示词空间比例')"
          :aria-valuemin="MIN_PROMPT_PANE_PERCENT"
          :aria-valuemax="MAX_PROMPT_PANE_PERCENT"
          :aria-valuenow="Math.round(promptPanePercent)"
          @pointerdown="startPromptPaneDrag"
          @dblclick="togglePromptExpand"
          @keydown="onPromptResizerKeydown"
        >
          <span class="prompt-pane-resizer__grip">
            <GripHorizontal :size="14" aria-hidden="true" />
          </span>
        </div>

        <!-- Center Audio Prompt Studio Workbench (Spacious Resizable Split Pane) -->
        <section
          v-if="isAudioKind"
          class="audio-prompt-workbench"
          :class="{ 'is-resizing': isDraggingPromptPane }"
          :style="promptWorkbenchStyle"
          data-test="detail-audio-workbench"
          :aria-label="tr('声音增强提示词编辑与确认合成')"
        >
          <div class="audio-prompt-card">
            <div class="audio-prompt-card__head">
              <div class="audio-prompt-workbench__title">
                <span class="audio-prompt-icon" aria-hidden="true">
                  <FileText :size="14" />
                </span>
                <strong>{{ tr('声音增强提示词') }}</strong>
                <span v-if="agentRunning" class="audio-sync-pill is-running" role="status">
                  <RefreshCcw class="spin" :size="11" aria-hidden="true" />
                  {{ tr('右侧助手正在分析画面并生成提示词…') }}
                </span>
                <span v-else-if="draftSaving" class="audio-sync-pill">
                  {{ tr('正在保存草稿…') }}
                </span>
                <span v-else-if="draftSaved" class="audio-sync-pill is-saved">
                  {{ tr('已自动保存') }}
                </span>
                <span v-else class="audio-sync-pill">
                  {{ tr('可直接编辑，或在右侧对话微调') }}
                </span>
                <span class="audio-char-count" data-test="audio-prompt-char-count">
                  {{ promptCharCount }} / 4000
                </span>
              </div>

              <div class="audio-prompt-workbench__specs">
                <div class="audio-spec-field">
                  <span class="audio-spec-field__label">{{ tr('格式') }}</span>
                  <AppSelect
                    :model-value="editableOutputFormat"
                    density="compact"
                    class="audio-spec-select"
                    :options="audioFormatSelectOptions"
                    :ariaLabel="tr('输出音轨格式')"
                    :disabled="isTaskRunning || startingAudioTask"
                    @update:model-value="onOutputFormatChange"
                  />
                </div>
                <div class="audio-spec-field">
                  <span class="audio-spec-field__label">{{ tr('采样率') }}</span>
                  <AppSelect
                    v-model="editableSampleRateString"
                    density="compact"
                    class="audio-spec-select"
                    :options="audioSampleRateSelectOptions"
                    :ariaLabel="tr('采样率')"
                    :disabled="isTaskRunning || startingAudioTask"
                  />
                </div>
                <button
                  type="button"
                  class="prompt-expand-btn"
                  :class="{ 'is-active': isPromptExpanded }"
                  data-test="toggle-prompt-expand"
                  :aria-pressed="isPromptExpanded"
                  :title="isPromptExpanded ? tr('还原默认上下比例') : tr('放大提示词编辑空间')"
                  @click="togglePromptExpand"
                >
                  <Minimize2 v-if="isPromptExpanded" :size="13" aria-hidden="true" />
                  <Maximize2 v-else :size="13" aria-hidden="true" />
                  <span>{{ isPromptExpanded ? tr('还原比例') : tr('放大编辑区') }}</span>
                </button>
              </div>
            </div>

            <div class="audio-prompt-card__body">
              <textarea
                ref="promptTextareaRef"
                :value="editableAudioPrompt"
                class="audio-workbench-textarea"
                data-test="detail-audio-prompt"
                maxlength="4000"
                :readonly="agentRunning || startingAudioTask || isTaskRunning"
                :placeholder="agentRunning
                  ? tr('右侧创作助手正在读取视频画面并生成具体声音增强提示词…')
                  : tr('在此查看或手动微调具体声音增强提示词（包含对白保留、环境底声、动作拟音与空间声场细节），也可在右侧创作助手中输入修改要求…')"
                @input="onManualPromptInput"
              />
            </div>

            <div class="audio-prompt-card__foot">
              <div class="audio-prompt-workbench__note">
                <template v-if="isDraftTask">
                  <span class="audio-fee-chip">{{ tr('合成前不扣费') }}</span>
                  <span>
                    {{ tr('预估合成费') }} <strong>{{ money(currentTask.estimated_cost) }}</strong>
                    · {{ tr('确认上方提示词无误后再启动音频增强合成') }}
                  </span>
                </template>
                <template v-else>
                  <span>
                    {{ tr('修改上方提示词后可直接生成新版本对比试听') }}
                    · {{ tr('预估每版') }} <strong>{{ money(currentTask.estimated_cost) }}</strong>
                  </span>
                </template>
              </div>

              <AppButton
                variant="primary"
                size="md"
                data-test="confirm-start-audio-btn"
                :disabled="!canConfirmStartAudio"
                :loading="startingAudioTask"
                @click="confirmAndStartAudioTask"
              >
                <Sparkles v-if="!startingAudioTask" :size="15" />
                <span>
                  {{ isDraftTask
                    ? tr('确认提示词，开始音频增强')
                    : isTaskRunning
                      ? tr('音频增强合成中…')
                      : tr('以当前提示词生成新版本 V{p0}', { p0: sortedVersions.length + 1 }) }}
                </span>
              </AppButton>
            </div>
          </div>
        </section>
      </section>

      <!-- Right Creation Agent Panel (Short-Drama Style Bidirectional Collaboration) -->
      <VideoEditAgentPanel
        v-if="isAudioKind && assistantOpen"
        :task="currentTask"
        :current-prompt="editableAudioPrompt"
        :disabled="startingAudioTask || isTaskRunning"
        :auto-start-initial="true"
        @close="assistantOpen = false"
        @update:current-prompt="onAgentUpdatePrompt"
        @running-change="agentRunning = $event"
      />
    </div>
  </main>
</template>

<style scoped>
.video-edit-detail {
  display: flex;
  flex-direction: column;
  height: 100vh;
  min-height: 600px;
  overflow: hidden;
  color: var(--app-text);
  background: var(--app-canvas);
}

.detail-header {
  display: flex;
  flex: 0 0 auto;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  min-height: 44px;
  padding: 4px 14px;
  border-bottom: 1px solid var(--app-border);
  background: var(--app-surface);
}

.detail-header__left {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
}

.detail-back-btn {
  display: grid;
  flex: 0 0 auto;
  width: 30px;
  height: 30px;
  place-items: center;
  border: 1px solid var(--app-border);
  border-radius: 8px;
  color: var(--app-text-secondary);
  background: var(--app-surface-muted);
  cursor: pointer;
  transition: color .15s ease, border-color .15s ease, background-color .15s ease;
}
.detail-back-btn:hover {
  color: var(--app-text);
  border-color: var(--app-border-strong);
  background: var(--app-surface-hover);
}
.detail-back-btn:focus-visible {
  outline: 2px solid var(--app-accent);
  outline-offset: 1px;
}

.detail-header__titles {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}
.detail-header__titles h1 {
  flex: 0 0 auto;
  margin: 0;
  font-size: 14px;
  font-weight: 700;
  line-height: 1.25;
  white-space: nowrap;
}
.detail-header__sub {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}
.detail-filename {
  max-width: 240px;
  overflow: hidden;
  color: var(--app-text-secondary);
  font-size: 12px;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.detail-version-pill {
  display: inline-flex;
  align-items: center;
  height: 19px;
  padding: 0 7px;
  border-radius: 999px;
  color: var(--app-accent);
  background: var(--app-accent-soft);
  font-size: 11px;
  font-weight: 700;
}

.detail-header__actions {
  display: flex;
  flex: 0 0 auto;
  align-items: center;
  gap: 10px;
}

.detail-state {
  display: flex;
  flex: 1;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 12px;
  color: var(--app-text-secondary);
}
.detail-state.is-error {
  color: var(--creation-danger);
}
.detail-state__actions {
  display: flex;
  gap: 10px;
}

.detail-body {
  display: grid;
  flex: 1 1 auto;
  grid-template-columns: 324px minmax(0, 1fr);
  min-height: 0;
  overflow: hidden;
}
.detail-body.is-with-agent {
  grid-template-columns: 284px minmax(0, 1fr) 384px;
}

/* Left Sidebar */
.detail-sidebar {
  display: flex;
  flex-direction: column;
  gap: 18px;
  padding: 16px;
  overflow-y: auto;
  border-right: 1px solid var(--app-border);
  background: var(--app-surface);
}

.sidebar-section {
  display: grid;
  gap: 10px;
}
.sidebar-section__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.sidebar-section__title {
  margin: 0;
  color: var(--app-text);
  font-size: 13px;
  font-weight: 700;
}
.sidebar-count {
  color: var(--app-text-muted);
  font-size: 11.5px;
}

.media-pair-list {
  display: grid;
  gap: 8px;
}
.media-pair-card {
  display: grid;
  grid-template-columns: 84px minmax(0, 1fr);
  align-items: center;
  gap: 10px;
  width: 100%;
  padding: 7px;
  border: 1px solid var(--app-border);
  border-radius: 11px;
  color: inherit;
  background: var(--app-surface-muted);
  font: inherit;
  text-align: left;
  cursor: pointer;
  transition: border-color .15s ease, background-color .15s ease;
}
.media-pair-card:hover:not(.is-active) {
  border-color: var(--app-border-strong);
  background: var(--app-surface-hover);
}
.media-pair-card:focus-visible {
  outline: 2px solid var(--app-accent);
  outline-offset: 1px;
}
.media-pair-card.is-pending {
  border-style: dashed;
}
.media-pair-card.is-active {
  border-color: color-mix(in srgb, var(--app-accent) 52%, var(--app-border));
  background: color-mix(in srgb, var(--app-accent-soft) 62%, var(--app-surface));
}
.media-pair-card__thumb {
  position: relative;
  display: grid;
  width: 84px;
  height: 52px;
  place-items: center;
  overflow: hidden;
  border-radius: 7px;
  background: #181b24;
  color: #cbd5e1;
  font-size: 11px;
  font-weight: 650;
}
.media-pair-card__thumb img {
  width: 100%;
  height: 100%;
  object-fit: cover;
}
.media-tag {
  position: absolute;
  top: 4px;
  left: 4px;
  z-index: 1;
  display: inline-grid;
  min-width: 18px;
  height: 18px;
  place-items: center;
  padding: 0 4px;
  border-radius: 5px;
  color: #fff;
  background: rgb(15 23 42 / 78%);
  font-size: 10.5px;
  font-weight: 700;
}
.media-tag.is-b {
  background: var(--app-accent);
}
.media-pair-card__info {
  display: grid;
  gap: 3px;
  min-width: 0;
}
.media-pair-card__info strong {
  overflow: hidden;
  color: var(--app-text);
  font-size: 12.5px;
  font-weight: 660;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.media-pair-card__info small {
  color: var(--app-text-secondary);
  font-size: 11px;
  font-variant-numeric: tabular-nums;
}

.version-list {
  display: grid;
  gap: 8px;
  max-height: 230px;
  overflow-y: auto;
  padding-right: 2px;
}
.version-item {
  display: grid;
  gap: 6px;
  width: 100%;
  padding: 10px 11px;
  border: 1px solid var(--app-border);
  border-radius: 11px;
  color: var(--app-text);
  background: var(--app-surface-muted);
  font: inherit;
  text-align: left;
  cursor: pointer;
  transition: border-color .15s ease, background-color .15s ease;
}
.version-item:hover:not(.is-selected) {
  border-color: var(--app-border-strong);
  background: var(--app-surface-hover);
}
.version-item.is-selected {
  border-color: var(--app-accent);
  background: var(--app-accent-soft);
}
.version-item:focus-visible {
  outline: 2px solid var(--app-accent);
  outline-offset: 1px;
}
.version-item__top {
  display: flex;
  align-items: center;
  gap: 7px;
}
.version-item__badge {
  display: inline-flex;
  align-items: center;
  height: 20px;
  padding: 0 7px;
  border-radius: 6px;
  color: var(--app-accent);
  background: var(--app-surface);
  font-size: 11px;
  font-weight: 700;
}
.version-item__kind {
  display: inline-flex;
  flex: 1;
  align-items: center;
  gap: 4px;
  font-size: 12px;
  font-weight: 650;
}
.version-item__summary {
  margin: 0;
  overflow: hidden;
  color: var(--app-text-secondary);
  font-size: 11.5px;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.version-item__foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  color: var(--app-text-muted);
  font-size: 11px;
  font-variant-numeric: tabular-nums;
}

.param-list {
  display: grid;
  gap: 7px;
  margin: 0;
  padding: 11px 12px;
  border: 1px solid var(--app-border);
  border-radius: 12px;
  background: var(--app-surface-muted);
}
.param-row {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 10px;
  font-size: 12px;
}
.param-row dt {
  flex: 0 0 auto;
  color: var(--app-text-secondary);
}
.param-row dd {
  margin: 0;
  color: var(--app-text);
  font-weight: 620;
  text-align: right;
  word-break: break-word;
}
.param-row dd.is-cost {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  color: var(--app-accent);
  font-weight: 700;
}

.prompt-snapshot {
  display: grid;
  gap: 5px;
  padding: 10px 12px;
  border: 1px solid var(--app-border);
  border-radius: 11px;
  background: var(--app-surface-muted);
}
.prompt-snapshot > span {
  color: var(--app-text-secondary);
  font-size: 11.5px;
  font-weight: 650;
}
.prompt-snapshot > p {
  margin: 0;
  max-height: 76px;
  overflow-y: auto;
  color: var(--app-text);
  font-size: 11.5px;
  line-height: 1.55;
  white-space: pre-wrap;
}

.sidebar-cta {
  display: grid;
  gap: 6px;
  margin-top: auto;
  padding-top: 8px;
}
.sidebar-cta small {
  color: var(--app-text-muted);
  font-size: 11px;
  line-height: 1.45;
  text-align: center;
}

/* Right Main Stage */
.detail-stage {
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
  background: var(--app-canvas);
}

.stage-toolbar {
  display: flex;
  flex: 0 0 auto;
  flex-wrap: nowrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  min-height: 38px;
  padding: 4px 12px;
  overflow-x: auto;
  scrollbar-width: none;
  border-bottom: 1px solid var(--app-border);
  background: var(--app-surface);
}
.stage-toolbar::-webkit-scrollbar {
  display: none;
}
.stage-toolbar__left {
  display: flex;
  flex: 0 1 auto;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.compare-mode-group {
  flex: 0 0 auto;
  display: inline-flex;
  gap: 2px;
  padding: 2px;
  border: 1px solid var(--app-border);
  border-radius: 8px;
  background: var(--app-surface-muted);
}
.compare-mode-btn {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 25px;
  padding: 0 9px;
  border: 0;
  border-radius: 6px;
  color: var(--app-text-secondary);
  background: transparent;
  font: inherit;
  font-size: 11.5px;
  font-weight: 640;
  white-space: nowrap;
  cursor: pointer;
  transition: color .15s ease, background-color .15s ease;
}
.compare-mode-btn:hover:not(:disabled):not(.is-active) {
  color: var(--app-text);
}
.compare-mode-btn.is-active {
  color: var(--app-text);
  background: var(--app-surface);
  box-shadow: 0 1px 4px rgb(15 23 42 / 8%);
}
.compare-mode-btn:focus-visible {
  outline: 2px solid var(--app-accent);
  outline-offset: 1px;
}
.compare-mode-btn:disabled {
  opacity: .5;
  cursor: not-allowed;
}

.toolbar-status-pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 25px;
  padding: 0 9px;
  border: 1px solid var(--app-border);
  border-radius: 999px;
  color: var(--app-text-secondary);
  background: var(--app-surface-muted);
  font-size: 11px;
  font-weight: 560;
  white-space: nowrap;
}
.toolbar-status-pill.is-ready,
.toolbar-status-pill.is-running {
  color: var(--app-accent);
  border-color: color-mix(in srgb, var(--app-accent) 36%, var(--app-border));
  background: var(--app-accent-soft);
}
.toolbar-status-pill strong {
  font-weight: 700;
  font-variant-numeric: tabular-nums;
}
.toolbar-step-tag {
  font-weight: 700;
}

.stage-toolbar__right {
  display: flex;
  flex: 0 0 auto;
  flex-wrap: nowrap;
  align-items: center;
  gap: 10px;
}

.audio-switch-group {
  flex: 0 0 auto;
  display: inline-flex;
  gap: 2px;
  padding: 2px;
  border: 1px solid var(--app-border);
  border-radius: 8px;
  background: var(--app-surface-muted);
}
.audio-switch-btn {
  height: 25px;
  padding: 0 9px;
  border: 0;
  border-radius: 6px;
  color: var(--app-text-secondary);
  background: transparent;
  font: inherit;
  font-size: 11.5px;
  font-weight: 640;
  white-space: nowrap;
  cursor: pointer;
}
.audio-switch-btn:hover:not(:disabled):not(.is-active) {
  color: var(--app-text);
}
.audio-switch-btn.is-active {
  color: var(--wb-on-accent, #fff);
  background: var(--app-accent);
}
.audio-switch-btn:disabled {
  opacity: .52;
  cursor: not-allowed;
}
.audio-switch-btn:focus-visible {
  outline: 2px solid var(--app-accent);
  outline-offset: 1px;
}

.zoom-controls {
  flex: 0 0 auto;
  display: inline-flex;
  align-items: center;
  gap: 4px;
}
.zoom-icon-btn {
  display: grid;
  width: 25px;
  height: 25px;
  place-items: center;
  border: 1px solid transparent;
  border-radius: 6px;
  color: var(--app-text-secondary);
  background: transparent;
  cursor: pointer;
}
.zoom-icon-btn:hover:not(:disabled) {
  color: var(--app-text);
  background: var(--app-surface-muted);
}
.zoom-icon-btn:disabled {
  opacity: .42;
  cursor: not-allowed;
}
.zoom-slider {
  width: 68px;
  accent-color: var(--app-accent);
  cursor: pointer;
}
.zoom-reset-btn {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  height: 24px;
  padding: 0 7px;
  border: 1px solid var(--app-border);
  border-radius: 6px;
  color: var(--app-text-secondary);
  background: var(--app-surface-muted);
  font: inherit;
  font-size: 11px;
  font-weight: 680;
  cursor: pointer;
}
.zoom-reset-btn:hover {
  color: var(--app-text);
  border-color: var(--app-border-strong);
}

/* Center Stage Canvas */
.stage-viewport {
  display: flex;
  flex: 1 1 0%;
  align-items: center;
  justify-content: center;
  min-height: 150px;
  padding: 10px 14px;
  overflow: hidden;
}
.detail-stage.is-audio-split .stage-viewport {
  padding: 6px 12px 2px;
}
.detail-stage.is-resizing-prompt {
  user-select: none;
  cursor: ns-resize;
}

.stage-status-card {
  display: grid;
  justify-items: center;
  gap: 10px;
  max-width: 440px;
  padding: 28px 32px;
  border: 1px solid var(--app-border);
  border-radius: 16px;
  background: var(--app-surface);
  text-align: center;
}
.stage-status-card.is-failed strong {
  color: var(--creation-danger);
  font-size: 15px;
}
.stage-status-card p {
  margin: 0;
  color: var(--app-text-secondary);
  font-size: 12.5px;
  line-height: 1.55;
}

.compare-stage-card {
  position: relative;
  container-type: size;
  display: flex;
  align-items: center;
  justify-content: center;
  width: 100%;
  height: 100%;
  overflow: hidden;
  border-radius: 16px;
  background: #2f3136;
  box-shadow: inset 0 0 0 1px rgb(255 255 255 / 8%), 0 10px 30px rgb(15 23 42 / 12%);
  user-select: none;
}
:root[data-app-theme='dark'] .compare-stage-card {
  background: #171922;
}
.compare-stage-card.is-zoomed {
  cursor: grab;
}
.compare-stage-card.is-panning {
  cursor: grabbing;
}

.overlay-frame {
  position: relative;
  width: min(100%, calc(100cqh * var(--stage-aspect-num, 1.77778)));
  max-width: 100%;
  max-height: 100%;
  overflow: hidden;
}

.compare-layer {
  position: absolute;
  inset: 0;
  overflow: hidden;
}
.compare-layer.is-layer-b {
  pointer-events: none;
}
.compare-media-transform {
  width: 100%;
  height: 100%;
  transform-origin: center center;
  will-change: transform;
}
.compare-video {
  display: block;
  width: 100%;
  height: 100%;
  object-fit: contain;
  pointer-events: none;
}
.compare-video.is-interactive {
  pointer-events: auto;
}

.corner-badge {
  position: absolute;
  bottom: 12px;
  z-index: 4;
  display: inline-flex;
  align-items: center;
  height: 24px;
  padding: 0 9px;
  border-radius: 6px;
  color: #fff;
  background: rgb(15 23 42 / 74%);
  backdrop-filter: blur(8px);
  font-size: 11.5px;
  font-weight: 680;
  pointer-events: none;
}
.corner-badge.is-left {
  left: 12px;
}
.corner-badge.is-top-left {
  top: 10px;
  left: 10px;
  bottom: auto;
}
.corner-badge.is-top-right {
  top: 10px;
  right: 10px;
  bottom: auto;
  background: color-mix(in srgb, var(--app-accent) 82%, #0f172a);
}
.corner-badge.is-right {
  right: 12px;
  background: color-mix(in srgb, var(--app-accent) 82%, #0f172a);
}
.corner-badge.is-accent {
  background: color-mix(in srgb, var(--app-accent) 82%, #0f172a);
}

.split-divider {
  position: absolute;
  top: 0;
  bottom: 44px;
  z-index: 5;
  width: 36px;
  transform: translateX(-50%);
  cursor: ew-resize;
  touch-action: none;
}
.split-divider:focus-visible .split-divider__knob {
  outline: 2px solid var(--app-accent);
  outline-offset: 2px;
}
.split-divider__line {
  position: absolute;
  top: 0;
  bottom: 0;
  left: 50%;
  width: 2px;
  transform: translateX(-50%);
  background: #fff;
  box-shadow: 0 0 8px rgb(0 0 0 / 42%);
}
.split-divider__knob {
  position: absolute;
  top: 50%;
  left: 50%;
  display: grid;
  width: 34px;
  height: 34px;
  place-items: center;
  border-radius: 999px;
  transform: translate(-50%, -50%);
  color: #fff;
  background: rgb(15 23 42 / 68%);
  border: 1.5px solid rgb(255 255 255 / 88%);
  box-shadow: 0 4px 14px rgb(0 0 0 / 35%);
  backdrop-filter: blur(6px);
  transition: transform .15s ease, background-color .15s ease;
}
.split-divider:hover .split-divider__knob {
  transform: translate(-50%, -50%) scale(1.08);
  background: var(--app-accent);
}

/* Side-by-Side Layout */
.side-by-side-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  align-items: center;
  gap: 12px;
  width: 100%;
  height: 100%;
  padding: 10px;
  box-sizing: border-box;
}
.side-pane {
  display: flex;
  align-items: center;
  justify-content: center;
  min-width: 0;
  height: 100%;
}
.side-pane__frame {
  position: relative;
  width: 100%;
  max-height: 100%;
  overflow: hidden;
  border: 1px solid rgb(255 255 255 / 14%);
  border-radius: 12px;
  background: #10131c;
}

/* Horizontal Resizer Between Video Preview & Audio Prompt Studio */
.prompt-pane-resizer {
  position: relative;
  flex: 0 0 8px;
  display: flex;
  align-items: center;
  justify-content: center;
  background: var(--app-canvas);
  cursor: ns-resize;
  touch-action: none;
  transition: background-color .15s ease;
}
.prompt-pane-resizer::before {
  content: '';
  position: absolute;
  left: 24px;
  right: 24px;
  height: 1px;
  background: transparent;
  transition: background-color .15s ease;
}
.prompt-pane-resizer__grip {
  position: relative;
  z-index: 1;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 40px;
  height: 12px;
  border-radius: 999px;
  color: var(--app-text-muted);
  background: var(--app-surface-muted);
  border: 1px solid var(--app-border);
  transition: color .15s ease, border-color .15s ease, background-color .15s ease, transform .15s ease;
}
.prompt-pane-resizer:hover .prompt-pane-resizer__grip,
.prompt-pane-resizer.is-dragging .prompt-pane-resizer__grip,
.prompt-pane-resizer:focus-visible .prompt-pane-resizer__grip {
  color: var(--wb-on-accent, #fff);
  border-color: var(--app-accent);
  background: var(--app-accent);
  transform: scaleX(1.06);
}
.prompt-pane-resizer:hover::before,
.prompt-pane-resizer.is-dragging::before {
  background: color-mix(in srgb, var(--app-accent) 45%, transparent);
}
.prompt-pane-resizer:focus-visible {
  outline: none;
}

/* Center Audio Prompt Studio Workbench (Spacious Resizable Split Pane) */
.audio-prompt-workbench {
  display: flex;
  flex: 0 0 auto;
  flex-direction: column;
  min-height: 230px;
  max-height: 70%;
  padding: 2px 12px 10px;
  box-sizing: border-box;
  background: var(--app-canvas);
  transition: height .24s cubic-bezier(0.22, 1, 0.36, 1);
}
.audio-prompt-workbench.is-resizing {
  transition: none;
}

.audio-prompt-card {
  display: flex;
  flex: 1 1 auto;
  flex-direction: column;
  min-height: 0;
  overflow: hidden;
  border: 1px solid var(--app-border);
  border-radius: 14px;
  background: var(--app-surface);
  box-shadow: 0 4px 18px rgb(15 23 42 / 5%);
  transition: border-color .16s ease, box-shadow .16s ease;
}
.audio-prompt-card:focus-within {
  border-color: color-mix(in srgb, var(--app-accent) 56%, var(--app-border));
  box-shadow: 0 0 0 3px color-mix(in srgb, var(--app-accent) 12%, transparent), 0 6px 20px rgb(15 23 42 / 6%);
}

.audio-prompt-card__head {
  display: flex;
  flex: 0 0 auto;
  flex-wrap: nowrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 6px 12px;
  overflow-x: auto;
  scrollbar-width: none;
  border-bottom: 1px solid color-mix(in srgb, var(--app-border) 82%, transparent);
  background: color-mix(in srgb, var(--app-surface-muted) 56%, var(--app-surface));
}
.audio-prompt-card__head::-webkit-scrollbar {
  display: none;
}
.audio-prompt-workbench__title {
  display: flex;
  flex-wrap: nowrap;
  align-items: center;
  gap: 6px;
  min-width: 0;
  white-space: nowrap;
}
.audio-prompt-icon {
  display: inline-grid;
  width: 24px;
  height: 24px;
  place-items: center;
  border-radius: 7px;
  color: var(--app-accent);
  background: var(--app-accent-soft);
}
.audio-prompt-workbench__title strong {
  color: var(--app-text);
  font-size: 13.5px;
  font-weight: 700;
}
.audio-sync-pill {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 22px;
  padding: 0 9px;
  border-radius: 999px;
  color: var(--app-text-secondary);
  background: var(--app-surface);
  border: 1px solid var(--app-border);
  font-size: 11px;
  font-weight: 560;
}
.audio-sync-pill.is-running {
  color: var(--app-accent);
  border-color: color-mix(in srgb, var(--app-accent) 32%, var(--app-border));
  background: var(--app-accent-soft);
}
.audio-sync-pill.is-saved {
  color: var(--creation-success);
  border-color: color-mix(in srgb, var(--creation-success) 30%, var(--app-border));
  background: color-mix(in srgb, var(--creation-success) 10%, var(--app-surface));
}
.audio-char-count {
  color: var(--app-text-muted);
  font-size: 11px;
  font-variant-numeric: tabular-nums;
}

.audio-prompt-workbench__specs {
  display: inline-flex;
  flex: 0 0 auto;
  flex-wrap: nowrap;
  align-items: center;
  gap: 6px;
}
.audio-spec-field {
  display: inline-flex;
  align-items: center;
  gap: 5px;
}
.audio-spec-field__label {
  color: var(--app-text-muted);
  font-size: 11.5px;
  font-weight: 560;
  white-space: nowrap;
}
.audio-spec-select {
  width: 110px;
}
.prompt-expand-btn {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 28px;
  padding: 0 10px;
  border: 1px solid var(--app-border);
  border-radius: 8px;
  color: var(--app-text-secondary);
  background: var(--app-surface);
  font: inherit;
  font-size: 11.5px;
  font-weight: 640;
  cursor: pointer;
  transition: color .15s ease, border-color .15s ease, background-color .15s ease;
}
.prompt-expand-btn:hover {
  color: var(--app-text);
  border-color: var(--app-border-strong);
  background: var(--app-surface-hover);
}
.prompt-expand-btn.is-active {
  color: var(--app-accent);
  border-color: color-mix(in srgb, var(--app-accent) 44%, var(--app-border));
  background: var(--app-accent-soft);
}
.prompt-expand-btn:focus-visible {
  outline: 2px solid var(--app-accent);
  outline-offset: 1px;
}

.audio-prompt-card__body {
  display: flex;
  flex: 1 1 auto;
  min-height: 0;
  background: var(--app-surface);
}
.audio-workbench-textarea {
  flex: 1 1 auto;
  width: 100%;
  height: 100%;
  min-height: 130px;
  padding: 14px 18px;
  box-sizing: border-box;
  border: 0;
  color: var(--app-text);
  background: transparent;
  font: inherit;
  font-size: 13.5px;
  line-height: 1.72;
  letter-spacing: .01em;
  resize: none;
  overscroll-behavior: contain;
}
.audio-workbench-textarea::placeholder {
  color: var(--app-text-muted);
}
.audio-workbench-textarea:focus {
  outline: none;
}
.audio-workbench-textarea[readonly] {
  opacity: .8;
}

.audio-prompt-card__foot {
  display: flex;
  flex: 0 0 auto;
  flex-wrap: nowrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 6px 12px;
  border-top: 1px solid color-mix(in srgb, var(--app-border) 82%, transparent);
  background: color-mix(in srgb, var(--app-surface-muted) 52%, var(--app-surface));
}
.audio-prompt-workbench__note {
  display: flex;
  flex: 1 1 260px;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  color: var(--app-text-secondary);
  font-size: 12px;
  line-height: 1.45;
}
.audio-fee-chip {
  display: inline-flex;
  align-items: center;
  height: 20px;
  padding: 0 7px;
  border-radius: 6px;
  color: var(--creation-success);
  background: color-mix(in srgb, var(--creation-success) 12%, var(--app-surface));
  font-size: 11px;
  font-weight: 680;
}
.audio-prompt-workbench__note strong {
  color: var(--app-accent);
  font-weight: 700;
}

.spin { animation: spin .9s linear infinite; }
@keyframes spin { to { transform: rotate(360deg); } }

@media (max-width: 1180px) {
  .detail-body.is-with-agent {
    grid-template-columns: 256px minmax(0, 1fr) 340px;
  }
}

@media (max-width: 960px) {
  .video-edit-detail {
    height: auto;
    min-height: 100vh;
    overflow: auto;
  }
  .detail-body,
  .detail-body.is-with-agent {
    grid-template-columns: 1fr;
    overflow: visible;
  }
  .detail-sidebar {
    order: 2;
    border-right: 0;
    border-top: 1px solid var(--app-border);
  }
  .detail-stage {
    order: 1;
    min-height: 540px;
  }
  .prompt-pane-resizer {
    display: none;
  }
  .audio-prompt-workbench {
    height: auto !important;
    max-height: none;
    min-height: 280px;
  }
  .side-by-side-grid {
    grid-template-columns: 1fr;
  }
}
@media (prefers-reduced-motion: reduce) {
  .spin, .split-divider__knob, .processing-bar i, .audio-prompt-workbench {
    transition: none;
    animation: none;
  }
}
</style>
