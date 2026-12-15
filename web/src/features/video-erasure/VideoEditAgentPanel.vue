<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { BubbleList } from 'vue-element-plus-x'
import type { BubbleListInstance } from 'vue-element-plus-x/types/BubbleList'
import { Bot, ChevronsUpDown, CornerUpLeft, RefreshCcw, Volume2, X } from 'lucide-vue-next'
import AppButton from '@/components/AppButton.vue'
import AgentComposer from '@/features/creation-agent/AgentComposer.vue'
import AgentDisclosure from '@/features/creation-agent/AgentDisclosure.vue'
import AgentRunActivity from '@/features/creation-agent/AgentRunActivity.vue'
import AgentUsageDetails from '@/features/creation-agent/AgentUsageDetails.vue'
import { api } from '@/api'
import { tr } from '@/i18n'
import { notice } from '@/shared/notice'
import type {
  AudioAgentCapabilities,
  AudioAgentMessage,
  AudioAgentPromptChange,
  ErasureTaskItem,
} from '@/types'

const props = withDefaults(defineProps<{
  task: ErasureTaskItem
  currentPrompt: string
  disabled?: boolean
  autoStartInitial?: boolean
}>(), {
  disabled: false,
  autoStartInitial: true,
})

const emit = defineEmits<{
  close: []
  'update:currentPrompt': [prompt: string, fromStream?: boolean]
  runningChange: [running: boolean]
}>()

const capabilities = ref<AudioAgentCapabilities | null>(null)
const loading = ref(true)
const loadError = ref('')
const runError = ref('')
const modelId = ref('')
const draft = ref('')
const messages = ref<AudioAgentMessage[]>([])
const busy = ref(false)
const submitting = ref(false)
const undoBusyId = ref<string | null>(null)
const collapsedMessages = ref<Record<string, boolean>>({})
const openChanges = ref<Record<string, boolean>>({})
const messageList = ref<BubbleListInstance | null>(null)

const autoStartedTaskIds = new Set<string>()
let loadEpoch = 0
let abortController: AbortController | null = null

const quickSuggestions = computed(() => [
  tr('结合当前视频画面生成具体的声音增强提示词'),
  tr('去掉背景配乐，突出真实环境底声与动作接触音效'),
  tr('人声对白更清晰居前，压低环境底噪与空间混响'),
  tr('补充契合情绪的克制背景配乐，结尾自然收束'),
])

const contextBadgeText = computed(() => {
  const presetMap: Record<string, string> = {
    auto_foley: tr('智能拟音与环境声'),
    clean_dialogue: tr('对白清晰与原声修复'),
    cinematic_bgm: tr('补充契合氛围配乐'),
    action_impact: tr('强化动作材质音效'),
  }
  const preset = props.task.params?.intent_preset
  const direction = (preset && presetMap[preset]) || tr('智能拟音与环境声')
  return `${props.task.source_filename} · ${direction}`
})

interface AudioBubbleItem extends AudioAgentMessage {
  key: string
  placement: 'start' | 'end'
  variant: 'borderless' | 'filled'
  maxWidth: string
  preview: string
  paragraphs: string[]
}

function summarize(text: string): string {
  const normalized = text.replace(/\s+/g, ' ').trim()
  return normalized.length > 36 ? `${normalized.slice(0, 36)}…` : normalized
}

const bubbles = computed<AudioBubbleItem[]>(() => messages.value.map(item => {
  const paragraphs = (item.content || '').split(/\n{2,}/).map(s => s.trim()).filter(Boolean)
  const fallbackPreview = item.role === 'assistant'
    ? (item.status === 2 ? tr('正在分析画面并生成提示词…') : item.prompt_change ? tr('已更新左侧声音提示词') : tr('已完成'))
    : ''
  return {
    ...item,
    key: item.id,
    placement: item.role === 'user' ? 'end' : 'start',
    variant: item.role === 'user' ? 'filled' : 'borderless',
    maxWidth: item.role === 'user' ? '88%' : '100%',
    preview: summarize(paragraphs[0] || fallbackPreview),
    paragraphs,
  }
}))

function messageIsOpen(item: AudioBubbleItem): boolean {
  if (item.role === 'assistant' && item.status === 2) return true
  return collapsedMessages.value[item.id] ?? item.role === 'assistant'
}

function toggleMessage(id: string, open: boolean) {
  collapsedMessages.value = { ...collapsedMessages.value, [id]: open }
}

const allCollapsed = computed(() => (
  bubbles.value.length > 0 && bubbles.value.every(item => !messageIsOpen(item))
))

function toggleAllMessages() {
  const open = allCollapsed.value
  collapsedMessages.value = Object.fromEntries(bubbles.value.map(item => [item.id, open]))
}

function changeIsOpen(id: string): boolean {
  return Boolean(openChanges.value[id])
}

function toggleChange(id: string, open: boolean) {
  openChanges.value = { ...openChanges.value, [id]: open }
}

function scrollBottom() {
  void nextTick(() => {
    messageList.value?.scrollToBottom(false)
  })
}

async function loadPanelForTask(taskId: string) {
  const epoch = ++loadEpoch
  stopStream(true)
  loading.value = true
  loadError.value = ''
  runError.value = ''
  try {
    const [capRes, msgRes] = await Promise.all([
      capabilities.value ? Promise.resolve({ data: capabilities.value }) : api.erasureAudioAgentCapabilities(),
      api.erasureAudioAgentMessages(taskId),
    ])
    if (epoch !== loadEpoch) return
    capabilities.value = capRes.data
    const taskChosenId = props.task.params?.agent_model_config_id
      ? String(props.task.params.agent_model_config_id)
      : ''
    if (taskChosenId && capRes.data.models.some(m => String(m.id) === taskChosenId)) {
      modelId.value = taskChosenId
    } else if (!modelId.value || !capRes.data.models.some(m => String(m.id) === modelId.value)) {
      modelId.value = ''
    }
    messages.value = msgRes.data ?? []
    loading.value = false
    scrollBottom()

    const shouldAutoGenerate = (
      props.autoStartInitial
      && props.task.id === taskId
      && props.task.stage === 'draft'
      && Boolean(modelId.value)
      && messages.value.length === 0
      && !props.currentPrompt.trim()
      && capRes.data.enabled
      && !autoStartedTaskIds.has(taskId)
    )
    if (shouldAutoGenerate) {
      autoStartedTaskIds.add(taskId)
      void runTurn({ text: '', autoInitial: true })
    }
  } catch (error) {
    if (epoch !== loadEpoch) return
    loading.value = false
    loadError.value = error instanceof Error ? error.message : tr('创作助手加载失败')
  }
}

function onUpdateModelId(nextId: string) {
  modelId.value = nextId
  const parsed = Number(nextId)
  if (props.task.stage === 'draft' && Number.isFinite(parsed) && parsed > 0) {
    void api.patchErasureAudioDraft(props.task.id, { agent_model_config_id: parsed }).catch(() => undefined)
  }
}

async function tryRecoverCompletedTurn(
  activeTaskId: string,
  previousMessageCount: number,
  previousPrompt: string,
): Promise<boolean> {
  try {
    const [taskRes, msgRes] = await Promise.all([
      api.erasureTask(activeTaskId),
      api.erasureAudioAgentMessages(activeTaskId),
    ])
    if (props.task.id !== activeTaskId) return false
    const serverMessages = msgRes.data ?? []
    const lastMsg = serverMessages[serverMessages.length - 1]
    const savedPrompt = (taskRes.data?.params?.prompt || '').trim()
    const hasCompletedAssistant = (
      serverMessages.length > previousMessageCount
      && lastMsg?.role === 'assistant'
      && lastMsg.status === 3
    )
    if (hasCompletedAssistant || (savedPrompt && savedPrompt !== previousPrompt.trim())) {
      messages.value = serverMessages
      const resolvedPrompt = savedPrompt || lastMsg?.prompt_change?.after || ''
      if (resolvedPrompt) {
        emit('update:currentPrompt', resolvedPrompt, false)
      }
      scrollBottom()
      return true
    }
  } catch {
    // Ignore recovery fetch error and fall through to standard error handling
  }
  return false
}

async function runTurn(options: { text: string; autoInitial?: boolean }) {
  if (busy.value || submitting.value || props.disabled) return
  if (!modelId.value) {
    notice.info(tr('请先在下方选择助手模型'))
    return
  }
  if (!options.autoInitial && !options.text.trim()) return

  const activeTaskId = props.task.id
  const previousPrompt = props.currentPrompt
  const previousMessageCount = messages.value.length
  let receivedPrompt = false
  let receivedTerminalEvent = false
  runError.value = ''
  submitting.value = true

  const controller = new AbortController()
  abortController = controller
  const streamingId = `stream-${Date.now()}`
  const startedIso = new Date().toISOString()

  const upsertStreamingAssistant = (patch: Partial<AudioAgentMessage>) => {
    const idx = messages.value.findIndex(m => m.id === streamingId)
    if (idx >= 0) {
      const existing = messages.value[idx]!
      messages.value.splice(idx, 1, { ...existing, ...patch })
    } else {
      messages.value.push({
        id: streamingId,
        role: 'assistant',
        content: '',
        status: 2,
        steps: [],
        started_at: startedIso,
        created_at: startedIso,
        ...patch,
      })
    }
  }

  busy.value = true
  submitting.value = false
  emit('runningChange', true)
  if (!options.autoInitial) {
    draft.value = ''
  }

  try {
    await api.runErasureAudioAgentTurn(
      activeTaskId,
      {
        message: options.text.trim(),
        current_prompt: props.currentPrompt,
        model_config_id: Number(modelId.value) || null,
        intent_preset: props.task.params?.intent_preset ?? 'auto_foley',
        auto_initial: Boolean(options.autoInitial),
      },
      event => {
        if (props.task.id !== activeTaskId) return
        if (event.type === 'user_message') {
          const streamIdx = messages.value.findIndex(m => m.id === streamingId)
          if (streamIdx >= 0) {
            messages.value.splice(streamIdx, 0, event.message)
          } else {
            messages.value.push(event.message)
            upsertStreamingAssistant({})
          }
          scrollBottom()
        } else if (event.type === 'steps') {
          upsertStreamingAssistant({
            steps: event.steps,
            started_at: event.started_at || startedIso,
          })
          scrollBottom()
        } else if (event.type === 'prompt_delta') {
          receivedPrompt = true
          emit('update:currentPrompt', event.prompt, true)
        } else if (event.type === 'reply_preview') {
          upsertStreamingAssistant({ content: event.content })
          scrollBottom()
        } else if (event.type === 'done') {
          receivedTerminalEvent = true
          const idx = messages.value.findIndex(m => m.id === streamingId)
          if (idx >= 0) {
            messages.value.splice(idx, 1, event.message)
          } else {
            messages.value.push(event.message)
          }
          if (event.prompt) {
            receivedPrompt = true
            emit('update:currentPrompt', event.prompt, false)
          }
          scrollBottom()
        } else if (event.type === 'error') {
          receivedTerminalEvent = true
          if (!receivedPrompt) {
            emit('update:currentPrompt', previousPrompt, false)
          }
          upsertStreamingAssistant({
            status: 4,
            finished_at: new Date().toISOString(),
          })
          runError.value = event.message
          notice.error(event.message)
        }
      },
      controller.signal,
    )
    if (!receivedTerminalEvent && !controller.signal.aborted) {
      await tryRecoverCompletedTurn(activeTaskId, previousMessageCount, previousPrompt)
    }
  } catch (error) {
    if (controller.signal.aborted) {
      upsertStreamingAssistant({
        status: 5,
        finished_at: new Date().toISOString(),
      })
    } else if (!(await tryRecoverCompletedTurn(activeTaskId, previousMessageCount, previousPrompt))) {
      if (!receivedPrompt) {
        emit('update:currentPrompt', previousPrompt, false)
      }
      const msg = error instanceof Error ? error.message : tr('创作助手生成失败')
      upsertStreamingAssistant({
        status: 4,
        finished_at: new Date().toISOString(),
      })
      runError.value = msg
      notice.error(msg)
    }
  } finally {
    if (abortController === controller) {
      abortController = null
    }
    submitting.value = false
    busy.value = false
    emit('runningChange', false)
  }
}

function stopStream(silent = false) {
  if (abortController) {
    abortController.abort()
    abortController = null
  }
  if (!silent && busy.value) {
    busy.value = false
    emit('runningChange', false)
  }
}

function selectSuggestion(text: string) {
  if (busy.value || props.disabled) return
  void runTurn({ text })
}

async function undoChange(change: AudioAgentPromptChange) {
  if (busy.value || undoBusyId.value || change.reverted) return
  undoBusyId.value = change.id
  try {
    const { data } = await api.undoErasureAudioAgentChange(props.task.id, change.id)
    messages.value = data.messages
    emit('update:currentPrompt', data.prompt, false)
    notice.success(tr('已撤销该次声音提示词修改'))
  } catch (error) {
    notice.error(error instanceof Error ? error.message : tr('撤销失败'))
  } finally {
    undoBusyId.value = null
  }
}

watch(() => props.task.id, nextId => {
  if (nextId) void loadPanelForTask(nextId)
}, { immediate: true })

onBeforeUnmount(() => {
  loadEpoch += 1
  stopStream(true)
})
</script>

<template>
  <aside
    class="video-edit-agent-panel"
    data-test="video-edit-agent-panel"
    :aria-label="tr('创作助手')"
    @keydown.esc.stop="emit('close')"
  >
    <header class="video-edit-agent-panel__header">
      <div class="video-edit-agent-panel__title">
        <Bot :size="18" aria-hidden="true" />
        <strong>{{ tr('创作助手') }}</strong>
        <span class="video-edit-agent-panel__skill-chip">seed-audio-1-5-pe</span>
      </div>
      <div class="video-edit-agent-panel__header-actions">
        <AppButton
          v-if="bubbles.length"
          size="xs"
          icon-only
          :aria-label="allCollapsed ? tr('展开全部消息') : tr('折叠全部消息')"
          :title="allCollapsed ? tr('展开全部消息') : tr('折叠全部消息')"
          @click="toggleAllMessages"
        >
          <ChevronsUpDown :size="15" />
        </AppButton>
        <AppButton
          size="xs"
          icon-only
          :aria-label="tr('关闭创作助手')"
          data-test="close-agent-panel"
          @click="emit('close')"
        >
          <X :size="18" />
        </AppButton>
      </div>
    </header>

    <div class="video-edit-agent-panel__context">
      <Volume2 :size="13" aria-hidden="true" />
      <span :title="contextBadgeText">{{ contextBadgeText }}</span>
    </div>

    <div v-if="loading" class="video-edit-agent-panel__state" role="status">
      <RefreshCcw class="spin" :size="18" aria-hidden="true" />
      <span>{{ tr('正在连接声音创作助手…') }}</span>
    </div>

    <div v-else-if="loadError" class="video-edit-agent-panel__state is-error" role="alert">
      <p>{{ loadError }}</p>
      <AppButton size="xs" variant="secondary" @click="loadPanelForTask(task.id)">
        {{ tr('重新加载') }}
      </AppButton>
    </div>

    <div
      v-else-if="capabilities && !capabilities.enabled"
      class="video-edit-agent-panel__state"
      role="status"
    >
      <p>{{ tr('暂未配置可用的文本或视觉助手模型，你可以在左侧手动编写声音增强提示词，或先在模型配置中启用助手模型。') }}</p>
    </div>

    <div v-else-if="!bubbles.length" class="video-edit-agent-panel__welcome">
      <span class="video-edit-agent-panel__welcome-icon"><Bot :size="26" /></span>
      <strong>{{ tr('看片定制声音增强提示词') }}</strong>
      <p>
        {{ modelId
          ? tr('自动读取视频关键画面与官方 seed-audio-1-5-pe 技能，生成并修改左侧的声音增强提示词；你也可以随时在左侧手动编辑。')
          : tr('请先在下方选择你要使用的助手模型，然后点击下方快捷建议或输入要求生成具体的声音增强提示词。') }}
      </p>
      <button
        v-for="suggestion in quickSuggestions"
        :key="suggestion"
        type="button"
        class="video-edit-agent-panel__suggestion"
        :disabled="busy || disabled"
        @click="selectSuggestion(suggestion)"
      >
        {{ suggestion }}
      </button>
      <span>{{ tr('每次修改都会实时同步到左侧并支持一键撤销，确认无误后再开始合成计费。') }}</span>
    </div>

    <BubbleList
      v-else
      ref="messageList"
      class="video-edit-agent-panel__messages"
      :list="bubbles"
      :virtual="false"
      :auto-scroll="true"
      :show-back-button="true"
      max-height="100%"
    >
      <template #content="{ item }">
        <AgentDisclosure
          class="video-edit-agent-panel__message-group"
          :class="{ 'is-assistant': item.role === 'assistant' }"
          :title="item.role === 'user' ? tr('你') : tr('创作助手')"
          :summary="item.preview"
          :open="messageIsOpen(item)"
          @update:open="toggleMessage(item.id, $event)"
        >
          <AgentRunActivity
            v-if="item.role === 'assistant' && ([1, 2, 6].includes(item.status) || item.steps?.length || item.started_at)"
            :status="item.status"
            :steps="item.steps"
            :started-at="item.started_at || item.created_at"
            :finished-at="item.finished_at"
            :status-text="tr('正在读取视频画面并生成声音提示词')"
            @stream-update="scrollBottom"
          />

          <div v-if="item.paragraphs.length" class="video-edit-agent-panel__message">
            <p v-for="(paragraph, index) in item.paragraphs" :key="index">{{ paragraph }}</p>
          </div>

          <p
            v-if="item.role === 'assistant' && (item.status === 4 || item.status === 5)"
            class="video-edit-agent-panel__round-status"
          >
            {{ item.status === 5 ? tr('本轮已停止') : tr('本轮未完成') }}
          </p>

          <section
            v-if="item.prompt_change"
            class="audio-prompt-change-card"
            data-test="audio-prompt-change-card"
            :aria-label="tr('声音提示词修改记录')"
          >
            <AgentDisclosure
              :open="changeIsOpen(item.prompt_change.id)"
              :title="item.prompt_change.reverted ? tr('已撤销 · 声音增强提示词') : tr('已更新 · 左侧声音增强提示词')"
              :summary="tr('查看差异')"
              @update:open="toggleChange(item.prompt_change.id, $event)"
            >
              <template #actions>
                <AppButton
                  v-if="!item.prompt_change.reverted && !busy && !disabled"
                  size="xs"
                  icon-only
                  data-test="undo-audio-prompt-change"
                  :loading="undoBusyId === item.prompt_change.id"
                  :aria-label="tr('撤销这次修改')"
                  :title="tr('撤销这次修改')"
                  @click="undoChange(item.prompt_change)"
                >
                  <CornerUpLeft :size="13" />
                </AppButton>
              </template>
              <div class="audio-prompt-change-card__details">
                <template v-if="item.prompt_change.before">
                  <label>{{ tr('修改前') }}</label>
                  <pre>{{ item.prompt_change.before }}</pre>
                </template>
                <label>{{ item.prompt_change.before ? tr('修改后') : tr('生成内容') }}</label>
                <pre>{{ item.prompt_change.after }}</pre>
              </div>
            </AgentDisclosure>
          </section>

          <AgentUsageDetails
            v-if="item.role === 'assistant' && item.usage"
            :usage="item.usage"
          />
        </AgentDisclosure>
      </template>
      <template #backToBottom="{ unreadCount, scrollToBottom }">
        <AppButton size="xs" variant="secondary" @click="scrollToBottom()">
          {{ unreadCount ? tr('{p0} 条新消息', { p0: unreadCount }) : tr('回到最新') }}
        </AppButton>
      </template>
    </BubbleList>

    <footer v-if="!loading && capabilities?.enabled" class="video-edit-agent-panel__footer">
      <p v-if="runError && !busy" class="video-edit-agent-panel__error" role="alert">
        <span>{{ runError }}</span>
        <AppButton
          v-if="!currentPrompt.trim()"
          size="xs"
          variant="secondary"
          @click="runTurn({ text: '', autoInitial: true })"
        >
          {{ tr('重试生成') }}
        </AppButton>
      </p>

      <div v-if="bubbles.length && !busy" class="video-edit-agent-panel__quick-chips">
        <button
          type="button"
          class="video-edit-agent-panel__chip"
          :disabled="disabled"
          @click="selectSuggestion(tr('去掉背景配乐，只保留真实环境底声与动作音效'))"
        >
          {{ tr('不要背景配乐') }}
        </button>
        <button
          type="button"
          class="video-edit-agent-panel__chip"
          :disabled="disabled"
          @click="selectSuggestion(tr('让人声对白更清晰居前，压低环境与混响'))"
        >
          {{ tr('突出对白清晰') }}
        </button>
        <button
          type="button"
          class="video-edit-agent-panel__chip"
          :disabled="disabled"
          @click="selectSuggestion(tr('加强动作接触与材质细节音效'))"
        >
          {{ tr('强化动作拟音') }}
        </button>
      </div>

      <AgentComposer
        v-model="draft"
        :model-id="modelId"
        :models="capabilities.models"
        :disabled="disabled || loading || !capabilities.enabled"
        :busy="busy"
        :submitting="submitting"
        @update:model-id="onUpdateModelId"
        @submit="runTurn({ text: $event })"
        @stop="stopStream()"
      />
      <p class="video-edit-agent-panel__boundary">
        <span>{{ tr('自动同步左侧提示词 · 可随时手动改或撤销') }}</span>
        <span>{{ tr('Enter 发送 · Shift + Enter 换行') }}</span>
      </p>
    </footer>
  </aside>
</template>

<style scoped>
.video-edit-agent-panel {
  --el-color-primary: var(--app-accent);
  --el-bg-color: var(--app-surface);
  --el-bg-color-overlay: var(--app-surface);
  --el-fill-color: var(--app-surface-muted);
  --el-fill-color-light: var(--app-surface-muted);
  --el-fill-color-blank: var(--app-surface);
  --el-text-color-primary: var(--app-text);
  --el-text-color-regular: var(--app-text-secondary);
  --el-border-color: var(--app-border);
  --el-border-color-light: var(--app-border);
  --el-border-radius-base: 10px;
  --el-font-size-base: 13px;
  --el-font-line-height-primary: 1.65;
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
  height: 100%;
  border-left: 1px solid var(--app-border);
  color: var(--app-text);
  background: var(--app-surface);
  overflow: hidden;
  font-size: 13px;
}

.video-edit-agent-panel__header {
  display: flex;
  flex-shrink: 0;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  min-height: 44px;
  padding: 6px 12px;
  border-bottom: 1px solid var(--app-border);
}

.video-edit-agent-panel__title {
  display: flex;
  align-items: center;
  gap: 7px;
  min-width: 0;
}

.video-edit-agent-panel__title > svg {
  flex: 0 0 auto;
  color: var(--app-accent);
}

.video-edit-agent-panel__skill-chip {
  display: inline-flex;
  align-items: center;
  height: 19px;
  padding: 0 6px;
  border: 1px solid color-mix(in srgb, var(--app-accent) 26%, var(--app-border));
  border-radius: 999px;
  color: var(--app-accent);
  background: var(--app-accent-soft);
  font-size: 10.5px;
  font-weight: 650;
  white-space: nowrap;
}

.video-edit-agent-panel__header-actions {
  display: flex;
  flex-shrink: 0;
  align-items: center;
  gap: 4px;
}

.video-edit-agent-panel__context {
  display: flex;
  flex-shrink: 0;
  align-items: center;
  gap: 6px;
  min-width: 0;
  padding: 5px 12px;
  border-bottom: 1px solid var(--app-border);
  color: var(--app-text-muted);
  font-size: 11px;
}

.video-edit-agent-panel__context > svg {
  flex: 0 0 auto;
  color: var(--app-accent);
}

.video-edit-agent-panel__context > span {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.video-edit-agent-panel__state {
  flex: 1;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 10px;
  padding: 24px;
  color: var(--app-text-secondary);
  font-size: 12.5px;
  line-height: 1.6;
  text-align: center;
}

.video-edit-agent-panel__state.is-error {
  color: var(--creation-danger);
}

.video-edit-agent-panel__welcome {
  flex: 1;
  min-height: 0;
  overflow: auto;
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  justify-content: safe center;
  padding: 22px 20px;
  gap: 12px;
}

.video-edit-agent-panel__welcome-icon {
  flex-shrink: 0;
  display: grid;
  width: 46px;
  height: 46px;
  place-items: center;
  color: var(--app-accent);
  border-radius: 14px;
  background: var(--app-accent-soft);
}

.video-edit-agent-panel__welcome > strong {
  font-size: 16px;
}

.video-edit-agent-panel__welcome > p {
  margin: 0;
  color: var(--app-text-secondary);
  font-size: 12.5px;
  line-height: 1.7;
}

.video-edit-agent-panel__welcome > span {
  color: var(--app-text-muted);
  font-size: 11.5px;
  line-height: 1.5;
}

.video-edit-agent-panel__suggestion {
  width: 100%;
  padding: 10px 12px;
  text-align: left;
  color: var(--app-text-secondary);
  border: 1px solid var(--app-border);
  border-radius: 10px;
  background: var(--app-surface);
  font: inherit;
  font-size: 12px;
  line-height: 1.55;
  cursor: pointer;
  transition: color .15s ease, border-color .15s ease, background-color .15s ease;
}

.video-edit-agent-panel__suggestion:hover:not(:disabled) {
  color: var(--app-accent);
  background: var(--app-accent-soft);
  border-color: var(--app-accent);
}

.video-edit-agent-panel__suggestion:disabled {
  opacity: .55;
  cursor: not-allowed;
}

.video-edit-agent-panel__messages {
  flex: 1;
  min-width: 0;
  min-height: 0;
  padding: 8px 12px;
  overflow-y: auto;
  overflow-x: hidden;
}

.video-edit-agent-panel__message-group.is-assistant :deep(.agent-disclosure__toggle) {
  width: fit-content;
  flex: none;
  font-size: 12px;
}

.video-edit-agent-panel__message-group.is-assistant :deep(.agent-disclosure__title) {
  color: var(--app-text);
  font-weight: 600;
}

.video-edit-agent-panel__message-group.is-assistant :deep(.agent-disclosure__body) {
  padding: 2px 0 0;
}

.video-edit-agent-panel__message {
  overflow-wrap: anywhere;
  line-height: 1.65;
}

.video-edit-agent-panel__message p {
  margin: 0;
  white-space: pre-wrap;
}

.video-edit-agent-panel__message p + p {
  margin-top: 6px;
}

.video-edit-agent-panel__round-status {
  margin: 6px 0;
  color: var(--app-text-secondary);
  font-size: 11px;
}

.audio-prompt-change-card {
  margin-top: 6px;
  padding: 0 8px;
  border: 1px solid var(--app-border);
  border-radius: 8px;
  background: var(--app-surface);
  font-size: 12px;
}

.audio-prompt-change-card__details {
  margin: 2px 0 4px;
}

.audio-prompt-change-card__details label {
  display: block;
  margin: 6px 0 3px;
  color: var(--app-text-secondary);
  font-size: 11px;
}

.audio-prompt-change-card__details pre {
  max-height: 180px;
  overflow: auto;
  margin: 0;
  padding: 8px;
  border-radius: 6px;
  background: var(--app-surface-muted);
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  font: inherit;
  font-size: 11.5px;
  line-height: 1.55;
}

.video-edit-agent-panel__footer {
  flex-shrink: 0;
  margin-top: auto;
  padding: 6px 10px 8px;
  border-top: 1px solid var(--app-border);
  background: var(--app-surface);
}

.video-edit-agent-panel__error {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin: 0 0 6px;
  padding-left: 8px;
  border-left: 3px solid var(--creation-danger);
  color: var(--app-text);
  font-size: 11.5px;
}

.video-edit-agent-panel__quick-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
  margin-bottom: 6px;
}

.video-edit-agent-panel__chip {
  height: 24px;
  padding: 0 9px;
  border: 1px solid var(--app-border);
  border-radius: 999px;
  color: var(--app-text-secondary);
  background: var(--app-surface-muted);
  font: inherit;
  font-size: 11px;
  font-weight: 550;
  cursor: pointer;
  transition: color .15s ease, border-color .15s ease, background-color .15s ease;
}

.video-edit-agent-panel__chip:hover:not(:disabled) {
  color: var(--app-accent);
  border-color: var(--app-accent);
  background: var(--app-accent-soft);
}

.video-edit-agent-panel__chip:disabled {
  opacity: .55;
  cursor: not-allowed;
}

.video-edit-agent-panel__boundary {
  display: flex;
  justify-content: space-between;
  gap: 6px;
  margin: 5px 2px 0;
  color: var(--app-text-muted);
  font-size: 10px;
}

.video-edit-agent-panel :deep(.elx-bubble-list__list) { gap: 10px; }
.video-edit-agent-panel :deep(.elx-bubble__content) { padding: 2px 8px; border-radius: 9px; min-height: 0; white-space: normal; }
.video-edit-agent-panel :deep(.elx-bubble--start .elx-bubble__content-wrapper .elx-bubble__content) { width: 100%; padding: 0; border: 0; border-radius: 0; min-height: 0; background: transparent; box-shadow: none; }
.video-edit-agent-panel :deep(.elx-bubble__footer:empty) { display: none; }
.video-edit-agent-panel :deep(.elx-bubble__content-wrapper) { gap: 0; }
.video-edit-agent-panel :deep(.elx-bubble--end .agent-disclosure__summary) { color: var(--app-text); }
.video-edit-agent-panel :deep(.elx-bubble__avatar-placeholder) { display: none; }
.video-edit-agent-panel :deep(.elx-bubble__content-wrapper),
.video-edit-agent-panel :deep(.elx-bubble__content) { min-width: 0; max-width: 100%; }
.video-edit-agent-panel :deep(.elx-bubble__footer) { min-width: 0; width: 100%; max-width: 100%; }
.video-edit-agent-panel :deep(.elx-bubble__content--filled) { background: var(--app-accent-soft); }
.video-edit-agent-panel :deep([contenteditable]) { color: var(--app-text); max-height: 140px; overflow-y: auto; }

.spin { animation: spin .9s linear infinite; }
@keyframes spin { to { transform: rotate(360deg); } }

@media (max-width: 980px) {
  .video-edit-agent-panel {
    border-left: 0;
    border-top: 1px solid var(--app-border);
    min-height: 440px;
  }
}
@media (prefers-reduced-motion: reduce) {
  .spin { animation: none; }
}
</style>
