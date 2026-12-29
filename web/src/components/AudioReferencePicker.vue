<script setup lang="ts">
import { tr } from '@/i18n'
import AppSelect from '@/components/AppSelect.vue'

import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { Check, Clock3, Film, Library, LoaderCircle, Mic2, Scissors, Search, Sparkles, Upload, X } from 'lucide-vue-next'
import { api } from '@/api'
import AudioRangeSlider from '@/components/AudioRangeSlider.vue'
import { trimLocalAudioFile } from '@/shared/audioTrim'
import type { AudioReference, ProjectVoiceVideoSource } from '@/types'

type PickerTab = 'library' | 'extract' | 'upload'

const props = defineProps<{
  open: boolean
  selectedId?: number | null
  startInUpload?: boolean
  novelId?: number
  defaultName?: string
  defaultGender?: string
  initialChapterId?: number | null
  initialSceneId?: number | null
}>()
const emit = defineEmits<{ close: []; choose: [item: AudioReference] }>()

const activeTab = ref<PickerTab>('library')
const items = ref<AudioReference[]>([])
const page = ref(1)
const pages = ref(1)
const search = ref('')
const loading = ref(false)
const error = ref('')

const uploadFile = ref<File | null>(null)
const uploadName = ref('')
const uploadGender = ref('未设置')
const uploading = ref(false)
const uploadPreviewUrl = ref('')
const uploadDuration = ref(0)
const uploadStart = ref(0)
const uploadEnd = ref(0)

const trimTarget = ref<AudioReference | null>(null)
const trimStart = ref(0)
const trimEnd = ref(0)
const trimming = ref(false)

const projectVideos = ref<ProjectVoiceVideoSource[]>([])
const projectVideosLoading = ref(false)
const projectVideosLoaded = ref(false)
const selectedExtractChapterKey = ref('')
const selectedExtractSceneKey = ref('')
const selectedExtractVideoId = ref('')
const extractVideoDuration = ref(0)
const extractStart = ref(0)
const extractEnd = ref(0)
const extractName = ref('')
const extractNameDirty = ref(false)
const extractGender = ref('未设置')
const extracting = ref(false)

let requestId = 0
let videoListRequestId = 0

function normalizeGenderOption(raw?: string) {
  const value = (raw || '').trim()
  if (value === '男' || value.toLowerCase() === 'male') return '男'
  if (value === '女' || value.toLowerCase() === 'female') return '女'
  if (value.startsWith('其他')) return '其他'
  return '未设置'
}

function cleanSceneText(raw?: string) {
  return (raw || '')
    .replace(/@\{([^}]+)\}/g, '$1')
    .replace(/\s+/g, ' ')
    .trim()
}

const uploadClipDuration = computed(() => uploadEnd.value - uploadStart.value)
const uploadClipValid = computed(() => !uploadDuration.value || (
  uploadStart.value >= 0
  && uploadEnd.value <= uploadDuration.value + 0.05
  && uploadClipDuration.value >= 1
  && uploadClipDuration.value <= 30
))

const trimClipDuration = computed(() => trimEnd.value - trimStart.value)
const trimClipValid = computed(() => Boolean(trimTarget.value?.duration)
  && trimStart.value >= 0
  && trimEnd.value <= Number(trimTarget.value?.duration) + 0.05
  && trimClipDuration.value >= 1
  && trimClipDuration.value <= 30)

interface ExtractSceneGroup {
  key: string
  sceneId: number
  chapterId: number
  chapterNumber: number
  sceneSequence: number
  sceneDescription: string
  label: string
  videos: ProjectVoiceVideoSource[]
}

interface ExtractChapterGroup {
  key: string
  chapterId: number
  chapterNumber: number
  chapterName: string
  label: string
  scenes: ExtractSceneGroup[]
}

const extractChapterGroups = computed<ExtractChapterGroup[]>(() => {
  const chapterMap = new Map<string, {
    key: string
    chapterId: number
    chapterNumber: number
    chapterName: string
    sceneMap: Map<string, {
      key: string
      sceneId: number
      chapterId: number
      chapterNumber: number
      sceneSequence: number
      sceneDescription: string
      videos: ProjectVoiceVideoSource[]
    }>
  }>()

  for (const source of projectVideos.value) {
    const chapterKey = String(source.chapter_id)
    let chapterEntry = chapterMap.get(chapterKey)
    if (!chapterEntry) {
      chapterEntry = {
        key: chapterKey,
        chapterId: source.chapter_id,
        chapterNumber: source.chapter_number,
        chapterName: (source.chapter_name || '').trim(),
        sceneMap: new Map(),
      }
      chapterMap.set(chapterKey, chapterEntry)
    }
    const sceneKey = String(source.scene_id)
    const existingScene = chapterEntry.sceneMap.get(sceneKey)
    if (existingScene) {
      existingScene.videos.push(source)
    } else {
      chapterEntry.sceneMap.set(sceneKey, {
        key: sceneKey,
        sceneId: source.scene_id,
        chapterId: source.chapter_id,
        chapterNumber: source.chapter_number,
        sceneSequence: source.scene_sequence,
        sceneDescription: cleanSceneText(source.scene_description),
        videos: [source],
      })
    }
  }

  return Array.from(chapterMap.values()).map(chapter => {
    const scenes: ExtractSceneGroup[] = Array.from(chapter.sceneMap.values()).map(scene => {
      const snippet = scene.sceneDescription
        ? ` · ${scene.sceneDescription.slice(0, 22)}${scene.sceneDescription.length > 22 ? '…' : ''}`
        : ''
      return {
        ...scene,
        label: `${tr('第 {p0} 个分镜', { p0: scene.sceneSequence })}${snippet}`,
      }
    })
    const cleanTitle = chapter.chapterName && !new RegExp(`^第\\s*${chapter.chapterNumber}\\s*[集章]$`).test(chapter.chapterName)
      ? ` · ${chapter.chapterName}`
      : ''
    return {
      key: chapter.key,
      chapterId: chapter.chapterId,
      chapterNumber: chapter.chapterNumber,
      chapterName: chapter.chapterName,
      label: `${tr('第 {p0} 集', { p0: chapter.chapterNumber })}${cleanTitle}（${tr('{p0} 个分镜', { p0: scenes.length })}）`,
      scenes,
    }
  })
})

const selectedExtractChapterGroup = computed(() =>
  extractChapterGroups.value.find(group => group.key === selectedExtractChapterKey.value)
  || extractChapterGroups.value[0]
  || null)

const extractSceneOptions = computed(() =>
  (selectedExtractChapterGroup.value?.scenes || []).map(scene => ({
    value: scene.key,
    label: scene.label,
  })))

const selectedExtractSceneGroup = computed(() => {
  const scenes = selectedExtractChapterGroup.value?.scenes || []
  return scenes.find(scene => scene.key === selectedExtractSceneKey.value)
    || scenes[0]
    || null
})

const extractVideoOptions = computed(() => {
  const videos = selectedExtractSceneGroup.value?.videos || []
  return videos.map(video => {
    const parts = [tr('第 {p0} 个版本', { p0: video.version_number })]
    if (video.is_current) parts.push(tr('当前采用'))
    if (video.tag) parts.push(tr(video.tag))
    if (video.duration && video.duration > 0) parts.push(`${video.duration}s`)
    return {
      value: String(video.video_id),
      label: parts.join(' · '),
      shortLabel: tr('版本 {p0}', { p0: video.version_number }),
      isCurrent: video.is_current,
      tag: video.tag,
    }
  })
})

const selectedExtractVideo = computed(() => {
  const videos = selectedExtractSceneGroup.value?.videos || []
  return videos.find(item => String(item.video_id) === selectedExtractVideoId.value)
    || videos.find(item => item.is_current)
    || videos[0]
    || null
})

const extractVideoStageBadge = computed(() => {
  const video = selectedExtractVideo.value
  if (!video) return ''
  return tr('第 {p0} 集 · 分镜 {p1} · 版本 {p2}', {
    p0: video.chapter_number,
    p1: video.scene_sequence,
    p2: video.version_number,
  })
})

const extractEffectiveDuration = computed(() =>
  extractVideoDuration.value || Number(selectedExtractVideo.value?.duration) || 0)
const extractMinClipDuration = computed(() =>
  extractEffectiveDuration.value >= 2 ? 2 : 1)
const extractClipDuration = computed(() => Math.max(0, extractEnd.value - extractStart.value))
const extractClipValid = computed(() =>
  Boolean(selectedExtractVideo.value)
  && extractEffectiveDuration.value > 0
  && extractStart.value >= 0
  && extractEnd.value <= extractEffectiveDuration.value + 0.05
  && extractClipDuration.value >= extractMinClipDuration.value - 0.05
  && extractClipDuration.value <= 15.05)

function formatDuration(value: number | null | undefined) {
  const seconds = Number(value)
  if (!Number.isFinite(seconds) || seconds <= 0) return '--:--'
  const minutes = Math.floor(seconds / 60)
  const remainder = seconds - minutes * 60
  const formatted = Math.abs(remainder - Math.round(remainder)) < 0.05
    ? String(Math.round(remainder)).padStart(2, '0')
    : remainder.toFixed(1).padStart(4, '0')
  return `${minutes}:${formatted}`
}

function roundedTime(value: number) {
  return Number(value.toFixed(1))
}

function buildDefaultExtractName(video: ProjectVoiceVideoSource | null) {
  const baseName = (props.defaultName || '').trim()
  const multiChapter = extractChapterGroups.value.length > 1
  if (video) {
    const locus = multiChapter
      ? tr('第{p0}集分镜{p1}原声', { p0: video.chapter_number, p1: video.scene_sequence })
      : tr('分镜{p0}原声', { p0: video.scene_sequence })
    return (baseName ? `${baseName} · ${locus}` : locus).slice(0, 100)
  }
  return baseName ? tr('{p0} · 原声音色', { p0: baseName }).slice(0, 100) : ''
}

function syncExtractRangeForVideo(video: ProjectVoiceVideoSource | null) {
  const hintDuration = Number(video?.duration) || 0
  extractVideoDuration.value = hintDuration > 0 ? roundedTime(hintDuration) : 0
  extractStart.value = 0
  extractEnd.value = hintDuration > 0 ? roundedTime(Math.min(hintDuration, 6)) : 0
  if (!extractNameDirty.value || !extractName.value.trim()) {
    extractName.value = buildDefaultExtractName(video)
  }
}

async function load(reset = false) {
  if (loading.value && !reset) return
  const currentRequestId = ++requestId
  if (reset) { page.value = 1; items.value = [] }
  loading.value = true
  error.value = ''
  try {
    const response = await api.audioReferences(page.value, search.value.trim(), {}, props.novelId)
    if (currentRequestId !== requestId) return
    items.value = reset ? response.data.items : [...items.value, ...response.data.items]
    pages.value = response.data.pagination.pages
  } catch (reason) {
    if (currentRequestId === requestId) error.value = reason instanceof Error ? reason.message : tr('音频库加载失败')
  } finally {
    if (currentRequestId === requestId) loading.value = false
  }
}

async function loadProjectVideos() {
  if (!props.novelId || projectVideosLoading.value) return
  const currentId = ++videoListRequestId
  projectVideosLoading.value = true
  error.value = ''
  try {
    const response = await api.projectVoiceVideos(props.novelId)
    if (currentId !== videoListRequestId) return
    projectVideos.value = response.data || []
    projectVideosLoaded.value = true

    let preferredChapter: ExtractChapterGroup | null = null
    let preferredScene: ExtractSceneGroup | null = null

    if (props.initialSceneId) {
      for (const chapter of extractChapterGroups.value) {
        const matched = chapter.scenes.find(scene => scene.sceneId === props.initialSceneId)
        if (matched) {
          preferredChapter = chapter
          preferredScene = matched
          break
        }
      }
    }
    if (!preferredChapter && props.initialChapterId) {
      preferredChapter = extractChapterGroups.value.find(
        chapter => chapter.chapterId === props.initialChapterId,
      ) || null
    }
    if (!preferredChapter) preferredChapter = extractChapterGroups.value[0] || null
    if (!preferredScene) preferredScene = preferredChapter?.scenes[0] || null

    selectedExtractChapterKey.value = preferredChapter?.key || ''
    selectedExtractSceneKey.value = preferredScene?.key || ''
    const preferredVideo = preferredScene?.videos.find(item => item.is_current) || preferredScene?.videos[0] || null
    selectedExtractVideoId.value = preferredVideo ? String(preferredVideo.video_id) : ''
    syncExtractRangeForVideo(preferredVideo)
  } catch (reason) {
    if (currentId === videoListRequestId) {
      error.value = reason instanceof Error ? reason.message : tr('分镜视频列表加载失败')
    }
  } finally {
    if (currentId === videoListRequestId) projectVideosLoading.value = false
  }
}

function releaseUploadPreview() {
  if (uploadPreviewUrl.value) URL.revokeObjectURL(uploadPreviewUrl.value)
  uploadPreviewUrl.value = ''
}

function chooseFile(event: Event) {
  const file = (event.target as HTMLInputElement).files?.[0] || null
  releaseUploadPreview()
  if (file && file.size > 200 * 1024 * 1024) {
    uploadFile.value = null
    error.value = tr('原音频不能超过 200MB')
    return
  }
  error.value = ''
  uploadFile.value = file
  uploadDuration.value = 0
  uploadStart.value = 0
  uploadEnd.value = 0
  if (file) {
    uploadPreviewUrl.value = URL.createObjectURL(file)
    if (!uploadName.value) uploadName.value = file.name.replace(/\.(mp3|wav)$/i, '')
  }
}

function captureUploadDuration(duration: number) {
  if (!Number.isFinite(duration) || duration <= 0) return
  uploadDuration.value = roundedTime(duration)
  uploadStart.value = 0
  uploadEnd.value = roundedTime(duration > 15 ? 10 : duration)
}

function captureExtractVideoDuration(duration: number) {
  if (!Number.isFinite(duration) || duration <= 0) return
  const rounded = roundedTime(duration)
  extractVideoDuration.value = rounded
  if (extractEnd.value <= 0 || extractEnd.value > rounded) {
    extractStart.value = 0
    extractEnd.value = roundedTime(Math.min(rounded, 6))
  }
}

function captureItemDuration(item: AudioReference, event: Event) {
  const duration = (event.currentTarget as HTMLAudioElement).duration
  if (!Number.isFinite(duration) || duration <= 0 || item.duration) return
  item.duration = roundedTime(duration)
}

async function uploadReference() {
  if (!uploadFile.value || !uploadName.value.trim() || uploading.value) return
  uploading.value = true
  error.value = ''
  try {
    let file = uploadFile.value
    const needsTrim = uploadDuration.value > 0 && (
      uploadDuration.value > 30
      || uploadStart.value > 0.01
      || uploadEnd.value < uploadDuration.value - 0.05
    )
    if (needsTrim) file = await trimLocalAudioFile(file, uploadStart.value, uploadEnd.value)
    const response = await api.uploadAudioReference(
      file,
      uploadName.value.trim(),
      uploadGender.value,
      props.novelId,
    )
    items.value = [response.data, ...items.value.filter(item => item.id !== response.data.id)]
    activeTab.value = 'library'
    emit('choose', response.data)
  } catch (reason) {
    error.value = reason instanceof Error ? reason.message : tr('参考音频上传失败')
  } finally {
    uploading.value = false
  }
}

function resetUpload() {
  releaseUploadPreview()
  uploadFile.value = null
  uploadName.value = (props.defaultName || '').trim()
  uploadGender.value = normalizeGenderOption(props.defaultGender)
  uploadDuration.value = 0
  uploadStart.value = 0
  uploadEnd.value = 0
}

function resetVideoExtract() {
  videoListRequestId += 1
  projectVideosLoading.value = false
  projectVideosLoaded.value = false
  projectVideos.value = []
  selectedExtractChapterKey.value = ''
  selectedExtractSceneKey.value = ''
  selectedExtractVideoId.value = ''
  extractVideoDuration.value = 0
  extractStart.value = 0
  extractEnd.value = 0
  extractName.value = ''
  extractNameDirty.value = false
  extractGender.value = normalizeGenderOption(props.defaultGender)
}

function switchTab(nextTab: PickerTab) {
  error.value = ''
  if (nextTab !== 'library') trimTarget.value = null
  if (nextTab === 'upload' && activeTab.value !== 'upload') {
    uploadName.value = uploadName.value || (props.defaultName || '').trim()
    uploadGender.value = normalizeGenderOption(props.defaultGender)
  }
  if (nextTab === 'extract') {
    extractGender.value = normalizeGenderOption(props.defaultGender)
    if (!projectVideosLoaded.value) void loadProjectVideos()
  }
  activeTab.value = nextTab
}

const extractChapterModel = computed({
  get: () => selectedExtractChapterGroup.value?.key || selectedExtractChapterKey.value,
  set: (nextChapterKey: string) => handleExtractChapterChange(nextChapterKey),
})

const extractSceneModel = computed({
  get: () => selectedExtractSceneGroup.value?.key || selectedExtractSceneKey.value,
  set: (nextSceneKey: string) => handleExtractSceneChange(nextSceneKey),
})

const extractVideoModel = computed({
  get: () => (selectedExtractVideo.value ? String(selectedExtractVideo.value.video_id) : selectedExtractVideoId.value),
  set: (nextVideoId: string) => handleExtractVideoChange(nextVideoId),
})

function handleExtractChapterChange(nextChapterKey: string) {
  selectedExtractChapterKey.value = nextChapterKey
  const chapter = extractChapterGroups.value.find(item => item.key === nextChapterKey) || null
  const firstScene = chapter?.scenes[0] || null
  selectedExtractSceneKey.value = firstScene?.key || ''
  const nextVideo = firstScene?.videos.find(item => item.is_current) || firstScene?.videos[0] || null
  selectedExtractVideoId.value = nextVideo ? String(nextVideo.video_id) : ''
  syncExtractRangeForVideo(nextVideo)
}

function handleExtractSceneChange(nextSceneKey: string) {
  selectedExtractSceneKey.value = nextSceneKey
  const scene = selectedExtractChapterGroup.value?.scenes.find(item => item.key === nextSceneKey) || null
  const nextVideo = scene?.videos.find(item => item.is_current) || scene?.videos[0] || null
  selectedExtractVideoId.value = nextVideo ? String(nextVideo.video_id) : ''
  syncExtractRangeForVideo(nextVideo)
}

function handleExtractVideoChange(nextVideoId: string) {
  selectedExtractVideoId.value = nextVideoId
  const video = selectedExtractSceneGroup.value?.videos.find(item => String(item.video_id) === nextVideoId) || null
  syncExtractRangeForVideo(video)
}

async function submitVideoExtract() {
  if (!props.novelId || !selectedExtractVideo.value || !extractName.value.trim() || !extractClipValid.value || extracting.value) return
  extracting.value = true
  error.value = ''
  try {
    const response = await api.extractAudioReferenceFromVideo({
      novel_id: props.novelId,
      video_id: selectedExtractVideo.value.video_id,
      start: roundedTime(extractStart.value),
      end: roundedTime(extractEnd.value),
      nickname: extractName.value.trim(),
      gender: extractGender.value,
    })
    items.value = [response.data, ...items.value.filter(item => item.id !== response.data.id)]
    activeTab.value = 'library'
    emit('choose', response.data)
  } catch (reason) {
    error.value = reason instanceof Error ? reason.message : tr('从分镜视频截取音色失败')
  } finally {
    extracting.value = false
  }
}

function openTrim(item: AudioReference) {
  const duration = Number(item.duration)
  if (!Number.isFinite(duration) || duration <= 0) {
    error.value = tr('音频时长还在读取，请稍后重试')
    return
  }
  activeTab.value = 'library'
  trimTarget.value = item
  trimStart.value = 0
  trimEnd.value = roundedTime(Math.min(duration, 15))
  error.value = ''
}

function closeTrim() {
  if (!trimming.value) trimTarget.value = null
}

async function createTrimmedReference() {
  if (!trimTarget.value || !trimClipValid.value || trimming.value) return
  trimming.value = true
  error.value = ''
  try {
    const response = await api.trimAudioReference(
      trimTarget.value.id,
      roundedTime(trimStart.value),
      roundedTime(trimEnd.value),
      props.novelId,
    )
    items.value = [response.data, ...items.value.filter(item => item.id !== response.data.id)]
    trimTarget.value = null
    emit('choose', response.data)
  } catch (reason) {
    error.value = reason instanceof Error ? reason.message : tr('音频裁剪失败')
  } finally {
    trimming.value = false
  }
}

watch(() => props.open, value => {
  if (value) {
    resetVideoExtract()
    resetUpload()
    activeTab.value = props.startInUpload ? 'upload' : 'library'
    void load(true)
  }
  else {
    requestId += 1
    loading.value = false
    trimTarget.value = null
    resetVideoExtract()
    resetUpload()
    activeTab.value = 'library'
  }
}, { immediate: true })

onBeforeUnmount(() => {
  releaseUploadPreview()
  videoListRequestId += 1
})
</script>

<template>
  <Teleport to="body">
    <div v-if="open" class="audio-picker-backdrop" @mousedown.self="emit('close')">
      <section class="audio-picker" role="dialog" aria-modal="true" :aria-label="tr('选择音色')" @keydown.esc.stop="emit('close')">
        <header class="audio-picker__header">
          <div class="audio-picker__brand">
            <span class="audio-picker__brand-icon"><Mic2 :size="20" /></span>
            <div>
              <h2>{{ tr('选择角色音色') }}</h2>
              <p>{{ tr('支持从音色库选用、从已生成分镜视频截取角色原声，或上传本地参考音频。') }}</p>
            </div>
          </div>
          <div class="audio-picker__header-actions">
            <nav class="audio-picker__tabs" :aria-label="tr('音色来源切换')">
              <button
                type="button"
                class="audio-picker__tab"
                :class="{ 'is-active': activeTab === 'library' }"
                @click="switchTab('library')"
              >
                <Library :size="15" />{{ tr('音色库') }}
              </button>
              <button
                v-if="novelId"
                type="button"
                class="audio-picker__tab"
                :class="{ 'is-active': activeTab === 'extract' }"
                @click="switchTab('extract')"
              >
                <Film :size="15" />{{ tr('从分镜视频截取') }}
              </button>
              <button
                type="button"
                class="audio-picker__tab"
                :class="{ 'is-active': activeTab === 'upload' }"
                @click="switchTab('upload')"
              >
                <Upload :size="15" />{{ tr('上传音频') }}
              </button>
            </nav>
            <AppButton type="button" variant="ghost" size="sm" icon-only :aria-label="tr('关闭')" @click="emit('close')">
              <X :size="18" />
            </AppButton>
          </div>
        </header>

        <p v-if="error" class="audio-picker__error" role="alert">{{ error }}</p>

        <!-- 视图 1：从分镜视频截取角色原声（双栏大工作台） -->
        <form
          v-if="activeTab === 'extract'"
          class="audio-picker__video-extract"
          @submit.prevent="submitVideoExtract"
        >
          <div v-if="projectVideosLoading" class="audio-picker__extract-empty">
            <LoaderCircle class="is-spinning" :size="22" />
            <strong>{{ tr('正在加载项目分镜视频…') }}</strong>
          </div>
          <div v-else-if="!extractChapterGroups.length" class="audio-picker__extract-empty">
            <Film :size="28" />
            <strong>{{ tr('当前项目还没有已生成的分镜视频') }}</strong>
            <span>{{ tr('先生成任一集的分镜视频后，即可在这里选择对应集数、分镜与版本截取角色原声。') }}</span>
          </div>
          <template v-else>
            <div class="audio-picker__extract-workbench">
              <!-- 左栏：16:9 画面预览 + 时间轴截取器 -->
              <div class="audio-picker__extract-stage">
                <AudioRangeSlider
                  v-if="selectedExtractVideo"
                  v-model:start="extractStart"
                  v-model:end="extractEnd"
                  :src="selectedExtractVideo.video_url"
                  :duration="extractEffectiveDuration"
                  :min-clip-duration="extractMinClipDuration"
                  :max-clip-duration="15"
                  :video-badge="extractVideoStageBadge"
                  show-video-preview
                  @loaded-duration="captureExtractVideoDuration"
                />
                <div v-if="selectedExtractSceneGroup?.sceneDescription" class="audio-picker__shot-caption">
                  <span>{{ tr('分镜内容') }}</span>
                  <p>{{ selectedExtractSceneGroup.sceneDescription }}</p>
                </div>
              </div>

              <!-- 右栏：第几集 -> 第几个分镜 -> 第几个版本 + 音色命名 -->
              <aside class="audio-picker__extract-sidebar">
                <section class="audio-picker__panel-card">
                  <header>
                    <Film :size="15" />
                    <strong>{{ tr('定位视频来源') }}</strong>
                  </header>
                  <div class="audio-picker__field">
                    <span>{{ tr('1. 选择集数') }}</span>
                    <AppSelect
                      v-model="extractChapterModel"
                      :options="extractChapterGroups.map(group => ({ value: group.key, label: group.label }))"
                      :ariaLabel="tr('选择集数')"
                      :menu-z-index="1502"
                    />
                  </div>
                  <div class="audio-picker__field">
                    <span>{{ tr('2. 选择分镜') }}</span>
                    <AppSelect
                      v-model="extractSceneModel"
                      :options="extractSceneOptions"
                      :ariaLabel="tr('选择分镜')"
                      :menu-z-index="1502"
                    />
                  </div>
                  <div class="audio-picker__field">
                    <span>{{ tr('3. 选择视频版本') }}</span>
                    <AppSelect
                      v-model="extractVideoModel"
                      :options="extractVideoOptions.map(item => ({ value: item.value, label: item.label }))"
                      :ariaLabel="tr('选择视频版本')"
                      :menu-z-index="1502"
                    />
                    <div v-if="extractVideoOptions.length > 1" class="audio-picker__version-pills" role="group" :aria-label="tr('快捷切换视频版本')">
                      <button
                        v-for="ver in extractVideoOptions"
                        :key="ver.value"
                        type="button"
                        class="audio-picker__version-pill"
                        :class="{ 'is-active': extractVideoModel === ver.value }"
                        @click="handleExtractVideoChange(ver.value)"
                      >
                        <span>{{ ver.shortLabel }}</span>
                        <em v-if="ver.isCurrent">{{ tr('当前') }}</em>
                      </button>
                    </div>
                  </div>
                </section>

                <section class="audio-picker__panel-card">
                  <header>
                    <Sparkles :size="15" />
                    <strong>{{ tr('保存为角色音色') }}</strong>
                  </header>
                  <div class="audio-picker__extract-meta">
                    <label class="audio-picker__field">
                      <span>{{ tr('音色名称') }}</span>
                      <input
                        v-model="extractName"
                        type="text"
                        maxlength="100"
                        :placeholder="tr('例如：主角 · 第1集分镜1原声')"
                        @input="extractNameDirty = true"
                      />
                    </label>
                    <div class="audio-picker__field">
                      <span>{{ tr('性别') }}</span>
                      <AppSelect
                        v-model="extractGender"
                        :options="['未设置', '男', '女', '其他'].map(value => ({ value, label: tr(value) }))"
                        :ariaLabel="tr('性别')"
                        :menu-z-index="1502"
                      />
                    </div>
                  </div>
                  <p class="audio-picker__hint">
                    {{ tr('建议框选该角色单独清晰说话的 2-10 秒片段（单条上限 15 秒），避免混入其他角色叠话。') }}
                  </p>
                </section>
              </aside>
            </div>

            <footer class="audio-picker__workspace-footer">
              <div class="audio-picker__selection-summary">
                <Clock3 :size="14" />
                <span v-if="selectedExtractVideo">
                  {{ extractVideoStageBadge }} · {{ formatDuration(extractStart) }} - {{ formatDuration(extractEnd) }}（{{ tr('共 {p0} 秒', { p0: extractClipDuration.toFixed(1) }) }}）
                </span>
              </div>
              <div class="audio-picker__footer-buttons">
                <AppButton type="button" variant="secondary" size="sm" @click="switchTab('library')">{{ tr('返回音色库') }}</AppButton>
                <AppButton
                  type="submit"
                  variant="primary"
                  size="sm"
                  :loading="extracting"
                  :disabled="!selectedExtractVideo || !extractName.trim() || !extractClipValid"
                >
                  <Check v-if="!extracting" :size="15" />{{ tr('截取并设为音色') }}
                </AppButton>
              </div>
            </footer>
          </template>
        </form>

        <!-- 视图 2：上传本地参考音频 -->
        <form
          v-else-if="activeTab === 'upload'"
          class="audio-picker__upload-workspace"
          @submit.prevent="uploadReference"
        >
          <div class="audio-picker__upload-body">
            <section class="audio-picker__panel-card">
              <header>
                <Upload :size="15" />
                <strong>{{ tr('上传本地参考音频') }}</strong>
              </header>
              <label class="audio-picker__dropzone">
                <input type="file" accept="audio/mpeg,audio/wav,.mp3,.wav" @change="chooseFile" />
                <Upload :size="22" />
                <strong>{{ uploadFile?.name || tr('点击选择 MP3 或 WAV 音频文件') }}</strong>
                <span>{{ tr('支持长音频上传前在线试听与裁剪，最终截取片段不超过 15MB') }}</span>
              </label>
              <div class="audio-picker__upload-fields">
                <label class="audio-picker__field">
                  <span>{{ tr('音色名称') }}</span>
                  <input v-model="uploadName" type="text" maxlength="100" :placeholder="tr('例如：羽宁参考音色')" />
                </label>
                <div class="audio-picker__field">
                  <span>{{ tr('性别') }}</span>
                  <AppSelect
                    v-model="uploadGender"
                    :options="['未设置', '男', '女', '其他'].map(value => ({ value, label: tr(value) }))"
                    :ariaLabel="tr('性别')"
                    :menu-z-index="1501"
                  />
                </div>
              </div>
            </section>

            <section v-if="uploadPreviewUrl" class="audio-picker__panel-card">
              <header>
                <Scissors :size="15" />
                <strong>{{ tr('上传前试听与裁剪') }}</strong>
                <span class="audio-picker__card-meta">
                  <Clock3 :size="13" />{{ tr('原始') }} {{ formatDuration(uploadDuration) }} · {{ tr('已选') }} {{ uploadClipDuration > 0 ? `${uploadClipDuration.toFixed(1)}s` : '--' }}
                </span>
              </header>
              <AudioRangeSlider
                v-model:start="uploadStart"
                v-model:end="uploadEnd"
                :src="uploadPreviewUrl"
                :duration="uploadDuration"
                @loaded-duration="captureUploadDuration"
              />
              <p v-if="uploadDuration > 30" class="audio-picker__hint">{{ tr('原音频超过 30 秒，上传时会自动生成选中片段的 WAV 副本。') }}</p>
              <p v-else-if="uploadClipDuration > 15" class="audio-picker__hint">{{ tr('提示：多数视频模型要求单角色音色不超过 15 秒（同镜多角色合计不超过 15 秒），建议裁剪到 3-10 秒。') }}</p>
              <p v-else-if="!uploadClipValid" class="audio-picker__hint">{{ tr('裁剪片段需为 1-30 秒，且不能超出原音频时长。') }}</p>
            </section>
          </div>
          <footer class="audio-picker__workspace-footer">
            <span class="audio-picker__hint">{{ tr('上传后自动存入团队音色库并绑定到当前角色。') }}</span>
            <div class="audio-picker__footer-buttons">
              <AppButton type="button" variant="secondary" size="sm" @click="switchTab('library')">{{ tr('返回音色库') }}</AppButton>
              <AppButton type="submit" variant="primary" size="sm" :loading="uploading" :disabled="!uploadFile || !uploadName.trim() || !uploadClipValid">
                {{ tr('上传并选择') }}
              </AppButton>
            </div>
          </footer>
        </form>

        <!-- 视图 3：音色库浏览与裁剪 -->
        <template v-else>
          <div class="audio-picker__tools">
            <label class="audio-picker__search">
              <Search :size="16" />
              <input v-model="search" :placeholder="tr('搜索音色名称或性别，回车筛选')" @keyup.enter="load(true)" />
            </label>
            <AppButton type="button" variant="secondary" size="sm" @click="load(true)">{{ tr('搜索') }}</AppButton>
          </div>

          <section v-if="trimTarget" class="audio-picker__existing-trim">
            <header>
              <div>
                <Scissors :size="16" />
                <span>
                  <strong>{{ tr('裁剪音色副本') }}</strong>
                  <small>{{ trimTarget.nickname }} {{ tr('· 原始') }} {{ formatDuration(trimTarget.duration) }}</small>
                </span>
              </div>
              <AppButton type="button" variant="ghost" size="sm" icon-only :aria-label="tr('关闭裁剪')" @click="closeTrim"><X :size="16" /></AppButton>
            </header>
            <AudioRangeSlider
              v-model:start="trimStart"
              v-model:end="trimEnd"
              :src="trimTarget.audio_url"
              :duration="trimTarget.duration || 0"
            />
            <footer>
              <span>{{ tr('会创建新音色副本，不修改原音频及已有角色引用。') }}</span>
              <AppButton type="button" variant="primary" size="sm" :loading="trimming" :disabled="!trimClipValid" @click="createTrimmedReference">{{ tr('生成副本并选择') }}</AppButton>
            </footer>
          </section>

          <div
            v-if="items.length"
            class="audio-picker__list"
            tabindex="0"
            :aria-label="tr('音色列表，可滚动浏览')"
            :aria-busy="loading"
          >
            <article v-for="item in items" :key="item.id" :class="{ 'is-selected': selectedId === item.id }">
              <button type="button" class="audio-picker__item-main" @click="emit('choose', item)">
                <img v-if="item.avatar_url" :src="item.avatar_url" alt="" />
                <span v-else class="audio-picker__avatar"><Mic2 :size="18" /></span>
                <span>
                  <strong>{{ item.nickname }}</strong>
                  <small>{{ item.gender }} · {{ item.source === 'upload' ? tr('用户上传') : tr('系统音色') }} · {{ formatDuration(item.duration) }}</small>
                </span>
              </button>
              <div class="audio-picker__item-player">
                <audio :src="item.audio_url" controls preload="metadata" @loadedmetadata="captureItemDuration(item, $event)" />
                <AppButton
                  v-if="item.source === 'upload'"
                  type="button"
                  variant="ghost"
                  size="sm"
                  icon-only
                  :aria-label="tr('裁剪{p0}', { p0: item.nickname })"
                  :title="tr('裁剪并生成新音色')"
                  @click="openTrim(item)"
                >
                  <Scissors :size="15" />
                </AppButton>
              </div>
            </article>
          </div>
          <div v-if="loading && !items.length" class="audio-picker__state">
            <LoaderCircle class="is-spinning" :size="22" />{{ tr('正在加载音频库…') }}
          </div>
          <div v-else-if="!items.length" class="audio-picker__state">{{ tr('没有匹配的音色') }}</div>
          <footer class="audio-picker__library-footer">
            <span>{{ tr('第') }} {{ page }} / {{ pages || 1 }} {{ tr('页') }}</span>
            <AppButton v-if="page < pages" type="button" variant="secondary" size="sm" :loading="loading" @click="page += 1; load()">{{ tr('加载更多') }}</AppButton>
          </footer>
        </template>
      </section>
    </div>
  </Teleport>
</template>

<style scoped>
.audio-picker-backdrop {
  position: fixed;
  z-index: 1500;
  inset: 0;
  display: grid;
  place-items: center;
  padding: 20px;
  background: rgb(10 13 24 / 68%);
  backdrop-filter: blur(4px);
}

.audio-picker {
  isolation: isolate;
  display: flex;
  width: min(1040px, calc(100vw - 40px));
  height: min(760px, calc(100vh - 40px));
  flex-direction: column;
  overflow: hidden;
  border: 1px solid var(--app-border);
  border-radius: 20px;
  color: var(--app-text);
  background: var(--app-surface);
  box-shadow: 0 32px 96px rgb(0 0 0 / 32%);
}

.audio-picker__header {
  display: flex;
  flex: 0 0 auto;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  padding: 18px 24px;
  border-bottom: 1px solid var(--app-border);
  background: var(--app-surface);
}

.audio-picker__brand {
  display: flex;
  min-width: 0;
  align-items: center;
  gap: 13px;
}

.audio-picker__brand-icon {
  display: grid;
  width: 42px;
  height: 42px;
  flex: 0 0 auto;
  place-items: center;
  border-radius: 12px;
  color: var(--app-accent);
  background: var(--app-accent-soft);
}

.audio-picker h2,
.audio-picker p {
  margin: 0;
}

.audio-picker h2 {
  font-size: 16px;
  font-weight: 700;
  line-height: 1.3;
}

.audio-picker__brand p {
  margin-top: 3px;
  color: var(--app-text-muted);
  font-size: 12px;
  line-height: 1.4;
}

.audio-picker__header-actions {
  display: flex;
  flex: 0 0 auto;
  align-items: center;
  gap: 12px;
}

.audio-picker__tabs {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 4px;
  border: 1px solid var(--app-border);
  border-radius: 12px;
  background: var(--app-surface-muted);
}

.audio-picker__tab {
  display: inline-flex;
  min-height: 34px;
  align-items: center;
  gap: 6px;
  padding: 0 13px;
  border: 0;
  border-radius: 9px;
  color: var(--app-text-secondary);
  background: transparent;
  font-size: 13px;
  font-weight: 600;
  white-space: nowrap;
  cursor: pointer;
  transition: background .16s ease, color .16s ease, box-shadow .16s ease;
}

.audio-picker__tab:hover:not(.is-active) {
  color: var(--app-text);
  background: var(--app-surface-hover);
}

.audio-picker__tab:focus-visible {
  outline: 2px solid var(--app-accent);
  outline-offset: 1px;
}

.audio-picker__tab.is-active {
  color: var(--wb-on-accent, #fff);
  background: var(--app-accent);
  box-shadow: 0 2px 8px color-mix(in srgb, var(--app-accent) 28%, transparent);
}

.audio-picker__error {
  margin: 12px 24px 0 !important;
  padding: 9px 13px;
  border: 1px solid color-mix(in srgb, var(--creation-danger, #d34f5d) 32%, var(--app-border));
  border-radius: 10px;
  color: var(--creation-danger, #d34f5d);
  background: color-mix(in srgb, var(--creation-danger, #d34f5d) 8%, var(--app-surface));
  font-size: 12px;
}

/* 音色库视图 */
.audio-picker__tools {
  display: flex;
  flex: 0 0 auto;
  gap: 10px;
  padding: 14px 24px;
}

.audio-picker__search {
  display: flex;
  min-height: 40px;
  flex: 1;
  align-items: center;
  gap: 9px;
  padding: 0 13px;
  border: 1px solid var(--app-border);
  border-radius: 11px;
  color: var(--app-text-muted);
  background: var(--app-surface-muted);
  transition: border-color .15s ease, background .15s ease;
}

.audio-picker__search:focus-within {
  border-color: var(--app-accent);
  background: var(--app-surface);
}

.audio-picker__search input {
  width: 100%;
  border: 0;
  outline: 0;
  color: var(--app-text);
  background: transparent;
  font-size: 13px;
}

.audio-picker__existing-trim {
  display: grid;
  flex: 0 0 auto;
  gap: 12px;
  margin: 0 24px 12px;
  padding: 15px 16px;
  border: 1px solid color-mix(in srgb, var(--app-accent) 28%, var(--app-border));
  border-radius: 14px;
  background: color-mix(in srgb, var(--app-accent) 4%, var(--app-surface));
}

.audio-picker__existing-trim > header,
.audio-picker__existing-trim > footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.audio-picker__existing-trim > header > div {
  display: flex;
  min-width: 0;
  align-items: center;
  gap: 9px;
  color: var(--app-accent);
}

.audio-picker__existing-trim > header > div > span {
  display: grid;
  min-width: 0;
  gap: 2px;
}

.audio-picker__existing-trim strong {
  color: var(--app-text);
  font-size: 13px;
}

.audio-picker__existing-trim small,
.audio-picker__existing-trim > footer > span {
  color: var(--app-text-muted);
  font-size: 12px;
}

.audio-picker__list {
  contain: layout paint;
  display: grid;
  min-height: 0;
  flex: 1 1 auto;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  align-content: start;
  overflow: auto;
  overscroll-behavior: contain;
  scrollbar-gutter: stable;
  gap: 10px;
  padding: 4px 24px 18px;
  outline: 0;
  background: var(--app-surface);
}

.audio-picker__list:focus-visible {
  box-shadow: inset 0 0 0 2px var(--app-accent);
}

.audio-picker__list > article {
  display: grid;
  grid-template-columns: minmax(150px, 1fr) minmax(195px, 240px);
  align-items: center;
  gap: 10px;
  padding: 10px 12px;
  border: 1px solid var(--app-border);
  border-radius: 13px;
  background: var(--app-surface);
  transition: border-color .15s ease, background .15s ease;
}

.audio-picker__list > article:hover,
.audio-picker__list > article.is-selected {
  border-color: var(--app-accent);
  background: var(--app-accent-soft);
}

.audio-picker__item-main {
  display: grid;
  min-width: 0;
  grid-template-columns: 44px minmax(0, 1fr);
  align-items: center;
  gap: 11px;
  padding: 0;
  border: 0;
  color: inherit;
  background: transparent;
  text-align: left;
  cursor: pointer;
}

.audio-picker__list img,
.audio-picker__avatar {
  width: 44px;
  height: 44px;
  border-radius: 10px;
  object-fit: cover;
}

.audio-picker__avatar {
  display: grid;
  place-items: center;
  color: var(--app-accent);
  background: var(--app-surface-muted);
}

.audio-picker__item-main > span:last-child {
  display: grid;
  min-width: 0;
  gap: 4px;
}

.audio-picker__list strong,
.audio-picker__list small {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.audio-picker__list strong {
  font-size: 13px;
  font-weight: 650;
}

.audio-picker__list small {
  color: var(--app-text-muted);
  font-size: 11px;
}

.audio-picker__item-player {
  display: grid;
  min-width: 0;
  grid-template-columns: minmax(0, 1fr) auto;
  align-items: center;
  gap: 6px;
}

.audio-picker__item-player audio {
  width: 100%;
  min-width: 0;
  height: 32px;
}

/* 从分镜视频截取工作台 */
.audio-picker__video-extract,
.audio-picker__upload-workspace {
  display: flex;
  min-height: 0;
  flex: 1 1 auto;
  flex-direction: column;
  overflow: hidden;
  background: var(--app-surface-muted);
}

.audio-picker__extract-workbench {
  display: grid;
  min-height: 0;
  flex: 1 1 auto;
  grid-template-columns: minmax(0, 1.32fr) minmax(320px, 0.92fr);
  gap: 18px;
  overflow-y: auto;
  padding: 20px 24px;
}

.audio-picker__extract-stage {
  display: flex;
  min-width: 0;
  flex-direction: column;
  gap: 12px;
}

.audio-picker__shot-caption {
  display: grid;
  gap: 4px;
  padding: 11px 14px;
  border: 1px solid var(--app-border);
  border-radius: 12px;
  background: var(--app-surface);
}

.audio-picker__shot-caption > span {
  color: var(--app-text-muted);
  font-size: 11px;
  font-weight: 600;
}

.audio-picker__shot-caption > p {
  display: -webkit-box;
  overflow: hidden;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
  color: var(--app-text-secondary);
  font-size: 12.5px;
  line-height: 1.55;
}

.audio-picker__extract-sidebar {
  display: flex;
  min-width: 0;
  flex-direction: column;
  gap: 14px;
}

.audio-picker__panel-card {
  display: grid;
  gap: 13px;
  padding: 16px 18px;
  border: 1px solid var(--app-border);
  border-radius: 14px;
  background: var(--app-surface);
}

.audio-picker__panel-card > header {
  display: flex;
  align-items: center;
  gap: 8px;
  color: var(--app-accent);
}

.audio-picker__panel-card > header > strong {
  color: var(--app-text);
  font-size: 14px;
  font-weight: 700;
}

.audio-picker__card-meta {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  margin-left: auto;
  color: var(--app-text-muted);
  font-size: 12px;
  font-variant-numeric: tabular-nums;
}

.audio-picker__field {
  display: grid;
  gap: 6px;
}

.audio-picker__field > span {
  color: var(--app-text-secondary);
  font-size: 12px;
  font-weight: 600;
}

.audio-picker__field input[type='text'] {
  min-height: 38px;
  padding: 0 12px;
  border: 1px solid var(--app-border);
  border-radius: 10px;
  color: var(--app-text);
  background: var(--app-surface);
  font-size: 13px;
  transition: border-color .15s ease;
}

.audio-picker__field input[type='text']:focus-visible {
  outline: 2px solid color-mix(in srgb, var(--app-accent) 30%, transparent);
  border-color: var(--app-accent);
}

.audio-picker__version-pills {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 2px;
}

.audio-picker__version-pill {
  display: inline-flex;
  min-height: 28px;
  align-items: center;
  gap: 5px;
  padding: 0 10px;
  border: 1px solid var(--app-border);
  border-radius: 999px;
  color: var(--app-text-secondary);
  background: var(--app-surface-muted);
  font-size: 11.5px;
  font-weight: 600;
  cursor: pointer;
  transition: border-color .15s ease, background .15s ease, color .15s ease;
}

.audio-picker__version-pill:hover:not(.is-active) {
  border-color: var(--app-border-strong);
  color: var(--app-text);
}

.audio-picker__version-pill.is-active {
  border-color: var(--app-accent);
  color: var(--app-accent);
  background: var(--app-accent-soft);
}

.audio-picker__version-pill em {
  padding: 1px 5px;
  border-radius: 999px;
  color: var(--wb-on-accent, #fff);
  background: var(--app-accent);
  font-size: 10px;
  font-style: normal;
}

.audio-picker__extract-meta,
.audio-picker__upload-fields {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 120px;
  gap: 10px;
}

.audio-picker__hint {
  color: var(--app-text-muted);
  font-size: 12px;
  line-height: 1.5;
}

.audio-picker__extract-empty {
  display: flex;
  min-height: 0;
  flex: 1 1 auto;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 10px;
  margin: 24px;
  padding: 32px;
  border: 1px dashed var(--app-border-strong);
  border-radius: 16px;
  color: var(--app-text-muted);
  background: var(--app-surface);
  text-align: center;
}

.audio-picker__extract-empty strong {
  color: var(--app-text);
  font-size: 14px;
}

.audio-picker__extract-empty span {
  max-width: 420px;
  font-size: 12.5px;
  line-height: 1.6;
}

/* 上传本地音频工作台 */
.audio-picker__upload-body {
  display: grid;
  min-height: 0;
  flex: 1 1 auto;
  align-content: start;
  gap: 16px;
  overflow-y: auto;
  padding: 20px 24px;
}

.audio-picker__dropzone {
  position: relative;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 6px;
  padding: 24px 16px;
  border: 1.5px dashed var(--app-border-strong);
  border-radius: 12px;
  color: var(--app-text-secondary);
  background: var(--app-surface-muted);
  text-align: center;
  cursor: pointer;
  transition: border-color .15s ease, background .15s ease;
}

.audio-picker__dropzone:hover {
  border-color: var(--app-accent);
  background: var(--app-accent-soft);
}

.audio-picker__dropzone input {
  position: absolute;
  width: 1px;
  height: 1px;
  opacity: 0;
}

.audio-picker__dropzone strong {
  color: var(--app-text);
  font-size: 13.5px;
}

.audio-picker__dropzone span {
  color: var(--app-text-muted);
  font-size: 12px;
}

.audio-picker__workspace-footer,
.audio-picker__library-footer {
  display: flex;
  flex: 0 0 auto;
  align-items: center;
  justify-content: space-between;
  gap: 14px;
  padding: 13px 24px;
  border-top: 1px solid var(--app-border);
  color: var(--app-text-muted);
  background: var(--app-surface);
  font-size: 12px;
}

.audio-picker__selection-summary {
  display: flex;
  min-width: 0;
  align-items: center;
  gap: 7px;
  color: var(--app-text-secondary);
  font-size: 12.5px;
  font-variant-numeric: tabular-nums;
}

.audio-picker__selection-summary span {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.audio-picker__footer-buttons {
  display: flex;
  flex: 0 0 auto;
  align-items: center;
  gap: 10px;
}

.audio-picker__state {
  display: flex;
  min-height: 0;
  flex: 1 1 220px;
  align-items: center;
  justify-content: center;
  gap: 9px;
  color: var(--app-text-muted);
  font-size: 13px;
}

.is-spinning {
  animation: spin .9s linear infinite;
}

@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}

@media (max-width: 880px) {
  .audio-picker {
    width: calc(100vw - 24px);
    height: min(840px, calc(100vh - 24px));
  }

  .audio-picker__header {
    flex-wrap: wrap;
    padding: 14px 18px;
  }

  .audio-picker__header-actions {
    width: 100%;
    justify-content: space-between;
  }

  .audio-picker__list {
    grid-template-columns: 1fr;
    padding: 4px 18px 16px;
  }

  .audio-picker__extract-workbench {
    grid-template-columns: 1fr;
    padding: 16px 18px;
  }
}

@media (max-width: 600px) {
  .audio-picker__tabs {
    overflow-x: auto;
    max-width: calc(100vw - 96px);
  }

  .audio-picker__list > article,
  .audio-picker__extract-meta,
  .audio-picker__upload-fields {
    grid-template-columns: 1fr;
  }

  .audio-picker__workspace-footer,
  .audio-picker__existing-trim > footer {
    align-items: stretch;
    flex-direction: column;
  }

  .audio-picker__footer-buttons {
    justify-content: flex-end;
  }
}
</style>
