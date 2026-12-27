import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import ProfilePage from './ProfilePage.vue'
import { api } from '@/api'
import { useAuthStore } from '@/features/auth/authStore'

function mountPage(pinia: Pinia, path?: string) {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/profile', component: ProfilePage },
      { path: '/projects', component: { template: '<div>Projects</div>' } },
      { path: '/members', component: { template: '<div>Members</div>' } },
      { path: '/teams', component: { template: '<div>Teams</div>' } },
      { path: '/users', component: { template: '<div>Users</div>' } },
      { path: '/settings', component: { template: '<div>Settings</div>' } },
      { path: '/billing', component: { template: '<div>Billing</div>' } },
    ],
  })
  const wrapper = mount(ProfilePage, { global: { plugins: [pinia, router] } })
  if (path) void router.push(path)
  return wrapper
}

describe('ProfilePage 个人中心（AIGC 创作者版）', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    localStorage.clear()
    vi.restoreAllMocks()
  })

  it('opens payment for the team named by the platform recharge link', async () => {
    const pinia = createPinia()
    const user = { id: 1, username: 'admin', nickname: '安宁', avatar_url: '', is_super_admin: true }
    const memberships = [
      { team_id: 1, team_name: '当前选中团队', role: 'admin' as const, team_balance: 5 },
      { team_id: 2, team_name: 'Key 所属团队', role: 'admin' as const, team_balance: 20 },
    ]
    localStorage.setItem('novelvids_active_team', '1')
    const auth = useAuthStore(pinia)
    auth.$patch({ deploymentRole: 'platform', enabled: true, token: 'test', user, memberships, activeTeamId: 1 })
    vi.spyOn(api, 'me').mockResolvedValue({ code: 0, message: '', data: { user, memberships, is_super_admin: true } })
    const order = vi.spyOn(api, 'createRechargeOrder').mockRejectedValue(new Error('测试订单'))
    const direct = vi.spyOn(api, 'teamTopUp')
    const wrapper = mountPage(pinia, '/profile?recharge=1&team=2')
    await flushPromises()
    expect(wrapper.get('.profile-topup-team-name').text()).toBe('Key 所属团队')
    expect(auth.activeTeamId).toBe(1)
    await wrapper.get('.profile-topup-field input[type="number"]').setValue(50)
    await wrapper.get('.profile-topup-form').trigger('submit')
    await flushPromises()
    expect(order).toHaveBeenCalledWith(expect.objectContaining({ team_id: 2, amount: 50 }))
    expect(direct).not.toHaveBeenCalled()
    await wrapper.vm.$router.push('/profile?recharge=1&team=999')
    await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toContain('当前账号无法为这个 API 平台账户充值')
    expect(wrapper.find('.profile-topup-form').exists()).toBe(false)
  })

  it.each(['light', 'dark'])('通过编辑资料弹窗保存昵称与个人简介，失败后可重试（%s）', async theme => {
    document.documentElement.dataset.appTheme = theme
    const pinia = createPinia()
    const auth = useAuthStore(pinia)
    const user = { id: 1, username: 'qiling-profile', nickname: '微信用户', bio: '', avatar_url: '', is_super_admin: false }
    auth.$patch({ enabled: true, token: 't', provider: 'qiling', user })
    vi.spyOn(api, 'me').mockResolvedValue({ data: { user, memberships: [] } } as never)
    const update = vi
      .spyOn(api, 'updateProfile')
      .mockRejectedValueOnce(new Error('保存失败'))
      .mockResolvedValue({ data: { ...user, nickname: '新的昵称', bio: '专注古风短剧与漫剧制作' } } as never)

    const wrapper = mountPage(pinia)
    expect(wrapper.get('[aria-label="修改昵称"]').attributes('disabled')).toBeDefined()
    await flushPromises()

    await wrapper.get('[aria-label="修改昵称"]').trigger('click')
    expect(wrapper.find('[role="dialog"][aria-label="编辑个人资料"]').exists()).toBe(true)
    await wrapper.get('input[aria-label="昵称"]').setValue('  新的昵称  ')
    await wrapper.get('textarea[aria-label="个人简介"]').setValue('  专注古风短剧与漫剧制作  ')
    await wrapper.get('form[aria-label="编辑个人资料"]').trigger('submit')
    await flushPromises()

    expect(auth.user?.nickname).toBe('微信用户')
    expect(wrapper.find('[role="dialog"][aria-label="编辑个人资料"]').exists()).toBe(true)

    await wrapper.get('form[aria-label="编辑个人资料"]').trigger('submit')
    await flushPromises()

    expect(update).toHaveBeenLastCalledWith('新的昵称', '专注古风短剧与漫剧制作')
    expect(auth.user?.nickname).toBe('新的昵称')
    expect(auth.user?.bio).toBe('专注古风短剧与漫剧制作')
    expect(wrapper.get('h1').text()).toBe('新的昵称')
    expect(wrapper.text()).toContain('专注古风短剧与漫剧制作')
    expect(wrapper.find('[role="dialog"][aria-label="编辑个人资料"]').exists()).toBe(false)

    wrapper.unmount()
    delete document.documentElement.dataset.appTheme
  })

  it('头像上传后同步显示，失败时保留原头像', async () => {
    const pinia = createPinia()
    const auth = useAuthStore(pinia)
    const user = { id: 1, username: 'qiling-avatar', nickname: '小新', avatar_url: '/media/old.png', is_super_admin: false }
    auth.$patch({ enabled: true, token: 't', provider: 'qiling', user })
    vi.spyOn(api, 'me').mockResolvedValue({ data: { user, memberships: [] } } as never)
    const upload = vi
      .spyOn(api, 'uploadAvatar')
      .mockRejectedValueOnce(new Error('上传失败'))
      .mockResolvedValue({ data: { ...user, avatar_url: 'https://media.example/new.png' } } as never)

    const wrapper = mountPage(pinia)
    await flushPromises()
    const input = wrapper.get('input[aria-label="选择头像图片"]')
    const file = new File(['image'], 'avatar.png', { type: 'image/png' })
    Object.defineProperty(input.element, 'files', { configurable: true, value: [file] })
    await input.trigger('change')
    await flushPromises()
    expect(auth.user?.avatar_url).toBe('/media/old.png')

    await input.trigger('change')
    await flushPromises()
    expect(upload).toHaveBeenLastCalledWith(file)
    expect(wrapper.get('.profile-avatar img').attributes('src')).toBe('https://media.example/new.png')
    wrapper.unmount()
  })

  it('上传头像的旧资料响应不会覆盖刚保存的新昵称与简介', async () => {
    const pinia = createPinia()
    const auth = useAuthStore(pinia)
    const user = { id: 1, username: 'qiling-profile', nickname: '微信用户', bio: '', avatar_url: '', is_super_admin: false }
    auth.$patch({ enabled: true, token: 't', user })
    vi.spyOn(api, 'me').mockResolvedValue({ data: { user, memberships: [] } } as never)
    vi.spyOn(api, 'updateProfile').mockResolvedValue({ data: { ...user, nickname: '新昵称', bio: 'AI 导演' } } as never)
    vi.spyOn(api, 'uploadAvatar').mockResolvedValue({ data: { ...user, avatar_url: '/media/new.png' } } as never)

    const wrapper = mountPage(pinia)
    await flushPromises()
    await wrapper.get('[aria-label="修改昵称"]').trigger('click')
    await wrapper.get('input[aria-label="昵称"]').setValue('新昵称')
    await wrapper.get('textarea[aria-label="个人简介"]').setValue('AI 导演')
    await wrapper.get('form[aria-label="编辑个人资料"]').trigger('submit')
    await flushPromises()

    const input = wrapper.get('input[aria-label="选择头像图片"]')
    Object.defineProperty(input.element, 'files', {
      configurable: true,
      value: [new File(['image'], 'avatar.png', { type: 'image/png' })],
    })
    await input.trigger('change')
    await flushPromises()
    expect(auth.user).toMatchObject({ nickname: '新昵称', bio: 'AI 导演', avatar_url: '/media/new.png' })
    wrapper.unmount()
  })

  it('清爽展示昵称、UID、登录邮箱、注册时间与创作额度，剔除内部账号句柄与冗余管理跳转', async () => {
    vi.spyOn(api, 'me').mockResolvedValue({
      data: {
        user: {
          id: 7,
          username: 'admin',
          email: 'alice@studio.cn',
          nickname: '爱丽丝',
          bio: 'AIGC 短剧创作者',
          avatar_url: '',
          is_super_admin: true,
          created_at: '2026-08-01 10:00:00',
        },
        memberships: [
          { team_id: 1, team_name: '甲队', role: 'admin', status: 1, total_cost: '12.500000', team_balance: 88, joined_at: '2026-08-02 09:00:00' },
        ],
        is_super_admin: true,
        total_cost: '12.500000',
      },
    } as never)

    const pinia = createPinia()
    setActivePinia(pinia)
    const store = useAuthStore(pinia)
    store.$patch({
      enabled: true,
      token: 't',
      user: { id: 7, username: 'admin', email: 'alice@studio.cn', nickname: '爱丽丝', bio: 'AIGC 短剧创作者', avatar_url: '', is_super_admin: true },
      memberships: [],
    })

    const wrapper = mountPage(pinia)
    await flushPromises()

    const text = wrapper.text()
    expect(text).toContain('爱丽丝')
    expect(text).toContain('UID 10007')
    expect(text).toContain('alice@studio.cn')
    expect(text).toContain('AIGC 短剧创作者')
    expect(text).toContain('加入于 2026-08-01')
    expect(text).toContain('甲队')
    expect(text).toContain('¥ 88.00')
    expect(text).toContain('¥ 12.50')

    // 严禁暴露 @admin 内部句柄、内部技术说明与杂乱导航按钮群
    expect(text).not.toContain('@admin')
    expect(text).not.toContain('API 平台余额可在模型配置中查看')
    expect(wrapper.find('a[href="/projects"]').exists()).toBe(false)
    expect(wrapper.find('a[href="/members"]').exists()).toBe(false)
    expect(wrapper.find('a[href="/settings"]').exists()).toBe(false)
    expect(wrapper.find('a[href="/teams"]').exists()).toBe(false)
    expect(wrapper.find('a[href="/users"]').exists()).toBe(false)

    // 单一空间用户不渲染「切换空间」按钮或多余的空团队卡片
    expect(wrapper.find('.profile-switch-trigger').exists()).toBe(false)
    expect(wrapper.find('.team-list').exists()).toBe(false)
    // 全页仅保留单一充值按钮，不重复渲染两个充值入口
    expect(wrapper.findAll('.profile-topup-btn').length).toBe(1)
  })

  it('微信扫码模式不渲染密码表单', async () => {
    const pinia = createPinia()
    useAuthStore(pinia).$patch({ provider: 'qiling' })
    const wrapper = mountPage(pinia)
    await flushPromises()
    expect(wrapper.find('[data-action="open-password-modal"]').exists()).toBe(false)
    expect(wrapper.find('input[type="password"]').exists()).toBe(false)
  })

  it('多空间用户支持按需展开空间抽屉并切换当前创作空间', async () => {
    const pinia = createPinia()
    const auth = useAuthStore(pinia)
    const user = { id: 1, username: 'qiling-generated', nickname: '安宁', avatar_url: '', is_super_admin: false }
    auth.$patch({ provider: 'qiling', qilingBound: true, legalReady: true, enabled: true, token: 't', user })
    vi.spyOn(api, 'me').mockResolvedValue({
      code: 0,
      message: '',
      data: {
        user,
        qiling_bound: true,
        is_super_admin: false,
        memberships: [
          { team_id: 1, team_name: '我的团队', role: 'admin', is_owner: true, total_cost: 0, cost_limit: 20, team_balance: 30 },
          { team_id: 2, team_name: '邀请团队', role: 'viewer', total_cost: 7, team_balance: 120 },
          { team_id: 3, team_name: '已停用的团队', role: 'creator', team_status: 0 },
        ],
      },
    })
    const wrapper = mountPage(pinia)
    await flushPromises()

    expect(wrapper.text()).not.toContain('qiling-generated')
    expect(wrapper.get('.profile-workspace-cell').text()).toContain('我的团队')
    expect(wrapper.get('.profile-workspace-cell').text()).toContain('个人空间')
    expect(wrapper.get('.profile-wallet-card').text()).toContain('¥ 30.00')
    expect(wrapper.get('.profile-wallet-card').text()).toContain('¥ 0.00')
    expect(wrapper.get('.profile-wallet-card').text()).toContain('剩余个人配额')
    expect(wrapper.find('.profile-footer a[href="/api/auth/legal/privacy#account-data-requests"]').exists()).toBe(true)

    // 默认折叠空间列表，点击「切换空间 (2)」后展开
    expect(wrapper.find('.profile-workspace-drawer').exists()).toBe(false)
    await wrapper.get('.profile-switch-trigger').trigger('click')
    expect(wrapper.find('.profile-workspace-drawer').exists()).toBe(true)

    const teamListText = wrapper.get('.profile-workspace-drawer .team-list').text()
    expect(teamListText).not.toContain('切换到 我的团队')
    expect(teamListText).toContain('邀请团队')
    expect(teamListText).toContain('已停用的团队')
    expect(wrapper.find('button[aria-label="切换到 已停用的团队"]').exists()).toBe(false)

    // 切换到邀请团队（查看者），自动收起抽屉且隐藏团队余额与账单入口
    await wrapper.get('button[aria-label="切换到 邀请团队"]').trigger('click')
    expect(auth.activeTeamId).toBe(2)
    expect(wrapper.find('.profile-workspace-drawer').exists()).toBe(false)
    expect(wrapper.get('.profile-workspace-cell').text()).toContain('邀请团队')
    expect(wrapper.get('.profile-wallet-card').text()).toContain('¥ 7.00')
    expect(wrapper.get('.profile-wallet-card').text()).not.toContain('¥ 120.00')
    expect(wrapper.find('a[href="/billing"]').exists()).toBe(false)

    // 再次展开可见原「我的团队」
    await wrapper.get('.profile-switch-trigger').trigger('click')
    expect(wrapper.get('.profile-workspace-drawer .team-list').text()).toContain('我的团队')
  })

  it('shows a retryable error instead of an empty team or zero amount when loading fails', async () => {
    const pinia = createPinia()
    const user = { id: 1, username: 'alice', nickname: '爱丽丝', avatar_url: '', is_super_admin: false }
    useAuthStore(pinia).$patch({ enabled: true, token: 't', user })
    const me = vi.spyOn(api, 'me').mockRejectedValueOnce(new Error('offline')).mockResolvedValue({
      code: 0,
      message: '',
      data: { user, memberships: [], is_super_admin: false },
    })
    const wrapper = mountPage(pinia)
    expect(wrapper.get('[role="status"]').text()).toContain('正在加载个人中心')
    await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toContain('个人中心加载失败')
    expect(wrapper.find('.profile-sections').exists()).toBe(false)
    await wrapper.get('[role="alert"] button').trigger('click')
    await flushPromises()
    expect(me).toHaveBeenCalledTimes(2)
    expect(wrapper.get('.profile-workspace-cell').text()).toContain('暂未加入空间')
  })

  it('renders super admin without active workspace cleanly without redundant admin nav soup', async () => {
    const pinia = createPinia()
    const store = useAuthStore(pinia)
    const user = { id: 1, username: 'admin', nickname: '系统超管', avatar_url: '', is_super_admin: true }
    store.$patch({
      enabled: true,
      token: 'token-admin',
      user,
      memberships: [],
      activeTeamId: null,
    })
    vi.spyOn(api, 'me').mockResolvedValue({
      code: 0,
      message: '',
      data: {
        user,
        memberships: [],
        is_super_admin: true,
      },
    })

    const wrapper = mountPage(pinia)
    await flushPromises()

    expect(wrapper.get('.profile-hero').text()).toContain('超级管理员')
    expect(wrapper.get('.profile-workspace-cell').text()).toContain('全平台管理视角')
    expect(wrapper.find('.profile-wallet-card').exists()).toBe(false)
  })

  it('allows super admin to perform team balance top-up via AppModalDialog', async () => {
    localStorage.setItem('novelvids_active_team', '10')
    const pinia = createPinia()
    const store = useAuthStore(pinia)
    const user = { id: 1, username: 'boss', nickname: '系统超管', avatar_url: '', is_super_admin: true }
    store.$patch({
      enabled: true,
      token: 'token-boss',
      user,
      memberships: [{ team_id: 10, team_name: '制作一组', role: 'admin', status: 1, total_cost: 0, team_balance: 100 }],
      activeTeamId: 10,
    })
    const meSpy = vi.spyOn(api, 'me').mockResolvedValue({
      code: 0,
      message: '',
      data: {
        user,
        memberships: [{ team_id: 10, team_name: '制作一组', role: 'admin', status: 1, total_cost: 0, team_balance: 100 }],
        is_super_admin: true,
      },
    })
    const topUpSpy = vi.spyOn(api, 'teamTopUp').mockResolvedValue({
      code: 0,
      message: '',
      data: { team_id: 10, balance: 300 },
    })

    const wrapper = mountPage(pinia)
    await flushPromises()

    const topUpBtn = wrapper.find('.profile-topup-btn')
    expect(topUpBtn.exists()).toBe(true)
    await topUpBtn.trigger('click')

    expect(wrapper.find('[role="dialog"][aria-label="账户余额充值"]').exists()).toBe(true)
    expect(wrapper.get('.profile-topup-team-name').text()).toContain('制作一组')

    const amountInput = wrapper.get('.profile-topup-field input[type="number"]')
    await amountInput.setValue(200)

    await wrapper.get('form.profile-topup-form').trigger('submit.prevent')
    await flushPromises()

    expect(topUpSpy).toHaveBeenCalledWith({
      team_id: 10,
      amount: 200,
      note: '管理端充值',
    })
    expect(meSpy).toHaveBeenCalled()
    expect(wrapper.find('[role="dialog"][aria-label="账户余额充值"]').exists()).toBe(false)
  })

  it.each([null, '100.02'])('shows WeChat top-up with payable amount %s', async (payable) => {
    localStorage.setItem('novelvids_active_team', '10')
    const pinia = createPinia()
    const store = useAuthStore(pinia)
    const user = { id: 2, username: 'editor', nickname: '创作者管理', avatar_url: '', is_super_admin: false }
    store.$patch({
      enabled: true,
      token: 'token-editor',
      user,
      memberships: [{ team_id: 10, team_name: '短剧二组', role: 'admin', status: 1, total_cost: 0, team_balance: 50 }],
      activeTeamId: 10,
    })
    vi.spyOn(api, 'me').mockResolvedValue({
      code: 0,
      message: '',
      data: {
        user,
        memberships: [{ team_id: 10, team_name: '短剧二组', role: 'admin', status: 1, total_cost: 0, team_balance: 50 }],
        is_super_admin: false,
      },
    })
    const rechargeSpy = vi.spyOn(api, 'createRechargeOrder').mockResolvedValue({
      code: 0,
      message: '',
      data: {
        id: 1,
        out_trade_no: 'REC_TEST_123',
        team_id: 10,
        amount: 100,
        status: 'pending',
        payment_method: payable ? 'mapay_wxpay' : 'wechat_native',
        payable_amount: payable,
        code_url: 'weixin://wxpay/bizpayurl?pr=mock_123',
        created_at: new Date().toISOString(),
      },
    })

    const wrapper = mountPage(pinia)
    await flushPromises()

    const topUpBtn = wrapper.find('.profile-topup-btn')
    expect(topUpBtn.exists()).toBe(true)
    await topUpBtn.trigger('click')

    expect(wrapper.find('[role="dialog"][aria-label="账户余额充值"]').exists()).toBe(true)
    expect(wrapper.find('form.profile-topup-form').exists()).toBe(true)

    const amountInput = wrapper.get('.profile-topup-field input[type="number"]')
    await amountInput.setValue(100)
    await wrapper.get('form.profile-topup-form').trigger('submit.prevent')
    await flushPromises()

    expect(rechargeSpy).toHaveBeenCalledWith({
      team_id: 10,
      amount: 100,
      note: '微信支付充值',
    })
    expect(wrapper.find('.profile-qrcode-box').exists()).toBe(true)
    expect(wrapper.get('.profile-qrcode-order-no').text()).toContain('REC_TEST_123')
    expect(wrapper.get('.profile-qrcode-amount').text()).toContain(payable ?? '100.00')
    expect(wrapper.text().includes('到账 ¥100.00')).toBe(!!payable)
    wrapper.unmount()
  })

  it('supports modal password change and logout in password mode', async () => {
    const pinia = createPinia()
    const store = useAuthStore(pinia)
    const user = { id: 1, username: 'bob', nickname: '鲍勃', avatar_url: '', is_super_admin: false }
    store.$patch({
      enabled: true,
      token: 'token-bob',
      provider: 'password',
      user,
      memberships: [{ team_id: 1, team_name: '测试队', role: 'admin', status: 1, total_cost: 0 }],
      activeTeamId: 1,
    })
    vi.spyOn(api, 'me').mockResolvedValue({
      code: 0,
      message: '',
      data: {
        user,
        memberships: [{ team_id: 1, team_name: '测试队', role: 'admin', status: 1, total_cost: 0 }],
        is_super_admin: false,
      },
    })
    const changePasswordSpy = vi.spyOn(api, 'changePassword').mockResolvedValue({ code: 0, message: 'ok', data: null } as never)
    const logoutSpy = vi.spyOn(api, 'logout').mockResolvedValue({ code: 0, message: 'ok', data: null } as never)

    const wrapper = mountPage(pinia)
    await flushPromises()

    // 默认不裸露改密输入框，点击「修改密码」打开弹窗
    expect(wrapper.find('input[type="password"]').exists()).toBe(false)
    await wrapper.get('[data-action="open-password-modal"]').trigger('click')
    expect(wrapper.find('[role="dialog"][aria-label="修改登录密码"]').exists()).toBe(true)

    const inputs = wrapper.findAll('input[type="password"]')
    expect(inputs.length).toBe(3)
    await inputs[0].setValue('oldpass123')
    await inputs[1].setValue('newpass1234')
    await inputs[2].setValue('newpass1234')

    await wrapper.get('form[aria-label="修改登录密码"]').trigger('submit')
    await flushPromises()
    expect(changePasswordSpy).toHaveBeenCalledWith('oldpass123', 'newpass1234')
    expect(wrapper.find('[role="dialog"][aria-label="修改登录密码"]').exists()).toBe(false)

    // 检查退出登录
    const logoutBtn = wrapper.find('.profile-logout')
    expect(logoutBtn.exists()).toBe(true)
    await logoutBtn.trigger('click')
    await flushPromises()
    expect(logoutSpy).toHaveBeenCalled()
  })
})
