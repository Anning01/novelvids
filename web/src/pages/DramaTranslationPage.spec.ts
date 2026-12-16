import { flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { api } from '@/api'
import { setLocale } from '@/i18n'
import * as localVideoProbe from '@/shared/localVideoProbe'
import type { DubbingCapabilities } from '@/types'
import DramaTranslationPage from './DramaTranslationPage.vue'

const MOCK_DUBBING_CAPABILITIES: DubbingCapabilities = {
  available: true,
  models: [{
    id: 26,
    name: 'SeedAudio-1.5 短剧出海',
    model: 'doubao-seed-audio-1-5-dubbing',
    price_per_minute: 3.2,
    price_per_second: 0.053333,
    discount: 1,
    currency: 'CNY',
  }],
  languages: [
    { code: 'en', name: '英语', native_name: 'English', region: '北美 / 全球', popular: true },
    { code: 'id', name: '印尼语', native_name: 'Bahasa Indonesia', region: '东南亚', popular: true },
    { code: 'th', name: '泰语', native_name: 'ไทย', region: '东南亚', popular: true },
  ],
  dialogue_enhancements: ['off', 'low', 'medium', 'high'],
  output_formats: ['wav', 'mp3', 'ogg_opus'],
  sample_rates: [16000, 24000, 32000, 44100, 48000],
  max_duration_seconds: 360,
  min_duration_seconds: 4,
  max_bytes: 200 * 1024 * 1024,
  max_glossaries: 20,
  extensions: ['mp4', 'mov'],
}

describe('DramaTranslationPage', () => {
  const originalRevokeObjectURL = URL.revokeObjectURL

  beforeEach(() => {
    URL.revokeObjectURL = vi.fn()
  })

  afterEach(() => {
    vi.restoreAllMocks()
    URL.revokeObjectURL = originalRevokeObjectURL
    delete document.documentElement.dataset.appTheme
  })

  it.each(['light', 'dark'] as const)('supports multi-episode selection, multi-language batch dubbing, glossaries, renders visible start button, and navigates to /projects?source=dubbing in %s theme', async theme => {
    setLocale('zh')
    document.documentElement.dataset.appTheme = theme

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/create/drama-translation', component: DramaTranslationPage },
        { path: '/drama-translation/:taskId', component: { template: '<div>dubbing-detail</div>' } },
        { path: '/projects', component: { template: '<div>projects</div>' } },
      ],
    })
    await router.push('/create/drama-translation')
    const pushSpy = vi.spyOn(router, 'push')

    vi.spyOn(api, 'dubbingCapabilities').mockResolvedValue({
      code: 0,
      message: 'ok',
      data: MOCK_DUBBING_CAPABILITIES,
    })
    const projectsSpy = vi.spyOn(api, 'dubbingHistoryProjects').mockResolvedValue({
      code: 0,
      message: 'ok',
      data: {
        items: [{ id: 10, name: '吞天鼎', available_episode_count: 3 }],
        pagination: { total: 1, page: 1, page_size: 50, pages: 1 },
      },
    })
    const episodesSpy = vi.spyOn(api, 'dubbingHistoryEpisodes').mockResolvedValue({
      code: 0,
      message: 'ok',
      data: [
        { chapter_id: 101, episode_number: 1, name: '断情绝义', duration_seconds: 60, size_bytes: 1024, scene_count: 8, has_export: true, available: true },
        { chapter_id: 102, episode_number: 2, name: '山洞奇遇', duration_seconds: 90, size_bytes: 2048, scene_count: 10, has_export: true, available: true },
        { chapter_id: 103, episode_number: 3, name: '未完成集', duration_seconds: 0, size_bytes: 0, scene_count: 5, has_export: false, available: false, unavailable_reason: '镜头 2 尚无已完成视频' },
      ],
    })
    const batchSpy = vi.spyOn(api, 'createDubbingBatch').mockResolvedValue({
      code: 0,
      message: 'ok',
      data: [{ id: 't1' }, { id: 't2' }, { id: 't3' }, { id: 't4' }] as never,
    })

    const wrapper = mount(DramaTranslationPage, {
      global: { plugins: [createPinia(), router] },
    })

    try {
      await flushPromises()
      expect(wrapper.text()).toContain('智能短剧翻译')
      expect(wrapper.text()).not.toContain('出海译制任务与成片库')
      expect(wrapper.find('[data-test="open-my-creations"]').exists()).toBe(true)

      // Start button must be visibly rendered below CreationConfigBar (initially disabled when 0 episodes selected)
      const submitBtn = wrapper.find('[data-test="submit-dubbing-batch"]')
      expect(submitBtn.exists()).toBe(true)
      expect(submitBtn.text()).toContain('开始出海翻译')
      expect(submitBtn.attributes('disabled')).toBeDefined()

      // Switch to existing episodes mode and select all ready episodes (Episodes 1 & 2)
      await wrapper.get('[data-dubbing-source="history"]').trigger('click')
      await flushPromises()
      expect(projectsSpy).toHaveBeenCalled()
      expect(episodesSpy).toHaveBeenCalledWith(10)

      await wrapper.get('[data-test="toggle-all-episodes"]').trigger('click')
      await wrapper.get('[data-lang-code="id"]').trigger('click')

      const glossaryInputs = wrapper.findAll('.glossary-input-row input')
      await glossaryInputs[0]!.setValue('苏玄')
      await glossaryInputs[1]!.setValue('Su Xuan')
      await wrapper.find('.glossary-input-row button')!.trigger('click')
      expect(wrapper.text()).toContain('苏玄')
      expect(wrapper.text()).toContain('Su Xuan')

      expect(wrapper.text()).toContain('2 集 × 2 语种 = 4 条任务')
      expect(submitBtn.attributes('disabled')).toBeUndefined()
      expect(submitBtn.text()).toContain('批量开始出海翻译 (4)')

      await wrapper.get('form').trigger('submit')
      await flushPromises()

      expect(batchSpy).toHaveBeenCalledWith({
        items: [{ chapter_id: 101 }, { chapter_id: 102 }],
        target_languages: ['en', 'id'],
        model_config_id: 26,
        mode: 'auto',
        dialogue_enhancement: 'medium',
        output_format: 'wav',
        sample_rate: 44100,
        custom_subtitle_ref: null,
        glossaries: [{ source: '苏玄', target: 'Su Xuan' }],
        include_subtitles: true,
        include_source_subtitles: true,
      })
      expect(pushSpy).toHaveBeenCalledWith({ path: '/projects', query: { source: 'dubbing' } })
    } finally {
      wrapper.unmount()
    }
  })

  it.each(['light', 'dark'] as const)('stages local videos immediately without uploading to OSS on drop/select, and uploads only when clicking Start in %s theme', async theme => {
    setLocale('zh')
    document.documentElement.dataset.appTheme = theme

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/create/drama-translation', component: DramaTranslationPage },
        { path: '/drama-translation/:taskId', component: { template: '<div>dubbing-detail</div>' } },
        { path: '/projects', component: { template: '<div>projects</div>' } },
      ],
    })
    await router.push('/create/drama-translation')

    vi.spyOn(api, 'dubbingCapabilities').mockResolvedValue({
      code: 0,
      message: 'ok',
      data: MOCK_DUBBING_CAPABILITIES,
    })

    const probeSpy = vi.spyOn(localVideoProbe, 'probeLocalVideoFile').mockResolvedValue({
      objectUrl: 'blob:dubbing-139',
      durationSeconds: 26,
      width: 854,
      height: 480,
      sizeBytes: Math.round(17.6 * 1024 * 1024),
      filename: '139.mp4',
    })

    const uploadSpy = vi.spyOn(api, 'uploadDubbingVideo').mockResolvedValue({
      code: 0,
      message: 'ok',
      data: {
        source_media_ref: '/media/drama-dubbing/uploads/139.mp4',
        source_filename: '139.mp4',
        size_bytes: Math.round(17.6 * 1024 * 1024),
        duration_seconds: 26,
        width: 854,
        height: 480,
      },
    })

    const batchSpy = vi.spyOn(api, 'createDubbingBatch').mockResolvedValue({
      code: 0,
      message: 'ok',
      data: [{ id: 'dub-139-en' } as never],
    })

    const wrapper = mount(DramaTranslationPage, {
      global: { plugins: [createPinia(), router] },
    })

    try {
      await flushPromises()

      const input = wrapper.get('[data-test="dubbing-video-input"]')
      const file = new File([new Uint8Array(1024)], '139.mp4', { type: 'video/mp4' })
      Object.defineProperty(input.element, 'files', { value: [file], configurable: true })
      await input.trigger('change')
      await flushPromises()

      // Must probe locally and render queue + cost immediately WITHOUT calling uploadDubbingVideo yet!
      expect(probeSpy).toHaveBeenCalledWith(file)
      expect(uploadSpy).not.toHaveBeenCalled()
      expect(wrapper.text()).toContain('139.mp4')
      expect(wrapper.text()).toContain('0:26 · 854×480')
      expect(wrapper.text()).toContain('1 集 × 1 语种 = 1 条任务')

      const submitBtn = wrapper.get('[data-test="submit-dubbing-batch"]')
      expect(submitBtn.attributes('disabled')).toBeUndefined()
      expect(submitBtn.text()).toContain('开始出海翻译')

      // Only when user confirms/submits does uploadDubbingVideo fire, followed by createDubbingBatch
      await wrapper.get('form').trigger('submit')
      await flushPromises()

      expect(uploadSpy).toHaveBeenCalledTimes(1)
      expect(uploadSpy).toHaveBeenCalledWith(file)
      expect(batchSpy).toHaveBeenCalledWith(expect.objectContaining({
        items: [{
          source_media_ref: '/media/drama-dubbing/uploads/139.mp4',
          source_filename: '139.mp4',
        }],
        target_languages: ['en'],
        model_config_id: 26,
      }))
      expect(URL.revokeObjectURL).toHaveBeenCalledWith('blob:dubbing-139')
      expect(router.currentRoute.value.path).toBe('/drama-translation/dub-139-en')
    } finally {
      wrapper.unmount()
    }
  })

  it.each(['light', 'dark'] as const)('supports dragging videos anywhere into the left source panel (including after items exist or from history mode) and dragging SRT subtitle files (%s)', async theme => {
    setLocale('zh')
    document.documentElement.dataset.appTheme = theme

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/create/drama-translation', component: DramaTranslationPage },
        { path: '/drama-translation/:taskId', component: { template: '<div>dubbing-detail</div>' } },
        { path: '/projects', component: { template: '<div>projects</div>' } },
      ],
    })
    await router.push('/create/drama-translation')

    vi.spyOn(api, 'dubbingCapabilities').mockResolvedValue({
      code: 0,
      message: 'ok',
      data: MOCK_DUBBING_CAPABILITIES,
    })

    const probeSpy = vi.spyOn(localVideoProbe, 'probeLocalVideoFile')
      .mockResolvedValueOnce({
        objectUrl: 'blob:drop-139',
        durationSeconds: 26,
        width: 854,
        height: 480,
        sizeBytes: 18_454_937,
        filename: '139.mp4',
      })
      .mockResolvedValueOnce({
        objectUrl: 'blob:drop-140',
        durationSeconds: 30,
        width: 854,
        height: 480,
        sizeBytes: 20_971_520,
        filename: '140.mp4',
      })

    const uploadVideoSpy = vi.spyOn(api, 'uploadDubbingVideo')
    const srtUploadSpy = vi.spyOn(api, 'uploadDubbingSubtitle').mockResolvedValue({
      code: 0,
      message: 'ok',
      data: {
        subtitle_ref: '/media/drama-dubbing/subtitles/ep1-en.srt',
        filename: 'ep1-en.srt',
        cue_count: 14,
        max_end_seconds: 26,
      },
    })

    const wrapper = mount(DramaTranslationPage, {
      global: { plugins: [createPinia(), router] },
    })

    try {
      await flushPromises()
      const sourcePanel = wrapper.get('[data-test="dubbing-source-panel"]')

      // 1. Drag enter highlights entire left panel; drop first file onto panel
      await sourcePanel.trigger('dragenter', { dataTransfer: { types: ['Files'] } })
      expect(sourcePanel.classes()).toContain('is-dragging')

      const file1 = new File([new Uint8Array(1024)], '139.mp4', { type: 'video/mp4' })
      await sourcePanel.trigger('drop', { dataTransfer: { types: ['Files'], files: [file1] } })
      await flushPromises()

      expect(sourcePanel.classes()).not.toContain('is-dragging')
      expect(probeSpy).toHaveBeenCalledWith(file1)
      expect(uploadVideoSpy).not.toHaveBeenCalled()
      expect(wrapper.text()).toContain('139.mp4')

      // 2. Drop a second file into the lower append area below 139.mp4
      const appendArea = wrapper.get('[data-test="dubbing-append-dropzone"]')
      const file2 = new File([new Uint8Array(1024)], '140.mp4', { type: 'video/mp4' })
      await appendArea.trigger('drop', { dataTransfer: { types: ['Files'], files: [file2] } })
      await flushPromises()

      expect(probeSpy).toHaveBeenCalledWith(file2)
      expect(wrapper.text()).toContain('140.mp4')
      expect(wrapper.text()).toContain('2 集 × 1 语种 = 2 条任务')

      // 3. Switch to custom SRT mode and drag-and-drop an .srt file
      await wrapper.get('[data-dubbing-mode="custom_subtitle"]').trigger('click')
      const srtZone = wrapper.get('[data-test="dubbing-srt-dropzone"]')
      await srtZone.trigger('dragenter', { dataTransfer: { types: ['Files'] } })
      expect(srtZone.classes()).toContain('is-dragging')

      const srtFile = new File(['1\n00:00:01,000 --> 00:00:03,000\nHello\n'], 'ep1-en.srt', { type: 'text/plain' })
      await srtZone.trigger('drop', { dataTransfer: { types: ['Files'], files: [srtFile] } })
      await flushPromises()

      expect(srtUploadSpy).toHaveBeenCalledWith(srtFile)
      expect(wrapper.text()).toContain('ep1-en.srt')
    } finally {
      wrapper.unmount()
    }
  })
})
