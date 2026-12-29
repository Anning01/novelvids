import { mount } from '@vue/test-utils'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, ref } from 'vue'
import { syncStoryboardSegmentTimeRanges } from '@/shared/directorPromptTokens'
import AppButton from './AppButton.vue'
import ScenePromptEditor, { type ScenePromptMentionOption } from './ScenePromptEditor.vue'

const options: ScenePromptMentionOption[] = [
  {
    id: 'scene-1',
    kind: 'scene',
    label: '断罪山脉',
    syntax: '@{断罪山脉}',
    group: '分镜场景',
    previewUrl: '/media/mountain.png',
    thumbnailUrl: '/media/mountain.png',
  },
  {
    id: 'person-2',
    kind: 'person',
    label: '艾伦',
    syntax: '@{艾伦}',
    group: '出镜角色',
    previewUrl: '/media/allen.png',
    aliases: ['主角'],
  },
  {
    id: 'duration-3',
    kind: 'duration',
    label: '请设置时长',
    syntax: '@{镜头时长}',
    group: '镜头参数',
  },
  {
    id: 'audio-4',
    kind: 'audio',
    label: '音频1 · 儒雅沧原',
    syntax: '@音频1',
    group: '角色音色参考',
    audioUrl: '/media/voice.mp3',
  },
]

afterEach(() => {
  document.body.innerHTML = ''
  window.getSelection()?.removeAllRanges()
  vi.unstubAllGlobals()
})

describe('ScenePromptEditor', () => {
  it('renders the prompt textbox inside the embedded editor', () => {
    const wrapper = mount(ScenePromptEditor, {
      props: { modelValue: '很长的提示词', options, embedded: true },
      global: { components: { AppButton }, stubs: { Teleport: true } },
    })

    expect(wrapper.classes()).toContain('is-embedded')
    expect(wrapper.find('.scene-prompt-editor__input').exists()).toBe(true)
  })

  it('renders persisted mention syntax as an interactive inline token', async () => {
    const wrapper = mount(ScenePromptEditor, {
      props: { modelValue: '镜头进入 @{断罪山脉}', options },
      global: { components: { AppButton }, stubs: { Teleport: true } },
    })

    const mention = wrapper.find('[data-mention-id="scene-1"]')
    expect(mention.exists()).toBe(true)
    expect(mention.text()).toBe('断罪山脉')
    await mention.trigger('click')
    expect(wrapper.find('.image-lightbox').exists()).toBe(true)
  })

  it('falls back to the original asset image when a mention thumbnail is missing', async () => {
    const resilientOption = { ...options[0]!, thumbnailUrl: '/media/derivatives/missing.webp', fallbackUrl: '/media/mountain-original.png' }
    const wrapper = mount(ScenePromptEditor, {
      props: { modelValue: '@{断罪山脉}', options: [resilientOption] },
      global: { components: { AppButton }, stubs: { Teleport: true } },
    })

    const image = wrapper.get('[data-mention-id="scene-1"] img')
    await image.trigger('error')
    expect(image.attributes('src')).toBe('/media/mountain-original.png')
    await image.trigger('error')
    expect((image.element as HTMLImageElement).hidden).toBe(true)
  })

  it('previews referenced images and videos on hover in focus mode only', async () => {
    const videoOption: ScenePromptMentionOption = {
      id: 'video-5',
      kind: 'video',
      label: '走廊参考视频',
      syntax: '@{视频#走廊参考视频}',
      group: '参考视频',
      previewUrl: '/media/hallway.mp4',
      thumbnailUrl: '/media/hallway.mp4',
    }
    const wrapper = mount(ScenePromptEditor, {
      props: {
        modelValue: '@{断罪山脉} 转场至 @{视频#走廊参考视频}',
        options: [...options, videoOption],
        focusMode: true,
      },
      global: { components: { AppButton }, stubs: { Teleport: true } },
    })

    await wrapper.get('[data-mention-id="scene-1"]').trigger('pointerover')
    expect(wrapper.get('.scene-prompt-hover-preview img').attributes('src')).toBe('/media/mountain.png')
    expect(wrapper.get('.scene-prompt-hover-preview').attributes('role')).toBe('tooltip')
    expect(wrapper.find('.scene-prompt-hover-preview footer').exists()).toBe(false)
    expect(wrapper.get('.scene-prompt-hover-preview').text()).toBe('')

    await wrapper.get('[data-mention-id="scene-1"]').trigger('pointerout')
    expect(wrapper.find('.scene-prompt-hover-preview').exists()).toBe(false)

    await wrapper.get('[data-mention-id="video-5"]').trigger('pointerover')
    const video = wrapper.get('.scene-prompt-hover-preview video')
    expect(video.attributes('src')).toBe('/media/hallway.mp4')
    expect(video.attributes('autoplay')).toBeDefined()
    expect(video.attributes('loop')).toBeDefined()
    expect((video.element as HTMLVideoElement).muted).toBe(true)
  })

  it('centers hover previews above or below the referenced token instead of beside it', async () => {
    vi.stubGlobal('innerWidth', 1000)
    vi.stubGlobal('innerHeight', 800)
    const wrapper = mount(ScenePromptEditor, {
      props: { modelValue: '@{断罪山脉}', options, focusMode: true },
      global: { components: { AppButton }, stubs: { Teleport: true } },
    })
    const mention = wrapper.get<HTMLElement>('[data-mention-id="scene-1"]')
    const rect = vi.spyOn(mention.element, 'getBoundingClientRect').mockReturnValue({
      left: 450,
      right: 550,
      top: 500,
      bottom: 520,
      width: 100,
      height: 20,
      x: 450,
      y: 500,
      toJSON: () => ({}),
    })

    await mention.trigger('pointerover')

    expect(wrapper.get('.scene-prompt-hover-preview').attributes('style')).toContain('left: 290px')
    expect(wrapper.get('.scene-prompt-hover-preview').attributes('style')).toContain('top: 251.75px')

    await mention.trigger('pointerout')
    rect.mockReturnValue({
      left: 450,
      right: 550,
      top: 40,
      bottom: 60,
      width: 100,
      height: 20,
      x: 450,
      y: 40,
      toJSON: () => ({}),
    })
    await mention.trigger('pointerover')
    expect(wrapper.get('.scene-prompt-hover-preview').attributes('style')).toContain('left: 290px')
    expect(wrapper.get('.scene-prompt-hover-preview').attributes('style')).toContain('top: 72px')
  })

  it('does not show hover previews outside focus mode', async () => {
    const wrapper = mount(ScenePromptEditor, {
      props: { modelValue: '@{断罪山脉}', options },
      global: { components: { AppButton }, stubs: { Teleport: true } },
    })

    await wrapper.get('[data-mention-id="scene-1"]').trigger('pointerover')
    expect(wrapper.find('.scene-prompt-hover-preview').exists()).toBe(false)
  })

  it('将音频引用渲染为可点击播放的音色标签', async () => {
    const play = vi.fn().mockResolvedValue(undefined)
    const pause = vi.fn()
    vi.stubGlobal('Audio', class {
      onended: (() => void) | null = null
      onerror: (() => void) | null = null
      play = play
      pause = pause
      constructor(public src: string) {}
    })
    const wrapper = mount(ScenePromptEditor, {
      props: { modelValue: '角色音色参考：\n@音频1 对应角色 @{艾伦}', options },
      global: { components: { AppButton }, stubs: { Teleport: true } },
    })

    const mention = wrapper.get('[data-mention-kind="audio"]')
    expect(mention.text()).toContain('音频1 · 儒雅沧原')
    expect(mention.find('svg').exists()).toBe(true)
    expect(mention.attributes('role')).toBe('button')
    const pointerdown = new MouseEvent('pointerdown', { bubbles: true, cancelable: true })
    mention.element.dispatchEvent(pointerdown)
    expect(pointerdown.defaultPrevented).toBe(true)
    await mention.trigger('click')
    expect(play).toHaveBeenCalledOnce()
    expect(mention.classes()).toContain('is-playing')
    await mention.trigger('click')
    expect(pause).toHaveBeenCalled()
    expect(mention.classes()).not.toContain('is-playing')
  })

  it('renders a legacy mention followed immediately by Chinese text and normalizes it on edit', async () => {
    const wrapper = mount(ScenePromptEditor, {
      props: { modelValue: '走出单元楼。@艾伦沿着步道走', options },
      global: { components: { AppButton }, stubs: { Teleport: true } },
    })

    const mention = wrapper.get('[data-mention-id="person-2"]')
    expect(mention.text()).toBe('艾伦')
    const editor = wrapper.get<HTMLElement>('.scene-prompt-editor__input')
    editor.element.append(document.createTextNode('。'))
    await editor.trigger('input')

    expect(wrapper.emitted('update:modelValue')?.at(-1)).toEqual(['走出单元楼。@{艾伦}沿着步道走。'])
  })

  it('renders a legacy asset alias as its canonical mention token', () => {
    const wrapper = mount(ScenePromptEditor, {
      props: { modelValue: '@主角沿着步道走', options },
      global: { components: { AppButton }, stubs: { Teleport: true } },
    })

    const mention = wrapper.get('[data-mention-id="person-2"]')
    expect(mention.text()).toBe('艾伦')
    expect(mention.attributes('data-syntax')).toBe('@{艾伦}')
  })

  it('opens the mention picker when the user types at and inserts a selected reference', async () => {
    const wrapper = mount(ScenePromptEditor, {
      props: { modelValue: '镜头进入 ', options },
      attachTo: document.body,
      global: { components: { AppButton }, stubs: { Teleport: true } },
    })

    const editor = wrapper.find<HTMLElement>('.scene-prompt-editor__input')
    editor.element.replaceChildren(document.createTextNode('镜头进入 @'))
    const textNode = editor.element.firstChild!
    const range = document.createRange()
    range.setStart(textNode, textNode.textContent?.length || 0)
    range.collapse(true)
    window.getSelection()?.removeAllRanges()
    window.getSelection()?.addRange(range)
    await editor.trigger('input')
    expect(wrapper.find('[role="listbox"]').exists()).toBe(true)
    expect(wrapper.find('.scene-prompt-mentions__actions').text()).toContain('添加镜头时长')
    await wrapper.find('[role="option"]').trigger('pointerdown')
    expect(wrapper.emitted('update:modelValue')?.at(-1)).toEqual(['镜头进入 @{断罪山脉} '])
  })

  it('does not render an instructional hint row above the prompt', () => {
    const wrapper = mount(ScenePromptEditor, {
      props: { modelValue: '', options },
      global: { components: { AppButton }, stubs: { Teleport: true } },
    })

    expect(wrapper.find('.scene-prompt-editor__hint').exists()).toBe(false)
  })

  it('opens the duration input immediately after selecting the duration action', async () => {
    const wrapper = mount(ScenePromptEditor, {
      props: { modelValue: '镜头进入 ', options },
      attachTo: document.body,
      global: { components: { AppButton }, stubs: { Teleport: true } },
    })

    const editor = wrapper.find<HTMLElement>('.scene-prompt-editor__input')
    editor.element.replaceChildren(document.createTextNode('镜头进入 @'))
    const textNode = editor.element.firstChild!
    const range = document.createRange()
    range.setStart(textNode, textNode.textContent?.length || 0)
    range.collapse(true)
    window.getSelection()?.removeAllRanges()
    window.getSelection()?.addRange(range)
    await editor.trigger('input')
    await wrapper.find('.scene-prompt-mentions__actions button').trigger('pointerdown')

    expect(wrapper.find('[data-mention-kind="duration"] svg').exists()).toBe(true)
    expect(wrapper.find('.scene-duration-editor').exists()).toBe(true)
    expect(document.activeElement).toBe(wrapper.find('.scene-duration-editor input').element)
  })

  it('emits plain prompt text while preserving mention syntax', async () => {
    const wrapper = mount(ScenePromptEditor, {
      props: { modelValue: '@{艾伦} 出场', options },
      global: { components: { AppButton }, stubs: { Teleport: true } },
    })
    const editor = wrapper.find<HTMLElement>('.scene-prompt-editor__input')
    editor.element.append(document.createTextNode('。'))
    await editor.trigger('input')
    expect(wrapper.emitted('update:modelValue')?.at(-1)).toEqual(['@{艾伦} 出场。'])
  })

  it('allows fractional internal cuts but only whole seconds for the shot total', async () => {
    const wrapper = mount(ScenePromptEditor, {
      props: { modelValue: '【镜头1 · @{镜头时长:0.75s}】\n时间范围：0s-0.75s\n总时长：@{镜头时长:13s}', options },
      attachTo: document.body,
      global: { components: { AppButton }, stubs: { Teleport: true } },
    })
    const tokens = wrapper.findAll('[data-mention-kind="duration"]')
    await tokens[1]!.trigger('click')
    await wrapper.get('.scene-duration-editor input').setValue('12.5')
    await wrapper.get('.scene-duration-editor').trigger('submit')
    expect(wrapper.emitted('update:modelValue')).toBeUndefined()
    await wrapper.get('.scene-duration-editor input').setValue('12')
    await wrapper.get('.scene-duration-editor').trigger('submit')
    expect(wrapper.emitted('update:modelValue')?.at(-1)?.[0]).toContain('总时长：@{镜头时长:12s}')
    await tokens[0]!.trigger('click')
    await wrapper.get('.scene-duration-editor input').setValue('0.375')
    await wrapper.get('.scene-duration-editor').trigger('submit')
    expect(wrapper.emitted('update:modelValue')?.at(-1)?.[0]).toContain('@{镜头时长:0.375s}')
    wrapper.unmount()
  })

  it('opens a compact duration editor and persists the selected seconds in syntax', async () => {
    const wrapper = mount(ScenePromptEditor, {
      props: { modelValue: '镜头持续 @{镜头时长}', options },
      attachTo: document.body,
      global: { components: { AppButton }, stubs: { Teleport: true } },
    })

    const mention = wrapper.find('[data-mention-kind="duration"]')
    expect(mention.text()).toBe('请设置时长')
    expect(mention.find('svg').exists()).toBe(true)
    await mention.trigger('click')
    const input = wrapper.find<HTMLInputElement>('.scene-duration-editor input')
    expect(input.attributes('min')).toBe('1')
    expect(input.attributes('max')).toBe('30')
    await input.setValue('2.5')
    await wrapper.find('.scene-duration-editor form, .scene-duration-editor').trigger('submit')

    expect(wrapper.emitted('update:modelValue')?.at(-1)).toEqual(['镜头持续 @{镜头时长:2.5s}'])
    expect(document.activeElement).toBe(wrapper.find('.scene-prompt-editor__input').element)
    const selection = window.getSelection()
    const durationNode = wrapper.find('[data-mention-kind="duration"]').element
    expect(selection?.rangeCount).toBe(1)
    expect(selection?.getRangeAt(0).startContainer).toBe(durationNode.parentNode)
    expect(selection?.getRangeAt(0).startOffset).toBe([...durationNode.parentNode!.childNodes].indexOf(durationNode) + 1)
  })

  it('renders persisted dynamic duration syntax after reload', () => {
    const wrapper = mount(ScenePromptEditor, {
      props: { modelValue: '镜头持续 @{镜头时长:8s}', options },
      global: { components: { AppButton }, stubs: { Teleport: true } },
    })

    expect(wrapper.find('[data-mention-kind="duration"]').text()).toBe('8s')
  })
})

const videoOption: ScenePromptMentionOption = {
  id: 'uploaded-video', kind: 'video', label: '动作参考', syntax: '@{参考视频:motion.mp4}', group: '参考视频', previewUrl: '/media/motion.mp4',
}
function mountVideoPrompt() {
  return mount(ScenePromptEditor, {
    attachTo: document.body, props: { modelValue: `之前${videoOption.syntax}之后`, options: [videoOption] },
    global: { components: { AppButton }, stubs: { Teleport: true } },
  })
}
function placeCaret(node: Node, offset: number) {
  const range = document.createRange(); range.setStart(node, offset); range.collapse(true)
  const selection = window.getSelection()!; selection.removeAllRanges(); selection.addRange(range)
}

it.each(['Backspace', 'Delete'])('removes the whole video token with %s at its boundary', async key => {
  const wrapper = mountVideoPrompt()
  const editor = wrapper.get<HTMLElement>('.scene-prompt-editor__input')
  const mention = wrapper.get<HTMLElement>('[data-mention-id="uploaded-video"]')
  const index = Array.from(editor.element.childNodes).indexOf(mention.element)
  placeCaret(editor.element, key === 'Backspace' ? index + 1 : index)
  await editor.trigger('keydown', { key })
  expect(wrapper.find('[data-mention-id="uploaded-video"]').exists()).toBe(false)
  expect(wrapper.emitted('update:modelValue')?.at(-1)).toEqual(['之前之后'])
})

it('deletes the token when the caret is at the start of the following text', async () => {
  const wrapper = mountVideoPrompt()
  const editor = wrapper.get<HTMLElement>('.scene-prompt-editor__input')
  placeCaret(editor.element.lastChild!, 0)
  await editor.trigger('keydown', { key: 'Backspace' })
  expect(wrapper.emitted('update:modelValue')?.at(-1)).toEqual(['之前之后'])
})

it('supports native beforeinput deletion without swallowing ordinary text deletion', async () => {
  const wrapper = mountVideoPrompt()
  const editor = wrapper.get<HTMLElement>('.scene-prompt-editor__input')
  placeCaret(editor.element.firstChild!, 1)
  const ordinary = new InputEvent('beforeinput', { bubbles: true, cancelable: true, inputType: 'deleteContentBackward' })
  editor.element.dispatchEvent(ordinary)
  expect(ordinary.defaultPrevented).toBe(false)
  placeCaret(editor.element.lastChild!, 0)
  const deletion = new InputEvent('beforeinput', { bubbles: true, cancelable: true, inputType: 'deleteContentBackward' })
  editor.element.dispatchEvent(deletion)
  expect(deletion.defaultPrevented).toBe(true)
  expect(wrapper.emitted('update:modelValue')?.at(-1)).toEqual(['之前之后'])
})

it('removes a selection spanning text and the reference chip as a whole', async () => {
  const wrapper = mountVideoPrompt()
  const editor = wrapper.get<HTMLElement>('.scene-prompt-editor__input')
  const range = document.createRange()
  range.setStart(editor.element.firstChild!, 1); range.setEnd(editor.element.lastChild!, 1)
  window.getSelection()!.removeAllRanges(); window.getSelection()!.addRange(range)
  await editor.trigger('keydown', { key: 'Backspace' })
  expect(wrapper.emitted('update:modelValue')?.at(-1)).toEqual(['之后'])
})


it('keeps the qualified form reference when editing an imported legacy mention option', async () => {
  const wrapper = mount(ScenePromptEditor, {props: {modelValue: '@{林舟#灯塔守望者} 保持闭口。', options: [{id: 'person-1', kind: 'person', label: '林舟 · 灯塔守望者', syntax: '@{林舟}', group: '角色', aliases: ['林舟#灯塔守望者']}]}})
  expect(wrapper.get('[data-mention-id="person-1"]').text()).toBe('林舟 · 灯塔守望者')
  expect(wrapper.emitted('update:modelValue')).toBeUndefined()
  await wrapper.get('.scene-prompt-editor__input').trigger('input')
  expect(wrapper.emitted('update:modelValue')).toBeUndefined()
  expect(wrapper.get('[data-mention-id="person-1"]').attributes('data-syntax')).toBe('@{林舟#灯塔守望者}')
  wrapper.unmount()
})

it('recognizes unbraced qualified form names without leaving the suffix as plain text', async () => {
  const wrapper = mount(ScenePromptEditor, { props: {
    modelValue: '@苏玄#前世少年伸手，@苏玄#婴儿安睡。', options: [
      { id: 'young', kind: 'person', label: '苏玄 · 前世少年', syntax: '@{苏玄#前世少年}', group: '角色' },
      { id: 'baby', kind: 'person', label: '苏玄 · 婴儿', syntax: '@{苏玄#婴儿}', group: '角色' },
    ],
  } })
  expect(wrapper.findAll('[data-mention-id]').map(mention => mention.attributes('data-mention-id'))).toEqual(['young', 'baby'])
  expect(wrapper.get('.scene-prompt-editor__input').text()).not.toContain('#')
  await wrapper.get('.scene-prompt-editor__input').trigger('input')
  expect(wrapper.emitted('update:modelValue')?.[0]).toEqual(['@{苏玄#前世少年}伸手，@{苏玄#婴儿}安睡。'])
  wrapper.unmount()
})

it('recognizes a qualified character alias without turning unknown forms into the base character', () => {
  const wrapper = mount(ScenePromptEditor, { props: {
    modelValue: '@{苏前辈#前世少年}与@苏前辈#前世少年，@苏玄#未登记形态。', options: [
      { id: 'base', kind: 'person', label: '苏玄', syntax: '@{苏玄}', aliases: ['苏前辈'], group: '角色' },
      { id: 'young', kind: 'person', label: '苏玄 · 前世少年', syntax: '@{苏玄#前世少年}', aliases: ['苏前辈'], group: '角色' },
    ],
  } })
  expect(wrapper.findAll('[data-mention-id]').map(mention => mention.attributes('data-mention-id'))).toEqual(['young', 'young'])
  expect(wrapper.get('.scene-prompt-editor__input').text()).toContain('@苏玄#未登记形态')
  wrapper.unmount()
})

it('renders a numbered model reference with its name and preserves the original token while editing', async () => {
  const wrapper = mount(ScenePromptEditor, {props:{modelValue:'see <Subject 1>', options:[{
    id:'subject1', label:'Subject 1 · 家丁', kind:'image', syntax:'<Subject 1>', group:'参考图片',
    displayOnly:true, previewUrl:'/media/servant.png',
  }]}})
  const chip = wrapper.get('[data-mention-id="subject1"]')
  expect(chip.text()).toBe('Subject 1 · 家丁')
  expect(chip.get('img').attributes('src')).toBe('/media/servant.png')
  const editor = wrapper.get('[contenteditable="true"]')
  editor.element.append(document.createTextNode('!'))
  await editor.trigger('input')
  expect(wrapper.emitted('update:modelValue')?.at(-1)).toEqual(['see <Subject 1>!'])
  wrapper.unmount()
})

it('keeps Seedance tokens exact on edit and leaves an unbound longer number untouched', async () => {
  const prompt = '@图片10，将 @图片1 中的人定义为<主体1>。'
  const options: ScenePromptMentionOption[] = ['@图片1','<主体1>'].map(syntax => ({
    id: syntax, syntax, kind: 'image', label: syntax+' · 苏卫国', group:'参考图片', displayOnly:true, previewUrl:'/media/su.png',
  }))
  const wrapper = mount(ScenePromptEditor, {props:{modelValue:prompt,options}})
  expect(wrapper.findAll('[data-syntax]').map(chip => chip.attributes('data-syntax'))).toEqual(['@图片1','<主体1>'])
  const editor = wrapper.get('[contenteditable="true"]')
  editor.element.append(document.createTextNode('继续'))
  await editor.trigger('input')
  expect(wrapper.emitted('update:modelValue')?.at(-1)).toEqual([prompt+'继续'])
  wrapper.unmount()
})

it.each(['light', 'dark'])('keeps keyboard selection visible inside the mention list in %s', async theme => {
  document.documentElement.dataset.appTheme = theme
  const wrapper = mount(ScenePromptEditor, {
    props: {modelValue: '', options}, attachTo: document.body,
    global: {components: {AppButton}, stubs: {Teleport: true}},
  })
  const editor = wrapper.get<HTMLElement>('.scene-prompt-editor__input')
  editor.element.focus()
  editor.element.textContent = '@'
  const range = document.createRange()
  range.setStart(editor.element.firstChild!, 1); range.collapse(true)
  window.getSelection()!.removeAllRanges(); window.getSelection()!.addRange(range)
  await editor.trigger('input')
  const list = wrapper.get<HTMLElement>('.scene-prompt-mentions__groups').element
  Object.defineProperty(list, 'clientHeight', {value: 120})
  list.getBoundingClientRect = () => ({top: 100, bottom: 220} as DOMRect)
  const items = wrapper.findAll<HTMLElement>('[role="option"]')
  for (const [index, item] of items.entries()) {
    item.element.getBoundingClientRect = () => ({top: 100 + index * 70 - list.scrollTop,
      bottom: 150 + index * 70 - list.scrollTop} as DOMRect)
  }
  const pageScroll = window.scrollY
  await editor.trigger('keydown', {key: 'ArrowDown'})
  expect(list.scrollTop).toBe(0) // Already visible: do not move the list unnecessarily.
  for (const key of ['ArrowDown', 'ArrowDown', 'ArrowDown', 'ArrowUp', 'ArrowUp', 'ArrowUp', 'ArrowUp']) {
    await editor.trigger('keydown', {key})
    const selected = wrapper.get<HTMLElement>('[role="option"][aria-selected="true"]').element.getBoundingClientRect()
    expect(selected.top).toBeGreaterThanOrEqual(100)
    expect(selected.bottom).toBeLessThanOrEqual(220)
    expect(window.scrollY).toBe(pageScroll)
    expect(document.activeElement).toBe(editor.element)
  }
  await editor.trigger('keydown', {key: 'Escape'})
  expect(wrapper.find('[role="listbox"]').exists()).toBe(false)
  wrapper.unmount()
  delete document.documentElement.dataset.appTheme
})

it.each(['light', 'dark'])('renders Director 1.5 asset pills, sub-cut duration pills, and inline editable dialogue pills in %s', async theme => {
  document.documentElement.dataset.appTheme = theme
  const directorOptions: ScenePromptMentionOption[] = [
    { id: 'p-su', kind: 'person', label: '苏玄', syntax: '@{苏玄}', group: '角色', previewUrl: '/media/su.png', thumbnailUrl: '/media/su.png' },
    { id: 'p-ling', kind: 'person', label: '凌清寒', syntax: '@{凌清寒}', group: '角色', previewUrl: '/media/ling.png', thumbnailUrl: '/media/ling.png' },
    { id: 's-hall', kind: 'scene', label: '天衍宗宫殿内殿', syntax: '@{天衍宗宫殿内殿}', group: '场景', previewUrl: '/media/hall.png', thumbnailUrl: '/media/hall.png' },
    { id: 'i-box', kind: 'item', label: '锦绣玉盒', syntax: '@{锦绣玉盒}', group: '道具', previewUrl: '/media/box.png', thumbnailUrl: '/media/box.png' },
    { id: 'dur', kind: 'duration', label: '请设置时长', syntax: '@{镜头时长}', group: '镜头参数' },
  ]
  const directorPrompt = [
    '画风: 3D写实国风',
    '',
    '### 素材引用',
    '【人物】',
    '<苏玄>对应@{苏玄}，只采用外貌、发型和服装。',
    '<凌清寒>对应@{凌清寒}，只采用外貌、发型和服装。',
    '【场景】',
    '<天衍宗宫殿内殿>参考@{天衍宗宫殿内殿}，只采用空间布局、建筑和光线，不采用图中人物。',
    '【道具】',
    '<锦绣玉盒>对应@{锦绣玉盒}，只采用结构、材质和颜色。',
    '',
    '### 画面描写',
    '',
    '[人物站位]：@{苏玄}站在榻前，@{凌清寒}倚在榻上，@{锦绣玉盒}放在矮案上。',
    '',
    '镜号：1 | 场次：夜晚 | @{天衍宗宫殿内殿} | @{镜头时长:2.5s} | 近景 | 平视 | 固定 | （@{苏玄}手停在案边）拿起@{锦绣玉盒}。 | 备注：无',
    '台词：无对白',
    '音效：衣料摩擦声',
    '',
    '镜号：2 | 场次：夜晚 | @{天衍宗宫殿内殿} | 3s | 中景 | 平视 | 固定 | （@{凌清寒}倚在榻上）微笑开口。 | 备注：无',
    '台词：[轻快从容] @{凌清寒}: 这一枚炼气丹，算是奖励你的！',
    '音效：无',
  ].join('\n')

  const wrapper = mount(ScenePromptEditor, {
    props: { modelValue: directorPrompt, options: directorOptions },
    attachTo: document.body,
    global: { components: { AppButton }, stubs: { Teleport: true } },
  })
  try {
    // 1. 资产胶囊（素材引用 + 人物站位 + 镜号地点/动作 + 台词说话人）
    expect(wrapper.findAll('[data-mention-id="p-su"]')).toHaveLength(3)
    expect(wrapper.findAll('[data-mention-id="p-ling"]')).toHaveLength(4)
    expect(wrapper.findAll('[data-mention-id="s-hall"]')).toHaveLength(3)
    expect(wrapper.findAll('[data-mention-id="i-box"]')).toHaveLength(3)

    // 2. 时间胶囊（同时支持 @{镜头时长:2.5s} 与历史 1.5 镜号行纯秒数 3s，支持小数编辑）
    const durationTokens = wrapper.findAll('[data-mention-kind="duration"]')
    expect(durationTokens.map(node => node.text())).toEqual(['2.5s', '3s'])
    await durationTokens[0]!.trigger('click')
    await wrapper.get('.scene-duration-editor input').setValue('0.8')
    await wrapper.get('.scene-duration-editor').trigger('submit')
    expect(wrapper.emitted('update:modelValue')?.at(-1)?.[0]).toContain('@{镜头时长:0.8s}')

    await wrapper.findAll('[data-mention-kind="duration"]')[1]!.trigger('click')
    await wrapper.get('.scene-duration-editor input').setValue('3.5')
    await wrapper.get('.scene-duration-editor').trigger('submit')
    expect(wrapper.emitted('update:modelValue')?.at(-1)?.[0]).toContain('| 3.5s |')

    // 3. 台词胶囊（仅包裹实际对白，无对白保持纯文本，行内直接编辑无损回写）
    const dialoguePills = wrapper.findAll('.scene-prompt-editor__dialogue')
    expect(dialoguePills).toHaveLength(1)
    expect(dialoguePills[0]!.text()).toBe('这一枚炼气丹，算是奖励你的！')
    dialoguePills[0]!.element.textContent = '拿去好好修炼吧！'
    await wrapper.get('.scene-prompt-editor__input').trigger('input')
    expect(wrapper.emitted('update:modelValue')?.at(-1)?.[0]).toContain(
      '台词：[轻快从容] @{凌清寒}: 拿去好好修炼吧！',
    )
  } finally {
    wrapper.unmount()
    delete document.documentElement.dataset.appTheme
  }
})

it('resolves hand-typed @图片N / @{视频N} aliases on focusout without partially eating @图片10', async () => {
  const mediaOptions: ScenePromptMentionOption[] = [
    ...options,
    {
      id: 'ref-img-1',
      kind: 'image',
      label: '图片1',
      syntax: '@{参考图片:%2Fmedia%2Fone.png}',
      aliases: ['图片1'],
      group: '参考图片',
      previewUrl: '/media/one.png',
    },
    {
      id: 'ref-vid-1',
      kind: 'video',
      label: '视频1',
      syntax: '@{参考视频:%2Fmedia%2Fmotion.mp4}',
      aliases: ['视频1'],
      group: '参考视频',
      previewUrl: '/media/motion.mp4',
    },
    {
      id: 'ref-aud-2',
      kind: 'audio',
      label: '音频2',
      syntax: '@{参考音频:%2Fmedia%2Fbgm.mp3}',
      aliases: ['音频2'],
      group: '参考音频',
      audioUrl: '/media/bgm.mp3',
    },
  ]

  const wrapper = mount(ScenePromptEditor, {
    props: { modelValue: '', options: mediaOptions },
    attachTo: document.body,
    global: { components: { AppButton }, stubs: { Teleport: true } },
  })
  try {
    const input = wrapper.get('.scene-prompt-editor__input')
    input.element.textContent = '让@图片1中的人物按@{视频1}动作转身，配合@音频2鼓点，忽略@图片10与@音频20'
    await input.trigger('input')
    await input.trigger('focusout')
    expect(wrapper.emitted('update:modelValue')?.at(-1)?.[0]).toBe(
      '让@{参考图片:%2Fmedia%2Fone.png}中的人物按@{参考视频:%2Fmedia%2Fmotion.mp4}动作转身，配合@{参考音频:%2Fmedia%2Fbgm.mp3}鼓点，忽略@图片10与@音频20',
    )
    expect(wrapper.find('[data-mention-id="ref-img-1"]').exists()).toBe(true)
    expect(wrapper.find('[data-mention-id="ref-vid-1"]').exists()).toBe(true)
    expect(wrapper.find('[data-mention-id="ref-aud-2"]').exists()).toBe(true)
  } finally {
    wrapper.unmount()
  }
})

it('supports Ctrl+Z / Cmd+Z undo and redo across paste, typing, and mention pills on the same scene', async () => {
  const original = '镜头1：@{林舟}站在雨夜当铺柜台前。'
  const wrapper = mount(ScenePromptEditor, {
    props: {
      modelValue: original,
      scene: { id: 717 } as never,
      options: [{ id: 'person-1', kind: 'person', label: '林舟', syntax: '@{林舟}', group: '角色' }],
    },
    attachTo: document.body,
    global: { components: { AppButton }, stubs: { Teleport: true } },
  })
  try {
    const input = wrapper.get('.scene-prompt-editor__input')
    expect(wrapper.find('[data-mention-id="person-1"]').exists()).toBe(true)

    // 模拟全选后粘贴新内容覆盖原提示词
    const selection = window.getSelection()!
    const range = document.createRange()
    range.selectNodeContents(input.element)
    selection.removeAllRanges()
    selection.addRange(range)

    const pasted = '【生成目标】10秒老鹰俯冲开场。'
    await input.trigger('paste', {
      clipboardData: { getData: (type: string) => (type === 'text/plain' ? pasted : '') },
    })
    await wrapper.setProps({ modelValue: pasted })
    expect(wrapper.emitted('update:modelValue')?.at(-1)?.[0]).toBe(pasted)
    expect(wrapper.find('[data-mention-id="person-1"]').exists()).toBe(false)

    // 按下 Ctrl+Z 立即撤销恢复原提示词及资产引用标签
    await input.trigger('keydown', { key: 'z', ctrlKey: true })
    expect(wrapper.emitted('update:modelValue')?.at(-1)?.[0]).toBe(original)
    await wrapper.setProps({ modelValue: original })
    expect(wrapper.find('[data-mention-id="person-1"]').exists()).toBe(true)

    // 按下 Ctrl+Shift+Z 重做恢复粘贴内容
    await input.trigger('keydown', { key: 'z', ctrlKey: true, shiftKey: true })
    expect(wrapper.emitted('update:modelValue')?.at(-1)?.[0]).toBe(pasted)
    await wrapper.setProps({ modelValue: pasted })

    // Cmd+Z（macOS）同样可以撤销
    await input.trigger('keydown', { key: 'z', metaKey: true })
    expect(wrapper.emitted('update:modelValue')?.at(-1)?.[0]).toBe(original)
  } finally {
    wrapper.unmount()
  }
})

function mountCaretEditor() {
  const original = '【禁止项】\n无字幕、无水印。\n\n【人物台词】\n@{林舟}：当铺打烊了。'
  const wrapper = mount(ScenePromptEditor, {
    props: {
      modelValue: original,
      scene: { id: 720 } as never,
      options: [{ id: 'person-1', kind: 'person', label: '林舟', syntax: '@{林舟}', group: '角色' }],
    },
    attachTo: document.body,
    global: { components: { AppButton }, stubs: { Teleport: true } },
  })
  const input = wrapper.get('.scene-prompt-editor__input')
  const walker = document.createTreeWalker(input.element, NodeFilter.SHOW_TEXT)
  while (walker.nextNode()) { if ((walker.currentNode as Text).data.includes('当铺打烊')) break }
  const speech = walker.currentNode as Text
  return { wrapper, input, speech, caretOffset: speech.data.indexOf('打') }
}

it('keeps the caret in place when an external update re-renders the editor while typing', async () => {
  const { wrapper, input, speech, caretOffset } = mountCaretEditor()
  try {
    (input.element as HTMLElement).focus()
    const range = document.createRange()
    range.setStart(speech, caretOffset)
    range.collapse(true)
    const selection = window.getSelection()!
    selection.removeAllRanges()
    selection.addRange(range)

    // 父组件改写了光标之前的内容（如时间范围同步），编辑器整体重建后光标应仍停在"打烊"之前
    await wrapper.setProps({ modelValue: '【禁止项】\n无字幕、无水印。\n\n【风格定调】\n冷色调\n\n【人物台词】\n@{林舟}：当铺打烊了。' })
    expect(speech.isConnected).toBe(false)
    expect(document.activeElement).toBe(input.element)
    const anchor = window.getSelection()!.anchorNode as Text
    expect(anchor.data.endsWith('当铺打烊了。')).toBe(true)
    expect(window.getSelection()!.anchorOffset).toBe(caretOffset)
  } finally {
    wrapper.unmount()
  }
})

it('does not move focus into the editor on external updates while it is unfocused', async () => {
  const { wrapper, input } = mountCaretEditor()
  try {
    expect(document.activeElement).not.toBe(input.element)
    await wrapper.setProps({ modelValue: '【禁止项】\n无字幕、无水印。\n\n【人物台词】\n@{林舟}：当铺打烊了。' })
    expect(document.activeElement).not.toBe(input.element)
    expect(window.getSelection()?.rangeCount ?? 0).toBe(0)
  } finally {
    wrapper.unmount()
  }
})

it('keeps the caret after the edited duration pill when the parent rewrites the time range line', async () => {
  const original = '【禁止项】\n无字幕\n\n【镜头1 · @{镜头时长:5s} · 中景】\n时间范围：0s-5s\n@{林舟}站在雨夜当铺柜台前。'
  // 模拟分镜页：时长变化后由父组件同步改写「时间范围」行，导致编辑器整体重建
  const Host = defineComponent({
    components: { ScenePromptEditor },
    setup() {
      const value = ref(original)
      return { value, options, sync: (next: string) => { value.value = syncStoryboardSegmentTimeRanges(next) } }
    },
    template: '<ScenePromptEditor :model-value="value" :options="options" :scene="{ id: 721 }" @update:model-value="sync" />',
  })
  const wrapper = mount(Host, { attachTo: document.body, global: { components: { AppButton }, stubs: { Teleport: true } } })
  try {
    await wrapper.find('[data-mention-kind="duration"]').trigger('click')
    await wrapper.find('.scene-duration-editor input').setValue('7')
    await wrapper.find('.scene-duration-editor form, .scene-duration-editor').trigger('submit')

    const editor = wrapper.get('.scene-prompt-editor__input').element
    expect(wrapper.getComponent(ScenePromptEditor).props('modelValue')).toContain('时间范围：0s-7s')
    expect(document.activeElement).toBe(editor)
    const pill = wrapper.find('[data-mention-kind="duration"]').element
    const range = window.getSelection()!.getRangeAt(0)
    expect(range.startContainer).toBe(editor)
    expect(range.startOffset).toBe([...editor.childNodes].indexOf(pill) + 1)
  } finally {
    wrapper.unmount()
  }
})

function mountScrollingDurationEditor() {
  const original = '【禁止项】\n无字幕\n\n【镜头1 · @{镜头时长:5s} · 中景】\n时间范围：0s-5s\n@{林舟}站在雨夜当铺柜台前。'
  const Host = defineComponent({
    components: { ScenePromptEditor },
    setup() {
      const value = ref(original)
      return { value, options, sync: (next: string) => { value.value = syncStoryboardSegmentTimeRanges(next) } }
    },
    template: '<ScenePromptEditor :model-value="value" :options="options" :scene="{ id: 721 }" @update:model-value="sync" />',
  })
  const wrapper = mount(Host, { attachTo: document.body, global: { components: { AppButton }, stubs: { Teleport: true } } })
  const editor = wrapper.get('.scene-prompt-editor__input').element as HTMLElement
  let scrollTop = 0
  Object.defineProperty(editor, 'scrollTop', { configurable: true, get: () => scrollTop, set: (value: number) => { scrollTop = value } })
  return { wrapper, editor, setScrollTop: (value: number) => { scrollTop = value } }
}

it('keeps the editor scroll position when confirming a duration re-renders the editor', async () => {
  const { wrapper, editor, setScrollTop } = mountScrollingDurationEditor()
  try {
    setScrollTop(530)
    await wrapper.find('[data-mention-kind="duration"]').trigger('click')
    await wrapper.find('.scene-duration-editor input').setValue('7')
    await wrapper.find('.scene-duration-editor form, .scene-duration-editor').trigger('submit')

    expect(wrapper.getComponent(ScenePromptEditor).props('modelValue')).toContain('时间范围：0s-7s')
    expect(document.activeElement).toBe(editor)
    // 重建内容会把滚动条重置到顶部，用户会看到视图跳回第一行「【禁止项】」
    expect(editor.scrollTop).toBe(530)
  } finally {
    wrapper.unmount()
  }
})

it('restores the caret to the nearest repeated line instead of the first one', async () => {
  const line = '林舟的手指敲击柜台。'
  const original = `【镜头1 · @{镜头时长:5s} · 中景】\n时间范围：0s-5s\n${line}\n\n【镜头2 · @{镜头时长:5s} · 中景】\n时间范围：5s-10s\n${line}`
  // 模拟分镜页：输入被父组件改写后编辑器重建，而相同句式在分镜里反复出现
  const Host = defineComponent({
    components: { ScenePromptEditor },
    setup() {
      // 编辑器序列化会去掉尾部换行，因此首次回写必然与初始值不同并触发重建
      const value = ref(`${original}\n`)
      return { value, options, sync: (next: string) => { value.value = next.replace('敲X击', '敲击') } }
    },
    template: '<ScenePromptEditor :model-value="value" :options="options" :scene="{ id: 721 }" @update:model-value="sync" />',
  })
  const wrapper = mount(Host, { attachTo: document.body, global: { components: { AppButton }, stubs: { Teleport: true } } })
  try {
    const editor = wrapper.get('.scene-prompt-editor__input').element as HTMLElement
    editor.focus()
    const walker = document.createTreeWalker(editor, NodeFilter.SHOW_TEXT)
    let last: Text | null = null
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
      if ((node as Text).data === line) last = node as Text
    }
    last!.data = '林舟的手指敲X击柜台。'
    const range = document.createRange()
    range.setStart(last!, '林舟的手指敲X'.length)
    range.collapse(true)
    const selection = window.getSelection()!
    selection.removeAllRanges()
    selection.addRange(range)

    await wrapper.get('.scene-prompt-editor__input').trigger('input')
    expect(wrapper.getComponent(ScenePromptEditor).props('modelValue')).toBe(original)
    const repeats = [...editor.childNodes].filter(node => node.nodeType === Node.TEXT_NODE && (node as Text).data === line)
    expect(repeats).toHaveLength(2)
    expect(window.getSelection()!.anchorNode).toBe(repeats[1])
    expect(window.getSelection()!.anchorOffset).toBe('林舟的手指敲'.length)
  } finally {
    wrapper.unmount()
  }
})
