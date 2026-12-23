<script setup lang="ts">
import { tr } from '@/i18n'

import type { NodeProps } from '@vue-flow/core'
import type { MaterialMention, MaterialMentionOption } from '../components/materialMentionTypes'
import type { ImageAnnotation, WorkbenchNode } from '../types/workbenchTypes'
import { CheckCircle2, CircleAlert, Download, ImageUp, Layers3, Library, LoaderCircle, Maximize2, Minimize2, Pencil, Plus, Trash2, X } from 'lucide-vue-next'
import { computed, inject, markRaw, nextTick, ref, watch } from 'vue'
import type { Asset, DigitalHuman, ImageGenerationModel } from '@/types'
import { AssetTypeEnum, TaskStatusEnum } from '@/types'
import { downloadFile } from '@/shared/downloadFile'
import { notice } from '@/shared/notice'
import { imageReferenceCount } from '@/shared/assetImageDependencies'
import { estimateAssetImageCost } from '@/shared/modelPricing'
import AssetDefaultImage from '../components/AssetDefaultImage.vue'
import ImageGenerationParameterPanel, { type ImageGenerationParameters } from '@/components/ImageGenerationParameterPanel.vue'
import ImageAnnotationDialog from '../components/ImageAnnotationDialog.vue'
import DigitalHumanGenerationControl from '../components/DigitalHumanGenerationControl.vue'
import MediaGenerationModelSelector from '../components/MediaGenerationModelSelector.vue'
import WorkbenchNodeFrame from '../components/WorkbenchNodeFrame.vue'
import MediaLibraryPicker from '../components/MediaLibraryPicker.vue'
import WorkbenchPromptEditorPanel from '../components/WorkbenchPromptEditorPanel.vue'
import WorkbenchSelect from '../components/WorkbenchSelect.vue'
import ProjectAssetPicker from '../components/ProjectAssetPicker.vue'
import type { ReusableAssetChoice } from '../components/reusableAsset'
import { assetTypeIconFor, assetTypePresentationOptions, editableAssetTypeOptions } from '../components/assetTypePresentation'
import { disambiguateMaterialMentionNames, materialMentionAssetCategory } from '../components/materialMentionTypes'
import {
  assetImageMediaMetadata,
  assetImageCandidates,
  assetSelectedImageCandidates,
  assetVariantView,
  assetForWorkbenchNode,
  assetNodeKey,
  isReusableAssetPlaceholder,
  normalizeAssetConfig,
  imageGenerationParameters,
  patchAssetImageMediaMetadata,
  patchAssetWorkbenchConfig,
  type AssetWorkbenchConfig,
} from '../config/assetConfig'
import { rememberImageSettings } from '../config/generationPreferences'
import { registerWorkbenchPromptAction } from '../prompt/promptActionRegistry'
import { registerWorkbenchNodeRun } from '../run/nodeRunRegistry'
import { promptEditorFromData, workbenchPromptEditorKey } from '../prompt/promptEditor'
import { containedAspectRatioSize, mediaAspectRatioCss } from '../graph/mediaAspectRatio'
import { useWorkbenchStore } from '../store/workbenchStore'
import { toGroupedWorkbenchOption } from '@/shared/groupedModelOptions'

const props = defineProps<NodeProps>()
const store = useWorkbenchStore()
const promptEditor = inject(workbenchPromptEditorKey, null)
const asset = computed(() => props.data.asset as Asset)
const projectDefaults = computed(() => props.data.project_defaults as { aspectRatio?: string } | undefined)
const assetType = ref<AssetTypeEnum>(AssetTypeEnum.PERSON)
const assetTypeExplicit = ref(true)
const nickname = ref('')
const description = ref('')
const prompt = ref('')
const config = ref<AssetWorkbenchConfig>(normalizeAssetConfig(asset.value, projectDefaults.value))
const imageModels = computed(() => (props.data.imageModelOptions as ImageGenerationModel[] | undefined) || [])
const imageModelOptions = computed(() => imageModels.value.map(model => toGroupedWorkbenchOption(model)))
const selectedImageModel = computed(() => imageModels.value.find(model => model.config_id === config.value.modelConfigId) ?? imageModels.value[0] ?? null)
const saving = ref(false)
const changingMainImage = ref(false)
const uploadingImage = ref(false)
const downloadingImage = ref(false)
const downloadingGalleryImageKey = ref('')
const annotationOpen = ref(false)
const imageGalleryExpanded = ref(false)
const loadedImageWidth = ref(0)
const loadedImageHeight = ref(0)
const loadedGalleryImageSizes = ref<Record<string, { width: number; height: number }>>({})
const digitalHumanPickerOpen = ref(false)
const imageFileInput = ref<HTMLInputElement | null>(null)
const variantToolbarOpen = ref(false)
const reusableAssetPickerOpen = ref(false)
const selectedVariantId = computed(() => typeof props.data.variant_id === 'number' ? props.data.variant_id : undefined)
const selectedVariantValue = computed(() => selectedVariantId.value === undefined ? 'base' : String(selectedVariantId.value))
const selectedVariant = computed(() => asset.value.variants?.find(item => item.id === selectedVariantId.value))
const activeAsset = computed(() => assetVariantView(asset.value, selectedVariantId.value))
const addingVariant = ref(false)
const variantName = ref('')
const creatingVariant = ref(false)
const reusablePlaceholder = computed(() => isReusableAssetPlaceholder(asset.value))

watch(activeAsset, value => {
  assetType.value = value.asset_type
  const media = assetImageMediaMetadata(value)
  assetTypeExplicit.value = media.source !== 'upload' || media.assetTypeExplicit === true
  nickname.value = value.canonical_name
  description.value = value.description || ''
  prompt.value = value.base_traits || ''
  config.value = normalizeAssetConfig(value, projectDefaults.value)
}, { immediate: true })

watch(() => projectDefaults.value?.aspectRatio, (aspectRatio, previous) => {
  const oldDefaults = normalizeAssetConfig(activeAsset.value, { aspectRatio: previous })
  if (config.value.aspectRatio === oldDefaults.aspectRatio) {
    config.value.aspectRatio = normalizeAssetConfig(activeAsset.value, { aspectRatio }).aspectRatio
  }
})

const generation = computed(() => store.assetGenerations[props.id])
const busy = computed(() => Boolean(generation.value))
const generationLabel = computed(() => {
  const run = generation.value
  if (!run?.taskId) return tr('正在提交生成请求')
  if (run.status === TaskStatusEnum.QUEUED || run.status === TaskStatusEnum.PENDING) return tr('排队中')
  if (run.status === TaskStatusEnum.PROCESSING) return tr('图片生成中')
  return tr('更新中')
})
const generationError = computed(() => store.assetGenerationErrors[props.id])
const promptEditorConfig = computed(() => promptEditorFromData(props.data.prompt_editor))
const promptEditorOpen = computed(() => props.data.prompt_editor_open === true && Boolean(promptEditorConfig.value))
const imageMetadata = computed(() => assetImageMediaMetadata(activeAsset.value))
watch([() => asset.value.id, selectedVariantValue, () => activeAsset.value.main_image], () => {
  loadedImageWidth.value = 0
  loadedImageHeight.value = 0
  loadedGalleryImageSizes.value = {}
  imageGalleryExpanded.value = false
  annotationOpen.value = false
})
const assetName = computed(() => nickname.value.trim() || asset.value.canonical_name)
const nodeTitle = computed(() => selectedVariant.value ? `${assetName.value}#${selectedVariant.value.name}` : assetName.value)
const titleValue = computed({ get: () => nodeTitle.value, set: (value: string) => { if (selectedVariantId.value === undefined) nickname.value = value } })
const persistedAssetImages = computed(() => assetImageCandidates({ ...activeAsset.value, variants: [] }))
const selectedDigitalHumanImage = computed(() => {
  if (selectedVariantId.value !== undefined) return null
  const url = config.value.digitalHumanPreviewUrl
  if (!url) return null
  const persisted = persistedAssetImages.value.find(image => image.url === url)
  return persisted || {
    key: `digital-human:${config.value.digitalHumanAssetId || url}`,
    url,
    isMain: url === asset.value.main_image,
    displayIndex: persistedAssetImages.value.length,
    get label() { return tr('数字人') },
    source: 'digital_human' as const,
    thumbnailUrl: undefined,
    previewUrl: undefined,
  }
})
const assetImages = computed(() => {
  const human = selectedDigitalHumanImage.value
  const values = human && !persistedAssetImages.value.some(image => image.url === human.url)
    ? [...persistedAssetImages.value, human]
    : persistedAssetImages.value
  return values.map((image, displayIndex) => ({
    ...image,
    displayIndex,
    isMain: image.url === activeAsset.value.main_image,
  }))
})
const primaryImage = computed(() => (
  assetImages.value.find(image => image.isMain)
  || assetImages.value[0]
  || null
))
const hasImagePreview = computed(() => Boolean(activeAsset.value.main_image))
const hasMultipleImages = computed(() => assetImages.value.length > 1)
watch(hasMultipleImages, multiple => {
  if (!multiple) imageGalleryExpanded.value = false
})
const stackedAssetImages = computed(() => assetImages.value.filter(image => image.key !== primaryImage.value?.key))
const galleryImages = computed(() => primaryImage.value ? [primaryImage.value, ...stackedAssetImages.value] : [])
const assetImageStackDepth = computed(() => stackedAssetImages.value.length)
const primaryImageSize = computed(() => {
  const width = loadedImageWidth.value || imageMetadata.value.width || 0
  const height = loadedImageHeight.value || imageMetadata.value.height || 0
  return width > 0 && height > 0 ? { width, height } : null
})
const primaryPreviewRatio = computed(() => {
  const size = primaryImageSize.value
  // Reserve a portrait slot while the original loads. Later dimensions can only shrink it.
  return size && size.width / size.height >= 9 / 16 ? `${size.width}:${size.height}` : '9:16'
})
const assetImageStageStyle = computed(() => {
  const stackOffset = assetImageStackDepth.value * 4
  return {
    aspectRatio: mediaAspectRatioCss(primaryPreviewRatio.value),
    marginRight: stackOffset ? `${stackOffset}px` : undefined,
  }
})
const showDefaultVisualImage = computed(() => !hasImagePreview.value)
const defaultVisualImageStyle = computed(() => ({
  aspectRatio: mediaAspectRatioCss(config.value.aspectRatio),
}))
const annotations = computed(() => imageMetadata.value.annotations || [])
const imagePixelSize = computed(() => primaryImageSize.value
  ? `${Math.round(primaryImageSize.value.width)} × ${Math.round(primaryImageSize.value.height)}`
  : '')
function assetImageAspectRatio(image: { key: string; url: string } | null | undefined) {
  if (!image) return config.value.aspectRatio
  const loaded = loadedGalleryImageSizes.value[image.key]
  if (loaded?.width && loaded.height) return `${loaded.width}:${loaded.height}`
  if (image.key === primaryImage.value?.key && primaryImageSize.value)
    return `${primaryImageSize.value.width}:${primaryImageSize.value.height}`
  return config.value.aspectRatio
}
const imageDownloadFilename = computed(() => {
  const extension = imageMetadata.value.mimeType?.includes('webp')
    ? 'webp'
    : imageMetadata.value.mimeType?.includes('jpeg')
      ? 'jpg'
      : activeAsset.value.main_image?.match(/\.([a-z0-9]{2,5})(?:[?#]|$)/i)?.[1]?.toLowerCase() || 'png'
  const safeName = [nickname.value.trim() || asset.value.canonical_name || `asset-${asset.value.id}`, selectedVariant.value?.name].filter(Boolean).join(' · ')
    .replace(/[\\/:*?"<>|]+/g, '-')
  return `${safeName}.${extension}`
})
const assetTypeLabel = computed(() => assetTypePresentationOptions.find(option => option.value === String(assetType.value))?.label || tr('资产'))
const variantOptions = computed(() => [
  { value: 'base', get label() { return tr('基础形态') } },
  ...(asset.value.variants || []).map(variant => ({
    value: String(variant.id),
    label: tr('{p0} · {p1} 图', { p0: variant.name, p1: variant.images.length }),
  })),
])
const referenceEdges = computed(() => store.edges
  .filter(edge => edge.type === 'asset_reference' && edge.target === props.id)
  .sort((left, right) => left.orderIndex - right.orderIndex || left.id - right.id))
function assetReferencePreview(node: WorkbenchNode) {
  if (node.kind === 'asset') {
    const referenceAsset = assetForWorkbenchNode(node)
    const image = referenceAsset
      ? assetSelectedImageCandidates(referenceAsset).at(0)
      : undefined
    return image?.previewUrl || image?.thumbnailUrl || image?.url || ''
  }
  if (node.kind === 'digital_human') return (node.data.resource as { image_url?: string } | undefined)?.image_url || ''
  return typeof node.data.url === 'string' ? node.data.url : ''
}
const materialOptions = computed<MaterialMentionOption[]>(() => disambiguateMaterialMentionNames(
  referenceEdges.value.flatMap((edge) => {
    const source = store.nodeByKey(edge.source)
    if (!source) return []
    const previewUrl = assetReferencePreview(source)
    const base = {
      nodeKey: source.key,
      name: source.title.trim() || source.key,
      sourceName: source.title.trim() || source.key,
      prompt: '',
      previewUrl,
      hasImage: Boolean(previewUrl),
      mediaKind: 'image' as const,
      assetCategory: source.kind === 'asset'
        ? materialMentionAssetCategory((source.data.asset as Asset | undefined)?.asset_type)
        : source.kind === 'digital_human' ? 'person' as const : undefined,
    }
    if (source.kind !== 'asset') return [base]
    const selectedImages = assetSelectedImageCandidates(assetForWorkbenchNode(source)!)
    if (selectedImages.length <= 1) return [base]
    return selectedImages.map(image => ({
      ...base,
      mentionKey: `${source.key}:image:${image.displayIndex}`,
      name: tr('{p0}-图{p1}', { p0: base.name, p1: image.displayIndex + 1 }),
      previewUrl: image.previewUrl || image.thumbnailUrl || image.url,
      hasImage: true,
    }))
  }),
))
const materialMentions = computed<MaterialMention[]>(() => {
  return referenceEdges.value.flatMap((edge) => {
    return materialOptions.value
      .filter(option => option.nodeKey === edge.source)
      .map((option, index) => ({
        ...option,
        edgeKey: `${edge.key}:${option.mentionKey || index}`,
        connectionKey: edge.key,
        mode: 'reference_image' as const,
      }))
  })
})
const personAsset = computed(() => assetType.value === AssetTypeEnum.PERSON)
const backendCanGenerate = computed(() => props.data.generate_capability === true)
const generatorSupportsType = computed(() => ![AssetTypeEnum.PRODUCT, AssetTypeEnum.STYLE].includes(assetType.value))
const canGenerate = computed(() => backendCanGenerate.value && generatorSupportsType.value && Boolean(selectedImageModel.value) && !store.busyAssetIds.includes(asset.value.id) && !saving.value)
const assetTypeOptions = editableAssetTypeOptions
const assetTypeValue = computed({
  get: () => imageMetadata.value.source === 'upload' && !assetTypeExplicit.value ? 'image' : String(assetType.value),
  set: (value) => {
    if (value === 'image') {
      assetTypeExplicit.value = false
      void save()
      return
    }
    assetType.value = Number(value) as AssetTypeEnum
    assetTypeExplicit.value = true
    void save()
  },
})
const imageParameterValue = computed<ImageGenerationParameters>({
  get: () => imageGenerationParameters(config.value, selectedImageModel.value?.capabilities),
  set: value => {
    config.value = {
      ...config.value,
      clarity: value.clarity,
      resolution: value.clarity,
      aspectRatio: value.aspectRatio,
      size: value.aspectRatio,
      outputFormat: value.outputFormat,
      format: value.outputFormat.toUpperCase(),
      generationCount: value.generationCount as AssetWorkbenchConfig['generationCount'],
    }
  },
})

function normalizedDraftConfig(): AssetWorkbenchConfig {
  const parameters = imageParameterValue.value
  return {
    ...config.value,
    ...parameters,
    generationCount: parameters.generationCount as AssetWorkbenchConfig['generationCount'],
    modelConfigId: selectedImageModel.value?.config_id ?? null,
    resolution: parameters.clarity,
    size: parameters.aspectRatio,
    format: parameters.outputFormat.toUpperCase(),
    digitalHumanAssetId: personAsset.value ? config.value.digitalHumanAssetId : '',
    digitalHumanPreviewUrl: personAsset.value ? config.value.digitalHumanPreviewUrl : '',
  }
}

function draftAssetPatch(nextConfig: AssetWorkbenchConfig) {
  return {
    asset_type: assetType.value,
    canonical_name: nickname.value.trim() || asset.value.canonical_name,
    description: description.value,
    base_traits: prompt.value,
    metadata: patchAssetImageMediaMetadata(
      patchAssetWorkbenchConfig(activeAsset.value.metadata, nextConfig),
      { assetTypeExplicit: assetTypeExplicit.value },
    ),
  }
}

watch([prompt, nickname, description, assetType, assetTypeExplicit, config], () => {
  store.updateNodeDraft(props.id, {
    prompt_dirty: prompt.value !== (activeAsset.value.base_traits || ''),
    assetCopyDraft: draftAssetPatch(normalizedDraftConfig()),
  })
}, { deep: true })

async function save() {
  saving.value = true
  try {
    const nextConfig = normalizedDraftConfig()
    config.value = nextConfig
    if (selectedVariantId.value !== undefined) {
      await store.saveAssetVariant(asset.value.id, selectedVariantId.value, {
        description: description.value, base_traits: prompt.value,
        metadata: patchAssetWorkbenchConfig(selectedVariant.value?.metadata, nextConfig),
      })
      return
    }
    await store.saveAsset(asset.value.id, draftAssetPatch(nextConfig))
  } finally {
    saving.value = false
  }
}

async function generate() {
  if (!canGenerate.value) return
  const maxRefs = selectedImageModel.value?.capabilities.max_reference_images
  if (maxRefs !== undefined && maxRefs !== null && generationReferenceCount.value > maxRefs) {
    const errMsg = maxRefs <= 0
      ? tr('当前生图模型不支持参考图片')
      : tr('资产设定图最多支持 {p0} 张参考图片', { p0: maxRefs })
    store.assetGenerationErrors[props.id] = errMsg
    notice.error(errMsg)
    return
  }
  const variantId = selectedVariantId.value
  rememberImageSettings(normalizedDraftConfig())
  await store.generateAsset(asset.value.id, variantId, save)
}

async function createVariant() {
  const nextName = variantName.value.trim()
  if (!nextName || creatingVariant.value) return
  creatingVariant.value = true
  try {
    const created = await store.createAssetVariant(asset.value.id, {
      name: nextName,
      description: description.value,
      base_traits: prompt.value,
      chapter_numbers: [],
      metadata: { workbench: { ...config.value } },
    })
    await focusVariant(String(created.id))
    variantName.value = ''
    addingVariant.value = false
  } finally {
    creatingVariant.value = false
  }
}

async function deleteSelectedVariant() {
  const variantId = selectedVariantId.value
  if (!variantId) return
  await store.deleteAssetVariant(asset.value.id, variantId)
}

async function focusVariant(value: string) {
  const key = assetNodeKey(asset.value.id, value === 'base' ? undefined : Number(value))
  store.selectNode(key)
  await nextTick()
  if (promptEditor) await promptEditor.focusReference(key)
  else store.selectNode(key)
}

const generationReferenceCount = computed(() => {
  const saved = activeAsset.value.metadata?.generation_reference_images
  const connected = store.assetGenerationReferenceImages(asset.value.id, selectedVariantId.value)
  const references = [...(Array.isArray(saved) ? saved.filter((url): url is string => typeof url === 'string') : []), ...connected]
  return imageReferenceCount(asset.value, selectedVariant.value, store.assets, references)
})

registerWorkbenchPromptAction(props.id, {
  id: 'asset-image-generation',
  get label() { return tr('生成资产图片') },
  get busyLabel() { return tr('生成中') },
  enabled: canGenerate,
  busy,
  cost: computed(() => estimateAssetImageCost(
    selectedImageModel.value, imageParameterValue.value, generationReferenceCount.value,
  )),
  costPricing: computed(() => selectedImageModel.value?.pricing),
  controls: [
    {
      id: 'asset-image-generation-model',
      component: markRaw(MediaGenerationModelSelector),
      props: computed(() => ({
        options: imageModelOptions.value,
        get label() { return tr('图片模型') },
      })),
      modelValue: computed(() => selectedImageModel.value?.config_id ?? null),
      updateModelValue(value) {
        const modelConfigId = Number(value)
        if (!Number.isFinite(modelConfigId)) return
        config.value.modelConfigId = modelConfigId
        rememberImageSettings(normalizedDraftConfig())
      },
    },
    {
      id: 'asset-image-generation-parameters',
      component: markRaw(ImageGenerationParameterPanel),
      props: computed(() => ({
        capabilities: selectedImageModel.value?.capabilities,
        compact: true,
      })),
      modelValue: imageParameterValue,
      updateModelValue(value) {
        if (value && typeof value === 'object' && !Array.isArray(value)) {
          imageParameterValue.value = value as ImageGenerationParameters
          rememberImageSettings(normalizedDraftConfig())
        }
      },
    },
    {
      id: 'asset-image-generation-digital-human',
      component: markRaw(DigitalHumanGenerationControl),
      visible: personAsset,
      props: computed(() => ({
        title: config.value.digitalHumanAssetId || tr('选择数字人'),
        previewUrl: config.value.digitalHumanPreviewUrl,
        selected: Boolean(config.value.digitalHumanAssetId),
      })),
      modelValue: computed(() => ({
        assetId: config.value.digitalHumanAssetId,
        previewUrl: config.value.digitalHumanPreviewUrl,
      })),
      updateModelValue() {},
      events: {
        open: () => { digitalHumanPickerOpen.value = true },
        clear: () => { void clearDigitalHuman() },
      },
    },
  ],
  run: generate,
})
registerWorkbenchNodeRun(props.id, { enabled: canGenerate, run: generate })

function handlePromptFocusOut(event: FocusEvent) {
  const panel = event.currentTarget as HTMLElement | null
  const next = event.relatedTarget
  if (next instanceof Node && panel?.contains(next)) return
  const popup = next instanceof Element ? next.closest('.image-parameters__panel') : null
  if (popup && panel?.querySelector('[aria-controls="' + CSS.escape(popup.id) + '"]')) return
  void save()
}

function addMaterialReference(material: MaterialMentionOption, nextPrompt: string) {
  if (!referenceEdges.value.some(edge => edge.source === material.nodeKey)) return
  prompt.value = nextPrompt
}

async function setMainImage(url: string) {
  imageGalleryExpanded.value = false
  if (changingMainImage.value || url === activeAsset.value.main_image) return
  changingMainImage.value = true
  try {
    if (selectedVariantId.value !== undefined) {
      const images = selectedVariant.value?.images || []
      await store.saveAssetVariant(asset.value.id, selectedVariantId.value, { images: [url, ...images.filter(image => image !== url)] })
    } else await store.setAssetMainImage(asset.value.id, url)
  } finally {
    changingMainImage.value = false
  }
}

function imageIsPrimary(image: { url: string }) {
  return image.url === primaryImage.value?.url
}

function imageRoleLabel(image: { key: string; url: string }) {
  if (imageIsPrimary(image)) return tr('主图')
  const referenceIndex = assetImages.value
    .filter(candidate => !imageIsPrimary(candidate))
    .findIndex(candidate => candidate.key === image.key)
  return tr('参考图 {p0}', { p0: Math.max(0, referenceIndex) + 1 })
}

function assetImageStackLayerStyle(image: { key: string; url: string }, layerIndex: number) {
  const xOffset = layerIndex * 4
  return {
    ...containedAspectRatioSize(assetImageAspectRatio(image), primaryPreviewRatio.value),
    transform: `translateX(${xOffset}px)`,
    transformOrigin: 'top left',
    zIndex: -layerIndex,
  }
}

function captureGalleryImageSize(image: { key: string }, event: Event) {
  const element = event.currentTarget as HTMLImageElement
  if (!element.naturalWidth || !element.naturalHeight) return
  loadedGalleryImageSizes.value = {
    ...loadedGalleryImageSizes.value,
    [image.key]: { width: element.naturalWidth, height: element.naturalHeight },
  }
}

async function replaceImage(event: Event) {
  const input = event.currentTarget as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file || uploadingImage.value) return
  uploadingImage.value = true
  try {
    await store.replaceAssetImage(asset.value.id, file, selectedVariantId.value)
  } catch (error) {
    notice.error(error instanceof Error ? error.message : tr('资产图片上传失败'))
  } finally {
    uploadingImage.value = false
  }
}

function captureImageDimensions(event: Event) {
  const image = event.currentTarget as HTMLImageElement
  loadedImageWidth.value = image.naturalWidth
  loadedImageHeight.value = image.naturalHeight
  if (imageMetadata.value.width === image.naturalWidth && imageMetadata.value.height === image.naturalHeight) return
  void store.updateAssetImageMetadata(asset.value.id, {
    width: image.naturalWidth,
    height: image.naturalHeight,
  }, selectedVariantId.value)
}

async function saveAnnotations(next: ImageAnnotation[]) {
  await store.saveAssetImageAnnotations(asset.value.id, next, selectedVariantId.value)
  annotationOpen.value = false
}

async function downloadImage() {
  if (!activeAsset.value.main_image || downloadingImage.value) return
  downloadingImage.value = true
  try {
    await downloadFile(activeAsset.value.main_image, imageDownloadFilename.value)
  } catch (error) {
    notice.error(error instanceof Error ? error.message : tr('资产图片下载失败'))
  } finally {
    downloadingImage.value = false
  }
}

async function downloadGalleryImage(image: { key: string; url: string }) {
  if (downloadingGalleryImageKey.value) return
  downloadingGalleryImageKey.value = image.key
  const extension = image.url.match(/\.([a-z0-9]{2,5})(?:[?#]|$)/i)?.[1]?.toLowerCase() || 'png'
  const safeName = `${assetName.value} · ${imageRoleLabel(image)}`.replace(/[\\/:*?"<>|]+/g, '-')
  try {
    await downloadFile(image.url, `${safeName}.${extension}`)
  } catch (error) {
    notice.error(error instanceof Error ? error.message : tr('图片下载失败'))
  } finally {
    downloadingGalleryImageKey.value = ''
  }
}

async function chooseDigitalHuman(item: DigitalHuman) {
  const previousPreviewUrl = config.value.digitalHumanPreviewUrl
  const wasPrimary = Boolean(previousPreviewUrl && activeAsset.value.main_image === previousPreviewUrl)
  config.value.digitalHumanAssetId = item.asset_id
  config.value.digitalHumanPreviewUrl = item.image_url
  digitalHumanPickerOpen.value = false
  await save()
  if (wasPrimary) await setMainImage(item.image_url)
}

async function clearDigitalHuman() {
  const previousPreviewUrl = config.value.digitalHumanPreviewUrl
  const wasPrimary = Boolean(previousPreviewUrl && activeAsset.value.main_image === previousPreviewUrl)
  const generated = persistedAssetImages.value.find(image => image.url !== previousPreviewUrl)
  config.value.digitalHumanAssetId = ''
  config.value.digitalHumanPreviewUrl = ''
  await save()
  if (wasPrimary) {
    if (generated) await setMainImage(generated.url)
    else if (selectedVariantId.value !== undefined) {
      await store.saveAssetVariant(asset.value.id, selectedVariantId.value, {
        images: (selectedVariant.value?.images || []).filter(image => image !== previousPreviewUrl),
      })
    } else await store.setAssetMainImage(asset.value.id, null)
  }
}

async function chooseReusableAsset(choice: ReusableAssetChoice) {
  try {
    if (choice.scope === 'project') {
      await store.reuseProjectAssetInPlaceholder(asset.value.id, choice.asset)
    } else if ('digitalHuman' in choice) {
      await store.applyPublicDigitalHumanToPlaceholder(asset.value.id, choice.digitalHuman)
    } else {
      await store.applyPublicAssetToPlaceholder(asset.value.id, choice.asset)
    }
  } catch (error) {
    notice.error(error instanceof Error ? error.message : tr('资产复用失败'))
  }
}
</script>

<template>
  <div class="workbench-node-component">
    <WorkbenchNodeFrame
      v-bind="props"
      :data="{
        ...data,
        kind: 'asset',
        title: nodeTitle,
        status: generationError ? 'failed' : busy ? 'running' : 'ready',
        body_flush: hasImagePreview || showDefaultVisualImage,
        body_draggable: true,
        floating_header: hasImagePreview || showDefaultVisualImage,
        borderless_media: hasImagePreview || showDefaultVisualImage,
      }"
    >
      <template #icon>
        <WorkbenchSelect
          class="workbench-node-frame__icon-select"
          :class="{ 'is-placeholder-asset-type': reusablePlaceholder }"
          v-model="assetTypeValue"
          :options="assetTypeOptions"
          :label="tr('资产类型')"
          :placeholder="tr('选择资产类型')"
          :title="tr('选择资产类型')"
          :fallback-icon="assetTypeIconFor(assetTypeValue)"
          :disabled="selectedVariantId !== undefined"
          icon-only
        />
      </template>
      <template #title>
        <input
          class="workbench-node-frame__title-input nodrag"
          v-model="titleValue"
          :disabled="selectedVariantId !== undefined"
          :aria-label="tr('资产昵称')"
          maxlength="80"
          @focusout="save"
          @keydown.enter.prevent="($event.target as HTMLInputElement).blur()"
          @pointerdown.stop
        >
      </template>
      <template v-if="imagePixelSize" #meta>
        <span class="workbench-node-frame__media-size">{{ imagePixelSize }}</span>
      </template>
      <template #toolbar-actions>
        <button
          v-if="reusablePlaceholder"
          type="button"
          :aria-label="tr('选择可复用资产')"
          :title="tr('从公共资产或项目资产选择')"
          @click="reusableAssetPickerOpen = true"
        >
          <Library :size="16" aria-hidden="true" />
        </button>
        <button
          type="button"
          :disabled="uploadingImage"
          :aria-label="activeAsset.main_image ? tr('替换资产图片') : tr('上传资产图片')"
          :title="activeAsset.main_image ? tr('替换图片') : tr('上传图片')"
          @click="imageFileInput?.click()"
        >
          <LoaderCircle v-if="uploadingImage" class="workbench-node-context__loading-icon" :size="16" aria-hidden="true" />
          <ImageUp v-else :size="16" aria-hidden="true" />
        </button>
        <input ref="imageFileInput" class="workbench-visually-hidden" type="file" accept="image/jpeg,image/png,image/webp,image/gif" :disabled="uploadingImage" :aria-label="tr('上传资产图片')" @change="replaceImage">
        <button
          type="button"
          :aria-label="tr('管理衍生形态')"
          :title="tr('衍生形态')"
          :class="{ 'is-active': variantToolbarOpen }"
          @click="variantToolbarOpen = !variantToolbarOpen"
        >
          <Layers3 :size="16" aria-hidden="true" />
        </button>
        <button v-if="activeAsset.main_image" type="button" :aria-label="tr('标注资产图片')" :title="tr('标注图片')" @click="annotationOpen = true">
          <Pencil :size="16" aria-hidden="true" />
        </button>
        <button
          v-if="activeAsset.main_image"
          type="button"
          :disabled="downloadingImage"
          :aria-label="tr('下载图片，保存为 {p0}', { p0: imageDownloadFilename })"
          :title="tr('下载 · {p0}', { p0: imageDownloadFilename })"
          @click="downloadImage"
        >
          <LoaderCircle v-if="downloadingImage" class="workbench-node-context__loading-icon" :size="16" aria-hidden="true" />
          <Download v-else :size="16" aria-hidden="true" />
        </button>
        <section v-if="variantToolbarOpen" class="workbench-node-context__popover workbench-asset-variant-popover" role="dialog" :aria-label="tr('衍生形态管理')">
          <header>
            <strong>{{ tr('衍生形态') }}</strong>
            <button type="button" :aria-label="tr('关闭衍生形态管理')" @click="variantToolbarOpen = false"><X :size="14" aria-hidden="true" /></button>
          </header>
          <div class="workbench-asset-variant-popover__row">
            <WorkbenchSelect :model-value="selectedVariantValue" :options="variantOptions" :label="tr('视觉形态')" @update:model-value="focusVariant" />
            <button type="button" :aria-label="tr('新增视觉形态')" :title="tr('新增形态')" @click="addingVariant = !addingVariant"><Plus :size="14" aria-hidden="true" /></button>
            <button v-if="selectedVariantId" type="button" class="is-danger" :aria-label="tr('删除当前视觉形态')" :title="tr('删除当前形态')" @click="deleteSelectedVariant"><Trash2 :size="14" aria-hidden="true" /></button>
          </div>
          <form v-if="addingVariant" class="workbench-asset-variant-popover__create" @submit.prevent="createVariant">
            <input v-model="variantName" maxlength="100" :placeholder="personAsset ? tr('例如：红衣变装') : assetType === AssetTypeEnum.SCENE ? tr('例如：战后废墟') : tr('例如：展开形态')" :aria-label="tr('新形态名称')">
            <button type="submit" :disabled="creatingVariant || !variantName.trim()">{{ creatingVariant ? tr('保存中…') : tr('保存') }}</button>
          </form>
          <small>{{ tr('选择当前生成形态，或新增人物变装、场景升级和道具形态。') }}</small>
        </section>
      </template>
      <div class="workbench-node-content workbench-asset-content">
        <div
          v-if="hasImagePreview"
          class="workbench-asset-image-stage"
          :class="{ 'is-multi-image': hasMultipleImages, 'is-gallery-open': imageGalleryExpanded }"
          :style="assetImageStageStyle"
        >
          <span
            v-for="(image, layerIndex) in stackedAssetImages"
            :key="image.key"
            class="workbench-asset-image-stack-layer"
            :style="assetImageStackLayerStyle(image, layerIndex + 1)"
            aria-hidden="true"
          ><img :src="image.thumbnailUrl || image.url" alt="" draggable="false"></span>
          <img
            class="workbench-uploaded-image-preview"
            :src="activeAsset.main_image"
            :alt="tr('{p0}预览', { p0: assetName })"
            draggable="false"
            loading="lazy"
            decoding="async"
            @load="captureImageDimensions"
          >
          <button
            v-if="hasMultipleImages"
            type="button"
            class="workbench-asset-image-count nodrag"
            :class="{ 'workbench-asset-gallery__collapse': imageGalleryExpanded }"
            :aria-expanded="imageGalleryExpanded"
            :aria-label="imageGalleryExpanded
              ? tr('收起{p0}的 {p1} 张图片', { p0: assetName, p1: assetImages.length })
              : tr('展开{p0}的 {p1} 张图片', { p0: assetName, p1: assetImages.length })"
            @pointerdown.stop
            @keydown.space.stop
            @click.stop="imageGalleryExpanded = !imageGalleryExpanded"
          >
            <Minimize2 v-if="imageGalleryExpanded" :size="17" aria-hidden="true" />
            <Maximize2 v-else :size="17" aria-hidden="true" />
            <span v-if="imageGalleryExpanded">{{ tr('收起') }}</span>
            <span v-else>{{ assetImages.length }}{{ tr('张') }}</span>
          </button>
          <section
            v-if="hasMultipleImages && imageGalleryExpanded"
            class="workbench-asset-gallery nodrag"
            :style="{ '--gallery-columns': Math.ceil(Math.sqrt(galleryImages.length)) }"
            role="region"
            :aria-label="tr('{p0}图片列表', { p0: assetName })"
            @pointerdown.stop
          >
            <article
              v-for="image in galleryImages"
              :key="image.key"
              class="workbench-asset-gallery__item"
              :class="{ 'is-primary': imageIsPrimary(image) }"
              role="button"
              :tabindex="imageIsPrimary(image) ? -1 : 0"
              :aria-label="imageIsPrimary(image) ? tr('{p0}主图', { p0: assetName }) : tr('设{p0}{p1}为主图', { p0: assetName, p1: imageRoleLabel(image) })"
              @click="setMainImage(image.url)"
              @keydown.enter.prevent="setMainImage(image.url)"
              @keydown.space.prevent="setMainImage(image.url)"
            >
              <img :src="image.url" :alt="`${assetName}${imageRoleLabel(image)}`" draggable="false" loading="lazy" decoding="async" @load="captureGalleryImageSize(image, $event)">
              <span class="workbench-asset-gallery__label">
                <CheckCircle2 v-if="imageIsPrimary(image)" :size="13" aria-hidden="true" />
                {{ imageRoleLabel(image) }}
              </span>
              <div class="workbench-asset-gallery__actions">
                <button
                  type="button"
                  :disabled="Boolean(downloadingGalleryImageKey)"
                  :aria-label="tr('下载{p0}', { p0: imageRoleLabel(image) })"
                  @click.stop="downloadGalleryImage(image)"
                >
                  <LoaderCircle v-if="downloadingGalleryImageKey === image.key" class="workbench-node-context__loading-icon" :size="15" aria-hidden="true" />
                  <Download v-else :size="15" aria-hidden="true" />
                  <span>{{ tr('下载') }}</span>
                </button>
              </div>
            </article>
          </section>
        </div>
        <AssetDefaultImage
          v-if="showDefaultVisualImage && (!generationError || (selectedVariantId === undefined && config.digitalHumanPreviewUrl))"
          :icon="assetTypeIconFor(assetTypeValue)"
          :preview-url="selectedVariantId === undefined ? config.digitalHumanPreviewUrl : undefined"
          :preview-label="selectedVariantId === undefined && config.digitalHumanPreviewUrl ? tr('数字人参考') : undefined"
          :title="selectedVariant ? `${assetName} · ${selectedVariant.name}` : assetName"
          :type-label="assetTypeLabel"
          :generating="busy"
          :style="defaultVisualImageStyle"
        />
        <div
          v-if="busy"
          class="workbench-asset-progress"
          :class="{ 'has-preview': hasImagePreview || (selectedVariantId === undefined && config.digitalHumanPreviewUrl) }"
          role="status"
        >
          <span>{{ generationLabel }}</span>
        </div>
      </div>
      <section
        v-if="generationError"
        class="workbench-asset-error"
        :aria-label="tr('资产图片生成失败')"
      >
        <strong><CircleAlert :size="16" aria-hidden="true" />{{ tr('资产图片生成失败') }}</strong>
        <p class="workbench-asset-error__message nodrag nowheel" tabindex="0" @pointerdown.stop>{{ generationError }}</p>
      </section>
    </WorkbenchNodeFrame>

    <ProjectAssetPicker
      :open="reusableAssetPickerOpen"
      :novel-id="asset.novel_id"
      :asset-type="assetType"
      :excluded-ids="store.assets.map(item => item.id)"
      @close="reusableAssetPickerOpen = false"
      @choose="chooseReusableAsset"
    />

    <WorkbenchPromptEditorPanel
      v-if="promptEditorConfig"
      :open="promptEditorOpen"
      :node-key="props.id"
      :config="promptEditorConfig"
      :model-value="prompt"
      :materials="materialOptions"
      :mentions="materialMentions"
      @update:model-value="prompt = $event"
      @add="addMaterialReference"
      @close="promptEditor?.close(props.id)"
      @focus-reference="promptEditor?.focusReference($event)"
      @remove-reference="promptEditor?.removeReference($event)"
      @focusout="handlePromptFocusOut"
    />

    <MediaLibraryPicker
      :open="digitalHumanPickerOpen"
      kind="digital-human"
      :selected-asset-id="config.digitalHumanAssetId"
      @close="digitalHumanPickerOpen = false"
      @choose="chooseDigitalHuman($event as DigitalHuman)"
    />
    <ImageAnnotationDialog
      :open="annotationOpen"
      :image-url="activeAsset.main_image || ''"
      :model-value="annotations"
      @close="annotationOpen = false"
      @save="saveAnnotations"
    />
  </div>
</template>

<style scoped>
.workbench-asset-content { position: relative; }
.workbench-asset-progress {
  position: absolute;
  inset: 0;
  z-index: 1;
  isolation: isolate;
  overflow: hidden;
  display: grid;
  align-items: end;
  padding: 16px 20px;
  border-radius: 15px;
  background: radial-gradient(ellipse at 88% 4%, #514975, #302e50 52%, #1a1d32);
  color: white;
  pointer-events: none;
}
.workbench-asset-progress::before {
  content: '';
  position: absolute;
  z-index: -1;
  inset: -30% -45%;
  background:
    radial-gradient(ellipse 78% 78% at 62% -22%, transparent 67%, rgb(161 153 246 / 22%) 93%, rgb(215 220 255 / 78%) 99%, rgb(144 139 246 / 48%) 100%, transparent 129%),
    radial-gradient(ellipse 69% 82% at 49% -29%, transparent 81%, rgb(163 189 255 / 28%) 98%, transparent 102%);
  transform: rotate(-13deg);
}
.workbench-asset-progress.has-preview {
  background: linear-gradient(0deg, rgb(15 16 33 / 85%), transparent 40%);
}
.workbench-asset-progress.has-preview::before { opacity: .55; }
.workbench-asset-progress > span {
  position: relative;
  font-size: 15px;
  font-weight: 600;
  line-height: 1.4;
  text-shadow: 0 1px 3px rgb(10 11 20 / 65%);
}
@media (prefers-reduced-motion: no-preference) {
  .workbench-asset-progress::before {
    animation: asset-generation-light 3.8s ease-in-out infinite alternate;
  }
}
@keyframes asset-generation-light {
  from { transform: translate(-13%, -13%) rotate(-19deg); }
  to { transform: translate(13%, 13%) rotate(-7deg); }
}
.workbench-asset-error {
  box-sizing: border-box;
  width: 100%;
  min-width: 0;
  padding: 14px 16px;
  border: 1px solid var(--app-border);
  border-radius: 14px;
  background: var(--app-surface);
  cursor: auto;
  user-select: text;
}
.workbench-asset-error > strong {
  display: flex;
  align-items: center;
  gap: 7px;
  color: var(--creation-danger);
  font-size: 14px;
}
.workbench-asset-error__message {
  max-height: 10rem;
  overflow: auto;
  overscroll-behavior: contain;
  margin: 6px 0 0;
  color: var(--app-text);
  font-size: 14px;
  line-height: 1.5;
  overflow-wrap: anywhere;
  white-space: pre-wrap;
}
.workbench-asset-error__message:focus-visible {
  outline: 2px solid var(--app-accent);
  outline-offset: 2px;
}
.workbench-asset-variant-popover {
  display: grid;
  width: 330px;
  gap: 10px;
  padding: 11px;
}
.workbench-asset-variant-popover > header,
.workbench-asset-variant-popover__row,
.workbench-asset-variant-popover__create {
  display: flex;
  align-items: center;
  gap: 7px;
}
.workbench-asset-variant-popover > header {
  justify-content: space-between;
  color: var(--app-text);
  font-size: 12px;
}
.workbench-asset-variant-popover button {
  display: grid;
  min-width: 32px;
  height: 32px;
  place-items: center;
  border: 1px solid var(--app-border);
  border-radius: 8px;
  color: var(--app-text-secondary);
  background: var(--app-fill-subtle);
  cursor: pointer;
}
.workbench-asset-variant-popover button:hover,
.workbench-asset-variant-popover button:focus-visible {
  border-color: var(--app-accent);
  color: var(--app-text);
  outline: none;
}
.workbench-asset-variant-popover button.is-danger:hover,
.workbench-asset-variant-popover button.is-danger:focus-visible {
  border-color: var(--creation-danger);
  color: var(--creation-danger);
}
.workbench-asset-variant-popover button:disabled {
  cursor: not-allowed;
  opacity: 0.45;
}
.workbench-asset-variant-popover__row > :first-child,
.workbench-asset-variant-popover__create input {
  min-width: 0;
  flex: 1;
}
.workbench-asset-variant-popover__create input {
  height: 34px;
  padding: 0 9px;
  border: 1px solid var(--app-border);
  border-radius: 8px;
  color: var(--app-text);
  outline: none;
  background: var(--app-surface-muted);
}
.workbench-asset-variant-popover__create button {
  min-width: 58px;
  padding: 0 10px;
}
.workbench-asset-variant-popover > small {
  color: var(--app-text-secondary);
  font-size: 10px;
  line-height: 1.45;
}
</style>
