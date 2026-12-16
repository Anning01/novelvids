import { createPinia, setActivePinia } from 'pinia'
import { expect, it } from 'vitest'
import { AssetTypeEnum } from '@/types'
import { commonMarkerColor } from '../graph/nodeAppearance'
import type { WorkbenchNode } from '../types/workbenchTypes'
import { useWorkbenchStore } from './workbenchStore'

it('keeps group membership, name and colors across undo, redo and reloading an existing layout', () => {
  localStorage.clear()
  setActivePinia(createPinia())
  const store = useWorkbenchStore()
  const chapter: WorkbenchNode = {
    id: 7, key: 'chapter', kind: 'chapter', backendKind: 'chapter', title: 'chapter',
    position: { x: 10, y: 10 }, size: null, zIndex: 1, activeVersionId: null,
    status: 'ready', data: { ui: { pinned: true } }, createdAt: '', updatedAt: '',
  }
  store.novelId = 1
  store.chapterId = 7
  store.nodes.push(chapter)
  const note = store.addNote({ x: 200, y: 20 })
  const keys = [chapter.key, note.key]
  store.setNodeColors(keys, '#70a98a')
  expect(commonMarkerColor(store.nodes)).toBe('#70a98a')
  expect(store.nodeByKey(chapter.key)?.data.ui?.pinned).toBe(true)
  store.undo()
  expect(commonMarkerColor(store.nodes)).toBe('')
  store.redo()
  const group = store.addSection(keys, { x: 0, y: 0 }, { width: 600, height: 300 }, '#70a98a')
  store.renameSection(group.key, '  人物素材  ')
  store.renameSection(group.key, '  ')
  store.setNodeColors([group.key], '#d584b8')
  store.setNodeColors([chapter.key], '')
  expect(store.nodeByKey(chapter.key)?.data.ui?.pinned).toBe(true)

  setActivePinia(createPinia())
  const restored = useWorkbenchStore()
  restored.novelId = 1
  restored.chapterId = 7
  restored.nodes.push({ ...chapter, data: {} })
  restored.loadSavedLayout()
  expect(restored.nodeByKey(group.key)).toMatchObject({ title: '人物素材', data: { color: '#d584b8', node_keys: keys } })
  expect(restored.nodeByKey(note.key)?.data.color).toBe('#70a98a')
  expect(restored.nodeByKey(chapter.key)?.data.ui).toMatchObject({ color: '', pinned: true })
})

it('marks legacy ungrouped local layouts for upgrade once, then respects manual ungrouping afterwards', () => {
  localStorage.clear()
  setActivePinia(createPinia())
  const store = useWorkbenchStore()
  store.novelId = 1
  store.chapterId = 18
  store.chapter = { id: 18, novel_id: 1, number: 1, name: '第一章', created_at: '', updated_at: '' }
  store.assets = [{ id: 1, novel_id: 1, asset_type: AssetTypeEnum.PERSON, canonical_name: '苏武', created_at: '', updated_at: '' }]
  store.scenes = [{ id: 10, chapter_id: 18, sequence: 1, prompt: '', created_at: '', updated_at: '' }]
  store.rebuildGraph()

  // Simulate an older local layout persisted before automatic workflow grouping existed
  localStorage.setItem(store.layoutKey(), JSON.stringify({
    version: 2,
    viewport: { x: -40, y: -20, zoom: 0.7 },
    canvasSize: { width: 0, height: 0 },
    nodes: { 'shot-10': { position: { x: 900, y: 80 }, size: null, zIndex: 1, ui: {} } },
    manualNodes: [],
    manualEdges: [],
  }))
  store.loadSavedLayout()
  expect(store.needsInitialWorkflowGroups).toBe(true)

  // Once autoGrouped has been recorded, removing all sections manually is preserved on reload
  store.autoGrouped = true
  store.persistLayout()
  setActivePinia(createPinia())
  const reloaded = useWorkbenchStore()
  reloaded.novelId = 1
  reloaded.chapterId = 18
  reloaded.chapter = store.chapter
  reloaded.assets = store.assets
  reloaded.scenes = store.scenes
  reloaded.rebuildGraph()
  reloaded.loadSavedLayout()
  expect(reloaded.autoGrouped).toBe(true)
  expect(reloaded.needsInitialWorkflowGroups).toBe(false)
})
