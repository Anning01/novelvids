<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { AtSign, Film, ImageIcon, ImagePlus, LoaderCircle, Pause, Play, Plus, Volume2, X } from 'lucide-vue-next'
import AppButton from './AppButton.vue'
import ImageLightbox from './ImageLightbox.vue'
import VideoPreviewDialog from './VideoPreviewDialog.vue'
import { tr } from '@/i18n'
import { fallbackImage } from '@/shared/mediaFallback'

export interface ReferenceMediaStripItem {
  key: string
  kind: 'image' | 'video' | 'audio'
  label: string
  url: string
  thumbnailUrl?: string
  fallbackUrl?: string
  removable?: boolean
  unavailable?: boolean
  unavailableLabel?: string
  unavailableTitle?: string
  highlighted?: boolean
  mediaIndex?: number
  actionLabel?: string
  actionTitle?: string
  removeLabel?: string
}

const props = withDefaults(defineProps<{
  items: ReferenceMediaStripItem[]
  variant?: 'chip' | 'card' | 'compact'
  interaction?: 'insert' | 'preview'
  ariaLabel?: string
  allowAdd?: boolean
  addInputAccept?: string
  addLabel?: string
  uploading?: boolean
  disabled?: boolean
  previewGalleryOverride?: Array<{ src: string; alt: string }>
}>(), {
  variant: 'chip',
  interaction: 'insert',
  ariaLabel: undefined,
  allowAdd: false,
  addInputAccept: undefined,
  addLabel: undefined,
  uploading: false,
  disabled: false,
  previewGalleryOverride: undefined,
})

const emit = defineEmits<{
  select: [index: number, item: ReferenceMediaStripItem]
  remove: [index: number, item: ReferenceMediaStripItem]
  upload: []
  'upload-files': [files: File[]]
}>()

const previewImage = ref<ReferenceMediaStripItem | null>(null)
const previewVideo = ref<ReferenceMediaStripItem | null>(null)
const playingAudioKey = ref<string | null>(null)
const audioPreviewPlayer = ref<HTMLAudioElement | null>(null)
const strip = ref<HTMLDivElement | null>(null)

function stopAudioPreview() {
  const player = audioPreviewPlayer.value
  if (player && !player.paused) {
    try { player.pause() } catch { /* jsdom */ }
  }
  playingAudioKey.value = null
}

function toggleAudioPreview(item: ReferenceMediaStripItem) {
  const player = audioPreviewPlayer.value
  if (!player) return
  if (playingAudioKey.value === item.key) {
    stopAudioPreview()
    return
  }
  stopAudioPreview()
  player.src = item.url
  playingAudioKey.value = item.key
  try {
    const promise = player.play()
    if (promise && typeof promise.catch === 'function') {
      promise.catch(() => {
        if (playingAudioKey.value === item.key) playingAudioKey.value = null
      })
    }
  } catch {
    playingAudioKey.value = null
  }
}

watch(() => props.items.map(item => item.key), (keys) => {
  if (playingAudioKey.value && !keys.includes(playingAudioKey.value)) {
    stopAudioPreview()
  }
})

onBeforeUnmount(stopAudioPreview)

watch(() => props.items.length, (count, previous) => {
  if (props.variant === 'chip' && count > previous && strip.value) {
    strip.value.scrollLeft = strip.value.scrollWidth
  }
}, { flush: 'post' })

function revealFocusedControl(event: FocusEvent) {
  const target = event.target
  if (props.variant === 'chip' && target instanceof HTMLButtonElement && target.matches(':focus-visible')) {
    target.scrollIntoView({ block: 'nearest', inline: 'nearest' })
  }
}

const previewGallery = computed(() => {
  if (props.previewGalleryOverride?.length && props.previewGalleryOverride.some(entry => entry.src === previewImage.value?.url)) {
    return props.previewGalleryOverride
  }
  return props.items
    .filter(item => item.kind === 'image' && !item.unavailable)
    .map(item => ({ src: item.url, alt: item.label || tr('参考图片') }))
})

function showFirstFrame(event: Event) {
  const video = event.currentTarget as HTMLVideoElement
  if (!Number.isFinite(video.duration) || video.duration <= 0) return
  video.currentTime = Math.min(0.01, video.duration)
}

function handlePrimaryAction(index: number, item: ReferenceMediaStripItem) {
  if (item.unavailable) return
  if (props.interaction === 'preview') {
    if (item.kind === 'video') previewVideo.value = item
    else if (item.kind === 'audio') toggleAudioPreview(item)
    else previewImage.value = item
    return
  }
  emit('select', index, item)
}

function handleFileInput(event: Event) {
  const input = event.currentTarget as HTMLInputElement
  const files = Array.from(input.files || [])
  input.value = ''
  if (files.length) emit('upload-files', files)
}

function primaryAriaLabel(item: ReferenceMediaStripItem): string {
  if (item.actionLabel) return item.actionLabel
  if (props.interaction === 'preview') {
    if (item.kind === 'audio') {
      return playingAudioKey.value === item.key
        ? tr('暂停预览 {p0}', { p0: item.label || tr('参考音频') })
        : tr('播放预览 {p0}', { p0: item.label || tr('参考音频') })
    }
    return item.kind === 'video'
      ? tr('播放预览 {p0}', { p0: item.label || '参考视频' })
      : tr('放大查看 {p0}', { p0: item.label || '参考图片' })
  }
  return tr('引用 {p0}', { p0: item.label })
}

function primaryTitle(item: ReferenceMediaStripItem): string {
  if (item.actionTitle) return item.actionTitle
  if (props.interaction === 'preview') {
    if (item.kind === 'audio') return playingAudioKey.value === item.key ? tr('点击暂停') : tr('点击播放')
    return item.kind === 'video' ? tr('点击播放') : tr('点击放大')
  }
  return item.label
}

function removeAriaLabel(item: ReferenceMediaStripItem): string {
  if (item.removeLabel) return item.removeLabel
  if (props.interaction === 'preview') {
    return tr('移除 {p0}', { p0: item.label || '参考素材' })
  }
  return tr('移除参考素材 {p0}', { p0: item.label })
}
</script>

<template>
  <div
    v-if="items.length || (allowAdd && variant === 'card')"
    ref="strip"
    class="reference-media-strip"
    :role="variant === 'chip' ? 'region' : 'group'"
    :tabindex="variant === 'chip' ? 0 : undefined"
    :class="[
      `is-${variant}`,
      {
        'clip-reference-strip': variant === 'chip',
        'asset-reference-input__grid': variant === 'card',
        'reference-list': variant === 'compact',
        'is-disabled': disabled,
      },
    ]"
    :aria-label="ariaLabel ?? tr('已上传参考素材')"
    @focusin="revealFocusedControl"
  >
    <figure
      v-for="(item, index) in items"
      :key="item.key"
      class="reference-media-strip__item"
      :class="{
        'clip-reference': variant === 'chip',
        'reference-item': variant === 'compact',
        'is-reference-highlighted': Boolean(item.highlighted),
      }"
      :data-reference-media-index="item.mediaIndex"
    >
      <span
        v-if="item.unavailable"
        class="reference-media-strip__invalid"
        :class="{ 'is-pending-card': variant === 'card' && item.unavailableLabel }"
        role="alert"
        :title="item.unavailableTitle || tr('资源视频已删除或不可用，请移除后重新选择')"
      >
        <template v-if="variant === 'card' && item.unavailableLabel">
          <strong>{{ item.label }}</strong>
          <small>{{ item.unavailableLabel }}</small>
        </template>
        <template v-else>{{ item.unavailableLabel || tr('已失效') }}</template>
      </span>
      <button
        v-else
        type="button"
        class="reference-media-strip__action"
        :class="{
          'clip-reference-insert': variant === 'chip',
          'asset-reference-insert': variant === 'card',
          'reference-image-preview': variant === 'compact' && item.kind === 'image',
          'reference-video-preview': variant === 'compact' && (item.kind === 'video' || item.kind === 'audio'),
          'reference-audio-preview': variant === 'compact' && item.kind === 'audio',
          'is-audio-playing': item.kind === 'audio' && playingAudioKey === item.key,
        }"
        :aria-label="primaryAriaLabel(item)"
        :title="primaryTitle(item)"
        @mousedown="interaction === 'insert' ? $event.preventDefault() : undefined"
        @click="handlePrimaryAction(index, item)"
      >
        <template v-if="item.kind === 'image'">
          <ImageIcon v-if="variant === 'compact'" :size="16" class="reference-media-strip__placeholder-icon" aria-hidden="true" />
          <img
            :src="item.thumbnailUrl || item.url"
            :alt="item.label || tr('参考图片')"
            @error="fallbackImage($event, item.fallbackUrl)"
          />
        </template>
        <template v-else-if="item.kind === 'audio'">
          <span class="reference-audio-thumb" aria-hidden="true">
            <span v-if="variant === 'compact'" class="reference-video-badge">
              <Pause v-if="playingAudioKey === item.key" :size="10" fill="currentColor" />
              <Volume2 v-else :size="11" />
            </span>
            <Volume2 v-else :size="variant === 'card' ? 22 : 14" />
          </span>
        </template>
        <template v-else>
          <video
            class="reference-video"
            :src="item.url"
            :aria-label="variant === 'compact' ? (item.label || tr('参考视频第一帧')) : undefined"
            :aria-hidden="variant !== 'compact' ? 'true' : undefined"
            preload="metadata"
            muted
            playsinline
            @loadedmetadata="showFirstFrame"
          />
          <span v-if="variant === 'compact'" class="reference-video-badge" aria-hidden="true">
            <Play :size="10" fill="currentColor" />
          </span>
        </template>
        <span v-if="variant !== 'compact'" class="reference-media-strip__caption">
          <Film v-if="variant === 'chip' && item.kind === 'video'" :size="12" aria-hidden="true" />
          <AtSign v-else-if="variant === 'chip'" :size="12" aria-hidden="true" />
          {{ item.label }}
        </span>
      </button>

      <span v-if="variant === 'compact'" class="reference-name">
        <strong>{{ item.label || (item.kind === 'image' ? tr('参考图片') : item.kind === 'audio' ? tr('参考音频') : tr('参考视频')) }}</strong>
      </span>

      <AppButton
        v-if="variant === 'card' && item.removable !== false"
        type="button"
        variant="secondary"
        size="xs"
        icon-only
        class="reference-media-strip__card-remove"
        :aria-label="removeAriaLabel(item)"
        @click="emit('remove', index, item)"
      >
        <X :size="13" />
      </AppButton>
      <button
        v-else-if="item.removable !== false"
        type="button"
        class="reference-media-strip__remove"
        :class="{
          'clip-reference-remove': variant === 'chip',
          'reference-remove': variant === 'compact',
        }"
        :aria-label="removeAriaLabel(item)"
        :title="tr('移除')"
        @click="emit('remove', index, item)"
      >
        <X :size="variant === 'compact' ? 10 : 12" />
      </button>
    </figure>

    <label v-if="allowAdd && variant === 'card' && addInputAccept" class="reference-media-strip__card-add asset-reference-input__add">
      <input type="file" multiple :accept="addInputAccept" :disabled="disabled || uploading" @change="handleFileInput" />
      <LoaderCircle v-if="uploading" :size="20" class="is-spinning" />
      <ImagePlus v-else :size="20" />
      <span>{{ addLabel ?? tr('添加参考图') }}</span>
    </label>
    <button
      v-else-if="allowAdd"
      type="button"
      class="reference-media-strip__more clip-reference-more"
      :disabled="uploading || disabled"
      :aria-label="addLabel ?? tr('添加更多参考素材')"
      @click="emit('upload')"
    >
      <LoaderCircle v-if="uploading" :size="17" class="is-spinning" />
      <Plus v-else :size="18" />
    </button>

    <ImageLightbox
      v-if="interaction === 'preview'"
      :open="Boolean(previewImage)"
      :images="previewGallery"
      :src="previewImage?.url || ''"
      :alt="previewImage?.label || tr('参考图片')"
      @close="previewImage = null"
    />
    <VideoPreviewDialog
      v-if="interaction === 'preview'"
      :open="Boolean(previewVideo)"
      :src="previewVideo?.url || ''"
      :title="previewVideo?.label || tr('参考视频')"
      @close="previewVideo = null"
    />
    <audio
      v-if="interaction === 'preview'"
      ref="audioPreviewPlayer"
      preload="none"
      hidden
      @ended="playingAudioKey = null"
      @error="playingAudioKey = null"
    />
  </div>
</template>

<style scoped>
.reference-media-strip {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  min-width: 0;
}

.reference-media-strip__item {
  position: relative;
  margin: 0;
}

/* Chip variant (HomePage / Clip composer) */
.reference-media-strip.is-chip {
  --chip-size: 34px;
  --remove-size: 24px;
  flex-wrap: nowrap;
  overflow-x: auto;
  gap: 6px;
  scroll-padding-inline: 4px;
}

.reference-media-strip.is-chip .reference-media-strip__item {
  display: flex;
  flex: none;
  align-items: center;
  border-radius: 8px;
  background: var(--app-surface-muted);
  box-shadow: inset 0 0 0 1px var(--app-border);
}

.reference-media-strip.is-chip .reference-media-strip__action {
  display: flex;
  align-items: center;
  gap: 6px;
  max-inline-size: 180px;
  min-block-size: var(--chip-size);
  padding: 4px;
  border: 0;
  border-radius: 8px;
  background: transparent;
  color: var(--app-text-secondary);
  font: inherit;
  cursor: pointer;
  transition: border-color .15s ease, background-color .15s ease, color .15s ease;
}

.reference-media-strip.is-chip .reference-media-strip__action:hover {
  background: var(--app-surface-hover);
  color: var(--app-text);
}

.reference-media-strip.is-chip .reference-media-strip__action > img,
.reference-media-strip.is-chip .reference-media-strip__action > video,
.reference-media-strip.is-chip .reference-media-strip__action > .reference-audio-thumb {
  flex: none;
  inline-size: calc(var(--chip-size) - 8px);
  block-size: calc(var(--chip-size) - 8px);
  border-radius: 5px;
  object-fit: cover;
  background: var(--app-surface);
}

.reference-media-strip.is-chip .reference-media-strip__action > .reference-audio-thumb {
  display: grid;
  place-items: center;
  color: var(--app-accent);
  background: var(--app-accent-soft);
}

.reference-media-strip.is-chip .reference-media-strip__caption {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 11.5px;
  font-weight: 600;
}

.reference-media-strip.is-chip .reference-media-strip__remove {
  display: grid;
  place-items: center;
  min-inline-size: var(--remove-size);
  min-block-size: var(--remove-size);
  padding: 0;
  border: 0;
  border-radius: 6px;
  color: var(--app-text-secondary);
  background: transparent;
  cursor: pointer;
  transition: background-color .15s ease, color .15s ease;
}

.reference-media-strip.is-chip .reference-media-strip__remove:hover {
  color: var(--creation-danger, #d94f5f);
  background: var(--app-surface-hover);
}

.reference-media-strip__more {
  display: grid;
  place-items: center;
  width: 38px;
  height: 38px;
  border: 1px dashed var(--app-border);
  border-radius: 8px;
  background: var(--app-surface-muted);
  color: var(--app-text-secondary);
  cursor: pointer;
  transition: border-color .15s ease, background-color .15s ease, color .15s ease;
}

.reference-media-strip__more:hover:not(:disabled) {
  border-color: var(--app-accent);
  color: var(--app-accent);
  background: var(--app-accent-soft);
}

.reference-media-strip__more:disabled {
  opacity: .55;
  cursor: not-allowed;
}

/* Card variant (AssetCreateDialog) */
.reference-media-strip.is-card {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 8px;
}

.reference-media-strip.is-card .reference-media-strip__item,
.reference-media-strip__card-add {
  position: relative;
  min-width: 0;
  height: 86px;
  overflow: hidden;
  margin: 0;
  border-radius: 10px;
  background: var(--app-surface);
}

.reference-media-strip.is-card .reference-media-strip__action {
  display: block;
  width: 100%;
  height: 100%;
  padding: 0;
  border: 0;
  background: transparent;
  cursor: pointer;
}

.reference-media-strip.is-card .reference-media-strip__action img,
.reference-media-strip.is-card .reference-media-strip__action video,
.reference-media-strip.is-card .reference-media-strip__action .reference-audio-thumb {
  display: block;
  width: 100%;
  height: 100%;
  object-fit: cover;
  background: var(--app-surface-muted);
}

.reference-media-strip.is-card .reference-media-strip__action .reference-audio-thumb {
  display: grid;
  place-items: center;
  color: var(--app-accent);
  background: var(--app-accent-soft);
}

.reference-media-strip.is-card .reference-media-strip__caption {
  position: absolute;
  left: 5px;
  bottom: 5px;
  padding: 3px 5px;
  border-radius: 4px;
  background: rgb(35 38 52 / 75%);
  color: #fff;
  font-size: 10px;
}

.reference-media-strip__card-remove {
  position: absolute;
  top: 5px;
  right: 5px;
  color: #fff;
  background: rgb(35 38 52 / 72%);
}

.reference-media-strip__card-add {
  display: grid;
  place-items: center;
  align-content: center;
  gap: 4px;
  color: var(--app-accent);
  box-shadow: inset 0 0 0 1.5px var(--app-border-strong);
  cursor: pointer;
  transition: box-shadow .15s ease, background-color .15s ease;
}

.reference-media-strip__card-add:hover,
.reference-media-strip__card-add:focus-within {
  background: var(--app-accent-soft);
  box-shadow: inset 0 0 0 1.5px var(--app-accent);
}

.reference-media-strip__card-add input {
  position: absolute;
  inset: 0;
  opacity: 0;
  cursor: pointer;
}

.reference-media-strip__card-add span {
  font-size: 9px;
  font-weight: 650;
}

/* Compact variant (SceneReferenceMediaBar / Storyboard) */
.reference-media-strip.is-compact {
  max-width: 100%;
  gap: 6px;
}

.reference-media-strip.is-compact .reference-media-strip__item {
  display: grid;
  width: 58px;
  height: 34px;
  flex: 0 0 58px;
  overflow: hidden;
  place-items: center;
  border-radius: 8px;
  color: var(--app-text-muted);
  background: var(--app-fill-subtle, var(--app-surface-muted));
  box-shadow: inset 0 0 0 1px var(--app-border);
}

.reference-media-strip.is-compact .reference-media-strip__item.is-reference-highlighted {
  box-shadow: inset 0 0 0 2px #ff7a8c, 0 0 0 3px rgb(255 122 140 / 24%);
  animation: reference-pulse .7s ease 2;
}

.reference-media-strip.is-compact .reference-media-strip__action {
  position: relative;
  display: grid;
  width: 100%;
  height: 100%;
  padding: 0;
  overflow: hidden;
  place-items: center;
  border: 0;
  border-radius: inherit;
  color: inherit;
  background: transparent;
  cursor: zoom-in;
}

.reference-media-strip.is-compact .reference-video-preview {
  cursor: pointer;
}

.reference-media-strip.is-compact .reference-media-strip__action img,
.reference-media-strip.is-compact .reference-video {
  position: absolute;
  inset: 0;
  display: block;
  width: 100%;
  height: 100%;
  border-radius: inherit;
  background: var(--app-fill-subtle, var(--app-surface-muted));
  object-fit: cover;
  transition: transform .16s ease;
}

.reference-media-strip.is-compact .reference-media-strip__action:hover img,
.reference-media-strip.is-compact .reference-video-preview:hover .reference-video {
  transform: scale(1.05);
}

.reference-media-strip.is-compact .reference-video-badge {
  position: relative;
  z-index: 1;
  display: grid;
  width: 18px;
  height: 18px;
  place-items: center;
  border-radius: 50%;
  color: #fff;
  background: rgb(18 20 28 / 68%);
  box-shadow: 0 2px 6px rgb(0 0 0 / 28%);
  pointer-events: none;
  transition: transform .15s ease, background .15s ease;
}

.reference-media-strip.is-compact .reference-video-preview:hover .reference-video-badge {
  background: rgb(18 20 28 / 84%);
  transform: scale(1.08);
}

.reference-media-strip.is-compact .reference-audio-thumb {
  position: absolute;
  inset: 0;
  display: grid;
  place-items: center;
  background: color-mix(in srgb, var(--app-accent) 12%, var(--app-fill-subtle, var(--app-surface-muted)));
}

.reference-media-strip.is-compact .reference-audio-preview.is-audio-playing .reference-video-badge {
  background: var(--app-accent);
  color: var(--app-surface);
}

.reference-media-strip.is-compact .reference-name {
  position: absolute;
  right: 0;
  bottom: 0;
  left: 0;
  overflow: hidden;
  padding: 9px 4px 3px;
  opacity: 0;
  color: #fff;
  background: linear-gradient(transparent, rgb(20 23 31 / 78%));
  pointer-events: none;
  transform: translateY(3px);
  transition: opacity .15s ease, transform .15s ease;
}

.reference-media-strip.is-compact .reference-name strong {
  display: block;
  overflow: hidden;
  color: inherit;
  font-size: 8px;
  font-weight: 600;
  line-height: 1.2;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.reference-media-strip.is-compact .reference-media-strip__remove {
  position: absolute;
  top: 3px;
  right: 3px;
  display: grid;
  width: 14px;
  height: 14px;
  place-items: center;
  padding: 0;
  border: 0;
  border-radius: 50%;
  opacity: 0;
  color: #fff;
  background: rgb(32 35 44 / 72%);
  cursor: pointer;
  transform: scale(.82);
  transition: opacity .15s ease, transform .15s ease, background .15s ease;
}

.reference-media-strip.is-compact .reference-media-strip__item:hover .reference-name,
.reference-media-strip.is-compact .reference-media-strip__item:focus-within .reference-name {
  opacity: 1;
  transform: translateY(0);
}

.reference-media-strip.is-compact .reference-media-strip__item:hover .reference-media-strip__remove,
.reference-media-strip.is-compact .reference-media-strip__item:focus-within .reference-media-strip__remove {
  opacity: 1;
  transform: scale(1);
}

.reference-media-strip.is-compact .reference-media-strip__remove:hover {
  background: var(--creation-danger, #d94f5f);
}

.reference-media-strip__invalid {
  font-size: 9px;
  color: var(--creation-danger, #d94f5f);
}

.reference-media-strip__invalid.is-pending-card {
  display: grid;
  width: 100%;
  height: 100%;
  place-items: center;
  align-content: center;
  gap: 4px;
  padding: 6px;
  border: 1px dashed var(--app-border-strong);
  border-radius: inherit;
  color: var(--app-text-secondary);
  background: var(--app-surface);
  text-align: center;
}

.reference-media-strip__invalid.is-pending-card strong {
  max-width: 100%;
  overflow: hidden;
  font-size: 10px;
  font-weight: 600;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.reference-media-strip__invalid.is-pending-card small {
  font-size: 9px;
  color: var(--app-text-muted);
}

.reference-media-strip button:focus-visible,
.reference-media-strip label:focus-within {
  outline: 2px solid var(--app-accent);
  outline-offset: 2px;
}

.reference-media-strip.is-chip:focus-visible,
.reference-media-strip.is-chip button:focus-visible {
  outline: 2px solid var(--app-accent);
  outline-offset: -2px;
}

.reference-media-strip.is-compact .reference-media-strip__action:focus-visible {
  outline: 2px solid #fff;
  outline-offset: -3px;
}

.reference-media-strip.is-compact .reference-media-strip__remove:focus-visible {
  opacity: 1;
  outline: 2px solid #fff;
  outline-offset: 1px;
  transform: scale(1);
}

.is-spinning {
  animation: reference-strip-spin 1s linear infinite;
}

@media (pointer: coarse) {
  .reference-media-strip.is-chip {
    --chip-size: 44px;
    --remove-size: 44px;
  }
}

@keyframes reference-strip-spin {
  to { transform: rotate(360deg); }
}

@keyframes reference-pulse {
  50% { transform: scale(1.06); }
}
</style>
