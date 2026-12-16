<script setup lang="ts" generic="T extends string = 'cards' | 'table'">
import { computed, type Component } from 'vue'
import { LayoutGrid, List } from 'lucide-vue-next'
import { tr } from '@/i18n'

export interface AppViewToggleOption<V extends string = string> {
  value: V
  label: string
  ariaLabel?: string
  icon?: Component
}

const props = withDefaults(defineProps<{
  modelValue: T
  options?: AppViewToggleOption<T>[]
  ariaLabel?: string
  showLabels?: boolean
}>(), {
  options: undefined,
  ariaLabel: '',
  showLabels: true,
})

const emit = defineEmits<{
  'update:modelValue': [value: T]
}>()

const resolvedOptions = computed<AppViewToggleOption<T>[]>(() => {
  if (props.options?.length) return props.options
  return [
    { value: 'cards' as T, label: tr('卡片'), ariaLabel: tr('卡片视图'), icon: LayoutGrid },
    { value: 'table' as T, label: tr('表格'), ariaLabel: tr('表格视图'), icon: List },
  ]
})

const activeIndex = computed(() => Math.max(0, resolvedOptions.value.findIndex(item => item.value === props.modelValue)))
</script>

<template>
  <div
    class="app-view-toggle"
    :class="{ 'is-icon-only': !showLabels }"
    :style="{
      '--view-cols': resolvedOptions.length,
      '--view-index': activeIndex,
    }"
    role="group"
    :aria-label="ariaLabel || tr('视图切换')"
  >
    <span class="app-view-toggle__thumb" aria-hidden="true" />
    <button
      v-for="item in resolvedOptions"
      :key="item.value"
      type="button"
      class="app-view-toggle__btn"
      :class="{ 'is-active': modelValue === item.value }"
      :aria-pressed="modelValue === item.value"
      :aria-label="item.ariaLabel || item.label"
      :title="item.ariaLabel || item.label"
      :data-view-mode="item.value"
      @click="emit('update:modelValue', item.value)"
    >
      <component :is="item.icon" v-if="item.icon" :size="15" aria-hidden="true" />
      <span v-if="showLabels" class="app-view-toggle__label">{{ item.label }}</span>
    </button>
  </div>
</template>

<style scoped>
.app-view-toggle {
  position: relative;
  isolation: isolate;
  display: inline-grid;
  grid-template-columns: repeat(var(--view-cols, 2), minmax(0, 1fr));
  align-items: center;
  height: 38px;
  padding: 3px;
  border: 1px solid var(--app-border);
  border-radius: 10px;
  background: var(--app-surface-muted);
  flex-shrink: 0;
}

.app-view-toggle__thumb {
  position: absolute;
  z-index: -1;
  top: 3px;
  bottom: 3px;
  left: 3px;
  width: calc((100% - 6px) / var(--view-cols, 2));
  border-radius: 7px;
  background: var(--app-surface);
  box-shadow: 0 1px 3px rgb(15 23 42 / 8%), inset 0 0 0 1px var(--app-border-strong);
  transform: translateX(calc(var(--view-index, 0) * 100%));
  transition: transform 220ms cubic-bezier(0.22, 1, 0.36, 1);
}

.app-view-toggle__btn {
  display: inline-flex;
  height: 100%;
  min-width: 64px;
  align-items: center;
  justify-content: center;
  gap: 5px;
  padding: 0 10px;
  border: 0;
  border-radius: 7px;
  color: var(--app-text-secondary);
  background: transparent;
  font: inherit;
  font-size: 12.5px;
  font-weight: 560;
  white-space: nowrap;
  cursor: pointer;
  transition: color 150ms ease;
}

.app-view-toggle.is-icon-only .app-view-toggle__btn {
  min-width: 34px;
  padding: 0 8px;
}

.app-view-toggle__btn:hover:not(.is-active) {
  color: var(--app-text);
}

.app-view-toggle__btn.is-active {
  color: var(--app-accent);
  font-weight: 660;
}

.app-view-toggle__btn:focus-visible {
  outline: 2px solid var(--app-accent);
  outline-offset: -2px;
}

@media (max-width: 640px) {
  .app-view-toggle__label {
    display: none;
  }
  .app-view-toggle__btn {
    min-width: 34px;
    padding: 0 8px;
  }
}

@media (prefers-reduced-motion: reduce) {
  .app-view-toggle__thumb,
  .app-view-toggle__btn {
    transition: none;
  }
}
</style>
