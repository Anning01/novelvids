<script setup lang="ts">
import { Copy, Download, Pencil, Power, Star, Trash2 } from 'lucide-vue-next'
import AppButton from '@/components/AppButton.vue'
import { tr } from '@/i18n'
import type { CreativeSkill } from './skillsApi'

defineProps<{
  skill: CreativeSkill
  defaultId: number
  busy: boolean
  exportingId?: number | null
}>()

defineEmits<{
  edit: []
  duplicate: []
  exportZip: []
  default: []
  toggle: []
  remove: []
}>()
</script>

<template>
  <div class="skill-row-actions app-table-actions">
    <AppButton
      type="button"
      variant="ghost"
      size="sm"
      :disabled="busy"
      aria-haspopup="dialog"
      @click="$emit('edit')"
    ><Pencil :size="13" aria-hidden="true" />{{ skill.builtin ? tr('复制并编辑') : tr('编辑与调试') }}</AppButton>

    <AppButton
      v-if="skill.is_active && skill.id !== defaultId"
      type="button"
      variant="ghost"
      size="sm"
      :disabled="busy"
      @click="$emit('default')"
    ><Star :size="13" aria-hidden="true" />{{ tr('设为默认') }}</AppButton>

    <AppButton
      v-if="!skill.builtin"
      type="button"
      variant="ghost"
      size="sm"
      :disabled="busy"
      :title="tr('基于此 Skill 复制创建新副本')"
      @click="$emit('duplicate')"
    ><Copy :size="13" aria-hidden="true" />{{ tr('复制') }}</AppButton>

    <AppButton
      type="button"
      variant="ghost"
      size="sm"
      :disabled="busy"
      :loading="exportingId === skill.id"
      :title="tr('导出为标准 Skill ZIP 压缩包')"
      @click="$emit('exportZip')"
    ><Download :size="13" aria-hidden="true" />{{ tr('导出') }}</AppButton>

    <AppButton
      v-if="!skill.builtin"
      type="button"
      variant="ghost"
      size="sm"
      :disabled="busy"
      @click="$emit('toggle')"
    ><Power :size="13" aria-hidden="true" />{{ skill.is_active ? tr('停用') : tr('启用') }}</AppButton>

    <AppButton
      v-if="!skill.builtin"
      type="button"
      variant="ghost"
      size="sm"
      class="skill-delete-btn"
      :disabled="busy"
      :title="tr('永久删除此自定义 Skill')"
      @click="$emit('remove')"
    ><Trash2 :size="13" aria-hidden="true" />{{ tr('删除') }}</AppButton>
  </div>
</template>

<style scoped>
.skill-row-actions {
  display: inline-flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 4px;
}

.skill-delete-btn {
  color: #dc2626;
}

.skill-delete-btn:hover:not(:disabled) {
  color: #b91c1c;
  background: color-mix(in srgb, #ef4444 12%, var(--app-surface));
}
</style>
