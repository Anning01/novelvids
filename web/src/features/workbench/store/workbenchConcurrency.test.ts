import { createPinia, setActivePinia } from 'pinia'
import { expect, it, vi } from 'vitest'
import { api } from '@/api'
import { flushPromises } from '@vue/test-utils'
import { AssetTypeEnum, TaskStatusEnum } from '@/types'
import type { AiTask, Chapter, SingleResponse, WorkbenchBootstrap } from '@/types'
import { useWorkbenchStore } from './workbenchStore'

vi.mock('@/api', () => ({
  api: {
    workbenchBootstrap: vi.fn(),
    activeAssetGenerations: vi.fn().mockResolvedValue({ data: [] }),
    task: vi.fn(), generateAsset: vi.fn(), asset: vi.fn(),
    videoGenerationModels: vi.fn().mockResolvedValue({ data: [] }),
    imageGenerationModels: vi.fn().mockResolvedValue({ data: [] }),
  },
  retryableStatusError: () => false,
  sleep: vi.fn(),
}))

function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>((done) => { resolve = done })
  return { promise, resolve }
}

function chapter(id: number, name: string): Chapter {
  return {
    id,
    novel_id: 9,
    number: id,
    name,
    created_at: '2026-07-25T00:00:00.000Z',
    updated_at: '2026-07-25T00:00:00.000Z',
  }
}

it('ignores a chapter load that resolves after a newer load', async () => {
  setActivePinia(createPinia())
  const store = useWorkbenchStore()
  const first = deferred<SingleResponse<WorkbenchBootstrap>>()
  const second = deferred<SingleResponse<WorkbenchBootstrap>>()
  vi.mocked(api.workbenchBootstrap)
    .mockReturnValueOnce(first.promise)
    .mockReturnValueOnce(second.promise)

  const loadingFirst = store.load(9, 1)
  const loadingSecond = store.load(9, 2)
  second.resolve({ code: 0, message: 'ok', data: { chapter: chapter(2, '第二章'), assets: [], scenes: [], videos: {} } })
  await loadingSecond
  first.resolve({ code: 0, message: 'ok', data: { chapter: chapter(1, '第一章'), assets: [], scenes: [], videos: {} } })
  await loadingFirst

  expect(store.chapter?.id).toBe(2)
  expect(store.nodes[0]?.title).toContain('第二章')
  expect(store.chapterId).toBe(2)
})

it('aborts owned work without erasing successful canvas nodes', () => {
  setActivePinia(createPinia())
  const store = useWorkbenchStore()
  store.nodes = [{
    id: -1,
    key: 'note-1',
    kind: 'note',
    backendKind: 'note',
    title: '保留节点',
    position: { x: 0, y: 0 },
    size: null,
    zIndex: 1,
    activeVersionId: null,
    status: 'ready',
    data: { ui: {} },
    createdAt: '',
    updatedAt: '',
  }]
  store.assetGenerations = { 'asset-1': { assetId: 1 } }
  store.busySceneIds = [2]
  const controller = store.beginPendingWork()

  store.cancelPendingWork()

  expect(controller.signal.aborted).toBe(true)
  expect(store.pendingControllers).toEqual([])
  expect(store.busyAssetIds).toEqual([])
  expect(store.busySceneIds).toEqual([])
  expect(store.nodes.map(node => node.key)).toEqual(['note-1'])
})

it('uses the chapter request already started by the workflow page', async () => {
  setActivePinia(createPinia())
  const store = useWorkbenchStore()
  vi.mocked(api.workbenchBootstrap).mockClear()
  const request = deferred<SingleResponse<WorkbenchBootstrap>>()
  const loading = store.load(9, 1, request.promise)
  request.resolve({ code: 0, message: 'ok', data: { chapter: chapter(1, '共享章节'), assets: [], scenes: [], videos: {} } })
  await loading
  expect(api.workbenchBootstrap).not.toHaveBeenCalled()
  expect(store.chapter?.name).toBe('共享章节')
})

it('resumes a queued variant on load and retrieves its result without submitting another task', async () => {
  setActivePinia(createPinia())
  const store = useWorkbenchStore()
  const variant = { id: 2, asset_id: 1, name: '青年', images: [], created_at: '', updated_at: '' }
  const asset = { id: 1, novel_id: 9, canonical_name: '角色', asset_type: AssetTypeEnum.PERSON,
    created_at: '', updated_at: '', variants: [variant] }
  const bootstrap = { data: { chapter: chapter(10, '当前章'), assets: [asset], scenes: [], videos: {} }, code: 0, message: '' }
  const pending = deferred<SingleResponse<AiTask>>()
  const key = 'asset-1-variant-2'
  vi.mocked(api.activeAssetGenerations).mockResolvedValueOnce({ code: 0, message: '', data: [
    { asset_id: 1, variant_id: 2, task_id: 'task-2', status: TaskStatusEnum.QUEUED },
    { asset_id: 5, task_id: 'other-chapter', status: TaskStatusEnum.PROCESSING },
  ] })
  vi.mocked(api.task).mockReturnValueOnce(pending.promise)
  vi.mocked(api.asset).mockResolvedValueOnce({ code: 0, message: '', data: { ...asset, variants: [{ ...variant, images: ['/young.png'] }] } })
  await store.load(9, 10, Promise.resolve(bootstrap))
  expect(store.assetGenerations[key]?.status).toBe(TaskStatusEnum.QUEUED)
  expect(store.assetGenerations['asset-1']).toBeUndefined()
  expect(api.task).toHaveBeenCalledTimes(1)
  await store.generateAsset(1, 2)
  expect(api.generateAsset).not.toHaveBeenCalled()
  pending.resolve({ code: 0, message: '', data: { id: 'task-2', task_type: 1, status: TaskStatusEnum.COMPLETED, created_at: '' } })
  await flushPromises()
  expect(store.assets[0]?.variants?.[0]?.images).toEqual(['/young.png'])
  expect(store.assetGenerations).toEqual({})
})

it('recovers the failure of a submitted task that finished while the canvas was closed', async () => {
  setActivePinia(createPinia())
  const store = useWorkbenchStore()
  const asset = { id: 1, novel_id: 9, canonical_name: '角色', asset_type: AssetTypeEnum.PERSON, created_at: '', updated_at: '' }
  const bootstrap = { code: 0, message: '', data: { chapter: chapter(12, '当前章'), assets: [asset], scenes: [], videos: {} } }
  await store.load(9, 12, Promise.resolve(bootstrap))
  const task = { id: 'accepted', task_type: 1, status: TaskStatusEnum.PROCESSING, created_at: '' }
  const firstPoll = deferred<SingleResponse<AiTask>>()
  vi.mocked(api.generateAsset).mockResolvedValueOnce({ code: 0, message: '', data: task })
  vi.mocked(api.task).mockReturnValueOnce(firstPoll.promise)
  const generating = store.generateAsset(1)
  await flushPromises()
  store.cancelPendingWork()
  const finished = { code: 0, message: '', data: { ...task, status: TaskStatusEnum.FAILED, error_message: '图片被拒绝' } }
  firstPoll.resolve(finished)
  await generating
  vi.mocked(api.task).mockResolvedValueOnce(finished)
  await store.load(9, 12, Promise.resolve(bootstrap))
  await flushPromises()
  expect(store.assetGenerationErrors['asset-1']).toBe('图片被拒绝')
  expect(store.assetGenerations).toEqual({})
  expect(api.generateAsset).toHaveBeenCalledTimes(1)
})
