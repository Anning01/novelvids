<script setup lang="ts">
import { tr } from '@/i18n'

import { computed, nextTick, onMounted, onUnmounted, ref, useId, watch } from 'vue'
import { ElDialog } from 'element-plus'
import '@/features/resource-library/dialog.css'
import {
  Bot,
  Captions,
  CheckCircle2,
  Eraser,
  Eye,
  EyeOff,
  Image,
  KeyRound,
  Pencil,
  Plus,
  Power,
  RefreshCw,
  Server,
  Settings2,
  Trash2,
  Video,
  X,
  Zap,
  Mic,
} from 'lucide-vue-next'
import AppMultiSelect from '@/components/AppMultiSelect.vue'
import AppIconTile from '@/components/AppIconTile.vue'
import AppSelect from '@/components/AppSelect.vue'
import StudioPlatformAccount from '@/components/StudioPlatformAccount.vue'
import { api } from '@/api'
import { defaultPricing } from '@/shared/modelPricing'
import { useAuthStore } from '@/features/auth/authStore'
import { appConfirm, appConfirmState } from '@/shared/confirmDialog'
import { notice } from '@/shared/notice'
import type { AiModelConfig, ConfigEnumItem, EnumItem, GenerationCapabilities, ImageApiProtocol, ImageModelType, ModelPricing, VideoGenerationModelType } from '@/types'

type ModelCategoryId = 'llm' | 'image' | 'video' | 'enhancement' | 'asr' | 'voice_design' | 'watermark_removal' | 'subtitle_removal'
const ERASURE_PRICING_TYPES: Partial<Record<ModelCategoryId, 'remove_watermark' | 'remove_subtitles'>> = {
  watermark_removal: 'remove_watermark',
  subtitle_removal: 'remove_subtitles',
}

interface ModelCategory {
  id: ModelCategoryId
  label: string
  eyebrow: string
  description: string
  taskTypes: number[]
  icon: typeof Bot
}

const categories: ModelCategory[] = [
  {
    id: 'llm',
    get label() { return tr('LLM 大模型') },
    eyebrow: 'LANGUAGE',
    get description() { return tr('负责剧本理解、人物提取、分镜文本生成与来源视频拆解。') },
    taskTypes: [1, 3, 5, 6, 7],
    icon: Bot,
  },
  {
    id: 'image',
    get label() { return tr('生图模型') },
    eyebrow: 'IMAGE',
    get description() { return tr('负责角色定妆、场景概念图和一致性参考图生成。') },
    taskTypes: [2],
    icon: Image,
  },
  {
    id: 'video',
    get label() { return tr('视频模型') },
    eyebrow: 'VIDEO',
    get description() { return tr('负责分镜片段生成、动态镜头和最终视频合成。') },
    taskTypes: [4],
    icon: Video,
  },
]
categories.push({
  id: 'enhancement', get label() { return tr('视频画质增强') }, eyebrow: 'ENHANCEMENT',
  get description() { return tr('单条视频或成片提升清晰度，按后台配置选择输出档位。') },
  taskTypes: [8], icon: Zap,
})
categories.push({
  id: 'asr', get label() { return tr('语音识别') }, eyebrow: 'SPEECH',
  get description() { return tr('负责视频原声转写、智能字幕与时间轴对齐（火山引擎 SeedASR 2.0 等）。') },
  taskTypes: [9], icon: Mic,
})
categories.push({
  id: 'voice_design', get label() { return tr('音色设计') }, eyebrow: '',
  get description() { return tr('按角色设定生成和绑定参考音色。') },
  taskTypes: [12], icon: Mic,
})
categories.push({
  id: 'watermark_removal', get label() { return tr('AI 去水印') }, eyebrow: 'WATERMARK',
  get description() { return tr('自动检测并去除视频中的台标与水印，按秒统一计费。') },
  taskTypes: [13], icon: Eraser,
})
categories.push({
  id: 'subtitle_removal', get label() { return tr('AI 去字幕') }, eyebrow: 'SUBTITLE',
  get description() { return tr('自动检测并去除视频中的硬字幕，按秒统一计费。') },
  taskTypes: [14], icon: Captions,
})
const voiceProtocolOptions = [
  { value: 'mimo_voice_design', label: 'MiMo VoiceDesign' },
  { value: 'openai_compatible', get label() { return tr('OpenAI 兼容') } },
  { value: 'novelvids', label: 'Cat API' },
] as const
const erasureProtocolOptions = [
  { value: 'wenew_erasure', label: 'WeNew' },
  { value: 'novelvids', label: 'Cat API' },
] as const
const VIDEO_MODEL_PRESETS: Record<VideoGenerationModelType, { baseUrl: string; model: string; protocol: ImageApiProtocol }> = {
  seedance_2: { baseUrl: 'https://ark.cn-beijing.volces.com/api/v3', model: 'doubao-seedance-2-0-260128', protocol: 'volcengine_ark' },
  seedance_2_fast: { baseUrl: 'https://ark.cn-beijing.volces.com/api/v3', model: 'doubao-seedance-2-0-fast-260128', protocol: 'volcengine_ark' },
  seedance_2_mini: { baseUrl: 'https://ark.cn-beijing.volces.com/api/v3', model: 'doubao-seedance-2-0-mini-260615', protocol: 'volcengine_ark' },
  seedance_2_5: { baseUrl: 'https://ark.cn-beijing.volces.com/api/v3', model: 'doubao-seedance-2-5-260817', protocol: 'volcengine_ark' },
  seedance_2_5_flash: { baseUrl: 'https://ark.cn-beijing.volces.com/api/v3', model: 'doubao-seedance-2-5-flash-261115', protocol: 'volcengine_ark' },
  guangying_100: { baseUrl: 'https://api.guangying.store/v1', model: 'gy-model-100', protocol: 'guangying' },
  minimax_h3_autodl: { baseUrl: 'https://autodl.art/api/v1/comfyui', model: 'minimax_h3_zm_u24', protocol: 'autodl' },
  minimax_h3: { baseUrl: 'https://api.minimaxi.com', model: 'MiniMax-H3', protocol: 'minimax' },
  wan_3: { baseUrl: 'https://YOUR_WORKSPACE_ID.cn-beijing.maas.aliyuncs.com', model: 'wan3.0-video', protocol: 'dashscope' },
}

const configs = ref<AiModelConfig[]>([])
const taskTypes = ref<EnumItem[]>([])
const imageModelTypes = ref<ConfigEnumItem[]>([])
const videoModelTypes = ref<ConfigEnumItem[]>([])
const loading = ref(true)
const togglingId = ref<number | null>(null)
const auth = useAuthStore()
const platform = computed(() => auth.deploymentRole === 'platform')
const canConnectPlatform = computed(() => !platform.value && auth.isSuperAdmin)
const platformConnected = ref(false)
const platformKeyManagementUrl = ref('')
const platformKeyRevision = ref(0)
const platformBusy = ref(false)
const showPlatformKey = ref(false)
const showPlatformAccount = ref(false)
const platformKey = ref('')
const platformError = ref('')
let initialLoad: Promise<void> | undefined

async function synchronizePlatform(key?: string, automatic = false) {
  if (platformBusy.value) return
  platformBusy.value = true
  platformError.value = ''
  try {
    const { data } = key ? await api.connectStudioPlatform(key) : await api.syncStudioPlatform()
    platformConnected.value = true
    if (key) platformKeyRevision.value += 1
    if (key) {
      platformKey.value = ''
      showPlatformKey.value = false
    }
    await initialLoad
    configs.value = (await api.configs()).data.items
    if (data.unsupported) {
      const channels = Object.entries(data.unsupported).map(([id, type]) => `${id} (${type})`).join('、')
      notice.info(tr('已同步 {p0} 个平台模型，当前版本尚不支持：{p1}', { p0: data.synced, p1: channels }))
    } else if (!automatic) notice.success(tr('已同步 {p0} 个平台模型', { p0: data.synced }))
  } catch (error) {
    platformError.value = error instanceof Error ? error.message : tr('平台模型同步失败')
    if (!automatic && !showPlatformKey.value) notice.error(platformError.value)
  } finally {
    platformBusy.value = false
  }
}

function closePlatformDialog() {
  if (platformBusy.value) return
  showPlatformKey.value = false
  platformKey.value = ''
  platformError.value = ''
}

async function initializePlatform() {
  try {
    const { data } = await api.studioPlatform()
    platformConnected.value = data.connected
    platformKeyManagementUrl.value = data.key_management_url || ''
    if (platformConnected.value) await synchronizePlatform(undefined, true)
  } catch {
    platformError.value = tr('暂时无法读取平台连接状态')
  }
}

// 平台级配置仅超管可见；团队管理员只看到/管理本团队自定义配置
const isTeamAdmin = computed(() => auth.role === 'admin' && !auth.isSuperAdmin)
function canManage(item: AiModelConfig) {
  if (item.scope === 'studio_platform') return false
  if (!isTeamAdmin.value) return true
  return item.scope === 'team'
}
function canToggle(item: AiModelConfig) {
  return canManage(item) || (canConnectPlatform.value && item.scope === 'studio_platform')
}
const showCreate = ref(false)
const creating = ref(false)
const editingConfigId = ref<number | null>(null)
const editingSyncedPricing = ref(false)
const editedBillingUnit = ref<ModelPricing['billing_unit']>()
const showApiKey = ref(false)
const selectedCategoryId = ref<ModelCategoryId>('llm')
const form = ref({ task_types: ['1'], name: '', base_url: '', api_key: '', model: '', api_protocol: 'openai_compatible', image_model_type: '' as ImageModelType | '', video_model_type: '' as VideoGenerationModelType | '', concurrency: 1, supports_tool_calls: false, text_api: 'chat_completions' as 'chat_completions' | 'responses', supports_json_output: false, supports_strict_output: false, schema_in_prompt: false, max_context_characters: '' as number | '', thinking: '', reasoning_effort: '', max_tokens: '' as number | '' })
const outputMode = computed({
  get: () => {
    if (!form.value.supports_strict_output) return 'text'
    return form.value.schema_in_prompt ? 'json_schema_prompt' : 'json_schema'
  },
  set: (value: string) => {
    form.value.supports_json_output = value !== 'text'
    form.value.supports_strict_output = value !== 'text'
    form.value.schema_in_prompt = value === 'json_schema_prompt'
  },
})

function configTaskTypes(item: AiModelConfig) {
  return item.task_types?.length ? item.task_types : [item.task_type]
}

const selectedCategory = computed(() => categories.find(item => item.id === selectedCategoryId.value) ?? categories[0])
const isEditing = computed(() => editingConfigId.value !== null)
const selectedConfigs = computed(() => configs.value.filter(item => configTaskTypes(item).some(value => selectedCategory.value.taskTypes.includes(value))))
const taskOptions = computed(() => selectedCategory.value.taskTypes.map(value => ({
  value: String(value),
  label: tr(taskTypes.value.find(item => item.value === value)?.label || '') || ({ get 1() { return tr('内容理解与人物提取') }, get 2() { return tr('角色与场景参考图') }, get 3() { return tr('分镜规划与提示词') }, get 4() { return tr('视频片段生成') }, get 5() { return tr('项目分析') }, get 6() { return tr('重制') }, get 7() { return tr('创作助手') }, get 8() { return tr('视频画质增强') }, get 9() { return tr('语音识别') }, get 13() { return tr('AI去水印') }, get 14() { return tr('AI去字幕') } }[value] ?? tr('任务 {p0}', { p0: value })),
})))
const imageModelTypeOptions = computed(() => [
  { value: '', label: tr('请选择受支持的模型') },
  ...imageModelTypes.value.map(item => ({ value: String(item.value), label: tr(item.label) })),
])
const videoModelTypeOptions = computed(() => [
  { value: '', label: tr('请选择受支持的视频模型') },
  ...videoModelTypes.value.map(item => ({ value: String(item.value), label: tr(item.label) })),
])
const imageProtocolOptions = computed(() => {
  const allowed = form.value.image_model_type ? generationCapabilities.value.image_protocols?.[form.value.image_model_type] : undefined
  const options = [
    { value: 'openai_compatible', label: tr('OpenAI 兼容（GPT Image / 中转服务）') },
    { value: 'openrouter_compatible', label: tr('OpenRouter 兼容（/images）') },
    { value: 'volcengine_ark', label: tr('火山方舟 Seedream') },
    { value: 'novelvids', label: tr('猫影开放平台') },
  ]
  return allowed ? allowed.flatMap(value => options.filter(option => option.value === value)) : options
})
const reasoningControlId = useId()

const generationCapabilities = ref<GenerationCapabilities>({ image: {}, video: {} })
const enhancementPricing = ref<NonNullable<ModelPricing['tiers']>>([])
const processingOptions = ref<Record<string, unknown>>({})
const enhancementResolutions = computed(() => generationCapabilities.value.media_processing?.resolutions || [])
function toggleEnhancementResolution(value: string, shortSide: number, enabled: boolean) {
  const current = Array.isArray(processingOptions.value.output_resolutions) ? processingOptions.value.output_resolutions as string[] : ['1080p']
  processingOptions.value.output_resolutions = enabled ? [...new Set([...current, value])] : current.filter(item => item !== value)
  if (enabled && !enhancementPricing.value.some(tier => tier.short_side_max === shortSide)) {
    const preset = generationCapabilities.value.media_processing?.pricing.tiers || []
    enhancementPricing.value.push(...preset.filter(tier => tier.short_side_max === shortSide).map(tier => ({ ...tier })))
  }
}
const asrPrice = ref(0)
const voiceDesignPrice = ref<number | string>('')
const textPricing = ref({ input_price_per_1m: 0, cache_input_price_per_1m: '' as number | '', output_price_per_1m: 0 })
const selectedTextPricingPreset = computed(() => generationCapabilities.value.text_pricing?.[form.value.model.trim().toLowerCase()])
function applyTextPricingPreset() {
  const preset = selectedTextPricingPreset.value
  if (!preset) return
  textPricing.value = {
    input_price_per_1m: preset.input_price_per_1m ?? 0,
    cache_input_price_per_1m: preset.cache_input_price_per_1m ?? '',
    output_price_per_1m: preset.output_price_per_1m ?? 0,
  }
}
const tierPrices = ref<Record<string, number>>({})
const inputImagePricing = ref({ first_free: 1, price_per_image: 0 })
const videoRefPrices = ref<Record<string, number>>({})
const discountPricing = ref({ discount: '1', description: '' })
const pixelTierLabels: Record<string, string> = {
  low: '不超过 261 万像素', high_capped: '超过 261 万至 463 万像素',
  single_low: '单图 · 不超过 261 万像素', single_high: '单图 · 超过 261 万像素',
  layer_low: '图层 · 不超过 261 万像素', layer_high: '图层 · 超过 261 万像素',
}
const pricingTierOptions = computed<string[]>(() => {
  if (selectedCategoryId.value === 'image' && editedBillingUnit.value === 'pixel_tier') return Object.keys(tierPrices.value)
  if (selectedCategoryId.value === 'image') return generationCapabilities.value.image[form.value.image_model_type] || []
  if (selectedCategoryId.value === 'video' && editingSyncedPricing.value) {
    const tiers = Object.keys(tierPrices.value)
    if (tiers.length) return tiers
  }
  if (selectedCategoryId.value === 'video') return selectedVideoProtocol.value?.resolutions
    || generationCapabilities.value.video[form.value.video_model_type] || []
  return []
})
const selectedVideoPricingPreset = computed(() => (
  form.value.video_model_type
    ? generationCapabilities.value.video_pricing?.[form.value.video_model_type]
    : undefined
))
const videoBillingUnit = computed(() => (editingSyncedPricing.value ? editedBillingUnit.value : selectedVideoPricingPreset.value?.billing_unit) ?? 'token')
const isSecondBillingVideo = computed(() => videoBillingUnit.value === 'second')

const syncedPricing = computed(() => editingSyncedPricing.value
  ? configs.value.find(item => item.id === editingConfigId.value)?.pricing : undefined)
const referenceVideoTiers = computed(() => {
  if (videoBillingUnit.value === 'per_video') return []
  return editingSyncedPricing.value ? Object.keys(syncedPricing.value?.video_reference_prices ?? {}) : pricingTierOptions.value
})
const showReferenceImagePricing = computed(() => isSecondBillingVideo.value
  && (!editingSyncedPricing.value || !!syncedPricing.value?.input_image))

function applyVideoPricingPreset() {
  const pricing = selectedVideoPricingPreset.value
  tierPrices.value = pricing?.prices ? { ...pricing.prices } : {}
  videoRefPrices.value = pricing?.video_reference_prices
    ? { ...pricing.video_reference_prices }
    : { ...tierPrices.value }
  inputImagePricing.value = pricing?.input_image
    ? { ...pricing.input_image }
    : { first_free: 0, price_per_image: 0 }
}

function iconTone(categoryId: ModelCategoryId) {
  if (categoryId === 'image') return 'image' as const
  if (categoryId === 'video') return 'video' as const
  return 'accent' as const
}

function configsFor(category: ModelCategory) {
  return configs.value.filter(item => configTaskTypes(item).some(value => category.taskTypes.includes(value)))
}

function activeCount(category: ModelCategory) {
  return configsFor(category).filter(item => item.is_active).length
}

function taskLabel(value: number) {
  return tr(taskTypes.value.find(item => item.value === value)?.label || '') || ({ get 1() { return tr('内容理解') }, get 2() { return tr('参考图生成') }, get 3() { return tr('分镜规划') }, get 4() { return tr('视频生成') }, get 5() { return tr('项目分析') }, get 6() { return tr('重制') }, get 7() { return tr('创作助手') } }[value] ?? tr('任务 {p0}', { p0: value }))
}

function protocolLabel(value: string) {
  if (value === 'novelvids') return tr('猫影开放平台')
  if (value === 'wenew_erasure') return 'WeNew'
  if (value === 'volcengine_mediakit') return 'AI MediaKit'
  if (value === 'guangying') return tr('光影')
  if (value === 'autodl') return 'AutoDL ComfyUI'
  if (value === 'minimax') return tr('MiniMax 官方')
  if (value === 'dashscope') return tr('阿里云百炼 DashScope')
  if (value === 'volcengine_ark') return tr('火山方舟 Seedream')
  if (value === 'openrouter_compatible') return tr('OpenRouter 兼容')
  return tr('OpenAI 兼容')
}

function videoProtocolFor(modelType: VideoGenerationModelType | ''): ImageApiProtocol {
  return modelType ? VIDEO_MODEL_PRESETS[modelType].protocol : 'volcengine_ark'
}

const videoProtocolOptions = computed(() => {
  const modelType = form.value.video_model_type
  const options = modelType ? generationCapabilities.value.video_protocols?.[modelType] : undefined
  return options?.map(option => ({ ...option, label: tr(option.label) }))
    || [{ value: videoProtocolFor(modelType), label: protocolLabel(videoProtocolFor(modelType)),
      resolutions: generationCapabilities.value.video[modelType] || [] }]
})
const selectedVideoProtocol = computed(() => videoProtocolOptions.value.find(option => option.value === form.value.api_protocol))
const selectedVideoProtocolHint = computed(() => {
  if (form.value.api_protocol === 'novelvids') return tr('使用平台的 /v1 地址、视频模型 ID 和 API Key。')
  if (form.value.video_model_type === 'minimax_h3_autodl') {
    return tr('填写 ComfyUI 分组 Token；模型名称填写工作流 ID。支持参考图和音频，不支持参考视频或首尾帧。')
  }
  if (form.value.video_model_type === 'minimax_h3') {
    return tr('提交到 /v2/video_generation，并从 /v2/query/video_generation/{task_id} 查询结果。')
  }
  if (form.value.api_protocol === 'guangying') return tr('使用光影 API Key，提交到 /v1/video/generations。')
  if (form.value.video_model_type === 'wan_3') {
    return tr('请将 YOUR_WORKSPACE_ID 替换为百炼业务空间 ID；提交到 video-synthesis，并从 /api/v1/tasks/{task_id} 查询。')
  }
  return tr('提交到 /contents/generations/tasks，并通过任务 ID 异步查询结果。')
})

async function load() {
  loading.value = true
  try {
    const [configResponse, enumResponse, capabilitiesResponse] = await Promise.all([
      api.configs(),
      api.enums(),
      api.generationCapabilities(),
    ])
    configs.value = configResponse.data.items
    taskTypes.value = enumResponse.data.ai_task_type || []
    imageModelTypes.value = enumResponse.data.image_model_type || []
    videoModelTypes.value = enumResponse.data.video_model_type || []
    generationCapabilities.value = capabilitiesResponse.data
  } catch (error) {
    notice.error((error as Error).message)
  } finally {
    loading.value = false
  }
}

function openCreate(categoryId: ModelCategoryId = selectedCategoryId.value) {
  editedBillingUnit.value = undefined
  editingSyncedPricing.value = false
  selectedCategoryId.value = categoryId
  const category = categories.find(item => item.id === categoryId) ?? categories[0]
  form.value = { task_types: [String(category.id === 'llm' ? 7 : category.taskTypes[0])], name: '', base_url: category.id === 'video' ? 'https://ark.cn-beijing.volces.com/api/v3' : '', api_key: '', model: '', api_protocol: category.id === 'image' || category.id === 'video' ? 'volcengine_ark' : 'openai_compatible', image_model_type: category.id === 'image' ? 'seedream_5_lite' : '', video_model_type: category.id === 'video' ? 'seedance_2' : '', concurrency: 1, supports_tool_calls: false, text_api: 'chat_completions' as 'chat_completions' | 'responses', supports_json_output: false, supports_strict_output: false, schema_in_prompt: false, max_context_characters: '' as number | '', thinking: '', reasoning_effort: '', max_tokens: '' as number | '' }
  const asrPreset = generationCapabilities.value.audio_recognition
  voiceDesignPrice.value = ''
  if (category.id === 'voice_design') form.value.api_protocol = 'mimo_voice_design'
  if (ERASURE_PRICING_TYPES[category.id]) {
    form.value.api_protocol = 'wenew_erasure'
    form.value.base_url = 'https://api.wenew.tv'
    form.value.model = ERASURE_PRICING_TYPES[category.id]!
  }
  asrPrice.value = asrPreset?.pricing?.price_per_minute ?? 0
  if (category.id === 'asr' && asrPreset) Object.assign(form.value, { base_url: asrPreset.base_url, model: asrPreset.model, api_protocol: asrPreset.api_protocol })
  textPricing.value = { input_price_per_1m: 0, cache_input_price_per_1m: '', output_price_per_1m: 0 }
  tierPrices.value = category.id === 'image' || category.id === 'video' || category.id === 'asr'
    ? (defaultPricing(category.id, pricingTierOptions.value).prices ?? {})
    : {}
  inputImagePricing.value = { first_free: 1, price_per_image: 0 }
  videoRefPrices.value = {}
  if (category.id === 'video') applyVideoPricingPreset()
  if (category.id === 'enhancement') {
    const preset = generationCapabilities.value.media_processing
    if (!preset) { notice.error(tr('画质增强能力尚未加载')); return }
    form.value.base_url = preset.base_url
    form.value.model = preset.model
    form.value.api_protocol = preset.api_protocol
    enhancementPricing.value = (preset.pricing.tiers || []).map(tier => ({ ...tier }))
    processingOptions.value = { ...preset.processing_options }
  }
  discountPricing.value = { discount: '1', description: '' }
  editingConfigId.value = null
  showApiKey.value = false
  showCreate.value = true
}

function openEdit(item: AiModelConfig) {
  const localVideoType = (Object.keys(VIDEO_MODEL_PRESETS) as VideoGenerationModelType[])
    .find(type => type === item.video_model_type) || ''
  editingSyncedPricing.value = item.scope === 'studio_platform'
  editedBillingUnit.value = item.pricing?.billing_unit
  const category = categories.find(value => value.taskTypes.includes(item.task_type)) ?? categories[0]
  selectedCategoryId.value = category.id
  editingConfigId.value = item.id
  showApiKey.value = false
  form.value = {
    task_types: configTaskTypes(item)
      .filter(taskType => category.taskTypes.includes(taskType))
      .map(String),
    name: item.name,
    base_url: item.base_url || '',
    api_key: item.api_key || '',
    model: item.model || '',
    api_protocol: item.api_protocol || (category.id === 'video' ? videoProtocolFor(localVideoType) : 'openai_compatible'),
    image_model_type: item.image_model_type || '',
    video_model_type: localVideoType,
    concurrency: item.concurrency,
    supports_tool_calls: item.supports_tool_calls ?? false,
    text_api: item.text_api ?? 'chat_completions',
    supports_json_output: item.supports_json_output ?? false,
    supports_strict_output: item.supports_strict_output ?? false,
    schema_in_prompt: item.schema_in_prompt ?? false,
    max_context_characters: item.max_context_characters ?? '',
    thinking: item.thinking ?? '',
    reasoning_effort: item.reasoning_effort ?? '',
    max_tokens: item.max_tokens ?? '',
  }
  textPricing.value = item.pricing?.type === 'text'
    ? { input_price_per_1m: item.pricing.input_price_per_1m ?? 0, cache_input_price_per_1m: item.pricing.cache_input_price_per_1m ?? '', output_price_per_1m: item.pricing.output_price_per_1m ?? 0 }
    : { input_price_per_1m: 0, cache_input_price_per_1m: '', output_price_per_1m: 0 }
  asrPrice.value = item.pricing?.price_per_minute ?? 0
  voiceDesignPrice.value = item.pricing?.price_per_second ?? ''
  tierPrices.value = item.pricing?.prices ? { ...item.pricing.prices } : {}
  inputImagePricing.value = item.pricing?.input_image
    ? { first_free: item.pricing.input_image.first_free, price_per_image: item.pricing.input_image.price_per_image }
    : { first_free: 1, price_per_image: 0 }
  videoRefPrices.value = item.pricing?.video_reference_prices ? { ...item.pricing.video_reference_prices } : {}
  enhancementPricing.value = (item.pricing?.tiers || []).map(tier => ({ ...tier }))
  processingOptions.value = { ...(item.processing_options || {}) }
  discountPricing.value = {
    discount: String(item.pricing?.discount ?? 1),
    description: item.pricing?.discount_description ?? '',
  }
  showCreate.value = true
}

async function importPlatformImageTariff() {
  const id = editingConfigId.value
  if (!id) return
  try {
    const { data } = await api.platformImageTariff(id)
    if (!showCreate.value || editingConfigId.value !== id) return
    editedBillingUnit.value = data.billing_unit
    tierPrices.value = { ...data.prices }
    inputImagePricing.value = data.input_image ?? { first_free: 0, price_per_image: 0 }
    discountPricing.value = { discount: String(data.discount ?? 1), description: data.discount_description ?? '' }
  } catch (error) {
    notice.error((error as Error).message)
  }
}

function changeImageModelType() {
  if (!imageProtocolOptions.value.some(option => option.value === form.value.api_protocol)) {
    const first = imageProtocolOptions.value[0]
    if (first) form.value.api_protocol = first.value as ImageApiProtocol
  }
}

function changeVideoModelType() {
  if (!form.value.video_model_type) return
  const preset = VIDEO_MODEL_PRESETS[form.value.video_model_type]
  if (form.value.api_protocol === 'novelvids' && videoProtocolOptions.value.some(option => option.value === form.value.api_protocol)) {
    applyVideoPricingPreset()
    return
  }
  form.value.base_url = preset.baseUrl
  form.value.model = preset.model
  form.value.api_protocol = preset.protocol
  applyVideoPricingPreset()
}

function selectVideoProtocol(value: string) {
  if (value === form.value.api_protocol) return
  form.value.api_protocol = value as ImageApiProtocol
  const preset = form.value.video_model_type ? VIDEO_MODEL_PRESETS[form.value.video_model_type] : undefined
  form.value.base_url = preset?.protocol === value ? preset.baseUrl : ''
  form.value.model = preset?.protocol === value ? preset.model : ''
}

function selectImageModelType(value: string) {
  form.value.image_model_type = value as ImageModelType | ''
  changeImageModelType()
}

function selectVideoModelType(value: string) {
  form.value.video_model_type = value as VideoGenerationModelType | ''
  changeVideoModelType()
}

function selectImageProtocol(value: string) {
  form.value.api_protocol = value as ImageApiProtocol
}



async function saveConfig() {
  if (!form.value.task_types.length) {
    notice.error(tr('请至少选择一个能力用途'))
    return
  }
  // 原生 select 的 required 校验由共享选择器接管，避免空模型类型被提交。
  if (selectedCategoryId.value === 'image' && !form.value.image_model_type) {
    notice.error(tr('请选择受支持的模型'))
    return
  }
  if (selectedCategoryId.value === 'image' && pricingTierOptions.value.some(tier =>
    typeof tierPrices.value[tier] !== 'number' || !Number.isFinite(tierPrices.value[tier]) || tierPrices.value[tier]! < 0)) {
    notice.error(tr('请配置全部清晰度档位的输出图单价'))
    return
  }
  if (selectedCategoryId.value === 'video' && !editingSyncedPricing.value && !form.value.video_model_type) {
    notice.error(tr('请选择受支持的视频模型'))
    return
  }
  if ((selectedCategoryId.value === 'voice_design' || Boolean(ERASURE_PRICING_TYPES[selectedCategoryId.value]))
    && (typeof voiceDesignPrice.value !== 'number' || !Number.isFinite(voiceDesignPrice.value) || voiceDesignPrice.value < 0)) {
    notice.error(ERASURE_PRICING_TYPES[selectedCategoryId.value] ? tr('请填写有效的每秒价格') : tr('请填写有效的音色设计每秒价格'))
    return
  }
  const multiplierText = discountPricing.value.discount.trim().normalize('NFKC').replace(/。/g, '.')
  const multiplier = Number(multiplierText)
  if (!/^\+?(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?$/i.test(multiplierText) || !Number.isFinite(multiplier) || multiplier <= 0) {
    notice.error(tr('请输入大于 0 的收费倍率，例如 1.2。'))
    modelDialog.value?.querySelector<HTMLInputElement>('[name="billing-multiplier"]')?.focus()
    return
  }
  creating.value = true
  try {
    const taskTypes = form.value.task_types.map(Number)
    const tierPriceEntries = (source: Record<string, number>, tiers = pricingTierOptions.value) => Object.fromEntries(
      tiers.map(tier => {
        const value = source[tier]
        return [tier, typeof value === 'number' && !Number.isNaN(value) ? value : 0]
      })
    )
    let pricing: ModelPricing
    if (selectedCategoryId.value === 'enhancement') {
      pricing = { type: 'media_processing', currency: 'CNY', billing_unit: 'minute', tiers: enhancementPricing.value }
    } else if (selectedCategoryId.value === 'asr') {
      pricing = { type: 'asr', currency: 'CNY', billing_unit: 'minute', price_per_minute: asrPrice.value }
    } else if (selectedCategoryId.value === 'voice_design') {
      pricing = { type: 'voice_design', currency: 'CNY', billing_unit: 'second', price_per_second: Number(voiceDesignPrice.value) }
    } else if (ERASURE_PRICING_TYPES[selectedCategoryId.value]) {
      pricing = { type: ERASURE_PRICING_TYPES[selectedCategoryId.value]!, currency: 'CNY', billing_unit: 'second', price_per_second: Number(voiceDesignPrice.value) }
    } else if (selectedCategoryId.value === 'llm') {
      pricing = {
        type: 'text',
        currency: 'CNY',
        input_price_per_1m: Number(textPricing.value.input_price_per_1m) || 0,
        output_price_per_1m: Number(textPricing.value.output_price_per_1m) || 0,
        ...(textPricing.value.cache_input_price_per_1m !== ''
          ? { cache_input_price_per_1m: Number(textPricing.value.cache_input_price_per_1m) }
          : {}),
      }
    } else if (selectedCategoryId.value === 'image') {
      pricing = {
        type: 'image',
        ...(editedBillingUnit.value === 'pixel_tier' ? { billing_unit: 'pixel_tier' as const } : {}),
        currency: 'CNY',
        prices: tierPriceEntries(tierPrices.value),
        input_image: {
          first_free: Number(inputImagePricing.value.first_free) || 0,
          price_per_image: Number(inputImagePricing.value.price_per_image) || 0,
        },
      }
    } else {
      pricing = {
        type: 'video',
        currency: 'CNY',
        billing_unit: videoBillingUnit.value,
        prices: tierPriceEntries(tierPrices.value),
        ...(referenceVideoTiers.value.length ? { video_reference_prices: tierPriceEntries(videoRefPrices.value, referenceVideoTiers.value) } : {}),
      }
      if (showReferenceImagePricing.value) {
        pricing.input_image = {
          first_free: Number(inputImagePricing.value.first_free) || 0,
          price_per_image: Number(inputImagePricing.value.price_per_image) || 0,
        }
      }
    }
    pricing.discount = multiplier
    const discountDescription = discountPricing.value.description.trim()
    if (discountDescription) pricing.discount_description = discountDescription
    const payload = {
      ...form.value,
      api_protocol: form.value.api_protocol,
      processing_options: selectedCategoryId.value === 'enhancement' ? processingOptions.value : null,
      task_type: taskTypes[0],
      task_types: taskTypes,
      max_context_characters: form.value.max_context_characters || null,
      thinking: form.value.thinking || null,
      reasoning_effort: form.value.reasoning_effort || null,
      max_tokens: form.value.max_tokens || null,
      image_model_type: selectedCategoryId.value === 'image' ? form.value.image_model_type || null : null,
      video_model_type: selectedCategoryId.value === 'video' ? form.value.video_model_type || null : null,
      pricing,
    }
    if (editingConfigId.value !== null) {
      await api.updateConfig(editingConfigId.value, editingSyncedPricing.value ? { pricing, ...(selectedCategoryId.value === 'llm' ? { thinking: payload.thinking, reasoning_effort: payload.reasoning_effort } : {}) } : payload)
    } else {
      await api.createConfig(payload)
    }
    showCreate.value = false
    await load()
    notice.success(isEditing.value ? tr('模型配置已更新') : tr('模型配置已创建'))
  } catch (error) {
    notice.error((error as Error).message)
  } finally {
    creating.value = false
  }
}

async function activate(item: AiModelConfig) {
  if (togglingId.value !== null) return
  togglingId.value = item.id
  try {
    await api.activateConfig(item.id)
    await load()
    notice.success(tr('已启用 {p0}', { p0: item.name }))
  } catch (error) {
    notice.error((error as Error).message)
  } finally { togglingId.value = null }
}

async function deactivate(item: AiModelConfig) {
  if (togglingId.value !== null) return
  togglingId.value = item.id
  try {
    await api.deactivateConfig(item.id)
    await load()
    notice.success(tr('已停用 {p0}', { p0: item.name }))
  } catch (error) {
    notice.error((error as Error).message)
  } finally { togglingId.value = null }
}

async function remove(item: AiModelConfig) {
  if (!await appConfirm({
    title: tr('删除模型配置「{p0}」？', { p0: item.name }),
    get message() { return tr('删除后该模型将无法继续用于新的生成任务。') },
    get confirmLabel() { return tr('删除配置') },
    tone: 'danger',
  })) return
  try {
    await api.deleteConfig(item.id)
    await load()
    notice.success(tr('模型配置已删除'))
  } catch (error) {
    notice.error((error as Error).message)
  }
}

// 模型弹窗：Esc 快速取消，并把焦点收进弹窗、关闭后归还给触发按钮。
const modelDialog = ref<HTMLElement | null>(null)
let dialogTrigger: HTMLElement | null = null

function closeModelDialog() {
  showCreate.value = false
}

function onWindowKeydown(event: KeyboardEvent) {
  if (event.key !== 'Escape' || event.repeat || !showCreate.value) return
  if (appConfirmState.open) return
  event.preventDefault()
  closeModelDialog()
}

watch(showCreate, async open => {
  if (open) {
    dialogTrigger = document.activeElement instanceof HTMLElement ? document.activeElement : null
    await nextTick()
    modelDialog.value?.querySelector<HTMLInputElement>(editingSyncedPricing.value ? (selectedCategoryId.value === 'llm' ? 'input[name="model-thinking"]' : '.pricing-editor input') : 'input[name="model-config-name"]')?.focus()
    return
  }
  dialogTrigger?.focus()
  dialogTrigger = null
})

onMounted(() => {
  window.addEventListener('keydown', onWindowKeydown)
  initialLoad = load()
  if (canConnectPlatform.value) void initializePlatform()
})
onUnmounted(() => window.removeEventListener('keydown', onWindowKeydown))
</script>

<template>
  <main class="model-settings-page">
    <header class="model-settings-header">
      <div>
        <span>MODEL CONFIGURATION</span>
        <h1>{{ tr('模型配置') }}</h1>
        <p>{{ tr('统一管理文本、图片、视频与画质增强模型。') }}</p>
      </div>
      <div class="model-header-actions">
        <AppButton v-if="canConnectPlatform && platformConnected" variant="secondary" size="lg" type="button" aria-haspopup="dialog" @click="showPlatformAccount = true">{{ tr('平台账户') }}</AppButton>
        <AppButton v-if="canConnectPlatform" variant="secondary" size="lg" type="button" :disabled="platformBusy" aria-haspopup="dialog" @click="showPlatformKey = true"><KeyRound :size="16" />{{ tr(platformConnected ? '更换平台 API Key' : '连接开放平台') }}</AppButton>
        <AppButton v-if="canConnectPlatform && platformConnected" variant="secondary" size="lg" type="button" :loading="platformBusy" @click="synchronizePlatform()"><RefreshCw :size="16" />{{ tr('同步模型') }}</AppButton>
        <AppButton variant="primary" size="lg" type="button" @click="openCreate()"><Plus :size="16" />{{ tr('添加模型') }}</AppButton>
      </div>
    </header>

    <template v-if="canConnectPlatform">
      <ElDialog class="resource-library-dialog" :model-value="showPlatformKey"
        :title="tr(platformConnected ? '更换平台 API Key' : '连接开放平台')" width="min(480px, calc(100vw - 32px))"
        align-center append-to-body destroy-on-close :show-close="!platformBusy"
        :close-on-click-modal="!platformBusy" :close-on-press-escape="!platformBusy"
        @update:model-value="closePlatformDialog">
        <form class="platform-connection" @submit.prevent="platformKey.trim() && synchronizePlatform(platformKey.trim())">
          <label for="studio-platform-key">{{ tr('平台 API Key') }}</label>
          <input id="studio-platform-key" v-model="platformKey" type="password" autocomplete="off" spellcheck="false"
            maxlength="128" name="platform-api-key" aria-describedby="studio-platform-key-help" required :disabled="platformBusy" />
          <p id="studio-platform-key-help" class="platform-connection-help">{{ tr('在猫影开放平台登录后，进入「API Keys」，创建用途为「猫影工作台」的密钥，再复制到这里。') }}
            <a v-if="platformKeyManagementUrl" :href="platformKeyManagementUrl" target="_blank" rel="noopener noreferrer">{{ tr('前往获取 API Key（新窗口）') }}</a>
          </p>
          <p v-if="platformError" class="platform-connection-error" role="alert">{{ platformError }}</p>
          <footer>
            <AppButton variant="secondary" :disabled="platformBusy" @click="closePlatformDialog">{{ tr('取消') }}</AppButton>
            <AppButton variant="primary" type="submit" :disabled="!platformKey.trim()" :loading="platformBusy">{{ tr('保存并同步') }}</AppButton>
          </footer>
        </form>
      </ElDialog>
      <ElDialog v-model="showPlatformAccount" class="resource-library-dialog" :title="tr('平台账户')"
        width="min(480px, calc(100vw - 32px))" align-center append-to-body destroy-on-close>
        <StudioPlatformAccount :account-revision="platformKeyRevision" />
      </ElDialog>
    </template>
    <section v-if="isTeamAdmin" class="model-source-banner">
      <div class="model-source-copy">
        <strong>{{ configs.length ? tr('本团队已配置 {p0} 个模型', { p0: configs.length }) : tr('尚未配置团队模型') }}</strong>
        <p>{{ tr('此处只管理团队自建模型。启用后自动使用自建来源；当前任务没有可用自建模型时，使用平台模型，费用从团队余额扣除。') }}</p>
      </div>
    </section>
    <section class="model-category-grid" :aria-label="tr('模型能力分类')">
      <AppButton
        v-for="category in categories"
        :key="category.id"
        type="button"
        variant="ghost"
        :active="selectedCategoryId === category.id"
        class="model-category-card"
        :class="[`is-${category.id}`, { 'is-active': selectedCategoryId === category.id }]"
        :aria-pressed="selectedCategoryId === category.id"
        @click="selectedCategoryId = category.id"
      >
        <AppIconTile :tone="iconTone(category.id)" size="lg"><component :is="category.icon" :size="22" /></AppIconTile>
        <span class="category-copy"><small v-if="category.eyebrow">{{ category.eyebrow }}</small><strong>{{ category.label }}</strong><p>{{ category.description }}</p></span>
        <span class="category-status"><i :class="{ 'is-ready': activeCount(category) }" />{{ activeCount(category) ? tr('{p0} 个模型运行中', { p0: activeCount(category) }) : tr('尚未启用') }}</span>
      </AppButton>
    </section>

    <section class="model-config-section">
      <header>
        <div>
          <span>{{ selectedCategory.eyebrow }} MODELS</span>
          <h2>{{ selectedCategory.label }}</h2>
          <p>{{ selectedCategory.description }}</p>
        </div>
        <AppButton variant="secondary" size="sm" type="button" @click="openCreate(selectedCategory.id)"><Plus :size="15" />{{ tr('添加 {p0}', { p0: selectedCategory.label }) }}</AppButton>
      </header>

      <div v-if="loading" class="model-state">{{ tr('正在读取模型配置…') }}</div>
      <div v-else-if="selectedConfigs.length" class="model-config-list">
        <article v-for="item in selectedConfigs" :key="item.id" class="model-config-card" :class="{ 'is-active': item.is_active }">
          <AppIconTile :tone="iconTone(selectedCategory.id)"><component :is="selectedCategory.icon" :size="19" /></AppIconTile>
          <div class="config-main">
            <div class="config-title">
              <h3>{{ item.name }}</h3>
              <span v-if="!isTeamAdmin && item.scope" class="scope-badge" :class="item.scope === 'team' ? 'is-team' : 'is-official'">{{ tr(item.scope === 'studio_platform' ? '平台同步' : item.scope === 'official' ? '平台配置' : '团队配置') }}</span>
              <span :class="{ 'is-active': item.is_active }">{{ item.is_active ? tr('已启动') : tr('未启动') }}</span>
            </div>
            <p>{{ configTaskTypes(item).filter(taskType => selectedCategory.taskTypes.includes(taskType)).map(taskLabel).join(' · ') }}</p>
            <div class="config-metadata">
              <span><Settings2 :size="13" />{{ item.model || tr('未设置模型名称') }}</span>
              <span><Zap :size="13" />{{ tr('并发') }} {{ item.concurrency }}</span>
              <span v-if="selectedCategory.id === 'image'">{{ protocolLabel(item.api_protocol) }}</span>
              <span v-if="selectedCategory.id === 'image'">{{ imageModelTypes.find(type => type.value === item.image_model_type)?.label || tr('未选择受支持类型') }}</span>
              <span v-if="selectedCategory.id === 'video'">{{ videoModelTypes.find(type => type.value === item.video_model_type)?.label || tr('未选择受支持类型') }}</span>
              <span v-if="selectedCategory.id === 'llm' && item.supports_json_output">{{ tr('结构化输出') }}</span>
            </div>
          </div>
          <div class="config-actions">
            <template v-if="canToggle(item)">
              <AppButton v-if="!item.is_active" variant="soft" size="sm" type="button" :title="tr('启用配置')" :aria-label="tr('启用模型 {p0}', { p0: item.name })" :loading="togglingId === item.id" :disabled="togglingId !== null" @click="activate(item)"><Power :size="15" /><span>{{ tr('启用') }}</span></AppButton>
              <template v-else>
                <span class="active-check"><CheckCircle2 :size="16" />{{ tr('运行中') }}</span>
                <AppButton variant="soft" size="sm" type="button" :title="tr('停用配置')" :aria-label="tr('停用模型 {p0}', { p0: item.name })" :loading="togglingId === item.id" :disabled="togglingId !== null" @click="deactivate(item)"><Power :size="15" /><span>{{ tr('停用') }}</span></AppButton>
              </template>
            </template>
              <span v-if="canManage(item)" class="config-icon-actions">
                <AppButton variant="secondary" size="sm" icon-only type="button" :aria-label="tr('编辑配置')" :title="tr('编辑配置')" @click="openEdit(item)"><Pencil :size="15" /></AppButton>
                <AppButton variant="danger" size="sm" icon-only type="button" :aria-label="tr('删除配置')" :title="tr('删除配置')" @click="remove(item)"><Trash2 :size="15" /></AppButton>
              </span>
            <AppButton v-else-if="canConnectPlatform && item.scope === 'studio_platform'" variant="secondary" size="sm" @click="openEdit(item)">{{ selectedCategory.id === 'llm' ? tr('本地设置') : tr('编辑本地价格') }}</AppButton>
            <span v-else class="official-badge" :title="tr('官方配置由平台维护，团队管理员只读')">{{ tr('只读') }}</span>
          </div>
        </article>
      </div>
      <div v-else class="model-empty-state">
        <span><component :is="selectedCategory.icon" :size="25" /></span>
        <h3>{{ tr('还没有') }}{{ selectedCategory.label }}</h3>
        <p>{{ selectedCategory.description }}</p>
        <AppButton variant="primary" size="sm" type="button" @click="openCreate(selectedCategory.id)"><Plus :size="15" />{{ tr('添加第一个配置') }}</AppButton>
      </div>
    </section>
    <div v-if="showCreate" class="model-modal-backdrop" @click.self="showCreate = false">
      <form
        ref="modelDialog"
        class="model-modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby="model-modal-title"
        autocomplete="off"
        @submit.prevent="saveConfig"
        @keydown.esc.stop="closeModelDialog"
      >
        <header>
          <div><AppIconTile :tone="iconTone(selectedCategory.id)" size="sm"><component :is="selectedCategory.icon" :size="18" /></AppIconTile><div><small>{{ isEditing ? 'EDIT MODEL' : 'ADD MODEL' }}</small><h2 id="model-modal-title">{{ editingSyncedPricing ? tr('本地调用设置与价格') : (isEditing ? tr('编辑') : tr('添加')) + selectedCategory.label }}</h2></div></div>
          <AppButton variant="soft" size="sm" icon-only type="button" :aria-label="tr('关闭')" @click="showCreate = false"><X :size="18" /></AppButton>
        </header>

        <div v-if="!editingSyncedPricing" class="model-form-grid">
          <label v-if="selectedCategory.taskTypes.length > 1" class="is-full">
            <span>{{ tr('能力用途') }}</span>
            <AppMultiSelect v-model="form.task_types" :ariaLabel="tr('能力用途')" :options="taskOptions" />
            <small v-if="selectedCategory.id === 'llm'">{{ tr('剧本、设定和分镜文本使用「创作助手」用途，并需要 JSON Schema 严格输出能力。') }}</small>
            <small>{{ tr('可同时选择多个用途；勾选“重制”表示该模型支持多模态看图（或视频输入）并可用于来源视频拆解。') }}</small>
          </label>
          <label class="is-full"><span>{{ tr('配置名称') }}</span><input v-model="form.name" name="model-config-name" required autocomplete="off" :placeholder="tr('例如：豆包 Seed 1.6')" /></label>
          <label class="is-full"><span>Base URL</span><span class="input-with-icon"><Server :size="15" /><input v-model="form.base_url" name="model-service-base-url" required autocomplete="off" inputmode="url" spellcheck="false" placeholder="https://api.example.com/v1" /></span></label>
          <label class="is-full">
            <span>API Key</span>
            <span class="input-with-icon secret-input">
              <KeyRound :size="15" />
              <input v-model="form.api_key" name="model-service-api-key" :type="showApiKey ? 'text' : 'password'" required autocomplete="new-password" autocapitalize="none" spellcheck="false" :placeholder="tr('输入模型服务密钥')" />
              <AppButton variant="ghost" size="sm" icon-only type="button" :aria-label="showApiKey ? tr('隐藏 API Key') : tr('显示 API Key')" :title="showApiKey ? tr('隐藏 API Key') : tr('显示 API Key')" @click="showApiKey = !showApiKey">
                <EyeOff v-if="showApiKey" :size="16" />
                <Eye v-else :size="16" />
              </AppButton>
            </span>
          </label>
          <label><span>{{ tr('模型名称') }}</span><input v-model="form.model" name="model-id" required autocomplete="off" spellcheck="false" :placeholder="tr('模型 ID')" /></label>
          <label><span>{{ tr('并发数') }}</span><input v-model.number="form.concurrency" name="model-concurrency" type="number" min="1" required /></label>
          <label v-if="selectedCategory.id === 'image'" class="is-full">
            <span>{{ tr('生图模型类型') }}</span>
            <AppSelect
              :model-value="form.image_model_type"
              :options="imageModelTypeOptions"
              :ariaLabel="tr('生图模型类型')"
              :menu-z-index="2000"
              @update:model-value="selectImageModelType"
            />
            <small>{{ tr('支持 Seedream 与 GPT Image 系列；清晰度、比例与格式由所选类型的后台能力定义。') }}</small>
          </label>
          <label v-if="selectedCategory.id === 'video'" class="is-full">
            <span>{{ tr('视频模型类型') }}</span>
            <AppSelect
              :model-value="form.video_model_type"
              :options="videoModelTypeOptions"
              :ariaLabel="tr('视频模型类型')"
              :menu-z-index="2000"
              @update:model-value="selectVideoModelType"
            />
            <small>{{ tr('支持 Seedance 系列与 MiniMax H3；分辨率、比例、时长和请求格式由后台能力与适配器定义。') }}</small>
          </label>
          <label v-if="selectedCategory.id === 'voice_design' || Boolean(ERASURE_PRICING_TYPES[selectedCategory.id])" class="is-full">
            <span>{{ tr('接口协议') }}</span>
            <AppSelect
              :model-value="form.api_protocol"
              :options="[...(ERASURE_PRICING_TYPES[selectedCategory.id] ? erasureProtocolOptions : voiceProtocolOptions)]"
              :ariaLabel="tr('接口协议')"
              @update:model-value="form.api_protocol = $event as ImageApiProtocol"
            />
          </label>
          <label v-if="selectedCategory.id === 'video'" class="is-full">
            <span>{{ tr('接口协议') }}</span>
            <AppSelect
              :model-value="form.api_protocol"
              :options="videoProtocolOptions"
              :ariaLabel="tr('视频接口协议')"
              :menu-z-index="2000"
              @update:model-value="selectVideoProtocol"
            />
            <small>{{ selectedVideoProtocolHint }}</small>
          </label>
          <label v-if="selectedCategory.id === 'image'" class="is-full">
            <span>{{ tr('接口协议') }}</span>
            <AppSelect
              :model-value="form.api_protocol"
              :options="imageProtocolOptions"
              :ariaLabel="tr('接口协议')"
              :menu-z-index="2000"
              @update:model-value="selectImageProtocol"
            />
            <small>{{ tr('协议决定请求字段与尺寸适配，不依赖模型名称猜测供应商。') }}</small>
          </label>
          <label v-if="selectedCategory.id === 'llm'">
            <span>{{ tr('上下文字符上限') }}</span>
            <input
              v-model.number="form.max_context_characters"
              name="model-max-context-characters"
              type="number"
              min="1"
              :placeholder="tr('留空表示不预检')"
            />
          </label>

          <label v-if="selectedCategory.id === 'llm'">
            <span>{{ tr('最大输出 token') }}</span>
            <input
              v-model.number="form.max_tokens"
              name="model-max-tokens"
              type="number"
              min="1"
              :placeholder="tr('留空按模型默认')"
            />
            <small>{{ tr('限制单次请求输出，避免 JSON 因达到 token 上限被截断。') }}</small>
          </label>
          <label v-if="selectedCategory.id === 'llm'">
            <span>{{ tr('文本接口') }}</span>
            <AppSelect v-model="form.text_api" :ariaLabel="tr('文本接口')" :menu-z-index="2000"
              :options="[{ value: 'chat_completions', label: 'Chat Completions' }, { value: 'responses', label: 'Responses' }]" />
          </label>
          <label v-if="selectedCategory.id === 'llm'">
            <span>{{ tr('结构化输出') }}</span>
            <AppSelect v-model="outputMode" :ariaLabel="tr('结构化输出')" :menu-z-index="2000"
              :options="[
                { value: 'text', label: tr('不支持') },
                { value: 'json_schema', label: 'JSON Schema' },
                { value: 'json_schema_prompt', label: tr('JSON Schema（兼容模式）') },
              ]" />
            <small v-if="outputMode === 'json_schema_prompt'">{{ tr('同时把字段定义写入提示词，适用于未按 Schema 返回字段的网关。') }}</small>
          </label>
        </div>

        <div v-if="selectedCategory.id === 'llm'" class="model-form-grid reasoning-controls">
          <label :for="`${reasoningControlId}-thinking`">
            <span :id="`${reasoningControlId}-thinking-label`">{{ tr('思考模式（thinking）') }}</span>
            <input :id="`${reasoningControlId}-thinking`" v-model.trim="form.thinking" name="model-thinking" :aria-labelledby="`${reasoningControlId}-thinking-label`" :aria-describedby="`${reasoningControlId}-thinking-help`"
              :list="`${reasoningControlId}-thinking-values`" :placeholder="tr('按模型默认，不发送参数')" maxlength="64" autocomplete="off" />
            <datalist :id="`${reasoningControlId}-thinking-values`">
              <option value="enabled">{{ tr('开启思考') }}</option>
              <option value="disabled">{{ tr('关闭思考') }}</option>
              <option v-for="level in ['low', 'medium', 'high', 'max']" :key="level" :value="level" />
            </datalist>
            <small :id="`${reasoningControlId}-thinking-help`">{{ form.text_api === 'responses' ? tr('Responses 使用 reasoning.effort；disabled 对应 none，enabled 沿用所设强度或模型默认值。') : tr('enabled/disabled 发送 thinking.type；其他值作为顶层 thinking 原样发送。') }}</small>
          </label>
          <label :for="`${reasoningControlId}-effort`">
            <span :id="`${reasoningControlId}-effort-label`">{{ tr('推理强度（reasoning_effort）') }}</span>
            <input :id="`${reasoningControlId}-effort`" v-model.trim="form.reasoning_effort" name="model-reasoning-effort" :aria-labelledby="`${reasoningControlId}-effort-label`" :aria-describedby="`${reasoningControlId}-effort-help`"
              :list="`${reasoningControlId}-effort-values`" :placeholder="tr('按模型默认，不发送参数')" maxlength="64" autocomplete="off" />
            <datalist :id="`${reasoningControlId}-effort-values`">
              <option v-for="level in ['none', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max']" :key="level" :value="level" />
            </datalist>
            <small :id="`${reasoningControlId}-effort-help`">{{ tr('可选常用档位，也可输入上游支持的其他值。不同模型的支持范围不同。') }}</small>
          </label>
        </div>

        <details v-if="selectedCategory.id === 'llm'" class="reasoning-reference">
          <summary>{{ tr('常用模型参数参考') }}</summary>
          <p>{{ tr('按模型版本和调用接口填写；以下仅为参考，不会自动修改参数。') }}</p>
          <dl>
            <dt>DeepSeek · Flash / V4</dt>
            <dd>{{ tr('强度 low / high / max，默认 high；Responses 中 none 关闭思考。Chat 接口也可用 thinking 的 enabled / disabled 开关。') }} <a href="https://api-docs.deepseek.com/guides/thinking_mode/" target="_blank" rel="noopener noreferrer">{{ tr('DeepSeek 官方文档') }}</a></dd>
            <dt>{{ tr('豆包 · Seed 2.1 Pro / Lite（260915）') }}</dt>
            <dd>{{ tr('强度 minimal / low / medium / high，默认 high；thinking 支持 enabled / disabled。其他版本的档位可能不同。') }} <a href="https://docs.volcengine.com/docs/ark/model-parameter-support" target="_blank" rel="noopener noreferrer">{{ tr('豆包官方文档') }}</a></dd>
            <dt>GLM · 5.3</dt>
            <dd>{{ tr('强度 low / high / max；不支持关闭思考，需要较快响应时可用 low。不要将这组取值直接套用到旧版 GLM。') }} <a href="https://docs.bigmodel.cn/cn/guide/capabilities/thinking" target="_blank" rel="noopener noreferrer">{{ tr('GLM 官方文档') }}</a></dd>
            <dt>{{ tr('小米 MiMo') }}</dt>
            <dd>{{ tr('Chat 接口使用 thinking 的 enabled / disabled；Responses 用 none 关闭，其余强度值目前都表示开启，并不区分推理强弱。') }} <a href="https://mimo.mi.com/docs/en-US/api/chat/responses" target="_blank" rel="noopener noreferrer">{{ tr('MiMo 官方文档') }}</a></dd>
          </dl>
          <small>{{ tr('中转通道可能有不同支持范围；不确定时留空，使用模型默认值。核对日期：2026-11-17。') }}</small>
        </details>

        <label v-if="selectedCategoryId === 'llm' && !editingSyncedPricing" class="model-toggle">
          <input v-model="form.supports_tool_calls" type="checkbox" role="switch" :aria-label="tr('多轮工具调用')" />
          <span>{{ tr('支持多轮工具调用（创作助手必需）') }}</span>
        </label>
        <section v-if="selectedCategoryId === 'enhancement'" class="pricing-editor">
          <span class="pricing-title">{{ tr('增强费用（元 / 输出分钟）') }}</span>
          <div class="enhancement-resolution-options">
            <label v-for="item in enhancementResolutions" :key="item.value"><input type="checkbox" :checked="(Array.isArray(processingOptions.output_resolutions) ? processingOptions.output_resolutions : ['1080p']).includes(item.value)" @change="toggleEnhancementResolution(item.value, item.short_side, ($event.target as HTMLInputElement).checked)" />{{ item.value.toUpperCase() }}</label>
          </div>
          <div class="pricing-grid">
            <label v-for="tier in enhancementPricing" :key="`${tier.short_side_max}:${tier.fps_max}`">
              <span>{{ tier.short_side_max }}p · {{ tr('最高帧率') }} {{ tier.fps_max }} fps</span>
              <input v-model.number="tier.price" type="number" min="0" step="0.01" />
            </label>
          </div>
        </section>
        <section v-if="selectedCategoryId === 'voice_design' || Boolean(ERASURE_PRICING_TYPES[selectedCategoryId])" class="pricing-editor">
          <span class="pricing-title">{{ ERASURE_PRICING_TYPES[selectedCategoryId] ? tr('按秒计费（元 / 秒）') : tr('音色设计费用（元 / 输出秒）') }}</span>
          <div class="pricing-grid">
            <label><span>{{ tr('每秒单价') }}</span><input v-model.number="voiceDesignPrice" :name="ERASURE_PRICING_TYPES[selectedCategoryId] ? 'erasure-price' : 'voice-design-price'" type="number" required min="0" step="any" /></label>
          </div>
        </section>
        <section v-if="selectedCategoryId === 'asr'" class="pricing-editor"><span class="pricing-title">{{ tr('语音识别费用（元 / 分钟）') }}</span><div class="pricing-grid"><label><span>{{ tr('每分钟单价') }}</span><input v-model.number="asrPrice" aria-label="ASR price per minute" type="number" min="0" step="0.001" /></label></div></section>
        <section v-else-if="selectedCategoryId === 'llm'" class="pricing-editor">
          <span class="pricing-title">{{ tr('费用设置（元 / 百万 token）') }}</span>
          <AppButton v-if="selectedTextPricingPreset" variant="secondary" size="sm" type="button" @click="applyTextPricingPreset">{{ tr('填入官方基准价') }}</AppButton>
          <div class="pricing-grid">
            <label><span>{{ tr('输入单价') }}</span><input v-model.number="textPricing.input_price_per_1m" type="number" min="0" step="any" required /></label>
            <label><span>{{ tr('缓存命中输入单价（可选）') }}</span><input v-model.number="textPricing.cache_input_price_per_1m" type="number" min="0" step="any" aria-describedby="cache-price-hint" /></label>
            <label><span>{{ tr('输出单价') }}</span><input v-model.number="textPricing.output_price_per_1m" type="number" min="0" step="any" required /></label>
          </div>
          <small id="cache-price-hint">{{ tr('留空按普通输入价计费，填 0 表示缓存命中免费；按接口实际返回的命中 token 计算。') }}</small>
          <small v-if="selectedTextPricingPreset">{{ tr('基准价由后台提供，DeepSeek 固定使用高峰价；填入基准价不改变收费倍率。') }}</small>
        </section>
        <section v-else-if="selectedCategoryId === 'image' && pricingTierOptions.length" class="pricing-editor">
          <span class="pricing-title">{{ tr('输出图费用（元 / 张）') }}</span>
          <AppButton v-if="editingSyncedPricing" type="button" variant="secondary" size="sm" @click="importPlatformImageTariff">{{ tr('填入该渠道的平台价') }}</AppButton>
          <div class="pricing-grid">
            <label v-for="tier in pricingTierOptions" :key="tier">
              <span>{{ editedBillingUnit === 'pixel_tier' ? tr(pixelTierLabels[tier] ?? tier) : tr('清晰度') + ' ' + tier }}</span>
              <input v-model.number="tierPrices[tier]" type="number" min="0" step="0.01" required />
            </label>
          </div>
          <div class="pricing-sub">
            <span class="pricing-title">{{ tr('输入图费用（图生图）') }}</span>
            <div class="pricing-grid">
              <label><span>{{ tr('免费张数') }}</span><input v-model.number="inputImagePricing.first_free" type="number" min="0" step="1" /></label>
              <label><span>{{ tr('超出单价（元 / 张）') }}</span><input v-model.number="inputImagePricing.price_per_image" type="number" min="0" step="0.01" /></label>
            </div>
          </div>
        </section>
        <section v-else-if="selectedCategoryId === 'video' && pricingTierOptions.length" class="pricing-editor">
          <span class="pricing-title">{{ videoBillingUnit === 'per_video' ? tr('生成视频（元 / 条）') : isSecondBillingVideo ? tr('生成视频（元 / 秒）') : tr('无视频参考（元 / 百万 token）') }}</span>
          <div class="pricing-grid">
            <label v-for="tier in pricingTierOptions" :key="tier">
              <span>{{ tr('分辨率') }} {{ tier }}</span>
              <input v-model.number="tierPrices[tier]" type="number" min="0" step="0.01" />
            </label>
          </div>
          <div v-if="referenceVideoTiers.length" class="pricing-sub">
            <span class="pricing-title">{{ isSecondBillingVideo ? tr('输入参考视频（元 / 秒，按输入时长）') : tr('有视频参考（元 / 百万 token）') }}</span>
            <div class="pricing-grid">
              <label v-for="tier in referenceVideoTiers" :key="tier">
                <span>{{ tr('分辨率') }} {{ tier }}</span>
                <input v-model.number="videoRefPrices[tier]" type="number" min="0" step="0.01" />
              </label>
            </div>
          </div>
          <div v-if="showReferenceImagePricing" class="pricing-sub">
            <span class="pricing-title">{{ tr('输入参考图片') }}</span>
            <div class="pricing-grid">
              <label><span>{{ tr('免费张数') }}</span><input v-model.number="inputImagePricing.first_free" type="number" min="0" step="1" /></label>
              <label><span>{{ tr('超出单价（元 / 张）') }}</span><input v-model.number="inputImagePricing.price_per_image" type="number" min="0" step="0.01" /></label>
            </div>
            <small>{{ tr('输入音频免费，不计入费用。') }}</small>
          </div>
        </section>

        <section class="pricing-editor">
          <span class="pricing-title">{{ tr('收费倍率（1=原价，0.9=9折，大于 1=加价倍数）') }}</span>
          <div class="pricing-grid">
            <label><span>{{ tr('收费倍率') }}</span><input v-model="discountPricing.discount" name="billing-multiplier" type="text" inputmode="decimal" required /></label>
            <label><span>{{ tr('折扣描述（可选）') }}</span><input v-model="discountPricing.description" type="text" :placeholder="tr('例如：限时9折')" /></label>
          </div>
        </section>

        <footer><span class="model-modal-hint">{{ tr('关闭（Esc）') }}</span><AppButton variant="secondary" size="sm" type="button" @click="showCreate = false">{{ tr('取消') }}</AppButton><AppButton variant="primary" size="sm" type="submit" :loading="creating">{{ creating ? tr('保存中…') : (isEditing ? tr('保存修改') : tr('创建配置')) }}</AppButton></footer>
      </form>
    </div>
  </main>
</template>

<style scoped>
.reasoning-controls { margin-block: 14px; }
.reasoning-reference { margin-block: 14px; color: var(--app-text-secondary); font-size: 12px; line-height: 1.7; }
.reasoning-reference summary { cursor: pointer; color: var(--app-text); padding-block: 6px; }
.reasoning-reference summary:hover, .reasoning-reference a:hover { color: var(--app-accent); }
.reasoning-reference summary:focus-visible, .reasoning-reference a:focus-visible { outline: 2px solid var(--app-accent); outline-offset: 3px; }
.reasoning-reference dt { color: var(--app-text); font-weight: 600; margin-block-start: 12px; }
.reasoning-reference dd { margin: 4px 0 0; overflow-wrap: anywhere; }
.reasoning-reference a { color: var(--app-text); text-decoration: underline; text-underline-offset: 3px; }
.reasoning-reference p { margin-block: 8px; }
.reasoning-controls input:focus-visible { outline: 2px solid var(--app-accent); outline-offset: 2px; }
.model-settings-page { min-height: 100%; padding: 36px 22px 80px; color: #303442; background: #fff; }
.model-settings-header { display: flex; width: 100%; align-items: flex-start; justify-content: space-between; gap: 24px; margin: 0 0 28px; padding-bottom: 28px; border-bottom: 1px solid #eceef3; }
.model-settings-header > div, .model-config-section > header > div { display: grid; gap: 5px; }
.model-settings-header > .model-header-actions { display:flex; align-items:center; flex-wrap:wrap; gap:10px; }
.platform-connection { display:grid; gap:10px; padding:18px 22px 22px; color:var(--app-text); }
.platform-connection input { width:100%; min-width:0; border:1px solid var(--app-border); border-radius:8px; background:var(--app-surface-muted); color:inherit; padding:10px 12px; }
.platform-connection input:focus-visible { outline:2px solid var(--app-accent); outline-offset:2px; }
.platform-connection footer { display:flex; flex-wrap:wrap; justify-content:flex-end; gap:8px; margin-top:10px; }
.platform-connection-help { margin:0; color:var(--app-text-muted); line-height:1.6; }
.platform-connection-help a { color:var(--app-accent); text-decoration:underline; text-underline-offset:3px; }
.platform-connection-help a:focus-visible { outline:2px solid var(--app-accent); outline-offset:3px; }
.platform-connection-error { color:var(--app-danger); margin:0; }
.model-settings-header span, .model-config-section > header > div > span { color: #686af0; font-size: 9px; font-weight: 750; letter-spacing: .16em; }
.model-settings-header h1 { margin: 0; color: #252937; font-size: clamp(28px, 3vw, 38px); letter-spacing: -.035em; }
.model-settings-header p, .model-config-section > header p { margin: 0; color: #848a9a; font-size: 12px; line-height: 1.6; }
.settings-primary-button, .model-config-section > header > button, .model-empty-state button { display: inline-flex; min-height: 40px; align-items: center; justify-content: center; gap: 7px; padding: 0 14px; border: 1px solid #5b5cf6; border-radius: 10px; color: #fff; background: #5b5cf6; box-shadow: 0 8px 20px rgb(91 92 246 / 18%); cursor: pointer; font-size: 12px; font-weight: 600; }
.settings-primary-button:hover, .model-config-section > header > button:hover, .model-empty-state button:hover { background: #4d4ee8; }
.model-source-banner { display: flex; align-items: center; justify-content: space-between; gap: 14px; margin-bottom: 16px; padding: 14px 16px; border: 1px solid var(--app-border); border-radius: 12px; background: var(--app-surface-muted); }
.model-source-copy strong { font-size: 13px; color: var(--app-text); }
.model-source-copy p { margin: 4px 0 0; font-size: 12px; color: var(--app-text-muted); }
.scope-badge { padding: 2px 8px; border-radius: 999px; font-size: 11px; font-weight: 600; }
.scope-badge.is-official { color: var(--app-accent); background: var(--app-accent-soft); }
.scope-badge.is-team { color: #059669; background: rgb(16 185 129 / 12%); }
.official-badge { display: inline-flex; align-items: center; gap: 6px; padding: 6px 10px; border-radius: 999px; color: var(--app-accent); background: var(--app-accent-soft); font-size: 12px; font-weight: 600; white-space: nowrap; }
.model-category-grid { display: grid; width: 100%; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 12px; margin: 0; }
.model-category-card { position: relative; display: grid; min-height: 158px; grid-template-columns: 46px minmax(0, 1fr); align-content: start; gap: 13px; padding: 18px; overflow: hidden; border: 1px solid #e6e8ef; border-radius: 15px; color: #303442; background: #fff; cursor: pointer; text-align: left; box-shadow: 0 10px 30px rgb(37 41 57 / 4%); transition: border-color .16s ease, transform .16s ease, box-shadow .16s ease; }
.model-category-card:hover { border-color: #d6d9e5; box-shadow: 0 14px 34px rgb(37 41 57 / 7%); transform: translateY(-1px); }
.model-category-card.is-active { border-color: #bfc1ff; box-shadow: 0 14px 34px rgb(91 92 246 / 10%); }
.category-copy { display: grid; gap: 4px; }
.category-copy small { color: #989dac; font-size: 8px; font-weight: 750; letter-spacing: .14em; }
.category-copy strong { font-size: 14px; }
.category-copy p { margin: 1px 0 0; color: #7d8393; font-size: 10px; line-height: 1.55; }
.category-status { display: inline-flex; grid-column: 1 / -1; align-items: center; gap: 6px; align-self: end; color: #8c91a0; font-size: 9px; }
.category-status i { width: 7px; height: 7px; border-radius: 50%; background: #d3d6de; }
.category-status i.is-ready { background: #43a77d; box-shadow: 0 0 0 3px #eaf6f1; }
.model-config-section { width: 100%; margin: 38px 0 0; }
.model-config-section > header { display: flex; align-items: flex-end; justify-content: space-between; gap: 24px; margin-bottom: 14px; }
.model-config-section > header h2 { margin: 0; font-size: 18px; }
.model-config-section > header > button { min-height: 36px; border-color: #e0e3eb; color: #575d6e; background: #fff; box-shadow: none; }
.model-config-section > header > button:hover { border-color: #cfd2dd; color: #343948; background: #f8f9fb; }
.model-config-list { display: grid; gap: 9px; }
.model-config-card { display: grid; min-height: 96px; grid-template-columns: 44px minmax(0, 1fr) auto; align-items: center; gap: 14px; padding: 15px 16px; border: 1px solid #e5e7ee; border-radius: 13px; background: #fff; transition: border-color .15s ease, box-shadow .15s ease; }
.model-config-card.is-active { border-color: #d5d6fb; box-shadow: 0 10px 26px rgb(91 92 246 / 6%); }
.config-main { display: grid; min-width: 0; gap: 5px; }
.config-title { display: flex; align-items: center; gap: 8px; }
.config-title h3 { margin: 0; font-size: 13px; }
.config-title span { padding: 3px 6px; border-radius: 999px; color: #858a99; background: #f0f1f4; font-size: 8px; }
.config-title span.is-active { color: #258662; background: #e8f6f0; }
.config-main > p { margin: 0; color: #777cf0; font-size: 9px; }
.config-metadata { display: flex; min-width: 0; flex-wrap: wrap; gap: 8px 14px; color: #8a8f9f; font-size: 9px; }
.config-metadata span { display: inline-flex; min-width: 0; align-items: center; gap: 5px; }
.config-metadata span:first-child { max-width: 280px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.config-actions { display: flex; align-items: center; gap: 7px; }
.config-icon-actions { display: inline-flex; align-items: center; gap: 5px; }
.config-actions button { display: inline-flex; min-height: 34px; align-items: center; justify-content: center; gap: 5px; padding: 0 9px; border: 1px solid #e0e3ea; border-radius: 8px; color: #666c7c; background: #fff; cursor: pointer; font-size: 10px; }
.config-actions button:hover { border-color: #cfd3df; background: #f8f9fb; }
.config-actions .icon-only-action { width: 34px; padding: 0; }
.config-actions .delete-config { width: 34px; padding: 0; color: #9a7b7b; }
.config-actions .delete-config:hover { color: #cf6259; background: #fff5f4; }
.active-check { display: inline-flex; align-items: center; gap: 5px; color: #328966; font-size: 10px; }
.model-state, .model-empty-state { display: grid; min-height: 260px; place-items: center; align-content: center; gap: 8px; border: 1px dashed #e1e4eb; border-radius: 14px; color: #9095a4; font-size: 11px; text-align: center; }
.model-empty-state > span { display: grid; width: 50px; height: 50px; margin-bottom: 4px; place-items: center; border-radius: 14px; color: #6b6def; background: #eff0ff; }
.model-empty-state h3 { margin: 0; color: #434858; font-size: 14px; }
.model-empty-state p { max-width: 360px; margin: 0 0 8px; color: #8d92a1; font-size: 10px; line-height: 1.6; }
.model-empty-state button { min-height: 36px; }
.model-modal-backdrop { position: fixed; inset: 0; z-index: 1000; display: grid; place-items: center; padding: 16px; background: rgb(8 9 12 / 64%); backdrop-filter: blur(8px); }
.model-modal { display: grid; width: min(900px, 100%); max-height: calc(100dvh - 32px); gap: 24px; overflow: auto; padding: 28px; border: 1px solid var(--app-border); border-radius: 17px; color: var(--app-text); background: var(--app-surface); box-shadow: 0 24px 70px rgb(0 0 0 / 28%); }
.model-modal > header, .model-modal > footer { display: flex; align-items: center; justify-content: space-between; gap: 10px; }
.model-modal > header > div { display: flex; align-items: center; gap: 11px; }
.model-modal header small { color: var(--app-accent); font-size: 8px; font-weight: 750; letter-spacing: .14em; }
.model-modal h2 { margin: 3px 0 0; font-size: 17px; }
.model-modal header > button { display: grid; width: 34px; height: 34px; place-items: center; border: 0; border-radius: 8px; cursor: pointer; }
.model-form-grid { display: grid; grid-template-columns: minmax(0, 1fr) 180px; gap: 16px; }
.model-form-grid label { display: grid; gap: 7px; color: var(--app-text-secondary); font-size: 10px; }
.model-form-grid label.is-full { grid-column: 1 / -1; }
.model-form-grid label > span:first-child { font-weight: 600; }
.model-form-grid label > small { color: var(--app-text-muted); font-size: 9px; }
.model-form-grid input { width: 100%; min-height: 39px; padding: 0 11px; border: 1px solid var(--app-border); border-radius: 9px; outline: 0; color: var(--app-text); background: var(--app-surface-muted); caret-color: var(--app-text); font-size: 11px; transition: border-color .15s ease, background-color .15s ease, box-shadow .15s ease; }
.model-form-grid :deep(.app-select) { width: 100%; }
.model-form-grid :deep(.app-select__trigger) { min-height: 39px; padding: 0 11px; background: var(--app-surface-muted); font-size: 11px; }
.model-form-grid :deep(.app-select__trigger:hover) { background: var(--app-surface-hover); }
.model-form-grid :deep(.app-select.is-open .app-select__trigger) { background: var(--app-surface-hover); }
.model-readonly-value { display: flex; width: 100%; min-height: 39px; align-items: center; padding: 0 11px; border-radius: 9px; color: var(--app-text); background: var(--app-surface-muted); box-shadow: inset 0 0 0 1px var(--app-border); font-size: 11px; }
.model-form-grid input::placeholder { color: var(--app-text-muted); opacity: 1; }
.model-form-grid input:hover { border-color: var(--app-border-strong); }
.model-form-grid input:focus { border-color: var(--app-accent); color: var(--app-text); background: var(--app-surface-hover); box-shadow: 0 0 0 3px color-mix(in srgb,var(--app-accent) 10%,transparent); }
.model-form-grid input:-webkit-autofill,
.model-form-grid input:-webkit-autofill:hover,
.model-form-grid input:-webkit-autofill:focus { border-color: var(--app-border-strong); -webkit-text-fill-color: var(--app-text); caret-color: var(--app-text); box-shadow: 0 0 0 1000px var(--app-surface-muted) inset; }
.input-with-icon { position: relative; display: flex; align-items: center; }
.input-with-icon > svg { position: absolute; left: 11px; z-index: 1; color: var(--app-text-muted); }
.input-with-icon > input { padding-left: 34px; }
.secret-input > input { padding-right: 42px; }
.secret-input > button { position: absolute; right: 5px; display: grid; width: 32px; height: 30px; place-items: center; border: 0; border-radius: 7px; color: var(--app-text-muted); background: transparent; cursor: pointer; }
.secret-input > button:hover { color: var(--app-accent); background: var(--app-accent-soft); }
.model-modal > footer { justify-content: flex-end; padding-top: 3px; }
.model-modal-hint { margin-right: auto; color: var(--app-text-muted); font-size: 10px; }
.model-modal > footer .app-button { min-height: 38px; padding: 0 14px; border-radius: 9px; cursor: pointer; font-size: 11px; }
.model-modal > footer button:disabled { cursor: not-allowed; opacity: .55; }
.pricing-editor { display: grid; gap: 10px; margin-top: 2px; padding: 14px; border: 1px solid var(--app-border); border-radius: 12px; background: var(--app-surface-muted); }
.pricing-sub { display: grid; gap: 8px; margin-top: 4px; padding-top: 10px; border-top: 1px dashed var(--app-border); }
.pricing-title { color: var(--app-text-secondary); font-size: 10px; font-weight: 600; }
.pricing-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; }
.pricing-grid label { display: grid; gap: 6px; color: var(--app-text-muted); font-size: 10px; }
.pricing-grid input { width: 100%; min-height: 36px; padding: 0 10px; border: 1px solid var(--app-border); border-radius: 8px; outline: 0; color: var(--app-text); background: var(--app-surface); font-size: 11px; }
.pricing-grid input:focus { border-color: var(--app-accent); box-shadow: 0 0 0 3px color-mix(in srgb,var(--app-accent) 10%,transparent); }
@media (max-width: 860px) {
  .model-source-banner { display: flex; align-items: center; justify-content: space-between; gap: 14px; margin-bottom: 16px; padding: 14px 16px; border: 1px solid var(--app-border); border-radius: 12px; background: var(--app-surface-muted); }
.model-source-copy strong { font-size: 13px; color: var(--app-text); }
.model-source-copy p { margin: 4px 0 0; font-size: 12px; color: var(--app-text-muted); }
.scope-badge { padding: 2px 8px; border-radius: 999px; font-size: 11px; font-weight: 600; }
.scope-badge.is-official { color: var(--app-accent); background: var(--app-accent-soft); }
.scope-badge.is-team { color: #059669; background: rgb(16 185 129 / 12%); }
.official-badge { display: inline-flex; align-items: center; gap: 6px; padding: 6px 10px; border-radius: 999px; color: var(--app-accent); background: var(--app-accent-soft); font-size: 12px; font-weight: 600; white-space: nowrap; }
.model-category-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .model-category-card { min-height: 130px; }
}
@media (max-width: 620px) {
  .model-modal-backdrop { padding: 12px; }
  .model-modal { padding: 18px; max-height: calc(100dvh - 24px); gap: 18px; }
  .model-settings-page { padding: 30px 16px 60px; }
  .model-category-grid { grid-template-columns: 1fr; }
  .model-settings-header, .model-config-section > header { align-items: stretch; flex-direction: column; }
  .settings-primary-button { width: 100%; }
  .model-config-card { grid-template-columns: 42px minmax(0, 1fr); }
  .config-actions { grid-column: 1 / -1; justify-content: flex-end; padding-top: 10px; border-top: 1px solid #eff0f4; }
  .model-form-grid { grid-template-columns: 1fr; }
  .model-form-grid label, .model-form-grid label.is-full { grid-column: 1; }
}
.enhancement-resolution-options{display:flex;gap:16px;flex-wrap:wrap;margin:12px 0}.enhancement-resolution-options label{display:flex;gap:6px;align-items:center}.enhancement-resolution-options input{width:auto;min-height:auto}

.model-form-grid.reasoning-controls { grid-template-columns: repeat(2, minmax(0, 1fr)); }
.model-form-grid.reasoning-controls > label { grid-column: auto; }
@media (max-width: 600px) { .model-form-grid.reasoning-controls { grid-template-columns: minmax(0, 1fr); } }
</style>
