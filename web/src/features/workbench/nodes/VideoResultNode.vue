<script setup lang="ts">
import { tr } from '@/i18n'

import type { NodeProps } from '@vue-flow/core'
import { Download, LoaderCircle, RefreshCw, Trash2 } from 'lucide-vue-next'
import { computed, ref } from 'vue'
import { statusLabel } from '@/api'
import { extractVideoErrorText } from '@/shared/videoGenerationError'
import { videoRecoveryLabel } from '@/shared/videoRecovery'
import { downloadFile } from '@/shared/downloadFile'
import { confirmVideoDeletion } from '@/shared/confirmCreativeDeletion'
import { notice } from '@/shared/notice'
import { useAuthStore } from '@/features/auth/authStore'
import AppButton from '@/components/AppButton.vue'
import type { Video } from '@/types'
import { TaskStatusEnum } from '@/types'
import SaveVideoToLibrary from '@/features/resource-library/SaveVideoToLibrary.vue'
import WorkbenchNodeFrame from '../components/WorkbenchNodeFrame.vue'
import WorkbenchVideoMedia from '../components/WorkbenchVideoMedia.vue'
import { videoAspectRatio, videoCoverUrl, videoDownloadFilename, videoPixelSize, videoResolution } from '../graph/videoMedia'
import { useWorkbenchStore } from '../store/workbenchStore'

const props = defineProps<NodeProps>()
const store = useWorkbenchStore()
const auth = useAuthStore()
const canDelete = computed(() => !auth.enabled || ['admin', 'creator', 'super'].includes(auth.role || ''))
const video = computed(() => props.data.video as Video)
const processing = computed(() => ![TaskStatusEnum.COMPLETED, TaskStatusEnum.FAILED, TaskStatusEnum.CANCELLED].includes(video.value.status))
const failed = computed(() => [TaskStatusEnum.FAILED, TaskStatusEnum.CANCELLED].includes(video.value.status))
const failureMessage = computed(() => {
  const defaultMsg = video.value.status === TaskStatusEnum.CANCELLED ? tr('生成任务已取消') : tr('视频生成失败')
  return extractVideoErrorText(video.value.metadata, defaultMsg)
})
const title = computed(() => tr('视频结果 · #{p0}', { p0: video.value.id }))
const filename = computed(() => videoDownloadFilename(video.value, title.value))
const downloading = ref(false)
const removing = ref(false)
const downloadError = ref('')
const measuredVideoSize = ref<{ width: number; height: number } | null>(null)
const displayedRatio = computed(() => measuredVideoSize.value
  ? `${measuredVideoSize.value.width}:${measuredVideoSize.value.height}`
  : videoAspectRatio(video.value))
const mediaSizeLabel = computed(() => {
  const size = measuredVideoSize.value || videoPixelSize(video.value)
  const pixelSize = size ? `${Math.round(size.width)} × ${Math.round(size.height)}` : ''
  return [videoResolution(video.value), videoAspectRatio(video.value), pixelSize].filter(Boolean).join(' · ')
})

async function downloadVideo() {
  if (!video.value.url || downloading.value) return
  downloading.value = true
  downloadError.value = ''
  try {
    await downloadFile(video.value.url, filename.value)
  } catch (error) {
    downloadError.value = error instanceof Error ? error.message : tr('视频下载失败')
  } finally {
    downloading.value = false
  }
}

async function removeVideo() {
  if (removing.value) return
  const target = video.value
  removing.value = true
  try {
    if (!await confirmVideoDeletion(title.value)) return
    await store.deleteVideoResult(target)
    notice.success(tr('视频已删除'))
  } catch (error) {
    notice.error(error instanceof Error ? error.message : tr('视频删除失败'))
  } finally {
    removing.value = false
  }
}
</script>

<template>
  <WorkbenchNodeFrame
    v-bind="props"
    :data="{ ...data, kind: 'video_result', title, status: videoRecoveryLabel(video) || statusLabel(video.status), body_flush: true, floating_header: true, borderless_media: true }"
  >
    <template v-if="mediaSizeLabel" #meta>
      <span class="workbench-node-frame__media-size">{{ mediaSizeLabel }}</span>
    </template>
    <template #toolbar-actions>
      <button v-if="canDelete" type="button" :disabled="removing" :aria-label="tr('永久删除视频')"
        :title="tr('永久删除视频')" @click.stop="removeVideo">
        <Trash2 :size="16" aria-hidden="true" />
      </button>
      <button
        type="button"
        :disabled="!video.url || downloading"
        :aria-label="tr('下载视频，保存为 {p0}', { p0: filename })"
        :title="tr('下载 · {p0}', { p0: filename })"
        @click="downloadVideo"
      >
        <LoaderCircle v-if="downloading" class="workbench-node-context__loading-icon" :size="16" aria-hidden="true" />
        <Download v-else :size="16" aria-hidden="true" />
      </button>
    </template>
    <div class="workbench-node-content workbench-media-node">
      <SaveVideoToLibrary v-if="video.url && !processing && !failed" :source="{ source: 'video', source_id: video.id, name: title }" />
      <WorkbenchVideoMedia
        :src="video.url"
        :poster="videoCoverUrl(video)"
        :title="title"
        :ratio="displayedRatio"
        :running="processing"
        :running-label="videoRecoveryLabel(video)"
        :failure-label="videoRecoveryLabel(video)"
        :failed="failed"
        :error="failureMessage"
        :progress="typeof video.progress === 'number' ? video.progress : (typeof video.metadata?.progress === 'number' ? Number(video.metadata.progress) : 0)"
        @metadata="measuredVideoSize = $event"
      />
      <AppButton v-if="processing" class="workbench-inline-action" type="button" @click="store.refreshVideo(video.id)">
        <RefreshCw :size="14" aria-hidden="true" />{{ video.metadata?.download_retry_pending ? tr('重试同步') : tr('刷新状态') }} </AppButton>
      <p v-if="downloadError" role="alert">{{ downloadError }}</p>
    </div>
  </WorkbenchNodeFrame>
</template>
