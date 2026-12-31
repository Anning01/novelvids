import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import InvitePage from './InvitePage.vue'
import { api } from '@/api'
import { useAuthStore } from '@/features/auth/authStore'
import { siteSettings } from '@/features/system/siteSettingsStore'

async function mountPage(pinia: Pinia, token: string) {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/', component: { template: '<div>home</div>' } },
      { path: '/invite/:token', component: InvitePage },
      { path: '/login', component: { template: '<div />' } },
    ],
  })
  await router.push(`/invite/${token}`)
  await router.isReady()
  const wrapper = mount(InvitePage, { global: { plugins: [pinia, router] } })
  return { wrapper, router }
}

describe('InvitePage', () => {
  const initialSiteSettings = { loaded: siteSettings.loaded, data: siteSettings.data }

  beforeEach(() => {
    setActivePinia(createPinia())
    vi.restoreAllMocks()
    siteSettings.loaded = true
    siteSettings.data = null
  })

  afterEach(() => {
    vi.unstubAllGlobals()
    siteSettings.loaded = initialSiteSettings.loaded
    siteSettings.data = initialSiteSettings.data
  })

  it('shows team info and lets logged-in user join', async () => {
    vi.spyOn(api, 'teamInviteInfo').mockResolvedValue({
      data: { token: 't1', team_id: 1, team_name: '邀请团队', role: 'creator', expires_at: '' },
    } as never)
    vi.spyOn(api, 'joinTeamInvite').mockResolvedValue({ data: { team_id: 1 } } as never)

    const pinia = createPinia()
    setActivePinia(pinia)
    const store = useAuthStore(pinia)
    store.$patch({
      enabled: true,
      token: 'session',
      user: { id: 1, username: 'u', nickname: '', avatar_url: '', is_super_admin: false },
      memberships: [],
    })

    const { wrapper } = await mountPage(pinia, 't1')
    await flushPromises()
    expect(wrapper.text()).toContain('邀请团队')

    const joinButton = wrapper.findAll('button').find(button => button.text().includes('加入团队'))
    await joinButton!.trigger('click')
    await flushPromises()
    expect(api.joinTeamInvite).toHaveBeenCalledWith('t1')
  })

  it('sends a signed-out invitee through Qiling login and back to the same invitation', async () => {
    vi.spyOn(api, 'teamInviteInfo').mockResolvedValue({
      data: { token: 't2', team_id: 2, team_name: '注册团队', role: 'viewer', expires_at: '' },
    } as never)
    const pinia = createPinia()
    useAuthStore(pinia).$patch({ provider: 'qiling' })
    const { wrapper } = await mountPage(pinia, 't2')
    await flushPromises()
    expect(wrapper.get('a').attributes('href')).toContain('/login?redirect=/invite/t2')
    expect(wrapper.find('form').exists()).toBe(false)
  })

  it('shows error for invalid invite', async () => {
    vi.spyOn(api, 'teamInviteInfo').mockRejectedValue(new Error('邀请链接不存在或已过期'))
    const pinia = createPinia()
    setActivePinia(pinia)
    const { wrapper } = await mountPage(pinia, 'bad-token')
    await flushPromises()
    expect(wrapper.text()).toContain('邀请无效')
  })

  it('renders Turnstile on invite registration, forwards turnstile_token, and switches active team', async () => {
    vi.spyOn(api, 'teamInviteInfo').mockResolvedValue({
      data: { token: 'inv-110', team_id: 110, team_name: 'f13027594905的团队', role: 'creator', expires_at: '' },
    } as never)
    let verifyCallback: ((token: string) => void) | undefined
    const render = vi.fn((_el: HTMLElement, opts: { callback?: (token: string) => void }) => {
      verifyCallback = opts.callback
      return 'widget-invite-1'
    })
    const reset = vi.fn()
    const remove = vi.fn()
    vi.stubGlobal('turnstile', { render, reset, remove })

    siteSettings.loaded = true
    siteSettings.data = {
      turnstile_enabled: true,
      turnstile_site_key: '0x4AAAAAATestKey',
    } as NonNullable<typeof siteSettings.data>

    const pinia = createPinia()
    setActivePinia(pinia)
    const store = useAuthStore(pinia)
    store.$patch({ enabled: true, provider: 'password' })
    const registerSpy = vi.spyOn(store, 'register').mockResolvedValue()
    const setActiveSpy = vi.spyOn(store, 'setActiveTeam')

    const { wrapper, router } = await mountPage(pinia, 'inv-110')
    await flushPromises()

    expect(wrapper.find('.invite-turnstile-box').exists()).toBe(true)
    expect(render).toHaveBeenCalledWith(
      wrapper.get('.invite-turnstile-box').element,
      expect.objectContaining({ sitekey: '0x4AAAAAATestKey', action: 'signup' }),
    )
    expect(wrapper.get('.invite-login-link').attributes('href')).toContain('/login?redirect=/invite/inv-110')

    await wrapper.get('input[type="email"]').setValue('1952404053@qq.com')
    await wrapper.get('input[type="password"]').setValue('Password123!')

    // Submitting before completing Turnstile displays explicit feedback instead of failing silently
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(registerSpy).not.toHaveBeenCalled()
    expect(wrapper.get('[role="alert"]').text()).toContain('请先完成 Cloudflare 人机安全验证')

    // Completing Turnstile clears the warning and allows registration with turnstile_token
    verifyCallback?.('cf-turnstile-ok-token')
    await flushPromises()
    expect(wrapper.find('[role="alert"]').exists()).toBe(false)

    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(registerSpy).toHaveBeenCalledWith({
      email: '1952404053@qq.com',
      password: 'Password123!',
      invite_token: 'inv-110',
      turnstile_token: 'cf-turnstile-ok-token',
    })
    expect(setActiveSpy).toHaveBeenCalledWith(110)
    expect(router.currentRoute.value.fullPath).toBe('/')
    wrapper.unmount()
    expect(remove).toHaveBeenCalledWith('widget-invite-1')
  })

  it('displays backend registration errors visibly and resets Turnstile widget on failure', async () => {
    vi.spyOn(api, 'teamInviteInfo').mockResolvedValue({
      data: { token: 'inv-err', team_id: 110, team_name: '测试团队', role: 'creator', expires_at: '' },
    } as never)
    let verifyCallback: ((token: string) => void) | undefined
    const render = vi.fn((_el: HTMLElement, opts: { callback?: (token: string) => void }) => {
      verifyCallback = opts.callback
      return 'widget-err-1'
    })
    const reset = vi.fn()
    vi.stubGlobal('turnstile', { render, reset, remove: vi.fn() })

    siteSettings.loaded = true
    siteSettings.data = {
      turnstile_enabled: true,
      turnstile_site_key: '0x4AAAAAATestKey',
    } as NonNullable<typeof siteSettings.data>

    const pinia = createPinia()
    setActivePinia(pinia)
    const store = useAuthStore(pinia)
    store.$patch({ enabled: true, provider: 'password' })
    vi.spyOn(store, 'register').mockRejectedValue(new Error('该邮箱已注册，请直接登录'))

    const { wrapper } = await mountPage(pinia, 'inv-err')
    await flushPromises()
    verifyCallback?.('cf-token-1')
    await flushPromises()

    await wrapper.get('input[type="email"]').setValue('exists@qq.com')
    await wrapper.get('input[type="password"]').setValue('Password123!')
    await wrapper.get('form').trigger('submit')
    await flushPromises()

    expect(wrapper.get('[role="alert"]').text()).toContain('该邮箱已注册，请直接登录')
    expect(reset).toHaveBeenCalledWith('widget-err-1')
    wrapper.unmount()
  })
})
