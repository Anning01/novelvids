<script setup lang="ts">
import AgentRecoveryDetails from './AgentRecoveryDetails.vue'
import AgentPlanDetails from './AgentPlanDetails.vue'
import { tr } from '@/i18n'
import AppSelect from '@/components/AppSelect.vue'

import AgentUsageDetails from './AgentUsageDetails.vue'
import { computed, nextTick, onBeforeUnmount, onMounted, ref, useTemplateRef, watch } from 'vue'
import { useRouter } from 'vue-router'
import { BubbleList } from 'vue-element-plus-x'
import type { BubbleListInstance } from 'vue-element-plus-x/types/BubbleList'
import { Bot, RefreshCw, X, BookOpenText, ChevronsUpDown, Blocks, Globe, Eye, FileText, LoaderCircle } from 'lucide-vue-next'
import { api } from '@/api'
import type { VideoGenerationOptions } from '@/types'
import AppButton from '@/components/AppButton.vue'
import { useAssistantBranding } from '@/features/system/siteSettingsStore'
import { notice } from '@/shared/notice'
import { useCreationAgentStore } from './store'
import { agentApi } from './api'
import PromptChangeCard from './PromptChangeCard.vue'
import AgentMediaReceiptCard from './AgentMediaReceiptCard.vue'
import AgentQueryResults from './AgentQueryResults.vue'
import AgentComposer from './AgentComposer.vue'
import AgentConversationMenu from './AgentConversationMenu.vue'
import AgentTargetPicker from './AgentTargetPicker.vue'
import AgentSkillLibraryModal from './AgentSkillLibraryModal.vue'
import { skillsApi, type CreativeSkill, type TextTask } from './skillsApi'
import AgentSetupState from './AgentSetupState.vue'
import AgentDisclosure from './AgentDisclosure.vue'
import AgentActivity from './AgentActivity.vue'
import AgentRunActivity from './AgentRunActivity.vue'
import { productionTimeline } from './productionTimeline'
import { targetKey, useCreationAgentWorkspace, type AgentTargetOption } from './workspace'
import type { AgentAttachment, AgentChange, AgentChangeItem, AgentMessage, AgentQueryItem, AgentTarget, ProductionReceipt, PromptTargetStatus } from './types'

const props = defineProps<{ projectId: number; chapterId: number; selectedTargets?: AgentTarget[]; workflow?: boolean; floating?: boolean; chapterLabel?: string; suspended?: boolean; phase?: 'script' | 'settings' | 'storyboard' | 'video'; initialConversationId?: number; initialUserText?: string; videoDefaults?: VideoGenerationOptions & { model_config_id: number } }>()
const emit = defineEmits<{ close: []; changed: [changes: AgentChange[]]; reviewTarget: [target: HTMLElement | null] }>()
const reviewTarget = useTemplateRef<HTMLElement>('reviewTarget')
watch(reviewTarget, target => emit('reviewTarget', target), { flush: 'post' })
const store = useCreationAgentStore()
const router = useRouter()
const workspace = useCreationAgentWorkspace()
workspace.enterProject(props.projectId)
const composer = ref<InstanceType<typeof AgentComposer> | null>(null)
const messageList = ref<BubbleListInstance | null>(null)
const listPinnedToBottom = ref(true)

function followStreamToBottom() {
  if (listPinnedToBottom.value) messageList.value?.scrollToBottom(false)
}
function onListScrollStateChange(state: string) {
  listPinnedToBottom.value = state === 'AT_BOTTOM'
}
const { hasCustomLogo, assistantLogoUrl, handleLogoError } = useAssistantBranding()
const modelId = computed({ get: () => workspace.modelId || String(store.capabilities?.models[0]?.id ?? ''), set: value => { workspace.modelId = value } })
const draftKey = computed(() => store.conversationId ? `conversation:${store.conversationId}` : 'new')
const draft = computed({ get: () => workspace.drafts[draftKey.value] ?? '', set: value => { workspace.drafts[draftKey.value] = value } })
const selected = computed({
  get: () => workspace.selection.map(option => targetKey(option.target)),
  set: keys => workspace.select(keys.flatMap(key => {
    const option = allOptions.value.find(item => item.key === key)
    return option ? [option] : []
  })),
})
const options = ref<(AgentTargetOption & { key: string })[]>([])
const pickerOpen = ref(false)
const writeScope = ref<'chapter' | 'project' | 'read_only'>('chapter')

const effectiveWriteScope = computed(() => !props.chapterId && writeScope.value === 'chapter' ? 'project' : writeScope.value)
const ALL_SKILL_TASKS: TextTask[] = ['story', 'screenplay', 'assets', 'storyboard', 'image', 'video']
const skillTask = computed<TextTask | null>(() =>
  props.phase === 'storyboard'
    ? 'storyboard'
    : props.phase === 'script'
      ? 'screenplay'
      : props.phase === 'settings'
        ? 'assets'
        : props.phase === 'video'
          ? 'video'
          : null)
const userSelectedSkill = ref<CreativeSkill | null>(null)
const userSelectedSkillId = computed<number | undefined>(() => userSelectedSkill.value?.id)
const skillModalOpen = ref(false)
const availableSlashSkills = ref<CreativeSkill[]>([])

interface DraftAttachmentItem {
  id: string
  kind: 'document' | 'image'
  name: string
  status: 'uploading' | 'ready' | 'error'
  url?: string
  key?: string | null
  mimeType?: string | null
  previewUrl?: string
}

const DOCUMENT_EXTENSIONS = new Set(['.txt', '.md', '.docx', '.pdf'])
const IMAGE_EXTENSIONS = new Set(['.png', '.jpg', '.jpeg', '.webp'])
const MAX_ATTACHMENTS_PER_TURN = 20
const MAX_IMAGE_UPLOAD_BYTES = 30 * 1024 * 1024
const MAX_DOC_UPLOAD_BYTES = 50 * 1024 * 1024
let attachmentSeq = 0

const pendingAttachments = ref<DraftAttachmentItem[]>([])
const uploadingAttachments = computed(() => pendingAttachments.value.some(item => item.status === 'uploading'))
const readyAttachments = computed<AgentAttachment[]>(() =>
  pendingAttachments.value
    .filter(item => item.status === 'ready' && Boolean(item.url))
    .map(item => ({
      kind: item.kind,
      name: item.name,
      url: item.url!,
      ...(item.key ? { key: item.key } : {}),
      ...(item.mimeType ? { mime_type: item.mimeType } : {}),
    })),
)

function fileExtension(filename: string): string {
  const dot = filename.lastIndexOf('.')
  return dot >= 0 ? filename.slice(dot).toLowerCase() : ''
}

function releaseAttachmentPreview(item: DraftAttachmentItem) {
  if (item.previewUrl && typeof URL !== 'undefined' && typeof URL.revokeObjectURL === 'function') {
    URL.revokeObjectURL(item.previewUrl)
  }
}

function clearPendingAttachments() {
  pendingAttachments.value.forEach(releaseAttachmentPreview)
  pendingAttachments.value = []
}

function removePendingAttachment(id: string) {
  if (store.busy || store.submitting) return
  const idx = pendingAttachments.value.findIndex(item => item.id === id)
  if (idx >= 0) {
    releaseAttachmentPreview(pendingAttachments.value[idx]!)
    pendingAttachments.value.splice(idx, 1)
  }
}

async function handleUploadFiles(files: File[]) {
  if (!writable.value || store.busy || store.submitting || props.suspended) return
  for (const file of files) {
    if (pendingAttachments.value.length >= MAX_ATTACHMENTS_PER_TURN) {
      notice.info(tr('单次最多上传 {p0} 个附件', { p0: MAX_ATTACHMENTS_PER_TURN }))
      break
    }
    const ext = fileExtension(file.name)
    const isImage = IMAGE_EXTENSIONS.has(ext) || file.type.startsWith('image/')
    const isDoc = !isImage && DOCUMENT_EXTENSIONS.has(ext)
    if (!isImage && !isDoc) {
      notice.error(tr('暂不支持该文件格式：{p0}（支持 TXT、MD、DOCX、PDF、PNG、JPG、WEBP）', { p0: file.name }))
      continue
    }
    const maxBytes = isImage ? MAX_IMAGE_UPLOAD_BYTES : MAX_DOC_UPLOAD_BYTES
    if (file.size > maxBytes) {
      notice.error(tr('文件 {p0} 超过大小上限（{p1}MB）', { p0: file.name, p1: Math.round(maxBytes / 1024 / 1024) }))
      continue
    }
    const id = `att-${++attachmentSeq}`
    const previewUrl = isImage && typeof URL !== 'undefined' && typeof URL.createObjectURL === 'function'
      ? URL.createObjectURL(file)
      : undefined
    pendingAttachments.value.push({
      id,
      kind: isImage ? 'image' : 'document',
      name: file.name || (isImage ? 'reference.png' : 'document.txt'),
      status: 'uploading',
      mimeType: file.type || null,
      previewUrl,
    })
    void (async () => {
      try {
        const uploaded = await api.upload(file)
        const target = pendingAttachments.value.find(entry => entry.id === id)
        if (!target) return
        const resolvedUrl = uploaded.url || uploaded.file_path || ''
        if (!resolvedUrl) throw new Error(tr('上传未返回有效文件地址'))
        target.url = resolvedUrl
        target.key = uploaded.key ?? null
        target.status = 'ready'
      } catch (err) {
        const idx = pendingAttachments.value.findIndex(entry => entry.id === id)
        if (idx >= 0) {
          releaseAttachmentPreview(pendingAttachments.value[idx]!)
          pendingAttachments.value.splice(idx, 1)
        }
        notice.error(err instanceof Error ? err.message : tr('上传 {p0} 失败，请重试', { p0: file.name }))
      }
    })()
  }
  void nextTick(() => composer.value?.focus())
}

async function loadAvailableSlashSkills() {
  const canWrite = Boolean(store.capabilities?.enabled && store.capabilities.can_write)
  if (!canWrite) {
    availableSlashSkills.value = []
    return
  }
  const preferred = skillTask.value
  const orderedTasks: TextTask[] = preferred
    ? [preferred, ...ALL_SKILL_TASKS.filter(t => t !== preferred)]
    : ALL_SKILL_TASKS
  try {
    const settled = await Promise.allSettled(orderedTasks.map(task => skillsApi.list(task)))
    const collected: CreativeSkill[] = []
    for (const res of settled) {
      if (res.status === 'fulfilled') {
        collected.push(...res.value.data.items.filter(item => item.is_active))
      }
    }
    availableSlashSkills.value = collected
  } catch {
    availableSlashSkills.value = []
  }
}

watch(() => [skillTask.value, Boolean(store.capabilities?.enabled && store.capabilities.can_write)] as const, () => {
  userSelectedSkill.value = null
  void loadAvailableSlashSkills()
}, { immediate: true })

function onSkillModalSelect(payload: { skill: CreativeSkill; task: TextTask }) {
  userSelectedSkill.value = payload.skill
  skillModalOpen.value = false
}

function onSlashSkillSelect(skill: CreativeSkill) {
  userSelectedSkill.value = skill
}

function clearPinnedSkill() {
  userSelectedSkill.value = null
}

function changeWriteScope(next: string) {
  if (next === writeScope.value) return
  writeScope.value = next as typeof writeScope.value
  if (next !== 'read_only') workspace.select([])
}
const catalogLoading = ref(false)
const catalogPage = ref(1)
const hasMoreAssets = ref(false)
const hasMoreScenes = ref(false)
const operationBusy = ref(false)
const pendingConstraints = ref<Record<string, PromptTargetStatus['pending_constraints']>>({})
const statusError = ref('')
const messageExpansion = ref<Record<number, boolean>>({})
const statusOpen = ref(false)
const pendingCount = computed(() => allOptions.value.filter(option => pendingConstraints.value[option.key]?.length).length)
let catalogEpoch = 0
let statusEpoch = 0
const writable = computed(() => store.capabilities?.enabled && store.capabilities.can_write)
const ready = computed(() => writable.value && Boolean(store.capabilities?.models.length))
const failedRequest = computed(() => store.currentRun?.status === 4
  ? store.messages.find(message => message.role === 'user' && message.task_id === store.currentRun?.task_id)?.content : undefined)
const targets = computed(() => workspace.selection.map(option => option.target))
const focusTargets = computed<AgentTarget[]>(() => targets.value.length ? [] : (props.selectedTargets ?? []))
const focusOptions = computed<AgentTargetOption[]>(() => focusTargets.value.map(target => options.value.find(option => option.key === targetKey(target))
  ?? { target, label: target.kind === 'scene' ? tr('当前分镜') : tr('当前图片设定') }))
const allOptions = computed(() => [...new Map([
  ...workspace.selection.map(option => ({ ...option, key: targetKey(option.target) })), ...options.value,
].map(option => [option.key, option])).values()])
const suggestions = computed(() => {
  const hasVisualFocus = [...workspace.selection, ...focusOptions.value].some(option => Boolean(option.imageUrl))
  if (hasVisualFocus) {
    return [
      tr('基于当前图片调整服饰与光线细节，保持人物五官一致。'),
      tr('光线更柔和，保留人物外貌和服装。'),
    ]
  }
  return (targets.value.length || focusTargets.value.length)
    ? [
        tr('光线更柔和，保留人物外貌和服装。'),
        tr('画面更有电影感，每个分镜独立完整描述。'),
      ]
    : [
        tr('先聊聊这个故事适合怎样的画面风格。'),
        tr('帮我梳理人物与场景需要保持一致的设定。'),
      ]
})
const welcomeHint = computed(() => targets.value.length ? tr('已指定操作对象，直接说出你希望的变化。')
  : tr('可以查找设定、新增分镜或调整画面。直接描述要求，助手会在当前范围内找到对象。'))

function selectSuggestion(text: string) { draft.value = text; void nextTick(() => composer.value?.focus()) }
function removeTarget(option: AgentTargetOption) {
  if (!store.busy) workspace.select(workspace.selection.filter(item => targetKey(item.target) !== targetKey(option.target)))
}
const productionLabel = (operation: string) => tr(({ story: '项目分析', screenplay: '剧本改编', assets: '资产提取', image: '图片生成', storyboard: '分镜生成', blocking_maps: '空间定位图', storyboard_sheet: '生成线稿故事版', storyboard_sheet_edit: '修改线稿故事版', video: '视频生成', remake: '视频重制', compose: '章节合成', prepare_export: '准备当前原片', enhance_export: '增强到1080p', story_memory_analyze: '分析故事记忆候选', story_memory_review: '审核故事记忆候选', story_memory_repair: '按审核意见补全', story_memory_recheck: '顺序复核故事记忆' } as Record<string, string>)[operation] || operation)
function singleProductionResult(message: { role: string; content: string; production?: ProductionReceipt[] }): ProductionReceipt | undefined {
  const receipt = message.production?.length === 1 ? message.production[0] : undefined
  return message.role === 'assistant' && ['', '已完成', 'Completed', '任务未完成', 'Task failed', '后续步骤已停止', 'Further steps stopped', '处理中', 'Processing'].includes(message.content.trim()) ? receipt : undefined
}
const visibleMessages = computed<AgentMessage[]>(() => {
  const run = store.currentRun
  if (!run?.production?.some(receipt => receipt.task_id === run.task_id && receipt.operation === 'story_memory_recheck')
    || store.messages.some(message => message.role === 'assistant' && message.task_id === run.task_id)) return store.messages
  // A long review can outlast the visible history page. Keep the selected run reachable.
  return [...store.messages, { ...run, id: -1, role: 'assistant', created_at: run.started_at ?? '' }]
})
const bubbles = computed(() => productionTimeline(visibleMessages.value).map(message => props.initialUserText && store.conversationId === props.initialConversationId
  && message.id === store.messages.find(item => item.role === 'user')?.id ? { ...message, content: props.initialUserText } : message).filter(message => message.role === 'user' ||
  message.content || message.query_results?.length || message.changes.length || message.activity?.length || message.production?.length || message.started_at || [1, 2, 4, 5, 6].includes(message.status),
).map(message => ({ ...message,
  activityStatus: message.production?.some(receipt => [1, 2, 6].includes(receipt.status)) ? 2 : message.status,
  storyReview: message.production?.find(receipt => receipt.operation === 'story_memory_recheck' && receipt.task_id === message.task_id),
  snapshotUnavailable: store.unavailableSnapshots.has(message.task_id),
  singleProductionResult: singleProductionResult(message),
  paragraphs: singleProductionResult(message) ? [] : message.content.split(/\n\s*\n/).filter(Boolean),
  noStyle: message.role === 'assistant',
  preview: message.content.replace(/\s+/g, ' ').slice(0, 90) || (message.attachments?.length ? tr('{p0} 个附件', { p0: message.attachments.length }) : message.changes.length ? tr('{p0} 条修改记录', { p0: message.changes.length }) : message.status === 4 ? tr('本轮未完成') : tr('查询与处理记录')),
  placement: message.role === 'user' ? 'end' as const : 'start' as const,
  variant: message.role === 'user' ? 'filled' as const : 'borderless' as const,
  maxWidth: '100%', loading: false,
})))
const VISUAL_MEDIA_OPS = new Set(['image', 'storyboard_sheet', 'storyboard_sheet_edit', 'video'])

function isVisualMediaCard(receipt: ProductionReceipt, isSingleResult: boolean): boolean {
  const hasMediaUrls = Boolean(receipt.input_images?.length || receipt.output_images?.length || receipt.output_video)
  if (isSingleResult) return hasMediaUrls
  return hasMediaUrls || VISUAL_MEDIA_OPS.has(receipt.operation)
}

const messageIsOpen = (message: { id: number; role: string }) => messageExpansion.value[message.id] ?? true
const allCollapsed = computed(() => bubbles.value.length > 0 && bubbles.value.every(message => !messageIsOpen(message)))
function toggleMessage(id: number, open: boolean) {
  messageExpansion.value[id] = open
}
function toggleAllMessages() {
  const open = allCollapsed.value
  messageExpansion.value = Object.fromEntries(bubbles.value.map(message => [message.id, open]))
}
const currentProductionActive = computed(() => bubbles.value.some(message => message.task_id === store.currentRun?.task_id && message.status === 3 && message.activityStatus === 2))
const statusLabel = computed(() => store.error ? store.busy ? tr('连接中断 · 正在恢复状态') : tr('本轮未完成 · 查看原因') : currentProductionActive.value ? tr('处理中') : store.statusText || tr('创作上下文'))
watch(() => store.error, error => { if (error) statusOpen.value = true })
watch(() => store.conversationId, () => { messageExpansion.value = {}; statusOpen.value = false; listPinnedToBottom.value = true })
watch(
  () => store.busy ? store.messages[store.messages.length - 1]?.content : undefined,
  (text, prev) => {
    if (text && text !== prev) void nextTick(followStreamToBottom)
  },
)

async function loadTargets(more = false) {
  const epoch = ++catalogEpoch
  if (!more) { statusEpoch += 1; pendingConstraints.value = {}; statusError.value = ''; options.value = [] }
  catalogLoading.value = true
  const page = more ? catalogPage.value + 1 : 1
  try {
    const [assets, scenes] = await Promise.all([
      !more || hasMoreAssets.value ? api.assets(props.projectId, page, 50, props.chapterId || undefined) : Promise.resolve(null),
      props.chapterId && (!more || hasMoreScenes.value) ? api.scenes(props.chapterId, page) : Promise.resolve(null),
    ])
    if (epoch !== catalogEpoch) return
    const assetOptions = (assets?.data.items ?? []).flatMap(asset => [
      { key: `asset:${asset.id}`, target: { kind: 'asset' as const, id: asset.id }, label: asset.canonical_name, assetType: asset.asset_type, imageUrl: asset.main_image || null },
      ...(asset.variants ?? []).map(variant => ({ key: `variant:${variant.id}`, target: { kind: 'variant' as const, id: variant.id }, label: `${asset.canonical_name} · ${variant.name}`, assetType: asset.asset_type, imageUrl: variant.images?.[0] || asset.main_image || null })),
    ])
    const addedOptions = [
      ...(scenes?.data.items ?? []).map(scene => {
        const sheet = (scene.metadata as { storyboard_sheet?: { image_url?: string } } | undefined)?.storyboard_sheet
        return { key: `scene:${scene.id}`, target: { kind: 'scene' as const, id: scene.id }, label: tr('分镜 {p0} · {p1}', { p0: scene.sequence, p1: scene.description || tr('未命名') }), imageUrl: sheet?.image_url || null }
      }), ...assetOptions,
    ]
    options.value = more ? [...options.value, ...addedOptions] : addedOptions
    catalogPage.value = page
    hasMoreAssets.value = page < (assets?.data.pagination.pages ?? 0)
    hasMoreScenes.value = page < (scenes?.data.pagination.pages ?? 0)
    await refreshTargetStatus()
  } catch (error) { notice.error(error instanceof Error ? error.message : tr('无法加载当前对象')) }
  finally { if (epoch === catalogEpoch) catalogLoading.value = false }
}

async function refreshTargetStatus() {
  const epoch = ++statusEpoch
  const projectId = props.projectId
  const chapterId = props.chapterId
  const currentTargets = allOptions.value.map(option => option.target)
  if (!currentTargets.length) { pendingConstraints.value = {}; return }
  const batches = []
  for (let index = 0; index < currentTargets.length; index += 100) batches.push(currentTargets.slice(index, index + 100))
  try {
    const responses = await Promise.all(batches.map(batch => agentApi.promptStatus(projectId, chapterId, batch)))
    if (epoch !== statusEpoch) return
    pendingConstraints.value = Object.fromEntries(responses.flatMap(response => response.data).map(status => [`${status.kind}:${status.id}`, status.pending_constraints]))
    statusError.value = ''
  } catch {
    if (epoch === statusEpoch) statusError.value = tr('暂时无法检查新约束，请稍后重新打开对象列表。')
  }
}

watch(() => [props.projectId, props.initialConversationId, workspace.productionRun] as const, async ([id, conversationId, run], previous) => {
  if (!run && previous?.[2] && previous[0] === id && previous[1] === conversationId) return
  workspace.enterProject(id)
  if (run && workspace.productionRun === run) {
    workspace.productionRun = undefined
    await store.open(id, run)
    return
  }
  await store.open(id)
  if (props.projectId === id && props.initialConversationId === conversationId && conversationId && store.conversationId !== conversationId) {
    await store.selectConversation(conversationId)
  }
}, { immediate: true })
watch(() => [props.projectId, props.chapterId], () => {
  workspace.enterChapter(props.chapterId)
  void loadTargets()
}, { immediate: true })
watch(() => store.capabilities?.models, models => {
  if (workspace.modelId && !models?.some(model => String(model.id) === workspace.modelId)) workspace.modelId = ''
})
watch(() => [ready.value, store.loading], () => {
  if (ready.value && !store.loading) void nextTick(() => { messageList.value?.scrollToBottom(false) })
})
watch(() => workspace.focusRevision, () => { pickerOpen.value = false; void refreshTargetStatus(); void nextTick(() => composer.value?.focus()) })
watch(() => store.conversationId, (id, previous) => {
  if (id && !previous && store.submitting && workspace.drafts.new) {
    workspace.drafts[`conversation:${id}`] = workspace.drafts.new
    workspace.drafts.new = ''
  }
})
watch(() => store.changesRevision, () => {
  const removed = new Set(store.latestChanges.flatMap(change => change.changes.filter(item =>
    change.reverted_at ? item.operation === 'create' : item.operation === 'delete').map(item => `${item.kind}:${item.target_id}`)))
  if (removed.size) workspace.select(workspace.selection.filter(option => !removed.has(targetKey(option.target))))
  emit('changed', store.latestChanges)
  void loadTargets()
})
watch(() => [store.busy, store.changesRevision], () => { if (!store.busy) void refreshTargetStatus() })
watch(pickerOpen, open => { if (open) void refreshTargetStatus() })

async function send(text: string) {
  const attachments = readyAttachments.value
  const trimmed = text.trim()
  if ((!trimmed && !attachments.length) || uploadingAttachments.value || !ready.value || store.busy || props.suspended) return
  const effectiveMessage = trimmed || (
    attachments.every(att => att.kind === 'image')
      ? tr('请查看我上传的参考图片。')
      : tr('请查看并处理我上传的文档。')
  )
  const key = draftKey.value
  const scope = writeScope.value === 'read_only' ? 'read_only' : targets.value.length ? 'selected' : effectiveWriteScope.value
  // For a chapter retry, the server can reuse the previous extraction model unless the user picked one.
  const requestedModel = scope === 'chapter' ? workspace.modelId : modelId.value
  const chosenSkill = userSelectedSkill.value
  if (await store.send({
    message: effectiveMessage,
    chapter_id: props.chapterId || null,
    model_config_id: Number(requestedModel) || null,
    ...(chosenSkill ? { skill_id: chosenSkill.id, skill_task: chosenSkill.task } : {}),
    targets: targets.value,
    ...(focusTargets.value.length ? { focus_targets: focusTargets.value } : {}),
    ...(attachments.length ? { attachments } : {}),
    ...(props.phase ? { workspace_context: { phase: props.phase } } : {}),
    write_scope: scope,
  })) {
    userSelectedSkill.value = null
    clearPendingAttachments()
    workspace.drafts[key] = ''
    // The first accepted request creates a conversation with its own draft slot.
    workspace.drafts[draftKey.value] = ''
    await nextTick()
    messageList.value?.scrollToBottom(false)
  }
}

async function confirmProduction(pending: import('./types').PendingProduction) {
  if (props.suspended) return
  if (pending.plan_confirmation) {
    await store.send({ request_id: pending.confirmation_request_id, message: pending.message,
      chapter_id: pending.chapter_id, targets: [], write_scope: pending.write_scope,
      model_config_id: pending.model_config_id, plan_confirmation: pending.plan_confirmation })
    return
  }
  const productionIntents = pending.intents.map(intent => {
    if (intent.operation !== 'video' || !props.videoDefaults ||
      (intent.media_model_config_id && intent.media_model_config_id !== props.videoDefaults.model_config_id)) return intent
    const { model_config_id, ...options } = props.videoDefaults
    const overrides = Object.fromEntries(Object.entries(intent.video_options ?? {}).filter(([key, value]) =>
      value != null && !(key === 'reference_media' && Array.isArray(value) && !value.length)))
    return {
      ...intent,
      media_model_config_id: intent.media_model_config_id ?? model_config_id,
      video_options: { ...options, ...overrides },
    }
  })
  await store.send({ request_id: pending.confirmation_request_id, message: pending.message,
    chapter_id: pending.chapter_id, targets: pending.targets, write_scope: pending.write_scope,
    model_config_id: pending.model_config_id, production_intents: productionIntents })
}

async function operation(action: () => Promise<unknown>) {
  operationBusy.value = true
  try { await action() } catch (error) { notice.error(error instanceof Error ? error.message : tr('操作失败')) }
  finally { operationBusy.value = false }
}

async function newConversation() {
  await operation(async () => {
    await store.newConversation()
    await nextTick()
    composer.value?.focus()
  })
}

function editFailedRequest() {
  if (failedRequest.value) selectSuggestion(failedRequest.value)
}

function close() {
  emit('close')
}

async function locate(target: AgentChangeItem) {
  if (target.kind === 'project') {
    await router.push({ path: `/create/short-drama/agent/${props.projectId}` })
  } else if (target.kind === 'chapter') {
    await router.push({path: `/create/short-drama/agent/${props.projectId}`, query: {chapter: target.target_id}})
  } else if (target.kind === 'scene') {
    const scene = (await api.scene(target.target_id)).data
    await router.push({ path: `/create/short-drama/storyboard/${props.projectId}`, query: { chapter: scene.chapter_id, scene: scene.id } })
  } else {
    const assetId = target.kind === 'variant' ? target.asset_id : target.target_id
    if (!assetId) throw new Error(tr('这条历史记录缺少所属资产信息，请从设定页选择对应形象。'))
    await router.push({ path: `/create/short-drama/manual/${props.projectId}`, query: { chapter: props.chapterId || undefined, asset: assetId, variant: target.kind === 'variant' ? target.target_id : undefined } })
  }
}

async function locateQuery(target: AgentQueryItem) {
  if (target.kind === 'chapter') {
    await router.push({ path: `/create/short-drama/storyboard/${props.projectId}`, query: { chapter: target.id } })
    return
  }
  await locate({ kind: target.kind, target_id: target.id, asset_id: target.asset_id, chapter_id: target.chapter_id,
    target_label: target.name, before: {}, after: {}, after_version: '' })
}

async function locateReceipt(receipt: ProductionReceipt) {
  if (receipt.target_kind && receipt.target_id) {
    if (receipt.target_kind === 'chapter') {
      await router.push({ path: `/create/short-drama/storyboard/${props.projectId}`, query: { chapter: receipt.target_id } })
      return
    }
    await locate({
      kind: receipt.target_kind,
      target_id: receipt.target_id,
      asset_id: receipt.asset_id,
      target_label: receipt.target_label,
      before: {},
      after: {},
      after_version: '',
    })
    return
  }
  if (receipt.scene_id) {
    await locate({ kind: 'scene', target_id: receipt.scene_id, before: {}, after: {}, after_version: '' })
  } else if (receipt.asset_id) {
    await locate({ kind: 'asset', target_id: receipt.asset_id, before: {}, after: {}, after_version: '' })
  }
}

function selectQueryTarget(target: AgentQueryItem) {
  if (target.kind === 'chapter' || store.busy) return
  const existing = workspace.selection.some(option => option.target.kind === target.kind && option.target.id === target.id)
  if (!existing && targets.value.length >= (store.capabilities?.max_targets || 1)) { notice.info(tr('已达到本轮对象上限')); return }
  workspace.select([...workspace.selection, { target: { kind: target.kind, id: target.id }, label: target.name }])
  void nextTick(() => composer.value?.focus())
}

let productionTimer: ReturnType<typeof setInterval> | undefined
function refreshVisibleState() {
  if (document.hidden) return
  void refreshTargetStatus()
  void store.refreshProduction()
  void store.refreshConversations().catch(error => notice.error(error instanceof Error ? error.message : tr('加载助手失败')))
}
onBeforeUnmount(() => {
  clearPendingAttachments()
  emit('reviewTarget', null)
  catalogEpoch += 1; statusEpoch += 1
  window.removeEventListener('focus', refreshVisibleState)
  window.removeEventListener('online', refreshVisibleState)
  document.removeEventListener('visibilitychange', refreshVisibleState)
  clearInterval(productionTimer)
  store.disconnect()
})
onMounted(() => {
  window.addEventListener('focus', refreshVisibleState)
  window.addEventListener('online', refreshVisibleState)
  document.addEventListener('visibilitychange', refreshVisibleState)
  productionTimer = setInterval(() => {
    if (document.hidden) return
    void store.refreshProduction()
    void store.refreshConversations().catch(() => {})
  }, 3000)
})
</script>

<template>
  <aside class="creation-agent-panel" :class="{ 'is-workflow': workflow, 'is-floating': floating }" :aria-label="tr('创作助手')" @keydown.esc.stop="close">
    <AgentConversationMenu
      :conversations="store.conversations"
      :deleted-conversations="store.deletedConversations"
      :current-id="store.conversationId"
      :workflow="workflow"
      :disabled="store.busy || store.loading || store.sessionBusy || operationBusy"
      @select="operation(() => store.selectConversation($event))"
      @create="newConversation"
      @delete="operation(() => store.deleteConversation($event))"
      @restore="operation(() => store.restoreConversation($event))"
      @load-deleted="operation(store.loadDeletedConversations)"
      @refresh="operation(store.refreshConversations)"
    >
      <template #actions>
        <button
          v-if="bubbles.length"
          type="button"
          class="agent-header-icon-btn"
          :aria-label="allCollapsed ? tr('展开全部消息') : tr('折叠全部消息')"
          :title="allCollapsed ? tr('展开全部消息') : tr('折叠全部消息')"
          @click="toggleAllMessages"
        >
          <ChevronsUpDown :size="15" aria-hidden="true" />
        </button>
        <button
          type="button"
          class="agent-header-icon-btn"
          :aria-label="tr('关闭创作助手')"
          :title="tr('关闭创作助手')"
          @click="close"
        >
          <X :size="16" aria-hidden="true" />
        </button>
      </template>
    </AgentConversationMenu>
    <AgentSetupState v-if="(store.loading && !visibleMessages.length) || (!store.loading && !ready)" :capabilities="store.capabilities" :loading="store.loading" :error="store.error" @retry="store.open(projectId)" />
    <div v-else-if="!visibleMessages.length" class="creation-agent-panel__welcome">
      <span class="creation-agent-panel__welcome-icon" :class="{ 'has-custom-logo': hasCustomLogo }">
        <img v-if="hasCustomLogo" :src="assistantLogoUrl" alt="" class="creation-agent-panel__welcome-logo" @error="handleLogoError" />
        <Bot v-else :size="27" />
      </span>
      <strong>{{ targets.length ? tr('想让画面怎样变化？') : tr('一起把故事变成画面') }}</strong>
      <p>{{ welcomeHint }}</p>
      <button v-for="suggestion in suggestions" :key="suggestion" type="button" class="creation-agent-panel__suggestion" @click="selectSuggestion(suggestion)">{{ suggestion }}</button>
      <span>{{ tr('每次修改都有记录，随时查看或撤销。') }}</span>
    </div>
    <AppButton v-if="store.nextBefore" size="xs" @click="operation(() => store.history(store.nextBefore || undefined))">{{ tr('查看更早的消息') }}</AppButton>
    <BubbleList v-if="visibleMessages.length" ref="messageList" class="creation-agent-panel__messages" :list="bubbles" :virtual="false" :auto-scroll="true" :show-back-button="true" max-height="100%" @scroll-state-change="onListScrollStateChange">
      <template #content="{ item }">
        <AgentDisclosure class="creation-agent-panel__message-group" :class="{ 'is-assistant': item.role === 'assistant', 'is-user': item.role === 'user' }" :title="item.role === 'user' ? tr('你') : tr('创作助手')" :summary="item.preview" :open="messageIsOpen(item)" @update:open="toggleMessage(item.id, $event)">
        <template v-if="item.role === 'assistant'" #icon><img :src="assistantLogoUrl" alt="" class="creation-agent-panel__msg-avatar" :class="{ 'is-custom-logo': hasCustomLogo }" @error="handleLogoError" /></template>
        <AgentRunActivity v-if="item.role === 'assistant' && ([1, 2, 6].includes(item.activityStatus) || item.activity?.length || item.started_at || item.singleProductionResult)" :status="item.activityStatus" :waiting-text="item.snapshotUnavailable ? tr('正在恢复最新任务状态') : item.waitingForMemory && item.singleProductionResult ? productionLabel(item.singleProductionResult.operation) + ' · ' + tr('等待故事记忆') : item.storyReview?.stage === 'needs_review' && item.activityStatus === 2 ? tr('等待确认故事记忆') : undefined" :operation-label="item.singleProductionResult ? productionLabel(item.singleProductionResult.operation) : undefined" :steps="item.activity" :started-at="item.started_at || item.created_at" :finished-at="item.finished_at" :status-text="store.currentRun?.task_id === item.task_id && [1, 2, 6].includes(item.status) ? store.statusText : undefined" @stream-update="followStreamToBottom" />
        <div v-if="item.storyReview?.story_review_progress" class="creation-agent-panel__story-progress">
          <progress :value="item.storyReview.story_review_progress.completed" :max="item.storyReview.story_review_progress.total" :aria-label="tr('故事复核进度')" />
          <span>{{ tr('已确认 {p0} / {p1} 项', { p0: item.storyReview.story_review_progress.completed, p1: item.storyReview.story_review_progress.total }) }}</span>
        </div>
        <div v-if="item.attachments?.length" class="creation-agent-panel__msg-attachments">
          <span v-for="(att, attIdx) in item.attachments" :key="`${att.url}-${attIdx}`" class="agent-msg-attachment" :class="{ 'is-image': att.kind === 'image' }" :title="att.name">
            <img v-if="att.kind === 'image'" :src="att.url" :alt="att.name" class="agent-msg-attachment__thumb" />
            <FileText v-else :size="14" aria-hidden="true" class="agent-msg-attachment__icon" />
            <span class="agent-msg-attachment__name">{{ att.name }}</span>
          </span>
        </div>
        <div v-if="item.paragraphs.length" class="creation-agent-panel__message"><p v-for="(paragraph, index) in item.paragraphs" :key="index">{{ paragraph }}</p></div>
        <AgentQueryResults v-for="(result, index) in item.query_results || []" :key="index" :result="result" :disabled="store.busy"
          @locate="operation(() => locateQuery($event))" @select="selectQueryTarget" />
        <p v-if="item.role === 'assistant' && !item.singleProductionResult && (item.status === 4 || item.status === 5)" class="creation-agent-panel__round-status">{{ item.status === 5 ? tr('本轮已停止') : tr('本轮未完成') }}{{ item.changes.length ? tr('，已保存的修改见下方记录') : tr('，尚未保存修改') }}</p>
        <AgentRecoveryDetails v-if="item.recovery" :recovery="item.recovery" :failed="item.status === 4" :disabled="!writable || store.busy || operationBusy || suspended"
          @resume="operation(() => store.send({ resume_from_task_id: item.task_id, message: tr('继续失败步骤'), chapter_id: null, model_config_id: null, targets: [] }))" />
        <PromptChangeCard v-for="change in item.changes" :key="change.id" :change="change" :can-undo="Boolean(writable && !store.busy && !operationBusy)"
          @undo="operation(() => store.undo($event))" @locate="operation(() => locate($event))" />
        <div v-if="item.pending_production && item.status === 3" class="creation-agent-panel__production-confirmation">
          <p>{{ item.pending_production.intents.length && item.pending_production.intents.every(intent => intent.operation === 'prepare_export') ? tr('确认准备原片，不会提交付费画质增强。') : tr('请检查以下操作，确认后会调用模型并产生费用。') }}</p>
          <AgentPlanDetails v-if="item.pending_production.plan_confirmation" :plan="item.pending_production" />
          <ul v-else><li v-for="(proposal, index) in item.pending_production.labels" :key="index">{{ tr(({ story: '项目分析', screenplay: '剧本改编', assets: '提取', image: '生图', storyboard: '分镜', blocking_maps: '空间定位图', video: '视频', remake: '重制', compose: '合成', prepare_export: '准备当前原片', enhance_export: '增强到1080p' } as Record<string, string>)[proposal.operation] || proposal.operation) }} · {{ proposal.target_label }}</li></ul>
          <AppButton :disabled="!writable || store.busy || suspended" @click="confirmProduction(item.pending_production)">{{ item.pending_production.intents.length && item.pending_production.intents.every(intent => intent.operation === 'prepare_export') ? tr('准备当前原片') : tr('确认生成并计费') }}</AppButton>
        </div>
        <AgentMediaReceiptCard
          v-if="item.singleProductionResult && isVisualMediaCard(item.singleProductionResult, true)"
          :receipt="item.singleProductionResult"
          hide-status-chip
          @locate="operation(() => locateReceipt($event))"
        />
        <template v-if="item.production?.length && !item.singleProductionResult">
          <AgentMediaReceiptCard
            v-for="receipt in item.production.filter(entry => isVisualMediaCard(entry, false))"
            :key="`media-${receipt.task_id}`"
            :receipt="receipt"
            @locate="operation(() => locateReceipt($event))"
          />
          <ul v-if="item.production.some(entry => !isVisualMediaCard(entry, false))" class="creation-agent-panel__production">
            <li v-for="receipt in item.production.filter(entry => !isVisualMediaCard(entry, false))" :key="receipt.task_id">
              {{ productionLabel(receipt.operation) }} · {{ item.waitingForMemory && receipt.task_id === item.task_id ? tr('等待故事记忆') : receipt.status === 2 && receipt.stage === 'needs_review' && receipt.operation === 'story_memory_recheck' ? tr('等待确认故事记忆') : receipt.status === 3 && receipt.saved === false ? tr('已生成，尚未设为当前线稿') : tr(({ 1: '等待中', 2: '处理中', 3: '已完成', 4: '失败', 5: '已取消', 6: '排队中' } as Record<number, string>)[receipt.status] || '未知') }}
              <span v-if="receipt.stage === 'billing_pending'">{{ tr('用量正在结算') }}</span>
              <span v-if="receipt.error">{{ receipt.error }}</span>
            </li>
          </ul>
        </template>
        <p v-if="item.singleProductionResult?.error" class="creation-agent-panel__round-status">{{ item.singleProductionResult.error }}</p>
        <p v-if="item.singleProductionResult?.stage === 'billing_pending'" class="creation-agent-panel__round-status">{{ tr('用量正在结算') }}</p>
        <AgentUsageDetails v-if="item.role === 'assistant'" :usage="item.usage" />
        </AgentDisclosure>
      </template>
      <template #backToBottom="{ unreadCount, scrollToBottom }"><AppButton size="xs" variant="secondary" @click="listPinnedToBottom = true; scrollToBottom()">{{ unreadCount ? tr('{p0} 条新消息', { p0: unreadCount }) : tr('回到最新') }}</AppButton></template>
    </BubbleList>
    <div v-if="phase === 'script'" ref="reviewTarget" class="creation-agent-panel__review"></div>
    <footer v-if="ready && (!store.loading || visibleMessages.length > 0)">
      <AgentDisclosure v-if="(!store.busy && (store.currentRun?.usage.turn_limited || store.currentRun?.status === 4 || store.currentRun?.status === 5)) || store.error || pendingCount || statusError" v-model:open="statusOpen" class="creation-agent-panel__run-details" :title="statusLabel">
        <template #title><AgentActivity :text="statusLabel" :active="false" /></template>
        <template #actions><button v-if="pendingCount" type="button" class="creation-agent-panel__pending-chip" :title="tr('{p0} 个对象有新设定待应用', { p0: pendingCount })" @click="pickerOpen = true">{{ tr('新要求') }} {{ pendingCount }}</button></template>
      <template v-if="store.currentRun?.recovery?.can_resume_production">
        <AppButton size="xs" :disabled="store.busy || store.submitting" @click="store.resume()">{{ store.submitting ? tr('正在恢复…') : tr('从断点继续') }}</AppButton>
        <p class="creation-agent-panel__round-status">{{ tr('复用已完成步骤；已扣费但结果缺失的步骤直接重做，会产生新费用。执行中的请求不会重复提交。') }}</p>
      </template>
      <AppButton v-else-if="!store.busy && (store.currentRun?.usage.turn_limited || store.currentRun?.status === 4)" size="xs" @click="composer?.focus()">{{ tr('继续对话') }}</AppButton>
      <p v-if="store.error" class="creation-agent-panel__error" role="alert">{{ store.error }}<template v-if="failedRequest"><AppButton size="xs" @click="editFailedRequest">{{ tr('编辑后重试') }}</AppButton><AppButton size="xs" @click="router.push('/models')">{{ tr('查看设置') }}</AppButton></template><AppButton v-else-if="!store.busy" size="xs" @click="store.open(projectId)">{{ tr('重新连接') }}</AppButton></p>
      <AppButton v-if="store.currentRun && !store.streamConnected && store.busy && store.error" size="xs" @click="store.follow(store.currentRun.task_id)"><RefreshCw :size="13" />{{ tr('重新连接') }}</AppButton>
      <p v-if="pendingCount" class="creation-agent-panel__constraint-notice"><button type="button" @click="pickerOpen = true">{{ pendingCount }} {{ tr('个对象有新设定待应用') }} <span>{{ tr('查看') }}</span></button></p>
      <p v-if="statusError && (pickerOpen || targets.length)" class="creation-agent-panel__constraint-notice" role="status">{{ statusError }}</p>
      </AgentDisclosure>
      <AgentComposer
        ref="composer"
        v-model="draft"
        v-model:model-id="modelId"
        :novel-id="projectId"
        :models="store.capabilities?.models || []"
        :slash-skills="availableSlashSkills"
        :disabled="!ready || store.loading || store.sessionBusy || operationBusy || suspended"
        :busy="store.busy"
        :submitting="store.submitting"
        :uploading="uploadingAttachments"
        :has-attachments="readyAttachments.length > 0"
        @submit="send"
        @stop="operation(store.stop)"
        @select-skill="onSlashSkillSelect"
        @upload-files="handleUploadFiles"
      >
        <template #context>
          <div v-if="pendingAttachments.length || targets.length || focusOptions.length || userSelectedSkill" class="creation-agent-panel__context-chips">
            <span
              v-for="att in pendingAttachments"
              :key="att.id"
              class="agent-context-chip is-attachment"
              :class="{ 'is-uploading': att.status === 'uploading' }"
              :title="att.name"
            >
              <LoaderCircle v-if="att.status === 'uploading'" :size="12" class="is-spin" aria-hidden="true" />
              <img v-else-if="att.kind === 'image' && (att.previewUrl || att.url)" :src="att.previewUrl || att.url" :alt="att.name" class="target-chip-thumb" />
              <FileText v-else :size="12" aria-hidden="true" />
              <span class="agent-context-chip__text">{{ att.name }}</span>
              <button
                type="button"
                class="agent-context-chip__remove"
                :disabled="store.busy || store.submitting"
                :aria-label="tr('移除附件 {p0}', { p0: att.name })"
                @click="removePendingAttachment(att.id)"
              >
                <X :size="11" />
              </button>
            </span>

            <span v-if="userSelectedSkill" class="agent-context-chip is-skill" :title="userSelectedSkill.description || userSelectedSkill.name">
              <Blocks :size="12" aria-hidden="true" />
              <span class="agent-context-chip__text">{{ userSelectedSkill.builtin ? tr(userSelectedSkill.name) : userSelectedSkill.name }}</span>
              <button type="button" class="agent-context-chip__remove" :aria-label="tr('取消固定技能')" @click="clearPinnedSkill"><X :size="11" /></button>
            </span>

            <template v-if="targets.length">
              <div class="creation-agent-panel__selected" :aria-label="tr('已选修改对象')">
                <span v-for="option in workspace.selection" :key="targetKey(option.target)" class="agent-context-chip" :title="option.label">
                  <img v-if="option.imageUrl" :src="option.imageUrl" :alt="option.label" class="target-chip-thumb" />
                  <span class="agent-context-chip__text">{{ option.label.replace(/@\{([^{}]+)\}/g, '$1') }}</span>
                  <button type="button" class="agent-context-chip__remove" :disabled="store.busy" :aria-label="tr('移除{p0}', { p0: option.label })" @click="removeTarget(option)"><X :size="11" /></button>
                </span>
              </div>
            </template>
            <div v-else-if="focusOptions.length" class="agent-context-chip" :aria-label="tr('当前页面焦点')">
              <img v-if="focusOptions[0]?.imageUrl" :src="focusOptions[0].imageUrl" :alt="focusOptions[0].label" class="target-chip-thumb" />
              <span class="agent-context-chip__text">{{ focusOptions.map(option => option.label.replace(/@\{([^{}]+)\}/g, '$1')).join('、') }}</span>
            </div>
          </div>
        </template>
        <template #tools>
          <AgentTargetPicker
            v-model="selected"
            v-model:open="pickerOpen"
            :options="allOptions"
            :limit="store.capabilities?.max_targets || 1"
            :loading="catalogLoading"
            :has-more="hasMoreAssets || hasMoreScenes"
            :disabled="store.busy"
            :pending="pendingConstraints"
            :can-upload="Boolean(writable)"
            :attachment-count="pendingAttachments.length"
            @refresh="loadTargets()"
            @more="loadTargets(true)"
            @done="nextTick(() => composer?.focus())"
            @upload-files="handleUploadFiles"
          />

          <AppSelect
            class="creation-agent-panel__scope-trigger"
            density="compact"
            variant="ghost"
            :model-value="effectiveWriteScope"
            :ariaLabel="tr('助手操作范围')"
            :disabled="store.busy"
            :options="[
              ...(chapterId || targets.length ? [{ value: 'chapter', label: targets.length ? tr('指定对象') : tr('当前章') }] : []),
              { value: 'project', label: tr('全项目') },
              { value: 'read_only', label: tr('只查询') },
            ]"
            @update:model-value="changeWriteScope"
          >
            <template #leading>
              <Eye v-if="effectiveWriteScope === 'read_only'" :size="13" />
              <Globe v-else-if="effectiveWriteScope === 'project'" :size="13" />
              <BookOpenText v-else :size="13" />
            </template>
          </AppSelect>

          <button
            v-if="writable"
            type="button"
            class="agent-skills-trigger"
            :class="{ 'is-active': Boolean(userSelectedSkillId !== undefined || skillModalOpen) }"
            :disabled="store.busy || store.submitting || suspended"
            :aria-label="tr('打开技能库')"
            :aria-expanded="skillModalOpen"
            aria-haspopup="dialog"
            :title="userSelectedSkill ? tr('当前技能：{p0}', { p0: userSelectedSkill.name }) : tr('打开 Skills 技能库（也可在输入框输入 / 选择）')"
            @click="skillModalOpen = true"
          >
            <Blocks :size="14" aria-hidden="true" />
            <span class="agent-skills-trigger__label">{{ tr('技能') }}</span>
            <span v-if="userSelectedSkillId !== undefined" class="agent-skills-trigger__count">1</span>
          </button>
        </template>
      </AgentComposer>
    </footer>

    <AgentSkillLibraryModal
      v-if="writable"
      v-model:open="skillModalOpen"
      :active-task="skillTask"
      :selected-skill-id="userSelectedSkill?.id"
      :selected-skill-task="userSelectedSkill?.task ?? null"
      :disabled="store.busy || store.submitting || suspended"
      @select="onSkillModalSelect"
      @clear="clearPinnedSkill"
    />
  </aside>
</template>

<style scoped>
.creation-agent-panel { --el-color-primary: var(--app-accent); --el-bg-color: var(--app-surface); --el-bg-color-overlay: var(--app-surface); --el-fill-color: var(--app-surface-muted); --el-fill-color-light: var(--app-surface-muted); --el-fill-color-blank: var(--app-surface); --el-text-color-primary: var(--app-text); --el-text-color-regular: var(--app-text-secondary); --el-border-color: var(--app-border); --el-border-color-light: var(--app-border); --el-border-radius-base: 10px; --el-font-size-base: 13px; --el-font-line-height-primary: 1.65; position: sticky; top: var(--short-drama-header-height, 72px); flex: 0 0 var(--short-drama-assistant-width, 420px); width: var(--short-drama-assistant-width, 420px); min-width: 0; height: calc(100dvh - var(--short-drama-header-height, 72px)); display: flex; flex-direction: column; border-left: 1px solid var(--app-border); color: var(--app-text); background: var(--app-surface); overflow: hidden; font-size: 13px; }
.creation-agent-panel > header,.creation-agent-panel__toolbar,.creation-agent-panel__scope,.creation-agent-panel__context,.creation-agent-panel__selected,.creation-agent-panel > footer { flex-shrink: 0; }
.creation-agent-panel > header { display: flex; align-items: center; justify-content: space-between; padding: 4px 10px; min-height: 38px; border-bottom: 1px solid var(--app-border); }
.creation-agent-panel header > div { display: flex; align-items: center; gap: 8px; }
.creation-agent-panel__constraint-notice { margin: 0 2px 8px; color: var(--app-text-secondary); font-size: 12px; line-height: 1.6; }
.creation-agent-panel__hint { padding: 10px 16px; color: var(--app-text-secondary); }
.creation-agent-panel__welcome { flex: 1; min-height: 0; overflow: auto; display: flex; flex-direction: column; align-items: flex-start; justify-content: safe center; padding: 24px; gap: 14px; }
.creation-agent-panel__welcome-icon { flex-shrink: 0; display: grid; width: 48px; height: 48px; place-items: center; color: var(--app-accent); border-radius: 15px; background: var(--app-accent-soft); }
.creation-agent-panel__welcome > strong { font-size: 17px; }
.creation-agent-panel__suggestion { width: 100%; padding: 12px; text-align: left; color: var(--app-text-secondary); border: 1px solid var(--app-border); border-radius: 11px; background: var(--app-surface); font: inherit; line-height: 1.6; cursor: pointer; }
.creation-agent-panel__suggestion:hover { color: var(--app-accent); background: var(--app-accent-soft); border-color: var(--app-accent); }
.creation-agent-panel__context-chips { display: flex; flex-wrap: wrap; align-items: center; gap: 5px; margin-bottom: 6px; min-width: 0; }
.creation-agent-panel__selected { display: contents; }
.agent-context-chip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  min-width: 0;
  max-width: 100%;
  height: 24px;
  padding: 0 5px 0 8px;
  border-radius: 999px;
  background: color-mix(in srgb, var(--app-text) 5%, transparent);
  color: color-mix(in srgb, var(--app-text) 65%, var(--app-surface));
  font-size: 11.5px;
  line-height: 1;
}
.agent-context-chip.is-skill {
  color: var(--app-accent);
  background: color-mix(in srgb, var(--app-accent) 12%, transparent);
}
.agent-context-chip.is-attachment {
  border: 1px solid color-mix(in srgb, var(--app-border) 85%, transparent);
  background: var(--app-surface-muted);
  color: var(--app-text);
}
.agent-context-chip.is-attachment.is-uploading {
  color: var(--app-text-secondary);
}
.agent-context-chip .is-spin {
  animation: agent-chip-spin 0.9s linear infinite;
}
@keyframes agent-chip-spin {
  to { transform: rotate(360deg); }
}
.creation-agent-panel__msg-attachments {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-bottom: 6px;
}
.agent-msg-attachment {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  max-width: 100%;
  padding: 4px 8px;
  border: 1px solid color-mix(in srgb, var(--app-border) 85%, transparent);
  border-radius: 9px;
  background: var(--app-surface);
  color: var(--app-text);
  font-size: 12px;
  line-height: 1.3;
}
.agent-msg-attachment__thumb {
  width: 24px;
  height: 24px;
  flex: none;
  border-radius: 5px;
  object-fit: cover;
}
.agent-msg-attachment__icon {
  flex: none;
  color: var(--app-accent);
}
.agent-msg-attachment__name {
  min-width: 0;
  max-width: 190px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.agent-context-chip__text {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.agent-context-chip__remove {
  display: grid;
  place-items: center;
  flex: none;
  width: 18px;
  height: 18px;
  padding: 0;
  border: 0;
  border-radius: 999px;
  background: transparent;
  color: inherit;
  cursor: pointer;
}
.agent-context-chip__remove:hover:not(:disabled) {
  background: color-mix(in srgb, var(--app-text) 10%, transparent);
  color: var(--app-text);
}
.agent-skills-trigger {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  flex: none;
  height: 28px;
  padding: 0 8px;
  border: 0;
  border-radius: 8px;
  background: transparent;
  color: color-mix(in srgb, var(--app-text) 62%, var(--app-surface));
  font: inherit;
  font-size: 12px;
  font-weight: 500;
  white-space: nowrap;
  cursor: pointer;
  transition: background-color 0.14s ease, color 0.14s ease;
}
.agent-skills-trigger:hover:not(:disabled),
.agent-skills-trigger[aria-expanded="true"] {
  background: color-mix(in srgb, var(--app-text) 7%, transparent);
  color: var(--app-text);
}
.agent-skills-trigger.is-active {
  color: var(--app-accent);
}
.agent-skills-trigger:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}
.agent-skills-trigger:focus-visible {
  outline: 2px solid var(--app-accent);
  outline-offset: 2px;
}
.agent-skills-trigger__count {
  font-variant-numeric: tabular-nums;
  font-weight: 600;
}
@container (max-width: 390px) {
  .agent-skills-trigger__label {
    display: none;
  }
}
.creation-agent-panel__welcome p { color: var(--app-text-secondary); line-height: 1.8; margin: 0; }
.creation-agent-panel__welcome span { font-size: 12px; color: var(--app-text-secondary); }
.creation-agent-panel__messages { flex: 1; min-width: 0; min-height: 0; padding: 14px 14px 10px; overflow-y: auto; overflow-x: hidden; }
.creation-agent-panel__review { flex: 0 0 auto; max-block-size: 55%; overflow: auto; padding: 12px; border-block-start: 1px solid var(--app-border); }
.creation-agent-panel__review:empty { display: none; }
.creation-agent-panel__production { list-style: none; margin: 6px 0; padding: 0; color: var(--app-text-secondary); font-size: 12px; line-height: 1.7; }
.creation-agent-panel__production li + li { margin-top: 3px; }
.creation-agent-panel__story-progress { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; margin-block: 6px; color: var(--app-text-secondary); font-size: 12px; }
.creation-agent-panel__story-progress progress { max-inline-size: 100%; inline-size: 8rem; accent-color: var(--app-accent); }
.creation-agent-panel__welcome-icon.has-custom-logo { overflow: hidden; padding: 0; }
.creation-agent-panel__welcome-logo { width: 100%; height: 100%; border-radius: inherit; object-fit: cover; }
.creation-agent-panel__msg-avatar { width: 15px; height: 15px; object-fit: contain; flex: none; opacity: 0.85; }
.creation-agent-panel__msg-avatar.is-custom-logo { border-radius: 4px; object-fit: cover; opacity: 1; }
.creation-agent-panel__message-group.is-assistant.is-open > :deep(.agent-disclosure__heading) { display: none; }
.creation-agent-panel__message-group.is-assistant :deep(.agent-disclosure__toggle) { width: fit-content; flex: none; gap: 6px; padding: 2px 6px 2px 3px; border-radius: 8px; font-size: 12px; }
.creation-agent-panel__message-group.is-assistant :deep(.agent-disclosure__title) { color: var(--app-text-secondary); font-weight: 560; }
.creation-agent-panel__message-group.is-assistant :deep(.agent-disclosure__body) { display: flex; flex-direction: column; gap: 6px; padding: 2px 0; }
.creation-agent-panel__message-group.is-user.is-open > :deep(.agent-disclosure__heading) { display: none; }
.creation-agent-panel__message-group.is-user :deep(.agent-disclosure__title) { color: var(--app-text-secondary); font-weight: 600; }
.creation-agent-panel__message-group.is-user :deep(.agent-disclosure__body) { padding: 0; color: inherit; font-size: 13.5px; line-height: 1.6; }
.target-chip-thumb { width: 16px; height: 16px; flex: none; border-radius: 4px; object-fit: cover; }
.creation-agent-panel__message { overflow-wrap: anywhere; line-height: 1.74; font-size: 13.5px; color: var(--app-text); }
.creation-agent-panel__message p { margin: 0; white-space: pre-wrap; }.creation-agent-panel__message p + p { margin-top: 10px; }
.creation-agent-panel > footer { padding: 6px 12px 12px; border-top: 0; margin-top: auto; background: transparent; max-height: 54%; overflow-y: visible; }
.creation-agent-panel__status { color: var(--app-text-secondary); margin-bottom: 8px; font-size: 12px; }
.creation-agent-panel__constraint-notice button { color: inherit; background: transparent; font: inherit; cursor: pointer; }.creation-agent-panel__constraint-notice button span { color: var(--app-accent); margin-left: 6px; }
.creation-agent-panel__run-details { margin-bottom: 6px; }
.creation-agent-panel__pending-chip { padding: 3px 8px; flex-shrink: 0; border-radius: 999px; color: var(--app-text-secondary); background: color-mix(in srgb, var(--app-text) 5%, transparent); font: inherit; font-size: 10.5px; cursor: pointer; }
.creation-agent-panel__pending-chip:hover { color: var(--app-accent); background: var(--app-accent-soft); }
.creation-agent-panel__pending-chip:focus-visible { outline: 2px solid var(--app-accent); }
.creation-agent-panel :deep(.elx-bubble-list__list) { gap: 18px; }
.creation-agent-panel :deep(.elx-bubble__content) { padding: 2px 8px; border-radius: 9px; min-height: 0; white-space: normal; }
.creation-agent-panel :deep(.elx-bubble--start .elx-bubble__content-wrapper .elx-bubble__content) { width: 100%; padding: 0; border: 0; border-radius: 0; min-height: 0; background: transparent; box-shadow: none; }
.creation-agent-panel :deep(.elx-bubble__footer:empty) { display: none; }
.creation-agent-panel :deep(.elx-bubble__content-wrapper) { gap: 0; }
.creation-agent-panel :deep(.elx-bubble--end .agent-disclosure__summary) { color: var(--app-text); }
.creation-agent-panel__round-status {
  margin: 2px 0;
  padding: 8px 12px;
  border-radius: 10px;
  background: color-mix(in srgb, var(--app-text) 4.5%, transparent);
  color: color-mix(in srgb, var(--app-text) 65%, var(--app-surface));
  font-size: 12px;
  line-height: 1.6;
}
.creation-agent-panel__error { color: var(--app-text); border-left: 3px solid var(--app-accent); padding-left: 8px; font-size: 12px; }
.creation-agent-panel :deep(.elx-bubble__avatar-placeholder) { display: none; }
.creation-agent-panel :deep(.elx-bubble__content-wrapper), .creation-agent-panel :deep(.elx-bubble__content) { min-width: 0; max-width: 100%; }
.creation-agent-panel :deep(.elx-bubble__footer) { min-width: 0; width: 100%; max-width: 100%; }
.creation-agent-panel :deep(.elx-bubble--end .elx-bubble__content) {
  max-width: 86%;
  padding: 10px 14px;
  border: 0;
  border-radius: 18px 18px 6px 18px;
  background: color-mix(in srgb, var(--app-text) 7%, transparent);
  color: var(--app-text);
  box-shadow: none;
}
.creation-agent-panel :deep([contenteditable]) { color: var(--app-text); max-height: 240px; overflow-y: auto; }
.creation-agent-panel.is-floating {
  container-type: inline-size;
  position: relative;
  top: 0;
  flex: 1 1 auto;
  width: 100%;
  height: 100%;
  border: 1px solid color-mix(in srgb, var(--app-text) 8%, transparent);
  border-radius: 26px;
  background: var(--app-surface);
  box-shadow: 0 24px 80px rgb(0 0 0 / 34%), 0 4px 16px rgb(0 0 0 / 12%);
  backdrop-filter: none;
}
@media (max-width: 760px) { .creation-agent-panel:not(.is-floating) { flex: 1 1 100%; width: 100%; border-left: 0; } }
</style>
