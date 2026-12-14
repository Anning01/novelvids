import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import { useAuthStore } from '@/features/auth/authStore'
import { appConfirmState, resolveAppConfirm } from '@/shared/confirmDialog'
import UsersPage from './UsersPage.vue'
import { api } from '@/api'

function mountPage() {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ path: '/users', component: UsersPage }],
  })
  return mount(UsersPage, { global: { plugins: [createPinia(), router] } })
}

describe('UsersPage 用户管理', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.restoreAllMocks()
  })

  it.each(['light', 'dark'])('缩写长用户名并保留完整悬停内容（%s）', async theme => {
    document.documentElement.dataset.appTheme = theme
    const username = 'qiling-e759aa74b30d486f842f0d9e9a0334c7'
    vi.spyOn(api,'userStats').mockResolvedValue({data:{user_count:1,user_total_cost:0,team_count:1,team_balance_total:0}} as never)
    vi.spyOn(api,'users').mockResolvedValue({data:{items:[{id:10,username,nickname:'小新（旧账号已停用）',is_super_admin:false,status:0,created_at:'2026-11-08 17:14:00',total_cost:0,team_count:1}],pagination:{total:1,page:1,page_size:20,pages:1}}} as never)
    const wrapper = mountPage()
    await flushPromises()
    const cells = wrapper.get('tbody tr').findAll('td')
    expect(cells[0]!.text()).toBe('qiling-e759aa…0334c7')
    expect(cells[0]!.attributes('title')).toBe(username)
    expect(cells[1]!.get('.nickname-text').attributes('title')).toBe('小新（旧账号已停用）')
    expect(cells[4]!.text()).toBe('2026-11-08 17:14:00')
    expect(wrapper.get('[aria-label="用户列表"]').attributes('tabindex')).toBe('0')
    wrapper.unmount()
    delete document.documentElement.dataset.appTheme
  })

  it('顶部展示四项统计', async () => {
    vi.spyOn(api, 'userStats').mockResolvedValue({
      data: { user_count: 12, user_total_cost: 345.67, team_count: 3, team_balance_total: 1200.5 },
    } as never)
    vi.spyOn(api, 'users').mockResolvedValue({
      data: { items: [], pagination: { total: 0, page: 1, page_size: 100, pages: 0 } },
    } as never)

    const wrapper = mountPage()
    await flushPromises()

    expect(wrapper.text()).toContain('用户总数')
    expect(wrapper.text()).toContain('12')
    expect(wrapper.text()).toContain('345.67')
    expect(wrapper.text()).toContain('用户总消耗金额')
    expect(wrapper.text()).toContain('团队总数')
    expect(wrapper.text()).toContain('1200.50')
    expect(wrapper.text()).toContain('团队未消耗总金额')
  })

  it('渲染用户列表并支持禁用登录与删除', async () => {
    vi.spyOn(api, 'userStats').mockResolvedValue({
      data: { user_count: 0, user_total_cost: 0, team_count: 0, team_balance_total: 0 },
    } as never)
    vi.spyOn(api, 'users').mockResolvedValue({
      data: {
        items: [
          { id: 2, username: 'alice', nickname: '爱丽丝', is_super_admin: false, status: 1, created_at: '2026-08-01 10:00:00', total_cost: '5.000000', team_count: 1 },
        ],
        pagination: { total: 1, page: 1, page_size: 100, pages: 1 },
      },
    } as never)
    vi.spyOn(api, 'updateUser').mockResolvedValue({ data: {} } as never)
    vi.spyOn(api, 'deleteUser').mockResolvedValue({ data: null } as never)

    const wrapper = mountPage()
    await flushPromises()

    expect(wrapper.text()).toContain('alice')
    expect(wrapper.text()).toContain('5.00')

    const disableButton = wrapper.findAll('button').find(button => button.text() === '禁用登录')
    await disableButton!.trigger('click')
    await flushPromises()
    expect(api.updateUser).toHaveBeenCalledWith(2, { status: 0 })

    const deleteButton = wrapper.findAll('button').find(button => button.text() === '删除')
    await deleteButton!.trigger('click')
    expect(appConfirmState.open).toBe(true)
    resolveAppConfirm(true)
    await flushPromises()
    expect(api.deleteUser).toHaveBeenCalledWith(2)
  })

  it('has no password account creation entry', async () => {
    const pinia = createPinia()
    useAuthStore(pinia).$patch({ provider: 'qiling' })
    const wrapper = mount(UsersPage, { global: { plugins: [pinia] } })
    expect(wrapper.text()).not.toContain('创建用户')
    expect(wrapper.find('input[type="password"]').exists()).toBe(false)
  })
})

it('requires explicit confirmation of named teams before deleting their owner', async () => {
  vi.spyOn(api, 'userStats').mockResolvedValue({data: {user_count: 1, team_count: 1}} as never)
  vi.spyOn(api, 'users').mockResolvedValue({data: {items: [{
    id: 7, username: 'owner', nickname: '团队所有人', status: 1, team_count: 1,
    owned_teams: [{id: 8, name: '保留作品', balance: '25.5'}],
  }], pagination: {total: 1}}} as never)
  const remove = vi.spyOn(api, 'deleteUser').mockResolvedValue({data: null} as never)
  const wrapper = mountPage()
  await flushPromises()
  const button = wrapper.findAll('button').find(item => item.text() === '删除')!
  await button.trigger('click')
  expect(appConfirmState.details).toContain('「保留作品」 · 余额 ¥25.5')
  resolveAppConfirm(false)
  await flushPromises()
  expect(remove).not.toHaveBeenCalled()
  await button.trigger('click')
  resolveAppConfirm(true)
  await flushPromises()
  expect(remove).toHaveBeenCalledWith(7, [8])
  wrapper.unmount()
})

it('edits user nickname through modal dialog', async () => {
  vi.spyOn(api, 'userStats').mockResolvedValue({ data: { user_count: 1, user_total_cost: 0, team_count: 0, team_balance_total: 0 } } as never)
  vi.spyOn(api, 'users').mockResolvedValue({
    data: {
      items: [{ id: 5, username: 'creator5', nickname: '旧昵称', is_super_admin: false, status: 1, created_at: '2026-09-01 12:00:00', total_cost: 0, team_count: 0 }],
      pagination: { total: 1, page: 1, page_size: 20, pages: 1 },
    },
  } as never)
  const patchSpy = vi.spyOn(api, 'updateUser').mockResolvedValue({ data: {} } as never)

  const wrapper = mountPage()
  await flushPromises()

  const editBtn = wrapper.findAll('button').find(b => b.text() === '编辑')
  expect(editBtn).toBeDefined()
  await editBtn!.trigger('click')
  await flushPromises()

  await wrapper.get('.dialog-card input[type="text"]').setValue('新导演昵称')
  await wrapper.get('.dialog-card').trigger('submit')
  await flushPromises()

  expect(patchSpy).toHaveBeenCalledWith(5, { nickname: '新导演昵称' })
  wrapper.unmount()
})
