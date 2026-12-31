<script setup lang="ts">
import { tr } from '@/i18n'

import type { EnumItem } from '@/types'
import { computed } from 'vue'
import WorkbenchSelect from './WorkbenchSelect.vue'

const props = defineProps<{
  modelValue: number | null
  options: EnumItem[]
  label?: string
}>()

const emit = defineEmits<{
  'update:modelValue': [value: number]
}>()

const selectOptions = computed(() => props.options.map(option => ({
  value: String(option.value),
  label: option.label,
  ...(option.description ? { description: option.description } : {}),
  ...(option.searchKeywords ? { searchKeywords: option.searchKeywords } : {}),
  ...(option.groupKey ? { groupKey: option.groupKey } : {}),
  ...(option.groupName ? { groupName: option.groupName } : {}),
  ...(option.discountBadge ? { discountBadge: option.discountBadge } : {}),
  ...(option.discountTone ? { discountTone: option.discountTone } : {}),
  ...(option.discountSort !== undefined ? { discountSort: option.discountSort } : {}),
  ...(option.billingModeBadge ? { billingModeBadge: option.billingModeBadge } : {}),
  ...(option.pricingDetail ? { pricingDetail: option.pricingDetail } : {}),
  ...(option.perkNote ? { perkNote: option.perkNote } : {}),
  ...(option.priceBadge ? { priceBadge: option.priceBadge } : {}),
  ...(option.isDefault ? { isDefault: true } : {}),
  ...(option.popularityBadge ? { popularityBadge: option.popularityBadge } : {}),
  ...(option.popularityTone ? { popularityTone: option.popularityTone } : {}),
})))

const selectedValue = computed(() => {
  const configured = String(props.modelValue ?? '')
  return selectOptions.value.some(option => option.value === configured)
    ? configured
    : selectOptions.value[0]?.value || ''
})

function select(value: string) {
  const modelType = Number(value)
  if (Number.isFinite(modelType)) emit('update:modelValue', modelType)
}
</script>

<template>
  <div class="media-generation-model-selector">
    <WorkbenchSelect
      :model-value="selectedValue"
      :options="selectOptions"
      :label="label || tr('视频模型')"
      :placeholder="tr('选择{p0}', { p0: label || '视频模型' })"
      @update:model-value="select"
    />
  </div>
</template>

<style scoped>
.media-generation-model-selector {
  min-width: 0;
}
/* Bounded compact popup width so horizontal group pills scroll cleanly instead of stretching wide. */
.media-generation-model-selector :deep(.workbench-select__content) {
  width: min(456px, calc(100vw - 32px));
  min-width: 100%;
  max-width: min(456px, calc(100vw - 32px));
}
.workbench-prompt-panel .media-generation-model-selector :deep(.workbench-select__content) {
  max-width: max(100%, min(456px, calc(100cqw - 1.5rem)));
}
.media-generation-model-selector :deep(.workbench-select__option-label) {
  white-space: normal;
  overflow-wrap: anywhere;
}
.media-generation-model-selector :deep(.workbench-select__item) {
  height: auto;
  min-height: 34px;
  text-align: start;
}
</style>
