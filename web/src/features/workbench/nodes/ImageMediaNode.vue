<script setup lang="ts">
import { tr } from '@/i18n'
import { useLibraryMedia } from '@/features/resource-library/useLibraryMedia'

import type { NodeProps } from '@vue-flow/core'
import { Download, History, ImageUp, LoaderCircle, Pencil } from 'lucide-vue-next'
import { computed, inject, ref } from 'vue'
import StoryboardSheetHistory from '@/components/StoryboardSheetHistory.vue'
import { downloadFile } from '@/shared/downloadFile'
import { notice } from '@/shared/notice'
import ImageAnnotationDialog from '../components/ImageAnnotationDialog.vue'
import WorkbenchNodeFrame from '../components/WorkbenchNodeFrame.vue'
import WorkbenchPromptEditorPanel from '../components/WorkbenchPromptEditorPanel.vue'
import { workbenchPromptEditorKey } from '../prompt/promptEditor'
import { useWorkbenchStore } from '../store/workbenchStore'
import type { ImageAnnotation } from '../types/workbenchTypes'
import { useStoryboardSheetPromptEditor } from './useStoryboardSheetPromptEditor'

const props = defineProps<NodeProps>()
const store = useWorkbenchStore()
const promptEditor = inject(workbenchPromptEditorKey, null)
const {
  prompt: sheetPrompt,
  sheetError,
  historyOpen: sheetHistoryOpen,
  sheetScene,
  promptEditorConfig,
  promptEditorOpen,
  sheetMaterials,
  sheetMentions,
  addSheetMaterial,
  applyUpdatedScene: applySheetScene,
} = useStoryboardSheetPromptEditor(props.id, () => props.data, store)
const uploading = ref(false)
const downloading = ref(false)
const annotationOpen = ref(false)
const fileInput = ref<HTMLInputElement | null>(null)
const { url, error: libraryError } = useLibraryMedia(() => props.data)
const hasImage = computed(() => Boolean(url.value && !libraryError.value))
const title = computed(() => String(props.data.title || props.data.originalFilename || tr('上传图片')))
const annotations = computed(() => Array.isArray(props.data.annotations) ? props.data.annotations as ImageAnnotation[] : [])
const dimensions = computed(() => {
  const width = Number(props.data.width)
  const height = Number(props.data.height)
  return width > 0 && height > 0 ? `${width} × ${height}` : ''
})

async function replace(event: Event) {
  const input = event.currentTarget as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file) return
  uploading.value = true
  try {
    await store.replaceUploadedMedia(props.id, file)
  } catch (error) {
    notice.error(error instanceof Error ? error.message : tr('图片上传失败'))
  } finally {
    uploading.value = false
  }
}

async function downloadImage() {
  if (!url.value || downloading.value) return
  downloading.value = true
  try {
    const filename = String(props.data.originalFilename || title.value || 'image.png')
    await downloadFile(url.value, filename)
  } catch (error) {
    notice.error(error instanceof Error ? error.message : tr('图片下载失败'))
  } finally {
    downloading.value = false
  }
}

function captureDimensions(event: Event) {
  const image = event.currentTarget as HTMLImageElement
  store.updateUploadedMediaMetadata(props.id, { width: image.naturalWidth, height: image.naturalHeight })
}
function saveAnnotations(next: ImageAnnotation[]) {
  store.saveImageAnnotations(props.id, next)
  annotationOpen.value = false
}
</script>

<template>
  <div class="workbench-node-component">
    <WorkbenchNodeFrame
      v-bind="props"
      :data="{
        ...data,
        kind: 'image_media',
        title,
        status: uploading ? tr('上传中') : 'ready',
        body_flush: hasImage,
        body_draggable: hasImage,
        floating_header: hasImage,
        borderless_media: hasImage,
      }"
    >
      <template v-if="dimensions" #meta>
        <span class="workbench-node-frame__media-size">{{ dimensions }}</span>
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
          <ImageUp v-else :size="16" aria-hidden="true" />
        </button>
        <input
          ref="fileInput"
          class="workbench-visually-hidden"
          type="file"
          accept="image/png,image/jpeg,image/webp"
          :aria-label="tr('上传资产图片')"
          :disabled="uploading"
          @change="replace"
        >
        <button
          v-if="hasImage"
          type="button"
          :aria-label="tr('标注图片')"
          :title="annotations.length ? tr('已保存 {p0} 个标注', { p0: annotations.length }) : tr('标注图片')"
          @click="annotationOpen = true"
        >
          <Pencil :size="16" aria-hidden="true" />
        </button>
        <button
          v-if="hasImage"
          type="button"
          :disabled="downloading"
          :aria-label="tr('下载图片')"
          :title="tr('下载图片')"
          @click="downloadImage"
        >
          <LoaderCircle v-if="downloading" class="workbench-node-context__loading-icon" :size="16" aria-hidden="true" />
          <Download v-else :size="16" aria-hidden="true" />
        </button>
      </template>
      <div class="workbench-node-content">
        <img
          v-if="hasImage"
          class="workbench-uploaded-image-preview"
          :src="url"
          :alt="tr('{p0}预览', { p0: title })"
          draggable="false"
          loading="lazy"
          decoding="async"
          @load="captureDimensions"
        >
        <div v-else class="workbench-media-placeholder">{{ sheetError || libraryError || tr('图片不可用') }}</div>
        <div v-if="sheetError && hasImage" class="workbench-sheet-node-error" role="alert">{{ sheetError }}</div>
      </div>
    </WorkbenchNodeFrame>
    <ImageAnnotationDialog :open="annotationOpen" :image-url="url" :model-value="annotations" @close="annotationOpen = false" @save="saveAnnotations" />
    <WorkbenchPromptEditorPanel
      v-if="promptEditorConfig"
      :open="promptEditorOpen"
      :node-key="props.id"
      :config="promptEditorConfig"
      :model-value="sheetPrompt"
      :materials="sheetMaterials"
      :mentions="sheetMentions"
      @update:model-value="sheetPrompt = $event"
      @add="addSheetMaterial"
      @close="promptEditor?.close(props.id)"
      @focus-reference="promptEditor?.focusReference($event)"
      @remove-reference="promptEditor?.removeReference($event)"
    >
      <template #footer-actions>
        <button
          type="button"
          class="workbench-prompt-panel__secondary-action"
          @click="sheetHistoryOpen = true"
        >
          <History :size="13" aria-hidden="true" />
          {{ tr('线稿历史与对比') }}
        </button>
      </template>
    </WorkbenchPromptEditorPanel>
    <StoryboardSheetHistory
      v-if="sheetScene"
      :open="sheetHistoryOpen"
      :scene="sheetScene"
      @close="sheetHistoryOpen = false"
      @updated="applySheetScene"
    />
  </div>
</template>

<style scoped>
.workbench-sheet-node-error {
  margin: 8px 10px 10px;
  padding: 8px 10px;
  border-radius: 8px;
  border: 1px solid color-mix(in srgb, var(--app-danger, #ef4444) 30%, var(--app-border, #e5e7ef));
  background: color-mix(in srgb, var(--app-danger, #ef4444) 10%, var(--app-surface, #fff));
  color: var(--app-danger, #dc2626);
  font-size: 12px;
  line-height: 1.45;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
:root[data-app-theme='dark'] .workbench-sheet-node-error {
  color: #fca5a5;
  background: rgb(239 68 68 / 14%);
  border-color: rgb(248 113 113 / 30%);
}
</style>
