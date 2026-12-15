<script setup lang="ts">
import { LoaderCircle } from 'lucide-vue-next'

const props = withDefaults(defineProps<{
  modelValue: boolean
  label?: string
  labelPosition?: 'left' | 'right'
  ariaLabel?: string
  size?: 'sm' | 'md'
  disabled?: boolean
  loading?: boolean
}>(), {
  label: '',
  labelPosition: 'right',
  ariaLabel: '',
  size: 'md',
  disabled: false,
  loading: false,
})

const emit = defineEmits<{
  'update:modelValue': [value: boolean]
  'change': [value: boolean]
}>()

function onToggle() {
  if (props.disabled || props.loading) return
  const next = !props.modelValue
  emit('update:modelValue', next)
  emit('change', next)
}
</script>

<template>
  <button
    type="button"
    role="switch"
    class="app-switch"
    :class="[
      `is-${size}`,
      {
        'is-checked': modelValue,
        'is-loading': loading,
        'is-disabled': disabled || loading,
      },
    ]"
    :aria-checked="modelValue"
    :aria-busy="loading ? 'true' : undefined"
    :aria-label="ariaLabel || label || undefined"
    :disabled="disabled || loading"
    @click="onToggle"
  >
    <span v-if="(label || $slots.default) && labelPosition === 'left'" class="app-switch__label">
      <slot>{{ label }}</slot>
    </span>
    <span class="app-switch__track" aria-hidden="true">
      <span class="app-switch__thumb">
        <LoaderCircle v-if="loading" :size="size === 'sm' ? 10 : 12" class="app-switch__spinner" />
      </span>
    </span>
    <span v-if="(label || $slots.default) && labelPosition === 'right'" class="app-switch__label">
      <slot>{{ label }}</slot>
    </span>
  </button>
</template>

<style scoped>
.app-switch {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 0 !important;
  margin: 0;
  border: 0 !important;
  border-radius: 999px;
  background: transparent !important;
  box-shadow: none !important;
  color: var(--app-text-secondary, #575d6e);
  font: inherit;
  font-size: 12.5px;
  font-weight: 600;
  line-height: 1;
  cursor: pointer;
  user-select: none;
  flex-shrink: 0;
  -webkit-tap-highlight-color: transparent;
}

.app-switch.is-checked {
  color: var(--app-text, #252937);
}

.app-switch.is-disabled {
  opacity: 0.55;
  cursor: not-allowed;
}

.app-switch:focus {
  outline: none;
}

.app-switch__track {
  position: relative;
  display: inline-flex;
  align-items: center;
  width: 40px;
  height: 22px;
  padding: 2px;
  box-sizing: border-box;
  border-radius: 999px;
  background: #d3d7e4;
  box-shadow: inset 0 0 0 1px rgb(15 23 42 / 7%);
  transition:
    background-color 0.18s cubic-bezier(0.22, 1, 0.36, 1),
    box-shadow 0.18s ease;
  flex-shrink: 0;
}

:root[data-app-theme='dark'] .app-switch__track {
  background: #383b45;
  box-shadow: inset 0 0 0 1px rgb(255 255 255 / 10%);
}

.app-switch.is-sm .app-switch__track {
  width: 34px;
  height: 19px;
  padding: 2px;
}

.app-switch:hover:not(:disabled) .app-switch__track {
  background: #c5cad9;
}

:root[data-app-theme='dark'] .app-switch:hover:not(:disabled) .app-switch__track {
  background: #454956;
}

.app-switch.is-checked .app-switch__track {
  background: #5b5cf6;
  box-shadow: inset 0 0 0 1px rgb(255 255 255 / 12%);
}

:root[data-app-theme='dark'] .app-switch.is-checked .app-switch__track {
  background: #7c66ff;
  box-shadow: inset 0 0 0 1px rgb(255 255 255 / 16%);
}

.app-switch.is-checked:hover:not(:disabled) .app-switch__track {
  background: #4e4fe8;
}

:root[data-app-theme='dark'] .app-switch.is-checked:hover:not(:disabled) .app-switch__track {
  background: #8c78ff;
}

.app-switch:focus-visible .app-switch__track {
  box-shadow:
    0 0 0 3px color-mix(in srgb, var(--app-accent, #5b5cf6) 28%, transparent),
    inset 0 0 0 1px var(--app-accent, #5b5cf6);
}

.app-switch__thumb {
  display: grid;
  width: 18px;
  height: 18px;
  place-items: center;
  border-radius: 50%;
  background: #ffffff;
  color: #5b5cf6;
  box-shadow: 0 1px 3px rgb(15 23 42 / 24%), 0 1px 1px rgb(15 23 42 / 12%);
  transform: translateX(0);
  transition: transform 0.18s cubic-bezier(0.22, 1, 0.36, 1);
}

.app-switch.is-sm .app-switch__thumb {
  width: 15px;
  height: 15px;
}

.app-switch.is-checked .app-switch__thumb {
  transform: translateX(18px);
}

.app-switch.is-sm.is-checked .app-switch__thumb {
  transform: translateX(15px);
}

.app-switch__label {
  white-space: nowrap;
  line-height: 1.25;
}

.app-switch.is-sm {
  font-size: 12px;
  gap: 6px;
}

.app-switch__spinner {
  animation: app-switch-spin 0.85s linear infinite;
}

@keyframes app-switch-spin {
  to {
    transform: rotate(360deg);
  }
}

@media (prefers-reduced-motion: reduce) {
  .app-switch__track,
  .app-switch__thumb {
    transition: none;
  }
  .app-switch__spinner {
    animation: none;
  }
}
</style>
