<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import {
  Ban,
  Building2,
  Check,
  CheckCircle2,
  Coins,
  Copy,
  Download,
  Pencil,
  Plus,
  RefreshCw,
  RotateCcw,
  Trash2,
  UserPlus,
  UserRound,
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
import type { UserItem, UserStats } from '@/types'

const auth = useAuthStore()
const stats = ref<UserStats>({
  user_count: 0,
  user_total_cost: 0,
  team_count: 0,
  team_balance_total: 0,
})
const users = ref<UserItem[]>([])
const loading = ref(false)
const page = ref(1)
const pageSize = ref(20)
const totalUsers = ref(0)
const copiedUsername = ref<string | null>(null)

const search = ref('')
const debouncedSearch = ref('')
const roleFilter = ref<'all' | 'normal' | 'super'>('all')
const statusFilter = ref<'all' | '1' | '0'>('all')
const dateRange = ref<DateRangeValue>({ startDate: '', endDate: '' })
const sortBy = ref<string | null>(null)
const sortOrder = ref<TableSortOrder>(null)
let searchTimer: ReturnType<typeof setTimeout> | null = null

const showCreateDialog = ref(false)
const createForm = ref({ username: '', nickname: '', password: '' })
const creating = ref(false)

const editingUser = ref<UserItem | null>(null)
const editNickname = ref('')
const savingEdit = ref(false)

const quotaTeam = ref<{ id: number; name: string } | null>(null)
const deletingId = ref<number | null>(null)

const shortUsername = (value: string) =>
  value.length > 24 ? `${value.slice(0, 13)}…${value.slice(-6)}` : value

const money = (value: number | string | null | undefined) => {
  const parsed = Number(value ?? 0)
  return Number.isFinite(parsed) ? parsed.toFixed(2) : '0.00'
}

const summaryStats = computed<AppStatRibbonItem[]>(() => [
  {
    key: 'users',
    label: tr('用户总数'),
    value: stats.value.user_count ?? 0,
    unit: tr('人'),
    icon: Users,
    tone: 'accent',
  },
  {
    key: 'cost',
    label: tr('用户总消耗金额'),
    value: `¥ ${money(stats.value.user_total_cost)}`,
    icon: Coins,
    tone: 'info',
  },
  {
    key: 'teams',
    label: tr('团队总数'),
    value: stats.value.team_count ?? 0,
    unit: tr('个'),
    icon: Building2,
    tone: 'accent',
  },
  {
    key: 'balance',
    label: tr('团队未消耗总金额'),
    value: `¥ ${money(stats.value.team_balance_total)}`,
    icon: Wallet,
    tone: 'success',
  },
])

const roleFilterOptions = computed(() => [
  { value: 'all', label: tr('全部类型') },
  { value: 'normal', label: tr('普通用户') },
  { value: 'super', label: tr('超级管理员') },
])

const statusFilterOptions = computed(() => [
  { value: 'all', label: tr('全部登录状态') },
  { value: '1', label: tr('正常登录') },
  { value: '0', label: tr('已禁用') },
])

const hasActiveFilters = computed(
  () =>
    Boolean(debouncedSearch.value.trim())
    || roleFilter.value !== 'all'
    || statusFilter.value !== 'all'
    || Boolean(dateRange.value.startDate || dateRange.value.endDate)
    || Boolean(sortBy.value && sortOrder.value),
)

const displayUsers = computed(() => {
  if (!sortBy.value || !sortOrder.value) return users.value
  const dir = sortOrder.value === 'asc' ? 1 : -1
  return [...users.value].sort((a, b) => {
    switch (sortBy.value) {
      case 'username':
        return a.username.localeCompare(b.username, 'zh-CN') * dir
      case 'nickname':
        return (a.nickname || '').localeCompare(b.nickname || '', 'zh-CN') * dir
      case 'role':
        return (Number(a.is_super_admin) - Number(b.is_super_admin)) * dir
      case 'status':
        return (a.status - b.status) * dir
      case 'created_at':
        return (a.created_at || '').localeCompare(b.created_at || '') * dir
      case 'total_cost':
        return (Number(a.total_cost || 0) - Number(b.total_cost || 0)) * dir
      case 'team_count':
        return ((a.team_count ?? 0) - (b.team_count ?? 0)) * dir
      default:
        return 0
    }
  })
})

watch(search, value => {
  if (searchTimer) clearTimeout(searchTimer)
  searchTimer = setTimeout(() => {
    debouncedSearch.value = value.trim()
    page.value = 1
    void load()
  }, 220)
})

watch([roleFilter, statusFilter, sortBy, sortOrder], () => {
  page.value = 1
  void load()
})

watch(
  dateRange,
  () => {
    page.value = 1
    void load()
  },
  { deep: true },
)

onBeforeUnmount(() => {
  if (searchTimer) clearTimeout(searchTimer)
})

async function load() {
  loading.value = true
  try {
    const queryFilters = {
      status: statusFilter.value === 'all' ? undefined : Number(statusFilter.value),
      role: roleFilter.value === 'all' ? undefined : roleFilter.value,
      start_date: dateRange.value.startDate || undefined,
      end_date: dateRange.value.endDate || undefined,
      sort_by: sortBy.value && sortOrder.value ? sortBy.value : undefined,
      sort_order: sortBy.value && sortOrder.value ? sortOrder.value : undefined,
    }

    const usersPromise = hasActiveFilters.value
      ? api.users(page.value, pageSize.value, debouncedSearch.value || undefined, queryFilters)
      : api.users(page.value, pageSize.value)

    const [statsResponse, usersResponse] = await Promise.all([
      api.userStats(),
      usersPromise,
    ])
    stats.value = statsResponse.data
    users.value = usersResponse.data.items
    totalUsers.value = usersResponse.data.pagination.total
    if (!users.value.length && page.value > 1) {
      page.value -= 1
      await load()
    }
  } catch (error) {
    notice.error(error instanceof Error ? error.message : tr('加载用户失败'))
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
  void load()
}

async function copyAccount(username: string) {
  try {
    await navigator.clipboard.writeText(username)
    copiedUsername.value = username
    setTimeout(() => {
      if (copiedUsername.value === username) copiedUsername.value = null
    }, 1600)
  } catch {
    notice.info(username)
  }
}

async function createUser() {
  if (!createForm.value.username.trim() || createForm.value.password.length < 8) return
  creating.value = true
  try {
    await api.createUser({
      username: createForm.value.username.trim(),
      nickname: createForm.value.nickname,
      password: createForm.value.password,
    })
    notice.success(tr('用户已创建'))
    showCreateDialog.value = false
    createForm.value = { username: '', nickname: '', password: '' }
    await load()
  } catch (error) {
    notice.error(error instanceof Error ? error.message : tr('创建用户失败'))
  } finally {
    creating.value = false
  }
}

function openEditModal(user: UserItem) {
  editingUser.value = user
  editNickname.value = user.nickname || ''
}

async function submitEditUser() {
  const target = editingUser.value
  if (!target) return
  savingEdit.value = true
  try {
    await api.updateUser(target.id, { nickname: editNickname.value.trim() })
    notice.success(tr('用户资料已更新'))
    editingUser.value = null
    await load()
  } catch (error) {
    notice.error(error instanceof Error ? error.message : tr('更新用户资料失败'))
  } finally {
    savingEdit.value = false
  }
}

async function toggleStatus(user: UserItem) {
  try {
    await api.updateUser(user.id, { status: user.status === 1 ? 0 : 1 })
    notice.success(user.status === 1 ? tr('已禁用登录') : tr('已恢复登录'))
    await load()
  } catch (error) {
    notice.error(error instanceof Error ? error.message : tr('操作失败'))
  }
}

async function removeUser(user: UserItem) {
  if (deletingId.value !== null) return
  const teams = user.owned_teams ?? []
  const confirmed = await appConfirm({
    title: tr('删除用户「{p0}」？', { p0: user.nickname || user.username }),
    message: teams.length
      ? tr('以下团队将一并解散并归档。作品、余额、订单和流水保留；成员和邀请将失效。')
      : tr('该账号的登录会话与团队关系将一并删除。'),
    details: teams.map(team => tr('「{p0}」 · 余额 ¥{p1}', { p0: team.name, p1: team.balance })),
    confirmLabel: teams.length ? tr('解散团队并删除用户') : tr('删除用户'),
    tone: 'danger',
  })
  if (!confirmed) return
  deletingId.value = user.id
  try {
    if (teams.length) await api.deleteUser(user.id, teams.map(team => team.id))
    else await api.deleteUser(user.id)
    notice.success(tr('用户已删除'))
    if (auth.activeTeamId && teams.some(team => team.id === auth.activeTeamId)) await auth.refreshMe()
  } catch (error) {
    notice.error(error instanceof Error ? error.message : tr('删除失败'))
  } finally {
    deletingId.value = null
    await load()
  }
}

function exportUsersCsv() {
  if (!displayUsers.value.length) return
  downloadCsv(
    'platform-users.csv',
    [tr('用户ID'), tr('用户名'), tr('昵称'), tr('账号类型'), tr('登录状态'), tr('注册时间'), tr('累计消耗(元)'), tr('所属团队数')],
    displayUsers.value.map(user => [
      user.id,
      user.username,
      user.nickname || '',
      user.is_super_admin ? tr('超管') : tr('普通'),
      user.status === 1 ? tr('正常') : tr('已禁用'),
      user.created_at || '',
      money(user.total_cost),
      user.team_count ?? 0,
    ]),
  )
  notice.success(tr('已导出用户列表 CSV'))
}

function changePage(next: number) {
  page.value = next
  void load()
}

function changePageSize(size: number) {
  pageSize.value = size
  page.value = 1
  void load()
}

onMounted(load)
</script>

<template>
  <main class="users-page">
    <AppPageHeader
      :title="tr('用户管理')"
      :subtitle="tr('集中管理全平台注册账号、登录权限、团队所有权归属与累计消耗统计。')"
    >
      <template #actions>
        <AppButton
          type="button"
          variant="secondary"
          size="sm"
          :disabled="!displayUsers.length || loading"
          @click="exportUsersCsv"
        >
          <Download :size="14" aria-hidden="true" />
          {{ tr('导出 CSV') }}
        </AppButton>
        <AppButton
          type="button"
          variant="secondary"
          size="sm"
          :disabled="loading"
          @click="load"
        >
          <RefreshCw :size="14" :class="{ 'is-spinning': loading }" aria-hidden="true" />
          {{ tr('刷新') }}
        </AppButton>
        <AppButton
          v-if="auth.provider === 'password'"
          type="button"
          variant="primary"
          size="sm"
          @click="showCreateDialog = true"
        ><Plus :size="15" aria-hidden="true" />{{ tr('创建用户') }}</AppButton>
      </template>
    </AppPageHeader>

    <AppStatRibbon
      :items="summaryStats"
      :aria-label="tr('用户与团队总览统计')"
      :busy="loading"
      has-cost
    />

    <AppDataTableCard
      :loading="loading && !users.length"
      :refreshing="loading && users.length > 0"
      :loading-text="tr('正在加载用户列表…')"
      :empty="!displayUsers.length"
      :empty-icon="UserRound"
      :empty-title="hasActiveFilters ? tr('没有匹配的用户') : tr('暂无用户记录')"
      :empty-description="hasActiveFilters ? tr('请尝试清空搜索词或切换状态/角色筛选。') : tr('平台尚未产生注册用户记录。')"
      :table-aria-label="tr('用户列表')"
      :page="page"
      :page-size="pageSize"
      :total="totalUsers"
      @page-change="changePage"
      @size-change="changePageSize"
    >
      <template #toolbar>
        <div class="toolbar-left">
          <AppSearchInput
            v-model="search"
            density="compact"
            class="users-search"
            :aria-label="tr('搜索用户')"
            :placeholder="tr('搜索用户名或昵称…')"
          />
          <AppSelect
            :model-value="roleFilter"
            density="compact"
            :options="roleFilterOptions"
            :ariaLabel="tr('账号类型筛选')"
            @update:model-value="roleFilter = $event as 'all' | 'normal' | 'super'"
          />
          <AppSelect
            :model-value="statusFilter"
            density="compact"
            :options="statusFilterOptions"
            :ariaLabel="tr('登录状态筛选')"
            @update:model-value="statusFilter = $event as 'all' | '1' | '0'"
          />
          <AppDateRangeFilter
            v-model="dateRange"
            density="compact"
            :label="tr('注册')"
            :aria-label="tr('按注册时间筛选')"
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

      <template v-if="hasActiveFilters" #emptyActions>
        <AppButton type="button" variant="secondary" size="sm" @click="resetFilters">
          {{ tr('重置筛选') }}
        </AppButton>
      </template>

      <table class="app-data-table user-table">
        <thead>
          <tr>
            <th scope="col">
              <AppTableSortHeader v-model:sort-by="sortBy" v-model:sort-order="sortOrder" field="username" :label="tr('用户名')" />
            </th>
            <th scope="col">
              <AppTableSortHeader v-model:sort-by="sortBy" v-model:sort-order="sortOrder" field="nickname" :label="tr('昵称')" />
            </th>
            <th scope="col">
              <AppTableSortHeader v-model:sort-by="sortBy" v-model:sort-order="sortOrder" field="role" :label="tr('类型')" />
            </th>
            <th scope="col">
              <AppTableSortHeader v-model:sort-by="sortBy" v-model:sort-order="sortOrder" field="status" :label="tr('登录状态')" />
            </th>
            <th scope="col">
              <AppTableSortHeader v-model:sort-by="sortBy" v-model:sort-order="sortOrder" field="created_at" :label="tr('注册时间')" />
            </th>
            <th scope="col" class="is-numeric">
              <AppTableSortHeader v-model:sort-by="sortBy" v-model:sort-order="sortOrder" field="total_cost" :label="tr('累计消耗（元）')" />
            </th>
            <th scope="col">
              <AppTableSortHeader v-model:sort-by="sortBy" v-model:sort-order="sortOrder" field="team_count" :label="tr('团队与额度')" />
            </th>
            <th scope="col" class="col-actions">{{ tr('操作') }}</th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="user in displayUsers"
            :key="user.id"
            :class="{ 'is-row-muted': user.status !== 1 }"
          >
            <td :title="user.username" :aria-label="user.username">
              <div class="username-cell">
                <span class="username-mono">{{ shortUsername(user.username) }}</span>
                <button
                  type="button"
                  class="copy-icon-btn"
                  :aria-label="tr('复制用户名')"
                  :title="tr('复制完整用户名')"
                  @click="copyAccount(user.username)"
                >
                  <Check v-if="copiedUsername === user.username" :size="12" class="is-copied" />
                  <Copy v-else :size="12" />
                </button>
              </div>
            </td>
            <td>
              <span class="nickname-text" :title="user.nickname">{{ user.nickname || '—' }}</span>
            </td>
            <td>
              <AppBadge :tone="user.is_super_admin ? 'accent' : 'neutral'">
                {{ user.is_super_admin ? tr('超管') : tr('普通') }}
              </AppBadge>
            </td>
            <td>
              <AppBadge :tone="user.status === 1 ? 'success' : 'danger'">
                {{ user.status === 1 ? tr('正常') : tr('已禁用') }}
              </AppBadge>
            </td>
            <td class="cell-time">{{ user.created_at || '—' }}</td>
            <td class="is-numeric cost">{{ money(user.total_cost) }}</td>
            <td>
              <div class="teams-cell">
                <span class="team-count-pill">{{ user.team_count ?? 0 }} {{ tr('个团队') }}</span>
                <div v-for="team in user.owned_teams" :key="team.id" class="user-owned-team">
                  <span class="owned-team-label">{{ team.name }} · ¥{{ money(team.balance) }}</span>
                  <AppButton type="button" variant="ghost" size="sm" @click="quotaTeam = team"><Coins :size="12" aria-hidden="true" />{{ tr('调整额度') }}</AppButton>
                </div>
              </div>
            </td>
            <td class="col-actions">
              <div class="app-table-actions">
                <AppButton type="button" variant="ghost" size="sm" @click="openEditModal(user)"><Pencil :size="13" aria-hidden="true" />{{ tr('编辑') }}</AppButton>
                <template v-if="!user.is_super_admin">
                  <AppButton type="button" variant="ghost" size="sm" @click="toggleStatus(user)">
                    <component :is="user.status === 1 ? Ban : CheckCircle2" :size="13" aria-hidden="true" />{{ user.status === 1 ? tr('禁用登录') : tr('恢复登录') }}
                  </AppButton>
                  <AppButton
                    type="button"
                    variant="ghost"
                    size="sm"
                    class="danger-action"
                    :disabled="deletingId !== null"
                    @click="removeUser(user)"
                  ><Trash2 :size="13" aria-hidden="true" />{{ tr('删除') }}</AppButton>
                </template>
              </div>
            </td>
          </tr>
        </tbody>
      </table>
    </AppDataTableCard>

    <TeamQuotaDialog
      v-if="quotaTeam"
      :team="quotaTeam"
      @close="quotaTeam = null"
      @saved="quotaTeam = null; load()"
    />

    <!-- 创建密码账号弹窗（仅 password 认证模式可用） -->
    <AppModalDialog
      v-if="auth.provider === 'password'"
      :open="showCreateDialog"
      :title="tr('创建用户')"
      :subtitle="tr('创建后该用户暂无团队，可通过邀请链接加入团队。')"
      :icon="UserPlus"
      width="sm"
      as-form
      :busy="creating"
      @close="showCreateDialog = false"
      @submit="createUser"
    >
      <label class="app-modal-field">
        <span>{{ tr('用户名') }}</span>
        <input v-model="createForm.username" type="text" autocomplete="off" required />
      </label>
      <label class="app-modal-field">
        <span>{{ tr('昵称（可选）') }}</span>
        <input v-model="createForm.nickname" type="text" />
      </label>
      <label class="app-modal-field">
        <span>{{ tr('初始密码（至少 8 位）') }}</span>
        <input
          v-model="createForm.password"
          type="password"
          autocomplete="new-password"
          required
          minlength="8"
        />
      </label>

      <template #footer>
        <AppButton type="button" variant="secondary" size="sm" :disabled="creating" @click="showCreateDialog = false">
          {{ tr('取消') }}
        </AppButton>
        <AppButton type="submit" variant="primary" size="sm" :loading="creating" :disabled="creating">
          {{ creating ? tr('创建中…') : tr('创建') }}
        </AppButton>
      </template>
    </AppModalDialog>

    <!-- 编辑用户昵称弹窗 -->
    <AppModalDialog
      :open="Boolean(editingUser)"
      :title="tr('编辑用户资料')"
      :subtitle="editingUser ? `UID #${editingUser.id} · ${shortUsername(editingUser.username)}` : ''"
      :icon="Pencil"
      width="sm"
      as-form
      :busy="savingEdit"
      @close="editingUser = null"
      @submit="submitEditUser"
    >
      <label class="app-modal-field">
        <span>{{ tr('显示昵称') }}</span>
        <input
          v-model="editNickname"
          type="text"
          maxlength="100"
          :placeholder="tr('请输入用户显示昵称')"
        />
      </label>

      <template #footer>
        <AppButton type="button" variant="secondary" size="sm" :disabled="savingEdit" @click="editingUser = null">
          {{ tr('取消') }}
        </AppButton>
        <AppButton type="submit" variant="primary" size="sm" :loading="savingEdit">
          {{ tr('保存资料') }}
        </AppButton>
      </template>
    </AppModalDialog>
  </main>
</template>

<style scoped>
.users-page {
  display: flex;
  flex-direction: column;
  gap: 16px;
  min-height: 100%;
  padding: 26px 30px 56px;
  color: var(--app-text);
  background: var(--app-canvas);
}

.users-page :deep(.app-page-header) {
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

.toolbar-reset-btn {
  height: 34px;
  padding: 0 10px;
}

.users-search {
  flex: 0 1 200px;
  min-width: 175px;
  max-width: 215px;
}

.username-cell {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.username-mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 12.5px;
  color: var(--app-text);
}

.copy-icon-btn {
  display: grid;
  width: 22px;
  height: 22px;
  place-items: center;
  padding: 0;
  border: 0;
  border-radius: 6px;
  color: var(--app-text-muted);
  background: transparent;
  cursor: pointer;
  opacity: 0.7;
  transition: opacity 140ms ease, background-color 140ms ease, color 140ms ease;
}

.copy-icon-btn:hover {
  opacity: 1;
  color: var(--app-accent);
  background: var(--app-accent-soft);
}

.copy-icon-btn .is-copied {
  color: var(--creation-success, #059669);
}

.nickname-text {
  display: block;
  max-width: 180px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-weight: 560;
}

.cell-time {
  color: var(--app-text-secondary);
  font-size: 12px;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}

.cost {
  font-weight: 620;
}

.teams-cell {
  display: flex;
  flex-direction: column;
  gap: 5px;
  white-space: nowrap;
}

.team-count-pill {
  color: var(--app-text-secondary);
  font-size: 12px;
}

.user-owned-team {
  display: inline-flex;
  align-items: center;
  flex-wrap: nowrap;
  gap: 6px;
  width: fit-content;
  padding: 3px 6px 3px 9px;
  border: 1px solid var(--app-border);
  border-radius: 8px;
  background: var(--app-surface-muted);
  font-size: 12px;
}

.owned-team-label {
  color: var(--app-text);
  font-weight: 550;
}

.danger-action {
  color: #dc2626;
}

.danger-action:hover:not(:disabled) {
  color: #b91c1c;
  background: color-mix(in srgb, #ef4444 12%, var(--app-surface));
}

.is-spinning {
  animation: users-spin 900ms linear infinite;
}

@keyframes users-spin {
  to {
    transform: rotate(360deg);
  }
}

@media (max-width: 760px) {
  .users-page {
    padding: 18px 16px 40px;
  }

  .toolbar-right {
    width: 100%;
    margin-left: 0;
  }

  .users-search {
    flex: 1 1 180px;
    max-width: none;
  }
}
</style>
