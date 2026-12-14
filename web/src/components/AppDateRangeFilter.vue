<script setup lang="ts">
import { computed } from 'vue'
import { ElDatePicker } from 'element-plus'
import './datePicker.css'
import { tr } from '@/i18n'
import type { DateRangeValue } from '@/shared/dateRange'

const props = withDefaults(defineProps<{
  modelValue: DateRangeValue
  label?: string
  ariaLabel?: string
  density?: 'default' | 'compact'
  disabled?: boolean
}>(), {
  label: '',
  ariaLabel: '',
  density: 'compact',
  disabled: false,
})

const emit = defineEmits<{
  'update:modelValue': [value: DateRangeValue]
}>()

const pickerValue = computed<[string, string] | null>({
  get(): [string, string] | null {
    if (props.modelValue.startDate && props.modelValue.endDate) {
      return [props.modelValue.startDate, props.modelValue.endDate]
    }
    return null
  },
  set(next: [string, string] | null) {
    if (Array.isArray(next) && next[0] && next[1]) {
      emit('update:modelValue', { startDate: next[0], endDate: next[1] })
    } else {
      emit('update:modelValue', { startDate: '', endDate: '' })
    }
  },
})

const startPlaceholder = computed(() =>
  props.label ? `${props.label}${tr('开始')}` : tr('开始日期'),
)

const endPlaceholder = computed(() =>
  props.label ? `${props.label}${tr('结束')}` : tr('结束日期'),
)

function buildRange(daysBack: number): [Date, Date] {
  const now = new Date()
  const end = new Date(now.getFullYear(), now.getMonth(), now.getDate())
  const start = new Date(end)
  start.setDate(end.getDate() - daysBack)
  return [start, end]
}

const shortcuts = computed(() => [
  {
    text: tr('今日'),
    value: () => buildRange(0),
  },
  {
    text: tr('昨日'),
    value: () => {
      const now = new Date()
      const yesterday = new Date(now.getFullYear(), now.getMonth(), now.getDate() - 1)
      return [yesterday, yesterday] as [Date, Date]
    },
  },
  {
    text: tr('近 7 天'),
    value: () => buildRange(6),
  },
  {
    text: tr('近 30 天'),
    value: () => buildRange(29),
  },
  {
    text: tr('本月'),
    value: () => {
      const now = new Date()
      const end = new Date(now.getFullYear(), now.getMonth(), now.getDate())
      const start = new Date(now.getFullYear(), now.getMonth(), 1)
      return [start, end] as [Date, Date]
    },
  },
  {
    text: tr('近 90 天'),
    value: () => buildRange(89),
  },
])
</script>

<template>
  <div
    class="app-el-date-range"
    :class="[`is-${density}`, { 'has-value': Boolean(pickerValue) }]"
    :aria-label="ariaLabel || label || tr('时间范围筛选')"
  >
    <ElDatePicker
      v-model="pickerValue"
      type="daterange"
      unlink-panels
      clearable
      format="YYYY-MM-DD"
      value-format="YYYY-MM-DD"
      :range-separator="tr('至')"
      :start-placeholder="startPlaceholder"
      :end-placeholder="endPlaceholder"
      :shortcuts="shortcuts"
      :disabled="disabled"
      popper-class="app-el-date-popper"
    />
  </div>
</template>

<style>
.app-el-date-range {
  --el-color-primary: var(--app-accent, #5b5cf6);
  --el-bg-color: var(--app-surface, #ffffff);
  --el-fill-color-blank: var(--app-surface, #ffffff);
  --el-border-color: var(--app-border, #e2e8f0);
  --el-border-color-hover: var(--app-border-strong, #cbd5e1);
  --el-text-color-regular: var(--app-text, #1e293b);
  --el-text-color-placeholder: var(--app-text-muted, #94a3b8);
  --el-date-editor-width: 244px;
  --el-date-editor-daterange-width: 244px;
  display: inline-flex;
  align-items: center;
  flex: 0 0 auto;
}

.app-el-date-range.is-compact {
  --el-date-editor-width: 228px;
  --el-date-editor-daterange-width: 228px;
}

.app-el-date-range .el-date-editor--daterange.el-input__wrapper,
.app-el-date-range .el-date-editor.el-input__wrapper {
  box-sizing: border-box;
  width: var(--el-date-editor-daterange-width, 228px) !important;
  height: 38px;
  padding: 0 9px;
  border-radius: 10px;
  background-color: var(--app-surface, #ffffff);
  box-shadow: 0 0 0 1px var(--app-border, #e2e8f0) inset;
  transition: box-shadow 150ms ease, background-color 150ms ease;
}

.app-el-date-range.is-compact .el-date-editor--daterange.el-input__wrapper,
.app-el-date-range.is-compact .el-date-editor.el-input__wrapper {
  width: 228px !important;
  height: 34px;
  border-radius: 9px;
}

.app-el-date-range .el-date-editor.el-input__wrapper:hover {
  box-shadow: 0 0 0 1px var(--app-border-strong, #cbd5e1) inset;
}

.app-el-date-range .el-date-editor.el-input__wrapper.is-focus {
  box-shadow:
    0 0 0 1px var(--app-accent, #5b5cf6) inset,
    0 0 0 3px color-mix(in srgb, var(--app-accent, #5b5cf6) 14%, transparent);
}

.app-el-date-range.has-value .el-date-editor.el-input__wrapper {
  background-color: color-mix(in srgb, var(--app-accent-soft, #eef2ff) 32%, var(--app-surface, #ffffff));
  box-shadow: 0 0 0 1px color-mix(in srgb, var(--app-accent, #5b5cf6) 38%, var(--app-border, #e2e8f0)) inset;
}

.app-el-date-range .el-range-input {
  color: var(--app-text, #1e293b);
  background: transparent;
  font-family: inherit;
  font-size: 12px;
  font-variant-numeric: tabular-nums;
}

.app-el-date-range .el-range-input::placeholder {
  color: var(--app-text-muted, #94a3b8);
}

.app-el-date-range .el-range-separator {
  flex: 0 0 auto;
  padding: 0 4px;
  color: var(--app-text-muted, #94a3b8);
  font-size: 12px;
}

.app-el-date-range .el-range__icon,
.app-el-date-range .el-range__close-icon {
  color: var(--app-text-muted, #94a3b8);
}

.app-el-date-popper.el-popper {
  --el-color-primary: var(--app-accent, #5b5cf6);
  --el-bg-color: var(--app-surface, #ffffff);
  --el-bg-color-overlay: var(--app-surface, #ffffff);
  --el-fill-color-blank: var(--app-surface, #ffffff);
  --el-fill-color-light: var(--app-surface-hover, #f1f5f9);
  --el-border-color: var(--app-border, #e2e8f0);
  --el-border-color-light: var(--app-border, #e2e8f0);
  --el-border-color-lighter: var(--app-border, #e2e8f0);
  --el-text-color-primary: var(--app-text, #1e293b);
  --el-text-color-regular: var(--app-text, #1e293b);
  --el-text-color-secondary: var(--app-text-secondary, #64748b);
  --el-text-color-placeholder: var(--app-text-muted, #94a3b8);
  --el-datepicker-border-color: var(--app-border, #e2e8f0);
  --el-datepicker-inner-border-color: var(--app-border, #e2e8f0);
  --el-datepicker-icon-color: var(--app-text-secondary, #64748b);
  --el-datepicker-header-text-color: var(--app-text, #1e293b);
  --el-datepicker-off-text-color: var(--app-text-muted, #94a3b8);
  --el-datepicker-inrange-bg-color: color-mix(in srgb, var(--app-accent-soft, #eef2ff) 75%, var(--app-surface, #ffffff));
  --el-datepicker-inrange-hover-bg-color: var(--app-accent-soft, #eef2ff);
  --el-datepicker-active-color: var(--app-accent, #5b5cf6);
  --el-datepicker-hover-text-color: var(--app-accent, #5b5cf6);
  z-index: 3200 !important;
  opacity: 1 !important;
  border: 1px solid var(--app-border, #e2e8f0) !important;
  border-radius: 14px !important;
  background-color: #ffffff !important;
  box-shadow: 0 20px 50px rgb(15 23 42 / 20%) !important;
  overflow: hidden;
}

:root[data-app-theme='dark'] .app-el-date-popper.el-popper {
  background-color: #202020 !important;
  box-shadow: 0 22px 54px rgb(0 0 0 / 52%) !important;
}

.app-el-date-popper .el-picker-panel,
.app-el-date-popper .el-picker-panel__body-wrapper,
.app-el-date-popper .el-picker-panel__body,
.app-el-date-popper .el-date-range-picker__content {
  color: var(--app-text, #1e293b);
  background-color: #ffffff !important;
}

:root[data-app-theme='dark'] .app-el-date-popper .el-picker-panel,
:root[data-app-theme='dark'] .app-el-date-popper .el-picker-panel__body-wrapper,
:root[data-app-theme='dark'] .app-el-date-popper .el-picker-panel__body,
:root[data-app-theme='dark'] .app-el-date-popper .el-date-range-picker__content {
  background-color: #202020 !important;
}

.app-el-date-popper .el-picker-panel__sidebar {
  width: 96px;
  padding: 8px 6px;
  border-right: 1px solid var(--app-border, #e2e8f0);
  background-color: #f6f7fb !important;
}

:root[data-app-theme='dark'] .app-el-date-popper .el-picker-panel__sidebar {
  background-color: #191919 !important;
}

.app-el-date-popper .el-picker-panel__sidebar + .el-picker-panel__body {
  margin-left: 96px;
}

.app-el-date-popper .el-picker-panel__shortcut {
  padding: 6px 10px;
  border-radius: 7px;
  color: var(--app-text-secondary, #64748b);
  font-size: 12.5px;
  line-height: 1.4;
  transition: background-color 130ms ease, color 130ms ease;
}

.app-el-date-popper .el-picker-panel__shortcut:hover {
  color: var(--app-accent, #5b5cf6);
  background: var(--app-accent-soft, #eef2ff);
}

.app-el-date-popper .el-date-range-picker__content.is-left {
  border-right: 1px solid var(--app-border, #e2e8f0);
}

.app-el-date-popper .el-date-table th {
  border-bottom: 1px solid var(--app-border, #e2e8f0);
  color: var(--app-text-secondary, #64748b);
  font-weight: 600;
}

.app-el-date-popper .el-popper__arrow::before {
  border-color: var(--app-border, #e2e8f0) !important;
  background: var(--app-surface, #ffffff) !important;
}
</style>
