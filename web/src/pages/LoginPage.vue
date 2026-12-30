<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { ArrowRight, Clapperboard, CirclePlay, Eye, EyeOff, QrCode, ScanLine, UsersRound } from 'lucide-vue-next'
import { useRoute, useRouter } from 'vue-router'
import QilingLogin from '@/features/auth/QilingLogin.vue'
import { useAuthStore } from '@/features/auth/authStore'
import { useTurnstile } from '@/features/auth/useTurnstile'
import { refreshPublicSiteSettings, siteSettings } from '@/features/system/siteSettingsStore'
import { tr } from '@/i18n'
import { api, API_BASE, ApiRequestError, setAuthToken } from '@/api'
import AppButton from '@/components/AppButton.vue'
import type { LoginResult } from '@/types'

const BACKGROUND_VIDEO = 'https://sscm-media.oss-cn-guangzhou.aliyuncs.com/static/bg.mp4'
const auth = useAuthStore()
const router = useRouter()
const route = useRoute()
const errorMessage = ref('')
const successMessage = ref('')
const motion = ref<MediaQueryList>()
const motionAllowed = ref(false)
const videoFailed = ref(false)
const agreed = ref(false)
const showAgreementModal = ref(false)
let pendingAgreedAction: (() => void | Promise<void>) | null = null

const email = ref('')
const emailCode = ref('')
const honeypotWebsite = ref('')
const sendingCode = ref(false)
const codeCountdown = ref(0)
let countdownTimer: ReturnType<typeof setInterval> | null = null
const password = ref('')
const confirmPassword = ref('')
const showPassword = ref(false)
const showConfirmPassword = ref(false)
const submitting = ref(false)
const lastRejectedLogin = ref<{ email: string; password: string } | null>(null)
const throttleCountdown = ref(0)
let throttleTimer: ReturnType<typeof setInterval> | null = null

function clearThrottleCountdown() {
  throttleCountdown.value = 0
  if (throttleTimer) {
    clearInterval(throttleTimer)
    throttleTimer = null
  }
}

function startThrottleCountdown(seconds: number) {
  const safeSeconds = Math.max(1, Math.min(3600, Math.ceil(seconds)))
  clearThrottleCountdown()
  throttleCountdown.value = safeSeconds
  throttleTimer = setInterval(() => {
    throttleCountdown.value = Math.max(0, throttleCountdown.value - 1)
    if (throttleCountdown.value <= 0 && throttleTimer) {
      clearInterval(throttleTimer)
      throttleTimer = null
    }
  }, 1000)
}

// 找回密码状态
const isResetMode = ref(false)
const resetEmail = ref('')
const resetCode = ref('')
const resetNewPassword = ref('')
const showResetPassword = ref(false)
const sendingResetCode = ref(false)
const resetCountdown = ref(0)
let resetCountdownTimer: ReturnType<typeof setInterval> | null = null

const effectiveRegistrationEnabled = computed(() =>
  siteSettings.loaded ? Boolean(siteSettings.data?.registration_enabled) : auth.registrationEnabled,
)
const effectiveEmailVerifyEnabled = computed(() =>
  siteSettings.loaded ? Boolean(siteSettings.data?.email_verify_enabled) : auth.emailVerifyEnabled,
)
const effectivePasswordResetEnabled = computed(() =>
  auth.provider === 'password' && (
    siteSettings.loaded ? Boolean(siteSettings.data?.password_reset_enabled) : auth.passwordResetEnabled
  ),
)
const effectiveTurnstileSiteKey = computed(() =>
  (siteSettings.data?.turnstile_site_key || '').trim(),
)
const effectiveTurnstileEnabled = computed(() =>
  Boolean(siteSettings.data?.turnstile_enabled && effectiveTurnstileSiteKey.value),
)
const turnstileContainer = ref<HTMLElement | null>(null)
const { turnstileToken, turnstileError, resetTurnstileWidget } = useTurnstile({
  container: turnstileContainer,
  siteKey: effectiveTurnstileSiteKey,
  theme: 'dark',
  action: 'signup',
  onVerified: () => {
    if (errorMessage.value === tr('请先完成 Cloudflare 人机安全验证')) {
      errorMessage.value = ''
    }
  },
})
const passwordMismatch = computed(() =>
  isRegistration.value && Boolean(confirmPassword.value) && confirmPassword.value !== password.value,
)
const effectiveLegalReady = computed(() =>
  (siteSettings.loaded && siteSettings.data?.login_agreement_enabled) ? true : auth.legalReady,
)
const effectiveAgreementMode = computed(() =>
  siteSettings.loaded
    ? (siteSettings.data?.login_agreement_mode || 'checkbox')
    : (auth.loginAgreementMode || 'checkbox'),
)
const isModalAgreement = computed(() => effectiveLegalReady.value && effectiveAgreementMode.value === 'modal')
const effectiveAgreements = computed(() => {
  if (siteSettings.loaded && siteSettings.data?.login_agreement_enabled && siteSettings.data.login_agreements?.length) {
    return siteSettings.data.login_agreements
  }
  return auth.loginAgreements || []
})
const effectiveOAuthProviders = computed(() =>
  (siteSettings.loaded && siteSettings.data?.oauth_providers) ? siteSettings.data.oauth_providers : (auth.oauthProviders || {}),
)

const canRegister = computed(() => auth.provider === 'password' && effectiveRegistrationEnabled.value)
const isRegistration = computed(() => !isResetMode.value && canRegister.value && route.path === '/register')
const brandLogoUrl = computed(() => siteSettings.data?.site_logo?.trim() || '/studio-logo.webp')
const brandTitleText = computed(() => siteSettings.data?.site_name?.trim() || tr('猫影短剧'))
const brandWordmarkText = computed(() => (siteSettings.data?.site_subtitle?.trim() || 'NOVELVIDS').toUpperCase())
const contactInfoText = computed(() => siteSettings.data?.contact_info?.trim() || '')
const icpBeianText = computed(() => siteSettings.data?.icp_beian?.trim() || '')
const enabledOAuthList = computed(() => {
  const p = effectiveOAuthProviders.value || {}
  const list: Array<{ key: 'wechat' | 'linuxdo' | 'github' | 'google'; label: string }> = []
  if (p.wechat) list.push({ key: 'wechat', label: tr('微信登录') })
  if (p.linuxdo) list.push({ key: 'linuxdo', label: 'LinuxDo' })
  if (p.github) list.push({ key: 'github', label: 'GitHub' })
  if (p.google) list.push({ key: 'google', label: 'Google' })
  return list
})

const cardHeading = computed(() => {
  if (auth.provider !== 'password') return tr('微信扫码登录')
  if (isResetMode.value) return tr('找回账号密码')
  return tr(isRegistration.value ? '创建账号' : '账号登录')
})

const cardSubheading = computed(() => {
  if (auth.provider !== 'password') return tr('使用器灵账号进入猫影')
  if (isResetMode.value) return tr('通过绑定邮箱验证身份并设置新密码。')
  return tr(isRegistration.value ? '让你的第一个故事，从这里开始。' : '登录后继续创作')
})

const primarySubmitLabel = computed(() => {
  if (throttleCountdown.value > 0) {
    return tr('请稍候 ({p0}s)', { p0: throttleCountdown.value })
  }
  return tr(isRegistration.value ? '创建账号，开始创作' : '登录')
})

function requestModalAgreement(nextAction: () => void | Promise<void>) {
  pendingAgreedAction = nextAction
  showAgreementModal.value = true
}

function declineModalAgreement() {
  showAgreementModal.value = false
  pendingAgreedAction = null
}

function acceptModalAgreement() {
  agreed.value = true
  showAgreementModal.value = false
  const action = pendingAgreedAction
  pendingAgreedAction = null
  if (action) void action()
}

async function sendVerifyCode() {
  if (!email.value.trim() || sendingCode.value || codeCountdown.value > 0) return
  sendingCode.value = true
  errorMessage.value = ''
  successMessage.value = ''
  try {
    await api.sendRegistrationEmailCode(email.value.trim())
    codeCountdown.value = 60
    if (countdownTimer) clearInterval(countdownTimer)
    countdownTimer = setInterval(() => {
      codeCountdown.value = Math.max(0, codeCountdown.value - 1)
      if (codeCountdown.value <= 0 && countdownTimer) {
        clearInterval(countdownTimer)
        countdownTimer = null
      }
    }, 1000)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : tr('验证码发送失败，请稍后重试')
  } finally {
    sendingCode.value = false
  }
}

async function sendResetVerifyCode() {
  if (!resetEmail.value.trim() || sendingResetCode.value || resetCountdown.value > 0) return
  sendingResetCode.value = true
  errorMessage.value = ''
  successMessage.value = ''
  try {
    await api.sendPasswordResetEmailCode(resetEmail.value.trim())
    resetCountdown.value = 60
    if (resetCountdownTimer) clearInterval(resetCountdownTimer)
    resetCountdownTimer = setInterval(() => {
      resetCountdown.value = Math.max(0, resetCountdown.value - 1)
      if (resetCountdown.value <= 0 && resetCountdownTimer) {
        clearInterval(resetCountdownTimer)
        resetCountdownTimer = null
      }
    }, 1000)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : tr('验证码发送失败，请稍后重试')
  } finally {
    sendingResetCode.value = false
  }
}

async function submitPasswordReset() {
  if (!resetEmail.value.trim() || !resetCode.value.trim() || resetNewPassword.value.length < 8 || submitting.value || throttleCountdown.value > 0) return
  submitting.value = true
  errorMessage.value = ''
  successMessage.value = ''
  try {
    await auth.resetPassword({
      email: resetEmail.value.trim(),
      email_code: resetCode.value.trim(),
      new_password: resetNewPassword.value,
    })
    lastRejectedLogin.value = null
    clearThrottleCountdown()
    await router.replace(destination())
  } catch (error) {
    if (error instanceof ApiRequestError && (error.code === 429 || error.httpStatus === 429)) {
      startThrottleCountdown(error.retryAfterSeconds ?? 30)
    }
    errorMessage.value = error instanceof Error ? error.message : tr('密码重置失败，请检查验证码后重试')
  } finally {
    submitting.value = false
  }
}

function enterResetMode() {
  if (submitting.value) return
  errorMessage.value = ''
  successMessage.value = ''
  lastRejectedLogin.value = null
  clearThrottleCountdown()
  if (!resetEmail.value.trim() && email.value.trim().includes('@')) {
    resetEmail.value = email.value.trim()
  }
  isResetMode.value = true
}

function exitResetMode() {
  if (submitting.value) return
  errorMessage.value = ''
  clearThrottleCountdown()
  isResetMode.value = false
}

function startThirdPartyOAuth(provider: 'wechat' | 'linuxdo' | 'github' | 'google') {
  if (effectiveLegalReady.value && !agreed.value) {
    if (isModalAgreement.value) {
      requestModalAgreement(() => startThirdPartyOAuth(provider))
      return
    }
    errorMessage.value = tr('请先阅读并勾选同意服务协议与隐私政策')
    return
  }
  const redir = encodeURIComponent(destination())
  window.location.assign(`${API_BASE}/auth/oauth/${provider}/start?redirect=${redir}`)
}

async function executePasswordAuth() {
  submitting.value = true
  errorMessage.value = ''
  successMessage.value = ''
  try {
    if (isRegistration.value) {
      await auth.register({
        email: email.value.trim(),
        password: password.value,
        ...(effectiveEmailVerifyEnabled.value ? { email_code: emailCode.value.trim() } : {}),
        ...(honeypotWebsite.value ? { website: honeypotWebsite.value } : {}),
        ...(effectiveTurnstileEnabled.value && turnstileToken.value ? { turnstile_token: turnstileToken.value } : {}),
      })
    } else {
      await auth.login(email.value.trim(), password.value)
    }
    lastRejectedLogin.value = null
    clearThrottleCountdown()
    await router.replace(destination())
  } catch (error) {
    if (isRegistration.value && effectiveTurnstileEnabled.value) {
      resetTurnstileWidget()
    }
    if (error instanceof ApiRequestError && (error.code === 429 || error.httpStatus === 429)) {
      startThrottleCountdown(error.retryAfterSeconds ?? 30)
    } else if (
      !isRegistration.value &&
      ((error instanceof ApiRequestError && error.code === 401) ||
        (error instanceof Error && error.message.includes('用户名或密码错误')))
    ) {
      lastRejectedLogin.value = { email: email.value.trim(), password: password.value }
    }
    errorMessage.value = error instanceof Error ? error.message : tr(isRegistration.value ? '注册失败，请重试' : '登录失败，请重试')
  } finally {
    submitting.value = false
  }
}

async function submitPassword() {
  if (!email.value.trim() || !password.value || submitting.value || throttleCountdown.value > 0) return
  if (
    !isRegistration.value &&
    lastRejectedLogin.value &&
    lastRejectedLogin.value.email === email.value.trim() &&
    lastRejectedLogin.value.password === password.value
  ) {
    errorMessage.value = canRegister.value
      ? tr('用户名或密码错误，请修改后重试；如未注册请先创建账号')
      : tr('用户名或密码错误，请修改后重试')
    return
  }
  if (isRegistration.value && password.value.length < 8) return
  if (isRegistration.value && confirmPassword.value !== password.value) {
    errorMessage.value = tr('两次输入的密码不一致')
    return
  }
  if (isRegistration.value && effectiveEmailVerifyEnabled.value && !emailCode.value.trim()) return
  if (isRegistration.value && effectiveTurnstileEnabled.value && !turnstileToken.value) {
    errorMessage.value = tr('请先完成 Cloudflare 人机安全验证')
    return
  }
  if (effectiveLegalReady.value && !agreed.value) {
    if (isModalAgreement.value) {
      requestModalAgreement(executePasswordAuth)
    }
    return
  }
  await executePasswordAuth()
}

function switchMode(mode: 'login' | 'register') {
  if (submitting.value) return
  isResetMode.value = false
  errorMessage.value = ''
  successMessage.value = ''
  confirmPassword.value = ''
  honeypotWebsite.value = ''
  lastRejectedLogin.value = null
  clearThrottleCountdown()
  void router.replace({ path: mode === 'register' ? '/register' : '/login', query: route.query })
}

watch(isRegistration, () => {
  password.value = ''
  showPassword.value = false
  errorMessage.value = ''
  successMessage.value = ''
  lastRejectedLogin.value = null
  clearThrottleCountdown()
})

function syncMotionPreference() {
  motionAllowed.value = !motion.value?.matches
}

onMounted(async () => {
  const oauthToken = typeof route.query.oauth_token === 'string' ? route.query.oauth_token.trim() : ''
  if (oauthToken) {
    try {
      setAuthToken(oauthToken)
      auth.token = oauthToken
      await auth.refreshMe()
      await router.replace(destination())
      return
    } catch {
      errorMessage.value = tr('第三方登录会话核验失败，请重新登录')
    }
  }
  if (route.query.mode === 'reset') {
    isResetMode.value = true
    if (typeof route.query.email === 'string') resetEmail.value = route.query.email.trim()
    if (typeof route.query.code === 'string') resetCode.value = route.query.code.trim()
  }
  if (auth.ready) {
    await Promise.all([
      refreshPublicSiteSettings(true),
      auth.refreshAuthStatus(),
    ])
  } else {
    void refreshPublicSiteSettings()
  }
  if (auth.isLoggedIn) void router.replace(destination())
  else if (route.path === '/register' && !canRegister.value) void router.replace({ path: '/login', query: route.query })
  motion.value = window.matchMedia?.('(prefers-reduced-motion: reduce)')
  syncMotionPreference()
  motion.value?.addEventListener('change', syncMotionPreference)
})
onUnmounted(() => {
  motion.value?.removeEventListener('change', syncMotionPreference)
  if (countdownTimer) clearInterval(countdownTimer)
  if (resetCountdownTimer) clearInterval(resetCountdownTimer)
  clearThrottleCountdown()
})

function destination() {
  const path = route.query.redirect
  return typeof path === 'string' && path.startsWith('/') && !path.startsWith('//') && !path.includes('\\') ? path : '/'
}

async function qilingAuthenticated(session: LoginResult) {
  errorMessage.value = ''
  try {
    await auth.acceptSession(session)
    await router.replace(destination())
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : tr('登录失败，请重试')
  }
}
</script>

<template>
  <main class="cinematic-login" :class="{ 'has-password-auth': auth.provider === 'password' }">
    <div class="cinematic-login__background" aria-hidden="true">
      <video
        v-if="motionAllowed && !videoFailed"
        :src="BACKGROUND_VIDEO"
        autoplay muted loop playsinline preload="metadata"
        @error="videoFailed = true"
      />
    </div>

    <div class="cinematic-login__layout">
      <div class="cinematic-login__statement">
        <h1 class="cinematic-login__brand">
          <img :src="brandLogoUrl" alt="" width="72" height="72" />
          <span class="cinematic-login__brand-name">
            <span class="cinematic-login__brand-title">{{ brandTitleText }}</span>
            <span class="cinematic-login__wordmark" role="img" :aria-label="brandWordmarkText">
              <span v-for="(letter, index) in brandWordmarkText" :key="index" aria-hidden="true">{{ letter }}</span>
            </span>
          </span>
        </h1>
        <svg class="cinematic-login__arc" viewBox="0 0 410 11" preserveAspectRatio="none" aria-hidden="true">
          <defs>
            <linearGradient id="login-title-light">
              <stop stop-color="#b4a5f8" stop-opacity="0" />
              <stop offset=".36" stop-color="#c5b9ff" stop-opacity=".82" />
              <stop offset=".68" stop-color="#c0aeff" />
              <stop offset="1" stop-color="#b4a5f8" stop-opacity="0" />
            </linearGradient>
          </defs>
          <path fill="url(#login-title-light)" d="M0 9 C100 -5 260 12 410 5 C265 18 120 0 0 10Z" />
        </svg>
        <p class="cinematic-login__lead">{{ tr('开源 AI 漫剧与短剧创作工作台。') }}</p>
        <p class="cinematic-login__description">
          {{ tr('从故事、角色资产、分镜设计，到 AI 图片、视频生成与成片，把整个创作过程放进一个') }}<strong>{{ tr('可编辑、可追踪、能反复打磨的项目') }}</strong>。
        </p>
        <ul class="cinematic-login__stages">
          <li><Clapperboard aria-hidden="true" /><span>{{ tr('剧本与分镜') }}</span></li>
          <li><UsersRound aria-hidden="true" /><span>{{ tr('角色资产') }}</span></li>
          <li><CirclePlay aria-hidden="true" /><span>{{ tr('生成与成片') }}</span></li>
          <li><ScanLine aria-hidden="true" /><span>{{ tr('视频复刻') }}</span></li>
        </ul>
      </div>

      <section class="cinematic-login__glass" :class="{ 'is-password': auth.provider === 'password' }" aria-labelledby="login-title">
        <div v-if="canRegister && !isResetMode" class="cinematic-login__switch" role="group" :aria-label="tr('登录与注册')" :class="{ 'is-register': isRegistration }">
          <span aria-hidden="true" />
          <button type="button" data-mode="login" :aria-pressed="!isRegistration" :disabled="submitting" @click="switchMode('login')">{{ tr('登录') }}</button>
          <button type="button" data-mode="register" :aria-pressed="isRegistration" :disabled="submitting" @click="switchMode('register')">{{ tr('注册') }}</button>
        </div>
        <h2 id="login-title">{{ cardHeading }}</h2>
        <p>{{ cardSubheading }}</p>
        <p v-if="successMessage" class="cinematic-login__success" role="status">{{ successMessage }}</p>
        <div v-if="auth.provider === 'password'" class="cinematic-login__form-body">
          <Transition name="auth-form" mode="out-in">
            <form v-if="isResetMode" key="reset" class="cinematic-login__password" :aria-label="tr('找回账号密码')" :aria-busy="submitting" @submit.prevent="submitPasswordReset">
              <label for="reset-email">{{ tr('邮箱') }}
                <input id="reset-email" v-model="resetEmail" name="reset-email" type="email" autocomplete="email" maxlength="160" :placeholder="tr('输入你的邮箱')" required :disabled="submitting" />
              </label>
              <div class="cinematic-login__email-code">
                <label for="reset-email-code">{{ tr('邮箱验证码') }}</label>
                <div class="cinematic-login__email-code-row">
                  <input id="reset-email-code" v-model="resetCode" name="reset-code" type="text" inputmode="numeric" maxlength="12" :placeholder="tr('6 位验证码')" required :disabled="submitting" />
                  <button type="button" class="cinematic-login__code-btn" :disabled="!resetEmail.trim() || sendingResetCode || resetCountdown > 0 || submitting" @click="sendResetVerifyCode">
                    {{ resetCountdown > 0 ? `${resetCountdown}s` : tr(sendingResetCode ? '发送中…' : '获取验证码') }}
                  </button>
                </div>
              </div>
              <div class="cinematic-login__password-field">
                <label for="reset-new-password">{{ tr('新密码') }}</label>
                <div class="cinematic-login__password-input">
                  <input id="reset-new-password" v-model="resetNewPassword" name="new-password" :type="showResetPassword ? 'text' : 'password'" autocomplete="new-password" minlength="8" maxlength="200" :placeholder="tr('设置至少 8 位新密码')" required :disabled="submitting" />
                  <button type="button" :aria-label="tr(showResetPassword ? '隐藏密码' : '显示密码')" aria-controls="reset-new-password" :disabled="submitting" @click="showResetPassword = !showResetPassword"><component :is="showResetPassword ? EyeOff : Eye" :size="18" aria-hidden="true" /></button>
                </div>
              </div>
              <AppButton type="submit" variant="primary" size="lg" :loading="submitting" :disabled="throttleCountdown > 0 || !resetEmail.trim() || !resetCode.trim() || resetNewPassword.length < 8">{{ throttleCountdown > 0 ? tr('请稍候 ({p0}s)', { p0: throttleCountdown }) : tr('重置密码并进入') }}<ArrowRight v-if="!submitting && throttleCountdown <= 0" :size="17" aria-hidden="true" /></AppButton>
              <button type="button" class="cinematic-login__back-btn" :disabled="submitting" @click="exitResetMode">{{ tr('返回账号登录') }}</button>
            </form>
            <form v-else :key="isRegistration ? 'register' : 'login'" class="cinematic-login__password" :aria-label="tr(isRegistration ? '注册账号' : '账号登录')" :aria-busy="submitting" @submit.prevent="submitPassword">
              <label for="auth-email">{{ tr('邮箱') }}
                <input
                  id="auth-email"
                  v-model="email"
                  :name="isRegistration ? 'email' : 'username'"
                  :type="isRegistration ? 'email' : 'text'"
                  inputmode="email"
                  :autocomplete="isRegistration ? 'email' : 'username'"
                  autocapitalize="none"
                  autocorrect="off"
                  :spellcheck="false"
                  maxlength="160"
                  :placeholder="tr('输入你的邮箱')"
                  required
                  :disabled="submitting"
                />
              </label>
              <div v-if="isRegistration && effectiveEmailVerifyEnabled" class="cinematic-login__email-code">
                <label for="auth-email-code">{{ tr('邮箱验证码') }}</label>
                <div class="cinematic-login__email-code-row">
                  <input id="auth-email-code" v-model="emailCode" name="email-code" type="text" inputmode="numeric" maxlength="12" :placeholder="tr('6 位验证码')" required :disabled="submitting" />
                  <button type="button" class="cinematic-login__code-btn" :disabled="!email.trim() || sendingCode || codeCountdown > 0 || submitting" @click="sendVerifyCode">
                    {{ codeCountdown > 0 ? `${codeCountdown}s` : tr(sendingCode ? '发送中…' : '获取验证码') }}
                  </button>
                </div>
              </div>
              <div class="cinematic-login__password-field">
                <div class="cinematic-login__password-label-row">
                  <label for="auth-password">{{ tr('密码') }}</label>
                  <button v-if="!isRegistration && effectivePasswordResetEnabled" type="button" class="cinematic-login__forgot-btn" data-action="forgot-password" :disabled="submitting" @click="enterResetMode">{{ tr('忘记密码？') }}</button>
                </div>
                <div class="cinematic-login__password-input">
                  <input id="auth-password" v-model="password" :name="isRegistration ? 'new-password' : 'password'" :type="showPassword ? 'text' : 'password'" :autocomplete="isRegistration ? 'new-password' : 'current-password'" :minlength="isRegistration ? 8 : undefined" maxlength="200" :placeholder="tr(isRegistration ? '设置至少 8 位密码' : '输入你的密码')" :aria-describedby="isRegistration ? 'auth-password-hint' : undefined" required :disabled="submitting" />
                  <button type="button" :aria-label="tr(showPassword ? '隐藏密码' : '显示密码')" aria-controls="auth-password" :disabled="submitting" @click="showPassword = !showPassword"><component :is="showPassword ? EyeOff : Eye" :size="18" aria-hidden="true" /></button>
                </div>
                <small v-if="isRegistration" id="auth-password-hint">{{ tr('至少 8 位，建议组合使用字母、数字和符号。') }}</small>
              </div>
              <div v-if="isRegistration" class="cinematic-login__password-field">
                <div class="cinematic-login__password-label-row">
                  <label for="auth-confirm-password">{{ tr('确认密码') }}</label>
                </div>
                <div class="cinematic-login__password-input">
                  <input
                    id="auth-confirm-password"
                    v-model="confirmPassword"
                    name="confirm-password"
                    :type="showConfirmPassword ? 'text' : 'password'"
                    autocomplete="new-password"
                    minlength="8"
                    maxlength="200"
                    :placeholder="tr('请再次输入密码')"
                    required
                    :disabled="submitting"
                  />
                  <button type="button" :aria-label="tr(showConfirmPassword ? '隐藏密码' : '显示密码')" aria-controls="auth-confirm-password" :disabled="submitting" @click="showConfirmPassword = !showConfirmPassword"><component :is="showConfirmPassword ? EyeOff : Eye" :size="18" aria-hidden="true" /></button>
                </div>
                <small v-if="passwordMismatch" class="cinematic-login__field-error">{{ tr('两次输入的密码不一致') }}</small>
              </div>
              <div v-if="isRegistration && effectiveTurnstileEnabled" class="cinematic-login__turnstile">
                <div ref="turnstileContainer" class="cinematic-login__turnstile-box" />
                <small v-if="turnstileError" class="cinematic-login__field-error">{{ turnstileError }}</small>
              </div>
              <AppButton type="submit" variant="primary" size="lg" :loading="submitting" :disabled="throttleCountdown > 0 || !email.trim() || !password || (isRegistration && (!confirmPassword || confirmPassword !== password)) || (isRegistration && effectiveEmailVerifyEnabled && !emailCode.trim()) || (isRegistration && effectiveTurnstileEnabled && !turnstileToken) || (effectiveLegalReady && !isModalAgreement && !agreed)">{{ primarySubmitLabel }}<ArrowRight v-if="!submitting && throttleCountdown <= 0" :size="17" aria-hidden="true" /></AppButton>
              <p v-if="canRegister" class="cinematic-login__mode-hint">
                <template v-if="!isRegistration">
                  <span>{{ tr('还没有账号？') }}</span>
                  <button type="button" class="cinematic-login__mode-link" data-action="switch-to-register" :disabled="submitting" @click="switchMode('register')">{{ tr('立即注册') }}</button>
                </template>
                <template v-else>
                  <span>{{ tr('已有账号？') }}</span>
                  <button type="button" class="cinematic-login__mode-link" data-action="switch-to-login" :disabled="submitting" @click="switchMode('login')">{{ tr('去登录') }}</button>
                </template>
              </p>
              <div v-if="isRegistration" class="cinematic-login__hp" aria-hidden="true">
                <label for="auth-company-site">Website</label>
                <input
                  id="auth-company-site"
                  v-model="honeypotWebsite"
                  type="text"
                  name="website"
                  tabindex="-1"
                  readonly
                  autocomplete="new-password"
                  data-lpignore="true"
                  data-1p-ignore="true"
                  data-bwignore="true"
                />
              </div>
            </form>
          </Transition>
          <div v-if="enabledOAuthList.length && !isResetMode" class="cinematic-login__oauth">
            <div class="cinematic-login__oauth-divider"><span>{{ tr('快捷登录') }}</span></div>
            <div class="cinematic-login__oauth-grid">
              <button
                v-for="item in enabledOAuthList"
                :key="item.key"
                type="button"
                class="cinematic-login__oauth-btn"
                :disabled="submitting"
                @click="startThirdPartyOAuth(item.key)"
              >
                {{ item.label }}
              </button>
            </div>
          </div>
        </div>
        <template v-else-if="auth.qilingEnabled && !auth.isLoggedIn">
          <div class="cinematic-login__scan">
            <QilingLogin v-if="agreed && effectiveLegalReady" auto-start @authenticated="qilingAuthenticated" />
            <div v-else class="cinematic-login__placeholder">
              <QrCode :size="42" :stroke-width="1.35" aria-hidden="true" />
              <button v-if="isModalAgreement" type="button" class="cinematic-login__modal-trigger" @click="requestModalAgreement(() => {})">{{ tr('阅读并同意服务协议') }}</button>
              <span v-else>{{ tr('同意协议后显示二维码') }}</span>
            </div>
          </div>
        </template>
        <p v-else-if="auth.provider === 'qiling' && !auth.qilingEnabled" role="alert">{{ tr('器灵登录暂不可用，请稍后再试') }}</p>
        <div v-if="effectiveLegalReady" class="cinematic-login__legal">
          <span v-if="isModalAgreement">{{ tr('登录或注册即代表您已阅读并同意') }}</span>
          <label v-else><input v-model="agreed" type="checkbox" /> {{ tr('我已阅读并同意') }}</label>
          <template v-if="effectiveAgreements.length">
            <template v-for="(doc, idx) in effectiveAgreements" :key="doc.id">
              <span v-if="idx > 0">{{ tr('、') }}</span>
              <a :href="API_BASE + '/auth/legal/' + encodeURIComponent(doc.id)" target="_blank" rel="noopener noreferrer">{{ doc.title }}</a>
            </template>
          </template>
          <template v-else>
            <a :href="API_BASE + '/auth/legal/terms'" target="_blank" rel="noopener noreferrer">{{ tr('用户协议') }}</a>
            <span>{{ tr('和') }}</span>
            <a :href="API_BASE + '/auth/legal/privacy'" target="_blank" rel="noopener noreferrer">{{ tr('隐私政策') }}</a>
          </template>
        </div>
        <p v-else-if="auth.provider === 'qiling'" role="alert">{{ tr('运营者尚未完善协议配置') }}</p>
        <p v-if="errorMessage" role="alert">{{ errorMessage }}</p>
        <p v-if="contactInfoText" class="cinematic-login__contact">{{ contactInfoText }}</p>
        <p v-if="icpBeianText" class="cinematic-login__beian">
          <a href="https://beian.miit.gov.cn/" target="_blank" rel="noopener noreferrer">{{ icpBeianText }}</a>
        </p>
      </section>
    </div>

    <div v-if="showAgreementModal" class="cinematic-login__modal-backdrop" role="dialog" aria-modal="true" :aria-label="tr('服务协议与隐私条款确认')" @click.self="declineModalAgreement">
      <div class="cinematic-login__modal">
        <h3>{{ tr('服务协议与隐私条款确认') }}</h3>
        <p>{{ tr('继续登录或注册前，请先阅读并同意以下平台服务条款：') }}</p>
        <div class="cinematic-login__modal-links">
          <template v-if="effectiveAgreements.length">
            <a
              v-for="doc in effectiveAgreements"
              :key="doc.id"
              :href="API_BASE + '/auth/legal/' + encodeURIComponent(doc.id)"
              target="_blank"
              rel="noopener noreferrer"
            >
              《{{ doc.title }}》
            </a>
          </template>
          <template v-else>
            <a :href="API_BASE + '/auth/legal/terms'" target="_blank" rel="noopener noreferrer">《{{ tr('用户协议') }}》</a>
            <a :href="API_BASE + '/auth/legal/privacy'" target="_blank" rel="noopener noreferrer">《{{ tr('隐私政策') }}》</a>
          </template>
        </div>
        <div class="cinematic-login__modal-actions">
          <button type="button" class="cinematic-login__modal-btn" @click="declineModalAgreement">{{ tr('暂不同意') }}</button>
          <button type="button" class="cinematic-login__modal-btn is-primary" data-action="accept-agreement" @click="acceptModalAgreement">{{ tr('同意并继续') }}</button>
        </div>
      </div>
    </div>
  </main>
</template>

<style scoped>
.cinematic-login {
  position: relative;
  display: grid;
  align-content: center;
  min-height: 100dvh;
  isolation: isolate;
  overflow: hidden;
  color: #f8fafc;
  background: #090f1d;
}
.cinematic-login__background { position: absolute; z-index: -1; inset: 0; background: #090f1d url('/login-background.webp') center / cover; }
.cinematic-login__background video { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: cover; }
.cinematic-login__background::after {
  position: absolute;
  inset: 0;
  content: '';
  background: linear-gradient(90deg, rgb(12 19 28 / 88%), rgb(18 26 36 / 58%) 28%, rgb(16 26 13 / 25%) 48%, transparent 62%, rgb(21 23 16 / 20%)),
    linear-gradient(0deg, rgb(5 10 23 / 45%), transparent 55%);
}
.cinematic-login__layout {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(280px, 302px);
  gap: clamp(36px, 7vw, 112px);
  align-items: center;
  width: 100%;
  padding: 104px 6.6vw 90px 5vw;
}
.cinematic-login__statement { max-width: 630px; text-shadow: 0 2px 20px #080d1a; }
.cinematic-login__brand {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr);
  align-items: center;
  gap: clamp(12px, 1.3vw, 20px);
  margin: 0;
  color: #fffaf4;
  font-size: clamp(28px, 3.2vw, 48px);
  font-weight: 750;
  line-height: 1.08;
  letter-spacing: -.035em;
  text-shadow: 0 2px 0 #24203660, 0 4px 18px #080c18d9, 0 0 30px #d8ccff32;
}
.cinematic-login__brand img {
  display: block;
  width: clamp(52px, 5.3vw, 76px);
  height: auto;
  aspect-ratio: 1;
  border-radius: clamp(12px, 1.15vw, 17px);
  background: #f5f1fb;
  object-fit: contain;
}
.cinematic-login__brand-name { display: inline-grid; grid-template-columns: minmax(0, 1fr); justify-self: start; min-width: 0; }
.cinematic-login__brand-title { white-space: nowrap; letter-spacing: 0; }
.cinematic-login__wordmark {
  display: flex;
  justify-content: space-between;
  gap: 2px;
  margin-top: 8px;
  color: #e0d9f6;
  font-size: clamp(12px, 1.15vw, 16px);
  font-weight: 560;
  letter-spacing: 0;
}
.cinematic-login__arc { display: block; width: min(90%, 410px); height: 11px; margin-top: 10px; filter: drop-shadow(0 0 8px #a697e78c); }
.cinematic-login__lead { margin: 18px 0 0; color: #fff7e9; font-size: clamp(15px, 1.4vw, 20px); font-weight: 670; }
.cinematic-login__description { max-width: 460px; margin: 12px 0 0; color: #eee7dc; font-size: 16px; line-height: 1.7; }
.cinematic-login__description strong { color: #fff7e9; }
.cinematic-login__stages { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 14px; width: min(100%, 380px); padding: 0; margin: 25px 0 0; list-style: none; }
.cinematic-login__stages li { display: grid; justify-items: center; align-content: start; gap: 8px; text-align: center; font-size: 13px; }
.cinematic-login__stages svg { width: 25px; height: 25px; stroke-width: 1.55; color: #d4c8f7; filter: drop-shadow(0 0 9px #c6b2ff72); }
.cinematic-login__glass {
  --qiling-qr-size: 184px;
  --app-text-secondary: #f1ebe8;
  --app-accent: #e5d8ff;
  --app-danger: #ffd0d2;
  position: relative;
  isolation: isolate;
  display: grid;
  justify-items: center;
  align-content: center;
  min-height: 352px;
  padding: 24px 10px 18px;
  text-align: center;
  text-shadow: 0 2px 10px #10151d;
  border: 1px solid rgb(236 230 255 / 26%);
  border-radius: 22px;
  background: linear-gradient(145deg, rgb(238 233 255 / 12%), rgb(20 28 43 / 34%));
  box-shadow: inset 0 1px 0 rgb(255 255 255 / 9%), 0 8px 24px rgb(8 13 24 / 14%);
  -webkit-backdrop-filter: blur(18px) saturate(120%);
  backdrop-filter: blur(18px) saturate(120%);
}
.cinematic-login__glass h2 { margin: 0; font-size: 23px; font-weight: 640; }
.cinematic-login__glass > p { margin: 8px 0 18px; color: var(--app-text-secondary); font-size: 13px; }
.cinematic-login__glass > [role='alert'] { color: var(--app-danger); }
.cinematic-login__glass > .cinematic-login__success { margin: -8px 0 14px; padding: 8px 12px; border-radius: 9px; border: 1px solid rgb(52 211 153 / 38%); background: rgb(16 185 129 / 18%); color: #a7f3d0; font-size: 12.5px; }
.cinematic-login__password { display: grid; gap: 15px; width: 100%; text-align: left; }
.cinematic-login__password label { display: grid; gap: 7px; font-size: 13px; }
.cinematic-login__password input { min-width: 0; min-height: 42px; padding: 0 12px; border: 1px solid rgb(221 212 248 / 30%); border-radius: 9px; color: #fffaf4; background: rgb(18 25 36 / 45%); }
.cinematic-login__password input:focus-visible { outline: 2px solid #d5c5ff; outline-offset: 2px; }
.cinematic-login__password-label-row { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.cinematic-login__forgot-btn { padding: 0; border: 0; background: transparent; color: var(--app-accent); font: inherit; font-size: 12px; font-weight: 550; cursor: pointer; text-decoration: none; }
.cinematic-login__forgot-btn:hover:not(:disabled) { color: #fff; text-decoration: underline; text-underline-offset: 3px; }
.cinematic-login__back-btn { height: 38px; padding: 0 12px; border: 1px solid rgb(255 255 255 / 20%); border-radius: 10px; background: transparent; color: #e2e8f0; font: inherit; font-size: 13px; cursor: pointer; transition: background-color .15s ease; }
.cinematic-login__back-btn:hover:not(:disabled) { background: rgb(255 255 255 / 10%); }
.cinematic-login__scan { width: 100%; min-height: 248px; display: grid; justify-items: center; align-items: start; }
.cinematic-login__placeholder {
  width: var(--qiling-qr-size);
  aspect-ratio: 1;
  display: flex;
  flex-direction: column;
  gap: 12px;
  justify-content: center;
  align-items: center;
  border-radius: 8px;
  color: #ece4fa;
  background: rgb(210 201 232 / 14%);
  box-shadow: 0 2px 8px rgb(8 13 24 / 18%);
  -webkit-backdrop-filter: blur(8px);
  backdrop-filter: blur(8px);
  font-size: 13px;
}
.cinematic-login__modal-trigger { padding: 6px 12px; border: 1px solid rgb(229 216 255 / 35%); border-radius: 8px; background: rgb(98 81 207 / 65%); color: #fff; font: inherit; font-size: 12px; font-weight: 600; cursor: pointer; }
.cinematic-login__modal-trigger:hover { background: rgb(98 81 207 / 88%); }
.cinematic-login__glass :deep(.qiling-login) { justify-items: center; width: 100%; gap: 4px; font-size: 13px; }
.cinematic-login__glass :deep(.qiling-login__code) { margin-bottom: 5px; box-shadow: 0 2px 8px rgb(8 13 24 / 18%); }
.cinematic-login__glass :deep(.qiling-login__countdown) { color: #e5d8ff; }
.cinematic-login__glass :deep(.qiling-login > button) { color: white; background: rgb(210 201 232 / 21%); }
.cinematic-login__legal { display: flex; flex-wrap: wrap; justify-content: center; align-items: center; gap: 4px; margin-top: 12px; color: #f1ebe8; font-size: 12px; }
.cinematic-login__legal label { display: inline-flex; gap: 5px; align-items: center; min-height: 36px; cursor: pointer; }
.cinematic-login__legal input { accent-color: #cbbaff; width: 15px; height: 15px; margin: 0; }
.cinematic-login__legal a { display: inline-flex; align-items: center; min-height: 36px; color: var(--app-accent); text-decoration: underline; text-underline-offset: 3px; }
.cinematic-login__legal a:hover { color: #fff; }
.cinematic-login__legal :is(input, a):focus-visible,
.cinematic-login__glass :deep(.qiling-login a:focus-visible) { outline: 2px solid #d5c5ff; outline-offset: 3px; }

.has-password-auth {
  --login-panel: rgb(238 233 255 / 14%);
  --login-text: #fffaf4;
  --login-muted: #f5f0e8;
  --login-line: rgb(236 230 255 / 26%);
  --login-line-hover: rgb(236 230 255 / 55%);
  --login-field: rgb(18 25 36 / 45%);
  --login-field-hover: rgb(238 233 255 / 12%);
  --login-accent: #e5d8ff;
  --login-danger: #ffd0d2;
}
.has-password-auth .cinematic-login__layout { grid-template-columns: minmax(0, 1fr) minmax(340px, 420px); gap: clamp(36px, 7vw, 112px); }
.cinematic-login__glass.is-password {
  --app-text-secondary: var(--login-muted);
  --app-accent: var(--login-accent);
  --app-danger: var(--login-danger);
  min-height: 0;
  align-content: start;
  justify-items: stretch;
  padding: 32px;
  color: var(--login-text);
  background: linear-gradient(145deg, rgb(20 28 43 / 64%), rgb(20 28 43 / 74%));
  background: linear-gradient(145deg in oklab, rgb(20 28 43 / 64%), rgb(20 28 43 / 74%));
  text-align: left;
}
.is-password h2 { margin-block-start: 24px; font-size: 28px; font-weight: 680; letter-spacing: -.025em; }
.is-password > p { margin-block: 8px 26px; line-height: 1.6; }
.cinematic-login__switch { position: relative; display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); padding: 4px; border-radius: 11px; background: var(--login-field); }
.cinematic-login__switch > span { position: absolute; inset-block: 4px; inset-inline-start: 4px; inline-size: calc(50% - 4px); border-radius: 8px; background: var(--login-panel); box-shadow: 0 2px 7px rgb(18 15 34 / 8%); }
.cinematic-login__switch.is-register > span { transform: translateX(100%); }
.cinematic-login__switch button { position: relative; min-block-size: 38px; padding: 8px 12px; border: 0; border-radius: 8px; color: var(--login-muted); background: transparent; font: inherit; font-size: 14px; font-weight: 600; cursor: pointer; }
.cinematic-login__switch button[aria-pressed='true'] { color: var(--login-accent); }
.cinematic-login__switch button:hover:not(:disabled) { color: var(--login-accent); }
.cinematic-login__switch button:disabled { cursor: wait; opacity: .55; }
.cinematic-login__form-body { min-inline-size: 0; }
.is-password .cinematic-login__password { gap: 17px; }
.is-password .cinematic-login__password label { color: var(--login-text); font-size: 13px; font-weight: 550; }
.is-password .cinematic-login__password input { inline-size: 100%; min-block-size: 46px; padding-inline: 13px; border: 1px solid var(--login-line); border-radius: 10px; color: var(--login-text); background: var(--login-field); font: inherit; font-size: 14px; caret-color: var(--login-accent); }
.is-password .cinematic-login__password input:-webkit-autofill,
.is-password .cinematic-login__password input:-webkit-autofill:hover,
.is-password .cinematic-login__password input:-webkit-autofill:focus {
  -webkit-text-fill-color: var(--login-text);
  caret-color: var(--login-accent);
  box-shadow: 0 0 0 1000px rgb(18 25 36 / 92%) inset;
  transition: background-color 600000s ease-in-out 0s;
}
.is-password .cinematic-login__password input::placeholder { color: var(--login-muted); opacity: 1; font-size: 13px; font-weight: 400; }
.is-password .cinematic-login__password input:hover:not(:disabled) { border-color: var(--login-line-hover); }
.is-password .cinematic-login__password input:disabled { opacity: .65; }
.cinematic-login__password-field { display: grid; gap: 7px; }
.cinematic-login__password-input { position: relative; }
.is-password .cinematic-login__password-input input { padding-inline-end: 46px; }
.cinematic-login__password-input button { position: absolute; inset-inline-end: 4px; inset-block: 4px; display: grid; place-items: center; inline-size: 38px; padding: 0; border: 0; border-radius: 7px; color: var(--login-muted); background: transparent; cursor: pointer; }
.cinematic-login__password-input button:hover:not(:disabled) { color: var(--login-text); background: var(--login-field-hover); }
.cinematic-login__password-field small { color: var(--login-muted); font-size: 11px; line-height: 1.6; font-weight: 400; }
.is-password .cinematic-login__password :deep(.app-button--primary) { justify-content: space-between; min-block-size: 46px; margin-block-start: 4px; padding-inline: 17px; background: #6251cf; box-shadow: none; font-size: 14px; }
.is-password .cinematic-login__password :deep(.app-button--primary:hover:not(:disabled)) { background: #5342ba; }
.is-password .cinematic-login__legal { justify-content: start; margin-block-start: 14px; padding-block-start: 12px; border-block-start: 1px solid var(--login-line); color: var(--login-muted); line-height: 1.5; }
.is-password .cinematic-login__legal a { color: var(--login-accent); }
.is-password .cinematic-login__legal a:hover { color: var(--login-text); }
.is-password .cinematic-login__legal input { accent-color: var(--login-accent); }
.is-password :is(input, button, a):focus-visible { outline: 2px solid var(--login-accent); outline-offset: 3px; }
.is-password > [role='alert'] { margin-block: 14px 0; color: var(--login-danger); font-size: 13px; }
.is-password ::selection { color: var(--login-text); background: rgb(203 186 255 / 30%); }
@media (prefers-reduced-motion: no-preference) {
  .cinematic-login__switch > span { transition: transform .24s cubic-bezier(.22, 1, .36, 1); }
  .auth-form-enter-active, .auth-form-leave-active { transition: opacity .16s ease, transform .2s cubic-bezier(.22, 1, .36, 1); }
  .auth-form-enter-from { opacity: 0; transform: translateY(7px); }
  .auth-form-leave-to { opacity: 0; transform: translateY(-5px); }
}

@media (max-width: 740px) {
  .cinematic-login__layout { grid-template-columns: minmax(0, 400px); justify-content: center; gap: 18px; padding: 40px 22px 36px; }
  .cinematic-login__brand { font-size: clamp(27px, 6.6vw, 38px); }
  .cinematic-login__arc { width: min(90%, 235px); height: 8px; margin-top: 7px; }
  .cinematic-login__lead { margin-top: 10px; font-size: 14px; }
  .cinematic-login__description { margin-top: 7px; font-size: 13px; }
  .cinematic-login__stages { margin-top: 16px; gap: 8px; }
  .cinematic-login__stages li { gap: 5px; font-size: 12px; }
  .cinematic-login__stages svg { width: 20px; height: 20px; }
  .cinematic-login__glass { padding: 16px 8px 12px; }
  .has-password-auth .cinematic-login__layout { grid-template-columns: minmax(0, 420px); gap: 28px; padding-block: 30px; }
  .has-password-auth .cinematic-login__description, .has-password-auth .cinematic-login__stages, .has-password-auth .cinematic-login__arc { display: none; }
  .has-password-auth .cinematic-login__brand { font-size: 27px; }
  .has-password-auth .cinematic-login__brand img { inline-size: 44px; }
  .has-password-auth .cinematic-login__lead { font-size: 12px; }
  .cinematic-login__glass.is-password { padding: 24px; }
  .is-password .cinematic-login__password input { font-size: 16px; }
}
@media (pointer: coarse) { .cinematic-login__switch button, .cinematic-login__password-input button { min-block-size: 44px; } }
.cinematic-login__email-code { display: grid; gap: 6px; }
.cinematic-login__email-code-row { display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 8px; }
.cinematic-login__code-btn { padding: 0 12px; border: 1px solid rgb(255 255 255 / 22%); border-radius: 10px; background: rgb(255 255 255 / 12%); color: #fff; font-size: 12px; font-weight: 600; cursor: pointer; white-space: nowrap; transition: background-color .15s ease; }
.cinematic-login__code-btn:hover:not(:disabled) { background: rgb(255 255 255 / 20%); }
.cinematic-login__code-btn:disabled { opacity: .5; cursor: not-allowed; }
.cinematic-login__oauth { margin-top: 14px; display: grid; gap: 10px; }
.cinematic-login__oauth-divider { position: relative; display: flex; align-items: center; justify-content: center; }
.cinematic-login__oauth-divider::before { content: ""; position: absolute; inset-inline: 0; height: 1px; background: rgb(255 255 255 / 16%); }
.cinematic-login__oauth-divider span { position: relative; padding: 0 10px; font-size: 11px; color: rgb(226 232 240 / 75%); }
.cinematic-login__oauth-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(96px, 1fr)); gap: 8px; }
.cinematic-login__oauth-btn { height: 36px; padding: 0 10px; border: 1px solid rgb(255 255 255 / 20%); border-radius: 9px; background: rgb(255 255 255 / 9%); color: #f8fafc; font-size: 12px; font-weight: 600; cursor: pointer; transition: background-color .15s ease, border-color .15s ease; }
.cinematic-login__oauth-btn:hover:not(:disabled) { background: rgb(255 255 255 / 18%); border-color: rgb(255 255 255 / 35%); }
.cinematic-login__contact { margin: 10px 0 0; text-align: center; font-size: 11.5px; color: rgb(226 232 240 / 72%); }
.cinematic-login__hp { position: absolute; left: -9999px; width: 1px; height: 1px; overflow: hidden; opacity: 0; pointer-events: none; }
.cinematic-login__turnstile { display: grid; gap: 6px; }
.cinematic-login__turnstile-box { min-height: 65px; display: flex; justify-content: center; }
.cinematic-login__field-error { color: #fca5a5; font-size: 12px; line-height: 1.4; }
.cinematic-login__mode-hint { margin: -3px 0 0; display: flex; align-items: center; justify-content: center; gap: 4px; font-size: 12.5px; color: var(--login-muted); }
.cinematic-login__mode-link { padding: 2px 4px; border: 0; border-radius: 6px; background: transparent; color: var(--login-accent); font: inherit; font-weight: 600; cursor: pointer; }
.cinematic-login__mode-link:hover:not(:disabled) { color: var(--login-text); text-decoration: underline; text-underline-offset: 3px; }
.cinematic-login__mode-link:disabled { opacity: .55; cursor: not-allowed; }
.cinematic-login__beian { margin: 4px 0 0; text-align: center; font-size: 11px; color: rgb(226 232 240 / 56%); }
.cinematic-login__beian a { color: inherit; text-decoration: none; }
.cinematic-login__beian a:hover { color: #e2e8f0; text-decoration: underline; }
.cinematic-login__modal-backdrop { position: fixed; z-index: 60; inset: 0; display: grid; place-items: center; padding: 20px; background: rgb(5 10 23 / 68%); -webkit-backdrop-filter: blur(8px); backdrop-filter: blur(8px); }
.cinematic-login__modal { width: min(100%, 420px); padding: 24px; border: 1px solid rgb(236 230 255 / 24%); border-radius: 18px; background: linear-gradient(155deg, rgb(24 31 50 / 96%), rgb(16 22 36 / 98%)); box-shadow: 0 24px 60px rgb(3 7 18 / 60%); color: #f8fafc; text-align: left; }
.cinematic-login__modal h3 { margin: 0; font-size: 18px; font-weight: 660; }
.cinematic-login__modal > p { margin: 10px 0 14px; font-size: 13px; line-height: 1.65; color: rgb(226 232 240 / 82%); }
.cinematic-login__modal-links { display: flex; flex-wrap: wrap; gap: 8px; padding: 12px 14px; border-radius: 11px; background: rgb(255 255 255 / 6%); border: 1px solid rgb(255 255 255 / 12%); }
.cinematic-login__modal-links a { color: #d8caff; font-size: 13px; font-weight: 560; text-decoration: none; }
.cinematic-login__modal-links a:hover { color: #fff; text-decoration: underline; }
.cinematic-login__modal-actions { display: flex; justify-content: flex-end; gap: 10px; margin-top: 20px; }
.cinematic-login__modal-btn { height: 38px; padding: 0 16px; border: 1px solid rgb(255 255 255 / 20%); border-radius: 10px; background: rgb(255 255 255 / 8%); color: #e2e8f0; font: inherit; font-size: 13px; font-weight: 600; cursor: pointer; }
.cinematic-login__modal-btn:hover { background: rgb(255 255 255 / 15%); }
.cinematic-login__modal-btn.is-primary { border-color: transparent; background: #6251cf; color: #fff; }
.cinematic-login__modal-btn.is-primary:hover { background: #5342ba; }
</style>
