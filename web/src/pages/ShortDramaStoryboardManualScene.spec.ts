import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import ShortDramaStoryboardPage from './ShortDramaStoryboardPage.vue'
import AppButton from '@/components/AppButton.vue'
import { agentApi } from '@/features/creation-agent/api'
import { skillsApi } from '@/features/creation-agent/skillsApi'
import { api } from '@/api'

vi.mock('@/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api')>()
  return {
    ...actual,
    api: {
      ...actual.api,
      novelMeta: vi.fn(),
      chapters: vi.fn(),
      videoGenerationModels: vi.fn(),
      workbenchBootstrap: vi.fn(),
      novelAnalysis: vi.fn(),
      createChapter: vi.fn(),
      createScene: vi.fn(),
      scenes: vi.fn(),
      assets: vi.fn(),
      videos: vi.fn(),
      videoGenerationHistory: vi.fn(),
      generalConfig: vi.fn(),
      generationCapabilities: vi.fn(),
      imageGenerationModels: vi.fn(),
      task: vi.fn(),
      generateScenes: vi.fn(),
    },
  }
})

const chapter = {
  id: 1,
  novel_id: 9,
  number: 1,
  name: '第一章',
  content: '',
  created_at: '2026-08-18T00:00:00.000Z',
  updated_at: '2026-08-18T00:00:00.000Z',
}

async function mountPage() {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ path: '/create/short-drama/storyboard/:projectId', component: ShortDramaStoryboardPage }],
  })
  await router.push('/create/short-drama/storyboard/9')
  await router.isReady()
  return mount(ShortDramaStoryboardPage, {
    global: { plugins: [createPinia(), router], components: { AppButton } },
  })
}

describe('手动创建分镜', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.clearAllMocks()
    vi.spyOn(skillsApi, 'models').mockResolvedValue({ code: 0, message: '', data: [{ id: 33, name: 'Storyboard text', model: 'c' }] })
    vi.spyOn(skillsApi, 'list').mockResolvedValue({
      code: 0,
      message: '',
      data: {
        items: [
          { id: -1, task: 'storyboard', name: '分镜解析 1.5', description: '导演级分镜规划', version_label: '1.5', instructions: '', references: [], is_active: true, builtin: true },
          { id: 0, task: 'storyboard', name: '分镜解析 1.0', description: '基础版本', version_label: '1.0', instructions: '', references: [], is_active: true, builtin: true },
        ],
        default_skill_id: -1,
      },
    })
    sessionStorage.clear()
    vi.spyOn(agentApi, 'capabilities').mockResolvedValue({data: {models: [{id: 33, name: 'Storyboard text', model: 'c'}]}} as never)
    vi.mocked(api.novelMeta).mockResolvedValue({
      code: 0, message: 'ok',
      data: { id: 9, name: '新项目', author: '人工创建', description: '人工模式 · 9:16 · 720p · 写实通用', total_chapters: 0, content_length: 0, created_at: '', updated_at: '' },
    } as never)
    vi.mocked(api.chapters).mockResolvedValue({
      code: 0, message: 'ok',
      data: { items: [], pagination: { total: 0, page: 1, page_size: 100, pages: 0 } },
    } as never)
    vi.mocked(api.videoGenerationModels).mockResolvedValue({ code: 0, message: 'ok', data: [] } as never)
    vi.mocked(api.novelAnalysis).mockResolvedValue({ code: 0, message: 'ok', data: null } as never)
    vi.mocked(api.scenes).mockResolvedValue({ code: 0, message: 'ok', data: { items: [], pagination: { total: 0, page: 1, page_size: 100, pages: 0 } } } as never)
    vi.mocked(api.createChapter).mockResolvedValue({ code: 0, message: 'ok', data: chapter } as never)
    vi.mocked(api.createScene).mockResolvedValue({
      code: 0, message: 'ok',
      data: { id: 100, chapter_id: 1, sequence: 1, description: '', prompt: '', duration: 6, created_at: '', updated_at: '' },
    } as never)
  })

  it('无章节且旧 author 为人工创建时仍按 Agent 模式展示一键生成，点击右上角「创建分镜」可自动建章', async () => {
    const wrapper = await mountPage()
    await flushPromises()
    expect(wrapper.text()).toContain('AGENT STORYBOARD')
    expect(wrapper.text()).not.toContain('MANUAL STORYBOARD')
    expect(wrapper.find('[data-test="storyboard-generate-panel"]').exists()).toBe(true)
    const button = wrapper.get('.chapter-actions').findAll('button').find(item => item.text().includes('创建分镜'))
    expect(button).toBeTruthy()
    await button!.trigger('click')
    await flushPromises()
    expect(api.createChapter).toHaveBeenCalledWith(expect.objectContaining({ novel_id: 9, number: 1, name: '第一章' }))
    expect(api.createScene).toHaveBeenCalledWith(expect.objectContaining({ chapter_id: 1, sequence: 1 }))
    expect(wrapper.findAll('.shot-editor').length).toBeGreaterThan(0)
    wrapper.unmount()
  })

  it('导入项目 author 不含 Agent 时不自动创建空分镜，直接展示一键生成分镜面板', async () => {
    vi.mocked(api.novelMeta).mockResolvedValue({
      code: 0, message: 'ok',
      data: { id: 9, name: '导入剧本', author: '外部导出作者', total_chapters: 1, content_length: 100, created_at: '', updated_at: '' },
    } as never)
    vi.mocked(api.chapters).mockResolvedValue({
      code: 0, message: 'ok',
      data: { items: [{ ...chapter, content: '第1集 签名是我' }], pagination: { total: 1, page: 1, page_size: 100, pages: 1 } },
    } as never)
    vi.mocked(api.workbenchBootstrap).mockResolvedValue({
      code: 0, message: 'ok',
      data: { chapter: { ...chapter, content: '第1集 签名是我' }, assets: [], scenes: [], videos: {} },
    } as never)
    const wrapper = await mountPage()
    await flushPromises()
    expect(api.createScene).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('AGENT STORYBOARD')
    expect(wrapper.find('[data-test="storyboard-generate-panel"]').exists()).toBe(true)
    wrapper.unmount()
  })

  async function mountAgentPage() {
    vi.mocked(api.novelMeta).mockResolvedValue({ data: { id: 9, name: '测试故事', author: 'Agent 创建' } } as never)
    vi.mocked(api.chapters).mockResolvedValue({ data: { items: [chapter], pagination: { page: 1, pages: 1 } } } as never)
    vi.mocked(api.workbenchBootstrap).mockResolvedValue({ data: { chapter, assets: [], scenes: [], videos: {} } } as never)
    const wrapper = await mountPage()
    await flushPromises()
    return wrapper
  }

  it('Agent 项目没有选择 AI 模型时，也能从右上角手动创建首镜', async () => {
    vi.spyOn(skillsApi, 'models').mockResolvedValueOnce({ code: 0, message: '', data: [] })
    const wrapper = await mountAgentPage()
    expect(api.createScene).not.toHaveBeenCalled()
    expect(wrapper.find('[data-test="storyboard-generate-panel"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="sb-manual-create"]').exists()).toBe(false)
    expect(wrapper.get('[data-test="sb-confirm-generate"]').attributes('disabled')).toBeDefined()
    await wrapper.get('.chapter-actions').findAll('button').find(button => button.text() === '创建分镜')!.trigger('click')
    await flushPromises()
    expect(api.createScene).toHaveBeenCalledWith(expect.objectContaining({ chapter_id: 1, sequence: 1, prompt: '' }))
    expect(api.createChapter).not.toHaveBeenCalled()
    expect(api.generateScenes).not.toHaveBeenCalled()
    expect(wrapper.findAll('.shot-editor')).toHaveLength(1)
    wrapper.unmount()
  })

  it('Agent 项目可以连续手动追加分镜，保留已有分镜', async () => {
    const wrapper = await mountAgentPage()
    await wrapper.get('.chapter-actions').findAll('button').find(button => button.text() === '创建分镜')!.trigger('click')
    await flushPromises()
    vi.mocked(api.createScene).mockResolvedValueOnce({ data: { id: 101, chapter_id: 1, sequence: 2, description: '', prompt: '', duration: 6 } } as never)
    await wrapper.get('.chapter-actions').findAll('button').find(button => button.text() === '创建分镜')!.trigger('click')
    await flushPromises()
    expect(api.createScene).toHaveBeenLastCalledWith(expect.objectContaining({ chapter_id: 1, sequence: 2 }))
    expect(wrapper.find('#scene-100').exists()).toBe(true)
    expect(wrapper.find('#scene-101').classes()).toContain('is-active')
    expect(api.generateScenes).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('创建期间右上角手动入口显示忙碌状态，避免重复提交', async () => {
    const wrapper = await mountAgentPage()
    let finish!: (value: Awaited<ReturnType<typeof api.createScene>>) => void
    vi.mocked(api.createScene).mockReturnValueOnce(new Promise(resolve => { finish = resolve }))
    await wrapper.get('.chapter-actions').findAll('button').find(button => button.text() === '创建分镜')!.trigger('click')
    const busyButtons = wrapper.findAll('button').filter(button => button.text() === '创建中')
    expect(busyButtons).toHaveLength(1)
    for (const button of busyButtons) {
      expect(button.attributes('disabled')).toBeDefined()
      expect(button.attributes('aria-busy')).toBe('true')
      await button.trigger('click')
    }
    expect(api.createScene).toHaveBeenCalledTimes(1)
    finish({ data: { id: 100, chapter_id: 1, sequence: 1, description: '', prompt: '', duration: 6 } } as never)
    await flushPromises()
    expect(wrapper.findAll('.shot-editor')).toHaveLength(1)
    wrapper.unmount()
  })

  it('手动创建失败后保留内联配置面板，允许再次手动创建', async () => {
    const wrapper = await mountAgentPage()
    vi.mocked(api.createScene).mockRejectedValueOnce(new Error('保存失败'))
    const createButton = () => wrapper.get('.chapter-actions').findAll('button').find(button => button.text() === '创建分镜')!
    await createButton().trigger('click')
    await flushPromises()
    expect(createButton().attributes('disabled')).toBeUndefined()
    expect(wrapper.findAll('.shot-editor')).toHaveLength(0)
    await createButton().trigger('click')
    await flushPromises()
    expect(wrapper.findAll('.shot-editor')).toHaveLength(1)
    expect(api.generateScenes).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('章节尚未读取完成时禁用手动创建，避免另建章节', async () => {
    vi.mocked(api.chapters).mockReturnValueOnce(new Promise(() => {}))
    const wrapper = await mountPage()
    await flushPromises()
    const button = wrapper.get('.chapter-actions').findAll('button').find(button => button.text() === '创建分镜')!
    expect(button.attributes('disabled')).toBeDefined()
    await button.trigger('click')
    expect(api.createChapter).not.toHaveBeenCalled()
    expect(api.createScene).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  async function mountAgentWithTask() {
    vi.mocked(api.novelMeta).mockResolvedValue({ data: { id: 9, name: '测试故事', author: 'Agent 创建' } } as never)
    vi.mocked(api.chapters).mockResolvedValue({ data: { items: [chapter], pagination: { page: 1, pages: 1 } } } as never)
    vi.mocked(api.workbenchBootstrap).mockResolvedValue({ data: { chapter, assets: [], scenes: [], videos: {} } } as never)
    sessionStorage.setItem('novelvids_storyboard_tasks_9', JSON.stringify({ 1: 'existing-task' }))
    const wrapper = await mountPage()
    await flushPromises()
    return wrapper
  }

  it('网络中断保留已提交任务，重新连接只读取同一任务', async () => {
    vi.mocked(api.task).mockRejectedValueOnce(new Error('网络连接中断'))
    const wrapper = await mountAgentWithTask()
    expect(JSON.parse(sessionStorage.getItem('novelvids_storyboard_tasks_9')!)).toEqual({ 1: 'existing-task' })
    vi.mocked(api.task).mockResolvedValue({ data: { id: 'existing-task', status: 3 } } as never)
    await wrapper.findAll('button').find(button => button.text() === '重新连接')!.trigger('click')
    await flushPromises()
    expect(api.task).toHaveBeenLastCalledWith('existing-task')
    expect(api.generateScenes).not.toHaveBeenCalled()
    expect(JSON.parse(sessionStorage.getItem('novelvids_storyboard_tasks_9')!)).toEqual({})
    wrapper.unmount()
  })

  it('任务失败后的重试仍检查项目分析状态，失败时提供返回剧本入口', async () => {
    vi.mocked(api.task).mockResolvedValue({ data: { id: 'existing-task', status: 4, error_message: '分镜生成失败' } } as never)
    const wrapper = await mountAgentWithTask()
    expect(wrapper.get('[data-test="storyboard-generate-panel"]').text()).toContain('分镜生成失败')
    vi.mocked(api.novelAnalysis).mockResolvedValue({ data: { status: 4, error_message: '项目分析失败' } } as never)
    await wrapper.get('[data-test="sb-confirm-generate"]').trigger('click')
    await flushPromises()
    expect(api.generateScenes).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('项目分析失败')
    expect(wrapper.findAll('button').some(button => button.text() === '返回剧本')).toBe(true)
    wrapper.unmount()
  })

  it.each([false, true])('sends the chosen text model and blocking-map switch (%s)', async blocking => {
    vi.mocked(api.novelMeta).mockResolvedValue({data:{id:9,name:'测试',author:'Agent 创建'}} as never)
    vi.mocked(api.chapters).mockResolvedValue({data:{items:[chapter],pagination:{page:1,pages:1}}} as never)
    vi.mocked(api.workbenchBootstrap).mockResolvedValue({data:{chapter,assets:[],scenes:[],videos:{}}} as never)
    vi.mocked(api.generateScenes).mockRejectedValue(new Error('test submission'))
    const wrapper = await mountPage()
    await flushPromises()
    const panel = wrapper.get('[data-test="storyboard-generate-panel"]')
    const blockingSwitch = panel.get('[role="switch"][aria-label="生成空间定位图"]')
    expect(blockingSwitch.attributes('aria-checked')).toBe('false')
    if (blocking) {
      await blockingSwitch.trigger('click')
      await flushPromises()
    }
    await panel.get('[data-test="sb-confirm-generate"]').trigger('click')
    await flushPromises()
    expect(api.generateScenes).toHaveBeenCalledWith(chapter.id, false, 33, undefined, blocking, -1, {
      videoModelConfigId: undefined,
      shotDurationMax: 15,
      autoOptimizeVideoPrompts: false,
    })
    wrapper.unmount()
  })

  it('inherits the project sheet switch and submits both selected models in one click', async () => {
    vi.mocked(api.novelMeta).mockResolvedValue({data:{id:9,name:'测试',author:'Agent 创建',storyboard_enabled:true}} as never)
    vi.mocked(api.chapters).mockResolvedValue({data:{items:[chapter],pagination:{page:1,pages:1}}} as never)
    vi.mocked(api.workbenchBootstrap).mockResolvedValue({data:{chapter,assets:[],scenes:[],videos:{}}} as never)
    vi.mocked(api.imageGenerationModels).mockResolvedValue({data:[{config_id:42,name:'Sheet image'}]} as never)
    vi.mocked(api.generateScenes).mockRejectedValue(new Error('test submission'))
    const wrapper = await mountPage()
    await flushPromises()
    const panel = wrapper.get('[data-test="storyboard-generate-panel"]')
    const sheetSwitch = panel.get('[role="switch"][aria-label="同时生成故事版"]')
    expect(sheetSwitch.attributes('aria-checked')).toBe('true')
    const confirmBtn = panel.get('[data-test="sb-confirm-generate"]')
    expect(confirmBtn.attributes('disabled')).toBeDefined()
    await panel.get('button[aria-label="线稿生图模型"]').trigger('click')
    await flushPromises()
    document.querySelector<HTMLElement>('[role="option"] [title="Sheet image"]')!.click()
    await flushPromises()
    expect(confirmBtn.attributes('disabled')).toBeUndefined()
    await confirmBtn.trigger('click')
    await flushPromises()
    expect(api.generateScenes).toHaveBeenCalledWith(chapter.id, false, 33, 42, false, -1, {
      videoModelConfigId: undefined,
      shotDurationMax: 15,
      autoOptimizeVideoPrompts: false,
    })
    wrapper.unmount()
  })

  it('结果卡只改变分镜查询参数时，也滚动到已渲染的目标', async () => {
    vi.mocked(api.novelMeta).mockResolvedValue({ data: { id: 9, name: '测试故事', author: 'Agent 创建' } } as never)
    vi.mocked(api.chapters).mockResolvedValue({ data: { items: [chapter] } } as never)
    const scenes = [1, 2].map(id => ({ id, chapter_id: 1, sequence: id, description: `分镜${id}`,
      prompt: '完整提示词', prompt_params: {}, duration: 3, assets: [], metadata: {} }))
    vi.mocked(api.workbenchBootstrap).mockResolvedValue({ data: { chapter, assets: [], scenes, videos: {} } } as never)
    const wrapper = await mountPage()
    document.body.appendChild(wrapper.element)
    await flushPromises()
    const scroll = vi.fn()
    const target = wrapper.get('#scene-2').element as HTMLElement
    Object.defineProperty(target, 'scrollIntoView', { value: scroll, configurable: true })
    await wrapper.vm.$router.push({ query: { chapter: '1', scene: '2' } })
    await flushPromises()
    expect(scroll).toHaveBeenCalledWith({ behavior: 'smooth', block: 'start' })
    expect(wrapper.get('#scene-2').classes()).toContain('is-active')
    wrapper.unmount()
  })
})
