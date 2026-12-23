<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { Clock3, LoaderCircle, RefreshCw } from 'lucide-vue-next'
import { dateLocale, tr } from '@/i18n'
import { TaskStatusEnum, type Video, type VideoGenerationModel } from '@/types'
import AppButton from '@/components/AppButton.vue'
import VideoTaskIdentity from '@/components/VideoTaskIdentity.vue'

const props = defineProps<{ video?: Video; models?: VideoGenerationModel[]; syncDelayed?: boolean; retrying?: boolean }>()
const emit = defineEmits<{ retry: [] }>()
const now = ref(Date.now())
const submittedLocallyAt = Date.now()
const active = computed(() => !props.video || [TaskStatusEnum.PENDING, TaskStatusEnum.PROCESSING, TaskStatusEnum.QUEUED].includes(props.video.status))
let timer: ReturnType<typeof setInterval> | undefined
watch(active, running => {
  clearInterval(timer)
  now.value = Date.now()
  if (running) timer = setInterval(() => { now.value = Date.now() }, 1000)
}, { immediate: true })
onBeforeUnmount(() => clearInterval(timer))
const elapsedSeconds = computed(() => {
  const start = props.video ? Date.parse(props.video.created_at) : submittedLocallyAt
  return Number.isFinite(start) ? Math.max(0, Math.floor((now.value - start) / 1000)) : null
})
const elapsed = computed(() => {
  const seconds = elapsedSeconds.value
  if (seconds === null) return tr('正在同步计时信息')
  return seconds < 60 ? tr('{p0} 秒', { p0: seconds })
    : tr('{p0} 分 {p1} 秒', { p0: Math.floor(seconds / 60), p1: seconds % 60 })
})
const queued = computed(() => props.video && [TaskStatusEnum.PENDING, TaskStatusEnum.QUEUED].includes(props.video.status))
const syncing = computed(() => props.video?.metadata?.cloud_generation_status === 'completed')
const checking = computed(() => props.video?.metadata?.sync_state === 'checking')
const progressPercent = computed<number | null>(() => {
  if (syncing.value) return 100
  const direct = props.video?.progress
  const fromMeta = props.video?.metadata?.progress
  const raw = typeof direct === 'number' && Number.isFinite(direct)
    ? direct
    : (typeof fromMeta === 'number' && Number.isFinite(fromMeta) ? fromMeta : null)
  if (raw === null) return null
  return Math.max(0, Math.min(100, Math.round(raw)))
})
const title = computed(() => syncing.value ? tr('云端已生成，正在同步')
  : checking.value ? tr('正在核对原任务') : props.syncDelayed ? tr('视频状态暂未同步')
  : !props.video ? tr('正在提交生成请求') : queued.value ? tr('排队等待生成') : tr('视频生成中'))
</script>

<template>
  <div class="video-generation-progress">
    <div class="video-generation-progress__icon" aria-hidden="true"><RefreshCw v-if="syncDelayed" :size="26" /><LoaderCircle v-else :size="28" /></div>
    <strong class="video-generation-progress__title" role="status">{{ title }}</strong>
    <div v-if="progressPercent !== null" class="video-generation-progress__meter">
      <div class="video-generation-progress__meter-head">
        <span>{{ tr('生成进度') }}</span>
        <b>{{ progressPercent }}%</b>
      </div>
      <div
        class="video-generation-progress__bar"
        role="progressbar"
        :aria-label="tr('生成进度')"
        aria-valuemin="0"
        aria-valuemax="100"
        :aria-valuenow="progressPercent"
      >
        <i :style="{ width: `${progressPercent}%` }" />
      </div>
    </div>
    <div class="video-generation-progress__timer">
      <span><Clock3 :size="14" aria-hidden="true" />{{ tr('已用时') }}</span>
      <time v-if="elapsedSeconds !== null" :datetime="`PT${elapsedSeconds}S`">{{ elapsed }}</time>
      <span v-else class="video-generation-progress__unknown">{{ elapsed }}</span>
    </div>
    <p>{{ syncing ? tr('正在保存原视频，不会重新生成') : checking ? tr('提交结果待确认，请勿重复生成') : syncDelayed ? tr('可刷新视频状态，不必重新生成') : video ? tr('从提交起计时，完成后将在这里自动播放') : tr('正在保存任务，请稍候') }}</p>
    <p v-if="video?.metadata?.recovery_deadline_at">{{ tr('自动恢复截止') }}：<time :datetime="String(video.metadata.recovery_deadline_at)">{{ new Date(String(video.metadata.recovery_deadline_at)).toLocaleString(dateLocale) }}</time></p>
    <VideoTaskIdentity :video="video" :models="models" />
    <AppButton v-if="syncing && active" type="button" size="sm" variant="soft" :loading="retrying" :disabled="retrying" @click="emit('retry')">{{ tr('重试同步') }}</AppButton>
  </div>
</template>

<style scoped>
.video-generation-progress { width: 100%; height: 100%; min-height: 240px; padding: 32px 24px; box-sizing: border-box; display: flex; flex-direction: column; justify-content: center; align-items: center; gap: 16px; text-align: center; color: var(--app-text); background: var(--app-surface-muted); }
.video-generation-progress__icon { display: grid; place-items: center; width: 58px; height: 58px; border-radius: 18px; color: var(--app-accent); background: var(--app-accent-soft); }
.video-generation-progress__icon .lucide-loader-circle { animation: progress-spin 1.2s linear infinite; }
.video-generation-progress__title { font-size: 16px; font-weight: 600; line-height: 1.5; }
.video-generation-progress__meter { display: grid; gap: 7px; width: min(230px, 100%); }
.video-generation-progress__meter-head { display: flex; align-items: center; justify-content: space-between; font-size: 12px; color: var(--app-text-secondary); font-variant-numeric: tabular-nums; }
.video-generation-progress__meter-head b { color: var(--app-accent); font-size: 13px; font-weight: 650; }
.video-generation-progress__bar { width: 100%; height: 7px; overflow: hidden; border-radius: 999px; background: color-mix(in srgb, var(--app-border-strong) 55%, var(--app-surface)); }
.video-generation-progress__bar > i { display: block; height: 100%; border-radius: inherit; background: linear-gradient(90deg, #8b5cf6, #6366f1); transition: width 0.42s cubic-bezier(0.22, 1, 0.36, 1); }
.video-generation-progress__timer { display: grid; justify-items: center; gap: 8px; padding: 18px 28px; min-width: 190px; border: 1px solid var(--app-border); border-radius: 14px; background: var(--app-surface); }
.video-generation-progress__timer > span:first-child { display: flex; align-items: center; gap: 6px; font-size: 12px; color: var(--app-text-secondary); }
.video-generation-progress__timer time { font-size: clamp(22px, 2.5vw, 30px); font-weight: 600; font-variant-numeric: tabular-nums; line-height: 1.4; }
.video-generation-progress__unknown { font-size: 13px; color: var(--app-text-secondary); }
.video-generation-progress p { max-width: 280px; margin: 0; color: var(--app-text-secondary); font-size: 12px; line-height: 1.7; }
@keyframes progress-spin { to { transform: rotate(360deg); } }
@media (prefers-reduced-motion: reduce) { .video-generation-progress__icon .lucide-loader-circle { animation: none; } }
</style>
