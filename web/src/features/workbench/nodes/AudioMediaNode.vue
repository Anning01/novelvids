<script setup lang="ts">
import { tr } from '@/i18n'
import { useLibraryMedia } from '@/features/resource-library/useLibraryMedia'

import type { NodeProps } from '@vue-flow/core'
import { Upload, Volume2 } from 'lucide-vue-next'
import { computed, ref } from 'vue'
import { notice } from '@/shared/notice'
import WorkbenchAudioMedia from '../components/WorkbenchAudioMedia.vue'
import WorkbenchNodeFrame from '../components/WorkbenchNodeFrame.vue'
import { useWorkbenchStore } from '../store/workbenchStore'

const props = defineProps<NodeProps>()
const store = useWorkbenchStore()
const uploading = ref(false)
const { url, error: libraryError } = useLibraryMedia(() => props.data)
const title = computed(() => String(props.data.title || props.data.originalFilename || tr('上传音频')))
const durationSeconds = computed(() => Number(props.data.durationSeconds) || 0)

async function replace(event: Event) {
  const input = event.currentTarget as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file) return
  uploading.value = true
  try {
    await store.replaceUploadedMedia(props.id, file)
  } catch (error) {
    notice.error(error instanceof Error ? error.message : tr('音频上传失败'))
  } finally {
    uploading.value = false
  }
}
</script>

<template>
  <WorkbenchNodeFrame v-bind="props" :data="{ ...data, kind: 'audio_media', title, status: uploading ? tr('上传中') : 'ready' }">
    <div class="workbench-uploaded-media-node workbench-uploaded-audio-node">
      <span class="workbench-uploaded-media-node__type"><Volume2 :size="14" aria-hidden="true" />{{ tr('音频') }}</span>
      <WorkbenchAudioMedia v-if="url && !libraryError" :src="url" :title="title" :source-label="tr('上传音频')" :duration-seconds="durationSeconds" @duration="store.updateUploadedMediaMetadata(props.id, { durationSeconds: $event })" />
      <div v-else class="workbench-media-placeholder">{{ libraryError || tr('音频不可用') }}</div>
      <label class="workbench-uploaded-media-node__replace" :class="{ 'is-disabled': uploading }">
        <Upload :size="14" aria-hidden="true" />{{ uploading ? tr('上传中…') : tr('重新上传') }}
        <input type="file" accept="audio/mpeg,audio/wav,audio/mp4,audio/webm" :aria-label="tr('上传资产音频')" :disabled="uploading" @change="replace">
      </label>
    </div>
  </WorkbenchNodeFrame>
</template>
