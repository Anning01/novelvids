<script setup lang="ts">
import { computed, onBeforeUnmount, ref } from 'vue'
import { Compass } from 'lucide-vue-next'
import { api, sleep } from '@/api'
import { tr } from '@/i18n'
import AppButton from './AppButton.vue'
import type { Scene } from '@/types'

const props = defineProps<{
  scene: Scene
  assistantModelConfigId?: number
  disabled?: boolean
  beforeGenerate?: () => Promise<void>
}>()

const emit = defineEmits<{
  updated: [scene: Scene]
  submitted: [taskId: string]
}>()

const busy = ref(false)
const submitting = ref(false)
const failed = ref(false)
const error = ref('')
let controller: AbortController | null = null

const hasBlockingMap = computed(() => Boolean(props.scene.blocking_reference))
const label = computed(() => {
  if (busy.value || submitting.value) return tr('生成中')
  if (failed.value) return tr('重试定位图')
  return hasBlockingMap.value ? tr('重新生成定位图') : tr('生成定位图')
})
const ariaLabel = computed(() => {
  if (failed.value) return tr('重试生成空间定位图')
  return hasBlockingMap.value ? tr('重新生成空间定位图') : tr('生成空间定位图')
})

async function follow(taskId: string) {
  const current = new AbortController()
  controller?.abort()
  controller = current
  busy.value = true
  error.value = ''
  try {
    for (;;) {
      const task = (await api.task(taskId, current.signal)).data
      if ([3, 4, 5].includes(task.status)) {
        if (task.status !== 3) {
          throw new Error(task.error_message || tr('空间定位图未完成，可重新生成。'))
        }
        const updated = (await api.scene(props.scene.id)).data
        failed.value = false
        emit('updated', updated)
        break
      }
      await sleep(1500, current.signal)
      if (current.signal.aborted) return
    }
  } catch (caught) {
    if (!current.signal.aborted) {
      failed.value = true
      error.value = (caught as Error).message
    }
  } finally {
    if (controller === current) busy.value = false
  }
}

async function generate() {
  if (busy.value || submitting.value || props.disabled) return
  const restart = failed.value
  submitting.value = true
  error.value = ''
  failed.value = false
  try {
    await props.beforeGenerate?.()
    const task = (await api.generateBlockingMap(props.scene.id, props.assistantModelConfigId, restart)).data
    emit('submitted', task.id)
    await follow(task.id)
  } catch (caught) {
    failed.value = true
    error.value = (caught as Error).message
  } finally {
    submitting.value = false
  }
}

onBeforeUnmount(() => controller?.abort())
</script>

<template>
  <div class="blocking-actions">
    <AppButton
      variant="secondary"
      size="sm"
      :aria-label="ariaLabel"
      :title="ariaLabel"
      :loading="busy || submitting"
      :disabled="disabled || busy || submitting"
      @click="generate"
    >
      <Compass v-if="!busy && !submitting" :size="15" aria-hidden="true" />
      {{ label }}
    </AppButton>
    <small v-if="error" class="blocking-error" role="alert">{{ error }}</small>
  </div>
</template>

<style scoped>
.blocking-actions { display: flex; flex-wrap: wrap; align-items: center; justify-content: flex-end; gap: 6px; min-width: 0; max-width: 100%; }
.blocking-error {
  flex: 1 0 100%;
  max-width: 100%;
  padding: 6px 10px;
  border-radius: 8px;
  font-size: 11px;
  line-height: 1.5;
  color: var(--app-danger, var(--creation-danger, #dc2626));
  background: color-mix(in srgb, var(--app-danger, var(--creation-danger, #dc2626)) 8%, var(--app-surface));
  border: 1px solid color-mix(in srgb, var(--app-danger, var(--creation-danger, #dc2626)) 24%, var(--app-border));
  overflow-wrap: anywhere;
  word-break: break-word;
}
</style>
