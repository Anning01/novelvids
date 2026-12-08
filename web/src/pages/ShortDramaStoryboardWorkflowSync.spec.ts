import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import ShortDramaStoryboardPage from './ShortDramaStoryboardPage.vue'
import AppButton from '@/components/AppButton.vue'
import SceneReferenceMediaBar from '@/components/SceneReferenceMediaBar.vue'
import { agentApi } from '@/features/creation-agent/api'
import { skillsApi } from '@/features/creation-agent/skillsApi'
import { useWorkbenchStore } from '@/features/workbench/store/workbenchStore'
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
      generalConfig: vi.fn(),
      generationCapabilities: vi.fn(),
      imageGenerationModels: vi.fn(),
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

describe('画布与故事板参考视频双向同步', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.clearAllMocks()
    sessionStorage.clear()
    vi.spyOn(skillsApi, 'models').mockResolvedValue({ code: 0, message: '', data: [] })
    vi.spyOn(agentApi, 'capabilities').mockResolvedValue({ data: { models: [] } } as never)
    vi.mocked(api.novelMeta).mockResolvedValue({
      code: 0,
      message: 'ok',
      data: { id: 9, name: '测试项目', author: '人工创建', description: '人工模式 · 9:16 · 720p · 写实通用', total_chapters: 1, content_length: 0, created_at: '', updated_at: '' },
    } as never)
    vi.mocked(api.chapters).mockResolvedValue({ code: 0, message: 'ok', data: { items: [chapter], total: 1 } } as never)
    vi.mocked(api.videoGenerationModels).mockResolvedValue({
      code: 0,
      message: 'ok',
      data: [{
        config_id: 1,
        model_type: 'seedance_2_5',
        name: 'Seedance 2.5',
        capabilities: {
          resolutions: ['720p'],
          default_resolution: '720p',
          aspect_ratios: ['16:9'],
          aspect_ratios_by_mode: { reference: ['16:9'] },
          default_aspect_ratio: '16:9',
          output_formats: ['mp4'],
          default_output_format: 'mp4',
          generation_modes: ['reference'],
          duration_min: 4,
          duration_max: 15,
          max_reference_images: 9,
          max_reference_videos: 3,
          reference_video_total_duration_max: 15,
          max_reference_audios: 3,
          reference_audio_duration_min: 2,
          reference_audio_duration_max: 15,
          reference_audio_total_duration_max: 15,
          reference_image_formats: ['png', 'jpg', 'jpeg', 'webp'],
          reference_video_formats: ['mp4', 'mov'],
        },
      }],
    } as never)
    vi.mocked(api.imageGenerationModels).mockResolvedValue({ code: 0, message: 'ok', data: [] } as never)
    vi.mocked(api.generalConfig).mockResolvedValue({ code: 0, message: 'ok', data: {} } as never)
    vi.mocked(api.generationCapabilities).mockResolvedValue({ code: 0, message: 'ok', data: {} } as never)
    vi.mocked(api.novelAnalysis).mockResolvedValue({ code: 0, message: 'ok', data: null } as never)
  })

  it('waits for pending canvas saves and reloads reference videos into the storyboard bar when switching back from workflow', async () => {
    const initialScene = { id: 2, chapter_id: 1, sequence: 2, duration: 6, prompt: '镜头二', metadata: {}, created_at: '', updated_at: '' }
    const syncedScene = {
      ...initialScene,
      metadata: {
        video_reference_media: [
          { type: 'video', url: '/media/videos/shot1.mp4', mention_url: '/media/videos/shot1.mp4', name: '视频 01', duration: 5 },
        ],
      },
    }
    vi.mocked(api.workbenchBootstrap)
      .mockResolvedValueOnce({ code: 0, message: 'ok', data: { chapter, assets: [], scenes: [initialScene], videos: { 2: [] } } } as never)
      .mockResolvedValueOnce({ code: 0, message: 'ok', data: { chapter, assets: [], scenes: [syncedScene], videos: { 2: [] } } } as never)

    const pinia = createPinia()
    setActivePinia(pinia)
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/create/short-drama/storyboard/:projectId', component: ShortDramaStoryboardPage }],
    })
    await router.push('/create/short-drama/storyboard/9?chapter=1&view=workflow')
    await router.isReady()

    const wrapper = mount(ShortDramaStoryboardPage, {
      global: {
        plugins: [pinia, router],
        components: { AppButton },
        stubs: {
          CreativeCanvas: { template: '<div data-canvas-stub />' },
          ShortDramaWorkspaceShell: { template: '<div><slot name="topbar-actions" /><slot name="rail" /><slot /></div>' },
        },
      },
    })
    await flushPromises()

    const store = useWorkbenchStore()
    let releaseSave!: () => void
    store.pendingSceneSaves.set(2, new Promise<void>(resolve => { releaseSave = resolve }))
    const flushSpy = vi.spyOn(store, 'flushPendingSceneSaves')

    await router.replace({ query: { chapter: '1' } })
    await flushPromises()
    expect(flushSpy).toHaveBeenCalledTimes(1)
    expect(api.workbenchBootstrap).toHaveBeenCalledTimes(1)

    releaseSave()
    await flushPromises()
    expect(api.workbenchBootstrap).toHaveBeenCalledTimes(2)

    const mediaBar = wrapper.getComponent(SceneReferenceMediaBar)
    expect(mediaBar.props('media')).toEqual([
      expect.objectContaining({ type: 'video', url: '/media/videos/shot1.mp4', name: '视频 01', duration: 5 }),
    ])
    expect(mediaBar.text()).toContain('视频 1/3')
    wrapper.unmount()
  })
})
