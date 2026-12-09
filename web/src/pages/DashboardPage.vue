<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { ArrowRight, BookOpen, Clapperboard, Clock3, Coins, Eraser, Film, FolderOpen, Image, Info, Plus, RotateCcw, Search, Sparkles, Upload, X } from 'lucide-vue-next'
import { exportProject, importProject } from '@/features/project-transfer/transfer'
import { api, ApiRequestError, exportDiagnostics } from '@/api'
import { tr } from '@/i18n'
import AppButton from '@/components/AppButton.vue'
import AppPagination from '@/components/AppPagination.vue'
import AppSelect from '@/components/AppSelect.vue'
import ProjectOverviewCard from '@/components/ProjectOverviewCard.vue'
import ErasureTaskCard from '@/features/video-erasure/ErasureTaskCard.vue'
import ErasureTaskLibrary from '@/features/video-erasure/ErasureTaskLibrary.vue'
import { useAuthStore } from '@/features/auth/authStore'
import { money } from '@/features/billing/recordDisplay'
import { appConfirm } from '@/shared/confirmDialog'
import { notice } from '@/shared/notice'
import { projectSource } from '@/shared/shortDramaProject'
import { projectKind, projectNumber, projectRuntime, projectSourceLabel } from '@/shared/projectOverview'
import type { ErasureKind, ErasureTaskItem, ProjectOverview, ProjectOverviewItem } from '@/types'
import { TaskStatusEnum } from '@/types'

const auth = useAuthStore()
const overview = ref<ProjectOverview | null>(null)
const loading = ref(true)
const errorMessage = ref('')
const costs = ref(new Map<number, number>())
const pendingCosts = ref(new Set<number>())
const costState = ref<'loading' | 'ready' | 'error'>('loading')
const costError = ref('')
const search = ref('')
type SourceFilter = 'all' | ReturnType<typeof projectSource> | 'erasure'
const sourceStorageKey = 'projects-source-filter'
function initialSource(): SourceFilter {
  const hashQuery = typeof window !== 'undefined' ? window.location.hash.split('?')[1] : ''
  const querySource = typeof window !== 'undefined' ? new URLSearchParams(hashQuery || window.location.search).get('source') : null
  if (querySource === 'erasure') return 'erasure'
  const savedSource = sessionStorage.getItem(sourceStorageKey)
  return savedSource === 'series' || savedSource === 'clip' || savedSource === 'remake' || savedSource === 'erasure' ? savedSource : 'all'
}
const sourceFilter = ref<SourceFilter>(initialSource())
const sourceOptions = ['all', 'series', 'clip', 'remake', 'erasure'] as const
const erasureTasks = ref<ErasureTaskItem[]>([])
const erasureLoading = ref(false)
const erasureError = ref('')
const erasureKindFilter = ref<'all' | ErasureKind>('all')
const erasureStateFilter = ref<'all' | 'active' | 'completed' | 'failed'>('all')
const typeFilter = ref('all')
const mediaFilter = ref('all')
const stateFilter = ref('all')
const sort = ref('updated')
const sortingByCost = computed(() => sort.value === 'cost_desc' || sort.value === 'cost_asc')
const page = ref(1)
const pageSize = ref(12)
const deletingIds = ref<Set<number>>(new Set())
let requestRevision = 0
const editable = computed(() => auth.enabled === false || ['admin', 'creator', 'super'].includes(auth.role ?? ''))
const sourceItems = computed(() => (overview.value?.items ?? []).filter(project =>
  sourceFilter.value === 'all' || projectSource(project) === sourceFilter.value))
const filtered = computed(() => {
  const keyword = search.value.trim().toLocaleLowerCase()
  return sourceItems.value.filter(project => (
    (!keyword || project.name.toLocaleLowerCase().includes(keyword))
    && (sourceFilter.value !== 'clip' || mediaFilter.value === 'all' || project.clip?.kind === mediaFilter.value)
    && (sourceFilter.value === 'clip' || sourceFilter.value === 'remake' || typeFilter.value === 'all' || projectKind(project) === typeFilter.value)
    && (stateFilter.value === 'all' || project.production.state === stateFilter.value)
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
const visible = computed(() => unifiedEntries.value.slice((page.value - 1) * pageSize.value, page.value * pageSize.value))

type UnifiedWorkItem =
  | { kind: 'project'; key: string; project: ProjectOverviewItem }
  | { kind: 'erasure'; key: string; task: ErasureTaskItem }

function erasureMatchesState(task: ErasureTaskItem, targetState: string): boolean {
  if (targetState === 'all') return true
  if (targetState === 'not_started') return task.status === TaskStatusEnum.PENDING || task.status === TaskStatusEnum.QUEUED
  if (targetState === 'in_progress') return task.status === TaskStatusEnum.PROCESSING
  if (targetState === 'ready') return task.status === TaskStatusEnum.COMPLETED
  return true
}

const filteredAllErasureTasks = computed(() => {
  if (sourceFilter.value !== 'all' || typeFilter.value !== 'all') return []
  const keyword = search.value.trim().toLocaleLowerCase()
  return erasureTasks.value.filter(task => (
    (!keyword || task.source_filename.toLocaleLowerCase().includes(keyword))
    && erasureMatchesState(task, stateFilter.value)
  ))
})

function entryDate(entry: UnifiedWorkItem): string {
  if (entry.kind === 'project') {
    return sort.value === 'created' ? entry.project.created_at : entry.project.production.latest_activity_at
  }
  return sort.value === 'created' ? entry.task.created_at : entry.task.updated_at
}

function entryName(entry: UnifiedWorkItem): string {
  return entry.kind === 'project' ? entry.project.name : entry.task.source_filename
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
  return [...projectEntries, ...erasureEntries].sort((left, right) => {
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

const hasFilters = computed(() => Boolean(search.value.trim()) || sourceFilter.value !== 'all' || typeFilter.value !== 'all' || stateFilter.value !== 'all' || erasureKindFilter.value !== 'all' || erasureStateFilter.value !== 'all')
const erasureKindOptions = computed(() => [
  { value: 'all', label: tr('全部类型') },
  { value: 'remove_watermark', label: tr('AI去水印') },
  { value: 'remove_subtitles', label: tr('AI去字幕') },
])
const erasureStateOptions = computed(() => [
  { value: 'all', label: tr('全部状态') },
  { value: 'active', label: tr('处理中') },
  { value: 'completed', label: tr('已完成') },
  { value: 'failed', label: tr('失败') },
])
const erasureStats = computed(() => {
  const activeCount = erasureTasks.value.filter(t => [TaskStatusEnum.PENDING, TaskStatusEnum.PROCESSING, TaskStatusEnum.QUEUED].includes(t.status)).length
  const completedCount = erasureTasks.value.filter(t => t.status === TaskStatusEnum.COMPLETED).length
  const totalSpent = erasureTasks.value.reduce((sum, t) => sum + Math.round(Number(t.actual_cost ?? 0) * 1_000_000), 0) / 1_000_000
  return [
    { key: 'projects', label: tr('处理总数'), value: projectNumber(erasureTasks.value.length), icon: Eraser },
    { key: 'chapters', label: tr('处理中'), value: projectNumber(activeCount), icon: Clock3 },
    { key: 'assets', label: tr('已完成'), value: projectNumber(completedCount), icon: Clapperboard },
    { key: 'cost', label: tr('累计实扣费用'), value: money(totalSpent), icon: Coins },
  ]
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
const stats = computed(() => {
  const items = sourceItems.value
  const remakes = items.filter(item => projectSource(item) === 'remake')
  const clips = items.filter(item => projectSource(item) === 'clip')
  const erasures = sourceFilter.value === 'all' ? erasureTasks.value : []
  const count = (key: string, label: string, value: number, icon: typeof Image, hint = '') => ({ key, label, value: projectNumber(value), unit: '', icon, hint })
  const result = [count('projects', tr('作品总数'), items.length + erasures.length, FolderOpen)]
  if (sourceFilter.value === 'clip') {
    result.push(count('images', tr('图片'), clips.filter(p => p.clip?.kind === 'image' || p.clip?.kind === 'gif').length, Image, tr('含 GIF 动图')),
      count('videos', tr('视频'), clips.filter(p => p.clip?.kind === 'video').length, Clapperboard),
      count('ready', tr('已有结果'), clips.filter(p => p.production.state === 'ready').length, Sparkles))
  } else if (sourceFilter.value === 'remake') {
    result.push(count('sources', tr('原片数量'), remakes.reduce((n, p) => n + (p.remake?.source_count ?? 0), 0), Film),
      count('analyzed', tr('已拆解原片'), remakes.reduce((n, p) => n + (p.remake?.analyzed_count ?? 0), 0), Clapperboard),
      count('shots', tr('分镜数'), remakes.reduce((n, p) => n + p.production.shot_count, 0), Image))
  } else if (sourceFilter.value === 'all' && (clips.length || remakes.length || erasures.length)) {
    result.push(count('series', tr('剧集项目'), items.length - clips.length - remakes.length, BookOpen),
      count('clips', tr('首页单次创作'), clips.length, Sparkles),
      ...(remakes.length ? [count('remakes', tr('重制工坊'), remakes.length, Film)] : []),
      ...(erasures.length ? [count('erasures', tr('去水印 / 去字幕'), erasures.length, Eraser)] : []),
      count('ready', tr('已有结果'), items.filter(p => p.production.state === 'ready').length + erasures.filter(t => t.status === TaskStatusEnum.COMPLETED).length, Clapperboard))
  } else {
    result.push(count('chapters', tr('累计章节'), seriesSummary.value?.chapter_count ?? 0, BookOpen, tr('已有文字章节')),
      count('assets', tr('累计资产'), seriesSummary.value?.asset_count ?? 0, Image, tr('项目内文件去重')),
      { key: 'runtime', label: tr('累计成片时长'), value: runtime.value.value, unit: runtime.value.unit, hint: tr('已合成作品的实际时长'), icon: Clock3 })
  }
  if (auth.canAccessBilling) {
    const pending = items.some(p => pendingCosts.value.has(p.id))
    const projectTotal = items.reduce((sum, p) => sum + Math.round((costs.value.get(p.id) ?? 0) * 1_000_000), 0)
    const erasureTotal = erasures.reduce((sum, t) => sum + Math.round(Number(t.actual_cost ?? 0) * 1_000_000), 0)
    const total = (projectTotal + erasureTotal) / 1_000_000
    result.push({ key: 'cost', label: tr('累计已花费'), value: costState.value === 'ready' ? pending ? tr('待结算') : money(total) : costState.value === 'loading' ? tr('正在读取…') : tr('读取失败'), unit: '', hint: costHint.value, icon: Coins })
  }
  return result
})
const mediaOptions = computed(() => [
  { value: 'all', label: tr('全部类型') }, { value: 'image', label: tr('图片') },
  { value: 'video', label: tr('视频') }, { value: 'gif', label: tr('GIF 动图') },
])
const typeOptions = computed(() => [
  { value: 'all', label: tr('全部类型') }, { value: 'agent', label: tr('AI 创作') },
  { value: 'manual', label: tr('手动创作') },
  { value: 'script', label: tr('小说 / 剧本') },
])
const stateOptions = computed(() => [
  { value: 'all', label: tr('全部状态') }, { value: 'not_started', label: tr('未开始') },
  { value: 'in_progress', label: tr('制作中') }, { value: 'ready', label: sourceFilter.value === 'clip' ? tr('已有结果') : tr('已有作品') },
])
const sortOptions = computed(() => [
  { value: 'updated', label: tr('最近更新') }, { value: 'created', label: tr('最近创建') }, { value: 'name', label: tr('按项目名称') },
  ...(auth.canAccessBilling ? [
    { value: 'cost_desc', label: tr('高消费优先') },
    { value: 'cost_asc', label: tr('低消费优先') },
  ] : []),
])

let erasurePollTimer: ReturnType<typeof setInterval> | null = null

function isErasureActive(task: ErasureTaskItem): boolean {
  return task.status === TaskStatusEnum.PENDING || task.status === TaskStatusEnum.PROCESSING || task.status === TaskStatusEnum.QUEUED
}

function stopErasurePolling() {
  if (erasurePollTimer !== null) {
    clearInterval(erasurePollTimer)
    erasurePollTimer = null
  }
}

async function pollActiveErasureTasks() {
  const activeIds = erasureTasks.value.filter(isErasureActive).map(task => task.id)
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
  () => erasureTasks.value.some(isErasureActive),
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

async function loadErasure(revision: number) {
  erasureLoading.value = true
  erasureError.value = ''
  try {
    const response = await api.erasureTasks('all', 1, 50)
    if (revision === requestRevision) erasureTasks.value = response.data.items
  } catch (error) {
    if (revision === requestRevision && sourceFilter.value === 'erasure') {
      erasureError.value = error instanceof Error ? error.message : tr('加载失败，请重试')
    }
  } finally {
    if (revision === requestRevision) erasureLoading.value = false
  }
}

async function load() {
  const revision = ++requestRevision
  loading.value = true
  errorMessage.value = ''
  void loadCosts(revision)
  void loadErasure(revision)
  try {
    const result = (await api.projectOverview()).data
    if (revision === requestRevision) overview.value = result
  } catch (error) {
    if (revision === requestRevision) errorMessage.value = (error as Error).message
  } finally {
    if (revision === requestRevision) loading.value = false
  }
}

async function loadCosts(revision: number) {
  costs.value = new Map()
  pendingCosts.value = new Set()
  costState.value = 'loading'
  costError.value = ''
  if (!auth.canAccessBilling) return
  try {
    const values = new Map<number, number>()
    const pending = new Set<number>()
    let pages = 1
    for (let current = 1; current <= pages; current++) {
      // Reuse the billing endpoint's server-side role, team and user scope.
      const { data } = await api.billingProjects(current, 100)
      if (revision !== requestRevision) return
      for (const item of data.items) {
        values.set(item.novel_id, item.total_cost)
        if (item.pending_records) pending.add(item.novel_id)
      }
      pages = data.pagination.pages
    }
    pendingCosts.value = pending
    costs.value = values
    costState.value = 'ready'
  } catch (error) {
    if (revision !== requestRevision) return
    costState.value = 'error'
    costError.value = (error as Error).message
  }
}

function resetFilters() {
  sourceFilter.value = 'all'
  search.value = ''
  typeFilter.value = 'all'
  mediaFilter.value = 'all'
  stateFilter.value = 'all'
  erasureKindFilter.value = 'all'
  erasureStateFilter.value = 'all'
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
  const {signal} = transfer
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
  const {signal} = importTransfer
  importing.value = true
  try {
    const {data} = await importProject(file, signal)
    if (signal.aborted) return
    resetFilters()
    page.value = 1
    await load()
    if (!signal.aborted) notice.success(tr('已导入作品「{p0}」', {p0:data.name}))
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
watch(sourceFilter, value => { sessionStorage.setItem(sourceStorageKey, value) })
watch([search, sourceFilter, typeFilter, mediaFilter, stateFilter, sort, pageSize], () => { page.value = 1 })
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
function refreshOnFocus() { if (!loading.value) void load() }
onMounted(() => { void load(); window.addEventListener('focus', refreshOnFocus) })
onBeforeUnmount(() => { cancelTransfers(); stopErasurePolling(); ++requestRevision; window.removeEventListener('focus', refreshOnFocus) })
</script>

<template>
  <main class="projects-page">
    <header class="projects-page__header">
      <div>
        <h1>{{ auth.deploymentRole === 'platform' ? tr('作品迁移') : tr('我的项目') }}</h1>
        <p v-if="editable && auth.deploymentRole === 'platform'" class="projects-page__migration-hint">{{ tr('下载作品包后，在本地猫影的项目列表中选择「导入作品」。') }}</p>
      </div>
      <div v-if="editable && auth.deploymentRole === 'studio'" class="projects-page__actions">
        <input ref="filePicker" type="file" hidden accept=".zip,application/zip" @change="uploadProject">
        <AppButton variant="secondary" size="sm" :loading="importing" @click="filePicker?.click()"><Upload v-if="!importing" :size="15" />{{ importing ? tr('正在导入') : tr('导入作品') }}</AppButton>
        <RouterLink to="/create/short-drama" class="projects-page__create"><Plus :size="18" aria-hidden="true" />{{ tr('新建项目') }}</RouterLink>
      </div>
    </header>

    <div class="projects-library__toolbar">
      <div class="project-sources" role="group" :aria-label="tr('作品来源')">
        <button v-for="source in sourceOptions" :key="source" type="button" :aria-pressed="sourceFilter === source" @click="sourceFilter = source">
          <Clapperboard v-if="source === 'series'" :size="15" aria-hidden="true" />
          <Film v-if="source === 'remake'" :size="15" aria-hidden="true" />
          <Sparkles v-if="source === 'clip'" :size="15" aria-hidden="true" />
          <Eraser v-if="source === 'erasure'" :size="15" aria-hidden="true" />
          {{ source === 'all' ? tr('全部') : source === 'erasure' ? tr('去水印 / 去字幕') : projectSourceLabel(source) }}
        </button>
      </div>
      <div class="projects-library__filters">
        <label class="projects-search"><Search :size="17" aria-hidden="true" /><span class="projects-sr-only">{{ tr('搜索项目名称') }}</span><input v-model="search" type="search" :placeholder="sourceFilter === 'erasure' ? tr('搜索视频文件名') : tr('搜索项目名称')"><button v-if="search" type="button" :aria-label="tr('清空搜索')" @click="search = ''"><X :size="14" aria-hidden="true" /></button></label>
        <template v-if="sourceFilter === 'erasure'">
          <AppSelect v-model="erasureKindFilter" :options="erasureKindOptions" :ariaLabel="tr('处理类型')" />
          <AppSelect v-model="erasureStateFilter" :options="erasureStateOptions" :ariaLabel="tr('创作状态')" />
        </template>
        <template v-else>
          <AppSelect v-if="sourceFilter === 'series' || sourceFilter === 'all'" v-model="typeFilter" :options="typeOptions" :ariaLabel="tr('项目类型')" />
          <AppSelect v-else-if="sourceFilter === 'clip'" v-model="mediaFilter" :options="mediaOptions" :ariaLabel="tr('创作类型')" />
          <AppSelect v-model="stateFilter" :options="stateOptions" :ariaLabel="tr('创作状态')" />
          <AppSelect v-model="sort" :options="sortOptions" :ariaLabel="tr('项目排序')" />
        </template>
        <AppButton class="projects-library__reset" variant="ghost" size="sm" :disabled="!hasFilters && mediaFilter === 'all' && sort === 'updated' && page === 1"
          @click="resetFilters"><RotateCcw :size="14" aria-hidden="true" />{{ tr('重置筛选') }}</AppButton>
      </div>
    </div>

    <template v-if="sourceFilter === 'erasure'">
      <section class="projects-summary" :aria-label="tr('去水印与去字幕统计')">
        <article v-for="stat in erasureStats" :key="stat.key" class="projects-summary__item" :class="`is-${stat.key}`">
          <span class="projects-summary__icon"><component :is="stat.icon" :size="23" :stroke-width="1.7" aria-hidden="true" /></span>
          <div><h2>{{ stat.label }}</h2><p>{{ stat.value }}</p></div>
        </article>
      </section>
      <div class="projects-library">
        <ErasureTaskLibrary
          :tasks="erasureTasks"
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
    <div v-else-if="loading && !overview" class="projects-page__loading" role="status">
      <div class="projects-page__summary-skeleton" :class="{ 'has-cost': auth.canAccessBilling }"><span v-for="n in stats.length" :key="n" /></div>
      <p>{{ tr('正在加载项目…') }}</p>
    </div>
    <template v-else-if="overview">
      <section class="projects-summary" :class="{ 'has-cost': auth.canAccessBilling }" :aria-label="tr('作品概况')" :aria-busy="loading || (auth.canAccessBilling && costState === 'loading')">
        <article v-for="stat in stats" :key="stat.key" class="projects-summary__item" :class="`is-${stat.key}`">
          <span class="projects-summary__icon"><component :is="stat.icon" :size="23" :stroke-width="1.7" aria-hidden="true" /></span>
          <div><h2>{{ stat.label }}</h2><p :class="{ 'is-pending': (stat.key === 'runtime' && runtime.incomplete && !runtime.unit) || (stat.key === 'cost' && costState !== 'ready') }">{{ stat.value }}<small v-if="stat.unit">{{ stat.unit }}</small></p><span v-if="stat.hint">{{ stat.hint }}</span></div>
        </article>
      </section>
      <p v-if="stats.some(stat => stat.key === 'runtime') && seriesSummary?.unknown_duration_count" class="projects-page__duration-note"><Info :size="13" aria-hidden="true" />{{ tr('另有 {p0} 个视频的实际时长待确认，未使用剧本预计时长。', { p0: seriesSummary.unknown_duration_count }) }}</p>
      <div v-if="auth.canAccessBilling && costError" class="projects-page__cost-error" role="alert"><span>{{ tr('费用读取失败：{p0}', { p0: costError }) }}</span><AppButton variant="ghost" size="sm" @click="loadCosts(requestRevision)">{{ tr('重试') }}</AppButton></div>

      <section class="projects-library" :aria-label="tr('项目列表')">
        <div class="projects-library__heading"><h2>{{ tr('项目列表') }}</h2><span role="status" aria-live="polite">{{ tr('共 {p0} 个项目', { p0: projectNumber(unifiedEntries.length) }) }}</span></div>
        <div v-if="visible.length" class="projects-library__grid" :aria-busy="loading">
          <template v-for="entry in visible" :key="entry.key">
            <ProjectOverviewCard v-if="entry.kind === 'project'" :project="entry.project" :editable="editable" :export-only="auth.deploymentRole === 'platform'" :deleting="deletingIds.has(entry.project.id)" :exporting="exportsByProject.has(entry.project.id)" @download="downloadProject" @cancel-download="cancelDownload" :cost="costs.get(entry.project.id) ?? 0" :cost-state="auth.canAccessBilling ? pendingCosts.has(entry.project.id) ? 'pending' : costState : undefined" :cost-hint="costHint" @remove="remove" />
            <ErasureTaskCard v-else :task="entry.task" :editable="editable" @removed="removeLocalErasureTask" />
          </template>
        </div>
        <div v-else class="projects-page__empty">
          <span class="projects-page__empty-icon"><Search v-if="hasFilters" :size="28" aria-hidden="true" /><BookOpen v-else :size="28" aria-hidden="true" /></span>
          <h3>{{ hasFilters ? tr('没有找到匹配的项目') : tr('暂无项目') }}</h3>
          <p v-if="hasFilters || auth.deploymentRole === 'studio'">{{ hasFilters ? tr('试试其他关键词，或调整筛选条件。') : tr('从一个故事开始，逐步完成你的第一部作品。') }}</p>
          <AppButton v-if="hasFilters" variant="soft" @click="resetFilters">{{ tr('清除筛选') }}</AppButton>
          <RouterLink v-else-if="editable && auth.deploymentRole === 'studio'" to="/create/short-drama" class="projects-page__empty-link">{{ tr('前往创作') }}<ArrowRight :size="15" aria-hidden="true" /></RouterLink>
        </div>
        <AppPagination v-if="unifiedEntries.length > 12" :page="page" :page-size="pageSize" :total="unifiedEntries.length" :page-size-options="[12, 24, 48]" @page-change="page = $event" @size-change="pageSize = $event" />
      </section>
    </template>
    <div v-if="errorMessage" class="projects-page__error" role="alert"><h2>{{ tr('项目加载失败') }}</h2><p>{{ errorMessage }}</p><AppButton variant="secondary" :loading="loading" @click="load">{{ tr('重新加载') }}</AppButton></div>
    <details v-if="auth.deploymentRole === 'studio'" class="projects-support">
      <summary>{{ tr('技术支持') }}</summary>
      <AppButton variant="ghost" size="sm" :loading="exporting" @click="downloadDiagnostics">{{ tr('导出最近 100 条诊断日志') }}</AppButton>
    </details>
  </main>
</template>

<style scoped>
.projects-support { margin-top: 24px; color: var(--app-text-secondary); font-size: 12px; }
.projects-support summary { width: fit-content; padding: 5px 0; cursor: pointer; }
.projects-support summary:focus-visible { outline: 2px solid var(--app-accent); outline-offset: 2px; }

.projects-page { container: projects / inline-size; min-height: 100%; padding: 32px 30px 60px; color: var(--app-text); background: var(--app-canvas); }
.projects-page__header { display: flex; align-items: center; justify-content: space-between; gap: 20px; margin-bottom: 28px; }
.projects-page__migration-hint { margin: 8px 0 0; color: var(--app-text-secondary); font-size: 13px; line-height: 1.5; }
.projects-page__actions { display: flex; align-items: center; flex-wrap: wrap; justify-content: flex-end; gap: 8px; }
.projects-page h1 { margin: 0; font-size: clamp(26px, 2.6vw, 34px); font-weight: 700; line-height: 1.25; letter-spacing: -.035em; }
.projects-page__create { display: inline-flex; min-height: 42px; flex: 0 0 auto; align-items: center; gap: 7px; padding: 0 17px; border-radius: 11px; color: #fff; background: #5b5cf6; box-shadow: 0 5px 14px rgb(91 92 246 / 16%); font-size: 13px; font-weight: 600; transition: background-color 150ms ease; }
.projects-page__create:hover { background: #4d4ee5; }
.projects-page__create:focus-visible, .projects-page__empty-link:focus-visible { outline: 3px solid var(--app-accent); outline-offset: 3px; }
.projects-summary { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 18px; }
.projects-summary.has-cost, .projects-page__summary-skeleton.has-cost { grid-template-columns: repeat(5, minmax(0, 1fr)); }
.projects-summary__item { display: flex; min-width: 0; min-height: 119px; align-items: center; gap: 16px; padding: 21px; border: 1px solid var(--app-border); border-radius: 16px; background: var(--app-surface); box-shadow: 0 2px 10px rgb(35 39 55 / 2%); }
.projects-summary__icon { display: grid; width: 48px; height: 48px; flex: 0 0 auto; place-items: center; border-radius: 13px; color: var(--app-accent); background: var(--app-accent-soft); }
.projects-summary__item.is-chapters .projects-summary__icon { color: #2878c2; background: color-mix(in srgb, #4095e5 11%, var(--app-surface)); }
.projects-summary__item.is-assets .projects-summary__icon { color: var(--creation-success); background: color-mix(in srgb, var(--creation-success) 10%, var(--app-surface)); }
.projects-summary__item.is-runtime .projects-summary__icon { color: var(--creation-warning); background: color-mix(in srgb, var(--creation-warning) 10%, var(--app-surface)); }
.projects-summary__item > div { min-width: 0; }
.projects-summary h2 { margin: 0; color: var(--app-text-secondary); font-size: 12px; font-weight: 500; line-height: 1.4; }
.projects-summary p { margin: 7px 0 4px; font-size: clamp(23px, 2.4vw, 30px); font-weight: 700; line-height: 1.1; letter-spacing: -.03em; font-variant-numeric: tabular-nums; overflow-wrap: anywhere; }
.projects-summary small { margin-left: 4px; font-size: 13px; font-weight: 600; letter-spacing: 0; }
.projects-summary p.is-pending { font-size: clamp(16px, 1.6vw, 20px); line-height: 1.4; letter-spacing: 0; }
.projects-summary__item > div > span { color: var(--app-text-secondary); font-size: 11px; }
.projects-page__duration-note { display: flex; align-items: start; gap: 6px; margin: 12px 0 0; color: var(--app-text-secondary); font-size: 12px; line-height: 1.5; }
.projects-page__duration-note svg { flex: 0 0 auto; margin-top: 2px; }
.projects-page__cost-error { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin-top: 12px; color: var(--app-text-secondary); font-size: 12px; overflow-wrap: anywhere; }
.projects-library { margin-top: 32px; }
.projects-library__toolbar { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 18px; margin-bottom: 20px; }
.projects-library__heading { margin-bottom: 14px; display: flex; flex: 0 0 auto; align-items: baseline; gap: 12px; }
.projects-library__heading h2 { margin: 0; font-size: 19px; font-weight: 650; line-height: 1.4; }
.projects-library__heading > span { color: var(--app-text-secondary); font-size: 12px; }
.projects-library__filters { display: flex; flex: 0 1 720px; align-items: center; gap: 10px; }
.projects-search { display: flex; min-width: 150px; height: 40px; flex: 1 1 240px; align-items: center; gap: 9px; padding: 0 12px; border: 1px solid var(--app-border); border-radius: 10px; color: var(--app-text-secondary); background: var(--app-surface); }
.projects-search:focus-within { border-color: var(--app-accent); box-shadow: 0 0 0 2px var(--app-accent-soft); }
.projects-search svg { flex: 0 0 auto; }
.projects-search input { width: 100%; min-width: 0; padding: 0; border: 0; outline: none; color: var(--app-text); background: transparent; font: inherit; font-size: 12px; }
.projects-search input::-webkit-search-cancel-button { display: none; }
.projects-search button { display: grid; width: 24px; height: 24px; flex: 0 0 auto; place-items: center; padding: 0; border: 0; border-radius: 5px; color: var(--app-text-secondary); background: var(--app-surface-muted); cursor: pointer; }
.projects-search button:focus-visible { outline: 2px solid var(--app-accent); }
.projects-library__reset { white-space: nowrap; }
.projects-library__filters :deep(.app-select) { min-width: 0; flex: 0 0 124px; }
.projects-library__filters :deep(.app-select__trigger) { height: 40px; }
.project-sources { display: flex; width: fit-content; max-width: 100%; flex-wrap: wrap; gap: 2px; padding: 3px; border: 1px solid var(--app-border); border-radius: 10px; background: var(--app-surface-muted); }
.project-sources button { display: inline-flex; align-items: center; justify-content: center; gap: 5px; min-height: 34px; padding: 4px 10px; border: 0; border-radius: 7px; font: inherit; font-size: 13px; color: var(--app-text-secondary); background: transparent; cursor: pointer; }
.project-sources button:hover { color: var(--app-text); background: var(--app-surface-hover); }
.project-sources button[aria-pressed="true"] { color: var(--app-text); background: var(--app-surface); box-shadow: inset 0 0 0 1px var(--app-border-strong); font-weight: 650; }
.project-sources button:focus-visible { outline: 2px solid var(--app-accent); outline-offset: 1px; }
.projects-library__grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 18px; }
.projects-page__empty, .projects-page__error { display: grid; min-height: 285px; place-items: center; align-content: center; gap: 12px; text-align: center; }
.projects-page__empty-icon { display: grid; width: 64px; height: 64px; margin-bottom: 4px; place-items: center; border-radius: 18px; color: var(--app-text-secondary); background: var(--app-surface-muted); }
.projects-page__empty h3, .projects-page__error h2 { margin: 0; font-size: 17px; font-weight: 600; }
.projects-page__empty p, .projects-page__error p { max-width: 500px; margin: 0 0 6px; color: var(--app-text-secondary); font-size: 13px; line-height: 1.6; overflow-wrap: anywhere; }
.projects-page__empty-link { display: inline-flex; min-height: 38px; align-items: center; gap: 7px; color: var(--app-accent); font-size: 13px; font-weight: 600; }
.projects-page__summary-skeleton { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 18px; }
.projects-page__summary-skeleton span { min-height: 119px; border-radius: 16px; background: var(--app-surface-muted); }
.projects-page__loading p { padding: 35px; color: var(--app-text-secondary); font-size: 13px; text-align: center; }
.projects-sr-only { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); white-space: nowrap; }
@container projects (min-width: 1101px) {
  .projects-summary:has(.is-remakes, .is-erasures) { grid-auto-columns: minmax(0,1fr); grid-template-columns: none; grid-auto-flow: column; }
}
@container projects (max-width: 420px) {
  .project-sources { width: 100%; display: grid; grid-template-columns: repeat(2,minmax(0,1fr)); }
}
@container projects (min-width: 1800px) { .projects-library__grid { grid-template-columns: repeat(5, minmax(0, 1fr)); } }
@container projects (max-width: 1160px) { .projects-library__grid { grid-template-columns: repeat(3, minmax(0, 1fr)); } .projects-summary__item { padding: 17px; gap: 11px; } }
@container projects (max-width: 1100px) { .projects-summary.has-cost, .projects-page__summary-skeleton.has-cost { grid-template-columns: repeat(3, minmax(0, 1fr)); } }
@container projects (max-width: 870px) { .projects-library__grid, .projects-summary, .projects-summary.has-cost, .projects-page__summary-skeleton, .projects-page__summary-skeleton.has-cost { grid-template-columns: repeat(2, minmax(0, 1fr)); } .projects-library__filters { flex-basis: 100%; } }
@container projects (max-width: 560px) { .projects-library__grid { grid-template-columns: minmax(0, 1fr); } .projects-library__filters { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px; } .projects-search { grid-column: 1 / -1; } .projects-summary__item { min-height: 112px; gap: 9px; padding: 14px; } .projects-summary__icon { width: 34px; height: 34px; border-radius: 9px; } .projects-summary__icon svg { width: 19px; } .projects-summary p { font-size: 23px; } .projects-summary__item > div > span { font-size: 11px; } }
@container projects (max-width: 380px) { .projects-summary__icon { display: none; } .projects-summary__item > div > span { font-size: 11px; } }
@container projects (max-width: 560px) {
  .projects-library__filters { grid-template-columns: repeat(3,minmax(0,1fr)); }
  .projects-library__filters :deep(.app-select__trigger) { padding-inline: 7px; }
  .projects-summary, .projects-summary.has-cost { grid-template-columns: repeat(3,minmax(0,1fr)); gap: 8px; }
  .projects-summary__item { min-height: 66px; padding: 10px; border-radius: 10px; }
  .projects-summary__icon { display: none; }
  .projects-summary__item:not(.is-cost) > div > span { display: none; }
  .projects-summary p { margin: 4px 0 0; font-size: 19px; }
  .projects-library { margin-top: 20px; }
}
@media (max-width: 720px) { .projects-page { padding: 24px 16px 45px; } .projects-page__header { gap: 10px; margin-bottom: 23px; } .projects-page__create { padding: 0 12px; font-size: 12px; } }
@media (prefers-reduced-motion: reduce) { .projects-page__create { transition: none; } }
</style>
