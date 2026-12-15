import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import MembersPage from './MembersPage.vue'
import { api } from '@/api'
import { useAuthStore } from '@/features/auth/authStore'

function mountPage(pinia: Pinia) {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ path: '/members', component: MembersPage }],
  })
  return mount(MembersPage, { global: { plugins: [pinia, router] } })
}

function setupStore() {
  const pinia = createPinia()
  setActivePinia(pinia)
  const store = useAuthStore(pinia)
  store.$patch({
    enabled: true,
    user: { id: 1, username: 'admin', nickname: '管理员', avatar_url: '', is_super_admin: false },
    memberships: [{ team_id: 9, team_name: 'A队', role: 'admin' }],
    activeTeamId: 9,
  })
  return pinia
}

describe('MembersPage', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.restoreAllMocks()
  })

  it('renders members with cost/limit columns and no creation form', async () => {
    vi.spyOn(api, 'teamMembers').mockResolvedValue({
      data: {
        items: [
          { user_id: 2, username: 'bob', nickname: '鲍勃', role: 'creator', status: 1, total_cost: '12.340000', cost_limit: '100.000000' },
        ],
        pagination: { total: 1, page: 1, page_size: 20, pages: 1 },
      },
    } as never)

    const wrapper = mountPage(setupStore())
    await flushPromises()
    expect(wrapper.text()).toContain('bob')
    expect(wrapper.text()).toContain('12.34')
    expect(wrapper.text()).toContain('100.00')
    expect(wrapper.text()).toContain('邀请成员')
    expect(wrapper.text()).not.toContain('创建成员')
  })

  it('creates invite link with selected role', async () => {
    vi.spyOn(api, 'teamMembers').mockResolvedValue({
      data: { items: [], pagination: { total: 0, page: 1, page_size: 20, pages: 0 } },
    } as never)
    vi.spyOn(api, 'createTeamInvite').mockResolvedValue({
      data: { token: 'invite-token-1', team_id: 9, team_name: 'A队', role: 'viewer', expires_at: '' },
    } as never)

    const wrapper = mountPage(setupStore())
    await flushPromises()

    await wrapper.get('button[aria-label="邀请角色"]').trigger('click')
    const options = [...document.querySelectorAll<HTMLButtonElement>('[role="listbox"][aria-label="邀请角色"] [role="option"]')]
    options.find(option => option.textContent?.trim() === '查看者')!.click()
    const buttons = wrapper.findAll('button')
    const inviteButton = buttons.find(button => button.text().includes('生成邀请链接'))
    expect(inviteButton).toBeTruthy()
    await inviteButton!.trigger('click')
    await flushPromises()

    expect(api.createTeamInvite).toHaveBeenCalledWith('viewer', 9)
    const linkInput = wrapper.find('.invite-link-row input').element as HTMLInputElement
    expect(linkInput.value).toContain('invite-token-1')
  })

  it('disables member and sets limit via modal dialog', async () => {
    vi.spyOn(api, 'teamMembers').mockResolvedValue({
      data: {
        items: [{ user_id: 2, username: 'bob', nickname: '鲍勃', role: 'creator', status: 1, total_cost: '0.000000', cost_limit: null }],
        pagination: { total: 1, page: 1, page_size: 20, pages: 1 },
      },
    } as never)
    vi.spyOn(api, 'updateTeamMember').mockResolvedValue({ data: {} } as never)
    vi.spyOn(api, 'setTeamMemberLimit').mockResolvedValue({ data: {} } as never)

    const wrapper = mountPage(setupStore())
    await flushPromises()

    const buttons = wrapper.findAll('button')
    const disableButton = buttons.find(button => button.text() === '禁用')
    await disableButton!.trigger('click')
    await flushPromises()
    expect(api.updateTeamMember).toHaveBeenCalledWith(2, { status: 0 }, 9)

    const limitButton = wrapper.findAll('button').find(button => button.text() === '限额')
    await limitButton!.trigger('click')
    await flushPromises()

    const preset50 = wrapper.findAll('.preset-pill').find(button => button.text() === '¥50')
    expect(preset50).toBeDefined()
    await preset50!.trigger('click')
    await wrapper.get('.dialog-card').trigger('submit')
    await flushPromises()
    expect(api.setTeamMemberLimit).toHaveBeenCalledWith(2, 50, 9)
  })

  it('shows member limit warning and disables invite button when limit reached', async () => {
    vi.spyOn(api, 'teamMembers').mockResolvedValue({
      data: {
        items: [
          { user_id: 1, username: 'u1', nickname: '', role: 'admin', status: 1, total_cost: 0, cost_limit: null },
          { user_id: 2, username: 'u2', nickname: '', role: 'creator', status: 1, total_cost: 0, cost_limit: null },
          { user_id: 3, username: 'u3', nickname: '', role: 'viewer', status: 1, total_cost: 0, cost_limit: null },
        ],
        pagination: { total: 3, page: 1, page_size: 20, pages: 1 },
        member_limit: 3,
      },
    } as never)

    const wrapper = mountPage(setupStore())
    await flushPromises()

    expect(wrapper.text()).toContain('上限 3 人')
    expect(wrapper.text()).toContain('当前成员：3 / 3 人')
    expect(wrapper.text()).toContain('当前团队人数已达上限（3 人），新成员将无法加入。如需扩容，请联系平台超级管理员。')
    expect(wrapper.text()).toContain('如需扩容人员上限，请联系平台超级管理员')

    const inviteBtn = wrapper.findAll('button').find(b => b.text().includes('生成邀请链接'))
    expect(inviteBtn).toBeDefined()
    expect(inviteBtn!.attributes('disabled')).toBeDefined()
  })

  it('allows superadmin to edit team member limit', async () => {
    vi.spyOn(api, 'teams').mockResolvedValue({
      data: {
        items: [{ id: 9, name: 'A队', balance: 0, model_config_source: 'official', status: 1, member_limit: 3, member_count: 1 }],
        pagination: { total: 1, page: 1, page_size: 20, pages: 1 },
      },
    } as never)
    vi.spyOn(api, 'teamMembers').mockResolvedValue({
      data: {
        items: [{ user_id: 1, username: 'u1', nickname: '', role: 'admin', status: 1, total_cost: 0, cost_limit: null }],
        pagination: { total: 1, page: 1, page_size: 20, pages: 1 },
        member_limit: 3,
      },
    } as never)
    const updateTeamMock = vi.spyOn(api, 'updateTeam').mockResolvedValue({ data: {} } as never)

    const pinia = createPinia()
    setActivePinia(pinia)
    const superStore = useAuthStore(pinia)
    superStore.$patch({
      enabled: true,
      user: { id: 99, username: 'super', nickname: '', avatar_url: '', is_super_admin: true },
      memberships: [],
      activeTeamId: null,
    })

    const wrapper = mountPage(pinia)
    await flushPromises()

    const editLimitBtn = wrapper.findAll('button').find(b => b.text() === '修改上限')
    expect(editLimitBtn).toBeDefined()
    await editLimitBtn!.trigger('click')
    await flushPromises()

    await wrapper.get('.dialog-card input[type="number"]').setValue('10')
    await wrapper.get('.dialog-card').trigger('submit')
    await flushPromises()

    expect(updateTeamMock).toHaveBeenCalledWith(9, { member_limit: 10 })
  })
})


describe('MembersPage 翻页', () => {
  it('大成员量时按页加载并可翻页', async () => {
    const items = Array.from({ length: 25 }, (_, index) => ({
      user_id: index + 1,
      username: `u${index + 1}`,
      nickname: '',
      role: 'creator',
      status: 1,
      total_cost: '0.000000',
      cost_limit: null,
    }))
    const mock = vi.spyOn(api, 'teamMembers').mockImplementation(async (page = 1) => ({
      data: {
        items: page === 1 ? items.slice(0, 20) : items.slice(20),
        pagination: { total: 25, page, page_size: 20, pages: 2 },
      },
    }) as never)

    const wrapper = mountPage(setupStore())
    await flushPromises()
    expect(wrapper.text()).toContain('成员列表（25）')
    expect(wrapper.text()).toContain('共 25 条')
    expect(wrapper.findAll('tbody tr')).toHaveLength(20)

    const nextButton = wrapper.findAll('.app-pagination button').find(button => button.text() === '下一页')
    await nextButton!.trigger('click')
    await flushPromises()
    expect(mock).toHaveBeenCalledWith(2, 20, 9)
    expect(wrapper.findAll('tbody tr')).toHaveLength(5)
  })
})


describe('MembersPage 本人行不可操作', () => {
  it('管理员本人行禁用操作按钮并显示本人标识', async () => {
    vi.spyOn(api, 'teamMembers').mockResolvedValue({
      data: {
        items: [
          { user_id: 1, username: 'admin', nickname: '管理员', role: 'admin', status: 1, total_cost: '0.000000', cost_limit: null },
          { user_id: 2, username: 'bob', nickname: '鲍勃', role: 'creator', status: 1, total_cost: '0.000000', cost_limit: null },
        ],
        pagination: { total: 2, page: 1, page_size: 20, pages: 1 },
      },
    } as never)

    // setupStore 里 admin 用户 id=1
    const wrapper = mountPage(setupStore())
    await flushPromises()

    const rows = wrapper.findAll('tbody tr')
    expect(rows).toHaveLength(2)
    expect(rows[0].text()).toContain('本人')
    expect(rows[0].text()).toContain('不可操作本人')
    expect(rows[0].get('button[aria-label="角色 · admin"]').attributes('disabled')).toBeDefined()
    expect(rows[0].findAll('button:not(:disabled)')).toHaveLength(0)
    expect(rows[1].findAll('button').length).toBeGreaterThan(0)
  })

  it('super admin who also belongs to a team still sees team switcher and ?team_id target', async () => {
    vi.spyOn(api, 'teams').mockResolvedValue({
      data: {
        items: [
          { id: 1, name: '测试的团队', balance: 100, model_config_source: 'official', status: 1, member_limit: 3, member_count: 1 },
          { id: 4, name: 'Yue的团队', balance: 50, model_config_source: 'official', status: 1, member_limit: 10, member_count: 2 },
        ],
        pagination: { total: 2, page: 1, page_size: 20, pages: 1 },
      },
    } as never)
    const membersSpy = vi.spyOn(api, 'teamMembers').mockResolvedValue({
      data: {
        items: [{ user_id: 2, username: 'yue', nickname: 'Yue', role: 'admin', status: 1, total_cost: 0, cost_limit: null }],
        pagination: { total: 1, page: 1, page_size: 20, pages: 1 },
        member_limit: 10,
      },
    } as never)

    const pinia = createPinia()
    setActivePinia(pinia)
    const store = useAuthStore(pinia)
    store.$patch({
      enabled: true,
      user: { id: 1, username: 'admin', nickname: '安宁', avatar_url: '', is_super_admin: true },
      memberships: [{ team_id: 1, team_name: '测试的团队', role: 'admin' }],
      activeTeamId: 1,
    })
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/members', component: MembersPage }],
    })
    await router.push('/members?team_id=4')
    await router.isReady()

    const wrapper = mount(MembersPage, { global: { plugins: [pinia, router] } })
    await flushPromises()

    expect(membersSpy).toHaveBeenCalledWith(1, 20, 4)
    expect(wrapper.findAll('button').some(b => b.text() === '修改上限')).toBe(true)
    expect(wrapper.text()).not.toContain('如需扩容人员上限，请联系平台超级管理员')
    wrapper.unmount()
  })
})
