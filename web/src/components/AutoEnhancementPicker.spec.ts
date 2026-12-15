import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import AutoEnhancementPicker from './AutoEnhancementPicker.vue'
import type { EnhancementModel } from '@/features/video-export/api'
import { setLocale } from '@/i18n'

const models: EnhancementModel[] = [{
  id: 8,
  name: 'HD service',
  resolutions: [
    { value: '1080p', short_side: 1080 },
    { value: '2k', short_side: 1440 },
    { value: '4k', short_side: 2160 },
  ],
  pricing: {
    type: 'media_processing',
    currency: 'CNY',
    tiers: [
      { short_side_max: 1080, fps_max: 30, price: 5 },
      { short_side_max: 1080, fps_max: 120, price: 20 },
      { short_side_max: 1440, fps_max: 60, price: 12 },
      { short_side_max: 2160, fps_max: 60, price: 24 },
    ],
  },
}]

describe('AutoEnhancementPicker', () => {
  it.each(['light', 'dark'] as const)('allows choosing 1080p / 2K / 4K or deselecting back to null in %s theme', async theme => {
    setLocale('zh')
    document.documentElement.dataset.appTheme = theme
    const wrapper = mount(AutoEnhancementPicker, {
      props: { modelValue: null, models, sourceResolution: '720p', duration: 6 },
    })
    try {
      const radios = wrapper.findAll('[role="radio"]')
      expect(radios.map(r => r.text())).toEqual(['不选', '1080p', '2K', '4K'])
      expect(radios[0]!.attributes('aria-checked')).toBe('true')

      // Select 1080p
      await wrapper.get('[data-enhance-tier="1080p"]').trigger('click')
      expect(wrapper.emitted('update:modelValue')?.[0]).toEqual([{ model_config_id: 8, resolution: '1080p' }])

      await wrapper.setProps({ modelValue: { model_config_id: 8, resolution: '1080p' } })
      expect(wrapper.text()).toContain('预计 ¥0.5000–¥2.00')

      // Switch directly to 2K
      await wrapper.get('[data-enhance-tier="2k"]').trigger('click')
      expect(wrapper.emitted('update:modelValue')?.[1]).toEqual([{ model_config_id: 8, resolution: '2k' }])

      // Clicking the active tier again deselects to null ("不选")
      await wrapper.setProps({ modelValue: { model_config_id: 8, resolution: '2k' } })
      await wrapper.get('[data-enhance-tier="2k"]').trigger('click')
      expect(wrapper.emitted('update:modelValue')?.[2]).toEqual([null])
    } finally {
      wrapper.unmount()
      delete document.documentElement.dataset.appTheme
    }
  })

  it('disables tiers equal to or lower than sourceResolution and when no models are configured', () => {
    const emptyWrapper = mount(AutoEnhancementPicker, {
      props: { modelValue: null, models: [], sourceResolution: '480p' },
    })
    expect(emptyWrapper.get('[data-enhance-tier="1080p"]').attributes('disabled')).toBeDefined()
    expect(emptyWrapper.get('[data-enhance-tier="2k"]').attributes('disabled')).toBeDefined()
    expect(emptyWrapper.get('[data-enhance-tier="4k"]').attributes('disabled')).toBeDefined()
    emptyWrapper.unmount()

    const wrapper1080 = mount(AutoEnhancementPicker, {
      props: { modelValue: null, models, sourceResolution: '1080p' },
    })
    expect(wrapper1080.get('[data-enhance-tier="1080p"]').attributes('disabled')).toBeDefined()
    expect(wrapper1080.get('[data-enhance-tier="2k"]').attributes('disabled')).toBeUndefined()
    expect(wrapper1080.get('[data-enhance-tier="4k"]').attributes('disabled')).toBeUndefined()
    wrapper1080.unmount()
  })
})
