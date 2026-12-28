import { createPinia, setActivePinia } from 'pinia'
import { flushPromises, mount } from '@vue/test-utils'
import { expect, it, vi } from 'vitest'
import { api } from '@/api'
import type { Scene, VideoGenerationModel } from '@/types'
import { useWorkbenchStore } from '../store/workbenchStore'
import WorkbenchPromptEditorPanel from '../components/WorkbenchPromptEditorPanel.vue'
import { TaskStatusEnum } from '@/types'
import { createWorkbenchPromptActionRegistry, workbenchPromptActionRegistryKey } from '../prompt/promptActionRegistry'
import ShotNode from './ShotNode.vue'

const frameStub = {
  props: ['data'],
  template: '<article :data-kind="data.kind" :data-borderless="String(data.borderless_media)" :data-draggable="String(data.body_draggable)"><header><slot name="meta" /></header><div class="toolbar-actions"><slot name="toolbar-actions" /></div><slot /></article>',
}

const videoStub = {
  props: ['src', 'title', 'ratio'],
  emits: ['metadata'],
  template: '<button data-video-media :data-src="src" :data-title="title" :data-ratio="ratio" @click="$emit(\'metadata\', { width: 864, height: 496 })" />',
}

it('passes saved first-frame references to the canvas editor without requiring an asset edge', () => {
  const pinia = createPinia()
  setActivePinia(pinia)
  const syntax = '@{参考图片:uploads%2F1%2Flast-frame.png}'
  const wrapper = mount(ShotNode, {
    props: { id: 'shot-8', type: 'shot', selected: false, connectable: true,
      position: { x: 0, y: 0 }, dimensions: { width: 400, height: 300 }, dragging: false,
      resizing: false, zIndex: 0, events: {}, data: {
      scene: { id: 8, chapter_id: 1, sequence: 2, duration: 5, prompt: `首帧参考：${syntax}`,
        metadata: { video_reference_media: [{ type: 'image', name: '分镜1生成尾帧.png',
          url: 'https://cdn.example.com/last-frame.png', mention_url: 'uploads/1/last-frame.png' }] } },
      videos: [], videoModelOptions: [], prompt_editor_open: true,
      prompt_editor: { editorKey: 'shot_prompt', nodeKind: 'shot', fieldKey: 'prompt', label: '视频 Prompt', referenceLimits: { image: 9, video: 3, audio: 3 } },
    } } as never,
    global: { plugins: [pinia], stubs: { WorkbenchNodeFrame: frameStub,
      WorkbenchVideoMedia: videoStub, WorkbenchPromptEditorPanel: true } },
  })
  expect(wrapper.getComponent(WorkbenchPromptEditorPanel).props('mentions')).toEqual([
    expect.objectContaining({ name: '分镜1生成尾帧.png', mode: 'reference_image', syntax,
      previewUrl: 'https://cdn.example.com/last-frame.png' }),
  ])
  expect(wrapper.get('header').text()).toContain('图片 1/9')
})

it('presents a shot as a ratio-aware video card with media and asset metadata in the header', async () => {
  const pinia = createPinia()
  setActivePinia(pinia)
  const actionRegistry = createWorkbenchPromptActionRegistry()
  const wrapper = mount(ShotNode, {
    props: {
      id: 'scene-8',
      type: 'shot',
      selected: false,
      connectable: true,
      data: {
        scene: {
          id: 8,
          sequence: 1,
          duration: 5,
          metadata: {},
          created_at: '2026-08-15T00:00:00.000Z',
          updated_at: '2026-08-15T00:00:00.000Z',
        },
        videos: [{
          id: 21,
          scene_id: 8,
          model_type: 1,
          url: '/media/scene-8.mp4',
          status: TaskStatusEnum.COMPLETED,
          metadata: { duration: 5, aspect_ratio: '16:9', resolution: '720p' },
          created_at: '2026-08-15T00:00:00.000Z',
          updated_at: '2026-08-15T00:00:00.000Z',
        }],
        videoModelOptions: [],
        project_defaults: { aspectRatio: '16:9', resolution: '720p' },
        generate_capability: false,
      },
    } as never,
    global: {
      plugins: [pinia],
      provide: {
        [workbenchPromptActionRegistryKey as symbol]: actionRegistry,
      },
      stubs: {
        WorkbenchNodeFrame: frameStub,
        WorkbenchVideoMedia: videoStub,
        WorkbenchPromptEditorPanel: true,
      },
    },
  })

  expect(wrapper.get('article').attributes()).toMatchObject({
    'data-kind': 'shot',
    'data-borderless': 'true',
    'data-draggable': 'true',
  })
  expect(wrapper.get('[data-video-media]').attributes()).toMatchObject({
    'data-src': '/media/scene-8.mp4',
    'data-title': '视频 01',
    'data-ratio': '16:9',
  })
  expect(wrapper.get('.workbench-video-production').classes()).toContain('workbench-media-node')
  expect(wrapper.find('.workbench-video-enhancement').exists()).toBe(false)
  expect(wrapper.get('header').text()).toContain('720p · 16:9')
  expect(wrapper.get('header').text()).toContain('资产输入0 个')

  await wrapper.get('[data-video-media]').trigger('click')

  expect(wrapper.get('[data-video-media]').attributes('data-ratio')).toBe('864:496')
  expect(wrapper.get('header').text()).toContain('864 × 496')
  expect(wrapper.find('fieldset').exists()).toBe(false)
  expect(wrapper.text()).not.toContain('生成参数')
  expect(wrapper.text()).not.toContain('视频版本')
  expect(actionRegistry.actions.get('scene-8')?.[0]?.controls?.map(control => control.id)).toEqual([
    'shot-video-generation-model',
    'shot-video-generation-parameters',
  ])

  const libraryButton = wrapper.get('.toolbar-actions button[aria-label="从资源库选择视频"]')
  expect(libraryButton.attributes('title')).toBe('从资源库选择视频')
  expect(libraryButton.text()).toBe('')
  expect(libraryButton.find('svg').exists()).toBe(true)
})

it.each(['light', 'dark'])('switches the editable prompt and binds a generated sheet on the shot canvas in %s', async theme => {
  document.documentElement.dataset.appTheme = theme
  const pinia = createPinia()
  setActivePinia(pinia)
  const store = useWorkbenchStore()
  store.projectConfig.storyboard_enabled = true
  const optimize = vi.spyOn(api, 'optimizeScenePrompt').mockResolvedValue({data: {status: 3,
    response_data: {scene_id: 4, model_type: 'seedance_2_5', prompt: '模型稿'}}} as never)
  const generateVideo = vi.spyOn(store, 'generateVideo')
  const source: Scene = { id: 4, sequence: 4, created_at: '', updated_at: '', prompt: '通用稿', metadata: {} }
  const data = {scene: source, videos: [], videoModelOptions: [{config_id: 2, model_type: 'seedance_2_5',
    name: 'Seedance', capabilities: {generation_modes: ['reference'], resolutions: ['720p'], aspect_ratios: ['16:9'],
      aspect_ratios_by_mode: {}, duration_min: 4, duration_max: 15, output_formats: ['mp4']}}],
    project_defaults: {aspectRatio: '16:9', resolution: '720p'}, prompt_editor_open: true,
    prompt_editor: {editorKey:'shot_prompt',nodeKind:'shot',fieldKey:'prompt',label:'视频 Prompt',referenceLimits:{}}}
  const wrapper = mount(ShotNode, {props: {id:'scene-4', type:'shot', data} as never,
    global: {plugins:[pinia], provide:{[workbenchPromptActionRegistryKey as symbol]:createWorkbenchPromptActionRegistry()},
      stubs: {WorkbenchNodeFrame: frameStub, WorkbenchVideoMedia: videoStub, Teleport: true,
        WorkbenchPromptEditorPanel: {props:['modelValue'],emits:['update:modelValue'],
          template:'<div><header><slot name="header-actions"/></header><output>{{modelValue}}</output><footer><slot name="footer-actions"/></footer></div>'}
      }}})
  let saved = source
  const persist = vi.spyOn(store, 'saveScene').mockImplementation(async (_, patch) => {
    saved = {...saved, ...patch}; await wrapper.setProps({data:{...data,scene:saved}} as never)
  })
  try {
    const toggle = wrapper.get('footer button')
    expect(wrapper.get('header button[aria-label="生成故事版"]').text()).toContain('生成故事版')
    await toggle.trigger('click'); await flushPromises()
    expect(toggle.text()).toContain('使用通用 Prompt')
    expect(wrapper.get('output').text()).toBe('模型稿')
    await toggle.trigger('click'); await flushPromises()
    expect(wrapper.get('output').text()).toBe('通用稿')
    expect(toggle.text()).toBe('使用优化稿')
    let finishSave!: () => Promise<void>
    persist.mockImplementationOnce((_, patch) => new Promise<void>(resolve => {
      finishSave = async () => {
        saved = {...saved, ...patch}
        await wrapper.setProps({data:{...data,scene:saved}} as never)
        resolve()
      }
    }))
    await toggle.trigger('click')
    expect(toggle.text()).toBe('切换中')
    expect(toggle.attributes('aria-busy')).toBe('true')
    await finishSave(); await flushPromises()
    expect(optimize).toHaveBeenCalledTimes(1)
    expect(wrapper.get('output').text()).toBe('模型稿')
    const sheet = {...saved, metadata:{...saved.metadata, storyboard_sheet:{image_url:'/media/board.png'}},
      storyboard_binding_rules:{general:{line:'{image} 分镜构图',headings:[]}}}
    wrapper.getComponent({name:'StoryboardSheetCard'}).vm.$emit('updated', sheet)
    await flushPromises()
    expect(persist.mock.lastCall?.[1].metadata?.video_reference_media).toEqual([
      expect.objectContaining({name:'逐镜线稿故事版', url:'/media/board.png'})])
    expect(wrapper.get('output').text()).toContain('novelvids%3Astoryboard-sheet')
    expect(generateVideo).not.toHaveBeenCalled()
  } finally {
    wrapper.unmount(); vi.restoreAllMocks(); delete document.documentElement.dataset.appTheme
  }
})


it('creates the next shot with the selected model, model-specific resolution, ratio and duration after reload', async () => {
  const pinia = createPinia()
  setActivePinia(pinia)
  const registry = createWorkbenchPromptActionRegistry()
  const scene: Scene = { id: 40, chapter_id: 1, sequence: 1, duration: 5, prompt: '上一张卡的提示词',
    created_at: '', updated_at: '', metadata: { workbench: { firstFrameUrl: '/frame.png' } } }
  const caps = { resolutions: ['768P', '2K'], default_resolution: '768P', aspect_ratios: ['1:1', '9:16'],
    aspect_ratios_by_mode: {}, default_aspect_ratio: '9:16', generation_modes: ['reference'],
    duration_min: 4, duration_max: 12, output_formats: ['mp4'], default_output_format: 'mp4' }
  const models = [7, 8].map(config_id => ({ config_id, name: '视频模型', capabilities: caps })) as VideoGenerationModel[]
  const wrapper = mount(ShotNode, { props: { id: 'shot-40', type: 'shot', data: { scene, videoModelOptions: models } } as never,
    global: { plugins: [pinia], provide: { [workbenchPromptActionRegistryKey as symbol]: registry },
      stubs: { WorkbenchNodeFrame: frameStub, WorkbenchVideoMedia: videoStub } } })
  const [model, params] = registry.actions.get('shot-40')![0]!.controls!
  model!.updateModelValue(8)
  params!.events!['update:duration']!(9)
  params!.events!['update:aspectRatio']!('1:1')
  params!.events!['update:resolution']!('2K')
  wrapper.unmount()
  const fresh = useWorkbenchStore(createPinia())
  fresh.videoModelOptions = models
  const create = vi.spyOn(api, 'createScene').mockResolvedValue({ code: 0, message: '', data: scene })
  await fresh.addShot()
  const draft = create.mock.lastCall![0]
  expect(draft).toMatchObject({ prompt: '', duration: 9, metadata: {
    workbench: { modelType: 8, aspectRatio: '1:1', resolution: '2K' },
  } })
  expect(draft.metadata?.workbench).not.toHaveProperty('firstFrameUrl')
})

it('avoids duplicating materialized storyboard sheet mentions and exposes connected shot videos as reference_video', () => {
  const pinia = createPinia()
  setActivePinia(pinia)
  const store = useWorkbenchStore()
  const sheetSyntax = '@{参考图片:novelvids%3Astoryboard-sheet}'
  const video: Scene = { id: 1, chapter_id: 10, sequence: 1, duration: 5, created_at: '', updated_at: '' }
  const target: Scene = {
    id: 2,
    chapter_id: 10,
    sequence: 2,
    duration: 5,
    prompt: `${sheetSyntax} 跟拍`,
    metadata: {
      storyboard_sheet: { image_url: '/media/sheet-2.png', status: 'completed' },
      video_reference_media: [
        { type: 'image', url: '/media/sheet-2.png', mention_url: 'novelvids:storyboard-sheet', name: '逐镜线稿故事版' },
        { type: 'video', url: '/media/videos/shot1.mp4', mention_url: '/media/videos/shot1.mp4', name: '镜头 01', duration: 5 },
      ],
    },
    created_at: '',
    updated_at: '',
  }
  store.chapter = { id: 10, novel_id: 1, number: 1, name: '第一章', content: '', created_at: '', updated_at: '' }
  store.scenes = [video, target]
  store.videos = {
    1: [{ id: 501, scene_id: 1, model_type: 1, status: TaskStatusEnum.COMPLETED, url: '/media/videos/shot1.mp4', metadata: { duration: 5 }, created_at: '', updated_at: '' }],
    2: [],
  }
  store.rebuildGraph()

  const wrapper = mount(ShotNode, {
    props: {
      id: 'shot-2',
      type: 'shot',
      selected: false,
      connectable: true,
      data: {
        scene: target,
        videos: [],
        videoModelOptions: [],
        prompt_editor_open: true,
        prompt_editor: { editorKey: 'shot_prompt', nodeKind: 'shot', fieldKey: 'prompt', label: '视频 Prompt', referenceLimits: { image: 9, video: 3, audio: 3 } },
      },
    } as never,
    global: {
      plugins: [pinia],
      stubs: { WorkbenchNodeFrame: frameStub, WorkbenchVideoMedia: videoStub, WorkbenchPromptEditorPanel: true },
    },
  })

  const mentions = wrapper.getComponent(WorkbenchPromptEditorPanel).props('mentions') as Array<{
    nodeKey: string
    mode: string
    syntax?: string
    connectionKey?: string
  }>
  expect(mentions.filter(item => item.mode === 'reference_image')).toEqual([
    expect.objectContaining({
      nodeKey: 'scene-ref-sheet-2',
      connectionKey: 'scene-ref-edge-scene-ref-sheet-2-shot-2',
      syntax: sheetSyntax,
      mode: 'reference_image',
    }),
  ])
  expect(mentions.filter(item => item.mode === 'reference_video')).toEqual([
    expect.objectContaining({
      nodeKey: 'shot-1',
      syntax: '@{参考视频:%2Fmedia%2Fvideos%2Fshot1.mp4}',
      mode: 'reference_video',
    }),
  ])
  expect(wrapper.get('header').text()).toContain('图片 1/9')
  expect(wrapper.get('header').text()).toContain('视频 1/3')
  expect(wrapper.findComponent({ name: 'StoryboardSheetCard' }).exists()).toBe(false)
  wrapper.unmount()
})

it('keeps 45 seconds through canvas save, scene reload and video submission', async () => {
  const pinia = createPinia()
  setActivePinia(pinia)
  const store = useWorkbenchStore()
  const registry = createWorkbenchPromptActionRegistry()
  const scene: Scene = { id: 71, sequence: 1, prompt: '夜景', duration: 30, created_at: '', updated_at: '' }
  const models = [30, 45].map((max, i) => ({
    config_id: i + 1, name: '视频模型', capabilities: {
      max_reference_images: i ? 50 : 9, max_reference_videos: i ? 10 : 0, max_reference_audios: i ? 10 : 3,
      duration_min: 4, duration_max: max, generation_modes: ['reference'], resolutions: ['720p'],
      aspect_ratios: ['9:16'], aspect_ratios_by_mode: {}, output_formats: ['mp4'],
    },
  }))
  const data = { scene, videoModelOptions: models, generate_capability: true }
  const wrapper = mount(ShotNode, { props: { id: 'shot-71', type: 'shot', data } as never,
    global: { plugins: [pinia], provide: { [workbenchPromptActionRegistryKey as symbol]: registry },
      stubs: { WorkbenchNodeFrame: frameStub, WorkbenchVideoMedia: videoStub } } })
  const save = vi.spyOn(store, 'saveScene').mockImplementation(async (_, patch) => {
    await wrapper.setProps({ data: { ...data, scene: { ...scene, ...patch } } } as never)
  })
  const generate = vi.spyOn(store, 'generateVideo').mockResolvedValue(undefined)
  const action = registry.actions.get('shot-71')![0]!
  const [model, params] = action.controls!
  model!.updateModelValue(2)
  await flushPromises()
  expect(wrapper.get('header').text()).toContain('图片 0/50 · 视频 0/10 · 音频 0/10')
  params!.events!['update:duration']!(45)
  await action.run()
  expect(save).toHaveBeenCalledWith(71, expect.objectContaining({
    duration: 45, metadata: expect.objectContaining({ workbench: expect.objectContaining({ duration: 45, modelType: 2 }) }),
  }))
  expect(params!.props!.value.duration).toBe(45)
  expect(generate).toHaveBeenCalledWith(71, 2, expect.objectContaining({ duration: 45 }))
  model!.updateModelValue(1)
  await flushPromises()
  expect(params!.props!.value.duration).toBe(30)
  expect(wrapper.get('header').text()).toContain('图片 0/9 · 视频 0/0 · 音频 0/3')
  wrapper.unmount()
})

it('includes referenced video duration and only referenced images in ShotNode estimated cost', () => {
  const pinia = createPinia()
  setActivePinia(pinia)
  const store = useWorkbenchStore()
  const registry = createWorkbenchPromptActionRegistry()
  const prevShot: Scene = { id: 1, chapter_id: 10, sequence: 1, duration: 5, created_at: '', updated_at: '' }
  const target: Scene = {
    id: 2,
    chapter_id: 10,
    sequence: 2,
    duration: 15,
    prompt: '接续 @{参考视频:%2Fmedia%2Fvideos%2Fshot1.mp4} 与 @{参考图片:%2Fmedia%2Fimg1.png} @{参考图片:%2Fmedia%2Fimg2.png} @{参考图片:%2Fmedia%2Fimg3.png}',
    metadata: {
      video_reference_media: [
        { type: 'video', url: '/media/videos/shot1.mp4', mention_url: '/media/videos/shot1.mp4', name: '镜头 01', duration: 5 },
        { type: 'image', url: '/media/img1.png', mention_url: '/media/img1.png', name: '图1' },
        { type: 'image', url: '/media/img2.png', mention_url: '/media/img2.png', name: '图2' },
        { type: 'image', url: '/media/img3.png', mention_url: '/media/img3.png', name: '图3' },
        { type: 'image', url: '/media/unreferenced.png', mention_url: '/media/unreferenced.png', name: '未引用图' },
      ],
    },
    created_at: '',
    updated_at: '',
  }
  store.chapter = { id: 10, novel_id: 1, number: 1, name: '第一章', content: '', created_at: '', updated_at: '' }
  store.scenes = [prevShot, target]
  store.videos = {
    1: [{ id: 501, scene_id: 1, model_type: 1, status: TaskStatusEnum.COMPLETED, url: '/media/videos/shot1.mp4', metadata: { duration: 5 }, created_at: '', updated_at: '' }],
    2: [],
  }
  store.rebuildGraph()
  const models: VideoGenerationModel[] = [{
    config_id: 9,
    name: 'C 2.6',
    model: 'c-2.6',
    model_type: 'wan_3',
    concurrency: 1,
    capabilities: {
      resolutions: ['480P', '720P', '1080P'],
      default_resolution: '1080P',
      aspect_ratios: ['16:9', '9:16'],
      aspect_ratios_by_mode: {},
      default_aspect_ratio: '9:16',
      generation_modes: ['reference'],
      duration_min: 4,
      duration_max: 30,
      output_formats: ['mp4'],
      default_output_format: 'mp4',
      max_reference_images: 10,
      max_reference_videos: 5,
      max_reference_audios: 5,
      reference_video_total_duration_max: 30,
    } as never,
    pricing: {
      type: 'video',
      currency: 'CNY',
      billing_unit: 'second',
      prices: { '720p': 0.18, '1080p': 0.36 },
      video_reference_prices: { '720p': 0.18, '1080p': 0.36 },
      input_image: { first_free: 2, price_per_image: 0.2 },
      discount: 1.2,
    },
  }]
  const wrapper = mount(ShotNode, {
    props: {
      id: 'shot-2',
      type: 'shot',
      data: {
        scene: target,
        videos: [],
        videoModelOptions: models,
        project_defaults: { aspectRatio: '9:16', resolution: '720p' },
        generate_capability: true,
      },
    } as never,
    global: {
      plugins: [pinia],
      provide: { [workbenchPromptActionRegistryKey as symbol]: registry },
      stubs: { WorkbenchNodeFrame: frameStub, WorkbenchVideoMedia: videoStub },
    },
  })
  const action = registry.actions.get('shot-2')![0]!
  // 720p matched to 720P (not 1080P): (15*0.18 + 5*0.18 + (3-2)*0.20) * 1.2 = (2.70 + 0.90 + 0.20) * 1.2 = 4.56
  expect(action.cost?.value).toBeCloseTo(4.56)
  wrapper.unmount()
})
