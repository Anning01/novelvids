import { flushPromises, mount } from '@vue/test-utils'
import AppButton from './AppButton.vue'
import { defineComponent } from 'vue'
import { describe, expect, it } from 'vitest'
import SceneVideoParameterPicker from './SceneVideoParameterPicker.vue'
import type { VideoGenerationModel } from '@/types'
import MediaGenerationModelSelector from '@/features/workbench/components/MediaGenerationModelSelector.vue'

const model = {
  config_id: 9,
  name: 'Seedance 2.5',
  model: 'seedance-2.5-endpoint',
  model_type: 'seedance_2_5',
  concurrency: 2,
  capabilities: {
    resolutions: ['480p', '720p'], aspect_ratios: ['16:9', '9:16', '1:1', 'adaptive'],
    aspect_ratios_by_mode: { reference: ['16:9', '9:16', '1:1', 'adaptive'], keyframes: ['adaptive'] },
    output_formats: ['mp4', 'mov'], generation_modes: ['reference', 'keyframes'], duration_min: 4, duration_max: 30,
    supports_auto_duration: true, supports_audio: true, supports_return_last_frame: true,
    max_reference_images: 30, max_reference_videos: 10, max_reference_audios: 10,
    reference_video_duration_max: 30, reference_video_total_duration_max: 30,
    reference_audio_duration_max: 30, reference_audio_total_duration_max: 30,
    reference_image_formats: ['jpg', 'png'], reference_video_formats: ['mp4', 'mov'],
    reference_video_codecs: ['h264', 'hevc'], reference_video_audio_codecs: ['aac', 'mp3'],
    reference_video_resolutions: ['480p', '720p', '1080p', '4k'], reference_image_max_size_mb: 30,
    reference_video_max_size_mb: 200, reference_media_duration_min: 2, reference_media_ratio_min: 0.4,
    reference_media_ratio_max: 2.5, reference_media_side_min: 300, reference_media_side_max: 6000,
    reference_video_pixels_min: 409600, reference_video_pixels_max: 8295044,
    reference_video_fps_min: 24, reference_video_fps_max: 60,
    default_resolution: '720p', default_aspect_ratio: 'adaptive', default_output_format: 'mp4',
    default_generate_audio: true,
  },
} satisfies VideoGenerationModel

describe('SceneVideoParameterPicker', () => {
  it('offers only the supported Muse durations and emits the selected seconds', async () => {
    const wrapper = mount(SceneVideoParameterPicker, {
      props: { model: { ...model, capabilities: { ...model.capabilities, duration_min: 5,
        duration_max: 10, duration_choices: [5, 6, 8, 10] } },
        mode: 'reference', duration: 7, aspectRatio: '16:9', resolution: '720p', returnLastFrame: false },
      global: { components: { AppButton }, stubs: { Teleport: true } },
    })
    expect(wrapper.findAll('select')).toHaveLength(0)
    await wrapper.get('button').trigger('click')
    const durationTrigger = wrapper.get('[aria-label="视频时长"][aria-haspopup="listbox"]')
    await durationTrigger.trigger('click')
    const options = wrapper.findAll('[role="option"]')
    expect(options.map(option => option.text().trim())).toEqual(['5 秒', '6 秒', '8 秒', '10 秒'])
    await options[2]!.trigger('click')
    expect(wrapper.emitted('update:duration')).toEqual([[8]])
    wrapper.unmount()
  })

  it('can select an enhancement target from a nested teleported menu without closing the parameter panel', async () => {
    const host = document.createElement('div')
    document.body.append(host)
    const wrapper = mount(SceneVideoParameterPicker, { attachTo: host, props: { model,
      mode: 'reference', duration: 8, aspectRatio: '16:9', resolution: '720p', returnLastFrame: false,
      autoEnhancement: { model_config_id: 8, resolution: '1080p' },
      enhancementModels: [{ id: 8, name: 'HD', resolutions: [{ value: '1080p', short_side: 1080 }, { value: '2k', short_side: 1440 }] }] },
      global: { components: { AppButton } } })
    await wrapper.get('button').trigger('click'); await flushPromises()
    document.querySelector<HTMLButtonElement>('[aria-label="自动高清化目标"][aria-haspopup="listbox"]')!.click()
    await flushPromises()
    const menu = document.querySelector<HTMLElement>('.video-parameter-child-menu')!
    expect(menu.style.zIndex).toBe('1500')
    const option = [...menu.querySelectorAll<HTMLButtonElement>('[role="option"]')].find(item => item.textContent?.includes('2K'))!
    option.dispatchEvent(new MouseEvent('pointerdown', { bubbles: true })); option.click(); await flushPromises()
    expect(document.querySelector('[role="dialog"][aria-label="视频生成参数"]')).not.toBeNull()
    expect(wrapper.emitted('update:autoEnhancement')).toEqual([[{ model_config_id: 8, resolution: '2k' }]])
    wrapper.unmount(); host.remove()
  })
  it('renders model capabilities and emits parameter changes', async () => {
    const wrapper = mount(SceneVideoParameterPicker, {
      props: {
        model,
        mode: 'reference',
        duration: 6,
        aspectRatio: '16:9',
        resolution: '720p',
        returnLastFrame: false,
      },
      global: { stubs: { Teleport: true } },
    })

    expect(wrapper.text()).toContain('6秒 · 16:9 · 720p')
    await wrapper.get('[aria-label="设置视频时长、比例、分辨率和尾帧衔接"]').trigger('click')
    expect(wrapper.text()).toContain('当前 6 秒')
    expect(wrapper.text()).toContain('最短 4 秒')
    expect(wrapper.text()).toContain('最长 30 秒')
    expect(wrapper.text()).toContain('画面比例')
    expect(wrapper.text()).toContain('480p')
    expect(wrapper.text()).toContain('返回尾帧')
    const lightPanelStyle = wrapper.get('[role="dialog"][aria-label="视频生成参数"]').attributes('style')
    expect(lightPanelStyle).toContain('--app-surface-raised: #fff')
    expect(lightPanelStyle).toContain('color-scheme: light')

    await wrapper.get('input[type="range"]').setValue('12')
    const ratioButton = wrapper.findAll('button').find(button => button.text() === '9:16')
    const resolutionButton = wrapper.findAll('button').find(button => button.text() === '480p')
    await ratioButton?.trigger('click')
    await resolutionButton?.trigger('click')
    await wrapper.get('[role="switch"]').trigger('click')

    expect(wrapper.emitted('update:duration')).toEqual([[12]])
    expect(wrapper.emitted('update:aspectRatio')).toEqual([['9:16']])
    expect(wrapper.emitted('update:resolution')).toEqual([['480p']])
    expect(wrapper.emitted('update:returnLastFrame')).toEqual([[true]])
  })

  it('uses mode-specific ratios from the selected model', async () => {
    const wrapper = mount(SceneVideoParameterPicker, {
      props: {
        model,
        mode: 'keyframes',
        duration: 30,
        aspectRatio: '16:9',
        resolution: '720p',
        returnLastFrame: true,
      },
      global: { stubs: { Teleport: true } },
    })

    expect(wrapper.text()).toContain('30秒 · 自适应 · 720p')
    await wrapper.get('[aria-label="设置视频时长、比例、分辨率和尾帧衔接"]').trigger('click')
    expect(wrapper.findAll('.ratio-grid button')).toHaveLength(1)
    expect(wrapper.get('.ratio-grid button').text()).toBe('AUTO自适应')
  })

  it('updates the compact trigger icon when the aspect ratio changes', async () => {
    const wrapper = mount(SceneVideoParameterPicker, {
      props: {
        model,
        mode: 'reference',
        duration: 6,
        aspectRatio: '16:9',
        resolution: '720p',
        returnLastFrame: false,
      },
      global: { stubs: { Teleport: true } },
    })

    expect(wrapper.get('.summary-icon').attributes('style')).toContain('width: 21px')
    await wrapper.setProps({ aspectRatio: '9:16' })
    expect(wrapper.get('.summary-icon').attributes('style')).toContain('width: 12px')
    expect(wrapper.get('.summary-icon').attributes('style')).toContain('height: 18px')
    await wrapper.setProps({ aspectRatio: '1:1' })
    expect(wrapper.get('.summary-icon').attributes('style')).toContain('width: 12px')
    expect(wrapper.get('.summary-icon').attributes('style')).toContain('height: 12px')
  })

  it('keeps the model list and parameter panel mutually exclusive', async () => {
    const harness = defineComponent({
      components: { MediaGenerationModelSelector, SceneVideoParameterPicker },
      setup: () => ({
        model,
        modelOptions: [{ value: 9, label: 'Seedance 2.5' }],
      }),
      template: `
        <div>
          <MediaGenerationModelSelector :model-value="9" :options="modelOptions" />
          <SceneVideoParameterPicker
            :model="model"
            mode="reference"
            :duration="6"
            aspect-ratio="16:9"
            resolution="720p"
            :return-last-frame="false"
          />
        </div>
      `,
    })
    const wrapper = mount(harness, { global: { stubs: { Teleport: true } } })

    await wrapper.get('[aria-label="视频模型"]').trigger('click')
    expect(wrapper.find('[role="listbox"]').exists()).toBe(true)

    await wrapper.get('[aria-label="设置视频时长、比例、分辨率和尾帧衔接"]').trigger('click')
    expect(wrapper.find('[role="listbox"]').exists()).toBe(false)
    expect(wrapper.find('[role="dialog"][aria-label="视频生成参数"]').exists()).toBe(true)

    await wrapper.get('[aria-label="视频模型"]').trigger('click')
    expect(wrapper.find('[role="dialog"][aria-label="视频生成参数"]').exists()).toBe(false)
    expect(wrapper.find('[role="listbox"]').exists()).toBe(true)
    wrapper.unmount()
  })

  it('carries the workflow surface theme into the teleported parameter panel', async () => {
    const surface = document.createElement('div')
    surface.className = 'viral-workbench-surface-theme'
    surface.style.setProperty('--vf-bg-elevated', '#211e1b')
    surface.style.setProperty('--vf-text-primary', '#eee9e2')
    surface.style.setProperty('--vf-border-strong', '#645a51')
    surface.style.colorScheme = 'dark'
    document.body.append(surface)
    const wrapper = mount(SceneVideoParameterPicker, {
      attachTo: surface,
      props: {
        model,
        mode: 'reference',
        duration: 6,
        aspectRatio: '16:9',
        resolution: '720p',
        returnLastFrame: false,
      },
      global: { stubs: { Teleport: true } },
    })

    await wrapper.get('[aria-label="设置视频时长、比例、分辨率和尾帧衔接"]').trigger('click')
    const panelStyle = wrapper.get('[role="dialog"][aria-label="视频生成参数"]').attributes('style')
    expect(panelStyle).toContain('--app-surface-raised: #211e1b')
    expect(panelStyle).toContain('--app-text: #eee9e2')
    expect(panelStyle).toContain('--app-border-strong: #645a51')
    expect(panelStyle).toContain('color-scheme: dark')
    wrapper.unmount()
    surface.remove()
  })
})

it('dismisses on a press in the surrounding editor even when it stops pointer events', async () => {
  const editor = document.createElement('section')
  const prompt = document.createElement('textarea')
  editor.append(prompt)
  document.body.append(editor)
  editor.addEventListener('pointerdown', event => event.stopPropagation())
  const wrapper = mount(SceneVideoParameterPicker, {
    attachTo: editor, props: { model, mode: 'reference', duration: 6, aspectRatio: '16:9', resolution: '720p', returnLastFrame: false },
  })
  try {
    const trigger = wrapper.get('button')
    await trigger.trigger('click')
    const panel = document.querySelector('.video-parameter-panel')!
    panel.dispatchEvent(new Event('pointerdown', { bubbles: true }))
    expect(trigger.attributes('aria-expanded')).toBe('true')
    prompt.dispatchEvent(new Event('pointerdown', { bubbles: true }))
    await flushPromises()
    expect(trigger.attributes('aria-expanded')).toBe('false')
  } finally {
    wrapper.unmount()
    editor.remove()
  }
})
