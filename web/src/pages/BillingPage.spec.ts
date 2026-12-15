import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia } from 'pinia'
import { api } from '@/api'
import { useAuthStore } from '@/features/auth/authStore'
import BillingPage from './BillingPage.vue'

vi.mock('@/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api')>()
  return {
    ...actual,
    api: {
      ...actual.api,
      billingSummary: vi.fn(),
      billingProjects: vi.fn(),
      billingRecords: vi.fn(),
      billingRecordDetails: vi.fn(),
      exportBillingRecords: vi.fn(),
    },
    statusLabel: vi.fn((status?: number) => (status ? String(status) : '未知')),
  }
})

describe('BillingPage', () => {
  beforeEach(() => vi.clearAllMocks())

  it('refreshes settled amounts in place while a conversation is expanded', async () => {
    vi.useFakeTimers()
    const summary = { total_cost: 0, total_records: 1, pending_records: 1, by_billing_type: [], by_task_type: [], by_model: [], daily_trend: [] }
    const pagination = { total: 1, page: 1, page_size: 20, pages: 1 }
    const record = { id: 1, novel_id: 1, task_type: 7, billing_type: 'text' as const, model: 'nv-1', usage: {},
      cost: 0, currency: 'CNY', status: 3, created_at: '', updated_at: '', record_kind: 'agent_conversation' as const,
      conversation_id: 4, settlement_status: 'pending' as const }
    vi.mocked(api.billingSummary).mockResolvedValue({ code: 0, message: '', data: summary })
    vi.mocked(api.billingProjects).mockResolvedValue({ code: 0, message: '', data: { items: [], pagination } })
    vi.mocked(api.billingRecords).mockResolvedValue({ code: 0, message: '', data: { items: [record], pagination } })
    vi.mocked(api.billingRecordDetails).mockResolvedValue({ code: 0, message: '', data: { items: [], pagination } })
    const wrapper = mount(BillingPage, { global: { plugins: [createPinia()] } })
    try {
      await flushPromises()
      const toggle = wrapper.get('.conversation-record-toggle')
      await toggle.trigger('click')
      expect(toggle.attributes('aria-expanded')).toBe('true')
      expect(wrapper.get('.data-table tbody tr').text()).toContain('待结算')
      vi.mocked(api.billingSummary).mockResolvedValue({ code: 0, message: '', data: { ...summary, total_cost: .3, pending_records: 0 } })
      vi.mocked(api.billingRecords).mockResolvedValue({ code: 0, message: '', data: { pagination, items: [{
        ...record, cost: .3, balance_after: '786.72', settlement_status: 'settled',
      }] } })
      await vi.advanceTimersByTimeAsync(5000)
      await flushPromises()
      expect(wrapper.get('.conversation-record-toggle').attributes('aria-expanded')).toBe('true')
      expect(wrapper.get('.data-table tbody tr').text()).toContain('¥0.3000')
      expect(wrapper.get('.data-table tbody tr').text()).toContain('扣后余额 ¥786.72')
      expect(wrapper.get('.data-table tbody tr').text()).not.toContain('待结算')
    } finally {
      wrapper.unmount()
      vi.useRealTimers()
    }
  })

  it('opens the unified user Cost Dashboard directly without redundant statements tabs and exports CSV', async () => {
    vi.mocked(api.billingSummary).mockResolvedValue({ code: 0, message: '', data: {
      total_cost: 12.5, total_records: 3, by_billing_type: [], by_task_type: [], by_model: [], daily_trend: [],
    } })
    vi.mocked(api.billingProjects).mockResolvedValue({ code: 0, message: '', data: { items: [], pagination: { total: 0, page: 1, page_size: 20, pages: 0 } } })
    vi.mocked(api.billingRecords).mockResolvedValue({ code: 0, message: '', data: {
      items: [{ id: 1, novel_id: 1, task_type: 4, billing_type: 'video', model: 'jm-sd-2.5', usage: { seconds: 5 }, cost: 12.5, balance_after: '188.50', currency: 'CNY', status: 3, created_at: '2026-12-12 10:00:00', updated_at: '2026-12-12 10:02:00' }],
      pagination: { total: 1, page: 1, page_size: 20, pages: 1 },
    } })
    vi.mocked(api.exportBillingRecords).mockResolvedValue(undefined)
    const pinia = createPinia()
    useAuthStore(pinia).$patch({ enabled: true, user: { id: 1, username: 'admin', nickname: '', avatar_url: '', is_super_admin: true } })
    const wrapper = mount(BillingPage, { global: { plugins: [pinia], stubs: { RouterLink: true } } })
    await flushPromises()
    expect(wrapper.find('[aria-label="消费账单"]').exists()).toBe(false)
    expect(wrapper.find('.data-table').exists()).toBe(true)
    expect(wrapper.text()).toContain('扣后余额 ¥188.50')
    await wrapper.get('[data-test="export-cost-csv"]').trigger('click')
    await flushPromises()
    expect(api.exportBillingRecords).toHaveBeenCalledOnce()
    wrapper.unmount()
  })
  it('渲染汇总卡片与项目成本表', async () => {
    vi.mocked(api.billingSummary).mockResolvedValue({
      code: 0, message: 'ok',
      data: { total_cost: 3.0035, total_records: 3, by_billing_type: [], by_task_type: [], by_model: [], daily_trend: [] },
    })
    vi.mocked(api.billingProjects).mockResolvedValue({
      code: 0, message: 'ok',
      data: { items: [{ novel_id: 1, novel_name: '项目A', total_cost: 3.0035, record_count: 3 }], pagination: { total: 1, page: 1, page_size: 20, pages: 1 } },
    })
    vi.mocked(api.billingRecords).mockResolvedValue({
      code: 0, message: 'ok',
      data: { items: [], pagination: { total: 0, page: 1, page_size: 20, pages: 0 } },
    })

    const wrapper = mount(BillingPage, {
      global: {
        plugins: [createPinia()],
        stubs: { RouterLink: true, AppSelect: { template: '<div class="app-select-stub"><slot /></div>' } },
      },
    })
    await flushPromises()

    expect(wrapper.text()).toContain('总成本')
    expect(wrapper.text()).toContain('¥3.00')
  })

  it('shows one conversation row and loads its original records only when expanded', async () => {
    const group = { id: 20, novel_id: 1, task_type: 7, billing_type: 'text' as const, model: 'first、second',
      usage: { input_tokens: 3000, output_tokens: 200, requests: 6 }, cost: 0.3, currency: 'CNY',
      status: 3, statuses: [3, 4], created_at: '2026-09-22', updated_at: '2026-09-22',
      record_kind: 'agent_conversation' as const, conversation_id: 4, turn_count: 2, record_count: 2,
      pricing_snapshot: { discount: 0.5 } }
    vi.mocked(api.billingSummary).mockResolvedValue({ code: 0, message: '', data: {
      total_cost: 0.3, total_records: 2, by_billing_type: [], by_task_type: [], by_model: [], daily_trend: [],
    } })
    vi.mocked(api.billingProjects).mockResolvedValue({ code: 0, message: '', data: {
      items: [{ novel_id: 1, novel_name: '项目A', total_cost: 0.3, record_count: 2 }],
      pagination: { total: 1, page: 1, page_size: 100, pages: 1 },
    } })
    vi.mocked(api.billingRecords).mockResolvedValue({ code: 0, message: '', data: {
      items: [group], pagination: { total: 1, page: 1, page_size: 20, pages: 1 },
    } })
    vi.mocked(api.billingRecordDetails).mockResolvedValue({ code: 0, message: '', data: {
      items: [{ ...group, id: 19, model: 'first', cost: 0.1, record_kind: 'call' }, { ...group, model: 'second', cost: 0.2, record_kind: 'call' }],
      pagination: { total: 2, page: 1, page_size: 20, pages: 1 },
    } })
    const wrapper = mount(BillingPage, { global: { plugins: [createPinia()] } })
    await flushPromises()
    expect(wrapper.findAll('.data-table > tbody > tr')).toHaveLength(1)
    expect(wrapper.text()).toContain('会话 4 · 2 轮对话')
    expect(wrapper.text()).toContain('含失败记录')
    expect(wrapper.find('.discount-chip').exists()).toBe(false)
    expect(api.billingRecordDetails).not.toHaveBeenCalled()
    const toggle = wrapper.get('[aria-label="查看会话 4 费用明细"]')
    await toggle.trigger('click')
    await flushPromises()
    expect(api.billingRecordDetails).toHaveBeenCalledWith(20, { novel_id: 1, page: 1, page_size: 20 })
    expect(wrapper.get('[aria-label="会话费用明细"]').text()).toContain('共 2 条原始记录')
    await toggle.trigger('click')
    expect(wrapper.find('[aria-label="会话费用明细"]').exists()).toBe(false)
    wrapper.unmount()
  })
})

it('lists enhancement usage separately and preserves an unknown-usage warning', async () => {
  vi.mocked(api.billingSummary).mockResolvedValue({ code: 0, message: '', data: {
    total_cost: 0.416667, total_records: 2, by_billing_type: [{ billing_type: 'media_processing', cost: 0.416667 }],
    by_task_type: [], by_model: [], daily_trend: [],
  } })
  vi.mocked(api.billingProjects).mockResolvedValue({ code: 0, message: '', data: {
    items: [], pagination: { total: 0, page: 1, page_size: 20, pages: 0 },
  } })
  const record = { id: 1, novel_id: 1, task_type: 8, billing_type: 'media_processing' as const, model: 'enhance-video-generative',
    usage: { seconds: 5, fps: 24, resolution: '1080p' }, cost: 0.416667, currency: 'CNY', status: 3, created_at: '', updated_at: '' }
  vi.mocked(api.billingRecords).mockResolvedValue({ code: 0, message: '', data: {
    items: [record, { ...record, id: 2, usage: { missing_usage: true }, cost: 0 }],
    pagination: { total: 2, page: 1, page_size: 20, pages: 1 },
  } })
  const wrapper = mount(BillingPage, { global: { plugins: [createPinia()] } })
  await flushPromises()
  expect(wrapper.text()).toContain('画质增强')
  expect(wrapper.text()).toContain('5s · 1080p · 24fps')
  expect(wrapper.text()).toContain('用量正在同步')
  expect(wrapper.text()).toContain('费用待结算')
  expect(wrapper.text()).not.toContain('任务 8')
  wrapper.unmount()
})

  it.each(['light', 'dark'])('中文调用流水显示语音识别名称和实际用量（%s）', async theme => {
    const previousTheme = document.documentElement.dataset.appTheme
    document.documentElement.dataset.appTheme = theme
    vi.mocked(api.billingSummary).mockResolvedValue({
      code: 0, message: '', data: { total_cost: 0.0451, total_records: 1, by_billing_type: [], by_task_type: [], by_model: [], daily_trend: [] },
    })
    vi.mocked(api.billingProjects).mockResolvedValue({
      code: 0, message: '', data: { items: [], pagination: { total: 0, page: 1, page_size: 20, pages: 0 } },
    })
    vi.mocked(api.billingRecords).mockResolvedValue({
      code: 0, message: '', data: {
        items: [{
          id: 1, novel_id: 1, task_type: 9, billing_type: 'asr', model: 'volc-seedasr-2.0',
          task_display_id: 'asr-task-001',
          submitted_at: '2026-12-11 16:04:20',
          finished_at: '2026-12-11 16:07:20',
          progress: 100,
          group_name: '火山 SeedASR 语音识别分组',
          usage: { duration_seconds: 180.25 }, duration_seconds: 180, cost: 0.0451,
          currency: 'CNY', status: 3, created_at: '2026-12-11 16:04:20', updated_at: '2026-12-11 16:07:20',
        }],
        pagination: { total: 1, page: 1, page_size: 20, pages: 1 },
      },
    })
    const pinia = createPinia()
    useAuthStore(pinia).$patch({ enabled: true })
    const wrapper = mount(BillingPage, { global: { plugins: [pinia], stubs: { AppSelect: true } } })
    try {
      await flushPromises()
      const rowText = wrapper.get('.data-table > tbody > tr').text()
      expect(rowText).toContain('语音识别')
      expect(rowText).toContain('volc-seedasr-2.0')
      expect(rowText).toContain('火山 SeedASR 语音识别分组')
      expect(rowText).toContain('180.25 秒')
      expect(rowText).toContain('3 分 0 秒')
      expect(rowText).toContain('100%')
    } finally {
      wrapper.unmount()
      if (previousTheme) document.documentElement.dataset.appTheme = previousTheme
      else delete document.documentElement.dataset.appTheme
    }
  })

  it('opens local video and image preview modal with task ID, timestamps, progress, and group info', async () => {
    vi.mocked(api.billingSummary).mockResolvedValue({
      code: 0,
      message: '',
      data: {
        total_cost: 6.624,
        total_records: 2,
        completed_records: 2,
        avg_duration_seconds: 216.8,
        by_billing_type: [
          { billing_type: 'video', cost: 6.6, record_count: 1 },
          { billing_type: 'image', cost: 0.024, record_count: 1 },
        ],
        by_task_type: [],
        by_model: [{ model: 'JM SD 2.5 Flash', billing_type: 'video', cost: 6.6, record_count: 1 }],
        by_group: [{ group_id: 14, group_name: '即梦 JM SD 2.5 · 按秒（官方1.8折）', cost: 6.6, record_count: 1 }],
        daily_trend: [{ date: '2026-12-11', cost: 6.624, count: 2, video_cost: 6.6, image_cost: 0.024 }],
        available_groups: [{ group_key: '即梦 JM SD 2.5 · 按秒（官方1.8折）', group_name: '即梦 JM SD 2.5 · 按秒（官方1.8折）', count: 1 }],
        available_models: ['JM SD 2.5 Flash'],
      },
    })
    vi.mocked(api.billingProjects).mockResolvedValue({
      code: 0,
      message: '',
      data: { items: [{ novel_id: 98, novel_name: '全球高武短剧', total_cost: 6.624, record_count: 2 }], pagination: { total: 1, page: 1, page_size: 20, pages: 1 } },
    })
    vi.mocked(api.billingRecords).mockResolvedValue({
      code: 0,
      message: '',
      data: {
        items: [
          {
            id: 1113,
            novel_id: 98,
            task_type: 4,
            billing_type: 'video',
            ai_task_id: '3b42fed0-036e-4ff2-87d7-5ff82f554216',
            task_display_id: '3b42fed0-036e-4ff2-87d7-5ff82f554216',
            video_id: 138,
            model_name: 'JM SD 2.5 Flash',
            model: 'jm-sd-2.5-flash',
            group_name: '即梦 JM SD 2.5 · 按秒（官方1.8折）',
            submitted_at: '2026-12-11 16:12:48',
            finished_at: '2026-12-11 16:19:40',
            duration_seconds: 412.5,
            progress: 100,
            preview_kind: 'video',
            media_urls: ['/media/videos/138.mp4'],
            prompt_preview: '高中教室午后阳光斜射，少年方平猛然抬头',
            usage: { seconds: 10, resolution: '720p' },
            cost: 6.6,
            currency: 'CNY',
            status: 3,
            created_at: '2026-12-11 16:12:55',
            updated_at: '2026-12-11 16:19:40',
          },
          {
            id: 1109,
            novel_id: 98,
            task_type: 2,
            billing_type: 'image',
            ai_task_id: 'd77c378a-b449-493c-8d39-d8db940eb056',
            task_display_id: 'd77c378a-b449-493c-8d39-d8db940eb056',
            model_name: 'gpt-image-2.5',
            model: 'gpt-image-2.5',
            group_name: 'GPT Image 2 / 2.5 / 2.6 生图 · 按张（官方1折）',
            submitted_at: '2026-12-11 15:52:06',
            finished_at: '2026-12-11 15:52:28',
            duration_seconds: 21.0,
            progress: 100,
            preview_kind: 'image',
            media_urls: ['/media/assets/851_generation_d77c378a.png'],
            usage: { image_count: 1, clarity: '1K' },
            cost: 0.024,
            currency: 'CNY',
            status: 3,
            created_at: '2026-12-11 15:52:06',
            updated_at: '2026-12-11 15:52:28',
          },
        ],
        pagination: { total: 2, page: 1, page_size: 20, pages: 1 },
      },
    })

    const wrapper = mount(BillingPage, { global: { plugins: [createPinia()] } })
    await flushPromises()

    // Charts & KPIs render
    expect(wrapper.text()).toContain('每日费用与调用趋势')
    expect(wrapper.text()).toContain('费用结构与分组排行')
    expect(wrapper.text()).toContain('6 分 53 秒')

    // Click 预览视频 -> verify HTML5 video modal opens on body with local /media/videos/138.mp4
    await wrapper.get('[data-test="preview-video-btn"]').trigger('click')
    await flushPromises()
    const videoEl = document.body.querySelector('[data-test="billing-local-video-player"]') as HTMLVideoElement | null
    expect(videoEl).not.toBeNull()
    expect(videoEl?.getAttribute('src')).toContain('/media/videos/138.mp4')
    expect(document.body.textContent).toContain('3b42fed0-036e-4ff2-87d7-5ff82f554216')
    expect(document.body.textContent).toContain('高中教室午后阳光斜射')

    // Close modal, then click 查看图片 -> verify local image preview renders
    ;(document.body.querySelector('[data-test="close-billing-detail"]') as HTMLButtonElement).click()
    await flushPromises()
    await wrapper.get('[data-test="preview-image-btn"]').trigger('click')
    await flushPromises()
    const imgEl = document.body.querySelector('[data-test="billing-local-image-preview"]') as HTMLImageElement | null
    expect(imgEl).not.toBeNull()
    expect(imgEl?.getAttribute('src')).toContain('/media/assets/851_generation_d77c378a.png')

    wrapper.unmount()
  })

it('renders the table inside a horizontal scroll container and keeps source badge from wrapping', async () => {
  vi.mocked(api.billingSummary).mockResolvedValue({
    code: 0, message: '', data: { total_cost: 1.2, total_records: 1, by_billing_type: [], by_task_type: [], by_model: [], daily_trend: [] },
  })
  vi.mocked(api.billingProjects).mockResolvedValue({
    code: 0, message: '', data: { items: [], pagination: { total: 0, page: 1, page_size: 20, pages: 0 } },
  })
  vi.mocked(api.billingRecords).mockResolvedValue({
    code: 0, message: '', data: {
      items: [{
        id: 101, novel_id: 1, task_type: 1, billing_type: 'video', model: 'wan3',
        usage: { seconds: 5 }, duration_seconds: 5, cost: 1.2, cost_source: 'balance',
        currency: 'CNY', status: 3, created_at: '2026-11-06 16:09:37', updated_at: '',
      }],
      pagination: { total: 1, page: 1, page_size: 20, pages: 1 },
    },
  })
  const pinia = createPinia()
  useAuthStore(pinia).$patch({ enabled: true })
  const wrapper = mount(BillingPage, { global: { plugins: [pinia], stubs: { AppSelect: true } } })
  try {
    await flushPromises()
    expect(wrapper.find('.data-table-wrapper').exists()).toBe(true)
    const badge = wrapper.find('.source-badge')
    expect(badge.exists()).toBe(true)
    expect(badge.text()).toBe('团队余额')
    expect(badge.classes()).toContain('is-balance')
  } finally {
    wrapper.unmount()
  }
})


it.each(['light','dark'])('uses the compact consumption console for the platform deployment (%s)', async theme => {
  document.documentElement.dataset.appTheme = theme
  vi.mocked(api.billingSummary).mockResolvedValue({ code: 0, message: '', data: {
    total_cost: 8.13, total_records: 40, by_billing_type: [], by_task_type: [], by_model: [], daily_trend: [],
  } })
  vi.mocked(api.billingProjects).mockResolvedValue({ code: 0, message: '', data: { items: [], pagination: { total: 0, page: 1, page_size: 20, pages: 0 } } })
  vi.mocked(api.billingRecords).mockResolvedValue({ code: 0, message: '', data: { items: [], pagination: { total: 0, page: 1, page_size: 20, pages: 0 } } })
  const pinia = createPinia()
  useAuthStore(pinia).$patch({deploymentRole:'platform',enabled:true,user:{id:1,username:'admin',nickname:'',avatar_url:'',is_super_admin:true}})
  const wrapper = mount(BillingPage,{global:{plugins:[pinia], stubs: { RouterLink: true }}})
  await flushPromises()
  expect(wrapper.classes()).toContain('is-platform-console')
  expect(wrapper.get('h1').text()).toBe('消费记录')
  expect(wrapper.text()).not.toContain('COST & USAGE ANALYTICS')
  expect(wrapper.text()).toContain('¥8.13')
  wrapper.unmount()
  delete document.documentElement.dataset.appTheme
})

it.each(['light', 'dark'] as const)('sparsifies dense daily trend X-axis date ticks while revealing hovered bar date without neighbor overlap (%s)', async theme => {
  document.documentElement.dataset.appTheme = theme
  const denseTrend = Array.from({ length: 28 }, (_, idx) => {
    const day = String(idx + 1).padStart(2, '0')
    return {
      date: `2026-11-${day}`,
      cost: idx === 13 ? 87.0 : 4.5,
      count: idx + 1,
      video_cost: 3.0,
      image_cost: 0.5,
      text_cost: idx === 13 ? 83.5 : 1.0,
      other_cost: 0,
    }
  })
  vi.mocked(api.billingSummary).mockResolvedValue({
    code: 0,
    message: 'ok',
    data: {
      total_cost: 208.5,
      total_records: 28,
      by_billing_type: [],
      by_task_type: [],
      by_model: [],
      daily_trend: denseTrend,
    },
  })
  vi.mocked(api.billingProjects).mockResolvedValue({
    code: 0,
    message: 'ok',
    data: { items: [], pagination: { total: 0, page: 1, page_size: 20, pages: 0 } },
  })
  vi.mocked(api.billingRecords).mockResolvedValue({
    code: 0,
    message: 'ok',
    data: { items: [], pagination: { total: 0, page: 1, page_size: 20, pages: 0 } },
  })

  const wrapper = mount(BillingPage, { global: { plugins: [createPinia()], stubs: { RouterLink: true } } })
  try {
    await flushPromises()
    const cols = wrapper.findAll('.trend-bar-col')
    expect(cols).toHaveLength(28)

    const visibleTexts = cols
      .map(col => col.get('.trend-x-label').text().trim())
      .filter(Boolean)
    // Sparsified to <= 8 readable ticks, always preserving start (11-01) and end (11-28)
    expect(visibleTexts.length).toBeLessThanOrEqual(8)
    expect(visibleTexts[0]).toBe('11-01')
    expect(visibleTexts[visibleTexts.length - 1]).toBe('11-28')

    // Hovering bar index 13 (11-14) reveals 11-14 and suppresses adjacent tick index 12 (11-13) so labels never collide
    await cols[13]!.trigger('mouseenter')
    expect(cols[13]!.get('.trend-x-label').text()).toBe('11-14')
    expect(cols[13]!.get('.trend-x-label').classes()).toContain('is-hovered')
    expect(cols[12]!.get('.trend-x-label').text()).toBe('')
  } finally {
    wrapper.unmount()
    delete document.documentElement.dataset.appTheme
  }
})
