<script setup lang="ts">
import { tr } from '@/i18n'

import { computed, inject, ref, watch } from 'vue'
import { Film, ImageIcon, LoaderCircle, Plus, Volume2 } from 'lucide-vue-next'
import { mediaUrl } from '@/api'
import { catalogApi } from '@/features/resource-library/catalog'
import type { Scene, VideoGenerationModel, VideoReferenceMedia } from '@/types'
import ResourceLibraryPicker from '@/features/resource-library/ResourceLibraryPicker.vue'
import SaveVideoToLibrary from '@/features/resource-library/SaveVideoToLibrary.vue'
import ReferenceMediaStrip, { type ReferenceMediaStripItem } from './ReferenceMediaStrip.vue'
import { storyboardGalleryKey } from '@/shared/imageGallery'
import { withBlockingReference } from '@/shared/sceneBlockingReference'
import { useSceneBlockingMap } from '@/shared/useSceneBlockingMap'
import { referenceAudioUsage } from '@/shared/referenceAudioUsage'
import { normalizeSequentialReferenceMedia } from '@/shared/referenceMediaNaming'

const props = withDefaults(defineProps<{
  sceneId?: number
  scene?: Scene
  model: VideoGenerationModel | null
  media: VideoReferenceMedia[]
  sequentialLabels?: boolean
  assetImageCount?: number
  assetsUseDescriptions?: boolean
  audioDurations?: Array<number | null>
  audioOffset?: number
  highlightedMediaIndex?: number
  disabled?: boolean
  uploading?: boolean
}>(), {
  assetImageCount: 0,
  audioOffset: 0,
  sequentialLabels: false,
})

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

function referenceUrl(item: VideoReferenceMedia) {
  return mediaUrl((item.library_resource_id && libraryStates.value[item.library_resource_id]?.url) || item.url)
}
function unavailableReference(item: VideoReferenceMedia) {
  return Boolean(item.library_resource_id && libraryStates.value[item.library_resource_id]?.failed)
}

const input = ref<HTMLInputElement | null>(null)
const blocking = useSceneBlockingMap(() => props.scene)
const displayMedia = computed(() => props.sequentialLabels ? normalizeSequentialReferenceMedia(props.media, { audioOffset: props.audioOffset }) : props.media)

interface GalleryEntry { item: VideoReferenceMedia; mediaIndex?: number; kind: 'media' | 'blocking' }
const gallery = computed(() => {
  const entries: GalleryEntry[] = displayMedia.value.map((item, mediaIndex) => ({ kind: 'media', item, mediaIndex }))
  const plan = blocking.image.value
  if (plan && !entries.some(entry => entry.item.type === 'image' && referenceUrl(entry.item) === plan)) {
    entries.push({ kind: 'blocking', item: { type: 'image', url: plan, name: tr('空间定位图') } })
  }
  return entries
})

const stripItems = computed<ReferenceMediaStripItem[]>(() =>
  gallery.value.map(({ item, mediaIndex, kind }) => {
    const label = item.name || (item.type === 'image' ? tr('参考图片') : item.type === 'audio' ? tr('参考音频') : tr('参考视频'))
    return {
      key: `${kind}:${item.type}:${item.url}:${mediaIndex ?? 'blocking'}`,
      kind: item.type,
      label,
      url: referenceUrl(item),
      removable: mediaIndex !== undefined,
      unavailable: unavailableReference(item),
      highlighted: mediaIndex !== undefined && props.highlightedMediaIndex === mediaIndex,
      mediaIndex,
      removeLabel: tr('移除 {p0}', { p0: item.name || '参考素材' }),
    }
  }),
)

const chapterSheets = inject(storyboardGalleryKey, computed(() => []))
const uploadedImages = computed(() => (props.scene && !props.disabled ? withBlockingReference(props.scene, props.media) : props.media).filter(item => item.type === 'image').length)
const uploadedVideos = computed(() => props.media.filter(item => item.type === 'video').length)
const totalVideoDuration = computed(() => props.media
  .filter(item => item.type === 'video')
  .reduce((total, item) => total + (item.duration || 0), 0))
const maxVideoLimit = computed(() => props.model?.capabilities.max_reference_videos)
const maxImageLimit = computed(() => props.model?.capabilities.max_reference_images)
const maxAudioLimit = computed(() => props.model?.capabilities.max_reference_audios)
const maxTotalLimit = computed(() => props.model?.capabilities.max_total_references)
const videoOverLimit = computed(() => (maxVideoLimit.value != null && uploadedVideos.value > maxVideoLimit.value)
  || (uploadedVideos.value > 0 && totalVideoDuration.value > (props.model?.capabilities.reference_video_total_duration_max || 0) + 0.001))
const accept = computed(() => {
  const capabilities = props.model?.capabilities
  if (!capabilities) return 'image/*,video/mp4,video/quicktime,audio/mpeg,audio/wav,.mp3,.wav'
  return [
    ...capabilities.reference_image_formats.map(format => `.${format}`),
    ...((capabilities.max_reference_videos == null || capabilities.max_reference_videos > 0) ? capabilities.reference_video_formats.map(format => `.${format}`) : []),
    ...((capabilities.max_reference_audios == null || capabilities.max_reference_audios > 0) ? ['.mp3', '.wav'] : []),
  ].join(',')
})
const unavailable = computed(() => props.disabled || props.uploading || !props.model)
const combinedAudioDurations = computed(() => [
  ...(props.audioDurations || []),
  ...props.media.filter(item => item.type === 'audio').map(item => item.duration ?? null),
])
const audioUsage = computed(() => referenceAudioUsage(combinedAudioDurations.value, props.model?.capabilities))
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
</script>

<template>
  <section class="reference-media-bar" :class="{ 'is-disabled': disabled }">
    <input ref="input" type="file" multiple :accept="accept" @change="handleFiles" />
    <button
      type="button"
      class="reference-add"
      :disabled="unavailable"
      :title="disabled ? tr('首尾帧模式不能同时使用参考素材') : tr('上传参考图片、视频或音频')"
      :aria-label="tr('上传参考图片、视频或音频')"
      @click="chooseFiles"
    >
      <LoaderCircle v-if="uploading" :size="16" />
      <Plus v-else :size="16" />
    </button>
    <AppButton size="sm" :disabled="unavailable || ((maxVideoLimit != null && maxVideoLimit <= 0) && (maxImageLimit != null && maxImageLimit <= 0))" @click="libraryOpen = true">{{ tr('资源库') }}</AppButton>
    <ResourceLibraryPicker v-if="libraryOpen" :open="libraryOpen" allow-images :max-image-selection="maxImageLimit == null ? 99 : Math.max(0, maxImageLimit - assetImageCount - uploadedImages)" :max-video-selection="maxVideoLimit == null ? 99 : Math.max(0, maxVideoLimit - uploadedVideos)" :model-config-id="model?.config_id" :max-selection="maxVideoLimit == null ? 99 : Math.max(0, maxVideoLimit - uploadedVideos)" @close="libraryOpen = false" @choose="(_items, references) => { emit('chooseLibrary', references); libraryOpen = false }" />
    <ReferenceMediaStrip
      variant="compact"
      interaction="preview"
      :items="stripItems"
      :disabled="disabled"
      :preview-gallery-override="chapterSheets"
      @remove="(_index, item) => item.mediaIndex !== undefined && emit('remove', item.mediaIndex)"
    />
    <div class="reference-summary" role="status" aria-atomic="true">
      <ImageIcon :size="13" />
      <span>{{ tr('图片') }} {{ assetImageCount + uploadedImages }}/{{ !model ? 0 : (maxImageLimit == null ? '∞' : maxImageLimit) }}</span>
      <i>·</i>
      <Film :size="13" />
      <span :class="{ 'is-over-limit': videoOverLimit && !disabled }">{{ tr('视频') }} {{ uploadedVideos }}/{{ !model ? 0 : (maxVideoLimit == null ? '∞' : maxVideoLimit) }}</span>
      <small v-if="uploadedVideos" :class="{ 'is-over-limit': videoOverLimit && !disabled }">{{ totalVideoDuration.toFixed(1) }}/{{ model?.capabilities.reference_video_total_duration_max || 0 }}s</small>
      <i>·</i>
      <Volume2 :size="13" aria-hidden="true" />
      <span :class="{ 'is-over-limit': audioUsage.error }" :title="audioLimitHint">{{ tr('音频') }} {{ audioUsage.count }}/{{ !model ? 0 : (maxAudioLimit == null ? '∞' : maxAudioLimit) }}</span>
      <small v-if="audioUsage.count && audioUsage.durationComplete">{{ audioUsage.totalDuration.toFixed(1) }}/{{ model?.capabilities.reference_audio_total_duration_max || 0 }}s</small>
      <template v-if="model && maxTotalLimit != null">
        <i>·</i>
        <span :class="{ 'is-over-limit': (assetImageCount + uploadedImages + uploadedVideos + audioUsage.count) > maxTotalLimit && !disabled }">{{ tr('合计') }} {{ assetImageCount + uploadedImages + uploadedVideos + audioUsage.count }}/{{ maxTotalLimit }}</span>
      </template>
      <small v-if="assetsUseDescriptions">{{ tr('超出上限的资产改用文字描述') }}</small>
      <small v-else-if="assetImageCount">{{ tr('资产图已计入') }}</small>
      <small v-else-if="!model">{{ tr('请先启用视频模型') }}</small>
      <small v-else>{{ tr('支持图片、MP4/MOV 与 MP3/WAV') }}</small>
    </div>
    <p v-if="blocking.error.value" class="reference-audio-error" role="alert">{{ blocking.error.value }}</p>
    <p v-if="audioUsage.error && !disabled" class="reference-audio-error" role="alert">{{ audioUsage.error }}</p>
    <div v-if="sceneId" class="reference-save-actions"><span v-for="item in displayMedia.filter(value => value.type === 'video' && !value.library_resource_id)" :key="item.url"><small>{{ item.name || tr('参考视频') }}</small><SaveVideoToLibrary :source="{ source: 'scene', source_id: sceneId, media_url: item.url, name: item.name || tr('参考视频') }" /></span></div>
  </section>
</template>

<style scoped>
.reference-save-actions { display: flex; gap: 8px; flex-wrap: wrap; flex-basis: 100%; }
.reference-save-actions > span { display: flex; align-items: center; gap: 6px; }
.reference-media-bar { display: flex; flex-wrap: wrap; min-width: 0; align-items: center; gap: 8px; padding: 0 16px 8px; color: var(--app-text-muted); font-size: 9px; }
.reference-media-bar > input { position: absolute; width: 1px; height: 1px; opacity: 0; pointer-events: none; }
.reference-add { display: grid; width: 34px; height: 34px; flex: 0 0 34px; place-items: center; border: 0; border-radius: 9px; color: var(--app-accent); background: var(--app-accent-soft); box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--app-accent) 18%, var(--app-border)); cursor: pointer; transition: transform .16s ease, background .16s ease; }
.reference-add:hover:not(:disabled) { background: color-mix(in srgb, var(--app-accent) 16%, var(--app-surface)); transform: translateY(-1px); }
.reference-add:disabled { color: var(--app-text-muted); background: var(--app-surface-muted); cursor: not-allowed; }
.reference-add svg.is-spinning, .reference-add svg { animation: none; }
.reference-add svg:first-child:last-child:is(.lucide-loader-circle) { animation: spin 1s linear infinite; }
.reference-summary { display: flex; flex-wrap: wrap; min-width: 0; align-items: center; gap: 4px; color: var(--app-text-muted); }
.reference-summary i { color: var(--app-border); font-style: normal; }
.reference-summary small { margin-left: 4px; color: var(--app-text-muted); }
.reference-audio-error { flex-basis: 100%; margin: 0; color: var(--creation-danger); }
.is-over-limit { color: var(--creation-danger); }
@keyframes spin { to { transform: rotate(360deg); } }
</style>
