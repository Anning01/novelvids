import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import { api, ApiRequestError } from '@/api'
import ShortDramaStoryboardPage from './ShortDramaStoryboardPage.vue'
import ScenePromptEditor from '@/components/ScenePromptEditor.vue'
import ImageLightbox from '@/components/ImageLightbox.vue'
import * as downloads from '@/shared/downloadFile'
import { injectLastFrameContinuityInstruction } from '@/shared/lastFrameContinuity'
import type { Scene, VideoGenerationModel } from '@/types'
import SceneVideoParameterPicker from '@/components/SceneVideoParameterPicker.vue'
import ShortDramaBatchVideoDialog from '@/components/ShortDramaBatchVideoDialog.vue'
import { exportApi } from '@/features/video-export/api'
import { agentApi } from '@/features/creation-agent/api'

vi.mock('@/api', async importOriginal => {
  const original = await importOriginal<typeof import('@/api')>()
  return { ...original, api: { ...original.api, novelMeta: vi.fn(), chapters: vi.fn(),
    videoGenerationModels: vi.fn(), workbenchBootstrap: vi.fn(), queryVideo: vi.fn(), generateVideo: vi.fn(), generateVideoBatch: vi.fn(), latestVideoBatch: vi.fn(), latestPromptBatch: vi.fn(), optimizeChapterPrompts: vi.fn(), task: vi.fn(), optimizeScenePrompt: vi.fn(),
    extractVideoLastFrame: vi.fn(), videoGenerationHistory: vi.fn(), scene: vi.fn(), updateScene: vi.fn(), applyVideoDefaults: vi.fn() } }
})

const chapter = { id: 450, novel_id: 9, number: 1, name: '第一章', content: '', created_at: '', updated_at: '' }
const scene = { id: 109, chapter_id: 450, sequence: 1, description: '等待后台结果', prompt: '人物向前走',
  duration: 6, metadata: { current_video_id: 37 }, created_at: '', updated_at: '' }
const pending = { id: 37, scene_id: 109, status: 2, model_type: 1, url: null, metadata: {}, created_at: '', updated_at: '' }
const completed = { ...pending, status: 3, url: '/media/finished.mp4' }
const wrappers: ReturnType<typeof mount>[] = []
const model: VideoGenerationModel = { config_id: 11, name: '测试视频模型', model: 'test-video', model_type: 'seedance_2', concurrency: 1, capabilities: {
  resolutions: ['480p'], default_resolution: '480p', aspect_ratios: ['16:9'],
  aspect_ratios_by_mode: { reference: ['16:9'], keyframes: ['16:9'] }, default_aspect_ratio: '16:9',
  duration_min: 2, duration_max: 15, default_output_format: 'mp4',
  generation_modes: ['reference', 'keyframes'], output_formats: ['mp4'], supports_auto_duration: false,
  supports_audio: true, supports_return_last_frame: true, default_generate_audio: true,
  max_reference_images: 9, max_reference_videos: 3, max_reference_audios: 3,
  reference_video_duration_max: 15, reference_video_total_duration_max: 15,
  reference_audio_duration_max: 15, reference_audio_total_duration_max: 15,
  reference_image_formats: ['png'], reference_video_formats: ['mp4'], reference_video_codecs: ['h264'],
  reference_video_audio_codecs: ['aac'], reference_video_resolutions: ['480p'],
  reference_image_max_size_mb: 30, reference_video_max_size_mb: 200, reference_media_duration_min: 2,
  reference_media_ratio_min: 0.4, reference_media_ratio_max: 2.5, reference_media_side_min: 300,
  reference_media_side_max: 6000, reference_video_pixels_min: 409600, reference_video_pixels_max: 8295044,
  reference_video_fps_min: 24, reference_video_fps_max: 60,
} }

beforeEach(() => {
  vi.useFakeTimers(); vi.clearAllMocks(); sessionStorage.clear()
  vi.mocked(api.novelMeta).mockResolvedValue({ data: { id: 9, name: '状态回归', author: 'Agent 创建', created_at: '', updated_at: '' } } as never)
  vi.mocked(api.chapters).mockResolvedValue({ data: { items: [chapter], pagination: { page: 1, pages: 1 } } } as never)
  vi.mocked(api.videoGenerationModels).mockResolvedValue({ data: [] } as never)
  vi.mocked(api.workbenchBootstrap).mockResolvedValue({ data: { chapter, scenes: [structuredClone(scene)], assets: [], videos: { 109: [pending] } } } as never)
  vi.mocked(api.latestPromptBatch).mockResolvedValue({ data: null } as never)
  vi.mocked(api.latestVideoBatch).mockResolvedValue({ data: null } as never)
  vi.mocked(api.updateScene).mockReset()
  vi.mocked(api.scene).mockReset()
  vi.spyOn(exportApi, 'models').mockResolvedValue({ data: [] })
  vi.spyOn(agentApi, 'capabilities').mockResolvedValue({data: {models: [{id: 7, name: 'LLM', model: 'test', concurrency: 2}]}} as never)
})
afterEach(() => { wrappers.splice(0).forEach(wrapper => wrapper.unmount()); vi.useRealTimers(); vi.restoreAllMocks(); delete document.documentElement.dataset.appTheme })

async function render() {
  const router = createRouter({ history: createMemoryHistory(), routes: [
    { path: '/create/short-drama/storyboard/:projectId', component: ShortDramaStoryboardPage },
  ] })
  await router.push('/create/short-drama/storyboard/9?chapter=450'); await router.isReady()
  const wrapper = mount(ShortDramaStoryboardPage, { global: { plugins: [createPinia(), router], stubs: {
    ShortDramaWorkspaceShell: { template: '<div><slot name="header-end" /><slot /></div>' },
    DeferredVideoPlayer: { props: ['src'], template: '<video data-testid="preview" :src="src" />' },
  } } })
  wrappers.push(wrapper); await flushPromises()
  return { wrapper, router }
}

it.each(['light', 'dark'])('previews the generated blocking map from the general prompt in %s', async theme => {
  document.documentElement.dataset.appTheme = theme
  const url = '/api/scene/109/blocking-map.svg'
  const shot = { ...scene, prompt_params: { blocking_map: {} },
    blocking_reference: { type: 'image' as const, url, mention_url: 'novelvids:blocking-map',
      name: '空间定位图', rules: { general: { line: '{image} 是本镜的俯视定位图。', headings: [] } } } }
  vi.mocked(api.workbenchBootstrap).mockResolvedValue({ data: { chapter, scenes: [shot], assets: [], videos: {} } } as never)
  const fetchMap = vi.spyOn(downloads, 'fetchFileBlob').mockResolvedValue(new Blob(['<svg/>'], { type: 'image/svg+xml' }))
  vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:map')
  vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {})
  const { wrapper } = await render()
  const editor = wrapper.getComponent(ScenePromptEditor)
  const mention = editor.get('[data-mention-kind="image"]')
  expect(mention.text()).toBe('空间定位图')
  expect(mention.attributes('role')).toBe('button')
  expect(mention.get('img').attributes('src')).toBe('blob:map')
  expect(fetchMap).toHaveBeenCalledExactlyOnceWith(url, expect.any(Object))
  await mention.trigger('click')
  expect(editor.getComponent(ImageLightbox).props()).toMatchObject({ open: true, src: 'blob:map', alt: '空间定位图' })
  expect(editor.emitted('update:modelValue')).toBeUndefined()
})

it.each([false, true])('hands every selected scene to one persistent batch (continuity=%s)', async continuity => {
  vi.mocked(api.videoGenerationModels).mockResolvedValue({ data: [model] } as never)
  const shots = Array.from({ length: 5 }, (_, i) => ({ ...scene, id: 109 + i, sequence: i + 1, metadata: {} }))
  vi.mocked(api.workbenchBootstrap).mockResolvedValue({ data: { chapter, scenes: shots, assets: [], videos: {} } } as never)
  vi.mocked(api.updateScene).mockImplementation(async (id, update) => ({ data: { ...shots.find(shot => shot.id === id), ...update } }) as never)
  vi.mocked(api.generateVideoBatch).mockResolvedValue({ data: { id: 'batch-1', status: 6 } } as never)
  vi.mocked(api.task).mockResolvedValue({ data: { id: 'batch-1', status: 3 } } as never)
  const { wrapper } = await render()
  wrapper.getComponent(ShortDramaBatchVideoDialog).vm.$emit('generate', {
    sceneIds: shots.map(shot => shot.id), modelConfigId: 11, resolution: '480p', aspectRatio: '16:9', returnLastFrame: continuity,
  })
  await flushPromises()
  expect(api.generateVideoBatch).toHaveBeenCalledTimes(1)
  expect(vi.mocked(api.generateVideoBatch).mock.calls[0]![0].map(item => item.scene_id)).toEqual([109, 110, 111, 112, 113])
  expect(vi.mocked(api.generateVideoBatch).mock.calls[0]![0].every(item => item.return_last_frame === continuity)).toBe(true)
  expect(api.generateVideo).not.toHaveBeenCalled()
})

it.each(['light', 'dark'])('restores an existing batch after opening the page in %s without resubmitting', async theme => {
  document.documentElement.dataset.appTheme = theme
  vi.mocked(api.latestVideoBatch).mockResolvedValue({ data: { id: 'existing-batch', status: 2 } } as never)
  vi.mocked(api.task).mockResolvedValue({ data: { id: 'existing-batch', status: 2 } } as never)
  const { wrapper } = await render()
  expect(api.task).toHaveBeenCalledWith('existing-batch', expect.any(AbortSignal))
  expect(wrapper.text()).toContain('批量生成中')
  expect(api.generateVideo).not.toHaveBeenCalled()
  expect(api.generateVideoBatch).not.toHaveBeenCalled()
})

it('inherits project defaults for fresh chapters while respecting explicitly saved shot overrides', async () => {
  const defaults = { model_config_id: 11, resolution: '480p', aspect_ratio: '16:9', return_last_frame: true,
    auto_enhancement: { model_config_id: 8, resolution: '1080p' as const } }
  vi.mocked(api.novelMeta).mockResolvedValue({ data: { id: 9, name: 'Defaults', video_model_config_id: 11,
    video_generation_defaults: defaults, created_at: '', updated_at: '' } } as never)
  vi.mocked(api.videoGenerationModels).mockResolvedValue({ code: 0, message: '', data: [model] })
  vi.mocked(exportApi.models).mockResolvedValue({ data: [{ id: 8, name: 'HD', resolutions: [{ value: '1080p', short_side: 1080 }] }] })
  const override = { ...scene, id: 110, sequence: 2, metadata: { return_last_frame: false, auto_enhancement: null } }
  vi.mocked(api.workbenchBootstrap).mockResolvedValue({ data: { chapter, scenes: [scene, override], assets: [], videos: { 109: [completed], 110: [] } } } as never)
  const { wrapper } = await render()
  const pickers = wrapper.findAllComponents(SceneVideoParameterPicker)
  expect(pickers[0]!.props()).toMatchObject({ returnLastFrame: true, resolution: '480p', aspectRatio: '16:9', autoEnhancement: defaults.auto_enhancement })
  expect(pickers[1]!.props()).toMatchObject({ returnLastFrame: false, autoEnhancement: null })
  expect(wrapper.text()).toContain('→ 1080P')
})

it('applies bulk settings through the dedicated endpoint and never generates on save', async () => {
  vi.mocked(api.videoGenerationModels).mockResolvedValue({ code: 0, message: '', data: [model] })
  vi.mocked(api.workbenchBootstrap).mockResolvedValue({ data: { chapter, scenes: [scene], assets: [], videos: { 109: [completed] } } } as never)
  const settings = { model_config_id: 11, resolution: '480p', aspect_ratio: '16:9', return_last_frame: true, auto_enhancement: null }
  vi.mocked(api.applyVideoDefaults).mockResolvedValue({ code: 0, message: '', data: { settings, scene_count: 1, remembered: true } })
  const { wrapper } = await render()
  await wrapper.findAll('button').find(button => button.text() === '批量参数')!.trigger('click')
  const dialog = wrapper.getComponent(ShortDramaBatchVideoDialog)
  expect(dialog.props('parametersOnly')).toBe(true)
  expect(wrapper.find('.chapter-actions .chapter-model-select').exists()).toBe(false)
  expect(dialog.props('models')).toEqual([model])
  dialog.vm.$emit('applyDefaults', settings, true); await flushPromises()
  expect(api.applyVideoDefaults).toHaveBeenCalledExactlyOnceWith(9, 450, settings, true)
  expect(api.generateVideo).not.toHaveBeenCalled()
  expect(wrapper.getComponent(SceneVideoParameterPicker).props('returnLastFrame')).toBe(true)
})

it('restores a chapter-only model selection instead of another chapter project default', async () => {
  const defaultModel = { ...model, config_id: 12, name: 'Project default model' }
  vi.mocked(api.novelMeta).mockResolvedValue({ data: { id: 9, name: 'Chapter overrides', video_model_config_id: 12,
    created_at: '', updated_at: '' } } as never)
  vi.mocked(api.videoGenerationModels).mockResolvedValue({ code: 0, message: '', data: [defaultModel, model] })
  vi.mocked(api.workbenchBootstrap).mockResolvedValue({ data: { chapter, scenes: [{ ...scene, metadata: { video_model_config_id: 11 } }],
    assets: [], videos: { 109: [completed] } } } as never)
  const { wrapper } = await render()
  expect(wrapper.getComponent(SceneVideoParameterPicker).props('model')?.config_id).toBe(11)
})

it('continues polling through automatic enhancement and selects the finished HD result without a page refresh', async () => {
  const source = { ...completed, metadata: { auto_enhancement: { stage: 'enhancing' } } }
  vi.mocked(api.workbenchBootstrap).mockResolvedValue({ data: { chapter, scenes: [scene], assets: [], videos: { 109: [source] } } } as never)
  vi.mocked(api.queryVideo).mockResolvedValueOnce({ data: source } as never).mockResolvedValue({ data: { ...completed,
    metadata: { auto_enhancement: { stage: 'completed', result_video_id: 38, applied_to_scene: true } } } } as never)
  vi.mocked(api.videoGenerationHistory).mockResolvedValue({ code: 0, message: '', data: [{ ...completed, id: 38, url: '/media/hd.mp4' }, source] })
  vi.mocked(api.scene).mockResolvedValue({ code: 0, message: '', data: { ...scene, metadata: { current_video_id: 38 } } })
  const { wrapper } = await render()
  expect(wrapper.text()).toContain('正在自动高清化')
  await vi.advanceTimersByTimeAsync(4000); await flushPromises()
  expect(wrapper.get('[data-testid="preview"]').attributes('src')).toBe('/media/hd.mp4')
  expect(api.generateVideo).not.toHaveBeenCalled()
})

it.each(['light', 'dark'])('releases the batch generation slot while HD continues in %s mode', async theme => {
  document.documentElement.dataset.appTheme = theme
  const shots = [scene, { ...scene, id: 110, sequence: 2 }].map(shot => ({ ...shot, metadata: {} }))
  const auto = { model_config_id: 8, resolution: '1080p' as const }
  vi.mocked(api.videoGenerationModels).mockResolvedValue({ code: 0, message: '', data: [model] })
  vi.mocked(exportApi.models).mockResolvedValue({ data: [{ id: 8, name: 'HD', resolutions: [{ value: '1080p', short_side: 1080 }] }] })
  vi.mocked(api.workbenchBootstrap).mockResolvedValue({ data: { chapter, scenes: shots, assets: [], videos: {} } } as never)
  vi.mocked(api.updateScene).mockImplementation(async (id, update) => ({ data: { ...shots.find(shot => shot.id === id), ...update } }) as never)
  vi.mocked(api.generateVideoBatch).mockImplementation(async () => {
    vi.mocked(api.workbenchBootstrap).mockResolvedValue({ data: { chapter, scenes: shots, assets: [],
      videos: Object.fromEntries(shots.map(shot => [shot.id, [{ ...completed, id: shot.id, scene_id: shot.id,
        metadata: { auto_enhancement: { stage: 'enhancing' } } }]])) } } as never)
    return { data: { id: 'batch-hd', status: 6 } } as never
  })
  vi.mocked(api.task).mockResolvedValue({ data: { id: 'batch-hd', status: 3 } } as never)
  vi.mocked(api.queryVideo).mockImplementation(async videoId => ({ data: { ...completed, id: videoId, scene_id: videoId,
    metadata: { auto_enhancement: { stage: 'enhancing' } } } }) as never)
  const { wrapper } = await render()
  wrapper.getComponent(ShortDramaBatchVideoDialog).vm.$emit('generate', {
    sceneIds: shots.map(shot => shot.id), modelConfigId: model.config_id, resolution: '480p',
    aspectRatio: '16:9', returnLastFrame: false, autoEnhancement: auto,
  })
  await flushPromises()
  expect(vi.mocked(api.generateVideoBatch).mock.calls[0]![0].map(item => item.scene_id)).toEqual([109, 110])
  expect(api.generateVideo).not.toHaveBeenCalled()
  expect(wrapper.text()).toContain('正在自动高清化')
  // Both HD operations remain unfinished; polling must continue independently.
  const queries = vi.mocked(api.queryVideo).mock.calls.length
  await vi.advanceTimersByTimeAsync(4000)
  await flushPromises()
  expect(vi.mocked(api.queryVideo).mock.calls.length).toBeGreaterThan(queries)
  expect(api.generateVideoBatch).toHaveBeenCalledTimes(1)
})

it('resumes an existing task and displays a background completion without refreshing or generating', async () => {
  vi.mocked(api.queryVideo).mockResolvedValue({ data: completed } as never)
  const { wrapper } = await render()
  expect(api.queryVideo).toHaveBeenCalled()
  expect(wrapper.get('[data-testid="preview"]').attributes('src')).toBe('/media/finished.mp4')
  expect(wrapper.find('.preview-empty.is-running').exists()).toBe(false)
  expect(api.generateVideo).not.toHaveBeenCalled()
})

it('extracts an existing video tail and updates the next shot reference without refreshing or generating', async () => {
  const nextScene = { ...scene, id: 110, sequence: 2, prompt: '保留下一镜头的画面', metadata: {} }
  vi.mocked(api.workbenchBootstrap).mockResolvedValue({ data: { chapter, scenes: [structuredClone(scene), nextScene], assets: [], videos: { 109: [completed] } } } as never)
  vi.mocked(api.extractVideoLastFrame).mockResolvedValue({ data: { ...completed, metadata: {
    last_frame_url: '/media/tail.png', last_frame_source: 'ffmpeg', last_frame_injected_scene_id: 110,
    last_frame_reference: { type: 'image', url: '/media/tail.png', name: '本镜头尾帧.png' },
    last_frame_prompt_instruction: '【首帧衔接】\n首帧参考：@{参考图片:/media/tail.png}',
  } } } as never)
  const { wrapper } = await render()
  const trigger = wrapper.findAll('button').find(button => button.text().includes('提取尾帧'))!
  await trigger.trigger('click'); await flushPromises()
  expect(api.extractVideoLastFrame).toHaveBeenCalledWith(37)
  expect(wrapper.text()).toContain('下载尾帧')
  expect(wrapper.text()).toContain('保留下一镜头的画面')
  expect(wrapper.text()).toContain('首帧衔接')
  expect(wrapper.find('img[src="/media/tail.png"]').exists()).toBe(true)
  expect(api.generateVideo).not.toHaveBeenCalled()
})

it.each(['zh', 'en'])('saves the next shot against the injected server prompt while preserving local edits (%s)', async language => {
  vi.mocked(api.videoGenerationModels).mockResolvedValue({ data: [model] } as never)
  const instruction = language === 'zh' ? '【首帧衔接】\n首帧参考：@{参考图片:%2Fmedia%2Ftail.png}'
    : '[First-frame continuity]\nFirst-frame reference: @{参考图片:%2Fmedia%2Ftail.png}'
  const original = '【镜头描述】\n保留下一镜头的画面'
  const edited = '【镜头描述】\n用户正在修改的动作'
  const nextScene = { ...scene, id: 110, sequence: 2, prompt: original, metadata: {} }
  vi.mocked(api.workbenchBootstrap).mockResolvedValue({ data: { chapter, scenes: [structuredClone(scene), nextScene], assets: [], videos: { 109: [pending] } } } as never)
  vi.mocked(api.queryVideo).mockResolvedValueOnce({ data: pending } as never).mockResolvedValue({ data: {
    ...completed, metadata: { last_frame_injected_scene_id: 110, last_frame_prompt_instruction: instruction,
      last_frame_reference: { type: 'image', url: '/media/tail.png', name: '尾帧.png' } },
  } } as never)
  const serverPrompt = injectLastFrameContinuityInstruction(original, instruction)
  let storedPrompt: string | null = serverPrompt
  vi.mocked(api.updateScene).mockImplementation(async (_id, values, expected) => {
    if (expected !== storedPrompt) throw new ApiRequestError('提示词已被其他操作修改', 409, 200)
    storedPrompt = values.prompt ?? null
    return { data: { ...nextScene, ...values } } as never
  })
  vi.mocked(api.generateVideo).mockResolvedValue({ data: { ...completed, id: 38, scene_id: 110 } } as never)
  const { wrapper } = await render()
  wrapper.findAllComponents(ScenePromptEditor)[1]!.vm.$emit('update:modelValue', edited)
  await flushPromises()
  window.dispatchEvent(new Event('focus')); await flushPromises()
  const trigger = wrapper.get('#scene-110 button[aria-label="生成视频"]')
  await trigger.trigger('click'); await flushPromises()
  expect(api.updateScene).toHaveBeenCalledWith(110, expect.objectContaining({
    prompt: injectLastFrameContinuityInstruction(edited, instruction),
  }), serverPrompt)
  expect(api.generateVideo).toHaveBeenCalledTimes(1)
  expect(wrapper.text()).toContain('用户正在修改的动作')
  const saved = injectLastFrameContinuityInstruction(edited, instruction)
  wrapper.findAllComponents(ScenePromptEditor)[1]!.vm.$emit('update:modelValue', `${saved}\n继续调整`)
  await flushPromises(); await vi.advanceTimersByTimeAsync(600); await flushPromises()
  expect(api.updateScene).toHaveBeenLastCalledWith(110, expect.objectContaining({ prompt: `${saved}\n继续调整` }), saved)
  expect(api.generateVideo).toHaveBeenCalledTimes(1)
})

it.each([409, 500])('does not submit a paid generation when saving fails (%s)', async code => {
  vi.mocked(api.videoGenerationModels).mockResolvedValue({ data: [model] } as never)
  vi.mocked(api.workbenchBootstrap).mockResolvedValue({ data: { chapter, scenes: [structuredClone(scene)], assets: [], videos: {} } } as never)
  vi.mocked(api.updateScene).mockRejectedValue(new ApiRequestError('保存失败', code, 200))
  vi.mocked(api.scene).mockResolvedValue({ data: { ...scene, prompt: '【首帧衔接】\n首帧参考：@{参考图片:tail}\n\n其他用户修改的画面',
    metadata: { previous_scene_last_frame_prompt_instruction: '【首帧衔接】\n首帧参考：@{参考图片:tail}' } } } as never)
  const { wrapper } = await render()
  wrapper.findComponent(ScenePromptEditor).vm.$emit('update:modelValue', '本地修改要保留')
  await flushPromises()
  await wrapper.get('button[aria-label="生成视频"]').trigger('click'); await flushPromises()
  expect(api.generateVideo).not.toHaveBeenCalled()
  expect(api.updateScene).toHaveBeenCalledTimes(1)
  expect(wrapper.text()).toContain('本地修改要保留')
  expect(wrapper.find('.preview-empty.is-running').exists()).toBe(false)
})

it('reconciles only a known server continuity prefix on a save race, then submits the saved draft', async () => {
  vi.mocked(api.videoGenerationModels).mockResolvedValue({ data: [model] } as never)
  vi.mocked(api.workbenchBootstrap).mockResolvedValue({ data: { chapter, scenes: [structuredClone(scene)], assets: [], videos: {} } } as never)
  const instruction = '【首帧衔接】\n首帧参考：@{参考图片:%2Fmedia%2Ftail.png}'
  const remote: Scene = { ...scene, prompt: injectLastFrameContinuityInstruction(scene.prompt, instruction), metadata: {
    previous_scene_last_frame_prompt_instruction: instruction,
    video_reference_media: [{ type: 'image', url: '/media/tail.png', mention_url: '/media/tail.png', name: '尾帧.png' }],
  } }
  vi.mocked(api.scene).mockResolvedValue({ data: remote } as never)
  vi.mocked(api.updateScene).mockRejectedValueOnce(new ApiRequestError('提示词已被其他操作修改', 409, 200))
    .mockImplementation(async (_id, values) => ({ data: { ...remote, ...values } }) as never)
  vi.mocked(api.generateVideo).mockResolvedValue({ data: completed } as never)
  const { wrapper } = await render()
  wrapper.findComponent(ScenePromptEditor).vm.$emit('update:modelValue', '保留本地动作')
  await flushPromises()
  await wrapper.get('button[aria-label="生成视频"]').trigger('click'); await flushPromises()
  expect(api.updateScene).toHaveBeenCalledTimes(2)
  expect(api.updateScene).toHaveBeenLastCalledWith(109, expect.objectContaining({
    prompt: injectLastFrameContinuityInstruction('保留本地动作', instruction),
    metadata: expect.objectContaining({ video_reference_media: expect.arrayContaining([expect.objectContaining({ url: '/media/tail.png' })]) }),
  }), remote.prompt)
  expect(api.generateVideo).toHaveBeenCalledTimes(1)
})

it('stops after a second save conflict instead of retrying indefinitely or generating', async () => {
  vi.mocked(api.videoGenerationModels).mockResolvedValue({ data: [model] } as never)
  vi.mocked(api.workbenchBootstrap).mockResolvedValue({ data: { chapter, scenes: [structuredClone(scene)], assets: [], videos: {} } } as never)
  const instruction = '【首帧衔接】\n首帧参考：@{参考图片:%2Fmedia%2Ftail.png}'
  vi.mocked(api.scene).mockResolvedValue({ data: { ...scene, prompt: injectLastFrameContinuityInstruction(scene.prompt, instruction),
    metadata: { previous_scene_last_frame_prompt_instruction: instruction } } } as never)
  vi.mocked(api.updateScene).mockRejectedValue(new ApiRequestError('提示词再次被修改', 409, 200))
  const { wrapper } = await render()
  await wrapper.get('button[aria-label="生成视频"]').trigger('click'); await flushPromises()
  expect(api.updateScene).toHaveBeenCalledTimes(2)
  expect(api.generateVideo).not.toHaveBeenCalled()
  expect(wrapper.find('.preview-empty.is-running').exists()).toBe(false)
})

it.each(['light', 'dark'])('reconnects after a temporary failure and replaces the spinner in %s mode', async theme => {
  document.documentElement.dataset.appTheme = theme
  vi.mocked(api.queryVideo).mockRejectedValueOnce(new TypeError('Failed to fetch')).mockResolvedValue({ data: completed } as never)
  const { wrapper } = await render()
  expect(wrapper.text()).toContain('正在重新同步')
  await vi.advanceTimersByTimeAsync(4000); await flushPromises()
  expect(wrapper.get('[data-testid="preview"]').attributes('src')).toBe('/media/finished.mp4')
  expect(wrapper.text()).not.toContain('正在重新同步')
  expect(api.generateVideo).not.toHaveBeenCalled()
})

it('synchronizes immediately on window focus and stops requests after unmount', async () => {
  vi.mocked(api.queryVideo).mockResolvedValueOnce({ data: pending } as never).mockResolvedValue({ data: completed } as never)
  const { wrapper } = await render()
  window.dispatchEvent(new Event('focus')); await flushPromises()
  expect(wrapper.get('[data-testid="preview"]').attributes('src')).toBe('/media/finished.mp4')
  const calls = vi.mocked(api.queryVideo).mock.calls.length
  wrapper.unmount()
  await vi.advanceTimersByTimeAsync(60000)
  window.dispatchEvent(new Event('focus')); await flushPromises()
  expect(api.queryVideo).toHaveBeenCalledTimes(calls)
})

it('does not let an earlier processing response overwrite a completion obtained on focus', async () => {
  let finishEarlier: (value: unknown) => void = () => {}
  vi.mocked(api.queryVideo).mockImplementationOnce(() => new Promise(resolve => { finishEarlier = resolve as typeof finishEarlier }))
    .mockResolvedValue({ data: completed } as never)
  const { wrapper } = await render()
  window.dispatchEvent(new Event('focus')); await flushPromises()
  expect(wrapper.get('[data-testid="preview"]').attributes('src')).toBe('/media/finished.mp4')
  finishEarlier({ data: pending }); await flushPromises()
  expect(wrapper.get('[data-testid="preview"]').attributes('src')).toBe('/media/finished.mp4')
  await vi.advanceTimersByTimeAsync(8000)
  expect(api.queryVideo).toHaveBeenCalledTimes(2)
})

it('ignores a previous chapter response without resetting another chapter or its prompt', async () => {
  const nextChapter = { ...chapter, id: 451, number: 2, name: '第二章' }
  const nextScene = { ...scene, id: 110, chapter_id: 451, prompt: '第二章独立提示词', metadata: { current_video_id: 39 } }
  vi.mocked(api.chapters).mockResolvedValue({ data: { items: [chapter, nextChapter], pagination: { page: 1, pages: 1 } } } as never)
  vi.mocked(api.workbenchBootstrap).mockResolvedValueOnce({ data: { chapter, scenes: [structuredClone(scene)], assets: [], videos: { 109: [pending] } } } as never)
    .mockResolvedValue({ data: { chapter: nextChapter, scenes: [nextScene], assets: [], videos: { 110: [{ ...completed, id: 39, scene_id: 110, url: '/media/next-chapter.mp4' }] } } } as never)
  let finishEarlier: (value: unknown) => void = () => {}
  vi.mocked(api.queryVideo).mockImplementation(() => new Promise(resolve => { finishEarlier = resolve as typeof finishEarlier }))
  const { wrapper, router } = await render()
  await router.push('/create/short-drama/storyboard/9?chapter=451'); await flushPromises()
  finishEarlier({ data: completed }); await flushPromises()
  expect(wrapper.get('[data-testid="preview"]').attributes('src')).toBe('/media/next-chapter.mp4')
  expect(wrapper.text()).toContain('第二章独立提示词')
})

it.each([401, 403, 404])('does not endlessly retry an unavailable or inaccessible video (%s)', async code => {
  vi.mocked(api.queryVideo).mockRejectedValue(new ApiRequestError('无法读取当前视频', code, 200))
  const { wrapper } = await render()
  expect(wrapper.text()).toContain('无法读取当前视频')
  expect(wrapper.text()).toContain('视频状态暂未同步')
  expect(wrapper.find('.preview-empty.is-running').exists()).toBe(false)
  await vi.advanceTimersByTimeAsync(60000)
  expect(api.queryVideo).toHaveBeenCalledTimes(1)
  expect(api.generateVideo).not.toHaveBeenCalled()
})

it('retains the server submission time when polling returns only video status', async () => {
  vi.setSystemTime(new Date('2026-11-07T12:12:31Z'))
  const persisted = { ...pending, created_at: '2026-11-07T12:00:00Z' }
  vi.mocked(api.workbenchBootstrap).mockResolvedValue({ data: { chapter, scenes: [scene], assets: [], videos: { 109: [persisted] } } } as never)
  vi.mocked(api.queryVideo).mockResolvedValue({ data: { id: 37, scene_id: 109, status: 2, metadata: {} } } as never)
  const { wrapper } = await render()
  expect(wrapper.get('.video-generation-progress time').text()).toBe('12 分 31 秒')
  await vi.advanceTimersByTimeAsync(2000)
  expect(wrapper.get('.video-generation-progress time').text()).toBe('12 分 33 秒')
})

it.each(['light', 'dark'])('switches between edited general and model prompts at the generate button in %s', async theme => {
  document.documentElement.dataset.appTheme = theme
  vi.mocked(api.videoGenerationModels).mockResolvedValue({ data: [model] } as never)
  const shot = { ...scene, metadata: { work_package: { drafts: { general: scene.prompt, seedance_2: '已导入的专项稿' } } } }
  vi.mocked(api.workbenchBootstrap).mockResolvedValue({ data: { chapter, scenes: [shot], assets: [], videos: {} } } as never)
  vi.mocked(api.updateScene).mockImplementation(async (_, update) => ({ data: { ...shot, ...update } }) as never)
  const { wrapper } = await render()
  const toggle = wrapper.get('.prompt-actions .prompt-version-toggle')
  const editor = wrapper.getComponent(ScenePromptEditor)
  expect(toggle.element.nextElementSibling?.getAttribute('aria-label')).toBe('生成视频')
  expect(toggle.text()).toBe('使用优化稿')
  await toggle.trigger('click')
  expect(editor.props('modelValue')).toBe('已导入的专项稿')
  expect(toggle.text()).toBe('使用通用 Prompt')
  editor.vm.$emit('update:modelValue', '调整后的专项稿')
  await toggle.trigger('click')
  expect(editor.props('modelValue')).toBe(scene.prompt)
  await toggle.trigger('click')
  expect(editor.props('modelValue')).toBe('调整后的专项稿')
  await toggle.trigger('click')
  expect(api.optimizeScenePrompt).not.toHaveBeenCalled()
  editor.vm.$emit('update:modelValue', '从门外传来喊声')
  vi.mocked(api.optimizeScenePrompt).mockResolvedValue({data: {id: 'opt', status: 1}} as never)
  vi.mocked(api.task).mockResolvedValue({data: {status: 3, response_data: {scene_id: scene.id, model_type: model.model_type, prompt: '新专项稿'}}} as never)
  await toggle.trigger('click')
  await flushPromises()
  expect(api.optimizeScenePrompt).toHaveBeenCalledExactlyOnceWith(scene.id, expect.objectContaining({
    model_config_id: model.config_id, generic_prompt: '从门外传来喊声', duration: 6,
  }))
  expect(editor.props('modelValue')).toBe('新专项稿')
  await toggle.trigger('click')
  expect(editor.props('modelValue')).toBe('从门外传来喊声')
  expect(api.generateVideo).not.toHaveBeenCalled()
})

it('keeps the editor on the general prompt during optimization failure and after concurrent edits', async () => {
  vi.mocked(api.videoGenerationModels).mockResolvedValue({data: [model]} as never)
  vi.mocked(api.workbenchBootstrap).mockResolvedValue({data: {chapter, scenes: [scene], assets: [], videos: {}}} as never)
  vi.mocked(api.updateScene).mockResolvedValue({data: scene} as never)
  vi.mocked(api.optimizeScenePrompt).mockResolvedValue({data: {id: 'later', status: 1}} as never)
  vi.mocked(api.task).mockResolvedValueOnce({data: {status: 4, error_message: '优化失败'}} as never)
  const {wrapper} = await render()
  const toggle = wrapper.get('.prompt-version-toggle')
  await toggle.trigger('click')
  await flushPromises()
  expect(toggle.text()).toBe('模型 Skills 优化')
  const editor = wrapper.getComponent(ScenePromptEditor)
  expect(editor.props('modelValue')).toBe(scene.prompt)
  let finish!: () => void
  vi.mocked(api.task).mockImplementationOnce(() => new Promise(resolve => {
    finish = () => resolve({data: {status: 3, response_data: {scene_id: scene.id, model_type: model.model_type, prompt: '旧结果'}}} as never)
  }))
  await toggle.trigger('click')
  await flushPromises()
  expect(toggle.attributes('disabled')).toBeDefined()
  expect(toggle.text()).toBe('优化中')
  editor.vm.$emit('update:modelValue', '编辑期间的用户改稿')
  finish()
  await flushPromises()
  expect(editor.props('modelValue')).toBe('编辑期间的用户改稿')
  expect(toggle.attributes('aria-pressed')).toBe('false')
})

it.each(['light', 'dark'])('reuses a generated Seedance 2.5 prompt after switching to general and autosaving in %s', async theme => {
  document.documentElement.dataset.appTheme = theme
  const seedance = { ...model, model_type: 'seedance_2_5' as const }
  const shot = { ...scene, prompt: '【角色 / 道具 / 场景引用】\n@{苏玄#少年}站在@{墓牌}旁。\n',
    metadata: { storyboard_sheet: { image_url: '/media/sheet.png' } },
    storyboard_binding_rules: { general: { line: '{image} 参考构图。', headings: ['【角色 / 道具 / 场景引用】'] } },
    blocking_reference: { type: 'image' as const, url: '/media/map.png', mention_url: 'novelvids:blocking-map',
      name: '空间定位图', rules: { general: { line: '{image} 按图调度。', headings: ['空间关系：'] } } } }
  vi.mocked(api.videoGenerationModels).mockResolvedValue({ data: [seedance] } as never)
  vi.mocked(api.workbenchBootstrap).mockResolvedValue({ data: { chapter, scenes: [shot], assets: [], videos: {} } } as never)
  vi.mocked(api.updateScene).mockImplementation(async (_, update) => ({ data: JSON.parse(JSON.stringify({ ...shot, ...update })) }) as never)
  const optimized = '主体：@{苏玄#少年}站在@{墓牌}旁。镜头缓缓推进。'
  vi.mocked(api.optimizeScenePrompt).mockResolvedValue({ data: { id: 'optimized', status: 3,
    response_data: { scene_id: shot.id, model_type: seedance.model_type, prompt: optimized } } } as never)
  const { wrapper } = await render()
  const toggle = wrapper.get('.prompt-version-toggle')
  await toggle.trigger('click')
  await flushPromises()
  expect(wrapper.getComponent(ScenePromptEditor).props('modelValue')).toContain(optimized)
  await vi.advanceTimersByTimeAsync(1000)
  await flushPromises()
  await toggle.trigger('click')
  await vi.advanceTimersByTimeAsync(1000)
  await flushPromises()
  expect(toggle.text()).toBe('使用优化稿')
  await toggle.trigger('click')
  expect(toggle.text()).toBe('使用通用 Prompt')
  expect(toggle.attributes('aria-busy')).not.toBe('true')
  await flushPromises()
  expect(api.optimizeScenePrompt).toHaveBeenCalledOnce()
  expect(wrapper.getComponent(ScenePromptEditor).props('modelValue')).toContain(optimized)
  await toggle.trigger('click')
  wrapper.getComponent(ScenePromptEditor).vm.$emit('update:modelValue', '修改后的@{苏玄#少年}站在@{墓牌}旁。')
  await flushPromises()
  expect(toggle.text()).toBe('模型 Skills 优化')
  await toggle.trigger('click')
  await flushPromises()
  expect(api.optimizeScenePrompt).toHaveBeenCalledTimes(2)
})

it('waits for a local model choice when imported settings have no binding', async () => {
  vi.mocked(api.workbenchBootstrap).mockResolvedValue({data:{chapter,scenes:[{...scene,metadata:{}}],assets:[],videos:{}}} as never)
  vi.mocked(api.novelMeta).mockResolvedValue({data:{id:9,name:'导入项目',video_generation_defaults:{
    model_config_id:null,resolution:'480p',aspect_ratio:'16:9',return_last_frame:true}}} as never)
  vi.mocked(api.videoGenerationModels).mockResolvedValue({data:[model]} as never)
  const {wrapper} = await render()
  expect(wrapper.find('.chapter-model-select').exists()).toBe(false)
  expect(wrapper.get('.video-model-select button').text()).toContain('未选择视频模型')
  expect(wrapper.get('button[aria-label="生成视频"]').attributes('disabled')).toBeDefined()
  expect(api.generateVideo).not.toHaveBeenCalled()
})


it.each(['light', 'dark'])('queues the chapter once and restores its progress and saved prompts after reopening in %s', async theme => {
  document.documentElement.dataset.appTheme = theme
  const shots = [scene, {...scene, id: 110, sequence: 2}, {...scene, id: 111, sequence: 3,
    prompt: '保留已优化稿', metadata: {video_prompt_model: model.model_type}}, {...scene, id: 112, sequence: 4, prompt: ''}]
  vi.mocked(api.videoGenerationModels).mockResolvedValue({data: [model]} as never)
  vi.mocked(api.workbenchBootstrap).mockResolvedValue({data: {chapter, scenes: shots, assets: [], videos: {}}} as never)
  const running = {id: 'background', status: 2, request_params: {total: 2}}
  vi.mocked(api.optimizeChapterPrompts).mockResolvedValue({data: running} as never)
  vi.mocked(api.task).mockResolvedValue({data: running} as never)
  const first = await render()
  await first.wrapper.get('.batch-skills-optimize').trigger('click')
  await flushPromises()
  expect(api.optimizeChapterPrompts).toHaveBeenCalledExactlyOnceWith(chapter.id, [
    expect.objectContaining({scene_id: 109, generic_prompt: scene.prompt, model_config_id: model.config_id}),
    expect.objectContaining({scene_id: 110}),
  ])
  expect(first.wrapper.get('progress').attributes('max')).toBe('2')
  const refresh = new Event('studio-before-refresh', {cancelable: true})
  window.dispatchEvent(refresh)
  expect(refresh.defaultPrevented).toBe(false)
  first.wrapper.unmount()
  const partial = {...running, response_data: {total: 2, saved_scene_ids: [109], failed_scene_ids: []}}
  vi.mocked(api.latestPromptBatch).mockResolvedValue({data: partial} as never)
  vi.mocked(api.task).mockResolvedValue({data: partial} as never)
  vi.mocked(api.scene).mockResolvedValue({data: {...scene, prompt: '后台保存的专项稿', metadata: {
    generic_video_prompt: scene.prompt, video_prompt_model: model.model_type}}} as never)
  const second = await render()
  await flushPromises()
  expect(second.wrapper.get('progress').attributes('value')).toBe('1')
  expect(second.wrapper.getComponent(ScenePromptEditor).props('modelValue')).toContain('后台保存的专项稿')
  vi.mocked(api.task).mockResolvedValue({data: {...partial, status: 3,
    response_data: {...partial.response_data, failed_scene_ids: [110]}}} as never)
  await vi.advanceTimersByTimeAsync(2100); await flushPromises()
  expect(second.wrapper.get('.batch-skills-progress').text()).toContain('成功 1 镜，失败 1 镜')
  expect(api.optimizeChapterPrompts).toHaveBeenCalledOnce()
  await second.wrapper.get('.batch-skills-optimize').trigger('click')
  await flushPromises()
  expect(api.optimizeChapterPrompts).toHaveBeenLastCalledWith(chapter.id, [expect.objectContaining({scene_id: 110})])
  expect(api.optimizeScenePrompt).not.toHaveBeenCalled()
  expect(api.generateVideo).not.toHaveBeenCalled()
})

it.each(['light', 'dark'])('pauses rejected platform queries and retrieves the original video after reconnect in %s', async theme => {
  document.documentElement.dataset.appTheme = theme
  vi.mocked(api.queryVideo).mockRejectedValue(new ApiRequestError('请重新连接模型平台后刷新状态，原任务已保留，请勿重新生成。', 409, 200))
  const { wrapper } = await render()
  expect(wrapper.text()).toContain('请重新连接模型平台')
  expect(wrapper.text()).toContain('视频状态暂未同步')
  await vi.advanceTimersByTimeAsync(60000)
  expect(api.queryVideo).toHaveBeenCalledTimes(1)
  vi.mocked(api.queryVideo).mockResolvedValue({ data: completed } as never)
  await wrapper.get('[aria-label="刷新视频状态"]').trigger('click')
  await flushPromises()
  expect(wrapper.get('[data-testid="preview"]').attributes('src')).toBe(completed.url)
  expect(vi.mocked(api.queryVideo).mock.calls.every(([id]) => id === pending.id)).toBe(true)
  expect(api.generateVideo).not.toHaveBeenCalled()
})

it.each(['light', 'dark'] as const)('updates total video duration when segment durations change in 1.5, 1.0, or optimized prompts and strips legacy 1.0 trailing total duration (%s)', async theme => {
  document.documentElement.dataset.appTheme = theme
  const seedance = {
    ...model,
    capabilities: { ...model.capabilities, duration_min: 4, duration_max: 30 },
  }
  const scene15 = {
    ...scene,
    id: 201,
    sequence: 1,
    duration: 26,
    prompt: [
      '镜号：1 | 场次：夜晚 | 内殿 | @{镜头时长:22.5s} | 中景 | 平视 | 固定 | 前段动作 | 备注：无',
      '镜号：2 | 场次：夜晚 | 内殿 | @{镜头时长:3.5s} | 近景 | 平视 | 固定 | 推门离开 | 备注：无',
    ].join('\n'),
    metadata: { video_model_config_id: seedance.config_id, video_prompt_model: seedance.model_type },
  }
  const scene10Legacy = {
    ...scene,
    id: 202,
    sequence: 2,
    duration: 6,
    prompt: [
      '【镜头描述】',
      '【镜头1 · @{镜头时长:2s} · 近景 · 开盒】',
      '时间范围：0s-2s',
      '【镜头2 · @{镜头时长:4s} · 中景 · 转身】',
      '时间范围：2s-6s',
      '',
      '总时长：@{镜头时长:6s}',
    ].join('\n'),
    metadata: { video_model_config_id: seedance.config_id },
  }

  vi.mocked(api.videoGenerationModels).mockResolvedValue({ data: [seedance] } as never)
  vi.mocked(api.workbenchBootstrap).mockResolvedValue({
    data: { chapter, scenes: [scene15, scene10Legacy], assets: [], videos: {} },
  } as never)
  vi.mocked(api.updateScene).mockImplementation(async (id, update) => ({
    data: JSON.parse(JSON.stringify({ ...(id === 201 ? scene15 : scene10Legacy), ...update })),
  }) as never)

  const { wrapper } = await render()
  const editors = wrapper.findAllComponents(ScenePromptEditor)
  expect(editors).toHaveLength(2)

  // Legacy 1.0 trailing 总时长 line is stripped immediately on load
  expect(editors[1]!.props('modelValue')).not.toContain('总时长：')

  // Editing 1.5 segment 3.5s -> 5.5s (even when video_prompt_model is set) updates total 26s -> 28s
  editors[0]!.vm.$emit('update:modelValue', [
    '镜号：1 | 场次：夜晚 | 内殿 | @{镜头时长:22.5s} | 中景 | 平视 | 固定 | 前段动作 | 备注：无',
    '镜号：2 | 场次：夜晚 | 内殿 | @{镜头时长:5.5s} | 近景 | 平视 | 固定 | 推门离开 | 备注：无',
  ].join('\n'))
  await flushPromises()
  expect(wrapper.text()).toContain('28秒')

  // Editing 1.0 segment 2s -> 5s updates total 6s -> 9s and syncs 时间范围
  editors[1]!.vm.$emit('update:modelValue', [
    '【镜头描述】',
    '【镜头1 · @{镜头时长:5s} · 近景 · 开盒】',
    '时间范围：0s-2s',
    '【镜头2 · @{镜头时长:4s} · 中景 · 转身】',
    '时间范围：2s-6s',
  ].join('\n'))
  await flushPromises()
  expect(wrapper.text()).toContain('9秒')
  expect(editors[1]!.props('modelValue')).toContain('时间范围：0s-5s')
  expect(editors[1]!.props('modelValue')).toContain('时间范围：5s-9s')
})

it('bidirectionally moves the previous shot tail frame between reference bar and keyframes firstFrameUrl across repeated toggles', async () => {
  vi.mocked(api.videoGenerationModels).mockResolvedValue({ data: [model] } as never)
  const tailReference = {
    type: 'image' as const,
    url: '/media/videos/last-frames/last-frame-37.png',
    name: '分镜1生成尾帧.png',
    source: 'previous_scene_last_frame',
    source_scene_id: 109,
    source_video_id: 37,
  }
  const userPropReference = {
    type: 'image' as const,
    url: '/media/prop-sword.png',
    name: '佩剑参考.png',
  }
  const continuityPrefix = '【首帧衔接】\n首帧参考：@{参考图片:%2Fmedia%2Fvideos%2Flast-frames%2Flast-frame-37.png}'
  const shot1Video = {
    ...completed,
    metadata: {
      last_frame_url: '/media/videos/last-frames/last-frame-37.png',
      last_frame_source: 'ffmpeg',
      last_frame_injected_scene_id: 110,
      last_frame_reference: tailReference,
      last_frame_prompt_instruction: continuityPrefix,
    },
  }
  const shot2: Scene = {
    ...scene,
    id: 110,
    sequence: 2,
    prompt: `${continuityPrefix}\n\n人物拔剑转身`,
    metadata: {
      video_generation_mode: 'reference',
      video_reference_media: [tailReference, userPropReference],
      previous_scene_last_frame_reference: tailReference,
      previous_scene_last_frame_prompt_instruction: continuityPrefix,
    },
  }
  let storedShot2 = structuredClone(shot2)
  vi.mocked(api.workbenchBootstrap).mockResolvedValue({
    data: { chapter, scenes: [structuredClone(scene), storedShot2], assets: [], videos: { 109: [shot1Video], 110: [] } },
  } as never)
  vi.mocked(api.updateScene).mockImplementation(async (_id, update) => {
    storedShot2 = JSON.parse(JSON.stringify({ ...storedShot2, ...update }))
    return { data: storedShot2 } as never
  })

  const { wrapper } = await render()
  const shot2El = () => wrapper.get('#scene-110')
  const clickMode = async (label: string) => {
    const btn = shot2El().findAll('.shot-editor-heading nav button').find(item => item.text().includes(label))!
    await btn.trigger('click')
    await flushPromises()
  }

  // Initially in 全能参考: tail frame is in top reference bar, prompt has 【首帧衔接】
  expect(shot2El().find('.keyframe-inputs').exists()).toBe(false)
  expect(shot2El().find('img[src="/media/videos/last-frames/last-frame-37.png"]').exists()).toBe(true)
  expect(wrapper.findAllComponents(ScenePromptEditor)[1]!.props('modelValue')).toContain('【首帧衔接】')

  // 1) Switch 全能参考 -> 首尾帧: tail frame jumps into 首帧, leaves top reference bar, strips 【首帧衔接】
  await clickMode('首尾帧生视频')
  expect(shot2El().find('.keyframe-inputs img[src="/media/videos/last-frames/last-frame-37.png"]').exists()).toBe(true)
  expect(shot2El().find('.keyframe-inputs').text()).toContain('首帧 · 上镜尾帧')
  expect(storedShot2.metadata?.video_generation_mode).toBe('keyframes')
  expect(storedShot2.metadata?.first_frame_url).toBe('/media/videos/last-frames/last-frame-37.png')
  expect(storedShot2.metadata?.first_frame_source).toBe('previous_scene_last_frame')
  expect(storedShot2.metadata?.video_reference_media).toEqual([userPropReference])
  expect(wrapper.findAllComponents(ScenePromptEditor)[1]!.props('modelValue')).toBe('人物拔剑转身')

  // 2) Switch 首尾帧 -> 全能参考: tail frame returns to top reference bar, clears 首帧, restores 【首帧衔接】
  await clickMode('全能参考生视频')
  expect(shot2El().find('.keyframe-inputs').exists()).toBe(false)
  expect(shot2El().find('img[src="/media/videos/last-frames/last-frame-37.png"]').exists()).toBe(true)
  expect(storedShot2.metadata?.video_generation_mode).toBe('reference')
  expect(storedShot2.metadata?.first_frame_url).toBeUndefined()
  expect((storedShot2.metadata?.video_reference_media as Array<{ url: string }>).map(item => item.url)).toEqual([
    '/media/videos/last-frames/last-frame-37.png',
    '/media/prop-sword.png',
  ])
  expect(wrapper.findAllComponents(ScenePromptEditor)[1]!.props('modelValue')).toBe(`${continuityPrefix}\n\n人物拔剑转身`)

  // 3) Switch 全能参考 -> 首尾帧 a second time: still seamless without duplicates
  await clickMode('首尾帧生视频')
  expect(storedShot2.metadata?.first_frame_url).toBe('/media/videos/last-frames/last-frame-37.png')
  expect(storedShot2.metadata?.video_reference_media).toEqual([userPropReference])
  expect(wrapper.findAllComponents(ScenePromptEditor)[1]!.props('modelValue')).toBe('人物拔剑转身')
})

it('injects an extracted tail frame directly into next shot firstFrameUrl when next shot is already in keyframes mode', async () => {
  vi.mocked(api.videoGenerationModels).mockResolvedValue({ data: [model] } as never)
  const nextKeyframesScene: Scene = {
    ...scene,
    id: 110,
    sequence: 2,
    prompt: '下一镜已经在首尾帧模式',
    metadata: { video_generation_mode: 'keyframes', last_frame_url: '/media/end-2.png' },
  }
  vi.mocked(api.workbenchBootstrap).mockResolvedValue({
    data: { chapter, scenes: [structuredClone(scene), nextKeyframesScene], assets: [], videos: { 109: [completed], 110: [] } },
  } as never)
  vi.mocked(api.extractVideoLastFrame).mockResolvedValue({
    data: {
      ...completed,
      metadata: {
        last_frame_url: '/media/tail-direct.png',
        last_frame_source: 'ffmpeg',
        last_frame_injected_scene_id: 110,
        last_frame_reference: {
          type: 'image',
          url: '/media/tail-direct.png',
          name: '分镜1生成尾帧.png',
          source: 'previous_scene_last_frame',
          source_scene_id: 109,
          source_video_id: 37,
        },
        last_frame_prompt_instruction: '【首帧衔接】\n首帧参考：@{参考图片:%2Fmedia%2Ftail-direct.png}',
      },
    },
  } as never)

  const { wrapper } = await render()
  const extractBtn = wrapper.findAll('button').find(button => button.text().includes('提取尾帧'))!
  await extractBtn.trigger('click')
  await flushPromises()

  const shot2El = wrapper.get('#scene-110')
  expect(shot2El.find('.keyframe-inputs img[src="/media/tail-direct.png"]').exists()).toBe(true)
  expect(shot2El.find('.keyframe-inputs').text()).toContain('首帧 · 上镜尾帧')
  expect(wrapper.findAllComponents(ScenePromptEditor)[1]!.props('modelValue')).toBe('下一镜已经在首尾帧模式')
})

it.each(['light', 'dark'])('keeps generating available while the previous video is still running (%s)', async theme => {
  document.documentElement.dataset.appTheme = theme
  vi.mocked(api.videoGenerationModels).mockResolvedValue({ data: [model] } as never)
  vi.mocked(api.updateScene).mockImplementation(async (_, update) => ({ data: { ...scene, ...update } }) as never)
  vi.mocked(api.queryVideo).mockImplementation(async videoId => ({ data: { ...pending, id: videoId } }) as never)
  vi.mocked(api.generateVideo).mockResolvedValue({ data: { ...pending, id: 38 } } as never)
  const { wrapper } = await render()

  const button = wrapper.get('button[aria-label="生成视频"]')
  expect(wrapper.text()).toContain('视频生成中')
  expect(button.attributes('disabled')).toBeUndefined()
  expect(button.attributes('aria-busy')).toBeUndefined()
  expect(wrapper.getComponent(ShortDramaBatchVideoDialog).props('scenes')[0].disabled).toBe(false)

  await button.trigger('click'); await flushPromises()

  expect(api.generateVideo).toHaveBeenCalledTimes(1)
  expect(wrapper.findAll('.video-history__version')).toHaveLength(2)
  expect(wrapper.get('button[aria-label="生成视频"]').attributes('disabled')).toBeUndefined()
})

it('locks the generate button only while the new submission request is in flight', async () => {
  vi.mocked(api.videoGenerationModels).mockResolvedValue({ data: [model] } as never)
  vi.mocked(api.updateScene).mockImplementation(async (_, update) => ({ data: { ...scene, ...update } }) as never)
  vi.mocked(api.queryVideo).mockImplementation(async videoId => ({ data: { ...pending, id: videoId } }) as never)
  let resolveGenerate!: (value: unknown) => void
  vi.mocked(api.generateVideo).mockImplementationOnce(() => new Promise(resolve => { resolveGenerate = resolve }) as never)
  const { wrapper } = await render()

  await wrapper.get('button[aria-label="生成视频"]').trigger('click'); await flushPromises()
  expect(wrapper.get('button[aria-label="生成视频"]').attributes('disabled')).toBeDefined()
  expect(wrapper.get('button[aria-label="生成视频"]').text()).toContain('提交中')

  resolveGenerate({ data: { ...pending, id: 38 } }); await flushPromises()
  expect(wrapper.get('button[aria-label="生成视频"]').attributes('disabled')).toBeUndefined()
  expect(wrapper.get('button[aria-label="生成视频"]').text()).not.toContain('提交中')
})

it('polls video status every 3 seconds and renders live CatAPI progress percentage and progressbar', async () => {
  vi.mocked(api.queryVideo)
    .mockResolvedValueOnce({ data: { ...pending, status: 2, progress: 30 } } as never)
    .mockResolvedValueOnce({ data: { ...pending, status: 2, progress: 75 } } as never)
    .mockResolvedValue({ data: completed } as never)
  const { wrapper } = await render()
  await flushPromises()

  expect(api.queryVideo).toHaveBeenCalledTimes(1)
  expect(wrapper.get('[role="progressbar"]').attributes('aria-valuenow')).toBe('30')
  expect(wrapper.text()).toContain('30%')
  expect(wrapper.get('.video-history__label').text()).toContain('30%')

  await vi.advanceTimersByTimeAsync(3000)
  await flushPromises()
  expect(api.queryVideo).toHaveBeenCalledTimes(2)
  expect(wrapper.get('[role="progressbar"]').attributes('aria-valuenow')).toBe('75')
  expect(wrapper.text()).toContain('75%')

  await vi.advanceTimersByTimeAsync(3000)
  await flushPromises()
  expect(api.queryVideo).toHaveBeenCalledTimes(3)
  expect(wrapper.get('[data-testid="preview"]').attributes('src')).toBe('/media/finished.mp4')
})

it('saves prompt edits only on demand when this browser turns storyboard autosave off', async () => {
  localStorage.setItem('storyboard-scene-autosave', 'off')
  vi.mocked(api.updateScene).mockImplementation(async (_id, update) => ({ data: { ...scene, ...update } }) as never)
  const { wrapper } = await render()
  try {
    wrapper.getComponent(ScenePromptEditor).vm.$emit('update:modelValue', '人物向前走，然后停下')
    await flushPromises(); await vi.advanceTimersByTimeAsync(1000); await flushPromises()
    expect(api.updateScene).not.toHaveBeenCalled()
    const save = wrapper.get('.prompt-actions .prompt-manual-save')
    expect(save.text()).toBe('保存')
    await save.trigger('click'); await flushPromises()
    expect(api.updateScene).toHaveBeenCalledTimes(1)
    expect(vi.mocked(api.updateScene).mock.calls[0]![1]).toMatchObject({ prompt: '人物向前走，然后停下' })
    expect(wrapper.find('.prompt-manual-save').exists()).toBe(false)
    expect(wrapper.getComponent(ShortDramaBatchVideoDialog).props('autoSave')).toBe(false)
  } finally {
    localStorage.removeItem('storyboard-scene-autosave')
  }
})

it('autosaves prompt edits after a short pause and hides the manual save button by default', async () => {
  vi.mocked(api.updateScene).mockImplementation(async (_id, update) => ({ data: { ...scene, ...update } }) as never)
  const { wrapper } = await render()
  wrapper.getComponent(ScenePromptEditor).vm.$emit('update:modelValue', '人物向前走，然后停下')
  await flushPromises()
  expect(wrapper.find('.prompt-manual-save').exists()).toBe(false)
  await vi.advanceTimersByTimeAsync(700); await flushPromises()
  expect(api.updateScene).toHaveBeenCalledTimes(1)
  expect(vi.mocked(api.updateScene).mock.calls[0]![1]).toMatchObject({ prompt: '人物向前走，然后停下' })
})
