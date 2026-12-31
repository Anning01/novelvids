<script setup lang="ts">
import { tr } from '@/i18n'

import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api } from '@/api'
import { notice } from '@/shared/notice'
import { useAuthStore } from '@/features/auth/authStore'
import { useTurnstile } from '@/features/auth/useTurnstile'
import { refreshPublicSiteSettings, siteSettings } from '@/features/system/siteSettingsStore'
import type { InviteItem } from '@/types'

const auth = useAuthStore()
const route = useRoute()
const router = useRouter()
const inviteLogoUrl = computed(() => siteSettings.data?.site_logo?.trim() || '/studio-logo.webp')
const inviteBrandName = computed(() => siteSettings.data?.site_short_name?.trim() || tr('猫影'))

const token = String(route.params.token || '')
const invite = ref<InviteItem | null>(null)
const loading = ref(true)
const errorMessage = ref('')
const joining = ref(false)

const registerForm = ref({ email: '', password: '' })
const registering = ref(false)

const effectiveTurnstileSiteKey = computed(() => (siteSettings.data?.turnstile_site_key || '').trim())
const effectiveTurnstileEnabled = computed(() =>
  Boolean(siteSettings.data?.turnstile_enabled && effectiveTurnstileSiteKey.value),
)
const turnstileContainer = ref<HTMLElement | null>(null)
const { turnstileToken, turnstileError, resetTurnstileWidget } = useTurnstile({
  container: turnstileContainer,
  siteKey: effectiveTurnstileSiteKey,
  theme: 'auto',
  action: 'signup',
  onVerified: () => {
    if (errorMessage.value === tr('请先完成 Cloudflare 人机安全验证')) {
      errorMessage.value = ''
    }
  },
})

async function load() {
  void refreshPublicSiteSettings()
  try {
    invite.value = await api.teamInviteInfo(token).then(response => response.data)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : tr('邀请链接无效')
  } finally {
    loading.value = false
  }
}

async function join() {
  if (!invite.value || joining.value) return
  joining.value = true
  errorMessage.value = ''
  try {
    const { data } = await api.joinTeamInvite(token)
    auth.setActiveTeam(data?.team_id ?? invite.value.team_id)
    await auth.refreshMe()
    notice.success(tr('已加入「{p0}」', { p0: invite.value.team_name }))
    await router.replace('/')
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : tr('加入失败')
  } finally {
    joining.value = false
  }
}

async function register() {
  const email = registerForm.value.email.trim()
  if (!email || registerForm.value.password.length < 8 || registering.value) return
  if (effectiveTurnstileEnabled.value && !turnstileToken.value) {
    errorMessage.value = tr('请先完成 Cloudflare 人机安全验证')
    return
  }
  registering.value = true
  errorMessage.value = ''
  try {
    await auth.register({
      email,
      password: registerForm.value.password,
      invite_token: token,
      ...(effectiveTurnstileEnabled.value && turnstileToken.value
        ? { turnstile_token: turnstileToken.value }
        : {}),
    })
    if (invite.value?.team_id) {
      auth.setActiveTeam(invite.value.team_id)
    }
    notice.success(tr('欢迎加入「{p0}」', { p0: invite.value?.team_name ?? '' }))
    await router.replace('/')
  } catch (error) {
    if (effectiveTurnstileEnabled.value) {
      resetTurnstileWidget()
    }
    errorMessage.value = error instanceof Error ? error.message : tr('注册失败')
  } finally {
    registering.value = false
  }
}

onMounted(load)
</script>

<template>
  <main class="invite-page">
    <section class="invite-card">
      <p v-if="loading" class="dim">{{ tr('加载邀请信息…') }}</p>

      <template v-else-if="invite">
        <img class="invite-logo" :src="inviteLogoUrl" :alt="inviteBrandName" />
        <h1>{{ tr('加入「') }}{{ invite.team_name }}」</h1>
        <p class="invite-subtitle">{{ tr('你受邀加入该团队，角色：') }}{{ { admin: tr('团队管理员'), creator: tr('创作者'), viewer: tr('查看者') }[invite.role] }}</p>

        <p v-if="errorMessage" class="invite-error" role="alert">{{ errorMessage }}</p>

        <template v-if="auth.isLoggedIn">
          <button class="primary-button" type="button" :disabled="joining" @click="join">
            {{ joining ? tr('加入中…') : tr('加入团队') }}
          </button>
        </template>
        <template v-else-if="auth.provider === 'password'">
          <form class="register-form" @submit.prevent="register">
            <label>
              <span>{{ tr('邮箱') }}</span>
              <input
                v-model="registerForm.email"
                type="email"
                autocomplete="email"
                :placeholder="tr('输入你的邮箱')"
                :disabled="registering"
                required
              />
            </label>
            <label>
              <span>{{ tr('密码') }}</span>
              <input
                v-model="registerForm.password"
                type="password"
                autocomplete="new-password"
                :placeholder="tr('至少 8 位')"
                :disabled="registering"
                required
                minlength="8"
              />
            </label>
            <div v-if="effectiveTurnstileEnabled" class="invite-turnstile">
              <div ref="turnstileContainer" class="invite-turnstile-box" />
              <small v-if="turnstileError" class="invite-field-error">{{ turnstileError }}</small>
            </div>
            <button class="primary-button" type="submit" :disabled="registering">
              {{ registering ? tr('注册中…') : tr('注册并加入') }}
            </button>
          </form>
          <p class="invite-login-hint">
            {{ tr('没有账号？注册后将自动加入团队。已有账号？') }}
            <RouterLink class="invite-login-link" :to="{ path: '/login', query: { redirect: route.fullPath } }">
              {{ tr('去登录') }}
            </RouterLink>
          </p>
        </template>
        <RouterLink v-else class="primary-button link-button" :to="{ path: '/login', query: { redirect: route.fullPath } }">{{ tr('登录后加入团队') }}</RouterLink>
      </template>

      <template v-else>
        <h1>{{ tr('邀请无效') }}</h1>
        <p class="invite-subtitle">{{ errorMessage || tr('邀请链接不存在或已过期') }}</p>
        <RouterLink class="primary-button link-button" to="/">{{ tr('返回首页') }}</RouterLink>
      </template>
    </section>
  </main>
</template>

<style scoped>
.invite-page {
  min-height: 100vh;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 24px;
  background: var(--app-canvas, #f8f9fc);
}
.invite-card {
  width: 100%;
  max-width: 400px;
  background: var(--app-surface, #fff);
  border: 1px solid var(--app-border, #e3e5ec);
  border-radius: 16px;
  padding: 32px 28px;
  display: flex;
  flex-direction: column;
  gap: 14px;
  box-shadow: var(--app-shadow, 0 12px 40px rgb(15 23 42 / 8%));
  text-align: center;
}
.invite-logo { width: 56px; height: 56px; border-radius: 12px; margin: 0 auto; object-fit: cover; }
.invite-card h1 { margin: 0; font-size: 20px; color: var(--app-text, #303442); }
.invite-subtitle { margin: -6px 0 4px; font-size: 13px; color: var(--app-text-muted, #9398a8); }
.invite-error {
  margin: 0;
  padding: 9px 12px;
  border-radius: 9px;
  font-size: 13px;
  line-height: 1.45;
  text-align: left;
  color: var(--creation-danger, #b54b58);
  background: color-mix(in srgb, var(--creation-danger, #b54b58) 10%, var(--app-surface, #fff));
  border: 1px solid color-mix(in srgb, var(--creation-danger, #b54b58) 30%, var(--app-border, #e3e5ec));
}
.primary-button {
  height: 40px;
  border: none;
  border-radius: 10px;
  background: var(--app-accent, #5b5cf6);
  color: var(--wb-on-accent, #fff);
  font-size: 14px;
  font-weight: 600;
  cursor: pointer;
  transition: opacity 0.16s ease, filter 0.16s ease;
}
.primary-button:hover:not(:disabled) { filter: brightness(1.05); }
.primary-button:focus-visible {
  outline: 2px solid var(--app-accent, #5b5cf6);
  outline-offset: 2px;
}
.primary-button:disabled { opacity: 0.6; cursor: not-allowed; }
.link-button { display: inline-flex; align-items: center; justify-content: center; text-decoration: none; }
.dim { color: var(--app-text-muted, #9398a8); font-size: 13px; }
.register-form { display: grid; gap: 10px; text-align: left; }
.register-form label { display: grid; gap: 5px; font-size: 13px; color: var(--app-text-secondary, #656b7b); }
.register-form input {
  min-height: 38px;
  padding: 0 10px;
  border: 1px solid var(--app-border, #e3e5ec);
  border-radius: 8px;
  background: var(--app-surface, #fff);
  color: var(--app-text, #303442);
  font-size: 14px;
  transition: border-color 0.16s ease, box-shadow 0.16s ease;
}
.register-form input:hover:not(:disabled) { border-color: var(--app-border-strong, #d3d6e0); }
.register-form input:focus-visible {
  outline: none;
  border-color: var(--app-accent, #5b5cf6);
  box-shadow: 0 0 0 3px color-mix(in srgb, var(--app-accent, #5b5cf6) 18%, transparent);
}
.register-form input:disabled { opacity: 0.65; cursor: not-allowed; }
.invite-turnstile {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 6px;
  margin: 2px 0;
}
.invite-turnstile-box { min-height: 65px; display: flex; justify-content: center; width: 100%; }
.invite-field-error { font-size: 12px; color: var(--creation-danger, #b54b58); text-align: center; }
.invite-login-hint {
  margin: 2px 0 0;
  font-size: 12.5px;
  line-height: 1.5;
  color: var(--app-text-muted, #9398a8);
}
.invite-login-link {
  color: var(--app-accent, #5b5cf6);
  font-weight: 600;
  text-decoration: none;
  margin-left: 2px;
}
.invite-login-link:hover { text-decoration: underline; }
.invite-login-link:focus-visible {
  outline: 2px solid var(--app-accent, #5b5cf6);
  outline-offset: 2px;
  border-radius: 4px;
}
</style>
