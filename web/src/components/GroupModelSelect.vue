<script setup lang="ts">
import { computed } from 'vue'
import AppSelect, { type AppSelectOption } from './AppSelect.vue'
import { toGroupedSelectOption, type GroupedModelLike } from '@/shared/groupedModelOptions'

const props = withDefaults(defineProps<{
  modelValue: string
  models: GroupedModelLike[]
  ariaLabel: string
  emptyLabel?: string
  includeEmptyOption?: boolean
  density?: 'default' | 'compact'
  disabled?: boolean
  menuClass?: string
  menuZIndex?: number
  menuWidth?: number | 'auto' | string
}>(), {
  emptyLabel: '',
  includeEmptyOption: false,
  density: 'compact',
  disabled: false,
  menuClass: '',
  menuZIndex: 1000,
  menuWidth: undefined,
})

const emit = defineEmits<{
  'update:modelValue': [value: string]
}>()

const options = computed<AppSelectOption[]>(() => {
  const mapped = props.models.map(item => toGroupedSelectOption(item))
  if (props.includeEmptyOption) {
    return [{ value: '', label: props.emptyLabel }, ...mapped]
  }
  if (!mapped.length && props.emptyLabel) {
    return [{ value: '', label: props.emptyLabel }]
  }
  return mapped
})
</script>

<template>
  <AppSelect
    :model-value="modelValue"
    :options="options"
    :aria-label="ariaLabel"
    :density="density"
    :disabled="disabled || (!includeEmptyOption && !models.length)"
    :menu-class="menuClass"
    :menu-z-index="menuZIndex"
    :menu-width="menuWidth"
    @update:model-value="emit('update:modelValue', $event)"
  >
    <template v-if="$slots.leading" #leading="slotProps">
      <slot name="leading" v-bind="slotProps" />
    </template>
  </AppSelect>
</template>
