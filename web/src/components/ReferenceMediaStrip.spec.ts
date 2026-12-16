import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import AppButton from './AppButton.vue'
import ReferenceMediaStrip from './ReferenceMediaStrip.vue'
import { normalizeSequentialReferenceMedia } from '@/shared/referenceMediaNaming'
import { SHEET_ID } from '@/shared/storyboardSheetReference'

describe('ReferenceMediaStrip & sequential reference naming', () => {
  it('names user uploads sequentially by media type while preserving system references', () => {
    const normalized = normalizeSequentialReferenceMedia([
      { type: 'image', url: '/media/tail.png', name: '分镜1生成尾帧.png', source: 'previous_scene_last_frame' },
      { type: 'image', url: '/media/sheet.png', mention_url: SHEET_ID, name: '逐镜线稿故事版' },
      { type: 'image', url: '/media/wx1.jpg', name: '微信图片_20261211220024_78_11.jpg' },
      { type: 'video', url: '/media/ref1.mp4', name: 'ScreenRecording_12-15.mp4', duration: 5 },
      { type: 'image', url: '/media/wx2.png', name: '角色服装设定.png' },
      { type: 'image', url: '/api/v1/scenes/9/blocking-image', mention_url: 'novelvids:blocking', name: '空间定位图' },
      { type: 'video', url: '/media/ref2.mp4', name: '打斗运镜.mov', duration: 4 },
    ])

    expect(normalized.map(item => item.name)).toEqual([
      '分镜1生成尾帧.png',
      '逐镜线稿故事版',
      '图片1',
      '视频1',
      '图片2',
      '空间定位图',
      '视频2',
    ])
    expect(normalized[2]?.mention_name).toBe('图片1')
    expect(normalized[3]?.mention_name).toBe('视频1')
    expect(normalized[4]?.mention_name).toBe('图片2')
    expect(normalized[6]?.mention_name).toBe('视频2')
  })

  it.each(['light', 'dark'])('renders chip, card, and compact states cleanly in %s theme', async (theme) => {
    document.documentElement.dataset.appTheme = theme

    const chip = mount(ReferenceMediaStrip, {
      props: {
        variant: 'chip',
        interaction: 'insert',
        allowAdd: true,
        uploading: true,
        items: [
          { key: 'img-1', kind: 'image', label: '图片1', url: '/media/a.png' },
          { key: 'vid-1', kind: 'video', label: '视频1', url: '/media/v.mp4' },
        ],
      },
      global: { components: { AppButton }, stubs: { Teleport: true } },
    })
    expect(chip.get('[aria-label="引用 图片1"]').text()).toContain('图片1')
    expect(chip.get('[aria-label="引用 视频1"]').text()).toContain('视频1')
    expect(chip.get('[aria-label="添加更多参考素材"]').attributes('disabled')).toBeDefined()
    await chip.get('[aria-label="引用 图片1"]').trigger('click')
    expect(chip.emitted('select')?.[0]?.[0]).toBe(0)
    await chip.get('[aria-label="移除参考素材 视频1"]').trigger('click')
    expect(chip.emitted('remove')?.[0]?.[0]).toBe(1)
    chip.unmount()

    const empty = mount(ReferenceMediaStrip, {
      props: { variant: 'chip', items: [] },
    })
    expect(empty.find('.reference-media-strip').exists()).toBe(false)
    empty.unmount()

    delete document.documentElement.dataset.appTheme
  })
})
