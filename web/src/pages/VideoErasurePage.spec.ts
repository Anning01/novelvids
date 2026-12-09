import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import CreationConfigBar from '@/components/CreationConfigBar.vue'
import CreationEntryShell from '@/components/CreationEntryShell.vue'
import VideoErasurePage from './VideoErasurePage.vue'
import { api } from '@/api'

describe('VideoErasurePage', () => {
  const originalCreateObjectURL = URL.createObjectURL
  const originalRevokeObjectURL = URL.revokeObjectURL

  beforeEach(() => {
    URL.createObjectURL = vi.fn(() => 'blob:preview-video')
    URL.revokeObjectURL = vi.fn()
  })

  afterEach(() => {
    vi.restoreAllMocks()
    URL.createObjectURL = originalCreateObjectURL
    URL.revokeObjectURL = originalRevokeObjectURL
    delete document.documentElement.dataset.appTheme
  })

  it.each([
    ['remove_watermark', 'dark'],
    ['remove_subtitles', 'light'],
  ] as const)('shares CreationEntryShell and CreationConfigBar layout and submits %s into /projects (%s)', async (kind, theme) => {
    document.documentElement.dataset.appTheme = theme

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/create/watermark-removal', component: VideoErasurePage, props: { kind: 'remove_watermark' } },
        { path: '/create/subtitle-removal', component: VideoErasurePage, props: { kind: 'remove_subtitles' } },
        { path: '/projects', component: { template: '<div>projects</div>' } },
      ],
    })
    await router.push(kind === 'remove_watermark' ? '/create/watermark-removal' : '/create/subtitle-removal')
    const pushSpy = vi.spyOn(router, 'push')

    const capsSpy = vi.spyOn(api, 'erasureCapabilities').mockResolvedValue({
      code: 0,
      data: {
        kind,
        extensions: ['mp4', 'mov'],
        max_bytes: 3 * 1024 ** 3,
        max_width: 1920,
        max_height: 1080,
        models: [
          {
            id: 7,
            name: 'WeNew Auto',
            model: kind,
            api_protocol: 'novelvids',
            price_per_second: 0.02,
            discount: 0.5,
            discount_description: '限时 5 折',
            concurrency: 2,
          },
        ],
      },
    } as never)

    const uploadSpy = vi.spyOn(api, 'uploadErasureVideo').mockResolvedValue({
      code: 0,
      data: {
        source_media_ref: '/media/video-erasure/uploads/sample.mp4',
        source_filename: 'sample.mp4',
        size_bytes: 2 * 1024 * 1024,
        duration_seconds: 10.5,
        width: 1080,
        height: 1920,
      },
    } as never)

    const createSpy = vi.spyOn(api, 'createErasureTask').mockResolvedValue({
      code: 0,
      data: { id: `task-${kind}` },
    } as never)

    const wrapper = mount(VideoErasurePage, {
      props: { kind },
      global: { plugins: [router] },
    })
    await flushPromises()

    expect(wrapper.findComponent(CreationEntryShell).exists()).toBe(true)
    expect(wrapper.findComponent(CreationConfigBar).exists()).toBe(true)
    expect(capsSpy).toHaveBeenCalledWith(kind)
    expect(wrapper.text()).toContain('¥0.01/秒')
    expect(wrapper.text()).toContain('限时 5 折')

    const input = wrapper.get('input[type="file"]')
    const file = new File([new Uint8Array(1024)], 'sample.mp4', { type: 'video/mp4' })
    Object.defineProperty(input.element, 'files', { value: [file], configurable: true })
    await input.trigger('change')
    await flushPromises()

    expect(uploadSpy).toHaveBeenCalledWith(file)
    expect(wrapper.text()).toContain('10.50 秒')
    expect(wrapper.text()).toContain('1080×1920')
    expect(wrapper.get('.erasure-summary-cost').text()).toBe('¥0.1050')
    expect(wrapper.find('video.stage-video').exists()).toBe(true)

    const presetBtn = wrapper.find('[data-preset="bottom-subtitle"], [data-preset="top-left-wm"]')
    await presetBtn.trigger('click')
    await flushPromises()

    await wrapper.get('form.erasure-form').trigger('submit')
    await flushPromises()

    expect(createSpy).toHaveBeenCalledWith(expect.objectContaining({
      kind,
      model_config_id: 7,
      source_filename: 'sample.mp4',
      duration_seconds: 10.5,
      params: expect.objectContaining({
        mode: 'regions',
        regions: expect.arrayContaining([expect.objectContaining({ unit: 'ratio' })]),
      }),
    }))
    expect(pushSpy).toHaveBeenCalledWith({ path: '/projects', query: { source: 'erasure' } })

    wrapper.unmount()
  })

  it('shows empty-model alert and resets upload state when switching erasure kind', async () => {
    const capsSpy = vi.spyOn(api, 'erasureCapabilities')
      .mockResolvedValueOnce({
        code: 0,
        data: { kind: 'remove_watermark', extensions: ['mp4'], max_bytes: 1024 ** 3, max_width: 1920, max_height: 1080, models: [] },
      } as never)
      .mockResolvedValueOnce({
        code: 0,
        data: { kind: 'remove_subtitles', extensions: ['mp4'], max_bytes: 1024 ** 3, max_width: 1920, max_height: 1080, models: [] },
      } as never)

    const wrapper = mount(VideoErasurePage, { props: { kind: 'remove_watermark' } })
    await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toContain('暂未配置可用模型')
    expect(wrapper.get('.create-erasure').attributes('disabled')).toBeDefined()

    await wrapper.setProps({ kind: 'remove_subtitles' })
    await flushPromises()
    expect(capsSpy).toHaveBeenLastCalledWith('remove_subtitles')
    expect(wrapper.text()).toContain('开始去除字幕')

    wrapper.unmount()
  })

  it('selects an existing completed episode, estimates per-second cost, stages it, and submits', async () => {
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/create/watermark-removal', component: VideoErasurePage, props: { kind: 'remove_watermark' } },
        { path: '/projects', component: { template: '<div>projects</div>' } },
      ],
    })
    await router.push('/create/watermark-removal')
    const pushSpy = vi.spyOn(router, 'push')

    vi.spyOn(api, 'erasureCapabilities').mockResolvedValue({
      code: 0,
      data: {
        kind: 'remove_watermark',
        extensions: ['mp4'],
        max_bytes: 3 * 1024 ** 3,
        max_width: 1920,
        max_height: 1080,
        models: [
          {
            id: 9,
            name: 'WeNew Auto',
            model: 'remove_watermark',
            api_protocol: 'novelvids',
            price_per_second: 0.03,
            discount: 1,
            concurrency: 2,
          },
        ],
      },
    } as never)

    const projectsSpy = vi.spyOn(api, 'erasureHistoryProjects').mockResolvedValue({
      code: 0,
      data: {
        items: [{ id: 12, name: '都市奇缘', available_episode_count: 1 }],
        pagination: { total: 1, page: 1, page_size: 50, pages: 1 },
      },
    } as never)

    const episodesSpy = vi.spyOn(api, 'erasureHistoryEpisodes').mockResolvedValue({
      code: 0,
      data: [{
        chapter_id: 101,
        episode_number: 1,
        name: '第1集',
        duration_seconds: 12.0,
        size_bytes: 5_000_000,
        scene_count: 4,
        has_export: true,
        available: true,
        unavailable_reason: null,
      }],
    } as never)

    const stageSpy = vi.spyOn(api, 'stageErasureHistoryEpisode').mockResolvedValue({
      code: 0,
      data: {
        source_media_ref: '/media/video-erasure/sources/1/staged.mp4',
        source_filename: '都市奇缘-第1集.mp4',
        size_bytes: 5_000_000,
        duration_seconds: 12.0,
        width: 1080,
        height: 1920,
      },
    } as never)

    const createSpy = vi.spyOn(api, 'createErasureTask').mockResolvedValue({
      code: 0,
      data: { id: 'task-hist-1' },
    } as never)

    const wrapper = mount(VideoErasurePage, {
      props: { kind: 'remove_watermark' },
      global: { plugins: [router] },
    })
    await flushPromises()

    await wrapper.get('[data-source-mode="history"]').trigger('click')
    await flushPromises()
    expect(projectsSpy).toHaveBeenCalled()

    await wrapper.get('[data-history-project="12"]').trigger('click')
    await flushPromises()
    expect(episodesSpy).toHaveBeenCalledWith(12)

    await wrapper.get('[data-history-episode="101"]').trigger('click')
    await flushPromises()
    expect(stageSpy).toHaveBeenCalledWith(101)
    expect(wrapper.find('video.stage-video').exists()).toBe(true)
    // 12.0 * 0.03 = 0.36
    expect(wrapper.get('.erasure-summary-cost').text()).toBe('¥0.3600')

    await wrapper.get('form.erasure-form').trigger('submit')
    await flushPromises()

    expect(createSpy).toHaveBeenCalledWith(expect.objectContaining({
      kind: 'remove_watermark',
      model_config_id: 9,
      source_filename: '都市奇缘-第1集.mp4',
      duration_seconds: 12.0,
      params: { mode: 'auto' },
    }))
    expect(pushSpy).toHaveBeenCalledWith({ path: '/projects', query: { source: 'erasure' } })

    wrapper.unmount()
  })
})
