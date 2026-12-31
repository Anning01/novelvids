<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import {
  ArrowLeftRight,
  Camera,
  Check,
  CheckCircle2,
  ChevronRight,
  Copy,
  CreditCard,
  Eye,
  EyeOff,
  KeyRound,
  LoaderCircle,
  LogOut,
  Mail,
  Pencil,
  QrCode,
  ShieldCheck,
  Sparkles,
  UserRound,
  Wallet,
} from 'lucide-vue-next'
import { API_BASE, api, mediaUrl } from '@/api'
import AppBadge from '@/components/AppBadge.vue'
import AppButton from '@/components/AppButton.vue'
import AppModalDialog from '@/components/AppModalDialog.vue'
import QilingLogin from '@/features/auth/QilingLogin.vue'
import { useAuthStore } from '@/features/auth/authStore'
import { refreshPublicSiteSettings, siteSettings } from '@/features/system/siteSettingsStore'
import { tr } from '@/i18n'
import { notice } from '@/shared/notice'
import type { Membership, RechargeOrder, TeamRole } from '@/types'

const auth = useAuthStore()
const route = useRoute()

const loading = ref(true)
const loadError = ref(false)
const avatarFailed = ref(false)
const avatarInput = ref<HTMLInputElement | null>(null)
const uploadingAvatar = ref(false)
const signingOut = ref(false)
const copiedUid = ref(false)

// 编辑个人资料弹窗状态
const showEditProfileModal = ref(false)
const profileForm = ref({ nickname: '', bio: '' })
const nicknameInput = ref<HTMLInputElement | null>(null)
const savingProfile = ref(false)

// 切换空间展开状态（仅当加入多个空间时按需展开）
const showWorkspaceSwitcher = ref(false)

// 修改密码弹窗状态
const showPasswordModal = ref(false)
const passwordForm = ref({ oldPassword: '', newPassword: '', confirmPassword: '' })
const showOldPwd = ref(false)
const showNewPwd = ref(false)
const changingPassword = ref(false)

// 充值弹窗状态
const rechargeTarget = ref<Membership | null>(null)
const rechargeLinkError = ref(false)
const showTopUpModal = ref(false)
const topUpStep = ref<'form' | 'qrcode' | 'success'>('form')
const topUpMode = ref<'wechat' | 'alipay' | 'direct'>('wechat')
const topUpAmount = ref<number | ''>(50)
const topUpNote = ref('')
const topUpSubmitting = ref(false)
const currentOrder = ref<RechargeOrder | null>(null)
const hasAdjustment = computed(() => {
  const order = currentOrder.value
  return order?.payable_amount != null && Number(order.payable_amount) !== Number(order.amount)
})
const qrCodeDataUrl = ref('')
const qrCodeLoading = ref(false)
const topUpPaidDetail = ref<{ amount: number; balance: number } | null>(null)
let pollTimer: ReturnType<typeof setInterval> | null = null

const isGeneratedHandle = computed(() => {
  const u = auth.user?.username || ''
  return u.startsWith('qiling-') || /^(github|google|linuxdo|wechat)_/.test(u)
})

const userEmail = computed(() => {
  const explicit = auth.user?.email?.trim()
  if (explicit) return explicit
  const uname = auth.user?.username?.trim() || ''
  if (uname.includes('@') && !isGeneratedHandle.value) return uname
  return ''
})

const displayName = computed(() => {
  if (auth.user?.nickname?.trim()) return auth.user.nickname.trim()
  if (userEmail.value) return userEmail.value.split('@')[0] || tr('创作者')
  if (!isGeneratedHandle.value && auth.user?.username) return auth.user.username
  return tr('创作者')
})

const userBio = computed(() => auth.user?.bio?.trim() || '')
const formattedUid = computed(() => (auth.user?.id ? String(10000 + auth.user.id) : '—'))
const joinDateText = computed(() => (auth.user?.created_at ? auth.user.created_at.slice(0, 10) : '—'))

const avatarText = computed(() => Array.from(displayName.value.trim())[0]?.toUpperCase() || 'U')
const avatarUrl = computed(() => mediaUrl(auth.user?.avatar_url))
watch(avatarUrl, () => { avatarFailed.value = false })

const current = computed(() => auth.membership)

const otherTeams = computed(() =>
  auth.memberships
    .filter(team => team.team_id !== auth.activeTeamId)
    .sort((a, b) => Number(Boolean(b.is_owner)) - Number(Boolean(a.is_owner))),
)

const canViewTeamBalance = computed(() =>
  Boolean(current.value && (current.value.role === 'admin' || current.value.is_owner || auth.isSuperAdmin) && current.value.team_balance != null),
)

const canTopUpCurrent = computed(() =>
  Boolean(current.value && (current.value.role === 'admin' || current.value.role === 'creator' || auth.isSuperAdmin)),
)

const limit = computed(() => current.value?.cost_limit)
const remaining = computed(() => {
  const used = current.value?.total_cost
  if (limit.value == null || used == null) return null
  const amount = Number(limit.value) - Number(used)
  return Number.isFinite(amount) ? Math.max(0, amount) : null
})

const enabledOnlineMethods = computed<Array<'wxpay' | 'alipay'>>(() => {
  if (!siteSettings.loaded) return ['wxpay']
  if (siteSettings.data?.payment_enabled === false) return []
  const list = (siteSettings.data?.payment_methods || []).filter(
    (m): m is 'wxpay' | 'alipay' => m === 'wxpay' || m === 'alipay',
  )
  return list.length ? list : ['wxpay']
})
const profileQuickAmounts = computed<number[]>(() => {
  const configured = siteSettings.data?.payment_quick_amounts
  if (Array.isArray(configured) && configured.length > 0) return configured
  return [50, 100, 200, 500, 1000]
})
const profileMinAmount = computed(() => Number(siteSettings.data?.payment_min_amount ?? 1) || 1)
const profileMaxAmount = computed(() => Number(siteSettings.data?.payment_max_amount ?? 50000) || 50000)

function roleLabel(role: TeamRole) {
  return tr({ admin: '管理员', creator: '创作者', viewer: '查看者' }[role])
}

function unavailable(team: Membership) {
  if (team.team_status === 0) return tr('空间已停用')
  if (team.status === 0) return tr('成员已禁用')
  return ''
}

function money(value: number | string | null | undefined) {
  if (value == null || value === '' || !Number.isFinite(Number(value))) return '—'
  return '¥ ' + Number(value).toFixed(2)
}

async function copyUid() {
  if (!auth.user?.id) return
  try {
    await navigator.clipboard.writeText(formattedUid.value)
    copiedUid.value = true
    setTimeout(() => { copiedUid.value = false }, 1600)
  } catch {
    notice.info(`UID: ${formattedUid.value}`)
  }
}

async function openEditProfileModal() {
  profileForm.value = {
    nickname: auth.user?.nickname || displayName.value,
    bio: auth.user?.bio || '',
  }
  showEditProfileModal.value = true
  await nextTick()
  nicknameInput.value?.focus()
}

async function saveProfile() {
  const nickname = profileForm.value.nickname.trim()
  const bio = profileForm.value.bio.trim()
  if (!nickname || savingProfile.value) return
  savingProfile.value = true
  try {
    const updated = (await api.updateProfile(nickname, bio)).data
    if (auth.user?.id === updated.id) {
      auth.user.nickname = updated.nickname
      auth.user.bio = updated.bio ?? bio
    }
    showEditProfileModal.value = false
    notice.success(tr('个人资料已保存'))
  } catch (error) {
    notice.error(error instanceof Error ? error.message : tr('个人资料保存失败'))
  } finally {
    savingProfile.value = false
  }
}

async function changeAvatar(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file || uploadingAvatar.value) return
  uploadingAvatar.value = true
  try {
    const updated = (await api.uploadAvatar(file)).data
    if (auth.user?.id === updated.id) auth.user.avatar_url = updated.avatar_url
    notice.success(tr('头像已更新'))
  } catch (error) {
    notice.error(error instanceof Error ? error.message : tr('头像上传失败'))
  } finally {
    uploadingAvatar.value = false
  }
}

function selectTeam(team: Membership) {
  if (unavailable(team) || team.team_id === auth.activeTeamId) return
  auth.setActiveTeam(team.team_id)
  showWorkspaceSwitcher.value = false
  notice.success(tr('已切换至「{p0}」', { p0: team.team_name }))
}

function openPasswordModal() {
  passwordForm.value = { oldPassword: '', newPassword: '', confirmPassword: '' }
  showOldPwd.value = false
  showNewPwd.value = false
  showPasswordModal.value = true
}

async function submitChangePassword() {
  const { oldPassword, newPassword, confirmPassword } = passwordForm.value
  if (changingPassword.value || !oldPassword || newPassword.length < 8) return
  if (newPassword !== confirmPassword) {
    notice.error(tr('两次输入的新密码不一致'))
    return
  }
  changingPassword.value = true
  try {
    await api.changePassword(oldPassword, newPassword)
    notice.success(tr('密码已修改'))
    showPasswordModal.value = false
    passwordForm.value = { oldPassword: '', newPassword: '', confirmPassword: '' }
  } catch (error) {
    notice.error(error instanceof Error ? error.message : tr('修改密码失败'))
  } finally {
    changingPassword.value = false
  }
}

function openTopUpModal(target = current.value, fromPlatformLink = false) {
  if (!target) return
  if (!auth.isSuperAdmin && enabledOnlineMethods.value.length === 0) {
    notice.info(tr('在线充值暂未开放，请联系管理员'))
    return
  }
  rechargeTarget.value = target
  topUpStep.value = 'form'
  if (auth.isSuperAdmin && !fromPlatformLink) {
    topUpMode.value = 'direct'
  } else {
    topUpMode.value = enabledOnlineMethods.value.includes('wxpay')
      ? 'wechat'
      : enabledOnlineMethods.value.includes('alipay')
        ? 'alipay'
        : 'wechat'
  }
  topUpAmount.value = ''
  topUpNote.value = ''
  currentOrder.value = null
  qrCodeDataUrl.value = ''
  topUpPaidDetail.value = null
  stopPolling()
  showTopUpModal.value = true
}

function closeTopUpModal() {
  stopPolling()
  showTopUpModal.value = false
}

function stopPolling() {
  if (pollTimer) {
    clearInterval(pollTimer)
    pollTimer = null
  }
}

onUnmounted(stopPolling)

async function generateQrCode(url: string) {
  qrCodeLoading.value = true
  try {
    const QRCode = (await import('qrcode')).default
    qrCodeDataUrl.value = await QRCode.toDataURL(url, {
      width: 220,
      margin: 1,
      color: { dark: '#000000', light: '#ffffff' },
    })
  } catch (err) {
    console.error('QR code generation error', err)
  } finally {
    qrCodeLoading.value = false
  }
}

function startPolling(outTradeNo: string) {
  stopPolling()
  pollTimer = setInterval(async () => {
    try {
      const res = await api.queryRechargeOrder(outTradeNo)
      if (currentOrder.value?.out_trade_no !== outTradeNo || topUpStep.value !== 'qrcode') return
      if (res.data.status === 'expired' || res.data.status === 'closed') {
        stopPolling()
        topUpStep.value = 'form'
        notice.info(tr('订单已超时过期'))
        return
      }
      if (res.data.status === 'paid') {
        stopPolling()
        topUpPaidDetail.value = {
          amount: Number(res.data.amount),
          balance: Number(res.data.balance_after ?? rechargeTarget.value?.team_balance ?? 0),
        }
        topUpStep.value = 'success'
        notice.success(tr('充值成功！余额已到账'))
        await auth.refreshMe()
      }
    } catch {
      // ignore transient polling errors
    }
  }, 2000)
}

function selectPresetAmount(val: number) {
  topUpAmount.value = val
}

async function handleTopUpSubmit() {
  const target = rechargeTarget.value
  if (!target || topUpSubmitting.value) return
  const amount = Number(topUpAmount.value)
  if (!amount || Number.isNaN(amount) || amount <= 0) {
    notice.error(tr('请输入有效的充值金额'))
    return
  }
  if (topUpMode.value !== 'direct' && (amount < profileMinAmount.value || amount > profileMaxAmount.value)) {
    notice.error(tr('单笔充值金额须在 ¥{p0} ~ ¥{p1} 之间', { p0: profileMinAmount.value, p1: profileMaxAmount.value }))
    return
  }
  topUpSubmitting.value = true
  try {
    if (topUpMode.value === 'direct' && auth.isSuperAdmin) {
      await api.teamTopUp({
        team_id: target.team_id,
        amount,
        note: topUpNote.value.trim() || tr('管理端充值'),
      })
      notice.success(tr('充值成功'))
      closeTopUpModal()
      await auth.refreshMe()
      return
    }

    const useAlipay = topUpMode.value === 'alipay'
    const res = await api.createRechargeOrder({
      team_id: target.team_id,
      amount,
      ...(useAlipay ? { payment_method: 'alipay' as const } : {}),
      note: topUpNote.value.trim() || tr(useAlipay ? '支付宝充值' : '微信支付充值'),
    })
    const order = res.data
    qrCodeDataUrl.value = ''
    currentOrder.value = order
    topUpStep.value = 'qrcode'
    if (order.payment_method.endsWith('_page') && order.code_url && !order.code_url.includes('mock_')) {
      if (!hasAdjustment.value) window.open(order.code_url, '_blank', 'noopener,noreferrer')
    } else if (order.code_url) {
      await generateQrCode(order.code_url)
    }
    startPolling(order.out_trade_no)
  } catch (error) {
    notice.error(error instanceof Error ? error.message : tr('发起充值失败'))
  } finally {
    topUpSubmitting.value = false
  }
}

async function triggerMockPay() {
  if (!currentOrder.value) return
  topUpSubmitting.value = true
  try {
    const res = await api.mockPayRechargeOrder(currentOrder.value.out_trade_no)
    stopPolling()
    topUpPaidDetail.value = {
      amount: Number(res.data.amount),
      balance: Number(res.data.balance_after ?? rechargeTarget.value?.team_balance ?? 0),
    }
    topUpStep.value = 'success'
    notice.success(tr('模拟支付成功！余额已到账'))
    await auth.refreshMe()
  } catch (err) {
    notice.error(err instanceof Error ? err.message : tr('模拟支付失败'))
  } finally {
    topUpSubmitting.value = false
  }
}

async function load() {
  void refreshPublicSiteSettings()
  loading.value = true
  loadError.value = false
  try {
    await auth.refreshMe()
  } catch {
    loadError.value = true
  } finally {
    loading.value = false
  }
}

async function logout() {
  if (signingOut.value) return
  signingOut.value = true
  try {
    await auth.logout()
  } finally {
    signingOut.value = false
  }
}

async function qilingBound() {
  await load()
  if (!loadError.value) notice.success(tr('器灵账号已绑定'))
}

watch(() => [loading.value, loadError.value, route.query.recharge, route.query.team], () => {
  rechargeLinkError.value = false
  if (loading.value || loadError.value || route.query.recharge !== '1') return
  const linkedTeam = route.query.team
  if (auth.deploymentRole === 'platform' && linkedTeam !== undefined) {
    const target = auth.activeMemberships.find(team => String(team.team_id) === linkedTeam && (team.role === 'admin' || team.role === 'creator' || auth.isSuperAdmin))
    if (target) openTopUpModal(target, true)
    else {
      closeTopUpModal()
      rechargeLinkError.value = true
    }
  } else if (current.value && (current.value.role === 'admin' || current.value.role === 'creator' || auth.isSuperAdmin)) {
    openTopUpModal()
  }
})

onMounted(load)
</script>

<template>
  <main class="profile-page">
    <input
      ref="avatarInput"
      class="profile-avatar-input"
      type="file"
      accept="image/jpeg,image/png,image/webp"
      :aria-label="tr('选择头像图片')"
      :disabled="uploadingAvatar"
      @change="changeAvatar"
    />

    <!-- 1. 顶部创作者名片区（即梦 / 可灵 AIGC 极简大气风格） -->
    <section class="profile-hero">
      <div class="profile-hero__glow" aria-hidden="true" />

      <div class="profile-hero__body">
        <div class="profile-avatar-wrap">
          <button
            type="button"
            class="profile-avatar"
            :disabled="loading || loadError || uploadingAvatar || !auth.user"
            :aria-label="tr('更换头像')"
            :title="tr('点击更换头像（支持 JPG / PNG / WebP，最大 5MB）')"
            @click="avatarInput?.click()"
          >
            <img v-if="avatarUrl && !avatarFailed" :src="avatarUrl" alt="" @error="avatarFailed = true" />
            <span v-else>{{ avatarText }}</span>
            <span class="profile-avatar__mask" aria-hidden="true">
              <LoaderCircle v-if="uploadingAvatar" :size="20" class="is-spinning" />
              <Camera v-else :size="20" />
            </span>
          </button>
          <span class="profile-avatar__badge" aria-hidden="true">
            <LoaderCircle v-if="uploadingAvatar" :size="12" class="is-spinning" />
            <Camera v-else :size="12" />
          </span>
        </div>

        <div class="profile-hero__info">
          <div class="profile-hero__title-row">
            <h1>{{ displayName }}</h1>
            <AppBadge v-if="auth.isSuperAdmin" tone="info">{{ tr('超级管理员') }}</AppBadge>
            <AppBadge v-else-if="current" tone="neutral">{{ roleLabel(current.role) }}</AppBadge>
          </div>

          <p
            class="profile-hero__bio"
            :class="{ 'is-placeholder': !userBio }"
            @click="!loading && !loadError && auth.user && openEditProfileModal()"
          >
            {{ userBio || tr('添加一句个人简介，记录你的创作方向…') }}
          </p>

          <div class="profile-hero__chips">
            <button v-if="auth.user?.id" type="button" class="profile-chip is-interactive" :title="tr('点击复制 UID')" @click="copyUid">
              <span>UID {{ formattedUid }}</span>
              <Check v-if="copiedUid" :size="12" class="is-copied" />
              <Copy v-else :size="12" />
            </button>
            <span v-if="userEmail" class="profile-chip">
              <Mail :size="12" aria-hidden="true" />
              <span>{{ userEmail }}</span>
            </span>
            <span v-if="auth.user?.created_at" class="profile-chip">
              <span>{{ tr('加入于 {p0}', { p0: joinDateText }) }}</span>
            </span>
          </div>
        </div>

        <div v-if="auth.user" class="profile-hero__actions">
          <AppButton
            type="button"
            variant="secondary"
            size="sm"
            :aria-label="tr('修改昵称')"
            :disabled="loading || loadError"
            @click="openEditProfileModal"
          >
            <Pencil :size="14" aria-hidden="true" />
            <span>{{ tr('编辑资料') }}</span>
          </AppButton>
        </div>
      </div>
    </section>

    <div v-if="loading" class="profile-card profile-state" role="status">{{ tr('正在加载个人中心…') }}</div>
    <div v-else-if="loadError" class="profile-card profile-state" role="alert">
      <span>{{ tr('个人中心加载失败，请重试。') }}</span>
      <AppButton type="button" variant="secondary" size="sm" @click="load">{{ tr('重试') }}</AppButton>
    </div>

    <div v-else class="profile-sections">
      <p v-if="rechargeLinkError" role="alert" class="profile-card profile-state is-error">
        {{ tr('当前账号无法为这个 API 平台账户充值。请使用创建该 Key 的平台账号登录。') }}
      </p>

      <!-- 2. 个人资料卡片 -->
      <section class="profile-card" aria-labelledby="profile-details-title">
        <header class="profile-card__header">
          <div class="profile-card__title-group">
            <UserRound :size="17" class="profile-card__icon" aria-hidden="true" />
            <h2 id="profile-details-title">{{ tr('个人资料') }}</h2>
          </div>
          <button
            v-if="auth.user"
            type="button"
            class="profile-inline-action"
            @click="openEditProfileModal"
          >
            {{ tr('修改资料') }}
          </button>
        </header>

        <dl class="profile-info-grid">
          <div class="profile-info-item">
            <dt>{{ tr('显示昵称') }}</dt>
            <dd>{{ displayName }}</dd>
          </div>

          <div class="profile-info-item">
            <dt>{{ tr('用户 UID') }}</dt>
            <dd class="is-mono">
              <span>{{ formattedUid }}</span>
              <button v-if="auth.user?.id" type="button" class="profile-icon-copy" :aria-label="tr('复制 UID')" @click="copyUid">
                <Check v-if="copiedUid" :size="13" class="is-copied" />
                <Copy v-else :size="13" />
              </button>
            </dd>
          </div>

          <div class="profile-info-item">
            <dt>{{ tr('登录邮箱') }}</dt>
            <dd :class="{ 'is-muted': !userEmail }">{{ userEmail || tr('未绑定邮箱') }}</dd>
          </div>

          <div class="profile-info-item">
            <dt>{{ tr('注册时间') }}</dt>
            <dd class="is-mono">{{ joinDateText }}</dd>
          </div>

          <div class="profile-info-item">
            <dt>{{ tr('当前创作空间') }}</dt>
            <dd class="profile-workspace-cell">
              <template v-if="current">
                <span class="profile-workspace-name">{{ current.team_name }}</span>
                <span class="profile-mini-tag">{{ current.is_owner ? tr('个人空间') : roleLabel(current.role) }}</span>
              </template>
              <span v-else class="is-muted">{{ auth.isSuperAdmin ? tr('全平台管理视角') : tr('暂未加入空间') }}</span>

              <button
                v-if="otherTeams.length > 0"
                type="button"
                class="profile-switch-trigger"
                @click="showWorkspaceSwitcher = !showWorkspaceSwitcher"
              >
                <ArrowLeftRight :size="12" aria-hidden="true" />
                <span>{{ tr('切换空间 ({p0})', { p0: otherTeams.length }) }}</span>
              </button>
            </dd>
          </div>

          <div class="profile-info-item">
            <dt>{{ tr('个人简介') }}</dt>
            <dd :class="{ 'is-muted': !userBio }">{{ userBio || tr('暂未填写个人简介') }}</dd>
          </div>
        </dl>

        <!-- 仅当用户拥有多个空间且点击「切换空间」时展开，单团队用户零冗余卡片 -->
        <div v-if="otherTeams.length > 0 && showWorkspaceSwitcher" class="profile-workspace-drawer">
          <div class="profile-workspace-drawer__title">{{ tr('可切换的创作空间') }}</div>
          <ul class="team-list">
            <li v-for="team in otherTeams" :key="team.team_id">
              <div class="team-info">
                <strong>{{ team.team_name }}</strong>
                <span class="team-meta">
                  {{ team.is_owner ? tr('个人空间') : roleLabel(team.role) }}
                  <template v-if="team.joined_at"> · {{ team.joined_at.slice(0, 10) }}</template>
                </span>
              </div>
              <span v-if="unavailable(team)" class="profile-mini-tag is-disabled">{{ unavailable(team) }}</span>
              <AppButton
                v-else
                variant="secondary"
                size="xs"
                type="button"
                :aria-label="tr('切换到 {p0}', { p0: team.team_name })"
                @click="selectTeam(team)"
              >
                {{ tr('切换') }}
              </AppButton>
            </li>
          </ul>
        </div>
      </section>

      <!-- 3. 创作额度与钱包（仅展示核心余额与消费，单一充值入口，无多余内部文案） -->
      <section v-if="current" class="profile-card profile-wallet-card" aria-labelledby="profile-wallet-title">
        <header class="profile-card__header">
          <div class="profile-card__title-group">
            <Wallet :size="17" class="profile-card__icon" aria-hidden="true" />
            <h2 id="profile-wallet-title">{{ tr('创作额度') }}</h2>
          </div>
          <div class="profile-wallet-actions">
            <RouterLink v-if="auth.canAccessBilling" class="profile-inline-link" to="/billing">
              <span>{{ tr('账单明细') }}</span>
              <ChevronRight :size="14" aria-hidden="true" />
            </RouterLink>
            <AppButton
              v-if="canTopUpCurrent"
              type="button"
              variant="primary"
              size="sm"
              class="profile-topup-btn"
              @click="openTopUpModal()"
            >
              <CreditCard :size="14" aria-hidden="true" />
              <span>{{ tr('充值余额') }}</span>
            </AppButton>
          </div>
        </header>

        <div class="profile-wallet-stats">
          <div v-if="canViewTeamBalance" class="profile-stat-block is-primary">
            <span class="profile-stat-label">{{ tr('当前可用余额') }}</span>
            <strong class="profile-stat-value">{{ money(current.team_balance) }}</strong>
          </div>

          <div class="profile-stat-block">
            <span class="profile-stat-label">{{ tr('累计创作消耗') }}</span>
            <strong class="profile-stat-value">{{ money(current.total_cost) }}</strong>
          </div>

          <div v-if="remaining != null" class="profile-stat-block">
            <span class="profile-stat-label">{{ tr('剩余个人配额') }}</span>
            <strong class="profile-stat-value">{{ money(remaining) }}</strong>
          </div>
        </div>
      </section>

      <!-- 4. 账号与安全（现代分组设置行，弹窗式改密） -->
      <section class="profile-card" aria-labelledby="profile-security-title">
        <header class="profile-card__header">
          <div class="profile-card__title-group">
            <ShieldCheck :size="17" class="profile-card__icon" aria-hidden="true" />
            <h2 id="profile-security-title">{{ tr('账号与安全') }}</h2>
          </div>
        </header>

        <div class="profile-setting-list">
          <template v-if="auth.provider === 'qiling'">
            <div class="profile-setting-row">
              <div class="profile-setting-row__main">
                <strong>{{ tr('微信扫码绑定') }}</strong>
                <p>{{ tr('使用绑定的微信扫码快速登录工作台') }}</p>
              </div>
              <AppBadge :tone="auth.qilingBound ? 'success' : 'warning'">
                {{ auth.qilingBound ? tr('已绑定') : tr('待绑定') }}
              </AppBadge>
            </div>
            <div v-if="auth.qilingEnabled && !auth.qilingBound" class="profile-qiling-box">
              <QilingLogin bind @bound="qilingBound" />
            </div>
          </template>

          <template v-else>
            <div class="profile-setting-row">
              <div class="profile-setting-row__main">
                <strong>{{ tr('登录密码') }}</strong>
                <p>{{ tr('定期更换高强度密码可更好保护创作资产安全') }}</p>
              </div>
              <AppButton
                type="button"
                variant="secondary"
                size="sm"
                data-action="open-password-modal"
                @click="openPasswordModal"
              >
                <KeyRound :size="14" aria-hidden="true" />
                <span>{{ tr('修改密码') }}</span>
              </AppButton>
            </div>
          </template>

          <div class="profile-setting-row">
            <div class="profile-setting-row__main">
              <strong>{{ tr('退出当前账号') }}</strong>
              <p>{{ tr('安全退出当前浏览器会话，下次访问需重新登录') }}</p>
            </div>
            <AppButton
              class="profile-logout"
              type="button"
              variant="ghost"
              size="sm"
              :disabled="signingOut"
              :loading="signingOut"
              @click="logout"
            >
              <LogOut :size="14" aria-hidden="true" />
              <span>{{ tr('退出登录') }}</span>
            </AppButton>
          </div>
        </div>
      </section>
    </div>

    <footer class="profile-footer">
      <RouterLink to="/legal">{{ tr('软件协议与知识产权证明') }}</RouterLink>
      <span aria-hidden="true">·</span>
      <a :href="API_BASE + '/auth/legal/terms'" target="_blank" rel="noopener noreferrer">{{ tr('用户协议') }}</a>
      <span aria-hidden="true">·</span>
      <a :href="API_BASE + '/auth/legal/privacy'" target="_blank" rel="noopener noreferrer">{{ tr('隐私政策') }}</a>
      <span aria-hidden="true">·</span>
      <a :href="API_BASE + '/auth/legal/privacy#account-data-requests'" target="_blank" rel="noopener noreferrer">{{ tr('账号与数据申请') }}</a>
    </footer>

    <!-- 弹窗 1：编辑个人资料 -->
    <AppModalDialog
      :open="showEditProfileModal"
      :title="tr('编辑个人资料')"
      :subtitle="tr('完善头像、昵称与个人创作简介')"
      :icon="Sparkles"
      width="sm"
      as-form
      :busy="savingProfile"
      @close="showEditProfileModal = false"
      @submit="saveProfile"
    >
      <div class="profile-edit-avatar-row">
        <div class="profile-avatar is-preview" @click="avatarInput?.click()">
          <img v-if="avatarUrl && !avatarFailed" :src="avatarUrl" alt="" @error="avatarFailed = true" />
          <span v-else>{{ avatarText }}</span>
        </div>
        <div class="profile-edit-avatar-meta">
          <AppButton type="button" variant="secondary" size="xs" :loading="uploadingAvatar" @click="avatarInput?.click()">
            <Camera :size="13" aria-hidden="true" />
            <span>{{ tr('上传新头像') }}</span>
          </AppButton>
          <small>{{ tr('支持 JPG、PNG、WebP，大小不超过 5MB') }}</small>
        </div>
      </div>

      <label class="app-modal-field">
        <span>{{ tr('显示昵称') }}</span>
        <input
          ref="nicknameInput"
          v-model="profileForm.nickname"
          :aria-label="tr('昵称')"
          type="text"
          autocomplete="nickname"
          maxlength="40"
          required
          :placeholder="tr('输入你的创作者昵称')"
          :disabled="savingProfile"
        />
      </label>

      <label class="app-modal-field">
        <div class="profile-field-label-row">
          <span>{{ tr('个人简介') }}</span>
          <small>{{ profileForm.bio.length }} / 120</small>
        </div>
        <textarea
          v-model="profileForm.bio"
          :aria-label="tr('个人简介')"
          rows="3"
          maxlength="120"
          :placeholder="tr('简单介绍你的创作领域、风格偏好或工作室定位…')"
          :disabled="savingProfile"
        />
      </label>

      <template #footer>
        <AppButton type="button" variant="secondary" size="sm" :disabled="savingProfile" @click="showEditProfileModal = false">
          {{ tr('取消') }}
        </AppButton>
        <AppButton type="submit" variant="primary" size="sm" :disabled="!profileForm.nickname.trim()" :loading="savingProfile">
          {{ tr('保存资料') }}
        </AppButton>
      </template>
    </AppModalDialog>

    <!-- 弹窗 2：修改登录密码 -->
    <AppModalDialog
      :open="showPasswordModal"
      :title="tr('修改登录密码')"
      :subtitle="tr('新密码需至少 8 位字符')"
      :icon="KeyRound"
      width="sm"
      as-form
      :busy="changingPassword"
      @close="showPasswordModal = false"
      @submit="submitChangePassword"
    >
      <label class="app-modal-field">
        <span>{{ tr('当前密码') }}</span>
        <div class="profile-pwd-box">
          <input
            v-model="passwordForm.oldPassword"
            :type="showOldPwd ? 'text' : 'password'"
            autocomplete="current-password"
            required
            :placeholder="tr('输入当前正在使用的密码')"
            :disabled="changingPassword"
          />
          <button type="button" class="profile-pwd-eye" :aria-label="tr(showOldPwd ? '隐藏密码' : '显示密码')" @click="showOldPwd = !showOldPwd">
            <component :is="showOldPwd ? EyeOff : Eye" :size="15" />
          </button>
        </div>
      </label>

      <label class="app-modal-field">
        <span>{{ tr('新密码') }}</span>
        <div class="profile-pwd-box">
          <input
            v-model="passwordForm.newPassword"
            :type="showNewPwd ? 'text' : 'password'"
            autocomplete="new-password"
            minlength="8"
            required
            :placeholder="tr('设置至少 8 位新密码')"
            :disabled="changingPassword"
          />
          <button type="button" class="profile-pwd-eye" :aria-label="tr(showNewPwd ? '隐藏密码' : '显示密码')" @click="showNewPwd = !showNewPwd">
            <component :is="showNewPwd ? EyeOff : Eye" :size="15" />
          </button>
        </div>
      </label>

      <label class="app-modal-field">
        <span>{{ tr('确认新密码') }}</span>
        <input
          v-model="passwordForm.confirmPassword"
          :type="showNewPwd ? 'text' : 'password'"
          autocomplete="new-password"
          minlength="8"
          required
          :placeholder="tr('再次输入新密码')"
          :disabled="changingPassword"
        />
      </label>

      <template #footer>
        <AppButton type="button" variant="secondary" size="sm" :disabled="changingPassword" @click="showPasswordModal = false">
          {{ tr('取消') }}
        </AppButton>
        <AppButton
          type="submit"
          variant="primary"
          size="sm"
          :disabled="!passwordForm.oldPassword || passwordForm.newPassword.length < 8 || !passwordForm.confirmPassword"
          :loading="changingPassword"
        >
          {{ tr('确认修改') }}
        </AppButton>
      </template>
    </AppModalDialog>

    <!-- 弹窗 3：充值弹窗 -->
    <AppModalDialog
      :open="showTopUpModal"
      :title="tr('账户余额充值')"
      :subtitle="rechargeTarget ? tr('当前空间：{p0}', { p0: rechargeTarget.team_name }) : ''"
      :icon="CreditCard"
      width="sm"
      @close="closeTopUpModal"
    >
      <div class="profile-topup-team-info">
        <span class="profile-topup-label">{{ tr('充值空间') }}</span>
        <strong class="profile-topup-team-name">{{ rechargeTarget?.team_name }}</strong>
        <span class="profile-topup-current-bal">{{ tr('可用余额：{p0}', { p0: money(rechargeTarget?.team_balance) }) }}</span>
      </div>

      <template v-if="topUpStep === 'form'">
        <form class="profile-topup-form" @submit.prevent="handleTopUpSubmit">
          <div v-if="auth.isSuperAdmin || enabledOnlineMethods.length > 1" class="profile-topup-mode-selector">
            <label v-if="enabledOnlineMethods.includes('wxpay')" class="profile-radio-label">
              <input v-model="topUpMode" type="radio" value="wechat" />
              <span>{{ tr('微信支付（线上扫码）') }}</span>
            </label>
            <label v-if="enabledOnlineMethods.includes('alipay')" class="profile-radio-label">
              <input v-model="topUpMode" type="radio" value="alipay" />
              <span>{{ tr('支付宝（在线充值）') }}</span>
            </label>
            <label v-if="auth.isSuperAdmin" class="profile-radio-label">
              <input v-model="topUpMode" type="radio" value="direct" />
              <span>{{ tr('管理员人工充值（直接到账）') }}</span>
            </label>
          </div>

          <div class="profile-preset-amounts">
            <button
              v-for="amt in profileQuickAmounts"
              :key="amt"
              type="button"
              class="profile-preset-btn"
              :class="{ 'is-active': topUpAmount === amt }"
              @click="selectPresetAmount(amt)"
            >
              ¥ {{ amt }}
            </button>
          </div>

          <label class="profile-topup-field">
            <span>{{ tr('充值金额（元）') }}</span>
            <input
              v-model.number="topUpAmount"
              type="number"
              :min="topUpMode === 'direct' ? 0.01 : profileMinAmount"
              :max="topUpMode === 'direct' ? undefined : profileMaxAmount"
              step="0.01"
              required
              placeholder="0.00"
              :disabled="topUpSubmitting"
            />
          </label>

          <label class="profile-topup-field">
            <span>{{ tr('备注说明（可选）') }}</span>
            <input
              v-model="topUpNote"
              type="text"
              :placeholder="tr('如：短剧创作额度充值')"
              :disabled="topUpSubmitting"
            />
          </label>

          <div class="profile-modal-actions">
            <AppButton variant="secondary" size="sm" type="button" :disabled="topUpSubmitting" @click="closeTopUpModal">
              {{ tr('取消') }}
            </AppButton>
            <AppButton variant="primary" size="sm" type="submit" :loading="topUpSubmitting">
              {{ topUpMode === 'direct' ? tr('确认充值') : topUpMode === 'alipay' ? tr('支付宝充值') : tr('微信支付充值') }}
            </AppButton>
          </div>
        </form>
      </template>

      <template v-else-if="topUpStep === 'qrcode'">
        <div class="profile-qrcode-box">
          <div class="profile-qrcode-header">
            <span class="profile-qrcode-amount">{{ tr('实需金额') }} ¥ {{ Number(currentOrder?.payable_amount ?? currentOrder?.amount ?? topUpAmount).toFixed(2) }}</span>
            <strong v-if="hasAdjustment">
              {{ tr('请按实需金额付款，到账 ¥{p0}。', { p0: Number(currentOrder?.amount).toFixed(2) }) }}
            </strong>
            <span class="profile-qrcode-order-no">{{ tr('订单号：{p0}', { p0: currentOrder?.out_trade_no }) }}</span>
          </div>

          <a
            v-if="currentOrder?.payment_method.endsWith('_page') && currentOrder.code_url"
            :href="currentOrder.code_url" target="_blank" rel="noopener noreferrer"
          >
            {{ currentOrder.payment_method === 'alipay_page' ? tr('前往支付宝收银台支付') : tr('前往码支付收银台') }}
          </a>
          <div v-else class="profile-qrcode-container">
            <div v-if="qrCodeLoading" class="profile-qrcode-loading">
              <LoaderCircle class="is-spinning" :size="30" aria-hidden="true" />
              <span>{{ tr('正在生成支付二维码…') }}</span>
            </div>
            <img v-else-if="qrCodeDataUrl" :src="qrCodeDataUrl" :alt="tr('支付二维码')" class="profile-qrcode-img" />
            <div v-else class="profile-qrcode-failed">
              <p>{{ tr('二维码生成失败，请稍后重试') }}</p>
            </div>
          </div>

          <div class="profile-qrcode-footer">
            <p v-if="!currentOrder?.payment_method.endsWith('_page')" class="profile-qrcode-tip">
              <QrCode :size="15" aria-hidden="true" />
              {{ String(currentOrder?.payment_method || '').includes('alipay') ? tr('请使用支付宝完成支付') : tr('请使用手机微信扫一扫完成支付') }}
            </p>
            <p class="profile-qrcode-subtip">{{ tr('支付成功后自动到账，请勿关闭窗口') }}</p>
          </div>

          <div class="profile-modal-actions">
            <AppButton variant="secondary" size="sm" type="button" @click="topUpStep = 'form'; stopPolling()">
              {{ tr('返回修改金额') }}
            </AppButton>
            <AppButton
              v-if="currentOrder?.code_url?.includes('mock_') && !currentOrder.payment_method.startsWith('mapay_')"
              variant="primary"
              size="sm"
              type="button"
              @click="triggerMockPay"
            >
              {{ tr('[测试] 模拟微信支付成功') }}
            </AppButton>
            <AppButton variant="secondary" size="sm" type="button" @click="closeTopUpModal">
              {{ tr('关闭') }}
            </AppButton>
          </div>
        </div>
      </template>

      <template v-else-if="topUpStep === 'success'">
        <div class="profile-topup-success">
          <CheckCircle2 :size="46" class="profile-success-icon" aria-hidden="true" />
          <h4>{{ tr('充值成功') }}</h4>
          <p class="profile-success-amount">+ ¥ {{ Number(topUpPaidDetail?.amount || topUpAmount).toFixed(2) }}</p>
          <p class="profile-success-bal">
            {{ tr('当前可用余额：{p0}', { p0: money(topUpPaidDetail?.balance ?? rechargeTarget?.team_balance) }) }}
          </p>
          <div class="profile-modal-actions">
            <AppButton variant="primary" size="sm" type="button" @click="closeTopUpModal">
              {{ tr('完成') }}
            </AppButton>
          </div>
        </div>
      </template>
    </AppModalDialog>
  </main>
</template>

<style scoped>
.profile-page {
  max-width: 880px;
  margin: 0 auto;
  padding: 28px 20px 56px;
  color: var(--app-text);
}

.profile-avatar-input {
  display: none;
}

/* 1. 顶部创作者名片区 */
.profile-hero {
  position: relative;
  overflow: hidden;
  margin-bottom: 18px;
  border: 1px solid var(--app-border);
  border-radius: 20px;
  background: var(--app-surface);
  box-shadow: 0 6px 24px rgb(15 23 42 / 4%);
}

.profile-hero__glow {
  position: absolute;
  inset: 0 0 auto;
  height: 112px;
  background:
    radial-gradient(ellipse 68% 120% at 14% 0%, color-mix(in srgb, var(--app-accent) 18%, transparent), transparent 72%),
    radial-gradient(ellipse 52% 100% at 88% 10%, color-mix(in srgb, #8b5cf6 13%, transparent), transparent 70%);
  pointer-events: none;
}

.profile-hero__body {
  position: relative;
  display: grid;
  grid-template-columns: auto minmax(0, 1fr) auto;
  align-items: center;
  gap: 22px;
  padding: 28px 28px 26px;
}

.profile-avatar-wrap {
  position: relative;
  flex-shrink: 0;
}

.profile-avatar {
  position: relative;
  display: grid;
  place-items: center;
  width: 78px;
  height: 78px;
  padding: 0;
  overflow: hidden;
  border: 2px solid color-mix(in srgb, var(--app-accent) 26%, var(--app-border));
  border-radius: 22px;
  background: linear-gradient(145deg, color-mix(in srgb, var(--app-accent) 18%, var(--app-surface)), var(--app-accent-soft));
  color: var(--app-accent);
  font-size: 28px;
  font-weight: 760;
  cursor: pointer;
  transition: transform 0.18s ease, border-color 0.18s ease, box-shadow 0.18s ease;
}

.profile-avatar:hover:not(:disabled) {
  border-color: var(--app-accent);
  box-shadow: 0 6px 18px color-mix(in srgb, var(--app-accent) 22%, transparent);
}

.profile-avatar:disabled {
  cursor: default;
}

.profile-avatar img {
  width: 100%;
  height: 100%;
  object-fit: cover;
}

.profile-avatar__mask {
  position: absolute;
  inset: 0;
  display: grid;
  place-items: center;
  background: rgb(15 23 42 / 46%);
  color: #fff;
  opacity: 0;
  transition: opacity 0.16s ease;
}

.profile-avatar:hover:not(:disabled) .profile-avatar__mask {
  opacity: 1;
}

.profile-avatar__badge {
  position: absolute;
  right: -3px;
  bottom: -3px;
  display: grid;
  place-items: center;
  width: 24px;
  height: 24px;
  border: 2px solid var(--app-surface);
  border-radius: 50%;
  background: var(--app-accent);
  color: #fff;
  pointer-events: none;
}

.profile-hero__info {
  min-width: 0;
}

.profile-hero__title-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
}

.profile-hero__title-row h1 {
  margin: 0;
  font-size: clamp(21px, 2.4vw, 25px);
  font-weight: 740;
  letter-spacing: -0.02em;
  line-height: 1.25;
  color: var(--app-text);
}

.profile-hero__bio {
  margin: 7px 0 12px;
  font-size: 13.5px;
  line-height: 1.55;
  color: var(--app-text-secondary);
  cursor: pointer;
  max-width: 560px;
  overflow-wrap: anywhere;
}

.profile-hero__bio.is-placeholder {
  color: var(--app-text-muted);
}

.profile-hero__bio:hover {
  color: var(--app-text);
}

.profile-hero__chips {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.profile-chip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 26px;
  padding: 0 10px;
  border: 1px solid var(--app-border);
  border-radius: 999px;
  background: var(--app-surface-muted);
  color: var(--app-text-secondary);
  font-size: 12px;
  font-variant-numeric: tabular-nums;
}

.profile-chip.is-interactive {
  font-family: inherit;
  cursor: pointer;
  transition: border-color 0.15s ease, color 0.15s ease;
}

.profile-chip.is-interactive:hover {
  border-color: var(--app-accent);
  color: var(--app-text);
}

.is-copied {
  color: #10b981;
}

/* 主体卡片区 */
.profile-sections {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.profile-card {
  padding: 22px 26px;
  border: 1px solid var(--app-border);
  border-radius: 18px;
  background: var(--app-surface);
}

.profile-state {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  color: var(--app-text-secondary);
  font-size: 13.5px;
}

.profile-state.is-error {
  border-color: color-mix(in srgb, #ef4444 35%, var(--app-border));
  color: #ef4444;
}

.profile-card__header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 18px;
}

.profile-card__title-group {
  display: inline-flex;
  align-items: center;
  gap: 8px;
}

.profile-card__icon {
  color: var(--app-accent);
}

.profile-card__header h2 {
  margin: 0;
  font-size: 15.5px;
  font-weight: 680;
  color: var(--app-text);
}

.profile-inline-action,
.profile-inline-link {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--app-accent);
  font: inherit;
  font-size: 13px;
  font-weight: 580;
  text-decoration: none;
  cursor: pointer;
}

.profile-inline-action:hover,
.profile-inline-link:hover {
  text-decoration: underline;
  text-underline-offset: 3px;
}

/* 2. 个人资料双列网格 */
.profile-info-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 16px 32px;
  margin: 0;
}

.profile-info-item {
  display: flex;
  flex-direction: column;
  gap: 5px;
  min-width: 0;
  padding-bottom: 14px;
  border-bottom: 1px solid color-mix(in srgb, var(--app-border) 65%, transparent);
}

.profile-info-item:nth-last-child(-n + 2) {
  padding-bottom: 0;
  border-bottom: 0;
}

.profile-info-item dt {
  color: var(--app-text-muted);
  font-size: 12px;
  font-weight: 520;
}

.profile-info-item dd {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  margin: 0;
  color: var(--app-text);
  font-size: 14px;
  font-weight: 560;
  line-height: 1.45;
  overflow-wrap: anywhere;
}

.profile-info-item dd.is-mono {
  font-variant-numeric: tabular-nums;
}

.profile-info-item dd.is-muted,
.is-muted {
  color: var(--app-text-muted);
  font-weight: 450;
}

.profile-icon-copy {
  display: inline-grid;
  place-items: center;
  width: 24px;
  height: 24px;
  padding: 0;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: var(--app-text-muted);
  cursor: pointer;
}

.profile-icon-copy:hover {
  background: var(--app-surface-muted);
  color: var(--app-text);
}

.profile-mini-tag {
  display: inline-flex;
  align-items: center;
  height: 21px;
  padding: 0 8px;
  border-radius: 6px;
  background: var(--app-surface-muted);
  color: var(--app-text-secondary);
  font-size: 11.5px;
  font-weight: 560;
}

.profile-mini-tag.is-disabled {
  opacity: 0.65;
}

.profile-switch-trigger {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  height: 23px;
  padding: 0 9px;
  border: 1px solid var(--app-border);
  border-radius: 999px;
  background: transparent;
  color: var(--app-accent);
  font: inherit;
  font-size: 11.5px;
  font-weight: 600;
  cursor: pointer;
  transition: background-color 0.15s ease, border-color 0.15s ease;
}

.profile-switch-trigger:hover {
  border-color: var(--app-accent);
  background: var(--app-accent-soft);
}

.profile-workspace-drawer {
  margin-top: 16px;
  padding: 14px 16px;
  border: 1px solid var(--app-border);
  border-radius: 12px;
  background: var(--app-surface-muted);
}

.profile-workspace-drawer__title {
  margin-bottom: 10px;
  color: var(--app-text-secondary);
  font-size: 12px;
  font-weight: 600;
}

.team-list {
  display: grid;
  gap: 8px;
  margin: 0;
  padding: 0;
  list-style: none;
}

.team-list li {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 12px;
  border: 1px solid var(--app-border);
  border-radius: 10px;
  background: var(--app-surface);
}

.team-info {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.team-info strong {
  font-size: 13.5px;
  color: var(--app-text);
}

.team-meta {
  font-size: 12px;
  color: var(--app-text-muted);
}

/* 3. 创作额度与钱包 */
.profile-wallet-actions {
  display: inline-flex;
  align-items: center;
  gap: 14px;
}

.profile-wallet-stats {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
  gap: 12px;
}

.profile-stat-block {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 15px 18px;
  border: 1px solid var(--app-border);
  border-radius: 13px;
  background: var(--app-surface-muted);
}

.profile-stat-block.is-primary {
  border-color: color-mix(in srgb, var(--app-accent) 26%, var(--app-border));
  background: linear-gradient(135deg, color-mix(in srgb, var(--app-accent) 9%, var(--app-surface)), var(--app-surface-muted));
}

.profile-stat-label {
  color: var(--app-text-secondary);
  font-size: 12px;
}

.profile-stat-value {
  color: var(--app-text);
  font-size: 22px;
  font-weight: 740;
  font-variant-numeric: tabular-nums;
  letter-spacing: -0.02em;
}

.profile-stat-block.is-primary .profile-stat-value {
  color: var(--app-accent);
}

/* 4. 账号与安全 */
.profile-setting-list {
  display: flex;
  flex-direction: column;
}

.profile-setting-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  padding: 14px 0;
  border-top: 1px solid color-mix(in srgb, var(--app-border) 70%, transparent);
}

.profile-setting-row:first-child {
  padding-top: 2px;
  border-top: 0;
}

.profile-setting-row:last-child {
  padding-bottom: 0;
}

.profile-setting-row__main strong {
  display: block;
  font-size: 14px;
  font-weight: 620;
  color: var(--app-text);
}

.profile-setting-row__main p {
  margin: 3px 0 0;
  font-size: 12.5px;
  color: var(--app-text-muted);
}

.profile-qiling-box {
  margin-bottom: 12px;
  padding: 14px;
  border: 1px solid var(--app-border);
  border-radius: 12px;
  background: var(--app-surface-muted);
}

.profile-footer {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: center;
  gap: 10px;
  margin-top: 26px;
  color: var(--app-text-muted);
  font-size: 12px;
}

.profile-footer a {
  color: var(--app-text-secondary);
  text-decoration: none;
}

.profile-footer a:hover {
  color: var(--app-accent);
  text-decoration: underline;
}

/* 编辑个人资料 & 修改密码弹窗内容 */
.profile-edit-avatar-row {
  display: flex;
  align-items: center;
  gap: 14px;
  padding: 12px 14px;
  border: 1px solid var(--app-border);
  border-radius: 12px;
  background: var(--app-surface-muted);
}

.profile-avatar.is-preview {
  width: 56px;
  height: 56px;
  border-radius: 16px;
  font-size: 21px;
}

.profile-edit-avatar-meta {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 5px;
}

.profile-edit-avatar-meta small {
  color: var(--app-text-muted);
  font-size: 11.5px;
}

.profile-field-label-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.profile-field-label-row small {
  color: var(--app-text-muted);
  font-size: 11.5px;
  font-variant-numeric: tabular-nums;
}

.app-modal-field textarea {
  width: 100%;
  padding: 10px 12px;
  border: 1px solid var(--app-border);
  border-radius: 10px;
  background: var(--app-surface);
  color: var(--app-text);
  font: inherit;
  font-size: 13.5px;
  line-height: 1.55;
  resize: vertical;
}

.app-modal-field textarea:focus-visible {
  outline: 2px solid var(--app-accent);
  outline-offset: 1px;
}

.profile-pwd-box {
  position: relative;
}

.profile-pwd-box input {
  width: 100%;
  padding-right: 38px !important;
}

.profile-pwd-eye {
  position: absolute;
  top: 50%;
  right: 6px;
  transform: translateY(-50%);
  display: grid;
  place-items: center;
  width: 30px;
  height: 30px;
  padding: 0;
  border: 0;
  border-radius: 7px;
  background: transparent;
  color: var(--app-text-muted);
  cursor: pointer;
}

.profile-pwd-eye:hover {
  color: var(--app-text);
  background: var(--app-surface-muted);
}

/* 充值弹窗内部样式 */
.profile-topup-team-info {
  display: flex;
  flex-direction: column;
  gap: 3px;
  padding: 12px 14px;
  border: 1px solid var(--app-border);
  border-radius: 11px;
  background: var(--app-surface-muted);
}

.profile-topup-label {
  font-size: 11.5px;
  color: var(--app-text-muted);
}

.profile-topup-team-name {
  font-size: 15px;
  color: var(--app-text);
}

.profile-topup-current-bal {
  font-size: 12.5px;
  color: var(--app-text-secondary);
}

.profile-topup-form {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.profile-topup-mode-selector {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.profile-radio-label {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px 11px;
  border: 1px solid var(--app-border);
  border-radius: 9px;
  font-size: 13px;
  cursor: pointer;
}

.profile-preset-amounts {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 8px;
}

.profile-preset-btn {
  height: 36px;
  border: 1px solid var(--app-border);
  border-radius: 9px;
  background: var(--app-surface);
  color: var(--app-text);
  font: inherit;
  font-size: 13px;
  font-weight: 600;
  cursor: pointer;
}

.profile-preset-btn.is-active {
  border-color: var(--app-accent);
  background: var(--app-accent-soft);
  color: var(--app-accent);
}

.profile-topup-field {
  display: flex;
  flex-direction: column;
  gap: 6px;
  font-size: 12.5px;
  color: var(--app-text-secondary);
}

.profile-topup-field input {
  height: 38px;
  padding: 0 12px;
  border: 1px solid var(--app-border);
  border-radius: 9px;
  background: var(--app-surface);
  color: var(--app-text);
  font: inherit;
  font-size: 14px;
}

.profile-modal-actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  margin-top: 6px;
}

.profile-qrcode-box,
.profile-topup-success {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 12px;
  padding: 8px 0 2px;
  text-align: center;
}

.profile-qrcode-header {
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.profile-qrcode-amount {
  font-size: 24px;
  font-weight: 760;
  color: var(--app-text);
}

.profile-qrcode-order-no {
  font-size: 12px;
  color: var(--app-text-muted);
}

.profile-qrcode-img {
  width: 204px;
  height: 204px;
  padding: 10px;
  border: 1px solid var(--app-border);
  border-radius: 12px;
  background: #fff;
}

.profile-qrcode-loading,
.profile-qrcode-failed {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 8px;
  width: 204px;
  height: 204px;
  border: 1px dashed var(--app-border);
  border-radius: 12px;
  font-size: 12.5px;
  color: var(--app-text-muted);
}

.profile-qrcode-tip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  margin: 0;
  font-size: 13px;
  font-weight: 620;
  color: var(--app-text);
}

.profile-qrcode-subtip {
  margin: 4px 0 0;
  font-size: 12px;
  color: var(--app-text-muted);
}

.profile-success-icon {
  color: #10b981;
}

.profile-topup-success h4 {
  margin: 0;
  font-size: 17px;
}

.profile-success-amount {
  margin: 0;
  font-size: 22px;
  font-weight: 760;
  color: #10b981;
}

.profile-success-bal {
  margin: 0;
  font-size: 13px;
  color: var(--app-text-secondary);
}

.is-spinning {
  animation: profile-spin 0.9s linear infinite;
}

@keyframes profile-spin {
  to {
    transform: rotate(360deg);
  }
}

@media (max-width: 680px) {
  .profile-hero__body {
    grid-template-columns: 1fr;
    justify-items: start;
    gap: 14px;
    padding: 22px 20px;
  }

  .profile-info-grid {
    grid-template-columns: 1fr;
    gap: 14px;
  }

  .profile-info-item:nth-last-child(2) {
    padding-bottom: 14px;
    border-bottom: 1px solid color-mix(in srgb, var(--app-border) 65%, transparent);
  }

  .profile-card {
    padding: 18px 18px;
  }

  .profile-setting-row {
    flex-direction: column;
    align-items: flex-start;
  }
}
</style>
