import { computed, markRaw, onBeforeUnmount, ref, watch } from 'vue'
import { api, sleep } from '@/api'
import { tr } from '@/i18n'
import { notice } from '@/shared/notice'
import { toGroupedWorkbenchOption } from '@/shared/groupedModelOptions'
import { videoReferenceMentionSyntax } from '@/shared/scenePromptReferences'
import type { Asset, Scene } from '@/types'
import {
  disambiguateMaterialMentionNames,
  materialMentionAssetCategory,
  type MaterialMention,
  type MaterialMentionOption,
} from '../components/materialMentionTypes'
import MediaGenerationModelSelector from '../components/MediaGenerationModelSelector.vue'
import { assetForWorkbenchNode, assetSelectedImageCandidates } from '../config/assetConfig'
import { isAbortError } from '../execution/workbenchAsync'
import { sceneReferenceFromNode } from '../graph/sceneReferenceMediaSync'
import { registerWorkbenchPromptAction } from '../prompt/promptActionRegistry'
import { isStoryboardSheetNode, promptEditorFromData } from '../prompt/promptEditor'
import type { useWorkbenchStore } from '../store/workbenchStore'
import type { WorkbenchNode } from '../types/workbenchTypes'

type WorkbenchStore = ReturnType<typeof useWorkbenchStore>

interface SheetMetadata {
  task_id?: string
  status?: string
  image_url?: string
  previous_image_url?: string
}

export function useStoryboardSheetPromptEditor(
  nodeId: string,
  data: () => Record<string, unknown>,
  store: WorkbenchStore,
) {
  const prompt = ref('')
  const baselinePrompt = ref('')
  const revision = ref('')
  const modelConfigId = ref<number | null>(null)
  const loadingHistory = ref(false)
  const submitting = ref(false)
  const busy = ref(false)
  const failed = ref(false)
  const sheetError = ref('')
  const failedEditTaskId = ref('')
  const historyOpen = ref(false)
  let loadedSceneId = 0
  let controller: AbortController | null = null

  const sheetNode = computed(() => isStoryboardSheetNode({ kind: 'image_media', data: data() }))
  const sheetSceneId = computed(() => Number(data().scene_id) || 0)
  const sheetScene = computed<Scene | null>(() => (
    sheetSceneId.value ? store.scenes.find(item => item.id === sheetSceneId.value) ?? null : null
  ))
  const sheetMeta = computed<SheetMetadata | undefined>(() => (
    sheetScene.value?.metadata?.storyboard_sheet as SheetMetadata | undefined
  ))
  const promptEditorConfig = computed(() => (
    sheetNode.value && sheetScene.value ? promptEditorFromData(data().prompt_editor) : null
  ))
  const promptEditorOpen = computed(() => (
    data().prompt_editor_open === true && Boolean(promptEditorConfig.value)
  ))
  const imageModelOptions = computed(() => (
    store.imageModelOptions.map(model => toGroupedWorkbenchOption(model))
  ))
  const selectedModelId = computed(() => {
    const configured = modelConfigId.value
    if (configured && store.imageModelOptions.some(model => model.config_id === configured))
      return configured
    return store.imageModelOptions[0]?.config_id ?? null
  })
  const promptEdited = computed(() => {
    const current = prompt.value.trim()
    return Boolean(current) && current !== baselinePrompt.value
  })

  function mentionFromSourceNode(source: WorkbenchNode): MaterialMentionOption | null {
    if (source.key === nodeId || isStoryboardSheetNode(source)) return null
    if (source.kind === 'video_media' || source.kind === 'video_result' || source.kind === 'shot'
      || source.kind === 'audio_media' || source.kind === 'audio_reference') {
      return null
    }
    if (source.kind === 'asset') {
      const asset = assetForWorkbenchNode(source)
      const candidate = asset ? assetSelectedImageCandidates(asset).at(0) : undefined
      const previewUrl = candidate?.previewUrl || candidate?.thumbnailUrl || candidate?.url || asset?.main_image || ''
      const name = source.title.trim() || asset?.canonical_name || source.key
      return {
        nodeKey: source.key,
        name,
        sourceName: name,
        prompt: asset?.description || asset?.base_traits || '',
        previewUrl,
        hasImage: Boolean(previewUrl),
        mediaKind: previewUrl ? 'image' : 'text',
        assetCategory: materialMentionAssetCategory((source.data.asset as Asset | undefined)?.asset_type),
      }
    }
    if (source.kind === 'digital_human') {
      const previewUrl = (source.data.resource as { image_url?: string } | undefined)?.image_url || ''
      const name = source.title.trim() || source.key
      return {
        nodeKey: source.key,
        name,
        sourceName: name,
        prompt: '',
        previewUrl,
        hasImage: Boolean(previewUrl),
        mediaKind: previewUrl ? 'image' : 'text',
        assetCategory: 'person',
      }
    }
    if (source.kind === 'image_media') {
      const reference = sceneReferenceFromNode(source, store.videos)
      const previewUrl = typeof source.data.url === 'string' ? source.data.url : ''
      const syntax = typeof source.data.reference_syntax === 'string' && source.data.reference_syntax
        ? source.data.reference_syntax
        : reference ? videoReferenceMentionSyntax(reference) : undefined
      const name = source.title.trim() || source.key
      return {
        nodeKey: source.key,
        ...(syntax ? { syntax } : {}),
        name,
        sourceName: name,
        prompt: '',
        previewUrl,
        hasImage: Boolean(previewUrl),
        mediaKind: 'image',
      }
    }
    return null
  }

  const connectedReferenceEdges = computed(() => {
    const sceneId = sheetSceneId.value
    if (!sceneId) return []
    const shotKey = `shot-${sceneId}`
    const seenSources = new Set<string>()
    return store.edges
      .filter(edge => edge.type === 'asset_reference' && (edge.target === nodeId || edge.target === shotKey))
      .sort((left, right) => {
        if (left.target !== right.target) return left.target === nodeId ? -1 : 1
        return left.orderIndex - right.orderIndex || left.id - right.id
      })
      .filter((edge) => {
        if (seenSources.has(edge.source)) return false
        seenSources.add(edge.source)
        return true
      })
  })

  const sheetMentions = computed<MaterialMention[]>(() => {
    const connected = disambiguateMaterialMentionNames(connectedReferenceEdges.value.flatMap((edge) => {
      const source = store.nodeByKey(edge.source)
      if (!source) return []
      const option = mentionFromSourceNode(source)
      if (!option) return []
      return [{
        ...option,
        edgeKey: `${edge.key}:${option.mentionKey || option.name}`,
        ...(edge.target === nodeId ? { connectionKey: edge.key } : {}),
        mode: option.hasImage ? 'reference_image' as const : 'prompt_injection' as const,
      }]
    }))
    const connectedNames = new Set(connected.map(item => item.name.toLocaleLowerCase()))
    const mentionedNames = new Set(
      Array.from(prompt.value.matchAll(/@\{([^}]+)\}/g), match => match[1]?.trim().toLocaleLowerCase()).filter(Boolean),
    )
    const fallbackAssets = store.assets.flatMap((asset) => {
      const name = asset.canonical_name.trim()
      if (!name || connectedNames.has(name.toLocaleLowerCase()) || !mentionedNames.has(name.toLocaleLowerCase()))
        return []
      const candidate = assetSelectedImageCandidates(asset).at(0)
      const previewUrl = candidate?.previewUrl || candidate?.thumbnailUrl || candidate?.url || asset.main_image || ''
      return [{
        nodeKey: `asset-${asset.id}`,
        edgeKey: `scene-asset-${asset.id}`,
        name,
        sourceName: name,
        prompt: asset.description || asset.base_traits || '',
        previewUrl,
        hasImage: Boolean(previewUrl),
        mediaKind: (previewUrl ? 'image' : 'text') as 'image' | 'text',
        assetCategory: materialMentionAssetCategory(asset.asset_type),
        mode: (previewUrl ? 'reference_image' : 'prompt_injection') as 'reference_image' | 'prompt_injection',
      }]
    })
    return [...connected, ...fallbackAssets]
  })

  const sheetMaterials = computed<MaterialMentionOption[]>(() => {
    const connected = disambiguateMaterialMentionNames(connectedReferenceEdges.value.flatMap((edge) => {
      const source = store.nodeByKey(edge.source)
      const option = source ? mentionFromSourceNode(source) : null
      return option ? [option] : []
    }))
    const existingNames = new Set(connected.map(item => item.name.toLocaleLowerCase()))
    const projectAssets = store.assets.flatMap((asset) => {
      const name = asset.canonical_name.trim()
      if (!name || existingNames.has(name.toLocaleLowerCase())) return []
      const candidate = assetSelectedImageCandidates(asset).at(0)
      const previewUrl = candidate?.previewUrl || candidate?.thumbnailUrl || candidate?.url || asset.main_image || ''
      return [{
        nodeKey: `asset-${asset.id}`,
        name,
        sourceName: name,
        prompt: asset.description || asset.base_traits || '',
        previewUrl,
        hasImage: Boolean(previewUrl),
        mediaKind: (previewUrl ? 'image' : 'text') as 'image' | 'text',
        assetCategory: materialMentionAssetCategory(asset.asset_type),
      }]
    })
    return [...connected, ...projectAssets]
  })

  function addSheetMaterial(_material: MaterialMentionOption, nextPrompt: string) {
    prompt.value = nextPrompt
  }

  function applyUpdatedScene(updated: Scene) {
    const index = store.scenes.findIndex(item => item.id === updated.id)
    if (index >= 0) {
      store.scenes[index] = updated
      store.rebuildGraph()
    }
    void refreshHistory(true)
  }

  function rememberSheetTask(sceneId: number, taskId: string) {
    const current = store.scenes.find(item => item.id === sceneId)
    if (!current) return
    const sheet = current.metadata?.storyboard_sheet as Record<string, unknown> | undefined
    current.metadata = { ...current.metadata, storyboard_sheet: { ...sheet, task_id: taskId, status: 'pending' } }
  }

  async function refreshHistory(syncPrompt = false) {
    const scene = sheetScene.value
    if (!scene || !sheetNode.value) return null
    loadingHistory.value = true
    try {
      const history = (await api.storyboardSheetHistory(scene.id)).data
      revision.value = history.revision || ''
      if (history.model_config_id && (!modelConfigId.value || syncPrompt))
        modelConfigId.value = history.model_config_id
      const nextBaseline = (history.current_prompt || '').trim()
      const dirty = Boolean(prompt.value.trim()) && prompt.value.trim() !== baselinePrompt.value
      if (syncPrompt || !dirty) {
        prompt.value = history.current_prompt || ''
      }
      baselinePrompt.value = nextBaseline
      loadedSceneId = scene.id
      return history
    } catch (error) {
      if (!isAbortError(error)) notice.error((error as Error).message)
      return null
    } finally {
      loadingHistory.value = false
    }
  }

  async function follow(sceneId: number, taskId: string) {
    if (busy.value) return
    const current = new AbortController()
    controller?.abort()
    controller = current
    busy.value = true
    failed.value = false
    sheetError.value = ''
    failedEditTaskId.value = ''
    try {
      for (;;) {
        const task = (await api.task(taskId, current.signal)).data
        if (!modelConfigId.value && task.request_params?.model_config_id) {
          const parsed = Number(task.request_params.model_config_id)
          if (Number.isFinite(parsed)) modelConfigId.value = parsed
        }
        if ([3, 4, 5].includes(task.status)) {
          if (task.status !== 3) {
            failed.value = true
            if (task.request_params?.operation === 'storyboard_sheet_edit')
              failedEditTaskId.value = task.id
            const detail = (task.error_message || '').trim()
            const msg = detail || tr('故事版未完成，可重新生成。')
            sheetError.value = msg
            throw new Error(msg)
          }
          const updated = (await api.scene(sceneId)).data
          if (!task.response_data?.saved) {
            notice.info(tr('新版线稿已保留，请在历史中查看并选择是否使用'))
            break
          }
          failed.value = false
          sheetError.value = ''
          applyUpdatedScene(updated)
          break
        }
        await sleep(1500, current.signal)
        if (current.signal.aborted) return
      }
    } catch (error) {
      if (!current.signal.aborted && !isAbortError(error))
        notice.error((error as Error).message)
    } finally {
      if (controller === current) busy.value = false
    }
  }

  function directExtraReferenceUrls() {
    const urls: string[] = []
    for (const edge of connectedReferenceEdges.value) {
      if (edge.target !== nodeId) continue
      const source = store.nodeByKey(edge.source)
      if (!source || (source.kind !== 'image_media' && source.kind !== 'digital_human')) continue
      const raw = source.kind === 'digital_human'
        ? (source.data.resource as { image_url?: string } | undefined)?.image_url
        : (typeof source.data.storage_ref === 'string' && source.data.storage_ref) || (typeof source.data.url === 'string' ? source.data.url : '')
      if (raw && !urls.includes(raw)) urls.push(raw)
    }
    return urls
  }

  async function submit() {
    const scene = sheetScene.value
    const modelId = selectedModelId.value
    if (!scene || !modelId || busy.value || submitting.value) return
    const restart = failed.value
    const retryEdit = failedEditTaskId.value
    submitting.value = true
    failed.value = false
    sheetError.value = ''
    try {
      let taskId: string
      if (restart && retryEdit) {
        await api.retryTask(retryEdit)
        taskId = retryEdit
      } else if (promptEdited.value) {
        if (!revision.value) {
          const history = await refreshHistory(false)
          if (!history?.revision) throw new Error(tr('无法获取线稿版本，请稍后重试'))
        }
        const extraUrls = directExtraReferenceUrls()
        const task = (await api.editStoryboardSheet(scene.id, {
          instruction: prompt.value.trim(),
          expected_revision: revision.value,
          model_config_id: modelId,
          ...(extraUrls.length ? { extra_reference_urls: extraUrls } : {}),
        })).data
        taskId = task.id
      } else {
        const task = (await api.generateStoryboardSheet(scene.id, modelId, restart)).data
        taskId = task.id
      }
      rememberSheetTask(scene.id, taskId)
      await follow(scene.id, taskId)
    } catch (error) {
      failed.value = true
      if (!isAbortError(error)) {
        const msg = (error as Error).message || tr('故事版未完成，可重新生成。')
        sheetError.value = msg
        notice.error(msg)
      }
      // Refresh revision silently so immediate retries after a 409 conflict use the latest revision.
      void refreshHistory(false)
    } finally {
      submitting.value = false
    }
  }

  if (sheetNode.value) {
    registerWorkbenchPromptAction(nodeId, {
      id: 'storyboard-sheet-regenerate',
      get label() {
        return failed.value ? tr('重置并重试') : promptEdited.value ? tr('按提示词重绘线稿') : tr('重新生成线稿')
      },
      get busyLabel() { return tr('生成中') },
      enabled: computed(() => Boolean(sheetScene.value && selectedModelId.value && !busy.value && !submitting.value && !loadingHistory.value)),
      busy: computed(() => busy.value || submitting.value),
      controls: [
        {
          id: 'storyboard-sheet-model',
          component: markRaw(MediaGenerationModelSelector),
          props: computed(() => ({
            options: imageModelOptions.value,
            get label() { return tr('生图模型') },
          })),
          modelValue: selectedModelId,
          updateModelValue(value) {
            const next = Number(value)
            if (Number.isFinite(next)) modelConfigId.value = next
          },
        },
      ],
      run: submit,
    })
  }

  watch(() => [promptEditorOpen.value, sheetSceneId.value, sheetMeta.value?.image_url, sheetMeta.value?.task_id] as const, ([open, sceneId, , taskId]) => {
    if (!sheetNode.value || !sceneId) return
    if (open) {
      const switched = loadedSceneId !== sceneId
      void refreshHistory(switched)
    }
    const status = sheetMeta.value?.status
    if (status === 'completed') {
      controller?.abort()
      busy.value = false
      failed.value = false
      sheetError.value = ''
      failedEditTaskId.value = ''
      return
    }
    if (open && taskId && status !== 'completed') {
      void follow(sceneId, taskId)
    }
  }, { immediate: true })

  onBeforeUnmount(() => controller?.abort())

  return {
    prompt,
    sheetError,
    historyOpen,
    sheetScene,
    promptEditorConfig,
    promptEditorOpen,
    sheetMaterials,
    sheetMentions,
    addSheetMaterial,
    applyUpdatedScene,
  }
}
