import { flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import { afterEach, expect, it, vi } from 'vitest'
import { siteSettings } from '@/features/system/siteSettingsStore'
import LoginPage from './LoginPage.vue'
import QilingLogin from '@/features/auth/QilingLogin.vue'
import { useAuthStore } from '@/features/auth/authStore'

async function mountPage(enabled = true, redirect = '/', options: { provider?: 'password' | 'qiling'; registrationEnabled?: boolean; path?: string; realTransition?: boolean } = {}) {
  const pinia = createPinia()
  const auth = useAuthStore(pinia)
  auth.$patch({ enabled: true, provider: options.provider ?? 'qiling', legalReady: true, qilingEnabled: enabled,
    registrationEnabled: options.registrationEnabled ?? false })
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/login', component: LoginPage },
      { path: '/register', component: LoginPage },
      { path: '/', component: { template: '<div />' } },
      { path: '/invite/:token', component: { template: '<div />' } },
      { path: '/projects', component: { template: '<div />' } },
    ],
  })
  await router.push({ path: options.path ?? '/login', query: { redirect } })
  const wrapper = mount(LoginPage, { global: { plugins: [pinia, router], stubs: { QilingLogin: true, transition: !options.realTransition } } })
  return { wrapper, auth, router }
}

afterEach(() => vi.unstubAllGlobals())

it.each(['light', 'dark'])('shows a glass sign-in card with only Qiling login in %s mode', async theme => {
  document.documentElement.dataset.appTheme = theme
  try {
    const { wrapper } = await mountPage()
    expect(wrapper.get('.cinematic-login__glass').text()).toContain('微信扫码登录')
    expect(wrapper.findComponent(QilingLogin).exists()).toBe(false)
    expect(wrapper.get('a[href="/api/auth/legal/terms"]').text()).toBe('用户协议')
    expect(wrapper.get('a[href="/api/auth/legal/privacy"]').text()).toBe('隐私政策')
    await wrapper.get('input[type="checkbox"]').setValue(true)
    expect(wrapper.getComponent(QilingLogin).props('autoStart')).toBe(true)
    expect(wrapper.find('input[type="password"]').exists()).toBe(false)
    expect(wrapper.get('video').attributes('src')).toMatch(/static\/bg\.mp4$/)
  } finally {
    delete document.documentElement.dataset.appTheme
  }
})

it('uses a static background when reduced motion is requested', async () => {
  vi.stubGlobal('matchMedia', () => ({ matches: true, addEventListener: vi.fn(), removeEventListener: vi.fn() }))
  const { wrapper } = await mountPage()
  expect(wrapper.find('video').exists()).toBe(false)
  expect(wrapper.find('.cinematic-login__motion').exists()).toBe(false)
})

it('does not render any background animation pause/play control button', async () => {
  const { wrapper } = await mountPage()
  expect(wrapper.find('.cinematic-login__motion').exists()).toBe(false)
  expect(wrapper.find('button[aria-label="暂停背景动画"]').exists()).toBe(false)
  expect(wrapper.find('button[aria-label="播放背景动画"]').exists()).toBe(false)
})

it('continues to the original invitation after sign-in', async () => {
  const { wrapper, auth, router } = await mountPage(true, '/invite/team-token')
  await wrapper.get('input[type="checkbox"]').setValue(true)
  const accept = vi.spyOn(auth, 'acceptSession').mockResolvedValue()
  const session = { token: 'session', user: { id: 1, username: 'alice', nickname: '', avatar_url: '', is_super_admin: false } }
  wrapper.getComponent(QilingLogin).vm.$emit('authenticated', session)
  await flushPromises()
  expect(accept).toHaveBeenCalledWith(session)
  expect(router.currentRoute.value.path).toBe('/invite/team-token')
})

it('explains when the only sign-in provider is unavailable', async () => {
  const { wrapper } = await mountPage(false)
  expect(wrapper.get('[role="alert"]').text()).toContain('器灵登录暂不可用')
  expect(wrapper.findComponent(QilingLogin).exists()).toBe(false)
})

it('shows email/password login when password login is enabled and does not mount Qiling', async () => {
  const { wrapper, auth } = await mountPage()
  auth.$patch({ provider: 'password', qilingEnabled: false, legalReady: false })
  await flushPromises()
  expect(wrapper.get('h2').text()).toBe('账号登录')
  expect(wrapper.findComponent(QilingLogin).exists()).toBe(false)
  expect(wrapper.find('input[type="checkbox"]').exists()).toBe(false)
  const login = vi.spyOn(auth, 'login').mockResolvedValue()
  await wrapper.get('#auth-email').setValue(' creator@example.com ')
  await wrapper.get('input[type="password"]').setValue('local-password')
  await wrapper.get('form').trigger('submit')
  await flushPromises()
  expect(login).toHaveBeenCalledWith('creator@example.com', 'local-password')
})

it('does not allow accepting an incomplete legal notice when Qiling login is enabled', async () => {
  const { wrapper, auth } = await mountPage()
  auth.$patch({ legalReady: false })
  await flushPromises()
  expect(wrapper.text()).toContain('运营者尚未完善协议配置')
  expect(wrapper.find('input[type="checkbox"]').exists()).toBe(false)
  expect(wrapper.findComponent(QilingLogin).exists()).toBe(false)
})

it('switches between password login and email-only registration while keeping destination and email', async () => {
  const { wrapper, router } = await mountPage(true, '/projects', { provider: 'password', registrationEnabled: true })
  await wrapper.get('#auth-email').setValue('story@example.com')
  await wrapper.get('input[autocomplete="current-password"]').setValue('old-password')
  await wrapper.get('[data-mode="register"]').trigger('click')
  await flushPromises()
  expect(router.currentRoute.value.path).toBe('/register')
  expect(router.currentRoute.value.query.redirect).toBe('/projects')
  expect(wrapper.get('h2').text()).toBe('创建账号')
  expect(wrapper.find('#auth-username').exists()).toBe(false)
  expect(wrapper.find('input[autocomplete="nickname"]').exists()).toBe(false)
  expect(wrapper.get<HTMLInputElement>('#auth-email').element.value).toBe('story@example.com')
  expect(wrapper.get<HTMLInputElement>('input[autocomplete="new-password"]').element.value).toBe('')
  expect(wrapper.get('input[autocomplete="new-password"]').attributes('minlength')).toBe('8')
  expect(wrapper.get('[data-mode="register"]').attributes('aria-pressed')).toBe('true')
  await wrapper.get('[data-mode="login"]').trigger('click')
  await flushPromises()
  expect(wrapper.find('input[autocomplete="current-password"]').exists()).toBe(true)
})

it('registers an ordinary account with only email and password then continues to the destination', async () => {
  const { wrapper, auth, router } = await mountPage(true, '/projects', { provider: 'password', registrationEnabled: true, path: '/register' })
  const register = vi.spyOn(auth, 'register').mockResolvedValue()
  await wrapper.get('#auth-email').setValue(' new-creator@example.com ')
  await wrapper.get('#auth-password').setValue('password123')
  await wrapper.get('#auth-confirm-password').setValue('password123')
  await wrapper.get('input[type="checkbox"]').setValue(true)
  await wrapper.get('form').trigger('submit')
  await flushPromises()
  expect(register).toHaveBeenCalledWith({ email: 'new-creator@example.com', password: 'password123' })
  expect(router.currentRoute.value.path).toBe('/projects')
})


it('can reveal a registration password without submitting the form', async () => {
  const { wrapper, auth } = await mountPage(true, '/', { provider: 'password', registrationEnabled: true, path: '/register' })
  const register = vi.spyOn(auth, 'register').mockResolvedValue()
  await wrapper.get('input[autocomplete="new-password"]').setValue('password123')
  await wrapper.get('button[aria-label="显示密码"]').trigger('click')
  expect(wrapper.get('input[autocomplete="new-password"]').attributes('type')).toBe('text')
  await wrapper.get('button[aria-label="隐藏密码"]').trigger('click')
  expect(wrapper.get('input[autocomplete="new-password"]').attributes('type')).toBe('password')
  expect(register).not.toHaveBeenCalled()
})

it('shows registration failures and keeps the entered email', async () => {
  const { wrapper, auth } = await mountPage(true, '/', { provider: 'password', registrationEnabled: true, path: '/register' })
  vi.spyOn(auth, 'register').mockRejectedValue(new Error('该邮箱已注册，请直接登录'))
  await wrapper.get('#auth-email').setValue('taken@example.com')
  await wrapper.get('#auth-password').setValue('password123')
  await wrapper.get('#auth-confirm-password').setValue('password123')
  await wrapper.get('input[type="checkbox"]').setValue(true)
  await wrapper.get('form').trigger('submit')
  await flushPromises()
  expect(wrapper.get('[role="alert"]').text()).toContain('该邮箱已注册')
  expect(wrapper.get<HTMLInputElement>('#auth-email').element.value).toBe('taken@example.com')
  expect(wrapper.get('button[type="submit"]').attributes('disabled')).toBeUndefined()
})

it('does not submit short passwords or bypass the legal checkbox', async () => {
  const { wrapper, auth } = await mountPage(true, '/', { provider: 'password', registrationEnabled: true, path: '/register' })
  const register = vi.spyOn(auth, 'register').mockResolvedValue()
  await wrapper.get('#auth-email').setValue('new-user@example.com')
  await wrapper.get('input[autocomplete="new-password"]').setValue('short')
  await wrapper.get('form').trigger('submit')
  expect(register).not.toHaveBeenCalled()
  await wrapper.get('input[autocomplete="new-password"]').setValue('password123')
  await wrapper.get('form').trigger('submit')
  expect(register).not.toHaveBeenCalled()
})

it('redirects a disabled registration page to password login', async () => {
  const { wrapper, router } = await mountPage(true, '/projects', { provider: 'password', path: '/register' })
  await flushPromises()
  expect(router.currentRoute.value.path).toBe('/login')
  expect(wrapper.find('[data-mode="register"]').exists()).toBe(false)
  expect(wrapper.find('input[autocomplete="new-password"]').exists()).toBe(false)
})

it('prevents duplicate registration and mode changes while the request is running', async () => {
  const { wrapper, auth } = await mountPage(true, '/', { provider: 'password', registrationEnabled: true, path: '/register' })
  let finish: (() => void) | undefined
  const register = vi.spyOn(auth, 'register').mockImplementation(() => new Promise<void>(resolve => { finish = resolve }))
  await wrapper.get('#auth-email').setValue('new-user@example.com')
  await wrapper.get('#auth-password').setValue('password123')
  await wrapper.get('#auth-confirm-password').setValue('password123')
  await wrapper.get('input[type="checkbox"]').setValue(true)
  await wrapper.get('form').trigger('submit')
  await wrapper.get('form').trigger('submit')
  expect(register).toHaveBeenCalledOnce()
  expect(wrapper.get('[data-mode="login"]').attributes('disabled')).toBeDefined()
  expect(wrapper.get('button[type="submit"]').attributes('aria-busy')).toBe('true')
  finish?.()
  await flushPromises()
})

it('renders email verification code field and submits email + email_code + password when emailVerifyEnabled is toggled on', async () => {
  const { api } = await import('@/api')
  const { wrapper, auth, router } = await mountPage(true, '/projects', { provider: 'password', registrationEnabled: true, path: '/register' })
  auth.$patch({ emailVerifyEnabled: true })
  await flushPromises()

  const sendCodeSpy = vi.spyOn(api, 'sendRegistrationEmailCode').mockResolvedValue({ code: 0, message: '', data: { sent: true, expires_in: 600 } })
  const registerSpy = vi.spyOn(auth, 'register').mockResolvedValue()

  expect(wrapper.find('#auth-username').exists()).toBe(false)
  expect(wrapper.find('#auth-email').exists()).toBe(true)
  expect(wrapper.find('#auth-email-code').exists()).toBe(true)

  await wrapper.get('#auth-email').setValue('creator@example.com')
  await wrapper.get('.cinematic-login__code-btn').trigger('click')
  await flushPromises()
  expect(sendCodeSpy).toHaveBeenCalledWith('creator@example.com')

  await wrapper.get('#auth-email-code').setValue('654321')
  await wrapper.get('#auth-password').setValue('password123')
  await wrapper.get('#auth-confirm-password').setValue('password123')
  await wrapper.get('input[type="checkbox"]').setValue(true)
  await wrapper.get('form').trigger('submit')
  await flushPromises()

  expect(registerSpy).toHaveBeenCalledWith({
    email: 'creator@example.com',
    email_code: '654321',
    password: 'password123',
  })
  expect(router.currentRoute.value.path).toBe('/projects')
})


it('resets password via email verification code and enters the workspace directly without a second login', async () => {
  const { api } = await import('@/api')
  const { wrapper, auth, router } = await mountPage(true, '/projects', { provider: 'password', registrationEnabled: true })
  auth.$patch({ passwordResetEnabled: true })
  await flushPromises()

  const sendResetSpy = vi.spyOn(api, 'sendPasswordResetEmailCode').mockResolvedValue({ code: 0, message: '', data: { sent: true, expires_in: 900 } })
  const resetPasswordSpy = vi.spyOn(auth, 'resetPassword').mockResolvedValue()

  await wrapper.get('#auth-email').setValue('creator@example.com')
  await wrapper.get('[data-action="forgot-password"]').trigger('click')
  await flushPromises()
  expect(wrapper.get('h2').text()).toBe('找回账号密码')
  expect(wrapper.get<HTMLInputElement>('#reset-email').element.value).toBe('creator@example.com')

  await wrapper.get('.cinematic-login__code-btn').trigger('click')
  await flushPromises()
  expect(sendResetSpy).toHaveBeenCalledWith('creator@example.com')

  await wrapper.get('#reset-email-code').setValue('889900')
  await wrapper.get('#reset-new-password').setValue('newSecret123')
  await wrapper.get('form').trigger('submit')
  await flushPromises()

  expect(resetPasswordSpy).toHaveBeenCalledWith({
    email: 'creator@example.com',
    email_code: '889900',
    new_password: 'newSecret123',
  })
  expect(router.currentRoute.value.path).toBe('/projects')
})


it('opens modal agreement confirmation dialog on submit when loginAgreementMode is modal', async () => {
  const { wrapper, auth, router } = await mountPage(true, '/projects', { provider: 'password', registrationEnabled: false })
  auth.$patch({
    legalReady: true,
    loginAgreementMode: 'modal',
    loginAgreements: [{ id: 'terms', title: '用户服务协议' }],
  })
  await flushPromises()

  expect(wrapper.find('input[type="checkbox"]').exists()).toBe(false)
  const loginSpy = vi.spyOn(auth, 'login').mockResolvedValue()

  await wrapper.get('#auth-email').setValue('modal-user@example.com')
  await wrapper.get('#auth-password').setValue('password123')
  await wrapper.get('form').trigger('submit')
  await flushPromises()

  expect(loginSpy).not.toHaveBeenCalled()
  expect(wrapper.find('[role="dialog"]').exists()).toBe(true)
  expect(wrapper.get('[role="dialog"]').text()).toContain('用户服务协议')

  await wrapper.get('[data-action="accept-agreement"]').trigger('click')
  await flushPromises()
  expect(loginSpy).toHaveBeenCalledWith('modal-user@example.com', 'password123')
  expect(router.currentRoute.value.path).toBe('/projects')
})

it('blocks registration when confirm password does not match', async () => {
  const { wrapper, auth } = await mountPage(true, '/', { provider: 'password', registrationEnabled: true, path: '/register' })
  const register = vi.spyOn(auth, 'register').mockResolvedValue()
  await wrapper.get('#auth-email').setValue('mismatch@example.com')
  await wrapper.get('#auth-password').setValue('password123')
  await wrapper.get('#auth-confirm-password').setValue('password456')
  await wrapper.get('input[type="checkbox"]').setValue(true)
  expect(wrapper.get('button[type="submit"]').attributes('disabled')).toBeDefined()
  await wrapper.get('form').trigger('submit')
  expect(register).not.toHaveBeenCalled()
  expect(wrapper.text()).toContain('两次输入的密码不一致')
})

it('mounts Turnstile after each registration form enters and removes it on exit', async () => {
  const previous = { ...siteSettings }
  const render = vi.fn(() => 'widget')
  const remove = vi.fn()
  vi.stubGlobal('turnstile', { render, remove })
  siteSettings.loaded = true
  siteSettings.data = { registration_enabled: true, turnstile_enabled: true, turnstile_site_key: 'test' } as NonNullable<typeof siteSettings.data>
  const { wrapper } = await mountPage(true, '/', { provider: 'password', registrationEnabled: true, realTransition: true })
  try {
    for (const count of [1, 2]) {
      await wrapper.get('[data-mode="register"]').trigger('click')
      await vi.waitFor(() => expect(wrapper.find('.cinematic-login__turnstile-box').exists()).toBe(true))
      expect(render).toHaveBeenCalledTimes(count)
      expect(render).toHaveBeenLastCalledWith(wrapper.get('.cinematic-login__turnstile-box').element,
        expect.objectContaining({ sitekey: 'test', action: 'signup' }))
      await wrapper.get('[data-mode="login"]').trigger('click')
      await vi.waitFor(() => expect(wrapper.find('input[autocomplete="current-password"]').exists()).toBe(true))
      expect(remove).toHaveBeenCalledTimes(count)
    }
  } finally {
    wrapper.unmount()
    Object.assign(siteSettings, previous)
  }
})

it('intercepts repeated login clicks with identical rejected credentials without hitting backend again', async () => {
  const { ApiRequestError } = await import('@/api')
  const { wrapper, auth } = await mountPage(true, '/', { provider: 'password', registrationEnabled: true })
  auth.$patch({ legalReady: false })
  await flushPromises()

  const loginSpy = vi.spyOn(auth, 'login').mockRejectedValue(new ApiRequestError('用户名或密码错误', 401, 200))
  await wrapper.get('#auth-email').setValue('newbie@example.com')
  await wrapper.get('#auth-password').setValue('wrongpass')

  await wrapper.get('form').trigger('submit')
  await flushPromises()
  expect(loginSpy).toHaveBeenCalledTimes(1)
  expect(wrapper.get('[role="alert"]').text()).toContain('用户名或密码错误')

  // 未修改邮箱或密码时连续狂点，前端本地拦截不再发请求消耗限流配额
  await wrapper.get('form').trigger('submit')
  await wrapper.get('form').trigger('submit')
  await flushPromises()
  expect(loginSpy).toHaveBeenCalledTimes(1)
  expect(wrapper.get('[role="alert"]').text()).toContain('如未注册请先创建账号')

  // 修改密码后恢复正常提交
  await wrapper.get('#auth-password').setValue('updatedpass')
  await wrapper.get('form').trigger('submit')
  await flushPromises()
  expect(loginSpy).toHaveBeenCalledTimes(2)
})

it('disables submit button with Retry-After countdown on 429 and clears it when switching to register', async () => {
  vi.useFakeTimers()
  try {
    const { ApiRequestError } = await import('@/api')
    const { wrapper, auth, router } = await mountPage(true, '/projects', { provider: 'password', registrationEnabled: true })
    auth.$patch({ legalReady: false })
    await flushPromises()

    const loginSpy = vi.spyOn(auth, 'login').mockRejectedValue(
      new ApiRequestError('登录尝试过于频繁，请在 12 秒后重试', 429, 429, 12),
    )
    await wrapper.get('#auth-email').setValue('creator@example.com')
    await wrapper.get('#auth-password').setValue('wrongpass')
    await wrapper.get('form').trigger('submit')
    await flushPromises()

    expect(loginSpy).toHaveBeenCalledTimes(1)
    expect(wrapper.get('button[type="submit"]').attributes('disabled')).toBeDefined()
    expect(wrapper.get('button[type="submit"]').text()).toContain('12s')

    vi.advanceTimersByTime(3000)
    await flushPromises()
    expect(wrapper.get('button[type="submit"]').text()).toContain('9s')

    // 点击底部“立即注册”可携带已填邮箱直接切去注册，不被登录倒计时卡死
    await wrapper.get('[data-action="switch-to-register"]').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/register')
    expect(wrapper.get<HTMLInputElement>('#auth-email').element.value).toBe('creator@example.com')
  } finally {
    vi.useRealTimers()
  }
})
