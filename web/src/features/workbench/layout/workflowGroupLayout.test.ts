import { expect, it } from 'vitest'
import { SHEET_ID } from '@/shared/storyboardSheetReference'
import { AssetTypeEnum } from '@/types'
import type { Point, WorkbenchNode } from '../types/workbenchTypes'
import { near, type LayoutBox } from './neighborhoods'
import {
  absorbNodesIntoWorkflowGroups,
  buildWorkflowGroupLayout,
  WORKFLOW_SECTION_GAP_X,
  WORKFLOW_SECTION_GAP_Y,
  WORKFLOW_SECTION_PADDING,
  workflowGroupKeyOfSection,
} from './workflowGroupLayout'

const timestamp = '2026-12-15T00:00:00.000Z'

function makeAssetNode(id: number, type: AssetTypeEnum, name: string, variantId?: number): WorkbenchNode {
  const key = variantId === undefined ? `asset-${id}` : `asset-${id}-variant-${variantId}`
  return {
    id,
    key,
    kind: 'asset',
    backendKind: variantId === undefined ? 'asset' : 'asset_variant',
    title: variantId === undefined ? name : `${name}#形态${variantId}`,
    position: { x: 0, y: 0 },
    size: { width: 384, height: 280 },
    zIndex: 1,
    activeVersionId: null,
    status: 'ready',
    data: {
      asset: {
        id,
        novel_id: 1,
        asset_type: type,
        canonical_name: name,
        created_at: timestamp,
        updated_at: timestamp,
      },
      variant_id: variantId,
      ui: {},
    },
    createdAt: timestamp,
    updatedAt: timestamp,
  }
}

function makeShotNode(id: number, sequence: number): WorkbenchNode {
  return {
    id,
    key: `shot-${id}`,
    kind: 'shot',
    backendKind: 'shot',
    title: `镜头 ${String(sequence).padStart(2, '0')}`,
    position: { x: 0, y: 0 },
    size: { width: 384, height: 684 },
    zIndex: 1,
    activeVersionId: null,
    status: 'ready',
    data: {
      shot_index: sequence,
      scene: { id, chapter_id: 1, sequence, prompt: '', created_at: timestamp, updated_at: timestamp },
      ui: {},
    },
    createdAt: timestamp,
    updatedAt: timestamp,
  }
}

function makeChapterNode(): WorkbenchNode {
  return {
    id: 1,
    key: 'chapter',
    kind: 'chapter',
    backendKind: 'chapter',
    title: '第 1 章 · 断情绝义',
    position: { x: 0, y: 0 },
    size: { width: 360, height: 240 },
    zIndex: 1,
    activeVersionId: null,
    status: 'ready',
    data: { ui: {} },
    createdAt: timestamp,
    updatedAt: timestamp,
  }
}

function expectInsideSection(section: WorkbenchNode, memberPositions: Point[], memberSize: { width: number; height: number }) {
  for (const point of memberPositions) {
    expect(point.x).toBeGreaterThanOrEqual(section.position.x + WORKFLOW_SECTION_PADDING)
    expect(point.y).toBeGreaterThanOrEqual(section.position.y + WORKFLOW_SECTION_PADDING)
    expect(point.x + memberSize.width).toBeLessThanOrEqual(section.position.x + section.size!.width - WORKFLOW_SECTION_PADDING)
    expect(point.y + memberSize.height).toBeLessThanOrEqual(section.position.y + section.size!.height - WORKFLOW_SECTION_PADDING)
  }
}

it('stacks character, scene, and prop groups on the left with uniform width and places storyboard shots in a group on the right', () => {
  const nodes: WorkbenchNode[] = [
    makeChapterNode(),
    makeAssetNode(1, AssetTypeEnum.PERSON, '苏武'),
    makeAssetNode(2, AssetTypeEnum.PERSON, '凌清寒'),
    makeAssetNode(3, AssetTypeEnum.PERSON, '林月儿'),
    makeAssetNode(1, AssetTypeEnum.PERSON, '苏武', 7),
    makeAssetNode(4, AssetTypeEnum.SCENE, '内殿'),
    makeAssetNode(5, AssetTypeEnum.SCENE, '殿外'),
    makeAssetNode(6, AssetTypeEnum.SCENE, '山脚'),
    makeAssetNode(7, AssetTypeEnum.ITEM, '锦绣玉盒'),
    makeAssetNode(8, AssetTypeEnum.ITEM, '炼气丹'),
    ...Array.from({ length: 8 }, (_, index) => makeShotNode(100 + index, index + 1)),
  ]

  const result = buildWorkflowGroupLayout(nodes, { timestamp })

  expect(result.hasGroups).toBe(true)
  expect(result.sections.map(workflowGroupKeyOfSection)).toEqual(['character', 'scene', 'item', 'shot'])

  const [characters, scenes, items, shots] = result.sections
  // Variant stays adjacent to its base character inside the character group
  expect(characters!.data.node_keys).toEqual(['asset-1', 'asset-1-variant-7', 'asset-2', 'asset-3'])
  expect(scenes!.data.node_keys).toEqual(['asset-4', 'asset-5', 'asset-6'])
  expect(items!.data.node_keys).toEqual(['asset-7', 'asset-8'])
  expect(shots!.data.node_keys).toEqual(['shot-100', 'shot-101', 'shot-102', 'shot-103', 'shot-104', 'shot-105', 'shot-106', 'shot-107'])

  // Stacked left asset groups share aligned x and uniform width
  expect(characters!.position.x).toBeGreaterThan(result.positions.chapter!.x + 360)
  expect(scenes!.position.x).toBe(characters!.position.x)
  expect(items!.position.x).toBe(characters!.position.x)
  expect(scenes!.size!.width).toBe(characters!.size!.width)
  expect(items!.size!.width).toBe(characters!.size!.width)
  expect(scenes!.position.y - (characters!.position.y + characters!.size!.height)).toBe(WORKFLOW_SECTION_GAP_Y)
  expect(items!.position.y - (scenes!.position.y + scenes!.size!.height)).toBe(WORKFLOW_SECTION_GAP_Y)

  // Storyboard shots group sits to the right of the asset groups in reading order (2 rows x 4 cols)
  expect(shots!.position.x - (characters!.position.x + characters!.size!.width)).toBe(WORKFLOW_SECTION_GAP_X)
  expect(shots!.position.y).toBe(characters!.position.y)
  expect(result.positions['shot-100']!.x).toBeLessThan(result.positions['shot-101']!.x)
  expect(result.positions['shot-101']!.x).toBeLessThan(result.positions['shot-102']!.x)
  expect(result.positions['shot-102']!.x).toBeLessThan(result.positions['shot-103']!.x)
  expect(result.positions['shot-104']!.x).toBe(result.positions['shot-100']!.x)
  expect(result.positions['shot-104']!.y).toBeGreaterThan(result.positions['shot-100']!.y + 684)

  expectInsideSection(characters!, ['asset-1', 'asset-1-variant-7', 'asset-2', 'asset-3'].map(k => result.positions[k]!), { width: 384, height: 280 })
  expectInsideSection(shots!, (shots!.data.node_keys as string[]).map(k => result.positions[k]!), { width: 384, height: 684 })

  // No two sections overlap
  const sectionBoxes: LayoutBox[] = result.sections.map(section => ({ ...section.position, ...section.size! }))
  for (let i = 0; i < sectionBoxes.length; i += 1) {
    for (let j = i + 1; j < sectionBoxes.length; j += 1) {
      expect(near(sectionBoxes[i]!, sectionBoxes[j]!, 0, 0)).toBe(false)
    }
  }
})

it('places auto storyboard-sheet references in a middle group between assets and shots and omits empty groups', () => {
  const sheet: WorkbenchNode = {
    id: -101,
    key: 'scene-ref-sheet-10',
    kind: 'image_media',
    backendKind: 'scene_reference',
    title: '逐镜线稿故事版',
    position: { x: 0, y: 0 },
    size: { width: 384, height: 300 },
    zIndex: 1,
    activeVersionId: null,
    status: 'ready',
    data: { auto_scene_reference: true, scene_id: 10, mention_url: SHEET_ID, ui: {} },
    createdAt: timestamp,
    updatedAt: timestamp,
  }
  const result = buildWorkflowGroupLayout([
    makeAssetNode(1, AssetTypeEnum.PERSON, '主角'),
    sheet,
    makeShotNode(10, 1),
  ], { timestamp })

  expect(result.sections.map(workflowGroupKeyOfSection)).toEqual(['character', 'reference', 'shot'])
  const [characters, references, shots] = result.sections
  expect(references!.position.x).toBeGreaterThan(characters!.position.x + characters!.size!.width)
  expect(shots!.position.x).toBeGreaterThan(references!.position.x + references!.size!.width)
})

it('preserves user-renamed workflow group titles/colors and respects custom user sections', () => {
  const customMember = makeAssetNode(2, AssetTypeEnum.PERSON, '独立角色')
  customMember.position = { x: 2400, y: 1800 }
  const customSection: WorkbenchNode = {
    id: -55,
    key: 'section-user-custom',
    kind: 'section',
    backendKind: 'section',
    title: '用户自定义分组',
    position: { x: 2300, y: 1700 },
    size: { width: 600, height: 500 },
    zIndex: -1,
    activeVersionId: null,
    status: 'ready',
    data: { color: '#df7f73', description: '备注', node_keys: [customMember.key], ui: {} },
    createdAt: timestamp,
    updatedAt: timestamp,
  }
  const existingCharacterSection: WorkbenchNode = {
    id: -9001,
    key: 'section-workflow-character',
    kind: 'section',
    backendKind: 'section',
    title: '核心主角团',
    position: { x: 0, y: 0 },
    size: { width: 400, height: 300 },
    zIndex: -1,
    activeVersionId: null,
    status: 'ready',
    data: { color: '#d584b8', description: '第一集出场', node_keys: ['asset-1'], workflow_group: 'character', ui: {} },
    createdAt: timestamp,
    updatedAt: timestamp,
  }

  const result = buildWorkflowGroupLayout([
    makeAssetNode(1, AssetTypeEnum.PERSON, '苏武'),
    customMember,
    customSection,
    existingCharacterSection,
    makeShotNode(10, 1),
  ], { timestamp })

  expect(result.positions[customMember.key]).toBeUndefined()
  const characterSection = result.sections.find(item => workflowGroupKeyOfSection(item) === 'character')!
  expect(characterSection.title).toBe('核心主角团')
  expect(characterSection.data.color).toBe('#d584b8')
  expect(characterSection.data.description).toBe('第一集出场')
  expect(characterSection.data.node_keys).toEqual(['asset-1'])
})

it('absorbs newly added assets and shots into existing workflow groups and shifts lower stacked groups to prevent overlap', () => {
  const baseNodes: WorkbenchNode[] = [
    makeChapterNode(),
    makeAssetNode(1, AssetTypeEnum.PERSON, '苏武'),
    makeAssetNode(2, AssetTypeEnum.PERSON, '凌清寒'),
    makeAssetNode(3, AssetTypeEnum.PERSON, '林月儿'),
    makeAssetNode(4, AssetTypeEnum.SCENE, '内殿'),
    makeShotNode(10, 1),
  ]
  const initial = buildWorkflowGroupLayout(baseNodes, { timestamp })
  const positionedBase = [
    ...baseNodes.map(node => ({ ...node, position: initial.positions[node.key] ?? node.position })),
    ...initial.sections,
  ]
  const initialSceneY = initial.sections.find(s => workflowGroupKeyOfSection(s) === 'scene')!.position.y
  const initialShotPos = { ...initial.sections.find(s => workflowGroupKeyOfSection(s) === 'shot')!.position }

  const newCharacter = makeAssetNode(5, AssetTypeEnum.PERSON, '新角色')
  const newProp = makeAssetNode(6, AssetTypeEnum.ITEM, '新道具')
  const newShot = makeShotNode(11, 2)

  const absorbed = absorbNodesIntoWorkflowGroups(
    [...positionedBase, newCharacter, newProp, newShot],
    new Set([newCharacter.key, newProp.key, newShot.key]),
    { timestamp },
  )!

  expect(absorbed).not.toBeNull()
  expect(absorbed.sections.map(workflowGroupKeyOfSection)).toEqual(['character', 'scene', 'item', 'shot'])
  const characterSection = absorbed.sections.find(s => workflowGroupKeyOfSection(s) === 'character')!
  const sceneSection = absorbed.sections.find(s => workflowGroupKeyOfSection(s) === 'scene')!
  const itemSection = absorbed.sections.find(s => workflowGroupKeyOfSection(s) === 'item')!
  const shotSection = absorbed.sections.find(s => workflowGroupKeyOfSection(s) === 'shot')!

  // 4th character wraps to row 2, expanding characterSection and pushing sceneSection + itemSection downward
  expect(characterSection.data.node_keys).toContain('asset-5')
  expect(sceneSection.position.y).toBeGreaterThan(initialSceneY)
  expect(sceneSection.position.y - (characterSection.position.y + characterSection.size!.height)).toBe(WORKFLOW_SECTION_GAP_Y)
  expect(itemSection.data.node_keys).toEqual(['asset-6'])
  expect(itemSection.position.y - (sceneSection.position.y + sceneSection.size!.height)).toBe(WORKFLOW_SECTION_GAP_Y)
  expect(shotSection.position).toEqual(initialShotPos)
  expect(shotSection.data.node_keys).toEqual(['shot-10', 'shot-11'])
})
