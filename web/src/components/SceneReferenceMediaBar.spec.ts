import { libraryApi } from '@/features/resource-library/api'
import { flushPromises, mount } from '@vue/test-utils'
import { describe, expect, it, vi } from 'vitest'
import AppButton from './AppButton.vue'
import SceneReferenceMediaBar from './SceneReferenceMediaBar.vue'
import type { VideoGenerationModel } from '@/types'
import { referenceAudioUsage } from '@/shared/referenceAudioUsage'

vi.mock('@/features/resource-library/api', () => ({ libraryApi: { get: vi.fn() } }))

const model: VideoGenerationModel = {
  config_id: 7,
  name: 'Seedance 2.5',
  model: 'seedance-endpoint',
  model_type: 'seedance_2_5',
  concurrency: 2,
  capabilities: {
    resolutions: ['720p'], aspect_ratios: ['adaptive'], aspect_ratios_by_mode: { reference: ['adaptive'] },
    output_formats: ['mp4', 'mov'], generation_modes: ['reference', 'keyframes'], duration_min: 4, duration_max: 30,
    supports_auto_duration: true, supports_audio: true, supports_return_last_frame: true, max_reference_images: 30, max_reference_videos: 10,
    max_reference_audios: 10, reference_video_duration_max: 30, reference_video_total_duration_max: 30,
    reference_audio_duration_max: 30, reference_audio_total_duration_max: 30,
    reference_image_formats: ['jpg', 'png', 'webp'], reference_video_formats: ['mp4', 'mov'],
    reference_video_codecs: ['h264', 'hevc'], reference_video_audio_codecs: ['aac', 'mp3'],
    reference_video_resolutions: ['480p', '720p', '1080p', '4k'], reference_image_max_size_mb: 30,
    reference_video_max_size_mb: 200, reference_media_duration_min: 2, reference_media_ratio_min: 0.4,
    reference_media_ratio_max: 2.5, reference_media_side_min: 300, reference_media_side_max: 6000,
    reference_video_pixels_min: 409600, reference_video_pixels_max: 8295044, reference_video_fps_min: 24,
    reference_video_fps_max: 60, default_resolution: '720p', default_aspect_ratio: 'adaptive',
    default_output_format: 'mp4', default_generate_audio: true,
  },
}

describe('SceneReferenceMediaBar', () => {
  it.each(['light', 'dark'])('explains overflow assets without an over-limit image count in %s', theme => {
    document.documentElement.dataset.theme = theme
    const wrapper = mount(SceneReferenceMediaBar, { props: {
      model: { ...model, capabilities: { ...model.capabilities, max_reference_images: 9 } },
      assetImageCount: 9, assetsUseDescriptions: true, media: [],
    } })
    expect(wrapper.get('[role="status"]').text()).toContain('图片 9/9')
    expect(wrapper.text()).toContain('超出上限的资产改用文字描述')
    wrapper.unmount()
    delete document.documentElement.dataset.theme
  })

  it.each(['light', 'dark'])('shows audio limits and hides incomplete durations in %s', async theme => {
    document.documentElement.dataset.theme = theme
    const audioModel = { ...model, capabilities: { ...model.capabilities, max_reference_audios: 3, reference_audio_duration_min: 2, reference_audio_duration_max: 15, reference_audio_total_duration_max: 15 } }
    const wrapper = mount(SceneReferenceMediaBar, { props: { model: audioModel, media: [], assetImageCount: 0, audioDurations: [5, 6] } })
    expect(wrapper.text()).toContain('音频 2/3')
    expect(wrapper.text()).toContain('11.0/15s')
    expect(wrapper.get('[title*="相同音色"]').attributes('title')).toContain('每条 2–15 秒')
    expect(wrapper.find('[role="alert"]').exists()).toBe(false)
    await wrapper.setProps({ audioDurations: [5, null] })
    expect(wrapper.text()).toContain('音频 2/3')
    expect(wrapper.text()).not.toContain('音频时长待确认')
    expect(wrapper.text()).not.toContain('5.0/15s')
    await wrapper.setProps({ audioDurations: [6, 5, 5] })
    expect(wrapper.get('[role="alert"]').text()).toContain('参考音频总时长超过 15 秒')
    await wrapper.setProps({ audioDurations: [3, 3, 3, 3] })
    expect(wrapper.get('[role="alert"]').text()).toContain('参考音频超过 3 个')
    await wrapper.setProps({ disabled: true, audioDurations: [] })
    expect(wrapper.text()).toContain('音频 0/3')
    expect(wrapper.get('.reference-add').attributes('disabled')).toBeDefined()
    await wrapper.setProps({ disabled: false, model: null })
    expect(wrapper.text()).toContain('音频 0/0')
    expect(wrapper.text()).toContain('请先启用视频模型')
    wrapper.unmount()
    delete document.documentElement.dataset.theme
  })

  it.each([
    [[2, 13], '', true],
    [[1, 5], '单条参考音频需为 2–15 秒', true],
    [[16], '单条参考音频需为 2–15 秒', true],
    [[8, 8], '参考音频总时长超过 15 秒', true],
    [[8, null], '', false],
    [[0], '单条参考音频需为 2–15 秒', true],
  ] as const)('validates known audio durations %s', (durations, error, durationComplete) => {
    const caps = { ...model.capabilities, reference_audio_duration_min: 2, reference_audio_duration_max: 15, reference_audio_total_duration_max: 15 }
    expect(referenceAudioUsage([...durations], caps)).toMatchObject({ error, durationComplete })
  })
  it('counts project asset images together with uploaded references', () => {
    const wrapper = mount(SceneReferenceMediaBar, {
      props: {
        model,
        assetImageCount: 3,
        media: [
          { type: 'image', url: '/media/look.png', name: 'look.png', width: 1024, height: 1024 },
          { type: 'video', url: '/media/move.mp4', name: 'move.mp4', duration: 8 },
        ],
      },
    })

    expect(wrapper.text()).toContain('图片 4/30')
    expect(wrapper.text()).toContain('视频 1/10')
    expect(wrapper.text()).toContain('8.0/30s')
    expect(wrapper.text()).toContain('资产图已计入')
    expect(wrapper.get('input').attributes('accept')).toContain('.mov')
    expect(wrapper.get('input').attributes('accept')).toContain('.mp3')
    expect(wrapper.get('input').attributes('accept')).toContain('.wav')
    expect(wrapper.get('video.reference-video').attributes('src')).toBe('/media/move.mp4')
    expect((wrapper.get('video.reference-video').element as HTMLVideoElement).muted).toBe(true)
    expect(wrapper.get('.reference-name').text()).toContain('look.png')
    expect(wrapper.get('[aria-label="移除 look.png"] svg').classes()).toContain('lucide-x')
  })

  it('emits selected files and removal actions', async () => {
    const wrapper = mount(SceneReferenceMediaBar, {
      props: { model, assetImageCount: 0, media: [{ type: 'image', url: '/media/look.png', name: 'look.png' }] },
    })
    const file = new File(['image'], 'reference.png', { type: 'image/png' })
    const input = wrapper.get('input')
    Object.defineProperty(input.element, 'files', { configurable: true, value: [file] })
    await input.trigger('change')
    await wrapper.get('[aria-label="移除 look.png"]').trigger('click')

    expect(wrapper.emitted('upload')).toEqual([[[file]]])
    expect(wrapper.emitted('remove')).toEqual([[0]])
  })

  it('opens the image lightbox when a reference thumbnail is clicked', async () => {
    const wrapper = mount(SceneReferenceMediaBar, {
      props: {
        model,
        assetImageCount: 0,
        media: [{ type: 'image', url: '/media/look.png', name: '首帧参考.png' }],
      },
      global: { components: { AppButton }, stubs: { Teleport: true } },
    })

    await wrapper.get('[aria-label="放大查看 首帧参考.png"]').trigger('click')

    const lightbox = wrapper.get('.image-lightbox')
    expect(lightbox.attributes('aria-label')).toBe('图片放大查看')
    expect(lightbox.get('img').attributes('src')).toBe('/media/look.png')
    expect(lightbox.get('img').attributes('alt')).toBe('首帧参考.png')
  })

  it('opens the video preview dialog when a reference video thumbnail is clicked and highlights over-limit videos', async () => {
    const limitedModel = {
      ...model,
      capabilities: { ...model.capabilities, max_reference_videos: 0, reference_video_total_duration_max: 0 },
    }
    const wrapper = mount(SceneReferenceMediaBar, {
      props: {
        model: limitedModel,
        assetImageCount: 0,
        media: [{ type: 'video', url: '/media/move.mp4', name: '123', duration: 8 }],
      },
      global: { components: { AppButton }, stubs: { Teleport: true } },
    })

    expect(wrapper.get('.reference-summary .is-over-limit').text()).toContain('视频 1/0')
    await wrapper.get('[aria-label="播放预览 123"]').trigger('click')

    const dialog = wrapper.get('.video-preview-dialog')
    expect(dialog.attributes('aria-label')).toBe('123视频预览')
    expect(dialog.get('video').attributes('src')).toBe('/media/move.mp4')
  })

  it('hides a missing uploaded preview instead of showing a broken image icon', async () => {
    const wrapper = mount(SceneReferenceMediaBar, {
      props: { model, assetImageCount: 0, media: [{ type: 'image', url: '/media/missing.png', name: '已失效图片' }] },
    })
    const image = wrapper.get('.reference-image-preview img')
    await image.trigger('error')
    expect((image.element as HTMLImageElement).hidden).toBe(true)
    expect(wrapper.find('.reference-image-preview .lucide-image').exists()).toBe(true)
  })

  it('disables upload in keyframe mode and counts uploaded reference audios with character voice offset', () => {
    const wrapper = mount(SceneReferenceMediaBar, {
      props: { model, assetImageCount: 0, media: [], disabled: true },
    })
    expect(wrapper.get('[aria-label="上传参考图片、视频或音频"]').attributes()).toHaveProperty('disabled')

    const withAudio = mount(SceneReferenceMediaBar, {
      props: {
        model,
        assetImageCount: 0,
        sequentialLabels: true,
        audioDurations: [4.5],
        audioOffset: 1,
        media: [{ type: 'audio', url: '/media/bgm.mp3', name: 'raw.mp3', duration: 5.5 }],
      },
    })
    expect(withAudio.text()).toContain('音频 2/10')
    expect(withAudio.text()).toContain('10.0/30s')
    expect(withAudio.get('.reference-name').text()).toBe('音频2')
  })

  it('marks the provider-rejected upload for quick location', () => {
    const wrapper = mount(SceneReferenceMediaBar, {
      props: {
        model,
        assetImageCount: 0,
        highlightedMediaIndex: 1,
        media: [
          { type: 'image', url: '/media/one.png', name: '第一张' },
          { type: 'image', url: '/media/two.png', name: '第二张' },
        ],
      },
    })

    expect(wrapper.get('[data-reference-media-index="1"]').classes()).toContain('is-reference-highlighted')
    expect(wrapper.get('[data-reference-media-index="0"]').classes()).not.toContain('is-reference-highlighted')
  })
})


it('shows a removable invalid state for a deleted library video', async () => {
  vi.mocked(libraryApi.get).mockRejectedValueOnce(new Error('deleted'))
  const wrapper = mount(SceneReferenceMediaBar, { props: {
    model, assetImageCount: 0, media: [{ type: 'video', url: '/media/deleted.mp4', library_resource_id: 8, name: 'Deleted motion' }],
  } })
  await flushPromises()
  expect(wrapper.get('[role="alert"]').text()).toContain('已失效')
  expect(wrapper.find('video').exists()).toBe(false)
  await wrapper.get('[aria-label="移除 Deleted motion"]').trigger('click')
  expect(wrapper.emitted('remove')).toEqual([[0]])
})
