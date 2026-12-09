<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import {
  Clock,
  Eraser,
  MousePointer2,
  Pause,
  Play,
  Plus,
  RotateCcw,
  ScanSearch,
  Shield,
  SkipBack,
  SkipForward,
  Sparkles,
  Trash2,
} from 'lucide-vue-next'
import AppButton from '@/components/AppButton.vue'
import { tr } from '@/i18n'
import type { ErasureKind, ErasureMode, ErasureParams, ErasureRegionRole } from '@/types'
import {
  MAX_REGIONS_PER_ROLE,
  boxFromPoints,
  buildErasureParams,
  clampNormalizedBox,
  formatMsShort,
  isRegionActiveAtTime,
  presetsForKind,
  resizeBoxByHandle,
  type EditorRegion,
  type NormalizedBox,
  type RegionHandle,
  type RegionPreset,
} from './erasureRegions'

const props = defineProps<{
  kind: ErasureKind
  videoUrl: string
  width: number
  height: number
  durationSeconds: number
  modelValue: ErasureParams
}>()

const emit = defineEmits<{
  'update:modelValue': [value: ErasureParams]
}>()

type BrushTool = 'select' | ErasureRegionRole

const HANDLES: RegionHandle[] = ['nw', 'n', 'ne', 'e', 'se', 's', 'sw', 'w']

const videoRef = ref<HTMLVideoElement | null>(null)
const overlayRef = ref<HTMLDivElement | null>(null)

const mode = ref<ErasureMode>(props.modelValue.mode ?? 'auto')
const activeBrush = ref<BrushTool>(mode.value === 'regions' ? 'regions' : 'protect_regions')
const regions = ref<EditorRegion[]>([])
const selectedId = ref<string | null>(null)

const isPlaying = ref(false)
const currentTimeMs = ref(0)

const draftBox = ref<(NormalizedBox & { role: ErasureRegionRole }) | null>(null)

interface PointerSession {
  kind: 'draw' | 'edit'
  role: ErasureRegionRole
  regionId?: string
  handle?: RegionHandle
  origin?: NormalizedBox
  startX: number
  startY: number
  moved: boolean
}

let pointerSession: PointerSession | null = null
let regionCounter = 0

const durationMs = computed(() => Math.max(100, Math.round((props.durationSeconds || 1) * 1000)))
const presets = computed(() => presetsForKind(props.kind))
const selectedRegion = computed(() => regions.value.find(item => item.id === selectedId.value) ?? null)

const frameAspectStyle = computed(() => {
  const safeW = props.width > 0 ? props.width : 16
  const safeH = props.height > 0 ? props.height : 9
  return {
    aspectRatio: `${safeW} / ${safeH}`,
  }
})

const availableBrushes = computed<Array<{ id: BrushTool; label: string; hint: string }>>(() => {
  const list: Array<{ id: BrushTool; label: string; hint: string }> = []
  if (mode.value === 'regions') {
    list.push({
      id: 'regions',
      label: tr('识别区域'),
      hint: tr('只在框内识别并去除'),
    })
  }
  list.push(
    {
      id: 'force_regions',
      label: tr('整块去除'),
      hint: tr('框内整块固定擦除'),
    },
    {
      id: 'protect_regions',
      label: tr('保护区域'),
      hint: tr('框内画面保留不改'),
    },
    {
      id: 'select',
      label: tr('浏览播放'),
      hint: tr('拖动微调已有选区或点击播放'),
    },
  )
  return list
})

const selectedTimeBandStyle = computed(() => {
  if (!selectedRegion.value) return null
  const start = selectedRegion.value.start_ms ?? 0
  const end = selectedRegion.value.end_ms ?? durationMs.value
  const left = Math.max(0, Math.min(100, (start / durationMs.value) * 100))
  const right = Math.max(left, Math.min(100, (end / durationMs.value) * 100))
  return {
    left: `${left}%`,
    width: `${Math.max(1, right - left)}%`,
  }
})

const countByRole = computed(() => ({
  regions: regions.value.filter(item => item.role === 'regions').length,
  force_regions: regions.value.filter(item => item.role === 'force_regions').length,
  protect_regions: regions.value.filter(item => item.role === 'protect_regions').length,
}))

const visibleRegions = computed(() => regions.value.filter(item => {
  if (mode.value === 'auto' && item.role === 'regions') return false
  return true
}))

function nextId(): string {
  regionCounter += 1
  return `reg-${Date.now()}-${regionCounter}`
}

function emitParams() {
  emit('update:modelValue', buildErasureParams(mode.value, regions.value))
}

function hydrateFromProp(value: ErasureParams) {
  mode.value = value.mode ?? 'auto'
  const next: EditorRegion[] = []
  const pushList = (role: ErasureRegionRole, items?: ErasureParams['regions']) => {
    for (const item of items ?? []) {
      const box = clampNormalizedBox({
        x: item.x,
        y: item.y,
        width: item.width,
        height: item.height,
      })
      next.push({
        id: nextId(),
        role,
        ...box,
        start_ms: item.start_ms,
        end_ms: item.end_ms,
      })
    }
  }
  pushList('regions', value.regions)
  pushList('force_regions', value.force_regions)
  pushList('protect_regions', value.protect_regions)
  regions.value = next
  selectedId.value = next[0]?.id ?? null
}

watch(() => props.modelValue, next => {
  const serializedCurrent = JSON.stringify(buildErasureParams(mode.value, regions.value))
  const serializedIncoming = JSON.stringify(next)
  if (serializedCurrent !== serializedIncoming) {
    hydrateFromProp(next)
  }
}, { immediate: true })

function setMode(next: ErasureMode) {
  if (mode.value === next) return
  mode.value = next
  if (next === 'regions') {
    activeBrush.value = 'regions'
    const firstDetect = regions.value.find(item => item.role === 'regions')
    if (firstDetect) selectedId.value = firstDetect.id
  } else if (activeBrush.value === 'regions') {
    activeBrush.value = 'select'
  }
  emitParams()
}

function roleLabel(role: ErasureRegionRole): string {
  if (role === 'regions') return tr('识别区')
  if (role === 'force_regions') return tr('强力去除')
  return tr('保护区')
}

function roleIndex(region: EditorRegion): number {
  const sameRole = visibleRegions.value.filter(item => item.role === region.role)
  return sameRole.findIndex(item => item.id === region.id) + 1
}

function boxStyle(box: NormalizedBox) {
  return {
    left: `${box.x * 100}%`,
    top: `${box.y * 100}%`,
    width: `${box.width * 100}%`,
    height: `${box.height * 100}%`,
  }
}

function toNormalizedCoords(clientX: number, clientY: number): { x: number; y: number } {
  const el = overlayRef.value
  if (!el) return { x: 0, y: 0 }
  const rect = el.getBoundingClientRect()
  if (rect.width <= 0 || rect.height <= 0) return { x: 0, y: 0 }
  return {
    x: Math.min(1, Math.max(0, (clientX - rect.left) / rect.width)),
    y: Math.min(1, Math.max(0, (clientY - rect.top) / rect.height)),
  }
}

function addRegion(role: ErasureRegionRole, box: NormalizedBox) {
  const currentCount = regions.value.filter(item => item.role === role).length
  if (currentCount >= MAX_REGIONS_PER_ROLE) return null
  const created: EditorRegion = {
    id: nextId(),
    role,
    ...clampNormalizedBox(box),
  }
  regions.value = [...regions.value, created]
  selectedId.value = created.id
  emitParams()
  return created
}

function applyPreset(preset: RegionPreset) {
  if (preset.role === 'regions' && mode.value !== 'regions') {
    mode.value = 'regions'
    activeBrush.value = 'regions'
  }
  addRegion(preset.role, preset.box)
}

function removeRegion(id: string) {
  regions.value = regions.value.filter(item => item.id !== id)
  if (selectedId.value === id) {
    selectedId.value = visibleRegions.value[0]?.id ?? null
  }
  emitParams()
}

function clearAllRegions() {
  regions.value = []
  selectedId.value = null
  emitParams()
}

function selectAndPreview(region: EditorRegion) {
  selectedId.value = region.id
  if (
    videoRef.value
    && region.start_ms !== undefined
    && !isRegionActiveAtTime(region, currentTimeMs.value)
  ) {
    seekToMs(region.start_ms)
  }
}

function onOverlayPointerDown(event: PointerEvent) {
  if (event.button !== 0) return
  if (activeBrush.value === 'select') {
    selectedId.value = null
    togglePlay()
    return
  }
  const role = activeBrush.value
  if (countByRole.value[role] >= MAX_REGIONS_PER_ROLE) return
  const pt = toNormalizedCoords(event.clientX, event.clientY)
  if (videoRef.value && !videoRef.value.paused) {
    videoRef.value.pause()
  }
  pointerSession = {
    kind: 'draw',
    role,
    startX: pt.x,
    startY: pt.y,
    moved: false,
  }
  draftBox.value = { role, x: pt.x, y: pt.y, width: 0, height: 0 }
  attachWindowListeners()
}

function onRegionPointerDown(region: EditorRegion, handle: RegionHandle, event: PointerEvent) {
  if (event.button !== 0) return
  event.stopPropagation()
  selectedId.value = region.id
  const pt = toNormalizedCoords(event.clientX, event.clientY)
  pointerSession = {
    kind: 'edit',
    role: region.role,
    regionId: region.id,
    handle,
    origin: { x: region.x, y: region.y, width: region.width, height: region.height },
    startX: pt.x,
    startY: pt.y,
    moved: false,
  }
  attachWindowListeners()
}

function onWindowPointerMove(event: PointerEvent) {
  if (!pointerSession) return
  const pt = toNormalizedCoords(event.clientX, event.clientY)
  const dx = pt.x - pointerSession.startX
  const dy = pt.y - pointerSession.startY
  if (Math.abs(dx) >= 0.008 || Math.abs(dy) >= 0.008) {
    pointerSession.moved = true
  }
  if (pointerSession.kind === 'draw') {
    const left = Math.min(pointerSession.startX, pt.x)
    const top = Math.min(pointerSession.startY, pt.y)
    draftBox.value = {
      role: pointerSession.role,
      x: left,
      y: top,
      width: Math.abs(dx),
      height: Math.abs(dy),
    }
    return
  }
  if (pointerSession.kind === 'edit' && pointerSession.regionId && pointerSession.origin && pointerSession.handle) {
    const updatedBox = resizeBoxByHandle(pointerSession.origin, pointerSession.handle, dx, dy)
    regions.value = regions.value.map(item => (
      item.id === pointerSession?.regionId ? { ...item, ...updatedBox } : item
    ))
  }
}

function onWindowPointerUp() {
  if (!pointerSession) return
  const session = pointerSession
  pointerSession = null
  detachWindowListeners()

  if (session.kind === 'draw') {
    const draft = draftBox.value
    draftBox.value = null
    if (draft && session.moved && draft.width >= 0.02 && draft.height >= 0.02) {
      addRegion(
        session.role,
        boxFromPoints(session.startX, session.startY, session.startX + (draft.x === session.startX ? draft.width : -draft.width), session.startY + (draft.y === session.startY ? draft.height : -draft.height)),
      )
    }
  } else if (session.moved) {
    emitParams()
  }
}

function attachWindowListeners() {
  window.addEventListener('pointermove', onWindowPointerMove)
  window.addEventListener('pointerup', onWindowPointerUp)
  window.addEventListener('pointercancel', onWindowPointerUp)
}

function detachWindowListeners() {
  window.removeEventListener('pointermove', onWindowPointerMove)
  window.removeEventListener('pointerup', onWindowPointerUp)
  window.removeEventListener('pointercancel', onWindowPointerUp)
}

function onRegionKeyDown(region: EditorRegion, event: KeyboardEvent) {
  if (event.key === 'Delete' || event.key === 'Backspace') {
    event.preventDefault()
    removeRegion(region.id)
    return
  }
  const step = event.shiftKey ? 0.03 : 0.008
  let dx = 0
  let dy = 0
  if (event.key === 'ArrowLeft') dx = -step
  else if (event.key === 'ArrowRight') dx = step
  else if (event.key === 'ArrowUp') dy = -step
  else if (event.key === 'ArrowDown') dy = step
  else return
  event.preventDefault()
  const nextBox = resizeBoxByHandle(region, 'move', dx, dy)
  regions.value = regions.value.map(item => (item.id === region.id ? { ...item, ...nextBox } : item))
  emitParams()
}

function togglePlay() {
  const video = videoRef.value
  if (!video) return
  if (video.paused) {
    void video.play()
  } else {
    video.pause()
  }
}

function seekToMs(targetMs: number) {
  const clamped = Math.max(0, Math.min(durationMs.value, Math.round(targetMs)))
  currentTimeMs.value = clamped
  if (videoRef.value) {
    videoRef.value.currentTime = clamped / 1000
  }
}

function nudgeTime(deltaMs: number) {
  seekToMs(currentTimeMs.value + deltaMs)
}

function onTimeInput(event: Event) {
  const target = event.target as HTMLInputElement
  seekToMs(Number(target.value))
}

function onVideoTimeUpdate() {
  if (!videoRef.value) return
  currentTimeMs.value = Math.round(videoRef.value.currentTime * 1000)
}

function setSelectedStartToCurrent() {
  if (!selectedRegion.value) return
  const current = selectedRegion.value
  const startMs = Math.min(currentTimeMs.value, Math.max(0, (current.end_ms ?? durationMs.value) - 100))
  updateRegionTime(current.id, startMs, current.end_ms)
}

function setSelectedEndToCurrent() {
  if (!selectedRegion.value) return
  const current = selectedRegion.value
  const minEnd = (current.start_ms ?? 0) + 100
  const endMs = Math.max(minEnd, Math.min(durationMs.value, currentTimeMs.value))
  updateRegionTime(current.id, current.start_ms, endMs)
}

function resetSelectedTimeRange() {
  if (!selectedRegion.value) return
  updateRegionTime(selectedRegion.value.id, undefined, undefined)
}

function updateRegionTime(id: string, startMs?: number, endMs?: number) {
  regions.value = regions.value.map(item => (
    item.id === id ? { ...item, start_ms: startMs, end_ms: endMs } : item
  ))
  emitParams()
}

function onTimeNumberChange(id: string, edge: 'start' | 'end', event: Event) {
  const target = event.target as HTMLInputElement
  const raw = target.value.trim()
  const region = regions.value.find(item => item.id === id)
  if (!region) return
  if (!raw) {
    if (edge === 'start') updateRegionTime(id, undefined, region.end_ms)
    else updateRegionTime(id, region.start_ms, undefined)
    return
  }
  const sec = Number(raw)
  if (!Number.isFinite(sec) || sec < 0) return
  const ms = Math.min(durationMs.value, Math.round(sec * 1000))
  if (edge === 'start') {
    const endMs = region.end_ms !== undefined && region.end_ms <= ms ? Math.min(durationMs.value, ms + 200) : region.end_ms
    updateRegionTime(id, ms, endMs)
  } else {
    const startMs = region.start_ms ?? 0
    updateRegionTime(id, startMs, Math.max(startMs + 100, ms))
  }
}

onBeforeUnmount(() => {
  detachWindowListeners()
})
</script>

<template>
  <section class="video-erasure-editor" :aria-label="tr('画面选区与时段编辑')">
    <header class="editor-toolbar">
      <div class="toolbar-group" role="group" :aria-label="tr('识别范围模式')">
        <button
          type="button"
          class="mode-pill"
          :class="{ 'is-active': mode === 'auto' }"
          data-erasure-mode="auto"
          @click="setMode('auto')"
        >
          <Sparkles :size="14" />
          <span>{{ tr('全画面自动识别') }}</span>
        </button>
        <button
          type="button"
          class="mode-pill"
          :class="{ 'is-active': mode === 'regions' }"
          data-erasure-mode="regions"
          @click="setMode('regions')"
        >
          <ScanSearch :size="14" />
          <span>{{ tr('指定区域内识别') }}</span>
        </button>
      </div>

      <div class="toolbar-group toolbar-group--brushes" role="group" :aria-label="tr('画笔工具')">
        <button
          v-for="brush in availableBrushes"
          :key="brush.id"
          type="button"
          class="brush-pill"
          :class="[`brush-pill--${brush.id}`, { 'is-active': activeBrush === brush.id }]"
          :title="brush.hint"
          :data-erasure-brush="brush.id"
          @click="activeBrush = brush.id"
        >
          <ScanSearch v-if="brush.id === 'regions'" :size="13" />
          <Eraser v-else-if="brush.id === 'force_regions'" :size="13" />
          <Shield v-else-if="brush.id === 'protect_regions'" :size="13" />
          <MousePointer2 v-else :size="13" />
          <span>{{ brush.label }}</span>
        </button>
      </div>
    </header>

    <div class="editor-workspace">
      <div class="canvas-column">
        <div class="video-stage">
          <div class="video-frame" :style="frameAspectStyle">
            <video
              ref="videoRef"
              class="stage-video"
              preload="metadata"
              playsinline
              :src="videoUrl"
              @play="isPlaying = true"
              @pause="isPlaying = false"
              @ended="isPlaying = false"
              @timeupdate="onVideoTimeUpdate"
            />
            <div
              ref="overlayRef"
              class="stage-overlay"
              :class="{ 'is-drawing': activeBrush !== 'select' }"
              data-erasure-canvas
              @pointerdown="onOverlayPointerDown"
            >
              <div
                v-for="region in visibleRegions"
                :key="region.id"
                class="region-box"
                :class="[
                  `region-box--${region.role}`,
                  {
                    'is-selected': selectedId === region.id,
                    'is-inactive-time': !isRegionActiveAtTime(region, currentTimeMs),
                  },
                ]"
                :style="boxStyle(region)"
                :data-region-id="region.id"
                :data-region-role="region.role"
                tabindex="0"
                @pointerdown="onRegionPointerDown(region, 'move', $event)"
                @keydown="onRegionKeyDown(region, $event)"
              >
                <span class="region-tag">
                  {{ roleLabel(region.role) }} {{ roleIndex(region) }}
                  <template v-if="region.start_ms !== undefined || region.end_ms !== undefined">
                    · {{ formatMsShort(region.start_ms ?? 0) }}–{{ formatMsShort(region.end_ms ?? durationMs) }}
                  </template>
                </span>
                <button
                  type="button"
                  class="region-delete-btn"
                  :aria-label="tr('删除选区')"
                  @pointerdown.stop
                  @click.stop="removeRegion(region.id)"
                >
                  ×
                </button>
                <span
                  v-for="handle in HANDLES"
                  v-show="selectedId === region.id"
                  :key="handle"
                  class="region-handle"
                  :class="`region-handle--${handle}`"
                  :data-handle="handle"
                  @pointerdown="onRegionPointerDown(region, handle, $event)"
                />
              </div>

              <div
                v-if="draftBox && draftBox.width > 0.005 && draftBox.height > 0.005"
                class="region-box region-box--draft"
                :class="`region-box--${draftBox.role}`"
                :style="boxStyle(draftBox)"
              />

              <div v-if="!visibleRegions.length && !draftBox" class="canvas-hint-badge">
                <template v-if="mode === 'auto' && activeBrush === 'select'">
                  {{ tr('当前为全画面自动识别；如需叠加保护区或固定擦除区，请切换上方画笔直接在画面拖框') }}
                </template>
                <template v-else>
                  {{ tr('按住鼠标左键在画面上拖拽框选，松开即可添加选区') }}
                </template>
              </div>
            </div>
          </div>
        </div>

        <div class="transport-bar">
          <div class="transport-controls">
            <AppButton type="button" variant="ghost" size="sm" icon-only :aria-label="isPlaying ? tr('暂停') : tr('播放')" @click="togglePlay">
              <Pause v-if="isPlaying" :size="15" />
              <Play v-else :size="15" />
            </AppButton>
            <AppButton type="button" variant="ghost" size="sm" icon-only :aria-label="tr('后退 0.5 秒')" @click="nudgeTime(-500)">
              <SkipBack :size="14" />
            </AppButton>
            <AppButton type="button" variant="ghost" size="sm" icon-only :aria-label="tr('前进 0.5 秒')" @click="nudgeTime(500)">
              <SkipForward :size="14" />
            </AppButton>
            <span class="time-readout">{{ formatMsShort(currentTimeMs) }} / {{ formatMsShort(durationMs) }}</span>
          </div>

          <div class="scrubber-wrap">
            <div v-if="selectedTimeBandStyle" class="scrubber-active-band" :style="selectedTimeBandStyle" />
            <input
              type="range"
              class="scrubber-input"
              min="0"
              :max="durationMs"
              step="50"
              :value="currentTimeMs"
              :aria-label="tr('预览时间轴')"
              @input="onTimeInput"
            />
          </div>

          <div v-if="selectedRegion" class="time-pin-actions">
            <AppButton type="button" variant="secondary" size="sm" @click="setSelectedStartToCurrent">
              <Clock :size="12" />{{ tr('设当前为开始') }}
            </AppButton>
            <AppButton type="button" variant="secondary" size="sm" @click="setSelectedEndToCurrent">
              <Clock :size="12" />{{ tr('设当前为结束') }}
            </AppButton>
            <AppButton
              v-if="selectedRegion.start_ms !== undefined || selectedRegion.end_ms !== undefined"
              type="button"
              variant="ghost"
              size="sm"
              @click="resetSelectedTimeRange"
            >
              <RotateCcw :size="12" />{{ tr('全程生效') }}
            </AppButton>
          </div>
        </div>
      </div>

      <aside class="inspector-column">
        <div class="inspector-section">
          <div class="inspector-title">
            <strong>{{ tr('常用区域一键预设') }}</strong>
          </div>
          <div class="preset-chips">
            <button
              v-for="preset in presets"
              :key="preset.id"
              type="button"
              class="preset-chip"
              :data-preset="preset.id"
              @click="applyPreset(preset)"
            >
              <Plus :size="12" />
              <span>{{ tr(preset.label) }}</span>
            </button>
          </div>
        </div>

        <div class="inspector-section inspector-section--list">
          <div class="inspector-title">
            <strong>{{ tr('已添加选区') }} ({{ visibleRegions.length }})</strong>
            <button
              v-if="visibleRegions.length"
              type="button"
              class="clear-regions-link"
              @click="clearAllRegions"
            >
              {{ tr('清空') }}
            </button>
          </div>

          <div v-if="!visibleRegions.length" class="inspector-empty">
            <p v-if="mode === 'auto'">
              {{ tr('全画面自动检测模式下无需手动框选；可随时添加「保护区域」避免误擦LOGO，或用「整块去除」处理固定角标。') }}
            </p>
            <p v-else>
              {{ tr('请点击上方快捷预设，或直接在左侧视频画面拖框添加至少 1 个识别区域。') }}
            </p>
          </div>

          <ul v-else class="region-list">
            <li
              v-for="region in visibleRegions"
              :key="region.id"
              class="region-item"
              :class="[`region-item--${region.role}`, { 'is-selected': selectedId === region.id }]"
              @click="selectAndPreview(region)"
            >
              <div class="region-item-head">
                <span class="region-item-badge">{{ roleLabel(region.role) }} {{ roleIndex(region) }}</span>
                <small class="region-coords">
                  {{ Math.round(region.x * 100) }}%, {{ Math.round(region.y * 100) }}% · {{ Math.round(region.width * 100) }}%×{{ Math.round(region.height * 100) }}%
                </small>
                <button
                  type="button"
                  class="region-item-remove"
                  :aria-label="tr('删除选区')"
                  @click.stop="removeRegion(region.id)"
                >
                  <Trash2 :size="13" />
                </button>
              </div>
              <div class="region-time-row" @click.stop>
                <label>
                  <span>{{ tr('开始(秒)') }}</span>
                  <input
                    type="number"
                    min="0"
                    :max="durationSeconds"
                    step="0.1"
                    placeholder="0"
                    :value="region.start_ms !== undefined ? (region.start_ms / 1000).toFixed(1) : ''"
                    @change="onTimeNumberChange(region.id, 'start', $event)"
                  />
                </label>
                <label>
                  <span>{{ tr('结束(秒)') }}</span>
                  <input
                    type="number"
                    min="0.1"
                    :max="durationSeconds"
                    step="0.1"
                    :placeholder="durationSeconds.toFixed(1)"
                    :value="region.end_ms !== undefined ? (region.end_ms / 1000).toFixed(1) : ''"
                    @change="onTimeNumberChange(region.id, 'end', $event)"
                  />
                </label>
              </div>
            </li>
          </ul>
        </div>
      </aside>
    </div>
  </section>
</template>

<style scoped>
.video-erasure-editor {
  display: grid;
  gap: 12px;
  width: 100%;
  margin-top: 4px;
  padding-top: 12px;
  border-top: 1px solid var(--app-border);
}

.editor-toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.toolbar-group {
  display: inline-flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}

.mode-pill,
.brush-pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 32px;
  padding: 0 11px;
  border: 1px solid var(--app-border);
  border-radius: 9px;
  color: var(--app-text-secondary);
  background: var(--app-surface-muted);
  font: inherit;
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
  transition: border-color .15s ease, background-color .15s ease, color .15s ease;
}

.mode-pill:hover,
.brush-pill:hover {
  border-color: var(--app-border-strong);
  color: var(--app-text);
}

.mode-pill.is-active {
  border-color: var(--app-accent);
  color: var(--app-accent);
  background: var(--app-accent-soft);
}

.brush-pill--regions.is-active {
  border-color: #5b5cf6;
  color: #5b5cf6;
  background: color-mix(in srgb, #5b5cf6 12%, var(--app-surface));
}

.brush-pill--force_regions.is-active {
  border-color: #d97706;
  color: #d97706;
  background: color-mix(in srgb, #f59e0b 14%, var(--app-surface));
}

.brush-pill--protect_regions.is-active {
  border-color: #059669;
  color: #059669;
  background: color-mix(in srgb, #10b981 14%, var(--app-surface));
}

.brush-pill--select.is-active {
  border-color: var(--app-border-strong);
  color: var(--app-text);
  background: var(--app-surface);
}

.editor-workspace {
  display: grid;
  grid-template-columns: minmax(0, 1.55fr) minmax(240px, 1fr);
  gap: 12px;
  align-items: start;
}

.canvas-column {
  display: grid;
  gap: 10px;
}

.video-stage {
  display: grid;
  place-items: center;
  padding: 10px;
  border: 1px solid var(--app-border);
  border-radius: 14px;
  background: #09090b;
}

.video-frame {
  position: relative;
  max-width: 100%;
  max-height: 410px;
  width: auto;
  height: auto;
  margin: 0 auto;
  overflow: hidden;
  border-radius: 8px;
  user-select: none;
}

.stage-video {
  display: block;
  width: 100%;
  height: 100%;
  max-height: 410px;
  object-fit: contain;
  pointer-events: none;
}

.stage-overlay {
  position: absolute;
  inset: 0;
  touch-action: none;
  cursor: pointer;
}

.stage-overlay.is-drawing {
  cursor: crosshair;
}

.region-box {
  position: absolute;
  box-sizing: border-box;
  border: 2px solid #5b5cf6;
  background: rgb(91 92 246 / 18%);
  cursor: move;
  outline: none;
}

.region-box--regions {
  border-color: #5b5cf6;
  background: rgb(91 92 246 / 20%);
}

.region-box--force_regions {
  border-color: #f59e0b;
  background: rgb(245 158 11 / 24%);
}

.region-box--protect_regions {
  border-color: #10b981;
  border-style: dashed;
  background: rgb(16 185 129 / 18%);
}

.region-box.is-selected {
  box-shadow: 0 0 0 1px #fff, 0 0 12px rgb(0 0 0 / 45%);
  z-index: 3;
}

.region-box.is-inactive-time {
  opacity: 0.34;
  border-style: dotted;
}

.region-box--draft {
  pointer-events: none;
  border-style: dashed;
}

.region-tag {
  position: absolute;
  top: 4px;
  left: 4px;
  max-width: calc(100% - 26px);
  padding: 2px 6px;
  border-radius: 5px;
  color: #fff;
  background: rgb(9 9 11 / 74%);
  font-size: 10px;
  font-weight: 600;
  line-height: 1.3;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  pointer-events: none;
}

.region-delete-btn {
  position: absolute;
  top: 4px;
  right: 4px;
  display: grid;
  place-items: center;
  width: 18px;
  height: 18px;
  padding: 0;
  border: 0;
  border-radius: 50%;
  color: #fff;
  background: rgb(9 9 11 / 75%);
  font-size: 13px;
  line-height: 1;
  cursor: pointer;
}

.region-handle {
  position: absolute;
  width: 9px;
  height: 9px;
  border: 1.5px solid #09090b;
  border-radius: 2px;
  background: #fff;
}

.region-handle--nw { top: -5px; left: -5px; cursor: nwse-resize; }
.region-handle--n { top: -5px; left: calc(50% - 4px); cursor: ns-resize; }
.region-handle--ne { top: -5px; right: -5px; cursor: nesw-resize; }
.region-handle--e { top: calc(50% - 4px); right: -5px; cursor: ew-resize; }
.region-handle--se { right: -5px; bottom: -5px; cursor: nwse-resize; }
.region-handle--s { bottom: -5px; left: calc(50% - 4px); cursor: ns-resize; }
.region-handle--sw { bottom: -5px; left: -5px; cursor: nesw-resize; }
.region-handle--w { top: calc(50% - 4px); left: -5px; cursor: ew-resize; }

.canvas-hint-badge {
  position: absolute;
  left: 50%;
  bottom: 12px;
  max-width: 90%;
  padding: 6px 12px;
  border-radius: 999px;
  color: #fff;
  background: rgb(9 9 11 / 72%);
  font-size: 11px;
  text-align: center;
  transform: translateX(-50%);
  pointer-events: none;
}

.transport-bar {
  display: grid;
  gap: 8px;
  padding: 10px 12px;
  border: 1px solid var(--app-border);
  border-radius: 12px;
  background: var(--app-surface-muted);
}

.transport-controls {
  display: flex;
  align-items: center;
  gap: 4px;
}

.time-readout {
  margin-left: auto;
  color: var(--app-text-secondary);
  font-size: 11px;
  font-variant-numeric: tabular-nums;
  font-weight: 600;
}

.scrubber-wrap {
  position: relative;
  display: flex;
  align-items: center;
  height: 20px;
}

.scrubber-active-band {
  position: absolute;
  top: 7px;
  height: 6px;
  border-radius: 999px;
  background: color-mix(in srgb, var(--app-accent) 32%, transparent);
  pointer-events: none;
}

.scrubber-input {
  position: relative;
  width: 100%;
  margin: 0;
  accent-color: var(--app-accent);
  cursor: pointer;
}

.time-pin-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}

.inspector-column {
  display: grid;
  gap: 10px;
}

.inspector-section {
  display: grid;
  gap: 8px;
  padding: 12px;
  border: 1px solid var(--app-border);
  border-radius: 12px;
  background: var(--app-surface-muted);
}

.inspector-section--list {
  max-height: 410px;
  overflow: auto;
}

.inspector-title {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  color: var(--app-text-secondary);
  font-size: 11px;
}

.clear-regions-link {
  border: 0;
  padding: 0;
  color: var(--creation-danger);
  background: transparent;
  font: inherit;
  font-size: 11px;
  font-weight: 600;
  cursor: pointer;
}

.preset-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.preset-chip {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  height: 28px;
  padding: 0 9px;
  border: 1px solid var(--app-border);
  border-radius: 8px;
  color: var(--app-text);
  background: var(--app-surface);
  font: inherit;
  font-size: 11px;
  font-weight: 500;
  cursor: pointer;
}

.preset-chip:hover {
  border-color: var(--app-accent);
  color: var(--app-accent);
}

.inspector-empty p {
  margin: 0;
  color: var(--app-text-muted);
  font-size: 11px;
  line-height: 1.55;
}

.region-list {
  display: grid;
  gap: 8px;
  margin: 0;
  padding: 0;
  list-style: none;
}

.region-item {
  display: grid;
  gap: 7px;
  padding: 9px 10px;
  border: 1px solid var(--app-border);
  border-radius: 10px;
  background: var(--app-surface);
  cursor: pointer;
}

.region-item.is-selected {
  border-color: var(--app-accent);
  box-shadow: 0 0 0 1px color-mix(in srgb, var(--app-accent) 30%, transparent);
}

.region-item-head {
  display: flex;
  align-items: center;
  gap: 6px;
}

.region-item-badge {
  padding: 2px 6px;
  border-radius: 6px;
  font-size: 10px;
  font-weight: 700;
}

.region-item--regions .region-item-badge {
  color: #5b5cf6;
  background: color-mix(in srgb, #5b5cf6 12%, var(--app-surface));
}

.region-item--force_regions .region-item-badge {
  color: #d97706;
  background: color-mix(in srgb, #f59e0b 14%, var(--app-surface));
}

.region-item--protect_regions .region-item-badge {
  color: #059669;
  background: color-mix(in srgb, #10b981 14%, var(--app-surface));
}

.region-coords {
  color: var(--app-text-muted);
  font-size: 10px;
  font-variant-numeric: tabular-nums;
}

.region-item-remove {
  margin-left: auto;
  display: grid;
  place-items: center;
  width: 24px;
  height: 24px;
  border: 0;
  border-radius: 6px;
  color: var(--app-text-muted);
  background: transparent;
  cursor: pointer;
}

.region-item-remove:hover {
  color: var(--creation-danger);
  background: color-mix(in srgb, var(--creation-danger) 10%, transparent);
}

.region-time-row {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 6px;
}

.region-time-row label {
  display: grid;
  gap: 3px;
}

.region-time-row span {
  color: var(--app-text-muted);
  font-size: 10px;
}

.region-time-row input {
  width: 100%;
  box-sizing: border-box;
  height: 28px;
  padding: 0 7px;
  border: 1px solid var(--app-border);
  border-radius: 7px;
  color: var(--app-text);
  background: var(--app-surface-muted);
  font: inherit;
  font-size: 11px;
}

@media (max-width: 820px) {
  .editor-workspace {
    grid-template-columns: 1fr;
  }
}
</style>
