<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import {
  Activity,
  AlertCircle,
  BarChart3,
  Check,
  ChevronRight,
  Clapperboard,
  Clock,
  Coins,
  Copy,
  Download,
  Eye,
  Film,
  FilterX,
  Image as ImageIcon,
  Layers,
  PieChart,
  Play,
  RefreshCw,
  Search,
  Sparkles,
  Type,
  Volume2,
  Wallet,
  X,
} from 'lucide-vue-next'
import { RouterLink } from 'vue-router'
import AppButton from '@/components/AppButton.vue'
import AppDateRangeFilter from '@/components/AppDateRangeFilter.vue'
import AppSelect from '@/components/AppSelect.vue'
import AppPagination from '@/components/AppPagination.vue'
import BillingRecordDetails from '@/features/billing/BillingRecordDetails.vue'
import BillingMediaDetailModal from '@/features/billing/BillingMediaDetailModal.vue'
import { api, mediaUrl } from '@/api'
import { tr } from '@/i18n'
import { costSourceLabel, money, recordCost, recordStatus, recordStatusHint, usageLabel } from '@/features/billing/recordDisplay'
import { useAuthStore } from '@/features/auth/authStore'
import { notice } from '@/shared/notice'
import type { BillingProject, BillingQueryFilters, BillingRecord, BillingSummary } from '@/types'

const summary = ref<BillingSummary | null>(null)
const projects = ref<BillingProject[]>([])
const records = ref<BillingRecord[]>([])
const totalRecords = ref(0)
const initialLoading = ref(true)
const fetching = ref(false)
const exportingCsv = ref(false)
const page = ref(1)
const pageSize = ref(20)

// Filter state
const selectedProjectId = ref('all')
const timePreset = ref<'all' | '7' | '30' | '90' | 'custom'>('all')
const customStartDate = ref('')
const customEndDate = ref('')
const selectedModality = ref('all')
const selectedGroup = ref('all')
const selectedModel = ref('all')
const selectedStatus = ref('all')
const keywordInput = ref('')
const debouncedKeyword = ref('')

// Chart interactive state
const trendMetric = ref<'cost' | 'count'>('cost')
const distributionDim = ref<'modality' | 'group' | 'model'>('modality')
const hoveredTrendIdx = ref<number | null>(null)

// Table & Modal state
const expandedRecordId = ref<number | null>(null)
const activeModalRecord = ref<BillingRecord | null>(null)
const copiedTaskId = ref<number | null>(null)
const settlementRevision = ref(0)

let requestRevision = 0
let settlementRefreshing = false
let projectsLoaded = false
let keywordTimer: ReturnType<typeof setTimeout> | undefined

const auth = useAuthStore()
const platformConsole = computed(() => auth.deploymentRole === 'platform')
const showSourceColumn = computed(() => auth.enabled === true)
const tableColspan = computed(() => (showSourceColumn.value ? 9 : 8))

const teamBalanceText = computed(() => {
  const bal = auth.membership?.team_balance
  if (bal === null || bal === undefined) return ''
  const num = Number(bal)
  return Number.isFinite(num) ? `¥${num.toFixed(2)}` : ''
})

const MODALITY_COLORS: Record<string, string> = {
  video: '#7c3aed',
  image: '#0ea5e9',
  text: '#10b981',
  media_processing: '#f59e0b',
  remove_watermark: '#ec4899',
  remove_subtitles: '#f97316',
  asr: '#6366f1',
  voice_design: '#14b8a6',
  audio_enhancement: '#06b6d4',
  drama_dubbing: '#2563eb',
}

const GROUP_PALETTE = ['#6366f1', '#8b5cf6', '#0ea5e9', '#10b981', '#f59e0b', '#ec4899', '#14b8a6', '#f97316']

const billingTypeLabel = (value: string) =>
  ({
    get text() { return tr('文本') },
    get image() { return tr('生图') },
    get video() { return tr('视频') },
    get media_processing() { return tr('画质增强') },
    get asr() { return tr('语音识别') },
    get voice_design() { return tr('音色设计') },
    get remove_watermark() { return tr('AI去水印') },
    get remove_subtitles() { return tr('AI去字幕') },
    get audio_enhancement() { return tr('音频增强') },
    get drama_dubbing() { return tr('短剧出海') },
  }[value] || value)

const taskTypeLabel = (value: number) =>
  ({
    get 1() { return tr('提取') },
    get 2() { return tr('参考图') },
    get 3() { return tr('分镜') },
    get 4() { return tr('视频') },
    get 5() { return tr('项目分析') },
    get 6() { return tr('重制') },
    get 7() { return tr('创作助手') },
    get 8() { return tr('画质增强') },
    get 9() { return tr('语音识别') },
    get 12() { return tr('音色设计') },
    get 13() { return tr('AI去水印') },
    get 14() { return tr('AI去字幕') },
    get 15() { return tr('音频质感增强') },
    get 16() { return tr('短剧出海翻译') },
  }[value] || tr('任务 {p0}', { p0: value }))

const modalityPills = computed(() => [
  { value: 'all', label: tr('全部类型') },
  { value: 'video', label: tr('视频模型') },
  { value: 'image', label: tr('生图模型') },
  { value: 'text', label: tr('文本模型') },
  { value: 'media_processing', label: tr('画质增强') },
  { value: 'audio_enhancement', label: tr('音频增强') },
  { value: 'drama_dubbing', label: tr('短剧出海') },
  { value: 'erasure', label: tr('去水印 / 去字幕') },
  { value: 'audio', label: tr('语音 / 音色') },
])

const statusOptions = computed(() => [
  { value: 'all', label: tr('全部状态') },
  { value: 'completed', label: tr('已完成') },
  { value: 'running', label: tr('处理中') },
  { value: 'failed', label: tr('失败 / 取消') },
  { value: 'pending_settlement', label: tr('费用待结算') },
])

const projectOptions = computed(() => [
  { value: 'all', get label() { return tr('全部项目') } },
  ...projects.value.map(item => ({ value: String(item.novel_id), label: item.novel_name })),
])

const groupOptions = computed(() => [
  { value: 'all', label: tr('全部渠道分组') },
  ...(summary.value?.available_groups ?? []).map(g => ({
    value: g.group_key,
    label: `${g.group_name} (${g.count})`,
  })),
])

const modelOptions = computed(() => [
  { value: 'all', label: tr('全部模型') },
  ...(summary.value?.available_models ?? []).map(m => ({ value: m, label: m })),
])

const selectedProject = computed(
  () => projects.value.find(item => String(item.novel_id) === selectedProjectId.value) || null,
)

const hasExtraFilters = computed(() =>
  Boolean(
    timePreset.value !== 'all'
    || selectedModality.value !== 'all'
    || selectedGroup.value !== 'all'
    || selectedModel.value !== 'all'
    || selectedStatus.value !== 'all'
    || debouncedKeyword.value.trim(),
  ),
)

const activeFilterCount = computed(() => {
  let count = 0
  if (selectedProjectId.value !== 'all') count += 1
  if (timePreset.value !== 'all') count += 1
  if (selectedModality.value !== 'all') count += 1
  if (selectedGroup.value !== 'all') count += 1
  if (selectedModel.value !== 'all') count += 1
  if (selectedStatus.value !== 'all') count += 1
  if (debouncedKeyword.value.trim()) count += 1
  return count
})

const billingBreakdown = computed(() => {
  const costMap: Record<string, number> = {
    text: 0,
    image: 0,
    video: 0,
    media_processing: 0,
    remove_watermark: 0,
    remove_subtitles: 0,
    audio_enhancement: 0,
    drama_dubbing: 0,
    asr: 0,
    voice_design: 0,
  }
  const countMap: Record<string, number> = { ...costMap }
  for (const item of summary.value?.by_billing_type ?? []) {
    costMap[item.billing_type] = item.cost
    countMap[item.billing_type] = item.record_count ?? 0
  }
  const videoTotal =
    (costMap.video || 0)
    + (costMap.media_processing || 0)
    + (costMap.remove_watermark || 0)
    + (costMap.remove_subtitles || 0)
    + (costMap.audio_enhancement || 0)
    + (costMap.drama_dubbing || 0)
  const videoCount =
    (countMap.video || 0)
    + (countMap.media_processing || 0)
    + (countMap.remove_watermark || 0)
    + (countMap.remove_subtitles || 0)
    + (countMap.audio_enhancement || 0)
    + (countMap.drama_dubbing || 0)
  const total = summary.value?.total_cost || 0
  const pct = (val: number) => (total > 0 ? Math.min(100, Math.round((val / total) * 1000) / 10) : 0)

  return {
    textCost: costMap.text || 0,
    textCount: countMap.text || 0,
    textPct: pct(costMap.text || 0),
    imageCost: costMap.image || 0,
    imageCount: countMap.image || 0,
    imagePct: pct(costMap.image || 0),
    videoCost: videoTotal,
    videoCount,
    videoPct: pct(videoTotal),
    pureVideoCost: costMap.video || 0,
    enhanceCost: costMap.media_processing || 0,
  }
})

const completionRateText = computed(() => {
  const total = summary.value?.total_records ?? 0
  const done = summary.value?.completed_records ?? 0
  if (!total || summary.value?.completed_records === undefined) return ''
  return `${Math.round((done / total) * 100)}%`
})

// ==================== Daily Trend Chart Computations ====================
const trendPoints = computed(() => {
  const raw = summary.value?.daily_trend ?? []
  return raw.slice(-31)
})

const trendMax = computed(() => {
  if (!trendPoints.value.length) return 1
  const values = trendPoints.value.map(pt =>
    trendMetric.value === 'cost' ? pt.cost : (pt.count ?? 0),
  )
  return Math.max(0.0001, ...values)
})

const trendYTicks = computed(() => {
  const m = trendMax.value
  return [m, m * 0.75, m * 0.5, m * 0.25, 0]
})

function formatAxisTick(val: number): string {
  if (trendMetric.value === 'count') return String(Math.round(val))
  if (val === 0) return '¥0'
  if (val >= 10) return `¥${val.toFixed(1)}`
  if (val >= 0.1) return `¥${val.toFixed(2)}`
  return `¥${val.toFixed(4)}`
}

function formatShortDate(iso: string): string {
  if (!iso) return ''
  const parts = iso.split('-')
  return parts.length >= 3 ? `${parts[1]}-${parts[2]}` : iso
}

const MAX_DENSE_TREND_TICKS = 8

const trendVisibleTickSet = computed(() => {
  const total = trendPoints.value.length
  const indices = new Set<number>()
  if (total <= 0) return indices
  if (total <= 9) {
    for (let i = 0; i < total; i += 1) indices.add(i)
    return indices
  }
  const last = total - 1
  const step = Math.max(2, Math.ceil(last / (MAX_DENSE_TREND_TICKS - 1)))
  const minTailGap = Math.max(2, Math.floor(step * 0.65))
  indices.add(0)
  for (let i = step; i < last; i += step) {
    if (last - i >= minTailGap) {
      indices.add(i)
    }
  }
  indices.add(last)
  return indices
})

function isTrendDateLabelVisible(idx: number): boolean {
  const total = trendPoints.value.length
  const hovered = hoveredTrendIdx.value
  if (hovered === idx) return true
  if (!trendVisibleTickSet.value.has(idx)) return false
  if (hovered !== null && total > 9 && Math.abs(idx - hovered) <= 1) {
    return false
  }
  return true
}

function trendSegmentHeights(pt: NonNullable<BillingSummary['daily_trend']>[number]) {
  const maxVal = trendMax.value
  if (trendMetric.value === 'count') {
    const h = Math.min(100, ((pt.count ?? 0) / maxVal) * 100)
    return { totalPct: h, video: 100, image: 0, text: 0, other: 0, isStacked: false }
  }
  const total = pt.cost || 0
  const totalPct = Math.min(100, (total / maxVal) * 100)
  const v = pt.video_cost ?? 0
  const img = pt.image_cost ?? 0
  const txt = pt.text_cost ?? 0
  const oth = pt.other_cost ?? 0
  const sumSeg = v + img + txt + oth
  if (sumSeg <= 0) {
    return { totalPct, video: 100, image: 0, text: 0, other: 0, isStacked: false }
  }
  return {
    totalPct,
    video: (v / sumSeg) * 100,
    image: (img / sumSeg) * 100,
    text: (txt / sumSeg) * 100,
    other: (oth / sumSeg) * 100,
    isStacked: true,
  }
}

// ==================== Donut & Ranking Distribution Computations ====================
interface DistributionItem {
  key: string
  label: string
  subLabel?: string
  cost: number
  count: number
  percent: number
  color: string
  active: boolean
}

const distributionItems = computed<DistributionItem[]>(() => {
  if (!summary.value) return []
  const totalCost = summary.value.total_cost || 0

  if (distributionDim.value === 'group') {
    const groups = summary.value.by_group ?? []
    const denom = groups.reduce((acc, item) => acc + item.cost, 0) || totalCost || 1
    return groups.slice(0, 8).map((g, idx) => {
      const filterVal = g.group_name === '自有 / 未分组模型' ? '__ungrouped__' : g.group_name
      return {
        key: filterVal,
        label: g.group_name,
        cost: g.cost,
        count: g.record_count,
        percent: denom > 0 && g.cost > 0 ? Math.round((g.cost / denom) * 1000) / 10 : 0,
        color: GROUP_PALETTE[idx % GROUP_PALETTE.length]!,
        active: selectedGroup.value === filterVal,
      }
    })
  }

  if (distributionDim.value === 'model') {
    const models = summary.value.by_model ?? []
    const denom = models.reduce((acc, item) => acc + item.cost, 0) || totalCost || 1
    return models.slice(0, 8).map((m, idx) => ({
      key: m.model,
      label: m.model,
      subLabel: m.group_name || (m.billing_type ? billingTypeLabel(m.billing_type) : undefined),
      cost: m.cost,
      count: m.record_count ?? 1,
      percent: denom > 0 && m.cost > 0 ? Math.round((m.cost / denom) * 1000) / 10 : 0,
      color: GROUP_PALETTE[idx % GROUP_PALETTE.length]!,
      active: selectedModel.value === m.model,
    }))
  }

  const types = summary.value.by_billing_type ?? []
  const denom = types.reduce((acc, item) => acc + item.cost, 0) || totalCost || 1
  return types
    .slice()
    .sort((a, b) => b.cost - a.cost)
    .map((t, idx) => ({
      key: t.billing_type,
      label: billingTypeLabel(t.billing_type),
      cost: t.cost,
      count: t.record_count ?? 0,
      percent: denom > 0 && t.cost > 0 ? Math.round((t.cost / denom) * 1000) / 10 : 0,
      color: MODALITY_COLORS[t.billing_type] || GROUP_PALETTE[idx % GROUP_PALETTE.length]!,
      active: selectedModality.value === t.billing_type,
    }))
})

const DONUT_CIRCUMFERENCE = 2 * Math.PI * 46
const donutSlices = computed(() => {
  let offset = 0
  return distributionItems.value
    .filter(item => item.percent > 0)
    .map(item => {
      const length = (item.percent / 100) * DONUT_CIRCUMFERENCE
      const slice = {
        key: item.key,
        color: item.color,
        length: Math.max(0, length),
        offset,
        active: item.active,
      }
      offset += length
      return slice
    })
})

function handleDistributionClick(item: DistributionItem) {
  page.value = 1
  if (distributionDim.value === 'modality') {
    selectedModality.value = selectedModality.value === item.key ? 'all' : item.key
  } else if (distributionDim.value === 'group') {
    selectedGroup.value = selectedGroup.value === item.key ? 'all' : item.key
  } else {
    selectedModel.value = selectedModel.value === item.key ? 'all' : item.key
  }
  void load()
}

function toggleQuickModality(mod: string) {
  selectedModality.value = selectedModality.value === mod ? 'all' : mod
  page.value = 1
  void load()
}

// ==================== Helpers & Formatting ====================
function recordDiscount(item: BillingRecord): number {
  if (item.settlement_status && item.settlement_status !== 'legacy') return 1
  if (item.record_kind === 'agent_conversation') return 1
  const snapshot = item.pricing_snapshot as Record<string, unknown> | null | undefined
  const raw = snapshot?.discount
  const value = Number(raw)
  return Number.isFinite(value) && value > 0 && value !== 1 ? value : 1
}

function discountText(discount: number): string {
  if (discount < 1) return tr('{p0}折', { p0: Math.round(discount * 100) / 10 })
  return `${discount}×`
}

const projectName = (novelId: number) =>
  novelId === 0
    ? tr('平台 API 调用')
    : projects.value.find(item => item.novel_id === novelId)?.novel_name || tr('项目 {p0}', { p0: novelId })

function formatDuration(seconds: number | null | undefined): string {
  if (seconds == null) return '—'
  if (seconds < 1) return tr('{p0} 毫秒', { p0: Math.round(seconds * 1000) })
  if (seconds < 60) return tr('{p0} 秒', { p0: seconds.toFixed(1) })
  const rounded = Math.round(seconds)
  return tr('{p0} 分 {p1} 秒', { p0: Math.floor(rounded / 60), p1: rounded % 60 })
}

function fullTaskId(item: BillingRecord): string {
  if (item.task_display_id) return item.task_display_id
  if (item.ai_task_id) return item.ai_task_id
  if (item.record_kind === 'agent_conversation' && item.conversation_id) return `conv-${item.conversation_id}`
  if (item.video_id) return `video-${item.video_id}`
  return `rec-${item.id}`
}

function shortTaskId(item: BillingRecord): string {
  const full = fullTaskId(item)
  if (full.length <= 13) return `#${full}`
  return `#${full.slice(0, 8)}…${full.slice(-4)}`
}

function submittedTimeText(item: BillingRecord): string {
  return item.submitted_at || item.created_at || '—'
}

function finishedTimeText(item: BillingRecord): string {
  if (item.finished_at) return item.finished_at
  if (item.record_kind === 'agent_conversation') {
    if (item.statuses?.some(st => [1, 2, 6].includes(st))) return tr('进行中…')
    return item.updated_at || item.created_at || '—'
  }
  if ([1, 2, 6].includes(item.status)) return tr('执行中…')
  return item.updated_at || item.created_at || '—'
}

function itemProgress(item: BillingRecord): number {
  if (typeof item.progress === 'number') return Math.max(0, Math.min(100, item.progress))
  if (item.record_kind === 'agent_conversation') {
    return item.statuses?.some(st => [1, 2, 6].includes(st)) ? 55 : 100
  }
  if (item.status === 3) return 100
  if ([1, 2, 6].includes(item.status)) return 45
  return 0
}

function statusTone(item: BillingRecord): 'ok' | 'run' | 'warn' | 'err' {
  if (item.settlement_status === 'pending' || item.settlement_status === 'review') return 'warn'
  if (item.billing_type === 'media_processing' && item.usage?.missing_usage) return 'warn'
  if (item.record_kind === 'agent_conversation') {
    if (item.statuses?.some(st => [1, 2, 6].includes(st))) return 'run'
    if (item.statuses?.includes(4)) return 'warn'
    return 'ok'
  }
  if (item.status === 3) return 'ok'
  if ([1, 2, 6].includes(item.status)) return 'run'
  return 'err'
}

async function copyRowTaskId(item: BillingRecord) {
  try {
    await navigator.clipboard.writeText(fullTaskId(item))
    copiedTaskId.value = item.id
    setTimeout(() => {
      if (copiedTaskId.value === item.id) copiedTaskId.value = null
    }, 1500)
  } catch {
    // ignore clipboard errors
  }
}

function openRecordModal(item: BillingRecord) {
  activeModalRecord.value = item
}

// ==================== Query & Data Loading ====================
function currentNovelId(): number | undefined {
  return selectedProjectId.value === 'all' ? undefined : Number(selectedProjectId.value)
}

function buildFilterParams(): BillingQueryFilters {
  const params: BillingQueryFilters = {
    novel_id: currentNovelId(),
  }
  if (timePreset.value === 'custom') {
    if (customStartDate.value) params.start_date = customStartDate.value
    if (customEndDate.value) params.end_date = customEndDate.value
  } else if (timePreset.value !== 'all') {
    params.recent_days = Number(timePreset.value)
  }
  if (selectedModality.value !== 'all') params.modality = selectedModality.value
  if (selectedGroup.value !== 'all') params.group_name = selectedGroup.value
  if (selectedModel.value !== 'all') params.model_filter = selectedModel.value
  if (selectedStatus.value !== 'all') params.status_filter = selectedStatus.value
  if (debouncedKeyword.value.trim()) params.keyword = debouncedKeyword.value.trim()
  return params
}

async function load(background = false, forceProjects = false) {
  if (background && settlementRefreshing) return
  if (background) settlementRefreshing = true
  const revision = ++requestRevision
  if (!background) {
    expandedRecordId.value = null
    fetching.value = true
  }
  try {
    const filterParams = buildFilterParams()
    const summaryArg = hasExtraFilters.value ? filterParams : filterParams.novel_id
    const needProjects = forceProjects || !projectsLoaded
    const [summaryResponse, projectsResponse, recordsResponse] = await Promise.all([
      api.billingSummary(summaryArg),
      needProjects ? api.billingProjects(1, 100) : Promise.resolve({ data: { items: projects.value } }),
      api.billingRecords({ ...filterParams, page: page.value, page_size: pageSize.value }),
    ])
    if (revision !== requestRevision) return
    summary.value = summaryResponse.data
    if (needProjects) {
      projects.value = projectsResponse.data.items
      projectsLoaded = true
    }
    records.value = recordsResponse.data.items
    totalRecords.value = recordsResponse.data.pagination.total
    if (activeModalRecord.value) {
      const updated = recordsResponse.data.items.find(r => r.id === activeModalRecord.value?.id)
      if (updated) activeModalRecord.value = updated
    }
    if (background) settlementRevision.value += 1
  } catch (error) {
    if (revision === requestRevision && !background) notice.error((error as Error).message)
  } finally {
    if (background) settlementRefreshing = false
    if (revision === requestRevision) {
      initialLoading.value = false
      fetching.value = false
    }
  }
}

async function loadRecords() {
  const revision = ++requestRevision
  expandedRecordId.value = null
  fetching.value = true
  try {
    const filterParams = buildFilterParams()
    const response = await api.billingRecords({ ...filterParams, page: page.value, page_size: pageSize.value })
    if (revision !== requestRevision) return
    records.value = response.data.items
    totalRecords.value = response.data.pagination.total
  } catch (error) {
    if (revision === requestRevision) notice.error((error as Error).message)
  } finally {
    if (revision === requestRevision) fetching.value = false
  }
}

function selectProject(novelId: string) {
  selectedProjectId.value = novelId
  page.value = 1
  void load()
}

function selectTimePreset(preset: 'all' | '7' | '30' | '90') {
  timePreset.value = preset
  customStartDate.value = ''
  customEndDate.value = ''
  page.value = 1
  void load()
}

function onCustomDateRangeChange(next: { startDate: string; endDate: string }) {
  customStartDate.value = next.startDate
  customEndDate.value = next.endDate
  timePreset.value = next.startDate || next.endDate ? 'custom' : 'all'
  page.value = 1
  void load()
}

function resetAllFilters() {
  selectedProjectId.value = 'all'
  timePreset.value = 'all'
  customStartDate.value = ''
  customEndDate.value = ''
  selectedModality.value = 'all'
  selectedGroup.value = 'all'
  selectedModel.value = 'all'
  selectedStatus.value = 'all'
  keywordInput.value = ''
  debouncedKeyword.value = ''
  page.value = 1
  void load()
}

function changePage(next: number) {
  page.value = next
  void loadRecords()
}

function changePageSize(next: number) {
  pageSize.value = next
  page.value = 1
  void loadRecords()
}

watch(keywordInput, val => {
  clearTimeout(keywordTimer)
  keywordTimer = setTimeout(() => {
    if (debouncedKeyword.value !== val.trim()) {
      debouncedKeyword.value = val.trim()
      page.value = 1
      void load()
    }
  }, 220)
})

function onFilterSelectChange() {
  page.value = 1
  void load()
}

async function handleExportCsv() {
  if (exportingCsv.value || totalRecords.value <= 0) return
  exportingCsv.value = true
  try {
    await api.exportBillingRecords(buildFilterParams())
    notice.success(tr('成本明细已导出'))
  } catch (error) {
    notice.error(error instanceof Error ? error.message : tr('导出失败'))
  } finally {
    exportingCsv.value = false
  }
}

onMounted(() => {
  void load()
})

const settlementRefresh = setInterval(() => {
  if (
    !document.hidden
    && !fetching.value
    && (
      summary.value?.pending_records
      || summary.value?.running_records
      || records.value.some(row => ['pending', 'review'].includes(row.settlement_status || '') || [1, 2, 6].includes(row.status))
    )
  ) {
    void load(true)
  }
}, 5000)

onUnmounted(() => {
  ++requestRevision
  clearTimeout(keywordTimer)
  clearInterval(settlementRefresh)
})
</script>

<template>
  <main class="billing-page" :class="{ 'is-platform-console': platformConsole }">
    <!-- ==================== HEADER ==================== -->
    <header class="billing-header">
      <div class="billing-header__titles">
        <span v-if="!platformConsole" class="billing-eyebrow">COST &amp; USAGE ANALYTICS</span>
        <h1>{{ platformConsole ? tr('消费记录') : tr('成本看板') }}</h1>
        <p>
          {{
            platformConsole
              ? tr('查看 API 调用费用与实际扣款记录。')
              : tr('洞察短剧项目的模型花费结构、渠道分组效率，并可直连预览每次生图与视频成片。')
          }}
        </p>
      </div>

      <div class="billing-header-actions">
        <!-- Time Range Segmented Pills -->
        <div class="time-range-pills" role="group" :aria-label="tr('统计时间范围')">
          <button
            v-for="item in ([
              { key: 'all', label: tr('全部') },
              { key: '7', label: tr('近7天') },
              { key: '30', label: tr('近30天') },
              { key: '90', label: tr('近90天') },
            ] as const)"
            :key="item.key"
            type="button"
            class="time-pill-btn"
            :class="{ 'is-active': timePreset === item.key }"
            @click="selectTimePreset(item.key)"
          >
            {{ item.label }}
          </button>
        </div>

        <AppDateRangeFilter
          :model-value="{ startDate: customStartDate, endDate: customEndDate }"
          density="compact"
          :aria-label="tr('自定义日期区间')"
          @update:model-value="onCustomDateRangeChange"
        />

        <AppSelect
          v-model="selectedProjectId"
          class="billing-project-filter"
          :options="projectOptions"
          :ariaLabel="tr('按项目过滤成本看板')"
          searchable
          @update:model-value="selectProject"
        />

        <AppButton
          variant="secondary"
          size="sm"
          type="button"
          :loading="fetching && !initialLoading"
          :aria-label="tr('刷新')"
          @click="load(false, true)"
        >
          <RefreshCw :size="14" aria-hidden="true" />{{ tr('刷新') }}
        </AppButton>

        <AppButton
          variant="primary"
          size="sm"
          type="button"
          data-test="export-cost-csv"
          :loading="exportingCsv"
          :disabled="initialLoading || totalRecords <= 0"
          @click="handleExportCsv"
        >
          <Download :size="14" aria-hidden="true" />{{ tr('导出明细') }}
        </AppButton>
      </div>
    </header>

    <!-- ==================== SKELETON ON INITIAL LOAD ==================== -->
    <div v-if="initialLoading" class="billing-skeleton-stage" role="status">
      <span class="sr-only">{{ tr('正在读取成本数据…') }}</span>
      <div class="summary-grid">
        <div v-for="n in 5" :key="n" class="stat-card is-skeleton">
          <div class="sk-line sk-w40" />
          <div class="sk-line sk-h28 sk-w70" />
          <div class="sk-line sk-w55" />
        </div>
      </div>
      <div class="analytics-grid">
        <div class="analytics-card is-skeleton"><div class="sk-chart-box" /></div>
        <div class="analytics-card is-skeleton"><div class="sk-chart-box" /></div>
      </div>
      <div class="table-card is-skeleton">
        <div v-for="r in 5" :key="r" class="sk-row-line" />
      </div>
    </div>

    <!-- ==================== MAIN COST & USAGE STUDIO ==================== -->
    <template v-else>
      <div class="billing-content-stage" :class="{ 'is-fetching': fetching }">
        <!-- 1. HERO KPI STRIP -->
        <section class="summary-grid" :aria-label="tr('成本汇总')">
          <article class="stat-card is-primary">
            <div class="stat-card__top">
              <span class="stat-label"><Coins :size="15" />{{ tr('总成本') }}</span>
              <span v-if="summary?.pending_records" class="stat-live-pill">
                {{ tr('{p0} 笔结算中', { p0: summary.pending_records }) }}
              </span>
            </div>
            <strong class="stat-value">{{ money(summary?.total_cost ?? 0) }}</strong>
            <small class="stat-sub">{{ selectedProject ? selectedProject.novel_name : tr('全部项目累计') }}</small>
            <div v-if="teamBalanceText" class="stat-balance-row">
              <span><Wallet :size="12" />{{ tr('当前余额') }} <b>{{ teamBalanceText }}</b></span>
              <RouterLink to="/orders" class="stat-recharge-link">{{ tr('充值') }} →</RouterLink>
            </div>
          </article>

          <article
            class="stat-card is-video is-clickable"
            :class="{ 'is-active-filter': selectedModality === 'video' }"
            role="button"
            tabindex="0"
            @click="toggleQuickModality('video')"
            @keydown.enter.prevent="toggleQuickModality('video')"
          >
            <div class="stat-card__top">
              <span class="stat-label"><Clapperboard :size="15" />{{ tr('视频与后期') }}</span>
              <span class="stat-pct">{{ billingBreakdown.videoPct }}%</span>
            </div>
            <strong class="stat-value">{{ money(billingBreakdown.videoCost) }}</strong>
            <div class="stat-meter"><i :style="{ width: `${billingBreakdown.videoPct}%` }" /></div>
            <small class="stat-sub">
              {{ tr('{p0} 次视频 / 增强 / 去字幕', { p0: billingBreakdown.videoCount }) }}
            </small>
          </article>

          <article
            class="stat-card is-image is-clickable"
            :class="{ 'is-active-filter': selectedModality === 'image' }"
            role="button"
            tabindex="0"
            @click="toggleQuickModality('image')"
            @keydown.enter.prevent="toggleQuickModality('image')"
          >
            <div class="stat-card__top">
              <span class="stat-label"><ImageIcon :size="15" />{{ tr('生图与分镜') }}</span>
              <span class="stat-pct">{{ billingBreakdown.imagePct }}%</span>
            </div>
            <strong class="stat-value">{{ money(billingBreakdown.imageCost) }}</strong>
            <div class="stat-meter"><i :style="{ width: `${billingBreakdown.imagePct}%` }" /></div>
            <small class="stat-sub">{{ tr('{p0} 次角色 / 场景 / 分镜生图', { p0: billingBreakdown.imageCount }) }}</small>
          </article>

          <article
            class="stat-card is-text is-clickable"
            :class="{ 'is-active-filter': selectedModality === 'text' }"
            role="button"
            tabindex="0"
            @click="toggleQuickModality('text')"
            @keydown.enter.prevent="toggleQuickModality('text')"
          >
            <div class="stat-card__top">
              <span class="stat-label"><Type :size="15" />{{ tr('文本与智能体') }}</span>
              <span class="stat-pct">{{ billingBreakdown.textPct }}%</span>
            </div>
            <strong class="stat-value">{{ money(billingBreakdown.textCost) }}</strong>
            <div class="stat-meter"><i :style="{ width: `${billingBreakdown.textPct}%` }" /></div>
            <small class="stat-sub">{{ tr('{p0} 次剧本理解 / 创作助手', { p0: billingBreakdown.textCount }) }}</small>
          </article>

          <article class="stat-card is-efficiency">
            <div class="stat-card__top">
              <span class="stat-label"><Activity :size="15" />{{ tr('计费记录') }}</span>
              <span v-if="completionRateText" class="stat-rate-badge">{{ completionRateText }} {{ tr('完成') }}</span>
            </div>
            <strong class="stat-value">{{ (summary?.total_records ?? 0).toLocaleString() }}</strong>
            <small class="stat-sub">
              {{ tr('平均耗时') }} <b>{{ formatDuration(summary?.avg_duration_seconds) }}</b>
              <template v-if="summary?.running_records"> · {{ summary.running_records }} {{ tr('进行中') }}</template>
            </small>
          </article>
        </section>

        <!-- 2. INTERACTIVE ANALYTICS CHARTS -->
        <section class="analytics-grid" :aria-label="tr('成本图表分析')">
          <!-- Left: Daily Cost & Call Trend -->
          <article class="analytics-card">
            <header class="analytics-card__header">
              <div class="analytics-card__title">
                <BarChart3 :size="16" class="analytics-icon" />
                <div>
                  <h2>{{ tr('每日费用与调用趋势') }}</h2>
                  <p>{{ tr('按自然日追踪不同模态模型的花费波动与并发调用频次') }}</p>
                </div>
              </div>
              <div class="segmented-switch" role="group">
                <button
                  type="button"
                  :class="{ 'is-active': trendMetric === 'cost' }"
                  @click="trendMetric = 'cost'"
                >
                  {{ tr('消费金额') }}
                </button>
                <button
                  type="button"
                  :class="{ 'is-active': trendMetric === 'count' }"
                  @click="trendMetric = 'count'"
                >
                  {{ tr('调用次数') }}
                </button>
              </div>
            </header>

            <div v-if="trendMetric === 'cost'" class="trend-legend">
              <span><i style="background:#7c3aed" />{{ tr('视频') }}</span>
              <span><i style="background:#0ea5e9" />{{ tr('生图') }}</span>
              <span><i style="background:#10b981" />{{ tr('文本') }}</span>
              <span><i style="background:#f59e0b" />{{ tr('增强 / 去字幕 / 语音') }}</span>
            </div>

            <div v-if="trendPoints.length" class="trend-chart-wrap">
              <div class="trend-y-axis" aria-hidden="true">
                <span v-for="(tick, idx) in trendYTicks" :key="idx">{{ formatAxisTick(tick) }}</span>
              </div>

              <div class="trend-stage">
                <div class="trend-gridlines" aria-hidden="true">
                  <div v-for="n in 5" :key="n" class="trend-gridline" />
                </div>

                <div class="trend-bars">
                  <div
                    v-for="(pt, idx) in trendPoints"
                    :key="pt.date"
                    class="trend-bar-col"
                    :style="{ '--col-idx': idx }"
                    tabindex="0"
                    @mouseenter="hoveredTrendIdx = idx"
                    @mouseleave="hoveredTrendIdx = null"
                    @focus="hoveredTrendIdx = idx"
                    @blur="hoveredTrendIdx = null"
                  >
                    <div class="trend-bar-track">
                      <div
                        class="trend-bar-stack"
                        :style="{ height: `${Math.max(pt.cost > 0 || (pt.count ?? 0) > 0 ? 4 : 0, trendSegmentHeights(pt).totalPct)}%` }"
                      >
                        <template v-if="trendSegmentHeights(pt).isStacked">
                          <span class="seg-other" :style="{ height: `${trendSegmentHeights(pt).other}%` }" />
                          <span class="seg-text" :style="{ height: `${trendSegmentHeights(pt).text}%` }" />
                          <span class="seg-image" :style="{ height: `${trendSegmentHeights(pt).image}%` }" />
                          <span class="seg-video" :style="{ height: `${trendSegmentHeights(pt).video}%` }" />
                        </template>
                        <span v-else class="seg-single" style="height: 100%" />
                      </div>
                    </div>
                    <span
                      class="trend-x-label"
                      :class="{
                        'is-visible': isTrendDateLabelVisible(idx),
                        'is-hovered': hoveredTrendIdx === idx,
                        'is-edge-start': trendPoints.length > 9 && idx === 0,
                        'is-edge-end': trendPoints.length > 9 && idx === trendPoints.length - 1,
                      }"
                    >
                      {{ isTrendDateLabelVisible(idx) ? formatShortDate(pt.date) : '' }}
                    </span>

                    <!-- Hover Tooltip -->
                    <div v-if="hoveredTrendIdx === idx" class="trend-tooltip" role="tooltip">
                      <strong>{{ pt.date }}</strong>
                      <div>{{ tr('当日总计') }}: <b>{{ money(pt.cost) }}</b></div>
                      <div v-if="pt.count != null">{{ tr('调用次数') }}: <b>{{ pt.count }} {{ tr('次') }}</b></div>
                      <template v-if="trendMetric === 'cost' && pt.cost > 0">
                        <small v-if="pt.video_cost">{{ tr('视频') }}: {{ money(pt.video_cost) }}</small>
                        <small v-if="pt.image_cost">{{ tr('生图') }}: {{ money(pt.image_cost) }}</small>
                        <small v-if="pt.text_cost">{{ tr('文本') }}: {{ money(pt.text_cost) }}</small>
                        <small v-if="pt.other_cost">{{ tr('后期/语音') }}: {{ money(pt.other_cost) }}</small>
                      </template>
                    </div>
                  </div>
                </div>
              </div>
            </div>
            <div v-else class="chart-empty-state">
              <BarChart3 :size="22" />
              <span>{{ tr('当前筛选范围内暂无按日消费趋势数据') }}</span>
            </div>
          </article>

          <!-- Right: Modality / Channel Group / Top Model Distribution -->
          <article class="analytics-card">
            <header class="analytics-card__header">
              <div class="analytics-card__title">
                <PieChart :size="16" class="analytics-icon" />
                <div>
                  <h2>{{ tr('费用结构与分组排行') }}</h2>
                  <p>{{ tr('点击任意类型、渠道分组或模型即可联动筛选下方任务流水') }}</p>
                </div>
              </div>
              <div class="segmented-switch" role="group">
                <button
                  type="button"
                  :class="{ 'is-active': distributionDim === 'modality' }"
                  @click="distributionDim = 'modality'"
                >
                  {{ tr('按类型') }}
                </button>
                <button
                  type="button"
                  :class="{ 'is-active': distributionDim === 'group' }"
                  @click="distributionDim = 'group'"
                >
                  {{ tr('按分组') }}
                </button>
                <button
                  type="button"
                  :class="{ 'is-active': distributionDim === 'model' }"
                  @click="distributionDim = 'model'"
                >
                  {{ tr('按模型') }}
                </button>
              </div>
            </header>

            <div v-if="distributionItems.length" class="distribution-body">
              <div class="donut-box" aria-hidden="true">
                <svg viewBox="0 0 120 120" class="donut-svg">
                  <circle cx="60" cy="60" r="46" class="donut-track" />
                  <circle
                    v-for="slice in donutSlices"
                    :key="slice.key"
                    cx="60"
                    cy="60"
                    r="46"
                    class="donut-slice"
                    :class="{ 'is-highlighted': slice.active }"
                    :stroke="slice.color"
                    :stroke-dasharray="`${slice.length} ${DONUT_CIRCUMFERENCE}`"
                    :stroke-dashoffset="-slice.offset"
                  />
                </svg>
                <div class="donut-center">
                  <small>{{ tr('累计费用') }}</small>
                  <strong>{{ money(summary?.total_cost ?? 0) }}</strong>
                </div>
              </div>

              <div class="distribution-list">
                <button
                  v-for="item in distributionItems"
                  :key="item.key"
                  type="button"
                  class="dist-row"
                  :class="{ 'is-active': item.active }"
                  @click="handleDistributionClick(item)"
                >
                  <div class="dist-row__top">
                    <span class="dist-row__name">
                      <i class="dist-dot" :style="{ background: item.color }" />
                      <span class="dist-title" :title="item.label">{{ item.label }}</span>
                    </span>
                    <span class="dist-row__nums">
                      <b>{{ money(item.cost) }}</b>
                      <small>{{ item.percent.toFixed(1) }}%</small>
                    </span>
                  </div>
                  <div class="dist-bar-track">
                    <div class="dist-bar-fill" :style="{ width: `${Math.max(item.cost > 0 ? 3 : 0, item.percent)}%`, background: item.color }" />
                  </div>
                </button>
              </div>
            </div>
            <div v-else class="chart-empty-state">
              <PieChart :size="22" />
              <span>{{ tr('暂无可统计的模型或渠道分组占比') }}</span>
            </div>
          </article>
        </section>

        <!-- 3. TASK & COST LEDGER CARD WITH MULTI-DIMENSIONAL FILTERS -->
        <section class="table-card">
          <div v-if="fetching" class="table-loading-bar" aria-hidden="true" />

          <p v-if="summary?.pending_records" class="settlement-note" role="status">
            {{ tr('{p0} 条调用费用待结算，实际成本会自动更新。', { p0: summary.pending_records }) }}
          </p>

          <!-- Filter Toolbar -->
          <div class="ledger-toolbar">
            <div class="ledger-toolbar__head">
              <div>
                <h2>{{ tr('任务调用与计费流水') }}</h2>
                <p>{{ tr('支持按模型类型、渠道分组或任务 ID 检索；视频与生图任务可直接点击右侧预览本地结果。') }}</p>
              </div>
              <div class="ledger-toolbar__summary">
                <span>{{ selectedProject?.novel_name || tr('全部项目') }}</span>
                <span class="ledger-count-pill">{{ tr('共 {p0} 条', { p0: totalRecords }) }}</span>
              </div>
            </div>

            <!-- Modality Quick Pills -->
            <div class="modality-pill-bar" role="tablist" :aria-label="tr('模型类型筛选')">
              <button
                v-for="pill in modalityPills"
                :key="pill.value"
                type="button"
                role="tab"
                class="modality-filter-pill"
                :class="{ 'is-active': selectedModality === pill.value }"
                :aria-selected="selectedModality === pill.value"
                :data-test="`billing-modality-${pill.value}`"
                @click="selectedModality = pill.value; onFilterSelectChange()"
              >
                {{ pill.label }}
              </button>
            </div>

            <!-- Search + Channel Group + Model + Status Row -->
            <div class="ledger-filter-controls">
              <div class="ledger-search-box">
                <Search :size="14" class="ledger-search-icon" />
                <input
                  v-model="keywordInput"
                  type="search"
                  :placeholder="tr('搜索任务 ID、模型名称或渠道分组…')"
                  :aria-label="tr('搜索任务 ID 或模型名称')"
                  data-test="billing-keyword-input"
                />
                <button
                  v-if="keywordInput"
                  type="button"
                  class="ledger-search-clear"
                  :aria-label="tr('清空搜索')"
                  @click="keywordInput = ''; debouncedKeyword = ''; onFilterSelectChange()"
                >
                  <X :size="13" />
                </button>
              </div>

              <AppSelect
                v-model="selectedGroup"
                class="ledger-select"
                :options="groupOptions"
                :ariaLabel="tr('按渠道分组筛选')"
                searchable
                @update:model-value="onFilterSelectChange"
              />

              <AppSelect
                v-model="selectedModel"
                class="ledger-select"
                :options="modelOptions"
                :ariaLabel="tr('按模型名称筛选')"
                searchable
                @update:model-value="onFilterSelectChange"
              />

              <AppSelect
                v-model="selectedStatus"
                class="ledger-select is-compact"
                :options="statusOptions"
                :ariaLabel="tr('按任务状态筛选')"
                @update:model-value="onFilterSelectChange"
              />

              <AppButton
                v-if="activeFilterCount > 0"
                variant="ghost"
                size="sm"
                type="button"
                data-test="billing-reset-filters"
                @click="resetAllFilters"
              >
                <FilterX :size="14" />{{ tr('重置筛选') }} ({{ activeFilterCount }})
              </AppButton>
            </div>
          </div>

          <!-- Ledger Data Table -->
          <div class="data-table-wrapper">
            <table class="data-table">
              <thead>
                <tr>
                  <th>{{ tr('任务 ID / 项目') }}</th>
                  <th>{{ tr('模型名称与分组') }}</th>
                  <th>{{ tr('提交 / 完成时间') }}</th>
                  <th>{{ tr('耗时') }}</th>
                  <th>{{ tr('状态与进度') }}</th>
                  <th>{{ tr('用量') }}</th>
                  <th v-if="showSourceColumn" class="cell-source">{{ tr('来源') }}</th>
                  <th class="is-num">{{ tr('计费') }}</th>
                  <th class="is-center">{{ tr('详情') }}</th>
                </tr>
              </thead>
              <tbody>
                <template v-for="item in records" :key="item.id">
                  <tr class="ledger-row">
                    <!-- 1. Task ID + Project + Task Type -->
                    <td class="cell-task-project">
                      <div class="task-id-line">
                        <template v-if="item.record_kind === 'agent_conversation'">
                          <button
                            class="conversation-record-toggle"
                            type="button"
                            :aria-label="tr('查看会话 {p0} 费用明细', { p0: item.conversation_id })"
                            :aria-expanded="expandedRecordId === item.id"
                            :aria-controls="`billing-details-${item.id}`"
                            @click="expandedRecordId = expandedRecordId === item.id ? null : item.id"
                          >
                            <ChevronRight :size="13" :class="{ 'is-expanded': expandedRecordId === item.id }" />
                            {{ tr('创作助手') }}
                          </button>
                        </template>
                        <template v-else>
                          <button
                            type="button"
                            class="task-id-chip"
                            :title="`${tr('点击复制完整任务 ID')}: ${fullTaskId(item)}`"
                            @click="copyRowTaskId(item)"
                          >
                            <code>{{ shortTaskId(item) }}</code>
                            <Check v-if="copiedTaskId === item.id" :size="11" class="is-copied" />
                            <Copy v-else :size="11" class="copy-hint-icon" />
                          </button>
                          <span class="task-kind-mini">{{ taskTypeLabel(item.task_type) }}</span>
                        </template>
                      </div>

                      <div class="project-sub-line" :title="projectName(item.novel_id)">
                        <template v-if="item.record_kind === 'agent_conversation'">
                          <small class="conversation-record-meta">
                            {{ projectName(item.novel_id) }} · {{ tr('会话') }} {{ item.conversation_id }} · {{ item.turn_count }} {{ tr('轮对话') }}
                          </small>
                        </template>
                        <template v-else>
                          <span class="record-source">{{ projectName(item.novel_id) }}</span>
                        </template>
                      </div>
                    </td>

                    <!-- 2. Model Name + Modality Badge + Channel Group -->
                    <td class="cell-model-group">
                      <div class="model-primary-line">
                        <span class="modality-chip" :data-kind="item.billing_type">
                          {{ billingTypeLabel(item.billing_type) }}
                        </span>
                        <strong class="record-model" :title="item.model_name || item.model">
                          {{ item.model_name || item.model }}
                        </strong>
                      </div>
                      <small v-if="item.group_name" class="group-sub-line" :title="item.group_name">
                        <Layers :size="11" />{{ item.group_name }}
                      </small>
                    </td>

                    <!-- 3. Submitted & Completed Timestamps -->
                    <td class="cell-timestamps cell-mono">
                      <div class="ts-line">
                        <span class="ts-tag">{{ tr('提交') }}</span>
                        <span>{{ submittedTimeText(item) }}</span>
                      </div>
                      <div class="ts-line is-finish">
                        <span class="ts-tag">{{ tr('完成') }}</span>
                        <span>{{ finishedTimeText(item) }}</span>
                      </div>
                    </td>

                    <!-- 4. Elapsed Duration -->
                    <td class="cell-mono">
                      <span class="duration-pill">
                        <Clock :size="12" />{{ formatDuration(item.duration_seconds) }}
                      </span>
                    </td>

                    <!-- 5. Status & Visual Progress Bar -->
                    <td class="cell-status-progress" :title="recordStatusHint(item)">
                      <div class="status-top-line">
                        <span class="status-dot-badge" :data-tone="statusTone(item)">
                          <i />{{ recordStatus(item) }}
                        </span>
                        <span class="progress-num cell-mono">{{ itemProgress(item) }}%</span>
                      </div>
                      <div class="row-progress-track" aria-hidden="true">
                        <div
                          class="row-progress-fill"
                          :data-tone="statusTone(item)"
                          :style="{ width: `${itemProgress(item)}%` }"
                        />
                      </div>
                      <button
                        v-if="item.error_message"
                        type="button"
                        class="row-error-reason"
                        data-test="row-error-reason"
                        :title="item.error_message"
                        @click="openRecordModal(item)"
                      >
                        {{ item.error_message }}
                      </button>
                    </td>

                    <!-- 6. Usage -->
                    <td class="cell-muted cell-usage">{{ usageLabel(item) }}</td>

                    <!-- 7. Source -->
                    <td v-if="showSourceColumn" class="cell-source">
                      <span
                        class="source-badge"
                        :class="{
                          'is-key': item.cost_source === 'team_key',
                          'is-balance': item.cost_source === 'balance',
                          'is-platform': item.cost_source === 'platform_key',
                        }"
                      >
                        {{ costSourceLabel(item.cost_source) }}
                      </span>
                    </td>

                    <!-- 8. Billing / Cost -->
                    <td class="is-num cell-mono">
                      <div v-if="recordDiscount(item) !== 1" class="cost-with-discount">
                        <span class="list-price">{{ money(item.cost / recordDiscount(item), item.currency) }}</span>
                        <span class="discount-chip">{{ discountText(recordDiscount(item)) }}</span>
                      </div>
                      <strong class="cost-main-val">{{ recordCost(item) }}</strong>
                      <small v-if="item.balance_after != null" class="settlement-label">
                        {{ tr('扣后余额') }} {{ money(Number(item.balance_after), item.currency) }}
                      </small>
                    </td>

                    <!-- 9. Details / Local Video & Image Preview -->
                    <td class="is-center cell-detail-action">
                      <button
                        v-if="item.preview_kind === 'video' && item.media_urls?.length"
                        type="button"
                        class="preview-action-btn is-video"
                        data-test="preview-video-btn"
                        @click="openRecordModal(item)"
                      >
                        <Play :size="12" />{{ tr('预览视频') }}
                      </button>

                      <button
                        v-else-if="item.preview_kind === 'image' && item.media_urls?.length"
                        type="button"
                        class="preview-action-btn is-image"
                        data-test="preview-image-btn"
                        @click="openRecordModal(item)"
                      >
                        <img :src="mediaUrl(item.media_urls[0])" alt="" class="inline-img-thumb" />
                        <span>{{ tr('查看图片') }}</span>
                      </button>

                      <button
                        v-else-if="item.preview_kind === 'audio' && item.media_urls?.length"
                        type="button"
                        class="preview-action-btn is-audio"
                        @click="openRecordModal(item)"
                      >
                        <Volume2 :size="12" />{{ tr('试听') }}
                      </button>

                      <button
                        v-else-if="item.record_kind === 'agent_conversation'"
                        type="button"
                        class="preview-action-btn is-ghost"
                        @click="expandedRecordId = expandedRecordId === item.id ? null : item.id"
                      >
                        <Sparkles :size="12" />
                        {{ expandedRecordId === item.id ? tr('收起会话') : tr('会话明细') }}
                      </button>

                      <button
                        v-else-if="[4, 5].includes(item.status)"
                        type="button"
                        class="preview-action-btn is-error"
                        data-test="preview-error-btn"
                        @click="openRecordModal(item)"
                      >
                        <AlertCircle :size="12" />{{ tr('失败原因') }}
                      </button>

                      <button
                        v-else
                        type="button"
                        class="preview-action-btn is-ghost"
                        data-test="preview-detail-btn"
                        @click="openRecordModal(item)"
                      >
                        <Eye :size="12" />{{ tr('详情') }}
                      </button>
                    </td>
                  </tr>

                  <!-- Expanded Multi-turn Agent Conversation Details -->
                  <tr
                    v-if="expandedRecordId === item.id"
                    :id="`billing-details-${item.id}`"
                    class="conversation-record-detail"
                  >
                    <td :colspan="tableColspan">
                      <BillingRecordDetails
                        :record-id="item.id"
                        :novel-id="item.novel_id"
                        :show-source="showSourceColumn"
                        :settlement-revision="settlementRevision"
                      />
                    </td>
                  </tr>
                </template>

                <tr v-if="!records.length">
                  <td :colspan="tableColspan" class="empty">
                    <div class="empty-box">
                      <Film :size="24" />
                      <span>{{ tr('暂无符合当前筛选条件的调用记录') }}</span>
                    </div>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>

          <AppPagination
            class="pager"
            :page="page"
            :page-size="pageSize"
            :total="totalRecords"
            :page-size-options="[20, 50, 100]"
            @page-change="changePage"
            @size-change="changePageSize"
          />
        </section>
      </div>
    </template>

    <!-- Local Video / Image / Receipt Detail Modal -->
    <BillingMediaDetailModal
      :record="activeModalRecord"
      :project-name="activeModalRecord ? projectName(activeModalRecord.novel_id) : ''"
      :show-source="showSourceColumn"
      :platform-console="platformConsole"
      @close="activeModalRecord = null"
    />
  </main>
</template>

<style scoped>
.billing-page {
  min-height: 100%;
  padding: 30px 26px 84px;
  color: var(--app-text, #1f2330);
  background: var(--app-surface, #fff);
}

.sr-only {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  clip: rect(0, 0, 0, 0);
}

/* Header & Time Range Controls */
.billing-header {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-end;
  justify-content: space-between;
  gap: 18px 24px;
  margin-bottom: 22px;
}
.billing-eyebrow {
  display: inline-block;
  color: var(--app-accent, #5b5cf6);
  font-size: 9.5px;
  font-weight: 760;
  letter-spacing: .16em;
}
.billing-header h1 {
  margin: 4px 0 0;
  font-size: clamp(25px, 2.5vw, 30px);
  letter-spacing: -.03em;
}
.billing-header p {
  margin: 5px 0 0;
  color: var(--app-text-muted, #848a9a);
  font-size: 12.5px;
}
.billing-header-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
}
.billing-project-filter {
  width: 210px;
}

.time-range-pills {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  padding: 3px;
  border-radius: 11px;
  border: 1px solid var(--app-border, #e5e7ef);
  background: var(--app-surface-muted, #f4f5f9);
}
.time-pill-btn {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 30px;
  padding: 0 11px;
  border: 0;
  border-radius: 8px;
  background: transparent;
  color: var(--app-text-secondary, #5a6072);
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
  transition: all .15s ease;
}
.time-pill-btn:hover {
  color: var(--app-text, #1f2330);
}
.time-pill-btn.is-active {
  background: var(--app-surface, #fff);
  color: var(--app-accent, #5b5cf6);
  box-shadow: 0 2px 8px rgb(20 24 38 / 8%);
}

.custom-date-wrap {
  position: relative;
}
.custom-date-popover {
  position: absolute;
  top: calc(100% + 8px);
  right: 0;
  z-index: 40;
  width: 268px;
  display: grid;
  gap: 12px;
  padding: 14px;
  border-radius: 14px;
  border: 1px solid var(--app-border, #e2e5ef);
  background: var(--app-surface, #fff);
  box-shadow: 0 18px 44px rgb(16 20 36 / 16%);
}
.custom-date-popover__title {
  font-size: 12px;
  font-weight: 700;
}
.custom-date-popover__grid {
  display: grid;
  gap: 8px;
}
.custom-date-popover__grid label {
  display: grid;
  gap: 4px;
  font-size: 11px;
  color: var(--app-text-muted, #848a9a);
}
.custom-date-popover__grid input {
  height: 34px;
  padding: 0 10px;
  border-radius: 8px;
  border: 1px solid var(--app-border, #dfe2ec);
  background: var(--app-surface-muted, #f6f7fb);
  color: var(--app-text, #1f2330);
  font: inherit;
  font-size: 12px;
}
.custom-date-popover__actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}

/* Smooth Fetching Transition */
.billing-content-stage {
  transition: opacity .18s ease;
}
.billing-content-stage.is-fetching {
  opacity: .84;
}

/* 1. KPI Summary Strip */
.summary-grid {
  display: grid;
  grid-template-columns: 1.25fr repeat(4, minmax(0, 1fr));
  gap: 13px;
  margin-bottom: 18px;
}
.stat-card {
  position: relative;
  display: grid;
  align-content: start;
  gap: 8px;
  padding: 17px 18px 15px;
  border-radius: 16px;
  background: linear-gradient(180deg, var(--app-surface-raised, #fff), var(--app-surface-muted, #f5f6fa));
  box-shadow: inset 0 0 0 1px var(--app-border, #e7e9f1), 0 8px 24px rgb(20 22 28 / 4%);
  transition: transform .18s ease, box-shadow .18s ease;
}
.stat-card.is-clickable {
  cursor: pointer;
}
.stat-card.is-clickable:hover {
  transform: translateY(-2px);
  box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--app-accent, #5b5cf6) 36%, var(--app-border)), 0 12px 28px rgb(20 22 28 / 7%);
}
.stat-card.is-active-filter {
  box-shadow: inset 0 0 0 2px var(--app-accent, #5b5cf6), 0 10px 26px rgb(91 92 246 / 14%);
}
.stat-card.is-primary {
  background: linear-gradient(145deg, color-mix(in srgb, #5b5cf6 15%, var(--app-surface-raised, #fff)), color-mix(in srgb, #7c3aed 7%, var(--app-surface-muted, #f4f5fa)));
}
.stat-card.is-video {
  background: linear-gradient(180deg, color-mix(in srgb, #7c3aed 9%, var(--app-surface-raised, #fff)), var(--app-surface-muted, #f5f6fa));
}
.stat-card.is-image {
  background: linear-gradient(180deg, color-mix(in srgb, #0ea5e9 9%, var(--app-surface-raised, #fff)), var(--app-surface-muted, #f5f6fa));
}
.stat-card.is-text {
  background: linear-gradient(180deg, color-mix(in srgb, #10b981 9%, var(--app-surface-raised, #fff)), var(--app-surface-muted, #f5f6fa));
}

.stat-card__top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.stat-label {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: var(--app-text-secondary, #585e70);
  font-size: 11.5px;
  font-weight: 650;
}
.is-primary .stat-label { color: #5b5cf6; }
.stat-card.is-video .stat-label { color: #7c3aed; }
.stat-card.is-image .stat-label { color: #0284c7; }
.stat-card.is-text .stat-label { color: #059669; }

.stat-pct,
.stat-rate-badge {
  padding: 2px 7px;
  border-radius: 999px;
  font-size: 10.5px;
  font-weight: 680;
  font-variant-numeric: tabular-nums;
  background: rgb(148 163 184 / 15%);
  color: var(--app-text-secondary, #585e70);
}
.stat-live-pill {
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 10.5px;
  font-weight: 680;
  color: #b45309;
  background: rgb(245 158 11 / 16%);
}

.stat-value {
  font-size: 25px;
  font-weight: 760;
  letter-spacing: -.025em;
  line-height: 1.08;
  font-variant-numeric: tabular-nums;
}
.is-primary .stat-value {
  font-size: 29px;
}
.stat-meter {
  height: 4px;
  border-radius: 999px;
  background: rgb(148 163 184 / 20%);
  overflow: hidden;
}
.stat-meter > i {
  display: block;
  height: 100%;
  border-radius: 999px;
  transition: width .45s cubic-bezier(.16, 1, .3, 1);
}
.is-video .stat-meter > i { background: #7c3aed; }
.is-image .stat-meter > i { background: #0ea5e9; }
.is-text .stat-meter > i { background: #10b981; }

.stat-sub {
  color: var(--app-text-muted, #848a9a);
  font-size: 11px;
  line-height: 1.4;
}
.stat-balance-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 6px 8px;
  margin-top: 2px;
  padding-top: 6px;
  border-top: 1px dashed color-mix(in srgb, #5b5cf6 24%, var(--app-border, #e5e7ef));
  font-size: 11px;
  color: var(--app-text-secondary, #525868);
}
.stat-balance-row > span {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  white-space: nowrap;
}
.stat-recharge-link {
  padding: 1px 7px;
  border-radius: 999px;
  background: rgb(91 92 246 / 14%);
  color: #4f46e5;
  font-size: 10.5px;
  font-weight: 680;
  text-decoration: none;
  white-space: nowrap;
}
.stat-recharge-link:hover {
  background: #5b5cf6;
  color: #fff;
}

:root[data-app-theme='dark'] .stat-card.is-primary .stat-label { color: #a5b4fc; }
:root[data-app-theme='dark'] .stat-card.is-video .stat-label { color: #c4b5fd; }
:root[data-app-theme='dark'] .stat-card.is-image .stat-label { color: #7dd3fc; }
:root[data-app-theme='dark'] .stat-card.is-text .stat-label { color: #6ee7b7; }

/* 2. Analytics Charts Grid */
.analytics-grid {
  display: grid;
  grid-template-columns: minmax(0, 1.18fr) minmax(0, 0.96fr);
  gap: 16px;
  margin-bottom: 18px;
}
.analytics-card {
  display: flex;
  flex-direction: column;
  gap: 14px;
  padding: 18px 20px;
  border-radius: 16px;
  background: var(--app-surface-raised, #fff);
  border: 1px solid var(--app-border, #e7e9f1);
  box-shadow: 0 8px 24px rgb(20 22 28 / 4%);
  min-width: 0;
}
.analytics-card__header {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
}
.analytics-card__title {
  display: flex;
  align-items: flex-start;
  gap: 9px;
}
.analytics-icon {
  margin-top: 2px;
  color: var(--app-accent, #5b5cf6);
  flex-shrink: 0;
}
.analytics-card__title h2 {
  margin: 0;
  font-size: 14.5px;
  font-weight: 700;
}
.analytics-card__title p {
  margin: 3px 0 0;
  font-size: 11.5px;
  color: var(--app-text-muted, #848a9a);
}

.segmented-switch {
  display: inline-flex;
  padding: 3px;
  border-radius: 9px;
  background: var(--app-surface-muted, #f3f4f8);
  border: 1px solid var(--app-border, #e5e7ef);
}
.segmented-switch button {
  padding: 4px 10px;
  border: 0;
  border-radius: 7px;
  background: transparent;
  color: var(--app-text-secondary, #5a6072);
  font-size: 11.5px;
  font-weight: 600;
  cursor: pointer;
  transition: all .14s ease;
}
.segmented-switch button.is-active {
  background: var(--app-surface, #fff);
  color: var(--app-accent, #5b5cf6);
  box-shadow: 0 2px 6px rgb(20 24 38 / 8%);
}

.trend-legend {
  display: flex;
  flex-wrap: wrap;
  gap: 14px;
  font-size: 11px;
  color: var(--app-text-secondary, #5a6072);
}
.trend-legend span {
  display: inline-flex;
  align-items: center;
  gap: 5px;
}
.trend-legend i {
  width: 8px;
  height: 8px;
  border-radius: 2.5px;
}

.trend-chart-wrap {
  display: grid;
  grid-template-columns: 52px minmax(0, 1fr);
  gap: 8px;
  height: 196px;
  padding-top: 4px;
}
.trend-y-axis {
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  padding-bottom: 22px;
  font-size: 10.5px;
  color: var(--app-text-muted, #8c92a4);
  font-variant-numeric: tabular-nums;
  text-align: right;
}
.trend-stage {
  position: relative;
  display: flex;
  flex-direction: column;
  min-width: 0;
}
.trend-gridlines {
  position: absolute;
  inset: 0 0 22px;
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  pointer-events: none;
}
.trend-gridline {
  border-bottom: 1px dashed color-mix(in srgb, var(--app-border, #e5e7ef) 85%, transparent);
}
.trend-bars {
  position: relative;
  z-index: 2;
  flex: 1;
  display: flex;
  align-items: stretch;
  gap: 6px;
}
.trend-bar-col {
  position: relative;
  flex: 1;
  min-width: 10px;
  display: flex;
  flex-direction: column;
  align-items: center;
  outline: none;
}
.trend-bar-track {
  flex: 1;
  width: 100%;
  max-width: 28px;
  display: flex;
  align-items: flex-end;
  border-radius: 6px 6px 2px 2px;
  padding: 0 1px;
}
.trend-bar-col:hover .trend-bar-track {
  background: color-mix(in srgb, var(--app-accent, #5b5cf6) 7%, transparent);
}
.trend-bar-stack {
  width: 100%;
  display: flex;
  flex-direction: column;
  border-radius: 6px 6px 2px 2px;
  overflow: hidden;
  transform-origin: bottom;
  animation: billingBarRise .45s cubic-bezier(.16, 1, .3, 1) both;
  animation-delay: calc(var(--col-idx, 0) * 18ms);
  transition: height .32s cubic-bezier(.16, 1, .3, 1);
}
.seg-video { background: #7c3aed; }
.seg-image { background: #0ea5e9; }
.seg-text { background: #10b981; }
.seg-other { background: #f59e0b; }
.seg-single { background: linear-gradient(180deg, #6366f1, #8b5cf6); }

.trend-x-label {
  position: relative;
  height: 22px;
  display: flex;
  align-items: center;
  justify-content: center;
  padding-top: 3px;
  font-size: 10.5px;
  font-weight: 540;
  letter-spacing: 0.01em;
  color: var(--app-text-secondary, #646b7d);
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
  pointer-events: none;
}
:root[data-app-theme='dark'] .trend-x-label {
  color: #9ba3b8;
}
.trend-x-label.is-visible::before {
  content: '';
  position: absolute;
  top: 0;
  left: 50%;
  width: 1px;
  height: 3px;
  transform: translateX(-50%);
  background: color-mix(in srgb, var(--app-text-muted, #8c92a4) 55%, transparent);
}
.trend-x-label.is-edge-start {
  align-self: flex-start;
}
.trend-x-label.is-edge-start.is-visible::before {
  left: 8px;
}
.trend-x-label.is-edge-end {
  align-self: flex-end;
}
.trend-x-label.is-edge-end.is-visible::before {
  left: auto;
  right: 8px;
  transform: none;
}
.trend-x-label.is-hovered {
  color: var(--app-accent, #5b5cf6);
  font-weight: 700;
}
:root[data-app-theme='dark'] .trend-x-label.is-hovered {
  color: #a5b4fc;
}

.trend-tooltip {
  position: absolute;
  bottom: calc(100% - 14px);
  left: 50%;
  transform: translateX(-50%);
  z-index: 30;
  min-width: 146px;
  display: grid;
  gap: 3px;
  padding: 9px 11px;
  border-radius: 10px;
  background: #141826;
  color: #f1f5f9;
  font-size: 11px;
  box-shadow: 0 12px 28px rgb(8 10 18 / 32%);
  pointer-events: none;
  white-space: nowrap;
}
.trend-tooltip strong {
  font-size: 11.5px;
  color: #a5b4fc;
}
.trend-tooltip small {
  color: #cbd5e1;
  font-size: 10.5px;
}

/* Donut + Distribution Ranking */
.distribution-body {
  display: grid;
  grid-template-columns: 152px minmax(0, 1fr);
  align-items: center;
  gap: 16px;
  min-height: 196px;
}
.donut-box {
  position: relative;
  width: 144px;
  height: 144px;
  margin: 0 auto;
}
.donut-svg {
  width: 100%;
  height: 100%;
  transform: rotate(-90deg);
}
.donut-track {
  fill: none;
  stroke: var(--app-surface-muted, #eef0f6);
  stroke-width: 15;
}
.donut-slice {
  fill: none;
  stroke-width: 15;
  stroke-linecap: butt;
  transition: stroke-dasharray .45s cubic-bezier(.16, 1, .3, 1), stroke-dashoffset .45s cubic-bezier(.16, 1, .3, 1), stroke-width .15s ease;
}
.donut-slice.is-highlighted {
  stroke-width: 18;
}
.donut-center {
  position: absolute;
  inset: 0;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  text-align: center;
  padding: 18px;
}
.donut-center small {
  font-size: 10px;
  color: var(--app-text-muted, #848a9a);
}
.donut-center strong {
  margin-top: 2px;
  font-size: 14.5px;
  font-weight: 760;
  font-variant-numeric: tabular-nums;
}

.distribution-list {
  display: grid;
  gap: 7px;
  max-height: 204px;
  overflow-y: auto;
  padding-right: 4px;
}
.dist-row {
  display: grid;
  gap: 5px;
  width: 100%;
  padding: 7px 9px;
  border-radius: 10px;
  border: 1px solid transparent;
  background: var(--app-surface-muted, #f7f8fc);
  color: inherit;
  text-align: left;
  cursor: pointer;
  transition: all .14s ease;
}
.dist-row:hover {
  border-color: var(--app-border, #dfe2ec);
  background: var(--app-surface, #fff);
}
.dist-row.is-active {
  border-color: var(--app-accent, #5b5cf6);
  background: color-mix(in srgb, var(--app-accent, #5b5cf6) 7%, var(--app-surface, #fff));
}
.dist-row__top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  min-width: 0;
}
.dist-row__name {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  min-width: 0;
}
.dist-dot {
  width: 8px;
  height: 8px;
  border-radius: 999px;
  flex-shrink: 0;
}
.dist-title {
  font-size: 12px;
  font-weight: 600;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.dist-row__nums {
  display: inline-flex;
  align-items: baseline;
  gap: 6px;
  font-size: 12px;
  font-variant-numeric: tabular-nums;
  flex-shrink: 0;
}
.dist-row__nums small {
  font-size: 10.5px;
  color: var(--app-text-muted, #848a9a);
}
.dist-bar-track {
  height: 4px;
  border-radius: 999px;
  background: rgb(148 163 184 / 20%);
  overflow: hidden;
}
.dist-bar-fill {
  height: 100%;
  border-radius: 999px;
  transition: width .4s cubic-bezier(.16, 1, .3, 1);
}

.chart-empty-state {
  flex: 1;
  min-height: 170px;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 8px;
  border-radius: 12px;
  border: 1px dashed var(--app-border, #e3e6ef);
  color: var(--app-text-muted, #8c92a4);
  font-size: 12px;
}

/* 3. Table Card & Filter Toolbar */
.table-card {
  position: relative;
  margin-bottom: 22px;
  border-radius: 16px;
  border: 1px solid var(--app-border, #e7e9f1);
  background: var(--app-surface-raised, #fff);
  box-shadow: 0 8px 26px rgb(20 22 28 / 4%);
  overflow: hidden;
}
.table-loading-bar {
  position: absolute;
  top: 0;
  left: 0;
  right: 0;
  height: 2.5px;
  background: linear-gradient(90deg, transparent, #6366f1, #0ea5e9, transparent);
  background-size: 200% 100%;
  animation: billingShimmer 1.1s linear infinite;
}

.settlement-note {
  margin: 12px 20px 0;
  padding: 8px 12px;
  border-radius: 9px;
  background: rgb(245 158 11 / 11%);
  color: #b45309;
  font-size: 12px;
  font-weight: 550;
}

.ledger-toolbar {
  display: grid;
  gap: 13px;
  padding: 18px 20px 14px;
  border-bottom: 1px solid var(--app-border, #eceef4);
}
.ledger-toolbar__head {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  justify-content: space-between;
  gap: 10px;
}
.ledger-toolbar__head h2 {
  margin: 0;
  font-size: 15px;
  font-weight: 700;
}
.ledger-toolbar__head p {
  margin: 4px 0 0;
  color: var(--app-text-muted, #848a9a);
  font-size: 11.5px;
}
.ledger-toolbar__summary {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-size: 12px;
  color: var(--app-text-secondary, #5a6072);
}
.ledger-count-pill {
  padding: 2px 9px;
  border-radius: 999px;
  background: var(--app-surface-muted, #f3f4f8);
  font-weight: 650;
  font-size: 11.5px;
}

.modality-pill-bar {
  display: flex;
  flex-wrap: nowrap;
  overflow-x: auto;
  scrollbar-width: none;
  gap: 6px;
}
.modality-pill-bar::-webkit-scrollbar {
  display: none;
}
.modality-filter-pill {
  height: 30px;
  padding: 0 12px;
  border-radius: 999px;
  border: 1px solid var(--app-border, #e2e5ef);
  background: var(--app-surface-muted, #f7f8fc);
  color: var(--app-text-secondary, #5a6072);
  font-size: 12px;
  font-weight: 600;
  white-space: nowrap;
  cursor: pointer;
  transition: all .14s ease;
}
.modality-filter-pill:hover {
  border-color: var(--app-accent, #5b5cf6);
  color: var(--app-accent, #5b5cf6);
}
.modality-filter-pill.is-active {
  border-color: var(--app-accent, #5b5cf6);
  background: var(--app-accent, #5b5cf6);
  color: var(--wb-on-accent, #fff);
  box-shadow: 0 4px 12px rgb(91 92 246 / 20%);
}

.ledger-filter-controls {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 9px;
}
.ledger-search-box {
  position: relative;
  flex: 1 1 240px;
  min-width: 200px;
  display: flex;
  align-items: center;
}
.ledger-search-icon {
  position: absolute;
  left: 11px;
  color: var(--app-text-muted, #8a90a2);
  pointer-events: none;
}
.ledger-search-box input {
  width: 100%;
  height: 36px;
  padding: 0 30px 0 32px;
  border-radius: 10px;
  border: 1px solid var(--app-border, #dfe2ec);
  background: var(--app-surface-muted, #f7f8fc);
  color: var(--app-text, #1f2330);
  font: inherit;
  font-size: 12.5px;
  transition: border-color .15s ease, background-color .15s ease, box-shadow .15s ease;
}
.ledger-search-box input:focus {
  outline: none;
  border-color: var(--app-accent, #5b5cf6);
  background: var(--app-surface, #fff);
  box-shadow: 0 0 0 3px color-mix(in srgb, var(--app-accent, #5b5cf6) 12%, transparent);
}
.ledger-search-clear {
  position: absolute;
  right: 8px;
  display: grid;
  width: 20px;
  height: 20px;
  place-items: center;
  border: 0;
  border-radius: 999px;
  background: transparent;
  color: var(--app-text-muted, #8a90a2);
  cursor: pointer;
}
.ledger-select {
  width: 196px;
}
.ledger-select.is-compact {
  width: 144px;
}

/* Data Table Columns & Cells */
.data-table-wrapper {
  width: 100%;
  overflow-x: auto;
  -webkit-overflow-scrolling: touch;
}
.data-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 12px;
}
.data-table th,
.data-table td {
  padding: 10px 11px;
  text-align: left;
  white-space: nowrap;
  vertical-align: middle;
}
.data-table th:last-child,
.data-table td.cell-detail-action {
  position: sticky;
  right: -1px;
  padding-right: 14px;
  z-index: 2;
  background-color: var(--app-surface, #ffffff);
  box-shadow: -8px 0 14px rgb(20 24 38 / 5%);
}
.data-table thead th:last-child {
  z-index: 3;
  background-color: var(--app-surface-muted, #f5f6fa);
}
.data-table tbody tr.ledger-row:hover td.cell-detail-action {
  background-color: var(--app-surface-hover, #f7f8fc);
}
.cell-usage {
  max-width: 175px;
  white-space: normal !important;
  line-height: 1.4;
}
.data-table thead th {
  color: var(--app-text-muted, #7d8496);
  background: color-mix(in srgb, var(--app-surface-muted, #f5f6fa) 70%, transparent);
  font-weight: 660;
  font-size: 11px;
  letter-spacing: .03em;
  border-bottom: 1px solid var(--app-border, #e7e9f1);
}
.data-table tbody tr.ledger-row {
  transition: background-color .12s ease;
}
.data-table tbody tr.ledger-row:hover {
  background: var(--app-surface-hover, #f7f8fc);
}
.data-table tbody td {
  border-bottom: 1px solid var(--app-border, #eceef4);
}
.data-table tbody tr:last-child td {
  border-bottom: 0;
}
.data-table .is-num { text-align: right; }
.data-table .is-center { text-align: center; }
.data-table .cell-muted { color: var(--app-text-secondary, #5a6072); }
.data-table .cell-mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-variant-numeric: tabular-nums;
}

/* Col 1: Task ID & Project */
.task-id-line {
  display: flex;
  align-items: center;
  gap: 6px;
}
.task-id-chip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 2px 7px;
  border-radius: 6px;
  border: 1px solid var(--app-border, #dfe2ec);
  background: var(--app-surface-muted, #f5f6fa);
  color: var(--app-text, #252937);
  font-size: 11.5px;
  cursor: pointer;
  transition: border-color .14s ease, color .14s ease;
}
.task-id-chip:hover {
  border-color: var(--app-accent, #5b5cf6);
  color: var(--app-accent, #5b5cf6);
}
.task-id-chip code {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 11px;
}
.copy-hint-icon { opacity: .55; }
.is-copied { color: #10b981; }
.task-kind-mini {
  padding: 1px 6px;
  border-radius: 5px;
  background: rgb(148 163 184 / 14%);
  color: var(--app-text-secondary, #5a6072);
  font-size: 10.5px;
  font-weight: 600;
}
.project-sub-line {
  margin-top: 4px;
  max-width: 210px;
  overflow: hidden;
  text-overflow: ellipsis;
  color: var(--app-text-muted, #848a9a);
  font-size: 11px;
}

.conversation-record-toggle {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 2px 0;
  border: 0;
  background: transparent;
  color: var(--app-accent, #5b5cf6);
  font: inherit;
  font-weight: 650;
  cursor: pointer;
}
.conversation-record-toggle svg { transition: transform .18s; }
.conversation-record-toggle .is-expanded { transform: rotate(90deg); }
.conversation-record-meta {
  display: block;
  color: var(--app-text-muted, #848a9a);
  font-size: 10.5px;
}
.data-table .conversation-record-detail > td { padding: 0; }

/* Col 2: Model & Channel Group */
.model-primary-line {
  display: flex;
  align-items: center;
  gap: 7px;
}
.modality-chip {
  display: inline-flex;
  align-items: center;
  padding: 2px 7px;
  border-radius: 6px;
  font-size: 10.5px;
  font-weight: 680;
  color: #5b5cf6;
  background: rgb(91 92 246 / 11%);
}
.modality-chip[data-kind='video'] { color: #7c3aed; background: rgb(124 58 237 / 12%); }
.modality-chip[data-kind='image'] { color: #0284c7; background: rgb(14 165 233 / 12%); }
.modality-chip[data-kind='text'] { color: #059669; background: rgb(16 185 129 / 12%); }
.modality-chip[data-kind='media_processing'],
.modality-chip[data-kind='remove_watermark'],
.modality-chip[data-kind='remove_subtitles'] { color: #d97706; background: rgb(245 158 11 / 14%); }

.record-model {
  max-width: 215px;
  overflow: hidden;
  text-overflow: ellipsis;
  font-size: 12.5px;
  font-weight: 650;
}
.group-sub-line {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  margin-top: 4px;
  max-width: 245px;
  overflow: hidden;
  text-overflow: ellipsis;
  color: var(--app-text-muted, #848a9a);
  font-size: 11px;
}

/* Col 3: Timestamps */
.cell-timestamps {
  font-size: 11.5px;
}
.ts-line {
  display: flex;
  align-items: center;
  gap: 6px;
  color: var(--app-text-secondary, #525868);
}
.ts-line.is-finish {
  margin-top: 3px;
  color: var(--app-text-muted, #848a9a);
}
.ts-tag {
  padding: 0 5px;
  border-radius: 4px;
  background: var(--app-surface-muted, #f2f3f8);
  font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", sans-serif;
  font-size: 10px;
  color: var(--app-text-muted, #848a9a);
}

/* Col 4: Duration */
.duration-pill {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 3px 8px;
  border-radius: 999px;
  background: var(--app-surface-muted, #f3f4f8);
  color: var(--app-text-secondary, #4e5466);
  font-size: 11.5px;
}

/* Col 5: Status & Progress */
.cell-status-progress {
  min-width: 128px;
}
.status-top-line {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.status-dot-badge {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 11.5px;
  font-weight: 620;
  color: var(--app-text-secondary, #525868);
}
.status-dot-badge > i {
  width: 6.5px;
  height: 6.5px;
  border-radius: 999px;
  background: #94a3b8;
}
.status-dot-badge[data-tone='ok'] { color: #059669; }
.status-dot-badge[data-tone='ok'] > i { background: #10b981; }
.status-dot-badge[data-tone='run'] { color: #4f46e5; }
.status-dot-badge[data-tone='run'] > i {
  background: #6366f1;
  box-shadow: 0 0 0 3px rgb(99 102 241 / 22%);
}
.status-dot-badge[data-tone='warn'] { color: #b45309; }
.status-dot-badge[data-tone='warn'] > i { background: #f59e0b; }
.status-dot-badge[data-tone='err'] { color: #dc2626; }
.status-dot-badge[data-tone='err'] > i { background: #ef4444; }

.progress-num {
  font-size: 10.5px;
  color: var(--app-text-muted, #848a9a);
}
.row-progress-track {
  margin-top: 5px;
  height: 4.5px;
  border-radius: 999px;
  background: rgb(148 163 184 / 22%);
  overflow: hidden;
}
.row-progress-fill {
  height: 100%;
  border-radius: 999px;
  background: #6366f1;
  transition: width .35s ease;
}
.row-progress-fill[data-tone='ok'] { background: #10b981; }
.row-progress-fill[data-tone='warn'] { background: #f59e0b; }
.row-progress-fill[data-tone='err'] { background: #ef4444; }
.row-error-reason {
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  max-width: 240px;
  margin-top: 5px;
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--app-danger, #dc2626);
  font: inherit;
  font-size: 11px;
  line-height: 1.35;
  text-align: left;
  white-space: normal;
  overflow-wrap: anywhere;
  cursor: pointer;
}
.row-error-reason:hover {
  text-decoration: underline;
}
.row-error-reason:focus-visible {
  outline: 2px solid var(--app-accent, #5b5cf6);
  outline-offset: 2px;
  border-radius: 4px;
}
.preview-action-btn.is-error {
  color: var(--app-danger, #dc2626);
  border-color: color-mix(in srgb, var(--app-danger, #ef4444) 28%, var(--app-border, #e5e7ef));
  background: color-mix(in srgb, var(--app-danger, #ef4444) 9%, var(--app-surface, #fff));
}
.preview-action-btn.is-error:hover {
  border-color: color-mix(in srgb, var(--app-danger, #ef4444) 48%, var(--app-border, #e5e7ef));
  background: color-mix(in srgb, var(--app-danger, #ef4444) 15%, var(--app-surface, #fff));
}

/* Col 7: Source Badge */
.source-badge {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  white-space: nowrap;
  word-break: keep-all;
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 600;
  line-height: 1.4;
  color: var(--app-text-secondary, #5a6072);
  background: var(--app-surface-muted, #f2f3f8);
}
.source-badge.is-balance,
.source-badge.is-platform {
  color: var(--app-accent, #5b5cf6);
  background: var(--app-accent-soft, rgb(91 92 246 / 12%));
}
.source-badge.is-key {
  color: #059669;
  background: rgb(16 185 129 / 12%);
}

/* Col 8: Cost */
.cost-main-val {
  font-size: 13px;
  font-weight: 700;
}
.cost-with-discount {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 5px;
  margin-bottom: 2px;
}
.cost-with-discount .list-price {
  color: var(--app-text-muted);
  text-decoration: line-through;
  font-size: 11px;
}
.cost-with-discount .discount-chip {
  display: inline-flex;
  align-items: center;
  white-space: nowrap;
  padding: 1px 6px;
  border-radius: 999px;
  font-size: 10px;
  font-weight: 600;
  color: #b45309;
  background: rgb(245 158 11 / 15%);
}
.settlement-label {
  display: block;
  margin-top: 3px;
  color: var(--app-text-secondary);
  font-size: 10.5px;
}

/* Col 9: Preview & Details Action */
.preview-action-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 5px;
  height: 29px;
  padding: 0 10px;
  border-radius: 8px;
  border: 1px solid transparent;
  font: inherit;
  font-size: 11.5px;
  font-weight: 650;
  cursor: pointer;
  white-space: nowrap;
  transition: all .15s ease;
}
.preview-action-btn.is-video {
  color: #6d28d9;
  background: rgb(124 58 237 / 11%);
  border-color: rgb(124 58 237 / 24%);
}
.preview-action-btn.is-video:hover {
  background: #7c3aed;
  color: #fff;
}
.preview-action-btn.is-image {
  padding-left: 4px;
  color: #0369a1;
  background: rgb(14 165 233 / 11%);
  border-color: rgb(14 165 233 / 24%);
}
.preview-action-btn.is-image:hover {
  background: #0284c7;
  color: #fff;
}
.inline-img-thumb {
  width: 20px;
  height: 20px;
  border-radius: 5px;
  object-fit: cover;
  flex-shrink: 0;
}
.preview-action-btn.is-audio {
  color: #0f766e;
  background: rgb(20 184 166 / 12%);
}
.preview-action-btn.is-ghost {
  color: var(--app-text-secondary, #575d6e);
  background: var(--app-surface-muted, #f4f5f9);
  border-color: var(--app-border, #e2e5ef);
}
.preview-action-btn.is-ghost:hover {
  border-color: var(--app-accent, #5b5cf6);
  color: var(--app-accent, #5b5cf6);
  background: var(--app-surface, #fff);
}

.empty {
  padding: 42px 16px !important;
  text-align: center !important;
}
.empty-box {
  display: inline-flex;
  flex-direction: column;
  align-items: center;
  gap: 8px;
  color: var(--app-text-muted, #8a90a2);
}

.pager {
  padding: 12px 20px 16px;
}

/* Skeleton Shimmer */
.is-skeleton {
  overflow: hidden;
}
.sk-line,
.sk-chart-box,
.sk-row-line {
  border-radius: 8px;
  background: linear-gradient(
    90deg,
    var(--app-surface-muted, #f0f2f7) 25%,
    color-mix(in srgb, var(--app-surface-hover, #e8eaf2) 70%, var(--app-border, #dfe2ec)) 50%,
    var(--app-surface-muted, #f0f2f7) 75%
  );
  background-size: 200% 100%;
  animation: billingShimmer 1.3s ease-in-out infinite;
}

:root[data-app-theme='dark'] .stat-live-pill { color: #fcd34d; background: rgb(245 158 11 / 20%); }
:root[data-app-theme='dark'] .stat-recharge-link { color: var(--app-accent); background: rgb(184 167 255 / 16%); }
:root[data-app-theme='dark'] .stat-recharge-link:hover { color: var(--wb-on-accent); background: var(--app-accent); }
:root[data-app-theme='dark'] .settlement-note { color: #fcd34d; background: rgb(245 158 11 / 16%); }
:root[data-app-theme='dark'] .modality-chip { color: #b8a7ff; background: rgb(184 167 255 / 16%); }
:root[data-app-theme='dark'] .modality-chip[data-kind='video'] { color: #c4b5fd; background: rgb(167 139 250 / 18%); }
:root[data-app-theme='dark'] .modality-chip[data-kind='image'] { color: #7dd3fc; background: rgb(56 189 248 / 18%); }
:root[data-app-theme='dark'] .modality-chip[data-kind='text'] { color: #6ee7b7; background: rgb(52 211 153 / 18%); }
:root[data-app-theme='dark'] .modality-chip[data-kind='media_processing'],
:root[data-app-theme='dark'] .modality-chip[data-kind='remove_watermark'],
:root[data-app-theme='dark'] .modality-chip[data-kind='remove_subtitles'] { color: #fcd34d; background: rgb(251 191 36 / 18%); }
:root[data-app-theme='dark'] .status-dot-badge[data-tone='ok'] { color: #6ee7b7; }
:root[data-app-theme='dark'] .status-dot-badge[data-tone='run'] { color: #a5b4fc; }
:root[data-app-theme='dark'] .status-dot-badge[data-tone='warn'] { color: #fcd34d; }
:root[data-app-theme='dark'] .status-dot-badge[data-tone='err'] { color: #fca5a5; }
:root[data-app-theme='dark'] .row-error-reason { color: #fca5a5; }
:root[data-app-theme='dark'] .preview-action-btn.is-error { color: #fca5a5; background: rgb(239 68 68 / 16%); border-color: rgb(248 113 113 / 30%); }
:root[data-app-theme='dark'] .preview-action-btn.is-error:hover { color: #fff; background: #dc2626; border-color: #ef4444; }
:root[data-app-theme='dark'] .source-badge.is-key { color: #6ee7b7; background: rgb(16 185 129 / 18%); }
:root[data-app-theme='dark'] .preview-action-btn.is-video { color: #c4b5fd; background: rgb(139 92 246 / 18%); border-color: rgb(167 139 250 / 30%); }
:root[data-app-theme='dark'] .preview-action-btn.is-video:hover { color: #fff; background: #7c3aed; }
:root[data-app-theme='dark'] .preview-action-btn.is-image { color: #7dd3fc; background: rgb(14 165 233 / 18%); border-color: rgb(56 189 248 / 30%); }
:root[data-app-theme='dark'] .preview-action-btn.is-image:hover { color: #fff; background: #0284c7; }
:root[data-app-theme='dark'] .preview-action-btn.is-audio { color: #5eead4; background: rgb(20 184 166 / 18%); }
.sk-line { height: 12px; }
.sk-h28 { height: 28px; }
.sk-w40 { width: 40%; }
.sk-w55 { width: 55%; }
.sk-w70 { width: 70%; }
.sk-chart-box { height: 210px; }
.sk-row-line { height: 38px; margin: 12px 18px; }

@keyframes billingBarRise {
  from { transform: scaleY(0); opacity: .35; }
  to { transform: scaleY(1); opacity: 1; }
}
@keyframes billingShimmer {
  0% { background-position: 200% 0; }
  100% { background-position: -200% 0; }
}

@media (prefers-reduced-motion: reduce) {
  .trend-bar-stack, .sk-line, .sk-chart-box, .sk-row-line, .table-loading-bar {
    animation: none !important;
  }
}

/* Platform Console Compact Adaptation */
.is-platform-console { min-width: 0; padding: 24px; background: var(--app-canvas); }
.is-platform-console .billing-header { align-items: center; gap: 16px; margin-bottom: 20px; }
.is-platform-console .billing-header h1 { margin: 0; font-size: 20px; font-weight: 650; letter-spacing: 0; }
.is-platform-console .billing-header p { margin-top: 6px; color: var(--app-text-secondary); font-size: 12px; line-height: 1.6; }

@media (max-width: 1180px) {
  .summary-grid {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
  .analytics-grid {
    grid-template-columns: minmax(0, 1fr);
  }
}

@media (max-width: 720px) {
  .billing-page { padding: 20px 14px 72px; }
  .summary-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .stat-card.is-primary { grid-column: 1 / -1; }
  .distribution-body { grid-template-columns: minmax(0, 1fr); }
  .ledger-select, .ledger-select.is-compact { width: 100%; flex: 1 1 140px; }
}
</style>
