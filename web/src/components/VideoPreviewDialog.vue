<script setup lang="ts">
import { Film, X } from 'lucide-vue-next'
import { nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { tr } from '@/i18n'

const props = withDefaults(defineProps<{
  open: boolean
  src: string
  title?: string
}>(), { title: '' })

const emit = defineEmits<{ close: [] }>()

const dialog = ref<HTMLDialogElement | null>(null)
const player = ref<HTMLVideoElement | null>(null)
const loadFailed = ref(false)

function pausePlayer() {
  player.value?.pause()
}

function closeDialog() {
  pausePlayer()
  if (dialog.value?.open) dialog.value.close()
}

function handleClose() {
  pausePlayer()
  loadFailed.value = false
  emit('close')
}

function backdropClick(event: MouseEvent) {
  if (event.target === dialog.value) closeDialog()
}

function keydown(event: KeyboardEvent) {
  event.stopPropagation()
}

watch(() => [props.open, props.src] as const, async ([open, src]) => {
  await nextTick()
  if (!dialog.value) return
  if (!open || !src) {
    pausePlayer()
    if (dialog.value.open) dialog.value.close()
    return
  }
  loadFailed.value = false
  await nextTick()
  if (!props.open || !dialog.value) return
  if (!dialog.value.open) dialog.value.showModal()
}, { immediate: true })

onBeforeUnmount(() => {
  pausePlayer()
  if (dialog.value?.open) dialog.value.close()
})
</script>

<template>
  <Teleport to="body">
    <dialog
      ref="dialog"
      class="video-preview-dialog"
      :aria-label="tr('{p0}视频预览', { p0: title || tr('参考视频') })"
      @keydown="keydown"
      @click="backdropClick"
      @close="handleClose"
    >
      <section v-if="open && src" class="video-preview-dialog__panel" @click.stop>
        <header class="video-preview-dialog__header">
          <div class="video-preview-dialog__title">
            <Film :size="17" aria-hidden="true" />
            <strong>{{ title || tr('参考视频') }}</strong>
          </div>
          <button
            type="button"
            class="video-preview-dialog__close"
            autofocus
            :aria-label="tr('关闭视频预览')"
            :title="tr('关闭')"
            @click="closeDialog"
          >
            <X :size="18" aria-hidden="true" />
          </button>
        </header>
        <div class="video-preview-dialog__stage">
          <p v-if="loadFailed" role="status">{{ tr('视频加载失败，请检查文件是否仍可访问') }}</p>
          <video
            v-else
            ref="player"
            :key="src"
            :src="src"
            controls
            autoplay
            playsinline
            @error="loadFailed = true"
          />
        </div>
      </section>
    </dialog>
  </Teleport>
</template>

<style scoped>
.video-preview-dialog {
  position: fixed;
  inset: 0;
  width: 100%;
  max-width: none;
  height: 100dvh;
  max-height: none;
  margin: 0;
  padding: 24px;
  box-sizing: border-box;
  overflow: hidden;
  border: 0;
  background: transparent;
}
.video-preview-dialog[open] {
  display: grid;
  place-items: center;
}
.video-preview-dialog:modal {
  overscroll-behavior: contain;
}
.video-preview-dialog::backdrop {
  background: rgb(15 17 23 / 74%);
  backdrop-filter: blur(8px);
}
.video-preview-dialog__panel {
  display: grid;
  width: min(980px, calc(100vw - 48px));
  max-height: calc(100dvh - 48px);
  grid-template-rows: 52px minmax(0, 1fr);
  overflow: hidden;
  border: 1px solid var(--app-border);
  border-radius: 16px;
  color: var(--app-text);
  background: var(--app-surface);
  box-shadow: 0 24px 72px rgb(12 15 24 / 36%);
}
.video-preview-dialog__header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 0 14px 0 18px;
  border-bottom: 1px solid var(--app-border);
}
.video-preview-dialog__title {
  display: flex;
  min-width: 0;
  align-items: center;
  gap: 8px;
}
.video-preview-dialog__title strong {
  overflow: hidden;
  font-size: 14px;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.video-preview-dialog__close {
  display: inline-grid;
  width: 34px;
  height: 34px;
  flex-shrink: 0;
  place-items: center;
  padding: 0;
  border: 1px solid var(--app-border);
  border-radius: 8px;
  color: var(--app-text-secondary);
  background: var(--app-surface-muted);
  cursor: pointer;
}
.video-preview-dialog__close:hover {
  color: var(--app-text);
  background: var(--app-fill-subtle);
}
.video-preview-dialog__close:focus-visible {
  outline: 2px solid var(--app-accent);
  outline-offset: 2px;
}
.video-preview-dialog__stage {
  display: grid;
  min-width: 0;
  min-height: 0;
  place-items: center;
  background: #13151b;
}
.video-preview-dialog__stage video {
  display: block;
  width: 100%;
  max-height: calc(100dvh - 104px);
  object-fit: contain;
}
.video-preview-dialog__stage p {
  margin: 0;
  padding: 32px 24px;
  color: #b8bdc9;
  font-size: 13px;
}
@media (max-width: 520px) {
  .video-preview-dialog { padding: 10px; }
  .video-preview-dialog__panel { width: calc(100vw - 20px); max-height: calc(100dvh - 20px); }
}
</style>
