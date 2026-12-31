<script setup lang="ts">
import { tr } from '@/i18n'

import { computed, nextTick, onMounted, onUnmounted, ref, useId, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElDialog } from 'element-plus'
import '@/features/resource-library/dialog.css'
import {
  Bot,
  Captions,
  Eraser,
  Eye,
  EyeOff,
  Image,
  KeyRound,
  Languages,
  Layers,
  Mic,
  Pencil,
  Percent,
  Plus,
  Power,
  RefreshCw,
  Search,
  Server,
  Settings2,
  Star,
  Trash2,
  Video,
  Volume2,
  X,
  Zap,
} from 'lucide-vue-next'
import AppButton from '@/components/AppButton.vue'
import AppMultiSelect from '@/components/AppMultiSelect.vue'
import AppIconTile from '@/components/AppIconTile.vue'
import AppSelect from '@/components/AppSelect.vue'
import AppSwitch from '@/components/AppSwitch.vue'
import StudioPlatformAccount from '@/components/StudioPlatformAccount.vue'
import { api } from '@/api'
import { formatGroupRateBadge, formatGroupShortName, formatModelPricingSummary, formatPopularityBadge } from '@/shared/groupedModelOptions'
import { defaultPricing } from '@/shared/modelPricing'
import { platformAuthNavigation } from '@/shared/platformAuthRedirect'
import { useAuthStore } from '@/features/auth/authStore'
import { siteSettings } from '@/features/system/siteSettingsStore'
import { appConfirm, appConfirmState } from '@/shared/confirmDialog'
import { notice } from '@/shared/notice'
import type { AiModelConfig, ConfigEnumItem, EnumItem, GenerationCapabilities, ImageApiProtocol, ImageModelType, ModelPricing, VideoGenerationModelType } from '@/types'

type ModelCategoryId = 'llm' | 'image' | 'video' | 'enhancement' | 'asr' | 'voice_design' | 'watermark_removal' | 'subtitle_removal' | 'audio_enhancement' | 'drama_dubbing'
const ERASURE_PRICING_TYPES: Partial<Record<ModelCategoryId, 'remove_watermark' | 'remove_subtitles'>> = {
  watermark_removal: 'remove_watermark',
  subtitle_removal: 'remove_subtitles',
}
const SEED_AUDIO_PRICING_TYPES: Partial<Record<ModelCategoryId, 'audio_enhancement' | 'drama_dubbing'>> = {
  audio_enhancement: 'audio_enhancement',
  drama_dubbing: 'drama_dubbing',
}

interface ModelCategory {
  id: ModelCategoryId
  label: string
  eyebrow: string
  description: string
  taskTypes: number[]
  icon: typeof Bot
}

interface GroupSummary {
  key: string
  groupId: number
  multiplier: number
  name: string
  shortName: string
  rateBadge: string
  description: string
  totalCount: number
  activeCount: number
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
  id: 'voice_design', get label() { return tr('音色设计') }, eyebrow: 'VOICE',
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
categories.push({
  id: 'audio_enhancement', get label() { return tr('音频质感增强') }, eyebrow: 'SEED AUDIO',
  get description() { return tr('调用 SeedAudio-1.5 修复瑕疵音轨、重配对白读错字并补充材质与环境音效，按分钟计费。') },
  taskTypes: [15], icon: Volume2,
})
categories.push({
  id: 'drama_dubbing', get label() { return tr('短剧出海翻译') }, eyebrow: 'OVERSEAS DUBBING',
  get description() { return tr('调用 SeedAudio-1.5 进行 30 语种短剧翻译、声纹克隆配音与双语字幕导出，按分钟计费。') },
  taskTypes: [16], icon: Languages,
})
const seedAudioProtocolOptions = [
  { value: 'volcengine_ark', get label() { return tr('火山方舟 (Volcengine Ark)') } },
  { value: 'novelvids', label: 'Cat API' },
] as const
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
  happywan: { baseUrl: 'https://shortdramas.xiazq.com/v1', model: 'happywan', protocol: 'novelvids' },
}

const configs = ref<AiModelConfig[]>([])
const taskTypes = ref<EnumItem[]>([])
const imageModelTypes = ref<ConfigEnumItem[]>([])
const videoModelTypes = ref<ConfigEnumItem[]>([])
const loading = ref(true)
const togglingId = ref<number | null>(null)
const togglingGroupKey = ref<string | null>(null)
const batchToggling = ref(false)
const showBatchDiscount = ref(false)
const batchDiscountScope = ref<'group' | 'category' | 'all'>('category')
const batchDiscountValue = ref('1')
const batchDiscountSaving = ref(false)
const batchDiscountError = ref('')
const BATCH_DISCOUNT_PRESETS = ['0.5', '0.8', '1', '1.2', '1.5', '2'] as const
const settingDefaultId = ref<number | null>(null)
const selectedGroupKey = ref<string>('all')
const searchQuery = ref('')
const statusFilter = ref<'all' | 'active' | 'inactive'>('all')

const auth = useAuthStore()
const route = useRoute()
const router = useRouter()
const platform = computed(() => auth.deploymentRole === 'platform')
const canConnectPlatform = computed(() => !platform.value && auth.isSuperAdmin)
const platformConnected = ref(false)
const platformKeyManagementUrl = ref('')
const platformKeyRevision = ref(0)
const platformBusy = ref(false)
const showPlatformKey = ref(false)
const revealPlatformKey = ref(false)
const showPlatformAccount = ref(false)
const platformKey = ref('')
const platformError = ref('')
const authorizingPlatform = ref(false)
const PLATFORM_AUTH_POLL_INTERVAL_MS = 2000
const PLATFORM_AUTH_MAX_POLLS = 150
let consumingAuthReturn = false
let platformAuthPollRunId = 0
let platformAuthPollTimer: ReturnType<typeof setTimeout> | null = null
let initialLoad: Promise<void> | undefined

function stopPlatformAuthPolling() {
  platformAuthPollRunId += 1
  if (platformAuthPollTimer !== null) {
    clearTimeout(platformAuthPollTimer)
    platformAuthPollTimer = null
  }
}

function waitPlatformAuthPollTick(ms: number, runId: number): Promise<boolean> {
  return new Promise(resolve => {
    platformAuthPollTimer = setTimeout(() => {
      platformAuthPollTimer = null
      resolve(runId === platformAuthPollRunId)
    }, ms)
  })
}

function buildPlatformAuthDeviceLabel(): string {
  if (typeof window === 'undefined') return '猫影工作台'
  const host = (window.location.host || '').trim()
  return host ? `猫影工作台 (${host})`.slice(0, 80) : '猫影工作台'
}

function ensureCatStudioEntryClient(rawUrl: string): string {
  const trimmed = (rawUrl || '').trim()
  if (!trimmed || !trimmed.includes('/cat/studio-entry')) return trimmed
  try {
    const base = typeof window !== 'undefined' ? window.location.origin : 'http://localhost'
    const parsed = new URL(trimmed, base)
    if (parsed.pathname.includes('/cat/studio-entry') && !parsed.searchParams.get('client')) {
      parsed.searchParams.set('client', 'maoying')
      return /^https?:\/\//i.test(trimmed) ? parsed.toString() : `${parsed.pathname}${parsed.search}${parsed.hash}`
    }
  } catch {
    // keep original URL when unparseable
  }
  return trimmed
}

function buildCurrentSettingsReturnUrl(): string {
  if (typeof window === 'undefined') return ''
  try {
    const current = new URL(window.location.href)
    current.searchParams.delete('cat_auth_session')
    current.searchParams.delete('cat_auth_cancelled')
    if (current.hash.startsWith('#/')) {
      const rawHash = current.hash.slice(1)
      const qIdx = rawHash.indexOf('?')
      const hashPath = qIdx >= 0 ? rawHash.slice(0, qIdx) : rawHash
      const hashParams = new URLSearchParams(qIdx >= 0 ? rawHash.slice(qIdx + 1) : '')
      hashParams.delete('cat_auth_session')
      hashParams.delete('cat_auth_cancelled')
      const qs = hashParams.toString()
      current.hash = '#' + hashPath + (qs ? '?' + qs : '')
    } else if (!current.hash && route.path) {
      current.hash = '#' + route.path
    }
    return current.toString()
  } catch {
    return ''
  }
}

async function stripPlatformAuthQueryParams() {
  const nextQuery = { ...route.query }
  let changed = false
  if ('cat_auth_session' in nextQuery) {
    delete nextQuery.cat_auth_session
    changed = true
  }
  if ('cat_auth_cancelled' in nextQuery) {
    delete nextQuery.cat_auth_cancelled
    changed = true
  }
  if (changed) {
    await router.replace({ query: nextQuery })
  }
}

async function pollPlatformAuthUntilSettled(sid: string) {
  stopPlatformAuthPolling()
  const runId = platformAuthPollRunId
  consumingAuthReturn = true
  authorizingPlatform.value = true
  platformBusy.value = true
  platformError.value = ''
  try {
    for (let attempt = 0; attempt < PLATFORM_AUTH_MAX_POLLS; attempt += 1) {
      if (runId !== platformAuthPollRunId) return
      const { data } = await api.pollStudioPlatformAuth(sid)
      if (runId !== platformAuthPollRunId) return
      if (data.status === 'connected') {
        platformConnected.value = true
        platformKeyRevision.value += 1
        platformKey.value = ''
        showPlatformKey.value = false
        await initialLoad
        configs.value = (await api.configs()).data.items
        notice.success(tr('已完成一键授权并同步 {p0} 个平台模型', { p0: data.synced ?? 0 }))
        return
      }
      if (data.status === 'cancelled') {
        platformError.value = ''
        return
      }
      if (data.status === 'expired') {
        platformError.value = tr('一键授权会话已过期，请重新点击授权或手动粘贴 API Key')
        notice.error(platformError.value)
        return
      }
      const shouldContinue = await waitPlatformAuthPollTick(PLATFORM_AUTH_POLL_INTERVAL_MS, runId)
      if (!shouldContinue) return
    }
    platformError.value = tr('一键授权会话已过期，请重新点击授权或手动粘贴 API Key')
    notice.error(platformError.value)
  } catch (error) {
    if (runId !== platformAuthPollRunId) return
    platformError.value = error instanceof Error ? error.message : tr('一键授权状态核验失败，请重试或手动粘贴 API Key')
    notice.error(platformError.value)
  } finally {
    if (runId === platformAuthPollRunId) {
      authorizingPlatform.value = false
      platformBusy.value = false
      consumingAuthReturn = false
    }
  }
}

async function consumePlatformAuthReturnQuery() {
  if (!canConnectPlatform.value || consumingAuthReturn) return
  const rawCancelled = String(route.query.cat_auth_cancelled || '').trim().toLowerCase()
  const cancelled = Boolean(rawCancelled && rawCancelled !== '0' && rawCancelled !== 'false')
  const sid = String(route.query.cat_auth_session || '').trim()
  if (cancelled && !sid) {
    stopPlatformAuthPolling()
    authorizingPlatform.value = false
    platformBusy.value = false
    platformError.value = ''
    await stripPlatformAuthQueryParams()
    return
  }
  if (!sid) return
  await stripPlatformAuthQueryParams()
  if (cancelled) {
    stopPlatformAuthPolling()
    authorizingPlatform.value = false
    platformBusy.value = false
    platformError.value = ''
    void api.pollStudioPlatformAuth(sid).catch(() => {})
    return
  }
  await pollPlatformAuthUntilSettled(sid)
}

async function startOneClickPlatformAuth() {
  if (!canConnectPlatform.value || platformBusy.value || authorizingPlatform.value) return
  platformError.value = ''
  authorizingPlatform.value = true
  try {
    const returnTo = buildCurrentSettingsReturnUrl()
    const deviceLabel = buildPlatformAuthDeviceLabel()
    const { data } = await api.startStudioPlatformAuth(returnTo || undefined, deviceLabel)
    platformAuthNavigation.redirectTo(ensureCatStudioEntryClient(data.authorize_url))
    if (!returnTo && data.session_id) {
      void pollPlatformAuthUntilSettled(data.session_id)
    }
  } catch (error) {
    authorizingPlatform.value = false
    platformError.value = error instanceof Error ? error.message : tr('暂时无法连接开放平台发起一键授权，请稍后重试或手动填写 API Key')
    if (!showPlatformKey.value) notice.error(platformError.value)
  }
}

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
      revealPlatformKey.value = false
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
  stopPlatformAuthPolling()
  authorizingPlatform.value = false
  showPlatformKey.value = false
  revealPlatformKey.value = false
  platformKey.value = ''
  platformError.value = ''
}

async function initializePlatform() {
  try {
    const [{ data }] = await Promise.all([api.studioPlatform(), initialLoad])
    platformConnected.value = data.connected
    platformKeyManagementUrl.value = ensureCatStudioEntryClient(data.key_management_url || '')
    if (platformConnected.value && !configs.value.some(item => item.scope === 'studio_platform')) {
      await synchronizePlatform(undefined, true)
    }
  } catch {
    platformError.value = tr('暂时无法读取平台连接状态')
  }
}

// 平台级配置仅超管可见；团队管理员只看到/管理本团队自定义配置
const isTeamAdmin = computed(() => auth.role === 'admin' && !auth.isSuperAdmin)
const platformActiveTaskGroups = ref<number[][]>([])
const platformSummaryTeamConfigEnabled = ref<boolean | null>(null)
const teamModelConfigEnabled = computed(() => {
  if (platformSummaryTeamConfigEnabled.value !== null) return platformSummaryTeamConfigEnabled.value
  return siteSettings.data?.team_model_config_enabled !== false
})
const canEditTeamModels = computed(() => !isTeamAdmin.value || teamModelConfigEnabled.value)
const platformTotalActiveCount = computed(() => platformActiveTaskGroups.value.length)
function platformActiveCount(category: ModelCategory) {
  return platformActiveTaskGroups.value.filter(types => types.some(value => category.taskTypes.includes(value))).length
}
function canManage(item: AiModelConfig) {
  if (item.scope === 'studio_platform') return false
  if (!isTeamAdmin.value) return true
  return teamModelConfigEnabled.value && item.scope === 'team'
}
function canToggle(item: AiModelConfig) {
  return canManage(item) || (canConnectPlatform.value && item.scope === 'studio_platform')
}
const showCreate = ref(false)
const creating = ref(false)
const editingConfigId = ref<number | null>(null)
const editingSyncedPricing = ref(false)
const editingProcessingOptions = ref<Record<string, unknown> | null>(null)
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

function itemGroupKey(item: AiModelConfig): string {
  const raw = (item.group_key || (item.group_id ? `grp-${item.group_id}` : '')).trim()
  return raw === 'default' && !(item.group_name || '').trim() ? '' : raw
}

const selectedCategory = computed(() => categories.find(item => item.id === selectedCategoryId.value) ?? categories[0])
const isEditing = computed(() => editingConfigId.value !== null)
const selectedConfigs = computed(() => configs.value.filter(item => configTaskTypes(item).some(value => selectedCategory.value.taskTypes.includes(value))))

function groupMultiplierRank(value?: number | null): number {
  return typeof value === 'number' && Number.isFinite(value) ? value : Number.POSITIVE_INFINITY
}

const categoryGroups = computed<GroupSummary[]>(() => {
  const map = new Map<string, GroupSummary>()
  for (const item of selectedConfigs.value) {
    const key = itemGroupKey(item)
    const rawName = (item.group_name || '').trim()
    if (!key && !rawName) continue
    const effectiveKey = key || rawName
    const multiplier = groupMultiplierRank(item.group_multiplier)
    const existing = map.get(effectiveKey)
    if (existing) {
      existing.totalCount += 1
      if (item.is_active) existing.activeCount += 1
      if (multiplier < existing.multiplier) existing.multiplier = multiplier
      if (!existing.description && item.group_description) existing.description = item.group_description
    } else {
      map.set(effectiveKey, {
        key: effectiveKey,
        groupId: item.group_id ?? 9999,
        multiplier,
        name: rawName || effectiveKey,
        shortName: formatGroupShortName(rawName) || rawName || effectiveKey,
        rateBadge: formatGroupRateBadge(rawName, item.group_multiplier),
        description: (item.group_description || '').trim(),
        totalCount: 1,
        activeCount: item.is_active ? 1 : 0,
      })
    }
  }
  return [...map.values()].sort((a, b) => a.multiplier - b.multiplier || a.groupId - b.groupId || a.name.localeCompare(b.name, 'zh-CN'))
})

const customCategoryConfigs = computed(() => selectedConfigs.value.filter(item => !itemGroupKey(item) && !(item.group_name || '').trim()))
const hasGroupSidebar = computed(() => categoryGroups.value.length >= 1)
const showMatrixToolbar = computed(() => hasGroupSidebar.value || selectedConfigs.value.length >= 6)

watch(selectedCategoryId, () => {
  if (selectedGroupKey.value === 'all') return
  if (selectedGroupKey.value === '__custom__' && customCategoryConfigs.value.length) return
  if (categoryGroups.value.some(grp => grp.key === selectedGroupKey.value)) return
  selectedGroupKey.value = 'all'
})

const activeGroupSummary = computed(() => (
  selectedGroupKey.value !== 'all' && selectedGroupKey.value !== '__custom__'
    ? categoryGroups.value.find(grp => grp.key === selectedGroupKey.value) ?? null
    : null
))

const filteredConfigs = computed(() => {
  const kw = searchQuery.value.trim().toLocaleLowerCase()
  const list = selectedConfigs.value.filter(item => {
    if (selectedGroupKey.value === '__custom__') {
      if (itemGroupKey(item) || (item.group_name || '').trim()) return false
    } else if (selectedGroupKey.value !== 'all') {
      const k = itemGroupKey(item) || (item.group_name || '').trim()
      if (k !== selectedGroupKey.value) return false
    }
    if (statusFilter.value === 'active' && !item.is_active) return false
    if (statusFilter.value === 'inactive' && item.is_active) return false
    if (!kw) return true
    const priceText = formatModelPricingSummary(item.pricing)
    const popLabel = formatPopularityBadge(item.popularity_tag)?.label
    const haystack = [item.name, item.model, item.group_name, item.group_description, priceText, popLabel]
      .filter(Boolean)
      .join(' ')
      .toLocaleLowerCase()
    return haystack.includes(kw)
  })
  if (!hasGroupSidebar.value) return list
  return [...list].sort((a, b) => (
    Number(Boolean(b.is_default)) - Number(Boolean(a.is_default))
    || Number(Boolean(b.is_active)) - Number(Boolean(a.is_active))
    || (a.sort_order ?? 999999) - (b.sort_order ?? 999999)
    || groupMultiplierRank(a.group_multiplier) - groupMultiplierRank(b.group_multiplier)
    || (a.group_id ?? 9999) - (b.group_id ?? 9999)
    || a.name.localeCompare(b.name, 'zh-CN')
  ))
})

function resetFilters() {
  selectedGroupKey.value = 'all'
  statusFilter.value = 'all'
  searchQuery.value = ''
}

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
const localRefVideoEnabled = ref(false)
const localRefImageEnabled = ref(false)
const resettingSyncedPrice = ref(false)
const discountPricing = ref({ discount: '1', description: '' })
const pixelTierLabels: Record<string, string> = {
  low: '不超过 261 万像素', high_capped: '超过 261 万至 463 万像素',
  single_low: '单图 · 不超过 261 万像素', single_high: '单图 · 超过 261 万像素',
  layer_low: '图层 · 不超过 261 万像素', layer_high: '图层 · 超过 261 万像素',
}
const IMAGE_STANDARD_TIERS = ['1K', '1.5K', '2K', '4K'] as const
const VIDEO_STANDARD_TIERS = ['480p', '720p', '768p', '1080p', '2k', '4k'] as const

const editingSyncedItem = computed(() =>
  editingSyncedPricing.value
    ? configs.value.find(item => item.id === editingConfigId.value)
    : undefined,
)

const pricingTierOptions = computed<string[]>(() => {
  if (selectedCategoryId.value === 'image') {
    if (editedBillingUnit.value === 'token') return []
    if (editedBillingUnit.value === 'pixel_tier') return Object.keys(tierPrices.value)
    if (editingSyncedPricing.value) {
      const priceKeys = Object.keys(tierPrices.value)
      if (priceKeys.length) return priceKeys
      const capClarities = (processingOptions.value?.image_capabilities as { clarities?: string[] } | undefined)?.clarities
      if (capClarities?.length) return capClarities
    }
    return generationCapabilities.value.image[form.value.image_model_type] || Object.keys(tierPrices.value)
  }
  if (selectedCategoryId.value === 'video' && editingSyncedPricing.value) {
    const tiers = Object.keys(tierPrices.value)
    if (tiers.length) return tiers
    const capRes = (processingOptions.value?.video_capabilities as { resolutions?: string[] } | undefined)?.resolutions
    if (capRes?.length) return capRes
  }
  if (selectedCategoryId.value === 'video') return selectedVideoProtocol.value?.resolutions
    || generationCapabilities.value.video[form.value.video_model_type] || Object.keys(tierPrices.value)
  return []
})
const selectedVideoPricingPreset = computed(() => (
  form.value.video_model_type
    ? generationCapabilities.value.video_pricing?.[form.value.video_model_type]
    : undefined
))
const videoBillingUnit = computed<'token' | 'second' | 'per_video'>(() => {
  const chosen = editedBillingUnit.value
  if (chosen === 'token' || chosen === 'second' || chosen === 'per_video') return chosen
  return (selectedVideoPricingPreset.value?.billing_unit as 'token' | 'second' | 'per_video' | undefined) ?? 'token'
})
const isSecondBillingVideo = computed(() => videoBillingUnit.value === 'second')

const referenceVideoTiers = computed(() => {
  if (videoBillingUnit.value === 'per_video') return []
  if (!editingSyncedPricing.value) return pricingTierOptions.value
  if (!localRefVideoEnabled.value) return []
  const existingKeys = Object.keys(videoRefPrices.value)
  return existingKeys.length ? existingKeys : pricingTierOptions.value
})
const showReferenceImagePricing = computed(() => {
  if (videoBillingUnit.value === 'per_video') return false
  if (!editingSyncedPricing.value) return isSecondBillingVideo.value || localRefImageEnabled.value
  return localRefImageEnabled.value
})

function setImageBillingMode(mode: 'token' | undefined) {
  editedBillingUnit.value = mode
  if (!mode && !Object.keys(tierPrices.value).length) {
    const defaults = generationCapabilities.value.image[form.value.image_model_type] || ['1K', '2K']
    tierPrices.value = Object.fromEntries(defaults.map(t => [t, 0]))
  }
}

function setVideoBillingMode(mode: 'second' | 'token' | 'per_video') {
  editedBillingUnit.value = mode
  if (!Object.keys(tierPrices.value).length) {
    const defaults = pricingTierOptions.value.length ? pricingTierOptions.value : ['720p', '1080p']
    tierPrices.value = Object.fromEntries(defaults.map(t => [t, 0]))
  }
}

function addPricingTier(tier: string) {
  if (tier in tierPrices.value) return
  tierPrices.value = { ...tierPrices.value, [tier]: 0 }
  if (localRefVideoEnabled.value && selectedCategoryId.value === 'video' && !(tier in videoRefPrices.value)) {
    videoRefPrices.value = { ...videoRefPrices.value, [tier]: 0 }
  }
}

function enableLocalRefVideoPricing() {
  localRefVideoEnabled.value = true
  if (!Object.keys(videoRefPrices.value).length) {
    videoRefPrices.value = Object.fromEntries(pricingTierOptions.value.map(t => [t, tierPrices.value[t] ?? 0]))
  }
}

function enableLocalRefImagePricing() {
  localRefImageEnabled.value = true
}

function applyVideoPricingPreset() {
  const pricing = selectedVideoPricingPreset.value
  editedBillingUnit.value = pricing?.billing_unit
  tierPrices.value = pricing?.prices ? { ...pricing.prices } : {}
  videoRefPrices.value = pricing?.video_reference_prices
    ? { ...pricing.video_reference_prices }
    : { ...tierPrices.value }
  localRefVideoEnabled.value = true
  inputImagePricing.value = pricing?.input_image
    ? { ...pricing.input_image }
    : { first_free: 0, price_per_image: 0 }
  localRefImageEnabled.value = Boolean(pricing?.input_image) || pricing?.billing_unit === 'second'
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

async function load(silent = false) {
  if (!silent) loading.value = true
  try {
    const summaryPromise = typeof api.platformModelSummary === 'function'
      ? Promise.resolve(api.platformModelSummary()).catch(() => null)
      : Promise.resolve(null)
    const [configResponse, enumResponse, capabilitiesResponse, summaryResponse] = await Promise.all([
      api.configs(),
      api.enums(),
      api.generationCapabilities(),
      summaryPromise,
    ])
    configs.value = configResponse.data.items
    taskTypes.value = enumResponse.data.ai_task_type || []
    imageModelTypes.value = enumResponse.data.image_model_type || []
    videoModelTypes.value = enumResponse.data.video_model_type || []
    generationCapabilities.value = capabilitiesResponse.data
    if (summaryResponse?.data) {
      platformActiveTaskGroups.value = Array.isArray(summaryResponse.data.official_active_task_groups)
        ? summaryResponse.data.official_active_task_groups
        : []
      platformSummaryTeamConfigEnabled.value = summaryResponse.data.team_model_config_enabled !== false
    }
  } catch (error) {
    notice.error((error as Error).message)
  } finally {
    if (!silent) loading.value = false
  }
}

function openCreate(categoryId: ModelCategoryId = selectedCategoryId.value) {
  editedBillingUnit.value = undefined
  editingSyncedPricing.value = false
  editingProcessingOptions.value = null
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
  asrPrice.value = SEED_AUDIO_PRICING_TYPES[category.id]
    ? (category.id === 'audio_enhancement' ? 6 : 4)
    : (asrPreset?.pricing?.price_per_minute ?? 0)
  if (SEED_AUDIO_PRICING_TYPES[category.id]) {
    form.value.api_protocol = 'volcengine_ark'
    form.value.base_url = 'https://ark.cn-beijing.volces.com/api/v3'
    form.value.model = 'doubao-seed-audio-1-5-261128'
  }
  if (category.id === 'asr' && asrPreset) Object.assign(form.value, { base_url: asrPreset.base_url, model: asrPreset.model, api_protocol: asrPreset.api_protocol })
  textPricing.value = { input_price_per_1m: 0, cache_input_price_per_1m: '', output_price_per_1m: 0 }
  tierPrices.value = category.id === 'image' || category.id === 'video' || category.id === 'asr'
    ? (defaultPricing(category.id, pricingTierOptions.value).prices ?? {})
    : {}
  inputImagePricing.value = { first_free: 1, price_per_image: 0 }
  videoRefPrices.value = {}
  localRefVideoEnabled.value = category.id === 'video'
  localRefImageEnabled.value = false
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
  textPricing.value = (item.pricing?.type === 'text' || (item.pricing?.type === 'image' && item.pricing?.billing_unit === 'token'))
    ? { input_price_per_1m: item.pricing.input_price_per_1m ?? 0, cache_input_price_per_1m: item.pricing.cache_input_price_per_1m ?? '', output_price_per_1m: item.pricing.output_price_per_1m ?? 0 }
    : { input_price_per_1m: 0, cache_input_price_per_1m: '', output_price_per_1m: 0 }
  asrPrice.value = item.pricing?.price_per_minute ?? 0
  voiceDesignPrice.value = item.pricing?.price_per_second ?? ''
  tierPrices.value = item.pricing?.prices ? { ...item.pricing.prices } : {}
  inputImagePricing.value = item.pricing?.input_image
    ? { first_free: item.pricing.input_image.first_free, price_per_image: item.pricing.input_image.price_per_image }
    : { first_free: 1, price_per_image: 0 }
  videoRefPrices.value = item.pricing?.video_reference_prices ? { ...item.pricing.video_reference_prices } : {}
  localRefVideoEnabled.value = !editingSyncedPricing.value
    || Boolean(item.pricing?.video_reference_prices && Object.keys(item.pricing.video_reference_prices).length)
  localRefImageEnabled.value = (!editingSyncedPricing.value && (item.pricing?.billing_unit ?? 'token') === 'second')
    || Boolean(item.pricing?.input_image)
  enhancementPricing.value = (item.pricing?.tiers || []).map(tier => ({ ...tier }))
  processingOptions.value = { ...(item.processing_options || {}) }
  editingProcessingOptions.value = item.processing_options ? { ...item.processing_options } : null
  discountPricing.value = {
    discount: String(item.pricing?.discount ?? 1),
    description: item.pricing?.discount_description ?? '',
  }
  showCreate.value = true
}

async function resetSyncedPricingToPlatform() {
  const id = editingConfigId.value
  if (!id || resettingSyncedPrice.value) return
  resettingSyncedPrice.value = true
  try {
    const { data } = await api.resetPlatformModelPricing(id)
    configs.value = configs.value.map(row => (row.id === id ? { ...row, ...data } : row))
    openEdit(data)
    notice.success(tr('已恢复该渠道的平台同步基准价格'))
  } catch (error) {
    notice.error((error as Error).message)
  } finally {
    resettingSyncedPrice.value = false
  }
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
  if (selectedCategoryId.value === 'image' && !editingSyncedPricing.value && !form.value.image_model_type) {
    notice.error(tr('请选择受支持的模型'))
    return
  }
  if (selectedCategoryId.value === 'image' && editedBillingUnit.value !== 'token' && pricingTierOptions.value.some(tier =>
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
    } else if (SEED_AUDIO_PRICING_TYPES[selectedCategoryId.value]) {
      pricing = { type: SEED_AUDIO_PRICING_TYPES[selectedCategoryId.value]!, currency: 'CNY', billing_unit: 'minute', price_per_minute: Number(asrPrice.value) || 0 }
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
      if (editedBillingUnit.value === 'token') {
        pricing = {
          type: 'image',
          billing_unit: 'token',
          currency: 'CNY',
          input_price_per_1m: Number(textPricing.value.input_price_per_1m) || 0,
          output_price_per_1m: Number(textPricing.value.output_price_per_1m) || 0,
          ...(textPricing.value.cache_input_price_per_1m !== ''
            ? { cache_input_price_per_1m: Number(textPricing.value.cache_input_price_per_1m) }
            : {}),
          input_image: {
            first_free: Number(inputImagePricing.value.first_free) || 0,
            price_per_image: Number(inputImagePricing.value.price_per_image) || 0,
          },
        }
      } else {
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
      }
    } else {
      const baseSyncedVideoPricing = editingSyncedItem.value?.platform_pricing || editingSyncedItem.value?.pricing
      const preservedRounding = baseSyncedVideoPricing?.reference_video_rounding
        || selectedVideoPricingPreset.value?.reference_video_rounding
      const preservedRefFree = !referenceVideoTiers.value.length && baseSyncedVideoPricing?.reference_video_free === true
      pricing = {
        type: 'video',
        currency: 'CNY',
        billing_unit: videoBillingUnit.value,
        prices: tierPriceEntries(tierPrices.value),
        ...(preservedRounding === 'nearest_second' ? { reference_video_rounding: 'nearest_second' as const } : {}),
        ...(preservedRefFree ? { reference_video_free: true } : {}),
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
      processing_options: selectedCategoryId.value === 'enhancement' ? processingOptions.value : editingProcessingOptions.value,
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
      await api.updateConfig(
        editingConfigId.value,
        editingSyncedPricing.value
          ? {
              pricing,
              ...(selectedCategoryId.value === 'llm' ? { thinking: payload.thinking, reasoning_effort: payload.reasoning_effort } : {}),
              ...(selectedCategoryId.value === 'enhancement' ? { processing_options: payload.processing_options } : {}),
            }
          : payload,
      )
    } else {
      await api.createConfig(payload)
    }
    showCreate.value = false
    await load(true)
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
    const res = await api.activateConfig(item.id)
    configs.value = configs.value.map(row => row.id === item.id ? { ...row, ...(res?.data || {}), is_active: true } : row)
    notice.success(tr('已启用 {p0}', { p0: item.name }))
  } catch (error) {
    notice.error((error as Error).message)
  } finally { togglingId.value = null }
}

async function deactivate(item: AiModelConfig) {
  if (togglingId.value !== null) return
  togglingId.value = item.id
  try {
    const res = await api.deactivateConfig(item.id)
    configs.value = configs.value.map(row => row.id === item.id ? { ...row, ...(res?.data || {}), is_active: false } : row)
    notice.success(tr('已停用 {p0}', { p0: item.name }))
  } catch (error) {
    notice.error((error as Error).message)
  } finally { togglingId.value = null }
}

function hasConfigurablePricing(item: AiModelConfig) {
  return Boolean(item.pricing?.type || item.platform_pricing?.type)
}

const manageableCategoryConfigs = computed(() => selectedConfigs.value.filter(canToggle))
const manageableCategoryInactiveCount = computed(() => manageableCategoryConfigs.value.filter(item => !item.is_active).length)
const manageableCategoryActiveCount = computed(() => manageableCategoryConfigs.value.filter(item => item.is_active).length)
const manageableGroupConfigs = computed(() => {
  const grp = activeGroupSummary.value
  if (!grp) return []
  return selectedConfigs.value.filter(item => (itemGroupKey(item) || (item.group_name || '').trim()) === grp.key && canToggle(item))
})
const manageableAllConfigs = computed(() => configs.value.filter(canToggle))
const pricedGroupConfigs = computed(() => manageableGroupConfigs.value.filter(hasConfigurablePricing))
const pricedCategoryConfigs = computed(() => manageableCategoryConfigs.value.filter(hasConfigurablePricing))
const pricedAllConfigs = computed(() => manageableAllConfigs.value.filter(hasConfigurablePricing))
const batchDiscountTargets = computed(() => {
  if (batchDiscountScope.value === 'group') return pricedGroupConfigs.value
  if (batchDiscountScope.value === 'all') return pricedAllConfigs.value
  return pricedCategoryConfigs.value
})

async function toggleCurrentGroup(enable: boolean) {
  const grp = activeGroupSummary.value
  if (!grp || togglingGroupKey.value !== null || batchToggling.value) return
  togglingGroupKey.value = grp.key
  try {
    await api.toggleConfigGroup(grp.key, enable)
    configs.value = configs.value.map(row => {
      const key = itemGroupKey(row) || (row.group_name || '').trim()
      return key === grp.key ? { ...row, is_active: enable } : row
    })
    notice.success(enable ? tr('已整组启用「{p0}」', { p0: grp.shortName }) : tr('已整组停用「{p0}」', { p0: grp.shortName }))
  } catch (error) {
    notice.error((error as Error).message)
  } finally {
    togglingGroupKey.value = null
  }
}

async function toggleAllInCategory(enable: boolean) {
  if (batchToggling.value || togglingGroupKey.value !== null) return
  const targets = manageableCategoryConfigs.value.filter(item => item.is_active !== enable)
  if (!targets.length) return
  const confirmed = await appConfirm({
    title: enable
      ? tr('启用「{p0}」全部 {p1} 个未启用模型？', { p0: selectedCategory.value.label, p1: targets.length })
      : tr('停用「{p0}」全部 {p1} 个已启用模型？', { p0: selectedCategory.value.label, p1: targets.length }),
    message: enable
      ? tr('将一键启用当前分类下所有可管理的未启用模型配置。')
      : tr('停用后这些模型将无法用于新的生成任务，可随时重新启用。'),
    confirmLabel: enable ? tr('启用全部') : tr('停用全部'),
    ...(enable ? {} : { tone: 'warning' as const }),
  })
  if (!confirmed) return
  batchToggling.value = true
  try {
    const res = await api.batchToggleConfigs(targets.map(item => item.id), enable)
    const updatedIds = new Set(res.data?.updated_ids || targets.map(item => item.id))
    configs.value = configs.value.map(row => updatedIds.has(row.id) ? { ...row, is_active: enable } : row)
    notice.success(enable
      ? tr('已启用当前分类 {p0} 个模型', { p0: updatedIds.size })
      : tr('已停用当前分类 {p0} 个模型', { p0: updatedIds.size }))
  } catch (error) {
    notice.error((error as Error).message)
  } finally {
    batchToggling.value = false
  }
}

function openBatchDiscount(defaultScope?: 'group' | 'category' | 'all') {
  const scope = defaultScope ?? (activeGroupSummary.value && pricedGroupConfigs.value.length ? 'group' : 'category')
  batchDiscountScope.value = scope === 'group' && !pricedGroupConfigs.value.length ? 'category' : scope
  const targets = batchDiscountTargets.value
  const discounts = new Set(targets.map(item => Number(item.pricing?.discount ?? item.platform_pricing?.discount ?? 1)))
  batchDiscountValue.value = discounts.size === 1 ? String([...discounts][0]) : '1'
  batchDiscountError.value = ''
  showBatchDiscount.value = true
}

function closeBatchDiscount() {
  if (batchDiscountSaving.value) return
  showBatchDiscount.value = false
  batchDiscountError.value = ''
}

async function submitBatchDiscount() {
  if (batchDiscountSaving.value) return
  const normalized = batchDiscountValue.value.trim().normalize('NFKC').replace(/。/g, '.')
  const multiplier = Number(normalized)
  if (!/^\+?(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?$/i.test(normalized) || !Number.isFinite(multiplier) || multiplier <= 0) {
    batchDiscountError.value = tr('请输入大于 0 的收费倍率，例如 1.2。')
    return
  }
  const targets = batchDiscountTargets.value
  if (!targets.length) {
    batchDiscountError.value = tr('当前范围没有可设置的模型')
    return
  }
  batchDiscountSaving.value = true
  batchDiscountError.value = ''
  try {
    const res = await api.batchSetConfigDiscount(targets.map(item => item.id), multiplier)
    const updatedIds = new Set(res.data?.updated_ids || targets.map(item => item.id))
    configs.value = configs.value.map((row) => {
      if (!updatedIds.has(row.id)) return row
      const base = row.pricing?.type ? row.pricing : row.platform_pricing
      return base ? { ...row, pricing: { ...base, discount: multiplier } as ModelPricing } : row
    })
    showBatchDiscount.value = false
    notice.success(tr('已为 {p0} 个模型统一设置倍率为 {p1}x', { p0: updatedIds.size, p1: multiplier }))
  } catch (error) {
    batchDiscountError.value = (error as Error).message || tr('批量设置倍率失败，请稍后重试')
  } finally {
    batchDiscountSaving.value = false
  }
}

async function pinDefault(item: AiModelConfig) {
  if (settingDefaultId.value !== null || item.is_default) return
  settingDefaultId.value = item.id
  try {
    const res = await api.setDefaultConfig(item.id)
    const targetTasks = new Set(configTaskTypes(item))
    configs.value = configs.value.map(row => {
      if (row.id === item.id) return { ...row, ...(res?.data || {}), is_active: true, is_default: true }
      if (row.scope === item.scope && configTaskTypes(row).some(t => targetTasks.has(t))) {
        return { ...row, is_default: false }
      }
      return row
    })
    notice.success(tr('已将「{p0}」设为默认首选模型', { p0: item.name }))
  } catch (error) {
    notice.error((error as Error).message)
  } finally {
    settingDefaultId.value = null
  }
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
    await load(true)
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

watch(
  () => [route.query.cat_auth_session, route.query.cat_auth_cancelled],
  () => {
    void consumePlatformAuthReturnQuery()
  },
)

function onWindowPageShow(event: PageTransitionEvent) {
  if (event.persisted && !consumingAuthReturn) {
    authorizingPlatform.value = false
  }
}

onMounted(() => {
  window.addEventListener('keydown', onWindowKeydown)
  window.addEventListener('pageshow', onWindowPageShow)
  initialLoad = load()
  if (canConnectPlatform.value) {
    void initializePlatform()
    void consumePlatformAuthReturnQuery()
  }
})
onUnmounted(() => {
  stopPlatformAuthPolling()
  window.removeEventListener('keydown', onWindowKeydown)
  window.removeEventListener('pageshow', onWindowPageShow)
})
</script>

<template>
  <main class="model-settings-page">
    <header class="model-settings-header">
      <div>
        <span>MODEL CONFIGURATION</span>
        <h1>{{ tr('模型配置') }}</h1>
        <p>{{ tr('按模态与渠道分组精细化管理文本、生图、异步视频、去水印/去字幕、画质增强与语音模型。') }}</p>
      </div>
      <div class="model-header-actions">
        <AppButton v-if="canConnectPlatform && platformConnected" variant="secondary" size="lg" type="button" aria-haspopup="dialog" @click="showPlatformAccount = true">{{ tr('平台账户') }}</AppButton>
        <AppButton v-if="canConnectPlatform" variant="secondary" size="lg" type="button" class="one-click-auth-header-btn" :loading="authorizingPlatform" :disabled="platformBusy" data-test="one-click-platform-auth" @click="startOneClickPlatformAuth()"><Zap :size="16" />{{ tr('一键授权连接') }}</AppButton>
        <AppButton v-if="canConnectPlatform" variant="secondary" size="lg" type="button" :disabled="platformBusy" aria-haspopup="dialog" @click="showPlatformKey = true"><KeyRound :size="16" />{{ tr(platformConnected ? '更换平台 API Key' : '连接开放平台') }}</AppButton>
        <AppButton v-if="canConnectPlatform && platformConnected" variant="secondary" size="lg" type="button" :loading="platformBusy" @click="synchronizePlatform()"><RefreshCw :size="16" />{{ tr('同步模型') }}</AppButton>
        <AppButton v-if="canEditTeamModels" variant="primary" size="lg" type="button" @click="openCreate()"><Plus :size="16" />{{ tr('添加模型') }}</AppButton>
      </div>
    </header>

    <template v-if="canConnectPlatform">
      <ElDialog class="resource-library-dialog" :model-value="showPlatformKey"
        :title="tr(platformConnected ? '更换平台 API Key' : '连接开放平台')" width="min(480px, calc(100vw - 32px))"
        align-center append-to-body destroy-on-close :show-close="!platformBusy"
        :close-on-click-modal="!platformBusy" :close-on-press-escape="!platformBusy"
        @update:model-value="closePlatformDialog">
        <div class="platform-connect-dialog-body">
          <div class="platform-one-click-card">
            <div class="platform-one-click-card__head">
              <span class="platform-one-click-card__icon" aria-hidden="true"><Zap :size="17" /></span>
              <div class="platform-one-click-card__copy">
                <div class="platform-one-click-card__title-row">
                  <strong>{{ tr('一键授权连接') }}</strong>
                  <span class="platform-one-click-card__badge">{{ tr('推荐 · 免复制') }}</span>
                </div>
                <p>{{ tr('跳转至 Cat API 确认授权后自动回跳并同步全部模型；旧密钥误删也可一键恢复。') }}</p>
              </div>
            </div>
            <AppButton
              variant="primary"
              type="button"
              block
              class="platform-one-click-btn"
              :loading="authorizingPlatform"
              :disabled="platformBusy"
              data-test="dialog-one-click-auth"
              @click="startOneClickPlatformAuth()"
            >
              <Zap :size="15" />{{ tr(authorizingPlatform ? '正在跳转 Cat API 授权页…' : '一键授权并同步模型') }}
            </AppButton>
          </div>

          <div class="platform-connect-divider"><span>{{ tr('或手动配置通用密钥') }}</span></div>

          <form class="platform-connection" @submit.prevent="platformKey.trim() && synchronizePlatform(platformKey.trim())">
            <div class="platform-connection__field">
              <label for="studio-platform-key">{{ tr('平台 API Key') }}</label>
              <div class="platform-key-input-wrap">
                <KeyRound :size="15" class="platform-key-input__icon" aria-hidden="true" />
                <input
                  id="studio-platform-key"
                  v-model="platformKey"
                  :type="revealPlatformKey ? 'text' : 'password'"
                  placeholder="sk-..."
                  autocomplete="off"
                  spellcheck="false"
                  maxlength="256"
                  name="platform-api-key"
                  aria-describedby="studio-platform-key-help"
                  required
                  :disabled="platformBusy"
                />
                <button
                  type="button"
                  class="platform-key-input__toggle"
                  :aria-label="tr(revealPlatformKey ? '隐藏密钥' : '显示密钥')"
                  :disabled="platformBusy"
                  @click="revealPlatformKey = !revealPlatformKey"
                >
                  <EyeOff v-if="revealPlatformKey" :size="15" />
                  <Eye v-else :size="15" />
                </button>
              </div>
            </div>
            <p id="studio-platform-key-help" class="platform-connection-help">{{ tr('在 Cat API「API Keys」创建用于「猫影工作台」的全平台通用密钥并粘贴至此处。') }}
              <a v-if="platformKeyManagementUrl" :href="platformKeyManagementUrl" target="_blank" rel="noopener noreferrer" class="platform-connection-link">{{ tr('前往获取 API Key') }}<span aria-hidden="true">↗</span></a>
            </p>
            <p v-if="platformError" class="platform-connection-error" role="alert">{{ platformError }}</p>
            <footer class="platform-connection-footer">
              <AppButton variant="secondary" :disabled="platformBusy" @click="closePlatformDialog">{{ tr('取消') }}</AppButton>
              <AppButton variant="primary" type="submit" :disabled="!platformKey.trim()" :loading="platformBusy">{{ tr('保存并同步') }}</AppButton>
            </footer>
          </form>
        </div>
      </ElDialog>
      <ElDialog v-model="showPlatformAccount" class="resource-library-dialog" :title="tr('平台账户')"
        width="min(480px, calc(100vw - 32px))" align-center append-to-body destroy-on-close>
        <StudioPlatformAccount :account-revision="platformKeyRevision" />
      </ElDialog>
    </template>
    <section v-if="isTeamAdmin" class="model-source-banner" :class="{ 'is-platform-ready': !configs.length && platformTotalActiveCount > 0 }">
      <div class="model-source-copy">
        <template v-if="!teamModelConfigEnabled">
          <strong>{{ tr('当前由平台统一托管模型配置') }}</strong>
          <p>{{ tr('管理员已关闭团队自定义模型配置，本团队所有创作任务自动使用平台模型，费用从团队余额扣除。') }}</p>
        </template>
        <template v-else-if="!configs.length && platformTotalActiveCount > 0">
          <strong>{{ tr('当前已默认使用平台模型，无需额外配置') }}</strong>
          <p>{{ tr('平台已启用 {p0} 个可用模型，您可直接前往工作台创作，费用从团队余额扣除。如需接入团队自有密钥，可在下方添加自建模型覆盖对应能力。', { p0: platformTotalActiveCount }) }}</p>
        </template>
        <template v-else>
          <strong>{{ configs.length ? tr('本团队已配置 {p0} 个模型', { p0: configs.length }) : tr('尚未配置团队模型') }}</strong>
          <p>{{ tr('此处只管理团队自建模型。启用后自动使用自建来源；当前任务没有可用自建模型时，使用平台模型，费用从团队余额扣除。') }}</p>
        </template>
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
        <AppIconTile :tone="iconTone(category.id)" size="md"><component :is="category.icon" :size="19" /></AppIconTile>
        <span class="category-copy"><small v-if="category.eyebrow">{{ category.eyebrow }}</small><strong>{{ category.label }}</strong><p>{{ category.description }}</p></span>
        <span class="category-status">
          <i :class="{ 'is-ready': (canEditTeamModels && activeCount(category) > 0) || (isTeamAdmin && platformActiveCount(category) > 0) }" />
          <template v-if="canEditTeamModels && activeCount(category) > 0">
            {{ tr('{p0} 个模型运行中', { p0: activeCount(category) }) }}
          </template>
          <template v-else-if="isTeamAdmin && platformActiveCount(category) > 0">
            {{ tr('使用平台模型 · {p0} 个可用', { p0: platformActiveCount(category) }) }}
          </template>
          <template v-else>{{ tr('尚未启用') }}</template>
          <em v-if="canEditTeamModels && configsFor(category).length">· {{ tr('共 {p0}', { p0: configsFor(category).length }) }}</em>
        </span>
      </AppButton>
    </section>

    <section class="model-config-section">
      <header>
        <div>
          <span>{{ selectedCategory.eyebrow }} MODELS</span>
          <h2>{{ selectedCategory.label }}</h2>
          <p>{{ selectedCategory.description }}</p>
        </div>
        <div class="model-section-actions">
          <AppButton
            v-if="manageableCategoryInactiveCount > 0"
            variant="secondary"
            size="sm"
            type="button"
            data-test="batch-enable-all"
            :loading="batchToggling"
            :disabled="batchToggling || togglingGroupKey !== null"
            @click="toggleAllInCategory(true)"
          >
            <Power :size="14" />{{ tr('启用全部') }}
          </AppButton>
          <AppButton
            v-if="manageableCategoryActiveCount > 0"
            variant="soft"
            size="sm"
            type="button"
            data-test="batch-disable-all"
            :loading="batchToggling"
            :disabled="batchToggling || togglingGroupKey !== null"
            @click="toggleAllInCategory(false)"
          >
            <Power :size="14" />{{ tr('停用全部') }}
          </AppButton>
          <AppButton
            v-if="pricedCategoryConfigs.length > 0"
            variant="secondary"
            size="sm"
            type="button"
            data-test="batch-discount-open"
            :disabled="batchToggling || togglingGroupKey !== null"
            @click="openBatchDiscount(activeGroupSummary && pricedGroupConfigs.length ? 'group' : 'category')"
          >
            <Percent :size="14" />{{ tr('统一设置倍率') }}
          </AppButton>
          <AppButton v-if="canEditTeamModels" variant="secondary" size="sm" type="button" @click="openCreate(selectedCategory.id)"><Plus :size="15" />{{ tr('添加 {p0}', { p0: selectedCategory.label }) }}</AppButton>
        </div>
      </header>

      <div v-if="loading" class="model-state">{{ tr('正在读取模型配置…') }}</div>
      <div v-else-if="selectedConfigs.length" class="grouped-config-workspace" :class="{ 'has-sidebar': hasGroupSidebar }">
        <aside v-if="hasGroupSidebar" class="group-sidebar" :aria-label="tr('渠道分组筛选')">
          <div class="group-sidebar__header">
            <Layers :size="14" />
            <span>{{ tr('渠道分组') }} ({{ categoryGroups.length }})</span>
          </div>
          <button
            type="button"
            class="group-nav-item"
            :class="{ 'is-selected': selectedGroupKey === 'all' }"
            @click="selectedGroupKey = 'all'"
          >
            <div class="group-nav-item__main">
              <strong>{{ tr('全部渠道分组') }}</strong>
              <span class="group-nav-item__count">{{ activeCount(selectedCategory) }}/{{ selectedConfigs.length }}</span>
            </div>
          </button>
          <button
            v-for="grp in categoryGroups"
            :key="grp.key"
            type="button"
            class="group-nav-item"
            :class="{ 'is-selected': selectedGroupKey === grp.key, 'has-active': grp.activeCount > 0 }"
            @click="selectedGroupKey = grp.key"
          >
            <div class="group-nav-item__main">
              <strong :title="grp.name">{{ grp.shortName }}</strong>
              <span class="group-nav-item__count" :class="{ 'is-on': grp.activeCount > 0 }">{{ grp.activeCount }}/{{ grp.totalCount }}</span>
            </div>
            <div v-if="grp.rateBadge" class="group-nav-item__badges">
              <span class="group-rate-chip">{{ grp.rateBadge }}</span>
            </div>
          </button>
          <button
            v-if="customCategoryConfigs.length"
            type="button"
            class="group-nav-item"
            :class="{ 'is-selected': selectedGroupKey === '__custom__' }"
            @click="selectedGroupKey = '__custom__'"
          >
            <div class="group-nav-item__main">
              <strong>{{ tr('自建 / 独立配置') }}</strong>
              <span class="group-nav-item__count">{{ customCategoryConfigs.filter(c => c.is_active).length }}/{{ customCategoryConfigs.length }}</span>
            </div>
          </button>
        </aside>

        <div class="group-models-pane">
          <div v-if="showMatrixToolbar" class="matrix-toolbar">
            <label class="matrix-search">
              <Search :size="14" />
              <input
                v-model="searchQuery"
                type="search"
                :placeholder="tr('搜索模型名称、模型 ID、分组或单价…')"
                :aria-label="tr('搜索模型')"
              />
            </label>
            <div class="matrix-status-pills" role="group" :aria-label="tr('状态筛选')">
              <button type="button" class="matrix-pill" :class="{ 'is-active': statusFilter === 'all' }" @click="statusFilter = 'all'">{{ tr('全部') }} ({{ selectedConfigs.length }})</button>
              <button type="button" class="matrix-pill" :class="{ 'is-active': statusFilter === 'active' }" @click="statusFilter = 'active'">{{ tr('已启用') }} ({{ activeCount(selectedCategory) }})</button>
              <button type="button" class="matrix-pill" :class="{ 'is-active': statusFilter === 'inactive' }" @click="statusFilter = 'inactive'">{{ tr('未启用') }} ({{ selectedConfigs.length - activeCount(selectedCategory) }})</button>
            </div>
          </div>

          <section v-if="activeGroupSummary" class="group-detail-banner">
            <div class="group-detail-banner__info">
              <div class="group-detail-banner__title">
                <h3>{{ activeGroupSummary.name }}</h3>
                <span v-if="activeGroupSummary.rateBadge" class="group-rate-chip">{{ activeGroupSummary.rateBadge }}</span>
                <span class="group-detail-banner__stat">{{ tr('已启用 {p0} / 共 {p1} 个模型', { p0: activeGroupSummary.activeCount, p1: activeGroupSummary.totalCount }) }}</span>
              </div>
              <p v-if="activeGroupSummary.description" class="group-detail-banner__desc">{{ activeGroupSummary.description }}</p>
            </div>
            <div v-if="canConnectPlatform || pricedGroupConfigs.length > 0" class="group-detail-banner__actions">
              <AppButton
                v-if="pricedGroupConfigs.length > 0"
                variant="secondary"
                size="sm"
                type="button"
                data-test="group-discount-open"
                :disabled="togglingGroupKey !== null || batchToggling"
                @click="openBatchDiscount('group')"
              >
                <Percent :size="14" />{{ tr('统一设置倍率') }}
              </AppButton>
              <AppButton
                v-if="canConnectPlatform && activeGroupSummary.activeCount < activeGroupSummary.totalCount"
                variant="secondary"
                size="sm"
                type="button"
                :loading="togglingGroupKey === activeGroupSummary.key"
                :disabled="togglingGroupKey !== null || batchToggling"
                @click="toggleCurrentGroup(true)"
              >
                <Power :size="14" />{{ tr('启用整组') }}
              </AppButton>
              <AppButton
                v-if="canConnectPlatform && activeGroupSummary.activeCount > 0"
                variant="soft"
                size="sm"
                type="button"
                :loading="togglingGroupKey === activeGroupSummary.key"
                :disabled="togglingGroupKey !== null || batchToggling"
                @click="toggleCurrentGroup(false)"
              >
                <Power :size="14" />{{ tr('停用整组') }}
              </AppButton>
            </div>
          </section>

          <div v-if="filteredConfigs.length" class="model-config-list">
            <article v-for="item in filteredConfigs" :key="item.id" class="model-config-card" :class="{ 'is-active': item.is_active, 'is-default': item.is_default }">
              <AppIconTile :tone="iconTone(selectedCategory.id)"><component :is="selectedCategory.icon" :size="19" /></AppIconTile>
              <div class="config-main">
                <div class="config-title">
                  <h3>{{ item.name }}</h3>
                  <span v-if="item.is_default" class="default-star-badge">★ {{ tr('默认首选') }}</span>
                  <span
                    v-if="formatPopularityBadge(item.popularity_tag)"
                    class="popularity-hot-badge"
                    :class="`is-${formatPopularityBadge(item.popularity_tag)!.tone}`"
                  >{{ tr(formatPopularityBadge(item.popularity_tag)!.label) }}</span>
                  <span v-if="item.group_name && selectedGroupKey === 'all'" class="group-pill-badge">{{ formatGroupShortName(item.group_name) || item.group_name }}<template v-if="formatGroupRateBadge(item.group_name, item.group_multiplier)"> · {{ formatGroupRateBadge(item.group_name, item.group_multiplier) }}</template></span>
                  <span v-if="!isTeamAdmin && item.scope" class="scope-badge" :class="item.scope === 'team' ? 'is-team' : 'is-official'">{{ tr(item.scope === 'studio_platform' ? '平台同步' : item.scope === 'official' ? '平台配置' : '团队配置') }}</span>
                  <span :class="{ 'is-active': item.is_active }">{{ item.is_active ? tr('已启动') : tr('未启动') }}</span>
                </div>
                <p>{{ configTaskTypes(item).filter(taskType => selectedCategory.taskTypes.includes(taskType)).map(taskLabel).join(' · ') }}</p>
                <div class="config-metadata">
                  <span><Settings2 :size="13" />{{ item.model || tr('未设置模型名称') }}</span>
                  <span v-if="formatModelPricingSummary(item.pricing)" class="price-summary-chip">{{ formatModelPricingSummary(item.pricing) }}</span>
                  <span v-if="item.local_pricing_override" class="local-override-chip">{{ tr('本地定价') }}</span>
                  <span v-if="item.pricing?.discount && item.pricing.discount !== 1" class="local-override-chip">{{ tr('倍率') }} {{ item.pricing.discount }}x</span>
                  <span v-if="selectedCategory.id === 'llm' && (item.thinking || item.reasoning_effort)" class="local-override-chip">{{ [item.thinking ? `thinking:${item.thinking}` : '', item.reasoning_effort ? `effort:${item.reasoning_effort}` : ''].filter(Boolean).join(' · ') }}</span>
                  <span><Zap :size="13" />{{ tr('并发') }} {{ item.concurrency }}</span>
                  <span v-if="selectedCategory.id === 'image' && item.scope !== 'studio_platform'">{{ protocolLabel(item.api_protocol) }}</span>
                  <span v-if="selectedCategory.id === 'image'">{{ imageModelTypes.find(type => type.value === item.image_model_type)?.label || tr('未选择受支持类型') }}</span>
                  <span v-if="selectedCategory.id === 'video'">{{ videoModelTypes.find(type => type.value === item.video_model_type)?.label || tr('未选择受支持类型') }}</span>
                  <span v-if="selectedCategory.id === 'llm' && item.supports_json_output">{{ tr('结构化输出') }}</span>
                </div>
              </div>
              <div class="config-actions">
                <template v-if="canToggle(item)">
                  <AppButton
                    v-if="hasGroupSidebar && item.is_active && !item.is_default"
                    variant="ghost"
                    size="sm"
                    type="button"
                    class="pin-default-btn"
                    :title="tr('设为当前模态默认首选模型')"
                    :aria-label="tr('设为默认 {p0}', { p0: item.name })"
                    :loading="settingDefaultId === item.id"
                    :disabled="settingDefaultId !== null"
                    @click="pinDefault(item)"
                  >
                    <Star :size="14" /><span>{{ tr('设为默认') }}</span>
                  </AppButton>
                  <AppSwitch
                    :model-value="item.is_active"
                    :loading="togglingId === item.id"
                    :disabled="togglingId !== null"
                    :title="item.is_active ? tr('停用配置') : tr('启用配置')"
                    :aria-label="item.is_active ? tr('停用模型 {p0}', { p0: item.name }) : tr('启用模型 {p0}', { p0: item.name })"
                    @update:model-value="item.is_active ? deactivate(item) : activate(item)"
                  />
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
          <div v-else class="model-filter-empty">
            <p>{{ tr('当前筛选条件下没有匹配的模型') }}</p>
            <AppButton variant="secondary" size="sm" type="button" @click="resetFilters">{{ tr('重置筛选条件') }}</AppButton>
          </div>
        </div>
      </div>
      <div v-else class="model-empty-state" :class="{ 'is-platform-ready': isTeamAdmin && platformActiveCount(selectedCategory) > 0 }">
        <span><component :is="selectedCategory.icon" :size="25" /></span>
        <template v-if="isTeamAdmin && platformActiveCount(selectedCategory) > 0">
          <h3>{{ tr('平台已启用 {p0} 个{p1}，可直接使用', { p0: platformActiveCount(selectedCategory), p1: selectedCategory.label }) }}</h3>
          <p>{{ tr('当前能力由平台统一提供，无需您手动配置即可在工作台正常创作。') }}</p>
          <AppButton v-if="canEditTeamModels" variant="secondary" size="sm" type="button" @click="openCreate(selectedCategory.id)"><Plus :size="15" />{{ tr('添加团队自建配置（可选）') }}</AppButton>
        </template>
        <template v-else-if="!canEditTeamModels">
          <h3>{{ tr('当前分类由平台统一管理') }}</h3>
          <p>{{ tr('请联系平台管理员在后台启用对应能力模型。') }}</p>
        </template>
        <template v-else>
          <h3>{{ tr('还没有') }}{{ selectedCategory.label }}</h3>
          <p>{{ selectedCategory.description }}</p>
          <AppButton variant="primary" size="sm" type="button" @click="openCreate(selectedCategory.id)"><Plus :size="15" />{{ tr('添加第一个配置') }}</AppButton>
        </template>
      </div>
    </section>
    <ElDialog
      class="resource-library-dialog"
      :model-value="showBatchDiscount"
      :title="tr('统一设置收费倍率')"
      width="min(480px, calc(100vw - 32px))"
      align-center
      append-to-body
      destroy-on-close
      :show-close="!batchDiscountSaving"
      :close-on-click-modal="!batchDiscountSaving"
      :close-on-press-escape="!batchDiscountSaving"
      @update:model-value="value => { if (!value) closeBatchDiscount() }"
    >
      <form class="batch-discount-form" @submit.prevent="submitBatchDiscount">
        <div class="batch-discount-field">
          <span>{{ tr('生效范围') }}</span>
          <div class="batch-discount-scopes" role="radiogroup" :aria-label="tr('生效范围')">
            <button
              v-if="activeGroupSummary && pricedGroupConfigs.length"
              type="button"
              class="batch-discount-scope-btn"
              :class="{ 'is-active': batchDiscountScope === 'group' }"
              :aria-pressed="batchDiscountScope === 'group'"
              :disabled="batchDiscountSaving"
              @click="batchDiscountScope = 'group'"
            >
              <strong>{{ tr('当前渠道分组') }}</strong>
              <small>{{ activeGroupSummary.shortName }} · {{ pricedGroupConfigs.length }} {{ tr('个模型') }}</small>
            </button>
            <button
              type="button"
              class="batch-discount-scope-btn"
              :class="{ 'is-active': batchDiscountScope === 'category' }"
              :aria-pressed="batchDiscountScope === 'category'"
              :disabled="batchDiscountSaving"
              @click="batchDiscountScope = 'category'"
            >
              <strong>{{ tr('当前分类全部') }}</strong>
              <small>{{ selectedCategory.label }} · {{ pricedCategoryConfigs.length }} {{ tr('个模型') }}</small>
            </button>
            <button
              v-if="pricedAllConfigs.length > pricedCategoryConfigs.length"
              type="button"
              class="batch-discount-scope-btn"
              :class="{ 'is-active': batchDiscountScope === 'all' }"
              :aria-pressed="batchDiscountScope === 'all'"
              :disabled="batchDiscountSaving"
              @click="batchDiscountScope = 'all'"
            >
              <strong>{{ tr('全部模型配置') }}</strong>
              <small>{{ tr('全部分类') }} · {{ pricedAllConfigs.length }} {{ tr('个模型') }}</small>
            </button>
          </div>
        </div>

        <label class="batch-discount-field">
          <span>{{ tr('收费倍率（1=原价，0.9=9折，大于 1=加价倍数）') }}</span>
          <input
            v-model="batchDiscountValue"
            name="batch-billing-multiplier"
            type="text"
            inputmode="decimal"
            :disabled="batchDiscountSaving"
            :placeholder="tr('例如 1、0.8、1.2')"
            required
          />
        </label>

        <div class="batch-discount-presets" role="group" :aria-label="tr('常用倍率')">
          <button
            v-for="preset in BATCH_DISCOUNT_PRESETS"
            :key="preset"
            type="button"
            class="batch-discount-preset-btn"
            :class="{ 'is-active': batchDiscountValue.trim() === preset }"
            :disabled="batchDiscountSaving"
            @click="batchDiscountValue = preset; batchDiscountError = ''"
          >{{ preset }}x</button>
        </div>

        <p class="batch-discount-hint">{{ tr('仅统一更新收费倍率，不覆盖平台同步的基准单价，也不改变模型启停状态。') }}</p>
        <p v-if="batchDiscountError" class="platform-connection-error" role="alert">{{ batchDiscountError }}</p>

        <div class="platform-connection-footer">
          <AppButton type="button" variant="secondary" :disabled="batchDiscountSaving" @click="closeBatchDiscount">{{ tr('取消') }}</AppButton>
          <AppButton type="submit" variant="primary" :loading="batchDiscountSaving" :disabled="batchDiscountSaving || !batchDiscountTargets.length">
            {{ tr('应用到 {p0} 个模型', { p0: batchDiscountTargets.length }) }}
          </AppButton>
        </div>
      </form>
    </ElDialog>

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

        <div v-if="editingSyncedPricing && editingSyncedItem" class="synced-baseline-banner">
          <div class="synced-baseline-banner__info">
            <div class="synced-baseline-banner__title">
              <strong>{{ editingSyncedItem.name }}</strong>
              <code class="synced-baseline-banner__slug">{{ editingSyncedItem.model }}</code>
              <span class="synced-baseline-banner__status" :class="{ 'is-custom': editingSyncedItem.local_pricing_override }">
                {{ editingSyncedItem.local_pricing_override ? tr('已启用本地自定义定价（同步不覆盖）') : tr('当前跟随平台同步价') }}
              </span>
            </div>
            <p>
              <span v-if="editingSyncedItem.group_name">{{ tr('所属渠道分组：') }}{{ editingSyncedItem.group_name }} · </span>
              <span>{{ tr('平台同步基准价：') }}<strong>{{ formatModelPricingSummary(editingSyncedItem.platform_pricing || editingSyncedItem.pricing) || tr('按渠道实时结算') }}</strong></span>
            </p>
          </div>
          <AppButton
            v-if="editingSyncedItem.local_pricing_override"
            variant="secondary"
            size="sm"
            type="button"
            :loading="resettingSyncedPrice"
            data-test="restore-platform-pricing"
            @click="resetSyncedPricingToPlatform"
          >
            <RefreshCw :size="13" />{{ tr('恢复平台同步价') }}
          </AppButton>
        </div>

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
          <label v-if="selectedCategory.id === 'voice_design' || Boolean(ERASURE_PRICING_TYPES[selectedCategory.id]) || Boolean(SEED_AUDIO_PRICING_TYPES[selectedCategory.id])" class="is-full">
            <span>{{ tr('接口协议') }}</span>
            <AppSelect
              :model-value="form.api_protocol"
              :options="[...(ERASURE_PRICING_TYPES[selectedCategory.id] ? erasureProtocolOptions : SEED_AUDIO_PRICING_TYPES[selectedCategory.id] ? seedAudioProtocolOptions : voiceProtocolOptions)]"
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

        <div
          v-if="selectedCategoryId === 'llm' && !editingSyncedPricing"
          class="model-toggle"
          @click="form.supports_tool_calls = !form.supports_tool_calls"
        >
          <span>{{ tr('支持多轮工具调用（创作助手必需）') }}</span>
          <AppSwitch
            v-model="form.supports_tool_calls"
            :aria-label="tr('多轮工具调用')"
            @click.stop
          />
        </div>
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
        <section v-if="selectedCategoryId === 'asr' || Boolean(SEED_AUDIO_PRICING_TYPES[selectedCategoryId])" class="pricing-editor"><span class="pricing-title">{{ SEED_AUDIO_PRICING_TYPES[selectedCategoryId] ? tr('按分钟计费（元 / 分钟）') : tr('语音识别费用（元 / 分钟）') }}</span><div class="pricing-grid"><label><span>{{ tr('每分钟单价') }}</span><input v-model.number="asrPrice" aria-label="ASR price per minute" type="number" min="0" step="0.001" /></label></div></section>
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
        <section v-else-if="selectedCategoryId === 'image' && (editedBillingUnit === 'token' || pricingTierOptions.length)" class="pricing-editor">
          <div class="pricing-editor__head">
            <span class="pricing-title">{{ editedBillingUnit === 'token' ? tr('生图 Token 费用（元 / 百万 token）') : tr('输出图费用（元 / 张）') }}</span>
            <div class="pricing-mode-bar" role="group" :aria-label="tr('生图计费方式')">
              <button type="button" class="pricing-mode-pill" :class="{ 'is-active': editedBillingUnit !== 'token' && editedBillingUnit !== 'pixel_tier' }" data-test="image-mode-tier" @click="setImageBillingMode(undefined)">{{ tr('按清晰度按张') }}</button>
              <button type="button" class="pricing-mode-pill" :class="{ 'is-active': editedBillingUnit === 'token' }" data-test="image-mode-token" @click="setImageBillingMode('token')">{{ tr('按 Token 计费') }}</button>
              <span v-if="editedBillingUnit === 'pixel_tier'" class="pricing-mode-pill is-active">{{ tr('按像素分档') }}</span>
            </div>
          </div>
          <div v-if="editingSyncedPricing && editedBillingUnit !== 'token'" class="pricing-Quick-actions">
            <AppButton type="button" variant="secondary" size="sm" @click="importPlatformImageTariff">{{ tr('填入该渠道的平台价') }}</AppButton>
            <template v-if="editedBillingUnit !== 'pixel_tier'">
              <button
                v-for="stdTier in IMAGE_STANDARD_TIERS.filter(t => !(t in tierPrices))"
                :key="stdTier"
                type="button"
                class="pricing-add-tier-btn"
                @click="addPricingTier(stdTier)"
              >
                + {{ stdTier }}
              </button>
            </template>
          </div>
          <div v-if="editedBillingUnit === 'token'" class="pricing-grid">
            <label><span>{{ tr('输入单价') }}</span><input v-model.number="textPricing.input_price_per_1m" name="image-token-input-price" type="number" min="0" step="any" required /></label>
            <label><span>{{ tr('缓存命中输入单价（可选）') }}</span><input v-model.number="textPricing.cache_input_price_per_1m" name="image-token-cache-price" type="number" min="0" step="any" /></label>
            <label><span>{{ tr('输出单价') }}</span><input v-model.number="textPricing.output_price_per_1m" name="image-token-output-price" type="number" min="0" step="any" required /></label>
          </div>
          <div v-else class="pricing-grid">
            <label v-for="tier in pricingTierOptions" :key="tier">
              <span>{{ editedBillingUnit === 'pixel_tier' ? tr(pixelTierLabels[tier] ?? tier) : tr('清晰度') + ' ' + tier }}</span>
              <input v-model.number="tierPrices[tier]" type="number" min="0" step="0.001" required />
            </label>
          </div>
          <div class="pricing-sub">
            <span class="pricing-title">{{ tr('输入图费用（图生图）') }}</span>
            <div class="pricing-grid">
              <label><span>{{ tr('免费张数') }}</span><input v-model.number="inputImagePricing.first_free" type="number" min="0" step="1" /></label>
              <label><span>{{ tr('超出单价（元 / 张）') }}</span><input v-model.number="inputImagePricing.price_per_image" type="number" min="0" step="0.001" /></label>
            </div>
          </div>
        </section>
        <section v-else-if="selectedCategoryId === 'video' && pricingTierOptions.length" class="pricing-editor">
          <div class="pricing-editor__head">
            <span class="pricing-title">{{ videoBillingUnit === 'per_video' ? tr('生成视频（元 / 条）') : isSecondBillingVideo ? tr('生成视频（元 / 秒）') : tr('无视频参考（元 / 百万 token）') }}</span>
            <div class="pricing-mode-bar" role="group" :aria-label="tr('视频计费方式')">
              <button type="button" class="pricing-mode-pill" :class="{ 'is-active': videoBillingUnit === 'second' }" data-test="video-mode-second" @click="setVideoBillingMode('second')">{{ tr('按秒计费') }}</button>
              <button type="button" class="pricing-mode-pill" :class="{ 'is-active': videoBillingUnit === 'token' }" data-test="video-mode-token" @click="setVideoBillingMode('token')">{{ tr('按 Token') }}</button>
              <button type="button" class="pricing-mode-pill" :class="{ 'is-active': videoBillingUnit === 'per_video' }" data-test="video-mode-per-video" @click="setVideoBillingMode('per_video')">{{ tr('按条计费') }}</button>
            </div>
          </div>
          <div v-if="editingSyncedPricing" class="pricing-Quick-actions">
            <button
              v-for="stdRes in VIDEO_STANDARD_TIERS.filter(r => !(r in tierPrices) && !(r.toUpperCase() in tierPrices))"
              :key="stdRes"
              type="button"
              class="pricing-add-tier-btn"
              @click="addPricingTier(stdRes)"
            >
              + {{ stdRes }}
            </button>
          </div>
          <div class="pricing-grid">
            <label v-for="tier in pricingTierOptions" :key="tier">
              <span>{{ tr('分辨率') }} {{ tier }}</span>
              <input v-model.number="tierPrices[tier]" type="number" min="0" step="0.001" />
            </label>
          </div>
          <div v-if="referenceVideoTiers.length" class="pricing-sub">
            <div class="pricing-editor__head">
              <span class="pricing-title">{{ isSecondBillingVideo ? tr('输入参考视频（元 / 秒，按输入时长）') : tr('有视频参考（元 / 百万 token）') }}</span>
              <button v-if="editingSyncedPricing" type="button" class="pricing-sub-toggle-btn" @click="localRefVideoEnabled = false; videoRefPrices = {}">{{ tr('同输出单价（收起）') }}</button>
            </div>
            <div class="pricing-grid">
              <label v-for="tier in referenceVideoTiers" :key="tier">
                <span>{{ tr('分辨率') }} {{ tier }}</span>
                <input v-model.number="videoRefPrices[tier]" type="number" min="0" step="0.001" />
              </label>
            </div>
          </div>
          <div v-else-if="videoBillingUnit !== 'per_video'" class="pricing-sub-adder">
            <button type="button" class="pricing-enable-sub-btn" data-test="enable-video-ref-pricing" @click="enableLocalRefVideoPricing">
              + {{ tr('单独配置输入参考视频价格') }}
            </button>
          </div>
          <div v-if="showReferenceImagePricing" class="pricing-sub">
            <div class="pricing-editor__head">
              <span class="pricing-title">{{ tr('输入参考图片') }}</span>
              <button v-if="editingSyncedPricing" type="button" class="pricing-sub-toggle-btn" @click="localRefImageEnabled = false">{{ tr('不收参考图附加费（收起）') }}</button>
            </div>
            <div class="pricing-grid">
              <label><span>{{ tr('免费张数') }}</span><input v-model.number="inputImagePricing.first_free" type="number" min="0" step="1" /></label>
              <label><span>{{ tr('超出单价（元 / 张）') }}</span><input v-model.number="inputImagePricing.price_per_image" type="number" min="0" step="0.001" /></label>
            </div>
            <small>{{ tr('输入音频免费，不计入费用。') }}</small>
          </div>
          <div v-else-if="videoBillingUnit !== 'per_video'" class="pricing-sub-adder">
            <button type="button" class="pricing-enable-sub-btn" data-test="enable-video-image-pricing" @click="enableLocalRefImagePricing">
              + {{ tr('单独配置输入参考图片费用') }}
            </button>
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
.model-toggle { display: flex; align-items: center; justify-content: space-between; gap: 14px; padding: 11px 14px; border: 1px solid var(--app-border); border-radius: 11px; background: var(--app-surface-muted); color: var(--app-text); font-size: 12px; font-weight: 550; cursor: pointer; }
.reasoning-reference { margin-block: 14px; color: var(--app-text-secondary); font-size: 12px; line-height: 1.7; }
.reasoning-reference summary { cursor: pointer; color: var(--app-text); padding-block: 6px; }
.reasoning-reference summary:hover, .reasoning-reference a:hover { color: var(--app-accent); }
.reasoning-reference summary:focus-visible, .reasoning-reference a:focus-visible { outline: 2px solid var(--app-accent); outline-offset: 3px; }
.reasoning-reference dt { color: var(--app-text); font-weight: 600; margin-block-start: 12px; }
.reasoning-reference dd { margin: 4px 0 0; overflow-wrap: anywhere; }
.reasoning-reference a { color: var(--app-text); text-decoration: underline; text-underline-offset: 3px; }
.reasoning-reference p { margin-block: 8px; }
.reasoning-controls input:focus-visible { outline: 2px solid var(--app-accent); outline-offset: 2px; }

.model-settings-page { min-height: 100%; padding: 28px 24px 72px; color: var(--app-text, #303442); background: var(--app-surface, #fff); }
.model-settings-header { display: flex; width: 100%; align-items: flex-start; justify-content: space-between; gap: 24px; margin: 0 0 22px; padding-bottom: 22px; border-bottom: 1px solid var(--app-border, #eceef3); }
.model-settings-header > div:first-child, .model-config-section > header > div:first-child { display: grid; gap: 5px; }
.model-settings-header > .model-header-actions { display:flex; align-items:center; flex-wrap:wrap; gap:10px; }
.platform-connect-dialog-body { display: grid; gap: 16px; padding: 20px 22px 22px; color: var(--app-text); }
.platform-connection { display: grid; gap: 11px; padding: 0; color: var(--app-text); }
.platform-connection__field { display: grid; gap: 7px; }
.platform-connection__field > label { font-size: 12.5px; font-weight: 600; color: var(--app-text); line-height: 1.3; }
.platform-key-input-wrap { position: relative; display: flex; align-items: center; }
.platform-key-input__icon { position: absolute; left: 12px; pointer-events: none; color: var(--app-text-muted); }
.platform-connection input { width: 100%; min-width: 0; height: 40px; border: 1px solid var(--app-border); border-radius: 10px; background: var(--app-surface); color: inherit; padding: 0 38px 0 36px; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 13px; transition: border-color .15s ease, box-shadow .15s ease, background-color .15s ease; }
.platform-connection input::placeholder { color: var(--app-text-muted); opacity: .75; }
.platform-connection input:hover:not(:disabled) { border-color: var(--app-border-strong, #cfd3df); }
.platform-connection input:focus-visible { outline: none; border-color: var(--app-accent); box-shadow: 0 0 0 3px color-mix(in srgb, var(--app-accent) 13%, transparent); }
.platform-key-input__toggle { position: absolute; right: 5px; display: grid; width: 30px; height: 30px; place-items: center; border: 0; border-radius: 7px; background: transparent; color: var(--app-text-muted); cursor: pointer; transition: color .15s ease, background-color .15s ease; }
.platform-key-input__toggle:hover:not(:disabled) { color: var(--app-accent); background: var(--app-accent-soft); }
.platform-connection-footer { display: flex; flex-wrap: wrap; align-items: center; justify-content: flex-end; gap: 10px; margin-top: 6px; padding-top: 14px; border-top: 1px solid var(--app-border); }
.platform-connection-help { margin: 0; color: var(--app-text-muted); font-size: 12px; line-height: 1.65; }
.platform-connection-link { display: inline-flex; align-items: center; gap: 2px; margin-left: 4px; white-space: nowrap; color: var(--app-accent); font-weight: 600; text-decoration: none; }
.platform-connection-link:hover { text-decoration: underline; text-underline-offset: 3px; }
.platform-connection-link:focus-visible { outline: 2px solid var(--app-accent); outline-offset: 2px; border-radius: 4px; }
.platform-connection-error { margin: 0; padding: 8px 11px; border-radius: 8px; background: color-mix(in srgb, var(--app-danger) 9%, var(--app-surface)); border: 1px solid color-mix(in srgb, var(--app-danger) 25%, transparent); color: var(--app-danger); font-size: 12px; line-height: 1.5; }

.model-settings-header span, .model-config-section > header > div > span { color: var(--app-accent, #686af0); font-size: 9px; font-weight: 750; letter-spacing: .16em; }
.model-settings-header h1 { margin: 0; color: var(--app-text, #252937); font-size: clamp(24px, 2.6vw, 32px); letter-spacing: -.03em; }
.model-settings-header p, .model-config-section > header p { margin: 0; color: var(--app-text-muted, #848a9a); font-size: 12px; line-height: 1.6; }

.model-source-banner { display: flex; align-items: center; justify-content: space-between; gap: 14px; margin-bottom: 16px; padding: 14px 16px; border: 1px solid var(--app-border); border-radius: 12px; background: var(--app-surface-muted); }
.model-source-banner.is-platform-ready { border-color: color-mix(in srgb, #10b981 30%, var(--app-border)); background: color-mix(in srgb, #10b981 6%, var(--app-surface)); }
.model-empty-state.is-platform-ready { border-style: solid; border-color: color-mix(in srgb, #10b981 26%, var(--app-border)); background: color-mix(in srgb, #10b981 4%, var(--app-surface)); }
.model-empty-state.is-platform-ready > span { color: #059669; background: rgb(16 185 129 / 12%); }
.model-source-copy strong { font-size: 13px; color: var(--app-text); }
.model-source-copy p { margin: 4px 0 0; font-size: 12px; color: var(--app-text-muted); }
.scope-badge { padding: 2px 8px; border-radius: 999px; font-size: 11px; font-weight: 600; }
.scope-badge.is-official { color: var(--app-accent); background: var(--app-accent-soft); }
.scope-badge.is-team { color: #059669; background: rgb(16 185 129 / 12%); }
.official-badge { display: inline-flex; align-items: center; gap: 6px; padding: 6px 10px; border-radius: 999px; color: var(--app-accent); background: var(--app-accent-soft); font-size: 12px; font-weight: 600; white-space: nowrap; }

.model-category-grid { display: grid; width: 100%; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 10px; margin: 0; }
.model-category-card { position: relative; display: grid; min-height: 98px; grid-template-columns: 38px minmax(0, 1fr); align-content: space-between; gap: 10px; padding: 14px 15px; overflow: hidden; border: 1px solid var(--app-border, #e6e8ef); border-radius: 13px; color: var(--app-text, #303442); background: var(--app-surface, #fff); cursor: pointer; text-align: left; box-shadow: 0 4px 14px rgb(37 41 57 / 3%); transition: border-color .16s ease, transform .16s ease, box-shadow .16s ease; }
.model-category-card:hover { border-color: var(--app-border-strong, #d6d9e5); box-shadow: 0 10px 24px rgb(37 41 57 / 6%); transform: translateY(-1px); }
.model-category-card.is-active { border-color: var(--app-accent, #5b5cf6); background: color-mix(in srgb, var(--app-accent, #5b5cf6) 4%, var(--app-surface, #fff)); box-shadow: 0 10px 24px rgb(91 92 246 / 10%); }
.category-copy { display: grid; gap: 2px; min-width: 0; }
.category-copy small { color: var(--app-text-muted, #989dac); font-size: 8px; font-weight: 750; letter-spacing: .14em; }
.category-copy strong { font-size: 13px; }
.category-copy p { margin: 1px 0 0; color: var(--app-text-secondary, #7d8393); font-size: 10px; line-height: 1.45; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
.category-status { display: inline-flex; grid-column: 1 / -1; align-items: center; gap: 6px; align-self: end; color: var(--app-text-muted, #8c91a0); font-size: 10px; }
.category-status em { font-style: normal; opacity: .75; }
.category-status i { width: 7px; height: 7px; border-radius: 50%; background: #d3d6de; }
.category-status i.is-ready { background: #43a77d; box-shadow: 0 0 0 3px rgb(67 167 125 / 16%); }

.model-config-section { width: 100%; margin: 26px 0 0; }
.model-config-section > header { display: flex; flex-wrap: wrap; align-items: flex-end; justify-content: space-between; gap: 12px 20px; margin-bottom: 14px; }
.model-config-section > header h2 { margin: 0; font-size: 18px; }

.grouped-config-workspace { display: grid; grid-template-columns: minmax(0, 1fr); gap: 16px; align-items: start; }
.grouped-config-workspace.has-sidebar { grid-template-columns: 268px minmax(0, 1fr); }

.group-sidebar { position: sticky; top: 16px; display: grid; gap: 5px; max-height: calc(100dvh - 36px); overflow-y: auto; scrollbar-width: thin; padding: 10px; border: 1px solid var(--app-border, #e5e7ee); border-radius: 14px; background: var(--app-surface-muted, #f8f9fc); }
.group-sidebar__header { display: flex; align-items: center; gap: 6px; padding: 4px 8px 8px; color: var(--app-text-muted, #848a9a); font-size: 11px; font-weight: 700; letter-spacing: .04em; border-bottom: 1px solid var(--app-border, #e5e7ee); margin-bottom: 2px; }
.group-nav-item { display: grid; gap: 4px; width: 100%; padding: 9px 10px; border: 1px solid transparent; border-radius: 10px; color: var(--app-text-secondary, #575d6e); background: transparent; cursor: pointer; text-align: left; transition: background-color .14s ease, border-color .14s ease, color .14s ease; }
.group-nav-item:hover { color: var(--app-text, #252937); background: var(--app-surface, #fff); border-color: var(--app-border, #e5e7ee); }
.group-nav-item.is-selected { color: var(--app-accent, #5b5cf6); background: var(--app-surface, #fff); border-color: var(--app-accent, #5b5cf6); box-shadow: 0 4px 12px rgb(91 92 246 / 8%); }
.group-nav-item__main { display: flex; align-items: center; justify-content: space-between; gap: 8px; min-width: 0; }
.group-nav-item__main strong { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: 12px; font-weight: 600; }
.group-nav-item__count { flex: 0 0 auto; padding: 1px 6px; border-radius: 999px; background: rgb(128 134 150 / 12%); color: var(--app-text-muted, #848a9a); font-size: 10px; font-weight: 600; }
.group-nav-item__count.is-on { color: #059669; background: rgb(16 185 129 / 14%); }
.group-nav-item__badges { display: flex; align-items: center; gap: 5px; }
.group-rate-chip { display: inline-flex; align-items: center; padding: 1px 7px; border-radius: 999px; color: var(--app-accent, #5b5cf6); background: var(--app-accent-soft, #eff0ff); font-size: 10px; font-weight: 600; }

.group-models-pane { display: grid; min-width: 0; gap: 12px; }
.matrix-toolbar { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 10px; padding: 10px 12px; border: 1px solid var(--app-border, #e5e7ee); border-radius: 12px; background: var(--app-surface-muted, #f8f9fc); }
.matrix-search { display: flex; flex: 1 1 260px; align-items: center; gap: 8px; min-height: 34px; padding: 0 11px; border: 1px solid var(--app-border, #e5e7ee); border-radius: 8px; background: var(--app-surface, #fff); color: var(--app-text-muted, #848a9a); }
.matrix-search:focus-within { border-color: var(--app-accent, #5b5cf6); box-shadow: 0 0 0 2px color-mix(in srgb, var(--app-accent, #5b5cf6) 12%, transparent); }
.matrix-search input { width: 100%; min-width: 0; border: 0; outline: 0; background: transparent; color: var(--app-text, #252937); font-size: 12px; }
.matrix-status-pills { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.matrix-pill { padding: 5px 10px; border: 1px solid var(--app-border, #e5e7ee); border-radius: 999px; background: var(--app-surface, #fff); color: var(--app-text-secondary, #575d6e); cursor: pointer; font-size: 11px; font-weight: 500; }
.matrix-pill:hover { border-color: var(--app-border-strong, #cfd3df); color: var(--app-text, #252937); }
.matrix-pill.is-active { border-color: var(--app-accent, #5b5cf6); color: var(--app-accent, #5b5cf6); background: var(--app-accent-soft, #eff0ff); font-weight: 600; }

.group-detail-banner { display: flex; align-items: flex-start; justify-content: space-between; gap: 16px; padding: 14px 16px; border: 1px solid color-mix(in srgb, var(--app-accent, #5b5cf6) 26%, var(--app-border, #e5e7ee)); border-radius: 13px; background: color-mix(in srgb, var(--app-accent, #5b5cf6) 4%, var(--app-surface, #fff)); }
.group-detail-banner__info { display: grid; gap: 6px; min-width: 0; }
.group-detail-banner__title { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.group-detail-banner__title h3 { margin: 0; font-size: 14px; color: var(--app-text, #252937); }
.group-detail-banner__stat { font-size: 11px; color: var(--app-text-muted, #848a9a); }
.group-detail-banner__desc { margin: 0; white-space: pre-line; color: var(--app-text-secondary, #575d6e); font-size: 11.5px; line-height: 1.65; }
.group-detail-banner__actions { display: flex; flex: 0 0 auto; align-items: center; gap: 8px; }

.model-config-list { display: grid; gap: 9px; }
.model-config-card { display: grid; min-height: 84px; grid-template-columns: 42px minmax(0, 1fr) auto; align-items: center; gap: 14px; padding: 13px 16px; border: 1px solid var(--app-border, #e5e7ee); border-radius: 13px; background: var(--app-surface, #fff); transition: border-color .15s ease, box-shadow .15s ease; }
.model-config-card.is-active { border-color: color-mix(in srgb, var(--app-accent, #5b5cf6) 35%, var(--app-border, #e5e7ee)); box-shadow: 0 6px 20px rgb(91 92 246 / 5%); }
.model-config-card.is-default { border-color: rgb(245 158 11 / 48%); box-shadow: 0 6px 20px rgb(245 158 11 / 8%); }
.config-main { display: grid; min-width: 0; gap: 4px; }
.config-title { display: flex; flex-wrap: wrap; align-items: center; gap: 7px; }
.config-title h3 { margin: 0; font-size: 13px; color: var(--app-text, #252937); }
.config-title > span:not(.scope-badge):not(.default-star-badge):not(.popularity-hot-badge):not(.group-pill-badge) { padding: 2px 7px; border-radius: 999px; color: var(--app-text-muted, #858a99); background: var(--app-surface-muted, #f0f1f4); font-size: 10px; }
.config-title > span.is-active { color: #167c58; background: rgb(16 185 129 / 14%); font-weight: 600; }
.default-star-badge { padding: 2px 8px; border-radius: 999px; color: #b45309; background: rgb(245 158 11 / 15%); font-size: 10px; font-weight: 700; }
.popularity-hot-badge { padding: 2px 8px; border-radius: 999px; font-size: 10px; font-weight: 700; white-space: nowrap; }
.popularity-hot-badge.is-hot { color: color-mix(in srgb, #ef4444 82%, var(--app-text, #252937)); background: rgb(239 68 68 / 14%); }
.popularity-hot-badge.is-popular { color: color-mix(in srgb, #0284c7 82%, var(--app-text, #252937)); background: rgb(14 165 233 / 14%); }
.popularity-hot-badge.is-recommended { color: var(--app-accent, #5b5cf6); background: var(--app-accent-soft, #eff0ff); }
.group-pill-badge { padding: 2px 8px; border-radius: 999px; color: var(--app-text-secondary, #575d6e); background: var(--app-surface-muted, #f1f3f8); border: 1px solid var(--app-border, #e5e7ee); font-size: 10px; font-weight: 500; }

.config-main > p { margin: 0; color: var(--app-accent, #777cf0); font-size: 10px; }
.config-metadata { display: flex; min-width: 0; flex-wrap: wrap; align-items: center; gap: 7px 14px; color: var(--app-text-muted, #8a8f9f); font-size: 11px; }
.config-metadata span { display: inline-flex; min-width: 0; align-items: center; gap: 5px; }
.config-metadata span:first-child { max-width: 300px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 11px; }
.price-summary-chip { padding: 1px 7px; border-radius: 6px; color: #047857; background: rgb(16 185 129 / 11%); font-weight: 600; font-size: 11px; }

.config-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 7px; }
.config-icon-actions { display: inline-flex; align-items: center; gap: 5px; }
.active-check { display: inline-flex; align-items: center; gap: 5px; color: #268964; font-size: 11px; font-weight: 500; }
.pin-default-btn { color: var(--app-text-secondary); }
.pin-default-btn:hover { color: #b45309; }

.model-filter-empty { display: grid; min-height: 180px; place-items: center; align-content: center; gap: 10px; border: 1px dashed var(--app-border, #e1e4eb); border-radius: 13px; color: var(--app-text-muted, #9095a4); font-size: 12px; }
.model-state, .model-empty-state { display: grid; min-height: 240px; place-items: center; align-content: center; gap: 8px; border: 1px dashed var(--app-border, #e1e4eb); border-radius: 14px; color: var(--app-text-muted, #9095a4); font-size: 12px; text-align: center; }
.model-empty-state > span { display: grid; width: 50px; height: 50px; margin-bottom: 4px; place-items: center; border-radius: 14px; color: var(--app-accent, #6b6def); background: var(--app-accent-soft, #eff0ff); }
.model-empty-state h3 { margin: 0; color: var(--app-text, #434858); font-size: 14px; }
.model-empty-state p { max-width: 360px; margin: 0 0 8px; color: var(--app-text-muted, #8d92a1); font-size: 11px; line-height: 1.6; }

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

@media (max-width: 960px) {
  .grouped-config-workspace.has-sidebar { grid-template-columns: 1fr; }
  .group-sidebar { position: static; max-height: 220px; }
  .model-category-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
@media (max-width: 620px) {
  .model-modal-backdrop { padding: 12px; }
  .model-modal { padding: 18px; max-height: calc(100dvh - 24px); gap: 18px; }
  .model-settings-page { padding: 24px 16px 56px; }
  .model-category-grid { grid-template-columns: 1fr; }
  .model-settings-header, .model-config-section > header, .group-detail-banner { align-items: stretch; flex-direction: column; }
  .model-config-section > header > .model-section-actions, .group-detail-banner__actions { justify-content: flex-start; }
  .model-config-card { grid-template-columns: 42px minmax(0, 1fr); }
  .config-actions { grid-column: 1 / -1; justify-content: flex-end; padding-top: 10px; border-top: 1px solid var(--app-border); }
  .model-form-grid { grid-template-columns: 1fr; }
  .model-form-grid label, .model-form-grid label.is-full { grid-column: 1; }
}
.one-click-auth-header-btn { border-color: rgb(16 185 129 / 38%); color: #047857; background: rgb(16 185 129 / 10%); }
.one-click-auth-header-btn:hover:not(:disabled) { border-color: rgb(16 185 129 / 58%); color: #065f46; background: rgb(16 185 129 / 16%); }
.platform-one-click-card { display: grid; gap: 14px; padding: 15px 16px; border: 1px solid color-mix(in srgb, var(--app-accent, #5b5cf6) 22%, var(--app-border, #e5e7ee)); border-radius: 13px; background: linear-gradient(180deg, color-mix(in srgb, var(--app-accent, #5b5cf6) 7%, var(--app-surface, #fff)) 0%, color-mix(in srgb, var(--app-accent, #5b5cf6) 2.5%, var(--app-surface, #fff)) 100%); }
.platform-one-click-card__head { display: grid; grid-template-columns: 36px minmax(0, 1fr); align-items: start; gap: 12px; }
.platform-one-click-card__icon { display: grid; width: 36px; height: 36px; place-items: center; border-radius: 10px; color: var(--app-accent, #5b5cf6); background: color-mix(in srgb, var(--app-accent, #5b5cf6) 13%, var(--app-surface, #fff)); box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--app-accent, #5b5cf6) 16%, transparent); }
.platform-one-click-card__copy { display: grid; gap: 5px; min-width: 0; }
.platform-one-click-card__title-row { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.platform-one-click-card__title-row strong { font-size: 13.5px; font-weight: 650; color: var(--app-text, #252937); line-height: 1.3; }
.platform-one-click-card__badge { display: inline-flex; align-items: center; padding: 2px 8px; border-radius: 999px; color: #047857; background: rgb(16 185 129 / 14%); font-size: 10.5px; font-weight: 650; line-height: 1.4; }
.platform-one-click-card__copy p { margin: 0; font-size: 12px; line-height: 1.55; color: var(--app-text-secondary, #575d6e); }
.platform-one-click-btn { min-height: 40px; border-radius: 10px; font-size: 13px; }
.platform-connect-divider { position: relative; display: flex; align-items: center; justify-content: center; margin: 2px 0; }
.platform-connect-divider::before { content: ""; position: absolute; inset-inline: 0; height: 1px; background: var(--app-border, #e5e7ee); }
.platform-connect-divider span { position: relative; padding: 0 12px; background: var(--el-dialog-bg-color, var(--app-surface, #fff)); color: var(--app-text-muted, #848a9a); font-size: 11.5px; }
.enhancement-resolution-options{display:flex;gap:16px;flex-wrap:wrap;margin:12px 0}.enhancement-resolution-options label{display:flex;gap:6px;align-items:center}.enhancement-resolution-options input{width:auto;min-height:auto}
.model-form-grid.reasoning-controls { grid-template-columns: repeat(2, minmax(0, 1fr)); }
.model-form-grid.reasoning-controls > label { grid-column: auto; }
@media (max-width: 600px) { .model-form-grid.reasoning-controls { grid-template-columns: minmax(0, 1fr); } }
.local-override-chip { padding: 1px 7px; border-radius: 6px; color: var(--app-accent, #5b5cf6); background: var(--app-accent-soft, #eff0ff); font-weight: 600; font-size: 10.5px; }
.synced-baseline-banner { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 12px; padding: 12px 15px; border: 1px solid color-mix(in srgb, var(--app-accent, #5b5cf6) 24%, var(--app-border, #e5e7ee)); border-radius: 12px; background: color-mix(in srgb, var(--app-accent, #5b5cf6) 4.5%, var(--app-surface, #fff)); }
.synced-baseline-banner__info { display: grid; gap: 4px; min-width: 0; }
.synced-baseline-banner__title { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.synced-baseline-banner__title strong { font-size: 13px; color: var(--app-text); }
.synced-baseline-banner__slug { padding: 1px 6px; border-radius: 5px; background: var(--app-surface-muted); color: var(--app-text-secondary); font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 11px; }
.synced-baseline-banner__status { padding: 2px 8px; border-radius: 999px; background: rgb(128 134 150 / 13%); color: var(--app-text-secondary); font-size: 10.5px; font-weight: 600; }
.synced-baseline-banner__status.is-custom { background: var(--app-accent-soft); color: var(--app-accent); }
.synced-baseline-banner__info p { margin: 0; font-size: 11.5px; color: var(--app-text-muted); line-height: 1.5; }
.pricing-editor__head { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 10px; }
.pricing-mode-bar { display: inline-flex; align-items: center; gap: 4px; padding: 3px; border-radius: 9px; border: 1px solid var(--app-border); background: var(--app-surface); }
.pricing-mode-pill { height: 26px; padding: 0 10px; border: 0; border-radius: 7px; background: transparent; color: var(--app-text-secondary); font-size: 11px; font-weight: 600; cursor: pointer; transition: all .14s ease; display: inline-flex; align-items: center; }
.pricing-mode-pill:hover { color: var(--app-text); }
.pricing-mode-pill.is-active { background: var(--app-accent-soft); color: var(--app-accent); }
.pricing-Quick-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }
.pricing-add-tier-btn { height: 26px; padding: 0 9px; border: 1px dashed var(--app-border-strong, #cfd3df); border-radius: 7px; background: var(--app-surface); color: var(--app-text-secondary); font-size: 11px; font-weight: 600; cursor: pointer; }
.pricing-add-tier-btn:hover { border-color: var(--app-accent); color: var(--app-accent); }
.pricing-sub-adder { padding-top: 8px; border-top: 1px dashed var(--app-border); }
.pricing-enable-sub-btn { padding: 5px 10px; border: 1px dashed color-mix(in srgb, var(--app-accent) 45%, var(--app-border)); border-radius: 8px; background: var(--app-surface); color: var(--app-accent); font-size: 11px; font-weight: 600; cursor: pointer; }
.pricing-enable-sub-btn:hover { background: var(--app-accent-soft); }
.pricing-sub-toggle-btn { padding: 2px 8px; border: 1px solid var(--app-border); border-radius: 6px; background: var(--app-surface); color: var(--app-text-muted); font-size: 10.5px; cursor: pointer; }
.pricing-sub-toggle-btn:hover { color: var(--app-text); border-color: var(--app-border-strong, #cfd3df); }
.model-config-section > header > .model-section-actions { display: flex; flex-wrap: wrap; align-items: center; justify-content: flex-end; gap: 8px; }
.batch-discount-form { display: grid; gap: 14px; padding: 18px 22px 22px; color: var(--app-text); }
.batch-discount-field { display: grid; gap: 8px; font-size: 12px; font-weight: 600; color: var(--app-text); }
.batch-discount-field input { width: 100%; min-width: 0; height: 40px; padding: 0 12px; border: 1px solid var(--app-border); border-radius: 10px; background: var(--app-surface); color: var(--app-text); font: inherit; font-weight: 500; transition: border-color .15s ease, box-shadow .15s ease; }
.batch-discount-field input:focus-visible { outline: none; border-color: var(--app-accent); box-shadow: 0 0 0 3px color-mix(in srgb, var(--app-accent) 14%, transparent); }
.batch-discount-scopes { display: grid; gap: 8px; }
.batch-discount-scope-btn { display: grid; gap: 2px; padding: 10px 12px; border: 1px solid var(--app-border); border-radius: 10px; background: var(--app-surface-muted); color: var(--app-text); text-align: left; cursor: pointer; font: inherit; transition: border-color .15s ease, background-color .15s ease; }
.batch-discount-scope-btn strong { font-size: 12.5px; font-weight: 650; }
.batch-discount-scope-btn small { font-size: 11px; font-weight: 450; color: var(--app-text-muted); }
.batch-discount-scope-btn:hover:not(:disabled) { border-color: var(--app-accent); }
.batch-discount-scope-btn.is-active { border-color: var(--app-accent); background: var(--app-accent-soft); }
.batch-discount-scope-btn.is-active strong { color: var(--app-accent); }
.batch-discount-presets { display: flex; flex-wrap: wrap; gap: 6px; }
.batch-discount-preset-btn { height: 28px; padding: 0 10px; border: 1px solid var(--app-border); border-radius: 999px; background: var(--app-surface-muted); color: var(--app-text-secondary); font: inherit; font-size: 11.5px; font-weight: 600; cursor: pointer; transition: border-color .14s ease, color .14s ease, background-color .14s ease; }
.batch-discount-preset-btn:hover:not(:disabled) { border-color: var(--app-accent); color: var(--app-accent); }
.batch-discount-preset-btn.is-active { border-color: var(--app-accent); color: var(--app-accent); background: var(--app-accent-soft); }
.batch-discount-hint { margin: 0; font-size: 11.5px; line-height: 1.55; color: var(--app-text-muted); }
</style>
