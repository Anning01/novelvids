<script setup lang="ts">
import { tr } from '@/i18n'

import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  AlertTriangle,
  ArrowLeft,
  Check,
  Circle,
  Film,
  List,
  LoaderCircle,
  RefreshCw,
  RotateCcw,
  Sparkles,
  X,
} from 'lucide-vue-next'
import AppButton from '@/components/AppButton.vue'
import AppSelect from '@/components/AppSelect.vue'
import { api } from '@/api'
import { TaskStatusEnum, type RemakeCapabilities, type RemakeProgressSnapshot, type RemakeProgressSource } from '@/types'

const route = useRoute()
const router = useRouter()
const projectId = computed(() => Number(route.params.projectId))
const snapshot = ref<RemakeProgressSnapshot | null>(null)
const loading = ref(true)
const connectionState = ref<'connecting' | 'live' | 'reconnecting' | 'closed'>('connecting')
const errorMessage = ref('')
const retryingSourceIds = ref<Set<number>>(new Set())
const retryModels = ref<RemakeCapabilities['analysis_models']>([])
const retryModelChoices = ref<Record<string, string>>({})
const loadingRetryModels = ref(false)
const retryModelsError = ref('')
const retryModelOptions = computed(() => {
  let placeholder = tr('选择分析模型')
  if (loadingRetryModels.value) placeholder = tr('正在读取模型…')
  else if (!retryModelsError.value && !retryModels.value.length) placeholder = tr('暂无可用的视频拆解模型')
  return [{ value: '', label: placeholder }, ...retryModels.value.map(model => ({ value: String(model.id), label: model.name }))]
})

function retryModel(source: RemakeProgressSource) {
  const task = source.task
  if (!task) return ''
  const choice = retryModelChoices.value[task.id] ?? String(task.model_config_id ?? '')
  return retryModels.value.some(model => String(model.id) === choice) ? choice : ''
}

async function loadRetryModels() {
  loadingRetryModels.value = true
  retryModelsError.value = ''
  try {
    retryModels.value = (await api.remakeCapabilities(projectId.value)).data.analysis_models
  } catch (error) {
    retryModels.value = []
    retryModelsError.value = error instanceof Error ? error.message : tr('重制能力加载失败')
  } finally {
    loadingRetryModels.value = false
  }
}

watch(() => snapshot.value?.sources.some(source => source.task?.status === TaskStatusEnum.FAILED), failed => {
  if (failed) void loadRetryModels()
})

const detailsDialog = ref<HTMLDialogElement | null>(null)
const detailsSourceId = ref<number | null>(null)
const detailsSource = computed(() => snapshot.value?.sources.find(s => s.source_id === detailsSourceId.value))

async function openDetails(source: RemakeProgressSource) {
  detailsSourceId.value = source.source_id
  await nextTick()
  if (detailsSource.value?.task?.total_clips) detailsDialog.value?.showModal()
}

watch(() => detailsSource.value?.task?.total_clips, total => {
  if (!total && detailsDialog.value?.open) detailsDialog.value.close()
})
let pageAlive = true
let streamGeneration = 0
let streamController: AbortController | null = null
let redirecting = false

const stages = [
  { key: 'queued', get label() { return tr('进入拆解队列') }, get description() { return tr('后台任务已创建，可以安全离开页面。') }, threshold: 0 },
  { key: 'preparing', get label() { return tr('准备视频素材') }, get description() { return tr('校验并转换为模型可分析的视频。') }, threshold: 10 },
  { key: 'extracting_assets', get label() { return tr('识别全局设定') }, get description() { return tr('提取角色、场景与关键道具。') }, threshold: 20 },
  { key: 'detecting_scenes', get label() { return tr('检测并切分镜头') }, get description() { return tr('分析转场和镜头边界。') }, threshold: 42 },
  { key: 'generating_storyboards', get label() { return tr('生成专业分镜') }, get description() { return tr('逐镜头生成画面、动作与运镜描述。') }, threshold: 55 },
  { key: 'persisting', get label() { return tr('保存设定与分镜') }, get description() { return tr('写入项目资产和分镜工作区。') }, threshold: 88 },
  { key: 'completed', get label() { return tr('拆解完成') }, get description() { return tr('即将进入设定与分镜页面。') }, threshold: 100 },
] as const

const isCompleted = computed(() => snapshot.value?.aggregate_status === 'completed')
const hasFailures = computed(() => Boolean(snapshot.value?.source_summary.failed))
const knownShots = computed(() => {
  const sources = snapshot.value?.sources
  if (!sources?.length || !sources.every(s => s.task?.total_clips)) return null
  return { total: sources.reduce((n,s) => n + s.task!.total_clips!, 0),
           saved: sources.reduce((n,s) => n + (s.task?.completed_clips ?? 0), 0) }
})
const assetFailure = computed(() => snapshot.value?.terminal && snapshot.value.sources.length > 0
  && snapshot.value.sources.every(source => source.task?.failed_stage === 'extracting_assets'))
const savedScenes = computed(() => snapshot.value?.sources.reduce((n, s) => n + (s.saved_scene_count ?? 0), 0) ?? 0)
const stopped = computed(() => snapshot.value?.terminal && hasFailures.value)

const statusTitle = computed(() => {
  if (assetFailure.value) return tr('资产识别未完成')
  if (isCompleted.value) return tr('视频拆解完成')
  if (snapshot.value?.aggregate_status === 'failed') return tr('视频拆解失败')
  if (snapshot.value?.aggregate_status === 'partial_failed') return tr('部分剧集拆解失败')
  if (snapshot.value?.aggregate_status === 'queued') return tr('等待开始拆解')
  return tr('正在拆解视频')
})
const statusDescription = computed(() => {
  if (assetFailure.value && savedScenes.value) return tr('故事板已保存 {p0} 个分镜，可以直接查看。', {p0:savedScenes.value})
  if (assetFailure.value) return tr('重试可继续识别角色、场景和道具。')
  if (isCompleted.value) return tr('设定和分镜已经生成，正在为你打开创作页面。')
  if (snapshot.value?.sources.some(source => source.task?.awaiting_platform_result)) return tr('已完成分镜会保留，点击重试可继续未完成部分。')
  if (hasFailures.value) return tr('已完成的剧集会保留，可单独重试失败剧集。')
  return tr('AI 正在识别设定、切分镜头并生成分镜。关闭或离开本页面不会中断后台任务。')
})

function isTerminalTask(source: RemakeProgressSource) {
  return source.task && [TaskStatusEnum.COMPLETED, TaskStatusEnum.FAILED, TaskStatusEnum.CANCELLED].includes(source.task.status)
}

function sourceStatusLabel(source: RemakeProgressSource) {
  if (!source.task && source.media_status === 'completed') return tr('已完成')
  if (source.task?.failed_stage === 'extracting_assets') return tr('资产识别失败')
  const status = source.task?.status
  if (status === TaskStatusEnum.COMPLETED) return tr('已完成')
  if (status === TaskStatusEnum.FAILED || status === TaskStatusEnum.CANCELLED) return tr('拆解失败')
  if (status === TaskStatusEnum.PROCESSING) return stageLabel(source.task?.stage)
  return tr('队列中')
}

function shotStatus(source: RemakeProgressSource, index: number) {
  if (source.task?.status === TaskStatusEnum.COMPLETED) return tr('已确认')
  switch (source.task?.shot_states?.[index]) {
    case 'completed': return tr('已确认')
    case 'running': return tr('处理中')
    case 'waiting_capacity': return tr('等待模型名额')
    case 'boundary_pending': return tr('待衔接校对')
    case 'uncertain': return tr('待核对')
    case 'failed': return tr('失败')
    default: return tr('待处理')
  }
}

function stageLabel(stage?: string | null) {
  if (stage === 'assets_and_scenes') return tr('识别资产与切分镜头')
  if (stage === 'reviewing_continuity') return tr('待衔接校对')
  if (stage === 'waiting_capacity') return tr('等待模型名额')
  return stages.find(item => item.key === stage)?.label || tr('正在处理')
}

function stageState(key: string, threshold: number) {
  const sources = snapshot.value?.sources ?? []
  if (isCompleted.value) return 'completed'
  const next = stages[stages.findIndex(stage => stage.key === key) + 1]
  const states = sources.map(source => {
    const task = source.task
    if (task?.status === TaskStatusEnum.PROCESSING && (task.stage === key
      || (task.stage === 'reviewing_continuity' && key === 'generating_storyboards')
      || (task.stage === 'assets_and_scenes' && ['extracting_assets', 'detecting_scenes'].includes(key)))) return 'active'
    if (task?.failed_stage === 'extracting_assets') {
      if (key === 'extracting_assets') return 'failed'
      if (key === 'detecting_scenes') return task.total_clips || task.completed_clips ? 'completed' : 'pending'
      if (key === 'generating_storyboards') return task.total_clips && task.completed_clips === task.total_clips ? 'completed' : 'pending'
      return threshold < 20 ? 'completed' : 'pending'
    }
    if (isTerminalTask(source) && task?.status !== TaskStatusEnum.COMPLETED && (task?.progress ?? 0) >= threshold
      && (!next || (task?.progress ?? 0) < next.threshold)) return 'failed'
    if (source.media_status === 'completed' || (next && (task?.progress ?? 0) >= next.threshold)) return 'completed'
    return 'pending'
  })
  if (states.includes('failed')) return 'failed'
  if (states.includes('active')) return 'active'
  return states.length && states.every(state => state === 'completed') ? 'completed' : 'pending'
}

function applySnapshot(next: RemakeProgressSnapshot) {
  snapshot.value = next
  connectionState.value = next.terminal ? 'closed' : 'live'
  errorMessage.value = ''
  if (next.aggregate_status === 'completed') void enterWorkspace(next.entry_path)
}

async function enterWorkspace(path = snapshot.value?.entry_path) {
  if (!path || redirecting) return
  redirecting = true
  streamController?.abort()
  await router.replace(path)
}

function waitForReconnect(milliseconds: number) {
  return new Promise<void>(resolve => window.setTimeout(resolve, milliseconds))
}

function startStream() {
  const generation = ++streamGeneration
  streamController?.abort()
  const controller = new AbortController()
  streamController = controller
  void (async () => {
    let attempt = 0
    while (pageAlive && generation === streamGeneration && !snapshot.value?.terminal) {
      try {
        connectionState.value = attempt ? 'reconnecting' : 'connecting'
        await api.streamRemakeProjectProgress(projectId.value, applySnapshot, controller.signal)
        if (snapshot.value?.terminal || controller.signal.aborted) return
        throw new Error(tr('进度连接已断开'))
      } catch (error) {
        if (controller.signal.aborted || !pageAlive || generation !== streamGeneration) return
        attempt += 1
        connectionState.value = 'reconnecting'
        errorMessage.value = error instanceof Error ? error.message : tr('拆解进度连接中断')
        await waitForReconnect(Math.min(5000, 1000 * attempt))
      }
    }
  })()
}

async function loadProgress() {
  if (!Number.isFinite(projectId.value) || projectId.value <= 0) {
    errorMessage.value = tr('重制项目编号无效')
    loading.value = false
    return
  }
  loading.value = true
  try {
    applySnapshot((await api.remakeProjectProgress(projectId.value)).data)
    if (!snapshot.value?.terminal) startStream()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : tr('无法读取拆解进度')
  } finally {
    loading.value = false
  }
}

async function retrySource(source: RemakeProgressSource) {
  const model = retryModel(source)
  if (!model || loadingRetryModels.value || retryingSourceIds.value.has(source.source_id)) return
  const next = new Set(retryingSourceIds.value)
  next.add(source.source_id)
  retryingSourceIds.value = next
  errorMessage.value = ''
  try {
    await api.retryRemakeSource(projectId.value, source.source_id, Number(model))
    applySnapshot((await api.remakeProjectProgress(projectId.value)).data)
    startStream()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : tr('重试失败')
  } finally {
    const remaining = new Set(retryingSourceIds.value)
    remaining.delete(source.source_id)
    retryingSourceIds.value = remaining
  }
}

onMounted(loadProgress)
onBeforeUnmount(() => {
  pageAlive = false
  streamGeneration += 1
  streamController?.abort()
})
</script>

<template>
  <main class="remake-progress-page">
    <header class="progress-header">
      <AppButton type="button" variant="ghost" size="sm" icon-only :aria-label="tr('返回项目列表')" @click="router.push('/projects')"><ArrowLeft :size="18" /></AppButton>
      <div>
        <small>{{ tr('重制工坊') }}</small>
        <strong>{{ snapshot?.name || tr('重制拆解') }}</strong>
      </div>
      <span v-if="!snapshot?.terminal" class="background-badge"><span />{{ tr('后台持续运行') }}</span>
    </header>

    <section v-if="loading" class="progress-loading" role="status" aria-live="polite">
      <LoaderCircle :size="30" />
      <strong>{{ tr('正在连接拆解任务…') }}</strong>
      <p>{{ tr('正在读取后台保存的最新进度。') }}</p>
    </section>

    <section v-else-if="!snapshot" class="progress-loading is-error" role="alert">
      <AlertTriangle :size="30" />
      <strong>{{ tr('暂时无法读取拆解进度') }}</strong>
      <p>{{ errorMessage }}</p>
      <AppButton type="button" variant="primary" size="sm" @click="loadProgress"><RefreshCw :size="15" />{{ tr('重新连接') }}</AppButton>
    </section>

    <div v-else class="progress-content">
      <section class="progress-hero" role="status" aria-live="polite">
        <div class="hero-icon" :class="{ 'is-complete': isCompleted, 'is-failed': snapshot.terminal && hasFailures }">
          <Check v-if="isCompleted" :size="28" />
          <AlertTriangle v-else-if="snapshot.terminal && hasFailures" :size="28" />
          <Sparkles v-else :size="28" />
        </div>
        <div class="hero-copy">
          <small v-if="connectionState === 'reconnecting'">{{ tr('正在重新连接实时进度') }}</small>
          <h1>{{ statusTitle }}</h1>
          <p>{{ statusDescription }}</p>
          <p v-if="knownShots && !assetFailure">{{ tr('已生成 {p0}/{p1} 个分镜', {p0:knownShots.saved,p1:knownShots.total}) }}</p>
        </div>
        <div v-if="!stopped" class="overall-progress" :aria-label="tr('总体进度 {p0}%', { p0: snapshot.overall_progress })">
          <strong>{{ snapshot.overall_progress }}<small>%</small></strong>
          <span>{{ tr('总体进度') }}</span>
        </div>
        <progress v-if="!stopped" class="progress-track" :value="snapshot.overall_progress" max="100" :aria-label="tr('总体进度')" />
        <p v-if="connectionState === 'reconnecting'" class="connection-message"><RefreshCw :size="13" />{{ tr('实时连接中断，正在自动重连；后台任务不受影响。') }}</p>
      </section>

      <section class="progress-grid">
        <article class="episodes-card">
          <header><div><h2>{{ tr('剧集进度') }}</h2></div></header>
          <p v-if="errorMessage" class="retry-error" role="alert">{{ errorMessage }}</p>
          <div v-if="retryModelsError" class="retry-error" role="alert">
            {{ retryModelsError }}
            <AppButton type="button" variant="ghost" size="xs" @click="loadRetryModels">{{ tr('重新加载') }}</AppButton>
          </div>
          <p class="episode-counts" role="status">{{ tr('排队 {p0} · 处理中 {p1} · 已完成 {p2} · 异常 {p3}', { p0: snapshot.source_summary.queued, p1: snapshot.source_summary.processing, p2: snapshot.source_summary.completed, p3: snapshot.source_summary.failed }) }}</p>
          <div class="episode-list">
            <section v-for="source in snapshot.sources" :key="source.source_id" class="episode-item" :class="{ 'is-failed': source.task?.status === TaskStatusEnum.FAILED || source.task?.status === TaskStatusEnum.CANCELLED }">
              <span class="episode-icon"><Film :size="17" /></span>
              <div class="episode-copy">
                <strong>{{ tr('第') }} {{ source.episode_number }} {{ tr('集') }}</strong>
                <p>{{ source.original_filename }}</p>
                <div v-if="source.task?.total_clips" class="shot-summary">
                  <small>{{ tr('已生成 {p0}/{p1} 个分镜', {p0:source.task.completed_clips || 0,p1:source.task.total_clips}) }}</small>
                  <AppButton variant="ghost" size="xs" class="details-trigger" aria-haspopup="dialog"
                    @click="openDetails(source)"><List :size="14" aria-hidden="true" />{{ tr('镜头明细') }}</AppButton>
                </div>
                <progress v-if="!isTerminalTask(source)" :value="source.task?.progress ?? (source.media_status === 'completed' ? 100 : 0)" max="100" :aria-label="tr('拆解进度')" />
              </div>
              <div class="episode-state">
                <strong v-if="!isTerminalTask(source)">{{ source.task?.progress ?? (source.media_status === 'completed' ? 100 : 0) }}%</strong>
                <span>{{ sourceStatusLabel(source) }}</span>
              </div>
              <div v-if="source.media_status === 'completed' || isTerminalTask(source)" class="episode-actions">
                <RouterLink v-if="source.media_status === 'completed' || source.saved_scene_count"
                  class="storyboard-link" :to="{ name: 'short-drama-storyboard', params: { projectId }, query: { chapter: source.chapter_id } }">{{ tr('查看分镜') }}</RouterLink>
                <div v-if="source.task?.status === TaskStatusEnum.FAILED" class="episode-retry">
                  <span :id="`retry-model-${source.source_id}`" class="retry-model-label">{{ tr('视频拆解模型') }}</span>
                  <AppSelect density="compact" class="retry-model" :ariaLabel="tr('视频拆解模型')" :ariaLabelledby="`retry-model-${source.source_id}`"
                    :model-value="retryModel(source)" :options="retryModelOptions" :disabled="!retryModels.length || loadingRetryModels || retryingSourceIds.has(source.source_id)"
                    @update:model-value="retryModelChoices[source.task.id] = $event" />
                  <AppButton type="button" variant="soft" size="xs" :disabled="!retryModel(source) || loadingRetryModels"
                    :loading="retryingSourceIds.has(source.source_id)" @click="retrySource(source)"><RotateCcw :size="13" />{{ source.task?.failed_stage === 'extracting_assets' && source.task.total_clips && source.task.completed_clips === source.task.total_clips
                    ? tr('重试资产识别') : source.task?.retryable_clips ? tr('重试未完成片段（{p0}）', {p0:source.task.retryable_clips}) : tr('重试') }}</AppButton>
                </div>
              </div>
              <p v-if="source.task?.error_message" class="episode-error">{{ source.task.error_message }}</p>
            </section>
          </div>
        </article>

        <article class="pipeline-card">
          <header><div><h2>{{ tr('拆解过程') }}</h2></div><span>{{ snapshot.source_summary.completed }}/{{ snapshot.source_summary.total }} {{ tr('集完成') }}</span></header>
          <ol class="pipeline-list">
            <li v-for="stage in stages" :key="stage.key" :class="`is-${stageState(stage.key, stage.threshold)}`">
              <span class="stage-marker">
                <Check v-if="stageState(stage.key, stage.threshold) === 'completed'" :size="14" />
                <AlertTriangle v-else-if="stageState(stage.key, stage.threshold) === 'failed'" :size="14" />
                <LoaderCircle v-else-if="stageState(stage.key, stage.threshold) === 'active'" :size="15" />
                <Circle v-else :size="10" />
              </span>
              <div><strong>{{ stage.label }}</strong><p>{{ stage.description }}</p></div>
            </li>
          </ol>
        </article>
      </section>

      <footer class="progress-footer">
        <p><strong>{{ tr('可以放心离开') }}</strong><span>{{ tr('任务状态和结果保存在后台，稍后从项目列表回来会继续显示最新进度。') }}</span></p>
        <AppButton v-if="isCompleted" type="button" variant="primary" size="lg" @click="enterWorkspace()">{{ tr('进入设定与分镜') }}</AppButton>
        <AppButton v-else type="button" variant="secondary" size="lg" @click="router.push('/projects')">{{ tr('返回项目列表') }}</AppButton>
      </footer>
    </div>
    <dialog ref="detailsDialog" class="shot-dialog" aria-labelledby="shot-dialog-title" @close="detailsSourceId = null">
      <template v-if="detailsSource?.task?.total_clips">
        <header>
          <div>
            <h2 id="shot-dialog-title">{{ tr('第') }} {{ detailsSource.episode_number }} {{ tr('集') }} · {{ tr('镜头明细') }}</h2>
            <p>{{ tr('已生成 {p0}/{p1} 个分镜', {p0:detailsSource.task.completed_clips ?? 0,p1:detailsSource.task.total_clips}) }}</p>
          </div>
          <AppButton variant="ghost" size="sm" icon-only autofocus :aria-label="tr('关闭')" @click="detailsDialog?.close()"><X :size="18" /></AppButton>
        </header>
        <ol class="shot-list" tabindex="0" :aria-label="tr('镜头明细')">
          <li v-for="i in detailsSource.task.total_clips" :key="i"
            :data-state="detailsSource.task.status === TaskStatusEnum.COMPLETED ? 'completed' : detailsSource.task.shot_states?.[i]">
            <span>{{ tr('镜头 {p0}', {p0:i}) }}</span>
            <strong>{{ shotStatus(detailsSource, i) }}</strong>
          </li>
        </ol>
      </template>
    </dialog>
  </main>
</template>

<style scoped>
.episode-actions { grid-column: 1 / -1; display: flex; align-items: center; justify-content: flex-end; flex-wrap: wrap; gap: 12px; }
.episode-retry { display: flex; align-items: center; justify-content: flex-end; flex-wrap: wrap; gap: 6px 8px; max-width: 100%; }
.retry-model-label { color: var(--app-text-secondary); font-size: 12px; }
.retry-model { min-width: 0; max-width: 100%; }
.storyboard-link { color: var(--app-accent); font-size: 13px; font-weight: 600; text-underline-offset: 3px; }
.storyboard-link:hover { text-decoration: underline; }
.storyboard-link:focus-visible { outline: 2px solid var(--app-accent); outline-offset: 3px; }

progress.progress-track,.episode-copy progress { display: block; width: 100%; accent-color: var(--app-accent); border: 0; }
.episode-copy progress { height: 5px; margin-top: 5px; }
.episode-counts { color: var(--app-text-secondary); font-size: 12px; }
.shot-summary { display: flex; align-items: center; flex-wrap: wrap; gap: 2px 8px; }
.shot-summary .details-trigger { color: var(--app-accent); }
.shot-dialog {
  box-sizing: border-box; width: min(560px, calc(100% - 28px)); max-height: 80vh; max-height: 80dvh;
  margin: auto; padding: 0; border: 1px solid var(--app-border); border-radius: 16px;
  color: var(--app-text); background: var(--app-surface); box-shadow: var(--app-shadow);
}
.shot-dialog[open] { display: flex; flex-direction: column; overflow: hidden; }
.shot-dialog:modal, .shot-list { overscroll-behavior: contain; }
.shot-dialog::backdrop { background: rgb(20 24 36 / 45%); overflow: hidden; overscroll-behavior: contain; }
.shot-dialog header { display: flex; flex: none; justify-content: space-between; align-items: center; padding: 16px 20px; border-bottom: 1px solid var(--app-border); }
.shot-dialog h2 { margin: 0; font-size: 17px; }
.shot-dialog p { margin: 4px 0 0; font-size: 12px; color: var(--app-text-secondary); }
.shot-list { display: grid; grid-template-columns: repeat(auto-fit,minmax(min(100%, 170px),1fr)); gap: 0 20px; overflow-y: auto; margin: 0; padding: 6px 20px 16px; list-style: none; }
.shot-list li { display: flex; justify-content: space-between; align-items: baseline; gap: 8px; padding: 10px 0; border-bottom: 1px solid var(--app-border); font-size: 13px; font-variant-numeric: tabular-nums; }
.shot-list strong { color: var(--app-text-secondary); font-size: 12px; font-weight: 500; }
.shot-list [data-state="completed"] strong { color: var(--creation-success); }
.shot-list [data-state="running"] strong { color: var(--app-accent); }
.shot-list :is([data-state="failed"],[data-state="uncertain"]) strong { color: var(--creation-danger); }
.shot-list:focus-visible { outline: 2px solid var(--app-accent); outline-offset: -3px; }

.pipeline-list li.is-failed .stage-marker { color: var(--creation-danger); background: var(--app-surface); }
.retry-error { margin: 0 0 12px; padding: 10px 12px; border: 1px solid var(--app-border); border-radius: 8px; color: var(--creation-danger); background: var(--app-surface); font-size: 12px; line-height: 1.5; overflow-wrap: anywhere; }
.remake-progress-page { height: 100vh; min-height: 100vh; overflow-x: hidden; overflow-y: auto; overscroll-behavior: contain; color: var(--app-text); background: radial-gradient(circle at 50% -10%, var(--app-accent-soft) 0, transparent 36%), var(--app-canvas); }
.progress-header { display: grid; min-height: 70px; grid-template-columns: 40px minmax(0,1fr) auto; align-items: center; gap: 12px; padding: 0 30px; border-bottom: 1px solid var(--app-border); background: var(--app-surface-raised); backdrop-filter: blur(16px); }
.progress-header > div { display: grid; gap: 2px; }.progress-header small, .pipeline-card header small, .episodes-card header small { color: var(--app-accent); font-size: 8px; font-weight: 750; letter-spacing: .15em; }.progress-header strong { font-size: 13px; }
.background-badge { display: inline-flex; align-items: center; gap: 7px; padding: 7px 10px; border-radius: 999px; color: var(--creation-success); background: color-mix(in srgb, var(--creation-success) 10%, var(--app-surface)); font-size: 10px; }.background-badge > span { width: 7px; height: 7px; border-radius: 50%; background: var(--creation-success); box-shadow: 0 0 0 4px color-mix(in srgb, var(--creation-success) 12%, transparent); }
.progress-loading { display: grid; min-height: calc(100vh - 70px); place-items: center; align-content: center; gap: 10px; padding: 24px; text-align: center; }.progress-loading > svg { color: var(--app-accent); animation: spin 1s linear infinite; }.progress-loading strong { font-size: 16px; }.progress-loading p { margin: 0; color: var(--app-text-secondary); font-size: 11px; }.progress-loading.is-error > svg { color: var(--creation-danger); animation: none; }
.progress-content { display: grid; width: min(1040px, calc(100% - 40px)); gap: 18px; margin: 0 auto; padding: 48px 0 56px; }
.progress-hero { display: grid; grid-template-columns: 58px minmax(0,1fr) auto; align-items: center; gap: 16px; padding: 26px; border: 1px solid var(--app-border); border-radius: 20px; background: var(--app-surface); box-shadow: var(--app-shadow); }
.hero-icon { display: grid; width: 58px; height: 58px; place-items: center; border-radius: 17px; color: var(--app-accent); background: var(--app-accent-soft); }.hero-icon > svg { animation: pulse 1.8s ease-in-out infinite; }.hero-icon.is-complete { color: var(--creation-success); background: color-mix(in srgb, var(--creation-success) 10%, var(--app-surface)); }.hero-icon.is-complete > svg, .hero-icon.is-failed > svg { animation: none; }.hero-icon.is-failed { color: var(--creation-danger); background: color-mix(in srgb, var(--creation-danger) 8%, var(--app-surface)); }
.hero-copy { min-width: 0; }.hero-copy small { color: var(--app-accent); font-size: 8px; font-weight: 750; letter-spacing: .14em; }.hero-copy h1 { margin: 5px 0 7px; font-size: clamp(21px,3vw,30px); letter-spacing: -.035em; }.hero-copy p { max-width: 650px; margin: 0; color: var(--app-text-secondary); font-size: 11px; line-height: 1.7; }
.overall-progress { display: grid; justify-items: end; }.overall-progress strong { color: var(--app-accent); font-size: 31px; line-height: 1; }.overall-progress strong small { font-size: 13px; }.overall-progress > span { margin-top: 5px; color: var(--app-text-secondary); font-size: 9px; }.progress-track { height: 7px; grid-column: 1 / -1; overflow: hidden; border-radius: 999px; background: var(--app-fill-subtle); }.progress-track span { display: block; height: 100%; border-radius: inherit; background: linear-gradient(90deg,var(--app-accent),#9b82ff); transition: width .45s ease; }
.connection-message { display: inline-flex; grid-column: 1 / -1; align-items: center; gap: 6px; margin: 0; color: var(--creation-warning); font-size: 9px; }.connection-message svg { animation: spin 1s linear infinite; }
.progress-grid { display: grid; grid-template-columns: minmax(0,1fr) minmax(360px,.85fr); gap: 18px; }.pipeline-card, .episodes-card { padding: 22px; border: 1px solid var(--app-border); border-radius: 17px; background: var(--app-surface); box-shadow: var(--app-shadow); }.pipeline-card > header, .episodes-card > header { display: flex; align-items: flex-start; justify-content: space-between; margin-bottom: 18px; }.pipeline-card h2, .episodes-card h2 { margin: 3px 0 0; font-size: 15px; }.pipeline-card header > span { color: var(--app-text-secondary); font-size: 9px; }
.pipeline-list { display: grid; gap: 0; margin: 0; padding: 0; list-style: none; }.pipeline-list li { position: relative; display: grid; min-height: 61px; grid-template-columns: 28px minmax(0,1fr); gap: 10px; color: var(--app-text-secondary); }.pipeline-list li:not(:last-child)::after { position: absolute; top: 28px; bottom: 0; left: 13px; width: 1px; background: var(--app-border); content: ''; }.stage-marker { z-index: 1; display: grid; width: 28px; height: 28px; place-items: center; border-radius: 50%; color: var(--app-text-secondary); background: var(--app-surface-muted); }.pipeline-list strong { display: block; padding-top: 2px; font-size: 11px; }.pipeline-list p { margin: 4px 0 0; font-size: 9px; line-height: 1.45; }.pipeline-list li.is-completed { color: var(--app-text-secondary); }.pipeline-list li.is-completed .stage-marker { color: var(--app-surface); background: var(--creation-success); }.pipeline-list li.is-completed:not(:last-child)::after { background: color-mix(in srgb, var(--creation-success) 50%, var(--app-surface)); }.pipeline-list li.is-active { color: var(--app-accent); }.pipeline-list li.is-active .stage-marker { color: var(--app-accent); background: var(--app-accent-soft); box-shadow: 0 0 0 5px var(--app-accent-soft); }.pipeline-list li.is-active .stage-marker svg { animation: spin 1s linear infinite; }
.episode-list { display: grid; max-height: 410px; gap: 9px; overflow: auto; }.episode-item { display: grid; grid-template-columns: 36px minmax(0,1fr) auto; align-items: center; gap: 10px; padding: 11px; border: 1px solid var(--app-border); border-radius: 11px; background: var(--app-surface-muted); }.episode-item.is-failed { border-color: color-mix(in srgb, var(--creation-danger) 30%, var(--app-surface)); background: color-mix(in srgb, var(--creation-danger) 8%, var(--app-surface)); }.episode-icon { display: grid; width: 36px; height: 36px; place-items: center; border-radius: 10px; color: var(--app-accent); background: var(--app-accent-soft); }.episode-copy { min-width: 0; }.episode-copy > strong { font-size: 10px; }.episode-copy > p { overflow: hidden; margin: 3px 0 7px; color: var(--app-text-secondary); font-size: 8px; text-overflow: ellipsis; white-space: nowrap; }.episode-state { display: grid; justify-items: end; gap: 3px; }.episode-state strong { color: var(--app-accent); font-size: 11px; }.episode-state span { color: var(--app-text-secondary); font-size: 8px; white-space: nowrap; }.episode-item > button { grid-column: 2 / -1; justify-self: end; }.episode-error { grid-column: 1 / -1; margin: 0; color: var(--creation-danger); font-size: 12px; line-height: 1.45; }
.progress-footer { display: flex; align-items: center; justify-content: space-between; gap: 20px; padding: 17px 20px; border: 1px solid var(--app-border); border-radius: 15px; background: var(--app-surface-raised); }.progress-footer p { display: grid; gap: 4px; margin: 0; }.progress-footer strong { font-size: 10px; }.progress-footer span { color: var(--app-text-secondary); font-size: 9px; }
@keyframes spin { to { transform: rotate(360deg); } } @keyframes pulse { 50% { transform: scale(1.08); opacity: .72; } }
@media (max-width: 800px) { .progress-grid { grid-template-columns: 1fr; }.progress-content { padding-top: 26px; }.progress-header { padding: 0 16px; } }
@media (max-width: 560px) { .background-badge { display: none; }.progress-header { grid-template-columns: 40px 1fr; }.progress-content { width: min(100% - 24px,1040px); }.progress-hero { grid-template-columns: 48px minmax(0,1fr); padding: 19px; }.hero-icon { width: 48px; height: 48px; }.overall-progress { grid-column: 1 / -1; grid-template-columns: auto auto; align-items: end; justify-content: space-between; }.progress-footer { align-items: stretch; flex-direction: column; }.progress-footer button { width: 100%; }.pipeline-card, .episodes-card { padding: 17px; } }
@media (prefers-reduced-motion: reduce) { *, *::before, *::after { scroll-behavior: auto !important; animation-duration: .01ms !important; transition-duration: .01ms !important; } }
/* Give the current episode work priority, including on a narrow screen. */
.episode-copy > strong { font-size: 13px; }
.episode-copy > p,.episode-state > span { font-size: 11px; }
.episode-copy small { font-size: 12px; }
.episode-counts { font-variant-numeric: tabular-nums; }
.progress-track,.episode-copy progress { appearance: none; overflow: hidden; border-radius: 8px; background: var(--app-fill-subtle); }
progress::-webkit-progress-bar { border-radius: inherit; background: var(--app-fill-subtle); }
progress::-webkit-progress-value { border-radius: inherit; background: var(--app-accent); }
progress::-moz-progress-bar { border-radius: inherit; background: var(--app-accent); }
@media (max-width: 560px) {
  .episode-list { max-height: none; }
  .episode-item { grid-template-columns: minmax(0,1fr) auto; }
  .episode-icon { display: none; }
}
</style>
