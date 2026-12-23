<script setup lang="ts">
import { tr } from '@/i18n'
import AppSelect from '@/components/AppSelect.vue'
import { toGroupedSelectOption } from '@/shared/groupedModelOptions'

import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { XSender } from 'vue-element-plus-x'
import { ArrowUp, Blocks, LoaderCircle, Square } from 'lucide-vue-next'
import type { CreativeSkill } from './skillsApi'
import type { AgentCapabilities } from './types'

const MIN_PROMPT_HEIGHT = 60
const MAX_PROMPT_HEIGHT = 240

const props = defineProps<{
  modelValue: string
  modelId: string
  models: AgentCapabilities['models']
  slashSkills?: CreativeSkill[]
  disabled: boolean
  busy: boolean
  submitting: boolean
}>()
const emit = defineEmits<{
  'update:modelValue': [value: string]
  'update:modelId': [value: string]
  'select-skill': [skill: CreativeSkill]
  submit: [text: string]
  stop: []
}>()
const root = ref<HTMLElement | null>(null)
const sender = ref<InstanceType<typeof XSender> | null>(null)
const canSend = computed(() => !props.disabled && !props.busy && !props.submitting && Boolean(props.modelId && props.modelValue.trim()))
const promptHeight = ref(MIN_PROMPT_HEIGHT)
const slash = ref<{ start: number; query: string } | null>(null)
const slashIndex = ref(0)

const slashCandidates = computed(() => {
  const list = props.slashSkills ?? []
  if (!slash.value || !list.length) return []
  const q = slash.value.query.trim().toLocaleLowerCase()
  if (!q) return list
  return list.filter(skill => `${skill.name} ${skill.description || ''}`.toLocaleLowerCase().includes(q))
})

const activeSlashIndex = computed(() =>
  Math.min(Math.max(slashIndex.value, 0), Math.max(slashCandidates.value.length - 1, 0)),
)

let resizeOrigin: { startY: number; startHeight: number } | null = null
function startPromptResize(event: PointerEvent) {
  if (props.disabled) return
  event.preventDefault()
  resizeOrigin = { startY: event.clientY, startHeight: promptHeight.value }
  try { (event.currentTarget as HTMLElement)?.setPointerCapture?.(event.pointerId) } catch { /* ignore */ }
}
function movePromptResize(event: PointerEvent) {
  if (!resizeOrigin) return
  const next = resizeOrigin.startHeight + (resizeOrigin.startY - event.clientY)
  promptHeight.value = Math.min(MAX_PROMPT_HEIGHT, Math.max(MIN_PROMPT_HEIGHT, Math.ceil(next)))
}
function endPromptResize(event: PointerEvent) {
  resizeOrigin = null
  try { (event.currentTarget as HTMLElement)?.releasePointerCapture?.(event.pointerId) } catch { /* ignore */ }
}

function updateSlashDetection(value: string) {
  const match = /(^|\s)[/、]([^\s/、]*)$/.exec(value)
  if (match && (props.slashSkills?.length ?? 0) > 0) {
    slash.value = { start: match.index + match[1]!.length, query: match[2]! }
    slashIndex.value = 0
  } else {
    slash.value = null
  }
}

function applySlashSkill(skill: CreativeSkill) {
  const current = props.modelValue
  const next = slash.value
    ? `${current.slice(0, slash.value.start)}${current.slice(slash.value.start + 1 + slash.value.query.length)}`.replace(/\s{2,}/g, ' ')
    : current
  slash.value = null
  slashIndex.value = 0
  emit('update:modelValue', next.trimStart())
  emit('select-skill', skill)
  void nextTick(() => focus())
}

function onSlashKeyCapture(event: KeyboardEvent) {
  if (!slash.value || !slashCandidates.value.length) return
  if (event.isComposing || event.keyCode === 229) return
  if (event.key === 'ArrowDown') {
    event.preventDefault()
    event.stopPropagation()
    slashIndex.value = Math.min(activeSlashIndex.value + 1, slashCandidates.value.length - 1)
  } else if (event.key === 'ArrowUp') {
    event.preventDefault()
    event.stopPropagation()
    slashIndex.value = Math.max(activeSlashIndex.value - 1, 0)
  } else if (event.key === 'Enter' || event.key === 'Tab') {
    event.preventDefault()
    event.stopPropagation()
    const picked = slashCandidates.value[activeSlashIndex.value]
    if (picked) applySlashSkill(picked)
  } else if (event.key === 'Escape') {
    event.preventDefault()
    event.stopPropagation()
    slash.value = null
  }
}
let observer: MutationObserver | null = null
let ready = false
let restoring = false

function changed() {
  if (ready && !restoring) {
    const text = sender.value?.getModelValue().text ?? ''
    emit('update:modelValue', text)
    updateSlashDetection(text)
  }
}

async function restore() {
  const editor = sender.value?.getSender()
  if (!ready || !editor || restoring || sender.value?.getModelValue().text === props.modelValue) return
  restoring = true
  try {
    // setText inserts at the caret. Reset replaces content and clears the previous
    // conversation's undo history without emitting its temporary empty state.
    while (ready) {
      const text = props.modelValue
      await editor.reset({ clearHistory: true, chatNode: text.split('\n').map(line => [{ type: 'Write', text: line }]) })
      if (props.modelValue === text) break
    }
  } finally {
    restoring = false
  }
}

function submit() {
  if (canSend.value) emit('submit', props.modelValue.trim())
}

function focus() { sender.value?.focus('last') }
defineExpose({ focus })
watch(() => props.modelValue, restore)

onMounted(async () => {
  await nextTick()
  // The library creates its editor asynchronously and has no accessible input props.
  function initialize() {
    const editor = root.value?.querySelector('[contenteditable]')
    if (!editor || !sender.value?.getSender()) return
    editor.setAttribute('role', 'textbox')
    editor.setAttribute('aria-label', tr('创作要求'))
    editor.setAttribute('aria-multiline', 'true')
    ready = true
    observer?.disconnect()
    restore()
  }
  observer = new MutationObserver(initialize)
  if (root.value) observer.observe(root.value, { childList: true, subtree: true, attributes: true, attributeFilter: ['contenteditable'] })
  initialize()
})
onBeforeUnmount(() => { ready = false; observer?.disconnect() })
</script>

<template>
  <div ref="root" class="agent-composer" @keydown.capture="onSlashKeyCapture">
    <button
      type="button"
      role="separator"
      aria-orientation="horizontal"
      :aria-label="tr('调整输入框高度')"
      class="agent-composer__resize"
      @pointerdown="startPromptResize"
      @pointermove="movePromptResize"
      @pointerup="endPromptResize"
      @pointercancel="endPromptResize"
    >
      <span />
    </button>

    <slot name="context" />

    <div class="agent-composer__editor-wrap">
      <div v-if="slash && slashCandidates.length" class="agent-composer__slash-menu" role="listbox" :aria-label="tr('技能快捷选择')" @mousedown.prevent>
        <button
          v-for="(skill, idx) in slashCandidates"
          :key="`${skill.task}:${skill.id}`"
          type="button"
          role="option"
          class="agent-composer__slash-item"
          :class="{ 'is-active': idx === activeSlashIndex }"
          :aria-selected="idx === activeSlashIndex"
          @mouseenter="slashIndex = idx"
          @click="applySlashSkill(skill)"
        >
          <Blocks :size="14" class="agent-composer__slash-icon" aria-hidden="true" />
          <span class="agent-composer__slash-name">{{ skill.builtin ? tr(skill.name) : skill.name }}</span>
          <span v-if="skill.description" class="agent-composer__slash-desc">{{ skill.description }}</span>
        </button>
      </div>

      <XSender
        ref="sender"
        :placeholder="tr('说说你想怎么改，输入 / 选择技能…')"
        :custom-style="{ minHeight: `${promptHeight}px`, maxHeight: '240px', padding: '2px 2px' }"
        :max-length="8000"
        :disabled="disabled || submitting"
        :loading="busy"
        submit-type="enter"
        :auto-focus="false"
        :tip-config="false"
        @change="changed"
        @submit="submit"
        @cancel="emit('stop')"
      >
        <template #action-list><span /></template>
        <template #footer>
          <div class="agent-composer__tools">
            <div class="agent-composer__choices">
              <slot name="tools" />
            </div>
            <div class="agent-composer__submit">
              <AppSelect
                class="agent-composer__model"
                density="compact"
                variant="ghost"
                align="end"
                :model-value="modelId"
                :placeholder="tr('选择助手模型')"
                :options="models.length ? models.map(model => toGroupedSelectOption(model)) : [{ value: '', label: tr('尚无可用模型') }]"
                :ariaLabel="tr('助手模型')"
                :disabled="busy || submitting || !models.length"
                @update:model-value="emit('update:modelId', $event)"
              />
              <button
                v-if="busy"
                type="button"
                class="agent-composer__stop"
                :aria-label="tr('停止创作助手')"
                :title="tr('停止本轮')"
                @click="emit('stop')"
              >
                <Square :size="11" fill="currentColor" aria-hidden="true" />
              </button>
              <button
                type="button"
                class="agent-composer__send"
                :class="{ 'is-ready': canSend || submitting }"
                :aria-label="tr('发送创作要求')"
                :disabled="!canSend"
                @click="submit"
              >
                <LoaderCircle v-if="submitting" :size="14" class="is-spin" aria-hidden="true" />
                <ArrowUp v-else :size="15" aria-hidden="true" />
              </button>
            </div>
          </div>
        </template>
      </XSender>
    </div>
  </div>
</template>

<style scoped>
.agent-composer {
  position: relative;
  min-width: 0;
  padding: 2px 12px 10px;
  border: 1px solid color-mix(in srgb, var(--app-text) 12%, transparent);
  border-radius: 20px;
  background: color-mix(in srgb, var(--app-text) 3%, var(--app-surface));
  transition: border-color 0.18s ease, background-color 0.18s ease;
}
.agent-composer:focus-within {
  border-color: color-mix(in srgb, var(--app-accent) 44%, var(--app-surface));
}
.agent-composer__resize {
  display: grid;
  place-items: center;
  width: 100%;
  height: 12px;
  padding: 0;
  border: 0;
  background: transparent;
  color: color-mix(in srgb, var(--app-text) 48%, var(--app-surface));
  cursor: ns-resize;
  touch-action: none;
}
.agent-composer__resize > span {
  width: 34px;
  height: 3px;
  border-radius: 999px;
  background: color-mix(in srgb, currentColor 28%, transparent);
  transition: width 0.15s ease, background-color 0.15s ease;
}
.agent-composer__resize:hover > span,
.agent-composer__resize:active > span {
  width: 46px;
  background: color-mix(in srgb, currentColor 65%, transparent);
}
.agent-composer__editor-wrap {
  position: relative;
  min-width: 0;
}
.agent-composer__slash-menu {
  position: absolute;
  bottom: calc(100% + 8px);
  left: 0;
  z-index: 40;
  width: min(320px, 100%);
  max-height: 230px;
  overflow-y: auto;
  padding: 6px;
  border-radius: 16px;
  background: var(--app-surface-raised, var(--app-surface));
  box-shadow: 0 18px 44px rgb(0 0 0 / 28%), 0 0 0 1px color-mix(in srgb, var(--app-text) 9%, transparent);
}
.agent-composer__slash-item {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  min-width: 0;
  padding: 7px 9px;
  border: 0;
  border-radius: 9px;
  background: transparent;
  color: var(--app-text);
  font: inherit;
  font-size: 12px;
  text-align: left;
  cursor: pointer;
}
.agent-composer__slash-item.is-active,
.agent-composer__slash-item:hover {
  background: color-mix(in srgb, var(--app-text) 7%, transparent);
}
.agent-composer__slash-icon {
  flex: none;
  opacity: 0.65;
}
.agent-composer__slash-name {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-weight: 560;
}
.agent-composer__slash-desc {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  opacity: 0.52;
}
.agent-composer :deep(.elx-x-sender) { border: 0; border-radius: inherit; background: transparent; box-shadow: none; }
.agent-composer :deep(.elx-x-sender::after) { display: none; }
.agent-composer :deep(.elx-x-sender__content) { padding: 0; }
.agent-composer :deep(.elx-x-sender__chat-room) { min-height: 60px; }
.agent-composer :deep(.elx-x-sender__action-list) { display: none; }
.agent-composer :deep(.elx-x-sender__footer) { border: 0; padding: 0; }
.agent-composer :deep([contenteditable]) {
  color: var(--app-text);
  min-height: 60px;
  max-height: 240px;
  overflow-y: auto;
  font-size: 13.5px;
  font-weight: 400;
  line-height: 1.55;
}
.agent-composer :deep(.chat-placeholder-wrap) {
  color: color-mix(in srgb, var(--app-text) 46%, var(--app-surface)) !important;
  font-weight: 400 !important;
  font-size: 13.5px;
}
.agent-composer__tools {
  display: flex;
  min-width: 0;
  flex-wrap: nowrap;
  align-items: center;
  gap: 4px;
  margin-top: 6px;
}
.agent-composer__choices {
  display: flex;
  min-width: 0;
  flex: 1 1 auto;
  flex-wrap: nowrap;
  align-items: center;
  gap: 2px;
}
.agent-composer__submit {
  display: flex;
  min-width: 0;
  flex: 0 1 auto;
  align-items: center;
  justify-content: flex-end;
  gap: 4px;
  margin-left: auto;
}
.agent-composer__model {
  max-width: 172px;
}
.agent-composer__stop {
  display: grid;
  place-items: center;
  flex: none;
  width: 28px;
  height: 28px;
  padding: 0;
  border: 1px solid color-mix(in srgb, var(--app-text) 16%, transparent);
  border-radius: 999px;
  background: transparent;
  color: #ef4444;
  cursor: pointer;
  transition: background-color 0.15s ease, border-color 0.15s ease;
}
.agent-composer__stop:hover {
  border-color: color-mix(in srgb, #ef4444 45%, transparent);
  background: color-mix(in srgb, #ef4444 9%, transparent);
}
.agent-composer__send {
  display: grid;
  place-items: center;
  flex: none;
  width: 28px;
  height: 28px;
  padding: 0;
  border: 0;
  border-radius: 999px;
  background: color-mix(in srgb, var(--app-text) 6%, transparent);
  color: color-mix(in srgb, var(--app-text) 42%, var(--app-surface));
  cursor: pointer;
  transition: background-color 0.15s ease, color 0.15s ease, transform 0.15s ease;
}
.agent-composer__send:disabled {
  cursor: not-allowed;
}
.agent-composer__send.is-ready {
  background: var(--app-accent, #7c5cf6);
  color: #fff;
}
.agent-composer__send:active:not(:disabled) {
  transform: scale(0.94);
}
.is-spin {
  animation: composer-spin 1s linear infinite;
}
@keyframes composer-spin {
  to {
    transform: rotate(360deg);
  }
}
@media (prefers-reduced-motion: reduce) {
  .agent-composer,
  .agent-composer__send,
  .agent-composer__resize > span {
    transition: none;
  }
  .is-spin {
    animation: none;
  }
}
</style>
