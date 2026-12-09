import { afterEach, describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import VideoErasureEditor from './VideoErasureEditor.vue'
import {
  boxFromPoints,
  buildErasureParams,
  describeErasureParamsSummary,
  isRegionActiveAtTime,
  resizeBoxByHandle,
} from './erasureRegions'
import { tr } from '@/i18n'
import type { ErasureParams } from '@/types'

describe('erasureRegions helpers', () => {
  it('computes clamped normalized boxes from drag points and handles resize edges', () => {
    const drawn = boxFromPoints(0.8, 0.9, 0.2, 0.3)
    expect(drawn).toEqual({ x: 0.2, y: 0.3, width: 0.6, height: 0.6 })

    const resized = resizeBoxByHandle(drawn, 'se', 0.5, 0.5)
    expect(resized.x).toBe(0.2)
    expect(resized.y).toBe(0.3)
    expect(resized.x + resized.width).toBeLessThanOrEqual(1)
    expect(resized.y + resized.height).toBeLessThanOrEqual(1)

    const moved = resizeBoxByHandle(drawn, 'move', -0.5, -0.5)
    expect(moved).toEqual({ x: 0, y: 0, width: 0.6, height: 0.6 })
  })

  it('omits regions in auto mode while preserving force_regions and protect_regions', () => {
    const built = buildErasureParams('auto', [
      { id: '1', role: 'regions', x: 0.1, y: 0.7, width: 0.8, height: 0.2 },
      { id: '2', role: 'force_regions', x: 0.8, y: 0.05, width: 0.15, height: 0.08 },
      { id: '3', role: 'protect_regions', x: 0.3, y: 0.2, width: 0.4, height: 0.5, start_ms: 1000, end_ms: 5000 },
    ])
    expect(built).toEqual({
      mode: 'auto',
      force_regions: [{ unit: 'ratio', x: 0.8, y: 0.05, width: 0.15, height: 0.08 }],
      protect_regions: [{ unit: 'ratio', x: 0.3, y: 0.2, width: 0.4, height: 0.5, start_ms: 1000, end_ms: 5000 }],
    })
    expect(isRegionActiveAtTime({ start_ms: 1000, end_ms: 5000 }, 2500)).toBe(true)
    expect(isRegionActiveAtTime({ start_ms: 1000, end_ms: 5000 }, 5000)).toBe(false)
    expect(describeErasureParamsSummary(built, tr)).toContain('全画面自动识别')
    expect(describeErasureParamsSummary(built, tr)).toContain('强力去除 1 处')
    expect(describeErasureParamsSummary(built, tr)).toContain('保护 1 处')
  })
})

describe('VideoErasureEditor', () => {
  afterEach(() => {
    delete document.documentElement.dataset.appTheme
  })

  it.each(['dark', 'light'] as const)('draws, resizes, protects, and sets time bounds (%s)', async theme => {
    document.documentElement.dataset.appTheme = theme
    let currentParams: ErasureParams = { mode: 'auto' }

    const wrapper = mount(VideoErasureEditor, {
      props: {
        kind: 'remove_subtitles',
        videoUrl: '/media/demo.mp4',
        width: 1080,
        height: 1920,
        durationSeconds: 20,
        modelValue: currentParams,
        'onUpdate:modelValue': (val: ErasureParams) => {
          currentParams = val
          void wrapper.setProps({ modelValue: val })
        },
      },
    })

    const overlay = wrapper.get('[data-erasure-canvas]').element as HTMLElement
    overlay.getBoundingClientRect = () => ({
      left: 0,
      top: 0,
      width: 100,
      height: 200,
      right: 100,
      bottom: 200,
      x: 0,
      y: 0,
      toJSON: () => ({}),
    })

    // 1. Apply protect brush and draw a box via pointer drag
    await wrapper.get('[data-erasure-brush="protect_regions"]').trigger('click')
    overlay.dispatchEvent(new PointerEvent('pointerdown', { button: 0, clientX: 20, clientY: 40, bubbles: true }))
    window.dispatchEvent(new PointerEvent('pointermove', { clientX: 60, clientY: 100 }))
    window.dispatchEvent(new PointerEvent('pointerup'))
    await wrapper.vm.$nextTick()

    expect(currentParams.mode).toBe('auto')
    expect(currentParams.protect_regions).toEqual([
      { unit: 'ratio', x: 0.2, y: 0.2, width: 0.4, height: 0.3 },
    ])

    // 2. Switch to regions mode and apply preset + resize handle
    await wrapper.get('[data-erasure-mode="regions"]').trigger('click')
    await wrapper.get('[data-preset="bottom-subtitle"]').trigger('click')
    expect(currentParams.mode).toBe('regions')
    expect(currentParams.regions?.length).toBe(1)

    const regionBox = wrapper.get('[data-region-role="regions"]')
    const seHandle = regionBox.get('[data-handle="se"]').element
    seHandle.dispatchEvent(new PointerEvent('pointerdown', { button: 0, clientX: 95, clientY: 188, bubbles: true }))
    window.dispatchEvent(new PointerEvent('pointermove', { clientX: 85, clientY: 180 }))
    window.dispatchEvent(new PointerEvent('pointerup'))
    await wrapper.vm.$nextTick()

    expect(currentParams.regions?.[0]?.width).toBeCloseTo(0.8, 3)

    // 3. Set active time window on selected box
    const scrubber = wrapper.get('input[type="range"]')
    await scrubber.setValue('4000')
    await wrapper.findAll('.time-pin-actions button')[0]!.trigger('click')
    await scrubber.setValue('12000')
    await wrapper.findAll('.time-pin-actions button')[1]!.trigger('click')
    expect(currentParams.regions?.[0]?.start_ms).toBe(4000)
    expect(currentParams.regions?.[0]?.end_ms).toBe(12000)

    wrapper.unmount()
  })
})
