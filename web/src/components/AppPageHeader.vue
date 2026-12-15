<script setup lang="ts">
defineProps<{
  title: string
  subtitle?: string
  eyebrow?: string
}>()
</script>

<template>
  <header class="app-page-header">
    <div class="app-page-header__copy">
      <span v-if="eyebrow" class="app-page-header__eyebrow">{{ eyebrow }}</span>
      <div class="app-page-header__title-row">
        <h1>{{ title }}</h1>
        <slot name="badge" />
      </div>
      <p v-if="subtitle || $slots.subtitle" class="app-page-header__subtitle">
        <slot name="subtitle">{{ subtitle }}</slot>
      </p>
    </div>
    <div v-if="$slots.actions" class="app-page-header__actions">
      <slot name="actions" />
    </div>
  </header>
</template>

<style scoped>
.app-page-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 16px 24px;
  margin-bottom: 20px;
}

.app-page-header__copy {
  min-width: 0;
  flex: 1 1 320px;
}

.app-page-header__eyebrow {
  display: inline-block;
  margin-bottom: 4px;
  color: var(--app-accent);
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0.09em;
  text-transform: uppercase;
}

.app-page-header__title-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
}

.app-page-header h1 {
  margin: 0;
  color: var(--app-text);
  font-size: clamp(23px, 2.2vw, 29px);
  font-weight: 720;
  line-height: 1.24;
  letter-spacing: -0.03em;
}

.app-page-header__subtitle {
  margin: 6px 0 0;
  max-width: 680px;
  color: var(--app-text-secondary);
  font-size: 13px;
  line-height: 1.55;
}

.app-page-header__actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 9px;
  flex-shrink: 0;
}
</style>
