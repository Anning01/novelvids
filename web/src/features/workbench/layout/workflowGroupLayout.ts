import { tr } from '@/i18n'
import { SHEET_ID } from '@/shared/storyboardSheetReference'
import { AssetTypeEnum, type Asset, type Scene } from '@/types'
import { DEFAULT_SECTION_COLOR } from '../graph/nodeAppearance'
import { isPinnedNode } from '../graph/nodeLayering'
import { isAutoSceneReferenceNode } from '../graph/sceneReferenceMediaSync'
import type { NodeSize, Point, WorkbenchNode } from '../types/workbenchTypes'
import { boundsOf, near, nearestFreeBox, type LayoutBox } from './neighborhoods'

export const WORKFLOW_GROUP_ORDER = ['character', 'scene', 'item', 'reference', 'shot'] as const
export type WorkflowGroupKey = (typeof WORKFLOW_GROUP_ORDER)[number]

const ASSET_GROUP_KEYS: readonly WorkflowGroupKey[] = ['character', 'scene', 'item']
const PRELUDE_KINDS: ReadonlyArray<WorkbenchNode['kind']> = ['chapter', 'source_video', 'ai_decomposition']

export const WORKFLOW_SECTION_PADDING = 64
export const WORKFLOW_CARD_GAP_X = 56
export const WORKFLOW_CARD_GAP_Y = 96
export const WORKFLOW_SECTION_GAP_X = 160
export const WORKFLOW_SECTION_GAP_Y = 96
const WORKFLOW_PRELUDE_GAP_X = 112
const DEFAULT_ORIGIN: Point = { x: 80, y: 80 }

const WORKFLOW_GROUP_META: Record<WorkflowGroupKey, { id: number; key: string; color: string }> = {
  character: { id: -9001, key: 'section-workflow-character', color: '#6d99c7' },
  scene: { id: -9002, key: 'section-workflow-scene', color: '#70a98a' },
  item: { id: -9003, key: 'section-workflow-item', color: '#dfb75f' },
  reference: { id: -9004, key: 'section-workflow-reference', color: '#a995ff' },
  shot: { id: -9005, key: 'section-workflow-shot', color: DEFAULT_SECTION_COLOR },
}

export interface WorkflowGroupLayoutOptions {
  sizes?: Record<string, NodeSize>
  origin?: Point
  timestamp?: string
}

export interface WorkflowGroupLayoutResult {
  hasGroups: boolean
  positions: Record<string, Point>
  sections: WorkbenchNode[]
}

export function isWorkflowGroupKey(value: unknown): value is WorkflowGroupKey {
  return typeof value === 'string' && (WORKFLOW_GROUP_ORDER as readonly string[]).includes(value)
}

export function workflowGroupKeyOfSection(
  node: Pick<WorkbenchNode, 'kind' | 'key' | 'data'> | null | undefined,
): WorkflowGroupKey | null {
  if (!node || node.kind !== 'section') return null
  if (isWorkflowGroupKey(node.data.workflow_group)) return node.data.workflow_group
  for (const groupKey of WORKFLOW_GROUP_ORDER) {
    if (node.key === WORKFLOW_GROUP_META[groupKey].key) return groupKey
  }
  return null
}

export function isWorkflowGroupSection(
  node: Pick<WorkbenchNode, 'kind' | 'key' | 'data'> | null | undefined,
): boolean {
  return workflowGroupKeyOfSection(node) !== null
}

function isHiddenOrLocked(node: WorkbenchNode): boolean {
  const ui = node.data.ui as Record<string, unknown> | undefined
  return ui?.hidden === true || ui?.locked === true || isPinnedNode(node)
}

function sectionMemberKeys(section: WorkbenchNode): string[] {
  return Array.isArray(section.data.node_keys)
    ? section.data.node_keys.filter((key): key is string => typeof key === 'string')
    : []
}

function customSectionMemberKeys(nodes: readonly WorkbenchNode[]): Set<string> {
  const keys = new Set<string>()
  for (const node of nodes) {
    if (node.kind === 'section' && !isWorkflowGroupSection(node)) {
      for (const memberKey of sectionMemberKeys(node)) keys.add(memberKey)
    }
  }
  return keys
}

export function workflowGroupForNode(node: WorkbenchNode): WorkflowGroupKey | null {
  if (node.kind === 'asset') {
    const asset = node.data.asset as Asset | undefined
    if (asset?.asset_type === AssetTypeEnum.PERSON) return 'character'
    if (asset?.asset_type === AssetTypeEnum.SCENE) return 'scene'
    if (asset?.asset_type !== undefined) return 'item'
    const rawType = String(node.data.asset_type || '').toLowerCase()
    if (rawType === '人物' || rawType === 'character') return 'character'
    if (rawType === '场景' || rawType === 'scene' || rawType === 'location') return 'scene'
    return 'item'
  }
  if (isAutoSceneReferenceNode(node)) return 'reference'
  if (node.kind === 'shot') return 'shot'
  return null
}

function defaultGroupTitle(groupKey: WorkflowGroupKey, members: readonly WorkbenchNode[]): string {
  if (groupKey === 'character') return tr('角色')
  if (groupKey === 'scene') return tr('场景')
  if (groupKey === 'item') return tr('道具')
  if (groupKey === 'reference') {
    return members.length > 0 && members.every(item => item.data.mention_url === SHEET_ID)
      ? tr('逐镜线稿故事版')
      : tr('参考素材')
  }
  return tr('分镜')
}

function shotSequenceOf(node: WorkbenchNode): number {
  for (const field of ['shot_index', 'shotIndex']) {
    const raw = node.data[field]
    const num = typeof raw === 'number' ? raw : typeof raw === 'string' && raw.trim() ? Number(raw) : Number.NaN
    if (Number.isFinite(num)) return num
  }
  const scene = node.data.scene as Scene | undefined
  if (typeof scene?.sequence === 'number' && Number.isFinite(scene.sequence)) return scene.sequence
  const match = (node.title || node.key).match(/(?:镜头|分镜|shot)[-_\s]*(\d+)/i)
  if (match) return Number(match[1])
  return node.id
}

function fallbackNodeSize(node: WorkbenchNode): NodeSize {
  if (node.kind === 'shot') {
    const aspect = (node.data.project_defaults as { aspectRatio?: string } | undefined)?.aspectRatio
    if (aspect === '16:9') return { width: 544, height: 380 }
    if (aspect === '1:1') return { width: 448, height: 520 }
    return { width: 384, height: 684 }
  }
  if (node.size && node.size.width > 0 && node.size.height > 0) return node.size
  if (node.kind === 'asset' || node.kind === 'image_media') return { width: 384, height: 300 }
  if (node.kind === 'video_media' || node.kind === 'source_video') return { width: 448, height: 340 }
  if (node.kind === 'ai_decomposition') return { width: 384, height: 260 }
  if (node.kind === 'chapter') return { width: 360, height: 240 }
  if (node.kind === 'note') return { width: 320, height: 220 }
  if (node.kind === 'section') return { width: 420, height: 260 }
  return { width: 360, height: 300 }
}

function resolveNodeSize(node: WorkbenchNode, measured: Record<string, NodeSize>): NodeSize {
  const candidate = measured[node.key]
  if (candidate && candidate.width > 0 && candidate.height > 0) return candidate
  return fallbackNodeSize(node)
}

export function shotGridColumns(count: number): number {
  if (count <= 4) return Math.max(1, count)
  if (count <= 12) return 4
  if (count <= 20) return 5
  return 6
}

function columnsForGroup(groupKey: WorkflowGroupKey, count: number): number {
  if (groupKey === 'shot') return shotGridColumns(count)
  if (groupKey === 'reference') return count <= 3 ? 1 : 2
  return Math.min(Math.max(1, count), 3)
}

function sortGroupMembers(
  groupKey: WorkflowGroupKey,
  members: readonly WorkbenchNode[],
  baseAssetOrder: ReadonlyMap<number, number>,
  shotSequenceBySceneId: ReadonlyMap<number, number>,
): WorkbenchNode[] {
  return [...members].sort((left, right) => {
    if (groupKey === 'shot') {
      return shotSequenceOf(left) - shotSequenceOf(right)
        || left.id - right.id
        || left.key.localeCompare(right.key, undefined, { numeric: true })
    }
    if (groupKey === 'reference') {
      const leftSeq = shotSequenceBySceneId.get(Number(left.data.scene_id)) ?? Number(left.data.scene_id) ?? Number.MAX_SAFE_INTEGER
      const rightSeq = shotSequenceBySceneId.get(Number(right.data.scene_id)) ?? Number(right.data.scene_id) ?? Number.MAX_SAFE_INTEGER
      const leftSheet = left.data.mention_url === SHEET_ID ? 0 : 1
      const rightSheet = right.data.mention_url === SHEET_ID ? 0 : 1
      return leftSeq - rightSeq
        || leftSheet - rightSheet
        || left.key.localeCompare(right.key, undefined, { numeric: true })
    }
    const leftBase = baseAssetOrder.get(left.id) ?? Number.MAX_SAFE_INTEGER
    const rightBase = baseAssetOrder.get(right.id) ?? Number.MAX_SAFE_INTEGER
    if (leftBase !== rightBase) return leftBase - rightBase
    const leftVariant = typeof left.data.variant_id === 'number' ? left.data.variant_id : -1
    const rightVariant = typeof right.data.variant_id === 'number' ? right.data.variant_id : -1
    return leftVariant - rightVariant
      || left.key.localeCompare(right.key, undefined, { numeric: true })
  })
}

interface PackedGroupGrid {
  positions: Record<string, Point>
  sectionPosition: Point
  sectionSize: NodeSize
  naturalWidth: number
}

function packGroupGrid(
  members: readonly WorkbenchNode[],
  columns: number,
  sizes: Record<string, NodeSize>,
  sectionOrigin: Point,
  minSectionWidth = 0,
): PackedGroupGrid {
  const colCount = Math.min(Math.max(1, columns), Math.max(1, members.length))
  const rowCount = Math.ceil(members.length / colCount)
  const colWidths = Array.from({ length: colCount }, () => 0)
  const rowHeights = Array.from({ length: rowCount }, () => 0)

  members.forEach((member, index) => {
    const col = index % colCount
    const row = Math.floor(index / colCount)
    const size = sizes[member.key]!
    colWidths[col] = Math.max(colWidths[col]!, size.width)
    rowHeights[row] = Math.max(rowHeights[row]!, size.height)
  })

  const colOffsets = [0]
  for (let col = 1; col < colCount; col += 1) {
    colOffsets[col] = colOffsets[col - 1]! + colWidths[col - 1]! + WORKFLOW_CARD_GAP_X
  }
  const rowOffsets = [0]
  for (let row = 1; row < rowCount; row += 1) {
    rowOffsets[row] = rowOffsets[row - 1]! + rowHeights[row - 1]! + WORKFLOW_CARD_GAP_Y
  }

  const positions: Record<string, Point> = {}
  const startX = sectionOrigin.x + WORKFLOW_SECTION_PADDING
  const startY = sectionOrigin.y + WORKFLOW_SECTION_PADDING
  members.forEach((member, index) => {
    const col = index % colCount
    const row = Math.floor(index / colCount)
    const size = sizes[member.key]!
    positions[member.key] = {
      x: startX + colOffsets[col]! + Math.round((colWidths[col]! - size.width) / 2),
      y: startY + rowOffsets[row]!,
    }
  })

  const contentWidth = colWidths.reduce((sum, width) => sum + width, 0) + Math.max(0, colCount - 1) * WORKFLOW_CARD_GAP_X
  const contentHeight = rowHeights.reduce((sum, height) => sum + height, 0) + Math.max(0, rowCount - 1) * WORKFLOW_CARD_GAP_Y
  const naturalWidth = contentWidth + WORKFLOW_SECTION_PADDING * 2
  return {
    positions,
    sectionPosition: { ...sectionOrigin },
    sectionSize: {
      width: Math.max(minSectionWidth, naturalWidth),
      height: contentHeight + WORKFLOW_SECTION_PADDING * 2,
    },
    naturalWidth,
  }
}

function makeWorkflowSectionNode(
  groupKey: WorkflowGroupKey,
  members: readonly WorkbenchNode[],
  position: Point,
  size: NodeSize,
  existing: WorkbenchNode | undefined,
  timestamp: string,
): WorkbenchNode {
  const meta = WORKFLOW_GROUP_META[groupKey]
  const minMemberZ = Math.min(1, ...members.map(member => member.zIndex))
  const zIndex = Math.min(-1, minMemberZ - 1)
  const color = typeof existing?.data.color === 'string' && existing.data.color
    ? existing.data.color
    : meta.color
  const description = typeof existing?.data.description === 'string' ? existing.data.description : ''
  const title = existing?.title?.trim() || defaultGroupTitle(groupKey, members)
  const ui = existing?.data.ui && typeof existing.data.ui === 'object' && !Array.isArray(existing.data.ui)
    ? { ...(existing.data.ui as Record<string, unknown>) }
    : {}
  return {
    id: existing?.id ?? meta.id,
    key: existing?.key ?? meta.key,
    kind: 'section',
    backendKind: 'section',
    title,
    position: { ...position },
    size: { ...size },
    zIndex,
    activeVersionId: null,
    status: 'ready',
    data: {
      ...(existing?.data ?? {}),
      color,
      description,
      node_keys: members.map(member => member.key),
      workflow_group: groupKey,
      layout_family: 'section',
      ui,
    },
    createdAt: existing?.createdAt || timestamp,
    updatedAt: timestamp,
  }
}

function orderingMaps(nodes: readonly WorkbenchNode[]) {
  const baseAssetOrder = new Map<number, number>()
  const shotSequenceBySceneId = new Map<number, number>()
  let nextAssetRank = 0
  for (const node of nodes) {
    if (node.kind === 'asset' && !baseAssetOrder.has(node.id)) {
      baseAssetOrder.set(node.id, nextAssetRank++)
    }
    if (node.kind === 'shot') {
      shotSequenceBySceneId.set(node.id, shotSequenceOf(node))
    }
  }
  return { baseAssetOrder, shotSequenceBySceneId }
}

/**
 * Organize chapter assets into stacked category sections on the left and
 * storyboard shots into a reading-order section on the right.
 */
export function buildWorkflowGroupLayout(
  nodes: readonly WorkbenchNode[],
  options: WorkflowGroupLayoutOptions = {},
): WorkflowGroupLayoutResult {
  const origin = options.origin ?? DEFAULT_ORIGIN
  const timestamp = options.timestamp ?? new Date().toISOString()
  const sizes = Object.fromEntries(nodes.map(node => [node.key, resolveNodeSize(node, options.sizes ?? {})]))
  const customMembers = customSectionMemberKeys(nodes)
  const existingSections = new Map<WorkflowGroupKey, WorkbenchNode>()
  const obstacles: LayoutBox[] = []

  for (const node of nodes) {
    const groupKey = workflowGroupKeyOfSection(node)
    if (groupKey) {
      existingSections.set(groupKey, node)
      continue
    }
    if (node.kind === 'section') {
      obstacles.push({ ...node.position, ...sizes[node.key]! })
      continue
    }
    if (isHiddenOrLocked(node) && (node.data.ui as Record<string, unknown> | undefined)?.hidden !== true) {
      obstacles.push({ ...node.position, ...sizes[node.key]! })
    }
  }

  const grouped = new Map<WorkflowGroupKey, WorkbenchNode[]>(WORKFLOW_GROUP_ORDER.map(key => [key, []]))
  const preludeNodes: WorkbenchNode[] = []

  for (const node of nodes) {
    if (node.kind === 'section' || isHiddenOrLocked(node) || customMembers.has(node.key)) continue
    if (PRELUDE_KINDS.includes(node.kind)) {
      preludeNodes.push(node)
      continue
    }
    const groupKey = workflowGroupForNode(node)
    if (groupKey) grouped.get(groupKey)!.push(node)
  }

  const { baseAssetOrder, shotSequenceBySceneId } = orderingMaps(nodes)
  for (const groupKey of WORKFLOW_GROUP_ORDER) {
    grouped.set(
      groupKey,
      sortGroupMembers(groupKey, grouped.get(groupKey)!, baseAssetOrder, shotSequenceBySceneId),
    )
  }

  const hasGroups = WORKFLOW_GROUP_ORDER.some(groupKey => grouped.get(groupKey)!.length > 0)
  if (!hasGroups) {
    return { hasGroups: false, positions: {}, sections: [] }
  }

  preludeNodes.sort((left, right) => PRELUDE_KINDS.indexOf(left.kind) - PRELUDE_KINDS.indexOf(right.kind))

  const positions: Record<string, Point> = {}
  const sections: WorkbenchNode[] = []
  let cursorX = origin.x

  if (preludeNodes.length) {
    let preludeY = origin.y
    let preludeWidth = 0
    for (const node of preludeNodes) {
      positions[node.key] = { x: cursorX, y: preludeY }
      const size = sizes[node.key]!
      preludeY += size.height + WORKFLOW_CARD_GAP_Y
      preludeWidth = Math.max(preludeWidth, size.width)
    }
    cursorX += preludeWidth + WORKFLOW_PRELUDE_GAP_X
  }

  const activeAssetGroups = ASSET_GROUP_KEYS.filter(key => grouped.get(key)!.length > 0)
  if (activeAssetGroups.length) {
    const drafts = activeAssetGroups.map((groupKey) => {
      const members = grouped.get(groupKey)!
      return {
        groupKey,
        members,
        preview: packGroupGrid(members, columnsForGroup(groupKey, members.length), sizes, { x: cursorX, y: origin.y }),
      }
    })
    const uniformWidth = Math.max(...drafts.map(item => item.preview.naturalWidth))
    let sectionY = origin.y
    for (const draft of drafts) {
      const packed = packGroupGrid(
        draft.members,
        columnsForGroup(draft.groupKey, draft.members.length),
        sizes,
        { x: cursorX, y: sectionY },
        uniformWidth,
      )
      Object.assign(positions, packed.positions)
      sections.push(makeWorkflowSectionNode(
        draft.groupKey,
        draft.members,
        packed.sectionPosition,
        packed.sectionSize,
        existingSections.get(draft.groupKey),
        timestamp,
      ))
      sectionY += packed.sectionSize.height + WORKFLOW_SECTION_GAP_Y
    }
    cursorX += uniformWidth + WORKFLOW_SECTION_GAP_X
  }

  for (const groupKey of ['reference', 'shot'] as const) {
    const members = grouped.get(groupKey)!
    if (!members.length) continue
    const packed = packGroupGrid(
      members,
      columnsForGroup(groupKey, members.length),
      sizes,
      { x: cursorX, y: origin.y },
    )
    Object.assign(positions, packed.positions)
    sections.push(makeWorkflowSectionNode(
      groupKey,
      members,
      packed.sectionPosition,
      packed.sectionSize,
      existingSections.get(groupKey),
      timestamp,
    ))
    cursorX += packed.sectionSize.width + WORKFLOW_SECTION_GAP_X
  }

  if (obstacles.length) {
    const placedBoxes: LayoutBox[] = [
      ...preludeNodes.map(node => ({ ...positions[node.key]!, ...sizes[node.key]! })),
      ...sections.map(section => ({ ...section.position, ...section.size! })),
    ]
    const footprint = boundsOf(placedBoxes)
    const free = nearestFreeBox(footprint, obstacles, WORKFLOW_SECTION_GAP_X, WORKFLOW_SECTION_GAP_Y)
    const dx = free.x - footprint.x
    const dy = free.y - footprint.y
    if (dx !== 0 || dy !== 0) {
      for (const point of Object.values(positions)) {
        point.x += dx
        point.y += dy
      }
      for (const section of sections) {
        section.position = { x: section.position.x + dx, y: section.position.y + dy }
      }
    }
  }

  return { hasGroups: true, positions, sections }
}

/**
 * Slot newly synced automatic nodes into existing workflow sections without
 * resetting sections the user has already positioned.
 */
export function absorbNodesIntoWorkflowGroups(
  nodes: readonly WorkbenchNode[],
  addedKeys: ReadonlySet<string>,
  options: WorkflowGroupLayoutOptions = {},
): WorkflowGroupLayoutResult | null {
  if (!addedKeys.size) return null
  const existingSections = new Map<WorkflowGroupKey, WorkbenchNode>()
  for (const node of nodes) {
    const groupKey = workflowGroupKeyOfSection(node)
    if (groupKey) existingSections.set(groupKey, node)
  }
  if (!existingSections.size) return null

  const customMembers = customSectionMemberKeys(nodes)
  const alreadyAssigned = new Set<string>(customMembers)
  for (const section of existingSections.values()) {
    for (const key of sectionMemberKeys(section)) alreadyAssigned.add(key)
  }

  const additions = new Map<WorkflowGroupKey, WorkbenchNode[]>()
  for (const node of nodes) {
    if (!addedKeys.has(node.key) || node.kind === 'section' || isHiddenOrLocked(node) || alreadyAssigned.has(node.key)) {
      continue
    }
    const groupKey = workflowGroupForNode(node)
    if (!groupKey) continue
    additions.set(groupKey, [...(additions.get(groupKey) ?? []), node])
  }
  if (!additions.size) return null

  const timestamp = options.timestamp ?? new Date().toISOString()
  const origin = options.origin ?? DEFAULT_ORIGIN
  const sizes = Object.fromEntries(nodes.map(node => [node.key, resolveNodeSize(node, options.sizes ?? {})]))
  const nodeByKey = new Map(nodes.map(node => [node.key, node]))
  const { baseAssetOrder, shotSequenceBySceneId } = orderingMaps(nodes)

  const positions: Record<string, Point> = {}
  const sectionsByGroup = new Map<WorkflowGroupKey, WorkbenchNode>()
  for (const [groupKey, section] of existingSections) {
    sectionsByGroup.set(groupKey, {
      ...section,
      position: { ...section.position },
      size: section.size ? { ...section.size } : fallbackNodeSize(section),
      data: { ...section.data, node_keys: [...sectionMemberKeys(section)] },
    })
  }

  const chapterNode = nodes.find(node => node.kind === 'chapter')
  const defaultAssetX = [...ASSET_GROUP_KEYS].map(key => sectionsByGroup.get(key)).find(Boolean)?.position.x
    ?? (chapterNode ? chapterNode.position.x + sizes[chapterNode.key]!.width + WORKFLOW_PRELUDE_GAP_X : origin.x)
  const topAnchorY = [...sectionsByGroup.values()].reduce((minY, section) => Math.min(minY, section.position.y), origin.y)
  const existingAssetWidth = Math.max(
    0,
    ...ASSET_GROUP_KEYS.map(key => sectionsByGroup.get(key)?.size?.width ?? 0),
  )

  for (const groupKey of WORKFLOW_GROUP_ORDER) {
    const added = additions.get(groupKey)
    if (!added?.length) continue
    const currentSection = sectionsByGroup.get(groupKey)
    const currentMembers = (currentSection ? sectionMemberKeys(currentSection) : [])
      .map(key => nodeByKey.get(key))
      .filter((item): item is WorkbenchNode => Boolean(item && item.kind !== 'section'))
    const members = sortGroupMembers(
      groupKey,
      [...currentMembers, ...added],
      baseAssetOrder,
      shotSequenceBySceneId,
    )

    let sectionOrigin = currentSection?.position
    if (!sectionOrigin) {
      if (ASSET_GROUP_KEYS.includes(groupKey)) {
        const assetIndex = ASSET_GROUP_KEYS.indexOf(groupKey)
        const above = ASSET_GROUP_KEYS.slice(0, assetIndex).map(key => sectionsByGroup.get(key)).filter(Boolean).at(-1)
        sectionOrigin = above
          ? { x: above.position.x, y: above.position.y + (above.size?.height ?? 0) + WORKFLOW_SECTION_GAP_Y }
          : { x: defaultAssetX, y: topAnchorY }
      } else {
        const leftCandidates = (groupKey === 'reference' ? ASSET_GROUP_KEYS : ['reference', ...ASSET_GROUP_KEYS] as const)
          .map(key => sectionsByGroup.get(key))
          .filter((item): item is WorkbenchNode => Boolean(item))
        const rightMost = leftCandidates.length
          ? Math.max(...leftCandidates.map(item => item.position.x + (item.size?.width ?? 0))) + WORKFLOW_SECTION_GAP_X
          : defaultAssetX
        sectionOrigin = { x: rightMost, y: topAnchorY }
      }
    }

    const packed = packGroupGrid(
      members,
      columnsForGroup(groupKey, members.length),
      sizes,
      sectionOrigin,
      ASSET_GROUP_KEYS.includes(groupKey) ? existingAssetWidth : 0,
    )
    Object.assign(positions, packed.positions)
    sectionsByGroup.set(
      groupKey,
      makeWorkflowSectionNode(groupKey, members, packed.sectionPosition, packed.sectionSize, currentSection, timestamp),
    )
  }

  const moveSection = (section: WorkbenchNode, dx: number, dy: number) => {
    if (dx === 0 && dy === 0) return
    section.position = { x: section.position.x + dx, y: section.position.y + dy }
    for (const memberKey of sectionMemberKeys(section)) {
      const current = positions[memberKey] ?? nodeByKey.get(memberKey)?.position
      if (current) positions[memberKey] = { x: current.x + dx, y: current.y + dy }
    }
  }

  const activeAssets = ASSET_GROUP_KEYS.map(key => sectionsByGroup.get(key)).filter((item): item is WorkbenchNode => Boolean(item))
  if (activeAssets.length > 1) {
    const maxAssetWidth = Math.max(...activeAssets.map(section => section.size?.width ?? 0))
    for (const section of activeAssets) {
      if (section.size && section.size.width < maxAssetWidth && section.position.x === activeAssets[0]!.position.x) {
        section.size = { ...section.size, width: maxAssetWidth }
      }
    }
    for (let index = 1; index < activeAssets.length; index += 1) {
      const upper = activeAssets[index - 1]!
      const lower = activeAssets[index]!
      const boxUpper: LayoutBox = { ...upper.position, ...upper.size! }
      const boxLower: LayoutBox = { ...lower.position, ...lower.size! }
      if (near(boxUpper, boxLower, 0, WORKFLOW_SECTION_GAP_Y)) {
        const requiredY = boxUpper.y + boxUpper.height + WORKFLOW_SECTION_GAP_Y
        if (lower.position.y < requiredY) moveSection(lower, 0, requiredY - lower.position.y)
      }
    }
  }

  const columns: WorkbenchNode[][] = [
    ...(activeAssets.length ? [activeAssets] : []),
    ...(sectionsByGroup.get('reference') ? [[sectionsByGroup.get('reference')!]] : []),
    ...(sectionsByGroup.get('shot') ? [[sectionsByGroup.get('shot')!]] : []),
  ]
  for (let colIndex = 1; colIndex < columns.length; colIndex += 1) {
    const leftBoxes = columns.slice(0, colIndex).flat().map(section => ({ ...section.position, ...section.size! }))
    for (const rightSection of columns[colIndex]!) {
      const rightBox: LayoutBox = { ...rightSection.position, ...rightSection.size! }
      const colliding = leftBoxes.filter(leftBox => near(leftBox, rightBox, WORKFLOW_SECTION_GAP_X, 0))
      if (!colliding.length) continue
      const requiredX = Math.max(...colliding.map(box => box.x + box.width)) + WORKFLOW_SECTION_GAP_X
      if (rightSection.position.x < requiredX) {
        moveSection(rightSection, requiredX - rightSection.position.x, 0)
      }
    }
  }

  const sections = WORKFLOW_GROUP_ORDER
    .map(key => sectionsByGroup.get(key))
    .filter((item): item is WorkbenchNode => Boolean(item && sectionMemberKeys(item).length > 0))
  return { hasGroups: sections.length > 0, positions, sections }
}

export function hasWorkflowLayoutChanges(
  currentNodes: readonly WorkbenchNode[],
  sections: readonly WorkbenchNode[],
  positions: Record<string, Point>,
): boolean {
  const byKey = new Map(currentNodes.map(node => [node.key, node]))
  for (const [key, next] of Object.entries(positions)) {
    const current = byKey.get(key)
    if (current && (Math.abs(current.position.x - next.x) > 0.01 || Math.abs(current.position.y - next.y) > 0.01)) {
      return true
    }
  }
  const currentSections = currentNodes.filter(isWorkflowGroupSection)
  if (currentSections.length !== sections.length) return true
  const currentSectionByKey = new Map(currentSections.map(section => [section.key, section]))
  for (const next of sections) {
    const current = currentSectionByKey.get(next.key)
    if (!current) return true
    if (
      Math.abs(current.position.x - next.position.x) > 0.01
      || Math.abs(current.position.y - next.position.y) > 0.01
      || Math.abs((current.size?.width ?? 0) - (next.size?.width ?? 0)) > 0.01
      || Math.abs((current.size?.height ?? 0) - (next.size?.height ?? 0)) > 0.01
      || JSON.stringify(sectionMemberKeys(current)) !== JSON.stringify(sectionMemberKeys(next))
    ) {
      return true
    }
  }
  return false
}
