<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import {
  Archive,
  Ban,
  Building2,
  CheckCircle2,
  Coins,
  Download,
  Pencil,
  Plus,
  RefreshCw,
  RotateCcw,
  Trash2,
  Users,
  Wallet,
} from 'lucide-vue-next'
import { tr } from '@/i18n'
import { api } from '@/api'
import AppBadge from '@/components/AppBadge.vue'
import AppButton from '@/components/AppButton.vue'
import AppDataTableCard from '@/components/AppDataTableCard.vue'
import AppDateRangeFilter from '@/components/AppDateRangeFilter.vue'
import AppModalDialog from '@/components/AppModalDialog.vue'
import AppPageHeader from '@/components/AppPageHeader.vue'
import AppSearchInput from '@/components/AppSearchInput.vue'
import AppSelect from '@/components/AppSelect.vue'
import AppStatRibbon, { type AppStatRibbonItem } from '@/components/AppStatRibbon.vue'
import AppTableSortHeader, { type TableSortOrder } from '@/components/AppTableSortHeader.vue'
import TeamQuotaDialog from '@/components/TeamQuotaDialog.vue'
import { appConfirm } from '@/shared/confirmDialog'
import { downloadCsv } from '@/shared/csvExport'
import type { DateRangeValue } from '@/shared/dateRange'
import { notice } from '@/shared/notice'
import { useAuthStore } from '@/features/auth/authStore'
import type { TeamItem, UserItem } from '@/types'

const auth = useAuthStore()
const quotaTeam = ref<TeamItem | null>(null)
const archiving = ref(false)
const teams = ref<TeamItem[]>([])
const loading = ref(false)
const page = ref(1)
const pageSize = ref(20)
const totalTeams = ref(0)

const summaryData = ref<{
  total_teams: number
  active_teams: number
  disabled_teams: number
  archived_teams: number
  total_members: number
  total_balance: string | number
} | null>(null)

const search = ref('')
const debouncedSearch = ref('')
const statusFilter = ref<'unarchived' | '1' | '0' | '2'>('unarchived')
const dateRange = ref<DateRangeValue>({ startDate: '', endDate: '' })
const sortBy = ref<string | null>(null)
const sortOrder = ref<TableSortOrder>(null)
let searchTimer: ReturnType<typeof setTimeout> | null = null

const showCreateDialog = ref(false)
const candidates = ref<UserItem[]>([])
const createForm = ref({ name: '', memberLimit: '3', ownerUserId: null as number | null })
const creating = ref(false)

// ---- 编辑团队弹窗（彻底替代改名/上限两个 window.prompt） ----
const editingTeam = ref<TeamItem | null>(null)
const editForm = ref({
  name: '',
  memberLimit: '3',
  unlimited: false,
  ownerUserId: null as number | null,
})
const savingEdit = ref(false)

const statusLabel = (status: number) =>
  status === 2 ? tr('已归档') : status === 1 ? tr('正常') : tr('已停用')

const statusTone = (status: number): 'success' | 'danger' | 'muted' =>
  status === 2 ? 'muted' : status === 1 ? 'success' : 'danger'

const money = (value: number | string | null | undefined) => {
  const parsed = Number(value ?? 0)
  return Number.isFinite(parsed) ? parsed.toFixed(2) : '0.00'
}

const statusOptions = computed(() => [
  {
    value: 'unarchived',
    label: summaryData.value
      ? `${tr('全部团队')} (${summaryData.value.total_teams})`
      : tr('全部团队'),
  },
  {
    value: '1',
    label: summaryData.value
      ? `${tr('正常')} (${summaryData.value.active_teams})`
      : tr('正常'),
  },
  {
    value: '0',
    label: summaryData.value
      ? `${tr('已停用')} (${summaryData.value.disabled_teams})`
      : tr('已停用'),
  },
  {
    value: '2',
    label: summaryData.value
      ? `${tr('已归档')} (${summaryData.value.archived_teams})`
      : tr('已归档'),
  },
])

const hasActiveFilters = computed(
  () =>
    Boolean(debouncedSearch.value.trim())
    || statusFilter.value !== 'unarchived'
    || Boolean(dateRange.value.startDate || dateRange.value.endDate)
    || Boolean(sortBy.value && sortOrder.value),
)

const displayTeams = computed(() => {
  if (!sortBy.value || !sortOrder.value) return teams.value
  const dir = sortOrder.value === 'asc' ? 1 : -1
  return [...teams.value].sort((a, b) => {
    switch (sortBy.value) {
      case 'name':
        return a.name.localeCompare(b.name, 'zh-CN') * dir
      case 'owner':
        return (a.owner_username || '').localeCompare(b.owner_username || '', 'zh-CN') * dir
      case 'member_count':
        return ((a.member_count || 0) - (b.member_count || 0)) * dir
      case 'balance':
        return (Number(a.balance || 0) - Number(b.balance || 0)) * dir
      case 'status':
        return (a.status - b.status) * dir
      case 'created_at':
        return (a.created_at || '').localeCompare(b.created_at || '') * dir
      default:
        return 0
    }
  })
})

const summaryStats = computed<AppStatRibbonItem[]>(() => {
  const totalCount = summaryData.value?.total_teams ?? totalTeams.value
  const activeCount = summaryData.value?.active_teams
    ?? teams.value.filter(t => t.status === 1).length
  const disabledCount = summaryData.value?.disabled_teams
    ?? teams.value.filter(t => t.status === 0).length
  const archivedCount = summaryData.value?.archived_teams ?? 0
  const memberSum = summaryData.value?.total_members
    ?? teams.value.reduce((acc, item) => acc + (item.member_count || 0), 0)
  const balanceSum = summaryData.value?.total_balance
    ?? teams.value.reduce((acc, item) => acc + Number(item.balance || 0), 0)

  return [
    {
      key: 'total',
      label: tr('有效团队总数'),
      value: totalCount,
      unit: tr('个'),
      hint: archivedCount > 0 ? tr('已归档 {p0} 个', { p0: archivedCount }) : undefined,
      icon: Building2,
      tone: 'accent',
    },
    {
      key: 'active',
      label: tr('正常运行团队'),
      value: activeCount,
      unit: tr('个'),
      hint: disabledCount > 0 ? tr('已停用 {p0} 个', { p0: disabledCount }) : tr('无停用团队'),
      icon: CheckCircle2,
      tone: 'success',
    },
    {
      key: 'members',
      label: tr('平台团队成员'),
      value: memberSum,
      unit: tr('人'),
      icon: Users,
      tone: 'info',
    },
    {
      key: 'balance',
      label: tr('团队账户总余额'),
      value: `¥${money(balanceSum)}`,
      icon: Wallet,
      tone: Number(balanceSum) < 0 ? 'warning' : 'accent',
    },
  ]
})

const ownerOptions = computed(() =>
  candidates.value.map(user => {
    const name = user.nickname || (user.username.startsWith('qiling-') ? tr('微信用户') : user.username)
    const isQiling = user.username.startsWith('qiling-')
    const tag = user.is_super_admin ? tr('超管') : ''
    const extra = isQiling ? (tag ? `（${tag}）` : '') : `（${user.username}${tag ? `，${tag}` : ''}）`
    return {
      value: String(user.id),
      label: `${name}${extra}`,
    }
  }),
)

watch(search, value => {
  if (searchTimer) clearTimeout(searchTimer)
  searchTimer = setTimeout(() => {
    debouncedSearch.value = value.trim()
    page.value = 1
    void loadTeams()
  }, 220)
})

watch([statusFilter, sortBy, sortOrder], () => {
  page.value = 1
  void loadTeams()
})

watch(
  dateRange,
  () => {
    page.value = 1
    void loadTeams()
  },
  { deep: true },
)

onBeforeUnmount(() => {
  if (searchTimer) clearTimeout(searchTimer)
})

function selectOwner(value: string) {
  createForm.value.ownerUserId = Number(value)
}

function selectEditOwner(value: string) {
  editForm.value.ownerUserId = value ? Number(value) : null
}

function formatDate(raw?: string): string {
  if (!raw) return '—'
  return raw.slice(0, 10)
}

async function ensureCandidatesLoaded() {
  if (candidates.value.length) return
  try {
    const response = await api.users()
    candidates.value = response.data.items.filter(user => user.status === 1)
  } catch (error) {
    notice.error(error instanceof Error ? error.message : tr('加载用户失败'))
  }
}

async function loadTeams() {
  loading.value = true
  try {
    const filters = hasActiveFilters.value
      ? {
          search: debouncedSearch.value || undefined,
          status: statusFilter.value === 'unarchived' ? undefined : Number(statusFilter.value),
          start_date: dateRange.value.startDate || undefined,
          end_date: dateRange.value.endDate || undefined,
          sort_by: sortBy.value && sortOrder.value ? sortBy.value : undefined,
          sort_order: sortBy.value && sortOrder.value ? sortOrder.value : undefined,
        }
      : undefined
    const response = filters
      ? await api.teams(page.value, pageSize.value, filters)
      : await api.teams(page.value, pageSize.value)
    teams.value = response.data.items
    totalTeams.value = response.data.pagination.total
    if (response.data.summary) {
      summaryData.value = response.data.summary as typeof summaryData.value
    }
    if (!teams.value.length && page.value > 1) {
      page.value -= 1
      await loadTeams()
    }
  } catch (error) {
    notice.error(error instanceof Error ? error.message : tr('加载团队失败'))
  } finally {
    loading.value = false
  }
}

function resetFilters() {
  if (searchTimer) clearTimeout(searchTimer)
  search.value = ''
  debouncedSearch.value = ''
  statusFilter.value = 'unarchived'
  dateRange.value = { startDate: '', endDate: '' }
  sortBy.value = null
  sortOrder.value = null
  page.value = 1
  void loadTeams()
}

function changePage(next: number) {
  page.value = next
  void loadTeams()
}

function changePageSize(size: number) {
  pageSize.value = size
  page.value = 1
  void loadTeams()
}

async function openCreateDialog() {
  createForm.value = { name: '', memberLimit: '3', ownerUserId: null }
  try {
    const response = await api.users()
    candidates.value = response.data.items.filter(user => user.status === 1)
    const preferred = candidates.value.find(user => !user.is_super_admin) ?? candidates.value[0]
    if (preferred) createForm.value.ownerUserId = preferred.id
  } catch (error) {
    notice.error(error instanceof Error ? error.message : tr('加载用户失败'))
  }
  showCreateDialog.value = true
}

async function createTeam() {
  if (!createForm.value.name.trim() || !createForm.value.ownerUserId) {
    if (!createForm.value.ownerUserId) notice.error(tr('请选择团队所有人'))
    return
  }
  creating.value = true
  try {
    const rawLimit = String(createForm.value.memberLimit ?? '').trim()
    const limit = rawLimit === '' ? null : Number(rawLimit)
    await api.createTeam({
      name: createForm.value.name.trim(),
      owner_user_id: createForm.value.ownerUserId,
      member_limit: limit === 0 ? null : (limit ?? 3),
    })
    notice.success(tr('团队已创建'))
    showCreateDialog.value = false
    await loadTeams()
  } catch (error) {
    notice.error(error instanceof Error ? error.message : tr('创建团队失败'))
  } finally {
    creating.value = false
  }
}

async function openEditDialog(team: TeamItem) {
  editingTeam.value = team
  const hasLimit = team.member_limit !== null && team.member_limit !== undefined && team.member_limit > 0
  editForm.value = {
    name: team.name,
    memberLimit: hasLimit ? String(team.member_limit) : '10',
    unlimited: !hasLimit,
    ownerUserId: team.owner_user_id ?? null,
  }
  await ensureCandidatesLoaded()
}

function applyEditLimitPreset(limit: number | null) {
  if (limit === null) {
    editForm.value.unlimited = true
  } else {
    editForm.value.unlimited = false
    editForm.value.memberLimit = String(limit)
  }
}

async function submitEditTeam() {
  const team = editingTeam.value
  if (!team) return
  const nextName = editForm.value.name.trim()
  if (!nextName) {
    notice.error(tr('团队名称不能为空'))
    return
  }
  let nextLimit: number | null = null
  if (!editForm.value.unlimited && String(editForm.value.memberLimit).trim() !== '') {
    const parsed = Number(String(editForm.value.memberLimit).trim())
    if (!Number.isInteger(parsed) || parsed < 1) {
      notice.error(tr('人员上限必须为正整数'))
      return
    }
    nextLimit = parsed
  }

  const payload: { name?: string; member_limit?: number | null; owner_user_id?: number } = {
    member_limit: nextLimit,
  }
  if (nextName !== team.name) payload.name = nextName
  if (editForm.value.ownerUserId && editForm.value.ownerUserId !== team.owner_user_id) {
    payload.owner_user_id = editForm.value.ownerUserId
  }

  savingEdit.value = true
  try {
    await api.updateTeam(team.id, payload)
    notice.success(tr('团队设置已更新'))
    editingTeam.value = null
    await loadTeams()
  } catch (error) {
    notice.error(error instanceof Error ? error.message : tr('更新团队失败'))
  } finally {
    savingEdit.value = false
  }
}

async function archive(team: TeamItem) {
  if (archiving.value) return
  if (
    !(await appConfirm({
      title: tr('解散「{p0}」？', { p0: team.name }),
      message: tr('团队将归档，保留作品、订单和流水，解除所有人和成员关系。'),
      details: [tr('当前余额：¥{p0}', { p0: String(team.balance) })],
      confirmLabel: tr('解散团队'),
      tone: 'danger',
    }))
  ) {
    return
  }
  archiving.value = true
  try {
    await api.archiveTeam(team.id)
    if (auth.activeTeamId === team.id) await auth.refreshMe()
    notice.success(tr('团队已归档'))
    await loadTeams()
  } catch (error) {
    notice.error((error as Error).message)
  } finally {
    archiving.value = false
  }
}

async function toggleStatus(team: TeamItem) {
  try {
    await api.updateTeam(team.id, { status: team.status === 1 ? 0 : 1 })
    notice.success(team.status === 1 ? tr('团队已停用') : tr('团队已启用'))
    await loadTeams()
  } catch (error) {
    notice.error(error instanceof Error ? error.message : tr('操作失败'))
  }
}

function exportTeamsCsv() {
  if (!displayTeams.value.length) return
  downloadCsv(
    'platform-teams.csv',
    [tr('团队ID'), tr('团队名称'), tr('所有人'), tr('成员数'), tr('人员上限'), tr('余额(元)'), tr('模型配置来源'), tr('状态'), tr('创建时间')],
    displayTeams.value.map(team => [
      team.id,
      team.name,
      team.owner_username || '',
      team.member_count,
      team.member_limit === null || team.member_limit === undefined ? tr('不限') : team.member_limit,
      money(team.balance),
      team.model_config_source === 'custom' ? tr('团队自定义') : tr('平台默认'),
      statusLabel(team.status),
      formatDate(team.created_at),
    ]),
  )
  notice.success(tr('已导出团队列表 CSV'))
}

onMounted(loadTeams)
</script>

<template>
  <main class="teams-page">
    <AppPageHeader
      :title="tr('团队管理')"
      :subtitle="tr('统一管理全平台团队账户余额、成员容量、所有人归属与生命周期状态。')"
    >
      <template #actions>
        <AppButton
          type="button"
          variant="secondary"
          size="sm"
          :disabled="!displayTeams.length || loading"
          @click="exportTeamsCsv"
        >
          <Download :size="14" aria-hidden="true" />
          {{ tr('导出 CSV') }}
        </AppButton>
        <AppButton
          type="button"
          variant="secondary"
          size="sm"
          :disabled="loading"
          @click="loadTeams"
        >
          <RefreshCw :size="14" :class="{ 'is-spinning': loading }" aria-hidden="true" />
          {{ tr('刷新') }}
        </AppButton>
        <AppButton type="button" variant="primary" size="sm" @click="openCreateDialog"><Plus :size="15" aria-hidden="true" />{{ tr('新建团队') }}</AppButton>
      </template>
    </AppPageHeader>

    <AppStatRibbon
      :items="summaryStats"
      :aria-label="tr('团队管理概览指标')"
      :busy="loading"
    />

    <AppDataTableCard
      :loading="loading && !teams.length"
      :refreshing="loading && teams.length > 0"
      :loading-text="tr('正在加载团队列表…')"
      :empty="!displayTeams.length"
      :empty-icon="Building2"
      :empty-title="hasActiveFilters ? tr('没有匹配的团队') : tr('暂无团队记录')"
      :empty-description="hasActiveFilters ? tr('可调整关键词或切换状态标签后重试。') : tr('点击右上角「新建团队」创建第一个团队并指定所有人。')"
      :table-aria-label="tr('团队管理')"
      :page="page"
      :page-size="pageSize"
      :total="totalTeams"
      @page-change="changePage"
      @size-change="changePageSize"
    >
      <template #toolbar>
        <div class="toolbar-left">
          <AppSearchInput
            v-model="search"
            density="compact"
            class="teams-search"
            :aria-label="tr('搜索团队')"
            :placeholder="tr('搜索团队名称或所有人…')"
          />
          <AppSelect
            :model-value="statusFilter"
            density="compact"
            :options="statusOptions"
            :ariaLabel="tr('团队状态筛选')"
            @update:model-value="statusFilter = $event as 'unarchived' | '1' | '0' | '2'"
          />
          <AppDateRangeFilter
            v-model="dateRange"
            density="compact"
            :label="tr('创建')"
            :aria-label="tr('按创建日期筛选')"
          />
          <AppButton
            v-if="hasActiveFilters"
            type="button"
            variant="ghost"
            size="sm"
            class="toolbar-reset-btn"
            @click="resetFilters"
          >
            <RotateCcw :size="13" aria-hidden="true" />
            {{ tr('重置') }}
          </AppButton>
        </div>
      </template>

      <template #emptyActions>
        <AppButton
          v-if="hasActiveFilters"
          type="button"
          variant="secondary"
          size="sm"
          @click="resetFilters"
        >
          {{ tr('重置筛选') }}
        </AppButton>
        <AppButton type="button" variant="primary" size="sm" @click="openCreateDialog"><Plus :size="14" aria-hidden="true" />{{ tr('新建团队') }}</AppButton>
      </template>

      <table class="app-data-table team-table">
        <thead>
          <tr>
            <th scope="col">
              <AppTableSortHeader v-model:sort-by="sortBy" v-model:sort-order="sortOrder" field="name" :label="tr('团队')" />
            </th>
            <th scope="col">
              <AppTableSortHeader v-model:sort-by="sortBy" v-model:sort-order="sortOrder" field="owner" :label="tr('所有人')" />
            </th>
            <th scope="col" class="is-numeric">
              <AppTableSortHeader v-model:sort-by="sortBy" v-model:sort-order="sortOrder" field="member_count" :label="tr('成员 / 上限')" />
            </th>
            <th scope="col" class="is-numeric">
              <AppTableSortHeader v-model:sort-by="sortBy" v-model:sort-order="sortOrder" field="balance" :label="tr('余额（元）')" />
            </th>
            <th scope="col">
              <AppTableSortHeader v-model:sort-by="sortBy" v-model:sort-order="sortOrder" field="status" :label="tr('状态')" />
            </th>
            <th scope="col">
              <AppTableSortHeader v-model:sort-by="sortBy" v-model:sort-order="sortOrder" field="created_at" :label="tr('创建日期')" />
            </th>
            <th scope="col" class="col-actions">{{ tr('操作') }}</th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="team in displayTeams"
            :key="team.id"
            :class="{ 'is-row-muted': team.status !== 1 }"
          >
            <td>
              <div class="team-info-cell">
                <span class="team-icon" aria-hidden="true">
                  <Building2 :size="15" />
                </span>
                <div class="team-info-text">
                  <div class="team-name-row">
                    <span class="team-name">{{ team.name }}</span>
                    <AppBadge v-if="team.model_config_source === 'custom'" tone="info">
                      {{ tr('自定义模型') }}
                    </AppBadge>
                  </div>
                  <span class="team-id">ID #{{ team.id }}</span>
                </div>
              </div>
            </td>
            <td>
              <span class="owner-name">{{ team.owner_username || '—' }}</span>
            </td>
            <td class="is-numeric">
              <span>{{ team.member_count }}</span>
              <span class="capacity-sep"> / </span>
              <span v-if="team.member_limit === null || team.member_limit === undefined" class="unlimited-tag">{{ tr('不限') }}</span>
              <span v-else class="unlimited-tag">{{ team.member_limit }}</span>
            </td>
            <td class="is-numeric" :class="{ 'is-overdraft': Number(team.balance) < 0 }">
              ¥ {{ money(team.balance) }}
            </td>
            <td>
              <AppBadge :tone="statusTone(team.status)">{{ statusLabel(team.status) }}</AppBadge>
            </td>
            <td class="cell-date">{{ formatDate(team.created_at) }}</td>
            <td class="col-actions">
              <div v-if="team.status !== 2" class="app-table-actions">
                <AppButton type="button" variant="ghost" size="sm" @click="quotaTeam = team"><Coins :size="13" aria-hidden="true" />{{ tr('调整额度') }}</AppButton>
                <RouterLink class="row-link-btn" :to="`/members?team_id=${team.id}`">
                  <Users :size="13" aria-hidden="true" />{{ tr('成员') }}
                </RouterLink>
                <AppButton type="button" variant="ghost" size="sm" @click="openEditDialog(team)"><Pencil :size="13" aria-hidden="true" />{{ tr('编辑') }}</AppButton>
                <AppButton type="button" variant="ghost" size="sm" @click="toggleStatus(team)">
                  <component :is="team.status === 1 ? Ban : CheckCircle2" :size="13" aria-hidden="true" />{{ team.status === 1 ? tr('停用') : tr('启用') }}
                </AppButton>
                <AppButton type="button" variant="ghost" size="sm" class="danger-action" :disabled="archiving" @click="archive(team)"><Trash2 :size="13" aria-hidden="true" />{{ tr('解散团队') }}</AppButton>
              </div>
              <span v-else class="archived-note">
                <Archive :size="13" aria-hidden="true" />
                {{ tr('已归档') }}
              </span>
            </td>
          </tr>
        </tbody>
      </table>
    </AppDataTableCard>

    <TeamQuotaDialog
      v-if="quotaTeam"
      :team="quotaTeam"
      initial-mode="credit"
      @close="quotaTeam = null"
      @saved="quotaTeam = null; loadTeams()"
    />

    <!-- 新建团队弹窗 -->
    <AppModalDialog
      :open="showCreateDialog"
      :title="tr('新建团队')"
      :subtitle="tr('创建团队并指定团队所有人，所有人将自动成为该团队管理员。')"
      :icon="Building2"
      width="sm"
      as-form
      :busy="creating"
      @close="showCreateDialog = false"
      @submit="createTeam"
    >
      <label class="app-modal-field">
        <span>{{ tr('团队名称') }}</span>
        <input v-model="createForm.name" type="text" :placeholder="tr('团队名称')" required />
      </label>

      <div class="app-modal-field">
        <span>{{ tr('所有人（将自动成为该团队管理员）') }}</span>
        <AppSelect
          :model-value="createForm.ownerUserId ? String(createForm.ownerUserId) : ''"
          :options="ownerOptions"
          :ariaLabel="tr('选择团队所有人')"
          @update:model-value="selectOwner"
        />
        <p v-if="!candidates.length" class="app-modal-hint">
          {{ tr('没有可选用户，请先在「用户管理」中创建用户') }}
        </p>
      </div>

      <label class="app-modal-field">
        <span>{{ tr('人员上限（默认 3 人，留空或 0 表示不限）') }}</span>
        <input
          v-model="createForm.memberLimit"
          type="number"
          min="0"
          :placeholder="tr('默认 3 人，留空或 0 表示不限')"
        />
      </label>

      <template #footer>
        <AppButton type="button" variant="secondary" size="sm" :disabled="creating" @click="showCreateDialog = false">
          {{ tr('取消') }}
        </AppButton>
        <AppButton type="submit" variant="primary" size="sm" :loading="creating" :disabled="creating || !candidates.length">
          {{ creating ? tr('创建中…') : tr('创建') }}
        </AppButton>
      </template>
    </AppModalDialog>

    <!-- 编辑团队弹窗（名称 / 人员上限 / 所有人转移合一） -->
    <AppModalDialog
      :open="Boolean(editingTeam)"
      :title="tr('编辑团队配置')"
      :subtitle="editingTeam ? `ID #${editingTeam.id} · ${tr('当前成员 {p0} 人', { p0: editingTeam.member_count })}` : ''"
      :icon="Pencil"
      width="md"
      as-form
      :busy="savingEdit"
      @close="editingTeam = null"
      @submit="submitEditTeam"
    >
      <label class="app-modal-field">
        <span>{{ tr('团队名称') }}</span>
        <input v-model="editForm.name" type="text" maxlength="100" required :placeholder="tr('请输入团队名称')" />
      </label>

      <div class="app-modal-field">
        <span>{{ tr('人员上限快捷设置') }}</span>
        <div class="preset-pills">
          <button
            type="button"
            class="preset-pill"
            :class="{ 'is-active': editForm.unlimited }"
            @click="applyEditLimitPreset(null)"
          >
            {{ tr('不限人数') }}
          </button>
          <button
            v-for="num in [3, 5, 10, 20, 50]"
            :key="num"
            type="button"
            class="preset-pill"
            :class="{ 'is-active': !editForm.unlimited && Number(editForm.memberLimit) === num }"
            @click="applyEditLimitPreset(num)"
          >
            {{ num }} {{ tr('人') }}
          </button>
        </div>
        <input
          v-model="editForm.memberLimit"
          type="number"
          min="1"
          step="1"
          :disabled="editForm.unlimited"
          :placeholder="editForm.unlimited ? tr('当前为不限成员人数') : tr('输入自定义正整数上限')"
        />
      </div>

      <div v-if="ownerOptions.length" class="app-modal-field">
        <span>{{ tr('团队所有人') }}</span>
        <AppSelect
          :model-value="editForm.ownerUserId ? String(editForm.ownerUserId) : ''"
          :options="ownerOptions"
          :ariaLabel="tr('变更团队所有人')"
          @update:model-value="selectEditOwner"
        />
        <p class="app-modal-hint">
          {{ tr('每个账号最多拥有一个团队；变更所有人后，新所有人会自动升为该团队管理员。') }}
        </p>
      </div>

      <template #footer>
        <AppButton type="button" variant="secondary" size="sm" :disabled="savingEdit" @click="editingTeam = null">
          {{ tr('取消') }}
        </AppButton>
        <AppButton type="submit" variant="primary" size="sm" :loading="savingEdit">
          {{ tr('保存修改') }}
        </AppButton>
      </template>
    </AppModalDialog>
  </main>
</template>

<style scoped>
.teams-page {
  display: flex;
  flex-direction: column;
  gap: 16px;
  min-height: 100%;
  padding: 26px 30px 56px;
  color: var(--app-text);
  background: var(--app-canvas);
}

.teams-page :deep(.app-page-header) {
  margin-bottom: 0;
}

.toolbar-left,
.toolbar-right {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
}

.toolbar-right {
  margin-left: auto;
}

.teams-search {
  flex: 0 1 215px;
  min-width: 185px;
  max-width: 230px;
}

.capacity-sep {
  color: var(--app-text-muted);
}

.team-info-cell {
  display: flex;
  align-items: center;
  gap: 8px;
  white-space: nowrap;
}

.toolbar-reset-btn {
  height: 34px;
  padding: 0 10px;
}

.team-icon {
  display: grid;
  width: 32px;
  height: 32px;
  flex: 0 0 auto;
  place-items: center;
  border-radius: 9px;
  color: var(--app-accent);
  background: var(--app-accent-soft);
}

.team-info-text {
  display: flex;
  flex-direction: column;
  gap: 1px;
}

.team-name-row {
  display: flex;
  align-items: center;
  gap: 6px;
}

.team-name {
  color: var(--app-text);
  font-weight: 640;
}

.team-id {
  color: var(--app-text-muted);
  font-size: 11px;
  font-variant-numeric: tabular-nums;
}

.owner-name {
  color: var(--app-text);
  white-space: nowrap;
}

.unlimited-tag {
  color: var(--app-text-secondary);
}

.is-overdraft {
  color: #dc2626;
  font-weight: 680;
}

.cell-date {
  color: var(--app-text-secondary);
  font-size: 12px;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}

.row-link-btn {
  display: inline-flex;
  height: 30px;
  align-items: center;
  gap: 5px;
  padding: 0 9px;
  border-radius: 8px;
  color: var(--app-text-secondary);
  font-size: 12px;
  font-weight: 560;
  text-decoration: none;
  transition: background-color 140ms ease, color 140ms ease;
}

.row-link-btn:hover {
  color: var(--app-text);
  background: var(--app-surface-hover);
}

.danger-action {
  color: #dc2626;
}

.danger-action:hover:not(:disabled) {
  color: #b91c1c;
  background: color-mix(in srgb, #ef4444 12%, var(--app-surface));
}

.archived-note {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  color: var(--app-text-muted);
  font-size: 12px;
}

.preset-pills {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-bottom: 4px;
}

.preset-pill {
  height: 30px;
  padding: 0 11px;
  border: 1px solid var(--app-border);
  border-radius: 8px;
  color: var(--app-text-secondary);
  background: var(--app-surface-muted);
  font: inherit;
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
  transition: all 140ms ease;
}

.preset-pill:hover {
  color: var(--app-text);
  border-color: var(--app-border-strong);
}

.preset-pill.is-active {
  color: var(--app-accent);
  border-color: var(--app-accent);
  background: var(--app-accent-soft);
}

.is-spinning {
  animation: teams-spin 900ms linear infinite;
}

@keyframes teams-spin {
  to {
    transform: rotate(360deg);
  }
}

@media (max-width: 760px) {
  .teams-page {
    padding: 18px 16px 40px;
  }

  .toolbar-right {
    width: 100%;
    margin-left: 0;
  }

  .teams-search {
    flex: 1 1 180px;
    max-width: none;
  }
}
</style>
