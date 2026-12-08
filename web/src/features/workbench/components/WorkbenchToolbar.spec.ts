import { mount } from '@vue/test-utils'
import { expect, it } from 'vitest'
import { nextTick } from 'vue'
import type { WorkbenchCapabilities } from '@/types'
import { selectedRunState } from '../execution/workbenchCapabilities'
import WorkbenchToolbar from './WorkbenchToolbar.vue'

const capabilities: WorkbenchCapabilities = {
  upload_media: true,
  generate_asset: true,
  generate_video: true,
  apply_watermark: false,
  compose_video: false,
}

it('shows every verified add menu item in order', async () => {
  const wrapper = mount(WorkbenchToolbar, {
    props: {
      running: false,
      canUndo: false,
      canRedo: false,
      hasSelection: false,
      canCopy: false,
      canPaste: false,
      canCreateSection: false,
      watermarkEnabled: true,
      composerEnabled: true,
      runState: selectedRunState([], capabilities),
    },
  })

  await wrapper.get('[aria-label="添加节点"]').trigger('click')
  expect(wrapper.findAll('[role="menuitem"]').map(item => item.text())).toEqual([
    '资产',
    '视频',
    '便签',
    '水印',
    '视频合成器',
    '上传图片',
    '从资源库选择',
    '上传视频',
    '上传音频',
  ])

  expect(wrapper.find('[aria-label="复用项目资产"]').exists()).toBe(false)
  await wrapper.findAll('[role="menuitem"]').find(item => item.text() === '从资源库选择')!.trigger('click')
  expect(wrapper.emitted('chooseLibrary')).toHaveLength(1)
  expect(wrapper.find('[role="menu"]').exists()).toBe(false)
})

it('keeps the three upload inputs visually hidden and emits every chosen file', async () => {
  const wrapper = mount(WorkbenchToolbar, {
    props: {
      running: false,
      runState: selectedRunState([], capabilities),
    },
  })

  expect(wrapper.findAll('input[type="file"]').map(input => input.attributes('aria-label'))).toEqual([
    '选择上传图片文件',
    '选择上传视频文件',
    '选择上传音频文件',
  ])
  expect(wrapper.findAll('input[type="file"]').map(input => input.attributes('accept'))).toEqual([
    'image/jpeg,image/png,image/webp,image/gif',
    'video/mp4,video/quicktime,.mp4,.mov',
    'audio/wav,audio/x-wav,audio/mpeg,.wav,.mp3',
  ])

  const firstFile = new File(['image'], 'photo.png', { type: 'image/png' })
  const secondFile = new File(['image'], 'photo-2.webp', { type: 'image/webp' })
  const imageInput = wrapper.get('input[accept^="image/"]')
  Object.defineProperty(imageInput.element, 'files', { configurable: true, value: [firstFile, secondFile] })
  await imageInput.trigger('change')

  expect(wrapper.emitted('uploadImage')).toEqual([[firstFile], [secondFile]])
})

it('keeps focus on the add button after a mouse click and enters the menu on ArrowDown', async () => {
  const wrapper = mount(WorkbenchToolbar, {
    attachTo: document.body,
    props: { runState: selectedRunState([], capabilities) },
  })
  try {
    const trigger = wrapper.get<HTMLButtonElement>('.workbench-toolbar__add-trigger')
    trigger.element.focus()
    trigger.element.dispatchEvent(new MouseEvent('click', { bubbles: true, detail: 1 }))
    await nextTick()
    expect(document.activeElement).toBe(trigger.element)
    await trigger.trigger('keydown', { key: 'ArrowDown' })
    expect(document.activeElement).toBe(wrapper.get('[aria-label="新增资产"]').element)
    await wrapper.get('[aria-label="新增资产"]').trigger('keydown', { key: 'Escape' })
    expect(trigger.attributes('aria-expanded')).toBe('false')
    expect(document.activeElement).toBe(trigger.element)
  } finally { wrapper.unmount() }
})

it('emits the automatic layout action from the grid button', async () => {
  const wrapper = mount(WorkbenchToolbar, {
    props: {
      running: false,
      runState: selectedRunState([], capabilities),
    },
  })

  await wrapper.get('[aria-label="自动整理布局"]').trigger('click')

  expect(wrapper.emitted('auto-arrange')).toHaveLength(1)
})

it('offers grouping and batch color only for a groupable selection', async () => {
  const wrapper = mount(WorkbenchToolbar, {
    props: { runState: selectedRunState([], capabilities) },
  })
  const group = wrapper.get('[aria-label="为所选节点添加背景分区"]')
  expect(group.attributes('disabled')).toBeDefined()
  expect(wrapper.find('[aria-label="设置所选节点分组颜色"]').exists()).toBe(false)
  await wrapper.setProps({ canCreateSection: true, canColorSelection: true })
  expect(group.text()).toContain('编组')
  await group.trigger('click')
  expect(wrapper.emitted('createSection')).toHaveLength(1)
  const picker = wrapper.getComponent({ name: 'WorkbenchColorPicker' })
  picker.vm.$emit('change', '#6d99c7')
  expect(wrapper.emitted('colorSelection')).toEqual([['#6d99c7']])
  wrapper.unmount()
})
