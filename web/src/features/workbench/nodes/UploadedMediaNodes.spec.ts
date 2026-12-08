import { createPinia, setActivePinia } from 'pinia'
import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import { api } from '@/api'
import { SHEET_ID } from '@/shared/storyboardSheetReference'
import {
  createWorkbenchPromptActionRegistry,
  workbenchPromptActionRegistryKey,
} from '../prompt/promptActionRegistry'
import { promptEditorForNode } from '../prompt/promptEditor'
import { useWorkbenchStore } from '../store/workbenchStore'
import AudioMediaNode from './AudioMediaNode.vue'
import ImageMediaNode from './ImageMediaNode.vue'
import VideoMediaNode from './VideoMediaNode.vue'

afterEach(() => vi.restoreAllMocks())

const nodeFrameStub = {
  props: ['data'],
  template: '<section :data-borderless="String(data.borderless_media)" :data-floating-header="String(data.floating_header)" :data-body-flush="String(data.body_flush)"><slot name="meta" /><slot name="toolbar-actions" /><slot /></section>',
}
const common = {
  id: 'media-1',
  type: 'image_media',
  selected: false,
  dragging: false,
  connectable: true,
  positionAbsoluteX: 0,
  positionAbsoluteY: 0,
  zIndex: 1,
  isValidTargetPos: false,
  isValidSourcePos: false,
}

function mountNode(component: typeof ImageMediaNode, data: Record<string, unknown>) {
  return mount(component, {
    props: { ...common, data } as never,
    global: {
      plugins: [createPinia()],
      stubs: {
        WorkbenchNodeFrame: nodeFrameStub,
        WorkbenchAudioMedia: { template: '<div data-audio-media />' },
      },
    },
  })
}

it('renders an uploaded image preview and exact replacement accept list', () => {
  const wrapper = mountNode(ImageMediaNode, {
    title: 'photo',
    url: '/media/photo.png',
    originalFilename: 'photo.png',
    width: 320,
    height: 180,
  })

  expect(wrapper.get('section').attributes()).toMatchObject({
    'data-borderless': 'true',
    'data-floating-header': 'true',
    'data-body-flush': 'true',
  })
  expect(wrapper.get('img').attributes()).toMatchObject({ src: '/media/photo.png', alt: 'photo预览' })
  expect(wrapper.text()).toContain('320 × 180')
  expect(wrapper.get('input[type="file"]').attributes()).toMatchObject({
    accept: 'image/png,image/jpeg,image/webp',
    'aria-label': '上传资产图片',
  })
})

it('renders uploaded video and audio replacement controls', () => {
  const video = mountNode(VideoMediaNode as typeof ImageMediaNode, {
    title: 'clip',
    url: '/media/clip.mp4',
    poster_url: '/media/clip.webp',
    durationSeconds: 1,
  })
  const audio = mountNode(AudioMediaNode as typeof ImageMediaNode, {
    title: 'voice',
    url: '/media/voice.mp3',
    durationSeconds: 1,
  })

  expect(video.get('section').attributes()).toMatchObject({
    'data-borderless': 'true',
    'data-floating-header': 'true',
    'data-body-flush': 'true',
  })
  expect(video.get('img').attributes('src')).toBe('/media/clip.webp')
  expect(video.find('video').exists()).toBe(false)
  expect(video.find('button[aria-label="播放clip"]').exists()).toBe(true)
  expect(video.get('input[type="file"]').attributes('accept')).toBe('video/mp4,video/webm,video/quicktime')
  expect(audio.find('[data-audio-media]').exists()).toBe(true)
  expect(audio.get('input[type="file"]').attributes('accept')).toBe('audio/mpeg,audio/wav,audio/mp4,audio/webm')
})

it('attaches a prompt editor only to materialized storyboard sheet image nodes and submits regenerate vs edit', async () => {
  const uploadedNode = {
    id: 1, key: 'media-1', kind: 'image_media', title: 'photo', status: 'ready',
    position: { x: 0, y: 0 }, data: { url: '/media/photo.png' }, handles: {},
  } as never
  const sheetNode = {
    id: 2, key: 'scene-ref-sheet-7', kind: 'image_media', title: '逐镜线稿故事版', status: 'ready',
    position: { x: 0, y: 0 },
    data: { url: '/media/sheet.png', auto_scene_reference: true, mention_url: SHEET_ID, scene_id: 7 },
    handles: {},
  } as never
  expect(promptEditorForNode(uploadedNode, [])).toBeNull()
  const config = promptEditorForNode(sheetNode, [])
  expect(config?.editorKey).toBe('storyboard_sheet_prompt')

  const pinia = createPinia()
  setActivePinia(pinia)
  const store = useWorkbenchStore()
  const rebuildSpy = vi.spyOn(store, 'rebuildGraph').mockImplementation(() => {})
  store.imageModelOptions = [
    {
      config_id: 11, name: 'GPT-image', provider: 'openai', model: 'gpt-image-2',
      model_type: 'gpt_image_2', capabilities: { max_reference_images: 4, supported_aspect_ratios: ['16:9'], supports_custom_size: false, default_parameters: {} },
    },
  ] as never
  store.assets = [
    {
      id: 101, novel_id: 1, asset_type: 'character', canonical_name: '王叔',
      aliases: [], base_traits: '中年矿工', description: '矿工', main_image: '/media/wangshu.png',
    },
    {
      id: 102, novel_id: 1, asset_type: 'character', canonical_name: '杨凌',
      aliases: [], base_traits: '青年矿工', description: '矿工', main_image: '/media/yangling.png',
    },
  ] as never
  store.nodes = [
    {
      id: 101, key: 'asset-101', kind: 'asset', title: '王叔', status: 'ready',
      position: { x: 0, y: 0 }, data: { asset: store.assets[0] }, handles: {},
    },
  ] as never
  store.edges = [
    {
      id: 1, key: 'edge-101', type: 'asset_reference', source: 'asset-101', target: 'shot-7', orderIndex: 0,
    },
  ] as never
  store.scenes = [
    {
      id: 7, chapter_id: 1, sequence: 2, description: '矿场戏', prompt: '原视频',
      duration: 5, status: 0, prompt_status: 'ready', videos: [], metadata: { storyboard_sheet: { image_url: '/media/sheet.png', status: 'completed' } },
    } as never,
  ]

  vi.spyOn(api, 'storyboardSheetHistory').mockResolvedValue({
    data: {
      scene_id: 7, revision: 'rev-1', model_config_id: 11,
      current_prompt: '@{王叔}看向@{杨凌}', current_image_url: '/media/sheet.png', items: [],
    },
  } as never)
  const genSpy = vi.spyOn(api, 'generateStoryboardSheet').mockResolvedValue({ data: { id: 'task-gen' } } as never)
  const editSpy = vi.spyOn(api, 'editStoryboardSheet').mockResolvedValue({ data: { id: 'task-edit' } } as never)
  vi.spyOn(api, 'task').mockResolvedValue({ data: { id: 'task-any', status: 3, response_data: { saved: true }, request_params: {} } } as never)
  const updatedScene = {
    ...store.scenes[0],
    metadata: { storyboard_sheet: { image_url: '/media/sheet-v2.png', status: 'completed' } },
  }
  vi.spyOn(api, 'scene').mockResolvedValue({ data: updatedScene } as never)

  const registry = createWorkbenchPromptActionRegistry()
  const wrapper = mount(ImageMediaNode, {
    props: {
      ...common,
      id: 'scene-ref-sheet-7',
      data: {
        title: '逐镜线稿故事版',
        url: '/media/sheet.png',
        auto_scene_reference: true,
        mention_url: SHEET_ID,
        scene_id: 7,
        prompt_editor: config,
        prompt_editor_open: true,
      },
    } as never,
    global: {
      plugins: [pinia],
      provide: { [workbenchPromptActionRegistryKey as symbol]: registry },
      stubs: {
        WorkbenchNodeFrame: nodeFrameStub,
        StoryboardSheetHistory: true,
        WorkbenchPromptEditorPanel: {
          name: 'WorkbenchPromptEditorPanel',
          props: ['open', 'modelValue', 'config', 'materials', 'mentions'],
          emits: ['update:modelValue', 'close', 'add'],
          template: '<div data-sheet-panel><textarea :value="modelValue" @input="$emit(\'update:modelValue\', $event.target.value)" /><slot name="footer-actions" /></div>',
        },
      },
    },
  })

  await flushPromises()
  expect(wrapper.get('textarea').element.value).toBe('@{王叔}看向@{杨凌}')
  expect(wrapper.findComponent({ name: 'WorkbenchPromptEditorPanel' }).props('mentions')).toEqual([
    expect.objectContaining({ name: '王叔', previewUrl: '/media/wangshu.png', mode: 'reference_image' }),
    expect.objectContaining({ name: '杨凌', previewUrl: '/media/yangling.png', mode: 'reference_image' }),
  ])
  expect(wrapper.findComponent({ name: 'WorkbenchPromptEditorPanel' }).props('materials')).toEqual([
    expect.objectContaining({ name: '王叔', previewUrl: '/media/wangshu.png' }),
    expect.objectContaining({ name: '杨凌', previewUrl: '/media/yangling.png' }),
  ])
  const action = registry.actions.get('scene-ref-sheet-7')?.[0]
  expect(action?.label).toBe('重新生成线稿')

  await action?.run()
  await flushPromises()
  expect(genSpy).toHaveBeenCalledWith(7, 11, false)
  expect(store.scenes[0].metadata?.storyboard_sheet).toMatchObject({ image_url: '/media/sheet-v2.png' })
  expect(rebuildSpy).toHaveBeenCalled()

  await wrapper.get('textarea').setValue('把第二格人物站位往左挪')
  expect(action?.label).toBe('按提示词重绘线稿')
  await action?.run()
  await flushPromises()
  expect(editSpy).toHaveBeenCalledWith(7, {
    instruction: '把第二格人物站位往左挪',
    expected_revision: 'rev-1',
    model_config_id: 11,
  })
})
