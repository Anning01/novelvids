import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import TeamsPage from './TeamsPage.vue'
import { api } from '@/api'
import { resolveAppConfirm } from '@/shared/confirmDialog'

function mountPage() {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ path: '/teams', component: TeamsPage }],
  })
  return mount(TeamsPage, { global: { plugins: [createPinia(), router] } })
}

describe('TeamsPage', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.restoreAllMocks()
  })

  it('renders teams with member limit and overdraft highlight', async () => {
    vi.spyOn(api, 'teams').mockResolvedValue({
      data: {
        items: [
          { id: 1, name: '健康队', balance: 12.5, model_config_source: 'official', status: 1, member_limit: 5, member_count: 3 },
          { id: 2, name: '欠费队', balance: -3, model_config_source: 'custom', status: 1, member_limit: null, member_count: 1 },
        ],
        pagination: { total: 2, page: 1, page_size: 100, pages: 1 },
      },
    } as never)

    const wrapper = mountPage()
    await flushPromises()

    expect(wrapper.text()).toContain('健康队')
    expect(wrapper.text()).toContain('欠费队')
    expect(wrapper.text()).toContain('5')
    expect(wrapper.text()).toContain('不限')
    const overdraft = wrapper.findAll('.is-overdraft')
    expect(overdraft).toHaveLength(1)
    expect(overdraft[0].text()).toContain('-3.00')
  })

  it('creates team through dialog with required owner', async () => {
    vi.spyOn(api, 'teams').mockResolvedValue({
      data: { items: [], pagination: { total: 0, page: 1, page_size: 100, pages: 0 } },
    } as never)
    vi.spyOn(api, 'users').mockResolvedValue({
      data: {
        items: [
          { id: 7, username: 'owner7', nickname: '七号', is_super_admin: false, status: 1, total_cost: '0.000000', team_count: 0 },
          { id: 8, username: 'boss8', nickname: '', is_super_admin: true, status: 1, total_cost: '0.000000', team_count: 0 },
        ],
        pagination: { total: 2, page: 1, page_size: 100, pages: 1 },
      },
    } as never)
    vi.spyOn(api, 'createTeam').mockResolvedValue({
      data: { id: 5, name: '新队', balance: 0, model_config_source: 'official', status: 1, member_limit: 8, owner_user_id: 7, owner_username: 'owner7', member_count: 1 },
    } as never)

    const wrapper = mountPage()
    await flushPromises()
    // 列表页上不再有内联创建表单
    expect(wrapper.find('.page-header form').exists()).toBe(false)

    const openButton = wrapper.findAll('button').find(button => button.text() === '新建团队')
    await openButton!.trigger('click')
    await flushPromises()
    expect(wrapper.find('.dialog-card').exists()).toBe(true)

    // 所有人选择器：AppSelect，包含超管（带标识），默认选中第一个普通用户
    const ownerTrigger = wrapper.find('.dialog-card .app-select__trigger')
    expect(ownerTrigger.exists()).toBe(true)
    expect(ownerTrigger.text()).toContain('owner7')
    expect(ownerTrigger.text()).toContain('七号')

    await ownerTrigger.trigger('click')
    const options = document.querySelectorAll('.app-select__menu .app-select__option')
    expect(options).toHaveLength(2)
    expect(options[0].textContent).toContain('owner7')
    expect(options[1].textContent).toContain('boss8')
    expect(options[1].textContent).toContain('超管')

    const inputs = wrapper.findAll('.dialog-card input')
    await inputs[0].setValue('新队')
    await inputs[1].setValue('8')
    await wrapper.get('.dialog-card').trigger('submit')
    await flushPromises()

    expect(api.createTeam).toHaveBeenCalledWith({ name: '新队', owner_user_id: 7, member_limit: 8 })
  })

  it('creates team with default member limit 3 when untouched', async () => {
    vi.spyOn(api, 'users').mockResolvedValue({
      data: {
        items: [
          { id: 7, username: 'owner7', nickname: '七号', is_super_admin: false, status: 1, total_cost: '0.000000', team_count: 0 },
        ],
        pagination: { total: 1, page: 1, page_size: 100, pages: 1 },
      },
    } as never)
    const createTeamMock = vi.spyOn(api, 'createTeam').mockResolvedValue({
      data: { id: 6, name: '默认限员队', balance: 0, model_config_source: 'official', status: 1, member_limit: 3, owner_user_id: 7, owner_username: 'owner7', member_count: 1 },
    } as never)

    const wrapper = mountPage()
    await flushPromises()

    const openButton = wrapper.findAll('button').find(button => button.text() === '新建团队')
    await openButton!.trigger('click')
    await flushPromises()

    const inputs = wrapper.findAll('.dialog-card input')
    expect((inputs[1].element as HTMLInputElement).value).toBe('3')
    await inputs[0].setValue('默认限员队')
    await wrapper.get('.dialog-card').trigger('submit')
    await flushPromises()

    expect(createTeamMock).toHaveBeenCalledWith({ name: '默认限员队', owner_user_id: 7, member_limit: 3 })
  })

  it('tops up a team via api', async () => {
    vi.spyOn(api, 'teams').mockResolvedValue({
      data: {
        items: [{ id: 1, name: '健康队', balance: 0, model_config_source: 'official', status: 1, member_limit: null, member_count: 0 }],
        pagination: { total: 1, page: 1, page_size: 100, pages: 1 },
      },
    } as never)
    vi.spyOn(api, 'teamTopUp').mockResolvedValue({
      data: { team_id: 1, balance: 50 },
    } as never)
    vi.spyOn(api, 'teamBalance').mockResolvedValue({data: {team_id: 1, balance: '0', last_transaction_id: 0}} as never)

    const wrapper = mountPage()
    await flushPromises()
    const buttons = wrapper.findAll('button')
    const topUpButton = buttons.find(button => button.text() === '调整额度')
    expect(topUpButton).toBeTruthy()
    await topUpButton!.trigger('click')
    await flushPromises()

    await wrapper.get('.quota-field input[inputmode="decimal"]').setValue('50')
    await wrapper.get('.quota-field input[maxlength]').setValue('手工补额')
    await wrapper.get('.quota-dialog form').trigger('submit')
    await flushPromises()
    expect(api.teamTopUp).toHaveBeenCalledWith({ team_id: 1, amount: '50', note: '手工补额', last_transaction_id: 0 })
  })
})

it('refreshes the list after dissolution and removes the team row', async () => {
  const team = { id: 4, name: '旧团队', balance: 15, status: 1, member_count: 1 }
  vi.spyOn(api, 'teams')
    .mockResolvedValueOnce({ data: { items: [team], pagination: { total: 1 } } } as never)
    .mockResolvedValue({ data: { items: [], pagination: { total: 0 } } } as never)
  const archive = vi.spyOn(api, 'archiveTeam').mockResolvedValue({ data: null } as never)
  const wrapper = mountPage()
  await flushPromises()
  await wrapper.get('tbody tr').findAll('button').find(button => button.text() === '解散团队')!.trigger('click')
  resolveAppConfirm(true)
  await flushPromises()
  expect(archive).toHaveBeenCalledWith(team.id)
  expect(wrapper.find('tbody tr').exists()).toBe(false)
  wrapper.unmount()
})

it('edits team name and clears member limit to unlimited via unified edit modal', async () => {
  vi.spyOn(api, 'teams').mockResolvedValue({
    data: {
      items: [{ id: 3, name: '先锋组', balance: 88, model_config_source: 'official', status: 1, member_limit: 5, owner_user_id: 7, owner_username: '七号', member_count: 2 }],
      pagination: { total: 1, page: 1, page_size: 20, pages: 1 },
    },
  } as never)
  vi.spyOn(api, 'users').mockResolvedValue({
    data: {
      items: [{ id: 7, username: 'owner7', nickname: '七号', is_super_admin: false, status: 1, total_cost: 0, team_count: 1 }],
      pagination: { total: 1, page: 1, page_size: 100, pages: 1 },
    },
  } as never)
  const updateSpy = vi.spyOn(api, 'updateTeam').mockResolvedValue({ data: {} } as never)

  const wrapper = mountPage()
  await flushPromises()

  const editBtn = wrapper.findAll('button').find(b => b.text() === '编辑')
  expect(editBtn).toBeDefined()
  await editBtn!.trigger('click')
  await flushPromises()

  await wrapper.get('.dialog-card input[type="text"]').setValue('先锋升级组')
  const unlimitedPill = wrapper.findAll('.preset-pill').find(b => b.text() === '不限人数')
  await unlimitedPill!.trigger('click')
  await wrapper.get('.dialog-card').trigger('submit')
  await flushPromises()

  expect(updateSpy).toHaveBeenCalledWith(3, { name: '先锋升级组', member_limit: null })
  wrapper.unmount()
})

it('sorts columns via header carets and resets on third click or reset button', async () => {
  const teamsSpy = vi.spyOn(api, 'teams').mockResolvedValue({
    data: {
      items: [
        { id: 1, name: 'A队', balance: 10, model_config_source: 'official', status: 1, member_limit: 3, member_count: 1 },
        { id: 2, name: 'B队', balance: 99, model_config_source: 'official', status: 1, member_limit: 5, member_count: 4 },
      ],
      pagination: { total: 2, page: 1, page_size: 20, pages: 1 },
    },
  } as never)

  const wrapper = mountPage()
  await flushPromises()

  // 工具栏不再有排序下拉框
  expect(wrapper.find('button[aria-label="团队排序"]').exists()).toBe(false)

  const balanceSortBtn = wrapper
    .findAll('.app-table-sort__btn')
    .find(btn => btn.text().includes('余额（元）'))
  expect(balanceSortBtn).toBeDefined()

  // 第 1 次点击：升序
  await balanceSortBtn!.trigger('click')
  await flushPromises()
  expect(teamsSpy).toHaveBeenLastCalledWith(1, 20, expect.objectContaining({ sort_by: 'balance', sort_order: 'asc' }))

  // 第 2 次点击：降序，并显示工具栏「重置」按钮
  await balanceSortBtn!.trigger('click')
  await flushPromises()
  expect(teamsSpy).toHaveBeenLastCalledWith(1, 20, expect.objectContaining({ sort_by: 'balance', sort_order: 'desc' }))
  expect(wrapper.find('.toolbar-reset-btn').exists()).toBe(true)

  // 第 3 次点击：取消排序恢复默认
  await balanceSortBtn!.trigger('click')
  await flushPromises()
  expect(teamsSpy).toHaveBeenLastCalledWith(1, 20)
  expect(wrapper.find('.toolbar-reset-btn').exists()).toBe(false)
  wrapper.unmount()
})
