<script setup lang="ts">
import { tr } from '@/i18n'

import { computed, defineAsyncComponent, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ArrowLeft, BookOpenText, Clapperboard, Film, Settings2, Video } from 'lucide-vue-next'
import AppButton from '@/components/AppButton.vue'
import AppThemeToggle from '@/components/AppThemeToggle.vue'
import FloatingCreationOrb from '@/features/creation-agent/FloatingCreationOrb.vue'
import { isAgentRunning, useCreationAgentStore } from '@/features/creation-agent/store'
import { useCreationAgentWorkspace, type AgentTargetOption } from '@/features/creation-agent/workspace'
import ShortDramaEpisodeRail from '@/components/ShortDramaEpisodeRail.vue'
import { api } from '@/api'
import type { Chapter, VisualStyleItem } from '@/types'
import type { AgentChange, AgentTarget } from '@/features/creation-agent/types'

const CreationAgentPanel = defineAsyncComponent(() => import('@/features/creation-agent/CreationAgentPanel.vue'))
const assistant = useCreationAgentWorkspace()
const agentStore = useCreationAgentStore()
const assistantOpen = computed({ get: () => assistant.isOpen, set: value => { assistant.isOpen = value } })
const assistantOrb = ref<InstanceType<typeof FloatingCreationOrb> | null>(null)
const reviewTarget = ref<HTMLElement | null>(null)

export type ShortDramaPhase = 'script' | 'settings' | 'storyboard' | 'video'

const props = withDefaults(defineProps<{
  projectId: number
  projectName: string
  aspectRatio: string
  resolution: string
  styleName: string
  activePhase: ShortDramaPhase
  showScriptPhase?: boolean
  chapters?: Chapter[]
  activeChapterId?: number
  showEpisodeRail?: boolean
  showProjectMeta?: boolean
  videoEnabled?: boolean
  immersive?: boolean
  agentTargets?: AgentTarget[]
  assistantBusy?: boolean
  assistantStatus?: string
}>(), {
  showScriptPhase: true,
  chapters: () => [],
  activeChapterId: 0,
  showEpisodeRail: true,
  showProjectMeta: true,
  videoEnabled: false,
  immersive: false,
  assistantBusy: false,
  assistantStatus: '',
})

const emit = defineEmits<{
  selectChapter: [chapter: Chapter]
  promptsChanged: [changes: AgentChange[]]
}>()

const route = useRoute()
const router = useRouter()
watch(() => props.projectId, id => assistant.enterProject(id), { immediate: true })
const activeChapter = computed(() => props.chapters.find(chapter => chapter.id === props.activeChapterId))
const visualStyles = ref<VisualStyleItem[]>([])
const displayedStyle = computed(() => visualStyles.value.find(style => style.key === props.styleName)?.label ?? props.styleName)
onMounted(async () => {
  try { visualStyles.value = (await api.visualStyles()).data }
  catch { /* Keep the project's saved style visible while settings are unavailable. */ }
})
const phases = computed(() => [
  ...(props.showScriptPhase ? [{ key: 'script' as const, get label() { return tr('剧本') }, icon: BookOpenText }] : []),
  { key: 'settings' as const, get label() { return tr('设定') }, icon: Settings2 },
  { key: 'storyboard' as const, get label() { return tr('分镜') }, icon: Clapperboard },
  { key: 'video' as const, get label() { return tr('视频') }, icon: Video, disabled: !props.videoEnabled },
])
const hasEpisodeRail = computed(() => props.showEpisodeRail && !props.immersive && props.activePhase !== 'script')

function phasePath(phase: ShortDramaPhase) {
  if (phase === 'script') return `/create/short-drama/agent/${props.projectId}`
  if (phase === 'settings') return `/create/short-drama/manual/${props.projectId}`
  if (phase === 'storyboard') return `/create/short-drama/storyboard/${props.projectId}`
  return `/create/short-drama/video/${props.projectId}`
}

function selectPhase(phase: ShortDramaPhase, disabled = false) {
  if (disabled || phase === props.activePhase) return
  const chapter = props.activeChapterId || Number(route.query.chapter)
  void router.push({
    path: phasePath(phase),
    query: chapter > 0 ? { chapter: String(chapter) } : undefined,
  })
}

const agentRunWorking = computed(() => {
  if (agentStore.projectId !== props.projectId) return false
  if (agentStore.busy || agentStore.submitting) return true
  const run = agentStore.currentRun
  return Boolean(run && (isAgentRunning(run.status) || run.production?.some(receipt => isAgentRunning(receipt.status))))
})

const hasPendingConfirmation = computed(() => Boolean(
  !props.assistantBusy
  && !agentRunWorking.value
  && agentStore.projectId === props.projectId
  && agentStore.currentRun?.status === 3
  && agentStore.currentRun.pending_production,
))

function activeOperationStatus(): string {
  const activeReceipt = agentStore.currentRun?.production?.find(receipt => isAgentRunning(receipt.status))
  const op = activeReceipt?.operation
  if (op === 'screenplay') return tr('正在生成剧本…')
  if (op === 'assets') return tr('正在提取资产…')
  if (op === 'storyboard') return tr('正在生成分镜…')
  if (op === 'story') return tr('正在理解故事')
  if (op === 'image') return tr('正在生成设定图…')
  if (op === 'storyboard_sheet' || op === 'storyboard_sheet_edit') return tr('正在生成故事版…')
  if (op === 'video') return tr('正在生成视频…')
  return agentStore.statusText || tr('创作助手正在工作…')
}

const isAssistantWorking = computed(() => Boolean(props.assistantBusy || agentRunWorking.value))
const liveAssistantStatus = computed(() => {
  if (props.assistantBusy) return props.assistantStatus || tr('创作助手正在工作…')
  if (agentRunWorking.value) return activeOperationStatus()
  if (hasPendingConfirmation.value) return tr('有待确认的生成方案')
  return ''
})

let backgroundPollTimer: ReturnType<typeof setInterval> | null = null
function syncBackgroundPoll() {
  const shouldPoll = !assistantOpen.value && agentRunWorking.value && props.projectId > 0
  if (shouldPoll && !backgroundPollTimer) {
    backgroundPollTimer = setInterval(() => {
      if (!document.hidden) void agentStore.refreshProduction()
    }, 3000)
  } else if (!shouldPoll && backgroundPollTimer) {
    clearInterval(backgroundPollTimer)
    backgroundPollTimer = null
  }
}
watch([assistantOpen, agentRunWorking, () => props.projectId], syncBackgroundPoll, { immediate: true })
onBeforeUnmount(() => {
  if (backgroundPollTimer) clearInterval(backgroundPollTimer)
})

async function closeAssistant() {
  assistantOpen.value = false
  await nextTick()
  assistantOrb.value?.focusTrigger()
}

function editWithAssistant(targets: AgentTargetOption[]) {
  assistant.editTargets(props.projectId, props.activeChapterId || Number(route.query.chapter) || 0, targets)
}
defineExpose({ editWithAssistant })
</script>

<template>
  <div
    class="short-drama-workspace-shell"
    :class="{ 'has-episode-rail': hasEpisodeRail, 'is-immersive': immersive, 'has-assistant': assistantOpen }"
  >
    <header class="short-drama-workspace-header">
      <div class="short-drama-project-identity">
        <AppButton
          class="short-drama-back"
          variant="ghost"
          size="sm"
          icon-only
          :aria-label="tr('返回项目')"
          :title="tr('返回项目')"
          @click="router.push('/projects')"
        >
          <ArrowLeft :size="18" />
        </AppButton>
        <div class="short-drama-project-copy">
          <div class="short-drama-project-name"><slot name="project-name"><strong>{{ projectName }}</strong></slot></div>
          <slot v-if="showProjectMeta" name="project-meta">
            <span class="short-drama-project-meta"><Film :size="13" />{{ aspectRatio }}<i />{{ resolution }}<i />{{ displayedStyle }}</span>
          </slot>
        </div>
      </div>

      <nav v-if="!immersive" class="short-drama-phase-nav" :aria-label="tr('短剧制作流程')">
        <template v-for="(phase, index) in phases" :key="phase.key">
          <span v-if="index" class="short-drama-phase-line" />
          <AppButton
            variant="ghost"
            size="sm"
            :active="activePhase === phase.key"
            :disabled="phase.disabled"
            :aria-current="activePhase === phase.key ? 'step' : undefined"
            @click="selectPhase(phase.key, phase.disabled)"
          >
            <component :is="phase.icon" :size="16" />{{ phase.label }}
          </AppButton>
        </template>
      </nav>

      <div class="short-drama-header-end"><slot name="header-end" />
        <AppThemeToggle placement="inline" />
      </div>
    </header>

    <ShortDramaEpisodeRail
      v-if="hasEpisodeRail"
      :chapters="chapters"
      :active-chapter-id="activeChapterId"
      @select="emit('selectChapter', $event)"
    />

    <div class="short-drama-workspace-content">
      <div class="short-drama-workspace-body"><slot :review-target="assistantOpen ? reviewTarget : null" /></div>
    </div>

    <FloatingCreationOrb
      v-if="projectId > 0"
      ref="assistantOrb"
      v-model:open="assistantOpen"
      :working="isAssistantWorking"
      :status-text="liveAssistantStatus"
      :badge-count="hasPendingConfirmation ? 1 : 0"
    >
      <CreationAgentPanel
        v-if="assistantOpen"
        floating
        :project-id="projectId"
        :chapter-id="activeChapterId || Number(route.query.chapter) || 0"
        :chapter-label="activeChapter ? tr('第 {p0} 章 · {p1}', { p0: activeChapter.number, p1: activeChapter.name }) : tr('当前项目')"
        :phase="activePhase"
        :selected-targets="agentTargets"
        :workflow="immersive"
        @close="closeAssistant"
        @changed="emit('promptsChanged', $event)"
        @review-target="reviewTarget = $event"
      />
    </FloatingCreationOrb>
  </div>
</template>

<style scoped>
.short-drama-header-end { color: var(--app-text); }
.short-drama-workspace-shell {
  --short-drama-header-height: 72px;
  --short-drama-assistant-width: clamp(320px, 30vw, 420px);
  min-width: 0;
  min-height: 100vh;
}

.short-drama-workspace-header {
  position: fixed;
  top: 0;
  right: 0;
  left: 0;
  z-index: 30;
  display: grid;
  min-height: var(--short-drama-header-height);
  grid-template-columns: minmax(0,1fr) auto minmax(0,1fr);
  align-items: center;
  padding: 8px 28px;
  color: var(--app-text);
  border-bottom: 1px solid var(--app-border);
  background: var(--app-surface-raised);
  box-shadow: 0 8px 28px rgb(36 40 60 / 4%);
  backdrop-filter: blur(16px);
}

.short-drama-project-identity { display: flex; min-width: 0; align-items: center; gap: 13px; }
.short-drama-back { color: var(--app-text-secondary); }
.short-drama-project-copy { display: grid; min-width: 0; gap: 3px; overflow: hidden; }
.short-drama-project-name { display: flex; min-width: 0; min-height: 24px; align-items: center; }
.short-drama-project-name :slotted(strong) { overflow: hidden; max-width: 360px; color: var(--app-text); font-size: 14px; text-overflow: ellipsis; white-space: nowrap; }
.short-drama-project-name > strong { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: 14px; }
.short-drama-project-meta { display: flex; align-items: center; gap: 7px; color: var(--app-text-muted); font-size: 11px; white-space: nowrap; }
.short-drama-project-meta i { width: 1px; height: 10px; background: var(--app-border-strong); }

.short-drama-phase-nav { grid-column: 2; display: flex; align-items: center; }
.short-drama-phase-line { width: 28px; height: 1px; background: var(--app-border); }
.short-drama-phase-nav :deep(.app-button) { width: 72px; min-height: 54px; flex-direction: column; gap: 4px; color: var(--app-text-muted); border: 1px solid transparent; border-radius: 17px; background: transparent; font-size: 11px; }
.short-drama-phase-nav :deep(.app-button:hover:not(:disabled)) { color: var(--app-text-secondary); background: var(--app-surface-hover); }
.short-drama-phase-nav :deep(.app-button.is-active) { color: var(--app-accent); background: var(--app-accent-soft); box-shadow: 0 8px 22px color-mix(in srgb, var(--app-accent) 12%, transparent); }
.short-drama-header-end { grid-column: 3; display: flex; min-width: 0; justify-self: end; align-items: center; gap: 6px; }

.short-drama-workspace-shell :deep(.episode-rail) { --short-drama-episode-rail-top: var(--short-drama-header-height); }
.short-drama-workspace-content { display: flex; align-items: flex-start; min-width: 0; padding-top: var(--short-drama-header-height); }
.short-drama-workspace-body { flex: 1 1 0; min-width: 0; min-height: calc(100vh - var(--short-drama-header-height)); container: creation-workspace / inline-size; }
.has-episode-rail .short-drama-workspace-content { margin-left: 48px; }

.is-immersive { height: 100vh; overflow: hidden; }
.is-immersive .short-drama-workspace-header { right: 0; min-height: 0; padding: 14px 18px; border: 0; pointer-events: none; background: transparent; box-shadow: none; backdrop-filter: none; }
.is-immersive .short-drama-project-identity { pointer-events: none; }
.is-immersive .short-drama-project-identity > *,.is-immersive .short-drama-header-end { pointer-events: auto; }
.is-immersive .short-drama-workspace-header { grid-template-columns: minmax(0, 1fr) auto; }
.is-immersive .short-drama-header-end { grid-column: 2; }
.is-immersive .short-drama-header-end > .app-button,
.is-immersive .short-drama-back { color: var(--app-text); background: var(--app-surface); box-shadow: inset 0 0 0 1px var(--app-border-strong); }
.is-immersive .short-drama-project-name :deep(.workbench-identity) {
  position: relative;
  inset: auto;
  max-width: 100%;
  min-width: 0;
  height: 38px;
  padding: 3px;
  border-color: var(--app-border-strong);
  background: var(--app-surface);
  box-shadow: none;
  backdrop-filter: none;
}
.is-immersive .short-drama-project-name :deep(.workbench-identity input) { color: var(--app-text); }
.is-immersive .short-drama-project-name :deep(.workbench-identity small) { color: var(--app-text-secondary); }
.is-immersive .short-drama-project-name :deep(.workbench-identity__trigger > span) { color: var(--app-accent); background: var(--app-accent-soft); }

.is-immersive .short-drama-workspace-content { height: 100vh; padding-top: 0; }
.is-immersive .short-drama-workspace-body { height: 100vh; min-height: 0; }


@media (max-width: 900px) {
  .short-drama-workspace-shell { --short-drama-header-height: 124px; }
  .short-drama-workspace-header { grid-template-columns: minmax(0,1fr) auto; grid-template-rows: auto auto; gap: 8px; padding: 10px 14px; }
  .short-drama-phase-nav { grid-column: 1 / -1; grid-row: 2; justify-content: center; }
  .short-drama-header-end { grid-column: 2; grid-row: 1; }
  .short-drama-phase-nav :deep(.app-button) { width: 60px; min-height: 46px; }
  .short-drama-phase-line { width: 14px; }
  .is-immersive { --short-drama-header-height: 0px; }
  .is-immersive .short-drama-workspace-header { display: grid; grid-template-columns: 1fr auto; grid-template-rows: auto; padding: 12px 14px; }
}

@media (max-width: 520px) {
  .short-drama-workspace-shell:not(.is-immersive) { --short-drama-header-height: 170px; }
  .short-drama-workspace-shell:not(.is-immersive) .short-drama-workspace-header { grid-template-rows: auto auto auto; }
  .short-drama-workspace-shell:not(.is-immersive) .short-drama-project-identity { grid-column: 1 / -1; grid-row: 1; }
  .short-drama-workspace-shell:not(.is-immersive) .short-drama-header-end { grid-column: 1 / -1; grid-row: 2; justify-self: center; }
  .short-drama-workspace-shell:not(.is-immersive) .short-drama-phase-nav { grid-row: 3; }
  .short-drama-phase-nav :deep(.app-button) { width: 52px; }
  .short-drama-phase-line { width: 7px; }
}
</style>
