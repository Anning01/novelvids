<script setup lang="ts">
import { onBeforeUnmount, watch, type Component } from 'vue'
import { X } from 'lucide-vue-next'
import { tr } from '@/i18n'

defineOptions({ inheritAttrs: false })

const props = withDefaults(defineProps<{
  open: boolean
  title: string
  subtitle?: string
  eyebrow?: string
  icon?: Component
  tone?: 'default' | 'accent' | 'warning' | 'danger'
  width?: 'sm' | 'md' | 'lg'
  asForm?: boolean
  busy?: boolean
  closeLabel?: string
  ariaLabel?: string
  teleport?: boolean
}>(), {
  subtitle: '',
  eyebrow: '',
  icon: undefined,
  tone: 'default',
  width: 'md',
  asForm: false,
  busy: false,
  closeLabel: '',
  ariaLabel: '',
  teleport: false,
})

const emit = defineEmits<{
  close: []
  submit: []
}>()

function requestClose() {
  if (props.busy) return
  emit('close')
}

function onKeydown(event: KeyboardEvent) {
  if (event.key === 'Escape' && props.open && !props.busy) {
    event.stopPropagation()
    emit('close')
  }
}

watch(
  () => props.open,
  isOpen => {
    if (typeof window === 'undefined') return
    if (isOpen) {
      window.addEventListener('keydown', onKeydown)
    } else {
      window.removeEventListener('keydown', onKeydown)
    }
  },
  { immediate: true },
)

onBeforeUnmount(() => {
  if (typeof window !== 'undefined') {
    window.removeEventListener('keydown', onKeydown)
  }
})
</script>

<template>
  <Teleport to="body" :disabled="!teleport">
    <div
      v-if="open"
      class="app-modal-backdrop dialog-backdrop"
      @click.self="requestClose"
    >
      <component
        :is="asForm ? 'form' : 'div'"
        class="app-modal-card dialog-card"
        :class="[`is-${width}`, `tone-${tone}`, $attrs.class]"
        role="dialog"
        aria-modal="true"
        :aria-label="ariaLabel || title"
        @submit.prevent="asForm ? emit('submit') : undefined"
      >
        <header class="app-modal-header">
          <div class="app-modal-header__main">
            <span v-if="icon" class="app-modal-header__icon" aria-hidden="true">
              <component :is="icon" :size="18" />
            </span>
            <div class="app-modal-header__titles">
              <span v-if="eyebrow" class="app-modal-header__eyebrow">{{ eyebrow }}</span>
              <h2>{{ title }}</h2>
              <p v-if="subtitle" class="app-modal-header__subtitle">{{ subtitle }}</p>
            </div>
          </div>
          <div class="app-modal-header__right">
            <slot name="headerExtra" />
            <button
              type="button"
              class="app-modal-close"
              :disabled="busy"
              :aria-label="closeLabel || tr('关闭')"
              @click="requestClose"
            >
              <X :size="17" aria-hidden="true" />
            </button>
          </div>
        </header>

        <div class="app-modal-body">
          <slot />
        </div>

        <footer v-if="$slots.footer" class="app-modal-footer dialog-actions">
          <slot name="footer" />
        </footer>
      </component>
    </div>
  </Teleport>
</template>

<style scoped>
.app-modal-backdrop {
  position: fixed;
  inset: 0;
  z-index: 1000;
  display: grid;
  place-items: center;
  padding: 20px;
  background: rgb(15 23 42 / 48%);
  backdrop-filter: blur(4px);
  animation: app-modal-fade 150ms ease;
}

.app-modal-card {
  display: flex;
  flex-direction: column;
  width: min(500px, calc(100vw - 32px));
  max-height: min(86vh, 760px);
  border: 1px solid var(--app-border);
  border-radius: 16px;
  color: var(--app-text);
  background: var(--app-surface);
  box-shadow: 0 24px 64px rgb(15 23 42 / 24%);
  overflow: hidden;
  animation: app-modal-pop 170ms cubic-bezier(0.16, 1, 0.3, 1);
}

.app-modal-card.is-sm {
  width: min(420px, calc(100vw - 32px));
}

.app-modal-card.is-md {
  width: min(500px, calc(100vw - 32px));
}

.app-modal-card.is-lg {
  width: min(620px, calc(100vw - 32px));
}

.app-modal-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 14px;
  padding: 18px 20px 14px;
  border-bottom: 1px solid var(--app-border);
}

.app-modal-header__main {
  display: flex;
  min-width: 0;
  align-items: flex-start;
  gap: 12px;
}

.app-modal-header__icon {
  display: grid;
  width: 36px;
  height: 36px;
  flex: 0 0 auto;
  place-items: center;
  border-radius: 10px;
  color: var(--app-accent);
  background: var(--app-accent-soft);
}

.app-modal-card.tone-warning .app-modal-header__icon {
  color: var(--creation-warning, #d97706);
  background: color-mix(in srgb, var(--creation-warning, #f59e0b) 14%, var(--app-surface));
}

.app-modal-card.tone-danger .app-modal-header__icon {
  color: #dc2626;
  background: color-mix(in srgb, #ef4444 14%, var(--app-surface));
}

.app-modal-header__titles {
  min-width: 0;
}

.app-modal-header__eyebrow {
  display: block;
  margin-bottom: 2px;
  color: var(--app-accent);
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0.06em;
  text-transform: uppercase;
}

.app-modal-header h2 {
  margin: 0;
  color: var(--app-text);
  font-size: 16px;
  font-weight: 700;
  line-height: 1.35;
}

.app-modal-header__subtitle {
  margin: 4px 0 0;
  color: var(--app-text-secondary);
  font-size: 12.5px;
  line-height: 1.45;
}

.app-modal-header__right {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
}

.app-modal-close {
  display: grid;
  width: 30px;
  height: 30px;
  place-items: center;
  padding: 0;
  border: 0;
  border-radius: 8px;
  color: var(--app-text-muted);
  background: transparent;
  cursor: pointer;
  transition: background-color 140ms ease, color 140ms ease;
}

.app-modal-close:hover:not(:disabled) {
  color: var(--app-text);
  background: var(--app-surface-hover);
}

.app-modal-close:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}

.app-modal-body {
  display: flex;
  flex-direction: column;
  gap: 14px;
  padding: 18px 20px;
  overflow-y: auto;
}

.app-modal-footer {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 8px;
  padding: 13px 20px;
  border-top: 1px solid var(--app-border);
  background: color-mix(in srgb, var(--app-surface-muted) 55%, var(--app-surface));
}

:deep(.app-modal-field) {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

:deep(.app-modal-field > span),
:deep(.app-modal-field > label) {
  color: var(--app-text-secondary);
  font-size: 12.5px;
  font-weight: 600;
}

:deep(.app-modal-field input[type='text']),
:deep(.app-modal-field input[type='password']),
:deep(.app-modal-field input[type='number']),
:deep(.app-modal-field input[type='email']),
:deep(.app-modal-field textarea) {
  width: 100%;
  box-sizing: border-box;
  height: 38px;
  padding: 0 12px;
  border: 1px solid var(--app-border);
  border-radius: 9px;
  color: var(--app-text);
  background: var(--app-surface);
  font: inherit;
  font-size: 13px;
  outline: none;
  transition: border-color 150ms ease, box-shadow 150ms ease;
}

:deep(.app-modal-field textarea) {
  height: auto;
  min-height: 76px;
  padding: 9px 12px;
  resize: vertical;
}

:deep(.app-modal-field input:focus),
:deep(.app-modal-field textarea:focus) {
  border-color: var(--app-accent);
  box-shadow: 0 0 0 3px color-mix(in srgb, var(--app-accent) 15%, transparent);
}

:deep(.app-modal-field input:disabled) {
  opacity: 0.6;
  background: var(--app-surface-muted);
  cursor: not-allowed;
}

:deep(.app-modal-hint) {
  margin: 0;
  color: var(--app-text-muted);
  font-size: 11.5px;
  line-height: 1.45;
}

@keyframes app-modal-fade {
  from { opacity: 0; }
  to { opacity: 1; }
}

@keyframes app-modal-pop {
  from {
    opacity: 0;
    transform: translateY(8px) scale(0.985);
  }
  to {
    opacity: 1;
    transform: translateY(0) scale(1);
  }
}

@media (prefers-reduced-motion: reduce) {
  .app-modal-backdrop,
  .app-modal-card {
    animation: none;
  }
}
</style>
