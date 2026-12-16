import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import CreationConfigBar from '@/components/CreationConfigBar.vue'
import CreationEntryShell from '@/components/CreationEntryShell.vue'
import VideoErasurePage from './VideoErasurePage.vue'
import { api } from '@/api'
import * as localVideoProbe from '@/shared/localVideoProbe'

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
        { path: '/create/video-edit', component: VideoErasurePage },
        { path: '/create/video-erasure', component: VideoErasurePage },
        { path: '/create/watermark-removal', redirect: to => ({ path: '/create/video-erasure', query: { ...to.query, kind: 'remove_watermark' } }) },
        { path: '/create/subtitle-removal', redirect: to => ({ path: '/create/video-erasure', query: { ...to.query, kind: 'remove_subtitles' } }) },
        { path: '/video-edit/:taskId', component: { template: '<div>detail</div>' } },
        { path: '/projects', component: { template: '<div>projects</div>' } },
      ],
    })
    await router.push(kind === 'remove_watermark' ? '/create/watermark-removal' : '/create/subtitle-removal')
    expect(router.currentRoute.value.path).toBe('/create/video-erasure')
    expect(router.currentRoute.value.query.kind).toBe(kind)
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

    const probeSpy = vi.spyOn(localVideoProbe, 'probeLocalVideoFile').mockResolvedValue({
      objectUrl: 'blob:preview-sample',
      durationSeconds: 10.5,
      width: 1080,
      height: 1920,
      sizeBytes: 2 * 1024 * 1024,
      filename: 'sample.mp4',
    })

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

    // Selecting/dropping local file probes locally and renders preview + cost immediately WITHOUT uploading to OSS yet
    expect(probeSpy).toHaveBeenCalledWith(file)
    expect(uploadSpy).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('10.50 秒')
    expect(wrapper.text()).toContain('1080×1920')
    expect(wrapper.get('.erasure-summary-cost').text()).toBe('¥0.1050')
    expect(wrapper.find('video.stage-video').exists()).toBe(true)

    const presetBtn = wrapper.find('[data-preset="bottom-subtitle"], [data-preset="top-left-wm"]')
    await presetBtn.trigger('click')
    await flushPromises()

    await wrapper.get('form.erasure-form').trigger('submit')
    await flushPromises()

    expect(uploadSpy).toHaveBeenCalledWith(file)
    expect(createSpy).toHaveBeenCalledWith(expect.objectContaining({
      kind,
      model_config_id: 7,
      source_media_ref: '/media/video-erasure/uploads/sample.mp4',
      source_filename: 'sample.mp4',
      duration_seconds: 10.5,
      params: expect.objectContaining({
        mode: 'regions',
        regions: expect.arrayContaining([expect.objectContaining({ unit: 'ratio' })]),
      }),
    }))
    expect(pushSpy).toHaveBeenCalledWith(`/video-edit/task-${kind}`)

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

  it.each(['dark', 'light'] as const)('switches between watermark and subtitle removal in-page on /create/video-erasure while preserving uploaded video (%s)', async theme => {
    document.documentElement.dataset.appTheme = theme
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/create/video-erasure', component: VideoErasurePage },
        { path: '/video-edit/:taskId', component: { template: '<div>detail</div>' } },
        { path: '/projects', component: { template: '<div>projects</div>' } },
      ],
    })
    await router.push('/create/video-erasure')

    const capsSpy = vi.spyOn(api, 'erasureCapabilities').mockImplementation(async (requestedKind) => ({
      code: 0,
      data: {
        kind: requestedKind,
        extensions: ['mp4'],
        max_bytes: 3 * 1024 ** 3,
        max_width: 1920,
        max_height: 1080,
        models: [
          {
            id: requestedKind === 'remove_watermark' ? 7 : 8,
            name: requestedKind === 'remove_watermark' ? 'WeNew Watermark' : 'WeNew Subtitle',
            model: requestedKind,
            api_protocol: 'novelvids',
            price_per_second: requestedKind === 'remove_watermark' ? 0.01 : 0.02,
            discount: 1,
            concurrency: 2,
          },
        ],
      },
    }) as never)

    vi.spyOn(api, 'erasureAudioAgentCapabilities').mockResolvedValue({
      code: 0,
      message: 'ok',
      data: {
        enabled: true,
        skill: 'seed-audio-1-5-pe',
        models: [
          { id: 85, name: 'claude-sonnet-5-5', model: 'claude-sonnet-5-5', concurrency: 4, is_default: false },
          { id: 94, name: 'gpt-6.3-astra', model: 'gpt-6.3-astra', concurrency: 10, is_default: true },
        ],
      },
    })

    vi.spyOn(localVideoProbe, 'probeLocalVideoFile').mockResolvedValue({
      objectUrl: 'blob:preview-keep',
      durationSeconds: 8.0,
      width: 1080,
      height: 1920,
      sizeBytes: 1024 * 1024,
      filename: 'keep.mp4',
    })

    const uploadSpy = vi.spyOn(api, 'uploadErasureVideo').mockResolvedValue({
      code: 0,
      data: {
        source_media_ref: '/media/video-erasure/uploads/keep.mp4',
        source_filename: 'keep.mp4',
        size_bytes: 1024 * 1024,
        duration_seconds: 8.0,
        width: 1080,
        height: 1920,
      },
    } as never)

    const createSpy = vi.spyOn(api, 'createErasureTask').mockResolvedValue({
      code: 0,
      data: { id: 'task-sub-1' },
    } as never)

    const wrapper = mount(VideoErasurePage, { global: { plugins: [router] } })
    await flushPromises()

    expect(wrapper.get('[data-erasure-kind="remove_watermark"]').attributes('aria-pressed')).toBe('true')
    expect(wrapper.get('[data-erasure-kind="remove_subtitles"]').attributes('aria-pressed')).toBe('false')

    const input = wrapper.get('input[type="file"]')
    const file = new File([new Uint8Array(512)], 'keep.mp4', { type: 'video/mp4' })
    Object.defineProperty(input.element, 'files', { value: [file], configurable: true })
    await input.trigger('change')
    await flushPromises()

    expect(uploadSpy).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('keep.mp4')
    expect(wrapper.get('.erasure-summary-cost').text()).toBe('¥0.0800')

    await wrapper.get('[data-erasure-kind="remove_subtitles"]').trigger('click')
    await flushPromises()

    expect(capsSpy).toHaveBeenLastCalledWith('remove_subtitles')
    expect(router.currentRoute.value.query.kind).toBe('remove_subtitles')
    expect(wrapper.get('[data-erasure-kind="remove_subtitles"]').attributes('aria-pressed')).toBe('true')
    expect(wrapper.text()).toContain('keep.mp4')
    expect(wrapper.get('.erasure-summary-cost').text()).toBe('¥0.1600')
    expect(wrapper.text()).toContain('开始去除字幕')

    await wrapper.get('form.erasure-form').trigger('submit')
    await flushPromises()

    expect(uploadSpy).toHaveBeenCalledWith(file)
    expect(createSpy).toHaveBeenCalledWith(expect.objectContaining({
      kind: 'remove_subtitles',
      model_config_id: 8,
      source_media_ref: '/media/video-erasure/uploads/keep.mp4',
      source_filename: 'keep.mp4',
    }))

    wrapper.unmount()
  })

  it('selects an existing completed episode, estimates per-second cost, stages it, and submits', async () => {
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/create/watermark-removal', component: VideoErasurePage, props: { kind: 'remove_watermark' } },
        { path: '/video-edit/:taskId', component: { template: '<div>detail</div>' } },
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
    expect(pushSpy).toHaveBeenCalledWith('/video-edit/task-hist-1')

    wrapper.unmount()
  })

  it.each(['light', 'dark'] as const)('keeps form and video player continuously mounted without loading-card flicker while switching erasure tabs (%s)', async theme => {
    document.documentElement.dataset.appTheme = theme
    let resolveSubtitles!: (val: unknown) => void
    vi.spyOn(api, 'erasureCapabilities').mockImplementation((requestedKind) => {
      if (requestedKind === 'remove_watermark') {
        return Promise.resolve({
          code: 0,
          data: {
            kind: 'remove_watermark',
            extensions: ['mp4'],
            max_bytes: 3 * 1024 ** 3,
            max_width: 1920,
            max_height: 1080,
            models: [{ id: 1, name: 'WM Model', model: 'wm', api_protocol: 'novelvids', price_per_second: 0.01, discount: 1, concurrency: 2 }],
          },
        }) as never
      }
      return new Promise(resolve => { resolveSubtitles = resolve }) as never
    })
    vi.spyOn(api, 'erasureAudioAgentCapabilities').mockResolvedValue({
      code: 0,
      message: 'ok',
      data: {
        enabled: true,
        skill: 'seed-audio-1-5-pe',
        models: [
          { id: 85, name: 'claude-sonnet-5-5', model: 'claude-sonnet-5-5', concurrency: 4, is_default: false },
          { id: 94, name: 'gpt-6.3-astra', model: 'gpt-6.3-astra', concurrency: 10, is_default: true },
        ],
      },
    })

    vi.spyOn(localVideoProbe, 'probeLocalVideoFile').mockResolvedValue({
      objectUrl: 'blob:no-flicker',
      durationSeconds: 6.0,
      width: 1080,
      height: 1920,
      sizeBytes: 1024 * 1024,
      filename: 'no-flicker.mp4',
    })
    const uploadSpy = vi.spyOn(api, 'uploadErasureVideo').mockResolvedValue({
      code: 0,
      data: {
        source_media_ref: '/media/video-erasure/uploads/no-flicker.mp4',
        source_filename: 'no-flicker.mp4',
        size_bytes: 1024 * 1024,
        duration_seconds: 6.0,
        width: 1080,
        height: 1920,
      },
    } as never)

    const wrapper = mount(VideoErasurePage)
    await flushPromises()

    const input = wrapper.get('input[type="file"]')
    const file = new File([new Uint8Array(256)], 'no-flicker.mp4', { type: 'video/mp4' })
    Object.defineProperty(input.element, 'files', { value: [file], configurable: true })
    await input.trigger('change')
    await flushPromises()

    expect(uploadSpy).not.toHaveBeenCalled()
    const videoElBefore = wrapper.get('video.stage-video').element
    expect(wrapper.find('.erasure-kind-thumb').exists()).toBe(true)

    // Click AI 去字幕 while capabilities request is STILL IN FLIGHT
    await wrapper.get('[data-erasure-kind="remove_subtitles"]').trigger('click')
    await wrapper.vm.$nextTick()

    // Form and exact same <video> DOM element stay mounted (zero unmount/remount flicker!)
    expect(wrapper.find('.state-card').exists()).toBe(false)
    expect(wrapper.find('form.erasure-form').exists()).toBe(true)
    expect(wrapper.get('video.stage-video').element).toBe(videoElBefore)
    expect(wrapper.find('.erasure-loading-chip').exists()).toBe(true)

    resolveSubtitles({
      code: 0,
      data: {
        kind: 'remove_subtitles',
        extensions: ['mp4'],
        max_bytes: 3 * 1024 ** 3,
        max_width: 1920,
        max_height: 1080,
        models: [{ id: 2, name: 'Sub Model', model: 'sub', api_protocol: 'novelvids', price_per_second: 0.02, discount: 1, concurrency: 2 }],
      },
    })
    await flushPromises()

    expect(wrapper.get('video.stage-video').element).toBe(videoElBefore)
    expect(wrapper.get('.erasure-summary-cost').text()).toBe('¥0.1200')
    wrapper.unmount()
  })

  it.each(['dark', 'light'] as const)('supports long-video enhancement with target resolution upscale validation and minute-tier pricing (%s)', async theme => {
    document.documentElement.dataset.appTheme = theme
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/create/video-edit', component: VideoErasurePage },
        { path: '/video-edit/:taskId', component: { template: '<div>detail</div>' } },
      ],
    })
    await router.push('/create/video-edit?kind=enhance_video')
    const pushSpy = vi.spyOn(router, 'push')

    vi.spyOn(api, 'erasureCapabilities').mockResolvedValue({
      code: 0,
      data: {
        kind: 'enhance_video',
        extensions: ['mp4', 'mov'],
        max_bytes: 5 * 1024 ** 3,
        max_width: 4096,
        max_height: 4096,
        models: [
          {
            id: 21,
            name: 'MediaKit 画质增强',
            model: 'enhance-video-generative',
            api_protocol: 'novelvids',
            billing_unit: 'minute',
            price_per_second: 0.083333,
            price_per_minute: 1.2,
            discount: 1,
            concurrency: 2,
            output_resolutions: ['720p', '1080p', '2k', '4k'],
            input_short_side_min: 360,
            input_short_side_max: 1080,
            input_long_side_max: 1920,
            price_tiers: [
              { short_side_max: 720, fps_max: 30, price_per_minute: 2.5 },
              { short_side_max: 720, fps_max: 60, price_per_minute: 5.0 },
              { short_side_max: 1080, fps_max: 30, price_per_minute: 5.0 },
              { short_side_max: 1080, fps_max: 60, price_per_minute: 10.0 },
              { short_side_max: 1440, fps_max: 30, price_per_minute: 10.0 },
              { short_side_max: 1440, fps_max: 60, price_per_minute: 20.0 },
              { short_side_max: 2160, fps_max: 30, price_per_minute: 20.0 },
              { short_side_max: 2160, fps_max: 60, price_per_minute: 40.0 },
            ],
          },
        ],
      },
    } as never)

    vi.spyOn(api, 'erasureAudioAgentCapabilities').mockResolvedValue({
      code: 0,
      message: 'ok',
      data: {
        enabled: true,
        skill: 'seed-audio-1-5-pe',
        models: [
          { id: 85, name: 'claude-sonnet-5-5', model: 'claude-sonnet-5-5', concurrency: 4, is_default: false },
          { id: 94, name: 'gpt-6.3-astra', model: 'gpt-6.3-astra', concurrency: 10, is_default: true },
        ],
      },
    })

    vi.spyOn(localVideoProbe, 'probeLocalVideoFile').mockResolvedValue({
      objectUrl: 'blob:full-episode',
      durationSeconds: 1500,
      width: 1280,
      height: 720,
      sizeBytes: 600 * 1024 * 1024,
      filename: 'full-episode.mp4',
    })

    const uploadSpy = vi.spyOn(api, 'uploadErasureVideo').mockResolvedValue({
      code: 0,
      data: {
        source_media_ref: '/media/video-erasure/uploads/full-episode.mp4',
        source_filename: 'full-episode.mp4',
        size_bytes: 600 * 1024 * 1024,
        duration_seconds: 1500, // 25 minutes long video!
        width: 1280,
        height: 720,
        fps: 25,
      },
    } as never)

    const createSpy = vi.spyOn(api, 'createErasureTask').mockResolvedValue({
      code: 0,
      data: { id: 'task-ve-long' },
    } as never)

    const wrapper = mount(VideoErasurePage, { global: { plugins: [router] } })
    await flushPromises()

    expect(wrapper.get('[data-erasure-kind="enhance_video"]').attributes('aria-pressed')).toBe('true')
    const input = wrapper.get('input[type="file"]')
    const file = new File([new Uint8Array(512)], 'full-episode.mp4', { type: 'video/mp4' })
    Object.defineProperty(input.element, 'files', { value: [file], configurable: true })
    await input.trigger('change')
    await flushPromises()

    expect(uploadSpy).not.toHaveBeenCalled()
    // Each resolution card shows its own distinct per-minute price (2.5 / 5 / 10 / 20), NOT a flat price!
    expect(wrapper.get('[data-enhance-resolution="720p"]').text()).toContain('¥2.5/分钟')
    expect(wrapper.get('[data-enhance-resolution="1080p"]').text()).toContain('¥5/分钟')
    expect(wrapper.get('[data-enhance-resolution="2k"]').text()).toContain('¥10/分钟')
    expect(wrapper.get('[data-enhance-resolution="4k"]').text()).toContain('¥20/分钟')

    // 720p source disables 720p option and auto-selects 1080p (25 min * 5 = 125.00)
    expect(wrapper.get('[data-enhance-resolution="720p"]').attributes('disabled')).toBeDefined()
    expect(wrapper.get('[data-enhance-resolution="1080p"]').attributes('aria-checked')).toBe('true')
    expect(wrapper.get('.erasure-rate-chip').text()).toContain('¥5/分钟')
    expect(wrapper.get('.erasure-summary-cost').text()).toBe('¥125.00')

    // Switch to 2K (25 min * 10 = 250.00)
    await wrapper.get('[data-enhance-resolution="2k"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('.erasure-rate-chip').text()).toContain('¥10/分钟')
    expect(wrapper.get('.erasure-summary-cost').text()).toBe('¥250.00')

    // Switch to 4K (25 min * 20 = 500.00)
    await wrapper.get('[data-enhance-resolution="4k"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('.erasure-rate-chip').text()).toContain('¥20/分钟')
    expect(wrapper.get('.erasure-summary-cost').text()).toBe('¥500.00')

    await wrapper.get('form.erasure-form').trigger('submit')
    await flushPromises()

    expect(uploadSpy).toHaveBeenCalledWith(file)
    expect(createSpy).toHaveBeenCalledWith(expect.objectContaining({
      kind: 'enhance_video',
      model_config_id: 21,
      source_media_ref: '/media/video-erasure/uploads/full-episode.mp4',
      duration_seconds: 1500,
      params: { resolution: '4k', source_fps: 25 },
    }))
    expect(pushSpy).toHaveBeenCalledWith('/video-edit/task-ve-long')
    wrapper.unmount()
  })

  it.each(['dark', 'light'] as const)('enforces 6-minute audio enhancement limit, supports editable prompt, and re-edits via ?from=taskId (%s)', async theme => {
    document.documentElement.dataset.appTheme = theme
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/create/video-edit', component: VideoErasurePage },
        { path: '/video-edit/:taskId', component: { template: '<div>detail</div>' } },
      ],
    })
    await router.push('/create/video-edit?from=task-audio-v1')
    const pushSpy = vi.spyOn(router, 'push')

    vi.spyOn(api, 'erasureTask').mockResolvedValue({
      code: 0,
      data: {
        id: 'task-audio-v1',
        kind: 'enhance_audio',
        status: 3,
        stage: 'completed',
        progress: 100,
        source_filename: 'rain-fight.mp4',
        source_media_ref: '/media/video-erasure/sources/1/rain-fight.mp4',
        source_url: '/media/video-erasure/sources/1/rain-fight.mp4',
        source_size_bytes: 4096,
        source_duration_seconds: 30,
        source_width: 1080,
        source_height: 1920,
        model_config_id: 31,
        model_name: 'SeedAudio 1.5',
        estimated_cost: 3,
        actual_cost: 3,
        version_number: 1,
        params: {
          prompt: '原配置提示词：雨声与竹林风声',
          agent_model_config_id: 85,
          output_format: 'wav',
          sample_rate: 48000,
        },
        created_at: '2026-12-15T10:00:00Z',
        updated_at: '2026-12-15T10:01:00Z',
      },
    } as never)

    vi.spyOn(api, 'erasureCapabilities').mockResolvedValue({
      code: 0,
      data: {
        kind: 'enhance_audio',
        extensions: ['mp4'],
        max_bytes: 3 * 1024 ** 3,
        max_width: 4096,
        max_height: 4096,
        min_duration_seconds: 4,
        max_duration_seconds: 360,
        default_prompt: '默认音效增强模板',
        output_formats: ['wav', 'mp3', 'ogg_opus'],
        sample_rates: [44100, 48000],
        models: [
          {
            id: 31,
            name: 'SeedAudio 1.5',
            model: 'doubao-seed-audio-1-5',
            api_protocol: 'novelvids',
            billing_unit: 'minute',
            price_per_second: 0.1,
            price_per_minute: 6.0,
            discount: 1,
            concurrency: 2,
          },
        ],
      },
    } as never)

    vi.spyOn(api, 'erasureAudioAgentCapabilities').mockResolvedValue({
      code: 0,
      message: 'ok',
      data: {
        enabled: true,
        skill: 'seed-audio-1-5-pe',
        models: [
          { id: 85, name: 'claude-sonnet-5-5', model: 'claude-sonnet-5-5', concurrency: 4, is_default: false },
          { id: 94, name: 'gpt-6.3-astra', model: 'gpt-6.3-astra', concurrency: 10, is_default: true },
        ],
      },
    })

    const createSpy = vi.spyOn(api, 'createErasureTask').mockResolvedValue({
      code: 0,
      data: { id: 'task-audio-v2' },
    } as never)

    const wrapper = mount(VideoErasurePage, { global: { plugins: [router] } })
    await flushPromises()

    // Hydrated from V1 without needing upload; clean entry card shows inherited-prompt badge + optional wish input
    expect(wrapper.find('[data-test="reedit-banner"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('rain-fight.mp4')
    expect(wrapper.find('[data-test="audio-enhance-prompt"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="audio-inherited-note"]').exists()).toBe(true)

    // User adds an optional wish and enters detail workbench as a draft (start_immediately: false)
    await wrapper.get('[data-test="audio-initial-wish"]').setValue('加强刀剑碰撞清脆回响与远雷')
    await wrapper.get('form.erasure-form').trigger('submit')
    await flushPromises()

    expect(createSpy).toHaveBeenCalledWith(expect.objectContaining({
      kind: 'enhance_audio',
      model_config_id: 31,
      source_media_ref: '/media/video-erasure/sources/1/rain-fight.mp4',
      start_immediately: false,
      params: expect.objectContaining({
        prompt: '原配置提示词：雨声与竹林风声',
        initial_wish: '加强刀剑碰撞清脆回响与远雷',
        output_format: 'wav',
        sample_rate: 48000,
        parent_task_id: 'task-audio-v1',
      }),
    }))
    expect(pushSpy).toHaveBeenCalledWith('/video-edit/task-audio-v2')

    // Select a >360s (6 min+) local video: local probe immediately triggers inline 6-minute guard without uploading to OSS
    vi.spyOn(localVideoProbe, 'probeLocalVideoFile').mockResolvedValueOnce({
      objectUrl: 'blob:over-6min',
      durationSeconds: 372,
      width: 1080,
      height: 1920,
      sizeBytes: 1024,
      filename: 'over-6min.mp4',
    })
    const overLimitUploadSpy = vi.spyOn(api, 'uploadErasureVideo')

    const input = wrapper.get('input[type="file"]')
    const longFile = new File([new Uint8Array(256)], 'over-6min.mp4', { type: 'video/mp4' })
    Object.defineProperty(input.element, 'files', { value: [longFile], configurable: true })
    await input.trigger('change')
    await flushPromises()

    expect(overLimitUploadSpy).not.toHaveBeenCalled()
    expect(wrapper.get('[role="alert"]').text()).toContain('6 分钟（360 秒）')
    expect(wrapper.get('.create-erasure').attributes('disabled')).toBeDefined()

    // Dragging a valid 20s video directly onto the already-loaded stage replaces it immediately without needing to click Clear first
    vi.spyOn(localVideoProbe, 'probeLocalVideoFile').mockResolvedValueOnce({
      objectUrl: 'blob:drag-replace',
      durationSeconds: 20,
      width: 1080,
      height: 1920,
      sizeBytes: 2048,
      filename: 'drag-replace.mp4',
    })
    const form = wrapper.get('form.erasure-form')
    await form.trigger('dragenter', { dataTransfer: { types: ['Files'] } })
    expect(wrapper.get('.uploaded-file').classes()).toContain('is-dragging')

    const validFile = new File([new Uint8Array(256)], 'drag-replace.mp4', { type: 'video/mp4' })
    await form.trigger('drop', { dataTransfer: { types: ['Files'], files: [validFile] } })
    await flushPromises()

    expect(overLimitUploadSpy).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('drag-replace.mp4')
    // Preserves the user's explicit assistant model choice across video replacement
    await wrapper.get('[aria-label="选择提示词助手模型"]').trigger('click')
    Array.from(document.querySelectorAll<HTMLElement>('[role="option"]'))
      .find(el => el.textContent?.includes('claude-sonnet-5-5'))!
      .click()
    await flushPromises()
    expect(wrapper.get('.create-erasure').attributes('disabled')).toBeUndefined()
    wrapper.unmount()
  })

  it.each(['dark', 'light'] as const)('renders clean audio enhancement entry card and enters detail workbench as draft without auto-running synthesis (%s)', async theme => {
    document.documentElement.dataset.appTheme = theme
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/create/video-edit', component: VideoErasurePage },
        { path: '/video-edit/:taskId', component: { template: '<div>detail</div>' } },
      ],
    })
    await router.push('/create/video-edit?kind=enhance_audio')
    const pushSpy = vi.spyOn(router, 'push')

    vi.spyOn(api, 'erasureCapabilities').mockResolvedValue({
      code: 0,
      data: {
        kind: 'enhance_audio',
        extensions: ['mp4'],
        max_bytes: 3 * 1024 ** 3,
        max_width: 3840,
        max_height: 3840,
        min_duration_seconds: 4,
        max_duration_seconds: 360,
        default_prompt: '默认音效增强模板',
        output_formats: ['wav', 'mp3', 'ogg_opus'],
        sample_rates: [24000, 48000],
        models: [
          {
            id: 31,
            name: 'SeedAudio 1.5',
            model: 'doubao-seed-audio-1-5',
            api_protocol: 'novelvids',
            billing_unit: 'minute',
            price_per_second: 0.1,
            price_per_minute: 6.0,
            discount: 1,
            concurrency: 2,
          },
        ],
      },
    } as never)

    vi.spyOn(api, 'erasureAudioAgentCapabilities').mockResolvedValue({
      code: 0,
      message: 'ok',
      data: {
        enabled: true,
        skill: 'seed-audio-1-5-pe',
        models: [
          { id: 85, name: 'claude-sonnet-5-5', model: 'claude-sonnet-5-5', concurrency: 4, is_default: false },
          { id: 94, name: 'gpt-6.3-astra', model: 'gpt-6.3-astra', concurrency: 10, is_default: true },
        ],
      },
    })

    vi.spyOn(localVideoProbe, 'probeLocalVideoFile').mockResolvedValue({
      objectUrl: 'blob:139-video',
      durationSeconds: 26.08,
      width: 854,
      height: 480,
      sizeBytes: 18_454_937,
      filename: '139.mp4',
    })

    const uploadSpy = vi.spyOn(api, 'uploadErasureVideo').mockResolvedValue({
      code: 0,
      data: {
        source_media_ref: '/media/video-erasure/sources/1/139.mp4',
        source_filename: '139.mp4',
        size_bytes: 18_454_937,
        duration_seconds: 26.08,
        width: 854,
        height: 480,
        fps: 24.02,
      },
    } as never)

    const createSpy = vi.spyOn(api, 'createErasureTask').mockResolvedValue({
      code: 0,
      data: { id: 'task-139-audio-draft' },
    } as never)

    const wrapper = mount(VideoErasurePage, { global: { plugins: [router] } })
    await flushPromises()

    const input = wrapper.get('input[type="file"]')
    const file = new File([new Uint8Array(512)], '139.mp4', { type: 'video/mp4' })
    Object.defineProperty(input.element, 'files', { value: [file], configurable: true })
    await input.trigger('change')
    await flushPromises()

    // Clean 2x2 direction cards + optional wish input, no cramped textarea on entry card
    expect(wrapper.find('[data-test="audio-enhance-prompt"]').exists()).toBe(false)
    await wrapper.get('[data-audio-preset="cinematic_bgm"]').trigger('click')
    expect(wrapper.get('[data-audio-preset="cinematic_bgm"]').attributes('aria-checked')).toBe('true')
    await wrapper.get('[data-test="audio-initial-wish"]').setValue('古风烛火与疏朗古琴')

    // Never silently picks default assistant model (id=94); requires explicit user choice on entry page!
    expect(wrapper.get('[aria-label="选择提示词助手模型"]').text()).toContain('选择提示词助手模型')
    expect(wrapper.get('.create-erasure').attributes('disabled')).toBeDefined()
    expect(wrapper.get('.create-erasure').text()).toContain('请先选择提示词助手模型')

    // User explicitly selects claude-sonnet-5-5 (id=85)
    await wrapper.get('[aria-label="选择提示词助手模型"]').trigger('click')
    Array.from(document.querySelectorAll<HTMLElement>('[role="option"]'))
      .find(el => el.textContent?.includes('claude-sonnet-5-5'))!
      .click()
    await flushPromises()

    expect(wrapper.get('.create-erasure').attributes('disabled')).toBeUndefined()
    expect(wrapper.get('.create-erasure').text()).toContain('进入工作台生成提示词')

    await wrapper.get('form.erasure-form').trigger('submit')
    await flushPromises()

    expect(uploadSpy).toHaveBeenCalledTimes(1)
    expect(createSpy).toHaveBeenCalledWith(expect.objectContaining({
      kind: 'enhance_audio',
      source_media_ref: '/media/video-erasure/sources/1/139.mp4',
      start_immediately: false,
      params: expect.objectContaining({
        intent_preset: 'cinematic_bgm',
        initial_wish: '古风烛火与疏朗古琴',
        agent_model_config_id: 85,
        output_format: 'wav',
        sample_rate: 48000,
      }),
    }))
    expect(pushSpy).toHaveBeenCalledWith('/video-edit/task-139-audio-draft')
    wrapper.unmount()
  })
})
