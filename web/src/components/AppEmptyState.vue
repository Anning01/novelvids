<script setup lang="ts">
import type { Component } from 'vue'

withDefaults(defineProps<{
  icon?: Component
  title: string
  description?: string
  tone?: 'neutral' | 'danger'
  role?: 'status' | 'alert'
  headingTag?: 'h2' | 'h3'
}>(), {
  icon: undefined,
  description: '',
  tone: 'neutral',
  role: undefined,
  headingTag: 'h3',
})
</script>

<template>
  <div
    class="app-empty-state"
    :class="[`is-${tone}`]"
    :role="role"
  >
    <span v-if="icon || $slots.icon" class="app-empty-state__icon">
      <slot name="icon">
        <component :is="icon" v-if="icon" :size="26" aria-hidden="true" />
      </slot>
    </span>
    <component :is="headingTag" class="app-empty-state__title">{{ title }}</component>
    <p v-if="description || $slots.description" class="app-empty-state__desc">
      <slot name="description">{{ description }}</slot>
    </p>
    <div v-if="$slots.actions" class="app-empty-state__actions">
      <slot name="actions" />
    </div>
  </div>
</template>

<style scoped>
.app-empty-state {
  display: grid;
  min-height: 260px;
  place-items: center;
  align-content: center;
  gap: 10px;
  padding: 28px 24px;
  border: 1px solid var(--app-border);
  border-radius: 16px;
  background: var(--app-surface);
  color: var(--app-text);
  text-align: center;
}

.app-empty-state__icon {
  display: grid;
  width: 58px;
  height: 58px;
  margin-bottom: 2px;
  place-items: center;
  border-radius: 16px;
  color: var(--app-text-secondary);
  background: var(--app-surface-muted);
}

.app-empty-state.is-danger .app-empty-state__icon {
  color: var(--creation-danger);
  background: color-mix(in srgb, var(--creation-danger) 12%, var(--app-surface));
}

.app-empty-state__title {
  margin: 0;
  color: var(--app-text);
  font-size: 16.5px;
  font-weight: 660;
}

.app-empty-state__desc {
  max-width: 480px;
  margin: 0;
  color: var(--app-text-secondary);
  font-size: 13px;
  line-height: 1.6;
  overflow-wrap: anywhere;
}

.app-empty-state__actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: center;
  gap: 10px;
  margin-top: 6px;
}
</style>
