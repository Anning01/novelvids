import { createPinia, setActivePinia } from 'pinia'
import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import ShortDramaWorkspaceShell from './ShortDramaWorkspaceShell.vue'
import { api } from '@/api'

vi.mock('@/api', async importOriginal => {
  const actual = await importOriginal<typeof import('@/api')>()
  return { ...actual, api: { ...actual.api, visualStyles: vi.fn().mockResolvedValue({ data: [{ key: 'realistic-general', label: '写实通用' }] }) } }
})

beforeEach(() => setActivePinia(createPinia()))
const routerPush = vi.fn()

vi.mock('vue-router', () => ({
  useRoute: () => ({ query: { chapter: '12' } }),
  useRouter: () => ({ push: routerPush }),
}))

const chapter = { id: 12, novel_id: 1, number: 2, name: '追踪', created_at: '', updated_at: '' }
const baseProps = {
  projectId: 1,
  projectName: '项目',
  aspectRatio: '16:9',
  resolution: '720p',
  styleName: '写实',
  activePhase: 'settings' as const,
  chapters: [chapter],
  activeChapterId: 12,
}

describe('ShortDramaWorkspaceShell', () => {
  it('displays the backend visual-style label and preserves custom names when lookup fails', async () => {
    const wrapper = mount(ShortDramaWorkspaceShell, { props: { ...baseProps, styleName: 'realistic-general' } })
    await flushPromises()
    expect(wrapper.get('.short-drama-project-meta').text()).toContain('写实通用')
    expect(wrapper.get('.short-drama-project-meta').text()).not.toContain('realistic-general')
    await wrapper.setProps({ styleName: '低饱和胶片质感' })
    expect(wrapper.get('.short-drama-project-meta').text()).toContain('低饱和胶片质感')
    wrapper.unmount()
    vi.mocked(api.visualStyles).mockRejectedValueOnce(new Error('offline'))
    const reopened = mount(ShortDramaWorkspaceShell, { props: baseProps })
    await flushPromises()
    expect(reopened.get('.short-drama-project-meta').text()).toContain('写实')
    reopened.unmount()
  })
  it('keeps the video phase locked until the current episode has a playable result', async () => {
    routerPush.mockClear()
    const wrapper = mount(ShortDramaWorkspaceShell, { props: baseProps })
    const videoButton = wrapper.findAll('.short-drama-phase-nav button').find(button => button.text().includes('视频'))
    expect(videoButton?.attributes('disabled')).toBeDefined()

    await wrapper.setProps({ videoEnabled: true })
    const enabledVideoButton = wrapper.findAll('.short-drama-phase-nav button').find(button => button.text().includes('视频'))
    await enabledVideoButton?.trigger('click')
    expect(routerPush).toHaveBeenCalledWith({
      path: '/create/short-drama/video/1',
      query: { chapter: '12' },
    })
  })

  it('shares the fixed header and episode rail for production phases', () => {
    const wrapper = mount(ShortDramaWorkspaceShell, { props: baseProps })
    wrapper.get('.short-drama-workspace-header')
    wrapper.get('[aria-label="集数导航"]')
    expect(wrapper.get('button[aria-current="step"]').text()).toContain('设定')
  })

  it('offers the script phase and assistant in an empty project and preserves the remake navigation', async () => {
    const wrapper = mount(ShortDramaWorkspaceShell, {props: {...baseProps, chapters: [], activeChapterId: 0}})
    const navigation = wrapper.get('.short-drama-phase-nav')
    expect(navigation.findAll('button').map(button => button.text())).toEqual(['剧本', '设定', '分镜', '视频'])
    expect(wrapper.text()).toContain('创作助手')
    await wrapper.setProps({showScriptPhase: false})
    expect(navigation.findAll('button').map(button => button.text())).toEqual(['设定', '分镜', '视频'])
    wrapper.unmount()
  })

  it('hides the episode rail on the script phase', () => {
    const wrapper = mount(ShortDramaWorkspaceShell, {
      props: { ...baseProps, activePhase: 'script' },
    })
    expect(wrapper.find('[aria-label="集数导航"]').exists()).toBe(false)
  })

  it('marks immersive workspaces so canvas controls can layer above the transparent shell header', () => {
    const wrapper = mount(ShortDramaWorkspaceShell, {
      props: { ...baseProps, immersive: true },
      slots: { default: '<div class="workbench-toolbar">画布工具栏</div>' },
    })

    expect(wrapper.classes()).toContain('is-immersive')
    expect(wrapper.find('.short-drama-project-identity').exists()).toBe(true)
    expect(wrapper.get('.workbench-toolbar').text()).toBe('画布工具栏')
  })

  it('loads one shared floating assistant dialog from the bottom-right orb and restores focus when it closes', async () => {
    const wrapper = mount(ShortDramaWorkspaceShell, {
      props: baseProps,
      attachTo: document.body,
      slots: { default: '<textarea aria-label="未保存草稿">保留草稿</textarea>' },
      global: { stubs: { CreationAgentPanel: { emits: ['close'], template: '<aside aria-label="创作助手"><button @click="$emit(\'close\')">关闭创作助手</button></aside>' } } },
    })
    expect(wrapper.find('.short-drama-header-end .floating-assistant-orb').exists()).toBe(false)
    const trigger = wrapper.get('button.floating-assistant-orb[aria-expanded="false"]')
    const draft = wrapper.get('textarea').element
    await trigger.trigger('click')
    expect(wrapper.classes()).toContain('has-assistant')
    const cabin = wrapper.get('[data-floating-assistant-cabin="true"]')
    expect(cabin.get('aside').element.parentElement).toBe(cabin.element)

    // Dragging the corner resizer updates both dialog width and height
    localStorage.removeItem('novelvids:creation-cabin-size')
    const corner = cabin.get('[data-resize-axis="xy"]')
    corner.element.dispatchEvent(new MouseEvent('pointerdown', { bubbles: true, clientX: 600, clientY: 200, button: 0 }))
    window.dispatchEvent(new MouseEvent('pointermove', { bubbles: true, clientX: 500, clientY: 160 }))
    window.dispatchEvent(new MouseEvent('pointerup', { bubbles: true }))
    await wrapper.vm.$nextTick()
    expect(cabin.attributes('style')).toContain('width: 540px')
    await wrapper.get('aside[aria-label="创作助手"] button').trigger('click')
    expect(wrapper.classes()).not.toContain('has-assistant')
    expect(wrapper.get('textarea').element).toBe(draft)
    expect((draft as HTMLTextAreaElement).value).toBe('保留草稿')
    expect(document.activeElement).toBe(trigger.element)
    expect(wrapper.find('aside[aria-label="创作助手"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('shows working animation and live status pill for script/asset/storyboard stage tasks and supports long-press drag', async () => {
    vi.useFakeTimers()
    localStorage.removeItem('novelvids:creation-orb-offset')
    const wrapper = mount(ShortDramaWorkspaceShell, {
      props: { ...baseProps, assistantBusy: true, assistantStatus: '正在生成分镜…' },
      global: { stubs: { CreationAgentPanel: { template: '<aside aria-label="创作助手" />' } } },
    })
    const orb = wrapper.get('button.floating-assistant-orb')
    expect(orb.classes()).toContain('is-working')
    expect(wrapper.find('.floating-assistant-orb__aurora').exists()).toBe(true)
    expect(wrapper.get('.floating-assistant-pill').text()).toContain('正在生成分镜…')

    const dock = wrapper.get('.floating-assistant-dock')
    expect(dock.attributes('style')).toContain('right: 24px')
    expect(dock.attributes('style')).toContain('bottom: 24px')

    const dispatchPointer = (type: string, x: number, y: number) => {
      const evt = new MouseEvent(type, { bubbles: true, cancelable: true, clientX: x, clientY: y, button: 0 })
      Object.defineProperty(evt, 'pointerId', { value: 1 })
      orb.element.dispatchEvent(evt)
    }

    dispatchPointer('pointerdown', 900, 700)
    vi.advanceTimersByTime(240)
    dispatchPointer('pointermove', 780, 560)
    dispatchPointer('pointerup', 780, 560)
    await orb.trigger('click')

    // Dragging moves the orb without opening the dialog on release.
    expect(wrapper.classes()).not.toContain('has-assistant')
    expect(dock.attributes('style')).toContain('right: 144px')
    expect(dock.attributes('style')).toContain('bottom: 164px')

    vi.useRealTimers()
    wrapper.unmount()
  })
})

it('keeps an open assistant across production page remounts with explicit target context', async () => {
  const pinia = createPinia()
  const settings = { props: baseProps, global: { plugins: [pinia], stubs: {
    CreationAgentPanel: { template: '<aside aria-label="创作助手" />' },
  } } }
  const first = mount(ShortDramaWorkspaceShell, settings)
  first.vm.editWithAssistant([{ target: { kind: 'asset', id: 42 }, label: '林夏' }])
  await first.vm.$nextTick()
  expect(first.find('[aria-label="创作助手"]').exists()).toBe(true)
  first.unmount()
  const second = mount(ShortDramaWorkspaceShell, { ...settings, props: { ...baseProps, activePhase: 'storyboard' } })
  expect(second.classes()).toContain('has-assistant')
  expect(second.find('[aria-label="创作助手"]').exists()).toBe(true)
  second.unmount()
})
