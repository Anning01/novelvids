import type { InjectionKey } from 'vue'
import { tr } from '@/i18n'
import { SHEET_ID } from '@/shared/storyboardSheetReference'
import { isAutoSceneReferenceNode } from '../graph/sceneReferenceMediaSync'
import type { WorkbenchNode, WorkbenchPromptEditor } from '../types/workbenchTypes'

export interface WorkbenchPromptEditorController {
  close: (nodeKey: string) => void
  focusReference: (nodeKey: string) => void
  removeReference: (edgeKey: string) => void
}

export const workbenchPromptEditorKey: InjectionKey<WorkbenchPromptEditorController> = Symbol('workbench-prompt-editor')

function record(value: unknown): Record<string, unknown> {
  return value && typeof value === 'object' && !Array.isArray(value)
    ? value as Record<string, unknown>
    : {}
}

function assetType(node: WorkbenchNode) {
  const value = node.data.asset_type ?? node.data.assetType
  return typeof value === 'string' ? value : ''
}

export function isStoryboardSheetNode(node: Pick<WorkbenchNode, 'kind' | 'data'>): boolean {
  return node.kind === 'image_media'
    && isAutoSceneReferenceNode(node)
    && node.data.mention_url === SHEET_ID
}

export function promptEditorForNode(
  node: WorkbenchNode,
  editors: readonly WorkbenchPromptEditor[],
): WorkbenchPromptEditor | null {
  if (isStoryboardSheetNode(node)) {
    return {
      editorKey: 'storyboard_sheet_prompt',
      nodeKind: 'image_media',
      fieldKey: 'instruction',
      label: tr('逐镜线稿故事版'),
      placeholder: tr('查看当前线稿提示词，或输入需要调整的画面、构图、站位与风格要求'),
      hint: '',
      allowedAssetTypes: null,
      excludedAssetTypes: null,
      referenceLimits: { image: 9, video: 0, audio: 0 },
      allowPromptInjection: false,
    }
  }
  const editor = editors.find((candidate) => {
    if (candidate.nodeKind !== node.kind)
      return false
    if (candidate.nodeKind !== 'asset')
      return true
    const currentAssetType = assetType(node)
    if (candidate.allowedAssetTypes && !candidate.allowedAssetTypes.includes(currentAssetType))
      return false
    return !candidate.excludedAssetTypes?.includes(currentAssetType)
  })
  return editor ?? null
}

export function promptEditorFromData(value: unknown): WorkbenchPromptEditor | null {
  const editor = record(value)
  if (typeof editor.editorKey !== 'string'
    || (editor.nodeKind !== 'asset' && editor.nodeKind !== 'shot' && editor.nodeKind !== 'image_media')
    || typeof editor.fieldKey !== 'string'
    || typeof editor.label !== 'string') {
    return null
  }
  return editor as unknown as WorkbenchPromptEditor
}
