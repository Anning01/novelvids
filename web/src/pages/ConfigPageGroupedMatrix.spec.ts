import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import { parse } from '@vue/compiler-sfc'
import AppButton from '@/components/AppButton.vue'
import AppSelect from '@/components/AppSelect.vue'
import ConfigPage from './ConfigPage.vue'
import configPageSource from './ConfigPage.vue?raw'
import { api } from '@/api'
import { useAuthStore } from '@/features/auth/authStore'
import { formatGroupRateBadge, formatPopularityBadge, toGroupedSelectOption, toGroupedWorkbenchOption } from '@/shared/groupedModelOptions'
import MediaGenerationModelSelector from '@/features/workbench/components/MediaGenerationModelSelector.vue'
import { notice } from '@/shared/notice'
import { appConfirm } from '@/shared/confirmDialog'
import { platformAuthNavigation } from '@/shared/platformAuthRedirect'

vi.mock('@/shared/notice', () => ({ notice: { success: vi.fn(), error: vi.fn(), info: vi.fn() } }))
vi.mock('@/shared/confirmDialog', () => ({
  appConfirm: vi.fn().mockResolvedValue(true),
  appConfirmState: { open: false },
}))

describe('ConfigPage 2-pane grouped matrix & grouped AppSelect', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.restoreAllMocks()
  })

  it('renders 2-pane channel group sidebar, multi-line group banner, whole-group toggle, search, and default star pinning', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const auth = useAuthStore(pinia)
    auth.$patch({
      enabled: true,
      deploymentRole: 'studio',
      user: { id: 1, username: 'admin', nickname: 'Admin', avatar_url: '', is_super_admin: true },
    })

    vi.spyOn(api, 'enums').mockResolvedValue({
      data: { ai_task_type: [{ value: 4, label: '视频生成' }], image_model_type: [], video_model_type: [] },
    } as never)
    vi.spyOn(api, 'generationCapabilities').mockResolvedValue({ data: { image: {}, video: {} } } as never)
    vi.spyOn(api, 'studioPlatform').mockResolvedValue({ code: 0, message: '', data: { connected: true, key_management_url: '' } })

    const items = [
      {
        id: 101,
        name: '即梦 SD 2.5 视频',
        model: 'jm8-sd-2.5',
        scope: 'studio_platform',
        task_type: 4,
        task_types: [4],
        api_protocol: 'novelvids',
        is_active: true,
        is_default: true,
        concurrency: 3,
        group_id: 29,
        group_key: 'grp-29',
        group_name: '即梦 JM SD 2.5 / Flash 视频 · 按秒（官方1.8折）',
        group_multiplier: 0.18,
        group_description: '【按秒计费 · 官方约1.8折】\n• 720p ¥0.25/秒\n• 1080p ¥0.70/秒',
        pricing: { type: 'video', currency: 'CNY', billing_unit: 'second', prices: { '720p': 0.25, '1080p': 0.7 } },
      },
      {
        id: 102,
        name: 'HappyWan 万相 2.6',
        model: 'happywan-2.6-i2v',
        scope: 'studio_platform',
        task_type: 4,
        task_types: [4],
        api_protocol: 'novelvids',
        is_active: true,
        is_default: false,
        concurrency: 3,
        group_id: 30,
        group_key: 'grp-30',
        group_name: 'HappyWan 万相视频 · 按秒（官方3折）',
        group_multiplier: 0.3,
        group_description: '【按秒计费 · 官方约3折】\n• 720p ¥0.20/秒',
        pricing: { type: 'video', currency: 'CNY', billing_unit: 'second', prices: { '720p': 0.2 } },
      },
    ]
    vi.spyOn(api, 'configs').mockResolvedValue({ data: { items } } as never)
    const setDefaultSpy = vi.spyOn(api, 'setDefaultConfig').mockResolvedValue({ data: { ...items[1], is_default: true } } as never)
    const toggleGroupSpy = vi.spyOn(api, 'toggleConfigGroup').mockResolvedValue({ data: { group_key: 'grp-29', updated: 1, is_active: false } } as never)
    const syncSpy = vi.spyOn(api, 'syncStudioPlatform')

    const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/settings', component: ConfigPage }] })
    const wrapper = mount(ConfigPage, { global: { plugins: [pinia, router], components: { AppButton } } })
    await flushPromises()

    // Should NOT auto-fire blocking sync when synced models already exist
    expect(syncSpy).not.toHaveBeenCalled()

    await wrapper.get('.model-category-card.is-video').trigger('click')
    await flushPromises()

    // 2-pane sidebar shows 2 channel groups
    expect(wrapper.find('.group-sidebar').exists()).toBe(true)
    expect(wrapper.findAll('.group-nav-item')).toHaveLength(3) // 全部 + 2 groups
    expect(wrapper.findAll('.model-config-card')).toHaveLength(2)
    expect(wrapper.text()).toContain('720p ¥0.25/秒')

    // Pin HappyWan as default
    await wrapper.get('[aria-label="设为默认 HappyWan 万相 2.6"]').trigger('click')
    await flushPromises()
    expect(setDefaultSpy).toHaveBeenCalledWith(102)
    expect(wrapper.findAll('.model-config-card')[0]!.text()).toContain('HappyWan 万相 2.6')
    expect(wrapper.findAll('.model-config-card')[0]!.text()).toContain('默认首选')

    // Filter by group #29 and toggle whole group off
    const grp29Btn = wrapper.findAll('.group-nav-item').find(btn => btn.text().includes('即梦 JM SD 2.5'))!
    await grp29Btn.trigger('click')
    expect(wrapper.find('.group-detail-banner').exists()).toBe(true)
    expect(wrapper.get('.group-detail-banner__desc').text()).toContain('720p ¥0.25/秒')
    expect(wrapper.findAll('.model-config-card')).toHaveLength(1)

    const disableGroupBtn = wrapper.findAll('.group-detail-banner button').find(btn => btn.text().includes('停用整组'))!
    await disableGroupBtn.trigger('click')
    await flushPromises()
    expect(toggleGroupSpy).toHaveBeenCalledWith('grp-29', false)

    wrapper.unmount()
  })

  it('filters grouped AppSelect options by group pill and displays exact 0.075x / 0.33x multipliers', async () => {
    expect(formatGroupRateBadge('ChatGPT 对话 · 原生特惠不降智', 0.075)).toBe('0.075x 倍率')
    expect(formatGroupRateBadge('Gemini 4 Ultra 对话 · 正价高稳', 1.125)).toBe('1.125x 倍率')
    expect(formatGroupRateBadge('即梦 JM SD 2.5 / Flash 视频 · 按秒（官方1.8折）', 0.18)).toBe('0.18x 倍率')

    const options = [
      toGroupedSelectOption({
        id: 1,
        name: 'gpt-6.1-sol',
        model: 'gpt-6.1-sol',
        group_key: 'grp-4',
        group_name: 'ChatGPT 对话 · 原生特惠不降智',
        group_multiplier: 0.075,
        is_default: true,
        pricing: { type: 'text', input_price_per_1m: 0.15, output_price_per_1m: 0.75 },
      }),
      toGroupedSelectOption({
        id: 2,
        name: 'gpt-6.1-sol',
        model: 'gpt-6.1-sol',
        group_key: 'grp-15',
        group_name: 'ChatGPT 对话 · 官方直转高稳',
        group_multiplier: 0.33,
        pricing: { type: 'text', input_price_per_1m: 0.66, output_price_per_1m: 3.3 },
      }),
    ]
    const wrapper = mount(AppSelect, {
      attachTo: document.body,
      props: { modelValue: '1', options, ariaLabel: '助手模型', searchable: true },
      global: { components: { AppButton } },
    })
    await wrapper.get('button').trigger('click')
    await flushPromises()

    const menu = document.querySelector<HTMLElement>('[role="listbox"][aria-label="助手模型"]')!
    expect(menu.style.width).toBe('460px')
    expect(wrapper.get('button').text()).toBe('gpt-6.1-sol')

    const pills = document.querySelectorAll<HTMLButtonElement>('.app-select__group-pill')
    expect(pills.length).toBe(3) // 全部 + 2 groups
    expect(pills[1]!.textContent).toContain('0.075x')
    expect(pills[1]!.textContent).not.toContain('0.75折')
    expect(pills[2]!.textContent).toContain('0.33x')
    pills[2]!.click()
    await flushPromises()

    const visible = document.querySelectorAll('[role="listbox"][aria-label="助手模型"] [role="option"]')
    expect(visible).toHaveLength(1)
    expect(visible[0]!.textContent).toContain('0.33x 倍率')
    expect(visible[0]!.textContent).toContain('按Token')
    expect(visible[0]!.textContent).toContain('ChatGPT 对话 · 官方直转高稳')
    expect(visible[0]!.textContent).toContain('¥0.66')

    wrapper.unmount()
  })

  it('renders Sub2API-style multi-tier pricing, official benchmark comparison, and discount sorting', async () => {
    const options = [
      toGroupedSelectOption({
        id: 306,
        name: 'Seedream 5.0 Pro 官方生图',
        model: 'doubao-seedream-5-0-pro-260628',
        group_key: 'grp-31',
        group_name: 'Seedream 5.0 / 5.5 官方生图 · 按张（官方6折）',
        group_multiplier: 0.6,
        group_description: '• 5.0 Pro：1K / 1.5K ¥0.18/张 (官价¥0.30) ｜ 2K ¥0.36/张 (官价¥0.60)',
        is_default: true,
        pricing: { type: 'image', currency: 'CNY', prices: { '1K': 0.18, '1.5K': 0.18, '2K': 0.36 } },
      }),
      toGroupedSelectOption({
        id: 269,
        name: 'gpt-image-2.6',
        model: 'gpt-image-2.6',
        group_key: 'grp-23',
        group_name: 'GPT Image 2 / 2.5 / 2.6 生图 · 按张（官方1折）',
        group_multiplier: 0.1,
        group_description: '• 现价：1K / 2K ¥0.024/张 (官价¥0.24) ｜ 4K ¥0.048/张 (官价¥0.48)\n• 特性：支持文生图与多图参考编辑，前9张参考图免费',
        pricing: { type: 'image', currency: 'CNY', prices: { '1K': 0.024, '2K': 0.024, '4K': 0.048 } },
      }),
    ]
    const wrapper = mount(AppSelect, {
      attachTo: document.body,
      props: { modelValue: '306', options, ariaLabel: '生成模型', searchable: true, menuWidth: 236 },
      global: { components: { AppButton } },
    })
    await wrapper.get('button').trigger('click')
    await flushPromises()

    // Even when a caller passes a narrow trigger menuWidth (e.g. 236px on ShortDramaStoryboardPage), grouped menus stay at 460px
    const genMenu = document.querySelector<HTMLElement>('[role="listbox"][aria-label="生成模型"]')!
    expect(genMenu.style.width).toBe('460px')

    const initialRows = document.querySelectorAll('[role="listbox"][aria-label="生成模型"] [role="option"]')
    expect(initialRows).toHaveLength(2)
    // Raw internal slug should not clutter visible text
    expect(initialRows[0]!.textContent).not.toContain('doubao-seedream-5-0-pro-260628')
    expect(initialRows[0]!.textContent).toContain('官方6折')
    expect(initialRows[0]!.textContent).toContain('按张计费')
    expect(initialRows[0]!.textContent).toContain('1K/1.5K ¥0.18/张 (官价¥0.30) ｜ 2K ¥0.36/张 (官价¥0.60)')

    expect(initialRows[1]!.textContent).toContain('官方1折')
    expect(initialRows[1]!.textContent).toContain('1K/2K ¥0.024/张 (官价¥0.24) ｜ 4K ¥0.048/张 (官价¥0.48)')
    expect(initialRows[1]!.textContent).toContain('前9张参考图免费')

    // Click 折扣优先 -> gpt-image-2.6 (官方1折) moves above Seedream (官方6折)
    const sortBtn = document.querySelector<HTMLButtonElement>('.app-select__sort-toggle')!
    sortBtn.click()
    await flushPromises()

    const sortedRows = document.querySelectorAll('[role="listbox"][aria-label="生成模型"] [role="option"]')
    expect(sortedRows[0]!.textContent).toContain('gpt-image-2.6')
    expect(sortedRows[0]!.textContent).toContain('官方1折')
    expect(sortedRows[1]!.textContent).toContain('Seedream 5.0 Pro 官方生图')

    // Simulate horizontal overflow on .app-select__group-pills and verify left/right nav controls
    const pillsTrack = document.querySelector<HTMLElement>('.app-select__group-pills')!
    Object.defineProperty(pillsTrack, 'clientWidth', { configurable: true, value: 300 })
    Object.defineProperty(pillsTrack, 'scrollWidth', { configurable: true, value: 640 })
    pillsTrack.scrollLeft = 0
    pillsTrack.dispatchEvent(new Event('scroll'))
    await flushPromises()

    const prevBtn = document.querySelector<HTMLButtonElement>('.app-select__pills-nav--prev')!
    const nextBtn = document.querySelector<HTMLButtonElement>('.app-select__pills-nav--next')!
    expect(prevBtn).not.toBeNull()
    expect(nextBtn).not.toBeNull()
    expect(prevBtn.disabled).toBe(true)
    expect(nextBtn.disabled).toBe(false)

    nextBtn.click()
    await flushPromises()
    expect(pillsTrack.scrollLeft).toBeGreaterThan(0)
    expect(prevBtn.disabled).toBe(false)

    prevBtn.click()
    await flushPromises()
    expect(pillsTrack.scrollLeft).toBe(0)
    expect(prevBtn.disabled).toBe(true)

    wrapper.unmount()
  })

  it('exposes one-click Cat API authorization ONLY to super-admins and hides platform controls from team admins', async () => {
    const makeTestRouter = () => createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/:pathMatch(.*)*', component: { template: '<div />' } }],
    })
    vi.spyOn(api, 'enums').mockResolvedValue({
      data: { ai_task_type: [{ value: 4, label: '视频生成' }], image_model_type: [], video_model_type: [] },
    } as never)
    vi.spyOn(api, 'generalConfig').mockResolvedValue({ code: 0, message: '', data: { id: 1, prompt_language: 'zh', created_at: '', updated_at: '' } })
    vi.spyOn(api, 'generationCapabilities').mockResolvedValue({ data: { image: {}, video: {} } } as never)
    vi.spyOn(api, 'configs').mockResolvedValue({
      code: 0,
      message: '',
      data: { items: [], pagination: { total: 0, page: 1, page_size: 1000, pages: 1 } },
    })
    vi.spyOn(api, 'studioPlatform').mockResolvedValue({
      code: 0,
      message: '',
      data: { connected: false, key_management_url: 'http://127.0.0.1:8080/v1/cat/studio-entry?action=keys' },
    })

    // 1. Team admin (non-super-admin) cannot see ANY Cat API connection / one-click auth button
    const teamPinia = createPinia()
    setActivePinia(teamPinia)
    const teamAuth = useAuthStore(teamPinia)
    teamAuth.$patch({
      enabled: true,
      deploymentRole: 'studio',
      activeTeamId: 1,
      memberships: [{ team_id: 1, team_name: 'Team', role: 'admin' }],
      user: { id: 2, username: 'team_admin', nickname: 'TeamAdmin', avatar_url: '', is_super_admin: false },
    })
    const teamWrapper = mount(ConfigPage, {
      global: { plugins: [teamPinia, makeTestRouter()] },
    })
    await flushPromises()
    expect(teamWrapper.find('[data-test="one-click-platform-auth"]').exists()).toBe(false)
    expect(teamWrapper.text()).not.toContain('一键授权连接')
    expect(teamWrapper.text()).not.toContain('连接开放平台')
    teamWrapper.unmount()

    // 2. Super-admin sees One-Click Connect, redirects in current tab (NEVER a detached popup browser window), and auto-consumes return callback
    const startSpy = vi.spyOn(api, 'startStudioPlatformAuth').mockResolvedValue({
      code: 0,
      message: '',
      data: {
        session_id: 'sess-demo-12345',
        authorize_url: 'http://localhost:3100/authorize-studio?return_to=http%3A%2F%2Flocalhost%3A3000%2F%23%2Fsettings&session=sess-demo-12345',
        expires_in: 600,
      },
    })
    const pollSpy = vi.spyOn(api, 'pollStudioPlatformAuth').mockResolvedValue({
      code: 0,
      message: '',
      data: { status: 'connected', synced: 232, groups: 28, key_name: '猫影工作台（一键授权）' },
    })
    const openSpy = vi.spyOn(window, 'open')
    const redirectSpy = vi.spyOn(platformAuthNavigation, 'redirectTo').mockImplementation(() => {})

    const superRouter = makeTestRouter()
    await superRouter.push('/settings')
    await superRouter.isReady()

    const superPinia = createPinia()
    setActivePinia(superPinia)
    const superAuth = useAuthStore(superPinia)
    superAuth.$patch({
      enabled: true,
      deploymentRole: 'studio',
      user: { id: 1, username: 'super_admin', nickname: 'SuperAdmin', avatar_url: '', is_super_admin: true },
    })
    const superWrapper = mount(ConfigPage, {
      attachTo: document.body,
      global: { plugins: [superPinia, superRouter] },
    })
    await flushPromises()

    const authBtn = superWrapper.find('[data-test="one-click-platform-auth"]')
    expect(authBtn.exists()).toBe(true)
    await authBtn.trigger('click')
    await flushPromises()

    expect(startSpy).toHaveBeenCalledOnce()
    expect(startSpy.mock.calls[0]?.[0]).toContain('#/settings')
    expect(startSpy.mock.calls[0]?.[1]).toContain('猫影工作台')
    expect(openSpy).not.toHaveBeenCalled()
    expect(redirectSpy).toHaveBeenCalledWith(
      'http://localhost:3100/authorize-studio?return_to=http%3A%2F%2Flocalhost%3A3000%2F%23%2Fsettings&session=sess-demo-12345',
    )

    // 3. Simulate Cat API redirecting back (回跳) to /#/settings?cat_auth_session=sess-demo-12345
    await superRouter.push({ path: '/settings', query: { cat_auth_session: 'sess-demo-12345' } })
    await flushPromises()

    expect(pollSpy).toHaveBeenCalledWith('sess-demo-12345')
    expect(superRouter.currentRoute.value.query.cat_auth_session).toBeUndefined()
    expect(notice.success).toHaveBeenCalledWith('已完成一键授权并同步 232 个平台模型')

    // 4. Verify studio-entry URL gets client=maoying and cancelled status stops polling cleanly without error toast
    vi.mocked(notice.error).mockClear()
    startSpy.mockResolvedValueOnce({
      code: 0,
      message: '',
      data: {
        session_id: 'sess-cancel-999',
        authorize_url: 'http://127.0.0.1:8080/v1/cat/studio-entry?action=authorize&session=sess-cancel-999',
        expires_in: 600,
      },
    })
    await authBtn.trigger('click')
    await flushPromises()
    expect(redirectSpy).toHaveBeenLastCalledWith(
      'http://127.0.0.1:8080/v1/cat/studio-entry?action=authorize&session=sess-cancel-999&client=maoying',
    )

    pollSpy.mockResolvedValueOnce({
      code: 0,
      message: '',
      data: { status: 'cancelled' },
    })
    await superRouter.push({ path: '/settings', query: { cat_auth_session: 'sess-cancel-999' } })
    await flushPromises()

    expect(pollSpy).toHaveBeenLastCalledWith('sess-cancel-999')
    expect(notice.error).not.toHaveBeenCalled()
    expect(authBtn.attributes('disabled')).toBeUndefined()
    superWrapper.unmount()
  })

  it('supports token-billed image pricing, flexible video reference image/video pricing, and restoring synced platform prices', async () => {
    const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/models', component: ConfigPage }] })
    await router.push('/models')
    await router.isReady()

    const pinia = createPinia()
    setActivePinia(pinia)
    const auth = useAuthStore(pinia)
    auth.$patch({
      enabled: true,
      deploymentRole: 'studio',
      user: { id: 1, username: 'admin', nickname: 'Admin', avatar_url: '', is_super_admin: true },
    })

    vi.spyOn(api, 'enums').mockResolvedValue({
      data: { ai_task_type: [{ value: 2, label: '生图' }, { value: 4, label: '视频' }], image_model_type: [], video_model_type: [] },
    } as never)
    vi.spyOn(api, 'generationCapabilities').mockResolvedValue({ data: { image: {}, video: {} } } as never)
    vi.spyOn(api, 'studioPlatform').mockResolvedValue({ code: 0, message: '', data: { connected: true, key_management_url: '' } })

    const syncedItems: any[] = [
      {
        id: 501,
        name: 'Gemini Nano Banana 生图',
        model: 'gemini-3-pro-image-preview',
        scope: 'studio_platform',
        task_type: 2,
        task_types: [2],
        image_model_type: 'nano_banana_pro',
        api_protocol: 'novelvids',
        is_active: true,
        local_pricing_override: true,
        concurrency: 5,
        group_id: 24,
        group_key: 'grp-24',
        group_name: 'Gemini 原生4K生图',
        platform_pricing: { type: 'image', currency: 'CNY', prices: { '1K': 0.225, '4K': 0.225 } },
        pricing: { type: 'image', currency: 'CNY', prices: { '1K': 0.25, '4K': 0.35 }, discount: 1.2 },
      },
      {
        id: 502,
        name: 'Seedance 2.5 视频',
        model: 'doubao-seedance-2-5',
        scope: 'studio_platform',
        task_type: 4,
        task_types: [4],
        video_model_type: 'seedance_2_5',
        api_protocol: 'novelvids',
        is_active: true,
        concurrency: 3,
        group_id: 32,
        group_key: 'grp-32',
        group_name: 'Seedance 2.5 视频',
        pricing: { type: 'video', currency: 'CNY', billing_unit: 'token', prices: { '720p': 12, '1080p': 16 }, discount: 1 },
      },
    ]
    vi.spyOn(api, 'configs').mockResolvedValue({ data: { items: syncedItems } } as never)
    const updateSpy = vi.spyOn(api, 'updateConfig').mockResolvedValue({ data: syncedItems[0] } as never)
    const resetSpy = vi.spyOn(api, 'resetPlatformModelPricing').mockResolvedValue({
      code: 0,
      message: 'ok',
      data: { ...syncedItems[0], local_pricing_override: false, pricing: syncedItems[0].platform_pricing },
    })

    const wrapper = mount(ConfigPage, { attachTo: document.body, global: { plugins: [pinia, router], components: { AppButton } } })
    await flushPromises()

    // 1. Switch to Image category -> switch synced image model to Token billing & verify Restore Platform Price button
    await wrapper.get('.model-category-card.is-image').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('本地定价')
    await wrapper.findAll('button').find(btn => btn.text() === '编辑本地价格')!.trigger('click')
    await flushPromises()

    expect(wrapper.text()).toContain('平台同步基准价：')
    expect(wrapper.find('[data-test="restore-platform-pricing"]').exists()).toBe(true)

    await wrapper.get('[data-test="image-mode-token"]').trigger('click')
    await wrapper.get('input[name="image-token-input-price"]').setValue('1.5')
    await wrapper.get('input[name="image-token-output-price"]').setValue('12')
    await wrapper.get('input[name="billing-multiplier"]').setValue('1.25')
    await wrapper.get('form.model-modal').trigger('submit')
    await flushPromises()

    expect(updateSpy).toHaveBeenLastCalledWith(501, {
      pricing: expect.objectContaining({
        type: 'image',
        billing_unit: 'token',
        input_price_per_1m: 1.5,
        output_price_per_1m: 12,
        discount: 1.25,
      }),
    })

    // Reopen & test Restore Platform Pricing
    await wrapper.findAll('button').find(btn => btn.text() === '编辑本地价格')!.trigger('click')
    await wrapper.get('[data-test="restore-platform-pricing"]').trigger('click')
    await flushPromises()
    expect(resetSpy).toHaveBeenCalledWith(501)
    await wrapper.get('form.model-modal header button').trigger('click')

    // 2. Switch to Video category -> expand Reference Video & Reference Image pricing on a token-billed video model
    await wrapper.get('.model-category-card.is-video').trigger('click')
    await flushPromises()
    await wrapper.findAll('button').find(btn => btn.text() === '编辑本地价格')!.trigger('click')
    await flushPromises()

    await wrapper.get('[data-test="enable-video-ref-pricing"]').trigger('click')
    await wrapper.get('[data-test="enable-video-image-pricing"]').trigger('click')
    await wrapper.get('form.model-modal').trigger('submit')
    await flushPromises()

    expect(updateSpy).toHaveBeenLastCalledWith(502, {
      pricing: expect.objectContaining({
        type: 'video',
        billing_unit: 'token',
        prices: { '720p': 12, '1080p': 16 },
        video_reference_prices: { '720p': 12, '1080p': 16 },
        input_image: { first_free: 1, price_per_image: 0 },
      }),
    })

    wrapper.unmount()
  })

  it('sorts channel groups and models by group_multiplier ascending before group_id', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const auth = useAuthStore(pinia)
    auth.$patch({
      enabled: true,
      deploymentRole: 'studio',
      user: { id: 1, username: 'admin', nickname: 'Admin', avatar_url: '', is_super_admin: true },
    })

    vi.spyOn(api, 'enums').mockResolvedValue({
      data: { ai_task_type: [{ value: 1, label: '对话' }], image_model_type: [], video_model_type: [] },
    } as never)
    vi.spyOn(api, 'generationCapabilities').mockResolvedValue({ data: { image: {}, video: {} } } as never)
    vi.spyOn(api, 'studioPlatform').mockResolvedValue({ code: 0, message: '', data: { connected: true, key_management_url: '' } })

    vi.spyOn(api, 'configs').mockResolvedValue({
      data: {
        items: [
          {
            id: 201,
            name: '高倍率老分组模型',
            model: 'high-rate-model',
            scope: 'studio_platform',
            task_type: 1,
            task_types: [1],
            api_protocol: 'novelvids',
            is_active: true,
            is_default: false,
            concurrency: 2,
            group_id: 12,
            group_key: 'grp-12',
            group_name: '官方直转高稳',
            group_multiplier: 0.33,
          },
          {
            id: 202,
            name: '无倍率分组模型',
            model: 'no-rate-model',
            scope: 'studio_platform',
            task_type: 1,
            task_types: [1],
            api_protocol: 'novelvids',
            is_active: true,
            is_default: false,
            concurrency: 2,
            group_id: 5,
            group_key: 'grp-5',
            group_name: '默认常规分组',
            group_multiplier: null,
          },
          {
            id: 203,
            name: '福利低倍率新分组模型',
            model: 'welfare-model',
            scope: 'studio_platform',
            task_type: 1,
            task_types: [1],
            api_protocol: 'novelvids',
            is_active: true,
            is_default: false,
            concurrency: 2,
            group_id: 43,
            group_key: 'grp-43',
            group_name: '猫影福利分组',
            group_multiplier: 0.05,
          },
        ],
      },
    } as never)

    const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/settings', component: ConfigPage }] })
    const wrapper = mount(ConfigPage, { global: { plugins: [pinia, router], components: { AppButton } } })
    await flushPromises()

    const navTexts = wrapper.findAll('.group-nav-item').map(btn => btn.text())
    expect(navTexts).toHaveLength(4) // 全部 + 3 groups
    expect(navTexts[1]).toContain('猫影福利分组')
    expect(navTexts[2]).toContain('官方直转高稳')
    expect(navTexts[3]).toContain('默认常规分组')

    const cardTexts = wrapper.findAll('.model-config-card').map(card => card.text())
    expect(cardTexts[0]).toContain('福利低倍率新分组模型')
    expect(cardTexts[1]).toContain('高倍率老分组模型')
    expect(cardTexts[2]).toContain('无倍率分组模型')

    wrapper.unmount()
  })

  it.each(['light', 'dark'])('supports enabling/disabling all models in category and batch-setting billing multiplier (%s)', async theme => {
    document.documentElement.dataset.appTheme = theme
    const pinia = createPinia()
    setActivePinia(pinia)
    const auth = useAuthStore(pinia)
    auth.$patch({
      enabled: true,
      deploymentRole: 'studio',
      user: { id: 1, username: 'admin', nickname: 'Admin', avatar_url: '', is_super_admin: true },
    })

    vi.spyOn(api, 'enums').mockResolvedValue({
      data: { ai_task_type: [{ value: 1, label: '文本' }, { value: 2, label: '生图' }], image_model_type: [], video_model_type: [] },
    } as never)
    vi.spyOn(api, 'generationCapabilities').mockResolvedValue({ data: { image: {}, video: {} } } as never)
    vi.spyOn(api, 'studioPlatform').mockResolvedValue({ code: 0, message: '', data: { connected: true, key_management_url: '' } })

    const items = [
      {
        id: 301,
        name: 'grok-4.6',
        model: 'grok-4.6',
        scope: 'studio_platform',
        task_type: 1,
        task_types: [1],
        api_protocol: 'novelvids',
        is_active: false,
        concurrency: 10,
        group_id: 21,
        group_key: 'grp-grok',
        group_name: 'Grok 对话·特惠（1.8折）',
        group_multiplier: 0.18,
        pricing: { type: 'text', input_price_per_1m: 0.36, output_price_per_1m: 1.08, discount: 1 },
      },
      {
        id: 302,
        name: 'gpt-5-mini',
        model: 'gpt-5-mini',
        scope: 'studio_platform',
        task_type: 1,
        task_types: [1],
        api_protocol: 'novelvids',
        is_active: true,
        concurrency: 10,
        group_id: 22,
        group_key: 'grp-gpt',
        group_name: 'ChatGPT 福利专享',
        group_multiplier: 0.05,
        pricing: { type: 'text', input_price_per_1m: 0.1, output_price_per_1m: 0.4, discount: 1 },
      },
      {
        id: 303,
        name: 'Seedream 5.0',
        model: 'seedream-5',
        scope: 'studio_platform',
        task_type: 2,
        task_types: [2],
        api_protocol: 'novelvids',
        is_active: true,
        concurrency: 5,
        group_id: 31,
        group_key: 'grp-img',
        group_name: 'Seedream 生图',
        group_multiplier: 0.6,
        pricing: { type: 'image', prices: { '1K': 0.18 }, discount: 1 },
      },
    ]
    vi.spyOn(api, 'configs').mockResolvedValue({ data: { items } } as never)
    const batchToggleSpy = vi.spyOn(api, 'batchToggleConfigs').mockImplementation(async (ids, isActive) => ({
      code: 0,
      message: 'ok',
      data: { is_active: isActive, updated: ids.length, updated_ids: ids },
    }))
    const batchDiscountSpy = vi.spyOn(api, 'batchSetConfigDiscount').mockImplementation(async (ids, discount) => ({
      code: 0,
      message: 'ok',
      data: { discount, updated: ids.length, updated_ids: ids },
    }))
    vi.mocked(appConfirm).mockResolvedValue(true)

    const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/settings', component: ConfigPage }] })
    const wrapper = mount(ConfigPage, {
      attachTo: document.body,
      global: {
        plugins: [pinia, router],
        components: { AppButton },
        stubs: {
          ElDialog: { props: ['modelValue', 'title'], template: '<section v-if="modelValue" class="el-dialog-stub"><slot /></section>' },
        },
      },
    })
    await flushPromises()

    // Section action bar renders horizontally (flex) rather than falling back to vertical grid via specificity override
    const styleEl = document.createElement('style')
    styleEl.textContent = parse(configPageSource).descriptor.styles.map(block => block.content).join('\n')
    document.head.appendChild(styleEl)
    try {
      const sectionActions = wrapper.get('.model-section-actions').element as HTMLElement
      expect(window.getComputedStyle(sectionActions).display).toBe('flex')
    } finally {
      styleEl.remove()
    }

    // 1) Enable all inactive models in current LLM category (only 301 is inactive)
    await wrapper.get('[data-test="batch-enable-all"]').trigger('click')
    await flushPromises()
    expect(appConfirm).toHaveBeenCalled()
    expect(batchToggleSpy).toHaveBeenCalledWith([301], true)
    expect(wrapper.find('[data-test="batch-enable-all"]').exists()).toBe(false)

    // 2) Open batch multiplier dialog from a specific channel group -> defaults to group scope (only 301)
    const grokNav = wrapper.findAll('.group-nav-item').find(btn => btn.text().includes('Grok'))!
    await grokNav.trigger('click')
    await wrapper.get('[data-test="group-discount-open"]').trigger('click')
    await flushPromises()

    // Reject invalid multiplier (0)
    await wrapper.get('input[name="batch-billing-multiplier"]').setValue('0')
    await wrapper.get('.batch-discount-form').trigger('submit')
    await flushPromises()
    expect(batchDiscountSpy).not.toHaveBeenCalled()
    expect(wrapper.get('.batch-discount-form [role="alert"]').text()).toContain('请输入大于 0 的收费倍率')

    // Switch scope to 全部分类 (301, 302, 303), enter 1.35, submit
    const allScopeBtn = wrapper.findAll('.batch-discount-scope-btn').find(btn => btn.text().includes('全部模型配置'))!
    await allScopeBtn.trigger('click')
    await wrapper.get('input[name="batch-billing-multiplier"]').setValue('1.35')
    await wrapper.get('.batch-discount-form').trigger('submit')
    await flushPromises()

    expect(batchDiscountSpy).toHaveBeenCalledWith([301, 302, 303], 1.35)
    expect(wrapper.text()).toContain('倍率 1.35x')

    // 3) Disable all active models in LLM category (301, 302)
    await wrapper.get('[data-test="batch-disable-all"]').trigger('click')
    await flushPromises()
    expect(batchToggleSpy).toHaveBeenLastCalledWith([301, 302], false)

    wrapper.unmount()
  })

  it('sorts synced models by popularity sort_order and renders hot/popular/recommended badges in dark and light themes', async () => {
    expect(formatPopularityBadge('hot')).toEqual({ label: '🔥 热门', tone: 'hot' })
    expect(formatPopularityBadge('popular')).toEqual({ label: '常用', tone: 'popular' })
    expect(formatPopularityBadge('recommended')).toEqual({ label: '推荐', tone: 'recommended' })
    expect(formatPopularityBadge(null)).toBeNull()

    const selectOpt = toGroupedSelectOption({
      id: 411,
      name: 'DeepSeek-V4.1-Flash-1214',
      model: 'deepseek-v4.1-flash-1214',
      group_key: 'grp-5',
      group_name: 'DeepSeek 官方池',
      group_multiplier: 0.5,
      is_default: true,
      sort_order: 1,
      popularity_tag: 'hot',
      pricing: { type: 'text', input_price_per_1m: 0.5, output_price_per_1m: 2.0 },
    })
    expect(selectOpt.popularityBadge).toBe('🔥 热门')
    expect(selectOpt.popularityTone).toBe('hot')

    // 1) AppSelect renders 🔥 热门 badge and filters by "热门"
    const appSelectWrapper = mount(AppSelect, {
      attachTo: document.body,
      props: {
        modelValue: '411',
        ariaLabel: '智能助手模型',
        searchable: true,
        options: [
          selectOpt,
          toGroupedSelectOption({
            id: 412,
            name: 'Claude Opus 4.7',
            model: 'claude-opus-4-7',
            group_key: 'grp-8',
            group_name: 'Claude 池',
            group_multiplier: 0.5,
            sort_order: 5,
            pricing: { type: 'text', input_price_per_1m: 2.0, output_price_per_1m: 10.0 },
          }),
        ],
      },
      global: { components: { AppButton } },
    })
    await appSelectWrapper.get('button').trigger('click')
    await flushPromises()
    const hotBadgeEl = document.querySelector<HTMLElement>('.app-select__hot-badge.is-hot')
    expect(hotBadgeEl?.textContent).toBe('🔥 热门')
    const searchInput = document.querySelector<HTMLInputElement>('.app-select__search')!
    searchInput.value = '热门'
    searchInput.dispatchEvent(new Event('input'))
    await flushPromises()
    const filteredAppOpts = document.querySelectorAll('[role="listbox"][aria-label="智能助手模型"] [role="option"]')
    expect(filteredAppOpts).toHaveLength(1)
    expect(filteredAppOpts[0]!.textContent).toContain('DeepSeek-V4.1-Flash-1214')
    appSelectWrapper.unmount()

    // 2) Workbench MediaGenerationModelSelector forwards popularityBadge / popularityTone
    const wbOpt = toGroupedWorkbenchOption({
      config_id: 501,
      name: 'Seedance 2.5 视频',
      model: 'seedance-2.5',
      group_key: 'grp-29',
      group_name: '即梦渠道',
      group_multiplier: 0.18,
      is_default: true,
      sort_order: 1,
      popularity_tag: 'hot',
      pricing: { type: 'video', currency: 'CNY', billing_unit: 'second', prices: { '720p': 0.25 } },
    })
    const wbWrapper = mount(MediaGenerationModelSelector, {
      attachTo: document.body,
      props: { modelValue: 501, options: [wbOpt], label: '视频模型' },
    })
    await wbWrapper.get('.workbench-select__trigger').trigger('click')
    await flushPromises()
    expect(wbWrapper.find('.workbench-select__hot-badge.is-hot').text()).toBe('🔥 热门')
    wbWrapper.unmount()

    // 3) ConfigPage orders by is_default -> is_active -> sort_order ASC (even if sort_order=2 has higher multiplier than sort_order=3)
    const pinia = createPinia()
    setActivePinia(pinia)
    const auth = useAuthStore(pinia)
    auth.$patch({
      enabled: true,
      deploymentRole: 'studio',
      user: { id: 1, username: 'admin', nickname: 'Admin', avatar_url: '', is_super_admin: true },
    })
    vi.spyOn(api, 'enums').mockResolvedValue({
      data: { ai_task_type: [{ value: 7, label: '创作助手' }], image_model_type: [], video_model_type: [] },
    } as never)
    vi.spyOn(api, 'generationCapabilities').mockResolvedValue({ data: { image: {}, video: {} } } as never)
    vi.spyOn(api, 'studioPlatform').mockResolvedValue({ code: 0, message: '', data: { connected: true, key_management_url: '' } })
    vi.spyOn(api, 'configs').mockResolvedValue({
      data: {
        items: [
          {
            id: 203,
            name: '低倍率冷门模型',
            model: 'cold-cheap-llm',
            scope: 'studio_platform',
            task_type: 7,
            task_types: [7],
            api_protocol: 'novelvids',
            is_active: true,
            is_default: false,
            sort_order: 3,
            popularity_tag: 'recommended',
            concurrency: 5,
            group_id: 4,
            group_key: 'grp-4',
            group_name: '特惠池',
            group_multiplier: 0.05,
            pricing: { type: 'text', currency: 'CNY', input_price_per_1m: 0.1, output_price_per_1m: 0.4 },
          },
          {
            id: 202,
            name: '高调用热门模型',
            model: 'hot-popular-llm',
            scope: 'studio_platform',
            task_type: 7,
            task_types: [7],
            api_protocol: 'novelvids',
            is_active: true,
            is_default: false,
            sort_order: 2,
            popularity_tag: 'hot',
            concurrency: 10,
            group_id: 5,
            group_key: 'grp-5',
            group_name: '官方直连池',
            group_multiplier: 0.5,
            pricing: { type: 'text', currency: 'CNY', input_price_per_1m: 0.5, output_price_per_1m: 2.0 },
          },
          {
            id: 201,
            name: '默认榜首模型',
            model: 'top-default-llm',
            scope: 'studio_platform',
            task_type: 7,
            task_types: [7],
            api_protocol: 'novelvids',
            is_active: true,
            is_default: true,
            sort_order: 1,
            popularity_tag: 'hot',
            concurrency: 10,
            group_id: 5,
            group_key: 'grp-5',
            group_name: '官方直连池',
            group_multiplier: 0.5,
            pricing: { type: 'text', currency: 'CNY', input_price_per_1m: 0.5, output_price_per_1m: 2.0 },
          },
        ],
      },
    } as never)

    for (const theme of ['light', 'dark'] as const) {
      document.documentElement.dataset.theme = theme
      const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/settings', component: ConfigPage }] })
      const page = mount(ConfigPage, { attachTo: document.body, global: { plugins: [pinia, router], components: { AppButton } } })
      await flushPromises()

      const cards = page.findAll('.model-config-card')
      expect(cards.map(card => card.get('h3').text())).toEqual(['默认榜首模型', '高调用热门模型', '低倍率冷门模型'])
      expect(cards[0]!.find('.default-star-badge').text()).toContain('默认首选')
      expect(cards[0]!.find('.popularity-hot-badge.is-hot').text()).toBe('🔥 热门')
      expect(cards[1]!.find('.popularity-hot-badge.is-hot').text()).toBe('🔥 热门')
      expect(cards[2]!.find('.popularity-hot-badge.is-recommended').text()).toBe('推荐')
      page.unmount()
    }
    delete document.documentElement.dataset.theme
  })
})
