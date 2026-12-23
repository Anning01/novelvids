<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import {
  AlertCircle,
  ArrowRight,
  BookOpen,
  Clapperboard,
  Clock3,
  Coins,
  Download,
  Eraser,
  Film,
  FolderOpen,
  Image,
  Info,
  Languages,
  Plus,
  RotateCcw,
  Search,
  Sparkles,
  Upload,
} from 'lucide-vue-next'
import { exportProject, importProject } from '@/features/project-transfer/transfer'
import { api, ApiRequestError, exportDiagnostics } from '@/api'
import { tr } from '@/i18n'
import AppButton from '@/components/AppButton.vue'
import AppEmptyState from '@/components/AppEmptyState.vue'
import AppFilterPills, { type AppFilterPillItem } from '@/components/AppFilterPills.vue'
import AppPageHeader from '@/components/AppPageHeader.vue'
import AppPagination from '@/components/AppPagination.vue'
import AppSearchInput from '@/components/AppSearchInput.vue'
import AppSelect from '@/components/AppSelect.vue'
import AppStatRibbon, { type AppStatRibbonItem } from '@/components/AppStatRibbon.vue'
import AppViewToggle from '@/components/AppViewToggle.vue'
import ProjectOverviewCard from '@/components/ProjectOverviewCard.vue'
import ProjectEpisodesDrawer, { type DrawerPaneTab } from '@/features/projects/ProjectEpisodesDrawer.vue'
import ProjectsTableView from '@/features/projects/ProjectsTableView.vue'
import {
  isDubbingTaskActive,
  isErasureTaskActive,
  matchesAspectFilter,
  matchesProjectSearch,
  resolveErasureAspectMeta,
  resolveProjectAspectMeta,
  type CreationViewMode,
  type UnifiedWorkItem,
} from '@/features/projects/projectDisplay'
import DramaTranslationTaskCard from '@/features/drama-translation/DramaTranslationTaskCard.vue'
import DramaTranslationTaskLibrary from '@/features/drama-translation/DramaTranslationTaskLibrary.vue'
import ErasureTaskCard from '@/features/video-erasure/ErasureTaskCard.vue'
import ErasureTaskLibrary from '@/features/video-erasure/ErasureTaskLibrary.vue'
import { useAuthStore } from '@/features/auth/authStore'
import { money } from '@/features/billing/recordDisplay'
import { appConfirm } from '@/shared/confirmDialog'
import { notice } from '@/shared/notice'
import { projectSource } from '@/shared/shortDramaProject'
import { projectKind, projectNumber, projectRuntime, projectSourceLabel } from '@/shared/projectOverview'
import type { DubbingTaskItem, ErasureKind, ErasureTaskItem, ProjectOverview, ProjectOverviewItem } from '@/types'
import { TaskStatusEnum } from '@/types'

const auth = useAuthStore()
const overview = ref<ProjectOverview | null>(null)
const loading = ref(true)
const errorMessage = ref('')
const costs = ref(new Map<number, number>())
const pendingCosts = ref(new Map<number, number>())
const costState = ref<'loading' | 'ready' | 'error'>('loading')
const costError = ref('')
const search = ref('')

type SourceFilter = 'all' | ReturnType<typeof projectSource> | 'erasure' | 'dubbing'
const sourceStorageKey = 'projects-source-filter'
const viewModeStorageKey = 'projects-view-mode'

function parseRouteQueryParams(): URLSearchParams {
  if (typeof window === 'undefined') return new URLSearchParams()
  const hashQuery = window.location.hash.split('?')[1]
  return new URLSearchParams(hashQuery || window.location.search)
}

function initialSource(): SourceFilter {
  const querySource = parseRouteQueryParams().get('source')
  if (querySource === 'erasure' || querySource === 'dubbing') return querySource
  const savedSource = typeof sessionStorage !== 'undefined' ? sessionStorage.getItem(sourceStorageKey) : null
  return savedSource === 'series' || savedSource === 'clip' || savedSource === 'remake' || savedSource === 'erasure' || savedSource === 'dubbing' ? savedSource : 'all'
}

function initialViewMode(): CreationViewMode {
  const saved = typeof localStorage !== 'undefined' ? localStorage.getItem(viewModeStorageKey) : null
  return saved === 'table' ? 'table' : 'cards'
}

const sourceFilter = ref<SourceFilter>(initialSource())
const viewMode = ref<CreationViewMode>(initialViewMode())
const erasureTasks = ref<ErasureTaskItem[]>([])
const erasureLoading = ref(false)
const erasureError = ref('')
const erasureKindFilter = ref<'all' | ErasureKind>('all')
const erasureStateFilter = ref<'all' | 'active' | 'completed' | 'failed'>('all')
const dubbingTasks = ref<DubbingTaskItem[]>([])
const dubbingLoading = ref(false)
const dubbingError = ref('')
const dubbingLangFilter = ref('all')
const dubbingStateFilter = ref<'all' | 'active' | 'completed' | 'failed'>('all')
const initialParams = parseRouteQueryParams()
const pageRoot = ref<HTMLElement | null>(null)
const typeFilter = ref('all')
const mediaFilter = ref('all')
const aspectFilter = ref('all')
const stateFilter = ref(
  ['not_started', 'in_progress', 'ready', 'public', 'pending_review', 'featured'].includes(initialParams.get('state') || '')
    ? initialParams.get('state')!
    : 'all',
)
const drawerProjectId = ref<number | null>(Number(initialParams.get('project')) > 0 ? Number(initialParams.get('project')) : null)
const drawerTab = ref<DrawerPaneTab>(initialParams.get('tab') === 'finished' ? 'finished' : 'shots')
const drawerInitialChapterId = ref<number | null>(Number(initialParams.get('chapter')) > 0 ? Number(initialParams.get('chapter')) : null)
const drawerInitialVersionId = ref<number | null>(Number(initialParams.get('version')) > 0 ? Number(initialParams.get('version')) : null)
const sort = ref('updated')
const sortingByCost = computed(() => sort.value === 'cost_desc' || sort.value === 'cost_asc')
const page = ref(1)
const pageSize = ref(12)
const deletingIds = ref<Set<number>>(new Set())
let requestRevision = 0

const editable = computed(() => auth.enabled === false || ['admin', 'creator', 'super'].includes(auth.role ?? ''))
const canManagePortfolio = computed(() => auth.enabled !== true || ['admin', 'super'].includes(auth.role ?? ''))
const activeDrawerProject = computed<ProjectOverviewItem | null>(() =>
  drawerProjectId.value !== null
    ? (overview.value?.items.find(item => item.id === drawerProjectId.value) ?? null)
    : null,
)

function toggleProjectDrawer(project: ProjectOverviewItem, tab: DrawerPaneTab = 'shots') {
  if (drawerProjectId.value === project.id && drawerTab.value === tab) {
    drawerProjectId.value = null
    return
  }
  drawerTab.value = tab
  drawerInitialChapterId.value = null
  drawerInitialVersionId.value = null
  drawerProjectId.value = project.id
}

function projectMatchesState(project: ProjectOverviewItem): boolean {
  if (stateFilter.value === 'all') return true
  if (stateFilter.value === 'public') return project.portfolio_status === 'public'
  if (stateFilter.value === 'pending_review') return project.portfolio_status === 'pending'
  if (stateFilter.value === 'featured') return Boolean(project.portfolio_featured)
  return project.production.state === stateFilter.value
}
const sourceItems = computed(() => (overview.value?.items ?? []).filter(project =>
  sourceFilter.value === 'all' || projectSource(project) === sourceFilter.value))

function projectMatchesAspect(project: ProjectOverviewItem): boolean {
  return matchesAspectFilter(aspectFilter.value, resolveProjectAspectMeta(project))
}

function erasureMatchesAspect(task: Pick<ErasureTaskItem | DubbingTaskItem, 'source_width' | 'source_height'>): boolean {
  return matchesAspectFilter(aspectFilter.value, resolveErasureAspectMeta(task))
}

const filtered = computed(() => {
  const keyword = search.value.trim().toLocaleLowerCase()
  return sourceItems.value.filter(project => (
    matchesProjectSearch(project, keyword)
    && projectMatchesAspect(project)
    && (sourceFilter.value !== 'clip' || mediaFilter.value === 'all' || project.clip?.kind === mediaFilter.value)
    && (sourceFilter.value === 'clip' || sourceFilter.value === 'remake' || typeFilter.value === 'all' || projectKind(project) === typeFilter.value)
    && projectMatchesState(project)
  )).sort((left, right) => {
    if (sortingByCost.value && auth.canAccessBilling && costState.value === 'ready') {
      const pendingOrder = Number(pendingCosts.value.has(left.id)) - Number(pendingCosts.value.has(right.id))
      if (pendingOrder) return pendingOrder
      if (!pendingCosts.value.has(left.id)) {
        const difference = (costs.value.get(left.id) ?? 0) - (costs.value.get(right.id) ?? 0)
        if (difference) return sort.value === 'cost_asc' ? difference : -difference
      }
    }
    if (sort.value === 'name') return left.name.localeCompare(right.name)
    const leftDate = sort.value === 'created' ? left.created_at : left.production.latest_activity_at
    const rightDate = sort.value === 'created' ? right.created_at : right.production.latest_activity_at
    return rightDate.localeCompare(leftDate) || right.id - left.id
  })
})

function erasureMatchesState(task: Pick<ErasureTaskItem | DubbingTaskItem, 'status'>, targetState: string): boolean {
  if (targetState === 'all') return true
  if (targetState === 'not_started') return task.status === TaskStatusEnum.PENDING || task.status === TaskStatusEnum.QUEUED
  if (targetState === 'in_progress') return task.status === TaskStatusEnum.PROCESSING
  if (targetState === 'ready') return task.status === TaskStatusEnum.COMPLETED
  if (targetState === 'public' || targetState === 'pending_review' || targetState === 'featured') return false
  return true
}

const filteredAllErasureTasks = computed(() => {
  if (sourceFilter.value !== 'all' || typeFilter.value !== 'all') return []
  const keyword = search.value.trim().toLocaleLowerCase()
  return erasureTasks.value.filter(task => (
    (!keyword || task.source_filename.toLocaleLowerCase().includes(keyword))
    && erasureMatchesAspect(task)
    && erasureMatchesState(task, stateFilter.value)
  ))
})

const filteredAllDubbingTasks = computed(() => {
  if (sourceFilter.value !== 'all' || typeFilter.value !== 'all') return []
  const keyword = search.value.trim().toLocaleLowerCase()
  return dubbingTasks.value.filter(task => {
    const hay = `${task.source_filename} ${task.novel_name || ''} ${task.episode_title || ''} ${task.target_language_label}`.toLocaleLowerCase()
    return (!keyword || hay.includes(keyword))
      && erasureMatchesAspect(task)
      && erasureMatchesState(task, stateFilter.value)
  })
})

const filteredErasureTabEntries = computed<UnifiedWorkItem[]>(() => {
  const keyword = search.value.trim().toLocaleLowerCase()
  return erasureTasks.value
    .filter(item => {
      if (!erasureMatchesAspect(item)) return false
      if (erasureKindFilter.value !== 'all' && item.kind !== erasureKindFilter.value) return false
      if (erasureStateFilter.value === 'active' && !isErasureTaskActive(item)) return false
      if (erasureStateFilter.value === 'completed' && item.status !== TaskStatusEnum.COMPLETED) return false
      if (erasureStateFilter.value === 'failed' && item.status !== TaskStatusEnum.FAILED) return false
      if (keyword && !item.source_filename.toLocaleLowerCase().includes(keyword)) return false
      return true
    })
    .map(task => ({ kind: 'erasure', key: `erasure-${task.id}`, task }))
})

const filteredDubbingTabEntries = computed<UnifiedWorkItem[]>(() => {
  const keyword = search.value.trim().toLocaleLowerCase()
  return dubbingTasks.value
    .filter(item => {
      if (!erasureMatchesAspect(item)) return false
      if (dubbingLangFilter.value !== 'all' && item.target_language !== dubbingLangFilter.value) return false
      if (dubbingStateFilter.value === 'active' && !isDubbingTaskActive(item)) return false
      if (dubbingStateFilter.value === 'completed' && item.status !== TaskStatusEnum.COMPLETED) return false
      if (dubbingStateFilter.value === 'failed' && item.status !== TaskStatusEnum.FAILED && item.status !== TaskStatusEnum.CANCELLED) return false
      if (keyword) {
        const hay = `${item.source_filename} ${item.novel_name || ''} ${item.episode_title || ''} ${item.target_language_label}`.toLocaleLowerCase()
        if (!hay.includes(keyword)) return false
      }
      return true
    })
    .map(task => ({ kind: 'dubbing', key: `dubbing-${task.id}`, task }))
})

function entryDate(entry: UnifiedWorkItem): string {
  if (entry.kind === 'project') {
    return sort.value === 'created' ? entry.project.created_at : entry.project.production.latest_activity_at
  }
  return sort.value === 'created' ? entry.task.created_at : entry.task.updated_at
}

function entryName(entry: UnifiedWorkItem): string {
  if (entry.kind === 'project') return entry.project.name
  if (entry.kind === 'dubbing' && entry.task.novel_name) return `${entry.task.novel_name} ${entry.task.source_filename}`
  return entry.task.source_filename
}

function entryCost(entry: UnifiedWorkItem): number {
  return entry.kind === 'project' ? (costs.value.get(entry.project.id) ?? 0) : Number(entry.task.actual_cost ?? 0)
}

const unifiedEntries = computed<UnifiedWorkItem[]>(() => {
  const projectEntries: UnifiedWorkItem[] = filtered.value.map(project => ({
    kind: 'project',
    key: `project-${project.id}`,
    project,
  }))
  if (sourceFilter.value !== 'all') return projectEntries

  const erasureEntries: UnifiedWorkItem[] = filteredAllErasureTasks.value.map(task => ({
    kind: 'erasure',
    key: `erasure-${task.id}`,
    task,
  }))
  const dubbingEntries: UnifiedWorkItem[] = filteredAllDubbingTasks.value.map(task => ({
    kind: 'dubbing',
    key: `dubbing-${task.id}`,
    task,
  }))
  return [...projectEntries, ...erasureEntries, ...dubbingEntries].sort((left, right) => {
    if (sortingByCost.value && auth.canAccessBilling && costState.value === 'ready') {
      const leftPending = left.kind === 'project' && pendingCosts.value.has(left.project.id)
      const rightPending = right.kind === 'project' && pendingCosts.value.has(right.project.id)
      const pendingOrder = Number(leftPending) - Number(rightPending)
      if (pendingOrder) return pendingOrder
      if (!leftPending) {
        const diff = entryCost(left) - entryCost(right)
        if (diff) return sort.value === 'cost_asc' ? diff : -diff
      }
    }
    if (sort.value === 'name') return entryName(left).localeCompare(entryName(right))
    return entryDate(right).localeCompare(entryDate(left))
  })
})

const visible = computed(() => unifiedEntries.value.slice((page.value - 1) * pageSize.value, page.value * pageSize.value))

const hasFilters = computed(() =>
  Boolean(search.value.trim())
  || sourceFilter.value !== 'all'
  || typeFilter.value !== 'all'
  || mediaFilter.value !== 'all'
  || aspectFilter.value !== 'all'
  || stateFilter.value !== 'all'
  || erasureKindFilter.value !== 'all'
  || erasureStateFilter.value !== 'all'
  || dubbingLangFilter.value !== 'all'
  || dubbingStateFilter.value !== 'all',
)

const erasureKindOptions = computed(() => [
  { value: 'all', label: tr('全部类型') },
  { value: 'remove_watermark', label: tr('AI去水印') },
  { value: 'remove_subtitles', label: tr('AI去字幕') },
  { value: 'enhance_video', label: tr('视频增强') },
  { value: 'enhance_audio', label: tr('音频增强') },
])
const erasureStateOptions = computed(() => [
  { value: 'all', label: tr('全部状态') },
  { value: 'active', label: tr('处理中') },
  { value: 'completed', label: tr('已完成') },
  { value: 'failed', label: tr('失败') },
])
const dubbingLangOptions = computed(() => {
  const seen = new Map<string, string>()
  for (const item of dubbingTasks.value) {
    if (!seen.has(item.target_language)) {
      seen.set(item.target_language, item.target_language_label || item.target_language)
    }
  }
  return [
    { value: 'all', label: tr('全部语种') },
    ...[...seen.entries()].map(([value, label]) => ({ value, label })),
  ]
})
const erasureStats = computed<AppStatRibbonItem[]>(() => {
  const activeCount = erasureTasks.value.filter(isErasureTaskActive).length
  const completedCount = erasureTasks.value.filter(t => t.status === TaskStatusEnum.COMPLETED).length
  const totalSpent = erasureTasks.value.reduce((sum, t) => sum + Math.round(Number(t.actual_cost ?? 0) * 1_000_000), 0) / 1_000_000
  return [
    { key: 'projects', label: tr('处理总数'), value: projectNumber(erasureTasks.value.length), icon: Eraser },
    { key: 'chapters', label: tr('处理中'), value: projectNumber(activeCount), icon: Clock3 },
    { key: 'assets', label: tr('已完成'), value: projectNumber(completedCount), icon: Clapperboard },
    { key: 'cost', label: tr('累计实扣费用'), value: money(totalSpent), icon: Coins },
  ]
})
const dubbingStats = computed<AppStatRibbonItem[]>(() => {
  const activeCount = dubbingTasks.value.filter(isDubbingTaskActive).length
  const completedCount = dubbingTasks.value.filter(t => t.status === TaskStatusEnum.COMPLETED).length
  const totalSpent = dubbingTasks.value.reduce((sum, t) => sum + Math.round(Number(t.actual_cost ?? 0) * 1_000_000), 0) / 1_000_000
  return [
    { key: 'projects', label: tr('译制总数'), value: projectNumber(dubbingTasks.value.length), icon: Languages },
    { key: 'chapters', label: tr('处理中'), value: projectNumber(activeCount), icon: Clock3 },
    { key: 'assets', label: tr('已完成'), value: projectNumber(completedCount), icon: Clapperboard },
    { key: 'cost', label: tr('累计实扣费用'), value: money(totalSpent), icon: Coins },
  ]
})

const sourceCounts = computed<Record<SourceFilter, number>>(() => {
  const allItems = overview.value?.items ?? []
  let series = 0
  let clip = 0
  let remake = 0
  for (const item of allItems) {
    const src = projectSource(item)
    if (src === 'clip') clip++
    else if (src === 'remake') remake++
    else series++
  }
  const erasure = erasureTasks.value.length
  const dubbing = dubbingTasks.value.length
  return { all: allItems.length + erasure + dubbing, series, clip, remake, erasure, dubbing }
})

const sourcePillItems = computed<AppFilterPillItem[]>(() => {
  const defs: { value: SourceFilter; label: string; icon?: typeof Clapperboard }[] = [
    { value: 'all', label: tr('全部') },
    { value: 'series', label: projectSourceLabel('series'), icon: Clapperboard },
    { value: 'clip', label: projectSourceLabel('clip'), icon: Sparkles },
    { value: 'remake', label: projectSourceLabel('remake'), icon: Film },
    { value: 'erasure', label: tr('视频编辑'), icon: Eraser },
    { value: 'dubbing', label: tr('短剧出海'), icon: Languages },
  ]
  return defs.map(d => ({
    value: d.value,
    label: d.label,
    icon: d.icon,
    showCount: Boolean(
      overview.value
      || (d.value === 'erasure' && !erasureLoading.value)
      || (d.value === 'dubbing' && !dubbingLoading.value),
    ),
    count: projectNumber(sourceCounts.value[d.value]),
  }))
})

const seriesSummary = computed(() => {
  if (sourceFilter.value === 'all') return overview.value?.summary
  return sourceItems.value.reduce((totals, { production: p }) => ({
    chapter_count: totals.chapter_count + p.chapter_count,
    asset_count: totals.asset_count + p.asset_count,
    finished_seconds: totals.finished_seconds + (p.finished_seconds ?? 0),
    unknown_finished_duration_count: totals.unknown_finished_duration_count + (p.unknown_finished_duration_count ?? 0),
    unknown_duration_count: totals.unknown_duration_count + p.unknown_duration_count,
  }), { chapter_count: 0, asset_count: 0, finished_seconds: 0, unknown_finished_duration_count: 0, unknown_duration_count: 0 })
})

const runtime = computed(() => projectRuntime(seriesSummary.value?.finished_seconds ?? 0, seriesSummary.value?.unknown_finished_duration_count ?? 0))
const costHint = computed(() => auth.role === 'creator' ? tr('仅本人已入账费用') : tr('当前项目已入账费用'))

const stats = computed<AppStatRibbonItem[]>(() => {
  const items = sourceItems.value
  const remakes = items.filter(item => projectSource(item) === 'remake')
  const clips = items.filter(item => projectSource(item) === 'clip')
  const erasures = sourceFilter.value === 'all' ? erasureTasks.value : []
  const dubbings = sourceFilter.value === 'all' ? dubbingTasks.value : []
  const count = (key: string, label: string, value: number, icon: typeof Image, tooltip = ''): AppStatRibbonItem => ({
    key,
    label,
    value: projectNumber(value),
    unit: '',
    icon,
    tooltip,
  })
  const result: AppStatRibbonItem[] = [count('projects', tr('作品总数'), items.length + erasures.length + dubbings.length, FolderOpen)]
  if (sourceFilter.value === 'clip') {
    result.push(
      count('images', tr('图片'), clips.filter(p => p.clip?.kind === 'image' || p.clip?.kind === 'gif').length, Image, tr('含 GIF 动图')),
      count('videos', tr('视频'), clips.filter(p => p.clip?.kind === 'video').length, Clapperboard),
      count('ready', tr('已有结果'), clips.filter(p => p.production.state === 'ready').length, Sparkles),
    )
  } else if (sourceFilter.value === 'remake') {
    result.push(
      count('sources', tr('原片数量'), remakes.reduce((n, p) => n + (p.remake?.source_count ?? 0), 0), Film),
      count('analyzed', tr('已拆解原片'), remakes.reduce((n, p) => n + (p.remake?.analyzed_count ?? 0), 0), Clapperboard),
      count('shots', tr('分镜数'), remakes.reduce((n, p) => n + p.production.shot_count, 0), Image),
    )
  } else if (sourceFilter.value === 'all' && (clips.length || remakes.length || erasures.length || dubbings.length)) {
    const activeTotal = items.filter(p => p.production.state === 'in_progress').length + erasures.filter(isErasureTaskActive).length + dubbings.filter(isDubbingTaskActive).length
    const readyTotal = items.filter(p => p.production.state === 'ready').length + erasures.filter(t => t.status === TaskStatusEnum.COMPLETED).length + dubbings.filter(t => t.status === TaskStatusEnum.COMPLETED).length
    result.push(
      count('active', tr('制作中'), activeTotal, Clock3),
      count('ready', tr('已有结果'), readyTotal, Clapperboard),
    )
  } else {
    result.push(
      count('chapters', tr('累计章节'), seriesSummary.value?.chapter_count ?? 0, BookOpen, tr('已有文字章节')),
      count('assets', tr('累计资产'), seriesSummary.value?.asset_count ?? 0, Image, tr('项目内文件去重')),
      {
        key: 'runtime',
        label: tr('累计成片时长'),
        value: runtime.value.value,
        unit: runtime.value.unit,
        tooltip: tr('已合成作品的实际时长'),
        icon: Clock3,
        pending: runtime.value.incomplete && !runtime.value.unit,
      },
    )
  }
  if (auth.canAccessBilling) {
    const pendingRecords = items.reduce((sum, p) => sum + (pendingCosts.value.get(p.id) ?? 0), 0)
    const projectTotal = items.reduce((sum, p) => sum + Math.round((costs.value.get(p.id) ?? 0) * 1_000_000), 0)
    const erasureTotal = erasures.reduce((sum, t) => sum + Math.round(Number(t.actual_cost ?? 0) * 1_000_000), 0)
    // Project-linked dubbing tasks (`novel_id != null`) are already included in `api.billingProjects()` (`projectTotal`).
    // Only add standalone uploaded dubbing tasks (`!t.novel_id`) so total spend is never double-counted.
    const standaloneDubbingTotal = dubbings
      .filter(t => !t.novel_id)
      .reduce((sum, t) => sum + Math.round(Number(t.actual_cost ?? 0) * 1_000_000), 0)
    const total = (projectTotal + erasureTotal + standaloneDubbingTotal) / 1_000_000
    const showPendingPlaceholder = costState.value === 'ready' && total === 0 && pendingRecords > 0
    const tooltip = pendingRecords > 0
      ? `${costHint.value} · ${tr('{p0} 条调用费用待结算，实际成本会自动更新。', { p0: pendingRecords })}`
      : costHint.value
    const costValue = costState.value === 'ready'
      ? (showPendingPlaceholder ? tr('待结算') : money(total))
      : costState.value === 'loading'
        ? tr('正在读取…')
        : tr('读取失败')
    result.push({
      key: 'cost',
      label: tr('累计已花费'),
      value: costValue,
      unit: '',
      hint: auth.role === 'creator' ? costHint.value : '',
      tooltip,
      icon: Coins,
      pending: costState.value !== 'ready' || costValue === tr('待结算'),
    })
  }
  return result
})

const mediaOptions = computed(() => [
  { value: 'all', label: tr('全部类型') },
  { value: 'image', label: tr('图片') },
  { value: 'video', label: tr('视频') },
  { value: 'gif', label: tr('GIF 动图') },
])
const typeOptions = computed(() => [
  { value: 'all', label: tr('全部类型') },
  { value: 'agent', label: tr('AI 创作') },
  { value: 'manual', label: tr('手动创作') },
  { value: 'script', label: tr('小说 / 剧本') },
])
const aspectOptions = computed(() => [
  { value: 'all', label: tr('全部画幅') },
  { value: '9:16', label: tr('9:16 竖屏') },
  { value: '3:4', label: tr('3:4 竖版') },
  { value: '1:1', label: tr('1:1 方屏') },
  { value: '4:3', label: tr('4:3 标准') },
  { value: '16:9', label: tr('16:9 宽屏') },
  { value: '21:9', label: tr('21:9 超宽屏') },
])
const stateOptions = computed(() => [
  { value: 'all', label: tr('全部状态') },
  { value: 'not_started', label: tr('未开始') },
  { value: 'in_progress', label: tr('制作中') },
  { value: 'ready', label: sourceFilter.value === 'clip' ? tr('已有结果') : tr('已有成片') },
  ...(sourceFilter.value !== 'clip' ? [
    { value: 'public', label: tr('已公开') },
    ...(canManagePortfolio.value ? [
      { value: 'pending_review', label: tr('待审核') },
      { value: 'featured', label: tr('首页推荐') },
    ] : []),
  ] : []),
])
const sortOptions = computed(() => [
  { value: 'updated', label: tr('最近更新') },
  { value: 'created', label: tr('最近创建') },
  { value: 'name', label: tr('按项目名称') },
  ...(auth.canAccessBilling ? [
    { value: 'cost_desc', label: tr('高消费优先') },
    { value: 'cost_asc', label: tr('低消费优先') },
  ] : []),
])

let erasurePollTimer: ReturnType<typeof setInterval> | null = null

function stopErasurePolling() {
  if (erasurePollTimer !== null) {
    clearInterval(erasurePollTimer)
    erasurePollTimer = null
  }
}

async function pollActiveErasureTasks() {
  const activeIds = erasureTasks.value.filter(isErasureTaskActive).map(task => task.id)
  if (!activeIds.length) {
    stopErasurePolling()
    return
  }
  const results = await Promise.allSettled(activeIds.map(id => api.erasureTask(id)))
  const updates = new Map<string, ErasureTaskItem>()
  for (const res of results) {
    if (res.status === 'fulfilled' && res.value.data) {
      updates.set(res.value.data.id, res.value.data)
    }
  }
  if (updates.size) {
    erasureTasks.value = erasureTasks.value.map(task => updates.get(task.id) ?? task)
  }
}

watch(
  () => erasureTasks.value.some(isErasureTaskActive),
  hasActive => {
    if (hasActive && erasurePollTimer === null) {
      erasurePollTimer = setInterval(() => { void pollActiveErasureTasks() }, 2500)
    } else if (!hasActive) {
      stopErasurePolling()
    }
  },
  { immediate: true },
)

function removeLocalErasureTask(taskId: string) {
  erasureTasks.value = erasureTasks.value.filter(task => task.id !== taskId)
}

let dubbingPollTimer: ReturnType<typeof setInterval> | null = null

function stopDubbingPolling() {
  if (dubbingPollTimer !== null) {
    clearInterval(dubbingPollTimer)
    dubbingPollTimer = null
  }
}

async function pollActiveDubbingTasks() {
  const activeIds = dubbingTasks.value.filter(isDubbingTaskActive).map(task => task.id)
  if (!activeIds.length) {
    stopDubbingPolling()
    return
  }
  const results = await Promise.allSettled(activeIds.map(id => api.dubbingTask(id)))
  const updates = new Map<string, DubbingTaskItem>()
  for (const res of results) {
    if (res.status === 'fulfilled' && res.value.data) {
      updates.set(res.value.data.id, res.value.data)
    }
  }
  if (updates.size) {
    dubbingTasks.value = dubbingTasks.value.map(task => updates.get(task.id) ?? task)
  }
}

watch(
  () => dubbingTasks.value.some(isDubbingTaskActive),
  hasActive => {
    if (hasActive && dubbingPollTimer === null) {
      dubbingPollTimer = setInterval(() => { void pollActiveDubbingTasks() }, 2500)
    } else if (!hasActive) {
      stopDubbingPolling()
    }
  },
  { immediate: true },
)

function removeLocalDubbingTask(taskId: string) {
  dubbingTasks.value = dubbingTasks.value.filter(task => task.id !== taskId)
}

async function loadDubbing(revision: number, background = false) {
  if (!background || !dubbingTasks.value.length) dubbingLoading.value = true
  dubbingError.value = ''
  try {
    const response = await api.dubbingTasks({ page: 1, page_size: 60 })
    if (revision === requestRevision) dubbingTasks.value = response.data.items
  } catch (error) {
    if (revision === requestRevision && sourceFilter.value === 'dubbing' && !background) {
      dubbingError.value = error instanceof Error ? error.message : tr('加载失败，请重试')
    }
  } finally {
    if (revision === requestRevision) dubbingLoading.value = false
  }
}

async function loadErasure(revision: number, background = false) {
  if (!background || !erasureTasks.value.length) erasureLoading.value = true
  erasureError.value = ''
  try {
    const response = await api.erasureTasks('all', 1, 50)
    if (revision === requestRevision) erasureTasks.value = response.data.items
  } catch (error) {
    if (revision === requestRevision && sourceFilter.value === 'erasure' && !background) {
      erasureError.value = error instanceof Error ? error.message : tr('加载失败，请重试')
    }
  } finally {
    if (revision === requestRevision) erasureLoading.value = false
  }
}

async function load(options: { background?: boolean } = {}) {
  const background = Boolean(options.background && overview.value !== null)
  const revision = ++requestRevision
  if (!background) {
    loading.value = true
    errorMessage.value = ''
  }
  void loadCosts(revision, background)
  void loadErasure(revision, background)
  void loadDubbing(revision, background)
  try {
    const result = (await api.projectOverview()).data
    if (revision === requestRevision) {
      overview.value = result
      errorMessage.value = ''
    }
  } catch (error) {
    if (revision === requestRevision && !background) errorMessage.value = (error as Error).message
  } finally {
    if (revision === requestRevision) loading.value = false
  }
}

async function loadCosts(revision: number, background = false) {
  if (!background) {
    costs.value = new Map()
    pendingCosts.value = new Map()
    costState.value = 'loading'
    costError.value = ''
  }
  if (!auth.canAccessBilling) return
  try {
    const values = new Map<number, number>()
    const pending = new Map<number, number>()
    let pages = 1
    for (let current = 1; current <= pages; current++) {
      const { data } = await api.billingProjects(current, 100)
      if (revision !== requestRevision) return
      for (const item of data.items) {
        values.set(item.novel_id, item.total_cost)
        if (item.pending_records) pending.set(item.novel_id, item.pending_records)
      }
      pages = data.pagination.pages
    }
    pendingCosts.value = pending
    costs.value = values
    costState.value = 'ready'
    costError.value = ''
  } catch (error) {
    if (revision !== requestRevision) return
    if (!background) {
      costState.value = 'error'
      costError.value = (error as Error).message
    }
  }
}

function resetFilters() {
  sourceFilter.value = 'all'
  search.value = ''
  typeFilter.value = 'all'
  mediaFilter.value = 'all'
  aspectFilter.value = 'all'
  stateFilter.value = 'all'
  erasureKindFilter.value = 'all'
  erasureStateFilter.value = 'all'
  dubbingLangFilter.value = 'all'
  dubbingStateFilter.value = 'all'
  sort.value = 'updated'
  page.value = 1
}

const filePicker = ref<HTMLInputElement | null>(null)
const importing = ref(false)
const exportsByProject = ref(new Map<number, AbortController>())
let importTransfer = new AbortController()

function cancelTransfers() {
  importTransfer.abort()
  importTransfer = new AbortController()
  importing.value = false
  for (const transfer of exportsByProject.value.values()) transfer.abort()
  exportsByProject.value.clear()
}

function cancelDownload(projectId: number) {
  exportsByProject.value.get(projectId)?.abort()
  exportsByProject.value.delete(projectId)
}

async function downloadProject(project: ProjectOverviewItem) {
  if (exportsByProject.value.has(project.id)) return
  const transfer = new AbortController()
  const { signal } = transfer
  exportsByProject.value.set(project.id, transfer)
  try {
    const blob = await exportProject(project.id, signal)
    if (signal.aborted) return
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.download = project.name + '.novelvids.zip'
    document.body.append(link)
    try { link.click() } finally { link.remove(); window.setTimeout(() => URL.revokeObjectURL(url), 1000) }
  } catch (error) {
    if (!signal.aborted) notice.error((error as Error).message)
  } finally {
    if (exportsByProject.value.get(project.id) === transfer) exportsByProject.value.delete(project.id)
  }
}

async function uploadProject(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file || importing.value) return
  const { signal } = importTransfer
  importing.value = true
  try {
    const { data } = await importProject(file, signal)
    if (signal.aborted) return
    resetFilters()
    page.value = 1
    await load()
    if (!signal.aborted) notice.success(tr('已导入作品「{p0}」', { p0: data.name }))
  } catch (error) {
    if (!signal.aborted) notice.error((error as Error).message)
  } finally { if (!signal.aborted) importing.value = false }
}

async function remove(project: ProjectOverviewItem) {
  if (deletingIds.value.has(project.id) || !editable.value) return
  if (!await appConfirm({
    title: tr('删除项目「{p0}」？', { p0: project.name }),
    get message() { return tr('删除会停止排队任务及未提交的后续步骤，并将作品从列表和工作台移除。账单会保留，模型调用记录也会单独保留；已提交调用继续同步用量和结算，不影响删除。已发生费用不会退款。') },
    get confirmLabel() { return tr('删除项目') },
    tone: 'danger',
  })) return
  deletingIds.value = new Set([...deletingIds.value, project.id])
  try {
    await api.deleteNovel(project.id)
    overview.value = null
    await load()
  } catch (error) {
    notice.error((error as Error).message)
    if (error instanceof ApiRequestError && error.code === 409) await load()
  } finally {
    deletingIds.value = new Set([...deletingIds.value].filter(id => id !== project.id))
  }
}

watch(() => auth.canAccessBilling, allowed => {
  if (!allowed && sortingByCost.value) sort.value = 'updated'
})
watch(sourceFilter, value => {
  if (typeof sessionStorage !== 'undefined') sessionStorage.setItem(sourceStorageKey, value)
})
watch(viewMode, value => {
  if (typeof localStorage !== 'undefined') localStorage.setItem(viewModeStorageKey, value)
})
watch([search, sourceFilter, typeFilter, mediaFilter, aspectFilter, stateFilter, sort, pageSize], () => { page.value = 1 })
watch(() => unifiedEntries.value.length, total => { page.value = Math.max(1, Math.min(page.value, Math.ceil(total / pageSize.value))) })
watch([() => auth.activeTeamId, () => auth.role, () => auth.enabled], () => { cancelTransfers(); overview.value = null; void load() })

const exporting = ref(false)
async function downloadDiagnostics() {
  if (exporting.value) return
  exporting.value = true
  try {
    if (await exportDiagnostics()) notice.success(tr('诊断日志已导出'))
    else notice.info(tr('已导出网页日志，后台日志暂时无法读取'))
  } catch (cause) { notice.error(cause instanceof Error ? cause.message : tr('文件下载失败，请稍后重试')) }
  finally { exporting.value = false }
}

function refreshOnFocus() {
  if (!loading.value) void load({ background: true })
}
onMounted(() => { void load(); window.addEventListener('focus', refreshOnFocus) })
onBeforeUnmount(() => { cancelTransfers(); stopErasurePolling(); stopDubbingPolling(); ++requestRevision; window.removeEventListener('focus', refreshOnFocus) })
</script>

<template>
  <div ref="pageRoot" class="projects-split-shell" :class="{ 'is-drawer-open': Boolean(activeDrawerProject) }">
    <main class="projects-page">
    <AppPageHeader
      :title="auth.deploymentRole === 'platform' ? tr('作品迁移') : tr('我的项目')"
      :subtitle="editable && auth.deploymentRole === 'platform'
        ? tr('下载作品包后，在本地猫影的项目列表中选择「导入作品」。')
        : tr('集中管理短剧剧集、视频重制、单次创作与去水印成片，支持卡片与表格双视图切换。')"
    >
      <template v-if="auth.deploymentRole === 'studio'" #actions>
        <AppButton
          variant="secondary"
          size="sm"
          :loading="exporting"
          :title="tr('导出最近 100 条诊断日志')"
          data-test="export-diagnostics-btn"
          @click="downloadDiagnostics"
        >
          <Download v-if="!exporting" :size="15" />{{ tr('导出诊断日志') }}
        </AppButton>
        <template v-if="editable">
          <input ref="filePicker" type="file" hidden accept=".zip,application/zip" @change="uploadProject">
          <AppButton variant="secondary" size="sm" :loading="importing" @click="filePicker?.click()">
            <Upload v-if="!importing" :size="15" />{{ importing ? tr('正在导入') : tr('导入作品') }}
          </AppButton>
          <RouterLink to="/create/short-drama" class="projects-page__create">
            <Plus :size="17" aria-hidden="true" />{{ tr('新建项目') }}
          </RouterLink>
        </template>
      </template>
    </AppPageHeader>

    <!-- Studio Control Toolbar (Source Tabs + Search / Filters / Sort / View Toggle) -->
    <div class="projects-library__toolbar">
      <div class="projects-library__toolbar-top">
        <AppFilterPills
          :model-value="sourceFilter"
          :items="sourcePillItems"
          :aria-label="tr('作品来源')"
          label-class="project-sources__label"
          count-class="project-sources__count"
          @update:model-value="sourceFilter = $event as SourceFilter"
        />
        <AppViewToggle
          v-model="viewMode"
          :aria-label="tr('创作视图切换')"
          data-test="projects-view-toggle"
        />
      </div>

      <div class="projects-library__filters">
        <AppSearchInput
          v-model="search"
          :aria-label="tr('搜索项目名称')"
          :placeholder="sourceFilter === 'erasure' || sourceFilter === 'dubbing' ? tr('搜索视频文件名') : tr('搜索作品名称、标签、模式或画幅…')"
        />
        <template v-if="sourceFilter === 'erasure'">
          <AppSelect v-model="erasureKindFilter" :options="erasureKindOptions" :ariaLabel="tr('处理类型')" />
          <AppSelect v-model="aspectFilter" :options="aspectOptions" :ariaLabel="tr('画幅比例')" />
          <AppSelect v-model="erasureStateFilter" :options="erasureStateOptions" :ariaLabel="tr('创作状态')" />
        </template>
        <template v-else-if="sourceFilter === 'dubbing'">
          <AppSelect v-model="dubbingLangFilter" :options="dubbingLangOptions" :ariaLabel="tr('目标语种')" />
          <AppSelect v-model="aspectFilter" :options="aspectOptions" :ariaLabel="tr('画幅比例')" />
          <AppSelect v-model="dubbingStateFilter" :options="erasureStateOptions" :ariaLabel="tr('创作状态')" />
        </template>
        <template v-else>
          <AppSelect v-if="sourceFilter === 'series' || sourceFilter === 'all'" v-model="typeFilter" :options="typeOptions" :ariaLabel="tr('项目类型')" />
          <AppSelect v-else-if="sourceFilter === 'clip'" v-model="mediaFilter" :options="mediaOptions" :ariaLabel="tr('创作类型')" />
          <AppSelect v-model="aspectFilter" :options="aspectOptions" :ariaLabel="tr('画幅比例')" />
          <AppSelect v-model="stateFilter" :options="stateOptions" :ariaLabel="tr('创作状态')" />
          <AppSelect v-model="sort" :options="sortOptions" :ariaLabel="tr('项目排序')" />
        </template>
        <AppButton
          class="projects-library__reset"
          variant="ghost"
          size="sm"
          :disabled="!hasFilters && sort === 'updated' && page === 1"
          @click="resetFilters"
        >
          <RotateCcw :size="14" aria-hidden="true" />{{ tr('重置筛选') }}
        </AppButton>
      </div>
    </div>

    <!-- Dedicated Watermark / Subtitle Removal Tab -->
    <template v-if="sourceFilter === 'erasure'">
      <AppStatRibbon
        :items="erasureStats"
        :aria-label="tr('视频编辑统计')"
      />
      <div class="projects-library">
        <ProjectsTableView
          v-if="viewMode === 'table' && filteredErasureTabEntries.length"
          :entries="filteredErasureTabEntries"
          :editable="editable"
          :show-billing="true"
          :costs="costs"
          :pending-costs="pendingCosts"
          :cost-state="costState"
          :deleting-ids="deletingIds"
          :exporting-ids="exportsByProject"
          :allow-sort="false"
          @download="downloadProject"
          @cancel-download="cancelDownload"
          @remove="remove"
          @erasure-removed="removeLocalErasureTask"
        />
        <ErasureTaskLibrary
          v-else
          :tasks="erasureTasks.filter(erasureMatchesAspect)"
          :loading="erasureLoading"
          :error="erasureError"
          :kind-filter="erasureKindFilter"
          :state-filter="erasureStateFilter"
          :search="search"
          :editable="editable"
          @update="erasureTasks = $event"
          @retry="loadErasure(requestRevision)"
        />
      </div>
    </template>

    <!-- Dedicated Drama Overseas Dubbing Tab -->
    <template v-else-if="sourceFilter === 'dubbing'">
      <AppStatRibbon
        :items="dubbingStats"
        :aria-label="tr('短剧出海统计')"
      />
      <div class="projects-library">
        <ProjectsTableView
          v-if="viewMode === 'table' && filteredDubbingTabEntries.length"
          :entries="filteredDubbingTabEntries"
          :editable="editable"
          :show-billing="true"
          :costs="costs"
          :pending-costs="pendingCosts"
          :cost-state="costState"
          :deleting-ids="deletingIds"
          :exporting-ids="exportsByProject"
          :allow-sort="false"
          @download="downloadProject"
          @cancel-download="cancelDownload"
          @remove="remove"
          @erasure-removed="removeLocalErasureTask"
          @dubbing-removed="removeLocalDubbingTask"
        />
        <DramaTranslationTaskLibrary
          v-else
          :tasks="dubbingTasks.filter(erasureMatchesAspect)"
          :loading="dubbingLoading"
          :error="dubbingError"
          :lang-filter="dubbingLangFilter"
          :state-filter="dubbingStateFilter"
          :search="search"
          :editable="editable"
          @update="dubbingTasks = $event"
          @retry="loadDubbing(requestRevision)"
        />
      </div>
    </template>

    <!-- Initial Skeleton State -->
    <div v-else-if="loading && !overview" class="projects-page__loading" role="status">
      <div class="projects-page__summary-skeleton" :style="{ '--stat-cols': stats.length }">
        <span v-for="n in stats.length" :key="n" />
      </div>
      <div class="projects-page__cards-skeleton">
        <span v-for="n in 6" :key="n" />
      </div>
      <p>{{ tr('正在加载项目…') }}</p>
    </div>

    <!-- Main Creations Workspace -->
    <template v-else-if="overview">
      <AppStatRibbon
        :items="stats"
        :has-cost="auth.canAccessBilling"
        :aria-label="tr('作品概况')"
        :busy="loading || (auth.canAccessBilling && costState === 'loading')"
      />

      <p v-if="stats.some(stat => stat.key === 'runtime') && seriesSummary?.unknown_duration_count" class="projects-page__duration-note">
        <Info :size="13" aria-hidden="true" />
        {{ tr('另有 {p0} 个视频的实际时长待确认，未使用剧本预计时长。', { p0: seriesSummary.unknown_duration_count }) }}
      </p>

      <div v-if="auth.canAccessBilling && costError" class="projects-page__cost-error" role="alert">
        <span>{{ tr('费用读取失败：{p0}', { p0: costError }) }}</span>
        <AppButton variant="ghost" size="sm" @click="loadCosts(requestRevision)">{{ tr('重试') }}</AppButton>
      </div>

      <section class="projects-library" :aria-label="tr('项目列表')">
        <div class="projects-library__heading">
          <div class="projects-library__heading-left">
            <h2>{{ tr('创作列表') }}</h2>
            <span role="status" aria-live="polite">{{ tr('共 {p0} 个项目', { p0: projectNumber(unifiedEntries.length) }) }}</span>
          </div>
          <span v-if="hasFilters" class="projects-library__filter-hint">{{ tr('已开启条件筛选') }}</span>
        </div>

        <Transition name="projects-view-fade" mode="out-in">
          <template v-if="visible.length">
            <div v-if="viewMode === 'cards'" key="cards" class="projects-library__grid" :aria-busy="loading">
              <template v-for="entry in visible" :key="entry.key">
                <ProjectOverviewCard
                  v-if="entry.kind === 'project'"
                  :project="entry.project"
                  :editable="editable"
                  :active="drawerProjectId === entry.project.id"
                  :export-only="auth.deploymentRole === 'platform'"
                  :deleting="deletingIds.has(entry.project.id)"
                  :exporting="exportsByProject.has(entry.project.id)"
                  :cost="costs.get(entry.project.id) ?? 0"
                  :cost-state="auth.canAccessBilling ? pendingCosts.has(entry.project.id) ? 'pending' : costState : undefined"
                  :cost-hint="costHint"
                  @select="toggleProjectDrawer"
                  @download="downloadProject"
                  @cancel-download="cancelDownload"
                  @remove="remove"
                />
                <ErasureTaskCard
                  v-else-if="entry.kind === 'erasure'"
                  :task="entry.task"
                  :editable="editable"
                  @removed="removeLocalErasureTask"
                />
                <DramaTranslationTaskCard
                  v-else
                  :task="entry.task"
                  :editable="editable"
                  @removed="removeLocalDubbingTask"
                />
              </template>
            </div>

            <ProjectsTableView
              v-else
              key="table"
              :entries="visible"
              :editable="editable"
              :active-project-id="drawerProjectId"
              :export-only="auth.deploymentRole === 'platform'"
              :show-billing="auth.canAccessBilling"
              :costs="costs"
              :pending-costs="pendingCosts"
              :cost-state="costState"
              :deleting-ids="deletingIds"
              :exporting-ids="exportsByProject"
              :sort="sort"
              @select-project="toggleProjectDrawer"
              @download="downloadProject"
              @cancel-download="cancelDownload"
              @remove="remove"
              @erasure-removed="removeLocalErasureTask"
              @dubbing-removed="removeLocalDubbingTask"
              @change-sort="sort = $event"
            />
          </template>

          <AppEmptyState
            v-else
            key="empty"
            class="projects-page__empty"
            :icon="hasFilters ? Search : BookOpen"
            :title="hasFilters ? tr('没有找到匹配的项目') : tr('暂无项目')"
            :description="hasFilters || auth.deploymentRole === 'studio'
              ? (hasFilters ? tr('试试其他关键词，或调整筛选条件。') : tr('从一个故事开始，逐步完成你的第一部作品。'))
              : ''"
          >
            <template #actions>
              <AppButton v-if="hasFilters" variant="soft" @click="resetFilters">{{ tr('清除筛选') }}</AppButton>
              <RouterLink v-else-if="editable && auth.deploymentRole === 'studio'" to="/create/short-drama" class="projects-page__empty-link">
                {{ tr('前往创作') }}<ArrowRight :size="15" aria-hidden="true" />
              </RouterLink>
            </template>
          </AppEmptyState>
        </Transition>

        <AppPagination
          v-if="unifiedEntries.length > 12"
          :page="page"
          :page-size="pageSize"
          :total="unifiedEntries.length"
          :page-size-options="[12, 24, 48]"
          @page-change="page = $event"
          @size-change="pageSize = $event"
        />
      </section>
    </template>

      <AppEmptyState
        v-if="errorMessage"
        class="projects-page__error"
        role="alert"
        tone="danger"
        heading-tag="h2"
        :icon="AlertCircle"
        :title="tr('项目加载失败')"
        :description="errorMessage"
      >
        <template #actions>
          <AppButton variant="secondary" :loading="loading" @click="load()">{{ tr('重新加载') }}</AppButton>
        </template>
      </AppEmptyState>
    </main>

    <ProjectEpisodesDrawer
      :open="Boolean(activeDrawerProject)"
      :project="activeDrawerProject"
      :editable="editable"
      :show-billing="auth.canAccessBilling"
      :cost="activeDrawerProject ? (costs.get(activeDrawerProject.id) ?? 0) : 0"
      :cost-state="activeDrawerProject && auth.canAccessBilling ? (pendingCosts.has(activeDrawerProject.id) ? 'pending' : costState) : undefined"
      :initial-tab="drawerTab"
      :initial-chapter-id="drawerInitialChapterId"
      :initial-version-id="drawerInitialVersionId"
      :anchor-el="pageRoot"
      @close="drawerProjectId = null"
      @portfolio-updated="load({ background: true })"
    />
  </div>
</template>

<style scoped>
.projects-split-shell {
  display: flex;
  align-items: stretch;
  width: 100%;
  height: 100%;
  min-height: 100%;
  overflow: hidden;
  background: var(--app-canvas);
}

.projects-page {
  flex: 1 1 0%;
  min-width: 0;
  height: 100%;
  overflow-y: auto;
  container: projects / inline-size;
  padding: 26px 30px 56px;
  color: var(--app-text);
  background: var(--app-canvas);
}

.projects-page__create {
  display: inline-flex;
  min-height: 36px;
  flex: 0 0 auto;
  align-items: center;
  gap: 6px;
  padding: 0 15px;
  border-radius: 10px;
  color: var(--wb-on-accent, #fff);
  background: var(--app-accent);
  box-shadow: 0 4px 12px color-mix(in srgb, var(--app-accent) 24%, transparent);
  font-size: 13px;
  font-weight: 640;
  text-decoration: none;
  transition: filter 150ms ease, transform 150ms ease;
}

.projects-page__create:hover {
  filter: brightness(0.96);
}

.projects-page__create:focus-visible,
.projects-page__empty-link:focus-visible {
  outline: 3px solid var(--app-accent);
  outline-offset: 3px;
}

/* Unified Studio Filter Panel */
.projects-library__toolbar {
  display: grid;
  gap: 11px;
  padding: 13px 15px;
  margin-bottom: 16px;
  border: 1px solid var(--app-border);
  border-radius: 15px;
  background: var(--app-surface);
  box-shadow: 0 2px 10px rgb(15 23 42 / 3%);
}

.projects-library__toolbar-top {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.projects-library__filters {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 9px;
}

.projects-library__filters :deep(.app-select) {
  min-width: 0;
  flex: 0 0 132px;
}

.projects-library__filters :deep(.app-select__trigger) {
  height: 38px;
}

.projects-library__reset {
  white-space: nowrap;
}

.projects-page__duration-note {
  display: flex;
  align-items: start;
  gap: 6px;
  margin: 10px 0 0;
  color: var(--app-text-secondary);
  font-size: 12px;
  line-height: 1.5;
}

.projects-page__duration-note svg {
  flex: 0 0 auto;
  margin-top: 2px;
}

.projects-page__cost-error {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  margin-top: 10px;
  color: var(--app-text-secondary);
  font-size: 12px;
  overflow-wrap: anywhere;
}

/* Creations Grid & Heading */
.projects-library {
  margin-top: 20px;
}

.projects-library__heading {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 13px;
}

.projects-library__heading-left {
  display: flex;
  align-items: baseline;
  gap: 10px;
}

.projects-library__heading h2 {
  margin: 0;
  font-size: 16.5px;
  font-weight: 680;
  line-height: 1.35;
}

.projects-library__heading-left > span {
  color: var(--app-text-secondary);
  font-size: 12px;
  font-variant-numeric: tabular-nums;
}

.projects-library__filter-hint {
  display: inline-flex;
  align-items: center;
  height: 22px;
  padding: 0 8px;
  border-radius: 999px;
  color: var(--app-accent);
  background: var(--app-accent-soft);
  font-size: 11px;
  font-weight: 620;
}

.projects-library__grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 18px;
  align-items: stretch;
}

.projects-page__empty-link {
  display: inline-flex;
  min-height: 38px;
  align-items: center;
  gap: 7px;
  color: var(--app-accent);
  font-size: 13px;
  font-weight: 640;
  text-decoration: none;
}

/* Loading Skeletons */
.projects-page__summary-skeleton {
  display: grid;
  grid-template-columns: repeat(var(--stat-cols, 4), minmax(0, 1fr));
  gap: 1px;
  border: 1px solid var(--app-border);
  border-radius: 14px;
  background: var(--app-border);
  overflow: hidden;
}

.projects-page__summary-skeleton span {
  min-height: 68px;
  background: var(--app-surface-muted);
  animation: skeleton-pulse 1.5s ease-in-out infinite;
}

.projects-page__cards-skeleton {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 18px;
  margin-top: 20px;
}

.projects-page__cards-skeleton span {
  height: 320px;
  border-radius: 16px;
  border: 1px solid var(--app-border);
  background: var(--app-surface-muted);
  animation: skeleton-pulse 1.5s ease-in-out infinite;
}

.projects-page__loading p {
  padding: 20px 0 0;
  color: var(--app-text-secondary);
  font-size: 12.5px;
  text-align: center;
}

@keyframes skeleton-pulse {
  0%, 100% { opacity: 0.72; }
  50% { opacity: 0.42; }
}

.projects-view-fade-enter-active,
.projects-view-fade-leave-active {
  transition: opacity 150ms ease, transform 160ms cubic-bezier(0.22, 1, 0.36, 1);
}

.projects-view-fade-enter-from,
.projects-view-fade-leave-to {
  opacity: 0;
  transform: translateY(4px);
}

@container projects (min-width: 1380px) {
  .projects-library__grid,
  .projects-page__cards-skeleton {
    grid-template-columns: repeat(4, minmax(0, 1fr));
  }
}

@container projects (min-width: 1800px) {
  .projects-library__grid,
  .projects-page__cards-skeleton {
    grid-template-columns: repeat(5, minmax(0, 1fr));
  }
}

@container projects (max-width: 880px) {
  .projects-library__grid,
  .projects-page__cards-skeleton {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@container projects (max-width: 560px) {
  .projects-page {
    padding: 18px 14px 44px;
  }
  .projects-library__grid,
  .projects-page__cards-skeleton {
    grid-template-columns: minmax(0, 1fr);
  }
}

@media (prefers-reduced-motion: reduce) {
  .projects-view-fade-enter-active,
  .projects-view-fade-leave-active,
  .projects-page__summary-skeleton span,
  .projects-page__cards-skeleton span {
    transition: none;
    animation: none;
  }
}
</style>
