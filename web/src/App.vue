<script setup lang="ts">
import { tr } from '@/i18n'
import AppSelect from '@/components/AppSelect.vue'

import { ElConfigProvider } from 'element-plus'
import { elementLocale } from '@/i18n'
import {
  BarChart3,
  BookOpen,
  Bot,
  Building2,
  ChevronDown,
  ChevronRight,
  Clapperboard,
  Eraser,
  Film,
  FolderKanban,
  Headphones,
  Images,
  KeyRound,
  Languages,
  Layers,
  LogOut,
  Receipt,
  RefreshCcw,
  Settings,
  ShieldCheck,
  Sparkles,
  UserRound,
  Users,
  Wallet,
} from 'lucide-vue-next'
import { useRoute } from 'vue-router'
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { mediaUrl } from '@/api'
import { refreshPublicSiteSettings, siteSettings } from '@/features/system/siteSettingsStore'
import { notice } from '@/shared/notice'
import { claimExclusivePopover } from '@/shared/exclusivePopover'
import AppConfirmDialog from '@/components/AppConfirmDialog.vue'
import StudioReleaseBanner from '@/components/StudioReleaseBanner.vue'
import AppNotice from '@/components/AppNotice.vue'
import AppThemeToggle from '@/components/AppThemeToggle.vue'
import AppSidebarPreferences from '@/components/AppSidebarPreferences.vue'
import { useAppThemeController } from '@/shared/appTheme'
import { isWorkflowThemeSurface } from '@/shared/themeScope'
import { useAuthStore } from '@/features/auth/authStore'

const route = useRoute()
const auth = useAuthStore()
const { resolvedTheme } = useAppThemeController()
const isFullscreen = computed(() => route.meta.fullscreen === true)
const hasWorkspaceThemeControl = computed(() => /^(?:\/create\/short-drama\/(agent|manual|storyboard|video)\/|\/video-edit\/|\/drama-translation\/)/.test(route.path))
const isWorkflowSurface = computed(() => isWorkflowThemeSurface({
  name: route.name,
  path: route.path,
  view: route.query.view,
}))
const confirmDialogDark = computed(() => resolvedTheme.value === 'dark')

const creationItems = [
  { path: '/create/short-drama', get label() { return tr('短剧制作') }, icon: Clapperboard, active: () => route.path.startsWith('/create/short-drama') },
  { path: '/create/remake', get label() { return tr('重制工坊') }, icon: RefreshCcw, active: () => route.path.startsWith('/create/remake') },
  {
    path: '/create/video-edit',
    get label() { return tr('视频编辑') },
    get title() { return tr('去水印、去字幕、视频与音频增强') },
    icon: Eraser,
    active: () => ['/create/video-edit', '/create/video-erasure', '/create/watermark-removal', '/create/subtitle-removal', '/video-edit/'].some(prefix => route.path.startsWith(prefix)),
  },
  {
    path: '/create/drama-translation',
    get label() { return tr('短剧出海') },
    icon: Languages,
    active: () => route.path.startsWith('/create/drama-translation') || route.path.startsWith('/drama-translation/'),
  },
]

// 按角色渲染「我的」导航：成本（管理员/创作者/超管）、设置（管理员/超管）；
// AUTH_ENABLED=false 时全部可见（vanilla 体验）
const platform = computed(() => auth.deploymentRole === 'platform')
const platformItems = computed(() => [
  ...(auth.canAccessBilling ? [{ path: '/platform/usage', label: tr('用量概览'), icon: BarChart3 },
    { path: '/platform/keys', label: 'API Keys', icon: KeyRound }] : []),
  { path: '/platform/models', label: tr('模型目录'), icon: Layers },
  { path: '/platform/docs', label: tr('接口文档'), icon: BookOpen },
  ...(auth.isLoggedIn ? [
    ...(auth.canAccessBilling ? [{ path: '/billing', label: tr('消费账单'), icon: Receipt }] : []),
    { path: '/orders', label: tr('充值订单'), icon: Receipt }] : [{ path: '/login', label: tr('登录'), icon: UserRound }]),
])

const personalItems = computed(() => {
  const items = [
    { path: '/projects', get label() { return tr('我的创作') }, icon: FolderKanban, active: () => route.path === '/projects' || route.path.startsWith('/novel') || route.path.startsWith('/finished-library') },
    { path: '/resource-library', get label() { return tr('资源库') }, icon: Film, active: () => route.path.startsWith('/resource-library') },
    { path: '/assets', get label() { return tr('项目资产') }, icon: Images, active: () => route.path.startsWith('/assets') },
  ]
  if (auth.enabled === false || ['admin', 'creator', 'super'].includes(auth.role ?? '')) items.push({ path: '/skills', get label() { return tr('Skill 管理') }, icon: Sparkles, active: () => route.path === '/skills' })
  if (auth.canAccessBilling) items.push({ path: '/billing', get label() { return tr('成本') }, icon: BarChart3, active: () => route.path.startsWith('/billing') })
  const teamCustomModelAllowed = auth.enabled !== true || auth.isSuperAdmin || siteSettings.data?.team_model_config_enabled !== false
  if (auth.canAccessModelConfig && teamCustomModelAllowed) items.push({ path: '/models', get label() { return tr('模型配置') }, icon: Bot, active: () => route.path.startsWith('/models') })
  return items
})

// 组织治理与平台配置导航：成员/团队/用户/订单管理，以及仅超管可见的系统设置
const adminItems = computed(() => {
  const items = []
  if (auth.enabled === true && auth.canManageMembers) items.push({ path: '/members', get label() { return tr('成员管理') }, icon: Users, active: () => route.path.startsWith('/members') })
  if (auth.enabled === true && auth.canManageTeams) {
    items.push({ path: '/teams', get label() { return tr('团队管理') }, icon: Building2, active: () => route.path.startsWith('/teams') })
    items.push({ path: '/users', get label() { return tr('用户管理') }, icon: UserRound, active: () => route.path.startsWith('/users') })
  }
  if (platform.value && auth.isSuperAdmin) {
    items.push({ path: '/models', get label() { return tr('模型配置') }, icon: Bot, active: () => route.path === '/models' })
    items.push({ path: '/settings', get label() { return tr('系统设置') }, icon: Settings, active: () => route.path === '/settings' })
  }
  if (!platform.value && auth.enabled === true && auth.isLoggedIn) {
    items.push({ path: '/orders', get label() { return tr('订单管理') }, icon: Receipt, active: () => route.path.startsWith('/orders') })
  }
  if (!platform.value && auth.canAccessSettings) {
    items.push({ path: '/settings', get label() { return tr('系统设置') }, icon: Settings, active: () => route.path.startsWith('/settings') })
  }
  return items
})

const currentNavMeta = computed<{ group: string; title: string }>(() => {
  if (route.path === '/profile') return { group: tr('账户'), title: tr('个人中心') }
  if (route.path.startsWith('/legal')) return { group: tr('合规与权属'), title: tr('服务协议与版权归属') }
  if (platform.value) {
    const pMatch = platformItems.value.find(item => route.path === item.path)
    if (pMatch) return { group: tr('开放平台'), title: pMatch.label }
  } else {
    if (route.path === '/') return { group: '', title: tr('首页') }
    const cMatch = creationItems.find(item => item.active())
    if (cMatch) return { group: tr('创作'), title: cMatch.label }
    const mMatch = personalItems.value.find(item => item.active())
    if (mMatch) return { group: tr('我的'), title: mMatch.label }
  }
  const aMatch = adminItems.value.find(item => item.active())
  if (aMatch) return { group: tr('管理'), title: aMatch.label }
  return { group: '', title: siteSettings.data?.site_name || tr('猫影短剧') }
})

const brandLogoUrl = computed(() => siteSettings.data?.site_logo?.trim() || '/studio-logo.webp')
const brandTitle = computed(() => siteSettings.data?.site_short_name?.trim() || tr('猫影'))
const brandSubtitle = computed(() => platform.value ? tr('开放平台') : (siteSettings.data?.site_subtitle?.trim() || 'NOVEL STUDIO'))

const userLabel = computed(() => auth.user?.nickname || auth.user?.username || '')
const avatarText = computed(() => Array.from(userLabel.value)[0]?.toUpperCase() || '?')
const userAvatarUrl = computed(() => mediaUrl(auth.user?.avatar_url))
const userAvatarFailed = ref(false)
watch(userAvatarUrl, () => { userAvatarFailed.value = false })

const roleDisplayLabel = computed(() => {
  if (auth.isSuperAdmin && auth.activeTeamId === null) return tr('超级管理员')
  const r = auth.role
  if (r === 'super') return tr('超级管理员')
  if (r === 'admin') return tr('团队管理员')
  if (r === 'creator') return tr('创作者')
  if (r === 'viewer') return tr('查看者')
  return auth.membership?.team_name || ''
})

const teamOptions = computed(() => [
  ...(auth.isSuperAdmin ? [{ value: '', label: tr('平台管理') }] : []),
  ...auth.activeMemberships.map(item => ({ value: String(item.team_id), label: item.team_name })),
])

const money = (value: number | string | null | undefined) => {
  const parsed = Number(value ?? 0)
  return Number.isFinite(parsed) ? parsed.toFixed(2) : '0.00'
}

// 顶栏消费信息：管理员显示团队余额；成员显示自己的限额，不限则显示团队余额；超管（未选团队）不显示
const walletLabel = computed(() => {
  if (auth.enabled !== true || !auth.isLoggedIn || auth.role === 'super') return ''
  const membership = auth.membership
  if (!membership) return ''
  if (auth.role === 'admin') return tr('余额 ¥{p0}', { p0: money(membership.team_balance) })
  if (membership.cost_limit !== null && membership.cost_limit !== undefined) return tr('限额 ¥{p0}', { p0: money(membership.cost_limit) })
  return tr('余额 ¥{p0}', { p0: money(membership.team_balance) })
})

// User dropdown state (Sub2API top header style)
const userDropdownOpen = ref(false)
const userDropdownRef = ref<HTMLElement | null>(null)
const userPopoverSource = Symbol('topbar-user-menu')
let releaseUserPopover: (() => void) | undefined

function closeUserDropdown() {
  if (!userDropdownOpen.value) return
  userDropdownOpen.value = false
  releaseUserPopover?.()
  releaseUserPopover = undefined
}

function toggleUserDropdown() {
  if (userDropdownOpen.value) {
    closeUserDropdown()
    return
  }
  releaseUserPopover = claimExclusivePopover(userPopoverSource, () => closeUserDropdown())
  userDropdownOpen.value = true
}

function onGlobalPointerDown(event: Event) {
  if (!userDropdownOpen.value) return
  if (event.target instanceof Node && !userDropdownRef.value?.contains(event.target)) {
    closeUserDropdown()
  }
}

function onGlobalKeydown(event: KeyboardEvent) {
  if (event.key === 'Escape' && userDropdownOpen.value) {
    closeUserDropdown()
  }
}

async function handleSignOut() {
  closeUserDropdown()
  await auth.logout()
}

watch(() => route.fullPath, () => closeUserDropdown())

onMounted(() => {
  void refreshPublicSiteSettings()
  document.addEventListener('pointerdown', onGlobalPointerDown)
  document.addEventListener('keydown', onGlobalKeydown)
})

onBeforeUnmount(() => {
  closeUserDropdown()
  document.removeEventListener('pointerdown', onGlobalPointerDown)
  document.removeEventListener('keydown', onGlobalKeydown)
})

function handleTeamSwitch(teamId: string) {
  const value = teamId ? Number(teamId) : null
  if (value === auth.activeTeamId || (value === null && !auth.isSuperAdmin)) return
  auth.setActiveTeam(value)
  window.location.hash = value === null ? '#/teams' : '#/'
  window.location.reload()
}
</script>

<template>
  <ElConfigProvider :locale="elementLocale">
    <div class="studio-frame">
      <StudioReleaseBanner v-if="!platform && !isFullscreen" />
      <div class="app-shell" :class="{ 'is-workflow-surface': isWorkflowSurface }">
        <!-- Left Sidebar: Dedicated 100% to Brand, Team & Growing Navigation Routes -->
        <aside v-if="!isFullscreen" class="app-sidebar">
          <RouterLink to="/" class="app-brand" :aria-label="tr('猫影首页')">
            <img :src="brandLogoUrl" alt="" />
            <span>
              <strong>{{ brandTitle }}</strong>
              <small>{{ brandSubtitle }}</small>
            </span>
          </RouterLink>
          <AppSelect
            v-if="auth.enabled === true && auth.isLoggedIn && auth.activeMemberships.length"
            class="app-team-selector"
            menu-width="trigger"
            density="compact"
            :model-value="String(auth.activeTeamId ?? '')"
            :options="teamOptions"
            :ariaLabel="tr('切换团队')"
            @update:model-value="handleTeamSwitch"
          />
          <div
            v-else-if="auth.enabled === true && auth.isLoggedIn && auth.isSuperAdmin"
            class="app-team-selector app-team-selector--super"
          >
            {{ tr('平台管理员 · 全部团队') }}
          </div>

          <nav :aria-label="tr('主导航')">
            <template v-if="platform">
              <RouterLink
                v-for="item in platformItems"
                :key="item.path"
                :to="item.path"
                class="app-nav-item"
                :class="{ 'is-active': route.path === item.path }"
              >
                <component :is="item.icon" :size="18" />
                <span>{{ item.label }}</span>
              </RouterLink>
            </template>
            <template v-else>
              <RouterLink
                to="/"
                :aria-label="tr('首页')"
                class="app-nav-item app-home-item"
                :class="{ 'is-active': route.path === '/' }"
              >
                <Sparkles :size="18" />
                <span>{{ tr('首页') }}</span>
              </RouterLink>

              <section class="app-nav-group" aria-labelledby="creation-nav-title">
                <h2 id="creation-nav-title">{{ tr('创作') }}</h2>
                <RouterLink
                  v-for="item in creationItems"
                  :key="item.path"
                  :to="item.path"
                  :aria-label="item.label"
                  :title="'title' in item && item.title ? item.title : undefined"
                  class="app-nav-item"
                  :class="{ 'is-active': item.active() }"
                >
                  <component :is="item.icon" :size="18" />
                  <span>{{ item.label }}</span>
                </RouterLink>
              </section>

              <section class="app-nav-group" aria-labelledby="personal-nav-title">
                <h2 id="personal-nav-title">{{ tr('我的') }}</h2>
                <RouterLink
                  v-for="item in personalItems"
                  :key="item.path"
                  :to="item.path"
                  :aria-label="item.label"
                  class="app-nav-item"
                  :class="{ 'is-active': item.active() }"
                >
                  <component :is="item.icon" :size="18" />
                  <span>{{ item.label }}</span>
                </RouterLink>
              </section>
            </template>

            <section v-if="adminItems.length" class="app-nav-group" aria-labelledby="admin-nav-title">
              <h2 id="admin-nav-title">{{ tr('管理') }}</h2>
              <RouterLink
                v-for="item in adminItems"
                :key="item.path"
                :to="item.path"
                :aria-label="item.label"
                class="app-nav-item"
                :class="{ 'is-active': item.active() }"
              >
                <component :is="item.icon" :size="18" />
                <span>{{ item.label }}</span>
              </RouterLink>
            </section>
          </nav>
        </aside>

        <!-- Center/Right Main Column: Sub2API-Style Top Header + Scrollable Content -->
        <div class="app-main" :class="{ 'is-fullscreen': isFullscreen }">
          <header v-if="!isFullscreen" class="app-topbar" :aria-label="tr('顶部工具栏')">
            <div class="app-topbar__left">
              <template v-if="currentNavMeta.group">
                <span class="app-topbar__crumb-group">{{ currentNavMeta.group }}</span>
                <ChevronRight :size="13" class="app-topbar__crumb-sep" aria-hidden="true" />
              </template>
              <span class="app-topbar__crumb-title">{{ currentNavMeta.title }}</span>
            </div>

            <div class="app-topbar__right">
              <a
                v-if="siteSettings.data?.doc_url"
                :href="siteSettings.data.doc_url"
                target="_blank"
                rel="noopener noreferrer"
                class="app-topbar__doc-link"
              >
                <BookOpen :size="15" aria-hidden="true" />
                <span>{{ tr('文档') }}</span>
              </a>

              <RouterLink
                v-if="auth.enabled !== true"
                to="/legal"
                class="app-topbar__doc-link"
                data-test="topbar-legal-link"
              >
                <ShieldCheck :size="15" aria-hidden="true" />
                <span>{{ tr('协议与权属') }}</span>
              </RouterLink>

              <AppSidebarPreferences layout="topbar" />

              <!-- Sub2API-Style Balance Pill -->
              <RouterLink
                v-if="walletLabel"
                :to="platform ? '/profile?recharge=1' : '/orders'"
                class="app-topbar__wallet app-user-wallet"
                :title="tr('点击前往充值与订单')"
              >
                <Wallet :size="14" aria-hidden="true" />
                <span>{{ walletLabel }}</span>
              </RouterLink>

              <!-- Sub2API-Style User Avatar & Dropdown -->
              <div
                v-if="auth.enabled === true && auth.isLoggedIn"
                ref="userDropdownRef"
                class="app-topbar__user-wrap"
              >
                <div class="app-topbar__user-pill" :class="{ 'is-active': route.path === '/profile' || userDropdownOpen }">
                  <RouterLink
                    to="/profile"
                    class="app-user-block"
                    :class="{ 'is-active': route.path === '/profile' }"
                    :title="tr('用户中心：{p0}', { p0: userLabel })"
                    @click="closeUserDropdown"
                  >
                    <span class="app-user-avatar">
                      <img
                        v-if="userAvatarUrl && !userAvatarFailed"
                        :src="userAvatarUrl"
                        alt=""
                        @error="userAvatarFailed = true"
                      />
                      <span v-else>{{ avatarText }}</span>
                    </span>
                    <span class="app-user-copy">
                      <span class="app-user-name">{{ userLabel }}</span>
                      <small v-if="roleDisplayLabel" class="app-user-role">{{ roleDisplayLabel }}</small>
                    </span>
                  </RouterLink>
                  <button
                    type="button"
                    class="app-topbar__user-menu-btn"
                    :aria-label="tr('展开用户菜单')"
                    :aria-expanded="userDropdownOpen"
                    aria-haspopup="menu"
                    data-test="topbar-user-menu-toggle"
                    @click="toggleUserDropdown"
                  >
                    <ChevronDown :size="14" :class="{ 'is-open': userDropdownOpen }" />
                  </button>
                </div>

                <Transition name="topbar-dropdown-fade">
                  <div v-if="userDropdownOpen" class="app-topbar__dropdown" role="menu">
                    <div class="app-topbar__dropdown-head">
                      <strong>{{ userLabel }}</strong>
                      <small>@{{ auth.user?.username || 'user' }}</small>
                    </div>

                    <div class="app-topbar__dropdown-list">
                      <RouterLink to="/profile" role="menuitem" class="app-topbar__dropdown-item" @click="closeUserDropdown">
                        <UserRound :size="15" />
                        <span>{{ tr('个人中心') }}</span>
                      </RouterLink>
                      <RouterLink
                        v-if="auth.canAccessBilling"
                        to="/billing"
                        role="menuitem"
                        class="app-topbar__dropdown-item"
                        @click="closeUserDropdown"
                      >
                        <BarChart3 :size="15" />
                        <span>{{ tr('成本看板') }}</span>
                      </RouterLink>
                      <RouterLink
                        v-if="!platform"
                        to="/orders"
                        role="menuitem"
                        class="app-topbar__dropdown-item"
                        @click="closeUserDropdown"
                      >
                        <Receipt :size="15" />
                        <span>{{ tr('充值与订单') }}</span>
                      </RouterLink>
                      <RouterLink
                        to="/legal"
                        role="menuitem"
                        class="app-topbar__dropdown-item"
                        data-test="user-menu-legal-link"
                        @click="closeUserDropdown"
                      >
                        <ShieldCheck :size="15" />
                        <span>{{ tr('服务协议与版权归属') }}</span>
                      </RouterLink>
                    </div>

                    <div v-if="siteSettings.data?.contact_info" class="app-topbar__dropdown-contact">
                      <Headphones :size="13" />
                      <span>{{ siteSettings.data.contact_info }}</span>
                    </div>

                    <div class="app-topbar__dropdown-foot">
                      <button
                        type="button"
                        role="menuitem"
                        class="app-topbar__dropdown-item is-danger"
                        @click="handleSignOut"
                      >
                        <LogOut :size="15" />
                        <span>{{ tr('退出登录') }}</span>
                      </button>
                    </div>
                  </div>
                </Transition>
              </div>
            </div>
          </header>

          <section class="app-content" :class="{ 'is-fullscreen': isFullscreen }">
            <RouterView />
          </section>
        </div>

        <AppThemeToggle v-if="isFullscreen && !isWorkflowSurface && !hasWorkspaceThemeControl" />
        <AppConfirmDialog :dark="confirmDialogDark" />
        <TransitionGroup name="notice" tag="div" class="notice-stack" aria-live="polite">
          <AppNotice v-for="item in notice.state.notices" :key="item.id" :item="item" />
        </TransitionGroup>
      </div>
    </div>
  </ElConfigProvider>
</template>

<style scoped>
.studio-frame { display: flex; height: 100%; flex-direction: column; }
.studio-frame > .app-shell { flex: 1; min-height: 0; }

.app-main {
  display: flex;
  flex: 1;
  min-width: 0;
  min-height: 0;
  flex-direction: column;
  background: var(--app-surface, #fff);
}

/* Sub2API-Style Sticky Top Header Bar */
.app-topbar {
  position: relative;
  z-index: 45;
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  height: 54px;
  padding: 0 22px;
  border-bottom: 1px solid var(--app-border, #e3e5ec);
  background: var(--app-surface, #ffffff);
  color: var(--app-text, #303442);
}

.app-topbar__left {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  overflow: hidden;
}

.app-topbar__crumb-group {
  font-size: 12.5px;
  font-weight: 500;
  color: var(--app-text-muted, #9398a8);
  white-space: nowrap;
}

.app-topbar__crumb-sep {
  flex-shrink: 0;
  color: var(--app-text-muted, #9398a8);
  opacity: .7;
}

.app-topbar__crumb-title {
  font-size: 13.5px;
  font-weight: 680;
  color: var(--app-text, #303442);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.app-topbar__right {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
}

.app-topbar__doc-link {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 34px;
  padding: 0 10px;
  border-radius: 9px;
  color: var(--app-text-secondary, #656b7b);
  font-size: 12.5px;
  font-weight: 550;
  text-decoration: none;
  transition: background-color .15s ease, color .15s ease;
}
.app-topbar__doc-link:hover {
  color: var(--app-text, #303442);
  background: var(--app-surface-hover, #f0f1f6);
}

/* Balance Pill (Sub2API Primary Soft Badge) */
.app-topbar__wallet {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 34px;
  padding: 0 12px;
  border-radius: 10px;
  border: 1px solid color-mix(in srgb, var(--app-accent, #5b5cf6) 20%, transparent);
  background: var(--app-accent-soft, #eeefff);
  color: var(--app-accent, #5b5cf6);
  font-size: 12.5px;
  font-weight: 660;
  font-variant-numeric: tabular-nums;
  text-decoration: none;
  white-space: nowrap;
  transition: background-color .15s ease, border-color .15s ease, transform .15s ease;
}
.app-topbar__wallet:hover {
  border-color: color-mix(in srgb, var(--app-accent, #5b5cf6) 42%, transparent);
}

/* User Trigger + Dropdown */
.app-topbar__user-wrap {
  position: relative;
  margin-left: 2px;
}

.app-topbar__user-pill {
  display: inline-flex;
  align-items: center;
  border-radius: 11px;
  border: 1px solid var(--app-border, #e3e5ec);
  background: var(--app-surface, #fff);
  transition: border-color .15s ease, background-color .15s ease;
}
.app-topbar__user-pill:hover {
  border-color: var(--app-border-strong, #d3d6e0);
  background: var(--app-surface-hover, #f0f1f6);
}
.app-topbar__user-pill.is-active {
  border-color: color-mix(in srgb, var(--app-accent, #5b5cf6) 38%, var(--app-border, #e3e5ec));
}

.app-user-block {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  height: 36px;
  padding: 0 10px 0 5px;
  border-radius: 10px 0 0 10px;
  color: var(--app-text, #303442);
  text-decoration: none;
}
.app-user-block:focus:not(:focus-visible) {
  outline: none;
}

.app-user-avatar {
  display: flex;
  width: 28px;
  height: 28px;
  flex: 0 0 auto;
  align-items: center;
  justify-content: center;
  border-radius: 8px;
  color: var(--wb-on-accent, #fff);
  background: var(--app-accent, #5b5cf6);
  font-size: 12.5px;
  font-weight: 700;
  overflow: hidden;
}
.app-user-avatar img {
  width: 100%;
  height: 100%;
  object-fit: cover;
  border-radius: inherit;
}

.app-user-copy {
  display: flex;
  min-width: 0;
  max-width: 148px;
  flex-direction: column;
  line-height: 1.15;
}
.app-user-name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 12.5px;
  font-weight: 650;
}
.app-user-role {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 10px;
  color: var(--app-text-muted, #9398a8);
}

.app-topbar__user-menu-btn {
  display: inline-grid;
  width: 28px;
  height: 36px;
  place-items: center;
  border: 0;
  border-left: 1px solid var(--app-border, #eceef4);
  border-radius: 0 10px 10px 0;
  background: transparent;
  color: var(--app-text-muted, #9398a8);
  cursor: pointer;
  transition: color .15s ease, background-color .15s ease;
}
.app-topbar__user-menu-btn:focus:not(:focus-visible) {
  outline: none;
}
.app-topbar__user-menu-btn:focus-visible {
  outline: none;
  box-shadow: inset 0 0 0 2px color-mix(in srgb, var(--app-accent, #5b5cf6) 45%, transparent);
}
.app-topbar__user-menu-btn:hover {
  color: var(--app-text, #303442);
}
.app-topbar__user-menu-btn svg {
  transition: transform .16s ease;
}
.app-topbar__user-menu-btn svg.is-open {
  transform: rotate(180deg);
}

.app-topbar__dropdown {
  position: absolute;
  top: calc(100% + 8px);
  right: 0;
  z-index: 90;
  width: 216px;
  border-radius: 13px;
  border: 1px solid var(--app-border, #e3e5ec);
  background: var(--app-surface, #ffffff);
  color: var(--app-text, #303442);
  box-shadow: var(--app-shadow, 0 14px 36px rgb(25 29 45 / 12%));
  overflow: hidden;
}

.app-topbar__dropdown-head {
  display: grid;
  gap: 2px;
  padding: 11px 14px;
  border-bottom: 1px solid var(--app-border, #eceef4);
}
.app-topbar__dropdown-head strong {
  font-size: 13px;
  font-weight: 680;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.app-topbar__dropdown-head small {
  font-size: 11px;
  color: var(--app-text-muted, #9398a8);
}

.app-topbar__dropdown-list,
.app-topbar__dropdown-foot {
  display: grid;
  gap: 2px;
  padding: 5px;
}
.app-topbar__dropdown-foot {
  border-top: 1px solid var(--app-border, #eceef4);
}

.app-topbar__dropdown-item {
  display: flex;
  width: 100%;
  align-items: center;
  gap: 9px;
  height: 34px;
  padding: 0 10px;
  border: 0;
  border-radius: 8px;
  background: transparent;
  color: var(--app-text, #303442);
  font: inherit;
  font-size: 12.5px;
  font-weight: 550;
  text-decoration: none;
  cursor: pointer;
  transition: background-color .14s ease, color .14s ease;
}
.app-topbar__dropdown-item:hover {
  background: var(--app-surface-hover, #f0f1f6);
}
.app-topbar__dropdown-item.is-danger {
  color: var(--creation-danger, #dc2626);
}
.app-topbar__dropdown-item.is-danger:hover {
  background: color-mix(in srgb, var(--creation-danger, #dc2626) 10%, transparent);
}

.app-topbar__dropdown-contact {
  display: flex;
  align-items: center;
  gap: 7px;
  padding: 8px 14px;
  border-top: 1px solid var(--app-border, #eceef4);
  font-size: 11px;
  color: var(--app-text-muted, #9398a8);
}

.app-team-selector {
  flex: 0 0 auto;
  min-width: 0;
  display: block;
  margin: 0 10px 10px;
}
.app-team-selector--super {
  padding: 0 10px;
  font-size: 12px;
  font-weight: 600;
  color: var(--app-text-muted, #9398a8);
}

.topbar-dropdown-fade-enter-active,
.topbar-dropdown-fade-leave-active {
  transition: opacity .15s ease, transform .15s ease;
}
.topbar-dropdown-fade-enter-from,
.topbar-dropdown-fade-leave-to {
  opacity: 0;
  transform: translateY(-4px);
}

@media (max-width: 720px) {
  .app-topbar { padding: 0 12px; }
  .app-user-copy, .app-topbar__doc-link span { display: none; }
}
</style>
