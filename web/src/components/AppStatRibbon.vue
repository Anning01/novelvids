<script setup lang="ts">
import { computed, useAttrs, type Component } from 'vue'

export interface AppStatRibbonItem {
  key: string
  label: string
  value: string | number
  unit?: string
  hint?: string
  tooltip?: string
  icon?: Component
  tone?: 'accent' | 'info' | 'success' | 'warning' | 'neutral'
  pending?: boolean
  active?: boolean
}

const props = withDefaults(defineProps<{
  items: AppStatRibbonItem[]
  ariaLabel?: string
  busy?: boolean
  interactive?: boolean
  hasCost?: boolean
}>(), {
  ariaLabel: '',
  busy: false,
  interactive: false,
  hasCost: false,
})

const attrs = useAttrs()
const effectiveAriaLabel = computed(() => (
  props.ariaLabel || (typeof attrs['aria-label'] === 'string' ? attrs['aria-label'] : '')
))

const emit = defineEmits<{
  select: [key: string]
}>()
</script>

<template>
  <section
    class="app-stat-ribbon projects-summary"
    :class="{ 'has-cost': hasCost, 'is-interactive': interactive }"
    :style="{ '--stat-cols': items.length }"
    :aria-label="effectiveAriaLabel || undefined"
    :aria-busy="busy"
  >
    <component
      :is="interactive ? 'button' : 'article'"
      v-for="stat in items"
      :key="stat.key"
      :type="interactive ? 'button' : undefined"
      class="app-stat-ribbon__item projects-summary__item"
      :class="[
        `is-${stat.key}`,
        stat.tone ? `tone-${stat.tone}` : '',
        { 'is-selected': stat.active },
      ]"
      :aria-pressed="interactive ? Boolean(stat.active) : undefined"
      :title="stat.tooltip || undefined"
      @click="interactive ? emit('select', stat.key) : undefined"
    >
      <span v-if="stat.icon" class="app-stat-ribbon__icon projects-summary__icon">
        <component :is="stat.icon" :size="18" :stroke-width="1.85" aria-hidden="true" />
      </span>
      <div class="app-stat-ribbon__body projects-summary__body">
        <div class="app-stat-ribbon__meta projects-summary__meta">
          <h2>{{ stat.label }}</h2>
          <span v-if="stat.hint" class="app-stat-ribbon__hint projects-summary__hint">{{ stat.hint }}</span>
        </div>
        <p :class="{ 'is-pending': stat.pending }">{{ stat.value }}<small v-if="stat.unit">{{ stat.unit }}</small></p>
      </div>
    </component>
  </section>
</template>

<style scoped>
.app-stat-ribbon {
  display: grid;
  grid-template-columns: repeat(var(--stat-cols, 4), minmax(0, 1fr));
  border: 1px solid var(--app-border);
  border-radius: 14px;
  background: var(--app-surface);
  box-shadow: 0 2px 10px rgb(15 23 42 / 3%);
  overflow: hidden;
}

.app-stat-ribbon__item {
  display: flex;
  min-width: 0;
  min-height: 68px;
  align-items: center;
  gap: 12px;
  padding: 13px 18px;
  border: 0;
  color: inherit;
  background: transparent;
  font: inherit;
  text-align: left;
  transition: background-color 150ms ease, box-shadow 150ms ease;
}

button.app-stat-ribbon__item {
  cursor: pointer;
}

.app-stat-ribbon__item:hover {
  background: var(--app-surface-hover);
}

.app-stat-ribbon__item.is-selected {
  background: color-mix(in srgb, var(--app-accent-soft) 58%, var(--app-surface));
  box-shadow: inset 0 -2px 0 var(--app-accent);
}

.app-stat-ribbon__item:focus-visible {
  outline: 2px solid var(--app-accent);
  outline-offset: -2px;
}

.app-stat-ribbon__item + .app-stat-ribbon__item {
  border-left: 1px solid var(--app-border);
}

.app-stat-ribbon__icon {
  display: grid;
  width: 38px;
  height: 38px;
  flex: 0 0 auto;
  place-items: center;
  border-radius: 11px;
  color: var(--app-accent);
  background: var(--app-accent-soft);
}

.app-stat-ribbon__item:is(.tone-info, .is-chapters, .is-active, .is-analyzed) .app-stat-ribbon__icon {
  color: color-mix(in srgb, var(--app-accent) 42%, #0ea5e9);
  background: color-mix(in srgb, #0ea5e9 12%, var(--app-surface));
}

.app-stat-ribbon__item:is(.tone-success, .is-assets, .is-ready, .is-videos, .is-public) .app-stat-ribbon__icon {
  color: var(--creation-success);
  background: color-mix(in srgb, var(--creation-success) 12%, var(--app-surface));
}

.app-stat-ribbon__item:is(.tone-warning, .is-runtime, .is-sources, .is-images, .is-shots, .is-pending, .is-featured) .app-stat-ribbon__icon {
  color: var(--creation-warning);
  background: color-mix(in srgb, var(--creation-warning) 12%, var(--app-surface));
}

.app-stat-ribbon__body {
  min-width: 0;
  flex: 1 1 auto;
}

.app-stat-ribbon__meta {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}

.app-stat-ribbon h2 {
  margin: 0;
  color: var(--app-text-secondary);
  font-size: 12px;
  font-weight: 560;
  line-height: 1.3;
  white-space: nowrap;
}

.app-stat-ribbon__hint {
  color: var(--app-text-muted);
  font-size: 11px;
  line-height: 1.2;
}

.app-stat-ribbon p {
  margin: 4px 0 0;
  color: var(--app-text);
  font-size: clamp(18px, 1.75vw, 22px);
  font-weight: 720;
  line-height: 1.15;
  letter-spacing: -0.025em;
  font-variant-numeric: tabular-nums;
  overflow-wrap: anywhere;
}

.app-stat-ribbon small {
  margin-left: 3px;
  color: var(--app-text-secondary);
  font-size: 12px;
  font-weight: 600;
  letter-spacing: 0;
}

.app-stat-ribbon p.is-pending {
  color: var(--app-text-secondary);
  font-size: 14px;
  font-weight: 600;
  line-height: 1.35;
  letter-spacing: 0;
}

@media (max-width: 820px) {
  .app-stat-ribbon {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .app-stat-ribbon__item + .app-stat-ribbon__item {
    border-left: 0;
  }
  .app-stat-ribbon__item:nth-child(even) {
    border-left: 1px solid var(--app-border);
  }
  .app-stat-ribbon__item:nth-child(n + 3) {
    border-top: 1px solid var(--app-border);
  }
  .app-stat-ribbon__item:last-child:nth-child(odd) {
    grid-column: 1 / -1;
    border-left: 0;
  }
}
</style>
