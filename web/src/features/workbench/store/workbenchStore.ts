import { nodeMarkerColor } from '../graph/nodeAppearance'

import { sheetReference, includeSheet, unbindSheet, SHEET_ID } from '@/shared/storyboardSheetReference'
import { tr } from '@/i18n'
import { defineStore } from 'pinia'
import { markRaw } from 'vue'
import { api, mediaUrl, persistedMediaRef, retryableStatusError } from '@/api'
import { catalogApi, type CatalogResource } from '@/features/resource-library/catalog'
import { libraryApi } from '@/features/resource-library/api'
import type { VideoResource } from '@/features/resource-library/types'
import { readVideoReferenceMedia, referencedVideoMedia, videoReferenceMentionSyntax } from '@/shared/scenePromptReferences'
import {
  deduplicateReferenceMedia,
  isAutoSceneReferenceEdge,
  isAutoSceneReferenceNode,
  materializeSceneReferenceNodes,
  referencesMatch,
  sceneReferenceFromNode,
  shotCompletedActiveVideo,
} from '../graph/sceneReferenceMediaSync'
import { readSceneVariantBindings, selectedVariantIds, compactVariantSelection } from '@/shared/sceneAssetSelection'
import { disambiguateMaterialMentionNames } from '../components/materialMentionTypes'
import type { VideoReferenceMedia } from '@/types'
import { notice } from '@/shared/notice'
import { toGroupedWorkbenchOption } from '@/shared/groupedModelOptions'
import { confirmAssetDeletion } from '@/shared/confirmCreativeDeletion'
import type { AiTask, Asset, AssetActiveGeneration, AssetVariant, AudioReference, Chapter, DigitalHuman, EnumItem, ImageGenerationModel, Scene, Video, VideoGenerationModel, WorkbenchBootstrap, WorkbenchProjectConfig, WorkbenchRemakeSource, WorkbenchRemakeTask } from '@/types'
import { AssetTypeEnum, TaskStatusEnum } from '@/types'
import type { ImageAnnotation, NodeSize, Point, UploadedMediaData, WorkbenchEdge, WorkbenchNode, WorkbenchViewport } from '../types/workbenchTypes'
import { sceneAssetIds } from '../graph/sceneAssets'
import { activeVideoForScene, isTerminalVideo, sceneHasRunningVideo, sceneWithActiveVideo } from '../graph/videoVersions'
import { assetImageMediaMetadata, assetSelectedImageCandidates, assetForWorkbenchNode, assetNodeKey, assetTypeLabel, isReusableAssetPlaceholder, patchAssetImageMediaMetadata, REUSABLE_ASSET_PLACEHOLDER_KEY } from '../config/assetConfig'
import { newImageSettings, newVideoSettings } from '../config/generationPreferences'
import { useAuthStore } from '@/features/auth/authStore'
import { normalizeWatermarkConfig, type WatermarkConfig } from '../config/watermarkConfig'
import { moveOrder, normalizeComposerConfig, orderedComposerInputs, type ComposerConfig, type ComposerMoveDirection } from '../config/composerConfig'
import { nodeCapabilities } from '../config/nodeCapabilities'
import { workbenchNodeHandles } from '../graph/handleCapabilities'
import { isAbortError, pollUntilTerminal, WorkbenchLoadEpoch } from '../execution/workbenchAsync'
import { hasWorkflowLayoutChanges, isWorkflowGroupSection } from '../layout/workflowGroupLayout'
import { isManualNodeKind, parseWorkbenchState, type SavedNodeLayout, serializeWorkbenchState, WORKBENCH_LAYOUT_VERSION } from './workbenchPersistence'

type AssetTask = Pick<AiTask, 'id' | 'error_message'> & { status?: TaskStatusEnum }
interface AssetGeneration {
  assetId: number
  taskId?: string
  status?: TaskStatusEnum
}

type CopiedNode = WorkbenchNode & { inputs: WorkbenchEdge[] }

interface HistorySnapshot {
  nodes: Record<string, { position: Point; size: NodeSize | null; zIndex: number; ui: Record<string, unknown> }>
  manualNodes: WorkbenchNode[]
  manualEdges: WorkbenchEdge[]
  selectedNodeKeys: string[]
  selectedEdgeKeys: string[]
  viewport: WorkbenchViewport
}
interface CreatedAssetHistory {
  createdAssetId: number
  previousSelection: string[]
  previousEdgeSelection: string[]
  archivedLayout?: Pick<HistorySnapshot, 'nodes' | 'manualEdges'>
}
interface SceneArchiveHistory {
  sceneArchiveIds: number[]
  selectionBeforeCreation?: Pick<HistorySnapshot, 'selectedNodeKeys' | 'selectedEdgeKeys'>
  removedKeys: string[]
  hiddenKeys: string[]
  layout: HistorySnapshot
}
type HistoryEntry = HistorySnapshot | CreatedAssetHistory | SceneArchiveHistory
type HistoryDirection = 'undo' | 'redo'

const terminal = new Set([TaskStatusEnum.COMPLETED, TaskStatusEnum.FAILED, TaskStatusEnum.CANCELLED])
const uploadedMediaKinds = new Set<WorkbenchNode['kind']>(['image_media', 'video_media', 'audio_media'])
const defaultProjectConfig = (): WorkbenchProjectConfig => ({ workflow_kind: 'script', aspect_ratio: '9:16', resolution: '720p', style_key: null, custom_style_prompt: null })
const now = () => new Date().toISOString()
const cloneValue = <T>(value: T): T => JSON.parse(JSON.stringify(value)) as T
const isPersistableManualNode = (item: Pick<WorkbenchNode, 'kind' | 'data'>) => isManualNodeKind(item.kind) && !isAutoSceneReferenceNode(item)
const mediaTitle = (filename: string) => filename.replace(/\.[^.]+$/, '') || filename
const uploadedUrl = (uploaded: { filename: string; url?: string }): string => (
  uploaded.url || mediaUrl(`/media/${encodeURIComponent(uploaded.filename)}`)
)

// New automatic cards need space before the browser measures them. A 384px
// portrait card is 683px tall; the remaining space holds its floating toolbar.
const MEDIA_ROW_STEP = 800
const MEDIA_ROW_GAP = 104
const ASSET_COLUMN_X = 552

function placeNewMediaNodes(nodes: WorkbenchNode[], existingKeys: Set<string>) {
  const isVariant = (item: WorkbenchNode) => item.kind === 'asset' && typeof item.data.variant_id === 'number'
  const media = nodes.filter(item => item.kind === 'asset' || item.kind === 'shot')
  const added = media.filter(item => !existingKeys.has(item.key) && (existingKeys.size || isVariant(item)))
  if (!added.length) return
  const addedKeys = new Set(added.map(item => item.key))
  const columns = new Map<number, { right: number; bottom: number }>()
  const parentX = new Map(media.filter(item => item.kind === 'asset' && !isVariant(item)).map(item => [item.id, item.position.x]))
  let assetBottom = 0
  const width = (item: WorkbenchNode) => item.size?.width ?? (item.kind === 'shot' ? 544 : 384)
  const reserve = (item: WorkbenchNode) => {
    const left = item.position.x
    const previous = columns.get(left)
    const bottom = item.position.y + (item.size?.height ?? MEDIA_ROW_STEP - MEDIA_ROW_GAP)
    columns.set(left, { right: Math.max(previous?.right ?? left, left + width(item)), bottom: Math.max(previous?.bottom ?? bottom, bottom) })
    if (item.kind === 'asset') assetBottom = Math.max(assetBottom, bottom)
  }
  media.filter(item => !addedKeys.has(item.key)).forEach(reserve)
  for (const item of [...added.filter(node => !isVariant(node)), ...added.filter(isVariant)]) {
    const x = isVariant(item) ? parentX.get(item.id) ?? item.position.x : item.position.x
    let y = isVariant(item) ? assetBottom + MEDIA_ROW_GAP : item.position.y
    for (const [left, column] of columns) {
      if (left < x + width(item) && x < column.right) y = Math.max(y, column.bottom + MEDIA_ROW_GAP)
    }
    item.position = { x, y }
    reserve(item)
  }
}

function nextMediaEdgeStamp(edges: WorkbenchEdge[]) {
  let stamp = Date.now()
  while (edges.some(item => item.key === `media-edge-${stamp}`)) stamp++
  return stamp
}

function node(id: number, key: string, kind: WorkbenchNode['kind'], title: string, position: Point, data: Record<string, unknown>): WorkbenchNode {
  const timestamp = now()
  return { id, key, kind, backendKind: kind, title, position, size: null, zIndex: 1, activeVersionId: null, status: 'ready', data, createdAt: timestamp, updatedAt: timestamp }
}
function edge(id: number, key: string, source: string, target: string, type: WorkbenchEdge['type'], orderIndex = 0): WorkbenchEdge {
  const timestamp = now()
  return { id, key, source, target, type, backendType: type, sourceHandle: null, targetHandle: null, orderIndex, config: null, createdAt: timestamp, updatedAt: timestamp }
}

export const useWorkbenchStore = defineStore('novel-workbench', {
  state: () => ({
    loading: false,
    chapterId: 0,
    novelId: 0,
    chapter: null as Chapter | null,
    projectConfig: defaultProjectConfig(),
    remakeSource: null as WorkbenchRemakeSource | null,
    assets: [] as Asset[],
    scenes: [] as Scene[],
    videos: {} as Record<number, Video[]>,
    modelOptions: [] as EnumItem[],
    videoModelOptions: [] as VideoGenerationModel[],
    imageModelOptions: [] as ImageGenerationModel[],
    cachedModelsTeamKey: null as string | null,
    nodes: [] as WorkbenchNode[],
    removedAgentDrafts: {} as Record<string, WorkbenchNode>,
    edges: [] as WorkbenchEdge[],
    selectedNodeKeys: [] as string[],
    selectedEdgeKeys: [] as string[],
    clipboardNode: null as CopiedNode | null,
    history: [] as HistoryEntry[],
    future: [] as HistoryEntry[],
    pendingHistory: null as Promise<boolean> | null,
    busySceneIds: [] as number[],
    assetGenerations: {} as Record<string, AssetGeneration>,
    assetGenerationErrors: {} as Record<string, string>,
    busyComposerKeys: [] as string[],
    manualNodes: [] as WorkbenchNode[],
    mediaEdges: [] as WorkbenchEdge[],
    viewport: { x: 0, y: 0, zoom: 1 } as WorkbenchViewport,
    loadedLayoutSize: null as NodeSize | null,
    autoGrouped: false,
    needsInitialWorkflowGroups: false,
    pendingGroupedKeys: [] as string[],
    loadEpoch: markRaw(new WorkbenchLoadEpoch()),
    pendingControllers: [] as AbortController[],
    pendingSceneSaves: markRaw(new Map<number, Promise<void>>()),
    pollingVideoIds: [] as number[],
    pollingRemakeTaskId: null as string | null,
  }),
  getters: {
    busyAssetIds: state => Object.values(state.assetGenerations).map(item => item.assetId),
    nodesByKey: state => new Map(state.nodes.map(item => [item.key, item])),
    canUndo: state => state.history.length > 0,
    canRedo: state => state.future.length > 0,
  },
  actions: {
    nodeByKey(key: string) { return this.nodesByKey.get(key) },
    beginPendingWork() {
      const controller = markRaw(new AbortController())
      this.pendingControllers.push(controller)
      return controller
    },
    finishPendingWork(controller: AbortController) {
      this.pendingControllers = this.pendingControllers.filter(item => item !== controller)
    },
    cancelPendingWork() {
      this.loadEpoch.begin()
      this.pendingControllers.forEach(controller => controller.abort())
      this.pendingControllers = []
      this.pollingVideoIds = []
      this.pollingRemakeTaskId = null
      this.assetGenerations = {}
      this.busySceneIds = []
      this.busyComposerKeys = []
      this.loading = false
    },
    layoutKey() { return `novelvids:canvas:${this.chapterId}:layout:v${WORKBENCH_LAYOUT_VERSION}` },
    legacyLayoutKey() { return `novelvids:canvas:${this.chapterId}:layout:v1` },
    capture(): HistorySnapshot {
      return {
        nodes: Object.fromEntries(this.nodes.map(item => [item.key, {
          position: { ...item.position }, size: item.size ? { ...item.size } : null, zIndex: item.zIndex,
          ui: { ...((item.data.ui as Record<string, unknown>) || {}) },
        }])),
        manualNodes: cloneValue(this.nodes.filter(isPersistableManualNode)),
        manualEdges: cloneValue(this.mediaEdges),
        selectedNodeKeys: [...this.selectedNodeKeys],
        selectedEdgeKeys: [...this.selectedEdgeKeys],
        viewport: { ...this.viewport },
      }
    },
    restore(snapshot: HistorySnapshot) {
      const submitted = new Map(this.nodes.filter(item => item.kind === 'video_enhancement' && item.data.export_id).map(item => [item.key, item.data]))
      const frozenInputs = this.mediaEdges.filter(item => submitted.has(item.target))
      const automaticNodes = this.nodes.filter(item => !isPersistableManualNode(item))
      this.manualNodes = cloneValue(snapshot.manualNodes).map(item => submitted.has(item.key)
        ? { ...item, data: cloneValue(submitted.get(item.key)!) } : item)
      this.nodes = [...automaticNodes, ...this.manualNodes]
      this.nodes.forEach((item) => {
        const saved = snapshot.nodes[item.key]
        if (!saved) return
        item.position = { ...saved.position }; item.size = saved.size ? { ...saved.size } : null; item.zIndex = saved.zIndex
        item.data.ui = { ...saved.ui }
      })
      const automaticEdges = this.edges.filter(item => !item.key.startsWith('media-edge-'))
      this.mediaEdges = [
        ...cloneValue(snapshot.manualEdges).filter(item => !submitted.has(item.target)),
        ...cloneValue(frozenInputs).filter(item => this.nodeByKey(item.source) && this.nodeByKey(item.target)),
      ]
      this.edges = [...automaticEdges, ...this.mediaEdges.filter(item => this.nodeByKey(item.source) && this.nodeByKey(item.target))]
      this.selectedNodeKeys = snapshot.selectedNodeKeys.filter(key => Boolean(this.nodeByKey(key)))
      this.selectedEdgeKeys = snapshot.selectedEdgeKeys.filter(key => this.edges.some(item => item.key === key))
      this.viewport = { ...snapshot.viewport }
      this.persistLayout()
    },
    recordHistory(entry: HistoryEntry) {
      this.future = []
      this.history.push(entry)
      if (this.history.length > 60) this.history.shift()
    },
    checkpoint() {
      const snapshot = this.capture()
      const previous = this.history.at(-1)
      if (previous && JSON.stringify(previous) === JSON.stringify(snapshot)) { this.future = []; return }
      this.recordHistory(snapshot)
    },
    queueHistoryAction(action: () => boolean | Promise<boolean>): Promise<boolean> {
      const epoch = this.loadEpoch.snapshot()
      const start = () => this.loadEpoch.isCurrent(epoch) ? action() : false
      const work = (this.pendingHistory ?? Promise.resolve()).then(start).catch(error => {
        if (this.loadEpoch.isCurrent(epoch)) notice.error(error instanceof Error ? error.message : tr('操作失败'))
        return false
      }).finally(() => {
        if (this.pendingHistory === work) this.pendingHistory = null
      })
      this.pendingHistory = markRaw(work)
      return work
    },
    undo() { return this.travelHistory('undo') },
    redo() { return this.travelHistory('redo') },
    travelHistory(direction: HistoryDirection): boolean | Promise<boolean> {
      const from = direction === 'undo' ? 'history' : 'future'
      const to = direction === 'undo' ? 'future' : 'history'
      const move = () => {
        const entry = this[from].at(-1)
        if (!entry) return false
        if ('sceneArchiveIds' in entry) return this.replaySceneArchive(direction, entry)
        if ('createdAssetId' in entry) return this.replayCreatedAsset(direction, entry)
        const current = this.capture()
        this.restore(entry)
        this[from].pop()
        this[to].push(current)
        return true
      }
      const entry = this[from].at(-1)
      return this.pendingHistory || (entry && ('createdAssetId' in entry || 'sceneArchiveIds' in entry)) ? this.queueHistoryAction(move) : move()
    },
    async replayCreatedAsset(direction: HistoryDirection, entry: CreatedAssetHistory) {
      const epoch = this.loadEpoch.snapshot()
      const id = entry.createdAssetId
      const key = assetNodeKey(id)
      const belongs = (nodeKey: string) => nodeKey === key || nodeKey.startsWith(key + '-variant-')
      const touches = (edge: WorkbenchEdge) => belongs(edge.source) || belongs(edge.target)
      const undoing = direction === 'undo'
      if (undoing) {
        await api.archiveAsset(id)
        if (!this.loadEpoch.isCurrent(epoch)) return false
        const layout = this.capture()
        entry.archivedLayout = {
          nodes: Object.fromEntries(Object.entries(layout.nodes).filter(([key]) => belongs(key))),
          manualEdges: layout.manualEdges.filter(touches),
        }
        this.assets = this.assets.filter(asset => asset.id !== id)
        this.mediaEdges = this.mediaEdges.filter(edge => !touches(edge))
        this.rebuildGraph()
        this.selectedNodeKeys = entry.previousSelection.filter(k => this.nodesByKey.has(k))
        this.selectedEdgeKeys = entry.previousEdgeSelection.filter(k => this.edges.some(edge => edge.key === k))
      } else {
        const layout = entry.archivedLayout!
        const restored = (await api.restoreAsset(id)).data
        if (!this.loadEpoch.isCurrent(epoch)) return false
        this.assets = [...this.assets.filter(asset => asset.id !== id), restored]
        this.rebuildGraph()
        for (const node of this.nodes) {
          const saved = layout.nodes[node.key]
          if (!belongs(node.key) || !saved) continue
          node.position = saved.position; node.size = saved.size; node.zIndex = saved.zIndex
          node.data.ui = { ...saved.ui }
        }
        for (const edge of layout.manualEdges) {
          if (!this.nodesByKey.has(edge.source) || !this.nodesByKey.has(edge.target)) continue
          this.mediaEdges.push(edge)
          this.edges.push(edge)
        }
        this.selectNode(key)
      }
      this.finishRemoteHistory(direction, entry)
      this.persistLayout()
      return true
    },
    finishRemoteHistory(direction: HistoryDirection, entry: CreatedAssetHistory | SceneArchiveHistory) {
      const undoing = direction === 'undo'
      const from = undoing ? this.history : this.future
      const index = from.indexOf(entry)
      if (index >= 0) from.splice(index, 1)
      if (!undoing) this.history.push(entry)
      else if (index === from.length) this.future.push(entry)
    },
    async replaySceneArchive(direction: HistoryDirection, entry: SceneArchiveHistory) {
      const epoch = this.loadEpoch.snapshot()
      const selection = entry.selectionBeforeCreation
      const restoring = selection ? direction === 'redo' : direction === 'undo'
      const { data } = await api.changeSceneArchive(this.chapterId, entry.sceneArchiveIds, restoring ? 'restore' : 'archive')
      if (!this.loadEpoch.isCurrent(epoch)) return false
      if (selection && !restoring) {
        entry.layout = this.capture()
        entry.removedKeys = entry.sceneArchiveIds.flatMap(id => [
          `shot-${id}`, ...(this.videos[id] ?? []).map(video => `video-${video.id}`),
        ])
      }
      this.applySceneArchive(data, entry, restoring)
      if (selection && !restoring) {
        this.selectedNodeKeys = selection.selectedNodeKeys.filter(key => this.nodesByKey.has(key))
        this.selectedEdgeKeys = selection.selectedEdgeKeys.filter(key => this.edges.some(edge => edge.key === key))
      }
      this.finishRemoteHistory(direction, entry)
      return true
    },
    applySceneArchive(scenes: Scene[], entry: SceneArchiveHistory, restoring: boolean) {
      const affected = new Set(entry.removedKeys)
      const touches = (edge: WorkbenchEdge) => affected.has(edge.source) || affected.has(edge.target)
      const layout = this.capture()
      layout.manualNodes = layout.manualNodes.filter(node => !affected.has(node.key))
      layout.manualEdges = layout.manualEdges.filter(edge => !touches(edge))
      if (restoring) {
        layout.manualNodes.push(...entry.layout.manualNodes.filter(node => affected.has(node.key)))
        for (const section of entry.layout.manualNodes.filter(isWorkflowGroupSection)) {
          const members = Array.isArray(section.data.node_keys) ? section.data.node_keys : []
          if (members.some(key => typeof key === 'string' && affected.has(key))
            && !layout.manualNodes.some(existing => existing.key === section.key)) {
            layout.manualNodes.push(cloneValue({ ...section, data: { ...section.data, node_keys: [] } }))
          }
        }
        for (const key of [...affected, ...entry.hiddenKeys]) {
          if (entry.layout.nodes[key]) layout.nodes[key] = entry.layout.nodes[key]
        }
        layout.manualEdges.push(...entry.layout.manualEdges.filter(touches))
        layout.selectedNodeKeys = entry.layout.selectedNodeKeys
        layout.selectedEdgeKeys = entry.layout.selectedEdgeKeys
      } else {
        for (const key of entry.hiddenKeys) {
          if (layout.nodes[key]) layout.nodes[key].ui.hidden = true
        }
        layout.selectedNodeKeys = layout.selectedNodeKeys.filter(key => !entry.hiddenKeys.includes(key))
      }
      for (const section of layout.manualNodes.filter(node => node.kind === 'section')) {
        const kept = ((section.data.node_keys ?? []) as string[]).filter(key => !affected.has(key))
        const original = entry.layout.manualNodes.find(node => node.key === section.key)
        const members = (original?.data.node_keys ?? []) as string[]
        section.data.node_keys = restoring ? [...kept, ...members.filter(key => affected.has(key))] : kept
      }
      layout.manualNodes = layout.manualNodes.filter(node => !isWorkflowGroupSection(node)
        || ((node.data.node_keys as string[] | undefined)?.length ?? 0) > 0)
      this.scenes = scenes
      this.rebuildGraph()
      const visibleKeys = new Set([...this.nodes.filter(node => !isPersistableManualNode(node)), ...layout.manualNodes].map(node => node.key))
      layout.manualEdges = layout.manualEdges.filter(edge => visibleKeys.has(edge.source) && visibleKeys.has(edge.target))
      this.restore(layout)
    },
    persistLayout() {
      try {
        localStorage.setItem(this.layoutKey(), serializeWorkbenchState({
          version: WORKBENCH_LAYOUT_VERSION,
          ...(this.autoGrouped ? { autoGrouped: true } : {}),
          viewport: this.viewport,
          canvasSize: { width: 0, height: 0 },
          nodes: Object.fromEntries(this.nodes.map(item => [item.key, {
            position: item.position, size: item.size, zIndex: item.zIndex, ui: item.data.ui || {},
            assetGenerationTaskId: this.assetGenerations[item.key]?.taskId,
            assetGenerationError: this.assetGenerationErrors[item.key],
          }])),
          manualNodes: this.nodes.filter(isPersistableManualNode),
          manualEdges: this.mediaEdges,
        }))
      } catch { /* ignore unavailable storage */ }
    },
    loadSavedLayout(imported?: Record<string, unknown> | null) {
      try {
        const current = localStorage.getItem(this.layoutKey())
        const legacy = current ? null : localStorage.getItem(this.legacyLayoutKey())
        const fromLocalStorage = Boolean(current || legacy)
        const saved = parseWorkbenchState(current || legacy || (imported ? JSON.stringify(imported) : ''))
        if (!saved) {
          this.autoGrouped = false
          this.needsInitialWorkflowGroups = true
          this.pendingGroupedKeys = []
          return
        }
        const hasSections = saved.manualNodes.some(item => item.kind === 'section')
        const hasImportedFraming = !fromLocalStorage && (
          Object.keys(saved.nodes).length > 0
          || (saved.canvasSize.width > 0 && saved.canvasSize.height > 0)
        )
        this.autoGrouped = Boolean(saved.autoGrouped || hasSections || hasImportedFraming)
        this.needsInitialWorkflowGroups = !this.autoGrouped && !hasSections
        this.loadedLayoutSize = saved.canvasSize
        this.viewport = saved.viewport
        this.manualNodes = saved.manualNodes.filter(isPersistableManualNode)
        this.mediaEdges = saved.manualEdges
        this.nodes.push(...this.manualNodes.filter(item => !this.nodes.some(current => current.key === item.key)))
        this.rebuildGraph()
        this.nodes.forEach((item) => {
          const value = saved.nodes[item.key]
          if (item.kind === 'asset' && typeof value?.assetGenerationError === 'string') {
            this.assetGenerationErrors[item.key] = value.assetGenerationError
          }
          if (value) { item.position = value.position; if (value.size !== undefined && item.kind !== 'image_media' && item.kind !== 'video_media') item.size = value.size; item.zIndex = value.zIndex; item.data.ui = value.ui }
        })
        const savedNodeKeys = new Set(Object.keys(saved.nodes))
        placeNewMediaNodes(this.nodes, savedNodeKeys)
        this.pendingGroupedKeys = !this.needsInitialWorkflowGroups && this.nodes.some(isWorkflowGroupSection)
          ? this.nodes.filter(item => !savedNodeKeys.has(item.key)).map(item => item.key)
          : []
        if (!current && legacy) localStorage.setItem(this.layoutKey(), serializeWorkbenchState(saved))
        if (current || legacy) return saved.nodes
      } catch { /* ignore invalid local layout */ }
    },
    async load(novelId: number, chapterId: number, bootstrap?: ReturnType<typeof api.workbenchBootstrap>) {
      const epoch = this.loadEpoch.begin()
      this.pendingHistory = null
      this.loadedLayoutSize = null
      this.autoGrouped = false
      this.needsInitialWorkflowGroups = false
      this.pendingGroupedKeys = []
      if (this.clipboardNode?.kind === 'asset' && (this.novelId !== novelId || this.chapterId !== chapterId)) this.clipboardNode = null
      this.loading = true; this.novelId = novelId; this.chapterId = chapterId
      this.assetGenerationErrors = {}
      this.removedAgentDrafts = {}
      this.nodes = []; this.edges = []; this.manualNodes = []; this.mediaEdges = []; this.history = []; this.future = []; this.assetGenerations = {}; this.busySceneIds = []; this.busyComposerKeys = []; this.pollingVideoIds = []; this.pollingRemakeTaskId = null; this.projectConfig = defaultProjectConfig(); this.remakeSource = null; this.viewport = { x: 0, y: 0, zoom: 1 }; this.clearSelection()
      let teamKey = ''
      try {
        teamKey = String(useAuthStore().activeTeamId ?? '')
      } catch {
        teamKey = ''
      }
      if (this.cachedModelsTeamKey !== teamKey) {
        this.videoModelOptions = []
        this.imageModelOptions = []
        this.modelOptions = []
        this.cachedModelsTeamKey = null
      }
      const hasCachedModels = this.cachedModelsTeamKey === teamKey
        && (this.videoModelOptions.length > 0 || this.imageModelOptions.length > 0)
      try {
        const [bootstrapResponse, videoConfigResponse, imageConfigResponse, activeGenerations] = await Promise.all([
          bootstrap ?? api.workbenchBootstrap(novelId, chapterId),
          hasCachedModels ? Promise.resolve({ data: this.videoModelOptions }) : api.videoGenerationModels(),
          hasCachedModels ? Promise.resolve({ data: this.imageModelOptions }) : api.imageGenerationModels(),
          api.activeAssetGenerations(novelId),
        ])
        if (!this.loadEpoch.isCurrent(epoch)) return
        this.chapter = bootstrapResponse.data.chapter
        this.projectConfig = bootstrapResponse.data.project_config || defaultProjectConfig()
        this.remakeSource = bootstrapResponse.data.remake_source || null
        this.assets = bootstrapResponse.data.assets
        this.scenes = bootstrapResponse.data.scenes
        this.videoModelOptions = videoConfigResponse.data
        this.modelOptions = this.videoModelOptions.map(item => toGroupedWorkbenchOption(item))
        this.imageModelOptions = imageConfigResponse.data
        this.cachedModelsTeamKey = teamKey
        this.videos = bootstrapResponse.data.videos
        this.rebuildGraph()
        const savedNodes = this.loadSavedLayout(bootstrapResponse.data.canvas_layout)
        this.resumeAssetGenerations(activeGenerations.data, savedNodes)
        if (hasCachedModels) {
          void Promise.all([
            Promise.resolve(api.videoGenerationModels()),
            Promise.resolve(api.imageGenerationModels()),
          ]).then(([freshVideos, freshImages]) => {
            if (!this.loadEpoch.isCurrent(epoch) || !freshVideos?.data || !freshImages?.data) return
            const changed = JSON.stringify(freshVideos.data) !== JSON.stringify(this.videoModelOptions)
              || JSON.stringify(freshImages.data) !== JSON.stringify(this.imageModelOptions)
            this.videoModelOptions = freshVideos.data
            this.modelOptions = this.videoModelOptions.map(item => toGroupedWorkbenchOption(item))
            this.imageModelOptions = freshImages.data
            this.cachedModelsTeamKey = teamKey
            if (changed) {
              for (const item of this.nodes) {
                if (item.kind === 'shot') {
                  item.data = { ...item.data, modelOptions: this.modelOptions, videoModelOptions: this.videoModelOptions }
                } else if (item.kind === 'asset') {
                  item.data = { ...item.data, imageModelOptions: this.imageModelOptions }
                }
              }
            }
          }).catch(() => undefined)
        }
        Object.entries(this.videos).forEach(([sceneId, videos]) => videos
          .filter(video => !isTerminalVideo(video))
          .forEach(video => { void this.resumeVideoPolling(Number(sceneId), video.id) }))
        const remakeTask = this.remakeSource?.analysis_task
        if (remakeTask && !terminal.has(remakeTask.status)) void this.resumeRemakeAnalysis()
      } finally {
        if (this.loadEpoch.isCurrent(epoch)) this.loading = false
      }
    },
    rebuildGraph() {
      if (!this.chapter) return
      const nodes: WorkbenchNode[] = [node(this.chapter.id, 'chapter', 'chapter', tr('第 {p0} 章 · {p1}', { p0: this.chapter.number, p1: this.chapter.name }), { x: 80, y: 80 }, { chapter: this.chapter, presentation: 'note', layout_family: 'note', layout_lane: 'note' })]
      const edges: WorkbenchEdge[] = []
      const projectDefaults = {
        aspectRatio: this.projectConfig.aspect_ratio || '9:16',
        resolution: this.projectConfig.resolution || '720p',
      }
      let assetColumnX = ASSET_COLUMN_X
      if (this.remakeSource) {
        const sourceKey = `remake-source-${this.remakeSource.id}`
        nodes.push(node(this.remakeSource.id, sourceKey, 'source_video', tr('来源视频 · 第 {p0} 集', { p0: this.remakeSource.episode_number }), { x: assetColumnX, y: 80 }, {
          source: this.remakeSource,
          url: mediaUrl(this.remakeSource.media_url),
          layout_family: 'source',
          layout_lane: 'source',
          ui: {},
        }))
        assetColumnX += 560
        const task = this.remakeSource.analysis_task
        if (task && task.status !== TaskStatusEnum.COMPLETED) {
          const taskKey = `remake-analysis-${task.id}`
          const taskNode = node(-this.remakeSource.id, taskKey, 'ai_decomposition', tr('AI 视频拆解'), { x: assetColumnX, y: 80 }, {
            sourceId: this.remakeSource.id,
            task,
            layout_family: 'operation',
            layout_lane: 'operation',
            ui: {},
          })
          taskNode.status = task.status === TaskStatusEnum.FAILED || task.status === TaskStatusEnum.CANCELLED
            ? 'failed'
            : 'running'
          nodes.push(taskNode)
          assetColumnX += 432
          edges.push(edge(100000 + this.remakeSource.id, `${sourceKey}-${taskKey}`, sourceKey, taskKey, 'output_binding'))
        }
      }
      const validAssetIds = new Set(this.assets.map(asset => asset.id))
      let assetIndex = 0
      this.assets.forEach((asset, baseIndex) => {
        const versions = [undefined, ...(asset.variants || [])]
        versions.forEach(variant => {
          const index = assetIndex++
          const item = node(asset.id, assetNodeKey(asset.id, variant?.id), 'asset',
            variant ? `${asset.canonical_name}#${variant.name}` : asset.canonical_name,
            { x: assetColumnX, y: 80 + baseIndex * MEDIA_ROW_STEP }, { asset, variant_id: variant?.id, imageModelOptions: this.imageModelOptions,
              asset_type: assetTypeLabel(asset.asset_type), project_defaults: projectDefaults,
              project_style: { styleKey: this.projectConfig.style_key, customPrompt: this.projectConfig.custom_style_prompt },
              layout_family: 'asset', ui: {}, index })
          if (variant) item.backendKind = 'asset_variant'
          nodes.push(item)
        })
      })
      const shotColumnX = assetColumnX + (this.assets.length ? 496 : 0)
      this.scenes.forEach((scene, index) => {
        const sceneKey = `shot-${scene.id}`
        const sceneVideos = this.videos[scene.id] || []
        const sceneNode = node(scene.id, sceneKey, 'shot', tr('镜头 {p0}', { p0: String(scene.sequence).padStart(2, '0') }), { x: shotColumnX, y: 80 + index * MEDIA_ROW_STEP }, { scene, videos: sceneVideos, modelOptions: this.modelOptions, videoModelOptions: this.videoModelOptions, project_defaults: projectDefaults, project_style: { styleKey: this.projectConfig.style_key, customPrompt: this.projectConfig.custom_style_prompt }, shot_index: scene.sequence, layout_family: 'shot', ui: {} })
        sceneNode.status = sceneHasRunningVideo(sceneVideos) ? 'running' : 'ready'
        nodes.push(sceneNode)
        sceneAssetIds(scene).filter(assetId => validAssetIds.has(assetId)).forEach(assetId => {
          const asset = this.assets.find(item => item.id === assetId)!
          const bindings = readSceneVariantBindings(scene.metadata?.asset_variant_ids)
          const ids = Object.hasOwn(bindings, assetId) ? selectedVariantIds(bindings[assetId])
            : [asset.variants?.filter(variant => variant.chapter_numbers?.includes(this.chapter!.number)).sort((a, b) => b.id - a.id)[0]?.id ?? null]
          ids.forEach((variantId, index) => {
            edges.push(edge(200000 + scene.id * 1000 + assetId, `asset-${assetId}-${sceneKey}${index ? `-${variantId ?? 'base'}` : ''}`,
              assetNodeKey(assetId, variantId ?? undefined), sceneKey, 'asset_reference'))
          })
        })
        const activeVideo = activeVideoForScene(scene, sceneVideos)
        if (activeVideo) {
          const resultKey = `video-${activeVideo.id}`
          nodes.push(node(activeVideo.id, resultKey, 'video_result', tr('视频结果 · #{p0}', { p0: activeVideo.id }), { x: shotColumnX + 656, y: 80 + index * MEDIA_ROW_STEP }, { video: activeVideo, sceneId: scene.id, layout_family: 'result', ui: {} }))
          edges.push(edge(300000 + activeVideo.id, `${sceneKey}-${resultKey}`, sceneKey, resultKey, 'output_binding'))
        }
      })
      const old = new Map(this.nodes.map(item => [item.key, item]))
      this.nodes = nodes.map(item => old.has(item.key) ? { ...item, position: old.get(item.key)!.position, size: old.get(item.key)!.size, zIndex: old.get(item.key)!.zIndex, data: { ...item.data, ui: old.get(item.key)!.data.ui } } : item)
      placeNewMediaNodes(this.nodes, new Set(old.keys()))
      this.manualNodes = [...old.values()].filter(isPersistableManualNode)
      this.nodes.push(...this.manualNodes)
      const validMediaEdges = this.mediaEdges.filter(item => this.nodes.some(nodeItem => nodeItem.key === item.source) && this.nodes.some(nodeItem => nodeItem.key === item.target))
      const materialized = materializeSceneReferenceNodes(this.scenes, this.nodes, [...edges, ...validMediaEdges], this.videos, {
        shotColumnX,
        mediaRowStep: MEDIA_ROW_STEP,
        existingPositionFor: key => this.nodes.find(item => item.key === key)?.position ?? old.get(key)?.position,
        timestamp: now(),
      })
      const materializedNodes = materialized.nodes.map((item) => {
        const previous = old.get(item.key)
        if (!previous) return item
        return {
          ...item,
          position: previous.position,
          size: previous.size,
          zIndex: previous.zIndex,
          data: {
            ...item.data,
            ...(Array.isArray(previous.data.annotations) ? { annotations: previous.data.annotations } : {}),
            ui: previous.data.ui,
          },
        }
      })
      this.nodes.push(...materializedNodes)
      const liveKeys = new Set(this.nodes.filter(item => item.kind !== 'section').map(item => item.key))
      const emptyWorkflowSections = new Set<string>()
      for (const section of this.nodes) {
        if (!isWorkflowGroupSection(section)) continue
        const validMembers = (Array.isArray(section.data.node_keys) ? section.data.node_keys : [])
          .filter((key): key is string => typeof key === 'string' && liveKeys.has(key))
        section.data = { ...section.data, node_keys: validMembers }
        if (!validMembers.length) emptyWorkflowSections.add(section.key)
      }
      if (emptyWorkflowSections.size) {
        this.nodes = this.nodes.filter(item => !emptyWorkflowSections.has(item.key))
        this.manualNodes = this.manualNodes.filter(item => !emptyWorkflowSections.has(item.key))
      }
      this.edges = [...edges, ...validMediaEdges, ...materialized.edges]
    },
    applyWorkflowGroupResult(sections: WorkbenchNode[], positions: Record<string, Point>, markAutoGrouped = true) {
      const changed = hasWorkflowLayoutChanges(this.nodes, sections, positions)
      const nonWorkflowNodes = this.nodes.filter(item => !isWorkflowGroupSection(item))
      const clonedSections = sections.map(section => cloneValue(section))
      this.nodes = [...nonWorkflowNodes, ...clonedSections]
      for (const item of this.nodes) {
        const next = positions[item.key]
        if (next) item.position = { ...next }
      }
      this.manualNodes = this.nodes.filter(isPersistableManualNode)
      if (markAutoGrouped && clonedSections.length > 0) this.autoGrouped = true
      return changed
    },
    applyWorkbenchBootstrap(bootstrap: WorkbenchBootstrap) {
      const previousKeys = new Set(this.nodes.map(item => item.key))
      this.chapter = bootstrap.chapter
      this.projectConfig = bootstrap.project_config || defaultProjectConfig()
      this.remakeSource = bootstrap.remake_source || null
      this.assets = bootstrap.assets
      this.scenes = bootstrap.scenes
      this.videos = bootstrap.videos
      this.rebuildGraph()
      if (!this.autoGrouped && !this.nodes.some(item => item.kind === 'section')) {
        this.needsInitialWorkflowGroups = true
      } else if (this.nodes.some(isWorkflowGroupSection)) {
        const added = this.nodes.filter(item => !previousKeys.has(item.key)).map(item => item.key)
        if (added.length) this.pendingGroupedKeys = [...new Set([...this.pendingGroupedKeys, ...added])]
      }
    },
    async refreshRemakeWorkingSet() {
      const response = await api.workbenchBootstrap(this.novelId, this.chapterId)
      this.applyWorkbenchBootstrap(response.data)
    },
    updateRemakeTask(task: AiTask | WorkbenchRemakeTask) {
      if (!this.remakeSource) return
      const previous = this.remakeSource.analysis_task
      this.remakeSource = {
        ...this.remakeSource,
        media_status: task.status === TaskStatusEnum.COMPLETED
          ? 'completed'
          : task.status === TaskStatusEnum.FAILED || task.status === TaskStatusEnum.CANCELLED
            ? 'failed'
            : 'processing',
        analysis_task: {
          id: task.id,
          status: task.status,
          stage: task.stage,
          progress: task.progress || 0,
          error_message: task.error_message,
          created_at: task.created_at || previous?.created_at || now(),
          updated_at: task.updated_at || now(),
        },
      }
      this.rebuildGraph()
    },
    async resumeRemakeAnalysis() {
      const task = this.remakeSource?.analysis_task
      if (!task || terminal.has(task.status) || this.pollingRemakeTaskId === task.id) return
      const controller = this.beginPendingWork()
      this.pollingRemakeTaskId = task.id
      try {
        const current = await pollUntilTerminal(async () => {
          const next = (await api.task(task.id)).data
          if (!controller.signal.aborted) this.updateRemakeTask(next)
          return next
        }, { signal: controller.signal, intervalMs: 2500, terminalStatuses: terminal })
        if (controller.signal.aborted) return
        if (current.status === TaskStatusEnum.COMPLETED) {
          await this.refreshRemakeWorkingSet()
          notice.success(tr('视频拆解完成，设定和分镜已加载'))
        }
      } catch (error) {
        if (!isAbortError(error)) notice.error(error instanceof Error ? error.message : tr('拆解状态刷新失败'))
      } finally {
        this.finishPendingWork(controller)
        if (this.pollingRemakeTaskId === task.id) this.pollingRemakeTaskId = null
      }
    },
    async retryRemakeAnalysis() {
      const source = this.remakeSource
      if (!source) return
      const response = await api.retryRemakeSource(this.novelId, source.id)
      const timestamp = now()
      this.remakeSource = {
        ...source,
        media_status: 'processing',
        analysis_task: {
          id: response.data.task_id,
          status: TaskStatusEnum.QUEUED,
          stage: 'queued',
          progress: 0,
          error_message: null,
          created_at: timestamp,
          updated_at: timestamp,
        },
      }
      this.rebuildGraph()
      void this.resumeRemakeAnalysis()
    },
    selectNode(key: string, additive = false) {
      this.selectedNodeKeys = additive
        ? this.selectedNodeKeys.includes(key) ? this.selectedNodeKeys.filter(item => item !== key) : [...this.selectedNodeKeys, key]
        : [key]
      this.selectedEdgeKeys = []
    },
    selectNodes(keys: string[]) {
      this.selectedNodeKeys = [...new Set(keys)].filter(key => this.nodeByKey(key))
      if (this.selectedNodeKeys.length) this.selectedEdgeKeys = []
    },
    clearSelection() { this.selectedNodeKeys = []; this.selectedEdgeKeys = [] },
    updateNodeLayout(key: string, position: Point, size?: NodeSize | null, zIndex?: number) { const item = this.nodeByKey(key); if (!item) return; item.position = position; if (size !== undefined) item.size = size; if (zIndex !== undefined) item.zIndex = zIndex },
    setNodeColors(keys: string[], color: string) {
      const selected = new Set(keys)
      const changed = this.nodes.filter(item => selected.has(item.key) && nodeMarkerColor(item) !== color)
      if (!changed.length) return
      this.checkpoint()
      for (const item of changed) {
        if (item.kind === 'section' || item.kind === 'note') item.data.color = color
        else item.data.ui = { ...item.data.ui, color }
      }
      this.persistLayout()
    },
    renameSection(key: string, name: string) {
      const item = this.nodeByKey(key)
      const title = name.trim()
      if (!title || item?.kind !== 'section' || item.title === title) return
      this.checkpoint()
      item.title = title
      this.persistLayout()
    },
    updateNodeUi(key: string, ui: Record<string, unknown>) { const item = this.nodeByKey(key); if (item) item.data.ui = ui; this.persistLayout() },
    updateManualNodeData(key: string, patch: Record<string, unknown>) {
      const item = this.nodeByKey(key)
      if (!item || !isManualNodeKind(item.kind)) return
      if (item.kind === 'video_enhancement' && item.data.export_id
        && ['resolution', 'model_id', 'export_id', 'source_export_id', 'source_title'].some(field => field in patch)) return
      item.data = { ...item.data, ...patch }
      this.manualNodes = this.nodes.filter(isPersistableManualNode)
    },
    updateNodeDraft(key: string, patch: Record<string, unknown>) {
      const item = this.nodeByKey(key)
      if (!item) return
      item.data = { ...item.data, ...patch }
      if (isManualNodeKind(item.kind)) {
        this.manualNodes = this.nodes.filter(isPersistableManualNode)
      }
    },
    async flushNodeDraft(key: string) {
      if (!this.nodeByKey(key)) return
      this.persistLayout()
    },
    async saveChapter(patch: Pick<Partial<Chapter>, 'name' | 'content' | 'screenplay'>) {
      if (!this.chapter) return null
      const updated = (await api.updateChapter(this.chapter.id, patch)).data
      this.chapter = updated
      this.rebuildGraph()
      notice.success(tr('章节已保存'))
      return updated
    },
    async flushLayout() { this.persistLayout() },
    copySelection() {
      const item = this.selectedNodeKeys.length === 1 ? this.nodeByKey(this.selectedNodeKeys[0]!) : null
      if (!item || !nodeCapabilities(item.kind).copyable) return
      const inputs = item.kind === 'asset' ? this.edges.filter(edge => edge.target === item.key && edge.type === 'asset_reference') : []
      this.clipboardNode = cloneValue({ ...item, inputs })
    },
    async pasteAssetCard(copied: CopiedNode) {
      const source = assetForWorkbenchNode(copied)
      if (!source) return
      const asset = { ...source, ...copied.data.assetCopyDraft }
      const epoch = this.loadEpoch.snapshot()
      const suffix = tr('（副本）')
      const name = Array.from(copied.data.variant_id === undefined ? asset.canonical_name : copied.title).slice(0, 100 - suffix.length).join('') + suffix
      const metadata = { ...asset.metadata }
      delete metadata.restored_generation_task_id
      delete metadata.edited_generation_task_id
      if (isReusableAssetPlaceholder(asset)) metadata[REUSABLE_ASSET_PLACEHOLDER_KEY] = true
      const created = (await api.createAsset({
        novel_id: this.novelId, chapter_id: this.chapterId, asset_type: asset.asset_type, canonical_name: name,
        aliases: asset.aliases, description: asset.description, base_traits: asset.base_traits,
        main_image: asset.main_image, angle_image_1: asset.angle_image_1, angle_image_2: asset.angle_image_2,
        image_source: asset.image_source, metadata,
      }, true)).data
      if (!this.loadEpoch.isCurrent(epoch)) return
      this.assets.push(created)
      this.rebuildGraph()
      const item = this.nodeByKey(assetNodeKey(created.id))!
      const position = { ...copied.position }
      do { position.x += 48; position.y += 48 }
      while (this.nodes.some(other => other.key !== item.key && other.position.x === position.x && other.position.y === position.y))
      item.position = position
      item.size = copied.size ? { ...copied.size } : null
      for (const input of copied.inputs) {
        if (!this.nodeByKey(input.source)) continue
        const stamp = nextMediaEdgeStamp(this.edges)
        const link = { ...cloneValue(input), id: -stamp, key: `media-edge-${stamp}`, target: item.key }
        this.mediaEdges.push(link)
        this.edges.push(link)
      }
      this.recordHistory({ createdAssetId: created.id, previousSelection: [...this.selectedNodeKeys],
        previousEdgeSelection: [...this.selectedEdgeKeys] })
      this.selectNode(item.key)
      this.persistLayout()
    },
    async paste() {
      if (!this.clipboardNode) return
      if (this.clipboardNode.kind === 'asset') {
        const copied = this.clipboardNode
        await this.queueHistoryAction(async () => { await this.pasteAssetCard(copied); return true })
        return
      }
      if (this.clipboardNode.kind === 'note') {
        const created = this.addNote({ x: this.clipboardNode.position.x + 48, y: this.clipboardNode.position.y + 48 })
        created.data = { ...created.data, content: this.clipboardNode.data.content || '', color: this.clipboardNode.data.color || '#8d793d' }
        this.persistLayout(); notice.success(tr('已复制便签')); return
      }
      if (this.clipboardNode.kind !== 'shot') return
      const source = this.clipboardNode.data.scene as Scene
      const created = (await api.createScene({ chapter_id: this.chapterId, sequence: Math.max(0, ...this.scenes.map(item => item.sequence)) + 1, description: source.description, prompt: source.prompt || '', duration: source.duration, asset_ids: sceneAssetIds(source) })).data
      this.scenes.push(created); this.videos[created.id] = []; this.rebuildGraph()
      const item = this.nodeByKey(`shot-${created.id}`); if (item) item.position = { x: this.clipboardNode.position.x + 48, y: this.clipboardNode.position.y + 48 }
      notice.success(tr('已复制镜头'))
    },
    async deleteNodeKeys(keys: string[]): Promise<number> {
      const shots = this.nodes.filter(node => node.kind === 'shot' && keys.includes(node.key))
      if (!shots.length) return this.deleteOtherNodeKeys(keys)
      let removed = 0
      const epoch = this.loadEpoch.snapshot()
      await this.queueHistoryAction(async () => {
        const active = shots.filter(node => this.nodesByKey.has(node.key))
        const selected = keys.flatMap(key => this.nodesByKey.get(key) ?? [])
        const assets = selected.filter(node => node.kind === 'asset')
        if (assets.length) removed += await this.deleteOtherNodeKeys(assets.map(node => node.key))
        if (!active.length || !this.loadEpoch.isCurrent(epoch)) return false
        const ids = active.map(node => node.id)
        const { data } = await api.changeSceneArchive(this.chapterId, ids, 'archive')
        if (!this.loadEpoch.isCurrent(epoch)) return false
        const manual = selected.filter(isPersistableManualNode).map(node => node.key)
        const hiddenKeys = selected.filter(node => node.kind === 'video_result').map(node => node.key)
        const entry = { sceneArchiveIds: ids, layout: this.capture(), hiddenKeys, removedKeys: [
          ...manual, ...active.flatMap(node => [node.key, ...(this.videos[node.id] ?? []).map(video => `video-${video.id}`)]),
        ] }
        this.applySceneArchive(data, entry, false)
        this.recordHistory(entry)
        removed += ids.length + manual.length + hiddenKeys.length
        notice.success(tr('已删除 {p0} 个节点', { p0: ids.length + manual.length + hiddenKeys.length }))
        return true
      })
      return removed
    },
    async deleteOtherNodeKeys(keys: string[]) {
      const selected = [...new Set(keys)]
        .map(key => this.nodeByKey(key))
        .filter((item): item is WorkbenchNode => Boolean(item))
      const assets = selected.filter(item => item.kind === 'asset' && item.data.variant_id === undefined)
      const variants = selected.filter(item => item.kind === 'asset' && typeof item.data.variant_id === 'number'
        && !assets.some(parent => parent.id === item.id))
      const hiddenResults = selected.filter(item => item.kind === 'video_result')
      const autoReferenceNodes = selected.filter(item => isAutoSceneReferenceNode(item))
      const manualKeys = new Set(selected.filter(isPersistableManualNode).map(item => item.key))
      const removedMediaByScene = new Map<number, VideoReferenceMedia[]>()
      for (const edgeItem of this.mediaEdges) {
        if (!manualKeys.has(edgeItem.source) || edgeItem.type !== 'asset_reference') continue
        const targetNode = this.nodeByKey(edgeItem.target)
        const sourceNode = this.nodeByKey(edgeItem.source)
        const reference = targetNode?.kind === 'shot' && sourceNode ? sceneReferenceFromNode(sourceNode, this.videos) : null
        if (targetNode && reference) {
          removedMediaByScene.set(targetNode.id, [...(removedMediaByScene.get(targetNode.id) || []), reference])
        }
      }
      await Promise.all([
        ...assets.map(item => api.deleteAsset(item.id)),
        ...variants.map(item => api.deleteAssetVariant(item.id, Number(item.data.variant_id))),
      ])
      if (assets.length) {
        const removed = new Set(assets.map(asset => asset.id))
        const keep = (entry: HistoryEntry) => !('createdAssetId' in entry && removed.has(entry.createdAssetId))
        this.history = this.history.filter(keep)
        this.future = this.future.filter(keep)
      }
      if (manualKeys.size || hiddenResults.length) this.checkpoint()
      hiddenResults.forEach((item) => {
        item.data.ui = { ...((item.data.ui as Record<string, unknown>) || {}), hidden: true }
      })
      const removedKeys = new Set([...manualKeys, ...autoReferenceNodes.map(item => item.key), ...variants.map(item => item.key),
        ...this.nodes.filter(item => item.kind === 'asset' && assets.some(parent => parent.id === item.id)).map(item => item.key),
      ])
      const affectedKeys = new Set([...removedKeys, ...hiddenResults.map(item => item.key)])
      this.assets = this.assets.filter(item => !assets.some(nodeItem => nodeItem.id === item.id)).map(item => ({
        ...item, variants: item.variants?.filter(variant => !variants.some(removed => removed.id === item.id && removed.data.variant_id === variant.id)),
      }))
      this.manualNodes = this.manualNodes.filter(item => !manualKeys.has(item.key))
      this.manualNodes.filter(item => item.kind === 'section').forEach((section) => {
        const keys = Array.isArray(section.data.node_keys) ? section.data.node_keys.filter((key): key is string => typeof key === 'string') : []
        section.data.node_keys = keys.filter(key => !removedKeys.has(key))
      })
      this.mediaEdges = this.mediaEdges.filter(item => !removedKeys.has(item.source) && !removedKeys.has(item.target))
      this.nodes = this.nodes.filter(item => !removedKeys.has(item.key))
      this.edges = this.edges.filter(item => !removedKeys.has(item.source) && !removedKeys.has(item.target))
      this.selectedNodeKeys = this.selectedNodeKeys.filter(key => !affectedKeys.has(key))
      this.selectedEdgeKeys = this.selectedEdgeKeys.filter(key => this.edges.some(item => item.key === key))
      for (const item of autoReferenceNodes) {
        const sceneId = Number(item.data.scene_id)
        const reference = sceneReferenceFromNode(item, this.videos)
        if (Number.isInteger(sceneId) && sceneId > 0 && reference) {
          await this.removeSceneReference(sceneId, reference)
        }
      }
      for (const [sceneId, references] of removedMediaByScene) {
        for (const reference of references) {
          await this.syncShotReferenceMedia(sceneId, reference)
        }
      }
      this.rebuildGraph(); this.persistLayout()
      if (affectedKeys.size) notice.success(tr('已删除 {p0} 个节点', { p0: affectedKeys.size }))
      return affectedKeys.size
    },
    async deleteSelection() {
      const { novelId, chapterId } = this
      const keys = [...this.selectedNodeKeys]
      const nodes = keys.map(key => this.nodeByKey(key))
        .filter((node): node is WorkbenchNode => node?.kind === 'asset')
      const baseIds = new Set(nodes.filter(node => node.data.variant_id === undefined).map(node => node.id))
      const targets = nodes.flatMap(node => {
        const variantId = typeof node.data.variant_id === 'number' ? node.data.variant_id : undefined
        return variantId !== undefined && baseIds.has(node.id) ? [] : [{ id: node.id, variantId, name: node.title }]
      })
      if (targets.length && !await confirmAssetDeletion(targets)) return 0
      if (this.novelId !== novelId || this.chapterId !== chapterId) return 0
      const deleted = await this.deleteNodeKeys(keys)
      if (targets.length && deleted) {
        try {
          const { data } = await api.workbenchBootstrap(novelId, chapterId)
          if (this.novelId === novelId && this.chapterId === chapterId) {
            this.scenes = data.scenes
            this.rebuildGraph()
          }
        } catch (error) {
          notice.error(error instanceof Error ? error.message : tr('工作区加载失败'))
        }
      }
      return deleted
    },
    addMediaNode(kind: 'audio_reference' | 'digital_human') {
      this.checkpoint()
      let stamp = Date.now()
      while (this.nodes.some(item => item.key === `${kind}-${stamp}`)) stamp++
      const key = `${kind}-${stamp}`
      const item = node(-stamp, key, kind, kind === 'audio_reference' ? tr('参考音频') : tr('数字人'), { x: 520, y: 120 + this.manualNodes.length * 340 }, {
        resource: null,
        asset_type: kind === 'audio_reference' ? 'audio' : 'digital_human',
        layout_family: 'asset',
        layout_lane: kind === 'audio_reference' ? 'asset:audio' : 'asset:digital-human',
        ui: {},
      })
      this.manualNodes.push(item); this.nodes.push(item); this.selectNode(key); this.persistLayout()
    },
    addUploadedMedia(
      kind: 'image_media' | 'video_media' | 'audio_media',
      uploaded: { filename: string; original_filename: string; content_type: string },
      position?: Point,
    ) {
      this.checkpoint()
      let stamp = Date.now()
      while (this.nodes.some(item => item.key === `${kind.replace('_', '-')}-${stamp}`)) stamp++
      const key = `${kind.replace('_', '-')}-${stamp}`
      const mediaData: UploadedMediaData = {
        url: uploadedUrl(uploaded),
        filename: uploaded.filename,
        originalFilename: uploaded.original_filename || uploaded.filename,
        mimeType: uploaded.content_type,
      }
      const label = kind === 'image_media' ? tr('图片') : kind === 'video_media' ? tr('视频') : tr('音频')
      const item = node(-stamp, key, kind, mediaTitle(mediaData.originalFilename), position || { x: 560, y: 120 + this.manualNodes.length * 300 }, {
        ...mediaData,
        media_type: label,
        layout_family: 'asset',
        layout_lane: `asset:${kind}`,
        ui: {},
      })
      item.size = kind === 'audio_media' ? { width: 420, height: 170 } : null
      this.manualNodes.push(item); this.nodes.push(item); this.selectNode(key); this.persistLayout()
      notice.success(tr('{p0}上传完成', { p0: label }))
      return item
    },
    async addCatalogResource(resource: CatalogResource, position?: Point) {
      if (resource.catalog === 'asset') {
        const novelId = this.novelId, chapterId = this.chapterId
        const applied = (await catalogApi.apply(resource.key, novelId, undefined, undefined, chapterId)).data
        if (!applied.asset_id || this.novelId !== novelId || this.chapterId !== chapterId) return
        const asset = (await api.asset(applied.asset_id)).data
        if (this.novelId !== novelId || this.chapterId !== chapterId) return
        if (!this.assets.some(row => row.id === asset.id)) this.assets.push(asset)
        this.rebuildGraph()
        const item = this.nodeByKey(`asset-${asset.id}`)
        if (item && position) item.position = position
        if (item) this.selectNode(item.key)
        this.persistLayout()
        return item
      }
      if (resource.catalog === 'voice' || resource.catalog === 'human') {
        if (!resource.payload) return
        this.addMediaNode(resource.catalog === 'voice' ? 'audio_reference' : 'digital_human')
        const key = this.selectedNodeKeys[0]
        if (key) { this.setMediaResource(key, resource.payload); const added = this.nodeByKey(key); if (added) added.data.resource_catalog_key = resource.key; this.persistLayout() }
        return
      }
      const kind = resource.kind === 'video' ? 'video_media' : ['bgm', 'sound'].includes(resource.kind) ? 'audio_media' : 'image_media'
      const item = this.addUploadedMedia(kind, { filename: resource.filename || resource.name, original_filename: resource.name, content_type: '' }, position)
      item.title = resource.name
      item.data = { ...item.data, url: resource.url, storage_ref: resource.storage_ref, ...(kind === 'video_media' && resource.poster_url ? { poster_url: resource.poster_url } : {}), library_resource_id: resource.catalog === 'media' ? resource.id : undefined, width: resource.width, height: resource.height, durationSeconds: resource.duration }
      this.persistLayout()
      return item
    },
    addLibraryVideo(resource: VideoResource, position?: Point) {
      const item = this.addUploadedMedia('video_media', { filename: resource.filename, original_filename: resource.name, content_type: resource.content_type }, position)
      item.title = resource.name
      item.data = { ...item.data, url: resource.url, storage_ref: resource.storage_ref, poster_url: resource.poster_url, library_resource_id: resource.id, width: resource.width, height: resource.height, durationSeconds: resource.duration }
      this.persistLayout()
      return item
    },
    libraryVideoReferences(sceneId: number): VideoReferenceMedia[] {
      const sources = this.edges.filter(edge => edge.type === 'asset_reference' && edge.target === `shot-${sceneId}`)
        .sort((left, right) => left.orderIndex - right.orderIndex || left.id - right.id)
        .map(edge => ({ node: this.nodeByKey(edge.source), edge }))
        .filter(value => value.node)
      const saved = readVideoReferenceMedia(this.scenes.find(item => item.id === sceneId)?.metadata?.video_reference_media)
        .filter(item => item.library_resource_id)
      const references = disambiguateMaterialMentionNames(sources.map(value => ({ ...value, name: value.node!.title.trim() || value.node!.key })))
        .filter(value => ['video_media', 'image_media', 'audio_media'].includes(value.node!.kind) && Number(value.node!.data.library_resource_id)
          && (!value.edge.config?.inputMode || ['auto', value.node!.kind === 'image_media' ? 'reference_image' : value.node!.kind === 'audio_media' ? 'reference_audio' : 'reference_video'].includes(String(value.edge.config.inputMode))))
        .map(value => ({
          type: (value.node!.kind === 'video_media' ? 'video' : value.node!.kind === 'audio_media' ? 'audio' : 'image') as 'video' | 'image' | 'audio',
          url: String(value.node!.data.storage_ref || value.node!.data.url),
          name: value.name,
          mention_name: value.name,
          library_resource_id: Number(value.node!.data.library_resource_id),
          duration: Number(value.node!.data.durationSeconds) || undefined,
        }))
      const unique = new Map<number, VideoReferenceMedia>()
      for (const reference of [...saved, ...references]) {
        const id = reference.library_resource_id!
        unique.set(id, { ...unique.get(id), ...reference })
      }
      return [...unique.values()]
    },
    async uploadMedia(kind: 'image_media' | 'video_media' | 'audio_media', file: File, position?: Point) {
      const epoch = this.loadEpoch.snapshot()
      if (kind === 'video_media' && /\.(mp4|mov)$/i.test(file.name)) {
        const resource = await libraryApi.upload(file, 0, undefined, true)
        this.loadEpoch.assertCurrent(epoch)
        const item = this.addUploadedMedia(kind, { filename: resource.filename, original_filename: file.name, content_type: resource.content_type }, position)
        item.data = { ...item.data, url: resource.url, poster_url: resource.poster_url, upload_source_id: resource.id, width: resource.width, height: resource.height, durationSeconds: resource.duration }
        this.persistLayout()
        return item
      }
      const uploaded = await api.upload(file)
      this.loadEpoch.assertCurrent(epoch)
      return this.addUploadedMedia(kind, {
        filename: uploaded.filename,
        original_filename: uploaded.original_filename || file.name,
        content_type: uploaded.content_type || file.type,
      }, position)
    },
    async uploadImageAsset(file: File, position?: Point) {
      const epoch = this.loadEpoch.snapshot()
      const uploaded = await api.upload(file)
      this.loadEpoch.assertCurrent(epoch)
      const originalFilename = uploaded.original_filename || file.name
      const canonicalName = mediaTitle(originalFilename)
      const created = (await api.createAsset({
        novel_id: this.novelId,
        chapter_id: this.chapterId,
        asset_type: AssetTypeEnum.ITEM,
        canonical_name: canonicalName,
        main_image: persistedMediaRef(uploaded),
        metadata: patchAssetImageMediaMetadata(undefined, {
          source: 'upload',
          assetTypeExplicit: false,
          filename: uploaded.filename,
          originalFilename,
          mimeType: uploaded.content_type || file.type,
          annotations: [],
        }),
      })).data
      this.loadEpoch.assertCurrent(epoch)
      this.assets.push(created)
      this.rebuildGraph()
      const item = this.nodeByKey(`asset-${created.id}`) || null
      if (item && position) item.position = position
      if (item) this.selectNode(item.key)
      this.persistLayout()
      notice.success(tr('图片已作为资产添加'))
      return item
    },
    async replaceUploadedMedia(key: string, file: File) {
      const item = this.nodeByKey(key)
      if (!item || !uploadedMediaKinds.has(item.kind)) return null
      const previousReference = sceneReferenceFromNode(item, this.videos)
      const source = item.kind === 'video_media' && /\.(mp4|mov)$/i.test(file.name) ? await libraryApi.upload(file, 0, undefined, true) : null
      const uploaded = source ? { filename: source.filename, original_filename: file.name, content_type: source.content_type, url: source.storage_ref } : await api.upload(file)
      this.checkpoint()
      item.title = mediaTitle(uploaded.original_filename || file.name)
      item.data = {
        ...item.data,
        library_resource_id: undefined,
        poster_url: source?.poster_url,
        upload_source_id: source?.id,
        url: uploadedUrl(uploaded),
        storage_ref: uploaded.url || `/media/${uploaded.filename}`,
        filename: uploaded.filename,
        originalFilename: uploaded.original_filename || file.name,
        mimeType: uploaded.content_type || file.type,
        width: undefined,
        height: undefined,
        durationSeconds: undefined,
        annotations: item.kind === 'image_media' ? [] : undefined,
      }
      this.manualNodes = this.nodes.filter(isPersistableManualNode)
      this.persistLayout()
      const sceneId = isAutoSceneReferenceNode(item) ? Number(item.data.scene_id) : 0
      if (Number.isInteger(sceneId) && sceneId > 0) {
        void this.syncShotReferenceMedia(sceneId, previousReference)
      } else {
        for (const edgeItem of this.mediaEdges) {
          if (edgeItem.source !== key || edgeItem.type !== 'asset_reference') continue
          const targetNode = this.nodeByKey(edgeItem.target)
          if (targetNode?.kind === 'shot') void this.syncShotReferenceMedia(targetNode.id, previousReference)
        }
      }
      notice.success(tr('媒体已重新上传'))
      return item
    },
    updateUploadedMediaMetadata(key: string, patch: Pick<UploadedMediaData, 'width' | 'height' | 'durationSeconds'>) {
      const item = this.nodeByKey(key)
      if (!item || !uploadedMediaKinds.has(item.kind)) return
      const next = Object.fromEntries(Object.entries(patch).filter(([, value]) => typeof value === 'number' && Number.isFinite(value) && value > 0))
      if (!Object.keys(next).length) return
      const changed = Object.entries(next).some(([field, value]) => item.data[field] !== value)
      if (!changed) return
      item.data = { ...item.data, ...next }
      this.manualNodes = this.nodes.filter(isPersistableManualNode)
      this.persistLayout()
    },
    saveImageAnnotations(key: string, annotations: ImageAnnotation[]) {
      const item = this.nodeByKey(key)
      if (!item || item.kind !== 'image_media') return false
      this.checkpoint()
      item.data = { ...item.data, annotations: cloneValue(annotations) }
      this.manualNodes = this.nodes.filter(isPersistableManualNode)
      this.persistLayout()
      notice.success(tr('图片标注已保存'))
      return true
    },
    setMediaResource(key: string, resource: AudioReference | DigitalHuman) {
      const item = this.nodeByKey(key)
      if (!item || (item.kind !== 'audio_reference' && item.kind !== 'digital_human')) return
      const previousReference = item.kind === 'audio_reference' ? sceneReferenceFromNode(item, this.videos) : null
      this.checkpoint()
      item.data.resource = resource
      item.title = item.kind === 'audio_reference' && 'nickname' in resource ? resource.nickname : 'occupation' in resource ? `${resource.country} · ${resource.occupation}` : item.title
      this.manualNodes = this.nodes.filter(isPersistableManualNode)
      this.persistLayout()
      if (item.kind === 'audio_reference') {
        for (const edgeItem of this.mediaEdges) {
          if (edgeItem.source !== key || edgeItem.type !== 'asset_reference') continue
          const targetNode = this.nodeByKey(edgeItem.target)
          if (targetNode?.kind === 'shot') void this.syncShotReferenceMedia(targetNode.id, previousReference)
        }
      }
      notice.success(item.kind === 'audio_reference' ? tr('参考音频已选择') : tr('数字人已选择'))
    },
    addNote(position?: Point) {
      this.checkpoint()
      const stamp = Date.now(); const key = `note-${stamp}`
      const item = node(-stamp, key, 'note', tr('便签'), position || { x: 560, y: 120 + this.manualNodes.length * 260 }, { content: '', color: '#8d793d', layout_family: 'note', ui: {} })
      item.size = { width: 320, height: 220 }
      this.manualNodes.push(item); this.nodes.push(item); this.selectNode(key); this.persistLayout()
      return item
    },
    addWatermark(position?: Point) {
      this.checkpoint()
      const stamp = Date.now(); const key = `watermark-${stamp}`
      const item = node(-stamp, key, 'watermark', tr('新水印'), position || { x: 560, y: 120 + this.manualNodes.length * 320 }, {
        config: normalizeWatermarkConfig(null),
        capability_key: 'apply_watermark',
        layout_family: 'result',
        layout_lane: 'result:watermark',
        ui: {},
      })
      item.size = { width: 360, height: 300 }
      this.manualNodes.push(item); this.nodes.push(item); this.selectNode(key); this.persistLayout()
      return item
    },
    saveWatermarkConfig(key: string, config: Partial<WatermarkConfig>) {
      const item = this.nodeByKey(key)
      if (!item || item.kind !== 'watermark') return false
      this.checkpoint()
      item.data = { ...item.data, config: normalizeWatermarkConfig(config) }
      this.manualNodes = this.nodes.filter(isPersistableManualNode)
      this.persistLayout()
      notice.success(tr('水印配置已保存'))
      return true
    },
    addVideoComposer(position?: Point) {
      this.checkpoint()
      const stamp = Date.now(); const key = `video-composer-${stamp}`
      const count = this.nodes.filter(item => item.kind === 'video_composer').length + 1
      const item = node(-stamp, key, 'video_composer', tr('视频合成器'), position || { x: 980, y: 120 + this.manualNodes.length * 440 }, {
        config: normalizeComposerConfig({
          name: count === 1 ? tr('视频合成器') : tr('视频合成器 {p0}', { p0: count }),
          aspectRatio: this.projectConfig.aspect_ratio || undefined,
          resolution: this.projectConfig.resolution || undefined,
        } as Partial<ComposerConfig>),
        capability_key: 'compose_video',
        layout_family: 'result',
        layout_lane: 'result:composer',
        ui: {},
      })
      item.size = { width: 390, height: 420 }
      this.manualNodes.push(item); this.nodes.push(item); this.selectNode(key); this.persistLayout()
      return item
    },
    addVideoEnhancement(position: Point) {
      this.checkpoint()
      const key = `video-enhancement-${crypto.randomUUID()}`
      const item = node(-Date.now(), key, 'video_enhancement', tr('高清视频'), position, {
        resolution: '1080p', layout_family: 'result', ui: {},
      })
      this.manualNodes.push(item); this.nodes.push(item); this.selectNode(key); this.persistLayout()
      return item
    },
    saveVideoComposerConfig(key: string, config: Partial<ComposerConfig>) {
      const item = this.nodeByKey(key)
      if (!item || item.kind !== 'video_composer') return false
      this.checkpoint()
      item.data = { ...item.data, config: normalizeComposerConfig(config) }
      this.manualNodes = this.nodes.filter(isPersistableManualNode)
      this.persistLayout()
      return true
    },
    async composeChapter(key: string) {
      const item = this.nodeByKey(key)
      if (!item || item.kind !== 'video_composer' || this.busyComposerKeys.includes(key)) return null
      this.busyComposerKeys.push(key)
      item.status = 'running'
      try {
        const result = (await api.mergeChapterVideos(this.chapterId, true)).data
        item.data = { ...item.data, result }
        item.status = 'completed'
        this.manualNodes = this.nodes.filter(isPersistableManualNode)
        this.persistLayout()
        notice.success(tr('当前集成片合成完成'))
        return result
      } catch (error) {
        item.status = 'failed'
        notice.error(error instanceof Error ? error.message : tr('视频合成失败'))
        throw error
      } finally {
        this.busyComposerKeys = this.busyComposerKeys.filter(itemKey => itemKey !== key)
      }
    },
    async deleteComposedVideo() {
      const chapter = this.chapterId
      const epoch = this.loadEpoch.snapshot()
      await api.deleteComposedVideo(chapter)
      if (chapter !== this.chapterId || !this.loadEpoch.isCurrent(epoch)) return
      for (const node of this.nodes) {
        if (node.kind !== 'video_composer') continue
        node.data = { ...node.data, result: null }
        node.status = 'ready'
      }
      this.manualNodes = this.nodes.filter(isPersistableManualNode)
      this.persistLayout()
    },
    moveComposerInput(composerKey: string, inputKey: string, direction: ComposerMoveDirection) {
      const current = orderedComposerInputs(composerKey, this.nodes, this.edges).map(item => item.key)
      const next = moveOrder(current, inputKey, direction)
      if (next.every((key, index) => key === current[index])) return false
      this.checkpoint()
      const indexes = new Map(next.map((key, index) => [key, index]))
      this.mediaEdges
        .filter(item => item.target === composerKey && item.targetHandle !== 'watermark-input')
        .forEach((item) => { item.orderIndex = indexes.get(item.source) ?? item.orderIndex })
      this.edges
        .filter(item => item.target === composerKey && item.targetHandle !== 'watermark-input')
        .forEach((item) => { item.orderIndex = indexes.get(item.source) ?? item.orderIndex })
      this.persistLayout()
      return true
    },
    addSection(memberKeys: string[], position: Point, size: NodeSize, color: string) {
      const stamp = Date.now(); const key = `section-${stamp}`
      const count = this.nodes.filter(item => item.kind === 'section').length + 1
      const memberZ = memberKeys.map(keyValue => this.nodeByKey(keyValue)?.zIndex ?? 1)
      const item = node(-stamp, key, 'section', tr('分区 {p0}', { p0: count }), position, { color, description: '', node_keys: memberKeys, layout_family: 'section', ui: {} })
      item.size = size; item.zIndex = Math.min(-1, ...memberZ.map(value => value - 1))
      this.manualNodes.push(item); this.nodes.push(item); this.selectNode(key); this.persistLayout()
      return item
    },
    connectMediaNode(
      source: string,
      target: string,
      handles: { sourceHandle?: string | null; targetHandle?: string | null } = {},
    ) {
      const sourceNode = this.nodeByKey(source); const targetNode = this.nodeByKey(target)
      if (!sourceNode || !targetNode) return false
      if (!nodeCapabilities(sourceNode.kind).source) return false
      if (!nodeCapabilities(targetNode.kind).target && workbenchNodeHandles(targetNode.kind, targetNode.data).target.length === 0) return false
      const hasExplicitHandles = Boolean(handles.sourceHandle || handles.targetHandle)
      const usesHandles = (sourceHandle: string, targetHandle: string) => !hasExplicitHandles
        || (handles.sourceHandle === sourceHandle && handles.targetHandle === targetHandle)
      const isShotSelfReference = sourceNode.kind === 'shot'
        && targetNode.kind === 'shot'
        && source !== target
        && handles.sourceHandle === 'asset-output'
        && handles.targetHandle === 'asset-input'
        && Boolean(shotCompletedActiveVideo(sourceNode, this.videos))
      const isShotReference = targetNode.kind === 'shot'
        && ((['asset', 'audio_reference', 'digital_human', 'image_media', 'video_media', 'audio_media', 'video_result'].includes(sourceNode.kind)
          && usesHandles('asset-output', 'asset-input'))
          || isShotSelfReference)
      const isAssetReference = targetNode.kind === 'asset'
        && ['asset', 'digital_human', 'image_media'].includes(sourceNode.kind)
        && source !== target
        && usesHandles('asset-output', 'asset-input')
      const isSheetReference = targetNode.kind === 'image_media'
        && isAutoSceneReferenceNode(targetNode)
        && targetNode.data.mention_url === SHEET_ID
        && ['asset', 'digital_human', 'image_media'].includes(sourceNode.kind)
        && source !== target
        && usesHandles('asset-output', 'asset-input')
      const isShotSequence = sourceNode.kind === 'shot'
        && targetNode.kind === 'shot'
        && source !== target
        && usesHandles('sequence-output', 'sequence-input')
      const isWatermarkVideo = targetNode.kind === 'watermark'
        && ['shot', 'video_result', 'video_media', 'video_composer', 'watermark'].includes(sourceNode.kind)
        && source !== target
        && usesHandles('output-output', 'watermark-video-input')
      const isComposerShot = targetNode.kind === 'video_composer'
        && sourceNode.kind === 'shot'
        && usesHandles('sequence-output', 'shot-input')
      const isComposerVideo = targetNode.kind === 'video_composer'
        && ['shot', 'video_result', 'video_media', 'video_enhancement'].includes(sourceNode.kind)
        && usesHandles('output-output', 'video-input')
      const isComposerWatermark = targetNode.kind === 'video_composer'
        && sourceNode.kind === 'watermark'
        && usesHandles('watermark-output', 'watermark-input')
      const isEnhancementVideo = targetNode.kind === 'video_enhancement'
        && ['shot', 'video_result', 'video_enhancement'].includes(sourceNode.kind)
        && source !== target && (usesHandles('output-output', 'video-input') || sourceNode.kind === 'shot' && usesHandles('sequence-output', 'video-input'))
      if (isEnhancementVideo && (targetNode.data.export_id || this.edges.some(item => item.target === target))) return false
      if (!isShotReference && !isAssetReference && !isSheetReference && !isShotSequence && !isWatermarkVideo && !isComposerShot && !isComposerVideo && !isComposerWatermark && !isEnhancementVideo) return false
      if ((isShotReference || isSheetReference) && sourceNode.kind === 'asset') {
        const scene = isSheetReference
          ? (this.scenes.find(item => item.id === Number(targetNode.data.scene_id)) ?? null)
          : (targetNode.data.scene as Scene)
        if (!scene) return false
        const assetIds = sceneAssetIds(scene)
        if (this.edges.some(item => item.source === source && item.target === target)) return false
        if (!assetIds.includes(sourceNode.id)) {
          this.checkpoint()
          const variantId = sourceNode.data.variant_id
          const hasVariants = (sourceNode.data.asset as Asset | undefined)?.variants?.length
          const patch: Partial<Scene> = { asset_ids: [...assetIds, sourceNode.id] }
          if (typeof variantId === 'number' || hasVariants) patch.metadata = { ...scene.metadata,
            asset_variant_ids: { ...(scene.metadata?.asset_variant_ids as Record<string, number | null> || {}), [sourceNode.id]: variantId ?? null } }
          void this.saveScene(scene.id, patch)
          return true
        }
        if (sourceNode.data.variant_id === undefined) {
          const shotTarget = `shot-${scene.id}`
          const primary = this.edges.find(item => item.target === shotTarget && item.type === 'asset_reference'
            && !this.mediaEdges.some(manual => manual.key === item.key) && this.nodeByKey(item.source)?.id === sourceNode.id)
          if (primary && primary.source !== source) {
            this.checkpoint()
            void this.saveScene(scene.id, { metadata: { ...scene.metadata,
              asset_variant_ids: { ...readSceneVariantBindings(scene.metadata?.asset_variant_ids), [sourceNode.id]: compactVariantSelection([
                ...new Set([...selectedVariantIds(readSceneVariantBindings(scene.metadata?.asset_variant_ids)[sourceNode.id]), null]),
              ]) } } })
              .catch(error => notice.error(error instanceof Error ? error.message : tr('连接失败')))
            return true
          }
        }
      }
      if (this.mediaEdges.some(item => item.source === source && item.target === target)) return false
      this.checkpoint()
      const stamp = nextMediaEdgeStamp(this.edges)
      const isOutputBinding = isWatermarkVideo || isComposerShot || isComposerVideo || isComposerWatermark || isEnhancementVideo
      const orderIndex = isComposerShot || isComposerVideo
        ? this.mediaEdges.filter(item => item.target === target && item.targetHandle !== 'watermark-input').length
        : 0
      const edgeType = isShotSequence ? 'shot_sequence' : isOutputBinding ? 'output_binding' : 'asset_reference'
      const item = edge(-stamp, `media-edge-${stamp}`, source, target, edgeType, orderIndex)
      if (isAssetReference || isShotReference || isSheetReference) {
        item.sourceHandle = 'asset-output'
        item.targetHandle = 'asset-input'
      } else if (isShotSequence) {
        item.sourceHandle = 'sequence-output'
        item.targetHandle = 'sequence-input'
      } else if (isWatermarkVideo) {
        item.sourceHandle = 'output-output'
        item.targetHandle = 'watermark-video-input'
      } else if (isComposerShot) {
        item.sourceHandle = 'sequence-output'
        item.targetHandle = 'shot-input'
      } else if (isComposerVideo || isEnhancementVideo) {
        item.sourceHandle = isEnhancementVideo ? handles.sourceHandle || 'output-output' : 'output-output'
        item.targetHandle = 'video-input'
      } else if (isComposerWatermark) {
        item.sourceHandle = 'watermark-output'
        item.targetHandle = 'watermark-input'
      }
      this.mediaEdges.push(item); this.edges.push(item); this.persistLayout()
      if (isShotReference && sceneReferenceFromNode(sourceNode, this.videos)) {
        void this.syncShotReferenceMedia(targetNode.id)
      }
      notice.success(isAssetReference
        ? tr('参考图片已连接到资产')
        : isSheetReference
          ? tr('参考图片已连接到线稿故事版')
        : isEnhancementVideo
          ? tr('视频已连接')
        : isShotSequence
          ? tr('视频顺序已连接')
          : isWatermarkVideo
            ? tr('视频已连接到水印')
            : isComposerWatermark
              ? tr('水印已连接到视频合成器')
              : isComposerShot || isComposerVideo
                ? tr('视频已加入成片输入')
                : tr('参考资源已连接到视频'))
      return true
    },
    connectMediaNodes(
      sources: string[],
      target: string,
      handles: { sourceHandle?: string | null; targetHandle?: string | null } = {},
    ): number {
      const uniqueSources = [...new Set(sources.filter(key => Boolean(key) && key !== target))]
      if (!uniqueSources.length) return 0
      if (uniqueSources.length === 1) {
        return this.connectMediaNode(uniqueSources[0]!, target, handles) ? 1 : 0
      }
      const targetNode = this.nodeByKey(target)
      if (!targetNode) return 0
      if (!nodeCapabilities(targetNode.kind).target && workbenchNodeHandles(targetNode.kind, targetNode.data).target.length === 0) return 0
      if (targetNode.kind === 'video_enhancement') {
        return this.connectMediaNode(uniqueSources[0]!, target, handles) ? 1 : 0
      }
      const hasExplicitHandles = Boolean(handles.sourceHandle || handles.targetHandle)
      const usesHandles = (sourceHandle: string, targetHandle: string) => !hasExplicitHandles
        || (handles.sourceHandle === sourceHandle && handles.targetHandle === targetHandle)

      let sceneToSave: Scene | null = null
      let nextAssetIds: number[] | null = null
      let nextVariantBindings: Record<string, number | null | (number | null)[]> | null = null
      let sceneDirty = false
      const pendingEdges: WorkbenchEdge[] = []
      const pendingMediaSources = new Set<string>()
      let needsShotRefSync = false
      let connectedCount = 0
      let nextStamp = nextMediaEdgeStamp(this.edges)
      let composerOrderBase = this.mediaEdges.filter(item => item.target === target && item.targetHandle !== 'watermark-input').length

      for (const source of uniqueSources) {
        const sourceNode = this.nodeByKey(source)
        if (!sourceNode || !nodeCapabilities(sourceNode.kind).source) continue
        const isShotSelfReference = sourceNode.kind === 'shot'
          && targetNode.kind === 'shot'
          && source !== target
          && handles.sourceHandle === 'asset-output'
          && handles.targetHandle === 'asset-input'
          && Boolean(shotCompletedActiveVideo(sourceNode, this.videos))
        const isShotReference = targetNode.kind === 'shot'
          && ((['asset', 'audio_reference', 'digital_human', 'image_media', 'video_media', 'audio_media', 'video_result'].includes(sourceNode.kind)
            && usesHandles('asset-output', 'asset-input'))
            || isShotSelfReference)
        const isAssetReference = targetNode.kind === 'asset'
          && ['asset', 'digital_human', 'image_media'].includes(sourceNode.kind)
          && source !== target
          && usesHandles('asset-output', 'asset-input')
        const isSheetReference = targetNode.kind === 'image_media'
          && isAutoSceneReferenceNode(targetNode)
          && targetNode.data.mention_url === SHEET_ID
          && ['asset', 'digital_human', 'image_media'].includes(sourceNode.kind)
          && source !== target
          && usesHandles('asset-output', 'asset-input')
        const isComposerShot = targetNode.kind === 'video_composer'
          && sourceNode.kind === 'shot'
          && usesHandles('sequence-output', 'shot-input')
        const isComposerVideo = targetNode.kind === 'video_composer'
          && ['shot', 'video_result', 'video_media', 'video_enhancement'].includes(sourceNode.kind)
          && usesHandles('output-output', 'video-input')
        if (!isShotReference && !isAssetReference && !isSheetReference && !isComposerShot && !isComposerVideo) continue

        if ((isShotReference || isSheetReference) && sourceNode.kind === 'asset') {
          const scene: Scene | null = sceneToSave ?? (isSheetReference
            ? (this.scenes.find(item => item.id === Number(targetNode.data.scene_id)) ?? null)
            : (targetNode.data.scene as Scene | undefined) ?? null)
          if (!scene) continue
          if (this.edges.some(item => item.source === source && item.target === target)) continue
          sceneToSave = scene
          if (nextAssetIds === null) nextAssetIds = [...sceneAssetIds(scene)]
          if (nextVariantBindings === null) nextVariantBindings = { ...readSceneVariantBindings(scene.metadata?.asset_variant_ids) }

          const variantId = typeof sourceNode.data.variant_id === 'number' ? sourceNode.data.variant_id : null
          const hasVariants = Boolean((sourceNode.data.asset as Asset | undefined)?.variants?.length)
          if (!nextAssetIds.includes(sourceNode.id)) {
            nextAssetIds.push(sourceNode.id)
            if (variantId !== null || hasVariants) {
              nextVariantBindings[sourceNode.id] = variantId
            }
            sceneDirty = true
            connectedCount += 1
            continue
          }
          // Same asset already bound (possibly via another variant in this batch or existing scene): merge variant selection
          const assetObj = sourceNode.data.asset as Asset | undefined
          const defaultVariantId = assetObj?.variants
            ?.filter(v => this.chapter && v.chapter_numbers?.includes(this.chapter.number))
            .sort((a, b) => b.id - a.id)[0]?.id ?? null
          const existingSelection = Object.hasOwn(nextVariantBindings, sourceNode.id)
            ? selectedVariantIds(nextVariantBindings[sourceNode.id])
            : [defaultVariantId]
          if (!existingSelection.includes(variantId)) {
            nextVariantBindings[sourceNode.id] = compactVariantSelection([...existingSelection, variantId])
            sceneDirty = true
            connectedCount += 1
            continue
          }
          if (!isSheetReference) continue
        }

        if (this.mediaEdges.some(item => item.source === source && item.target === target) || pendingMediaSources.has(source)) continue
        pendingMediaSources.add(source)
        const stamp = nextStamp++
        const isOutputBinding = isComposerShot || isComposerVideo
        const orderIndex = isOutputBinding ? composerOrderBase++ : 0
        const edgeType = isOutputBinding ? 'output_binding' : 'asset_reference'
        const item = edge(-stamp, `media-edge-${stamp}`, source, target, edgeType, orderIndex)
        if (isAssetReference || isShotReference || isSheetReference) {
          item.sourceHandle = 'asset-output'
          item.targetHandle = 'asset-input'
        } else if (isComposerShot) {
          item.sourceHandle = 'sequence-output'
          item.targetHandle = 'shot-input'
        } else if (isComposerVideo) {
          item.sourceHandle = 'output-output'
          item.targetHandle = 'video-input'
        }
        pendingEdges.push(item)
        if (isShotReference && sceneReferenceFromNode(sourceNode, this.videos)) {
          needsShotRefSync = true
        }
        connectedCount += 1
      }

      if (!connectedCount) return 0
      this.checkpoint()
      if (pendingEdges.length) {
        this.mediaEdges.push(...pendingEdges)
        this.edges.push(...pendingEdges)
        this.persistLayout()
      }
      if (sceneDirty && sceneToSave && nextAssetIds) {
        const patch: Partial<Scene> = { asset_ids: nextAssetIds }
        if (nextVariantBindings && Object.keys(nextVariantBindings).length) {
          patch.metadata = { ...sceneToSave.metadata, asset_variant_ids: nextVariantBindings }
        }
        void this.saveScene(sceneToSave.id, patch)
          .catch(error => notice.error(error instanceof Error ? error.message : tr('连接失败')))
      }
      if (needsShotRefSync) {
        void this.syncShotReferenceMedia(targetNode.id)
      }
      notice.success(tr('已批量连接 {p0} 个资源', { p0: connectedCount }))
      return connectedCount
    },
    deleteMediaEdge(edgeKey: string) {
      const connection = this.mediaEdges.find(item => item.key === edgeKey)
      if (!connection) return false
      const target = this.nodeByKey(connection.target)
      if (target?.kind === 'video_enhancement' && target.data.export_id) {
        notice.error(tr('此视频已锁定，请重新拉线创建新视频'))
        return false
      }
      const sourceNode = this.nodeByKey(connection.source)
      const removedReference = connection.type === 'asset_reference' && target?.kind === 'shot' && sourceNode
        ? sceneReferenceFromNode(sourceNode, this.videos)
        : null
      this.checkpoint()
      this.mediaEdges = this.mediaEdges.filter(item => item.key !== edgeKey)
      this.edges = this.edges.filter(item => item.key !== edgeKey)
      this.selectedEdgeKeys = this.selectedEdgeKeys.filter(key => key !== edgeKey)
      this.persistLayout()
      if (target?.kind === 'shot' && removedReference) {
        void this.syncShotReferenceMedia(target.id, removedReference)
      }
      notice.success(tr('已移除参考资源'))
      return true
    },
    updateMediaEdgeConfig(edgeKey: string, patch: Record<string, unknown>) {
      const mediaEdge = this.mediaEdges.find(item => item.key === edgeKey)
      if (!mediaEdge) return false
      this.checkpoint()
      mediaEdge.config = { ...(mediaEdge.config || {}), ...patch }
      const graphEdge = this.edges.find(item => item.key === edgeKey)
      if (graphEdge) graphEdge.config = { ...mediaEdge.config }
      this.persistLayout()
      return true
    },
    async removeReferenceEdge(edgeKey: string) {
      if (this.mediaEdges.some(item => item.key === edgeKey))
        return this.deleteMediaEdge(edgeKey)
      const target = this.edges.find(item => item.key === edgeKey && item.type === 'asset_reference')
      if (!target) return false
      const sourceNode = this.nodeByKey(target.source)
      const targetNode = this.nodeByKey(target.target)
      const isSheetTarget = targetNode?.kind === 'image_media'
        && isAutoSceneReferenceNode(targetNode)
        && targetNode.data.mention_url === SHEET_ID
      const scene = targetNode?.kind === 'shot'
        ? targetNode.data.scene as Scene | undefined
        : isSheetTarget
          ? this.scenes.find(item => item.id === Number(targetNode.data.scene_id))
          : undefined
      if (scene && isAutoSceneReferenceEdge(target) && sourceNode && sourceNode.kind !== 'asset' && sourceNode.kind !== 'digital_human') {
        const reference = sceneReferenceFromNode(sourceNode, this.videos)
        if (!reference) return false
        await this.removeSceneReference(scene.id, reference)
        return true
      }
      if (!sourceNode || sourceNode.kind !== 'asset' || !scene) return false
      const storedBindings = readSceneVariantBindings(scene.metadata?.asset_variant_ids)
      if (Array.isArray(storedBindings[sourceNode.id])) {
        const remaining = selectedVariantIds(storedBindings[sourceNode.id]).filter(id => id !== (sourceNode.data.variant_id ?? null))
        if (remaining.length) storedBindings[sourceNode.id] = remaining
        else delete storedBindings[sourceNode.id]
        await this.saveScene(scene.id, {
          asset_ids: remaining.length ? sceneAssetIds(scene) : sceneAssetIds(scene).filter(id => id !== sourceNode.id),
          metadata: { ...scene.metadata, asset_variant_ids: storedBindings },
        })
        return true
      }
      const bindings = { ...(scene.metadata?.asset_variant_ids as Record<string, number | null> || {}) }
      const alternative = this.edges.find(item => item.key !== edgeKey && item.type === 'asset_reference' && item.target === target.target
        && this.nodeByKey(item.source)?.kind === 'asset' && this.nodeByKey(item.source)?.id === sourceNode.id)
      if (alternative) {
        bindings[String(sourceNode.id)] = (this.nodeByKey(alternative.source)?.data.variant_id as number | undefined) ?? null
        await this.saveScene(scene.id, { metadata: { ...scene.metadata, asset_variant_ids: bindings } })
        this.mediaEdges = this.mediaEdges.filter(item => item.key !== alternative.key)
        this.rebuildGraph()
        this.persistLayout()
      } else {
        const patch: Partial<Scene> = { asset_ids: sceneAssetIds(scene).filter(id => id !== sourceNode.id) }
        if (Object.hasOwn(bindings, String(sourceNode.id))) {
          delete bindings[String(sourceNode.id)]
          patch.metadata = { ...scene.metadata, asset_variant_ids: bindings }
        }
        await this.saveScene(scene.id, patch)
      }
      return true
    },
    connectedShotReferenceMedia(sceneId: number): VideoReferenceMedia[] {
      const edges = this.edges
        .filter(edge => edge.type === 'asset_reference' && edge.target === `shot-${sceneId}`)
        .sort((left, right) => left.orderIndex - right.orderIndex || left.id - right.id)
      const items: VideoReferenceMedia[] = []
      for (const itemEdge of edges) {
        const sourceNode = this.nodeByKey(itemEdge.source)
        if (!sourceNode) continue
        const reference = sceneReferenceFromNode(sourceNode, this.videos)
        if (reference) items.push(reference)
      }
      return deduplicateReferenceMedia(items)
    },
    async queueSceneSave(sceneId: number, work: () => Promise<void>) {
      const previous = this.pendingSceneSaves.get(sceneId) ?? Promise.resolve()
      const current = previous.catch(() => undefined).then(work).finally(() => {
        if (this.pendingSceneSaves.get(sceneId) === current) {
          this.pendingSceneSaves.delete(sceneId)
        }
      })
      this.pendingSceneSaves.set(sceneId, current)
      await current
    },
    async flushPendingSceneSaves() {
      await Promise.allSettled([...this.pendingSceneSaves.values()])
    },
    async syncShotReferenceMedia(sceneId: number, removedReference?: VideoReferenceMedia | null) {
      await this.queueSceneSave(sceneId, async () => {
        const latest = this.scenes.find(item => item.id === sceneId)
        if (!latest) return
        const connected = this.connectedShotReferenceMedia(sceneId)
        const existing = readVideoReferenceMedia(latest.metadata?.video_reference_media)
          .filter(item => !removedReference || !referencesMatch(item, removedReference))
        const nextMedia = deduplicateReferenceMedia([...existing, ...connected])
        let nextPrompt = latest.prompt || ''
        if (removedReference) {
          nextPrompt = nextPrompt.split(videoReferenceMentionSyntax(removedReference)).join('')
          if (removedReference.library_resource_id && removedReference.mention_name) {
            nextPrompt = nextPrompt.split(`@{${removedReference.mention_name}}`).join('')
          }
          nextPrompt = nextPrompt.trimEnd()
        }
        const prevMedia = readVideoReferenceMedia(latest.metadata?.video_reference_media)
        const promptChanged = nextPrompt !== (latest.prompt || '')
        if (JSON.stringify(prevMedia) === JSON.stringify(nextMedia) && !promptChanged) return
        const nextMetadata = { ...(latest.metadata || {}), video_reference_media: nextMedia }
        const optimistic: Scene = {
          ...latest,
          ...(promptChanged ? { prompt: nextPrompt } : {}),
          metadata: nextMetadata,
        }
        this.scenes = this.scenes.map(item => item.id === sceneId ? optimistic : item)
        this.rebuildGraph()
        try {
          const patch: Partial<Scene> = {
            ...(promptChanged ? { prompt: nextPrompt } : {}),
            metadata: nextMetadata,
          }
          const response = await api.updateScene(sceneId, patch, promptChanged ? (latest.prompt ?? null) : undefined)
          if (response?.data) {
            this.scenes = this.scenes.map(item => item.id === sceneId ? response.data : item)
            this.rebuildGraph()
          }
        } catch (error) {
          notice.error(error instanceof Error ? error.message : tr('参考素材同步失败'))
        }
      })
    },
    async removeSceneReference(sceneId: number, removedReference: VideoReferenceMedia) {
      await this.queueSceneSave(sceneId, async () => {
        const latest = this.scenes.find(item => item.id === sceneId)
        if (!latest) return
        const isSheet = removedReference.mention_url === 'novelvids:storyboard-sheet'
        const currentMedia = readVideoReferenceMedia(latest.metadata?.video_reference_media)
        const nextMedia = isSheet
          ? currentMedia.filter(item => item.mention_url !== 'novelvids:storyboard-sheet')
          : currentMedia.filter(item => !referencesMatch(item, removedReference))
        let nextPrompt = latest.prompt || ''
        if (isSheet) {
          nextPrompt = unbindSheet(nextPrompt, latest)
        } else {
          nextPrompt = nextPrompt.split(videoReferenceMentionSyntax(removedReference)).join('').trimEnd()
        }
        const promptChanged = nextPrompt !== (latest.prompt || '')
        const nextMetadata = {
          ...(latest.metadata || {}),
          ...(isSheet ? { storyboard_sheet_excluded: true } : {}),
          video_reference_media: nextMedia,
        }
        const patch: Partial<Scene> = {
          ...(promptChanged ? { prompt: nextPrompt } : {}),
          metadata: nextMetadata,
        }
        const response = await api.updateScene(sceneId, patch, promptChanged ? (latest.prompt ?? null) : undefined)
        const updated = response?.data ?? { ...latest, ...patch }
        this.scenes = this.scenes.map(item => item.id === sceneId ? updated : item)
        this.rebuildGraph()
        notice.success(tr('已移除参考资源'))
      })
    },
    async saveScene(sceneId: number, patch: Partial<Scene>) {
      await this.queueSceneSave(sceneId, async () => {
        const source = this.nodes.find(item => item.kind === 'shot' && item.id === sceneId)?.data.scene as Scene | undefined
        const expected = Object.hasOwn(patch, 'prompt') ? (source ?? this.scenes.find(item => item.id === sceneId))?.prompt ?? null : undefined
        const updated = (await api.updateScene(sceneId, patch, expected)).data
        this.scenes = this.scenes.map(item => item.id === sceneId ? updated : item); this.rebuildGraph(); notice.success(tr('镜头已保存'))
      })
    },
    async refreshAgentPrompts(targets: { kind: string; target_id: number }[]) {
      const epoch = this.loadEpoch.snapshot()
      const chapterId = this.chapterId
      const sceneIds = new Set(targets.filter(target => target.kind === 'scene').map(target => target.target_id))
      const variantIds = new Set(targets.filter(target => target.kind === 'variant').map(target => target.target_id))
      const assetIds = new Set([...targets.filter(target => target.kind === 'asset').map(target => target.target_id),
        ...this.assets.filter(asset => asset.variants?.some(variant => variantIds.has(variant.id))).map(asset => asset.id)])
      const [scenes, assets] = await Promise.all([
        Promise.all(this.scenes.filter(scene => sceneIds.has(scene.id)).map(async scene => (await api.scene(scene.id)).data)),
        Promise.all(this.assets.filter(asset => assetIds.has(asset.id)).map(async asset => (await api.asset(asset.id)).data)),
      ])
      if (this.chapterId !== chapterId || !this.loadEpoch.isCurrent(epoch)) return
      this.scenes = this.scenes.map(scene => scenes.find(updated => updated.id === scene.id) || scene)
      this.assets = this.assets.map(asset => assets.find(updated => updated.id === asset.id) || asset)
      const conflicts: string[] = []
      for (const item of this.nodes) {
        if (item.kind === 'shot') {
          const updated = scenes.find(scene => scene.id === item.id)
          if (updated) {
            if (item.data.prompt_dirty === true) conflicts.push(item.title)
            else item.data = { ...item.data, scene: updated }
          }
        } else if (item.kind === 'asset') {
          const updated = assets.find(asset => asset.id === item.id)
          if (updated) {
            if (item.data.prompt_dirty === true) conflicts.push(item.title)
            else item.data = { ...item.data, asset: updated }
          }
        }
      }
      return conflicts
    },
    async refreshAgentObjects() {
      const epoch = this.loadEpoch.snapshot()
      const chapterId = this.chapterId
      const response = await api.workbenchBootstrap(this.novelId, chapterId)
      if (this.chapterId !== chapterId || !this.loadEpoch.isCurrent(epoch)) return
      const drafts = new Map([
        ...Object.entries(this.removedAgentDrafts),
        ...this.nodes.filter(item => item.data.prompt_dirty === true).map(item => [item.key, cloneValue(item)] as const),
      ])
      this.applyWorkbenchBootstrap(response.data)
      const conflicts: string[] = []
      for (const item of this.nodes) {
        const draft = drafts.get(item.key)
        if (draft) {
          item.data = { ...item.data, ...draft.data }
          item.position = draft.position; item.size = draft.size
          conflicts.push(item.title)
          drafts.delete(item.key)
        }
      }
      this.removedAgentDrafts = Object.fromEntries(drafts)
      this.selectedNodeKeys = this.selectedNodeKeys.filter(key => this.nodes.some(item => item.key === key))
      this.selectedEdgeKeys = this.selectedEdgeKeys.filter(key => this.edges.some(item => item.key === key))
      if (conflicts.length) notice.info(tr('助手调整已保存；{p0} 的本地草稿已保留。', { p0: conflicts.join('、') }))
    },
    async setActiveVideo(sceneId: number, videoId: number) {
      const scene = this.scenes.find(item => item.id === sceneId)
      if (!scene || !this.videos[sceneId]?.some(video => video.id === videoId)) return null
      const nextMetadata = sceneWithActiveVideo(scene, videoId).metadata
      const updated = (await api.updateScene(sceneId, { metadata: nextMetadata })).data
      this.scenes = this.scenes.map(item => item.id === sceneId ? updated : item)
      this.rebuildGraph()
      notice.success(tr('已切换镜头视频版本'))
      return updated
    },
    async saveAsset(assetId: number, patch: Partial<Asset>) {
      const source = this.nodes.find(item => item.kind === 'asset' && item.id === assetId)?.data.asset as Asset | undefined
      const expected = Object.hasOwn(patch, 'base_traits') ? (source ?? this.assets.find(item => item.id === assetId))?.base_traits ?? null : undefined
      const updated = (await api.updateAsset(assetId, patch, expected)).data
      this.assets = this.assets.map(item => item.id === assetId ? updated : item)
      this.rebuildGraph()
      notice.success(tr('资产描述已保存'))
    },
    async addEmptyAsset(position?: Point) {
      const epoch = this.loadEpoch.snapshot()
      const names = new Set(this.assets.map(item => item.canonical_name))
      let suffix = 1
      while (names.has(tr('资产 {p0}', { p0: suffix }))) suffix += 1
      const created = (await api.createAsset({
        novel_id: this.novelId,
        chapter_id: this.chapterId,
        asset_type: AssetTypeEnum.PERSON,
        canonical_name: tr('资产 {p0}', { p0: suffix }),
        metadata: {
          [REUSABLE_ASSET_PLACEHOLDER_KEY]: true,
          ...newImageSettings(this.imageModelOptions),
        },
      })).data
      if (!this.loadEpoch.isCurrent(epoch)) return null
      this.assets.push(created)
      this.rebuildGraph()
      const item = this.nodeByKey(`asset-${created.id}`) || null
      if (item && position) item.position = position
      const previousSelection = [...this.selectedNodeKeys]
      const previousEdgeSelection = [...this.selectedEdgeKeys]
      if (item) this.selectNode(item.key)
      this.recordHistory({ createdAssetId: created.id, previousSelection, previousEdgeSelection })
      this.persistLayout()
      notice.success(tr('已添加空资产'))
      return item
    },
    reusableAssetName(name: string, targetAssetId: number) {
      const base = name.trim() || tr('复用资产')
      const usedNames = new Set(this.assets.filter(asset => asset.id !== targetAssetId).map(asset => `${asset.asset_type}:${asset.canonical_name}`))
      const target = this.assets.find(asset => asset.id === targetAssetId)
      if (!target || !usedNames.has(`${target.asset_type}:${base}`)) return base
      let suffix = 2
      while (usedNames.has(`${target.asset_type}:${base} ${suffix}`)) suffix += 1
      return `${base} ${suffix}`
    },
    async applyPublicAssetToPlaceholder(placeholderId: number, source: Asset) {
      const placeholder = this.assets.find(asset => asset.id === placeholderId)
      if (!placeholder || !isReusableAssetPlaceholder(placeholder)) throw new Error(tr('请从新建的空资产选择公共资产'))
      if (placeholder.asset_type !== source.asset_type) throw new Error(tr('只能选择与当前节点类型一致的公共资产'))
      const sourceMetadata = source.metadata && typeof source.metadata === 'object' && !Array.isArray(source.metadata)
        ? source.metadata as Record<string, unknown>
        : {}
      const updated = (await api.updateAsset(placeholderId, {
        canonical_name: this.reusableAssetName(source.canonical_name, placeholderId),
        aliases: source.aliases,
        description: source.description,
        base_traits: source.base_traits,
        main_image: source.main_image,
        angle_image_1: source.angle_image_1,
        angle_image_2: source.angle_image_2,
        image_source: source.image_source,
        is_global: false,
        metadata: {
          ...sourceMetadata,
          library_source: 'public',
          source_asset_id: source.id,
          [REUSABLE_ASSET_PLACEHOLDER_KEY]: false,
        },
      })).data
      this.assets = this.assets.map(asset => asset.id === placeholderId ? updated : asset)
      this.rebuildGraph()
      notice.success(tr('已应用公共资产「{p0}」', { p0: updated.canonical_name }))
      return this.nodeByKey(`asset-${updated.id}`) || null
    },
    async applyPublicDigitalHumanToPlaceholder(placeholderId: number, human: DigitalHuman) {
      const placeholder = this.assets.find(asset => asset.id === placeholderId)
      if (!placeholder || !isReusableAssetPlaceholder(placeholder)) throw new Error(tr('请从新建的空资产选择公共人物'))
      if (placeholder.asset_type !== AssetTypeEnum.PERSON) throw new Error(tr('公共人物只能用于人物资产'))
      const currentMetadata = placeholder.metadata && typeof placeholder.metadata === 'object' && !Array.isArray(placeholder.metadata)
        ? placeholder.metadata as Record<string, unknown>
        : {}
      const currentWorkbench = currentMetadata.workbench && typeof currentMetadata.workbench === 'object' && !Array.isArray(currentMetadata.workbench)
        ? currentMetadata.workbench as Record<string, unknown>
        : {}
      const updated = (await api.updateAsset(placeholderId, {
        canonical_name: this.reusableAssetName(human.occupation || tr('公共人物'), placeholderId),
        description: tr('{p0} · {p1} · {p2} 岁{p3}', { p0: human.country, p1: human.gender, p2: human.age, p3: human.occupation ? ` · ${human.occupation}` : '' }),
        main_image: human.image_url,
        is_global: false,
        metadata: {
          ...currentMetadata,
          library_source: 'public',
          source_asset_id: human.asset_id,
          gender: human.gender,
          age: human.age,
          country: human.country,
          occupation: human.occupation,
          [REUSABLE_ASSET_PLACEHOLDER_KEY]: false,
          workbench: {
            ...currentWorkbench,
            digitalHumanAssetId: human.asset_id,
            digitalHumanPreviewUrl: human.image_url,
          },
        },
      })).data
      this.assets = this.assets.map(asset => asset.id === placeholderId ? updated : asset)
      this.rebuildGraph()
      notice.success(tr('已应用公共人物「{p0}」', { p0: updated.canonical_name }))
      return this.nodeByKey(`asset-${updated.id}`) || null
    },
    async reuseProjectAssetInPlaceholder(placeholderId: number, source: Asset) {
      const placeholder = this.assets.find(asset => asset.id === placeholderId)
      if (!placeholder || !isReusableAssetPlaceholder(placeholder)) throw new Error(tr('请从新建的空资产选择项目资产'))
      if (placeholder.asset_type !== source.asset_type) throw new Error(tr('只能选择与当前节点类型一致的项目资产'))
      if (placeholder.novel_id !== source.novel_id || source.novel_id !== this.novelId) throw new Error(tr('只能复用当前项目的资产'))
      const placeholderNode = this.nodeByKey(`asset-${placeholderId}`)
      const position = placeholderNode ? { ...placeholderNode.position } : null
      const zIndex = placeholderNode?.zIndex
      const reused = (await api.reuseAsset(source.id, this.chapterId)).data
      const merged = (await api.mergeAssets(placeholderId, reused.id)).data.asset
      this.assets = [...this.assets.filter(asset => asset.id !== placeholderId && asset.id !== reused.id), merged]
      this.rebuildGraph()
      const item = this.nodeByKey(`asset-${merged.id}`) || null
      if (item && position) item.position = position
      if (item && zIndex !== undefined) item.zIndex = zIndex
      if (item) this.selectNode(item.key)
      this.persistLayout()
      notice.success(tr('已复用项目资产「{p0}」', { p0: merged.canonical_name }))
      return item
    },
    async reuseAsset(assetId: number, position?: Point) {
      const existing = this.nodeByKey(`asset-${assetId}`)
      if (existing) {
        this.selectNode(existing.key)
        return existing
      }
      const reused = (await api.reuseAsset(assetId, this.chapterId)).data
      this.assets.push(reused)
      this.rebuildGraph()
      const item = this.nodeByKey(`asset-${reused.id}`) || null
      if (item && position) item.position = position
      if (item) this.selectNode(item.key)
      this.persistLayout()
      notice.success(tr('已复用资产「{p0}」', { p0: reused.canonical_name }))
      return item
    },
    async setAssetMainImage(assetId: number, url: string | null) {
      const updated = (await api.updateAsset(assetId, { main_image: url } as Partial<Asset>)).data
      this.assets = this.assets.map(item => item.id === assetId ? updated : item)
      this.rebuildGraph()
      notice.success(url ? tr('已设为主图') : tr('已清除主图'))
      return updated
    },
    async replaceAssetImage(assetId: number, file: File, variantId?: number) {
      const asset = this.assets.find(item => item.id === assetId)
      if (!asset) return null
      const variant = asset.variants?.find(item => item.id === variantId)
      const target = variantId === undefined ? asset : variant
      if (!target) return null
      const currentImageMetadata = assetImageMediaMetadata(target)
      const uploaded = await api.upload(file)
      const originalFilename = uploaded.original_filename || file.name
      const metadata = patchAssetImageMediaMetadata(target.metadata, {
          source: 'upload',
          assetTypeExplicit: currentImageMetadata.source === 'upload'
            ? currentImageMetadata.assetTypeExplicit
            : true,
          filename: uploaded.filename,
          originalFilename,
          mimeType: uploaded.content_type || file.type,
          width: undefined,
          height: undefined,
          annotations: [],
        })
      if (variant) {
        const url = persistedMediaRef(uploaded)
        const updated = await this.saveAssetVariant(assetId, variant.id, {
          images: [url, ...variant.images.filter(image => image !== url)], metadata,
        })
        notice.success(tr('资产图片已更新'))
        return updated
      }
      const updated = (await api.updateAsset(assetId, {
        main_image: persistedMediaRef(uploaded), metadata,
      })).data
      this.assets = this.assets.map(item => item.id === updated.id ? updated : item)
      this.rebuildGraph()
      notice.success(tr('资产图片已更新'))
      return updated
    },
    async updateAssetImageMetadata(assetId: number, patch: { width?: number; height?: number }, variantId?: number) {
      const asset = this.assets.find(item => item.id === assetId)
      if (!asset) return null
      const next = Object.fromEntries(Object.entries(patch)
        .filter(([, value]) => typeof value === 'number' && Number.isFinite(value) && value > 0))
      if (!Object.keys(next).length) return asset
      if (variantId !== undefined) {
        const variant = asset.variants?.find(item => item.id === variantId)
        if (!variant) return null
        return await this.saveAssetVariant(assetId, variantId, { metadata: patchAssetImageMediaMetadata(variant.metadata, next) })
      }
      const updated = (await api.updateAsset(assetId, {
        metadata: patchAssetImageMediaMetadata(asset.metadata, next),
      })).data
      this.assets = this.assets.map(item => item.id === updated.id ? updated : item)
      this.rebuildGraph()
      return updated
    },
    async saveAssetImageAnnotations(assetId: number, annotations: ImageAnnotation[], variantId?: number) {
      const asset = this.assets.find(item => item.id === assetId)
      if (!asset) return null
      if (variantId !== undefined) {
        const variant = asset.variants?.find(item => item.id === variantId)
        if (!variant) return null
        const updated = await this.saveAssetVariant(assetId, variantId, {
          metadata: patchAssetImageMediaMetadata(variant.metadata, { annotations: cloneValue(annotations) }),
        })
        notice.success(tr('图片标注已保存'))
        return updated
      }
      const updated = (await api.updateAsset(assetId, {
        metadata: patchAssetImageMediaMetadata(asset.metadata, {
          annotations: cloneValue(annotations),
        }),
      })).data
      this.assets = this.assets.map(item => item.id === updated.id ? updated : item)
      this.rebuildGraph()
      notice.success(tr('图片标注已保存'))
      return updated
    },
    async saveAssetVariant(assetId: number, variantId: number, patch: Partial<AssetVariant>) {
      const current = this.assets.find(asset => asset.id === assetId)?.variants?.find(variant => variant.id === variantId)
      const updated = (await api.updateAssetVariant(assetId, variantId, patch,
        patch.base_traits !== undefined ? current?.base_traits : undefined)).data
      this.assets = this.assets.map(asset => asset.id === assetId
        ? { ...asset, variants: (asset.variants || []).map(variant => variant.id === variantId ? updated : variant) }
        : asset)
      this.rebuildGraph()
      return updated
    },
    async createAssetVariant(assetId: number, data: { name: string; description?: string; base_traits?: string; chapter_numbers?: number[]; metadata?: Record<string, unknown> }) {
      const parent = this.nodeByKey(assetNodeKey(assetId))
      const position = { x: parent?.position.x ?? 480,
        y: Math.max(0, ...this.nodes.filter(item => item.kind === 'asset').map(item => item.position.y + (item.size?.height || MEDIA_ROW_STEP - MEDIA_ROW_GAP))) + 64 }
      const created = (await api.createAssetVariant(assetId, data)).data
      this.assets = this.assets.map(asset => asset.id === assetId
        ? { ...asset, variants: [...(asset.variants || []), created] }
        : asset)
      this.rebuildGraph()
      const added = this.nodeByKey(assetNodeKey(assetId, created.id))
      if (added) { added.position = position; this.selectNode(added.key); this.persistLayout() }
      notice.success(tr('已新增形态「{p0}」', { p0: created.name }))
      return created
    },
    async deleteAssetVariant(assetId: number, variantId: number) {
      await api.deleteAssetVariant(assetId, variantId)
      this.assets = this.assets.map(asset => asset.id === assetId
        ? { ...asset, variants: (asset.variants || []).filter(variant => variant.id !== variantId) }
        : asset)
      this.rebuildGraph()
      notice.success(tr('资产形态已删除'))
    },
    assetGenerationReferenceImages(assetId: number, variantId?: number) {
      const target = this.nodeByKey(assetNodeKey(assetId, variantId))
      if (!target) return []
      const urls = this.edges
        .filter(item => item.type === 'asset_reference' && item.target === target.key)
        .sort((left, right) => left.orderIndex - right.orderIndex || left.id - right.id)
        .flatMap((item) => {
          const source = this.nodeByKey(item.source)
          if (!source) return []
          if (source.kind === 'asset') {
            const sourceAsset = assetForWorkbenchNode(source)
            return sourceAsset ? assetSelectedImageCandidates(sourceAsset).map(image => image.url) : []
          }
          if (source.kind === 'digital_human') {
            const resource = source.data.resource as { image_url?: string } | undefined
            return resource?.image_url ? [resource.image_url] : []
          }
          const url = source.data.storage_ref || source.data.url
          return typeof url === 'string' ? [url] : []
        })
      return [...new Set(urls.filter(Boolean))].slice(0, 10)
    },
    resumeAssetGenerations(active: AssetActiveGeneration[], savedNodes?: Record<string, SavedNodeLayout>) {
      const byNode = new Map(active.map(item => [assetNodeKey(item.asset_id, item.variant_id ?? undefined), item]))
      for (const node of this.nodes) {
        if (node.kind !== 'asset') continue
        const current = byNode.get(node.key)
        const id = current?.task_id ?? savedNodes?.[node.key]?.assetGenerationTaskId
        if (typeof id === 'string' && id) {
          void this.trackAssetGeneration(node.id, node.key, { id, status: current?.status })
        }
      }
    },
    async generateAsset(assetId: number, variantId?: number, saveDraft?: () => Promise<void>) {
      if (this.busyAssetIds.includes(assetId)) return
      const epoch = this.loadEpoch.snapshot()
      await this.trackAssetGeneration(assetId, assetNodeKey(assetId, variantId), async () => {
        if (saveDraft) await saveDraft()
        this.loadEpoch.assertCurrent(epoch)
        const references = this.assetGenerationReferenceImages(assetId, variantId)
        return (await api.generateAsset(assetId, variantId, references)).data
      })
    },
    async trackAssetGeneration(assetId: number, key: string, source: AssetTask | (() => Promise<AiTask>)) {
      if (this.assetGenerations[key]) return
      const epoch = this.loadEpoch.snapshot()
      const controller = this.beginPendingWork()
      this.assetGenerations[key] = { assetId }
      delete this.assetGenerationErrors[key]
      try {
        const initial = typeof source === 'function' ? await source() : source
        this.loadEpoch.assertCurrent(epoch)
        const taskId = initial.id
        this.assetGenerations[key] = { assetId, taskId, status: initial.status }
        this.persistLayout()
        const task = initial.status !== undefined && terminal.has(initial.status) ? initial
          : await pollUntilTerminal(async signal => {
            const current = (await api.task(taskId, signal)).data
            this.loadEpoch.assertCurrent(epoch)
            this.assetGenerations[key] = { assetId, taskId, status: current.status }
            return current
          }, { signal: controller.signal, intervalMs: 2500, terminalStatuses: terminal,
            retryOnError: retryableStatusError, requestTimeoutMs: 45_000 })
        this.loadEpoch.assertCurrent(epoch)
        if (task.status !== TaskStatusEnum.COMPLETED) throw new Error(task.error_message || tr('资产图片生成失败'))
        const updated = (await api.asset(assetId)).data
        this.loadEpoch.assertCurrent(epoch)
        this.assets = this.assets.map(item => item.id === updated.id ? updated : item)
        this.rebuildGraph()
        notice.success(tr('资产图片生成完成'))
      } catch (error) {
        if (isAbortError(error) || !this.loadEpoch.isCurrent(epoch)) return
        const message = error instanceof Error && error.message ? error.message : tr('资产图片生成失败')
        this.assetGenerationErrors[key] = message
        notice.error(message)
      } finally {
        this.finishPendingWork(controller)
        if (this.loadEpoch.isCurrent(epoch)) {
          delete this.assetGenerations[key]
          this.persistLayout()
        }
      }
    },
    async addShot(position?: Point) {
      const epoch = this.loadEpoch.snapshot()
      const created = (await api.createScene({
        chapter_id: this.chapterId,
        sequence: Math.max(0, ...this.scenes.map(item => item.sequence)) + 1,
        description: tr('新镜头'), prompt: '',
        ...newVideoSettings(this.videoModelOptions, this.projectConfig),
      })).data
      if (!this.loadEpoch.isCurrent(epoch)) return null
      this.scenes.push(created); this.videos[created.id] = []; this.rebuildGraph()
      const item = this.nodeByKey(`shot-${created.id}`) || null
      if (item && position) item.position = position
      const previousSelection = [...this.selectedNodeKeys]
      const previousEdgeSelection = [...this.selectedEdgeKeys]
      if (item) this.selectNode(item.key)
      this.recordHistory({
        sceneArchiveIds: [created.id], removedKeys: [`shot-${created.id}`], hiddenKeys: [],
        layout: this.capture(),
        selectionBeforeCreation: { selectedNodeKeys: previousSelection, selectedEdgeKeys: previousEdgeSelection },
      })
      this.persistLayout()
      notice.success(tr('已添加镜头'))
      return item
    },
    async generateScenes() {
      const controller = this.beginPendingWork()
      try {
        const task = (await api.generateScenes(this.chapterId)).data
        const current = terminal.has(task.status)
          ? task
          : await pollUntilTerminal(
              async () => (await api.task(task.id)).data,
              { signal: controller.signal, intervalMs: 2500, terminalStatuses: terminal },
            )
        if (current.status !== TaskStatusEnum.COMPLETED) throw new Error(current.error_message || tr('分镜生成失败'))
        if (controller.signal.aborted) return
        await this.load(this.novelId, this.chapterId)
        notice.success(tr('分镜生成完成'))
      } catch (error) {
        if (!isAbortError(error)) throw error
      } finally {
        this.finishPendingWork(controller)
      }
    },
    async generateVideo(sceneId: number, modelConfigId: number, options: { generation_mode?: 'reference' | 'keyframes'; first_frame_url?: string; last_frame_url?: string; resolution?: string; aspect_ratio?: string; duration?: number; output_format?: string; generate_audio?: boolean; return_last_frame?: boolean } = {}) {
      const controller = this.beginPendingWork()
      let submittedVideoId: number | null = null
      if (!this.busySceneIds.includes(sceneId)) this.busySceneIds.push(sceneId)
      try {
        const sourceScene = this.scenes.find(item => item.id === sceneId)
        const savedReferences = readVideoReferenceMedia(sourceScene?.metadata?.video_reference_media)
          .filter(item => !item.library_resource_id)
        const connectedMedia = this.connectedShotReferenceMedia(sceneId)
          .filter(item => !item.library_resource_id)
        const sheet = sourceScene && sourceScene.metadata?.storyboard_sheet_excluded !== true ? sheetReference(sourceScene) : undefined
        const referenceText = [sourceScene?.metadata?.video_prompt_model ? sourceScene.metadata.generic_video_prompt : '', sourceScene?.prompt].filter(Boolean).join('\n')
        const mergedMedia = deduplicateReferenceMedia([
          ...(sheet ? includeSheet(savedReferences, sheet) : savedReferences),
          ...connectedMedia,
        ])
        const references = options.generation_mode === 'keyframes' ? [] : deduplicateReferenceMedia([
          ...referencedVideoMedia(referenceText, mergedMedia),
          ...this.libraryVideoReferences(sceneId),
        ])
        let video = (await api.generateVideo(sceneId, modelConfigId, { ...options, ...(references.length ? { reference_media: references } : {}) })).data
        submittedVideoId = video.id
        if (controller.signal.aborted) return
        this.videos[sceneId] = [video, ...(this.videos[sceneId] || []).filter(item => item.id !== video.id)]
        const scene = this.scenes.find(item => item.id === sceneId)
        if (scene) {
          const adopted = sceneWithActiveVideo(scene, video.id)
          this.scenes = this.scenes.map(item => item.id === sceneId ? adopted : item)
          try {
            const updated = (await api.updateScene(sceneId, { metadata: adopted.metadata })).data
            this.scenes = this.scenes.map(item => item.id === sceneId ? updated : item)
          } catch {
            notice.error(tr('视频已提交，但采用状态保存失败；刷新后可重新选择该版本'))
          }
        }
        this.rebuildGraph()
        if (!terminal.has(video.status)) {
          this.pollingVideoIds.push(video.id)
          video = await pollUntilTerminal(async signal => {
            const current = (await api.queryVideo(video.id, signal)).data
            if (!controller.signal.aborted) {
              this.videos[sceneId] = this.videos[sceneId].map(item => item.id === current.id ? current : item)
              this.rebuildGraph()
            }
            return current
          }, { signal: controller.signal, intervalMs: 3000, terminalStatuses: terminal,
            retryOnError: retryableStatusError, requestTimeoutMs: 45_000 })
        }
        video.status === TaskStatusEnum.COMPLETED ? notice.success(tr('视频生成完成')) : notice.error(String(video.metadata?.error || tr('视频生成失败')))
      } catch (error) {
        if (!isAbortError(error)) throw error
      } finally {
        this.finishPendingWork(controller)
        if (submittedVideoId !== null) this.pollingVideoIds = this.pollingVideoIds.filter(id => id !== submittedVideoId)
        this.busySceneIds = this.busySceneIds.filter(id => id !== sceneId)
        this.rebuildGraph()
      }
    },
    async resumeVideoPolling(sceneId: number, videoId: number) {
      if (this.pollingVideoIds.includes(videoId)) return
      const initial = this.videos[sceneId]?.find(video => video.id === videoId)
      if (!initial || isTerminalVideo(initial)) return
      const chapterId = this.chapterId
      const controller = this.beginPendingWork()
      this.pollingVideoIds.push(videoId)
      if (!this.busySceneIds.includes(sceneId)) this.busySceneIds.push(sceneId)
      try {
        const video = await pollUntilTerminal(async signal => {
          const current = (await api.queryVideo(videoId, signal)).data
          if (this.chapterId !== chapterId) controller.abort()
          if (!controller.signal.aborted) {
            this.videos[sceneId] = (this.videos[sceneId] || []).map(item => item.id === current.id ? current : item)
            this.rebuildGraph()
          }
          return current
        }, { signal: controller.signal, intervalMs: 3000, terminalStatuses: terminal,
          retryOnError: retryableStatusError, requestTimeoutMs: 45_000 })
        if (!controller.signal.aborted) {
          video.status === TaskStatusEnum.COMPLETED
            ? notice.success(tr('视频生成完成'))
            : notice.error(String(video.metadata?.error || tr('视频生成失败')))
        }
      } catch (error) {
        if (!isAbortError(error)) notice.error(error instanceof Error ? error.message : tr('视频状态刷新失败'))
      } finally {
        this.finishPendingWork(controller)
        this.pollingVideoIds = this.pollingVideoIds.filter(id => id !== videoId)
        if (!sceneHasRunningVideo(this.videos[sceneId] || [])) {
          this.busySceneIds = this.busySceneIds.filter(id => id !== sceneId)
        }
        this.rebuildGraph()
      }
    },
    async refreshVideo(videoId: number) {
      const updated = (await api.queryVideo(videoId)).data
      this.videos[updated.scene_id] = (this.videos[updated.scene_id] || []).map(item => item.id === updated.id ? updated : item); this.rebuildGraph()
    },
    async deleteVideoResult(video: Video) {
      const epoch = this.loadEpoch.snapshot()
      await api.deleteVideo(video.id)
      if (!this.loadEpoch.isCurrent(epoch)) return
      this.videos[video.scene_id] = (this.videos[video.scene_id] || []).filter(row => row.id !== video.id)
      this.rebuildGraph()
      const { data: scene } = await api.scene(video.scene_id)
      if (!this.loadEpoch.isCurrent(epoch)) return
      this.scenes = this.scenes.map(item => item.id === scene.id ? scene : item)
      this.rebuildGraph()
      this.persistLayout()
    },
    async refreshEnhancedVideo(videoId: number) {
      const chapterId = this.chapterId
      const epoch = this.loadEpoch.snapshot()
      const video = (await api.queryVideo(videoId)).data
      if (!this.scenes.some(scene => scene.id === video.scene_id)) return
      const scene = (await api.scene(video.scene_id)).data
      if (this.chapterId !== chapterId || !this.loadEpoch.isCurrent(epoch)) return
      this.videos[scene.id] = [video, ...(this.videos[scene.id] || []).filter(item => item.id !== video.id)]
      this.scenes = this.scenes.map(item => item.id === scene.id ? { ...item, metadata: scene.metadata } : item)
      for (const item of this.nodes) {
        if (item.kind === 'shot' && item.id === scene.id) {
          item.data.scene = { ...(item.data.scene as Scene), metadata: scene.metadata }
          item.data.videos = this.videos[scene.id]
        }
      }
    },
  },
})
