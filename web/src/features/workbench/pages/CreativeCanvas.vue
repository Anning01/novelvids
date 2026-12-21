<script setup lang="ts">
import { tr } from '@/i18n'
import { droppedMediaKind } from '../interaction/canvasMediaFiles'
import { isAbortError } from '../execution/workbenchAsync'

import type { Connection, Edge, Node, NodeChange, NodeDragEvent, NodeTypesObject, OnConnectStartParams } from '@vue-flow/core'
import type { CompatibleNodeCreation, WorkbenchConnectionOrigin, WorkbenchNodeCreationCandidate } from '../graph/nodeCreationRules'
import { Background } from '@vue-flow/background'
import { Controls } from '@vue-flow/controls'
import { SelectionMode, VueFlow } from '@vue-flow/core'
import { LockKeyhole, Maximize, Minus, Plus, UnlockKeyhole } from 'lucide-vue-next'
import { MiniMap } from '@vue-flow/minimap'
import { type ComputedRef, computed, markRaw, nextTick, onBeforeUnmount, onMounted, provide, ref, watch } from 'vue'
import { api } from '@/api'
import { notice } from '@/shared/notice'
import type { WorkbenchCapabilities } from '@/types'
import CatalogResourcePicker from '@/features/resource-library/CatalogResourcePicker.vue'
import type { CatalogResource } from '@/features/resource-library/catalog'
import CanvasToolSwitcher from '../components/CanvasToolSwitcher.vue'
import VideoNodeMenu from '../components/VideoNodeMenu.vue'
import ConnectionNodePicker from '../components/ConnectionNodePicker.vue'
import WorkbenchRunStatus from '../components/WorkbenchRunStatus.vue'
import WorkbenchAddMenu from '../components/WorkbenchAddMenu.vue'
import WorkbenchToolbar from '../components/WorkbenchToolbar.vue'
import { detailOnlyReferences } from '../edges/referenceOverview'
import AssetReferenceEdge from '../edges/AssetReferenceEdge.vue'
import OutputBindingEdge from '../edges/OutputBindingEdge.vue'
import ShotSequenceEdge from '../edges/ShotSequenceEdge.vue'
import { buildWorkbenchGroupedAutoLayout, protectedLayoutKeys } from '../layout/workbenchAutoLayout'
import {
  absorbNodesIntoWorkflowGroups,
  buildWorkflowGroupLayout,
  hasWorkflowLayoutChanges,
  isWorkflowGroupSection,
} from '../layout/workflowGroupLayout'
import { selectionAutoPanDelta, selectionRectAfterAutoPan } from '../interaction/selectionAutoPan'
import { workbenchSectionActionsKey } from '../interaction/sectionActions'
import { applyNodeSelectionChanges, isAdditiveSelectionEvent, isInteractiveSelectionTarget, sameSelection, selectionAfterNodeClick, selectionGestureMoved } from '../interaction/workbenchSelection'
import { selectedRunState } from '../execution/workbenchCapabilities'
import { normalizeShotConfig, SHOT_ASPECT_RATIOS, SHOT_RESOLUTIONS, shotGenerationOptions, type ShotAspectRatio, type ShotResolution } from '../config/shotConfig'
import { nodeCapabilities } from '../config/nodeCapabilities'
import { nodeExposesHandle, workbenchNodeHandles } from '../graph/handleCapabilities'
import { compatibleNodeCreations } from '../graph/nodeCreationRules'
import { projectVideoResultEdge, videoResultOwners } from '../graph/videoProductionNodes'
import { createWorkbenchPromptActionRegistry, workbenchPromptActionRegistryKey } from '../prompt/promptActionRegistry'
import { promptEditorForNode, workbenchPromptEditorKey } from '../prompt/promptEditor'
import { createWorkbenchNodeRunRegistry, workbenchNodeRunRegistryKey } from '../run/nodeRunRegistry'
import type { KeyboardHandleActivation } from '../keyboard/keyboardConnection'
import { workbenchKeyboardConnectorKey } from '../keyboard/keyboardConnection'
import { isWorkbenchFlowReady, WORKBENCH_FLOW_ID, useWorkbenchFlow, workbenchInteractionState } from '../runtime/workbenchFlowRuntime'
import AssetNode from '../nodes/AssetNode.vue'
import RemakeSourceNode from '../nodes/RemakeSourceNode.vue'
import RemakeAnalysisNode from '../nodes/RemakeAnalysisNode.vue'
import ChapterNode from '../nodes/ChapterNode.vue'
import ShotNode from '../nodes/ShotNode.vue'
import VideoResultNode from '../nodes/VideoResultNode.vue'
import VideoEnhancementNode from '../nodes/VideoEnhancementNode.vue'
import AudioReferenceNode from '../nodes/AudioReferenceNode.vue'
import DigitalHumanNode from '../nodes/DigitalHumanNode.vue'
import ImageMediaNode from '../nodes/ImageMediaNode.vue'
import VideoMediaNode from '../nodes/VideoMediaNode.vue'
import AudioMediaNode from '../nodes/AudioMediaNode.vue'
import WatermarkNode from '../nodes/WatermarkNode.vue'
import VideoComposerNode from '../nodes/VideoComposerNode.vue'
import NoteNode from '../nodes/NoteNode.vue'
import SectionNode from '../nodes/SectionNode.vue'
import type { NodeSize, Point, WorkbenchEdge, WorkbenchNode, WorkbenchNodeKind, WorkbenchPromptEditor } from '../types/workbenchTypes'
import { commonMarkerColor, DEFAULT_SECTION_COLOR } from '../graph/nodeAppearance'
import { useWorkbenchStore } from '../store/workbenchStore'
import { initialCardViewport, screenPointForCenteredNode } from '../viewport/workbenchCoordinates'
import { focusToViewport, loadWorkbenchViewport, saveWorkbenchViewport, viewportToFocus, WORKBENCH_MAX_ZOOM, WORKBENCH_MIN_ZOOM, zoomViewportByWheel } from '../viewport/workbenchViewportPersistence'
import '../styles/workbenchCanvas.css'
import '../styles/workbenchNodeSizes.css'

const props = withDefaults(defineProps<{ novelId: number; chapterId: number; assistant?: boolean; bootstrap?: ReturnType<typeof api.workbenchBootstrap>; aspectRatio?: string; resolution?: string }>(), {
  aspectRatio: '9:16',
  resolution: '720p',
})
const store = useWorkbenchStore()
const libraryOpen = ref(false)
async function addLibraryVideos(items: CatalogResource[]) {
  try { for (const item of items) await store.addCatalogResource(item, visibleNodePosition({ width: 360, height: 340 })) } catch (reason) { notice.error(reason instanceof Error ? reason.message : tr('资源引用失败')); return }
  libraryOpen.value = false
}
const canvasTool = ref<'select' | 'pan'>('select')
const spacePanActive = ref(false)
const generating = ref(false)
const capabilities = ref<WorkbenchCapabilities>({
  upload_media: false,
  generate_asset: false,
  generate_video: false,
  apply_watermark: false,
  compose_video: false,
  prompt_editors: [],
  refresh_policy: {
    poll_interval_ms: 1500,
    poll_max_interval_ms: 12000,
  },
})
const sectionDropTargetKey = ref<string | null>(null)
const promptEditorNodeKey = ref<string | null>(null)
const keyboardStatus = ref(tr('尚未选择连线起点'))
const promptActionRegistry = createWorkbenchPromptActionRegistry()
provide(workbenchPromptActionRegistryKey, promptActionRegistry)
const nodeRunRegistry = createWorkbenchNodeRunRegistry()
provide(workbenchNodeRunRegistryKey, nodeRunRegistry)
const promptEditors = computed<WorkbenchPromptEditor[]>(() => (capabilities.value.prompt_editors ?? []).map(editor => ({
  editorKey: editor.editor_key,
  nodeKind: editor.node_kind,
  fieldKey: editor.field_key,
  label: editor.label,
  placeholder: editor.placeholder,
  hint: editor.hint,
  allowedAssetTypes: editor.allowed_asset_types,
  excludedAssetTypes: editor.excluded_asset_types,
  referenceLimits: { ...editor.reference_limits },
  allowPromptInjection: editor.allow_prompt_injection,
})))
const restoredViewportChapterId = ref<number | null>(null)
const videoMenu = ref<InstanceType<typeof VideoNodeMenu>>()
function openVideoMenu(event: MouseEvent) {
  const target = event.target
  if (!(target instanceof Element) || target.closest('textarea, input, [contenteditable="true"]')) return
  const key = target.closest<HTMLElement>('.vue-flow__node')?.dataset.id
  const node = key && store.nodeByKey(key)
  if (!node || !['shot', 'video_result', 'video_media', 'video_enhancement', 'video_composer', 'source_video'].includes(node.kind)) return
  event.preventDefault()
  event.stopPropagation()
  void videoMenu.value?.open(event, node.key)
}
async function locateMenuNode(key: string) {
  store.selectNode(key)
  await fitView({ nodes: [key], maxZoom: 1, padding: 0.25 })
  moveEnd()
}
const paneMenu = ref<InstanceType<typeof WorkbenchAddMenu>>()
let menuPosition: Point = { x: 0, y: 0 }

function openPaneMenu(event: MouseEvent) {
  if (!(event.target instanceof Element) || !event.target.matches('.vue-flow__pane')) return
  event.preventDefault()
  const menu = paneMenu.value
  if (!menu) return
  connectionPicker.value = null
  menuPosition = screenToFlowCoordinate({ x: event.clientX, y: event.clientY })
  menu.openAt(event)
}

async function addFromPane(action: 'addAsset' | 'addShot' | 'addNote' | 'addWatermark' | 'addComposer') {
  paneMenu.value?.close()
  const create = { addAsset, addShot, addNote, addWatermark, addComposer: addVideoComposer }[action]
  try {
    await create(menuPosition)
  } catch (error) {
    notice.error(error instanceof Error ? error.message : tr('操作失败'))
  }
}

function scrollCanvas(event: WheelEvent) {
  if (!event.deltaY || !(event.target instanceof Element) || !event.target.closest('.vue-flow__viewport')) return
  if (event.ctrlKey || event.metaKey) {
    event.preventDefault()
    event.stopPropagation()
    const bounds = vueFlowRef.value?.getBoundingClientRect()
    const point = bounds
      ? { x: event.clientX - bounds.left, y: event.clientY - bounds.top }
      : { x: 0, y: 0 }
    const current = getViewport()
    const next = zoomViewportByWheel(current, point, event.deltaY, event.deltaMode)
    if (next !== current) {
      void setViewport(next)
      moveEnd()
    }
    return
  }
  if (event.target.closest('.nowheel, textarea, [contenteditable="true"]')) return
  // Let the browser scroll any enclosing editor or page. A full-screen canvas has no such scrollbar.
  for (let el: HTMLElement | null = event.target.closest('*'); el; el = el.parentElement) {
    if (el.scrollHeight > el.clientHeight && (el === document.scrollingElement || /auto|scroll/.test(getComputedStyle(el).overflowY))) return
  }
  event.preventDefault()
  const unit = event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? canvasSize().height : 1
  if (panBy({ x: 0, y: -event.deltaY * unit })) moveEnd()
}
const { findNode, fitView, getNodes, getViewport, panBy, updateNode, screenToFlowCoordinate, setViewport, userSelectionRect, viewport, vueFlowRef } = useWorkbenchFlow()
const nodeTypes: NodeTypesObject = { chapter: markRaw(ChapterNode), source_video: markRaw(RemakeSourceNode), ai_decomposition: markRaw(RemakeAnalysisNode), asset: markRaw(AssetNode), audio_reference: markRaw(AudioReferenceNode), digital_human: markRaw(DigitalHumanNode), image_media: markRaw(ImageMediaNode), video_media: markRaw(VideoMediaNode), audio_media: markRaw(AudioMediaNode), shot: markRaw(ShotNode), video_result: markRaw(VideoResultNode), video_enhancement: markRaw(VideoEnhancementNode), watermark: markRaw(WatermarkNode), video_composer: markRaw(VideoComposerNode), section: markRaw(SectionNode), note: markRaw(NoteNode) }
const edgeTypes = { asset_reference: markRaw(AssetReferenceEdge), shot_sequence: markRaw(ShotSequenceEdge), output_binding: markRaw(OutputBindingEdge) }
const nodeCreationCandidates: WorkbenchNodeCreationCandidate[] = [
  { id: 'asset', get label() { return tr('资产') }, get description() { return tr('创建可编辑的昵称、Prompt 与图片资产') }, kind: 'asset', data: {} },
  { id: 'shot', get label() { return tr('视频') }, get description() { return tr('创建一个可编辑的视频生产节点') }, kind: 'shot', data: {} },
  { id: 'video_enhancement', get label() { return tr('高清视频') }, get description() { return tr('选择更高清晰度，直接生成新的视频') }, kind: 'video_enhancement', data: {} },
  { id: 'watermark', get label() { return tr('创建水印') }, get description() { return tr('创建水印配置节点') }, kind: 'watermark', data: {} },
  { id: 'operation:video_composer', get label() { return tr('视频合成器') }, get description() { return tr('创建成片合成节点') }, kind: 'video_composer', data: {} },
]
const connectionPicker = ref<{
  x: number
  y: number
  position: Point
  origin: WorkbenchConnectionOrigin
  batchSources?: string[]
  options: CompatibleNodeCreation[]
  accentClass: string
} | null>(null)
const projectDefaults = computed(() => ({
  aspectRatio: SHOT_ASPECT_RATIOS.includes((store.projectConfig.aspect_ratio || props.aspectRatio) as ShotAspectRatio) ? (store.projectConfig.aspect_ratio || props.aspectRatio) as ShotAspectRatio : '9:16',
  resolution: SHOT_RESOLUTIONS.includes((store.projectConfig.resolution || props.resolution) as ShotResolution) ? (store.projectConfig.resolution || props.resolution) as ShotResolution : '720p',
}))
const ownedVideoResults = computed(() => videoResultOwners(store.nodes, store.edges))
const visibleStoreNodes = computed(() => store.nodes.filter(item => (
  (item.data.ui as Record<string, unknown> | undefined)?.hidden !== true
  && !ownedVideoResults.value.has(item.key)
)))
const visibleNodeKeys = computed(() => new Set(visibleStoreNodes.value.map(item => item.key)))
const visibleStoreEdges = computed(() => store.edges
  .map(item => projectVideoResultEdge(item, ownedVideoResults.value))
  .filter(item => item.source !== item.target
    && visibleNodeKeys.value.has(item.source)
    && visibleNodeKeys.value.has(item.target)))
// Vue Flow owns the live drag. A graph refresh can still request the current coordinates.
const dragPositions = new Map<string, Point>()
const nodeDataCache = new WeakMap<WorkbenchNode, ComputedRef<WorkbenchNode['data']>>()
function projectedNodeData(item: WorkbenchNode) {
  let cached = nodeDataCache.get(item)
  if (!cached) {
    cached = computed(() => {
      const editor = promptEditorForNode(item, promptEditors.value)
      return {
        ...item.data,
        kind: item.kind,
        title: item.title,
        status: item.status,
        prompt_editor: editor,
        prompt_editor_open: Boolean(editor && promptEditorNodeKey.value === item.key),
        ...(item.kind === 'asset' ? { generate_capability: capabilities.value.generate_asset } : {}),
        ...(item.kind === 'shot' ? { generate_capability: capabilities.value.generate_video, project_defaults: projectDefaults.value } : {}),
        ...(item.kind === 'watermark' ? { apply_capability: capabilities.value.apply_watermark, capability_key: 'apply_watermark' } : {}),
        ...(item.kind === 'video_composer' ? { compose_capability: capabilities.value.compose_video, capability_key: 'compose_video' } : {}),
        ...(item.kind === 'section' ? { drop_candidate: sectionDropTargetKey.value === item.key } : {}),
      }
    })
    nodeDataCache.set(item, cached)
  }
  return cached.value
}
const flowNodes = computed<Node[]>(() => visibleStoreNodes.value.map(item => {
  const { position } = item
  return {
    id: item.key, type: item.kind, class: neighborClass, position: dragPositions.get(item.key) ?? position, zIndex: item.zIndex, selected: store.selectedNodeKeys.includes(item.key),
    ...(item.size && !['shot', 'chapter', 'image_media', 'video_media'].includes(item.kind) ? { dimensions: { ...item.size }, style: { width: `${item.size.width}px`, height: `${item.size.height}px`, ...(item.kind === 'section' ? { '--section-layer': item.zIndex } : {}) } } : {}),
    data: projectedNodeData(item),
  }
}))
const hoveredWireNode = ref('')
const focusedWireNode = ref('')
function trackWireFocus(target: EventTarget | null) {
  if (target instanceof Element && target.matches(':focus-visible')) hoveredWireNode.value = ''
  focusedWireNode.value = target instanceof Element ? target.closest<HTMLElement>('.vue-flow__node')?.dataset.id ?? '' : ''
}
const detailWires = computed(() => detailOnlyReferences(visibleStoreNodes.value, visibleStoreEdges.value))
const highlightedWireNodes = computed(() => {
  const inspecting = hoveredWireNode.value || focusedWireNode.value
  const keys = new Set(inspecting && !store.selectedNodeKeys.includes(inspecting) ? [inspecting] : store.selectedNodeKeys)
  for (const key of [...keys]) {
    const node = store.nodeByKey(key)
    if (node?.kind === 'section') for (const member of sectionMemberKeys(node)) keys.add(member)
  }
  return visibleStoreEdges.value.some(edge => keys.has(edge.source) || keys.has(edge.target)) ? keys : null
})
const wireNeighbors = computed(() => {
  const neighbors = new Set<string>()
  const focus = highlightedWireNodes.value
  if (focus) for (const edge of visibleStoreEdges.value) {
    if (focus.has(edge.source)) neighbors.add(edge.target)
    if (focus.has(edge.target)) neighbors.add(edge.source)
  }
  return neighbors
})
function neighborClass(node: { id: string }) {
  if (highlightedWireNodes.value?.has(node.id)) return 'is-wire-origin'
  return wireNeighbors.value.has(node.id) ? 'is-wire-neighbor' : ''
}
function wireClass(edge: { id: string; source: string; target: string; selected?: boolean }) {
  const focus = highlightedWireNodes.value
  if (edge.selected || focus?.has(edge.source) || focus?.has(edge.target)) return 'is-related-wire'
  if (detailWires.value.has(edge.id)) return 'is-detail-wire'
  return focus ? 'is-muted-wire' : ''
}
const flowEdges = computed<Edge[]>(() => visibleStoreEdges.value.map(item => {
  const handles = canonicalEdgeHandles(item)
  return {
    id: item.key, source: item.source, target: item.target, type: item.type,
    selected: store.selectedEdgeKeys.includes(item.key), class: wireClass,
    sourceHandle: handles.sourceHandle, targetHandle: handles.targetHandle,
  }
}))
const panModeActive = computed(() => canvasTool.value === 'pan' || spacePanActive.value)
const interactionState = computed(() => workbenchInteractionState(false, panModeActive.value))
const hasDeletableSelection = computed(() => store.selectedNodeKeys.some(key => nodeCapabilities(store.nodeByKey(key)?.kind).deletable))
const canCopy = computed(() => store.selectedNodeKeys.length === 1 && nodeCapabilities(store.nodeByKey(store.selectedNodeKeys[0])?.kind).copyable)
const selectedSectionMembers = computed(() => store.selectedNodeKeys.map(key => store.nodeByKey(key)).filter((item): item is WorkbenchNode => Boolean(item && item.kind !== 'section')))
const canCreateSection = computed(() => selectedSectionMembers.value.length >= 2)
const selectedNodes = computed(() => store.selectedNodeKeys.flatMap(key => {
  const node = store.nodeByKey(key)
  return node ? [node] : []
}))
const runState = computed(() => selectedRunState(selectedNodes.value, capabilities.value, nodeRunRegistry.commands))

function canonicalEdgeHandles(edge: WorkbenchEdge) {
  const source = store.nodeByKey(edge.source)
  const target = store.nodeByKey(edge.target)
  const sourceHandleIsValid = workbenchNodeHandles(source?.kind ?? 'unsupported', source?.data).source
    .some(handle => handle.id === edge.sourceHandle)
  const targetHandleIsValid = workbenchNodeHandles(target?.kind ?? 'unsupported', target?.data).target
    .some(handle => handle.id === edge.targetHandle)
  if (sourceHandleIsValid && targetHandleIsValid) {
    return { sourceHandle: edge.sourceHandle || undefined, targetHandle: edge.targetHandle || undefined }
  }
  if (edge.type === 'asset_reference') return { sourceHandle: 'asset-output', targetHandle: 'asset-input' }
  if (edge.type === 'shot_sequence') return { sourceHandle: 'sequence-output', targetHandle: 'sequence-input' }
  if (edge.type === 'output_binding') {
    if (source?.kind === 'watermark') return { sourceHandle: 'watermark-output', targetHandle: 'watermark-input' }
    if (target?.kind === 'watermark') return { sourceHandle: 'output-output', targetHandle: 'watermark-video-input' }
    if (target?.kind === 'video_result') return { sourceHandle: 'output-output', targetHandle: 'output-input' }
    if (target?.kind === 'video_composer') {
      if (source?.kind === 'shot') return { sourceHandle: 'sequence-output', targetHandle: 'shot-input' }
      return { sourceHandle: 'output-output', targetHandle: 'video-input' }
    }
  }
  return {
    sourceHandle: edge.sourceHandle || undefined,
    targetHandle: edge.targetHandle || undefined,
  }
}

provide(workbenchPromptEditorKey, {
  close(nodeKey) {
    if (promptEditorNodeKey.value === nodeKey) promptEditorNodeKey.value = null
  },
  async focusReference(nodeKey) {
    if (!getNodes.value.some(node => node.id === nodeKey)) return
    store.selectNode(nodeKey)
    await fitView({
      nodes: [nodeKey],
      padding: 0.4,
      minZoom: 0.5,
      maxZoom: 1.25,
      duration: 260,
    })
  },
  removeReference(edgeKey) {
    void store.removeReferenceEdge(edgeKey)
  },
})

const SECTION_PADDING = 64
let sectionDrag: { sectionKey: string; startPosition: Point; memberPositions: Record<string, Point> } | null = null
let selectionIntent: {
  kind: 'node'
  key: string
  before: string[]
  additive: boolean
} | { kind: 'pane'; x: number; y: number } | null = null
let suppressNativeSelectionChanges = false
let selectionAutoPanFrame = 0
let selectionAutoPanPointer: { clientX: number; clientY: number } | null = null
let selectionAutoPanPane: HTMLElement | null = null
let selectionAutoPanMoved = false
let keyboardSource: KeyboardHandleActivation | null = null
let pointerConnectionOrigin: WorkbenchConnectionOrigin | null = null
let pointerConnectionSelection: string[] = []
let pointerConnectionCompleted = false

function activateKeyboardHandle(handle: KeyboardHandleActivation) {
  if (handle.type === 'source') {
    if (!nodeExposesHandle(store.nodeByKey(handle.nodeId), handle.handleId, 'source')) {
      keyboardSource = null
      keyboardStatus.value = tr('输出端口不可用，请重新选择')
      return
    }
    keyboardSource = handle
    keyboardStatus.value = tr('已选择 {p0} 的输出端口，请选择兼容的输入端口', { p0: handle.nodeId })
    return
  }
  if (!keyboardSource) {
    keyboardStatus.value = tr('请先选择一个输出端口')
    return
  }
  const source = keyboardSource
  keyboardSource = null
  if (!nodeExposesHandle(store.nodeByKey(source.nodeId), source.handleId, 'source')) {
    keyboardStatus.value = tr('已选择的输出端口已失效，请重新选择')
    return
  }
  if (!nodeExposesHandle(store.nodeByKey(handle.nodeId), handle.handleId, 'target')) {
    keyboardStatus.value = tr('目标输入端口不可用，请重新选择')
    return
  }
  const connected = store.connectMediaNode(source.nodeId, handle.nodeId, {
    sourceHandle: source.handleId,
    targetHandle: handle.handleId,
  })
  keyboardStatus.value = connected ? tr('连线已创建') : tr('连线创建失败')
}

function cancelKeyboardConnection() {
  keyboardSource = null
  keyboardStatus.value = tr('已取消键盘连线')
}

provide(workbenchKeyboardConnectorKey, {
  activateHandle: activateKeyboardHandle,
  cancel: cancelKeyboardConnection,
})

function canvasNodeSize(item: WorkbenchNode) {
  const rendered = findNode(item.key)?.dimensions
  if (rendered && rendered.width > 0 && rendered.height > 0) return { width: rendered.width, height: rendered.height }
  if (item.kind === 'shot') return { width: 384, height: 684 }
  if (item.size) return item.size
  if (item.kind === 'video_result') return { width: 360, height: 300 }
  if (item.kind === 'video_enhancement') return { width: 560, height: 480 }
  if (item.kind === 'watermark') return { width: 360, height: 300 }
  if (item.kind === 'video_composer') return { width: 390, height: 420 }
  if (item.kind === 'chapter') return { width: 360, height: 240 }
  if (item.kind === 'note') return { width: 320, height: 220 }
  return { width: 360, height: 280 }
}
function nodeGroupGeometry(items: WorkbenchNode[], padding = SECTION_PADDING) {
  const left = Math.min(...items.map(item => item.position.x)); const top = Math.min(...items.map(item => item.position.y))
  const right = Math.max(...items.map(item => item.position.x + canvasNodeSize(item).width)); const bottom = Math.max(...items.map(item => item.position.y + canvasNodeSize(item).height))
  return { position: { x: left - padding, y: top - padding }, size: { width: right - left + padding * 2, height: bottom - top + padding * 2 } }
}
function sectionMemberKeys(section: WorkbenchNode) { return Array.isArray(section.data.node_keys) ? section.data.node_keys.filter((key): key is string => typeof key === 'string') : [] }
function sectionMemberNodes(section: WorkbenchNode) { return sectionMemberKeys(section).map(key => store.nodeByKey(key)).filter((item): item is WorkbenchNode => Boolean(item && item.kind !== 'section')) }
function nodeCenter(item: WorkbenchNode, position = item.position) { const size = canvasNodeSize(item); return { x: position.x + size.width / 2, y: position.y + size.height / 2 } }
const sectionsByArea = computed(() => store.nodes.filter(item => item.kind === 'section').sort((left, right) => {
  const leftSize = left.size || { width: 420, height: 260 }
  const rightSize = right.size || { width: 420, height: 260 }
  return leftSize.width * leftSize.height - rightSize.width * rightSize.height || right.zIndex - left.zIndex
}))
function sectionContainingPoint(point: Point, excludedKey?: string) {
  return sectionsByArea.value.find((item) => {
    if (item.key === excludedKey) return false
    const size = item.size || { width: 420, height: 260 }
    return point.x >= item.position.x && point.x <= item.position.x + size.width && point.y >= item.position.y && point.y <= item.position.y + size.height
  })
}
function reconcileMembership(nodeKeys: string[]) {
  const sections = store.nodes.filter(item => item.kind === 'section')
  const updates = new Map(sections.map(item => [item.key, new Set(sectionMemberKeys(item))]))
  nodeKeys.forEach((key) => {
    const item = store.nodeByKey(key); if (!item || item.kind === 'section') return
    const target = sectionContainingPoint(nodeCenter(item))
    updates.forEach((members, sectionKey) => sectionKey === target?.key ? members.add(key) : members.delete(key))
  })
  updates.forEach((members, key) => store.updateManualNodeData(key, { node_keys: [...members] }))
}
function absorbCoveredNodes(sectionKey: string) {
  const section = store.nodeByKey(sectionKey); if (!section || section.kind !== 'section') return
  const members = new Set(sectionMemberKeys(section))
  const assignedElsewhere = new Set(store.nodes.filter(item => item.kind === 'section' && item.key !== sectionKey).flatMap(sectionMemberKeys))
  store.nodes.forEach((item) => { if (item.kind !== 'section' && !assignedElsewhere.has(item.key) && sectionContainingPoint(nodeCenter(item))?.key === sectionKey) members.add(item.key) })
  store.updateManualNodeData(sectionKey, { node_keys: [...members] })
}
async function fitSectionToContent(sectionKey: string) {
  const section = store.nodeByKey(sectionKey); if (!section || section.kind !== 'section') return
  const members = sectionMemberNodes(section); if (!members.length) return
  store.checkpoint(); const geometry = nodeGroupGeometry(members); store.updateNodeLayout(sectionKey, geometry.position, geometry.size, section.zIndex); store.persistLayout()
}
provide(workbenchSectionActionsKey, { fitToContent: fitSectionToContent })

function nodeDragStart(event: NodeDragEvent) {
  dragPositions.clear()
  if (selectionIntent?.kind === 'node' && selectionIntent.key === event.node.id) {
    applyAuthoritativeSelection(selectionAfterNodeClick(
      selectionIntent.before,
      selectionIntent.key,
      selectionIntent.additive,
    ))
  }
  store.checkpoint(); const item = store.nodeByKey(event.node.id)
  if (item?.kind === 'section') sectionDrag = { sectionKey: item.key, startPosition: { ...item.position }, memberPositions: Object.fromEntries(sectionMemberNodes(item).map(member => [member.key, { ...member.position }])) }
  else sectionDrag = null
}
function trackDraggedPositions(event: NodeDragEvent, previewMembers: boolean) {
  for (const node of event.nodes?.length ? event.nodes : [event.node]) {
    dragPositions.set(node.id, node.position)
  }
  if (!sectionDrag || sectionDrag.sectionKey !== event.node.id) return
  const dx = event.node.position.x - sectionDrag.startPosition.x
  const dy = event.node.position.y - sectionDrag.startPosition.y
  for (const [key, start] of Object.entries(sectionDrag.memberPositions)) {
    const position = { x: start.x + dx, y: start.y + dy }
    dragPositions.set(key, position)
    if (previewMembers) updateNode(key, { position })
  }
}
function nodeDrag(event: NodeDragEvent) {
  trackDraggedPositions(event, true)
  if (sectionDrag) return
  const item = store.nodeByKey(event.node.id); sectionDropTargetKey.value = item && item.kind !== 'section' ? sectionContainingPoint(nodeCenter(item, event.node.position))?.key || null : null
}
function nodeDragStop(event: NodeDragEvent) {
  trackDraggedPositions(event, false)
  for (const [key, position] of dragPositions) store.updateNodeLayout(key, position)
  if (sectionDrag?.sectionKey === event.node.id) { absorbCoveredNodes(event.node.id); sectionDrag = null }
  else reconcileMembership([...dragPositions.keys()])
  dragPositions.clear()
  selectionIntent = null
  sectionDropTargetKey.value = null; store.persistLayout()
}
function handleNodesChange(changes: NodeChange[]) {
  if (selectionIntent || pointerConnectionOrigin || suppressNativeSelectionChanges || !changes.some(change => change.type === 'select' || change.type === 'remove')) return
  const next = applyNodeSelectionChanges(
    store.selectedNodeKeys,
    changes,
    store.nodesByKey,
  )
  if (!sameSelection(next, store.selectedNodeKeys)) {
    store.selectNodes(next)
    if (next.length !== 1 || !promptEditorNodeKey.value || !next.includes(promptEditorNodeKey.value))
      promptEditorNodeKey.value = null
  }
}
function rememberSelectionIntent(event: PointerEvent) {
  if (event.button !== 0 || !(event.target instanceof Element)) {
    selectionIntent = null
    return
  }
  if (event.target.closest('.vue-flow__handle')) {
    pointerConnectionSelection = [...store.selectedNodeKeys]
    selectionIntent = null
    return
  }
  if (isInteractiveSelectionTarget(event.target)) {
    selectionIntent = null
    return
  }
  const nodeElement = event.target.closest<HTMLElement>('.vue-flow__node[data-id]')
  if (nodeElement?.dataset.id) {
    selectionIntent = {
      kind: 'node',
      key: nodeElement.dataset.id,
      before: [...store.selectedNodeKeys],
      additive: isAdditiveSelectionEvent(event),
    }
    return
  }
  selectionIntent = event.target.closest('.vue-flow__pane') && !event.target.closest('.vue-flow__edge')
    ? { kind: 'pane', x: event.clientX, y: event.clientY }
    : null
}
function applySelectionIntent(event: MouseEvent) {
  const intent = selectionIntent
  selectionIntent = null
  if (!intent) return
  if (intent.kind === 'pane') {
    suppressNativeSelectionChanges = true
    store.clearSelection()
    promptEditorNodeKey.value = null
    void nextTick(() => { suppressNativeSelectionChanges = false })
    return
  }
  // Vue Flow also toggles modifier-clicks. Let the store apply the selection exactly once.
  if (intent.additive) event.stopPropagation()
  const nextSelection = selectionAfterNodeClick(intent.before, intent.key, intent.additive)
  applyAuthoritativeSelection(nextSelection)
  const selectedNode = nextSelection.length === 1 ? store.nodeByKey(nextSelection[0]) : null
  promptEditorNodeKey.value = selectedNode && canvasTool.value === 'select'
    && promptEditorForNode(selectedNode, promptEditors.value)
    ? selectedNode.key
    : null
}
function applyAuthoritativeSelection(keys: string[]) {
  suppressNativeSelectionChanges = true
  store.selectNodes(keys)
  void nextTick(() => { suppressNativeSelectionChanges = false })
}
function connectNodes(connection: Connection) {
  pointerConnectionCompleted = true
  const capturedSelection = pointerConnectionSelection.length > 1
    ? pointerConnectionSelection
    : store.selectedNodeKeys
  pointerConnectionSelection = []
  if (connection.source && connection.target) {
    const supportsBatch = connection.targetHandle === 'asset-input'
      || connection.targetHandle === 'shot-input'
      || connection.targetHandle === 'video-input'
      || (!connection.targetHandle && connection.sourceHandle === 'asset-output')
    if (supportsBatch && capturedSelection.length > 1 && capturedSelection.includes(connection.source)) {
      const batchSources = capturedSelection.filter(key => key !== connection.target)
      store.connectMediaNodes(batchSources, connection.target, {
        sourceHandle: connection.sourceHandle,
        targetHandle: connection.targetHandle,
      })
      return
    }
    store.connectMediaNode(connection.source, connection.target, {
      sourceHandle: connection.sourceHandle,
      targetHandle: connection.targetHandle,
    })
  }
}
function handleConnectStart(params: OnConnectStartParams) {
  connectionPicker.value = null
  pointerConnectionCompleted = false
  if (!pointerConnectionSelection.length) {
    pointerConnectionSelection = [...store.selectedNodeKeys]
  }
  pointerConnectionOrigin = params.nodeId && params.handleId && (params.handleType === 'source' || params.handleType === 'target')
    ? { nodeId: params.nodeId, handleId: params.handleId, handleType: params.handleType }
    : null
}
function connectionEndPoint(event: MouseEvent | TouchEvent) {
  if ('changedTouches' in event) {
    const touch = event.changedTouches[0]
    return touch ? { x: touch.clientX, y: touch.clientY } : null
  }
  return { x: event.clientX, y: event.clientY }
}
function handleConnectEnd(event?: MouseEvent | TouchEvent) {
  const origin = pointerConnectionOrigin
  const capturedSelection = pointerConnectionSelection
  pointerConnectionOrigin = null
  pointerConnectionSelection = []
  if (!origin || pointerConnectionCompleted || !event) return
  const eventTarget = event.target
  if (eventTarget instanceof Element && eventTarget.closest('.vue-flow__handle, .vue-flow__node')) return
  const point = connectionEndPoint(event)
  const originNode = store.nodeByKey(origin.nodeId)
  if (!point || !originNode) return
  const options = compatibleNodeCreations(origin, originNode, nodeCreationCandidates)
  if (!options.length) return
  const originHandle = workbenchNodeHandles(originNode.kind, originNode.data)[origin.handleType]
    .find(handle => handle.id === origin.handleId)
  const batchSources = origin.handleType === 'source'
    && (origin.handleId === 'asset-output' || origin.handleId === 'output-output' || origin.handleId === 'sequence-output')
    && capturedSelection.length > 1
    && capturedSelection.includes(origin.nodeId)
    ? [...capturedSelection]
    : undefined
  connectionPicker.value = {
    x: point.x,
    y: point.y,
    position: screenToFlowCoordinate(point),
    origin,
    batchSources,
    options,
    accentClass: originHandle?.className.replace('workbench-handle--', 'workbench-connection-picker--') ?? '',
  }
}
async function createCompatibleNode(option: CompatibleNodeCreation) {
  const picker = connectionPicker.value
  if (!picker) return
  connectionPicker.value = null
  const position = {
    x: Math.round(picker.position.x + (picker.origin.handleType === 'source' ? 18 : -570)),
    y: Math.round(picker.position.y - 100),
  }
  const created = option.candidate.id === 'asset'
    ? await store.addEmptyAsset(position)
    : option.candidate.id === 'shot'
      ? await store.addShot(position)
      : option.candidate.id === 'video_enhancement'
        ? store.addVideoEnhancement(position)
        : option.candidate.id === 'watermark'
          ? addWatermark(position)
          : option.candidate.id === 'operation:video_composer'
            ? addVideoComposer(position)
            : null
  if (!created) return
  if (picker.origin.handleType === 'source') {
    if (picker.batchSources && picker.batchSources.length > 1) {
      store.connectMediaNodes(picker.batchSources, created.key, {
        sourceHandle: picker.origin.handleId,
        targetHandle: option.candidateHandleId,
      })
    } else {
      store.connectMediaNode(picker.origin.nodeId, created.key, {
        sourceHandle: picker.origin.handleId,
        targetHandle: option.candidateHandleId,
      })
    }
  } else {
    store.connectMediaNode(created.key, picker.origin.nodeId, {
      sourceHandle: option.candidateHandleId,
      targetHandle: picker.origin.handleId,
    })
  }
}
function clearPane() {
  connectionPicker.value = null
  store.clearSelection()
}
function canvasSize() { const bounds = vueFlowRef.value?.getBoundingClientRect(); return { width: Math.max(1, bounds?.width || window.innerWidth), height: Math.max(1, bounds?.height || window.innerHeight) } }
function visibleNodePosition(size: NodeSize) {
  const bounds = vueFlowRef.value?.getBoundingClientRect()
  if (!bounds || !isWorkbenchFlowReady(bounds)) return { x: 80, y: 80 }
  return screenToFlowCoordinate(screenPointForCenteredNode(bounds, size, getViewport().zoom))
}
async function ensureNodeVisible(key: string) {
  await nextTick()
  if (!getNodes.value.some(node => node.id === key)) return
  store.viewport = getViewport()
  saveWorkbenchViewport(String(props.chapterId), store.viewport, canvasSize())
}
async function addShot(position = visibleNodePosition({ width: 384, height: 684 })) {
  const created = await store.addShot(position)
  if (created) await ensureNodeVisible(created.key)
}
function addNote(position = visibleNodePosition({ width: 320, height: 220 })) {
  const created = store.addNote(position)
  void ensureNodeVisible(created.key)
}
function addWatermark(position = visibleNodePosition({ width: 360, height: 300 })) {
  const created = store.addWatermark(position)
  void ensureNodeVisible(created.key)
  return created
}
function addVideoComposer(position = visibleNodePosition({ width: 390, height: 420 })) {
  const created = store.addVideoComposer(position)
  void ensureNodeVisible(created.key)
  return created
}
async function addAsset(position = visibleNodePosition({ width: 384, height: 216 })) {
  const created = await store.addEmptyAsset(position)
  if (created) await ensureNodeVisible(created.key)
}
async function uploadMedia(kind: Extract<WorkbenchNodeKind, 'image_media' | 'video_media' | 'audio_media'>, file: File, position?: Point) {
  const size = kind === 'audio_media' ? { width: 420, height: 170 } : kind === 'image_media' ? { width: 384, height: 216 } : { width: 360, height: 340 }
  try {
    const created = kind === 'image_media'
      ? await store.uploadImageAsset(file, position ?? visibleNodePosition(size))
      : await store.uploadMedia(kind, file, position ?? visibleNodePosition(size))
    if (created && !position) await ensureNodeVisible(created.key)
    return created
  } catch (error) {
    if (!isAbortError(error) && mounted) notice.error(tr('文件“{p0}”上传失败：{p1}', { p0: file.name, p1: error instanceof Error ? error.message : tr('媒体上传失败') }))
  }
}
const fileDragDepth = ref(0)
const uploadingFiles = ref(0)
const canDropFiles = computed(() => !store.loading && !loadError.value)
const DROP_NODE_GAP = 32

function dragFiles(event: DragEvent) {
  const transfer = event.dataTransfer
  if (!transfer?.types.includes('Files')) return
  event.preventDefault()
  transfer.dropEffect = canDropFiles.value ? 'copy' : 'none'
  if (canDropFiles.value && event.type === 'dragenter') fileDragDepth.value++
}

async function dropFiles(event: DragEvent) {
  fileDragDepth.value = 0
  const transfer = event.dataTransfer
  if (!transfer?.types.includes('Files')) return
  event.preventDefault()
  if (!canDropFiles.value) return
  const files = Array.from(transfer.files)
  const epoch = store.loadEpoch.snapshot()
  let position = screenToFlowCoordinate({ x: event.clientX, y: event.clientY })
  for (const file of files) {
    if (!mounted || !store.loadEpoch.isCurrent(epoch)) break
    const kind = droppedMediaKind(file)
    if (!kind) {
      notice.error(tr('“{p0}”不是支持的图片、视频或音频格式', { p0: file.name }))
      continue
    }
    uploadingFiles.value++
    try {
      const node = await uploadMedia(kind, file, position)
      if (node && mounted && store.loadEpoch.isCurrent(epoch)) {
        await nextTick()
        const element = vueFlowRef.value?.querySelector<HTMLElement>(`.vue-flow__node[data-id="${CSS.escape(node.key)}"]`)
        position = { x: position.x + (element?.offsetWidth || canvasNodeSize(node).width) + DROP_NODE_GAP, y: position.y }
      }
    } finally {
      uploadingFiles.value--
    }
  }
}
function moveEnd() {
  store.viewport = getViewport()
  saveWorkbenchViewport(String(props.chapterId), store.viewport, canvasSize())
}
function trackSelectionAutoPanPointer(event: PointerEvent) {
  selectionAutoPanPointer = { clientX: event.clientX, clientY: event.clientY }
  if (selectionIntent?.kind === 'pane' && selectionGestureMoved(
    { x: selectionIntent.x, y: selectionIntent.y },
    { x: event.clientX, y: event.clientY },
  )) selectionIntent = null
}
function refreshSelectionAtPointer() {
  if (!selectionAutoPanPane || !selectionAutoPanPointer) return
  selectionAutoPanPane.dispatchEvent(new PointerEvent('pointermove', {
    bubbles: true, buttons: 1, clientX: selectionAutoPanPointer.clientX, clientY: selectionAutoPanPointer.clientY, pointerType: 'mouse',
  }))
}
function runSelectionAutoPan() {
  const canvas = vueFlowRef.value
  const pointer = selectionAutoPanPointer
  if (!canvas || !pointer) return
  const bounds = canvas.getBoundingClientRect()
  const delta = selectionAutoPanDelta(
    { x: pointer.clientX - bounds.left, y: pointer.clientY - bounds.top },
    { width: bounds.width, height: bounds.height },
  )
  const previousViewport = getViewport()
  const panned = Boolean((delta.x || delta.y) && panBy(delta))
  if (panned) {
    const updatedViewport = getViewport()
    if (updatedViewport.x === previousViewport.x && updatedViewport.y === previousViewport.y) {
      viewport.value = { x: previousViewport.x + delta.x, y: previousViewport.y + delta.y, zoom: previousViewport.zoom }
    }
    if (userSelectionRect.value) {
      userSelectionRect.value = selectionRectAfterAutoPan(
        userSelectionRect.value,
        { x: pointer.clientX - bounds.left, y: pointer.clientY - bounds.top },
        delta,
      )
    }
    selectionAutoPanMoved = true
    refreshSelectionAtPointer()
  }
  selectionAutoPanFrame = window.requestAnimationFrame(runSelectionAutoPan)
}
function stopSelectionAutoPan() {
  window.cancelAnimationFrame(selectionAutoPanFrame)
  selectionAutoPanFrame = 0
  window.removeEventListener('pointermove', trackSelectionAutoPanPointer, true)
  window.removeEventListener('pointerup', stopSelectionAutoPan, true)
  window.removeEventListener('pointercancel', stopSelectionAutoPan, true)
  if (selectionAutoPanMoved) moveEnd()
  selectionAutoPanPointer = null
  selectionAutoPanPane = null
  selectionAutoPanMoved = false
}
function startSelectionAutoPan(event: MouseEvent) {
  stopSelectionAutoPan()
  selectionAutoPanPointer = { clientX: event.clientX, clientY: event.clientY }
  selectionAutoPanPane = event.target instanceof HTMLElement ? event.target : null
  window.addEventListener('pointermove', trackSelectionAutoPanPointer, true)
  window.addEventListener('pointerup', stopSelectionAutoPan, true)
  window.addEventListener('pointercancel', stopSelectionAutoPan, true)
  selectionAutoPanFrame = window.requestAnimationFrame(runSelectionAutoPan)
}
function measuredNodeSizes() {
  return Object.fromEntries(getNodes.value.flatMap((item) => {
    const { width, height } = item.dimensions
    return width > 0 && height > 0 ? [[item.id, { width, height } satisfies NodeSize]] : []
  }))
}
function arrangeMeasuredNodes(recordHistory = false) {
  const bounds = vueFlowRef.value?.getBoundingClientRect()
  if (!bounds || !isWorkbenchFlowReady(bounds)) return false
  const measuredSizes = measuredNodeSizes()
  const workflow = buildWorkflowGroupLayout(visibleStoreNodes.value, { sizes: measuredSizes })
  const stagedNodes = workflow.hasGroups
    ? [
        ...visibleStoreNodes.value
          .filter(node => !isWorkflowGroupSection(node))
          .map(node => (workflow.positions[node.key] ? { ...node, position: workflow.positions[node.key]! } : node)),
        ...workflow.sections,
      ]
    : visibleStoreNodes.value
  const fixedNodeKeys = protectedLayoutKeys(stagedNodes, new Set(Object.keys(workflow.positions)))
  const totalArea = Object.entries(measuredSizes).reduce((sum, [key, size]) => (
    fixedNodeKeys.has(key) ? sum : sum + size.width * size.height
  ), 0)
  const externalPositions = buildWorkbenchGroupedAutoLayout(stagedNodes, visibleStoreEdges.value, {
    sizes: measuredSizes,
    maxColumnHeight: Math.max(1100, bounds.height * 2.2, Math.sqrt(Math.max(0, totalArea) * bounds.height / bounds.width)),
    fixedNodeKeys,
  })
  const combinedPositions = { ...workflow.positions, ...externalPositions }
  const changed = workflow.hasGroups
    ? hasWorkflowLayoutChanges(store.nodes, workflow.sections, combinedPositions)
    : store.nodes.some((node) => {
        const next = combinedPositions[node.key]
        return Boolean(next && (Math.abs(node.position.x - next.x) > 0.01 || Math.abs(node.position.y - next.y) > 0.01))
      })
  if (!changed) return false
  if (recordHistory) store.checkpoint()
  if (workflow.hasGroups) {
    store.applyWorkflowGroupResult(workflow.sections, combinedPositions)
  } else {
    for (const node of store.nodes) {
      const next = combinedPositions[node.key]
      if (next) node.position = { ...next }
    }
  }
  return true
}
function absorbPendingWorkflowNodes() {
  if (!store.pendingGroupedKeys.length) return false
  const bounds = vueFlowRef.value?.getBoundingClientRect()
  if (!bounds || !isWorkbenchFlowReady(bounds)) return false
  const pending = new Set(store.pendingGroupedKeys)
  store.pendingGroupedKeys = []
  const absorbed = absorbNodesIntoWorkflowGroups(visibleStoreNodes.value, pending, {
    sizes: measuredNodeSizes(),
  })
  if (!absorbed || !hasWorkflowLayoutChanges(store.nodes, absorbed.sections, absorbed.positions)) return false
  store.applyWorkflowGroupResult(absorbed.sections, absorbed.positions)
  store.persistLayout()
  return true
}
async function autoArrange() {
  if (!arrangeMeasuredNodes(true)) {
    notice.info(tr('画布已整齐，无需移动节点'))
    return
  }
  await nextTick()
  store.viewport = getViewport()
  saveWorkbenchViewport(String(props.chapterId), store.viewport, canvasSize())
  store.persistLayout()
  notice.success(tr('画布布局已自动整理'))
}
async function syncHistoryViewport() {
  await nextTick()
  const current = getViewport()
  const saved = store.viewport
  if (current.x !== saved.x || current.y !== saved.y || current.zoom !== saved.zoom) {
    await setViewport(saved)
  }
  saveWorkbenchViewport(String(props.chapterId), saved, canvasSize())
}
async function undoCanvasAction() {
  if (await store.undo()) await syncHistoryViewport()
}
async function redoCanvasAction() {
  if (await store.redo()) await syncHistoryViewport()
}
function createSection() {
  if (!canCreateSection.value) return
  store.checkpoint()
  const memberKeys = selectedSectionMembers.value.map(item => item.key)
  const memberSet = new Set(memberKeys)
  store.nodes.filter(node => node.kind === 'section').forEach((section) => {
    const remainingKeys = sectionMemberKeys(section).filter(key => !memberSet.has(key))
    if (remainingKeys.length !== sectionMemberKeys(section).length) {
      store.updateManualNodeData(section.key, { node_keys: remainingKeys })
    }
  })
  const geometry = nodeGroupGeometry(selectedSectionMembers.value)
  store.addSection(memberKeys, geometry.position, geometry.size, commonMarkerColor(selectedSectionMembers.value) || DEFAULT_SECTION_COLOR)
}
async function runSelected() {
  if (!runState.value.enabled) return
  generating.value = true
  try {
    for (const key of runState.value.runnableKeys) {
      const command = nodeRunRegistry.commands.get(key)
      if (command?.enabled.value) {
        await command.run()
        continue
      }
      const node = store.nodeByKey(key)
      if (node?.kind === 'asset') await store.generateAsset(node.id, typeof node.data.variant_id === 'number' ? node.data.variant_id : undefined)
      if (node?.kind === 'shot') {
        const scene = node.data.scene as import('@/types').Scene
        const config = normalizeShotConfig(scene, projectDefaults.value, store.videoModelOptions)
        const modelType = Number(config.modelType ?? store.modelOptions[0]?.value)
        if (!Number.isFinite(modelType)) throw new Error(tr('当前没有可用的视频模型'))
        const model = store.videoModelOptions.find(item => item.config_id === modelType)
        await store.generateVideo(node.id, modelType, shotGenerationOptions(config, model?.capabilities))
      }
    }
  } catch (error) {
    notice.error(error instanceof Error ? error.message : tr('运行所选配置失败'))
  } finally {
    generating.value = false
  }
}
function handleKeydown(event: KeyboardEvent) {
  const target = event.target as HTMLElement | null
  if (target?.closest('input, textarea, select, [contenteditable="true"]')) return
  if (event.code === 'Space') { spacePanActive.value = true; event.preventDefault(); return }
  const command = event.metaKey || event.ctrlKey
  if (command && !event.shiftKey && !event.altKey && event.key.toLowerCase() === 'g' && canCreateSection.value) {
    event.preventDefault()
    if (!event.repeat) createSection()
    return
  }
  if (command && !event.altKey && !event.shiftKey && event.key.toLowerCase() === 'c' && canCopy.value && !window.getSelection()?.toString()) { event.preventDefault(); store.copySelection() }
  if (command && !event.altKey && !event.shiftKey && event.key.toLowerCase() === 'v' && store.clipboardNode) {
    event.preventDefault()
    if (!event.repeat) void store.paste()
  }
  if (command && event.key.toLowerCase() === 'z') { event.preventDefault(); event.shiftKey ? void redoCanvasAction() : void undoCanvasAction() }
  if ((event.key === 'Delete' || event.key === 'Backspace') && hasDeletableSelection.value) {
    event.preventDefault()
    if (!event.repeat) void store.deleteSelection().catch(error => notice.error(error instanceof Error ? error.message : tr('删除节点失败')))
  }
}
function handleKeyup(event: KeyboardEvent) { if (event.code === 'Space') spacePanActive.value = false }

watch([() => store.selectedNodeKeys[0], canvasTool], ([selectedNodeKey, tool]) => {
  if (tool === 'pan' || promptEditorNodeKey.value !== selectedNodeKey) promptEditorNodeKey.value = null
})

async function fitCanvasOverview(bounds: { width: number; height: number; bottom?: number }) {
  const dock = vueFlowRef.value?.querySelector?.('.workbench-canvas-dock')?.getBoundingClientRect()
  const bottom = typeof bounds.bottom === 'number' ? bounds.bottom : bounds.height
  const bottomInset = dock ? Math.max(24, bottom - dock.top + 16) : 24
  const firstCard = visibleStoreNodes.value.find(node => node.kind === 'shot')
    ?? visibleStoreNodes.value.find(node => node.kind === 'asset')
    ?? visibleStoreNodes.value[0]
  if (bounds.width <= 600 && firstCard) {
    await setViewport(initialCardViewport(bounds, firstCard.position, canvasNodeSize(firstCard), bottomInset))
  } else {
    await fitView?.({
      padding: { x: '32px', top: '56px', bottom: `${bottomInset}px` },
      minZoom: WORKBENCH_MIN_ZOOM, maxZoom: 0.85, duration: 0,
    })
  }
}

async function restoreViewport() {
  if (restoredViewportChapterId.value === props.chapterId || store.loading || store.chapterId !== props.chapterId || !store.nodes.length) return
  const bounds = vueFlowRef.value?.getBoundingClientRect()
  if (!bounds || !isWorkbenchFlowReady(bounds)) return
  restoredViewportChapterId.value = props.chapterId
  const workspaceKey = String(props.chapterId)
  const saved = loadWorkbenchViewport(workspaceKey, bounds)
  let groupedNow = false
  if (store.needsInitialWorkflowGroups) {
    store.needsInitialWorkflowGroups = false
    store.pendingGroupedKeys = []
    groupedNow = arrangeMeasuredNodes()
  } else if (store.pendingGroupedKeys.length) {
    absorbPendingWorkflowNodes()
  }

  if (groupedNow || (!saved && !store.loadedLayoutSize)) {
    if (!groupedNow) arrangeMeasuredNodes()
    await nextTick()
    await fitCanvasOverview(bounds)
  } else if (saved) {
    await setViewport(saved)
  } else if (store.loadedLayoutSize) {
    const size = store.loadedLayoutSize
    const view = size.width > 0 && size.height > 0
      ? focusToViewport(viewportToFocus(store.viewport, size), bounds)
      : store.viewport
    await setViewport(view)
  }
  store.viewport = getViewport()
  saveWorkbenchViewport(workspaceKey, store.viewport, bounds)
  if (groupedNow || (!saved && !store.loadedLayoutSize)) store.persistLayout()
}

watch(
  () => [store.needsInitialWorkflowGroups, store.pendingGroupedKeys.length] as const,
  async ([needsInitial, pendingCount]) => {
    if (store.loading || restoredViewportChapterId.value !== props.chapterId) return
    if (!needsInitial && !pendingCount) return
    await nextTick()
    const bounds = vueFlowRef.value?.getBoundingClientRect()
    if (!bounds || !isWorkbenchFlowReady(bounds)) return
    if (store.needsInitialWorkflowGroups) {
      store.needsInitialWorkflowGroups = false
      store.pendingGroupedKeys = []
      if (arrangeMeasuredNodes()) {
        await nextTick()
        await fitCanvasOverview(bounds)
        store.viewport = getViewport()
        saveWorkbenchViewport(String(props.chapterId), store.viewport, bounds)
        store.persistLayout()
      }
    } else if (store.pendingGroupedKeys.length) {
      absorbPendingWorkflowNodes()
    }
  },
)

const loadError = ref('')
let mounted = false

async function openCanvas() {
  loadError.value = ''
  try {
    const capabilityRequest = api.workbenchCapabilities().catch(() => null)
    await store.load(props.novelId, props.chapterId, props.bootstrap)
    const capabilityResponse = await capabilityRequest
    if (mounted && capabilityResponse) capabilities.value = capabilityResponse.data
  } catch (error) {
    if (mounted) loadError.value = error instanceof Error ? error.message : tr('工作区加载失败')
  }
}
onMounted(() => {
  mounted = true
  window.addEventListener('keydown', handleKeydown); window.addEventListener('keyup', handleKeyup)
  void openCanvas()
})
onBeforeUnmount(() => { mounted = false; store.cancelPendingWork(); stopSelectionAutoPan(); window.removeEventListener('keydown', handleKeydown); window.removeEventListener('keyup', handleKeyup) })
</script>

<template>
  <main class="viral-workbench-page"
    @dragenter="dragFiles" @dragover="dragFiles" @dragleave="fileDragDepth = Math.max(0, fileDragDepth - 1)" @drop="dropFiles"
    @contextmenu.capture="openVideoMenu" @wheel.capture="scrollCanvas" @pointerdown.capture="rememberSelectionIntent" @click.capture="applySelectionIntent">
    <div v-if="store.loading" class="workbench-state" role="status">{{ tr('正在加载工作区…') }}</div>
    <div v-else-if="loadError" class="workbench-state" role="alert">{{ loadError }} <AppButton @click="openCanvas">{{ tr('重新加载') }}</AppButton></div>
    <VueFlow v-else :id="WORKBENCH_FLOW_ID" class="viral-workbench-canvas" :class="{ 'is-pan-mode': interactionState.panOnDrag, 'is-manual-pan-mode': canvasTool === 'pan' }" :aria-label="tr('小说视频创作画布')" :nodes="flowNodes" :edges="flowEdges" :node-types="nodeTypes" :edge-types="edgeTypes" :default-viewport="store.viewport" :min-zoom="WORKBENCH_MIN_ZOOM" :max-zoom="WORKBENCH_MAX_ZOOM" :pan-on-drag="interactionState.panOnDrag ? [0, 1, 2] : [1, 2]" :pan-on-scroll="false" :prevent-scrolling="false" :zoom-on-scroll="false" :zoom-on-pinch="true" zoom-activation-key-code="Control" :nodes-draggable="interactionState.nodesDraggable" :nodes-connectable="interactionState.nodesConnectable" :elements-selectable="interactionState.elementsSelectable" :select-nodes-on-drag="interactionState.selectNodesOnDrag" :selection-key-code="!interactionState.panOnDrag" :multi-selection-key-code="['Meta', 'Control', 'Shift']" :selection-mode="SelectionMode.Partial" :delete-key-code="null" no-wheel-class-name="nowheel" pan-activation-key-code="Space"
      @node-mouse-enter="hoveredWireNode = $event.node.type === 'section' ? '' : $event.node.id"
      @node-mouse-leave="hoveredWireNode = ''"
      @focusin="trackWireFocus($event.target)" @focusout="trackWireFocus($event.relatedTarget)"
      @nodes-initialized="restoreViewport" @node-drag-start="nodeDragStart" @node-drag="nodeDrag" @node-drag-stop="nodeDragStop" @nodes-change="handleNodesChange" @pane-click="clearPane" @pane-context-menu="openPaneMenu" @selection-start="startSelectionAutoPan" @selection-end="stopSelectionAutoPan" @move-end="moveEnd" @connect="connectNodes" @connect-start="handleConnectStart" @connect-end="handleConnectEnd">
      <Background variant="dots" pattern-color="var(--canvas-dot)" :gap="24" :size="2.4" aria-hidden="true" />
      <MiniMap aria-hidden="true" :tabindex="-1" :width="152" :height="96" pannable zoomable />
      <CatalogResourcePicker :open="libraryOpen" @close="libraryOpen = false" @choose="addLibraryVideos" />
      <div class="workbench-canvas-dock">
        <CanvasToolSwitcher v-model="canvasTool" />
        <WorkbenchToolbar @choose-library="libraryOpen = true" :running="generating" :can-undo="store.canUndo" :can-redo="store.canRedo" :has-selection="hasDeletableSelection" :can-copy="canCopy" :can-paste="Boolean(store.clipboardNode)" :can-create-section="canCreateSection" :can-color-selection="selectedNodes.length > 1" :selection-color="commonMarkerColor(selectedNodes)" @color-selection="store.setNodeColors(store.selectedNodeKeys, $event)" :run-state="runState" watermark-enabled composer-enabled @add-shot="addShot" @add-note="addNote" @add-asset="addAsset" @add-watermark="addWatermark" @add-composer="addVideoComposer" @upload-image="uploadMedia('image_media', $event)" @upload-video="uploadMedia('video_media', $event)" @upload-audio="uploadMedia('audio_media', $event)" @create-section="createSection" @run-selected="runSelected" @delete-selection="store.deleteSelection" @copy="store.copySelection" @paste="store.paste" @undo="undoCanvasAction" @redo="redoCanvasAction" @auto-arrange="autoArrange" />
        <Controls position="bottom-right">
          <template #icon-zoom-in><Plus aria-hidden="true" /><span class="sr-only">{{ tr('放大') }}</span></template>
          <template #icon-zoom-out><Minus aria-hidden="true" /><span class="sr-only">{{ tr('缩小') }}</span></template>
          <template #icon-fit-view><Maximize aria-hidden="true" /><span class="sr-only">{{ tr('适应画布') }}</span></template>
          <template #icon-unlock><UnlockKeyhole aria-hidden="true" /><span class="sr-only">{{ tr('锁定画布') }}</span></template>
          <template #icon-lock><LockKeyhole aria-hidden="true" /><span class="sr-only">{{ tr('解锁画布') }}</span></template>
        </Controls>
      </div>
      <div class="workbench-status-stack"><WorkbenchRunStatus :status="generating ? 'RUNNING' : 'IDLE'" :progress="generating ? 0 : undefined" /></div>
      <ConnectionNodePicker v-if="connectionPicker" :options="connectionPicker.options" :x="connectionPicker.x" :y="connectionPicker.y" :accent-class="connectionPicker.accentClass" @select="createCompatibleNode" @close="connectionPicker = null" />
      <p class="workbench-keyboard-status" role="status" :aria-label="tr('键盘连线状态')" aria-live="polite">{{ keyboardStatus }}</p>
      <div v-if="visibleStoreNodes.length === 0" class="workbench-empty" role="status"><span>{{ tr('画布还是空的') }}</span><AppButton type="button" @click="addShot()">{{ tr('添加第一个视频') }}</AppButton></div>
    </VueFlow>
    <VideoNodeMenu ref="videoMenu" :edges="visibleStoreEdges" :assistant="Boolean(assistant)" @locate="locateMenuNode" />
    <WorkbenchAddMenu ref="paneMenu" context watermark-enabled composer-enabled @select="addFromPane" />
    <div v-if="canDropFiles && fileDragDepth" class="canvas-file-drop" aria-hidden="true">
      <span>{{ tr('松开即可将图片、视频或音频添加到画布') }}</span>
    </div>
    <div v-if="uploadingFiles" role="status" class="canvas-upload-status">{{ tr('上传中…') }}</div>
  </main>
</template>

<style scoped>
.viral-workbench-page { position: relative; }
.canvas-file-drop {
  position: absolute; z-index: 40; inset: 6px; display: grid; place-items: center;
  border: 2px dashed var(--app-accent); border-radius: 12px;
  background: color-mix(in srgb, var(--app-accent) 7%, transparent);
  pointer-events: none;
}
.canvas-file-drop span, .canvas-upload-status {
  padding: 7px 14px; border: 1px solid var(--app-border-strong); border-radius: 9px;
  background: var(--app-surface); color: var(--app-text); box-shadow: var(--app-shadow);
}
.canvas-upload-status { position: absolute; z-index: 40; top: 12px; left: 50%; transform: translateX(-50%); pointer-events: none; }
</style>
