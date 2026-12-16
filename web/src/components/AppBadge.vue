<script setup lang="ts">
export type AppBadgeTone = 'neutral' | 'muted' | 'accent' | 'info' | 'success' | 'warning' | 'danger'
export type AppBadgeSize = 'sm' | 'md'

withDefaults(defineProps<{
  tone?: AppBadgeTone
  size?: AppBadgeSize
}>(), {
  tone: 'neutral',
  size: 'md',
})
</script>

<template>
  <span class="app-badge" :class="[`app-badge--${tone}`, `app-badge--${size}`]">
    <slot />
  </span>
</template>

<style scoped>
.app-badge {
  display: inline-flex;
  max-width: 100%;
  align-items: center;
  justify-content: center;
  gap: 5px;
  border: 1px solid transparent;
  border-radius: 999px;
  font-weight: 620;
  line-height: 1;
  white-space: nowrap;
}
.app-badge--sm { min-height: 20px; padding: 0 7px; font-size: 10px; }
.app-badge--md { min-height: 24px; padding: 0 9px; font-size: 11px; }
.app-badge--neutral,
.app-badge--muted {
  border-color: var(--app-border);
  color: var(--app-text-secondary);
  background: var(--app-surface-muted);
}
.app-badge--accent,
.app-badge--info {
  border-color: color-mix(in srgb, var(--app-accent) 26%, var(--app-border));
  color: var(--app-accent);
  background: var(--app-accent-soft);
}
.app-badge--success {
  border-color: color-mix(in srgb, var(--creation-success) 28%, var(--app-border));
  color: var(--creation-success);
  background: color-mix(in srgb, var(--creation-success) 12%, var(--app-surface));
}
.app-badge--warning {
  border-color: color-mix(in srgb, var(--creation-warning) 28%, var(--app-border));
  color: var(--creation-warning);
  background: color-mix(in srgb, var(--creation-warning) 12%, var(--app-surface));
}
.app-badge--danger {
  border-color: color-mix(in srgb, var(--creation-danger) 28%, var(--app-border));
  color: var(--creation-danger);
  background: color-mix(in srgb, var(--creation-danger) 12%, var(--app-surface));
}
</style>
