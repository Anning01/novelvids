<script setup lang="ts">
import { tr } from '@/i18n'

import { computed, onMounted, onUnmounted, ref } from 'vue'
import { Activity, Clapperboard, Coins, Image, Type, ChevronRight, RefreshCw } from 'lucide-vue-next'
import AppButton from '@/components/AppButton.vue'
import AppSelect from '@/components/AppSelect.vue'
import AppPagination from '@/components/AppPagination.vue'
import AppTabs from '@/components/AppTabs.vue'
import BillingStatements from '@/features/billing/BillingStatements.vue'
import { api } from '@/api'
import BillingRecordDetails from '@/features/billing/BillingRecordDetails.vue'
import { costSourceLabel, money, recordCost, recordStatus, recordStatusHint, usageLabel } from '@/features/billing/recordDisplay'
import { useAuthStore } from '@/features/auth/authStore'
import { notice } from '@/shared/notice'
import type { BillingProject, BillingRecord, BillingSummary } from '@/types'

const summary = ref<BillingSummary | null>(null)
const projects = ref<BillingProject[]>([])
const records = ref<BillingRecord[]>([])
const totalRecords = ref(0)
const loading = ref(true)
const page = ref(1)
const pageSize = ref(20)
const selectedProjectId = ref('all')
const expandedRecordId = ref<number | null>(null)
const settlementRevision = ref(0)
let requestRevision = 0
let settlementRefreshing = false
const auth = useAuthStore()
const platformConsole = computed(() => auth.deploymentRole === 'platform')
const view = ref(auth.isSuperAdmin ? 'statements' : 'costs')
const views = computed(() => [{ value: 'statements', label: tr('消费账单') }, { value: 'costs', label: tr('调用成本') }])
const showSourceColumn = computed(() => auth.enabled === true)

const billingTypeLabel = (value: string) => ({ get text() { return tr('文本') }, get image() { return tr('生图') }, get video() { return tr('视频') }, get media_processing() { return tr('画质增强') }, get asr() { return tr('语音识别') }, get voice_design() { return tr('音色设计') }, get remove_watermark() { return tr('AI去水印') }, get remove_subtitles() { return tr('AI去字幕') } }[value] || value)
const taskTypeLabel = (value: number) => ({ get 1() { return tr('提取') }, get 2() { return tr('参考图') }, get 3() { return tr('分镜') }, get 4() { return tr('视频') }, get 5() { return tr('项目分析') }, get 6() { return tr('重制') }, get 7() { return tr('创作助手') }, get 8() { return tr('画质增强') }, get 9() { return tr('语音识别') }, get 12() { return tr('音色设计') }, get 13() { return tr('AI去水印') }, get 14() { return tr('AI去字幕') } }[value] || tr('任务 {p0}', { p0: value }))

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

const projectOptions = computed(() => [
  { value: 'all', get label() { return tr('全部项目') } },
  ...projects.value.map(item => ({ value: String(item.novel_id), label: item.novel_name })),
])
const selectedProject = computed(() => (
  projects.value.find(item => String(item.novel_id) === selectedProjectId.value) || null
))
const billingBreakdown = computed(() => {
  const map: Record<string, number> = { text: 0, image: 0, video: 0, media_processing: 0, remove_watermark: 0, remove_subtitles: 0 }
  for (const item of summary.value?.by_billing_type ?? []) map[item.billing_type] = item.cost
  return map
})
const projectName = (novelId: number) => novelId === 0 ? tr('平台 API 调用') : (
  projects.value.find(item => item.novel_id === novelId)?.novel_name || tr('项目 {p0}', { p0: novelId })
)

function formatDuration(seconds: number | null | undefined): string {
  if (seconds == null) return '—'
  if (seconds < 1) return tr('{p0} 毫秒', { p0: Math.round(seconds * 1000) })
  if (seconds < 60) return tr('{p0} 秒', { p0: seconds.toFixed(1) })
  const rounded = Math.round(seconds)
  return tr('{p0} 分 {p1} 秒', { p0: Math.floor(rounded / 60), p1: rounded % 60 })
}

function currentNovelId(): number | undefined {
  return selectedProjectId.value === 'all' ? undefined : Number(selectedProjectId.value)
}

async function load(background = false) {
  if (background && settlementRefreshing) return
  if (background) settlementRefreshing = true
  const revision = ++requestRevision
  if (!background) {
    expandedRecordId.value = null
    loading.value = true
  }
  try {
    const novelId = currentNovelId()
    const [summaryResponse, projectsResponse, recordsResponse] = await Promise.all([
      api.billingSummary(novelId),
      api.billingProjects(1, 100),
      api.billingRecords({ novel_id: novelId, page: page.value, page_size: pageSize.value }),
    ])
    if (revision !== requestRevision) return
    summary.value = summaryResponse.data
    projects.value = projectsResponse.data.items
    records.value = recordsResponse.data.items
    totalRecords.value = recordsResponse.data.pagination.total
    if (background) settlementRevision.value += 1
  } catch (error) {
    if (revision === requestRevision && !background) notice.error((error as Error).message)
  } finally {
    if (background) settlementRefreshing = false
    if (revision === requestRevision) loading.value = false
  }
}

async function loadRecords() {
  const revision = ++requestRevision
  expandedRecordId.value = null
  loading.value = true
  try {
    const response = await api.billingRecords({ novel_id: currentNovelId(), page: page.value, page_size: pageSize.value })
    if (revision !== requestRevision) return
    records.value = response.data.items
    totalRecords.value = response.data.pagination.total
  } catch (error) {
    if (revision === requestRevision) notice.error((error as Error).message)
  } finally {
    if (revision === requestRevision) loading.value = false
  }
}

function selectProject(novelId: string) {
  selectedProjectId.value = novelId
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

onMounted(() => { if (view.value === 'costs') void load() })
const settlementRefresh = setInterval(() => {
  if (!document.hidden && view.value === 'costs' && !loading.value && (summary.value?.pending_records || records.value.some(row => ['pending', 'review'].includes(row.settlement_status || '')))) void load(true)
}, 5000)
onUnmounted(() => {
  ++requestRevision
  clearInterval(settlementRefresh)
})
function selectView(value: string) {
  view.value = value
  if (value === 'costs') void load()
}
</script>

<template>
  <main class="billing-page" :class="{ 'is-platform-console': platformConsole }">
    <header class="billing-header">
      <div>
        <span v-if="!platformConsole">COST DASHBOARD</span>
        <h1>{{ platformConsole ? tr('消费记录') : tr('成本看板') }}</h1>
        <p>{{ platformConsole ? tr('查看 API 调用费用与实际扣款记录。') : auth.isSuperAdmin && view === 'statements' ? tr('按团队、用户查询实际扣款，随时导出消费明细。') : tr('每个模型的调用成本，按项目与维度汇总。') }}</p>
      </div>
      <div class="billing-header-actions">
      <AppButton v-if="platformConsole && view === 'costs'" variant="secondary" size="sm" :loading="loading" @click="load()"><RefreshCw :size="14" aria-hidden="true" />{{ tr('刷新') }}</AppButton>
      <AppSelect
        v-if="view === 'costs'"
        v-model="selectedProjectId"
        class="billing-project-filter"
        :options="projectOptions"
        :ariaLabel="tr('按项目过滤成本看板')"
        @update:model-value="selectProject"
      />
      </div>
    </header>
    <AppTabs v-if="auth.isSuperAdmin" :model-value="view" :items="views" :label="tr('账单视图')" @update:model-value="selectView" />
    <BillingStatements v-if="auth.isSuperAdmin && view === 'statements'" :compact="platformConsole" />
    <div v-else-if="loading" class="billing-state">{{ tr('正在读取成本数据…') }}</div>
    <template v-else>
      <section class="summary-grid" :aria-label="tr('成本汇总')">
        <article class="stat-card is-primary">
          <span class="stat-label"><Coins :size="15" />{{ tr('总成本') }}</span>
          <strong class="stat-value">{{ money(summary?.total_cost ?? 0) }}</strong>
          <small class="stat-sub">{{ selectedProject ? selectedProject.novel_name : tr('全部项目累计') }}</small>
          <small v-if="!platformConsole && (Number(summary?.platform_cost) || Number(summary?.local_charge))" class="stat-sub">
            {{ tr('平台成本') }} {{ money(Number(summary?.platform_cost ?? 0)) }} · {{ tr('本地收费') }} {{ money(Number(summary?.local_charge ?? 0)) }}
          </small>
        </article>
        <article class="stat-card">
          <span class="stat-label"><Activity :size="15" />{{ tr('计费记录') }}</span>
          <strong class="stat-value">{{ summary?.total_records ?? 0 }}</strong>
          <small class="stat-sub">{{ tr('条原始用量记录') }}</small>
        </article>
        <article class="stat-card is-text">
          <span class="stat-label"><Type :size="15" />{{ tr('文本') }}</span>
          <strong class="stat-value">{{ money(billingBreakdown.text) }}</strong>
        </article>
        <article class="stat-card is-image">
          <span class="stat-label"><Image :size="15" />{{ tr('生图') }}</span>
          <strong class="stat-value">{{ money(billingBreakdown.image) }}</strong>
        </article>
        <article class="stat-card is-video">
          <span class="stat-label"><Clapperboard :size="15" />{{ tr('视频') }}</span>
          <strong class="stat-value">{{ money(billingBreakdown.video) }}</strong>
        </article>
        <article class="stat-card">
          <span class="stat-label"><Activity :size="15" />{{ tr('画质增强') }}</span>
          <strong class="stat-value">{{ money(billingBreakdown.media_processing) }}</strong>
        </article>
      </section>

      <section class="table-card">
        <p v-if="summary?.pending_records" class="settlement-note" role="status">{{ tr('{p0} 条调用费用待结算，实际成本会自动更新。', { p0: summary.pending_records }) }}</p>
        <header class="table-card__header">
          <div><h2>{{ tr('调用流水') }}</h2><p>{{ tr('创作助手按会话汇总，展开可查看明细。') }}</p></div>
          <small>{{ selectedProject?.novel_name || tr('全部项目') }}</small>
        </header>
        <div class="data-table-wrapper">
          <table class="data-table">
            <thead>
              <tr>
                <th>{{ tr('时间') }}</th>
                <th>{{ platformConsole ? tr('调用来源') : tr('项目') }}</th>
                <th>{{ tr('维度') }}</th>
                <th>{{ tr('任务') }}</th>
                <th>{{ tr('模型') }}</th>
                <th>{{ tr('用量') }}</th>
                <th>{{ tr('时长') }}</th>
                <th>{{ tr('状态') }}</th>
                <th v-if="showSourceColumn" class="cell-source">{{ tr('来源') }}</th>
                <th class="is-num">{{ tr('成本') }}</th>
              </tr>
            </thead>
            <tbody>
              <template v-for="item in records" :key="item.id"><tr>
                <td class="cell-muted">{{ item.created_at }}</td>
                <td class="record-source" :title="projectName(item.novel_id)">{{ projectName(item.novel_id) }}</td>
                <td>{{ billingTypeLabel(item.billing_type) }}</td>
                <td><template v-if="item.record_kind === 'agent_conversation'">
                  <button class="conversation-record-toggle" type="button" :aria-label="tr('查看会话 {p0} 费用明细', { p0: item.conversation_id })" :aria-expanded="expandedRecordId === item.id" :aria-controls="`billing-details-${item.id}`" @click="expandedRecordId = expandedRecordId === item.id ? null : item.id">
                    <ChevronRight :size="13" :class="{ 'is-expanded': expandedRecordId === item.id }" />{{ tr('创作助手') }} </button><small class="conversation-record-meta">{{ tr('会话') }} {{ item.conversation_id }} · {{ item.turn_count }} {{ tr('轮对话') }}</small>
                </template><template v-else>{{ taskTypeLabel(item.task_type) }}</template></td>
                <td class="record-model" :title="item.model_name || item.model">{{ item.model_name || item.model }}</td>
                <td class="cell-muted">{{ usageLabel(item) }}</td>
                <td class="cell-mono">{{ formatDuration(item.duration_seconds) }}</td>
                <td :title="recordStatusHint(item)">{{ recordStatus(item) }}</td>
                <td v-if="showSourceColumn" class="cell-source">
                  <span class="source-badge" :class="{ 'is-key': item.cost_source === 'team_key', 'is-balance': item.cost_source === 'balance' }">{{ costSourceLabel(item.cost_source) }}</span>
                </td>
                <td class="is-num cell-mono">
                  <div v-if="recordDiscount(item) !== 1" class="cost-with-discount">
                    <span class="list-price">{{ money(item.cost / recordDiscount(item), item.currency) }}</span>
                    <span class="discount-chip">{{ discountText(recordDiscount(item)) }}</span>
                  </div>
                  {{ recordCost(item) }}
                  <small v-if="!platformConsole && item.platform_cost != null" class="settlement-label">{{ tr('平台成本') }} {{ money(Number(item.platform_cost), item.currency) }}</small>
                  <small v-if="!platformConsole && item.local_charge != null" class="settlement-label">{{ tr('本地扣款') }} {{ money(Number(item.local_charge), item.currency) }}</small>
                </td>
              </tr>
              <tr v-if="expandedRecordId === item.id" :id="`billing-details-${item.id}`" class="conversation-record-detail"><td :colspan="showSourceColumn ? 10 : 9">
                <BillingRecordDetails :record-id="item.id" :novel-id="item.novel_id" :show-source="showSourceColumn" :settlement-revision="settlementRevision" />
              </td></tr></template>
              <tr v-if="!records.length"><td :colspan="showSourceColumn ? 10 : 9" class="empty">{{ tr('暂无调用记录') }}</td></tr>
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
    </template>
  </main>
</template>

<style scoped>
.billing-page { min-height: 100%; padding: 36px 24px 80px; color: var(--app-text); background: var(--app-surface); }
.billing-header { display: flex; align-items: flex-end; justify-content: space-between; gap: 24px; margin-bottom: 26px; }
.billing-header span { color: var(--app-accent); font-size: 9px; font-weight: 750; letter-spacing: .16em; }
.billing-header h1 { margin: 4px 0 0; font-size: 30px; letter-spacing: -.03em; }
.billing-header p { margin: 5px 0 0; color: var(--app-text-muted); font-size: 12px; }
.billing-header-actions { display: flex; align-items: center; gap: 8px; }
.billing-project-filter { width: 240px; }
.billing-state { padding: 60px 0; color: var(--app-text-muted); text-align: center; }

.summary-grid { display: grid; grid-template-columns: repeat(6, minmax(0, 1fr)); gap: 12px; margin-bottom: 26px; }
.stat-card { display: grid; align-content: start; gap: 9px; padding: 18px 18px 16px; border-radius: 16px; background: linear-gradient(180deg, var(--app-surface-raised, #fff), var(--app-surface-muted, #f2f3f7)); box-shadow: inset 0 0 0 1px var(--app-border, #eceef3), 0 1px 2px rgb(20 22 28 / 3%), 0 10px 28px rgb(20 22 28 / 5%); }
.stat-card.is-primary { background: linear-gradient(180deg, color-mix(in srgb, #5b5cf6 16%, var(--app-surface-raised, #fff)), color-mix(in srgb, #5b5cf6 10%, var(--app-surface-muted, #f2f3f7))); }
.stat-card.is-text { background: linear-gradient(180deg, color-mix(in srgb, #5b5cf6 9%, var(--app-surface-raised, #fff)), var(--app-surface-muted, #f2f3f7)); }
.stat-card.is-image { background: linear-gradient(180deg, color-mix(in srgb, #22a06b 9%, var(--app-surface-raised, #fff)), var(--app-surface-muted, #f2f3f7)); }
.stat-card.is-video { background: linear-gradient(180deg, color-mix(in srgb, #e08a3c 11%, var(--app-surface-raised, #fff)), var(--app-surface-muted, #f2f3f7)); }
.stat-label { display: inline-flex; align-items: center; gap: 6px; color: var(--app-text-muted); font-size: 11px; font-weight: 600; }
.is-primary .stat-label, .stat-card.is-text .stat-label { color: #5b5cf6; }
.stat-card.is-image .stat-label { color: #22a06b; }
.stat-card.is-video .stat-label { color: #e08a3c; }
.stat-value { font-size: 26px; font-weight: 720; letter-spacing: -.02em; line-height: 1; font-variant-numeric: tabular-nums; }
.is-primary .stat-value { font-size: 30px; }
.stat-sub { color: var(--app-text-muted); font-size: 10px; }

:global([data-app-theme='dark']) .stat-card.is-primary .stat-label,
:global([data-app-theme='dark']) .stat-card.is-text .stat-label { color: #9ba9ff; }
:global([data-app-theme='dark']) .stat-card.is-image .stat-label { color: #4ed8a0; }
:global([data-app-theme='dark']) .stat-card.is-video .stat-label { color: #f2b26b; }

.table-card { margin-bottom: 22px; border-radius: 16px; background: var(--app-surface-raised, #fff); box-shadow: 0 1px 2px rgb(20 22 28 / 3%), 0 10px 28px rgb(20 22 28 / 5%); overflow: hidden; }
.settlement-label { display:block; margin-top:4px; color:var(--app-text-secondary); font-size:11px; }
.settlement-note { margin:12px 20px; color:var(--app-text-secondary); font-size:12px; }
.table-card__header { display: flex; align-items: baseline; justify-content: space-between; gap: 12px; padding: 16px 20px 12px; }
.table-card__header h2 { margin: 0; font-size: 14px; }
.table-card__header p { margin: 5px 0 0; color: var(--app-text-muted); font-size: 11px; }
.conversation-record-toggle { display: inline-flex; align-items: center; gap: 4px; padding: 3px 0; border: 0; background: transparent; color: var(--app-accent); font: inherit; cursor: pointer; white-space: nowrap; }
.conversation-record-toggle:focus-visible { outline: 2px solid var(--app-accent); outline-offset: 2px; border-radius: 4px; }
.conversation-record-toggle svg { transition: transform .18s; }.conversation-record-toggle .is-expanded { transform: rotate(90deg); }
.conversation-record-meta { display: block; color: var(--app-text-muted); font-size: 10px; margin-top: 2px; white-space: nowrap; }
.data-table .conversation-record-detail > td { padding: 0; }
@media (prefers-reduced-motion: reduce) { .conversation-record-toggle svg { transition: none; } }
.table-card__header small { color: var(--app-text-muted); font-size: 11px; }
.data-table-wrapper { width: 100%; overflow-x: auto; -webkit-overflow-scrolling: touch; }
.data-table { width: 100%; border-collapse: collapse; font-size: 12px; }
.data-table th, .data-table td { padding: 11px 18px; text-align: left; white-space: nowrap; }
.data-table thead th { color: var(--app-text-muted); font-weight: 650; font-size: 10px; letter-spacing: .04em; border-bottom: 1px solid var(--app-border); white-space: nowrap; }
.data-table tbody tr { transition: background-color .12s ease; }
.data-table tbody tr:hover { background: var(--app-surface-hover, #f7f8fb); }
.data-table tbody td { border-bottom: 1px solid var(--app-border); }
.data-table tbody tr:last-child td { border-bottom: 0; }
.data-table .is-num { text-align: right; }
.data-table .cell-muted { color: var(--app-text-muted); }
.data-table .cell-mono { font-variant-numeric: tabular-nums; }
.data-table .cell-source { white-space: nowrap; }
.data-table .empty { color: var(--app-text-muted); text-align: center; padding: 28px; }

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
}
.source-badge.is-balance { color: var(--app-accent); background: var(--app-accent-soft); }
.source-badge.is-key { color: #059669; background: rgb(16 185 129 / 12%); }
.cost-with-discount { display: flex; align-items: center; justify-content: flex-end; gap: 6px; margin-bottom: 2px; }
.cost-with-discount .list-price { color: var(--app-text-muted); text-decoration: line-through; font-size: 11px; }
.cost-with-discount .discount-chip { display: inline-flex; align-items: center; white-space: nowrap; padding: 1px 6px; border-radius: 999px; font-size: 10px; font-weight: 600; color: #b45309; background: rgb(245 158 11 / 15%); }
.pager { padding: 12px 20px 16px; }

.is-platform-console { min-width: 0; padding: 24px; background: var(--app-canvas); }
.is-platform-console .billing-header { align-items: center; gap: 16px; margin-bottom: 20px; }
.is-platform-console .billing-header h1 { margin: 0; font-size: 20px; font-weight: 650; letter-spacing: 0; }
.is-platform-console .billing-header p { margin-top: 6px; color: var(--app-text-secondary); font-size: 12px; line-height: 1.6; }
.is-platform-console :deep(.app-tabs) { gap: 20px; }
.is-platform-console :deep(.app-tabs__tab) { min-height: 36px; font-size: 12px; }
.is-platform-console .summary-grid { gap: 10px; margin: 18px 0; }
.is-platform-console .stat-card { gap: 8px; padding: 14px; border: 1px solid var(--app-border); border-radius: 8px; background: var(--app-surface); box-shadow: none; }
.is-platform-console .stat-label { color: var(--app-text-secondary); }
.is-platform-console .stat-value,.is-platform-console .is-primary .stat-value { color: var(--app-text); font-size: 21px; }
.is-platform-console .table-card { border: 1px solid var(--app-border); border-radius: 8px; box-shadow: none; }
.is-platform-console .table-card__header { padding: 14px 16px; border-bottom: 1px solid var(--app-border); }
.is-platform-console .data-table th { color: var(--app-text-secondary); background: var(--app-surface-muted); font-size: 12px; letter-spacing: 0; }
.is-platform-console .data-table th,.is-platform-console .data-table td { padding: 10px 12px; }
.is-platform-console .data-table .record-model,.is-platform-console .data-table .record-source { max-width: 190px; overflow: hidden; text-overflow: ellipsis; }
.is-platform-console .billing-header-actions { flex-wrap: wrap; }
@media (max-width: 640px) {
  .is-platform-console { padding: 16px 12px; }
  .is-platform-console .billing-header-actions { width: 100%; }
  .is-platform-console .billing-project-filter { width: auto; min-width: 0; flex: 1; }
}
@media (max-width: 960px) {
  .summary-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
@media (max-width: 640px) {
  .billing-header { align-items: stretch; flex-direction: column; }
  .billing-project-filter { width: 100%; }
  .summary-grid { grid-template-columns: 1fr 1fr; }
  .data-table th, .data-table td { padding: 10px 14px; }
}
</style>
