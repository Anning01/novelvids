<script setup lang="ts">
import { tr, dateLocale } from '@/i18n'
import { appConfirm } from '@/shared/confirmDialog'
import { imageReferenceCount } from '@/shared/assetImageDependencies'
import { parseGenerationError } from '@/shared/generationError'

import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import {
  Boxes,
  Check,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  CircleAlert,
  Clock3,
  Download,
  ImagePlus,
  Library,
  LoaderCircle,
  Maximize2,
  Pencil,
  Search,
  Sparkles,
  RefreshCw,
  Upload,
  Undo2,
  Trash2,
  UserRound,
  Volume2,
  X,
} from 'lucide-vue-next'
import { downloadFile } from '@/shared/downloadFile'
import AppSelect from '@/components/AppSelect.vue'
import { toGroupedSelectOption } from '@/shared/groupedModelOptions'
import AudioReferencePicker from '@/components/AudioReferencePicker.vue'
import BillingPriceTag from '@/components/BillingPriceTag.vue'
import AssetVariantStrip from '@/components/AssetVariantStrip.vue'
import ReferenceMediaStrip, { type ReferenceMediaStripItem } from '@/components/ReferenceMediaStrip.vue'
import MaterialMentionInput from '@/features/workbench/components/MaterialMentionInput.vue'
import type { MaterialMention } from '@/features/workbench/components/materialMentionTypes'
import CatalogResourcePicker from '@/features/resource-library/CatalogResourcePicker.vue'
import { catalogApi, type CatalogResource } from '@/features/resource-library/catalog'
import ImageAnnotationEditor from '@/components/ImageAnnotationEditor.vue'
import ImageLightbox from '@/components/ImageLightbox.vue'
import { assetGallery } from '@/shared/imageGallery'
import ImageGenerationParameterPanel, { type ImageGenerationParameters } from '@/components/ImageGenerationParameterPanel.vue'
import { api, mediaUrl, persistedMediaRef } from '@/api'
import { isAbortError, pollUntilTerminal } from '@/features/workbench/execution/workbenchAsync'
import { notice } from '@/shared/notice'
import { estimateAssetImageCost } from '@/shared/modelPricing'
import { resolveCharacterFormMetadata } from '@/shared/characterMetadata'
import {
  SCENE_FOUR_VIEW,
  SCENE_SINGLE_VIEW,
  applySceneReferenceLayout,
  detectSceneReferenceLayout,
  type SceneReferenceLayout,
} from '@/shared/sceneReferenceLayout'
import { imageDerivativeUrl } from '@/shared/mediaDerivatives'
import { fallbackImage } from '@/shared/mediaFallback'
import { AssetTypeEnum, TaskStatusEnum, type AiTask, type Asset, type AssetActiveGeneration, type AssetGenerationRecord, type AssetVariant, type AssetVariantDraft, type AudioReference, type DigitalHuman, type ImageGenerationModel } from '@/types'

type AssetKind = 'character' | 'scene' | 'prop'
type CreateMode = 'ai' | 'library' | 'upload'
type LibraryItem = { key: string; name: string; detail: string; image: string; thumbnail?: string; source: 'public' | 'project'; asset?: Asset; human?: DigitalHuman }
type LibraryScope = 'all' | 'public' | 'project'
type PendingReferenceImage = { file: File; previewUrl: string }
type AssetEditorFormSnapshot = {
  version: 1
  canonical_name: string
  description: string
  base_traits: string
  prompt_touched: boolean
  creation_mode: CreateMode
  gender: string
  age_group: string
  voice: string
  voice_reference_id: number | null
  reference_layout: string
  generation_reference_images: string[]
  model_config_id: number | null
  identity_reference_omitted?: boolean
  image_parameters: {
    clarity: string
    aspect_ratio: string
    output_format: string
    generation_count: number
  }
  library_selection: {
    key: string
    scope: LibraryScope
  }
}

const VARIANT_EDITOR_FORM_KEY = 'editor_form'

const props = withDefaults(defineProps<{
  open: boolean
  kind: AssetKind
  novelId: number
  asset?: Asset | null
  chapterId?: number
  chapterNumber?: number
  episodeNumbers?: number[]
  initialMode?: CreateMode
  modeTrigger?: number
  initialVariantId?: number
  previewAssets?: Asset[]
  presentation?: 'drawer' | 'panel'
  externalGenerating?: boolean
  canPrevAsset?: boolean
  canNextAsset?: boolean
}>(), {
  episodeNumbers: () => [],
  initialMode: 'ai',
  modeTrigger: 0,
  previewAssets: () => [],
  presentation: 'drawer',
  externalGenerating: false,
  canPrevAsset: false,
  canNextAsset: false,
})
const emit = defineEmits<{
  close: []
  created: [asset: Asset]
  saved: [asset: Asset]
  'generation-started': [generation: AssetActiveGeneration]
  'prev-asset': []
  'next-asset': []
}>()
const isPanelMode = computed(() => props.presentation === 'panel')

const config = computed(() => ({
  character: { get label() { return tr('角色') }, icon: UserRound, type: AssetTypeEnum.PERSON, get library() { return tr('角色库') } },
  scene: { get label() { return tr('场景') }, icon: ImagePlus, type: AssetTypeEnum.SCENE, get library() { return tr('场景库') } },
  prop: { get label() { return tr('道具') }, icon: Boxes, type: AssetTypeEnum.ITEM, get library() { return tr('道具库') } },
})[props.kind])

const genderOptions = [
  { value: '', get label() { return tr('请选择') } },
  { value: '男', get label() { return tr('男') } },
  { value: '女', get label() { return tr('女') } },
  { value: '其他（动物）', get label() { return tr('其他（动物）') } },
]
const ageOptions = [
  { value: '', get label() { return tr('请选择') } },
  { value: '儿童', get label() { return tr('儿童') } },
  { value: '少年', get label() { return tr('少年') } },
  { value: '青年', get label() { return tr('青年') } },
  { value: '中年', get label() { return tr('中年') } },
  { value: '老年', get label() { return tr('老年') } },
]
const referenceLayoutOptions = [
  { value: 'character_turnaround', get label() { return tr('单人多视图') } },
  { value: 'group_portrait', get label() { return tr('人物群像') } },
]

const mode = ref<CreateMode>('ai')
const name = ref('')
const description = ref('')
const prompt = ref('')
const gender = ref('')
const age = ref('')
const voice = ref('')
const voiceReferenceId = ref<number | null>(null)
const voicePickerOpen = ref(false)
const imageParameters = ref<ImageGenerationParameters>({ clarity: '1.5K', aspectRatio: '16:9', outputFormat: 'png', generationCount: 1 })
const referenceLayout = ref('character_turnaround')
const modelId = ref('')
const models = ref<ImageGenerationModel[]>([])
const libraryItems = ref<LibraryItem[]>([])
const selectedLibraryKey = ref('')
const libraryScope = ref<LibraryScope>('all')
const libraryProjectId = ref('')
const libraryProjects = ref<Array<{ id: number; name: string }>>([])
const projectLibraryItems = ref<LibraryItem[]>([])
const libraryProjectsLoading = ref(false)
const libraryProjectsLoaded = ref(false)
const projectLibraryLoading = ref(false)
const projectLibraryError = ref('')
let projectLibraryRevision = 0
let libraryProjectsRevision = 0
const search = ref('')
const uploadFile = ref<File | null>(null)
const uploadPreview = ref('')
const dragging = ref(false)
const referenceImages = ref<string[]>([])
const pendingReferenceImages = ref<PendingReferenceImage[]>([])
const promptEditor = ref<InstanceType<typeof MaterialMentionInput> | null>(null)
const referenceRevision = ref(0)
const referenceSource = ref<'library' | 'variants' | null>(null)
const resourcePickerOpen = ref(false)
const referenceSearch = ref('')
const ownVariants = ref<AssetVariant[]>([])
const saving = ref(false)
const autoSaving = ref(false)
const voiceSaving = ref(false)
const autoDesigning = ref(false)
let deferredVoiceAutosave = false
const formHydrated = ref(false)
let autoSaveTimer: ReturnType<typeof setTimeout> | null = null
let inFlightAutoSave: Promise<void> | null = null
let queuedAutoSaveContext: PendingAutoSaveContext | null = null
let suppressAutoSaveCount = 0
const promptTouched = ref(false)
const promptLanguage = ref<'zh' | 'en'>('en')
const promptSourceAsset = ref<Asset | null>(null)
const libraryOriginal = ref<{ thumbnail: string; original: string } | null>(null)
const recoveredLibraryImage = computed(() => {
  const current = promptSourceAsset.value?.main_image || props.asset?.main_image
  return libraryOriginal.value && libraryOriginal.value.thumbnail === current ? libraryOriginal.value.original : ''
})
const loadingLibrary = ref(false)
const loadingMoreLibrary = ref(false)
const loadingHistory = ref(false)
const generationHistory = ref<AssetGenerationRecord[]>([])
const generationTask = ref<AiTask | null>(null)
const generationRequested = ref(false)
const generationError = ref('')
const selectedErrorRecordId = ref('')
const restoringRecordId = ref('')
const deletingRecordId = ref('')
const selectedVariant = ref<AssetVariant | null>(null)
const variantDraft = ref<AssetVariantDraft | null>(null)
const variantStripRef = ref<{ upsertVariant: (variant: AssetVariant) => void; syncVariant: (variant: AssetVariant) => void } | null>(null)
const lightboxImage = ref('')
const lightboxHistory = ref(false)
const lightboxAlt = ref('')
const lightboxFormat = ref('')
const annotationOpen = ref(false)
const annotationSaving = ref(false)
const publicPage = ref(0)
const publicPages = ref(0)
const projectPage = ref(0)
const projectPages = ref(0)
let previousBodyOverflow = ''
let generationController: AbortController | null = null
const formDrafts = new Map<string, AssetEditorFormSnapshot>()
const initializedVariantRefs = new Map<string, string>()
const EXPLICIT_REFERENCE_MENTION_RE = /@\{?(?:参考图\s*|图片\s*)\d+\}?(?![0-9])/
const isEditing = computed(() => Boolean(props.asset))
const referenceImagePreviews = computed(() => [
  ...referenceImages.value.map((url, index) => ({ key: `persisted:${url}:${index}`, url })),
  ...pendingReferenceImages.value.map((item, index) => ({ key: `pending:${item.file.name}:${index}`, url: item.previewUrl })),
])
interface AutoReferenceEntry {
  key: string
  name: string
  shortRole: string
  url: string
  thumbnail?: string | null
}
const autoReferenceEntries = computed<AutoReferenceEntry[]>(() => {
  const entries: AutoReferenceEntry[] = []
  const seenKeys = new Set<string>()
  const base = promptSourceAsset.value || props.asset
  const baseImage = recoveredLibraryImage.value || base?.main_image || ''
  if (variantDraft.value && base) {
    const key = `asset:${base.id}`
    seenKeys.add(key)
    entries.push({
      key,
      name: base.canonical_name || tr('主形象'),
      shortRole: tr('主形象'),
      url: baseImage,
      thumbnail: recoveredLibraryImage.value ? null : base.main_image_thumbnail,
    })
  }
  const metadata = selectedVariant.value ? asRecord(selectedVariant.value.metadata) : asRecord(base?.metadata)
  const deps = metadata.generation_reference_assets
  if (Array.isArray(deps)) {
    const knownAssets = [
      ...(base ? [base] : []),
      ...props.previewAssets.filter(item => item.id !== base?.id),
    ]
    for (const raw of deps) {
      if (!raw || typeof raw !== 'object') continue
      const refAssetId = Number((raw as Record<string, unknown>).asset_id)
      const rawVariantId = (raw as Record<string, unknown>).variant_id
      const refVariantId = typeof rawVariantId === 'number' ? rawVariantId : null
      if (!Number.isFinite(refAssetId) || refAssetId <= 0) continue
      const key = refVariantId !== null ? `variant:${refVariantId}` : `asset:${refAssetId}`
      if (seenKeys.has(key)) continue
      seenKeys.add(key)
      const targetAsset = knownAssets.find(item => item.id === refAssetId)
      if (refVariantId !== null) {
        const targetVariants = refAssetId === base?.id ? ownVariants.value : (targetAsset?.variants || [])
        const targetVariant = targetVariants.find(item => item.id === refVariantId)
        entries.push({
          key,
          name: targetVariant?.name || targetAsset?.canonical_name || tr('参考形态'),
          shortRole: targetVariant?.name || tr('参考形态'),
          url: targetVariant?.images?.[0] || '',
          thumbnail: targetVariant?.image_thumbnails?.[0],
        })
      } else {
        entries.push({
          key,
          name: targetAsset?.canonical_name || tr('参考资产'),
          shortRole: targetAsset?.canonical_name || tr('参考资产'),
          url: targetAsset?.main_image || '',
          thumbnail: targetAsset?.main_image_thumbnail,
        })
      }
    }
  }
  return entries
})
const resolvedReferenceSlots = computed(() => {
  const manual = referenceImagePreviews.value.map((image, index) => ({
    key: image.key,
    url: image.url,
    thumbnail: imageDerivativeUrl(image.url),
    label: tr('参考图 {p0}', { p0: index + 1 }),
    shortRole: '',
    auto: false,
  }))
  const manualUrls = new Set(manual.map(item => item.url))
  const slots = [...manual]
  for (const entry of autoReferenceEntries.value) {
    if (entry.url && manualUrls.has(entry.url)) continue
    const slotNumber = slots.length + 1
    slots.push({
      key: `auto:${entry.key}`,
      url: entry.url,
      thumbnail: entry.thumbnail || (entry.url ? imageDerivativeUrl(entry.url) : ''),
      label: tr('参考图 {p0} · {p1}', { p0: slotNumber, p1: entry.shortRole }),
      shortRole: entry.shortRole,
      auto: true,
    })
  }
  return slots
})
const referenceMentions = computed<MaterialMention[]>(() => resolvedReferenceSlots.value.map((slot, index) => ({
  nodeKey: `asset-reference-${index}`, edgeKey: `asset-reference-${index}`,
  name: slot.auto ? `${tr('参考图 {p0}', { p0: index + 1 })} · ${slot.shortRole}` : tr('参考图 {p0}', { p0: index + 1 }),
  syntax: `@{参考图${index + 1}}`,
  prompt: '',
  previewUrl: slot.url ? mediaUrl(slot.url) : '',
  hasImage: Boolean(slot.url),
  mediaKind: 'image',
  mode: 'reference_image',
})))
const referenceStripItems = computed<ReferenceMediaStripItem[]>(() => resolvedReferenceSlots.value.map((slot, index) => ({
  key: slot.key,
  kind: 'image',
  label: slot.label,
  url: slot.url ? mediaUrl(slot.url) : '',
  thumbnailUrl: slot.thumbnail ? mediaUrl(slot.thumbnail) : '',
  fallbackUrl: slot.url ? mediaUrl(slot.url) : '',
  removable: !slot.auto,
  unavailable: !slot.url,
  unavailableLabel: slot.auto ? tr('待生成') : undefined,
  unavailableTitle: slot.auto ? tr('依赖的参考图尚未生成，生成后将自动引入') : undefined,
  actionLabel: tr('引用参考图 {p0}', { p0: index + 1 }),
  removeLabel: slot.auto ? undefined : tr('移除图生图参考图片 {p0}', { p0: index + 1 }),
})))
function buildEditableAutoReferencePrompt(): string {
  if (!autoReferenceEntries.value.length) return ''
  const manualUrls = referenceImagePreviews.value.map(item => item.url)
  const bindings = autoReferenceEntries.value.map(entry => {
    const manualIdx = entry.url ? manualUrls.indexOf(entry.url) : -1
    const slotIdx = manualIdx >= 0
      ? manualIdx
      : resolvedReferenceSlots.value.findIndex(slot => slot.key === `auto:${entry.key}`)
    return {
      imageNumber: (slotIdx >= 0 ? slotIdx : 0) + 1,
      name: entry.name,
    }
  })
  const variantMeta = selectedVariant.value ? asRecord(selectedVariant.value.metadata) : {}
  const changeReason = typeof variantMeta.change_reason === 'string'
    ? variantMeta.change_reason.trim().replace(/[。.]+$/, '')
    : ''
  if (promptLanguage.value === 'zh') {
    const labels = bindings.map(item => `@{参考图${item.imageNumber}}：${item.name}`).join('；')
    const reasonClause = changeReason ? `本次形态变化：${changeReason}。` : ''
    if (props.kind === 'scene') {
      return `场景一致性参考：${labels}。沿用参考图未受损区域的地理方位、建筑材质风格与整体空间朝向以确认同一地点；严禁照搬参考图原有的完整地形、建筑、陈设轮廓或旧光影状态。${reasonClause}必须按下方目标设定彻底重绘地形削平、建筑坍塌、损毁残骸、年代沧桑或环境光影变化。`
    }
    if (props.kind === 'prop') {
      return `道具一致性参考：${labels}。仅保留参考图同一器物的核心材质纹理、配色与工艺识别特征；严禁照搬参考图原有的完整几何轮廓、数量或摆放做局部修补。${reasonClause}必须按下方目标设定重新绘制改变后的外形轮廓、数量、断裂/开合或状态。`
    }
    return `资产一致性参考：${labels}。仅从参考图提取核心五官骨相与面部辨识特征以保持同一人物身份；严禁在参考图原像素上做局部修补，彻底废弃参考图原有的年龄感、身高头身比、体态、旧发型轮廓与旧装束，参考图中的旧年龄与装束不能覆盖当前目标形态设定。${reasonClause}必须按下方目标设定从头重新绘制该年龄与形态下的完整角色形象。`
  }
  const labels = bindings.map(item => `@{参考图${item.imageNumber}}: ${item.name}`).join('; ')
  const reasonClause = changeReason ? ` Target change: ${changeReason}.` : ''
  if (props.kind === 'scene') {
    return `Location consistency references: ${labels}. Retain the geography, architectural material style and spatial orientation of undamaged areas from the reference image so this remains the same place. Do not copy the reference image's intact terrain, buildings, furnishings or old lighting; reference geometry or condition must not override the target form.${reasonClause} Redraw any terrain alteration, collapse, structural destruction, aging or lighting change fully according to the target design below.`
  }
  if (props.kind === 'prop') {
    return `Prop consistency references: ${labels}. Preserve only the same prop's core material texture, palette and craftsmanship cues. Discard the reference image's original intact silhouette, count and arrangement; do not merely inpaint over the original shape, and reference condition or count must not override the target form.${reasonClause} Redraw the updated geometry, count, fracture, open/closed state or wear fully according to the target design below.`
  }
  return `Asset identity references: ${labels}. Extract only the core facial bone structure and recognizable identity landmarks from the reference image so this remains the same person. Do not locally inpaint over the reference image's pixels; discard the reference image's original age, height, head-to-body ratio, posture, hairstyle silhouette and outfit. Reference age and clothing must not override the target form.${reasonClause} Redraw the character's age, proportions, hairstyle and full attire fresh according to the target design below.`
}

function maybeInjectEditableAutoReference(draft: AssetVariantDraft | null) {
  if (!draft || !props.asset) return
  const formKey = draft.is_new ? 'variant:new' : `variant:${draft.id}`
  if (initializedVariantRefs.has(formKey)) return
  initializedVariantRefs.set(formKey, '')
  if (EXPLICIT_REFERENCE_MENTION_RE.test(prompt.value)) return
  const variantMetadata = selectedVariant.value ? asRecord(selectedVariant.value.metadata) : {}
  const storedForm = asRecord(variantMetadata[VARIANT_EDITOR_FORM_KEY])
  if (Object.keys(storedForm).length > 0 || Boolean(variantMetadata.identity_reference_omitted)) return
  const line = buildEditableAutoReferencePrompt()
  if (!line) return
  initializedVariantRefs.set(formKey, line)
  prompt.value = prompt.value.trim() ? `${line}\n\n${prompt.value.trimStart()}` : line
  const cached = formDrafts.get(formKey)
  if (cached) {
    formDrafts.set(formKey, { ...cached, base_traits: prompt.value })
  }
}
const availableLibraryItems = computed(() => libraryProjectId.value ? projectLibraryItems.value : libraryItems.value)
const libraryProjectOptions = computed(() => [
  { value: '', label: tr('全部项目') },
  ...libraryProjects.value.map(project => ({ value: String(project.id), label: project.name })),
])
const referenceLibraryItems = computed(() => availableLibraryItems.value.filter(item =>
  `${item.name} ${item.detail}`.toLocaleLowerCase().includes(referenceSearch.value.trim().toLocaleLowerCase())))
const ownReferenceItems = computed(() => {
  const base = promptSourceAsset.value || props.asset
  const original = recoveredLibraryImage.value || base?.main_image
  const items = original ? [{ key: 'base', name: tr('主形象'), image: original, thumbnail: recoveredLibraryImage.value ? null : base?.main_image_thumbnail }] : []
  return [...items, ...ownVariants.value.flatMap(variant => variant.images.map((image, index) => ({
    key: `variant-${variant.id}-${index}`, name: `${variant.name}${variant.images.length > 1 ? ` ${index + 1}` : ''}`,
    image, thumbnail: variant.image_thumbnails?.[index],
  })))].filter(item => item.name.toLocaleLowerCase().includes(referenceSearch.value.trim().toLocaleLowerCase()))
})
const variantContextActive = computed(() => Boolean(variantDraft.value))
const generatedImage = computed(() => variantDraft.value?.is_new
  ? ''
  : selectedVariant.value
    ? selectedVariant.value.images?.[0] || ''
    : recoveredLibraryImage.value || promptSourceAsset.value?.main_image || props.asset?.main_image || '')
function currentImageDerivative(kind: 'thumbnail' | 'preview') {
  const original = generatedImage.value
  if (!original) return ''
  if (kind === 'preview' && /\.gif(?:[?#]|$)/i.test(original)) return original
  if (selectedVariant.value) {
    const index = selectedVariant.value.images?.indexOf(original) ?? -1
    const derivatives = kind === 'preview'
      ? selectedVariant.value.image_previews
      : selectedVariant.value.image_thumbnails
    if (index >= 0 && derivatives?.[index]) return derivatives[index] || ''
  }
  for (const asset of [promptSourceAsset.value, props.asset]) {
    if (!asset) continue
    if (asset.main_image === original) {
      const derivative = kind === 'preview'
        ? asset.main_image_preview
        : asset.main_image_thumbnail
      if (derivative) return derivative
    }
  }
  for (const record of generationHistory.value) {
    const index = record.images.indexOf(original)
    const derivatives = kind === 'preview'
      ? record.image_previews
      : record.image_thumbnails
    if (index >= 0 && derivatives?.[index]) return derivatives[index] || ''
  }
  return imageDerivativeUrl(original, kind)
}
const generatedImagePreview = computed(() => currentImageDerivative('preview'))
const currentImageName = computed(() => variantDraft.value?.name || selectedVariant.value?.name || name.value || props.asset?.canonical_name || config.value.label)
const currentImageFormat = computed(() => {
  const historyFormat = generationHistory.value.find(record => record.images.includes(generatedImage.value))?.output_format
  const sourceMetadata = selectedVariant.value?.metadata || props.asset?.metadata
  const metadata = sourceMetadata && typeof sourceMetadata === 'object'
    ? sourceMetadata as Record<string, unknown>
    : {}
  return historyFormat || (typeof metadata.output_format === 'string' ? metadata.output_format : '')
})
const visibleGenerationHistory = computed(() => generationHistory.value.filter(record => !isCurrentGeneration(record)))
const selectedErrorRecord = computed(() => generationHistory.value.find(record => record.id === selectedErrorRecordId.value && record.error_message) || null)
const terminalGenerationStatuses = new Set<number>([
  TaskStatusEnum.COMPLETED,
  TaskStatusEnum.FAILED,
  TaskStatusEnum.CANCELLED,
])
const generationRunning = computed(() => Boolean(
  generationTask.value && !terminalGenerationStatuses.has(generationTask.value.status),
))
const generationBusy = computed(() => generationRequested.value && (saving.value || generationRunning.value))
const stageGenerating = computed(() => generationBusy.value || Boolean(
  props.externalGenerating && props.asset && !selectedVariant.value && !variantDraft.value?.is_new,
))
const downloadingCurrentImage = ref(false)
const canAnnotateCurrentImage = computed(() => Boolean(
  props.asset
  && generatedImage.value
  && !variantDraft.value?.is_new
  && !stageGenerating.value,
))
const parsedGenerationError = computed(() =>
  generationError.value ? parseGenerationError(generationError.value) : null,
)
const generationStatusText = computed(() => {
  if (parsedGenerationError.value) return parsedGenerationError.value.title
  if (!generationBusy.value && props.externalGenerating) return tr('生成中')
  if (!generationTask.value) return tr('正在提交')
  if (generationTask.value.stage === 'waiting_dependencies') return tr('等待参考图')
  return historyStatus(generationTask.value.status)
})
const generationStatusMessage = computed(() => {
  if (parsedGenerationError.value) return parsedGenerationError.value.detail
  if (!generationBusy.value && props.externalGenerating) return tr('正在生成图像，完成后这里会自动显示最新结果。')
  if (!generationTask.value) return tr('正在保存当前配置并创建生成任务…')
  if (generationTask.value.stage === 'waiting_dependencies') return tr('参考图尚未就绪，生成或上传成功后自动继续。上游失败时会保持等待。')
  if (generationTask.value.status === TaskStatusEnum.PENDING) return tr('任务已提交，正在等待模型执行。')
  if (generationTask.value.status === TaskStatusEnum.QUEUED) return tr('当前任务正在队列中，轮到后会自动开始。')
  if (generationTask.value.status === TaskStatusEnum.PROCESSING) return tr('正在生成图像，完成后这里会自动显示最新结果。')
  return ''
})
const historyStatus = (status: TaskStatusEnum) => ({
  get [TaskStatusEnum.PENDING]() { return tr('等待中') },
  get [TaskStatusEnum.PROCESSING]() { return tr('生成中') },
  get [TaskStatusEnum.COMPLETED]() { return tr('已完成') },
  get [TaskStatusEnum.FAILED]() { return tr('失败') },
  get [TaskStatusEnum.CANCELLED]() { return tr('已取消') },
  get [TaskStatusEnum.QUEUED]() { return tr('排队中') },
}[status] || tr('未知'))

const modelOptions = computed(() => models.value.map(item => toGroupedSelectOption(item, tr('生图模型 {p0}', { p0: item.config_id }))))
const selectedModel = computed(() => models.value.find(item => String(item.config_id) === modelId.value) || null)
const effectiveReferenceCount = computed(() => props.asset
  ? imageReferenceCount(props.asset, variantDraft.value ? selectedVariant.value || {} : undefined, [props.asset], referenceImagePreviews.value.map(item => item.url))
  : referenceImagePreviews.value.length)
const estimatedCost = computed(() => estimateAssetImageCost(
  selectedModel.value, imageParameters.value, effectiveReferenceCount.value,
))
const ownBaseLibraryItem = computed<LibraryItem | null>(() => {
  if (!variantContextActive.value) return null
  const base = promptSourceAsset.value || props.asset
  const image = recoveredLibraryImage.value || base?.main_image || ''
  if (!base || !image) return null
  if (libraryProjectId.value && Number(libraryProjectId.value) !== base.novel_id) return null
  return {
    key: `project-${base.id}`,
    name: `${base.canonical_name} · ${tr('主形象')}`,
    detail: base.description || tr('主形象'),
    image,
    thumbnail: recoveredLibraryImage.value ? undefined : (base.main_image_thumbnail || undefined),
    source: 'project',
    asset: base,
  }
})
const pickerLibraryItems = computed(() => {
  const items = availableLibraryItems.value
  const ownBase = ownBaseLibraryItem.value
  if (!ownBase) return items
  return [ownBase, ...items.filter(item => item.key !== ownBase.key)]
})
const filteredLibraryItems = computed(() => pickerLibraryItems.value.filter(item => {
  if (libraryScope.value !== 'all' && item.source !== libraryScope.value) return false
  const query = search.value.trim().toLowerCase()
  return !query || `${item.name} ${item.detail}`.toLowerCase().includes(query)
}))
const selectedLibrary = computed(() => pickerLibraryItems.value.find(item => item.key === selectedLibraryKey.value))
const publicHasMore = computed(() => props.kind === 'character' && publicPage.value < publicPages.value)
const projectHasMore = computed(() => projectPage.value < projectPages.value)
const isGroupPortrait = computed(() => props.kind === 'character' && referenceLayout.value === 'group_portrait')
const promptPlaceholder = computed(() => isGroupPortrait.value
  ? tr('描述群像中的人物、各自固定特征、服装与人物关系')
  : tr('描述{p0}的外观、材质、光影和视角要求', { p0: config.value.label }))
const libraryHasMore = computed(() => {
  if (libraryProjectId.value) return false
  if (libraryScope.value === 'public') return publicHasMore.value
  if (libraryScope.value === 'project') return projectHasMore.value
  return publicHasMore.value || projectHasMore.value
})
const canSubmit = computed(() => {
  if (isEditing.value) return variantDraft.value ? Boolean(variantDraft.value.name.trim()) : Boolean(name.value.trim())
  if (mode.value === 'library') return Boolean(selectedLibrary.value)
  const characterReady = props.kind !== 'character' || isGroupPortrait.value || Boolean(gender.value && age.value)
  if (mode.value === 'upload') return Boolean(name.value.trim() && uploadFile.value && characterReady)
  return Boolean(name.value.trim() && prompt.value.trim() && characterReady && modelId.value)
})

function reset() {
  deferredVoiceAutosave = false
  formHydrated.value = false
  generationController?.abort()
  generationController = null
  formDrafts.clear()
  initializedVariantRefs.clear()
  mode.value = props.initialMode
  name.value = ''
  description.value = ''
  prompt.value = ''
  promptTouched.value = false
  promptSourceAsset.value = null
  libraryOriginal.value = null
  gender.value = ''
  age.value = ''
  voice.value = ''
  voiceReferenceId.value = null
  voicePickerOpen.value = false
  imageParameters.value = { clarity: '1.5K', aspectRatio: '16:9', outputFormat: 'png', generationCount: 1 }
  referenceLayout.value = props.kind === 'scene' ? SCENE_FOUR_VIEW : 'character_turnaround'
  selectedLibraryKey.value = ''
  libraryScope.value = 'all'
  libraryProjectId.value = ''
  libraryProjects.value = []
  libraryProjectsLoaded.value = false
  libraryProjectsLoading.value = false
  projectLibraryItems.value = []
  projectLibraryError.value = ''
  projectLibraryLoading.value = false
  ++projectLibraryRevision
  ++libraryProjectsRevision
  search.value = ''
  libraryItems.value = []
  publicPage.value = 0
  publicPages.value = 0
  projectPage.value = 0
  projectPages.value = 0
  uploadFile.value = null
  if (uploadPreview.value) URL.revokeObjectURL(uploadPreview.value)
  uploadPreview.value = ''
  pendingReferenceImages.value.forEach(item => URL.revokeObjectURL(item.previewUrl))
  pendingReferenceImages.value = []
  referenceImages.value = []
  referenceSource.value = null
  resourcePickerOpen.value = false
  referenceSearch.value = ''
  ownVariants.value = props.asset?.variants || []
  modelId.value = ''
  generationHistory.value = []
  generationTask.value = null
  generationRequested.value = false
  generationError.value = ''
  selectedErrorRecordId.value = ''
  restoringRecordId.value = ''
  selectedVariant.value = null
  variantDraft.value = null
  lightboxImage.value = ''
  annotationOpen.value = false
  annotationSaving.value = false

  if (props.asset) {
    const metadata = props.asset.metadata && typeof props.asset.metadata === 'object'
      ? props.asset.metadata as Record<string, unknown>
      : {}
    name.value = props.asset.canonical_name || ''
    description.value = props.asset.description || ''
    prompt.value = props.asset.base_traits || ''
    const characterMetadata = resolveCharacterFormMetadata(props.asset)
    gender.value = characterMetadata.gender
    age.value = characterMetadata.ageGroup
    voice.value = typeof metadata.voice === 'string' ? metadata.voice : ''
    voiceReferenceId.value = Number(metadata.voice_reference_id) > 0 ? Number(metadata.voice_reference_id) : null
    referenceLayout.value = props.kind === 'scene'
      ? detectSceneReferenceLayout(props.asset.base_traits, metadata)
      : (metadata.reference_layout === 'group_portrait'
        ? 'group_portrait'
        : 'character_turnaround')
    referenceImages.value = Array.isArray(metadata.generation_reference_images)
      ? metadata.generation_reference_images.filter((item): item is string => typeof item === 'string' && Boolean(item))
      : []
    imageParameters.value = {
      clarity: typeof metadata.clarity === 'string' ? metadata.clarity : typeof metadata.resolution === 'string' ? metadata.resolution : imageParameters.value.clarity,
      aspectRatio: typeof metadata.aspect_ratio === 'string' ? metadata.aspect_ratio : imageParameters.value.aspectRatio,
      outputFormat: typeof metadata.output_format === 'string' ? metadata.output_format.toLowerCase() : imageParameters.value.outputFormat,
      generationCount: Number(metadata.generation_count) || imageParameters.value.generationCount,
    }
    if (Number.isFinite(Number(metadata.model_config_id))) modelId.value = String(metadata.model_config_id)
  }
}

function asRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === 'object' && !Array.isArray(value)
    ? value as Record<string, unknown>
    : {}
}

function stringField(source: Record<string, unknown>, key: string, fallback: string) {
  return typeof source[key] === 'string' ? source[key] : fallback
}

function modeField(value: unknown, fallback: CreateMode): CreateMode {
  return value === 'ai' || value === 'library' || value === 'upload' ? value : fallback
}

function scopeField(value: unknown, fallback: LibraryScope): LibraryScope {
  return value === 'all' || value === 'public' || value === 'project' ? value : fallback
}

function captureFormSnapshot(): AssetEditorFormSnapshot {
  return {
    version: 1,
    canonical_name: name.value,
    description: description.value,
    base_traits: prompt.value,
    prompt_touched: promptTouched.value,
    creation_mode: mode.value,
    gender: gender.value,
    age_group: age.value,
    voice: voice.value,
    voice_reference_id: voiceReferenceId.value,
    reference_layout: referenceLayout.value,
    generation_reference_images: [...referenceImages.value],
    model_config_id: Number(modelId.value) || null,
    identity_reference_omitted: variantDraft.value
      ? (autoReferenceEntries.value.length > 0 && !EXPLICIT_REFERENCE_MENTION_RE.test(prompt.value))
      : false,
    image_parameters: {
      clarity: imageParameters.value.clarity,
      aspect_ratio: imageParameters.value.aspectRatio,
      output_format: imageParameters.value.outputFormat,
      generation_count: imageParameters.value.generationCount,
    },
    library_selection: {
      key: selectedLibraryKey.value,
      scope: libraryScope.value,
    },
  }
}

function snapshotForVariant(variant: AssetVariant, fallback: AssetEditorFormSnapshot): AssetEditorFormSnapshot {
  const metadata = asRecord(variant.metadata)
  const stored = asRecord(metadata[VARIANT_EDITOR_FORM_KEY])
  const storedImageParameters = asRecord(stored.image_parameters)
  const storedLibrarySelection = asRecord(stored.library_selection)
  const modelConfigId = stored.model_config_id ?? metadata.model_config_id
  const storedVoiceId = 'voice_reference_id' in stored ? stored.voice_reference_id
    : 'voice_reference_id' in metadata ? metadata.voice_reference_id : fallback.voice_reference_id
  return {
    version: 1,
    canonical_name: stringField(stored, 'canonical_name', fallback.canonical_name),
    description: stringField(stored, 'description', fallback.description),
    base_traits: stringField(stored, 'base_traits', variant.base_traits || fallback.base_traits),
    prompt_touched: typeof stored.prompt_touched === 'boolean' ? stored.prompt_touched : true,
    creation_mode: modeField(stored.creation_mode ?? metadata.creation_mode, fallback.creation_mode),
    gender: stringField(stored, 'gender', stringField(metadata, 'gender', fallback.gender)),
    age_group: stringField(stored, 'age_group', stringField(metadata, 'age_group', fallback.age_group)),
    voice: stringField(stored, 'voice', stringField(metadata, 'voice', fallback.voice)),
    voice_reference_id: Number(storedVoiceId) > 0 ? Number(storedVoiceId) : null,
    reference_layout: props.kind === 'scene'
      ? detectSceneReferenceLayout(
        stringField(stored, 'base_traits', variant.base_traits || fallback.base_traits),
        { reference_layout: stringField(stored, 'reference_layout', stringField(metadata, 'reference_layout', fallback.reference_layout)) },
      )
      : stringField(stored, 'reference_layout', stringField(metadata, 'reference_layout', fallback.reference_layout)),
    generation_reference_images: Array.isArray(stored.generation_reference_images)
      ? stored.generation_reference_images.filter((item): item is string => typeof item === 'string' && Boolean(item))
      : Array.isArray(metadata.generation_reference_images)
        ? metadata.generation_reference_images.filter((item): item is string => typeof item === 'string' && Boolean(item))
        : fallback.generation_reference_images,
    model_config_id: Number.isFinite(Number(modelConfigId)) ? Number(modelConfigId) : fallback.model_config_id,
    image_parameters: {
      clarity: stringField(storedImageParameters, 'clarity', stringField(metadata, 'clarity', fallback.image_parameters.clarity)),
      aspect_ratio: stringField(storedImageParameters, 'aspect_ratio', stringField(metadata, 'aspect_ratio', fallback.image_parameters.aspect_ratio)),
      output_format: stringField(storedImageParameters, 'output_format', stringField(metadata, 'output_format', fallback.image_parameters.output_format)),
      generation_count: Number(storedImageParameters.generation_count ?? metadata.generation_count) || fallback.image_parameters.generation_count,
    },
    library_selection: {
      key: stringField(storedLibrarySelection, 'key', fallback.library_selection.key),
      scope: scopeField(storedLibrarySelection.scope, fallback.library_selection.scope),
    },
  }
}

function applyFormSnapshot(snapshot: AssetEditorFormSnapshot, isVariant: boolean) {
  name.value = snapshot.canonical_name
  description.value = snapshot.description
  prompt.value = snapshot.base_traits
  mode.value = snapshot.creation_mode
  gender.value = snapshot.gender
  age.value = snapshot.age_group
  voice.value = snapshot.voice
  voiceReferenceId.value = snapshot.voice_reference_id
  referenceLayout.value = snapshot.reference_layout
  pendingReferenceImages.value.forEach(item => URL.revokeObjectURL(item.previewUrl))
  pendingReferenceImages.value = []
  referenceImages.value = [...snapshot.generation_reference_images]
  modelId.value = snapshot.model_config_id ? String(snapshot.model_config_id) : ''
  imageParameters.value = {
    clarity: snapshot.image_parameters.clarity,
    aspectRatio: snapshot.image_parameters.aspect_ratio,
    outputFormat: snapshot.image_parameters.output_format,
    generationCount: snapshot.image_parameters.generation_count,
  }
  selectedLibraryKey.value = snapshot.library_selection.key
  libraryScope.value = snapshot.library_selection.scope
  promptTouched.value = isVariant || snapshot.prompt_touched
  uploadFile.value = null
  if (uploadPreview.value) URL.revokeObjectURL(uploadPreview.value)
  uploadPreview.value = ''
}

function activeFormKey() {
  if (variantDraft.value?.is_new) return 'variant:new'
  return selectedVariant.value ? `variant:${selectedVariant.value.id}` : 'base'
}

function resolveImageFormat(url: string, hint?: string) {
  const dataMime = url.match(/^data:image\/([^;,]+)/i)?.[1]
  if (dataMime) return dataMime.toUpperCase().replace('JPG', 'JPEG')
  const extension = url.split(/[?#]/, 1)[0]?.match(/\.([a-z0-9]+)$/i)?.[1]
  return extension?.toUpperCase().replace('JPG', 'JPEG') || hint?.toUpperCase().replace('JPG', 'JPEG') || 'IMAGE'
}

function imageInfoLabel(url: string, formatHint?: string) {
  return resolveImageFormat(url, formatHint)
}

const previewGallery = computed(() => {
  const current = promptSourceAsset.value || props.asset
  if (!current) return assetGallery(props.previewAssets)
  const updated: Asset = {...current, variants: ownVariants.value.map(variant =>
    variant.id === selectedVariant.value?.id && generatedImage.value
      ? {...variant, images: [generatedImage.value]} : variant),
    main_image: !selectedVariant.value && !variantDraft.value?.is_new && generatedImage.value ? generatedImage.value : current.main_image}
  const assets = props.previewAssets.some(asset => asset.id === current.id)
    ? props.previewAssets.map(asset => asset.id === current.id ? updated : asset)
    : [...props.previewAssets, updated]
  return assetGallery(assets)
})

function openImageLightbox(url: string, alt: string, formatHint?: string, history = false) {
  lightboxHistory.value = history
  lightboxImage.value = mediaUrl(url)
  lightboxAlt.value = alt
  lightboxFormat.value = resolveImageFormat(url, formatHint)
}

function closeImageLightbox() {
  lightboxImage.value = ''
}

async function downloadCurrentImage() {
  if (!generatedImage.value || downloadingCurrentImage.value) return
  downloadingCurrentImage.value = true
  try {
    const ext = (currentImageFormat.value || resolveImageFormat(generatedImage.value)).toLowerCase().replace('jpeg', 'jpg')
    const safeName = (currentImageName.value || 'asset').replace(/[\\/:*?"<>|]+/g, '_').trim() || 'asset'
    await downloadFile(mediaUrl(generatedImage.value), `${safeName}.${ext || 'png'}`)
  } catch (error) {
    notice.error((error as Error).message || tr('文件下载失败，请稍后重试'))
  } finally {
    downloadingCurrentImage.value = false
  }
}

function openAnnotationEditor() {
  if (!canAnnotateCurrentImage.value) return
  annotationOpen.value = true
}

async function saveAnnotatedImage(blob: Blob) {
  if (!props.asset || annotationSaving.value) return
  annotationSaving.value = true
  try {
    const safeBaseName = (currentImageName.value || 'asset')
      .replace(/[^\p{L}\p{N}_-]+/gu, '-')
      .replace(/^-+|-+$/g, '') || 'asset'
    const file = new File(
      [blob],
      `${safeBaseName}-annotation-${Date.now()}.png`,
      { type: 'image/png' },
    )
    const uploaded = await api.upload(file)
    // 落库存 key，读取时由后端重新签发，避免签名 URL 过期后失效。
    const imageUrl = persistedMediaRef(uploaded)
    if (selectedVariant.value) {
      const variant = selectedVariant.value
      const updated = (await api.updateAssetVariant(props.asset.id, variant.id, {
        images: [imageUrl, ...variant.images.filter(image => image && image !== imageUrl)],
      })).data
      selectedVariant.value = updated
      variantStripRef.value?.upsertVariant(updated)
      annotationOpen.value = false
      notice.success(tr('衍生形象标注图已保存，原图已保留'))
      return
    }
    const updated = (await api.recordAssetImageEdit(props.asset.id, {
      image_url: imageUrl,
      source_image_url: generatedImage.value,
      output_format: 'png',
    })).data
    promptSourceAsset.value = updated
    annotationOpen.value = false
    emit('saved', updated)
    await loadGenerationHistory()
    notice.success(tr('标注图已保存，并加入生成记录'))
  } catch (error) {
    notice.error((error as Error).message)
  } finally {
    annotationSaving.value = false
  }
}

function toggleHistoryError(recordId: string) {
  selectedErrorRecordId.value = selectedErrorRecordId.value === recordId ? '' : recordId
}

function summarizedError(message: string) {
  const friendly = parseGenerationError(message).summary
  return friendly.length > 24 ? `${friendly.slice(0, 20).trimEnd()}...` : friendly
}

function isLongError(message: string) {
  return parseGenerationError(message).hasTechnicalDetails || message.length > 48
}

function isCurrentGeneration(record: AssetGenerationRecord) {
  if (selectedVariant.value) return false
  return Boolean(record.is_current || (record.images[0] && record.images[0] === generatedImage.value))
}

function suppressAutoSaveForTick() {
  suppressAutoSaveCount++
  void nextTick(() => {
    suppressAutoSaveCount = Math.max(0, suppressAutoSaveCount - 1)
  })
}

function selectVariantPreview(variant: AssetVariant | null) {
  if (autoSaveTimer) {
    clearTimeout(autoSaveTimer)
    autoSaveTimer = null
    void persistEdits(captureAutoSaveContext())
  }
  suppressAutoSaveForTick()
  formDrafts.set(activeFormKey(), captureFormSnapshot())
  selectedVariant.value = variant
  variantDraft.value = null
  const targetKey = activeFormKey()
  let snapshot = formDrafts.get(targetKey)
  if (!snapshot) {
    const baseSnapshot = formDrafts.get('base') || captureFormSnapshot()
    snapshot = variant ? snapshotForVariant(variant, baseSnapshot) : baseSnapshot
    formDrafts.set(targetKey, snapshot)
  }
  applyFormSnapshot(snapshot, Boolean(variant))
  closeImageLightbox()
  void loadGenerationHistory()
}

function updateVariantDraft(draft: AssetVariantDraft | null) {
  const wasNew = Boolean(variantDraft.value?.is_new)
  variantDraft.value = draft
  if (draft) {
    maybeInjectEditableAutoReference(draft)
  }
  if (draft?.is_new) {
    generationHistory.value = []
  } else if (wasNew && !draft) {
    void loadGenerationHistory()
  }
}

async function deleteFailedGeneration(record: AssetGenerationRecord) {
  if (!props.asset || deletingRecordId.value || record.status !== TaskStatusEnum.FAILED) return
  const assetId = props.asset.id
  if (!await appConfirm({ title: tr('删除这条失败记录？'),
    message: tr('删除后不再显示在生成记录中，不影响资产图片和费用记录。'),
    confirmLabel: tr('删除记录'), tone: 'danger' })) return
  deletingRecordId.value = record.id
  try {
    await api.deleteFailedAssetGeneration(assetId, record.id)
    if (props.asset?.id === assetId) {
      generationHistory.value = generationHistory.value.filter(item => item.id !== record.id)
      if (selectedErrorRecordId.value === record.id) selectedErrorRecordId.value = ''
    }
    notice.success(tr('失败记录已删除'))
  } catch (error) {
    notice.error((error as Error).message)
  } finally {
    deletingRecordId.value = ''
  }
}

async function restoreGeneration(record: AssetGenerationRecord) {
  if (!props.asset || !record.images[0] || restoringRecordId.value || isCurrentGeneration(record)) return
  restoringRecordId.value = record.id
  try {
    const restored = (await api.restoreAssetGeneration(props.asset.id, record.id)).data
    promptSourceAsset.value = restored
    generationHistory.value = generationHistory.value.map(item => ({
      ...item,
      is_current: item.id === record.id,
    }))
    emit('saved', restored)
    notice.success(tr('已将这次生成结果设为当前图片'))
  } catch (error) {
    notice.error((error as Error).message)
  } finally {
    restoringRecordId.value = ''
  }
}

function formatHistoryTime(value: string) {
  return new Intl.DateTimeFormat(dateLocale.value, {
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  }).format(new Date(value))
}

async function loadGenerationHistory() {
  if (!props.asset || variantDraft.value?.is_new) {
    generationHistory.value = []
    return
  }
  loadingHistory.value = true
  try {
    generationHistory.value = (await api.assetGenerationHistory(props.asset.id, selectedVariant.value?.id)).data
  } catch (error) {
    notice.error(tr('生成记录加载失败：{p0}', { p0: (error as Error).message }))
  } finally {
    loadingHistory.value = false
  }
}

function recordReferenceSummary(record: AssetGenerationRecord): string {
  const bindings = record.image_reference_bindings || []
  if (bindings.length) {
    const labels = bindings
      .map(item => `${tr('参考图')} ${item.image_number}${item.name ? `（${item.name}）` : ''}`)
      .join('、')
    return tr('已引用：{p0}', { p0: labels })
  }
  const count = record.reference_images?.length || 0
  return count ? tr('已引用：{p0} 张参考图', { p0: count }) : ''
}

async function refreshGeneratedResult(assetId: number, variantId?: number) {
  const refreshedAsset = (await api.asset(assetId)).data
  promptSourceAsset.value = refreshedAsset
  emit('saved', refreshedAsset)

  if (variantId) {
    const variants = (await api.assetVariants(assetId)).data
    const refreshedVariant = variants.find(item => item.id === variantId)
    if (refreshedVariant) {
      suppressAutoSaveForTick()
      selectedVariant.value = refreshedVariant
      variantDraft.value = {
        id: refreshedVariant.id,
        name: refreshedVariant.name,
        description: refreshedVariant.description || '',
        chapter_numbers: refreshedVariant.chapter_numbers || [],
        is_new: false,
      }
      variantStripRef.value?.upsertVariant(refreshedVariant)
    }
  }
  await loadGenerationHistory()
}

async function generateAndTrack(assetId: number, variantId?: number, references: string[] = []) {
  generationController?.abort()
  const controller = new AbortController()
  generationController = controller
  generationRequested.value = true
  generationError.value = ''
  generationTask.value = null

  try {
    const submitted = (await requestAssetGeneration(assetId, variantId, references)).data
    emit('generation-started', { asset_id: assetId, variant_id: variantId, task_id: submitted.id, status: submitted.status })
    if (controller.signal.aborted) return
    generationTask.value = submitted
    saving.value = false
    await loadGenerationHistory()

    const completed = terminalGenerationStatuses.has(submitted.status)
      ? submitted
      : await pollUntilTerminal(async () => {
          const task = (await api.task(submitted.id)).data
          generationTask.value = task
          return task
        }, {
          signal: controller.signal,
          intervalMs: 1500,
          terminalStatuses: terminalGenerationStatuses,
        })

    if (controller.signal.aborted) return
    generationTask.value = completed
    if (completed.status !== TaskStatusEnum.COMPLETED) {
      generationError.value = completed.error_message || (completed.status === TaskStatusEnum.CANCELLED ? tr('生成任务已取消') : tr('图片生成失败，请查看生成记录'))
      await loadGenerationHistory()
      notice.error(parseGenerationError(generationError.value).summary)
      return
    }

    await refreshGeneratedResult(assetId, variantId)
    generationRequested.value = false
    notice.success(variantId ? tr('「{p0}」已生成', { p0: currentImageName.value }) : tr('{p0}参考图已生成', { p0: config.value.label }))
  } catch (error) {
    if (isAbortError(error)) return
    generationError.value = (error as Error).message || tr('生成任务提交失败')
    generationTask.value = null
    notice.error(parseGenerationError(generationError.value).summary)
  } finally {
    if (generationController === controller) generationController = null
  }
}

async function loadReferencePrompt() {
  if (!props.asset) return
  try {
    const source = (await api.asset(props.asset.id)).data
    if (!props.open || props.asset?.id !== source.id) return
    promptSourceAsset.value = source
    const metadata = source.metadata && typeof source.metadata === 'object'
      ? source.metadata as Record<string, unknown>
      : {}
    const libraryAssetId = Number(metadata.source_asset_id)
    if (metadata.library_source === 'project' && libraryAssetId > 0 && libraryAssetId !== source.id
      && /\/derivatives\/[^/]+-thumbnail\.webp(?:[?#]|$)/i.test(source.main_image || '')) {
      const libraryAsset = await api.asset(libraryAssetId).then(response => response.data).catch(() => null)
      if (props.open && props.asset?.id === source.id && promptSourceAsset.value?.main_image === source.main_image && libraryAsset?.main_image
        && source.main_image === (libraryAsset.main_image_thumbnail || imageDerivativeUrl(libraryAsset.main_image))) {
        libraryOriginal.value = { thumbnail: source.main_image, original: libraryAsset.main_image }
      }
    }
    if (!selectedVariant.value && !promptTouched.value) {
      const characterMetadata = resolveCharacterFormMetadata(source)
      if (!gender.value) gender.value = characterMetadata.gender
      if (!age.value) age.value = characterMetadata.ageGroup
    }
    const preview = await api.referencePromptPreview({
      asset_type: source.asset_type,
      canonical_name: source.canonical_name,
      base_traits: source.base_traits,
      description: source.description,
      metadata: {
        ...metadata,
        reference_layout: referenceLayout.value,
      },
      aspect_ratio: imageParameters.value.aspectRatio,
    })
    if (props.open && props.asset?.id === source.id) {
      const previousLanguage = promptLanguage.value
      promptLanguage.value = preview.data.prompt_language
      if (!variantDraft.value && !promptTouched.value) {
        prompt.value = preview.data.prompt
      } else if (variantDraft.value && previousLanguage !== preview.data.prompt_language) {
        const formKey = activeFormKey()
        const previousLine = initializedVariantRefs.get(formKey)
        const nextLine = buildEditableAutoReferencePrompt()
        if (previousLine && nextLine && prompt.value.includes(previousLine)) {
          prompt.value = prompt.value.replace(previousLine, nextLine)
          initializedVariantRefs.set(formKey, nextLine)
          const cached = formDrafts.get(formKey)
          if (cached) formDrafts.set(formKey, { ...cached, base_traits: prompt.value })
        }
      }
    }
  } catch (error) {
    notice.error(tr('提示词预览失败：{p0}', { p0: (error as Error).message }))
  }
}

function appendLibraryItems(items: LibraryItem[]) {
  const existing = new Set(libraryItems.value.map(item => item.key))
  libraryItems.value.push(...items.filter(item => !existing.has(item.key)))
}

async function loadPublicPage(page: number) {
  if (props.kind !== 'character') return
  const response = await api.digitalHumans(page)
  publicPage.value = response.data.pagination.page
  publicPages.value = response.data.pagination.pages
  appendLibraryItems(response.data.items.map(item => ({
    key: `public-${item.id}`,
    name: item.occupation || tr('公共数字人'),
    detail: tr('{p0} · {p1} · {p2} 岁', { p0: item.country, p1: item.gender, p2: item.age }),
    image: item.image_url,
    source: 'public' as const,
    human: item,
  })))
}

async function loadProjectPage(page: number) {
  const response = await api.assetLibrary(config.value.type, page, 24)
  projectPage.value = response.data.pagination.page
  projectPages.value = response.data.pagination.pages
  appendLibraryItems(projectImageItems(response.data.items))
}

function projectImageItems(items: Asset[]): LibraryItem[] {
  return items
    .filter(item => item.id !== props.asset?.id && item.main_image)
    .map(item => ({
      key: `project-${item.id}`,
      name: item.canonical_name,
      detail: item.description || tr('其他项目资产'),
      image: item.main_image || '',
      thumbnail: item.main_image_thumbnail || undefined,
      source: 'project' as const,
      asset: item,
    }))
}

async function loadLibraryProjects() {
  if (libraryProjectsLoaded.value || libraryProjectsLoading.value) return
  const revision = ++libraryProjectsRevision
  libraryProjectsLoading.value = true
  try {
    const { data } = await catalogApi.projects()
    if (revision === libraryProjectsRevision) {
      libraryProjects.value = data.items
      libraryProjectsLoaded.value = true
    }
  } catch (error) {
    if (revision === libraryProjectsRevision) notice.error((error as Error).message)
  } finally {
    if (revision === libraryProjectsRevision) libraryProjectsLoading.value = false
  }
}

async function selectLibraryProject(projectId: string) {
  const revision = ++projectLibraryRevision
  libraryProjectId.value = projectId
  projectLibraryItems.value = []
  projectLibraryError.value = ''
  projectLibraryLoading.value = Boolean(projectId)
  selectedLibraryKey.value = ''
  if (!projectId) return
  if (props.kind === 'character') libraryScope.value = 'project'
  try {
    const { data } = props.kind === 'character'
      ? await catalogApi.projectCharacters(Number(projectId))
      : await catalogApi.projectAssets(Number(projectId), config.value.type)
    if (revision === projectLibraryRevision) projectLibraryItems.value = projectImageItems(data.items)
  } catch (error) {
    if (revision === projectLibraryRevision) projectLibraryError.value = (error as Error).message
  } finally {
    if (revision === projectLibraryRevision) projectLibraryLoading.value = false
  }
}

function ensureProjectFilterReady() {
  if (props.kind !== 'character' || libraryScope.value === 'project') {
    void loadLibraryProjects()
  }
}

function selectLibraryScope(scope: LibraryScope) {
  libraryScope.value = scope
  if (scope !== 'project' && libraryProjectId.value) void selectLibraryProject('')
  if (scope === 'project') void loadLibraryProjects()
}

async function loadSources() {
  loadingLibrary.value = true
  if (mode.value === 'library') ensureProjectFilterReady()
  try {
    const configPromise = api.imageGenerationModels()
    await Promise.all([
      props.kind === 'character' ? loadPublicPage(1) : Promise.resolve(),
      loadProjectPage(1),
      loadGenerationHistory(),
    ])
    const configResponse = await configPromise
    models.value = configResponse.data
    if (!models.value.some(item => String(item.config_id) === modelId.value)) {
      modelId.value = String(models.value[0]?.config_id || '')
    }
    await loadReferencePrompt()
    formHydrated.value = true
  } catch (error) {
    notice.error((error as Error).message)
  } finally {
    loadingLibrary.value = false
  }
}

async function loadMoreLibrary() {
  if (loadingLibrary.value || loadingMoreLibrary.value || !libraryHasMore.value) return
  loadingMoreLibrary.value = true
  try {
    const requests: Promise<void>[] = []
    if (libraryScope.value !== 'project' && publicHasMore.value) requests.push(loadPublicPage(publicPage.value + 1))
    if (libraryScope.value !== 'public' && projectHasMore.value) requests.push(loadProjectPage(projectPage.value + 1))
    await Promise.all(requests)
  } catch (error) {
    notice.error((error as Error).message)
  } finally {
    loadingMoreLibrary.value = false
  }
}

function onLibraryScroll(event: Event) {
  const target = event.currentTarget as HTMLElement
  if (target.scrollHeight - target.scrollTop - target.clientHeight < 140) void loadMoreLibrary()
}

function currentMaxReferenceImages(): number | null {
  const configured = selectedModel.value?.capabilities.max_reference_images
  return configured === undefined ? 10 : configured
}

function currentReferenceImageMaxSizeMb(): number | null {
  const configured = selectedModel.value?.capabilities.reference_image_max_size_mb
  return configured === undefined ? 30 : configured
}

function acceptFile(file?: File) {
  if (!file) return
  if (!['image/jpeg', 'image/png', 'image/webp'].includes(file.type)) {
    notice.info(tr('仅支持 JPG、PNG 格式'))
    return
  }
  const maxSizeMb = currentReferenceImageMaxSizeMb()
  if (maxSizeMb !== null && file.size > maxSizeMb * 1024 * 1024) {
    notice.info(tr('单张参考图片不能超过 {p0}MB', { p0: maxSizeMb }))
    return
  }
  uploadFile.value = file
  if (uploadPreview.value) URL.revokeObjectURL(uploadPreview.value)
  uploadPreview.value = URL.createObjectURL(file)
  if (!name.value) name.value = file.name.replace(/\.[^.]+$/, '')
}

function onDrop(event: DragEvent) {
  dragging.value = false
  acceptFile(event.dataTransfer?.files[0])
}

function acceptReferenceFiles(files?: FileList | File[]) {
  if (!files) return
  const maxRefs = currentMaxReferenceImages()
  if (maxRefs !== null && maxRefs <= 0) {
    notice.info(tr('当前生图模型不支持参考图片'))
    return
  }
  const incoming = Array.from(files)
  const available = maxRefs === null ? incoming.length : Math.max(0, maxRefs - effectiveReferenceCount.value)
  const accepted = incoming.slice(0, available)
  if (maxRefs !== null && incoming.length > available) {
    notice.info(tr('资产设定图最多支持 {p0} 张参考图片', { p0: maxRefs }))
  }
  const maxSizeMb = currentReferenceImageMaxSizeMb()
  accepted.forEach((file) => {
    if (!['image/jpeg', 'image/png', 'image/webp'].includes(file.type)) {
      notice.info(tr('{p0} 不是 JPG 或 PNG 图片', { p0: file.name }))
      return
    }
    if (maxSizeMb !== null && file.size > maxSizeMb * 1024 * 1024) {
      notice.info(tr('单张参考图片不能超过 {p0}MB', { p0: maxSizeMb }))
      return
    }
    pendingReferenceImages.value.push({ file, previewUrl: URL.createObjectURL(file) })
  })
}

function removeReferenceImage(index: number) {
  referenceRevision.value++
  prompt.value = prompt.value.replace(/@\{参考图(\d+)\}/g, (marker, number: string) => {
    const reference = Number(number) - 1
    if (reference === index) return ''
    return reference > index ? `@{参考图${reference}}` : marker
  })
  if (index < referenceImages.value.length) {
    referenceImages.value.splice(index, 1)
    return
  }
  const pendingIndex = index - referenceImages.value.length
  const pending = pendingReferenceImages.value[pendingIndex]
  if (!pending) return
  URL.revokeObjectURL(pending.previewUrl)
  pendingReferenceImages.value.splice(pendingIndex, 1)
}

function addReferenceImage(url: string) {
  if (!url) return
  if (referenceImages.value.includes(url)) return
  const maxRefs = currentMaxReferenceImages()
  if (maxRefs !== null && maxRefs <= 0) {
    notice.info(tr('当前生图模型不支持参考图片'))
    return
  }
  if (maxRefs !== null && effectiveReferenceCount.value >= maxRefs) {
    notice.info(tr('资产设定图最多支持 {p0} 张参考图片', { p0: maxRefs }))
    return
  }
  // Persisted entries precede pending uploads, so keep existing prompt bindings aligned.
  const position = referenceImages.value.length
  if (pendingReferenceImages.value.length) referenceRevision.value++
  prompt.value = prompt.value.replace(/@\{参考图(\d+)\}/g, (marker, number: string) =>
    Number(number) > position ? `@{参考图${Number(number) + 1}}` : marker)
  referenceImages.value.push(url)
}

function chooseReferenceResources(items: CatalogResource[]) {
  for (const item of items) addReferenceImage(item.url)
  resourcePickerOpen.value = false
}

function updatePrompt(value: string) {
  prompt.value = value
  promptTouched.value = true
}

function setSceneReferenceLayout(nextLayout: SceneReferenceLayout) {
  if (props.kind !== 'scene') return
  promptTouched.value = true
  referenceLayout.value = nextLayout
  if (prompt.value.trim()) {
    prompt.value = applySceneReferenceLayout(
      prompt.value,
      nextLayout,
      imageParameters.value.aspectRatio,
      promptLanguage.value,
    )
  }
}

async function prepareReferenceImages() {
  if (!pendingReferenceImages.value.length) return [...referenceImages.value]
  const configId = selectedModel.value?.config_id
  const uploaded = await Promise.all(pendingReferenceImages.value.map(item => api.upload(item.file, configId)))
  pendingReferenceImages.value.forEach(item => URL.revokeObjectURL(item.previewUrl))
  pendingReferenceImages.value = []
  referenceImages.value = [
    ...referenceImages.value,
    ...uploaded.map(persistedMediaRef),
  ].slice(0, 10)
  return [...referenceImages.value]
}

function requestAssetGeneration(assetId: number, variantId: number | undefined, references: string[]) {
  if (references.length) return api.generateAsset(assetId, variantId, references)
  if (variantId !== undefined) return api.generateAsset(assetId, variantId)
  return api.generateAsset(assetId)
}

function onWindowKeydown(event: KeyboardEvent) {
  if (event.key !== 'Escape' || event.repeat || !props.open || event.defaultPrevented) return
  if (annotationOpen.value || resourcePickerOpen.value) return
  if (referenceSource.value) {
    referenceSource.value = null
    return
  }
  if (lightboxImage.value) {
    event.preventDefault()
    closeImageLightbox()
    return
  }
  if (isPanelMode.value) return
  event.preventDefault()
  emit('close')
}

function buildBaseAssetMetadata(
  existingMetadata: Record<string, unknown>,
  snapshot: AssetEditorFormSnapshot = captureFormSnapshot(),
): Record<string, unknown> {
  const groupPortrait = props.kind === 'character' && snapshot.reference_layout === 'group_portrait'
  const metadata: Record<string, unknown> = {
    ...existingMetadata,
    creation_mode: snapshot.creation_mode,
    clarity: snapshot.image_parameters.clarity,
    aspect_ratio: snapshot.image_parameters.aspect_ratio,
    resolution: snapshot.image_parameters.clarity,
    output_format: snapshot.image_parameters.output_format,
    generation_count: 1,
    model_config_id: snapshot.model_config_id || undefined,
    generation_reference_images: [...snapshot.generation_reference_images],
  }
  if (props.kind === 'character') {
    Object.assign(metadata, {
      gender: groupPortrait ? '' : snapshot.gender,
      age_group: groupPortrait ? '' : snapshot.age_group,
      voice: groupPortrait ? '' : snapshot.voice,
      voice_reference_id: groupPortrait ? null : snapshot.voice_reference_id,
      reference_layout: snapshot.reference_layout,
    })
  } else if (props.kind === 'scene') {
    metadata.reference_layout = snapshot.reference_layout === SCENE_SINGLE_VIEW ? SCENE_SINGLE_VIEW : SCENE_FOUR_VIEW
  }
  return metadata
}

async function selectVoiceReference(reference: AudioReference | null) {
  const previousVoice = voice.value
  const previousReferenceId = voiceReferenceId.value
  const nextVoice = reference?.nickname || ''
  const nextReferenceId = reference?.id ?? null
  const shouldPersist = Boolean(props.asset && !variantDraft.value?.is_new)
  if (shouldPersist) voiceSaving.value = true
  voice.value = nextVoice
  voiceReferenceId.value = nextReferenceId
  if (!props.asset || variantDraft.value?.is_new) {
    voicePickerOpen.value = false
    return
  }
  try {
    if (selectedVariant.value) {
      const variantMetadata = asRecord(selectedVariant.value.metadata)
      const editorForm = asRecord(variantMetadata[VARIANT_EDITOR_FORM_KEY])
      const updated = (await api.updateAssetVariant(props.asset.id, selectedVariant.value.id, {
        metadata: {
          ...variantMetadata,
          voice: nextVoice,
          voice_reference_id: nextReferenceId,
          [VARIANT_EDITOR_FORM_KEY]: {
            ...editorForm,
            voice: nextVoice,
            voice_reference_id: nextReferenceId,
          },
        },
      })).data
      selectedVariant.value = updated
      variantStripRef.value?.upsertVariant(updated)
    } else {
      const existingMetadata = asRecord((promptSourceAsset.value || props.asset).metadata)
      const updated = (await api.updateAsset(props.asset.id, {
        metadata: {
          ...existingMetadata,
          voice: nextVoice,
          voice_reference_id: nextReferenceId,
        },
      })).data
      promptSourceAsset.value = updated
      emit('saved', updated)
    }
    voicePickerOpen.value = false
    notice.success(reference
      ? tr('已为“{p0}”设置音色', { p0: name.value || props.asset.canonical_name })
      : tr('已清除音色'))
  } catch (error) {
    voice.value = previousVoice
    voiceReferenceId.value = previousReferenceId
    notice.error(tr('音色保存失败：{p0}', { p0: (error as Error).message }))
  } finally {
    voiceSaving.value = false
  }
}

async function autoDesignVoice() {
  const asset = promptSourceAsset.value || props.asset
  const variant = selectedVariant.value
  const key = activeFormKey()
  if (!asset || variantDraft.value?.is_new || autoDesigning.value || voiceSaving.value || autoSaving.value || saving.value) return

  const metadata = asRecord((variant || asset).metadata)
  const editorForm = asRecord(metadata[VARIANT_EDITOR_FORM_KEY])
  const referenceId = Number('voice_reference_id' in metadata ? metadata.voice_reference_id : editorForm.voice_reference_id)
  const expectedVoiceReferenceId = referenceId > 0 ? referenceId : null
  const currentVoice = 'voice' in metadata ? metadata.voice : editorForm.voice
  const expectedVoice = typeof currentVoice === 'string' ? currentVoice.trim() : ''
  const targetName = variant ? `${asset.canonical_name} · ${variant.name}` : asset.canonical_name
  if (expectedVoiceReferenceId || expectedVoice) {
    const confirmed = await appConfirm({
      title: tr('替换“{p0}”的音色？', { p0: targetName }),
      message: tr('生成成功后将绑定新音色。原音色仍可在音色库中选用。'),
      confirmLabel: tr('生成并替换'),
      tone: 'warning',
    })
    if (!confirmed) return
  }
  if (!props.open || props.asset?.id !== asset.id || activeFormKey() !== key || autoDesigning.value
    || voiceSaving.value || autoSaving.value || saving.value) return

  autoDesigning.value = true
  try {
    const { data } = await api.autoDesignVoice({
      asset_id: asset.id,
      variant_id: variant?.id ?? null,
      expected_voice_reference_id: expectedVoiceReferenceId,
      expected_voice: expectedVoice,
    })
    if (props.asset?.id === asset.id) {
      if (variant) {
        const latest = ownVariants.value.find(item => item.id === variant.id) || variant
        const updated = { ...latest, metadata: data.metadata }
        variantStripRef.value?.upsertVariant(updated)
        if (selectedVariant.value?.id === variant.id) selectedVariant.value = updated
      } else {
        const updated = { ...(promptSourceAsset.value || asset), metadata: data.metadata }
        promptSourceAsset.value = updated
        emit('saved', updated)
      }
      const nextVoice = { voice: data.reference.nickname, voice_reference_id: data.reference.id }
      const snapshot = formDrafts.get(key)
      if (snapshot) formDrafts.set(key, { ...snapshot, ...nextVoice })
      if (props.open && activeFormKey() === key) {
        voice.value = nextVoice.voice
        voiceReferenceId.value = nextVoice.voice_reference_id
      }
    }
    notice.success(tr('已为“{p0}”设计并绑定音色', { p0: targetName }))
  } catch (error) {
    notice.error((error as Error).message || tr('音色设计失败，请重试'))
  } finally {
    autoDesigning.value = false
    if (deferredVoiceAutosave && props.asset) scheduleAutoSave()
    deferredVoiceAutosave = false
  }
}

function buildVariantMetadata(
  existingMetadata: Record<string, unknown>,
  snapshot: AssetEditorFormSnapshot,
  generationReferenceImages: string[],
): Record<string, unknown> {
  return {
    ...existingMetadata,
    creation_mode: snapshot.creation_mode,
    clarity: snapshot.image_parameters.clarity,
    aspect_ratio: snapshot.image_parameters.aspect_ratio,
    resolution: snapshot.image_parameters.clarity,
    output_format: snapshot.image_parameters.output_format,
    generation_count: snapshot.image_parameters.generation_count,
    model_config_id: snapshot.model_config_id || undefined,
    gender: snapshot.gender,
    age_group: snapshot.age_group,
    voice: snapshot.voice,
    voice_reference_id: snapshot.voice_reference_id,
    reference_layout: snapshot.reference_layout,
    generation_reference_images: generationReferenceImages,
    identity_reference_omitted: snapshot.identity_reference_omitted ?? false,
    [VARIANT_EDITOR_FORM_KEY]: snapshot,
  }
}

type PendingAutoSaveContext = {
  asset: Asset | null | undefined
  sourceAsset: Asset | null
  variant: AssetVariant | null
  draft: AssetVariantDraft | null
  snapshot: AssetEditorFormSnapshot
  hasPendingReferences: boolean
  hydrated: boolean
}

function captureAutoSaveContext(
  targetAsset: Asset | null | undefined = props.asset,
  sourceAsset: Asset | null = promptSourceAsset.value,
): PendingAutoSaveContext {
  return {
    asset: targetAsset,
    sourceAsset,
    variant: selectedVariant.value,
    draft: variantDraft.value
      ? { ...variantDraft.value, chapter_numbers: [...variantDraft.value.chapter_numbers] }
      : null,
    snapshot: captureFormSnapshot(),
    hasPendingReferences: pendingReferenceImages.value.length > 0,
    hydrated: formHydrated.value,
  }
}

async function persistEdits(context: PendingAutoSaveContext = captureAutoSaveContext()) {
  const targetAsset = context.asset
  const sourceAsset = context.sourceAsset
  if (!targetAsset || !context.hydrated) return
  if (autoDesigning.value) {
    deferredVoiceAutosave = true
    return
  }
  if (autoSaving.value) {
    queuedAutoSaveContext = context
    return
  }
  if (voiceSaving.value || saving.value || generationRunning.value) return
  if (context.hasPendingReferences || context.snapshot.creation_mode !== 'ai') return
  const run = async () => {
    let savedVariant: AssetVariant | null = null
    let savedAsset: Asset | null = null
    if (context.variant && context.draft && !context.draft.is_new) {
      if (!context.draft.name.trim()) return
      const targetId = targetAsset.id
      const targetVariant = context.variant
      const snapshot = context.snapshot
      const metadata = buildVariantMetadata(
        asRecord(targetVariant.metadata),
        snapshot,
        snapshot.generation_reference_images,
      )
      const variantPayload: Partial<AssetVariant> & { name: string } = {
        name: context.draft.name.trim(),
        description: context.draft.description,
        chapter_numbers: context.draft.chapter_numbers,
        base_traits: snapshot.base_traits,
        images: targetVariant.images || [],
        metadata,
      }
      autoSaving.value = true
      try {
        const updated = (await api.updateAssetVariant(
          targetId,
          targetVariant.id,
          variantPayload,
          targetVariant.base_traits ?? null,
        )).data
        savedVariant = updated
        formDrafts.set(`variant:${updated.id}`, snapshot)
        if (props.asset?.id === targetId) {
          variantStripRef.value?.syncVariant(updated)
          if (selectedVariant.value?.id === updated.id) {
            selectedVariant.value = updated
          }
        }
      } catch (error) {
        notice.error((error as Error).message || tr('自动保存失败，草稿已保留'))
      } finally {
        autoSaving.value = false
      }
    } else if (!context.variant && !context.draft) {
      if (!context.snapshot.canonical_name.trim()) return
      const targetId = targetAsset.id
      const expectedBaseTraits = (sourceAsset?.id === targetId ? sourceAsset : targetAsset).base_traits ?? null
      const existingMetadata = targetAsset.metadata && typeof targetAsset.metadata === 'object'
        ? targetAsset.metadata as Record<string, unknown>
        : {}
      const payload: Partial<Asset> = {
        asset_type: config.value.type,
        canonical_name: context.snapshot.canonical_name.trim(),
        description: context.snapshot.description.trim(),
        base_traits: context.snapshot.prompt_touched
          ? context.snapshot.base_traits.trim()
          : (sourceAsset?.id === targetId ? sourceAsset?.base_traits : targetAsset.base_traits) || context.snapshot.base_traits.trim(),
        metadata: buildBaseAssetMetadata(existingMetadata, context.snapshot),
        is_global: false,
      }
      autoSaving.value = true
      try {
        const response = await api.updateAsset(targetId, payload, expectedBaseTraits)
        savedAsset = response.data
        if (props.asset?.id === targetId) {
          promptSourceAsset.value = response.data
        }
        if (isPanelMode.value) {
          emit('saved', response.data)
        }
      } catch (error) {
        notice.error((error as Error).message || tr('自动保存失败，草稿已保留'))
      } finally {
        autoSaving.value = false
      }
    }
    const nextContext = queuedAutoSaveContext
    queuedAutoSaveContext = null
    if (nextContext) {
      if (savedVariant && nextContext.variant?.id === savedVariant.id) {
        nextContext.variant = savedVariant
      }
      if (savedAsset && nextContext.asset?.id === savedAsset.id) {
        nextContext.sourceAsset = savedAsset
      }
      await persistEdits(nextContext)
    }
  }
  const task = run()
  inFlightAutoSave = task
  try {
    await task
  } finally {
    if (inFlightAutoSave === task) inFlightAutoSave = null
  }
}

function scheduleAutoSave() {
  if (autoSaveTimer) clearTimeout(autoSaveTimer)
  autoSaveTimer = setTimeout(() => {
    autoSaveTimer = null
    void persistEdits()
  }, 600)
}

async function submit(regenerate = false) {
  if (!canSubmit.value || saving.value || generationRunning.value || autoDesigning.value) return
  if (autoSaveTimer) {
    clearTimeout(autoSaveTimer)
    autoSaveTimer = null
  }
  queuedAutoSaveContext = null
  if (regenerate) {
    generationRequested.value = true
    generationError.value = ''
  } else {
    generationRequested.value = false
    generationError.value = ''
  }
  saving.value = true
  try {
    if (inFlightAutoSave) {
      await inFlightAutoSave
      if (!props.open) return
    }
    const generationReferenceImages = mode.value === 'ai'
      ? await prepareReferenceImages()
      : [...referenceImages.value]
    if (props.asset && variantDraft.value) {
      const draft = variantDraft.value
      const variant = selectedVariant.value
      const snapshot = captureFormSnapshot()
      const existingMetadata = asRecord(variant?.metadata)
      const metadata = buildVariantMetadata(existingMetadata, snapshot, generationReferenceImages)
      let images = variant?.images || []
      if (snapshot.creation_mode === 'upload' && uploadFile.value) {
        const uploaded = await api.upload(uploadFile.value)
        images = [persistedMediaRef(uploaded), ...images.filter(Boolean)]
      } else if (snapshot.creation_mode === 'library' && selectedLibrary.value?.image) {
        images = [selectedLibrary.value.image, ...images.filter(image => image !== selectedLibrary.value?.image)]
        metadata.library_source = selectedLibrary.value.source
        metadata.source_asset_id = selectedLibrary.value.asset?.id || selectedLibrary.value.human?.asset_id
      }
      const variantPayload: Partial<AssetVariant> & { name: string } = {
        name: draft.name.trim(),
        description: variant ? draft.description : (draft.description || undefined),
        chapter_numbers: draft.chapter_numbers,
        base_traits: snapshot.base_traits,
        images,
        metadata,
      }
      const updated = variant
        ? (await api.updateAssetVariant(props.asset.id, variant.id, variantPayload, variant.base_traits ?? null)).data
        : (await api.createAssetVariant(props.asset.id, variantPayload)).data
      suppressAutoSaveForTick()
      selectedVariant.value = updated
      variantDraft.value = {
        id: updated.id,
        name: updated.name,
        description: updated.description || '',
        chapter_numbers: updated.chapter_numbers || [],
        is_new: false,
      }
      variantStripRef.value?.upsertVariant(updated)
      formDrafts.set(`variant:${updated.id}`, snapshot)
      if (regenerate) {
        await generateAndTrack(props.asset.id, updated.id, generationReferenceImages)
        return
      }
      notice.success(tr('「{p0}」版本已保存', { p0: updated.name }))
      if (!isPanelMode.value) emit('close')
      return
    }

    let assetName = name.value.trim()
    let assetDescription = description.value.trim()
    let mainImage: string | undefined = recoveredLibraryImage.value || undefined
    let imageSource = props.asset?.image_source ?? 1
    const existingMetadata = props.asset?.metadata && typeof props.asset.metadata === 'object'
      ? props.asset.metadata as Record<string, unknown>
      : {}
    const metadata: Record<string, unknown> = {
      ...existingMetadata,
      creation_mode: mode.value,
      clarity: imageParameters.value.clarity,
      aspect_ratio: imageParameters.value.aspectRatio,
      resolution: imageParameters.value.clarity,
      output_format: imageParameters.value.outputFormat,
      generation_count: 1,
      model_config_id: Number(modelId.value) || undefined,
      generation_reference_images: generationReferenceImages,
    }

    if (props.kind === 'character') {
      Object.assign(metadata, {
        gender: isGroupPortrait.value ? '' : gender.value,
        age_group: isGroupPortrait.value ? '' : age.value,
        voice: isGroupPortrait.value ? '' : voice.value,
        voice_reference_id: isGroupPortrait.value ? null : voiceReferenceId.value,
        reference_layout: referenceLayout.value,
      })
    } else if (props.kind === 'scene') {
      metadata.reference_layout = referenceLayout.value === SCENE_SINGLE_VIEW ? SCENE_SINGLE_VIEW : SCENE_FOUR_VIEW
    }

    if (mode.value === 'upload' && uploadFile.value) {
      const uploaded = await api.upload(uploadFile.value)
      mainImage = persistedMediaRef(uploaded)
      imageSource = 2
    }

    if (mode.value === 'library' && selectedLibrary.value) {
      const selected = selectedLibrary.value
      if (!props.asset) {
        assetName = selected.name
        assetDescription = selected.asset?.description || selected.detail
      }
      mainImage = selected.image
      imageSource = 2
      metadata.library_source = selected.source
      metadata.source_asset_id = selected.asset?.id || selected.human?.asset_id
      if (selected.human && !props.asset) Object.assign(metadata, { gender: selected.human.gender, age: selected.human.age, country: selected.human.country, occupation: selected.human.occupation })
    }

    const payload: Partial<Asset> = {
      asset_type: config.value.type,
      canonical_name: assetName,
      description: assetDescription,
      base_traits: promptTouched.value
        ? prompt.value.trim()
        : promptSourceAsset.value?.base_traits || prompt.value.trim(),
      main_image: mainImage,
      image_source: imageSource,
      metadata,
      is_global: false,
    }
    const response = props.asset
      ? await api.updateAsset(props.asset.id, payload, (promptSourceAsset.value || props.asset).base_traits ?? null)
      : await api.createAsset({ ...payload, novel_id: props.novelId, ...(props.chapterId ? { chapter_id: props.chapterId } : {}) } as Partial<Asset> & { novel_id: number; chapter_id?: number; asset_type: number; canonical_name: string })

    if (props.asset) {
      promptSourceAsset.value = response.data
      emit('saved', response.data)
      if (regenerate) {
        await generateAndTrack(response.data.id, undefined, generationReferenceImages)
        return
      }
      if (isPanelMode.value && mode.value === 'upload') {
        uploadFile.value = null
        if (uploadPreview.value) URL.revokeObjectURL(uploadPreview.value)
        uploadPreview.value = ''
      }
      notice.success(tr('{p0}已更新', { p0: config.value.label }))
    } else if (mode.value === 'ai') {
      const submitted = (await requestAssetGeneration(response.data.id, undefined, generationReferenceImages)).data
      notice.success(tr('{p0}已创建，正在生成参考图', { p0: config.value.label }))
      emit('created', response.data)
      emit('generation-started', { asset_id: response.data.id, task_id: submitted.id, status: submitted.status })
    } else {
      notice.success(tr('{p0}已添加', { p0: config.value.label }))
      emit('created', response.data)
    }
    if (!isPanelMode.value) emit('close')
  } catch (error) {
    notice.error((error as Error).message)
  } finally {
    saving.value = false
  }
}

watch(() => props.open, value => {
  if (!value) {
    if (autoSaveTimer) {
      clearTimeout(autoSaveTimer)
      autoSaveTimer = null
      void persistEdits()
    }
    generationController?.abort()
    generationController = null
    closeImageLightbox()
    annotationOpen.value = false
    if (!isPanelMode.value) document.body.style.overflow = previousBodyOverflow
    return
  }
  if (!isPanelMode.value) {
    previousBodyOverflow = document.body.style.overflow
    document.body.style.overflow = 'hidden'
  }
  reset()
  void loadSources()
})
watch(mode, value => {
  if (props.open && value === 'library') ensureProjectFilterReady()
})
watch(() => [props.initialMode, props.modeTrigger] as const, ([nextMode]) => {
  if (props.open && nextMode) mode.value = nextMode
})
watch(() => props.kind, () => { if (props.open) { reset(); void loadSources() } })
watch(() => props.asset?.id, (_nextId, prevId) => {
  if (!props.open) return
  if (autoSaveTimer && prevId !== undefined) {
    clearTimeout(autoSaveTimer)
    autoSaveTimer = null
    const prevAsset = promptSourceAsset.value?.id === prevId ? promptSourceAsset.value : null
    if (prevAsset) void persistEdits(captureAutoSaveContext(prevAsset, prevAsset))
  }
  reset()
  void loadSources()
})
watch(() => props.asset?.main_image, () => {
  if (!props.open || !props.asset) return
  libraryOriginal.value = null
  promptSourceAsset.value = props.asset
  void loadGenerationHistory()
})
watch([referenceLayout, () => imageParameters.value.aspectRatio], () => {
  if (props.open && props.asset && !promptTouched.value) void loadReferencePrompt()
})
watch(selectedModel, model => {
  if (!model) return
  const current = imageParameters.value
  const capabilities = model.capabilities
  imageParameters.value = {
    clarity: capabilities.clarities.includes(current.clarity) ? current.clarity : capabilities.default_clarity,
    aspectRatio: capabilities.aspect_ratios.includes(current.aspectRatio) ? current.aspectRatio : capabilities.default_aspect_ratio,
    outputFormat: capabilities.output_formats.includes(current.outputFormat) ? current.outputFormat : capabilities.default_output_format,
    generationCount: capabilities.generation_counts.includes(current.generationCount) ? current.generationCount : capabilities.default_generation_count,
  }
}, { immediate: true })
watch(
  [
    name,
    description,
    prompt,
    gender,
    age,
    referenceLayout,
    modelId,
    () => referenceImages.value.join('|'),
    () => imageParameters.value.clarity,
    () => imageParameters.value.aspectRatio,
    () => imageParameters.value.outputFormat,
    () => imageParameters.value.generationCount,
    () => variantDraft.value && !variantDraft.value.is_new
      ? `${variantDraft.value.id}|${variantDraft.value.name}|${variantDraft.value.description}|${variantDraft.value.chapter_numbers.join(',')}`
      : '',
  ],
  () => {
    if (!props.open || !props.asset || !formHydrated.value || voiceSaving.value || suppressAutoSaveCount > 0) return
    if (variantDraft.value?.is_new) return
    if (autoDesigning.value) deferredVoiceAutosave = true
    else scheduleAutoSave()
  },
)
onMounted(() => {
  window.addEventListener('keydown', onWindowKeydown)
  if (props.open) {
    if (!isPanelMode.value) {
      previousBodyOverflow = document.body.style.overflow
      document.body.style.overflow = 'hidden'
    }
    reset()
    void loadSources()
  }
})
onUnmounted(() => {
  ++projectLibraryRevision
  ++libraryProjectsRevision
  if (autoSaveTimer) clearTimeout(autoSaveTimer)
  generationController?.abort()
  pendingReferenceImages.value.forEach(item => URL.revokeObjectURL(item.previewUrl))
  window.removeEventListener('keydown', onWindowKeydown)
  if (!isPanelMode.value) document.body.style.overflow = previousBodyOverflow
})
</script>

<template>
  <Teleport to="body" :disabled="isPanelMode">
    <Transition name="asset-backdrop">
      <div v-if="open && !isPanelMode" class="asset-dialog-backdrop" aria-hidden="true" @click="emit('close')" />
    </Transition>
    <Transition :name="isPanelMode ? 'asset-panel' : 'asset-drawer'" appear>
      <form v-if="open" class="asset-dialog" :class="{ 'is-panel': isPanelMode }" :role="isPanelMode ? 'region' : 'dialog'" :aria-modal="isPanelMode ? undefined : 'true'" aria-labelledby="asset-dialog-title" @submit.prevent="submit(false)">
        <header v-if="isPanelMode" class="asset-dialog__header is-panel-header">
          <div class="asset-panel-heading">
            <h2 id="asset-dialog-title">{{ isEditing ? currentImageName : `${tr('新增')}${config.label}` }}</h2>
            <span class="asset-panel-tag">{{ isEditing ? (selectedVariant ? tr('衍生形态') : tr('主形象')) : config.label }}</span>
            <span v-if="autoSaving" class="asset-panel-autosave" role="status">{{ tr('自动保存中…') }}</span>
          </div>
          <div class="asset-panel-actions">
            <AppButton
              v-if="generatedImage"
              type="button"
              variant="ghost"
              size="sm"
              icon-only
              :loading="downloadingCurrentImage"
              :aria-label="tr('下载当前图片')"
              :title="tr('下载当前图片')"
              @click="downloadCurrentImage"
            ><Download v-if="!downloadingCurrentImage" :size="16" /></AppButton>
            <i v-if="generatedImage" class="asset-panel-divider" aria-hidden="true" />
            <AppButton type="button" variant="ghost" size="sm" icon-only :aria-label="tr('关闭')" :title="tr('关闭')" @click="emit('close')"><X :size="18" /></AppButton>
          </div>
        </header>
        <header v-else class="asset-dialog__header">
          <span class="asset-dialog__icon"><component :is="config.icon" :size="18" /></span>
          <div><span>PROJECT ASSET</span><h2 id="asset-dialog-title">{{ isEditing ? tr('编辑') : tr('新增') }}{{ config.label }}</h2></div>
          <AppButton type="button" variant="ghost" size="sm" icon-only :aria-label="tr('关闭')" @click="emit('close')"><X :size="18" /></AppButton>
        </header>

        <div class="asset-dialog__body">
          <section v-if="isEditing || generatedImage" class="asset-generated-preview" :aria-label="tr('当前图片')">
            <header v-if="!isPanelMode || stageGenerating || generationError">
              <strong>{{ tr('当前图片 ·') }} {{ currentImageName }}</strong>
              <span v-if="stageGenerating || generationError" class="asset-generated-preview__status" :class="{ 'is-error': generationError }">
                <i aria-hidden="true" />{{ generationStatusText }}
              </span>
              <span v-else>{{ generatedImage ? imageInfoLabel(generatedImage, currentImageFormat) : tr('尚未生成') }}</span>
            </header>
            <div class="asset-generated-preview__stage">
              <button
                v-if="isPanelMode && isEditing && (canPrevAsset || canNextAsset)"
                type="button"
                class="asset-stage-nav is-prev"
                :disabled="!canPrevAsset"
                :aria-label="tr('上一个{p0}', { p0: config.label })"
                :title="tr('上一个{p0}', { p0: config.label })"
                @click="emit('prev-asset')"
              ><ChevronLeft :size="18" /></button>
              <div v-if="generatedImage" class="asset-generated-preview__canvas">
                <button type="button" class="asset-generated-preview__viewer" :class="{ 'is-generating': stageGenerating }" :aria-label="tr('放大查看当前图片')" @click="openImageLightbox(generatedImage, tr('{p0}的生成图片', { p0: currentImageName }), currentImageFormat)">
                  <img :key="generatedImage" :src="mediaUrl(generatedImagePreview)" :alt="tr('{p0}的生成图片', { p0: currentImageName })" @error="fallbackImage($event, mediaUrl(generatedImage))" />
                  <span class="asset-generated-preview__zoom"><Maximize2 :size="15" />{{ tr('放大查看') }}</span>
                  <span v-if="stageGenerating" class="asset-generated-preview__overlay" aria-hidden="true">
                    <i><LoaderCircle :size="25" /></i>
                  </span>
                </button>
                <AppButton
                  v-if="canAnnotateCurrentImage"
                  type="button"
                  variant="secondary"
                  size="sm"
                  icon-only
                  class="asset-generated-preview__edit"
                  :aria-label="tr('编辑当前图片标注')"
                  :title="tr('编辑图片')"
                  @click="openAnnotationEditor"
                ><Pencil :size="15" /></AppButton>
              </div>
              <div v-else-if="stageGenerating" class="asset-generated-preview__generating" role="status" aria-live="polite">
                <span class="asset-generated-preview__loader"><LoaderCircle :size="30" /></span>
                <strong>{{ generationStatusText }}</strong>
                <span>{{ generationStatusMessage }}</span>
              </div>
              <div v-else class="asset-generated-preview__empty" role="status"><ImagePlus :size="30" /><strong>{{ tr('暂无图片') }}</strong><span>{{ tr('可以上传或生成该衍生形象') }}</span></div>
              <button
                v-if="isPanelMode && isEditing && (canPrevAsset || canNextAsset)"
                type="button"
                class="asset-stage-nav is-next"
                :disabled="!canNextAsset"
                :aria-label="tr('下一个{p0}', { p0: config.label })"
                :title="tr('下一个{p0}', { p0: config.label })"
                @click="emit('next-asset')"
              ><ChevronRight :size="18" /></button>
            </div>
            <Transition name="asset-generation-status">
              <div v-if="(stageGenerating && generatedImage) || generationError" class="asset-generation-status" :class="{ 'is-error': generationError }" role="status" aria-live="polite">
                <span><LoaderCircle v-if="!generationError" :size="17" /><CircleAlert v-else :size="17" /></span>
                <div>
                  <strong>{{ generationStatusText }}</strong>
                  <small>{{ generationStatusMessage }}</small>
                  <details v-if="parsedGenerationError?.hasTechnicalDetails" class="asset-generation-status__tech">
                    <summary>{{ tr('查看技术详情') }}</summary>
                    <dl v-if="parsedGenerationError.errorCode || parsedGenerationError.requestId || parsedGenerationError.httpStatus">
                      <template v-if="parsedGenerationError.errorCode">
                        <dt>{{ tr('错误码') }}</dt><dd>{{ parsedGenerationError.errorCode }}</dd>
                      </template>
                      <template v-if="parsedGenerationError.httpStatus">
                        <dt>HTTP</dt><dd>{{ parsedGenerationError.httpStatus }}</dd>
                      </template>
                      <template v-if="parsedGenerationError.requestId">
                        <dt>{{ tr('请求编号') }}</dt><dd>{{ parsedGenerationError.requestId }}</dd>
                      </template>
                    </dl>
                    <p>{{ parsedGenerationError.raw }}</p>
                  </details>
                </div>
              </div>
            </Transition>
          </section>

          <AssetVariantStrip
            v-if="isEditing && asset"
            ref="variantStripRef"
            :asset="recoveredLibraryImage ? { ...asset, main_image: recoveredLibraryImage, main_image_thumbnail: null } : asset"
            :initial-variant-id="initialVariantId"
            :draft="variantDraft"
            :chapter-number="chapterNumber"
            :episode-numbers="episodeNumbers"
            @select="selectVariantPreview"
            @draft="updateVariantDraft"
            @loaded="ownVariants = $event"
          />

          <div class="asset-form-grid" :class="{ 'is-character': kind === 'character' && !isGroupPortrait }">
            <label class="asset-field"><span><i>*</i>{{ tr('名称') }}</span><input v-model="name" maxlength="100" :placeholder="tr('请输入')" /></label>
            <label v-if="kind === 'character' && !isGroupPortrait" class="asset-field"><span><i>*</i>{{ tr('性别') }}</span><AppSelect v-model="gender" :options="genderOptions" :ariaLabel="tr('选择性别')" :menu-label="tr('性别')" /></label>
            <label v-if="kind === 'character' && !isGroupPortrait" class="asset-field"><span><i>*</i>{{ tr('年龄') }}</span><AppSelect v-model="age" :options="ageOptions" :ariaLabel="tr('选择年龄阶段')" :menu-label="tr('年龄')" /></label>
            <div v-if="kind === 'character' && !isGroupPortrait" class="asset-field" role="group" :aria-label="tr('音色选择')">
              <span>{{ tr('音色选择') }}</span>
              <div class="asset-voice-actions">
                <div class="asset-voice-control">
                  <AppButton type="button" variant="secondary" class="asset-voice-choice" :title="voice || undefined" :loading="voiceSaving" :disabled="voiceSaving || autoDesigning" @click="voicePickerOpen = true"><Volume2 :size="15" aria-hidden="true" /><span>{{ voice || tr('选择音色') }}</span></AppButton>
                  <AppButton v-if="voice || voiceReferenceId || voiceSaving" type="button" variant="ghost" icon-only class="asset-voice-clear" :aria-label="tr('清除音色')" :title="tr('清除音色')" :disabled="voiceSaving || autoDesigning" @click="selectVoiceReference(null)"><X :size="16" aria-hidden="true" /></AppButton>
                </div>
                <AppButton
                  v-if="asset && !variantDraft?.is_new"
                  type="button"
                  variant="ghost"
                  size="sm"
                  class="asset-voice-design"
                  :loading="autoDesigning"
                  :disabled="!formHydrated || voiceSaving || autoSaving || saving"
                  @click="autoDesignVoice"
                >
                  <Sparkles v-if="!autoDesigning" :size="14" aria-hidden="true" />
                  {{ autoDesigning ? tr('正在设计音色…') : tr('AI 设计音色') }}
                </AppButton>
              </div>
              <span class="asset-voice-status" role="status">{{ autoDesigning ? tr('正在设计音色…') : '' }}</span>
            </div>
          </div>

          <fieldset class="asset-mode">
            <legend><i>*</i>{{ tr('形象生成方式') }}</legend>
            <div>
              <AppButton type="button" variant="ghost" :active="mode === 'ai'" @click="mode = 'ai'"><Sparkles :size="15" />{{ tr('AI 生成') }}</AppButton>
              <AppButton type="button" variant="ghost" :active="mode === 'library'" @click="mode = 'library'"><Library :size="15" />{{ tr('从') }}{{ config.library }}{{ tr('选择') }}</AppButton>
              <AppButton type="button" variant="ghost" :active="mode === 'upload'" @click="mode = 'upload'"><Upload :size="15" />{{ tr('本地上传') }}</AppButton>
            </div>
          </fieldset>

          <template v-if="mode === 'ai'">
            <label v-if="kind === 'character'" class="asset-field"><span>{{ tr('参考图版式') }}</span><AppSelect v-model="referenceLayout" :options="referenceLayoutOptions" :ariaLabel="tr('选择人物参考图版式')" :menu-label="tr('参考图版式')" /></label>
            <section class="asset-reference-input" aria-labelledby="asset-reference-input-title">
              <header>
                <div><strong id="asset-reference-input-title">{{ tr('图生图参考图片') }}</strong><small>{{ tr('可选 · 最多 10 张') }}</small></div>
                <span>{{ effectiveReferenceCount }}/10</span>
              </header>
              <p v-if="variantDraft">{{ tr('此形态会自动引用主形象；主形象未就绪时先等待，已有的手动参考图也会保留。') }}</p>
              <ReferenceMediaStrip
                variant="card"
                interaction="insert"
                :items="referenceStripItems"
                :allow-add="effectiveReferenceCount < 10"
                add-input-accept="image/jpeg,image/png"
                :add-label="tr('添加参考图')"
                @select="index => { const mention = referenceMentions[index]; if (mention?.hasImage) promptEditor?.insertMaterial(mention) }"
                @remove="removeReferenceImage"
                @upload-files="acceptReferenceFiles"
              />
              <div class="asset-reference-sources">
                <AppButton type="button" variant="secondary" size="sm" :disabled="effectiveReferenceCount >= 10" :active="referenceSource === 'library'" @click="referenceSource = referenceSource === 'library' ? null : 'library'; if (referenceSource === 'library') void loadLibraryProjects()"><Library :size="14" />{{ config.library }}</AppButton>
                <AppButton type="button" variant="secondary" size="sm" :disabled="effectiveReferenceCount >= 10" @click="resourcePickerOpen = true"><Boxes :size="14" />{{ tr('资源库') }}</AppButton>
                <AppButton v-if="asset" type="button" variant="secondary" size="sm" :disabled="effectiveReferenceCount >= 10" :active="referenceSource === 'variants'" @click="referenceSource = referenceSource === 'variants' ? null : 'variants'"><UserRound :size="14" />{{ tr('自身形态') }}</AppButton>
              </div>
              <div v-if="referenceSource" class="asset-reference-picker">
                <header><label><Search :size="14" /><input v-model="referenceSearch" type="search" :aria-label="tr('搜索参考图片')" :placeholder="tr('搜索参考图片')" /></label><AppButton type="button" variant="ghost" size="xs" icon-only :aria-label="tr('关闭参考选择')" @click="referenceSource = null"><X :size="14" /></AppButton></header>
                <AppSelect v-if="referenceSource === 'library'" class="asset-library__project-filter" :model-value="libraryProjectId" :options="libraryProjectOptions" :ariaLabel="tr('按项目筛选')" :disabled="libraryProjectsLoading" :menu-z-index="3000" searchable @update:model-value="selectLibraryProject" />
                <div class="asset-reference-picker__grid" @scroll.passive="referenceSource === 'library' && onLibraryScroll($event)">
                  <template v-if="referenceSource === 'library'">
                    <button v-for="item in referenceLibraryItems" :key="item.key" type="button" :aria-label="tr('添加参考：{p0}', { p0: item.name })" :aria-pressed="referenceImages.includes(item.image)" :disabled="referenceImages.includes(item.image) || effectiveReferenceCount >= 10" @click="addReferenceImage(item.image)"><img :src="mediaUrl(item.thumbnail || imageDerivativeUrl(item.image))" alt="" @error="fallbackImage($event, mediaUrl(item.image))" /><span>{{ item.name }}</span></button>
                    <p v-if="projectLibraryError" role="alert">{{ projectLibraryError }} <AppButton type="button" size="xs" @click="selectLibraryProject(libraryProjectId)">{{ tr('重试') }}</AppButton></p>
                    <p v-else-if="!referenceLibraryItems.length">{{ loadingLibrary || projectLibraryLoading ? tr('正在加载资产库…') : tr('暂无可用参考图片') }}</p>
                    <AppButton v-if="libraryHasMore" type="button" variant="ghost" size="sm" :loading="loadingMoreLibrary" @click="loadMoreLibrary">{{ tr('加载更多') }}</AppButton>
                  </template>
                  <template v-else>
                    <button v-for="item in ownReferenceItems" :key="item.key" type="button" :aria-label="tr('添加参考：{p0}', { p0: item.name })" :aria-pressed="referenceImages.includes(item.image)" :disabled="referenceImages.includes(item.image) || effectiveReferenceCount >= 10" @click="addReferenceImage(item.image)"><img :src="mediaUrl(item.thumbnail || imageDerivativeUrl(item.image))" alt="" @error="fallbackImage($event, mediaUrl(item.image))" /><span>{{ item.name }}</span></button>
                    <p v-if="!ownReferenceItems.length">{{ tr('暂无可用参考图片') }}</p>
                  </template>
                </div>
              </div>
              <p>{{ tr('生成时会参考主体、服装或画面风格；JPG/PNG，单张不超过 15MB。') }}</p>
            </section>
            <div class="asset-field asset-prompt-field">
              <span class="asset-prompt-field__header">
                <span class="asset-prompt-field__title"><i>*</i>{{ tr('提示词') }}</span>
                <span class="asset-prompt-field__tools">
                  <span v-if="kind === 'scene'" class="scene-layout-switch" role="group" :aria-label="tr('场景参考图版式')" data-test="scene-layout-switch">
                    <button
                      type="button"
                      class="scene-layout-switch__btn"
                      :class="{ 'is-active': referenceLayout !== SCENE_SINGLE_VIEW }"
                      :aria-pressed="referenceLayout !== SCENE_SINGLE_VIEW"
                      :disabled="saving || generationRunning"
                      data-test="scene-layout-four"
                      @click="setSceneReferenceLayout(SCENE_FOUR_VIEW)"
                    >{{ tr('四视图') }}</button>
                    <button
                      type="button"
                      class="scene-layout-switch__btn"
                      :class="{ 'is-active': referenceLayout === SCENE_SINGLE_VIEW }"
                      :aria-pressed="referenceLayout === SCENE_SINGLE_VIEW"
                      :disabled="saving || generationRunning"
                      data-test="scene-layout-single"
                      @click="setSceneReferenceLayout(SCENE_SINGLE_VIEW)"
                    >{{ tr('单场景') }}</button>
                  </span>
                  <small v-if="isEditing">{{ tr('最终发送 ·') }} {{ promptLanguage === 'zh' ? tr('中文') : 'English' }}</small>
                </span>
              </span>
              <MaterialMentionInput :key="`${activeFormKey()}:${referenceRevision}`" ref="promptEditor" :model-value="prompt" :materials="referenceMentions.filter(item => item.hasImage)" :mentions="referenceMentions" :label="tr('提示词')" :placeholder="promptPlaceholder" :image-limit="10" :video-limit="0" :audio-limit="0" :show-reference-counts="false" :hint="tr('输入 @ 引用参考图，也可以点击上方图片插入。')" @update:model-value="updatePrompt" @add="(_material, text) => updatePrompt(text)" />
            </div>
          </template>

          <section v-else-if="mode === 'library'" class="asset-library">
            <header>
              <label><Search :size="16" /><input v-model="search" type="search" :placeholder="tr('搜索{p0}', { p0: config.library })" /></label>
              <nav v-if="kind === 'character'">
                <AppButton v-for="item in [{ value: 'all', get label() { return tr('全部') } }, { value: 'public', get label() { return tr('公共数字人') } }, { value: 'project', get label() { return tr('项目人物') } }]" :key="item.value" type="button" variant="soft" size="sm" :active="libraryScope === item.value" @click="selectLibraryScope(item.value as LibraryScope)">{{ item.label }}</AppButton>
              </nav>
            </header>
            <AppSelect v-if="kind !== 'character' || libraryScope === 'project'" class="asset-library__project-filter" :model-value="libraryProjectId" :options="libraryProjectOptions" :ariaLabel="tr('按项目筛选')" :disabled="libraryProjectsLoading" :menu-z-index="3000" searchable @update:model-value="selectLibraryProject" />
            <div class="asset-library__grid" @scroll.passive="onLibraryScroll">
              <div v-if="loadingLibrary || projectLibraryLoading" class="asset-library__state" role="status">{{ tr('正在加载资产库…') }}</div>
              <AppButton v-for="item in filteredLibraryItems" v-else :key="item.key" type="button" class="asset-library__card" :active="selectedLibraryKey === item.key" @click="selectedLibraryKey = item.key">
                <img :src="mediaUrl(item.thumbnail || imageDerivativeUrl(item.image))" alt="" loading="lazy" decoding="async" @error="fallbackImage($event, mediaUrl(item.image))" />
                <span><strong>{{ item.name }}</strong><small>{{ item.detail }}</small></span>
                <Check v-if="selectedLibraryKey === item.key" :size="16" />
              </AppButton>
              <div v-if="projectLibraryError" class="asset-library__state" role="alert">{{ projectLibraryError }} <AppButton type="button" size="xs" @click="selectLibraryProject(libraryProjectId)">{{ tr('重试') }}</AppButton></div>
              <div v-else-if="!loadingLibrary && !projectLibraryLoading && !filteredLibraryItems.length" class="asset-library__state">{{ tr('暂无可用') }}{{ config.label }}{{ tr('资产') }}</div>
              <div v-if="!loadingLibrary && !projectLibraryLoading && (filteredLibraryItems.length || libraryHasMore)" class="asset-library__paging" role="status" aria-live="polite">
                <template v-if="loadingMoreLibrary"><LoaderCircle :size="15" />{{ tr('正在加载下一页…') }}</template>
                <AppButton v-else-if="libraryHasMore" type="button" variant="ghost" size="xs" @click="loadMoreLibrary">{{ tr('加载更多') }}</AppButton>
                <template v-else>{{ tr('已加载全部') }}</template>
              </div>
            </div>
          </section>

          <label v-else class="asset-upload" :class="{ 'is-dragging': dragging, 'has-file': uploadPreview }" @dragenter.prevent="dragging = true" @dragover.prevent @dragleave.prevent="dragging = false" @drop.prevent="onDrop">
            <input type="file" accept="image/jpeg,image/png" @change="acceptFile(($event.target as HTMLInputElement).files?.[0])" />
            <img v-if="uploadPreview" :src="uploadPreview" :alt="tr('上传预览')" />
            <template v-else><Upload :size="26" /><strong>{{ tr('点击或拖拽图片到此处上传') }}</strong><span>{{ tr('仅支持 JPG、PNG，最大 20MB') }}</span></template>
          </label>

          <label class="asset-field"><span>{{ config.label }}{{ tr('描述') }}</span><textarea v-model="description" rows="3" :placeholder="tr('请输入')" /></label>

          <section v-if="isEditing" class="asset-generation-history" aria-labelledby="asset-history-title">
            <header>
              <div><Clock3 :size="15" /><strong id="asset-history-title">{{ tr('生成记录') }}</strong><span>{{ visibleGenerationHistory.length }} {{ tr('次') }}</span></div>
              <AppButton type="button" variant="ghost" size="xs" icon-only :aria-label="tr('刷新生成记录')" :title="tr('刷新生成记录')" :loading="loadingHistory" @click="loadGenerationHistory"><RefreshCw v-if="!loadingHistory" :size="14" /></AppButton>
            </header>
            <div v-if="loadingHistory && !generationHistory.length" class="asset-generation-history__state">{{ tr('正在加载生成记录…') }}</div>
            <div v-else-if="!visibleGenerationHistory.length" class="asset-generation-history__state">{{ tr('暂无其他生成记录') }}</div>
            <div v-else class="asset-generation-history__list">
              <article v-for="record in visibleGenerationHistory" :key="record.id" :class="`is-status-${record.status}`">
                <button v-if="record.images[0]" type="button" class="asset-generation-history__image" :aria-label="tr('放大查看{p0}的生成图片', { p0: formatHistoryTime(record.created_at) })" @click="openImageLightbox(record.images[0], tr('{p0}的历史生成图片', { p0: name }), record.output_format, true)">
                  <img :src="record.image_thumbnails?.[0] || imageDerivativeUrl(record.images[0])" :alt="tr('{p0}的历史生成图片', { p0: name })" loading="lazy" decoding="async" />
                  <span>{{ imageInfoLabel(record.images[0], record.output_format) }}</span>
                </button>
                <span v-else class="asset-generation-history__placeholder"><LoaderCircle v-if="record.status === TaskStatusEnum.PROCESSING || record.status === TaskStatusEnum.PENDING || record.status === TaskStatusEnum.QUEUED" :size="18" /><ImagePlus v-else :size="18" /></span>
                <div>
                  <strong>{{ historyStatus(record.status) }}</strong>
                  <small>{{ formatHistoryTime(record.created_at) }}</small>
                  <p>{{ [record.model, record.aspect_ratio, record.clarity, record.output_format?.toUpperCase()].filter(Boolean).join(' / ') || tr('使用当前模型配置') }}</p>
                  <small v-if="recordReferenceSummary(record)" class="asset-generation-history__refs" data-test="asset-history-refs">{{ recordReferenceSummary(record) }}</small>
                  <div v-if="record.error_message" class="asset-generation-history__error">
                    <span>{{ summarizedError(record.error_message) }}</span>
                    <button
                      v-if="isLongError(record.error_message)"
                      type="button"
                      :aria-expanded="selectedErrorRecordId === record.id"
                      :aria-label="tr('查看{p0}的失败详情', { p0: formatHistoryTime(record.created_at) })"
                      @click="toggleHistoryError(record.id)"
                    > {{ tr('查看详情') }}<ChevronDown :size="12" />
                    </button>
                  </div>
                  <AppButton v-if="!selectedVariant && record.status === TaskStatusEnum.FAILED" type="button" variant="ghost" size="xs"
                    :disabled="Boolean(deletingRecordId)" :loading="deletingRecordId === record.id"
                    :aria-label="tr('删除失败记录')" @click="deleteFailedGeneration(record)">
                    <Trash2 v-if="deletingRecordId !== record.id" :size="12" />{{ tr('删除记录') }}
                  </AppButton>
                  <AppButton
                    v-if="!selectedVariant && record.status === TaskStatusEnum.COMPLETED && record.images[0]"
                    type="button"
                    class="asset-generation-history__restore"
                    variant="ghost"
                    size="xs"
                    :disabled="Boolean(restoringRecordId)"
                    :loading="restoringRecordId === record.id"
                    @click="restoreGeneration(record)"
                  >
                    <Undo2 v-if="restoringRecordId !== record.id" :size="12" /> {{ tr('设为当前') }} </AppButton>
                </div>
              </article>
            </div>
            <Transition name="asset-error-detail">
              <section v-if="selectedErrorRecord?.error_message" class="asset-generation-error-detail" role="region" :aria-label="tr('生成失败详情')">
                <header>
                  <div>
                    <strong>{{ tr('失败详情') }}</strong>
                    <span>{{ formatHistoryTime(selectedErrorRecord.created_at) }}</span>
                  </div>
                  <AppButton type="button" variant="ghost" size="xs" icon-only :aria-label="tr('关闭失败详情')" @click="selectedErrorRecordId = ''"><X :size="13" /></AppButton>
                </header>
                <small>{{ [selectedErrorRecord.model, selectedErrorRecord.aspect_ratio, selectedErrorRecord.clarity, selectedErrorRecord.output_format?.toUpperCase()].filter(Boolean).join(' / ') || tr('使用当前模型配置') }}</small>
                <pre>{{ selectedErrorRecord.error_message }}</pre>
              </section>
            </Transition>
          </section>
        </div>

        <footer class="asset-dialog__footer">
          <div v-if="mode === 'ai'" class="asset-generation-options">
            <AppSelect v-model="modelId" :options="modelOptions" :ariaLabel="tr('选择生图模型')"><template #leading><Sparkles :size="14" /></template></AppSelect>
            <ImageGenerationParameterPanel v-model="imageParameters" :capabilities="selectedModel?.capabilities" />
          </div>
          <span v-else />
          <div class="asset-dialog__footer-actions">
            <AppButton v-if="!isPanelMode || !isEditing" type="button" variant="secondary" @click="emit('close')">{{ tr('取消') }}</AppButton>
            <AppButton v-if="isEditing && mode === 'ai' && variantContextActive" type="submit" variant="secondary" :disabled="!canSubmit || saving || stageGenerating || autoDesigning" :loading="saving && !generationRequested">{{ tr('保存此版本') }}</AppButton>
            <AppButton v-if="isEditing && mode === 'ai'" type="button" variant="primary" :disabled="!canSubmit || stageGenerating || autoDesigning" :loading="stageGenerating" @click="submit(true)"><RefreshCw v-if="!stageGenerating" :size="15" />{{ stageGenerating ? generationStatusText : tr('生成图片') }}<BillingPriceTag v-if="!stageGenerating" :cost="estimatedCost" :pricing="selectedModel?.pricing" /></AppButton>
            <AppButton v-else type="submit" variant="primary" :disabled="!canSubmit || stageGenerating || autoDesigning" :loading="saving && !generationRequested"><Sparkles v-if="!isEditing && !saving && mode === 'ai'" :size="15" />{{ variantContextActive ? mode === 'upload' ? tr('上传并保存') : mode === 'library' ? tr('选择并保存') : tr('保存此版本') : isEditing ? tr('保存修改') : mode === 'ai' ? tr('开始生成') : tr('确认添加') }}<BillingPriceTag v-if="!isEditing && mode === 'ai' && !saving" :cost="estimatedCost" :pricing="selectedModel?.pricing" /></AppButton>
          </div>
        </footer>
      </form>
    </Transition>
  </Teleport>
  <AudioReferencePicker
    :open="voicePickerOpen"
    :selected-id="voiceReferenceId"
    :novel-id="props.novelId || props.asset?.novel_id"
    :default-name="selectedVariant ? `${name || props.asset?.canonical_name || ''}·${selectedVariant.name}` : (name || props.asset?.canonical_name || '')"
    :default-gender="gender"
    :initial-chapter-id="props.chapterId ?? null"
    @close="voicePickerOpen = false"
    @choose="selectVoiceReference"
  />
  <CatalogResourcePicker v-if="resourcePickerOpen" :open="resourcePickerOpen" kind="image" :max-selection="10 - referenceImagePreviews.length" @close="resourcePickerOpen = false" @choose="chooseReferenceResources" />
  <ImageLightbox :images="lightboxHistory ? [] : previewGallery" :open="Boolean(lightboxImage)" :src="lightboxImage" :alt="lightboxAlt" :format="lightboxFormat" @close="closeImageLightbox" />
  <ImageAnnotationEditor
    :open="annotationOpen"
    :image-url="generatedImage"
    :title="currentImageName"
    :saving="annotationSaving"
    @close="annotationOpen = false"
    @save="saveAnnotatedImage"
  />
</template>

<style scoped>
.asset-dialog-backdrop { position: fixed; inset: 0; z-index: 120; background: rgb(35 38 52 / 42%); backdrop-filter: blur(6px); }
.asset-dialog { position: fixed; top: 0; right: 0; bottom: 0; z-index: 121; display: flex; width: min(760px,calc(100vw - 24px)); height: 100dvh; flex-direction: column; overflow: hidden; border: 0; border-radius: 24px 0 0 24px; background: var(--app-surface); box-shadow: -28px 0 90px rgb(25 28 45 / 24%); }
.asset-dialog.is-panel {
  position: relative;
  top: auto;
  right: auto;
  bottom: auto;
  z-index: 1;
  width: 100%;
  height: 100%;
  min-width: 0;
  min-height: 0;
  border-radius: 0;
  background: var(--app-surface);
  box-shadow: none;
}
.asset-dialog :deep(.app-button--ghost:hover:not(:disabled)),.asset-dialog :deep(.app-button--ghost:focus-visible) { color: var(--app-accent); background: var(--app-accent-soft); }
.asset-backdrop-enter-active,.asset-backdrop-leave-active { transition: opacity .22s ease; }
.asset-backdrop-enter-from,.asset-backdrop-leave-to { opacity: 0; }
.asset-drawer-enter-active,.asset-drawer-leave-active { transition: transform .28s cubic-bezier(.2,.72,.2,1),box-shadow .28s ease; }
.asset-drawer-enter-from,.asset-drawer-leave-to { box-shadow: none; transform: translateX(100%); }
.asset-panel-enter-active,.asset-panel-leave-active { transition: opacity .24s ease, transform .32s cubic-bezier(.22,1,.36,1); will-change: transform, opacity; }
.asset-panel-enter-from,.asset-panel-leave-to { opacity: 0; transform: translateX(24px); }
.asset-dialog__header { display: grid; grid-template-columns: 36px 1fr 32px; align-items: center; gap: 10px; padding: 11px 18px; background: linear-gradient(135deg,var(--app-surface),var(--app-accent-soft)); }
.asset-dialog__header.is-panel-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  min-height: 54px;
  padding: 10px 22px;
  border-bottom: 1px solid var(--app-border);
  background: var(--app-surface);
}
.asset-panel-heading { display: flex; min-width: 0; align-items: center; gap: 9px; }
.asset-panel-heading h2 { margin: 0; overflow: hidden; color: var(--app-text); font-size: 16px; font-weight: 700; line-height: 1.25; text-overflow: ellipsis; white-space: nowrap; }
.asset-panel-tag { flex: 0 0 auto; padding: 2px 8px; border: 1px solid var(--app-border); border-radius: 999px; color: var(--app-text-secondary); background: var(--app-surface-muted); font-size: 11px; font-weight: 600; }
.asset-panel-autosave { flex: 0 0 auto; color: var(--app-text-muted); font-size: 11px; }
.asset-panel-actions { display: flex; flex: 0 0 auto; align-items: center; gap: 4px; }
.asset-panel-divider { width: 1px; height: 15px; margin-inline: 4px; background: var(--app-border); }
.asset-dialog__icon { display: grid; width: 36px; height: 36px; place-items: center; border-radius: 11px; color: var(--app-accent); background: var(--app-surface); box-shadow: 0 6px 16px rgb(73 75 159 / 9%); }
.asset-dialog__header > div > span { color: var(--app-accent); font-size: 8px; font-weight: 800; letter-spacing: .13em; }
.asset-dialog__header h2 { margin: 0; color: var(--app-text); font-size: 17px; line-height: 1.2; }
.asset-dialog__body {
  display: grid;
  flex: 1 1 0;
  grid-auto-rows: max-content;
  min-width: 0;
  min-height: 0;
  gap: 17px;
  overflow-x: hidden;
  overflow-y: auto;
  padding: 18px 22px 20px;
}
.asset-dialog.is-panel .asset-dialog__body {
  gap: 16px;
  padding: 20px 24px 24px;
}
.asset-generated-preview { display: grid; gap: 8px; }
.asset-generated-preview__stage { position: relative; min-width: 0; }
.asset-stage-nav {
  position: absolute;
  top: 50%;
  z-index: 4;
  display: grid;
  width: 34px;
  height: 34px;
  place-items: center;
  padding: 0;
  border: 1px solid var(--app-border);
  border-radius: 999px;
  color: var(--app-text-secondary);
  background: color-mix(in srgb, var(--app-surface-raised) 88%, transparent);
  box-shadow: var(--app-shadow);
  backdrop-filter: blur(8px);
  cursor: pointer;
  transform: translateY(-50%);
  transition: color .16s ease, border-color .16s ease, background-color .16s ease, opacity .16s ease;
}
.asset-stage-nav.is-prev { left: 12px; }
.asset-stage-nav.is-next { right: 12px; }
.asset-stage-nav:hover:not(:disabled),
.asset-stage-nav:focus-visible {
  border-color: var(--app-accent);
  color: var(--app-accent);
  background: var(--app-surface);
}
.asset-stage-nav:focus-visible { outline: 2px solid var(--app-accent); outline-offset: 2px; }
.asset-stage-nav:disabled { opacity: .36; cursor: not-allowed; }
.asset-dialog.is-panel .asset-generated-preview__viewer,
.asset-dialog.is-panel .asset-generated-preview__empty,
.asset-dialog.is-panel .asset-generated-preview__generating {
  min-height: 260px;
  border: 1px solid var(--app-border);
  border-radius: 16px;
}
.asset-dialog.is-panel :deep(.asset-variant-strip) {
  padding: 8px 0 4px;
  border-top: 0;
}
.asset-dialog.is-panel :deep(.asset-variant-strip__rail) {
  justify-content: safe center;
}
.asset-generated-preview > header { display: flex; align-items: center; justify-content: space-between; color: var(--app-text-secondary); font-size: 12px; }
.asset-generated-preview > header strong { font-weight: 650; }
.asset-generated-preview > header span { color: var(--app-text-secondary); font-size: 10px; font-variant-numeric: tabular-nums; }
.asset-generated-preview > header .asset-generated-preview__status { display: inline-flex; align-items: center; gap: 6px; color: var(--app-accent); font-weight: 700; }
.asset-generated-preview__status i { width: 6px; height: 6px; border-radius: 999px; background: currentColor; box-shadow: 0 0 0 0 color-mix(in srgb,var(--app-accent) 28%,transparent); animation: asset-generation-pulse 1.45s ease-out infinite; }
.asset-generated-preview > header .asset-generated-preview__status.is-error { color: var(--creation-danger); }
.asset-generated-preview__status.is-error i { box-shadow: none; animation: none; }
.asset-generated-preview__canvas { position: relative; min-width: 0; }
.asset-generated-preview__viewer { position: relative; display: grid; width: 100%; min-height: 220px; max-height: min(520px,52vh); place-items: center; overflow: hidden; padding: 0; border: 0; border-radius: 16px; outline: 0; background: var(--app-surface-muted); cursor: zoom-in; }
.asset-generated-preview__viewer img { display: block; width: auto; max-width: 100%; height: auto; max-height: min(520px,52vh); object-fit: contain; transition: transform .24s cubic-bezier(.2,.72,.2,1); }
.asset-generated-preview__viewer > .asset-generated-preview__zoom { position: absolute; right: 12px; bottom: 12px; display: flex; align-items: center; gap: 6px; padding: 7px 9px; border-radius: 9px; color: #fff; background: rgb(43 46 55 / 74%); font-size: 10px; opacity: 0; transform: translateY(5px); transition: opacity .18s ease,transform .2s ease; backdrop-filter: blur(8px); }
.asset-generated-preview__viewer.is-generating { cursor: progress; }
.asset-generated-preview__viewer.is-generating::after { position: absolute; inset: 0; background: linear-gradient(105deg,transparent 30%,color-mix(in srgb,var(--app-accent) 18%,transparent) 48%,transparent 66%); content: ''; transform: translateX(-100%); animation: asset-generation-shimmer 1.8s ease-in-out infinite; pointer-events: none; }
.asset-generated-preview__overlay { position: absolute; inset: 0; z-index: 1; display: grid; place-items: center; background: color-mix(in srgb,var(--app-surface) 24%,transparent); pointer-events: none; }
.asset-generated-preview__overlay > i { display: grid; width: 50px; height: 50px; place-items: center; border: 1px solid var(--app-border); border-radius: 16px; color: var(--app-accent); background: var(--app-surface-raised); box-shadow: 0 10px 30px rgb(49 51 96 / 14%); font-style: normal; backdrop-filter: blur(10px); }
.asset-generated-preview__overlay svg { animation: asset-library-spin .8s linear infinite; }
.asset-generated-preview__viewer:hover img { transform: scale(1.012); }
.asset-generated-preview__viewer:hover > .asset-generated-preview__zoom,.asset-generated-preview__viewer:focus-visible > .asset-generated-preview__zoom { opacity: 1; transform: translateY(0); }
.asset-generated-preview__viewer:focus-visible { box-shadow: 0 0 0 3px color-mix(in srgb,var(--app-accent) 18%,transparent); }
.asset-generated-preview__edit { position: absolute; z-index: 3; top: 12px; right: 12px; color: var(--app-text-secondary); background: var(--app-surface-raised); box-shadow: inset 0 0 0 1px var(--app-border),var(--app-shadow); opacity: 0; transform: translateY(-4px); transition: color .16s ease,background-color .16s ease,box-shadow .16s ease,opacity .18s ease,transform .2s cubic-bezier(.2,.72,.2,1); backdrop-filter: blur(9px); }
.asset-generated-preview__edit:hover:not(:disabled),.asset-generated-preview__edit:focus-visible { color: var(--app-accent); background: var(--app-surface); box-shadow: inset 0 0 0 1px var(--app-border-strong),var(--app-shadow); }
.asset-generated-preview__canvas:hover .asset-generated-preview__edit,.asset-generated-preview__edit:focus-visible { opacity: 1; transform: translateY(0); }
.asset-generated-preview__empty { display: grid; min-height: 220px; place-items: center; align-content: center; gap: 6px; border-radius: 16px; color: var(--app-text-muted); background: var(--app-surface-muted); }
.asset-generated-preview__empty strong { color: var(--app-text-secondary); font-size: 12px; }
.asset-generated-preview__empty span { font-size: 9px; }
.asset-generated-preview__generating { position: relative; display: grid; min-height: 220px; place-items: center; align-content: center; gap: 8px; overflow: hidden; border-radius: 16px; color: var(--app-text-muted); background: color-mix(in srgb,var(--app-accent-soft) 45%,var(--app-surface-muted)); }
.asset-generated-preview__generating::before { position: absolute; inset: 0; background: linear-gradient(105deg,transparent 28%,color-mix(in srgb,var(--app-accent) 18%,transparent) 48%,transparent 68%); content: ''; transform: translateX(-100%); animation: asset-generation-shimmer 1.8s ease-in-out infinite; }
.asset-generated-preview__generating > * { position: relative; z-index: 1; }
.asset-generated-preview__generating strong { color: var(--app-accent); font-size: 12px; }
.asset-generated-preview__generating > span:last-child { font-size: 9px; }
.asset-generated-preview__loader { display: grid; width: 52px; height: 52px; place-items: center; border: 1px solid color-mix(in srgb,var(--app-accent) 14%,var(--app-border)); border-radius: 16px; color: var(--app-accent); background: var(--app-surface-raised); box-shadow: var(--app-shadow); }
.asset-generated-preview__loader svg { animation: asset-library-spin .8s linear infinite; }
.asset-generation-status { display: grid; min-width: 0; grid-template-columns: 32px minmax(0,1fr); align-items: start; gap: 10px; padding: 11px 12px; border-radius: 11px; color: var(--app-accent); background: var(--app-accent-soft); }
.asset-generation-status > span { display: grid; width: 32px; height: 32px; place-items: center; border-radius: 9px; background: var(--app-surface); }
.asset-generation-status svg { animation: asset-library-spin .8s linear infinite; }
.asset-generation-status div { display: grid; min-width: 0; gap: 4px; }
.asset-generation-status strong { font-size: 13px; line-height: 1.4; }
.asset-generation-status small { color: var(--app-text-secondary); font-size: 12px; line-height: 1.55; white-space: normal; overflow-wrap: anywhere; }
.asset-generation-status.is-error { border: 1px solid color-mix(in srgb,var(--creation-danger) 24%,transparent); color: var(--creation-danger); background: color-mix(in srgb,var(--creation-danger) 8%,var(--app-surface)); }
.asset-generation-status.is-error > span { background: var(--app-surface); }
.asset-generation-status.is-error svg { animation: none; }
.asset-generation-status__tech { margin-top: 2px; font-size: 11px; color: var(--app-text-secondary); }
.asset-generation-status__tech summary { width: max-content; color: var(--app-text-secondary); cursor: pointer; user-select: none; }
.asset-generation-status__tech summary:hover { color: var(--app-text); }
.asset-generation-status__tech dl { display: grid; grid-template-columns: max-content minmax(0,1fr); gap: 3px 10px; margin: 6px 0 0; }
.asset-generation-status__tech dt { color: var(--app-text-secondary); }
.asset-generation-status__tech dd { margin: 0; min-width: 0; overflow-wrap: anywhere; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; }
.asset-generation-status__tech p { margin: 6px 0 0; padding: 7px 9px; border-radius: 7px; background: color-mix(in srgb,var(--app-text) 5%,var(--app-surface)); color: var(--app-text-secondary); font-size: 11px; line-height: 1.45; overflow-wrap: anywhere; }
.asset-generation-status-enter-active,.asset-generation-status-leave-active { transition: opacity .18s ease,transform .2s cubic-bezier(.2,.72,.2,1); }
.asset-generation-status-enter-from,.asset-generation-status-leave-to { opacity: 0; transform: translateY(-5px); }
.asset-generation-history { display: grid; gap: 10px; padding-top: 4px; }
.asset-generation-history > header,.asset-generation-history > header > div { display: flex; align-items: center; gap: 7px; }
.asset-generation-history > header { justify-content: space-between; color: var(--app-text-secondary); }
.asset-generation-history > header strong { color: var(--app-text); font-size: 12px; }
.asset-generation-history > header span { font-size: 10px; }
.asset-generation-history__state { display: grid; min-height: 72px; place-items: center; color: var(--app-text-secondary); font-size: 11px; }
.asset-generation-history__list { display: grid; min-width: 0; max-height: 250px; grid-template-columns: repeat(2,minmax(0,1fr)); gap: 6px 14px; overflow-x: hidden; overflow-y: auto; padding-right: 2px; }
.asset-generation-history__list article { display: grid; min-width: 0; grid-template-columns: 82px minmax(0,1fr); gap: 10px; padding: 7px 0; border-radius: 10px; transition: background .16s ease; }
.asset-generation-history__list article:hover,.asset-generation-history__list article:focus-within { background: var(--app-surface-hover); }
.asset-generation-history__image { position: relative; display: block; width: 82px; height: 72px; overflow: hidden; padding: 0; border: 0; border-radius: 10px; outline: 0; background: var(--app-surface-muted); cursor: zoom-in; }
.asset-generation-history__image img { display: block; width: 100%; height: 100%; object-fit: cover; transition: transform .2s cubic-bezier(.2,.72,.2,1); }
.asset-generation-history__image span { position: absolute; right: 0; bottom: 0; left: 0; overflow: hidden; padding: 10px 5px 4px; color: #fff; background: linear-gradient(transparent,rgb(36 39 47 / 78%)); font-size: 8px; font-variant-numeric: tabular-nums; text-overflow: ellipsis; white-space: nowrap; }
.asset-generation-history__image:hover img { transform: scale(1.04); }
.asset-generation-history__image:focus-visible { box-shadow: 0 0 0 3px color-mix(in srgb,var(--app-accent) 20%,transparent); }
.asset-generation-history__placeholder { display: grid; width: 82px; height: 72px; place-items: center; border-radius: 10px; color: var(--app-text-secondary); background: var(--app-surface-muted); }
.asset-generation-history__list article.is-status-1 .asset-generation-history__placeholder svg,.asset-generation-history__list article.is-status-2 .asset-generation-history__placeholder svg,.asset-generation-history__list article.is-status-6 .asset-generation-history__placeholder svg { color: var(--app-accent); animation: asset-library-spin .8s linear infinite; }
.asset-generation-history__list article > div { display: grid; min-width: 0; overflow: hidden; align-content: center; grid-template-columns: minmax(0,1fr) auto; gap: 3px 6px; }
.asset-generation-history__list strong { color: var(--app-text); font-size: 10px; }
.asset-generation-history__list small { color: var(--app-text-secondary); font-size: 9px; }
.asset-generation-history__list p { grid-column: 1/-1; overflow: hidden; margin: 0; font-size: 9px; line-height: 1.35; text-overflow: ellipsis; white-space: nowrap; }
.asset-generation-history__list p { color: var(--app-text-secondary); }
.asset-generation-history__list article .asset-generation-history__refs { grid-column: 1/-1; color: var(--app-accent); font-size: 9px; font-weight: 550; line-height: 1.45; }
.asset-generation-history__list article .asset-generation-history__error { display: flex !important; min-width: 0; overflow: hidden; grid-column: 1/-1; align-items: center; gap: 5px; color: var(--creation-danger); font-size: 8px; line-height: 1.3; }
.asset-generation-history__list article .asset-generation-history__error > span { min-width: 0; overflow: hidden; flex: 1; color: var(--creation-danger); font-size: 8px; font-weight: 550; text-overflow: ellipsis; white-space: nowrap; }
.asset-generation-history__list article .asset-generation-history__error > button { display: inline-flex; flex: 0 0 auto; align-items: center; gap: 1px; padding: 0; border: 0; color: var(--creation-danger); background: transparent; font-family: inherit; font-size: 8px; font-weight: 700; line-height: 1.3; cursor: pointer; }
.asset-generation-history__list article .asset-generation-history__error > button:hover,.asset-generation-history__list article .asset-generation-history__error > button:focus-visible { color: var(--creation-danger); text-decoration: underline; text-underline-offset: 2px; }
.asset-generation-history__error > button svg { transition: transform .16s ease; }
.asset-generation-history__error > button[aria-expanded="true"] svg { transform: rotate(180deg); }
.asset-generation-error-detail { display: grid; min-width: 0; gap: 7px; padding: 11px 12px; border-radius: 11px; color: var(--app-text-secondary); background: var(--app-surface-muted); }
.asset-generation-error-detail > header,.asset-generation-error-detail > header > div { display: flex; align-items: center; gap: 7px; }
.asset-generation-error-detail > header { justify-content: space-between; }
.asset-generation-error-detail > header strong { color: var(--app-text); font-size: 11px; }
.asset-generation-error-detail > header span,.asset-generation-error-detail > small { color: var(--app-text-muted); font-size: 9px; }
.asset-generation-error-detail pre { max-width: 100%; max-height: 150px; overflow-x: hidden; overflow-y: auto; margin: 0; color: var(--creation-danger); font-family: inherit; font-size: 10px; font-weight: 500; line-height: 1.55; overflow-wrap: anywhere; white-space: pre-wrap; word-break: break-word; }
.asset-error-detail-enter-active,.asset-error-detail-leave-active { transition: opacity .16s ease,transform .18s ease; }
.asset-error-detail-enter-from,.asset-error-detail-leave-to { opacity: 0; transform: translateY(-4px); }
.asset-generation-history__restore { min-height: 24px; grid-column: 1/-1; justify-self: start; padding: 0 4px; color: var(--app-accent); font-size: 9px; }
.asset-form-grid { display: grid; grid-template-columns: 1fr; gap: 14px; }
.asset-form-grid.is-character { grid-template-columns: 1fr 1fr; }
.asset-field { display: grid; gap: 7px; color: var(--app-text-secondary); font-size: 12px; font-weight: 650; }
.asset-field > span { display: flex; align-items: center; gap: 6px; }
.asset-field > span small { margin-left: auto; color: var(--app-text-muted); font-size: 9px; font-weight: 500; }
.asset-field > span i,.asset-mode legend i { margin-right: 3px; color: var(--creation-danger); font-style: normal; }
.asset-voice-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }
.asset-voice-design { flex: 0 0 auto; min-height: 40px; max-inline-size: 100%; white-space: normal; }
.asset-voice-status { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); white-space: nowrap; }
.asset-voice-control { display: flex; flex: 1 1 0; align-items: center; gap: 6px; min-inline-size: min(7rem, 100%); }
.asset-voice-choice { flex: 1; overflow: hidden; min-height: 40px; color: var(--app-text-secondary); background: var(--app-surface); }
.asset-voice-control .asset-voice-choice:hover:not(:disabled) { color: var(--app-text); background: var(--app-surface-hover); }
.asset-voice-choice > span { overflow: hidden; text-overflow: ellipsis; }
.asset-voice-clear { color: var(--app-text-secondary); }
.asset-voice-clear:hover:not(:disabled) { color: var(--app-text); background: var(--app-surface-hover); }
.asset-field input,.asset-field textarea { width: 100%; padding: 10px 12px; border: 0; border-radius: 11px; outline: 0; color: var(--app-text); background: var(--app-surface-muted); font: inherit; font-weight: 450; box-shadow: inset 0 0 0 1px transparent; transition: .16s ease; resize: vertical; }
.asset-field input { height: 40px; }
.asset-field input:focus,.asset-field textarea:focus { background: var(--app-surface); box-shadow: inset 0 0 0 1px var(--app-accent),0 0 0 3px color-mix(in srgb,var(--app-accent) 9%,transparent); }
.asset-field :deep(.app-select__trigger) { min-height: 40px; border: 0; background: var(--app-surface-muted); box-shadow: none; }
.asset-reference-input { display: grid; gap: 9px; padding: 12px; border-radius: 14px; background: var(--app-surface-muted); box-shadow: inset 0 0 0 1px var(--app-border); }
.asset-reference-input > header,.asset-reference-input > header > div { display: flex; align-items: center; gap: 7px; }
.asset-reference-input > header { justify-content: space-between; color: var(--app-text-secondary); font-size: 10px; }
.asset-reference-input > header strong { color: var(--app-text); font-size: 12px; }
.asset-reference-input > header small { color: var(--app-text-secondary); font-size: 9px; }
.asset-reference-sources { display:flex; flex-wrap:wrap; gap:8px; margin-top:12px; }
.asset-reference-sources :deep(.app-button) { color:var(--app-text-secondary); background:var(--app-surface); box-shadow:inset 0 0 0 1px var(--app-border); }
.asset-reference-sources :deep(.app-button:hover:not(:disabled)),.asset-reference-sources :deep(.app-button.is-active) { color:var(--app-accent); background:var(--app-accent-soft); }
.asset-reference-picker { margin-top:12px; padding:12px; border:1px solid var(--app-border); border-radius:11px; background:var(--app-surface); }
.asset-reference-picker > header { display:flex; align-items:center; justify-content:space-between; gap:10px; margin-bottom:12px; }
.asset-reference-picker > header label { display:flex; align-items:center; flex:1; gap:7px; color:var(--app-text-secondary); }
.asset-reference-picker input { min-width:0; width:100%; border:0; outline:0; color:var(--app-text); background:transparent; font:inherit; font-size:12px; }
.asset-reference-picker__grid { display:grid; grid-template-columns:repeat(4,minmax(0,1fr)); gap:9px; max-height:260px; overflow:auto; }
.asset-reference-picker__grid > button:not(.app-button) { min-width:0; padding:5px; border:1px solid var(--app-border); border-radius:8px; background:var(--app-surface); color:var(--app-text); cursor:pointer; }
.asset-reference-picker__grid > button[aria-pressed=true] { border-color:var(--app-accent); background:var(--app-accent-soft); }
.asset-reference-picker__grid > button:disabled { opacity:.65; cursor:default; }
.asset-reference-picker__grid img { display:block; width:100%; height:80px; object-fit:cover; border-radius:5px; }
.asset-reference-picker__grid span { display:block; overflow:hidden; padding:5px 0 0; font-size:11px; text-overflow:ellipsis; white-space:nowrap; }
.asset-reference-picker__grid p { grid-column:1/-1; padding:14px; color:var(--app-text-secondary); font-size:12px; }
.asset-reference-insert:focus-visible,.asset-reference-picker button:focus-visible { outline:2px solid var(--app-accent); outline-offset:2px; }
.asset-prompt-field__header { justify-content: space-between; width: 100%; flex-wrap: wrap; gap: 8px; }
.asset-prompt-field__title { display: inline-flex; align-items: center; }
.asset-prompt-field__tools { display: inline-flex; align-items: center; gap: 8px; margin-left: auto; }
.asset-prompt-field__tools small { margin-left: 0; color: var(--app-text-muted); font-size: 9px; font-weight: 500; }
.scene-layout-switch { display: inline-flex; align-items: center; gap: 2px; padding: 2px; border: 1px solid var(--app-border); border-radius: 8px; background: var(--app-surface-muted); }
.scene-layout-switch__btn { min-height: 24px; padding: 0 9px; border: 0; border-radius: 6px; background: transparent; color: var(--app-text-secondary); font: inherit; font-size: 11px; font-weight: 600; line-height: 1; cursor: pointer; transition: color .15s ease, background-color .15s ease, box-shadow .15s ease; }
.scene-layout-switch__btn:hover:not(:disabled):not(.is-active) { color: var(--app-text); background: var(--app-surface-hover); }
.scene-layout-switch__btn.is-active { color: var(--app-accent); background: var(--app-surface); box-shadow: 0 1px 2px rgb(15 23 42 / 8%), inset 0 0 0 1px color-mix(in srgb, var(--app-accent) 32%, transparent); }
.scene-layout-switch__btn:focus-visible { outline: 2px solid var(--app-accent); outline-offset: 1px; }
.scene-layout-switch__btn:disabled { opacity: .55; cursor: not-allowed; }
.asset-prompt-field :deep(.workbench-mention-editor) { color:var(--app-text); background:var(--app-surface-muted); border:1px solid var(--app-border); border-radius:11px; }
.asset-prompt-field :deep(.workbench-mention-editor.is-focused) { border-color:var(--app-accent); box-shadow:0 0 0 3px var(--app-accent-soft); }
.asset-prompt-field :deep(.workbench-mention-editor__input) {
  min-height: 190px;
  max-height: 380px;
  padding: 12px;
  background: transparent;
  color: var(--app-text);
  caret-color: var(--app-accent);
  scrollbar-width: thin;
  scrollbar-color: var(--app-text-secondary) transparent;
  font-size: 13px;
  line-height: 1.8;
}
.asset-prompt-field :deep(.workbench-mention-editor__input::-webkit-scrollbar-track) { background: transparent; }
.asset-prompt-field :deep(.workbench-mention-editor__input::-webkit-scrollbar-thumb) { background: var(--app-text-secondary); }
.asset-prompt-field :deep(.workbench-mention-editor__hint) { color:var(--app-text-secondary); padding:8px 12px; font-size:10px; }
.asset-prompt-field :deep(.workbench-inline-mention) { color:var(--app-accent); border-color:var(--app-border); background:var(--app-accent-soft); }
.asset-prompt-field :deep(.workbench-mention-menu) { z-index:2300; max-width:calc(100vw - 50px); color:var(--app-text); background:var(--app-surface); border-color:var(--app-border); box-shadow:var(--app-shadow); }
.asset-prompt-field :deep(.workbench-mention-menu__header),.asset-prompt-field :deep(.workbench-mention-menu__copy strong) { color:var(--app-text); }
.asset-prompt-field :deep(.workbench-mention-menu__copy small),.asset-prompt-field :deep(.workbench-mention-menu > p) { color:var(--app-text-secondary); }
.asset-prompt-field :deep(.workbench-mention-menu__options > button) { border:0; color:var(--app-text); background:transparent; }
.asset-prompt-field :deep(.workbench-mention-menu__options > button.is-active),.asset-prompt-field :deep(.workbench-mention-menu__options > button:hover) { background:var(--app-surface-hover); }
.asset-reference-input > p { margin: 0; color: var(--app-text-secondary); font-size: 9px; line-height: 1.45; }
.asset-mode { min-width: 0; margin: 0; padding: 0; border: 0; }
.asset-mode legend { margin-bottom: 7px; color: var(--app-text-secondary); font-size: 12px; font-weight: 650; }
.asset-mode > div { display: grid; grid-template-columns: repeat(3,1fr); gap: 5px; padding: 4px; border-radius: 13px; background: var(--app-surface-muted); }
.asset-mode :deep(.app-button) { min-height: 38px; color: var(--app-text-secondary); }
.asset-mode :deep(.app-button.is-active) { color: var(--app-accent); background: var(--app-surface); box-shadow: 0 5px 18px rgb(47 50 80 / 8%); }
.asset-upload { position: relative; display: grid; min-height: 250px; place-items: center; align-content: center; gap: 8px; overflow: hidden; border-radius: 17px; color: var(--app-text-secondary); background: var(--app-surface-muted); box-shadow: inset 0 0 0 1.5px var(--app-border); cursor: pointer; transition: .18s ease; }
.asset-upload:hover,.asset-upload.is-dragging { color: var(--app-accent); background: var(--app-accent-soft); box-shadow: inset 0 0 0 1.5px var(--app-accent); }
.asset-upload input { position: absolute; inset: 0; width: 100%; height: 100%; color: transparent; opacity: 0; cursor: pointer; font-size: 0; }
.asset-upload input::file-selector-button { display: none; }
.asset-upload strong { color: var(--app-text-secondary); font-size: 13px; }
.asset-upload span { font-size: 11px; }
.asset-upload img { width: 100%; height: 300px; object-fit: contain; background: var(--app-surface-muted); }
.asset-library { overflow: hidden; border-radius: 16px; background: var(--app-surface-muted); }
.asset-library > header { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 11px; }
.asset-library > header label { display: flex; min-height: 38px; flex: 1; align-items: center; gap: 8px; padding: 0 11px; border-radius: 10px; color: var(--app-text-secondary); background: var(--app-surface); }
.asset-library > header input { min-width: 0; flex: 1; border: 0; outline: 0; background: transparent; font: inherit; }
.asset-library nav { display: flex; gap: 4px; }
.asset-library__project-filter { width: min(250px, calc(100% - 22px)); margin: 0 11px 11px; }
.asset-reference-picker .asset-library__project-filter { margin-inline: 0; }
.asset-library__grid { display: grid; max-height: 320px; grid-template-columns: repeat(3,1fr); gap: 10px; overflow-y: auto; padding: 0 11px 11px; }
.asset-library__card { position: relative; display: grid; height: auto; min-height: 0; grid-template-columns: 64px 1fr; gap: 9px; justify-content: stretch; overflow: hidden; padding: 7px; border-radius: 13px; text-align: left; background: var(--app-surface); box-shadow: 0 4px 14px rgb(38 42 62 / 5%); }
.asset-library__card.is-active { color: var(--app-accent); box-shadow: inset 0 0 0 2px var(--app-accent),0 8px 20px rgb(73 75 190 / 12%); }
.asset-library__card img { width: 64px; height: 72px; border-radius: 9px; object-fit: cover; }
.asset-library__card > span { display: grid; min-width: 0; align-content: center; gap: 5px; }
.asset-library__card strong,.asset-library__card small { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.asset-library__card small { color: var(--app-text-secondary); font-size: 10px; font-weight: 450; }
.asset-library__card > svg { position: absolute; top: 7px; right: 7px; padding: 3px; border-radius: 50%; color: var(--app-surface); background: var(--app-accent); }
.asset-library__state { grid-column: 1/-1; display: grid; min-height: 130px; place-items: center; color: var(--app-text-secondary); font-size: 12px; }
.asset-library__paging { display: flex; min-height: 34px; grid-column: 1/-1; align-items: center; justify-content: center; gap: 7px; color: var(--app-text-secondary); font-size: 10px; }
.asset-library__paging svg { animation: asset-library-spin .8s linear infinite; }
@keyframes asset-library-spin { to { transform: rotate(360deg); } }
@keyframes asset-generation-shimmer { 55%,100% { transform: translateX(100%); } }
@keyframes asset-generation-pulse { 70%,100% { box-shadow: 0 0 0 7px rgb(93 95 240 / 0%); } }
.asset-dialog__footer { display: flex; align-items: center; justify-content: space-between; gap: 14px; padding: 14px 22px 18px; background: var(--app-surface); box-shadow: 0 -10px 30px rgb(36 40 57 / 4%); }
.asset-dialog.is-panel .asset-dialog__footer {
  flex-wrap: wrap;
  padding: 12px 24px 16px;
  border-top: 1px solid var(--app-border);
  box-shadow: none;
}
.asset-dialog__footer > div,.asset-generation-options { display: flex; align-items: center; gap: 8px; }
.asset-dialog.is-panel .asset-generation-options { flex-wrap: wrap; min-width: 0; }
.asset-dialog.is-panel .asset-dialog__footer-actions { margin-left: auto; }
.asset-cost { margin-left: 6px; font-size: 10px; font-weight: 600; opacity: .85; }
.asset-generation-options :deep(.app-select:first-child) { width: 190px; }
@container manual-right-pane (max-width: 580px) {
  .asset-dialog.is-panel .asset-form-grid.is-character { grid-template-columns: 1fr; }
  .asset-dialog.is-panel .asset-mode > div,
  .asset-dialog.is-panel .asset-library__grid,
  .asset-dialog.is-panel .asset-generation-history__list { grid-template-columns: 1fr; }
  .asset-dialog.is-panel .asset-reference-input__grid { grid-template-columns: repeat(3,minmax(0,1fr)); }
  .asset-dialog.is-panel .asset-dialog__footer { align-items: stretch; flex-direction: column; }
  .asset-dialog.is-panel .asset-dialog__footer-actions { justify-content: flex-end; width: 100%; }
  .asset-dialog.is-panel .asset-generation-options :deep(.app-select:first-child) { width: 100%; }
}
@media (max-width: 720px) {
  .asset-dialog { width: 100%; border-radius: 0; }
  .asset-form-grid.is-character { grid-template-columns: 1fr; }
  .asset-mode > div,.asset-library__grid { grid-template-columns: 1fr; }
  .asset-reference-input__grid { grid-template-columns: repeat(3,minmax(0,1fr)); }
  .asset-library > header,.asset-dialog__footer { align-items: stretch; flex-direction: column; }
  .asset-generation-options { width: 100%; flex-wrap: wrap; }
  .asset-generation-options :deep(.app-select:first-child) { width: 100%; }
  .asset-generation-options :deep(.image-parameters) { width: 100%; }
  .asset-generation-history__list { grid-template-columns: 1fr; }
}
@media (hover: none) {
  .asset-generated-preview__edit { opacity: 1; transform: none; }
}
@media (prefers-reduced-motion: reduce) {
  .asset-backdrop-enter-active,.asset-backdrop-leave-active,.asset-drawer-enter-active,.asset-drawer-leave-active,.asset-panel-enter-active,.asset-panel-leave-active { transition-duration: .01ms; }
  .asset-generation-history__placeholder svg,.asset-library__paging svg,.asset-generated-preview__overlay svg,.asset-generated-preview__loader svg,.asset-generation-status svg,.asset-generated-preview__status i { animation: none !important; }
  .asset-generated-preview__viewer.is-generating::after,.asset-generated-preview__generating::before { animation: none; opacity: .35; transform: none; }
  .asset-generated-preview__viewer img,.asset-generated-preview__viewer > .asset-generated-preview__zoom,.asset-generated-preview__edit,.asset-generation-history__image img { transition-duration: .01ms; }
  .asset-generation-history__error svg,.asset-error-detail-enter-active,.asset-error-detail-leave-active { transition-duration: .01ms; }
}
</style>
