import { flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { describe, expect, it, vi } from 'vitest'
import { api } from '@/api'
import { setLocale } from '@/i18n'
import { TaskStatusEnum, type Video } from '@/types'
import VideoAudioEnhanceButton from './VideoAudioEnhanceButton.vue'

const sampleVideo: Video = {
  id: 301,
  scene_id: 18,
  model_type: 4,
  url: '/media/videos/301-raw.mp4',
  status: TaskStatusEnum.COMPLETED,
  metadata: { duration: 12 },
  created_at: '2026-12-15T00:00:00Z',
  updated_at: '2026-12-15T00:00:00Z',
}

describe('VideoAudioEnhanceButton', () => {
  it.each(['light', 'dark'] as const)('loads preserved storyboard dialogue draft, allows fixing mispronounced words, and submits in %s theme', async theme => {
    setLocale('zh')
    document.documentElement.dataset.appTheme = theme
    const draftSpy = vi.spyOn(api, 'videoAudioEnhancementDraft').mockResolvedValue({
      code: 0,
      message: 'ok',
      data: {
        video_id: 301,
        scene_id: 18,
        duration_seconds: 12,
        default_prompt: '总时长约 12 秒。苏玄参考@音频1音色。\n苏玄（@音频1）以冷硬的语气说：“不用你管！”\n环境与动作音效：玉盒闭合的清响、脚步渐远声。',
        source_prompt: '台词：[冷硬] 苏玄：不用你管！',
        voice_references: [{ tag: '@音频1', nickname: '清冷少年', subjects: ['苏玄'] }],
        models: [{
          id: 25,
          name: 'SeedAudio-1.5 音频增强',
          model: 'doubao-seed-audio-1-5-261128',
          price_per_minute: 4.8,
          price_per_second: 0.08,
          discount: 1,
          currency: 'CNY',
        }],
      },
    })
    const submitSpy = vi.spyOn(api, 'submitVideoAudioEnhancement').mockResolvedValue({
      code: 0,
      message: 'ok',
      data: {
        ...sampleVideo,
        metadata: {
          ...sampleVideo.metadata,
          raw_video_url: '/media/videos/301-raw.mp4',
          auto_audio_enhancement: { stage: 'enhancing', task_id: 'task-ae-1' },
        },
      },
    })

    const wrapper = mount(VideoAudioEnhanceButton, {
      props: { video: sampleVideo, sceneSequence: 2 },
      global: { plugins: [createPinia()], stubs: { Teleport: true } },
    })

    try {
      await wrapper.get('.video-audio-enhance-trigger').trigger('click')
      await flushPromises()
      expect(draftSpy).toHaveBeenCalledWith(301)
      expect(wrapper.text()).toContain('分镜 2 · 音频质感与台词修复')
      expect(wrapper.text()).toContain('@音频1')
      expect(wrapper.text()).toContain('苏玄')

      const textarea = wrapper.get('textarea')
      expect((textarea.element as HTMLTextAreaElement).value).toContain('不用你管！')

      // User fixes a mispronounced word directly in the preserved script
      await textarea.setValue('总时长约 12 秒。苏玄（@音频1）以冷硬的语气说：“天衍宗的事，不用你管！”')
      await wrapper.findAll('button').find(b => b.text().includes('开始音频增强'))!.trigger('click')
      await flushPromises()

      expect(submitSpy).toHaveBeenCalledWith(301, {
        model_config_id: 25,
        prompt: '总时长约 12 秒。苏玄（@音频1）以冷硬的语气说：“天衍宗的事，不用你管！”',
        output_format: 'wav',
        sample_rate: 44100,
      })
      expect(wrapper.emitted('submitted')).toHaveLength(1)
    } finally {
      wrapper.unmount()
      draftSpy.mockRestore()
      submitSpy.mockRestore()
      delete document.documentElement.dataset.appTheme
    }
  })

  it.each(['light', 'dark'] as const)('allows comparing original vs audio-enhanced versions and restoring original video in %s theme', async theme => {
    setLocale('zh')
    document.documentElement.dataset.appTheme = theme
    const enhancedVideo: Video = {
      ...sampleVideo,
      id: 302,
      url: '/media/seed-audio/enhanced/302.mp4',
      metadata: { duration: 12, audio_enhanced: true, audio_enhancement_source_video_id: 301 },
    }
    const draftSpy = vi.spyOn(api, 'videoAudioEnhancementDraft').mockResolvedValue({
      code: 0,
      message: 'ok',
      data: {
        video_id: 302,
        root_source_video_id: 301,
        scene_id: 18,
        current_scene_video_id: 302,
        duration_seconds: 12,
        default_prompt: '总时长约 12 秒。苏玄：不用你管！',
        source_prompt: '台词：苏玄：不用你管！',
        voice_references: [],
        models: [{
          id: 315,
          name: 'SeedAudio 1.5 声音质感与音轨增强',
          model: 'doubao-seed-audio-1-5-261128',
          price_per_minute: 6.0,
          price_per_second: 0.1,
          discount: 1,
          currency: 'CNY',
        }],
        versions: [
          { video_id: 301, is_original: true, applied_to_scene: false, status: 3, url: '/media/videos/301-raw.mp4' },
          { video_id: 302, is_original: false, applied_to_scene: true, status: 3, url: '/media/seed-audio/enhanced/302.mp4', output_format: 'wav', actual_cost: 1.2 },
        ],
      },
    })
    const selectSpy = vi.spyOn(api, 'selectCurrentVideo').mockResolvedValue({
      code: 0,
      message: 'ok',
      data: sampleVideo,
    })

    const wrapper = mount(VideoAudioEnhanceButton, {
      props: { video: enhancedVideo, sceneSequence: 2 },
      global: { plugins: [createPinia()], stubs: { Teleport: true } },
    })

    try {
      await wrapper.get('.video-audio-enhance-trigger').trigger('click')
      await flushPromises()
      expect(wrapper.text()).toContain('原视频')
      expect(wrapper.text()).toContain('音频增强版 (WAV)')
      expect(wrapper.text()).toContain('恢复原视频')

      // Click "恢复原视频" when the user prefers the original audio over the enhanced result
      const restoreBtn = wrapper.findAll('button').find(b => b.text().includes('恢复原视频'))!
      await restoreBtn.trigger('click')
      await flushPromises()
      expect(selectSpy).toHaveBeenCalledWith(301)
      expect(wrapper.emitted('applied')?.[0]).toEqual([301])

      // Now "使用此版本" appears for the audio-enhanced version so the user can re-enable it anytime
      const applyEnhancedBtn = wrapper.findAll('button').find(b => b.text().includes('使用此版本'))!
      await applyEnhancedBtn.trigger('click')
      await flushPromises()
      expect(selectSpy).toHaveBeenCalledWith(302)
      expect(wrapper.emitted('applied')?.[1]).toEqual([302])
    } finally {
      wrapper.unmount()
      draftSpy.mockRestore()
      selectSpy.mockRestore()
      delete document.documentElement.dataset.appTheme
    }
  })
})
