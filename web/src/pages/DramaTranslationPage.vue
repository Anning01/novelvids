<script setup lang="ts">
import { computed, getCurrentInstance, inject, onBeforeUnmount, onMounted, ref } from 'vue'
import { routerKey } from 'vue-router'
import {
  ArrowRight,
  BookOpen,
  Check,
  CheckCircle2,
  ChevronRight,
  Coins,
  FileText,
  FolderOpen,
  Globe2,
  History,
  Loader2,
  Plus,
  Search,
  SlidersHorizontal,
  Sparkles,
  Trash2,
  UploadCloud,
  X,
} from 'lucide-vue-next'
import AppButton from '@/components/AppButton.vue'
import AppSelect from '@/components/AppSelect.vue'
import CreationConfigBar from '@/components/CreationConfigBar.vue'
import CreationEntryShell from '@/components/CreationEntryShell.vue'
import { api } from '@/api'
import { money } from '@/features/billing/recordDisplay'
import { tr } from '@/i18n'
import { toGroupedSelectOption } from '@/shared/groupedModelOptions'
import { probeLocalVideoFile } from '@/shared/localVideoProbe'
import { notice } from '@/shared/notice'
import type {
  AudioOutputFormat,
  DialogueEnhancementLevel,
  DubbingCapabilities,
  DubbingGlossaryEntry,
  DubbingMode,
  ErasureHistoryEpisode,
  ErasureHistoryProject,
  ErasureUploadResult,
  SubtitleUploadResult,
} from '@/types'

type SourceMode = 'upload' | 'history'
type RegionFilter = 'popular' | 'all' | '东南亚' | '欧洲' | '拉美' | '日韩' | '中东'

interface StagedDubbingVideoItem extends ErasureUploadResult {
  localId: string
  file?: File
  objectUrl?: string
}

const injectedRouter = inject(routerKey, null)
const fallbackRouter = getCurrentInstance()?.appContext.config.globalProperties.$router as
  | {
      push: (to: string | { path: string; query?: Record<string, string> }) => Promise<unknown> | unknown
      resolve?: (to: string) => { matched?: unknown[] }
    }
  | undefined
const router = injectedRouter ?? fallbackRouter

const capabilities = ref<DubbingCapabilities | null>(null)
const loadingCapabilities = ref(true)
const capabilityError = ref('')
const selectedModelId = ref('')

// Source selection: multi-file upload OR multi-episode project selection
const sourceMode = ref<SourceMode>('upload')
const isDraggingVideo = ref(false)
const isDraggingSubtitle = ref(false)
const uploadingCount = ref(0)
const uploadedItems = ref<StagedDubbingVideoItem[]>([])
const videoFileInput = ref<HTMLInputElement | null>(null)
let stagedVideoSeq = 0

const historyProjects = ref<ErasureHistoryProject[]>([])
const historyEpisodes = ref<ErasureHistoryEpisode[]>([])
const selectedProjectId = ref<number | null>(null)
const selectedChapterIds = ref<number[]>([])
const loadingProjects = ref(false)
const loadingEpisodes = ref(false)

// Translation & Dubbing parameters
const selectedLanguages = ref<string[]>(['en'])
const regionFilter = ref<RegionFilter>('popular')
const langSearch = ref('')
const dubbingMode = ref<DubbingMode>('auto')
const dialogueEnhancement = ref<DialogueEnhancementLevel>('medium')
const outputFormat = ref<AudioOutputFormat>('wav')
const sampleRate = ref<16000 | 24000 | 32000 | 44100 | 48000>(44100)
const includeSubtitles = ref(true)
const includeSourceSubtitles = ref(true)

// Custom SRT subtitle upload (`custom_subtitle` mode)
const uploadingSubtitle = ref(false)
const uploadedSubtitle = ref<SubtitleUploadResult | null>(null)

// Glossaries / hotwords (`auto` mode, up to 20 entries)
const glossaries = ref<DubbingGlossaryEntry[]>([])
const newTermSource = ref('')
const newTermTarget = ref('')

// Submission state
const submitting = ref(false)
const submitProgressText = ref('')
let alive = true

const models = computed(() => capabilities.value?.models || [])
const selectedModel = computed(() => (
  models.value.find(item => String(item.id) === selectedModelId.value) || models.value[0] || null
))

const modelOptions = computed(() => models.value.map(item => {
  const grouped = toGroupedSelectOption({
    ...item,
    pricing: {
      type: 'drama_dubbing',
      currency: item.currency || 'CNY',
      billing_unit: 'minute',
      price_per_minute: item.price_per_minute,
    },
  })
  return {
    ...grouped,
    label: `${item.name} · ¥${item.price_per_minute}/${tr('分钟')}`,
  }
}))

const allLanguages = computed(() => capabilities.value?.languages || [])
const visibleLanguages = computed(() => {
  const kw = langSearch.value.trim().toLowerCase()
  return allLanguages.value.filter(item => {
    if (kw) {
      return (
        item.name.toLowerCase().includes(kw)
        || item.native_name.toLowerCase().includes(kw)
        || item.code.toLowerCase().includes(kw)
        || item.region.toLowerCase().includes(kw)
      )
    }
    if (regionFilter.value === 'popular') return item.popular
    if (regionFilter.value === 'all') return true
    return item.region.includes(regionFilter.value)
  })
})

const availableHistoryEpisodes = computed(() => (
  historyEpisodes.value.filter(ep => ep.available && ep.duration_seconds <= (capabilities.value?.max_duration_seconds || 360))
))

const allEpisodesSelected = computed(() => (
  availableHistoryEpisodes.value.length > 0
  && availableHistoryEpisodes.value.every(ep => selectedChapterIds.value.includes(ep.chapter_id))
))

const selectedSourceCount = computed(() => (
  sourceMode.value === 'upload' ? uploadedItems.value.length : selectedChapterIds.value.length
))

const totalSourceSeconds = computed(() => {
  if (sourceMode.value === 'upload') {
    return uploadedItems.value.reduce((sum, item) => sum + (item.duration_seconds || 0), 0)
  }
  const idSet = new Set(selectedChapterIds.value)
  return historyEpisodes.value
    .filter(ep => idSet.has(ep.chapter_id))
    .reduce((sum, ep) => sum + (ep.duration_seconds || 0), 0)
})

const totalBatchTasks = computed(() => selectedSourceCount.value * selectedLanguages.value.length)

const estimatedBatchCost = computed(() => {
  if (!selectedModel.value || totalSourceSeconds.value <= 0 || !selectedLanguages.value.length) return 0
  return (totalSourceSeconds.value / 60) * selectedModel.value.price_per_minute * selectedLanguages.value.length
})

const customSubtitleConflict = computed(() => (
  dubbingMode.value === 'custom_subtitle'
  && (selectedSourceCount.value > 1 || selectedLanguages.value.length > 1)
))

const canSubmit = computed(() => Boolean(
  selectedModel.value
  && selectedSourceCount.value > 0
  && selectedLanguages.value.length > 0
  && !uploadingCount.value
  && !uploadingSubtitle.value
  && !submitting.value
  && (dubbingMode.value === 'auto' || (uploadedSubtitle.value && !customSubtitleConflict.value)),
))

function formatDuration(seconds: number): string {
  const s = Math.max(0, Math.round(seconds || 0))
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`
}

function formatFileSize(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return '0 B'
  if (bytes >= 1024 ** 2) return `${(bytes / (1024 ** 2)).toFixed(1)} MB`
  return `${Math.max(1, Math.round(bytes / 1024))} KB`
}

function toggleLanguage(code: string) {
  if (dubbingMode.value === 'custom_subtitle') {
    selectedLanguages.value = [code]
    return
  }
  if (selectedLanguages.value.includes(code)) {
    if (selectedLanguages.value.length > 1) {
      selectedLanguages.value = selectedLanguages.value.filter(c => c !== code)
    }
  } else {
    if (selectedLanguages.value.length >= 10) {
      notice.info(tr('单次批量最多同时选择 10 种目标语言'))
      return
    }
    selectedLanguages.value = [...selectedLanguages.value, code]
  }
}

function setDubbingMode(mode: DubbingMode) {
  dubbingMode.value = mode
  if (mode === 'custom_subtitle' && selectedLanguages.value.length > 1) {
    selectedLanguages.value = [selectedLanguages.value[0] || 'en']
  }
}

function setOutputFormat(fmt: AudioOutputFormat) {
  outputFormat.value = fmt
  if (fmt === 'ogg_opus') sampleRate.value = 48000
}

function addGlossaryTerm() {
  const src = newTermSource.value.trim()
  const tgt = newTermTarget.value.trim()
  if (!src) return
  if (glossaries.value.length >= (capabilities.value?.max_glossaries || 20)) {
    notice.info(tr('术语表最多添加 20 组词条'))
    return
  }
  if (glossaries.value.some(g => g.source === src)) {
    notice.info(tr('该源词已在术语表中'))
    return
  }
  glossaries.value = [...glossaries.value, { source: src, ...(tgt ? { target: tgt } : {}) }]
  newTermSource.value = ''
  newTermTarget.value = ''
}

function removeGlossaryTerm(index: number) {
  glossaries.value = glossaries.value.filter((_, idx) => idx !== index)
}

function revokeStagedDubbingUrls(items: StagedDubbingVideoItem[]) {
  for (const item of items) {
    if (item.objectUrl) {
      URL.revokeObjectURL(item.objectUrl)
      item.objectUrl = undefined
    }
  }
}

async function handleVideoFiles(fileList: FileList | File[]) {
  const files = [...fileList]
  if (!files.length) return
  const allowedExts = (capabilities.value?.extensions ?? ['mp4', 'mov']).map(ext => ext.toLowerCase())
  const maxBytes = capabilities.value?.max_bytes ?? 200 * 1024 * 1024
  const minDur = capabilities.value?.min_duration_seconds ?? 4
  const maxDur = capabilities.value?.max_duration_seconds ?? 360

  uploadingCount.value += files.length
  for (const file of files) {
    try {
      const ext = file.name.split('.').pop()?.toLowerCase() || ''
      if (allowedExts.length && !allowedExts.includes(ext)) {
        throw new Error(tr('仅支持 {p0} 视频格式', { p0: allowedExts.map(e => e.toUpperCase()).join(' / ') }))
      }
      if (file.size <= 0) {
        throw new Error(tr('视频文件不能为空'))
      }
      if (file.size > maxBytes) {
        throw new Error(tr('单集视频不能超过 {p0}', { p0: formatFileSize(maxBytes) }))
      }
      const probed = await probeLocalVideoFile(file)
      if (!alive) {
        URL.revokeObjectURL(probed.objectUrl)
        return
      }
      if (probed.durationSeconds < minDur || probed.durationSeconds > maxDur) {
        URL.revokeObjectURL(probed.objectUrl)
        throw new Error(tr('单集视频时长需在 {p0}~{p1} 秒之间（当前 {p2} 秒）', {
          p0: minDur,
          p1: maxDur,
          p2: Math.round(probed.durationSeconds),
        }))
      }
      stagedVideoSeq += 1
      uploadedItems.value = [
        ...uploadedItems.value,
        {
          localId: `staged-${stagedVideoSeq}`,
          file,
          objectUrl: probed.objectUrl,
          source_media_ref: '',
          source_filename: probed.filename,
          size_bytes: probed.sizeBytes,
          duration_seconds: probed.durationSeconds,
          width: probed.width,
          height: probed.height,
        },
      ]
    } catch (err) {
      if (alive) notice.error(`${file.name}：${err instanceof Error ? err.message : tr('读取视频失败')}`)
    } finally {
      if (alive) uploadingCount.value = Math.max(0, uploadingCount.value - 1)
    }
  }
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

function triggerVideoFilePicker() {
  if (uploadingCount.value > 0 || submitting.value) return
  videoFileInput.value?.click()
}

function onVideoInputChange(event: Event) {
  const input = event.target as HTMLInputElement
  if (input.files?.length) void handleVideoFiles(input.files)
  input.value = ''
}

function onWorkspaceDragEnter(event: DragEvent) {
  if (!hasDraggedFiles(event)) return
  event.preventDefault()
  if (!uploadingCount.value && !submitting.value) {
    isDraggingVideo.value = true
  }
}

function onWorkspaceDragOver(event: DragEvent) {
  if (!hasDraggedFiles(event)) return
  event.preventDefault()
  const busy = uploadingCount.value > 0 || submitting.value
  if (event.dataTransfer) {
    event.dataTransfer.dropEffect = busy ? 'none' : 'copy'
  }
  if (!busy) {
    isDraggingVideo.value = true
  }
}

function onWorkspaceDragLeave(event: DragEvent) {
  if (isLeavingContainer(event)) {
    isDraggingVideo.value = false
  }
}

function onDropVideos(event: DragEvent) {
  if (!hasDraggedFiles(event)) return
  event.preventDefault()
  isDraggingVideo.value = false
  isDraggingSubtitle.value = false
  if (uploadingCount.value > 0 || submitting.value) return
  const files = Array.from(event.dataTransfer?.files ?? [])
  if (!files.length) return
  const srtFiles = files.filter(f => f.name.toLowerCase().endsWith('.srt'))
  const mediaFiles = files.filter(f => !f.name.toLowerCase().endsWith('.srt'))
  if (srtFiles[0] && dubbingMode.value === 'custom_subtitle' && !mediaFiles.length) {
    void handleSubtitleFile(srtFiles[0])
    return
  }
  if (sourceMode.value !== 'upload') {
    sourceMode.value = 'upload'
  }
  void handleVideoFiles(mediaFiles.length ? mediaFiles : files)
}

function removeUploadedVideo(localId: string) {
  const target = uploadedItems.value.find(item => item.localId === localId)
  if (target) revokeStagedDubbingUrls([target])
  uploadedItems.value = uploadedItems.value.filter(item => item.localId !== localId)
}

async function handleSubtitleFile(file: File | undefined) {
  if (!file || uploadingSubtitle.value || submitting.value) return
  uploadingSubtitle.value = true
  try {
    const res = await api.uploadDubbingSubtitle(file)
    if (alive) {
      uploadedSubtitle.value = res.data
      notice.success(tr('已解析 SRT 字幕：共 {p0} 条时间轴', { p0: res.data.cue_count }))
    }
  } catch (err) {
    if (alive) notice.error(err instanceof Error ? err.message : tr('SRT 字幕校验失败'))
  } finally {
    if (alive) uploadingSubtitle.value = false
  }
}

function onSubtitleInputChange(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  void handleSubtitleFile(file)
}

function onSubtitleDragEnter(event: DragEvent) {
  if (!hasDraggedFiles(event)) return
  event.preventDefault()
  isDraggingVideo.value = false
  if (!uploadingSubtitle.value && !submitting.value) {
    isDraggingSubtitle.value = true
  }
}

function onSubtitleDragOver(event: DragEvent) {
  if (!hasDraggedFiles(event)) return
  event.preventDefault()
  isDraggingVideo.value = false
  const busy = uploadingSubtitle.value || submitting.value
  if (event.dataTransfer) {
    event.dataTransfer.dropEffect = busy ? 'none' : 'copy'
  }
  if (!busy) {
    isDraggingSubtitle.value = true
  }
}

function onSubtitleDragLeave(event: DragEvent) {
  if (isLeavingContainer(event)) {
    isDraggingSubtitle.value = false
  }
}

function onDropSubtitle(event: DragEvent) {
  if (!hasDraggedFiles(event)) return
  event.preventDefault()
  isDraggingSubtitle.value = false
  isDraggingVideo.value = false
  const file = event.dataTransfer?.files?.[0]
  void handleSubtitleFile(file)
}

async function selectSourceMode(mode: SourceMode) {
  sourceMode.value = mode
  if (mode === 'history' && !historyProjects.value.length && !loadingProjects.value) {
    await loadHistoryProjects()
  }
}

async function loadHistoryProjects() {
  loadingProjects.value = true
  try {
    const res = await api.dubbingHistoryProjects('', 1, 50)
    if (!alive) return
    historyProjects.value = res.data.items
    if (res.data.items[0] && selectedProjectId.value === null) {
      await selectHistoryProject(res.data.items[0])
    }
  } catch (err) {
    if (alive) notice.error(err instanceof Error ? err.message : tr('加载项目列表失败'))
  } finally {
    if (alive) loadingProjects.value = false
  }
}

async function selectHistoryProject(project: ErasureHistoryProject) {
  selectedProjectId.value = project.id
  selectedChapterIds.value = []
  loadingEpisodes.value = true
  try {
    const res = await api.dubbingHistoryEpisodes(project.id)
    if (alive && selectedProjectId.value === project.id) {
      historyEpisodes.value = res.data
    }
  } catch (err) {
    if (alive) notice.error(err instanceof Error ? err.message : tr('读取项目剧集失败'))
  } finally {
    if (alive) loadingEpisodes.value = false
  }
}

function isEpisodeSelectable(ep: ErasureHistoryEpisode): boolean {
  return ep.available && ep.duration_seconds <= (capabilities.value?.max_duration_seconds || 360)
}

function episodeDisabledReason(ep: ErasureHistoryEpisode): string {
  if (!ep.available) return ep.unavailable_reason || tr('该集视频尚未就绪')
  const maxSec = capabilities.value?.max_duration_seconds || 360
  if (ep.duration_seconds > maxSec) return tr('单集超过 {p0} 秒上限', { p0: maxSec })
  return ''
}

function toggleHistoryEpisode(ep: ErasureHistoryEpisode) {
  if (!isEpisodeSelectable(ep)) return
  if (dubbingMode.value === 'custom_subtitle') {
    selectedChapterIds.value = [ep.chapter_id]
    return
  }
  selectedChapterIds.value = selectedChapterIds.value.includes(ep.chapter_id)
    ? selectedChapterIds.value.filter(id => id !== ep.chapter_id)
    : [...selectedChapterIds.value, ep.chapter_id]
}

function toggleSelectAllEpisodes() {
  if (allEpisodesSelected.value) {
    selectedChapterIds.value = []
  } else {
    selectedChapterIds.value = availableHistoryEpisodes.value.map(ep => ep.chapter_id)
  }
}

async function openHistory() {
  if (router) await router.push({ path: '/projects', query: { source: 'dubbing' } })
}

async function navigateAfterBatchSubmit(created: Array<{ id?: string }>) {
  if (!router) return
  if (created.length === 1 && created[0]?.id) {
    const detailPath = `/drama-translation/${created[0].id}`
    const hasDetailRoute = typeof router.resolve === 'function'
      ? (router.resolve(detailPath)?.matched?.length ?? 0) > 0
      : false
    if (hasDetailRoute) {
      notice.success(tr('已提交短剧出海译制任务，正在进入译制对比详情页'))
      await router.push(detailPath)
      return
    }
  }
  notice.success(tr('已提交 {p0} 条短剧出海译制任务，正在前往「我的创作」查看进度', { p0: created.length }))
  await openHistory()
}

async function loadCapabilities() {
  loadingCapabilities.value = true
  capabilityError.value = ''
  try {
    const res = await api.dubbingCapabilities()
    if (!alive) return
    capabilities.value = res.data
    selectedModelId.value = String(res.data.models[0]?.id || '')
  } catch (err) {
    if (alive) capabilityError.value = err instanceof Error ? err.message : tr('加载短剧出海能力配置失败')
  } finally {
    if (alive) loadingCapabilities.value = false
  }
}

async function submitBatch() {
  if (!canSubmit.value || !selectedModel.value) return
  submitting.value = true
  submitProgressText.value = ''
  try {
    if (sourceMode.value === 'upload') {
      const pending = uploadedItems.value.filter(item => item.file && !item.source_media_ref)
      for (let i = 0; i < pending.length; i += 1) {
        const current = pending[i]!
        submitProgressText.value = pending.length > 1
          ? tr('正在上传视频 ({p0}/{p1})…', { p0: i + 1, p1: pending.length })
          : tr('正在上传视频…')
        const res = await api.uploadDubbingVideo(current.file!)
        if (!alive) return
        current.source_media_ref = res.data.source_media_ref
        current.duration_seconds = res.data.duration_seconds
        current.width = res.data.width
        current.height = res.data.height
        current.size_bytes = res.data.size_bytes
        current.file = undefined
      }
    }

    submitProgressText.value = tr('正在提交译制队列…')
    const items = sourceMode.value === 'upload'
      ? uploadedItems.value.map(item => ({
          source_media_ref: item.source_media_ref,
          source_filename: item.source_filename,
        }))
      : selectedChapterIds.value.map(chapterId => ({ chapter_id: chapterId }))

    const res = await api.createDubbingBatch({
      items,
      target_languages: selectedLanguages.value,
      model_config_id: selectedModel.value.id,
      mode: dubbingMode.value,
      dialogue_enhancement: dialogueEnhancement.value,
      output_format: outputFormat.value,
      sample_rate: sampleRate.value,
      custom_subtitle_ref: dubbingMode.value === 'custom_subtitle' ? uploadedSubtitle.value?.subtitle_ref : null,
      glossaries: dubbingMode.value === 'auto' ? glossaries.value : [],
      include_subtitles: includeSubtitles.value,
      include_source_subtitles: includeSourceSubtitles.value,
    })
    if (!alive) return
    const created = res.data
    if (sourceMode.value === 'upload') {
      revokeStagedDubbingUrls(uploadedItems.value)
      uploadedItems.value = []
    } else {
      selectedChapterIds.value = []
    }
    await navigateAfterBatchSubmit(created)
  } catch (err) {
    if (alive) notice.error(err instanceof Error ? err.message : tr('提交短剧出海任务失败'))
  } finally {
    if (alive) {
      submitting.value = false
      submitProgressText.value = ''
    }
  }
}

onMounted(() => {
  void loadCapabilities()
})

onBeforeUnmount(() => {
  alive = false
  revokeStagedDubbingUrls(uploadedItems.value)
})
</script>

<template>
  <CreationEntryShell
    eyebrow="AI DRAMA TRANSLATION"
    :description="tr('为短剧出海场景提供 30 语种智能翻译、原角色声纹克隆配音、背景音效保留与双语 SRT 字幕一站式制作，支持单集或全集批量出海。')"
    width="wide"
  >
    <template #title>
      {{ tr('智能') }}<span class="creation-entry-accent">{{ tr('短剧翻译') }}</span>
    </template>

    <section v-if="capabilityError && !capabilities" class="state-card state-card--error" role="alert">
      <span>{{ capabilityError }}</span>
      <AppButton variant="secondary" size="sm" @click="loadCapabilities">{{ tr('重新加载') }}</AppButton>
    </section>

    <form
      v-else
      class="dubbing-workspace"
      :aria-busy="submitting"
      @submit.prevent="submitBatch"
      @dragenter="onWorkspaceDragEnter"
      @dragover="onWorkspaceDragOver"
      @dragleave="onWorkspaceDragLeave"
      @drop="onDropVideos"
    >
      <div v-if="!loadingCapabilities && capabilities && !capabilities.available" class="no-model-banner" role="alert">
        {{ tr('当前尚未启用 SeedAudio-1.5 短剧出海翻译模型。请前往「模型配置」同步平台目录或添加火山方舟 SeedAudio-1.5 密钥后即可提交译制。') }}
      </div>

      <div class="workspace-columns">
        <!-- Left Column: Episode / Video Source Queue -->
        <section
          class="panel-card source-panel"
          :class="{ 'is-dragging': isDraggingVideo }"
          :aria-label="tr('剧集视频来源')"
          data-test="dubbing-source-panel"
        >
          <header class="panel-header">
            <div class="panel-heading">
              <Globe2 :size="16" />
              <h3>{{ sourceMode === 'upload' ? tr('待出海视频队列（支持多集连传）') : tr('选择已有短剧剧集（支持单集或全集多选）') }}</h3>
            </div>
            <span v-if="selectedSourceCount > 0" class="selection-summary-badge">
              {{ tr('已选 {p0} 集 · {p1}', { p0: selectedSourceCount, p1: formatDuration(totalSourceSeconds) }) }}
            </span>
          </header>

          <!-- Upload Mode -->
          <div v-if="sourceMode === 'upload'" class="upload-container">
            <label
              class="upload-dropzone"
              :class="{ 'is-compact': uploadedItems.length > 0, 'is-dragging': isDraggingVideo }"
            >
              <span class="dropzone-icon">
                <Loader2 v-if="uploadingCount > 0" :size="22" class="spin" />
                <UploadCloud v-else :size="24" />
              </span>
              <div class="dropzone-copy">
                <strong>
                  {{
                    uploadingCount > 0
                      ? tr('正在读取本地视频信息 ({p0})…', { p0: uploadingCount })
                      : isDraggingVideo
                        ? tr('松开鼠标即可加入待出海视频队列')
                        : uploadedItems.length > 0
                          ? tr('继续添加更多剧集视频（支持多选拖入）')
                          : tr('拖入单集或多集短剧视频，或点击批量选择')
                  }}
                </strong>
                <span>{{ tr('支持 MP4 / MOV，单集 4~360 秒、不超过 200 MB；失败任务不扣费') }}</span>
              </div>
              <input
                ref="videoFileInput"
                type="file"
                accept=".mp4,.mov,video/mp4,video/quicktime"
                multiple
                :disabled="uploadingCount > 0 || submitting"
                data-test="dubbing-video-input"
                @change="onVideoInputChange"
              />
            </label>

            <div v-if="uploadedItems.length" class="uploaded-queue">
              <div
                v-for="(item, idx) in uploadedItems"
                :key="item.localId"
                class="queue-item"
              >
                <span class="queue-index">{{ idx + 1 }}</span>
                <div class="queue-meta">
                  <strong :title="item.source_filename">{{ item.source_filename }}</strong>
                  <small>
                    {{ formatDuration(item.duration_seconds) }} · {{ item.width }}×{{ item.height }} · {{ formatFileSize(item.size_bytes) }}
                  </small>
                </div>
                <button
                  type="button"
                  class="queue-remove"
                  :disabled="submitting"
                  :aria-label="tr('移除 {p0}', { p0: item.source_filename })"
                  @click="removeUploadedVideo(item.localId)"
                >
                  <X :size="14" />
                </button>
              </div>
            </div>

            <button
              v-if="uploadedItems.length"
              type="button"
              class="queue-append-area"
              :class="{ 'is-dragging': isDraggingVideo }"
              :disabled="uploadingCount > 0 || submitting"
              data-test="dubbing-append-dropzone"
              @click="triggerVideoFilePicker"
            >
              <UploadCloud :size="18" />
              <span>{{ isDraggingVideo ? tr('松开鼠标即可追加剧集视频') : tr('继续将更多剧集视频拖入此处，或点击继续添加') }}</span>
            </button>
          </div>

          <!-- Project Episodes Multi-Select Mode -->
          <div v-else class="history-browser">
            <div class="project-list">
              <div class="sub-header">{{ tr('已制作项目') }}</div>
              <div v-if="loadingProjects" class="mini-state"><Loader2 :size="15" class="spin" /> {{ tr('加载项目中…') }}</div>
              <div v-else-if="!historyProjects.length" class="mini-state">{{ tr('暂无含已完成视频的短剧项目') }}</div>
              <button
                v-for="proj in historyProjects"
                :key="proj.id"
                type="button"
                class="project-row"
                :class="{ 'is-active': selectedProjectId === proj.id }"
                :data-dubbing-project="proj.id"
                @click="selectHistoryProject(proj)"
              >
                <div class="project-row-info">
                  <strong>{{ proj.name }}</strong>
                  <small>{{ tr('{p0} 集可出海', { p0: proj.available_episode_count }) }}</small>
                </div>
                <ChevronRight :size="15" />
              </button>
            </div>

            <div class="episode-checklist">
              <div class="sub-header">
                <span>{{ tr('勾选要翻译的剧集（1~N 集）') }}</span>
                <button
                  v-if="availableHistoryEpisodes.length && dubbingMode === 'auto'"
                  type="button"
                  class="select-all-link"
                  data-test="toggle-all-episodes"
                  @click="toggleSelectAllEpisodes"
                >
                  {{ allEpisodesSelected ? tr('清空已选') : tr('全选可用 ({p0} 集)', { p0: availableHistoryEpisodes.length }) }}
                </button>
              </div>

              <div v-if="selectedProjectId === null" class="mini-state">{{ tr('请先选择左侧短剧项目') }}</div>
              <div v-else-if="loadingEpisodes" class="mini-state"><Loader2 :size="15" class="spin" /> {{ tr('读取剧集列表中…') }}</div>
              <div v-else-if="!historyEpisodes.length" class="mini-state">{{ tr('该项目暂无剧集') }}</div>
              <div v-else class="episode-grid">
                <button
                  v-for="ep in historyEpisodes"
                  :key="ep.chapter_id"
                  type="button"
                  class="episode-tile"
                  :class="{
                    'is-selected': selectedChapterIds.includes(ep.chapter_id),
                    'is-disabled': !isEpisodeSelectable(ep),
                  }"
                  :disabled="!isEpisodeSelectable(ep)"
                  :title="episodeDisabledReason(ep) || ep.name"
                  :data-dubbing-episode="ep.chapter_id"
                  @click="toggleHistoryEpisode(ep)"
                >
                  <span class="tile-check">
                    <Check v-if="selectedChapterIds.includes(ep.chapter_id)" :size="12" />
                  </span>
                  <div class="tile-copy">
                    <strong>{{ tr('第 {p0} 集', { p0: ep.episode_number }) }} · {{ ep.name }}</strong>
                    <small v-if="isEpisodeSelectable(ep)">
                      {{ formatDuration(ep.duration_seconds) }} · {{ ep.has_export ? tr('合成成片') : tr('{p0} 镜自动拼接', { p0: ep.scene_count }) }}
                    </small>
                    <small v-else class="reason-warn">{{ episodeDisabledReason(ep) }}</small>
                  </div>
                </button>
              </div>
            </div>
          </div>
        </section>

        <!-- Right Column: Rich Translation & Dubbing Parameters -->
        <section class="panel-card params-panel" :aria-label="tr('出海翻译与配音参数')">
          <header class="panel-header">
            <div class="panel-heading">
              <SlidersHorizontal :size="16" />
              <h3>{{ tr('翻译语种与声纹配音设置') }}</h3>
            </div>
            <span class="lang-count-badge">
              {{ tr('已选 {p0} 种语言', { p0: selectedLanguages.length }) }}
            </span>
          </header>

          <!-- 1. Target Languages -->
          <div class="param-block">
            <div class="param-label-row">
              <span>{{ tr('目标出海语种（支持多语种同时译制）') }}</span>
              <label class="lang-search-box">
                <Search :size="12" />
                <input
                  v-model="langSearch"
                  type="search"
                  :placeholder="tr('搜索 30 种语言…')"
                  :aria-label="tr('搜索目标语言')"
                />
              </label>
            </div>

            <div v-if="!langSearch.trim()" class="region-tabs" role="tablist">
              <button
                v-for="tab in ([
                  { key: 'popular', label: tr('热门出海') },
                  { key: 'all', label: tr('全部 (30)') },
                  { key: '东南亚', label: tr('东南亚') },
                  { key: '拉美', label: tr('拉美') },
                  { key: '欧洲', label: tr('欧美') },
                  { key: '日韩', label: tr('日韩') },
                  { key: '中东', label: tr('中东') },
                ] as const)"
                :key="tab.key"
                type="button"
                class="region-tab"
                :class="{ 'is-active': regionFilter === tab.key }"
                @click="regionFilter = tab.key"
              >
                {{ tab.label }}
              </button>
            </div>

            <div class="language-pills-grid" role="group" :aria-label="tr('目标语言选择')">
              <button
                v-for="lang in visibleLanguages"
                :key="lang.code"
                type="button"
                class="lang-pill"
                :class="{ 'is-selected': selectedLanguages.includes(lang.code) }"
                :aria-pressed="selectedLanguages.includes(lang.code)"
                :data-lang-code="lang.code"
                @click="toggleLanguage(lang.code)"
              >
                <span class="lang-main">{{ lang.name }}</span>
                <small>{{ lang.native_name }}</small>
                <CheckCircle2 v-if="selectedLanguages.includes(lang.code)" :size="13" class="lang-check" />
              </button>
            </div>
          </div>

          <!-- 2. Translation Mode -->
          <div class="param-block">
            <span class="param-label">{{ tr('配音译制模式') }}</span>
            <div class="seg-track two-col" role="radiogroup" :aria-label="tr('配音译制模式')">
              <button
                type="button"
                class="seg-btn"
                :class="{ 'is-selected': dubbingMode === 'auto' }"
                data-dubbing-mode="auto"
                @click="setDubbingMode('auto')"
              >
                {{ tr('AI 自动翻译与声纹克隆') }}
              </button>
              <button
                type="button"
                class="seg-btn"
                :class="{ 'is-selected': dubbingMode === 'custom_subtitle' }"
                data-dubbing-mode="custom_subtitle"
                @click="setDubbingMode('custom_subtitle')"
              >
                {{ tr('按外部 SRT 译文字幕配音') }}
              </button>
            </div>

            <div v-if="dubbingMode === 'custom_subtitle'" class="srt-upload-card">
              <label
                class="srt-upload-trigger"
                :class="{ 'is-dragging': isDraggingSubtitle }"
                data-test="dubbing-srt-dropzone"
                @dragenter.stop="onSubtitleDragEnter"
                @dragover.stop="onSubtitleDragOver"
                @dragleave.stop="onSubtitleDragLeave"
                @drop.stop="onDropSubtitle"
              >
                <FileText :size="16" />
                <div class="srt-copy">
                  <strong v-if="uploadedSubtitle && !isDraggingSubtitle">
                    {{ uploadedSubtitle.filename }}（{{ tr('{p0} 条字幕', { p0: uploadedSubtitle.cue_count }) }}）
                  </strong>
                  <strong v-else>
                    {{
                      uploadingSubtitle
                        ? tr('正在校验 SRT 字幕…')
                        : isDraggingSubtitle
                          ? tr('松开鼠标即可载入 SRT 字幕文件')
                          : tr('拖入或点击上传目标语种 UTF-8 .srt 字幕文件')
                    }}
                  </strong>
                  <small>{{ tr('时间轴需递增无重叠，单条跨度不超过 15 秒；外部字幕模式需单集单语种提交') }}</small>
                </div>
                <input
                  type="file"
                  accept=".srt"
                  :disabled="uploadingSubtitle || submitting"
                  data-test="dubbing-srt-input"
                  @change="onSubtitleInputChange"
                />
              </label>
              <p v-if="customSubtitleConflict" class="inline-alert" role="alert">
                {{ tr('外部 SRT 字幕与单集时间轴一一对应，请只保留 1 集视频和 1 种目标语言。') }}
              </p>
            </div>
          </div>

          <!-- 3. Dialogue Enhancement -->
          <div class="param-block">
            <span class="param-label">{{ tr('人声增强与环境音分离强度（免费）') }}</span>
            <div class="seg-track four-col" role="radiogroup" :aria-label="tr('人声增强档位')">
              <button
                v-for="item in ([
                  { value: 'off', label: tr('关闭') },
                  { value: 'low', label: tr('轻度') },
                  { value: 'medium', label: tr('均衡推荐') },
                  { value: 'high', label: tr('强力降噪') },
                ] as const)"
                :key="item.value"
                type="button"
                class="seg-btn"
                :class="{ 'is-selected': dialogueEnhancement === item.value }"
                @click="dialogueEnhancement = item.value"
              >
                {{ item.label }}
              </button>
            </div>
          </div>

          <!-- 4. Glossaries / Hotwords (`auto` mode) -->
          <div v-if="dubbingMode === 'auto'" class="param-block">
            <div class="param-label-row">
              <span>{{ tr('角色名与专有术语表（跨集统一译名，最多 20 组）') }}</span>
              <small class="muted-counter">{{ glossaries.length }} / 20</small>
            </div>
            <div class="glossary-input-row">
              <input
                v-model="newTermSource"
                type="text"
                maxlength="50"
                :placeholder="tr('源词（如：苏玄 / 天衍宗）')"
                @keydown.enter.prevent="addGlossaryTerm"
              />
              <span class="arrow-sep">→</span>
              <input
                v-model="newTermTarget"
                type="text"
                maxlength="50"
                :placeholder="tr('指定译名（留空则作识别热词）')"
                @keydown.enter.prevent="addGlossaryTerm"
              />
              <AppButton type="button" variant="soft" size="sm" :disabled="!newTermSource.trim()" @click="addGlossaryTerm">
                <Plus :size="14" />{{ tr('添加') }}
              </AppButton>
            </div>
            <div v-if="glossaries.length" class="glossary-chips">
              <span v-for="(term, idx) in glossaries" :key="`${term.source}-${idx}`" class="glossary-chip">
                <BookOpen :size="11" />
                <strong>{{ term.source }}</strong>
                <template v-if="term.target">
                  <span>→</span>
                  <em>{{ term.target }}</em>
                </template>
                <button type="button" :aria-label="tr('移除术语')" @click="removeGlossaryTerm(idx)">
                  <Trash2 :size="11" />
                </button>
              </span>
            </div>
          </div>

          <!-- 5. Output Audio & Subtitle Deliverables -->
          <div class="param-block split-two">
            <div>
              <span class="param-label">{{ tr('导出音轨格式') }}</span>
              <div class="seg-track three-col">
                <button
                  v-for="fmt in (['wav', 'mp3', 'ogg_opus'] as const)"
                  :key="fmt"
                  type="button"
                  class="seg-btn"
                  :class="{ 'is-selected': outputFormat === fmt }"
                  @click="setOutputFormat(fmt)"
                >
                  {{ fmt === 'wav' ? 'WAV' : fmt === 'mp3' ? 'MP3' : 'OGG' }}
                </button>
              </div>
            </div>
            <div>
              <span class="param-label">{{ tr('音频采样率') }}</span>
              <div class="seg-track three-col">
                <button
                  v-for="sr in ([24000, 44100, 48000] as const)"
                  :key="sr"
                  type="button"
                  class="seg-btn"
                  :class="{ 'is-selected': sampleRate === sr }"
                  :disabled="outputFormat === 'ogg_opus' && sr !== 48000"
                  @click="sampleRate = sr"
                >
                  {{ sr === 44100 ? '44.1k' : `${sr / 1000}k` }}
                </button>
              </div>
            </div>
          </div>

          <div v-if="dubbingMode === 'auto'" class="subtitle-checks">
            <label class="check-pill">
              <input v-model="includeSubtitles" type="checkbox" />
              <span>{{ tr('导出目标语种字幕 (.srt)') }}</span>
            </label>
            <label class="check-pill">
              <input v-model="includeSourceSubtitles" type="checkbox" />
              <span>{{ tr('导出源语言识别字幕 (.srt)') }}</span>
            </label>
          </div>
        </section>
      </div>

      <!-- Unified CreationConfigBar at Bottom -->
      <CreationConfigBar :modes-label="tr('视频来源')">
        <template #modes>
          <AppButton
            variant="soft"
            size="sm"
            type="button"
            :active="sourceMode === 'upload'"
            data-dubbing-source="upload"
            :aria-pressed="sourceMode === 'upload'"
            @click="selectSourceMode('upload')"
          >
            <UploadCloud :size="15" />{{ tr('上传本地视频') }}
          </AppButton>
          <AppButton
            variant="soft"
            size="sm"
            type="button"
            :active="sourceMode === 'history'"
            data-dubbing-source="history"
            :aria-pressed="sourceMode === 'history'"
            @click="selectSourceMode('history')"
          >
            <History :size="15" />{{ tr('选择已有剧集') }}
          </AppButton>
          <AppButton variant="soft" size="sm" type="button" data-test="open-my-creations" @click="openHistory">
            <FolderOpen :size="15" />{{ tr('我的创作') }}
          </AppButton>
        </template>

        <AppSelect
          v-if="modelOptions.length"
          v-model="selectedModelId"
          class="dubbing-model-select"
          :aria-label="tr('短剧出海模型')"
          :options="modelOptions"
          density="compact"
        />
        <span v-else-if="loadingCapabilities" class="batch-cost-pill" aria-live="polite">
          <Loader2 :size="13" class="spin" />
          {{ tr('正在加载处理通道…') }}
        </span>

        <span class="batch-cost-pill" role="status">
          <Coins :size="14" />
          <template v-if="totalBatchTasks > 0">
            {{
              tr('{p0} 集 × {p1} 语种 = {p2} 条任务 · 预计 {p3}', {
                p0: selectedSourceCount,
                p1: selectedLanguages.length,
                p2: totalBatchTasks,
                p3: money(estimatedBatchCost),
              })
            }}
          </template>
          <template v-else>
            {{ tr('请选择待出海剧集与目标语言') }}
          </template>
        </span>
      </CreationConfigBar>

      <AppButton
        class="create-dubbing-btn"
        variant="primary"
        size="lg"
        block
        type="submit"
        :loading="submitting"
        :disabled="!canSubmit"
        data-test="submit-dubbing-batch"
      >
        <span>
          <Sparkles v-if="!submitting" :size="18" />
          {{
            submitting
              ? (submitProgressText || tr('正在提交译制队列…'))
              : totalBatchTasks > 1
                ? tr('批量开始出海翻译 ({p0})', { p0: totalBatchTasks })
                : tr('开始出海翻译')
          }}
        </span>
        <ArrowRight v-if="!submitting" class="create-arrow" :size="18" />
      </AppButton>
    </form>
  </CreationEntryShell>
</template>

<style scoped>
.state-card {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 10px;
  min-height: 180px;
  padding: 24px;
  border: 1px solid var(--app-border);
  border-radius: 18px;
  background: var(--app-surface);
  color: var(--app-text-secondary);
  font-size: 13px;
}

.state-card--error {
  color: var(--creation-danger, #dc2626);
}

.dubbing-workspace {
  display: grid;
  gap: 16px;
}

.no-model-banner {
  padding: 12px 16px;
  border-radius: 12px;
  border: 1px solid color-mix(in srgb, #f59e0b 40%, var(--app-border));
  background: color-mix(in srgb, #f59e0b 10%, var(--app-surface));
  color: var(--app-text);
  font-size: 13px;
  line-height: 1.5;
}

.workspace-columns {
  display: grid;
  grid-template-columns: minmax(0, 1.05fr) minmax(0, 1.15fr);
  gap: 16px;
  align-items: stretch;
}

.panel-card {
  display: flex;
  flex-direction: column;
  gap: 14px;
  padding: 18px;
  border: 1px solid var(--app-border);
  border-radius: 18px;
  background: var(--app-surface);
  color: var(--app-text);
  transition: border-color 0.16s ease, box-shadow 0.16s ease;
}

.source-panel.is-dragging {
  border-color: var(--app-accent);
  box-shadow: 0 0 0 3px color-mix(in srgb, var(--app-accent) 16%, transparent);
}

.panel-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.panel-heading {
  display: flex;
  align-items: center;
  gap: 8px;
  color: var(--app-text);
}

.panel-heading svg {
  color: var(--app-accent);
  flex-shrink: 0;
}

.panel-heading h3 {
  margin: 0;
  font-size: 14px;
  font-weight: 650;
}

.selection-summary-badge,
.lang-count-badge {
  padding: 3px 10px;
  border-radius: 999px;
  color: var(--app-accent);
  background: var(--app-accent-soft);
  font-size: 11px;
  font-weight: 600;
  white-space: nowrap;
}

/* Upload Queue */
.upload-container {
  display: flex;
  flex-direction: column;
  gap: 12px;
  flex: 1;
}

.upload-dropzone {
  position: relative;
  display: flex;
  flex: 1;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 10px;
  min-height: 240px;
  padding: 22px;
  border: 1.5px dashed var(--app-border-strong);
  border-radius: 14px;
  background: var(--app-surface-muted);
  text-align: center;
  cursor: pointer;
  transition: border-color 0.16s ease, background 0.16s ease;
}

.upload-dropzone.is-compact {
  flex: 0 0 auto;
  flex-direction: row;
  min-height: 68px;
  padding: 12px 16px;
  text-align: left;
}

.upload-dropzone:hover,
.upload-dropzone.is-dragging {
  border-color: var(--app-accent);
  background: var(--app-accent-soft);
}

.upload-dropzone input[type='file'] {
  position: absolute;
  width: 1px;
  height: 1px;
  opacity: 0;
  pointer-events: none;
}

.dropzone-icon {
  display: grid;
  place-items: center;
  width: 44px;
  height: 44px;
  flex-shrink: 0;
  border-radius: 12px;
  color: var(--app-accent);
  background: var(--app-surface);
  box-shadow: 0 2px 8px rgb(15 23 42 / 7%);
}

.dropzone-copy {
  display: grid;
  gap: 4px;
}

.dropzone-copy strong {
  color: var(--app-text);
  font-size: 13px;
}

.dropzone-copy span {
  color: var(--app-text-secondary);
  font-size: 12px;
  line-height: 1.45;
}

.uploaded-queue {
  display: grid;
  gap: 8px;
  max-height: 310px;
  overflow-y: auto;
}

.queue-item {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 9px 12px;
  border: 1px solid var(--app-border);
  border-radius: 11px;
  background: var(--app-surface-muted);
}

.queue-index {
  display: grid;
  place-items: center;
  width: 22px;
  height: 22px;
  flex-shrink: 0;
  border-radius: 6px;
  background: var(--app-accent-soft);
  color: var(--app-accent);
  font-size: 11px;
  font-weight: 700;
}

.queue-meta {
  display: grid;
  gap: 2px;
  min-width: 0;
  flex: 1;
}

.queue-meta strong {
  font-size: 12px;
  color: var(--app-text);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.queue-meta small {
  font-size: 11px;
  color: var(--app-text-secondary);
}

.queue-remove {
  display: grid;
  place-items: center;
  width: 26px;
  height: 26px;
  border: 0;
  border-radius: 7px;
  background: transparent;
  color: var(--app-text-muted);
  cursor: pointer;
}

.queue-remove:hover {
  color: var(--creation-danger, #dc2626);
  background: rgb(220 38 38 / 10%);
}

.queue-append-area {
  display: flex;
  flex: 1;
  min-height: 92px;
  align-items: center;
  justify-content: center;
  gap: 8px;
  padding: 14px 16px;
  border: 1px dashed var(--app-border);
  border-radius: 13px;
  background: color-mix(in srgb, var(--app-surface-muted) 55%, transparent);
  color: var(--app-text-muted);
  font-family: inherit;
  font-size: 12px;
  cursor: pointer;
  transition: border-color 0.16s ease, background 0.16s ease, color 0.16s ease;
}

.queue-append-area:hover:not(:disabled),
.queue-append-area.is-dragging {
  border-color: var(--app-accent);
  background: var(--app-accent-soft);
  color: var(--app-accent);
}

.queue-append-area:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

/* History Multi-Episode Selector */
.history-browser {
  display: grid;
  grid-template-columns: minmax(150px, 0.78fr) minmax(0, 1.22fr);
  gap: 12px;
  min-height: 330px;
  flex: 1;
}

.project-list,
.episode-checklist {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 10px;
  border: 1px solid var(--app-border);
  border-radius: 13px;
  background: var(--app-surface-muted);
  max-height: 390px;
  overflow-y: auto;
}

.sub-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  color: var(--app-text-secondary);
  font-size: 11px;
  font-weight: 600;
}

.select-all-link {
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--app-accent);
  font-family: inherit;
  font-size: 11px;
  font-weight: 600;
  cursor: pointer;
}

.mini-state {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  min-height: 120px;
  color: var(--app-text-muted);
  font-size: 12px;
  text-align: center;
}

.project-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 9px 10px;
  border: 1px solid transparent;
  border-radius: 9px;
  background: var(--app-surface);
  color: var(--app-text);
  text-align: left;
  font-family: inherit;
  cursor: pointer;
}

.project-row:hover {
  border-color: var(--app-border-strong);
}

.project-row.is-active {
  border-color: var(--app-accent);
  background: var(--app-accent-soft);
}

.project-row-info {
  display: grid;
  gap: 2px;
  min-width: 0;
}

.project-row-info strong {
  font-size: 12px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.project-row-info small {
  color: var(--app-text-secondary);
  font-size: 11px;
}

.episode-grid {
  display: grid;
  gap: 6px;
}

.episode-tile {
  display: flex;
  align-items: center;
  gap: 9px;
  padding: 8px 10px;
  border: 1px solid var(--app-border);
  border-radius: 9px;
  background: var(--app-surface);
  color: var(--app-text);
  text-align: left;
  font-family: inherit;
  cursor: pointer;
  transition: border-color 0.15s ease, background 0.15s ease;
}

.episode-tile:hover:not(:disabled) {
  border-color: var(--app-accent);
}

.episode-tile.is-selected {
  border-color: var(--app-accent);
  background: var(--app-accent-soft);
}

.episode-tile.is-disabled {
  opacity: 0.48;
  cursor: not-allowed;
}

.tile-check {
  display: grid;
  place-items: center;
  width: 17px;
  height: 17px;
  flex-shrink: 0;
  border-radius: 5px;
  border: 1.5px solid var(--app-border-strong);
  background: var(--app-surface);
  color: #fff;
}

.episode-tile.is-selected .tile-check {
  border-color: var(--app-accent);
  background: var(--app-accent);
}

.tile-copy {
  display: grid;
  gap: 2px;
  min-width: 0;
}

.tile-copy strong {
  font-size: 12px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.tile-copy small {
  color: var(--app-text-secondary);
  font-size: 11px;
}

.reason-warn {
  color: var(--creation-danger, #dc2626) !important;
}

/* Right Parameter Controls */
.param-block {
  display: grid;
  gap: 8px;
}

.param-block.split-two {
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}

.param-label,
.param-label-row > span {
  color: var(--app-text-secondary);
  font-size: 12px;
  font-weight: 550;
}

.param-label-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.muted-counter {
  color: var(--app-text-muted);
  font-size: 11px;
}

.lang-search-box {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 4px 9px;
  border: 1px solid var(--app-border);
  border-radius: 8px;
  background: var(--app-surface-muted);
  color: var(--app-text-secondary);
}

.lang-search-box input {
  width: 125px;
  border: 0;
  background: transparent;
  color: var(--app-text);
  font-family: inherit;
  font-size: 12px;
}

.lang-search-box input:focus {
  outline: none;
}

.region-tabs {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}

.region-tab {
  padding: 4px 9px;
  border: 1px solid var(--app-border);
  border-radius: 999px;
  background: var(--app-surface-muted);
  color: var(--app-text-secondary);
  font-family: inherit;
  font-size: 11px;
  cursor: pointer;
}

.region-tab.is-active {
  border-color: var(--app-accent);
  color: var(--app-accent);
  background: var(--app-accent-soft);
  font-weight: 600;
}

.language-pills-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(128px, 1fr));
  gap: 6px;
  max-height: 158px;
  overflow-y: auto;
  padding-right: 2px;
}

.lang-pill {
  position: relative;
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 2px;
  padding: 7px 26px 7px 10px;
  border: 1px solid var(--app-border);
  border-radius: 10px;
  background: var(--app-surface-muted);
  color: var(--app-text);
  font-family: inherit;
  text-align: left;
  cursor: pointer;
  transition: border-color 0.15s ease, background 0.15s ease;
}

.lang-pill:hover {
  border-color: var(--app-accent);
}

.lang-pill:focus-visible {
  outline: 2px solid var(--app-accent);
  outline-offset: 1px;
}

.lang-pill.is-selected {
  border-color: var(--app-accent);
  background: var(--app-accent-soft);
}

.lang-main {
  font-size: 12px;
  font-weight: 600;
}

.lang-pill small {
  color: var(--app-text-secondary);
  font-size: 10px;
}

.lang-check {
  position: absolute;
  top: 9px;
  right: 8px;
  color: var(--app-accent);
}

/* Segmented Tracks */
.seg-track {
  display: grid;
  gap: 4px;
  padding: 4px;
  border-radius: 11px;
  background: var(--app-surface-muted);
  border: 1px solid var(--app-border);
}

.seg-track.two-col { grid-template-columns: repeat(2, minmax(0, 1fr)); }
.seg-track.three-col { grid-template-columns: repeat(3, minmax(0, 1fr)); }
.seg-track.four-col { grid-template-columns: repeat(4, minmax(0, 1fr)); }

.seg-btn {
  min-height: 32px;
  padding: 0 8px;
  border: 1px solid transparent;
  border-radius: 8px;
  background: transparent;
  color: var(--app-text-secondary);
  font-family: inherit;
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
}

.seg-btn:hover:not(:disabled):not(.is-selected) {
  color: var(--app-text);
}

.seg-btn:focus-visible {
  outline: 2px solid var(--app-accent);
  outline-offset: 1px;
}

.seg-btn.is-selected {
  color: var(--app-text);
  font-weight: 600;
  background: var(--app-surface);
  border-color: var(--app-border);
  box-shadow: 0 2px 5px rgb(15 23 42 / 7%);
}

.seg-btn:disabled {
  opacity: 0.4;
  cursor: not-allowed;
}

/* Custom SRT Upload */
.srt-upload-card {
  display: grid;
  gap: 6px;
}

.srt-upload-trigger {
  position: relative;
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 10px 12px;
  border: 1px dashed var(--app-border-strong);
  border-radius: 11px;
  background: var(--app-surface-muted);
  cursor: pointer;
}

.srt-upload-trigger:hover,
.srt-upload-trigger.is-dragging {
  border-color: var(--app-accent);
  background: var(--app-accent-soft);
}

.srt-upload-trigger svg {
  color: var(--app-accent);
  flex-shrink: 0;
}

.srt-upload-trigger input[type='file'] {
  position: absolute;
  width: 1px;
  height: 1px;
  opacity: 0;
  pointer-events: none;
}

.srt-copy {
  display: grid;
  gap: 2px;
}

.srt-copy strong {
  font-size: 12px;
  color: var(--app-text);
}

.srt-copy small {
  font-size: 11px;
  color: var(--app-text-secondary);
}

.inline-alert {
  margin: 0;
  color: var(--creation-danger, #dc2626);
  font-size: 11px;
}

/* Glossaries */
.glossary-input-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto minmax(0, 1fr) auto;
  align-items: center;
  gap: 6px;
}

.glossary-input-row input {
  height: 32px;
  padding: 0 10px;
  border: 1px solid var(--app-border);
  border-radius: 8px;
  background: var(--app-surface-muted);
  color: var(--app-text);
  font-family: inherit;
  font-size: 12px;
}

.glossary-input-row input:focus {
  outline: none;
  border-color: var(--app-accent);
  background: var(--app-surface);
}

.arrow-sep {
  color: var(--app-text-muted);
  font-size: 12px;
}

.glossary-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.glossary-chip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 3px 8px;
  border: 1px solid var(--app-border);
  border-radius: 999px;
  background: var(--app-surface-muted);
  font-size: 11px;
}

.glossary-chip em {
  font-style: normal;
  color: var(--app-accent);
  font-weight: 600;
}

.glossary-chip button {
  display: inline-flex;
  padding: 2px;
  border: 0;
  background: transparent;
  color: var(--app-text-muted);
  cursor: pointer;
}

.glossary-chip button:hover {
  color: var(--creation-danger, #dc2626);
}

/* Subtitle Export Checkboxes */
.subtitle-checks {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
}

.check-pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 6px 10px;
  border: 1px solid var(--app-border);
  border-radius: 9px;
  background: var(--app-surface-muted);
  color: var(--app-text);
  font-size: 12px;
  cursor: pointer;
}

.check-pill input {
  accent-color: var(--app-accent);
}

.dubbing-model-select {
  min-width: 220px;
}

.batch-cost-pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 6px 11px;
  border-radius: 999px;
  background: var(--app-surface-muted);
  border: 1px solid var(--app-border);
  color: var(--app-text-secondary);
  font-size: 12px;
  font-weight: 550;
}

.create-dubbing-btn {
  position: relative;
  display: inline-flex;
  width: 100%;
  min-height: 52px;
  align-items: center;
  justify-content: center;
  margin-top: 2px;
  padding: 0 52px;
  border: 1px solid #5354ed;
  border-radius: 13px;
  color: #fff;
  background: #5b5cf6;
  box-shadow: 0 14px 30px rgb(91 92 246 / 22%);
  font-size: 14px;
  font-weight: 700;
  transition: transform 0.15s ease, background-color 0.15s ease, box-shadow 0.15s ease;
}

.create-dubbing-btn > span {
  display: inline-flex;
  align-items: center;
  gap: 9px;
}

.create-dubbing-btn .create-arrow {
  position: absolute;
  right: 20px;
}

.create-dubbing-btn:hover:not(:disabled) {
  background: #4c4de8;
  box-shadow: 0 16px 34px rgb(91 92 246 / 28%);
  transform: translateY(-1px);
}

.spin {
  animation: dubbing-page-spin 0.9s linear infinite;
}

@keyframes dubbing-page-spin {
  to { transform: rotate(360deg); }
}

@media (max-width: 980px) {
  .workspace-columns {
    grid-template-columns: 1fr;
  }
}

@media (max-width: 640px) {
  .history-browser,
  .param-block.split-two {
    grid-template-columns: 1fr;
  }
  .glossary-input-row {
    grid-template-columns: 1fr;
  }
  .arrow-sep {
    display: none;
  }
}
</style>
