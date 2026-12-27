import { beforeEach, describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import App from './App.vue'
import { useAuthStore } from '@/features/auth/authStore'
import { setLocale } from '@/i18n'

function mountApp(pinia: Pinia) {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/', component: { template: '<div>home</div>' } },
      { path: '/projects', component: { template: '<div>projects</div>' } },
    ],
  })
  return mount(App, {
    global: {
      plugins: [pinia, router],
      stubs: { RouterView: { template: '<div />' } },
    },
  })
}

function setupStore(patch: Record<string, unknown>): Pinia {
  const pinia = createPinia()
  setActivePinia(pinia)
  const store = useAuthStore(pinia)
  store.$patch(patch)
  return pinia
}

describe('App 侧边栏团队选择器与用户入口', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    localStorage.clear()
  })

  it.each(['admin', 'creator', 'viewer'])('开放平台模型配置入口仅超管可见，当前团队角色为 %s', role => {
    const pinia = setupStore({enabled:true, ready:true, token:'t', deploymentRole:'platform',
      user:{id:9, username:'user', nickname:'用户', is_super_admin:false},
      memberships:[{team_id:1,team_name:'团队',role}], activeTeamId:1})
    const wrapper = mountApp(pinia)
    expect(wrapper.find('a[href$="/settings"]').exists()).toBe(false)
    expect(wrapper.find('a[href$="/projects"]').exists()).toBe(false)
    useAuthStore(pinia).user!.is_super_admin = true
    return wrapper.vm.$nextTick().then(() => {
      expect(wrapper.find('a[href$="/settings"]').exists()).toBe(true)
      wrapper.unmount()
    })
  })

  it('translates all shared navigation when switching languages in place', async () => {
    const wrapper = mountApp(setupStore({ enabled: true, ready: true, token: 't',
      user: { id: 1, username: 'admin', nickname: '保留用户昵称', is_super_admin: true },
      memberships: [], activeTeamId: null }))
    setLocale('en')
    await wrapper.vm.$nextTick()
    expect(wrapper.get('a[href="/projects"]').text()).toBe('My creations')
    expect(wrapper.get('a[href="/orders"]').text()).toBe('Order management')
    expect(wrapper.get('nav').text()).not.toMatch(/[\u4e00-\u9fff]/)
    expect(wrapper.get('.app-user-name').text()).toBe('保留用户昵称')
    setLocale('zh')
    await wrapper.vm.$nextTick()
    expect(wrapper.get('a[href="/projects"]').text()).toBe('我的创作')
    wrapper.unmount()
  })

  it('侧边栏同步展示新头像，图片失败时回退到昵称首字', async () => {
    const pinia = setupStore({enabled:true,ready:true,token:'t',
      user:{id:1,username:'user',nickname:'小新',avatar_url:'/media/avatar.png',is_super_admin:false},
      memberships:[{team_id:1,team_name:'团队',role:'creator'}],activeTeamId:1})
    const wrapper = mountApp(pinia)
    expect(wrapper.get('.app-user-avatar img').attributes('src')).toBe('/media/avatar.png')
    await wrapper.get('.app-user-avatar img').trigger('error')
    expect(wrapper.get('.app-user-avatar').text()).toBe('小')
    useAuthStore(pinia).user!.avatar_url='/media/new.png'
    await wrapper.vm.$nextTick()
    expect(wrapper.get('.app-user-avatar img').attributes('src')).toBe('/media/new.png')
    wrapper.unmount()
  })

  it('vanilla（未开启登录）时不显示团队选择器，在顶部栏保留语言与外观按钮', () => {
    const wrapper = mountApp(setupStore({ enabled: false, ready: true }))
    expect(wrapper.find('.app-team-selector').exists()).toBe(false)
    expect(wrapper.find('.app-user-block').exists()).toBe(false)
    expect(wrapper.find('.app-sidebar .app-theme-toggle').exists()).toBe(false)
    expect(wrapper.find('.app-topbar .app-theme-toggle.is-topbar').exists()).toBe(true)
  })

  it('多团队成员的登录用户在 Logo 下方显示团队选择器', async () => {
    const pinia = setupStore({
      enabled: true,
      token: 't',
      user: { id: 1, username: 'u', nickname: '小爱', avatar_url: '', is_super_admin: false },
      memberships: [
        { team_id: 1, team_name: '甲队', role: 'admin' },
        { team_id: 2, team_name: '乙队', role: 'creator' },
      ],
      activeTeamId: 2,
    })
    const wrapper = mountApp(pinia)
    const trigger = wrapper.get('button[aria-label="切换团队"]')
    expect(trigger.text()).toBe('乙队')
    expect(wrapper.find('select').exists()).toBe(false)
    wrapper.get('.app-team-selector').element.getBoundingClientRect = () => new DOMRect(10, 50, 172, 34)
    await trigger.trigger('click')
    const menu = document.querySelector<HTMLElement>('[role="listbox"][aria-label="切换团队"]')!
    expect(menu.style.width).toBe('172px')
    const options = Array.from(document.querySelectorAll('[role="listbox"][aria-label="切换团队"] [role="option"]'))
    expect(options.map(option => option.textContent?.trim())).toEqual(['甲队', '乙队'])
    expect(options[1]?.getAttribute('aria-selected')).toBe('true')
  })

  it('超管（不属于任何团队）显示平台管理员标识', () => {
    const wrapper = mountApp(setupStore({
      enabled: true,
      token: 't',
      user: { id: 9, username: 'boss', nickname: '', avatar_url: '', is_super_admin: true },
      memberships: [],
      activeTeamId: null,
    }))
    expect(wrapper.find('.app-team-selector--super').text()).toContain('平台管理员')
    expect(wrapper.find('button[aria-label="切换团队"]').exists()).toBe(false)
  })

  it.each(['light', 'dark'])('超管在普通成员团队中隐藏无权进入的管理入口（%s）', async theme => {
    document.documentElement.dataset.appTheme = theme
    const pinia = setupStore({
      enabled: true, ready: true, token: 't',
      user: { id: 9, username: 'boss', nickname: '', avatar_url: '', is_super_admin: true },
      memberships: [{ team_id: 1, team_name: '成员团队', role: 'creator' }], activeTeamId: 1,
    })
    const wrapper = mountApp(pinia)
    for (const path of ['/settings', '/teams', '/users', '/members']) {
      expect(wrapper.find(`a[href$="${path}"]`).exists()).toBe(false)
    }
    const auth = useAuthStore(pinia)
    auth.setActiveTeam(null)
    await wrapper.vm.$nextTick()
    for (const path of ['/settings', '/teams', '/users']) {
      expect(wrapper.find(`a[href$="${path}"]`).exists()).toBe(true)
    }
    wrapper.unmount()
    delete document.documentElement.dataset.appTheme
  })

  it('登录态下用户入口、余额与语言外观统一移至顶部栏并支持展开下拉菜单，释放侧边栏高度', async () => {
    const wrapper = mountApp(setupStore({
      enabled: true,
      token: 't',
      user: { id: 1, username: 'u', nickname: '小爱', avatar_url: '', is_super_admin: false },
      memberships: [{ team_id: 1, team_name: '甲队', role: 'admin', team_balance: '88.00' }],
      activeTeamId: 1,
    }))
    expect(wrapper.find('.app-sidebar .app-user-block').exists()).toBe(false)
    expect(wrapper.find('.app-sidebar .app-sidebar-preferences').exists()).toBe(false)
    const userLink = wrapper.find('.app-topbar .app-user-block')
    expect(userLink.exists()).toBe(true)
    expect(userLink.attributes('href')).toContain('/profile')
    expect(userLink.text()).toContain('小爱')
    expect(wrapper.find('.app-topbar .app-theme-toggle.is-topbar').exists()).toBe(true)

    await wrapper.get('[data-test="topbar-user-menu-toggle"]').trigger('click')
    expect(wrapper.get('.app-topbar__dropdown').text()).toContain('个人中心')
    expect(wrapper.get('.app-topbar__dropdown').text()).toContain('退出登录')
    wrapper.unmount()
  })
})

  it('左下角用户入口按角色显示限额或余额', async () => {
    // 团队管理员 → 团队余额
    let wrapper = mountApp(setupStore({
      enabled: true,
      token: 't',
      user: { id: 1, username: 'boss', nickname: '', avatar_url: '', is_super_admin: false },
      memberships: [{ team_id: 1, team_name: '甲队', role: 'admin', team_balance: '123.45' }],
      activeTeamId: 1,
    }))
    expect(wrapper.find('.app-user-wallet').text()).toBe('余额 ¥123.45')

    // 创作者有限额 → 显示限额
    wrapper = mountApp(setupStore({
      enabled: true,
      token: 't',
      user: { id: 2, username: 'c', nickname: '', avatar_url: '', is_super_admin: false },
      memberships: [{ team_id: 1, team_name: '甲队', role: 'creator', cost_limit: '50', team_balance: '999' }],
      activeTeamId: 1,
    }))
    expect(wrapper.find('.app-user-wallet').text()).toBe('限额 ¥50.00')

    // 创作者不限 → 显示团队余额
    wrapper = mountApp(setupStore({
      enabled: true,
      token: 't',
      user: { id: 3, username: 'c2', nickname: '', avatar_url: '', is_super_admin: false },
      memberships: [{ team_id: 1, team_name: '甲队', role: 'viewer', cost_limit: null, team_balance: '88' }],
      activeTeamId: 1,
    }))
    expect(wrapper.find('.app-user-wallet').text()).toBe('余额 ¥88.00')

    // 超管不显示
    wrapper = mountApp(setupStore({
      enabled: true,
      token: 't',
      user: { id: 9, username: 'boss', nickname: '', avatar_url: '', is_super_admin: true },
      memberships: [],
      activeTeamId: null,
    }))
    expect(wrapper.find('.app-user-wallet').exists()).toBe(false)
  })

it.each(['light', 'dark'])('keeps update-banner space out of fullscreen workspaces (%s)', async theme => {
  document.documentElement.dataset.appTheme = theme
  const pinia = setupStore({ enabled: false, ready: true, deploymentRole: 'studio' })
  const router = createRouter({ history: createMemoryHistory(), routes: [
    { path: '/projects', component: { template: '<div>Projects</div>' } },
    { path: '/workspace', meta: { fullscreen: true }, component: { template: '<div>Workspace</div>' } },
  ] })
  await router.push('/projects')
  const wrapper = mount(App, { global: { plugins: [pinia, router], stubs: {
    StudioReleaseBanner: { template: '<div data-test="release-banner">Update available</div>' },
  } } })
  try {
    expect(wrapper.find('[data-test="release-banner"]').exists()).toBe(true)
    await router.push('/workspace')
    await wrapper.vm.$nextTick()
    expect(wrapper.find('[data-test="release-banner"]').exists()).toBe(false)
    expect(wrapper.get('.app-content').classes()).toContain('is-fullscreen')
    await router.push('/projects')
    await wrapper.vm.$nextTick()
    expect(wrapper.find('[data-test="release-banner"]').exists()).toBe(true)
  } finally {
    wrapper.unmount()
    delete document.documentElement.dataset.appTheme
  }
})

it('在创作导航中提供「视频编辑」入口放在重制工坊下方', () => {
  const wrapper = mountApp(setupStore({ enabled: false, ready: true }))
  const links = wrapper.findAll('[aria-labelledby="creation-nav-title"] .app-nav-item')
  expect(links.map(link => [link.text(), link.attributes('href')])).toEqual([
    ['短剧制作', '/create/short-drama'],
    ['重制工坊', '/create/remake'],
    ['视频编辑', '/create/video-edit'],
    ['短剧出海', '/create/drama-translation'],
  ])
  wrapper.unmount()
})

it.each(['admin', 'creator', 'viewer'] as const)('系统设置移至「管理」分组且对非超管角色（%s）完全隐藏', async role => {
  const pinia = setupStore({
    enabled: true,
    ready: true,
    token: 't',
    deploymentRole: 'studio',
    user: { id: 10, username: 'team_user', nickname: '普通成员', avatar_url: '', is_super_admin: false },
    memberships: [{ team_id: 1, team_name: '测试团队', role }],
    activeTeamId: 1,
  })
  const wrapper = mountApp(pinia)
  expect(wrapper.find('[aria-labelledby="personal-nav-title"] a[href$="/settings"]').exists()).toBe(false)
  expect(wrapper.find('[aria-labelledby="admin-nav-title"] a[href$="/settings"]').exists()).toBe(false)

  // 升为超管并在管理团队中时，系统设置仅出现在「管理」分组，不出现在「我的」分组
  const store = useAuthStore(pinia)
  store.user!.is_super_admin = true
  store.memberships = [{ team_id: 1, team_name: '测试团队', role: 'admin' }]
  await wrapper.vm.$nextTick()
  expect(wrapper.find('[aria-labelledby="personal-nav-title"] a[href$="/settings"]').exists()).toBe(false)
  expect(wrapper.find('[aria-labelledby="admin-nav-title"] a[href$="/settings"]').exists()).toBe(true)
  wrapper.unmount()
})

it('关闭允许团队自配模型后，非超管团队管理员隐藏侧边栏「模型配置」，超管仍可见', async () => {
  const { siteSettings } = await import('@/features/system/siteSettingsStore')
  siteSettings.data = { team_model_config_enabled: false } as never
  const pinia = setupStore({
    enabled: true,
    ready: true,
    token: 't',
    deploymentRole: 'studio',
    user: { id: 12, username: 'team_admin', nickname: '团队长', avatar_url: '', is_super_admin: false },
    memberships: [{ team_id: 2, team_name: '分队', role: 'admin' }],
    activeTeamId: 2,
  })
  const wrapper = mountApp(pinia)
  try {
    expect(wrapper.find('[aria-labelledby="personal-nav-title"] a[href$="/models"]').exists()).toBe(false)
    const store = useAuthStore(pinia)
    store.user!.is_super_admin = true
    await wrapper.vm.$nextTick()
    expect(wrapper.find('[aria-labelledby="personal-nav-title"] a[href$="/models"]').exists()).toBe(true)
  } finally {
    wrapper.unmount()
    siteSettings.data = null
  }
})
