import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, expect, it, vi } from 'vitest'
import { api } from '@/api'
import { AssetTypeEnum, TaskStatusEnum } from '@/types'
import { useWorkbenchStore } from './workbenchStore'

vi.mock('@/api', async importOriginal => ({
  ...await importOriginal<typeof import('@/api')>(),
  api: { activeAssetGenerations: vi.fn(), imageGenerationModels: vi.fn(), videoGenerationModels: vi.fn(), changeSceneArchive: vi.fn(), archiveAsset: vi.fn(), restoreAsset: vi.fn(), createAsset: vi.fn(), createScene: vi.fn(), deleteAsset: vi.fn(), generateVideo: vi.fn(), mergeAssets: vi.fn(), queryVideo: vi.fn(), reuseAsset: vi.fn(), updateAsset: vi.fn(), updateChapter: vi.fn(), updateScene: vi.fn(), scene: vi.fn(), workbenchBootstrap: vi.fn() },
  sleep: vi.fn(),
}))

const createAssetMock = vi.mocked(api.createAsset)
const createSceneMock = vi.mocked(api.createScene)
const deleteAssetMock = vi.mocked(api.deleteAsset)
const mergeAssetsMock = vi.mocked(api.mergeAssets)
const queryVideoMock = vi.mocked(api.queryVideo)
const reuseAssetMock = vi.mocked(api.reuseAsset)
const updateAssetMock = vi.mocked(api.updateAsset)
const updateChapterMock = vi.mocked(api.updateChapter)
const updateSceneMock = vi.mocked(api.updateScene)
let store: ReturnType<typeof useWorkbenchStore>

beforeEach(() => {
  vi.clearAllMocks()
  setActivePinia(createPinia())
  store = useWorkbenchStore()
  store.chapterId = 2162
  store.novelId = 9
})

it('submits the persisted continuity frame with its original marker identity and resolved URL', async () => {
  const reference = { type: 'image' as const, name: '上一镜头尾帧', url: 'https://cdn.example.com/tail.png',
    mention_url: 'uploads/1/tail.png' }
  const unused = { ...reference, url: 'https://cdn.example.com/unused.png', mention_url: 'uploads/1/unused.png' }
  const scene = { id: 10, chapter_id: store.chapterId, sequence: 2,
    prompt: '首帧参考：@{参考图片:uploads%2F1%2Ftail.png}\n@{镜头时长:5s}',
    metadata: { video_reference_media: [reference, unused] }, created_at: '', updated_at: '' }
  store.scenes = [scene]
  vi.mocked(api.generateVideo).mockResolvedValue({ code: 0, message: '', data: {
    id: 1, scene_id: 10, status: TaskStatusEnum.COMPLETED, model_type: 1, url: '/media/result.mp4', created_at: '', updated_at: '',
  } })
  updateSceneMock.mockResolvedValue({ code: 0, message: '', data: scene })
  await store.generateVideo(scene.id, 11, { generation_mode: 'reference' })
  expect(api.generateVideo).toHaveBeenLastCalledWith(scene.id, 11, {
    generation_mode: 'reference', reference_media: [reference],
  })
  expect(store.scenes[0]?.prompt).toBe(scene.prompt)
})

it('adopts the enhanced selection without removing the source video or local prompt', async () => {
  const scene = { id: 10, chapter_id: store.chapterId, sequence: 1, prompt: '保留当前提示词',
    metadata: { current_video_id: 1 }, created_at: '', updated_at: '' }
  const source = { id: 1, scene_id: 10, model_type: 1, status: 3, url: '/media/480p.mp4', created_at: '', updated_at: '' }
  const enhanced = { ...source, id: 2, url: '/media/1080p.mp4', metadata: { width: 1920, height: 1080 } }
  store.scenes = [scene]; store.videos = { 10: [source] }
  store.chapter = { id: store.chapterId, novel_id: 9, number: 1, name: '第一章', content: '', created_at: '', updated_at: '' }
  store.rebuildGraph()
  store.nodeByKey('shot-10')!.data = { ...store.nodeByKey('shot-10')!.data,
    prompt_dirty: true, scene: { ...scene, prompt: '尚未保存的画布修改' } }
  queryVideoMock.mockResolvedValue({ data: enhanced } as never)
  vi.mocked(api.scene).mockResolvedValue({ data: { ...scene, prompt: '远端提示词', metadata: { current_video_id: 2 } } } as never)
  await store.refreshEnhancedVideo(2)
  expect(store.scenes[0]?.metadata?.current_video_id).toBe(2)
  expect(store.scenes[0]?.prompt).toBe('保留当前提示词')
  expect(store.videos[10]?.map(video => video.id)).toEqual([2, 1])
  expect(store.nodeByKey('shot-10')!.data.scene).toMatchObject({ prompt: '尚未保存的画布修改', metadata: { current_video_id: 2 } })
  expect(store.nodeByKey('video-1')!.data.video).toMatchObject({ id: 1, url: '/media/480p.mp4' })
  await store.refreshEnhancedVideo(2)
  expect(store.videos[10]).toHaveLength(2)
})

it('keeps unsaved node content across agent removal and restoration, clearing stale selection', async () => {
  const timestamp = '2026-09-10T00:00:00Z'
  const chapter = { id: 2162, novel_id: 9, number: 1, name: '雨夜', content: '', created_at: timestamp, updated_at: timestamp }
  const scene = { id: 10, chapter_id: chapter.id, sequence: 1, prompt: '已保存画面', created_at: timestamp, updated_at: timestamp }
  store.chapter = chapter; store.scenes = [scene]; store.rebuildGraph()
  const shot = store.nodeByKey('shot-10')!
  shot.data = { ...shot.data, scene: { ...scene, prompt: '尚未保存的画面' }, prompt_dirty: true }
  shot.position = { x: 444, y: 333 }
  store.selectedNodeKeys = [shot.key]
  const bootstrap = { chapter, assets: [], scenes: [], videos: {} }
  vi.mocked(api.workbenchBootstrap).mockResolvedValueOnce({ code: 0, message: '', data: bootstrap })
  await store.refreshAgentObjects()
  expect(store.selectedNodeKeys).toEqual([])
  expect(store.nodeByKey(shot.key)).toBeUndefined()
  vi.mocked(api.workbenchBootstrap).mockResolvedValueOnce({ code: 0, message: '', data: { ...bootstrap, scenes: [scene] } })
  await store.refreshAgentObjects()
  expect(store.nodeByKey(shot.key)?.data.scene).toEqual({ ...scene, prompt: '尚未保存的画面' })
  expect(store.nodeByKey(shot.key)?.data.prompt_dirty).toBe(true)
  expect(store.nodeByKey(shot.key)?.position).toEqual({ x: 444, y: 333 })
  expect(store.removedAgentDrafts).toEqual({})
  expect(updateSceneMock).not.toHaveBeenCalled()
})

it('persists chapter content and refreshes the chapter note data', async () => {
  const original = {
    id: 2162,
    novel_id: 9,
    number: 1,
    name: '开端',
    content: '原章节正文',
    created_at: '2026-07-25T00:00:00.000Z',
    updated_at: '2026-07-25T00:00:00.000Z',
  }
  const updated = {
    ...original,
    content: '双击编辑后的完整章节正文',
    updated_at: '2026-08-15T00:00:00.000Z',
  }
  store.chapter = original
  store.rebuildGraph()
  updateChapterMock.mockResolvedValueOnce({ code: 0, message: 'ok', data: updated })

  await expect(store.saveChapter({ content: updated.content })).resolves.toEqual(updated)

  expect(updateChapterMock).toHaveBeenCalledWith(2162, { content: updated.content })
  expect(store.chapter).toEqual(updated)
  expect(store.nodeByKey('chapter')?.data.chapter).toEqual(updated)
})

it('does not leave a shot when createScene rejects', async () => {
  createSceneMock.mockRejectedValueOnce(new Error('network'))

  await expect(store.addShot({ x: 20, y: 30 })).rejects.toThrow('network')
  expect(store.nodes.some(node => node.kind === 'shot')).toBe(false)
})

it('deletes an explicit note key and restores selection through undo and redo', async () => {
  vi.spyOn(Date, 'now')
    .mockReturnValueOnce(1001)
    .mockReturnValueOnce(1002)
  const first = store.addNote({ x: 20, y: 30 })
  const second = store.addNote({ x: 80, y: 90 })
  store.selectNode(second.key)

  await expect(store.deleteNodeKeys([first.key])).resolves.toBe(1)
  expect(store.nodeByKey(first.key)).toBeUndefined()
  expect(store.selectedNodeKeys).toEqual([second.key])

  expect(store.undo()).toBe(true)
  expect(store.nodeByKey(first.key)).toBeTruthy()
  expect(store.selectedNodeKeys).toEqual([second.key])

  expect(store.redo()).toBe(true)
  expect(store.nodeByKey(first.key)).toBeUndefined()
})

it('undoes and redoes deleting video nodes with their layout, original video and reference edges', async () => {
  store.chapter = { id: store.chapterId, novel_id: 9, number: 1, name: '本章', created_at: '', updated_at: '' }
  const scenes = [1, 2, 3].map(id => ({ id, chapter_id: store.chapterId, sequence: id, prompt: '提示词 ' + id, created_at: '', updated_at: '' }))
  store.scenes = scenes
  store.videos = { 2: [{ id: 91, scene_id: 2, model_type: 1, url: '/result.mp4', status: TaskStatusEnum.COMPLETED, created_at: '', updated_at: '' }] }
  store.rebuildGraph()
  store.connectMediaNode('shot-1', 'shot-2')
  const position = { x: 123, y: 456 }
  store.updateNodeLayout('shot-2', position)
  const note = store.addNote({ x: 600, y: 400 })
  const group = store.addSection(['shot-2', note.key], { x: 80, y: 110 }, { width: 800, height: 600 }, '#70a98a')
  store.selectNodes(['shot-2', 'shot-3', note.key])
  vi.mocked(api.changeSceneArchive).mockImplementation(async (_, ids, action) => ({
    code: 0, message: '', data: action === 'restore' ? scenes : scenes.filter(s => !ids.includes(s.id)),
  }))
  expect(await store.deleteSelection()).toBe(3)
  expect(store.nodeByKey(note.key)).toBeUndefined()
  expect(store.nodeByKey('shot-2')).toBeUndefined()
  expect(store.nodeByKey('video-91')).toBeUndefined()
  vi.mocked(api.changeSceneArchive).mockRejectedValueOnce(new Error('暂时无法恢复'))
  expect(await store.undo()).toBe(false)
  expect(await store.undo()).toBe(true)
  expect(store.nodeByKey('shot-2')?.position).toEqual(position)
  expect(store.nodeByKey('video-91')?.data.video).toMatchObject({ id: 91, url: '/result.mp4' })
  expect(store.selectedNodeKeys).toEqual(['shot-2', 'shot-3', note.key])
  expect(store.nodeByKey(group.key)?.data.node_keys).toEqual(['shot-2', note.key])
  expect(store.edges.some(e => e.source === 'shot-1' && e.target === 'shot-2')).toBe(true)
  expect(await store.redo()).toBe(true)
  expect(store.scenes.map(s => s.id)).toEqual([1])
  expect(store.nodeByKey(note.key)).toBeUndefined()
  expect(store.mediaEdges.some(e => e.target === 'shot-2')).toBe(false)
})

it('copies and pastes a note with the copied content selected', async () => {
  vi.spyOn(Date, 'now')
    .mockReturnValueOnce(2001)
    .mockReturnValueOnce(2002)
  const original = store.addNote({ x: 20, y: 30 })
  store.updateManualNodeData(original.key, { content: '复制内容' })
  store.copySelection()

  await store.paste()

  const notes = store.nodes.filter(node => node.kind === 'note')
  expect(notes).toHaveLength(2)
  expect(notes[1]?.data.content).toBe('复制内容')
  expect(store.selectedNodeKeys).toEqual([notes[1]!.key])
})

it('pastes one copied asset repeatedly as independent chapter assets with the original inputs', async () => {
  store.chapter = { id: store.chapterId, novel_id: 9, number: 4, name: '本章', created_at: '', updated_at: '' }
  const source = { id: 81, novel_id: 9, asset_type: AssetTypeEnum.PERSON, canonical_name: '资产 9',
    base_traits: '白衣青年', main_image: '/portrait.png', metadata: { model_config_id: 8 },
    created_at: '', updated_at: '' }
  store.assets = [source, { ...source, id: 80, canonical_name: '参考图' }]
  store.rebuildGraph()
  store.connectMediaNode('asset-80', 'asset-81')
  store.updateNodeDraft('asset-81', { assetCopyDraft: { base_traits: '复制时的提示词' } })
  store.selectNode('asset-81')
  store.copySelection()
  let nextId = 82
  createAssetMock.mockImplementation(async data => ({
    code: 0, message: '', data: { ...source, ...data, id: nextId++ },
  }))
  await Promise.all([store.paste(), store.paste()])
  expect(createAssetMock).toHaveBeenCalledTimes(2)
  expect(createAssetMock).toHaveBeenCalledWith(expect.objectContaining({
    chapter_id: store.chapterId, novel_id: 9, canonical_name: '资产 9（副本）',
    base_traits: '复制时的提示词', main_image: '/portrait.png', metadata: { model_config_id: 8 },
  }), true)
  expect(store.assets[0]?.base_traits).toBe('白衣青年')
  expect(store.assets.map(a => a.id)).toEqual([81, 80, 82, 83])
  expect(store.nodeByKey('asset-82')?.position).not.toEqual(store.nodeByKey('asset-83')?.position)
  expect(store.selectedNodeKeys).toEqual(['asset-83'])
  for (const id of [82, 83]) expect(store.assetGenerationReferenceImages(id)).toEqual(['/portrait.png'])
  expect(JSON.parse(localStorage.getItem(store.layoutKey())!).nodes['asset-83'].position)
    .toEqual(store.nodeByKey('asset-83')?.position)
  const copies = store.assets.slice(-2)
  const lastPosition = { ...store.nodeByKey('asset-83')!.position }
  vi.mocked(api.archiveAsset).mockRejectedValueOnce(new Error('资产正在生成')).mockResolvedValue({ code: 0, message: '', data: null })
  vi.mocked(api.restoreAsset).mockImplementation(async id => ({ code: 0, message: '', data: copies.find(a => a.id === id)! }))
  expect(await store.undo()).toBe(false)
  expect(store.nodeByKey('asset-83')).toBeDefined()
  expect(store.canRedo).toBe(false)
  await Promise.all([store.undo(), store.undo()])
  expect(vi.mocked(api.archiveAsset).mock.calls.map(([id]) => id)).toEqual([83, 83, 82])
  expect(store.assets.map(a => a.id)).toEqual([81, 80])
  expect(store.selectedNodeKeys).toEqual(['asset-81'])
  expect(store.edges.filter(e => e.target === 'asset-81')).toHaveLength(1)
  await Promise.all([store.redo(), store.redo()])
  expect(store.assets.map(a => a.id)).toEqual([81, 80, 82, 83])
  expect(store.nodeByKey('asset-83')?.position).toEqual(lastPosition)
  expect(store.assetGenerationReferenceImages(83)).toEqual(['/portrait.png'])
  expect(createAssetMock).toHaveBeenCalledTimes(2)

})

it('creates, positions, selects, and persists an empty asset', async () => {
  store.chapter = {
    id: 2162,
    novel_id: 9,
    number: 1,
    name: '章节',
    created_at: '2026-07-25T00:00:00.000Z',
    updated_at: '2026-07-25T00:00:00.000Z',
  }
  createAssetMock.mockResolvedValueOnce({
    code: 0,
    message: 'ok',
    data: {
      id: 81,
      novel_id: 9,
      asset_type: AssetTypeEnum.PERSON,
      canonical_name: '资产 1',
      created_at: '2026-07-25T00:00:00.000Z',
      updated_at: '2026-07-25T00:00:00.000Z',
    },
  })
  const persist = vi.spyOn(store, 'persistLayout')

  const created = await store.addEmptyAsset({ x: 120, y: 240 })

  expect(createAssetMock).toHaveBeenCalledWith({
    novel_id: 9,
    chapter_id: 2162,
    asset_type: AssetTypeEnum.PERSON,
    canonical_name: '资产 1',
    metadata: {
      workbench_reusable_placeholder: true,
      aspect_ratio: '16:9',
      workbench: { aspectRatio: '16:9' },
    },
  })
  expect(created?.position).toEqual({ x: 120, y: 240 })
  expect(store.selectedNodeKeys).toEqual(['asset-81'])
  expect(persist).toHaveBeenCalled()
})

it('replaces a typed placeholder with a same-type project asset at the same position', async () => {
  const placeholder = {
    id: 81,
    novel_id: 9,
    asset_type: AssetTypeEnum.SCENE,
    canonical_name: '资产 1',
    metadata: { workbench_reusable_placeholder: true },
    source_chapters: [1],
    created_at: '2026-07-25T00:00:00.000Z',
    updated_at: '2026-07-25T00:00:00.000Z',
  }
  const source = {
    ...placeholder,
    id: 63,
    canonical_name: '郊区小楼',
    metadata: {},
    source_chapters: [2],
  }
  const merged = { ...source, source_chapters: [1, 2] }
  store.chapter = {
    id: 2162,
    novel_id: 9,
    number: 1,
    name: '章节',
    created_at: placeholder.created_at,
    updated_at: placeholder.updated_at,
  }
  store.assets = [placeholder]
  store.rebuildGraph()
  const placeholderNode = store.nodeByKey('asset-81')!
  placeholderNode.position = { x: 420, y: 260 }
  reuseAssetMock.mockResolvedValueOnce({ code: 0, message: 'ok', data: source })
  mergeAssetsMock.mockResolvedValueOnce({
    code: 0,
    message: 'ok',
    data: { asset: merged, removed_asset_id: 81, data_source_asset_id: 63, summary: [] },
  })

  const result = await store.reuseProjectAssetInPlaceholder(81, source)

  expect(reuseAssetMock).toHaveBeenCalledWith(63, 2162)
  expect(mergeAssetsMock).toHaveBeenCalledWith(81, 63)
  expect(store.assets).toEqual([merged])
  expect(result?.key).toBe('asset-63')
  expect(result?.position).toEqual({ x: 420, y: 260 })
})

it('promotes a real candidate to the asset main image', async () => {
  const source = {
    id: 82,
    novel_id: 9,
    asset_type: AssetTypeEnum.PERSON,
    canonical_name: '人物',
    main_image: '/old.png',
    angle_image_1: '/candidate.png',
    created_at: '2026-07-25T00:00:00.000Z',
    updated_at: '2026-07-25T00:00:00.000Z',
  }
  store.assets = [source]
  updateAssetMock.mockResolvedValueOnce({
    code: 0,
    message: 'ok',
    data: { ...source, main_image: '/candidate.png' },
  })

  await store.setAssetMainImage(82, '/candidate.png')

  expect(updateAssetMock).toHaveBeenCalledWith(82, { main_image: '/candidate.png' })
  expect(store.assets[0]?.main_image).toBe('/candidate.png')
})

it('collects connected asset images for image-to-image generation', () => {
  const timestamp = '2026-08-22T00:00:00.000Z'
  const reference = {
    id: 81,
    novel_id: 9,
    asset_type: AssetTypeEnum.PERSON,
    canonical_name: '参考角色',
    main_image: '/media/reference.png',
    source_chapters: [1],
    created_at: timestamp,
    updated_at: timestamp,
  }
  const target = {
    id: 82,
    novel_id: 9,
    asset_type: AssetTypeEnum.PERSON,
    canonical_name: '待生成角色',
    source_chapters: [1],
    created_at: timestamp,
    updated_at: timestamp,
  }
  store.chapter = {
    id: 2162,
    novel_id: 9,
    number: 1,
    name: '章节',
    created_at: timestamp,
    updated_at: timestamp,
  }
  store.assets = [reference, target]
  store.rebuildGraph()
  store.edges.push({
    id: -1,
    key: 'reference-edge',
    source: 'asset-81',
    target: 'asset-82',
    type: 'asset_reference',
    backendType: 'asset_reference',
    sourceHandle: 'asset-output',
    targetHandle: 'asset-input',
    orderIndex: 0,
    config: null,
    createdAt: timestamp,
    updatedAt: timestamp,
  })

  expect(store.assetGenerationReferenceImages(82)).toEqual(['/media/reference.png'])
})

it('deletes an explicit backend asset and its node', async () => {
  const source = {
    id: 83,
    novel_id: 9,
    asset_type: AssetTypeEnum.PERSON,
    canonical_name: '临时资产',
    created_at: '2026-07-25T00:00:00.000Z',
    updated_at: '2026-07-25T00:00:00.000Z',
  }
  store.assets = [source]
  store.nodes = [{
    id: 83,
    key: 'asset-83',
    kind: 'asset',
    backendKind: 'asset',
    title: '临时资产',
    position: { x: 0, y: 0 },
    size: null,
    zIndex: 1,
    activeVersionId: null,
    status: 'ready',
    data: { asset: source, ui: {} },
    createdAt: source.created_at,
    updatedAt: source.updated_at,
  }]
  deleteAssetMock.mockResolvedValueOnce({ code: 0, message: 'ok', data: null })

  await expect(store.deleteNodeKeys(['asset-83'])).resolves.toBe(1)

  expect(deleteAssetMock).toHaveBeenCalledWith(83)
  expect(store.assets).toEqual([])
  expect(store.nodeByKey('asset-83')).toBeUndefined()
})

it('persists the active video version without discarding scene metadata', async () => {
  const source = {
    id: 10,
    chapter_id: 2162,
    sequence: 1,
    metadata: { source: 'storyboard', workbench: { aspectRatio: '9:16' } },
    created_at: '2026-07-25T00:00:00.000Z',
    updated_at: '2026-07-25T00:00:00.000Z',
  }
  store.scenes = [source]
  store.videos[10] = [{
    id: 91,
    scene_id: 10,
    model_type: 1,
    status: TaskStatusEnum.COMPLETED,
    created_at: '2026-07-25T00:00:00.000Z',
    updated_at: '2026-07-25T00:00:00.000Z',
  }]
  updateSceneMock.mockResolvedValueOnce({
    code: 0,
    message: 'ok',
    data: {
      ...source,
      metadata: {
        source: 'storyboard',
        workbench: { aspectRatio: '9:16', activeVideoId: 91 },
      },
    },
  })

  await store.setActiveVideo(10, 91)

  expect(updateSceneMock).toHaveBeenCalledWith(10, {
    metadata: {
      source: 'storyboard',
      workbench: { aspectRatio: '9:16', activeVideoId: 91 },
    },
  })
  expect(store.scenes[0]?.metadata?.workbench).toMatchObject({ activeVideoId: 91 })
})

it('renders the adopted video result instead of always using the latest video', () => {
  const source = {
    id: 10,
    chapter_id: 2162,
    sequence: 1,
    metadata: { workbench: { activeVideoId: 91 } },
    created_at: '2026-07-25T00:00:00.000Z',
    updated_at: '2026-07-25T00:00:00.000Z',
  }
  store.chapter = {
    id: 2162,
    novel_id: 9,
    number: 1,
    name: '章节',
    created_at: source.created_at,
    updated_at: source.updated_at,
  }
  store.scenes = [source]
  store.videos[10] = [
    { id: 92, scene_id: 10, model_type: 3, status: TaskStatusEnum.PROCESSING, created_at: '', updated_at: '' },
    { id: 91, scene_id: 10, model_type: 1, status: TaskStatusEnum.COMPLETED, created_at: '', updated_at: '' },
  ]

  store.rebuildGraph()

  expect(store.nodeByKey('video-91')?.data.video).toMatchObject({ id: 91 })
  expect(store.nodeByKey('video-92')).toBeUndefined()
  expect(store.nodeByKey('shot-10')?.status).toBe('running')
  expect(store.edges.some(edge => edge.source === 'chapter' || edge.target === 'chapter')).toBe(false)
})

it('resumes polling a non-terminal video and refreshes its canvas state', async () => {
  store.chapter = {
    id: 2162,
    novel_id: 9,
    number: 1,
    name: '章节',
    created_at: '',
    updated_at: '',
  }
  store.scenes = [{ id: 10, chapter_id: 2162, sequence: 1, created_at: '', updated_at: '' }]
  store.videos[10] = [
    { id: 92, scene_id: 10, model_type: 3, status: TaskStatusEnum.PROCESSING, created_at: '', updated_at: '' },
  ]
  queryVideoMock.mockResolvedValueOnce({
    code: 0,
    message: 'ok',
    data: {
      id: 92,
      scene_id: 10,
      model_type: 3,
      status: TaskStatusEnum.COMPLETED,
      url: '/media/videos/92.mp4',
      created_at: '',
      updated_at: '',
    },
  })

  await store.resumeVideoPolling(10, 92)

  expect(queryVideoMock).toHaveBeenCalledWith(92, expect.any(AbortSignal))
  expect(store.videos[10]?.[0]).toMatchObject({ status: TaskStatusEnum.COMPLETED, url: '/media/videos/92.mp4' })
  expect(store.busySceneIds).not.toContain(10)
  expect(store.pollingVideoIds).not.toContain(92)
})

it('hides a generated video result through delete and restores it through history', async () => {
  store.nodes = [{
    id: 91,
    key: 'video-91',
    kind: 'video_result',
    backendKind: 'video_result',
    title: '视频结果',
    position: { x: 0, y: 0 },
    size: null,
    zIndex: 1,
    activeVersionId: null,
    status: 'ready',
    data: { video: { id: 91 }, ui: {} },
    createdAt: '',
    updatedAt: '',
  }]

  await expect(store.deleteNodeKeys(['video-91'])).resolves.toBe(1)
  expect(store.nodeByKey('video-91')?.data.ui).toMatchObject({ hidden: true })

  expect(store.undo()).toBe(true)
  expect(store.nodeByKey('video-91')?.data.ui).toEqual({})

  expect(store.redo()).toBe(true)
  expect(store.nodeByKey('video-91')?.data.ui).toMatchObject({ hidden: true })
})

it('batch-connects multiple selected assets and media nodes to a shot asset-input in one scene update and one undo step', async () => {
  store.chapter = { id: store.chapterId, novel_id: 9, number: 1, name: '本章', created_at: '', updated_at: '' }
  const assetA = { id: 101, novel_id: 9, asset_type: AssetTypeEnum.PERSON, canonical_name: '角色A', main_image: '/a.png', created_at: '', updated_at: '' }
  const assetB = { id: 102, novel_id: 9, asset_type: AssetTypeEnum.SCENE, canonical_name: '场景B', main_image: '/b.png', created_at: '', updated_at: '' }
  const scene = { id: 201, chapter_id: store.chapterId, sequence: 1, prompt: '镜1', asset_ids: [], metadata: {}, created_at: '', updated_at: '' }
  store.assets = [assetA, assetB]
  store.scenes = [scene]
  store.rebuildGraph()
  const note = store.addNote({ x: 10, y: 10 })
  const img = store.addUploadedMedia('image_media', { filename: 'ref.png', original_filename: '参考图.png', content_type: 'image/png' }, { x: 20, y: 20 })
  vi.mocked(api.updateScene).mockClear()
  vi.mocked(api.updateScene).mockResolvedValue({
    code: 0,
    message: 'ok',
    data: { ...scene, asset_ids: [101, 102] },
  })

  const count = store.connectMediaNodes(
    ['asset-101', 'asset-102', img.key, note.key, 'shot-201'],
    'shot-201',
    { sourceHandle: 'asset-output', targetHandle: 'asset-input' },
  )

  expect(count).toBe(3)
  await vi.waitFor(() => expect(api.updateScene).toHaveBeenCalledWith(201, expect.objectContaining({ asset_ids: [101, 102] }), undefined))
  expect(vi.mocked(api.updateScene).mock.calls.filter(([, patch]) => 'asset_ids' in patch)).toHaveLength(1)
  expect(store.mediaEdges.filter(edge => edge.target === 'shot-201')).toHaveLength(1)
  expect(store.mediaEdges.find(edge => edge.target === 'shot-201')?.source).toBe(img.key)
})

it('batch-connects multiple selected reference assets to another asset input port without duplicates', () => {
  store.chapter = { id: store.chapterId, novel_id: 9, number: 1, name: '本章', created_at: '', updated_at: '' }
  const a1 = { id: 111, novel_id: 9, asset_type: AssetTypeEnum.PERSON, canonical_name: '甲', main_image: '/1.png', created_at: '', updated_at: '' }
  const a2 = { id: 112, novel_id: 9, asset_type: AssetTypeEnum.PERSON, canonical_name: '乙', main_image: '/2.png', created_at: '', updated_at: '' }
  const target = { id: 113, novel_id: 9, asset_type: AssetTypeEnum.PERSON, canonical_name: '目标', main_image: '/3.png', created_at: '', updated_at: '' }
  store.assets = [a1, a2, target]
  store.rebuildGraph()

  const first = store.connectMediaNodes(
    ['asset-111', 'asset-112', 'asset-113', 'asset-111'],
    'asset-113',
    { sourceHandle: 'asset-output', targetHandle: 'asset-input' },
  )
  expect(first).toBe(2)
  expect(store.mediaEdges.filter(edge => edge.target === 'asset-113').map(edge => edge.source)).toEqual(['asset-111', 'asset-112'])

  // Re-connecting already-connected nodes is a no-op
  const second = store.connectMediaNodes(
    ['asset-111', 'asset-112'],
    'asset-113',
    { sourceHandle: 'asset-output', targetHandle: 'asset-input' },
  )
  expect(second).toBe(0)
})

it('revalidates cached models in the background and clears cache immediately on team switch', async () => {
  const { useAuthStore } = await import('@/features/auth/authStore')
  const auth = useAuthStore()
  auth.activeTeamId = 1

  const emptyBootstrap = (chapterId: number) => ({
    code: 0,
    message: 'ok',
    data: {
      chapter: { id: chapterId, novel_id: 9, number: chapterId, name: `第${chapterId}章`, created_at: '', updated_at: '' },
      project_config: { workflow_kind: 'script' as const, storyboard_enabled: false, aspect_ratio: '9:16', resolution: '720p', style_key: null, custom_style_prompt: '' },
      remake_source: null,
      assets: [{ id: 1, novel_id: 9, asset_type: AssetTypeEnum.PERSON, canonical_name: '苏灿', main_image: '/1.png', created_at: '', updated_at: '' }],
      scenes: [],
      videos: {},
      canvas_layout: null,
    },
  })

  const sampleVideoModel = {
    config_id: 11,
    name: '默认视频模型',
    model: 'h3_video',
    model_type: 'minimax_h3',
    concurrency: 2,
    capabilities: {
      resolutions: ['768p', '1080p'],
      aspect_ratios: ['16:9', '9:16'],
      aspect_ratios_by_mode: { reference: ['16:9', '9:16'] },
      output_formats: ['mp4'],
      generation_modes: ['reference'],
      duration_min: 4,
      duration_max: 30,
      duration_max_by_resolution: { '768p': 30, '1080p': 15 },
      supports_auto_duration: false,
      supports_audio: false,
      supports_return_last_frame: true,
      max_reference_images: 9,
      max_reference_videos: 0,
      max_reference_audios: 3,
      reference_video_duration_max: 15,
      reference_video_total_duration_max: 30,
      reference_audio_duration_max: 15,
      reference_audio_total_duration_max: 30,
      reference_image_formats: ['png'],
      reference_video_formats: ['mp4'],
      reference_video_codecs: ['h264'],
      reference_video_audio_codecs: ['aac'],
      reference_video_resolutions: ['720p'],
      reference_image_max_size_mb: 30,
      reference_video_max_size_mb: 100,
      reference_media_duration_min: 1,
      reference_media_ratio_min: 0.25,
      reference_media_ratio_max: 4,
      reference_media_side_min: 240,
      reference_media_side_max: 6000,
      reference_video_pixels_min: 57600,
      reference_video_pixels_max: 16777216,
      reference_video_fps_min: 15,
      reference_video_fps_max: 120,
      default_resolution: '768p',
      default_aspect_ratio: '16:9',
      default_output_format: 'mp4',
      default_generate_audio: false,
    },
  }

  vi.mocked(api.workbenchBootstrap).mockResolvedValueOnce(emptyBootstrap(1))
  vi.mocked(api.activeAssetGenerations).mockResolvedValue({ code: 0, message: 'ok', data: [] })
  vi.mocked(api.videoGenerationModels).mockResolvedValueOnce({ code: 0, message: 'ok', data: [sampleVideoModel] })
  vi.mocked(api.imageGenerationModels).mockResolvedValueOnce({ code: 0, message: 'ok', data: [] })

  await store.load(9, 1)
  expect(store.videoModelOptions).toHaveLength(1)

  // Second chapter load uses cached options immediately, then background-refreshes newly enabled models
  const updatedVideo = { ...sampleVideoModel, config_id: 88, name: '新启用视频模型' }
  vi.mocked(api.workbenchBootstrap).mockResolvedValueOnce(emptyBootstrap(2))
  vi.mocked(api.videoGenerationModels).mockResolvedValueOnce({ code: 0, message: 'ok', data: [sampleVideoModel, updatedVideo] })
  vi.mocked(api.imageGenerationModels).mockResolvedValueOnce({ code: 0, message: 'ok', data: [] })

  await store.load(9, 2)
  await vi.waitFor(() => expect(store.videoModelOptions).toHaveLength(2))

  // Switching team discards team 1's cached models immediately before loading team 2
  auth.activeTeamId = 2
  vi.mocked(api.workbenchBootstrap).mockResolvedValueOnce(emptyBootstrap(3))
  vi.mocked(api.videoGenerationModels).mockResolvedValueOnce({ code: 0, message: 'ok', data: [updatedVideo] })
  vi.mocked(api.imageGenerationModels).mockResolvedValueOnce({ code: 0, message: 'ok', data: [] })

  await store.load(9, 3)
  expect(store.videoModelOptions.map(m => m.config_id)).toEqual([88])
})
