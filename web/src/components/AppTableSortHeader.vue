<script setup lang="ts">
import { computed } from 'vue'
import { tr } from '@/i18n'

export type TableSortOrder = 'asc' | 'desc' | null

const props = defineProps<{
  label: string
  field: string
  sortBy: string | null
  sortOrder: TableSortOrder
}>()

const emit = defineEmits<{
  'update:sortBy': [value: string | null]
  'update:sortOrder': [value: TableSortOrder]
  change: [payload: { sortBy: string | null; sortOrder: TableSortOrder }]
}>()

const activeOrder = computed<TableSortOrder>(() =>
  props.sortBy === props.field ? props.sortOrder : null,
)

const ariaSortValue = computed<'ascending' | 'descending' | 'none'>(() => {
  if (activeOrder.value === 'asc') return 'ascending'
  if (activeOrder.value === 'desc') return 'descending'
  return 'none'
})

const tooltipText = computed(() => {
  if (activeOrder.value === 'asc') return tr('点击切换降序')
  if (activeOrder.value === 'desc') return tr('点击取消排序（恢复默认）')
  return tr('点击按此列升序排列')
})

function applySort(nextField: string | null, nextOrder: TableSortOrder) {
  const resolvedField = nextOrder ? nextField : null
  emit('update:sortBy', resolvedField)
  emit('update:sortOrder', nextOrder)
  emit('change', { sortBy: resolvedField, sortOrder: nextOrder })
}

function cycleSort() {
  if (activeOrder.value === null) {
    applySort(props.field, 'asc')
  } else if (activeOrder.value === 'asc') {
    applySort(props.field, 'desc')
  } else {
    applySort(null, null)
  }
}

function selectExactOrder(order: 'asc' | 'desc', event: MouseEvent) {
  event.stopPropagation()
  if (activeOrder.value === order) {
    applySort(null, null)
  } else {
    applySort(props.field, order)
  }
}
</script>

<template>
  <span
    class="app-table-sort"
    :class="{
      'is-active': activeOrder !== null,
      'is-asc': activeOrder === 'asc',
      'is-desc': activeOrder === 'desc',
    }"
    :data-sort-state="ariaSortValue"
  >
    <button
      type="button"
      class="app-table-sort__btn"
      :title="tooltipText"
      :aria-label="`${label} · ${tooltipText}`"
      @click="cycleSort"
    >
      <span class="app-table-sort__label">{{ label }}</span>
      <span class="app-table-sort__carets" aria-hidden="true">
        <span
          class="app-table-sort__caret is-up"
          :class="{ 'is-on': activeOrder === 'asc' }"
          @click="selectExactOrder('asc', $event)"
        />
        <span
          class="app-table-sort__caret is-down"
          :class="{ 'is-on': activeOrder === 'desc' }"
          @click="selectExactOrder('desc', $event)"
        />
      </span>
    </button>
  </span>
</template>

<style scoped>
.app-table-sort {
  display: inline-flex;
  align-items: center;
  vertical-align: middle;
}

.app-table-sort__btn {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  margin: -4px -6px;
  padding: 4px 6px;
  border: 0;
  border-radius: 6px;
  color: inherit;
  background: transparent;
  font: inherit;
  cursor: pointer;
  user-select: none;
  transition: color 130ms ease, background-color 130ms ease;
}

.app-table-sort__btn:hover {
  color: var(--app-text);
  background: color-mix(in srgb, var(--app-text) 6%, transparent);
}

.app-table-sort__btn:focus-visible {
  outline: 2px solid var(--app-accent);
  outline-offset: 1px;
}

.app-table-sort.is-active .app-table-sort__label {
  color: var(--app-accent);
  font-weight: 700;
}

.app-table-sort__carets {
  display: inline-flex;
  width: 12px;
  height: 15px;
  flex: 0 0 auto;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 2.5px;
}

.app-table-sort__caret {
  width: 0;
  height: 0;
  border-left: 4px solid transparent;
  border-right: 4px solid transparent;
  opacity: 0.45;
  transition: border-color 130ms ease, opacity 130ms ease, transform 130ms ease;
}

.app-table-sort__btn:hover .app-table-sort__caret:not(.is-on) {
  opacity: 0.72;
}

.app-table-sort__caret.is-up {
  border-bottom: 4.5px solid var(--app-text-muted);
}

.app-table-sort__caret.is-down {
  border-top: 4.5px solid var(--app-text-muted);
}

.app-table-sort__caret.is-up.is-on {
  border-bottom-color: var(--app-accent);
  opacity: 1;
}

.app-table-sort__caret.is-down.is-on {
  border-top-color: var(--app-accent);
  opacity: 1;
}
</style>
