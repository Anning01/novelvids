import { mount, flushPromises } from '@vue/test-utils'
import { beforeEach, expect, it, vi } from 'vitest'
import ClipReferencePrompt from './ClipReferencePrompt.vue'
import { nameClipReference, normalizeSequentialReferenceMedia, displayClipPrompt } from './clipReferences'
import type { VideoReferenceMedia } from '@/types'

const references: VideoReferenceMedia[] = [
  { type: 'image', url: '/media/a.png', name: '微信图片_20261211220024_78_11.jpg', mention_name: '图片1' },
  { type: 'image', url: '/media/b.png', name: 'IMG_9981.png', mention_name: '图片2' },
]
beforeEach(() => {
  Object.defineProperty(Range.prototype, 'getBoundingClientRect', {
    configurable: true,
    value: () => ({ top: 20, left: 20, right: 20, bottom: 40, width: 0, height: 20, x: 20, y: 20, toJSON: () => ({}) }),
  })
})
function render(modelValue = '', items: VideoReferenceMedia[] = references) {
  return mount(ClipReferencePrompt, { attachTo: document.body, props: { modelValue, references: items } })
}

it.each(['light', 'dark'])('uses the supplied placeholder and sequential labels without raw filenames (%s)', async (theme) => {
  document.documentElement.dataset.appTheme = theme
  const wrapper = render()
  const input = wrapper.get('[role="textbox"]')
  expect(input.attributes('data-placeholder')).toContain('描述画面、动作与氛围')
  expect(wrapper.text()).toContain('图片1')
  expect(wrapper.text()).toContain('图片2')
  expect(wrapper.text()).not.toContain('微信图片')
  await wrapper.setProps({ placeholder: '描述运动、循环和时长，输入 @ 引用素材…' })
  expect(input.attributes('data-placeholder')).toContain('描述运动、循环和时长')
  expect(wrapper.emitted('update:modelValue')).toBeUndefined()
  await wrapper.setProps({ placeholder: undefined })
  expect(input.attributes('data-placeholder')).toContain('描述画面、动作与氛围')
  wrapper.unmount()
  delete document.documentElement.dataset.appTheme
})

it('uses the canvas mention picker, supports keyboard selection and inserts a named token', async () => {
  const wrapper = render()
  await flushPromises()
  const input = wrapper.get('[role="textbox"]').element as HTMLDivElement
  input.focus(); input.textContent = '使用 @'
  const range = document.createRange(); range.selectNodeContents(input); range.collapse(false)
  window.getSelection()?.removeAllRanges(); window.getSelection()?.addRange(range)
  input.dispatchEvent(new InputEvent('input', { bubbles: true, inputType: 'insertText', data: '@' }))
  await wrapper.setProps({ modelValue: '使用 @' })
  await flushPromises()
  expect(wrapper.get('[role="listbox"]').text()).toContain('图片1')
  expect(wrapper.findAll('[role="option"]')).toHaveLength(2)
  await wrapper.get('[role="textbox"]').trigger('keydown', { key: 'ArrowDown' })
  await wrapper.get('[role="textbox"]').trigger('keydown', { key: 'Enter' })
  expect(wrapper.emitted('update:modelValue')?.at(-1)).toEqual(['使用 @{图片2} '])
  wrapper.unmount()
})

it('keeps references beside the only upload control below the editor', async () => {
  const wrapper = mount(ClipReferencePrompt, {
    props: { modelValue: '', references },
    slots: { upload: '<button class="upload-reference">添加参考</button>' },
  })
  const tools = wrapper.get('.prompt-tools')
  expect(wrapper.get('[role="textbox"]').element.compareDocumentPosition(tools.element) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  expect(tools.get('.clip-reference-strip + .upload-reference').text()).toBe('添加参考')
  expect(wrapper.find('.clip-reference-more').exists()).toBe(false)
  await tools.get('[aria-label="移除参考素材 图片2"]').trigger('click')
  expect(wrapper.emitted('remove')).toEqual([[1]])
  await wrapper.setProps({ references: [] })
  expect(tools.find('.clip-reference-strip').exists()).toBe(false)
  expect(tools.get('.upload-reference').text()).toBe('添加参考')
  wrapper.unmount()
})

it('inserts an uploaded image or audio by clicking its sequential chip', async () => {
  const withAudio: VideoReferenceMedia[] = [
    ...references,
    { type: 'audio', url: '/media/bgm.mp3', name: '录音.mp3', mention_name: '音频1', duration: 5 },
  ]
  const wrapper = render('镜头中的人物', withAudio)
  await flushPromises()
  await wrapper.get('[aria-label="引用 图片1"]').trigger('click')
  expect(wrapper.emitted('update:modelValue')?.at(-1)?.[0]).toContain('@{图片1}')
  await wrapper.get('[aria-label="引用 音频1"]').trigger('click')
  expect(wrapper.emitted('update:modelValue')?.at(-1)?.[0]).toContain('@{音频1}')
  expect(wrapper.findAll('.clip-reference-insert img')).toHaveLength(2)
  expect(wrapper.findAll('.clip-reference-insert .reference-audio-thumb')).toHaveLength(1)
  wrapper.unmount()
})

it('reveals newly appended references without jumping to the end on removal', async () => {
  const wrapper = render('', references.slice(0, 1))
  const strip = wrapper.get('.clip-reference-strip').element
  Object.defineProperty(strip, 'scrollWidth', { configurable: true, value: 420 })
  await wrapper.setProps({ references })
  expect(strip.scrollLeft).toBe(420)
  strip.scrollLeft = 0
  await wrapper.setProps({ references: references.slice(0, 1) })
  expect(strip.scrollLeft).toBe(0)
  wrapper.unmount()
})

it('scrolls a keyboard-focused remove button fully into view', () => {
  const wrapper = render()
  const remove = wrapper.get<HTMLButtonElement>('[aria-label="移除参考素材 图片2"]').element
  const scroll = vi.fn()
  Object.defineProperty(remove, 'scrollIntoView', { value: scroll })
  document.body.dispatchEvent(new KeyboardEvent('keydown', { key: 'Tab', bubbles: true }))
  remove.focus()
  expect(scroll).toHaveBeenCalledWith({ block: 'nearest', inline: 'nearest' })
  wrapper.unmount()
})

it('removing the first image clears its mention and re-indexes remaining 图片2 to 图片1', async () => {
  const wrapper = render('用 @{图片1} 的构图和 @{图片2} 的光线。')
  await wrapper.setProps({ references: [references[1]!] })
  await flushPromises()
  const value = wrapper.emitted('update:modelValue')?.at(-1)?.[0] as string
  expect(value).not.toContain('@{图片2}')
  expect(value).toBe('用 的构图和 @{图片1} 的光线。')
  wrapper.unmount()
})

it('always names uploaded images, videos, and audios sequentially by order instead of raw filenames', () => {
  const first = nameClipReference({ type: 'image', url: '/a', name: '微信图片_20261211220024_78_11.jpg' }, [])
  expect(first).toMatchObject({ name: '图片1', mention_name: '图片1' })
  const second = nameClipReference({ type: 'image', url: '/b', name: '女主.png' }, [first])
  expect(second).toMatchObject({ name: '图片2', mention_name: '图片2' })
  const video = nameClipReference({ type: 'video', url: '/v1.mp4', name: '动作参考_片段.mp4' }, [first, second])
  expect(video).toMatchObject({ name: '视频1', mention_name: '视频1' })
  const audio = nameClipReference({ type: 'audio', url: '/a1.mp3', name: '录音_003.mp3', duration: 5 }, [first, second, video])
  expect(audio).toMatchObject({ name: '音频1', mention_name: '音频1' })
  const afterRemoveFirst = normalizeSequentialReferenceMedia([second, video, audio])
  expect(afterRemoveFirst.map(item => item.mention_name)).toEqual(['图片1', '视频1', '音频1'])
})

it('reports long descriptions without silently truncating them', async () => {
  const wrapper = render('字'.repeat(4001))
  expect(wrapper.get('[role="alert"]').text()).toContain('4000')
  expect(wrapper.emitted('update:modelValue')).toBeUndefined()
  wrapper.unmount()
})

it('submits the keyboard shortcut only after IME composition completes', async () => {
  const wrapper = render('保留输入')
  await wrapper.get('[role="textbox"]').trigger('keydown', { key: 'Enter', ctrlKey: true, isComposing: true })
  expect(wrapper.emitted('submit')).toBeUndefined()
  await wrapper.get('[role="textbox"]').trigger('keydown', { key: 'Enter', ctrlKey: true, isComposing: false })
  expect(wrapper.emitted('submit')).toHaveLength(1)
  wrapper.unmount()
})

it('displays saved protocol references as readable sequential names without changing prose', () => {
  const mixed: VideoReferenceMedia[] = [
    ...references,
    { type: 'audio', url: '/media/bgm.mp3', name: '音频1', mention_name: '音频1', duration: 5 },
  ]
  expect(displayClipPrompt('保持 @{参考图片:%2Fmedia%2Fa.png} 的构图并配合 @{参考音频:%2Fmedia%2Fbgm.mp3}。', mixed)).toBe('保持 @{图片1} 的构图并配合 @{音频1}。')
})
