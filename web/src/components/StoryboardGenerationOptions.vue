<script setup lang="ts">
import { tr } from '@/i18n'
import AppSwitch from './AppSwitch.vue'
import ImageModelSelect from './ImageModelSelect.vue'

defineProps<{ enabled: boolean; disabled: boolean }>()
const model = defineModel<string>({required: true})
const blockingMaps = defineModel<boolean>('blockingMaps', { default: false })
const emit = defineEmits<{ toggle: [enabled: boolean] }>()
</script>
<template>
  <div class="sheet-options">
    <AppSwitch v-model="blockingMaps" size="sm" :disabled="disabled" :label="tr('生成空间定位图')" />
    <AppSwitch :model-value="enabled" size="sm" :disabled="disabled" :label="tr('同时生成故事版')" @update:model-value="emit('toggle', $event)" />
    <ImageModelSelect v-if="enabled" v-model="model" :label="tr('线稿生图模型')" :empty-label="tr('选择故事版生图模型')" :disabled="disabled" />
  </div>
</template>
<style scoped>
.sheet-options { display: inline-flex; align-items: center; gap: 14px; flex-wrap: wrap; min-height: 44px; }
</style>
