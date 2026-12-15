<script setup lang="ts">
import { computed, getCurrentInstance, inject, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { routeLocationKey, routerKey } from 'vue-router'
import {
  ArrowRight,
  Bot,
  Captions,
  CheckCircle2,
  ChevronRight,
  Coins,
  Eraser,
  FolderOpen,
  History,
  RefreshCcw,
  RotateCcw,
  Sparkles,
  UploadCloud,
  Volume2,
  X,
} from 'lucide-vue-next'
import AppButton from '@/components/AppButton.vue'
import AppSelect from '@/components/AppSelect.vue'
import CreationConfigBar from '@/components/CreationConfigBar.vue'
import CreationEntryShell from '@/components/CreationEntryShell.vue'
import VideoErasureEditor from '@/features/video-erasure/VideoErasureEditor.vue'
import { describeErasureParamsSummary } from '@/features/video-erasure/erasureRegions'
import { api, mediaUrl } from '@/api'
import { tr } from '@/i18n'
import { toGroupedSelectOption } from '@/shared/groupedModelOptions'
import { probeLocalVideoFile } from '@/shared/localVideoProbe'
import { money } from '@/features/billing/recordDisplay'
import { notice } from '@/shared/notice'
import type {
  AudioAgentCapabilities,
  AudioPromptIntentPreset,
  ErasureCapabilities,
  ErasureHistoryEpisode,
  ErasureHistoryProject,
  ErasureKind,
  ErasureModelOption,
  ErasureParams,
  ErasurePriceTier,
  ErasureTaskItem,
  ErasureUploadResult,
  SeedAudioOutputFormat,
  VideoEnhanceResolution,
} from '@/types'

const props = defineProps<{
  kind?: ErasureKind
}>()

type SourceMode = 'upload' | 'history'

interface KindMeta {
  eyebrow: string
  titleLead: string
  titleAccent: string
  description: string
  submitLabel: string
  submittingLabel: string
}

const ALL_KINDS: ErasureKind[] = ['remove_watermark', 'remove_subtitles', 'enhance_video', 'enhance_audio']

const RESOLUTION_SHORT_SIDE: Record<VideoEnhanceResolution, number> = {
  '720p': 720,
  '1080p': 1080,
  '2k': 1440,
  '4k': 2160,
}

const RESOLUTION_LABELS: Record<VideoEnhanceResolution, string> = {
  '720p': '720P 高清',
  '1080p': '1080P 全高清',
  '2k': '2K 超清',
  '4k': '4K 影院级',
}

const AUDIO_FORMAT_LABELS: Record<SeedAudioOutputFormat, string> = {
  wav: 'WAV 无损音轨',
  mp3: 'MP3 通用音轨',
  ogg_opus: 'OGG 压缩音轨',
}

const AUDIO_INTENT_PRESETS: Array<{
  id: AudioPromptIntentPreset
  label: string
  hint: string
}> = [
  {
    id: 'auto_foley',
    get label() { return tr('智能拟音与环境声') },
    get hint() { return tr('补充空间底声与细腻材质音效') },
  },
  {
    id: 'clean_dialogue',
    get label() { return tr('对白清晰与原声修复') },
    get hint() { return tr('人声干净居前，抑制底噪无配乐') },
  },
  {
    id: 'cinematic_bgm',
    get label() { return tr('补充契合氛围配乐') },
    get hint() { return tr('环境拟音搭配克制情绪背景乐') },
  },
  {
    id: 'action_impact',
    get label() { return tr('强化动作材质音效') },
    get hint() { return tr('突出肢体器物接触与空间层次') },
  },
]

const KIND_META: Record<ErasureKind, KindMeta> = {
  remove_watermark: {
    eyebrow: 'VIDEO EDIT · AI WATERMARK REMOVAL',
    get titleLead() { return tr('智能识别，一键去除') },
    get titleAccent() { return tr('视频水印') },
    get description() { return tr('上传视频或选择已制作剧集，全自动检测并去除台标与水印，完成后进入前后效果对比详情页。') },
    get submitLabel() { return tr('开始去除水印') },
    get submittingLabel() { return tr('正在提交去水印任务…') },
  },
  remove_subtitles: {
    eyebrow: 'VIDEO EDIT · AI SUBTITLE REMOVAL',
    get titleLead() { return tr('智能识别，一键去除') },
    get titleAccent() { return tr('视频字幕') },
    get description() { return tr('上传视频或选择已制作剧集，全自动检测并去除画面硬字幕，完成后进入前后效果对比详情页。') },
    get submitLabel() { return tr('开始去除字幕') },
    get submittingLabel() { return tr('正在提交去字幕任务…') },
  },
  enhance_video: {
    eyebrow: 'VIDEO EDIT · AI SUPER RESOLUTION',
    get titleLead() { return tr('整片超分修复，一键提升') },
    get titleAccent() { return tr('视频画质') },
    get description() { return tr('支持整集长视频与剪辑成片一键画质增强至 720P / 1080P / 2K / 4K，生成后可同屏拖动对比原片与增强细节。') },
    get submitLabel() { return tr('开始视频画质增强') },
    get submittingLabel() { return tr('正在提交视频增强任务…') },
  },
  enhance_audio: {
    eyebrow: 'VIDEO EDIT · AI AUDIO ENHANCEMENT',
    get titleLead() { return tr('智能拟音混音，重塑') },
    get titleAccent() { return tr('音频质感') },
    get description() { return tr('支持最长 6 分钟视频的环境音、动作拟音与空间声场增强；进入工作台后由创作助手先看片生成提示词，确认后再开始合成。') },
    get submitLabel() { return tr('进入工作台生成提示词') },
    get submittingLabel() { return tr('正在进入音频增强工作台…') },
  },
}

function normalizeErasureKind(raw: unknown): ErasureKind | null {
  const value = Array.isArray(raw) ? raw[0] : raw
  if (
    value === 'remove_watermark'
    || value === 'remove_subtitles'
    || value === 'enhance_video'
    || value === 'enhance_audio'
  ) {
    return value
  }
  return null
}

function normalizeQueryString(raw: unknown): string {
  const value = Array.isArray(raw) ? raw[0] : raw
  return typeof value === 'string' ? value.trim() : ''
}

const injectedRoute = inject(routeLocationKey, null)
const injectedRouter = inject(routerKey, null)
const fallbackRouter = getCurrentInstance()?.appContext.config.globalProperties.$router as
  | {
      push: (to: string | { path: string; query?: Record<string, string> }) => Promise<unknown> | unknown
      replace?: (to: string | { path: string; query?: Record<string, unknown> }) => Promise<unknown> | unknown
      resolve?: (to: string) => { matched?: unknown[] }
    }
  | undefined
const router = injectedRouter ?? fallbackRouter

const activeKind = ref<ErasureKind>(
  normalizeErasureKind(injectedRoute?.query.kind) ?? props.kind ?? 'remove_watermark',
)
const activeKindIndex = computed(() => Math.max(0, ALL_KINDS.indexOf(activeKind.value)))
const isRegionKind = computed(() => activeKind.value === 'remove_watermark' || activeKind.value === 'remove_subtitles')
const meta = computed(() => KIND_META[activeKind.value])
const kindIcon = computed(() => {
  if (activeKind.value === 'remove_watermark') return Eraser
  if (activeKind.value === 'remove_subtitles') return Captions
  if (activeKind.value === 'enhance_video') return Sparkles
  return Volume2
})

const capabilitiesByKind = ref<Partial<Record<ErasureKind, ErasureCapabilities>>>({})
const selectedModelByKind = ref<Partial<Record<ErasureKind, string>>>({})
const capabilities = computed<ErasureCapabilities | null>(() => capabilitiesByKind.value[activeKind.value] ?? null)
const loadingCapabilities = ref(true)
const capabilityError = ref('')
const selectedModelId = ref('')

const sourceMode = ref<SourceMode>('upload')
const dragDepth = ref(0)
const uploading = ref(false)
const uploadingOnSubmit = ref(false)
const pendingUploadFile = ref<File | null>(null)
const uploadError = ref('')
const uploaded = ref<ErasureUploadResult | null>(null)
const previewUrl = ref('')
const erasureParams = ref<ErasureParams>({ mode: 'auto' })

// Video enhancement config
const enhanceResolution = ref<VideoEnhanceResolution>('1080p')

// Audio enhancement config (entry step selects direction, assistant model & audio format; concrete prompt is generated & edited inside detail workbench)
const audioIntentPreset = ref<AudioPromptIntentPreset>('auto_foley')
const audioInitialWish = ref('')
const copiedAudioPrompt = ref('')
const audioOutputFormat = ref<SeedAudioOutputFormat>('wav')
const audioSampleRate = ref<number>(48000)
const audioAgentCapabilities = ref<AudioAgentCapabilities | null>(null)
const loadingAudioAgentCapabilities = ref(false)
const selectedAgentModelId = ref('')

// Re-edit lineage ("基于此配置重新编辑")
const parentTaskId = ref<string | null>(null)
const reEditSourceTask = ref<ErasureTaskItem | null>(null)
const hydratingFromTask = ref(false)

const historyProjects = ref<ErasureHistoryProject[]>([])
const historyEpisodes = ref<ErasureHistoryEpisode[]>([])
const selectedHistoryProjectId = ref<number | null>(null)
const selectedHistoryChapterId = ref<number | null>(null)
const stagedHistorySource = ref<ErasureUploadResult | null>(null)
const stagedHistoryCache = ref<Record<number, ErasureUploadResult>>({})
const loadingHistory = ref(false)
const loadingEpisodes = ref(false)

const submitting = ref(false)
const stagingHistory = ref(false)

let loadRevision = 0
let episodeRevision = 0
let stageRevision = 0
let fromTaskRevision = 0

const selectedModel = computed<ErasureModelOption | null>(() => (
  (capabilities.value?.models ?? []).find(item => String(item.id) === selectedModelId.value) ?? null
))

const selectedHistoryEpisode = computed(() => (
  historyEpisodes.value.find(item => item.chapter_id === selectedHistoryChapterId.value && item.available) ?? null
))

const activeSource = computed(() => (
  sourceMode.value === 'upload' ? uploaded.value : stagedHistorySource.value
))

const activeVideoUrl = computed(() => {
  if (sourceMode.value === 'upload') {
    if (!uploaded.value) return ''
    return previewUrl.value || mediaUrl(uploaded.value.source_url || uploaded.value.source_media_ref)
  }
  if (!stagedHistorySource.value) return ''
  return mediaUrl(stagedHistorySource.value.source_url || stagedHistorySource.value.source_media_ref)
})

const selectedDurationSeconds = computed(() => {
  if (activeSource.value) return activeSource.value.duration_seconds
  return sourceMode.value === 'history' ? selectedHistoryEpisode.value?.duration_seconds ?? null : null
})

const sourceShortSide = computed(() => {
  if (!activeSource.value) return null
  const w = activeSource.value.width
  const h = activeSource.value.height
  return w > 0 && h > 0 ? Math.min(w, h) : null
})

const sourceLongSide = computed(() => {
  if (!activeSource.value) return null
  const w = activeSource.value.width
  const h = activeSource.value.height
  return w > 0 && h > 0 ? Math.max(w, h) : null
})

function resolveVideoEnhanceMinutePrice(
  model: ErasureModelOption,
  resolution: VideoEnhanceResolution,
  fps: number | null | undefined,
): number {
  const targetShortSide = RESOLUTION_SHORT_SIDE[resolution] ?? 1080
  const safeFps = fps && fps > 0 ? fps : 30
  const allTiers = model.price_tiers ?? []

  // Primary backend schema: { short_side_max, fps_max, price_per_minute }
  const numericTiers = allTiers.filter(
    (item): item is ErasurePriceTier & { short_side_max: number; fps_max: number } =>
      typeof item.short_side_max === 'number' && typeof item.fps_max === 'number',
  )
  if (numericTiers.length) {
    const sorted = [...numericTiers].sort(
      (a, b) => (a.short_side_max - b.short_side_max) || (a.fps_max - b.fps_max),
    )
    const exact = sorted.find(
      item => targetShortSide <= item.short_side_max && safeFps <= item.fps_max,
    )
    if (exact) return exact.price_per_minute
    const sameSideHighestFps = sorted.filter(item => targetShortSide <= item.short_side_max).pop()
    if (sameSideHighestFps) return sameSideHighestFps.price_per_minute
    return sorted[sorted.length - 1]!.price_per_minute
  }

  // Fallback named resolution schema: { resolution, max_fps, price_per_minute }
  const namedTiers = allTiers.filter(item => item.resolution === resolution)
  if (namedTiers.length) {
    const sorted = [...namedTiers].sort((a, b) => (a.max_fps ?? 30) - (b.max_fps ?? 30))
    const matched = sorted.find(item => safeFps <= (item.max_fps ?? 30)) ?? sorted[sorted.length - 1]
    if (matched) return matched.price_per_minute
  }

  if (model.price_per_minute && model.price_per_minute > 0) return model.price_per_minute
  return model.price_per_second * 60
}

const availableResolutions = computed<Array<{
  value: VideoEnhanceResolution
  label: string
  shortSide: number
  priceLabel: string
  disabled: boolean
  hint: string
}>>(() => {
  const configured = selectedModel.value?.output_resolutions?.length
    ? selectedModel.value.output_resolutions
    : (['720p', '1080p', '2k', '4k'] as VideoEnhanceResolution[])
  return configured.map(res => {
    const shortSide = RESOLUTION_SHORT_SIDE[res] ?? 1080
    const tooSmall = sourceShortSide.value !== null && shortSide <= sourceShortSide.value
    let priceLabel = ''
    if (selectedModel.value) {
      const discount = selectedModel.value.discount > 0 ? selectedModel.value.discount : 1
      const perMin = resolveVideoEnhanceMinutePrice(selectedModel.value, res, activeSource.value?.fps)
      priceLabel = `¥${Number((perMin * discount).toFixed(4))}/${tr('分钟')}`
    }
    return {
      value: res,
      label: tr(RESOLUTION_LABELS[res] ?? res.toUpperCase()),
      shortSide,
      priceLabel,
      disabled: tooSmall,
      hint: tooSmall ? tr('不高于原片 ({p0}p)', { p0: sourceShortSide.value ?? 0 }) : `${shortSide}P`,
    }
  })
})

function formatModelRateChip(model: ErasureModelOption): string {
  const discount = model.discount > 0 ? model.discount : 1
  if (activeKind.value === 'enhance_video') {
    const basePerMin = resolveVideoEnhanceMinutePrice(model, enhanceResolution.value, activeSource.value?.fps)
    return `¥${Number((basePerMin * discount).toFixed(4))}/${tr('分钟')}`
  }
  if (activeKind.value === 'enhance_audio' || model.billing_unit === 'minute') {
    const basePerMin = model.price_per_minute ?? (model.price_per_second * 60)
    return `¥${Number((basePerMin * discount).toFixed(4))}/${tr('分钟')}`
  }
  return `¥${effectiveRate(model.price_per_second, model.discount)}/${tr('秒')}`
}

const modelOptions = computed(() => (capabilities.value?.models ?? []).map(item => {
  const grouped = toGroupedSelectOption(item)
  return {
    ...grouped,
    label: `${item.name} · ${formatModelRateChip(item)}`,
  }
}))

const audioAgentModelOptions = computed(() => {
  const list = audioAgentCapabilities.value?.models ?? []
  const placeholderLabel = loadingAudioAgentCapabilities.value
    ? tr('正在加载助手模型…')
    : list.length
      ? tr('选择提示词助手模型')
      : tr('暂未配置提示词助手模型')
  return [
    { value: '', label: placeholderLabel },
    ...list.map(item => toGroupedSelectOption(item)),
  ]
})

const selectedAgentModel = computed(() => (
  (audioAgentCapabilities.value?.models ?? []).find(item => String(item.id) === selectedAgentModelId.value) ?? null
))

const acceptExtensions = computed(() => (
  capabilities.value?.extensions.length
    ? capabilities.value.extensions.map(ext => `.${ext}`).join(',')
    : '.mp4,.m4v,.mov,.webm,.mkv'
))

const maxUploadGb = computed(() => {
  const raw = capabilities.value?.max_bytes ?? (activeKind.value === 'enhance_video' ? 5 * 1024 ** 3 : 3 * 1024 ** 3)
  return Math.round((raw / (1024 ** 3)) * 10) / 10
})

const maxAudioDurationSeconds = computed(() => capabilities.value?.max_duration_seconds ?? 360)

const limitDescription = computed(() => {
  const maxW = capabilities.value?.max_width ?? (activeKind.value === 'remove_watermark' || activeKind.value === 'remove_subtitles' ? 1920 : 4096)
  const maxH = capabilities.value?.max_height ?? (activeKind.value === 'remove_watermark' || activeKind.value === 'remove_subtitles' ? 1080 : 4096)
  const formats = (capabilities.value?.extensions ?? ['mp4', 'm4v', 'mov', 'webm', 'mkv'])
    .map(ext => ext.toUpperCase())
    .join(' / ')
  if (activeKind.value === 'enhance_video') {
    return tr('支持 {p0}，整片长视频单文件不超过 {p1} GB，可超分至 720P–4K', {
      p0: formats,
      p1: maxUploadGb.value,
    })
  }
  if (activeKind.value === 'enhance_audio') {
    return tr('支持 {p0}，单次视频时长不超过 {p1} 分钟（{p2} 秒），单文件不超过 {p3} GB', {
      p0: formats,
      p1: Math.round(maxAudioDurationSeconds.value / 60),
      p2: Math.round(maxAudioDurationSeconds.value),
      p3: maxUploadGb.value,
    })
  }
  return tr('支持 {p0}，单视频不超过 {p1} GB，分辨率不超过 {p2}×{p3}', {
    p0: formats,
    p1: maxUploadGb.value,
    p2: maxW,
    p3: maxH,
  })
})

const audioFormatOptions = computed(() => {
  const formats = capabilities.value?.output_formats?.length
    ? capabilities.value.output_formats
    : (['wav', 'mp3', 'ogg_opus'] as SeedAudioOutputFormat[])
  return formats.map(fmt => ({
    value: fmt,
    label: tr(AUDIO_FORMAT_LABELS[fmt] ?? fmt.toUpperCase()),
  }))
})

const audioSampleRateOptions = computed(() => {
  const rates = capabilities.value?.sample_rates?.length
    ? capabilities.value.sample_rates
    : [16000, 24000, 32000, 44100, 48000]
  return rates.map(rate => ({
    value: String(rate),
    label: `${Number((rate / 1000).toFixed(1))} kHz`,
  }))
})

const audioSampleRateString = computed({
  get: () => String(audioSampleRate.value),
  set: (val: string) => {
    const parsed = Number(val)
    if (Number.isFinite(parsed) && parsed > 0) audioSampleRate.value = parsed
  },
})

const estimatedCost = computed(() => {
  const duration = selectedDurationSeconds.value
  const model = selectedModel.value
  if (duration === null || !model) return null
  const discount = model.discount > 0 ? model.discount : 1
  if (activeKind.value === 'enhance_video') {
    const perMin = resolveVideoEnhanceMinutePrice(model, enhanceResolution.value, activeSource.value?.fps)
    return Number(((duration / 60) * perMin * discount).toFixed(6))
  }
  if (activeKind.value === 'enhance_audio' || model.billing_unit === 'minute') {
    const perMin = model.price_per_minute ?? (model.price_per_second * 60)
    return Number(((duration / 60) * perMin * discount).toFixed(6))
  }
  return Number((duration * model.price_per_second * discount).toFixed(6))
})

const fileMeta = computed(() => {
  const source = activeSource.value
  if (!source) return ''
  const parts = [
    `${source.duration_seconds.toFixed(2)} ${tr('秒')}`,
    `${source.width}×${source.height}`,
  ]
  if (source.fps && source.fps > 0) parts.push(`${Number(source.fps.toFixed(2))} fps`)
  parts.push(formatFileSize(source.size_bytes))
  return parts.join(' · ')
})

const currentSubmitParams = computed<ErasureParams>(() => {
  const linkedParent = (
    parentTaskId.value
    && reEditSourceTask.value
    && activeSource.value?.source_media_ref === reEditSourceTask.value.source_media_ref
  )
    ? parentTaskId.value
    : undefined
  if (activeKind.value === 'enhance_video') {
    return {
      resolution: enhanceResolution.value,
      ...(activeSource.value?.fps ? { source_fps: activeSource.value.fps } : {}),
      ...(linkedParent ? { parent_task_id: linkedParent } : {}),
    }
  }
  if (activeKind.value === 'enhance_audio') {
    const wish = audioInitialWish.value.trim()
    const inheritedPrompt = copiedAudioPrompt.value.trim()
    const chapterId = activeSource.value?.chapter_id ?? selectedHistoryChapterId.value ?? null
    const agentModelIdNum = Number(selectedAgentModelId.value)
    return {
      intent_preset: audioIntentPreset.value,
      ...(wish ? { initial_wish: wish } : {}),
      ...(inheritedPrompt ? { prompt: inheritedPrompt } : {}),
      ...(chapterId ? { chapter_id: chapterId } : {}),
      ...(Number.isFinite(agentModelIdNum) && agentModelIdNum > 0 ? { agent_model_config_id: agentModelIdNum } : {}),
      output_format: audioOutputFormat.value,
      sample_rate: audioSampleRate.value,
      ...(linkedParent ? { parent_task_id: linkedParent } : {}),
    }
  }
  return {
    ...erasureParams.value,
    ...(linkedParent ? { parent_task_id: linkedParent } : {}),
  }
})

const paramsSummary = computed(() => describeErasureParamsSummary(currentSubmitParams.value, tr, activeKind.value))

const regionsMissing = computed(() => (
  isRegionKind.value
  && erasureParams.value.mode === 'regions'
  && !(erasureParams.value.regions?.length)
))

const videoEnhanceValidationError = computed(() => {
  if (activeKind.value !== 'enhance_video' || !activeSource.value) return ''
  const minShort = selectedModel.value?.input_short_side_min ?? selectedModel.value?.input_min_short_side ?? 240
  const maxShort = selectedModel.value?.input_short_side_max ?? selectedModel.value?.input_max_short_side ?? 2160
  const maxLong = selectedModel.value?.input_long_side_max ?? selectedModel.value?.input_max_long_side ?? 4096
  const shortSide = sourceShortSide.value ?? 0
  const longSide = sourceLongSide.value ?? 0
  if (shortSide > 0 && shortSide < minShort) {
    return tr('原片短边分辨率（{p0}px）低于最低增强要求（{p1}px）', { p0: shortSide, p1: minShort })
  }
  if ((shortSide > maxShort) || (longSide > maxLong)) {
    return tr('原片分辨率（{p0}×{p1}）已超出视频增强输入上限', { p0: activeSource.value.width, p1: activeSource.value.height })
  }
  const hasAnyValidTarget = availableResolutions.value.some(opt => !opt.disabled)
  if (!hasAnyValidTarget) {
    return tr('原片清晰度已达到最高档位（{p0}×{p1}），无需再次超分增强', {
      p0: activeSource.value.width,
      p1: activeSource.value.height,
    })
  }
  const selectedOpt = availableResolutions.value.find(opt => opt.value === enhanceResolution.value)
  if (selectedOpt?.disabled) {
    return tr('目标清晰度需高于原片短边（{p0}px），请选择更高档位', { p0: shortSide })
  }
  return ''
})

const audioDurationExceededError = computed(() => {
  if (activeKind.value !== 'enhance_audio') return ''
  const duration = selectedDurationSeconds.value
  if (duration === null) return ''
  if (duration > maxAudioDurationSeconds.value) {
    return tr('音频增强单次最长支持 {p0} 分钟（{p1} 秒），当前视频时长为 {p2} 秒', {
      p0: Math.round(maxAudioDurationSeconds.value / 60),
      p1: Math.round(maxAudioDurationSeconds.value),
      p2: duration.toFixed(1),
    })
  }
  return ''
})

const missingAudioAgentModel = computed(() => (
  activeKind.value === 'enhance_audio' && !selectedAgentModel.value
))

const canSubmit = computed(() => Boolean(
  activeSource.value
  && selectedModel.value
  && !missingAudioAgentModel.value
  && !uploading.value
  && !stagingHistory.value
  && !hydratingFromTask.value
  && !submitting.value
  && !regionsMissing.value
  && !videoEnhanceValidationError.value
  && !audioDurationExceededError.value
))

function effectiveRate(pricePerSecond: number, discount: number): string {
  return String(Number((pricePerSecond * (discount > 0 ? discount : 1)).toFixed(6)))
}

function formatDuration(seconds: number): string {
  const rounded = Math.max(0, Math.round(seconds))
  return `${Math.floor(rounded / 60)}:${String(rounded % 60).padStart(2, '0')}`
}

function formatFileSize(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return '0 B'
  if (bytes >= 1024 ** 3) return `${(bytes / (1024 ** 3)).toFixed(2)} GB`
  if (bytes >= 1024 ** 2) return `${(bytes / (1024 ** 2)).toFixed(1)} MB`
  return `${Math.max(1, Math.round(bytes / 1024))} KB`
}

function ensureValidVideoResolution() {
  if (activeKind.value !== 'enhance_video') return
  const options = availableResolutions.value
  const current = options.find(item => item.value === enhanceResolution.value)
  if (!current || current.disabled) {
    const firstValid = options.find(item => !item.disabled)
    if (firstValid) enhanceResolution.value = firstValid.value
  }
}

function selectAudioIntentPreset(nextPreset: AudioPromptIntentPreset) {
  audioIntentPreset.value = nextPreset
}

function clearReEditLineage() {
  parentTaskId.value = null
  reEditSourceTask.value = null
  copiedAudioPrompt.value = ''
}

function clearPreviewUrl() {
  if (previewUrl.value) {
    URL.revokeObjectURL(previewUrl.value)
    previewUrl.value = ''
  }
}

function resetUpload() {
  clearPreviewUrl()
  pendingUploadFile.value = null
  uploaded.value = null
  uploadError.value = ''
  erasureParams.value = { mode: 'auto' }
  audioInitialWish.value = ''
  clearReEditLineage()
}

function resetHistorySelection() {
  stageRevision += 1
  selectedHistoryProjectId.value = null
  selectedHistoryChapterId.value = null
  stagedHistorySource.value = null
  historyEpisodes.value = []
  stagingHistory.value = false
  erasureParams.value = { mode: 'auto' }
}

function clearStagedHistoryEpisode() {
  stageRevision += 1
  selectedHistoryChapterId.value = null
  stagedHistorySource.value = null
  stagingHistory.value = false
  erasureParams.value = { mode: 'auto' }
  audioInitialWish.value = ''
  copiedAudioPrompt.value = ''
}

function pickModelIdForKind(kind: ErasureKind, data: ErasureCapabilities): string {
  const remembered = selectedModelByKind.value[kind]
  if (remembered && data.models.some(item => String(item.id) === remembered)) {
    return remembered
  }
  const defaultItem = data.models.find(item => item.is_default) ?? data.models[0]
  return defaultItem ? String(defaultItem.id) : ''
}

watch(selectedModelId, nextId => {
  if (!nextId) return
  const current = capabilities.value
  if (current && current.models.some(item => String(item.id) === nextId)) {
    selectedModelByKind.value = { ...selectedModelByKind.value, [activeKind.value]: nextId }
  }
  ensureValidVideoResolution()
})

watch([activeSource, capabilities], () => {
  ensureValidVideoResolution()
})

async function ensureAudioAgentCapabilitiesLoaded() {
  if (audioAgentCapabilities.value || loadingAudioAgentCapabilities.value) return
  loadingAudioAgentCapabilities.value = true
  try {
    const { data } = await api.erasureAudioAgentCapabilities()
    audioAgentCapabilities.value = data
    if (
      selectedAgentModelId.value
      && !data.models.some(item => String(item.id) === selectedAgentModelId.value)
    ) {
      selectedAgentModelId.value = ''
    }
  } catch {
    // Allow retry on next tab switch or keep empty notice
  } finally {
    loadingAudioAgentCapabilities.value = false
  }
}

async function loadCapabilities(options: { preserveSource?: boolean; keepParams?: boolean } = {}) {
  const revision = ++loadRevision
  const currentKind = activeKind.value
  if (currentKind === 'enhance_audio') {
    void ensureAudioAgentCapabilitiesLoaded()
  }
  if (!options.preserveSource) {
    resetUpload()
    resetHistorySelection()
  } else {
    if (!options.keepParams) {
      erasureParams.value = { mode: 'auto' }
    }
    uploadError.value = ''
  }
  const cached = capabilitiesByKind.value[currentKind]
  if (cached) {
    selectedModelId.value = pickModelIdForKind(currentKind, cached)
    loadingCapabilities.value = false
  } else {
    selectedModelId.value = ''
    loadingCapabilities.value = true
  }
  capabilityError.value = ''
  try {
    const { data } = await api.erasureCapabilities(currentKind)
    if (revision !== loadRevision) return
    capabilitiesByKind.value = { ...capabilitiesByKind.value, [currentKind]: data }
    const nextModelId = pickModelIdForKind(currentKind, data)
    selectedModelByKind.value = { ...selectedModelByKind.value, [currentKind]: nextModelId }
    if (activeKind.value === currentKind) {
      selectedModelId.value = nextModelId
      ensureValidVideoResolution()
    }
  } catch (error) {
    if (revision !== loadRevision) return
    if (!capabilitiesByKind.value[currentKind]) {
      capabilityError.value = error instanceof Error ? error.message : tr('加载失败，请重试')
    }
  } finally {
    if (revision === loadRevision) loadingCapabilities.value = false
  }
}

async function hydrateFromExistingTask(taskId: string) {
  if (!taskId) return
  const rev = ++fromTaskRevision
  hydratingFromTask.value = true
  uploadError.value = ''
  try {
    const { data: task } = await api.erasureTask(taskId)
    if (rev !== fromTaskRevision) return
    parentTaskId.value = task.id
    reEditSourceTask.value = task
    activeKind.value = task.kind
    if (task.model_config_id) {
      selectedModelByKind.value = {
        ...selectedModelByKind.value,
        [task.kind]: String(task.model_config_id),
      }
    }
    sourceMode.value = 'upload'
    clearPreviewUrl()
    pendingUploadFile.value = null
    uploaded.value = {
      source_media_ref: task.source_media_ref,
      source_url: task.source_url,
      source_filename: task.source_filename,
      size_bytes: task.source_size_bytes,
      duration_seconds: task.source_duration_seconds,
      width: task.source_width,
      height: task.source_height,
      fps: task.params?.source_fps ?? null,
      poster_url: task.source_poster_url ?? task.poster_url ?? null,
      poster_thumbnail_url: task.source_poster_thumbnail_url ?? task.poster_thumbnail_url ?? null,
    }
    if (task.kind === 'enhance_video') {
      enhanceResolution.value = task.params?.resolution ?? '1080p'
    } else if (task.kind === 'enhance_audio') {
      audioIntentPreset.value = task.params?.intent_preset ?? 'auto_foley'
      audioInitialWish.value = task.params?.initial_wish ?? ''
      copiedAudioPrompt.value = task.params?.prompt ?? ''
      selectedAgentModelId.value = task.params?.agent_model_config_id
        ? String(task.params.agent_model_config_id)
        : ''
      audioOutputFormat.value = task.params?.output_format ?? 'wav'
      audioSampleRate.value = task.params?.sample_rate ?? 48000
    } else {
      erasureParams.value = {
        mode: task.params?.mode ?? 'auto',
        regions: task.params?.regions,
        force_regions: task.params?.force_regions,
        protect_regions: task.params?.protect_regions,
      }
    }
    await loadCapabilities({ preserveSource: true, keepParams: true })
  } catch (error) {
    if (rev === fromTaskRevision) {
      uploadError.value = error instanceof Error ? error.message : tr('无法载入原任务配置')
      notice.error(uploadError.value)
      await loadCapabilities()
    }
  } finally {
    if (rev === fromTaskRevision) hydratingFromTask.value = false
  }
}

async function selectKind(next: ErasureKind) {
  if (next === activeKind.value || submitting.value || uploading.value || stagingHistory.value) return
  if (selectedModelId.value) {
    selectedModelByKind.value = { ...selectedModelByKind.value, [activeKind.value]: selectedModelId.value }
  }
  activeKind.value = next
  if (injectedRoute && router?.replace) {
    void router.replace({
      path: injectedRoute.path,
      query: { ...injectedRoute.query, kind: next },
    })
  }
  await loadCapabilities({ preserveSource: true })
}

async function loadHistoryProjects() {
  loadingHistory.value = true
  uploadError.value = ''
  try {
    const response = await api.erasureHistoryProjects('', 1, 50)
    historyProjects.value = response.data.items
  } catch (error) {
    uploadError.value = error instanceof Error ? error.message : tr('历史项目加载失败')
  } finally {
    loadingHistory.value = false
  }
}

async function selectSourceMode(mode: SourceMode) {
  if (sourceMode.value === mode) return
  dragDepth.value = 0
  uploadError.value = ''
  clearReEditLineage()
  sourceMode.value = mode
  if (mode === 'history') {
    resetUpload()
    if (!historyProjects.value.length) await loadHistoryProjects()
  }
}

async function selectHistoryProject(project: ErasureHistoryProject) {
  const rev = ++episodeRevision
  selectedHistoryProjectId.value = project.id
  selectedHistoryChapterId.value = null
  historyEpisodes.value = []
  loadingEpisodes.value = true
  uploadError.value = ''
  try {
    const response = await api.erasureHistoryEpisodes(project.id)
    if (rev !== episodeRevision) return
    historyEpisodes.value = response.data
  } catch (error) {
    if (rev === episodeRevision) {
      uploadError.value = error instanceof Error ? error.message : tr('剧集加载失败')
    }
  } finally {
    if (rev === episodeRevision) loadingEpisodes.value = false
  }
}

async function selectHistoryEpisode(episode: ErasureHistoryEpisode) {
  if (!episode.available) return
  selectedHistoryChapterId.value = episode.chapter_id
  erasureParams.value = { mode: 'auto' }
  uploadError.value = ''
  clearReEditLineage()
  const cached = stagedHistoryCache.value[episode.chapter_id]
  if (cached) {
    stagedHistorySource.value = cached
    ensureValidVideoResolution()
    return
  }
  const rev = ++stageRevision
  stagedHistorySource.value = null
  stagingHistory.value = true
  try {
    const { data } = await api.stageErasureHistoryEpisode(episode.chapter_id)
    if (rev !== stageRevision) return
    stagedHistoryCache.value = { ...stagedHistoryCache.value, [episode.chapter_id]: data }
    stagedHistorySource.value = data
    ensureValidVideoResolution()
  } catch (error) {
    if (rev === stageRevision) {
      selectedHistoryChapterId.value = null
      uploadError.value = error instanceof Error ? error.message : tr('剧集视频准备失败')
      notice.error(uploadError.value)
    }
  } finally {
    if (rev === stageRevision) stagingHistory.value = false
  }
}

async function handleSelectedFile(file: File | undefined) {
  if (!file || uploading.value || submitting.value) return
  uploadError.value = ''
  clearReEditLineage()
  const allowedExts = (capabilities.value?.extensions ?? ['mp4', 'm4v', 'mov', 'webm', 'mkv']).map(ext => ext.toLowerCase())
  const ext = file.name.split('.').pop()?.toLowerCase() || ''
  if (allowedExts.length && !allowedExts.includes(ext)) {
    uploadError.value = tr('仅支持 {p0} 视频格式', { p0: allowedExts.map(e => e.toUpperCase()).join(' / ') })
    notice.error(uploadError.value)
    return
  }
  const maxBytes = capabilities.value?.max_bytes ?? (activeKind.value === 'enhance_video' ? 5 * 1024 ** 3 : 3 * 1024 ** 3)
  if (file.size > maxBytes) {
    uploadError.value = tr('视频文件过大，不能超过 {p0} GB', { p0: maxUploadGb.value })
    return
  }
  uploading.value = true
  try {
    const probed = await probeLocalVideoFile(file)
    clearPreviewUrl()
    previewUrl.value = probed.objectUrl
    pendingUploadFile.value = file
    uploaded.value = {
      source_media_ref: '',
      source_url: probed.objectUrl,
      source_filename: probed.filename,
      size_bytes: probed.sizeBytes,
      duration_seconds: probed.durationSeconds,
      width: probed.width,
      height: probed.height,
      fps: null,
    }
    ensureValidVideoResolution()
  } catch (error) {
    uploadError.value = error instanceof Error ? error.message : tr('读取视频失败')
    notice.error(uploadError.value)
  } finally {
    uploading.value = false
  }
}

function onFileChange(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  void handleSelectedFile(file)
}

function hasDraggedFiles(event: DragEvent): boolean {
  const dt = event.dataTransfer
  if (!dt) return false
  if (dt.files && dt.files.length > 0) return true
  if (dt.types) return Array.from(dt.types).includes('Files')
  return false
}

function isLeavingContainer(event: DragEvent): boolean {
  const container = event.currentTarget as HTMLElement | null
  const related = event.relatedTarget as Node | null
  if (!container) return true
  return !related || !container.contains(related)
}

function dragVideo(event: DragEvent) {
  if (!hasDraggedFiles(event)) return
  event.preventDefault()
  const busy = uploading.value || submitting.value
  if (event.dataTransfer) {
    event.dataTransfer.dropEffect = busy ? 'none' : 'copy'
  }
  if (!busy) {
    dragDepth.value = 1
  }
}

function onFormDragLeave(event: DragEvent) {
  if (isLeavingContainer(event)) {
    dragDepth.value = 0
  }
}

function dropVideo(event: DragEvent) {
  if (!hasDraggedFiles(event)) return
  event.preventDefault()
  dragDepth.value = 0
  const file = event.dataTransfer?.files?.[0]
  if (!file || uploading.value || submitting.value) return
  if (sourceMode.value !== 'upload') {
    sourceMode.value = 'upload'
    resetHistorySelection()
  }
  void handleSelectedFile(file)
}

async function openHistory() {
  if (router) await router.push({ path: '/projects', query: { source: 'erasure' } })
}

async function navigateAfterSubmit(taskId: string | undefined) {
  if (!router) return
  if (taskId) {
    const detailPath = `/video-edit/${taskId}`
    const hasDetailRoute = typeof router.resolve === 'function'
      ? (router.resolve(detailPath)?.matched?.length ?? 0) > 0
      : true
    if (hasDetailRoute) {
      await router.push(detailPath)
      return
    }
  }
  await openHistory()
}

async function submitTask() {
  let source = activeSource.value
  if (!selectedModel.value || !source || !canSubmit.value) return
  submitting.value = true
  uploadError.value = ''
  try {
    if (sourceMode.value === 'upload' && pendingUploadFile.value && !source.source_media_ref) {
      uploadingOnSubmit.value = true
      const { data: uploadedData } = await api.uploadErasureVideo(pendingUploadFile.value)
      uploadingOnSubmit.value = false
      uploaded.value = uploadedData
      pendingUploadFile.value = null
      source = uploadedData
    }
    const isAudioWorkbenchFlow = activeKind.value === 'enhance_audio'
    const { data: created } = await api.createErasureTask({
      kind: activeKind.value,
      model_config_id: selectedModel.value.id,
      source_media_ref: source.source_media_ref,
      source_filename: source.source_filename,
      size_bytes: source.size_bytes,
      duration_seconds: source.duration_seconds,
      width: source.width,
      height: source.height,
      ...(isAudioWorkbenchFlow ? { start_immediately: false } : {}),
      params: currentSubmitParams.value,
    })
    resetUpload()
    resetHistorySelection()
    notice.success(
      isAudioWorkbenchFlow
        ? tr('已进入音频增强工作台，右侧创作助手将为你生成具体提示词')
        : tr('已提交视频编辑任务，正在进入效果对比详情页'),
    )
    await navigateAfterSubmit(created?.id)
  } catch (error) {
    uploadError.value = error instanceof Error ? error.message : tr('提交失败')
    notice.error(uploadError.value)
  } finally {
    uploadingOnSubmit.value = false
    stagingHistory.value = false
    submitting.value = false
  }
}

watch(() => props.kind, next => {
  if (next && next !== activeKind.value) {
    activeKind.value = next
    void loadCapabilities({ preserveSource: true })
  }
})

watch(() => injectedRoute?.query.kind, next => {
  const parsed = normalizeErasureKind(next)
  if (parsed && parsed !== activeKind.value && !hydratingFromTask.value) {
    activeKind.value = parsed
    void loadCapabilities({ preserveSource: true })
  }
})

watch(() => injectedRoute?.query.from, next => {
  const fromId = normalizeQueryString(next)
  if (fromId && fromId !== parentTaskId.value) {
    void hydrateFromExistingTask(fromId)
  }
})

onMounted(() => {
  const fromId = normalizeQueryString(injectedRoute?.query.from)
  if (fromId) {
    void hydrateFromExistingTask(fromId)
  } else {
    void loadCapabilities()
  }
})

onBeforeUnmount(() => {
  loadRevision += 1
  fromTaskRevision += 1
  clearPreviewUrl()
})
</script>

<template>
  <CreationEntryShell
    :eyebrow="meta.eyebrow"
    :description="meta.description"
    width="wide"
  >
    <template #title>
      {{ meta.titleLead }}<span class="creation-entry-accent">{{ meta.titleAccent }}</span>
    </template>

    <div class="erasure-kind-bar">
      <nav
        class="erasure-kind-tabs"
        :style="{ '--active-kind-idx': activeKindIndex }"
        :aria-label="tr('处理类型')"
      >
        <span class="erasure-kind-thumb" aria-hidden="true" />
        <button
          type="button"
          class="erasure-kind-tab"
          :class="{ 'is-active': activeKind === 'remove_watermark' }"
          data-erasure-kind="remove_watermark"
          :aria-pressed="activeKind === 'remove_watermark'"
          :disabled="submitting || uploading || stagingHistory"
          @click="selectKind('remove_watermark')"
        >
          <Eraser :size="15" />
          <span>{{ tr('AI 去水印') }}</span>
        </button>
        <button
          type="button"
          class="erasure-kind-tab"
          :class="{ 'is-active': activeKind === 'remove_subtitles' }"
          data-erasure-kind="remove_subtitles"
          :aria-pressed="activeKind === 'remove_subtitles'"
          :disabled="submitting || uploading || stagingHistory"
          @click="selectKind('remove_subtitles')"
        >
          <Captions :size="15" />
          <span>{{ tr('AI 去字幕') }}</span>
        </button>
        <button
          type="button"
          class="erasure-kind-tab"
          :class="{ 'is-active': activeKind === 'enhance_video' }"
          data-erasure-kind="enhance_video"
          :aria-pressed="activeKind === 'enhance_video'"
          :disabled="submitting || uploading || stagingHistory"
          @click="selectKind('enhance_video')"
        >
          <Sparkles :size="15" />
          <span>{{ tr('视频增强') }}</span>
        </button>
        <button
          type="button"
          class="erasure-kind-tab"
          :class="{ 'is-active': activeKind === 'enhance_audio' }"
          data-erasure-kind="enhance_audio"
          :aria-pressed="activeKind === 'enhance_audio'"
          :disabled="submitting || uploading || stagingHistory"
          @click="selectKind('enhance_audio')"
        >
          <Volume2 :size="15" />
          <span>{{ tr('音频增强') }}</span>
        </button>
      </nav>
    </div>

    <div
      v-if="reEditSourceTask"
      class="reedit-banner"
      data-test="reedit-banner"
      role="status"
    >
      <div class="reedit-banner__copy">
        <RotateCcw :size="15" aria-hidden="true" />
        <span>
          {{ tr('正在基于「{p0}」{p1}的配置重新编辑，微调参数后提交将自动记入同一视频的新版本。', {
            p0: reEditSourceTask.source_filename,
            p1: reEditSourceTask.version_number ? ` V${reEditSourceTask.version_number} ` : '',
          }) }}
        </span>
      </div>
      <button
        type="button"
        class="reedit-banner__dismiss"
        :aria-label="tr('解除版本关联')"
        @click="clearReEditLineage"
      >
        <X :size="14" />
      </button>
    </div>

    <section v-if="capabilityError && !capabilities" class="state-card state-card--error" role="alert">
      <span>{{ capabilityError }}</span>
      <AppButton variant="secondary" size="sm" @click="loadCapabilities()">{{ tr('重新加载') }}</AppButton>
    </section>

    <div v-else-if="hydratingFromTask" class="state-card" role="status">
      <RefreshCcw class="spin" :size="20" />
      <span>{{ tr('正在载入原任务视频与编辑配置…') }}</span>
    </div>

    <form
      v-else
      class="erasure-form"
      :aria-busy="submitting"
      @submit.prevent="submitTask"
      @dragenter="dragVideo"
      @dragover="dragVideo"
      @dragleave="onFormDragLeave"
      @drop="dropVideo"
    >
      <label
        v-if="sourceMode === 'upload' && !uploaded"
        class="source-stage upload-zone"
        :class="{ 'is-uploading': uploading, 'is-dragging': dragDepth > 0 }"
      >
        <span class="source-stage-icon">
          <RefreshCcw v-if="uploading" class="spin" :size="26" />
          <UploadCloud v-else :size="27" />
        </span>
        <strong>
          {{ uploading ? tr('正在读取本地视频信息…') : dragDepth ? tr('松开即可载入视频预览') : tr('拖入待处理视频，或点击选择') }}
        </strong>
        <span>{{ limitDescription }} · {{ tr('失败任务不扣费') }}</span>
        <input
          type="file"
          :accept="acceptExtensions"
          :disabled="uploading"
          @change="onFileChange"
        />
      </label>

      <article
        v-else-if="activeSource"
        class="source-stage uploaded-file"
        :class="{ 'is-dragging': dragDepth > 0 }"
      >
        <div class="editor-source-header">
          <span class="source-stage-icon is-ready is-compact"><CheckCircle2 :size="20" /></span>
          <div class="uploaded-meta uploaded-meta--inline">
            <strong>{{ activeSource.source_filename }}</strong>
            <small>{{ fileMeta }}</small>
          </div>
          <AppButton
            type="button"
            variant="ghost"
            size="sm"
            class="change-source-btn"
            @click="sourceMode === 'upload' ? resetUpload() : clearStagedHistoryEpisode()"
          >
            <X :size="15" />{{ sourceMode === 'upload' ? tr('更换视频') : tr('重选剧集') }}
          </AppButton>
        </div>

        <VideoErasureEditor
          v-if="isRegionKind"
          v-model="erasureParams"
          :kind="activeKind"
          :video-url="activeVideoUrl"
          :width="activeSource.width"
          :height="activeSource.height"
          :duration-seconds="activeSource.duration_seconds"
        />

        <!-- Video / Audio Enhancement Workbench -->
        <div v-else class="enhance-workbench">
          <div class="enhance-preview-box">
            <video
              class="stage-video enhance-preview-video"
              controls
              preload="metadata"
              :poster="activeSource.poster_url ? mediaUrl(activeSource.poster_url) : undefined"
              :src="activeVideoUrl"
            />
          </div>

          <!-- Video Enhancement Config Panel -->
          <div v-if="activeKind === 'enhance_video'" class="enhance-config-panel" data-test="video-enhance-config">
            <div class="enhance-config-head">
              <div>
                <strong>{{ tr('目标清晰度档位') }}</strong>
                <small>{{ tr('按输出短边分辨率与帧率阶梯计费，支持整集长视频与剪辑成片') }}</small>
              </div>
            </div>
            <div class="resolution-grid" role="radiogroup" :aria-label="tr('目标清晰度')">
              <button
                v-for="opt in availableResolutions"
                :key="opt.value"
                type="button"
                class="resolution-card"
                :class="{ 'is-selected': enhanceResolution === opt.value && !opt.disabled }"
                :data-enhance-resolution="opt.value"
                :disabled="opt.disabled"
                role="radio"
                :aria-checked="enhanceResolution === opt.value && !opt.disabled"
                @click="enhanceResolution = opt.value"
              >
                <div class="resolution-card__top">
                  <span class="resolution-card__title">{{ opt.label }}</span>
                  <span v-if="opt.priceLabel" class="resolution-card__price">{{ opt.priceLabel }}</span>
                </div>
                <small class="resolution-card__hint">{{ opt.hint }}</small>
              </button>
            </div>
          </div>

          <!-- Audio Enhancement Config Panel (Clean & Uncramped Entry; Concrete Prompt Generated in Detail Workbench) -->
          <div v-else class="enhance-config-panel" data-test="audio-enhance-config">
            <div class="enhance-config-head">
              <div>
                <strong>{{ tr('声音增强方向') }}</strong>
                <small>{{ tr('进入详情工作台后，右侧创作助手将先结合视频画面生成具体提示词，确认无误后再开始合成') }}</small>
              </div>
            </div>

            <div class="audio-intent-grid" role="radiogroup" :aria-label="tr('声音增强方向')">
              <button
                v-for="preset in AUDIO_INTENT_PRESETS"
                :key="preset.id"
                type="button"
                class="resolution-card audio-intent-card"
                :class="{ 'is-selected': audioIntentPreset === preset.id }"
                :data-audio-preset="preset.id"
                role="radio"
                :aria-checked="audioIntentPreset === preset.id"
                @click="selectAudioIntentPreset(preset.id)"
              >
                <span class="resolution-card__title">{{ preset.label }}</span>
                <small class="resolution-card__hint">{{ preset.hint }}</small>
              </button>
            </div>

            <div v-if="copiedAudioPrompt" class="audio-inherited-note" data-test="audio-inherited-note">
              <Bot :size="14" aria-hidden="true" />
              <span>{{ tr('已继承原版本声音提示词，进入工作台后可手动或通过右侧创作助手继续微调') }}</span>
            </div>

            <label class="audio-param-field">
              <span>{{ tr('补充创作要求（选填）') }}</span>
              <input
                v-model="audioInitialWish"
                type="text"
                class="audio-wish-input"
                data-test="audio-initial-wish"
                maxlength="300"
                :placeholder="tr('例如：古风室内烛火与夜风，不要背景音乐')"
              />
            </label>

            <div class="audio-params-row">
              <label class="audio-param-field">
                <span>{{ tr('输出音轨格式') }}</span>
                <AppSelect
                  v-model="audioOutputFormat"
                  :options="audioFormatOptions"
                  :ariaLabel="tr('输出音轨格式')"
                />
              </label>
              <label class="audio-param-field">
                <span>{{ tr('采样率') }}</span>
                <AppSelect
                  v-model="audioSampleRateString"
                  :options="audioSampleRateOptions"
                  :ariaLabel="tr('采样率')"
                />
              </label>
            </div>
          </div>
        </div>
      </article>

      <div v-else-if="sourceMode === 'history' && stagingHistory" class="source-stage state-card">
        <RefreshCcw class="spin" :size="20" />
        <span>{{ tr('正在载入剧集视频用于画面预览与参数配置…') }}</span>
      </div>

      <div v-else-if="sourceMode === 'history'" class="source-stage history-selector">
        <div class="history-column">
          <strong>{{ tr('已制作项目') }}</strong>
          <span v-if="loadingHistory" class="history-state"><RefreshCcw class="spin" :size="15" /> {{ tr('正在加载…') }}</span>
          <span v-else-if="!historyProjects.length" class="history-state">{{ tr('暂无包含已完成视频的项目') }}</span>
          <button
            v-for="project in historyProjects"
            :key="project.id"
            type="button"
            class="history-option"
            :class="{ 'is-selected': selectedHistoryProjectId === project.id }"
            :data-history-project="project.id"
            @click="selectHistoryProject(project)"
          >
            <span><strong>{{ project.name }}</strong><small>{{ project.available_episode_count }} {{ tr('集可处理') }}</small></span>
            <ChevronRight :size="16" />
          </button>
        </div>
        <div class="history-column">
          <strong>{{ tr('选择剧集视频') }}</strong>
          <span v-if="selectedHistoryProjectId === null" class="history-state">{{ tr('请先选择左侧项目') }}</span>
          <span v-else-if="loadingEpisodes" class="history-state"><RefreshCcw class="spin" :size="15" /> {{ tr('正在读取剧集…') }}</span>
          <button
            v-for="episode in historyEpisodes"
            v-else
            :key="episode.chapter_id"
            type="button"
            class="history-option history-episode"
            :class="{ 'is-selected': selectedHistoryChapterId === episode.chapter_id }"
            :data-history-episode="episode.chapter_id"
            :disabled="!episode.available || (activeKind === 'enhance_audio' && episode.duration_seconds > maxAudioDurationSeconds)"
            @click="selectHistoryEpisode(episode)"
          >
            <span>
              <strong>{{ episode.name }}</strong>
              <small v-if="episode.available && !(activeKind === 'enhance_audio' && episode.duration_seconds > maxAudioDurationSeconds)">
                {{ episode.has_export ? tr('已合成成片') : tr('{p0} 个镜头', { p0: episode.scene_count }) }}
                · {{ formatDuration(episode.duration_seconds) }}
                <template v-if="episode.size_bytes"> · {{ formatFileSize(episode.size_bytes) }}</template>
              </small>
              <small v-else-if="episode.available && activeKind === 'enhance_audio' && episode.duration_seconds > maxAudioDurationSeconds">
                {{ tr('时长 {p0} 超过音频增强 6 分钟上限', { p0: formatDuration(episode.duration_seconds) }) }}
              </small>
              <small v-else>{{ episode.unavailable_reason }}</small>
            </span>
            <CheckCircle2 v-if="selectedHistoryChapterId === episode.chapter_id" :size="17" />
          </button>
        </div>
      </div>

      <!-- Allow editing audio prompt even before uploading if desired, or keep clean inside uploaded stage -->
      <CreationConfigBar :modes-label="tr('来源类型')">
        <template #modes>
          <AppButton
            variant="soft"
            size="sm"
            type="button"
            :active="sourceMode === 'upload'"
            data-source-mode="upload"
            :aria-pressed="sourceMode === 'upload'"
            @click="selectSourceMode('upload')"
          >
            <UploadCloud :size="15" />{{ tr('上传视频') }}
          </AppButton>
          <AppButton
            variant="soft"
            size="sm"
            type="button"
            :active="sourceMode === 'history'"
            data-source-mode="history"
            :aria-pressed="sourceMode === 'history'"
            @click="selectSourceMode('history')"
          >
            <History :size="15" />{{ tr('已制作视频') }}
          </AppButton>
          <AppButton variant="soft" size="sm" type="button" @click="openHistory">
            <FolderOpen :size="15" />{{ tr('我的创作') }}
          </AppButton>
        </template>

        <AppSelect
          v-if="activeKind === 'enhance_audio'"
          v-model="selectedAgentModelId"
          class="erasure-agent-model-select"
          data-test="audio-agent-model-select"
          :options="audioAgentModelOptions"
          :ariaLabel="tr('选择提示词助手模型')"
          :menu-label="tr('提示词创作助手模型')"
          :disabled="loadingAudioAgentCapabilities || !(audioAgentCapabilities?.models.length)"
        >
          <template #leading><Bot :size="15" /></template>
        </AppSelect>

        <AppSelect
          v-if="modelOptions.length"
          v-model="selectedModelId"
          class="erasure-model-select"
          :options="modelOptions"
          :ariaLabel="tr('处理通道与单价')"
        >
          <template #leading><component :is="kindIcon" :size="15" /></template>
        </AppSelect>
        <span v-else-if="loadingCapabilities" class="erasure-loading-chip" aria-live="polite">
          <RefreshCcw class="spin" :size="13" />
          <span>{{ tr('正在加载处理通道…') }}</span>
        </span>
        <span v-else class="erasure-unconfigured">{{ tr('暂未配置可用模型') }}</span>

        <span v-if="selectedModel" class="erasure-rate-chip">
          <Coins :size="14" />
          <span>{{ formatModelRateChip(selectedModel) }}</span>
          <small v-if="selectedModel.discount_description">{{ selectedModel.discount_description }}</small>
        </span>
      </CreationConfigBar>

      <div class="erasure-summary-field">
        <span class="erasure-summary-label">{{ tr('预估费用') }}</span>
        <strong class="erasure-summary-cost">
          {{ estimatedCost !== null ? money(estimatedCost) : tr('选择视频后自动估算') }}
        </strong>
        <small class="erasure-summary-note">
          {{ paramsSummary }} · {{ activeKind === 'enhance_audio' ? tr('先进入工作台由创作助手生成提示词，确认前不扣音频合成费') : tr('提交后自动进入生成前后对比详情页') }}
        </small>
      </div>

      <p v-if="!loadingCapabilities && capabilities && !capabilities.models.length" class="form-error" role="alert">
        {{ tr('暂未配置可用模型，请先在模型配置中启用或从开放平台同步。') }}
      </p>
      <p v-else-if="regionsMissing" class="form-error" role="alert">
        {{ tr('指定区域识别模式下，请至少添加一个识别区域（或切换为全画面自动识别）') }}
      </p>
      <p v-else-if="videoEnhanceValidationError" class="form-error" role="alert">
        {{ videoEnhanceValidationError }}
      </p>
      <p v-else-if="audioDurationExceededError" class="form-error" role="alert">
        {{ audioDurationExceededError }}
      </p>
      <p
        v-else-if="activeKind === 'enhance_audio' && !loadingAudioAgentCapabilities && audioAgentCapabilities && !audioAgentCapabilities.models.length"
        class="form-error"
        role="alert"
      >
        {{ tr('暂未配置可用的提示词助手模型，请先在模型配置中启用文本或视觉助手模型。') }}
      </p>
      <p v-else-if="uploadError" class="form-error" role="alert">{{ uploadError }}</p>

      <AppButton class="create-erasure" variant="primary" size="lg" block type="submit" :disabled="!canSubmit" :loading="submitting">
        <span>
          <Sparkles v-if="!submitting" :size="18" />
          {{ submitting
            ? (uploadingOnSubmit ? tr('正在上传视频…') : stagingHistory ? tr('正在准备已制作视频…') : meta.submittingLabel)
            : (activeSource && missingAudioAgentModel ? tr('请先选择提示词助手模型') : meta.submitLabel) }}
        </span>
        <ArrowRight v-if="!submitting" class="create-arrow" :size="18" />
      </AppButton>
    </form>
  </CreationEntryShell>
</template>

<style scoped>
.erasure-kind-bar { display: flex; justify-content: center; margin: -10px 0 18px; }
.erasure-kind-tabs { position: relative; display: inline-grid; grid-template-columns: repeat(4, minmax(124px, 1fr)); padding: 4px; border: 1px solid var(--app-border); border-radius: 12px; background: var(--app-surface-muted); box-shadow: inset 0 1px 2px rgb(15 23 42 / 4%); }
.erasure-kind-thumb { position: absolute; top: 4px; bottom: 4px; left: 4px; width: calc((100% - 8px) / 4); border: 1px solid color-mix(in srgb, var(--app-accent) 26%, var(--app-border)); border-radius: 9px; background: var(--app-surface); box-shadow: 0 2px 8px rgb(15 23 42 / 7%); transform: translate3d(calc(var(--active-kind-idx, 0) * 100%), 0, 0); transition: transform .22s cubic-bezier(.22, 1, .36, 1); pointer-events: none; }
.erasure-kind-tab { position: relative; z-index: 1; display: inline-flex; min-width: 124px; min-height: 36px; align-items: center; justify-content: center; gap: 7px; padding: 0 14px; border: 0; border-radius: 9px; color: var(--app-text-secondary); background: transparent; font: inherit; font-size: 13px; font-weight: 600; cursor: pointer; transition: color .16s ease; }
.erasure-kind-tab:focus:not(:focus-visible) { outline: none; }
.erasure-kind-tab:hover:not(.is-active):not(:disabled) { color: var(--app-text); }
.erasure-kind-tab.is-active { color: var(--app-accent); }
.erasure-kind-tab:focus-visible { outline: 2px solid var(--app-accent); outline-offset: 1px; }
.erasure-kind-tab:disabled { opacity: .55; cursor: not-allowed; }

.reedit-banner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 14px;
  padding: 10px 14px;
  border: 1px solid color-mix(in srgb, var(--app-accent) 30%, var(--app-border));
  border-radius: 12px;
  color: var(--app-text);
  background: var(--app-accent-soft);
  font-size: 12px;
}
.reedit-banner__copy {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}
.reedit-banner__copy svg {
  flex: 0 0 auto;
  color: var(--app-accent);
}
.reedit-banner__dismiss {
  display: grid;
  width: 24px;
  height: 24px;
  place-items: center;
  border: 0;
  border-radius: 6px;
  color: var(--app-text-secondary);
  background: transparent;
  cursor: pointer;
}
.reedit-banner__dismiss:hover {
  color: var(--app-text);
  background: color-mix(in srgb, var(--app-text) 8%, transparent);
}

.erasure-form { display: grid; }
.state-card { display: flex; min-height: 232px; align-items: center; justify-content: center; gap: 10px; border: 1px dashed var(--app-border-strong); border-radius: 16px; background: var(--app-surface); color: var(--app-text-secondary); }
.state-card--error { flex-direction: column; color: var(--creation-danger); }
.source-stage { position: relative; min-height: 232px; padding: 26px; border: 1px dashed var(--app-border-strong); border-radius: 16px; background: var(--app-surface); box-sizing: border-box; }
.upload-zone { display: flex; align-items: center; justify-content: center; flex-direction: column; gap: 9px; color: var(--app-accent); cursor: pointer; transition: border-color .15s ease, background-color .15s ease, box-shadow .15s ease; }
.upload-zone:focus-within, .upload-zone.is-dragging { outline: 2px solid var(--app-accent); outline-offset: 2px; }
.upload-zone:hover, .upload-zone.is-dragging, .upload-zone.is-uploading { border-color: var(--app-accent); background: var(--app-accent-soft); box-shadow: var(--app-shadow); }
.upload-zone strong { color: var(--app-text); font-size: 14px; font-weight: 600; }
.upload-zone > span:not(.source-stage-icon) { color: var(--app-text-secondary); font-size: 11px; text-align: center; }
.upload-zone input { position: absolute; width: 1px; height: 1px; opacity: 0; pointer-events: none; }
.source-stage-icon { display: grid; width: 50px; height: 50px; margin-bottom: 3px; place-items: center; border: 1px solid var(--app-border); border-radius: 14px; color: var(--app-accent); background: var(--app-surface); box-shadow: var(--app-shadow); }
.source-stage-icon.is-compact { width: 38px; height: 38px; margin-bottom: 0; border-radius: 10px; }
.source-stage-icon.is-ready { color: var(--creation-success); background: color-mix(in srgb, var(--creation-success) 10%, var(--app-surface)); }
.uploaded-file { position: relative; display: grid; gap: 14px; padding: 18px 20px; border-style: solid; transition: border-color .15s ease, box-shadow .15s ease; }
.uploaded-file.is-dragging { border-color: var(--app-accent); box-shadow: 0 0 0 3px color-mix(in srgb, var(--app-accent) 16%, transparent); }
.editor-source-header { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; }
.uploaded-meta { display: grid; justify-items: center; gap: 4px; max-width: 100%; }
.uploaded-meta--inline { justify-items: start; flex: 1; min-width: 0; }
.uploaded-meta strong { max-width: 100%; color: var(--app-text); font-size: 14px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.uploaded-meta small { color: var(--app-text-secondary); font-size: 11px; }
.change-source-btn { flex: 0 0 auto; }

.enhance-workbench {
  display: grid;
  grid-template-columns: minmax(0, 1.1fr) minmax(300px, 0.9fr);
  gap: 16px;
  align-items: stretch;
}
.enhance-preview-box {
  display: grid;
  place-items: center;
  min-height: 240px;
  max-height: 420px;
  overflow: hidden;
  border: 1px solid var(--app-border);
  border-radius: 14px;
  background: #0e1118;
}
.enhance-preview-video {
  display: block;
  width: 100%;
  max-height: 418px;
  object-fit: contain;
}
.enhance-config-panel {
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding: 15px 16px;
  border: 1px solid var(--app-border);
  border-radius: 14px;
  background: var(--app-surface-muted);
}
.enhance-config-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
}
.enhance-config-head strong {
  display: block;
  color: var(--app-text);
  font-size: 13px;
  font-weight: 680;
}
.enhance-config-head small {
  display: block;
  margin-top: 3px;
  color: var(--app-text-secondary);
  font-size: 11.5px;
  line-height: 1.45;
}
.resolution-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
  margin-top: 2px;
}
.resolution-card {
  display: grid;
  gap: 4px;
  padding: 12px 13px;
  border: 1px solid var(--app-border);
  border-radius: 11px;
  color: var(--app-text);
  background: var(--app-surface);
  font: inherit;
  text-align: left;
  cursor: pointer;
  transition: border-color .16s ease, background-color .16s ease, box-shadow .16s ease;
}
.resolution-card:hover:not(:disabled):not(.is-selected) {
  border-color: var(--app-border-strong);
}
.resolution-card.is-selected {
  border-color: var(--app-accent);
  color: var(--app-accent);
  background: var(--app-accent-soft);
  box-shadow: 0 2px 10px rgb(91 92 246 / 10%);
}
.resolution-card:focus-visible {
  outline: 2px solid var(--app-accent);
  outline-offset: 1px;
}
.resolution-card:disabled {
  opacity: .52;
  cursor: not-allowed;
}
.resolution-card__top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
}
.resolution-card__title {
  font-size: 13px;
  font-weight: 680;
}
.resolution-card__price {
  display: inline-flex;
  align-items: center;
  height: 20px;
  padding: 0 7px;
  border-radius: 999px;
  color: var(--app-accent);
  background: var(--app-accent-soft);
  font-size: 11px;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}
.resolution-card.is-selected .resolution-card__price {
  color: var(--wb-on-accent, #fff);
  background: var(--app-accent);
}
.resolution-card__hint {
  color: var(--app-text-muted);
  font-size: 11px;
}
.resolution-card.is-selected .resolution-card__hint {
  color: var(--app-accent);
}

.audio-intent-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 9px;
}
.audio-intent-card {
  padding: 10px 12px;
}
.audio-inherited-note {
  display: flex;
  align-items: center;
  gap: 7px;
  padding: 8px 10px;
  border: 1px solid color-mix(in srgb, var(--app-accent) 26%, var(--app-border));
  border-radius: 9px;
  color: var(--app-accent);
  background: var(--app-accent-soft);
  font-size: 11.5px;
  line-height: 1.4;
}
.audio-inherited-note svg {
  flex: 0 0 auto;
}
.audio-wish-input {
  width: 100%;
  height: 36px;
  padding: 0 11px;
  box-sizing: border-box;
  border: 1px solid var(--app-border);
  border-radius: 9px;
  color: var(--app-text);
  background: var(--app-surface);
  font: inherit;
  font-size: 12.5px;
  transition: border-color .15s ease, box-shadow .15s ease;
}
.audio-wish-input::placeholder {
  color: var(--app-text-muted);
}
.audio-wish-input:focus {
  outline: none;
  border-color: var(--app-accent);
  box-shadow: 0 0 0 3px color-mix(in srgb, var(--app-accent) 16%, transparent);
}
.audio-params-row {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}
.audio-param-field {
  display: grid;
  gap: 5px;
}
.audio-param-field > span {
  color: var(--app-text-secondary);
  font-size: 11.5px;
  font-weight: 600;
}

.history-selector { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; border-style: solid; }
.history-column { display: flex; min-height: 166px; max-height: 280px; overflow: auto; padding: 13px; flex-direction: column; gap: 8px; border: 1px solid var(--app-border); border-radius: 14px; background: var(--app-surface-muted); }
.history-column > strong { padding: 2px 3px 5px; color: var(--app-text-secondary); font-size: 11px; }
.history-state { display: flex; flex: 1; align-items: center; justify-content: center; gap: 7px; color: var(--app-text-muted); font-size: 11px; text-align: center; }
.history-option { display: flex; width: 100%; padding: 11px 12px; align-items: center; justify-content: space-between; gap: 10px; border: 1px solid transparent; border-radius: 10px; color: var(--app-text); background: var(--app-surface); font: inherit; text-align: left; cursor: pointer; }
.history-option > span { display: grid; gap: 3px; }
.history-option strong { font-size: 12px; }
.history-option small { color: var(--app-text-muted); font-size: 10px; line-height: 1.45; }
.history-option.is-selected { border-color: var(--app-accent); color: var(--app-accent); background: var(--app-accent-soft); }
.history-option:disabled { opacity: .58; cursor: not-allowed; }
.history-episode:disabled small { color: var(--creation-danger); }
.erasure-agent-model-select { width: 224px; max-width: 100%; }
.erasure-model-select { width: 244px; max-width: 100%; }
.erasure-loading-chip { display: inline-flex; align-items: center; gap: 6px; height: 34px; padding: 0 12px; border: 1px solid var(--app-border); border-radius: 9px; color: var(--app-text-secondary); background: var(--app-surface-muted); font-size: 12px; font-weight: 550; white-space: nowrap; }
.erasure-unconfigured { display: inline-flex; align-items: center; height: 34px; padding: 0 8px; color: var(--creation-danger); font-size: 12px; font-weight: 600; }
.erasure-rate-chip { display: inline-flex; align-items: center; gap: 5px; height: 34px; padding: 0 11px; border: 1px solid var(--app-border); border-radius: 9px; color: var(--app-text-secondary); background: var(--app-surface-muted); font-size: 12px; font-weight: 600; white-space: nowrap; }
.erasure-rate-chip small { color: var(--app-accent); font-weight: 500; }
.erasure-summary-field { display: flex; min-height: 44px; flex-wrap: wrap; align-items: center; gap: 10px 14px; margin-top: 10px; padding: 8px 14px; border: 1px solid var(--app-border); border-radius: 12px; background: var(--app-surface); box-shadow: var(--app-shadow); }
.erasure-summary-label { flex: 0 0 auto; color: var(--app-text-secondary); font-size: 11px; font-weight: 650; }
.erasure-summary-cost { color: var(--app-accent); font-size: 13px; font-weight: 700; }
.erasure-summary-note { margin-left: auto; color: var(--app-text-muted); font-size: 11px; }
.form-error { margin: 11px 0 0; color: var(--creation-danger); font-size: 12px; }
.create-erasure { position: relative; display: inline-flex; width: 100%; min-height: 52px; align-items: center; justify-content: center; margin-top: 14px; padding: 0 52px; border: 1px solid #5354ed; border-radius: 13px; color: #fff; background: #5b5cf6; box-shadow: 0 14px 30px rgb(91 92 246 / 22%); font-size: 14px; font-weight: 700; transition: transform .15s ease, background-color .15s ease, box-shadow .15s ease; }
.create-erasure > span { display: inline-flex; align-items: center; gap: 9px; }
.create-erasure .create-arrow { position: absolute; right: 20px; }
.create-erasure:hover:not(:disabled) { background: #4c4de8; box-shadow: 0 16px 34px rgb(91 92 246 / 28%); transform: translateY(-1px); }
.spin { animation: spin .9s linear infinite; }
@keyframes spin { to { transform: rotate(360deg); } }
@media (max-width: 760px) {
  .erasure-kind-tabs { width: 100%; grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .erasure-kind-thumb { display: none; }
  .erasure-kind-tab { min-width: 0; }
  .erasure-kind-tab.is-active { background: var(--app-surface); box-shadow: 0 1px 4px rgb(15 23 42 / 8%); }
  .enhance-workbench { grid-template-columns: 1fr; }
  .erasure-agent-model-select,
  .erasure-model-select { width: 100%; }
  .source-stage { min-height: 190px; padding: 18px 14px; }
  .history-selector { grid-template-columns: 1fr; }
  .erasure-summary-note { margin-left: 0; }
}
@media (prefers-reduced-motion: reduce) { .spin, .create-erasure, .erasure-kind-tab, .erasure-kind-thumb { transition: none; animation: none; } }
</style>
