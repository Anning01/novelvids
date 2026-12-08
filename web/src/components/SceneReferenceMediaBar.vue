<script setup lang="ts">
import { tr } from '@/i18n'

import { computed, inject, ref, watch } from 'vue'
import { Film, ImageIcon, LoaderCircle, Play, Plus, Volume2, X } from 'lucide-vue-next'
import { mediaUrl } from '@/api'
import { catalogApi } from '@/features/resource-library/catalog'
import type { Scene, VideoGenerationModel, VideoReferenceMedia } from '@/types'
import ResourceLibraryPicker from '@/features/resource-library/ResourceLibraryPicker.vue'
import SaveVideoToLibrary from '@/features/resource-library/SaveVideoToLibrary.vue'
import ImageLightbox from './ImageLightbox.vue'
import VideoPreviewDialog from './VideoPreviewDialog.vue'
import { storyboardGalleryKey } from '@/shared/imageGallery'
import { fallbackImage } from '@/shared/mediaFallback'
import { withBlockingReference } from '@/shared/sceneBlockingReference'
import { useSceneBlockingMap } from '@/shared/useSceneBlockingMap'
import { referenceAudioUsage } from '@/shared/referenceAudioUsage'

const props = withDefaults(defineProps<{
  sceneId?: number
  scene?: Scene
  model: VideoGenerationModel | null
  media: VideoReferenceMedia[]
  assetImageCount?: number
  assetsUseDescriptions?: boolean
  audioDurations?: Array<number | null>
  highlightedMediaIndex?: number
  disabled?: boolean
  uploading?: boolean
}>(), { assetImageCount: 0 })

const emit = defineEmits<{
  upload: [files: File[]]
  chooseLibrary: [references: VideoReferenceMedia[]]
  remove: [index: number]
}>()

const libraryOpen = ref(false)
const libraryStates = ref<Record<number, { url: string; failed: boolean }>>({})
let librarySequence = 0
watch(() => props.media.map(item => item.library_resource_id).filter(Boolean).join(','), async () => {
  const request = ++librarySequence
  const ids = [...new Set(props.media.flatMap(item => item.library_resource_id ? [item.library_resource_id] : []))]
  const states = await Promise.all(ids.map(async id => {
    try { const response = await catalogApi.get(`media:${id}`); return [id, { url: response.data.url, failed: false }] as const }
    catch { return [id, { url: '', failed: true }] as const }
  }))
  if (request === librarySequence) libraryStates.value = Object.fromEntries(states)
}, { immediate: true })
function referenceUrl(item: VideoReferenceMedia) { return mediaUrl((item.library_resource_id && libraryStates.value[item.library_resource_id]?.url) || item.url) }
function unavailableReference(item: VideoReferenceMedia) { return Boolean(item.library_resource_id && libraryStates.value[item.library_resource_id]?.failed) }
const input = ref<HTMLInputElement | null>(null)
const previewImage = ref<VideoReferenceMedia | null>(null)
const previewVideo = ref<VideoReferenceMedia | null>(null)
const blocking = useSceneBlockingMap(() => props.scene)
interface GalleryEntry { item: VideoReferenceMedia; mediaIndex?: number; kind: 'media' | 'blocking' }
const gallery = computed(() => {
  const entries: GalleryEntry[] = props.media.map((item, mediaIndex) => ({kind: 'media', item, mediaIndex}))
  const plan = blocking.image.value
  if (plan && !entries.some(entry => entry.item.type === 'image' && referenceUrl(entry.item) === plan)) {
    entries.push({kind: 'blocking', item: {type: 'image', url: plan, name: tr('空间定位图')}})
  }
  return entries
})
const chapterSheets = inject(storyboardGalleryKey, computed(() => []))
const previewGallery = computed(() => chapterSheets.value.some(item => item.src === previewImage.value?.url)
  ? chapterSheets.value
  : gallery.value.filter(entry => entry.item.type === 'image' && !unavailableReference(entry.item))
    .map(entry => ({src: referenceUrl(entry.item), alt: entry.item.name || tr('参考图片')})))
const uploadedImages = computed(() => (props.scene && !props.disabled ? withBlockingReference(props.scene, props.media) : props.media).filter(item => item.type === 'image').length)
const uploadedVideos = computed(() => props.media.filter(item => item.type === 'video').length)
const totalVideoDuration = computed(() => props.media
  .filter(item => item.type === 'video')
  .reduce((total, item) => total + (item.duration || 0), 0))
const videoOverLimit = computed(() => uploadedVideos.value > (props.model?.capabilities.max_reference_videos || 0)
  || (uploadedVideos.value > 0 && totalVideoDuration.value > (props.model?.capabilities.reference_video_total_duration_max || 0) + 0.001))
const accept = computed(() => {
  const capabilities = props.model?.capabilities
  if (!capabilities) return 'image/*,video/mp4,video/quicktime'
  return [
    ...capabilities.reference_image_formats.map(format => `.${format}`),
    ...capabilities.reference_video_formats.map(format => `.${format}`),
  ].join(',')
})
const unavailable = computed(() => props.disabled || props.uploading || !props.model)
const audioUsage = computed(() => referenceAudioUsage(props.audioDurations || [], props.model?.capabilities))
const audioLimitHint = computed(() => tr('角色和旁白音色已计入，相同音色只计一次；每条 {p0}–{p1} 秒，总计最多 {p2} 秒', {
  p0: props.model?.capabilities.reference_audio_duration_min ?? 2,
  p1: props.model?.capabilities.reference_audio_duration_max || 0,
  p2: props.model?.capabilities.reference_audio_total_duration_max || 0,
}))

function chooseFiles() {
  if (!unavailable.value) input.value?.click()
}

function handleFiles(event: Event) {
  const target = event.target as HTMLInputElement
  const files = Array.from(target.files || [])
  target.value = ''
  if (files.length) emit('upload', files)
}

function showFirstFrame(event: Event) {
  const video = event.currentTarget as HTMLVideoElement
  if (!Number.isFinite(video.duration) || video.duration <= 0) return
  video.currentTime = Math.min(0.01, video.duration)
}

function openImagePreview(item: VideoReferenceMedia) {
  if (item.type === 'image') previewImage.value = { ...item, url: referenceUrl(item) }
}

function closeImagePreview() {
  previewImage.value = null
}

function openVideoPreview(item: VideoReferenceMedia) {
  if (item.type === 'video') previewVideo.value = { ...item, url: referenceUrl(item) }
}

function closeVideoPreview() {
  previewVideo.value = null
}
</script>

<template>
  <section class="reference-media-bar" :class="{ 'is-disabled': disabled }">
    <input ref="input" type="file" multiple :accept="accept" @change="handleFiles" />
    <button
      type="button"
      class="reference-add"
      :disabled="unavailable"
      :title="disabled ? tr('首尾帧模式不能同时使用参考素材') : tr('上传参考图片或视频')"
      :aria-label="tr('上传参考图片或视频')"
      @click="chooseFiles"
    >
      <LoaderCircle v-if="uploading" :size="16" />
      <Plus v-else :size="16" />
    </button>
    <AppButton size="sm" :disabled="unavailable || (!model?.capabilities.max_reference_videos && !model?.capabilities.max_reference_images)" @click="libraryOpen = true">{{ tr('资源库') }}</AppButton>
    <ResourceLibraryPicker v-if="libraryOpen" :open="libraryOpen" allow-images :max-image-selection="Math.max(0, (model?.capabilities.max_reference_images || 0) - assetImageCount - uploadedImages)" :max-video-selection="Math.max(0, (model?.capabilities.max_reference_videos || 0) - uploadedVideos)" :model-config-id="model?.config_id" :max-selection="Math.max(0, (model?.capabilities.max_reference_videos || 0) - uploadedVideos)" @close="libraryOpen = false" @choose="(_items, references) => { emit('chooseLibrary', references); libraryOpen = false }" />
    <div v-if="gallery.length" class="reference-list" :aria-label="tr('已上传参考素材')">
      <article
        v-for="{ item, mediaIndex, kind } in gallery"
        :key="`${kind}:${item.type}:${item.url}`"
        class="reference-item"
        :class="{ 'is-reference-highlighted': mediaIndex !== undefined && highlightedMediaIndex === mediaIndex }"
        :data-reference-media-index="mediaIndex" :data-reference-kind="kind"
      >
        <button
          v-if="item.type === 'image'"
          type="button"
          class="reference-image-preview"
          :aria-label="tr('放大查看 {p0}', { p0: item.name || '参考图片' })"
          :title="tr('点击放大')"
          @click="openImagePreview(item)"
        >
          <ImageIcon :size="16" aria-hidden="true" />
          <img :src="referenceUrl(item)" :alt="item.name || tr('参考图片')" @error="fallbackImage($event)" />
        </button>
        <button
          v-else-if="!unavailableReference(item)"
          type="button"
          class="reference-video-preview"
          :aria-label="tr('播放预览 {p0}', { p0: item.name || '参考视频' })"
          :title="tr('点击播放')"
          @click="openVideoPreview(item)"
        >
          <video
            class="reference-video"
            :src="referenceUrl(item)"
            :aria-label="item.name || tr('参考视频第一帧')"
            preload="metadata"
            muted
            playsinline
            @loadedmetadata="showFirstFrame"
          />
          <span class="reference-video-badge" aria-hidden="true">
            <Play :size="10" fill="currentColor" />
          </span>
        </button>
        <span v-else role="alert" :title="tr('资源视频已删除或不可用，请移除后重新选择')">{{ tr('已失效') }}</span>
        <span class="reference-name">
          <strong>{{ item.name || (item.type === 'image' ? tr('参考图片') : tr('参考视频')) }}</strong>
        </span>
        <button v-if="mediaIndex !== undefined" type="button" class="reference-remove" :aria-label="tr('移除 {p0}', { p0: item.name || '参考素材' })" :title="tr('移除')" @click="emit('remove', mediaIndex!)"><X :size="10" /></button>
      </article>
    </div>
    <div class="reference-summary" role="status" aria-atomic="true">
      <ImageIcon :size="13" />
      <span>{{ tr('图片') }} {{ assetImageCount + uploadedImages }}/{{ model?.capabilities.max_reference_images || 0 }}</span>
      <i>·</i>
      <Film :size="13" />
      <span :class="{ 'is-over-limit': videoOverLimit && !disabled }">{{ tr('视频') }} {{ uploadedVideos }}/{{ model?.capabilities.max_reference_videos || 0 }}</span>
      <small v-if="uploadedVideos" :class="{ 'is-over-limit': videoOverLimit && !disabled }">{{ totalVideoDuration.toFixed(1) }}/{{ model?.capabilities.reference_video_total_duration_max || 0 }}s</small>
      <i>·</i>
      <Volume2 :size="13" aria-hidden="true" />
      <span :class="{ 'is-over-limit': audioUsage.error }" :title="audioLimitHint">{{ tr('音频') }} {{ audioUsage.count }}/{{ model?.capabilities.max_reference_audios || 0 }}</span>
      <small v-if="audioUsage.count && audioUsage.durationComplete">{{ audioUsage.totalDuration.toFixed(1) }}/{{ model?.capabilities.reference_audio_total_duration_max || 0 }}s</small>
      <small v-if="assetsUseDescriptions">{{ tr('超出上限的资产改用文字描述') }}</small>
      <small v-else-if="assetImageCount">{{ tr('资产图已计入') }}</small>
      <small v-else-if="!model">{{ tr('请先启用视频模型') }}</small>
      <small v-else>{{ tr('支持图片与 MP4/MOV') }}</small>
    </div>
    <p v-if="blocking.error.value" class="reference-audio-error" role="alert">{{ blocking.error.value }}</p>
    <p v-if="audioUsage.error && !disabled" class="reference-audio-error" role="alert">{{ audioUsage.error }}</p>
    <div v-if="sceneId" class="reference-save-actions"><span v-for="item in media.filter(value => value.type === 'video' && !value.library_resource_id)" :key="item.url"><small>{{ item.name || tr('参考视频') }}</small><SaveVideoToLibrary :source="{ source: 'scene', source_id: sceneId, media_url: item.url, name: item.name || tr('参考视频') }" /></span></div>
    <ImageLightbox
      :open="Boolean(previewImage)"
      :images="previewGallery"
      :src="previewImage?.url || ''"
      :alt="previewImage?.name || tr('参考图片')"
      @close="closeImagePreview"
    />
    <VideoPreviewDialog
      :open="Boolean(previewVideo)"
      :src="previewVideo?.url || ''"
      :title="previewVideo?.name || tr('参考视频')"
      @close="closeVideoPreview"
    />
  </section>
</template>

<style scoped>
.reference-save-actions { display:flex; gap:8px; flex-wrap:wrap; flex-basis:100%; }.reference-save-actions>span { display:flex; align-items:center; gap:6px; }
.reference-media-bar { display: flex; flex-wrap:wrap; min-width: 0; align-items: center; gap: 8px; padding: 0 16px 8px; color: var(--app-text-muted); font-size: 9px; }
.reference-media-bar > input { position: absolute; width: 1px; height: 1px; opacity: 0; pointer-events: none; }
.reference-add { display: grid; width: 34px; height: 34px; flex: 0 0 34px; place-items: center; border: 0; border-radius: 9px; color: var(--app-accent); background: var(--app-accent-soft); box-shadow: inset 0 0 0 1px color-mix(in srgb,var(--app-accent) 18%,var(--app-border)); cursor: pointer; transition: transform .16s ease, background .16s ease; }
.reference-add:hover:not(:disabled) { background: color-mix(in srgb,var(--app-accent) 16%,var(--app-surface)); transform: translateY(-1px); }
.reference-add:disabled { color: var(--app-text-muted); background: var(--app-surface-muted); cursor: not-allowed; }
.reference-add svg.is-spinning, .reference-add svg { animation: none; }
.reference-add svg:first-child:last-child:is(.lucide-loader-circle) { animation: spin 1s linear infinite; }
.reference-list { display: flex; flex-wrap: wrap; min-width: 0; max-width: 100%; gap: 6px; }
.reference-item { position: relative; display: grid; width: 58px; height: 34px; flex: 0 0 58px; overflow: hidden; place-items: center; border-radius: 8px; color: var(--app-text-muted); background: var(--app-fill-subtle); box-shadow: inset 0 0 0 1px var(--app-border); }
.reference-item.is-reference-highlighted { box-shadow: inset 0 0 0 2px #ff7a8c, 0 0 0 3px rgb(255 122 140 / 24%); animation: reference-pulse .7s ease 2; }
.reference-image-preview, .reference-video-preview { position: relative; display: grid; width: 100%; height: 100%; padding: 0; overflow: hidden; place-items: center; border: 0; border-radius: inherit; color: inherit; background: transparent; cursor: zoom-in; }
.reference-video-preview { cursor: pointer; }
.reference-image-preview img, .reference-video { position: absolute; inset: 0; display: block; width: 100%; height: 100%; border-radius: inherit; background: var(--app-fill-subtle); object-fit: cover; transition: transform .16s ease; }
.reference-image-preview:hover img, .reference-video-preview:hover .reference-video { transform: scale(1.05); }
.reference-image-preview:focus-visible, .reference-video-preview:focus-visible { outline: 2px solid #fff; outline-offset: -3px; }
.reference-video-badge { position: relative; z-index: 1; display: grid; width: 18px; height: 18px; place-items: center; border-radius: 50%; color: #fff; background: rgb(18 20 28 / 68%); box-shadow: 0 2px 6px rgb(0 0 0 / 28%); pointer-events: none; transition: transform .15s ease, background .15s ease; }
.reference-video-preview:hover .reference-video-badge { background: rgb(18 20 28 / 84%); transform: scale(1.08); }
.reference-name { position: absolute; right: 0; bottom: 0; left: 0; overflow: hidden; padding: 9px 4px 3px; opacity: 0; color: #fff; background: linear-gradient(transparent,rgb(20 23 31 / 78%)); pointer-events: none; transform: translateY(3px); transition: opacity .15s ease,transform .15s ease; }
.reference-name strong { display: block; overflow: hidden; color: inherit; font-size: 7px; font-weight: 600; line-height: 1.2; text-overflow: ellipsis; white-space: nowrap; }
.reference-remove { position: absolute; top: 3px; right: 3px; display: grid; width: 14px; height: 14px; place-items: center; padding: 0; border: 0; border-radius: 50%; opacity: 0; color: #fff; background: rgb(32 35 44 / 72%); cursor: pointer; transform: scale(.82); transition: opacity .15s ease,transform .15s ease,background .15s ease; }
.reference-item:hover .reference-name, .reference-item:focus-within .reference-name { opacity: 1; transform: translateY(0); }
.reference-item:hover .reference-remove, .reference-item:focus-within .reference-remove { opacity: 1; transform: scale(1); }
.reference-remove:hover { background: #d94f5f; }
.reference-remove:focus-visible { opacity: 1; outline: 2px solid #fff; outline-offset: 1px; transform: scale(1); }
.reference-summary { display: flex; flex-wrap: wrap; min-width: 0; align-items: center; gap: 4px; color: var(--app-text-muted); }
.reference-summary i { color: var(--app-border); font-style: normal; }
.reference-summary small { margin-left: 4px; color: var(--app-text-muted); }
.reference-audio-error { flex-basis: 100%; margin: 0; color: var(--creation-danger); }
.is-over-limit { color: var(--creation-danger); }
@keyframes spin { to { transform: rotate(360deg); } }
@keyframes reference-pulse { 50% { transform: scale(1.06); } }
</style>
