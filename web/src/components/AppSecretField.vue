<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { Eye, EyeOff, LoaderCircle } from 'lucide-vue-next'
import { tr } from '@/i18n'
import { notice } from '@/shared/notice'

const MASK_SINGLE = '••••••••••••••••••••••••'
const MASK_MULTI = '••••••••••••••••••••••••••••••••••••••••'

const props = withDefaults(defineProps<{
  modelValue: string
  ariaLabel?: string
  placeholder?: string
  configured?: boolean
  multiline?: boolean
  rows?: number
  mono?: boolean
  disabled?: boolean
  autocomplete?: string
  revealFetcher?: () => Promise<string>
}>(), {
  ariaLabel: '',
  placeholder: '',
  configured: false,
  multiline: false,
  rows: 3,
  mono: true,
  disabled: false,
  autocomplete: 'new-password',
  revealFetcher: undefined,
})

const emit = defineEmits<{
  'update:modelValue': [value: string]
}>()

const revealed = ref(false)
const loadingReveal = ref(false)
const loadedSecret = ref('')
const hasEdited = ref(false)
const focused = ref(false)

watch(
  () => [props.configured, props.modelValue] as const,
  ([isConfigured, val], prev) => {
    if (!val && isConfigured && prev && prev[1] !== '') {
      // Reset after form save reloads masked server state
      hasEdited.value = false
      revealed.value = false
      loadedSecret.value = ''
    }
  },
)

const showingStoredPlaceholderMask = computed(() =>
  !hasEdited.value && !props.modelValue && props.configured && !revealed.value && !focused.value,
)

const effectivePlaceholder = computed(() => {
  if (props.configured && !hasEdited.value && !props.modelValue) {
    return tr('密钥已配置，留空保持不变')
  }
  return props.placeholder
})

const singleInputValue = computed(() => {
  if (showingStoredPlaceholderMask.value) return MASK_SINGLE
  if (!hasEdited.value && !props.modelValue && props.configured && revealed.value) {
    return loadedSecret.value
  }
  return props.modelValue
})

const multiInputValue = computed(() => {
  if (showingStoredPlaceholderMask.value) return MASK_MULTI
  if (!hasEdited.value && !props.modelValue && props.configured && revealed.value) {
    return loadedSecret.value
  }
  if (!revealed.value && !focused.value && props.modelValue) {
    return '•'.repeat(Math.min(72, Math.max(24, props.modelValue.length)))
  }
  return props.modelValue
})

function onFocus() {
  focused.value = true
}

function onBlur() {
  focused.value = false
}

function onInput(event: Event) {
  const target = event.target as HTMLInputElement | HTMLTextAreaElement
  hasEdited.value = true
  emit('update:modelValue', target.value)
}

async function toggleReveal() {
  if (props.disabled || loadingReveal.value) return
  if (revealed.value) {
    revealed.value = false
    return
  }
  if (!hasEdited.value && !props.modelValue && props.configured && !loadedSecret.value && props.revealFetcher) {
    loadingReveal.value = true
    try {
      loadedSecret.value = await props.revealFetcher()
      revealed.value = true
    } catch (error) {
      notice.error(error instanceof Error ? error.message : tr('读取敏感配置失败'))
    } finally {
      loadingReveal.value = false
    }
    return
  }
  revealed.value = true
}
</script>

<template>
  <div
    class="app-secret-field"
    :class="{
      'is-multiline': multiline,
      'is-revealed': revealed,
      'is-disabled': disabled,
      'is-mono': mono && revealed,
    }"
  >
    <textarea
      v-if="multiline"
      class="app-secret-field__textarea"
      :class="{ 'is-masked': !revealed }"
      :rows="rows"
      :value="multiInputValue"
      :placeholder="effectivePlaceholder"
      :aria-label="ariaLabel || undefined"
      :disabled="disabled"
      spellcheck="false"
      autocomplete="off"
      @focus="onFocus"
      @blur="onBlur"
      @input="onInput"
    />
    <input
      v-else
      class="app-secret-field__input"
      :type="revealed ? 'text' : 'password'"
      :value="singleInputValue"
      :placeholder="effectivePlaceholder"
      :aria-label="ariaLabel || undefined"
      :disabled="disabled"
      :autocomplete="autocomplete"
      autocapitalize="none"
      spellcheck="false"
      @focus="onFocus"
      @blur="onBlur"
      @input="onInput"
    />

    <button
      type="button"
      class="app-secret-field__toggle"
      :disabled="disabled || loadingReveal"
      :aria-label="revealed ? tr('隐藏敏感内容') : tr('点击查看敏感内容')"
      :title="revealed ? tr('隐藏敏感内容') : tr('点击查看敏感内容')"
      :aria-pressed="revealed"
      data-test="secret-field-toggle"
      @click="toggleReveal"
    >
      <LoaderCircle v-if="loadingReveal" :size="15" class="app-secret-field__spin" />
      <EyeOff v-else-if="revealed" :size="15" />
      <Eye v-else :size="15" />
    </button>
  </div>
</template>

<style scoped>
.app-secret-field {
  position: relative;
  display: flex;
  width: 100%;
  min-width: 0;
  align-items: center;
}

.app-secret-field__input,
.app-secret-field__textarea {
  width: 100%;
  min-width: 0;
  padding: 9px 38px 9px 12px;
  border: 1px solid var(--app-border, #dfe2ec);
  border-radius: 10px;
  background: var(--app-surface-muted, #f8f9fc);
  color: var(--app-text, #252937);
  font: inherit;
  font-size: 12.5px;
  transition: border-color 0.15s ease, box-shadow 0.15s ease, background-color 0.15s ease;
}

.app-secret-field__input {
  height: 38px;
  padding-block: 0;
}

.app-secret-field__input[type='password'] {
  letter-spacing: 0.12em;
}

.app-secret-field__input[type='password']:placeholder-shown {
  letter-spacing: normal;
}

.app-secret-field.is-mono .app-secret-field__input,
.app-secret-field.is-mono .app-secret-field__textarea {
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-size: 12px;
}

.app-secret-field__textarea {
  line-height: 1.55;
  resize: vertical;
}

.app-secret-field__textarea.is-masked {
  -webkit-text-security: disc;
  letter-spacing: 0.1em;
}

.app-secret-field__textarea.is-masked:placeholder-shown {
  -webkit-text-security: none;
  letter-spacing: normal;
}

.app-secret-field__input:focus,
.app-secret-field__textarea:focus {
  outline: none;
  border-color: var(--app-accent, #5b5cf6);
  background: var(--app-surface, #fff);
  box-shadow: 0 0 0 3px color-mix(in srgb, var(--app-accent, #5b5cf6) 12%, transparent);
}

.app-secret-field__toggle {
  position: absolute;
  right: 5px;
  top: 50%;
  transform: translateY(-50%);
  display: inline-grid;
  width: 28px;
  height: 28px;
  place-items: center;
  border: 0;
  border-radius: 7px;
  background: transparent;
  color: var(--app-text-muted, #848a9a);
  cursor: pointer;
  transition: color 0.15s ease, background-color 0.15s ease;
}

.app-secret-field.is-multiline .app-secret-field__toggle {
  top: 6px;
  transform: none;
}

.app-secret-field__toggle:hover:not(:disabled) {
  color: var(--app-accent, #5b5cf6);
  background: var(--app-accent-soft, #eff0ff);
}

.app-secret-field__toggle:focus-visible {
  outline: 2px solid var(--app-accent, #5b5cf6);
  outline-offset: 1px;
}

.app-secret-field__toggle:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

.app-secret-field__spin {
  animation: secret-spin 0.9s linear infinite;
}

@keyframes secret-spin {
  to {
    transform: rotate(360deg);
  }
}
</style>
