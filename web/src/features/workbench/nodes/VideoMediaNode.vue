<script setup lang="ts">
import { tr } from '@/i18n'

import type { NodeProps } from '@vue-flow/core'
import { LoaderCircle, Upload } from 'lucide-vue-next'
import { computed, ref, watch } from 'vue'
import { notice } from '@/shared/notice'
import SaveVideoToLibrary from '@/features/resource-library/SaveVideoToLibrary.vue'
import type { VideoResource } from '@/features/resource-library/types'
import { libraryApi } from '@/features/resource-library/api'
import { mediaUrl } from '@/api'
import WorkbenchNodeFrame from '../components/WorkbenchNodeFrame.vue'
import WorkbenchVideoMedia from '../components/WorkbenchVideoMedia.vue'
import { useWorkbenchStore } from '../store/workbenchStore'

const props = defineProps<NodeProps>()
const store = useWorkbenchStore()
const uploading = ref(false)
const fileInput = ref<HTMLInputElement | null>(null)
const libraryError = ref('')
const libraryResource = ref<VideoResource | null>(null)
const measuredVideoSize = ref<{ width: number; height: number } | null>(null)
let libraryRequest = 0
watch(() => props.data.library_resource_id, async value => {
  const request = ++libraryRequest
  libraryError.value = ''; libraryResource.value = null
  if (!value) return
  try { const response = await libraryApi.get(Number(value)); if (request === libraryRequest) libraryResource.value = response.data }
  catch { if (request === libraryRequest) libraryError.value = tr('资源视频已删除或不可用，请移除节点或重新上传') }
}, { immediate: true })
const url = computed(() => typeof props.data.url === 'string' ? props.data.url : '')
const resolvedUrl = computed(() => mediaUrl(libraryResource.value?.url || url.value))
const hasVideo = computed(() => Boolean(resolvedUrl.value && !libraryError.value))
const poster = computed(() => mediaUrl(libraryResource.value?.poster_url
  ?? (typeof props.data.poster_url === 'string' ? props.data.poster_url : '')))
const title = computed(() => String(props.data.title || props.data.originalFilename || tr('上传视频')))
const duration = computed(() => {
  const seconds = Number(props.data.durationSeconds)
  return Number.isFinite(seconds) && seconds > 0 ? tr('{p0} 秒', { p0: seconds.toFixed(1).replace(/\.0$/, '') }) : ''
})
const videoSize = computed(() => {
  if (measuredVideoSize.value) return measuredVideoSize.value
  const width = Number(props.data.width)
  const height = Number(props.data.height)
  return width > 0 && height > 0 ? { width, height } : null
})
const displayedRatio = computed(() => videoSize.value ? `${videoSize.value.width}:${videoSize.value.height}` : '')
const mediaMetaLabel = computed(() => [
  duration.value,
  videoSize.value ? `${Math.round(videoSize.value.width)} × ${Math.round(videoSize.value.height)}` : '',
].filter(Boolean).join(' · '))

async function replace(event: Event) {
  const input = event.currentTarget as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file) return
  uploading.value = true
  try {
    await store.replaceUploadedMedia(props.id, file)
  } catch (error) {
    notice.error(error instanceof Error ? error.message : tr('视频上传失败'))
  } finally {
    uploading.value = false
  }
}

function captureMetadata(size: { width: number; height: number }) {
  measuredVideoSize.value = size
  store.updateUploadedMediaMetadata(props.id, size)
}
</script>

<template>
  <div class="workbench-node-component">
    <WorkbenchNodeFrame
      v-bind="props"
      :data="{
        ...data,
        kind: 'video_media',
        title,
        status: uploading ? tr('上传中') : 'ready',
        body_flush: hasVideo,
        body_draggable: true,
        floating_header: hasVideo,
        borderless_media: hasVideo,
      }"
    >
      <template v-if="mediaMetaLabel" #meta>
        <span class="workbench-node-frame__media-size">{{ mediaMetaLabel }}</span>
      </template>
      <template #toolbar-actions>
        <button
          type="button"
          :disabled="uploading"
          :aria-label="tr('重新上传')"
          :title="tr('重新上传')"
          @click="fileInput?.click()"
        >
          <LoaderCircle v-if="uploading" class="workbench-node-context__loading-icon" :size="16" aria-hidden="true" />
          <Upload v-else :size="16" aria-hidden="true" />
        </button>
        <input
          ref="fileInput"
          class="workbench-visually-hidden"
          type="file"
          accept="video/mp4,video/webm,video/quicktime"
          :aria-label="tr('上传资产视频')"
          :disabled="uploading"
          @change="replace"
        >
        <SaveVideoToLibrary v-if="data.upload_source_id && hasVideo" :source="{ source: 'upload', source_id: Number(data.upload_source_id), name: title }" />
      </template>
      <div class="workbench-node-content workbench-media-node workbench-video-production">
        <WorkbenchVideoMedia
          v-if="hasVideo"
          :src="resolvedUrl"
          :poster="poster"
          :title="title"
          :ratio="displayedRatio"
          @metadata="captureMetadata"
        />
        <div v-else class="workbench-media-placeholder">{{ libraryError || tr('视频不可用') }}</div>
      </div>
    </WorkbenchNodeFrame>
  </div>
</template>

<style scoped>
.workbench-video-production {
  position: relative;
  overflow: hidden;
  border-radius: 14px;
  background: transparent;
  gap: 0;
}
</style>
