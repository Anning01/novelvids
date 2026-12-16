<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, useId, watch } from 'vue'
import { Check, ChevronDown, CircleCheck, Download, Headphones, History, Loader2, RotateCcw, Sparkles, Trash2, TriangleAlert, Volume2, X } from 'lucide-vue-next'
import AppButton from '@/components/AppButton.vue'
import AppSelect from '@/components/AppSelect.vue'
import { api, mediaUrl } from '@/api'
import { useAuthStore } from '@/features/auth/authStore'
import { money } from '@/features/billing/recordDisplay'
import { tr } from '@/i18n'
import { confirmVideoDeletion } from '@/shared/confirmCreativeDeletion'
import { downloadFile } from '@/shared/downloadFile'
import { toGroupedSelectOption } from '@/shared/groupedModelOptions'
import { notice } from '@/shared/notice'
import type { AudioEnhancementDraft, AudioEnhancementVersion, AudioOutputFormat, Video } from '@/types'

const props = defineProps<{
  video: Video
  sceneSequence?: number
}>()

const emit = defineEmits<{
  submitted: [video: Video]
  applied: [videoId: number]
}>()

const auth = useAuthStore()
const open = ref(false)
const loadingDraft = ref(false)
const submitting = ref(false)
const switchingId = ref<number | null>(null)
const removingId = ref<number | null>(null)
const loadError = ref('')
const draft = ref<AudioEnhancementDraft | null>(null)
const promptText = ref('')
const selectedModelId = ref('')
const outputFormat = ref<AudioOutputFormat>('wav')
const previewVideoId = ref<number>(0)
const dialog = ref<HTMLElement | null>(null)
const textareaRef = ref<HTMLTextAreaElement | null>(null)
const titleId = useId()
let previousFocus: HTMLElement | null = null
let pollTimer: ReturnType<typeof setInterval> | undefined

const canWrite = computed(() => !auth.enabled || auth.role === 'super' || ['admin', 'creator'].includes(auth.role || ''))
const propEnhancing = computed(() => {
  const state = props.video.metadata?.auto_audio_enhancement as { stage?: string } | undefined
  return state?.stage === 'enhancing' || state?.stage === 'waiting_video'
})
const activeTask = computed(() => draft.value?.active_task || null)
const isEnhancing = computed(() => {
  if (activeTask.value) {
    return activeTask.value.stage !== 'failed' && activeTask.value.stage !== 'completed'
  }
  return propEnhancing.value
})
const isAudioEnhanced = computed(() => props.video.metadata?.audio_enhanced === true)

const versions = computed<AudioEnhancementVersion[]>(() => {
  const list = draft.value?.versions
  if (list && list.length) return list
  if (props.video.url) {
    return [{
      video_id: props.video.id,
      is_original: !isAudioEnhanced.value,
      applied_to_scene: true,
      status: props.video.status,
      url: props.video.url,
    }]
  }
  return []
})

const enhancedVersions = computed(() => versions.value.filter(v => !v.is_original))
const hasEnhancedVersion = computed(() => enhancedVersions.value.length > 0)
const originalVersion = computed(() => versions.value.find(v => v.is_original) || null)
const currentAppliedVersion = computed(() => versions.value.find(v => v.applied_to_scene) || versions.value.at(-1) || null)
const previewVersion = computed(() => (
  versions.value.find(v => v.video_id === previewVideoId.value)
  || currentAppliedVersion.value
  || versions.value[0]
  || null
))

const models = computed(() => draft.value?.models || [])
const modelOptions = computed(() => models.value.map(item => toGroupedSelectOption({
  ...item,
  pricing: {
    type: 'audio_enhancement',
    currency: item.currency || 'CNY',
    billing_unit: 'minute',
    price_per_minute: item.price_per_minute,
  },
})))
const activeModel = computed(() => models.value.find(item => String(item.id) === selectedModelId.value) || models.value[0] || null)

const estimatedFee = computed(() => {
  if (!activeModel.value || !draft.value) return 0
  return (Math.max(1, draft.value.duration_seconds) / 60) * activeModel.value.price_per_minute
})

function versionLabel(ver: AudioEnhancementVersion): string {
  if (ver.is_original) return tr('原视频')
  const idx = enhancedVersions.value.findIndex(item => item.video_id === ver.video_id)
  const base = enhancedVersions.value.length > 1 && idx >= 0
    ? tr('音频增强版 {p0}', { p0: idx + 1 })
    : tr('音频增强版')
  return ver.output_format ? `${base} (${ver.output_format.toUpperCase()})` : base
}

function stopPollTimer() {
  if (pollTimer) {
    clearInterval(pollTimer)
    pollTimer = undefined
  }
}

function syncPollTimer() {
  if (open.value && isEnhancing.value) {
    if (!pollTimer) {
      pollTimer = setInterval(() => {
        if (open.value && document.visibilityState !== 'hidden') {
          void fetchDraft(true)
        }
      }, 3000)
    }
  } else {
    stopPollTimer()
  }
}

async function fetchDraft(silent = false) {
  if (!silent) {
    loadingDraft.value = true
    loadError.value = ''
  }
  const prevCount = enhancedVersions.value.length
  const wasEnhancing = isEnhancing.value
  try {
    const res = await api.videoAudioEnhancementDraft(props.video.id)
    draft.value = res.data
    if (!silent) {
      const savedPrompt = typeof props.video.metadata?.audio_enhancement_prompt === 'string'
        ? props.video.metadata.audio_enhancement_prompt.trim()
        : ''
      promptText.value = savedPrompt || res.data.default_prompt
      selectedModelId.value = String(res.data.models[0]?.id || '')
      const activeVer = res.data.versions?.find(v => v.applied_to_scene) || res.data.versions?.at(-1)
      previewVideoId.value = activeVer?.video_id || props.video.id
    } else {
      const newEnhanced = (res.data.versions || []).filter(v => !v.is_original)
      if (newEnhanced.length > prevCount) {
        const newest = newEnhanced.at(-1)!
        previewVideoId.value = newest.video_id
        if (newest.prompt) promptText.value = newest.prompt
        emit('applied', newest.video_id)
        notice.success(tr('音频增强已完成，可试听对比或随时恢复原视频'))
      } else if (wasEnhancing && res.data.active_task?.stage === 'failed') {
        emit('applied', props.video.id)
      }
    }
  } catch (error) {
    if (!silent) {
      loadError.value = error instanceof Error ? error.message : tr('加载音频增强草稿失败')
    }
  } finally {
    if (!silent) loadingDraft.value = false
    syncPollTimer()
  }
}

async function show() {
  open.value = true
  await fetchDraft(false)
}

function resetToDefaultPrompt() {
  if (!draft.value) return
  promptText.value = draft.value.default_prompt
}

function insertVoiceTag(tag: string) {
  const el = textareaRef.value
  if (!el) {
    promptText.value = `${promptText.value}${promptText.value.endsWith(' ') ? '' : ' '}${tag}`
    return
  }
  const start = el.selectionStart ?? promptText.value.length
  const end = el.selectionEnd ?? promptText.value.length
  promptText.value = promptText.value.slice(0, start) + tag + promptText.value.slice(end)
  void nextTick(() => {
    el.focus()
    const cursor = start + tag.length
    el.setSelectionRange(cursor, cursor)
  })
}

async function selectVersion(ver: AudioEnhancementVersion) {
  if (!canWrite.value || switchingId.value !== null || ver.applied_to_scene) return
  switchingId.value = ver.video_id
  try {
    await api.selectCurrentVideo(ver.video_id)
    if (draft.value?.versions) {
      draft.value = {
        ...draft.value,
        current_scene_video_id: ver.video_id,
        versions: draft.value.versions.map(item => ({
          ...item,
          applied_to_scene: item.video_id === ver.video_id,
        })),
      }
    }
    previewVideoId.value = ver.video_id
    emit('applied', ver.video_id)
    notice.success(ver.is_original ? tr('已恢复使用原视频（音频增强版本仍保留在记录中）') : tr('已切换使用该音频增强版本'))
  } catch (error) {
    notice.error(error instanceof Error ? error.message : tr('切换视频版本失败'))
  } finally {
    switchingId.value = null
  }
}

async function downloadVersion(ver: AudioEnhancementVersion) {
  if (!ver.url) return
  try {
    const suffix = ver.is_original ? 'original' : 'audio-enhanced'
    await downloadFile(mediaUrl(ver.url), `video-${ver.video_id}-${suffix}.mp4`)
  } catch (error) {
    notice.error(error instanceof Error ? error.message : tr('视频下载失败'))
  }
}

async function removeVersion(ver: AudioEnhancementVersion) {
  if (!canWrite.value || ver.is_original || removingId.value !== null) return
  removingId.value = ver.video_id
  try {
    if (!await confirmVideoDeletion(versionLabel(ver))) return
    const wasApplied = ver.applied_to_scene
    await api.deleteVideo(ver.video_id)
    let fallbackId = props.video.id
    if (wasApplied && originalVersion.value) {
      await api.selectCurrentVideo(originalVersion.value.video_id)
      fallbackId = originalVersion.value.video_id
    }
    notice.success(tr('音频增强版本已删除'))
    await fetchDraft(true)
    if (previewVideoId.value === ver.video_id) {
      previewVideoId.value = currentAppliedVersion.value?.video_id || originalVersion.value?.video_id || 0
    }
    emit('applied', fallbackId)
  } catch (error) {
    notice.error(error instanceof Error ? error.message : tr('视频删除失败'))
  } finally {
    removingId.value = null
  }
}

async function submit() {
  if (submitting.value || isEnhancing.value || !promptText.value.trim() || !activeModel.value) return
  submitting.value = true
  try {
    const res = await api.submitVideoAudioEnhancement(props.video.id, {
      model_config_id: activeModel.value.id,
      prompt: promptText.value.trim(),
      output_format: outputFormat.value,
      sample_rate: outputFormat.value === 'ogg_opus' ? 48000 : 44100,
    })
    if (draft.value) {
      const state = res.data.metadata?.auto_audio_enhancement as { task_id?: string } | undefined
      draft.value = {
        ...draft.value,
        active_task: {
          task_id: state?.task_id || '',
          stage: 'enhancing',
          progress: 10,
        },
      }
    }
    notice.success(tr('已提交 SeedAudio-1.5 音频增强，原视频已保留，完成后可对比选择使用或恢复原视频'))
    emit('submitted', res.data)
    syncPollTimer()
  } catch (error) {
    notice.error(error instanceof Error ? error.message : tr('提交音频增强失败'))
  } finally {
    submitting.value = false
  }
}

watch([open, isEnhancing], () => {
  syncPollTimer()
})

watch(open, async value => {
  if (value) {
    previousFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null
    await nextTick()
    dialog.value?.querySelector<HTMLElement>('button, textarea')?.focus()
  } else {
    stopPollTimer()
    previousFocus?.focus()
    previousFocus = null
  }
})

function onKeydown(event: KeyboardEvent) {
  if (event.key === 'Escape' && !submitting.value) {
    event.preventDefault()
    open.value = false
  }
}

onBeforeUnmount(() => {
  stopPollTimer()
  previousFocus?.focus()
})
</script>

<template>
  <AppButton
    v-if="canWrite && video.status === 3 && video.url"
    class="video-audio-enhance-trigger nodrag nowheel"
    :class="{ 'is-enhanced': isAudioEnhanced }"
    variant="secondary"
    size="sm"
    :title="isEnhancing ? tr('点击查看音频增强进度与版本记录') : tr('基于分镜原始台词修复读错字、重配人声并保留原视频可切换')"
    @click.stop="show"
  >
    <Loader2 v-if="isEnhancing" :size="14" class="spin-icon" />
    <Volume2 v-else :size="14" />
    {{ isEnhancing ? tr('音频增强中') : tr('音频增强') }}
  </AppButton>

  <Teleport to="body">
    <div v-if="open" class="audio-enhance-backdrop" @click.self="!submitting && (open = false)">
      <section
        ref="dialog"
        class="audio-enhance-dialog nodrag nowheel"
        role="dialog"
        aria-modal="true"
        :aria-labelledby="titleId"
        @keydown="onKeydown"
      >
        <header class="dialog-header">
          <div class="dialog-title-group">
            <span class="dialog-badge"><Volume2 :size="16" /></span>
            <div>
              <h2 :id="titleId">
                {{ sceneSequence ? tr('分镜 {p0} · 音频质感与台词修复', { p0: sceneSequence }) : tr('音频质感与台词修复') }}
              </h2>
              <p>{{ tr('基于原始分镜台词直传重配（不走 ASR 识别），原视频保留，可随时试听对比并切换版本') }}</p>
            </div>
          </div>
          <AppButton variant="ghost" size="sm" icon-only :disabled="submitting" :aria-label="tr('关闭弹窗')" @click="open = false">
            <X :size="16" />
          </AppButton>
        </header>

        <div v-if="loadingDraft" class="dialog-state">
          <Loader2 :size="20" class="spin-icon" />
          <span>{{ tr('正在读取视频版本与分镜原始台词…') }}</span>
        </div>

        <div v-else-if="loadError" class="dialog-state is-error" role="alert">
          <p>{{ loadError }}</p>
          <AppButton variant="soft" size="sm" @click="fetchDraft(false)">{{ tr('重试') }}</AppButton>
        </div>

        <div v-else-if="draft" class="dialog-body">
          <div v-if="!models.length" class="dialog-warning" role="alert">
            {{ tr('当前尚未启用 SeedAudio-1.5 音频增强模型，请先在「模型配置」中同步平台模型或添加火山方舟 SeedAudio-1.5 配置。') }}
          </div>

          <div v-if="isEnhancing" class="task-status-banner is-running" role="status">
            <Loader2 :size="16" class="spin-icon" />
            <div>
              <strong>{{ tr('SeedAudio-1.5 音频质感增强中…') }}<span v-if="activeTask?.progress"> ({{ activeTask.progress }}%)</span></strong>
              <p>{{ tr('可关闭弹窗继续创作，也可以留在此处等待完成后直接试听对比；原视频继续保留。') }}</p>
            </div>
          </div>

          <div v-else-if="activeTask?.stage === 'failed' && activeTask.error" class="task-status-banner is-failed" role="alert">
            <TriangleAlert :size="16" />
            <div>
              <strong>{{ tr('上次音频增强未完成，原视频未受影响') }}</strong>
              <p>{{ activeTask.error }}</p>
            </div>
          </div>

          <div v-if="previewVersion?.url" class="audition-card">
            <div class="audition-toolbar">
              <div class="audition-tabs" role="tablist" :aria-label="tr('试听版本对比')">
                <button
                  v-for="ver in versions"
                  :key="ver.video_id"
                  type="button"
                  role="tab"
                  class="audition-tab"
                  :class="{ 'is-selected': previewVersion.video_id === ver.video_id }"
                  :aria-selected="previewVersion.video_id === ver.video_id"
                  @click="previewVideoId = ver.video_id"
                >
                  <Headphones :size="12" />
                  <span>{{ versionLabel(ver) }}</span>
                  <i v-if="ver.applied_to_scene" class="active-dot">{{ tr('当前使用') }}</i>
                </button>
              </div>
              <div class="audition-actions">
                <AppButton
                  v-if="canWrite && !previewVersion.applied_to_scene"
                  variant="soft"
                  size="xs"
                  :loading="switchingId === previewVersion.video_id"
                  @click="selectVersion(previewVersion)"
                >
                  <Check :size="12" />
                  {{ previewVersion.is_original ? tr('恢复原视频') : tr('使用此版本') }}
                </AppButton>
                <span v-else-if="previewVersion.applied_to_scene" class="applied-pill">
                  <CircleCheck :size="12" />
                  {{ tr('当前分镜生效中') }}
                </span>
                <AppButton
                  variant="ghost"
                  size="xs"
                  icon-only
                  :aria-label="tr('下载当前试听版本')"
                  :title="tr('下载当前试听版本')"
                  @click="downloadVersion(previewVersion)"
                >
                  <Download :size="14" />
                </AppButton>
              </div>
            </div>
            <div class="audition-stage">
              <video
                :key="`${previewVersion.video_id}-${previewVersion.url}`"
                class="audition-video"
                :src="mediaUrl(previewVersion.url)"
                :poster="previewVersion.poster_url ? mediaUrl(previewVersion.poster_url) : undefined"
                controls
                playsinline
                preload="metadata"
              />
            </div>
          </div>

          <details class="audio-version-history" :open="hasEnhancedVersion">
            <summary>
              <span><History :size="14" aria-hidden="true" />{{ tr('版本记录（可随时选择使用增强版或恢复原视频）') }}</span>
              <span>{{ tr('{p0} 个版本', { p0: versions.length }) }}<ChevronDown :size="14" aria-hidden="true" /></span>
            </summary>
            <div class="version-list">
              <div v-for="ver in versions" :key="ver.video_id" class="version-row" :class="{ 'is-applied': ver.applied_to_scene }">
                <div class="version-meta">
                  <strong>{{ versionLabel(ver) }}</strong>
                  <small>
                    {{ ver.applied_to_scene ? tr('当前使用') : ver.is_original ? tr('原片已保留') : tr('已完成') }}
                    <template v-if="!ver.is_original && typeof ver.actual_cost === 'number' && ver.actual_cost > 0">
                      · {{ money(ver.actual_cost) }}
                    </template>
                  </small>
                </div>
                <div class="version-actions">
                  <AppButton
                    v-if="previewVersion?.video_id !== ver.video_id"
                    variant="ghost"
                    size="xs"
                    @click="previewVideoId = ver.video_id"
                  >
                    {{ tr('试听') }}
                  </AppButton>
                  <AppButton
                    v-if="canWrite && !ver.is_original && !ver.applied_to_scene"
                    variant="soft"
                    size="xs"
                    :loading="switchingId === ver.video_id"
                    :disabled="switchingId !== null"
                    @click="selectVersion(ver)"
                  >
                    {{ tr('使用此版本') }}
                  </AppButton>
                  <AppButton
                    v-if="canWrite && ver.is_original && !ver.applied_to_scene"
                    variant="ghost"
                    size="xs"
                    :loading="switchingId === ver.video_id"
                    :disabled="switchingId !== null"
                    @click="selectVersion(ver)"
                  >
                    {{ tr('恢复原视频') }}
                  </AppButton>
                  <AppButton
                    v-if="ver.url"
                    variant="ghost"
                    size="xs"
                    icon-only
                    :aria-label="tr('下载{p0}', { p0: versionLabel(ver) })"
                    @click="downloadVersion(ver)"
                  >
                    <Download :size="13" />
                  </AppButton>
                  <AppButton
                    v-if="canWrite && !ver.is_original"
                    variant="ghost"
                    size="xs"
                    icon-only
                    :loading="removingId === ver.video_id"
                    :disabled="removingId !== null"
                    :aria-label="tr('删除{p0}', { p0: versionLabel(ver) })"
                    :title="tr('永久删除')"
                    @click="removeVersion(ver)"
                  >
                    <Trash2 :size="13" />
                  </AppButton>
                </div>
              </div>
            </div>
          </details>

          <div class="config-grid">
            <label class="field-block">
              <span>{{ tr('增强模型') }}</span>
              <AppSelect
                v-model="selectedModelId"
                :options="modelOptions"
                :disabled="!models.length || submitting || isEnhancing"
                :aria-label="tr('音频增强模型')"
                density="compact"
              />
            </label>

            <div class="field-block">
              <span>{{ tr('混流音轨格式') }}</span>
              <div class="format-pills" role="radiogroup" :aria-label="tr('混流音轨格式')">
                <button
                  v-for="fmt in (['wav', 'mp3', 'ogg_opus'] as const)"
                  :key="fmt"
                  type="button"
                  class="format-pill"
                  :class="{ 'is-active': outputFormat === fmt }"
                  :disabled="submitting || isEnhancing"
                  @click="outputFormat = fmt"
                >
                  {{ fmt === 'wav' ? 'WAV 无损' : fmt === 'mp3' ? 'MP3' : 'OGG' }}
                </button>
              </div>
            </div>
          </div>

          <div v-if="draft.voice_references.length" class="voice-chips-bar">
            <span class="voice-chips-label">{{ tr('已绑定角色音色（点击插入）：') }}</span>
            <button
              v-for="voice in draft.voice_references"
              :key="voice.tag"
              type="button"
              class="voice-chip"
              :disabled="submitting || isEnhancing"
              @click="insertVoiceTag(voice.tag)"
            >
              <strong>{{ voice.tag }}</strong>
              <span>{{ voice.subjects.length ? voice.subjects.join('、') : voice.nickname }}</span>
            </button>
          </div>

          <div class="prompt-editor-block">
            <div class="prompt-editor-header">
              <span>{{ tr('声音与台词指令（可直接修正读错的字词或增补动作音效）') }}</span>
              <button type="button" class="reset-link" :disabled="submitting || isEnhancing" @click="resetToDefaultPrompt">
                <RotateCcw :size="12" />
                {{ tr('恢复分镜默认转换稿') }}
              </button>
            </div>
            <textarea
              ref="textareaRef"
              v-model="promptText"
              class="sound-script-textarea"
              rows="5"
              maxlength="10000"
              :disabled="submitting || isEnhancing"
              :placeholder="tr('输入需要准确发声的台词与环境动作音效…')"
            />
          </div>

          <p class="replace-hint">
            <CircleCheck :size="13" aria-hidden="true" />
            <span>{{ tr('完成后将新增一条「音频增强版」并保留原视频；如果增强效果不满意，可随时在上方版本记录或视频下方版本栏一键切回原视频。') }}</span>
          </p>
        </div>

        <footer class="dialog-footer">
          <div class="cost-summary">
            <template v-if="activeModel && draft">
              <span>{{ tr('视频时长 {p0}s', { p0: draft.duration_seconds }) }}</span>
              <span>·</span>
              <strong>{{ tr('预计消耗 {p0}', { p0: money(estimatedFee) }) }}</strong>
              <small>（{{ tr('失败不扣费') }}）</small>
            </template>
          </div>
          <div class="footer-actions">
            <AppButton variant="soft" :disabled="submitting" @click="open = false">
              {{ isEnhancing ? tr('返回创作') : tr('关闭') }}
            </AppButton>
            <AppButton
              variant="primary"
              :loading="submitting || isEnhancing"
              :disabled="loadingDraft || isEnhancing || !models.length || !promptText.trim()"
              @click="submit"
            >
              <Sparkles v-if="!submitting && !isEnhancing" :size="14" />
              {{ submitting ? tr('提交中…') : isEnhancing ? tr('音频增强中…') : hasEnhancedVersion ? tr('重新生成增强版') : tr('开始音频增强') }}
            </AppButton>
          </div>
        </footer>
      </section>
    </div>
  </Teleport>
</template>

<style scoped>
.video-audio-enhance-trigger {
  color: var(--app-text-secondary);
  background: var(--app-surface-muted);
  box-shadow: inset 0 0 0 1px var(--app-border);
}

.video-audio-enhance-trigger.is-enhanced {
  color: var(--app-accent);
  background: var(--app-accent-soft);
}

.video-audio-enhance-trigger:hover:not(:disabled) {
  color: var(--app-accent);
  background: var(--app-accent-soft);
}

.video-audio-enhance-trigger:focus-visible {
  outline: 2px solid var(--app-accent);
  outline-offset: 2px;
}

.spin-icon {
  animation: audio-enhance-spin 0.9s linear infinite;
}

@keyframes audio-enhance-spin {
  to { transform: rotate(360deg); }
}

.audio-enhance-backdrop {
  position: fixed;
  inset: 0;
  z-index: 210;
  display: grid;
  place-items: center;
  padding: 20px;
  background: rgb(0 0 0 / 52%);
  backdrop-filter: blur(5px);
}

.audio-enhance-dialog {
  width: min(740px, 100%);
  max-height: 92dvh;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  border: 1px solid var(--app-border);
  border-radius: 18px;
  background: var(--app-surface);
  color: var(--app-text);
  box-shadow: 0 24px 80px rgb(0 0 0 / 28%);
}

.dialog-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  padding: 16px 20px 13px;
  border-bottom: 1px solid var(--app-border);
}

.dialog-title-group {
  display: flex;
  align-items: flex-start;
  gap: 12px;
}

.dialog-badge {
  display: grid;
  place-items: center;
  width: 36px;
  height: 36px;
  flex-shrink: 0;
  border-radius: 10px;
  color: var(--app-accent);
  background: var(--app-accent-soft);
}

.dialog-title-group h2 {
  margin: 0;
  font-size: 16px;
  font-weight: 650;
}

.dialog-title-group p {
  margin: 4px 0 0;
  color: var(--app-text-secondary);
  font-size: 12px;
  line-height: 1.45;
}

.dialog-state {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 10px;
  min-height: 180px;
  padding: 24px;
  color: var(--app-text-secondary);
  font-size: 13px;
}

.dialog-state.is-error {
  color: var(--creation-danger, #dc2626);
}

.dialog-body {
  overflow-y: auto;
  padding: 14px 20px 16px;
  display: grid;
  gap: 12px;
}

.dialog-warning {
  padding: 10px 12px;
  border-radius: 10px;
  border: 1px solid color-mix(in srgb, #f59e0b 40%, var(--app-border));
  background: color-mix(in srgb, #f59e0b 10%, var(--app-surface));
  color: var(--app-text);
  font-size: 12px;
  line-height: 1.5;
}

.task-status-banner {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 10px 12px;
  border-radius: 11px;
  font-size: 12px;
  line-height: 1.45;
}

.task-status-banner strong {
  display: block;
  font-size: 12.5px;
}

.task-status-banner p {
  margin: 2px 0 0;
  color: var(--app-text-secondary);
}

.task-status-banner.is-running {
  border: 1px solid color-mix(in srgb, var(--app-accent) 34%, var(--app-border));
  background: color-mix(in srgb, var(--app-accent) 8%, var(--app-surface));
}

.task-status-banner.is-running > svg {
  margin-top: 2px;
  flex-shrink: 0;
  color: var(--app-accent);
}

.task-status-banner.is-failed {
  border: 1px solid color-mix(in srgb, #dc2626 36%, var(--app-border));
  background: color-mix(in srgb, #dc2626 8%, var(--app-surface));
}

.task-status-banner.is-failed > svg {
  margin-top: 2px;
  flex-shrink: 0;
  color: #dc2626;
}

.audition-card {
  border: 1px solid var(--app-border);
  border-radius: 12px;
  overflow: hidden;
  background: var(--app-surface-muted);
}

.audition-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
  padding: 7px 10px;
  border-bottom: 1px solid var(--app-border);
  background: var(--app-surface);
}

.audition-tabs {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 5px;
}

.audition-tab {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  min-height: 28px;
  padding: 0 10px;
  border: 1px solid var(--app-border);
  border-radius: 8px;
  background: var(--app-surface-muted);
  color: var(--app-text-secondary);
  font-family: inherit;
  font-size: 11.5px;
  font-weight: 550;
  cursor: pointer;
  transition: border-color 0.15s ease, background-color 0.15s ease, color 0.15s ease;
}

.audition-tab:hover {
  color: var(--app-text);
  border-color: var(--app-accent);
}

.audition-tab.is-selected {
  color: var(--app-accent);
  border-color: var(--app-accent);
  background: var(--app-accent-soft);
  font-weight: 650;
}

.active-dot {
  padding: 1px 5px;
  border-radius: 999px;
  background: var(--app-accent);
  color: #fff;
  font-size: 9.5px;
  font-style: normal;
  font-weight: 600;
}

.audition-actions {
  display: flex;
  align-items: center;
  gap: 6px;
}

.applied-pill {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 4px 8px;
  border-radius: 7px;
  color: var(--app-accent);
  background: var(--app-accent-soft);
  font-size: 11px;
  font-weight: 600;
}

.audition-stage {
  display: grid;
  place-items: center;
  max-height: 210px;
  background: #14171f;
}

.audition-video {
  width: 100%;
  max-height: 210px;
  object-fit: contain;
  display: block;
}

.audio-version-history {
  border: 1px solid var(--app-border);
  border-radius: 11px;
  background: var(--app-surface-muted);
  overflow: hidden;
}

.audio-version-history > summary {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 9px 12px;
  color: var(--app-text-secondary);
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
  list-style: none;
  user-select: none;
}

.audio-version-history > summary::-webkit-details-marker {
  display: none;
}

.audio-version-history > summary > span {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.version-list {
  display: grid;
  border-top: 1px solid var(--app-border);
  background: var(--app-surface);
}

.version-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 8px 12px;
  border-bottom: 1px solid var(--app-border);
}

.version-row:last-child {
  border-bottom: 0;
}

.version-row.is-applied {
  background: color-mix(in srgb, var(--app-accent) 6%, var(--app-surface));
}

.version-meta {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.version-meta strong {
  font-size: 12px;
  color: var(--app-text);
}

.version-meta small {
  font-size: 11px;
  color: var(--app-text-secondary);
}

.version-row.is-applied .version-meta small {
  color: var(--app-accent);
  font-weight: 600;
}

.version-actions {
  display: flex;
  align-items: center;
  gap: 4px;
  flex-shrink: 0;
}

.config-grid {
  display: grid;
  grid-template-columns: minmax(0, 1.3fr) minmax(0, 1fr);
  gap: 12px;
}

.field-block {
  display: grid;
  gap: 6px;
}

.field-block > span {
  color: var(--app-text-secondary);
  font-size: 12px;
  font-weight: 500;
}

.format-pills {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 4px;
  padding: 3px;
  border-radius: 10px;
  background: var(--app-surface-muted);
  border: 1px solid var(--app-border);
}

.format-pill {
  min-height: 30px;
  border: 1px solid transparent;
  border-radius: 7px;
  background: transparent;
  color: var(--app-text-secondary);
  font-family: inherit;
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
}

.format-pill.is-active {
  color: var(--app-text);
  font-weight: 600;
  background: var(--app-surface);
  border-color: var(--app-border);
  box-shadow: 0 1px 4px rgb(0 0 0 / 8%);
}

.voice-chips-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}

.voice-chips-label {
  color: var(--app-text-secondary);
  font-size: 12px;
}

.voice-chip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 4px 10px;
  border: 1px solid var(--app-border);
  border-radius: 999px;
  background: var(--app-surface-muted);
  color: var(--app-text);
  font-family: inherit;
  font-size: 11px;
  cursor: pointer;
}

.voice-chip strong {
  color: var(--app-accent);
}

.voice-chip:hover:not(:disabled) {
  border-color: var(--app-accent);
  background: var(--app-accent-soft);
}

.prompt-editor-block {
  display: grid;
  gap: 6px;
}

.prompt-editor-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  color: var(--app-text-secondary);
  font-size: 12px;
  font-weight: 500;
}

.reset-link {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 2px 6px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: var(--app-accent);
  font-family: inherit;
  font-size: 11px;
  cursor: pointer;
}

.reset-link:hover:not(:disabled) {
  background: var(--app-accent-soft);
}

.sound-script-textarea {
  width: 100%;
  box-sizing: border-box;
  padding: 10px 12px;
  border: 1px solid var(--app-border);
  border-radius: 12px;
  background: var(--app-surface-muted);
  color: var(--app-text);
  font-family: inherit;
  font-size: 13px;
  line-height: 1.55;
  resize: vertical;
}

.sound-script-textarea:focus {
  outline: none;
  border-color: var(--app-accent);
  background: var(--app-surface);
  box-shadow: 0 0 0 2px color-mix(in srgb, var(--app-accent) 18%, transparent);
}

.replace-hint {
  display: flex;
  align-items: flex-start;
  gap: 7px;
  margin: 0;
  padding: 8px 11px;
  border-radius: 10px;
  background: var(--app-surface-muted);
  color: var(--app-text-secondary);
  font-size: 11px;
  line-height: 1.5;
}

.replace-hint > svg {
  margin-top: 2px;
  flex-shrink: 0;
  color: var(--app-accent);
}

.dialog-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 12px 20px;
  border-top: 1px solid var(--app-border);
  background: var(--app-surface-muted);
}

.cost-summary {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  color: var(--app-text-secondary);
  font-size: 12px;
}

.cost-summary strong {
  color: var(--app-text);
}

.cost-summary small {
  color: var(--app-text-muted);
  font-size: 11px;
}

.footer-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}

@media (max-width: 600px) {
  .audio-enhance-backdrop { padding: 10px; }
  .config-grid { grid-template-columns: 1fr; }
  .dialog-footer { flex-direction: column; align-items: stretch; }
  .footer-actions { justify-content: flex-end; }
}
</style>
