<script setup lang="ts">
import { computed, getCurrentInstance, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import {
  AlertCircle,
  ArrowUpRight,
  BookOpen,
  Check,
  Clapperboard,
  Coins,
  Copy,
  Download,
  Film,
  Globe,
  Layers,
  PanelRightClose,
  Play,
  Plus,
  Search,
  Share2,
  Shield,
  Star,
  Trash2,
  Users,
  X,
} from 'lucide-vue-next'
import { api, authHeaders, mediaUrl } from '@/api'
import AppButton from '@/components/AppButton.vue'
import AppSelect from '@/components/AppSelect.vue'
import { useAuthStore } from '@/features/auth/authStore'
import { money } from '@/features/billing/recordDisplay'
import FinishedCover from '@/features/finished-episodes/FinishedCover.vue'
import { finishedApi, runtime, versionName, type FinishedVersion } from '@/features/finished-episodes/api'
import { workApi, workStatus, type WorkAction, type WorkDetail } from '@/features/portfolio/api'
import { exportApi } from '@/features/video-export/api'
import { tr } from '@/i18n'
import { confirmVideoDeletion } from '@/shared/confirmCreativeDeletion'
import { appConfirm } from '@/shared/confirmDialog'
import { downloadFile } from '@/shared/downloadFile'
import { notice } from '@/shared/notice'
import { projectEntryRoute, projectSource } from '@/shared/shortDramaProject'
import { extractVideoErrorText } from '@/shared/videoGenerationError'
import {
  TaskStatusEnum,
  type Asset,
  type EpisodeProgressState,
  type ProjectEpisodeSummary,
  type ProjectEpisodesOverview,
  type ProjectOverviewItem,
  type Scene,
  type Video,
  type WorkbenchBootstrap,
} from '@/types'

export type DrawerPaneTab = 'shots' | 'finished' | 'script'
type EpisodeFilter = 'all' | 'finished' | 'in_progress' | 'pending' | 'failed'

const props = withDefaults(defineProps<{
  open: boolean
  project: ProjectOverviewItem | null
  editable: boolean
  showBilling?: boolean
  cost?: number
  costState?: 'loading' | 'ready' | 'error' | 'pending'
  initialTab?: DrawerPaneTab
  initialChapterId?: number | null
  initialVersionId?: number | null
  anchorEl?: HTMLElement | null
}>(), {
  showBilling: false,
  initialTab: 'shots',
  initialChapterId: null,
  initialVersionId: null,
  anchorEl: null,
})

const emit = defineEmits<{
  close: []
  portfolioUpdated: []
}>()

const instance = getCurrentInstance()
const auth = useAuthStore()

// In-memory caches so opening/re-opening or switching episodes has zero blank loading screen
const overviewCache = new Map<number, ProjectEpisodesOverview>()
const bootstrapCache = new Map<string, WorkbenchBootstrap>()
const versionsCache = new Map<number, FinishedVersion[]>()

const episodesData = ref<ProjectEpisodesOverview | null>(null)
const selectedChapterId = ref<number>(0)
const activeTab = ref<DrawerPaneTab>('shots')
const episodeSearch = ref('')
const episodeFilter = ref<EpisodeFilter>('all')

const currentBootstrap = ref<WorkbenchBootstrap | null>(null)
const loadingBootstrap = ref(false)
const playingSceneId = ref<number | null>(null)

// Embedded finished-episode player & portfolio publishing state
const versions = ref<FinishedVersion[]>([])
const selectedVersionId = ref<number>(0)
const playingFinished = ref(false)
const finishedStreamUrl = ref('')
const finishedPlayerRef = ref<HTMLVideoElement | null>(null)
const downloadingFinished = ref(false)
const removingFinished = ref(false)
const playerError = ref('')

const publishPanelOpen = ref(false)
const workDetail = ref<WorkDetail | null>(null)
const savingPublish = ref(false)
const copiedShare = ref(false)
const featuredOrder = ref(0)
const creatingEpisode = ref(false)

// Viewport alignment: flush with the right edge of .app-sidebar on desktop
const shellOffset = ref({ left: 0, top: 0 })
let overviewAbort: AbortController | null = null
let bootstrapAbort: AbortController | null = null
let resizeObserver: ResizeObserver | null = null

function updateAnchorBounds() {
  if (typeof window === 'undefined') return
  if (window.innerWidth <= 900) {
    shellOffset.value = { left: 0, top: 0 }
    return
  }
  const el = props.anchorEl
  const appMain = el?.closest('.app-main') as HTMLElement | null
  const target = appMain || el
  if (target) {
    const rect = target.getBoundingClientRect()
    shellOffset.value = {
      left: Math.max(0, Math.round(rect.left)),
      top: Math.max(0, Math.round(rect.top)),
    }
  }
}

const canManagePortfolio = computed(() => auth.enabled !== true || ['admin', 'super'].includes(auth.role ?? ''))

// Optimistic episode list rendered on frame 0 before network response returns (no loading spinner!)
const displayEpisodes = computed<ProjectEpisodeSummary[]>(() => {
  if (episodesData.value) return episodesData.value.episodes
  const count = Math.min(props.project?.production.chapter_count ?? 0, 30)
  return Array.from({ length: count }, (_, idx) => ({
    chapter_id: -(idx + 1),
    number: idx + 1,
    title: tr('第 {p0} 集', { p0: idx + 1 }),
    has_content: true,
    has_script: false,
    shot_count: 0,
    ready_shot_count: 0,
    active_shot_count: 0,
    failed_shot_count: 0,
    duration_seconds: 0,
    segments: [],
    state: 'in_progress',
    latest_export: null,
  }))
})

const episodeCounts = computed<Record<EpisodeFilter, number>>(() => {
  const list = displayEpisodes.value
  let finished = 0
  let inProgress = 0
  let pending = 0
  let failed = 0
  for (const ep of list) {
    if (ep.state === 'finished') finished++
    else if (ep.state === 'failed' || ep.failed_shot_count > 0) failed++
    else if (ep.state === 'not_started') pending++
    else inProgress++
  }
  return { all: list.length, finished, in_progress: inProgress, pending, failed }
})

const filteredEpisodes = computed(() => {
  const q = episodeSearch.value.trim().toLowerCase()
  return displayEpisodes.value.filter(ep => {
    if (episodeFilter.value === 'finished' && ep.state !== 'finished') return false
    if (episodeFilter.value === 'failed' && ep.state !== 'failed' && ep.failed_shot_count === 0) return false
    if (episodeFilter.value === 'pending' && ep.state !== 'not_started') return false
    if (episodeFilter.value === 'in_progress' && !['in_progress', 'generating', 'ready_to_compose'].includes(ep.state)) return false
    if (!q) return true
    return String(ep.number).includes(q) || ep.title.toLowerCase().includes(q)
  })
})

const selectedEpisode = computed<ProjectEpisodeSummary | null>(() =>
  displayEpisodes.value.find(ep => ep.chapter_id === selectedChapterId.value)
  ?? displayEpisodes.value[0]
  ?? null,
)

const totalChapters = computed(() =>
  episodesData.value?.total_chapter_count ?? props.project?.production.chapter_count ?? 0,
)
const completedEpisodes = computed(() =>
  episodesData.value?.completed_episode_count ?? props.project?.production.completed_episode_count ?? 0,
)
const assetCount = computed(() =>
  episodesData.value?.asset_count ?? props.project?.production.asset_count ?? 0,
)
const overallRatio = computed(() => {
  if (!totalChapters.value) return 0
  return Math.min(100, Math.round((completedEpisodes.value / totalChapters.value) * 100))
})

const portfolioStatus = computed(() =>
  workDetail.value?.status ?? episodesData.value?.portfolio_status ?? props.project?.portfolio_status ?? null,
)
const portfolioFeatured = computed(() =>
  workDetail.value?.featured ?? episodesData.value?.portfolio_featured ?? props.project?.portfolio_featured ?? false,
)

const currentFinishedVersion = computed<FinishedVersion | null>(() => {
  if (versions.value.length) {
    return versions.value.find(v => v.id === selectedVersionId.value) ?? versions.value[0] ?? null
  }
  const latest = selectedEpisode.value?.latest_export
  if (!latest) return null
  return {
    id: latest.id,
    revision: latest.revision,
    completed_at: latest.completed_at,
    duration: latest.duration,
    width: latest.width,
    height: latest.height,
    fps: latest.fps,
  }
})

const versionSelectOptions = computed(() =>
  versions.value.map(v => ({
    value: String(v.id),
    label: `${versionName(v)} · ${runtime(v.duration)}`,
  })),
)

const publicShareUrl = computed(() => {
  if (!props.project || typeof window === 'undefined') return ''
  const appRouter = instance?.appContext.config.globalProperties.$router
  if (appRouter?.resolve) {
    return new URL(
      appRouter.resolve({ name: 'public-work', params: { projectId: props.project.id } }).href,
      window.location.href,
    ).href
  }
  return `${window.location.origin}/#/works/${props.project.id}`
})

function formatDurationText(seconds: number | null | undefined): string {
  const val = Number(seconds ?? 0)
  if (!Number.isFinite(val) || val <= 0) return ''
  const rounded = Math.round(val)
  if (rounded < 60) return tr('{p0} 秒', { p0: rounded })
  const m = Math.floor(rounded / 60)
  const s = rounded % 60
  return s ? tr('{p0} 分 {p1} 秒', { p0: m, p1: s }) : tr('{p0} 分钟', { p0: m })
}

function episodeStateLabel(ep: ProjectEpisodeSummary): string {
  if (ep.state === 'finished') {
    const dur = formatDurationText(ep.latest_export?.duration ?? ep.duration_seconds)
    return dur ? `${tr('已成片')} · ${dur}` : tr('已成片')
  }
  if (ep.state === 'generating') {
    return tr('生成中 · 视频 {p0}/{p1}', { p0: ep.ready_shot_count, p1: ep.shot_count })
  }
  if (ep.state === 'failed') {
    return tr('视频 {p0}/{p1} · {p2} 镜失败', { p0: ep.ready_shot_count, p1: ep.shot_count, p2: ep.failed_shot_count })
  }
  if (ep.state === 'ready_to_compose') {
    return tr('分镜齐备 ({p0}/{p0}) · 待合成', { p0: ep.shot_count })
  }
  if (ep.shot_count > 0) {
    return ep.ready_shot_count > 0
      ? tr('视频 {p0}/{p1}', { p0: ep.ready_shot_count, p1: ep.shot_count })
      : tr('已拆 {p0} 镜 · 待生视频', { p0: ep.shot_count })
  }
  if (ep.has_script) return tr('剧本就绪 · 待拆镜')
  if (ep.has_content) return tr('原文就绪 · 待改编')
  return tr('未开始')
}

function episodeBadgeTone(state: EpisodeProgressState): string {
  if (state === 'finished') return 'is-finished'
  if (state === 'failed') return 'is-failed'
  if (state === 'generating' || state === 'ready_to_compose') return 'is-active'
  if (state === 'in_progress') return 'is-progress'
  return 'is-empty'
}

// Scene helpers from WorkbenchBootstrap
interface ShotCardItem {
  scene: Scene
  activeVideo: Video | null
  status: 'ready' | 'active' | 'failed' | 'pending'
  posterUrl: string | null
  videoUrl: string | null
  errorReason: string
  refs: Array<{ key: string; label: string; thumb: string | null }>
  lines: string[]
}

const assetsById = computed(() => {
  const map = new Map<number, Asset>()
  for (const a of currentBootstrap.value?.assets ?? []) map.set(a.id, a)
  return map
})

const shotCards = computed<ShotCardItem[]>(() => {
  const boot = currentBootstrap.value
  if (!boot) return []
  return boot.scenes.map((scene, index) => {
    const vids = boot.videos[scene.id] ?? []
    const meta = (scene.metadata ?? {}) as Record<string, unknown>
    const wb = (meta.workbench ?? {}) as Record<string, unknown>
    const pinnedId = Number(meta.current_video_id ?? wb.activeVideoId ?? 0) || 0

    const readyVideo = vids.find(v => v.status === TaskStatusEnum.COMPLETED && v.url && (!pinnedId || v.id === pinnedId))
      ?? vids.find(v => v.status === TaskStatusEnum.COMPLETED && v.url)
      ?? null
    const generatingVideo = vids.find(v => [TaskStatusEnum.PENDING, TaskStatusEnum.PROCESSING, TaskStatusEnum.QUEUED].includes(v.status)) ?? null
    const latestVideo = vids[0] ?? null

    const status: ShotCardItem['status'] = generatingVideo
      ? 'active'
      : readyVideo
        ? 'ready'
        : latestVideo?.status === TaskStatusEnum.FAILED
          ? 'failed'
          : 'pending'

    const vMeta = (readyVideo?.metadata ?? {}) as Record<string, unknown>
    const rawPoster = (typeof vMeta.poster_thumbnail_url === 'string' && vMeta.poster_thumbnail_url)
      || (typeof vMeta.poster_url === 'string' && vMeta.poster_url)
      || null

    const refs: ShotCardItem['refs'] = []
    const refMedia = Array.isArray(meta.video_reference_media) ? meta.video_reference_media : []
    for (let i = 0; i < Math.min(refMedia.length, 4); i++) {
      const item = refMedia[i] as Record<string, unknown>
      if (item && typeof item.url === 'string') {
        refs.push({
          key: `ref-${i}`,
          label: typeof item.role === 'string' && item.role === 'first_frame' ? tr('首帧') : `${tr('图')}${i + 1}`,
          thumb: item.type === 'image' ? mediaUrl(item.url) : null,
        })
      }
    }
    const linkedAssets = scene.assets?.length
      ? scene.assets
      : (scene.asset_ids ?? []).map(aid => assetsById.value.get(aid)).filter((a): a is Asset => Boolean(a))
    for (const asset of linkedAssets.slice(0, Math.max(0, 6 - refs.length))) {
      const thumb = asset.main_image_thumbnail || asset.main_image_preview || asset.main_image || null
      refs.push({
        key: `asset-${asset.id}`,
        label: asset.canonical_name,
        thumb: thumb ? mediaUrl(thumb) : null,
      })
    }

    const rawText = (scene.description || scene.prompt || '').trim().replace(/@\{([^{}]+)\}/g, '$1')
    const lines = rawText
      ? rawText.split(/\n+/).map(l => l.trim()).filter(Boolean).slice(0, 3)
      : [tr('分镜 {p0}', { p0: scene.sequence || index + 1 })]

    const errorReason = status === 'failed' ? extractVideoErrorText(latestVideo?.metadata, '') : ''

    return {
      scene,
      activeVideo: readyVideo,
      status,
      posterUrl: rawPoster ? mediaUrl(rawPoster) : null,
      videoUrl: readyVideo?.url ? mediaUrl(readyVideo.url) : null,
      errorReason,
      refs,
      lines,
    }
  })
})

function clearFinishedPlayback() {
  finishedPlayerRef.value?.pause()
  finishedStreamUrl.value = ''
  playingFinished.value = false
  playerError.value = ''
}

async function loadEpisodeWorkspace(novelId: number, chapterId: number, preferredVersionId?: number | null) {
  if (chapterId <= 0) return
  playingSceneId.value = null
  clearFinishedPlayback()

  const cacheKey = `${novelId}:${chapterId}`
  const cachedBoot = bootstrapCache.get(cacheKey)
  if (cachedBoot) {
    currentBootstrap.value = cachedBoot
  } else {
    currentBootstrap.value = null
  }

  const cachedVers = versionsCache.get(chapterId)
  if (cachedVers) {
    versions.value = cachedVers
    selectedVersionId.value = (preferredVersionId && cachedVers.some(v => v.id === preferredVersionId))
      ? preferredVersionId
      : (cachedVers[0]?.id ?? 0)
  } else {
    const latest = selectedEpisode.value?.latest_export
    versions.value = latest
      ? [{ id: latest.id, revision: latest.revision, completed_at: latest.completed_at, duration: latest.duration, width: latest.width, height: latest.height, fps: latest.fps }]
      : []
    selectedVersionId.value = preferredVersionId || latest?.id || 0
  }

  bootstrapAbort?.abort()
  const controller = new AbortController()
  bootstrapAbort = controller
  loadingBootstrap.value = !cachedBoot

  const bootPromise = api.workbenchBootstrap(novelId, chapterId, controller.signal)
    .then(res => {
      if (controller.signal.aborted) return
      bootstrapCache.set(cacheKey, res.data)
      if (props.project?.id === novelId && selectedChapterId.value === chapterId) {
        currentBootstrap.value = res.data
      }
    })
    .catch(() => undefined)

  const verPromise = finishedApi.versions(chapterId)
    .then(res => {
      if (controller.signal.aborted) return
      versionsCache.set(chapterId, res.data)
      if (props.project?.id === novelId && selectedChapterId.value === chapterId) {
        versions.value = res.data
        if (res.data.length && !res.data.some(v => v.id === selectedVersionId.value)) {
          selectedVersionId.value = (preferredVersionId && res.data.some(v => v.id === preferredVersionId))
            ? preferredVersionId
            : res.data[0]!.id
        }
      }
    })
    .catch(() => undefined)

  await Promise.all([bootPromise, verPromise])
  if (!controller.signal.aborted) loadingBootstrap.value = false
}

async function loadWorkDetailIfAvailable(novelId: number, hasFinished: boolean) {
  if (!hasFinished) {
    workDetail.value = null
    return
  }
  try {
    const res = await workApi.detail(novelId, false)
    if (props.project?.id === novelId) {
      workDetail.value = res.data
      featuredOrder.value = res.data.featured_order
    }
  } catch {
    if (props.project?.id === novelId) workDetail.value = null
  }
}

async function hydrateProject(project: ProjectOverviewItem) {
  episodeSearch.value = ''
  episodeFilter.value = 'all'
  publishPanelOpen.value = false
  playingSceneId.value = null
  clearFinishedPlayback()
  activeTab.value = props.initialTab

  const cached = overviewCache.get(project.id)
  if (cached) {
    episodesData.value = cached
    const targetEp = (props.initialChapterId && cached.episodes.find(e => e.chapter_id === props.initialChapterId))
      || (props.initialTab === 'finished' && cached.episodes.find(e => e.state === 'finished'))
      || cached.episodes[0]
    selectedChapterId.value = targetEp?.chapter_id ?? 0
    if (selectedChapterId.value > 0) {
      void loadEpisodeWorkspace(project.id, selectedChapterId.value, props.initialVersionId)
    }
  } else {
    episodesData.value = null
    selectedChapterId.value = 0
    currentBootstrap.value = null
  }

  overviewAbort?.abort()
  const controller = new AbortController()
  overviewAbort = controller
  try {
    const res = await api.projectEpisodes(project.id, controller.signal)
    if (controller.signal.aborted || props.project?.id !== project.id) return
    overviewCache.set(project.id, res.data)
    episodesData.value = res.data

    const currentValid = res.data.episodes.some(e => e.chapter_id === selectedChapterId.value)
    if (!currentValid) {
      const targetEp = (props.initialChapterId && res.data.episodes.find(e => e.chapter_id === props.initialChapterId))
        || (props.initialTab === 'finished' && res.data.episodes.find(e => e.state === 'finished'))
        || res.data.episodes[0]
      selectedChapterId.value = targetEp?.chapter_id ?? 0
      if (selectedChapterId.value > 0) {
        void loadEpisodeWorkspace(project.id, selectedChapterId.value, props.initialVersionId)
      }
    }
    void loadWorkDetailIfAvailable(project.id, res.data.completed_episode_count > 0)
  } catch {
    // Keep optimistic shell rendered cleanly if offline
  }
}

function selectEpisode(ep: ProjectEpisodeSummary) {
  if (ep.chapter_id <= 0 || !props.project) return
  if (selectedChapterId.value === ep.chapter_id) return
  selectedChapterId.value = ep.chapter_id
  if (activeTab.value === 'finished' && !ep.latest_export && ep.shot_count > 0) {
    activeTab.value = 'shots'
  }
  void loadEpisodeWorkspace(props.project.id, ep.chapter_id)
}

async function playFinishedVideo() {
  const ver = currentFinishedVersion.value
  if (!ver) return
  playerError.value = ''
  playingFinished.value = true
  finishedStreamUrl.value = finishedApi.videoUrl(ver.id, false, auth.token)
  await nextTick()
  await finishedPlayerRef.value?.play().catch(() => undefined)
}

function onVersionChange(val: string) {
  clearFinishedPlayback()
  selectedVersionId.value = Number(val)
}

async function downloadFinishedVideo() {
  const ver = currentFinishedVersion.value
  if (!ver || downloadingFinished.value) return
  downloadingFinished.value = true
  playerError.value = ''
  try {
    await downloadFile(
      finishedApi.videoUrl(ver.id, true),
      `${props.project?.name || 'episode'}-EP${selectedEpisode.value?.number ?? 1}-${versionName(ver)}.mp4`,
      authHeaders(),
    )
  } catch (err) {
    playerError.value = err instanceof Error ? err.message : tr('作品下载失败')
  } finally {
    downloadingFinished.value = false
  }
}

async function removeFinishedVersion() {
  const ver = currentFinishedVersion.value
  const ep = selectedEpisode.value
  if (!ver || !ep || !props.project || removingFinished.value || !props.editable) return
  const isPublished = workDetail.value?.episodes.some(item => item.chapter_id === ep.chapter_id && item.published_id === ver.id) ?? false
  if (!await confirmVideoDeletion(versionName(ver), isPublished)) return
  removingFinished.value = true
  try {
    await exportApi.remove(ver.id)
    versionsCache.delete(ep.chapter_id)
    overviewCache.delete(props.project.id)
    clearFinishedPlayback()
    await hydrateProject(props.project)
    emit('portfolioUpdated')
    notice.success(tr('视频已删除'))
  } catch (err) {
    playerError.value = err instanceof Error ? err.message : tr('视频删除失败')
  } finally {
    removingFinished.value = false
  }
}

async function runPortfolioAction(action: WorkAction, featured = false) {
  const detail = workDetail.value
  if (!detail || !props.project || savingPublish.value) return
  if (action === 'withdraw') {
    const ok = await appConfirm({
      title: tr('下架公开作品'),
      message: tr('下架后首页优秀作品与公开链接将不再展示该剧集，确认继续吗？'),
      confirmLabel: tr('下架'),
      tone: 'danger',
    })
    if (!ok) return
  }
  savingPublish.value = true
  try {
    const exportIds = detail.episodes.map(e => e.published_id ?? e.version.id)
    const res = await workApi.action(props.project.id, {
      action,
      revision: detail.revision,
      export_ids: exportIds,
      ...(action === 'recommend' ? { featured, featured_order: featured ? featuredOrder.value : 0 } : {}),
    })
    workDetail.value = res.data
    featuredOrder.value = res.data.featured_order
    overviewCache.delete(props.project.id)
    emit('portfolioUpdated')
    notice.success(
      action === 'submit'
        ? tr('已提交公开审核')
        : action === 'withdraw'
          ? tr('已取消公开展示')
          : tr('公开展示状态已更新'),
    )
  } catch (err) {
    notice.error(err instanceof Error ? err.message : tr('操作失败'))
  } finally {
    savingPublish.value = false
  }
}

async function copyPublicLink() {
  if (!publicShareUrl.value) return
  try {
    await navigator.clipboard.writeText(publicShareUrl.value)
    copiedShare.value = true
    window.setTimeout(() => { copiedShare.value = false }, 1800)
    notice.success(tr('公开播放链接已复制'))
  } catch {
    notice.error(tr('复制失败，请手动复制地址'))
  }
}

async function addNewEpisode() {
  if (!props.project || !props.editable || creatingEpisode.value) return
  creatingEpisode.value = true
  try {
    const nextNum = Math.max(0, ...displayEpisodes.value.map(e => e.number)) + 1
    const created = await api.createChapter({
      novel_id: props.project.id,
      number: nextNum,
      name: tr('第 {p0} 集', { p0: nextNum }),
      content: '',
    })
    overviewCache.delete(props.project.id)
    await hydrateProject(props.project)
    selectedChapterId.value = created.data.id
    void loadEpisodeWorkspace(props.project.id, created.data.id)
    emit('portfolioUpdated')
    notice.success(tr('已添加第 {p0} 集', { p0: nextNum }))
  } catch (err) {
    notice.error(err instanceof Error ? err.message : tr('创建章节失败'))
  } finally {
    creatingEpisode.value = false
  }
}

function editorRouteFor(target: 'continue' | 'assets' | 'script' | 'storyboard' | 'canvas' | 'video', sceneId?: number) {
  const project = props.project
  if (!project) return '/projects'
  const cid = selectedEpisode.value && selectedEpisode.value.chapter_id > 0
    ? String(selectedEpisode.value.chapter_id)
    : undefined
  const query: Record<string, string> = {}
  if (cid) query.chapter = cid
  if (sceneId) query.scene = String(sceneId)

  if (project.workflow_kind === 'remake' && target === 'continue' && (project.remake?.analyzed_count ?? 0) < (project.remake?.source_count ?? 1)) {
    return { name: 'remake-progress', params: { projectId: project.id } }
  }
  if (target === 'assets') return { name: 'short-drama-manual', params: { projectId: project.id }, query }
  if (target === 'script') return { name: 'short-drama-agent', params: { projectId: project.id }, query }
  if (target === 'storyboard') return { name: 'short-drama-storyboard', params: { projectId: project.id }, query }
  if (target === 'canvas') return { name: 'short-drama-storyboard', params: { projectId: project.id }, query: { ...query, view: 'workflow' } }
  if (target === 'video') return { name: 'short-drama-video', params: { projectId: project.id }, query }

  // Smart 'continue' route based on selected episode's current stage
  const ep = selectedEpisode.value
  if (ep && ep.chapter_id > 0) {
    if (ep.state === 'ready_to_compose' || ep.state === 'finished') {
      return { name: 'short-drama-video', params: { projectId: project.id }, query }
    }
    if (ep.shot_count > 0) {
      return { name: 'short-drama-storyboard', params: { projectId: project.id }, query }
    }
    if (projectSource(project) === 'series') {
      return { name: 'short-drama-agent', params: { projectId: project.id }, query }
    }
  }
  return projectEntryRoute(project)
}

function onWindowKeydown(event: KeyboardEvent) {
  if (event.key === 'Escape' && props.open) {
    event.stopPropagation()
    emit('close')
  }
}

watch(() => auth.activeTeamId, () => {
  overviewCache.clear()
  bootstrapCache.clear()
  versionsCache.clear()
})

watch(
  () => [props.open, props.project?.id, props.initialTab, props.initialChapterId] as const,
  ([isOpen, projectId]) => {
    updateAnchorBounds()
    if (isOpen && props.project && projectId) {
      void hydrateProject(props.project)
    } else if (!isOpen) {
      playingSceneId.value = null
      clearFinishedPlayback()
    }
  },
  { immediate: true },
)

onMounted(() => {
  updateAnchorBounds()
  window.addEventListener('resize', updateAnchorBounds)
  window.addEventListener('keydown', onWindowKeydown)
  if (typeof ResizeObserver !== 'undefined' && props.anchorEl) {
    resizeObserver = new ResizeObserver(() => updateAnchorBounds())
    resizeObserver.observe(props.anchorEl)
  }
})

onBeforeUnmount(() => {
  overviewAbort?.abort()
  bootstrapAbort?.abort()
  clearFinishedPlayback()
  resizeObserver?.disconnect()
  window.removeEventListener('resize', updateAnchorBounds)
  window.removeEventListener('keydown', onWindowKeydown)
})
</script>

<template>
  <div
    class="project-drawer-layer"
    :class="{ 'is-open': open && project }"
    :style="{
      '--drawer-left': `${shellOffset.left}px`,
      '--drawer-top': `${shellOffset.top}px`,
    }"
    :aria-hidden="!open || !project"
    data-test="project-episodes-drawer-layer"
  >
    <div
      class="project-drawer-backdrop"
      data-test="project-drawer-backdrop"
      @click="emit('close')"
    />

    <section
      class="project-episodes-drawer"
      role="dialog"
      aria-modal="false"
      :aria-label="project ? tr('项目分集详情：{p0}', { p0: project.name }) : tr('项目分集详情')"
      data-test="project-episodes-drawer"
    >
      <template v-if="project">
        <!-- Top Project Overview Bar (Zero-Loading Instant Render) -->
        <header class="drawer-project-bar">
          <div class="drawer-project-bar__left">
            <button
              type="button"
              class="drawer-collapse-btn"
              :title="tr('收起项目详情（Esc）')"
              :aria-label="tr('收起项目详情')"
              data-test="drawer-collapse-btn"
              @click="emit('close')"
            >
              <PanelRightClose :size="16" />
              <span>{{ tr('收起') }}</span>
            </button>

            <h2 class="drawer-project-title" :title="project.name">{{ project.name }}</h2>

            <span
              class="drawer-status-pill"
              :class="completedEpisodes > 0 ? 'is-ready' : project.production.state === 'in_progress' ? 'is-active' : 'is-idle'"
            >
              <i aria-hidden="true" />
              {{ completedEpisodes > 0 ? tr('已有成片') : project.production.state === 'in_progress' ? tr('制作中') : tr('待开始') }}
            </span>

            <span
              v-if="portfolioStatus === 'public'"
              class="drawer-portfolio-badge is-public"
            >
              <Globe :size="11" />{{ portfolioFeatured ? tr('首页推荐') : tr('已公开') }}
            </span>
            <span
              v-else-if="portfolioStatus === 'pending'"
              class="drawer-portfolio-badge is-pending"
            >
              <Shield :size="11" />{{ tr('待审核') }}
            </span>

            <div class="drawer-overall-progress" :title="tr('已合成成片集数 / 总章节数')">
              <span class="drawer-overall-progress__track" aria-hidden="true">
                <i :style="{ width: `${overallRatio}%` }" />
              </span>
              <span class="drawer-overall-progress__text">
                {{ tr('{p0}/{p1} 集成片', { p0: completedEpisodes, p1: totalChapters }) }}
              </span>
            </div>

            <span v-if="showBilling && costState === 'ready'" class="drawer-cost-chip">
              <Coins :size="12" />{{ money(cost ?? 0) }}
            </span>
          </div>

          <div class="drawer-project-bar__actions">
            <RouterLink :to="editorRouteFor('assets')" class="drawer-nav-chip">
              <Users :size="14" />
              <span>{{ tr('设定') }}</span>
              <em v-if="assetCount">{{ assetCount }}</em>
            </RouterLink>

            <RouterLink :to="editorRouteFor('canvas')" class="drawer-nav-chip">
              <Layers :size="14" />
              <span>{{ tr('精修画布') }}</span>
            </RouterLink>

            <AppButton
              v-if="completedEpisodes > 0 || workDetail"
              variant="secondary"
              size="sm"
              type="button"
              data-test="drawer-publish-toggle"
              @click="publishPanelOpen = !publishPanelOpen"
            >
              <Share2 :size="14" />{{ tr('公开与分享') }}
            </AppButton>

            <RouterLink :to="editorRouteFor('continue')" class="drawer-primary-cta" data-test="drawer-continue-btn">
              <Play :size="13" />
              <span>{{ tr('继续制作') }}</span>
            </RouterLink>
          </div>
        </header>

        <!-- Collapsible Portfolio Publish / Admin Review Bar (Replaces standalone 作品库 page) -->
        <div v-if="publishPanelOpen && workDetail" class="drawer-publish-bar" data-test="drawer-publish-bar">
          <div class="drawer-publish-bar__info">
            <strong>{{ tr('作品展示状态：') }}{{ workStatus(workDetail.status) }}</strong>
            <span v-if="workDetail.status === 'public'" class="drawer-publish-bar__url">{{ publicShareUrl }}</span>
            <span v-else>{{ tr('公开后将展示在首页「优秀作品」，并生成免登录外部播放链接。') }}</span>
          </div>
          <div class="drawer-publish-bar__actions">
            <AppButton
              v-if="workDetail.status === 'public'"
              variant="secondary"
              size="sm"
              type="button"
              @click="copyPublicLink"
            >
              <Check v-if="copiedShare" :size="14" />
              <Copy v-else :size="14" />
              {{ copiedShare ? tr('已复制') : tr('复制公开链接') }}
            </AppButton>

            <AppButton
              v-if="workDetail.can_edit && !workDetail.can_manage && workDetail.status !== 'pending' && workDetail.status !== 'public'"
              variant="primary"
              size="sm"
              type="button"
              :loading="savingPublish"
              @click="runPortfolioAction('submit')"
            >
              {{ tr('提交公开审核') }}
            </AppButton>

            <AppButton
              v-if="workDetail.can_manage && workDetail.status === 'pending'"
              variant="primary"
              size="sm"
              type="button"
              :loading="savingPublish"
              @click="runPortfolioAction('approve')"
            >
              <Shield :size="14" />{{ tr('审核通过并公开') }}
            </AppButton>

            <AppButton
              v-else-if="workDetail.can_manage && workDetail.status !== 'public'"
              variant="primary"
              size="sm"
              type="button"
              :loading="savingPublish"
              @click="runPortfolioAction('publish')"
            >
              <Globe :size="14" />{{ tr('立即公开作品') }}
            </AppButton>

            <template v-if="canManagePortfolio && workDetail.status === 'public'">
              <AppButton
                variant="secondary"
                size="sm"
                type="button"
                :loading="savingPublish"
                @click="runPortfolioAction('recommend', !workDetail.featured)"
              >
                <Star :size="14" />{{ workDetail.featured ? tr('取消首页推荐') : tr('设为首页推荐') }}
              </AppButton>
            </template>

            <AppButton
              v-if="(workDetail.can_edit || workDetail.can_manage) && (workDetail.status === 'public' || workDetail.status === 'pending')"
              variant="ghost"
              size="sm"
              type="button"
              :loading="savingPublish"
              @click="runPortfolioAction('withdraw')"
            >
              {{ tr('下架') }}
            </AppButton>

            <button type="button" class="drawer-icon-close" :aria-label="tr('关闭公开面板')" @click="publishPanelOpen = false">
              <X :size="15" />
            </button>
          </div>
        </div>

        <!-- Main Two-Column Episode Workspace (图一 Layout) -->
        <div class="drawer-workspace">
          <!-- Left Column: Episode Progress List -->
          <aside class="drawer-episodes-col" :aria-label="tr('分集进度列表')">
            <div class="drawer-episodes-col__tools">
              <label class="drawer-ep-search">
                <Search :size="13" />
                <input
                  v-model="episodeSearch"
                  type="search"
                  :placeholder="tr('集号或标题…')"
                  :aria-label="tr('搜索分集')"
                />
              </label>
              <div class="drawer-ep-filters" role="group" :aria-label="tr('分集状态筛选')">
                <button type="button" :class="{ 'is-active': episodeFilter === 'all' }" @click="episodeFilter = 'all'">
                  {{ tr('全部') }} <em>{{ episodeCounts.all }}</em>
                </button>
                <button type="button" :class="{ 'is-active': episodeFilter === 'finished' }" @click="episodeFilter = 'finished'">
                  {{ tr('已成片') }} <em>{{ episodeCounts.finished }}</em>
                </button>
                <button type="button" :class="{ 'is-active': episodeFilter === 'in_progress' }" @click="episodeFilter = 'in_progress'">
                  {{ tr('制作中') }} <em>{{ episodeCounts.in_progress }}</em>
                </button>
                <button v-if="episodeCounts.failed > 0" type="button" class="is-danger" :class="{ 'is-active': episodeFilter === 'failed' }" @click="episodeFilter = 'failed'">
                  {{ tr('待处理') }} <em>{{ episodeCounts.failed }}</em>
                </button>
              </div>
            </div>

            <div class="drawer-ep-list">
              <button
                v-for="ep in filteredEpisodes"
                :key="ep.chapter_id"
                type="button"
                class="drawer-ep-item"
                :class="[
                  episodeBadgeTone(ep.state),
                  { 'is-selected': selectedEpisode?.chapter_id === ep.chapter_id },
                ]"
                data-test="drawer-episode-item"
                @click="selectEpisode(ep)"
              >
                <span class="drawer-ep-item__num">{{ String(ep.number).padStart(2, '0') }}</span>
                <div class="drawer-ep-item__body">
                  <strong class="drawer-ep-item__title" :title="ep.title">{{ ep.title }}</strong>
                  <div class="drawer-ep-item__meta">
                    <span class="drawer-ep-item__state">{{ episodeStateLabel(ep) }}</span>
                    <span v-if="ep.segments.length" class="drawer-ep-segments" aria-hidden="true">
                      <i
                        v-for="(seg, sIdx) in ep.segments.slice(0, 14)"
                        :key="sIdx"
                        :class="`is-${seg}`"
                      />
                    </span>
                  </div>
                </div>
              </button>

              <p v-if="!filteredEpisodes.length" class="drawer-ep-empty">
                {{ displayEpisodes.length ? tr('没有匹配的分集') : tr('尚未创建章节') }}
              </p>

              <button
                v-if="editable && projectSource(project) === 'series'"
                type="button"
                class="drawer-ep-add"
                :disabled="creatingEpisode"
                data-test="drawer-add-episode"
                @click="addNewEpisode"
              >
                <Plus :size="14" />
                <span>{{ tr('添加第 {p0} 集', { p0: displayEpisodes.length + 1 }) }}</span>
              </button>
            </div>
          </aside>

          <!-- Right Main Pane: Selected Episode Shots / Finished Video / Screenplay -->
          <div class="drawer-episode-detail">
            <template v-if="selectedEpisode">
              <header class="drawer-ep-header">
                <div class="drawer-ep-header__info">
                  <span class="drawer-ep-header__kicker">
                    {{ tr('第 {p0} 集', { p0: selectedEpisode.number }) }} · {{ episodeStateLabel(selectedEpisode) }}
                  </span>
                  <h3>{{ selectedEpisode.title }}</h3>
                  <div v-if="selectedEpisode.shot_count > 0" class="drawer-ep-header__stats">
                    <span>{{ tr('{p0} 镜', { p0: selectedEpisode.shot_count }) }}</span>
                    <span v-if="selectedEpisode.duration_seconds">{{ formatDurationText(selectedEpisode.duration_seconds) }}</span>
                    <span>{{ tr('视频 {p0}/{p1}', { p0: selectedEpisode.ready_shot_count, p1: selectedEpisode.shot_count }) }}</span>
                    <span v-if="selectedEpisode.segments.length" class="drawer-ep-segments is-wide" aria-hidden="true">
                      <i
                        v-for="(seg, idx) in selectedEpisode.segments"
                        :key="idx"
                        :class="`is-${seg}`"
                      />
                    </span>
                  </div>
                </div>

                <div class="drawer-ep-header__controls">
                  <div class="drawer-mode-tabs" role="tablist" :aria-label="tr('本集内容视图')">
                    <button
                      type="button"
                      role="tab"
                      :aria-selected="activeTab === 'script'"
                      :class="{ 'is-active': activeTab === 'script' }"
                      data-test="drawer-tab-script"
                      @click="activeTab = 'script'"
                    >
                      <BookOpen :size="13" />{{ tr('剧本') }}
                    </button>
                    <button
                      type="button"
                      role="tab"
                      :aria-selected="activeTab === 'shots'"
                      :class="{ 'is-active': activeTab === 'shots' }"
                      data-test="drawer-tab-shots"
                      @click="activeTab = 'shots'"
                    >
                      <Clapperboard :size="13" />{{ tr('分镜') }}
                      <em v-if="selectedEpisode.shot_count">{{ selectedEpisode.shot_count }}</em>
                    </button>
                    <button
                      type="button"
                      role="tab"
                      :aria-selected="activeTab === 'finished'"
                      :class="{ 'is-active': activeTab === 'finished', 'has-finished': Boolean(selectedEpisode.latest_export || versions.length) }"
                      data-test="drawer-tab-finished"
                      @click="activeTab = 'finished'"
                    >
                      <Film :size="13" />{{ tr('成片') }}
                      <i v-if="selectedEpisode.latest_export || versions.length" class="ready-dot" aria-hidden="true" />
                    </button>
                  </div>

                  <RouterLink :to="editorRouteFor('storyboard')" class="drawer-open-canvas-btn">
                    <span>{{ tr('进入本集故事板') }}</span>
                    <ArrowUpRight :size="13" />
                  </RouterLink>
                </div>
              </header>

              <!-- TAB 1: Shot Cards Grid (图一 Style) -->
              <div v-if="activeTab === 'shots'" class="drawer-pane-body">
                <div v-if="shotCards.length" class="drawer-shots-grid">
                  <article
                    v-for="item in shotCards"
                    :key="item.scene.id"
                    class="drawer-shot-card"
                    :class="[`is-${item.status}`, { 'has-media': Boolean(item.posterUrl || item.videoUrl) }]"
                    data-test="drawer-shot-card"
                  >
                    <div
                      v-if="item.posterUrl || item.videoUrl"
                      class="drawer-shot-card__media"
                      @click="item.videoUrl ? (playingSceneId = playingSceneId === item.scene.id ? null : item.scene.id) : undefined"
                    >
                      <video
                        v-if="playingSceneId === item.scene.id && item.videoUrl"
                        :src="item.videoUrl"
                        controls
                        autoplay
                        playsinline
                        class="drawer-shot-card__video"
                        @click.stop
                      />
                      <template v-else>
                        <img
                          v-if="item.posterUrl"
                          :src="item.posterUrl"
                          alt=""
                          loading="lazy"
                          class="drawer-shot-card__img"
                        />
                        <div v-else class="drawer-shot-card__placeholder">
                          <Clapperboard :size="20" />
                        </div>
                        <span v-if="item.scene.duration" class="drawer-shot-card__dur">
                          {{ item.scene.duration }}s
                        </span>
                        <span v-if="item.videoUrl" class="drawer-shot-card__play" :aria-label="tr('播放分镜视频')">
                          <Play :size="13" />
                        </span>
                      </template>
                    </div>

                    <div class="drawer-shot-card__content">
                      <div class="drawer-shot-card__head">
                        <div class="drawer-shot-card__meta">
                          <span class="drawer-shot-card__seq">{{ tr('镜头 {p0}', { p0: item.scene.sequence }) }}</span>
                          <span v-if="!(item.posterUrl || item.videoUrl) && item.scene.duration" class="drawer-shot-card__info-pill">
                            {{ item.scene.duration }}s
                          </span>
                        </div>
                        <span class="drawer-shot-card__badge" :class="`is-${item.status}`">
                          {{
                            item.status === 'ready'
                              ? tr('✓ 视频已生成')
                              : item.status === 'active'
                                ? tr('生成中…')
                                : item.status === 'failed'
                                  ? tr('生成失败')
                                  : tr('待生成视频')
                          }}
                        </span>
                      </div>

                      <p v-if="item.errorReason" class="drawer-shot-card__error" :title="item.errorReason">
                        {{ item.errorReason }}
                      </p>

                      <div v-if="item.refs.length" class="drawer-shot-card__refs">
                        <span
                          v-for="refItem in item.refs"
                          :key="refItem.key"
                          class="drawer-ref-chip"
                          :title="refItem.label"
                        >
                          <img v-if="refItem.thumb" :src="refItem.thumb" alt="" />
                          <em>{{ refItem.label }}</em>
                        </span>
                      </div>

                      <div class="drawer-shot-card__lines">
                        <p v-for="(line, lIdx) in item.lines" :key="lIdx">{{ line }}</p>
                      </div>

                      <footer class="drawer-shot-card__foot">
                        <RouterLink
                          :to="editorRouteFor('storyboard', item.scene.id)"
                          class="drawer-shot-link"
                        >
                          {{ item.status === 'ready' ? tr('微调 / 重新生成') : tr('去生成视频') }}
                          <ArrowUpRight :size="12" />
                        </RouterLink>
                      </footer>
                    </div>
                  </article>
                </div>

                <div v-else-if="loadingBootstrap && selectedEpisode.shot_count > 0" class="drawer-shots-skeleton">
                  <div v-for="n in Math.min(selectedEpisode.shot_count, 4)" :key="n" class="drawer-shot-skeleton-card" />
                </div>

                <div v-else class="drawer-empty-box">
                  <Clapperboard :size="28" />
                  <h4>{{ selectedEpisode.has_script ? tr('本集剧本已就绪，尚未拆解分镜') : tr('本集尚未生成分镜') }}</h4>
                  <p>{{ tr('进入故事板或剧本页即可一键提取角色设定与导演分镜。') }}</p>
                  <RouterLink :to="editorRouteFor(selectedEpisode.has_script ? 'storyboard' : 'script')" class="drawer-primary-cta">
                    <Play :size="13" />
                    <span>{{ selectedEpisode.has_script ? tr('前往拆解分镜') : tr('前往编写剧本') }}</span>
                  </RouterLink>
                </div>
              </div>

              <!-- TAB 2: Embedded Finished Video Player & Version Manager (原作品库核心能力) -->
              <div v-else-if="activeTab === 'finished'" class="drawer-pane-body">
                <div v-if="currentFinishedVersion" class="drawer-finished-stage" data-test="drawer-finished-player">
                  <div class="drawer-finished-toolbar">
                    <div class="drawer-finished-meta">
                      <strong>{{ selectedEpisode.title }}</strong>
                      <span>
                        {{ versionName(currentFinishedVersion) }}
                        <template v-if="currentFinishedVersion.width && currentFinishedVersion.height">
                          · {{ currentFinishedVersion.width }}×{{ currentFinishedVersion.height }}
                        </template>
                        <template v-if="currentFinishedVersion.duration">
                          · {{ runtime(currentFinishedVersion.duration) }}
                        </template>
                      </span>
                    </div>

                    <div class="drawer-finished-actions">
                      <AppSelect
                        v-if="versions.length > 1"
                        :model-value="String(currentFinishedVersion.id)"
                        :options="versionSelectOptions"
                        :ariaLabel="tr('成片版本')"
                        density="compact"
                        @update:model-value="onVersionChange"
                      />
                      <AppButton
                        variant="secondary"
                        size="sm"
                        type="button"
                        :loading="downloadingFinished"
                        @click="downloadFinishedVideo"
                      >
                        <Download :size="14" />{{ tr('下载 MP4') }}
                      </AppButton>
                      <AppButton
                        v-if="editable"
                        variant="ghost"
                        size="sm"
                        type="button"
                        :loading="removingFinished"
                        @click="removeFinishedVersion"
                      >
                        <Trash2 :size="14" />{{ tr('删除版本') }}
                      </AppButton>
                      <RouterLink :to="editorRouteFor('video')" class="drawer-nav-chip">
                        <span>{{ tr('进入时间线剪辑') }}</span>
                        <ArrowUpRight :size="12" />
                      </RouterLink>
                    </div>
                  </div>

                  <p v-if="playerError" class="drawer-player-error" role="alert">
                    <AlertCircle :size="14" />{{ playerError }}
                  </p>

                  <div class="drawer-video-box">
                    <video
                      v-if="finishedStreamUrl"
                      ref="finishedPlayerRef"
                      :src="finishedStreamUrl"
                      controls
                      playsinline
                      class="drawer-video-el"
                      @error="playerError = tr('作品播放失败'); finishedStreamUrl = ''"
                    />
                    <button
                      v-else
                      type="button"
                      class="drawer-video-poster"
                      :disabled="playingFinished"
                      data-test="drawer-play-finished"
                      @click="playFinishedVideo"
                    >
                      <FinishedCover
                        :version-id="currentFinishedVersion.id"
                      />
                      <span class="drawer-video-poster__play">
                        <Play :size="24" />
                        <em>{{ tr('播放本集成片') }}</em>
                      </span>
                    </button>
                  </div>
                </div>

                <div v-else class="drawer-empty-box">
                  <Film :size="28" />
                  <h4>{{ tr('本集尚未合成导出成片') }}</h4>
                  <p>
                    {{
                      selectedEpisode.ready_shot_count > 0
                        ? tr('本集已生成 {p0}/{p1} 个分镜视频，前往时间线剪辑器即可添加双色字幕与配乐并导出成片。', {
                            p0: selectedEpisode.ready_shot_count,
                            p1: selectedEpisode.shot_count,
                          })
                        : tr('完成本集分镜视频生成后，可在时间线剪辑器一键合成整集高清成片。')
                    }}
                  </p>
                  <RouterLink :to="editorRouteFor(selectedEpisode.ready_shot_count > 0 ? 'video' : 'storyboard')" class="drawer-primary-cta">
                    <Play :size="13" />
                    <span>{{ selectedEpisode.ready_shot_count > 0 ? tr('去剪辑合成成片') : tr('去制作分镜视频') }}</span>
                  </RouterLink>
                </div>
              </div>

              <!-- TAB 3: Quick Screenplay / Chapter Text Reader -->
              <div v-else class="drawer-pane-body">
                <div v-if="currentBootstrap?.chapter?.screenplay || currentBootstrap?.chapter?.content" class="drawer-script-box">
                  <div class="drawer-script-box__head">
                    <span>{{ currentBootstrap.chapter.screenplay ? tr('导演改编剧本') : tr('章节原文') }}</span>
                    <RouterLink :to="editorRouteFor('script')" class="drawer-shot-link">
                      {{ tr('编辑本集剧本') }}<ArrowUpRight :size="12" />
                    </RouterLink>
                  </div>
                  <pre class="drawer-script-box__pre">{{ currentBootstrap.chapter.screenplay || currentBootstrap.chapter.content }}</pre>
                </div>
                <div v-else class="drawer-empty-box">
                  <BookOpen :size="28" />
                  <h4>{{ tr('本集暂无剧本文本') }}</h4>
                  <RouterLink :to="editorRouteFor('script')" class="drawer-primary-cta">
                    <Play :size="13" /><span>{{ tr('编写本集剧本') }}</span>
                  </RouterLink>
                </div>
              </div>
            </template>
          </div>
        </div>
      </template>
    </section>
  </div>
</template>

<style scoped>
.project-drawer-layer {
  position: relative;
  flex: 0 0 0px;
  width: 0px;
  min-width: 0;
  height: 100%;
  overflow: hidden;
  opacity: 0;
  pointer-events: none;
  border-left: 0 solid var(--app-border);
  background: var(--app-surface);
  transition:
    flex-basis 0.3s cubic-bezier(0.22, 1, 0.36, 1),
    width 0.3s cubic-bezier(0.22, 1, 0.36, 1),
    opacity 0.22s ease;
  will-change: flex-basis, width, opacity;
}

.project-drawer-layer.is-open {
  flex-basis: clamp(540px, 58%, 1040px);
  width: clamp(540px, 58%, 1040px);
  opacity: 1;
  pointer-events: auto;
  border-left-width: 1px;
}

.project-drawer-backdrop {
  display: none;
}

.project-episodes-drawer {
  width: 100%;
  min-width: 520px;
  height: 100%;
  display: grid;
  grid-template-rows: auto auto minmax(0, 1fr);
  background: var(--app-surface);
  color: var(--app-text);
  container: episode-drawer / inline-size;
  transform: translateX(36px);
  transition: transform 0.3s cubic-bezier(0.22, 1, 0.36, 1);
  will-change: transform;
}

.project-drawer-layer.is-open .project-episodes-drawer {
  transform: translateX(0);
}

.drawer-project-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px 16px;
  padding: 12px 18px;
  border-bottom: 1px solid var(--app-border);
  background: var(--app-surface);
}

.drawer-project-bar__left {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
  min-width: 0;
}

.drawer-collapse-btn {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 30px;
  padding: 0 10px;
  border: 1px solid var(--app-border);
  border-radius: 8px;
  background: var(--app-surface-muted);
  color: var(--app-text-secondary);
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
  transition: border-color 0.15s ease, color 0.15s ease, background-color 0.15s ease;
}

.drawer-collapse-btn:hover {
  color: var(--app-text);
  border-color: var(--app-border-strong, var(--app-accent));
  background: var(--app-surface-hover, var(--app-surface));
}

.drawer-collapse-btn:focus-visible {
  outline: 2px solid var(--app-accent);
  outline-offset: 2px;
}

.drawer-project-title {
  margin: 0;
  max-width: 320px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 15.5px;
  font-weight: 700;
  color: var(--app-text);
}

.drawer-status-pill {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 3px 9px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 600;
  background: var(--app-surface-muted);
  color: var(--app-text-secondary);
}

.drawer-status-pill i {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: currentColor;
}

.drawer-status-pill.is-ready {
  color: #059669;
  background: rgb(16 185 129 / 13%);
}

.drawer-status-pill.is-active {
  color: var(--app-accent);
  background: var(--app-accent-soft);
}

.drawer-portfolio-badge {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 3px 8px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 600;
}

.drawer-portfolio-badge.is-public {
  color: #047857;
  background: rgb(16 185 129 / 14%);
}

.drawer-portfolio-badge.is-pending {
  color: #b45309;
  background: rgb(245 158 11 / 15%);
}

.drawer-overall-progress {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding-left: 4px;
}

.drawer-overall-progress__track {
  width: 84px;
  height: 6px;
  border-radius: 999px;
  overflow: hidden;
  background: var(--app-surface-muted);
  box-shadow: inset 0 0 0 1px var(--app-border);
}

.drawer-overall-progress__track i {
  display: block;
  height: 100%;
  border-radius: 999px;
  background: #10b981;
  transition: width 0.25s ease;
}

.drawer-overall-progress__text {
  font-size: 11.5px;
  color: var(--app-text-muted);
  font-weight: 500;
}

.drawer-cost-chip {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 2px 8px;
  border-radius: 7px;
  background: var(--app-surface-muted);
  color: var(--app-text-secondary);
  font-size: 11.5px;
  font-weight: 600;
}

.drawer-project-bar__actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.drawer-nav-chip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 31px;
  padding: 0 11px;
  border: 1px solid var(--app-border);
  border-radius: 8px;
  background: var(--app-surface);
  color: var(--app-text-secondary);
  font-size: 12px;
  font-weight: 600;
  text-decoration: none;
  transition: border-color 0.15s ease, color 0.15s ease, background-color 0.15s ease;
}

.drawer-nav-chip:hover {
  color: var(--app-text);
  border-color: var(--app-accent);
  background: var(--app-surface-muted);
}

.drawer-nav-chip em {
  font-style: normal;
  padding: 0 5px;
  border-radius: 999px;
  background: var(--app-surface-muted);
  color: var(--app-text-muted);
  font-size: 10.5px;
}

.drawer-primary-cta {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 32px;
  padding: 0 13px;
  border-radius: 8px;
  background: var(--app-accent);
  color: #fff;
  font-size: 12px;
  font-weight: 650;
  text-decoration: none;
  transition: filter 0.15s ease;
}

.drawer-primary-cta:hover {
  filter: brightness(1.06);
}

.drawer-publish-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 18px;
  border-bottom: 1px solid var(--app-border);
  background: color-mix(in srgb, var(--app-accent) 5%, var(--app-surface));
}

.drawer-publish-bar__info {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  font-size: 12px;
  color: var(--app-text-secondary);
}

.drawer-publish-bar__info strong {
  color: var(--app-text);
}

.drawer-publish-bar__url {
  padding: 2px 8px;
  border-radius: 6px;
  background: var(--app-surface);
  border: 1px solid var(--app-border);
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 11px;
}

.drawer-publish-bar__actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.drawer-icon-close {
  display: grid;
  width: 28px;
  height: 28px;
  place-items: center;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: var(--app-text-muted);
  cursor: pointer;
}

.drawer-icon-close:hover {
  color: var(--app-text);
  background: var(--app-surface-muted);
}

.drawer-workspace {
  display: grid;
  grid-template-columns: 224px minmax(0, 1fr);
  grid-row: 3;
  min-height: 0;
}

.drawer-episodes-col {
  display: grid;
  grid-template-rows: auto minmax(0, 1fr);
  border-right: 1px solid var(--app-border);
  background: var(--app-surface-muted);
  min-height: 0;
}

.drawer-episodes-col__tools {
  display: grid;
  gap: 8px;
  padding: 12px;
  border-bottom: 1px solid var(--app-border);
}

.drawer-ep-search {
  display: flex;
  align-items: center;
  gap: 7px;
  height: 32px;
  padding: 0 10px;
  border: 1px solid var(--app-border);
  border-radius: 8px;
  background: var(--app-surface);
  color: var(--app-text-muted);
}

.drawer-ep-search:focus-within {
  border-color: var(--app-accent);
}

.drawer-ep-search input {
  width: 100%;
  min-width: 0;
  border: 0;
  outline: 0;
  background: transparent;
  color: var(--app-text);
  font-size: 12px;
}

.drawer-ep-filters {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}

.drawer-ep-filters button {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 3px 7px;
  border: 1px solid transparent;
  border-radius: 6px;
  background: transparent;
  color: var(--app-text-secondary);
  font-size: 11px;
  font-weight: 550;
  cursor: pointer;
}

.drawer-ep-filters button em {
  font-style: normal;
  opacity: 0.72;
}

.drawer-ep-filters button:hover {
  color: var(--app-text);
  background: var(--app-surface);
}

.drawer-ep-filters button.is-active {
  color: var(--app-accent);
  background: var(--app-surface);
  border-color: var(--app-border);
  font-weight: 650;
}

.drawer-ep-filters button.is-danger {
  color: var(--app-danger, #dc2626);
}

.drawer-ep-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-height: 0;
  overflow-y: auto;
  overflow-x: hidden;
  padding: 10px;
}

.drawer-ep-item {
  flex: 0 0 auto;
  display: grid;
  grid-template-columns: 32px minmax(0, 1fr);
  align-items: center;
  gap: 10px;
  width: 100%;
  min-width: 0;
  box-sizing: border-box;
  overflow-x: hidden;
  padding: 9px 10px;
  border: 1px solid transparent;
  border-radius: 10px;
  background: transparent;
  color: var(--app-text);
  text-align: left;
  cursor: pointer;
  transition: background-color 0.14s ease, border-color 0.14s ease, box-shadow 0.14s ease;
}

.drawer-ep-item:hover {
  background: var(--app-surface);
  border-color: var(--app-border);
}

.drawer-ep-item.is-selected {
  background: var(--app-surface);
  border-color: var(--app-accent);
  box-shadow: 0 4px 14px rgb(91 92 246 / 9%);
}

.drawer-ep-item__num {
  display: grid;
  width: 30px;
  height: 30px;
  place-items: center;
  border-radius: 8px;
  font-size: 11.5px;
  font-weight: 700;
  background: rgb(128 134 150 / 13%);
  color: var(--app-text-secondary);
}

.drawer-ep-item.is-finished .drawer-ep-item__num {
  color: #059669;
  background: rgb(16 185 129 / 15%);
}

.drawer-ep-item.is-failed .drawer-ep-item__num {
  color: #dc2626;
  background: rgb(239 68 68 / 14%);
}

.drawer-ep-item.is-active .drawer-ep-item__num,
.drawer-ep-item.is-progress .drawer-ep-item__num {
  color: var(--app-accent);
  background: var(--app-accent-soft);
}

.drawer-ep-item__body {
  display: grid;
  gap: 3px;
  min-width: 0;
}

.drawer-ep-item__title {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 12.5px;
  font-weight: 650;
}

.drawer-ep-item__meta {
  display: grid;
  gap: 5px;
  min-width: 0;
}

.drawer-ep-item__state {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 11px;
  color: var(--app-text-muted);
}

.drawer-ep-item.is-failed .drawer-ep-item__state {
  color: #dc2626;
}

.drawer-ep-segments {
  display: flex;
  align-items: center;
  gap: 2px;
  width: 100%;
  max-width: 100%;
  min-width: 0;
  overflow: hidden;
}

.drawer-ep-segments i {
  flex: 1 1 0;
  min-width: 2px;
  max-width: 12px;
  height: 3.5px;
  border-radius: 2px;
  background: rgb(140 146 164 / 30%);
}

.drawer-ep-segments.is-wide {
  display: inline-flex;
  flex-wrap: wrap;
  width: auto;
}

.drawer-ep-segments.is-wide i {
  flex: 0 0 auto;
  width: 10px;
  max-width: none;
  height: 4px;
}

.drawer-ep-segments i.is-ready {
  background: #10b981;
}

.drawer-ep-segments i.is-failed {
  background: #ef4444;
}

.drawer-ep-segments i.is-active {
  background: var(--app-accent);
}

.drawer-ep-empty {
  margin: 18px 0;
  text-align: center;
  font-size: 12px;
  color: var(--app-text-muted);
}

.drawer-ep-add {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  height: 36px;
  margin-top: 4px;
  border: 1px dashed var(--app-border);
  border-radius: 9px;
  background: transparent;
  color: var(--app-text-secondary);
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
}

.drawer-ep-add:hover:not(:disabled) {
  color: var(--app-accent);
  border-color: var(--app-accent);
  background: var(--app-surface);
}

.drawer-episode-detail {
  display: grid;
  grid-template-rows: auto minmax(0, 1fr);
  min-width: 0;
  min-height: 0;
  background: var(--app-surface);
}

.drawer-ep-header {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 12px 16px;
  padding: 14px 20px;
  border-bottom: 1px solid var(--app-border);
}

.drawer-ep-header__info {
  display: grid;
  gap: 3px;
  min-width: 0;
}

.drawer-ep-header__kicker {
  font-size: 11px;
  font-weight: 600;
  color: var(--app-text-muted);
}

.drawer-ep-header__info h3 {
  margin: 0;
  font-size: 16px;
  font-weight: 700;
  color: var(--app-text);
}

.drawer-ep-header__stats {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
  margin-top: 2px;
  font-size: 11.5px;
  color: var(--app-text-secondary);
}

.drawer-ep-header__controls {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
}

.drawer-mode-tabs {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  padding: 3px;
  border: 1px solid var(--app-border);
  border-radius: 9px;
  background: var(--app-surface-muted);
}

.drawer-mode-tabs button {
  position: relative;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 27px;
  padding: 0 10px;
  border: 0;
  border-radius: 7px;
  background: transparent;
  color: var(--app-text-secondary);
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
}

.drawer-mode-tabs button em {
  font-style: normal;
  font-size: 10.5px;
  opacity: 0.75;
}

.drawer-mode-tabs button.is-active {
  background: var(--app-surface);
  color: var(--app-accent);
  box-shadow: 0 1px 4px rgb(0 0 0 / 8%);
}

.ready-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: #10b981;
}

.drawer-open-canvas-btn {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 31px;
  padding: 0 11px;
  border: 1px solid var(--app-border);
  border-radius: 8px;
  background: var(--app-surface);
  color: var(--app-text);
  font-size: 12px;
  font-weight: 600;
  text-decoration: none;
}

.drawer-open-canvas-btn:hover {
  border-color: var(--app-accent);
  color: var(--app-accent);
}

.drawer-pane-body {
  overflow-y: auto;
  padding: 18px 20px 28px;
}

.drawer-shots-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(290px, 1fr));
  grid-auto-rows: max-content;
  align-items: start;
  gap: 14px;
}

.drawer-shot-card {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 12px;
  min-width: 0;
  overflow: hidden;
  padding: 12px 13px;
  border: 1px solid var(--app-border);
  border-radius: 12px;
  background: var(--app-surface);
  transition: border-color 0.15s ease, box-shadow 0.15s ease;
}

.drawer-shot-card.has-media {
  grid-template-columns: 92px minmax(0, 1fr);
  padding: 12px;
}

.drawer-shot-card:hover {
  border-color: var(--app-border-strong, var(--app-accent));
  box-shadow: 0 6px 18px rgb(15 18 30 / 6%);
}

.drawer-shot-card.is-ready {
  border-color: color-mix(in srgb, #10b981 30%, var(--app-border));
}

.drawer-shot-card.is-failed {
  border-color: color-mix(in srgb, #ef4444 38%, var(--app-border));
}

.drawer-shot-card__media {
  position: relative;
  width: 92px;
  height: 132px;
  border-radius: 8px;
  overflow: hidden;
  background: var(--app-surface-muted);
  cursor: pointer;
}

.drawer-shot-card__img,
.drawer-shot-card__video {
  width: 100%;
  height: 100%;
  object-fit: cover;
  display: block;
}

.drawer-shot-card__placeholder {
  display: grid;
  width: 100%;
  height: 100%;
  place-items: center;
  color: var(--app-text-muted);
}

.drawer-shot-card__dur {
  position: absolute;
  top: 6px;
  left: 6px;
  padding: 1px 6px;
  border-radius: 5px;
  background: rgb(10 12 18 / 72%);
  color: #fff;
  font-size: 10.5px;
  font-weight: 600;
}

.drawer-shot-card__play {
  position: absolute;
  left: 6px;
  bottom: 6px;
  display: grid;
  width: 24px;
  height: 24px;
  place-items: center;
  border-radius: 50%;
  background: rgb(10 12 18 / 74%);
  color: #fff;
}

.drawer-shot-card__content {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  align-content: space-between;
  gap: 7px;
  min-width: 0;
  overflow: hidden;
}

.drawer-shot-card__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  min-width: 0;
}

.drawer-shot-card__meta {
  display: flex;
  align-items: center;
  gap: 6px;
  flex: 1 1 0;
  min-width: 0;
  overflow: hidden;
}

.drawer-shot-card__seq {
  flex-shrink: 0;
  font-size: 12px;
  font-weight: 700;
  color: var(--app-text);
}

.drawer-shot-card__info-pill {
  flex-shrink: 0;
  padding: 1px 6px;
  border-radius: 5px;
  border: 1px solid var(--app-border);
  background: var(--app-surface-muted);
  color: var(--app-text-secondary);
  font-size: 10.5px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}

.drawer-shot-card__error {
  margin: 0;
  min-width: 0;
  font-size: 11.5px;
  line-height: 1.4;
  color: var(--app-danger, #dc2626);
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  overflow-wrap: anywhere;
}

:root[data-app-theme='dark'] .drawer-shot-card__error,
:root[data-app-theme='dark'] .drawer-shot-card__badge.is-failed {
  color: #fca5a5;
}

.drawer-shot-card__badge {
  flex-shrink: 0;
  white-space: nowrap;
  padding: 2px 7px;
  border-radius: 999px;
  font-size: 10.5px;
  font-weight: 650;
  background: var(--app-surface-muted);
  color: var(--app-text-muted);
}

.drawer-shot-card__badge.is-ready {
  color: #059669;
  background: rgb(16 185 129 / 13%);
}

.drawer-shot-card__badge.is-active {
  color: var(--app-accent);
  background: var(--app-accent-soft);
}

.drawer-shot-card__badge.is-failed {
  color: #dc2626;
  background: rgb(239 68 68 / 13%);
}

.drawer-shot-card__refs {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}

.drawer-ref-chip {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  max-width: 96px;
  padding: 1px 6px 1px 2px;
  border-radius: 5px;
  border: 1px solid var(--app-border);
  background: var(--app-surface-muted);
  font-size: 10px;
  color: var(--app-text-secondary);
}

.drawer-ref-chip img {
  width: 14px;
  height: 14px;
  border-radius: 3px;
  object-fit: cover;
}

.drawer-ref-chip em {
  font-style: normal;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.drawer-shot-card__lines {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 2px;
  min-width: 0;
}

.drawer-shot-card__lines p {
  margin: 0;
  min-width: 0;
  font-size: 11.5px;
  line-height: 1.45;
  color: var(--app-text-secondary);
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  overflow-wrap: anywhere;
}

.drawer-shot-card__foot {
  display: flex;
  justify-content: flex-end;
  padding-top: 4px;
  border-top: 1px dashed var(--app-border);
}

.drawer-shot-link {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  color: var(--app-accent);
  font-size: 11.5px;
  font-weight: 600;
  text-decoration: none;
}

.drawer-shot-link:hover {
  text-decoration: underline;
}

.drawer-shots-skeleton {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(290px, 1fr));
  gap: 14px;
}

.drawer-shot-skeleton-card {
  height: 158px;
  border-radius: 12px;
  background: var(--app-surface-muted);
  border: 1px solid var(--app-border);
}

.drawer-finished-stage {
  display: grid;
  gap: 14px;
  max-width: 880px;
}

.drawer-finished-toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 12px 14px;
  border: 1px solid var(--app-border);
  border-radius: 11px;
  background: var(--app-surface-muted);
}

.drawer-finished-meta {
  display: grid;
  gap: 2px;
}

.drawer-finished-meta strong {
  font-size: 13.5px;
  color: var(--app-text);
}

.drawer-finished-meta span {
  font-size: 11.5px;
  color: var(--app-text-muted);
}

.drawer-finished-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.drawer-player-error {
  display: flex;
  align-items: center;
  gap: 6px;
  margin: 0;
  padding: 9px 12px;
  border-radius: 8px;
  background: rgb(239 68 68 / 10%);
  color: #dc2626;
  font-size: 12px;
}

.drawer-video-box {
  position: relative;
  aspect-ratio: 16 / 9;
  max-height: 490px;
  width: 100%;
  border-radius: 13px;
  overflow: hidden;
  background: #0b0d14;
  border: 1px solid var(--app-border);
}

.drawer-video-el {
  width: 100%;
  height: 100%;
  object-fit: contain;
  display: block;
}

.drawer-video-poster {
  position: relative;
  width: 100%;
  height: 100%;
  padding: 0;
  border: 0;
  background: transparent;
  cursor: pointer;
  display: block;
}

.drawer-video-poster :deep(img),
.drawer-video-poster :deep(.finished-cover) {
  width: 100%;
  height: 100%;
  object-fit: contain;
}

.drawer-video-poster__play {
  position: absolute;
  inset: 0;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 8px;
  background: rgb(8 10 16 / 38%);
  color: #fff;
  transition: background-color 0.16s ease;
}

.drawer-video-poster:hover .drawer-video-poster__play {
  background: rgb(8 10 16 / 26%);
}

.drawer-video-poster__play em {
  font-style: normal;
  font-size: 13px;
  font-weight: 650;
}

.drawer-script-box {
  display: grid;
  gap: 10px;
  padding: 16px;
  border: 1px solid var(--app-border);
  border-radius: 12px;
  background: var(--app-surface-muted);
}

.drawer-script-box__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 12px;
  font-weight: 650;
  color: var(--app-text-secondary);
}

.drawer-script-box__pre {
  margin: 0;
  white-space: pre-wrap;
  word-break: break-word;
  font-family: inherit;
  font-size: 13px;
  line-height: 1.75;
  color: var(--app-text);
}

.drawer-empty-box {
  display: grid;
  min-height: 280px;
  place-items: center;
  align-content: center;
  gap: 10px;
  padding: 24px;
  border: 1px dashed var(--app-border);
  border-radius: 13px;
  color: var(--app-text-muted);
  text-align: center;
}

.drawer-empty-box h4 {
  margin: 0;
  font-size: 14px;
  color: var(--app-text);
}

.drawer-empty-box p {
  margin: 0 0 4px;
  max-width: 400px;
  font-size: 12px;
  line-height: 1.6;
}

@container episode-drawer (max-width: 680px) {
  .drawer-workspace {
    grid-template-columns: 186px minmax(0, 1fr);
  }
}

@media (max-width: 960px) {
  .project-drawer-layer,
  .project-drawer-layer.is-open {
    position: fixed;
    top: var(--drawer-top, 54px);
    left: 0;
    right: 0;
    bottom: 0;
    z-index: 45;
    flex: none;
    width: auto;
    height: auto;
    opacity: 1;
    border-left: 0;
    background: transparent;
    pointer-events: none;
  }
  .project-drawer-layer.is-open {
    pointer-events: auto;
  }
  .project-drawer-backdrop {
    display: block;
    position: absolute;
    inset: 0;
    background: rgb(9 11 19 / 32%);
    backdrop-filter: blur(2px);
    opacity: 0;
    transition: opacity 0.24s ease;
  }
  .project-drawer-layer.is-open .project-drawer-backdrop {
    opacity: 1;
  }
  .project-episodes-drawer {
    position: absolute;
    top: 0;
    right: 0;
    bottom: 0;
    min-width: 0;
    width: min(680px, calc(100% - 16px));
    border-left: 1px solid var(--app-border);
    box-shadow: -18px 0 48px rgb(15 18 30 / 18%);
    transform: translateX(103%);
  }
  .drawer-workspace {
    grid-template-columns: 1fr;
    grid-template-rows: 220px minmax(0, 1fr);
  }
  .drawer-episodes-col {
    border-right: 0;
    border-bottom: 1px solid var(--app-border);
  }
}
</style>
