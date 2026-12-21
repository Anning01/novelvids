import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { api } from '@/api'
import { SHEET_ID } from '@/shared/storyboardSheetReference'
import { TaskStatusEnum, type Chapter, type Scene, type Video } from '@/types'
import { useWorkbenchStore } from '../store/workbenchStore'
import { classifyWorkbenchHandles, workbenchNodeHandles } from './handleCapabilities'
import {
  isAutoSceneReferenceNode,
  materializeSceneReferenceNodes,
  sceneReferenceFromNode,
} from './sceneReferenceMediaSync'

vi.mock('@/api', async importOriginal => ({
  ...await importOriginal<typeof import('@/api')>(),
  api: {
    updateScene: vi.fn(),
    generateVideo: vi.fn(),
    workbenchBootstrap: vi.fn(),
    videoGenerationModels: vi.fn(),
    imageGenerationModels: vi.fn(),
    activeAssetGenerations: vi.fn(),
  },
}))

const chapter: Chapter = {
  id: 100,
  novel_id: 1,
  number: 1,
  name: '第一章',
  content: '',
  created_at: '',
  updated_at: '',
}

const completedVideo: Video = {
  id: 501,
  scene_id: 1,
  model_type: 1,
  status: TaskStatusEnum.COMPLETED,
  url: '/media/videos/shot1.mp4',
  metadata: { width: 1280, height: 720, duration: 5 },
  created_at: '',
  updated_at: '',
}

describe('sceneReferenceMediaSync', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    localStorage.clear()
    setActivePinia(createPinia())
  })

  it('materializes storyboard sheet and uploaded reference images as canvas nodes without polluting assets', () => {
    const scene: Scene = {
      id: 2,
      chapter_id: chapter.id,
      sequence: 2,
      prompt: '参考构图：@{参考图片:novelvids%3Astoryboard-sheet}',
      metadata: {
        storyboard_sheet: { image_url: '/media/sheet-2.png', status: 'completed' },
        video_reference_media: [
          { type: 'image', url: '/media/ref-upload.png', mention_url: '/media/ref-upload.png', name: '场景参考.png' },
        ],
      },
      created_at: '',
      updated_at: '',
    }
    const store = useWorkbenchStore()
    store.chapter = chapter
    store.novelId = 1
    store.chapterId = chapter.id
    store.scenes = [scene]
    store.rebuildGraph()

    expect(store.assets).toEqual([])
    const sheetNode = store.nodeByKey('scene-ref-sheet-2')
    expect(sheetNode).toBeDefined()
    expect(sheetNode?.kind).toBe('image_media')
    expect(isAutoSceneReferenceNode(sheetNode)).toBe(true)
    expect(sheetNode?.data.url).toBe('/media/sheet-2.png')
    expect(store.edges.some(edge => edge.source === 'scene-ref-sheet-2' && edge.target === 'shot-2' && edge.type === 'asset_reference')).toBe(true)

    const uploadRefNode = store.nodes.find(node => node.kind === 'image_media' && node.data.url === '/media/ref-upload.png')
    expect(uploadRefNode).toBeDefined()
    expect(store.edges.some(edge => edge.source === uploadRefNode!.key && edge.target === 'shot-2' && edge.type === 'asset_reference')).toBe(true)
    expect(store.capture().manualNodes).toEqual([])
  })

  it('wires scene assets into the materialized storyboard sheet and allows connecting uploaded images directly to the sheet', () => {
    const asset = {
      id: 9,
      novel_id: 1,
      asset_type: 1,
      canonical_name: '王叔',
      aliases: [],
      base_traits: '中年矿工',
      description: '矿工',
      main_image: '/media/wangshu.png',
    }
    const scene: Scene = {
      id: 2,
      chapter_id: chapter.id,
      sequence: 2,
      asset_ids: [9],
      prompt: '@{王叔}站立',
      metadata: {
        storyboard_sheet: { image_url: '/media/sheet-2.png', status: 'completed' },
      },
      created_at: '',
      updated_at: '',
    }
    const store = useWorkbenchStore()
    store.chapter = chapter
    store.novelId = 1
    store.chapterId = chapter.id
    store.assets = [asset as never]
    store.scenes = [scene]
    store.rebuildGraph()

    const assetNode = store.nodeByKey('asset-9')!
    const sheetNode = store.nodeByKey('scene-ref-sheet-2')!
    expect(workbenchNodeHandles('image_media', sheetNode.data).target.map(h => h.id)).toEqual(['asset-input'])
    expect(workbenchNodeHandles('image_media', { url: '/media/other.png' }).target).toEqual([])
    expect(classifyWorkbenchHandles('asset-output', 'asset-input', assetNode, sheetNode)).toBe('asset_reference')
    expect(store.edges.some(edge => edge.source === 'asset-9' && edge.target === 'scene-ref-sheet-2' && edge.type === 'asset_reference')).toBe(true)

    const uploaded = store.addUploadedMedia('image_media', {
      filename: 'comp.png',
      original_filename: '构图参考.png',
      content_type: 'image/png',
    }, { x: 0, y: 0 })
    const connected = store.connectMediaNode(uploaded.key, 'scene-ref-sheet-2', {
      sourceHandle: 'asset-output',
      targetHandle: 'asset-input',
    })
    expect(connected).toBe(true)
    expect(store.edges.some(edge => edge.source === uploaded.key && edge.target === 'scene-ref-sheet-2' && edge.type === 'asset_reference')).toBe(true)
  })

  it('exposes asset-output handle on completed shot cards only and classifies shot-to-shot reference connections', () => {
    const shot1Pending = { kind: 'shot' as const, data: { scene: { id: 1, chapter_id: 100, sequence: 1, created_at: '', updated_at: '' }, videos: [] } }
    const shot1Ready = { kind: 'shot' as const, data: { scene: { id: 1, chapter_id: 100, sequence: 1, created_at: '', updated_at: '' }, videos: [completedVideo] } }
    const shot2 = { kind: 'shot' as const, data: { scene: { id: 2, chapter_id: 100, sequence: 2, created_at: '', updated_at: '' }, videos: [] } }

    expect(workbenchNodeHandles('shot', shot1Pending.data).source.map(h => h.id)).toEqual(['sequence-output', 'output-output'])
    expect(workbenchNodeHandles('shot', shot1Ready.data).source.map(h => h.id)).toEqual(['asset-output', 'sequence-output', 'output-output'])
    expect(classifyWorkbenchHandles('asset-output', 'asset-input', shot1Ready, shot2)).toBe('asset_reference')
    expect(classifyWorkbenchHandles('asset-output', 'asset-input', shot1Pending, shot2)).toBeNull()
    expect(classifyWorkbenchHandles('sequence-output', 'sequence-input', shot1Ready, shot2)).toBe('shot_sequence')
  })

  it('syncs canvas video references (video_media and completed shot) to scene.metadata.video_reference_media and removes on disconnect', async () => {
    const scene1: Scene = { id: 1, chapter_id: chapter.id, sequence: 1, duration: 5, prompt: '镜头一', created_at: '', updated_at: '' }
    const scene2: Scene = { id: 2, chapter_id: chapter.id, sequence: 2, duration: 6, prompt: '镜头二', metadata: {}, created_at: '', updated_at: '' }
    vi.mocked(api.updateScene).mockImplementation(async (id, patch) => ({
      code: 0,
      message: '',
      data: { ...(id === 1 ? scene1 : scene2), ...patch, id },
    }))

    const store = useWorkbenchStore()
    store.chapter = chapter
    store.novelId = 1
    store.chapterId = chapter.id
    store.scenes = [scene1, scene2]
    store.videos = { 1: [completedVideo], 2: [] }
    store.rebuildGraph()

    const uploadedVideo = store.addUploadedMedia('video_media', {
      filename: 'ref-clip.mp4',
      original_filename: '动作参考.mp4',
      content_type: 'video/mp4',
    })
    store.updateUploadedMediaMetadata(uploadedVideo.key, { durationSeconds: 4.5, width: 1280, height: 720 })

    expect(store.connectMediaNode(uploadedVideo.key, 'shot-2', { sourceHandle: 'asset-output', targetHandle: 'asset-input' })).toBe(true)
    await store.flushPendingSceneSaves()

    expect(store.scenes[1]?.metadata?.video_reference_media).toEqual([
      expect.objectContaining({
        type: 'video',
        url: '/media/ref-clip.mp4',
        name: '动作参考',
        duration: 4.5,
      }),
    ])

    expect(store.connectMediaNode('shot-1', 'shot-2', { sourceHandle: 'asset-output', targetHandle: 'asset-input' })).toBe(true)
    await store.flushPendingSceneSaves()

    expect(store.scenes[1]?.metadata?.video_reference_media).toHaveLength(2)
    expect(store.scenes[1]?.metadata?.video_reference_media).toEqual(expect.arrayContaining([
      expect.objectContaining({ type: 'video', url: '/media/videos/shot1.mp4', duration: 5 }),
    ]))

    // Disconnecting removes the reference from scene metadata.
    const edgeToClip = store.mediaEdges.find(e => e.source === uploadedVideo.key && e.target === 'shot-2')!
    expect(store.deleteMediaEdge(edgeToClip.key)).toBe(true)
    await store.flushPendingSceneSaves()

    expect(store.scenes[1]?.metadata?.video_reference_media).toEqual([
      expect.objectContaining({ type: 'video', url: '/media/videos/shot1.mp4' }),
    ])
  })

  it('excludes storyboard sheet when removing its auto-generated canvas edge or deleting its node', async () => {
    const scene: Scene = {
      id: 3,
      chapter_id: chapter.id,
      sequence: 3,
      prompt: '开场画面\n@{参考图片:novelvids%3Astoryboard-sheet} 参考线稿',
      storyboard_binding_rules: { general: { line: '{image} 参考线稿', headings: [] } },
      metadata: {
        storyboard_sheet: { image_url: '/media/sheet-3.png', status: 'completed' },
        video_reference_media: [{ type: 'image', url: '/media/sheet-3.png', mention_url: SHEET_ID, name: '逐镜线稿故事版' }],
      },
      created_at: '',
      updated_at: '',
    }
    vi.mocked(api.updateScene).mockImplementation(async (_id, patch) => ({
      code: 0,
      message: '',
      data: { ...scene, ...patch },
    }))

    const store = useWorkbenchStore()
    store.chapter = chapter
    store.novelId = 1
    store.chapterId = chapter.id
    store.scenes = [scene]
    store.rebuildGraph()

    const edge = store.edges.find(item => item.source === 'scene-ref-sheet-3' && item.target === 'shot-3')!
    expect(await store.removeReferenceEdge(edge.key)).toBe(true)
    expect(store.scenes[0]?.metadata?.storyboard_sheet_excluded).toBe(true)
    expect(store.scenes[0]?.metadata?.video_reference_media).toEqual([])
    expect(store.scenes[0]?.prompt).toBe('开场画面')
    expect(store.nodeByKey('scene-ref-sheet-3')).toBeUndefined()
  })

  it('does not duplicate a manual video_media node when matching saved reference exists on reload', () => {
    const scene: Scene = {
      id: 2,
      chapter_id: chapter.id,
      sequence: 2,
      metadata: {
        video_reference_media: [{ type: 'video', url: '/media/clip.mp4', mention_url: '/media/clip.mp4', name: 'clip', duration: 4 }],
      },
      created_at: '',
      updated_at: '',
    }
    const store = useWorkbenchStore()
    store.chapter = chapter
    store.novelId = 1
    store.chapterId = chapter.id
    store.scenes = [scene]
    const manual = store.addUploadedMedia('video_media', { filename: 'clip.mp4', original_filename: 'clip.mp4', content_type: 'video/mp4' })
    store.connectMediaNode(manual.key, 'shot-2', { sourceHandle: 'asset-output', targetHandle: 'asset-input' })
    store.persistLayout()

    const reloaded = useWorkbenchStore(createPinia())
    reloaded.chapter = chapter
    reloaded.novelId = 1
    reloaded.chapterId = chapter.id
    reloaded.scenes = [scene]
    reloaded.rebuildGraph()
    reloaded.loadSavedLayout(null)

    const videoNodes = reloaded.nodes.filter(item => item.kind === 'video_media')
    expect(videoNodes).toHaveLength(1)
    expect(videoNodes[0]?.key).toBe(manual.key)
  })

  it('ignores non-completed shot or missing urls in sceneReferenceFromNode and materializeSceneReferenceNodes', () => {
    const pendingShot = { id: 9, kind: 'shot' as const, title: '视频 09', data: { scene: { id: 9, sequence: 9, chapter_id: 1, created_at: '', updated_at: '' }, videos: [] } }
    expect(sceneReferenceFromNode(pendingShot)).toBeNull()

    const result = materializeSceneReferenceNodes(
      [{ id: 9, sequence: 9, chapter_id: 1, metadata: { video_reference_media: [{ type: 'image', url: '/api/v1/scenes/9/blocking-image', name: '定位图' }] }, created_at: '', updated_at: '' }],
      [],
      [],
      {},
      { shotColumnX: 500, mediaRowStep: 800, timestamp: '' },
    )
    expect(result.nodes).toEqual([])
    expect(result.edges).toEqual([])
  })

  it('syncs and materializes canvas audio references (audio_media, audio_reference, and dropped mp3/wav files)', async () => {
    const { droppedMediaKind } = await import('../interaction/canvasMediaFiles')
    expect(droppedMediaKind(new File(['a'], 'bgm.mp3', { type: 'audio/mpeg' }))).toBe('audio_media')
    expect(droppedMediaKind(new File(['a'], 'sfx.wav', { type: '' }))).toBe('audio_media')

    const scene: Scene = { id: 5, chapter_id: chapter.id, sequence: 5, duration: 6, prompt: '镜头五', metadata: {}, created_at: '', updated_at: '' }
    vi.mocked(api.updateScene).mockImplementation(async (_id, patch) => ({
      code: 0,
      message: '',
      data: { ...scene, ...patch, id: 5 },
    }))

    const store = useWorkbenchStore()
    store.chapter = chapter
    store.novelId = 1
    store.chapterId = chapter.id
    store.scenes = [scene]
    store.videos = { 5: [] }
    store.rebuildGraph()

    const uploadedAudio = store.addUploadedMedia('audio_media', {
      filename: 'beat.mp3',
      original_filename: '鼓点参考.mp3',
      content_type: 'audio/mpeg',
    })
    store.updateUploadedMediaMetadata(uploadedAudio.key, { durationSeconds: 6.2 })

    expect(store.connectMediaNode(uploadedAudio.key, 'shot-5', { sourceHandle: 'asset-output', targetHandle: 'asset-input' })).toBe(true)
    await store.flushPendingSceneSaves()

    expect(store.scenes[0]?.metadata?.video_reference_media).toEqual([
      expect.objectContaining({
        type: 'audio',
        url: '/media/beat.mp3',
        name: '鼓点参考',
        duration: 6.2,
      }),
    ])

    // Materialize saved audio reference onto a fresh canvas without manual node
    const materialized = materializeSceneReferenceNodes(
      [store.scenes[0]!],
      [],
      [],
      {},
      { shotColumnX: 500, mediaRowStep: 800, timestamp: '2026-12-21T00:00:00Z' },
    )
    expect(materialized.nodes).toHaveLength(1)
    expect(materialized.nodes[0]).toMatchObject({
      kind: 'audio_media',
      title: '鼓点参考',
      size: { width: 420, height: 170 },
    })
    expect(materialized.nodes[0]?.data.reference_syntax).toBe('@{参考音频:%2Fmedia%2Fbeat.mp3}')
    expect(materialized.edges).toHaveLength(1)
  })
})
