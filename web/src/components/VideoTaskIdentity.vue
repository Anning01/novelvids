<script setup lang="ts">
import { computed } from 'vue'
import { dateLocale, tr } from '@/i18n'
import type { Video, VideoGenerationModel } from '@/types'

const props = defineProps<{ video?: Video | null; models?: VideoGenerationModel[] }>()

function text(value: unknown) {
  return typeof value === 'string' && value.trim() ? value.trim() : ''
}

const metadata = computed(() => props.video?.metadata || {})
const matchedModel = computed(() => props.models?.find(item => item.config_id === Number(metadata.value.model_config_id)))
const modelName = computed(() => text(metadata.value.model_name) || text(matchedModel.value?.name))
const modelId = computed(() => text(metadata.value.model) || text(matchedModel.value?.model))
const configId = computed(() => {
  const value = metadata.value.model_config_id
  return typeof value === 'number' || typeof value === 'string' ? String(value) : ''
})
const channel = computed(() => [
  text(metadata.value.group_name) || text(matchedModel.value?.group_name),
  text(metadata.value.api_protocol),
].filter(Boolean).join(' · '))
const taskId = computed(() => text(metadata.value.agent_run_id))
const providerTaskId = computed(() => text(props.video?.external_task_id))
const createdAt = computed(() => {
  const value = props.video?.created_at
  return value && Number.isFinite(Date.parse(value))
    ? new Date(value).toLocaleString(dateLocale.value, { hour12: false })
    : ''
})
const modelIdLabel = computed(() => {
  if (!modelId.value) return tr('未记录')
  return configId.value ? `${modelId.value} · #${configId.value}` : modelId.value
})
</script>

<template>
  <dl v-if="video" class="video-task-identity" :aria-label="tr('任务信息')">
    <div><dt>{{ tr('模型') }}</dt><dd>{{ modelName || modelId || tr('未记录') }}</dd></div>
    <div><dt>{{ tr('模型 ID') }}</dt><dd>{{ modelIdLabel }}</dd></div>
    <div><dt>{{ tr('渠道') }}</dt><dd>{{ channel || tr('未记录') }}</dd></div>
    <div>
      <dt>{{ tr('发起时间') }}</dt>
      <dd><time v-if="createdAt" :datetime="video?.created_at">{{ createdAt }}</time><template v-else>{{ tr('未记录') }}</template></dd>
    </div>
    <div><dt>{{ tr('视频记录 ID') }}</dt><dd>#{{ video?.id ?? tr('未记录') }}</dd></div>
    <div><dt>{{ tr('任务 ID') }}</dt><dd>{{ taskId || tr('未记录') }}</dd></div>
    <div><dt>{{ tr('供应商任务 ID') }}</dt><dd>{{ providerTaskId || tr('未记录') }}</dd></div>
  </dl>
</template>

<style scoped>
.video-task-identity {
  display: grid;
  box-sizing: border-box;
  width: 100%;
  gap: 6px;
  margin: 0;
  padding: 11px 13px;
  border: 1px solid var(--app-border, #e4e7ef);
  border-radius: 10px;
  background: var(--app-fill-subtle, var(--app-surface-muted, #f6f7fa));
  color: var(--app-text-secondary, #5f6574);
  font-size: 11.5px;
  line-height: 1.5;
  text-align: left;
}
.video-task-identity > div {
  display: grid;
  grid-template-columns: 80px minmax(0, 1fr);
  align-items: baseline;
  gap: 10px;
}
.video-task-identity dt {
  color: var(--app-text-muted, #868d9d);
  font-size: 11px;
  white-space: nowrap;
}
.video-task-identity dd {
  min-width: 0;
  margin: 0;
  overflow-wrap: anywhere;
  color: var(--app-text, #262a36);
  font-variant-numeric: tabular-nums;
  user-select: text;
}
</style>
