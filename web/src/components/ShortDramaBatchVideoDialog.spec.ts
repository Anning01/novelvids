import { mount } from '@vue/test-utils'
import { afterEach, describe, expect, it } from 'vitest'
import AppButton from './AppButton.vue'
import AppSelect from './AppSelect.vue'
import ShortDramaBatchVideoDialog from './ShortDramaBatchVideoDialog.vue'
import type { VideoGenerationModel } from '@/types'

const scenes = [
  { id: 11, sequence: 1, mode: 'reference' as const, duration: 6 },
  { id: 12, sequence: 2, mode: 'reference' as const, duration: 6, disabled: true, disabledReason: '已完成' },
  { id: 13, sequence: 3, mode: 'reference' as const, duration: 8 },
]

const models: VideoGenerationModel[] = [{
  config_id: 7,
  name: 'Seedance 2.5',
  model: 'seedance-endpoint',
  model_type: 'seedance_2_5',
  concurrency: 2,
  capabilities: {
    resolutions: ['720p', '1080p'], aspect_ratios: ['adaptive', '16:9'], aspect_ratios_by_mode: { reference: ['adaptive', '16:9'] },
    output_formats: ['mp4'], generation_modes: ['reference'], duration_min: 4, duration_max: 30,
    supports_auto_duration: true, supports_audio: true, supports_return_last_frame: true, max_reference_images: 30, max_reference_videos: 10,
    max_reference_audios: 10, reference_video_duration_max: 30, reference_video_total_duration_max: 30,
    reference_audio_duration_max: 30, reference_audio_total_duration_max: 30, reference_image_formats: ['png'], reference_video_formats: ['mp4'],
    reference_video_codecs: ['h264'], reference_video_audio_codecs: ['aac'], reference_video_resolutions: ['720p', '1080p'],
    reference_image_max_size_mb: 30, reference_video_max_size_mb: 200, reference_media_duration_min: 2, reference_media_ratio_min: 0.4,
    reference_media_ratio_max: 2.5, reference_media_side_min: 300, reference_media_side_max: 6000, reference_video_pixels_min: 409600,
    reference_video_pixels_max: 8295044, reference_video_fps_min: 24, reference_video_fps_max: 60,
    default_resolution: '720p', default_aspect_ratio: 'adaptive', default_output_format: 'mp4', default_generate_audio: true,
  },
}]

const global = { components: { AppButton }, stubs: { Teleport: true } }

afterEach(() => {
  document.body.innerHTML = ''
})

describe('ShortDramaBatchVideoDialog', () => {
  it('renders every scene while preventing unavailable scenes from being selected', () => {
    const wrapper = mount(ShortDramaBatchVideoDialog, {
      props: { open: true, scenes, models },
      global,
    })

    expect(wrapper.text()).toContain('批量生视频')
    expect(wrapper.findAll('.batch-video-scene')).toHaveLength(3)
    expect(wrapper.findAll('input[type="checkbox"]')[1]!.attributes('disabled')).toBeDefined()
    expect(wrapper.findAll('.batch-video-scene')[1]!.attributes('title')).toBe('已完成')
  })

  it('supports selecting individual scenes and exposes a clear start action', async () => {
    const wrapper = mount(ShortDramaBatchVideoDialog, {
      props: { open: true, scenes, models },
      global,
    })

    const inputs = wrapper.findAll('input[type="checkbox"]')
    await inputs[0]!.setValue(true)
    await inputs[2]!.setValue(true)

    const submit = wrapper.find('.batch-video-dialog__submit')
    expect(submit.text()).toBe('开始')
    expect(submit.attributes('aria-label')).toBe('生成所选 2 条分镜视频')
    await submit.trigger('click')
    expect(wrapper.emitted('generate')).toEqual([[{
      sceneIds: [11, 13],
      modelConfigId: 7,
      resolution: '720p',
      aspectRatio: 'adaptive',
      returnLastFrame: false,
    }]])
  })

  it.each(['light', 'dark'])('shows the selected generation duration in %s mode', async theme => {
    document.documentElement.dataset.appTheme = theme
    const wrapper = mount(ShortDramaBatchVideoDialog, {
      props: { open: true, scenes: [{ ...scenes[0]!, duration: 2 }, scenes[1]!, { ...scenes[2]!, duration: 35 }], models },
      global,
    })
    try {
      const total = wrapper.get('.batch-video-dialog__duration')
      expect(total.text()).toBe('已选分镜共 0 秒')
      await wrapper.get('.batch-video-dialog__select-all').trigger('click')
      expect(total.text()).toBe('已选分镜共 34 秒')
      await wrapper.findAll('input[type="checkbox"]')[0]!.setValue(false)
      expect(total.text()).toBe('已选分镜共 30 秒')
      await wrapper.setProps({ parametersOnly: true })
      expect(wrapper.find('.batch-video-dialog__duration').exists()).toBe(false)
    } finally {
      wrapper.unmount()
      delete document.documentElement.dataset.appTheme
    }
  })

  it('applies one model, ratio and resolution and enables sequential last-frame generation', async () => {
    const wrapper = mount(ShortDramaBatchVideoDialog, {
      props: { open: true, scenes, models, initialResolution: '1080p', initialAspectRatio: '16:9' },
      global,
    })

    await wrapper.find('.batch-video-dialog__select-all').trigger('click')
    await wrapper.get('.batch-video-last-frame').trigger('click')
    expect(wrapper.get('.batch-video-last-frame').attributes('aria-checked')).toBe('true')
    expect(wrapper.get('.batch-video-last-frame').text()).toContain('按分镜顺序逐个执行')
    expect(wrapper.findAllComponents(AppSelect)).toHaveLength(3)
    await wrapper.get('.batch-video-dialog__submit').trigger('click')

    expect(wrapper.emitted('generate')).toEqual([[{
      sceneIds: [11, 13],
      modelConfigId: 7,
      resolution: '1080p',
      aspectRatio: '16:9',
      returnLastFrame: true,
    }]])
  })

  it('selects all eligible scenes and closes with Escape', async () => {
    const wrapper = mount(ShortDramaBatchVideoDialog, {
      props: { open: true, scenes, models },
      global,
    })

    await wrapper.find('.batch-video-dialog__select-all').trigger('click')
    expect(wrapper.find('.batch-video-dialog__submit').text()).toBe('开始')
    expect(wrapper.findAll('input[type="checkbox"]').map(input => (input.element as HTMLInputElement).checked)).toEqual([true, false, true])

    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
    expect(wrapper.emitted('close')).toHaveLength(1)
  })

  it('applies all chapter parameters and remembers them without generating media', async () => {
    const auto = { model_config_id: 8, resolution: '2k' as const }
    const wrapper = mount(ShortDramaBatchVideoDialog, { props: { open: true, parametersOnly: true, scenes, models,
      initialReturnLastFrame: true, initialAspectRatio: '16:9', initialResolution: '720p', initialAutoEnhancement: auto,
      enhancementModels: [{ id: 8, name: 'HD', resolutions: [{ value: '2k', short_side: 1440 }] }] }, global })
    expect(wrapper.find('.batch-video-dialog__scroller').exists()).toBe(false)
    expect(wrapper.get('.batch-video-last-frame').attributes('aria-checked')).toBe('true')
    expect(wrapper.text()).toContain('保存为本项目后续章节的默认参数')
    await wrapper.get('.batch-video-dialog__submit').trigger('click')
    expect(wrapper.emitted('applyDefaults')).toEqual([[{ model_config_id: 7, resolution: '720p', aspect_ratio: '16:9',
      return_last_frame: true, auto_enhancement: auto }, true]])
    expect(wrapper.emitted('generate')).toBeUndefined()
    wrapper.unmount()
  })

  it('includes explicitly selected automatic enhancement in batch generation but blocks equal targets', async () => {
    const auto = { model_config_id: 8, resolution: '1080p' as const }
    const wrapper = mount(ShortDramaBatchVideoDialog, { props: { open: true, scenes, models, initialResolution: '720p',
      initialAutoEnhancement: auto, enhancementModels: [{ id: 8, name: 'HD', resolutions: [{ value: '1080p', short_side: 1080 }] }] }, global })
    await wrapper.get('.batch-video-dialog__select-all').trigger('click')
    await wrapper.get('.batch-video-dialog__submit').trigger('click')
    expect(wrapper.emitted('generate')?.[0]?.[0]).toEqual(expect.objectContaining({ autoEnhancement: auto }))
    await wrapper.setProps({ open: false }); await wrapper.setProps({ open: true, initialResolution: '1080p' })
    await wrapper.get('.batch-video-dialog__select-all').trigger('click')
    expect(wrapper.get('.batch-video-dialog__submit').attributes('disabled')).toBeDefined()
    wrapper.unmount()
  })

  it('matches initial 720p against 720P, caps excess images to max_reference_images, and applies 1.2x multiplier once', async () => {
    const pricedModel: VideoGenerationModel = {
      ...models[0]!,
      capabilities: {
        ...models[0]!.capabilities,
        resolutions: ['480P', '720P', '1080P'],
        default_resolution: '1080P',
        max_reference_images: 4,
      },
      pricing: {
        type: 'video',
        currency: 'CNY',
        billing_unit: 'second',
        prices: { '480p': 0.1, '720p': 0.18, '1080p': 0.36 },
        video_reference_prices: { '720p': 0.18, '1080p': 0.36 },
        input_image: { first_free: 2, price_per_image: 0.2 },
        discount: 1.2,
      },
    }
    const wrapper = mount(ShortDramaBatchVideoDialog, {
      props: {
        open: true,
        initialResolution: '720p',
        models: [pricedModel],
        scenes: [{
          id: 99,
          sequence: 1,
          mode: 'reference',
          duration: 15,
          hasVideoReference: true,
          inputVideoSeconds: 5,
          inputImageCount: 7, // capped to max_reference_images = 4 -> 2 billable images
        }],
      },
      global,
    })
    await wrapper.get('.batch-video-dialog__select-all').trigger('click')
    // (15*0.18 + 5*0.18 + (4-2)*0.20) * 1.2 = (2.70 + 0.90 + 0.40) * 1.2 = 4.80
    expect(wrapper.get('.batch-video-dialog__submit').text()).toContain('¥4.80')
    wrapper.unmount()
  })
})

describe('ShortDramaBatchVideoDialog autosave switch', () => {
  const parametersOnly = { open: true, parametersOnly: true, scenes, models } as const

  it('reflects the browser autosave preference and emits changes without applying parameters', async () => {
    const wrapper = mount(ShortDramaBatchVideoDialog, { props: parametersOnly, global })
    const autosave = () => wrapper.get('.batch-video-remember [role="switch"]')
    expect(autosave().attributes('aria-checked')).toBe('true')
    await autosave().trigger('click')
    expect(wrapper.emitted('update:autoSave')).toEqual([[false]])
    expect(wrapper.emitted('applyDefaults')).toBeUndefined()
    await wrapper.setProps({ autoSave: false })
    expect(autosave().attributes('aria-checked')).toBe('false')
    wrapper.unmount()
  })

  it('hides the autosave switch outside the parameters dialog', () => {
    const wrapper = mount(ShortDramaBatchVideoDialog, { props: { ...parametersOnly, parametersOnly: false }, global })
    expect(wrapper.text()).not.toContain('自动保存分镜修改')
    wrapper.unmount()
  })
})
