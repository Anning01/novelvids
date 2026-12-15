import { mount } from '@vue/test-utils'
import { expect, it } from 'vitest'
import StoryboardGenerationOptions from './StoryboardGenerationOptions.vue'

it.each(['light', 'dark'])('keeps blocking maps optional and independent from sheets in %s', async theme => {
  document.documentElement.dataset.appTheme = theme
  const wrapper = mount(StoryboardGenerationOptions, { props: { modelValue: '', enabled: false, disabled: false },
    global: { stubs: { ImageModelSelect: true } } })
  const switches = wrapper.findAll('[role="switch"]')
  expect(wrapper.findAll('input[type="checkbox"]')).toHaveLength(0)
  expect(switches[0]!.attributes('aria-checked')).toBe('false')
  await switches[0]!.trigger('click')
  expect(wrapper.emitted('update:blockingMaps')).toEqual([[true]])
  expect(wrapper.emitted('toggle')).toBeUndefined()
  await wrapper.setProps({ disabled: true })
  expect(switches.every(sw => sw.attributes('disabled') !== undefined)).toBe(true)
  wrapper.unmount()
  delete document.documentElement.dataset.appTheme
})
