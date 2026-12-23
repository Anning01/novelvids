<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { ArrowUpRight, BookOpen, Clapperboard, Clock3, Coins, Download, Ellipsis, Film, Image, Layers, Sparkles, Trash2 } from 'lucide-vue-next'
import { mediaUrl } from '@/api'
import { fallbackImage } from '@/shared/mediaFallback'
import { tr } from '@/i18n'
import AppButton from '@/components/AppButton.vue'
import { formatCoverTitle } from '@/components/ProjectCover.vue'
import { money } from '@/features/billing/recordDisplay'
import {
  classifyAspectRatio,
  resolveProjectAspectMeta,
  resolveProjectCoverSources,
  resolveProjectSpecBadges,
  resolveProjectStateLabel,
  resolveSeriesStageSummary,
  resolveStageImageFitMode,
} from '@/features/projects/projectDisplay'
import { projectDate, projectKindLabel, projectNumber, projectRuntime, projectSourceLabel } from '@/shared/projectOverview'
import { projectEntryRoute, projectSource, readShortDramaSettings } from '@/shared/shortDramaProject'
import type { ProjectOverviewItem } from '@/types'

const props = defineProps<{
  project: ProjectOverviewItem
  editable: boolean
  active?: boolean
  exportOnly?: boolean
  deleting?: boolean
  exporting?: boolean
  cost?: number
  costState?: 'loading' | 'ready' | 'error' | 'pending'
  costHint?: string
}>()

const emit = defineEmits<{
  select: [project: ProjectOverviewItem, tab: 'shots' | 'finished']
  download: [project: ProjectOverviewItem]
  cancelDownload: [projectId: number]
  remove: [project: ProjectOverviewItem]
}>()

const EDITORIAL_TONES = ['indigo', 'violet', 'teal', 'rose', 'sky', 'amber'] as const

function pickEditorialTone(seed: number | string): typeof EDITORIAL_TONES[number] {
  const s = String(seed)
  let h = 0
  for (let i = 0; i < s.length; i++) h = (h * 31 + s.charCodeAt(i)) >>> 0
  return EDITORIAL_TONES[h % EDITORIAL_TONES.length]!
}

const menuOpen = ref(false)
const imageFailed = ref(false)
const loadedNaturalDims = ref<{ w: number; h: number } | null>(null)
const actions = ref<HTMLElement | null>(null)
const trigger = ref<InstanceType<typeof AppButton> | null>(null)
const exportButton = ref<HTMLButtonElement | null>(null)
const deleteButton = ref<HTMLButtonElement | null>(null)

const source = computed(() => projectSource(props.project))
const settings = computed(() => readShortDramaSettings(props.project))
const aspectMeta = computed(() => resolveProjectAspectMeta(props.project))
const formattedTitle = computed(() => formatCoverTitle(props.project.name, props.project.name))
const editorialTone = computed(() => {
  if (source.value === 'remake') return 'amber'
  if (source.value === 'clip') return 'teal'
  return pickEditorialTone(props.project.id ?? props.project.name)
})

const runtime = computed(() => projectRuntime(
  props.project.production.finished_seconds ?? 0,
  props.project.production.unknown_finished_duration_count ?? 0,
))
const coverSources = computed(() => resolveProjectCoverSources(props.project))

watch(() => coverSources.value.primary, () => {
  imageFailed.value = false
  loadedNaturalDims.value = null
})

const hasRealCover = computed(() => Boolean(coverSources.value.primary && !imageFailed.value))

const effectiveImageRatio = computed(() => {
  if (loadedNaturalDims.value) {
    return loadedNaturalDims.value.w / loadedNaturalDims.value.h
  }
  return aspectMeta.value.ratioValue
})

const effectiveImageRatioCss = computed(() => {
  if (loadedNaturalDims.value) {
    return `${loadedNaturalDims.value.w} / ${loadedNaturalDims.value.h}`
  }
  return aspectMeta.value.ratioCss
})

const imageFitMode = computed(() => resolveStageImageFitMode(effectiveImageRatio.value))

const displayGlyph = computed(() => {
  if (hasRealCover.value && loadedNaturalDims.value && !aspectMeta.value.standardKey) {
    return classifyAspectRatio(loadedNaturalDims.value.w, loadedNaturalDims.value.h)
  }
  return aspectMeta.value
})

const clipFormat = computed(() => props.project.clip?.kind && ({
  gif: tr('GIF 动图'),
  image: tr('图片'),
  video: tr('视频'),
})[props.project.clip.kind])

const specBadges = computed(() => resolveProjectSpecBadges(props.project))
const metadata = computed(() => {
  if (source.value === 'series') {
    return [projectKindLabel(props.project), specBadges.value].filter(Boolean).join(' · ')
  }
  if (source.value === 'remake') {
    const dur = props.project.remake?.source_duration_seconds
      ? `${props.project.remake.source_duration_seconds.toFixed(1)}s`
      : null
    return [specBadges.value, dur].filter(Boolean).join(' · ')
  }
  return [clipFormat.value || tr('独立生成'), specBadges.value].filter(Boolean).join(' · ')
})

const stateLabel = computed(() => resolveProjectStateLabel(props.project))
const seriesStageText = computed(() => resolveSeriesStageSummary(props.project))
const tags = computed(() => props.project.tags?.filter(Boolean) ?? [])
const visibleTags = computed(() => tags.value.slice(0, 2))
const hiddenTagCount = computed(() => Math.max(0, tags.value.length - visibleTags.value.length))

const remakeSourceRatio = computed(() => {
  const total = props.project.remake?.source_count ?? 0
  const done = props.project.remake?.analyzed_count ?? 0
  return total > 0 ? Math.min(100, Math.round((done / total) * 100)) : 0
})

const remakeShotRatio = computed(() => {
  const total = props.project.production.shot_count
  const done = props.project.production.completed_shot_count
  return total > 0 ? Math.min(100, Math.round((done / total) * 100)) : 0
})

function onStageImageLoad(event: Event) {
  const img = event.currentTarget as HTMLImageElement
  if (img.naturalWidth > 0 && img.naturalHeight > 0) {
    loadedNaturalDims.value = { w: img.naturalWidth, h: img.naturalHeight }
  }
}

function onStageImageError(event: Event) {
  const fallback = coverSources.value.fallback
  if (fallback && fallback !== coverSources.value.primary) {
    fallbackImage(event, mediaUrl(fallback))
    const img = event.currentTarget as HTMLImageElement
    if (!img.hidden) return
  }
  imageFailed.value = true
}

async function openMenu() {
  menuOpen.value = !menuOpen.value
  if (menuOpen.value) {
    await nextTick()
    exportButton.value?.focus()
  }
}

function closeMenu(restoreFocus = false) {
  menuOpen.value = false
  if (restoreFocus) (trigger.value?.$el as HTMLButtonElement | undefined)?.focus()
}

function outside(event: PointerEvent) {
  if (event.target instanceof Node && !actions.value?.contains(event.target)) closeMenu()
}

function moveFocus() {
  const target = document.activeElement === exportButton.value ? deleteButton.value : exportButton.value
  if (!target?.disabled) target?.focus()
}

function download() {
  closeMenu(true)
  emit('download', props.project)
}

function exportAction() {
  if (!props.exporting) {
    download()
    return
  }
  closeMenu(true)
  emit('cancelDownload', props.project.id)
}

function remove() {
  closeMenu(true)
  emit('remove', props.project)
}

function onPrimaryCardClick(event: MouseEvent) {
  if (props.exportOnly || source.value === 'clip') return
  if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || event.button !== 0) return
  event.preventDefault()
  emit('select', props.project, 'shots')
}

onMounted(() => document.addEventListener('pointerdown', outside))
onBeforeUnmount(() => document.removeEventListener('pointerdown', outside))
</script>

<template>
  <article
    class="project-overview-card"
    :class="{
      'is-active': active,
      'is-deleting': deleting,
      'is-clip': source === 'clip',
      'is-remake': source === 'remake',
      'is-series': source === 'series',
      [`is-${aspectMeta.orientation}`]: true,
    }"
    :aria-labelledby="`project-title-${project.id}`"
  >
    <component
      :is="exportOnly ? 'div' : source === 'clip' ? 'RouterLink' : 'a'"
      :to="!exportOnly && source === 'clip' ? projectEntryRoute(project) : undefined"
      :href="!exportOnly && source !== 'clip' ? `#/projects?project=${project.id}` : undefined"
      class="project-overview-card__link"
      :aria-expanded="!exportOnly && source !== 'clip' ? Boolean(active) : undefined"
      :aria-label="exportOnly ? undefined : tr('打开项目：{p0}', { p0: project.name })"
      :aria-describedby="`project-progress-${project.id} project-stats-${project.id}`"
      @click="onPrimaryCardClick"
    >
      <!-- Balanced 3:2 Multi-Aspect Gallery Stage (9:16, 3:4, 4:3, 16:9, 21:9) -->
      <div
        class="project-overview-card__stage"
        :class="[`is-${source}`, hasRealCover ? `fit-${imageFitMode}` : 'is-editorial']"
        :style="{ '--media-ratio': effectiveImageRatioCss }"
      >
        <!-- Case 1: Real Cover Image (Strictly project.cover or clip's own output) -->
        <template v-if="hasRealCover">
          <!-- Frosted-glass ambient wash only when portrait (9:16 / 3:4 / 1:1) or ultrawide (21:9) -->
          <div v-if="imageFitMode !== 'bleed'" class="stage-frosted-backdrop" aria-hidden="true">
            <img :src="mediaUrl(coverSources.primary!)" alt="" class="stage-frosted-backdrop__img" />
            <span class="stage-frosted-backdrop__veil" />
          </div>
          <div
            :class="[
              imageFitMode === 'bleed'
                ? 'stage-bleed-frame'
                : imageFitMode === 'letterbox'
                  ? 'stage-letterbox-frame'
                  : 'stage-poster-frame',
            ]"
          >
            <img
              :key="coverSources.primary!"
              :src="mediaUrl(coverSources.primary!)"
              alt=""
              class="project-overview-card__stage-img"
              loading="lazy"
              decoding="async"
              @load="onStageImageLoad"
              @error="onStageImageError"
            />
          </div>
        </template>

        <!-- Case 2: No Cover Image -> Cohesive Light/Dark Editorial Cover (Full-width, zero black phone dominoes!) -->
        <div
          v-else
          class="stage-editorial"
          :class="`tone-${editorialTone}`"
          aria-hidden="true"
        >
          <span class="stage-editorial__monogram">{{ formattedTitle.leadChar }}</span>
          <div class="stage-editorial__content">
            <strong class="stage-editorial__title">{{ formattedTitle.displayTitle }}</strong>
            <span v-if="source === 'remake'" class="stage-editorial__sub">
              {{ project.remake?.source_count ? tr('{p0} 部原片重制', { p0: project.remake.source_count }) : tr('视频拆解重制') }}
            </span>
            <span v-else-if="source === 'clip'" class="stage-editorial__sub">
              {{ clipFormat || tr('单次创作') }}
            </span>
            <span v-else-if="formattedTitle.subText" class="stage-editorial__sub">
              {{ formattedTitle.subText }}
            </span>
          </div>
          <!-- Subtle True-Proportion Canvas Ratio Watermark Frame (9:16 / 3:4 / 4:3 / 16:9 / 21:9) -->
          <div v-if="aspectMeta.ratioLabel" class="stage-editorial__ratio-chip">
            <i
              class="aspect-glyph"
              :style="{ width: `${displayGlyph.glyphWidth}px`, height: `${displayGlyph.glyphHeight}px` }"
            />
            <span>{{ aspectMeta.ratioLabel }}</span>
          </div>
        </div>

        <!-- Single Clean Source Pill + Portfolio Publication Badge on Stage Top-Left -->
        <div class="project-overview-card__stage-top">
          <span class="project-overview-card__source" :class="`is-${source}`">
            <Clapperboard v-if="source === 'series'" :size="12" aria-hidden="true" />
            <Film v-else-if="source === 'remake'" :size="12" aria-hidden="true" />
            <Sparkles v-else :size="12" aria-hidden="true" />
            {{ projectSourceLabel(source) }}
          </span>
          <span
            v-if="project.portfolio_status === 'public'"
            class="project-overview-card__pub is-public"
          >
            {{ project.portfolio_featured ? tr('★ 首页推荐') : tr('已公开') }}
          </span>
          <span
            v-else-if="project.portfolio_status === 'pending'"
            class="project-overview-card__pub is-pending"
          >
            {{ tr('待审核') }}
          </span>
        </div>
      </div>

      <!-- Unified Card Body -->
      <div class="project-overview-card__body">
        <div class="project-overview-card__heading">
          <div class="project-overview-card__title-row">
            <h2 :id="`project-title-${project.id}`" :title="project.name">{{ project.name }}</h2>
            <span class="project-overview-card__status" :class="`is-${project.production.state}`">
              <i class="status-dot" aria-hidden="true" />
              {{ stateLabel }}
            </span>
          </div>
          <div class="project-overview-card__subrow">
            <p class="project-overview-card__metadata" :title="metadata">
              <i
                v-if="aspectMeta.ratioLabel"
                class="aspect-glyph is-inline"
                :style="{ width: `${displayGlyph.glyphWidth}px`, height: `${displayGlyph.glyphHeight}px` }"
                aria-hidden="true"
              />
              <span>{{ metadata || projectSourceLabel(source) }}</span>
            </p>
            <div v-if="visibleTags.length" class="project-overview-card__tags" :title="tags.join(' · ')">
              <span v-for="tag in visibleTags" :key="tag" class="project-overview-card__tag">{{ tag }}</span>
              <span v-if="hiddenTagCount > 0" class="project-overview-card__tag is-more">+{{ hiddenTagCount }}</span>
            </div>
          </div>
        </div>

        <!-- Stage-Specific Creator Progress Panel -->
        <div
          v-if="source === 'series'"
          :id="`project-progress-${project.id}`"
          class="project-overview-card__panel"
          :title="tr('每集合成成功后计为完成，同一集的多个合成版本只统计一次。')"
        >
          <div class="project-overview-card__progress-heading">
            <span class="progress-stage-text">{{ seriesStageText }}</span>
            <strong :class="{ 'is-zero': !project.production.completed_episode_count }">
              {{ tr('已完成 {p0} 集', { p0: projectNumber(project.production.completed_episode_count) }) }}
            </strong>
          </div>
          <dl :id="`project-stats-${project.id}`" class="project-overview-card__stats">
            <div>
              <dt><BookOpen :size="12" aria-hidden="true" />{{ tr('章节数') }}</dt>
              <dd>{{ projectNumber(project.production.chapter_count) }}</dd>
            </div>
            <div :title="tr('当前绑定的图片、声音和视频，项目内按文件去重；已移除的素材不计入。')">
              <dt><Image :size="12" aria-hidden="true" />{{ tr('资产数') }}</dt>
              <dd>{{ projectNumber(project.production.asset_count) }}</dd>
            </div>
            <div :title="runtime.incomplete ? tr('另有 {p0} 个视频的实际时长待确认，未使用剧本预计时长。', { p0: project.production.unknown_finished_duration_count ?? 0 }) : tr('每集按最新成功合成版本的实际时长统计。')">
              <dt><Clock3 :size="12" aria-hidden="true" />{{ tr('成片时长') }}</dt>
              <dd :class="{ 'is-pending': runtime.incomplete && !runtime.unit, 'is-zero': !project.production.finished_seconds && !runtime.incomplete }">
                {{ runtime.value }}<small v-if="runtime.unit">{{ runtime.unit }}</small>
              </dd>
            </div>
          </dl>
        </div>

        <dl
          v-else-if="source === 'remake'"
          :id="`project-progress-${project.id}`"
          class="project-overview-card__panel remake-stages"
        >
          <div>
            <div class="remake-stages__row">
              <dt>{{ tr('原片拆解') }}</dt>
              <dd>{{ project.remake ? `${project.remake.analyzed_count} / ${project.remake.source_count}` : '—' }}</dd>
            </div>
            <span class="remake-stages__track" aria-hidden="true">
              <i :style="{ width: `${remakeSourceRatio}%` }" />
            </span>
          </div>
          <div>
            <div class="remake-stages__row">
              <dt>{{ tr('分镜视频') }}</dt>
              <dd>{{ project.production.completed_shot_count }} / {{ project.production.shot_count }}</dd>
            </div>
            <span class="remake-stages__track is-shot" aria-hidden="true">
              <i :style="{ width: `${remakeShotRatio}%` }" />
            </span>
          </div>
        </dl>

        <div
          v-else
          :id="`project-progress-${project.id}`"
          class="project-overview-card__panel clip-panel"
        >
          <div class="clip-panel__item">
            <span><Layers :size="12" aria-hidden="true" />{{ tr('生成载体') }}</span>
            <strong>{{ clipFormat || tr('单次创作') }}</strong>
          </div>
          <div class="clip-panel__item">
            <span><Sparkles :size="12" aria-hidden="true" />{{ tr('画质规格') }}</span>
            <strong>{{ project.clip?.resolution || settings.resolution?.toUpperCase() || settings.aspectRatio || '—' }}</strong>
          </div>
        </div>

        <!-- Unified Bottom Bar -->
        <div :id="source !== 'series' ? `project-stats-${project.id}` : undefined" class="project-overview-card__footer">
          <div class="project-overview-card__footer-left">
            <dl v-if="costState" class="project-overview-card__cost-wrap">
              <div
                class="project-overview-card__cost"
                :title="[costHint, tr('按成本页面的已入账费用汇总，包含历史生成及画质增强；未入账用量不计入。')].filter(Boolean).join(' ')"
                :aria-busy="costState === 'loading'"
              >
                <dt><Coins :size="12" aria-hidden="true" />{{ tr('已花费') }}</dt>
                <dd :class="{ 'is-pending': costState === 'loading' || costState === 'error' || (costState === 'pending' && !(cost ?? 0)) }">{{ (costState === 'ready' || (costState === 'pending' && (cost ?? 0) > 0)) ? money(cost ?? 0) : costState === 'loading' ? tr('正在读取…') : costState === 'pending' ? tr('待结算') : tr('读取失败') }}</dd>
              </div>
            </dl>
            <time
              class="project-overview-card__time"
              :datetime="project.production.latest_activity_at"
              :title="tr('最近更新：{p0}', { p0: project.production.latest_activity_at })"
            >{{ projectDate(project.production.latest_activity_at) }}</time>
          </div>
          <span v-if="!exportOnly && project.production.completed_episode_count" class="project-overview-card__finished-spacer" aria-hidden="true" />
        </div>
      </div>
    </component>

    <button
      v-if="!exportOnly && project.production.completed_episode_count"
      type="button"
      class="project-finished-link"
      data-test="project-finished-trigger"
      @click.stop="emit('select', project, 'finished')"
    >
      <span>{{ tr('查看成片') }}<template v-if="source === 'series'"> · {{ project.production.completed_episode_count }} {{ tr('集') }}</template></span>
      <ArrowUpRight :size="12" aria-hidden="true" />
    </button>

    <div v-if="editable && exportOnly" class="project-overview-card__export">
      <span v-if="exporting" role="status">{{ tr('正在导出') }}</span>
      <AppButton variant="secondary" size="sm" @click="exportAction">
        <Download v-if="!exporting" :size="14" aria-hidden="true" />
        {{ exporting ? tr('取消导出') : tr('导出作品') }}
      </AppButton>
    </div>

    <div
      v-if="editable && !exportOnly"
      ref="actions"
      class="project-overview-card__actions"
      :class="{ 'is-open': menuOpen }"
      @keydown.esc.stop.prevent="closeMenu(true)"
      @focusout="event => { if (!actions?.contains(event.relatedTarget as Node)) closeMenu() }"
    >
      <AppButton
        ref="trigger"
        variant="ghost"
        icon-only
        size="sm"
        :aria-label="tr('项目「{p0}」更多操作', { p0: project.name })"
        aria-haspopup="menu"
        :aria-expanded="menuOpen"
        :disabled="deleting"
        @click.stop="openMenu"
        @keydown.down.prevent="openMenu"
      >
        <Ellipsis :size="17" aria-hidden="true" />
      </AppButton>
      <span v-if="exporting" class="project-overview-card__export-status" role="status">{{ tr('正在导出') }}</span>
      <div
        v-if="menuOpen"
        class="project-overview-card__menu"
        role="menu"
        :aria-label="tr('项目操作')"
        @keydown.up.prevent="moveFocus"
        @keydown.down.prevent="moveFocus"
      >
        <button ref="exportButton" type="button" role="menuitem" @click.stop="exportAction">
          <Download :size="14" aria-hidden="true" />{{ exporting ? tr('取消导出') : tr('导出作品') }}
        </button>
        <button ref="deleteButton" class="remove-project" type="button" role="menuitem" :disabled="exporting" @click.stop="remove">
          <Trash2 :size="14" aria-hidden="true" />{{ tr('删除项目') }}
        </button>
      </div>
    </div>
  </article>
</template>

<style scoped>
.project-overview-card {
  position: relative;
  display: flex;
  flex-direction: column;
  height: 100%;
  min-width: 0;
  border: 1px solid var(--app-border);
  border-radius: 16px;
  color: var(--app-text);
  background: var(--app-surface);
  box-shadow: 0 2px 10px rgb(15 23 42 / 3%);
  transition:
    transform 200ms cubic-bezier(0.22, 1, 0.36, 1),
    border-color 180ms ease,
    box-shadow 200ms cubic-bezier(0.22, 1, 0.36, 1);
}

.project-overview-card.is-active {
  border-color: var(--app-accent);
  box-shadow: 0 0 0 2px color-mix(in srgb, var(--app-accent) 22%, transparent), 0 12px 28px rgb(15 23 42 / 10%);
}

.project-overview-card__pub {
  display: inline-flex;
  align-items: center;
  height: 22px;
  padding: 0 8px;
  border-radius: 999px;
  font-size: 10.5px;
  font-weight: 650;
  backdrop-filter: blur(8px);
}

.project-overview-card__pub.is-public {
  background: rgb(6 95 70 / 82%);
  color: #ecfdf5;
}

.project-overview-card__pub.is-pending {
  background: rgb(146 64 14 / 84%);
  color: #fffbeb;
}

.project-overview-card:hover,
.project-overview-card:focus-within {
  border-color: color-mix(in srgb, var(--app-accent) 32%, var(--app-border-strong));
  box-shadow: 0 12px 28px rgb(15 23 42 / 8%);
  transform: translateY(-2px);
}

.project-overview-card__link {
  display: flex;
  flex: 1 1 auto;
  min-width: 0;
  flex-direction: column;
  border-radius: inherit;
  color: inherit;
  text-decoration: none;
}

.project-overview-card__link:focus-visible {
  outline: 3px solid var(--app-accent);
  outline-offset: 2px;
}

/* Balanced 3:2 Multi-Aspect Gallery Stage */
.project-overview-card__stage {
  position: relative;
  isolation: isolate;
  contain: paint;
  display: grid;
  place-items: center;
  width: 100%;
  aspect-ratio: 3 / 2;
  overflow: hidden;
  border-radius: 15px 15px 0 0;
  background: var(--app-surface-muted);
  border-bottom: 1px solid var(--app-border);
}

.stage-bleed-frame {
  position: absolute;
  inset: 0;
}

.project-overview-card__stage-img {
  display: block;
  width: 100%;
  height: 100%;
  object-fit: cover;
  transition: transform 280ms cubic-bezier(0.22, 1, 0.36, 1);
}

.project-overview-card:hover .stage-bleed-frame .project-overview-card__stage-img {
  transform: scale(1.035);
}

/* Apple-Style Luminous Frosted-Glass Wash for 9:16, 3:4, 1:1 & 21:9 Real Covers */
.stage-frosted-backdrop {
  position: absolute;
  inset: 0;
  overflow: hidden;
  background: var(--app-surface-muted);
}

.stage-frosted-backdrop__img {
  width: 100%;
  height: 100%;
  object-fit: cover;
  filter: blur(26px) saturate(1.35) brightness(1.08);
  transform: scale(1.22);
  opacity: 0.72;
}

.stage-frosted-backdrop__veil {
  position: absolute;
  inset: 0;
  background: linear-gradient(
    180deg,
    color-mix(in srgb, var(--app-surface) 38%, transparent) 0%,
    color-mix(in srgb, var(--app-surface) 56%, transparent) 100%
  );
}

:root[data-app-theme='dark'] .stage-frosted-backdrop__img {
  filter: blur(26px) saturate(1.25) brightness(0.65);
  opacity: 0.8;
}

/* Portrait / Square Intact Frame (9:16, 3:4, 1:1) */
.stage-poster-frame {
  position: relative;
  z-index: 1;
  height: calc(100% - 14px);
  aspect-ratio: var(--media-ratio, 9 / 16);
  max-width: calc(100% - 24px);
  overflow: hidden;
  border-radius: 9px;
  box-shadow:
    0 10px 24px rgb(15 23 42 / 16%),
    0 0 0 1px rgb(255 255 255 / 48%);
  transition: transform 240ms cubic-bezier(0.22, 1, 0.36, 1);
}

/* Ultrawide Cinema Intact Frame (21:9) */
.stage-letterbox-frame {
  position: relative;
  z-index: 1;
  width: calc(100% - 18px);
  aspect-ratio: var(--media-ratio, 21 / 9);
  max-height: calc(100% - 20px);
  overflow: hidden;
  border-radius: 9px;
  box-shadow:
    0 10px 24px rgb(15 23 42 / 16%),
    0 0 0 1px rgb(255 255 255 / 48%);
  transition: transform 240ms cubic-bezier(0.22, 1, 0.36, 1);
}

:root[data-app-theme='dark'] .stage-poster-frame,
:root[data-app-theme='dark'] .stage-letterbox-frame {
  box-shadow:
    0 12px 26px rgb(0 0 0 / 38%),
    0 0 0 1px rgb(255 255 255 / 14%);
}

.project-overview-card:hover .stage-poster-frame,
.project-overview-card:hover .stage-letterbox-frame {
  transform: translateY(-2px) scale(1.018);
}

/* Cohesive Theme-Adaptive Editorial Default Cover (Light, Dark & System Dark via color-mix) */
.stage-editorial {
  --ed-accent: #5b5cf6;
  --ed-bg-start: color-mix(in srgb, var(--ed-accent) 9%, var(--app-surface));
  --ed-bg-end: color-mix(in srgb, var(--ed-accent) 17%, var(--app-surface-muted));
  --ed-glow: color-mix(in srgb, var(--ed-accent) 22%, transparent);
  --ed-ink: color-mix(in srgb, var(--ed-accent) 26%, var(--app-text));
  --ed-sub: color-mix(in srgb, var(--ed-accent) 20%, var(--app-text-secondary));
  position: absolute;
  inset: 0;
  display: flex;
  flex-direction: column;
  justify-content: flex-end;
  padding: 16px 16px 14px;
  overflow: hidden;
  background:
    radial-gradient(circle at 86% 18%, var(--ed-glow), transparent 56%),
    linear-gradient(135deg, var(--ed-bg-start) 0%, var(--ed-bg-end) 100%);
  color: var(--ed-ink);
}

.stage-editorial.tone-violet { --ed-accent: #8b5cf6; }
.stage-editorial.tone-teal { --ed-accent: #10b981; }
.stage-editorial.tone-amber { --ed-accent: #f59e0b; }
.stage-editorial.tone-rose { --ed-accent: #f43f5e; }
.stage-editorial.tone-sky { --ed-accent: #0ea5e9; }

.stage-editorial__monogram {
  position: absolute;
  right: 12px;
  top: 8px;
  font-size: 92px;
  font-weight: 850;
  line-height: 1;
  color: var(--ed-accent);
  opacity: 0.11;
  font-family: 'Songti SC', 'STSong', Georgia, serif;
  transform: rotate(-6deg);
  pointer-events: none;
  user-select: none;
}

.stage-editorial__content {
  position: relative;
  z-index: 1;
  display: grid;
  gap: 3px;
  max-width: calc(100% - 68px);
}

.stage-editorial__title {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 17px;
  font-weight: 760;
  letter-spacing: -0.015em;
  line-height: 1.28;
}

.stage-editorial__sub {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--ed-sub);
  font-size: 11.5px;
  font-weight: 560;
}

.stage-editorial__ratio-chip {
  position: absolute;
  right: 12px;
  bottom: 12px;
  z-index: 1;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 22px;
  padding: 0 7px;
  border-radius: 6px;
  color: var(--ed-sub);
  background: color-mix(in srgb, var(--app-surface) 66%, transparent);
  box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--ed-accent) 18%, transparent);
  backdrop-filter: blur(6px);
  font-size: 10.5px;
  font-weight: 660;
  font-variant-numeric: tabular-nums;
}

/* Proportional Mini Aspect-Ratio Frame Icon */
.aspect-glyph {
  display: inline-block;
  flex: 0 0 auto;
  box-sizing: border-box;
  border: 1.5px solid currentColor;
  border-radius: 2px;
  opacity: 0.85;
}

.aspect-glyph.is-inline {
  opacity: 0.72;
}

/* Single Floating Source Pill on Stage Top-Left */
.project-overview-card__stage-top {
  position: absolute;
  top: 10px;
  left: 10px;
  right: 46px;
  z-index: 2;
  display: flex;
  align-items: center;
  pointer-events: none;
}

.project-overview-card__source {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  height: 23px;
  padding: 0 8.5px;
  border-radius: 999px;
  color: var(--app-text);
  background: color-mix(in srgb, var(--app-surface) 84%, transparent);
  box-shadow:
    0 2px 8px rgb(15 23 42 / 8%),
    inset 0 0 0 1px color-mix(in srgb, var(--app-border-strong) 75%, transparent);
  backdrop-filter: blur(10px);
  font-size: 11px;
  font-weight: 650;
  line-height: 1;
}

.project-overview-card__source.is-series svg {
  color: var(--app-accent);
}

.project-overview-card__source.is-remake svg {
  color: var(--creation-warning);
}

.project-overview-card__source.is-clip svg {
  color: var(--creation-success);
}

/* Unified Body */
.project-overview-card__body {
  display: flex;
  flex: 1 1 auto;
  flex-direction: column;
  gap: 11px;
  padding: 13px 15px 13px;
  min-width: 0;
}

.project-overview-card__heading {
  display: grid;
  gap: 5px;
  min-width: 0;
}

.project-overview-card__title-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  min-width: 0;
}

.project-overview-card h2 {
  margin: 0;
  min-width: 0;
  flex: 1 1 auto;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 15px;
  font-weight: 680;
  line-height: 1.35;
  letter-spacing: -0.01em;
}

.project-overview-card__status {
  display: inline-flex;
  flex: 0 0 auto;
  align-items: center;
  gap: 4.5px;
  height: 21px;
  padding: 0 7px;
  border-radius: 999px;
  color: var(--app-text-secondary);
  background: var(--app-surface-muted);
  font-size: 10.5px;
  font-weight: 630;
  white-space: nowrap;
}

.project-overview-card__status.is-in_progress {
  color: var(--app-accent);
  background: var(--app-accent-soft);
}

.project-overview-card__status.is-ready {
  color: var(--creation-success);
  background: color-mix(in srgb, var(--creation-success) 12%, var(--app-surface));
}

.status-dot {
  width: 5.5px;
  height: 5.5px;
  border-radius: 999px;
  background: currentColor;
}

.project-overview-card__subrow {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  min-height: 20px;
  min-width: 0;
}

.project-overview-card__metadata {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  margin: 0;
  min-width: 0;
  flex: 1 1 auto;
  color: var(--app-text-secondary);
  font-size: 11.5px;
}

.project-overview-card__metadata > span {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.project-overview-card__tags {
  display: inline-flex;
  flex: 0 0 auto;
  align-items: center;
  gap: 4px;
}

.project-overview-card__tag {
  display: inline-flex;
  max-width: 68px;
  height: 19px;
  align-items: center;
  padding: 0 6px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  border-radius: 5px;
  color: var(--app-accent);
  background: var(--app-accent-soft);
  font-size: 10.5px;
  font-weight: 600;
}

.project-overview-card__tag.is-more {
  color: var(--app-text-secondary);
  background: var(--app-surface-muted);
}

/* Unified Middle Progress Panel */
.project-overview-card__panel {
  display: grid;
  gap: 9px;
  margin: 0;
  padding: 10px 11px;
  border-radius: 11px;
  border: 1px solid color-mix(in srgb, var(--app-border) 72%, transparent);
  background: var(--app-surface-muted);
}

.project-overview-card__progress-heading {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  font-size: 12px;
}

.progress-stage-text {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--app-text-secondary);
  font-size: 11.5px;
}

.project-overview-card__progress-heading strong {
  flex: 0 0 auto;
  color: var(--app-accent);
  font-size: 12px;
  font-weight: 680;
  font-variant-numeric: tabular-nums;
}

.project-overview-card__progress-heading strong.is-zero {
  color: var(--app-text-muted);
  font-weight: 560;
}

.project-overview-card__stats {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 8px;
  margin: 0;
  padding-top: 8px;
  border-top: 1px solid var(--app-border);
}

.project-overview-card__stats dt {
  display: flex;
  align-items: center;
  gap: 4px;
  color: var(--app-text-muted);
  font-size: 11px;
  line-height: 1.3;
}

.project-overview-card__stats dd {
  margin: 3px 0 0;
  color: var(--app-text);
  font-size: 14px;
  font-weight: 680;
  line-height: 1.25;
  font-variant-numeric: tabular-nums;
}

.project-overview-card__stats dd.is-zero {
  color: var(--app-text-muted);
  font-weight: 560;
}

.project-overview-card__stats dd.is-pending {
  font-size: 12px;
  font-weight: 560;
  color: var(--app-text-secondary);
}

.project-overview-card__stats small {
  margin-left: 2px;
  font-size: 10.5px;
  font-weight: 550;
  color: var(--app-text-secondary);
}

/* Remake Stages Panel */
.remake-stages {
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
  align-content: center;
  min-height: 76px;
}

.remake-stages__row {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 6px;
}

.remake-stages dt {
  color: var(--app-text-secondary);
  font-size: 11.5px;
}

.remake-stages dd {
  margin: 0;
  color: var(--app-text);
  font-size: 13.5px;
  font-weight: 680;
  font-variant-numeric: tabular-nums;
}

.remake-stages__track {
  display: block;
  width: 100%;
  height: 5px;
  margin-top: 8px;
  overflow: hidden;
  border-radius: 999px;
  background: color-mix(in srgb, var(--app-text) 10%, transparent);
}

.remake-stages__track i {
  display: block;
  height: 100%;
  border-radius: inherit;
  background: var(--creation-warning);
  transition: width 240ms ease;
}

.remake-stages__track.is-shot i {
  background: var(--app-accent);
}

/* Clip Panel */
.clip-panel {
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
  align-content: center;
  min-height: 76px;
}

.clip-panel__item {
  display: grid;
  gap: 4px;
}

.clip-panel__item span {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  color: var(--app-text-muted);
  font-size: 11px;
}

.clip-panel__item strong {
  color: var(--app-text);
  font-size: 13px;
  font-weight: 660;
}

/* Unified Footer */
.project-overview-card__footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-top: auto;
  padding-top: 9px;
  border-top: 1px solid var(--app-border);
  min-height: 31px;
}

.project-overview-card__footer-left {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
  min-width: 0;
}

.project-overview-card__cost-wrap {
  margin: 0;
}

.project-overview-card__cost {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 12px;
}

.project-overview-card__cost dt {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  color: var(--app-text-muted);
  font-size: 11.5px;
}

.project-overview-card__cost dd {
  margin: 0;
  color: var(--app-accent);
  font-weight: 680;
  font-variant-numeric: tabular-nums;
}

.project-overview-card__cost dd.is-pending {
  color: var(--app-text-secondary);
  font-weight: 560;
}

.project-overview-card__time {
  color: var(--app-text-muted);
  font-size: 11.5px;
  font-variant-numeric: tabular-nums;
}

.project-overview-card__finished-spacer {
  width: 92px;
  flex: 0 0 auto;
}

.project-finished-link {
  position: absolute;
  right: 14px;
  bottom: 11px;
  z-index: 2;
  display: inline-flex;
  align-items: center;
  gap: 3px;
  height: 24px;
  padding: 0 8px;
  border-radius: 7px;
  color: var(--creation-success);
  background: color-mix(in srgb, var(--creation-success) 12%, var(--app-surface));
  font-size: 11.5px;
  font-weight: 650;
  text-decoration: none;
  transition: background-color 150ms ease;
}

.project-finished-link:hover {
  background: color-mix(in srgb, var(--creation-success) 20%, var(--app-surface));
}

.project-overview-card__export {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 10px;
  padding: 0 15px 13px;
  color: var(--app-text-secondary);
  font-size: 12px;
}

/* Top-Right Floating Menu Trigger */
.project-overview-card__actions {
  position: absolute;
  top: 9px;
  right: 9px;
  z-index: 3;
}

.project-overview-card__actions > .app-button {
  width: 30px;
  min-height: 30px;
  border-radius: 9px;
  color: var(--app-text);
  background: color-mix(in srgb, var(--app-surface) 84%, transparent);
  box-shadow: 0 2px 8px rgb(15 23 42 / 8%), inset 0 0 0 1px color-mix(in srgb, var(--app-border-strong) 70%, transparent);
  backdrop-filter: blur(10px);
  opacity: 0;
  transition: opacity 150ms ease, background-color 150ms ease;
}

.project-overview-card__actions > .app-button:hover {
  background: var(--app-surface);
}

.project-overview-card:hover .project-overview-card__actions > .app-button,
.project-overview-card:focus-within .project-overview-card__actions > .app-button,
.project-overview-card__actions.is-open > .app-button {
  opacity: 1;
}

.project-overview-card__menu {
  position: absolute;
  top: 34px;
  right: 0;
  width: 144px;
  padding: 5px;
  border: 1px solid var(--app-border);
  border-radius: 11px;
  background: var(--app-surface);
  box-shadow: var(--app-shadow);
}

.project-overview-card__menu button {
  display: flex;
  width: 100%;
  min-height: 35px;
  align-items: center;
  gap: 8px;
  padding: 0 10px;
  border: 0;
  border-radius: 7px;
  color: var(--app-text);
  background: transparent;
  font: inherit;
  font-size: 12.5px;
  text-align: left;
  cursor: pointer;
}

.project-overview-card__export-status {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  clip-path: inset(50%);
  white-space: nowrap;
}

.project-overview-card__menu button:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}

.project-overview-card__menu .remove-project {
  color: var(--creation-danger);
}

.project-overview-card__menu button:hover,
.project-overview-card__menu button:focus-visible {
  outline: none;
  background: var(--app-surface-hover);
}

.is-deleting {
  opacity: 0.58;
  pointer-events: none;
}

@media (hover: none) {
  .project-overview-card__actions > .app-button {
    opacity: 1;
    min-height: 36px;
    width: 36px;
  }
}

@media (prefers-reduced-motion: reduce) {
  .project-overview-card,
  .project-overview-card__stage-img,
  .stage-poster-frame,
  .stage-letterbox-frame,
  .project-overview-card__actions > .app-button {
    transition: none;
  }
}
</style>
