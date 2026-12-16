<script setup lang="ts">
import { computed, getCurrentInstance, inject, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { routeLocationKey, routerKey } from 'vue-router'
import {
  ArrowLeft,
  BookOpen,
  ChevronsLeftRight,
  Coins,
  Columns2,
  Download,
  FileAudio,
  FileText,
  Languages,
  Maximize2,
  Pause,
  Play,
  Plus,
  RefreshCcw,
  SplitSquareHorizontal,
  Volume2,
  VolumeX,
  ZoomIn,
  ZoomOut,
} from 'lucide-vue-next'
import AppBadge from '@/components/AppBadge.vue'
import AppButton from '@/components/AppButton.vue'
import AppThemeToggle from '@/components/AppThemeToggle.vue'
import { api, mediaUrl, statusLabel } from '@/api'
import { money } from '@/features/billing/recordDisplay'
import { isDubbingTaskActive } from '@/features/projects/projectDisplay'
import { tr } from '@/i18n'
import { notice } from '@/shared/notice'
import { projectDate } from '@/shared/projectOverview'
import { canonicalMediaIdentity, useStableMediaUrl } from '@/shared/stableMediaUrl'
import { TaskStatusEnum, type DubbingTaskItem } from '@/types'

type CompareMode = 'overlay' | 'side-by-side'
type AudioSource = 'result' | 'source'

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

const currentTask = ref<DubbingTaskItem | null>(null)
const siblingTasks = ref<DubbingTaskItem[]>([])
const loading = ref(true)
const loadError = ref('')
const downloadingKey = ref('')

// Stage comparison controls
const compareMode = ref<CompareMode>('overlay')
const splitPercent = ref(50)
const zoom = ref(1)
const panX = ref(0)
const panY = ref(0)
const isDraggingSplit = ref(false)
const isPanning = ref(false)

// Synchronized playback controls
const videoARef = ref<HTMLVideoElement | null>(null)
const videoBRef = ref<HTMLVideoElement | null>(null)
const overlayBoxRef = ref<HTMLDivElement | null>(null)
const isPlaying = ref(false)
const isMuted = ref(false)
const audioSource = ref<AudioSource>('result')
const currentTime = ref(0)
const duration = ref(0)

let loadRevision = 0
let pollTimer: ReturnType<typeof setInterval> | null = null
let panOrigin = { startX: 0, startY: 0, baseX: 0, baseY: 0 }
let syncDriving = false

const hasResultVideo = computed(() => Boolean(currentTask.value?.result_video_url))
const isTaskRunning = computed(() => Boolean(currentTask.value && isDubbingTaskActive(currentTask.value)))
const anySiblingRunning = computed(() => (
  isTaskRunning.value || siblingTasks.value.some(item => isDubbingTaskActive(item))
))

const stableSourceVideoUrl = useStableMediaUrl(() => (
  currentTask.value?.source_url ? mediaUrl(currentTask.value.source_url) : ''
))
const stableResultVideoUrl = useStableMediaUrl(() => (
  currentTask.value?.result_video_url ? mediaUrl(currentTask.value.result_video_url) : ''
))
const stablePosterUrl = useStableMediaUrl(() => {
  const p = currentTask.value?.poster_url || currentTask.value?.poster_thumbnail_url
  return p ? mediaUrl(p) : ''
})
const stableThumbUrl = useStableMediaUrl(() => {
  const p = currentTask.value?.poster_thumbnail_url || currentTask.value?.poster_url
  return p ? mediaUrl(p) : ''
})

const displayTitle = computed(() => {
  const t = currentTask.value
  if (!t) return ''
  if (t.novel_name) {
    const ep = t.episode_number ? tr('第 {p0} 集', { p0: t.episode_number }) : ''
    const sub = t.episode_title || t.source_filename
    return [t.novel_name, ep, sub].filter(Boolean).join(' · ')
  }
  return t.source_filename
})

const stageAspectCss = computed(() => {
  const t = currentTask.value
  const w = t?.source_width || 16
  const h = t?.source_height || 9
  return `${w > 0 ? w : 16} / ${h > 0 ? h : 9}`
})

const stageMaxWidthStyle = computed(() => {
  const t = currentTask.value
  const w = t?.source_width || 16
  const h = t?.source_height || 9
  const ratio = w > 0 && h > 0 ? w / h : 16 / 9
  if (ratio < 0.85) {
    return {
      aspectRatio: `${w} / ${h}`,
      maxHeight: '100%',
      height: '100%',
      width: 'auto',
    }
  }
  return {
    aspectRatio: `${w} / ${h}`,
    width: '100%',
    maxHeight: '100%',
  }
})

const mediaTransformStyle = computed(() => ({
  transform: `translate3d(${panX.value}px, ${panY.value}px, 0) scale(${zoom.value})`,
}))

const sortedSiblings = computed(() => {
  if (siblingTasks.value.length) return siblingTasks.value
  return currentTask.value ? [currentTask.value] : []
})

const effectiveDuration = computed(() => {
  if (duration.value > 0 && Number.isFinite(duration.value)) return duration.value
  return currentTask.value?.source_duration_seconds || 0
})

const sourceSpecText = computed(() => {
  const t = currentTask.value
  if (!t) return ''
  return `${formatClock(t.source_duration_seconds)} · ${t.source_width}×${t.source_height}`
})

const resultSpecText = computed(() => {
  const t = currentTask.value
  if (!t) return ''
  if (!t.result_video_url) return stageLabel(t.stage)
  const fmt = t.output_format === 'ogg_opus' ? 'OGG' : t.output_format.toUpperCase()
  const sr = `${Number((t.sample_rate / 1000).toFixed(1))}kHz`
  return `${formatClock(t.source_duration_seconds)} · ${fmt} · ${sr}`
})

const enhancementLabel = computed(() => {
  const level = currentTask.value?.dialogue_enhancement
  if (level === 'off') return tr('关闭')
  if (level === 'low') return tr('轻度')
  if (level === 'high') return tr('强力降噪')
  return tr('均衡推荐')
})

function badgeTone(status: number): 'accent' | 'success' | 'danger' | 'neutral' {
  if (status === TaskStatusEnum.COMPLETED) return 'success'
  if (status === TaskStatusEnum.FAILED || status === TaskStatusEnum.CANCELLED) return 'danger'
  if (isDubbingTaskActive({ status })) return 'accent'
  return 'neutral'
}

function stageLabel(stage: string): string {
  const map: Record<string, string> = {
    queued: tr('排队等待中…'),
    uploading: tr('正在上传源视频至译制节点…'),
    submitting: tr('正在提交多语种译制模型…'),
    processing: tr('AI 多语种翻译与声纹配音中…'),
    saving: tr('正在封装译制成片与双语字幕…'),
    completed: tr('译制完成'),
    failed: tr('译制失败'),
  }
  return map[stage] || stage || tr('处理中…')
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
  if (!hasResultVideo.value) {
    if (a) a.muted = isMuted.value
    return
  }
  if (a) a.muted = isMuted.value || audioSource.value !== 'source'
  if (b) b.muted = isMuted.value || audioSource.value !== 'result'
}

watch([isMuted, audioSource, hasResultVideo], () => {
  syncAudioMuteStates()
})

watch(compareMode, async () => {
  const savedTime = currentTime.value
  isPlaying.value = false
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

function onGlobalPointerMove(event: PointerEvent) {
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
  isDraggingSplit.value = false
  isPanning.value = false
  window.removeEventListener('pointermove', onGlobalPointerMove)
  window.removeEventListener('pointerup', stopGlobalDrag)
  window.removeEventListener('pointercancel', stopGlobalDrag)
}

async function togglePlay() {
  const primary = hasResultVideo.value ? videoBRef.value : videoARef.value
  const secondary = hasResultVideo.value ? videoARef.value : null
  if (!primary) return
  syncAudioMuteStates()
  if (isPlaying.value) {
    primary.pause()
    secondary?.pause()
    isPlaying.value = false
    return
  }
  if (secondary && Math.abs((secondary.currentTime || 0) - (primary.currentTime || 0)) > 0.05) {
    try { secondary.currentTime = primary.currentTime || 0 } catch { /* ignore */ }
  }
  syncDriving = true
  try {
    await Promise.all([
      primary.play(),
      secondary ? secondary.play().catch(() => undefined) : Promise.resolve(),
    ])
    isPlaying.value = true
  } catch (err) {
    isPlaying.value = false
    if (!(err instanceof DOMException && err.name === 'AbortError')) {
      notice.error(tr('视频暂时无法播放，请稍后刷新重试'))
    }
  } finally {
    syncDriving = false
  }
}

function onOverlayFrameClick(event: MouseEvent) {
  if (zoom.value > 1 || isDraggingSplit.value) return
  const target = event.target as HTMLElement | null
  if (target?.closest('.split-divider')) return
  void togglePlay()
}

function onIndependentPanePlay(which: AudioSource) {
  if (syncDriving || compareMode.value !== 'side-by-side') return
  audioSource.value = which
  isMuted.value = false
  if (which === 'source') {
    if (videoARef.value) videoARef.value.muted = false
    if (videoBRef.value && !videoBRef.value.paused) videoBRef.value.pause()
  } else {
    if (videoBRef.value) videoBRef.value.muted = false
    if (videoARef.value && !videoARef.value.paused) videoARef.value.pause()
  }
  isPlaying.value = false
}

function onPrimaryLoadedMetadata() {
  const primary = hasResultVideo.value ? videoBRef.value : videoARef.value
  if (primary && Number.isFinite(primary.duration) && primary.duration > 0) {
    duration.value = primary.duration
  }
  syncAudioMuteStates()
}

function onPrimaryTimeUpdate() {
  const primary = hasResultVideo.value ? videoBRef.value : videoARef.value
  const secondary = hasResultVideo.value ? videoARef.value : null
  if (!primary) return
  currentTime.value = primary.currentTime || 0
  if (Number.isFinite(primary.duration) && primary.duration > 0) {
    duration.value = primary.duration
  }
  if (secondary && !secondary.paused && Math.abs((secondary.currentTime || 0) - currentTime.value) > 0.15) {
    try {
      secondary.currentTime = currentTime.value
    } catch {
      // Ignore transient seek before metadata ready
    }
  }
}

function onPrimaryEnded() {
  isPlaying.value = false
  videoARef.value?.pause()
  videoBRef.value?.pause()
}

function onTimelineInput(event: Event) {
  const nextTime = Number((event.target as HTMLInputElement).value)
  if (!Number.isFinite(nextTime)) return
  currentTime.value = nextTime
  if (videoARef.value) {
    try { videoARef.value.currentTime = nextTime } catch { /* ignore */ }
  }
  if (videoBRef.value) {
    try { videoBRef.value.currentTime = nextTime } catch { /* ignore */ }
  }
}

function isSameSourceEpisode(a: DubbingTaskItem, b: DubbingTaskItem): boolean {
  if (a.id === b.id) return true
  if (a.chapter_id && b.chapter_id && a.chapter_id === b.chapter_id) return true
  const srcA = canonicalMediaIdentity(a.source_url)
  const srcB = canonicalMediaIdentity(b.source_url)
  if (srcA && srcB && srcA === srcB) return true
  return (
    a.source_filename === b.source_filename
    && a.source_size_bytes === b.source_size_bytes
    && Math.abs(a.source_duration_seconds - b.source_duration_seconds) < 0.2
  )
}

function stopPolling() {
  if (pollTimer) {
    clearInterval(pollTimer)
    pollTimer = null
  }
}

function syncPolling() {
  if (anySiblingRunning.value) {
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
    const detailRes = await api.dubbingTask(taskId)
    if (rev !== loadRevision) return
    const detail = detailRes.data
    currentTask.value = detail

    const listRes = await api.dubbingTasks({
      ...(detail.novel_id ? { novel_id: detail.novel_id } : {}),
      page: 1,
      page_size: 60,
    }).catch(() => null)
    if (rev !== loadRevision) return

    if (listRes?.data?.items?.length) {
      const matched = listRes.data.items.filter(item => isSameSourceEpisode(detail, item))
      siblingTasks.value = matched.length ? matched : [detail]
    } else {
      siblingTasks.value = [detail]
    }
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

async function selectSiblingTask(item: DubbingTaskItem) {
  if (item.id === currentTask.value?.id) return
  videoARef.value?.pause()
  videoBRef.value?.pause()
  isPlaying.value = false
  currentTime.value = 0
  currentTask.value = item
  if (router?.replace) {
    await router.replace(`/drama-translation/${item.id}`)
  } else if (router) {
    await router.push(`/drama-translation/${item.id}`)
  }
}

async function goBack() {
  if (router) {
    await router.push({ path: '/projects', query: { source: 'dubbing' } })
  }
}

async function goToCreateTranslation() {
  if (router) {
    await router.push('/create/drama-translation')
  }
}

async function downloadArtifact(artifact: 'video' | 'audio' | 'subtitle' | 'source_subtitle') {
  const task = currentTask.value
  if (!task || downloadingKey.value) return
  downloadingKey.value = artifact
  const stem = task.source_filename.replace(/\.[^.]+$/, '') || 'episode'
  const extMap = {
    video: '.mp4',
    audio: task.output_format === 'mp3' ? '.mp3' : task.output_format === 'ogg_opus' ? '.ogg' : '.wav',
    subtitle: `.${task.target_language}.srt`,
    source_subtitle: '.source.srt',
  }
  const suffix = artifact === 'video'
    ? `-${task.target_language}${extMap.video}`
    : artifact === 'audio'
      ? `-${task.target_language}-audio${extMap.audio}`
      : extMap[artifact]
  try {
    await api.downloadDubbingArtifact(task.id, artifact, `${stem}${suffix}`)
  } catch (err) {
    notice.error(err instanceof Error ? err.message : tr('下载文件失败'))
  } finally {
    downloadingKey.value = ''
  }
}

watch(routeTaskId, nextId => {
  if (nextId && nextId !== currentTask.value?.id) {
    videoARef.value?.pause()
    videoBRef.value?.pause()
    isPlaying.value = false
    currentTime.value = 0
    void loadTaskBundle(nextId)
  }
})

onMounted(() => {
  if (routeTaskId.value) {
    void loadTaskBundle(routeTaskId.value)
  } else {
    loading.value = false
    loadError.value = tr('未指定短剧出海译制任务')
  }
})

onBeforeUnmount(() => {
  loadRevision += 1
  stopPolling()
  stopGlobalDrag()
})
</script>

<template>
  <main class="dubbing-detail" :aria-label="tr('短剧出海译制前后对比详情')">
    <!-- Top Workbench Header -->
    <header class="detail-header">
      <div class="detail-header__left">
        <button
          type="button"
          class="detail-back-btn"
          data-test="dubbing-detail-back"
          :aria-label="tr('返回我的创作')"
          @click="goBack"
        >
          <ArrowLeft :size="18" />
        </button>
        <div class="detail-header__titles">
          <h1>
            {{
              currentTask
                ? `${tr('短剧出海')} · ${currentTask.target_language_label}`
                : tr('短剧出海译制详情')
            }}
          </h1>
          <div v-if="currentTask" class="detail-header__sub">
            <span class="detail-filename" :title="displayTitle">{{ displayTitle }}</span>
            <AppBadge size="sm" :tone="badgeTone(currentTask.status)">{{ statusLabel(currentTask.status) }}</AppBadge>
            <span class="detail-lang-pill">{{ currentTask.target_language.toUpperCase() }}</span>
          </div>
        </div>
      </div>

      <div class="detail-header__actions">
        <AppButton
          variant="secondary"
          size="sm"
          data-test="header-new-dubbing-btn"
          @click="goToCreateTranslation"
        >
          <Plus :size="14" />{{ tr('新建其他语种译制') }}
        </AppButton>
        <AppButton
          v-if="currentTask?.result_video_url"
          variant="primary"
          size="sm"
          data-test="download-dubbed-video-btn"
          :loading="downloadingKey === 'video'"
          @click="downloadArtifact('video')"
        >
          <Download :size="14" />{{ tr('下载译制视频') }}
        </AppButton>
        <AppThemeToggle placement="topbar" />
      </div>
    </header>

    <!-- Loading / Error States -->
    <section v-if="loading && !currentTask" class="detail-state" role="status">
      <RefreshCcw class="spin" :size="22" />
      <span>{{ tr('正在加载短剧出海译制详情…') }}</span>
    </section>

    <section v-else-if="loadError && !currentTask" class="detail-state is-error" role="alert">
      <strong>{{ loadError }}</strong>
      <div class="detail-state__actions">
        <AppButton variant="secondary" size="sm" @click="goBack">{{ tr('返回我的创作') }}</AppButton>
        <AppButton v-if="routeTaskId" variant="primary" size="sm" @click="loadTaskBundle(routeTaskId)">{{ tr('重新加载') }}</AppButton>
      </div>
    </section>

    <!-- Main Split Workbench -->
    <div v-else-if="currentTask" class="detail-body">
      <aside class="detail-sidebar" :aria-label="tr('译制语种版本与配置参数')">
        <!-- A / B Source vs Dubbed Result Summary -->
        <section class="sidebar-section">
          <h2 class="sidebar-section__title">{{ tr('对比媒体') }}</h2>
          <div class="media-pair-list">
            <div class="media-pair-card" data-test="dubbing-media-card-a">
              <div class="media-pair-card__thumb">
                <span class="media-tag is-a">A</span>
                <img v-if="stableThumbUrl" :src="stableThumbUrl" alt="" />
                <span v-else class="media-pair-card__placeholder">{{ tr('原片') }}</span>
              </div>
              <div class="media-pair-card__info">
                <strong :title="currentTask.source_filename">{{ tr('原片') }} · {{ currentTask.source_filename }}</strong>
                <small>{{ sourceSpecText }}</small>
              </div>
            </div>

            <div class="media-pair-card is-active" data-test="dubbing-media-card-b">
              <div class="media-pair-card__thumb">
                <span class="media-tag is-b">B</span>
                <img v-if="stableThumbUrl" :src="stableThumbUrl" alt="" />
                <span v-else class="media-pair-card__placeholder">{{ currentTask.target_language.toUpperCase() }}</span>
              </div>
              <div class="media-pair-card__info">
                <strong>{{ currentTask.target_language_label }} · {{ tr('译制成片') }}</strong>
                <small>{{ resultSpecText }}</small>
              </div>
            </div>
          </div>
        </section>

        <!-- Sibling Language Versions for Same Episode -->
        <section class="sidebar-section">
          <div class="sidebar-section__head">
            <h2 class="sidebar-section__title">{{ tr('同集译制语种') }}</h2>
            <span class="sidebar-count">{{ tr('共 {p0} 个语种任务', { p0: sortedSiblings.length }) }}</span>
          </div>
          <div class="version-list" role="listbox" :aria-label="tr('同集译制语种列表')">
            <button
              v-for="item in sortedSiblings"
              :key="item.id"
              type="button"
              role="option"
              class="version-item"
              :class="{ 'is-selected': item.id === currentTask.id }"
              :aria-selected="item.id === currentTask.id"
              :data-sibling-id="item.id"
              @click="selectSiblingTask(item)"
            >
              <div class="version-item__top">
                <span class="version-item__badge">{{ item.target_language.toUpperCase() }}</span>
                <span class="version-item__kind">
                  <Languages :size="12" aria-hidden="true" />
                  {{ item.target_language_label }}
                </span>
                <AppBadge size="sm" :tone="badgeTone(item.status)">{{ statusLabel(item.status) }}</AppBadge>
              </div>
              <p class="version-item__summary">
                {{ item.mode === 'custom_subtitle' ? tr('外部 SRT 字幕配音') : tr('AI 自动翻译与声纹克隆') }}
              </p>
              <div class="version-item__foot">
                <time :datetime="item.created_at">{{ projectDate(item.created_at) }}</time>
                <span>{{ money(Number(item.actual_cost ?? item.estimated_cost ?? 0)) }}</span>
              </div>
            </button>
          </div>
        </section>

        <!-- Deliverables Download Panel -->
        <section
          v-if="currentTask.result_video_url || currentTask.result_audio_url || currentTask.result_subtitle_url || currentTask.result_source_subtitle_url"
          class="sidebar-section"
          data-test="dubbing-deliverables"
        >
          <h2 class="sidebar-section__title">{{ tr('可下载产物') }}</h2>
          <div class="deliverable-grid">
            <button
              v-if="currentTask.result_video_url"
              type="button"
              class="deliverable-btn"
              :disabled="Boolean(downloadingKey)"
              @click="downloadArtifact('video')"
            >
              <Download :size="14" />
              <span>{{ tr('译制视频 (.mp4)') }}</span>
            </button>
            <button
              v-if="currentTask.result_audio_url"
              type="button"
              class="deliverable-btn"
              :disabled="Boolean(downloadingKey)"
              @click="downloadArtifact('audio')"
            >
              <FileAudio :size="14" />
              <span>{{ tr('下载配音音轨') }}</span>
            </button>
            <button
              v-if="currentTask.result_subtitle_url"
              type="button"
              class="deliverable-btn"
              :disabled="Boolean(downloadingKey)"
              @click="downloadArtifact('subtitle')"
            >
              <FileText :size="14" />
              <span>{{ tr('下载译文字幕 (.srt)') }}</span>
            </button>
            <button
              v-if="currentTask.result_source_subtitle_url"
              type="button"
              class="deliverable-btn"
              :disabled="Boolean(downloadingKey)"
              @click="downloadArtifact('source_subtitle')"
            >
              <FileText :size="14" />
              <span>{{ tr('下载源语言字幕 (.srt)') }}</span>
            </button>
          </div>
        </section>

        <!-- Configuration Snapshot -->
        <section class="sidebar-section">
          <h2 class="sidebar-section__title">{{ tr('当前译制参数') }}</h2>
          <dl class="param-list">
            <div class="param-row">
              <dt>{{ tr('目标语种') }}</dt>
              <dd>{{ currentTask.target_language_label }}</dd>
            </div>
            <div class="param-row">
              <dt>{{ tr('配音译制模式') }}</dt>
              <dd>{{ currentTask.mode === 'custom_subtitle' ? tr('外部 SRT 字幕配音') : tr('AI 自动翻译与声纹克隆') }}</dd>
            </div>
            <div class="param-row">
              <dt>{{ tr('人声增强档位') }}</dt>
              <dd>{{ enhancementLabel }}</dd>
            </div>
            <div v-if="currentTask.model_name" class="param-row">
              <dt>{{ tr('处理模型') }}</dt>
              <dd>{{ currentTask.model_name }}</dd>
            </div>
            <div class="param-row">
              <dt>{{ tr('输出音轨规格') }}</dt>
              <dd>
                {{ currentTask.output_format === 'ogg_opus' ? 'OGG' : currentTask.output_format.toUpperCase() }}
                · {{ Number((currentTask.sample_rate / 1000).toFixed(1)) }} kHz
              </dd>
            </div>
            <div class="param-row">
              <dt>{{ tr('分辨率') }}</dt>
              <dd>{{ currentTask.source_width }}×{{ currentTask.source_height }}</dd>
            </div>
            <div class="param-row">
              <dt>{{ tr('视频时长') }}</dt>
              <dd>{{ currentTask.source_duration_seconds.toFixed(2) }} {{ tr('秒') }}</dd>
            </div>
            <div class="param-row">
              <dt>{{ tr('任务费用') }}</dt>
              <dd class="is-cost">
                <Coins :size="12" aria-hidden="true" />
                {{
                  currentTask.actual_cost != null
                    ? `${tr('实扣')} ${money(Number(currentTask.actual_cost))}`
                    : `${tr('预估')} ${money(Number(currentTask.estimated_cost || 0))}`
                }}
              </dd>
            </div>
          </dl>

          <div v-if="currentTask.glossaries?.length" class="glossary-snapshot" data-test="dubbing-glossary-snapshot">
            <span>{{ tr('专有术语表') }}（{{ currentTask.glossaries.length }}）</span>
            <div class="glossary-snapshot__chips">
              <span v-for="(g, idx) in currentTask.glossaries" :key="`${g.source}-${idx}`" class="glossary-tag">
                <BookOpen :size="11" />
                <strong>{{ g.source }}</strong>
                <template v-if="g.target">→ <em>{{ g.target }}</em></template>
              </span>
            </div>
          </div>
        </section>
      </aside>

      <!-- Right Comparison Stage -->
      <section class="detail-stage" :aria-label="tr('生成前后画面与音轨对比')">
        <!-- Top Stage Toolbar -->
        <div class="stage-toolbar">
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
              <SplitSquareHorizontal :size="15" />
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
              <Columns2 :size="15" />
              <span>{{ tr('独立对比') }}</span>
            </button>
          </div>

          <div class="stage-toolbar__right">
            <div
              v-if="hasResultVideo"
              class="audio-switch-group"
              role="group"
              :aria-label="tr('试听音轨切换')"
            >
              <button
                type="button"
                class="audio-switch-btn"
                :class="{ 'is-active': audioSource === 'source' }"
                data-audio-source="source"
                @click="audioSource = 'source'"
              >
                {{ tr('原片音轨 A') }}
              </button>
              <button
                type="button"
                class="audio-switch-btn"
                :class="{ 'is-active': audioSource === 'result' }"
                data-audio-source="result"
                @click="audioSource = 'result'"
              >
                {{ tr('译制配音 B') }}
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
                <ZoomOut :size="15" />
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
                <ZoomIn :size="15" />
              </button>
              <button
                type="button"
                class="zoom-reset-btn"
                :class="{ 'is-active': zoom === 1 }"
                data-test="zoom-reset"
                :title="tr('恢复 1:1 原始比例')"
                @click="resetZoom"
              >
                <Maximize2 v-if="zoom > 1" :size="13" />
                <span>1:1</span>
              </button>
            </div>
          </div>
        </div>

        <!-- Center Video Comparison Viewport -->
        <div class="stage-viewport">
          <div
            v-if="currentTask.status === TaskStatusEnum.FAILED || currentTask.status === TaskStatusEnum.CANCELLED"
            class="stage-status-card is-failed"
            role="alert"
          >
            <strong>{{ tr('当前语种译制未完成') }}</strong>
            <p>{{ currentTask.error_message || tr('处理未成功完成，本次任务未扣除任何费用。') }}</p>
            <AppButton variant="primary" size="sm" @click="goToCreateTranslation">
              <Plus :size="14" />{{ tr('重新提交译制') }}
            </AppButton>
          </div>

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
              @click="onOverlayFrameClick"
            >
              <div class="compare-layer is-layer-a">
                <div class="compare-media-transform" :style="mediaTransformStyle">
                  <video
                    ref="videoARef"
                    class="compare-video"
                    playsinline
                    preload="auto"
                    :poster="stablePosterUrl || undefined"
                    :src="stableSourceVideoUrl"
                    @loadedmetadata="!hasResultVideo && onPrimaryLoadedMetadata()"
                    @timeupdate="!hasResultVideo && onPrimaryTimeUpdate()"
                    @ended="!hasResultVideo && onPrimaryEnded()"
                  />
                </div>
              </div>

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
                    playsinline
                    preload="auto"
                    :poster="stablePosterUrl || undefined"
                    :src="stableResultVideoUrl"
                    @loadedmetadata="onPrimaryLoadedMetadata"
                    @timeupdate="onPrimaryTimeUpdate"
                    @ended="onPrimaryEnded"
                  />
                </div>
              </div>

              <span class="corner-badge is-left">A · {{ tr('原片') }}</span>
              <span v-if="hasResultVideo" class="corner-badge is-right">
                B · {{ currentTask.target_language_label }}
              </span>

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

              <!-- Processing Live Overlay Pill -->
              <div v-if="!hasResultVideo && isTaskRunning" class="processing-floating-card" role="status" aria-live="polite">
                <div class="processing-floating-card__head">
                  <RefreshCcw class="spin" :size="15" />
                  <strong>{{ stageLabel(currentTask.stage) }}</strong>
                  <span>{{ currentTask.progress }}%</span>
                </div>
                <span class="processing-bar">
                  <i :style="{ width: `${Math.min(100, Math.max(6, currentTask.progress))}%` }" />
                </span>
                <small>{{ tr('当前可完整预览原片 A，译制完成后将自动开启原声与译制配音同步对比') }}</small>
              </div>
            </div>

            <!-- Side-by-Side Independent Comparison Mode -->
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
                      :poster="stablePosterUrl || undefined"
                      :src="stableSourceVideoUrl"
                      @play="onIndependentPanePlay('source')"
                    />
                  </div>
                  <span class="corner-badge is-top-left">A · {{ tr('原片') }}</span>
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
                      :poster="stablePosterUrl || undefined"
                      :src="stableResultVideoUrl"
                      @play="onIndependentPanePlay('result')"
                      @loadedmetadata="onPrimaryLoadedMetadata"
                      @timeupdate="onPrimaryTimeUpdate"
                      @ended="onPrimaryEnded"
                    />
                  </div>
                  <span class="corner-badge is-top-left is-accent">
                    B · {{ currentTask.target_language_label }}
                  </span>
                </div>
              </div>
            </div>
          </div>
        </div>

        <!-- Bottom Synchronized Playback Transport Bar -->
        <footer class="stage-transport">
          <input
            type="range"
            class="transport-timeline"
            data-test="timeline-scrub"
            min="0"
            :max="effectiveDuration > 0 ? effectiveDuration : 1"
            step="0.02"
            :value="currentTime"
            :disabled="currentTask.status === TaskStatusEnum.FAILED || currentTask.status === TaskStatusEnum.CANCELLED"
            :aria-label="tr('播放进度')"
            @input="onTimelineInput"
          />

          <div class="transport-controls">
            <span class="transport-timecode" data-test="transport-timecode">
              <strong>{{ formatClock(currentTime) }}</strong>
              <span> / {{ formatClock(effectiveDuration) }}</span>
            </span>

            <button
              type="button"
              class="transport-play-btn"
              data-test="transport-play"
              :disabled="currentTask.status === TaskStatusEnum.FAILED || currentTask.status === TaskStatusEnum.CANCELLED"
              :aria-label="isPlaying ? tr('暂停对比播放') : tr('开始同步对比播放')"
              @click="togglePlay"
            >
              <Pause v-if="isPlaying" :size="19" />
              <Play v-else :size="19" />
            </button>

            <div class="transport-right">
              <span v-if="hasResultVideo" class="transport-audio-hint">
                {{ audioSource === 'result' ? tr('当前音轨：B 译制配音') : tr('当前音轨：A 原片') }}
              </span>
              <button
                type="button"
                class="transport-mute-btn"
                data-test="transport-mute"
                :aria-label="isMuted ? tr('取消静音') : tr('静音')"
                @click="isMuted = !isMuted"
              >
                <VolumeX v-if="isMuted" :size="18" />
                <Volume2 v-else :size="18" />
              </button>
            </div>
          </div>
        </footer>
      </section>
    </div>
  </main>
</template>

<style scoped>
.dubbing-detail {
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
  gap: 16px;
  min-height: 56px;
  padding: 8px 18px;
  border-bottom: 1px solid var(--app-border);
  background: var(--app-surface);
}

.detail-header__left {
  display: flex;
  align-items: center;
  gap: 12px;
  min-width: 0;
}

.detail-back-btn {
  display: grid;
  flex: 0 0 auto;
  width: 34px;
  height: 34px;
  place-items: center;
  border: 1px solid var(--app-border);
  border-radius: 9px;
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
  display: grid;
  gap: 2px;
  min-width: 0;
}
.detail-header__titles h1 {
  margin: 0;
  font-size: 15px;
  font-weight: 700;
  line-height: 1.3;
}
.detail-header__sub {
  display: flex;
  align-items: center;
  gap: 7px;
  min-width: 0;
}
.detail-filename {
  max-width: 340px;
  overflow: hidden;
  color: var(--app-text-secondary);
  font-size: 12px;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.detail-lang-pill {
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
  grid-template-columns: 332px minmax(0, 1fr);
  min-height: 0;
  overflow: hidden;
}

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
  padding: 7px;
  border: 1px solid var(--app-border);
  border-radius: 11px;
  background: var(--app-surface-muted);
}
.media-pair-card.is-active {
  border-color: color-mix(in srgb, var(--app-accent) 45%, var(--app-border));
  background: color-mix(in srgb, var(--app-accent-soft) 55%, var(--app-surface));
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
  max-height: 210px;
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

.deliverable-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 7px;
}
.deliverable-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  min-height: 34px;
  padding: 6px 9px;
  border: 1px solid var(--app-border);
  border-radius: 9px;
  color: var(--app-text);
  background: var(--app-surface-muted);
  font: inherit;
  font-size: 11.5px;
  font-weight: 620;
  cursor: pointer;
  transition: border-color .15s ease, color .15s ease, background-color .15s ease;
}
.deliverable-btn:hover:not(:disabled) {
  border-color: var(--app-accent);
  color: var(--app-accent);
  background: var(--app-accent-soft);
}
.deliverable-btn:focus-visible {
  outline: 2px solid var(--app-accent);
  outline-offset: 1px;
}
.deliverable-btn:disabled {
  opacity: .5;
  cursor: not-allowed;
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

.glossary-snapshot {
  display: grid;
  gap: 6px;
  padding: 10px 12px;
  border: 1px solid var(--app-border);
  border-radius: 11px;
  background: var(--app-surface-muted);
}
.glossary-snapshot > span {
  color: var(--app-text-secondary);
  font-size: 11.5px;
  font-weight: 650;
}
.glossary-snapshot__chips {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
}
.glossary-tag {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 3px 8px;
  border: 1px solid var(--app-border);
  border-radius: 999px;
  background: var(--app-surface);
  color: var(--app-text);
  font-size: 11px;
}
.glossary-tag em {
  font-style: normal;
  color: var(--app-accent);
  font-weight: 600;
}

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
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  min-height: 50px;
  padding: 8px 18px;
  border-bottom: 1px solid var(--app-border);
  background: var(--app-surface);
}

.compare-mode-group {
  display: inline-flex;
  gap: 4px;
  padding: 3px;
  border: 1px solid var(--app-border);
  border-radius: 10px;
  background: var(--app-surface-muted);
}
.compare-mode-btn {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 30px;
  padding: 0 12px;
  border: 0;
  border-radius: 7px;
  color: var(--app-text-secondary);
  background: transparent;
  font: inherit;
  font-size: 12.5px;
  font-weight: 640;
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

.stage-toolbar__right {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 14px;
}

.audio-switch-group {
  display: inline-flex;
  gap: 2px;
  padding: 2px;
  border: 1px solid var(--app-border);
  border-radius: 9px;
  background: var(--app-surface-muted);
}
.audio-switch-btn {
  height: 27px;
  padding: 0 10px;
  border: 0;
  border-radius: 7px;
  color: var(--app-text-secondary);
  background: transparent;
  font: inherit;
  font-size: 11.5px;
  font-weight: 640;
  cursor: pointer;
}
.audio-switch-btn.is-active {
  color: var(--wb-on-accent, #fff);
  background: var(--app-accent);
}
.audio-switch-btn:focus-visible {
  outline: 2px solid var(--app-accent);
  outline-offset: 1px;
}

.zoom-controls {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}
.zoom-icon-btn {
  display: grid;
  width: 28px;
  height: 28px;
  place-items: center;
  border: 1px solid transparent;
  border-radius: 7px;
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
  width: 86px;
  accent-color: var(--app-accent);
  cursor: pointer;
}
.zoom-reset-btn {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  height: 26px;
  padding: 0 8px;
  border: 1px solid var(--app-border);
  border-radius: 6px;
  color: var(--app-text-secondary);
  background: var(--app-surface-muted);
  font: inherit;
  font-size: 11.5px;
  font-weight: 680;
  cursor: pointer;
}
.zoom-reset-btn:hover {
  color: var(--app-text);
  border-color: var(--app-border-strong);
}

.stage-viewport {
  display: flex;
  flex: 1 1 auto;
  align-items: center;
  justify-content: center;
  min-height: 0;
  padding: 18px 22px;
  overflow: hidden;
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
  max-width: 100%;
  max-height: 100%;
  overflow: hidden;
  cursor: pointer;
}

.compare-layer {
  position: absolute;
  inset: 0;
  overflow: hidden;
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
  bottom: 0;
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

.processing-floating-card {
  position: absolute;
  top: 16px;
  right: 16px;
  left: 16px;
  z-index: 6;
  display: grid;
  gap: 8px;
  max-width: 440px;
  margin: 0 auto;
  padding: 12px 15px;
  border: 1px solid rgb(255 255 255 / 18%);
  border-radius: 12px;
  color: #f8fafc;
  background: rgb(15 23 42 / 82%);
  backdrop-filter: blur(12px);
}
.processing-floating-card__head {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12.5px;
}
.processing-floating-card__head strong {
  flex: 1;
}
.processing-bar {
  display: block;
  height: 5px;
  overflow: hidden;
  border-radius: 999px;
  background: rgb(255 255 255 / 18%);
}
.processing-bar i {
  display: block;
  height: 100%;
  border-radius: inherit;
  background: var(--app-accent);
  transition: width .24s ease;
}
.processing-floating-card small {
  color: #cbd5e1;
  font-size: 11px;
}

.side-by-side-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  align-items: center;
  gap: 14px;
  width: 100%;
  height: 100%;
  padding: 14px;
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

.stage-transport {
  display: grid;
  flex: 0 0 auto;
  gap: 8px;
  padding: 10px 22px 14px;
  border-top: 1px solid var(--app-border);
  background: var(--app-surface);
}
.transport-timeline {
  width: 100%;
  height: 4px;
  margin: 0;
  accent-color: var(--app-accent);
  cursor: pointer;
}
.transport-controls {
  display: grid;
  grid-template-columns: 1fr auto 1fr;
  align-items: center;
  gap: 12px;
}
.transport-timecode {
  color: var(--app-text-secondary);
  font-size: 12.5px;
  font-variant-numeric: tabular-nums;
}
.transport-timecode strong {
  color: var(--app-text);
  font-weight: 700;
}
.transport-play-btn {
  display: grid;
  width: 38px;
  height: 38px;
  place-items: center;
  border: 1px solid var(--app-border);
  border-radius: 999px;
  color: var(--app-text);
  background: var(--app-surface-muted);
  cursor: pointer;
  transition: color .15s ease, border-color .15s ease, background-color .15s ease;
}
.transport-play-btn:hover:not(:disabled) {
  color: var(--wb-on-accent, #fff);
  border-color: var(--app-accent);
  background: var(--app-accent);
}
.transport-play-btn:focus-visible {
  outline: 2px solid var(--app-accent);
  outline-offset: 2px;
}
.transport-play-btn:disabled {
  opacity: .45;
  cursor: not-allowed;
}
.transport-right {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 10px;
}
.transport-audio-hint {
  color: var(--app-text-muted);
  font-size: 11.5px;
}
.transport-mute-btn {
  display: grid;
  width: 32px;
  height: 32px;
  place-items: center;
  border: 0;
  border-radius: 8px;
  color: var(--app-text-secondary);
  background: transparent;
  cursor: pointer;
}
.transport-mute-btn:hover {
  color: var(--app-text);
  background: var(--app-surface-muted);
}
.transport-mute-btn:focus-visible {
  outline: 2px solid var(--app-accent);
  outline-offset: 1px;
}

.spin { animation: spin .9s linear infinite; }
@keyframes spin { to { transform: rotate(360deg); } }

@media (max-width: 960px) {
  .dubbing-detail {
    height: auto;
    min-height: 100vh;
    overflow: auto;
  }
  .detail-body {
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
    min-height: 460px;
  }
  .side-by-side-grid {
    grid-template-columns: 1fr;
  }
}
@media (prefers-reduced-motion: reduce) {
  .spin, .split-divider__knob, .processing-bar i {
    transition: none;
    animation: none;
  }
}
</style>
