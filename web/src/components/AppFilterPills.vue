<script setup lang="ts">
import { computed, nextTick, useAttrs, type Component } from 'vue'

export interface AppFilterPillItem {
  value: string
  label: string
  icon?: Component
  count?: string | number | null
  showCount?: boolean
  disabled?: boolean
}

const props = withDefaults(defineProps<{
  modelValue: string
  items: AppFilterPillItem[]
  ariaLabel?: string
  buttonClass?: string
  labelClass?: string
  countClass?: string
}>(), {
  ariaLabel: '',
  buttonClass: '',
  labelClass: '',
  countClass: '',
})

const attrs = useAttrs()
const effectiveAriaLabel = computed(() => (
  props.ariaLabel || (typeof attrs['aria-label'] === 'string' ? attrs['aria-label'] : '')
))

const emit = defineEmits<{
  'update:modelValue': [value: string]
}>()

function select(item: AppFilterPillItem) {
  if (!item.disabled && item.value !== props.modelValue) {
    emit('update:modelValue', item.value)
  }
}

function moveFocus(event: KeyboardEvent, currentIndex: number, direction: 1 | -1) {
  const root = (event.currentTarget as HTMLElement).parentElement
  let nextIndex = currentIndex
  for (let attempts = 0; attempts < props.items.length; attempts += 1) {
    nextIndex = (nextIndex + direction + props.items.length) % props.items.length
    if (!props.items[nextIndex]?.disabled) break
  }
  const item = props.items[nextIndex]
  if (!item || item.disabled) return
  select(item)
  void nextTick(() => root?.querySelector<HTMLElement>(`[data-pill-index="${nextIndex}"]`)?.focus())
}
</script>

<template>
  <div class="app-filter-pills" role="group" :aria-label="effectiveAriaLabel || undefined">
    <button
      v-for="(item, index) in items"
      :key="item.value"
      type="button"
      class="app-filter-pills__btn"
      :class="[buttonClass, { 'is-active': modelValue === item.value }]"
      :aria-pressed="modelValue === item.value"
      :disabled="item.disabled"
      :data-pill-index="index"
      @click="select(item)"
      @keydown.left.prevent="moveFocus($event, index, -1)"
      @keydown.right.prevent="moveFocus($event, index, 1)"
    >
      <component :is="item.icon" v-if="item.icon" :size="14" class="app-filter-pills__icon" aria-hidden="true" />
      <span class="app-filter-pills__label" :class="labelClass">{{ item.label }}</span>
      <span
        v-if="(item.showCount ?? true) && item.count !== undefined && item.count !== null"
        class="app-filter-pills__count"
        :class="countClass"
      >{{ item.count }}</span>
    </button>
  </div>
</template>

<style scoped>
.app-filter-pills {
  display: inline-flex;
  width: fit-content;
  max-width: 100%;
  flex-wrap: wrap;
  align-items: center;
  gap: 3px;
  padding: 3px;
  border: 1px solid var(--app-border);
  border-radius: 11px;
  background: var(--app-surface-muted);
}

.app-filter-pills__btn {
  display: inline-flex;
  min-height: 32px;
  align-items: center;
  justify-content: center;
  gap: 6px;
  padding: 4px 11px;
  border: 0;
  border-radius: 8px;
  color: var(--app-text-secondary);
  background: transparent;
  font: inherit;
  font-size: 12.5px;
  font-weight: 550;
  white-space: nowrap;
  cursor: pointer;
  transition: background-color 150ms ease, color 150ms ease, box-shadow 150ms ease;
}

.app-filter-pills__btn:hover:not(:disabled):not(.is-active) {
  color: var(--app-text);
  background: var(--app-surface-hover);
}

.app-filter-pills__btn.is-active,
.app-filter-pills__btn[aria-pressed='true'] {
  color: var(--app-text);
  background: var(--app-surface);
  font-weight: 650;
  box-shadow: 0 1px 3px rgb(15 23 42 / 7%), inset 0 0 0 1px var(--app-border-strong);
}

.app-filter-pills__btn:focus-visible {
  outline: 2px solid var(--app-accent);
  outline-offset: 1px;
}

.app-filter-pills__btn:disabled {
  cursor: not-allowed;
  opacity: 0.5;
}

.app-filter-pills__icon {
  flex: 0 0 auto;
  opacity: 0.85;
}

.app-filter-pills__btn.is-active .app-filter-pills__icon {
  color: var(--app-accent);
  opacity: 1;
}

.app-filter-pills__count {
  display: inline-flex;
  min-width: 20px;
  height: 18px;
  align-items: center;
  justify-content: center;
  padding: 0 6px;
  border-radius: 999px;
  color: var(--app-text-secondary);
  background: color-mix(in srgb, var(--app-text) 7%, transparent);
  font-size: 11px;
  font-weight: 650;
  line-height: 1;
  font-variant-numeric: tabular-nums;
}

.app-filter-pills__btn.is-active .app-filter-pills__count,
.app-filter-pills__btn[aria-pressed='true'] .app-filter-pills__count {
  color: var(--app-accent);
  background: var(--app-accent-soft);
}

@media (prefers-reduced-motion: reduce) {
  .app-filter-pills__btn {
    transition: none;
  }
}
</style>
