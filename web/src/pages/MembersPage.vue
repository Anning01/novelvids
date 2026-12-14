<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import {
  AlertTriangle,
  Ban,
  CheckCircle2,
  Coins,
  Copy,
  Download,
  KeyRound,
  Link2,
  RefreshCw,
  RotateCcw,
  ShieldCheck,
  SlidersHorizontal,
  Trash2,
  UserCheck,
  UserPlus,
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
import { appConfirm } from '@/shared/confirmDialog'
import { downloadCsv } from '@/shared/csvExport'
import type { DateRangeValue } from '@/shared/dateRange'
import { notice } from '@/shared/notice'
import { useAuthStore } from '@/features/auth/authStore'
import type { MemberItem, TeamItem, TeamRole } from '@/types'

const auth = useAuthStore()
const route = useRoute()

const teams = ref<TeamItem[]>([])
const selectedTeamId = ref<number | null>(null)
const members = ref<MemberItem[]>([])
const loading = ref(false)
const page = ref(1)
const pageSize = ref(20)
const totalMembers = ref(0)
const memberLimit = ref<number | null>(null)
const summaryData = ref<{
  total_members: number
  active_members: number
  disabled_members: number
  total_cost: string | number
} | null>(null)

const search = ref('')
const debouncedSearch = ref('')
const roleFilter = ref<'all' | TeamRole>('all')
const statusFilter = ref<'all' | '1' | '0'>('all')
const dateRange = ref<DateRangeValue>({ startDate: '', endDate: '' })
const sortBy = ref<string | null>(null)
const sortOrder = ref<TableSortOrder>(null)
let searchTimer: ReturnType<typeof setTimeout> | null = null

const inviteRole = ref<TeamRole>('creator')
const inviteLink = ref('')
const creatingInvite = ref(false)

// ---- 弹窗状态（彻底替代 window.prompt） ----
const limitTarget = ref<MemberItem | null>(null)
const limitInput = ref('')
const limitUnlimited = ref(false)
const savingLimit = ref(false)

const passwordTarget = ref<MemberItem | null>(null)
const newPasswordInput = ref('')
const savingPassword = ref(false)

const showTeamLimitModal = ref(false)
const teamLimitInput = ref('3')
const teamLimitUnlimited = ref(false)
const savingTeamLimit = ref(false)

const roleOptions = computed(() => [
  { value: 'creator', label: tr('创作者') },
  { value: 'viewer', label: tr('查看者') },
  { value: 'admin', label: tr('团队管理员') },
])

const roleFilterOptions = computed(() => [
  { value: 'all', label: tr('全部角色') },
  { value: 'admin', label: tr('团队管理员') },
  { value: 'creator', label: tr('创作者') },
  { value: 'viewer', label: tr('查看者') },
])

const statusFilterOptions = computed(() => [
  { value: 'all', label: tr('全部状态') },
  { value: '1', label: tr('正常') },
  { value: '0', label: tr('已禁用') },
])

const teamId = computed<number | undefined>(() => {
  if (auth.isSuperAdmin) return selectedTeamId.value ?? auth.membership?.team_id ?? undefined
  return auth.membership?.team_id
})

const currentTeamName = computed(() => {
  if (auth.isSuperAdmin && selectedTeamId.value) {
    return teams.value.find(item => item.id === selectedTeamId.value)?.name || auth.membership?.team_name || ''
  }
  return auth.membership?.team_name || ''
})

const currentTeamBalance = computed(() => {
  if (auth.isSuperAdmin && selectedTeamId.value) {
    const matched = teams.value.find(item => item.id === selectedTeamId.value)
    if (matched) return money(matched.balance)
  }
  return auth.membership?.team_balance !== undefined && auth.membership?.team_balance !== null
    ? money(auth.membership.team_balance)
    : '—'
})

const effectiveTotalCount = computed(() => summaryData.value?.total_members ?? totalMembers.value)

const isLimitReached = computed(() => {
  if (memberLimit.value === null || memberLimit.value === undefined) return false
  return effectiveTotalCount.value >= memberLimit.value
})

const hasActiveFilters = computed(
  () =>
    Boolean(debouncedSearch.value.trim())
    || roleFilter.value !== 'all'
    || statusFilter.value !== 'all'
    || Boolean(dateRange.value.startDate || dateRange.value.endDate)
    || Boolean(sortBy.value && sortOrder.value),
)

const displayMembers = computed(() => {
  if (!sortBy.value || !sortOrder.value) return members.value
  const dir = sortOrder.value === 'asc' ? 1 : -1
  return [...members.value].sort((a, b) => {
    switch (sortBy.value) {
      case 'username':
        return displayMemberAccount(a).localeCompare(displayMemberAccount(b), 'zh-CN') * dir
      case 'nickname':
        return (a.nickname || '').localeCompare(b.nickname || '', 'zh-CN') * dir
      case 'role':
        return a.role.localeCompare(b.role) * dir
      case 'status':
        return (a.status - b.status) * dir
      case 'joined_at':
        return (a.joined_at || '').localeCompare(b.joined_at || '') * dir
      case 'total_cost':
        return (Number(a.total_cost || 0) - Number(b.total_cost || 0)) * dir
      case 'cost_limit': {
        const la = a.cost_limit === null || a.cost_limit === undefined ? Number.POSITIVE_INFINITY : Number(a.cost_limit)
        const lb = b.cost_limit === null || b.cost_limit === undefined ? Number.POSITIVE_INFINITY : Number(b.cost_limit)
        return (la - lb) * dir
      }
      default:
        return 0
    }
  })
})

const summaryStats = computed<AppStatRibbonItem[]>(() => {
  const totalCount = effectiveTotalCount.value
  const activeCount = summaryData.value?.active_members
    ?? members.value.filter(m => m.status === 1).length
  const disabledCount = summaryData.value?.disabled_members
    ?? members.value.filter(m => m.status !== 1).length
  const totalCostVal = summaryData.value?.total_cost
    ?? members.value.reduce((acc, item) => acc + Number(item.total_cost || 0), 0)

  return [
    {
      key: 'total',
      label: tr('当前成员规模'),
      value: memberLimit.value !== null && memberLimit.value !== undefined
        ? `${totalCount} / ${memberLimit.value}`
        : totalCount,
      unit: tr('人'),
      hint: memberLimit.value !== null && memberLimit.value !== undefined
        ? (isLimitReached.value ? tr('已满员') : tr('可继续邀请'))
        : tr('不限人数'),
      icon: Users,
      tone: isLimitReached.value ? 'warning' : 'accent',
    },
    {
      key: 'active',
      label: tr('正常可用成员'),
      value: activeCount,
      unit: tr('人'),
      hint: disabledCount > 0 ? tr('已禁用 {p0} 人', { p0: disabledCount }) : tr('全部正常'),
      icon: UserCheck,
      tone: 'success',
    },
    {
      key: 'cost',
      label: tr('成员累计消耗'),
      value: `¥${money(totalCostVal)}`,
      icon: Coins,
      tone: 'info',
    },
    {
      key: 'balance',
      label: tr('团队当前余额'),
      value: currentTeamBalance.value === '—' ? '—' : `¥${currentTeamBalance.value}`,
      hint: currentTeamName.value || undefined,
      icon: Wallet,
      tone: 'accent',
    },
  ]
})

function isSelf(member: MemberItem) {
  return auth.user !== null && member.user_id === auth.user.id
}

function displayMemberAccount(member: MemberItem) {
  return member.username.startsWith('qiling-') ? (member.nickname || tr('微信用户')) : member.username
}

function roleLabel(role: TeamRole) {
  if (role === 'admin') return tr('团队管理员')
  if (role === 'viewer') return tr('查看者')
  return tr('创作者')
}

const money = (value: number | string | null | undefined) => {
  const parsed = Number(value ?? 0)
  return Number.isFinite(parsed) ? parsed.toFixed(2) : '0.00'
}

function limitUsageRatio(member: MemberItem): number | null {
  if (member.cost_limit === null || member.cost_limit === undefined) return null
  const limit = Number(member.cost_limit)
  if (!Number.isFinite(limit) || limit <= 0) return null
  const used = Number(member.total_cost || 0)
  return Math.min(100, Math.round((used / limit) * 100))
}

watch(search, value => {
  if (searchTimer) clearTimeout(searchTimer)
  searchTimer = setTimeout(() => {
    debouncedSearch.value = value.trim()
    page.value = 1
    void loadMembers()
  }, 220)
})

watch([roleFilter, statusFilter, sortBy, sortOrder], () => {
  page.value = 1
  void loadMembers()
})

watch(
  dateRange,
  () => {
    page.value = 1
    void loadMembers()
  },
  { deep: true },
)

watch(
  () => route.query.team_id,
  queryTeamId => {
    if (!auth.isSuperAdmin || !queryTeamId) return
    const parsed = Number(queryTeamId)
    if (Number.isInteger(parsed) && parsed > 0 && parsed !== selectedTeamId.value) {
      selectedTeamId.value = parsed
      page.value = 1
      void loadMembers()
    }
  },
)

onBeforeUnmount(() => {
  if (searchTimer) clearTimeout(searchTimer)
})

function selectTeam(value: string) {
  const id = Number(value)
  if (id === selectedTeamId.value) return
  selectedTeamId.value = id
  inviteLink.value = ''
  page.value = 1
  void loadMembers()
}

function selectMemberRole(member: MemberItem, role: string) {
  if (member.role === role) return
  member.role = role as TeamRole
  void changeRole(member)
}

async function loadTeams() {
  if (!auth.isSuperAdmin) return
  const response = await api.teams()
  teams.value = response.data.items
  if (!selectedTeamId.value && teams.value.length) {
    const fromQuery = Number(route.query.team_id)
    if (fromQuery && teams.value.some(t => t.id === fromQuery)) {
      selectedTeamId.value = fromQuery
    } else if (auth.activeTeamId && teams.value.some(t => t.id === auth.activeTeamId)) {
      selectedTeamId.value = auth.activeTeamId
    } else {
      selectedTeamId.value = teams.value[0]!.id
    }
  }
}

async function loadMembers() {
  if (!teamId.value) return
  loading.value = true
  try {
    const filters = hasActiveFilters.value
      ? {
          search: debouncedSearch.value || undefined,
          role: roleFilter.value !== 'all' ? roleFilter.value : undefined,
          status: statusFilter.value !== 'all' ? Number(statusFilter.value) : undefined,
          start_date: dateRange.value.startDate || undefined,
          end_date: dateRange.value.endDate || undefined,
          sort_by: sortBy.value && sortOrder.value ? sortBy.value : undefined,
          sort_order: sortBy.value && sortOrder.value ? sortOrder.value : undefined,
        }
      : undefined
    const response = filters
      ? await api.teamMembers(page.value, pageSize.value, teamId.value, filters)
      : await api.teamMembers(page.value, pageSize.value, teamId.value)
    members.value = response.data.items
    totalMembers.value = response.data.pagination.total
    if (response.data.member_limit !== undefined) {
      memberLimit.value = response.data.member_limit
    } else {
      memberLimit.value = auth.membership?.member_limit ?? null
    }
    if (response.data.summary) {
      summaryData.value = response.data.summary as typeof summaryData.value
    } else if (!hasActiveFilters.value) {
      summaryData.value = null
    }
    if (!members.value.length && page.value > 1) {
      page.value -= 1
      await loadMembers()
    }
  } catch (error) {
    notice.error(error instanceof Error ? error.message : tr('加载成员失败'))
  } finally {
    loading.value = false
  }
}

function resetFilters() {
  if (searchTimer) clearTimeout(searchTimer)
  search.value = ''
  debouncedSearch.value = ''
  roleFilter.value = 'all'
  statusFilter.value = 'all'
  dateRange.value = { startDate: '', endDate: '' }
  sortBy.value = null
  sortOrder.value = null
  page.value = 1
  void loadMembers()
}

function formatJoinedAt(raw?: string | null): string {
  if (!raw) return '—'
  const date = new Date(raw)
  if (Number.isNaN(date.getTime())) return raw.slice(0, 10)
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`
}

function changePage(next: number) {
  page.value = next
  void loadMembers()
}

function changePageSize(size: number) {
  pageSize.value = size
  page.value = 1
  void loadMembers()
}

async function createInvite() {
  if (!teamId.value) return
  creatingInvite.value = true
  try {
    const response = await api.createTeamInvite(inviteRole.value, teamId.value)
    inviteLink.value = `${window.location.origin}/#/invite/${response.data.token}`
    notice.success(tr('邀请链接已生成（24 小时内有效）'))
  } catch (error) {
    notice.error(error instanceof Error ? error.message : tr('生成邀请链接失败'))
  } finally {
    creatingInvite.value = false
  }
}

async function copyInvite() {
  if (!inviteLink.value) return
  try {
    await navigator.clipboard.writeText(inviteLink.value)
    notice.success(tr('链接已复制'))
  } catch {
    notice.error(tr('复制失败，请手动复制'))
  }
}

async function changeRole(member: MemberItem) {
  try {
    await api.updateTeamMember(member.user_id, { role: member.role }, teamId.value)
    notice.success(tr('角色已更新'))
  } catch (error) {
    notice.error(error instanceof Error ? error.message : tr('更新角色失败'))
    await loadMembers()
  }
}

async function toggleStatus(member: MemberItem) {
  try {
    await api.updateTeamMember(member.user_id, { status: member.status === 1 ? 0 : 1 }, teamId.value)
    notice.success(member.status === 1 ? tr('成员已禁用') : tr('成员已启用'))
    await loadMembers()
  } catch (error) {
    notice.error(error instanceof Error ? error.message : tr('操作失败'))
  }
}

// ---- 消费限额弹窗 ----
function openLimitModal(member: MemberItem) {
  limitTarget.value = member
  const hasLimit = member.cost_limit !== null && member.cost_limit !== undefined && Number(member.cost_limit) > 0
  limitUnlimited.value = !hasLimit
  limitInput.value = hasLimit ? money(member.cost_limit) : ''
}

function applyLimitPreset(amount: number | null) {
  if (amount === null) {
    limitUnlimited.value = true
    limitInput.value = ''
  } else {
    limitUnlimited.value = false
    limitInput.value = String(amount)
  }
}

async function submitLimitModal() {
  const member = limitTarget.value
  if (!member) return
  let parsed: number | null = null
  if (!limitUnlimited.value && limitInput.value.trim() !== '') {
    const num = Number(limitInput.value.trim())
    if (Number.isNaN(num) || num < 0) {
      notice.error(tr('请输入有效的非负金额'))
      return
    }
    parsed = num === 0 ? null : num
  }
  savingLimit.value = true
  try {
    await api.setTeamMemberLimit(member.user_id, parsed, teamId.value)
    notice.success(tr('限额已更新'))
    limitTarget.value = null
    await loadMembers()
  } catch (error) {
    notice.error(error instanceof Error ? error.message : tr('设置限额失败'))
  } finally {
    savingLimit.value = false
  }
}

// ---- 重置密码弹窗 ----
function openPasswordModal(member: MemberItem) {
  passwordTarget.value = member
  newPasswordInput.value = ''
}

function generateRandomPassword() {
  const chars = 'ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789!@#$%'
  let out = ''
  for (let i = 0; i < 12; i += 1) {
    out += chars[Math.floor(Math.random() * chars.length)]
  }
  newPasswordInput.value = out
}

async function submitPasswordModal() {
  const member = passwordTarget.value
  if (!member) return
  if (newPasswordInput.value.length < 8) {
    notice.error(tr('新密码长度至少 8 位'))
    return
  }
  savingPassword.value = true
  try {
    await api.resetTeamMemberPassword(member.user_id, { new_password: newPasswordInput.value }, teamId.value)
    notice.success(tr('密码已重置'))
    passwordTarget.value = null
  } catch (error) {
    notice.error(error instanceof Error ? error.message : tr('重置密码失败'))
  } finally {
    savingPassword.value = false
  }
}

// ---- 修改团队人数上限弹窗（超管） ----
function openTeamLimitModal() {
  if (!teamId.value) return
  const hasLimit = memberLimit.value !== null && memberLimit.value !== undefined && memberLimit.value > 0
  teamLimitUnlimited.value = !hasLimit
  teamLimitInput.value = hasLimit ? String(memberLimit.value) : '10'
  showTeamLimitModal.value = true
}

function applyTeamLimitPreset(limit: number | null) {
  if (limit === null) {
    teamLimitUnlimited.value = true
  } else {
    teamLimitUnlimited.value = false
    teamLimitInput.value = String(limit)
  }
}

async function submitTeamLimitModal() {
  if (!teamId.value) return
  let parsed: number | null = null
  if (!teamLimitUnlimited.value && String(teamLimitInput.value).trim() !== '') {
    const num = Number(String(teamLimitInput.value).trim())
    if (!Number.isInteger(num) || num < 1) {
      notice.error(tr('人员上限必须为正整数'))
      return
    }
    parsed = num
  }
  savingTeamLimit.value = true
  try {
    await api.updateTeam(teamId.value, { member_limit: parsed })
    notice.success(tr('人员上限已更新'))
    showTeamLimitModal.value = false
    await loadMembers()
    if (auth.isSuperAdmin) await loadTeams()
  } catch (error) {
    notice.error(error instanceof Error ? error.message : tr('设置上限失败'))
  } finally {
    savingTeamLimit.value = false
  }
}

// ---- 移除成员（统一确认弹窗） ----
async function removeMember(member: MemberItem) {
  const label = member.nickname || displayMemberAccount(member)
  const confirmed = await appConfirm({
    title: tr('移除团队成员'),
    message: tr('确认将「{p0}」移出当前团队吗？移出后该成员将无法继续使用团队额度与资产，历史消耗记录会保留。', { p0: label }),
    details: [tr('成员历史消耗：¥{p0}', { p0: money(member.total_cost) })],
    confirmLabel: tr('确认移除'),
    tone: 'danger',
  })
  if (!confirmed) return
  try {
    await api.removeTeamMember(member.user_id, teamId.value)
    notice.success(tr('成员已移除'))
    await loadMembers()
  } catch (error) {
    notice.error(error instanceof Error ? error.message : tr('移除成员失败'))
  }
}

function exportMembersCsv() {
  if (!members.value.length) return
  downloadCsv(
    `team-members-${teamId.value ?? 'export'}.csv`,
    [tr('用户ID'), tr('账号'), tr('昵称'), tr('角色'), tr('状态'), tr('加入时间'), tr('历史消耗(元)'), tr('消费限额(元)')],
    members.value.map(item => [
      item.user_id,
      displayMemberAccount(item),
      item.nickname || '',
      roleLabel(item.role),
      item.status === 1 ? tr('正常') : tr('已禁用'),
      formatJoinedAt(item.joined_at),
      money(item.total_cost),
      item.cost_limit === null || item.cost_limit === undefined ? tr('不限') : money(item.cost_limit),
    ]),
  )
  notice.success(tr('已导出当前页成员 CSV'))
}

async function refreshAll() {
  await loadTeams()
  await loadMembers()
}

onMounted(async () => {
  await loadTeams()
  await loadMembers()
})
</script>

<template>
  <main class="members-page">
    <AppPageHeader
      :title="tr('成员管理')"
      :subtitle="tr('通过 24 小时有效邀请链接招募协作成员，精细管控成员角色权限、个人消费限额与启用状态。')"
    >
      <template #badge>
        <AppBadge
          v-if="memberLimit !== null && memberLimit !== undefined"
          :tone="isLimitReached ? 'warning' : 'accent'"
          class="capacity-badge"
          :class="{ 'is-limit': isLimitReached }"
        >
          {{ tr('上限 {p0} 人', { p0: memberLimit }) }}
        </AppBadge>
        <AppBadge v-else tone="info">{{ tr('人数不限') }}</AppBadge>
      </template>

      <template #actions>
        <div v-if="auth.isSuperAdmin" class="team-picker">
          <span class="team-picker__label">{{ tr('团队') }}</span>
          <AppSelect
            density="compact"
            :model-value="String(selectedTeamId ?? '')"
            :options="teams.map(team => ({ value: String(team.id), label: team.name }))"
            :ariaLabel="tr('团队')"
            :disabled="!teams.length"
            @update:model-value="selectTeam"
          />
          <AppButton v-if="teamId" type="button" variant="secondary" size="sm" @click="openTeamLimitModal">{{ tr('修改上限') }}</AppButton>
        </div>

        <AppButton
          type="button"
          variant="secondary"
          size="sm"
          :disabled="!members.length || loading"
          @click="exportMembersCsv"
        >
          <Download :size="14" aria-hidden="true" />
          {{ tr('导出 CSV') }}
        </AppButton>

        <AppButton
          type="button"
          variant="secondary"
          size="sm"
          :disabled="loading"
          @click="refreshAll"
        >
          <RefreshCw :size="14" :class="{ 'is-spinning': loading }" aria-hidden="true" />
          {{ tr('刷新') }}
        </AppButton>
      </template>
    </AppPageHeader>

    <AppStatRibbon
      :items="summaryStats"
      :aria-label="tr('团队成员概览')"
      :busy="loading"
    />

    <!-- 邀请成员卡片 -->
    <section class="invite-panel">
      <div class="invite-panel__main">
        <div class="invite-panel__title-col">
          <div class="invite-panel__heading">
            <span class="invite-panel__icon" aria-hidden="true">
              <UserPlus :size="16" />
            </span>
            <div>
              <div class="invite-panel__title-row">
                <h2>{{ tr('邀请成员') }}</h2>
                <span class="limit-hint">
                  {{ tr('团队人数上限：{p0}', { p0: memberLimit !== null && memberLimit !== undefined ? `${memberLimit} 人` : tr('不限') }) }}
                </span>
              </div>
              <p class="invite-panel__desc">
                {{ tr('邀请链接 24 小时有效，受邀成员登录后确认即可按指定角色加入团队。') }}
                <span v-if="!auth.isSuperAdmin" class="contact-admin-tip">
                  · {{ tr('如需扩容人员上限，请联系平台超级管理员') }}
                </span>
              </p>
            </div>
          </div>
        </div>

        <div class="invite-controls">
          <AppSelect
            density="compact"
            :model-value="inviteRole"
            :options="roleOptions"
            :ariaLabel="tr('邀请角色')"
            @update:model-value="inviteRole = $event as TeamRole"
          />
          <AppButton
            type="button"
            variant="primary"
            size="sm"
            :loading="creatingInvite"
            :disabled="creatingInvite || isLimitReached"
            :title="isLimitReached ? tr('团队人数已达上限，如需扩容请联系平台超级管理员') : ''"
            @click="createInvite"
          >
            <Link2 :size="14" aria-hidden="true" />
            {{ creatingInvite ? tr('生成中…') : tr('生成邀请链接') }}
          </AppButton>
        </div>
      </div>

      <div v-if="isLimitReached" class="limit-warning-banner" role="alert">
        <AlertTriangle :size="16" class="limit-warning-icon" aria-hidden="true" />
        <span>
          {{ tr('当前团队人数已达上限（{p0} 人），新成员将无法加入。如需扩容，请联系平台超级管理员。', { p0: memberLimit }) }}
        </span>
      </div>

      <div v-if="inviteLink" class="invite-link-row">
        <input :value="inviteLink" type="text" readonly :aria-label="tr('团队邀请链接')" />
        <AppButton type="button" variant="secondary" size="sm" @click="copyInvite">
          <Copy :size="13" aria-hidden="true" />
          {{ tr('复制链接') }}
        </AppButton>
      </div>
    </section>

    <!-- 统一成员数据表 -->
    <AppDataTableCard
      :loading="loading && !members.length"
      :refreshing="loading && members.length > 0"
      :loading-text="tr('正在加载成员列表…')"
      :empty="!members.length"
      :empty-icon="Users"
      :empty-title="hasActiveFilters ? tr('没有符合筛选条件的成员') : tr('当前团队暂无成员')"
      :empty-description="hasActiveFilters ? tr('请尝试清空关键词或切换角色/状态筛选。') : tr('点击上方「生成邀请链接」邀请协作成员加入。')"
      :table-aria-label="tr('成员列表')"
      :page="page"
      :page-size="pageSize"
      :total="totalMembers"
      @page-change="changePage"
      @size-change="changePageSize"
    >
      <template #toolbar>
        <div class="toolbar-left">
          <AppSearchInput
            v-model="search"
            density="compact"
            class="members-search"
            :aria-label="tr('搜索成员')"
            :placeholder="tr('搜索用户名或昵称…')"
          />
          <AppSelect
            :model-value="roleFilter"
            density="compact"
            :options="roleFilterOptions"
            :ariaLabel="tr('角色筛选')"
            @update:model-value="roleFilter = $event as 'all' | TeamRole"
          />
          <AppSelect
            v-model="statusFilter"
            density="compact"
            :options="statusFilterOptions"
            :ariaLabel="tr('成员状态筛选')"
          />
          <AppDateRangeFilter
            v-model="dateRange"
            density="compact"
            :label="tr('加入')"
            :aria-label="tr('按加入时间筛选')"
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

        <div class="toolbar-right">
          <span class="section-count-label">{{ tr('成员列表（') }}{{ totalMembers }}）</span>
          <span
            v-if="memberLimit !== null && memberLimit !== undefined"
            class="capacity-ratio"
          >
            {{ tr('当前成员：{p0} / {p1} 人', { p0: effectiveTotalCount, p1: memberLimit }) }}
          </span>
        </div>
      </template>

      <template v-if="hasActiveFilters" #emptyActions>
        <AppButton type="button" variant="secondary" size="sm" @click="resetFilters">
          {{ tr('清空筛选') }}
        </AppButton>
      </template>

      <table class="app-data-table member-table">
        <thead>
          <tr>
            <th scope="col">
              <AppTableSortHeader v-model:sort-by="sortBy" v-model:sort-order="sortOrder" field="username" :label="tr('成员账号')" />
            </th>
            <th scope="col">
              <AppTableSortHeader v-model:sort-by="sortBy" v-model:sort-order="sortOrder" field="nickname" :label="tr('昵称')" />
            </th>
            <th scope="col">
              <AppTableSortHeader v-model:sort-by="sortBy" v-model:sort-order="sortOrder" field="role" :label="tr('角色')" />
            </th>
            <th scope="col">
              <AppTableSortHeader v-model:sort-by="sortBy" v-model:sort-order="sortOrder" field="status" :label="tr('状态')" />
            </th>
            <th scope="col">
              <AppTableSortHeader v-model:sort-by="sortBy" v-model:sort-order="sortOrder" field="joined_at" :label="tr('加入时间')" />
            </th>
            <th scope="col" class="is-numeric">
              <AppTableSortHeader v-model:sort-by="sortBy" v-model:sort-order="sortOrder" field="total_cost" :label="tr('历史消耗（元）')" />
            </th>
            <th scope="col" class="is-numeric">
              <AppTableSortHeader v-model:sort-by="sortBy" v-model:sort-order="sortOrder" field="cost_limit" :label="tr('消费限额（元）')" />
            </th>
            <th scope="col" class="col-actions">{{ tr('操作') }}</th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="member in displayMembers"
            :key="member.user_id"
            :class="{ 'is-row-muted': member.status !== 1 }"
          >
            <td>
              <div class="member-identity">
                <span class="member-avatar" aria-hidden="true">
                  {{ (member.nickname || displayMemberAccount(member)).slice(0, 1).toUpperCase() }}
                </span>
                <div class="member-identity__text">
                  <div class="member-account-line">
                    <span class="member-account">{{ displayMemberAccount(member) }}</span>
                    <span v-if="isSelf(member)" class="self-mark">{{ tr('本人') }}</span>
                  </div>
                  <span class="member-uid">UID #{{ member.user_id }}</span>
                </div>
              </div>
            </td>
            <td class="cell-nickname">{{ member.nickname || '—' }}</td>
            <td>
              <AppSelect
                density="compact"
                :model-value="member.role"
                :options="roleOptions"
                :ariaLabel="tr('角色') + ' · ' + member.username"
                :disabled="isSelf(member)"
                @update:model-value="selectMemberRole(member, $event)"
              />
            </td>
            <td>
              <AppBadge :tone="member.status === 1 ? 'success' : 'danger'">
                {{ member.status === 1 ? tr('正常') : tr('已禁用') }}
              </AppBadge>
            </td>
            <td class="cell-joined">{{ formatJoinedAt(member.joined_at) }}</td>
            <td class="is-numeric">
              <span class="cost-amount">¥{{ money(member.total_cost) }}</span>
            </td>
            <td class="is-numeric">
              <div v-if="member.cost_limit === null || member.cost_limit === undefined" class="limit-cell">
                <AppBadge tone="neutral">{{ tr('不限') }}</AppBadge>
              </div>
              <div v-else class="limit-cell is-capped">
                <span class="limit-amount">¥{{ money(member.cost_limit) }}</span>
                <div v-if="limitUsageRatio(member) !== null" class="limit-progress">
                  <span
                    class="limit-progress__bar"
                    :class="{ 'is-high': (limitUsageRatio(member) ?? 0) >= 85 }"
                    :style="{ width: `${limitUsageRatio(member)}%` }"
                  />
                </div>
              </div>
            </td>
            <td class="col-actions">
              <template v-if="isSelf(member)">
                <span class="self-lock-note">{{ tr('不可操作本人') }}</span>
              </template>
              <div v-else class="app-table-actions">
                <AppButton type="button" variant="ghost" size="sm" @click="openLimitModal(member)"><SlidersHorizontal :size="13" aria-hidden="true" />{{ tr('限额') }}</AppButton>
                <AppButton type="button" variant="ghost" size="sm" @click="toggleStatus(member)">
                  <component :is="member.status === 1 ? Ban : CheckCircle2" :size="13" aria-hidden="true" />{{ member.status === 1 ? tr('禁用') : tr('启用') }}
                </AppButton>
                <AppButton v-if="auth.provider === 'password'" type="button" variant="ghost" size="sm" @click="openPasswordModal(member)"><KeyRound :size="13" aria-hidden="true" />{{ tr('重置密码') }}</AppButton>
                <AppButton type="button" variant="ghost" size="sm" class="danger-action" @click="removeMember(member)"><Trash2 :size="13" aria-hidden="true" />{{ tr('移除') }}</AppButton>
              </div>
            </td>
          </tr>
        </tbody>
      </table>
    </AppDataTableCard>

    <!-- 1. 设置成员消费限额弹窗 -->
    <AppModalDialog
      :open="Boolean(limitTarget)"
      :title="tr('设置成员消费限额')"
      :subtitle="limitTarget ? tr('成员：{p0}（已累计消耗 ¥{p1}）', { p0: limitTarget.nickname || displayMemberAccount(limitTarget), p1: money(limitTarget.total_cost) }) : ''"
      :icon="SlidersHorizontal"
      width="sm"
      as-form
      :busy="savingLimit"
      @close="limitTarget = null"
      @submit="submitLimitModal"
    >
      <div class="preset-pills">
        <button
          type="button"
          class="preset-pill"
          :class="{ 'is-active': limitUnlimited }"
          @click="applyLimitPreset(null)"
        >
          {{ tr('不限额度') }}
        </button>
        <button
          v-for="amt in [50, 100, 300, 500, 1000]"
          :key="amt"
          type="button"
          class="preset-pill"
          :class="{ 'is-active': !limitUnlimited && Number(limitInput) === amt }"
          @click="applyLimitPreset(amt)"
        >
          ¥{{ amt }}
        </button>
      </div>

      <label class="app-modal-field">
        <span>{{ tr('累计消费上限（元）') }}</span>
        <input
          v-model="limitInput"
          type="number"
          min="0"
          step="0.01"
          :disabled="limitUnlimited"
          :placeholder="limitUnlimited ? tr('当前为不限个人消费额度') : tr('输入限额金额，0 或留空为不限')"
          @input="limitUnlimited = false"
        />
      </label>
      <p class="app-modal-hint">
        {{ tr('当该成员累计历史消耗达到限额后，系统将自动拦截其后续 AI 生成请求，不影响团队其他成员。') }}
      </p>

      <template #footer>
        <AppButton type="button" variant="secondary" size="sm" :disabled="savingLimit" @click="limitTarget = null">
          {{ tr('取消') }}
        </AppButton>
        <AppButton type="submit" variant="primary" size="sm" :loading="savingLimit">
          {{ tr('保存限额') }}
        </AppButton>
      </template>
    </AppModalDialog>

    <!-- 2. 重置成员密码弹窗 -->
    <AppModalDialog
      :open="Boolean(passwordTarget)"
      :title="tr('重置成员登录密码')"
      :subtitle="passwordTarget ? tr('目标账号：{p0}', { p0: passwordTarget.username }) : ''"
      :icon="KeyRound"
      width="sm"
      as-form
      :busy="savingPassword"
      @close="passwordTarget = null"
      @submit="submitPasswordModal"
    >
      <div class="app-modal-field">
        <div class="field-header-inline">
          <span>{{ tr('新密码（至少 8 位）') }}</span>
          <button type="button" class="inline-link-btn" @click="generateRandomPassword">
            {{ tr('随机生成强密码') }}
          </button>
        </div>
        <input
          v-model="newPasswordInput"
          type="text"
          minlength="8"
          maxlength="200"
          required
          :placeholder="tr('请输入至少 8 位新登录密码')"
        />
      </div>
      <p class="app-modal-hint">
        {{ tr('提交后旧密码立即失效，请妥善复制并告知该成员登录后及时修改密码。') }}
      </p>

      <template #footer>
        <AppButton type="button" variant="secondary" size="sm" :disabled="savingPassword" @click="passwordTarget = null">
          {{ tr('取消') }}
        </AppButton>
        <AppButton type="submit" variant="primary" size="sm" :loading="savingPassword" :disabled="newPasswordInput.length < 8">
          {{ tr('确认重置') }}
        </AppButton>
      </template>
    </AppModalDialog>

    <!-- 3. 修改团队人数上限弹窗（超管） -->
    <AppModalDialog
      :open="showTeamLimitModal"
      :title="tr('修改团队人数上限')"
      :subtitle="currentTeamName ? tr('目标团队：{p0}（当前成员 {p1} 人）', { p0: currentTeamName, p1: effectiveTotalCount }) : ''"
      :icon="ShieldCheck"
      width="sm"
      as-form
      :busy="savingTeamLimit"
      @close="showTeamLimitModal = false"
      @submit="submitTeamLimitModal"
    >
      <div class="preset-pills">
        <button
          type="button"
          class="preset-pill"
          :class="{ 'is-active': teamLimitUnlimited }"
          @click="applyTeamLimitPreset(null)"
        >
          {{ tr('不限人数') }}
        </button>
        <button
          v-for="num in [3, 5, 10, 20, 50]"
          :key="num"
          type="button"
          class="preset-pill"
          :class="{ 'is-active': !teamLimitUnlimited && Number(teamLimitInput) === num }"
          @click="applyTeamLimitPreset(num)"
        >
          {{ num }} {{ tr('人') }}
        </button>
      </div>

      <label class="app-modal-field">
        <span>{{ tr('最大成员人数') }}</span>
        <input
          v-model="teamLimitInput"
          type="number"
          min="1"
          step="1"
          :disabled="teamLimitUnlimited"
          :placeholder="teamLimitUnlimited ? tr('当前为不限成员人数') : tr('请输入正整数上限')"
        />
      </label>

      <template #footer>
        <AppButton type="button" variant="secondary" size="sm" :disabled="savingTeamLimit" @click="showTeamLimitModal = false">
          {{ tr('取消') }}
        </AppButton>
        <AppButton type="submit" variant="primary" size="sm" :loading="savingTeamLimit">
          {{ tr('保存上限') }}
        </AppButton>
      </template>
    </AppModalDialog>
  </main>
</template>

<style scoped>
.members-page {
  display: flex;
  flex-direction: column;
  gap: 16px;
  min-height: 100%;
  padding: 26px 30px 56px;
  color: var(--app-text);
  background: var(--app-canvas);
}

.members-page :deep(.app-page-header) {
  margin-bottom: 0;
}

.team-picker {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding-right: 6px;
  border-right: 1px solid var(--app-border);
}

.team-picker__label {
  color: var(--app-text-secondary);
  font-size: 12.5px;
  font-weight: 600;
}

.invite-panel {
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding: 15px 18px;
  border: 1px solid var(--app-border);
  border-radius: 14px;
  background: var(--app-surface);
  box-shadow: 0 2px 10px rgb(15 23 42 / 3%);
}

.invite-panel__main {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px 20px;
}

.invite-panel__heading {
  display: flex;
  align-items: flex-start;
  gap: 12px;
}

.invite-panel__icon {
  display: grid;
  width: 36px;
  height: 36px;
  flex: 0 0 auto;
  place-items: center;
  border-radius: 10px;
  color: var(--app-accent);
  background: var(--app-accent-soft);
}

.invite-panel__title-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.invite-panel h2 {
  margin: 0;
  color: var(--app-text);
  font-size: 14.5px;
  font-weight: 680;
}

.limit-hint {
  padding: 2px 8px;
  border-radius: 999px;
  color: var(--app-text-secondary);
  background: var(--app-surface-muted);
  font-size: 11.5px;
  font-weight: 550;
}

.invite-panel__desc {
  margin: 3px 0 0;
  color: var(--app-text-secondary);
  font-size: 12.5px;
  line-height: 1.5;
}

.contact-admin-tip {
  color: var(--app-text-muted);
}

.invite-controls {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.limit-warning-banner {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 9px 12px;
  border: 1px solid color-mix(in srgb, var(--creation-warning, #f59e0b) 34%, var(--app-border));
  border-radius: 10px;
  color: color-mix(in srgb, var(--creation-warning, #d97706) 85%, var(--app-text));
  background: color-mix(in srgb, var(--creation-warning, #f59e0b) 10%, var(--app-surface));
  font-size: 12.5px;
  line-height: 1.45;
}

.limit-warning-icon {
  flex-shrink: 0;
}

.invite-link-row {
  display: flex;
  align-items: center;
  gap: 8px;
}

.invite-link-row input {
  flex: 1 1 auto;
  min-width: 0;
  height: 36px;
  padding: 0 12px;
  border: 1px solid color-mix(in srgb, var(--app-accent) 28%, var(--app-border));
  border-radius: 9px;
  color: var(--app-text);
  background: color-mix(in srgb, var(--app-accent-soft) 28%, var(--app-surface));
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 12.5px;
  outline: none;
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

.toolbar-reset-btn {
  height: 34px;
  padding: 0 10px;
}

.section-count-label {
  color: var(--app-text);
  font-size: 13.5px;
  font-weight: 680;
}

.capacity-ratio {
  padding: 3px 9px;
  border-radius: 999px;
  color: var(--app-accent);
  background: var(--app-accent-soft);
  font-size: 11.5px;
  font-weight: 650;
  font-variant-numeric: tabular-nums;
}

.members-search {
  flex: 0 1 205px;
  min-width: 175px;
  max-width: 220px;
}

.member-identity {
  display: flex;
  align-items: center;
  gap: 10px;
  white-space: nowrap;
}

.member-avatar {
  display: grid;
  width: 32px;
  height: 32px;
  flex: 0 0 auto;
  place-items: center;
  border-radius: 9px;
  color: var(--app-accent);
  background: var(--app-accent-soft);
  font-size: 12.5px;
  font-weight: 720;
}

.member-identity__text {
  display: flex;
  flex-direction: column;
  gap: 1px;
  min-width: 0;
}

.member-account-line {
  display: flex;
  align-items: center;
  gap: 6px;
}

.member-account {
  color: var(--app-text);
  font-weight: 620;
}

.member-uid {
  color: var(--app-text-muted);
  font-size: 11px;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}

.cell-nickname,
.cell-joined {
  white-space: nowrap;
}

.cell-joined {
  color: var(--app-text-secondary);
  font-size: 12px;
  font-variant-numeric: tabular-nums;
}

.self-mark {
  display: inline-flex;
  align-items: center;
  height: 18px;
  padding: 0 6px;
  border-radius: 999px;
  color: var(--app-accent);
  background: var(--app-accent-soft);
  font-size: 10.5px;
  font-weight: 650;
}

.cost-amount,
.limit-amount {
  font-weight: 620;
  font-variant-numeric: tabular-nums;
}

.limit-cell.is-capped {
  display: inline-flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 4px;
}

.limit-progress {
  width: 68px;
  height: 4px;
  border-radius: 999px;
  background: var(--app-surface-muted);
  overflow: hidden;
}

.limit-progress__bar {
  display: block;
  height: 100%;
  border-radius: 999px;
  background: var(--app-accent);
}

.limit-progress__bar.is-high {
  background: #dc2626;
}

.self-lock-note {
  color: var(--app-text-muted);
  font-size: 12px;
}

.danger-action {
  color: #dc2626;
}

.danger-action:hover:not(:disabled) {
  color: #b91c1c;
  background: color-mix(in srgb, #ef4444 12%, var(--app-surface));
}

.preset-pills {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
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

.field-header-inline {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.field-header-inline > span {
  color: var(--app-text-secondary);
  font-size: 12.5px;
  font-weight: 600;
}

.inline-link-btn {
  padding: 0;
  border: 0;
  color: var(--app-accent);
  background: transparent;
  font: inherit;
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
}

.inline-link-btn:hover {
  text-decoration: underline;
}

.is-spinning {
  animation: members-spin 900ms linear infinite;
}

@keyframes members-spin {
  to {
    transform: rotate(360deg);
  }
}

@media (max-width: 760px) {
  .members-page {
    padding: 18px 16px 40px;
  }

  .toolbar-right {
    width: 100%;
    margin-left: 0;
  }

  .members-search {
    flex: 1 1 180px;
    max-width: none;
  }
}
</style>
