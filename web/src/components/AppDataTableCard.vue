<script setup lang="ts">
import type { Component } from 'vue'
import { LoaderCircle } from 'lucide-vue-next'
import { tr } from '@/i18n'
import AppEmptyState from '@/components/AppEmptyState.vue'
import AppPagination from '@/components/AppPagination.vue'

  withDefaults(defineProps<{
  loading?: boolean
  refreshing?: boolean
  loadingText?: string
  empty?: boolean
  emptyTitle?: string
  emptyDescription?: string
  emptyIcon?: Component
  tableAriaLabel?: string
  page?: number
  pageSize?: number
  total?: number
  pageSizeOptions?: number[]
  showPagination?: boolean
}>(), {
  loading: false,
  refreshing: false,
  loadingText: '',
  empty: false,
  emptyTitle: '',
  emptyDescription: '',
  emptyIcon: undefined,
  tableAriaLabel: '',
  page: 1,
  pageSize: 20,
  total: 0,
  pageSizeOptions: () => [10, 20, 50, 100],
  showPagination: true,
})

const emit = defineEmits<{
  'page-change': [page: number]
  'size-change': [pageSize: number]
}>()
</script>

<template>
  <section class="app-data-table-card">
    <div v-if="$slots.toolbar" class="app-data-table-card__toolbar">
      <slot name="toolbar" />
    </div>

    <div v-if="$slots.banner" class="app-data-table-card__banner">
      <slot name="banner" />
    </div>

    <div v-if="loading" class="app-data-table-card__loading" role="status">
      <LoaderCircle :size="20" class="app-data-table-card__spinner" aria-hidden="true" />
      <span>{{ loadingText || tr('正在加载数据…') }}</span>
    </div>

    <div v-else-if="empty" class="app-data-table-card__empty">
      <AppEmptyState
        :title="emptyTitle || tr('暂无记录')"
        :description="emptyDescription"
        :icon="emptyIcon"
        compact
      >
        <template v-if="$slots.emptyActions" #actions>
          <slot name="emptyActions" />
        </template>
      </AppEmptyState>
    </div>

    <div v-else-if="$slots.customBody" class="app-data-table-card__custom-body">
      <slot name="customBody" />
    </div>

    <div
      v-else
      class="app-data-table-card__scroll table-scroll"
      :class="{ 'is-refreshing': refreshing }"
      :aria-label="tableAriaLabel || undefined"
      :tabindex="tableAriaLabel ? 0 : undefined"
    >
      <slot />
    </div>

    <div
      v-if="showPagination && !loading && (total ?? 0) > 0"
      class="app-data-table-card__footer"
    >
      <AppPagination
        :page="page"
        :page-size="pageSize"
        :total="total"
        :page-size-options="pageSizeOptions"
        @page-change="emit('page-change', $event)"
        @size-change="emit('size-change', $event)"
      />
    </div>
  </section>
</template>

<style scoped>
.app-data-table-card {
  display: flex;
  flex-direction: column;
  border: 1px solid var(--app-border);
  border-radius: 14px;
  background: var(--app-surface);
  box-shadow: 0 2px 10px rgb(15 23 42 / 3%);
  overflow: hidden;
}

.app-data-table-card__toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px 14px;
  padding: 12px 16px;
  border-bottom: 1px solid var(--app-border);
  background: color-mix(in srgb, var(--app-surface-muted) 42%, var(--app-surface));
}

.app-data-table-card__toolbar > :deep(.toolbar-left) {
  flex: 1 1 auto;
  min-width: 0;
}

.app-data-table-card__banner {
  padding: 10px 16px;
  border-bottom: 1px solid var(--app-border);
}

.app-data-table-card__loading {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 10px;
  min-height: 220px;
  padding: 36px 20px;
  color: var(--app-text-secondary);
  font-size: 13px;
}

.app-data-table-card__spinner {
  color: var(--app-accent);
  animation: app-table-spin 900ms linear infinite;
}

.app-data-table-card__empty {
  padding: 18px;
}

.app-data-table-card__empty :deep(.app-empty-state) {
  border: 0;
  box-shadow: none;
  background: transparent;
}

.app-data-table-card__custom-body {
  padding: 16px;
}

.app-data-table-card__scroll {
  width: 100%;
  overflow-x: auto;
  outline: none;
  scrollbar-width: thin;
  scrollbar-color: var(--app-border-strong) transparent;
  transition: opacity 140ms ease;
}

.app-data-table-card__scroll.is-refreshing {
  opacity: 0.62;
}

.app-data-table-card__scroll::-webkit-scrollbar {
  height: 6px;
}

.app-data-table-card__scroll::-webkit-scrollbar-track {
  background: transparent;
}

.app-data-table-card__scroll::-webkit-scrollbar-thumb {
  border-radius: 999px;
  background: var(--app-border-strong);
}

.app-data-table-card__scroll:focus-visible {
  box-shadow: inset 0 0 0 2px var(--app-accent);
}

.app-data-table-card__footer {
  padding: 4px 16px 12px;
  border-top: 1px solid var(--app-border);
  background: color-mix(in srgb, var(--app-surface-muted) 32%, var(--app-surface));
}

:deep(.app-data-table) {
  width: 100%;
  border-collapse: collapse;
  color: var(--app-text);
  font-size: 13px;
}

:deep(.app-data-table thead th) {
  padding: 10px 12px;
  border-bottom: 1px solid var(--app-border);
  color: var(--app-text-secondary);
  background: color-mix(in srgb, var(--app-surface-muted) 75%, var(--app-surface));
  font-size: 12px;
  font-weight: 650;
  letter-spacing: 0.01em;
  text-align: left;
  white-space: nowrap;
}

:deep(.app-data-table tbody td) {
  padding: 11px 12px;
  border-bottom: 1px solid var(--app-border);
  text-align: left;
  vertical-align: middle;
}

:deep(.app-data-table tbody tr:last-child td) {
  border-bottom: 0;
}

:deep(.app-data-table tbody tr) {
  transition: background-color 130ms ease;
}

:deep(.app-data-table tbody tr:hover) {
  background: var(--app-surface-hover);
}

:deep(.app-data-table tbody tr.is-row-muted) {
  opacity: 0.66;
}

:deep(.app-data-table th.is-numeric),
:deep(.app-data-table td.is-numeric) {
  text-align: left;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}

:deep(.app-data-table th.col-actions),
:deep(.app-data-table td.col-actions) {
  position: sticky;
  right: 0;
  width: 1%;
  white-space: nowrap;
  text-align: left;
}

:deep(.app-data-table thead th.col-actions) {
  z-index: 2;
  padding-left: 16px;
  background: color-mix(in srgb, var(--app-surface-muted) 75%, var(--app-surface));
  box-shadow: -6px 0 10px -8px rgb(15 23 42 / 12%);
}

:deep(.app-data-table tbody td.col-actions) {
  z-index: 1;
  padding-left: 16px;
  background: var(--app-surface);
  box-shadow: -6px 0 10px -8px rgb(15 23 42 / 12%);
  transition: background-color 130ms ease;
}

:deep(.app-data-table tbody tr:hover td.col-actions) {
  background: var(--app-surface-hover);
}

:deep(.app-table-actions) {
  display: inline-flex;
  align-items: center;
  justify-content: flex-start;
  flex-wrap: nowrap;
  gap: 2px;
}

:deep(.app-table-actions .app-button--sm) {
  height: 28px;
  padding: 0 7px;
  gap: 4px;
  font-size: 12px;
}

@keyframes app-table-spin {
  to {
    transform: rotate(360deg);
  }
}
</style>
