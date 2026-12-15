<script setup lang="ts">
import { Search, X } from 'lucide-vue-next'
import { tr } from '@/i18n'

withDefaults(defineProps<{
  modelValue: string
  placeholder?: string
  ariaLabel?: string
  clearLabel?: string
  inputClass?: string
  density?: 'default' | 'compact'
}>(), {
  placeholder: '',
  ariaLabel: '',
  clearLabel: '',
  inputClass: '',
  density: 'default',
})

const emit = defineEmits<{
  'update:modelValue': [value: string]
}>()
</script>

<template>
  <label class="app-search-input" :class="`is-${density}`">
    <Search :size="16" class="app-search-input__icon" aria-hidden="true" />
    <span class="app-search-input__sr-only">{{ ariaLabel || placeholder || tr('搜索') }}</span>
    <input
      :value="modelValue"
      type="search"
      :class="inputClass || undefined"
      :placeholder="placeholder || tr('搜索')"
      :aria-label="ariaLabel || placeholder || tr('搜索')"
      @input="emit('update:modelValue', ($event.target as HTMLInputElement).value)"
      @keydown.esc="modelValue ? ($event.preventDefault(), emit('update:modelValue', '')) : undefined"
    >
    <button
      v-if="modelValue"
      type="button"
      class="app-search-input__clear"
      :aria-label="clearLabel || tr('清空搜索')"
      :title="clearLabel || tr('清空搜索')"
      @click.prevent="emit('update:modelValue', '')"
    >
      <X :size="13" aria-hidden="true" />
    </button>
    <slot name="trailing" />
  </label>
</template>

<style scoped>
.app-search-input {
  display: flex;
  min-width: 180px;
  height: 38px;
  flex: 1 1 240px;
  align-items: center;
  gap: 8px;
  padding: 0 11px;
  border: 1px solid var(--app-border);
  border-radius: 10px;
  color: var(--app-text-secondary);
  background: var(--app-surface);
  box-sizing: border-box;
  transition: border-color 150ms ease, box-shadow 150ms ease, background-color 150ms ease;
}

.app-search-input.is-compact {
  flex: 0 1 220px;
  width: 220px;
  height: 34px;
  padding: 0 10px;
  border-radius: 9px;
}

.app-search-input.is-compact input {
  font-size: 12px;
}

.app-search-input:hover {
  border-color: var(--app-border-strong);
}

.app-search-input:focus-within {
  border-color: var(--app-accent);
  box-shadow: 0 0 0 3px color-mix(in srgb, var(--app-accent) 14%, transparent);
}

.app-search-input__icon {
  flex: 0 0 auto;
  color: var(--app-text-muted);
}

.app-search-input:focus-within .app-search-input__icon {
  color: var(--app-accent);
}

.app-search-input input {
  width: 100%;
  min-width: 0;
  padding: 0;
  border: 0;
  outline: none;
  color: var(--app-text);
  background: transparent;
  font: inherit;
  font-size: 12.5px;
}

.app-search-input input::placeholder {
  color: var(--app-text-muted);
}

.app-search-input input::-webkit-search-cancel-button {
  display: none;
}

.app-search-input__clear {
  display: grid;
  width: 22px;
  height: 22px;
  flex: 0 0 auto;
  place-items: center;
  padding: 0;
  border: 0;
  border-radius: 6px;
  color: var(--app-text-secondary);
  background: var(--app-surface-muted);
  cursor: pointer;
  transition: background-color 140ms ease, color 140ms ease;
}

.app-search-input__clear:hover {
  color: var(--app-accent);
  background: var(--app-accent-soft);
}

.app-search-input__clear:focus-visible {
  outline: 2px solid var(--app-accent);
}

.app-search-input__sr-only {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  clip-path: inset(50%);
  white-space: nowrap;
}
</style>
