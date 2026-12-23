import { createPinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import ShortDramaStoryboardPage from './ShortDramaStoryboardPage.vue'
import AppButton from '@/components/AppButton.vue'
import ShortDramaBatchVideoDialog from '@/components/ShortDramaBatchVideoDialog.vue'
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
      updateNovel: vi.fn(),
      applyVideoDefaults: vi.fn(),
      novelAnalysis: vi.fn(),
    },
  }
})

const chapter = {
  id: 337,
  novel_id: 7,
  number: 1,
  name: '第一章',
  content: '章节内容',
  created_at: '',
  updated_at: '',
}

const modelCapabilities = {
  resolutions: ['720p'],
  default_resolution: '720p',
  aspect_ratios: ['9:16'],
  aspect_ratios_by_mode: { reference: ['9:16'] },
  default_aspect_ratio: '9:16',
}

async function mountPage() {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ path: '/create/short-drama/storyboard/:projectId', component: ShortDramaStoryboardPage }],
  })
  await router.push('/create/short-drama/storyboard/7?chapter=337')
  await router.isReady()
  return mount(ShortDramaStoryboardPage, {
    global: {
      plugins: [router, createPinia()],
      components: { AppButton },
      stubs: {
        Teleport: true,
        ShortDramaWorkspaceShell: { template: '<div><slot name="header-end" /><slot /></div>' },
      },
    },
  })
}

describe('分镜页面视频模型偏好', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    sessionStorage.clear()
    vi.spyOn(skillsApi, 'list').mockResolvedValue({
      code: 0,
      message: 'ok',
      data: {
        items: [
          { id: 0, task: 'storyboard', name: '分镜解析 1.0', description: '官方标准版本', version_label: '1.0', instructions: '', references: [], is_active: true, builtin: true },
        ],
        default_skill_id: 0,
      },
    })
    vi.spyOn(skillsApi, 'models').mockResolvedValue({
      code: 0,
      message: 'ok',
      data: [{ id: 33, name: 'Storyboard text', model: 'gpt-5.4', is_default: true }],
    })
    vi.mocked(api.novelMeta).mockResolvedValue({
      code: 0,
      message: 'ok',
      data: {
        id: 7,
        name: '雾城',
        author: 'Agent 创建',
        description: 'Agent 模式 · 9:16 · 720p · 写实通用',
        total_chapters: 1,
        content_length: 10,
        video_model_config_id: 22,
        created_at: '',
        updated_at: '',
      },
    })
    vi.mocked(api.chapters).mockResolvedValue({
      code: 0,
      message: 'ok',
      data: { items: [chapter], pagination: { total: 1, page: 1, page_size: 100, pages: 1 } },
    } as never)
    vi.mocked(api.videoGenerationModels).mockResolvedValue({
      code: 0,
      message: 'ok',
      data: [
        { config_id: 11, name: '模型 A', capabilities: modelCapabilities },
        { config_id: 22, name: '模型 B', capabilities: modelCapabilities },
      ],
    } as never)
    vi.mocked(api.workbenchBootstrap).mockResolvedValue({
      code: 0,
      message: 'ok',
      data: { chapter, assets: [], scenes: [], videos: {} },
    } as never)
    vi.mocked(api.updateNovel).mockResolvedValue({
      code: 0,
      message: 'ok',
      data: { id: 7, name: '雾城', video_model_config_id: 11, created_at: '', updated_at: '' },
    } as never)
  })

  it('保留 MCP 已导入的各模型稿于内存映射中且不在分镜卡片底部渲染冗余专项稿折叠块', async () => {
    const { modelPromptTexts } = await import('@/shared/sceneModelPrompt')
    const importedScenes = [
      {id: 4, sequence: 4, duration: 15, prompt: '门内听到喊声', created_at: '', updated_at: '',
        metadata: {work_package: {drafts: {general: '门内听到喊声', minimax_h3: 'H3 喂水'}}}},
      {id: 5, sequence: 5, duration: 15, prompt: '递窝头', created_at: '', updated_at: '',
        metadata: {work_package: {drafts: {general: '递窝头', seedance_2_5: 'Seedance 接窝头'}}}},
    ]
    expect(modelPromptTexts(importedScenes[0]!).get('minimax_h3')).toBe('H3 喂水')
    expect(modelPromptTexts(importedScenes[1]!).get('seedance_2_5')).toBe('Seedance 接窝头')
    vi.mocked(api.videoGenerationModels).mockResolvedValue({code: 0, message: 'ok', data: []})
    vi.mocked(api.workbenchBootstrap).mockResolvedValue({
      code: 0, message: 'ok', data: { chapter, assets: [], videos: {}, scenes: importedScenes },
    } as never)
    const wrapper = await mountPage()
    try {
      await flushPromises()
      expect(wrapper.find('[data-scene-id="4"] .model-optimized-prompt').exists()).toBe(false)
      expect(wrapper.find('[data-scene-id="5"] .model-optimized-prompt').exists()).toBe(false)
    } finally { wrapper.unmount() }
  })

  it.each([false, true])('空态直接在页面内联展示分镜解析配置面板，已有分镜时可切换进入重生成面板（已有分镜：%s）', async hasScenes => {
    vi.mocked(api.videoGenerationModels).mockResolvedValue({ code: 0, message: '', data: [] })
    vi.mocked(api.workbenchBootstrap).mockResolvedValue({ code: 0, message: '', data: {
      chapter, assets: [], videos: {}, scenes: hasScenes ? [{ id: 4, sequence: 1, duration: 5, prompt: '雨夜渡口' }] : [],
    } } as never)
    const wrapper = await mountPage()
    try {
      await flushPromises()
      expect(wrapper.find('.chapter-toolbar > .task-skill-picker').exists()).toBe(false)
      if (!hasScenes) {
        expect(wrapper.find('[data-test="storyboard-generate-panel"]').exists()).toBe(true)
        expect(wrapper.find('[data-test="sb-skill-trigger"]').exists()).toBe(true)
      } else {
        expect(wrapper.find('[data-test="storyboard-generate-panel"]').exists()).toBe(false)
        await wrapper.get('.chapter-actions').findAll('button').find(btn => btn.text() === '重新生成分镜')!.trigger('click')
        await flushPromises()
        expect(wrapper.find('[data-test="storyboard-generate-panel"]').exists()).toBe(true)
      }
    } finally { wrapper.unmount() }
  })

  it('在批量参数中恢复已保存模型，并统一保存新的模型设置', async () => {
    const wrapper = await mountPage()
    await flushPromises()
    expect(wrapper.find('.chapter-model-select').exists()).toBe(false)
    await wrapper.findAll('button').find(button => button.text() === '批量参数')!.trigger('click')
    const dialog = wrapper.getComponent(ShortDramaBatchVideoDialog)
    expect(dialog.props('initialModelConfigId')).toBe(22)
    const settings = {model_config_id: 11, resolution: '720p', aspect_ratio: '9:16', return_last_frame: false, auto_enhancement: null}
    vi.mocked(api.applyVideoDefaults).mockResolvedValue({data: {settings, scene_count: 0, remembered: true}} as never)
    dialog.vm.$emit('applyDefaults', settings, true)
    await flushPromises()
    expect(api.applyVideoDefaults).toHaveBeenCalledWith(7, 337, settings, true)
    expect(dialog.props('initialModelConfigId')).toBe(11)
    expect(api.updateNovel).not.toHaveBeenCalled()
    wrapper.unmount()
  })
})
