import { afterEach, describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import { nextTick } from 'vue'
import InstantHelpTip from './InstantHelpTip.vue'

const wrappers: ReturnType<typeof mount>[] = []

afterEach(() => {
  wrappers.splice(0).forEach(w => w.unmount())
  document.body.innerHTML = ''
})

describe('InstantHelpTip', () => {
  it('displays floating tooltip immediately on pointerenter/focus without native title delay', async () => {
    const wrapper = mount(InstantHelpTip, {
      props: { content: '调用 SeedAudio-1.5 模型增强视频音频' },
      attachTo: document.body,
    })
    wrappers.push(wrapper)

    const trigger = wrapper.get('.instant-help-tip')
    expect(trigger.attributes('title')).toBeUndefined()
    expect(document.body.querySelector('[role="tooltip"]')).toBeNull()

    await trigger.trigger('pointerenter')
    await nextTick()
    const tip = document.body.querySelector('[role="tooltip"]')
    expect(tip).not.toBeNull()
    expect(tip?.textContent?.trim()).toBe('调用 SeedAudio-1.5 模型增强视频音频')

    await trigger.trigger('pointerleave')
    await nextTick()
    expect(document.body.querySelector('[role="tooltip"]')).toBeNull()

    await trigger.trigger('focus')
    await nextTick()
    expect(document.body.querySelector('[role="tooltip"]')?.textContent?.trim()).toBe('调用 SeedAudio-1.5 模型增强视频音频')

    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
    await nextTick()
    expect(document.body.querySelector('[role="tooltip"]')).toBeNull()
  })
})
