import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, expect, it, vi } from 'vitest'
import { api, ApiRequestError, exportDiagnostics } from '@/api'
import { setLocale } from '@/i18n'
import { useAuthStore } from '@/features/auth/authStore'
import { appConfirm } from '@/shared/confirmDialog'
import { notice } from '@/shared/notice'
import { TaskStatusEnum, type DubbingTaskItem, type ErasureTaskItem, type ProjectOverview, type ProjectOverviewItem } from '@/types'
import DashboardPage from './DashboardPage.vue'

vi.mock('@/api', async (importOriginal) => {
  const original = await importOriginal<typeof import('@/api')>()
  return {
    ...original,
    exportDiagnostics: vi.fn(),
    api: {
      ...original.api,
      projectOverview: vi.fn(),
      projectEpisodes: vi.fn(),
      workbenchBootstrap: vi.fn(),
      createChapter: vi.fn(),
      billingProjects: vi.fn(),
      deleteNovel: vi.fn(),
      erasureTasks: vi.fn(),
      erasureTask: vi.fn(),
      deleteErasureTask: vi.fn(),
      downloadErasureVideo: vi.fn(),
      dubbingTasks: vi.fn(),
      dubbingTask: vi.fn(),
      deleteDubbingTask: vi.fn(),
      downloadDubbingArtifact: vi.fn(),
    },
  }
})
vi.mock('@/shared/confirmDialog', () => ({ appConfirm: vi.fn() }))
vi.mock('@/shared/notice', () => ({ notice: { error: vi.fn(), success:vi.fn() } }))

function project(id: number, name: string, state: ProjectOverviewItem['production']['state'] = 'not_started'): ProjectOverviewItem {
  return { id, name, author: 'Agent 创建', tags: ['科幻'], created_at: '2026-10-20 10:00:00', updated_at: '2026-10-25 10:00:00', production: {
    chapter_count: 5, storyboard_chapter_count: 2, completed_episode_count: state === 'ready' ? 1 : 0,
    completed_shot_count: state === 'ready' ? 3 : 0, shot_count: state === 'not_started' ? 0 : 3,
    asset_count: 8, finished_seconds: state === 'ready' ? 125 : 0, unknown_finished_duration_count: 0, video_seconds: state === 'ready' ? 125 : 0, unknown_duration_count: 0,
    latest_episode_number: state === 'ready' ? 1 : null, latest_activity_at: `2026-10-${20 + id} 10:00:00`, state,
  } }
}

function response(items: ProjectOverviewItem[]): { code: number; message: string; data: ProjectOverview } {
  return { code: 0, message: 'ok', data: { items, summary: {
    finished_seconds: items.reduce((n,p)=>n+(p.production.finished_seconds ?? 0),0), unknown_finished_duration_count: 0,
    project_count: items.length, chapter_count: items.reduce((n, p) => n + p.production.chapter_count, 0),
    asset_count: items.reduce((n, p) => n + p.production.asset_count, 0),
    video_seconds: items.reduce((n, p) => n + p.production.video_seconds, 0), unknown_duration_count: 0,
  } } }
}

function render() {
  return mount(DashboardPage, { attachTo: document.body, global: { stubs: {
    RouterLink: { props: ['to'], template: '<a :href="typeof to === \'string\' ? to : \'#project\'"><slot /></a>' },
    AppSelect: {
      props: ['modelValue', 'options', 'ariaLabel'], emits: ['update:modelValue'],
      template: '<select :aria-label="ariaLabel" :value="modelValue" @change="$emit(\'update:modelValue\', $event.target.value)"><option v-for="option in options" :key="option.value" :value="option.value">{{ option.label }}</option></select>',
    },
  } } })
}

beforeEach(() => {
  document.body.innerHTML = ''
  sessionStorage.clear()
  localStorage.clear()
  setActivePinia(createPinia())
  useAuthStore().enabled = false
  setLocale('zh')
  vi.clearAllMocks()
  vi.mocked(api.projectOverview).mockResolvedValue(response([project(1, '星河来信', 'ready'), project(2, '未开始的故事')]))
  vi.mocked(api.billingProjects).mockResolvedValue({ code: 0, message: 'ok', data: {
    items: [{ novel_id: 1, novel_name: '星河来信', total_cost: 12.345678, record_count: 5 }],
    pagination: { total: 1, page: 1, page_size: 100, pages: 1 },
  } })
  vi.mocked(api.erasureTasks).mockResolvedValue({ code: 0, message: 'ok', data: {
    items: [],
    pagination: { total: 0, page: 1, page_size: 50, pages: 0 },
  } })
  vi.mocked(api.dubbingTasks).mockResolvedValue({ code: 0, message: 'ok', data: {
    items: [],
    pagination: { total: 0, page: 1, page_size: 60, pages: 0 },
  } })
})

it('shows a creation link, real totals and video episode counts without invented percentages', async () => {
  const wrapper = render()
  await flushPromises()
  expect(wrapper.get('a[href="/create/short-drama"]').text()).toContain('新建项目')
  expect(wrapper.find('form').exists()).toBe(false)
  expect(wrapper.findAll('.projects-summary__item')).toHaveLength(5)
  expect(wrapper.findAll('.project-overview-card')).toHaveLength(2)
  expect(wrapper.text()).toContain('已完成 1 集')
  expect(wrapper.find('[role="progressbar"]').exists()).toBe(false)
  expect(wrapper.text()).not.toContain('%')
  expect(wrapper.get('.projects-summary__item.is-chapters p').text()).toBe('10')
  expect(wrapper.get('.projects-summary__item.is-cost p').text()).toBe('¥12.35')
  const costs = wrapper.findAll('.project-overview-card__cost')
  expect(costs.map(node => node.text())).toEqual(['已花费¥0', '已花费¥12.35'])
  wrapper.unmount()
})

it('filters by name, type and state without changing all-project totals', async () => {
  const manual = { ...project(3, '另一封信', 'in_progress'), author: '人工创建' }
  vi.mocked(api.projectOverview).mockResolvedValue(response([project(1, '星河来信', 'ready'), manual]))
  const wrapper = render()
  await flushPromises()
  await wrapper.get('select[aria-label="项目类型"]').setValue('manual')
  expect(wrapper.findAll('.project-overview-card')).toHaveLength(1)
  expect(wrapper.text()).toContain('另一封信')
  expect(wrapper.get('.projects-summary__item.is-projects p').text()).toBe('2')
  await wrapper.get('input[type="search"]').setValue('不存在')
  expect(wrapper.text()).toContain('没有找到匹配的项目')
  await wrapper.get('.projects-page__empty button').trigger('click')
  expect(wrapper.findAll('.project-overview-card')).toHaveLength(2)
  await wrapper.get('select[aria-label="创作状态"]').setValue('ready')
  expect(wrapper.findAll('.project-overview-card')).toHaveLength(1)
  expect(wrapper.get('.project-overview-card h2').text()).toBe('星河来信')
  wrapper.unmount()
})

it('sorts by recent production activity by default and supports name sorting', async () => {
  const wrapper = render()
  await flushPromises()
  expect(wrapper.findAll('.project-overview-card h2')[0]?.text()).toBe('未开始的故事')
  await wrapper.get('select[aria-label="项目排序"]').setValue('name')
  expect(wrapper.findAll('.project-overview-card h2').map(node => node.text())).toEqual(['星河来信', '未开始的故事'].sort((a, b) => a.localeCompare(b)))
  wrapper.unmount()
})

it('orders the full filtered list by posted cost after billing loads, keeping pending amounts last', async () => {
  const items = Array.from({ length: 14 }, (_, i) => project(i + 1, `项目 ${i + 1}`))
  vi.mocked(api.projectOverview).mockResolvedValue(response(items))
  let finish!: (v: Awaited<ReturnType<typeof api.billingProjects>>) => void
  vi.mocked(api.billingProjects).mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
  const wrapper = render()
  await flushPromises()
  const select = wrapper.get('select[aria-label="项目排序"]')
  const titles = () => wrapper.findAll('.project-overview-card h2').map(node => node.text())
  await select.setValue('cost_desc')
  finish({ code: 0, message: 'ok', data: {
    items: [
      { novel_id: 1, novel_name: '项目 1', total_cost: 90, record_count: 1 },
      { novel_id: 2, novel_name: '项目 2', total_cost: 8, record_count: 1 },
      { novel_id: 14, novel_name: '项目 14', total_cost: 120, record_count: 1, pending_records: 1 },
    ],
    pagination: { total: 3, page: 1, page_size: 100, pages: 1 },
  } })
  await flushPromises()
  expect(titles().slice(0, 2)).toEqual(['项目 1', '项目 2'])
  expect(titles()).toHaveLength(12)
  await wrapper.get('input[type="search"]').setValue('项目 1')
  expect(titles().at(-1)).toBe('项目 14')
  await select.setValue('cost_asc')
  expect(titles()).toEqual(['项目 13', '项目 12', '项目 11', '项目 10', '项目 1', '项目 14'])
  expect(api.billingProjects).toHaveBeenCalledTimes(1)
  wrapper.unmount()
})

it('isolates delete from navigation, requires confirmation and refreshes totals after success', async () => {
  vi.mocked(appConfirm).mockResolvedValue(true)
  vi.mocked(api.deleteNovel).mockResolvedValue({ code: 0, message: 'ok', data: null })
  const wrapper = render()
  await flushPromises()
  const card = wrapper.findAll('.project-overview-card')[0]!
  expect(card.find('[role="menuitem"]').exists()).toBe(false)
  await card.get('[aria-haspopup="menu"]').trigger('click')
  expect(card.get('.project-overview-card__link').find('[role="menuitem"]').exists()).toBe(false)
  vi.mocked(api.projectOverview).mockResolvedValue(response([project(1, '星河来信', 'ready')]))
  await card.get('.remove-project').trigger('click')
  await flushPromises()
  expect(appConfirm).toHaveBeenCalledOnce()
  const confirmation = vi.mocked(appConfirm).mock.calls[0]![0]
  expect(confirmation.message).toContain('未提交的后续步骤')
  expect(confirmation.message).toContain('已发生费用不会退款')
  expect(confirmation.message).toContain('账单会保留')
  expect(confirmation.message).toContain('模型调用记录也会单独保留')
  expect(confirmation.message).toContain('不影响删除')
  expect(api.deleteNovel).toHaveBeenCalledWith(2)
  expect(wrapper.get('.projects-summary__item.is-projects p').text()).toBe('1')
  wrapper.unmount()
})

it('supports Escape and cancelled confirmation without deleting', async () => {
  vi.mocked(appConfirm).mockResolvedValue(false)
  const wrapper = render()
  await flushPromises()
  const card = wrapper.findAll('.project-overview-card')[0]!
  await card.get('[aria-haspopup="menu"]').trigger('click')
  await card.get('[role="menuitem"]').trigger('keydown', { key: 'Escape' })
  expect(card.find('[role="menuitem"]').exists()).toBe(false)
  await card.get('[aria-haspopup="menu"]').trigger('click')
  await card.get('.remove-project').trigger('click')
  await flushPromises()
  expect(api.deleteNovel).not.toHaveBeenCalled()
  wrapper.unmount()
})

it('shows real zeros and the existing creation route for an empty library', async () => {
  vi.mocked(api.projectOverview).mockResolvedValue(response([]))
  const wrapper = render()
  await flushPromises()
  expect(wrapper.text()).toContain('暂无项目')
  expect(wrapper.get('.projects-summary__item.is-runtime p').text()).toBe('0分钟')
  expect(wrapper.get('.projects-page__empty a').attributes('href')).toBe('/create/short-drama')
  wrapper.unmount()
})

it('distinguishes failed loading from an empty library and can retry', async () => {
  vi.mocked(api.projectOverview).mockRejectedValueOnce(new Error('Offline'))
  const wrapper = render()
  await flushPromises()
  expect(wrapper.get('[role="alert"]').text()).toContain('Offline')
  expect(wrapper.text()).not.toContain('暂无项目')
  await wrapper.get('[role="alert"] button').trigger('click')
  await flushPromises()
  expect(wrapper.find('[role="alert"]').exists()).toBe(false)
  expect(wrapper.findAll('.project-overview-card')).toHaveLength(2)
  wrapper.unmount()
})

it('does not expose create or delete controls to a viewer', async () => {
  const auth = useAuthStore()
  auth.enabled = true
  auth.memberships = [{ team_id: 1, role: 'viewer' } as typeof auth.memberships[number]]
  auth.activeTeamId = 1
  const wrapper = render()
  await flushPromises()
  expect(wrapper.find('a[href="/create/short-drama"]').exists()).toBe(false)
  expect(wrapper.find('[aria-haspopup="menu"]').exists()).toBe(false)
  expect(api.billingProjects).not.toHaveBeenCalled()
  expect(wrapper.find('.projects-summary__item.is-cost').exists()).toBe(false)
  expect(wrapper.find('.project-overview-card__cost').exists()).toBe(false)
  expect(wrapper.find('option[value="cost_desc"]').exists()).toBe(false)
  expect(wrapper.find('option[value="cost_asc"]').exists()).toBe(false)
  wrapper.unmount()
})

it('exposes full long titles, English labels and unknown actual runtime', async () => {
  const value = project(1, 'A very long complete project title that must remain accessible', 'ready')
  value.production.unknown_duration_count = 1
  value.production.unknown_finished_duration_count = 1
  value.production.finished_seconds = 0
  value.production.video_seconds = 0
  const result = response([value])
  result.data.summary.unknown_duration_count = 1
  result.data.summary.unknown_finished_duration_count = 1
  vi.mocked(api.projectOverview).mockResolvedValue(result)
  setLocale('en')
  const wrapper = render()
  await flushPromises()
  expect(wrapper.text()).toContain('My projects')
  expect(wrapper.get('a[href="/create/short-drama"]').text()).toContain('New project')
  expect(wrapper.get('.project-overview-card h2').attributes('title')).toBe(value.name)
  expect(wrapper.text()).toContain('Unconfirmed')
  expect(wrapper.text()).toContain('Actual runtime is unconfirmed')
  expect(wrapper.text()).toContain('Spent')
  expect(wrapper.text()).toContain('Total spent')
  wrapper.unmount()
})

it('reads every cost page and totals only existing projects, independently of the search filter', async () => {
  vi.mocked(api.billingProjects).mockResolvedValueOnce({ code: 0, message: 'ok', data: {
    items: [{ novel_id: 999, novel_name: 'Deleted', total_cost: 999, record_count: 1 }],
    pagination: { total: 2, page: 1, page_size: 100, pages: 2 },
  } }).mockResolvedValueOnce({ code: 0, message: 'ok', data: {
    items: [{ novel_id: 1, novel_name: '星河来信', total_cost: 0.001234, record_count: 1 }],
    pagination: { total: 2, page: 2, page_size: 100, pages: 2 },
  } })
  const wrapper = render()
  await flushPromises()
  expect(api.billingProjects).toHaveBeenNthCalledWith(1, 1, 100)
  expect(api.billingProjects).toHaveBeenNthCalledWith(2, 2, 100)
  expect(wrapper.get('.projects-summary__item.is-cost p').text()).toBe('¥0.001234')
  await wrapper.get('input[type="search"]').setValue('未开始')
  expect(wrapper.get('.project-overview-card__cost dd').text()).toBe('¥0')
  expect(wrapper.get('.projects-summary__item.is-cost p').text()).toBe('¥0.001234')
  wrapper.unmount()
})

it('keeps projects usable while costs load and never presents failed costs as zero', async () => {
  let rejectCosts: ((reason: Error) => void) | undefined
  vi.mocked(api.billingProjects).mockImplementationOnce(() => new Promise((_, reject) => { rejectCosts = reject }))
  const wrapper = render()
  await flushPromises()
  expect(wrapper.findAll('.project-overview-card')).toHaveLength(2)
  expect(wrapper.get('.project-overview-card__cost dd').text()).toBe('正在读取…')
  expect(wrapper.get('.projects-summary__item.is-cost p').text()).toBe('正在读取…')
  rejectCosts?.(new Error('Cost service offline'))
  await flushPromises()
  expect(wrapper.get('.project-overview-card__cost dd').text()).toBe('读取失败')
  expect(wrapper.get('.projects-summary__item.is-cost p').text()).toBe('读取失败')
  expect(wrapper.get('.projects-page__cost-error').text()).toContain('Cost service offline')
  await wrapper.get('.projects-page__cost-error button').trigger('click')
  await flushPromises()
  expect(wrapper.get('.projects-summary__item.is-cost p').text()).toBe('¥12.35')
  expect(wrapper.find('.projects-page__cost-error').exists()).toBe(false)
  wrapper.unmount()
})

it('discards late cost responses from an old team', async () => {
  let finishOld: ((result: Awaited<ReturnType<typeof api.billingProjects>>) => void) | undefined
  vi.mocked(api.billingProjects).mockImplementationOnce(() => new Promise(resolve => { finishOld = resolve }))
  const wrapper = render()
  await flushPromises()
  useAuthStore().activeTeamId = 2
  await flushPromises()
  finishOld?.({ code: 0, message: 'ok', data: {
    items: [{ novel_id: 1, novel_name: '星河来信', total_cost: 999, record_count: 1 }],
    pagination: { total: 1, page: 1, page_size: 100, pages: 1 },
  } })
  await flushPromises()
  expect(wrapper.get('.projects-summary__item.is-cost p').text()).toBe('¥12.35')
  expect(wrapper.text()).not.toContain('¥999')
  wrapper.unmount()
})

it('uses the existing cost endpoint for creators and labels its personal scope', async () => {
  const auth = useAuthStore()
  auth.enabled = true
  auth.memberships = [{ team_id: 1, role: 'creator' } as typeof auth.memberships[number]]
  auth.activeTeamId = 1
  const wrapper = render()
  await flushPromises()
  expect(api.billingProjects).toHaveBeenCalledWith(1, 100)
  expect(wrapper.get('.projects-summary__item.is-cost').text()).toContain('仅本人已入账费用')
  wrapper.unmount()
})

it('translates cost loading and failure states in English', async () => {
  let rejectCosts: ((reason: Error) => void) | undefined
  vi.mocked(api.billingProjects).mockImplementationOnce(() => new Promise((_, reject) => { rejectCosts = reject }))
  setLocale('en')
  const wrapper = render()
  await flushPromises()
  expect(wrapper.get('.project-overview-card__cost dd').text()).toBe('Loading…')
  rejectCosts?.(new Error('Offline'))
  await flushPromises()
  expect(wrapper.get('.project-overview-card__cost dd').text()).toBe('Could not load')
  expect(wrapper.get('.projects-page__cost-error').text()).toContain('Could not load costs: Offline')
  wrapper.unmount()
})

it('does not present a partial ledger when a later cost page fails', async () => {
  vi.mocked(api.billingProjects).mockResolvedValueOnce({ code: 0, message: 'ok', data: {
    items: [{ novel_id: 1, novel_name: '星河来信', total_cost: 999, record_count: 1 }],
    pagination: { total: 2, page: 1, page_size: 100, pages: 2 },
  } }).mockRejectedValueOnce(new Error('Second page failed'))
  const wrapper = render()
  await flushPromises()
  expect(wrapper.get('.projects-summary__item.is-cost p').text()).toBe('读取失败')
  expect(wrapper.text()).not.toContain('¥999')
  wrapper.unmount()
})

it('paginates projects and resets the page when a filter changes', async () => {
  vi.mocked(api.projectOverview).mockResolvedValue(response(Array.from({ length: 15 }, (_, i) => project(i + 1, `Project ${i + 1}`))))
  const wrapper = render()
  await flushPromises()
  expect(wrapper.findAll('.project-overview-card')).toHaveLength(12)
  await wrapper.get('.app-pagination__controls button:last-child').trigger('click')
  expect(wrapper.findAll('.project-overview-card')).toHaveLength(3)
  await wrapper.get('input[type="search"]').setValue('Project 15')
  expect(wrapper.findAll('.project-overview-card')).toHaveLength(1)
  expect(wrapper.get('.project-overview-card h2').text()).toBe('Project 15')
  wrapper.unmount()
})

it('does not show an old team response after the active team changes', async () => {
  let finishOld: ((result: ReturnType<typeof response>) => void) | undefined
  vi.mocked(api.projectOverview).mockImplementationOnce(() => new Promise(resolve => { finishOld = resolve }))
  const wrapper = render()
  useAuthStore().activeTeamId = 2
  await flushPromises()
  expect(wrapper.text()).toContain('星河来信')
  finishOld?.(response([project(3, 'Old team project')]))
  await flushPromises()
  expect(wrapper.text()).not.toContain('Old team project')
  wrapper.unmount()
})

it('refreshes production stats on focus and removes its listener on unmount', async () => {
  const wrapper = render()
  await flushPromises()
  vi.mocked(api.projectOverview).mockResolvedValue(response([project(3, '刚完成的视频', 'ready')]))
  window.dispatchEvent(new Event('focus'))
  await flushPromises()
  expect(wrapper.findAll('.project-overview-card')).toHaveLength(1)
  expect(wrapper.text()).toContain('刚完成的视频')
  wrapper.unmount()
  const count = vi.mocked(api.projectOverview).mock.calls.length
  window.dispatchEvent(new Event('focus'))
  await flushPromises()
  expect(api.projectOverview).toHaveBeenCalledTimes(count)
})


it('keeps the project visible and refreshes its status when deletion fails', async () => {
  vi.mocked(appConfirm).mockResolvedValue(true)
  vi.mocked(api.deleteNovel).mockRejectedValue(new ApiRequestError('项目正在更新，请稍后重试', 409, 200))
  const wrapper = render()
  await flushPromises()
  const card = wrapper.findAll('.project-overview-card')[0]!
  await card.get('[aria-haspopup="menu"]').trigger('click')
  await card.get('.remove-project').trigger('click')
  await flushPromises()
  expect(api.projectOverview).toHaveBeenCalledTimes(2)
  expect(wrapper.findAll('.project-overview-card')).toHaveLength(2)
  wrapper.unmount()
})

it.each(['light','dark'])('offers export beside delete and imports through the list toolbar (%s)', async theme => {
  document.documentElement.dataset.appTheme = theme
  const transfer = await import('@/features/project-transfer/transfer')
  const importing = vi.spyOn(transfer, 'importProject').mockResolvedValue({code:0,message:'',data:{id:77,name:'导入作品'}})
  const exporting = vi.spyOn(transfer, 'exportProject').mockImplementation(() => new Promise(() => {}))
  const click = vi.spyOn(HTMLAnchorElement.prototype,'click').mockImplementation(() => {})
  const wrapper = render()
  try {
    await flushPromises()
    const card = wrapper.get('.project-overview-card')
    await card.get('[aria-haspopup="menu"]').trigger('click')
    expect(card.find('.project-overview-card__export').exists()).toBe(false)
    expect(card.findAll('[role="menuitem"]').map(b=>b.text())).toEqual(['导出作品','删除项目'])
    await card.findAll('[role="menuitem"]')[0]!.trigger('click')
    await flushPromises()
    expect(exporting).toHaveBeenCalledOnce()
    expect(card.find('.project-overview-card__export').exists()).toBe(false)
    await card.get('[aria-haspopup="menu"]').trigger('click')
    const cancel = card.findAll('[role="menuitem"]')[0]!
    expect(cancel.text()).toBe('取消导出')
    await cancel.trigger('click')
    expect(exporting.mock.calls[0]![1].aborted).toBe(true)
    expect(api.deleteNovel).not.toHaveBeenCalled()
    const file = new File(['archive'],'本地作品.zip')
    const input = wrapper.get('input[type="file"]')
    Object.defineProperty(input.element,'files',{value:[file],configurable:true})
    await input.trigger('change'); await flushPromises()
    expect(importing).toHaveBeenCalledWith(file,expect.any(AbortSignal))
    expect(api.projectOverview).toHaveBeenCalledTimes(2)
  } finally {
    wrapper.unmount(); importing.mockRestore(); exporting.mockRestore(); click.mockRestore()
    delete document.documentElement.dataset.appTheme
  }
})

it.each(['light','dark'])('lets users cancel, retry, and download an old platform work (%s)', async theme => {
  document.documentElement.dataset.appTheme = theme
  useAuthStore().deploymentRole = 'platform'
  const transfer = await import('@/features/project-transfer/transfer')
  let finishCancelled: (archive: Blob) => void = () => {}
  const exportWork = vi.spyOn(transfer, 'exportProject')
    .mockImplementationOnce(() => new Promise(resolve => { finishCancelled = resolve }))
    .mockRejectedValueOnce(new Error('作品素材下载失败'))
    .mockResolvedValueOnce(new Blob(['archive']))
  const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
  const wrapper = render()
  try {
    await flushPromises()
    expect(wrapper.get('h1').text()).toBe('作品迁移')
    expect(wrapper.find('input[type="file"]').exists()).toBe(false)
    const card = wrapper.get('.project-overview-card')
    expect(card.find('[aria-haspopup="menu"]').exists()).toBe(false)
    const button = card.get('.project-overview-card__export button')
    expect(button.text()).toBe('导出作品')
    await button.trigger('focus')
    await button.trigger('click')
    expect(card.get('[role="status"]').text()).toBe('正在导出')
    expect(button.text()).toBe('取消导出')
    const signal = exportWork.mock.calls[0]![1]
    await button.trigger('click')
    expect(signal.aborted).toBe(true)

    await button.trigger('click')
    await flushPromises()
    expect(notice.error).toHaveBeenCalledWith('作品素材下载失败')
    await button.trigger('click')
    await flushPromises()
    finishCancelled(new Blob(['discarded']))
    await flushPromises()
    expect(exportWork).toHaveBeenCalledTimes(3)
    expect(click).toHaveBeenCalledTimes(1)
    expect(button.text()).toBe('导出作品')
    expect(api.deleteNovel).not.toHaveBeenCalled()
  } finally {
    wrapper.unmount()
    exportWork.mockRestore()
    click.mockRestore()
    delete document.documentElement.dataset.appTheme
  }
})

it('renders diagnostic export in the top header actions even if project loading fails', async () => {
  vi.mocked(api.projectOverview).mockRejectedValueOnce(new Error('offline'))
  vi.mocked(exportDiagnostics).mockResolvedValue(true)
  const wrapper = render()
  await flushPromises()
  expect(wrapper.find('details.projects-support').exists()).toBe(false)
  const exportBtn = wrapper.get('.app-page-header__actions [data-test="export-diagnostics-btn"]')
  expect(exportBtn.text()).toContain('导出诊断日志')
  await exportBtn.trigger('click')
  await flushPromises()
  expect(exportDiagnostics).toHaveBeenCalledOnce()
  wrapper.unmount()
})

it('filters series and home creations before pagination, retaining the source when the user returns', async () => {
  const clips = Array.from({ length: 13 }, (_, i) => ({ ...project(i + 2, '单次作品 ' + i), author: '片段创作' }))
  const series = project(1, '一集的短剧')
  series.production.chapter_count = 1
  vi.mocked(api.projectOverview).mockResolvedValue(response([series, ...clips]))
  let wrapper = render()
  await flushPromises()
  const choose = (label: string) => wrapper.get('[aria-label="作品来源"]').findAll('button').find(button => button.get('.project-sources__label').text() === label)!.trigger('click')
  await choose('剧集项目')
  expect(wrapper.findAll('.project-overview-card h2').map(card => card.text())).toEqual(['一集的短剧'])
  expect(wrapper.get('.project-overview-card__source').text()).toBe('剧集项目')
  await choose('首页单次创作')
  expect(wrapper.findAll('.project-overview-card')).toHaveLength(12)
  expect(wrapper.get('.project-overview-card__source').text()).toBe('首页单次创作')
  expect(wrapper.get('.project-overview-card').text()).not.toContain('已完成 0 集')
  await wrapper.get('input[type="search"]').setValue('不存在')
  expect(wrapper.text()).toContain('没有找到匹配的项目')
  wrapper.unmount()
  wrapper = render()
  await flushPromises()
  expect(wrapper.get('[aria-label="作品来源"] [aria-pressed="true"] .project-sources__label').text()).toBe('首页单次创作')
  await wrapper.get('input[type="search"]').setValue('一集的短剧')
  await wrapper.get('.projects-page__empty button').trigger('click')
  expect(wrapper.get('[aria-label="作品来源"] [aria-pressed="true"] .project-sources__label').text()).toBe('全部')
  wrapper.unmount()
})

it('shows watermark & subtitle removal records inside 我的创作 with polling, preview toggle, download and delete', async () => {
  vi.useFakeTimers()
  try {
    const activeTask: ErasureTaskItem = {
      id: 'erase-1',
      kind: 'remove_watermark',
      status: TaskStatusEnum.PROCESSING,
      stage: 'processing',
      progress: 50,
      source_filename: 'clip-watermarked.mp4',
      source_media_ref: '/media/video-erasure/uploads/clip.mp4',
      source_url: '/media/video-erasure/uploads/clip.mp4',
      source_size_bytes: 1024,
      source_duration_seconds: 10,
      source_width: 1080,
      source_height: 1920,
      model_config_id: 7,
      model_name: 'WeNew Auto',
      estimated_cost: 0.1,
      actual_cost: null,
      created_at: '2026-12-09T10:00:00Z',
      updated_at: '2026-12-09T10:00:00Z',
    }
    vi.mocked(api.erasureTasks).mockResolvedValue({
      code: 0,
      message: 'ok',
      data: { items: [activeTask], pagination: { total: 1, page: 1, page_size: 50, pages: 1 } },
    })
    vi.mocked(api.erasureTask).mockResolvedValue({
      code: 0,
      message: 'ok',
      data: {
        ...activeTask,
        status: TaskStatusEnum.COMPLETED,
        stage: 'completed',
        progress: 100,
        result_media_ref: '/media/video-erasure/results/clean.mp4',
        result_url: '/media/video-erasure/results/clean.mp4',
        poster_url: '/media/video-erasure/results/posters/clean-preview.webp',
        poster_thumbnail_url: '/media/video-erasure/results/posters/clean-thumbnail.webp',
        source_poster_url: '/media/video-erasure/uploads/posters/clip-preview.webp',
        source_poster_thumbnail_url: '/media/video-erasure/uploads/posters/clip-thumbnail.webp',
        actual_cost: 0.1,
      },
    })
    vi.mocked(api.downloadErasureVideo).mockResolvedValue(undefined as never)
    vi.mocked(api.deleteErasureTask).mockResolvedValue({ code: 0, message: 'ok', data: null })
    vi.mocked(appConfirm).mockResolvedValue(true)

    const wrapper = render()
    await flushPromises()
    expect(wrapper.find('.projects-library__grid .erasure-card').exists()).toBe(true)
    expect(wrapper.find('.erasure-library').exists()).toBe(false)

    await wrapper.get('[aria-label="作品来源"]').findAll('button').find(b => b.get('.project-sources__label').text() === '视频编辑')!.trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('clip-watermarked.mp4')
    expect(wrapper.text()).toContain('50%')
    expect(wrapper.get('[data-test="erasure-detail-link"]').attributes('href')).toBe('/video-edit/erase-1')

    await vi.advanceTimersByTimeAsync(2500)
    await flushPromises()
    expect(wrapper.text()).toContain('实扣 ¥0.1000')
    // Strictly renders lightweight WebP poster image by default — NO <video> tag mounted until explicit play click!
    expect(wrapper.find('.erasure-card video').exists()).toBe(false)
    expect(wrapper.get('.erasure-card img.erasure-card__poster').attributes('src')).toBe('/media/video-erasure/results/posters/clean-thumbnail.webp')

    await wrapper.get('.erasure-card__switch button:nth-child(2)').trigger('click')
    expect(wrapper.get('.erasure-card img.erasure-card__poster').attributes('src')).toBe('/media/video-erasure/uploads/posters/clip-thumbnail.webp')
    await wrapper.get('.erasure-card__switch button:nth-child(1)').trigger('click')

    // Click play trigger -> mounts <video> on demand
    await wrapper.get('.erasure-card__play-trigger').trigger('click')
    expect(wrapper.get('.erasure-card video').attributes('src')).toBe('/media/video-erasure/results/clean.mp4')

    await wrapper.get('.erasure-card__switch button:nth-child(2)').trigger('click')
    expect(wrapper.get('.erasure-card video').attributes('src')).toBe('/media/video-erasure/uploads/clip.mp4')

    await wrapper.findAll('.erasure-card__actions button')[0]!.trigger('click')
    expect(api.downloadErasureVideo).toHaveBeenCalledWith('erase-1', 'clip-watermarked-no-watermark.mp4')

    await wrapper.get('button[aria-label="删除任务"]').trigger('click')
    await flushPromises()
    expect(api.deleteErasureTask).toHaveBeenCalledWith('erase-1')
    expect(wrapper.find('.erasure-card').exists()).toBe(false)
    wrapper.unmount()
  } finally {
    vi.useRealTimers()
  }
})

it('gives clips a media preview, media filters and their own summary while keeping controls above statistics', async () => {
  const clip = { ...project(2, '风中的树', 'ready'), author: '片段创作', clip: { kind: 'image' as const, resolution: '2K', preview: '/media/tree.png' } }
  vi.mocked(api.projectOverview).mockResolvedValue(response([project(1, '故事'), clip]))
  const wrapper = render()
  await flushPromises()
  const controls = wrapper.get('.projects-library__toolbar')
  expect(controls.element.compareDocumentPosition(wrapper.get('.projects-summary').element) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  await controls.get('[aria-label="作品来源"]').findAll('button')[2]!.trigger('click')
  const card = wrapper.get('.project-overview-card')
  expect(card.get('img').attributes('src')).toContain('tree.png')
  expect(card.text()).toContain('2K')
  for (const label of ['章节数', '资产数', '成片时长']) expect(card.text()).not.toContain(label)
  expect(wrapper.find('.projects-summary__item.is-chapters').exists()).toBe(false)
  await controls.get('select[aria-label="创作类型"]').setValue('video')
  expect(wrapper.text()).toContain('没有找到匹配的项目')
  await controls.get('select[aria-label="创作类型"]').setValue('image')
  expect(wrapper.findAll('.project-overview-card')).toHaveLength(1)
  wrapper.unmount()
})

it('separates remake projects, restores their selection and resets search, source, state and sort', async () => {
  const remake = { ...project(3, '翻拍雨夜', 'in_progress'), workflow_kind: 'remake' as const, remake: { source_count: 3, analyzed_count: 2 } }
  const clip = { ...project(2, '雨景'), author: '片段创作' }
  vi.mocked(api.projectOverview).mockResolvedValue(response([project(1, '雨夜'), clip, remake]))
  let wrapper = render()
  await flushPromises()
  const choose = (label: string) => wrapper.get('[aria-label="作品来源"]').findAll('button').find(b => b.get('.project-sources__label').text() === label)!.trigger('click')
  await choose('剧集项目')
  expect(wrapper.findAll('.project-overview-card h2').map(h => h.text())).toEqual(['雨夜'])
  await choose('重制工坊')
  const card = wrapper.get('.project-overview-card')
  expect(card.get('h2').text()).toBe('翻拍雨夜')
  expect(card.get('.remake-stages').text()).toContain('2 / 3')
  expect(card.text()).not.toContain('章节数')
  wrapper.unmount()
  wrapper = render()
  await flushPromises()
  expect(wrapper.get('[aria-label="作品来源"] [aria-pressed="true"] .project-sources__label').text()).toBe('重制工坊')
  await wrapper.get('input[type="search"]').setValue('翻拍')
  await wrapper.get('[aria-label="创作状态"]').setValue('in_progress')
  await wrapper.get('[aria-label="项目排序"]').setValue('name')
  await wrapper.get('.projects-library__reset').trigger('click')
  expect(wrapper.findAll('.project-overview-card')).toHaveLength(3)
  expect(wrapper.get<HTMLSelectElement>('[aria-label="项目排序"]').element.value).toBe('updated')
  expect(wrapper.get('[aria-label="作品来源"] [aria-pressed="true"] .project-sources__label').text()).toBe('全部')
  wrapper.unmount()
})

it.each(['light', 'dark'])('shows compact 4-metric overview ribbon, tab count badges and real settled cost even when some projects have pending calls (%s)', async theme => {
  document.documentElement.dataset.appTheme = theme
  const seriesReady = project(1, '穿越明朝', 'ready')
  const clipActive = { ...project(2, '单次画面', 'in_progress'), author: '片段创作' }
  const remakeZeroPending = { ...project(3, '刚发起的重制', 'in_progress'), workflow_kind: 'remake' as const, remake: { source_count: 1, analyzed_count: 0 } }
  const erasureDone: ErasureTaskItem = {
    id: 'erase-9',
    kind: 'remove_subtitles',
    status: TaskStatusEnum.COMPLETED,
    stage: 'completed',
    progress: 100,
    source_filename: 'clean.mp4',
    source_media_ref: '/media/video-erasure/uploads/clean.mp4',
    source_url: '/media/video-erasure/uploads/clean.mp4',
    source_size_bytes: 1024,
    source_duration_seconds: 8,
    source_width: 1080,
    source_height: 1920,
    model_config_id: 7,
    model_name: 'WeNew Auto',
    estimated_cost: 0.2,
    actual_cost: 0.2,
    created_at: '2026-10-22 10:00:00',
    updated_at: '2026-10-22 10:00:00',
  }
  vi.mocked(api.projectOverview).mockResolvedValue(response([seriesReady, clipActive, remakeZeroPending]))
  vi.mocked(api.erasureTasks).mockResolvedValue({
    code: 0,
    message: 'ok',
    data: { items: [erasureDone], pagination: { total: 1, page: 1, page_size: 50, pages: 1 } },
  })
  vi.mocked(api.billingProjects).mockResolvedValue({
    code: 0,
    message: 'ok',
    data: {
      items: [
        { novel_id: 1, novel_name: '穿越明朝', total_cost: 447.3966, record_count: 40 },
        { novel_id: 2, novel_name: '单次画面', total_cost: 3.21, record_count: 17, pending_records: 2 },
        { novel_id: 3, novel_name: '刚发起的重制', total_cost: 0, record_count: 1, pending_records: 1 },
      ],
      pagination: { total: 3, page: 1, page_size: 100, pages: 1 },
    },
  })
  const wrapper = render()
  try {
    await flushPromises()
    const tabBadges = wrapper.get('[aria-label="作品来源"]').findAll('button').map(btn => `${btn.get('.project-sources__label').text()}:${btn.get('.project-sources__count').text()}`)
    expect(tabBadges).toEqual(['全部:4', '剧集项目:1', '首页单次创作:1', '重制工坊:1', '视频编辑:1', '短剧出海:0'])
    const summaryItems = wrapper.findAll('.projects-summary__item')
    expect(summaryItems).toHaveLength(4)
    expect(summaryItems.map(item => `${item.get('h2').text()}:${item.get('p').text()}`)).toEqual([
      '作品总数:4',
      '制作中:2',
      '已有结果:2',
      '累计已花费:¥450.81',
    ])
    expect(wrapper.get('.projects-summary__item.is-cost').attributes('title')).toContain('3 条调用费用待结算')
    const cardCosts = wrapper.findAll('.project-overview-card').map(card => `${card.get('h2').text()}:${card.get('.project-overview-card__cost dd').text()}`)
    expect(cardCosts).toEqual([
      '刚发起的重制:待结算',
      '单次画面:¥3.21',
      '穿越明朝:¥447.40',
    ])
  } finally {
    wrapper.unmount()
    delete document.documentElement.dataset.appTheme
  }
})

it('switches between card and table view, strictly respects real project.cover without stealing assets, supports portrait 9:16 vs landscape 16:9 framing & aspect filter, and sanitizes legacy vendor labels', async () => {
  const portraitWithoutCover = {
    ...project(1, '竖屏短剧无封面', 'in_progress'),
    tags: ['都市高武', '系统成长'],
    aspect_ratio: '9:16',
  }
  const landscapeWithCover = {
    ...project(2, '横屏漫剧真封面', 'ready'),
    aspect_ratio: '16:9',
    cover: '/media/covers/real-cover.webp',
    cover_thumbnail: '/media/covers/real-cover-thumb.webp',
  }
  const portraitRemake = {
    ...project(3, '竖屏翻拍测试', 'in_progress'),
    workflow_kind: 'remake' as const,
    aspect_ratio: '9:16',
    remake: { source_count: 2, analyzed_count: 1, source_duration_seconds: 18.5, source_resolution: '1080×1920' },
  }
  const legacyErasure: ErasureTaskItem = {
    id: 'erase-sanitized',
    kind: 'remove_watermark',
    status: TaskStatusEnum.COMPLETED,
    stage: 'completed',
    progress: 100,
    source_filename: 'demo-clean.mp4',
    source_media_ref: '/media/video-erasure/uploads/demo.mp4',
    source_url: '/media/video-erasure/uploads/demo.mp4',
    result_media_ref: '/media/video-erasure/results/demo.mp4',
    result_url: '/media/video-erasure/results/demo.mp4',
    source_size_bytes: 2048,
    source_duration_seconds: 12,
    source_width: 1080,
    source_height: 1920,
    model_config_id: 7,
    model_name: 'WeNew Legacy Eraser',
    estimated_cost: 0.12,
    actual_cost: 0.12,
    created_at: '2026-10-20 10:00:00',
    updated_at: '2026-10-20 10:00:00',
  }

  vi.mocked(api.projectOverview).mockResolvedValue(response([portraitWithoutCover, landscapeWithCover, portraitRemake]))
  vi.mocked(api.erasureTasks).mockResolvedValue({
    code: 0,
    message: 'ok',
    data: { items: [legacyErasure], pagination: { total: 1, page: 1, page_size: 50, pages: 1 } },
  })

  let wrapper = render()
  await flushPromises()

  const cards = wrapper.findAll('.project-overview-card')
  expect(cards).toHaveLength(3)
  const noCoverCard = cards.find(c => c.get('h2').text() === '竖屏短剧无封面')!
  const realCoverCard = cards.find(c => c.get('h2').text() === '横屏漫剧真封面')!
  const remakeCard = cards.find(c => c.get('h2').text() === '竖屏翻拍测试')!

  // Strictly NO <img> when project.cover is unset; full-width editorial cover rendered (no floating black phone box!)
  expect(noCoverCard.find('img.project-overview-card__stage-img').exists()).toBe(false)
  expect(noCoverCard.classes()).toContain('is-portrait')
  expect(noCoverCard.find('.stage-editorial').exists()).toBe(true)

  // Real cover renders full bleed when aspect_ratio is 16:9
  expect(realCoverCard.classes()).toContain('is-landscape')
  expect(realCoverCard.get('img.project-overview-card__stage-img').attributes('src')).toContain('real-cover-thumb.webp')

  // Portrait remake without cover renders cohesive editorial cover with 9:16 ratio chip
  expect(remakeCard.classes()).toContain('is-portrait')
  expect(remakeCard.find('.stage-editorial').exists()).toBe(true)
  expect(remakeCard.text()).toContain('9:16')

  // Legacy vendor token is sanitized to vendor-neutral platform label
  expect(wrapper.text()).not.toContain('WeNew')
  expect(wrapper.text()).toContain('AI 视频去水印')

  // Filter by exact aspect ratios (9:16 vs 16:9)
  await wrapper.get('select[aria-label="画幅比例"]').setValue('9:16')
  expect(wrapper.findAll('.project-overview-card')).toHaveLength(2)
  expect(wrapper.findAll('.erasure-card')).toHaveLength(1)
  await wrapper.get('select[aria-label="画幅比例"]').setValue('16:9')
  expect(wrapper.findAll('.project-overview-card')).toHaveLength(1)
  expect(wrapper.get('.project-overview-card h2').text()).toBe('横屏漫剧真封面')
  await wrapper.get('select[aria-label="画幅比例"]').setValue('all')

  // Multi-field search matches tag ('系统成长')
  await wrapper.get('input[type="search"]').setValue('系统成长')
  expect(wrapper.findAll('.project-overview-card')).toHaveLength(1)
  expect(wrapper.get('.project-overview-card h2').text()).toBe('竖屏短剧无封面')
  await wrapper.get('input[type="search"]').setValue('')

  // Switch to Table View and verify persistence across remount
  await wrapper.get('button[data-view-mode="table"]').trigger('click')
  await flushPromises()
  expect(localStorage.getItem('projects-view-mode')).toBe('table')
  expect(wrapper.findAll('[data-test="projects-table-row"]')).toHaveLength(4)
  expect(wrapper.find('.projects-library__grid').exists()).toBe(false)

  wrapper.unmount()
  wrapper = render()
  await flushPromises()
  expect(wrapper.findAll('[data-test="projects-table-row"]')).toHaveLength(4)
  wrapper.unmount()
})

it.each(['light', 'dark'] as const)('integrates 短剧出海 tasks into 我的创作 (cards, table, polling, downloads) without double-counting project-linked dubbing costs (%s)', async theme => {
  vi.useFakeTimers()
  document.documentElement.dataset.appTheme = theme
  try {
    const projectLinkedDubbing: DubbingTaskItem = {
      id: 'dub-proj-1',
      status: TaskStatusEnum.COMPLETED,
      stage: 'completed',
      progress: 100,
      novel_id: 1,
      novel_name: '星河来信',
      chapter_id: 11,
      episode_number: 1,
      episode_title: '启程',
      source_filename: '星河来信-第1集.mp4',
      source_url: '/media/drama-dubbing/sources/ep1.mp4',
      result_video_url: '/media/drama-dubbing/results/ep1-en.mp4',
      result_audio_url: '/media/drama-dubbing/results/ep1-en.wav',
      result_subtitle_url: '/media/drama-dubbing/results/ep1-en.srt',
      poster_url: '/media/drama-dubbing/results/posters/ep1-preview.webp',
      poster_thumbnail_url: '/media/drama-dubbing/results/posters/ep1-thumb.webp',
      source_size_bytes: 2048,
      source_duration_seconds: 60,
      source_width: 1080,
      source_height: 1920,
      target_language: 'en',
      target_language_label: '英语 (en)',
      mode: 'auto',
      dialogue_enhancement: 'medium',
      output_format: 'wav',
      sample_rate: 44100,
      glossaries: [],
      estimated_cost: '3.2000',
      actual_cost: '3.2000',
      created_at: '2026-12-15T00:00:00Z',
      updated_at: '2026-12-15T00:01:00Z',
      finished_at: '2026-12-15T00:01:00Z',
    }
    const standaloneActiveDubbing: DubbingTaskItem = {
      id: 'dub-up-2',
      status: TaskStatusEnum.PROCESSING,
      stage: 'processing',
      progress: 45,
      novel_id: null,
      novel_name: null,
      source_filename: 'local-drama.mp4',
      source_url: '/media/drama-dubbing/sources/local.mp4',
      source_size_bytes: 1024,
      source_duration_seconds: 30,
      source_width: 1080,
      source_height: 1920,
      target_language: 'id',
      target_language_label: '印尼语 (id)',
      mode: 'auto',
      dialogue_enhancement: 'medium',
      output_format: 'wav',
      sample_rate: 44100,
      glossaries: [],
      estimated_cost: '1.6000',
      actual_cost: null,
      created_at: '2026-12-15T01:00:00Z',
      updated_at: '2026-12-15T01:00:00Z',
    }
    vi.mocked(api.billingProjects).mockResolvedValue({
      code: 0,
      message: 'ok',
      data: {
        // novel_id=1 total_cost (10.00) ALREADY includes projectLinkedDubbing (3.20)
        items: [{ novel_id: 1, novel_name: '星河来信', total_cost: 10.0, record_count: 3 }],
        pagination: { total: 1, page: 1, page_size: 100, pages: 1 },
      },
    })
    vi.mocked(api.dubbingTasks).mockResolvedValue({
      code: 0,
      message: 'ok',
      data: { items: [projectLinkedDubbing, standaloneActiveDubbing], pagination: { total: 2, page: 1, page_size: 60, pages: 1 } },
    })
    vi.mocked(api.dubbingTask).mockResolvedValue({
      code: 0,
      message: 'ok',
      data: {
        ...standaloneActiveDubbing,
        status: TaskStatusEnum.COMPLETED,
        stage: 'completed',
        progress: 100,
        result_video_url: '/media/drama-dubbing/results/local-id.mp4',
        actual_cost: '1.6000',
      },
    })
    vi.mocked(api.downloadDubbingArtifact).mockResolvedValue(undefined as never)
    vi.mocked(api.deleteDubbingTask).mockResolvedValue({ code: 0, message: 'ok', data: null })
    vi.mocked(appConfirm).mockResolvedValue(true)

    const wrapper = render()
    await flushPromises()

    // On '全部' tab: total spend is 10.00 (project 1) + 0 (active standalone) = ¥10.00 (projectLinkedDubbing 3.20 NOT double-counted!)
    expect(wrapper.get('.projects-summary__item.is-cost p').text()).toBe('¥10.00')
    expect(wrapper.findAll('.dubbing-card')).toHaveLength(2)

    // Switch to '短剧出海' tab
    await wrapper.get('[aria-label="作品来源"]').findAll('button').find(b => b.get('.project-sources__label').text() === '短剧出海')!.trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('45%')

    // Advance polling timer -> standaloneActiveDubbing finishes with actual_cost 1.60 -> tab spend becomes 3.20 + 1.60 = ¥4.80
    await vi.advanceTimersByTimeAsync(2500)
    await flushPromises()
    expect(wrapper.text()).toContain('¥4.80')

    // Back on '全部' tab: total spend is 10.00 + 1.60 (standalone only) = ¥11.60
    await wrapper.get('[aria-label="作品来源"]').findAll('button').find(b => b.get('.project-sources__label').text() === '全部')!.trigger('click')
    await flushPromises()
    expect(wrapper.get('.projects-summary__item.is-cost p').text()).toBe('¥11.60')

    // Play & download on 短剧出海 tab
    await wrapper.get('[aria-label="作品来源"]').findAll('button').find(b => b.get('.project-sources__label').text() === '短剧出海')!.trigger('click')
    await flushPromises()
    const firstCard = wrapper.findAll('.dubbing-card')[0]!
    expect(firstCard.find('video').exists()).toBe(false)
    await firstCard.get('.dubbing-card__play-trigger').trigger('click')
    expect(firstCard.get('video').attributes('src')).toBe('/media/drama-dubbing/results/ep1-en.mp4')
    await firstCard.get('.dubbing-card__switch button:nth-child(2)').trigger('click')
    expect(firstCard.get('video').attributes('src')).toBe('/media/drama-dubbing/sources/ep1.mp4')

    await firstCard.get('.dubbing-card__actions button').trigger('click')
    expect(api.downloadDubbingArtifact).toHaveBeenCalledWith('dub-proj-1', 'video', '星河来信-第1集-en.mp4')

    wrapper.unmount()
  } finally {
    vi.useRealTimers()
    delete document.documentElement.dataset.appTheme
  }
})

it.each(['light', 'dark'] as const)('pushes in the right episode split drawer without navigation or loading block, toggles closed on second click/collapse/Esc, plays finished episodes, and merges 作品库 filters & redirects (%s)', async theme => {
  document.documentElement.dataset.appTheme = theme
  const auth = useAuthStore()
  auth.enabled = true
  auth.memberships = [{ team_id: 1, role: 'admin' } as typeof auth.memberships[number]]
  auth.activeTeamId = 1

  const p1 = {
    ...project(1, '我的功法能自动修炼', 'ready'),
    portfolio_status: 'public' as const,
    portfolio_featured: true,
  }
  const p2 = {
    ...project(2, '待审核新剧', 'ready'),
    portfolio_status: 'pending' as const,
    portfolio_featured: false,
  }
  vi.mocked(api.projectOverview).mockResolvedValue(response([p1, p2]))

  let resolveEpisodes!: (val: Awaited<ReturnType<typeof api.projectEpisodes>>) => void
  vi.mocked(api.projectEpisodes).mockImplementationOnce(() => new Promise(resolve => { resolveEpisodes = resolve }))
  vi.mocked(api.workbenchBootstrap).mockResolvedValue({
    code: 0,
    message: 'ok',
    data: {
      chapter: {
        id: 101,
        novel_id: 1,
        number: 1,
        name: '第一章 零悟性',
        content: '测试原文',
        screenplay: '【第一场】青云宗测试大殿',
        created_at: '2026-12-20T10:00:00Z',
        updated_at: '2026-12-20T10:00:00Z',
      },
      assets: [{
        id: 11,
        novel_id: 1,
        asset_type: 1,
        canonical_name: '林逸',
        aliases: [],
        description: '',
        main_image: '/media/linyi.webp',
        created_at: '2026-12-20T10:00:00Z',
        updated_at: '2026-12-20T10:00:00Z',
      }],
      scenes: [{
        id: 501,
        chapter_id: 101,
        sequence: 1,
        description: '尖嘴猴腮弟子：醒了醒了，这废物没死。',
        prompt: '',
        duration: 8,
        asset_ids: [11],
        metadata: {},
        created_at: '2026-12-20T10:00:00Z',
        updated_at: '2026-12-20T10:00:00Z',
      }],
      videos: {
        501: [{
          id: 901,
          scene_id: 501,
          model_type: 1,
          status: TaskStatusEnum.COMPLETED,
          url: '/media/shot-501.mp4',
          metadata: { poster_thumbnail_url: '/media/shot-501.webp' },
          created_at: '2026-12-20T10:00:00Z',
          updated_at: '2026-12-20T10:00:00Z',
        }],
      },
    },
  })

  const { finishedApi } = await import('@/features/finished-episodes/api')
  const { workApi } = await import('@/features/portfolio/api')
  const versionsSpy = vi.spyOn(finishedApi, 'versions').mockResolvedValue({
    code: 0,
    message: 'ok',
    data: [{ id: 701, revision: 2, completed_at: '2026-12-20T10:00:00Z', duration: 150, width: 1080, height: 1920, fps: 24 }],
  })
  const workDetailSpy = vi.spyOn(workApi, 'detail').mockResolvedValue({
    code: 0,
    message: 'ok',
    data: {
      project_id: 1,
      title: '我的功法能自动修炼',
      description: '',
      category: '玄幻',
      tags: ['玄幻'],
      status: 'public',
      featured: true,
      featured_order: 1,
      revision: 3,
      episode_count: 1,
      duration: 150,
      resolution: '1080×1920',
      cover_export_id: 701,
      cover_chapter_id: 101,
      producer: '测试团队',
      archived_at: '2026-12-20T10:00:00Z',
      updated_at: '2026-12-20T10:00:00Z',
      last_action: 'publish',
      can_edit: true,
      can_manage: true,
      episodes: [{
        chapter_id: 101,
        number: 1,
        title: '第一章 零悟性',
        published_id: 701,
        version: { id: 701, revision: 2, completed_at: '2026-12-20T10:00:00Z', duration: 150, width: 1080, height: 1920, fps: 24 },
      }],
    },
  })

  const wrapper = render()
  try {
    await flushPromises()

    // 1. Portfolio filters absorbed into 我的创作 (已公开 / 待审核 / 首页推荐)
    await wrapper.get('select[aria-label="创作状态"]').setValue('public')
    expect(wrapper.findAll('.project-overview-card').map(c => c.get('h2').text())).toEqual(['我的功法能自动修炼'])
    await wrapper.get('select[aria-label="创作状态"]').setValue('pending_review')
    expect(wrapper.findAll('.project-overview-card').map(c => c.get('h2').text())).toEqual(['待审核新剧'])
    await wrapper.get('select[aria-label="创作状态"]').setValue('featured')
    expect(wrapper.findAll('.project-overview-card').map(c => c.get('h2').text())).toEqual(['我的功法能自动修炼'])
    await wrapper.get('select[aria-label="创作状态"]').setValue('all')

    // 2. Click project card -> immediately opens left-sliding drawer WITHOUT blocking loading spinner
    const targetCard = wrapper.findAll('.project-overview-card').find(c => c.get('h2').text() === '我的功法能自动修炼')!
    expect(wrapper.get('[data-test="project-episodes-drawer-layer"]').classes()).not.toContain('is-open')

    await targetCard.get('.project-overview-card__link').trigger('click')
    expect(wrapper.get('[data-test="project-episodes-drawer-layer"]').classes()).toContain('is-open')
    expect(targetCard.classes()).toContain('is-active')
    // Frame 0 optimistic shell already shows title & episode list before projectEpisodes resolves
    expect(wrapper.get('[data-test="project-episodes-drawer"]').text()).toContain('我的功法能自动修炼')
    expect(wrapper.findAll('[data-test="drawer-episode-item"]')).toHaveLength(5)

    // Hydrate real per-episode progress data
    resolveEpisodes({
      code: 0,
      message: 'ok',
      data: {
        novel_id: 1,
        asset_count: 8,
        completed_episode_count: 1,
        total_chapter_count: 2,
        failed_shot_total: 1,
        active_shot_total: 0,
        portfolio_status: 'public',
        portfolio_featured: true,
        portfolio_featured_order: 1,
        portfolio_revision: 3,
        episodes: [
          {
            chapter_id: 101,
            number: 1,
            title: '第一章 零悟性',
            has_content: true,
            has_script: true,
            shot_count: 1,
            ready_shot_count: 1,
            active_shot_count: 0,
            failed_shot_count: 0,
            duration_seconds: 150,
            segments: ['ready'],
            state: 'finished',
            latest_export: { id: 701, revision: 2, completed_at: '2026-12-20T10:00:00Z', duration: 150, width: 1080, height: 1920, fps: 24, published: true },
          },
          {
            chapter_id: 102,
            number: 2,
            title: '第二章 杂役房',
            has_content: true,
            has_script: true,
            shot_count: 4,
            ready_shot_count: 1,
            active_shot_count: 0,
            failed_shot_count: 1,
            duration_seconds: 24,
            segments: ['ready', 'failed', 'pending', 'pending'],
            state: 'failed',
            latest_export: null,
          },
        ],
      },
    })
    await flushPromises()

    expect(wrapper.findAll('[data-test="drawer-episode-item"]')).toHaveLength(2)
    expect(wrapper.get('[data-test="project-episodes-drawer"]').text()).toContain('第一章 零悟性')
    expect(wrapper.get('[data-test="project-episodes-drawer"]').text()).toContain('1 镜失败')
    expect(wrapper.findAll('[data-test="drawer-shot-card"]')).toHaveLength(1)
    expect(wrapper.get('[data-test="drawer-shot-card"]').text()).toContain('✓ 视频已生成')

    // Switch to Screenplay tab
    await wrapper.get('[data-test="drawer-tab-script"]').trigger('click')
    expect(wrapper.get('[data-test="project-episodes-drawer"]').text()).toContain('【第一场】青云宗测试大殿')

    // 3. Click active project card again -> smoothly retracts/closes drawer
    await targetCard.get('.project-overview-card__link').trigger('click')
    expect(wrapper.get('[data-test="project-episodes-drawer-layer"]').classes()).not.toContain('is-open')
    expect(targetCard.classes()).not.toContain('is-active')

    // 4. Click "查看成片" button -> opens drawer directly on [成片] tab with inline player & portfolio bar
    await targetCard.get('[data-test="project-finished-trigger"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-test="project-episodes-drawer-layer"]').classes()).toContain('is-open')
    expect(wrapper.find('[data-test="drawer-finished-player"]').exists()).toBe(true)

    await wrapper.get('[data-test="drawer-publish-toggle"]').trigger('click')
    expect(wrapper.get('[data-test="drawer-publish-bar"]').text()).toContain('取消首页推荐')

    // Close via Escape key
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
    await flushPromises()
    expect(wrapper.get('[data-test="project-episodes-drawer-layer"]').classes()).not.toContain('is-open')

    // 5. Legacy /finished-library routes redirect cleanly to /projects while /works/:projectId stays public,
    // and real Vue Router card clicks stay on /projects without navigating away.
    const { createMemoryHistory, createRouter } = await import('vue-router')
    const { default: router } = await import('@/router')
    const libResolved = router.resolve('/finished-library?filter=featured')
    expect(libResolved.matched[0]?.redirect).toBeTruthy()
    const publicResolved = router.resolve('/works/1')
    expect(publicResolved.name).toBe('public-work')

    const realRouter = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/projects', name: 'projects', component: DashboardPage },
        { path: '/create/short-drama', component: { template: '<div />' } },
        { path: '/create/short-drama/agent/:projectId', name: 'short-drama-agent', component: { template: '<div>Agent</div>' } },
        { path: '/create/short-drama/manual/:projectId', name: 'short-drama-manual', component: { template: '<div />' } },
        { path: '/create/short-drama/storyboard/:projectId', name: 'short-drama-storyboard', component: { template: '<div />' } },
        { path: '/create/short-drama/video/:projectId', name: 'short-drama-video', component: { template: '<div />' } },
        { path: '/works/:projectId', name: 'public-work', component: { template: '<div />' } },
      ],
    })
    await realRouter.push('/projects')
    await realRouter.isReady()
    vi.mocked(api.projectEpisodes).mockResolvedValueOnce({
      code: 0,
      message: 'ok',
      data: {
        novel_id: 1,
        asset_count: 2,
        completed_episode_count: 1,
        total_chapter_count: 1,
        failed_shot_total: 0,
        active_shot_total: 0,
        portfolio_status: 'public',
        portfolio_featured: true,
        portfolio_featured_order: 1,
        portfolio_revision: 3,
        episodes: [],
      },
    })
    const routedWrapper = mount(DashboardPage, { global: { plugins: [realRouter] } })
    await flushPromises()
    await routedWrapper.get('.project-overview-card__link').trigger('click')
    await flushPromises()
    expect(realRouter.currentRoute.value.path).toBe('/projects')
    expect(routedWrapper.get('[data-test="project-episodes-drawer-layer"]').classes()).toContain('is-open')
    routedWrapper.unmount()
  } finally {
    wrapper.unmount()
    versionsSpy.mockRestore()
    workDetailSpy.mockRestore()
    delete document.documentElement.dataset.appTheme
  }
})
