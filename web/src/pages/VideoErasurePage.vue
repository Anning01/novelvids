<script setup lang="ts">
import { computed, getCurrentInstance, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import {
  ArrowRight,
  Captions,
  CheckCircle2,
  ChevronRight,
  Coins,
  Eraser,
  FolderOpen,
  History,
  RefreshCcw,
  Sparkles,
  UploadCloud,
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
import { money } from '@/features/billing/recordDisplay'
import { notice } from '@/shared/notice'
import type {
  ErasureCapabilities,
  ErasureHistoryEpisode,
  ErasureHistoryProject,
  ErasureKind,
  ErasureParams,
  ErasureUploadResult,
} from '@/types'

const props = defineProps<{
  kind: ErasureKind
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

const KIND_META: Record<ErasureKind, KindMeta> = {
  remove_watermark: {
    eyebrow: 'AI WATERMARK REMOVAL',
    get titleLead() { return tr('智能识别，一键去除') },
    get titleAccent() { return tr('视频水印') },
    get description() { return tr('上传视频或选择已制作剧集，全自动检测并去除台标与水印，按视频时长秒级计费。') },
    get submitLabel() { return tr('开始去除水印') },
    get submittingLabel() { return tr('正在提交去水印任务…') },
  },
  remove_subtitles: {
    eyebrow: 'AI SUBTITLE REMOVAL',
    get titleLead() { return tr('智能识别，一键去除') },
    get titleAccent() { return tr('视频字幕') },
    get description() { return tr('上传视频或选择已制作剧集，全自动检测并去除画面硬字幕，按视频时长秒级计费。') },
    get submitLabel() { return tr('开始去除字幕') },
    get submittingLabel() { return tr('正在提交去字幕任务…') },
  },
}

const meta = computed(() => KIND_META[props.kind])
const kindIcon = computed(() => (props.kind === 'remove_watermark' ? Eraser : Captions))
const router = getCurrentInstance()?.appContext.config.globalProperties.$router as
  | { push: (to: string | { path: string; query?: Record<string, string> }) => Promise<unknown> | unknown }
  | undefined

const capabilities = ref<ErasureCapabilities | null>(null)
const loadingCapabilities = ref(true)
const capabilityError = ref('')
const selectedModelId = ref('')

const sourceMode = ref<SourceMode>('upload')
const dragDepth = ref(0)
const uploading = ref(false)
const uploadError = ref('')
const uploaded = ref<ErasureUploadResult | null>(null)
const previewUrl = ref('')
const erasureParams = ref<ErasureParams>({ mode: 'auto' })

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

const modelOptions = computed(() => (capabilities.value?.models ?? []).map(item => {
  const grouped = toGroupedSelectOption(item)
  return {
    ...grouped,
    label: `${item.name} · ¥${effectiveRate(item.price_per_second, item.discount)}/${tr('秒')}`,
  }
}))

const selectedModel = computed(() => (
  (capabilities.value?.models ?? []).find(item => String(item.id) === selectedModelId.value) ?? null
))

const selectedHistoryEpisode = computed(() => (
  historyEpisodes.value.find(item => item.chapter_id === selectedHistoryChapterId.value && item.available) ?? null
))

const acceptExtensions = computed(() => (
  capabilities.value?.extensions.length
    ? capabilities.value.extensions.map(ext => `.${ext}`).join(',')
    : '.mp4,.m4v,.mov,.webm,.mkv'
))

const limitDescription = computed(() => {
  const maxGb = capabilities.value ? Math.round((capabilities.value.max_bytes / (1024 ** 3)) * 10) / 10 : 3
  const maxW = capabilities.value?.max_width ?? 1920
  const maxH = capabilities.value?.max_height ?? 1080
  const formats = (capabilities.value?.extensions ?? ['mp4', 'm4v', 'mov', 'webm', 'mkv'])
    .map(ext => ext.toUpperCase())
    .join(' / ')
  return tr('支持 {p0}，单视频不超过 {p1} GB，分辨率不超过 {p2}×{p3}', {
    p0: formats,
    p1: maxGb,
    p2: maxW,
    p3: maxH,
  })
})

const activeSource = computed(() => (
  sourceMode.value === 'upload' ? uploaded.value : stagedHistorySource.value
))

const activeVideoUrl = computed(() => {
  if (sourceMode.value === 'upload') {
    if (!uploaded.value) return ''
    return previewUrl.value || mediaUrl(uploaded.value.source_media_ref)
  }
  if (!stagedHistorySource.value) return ''
  return mediaUrl(stagedHistorySource.value.source_url || stagedHistorySource.value.source_media_ref)
})

const selectedDurationSeconds = computed(() => {
  if (activeSource.value) return activeSource.value.duration_seconds
  return sourceMode.value === 'history' ? selectedHistoryEpisode.value?.duration_seconds ?? null : null
})

const estimatedCost = computed(() => {
  if (selectedDurationSeconds.value === null || !selectedModel.value) return null
  return Number((selectedDurationSeconds.value * selectedModel.value.price_per_second * (selectedModel.value.discount || 1)).toFixed(6))
})

const fileMeta = computed(() => {
  const source = activeSource.value
  if (!source) return ''
  return `${source.duration_seconds.toFixed(2)} ${tr('秒')} · ${source.width}×${source.height} · ${formatFileSize(source.size_bytes)}`
})

const paramsSummary = computed(() => describeErasureParamsSummary(erasureParams.value, tr))

const regionsMissing = computed(() => (
  erasureParams.value.mode === 'regions' && !(erasureParams.value.regions?.length)
))

const canSubmit = computed(() => Boolean(
  activeSource.value
  && selectedModel.value
  && !uploading.value
  && !stagingHistory.value
  && !submitting.value
  && !regionsMissing.value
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

function clearPreviewUrl() {
  if (previewUrl.value) {
    URL.revokeObjectURL(previewUrl.value)
    previewUrl.value = ''
  }
}

function resetUpload() {
  clearPreviewUrl()
  uploaded.value = null
  uploadError.value = ''
  erasureParams.value = { mode: 'auto' }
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
}

async function loadCapabilities() {
  const revision = ++loadRevision
  const currentKind = props.kind
  resetUpload()
  resetHistorySelection()
  loadingCapabilities.value = true
  capabilityError.value = ''
  try {
    const { data } = await api.erasureCapabilities(currentKind)
    if (revision !== loadRevision) return
    capabilities.value = data
    selectedModelId.value = data.models[0] ? String(data.models[0].id) : ''
  } catch (error) {
    if (revision !== loadRevision) return
    capabilityError.value = error instanceof Error ? error.message : tr('加载失败，请重试')
  } finally {
    if (revision === loadRevision) loadingCapabilities.value = false
  }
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
  const cached = stagedHistoryCache.value[episode.chapter_id]
  if (cached) {
    stagedHistorySource.value = cached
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
  if (!file || uploading.value) return
  uploadError.value = ''
  const maxBytes = capabilities.value?.max_bytes ?? (3 * 1024 ** 3)
  if (file.size > maxBytes) {
    uploadError.value = tr('视频文件过大，不能超过 3 GB')
    return
  }
  uploading.value = true
  try {
    const { data } = await api.uploadErasureVideo(file)
    clearPreviewUrl()
    previewUrl.value = URL.createObjectURL(file)
    uploaded.value = data
  } catch (error) {
    uploadError.value = error instanceof Error ? error.message : tr('视频上传失败')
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

function dragVideo(event: DragEvent) {
  event.preventDefault()
  if (event.type === 'dragenter') dragDepth.value += 1
}

function dropVideo(event: DragEvent) {
  dragDepth.value = 0
  void handleSelectedFile(event.dataTransfer?.files?.[0])
}

async function openHistory() {
  if (router) await router.push({ path: '/projects', query: { source: 'erasure' } })
}

async function submitTask() {
  const source = activeSource.value
  if (!selectedModel.value || !source || submitting.value || regionsMissing.value) return
  submitting.value = true
  uploadError.value = ''
  try {
    await api.createErasureTask({
      kind: props.kind,
      model_config_id: selectedModel.value.id,
      source_media_ref: source.source_media_ref,
      source_filename: source.source_filename,
      size_bytes: source.size_bytes,
      duration_seconds: source.duration_seconds,
      width: source.width,
      height: source.height,
      params: erasureParams.value,
    })
    resetUpload()
    resetHistorySelection()
    notice.success(tr('已提交处理，正在前往「我的创作」查看进度'))
    await openHistory()
  } catch (error) {
    uploadError.value = error instanceof Error ? error.message : tr('提交失败')
    notice.error(uploadError.value)
  } finally {
    stagingHistory.value = false
    submitting.value = false
  }
}

watch(() => props.kind, () => {
  void loadCapabilities()
})

onMounted(() => {
  void loadCapabilities()
})

onBeforeUnmount(() => {
  loadRevision += 1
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

    <section v-if="loadingCapabilities" class="state-card" aria-live="polite">
      <RefreshCcw class="spin" :size="20" />
      <span>{{ tr('正在加载处理能力与计费标准…') }}</span>
    </section>

    <section v-else-if="capabilityError" class="state-card state-card--error" role="alert">
      <span>{{ capabilityError }}</span>
      <AppButton variant="secondary" size="sm" @click="loadCapabilities">{{ tr('重新加载') }}</AppButton>
    </section>

    <form v-else-if="capabilities" class="erasure-form" :aria-busy="submitting" @submit.prevent="submitTask">
      <Transition name="source-panel" mode="out-in">
        <label
          v-if="sourceMode === 'upload' && !uploaded"
          key="upload-zone"
          class="source-stage upload-zone"
          :class="{ 'is-uploading': uploading, 'is-dragging': dragDepth > 0 }"
          @dragenter="dragVideo"
          @dragover="dragVideo"
          @dragleave="dragDepth = Math.max(0, dragDepth - 1)"
          @drop.prevent="dropVideo"
        >
          <span class="source-stage-icon">
            <RefreshCcw v-if="uploading" class="spin" :size="26" />
            <UploadCloud v-else :size="27" />
          </span>
          <strong>
            {{ uploading ? tr('正在上传并解析视频信息…') : dragDepth ? tr('松开即可上传视频') : tr('拖入待处理视频，或点击选择') }}
          </strong>
          <span>{{ limitDescription }} · {{ tr('失败任务不扣费') }}</span>
          <input
            type="file"
            :accept="acceptExtensions"
            :disabled="uploading"
            @change="onFileChange"
          />
        </label>

        <article v-else-if="activeSource" key="editor-stage" class="source-stage uploaded-file">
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
            v-model="erasureParams"
            :kind="kind"
            :video-url="activeVideoUrl"
            :width="activeSource.width"
            :height="activeSource.height"
            :duration-seconds="activeSource.duration_seconds"
          />
        </article>

        <div v-else-if="sourceMode === 'history' && stagingHistory" key="history-loading" class="source-stage state-card">
          <RefreshCcw class="spin" :size="20" />
          <span>{{ tr('正在载入剧集视频用于画面预览与框选…') }}</span>
        </div>

        <div v-else-if="sourceMode === 'history'" key="history" class="source-stage history-selector">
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
              :disabled="!episode.available"
              @click="selectHistoryEpisode(episode)"
            >
              <span>
                <strong>{{ episode.name }}</strong>
                <small v-if="episode.available">
                  {{ episode.has_export ? tr('已合成成片') : tr('{p0} 个镜头', { p0: episode.scene_count }) }}
                  · {{ formatDuration(episode.duration_seconds) }}
                  <template v-if="episode.size_bytes"> · {{ formatFileSize(episode.size_bytes) }}</template>
                </small>
                <small v-else>{{ episode.unavailable_reason }}</small>
              </span>
              <CheckCircle2 v-if="selectedHistoryChapterId === episode.chapter_id" :size="17" />
            </button>
          </div>
        </div>
      </Transition>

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
          v-if="modelOptions.length"
          v-model="selectedModelId"
          class="erasure-model-select"
          :options="modelOptions"
          :ariaLabel="tr('处理通道与单价')"
        >
          <template #leading><component :is="kindIcon" :size="15" /></template>
        </AppSelect>
        <span v-else class="erasure-unconfigured">{{ tr('暂未配置可用模型') }}</span>

        <span v-if="selectedModel" class="erasure-rate-chip">
          <Coins :size="14" />
          <span>¥{{ effectiveRate(selectedModel.price_per_second, selectedModel.discount) }}/{{ tr('秒') }}</span>
          <small v-if="selectedModel.discount_description">{{ selectedModel.discount_description }}</small>
        </span>
      </CreationConfigBar>

      <div class="erasure-summary-field">
        <span class="erasure-summary-label">{{ tr('预估费用') }}</span>
        <strong class="erasure-summary-cost">
          {{ estimatedCost !== null ? money(estimatedCost) : tr('选择视频后自动估算') }}
        </strong>
        <small class="erasure-summary-note">
          {{ paramsSummary }} · {{ tr('完成后可在「我的创作」查看进度、预览与下载成片') }}
        </small>
      </div>

      <p v-if="!capabilities.models.length" class="form-error" role="alert">
        {{ tr('暂未配置可用模型，请先在模型配置中启用或从开放平台同步。') }}
      </p>
      <p v-else-if="regionsMissing" class="form-error" role="alert">
        {{ tr('指定区域识别模式下，请至少添加一个识别区域（或切换为全画面自动识别）') }}
      </p>
      <p v-else-if="uploadError" class="form-error" role="alert">{{ uploadError }}</p>

      <AppButton class="create-erasure" variant="primary" size="lg" block type="submit" :disabled="!canSubmit" :loading="submitting">
        <span>
          <Sparkles v-if="!submitting" :size="18" />
          {{ submitting ? (stagingHistory ? tr('正在准备已制作视频…') : meta.submittingLabel) : meta.submitLabel }}
        </span>
        <ArrowRight v-if="!submitting" class="create-arrow" :size="18" />
      </AppButton>
    </form>
  </CreationEntryShell>
</template>

<style scoped>
.erasure-form { display: grid; }
.state-card { display: flex; min-height: 220px; align-items: center; justify-content: center; gap: 10px; border: 1px dashed var(--app-border-strong); border-radius: 16px; background: var(--app-surface); }
.state-card--error { flex-direction: column; color: var(--creation-danger); }
.source-stage { position: relative; min-height: 220px; padding: 26px; border: 1px dashed var(--app-border-strong); border-radius: 16px; background: var(--app-surface); box-sizing: border-box; }
.upload-zone { display: flex; align-items: center; justify-content: center; flex-direction: column; gap: 9px; color: var(--app-accent); cursor: pointer; transition: border-color .15s ease, background-color .15s ease, box-shadow .15s ease; }
.upload-zone:focus-within, .upload-zone.is-dragging { outline: 2px solid var(--app-accent); outline-offset: 2px; }
.upload-zone:hover, .upload-zone.is-dragging, .upload-zone.is-uploading { border-color: var(--app-accent); background: var(--app-accent-soft); box-shadow: var(--app-shadow); }
.upload-zone strong { color: var(--app-text); font-size: 14px; font-weight: 600; }
.upload-zone > span:not(.source-stage-icon) { color: var(--app-text-secondary); font-size: 11px; text-align: center; }
.upload-zone input { position: absolute; width: 1px; height: 1px; opacity: 0; }
.source-stage-icon { display: grid; width: 50px; height: 50px; margin-bottom: 3px; place-items: center; border: 1px solid var(--app-border); border-radius: 14px; color: var(--app-accent); background: var(--app-surface); box-shadow: var(--app-shadow); }
.source-stage-icon.is-compact { width: 38px; height: 38px; margin-bottom: 0; border-radius: 10px; }
.source-stage-icon.is-ready { color: var(--creation-success); background: color-mix(in srgb, var(--creation-success) 10%, var(--app-surface)); }
.uploaded-file { position: relative; display: grid; gap: 10px; padding: 18px 20px; border-style: solid; }
.editor-source-header { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; }
.uploaded-meta { display: grid; justify-items: center; gap: 4px; max-width: 100%; }
.uploaded-meta--inline { justify-items: start; flex: 1; min-width: 0; }
.uploaded-meta strong { max-width: 100%; color: var(--app-text); font-size: 14px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.uploaded-meta small { color: var(--app-text-secondary); font-size: 11px; }
.change-source-btn { flex: 0 0 auto; }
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
.erasure-model-select { width: 250px; max-width: 100%; }
.erasure-unconfigured { padding: 0 8px; color: var(--creation-danger); font-size: 12px; font-weight: 600; }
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
.source-panel-enter-active, .source-panel-leave-active { transition: opacity .16s ease, transform .16s ease; }
.source-panel-enter-from, .source-panel-leave-to { opacity: 0; transform: translateY(5px); }
.spin { animation: spin .9s linear infinite; }
@keyframes spin { to { transform: rotate(360deg); } }
@media (max-width: 620px) {
  .erasure-model-select { width: 100%; }
  .source-stage { min-height: 190px; padding: 18px 14px; }
  .history-selector { grid-template-columns: 1fr; }
  .erasure-summary-note { margin-left: 0; }
}
@media (prefers-reduced-motion: reduce) { .spin, .create-erasure { transition: none; animation: none; } }
</style>
