import { flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { api } from '@/api'
import DramaTranslationTaskCard from '@/features/drama-translation/DramaTranslationTaskCard.vue'
import { setLocale } from '@/i18n'
import { TaskStatusEnum, type DubbingTaskItem } from '@/types'
import DramaTranslationDetailPage from './DramaTranslationDetailPage.vue'

function makeDubbingTask(overrides: Partial<DubbingTaskItem> = {}): DubbingTaskItem {
  return {
    id: 'dub-en-1',
    status: TaskStatusEnum.PROCESSING,
    stage: 'processing',
    progress: 20,
    novel_id: null,
    novel_name: null,
    chapter_id: null,
    episode_number: null,
    episode_title: null,
    source_filename: '139.mp4',
    source_url: 'https://bucket.oss-cn-guangzhou.aliyuncs.com/uploads/drama-dubbing/sources/1/139.mp4?OSSAccessKeyId=ak&Expires=1000&Signature=sig1',
    poster_url: 'https://bucket.oss-cn-guangzhou.aliyuncs.com/uploads/drama-dubbing/sources/1/139-poster.webp?OSSAccessKeyId=ak&Expires=1000&Signature=psig1',
    poster_thumbnail_url: 'https://bucket.oss-cn-guangzhou.aliyuncs.com/uploads/drama-dubbing/sources/1/139-thumb.webp?OSSAccessKeyId=ak&Expires=1000&Signature=tsig1',
    source_size_bytes: 18_454_937,
    source_duration_seconds: 26,
    source_width: 854,
    source_height: 480,
    target_language: 'en',
    target_language_label: '英语 (en)',
    mode: 'auto',
    dialogue_enhancement: 'medium',
    output_format: 'wav',
    sample_rate: 44100,
    glossaries: [{ source: '苏玄', target: 'Su Xuan' }],
    result_video_url: null,
    result_audio_url: null,
    result_subtitle_url: null,
    result_source_subtitle_url: null,
    download_video_url: null,
    download_audio_url: null,
    download_subtitle_url: null,
    download_source_subtitle_url: null,
    model_config_id: 26,
    model_name: 'SeedAudio 1.5 智能短剧多语种翻配',
    estimated_cost: '1.7333',
    actual_cost: null,
    error_message: null,
    created_at: '2026-12-15T09:00:00Z',
    updated_at: '2026-12-15T09:00:10Z',
    finished_at: null,
    ...overrides,
  }
}

describe('DramaTranslationTaskCard & DramaTranslationDetailPage', () => {
  afterEach(() => {
    vi.restoreAllMocks()
    delete document.documentElement.dataset.appTheme
  })

  it.each(['light', 'dark'] as const)('keeps card video src stable across presigned URL polling (no 2s reset loop) and links into /drama-translation/:taskId (%s)', async theme => {
    setLocale('zh')
    document.documentElement.dataset.appTheme = theme

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/projects', component: { template: '<div>projects</div>' } },
        { path: '/drama-translation/:taskId', component: { template: '<div>dubbing-detail</div>' } },
      ],
    })
    await router.push('/projects')

    const initialTask = makeDubbingTask()
    const wrapper = mount(DramaTranslationTaskCard, {
      props: { task: initialTask },
      global: { plugins: [createPinia(), router] },
    })

    try {
      // Detail entry link must be rendered even while task is still processing
      const detailLink = wrapper.get('[data-test="dubbing-detail-link"]')
      expect(detailLink.text()).toContain('对比详情')
      expect(detailLink.attributes('href')).toBe('/drama-translation/dub-en-1')

      // Click play on card video preview
      await wrapper.get('.dubbing-card__play-trigger').trigger('click')
      const videoEl = wrapper.get('video').element as HTMLVideoElement
      const firstSrc = videoEl.getAttribute('src')
      expect(firstSrc).toContain('Signature=sig1')

      // Simulate 2.5s poll updating progress 20% -> 45% AND rotating presigned OSS Expires + Signature
      await wrapper.setProps({
        task: makeDubbingTask({
          progress: 45,
          source_url: 'https://bucket.oss-cn-guangzhou.aliyuncs.com/uploads/drama-dubbing/sources/1/139.mp4?OSSAccessKeyId=ak&Expires=1003&Signature=sig2',
        }),
      })

      // Progress updates to 45%, while <video src> stays locked to firstSrc (zero reload / zero 2-second loop!)
      expect(wrapper.text()).toContain('45%')
      expect(wrapper.get('video').element).toBe(videoEl)
      expect(videoEl.getAttribute('src')).toBe(firstSrc)

      // Clicking 对比详情 navigates to /drama-translation/dub-en-1
      await detailLink.trigger('click')
      await flushPromises()
      expect(router.currentRoute.value.path).toBe('/drama-translation/dub-en-1')
    } finally {
      wrapper.unmount()
    }
  })

  it.each(['light', 'dark'] as const)('renders DramaTranslationDetailPage with live processing preview, A/B audio comparison, deliverables, and sibling language switching (%s)', async theme => {
    setLocale('zh')
    document.documentElement.dataset.appTheme = theme

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/drama-translation/:taskId', component: DramaTranslationDetailPage },
        { path: '/projects', component: { template: '<div>projects</div>' } },
        { path: '/create/drama-translation', component: { template: '<div>create</div>' } },
      ],
    })
    await router.push('/drama-translation/dub-en-1')

    const completedEn = makeDubbingTask({
      id: 'dub-en-1',
      status: TaskStatusEnum.COMPLETED,
      stage: 'completed',
      progress: 100,
      result_video_url: 'https://bucket.oss-cn-guangzhou.aliyuncs.com/uploads/drama-dubbing/results/1/dub-en-1-video.mp4?OSSAccessKeyId=ak&Expires=2000&Signature=rsig1',
      result_audio_url: 'https://bucket.oss-cn-guangzhou.aliyuncs.com/uploads/drama-dubbing/results/1/dub-en-1-audio.wav?OSSAccessKeyId=ak&Expires=2000&Signature=asig1',
      result_subtitle_url: 'https://bucket.oss-cn-guangzhou.aliyuncs.com/uploads/drama-dubbing/results/1/dub-en-1-target.srt?OSSAccessKeyId=ak&Expires=2000&Signature=ssig1',
      result_source_subtitle_url: 'https://bucket.oss-cn-guangzhou.aliyuncs.com/uploads/drama-dubbing/results/1/dub-en-1-source.srt?OSSAccessKeyId=ak&Expires=2000&Signature=srcsig1',
      actual_cost: '1.7333',
    })
    const siblingId = makeDubbingTask({
      id: 'dub-id-2',
      target_language: 'id',
      target_language_label: '印尼语 (id)',
      status: TaskStatusEnum.PROCESSING,
      progress: 35,
    })

    vi.spyOn(api, 'dubbingTask').mockImplementation(async (taskId: string) => ({
      code: 0,
      message: 'ok',
      data: taskId === 'dub-id-2' ? siblingId : completedEn,
    }))
    vi.spyOn(api, 'dubbingTasks').mockResolvedValue({
      code: 0,
      message: 'ok',
      data: {
        items: [completedEn, siblingId],
        pagination: { total: 2, page: 1, page_size: 60, pages: 1 },
      },
    })
    const downloadSpy = vi.spyOn(api, 'downloadDubbingArtifact').mockResolvedValue()

    const wrapper = mount(DramaTranslationDetailPage, {
      global: { plugins: [createPinia(), router] },
    })

    try {
      await flushPromises()

      expect(wrapper.text()).toContain('短剧出海 · 英语 (en)')
      expect(wrapper.text()).toContain('139.mp4')
      expect(wrapper.text()).toContain('苏玄')
      expect(wrapper.text()).toContain('Su Xuan')
      expect(wrapper.find('[data-test="overlay-layer-b"]').exists()).toBe(true)
      expect(wrapper.find('[data-test="dubbing-deliverables"]').exists()).toBe(true)

      // Toggle audio track between Original A and Dubbed B
      await wrapper.get('[data-audio-source="source"]').trigger('click')
      expect(wrapper.text()).toContain('当前音轨：A 原片')
      await wrapper.get('[data-audio-source="result"]').trigger('click')
      expect(wrapper.text()).toContain('当前音轨：B 译制配音')

      // Switch to side-by-side comparison mode: both videos have native controls for independent playback
      await wrapper.get('[data-compare-mode="side-by-side"]').trigger('click')
      await flushPromises()
      expect(wrapper.find('[data-test="side-by-side-grid"]').exists()).toBe(true)
      const sideVideos = wrapper.findAll('[data-test="side-by-side-grid"] video')
      expect(sideVideos).toHaveLength(2)
      expect(sideVideos[0]!.attributes('controls')).toBeDefined()
      expect(sideVideos[1]!.attributes('controls')).toBeDefined()

      // Playing Left Pane A directly switches active audio track to Original A
      await sideVideos[0]!.trigger('play')
      expect(wrapper.text()).toContain('当前音轨：A 原片')
      // Playing Right Pane B directly switches active audio track to Dubbed B
      await sideVideos[1]!.trigger('play')
      expect(wrapper.text()).toContain('当前音轨：B 译制配音')

      // Download dubbed video deliverable
      await wrapper.get('[data-test="download-dubbed-video-btn"]').trigger('click')
      await flushPromises()
      expect(downloadSpy).toHaveBeenCalledWith('dub-en-1', 'video', '139-en.mp4')

      // Switch to sibling Indonesian task right from the left sidebar
      await wrapper.get('[data-sibling-id="dub-id-2"]').trigger('click')
      await flushPromises()
      expect(router.currentRoute.value.path).toBe('/drama-translation/dub-id-2')
      expect(wrapper.text()).toContain('短剧出海 · 印尼语 (id)')
      expect(wrapper.text()).toContain('35%')
    } finally {
      wrapper.unmount()
    }
  })
})
