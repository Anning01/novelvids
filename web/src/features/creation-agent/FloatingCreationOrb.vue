<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { Sparkles, X } from 'lucide-vue-next'
import { tr } from '@/i18n'
import { refreshPublicSiteSettings, useAssistantBranding } from '@/features/system/siteSettingsStore'

const ORB_SIZE = 56
const EDGE_MARGIN = 16
const DEFAULT_OFFSET = 24
const LONG_PRESS_MS = 220
const DEFAULT_CABIN_WIDTH = 440
const DEFAULT_CABIN_HEIGHT = 680
const MIN_CABIN_WIDTH = 360
const MAX_CABIN_WIDTH = 860
const MIN_CABIN_HEIGHT = 360
const STORAGE_KEY = 'novelvids:creation-orb-offset'
const SIZE_STORAGE_KEY = 'novelvids:creation-cabin-size'

const props = withDefaults(defineProps<{
  open: boolean
  working?: boolean
  statusText?: string
  badgeCount?: number
}>(), {
  working: false,
  statusText: '',
  badgeCount: 0,
})

const emit = defineEmits<{
  'update:open': [value: boolean]
}>()

const orbButton = ref<HTMLButtonElement | null>(null)
const cabinEl = ref<HTMLElement | null>(null)
const rightOffset = ref(DEFAULT_OFFSET)
const bottomOffset = ref(DEFAULT_OFFSET)
const cabinWidth = ref(DEFAULT_CABIN_WIDTH)
const cabinHeight = ref(DEFAULT_CABIN_HEIGHT)
const viewportWidth = ref(typeof window !== 'undefined' ? window.innerWidth || 1280 : 1280)
const viewportHeight = ref(typeof window !== 'undefined' ? window.innerHeight || 800 : 800)
const dragging = ref(false)
const resizing = ref(false)
const { hasCustomLogo, assistantLogoUrl, handleLogoError } = useAssistantBranding()

let activePointerId: number | null = null
let longPressTimer: ReturnType<typeof setTimeout> | null = null
let suppressClick = false
let startClientX = 0
let startClientY = 0
let startRight = DEFAULT_OFFSET
let startBottom = DEFAULT_OFFSET

function clamp(value: number, min: number, max: number) {
  return Math.min(Math.max(value, min), Math.max(min, max))
}

function clampOffsets(right: number, bottom: number) {
  const maxRight = Math.max(EDGE_MARGIN, viewportWidth.value - ORB_SIZE - EDGE_MARGIN)
  const maxBottom = Math.max(EDGE_MARGIN, viewportHeight.value - ORB_SIZE - EDGE_MARGIN)
  return {
    right: clamp(right, EDGE_MARGIN, maxRight),
    bottom: clamp(bottom, EDGE_MARGIN, maxBottom),
  }
}

function readStoredPosition() {
  try {
    const raw = localStorage.getItem(STORAGE_KEY)
    if (!raw) return
    const parsed = JSON.parse(raw) as { right?: number; bottom?: number }
    if (typeof parsed.right === 'number' && Number.isFinite(parsed.right)
      && typeof parsed.bottom === 'number' && Number.isFinite(parsed.bottom)) {
      const clamped = clampOffsets(parsed.right, parsed.bottom)
      rightOffset.value = clamped.right
      bottomOffset.value = clamped.bottom
    }
  } catch {
    // Ignore storage errors in restricted browsing contexts.
  }
}

function persistPosition() {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify({
      right: Math.round(rightOffset.value),
      bottom: Math.round(bottomOffset.value),
    }))
  } catch {
    // Ignore storage errors in restricted browsing contexts.
  }
}

function clearLongPressTimer() {
  if (longPressTimer !== null) {
    clearTimeout(longPressTimer)
    longPressTimer = null
  }
}

function handleResize() {
  viewportWidth.value = window.innerWidth || 1280
  viewportHeight.value = window.innerHeight || 800
  const clamped = clampOffsets(rightOffset.value, bottomOffset.value)
  rightOffset.value = clamped.right
  bottomOffset.value = clamped.bottom
}

function handleKeydown(event: KeyboardEvent) {
  if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'j') {
    event.preventDefault()
    emit('update:open', !props.open)
  } else if (event.key === 'Escape' && props.open) {
    emit('update:open', false)
    void nextTick(() => orbButton.value?.focus())
  }
}

function onPointerDown(event: PointerEvent) {
  if (typeof event.button === 'number' && event.button !== 0) return
  clearLongPressTimer()
  activePointerId = event.pointerId ?? 0
  startClientX = event.clientX
  startClientY = event.clientY
  startRight = rightOffset.value
  startBottom = bottomOffset.value
  longPressTimer = setTimeout(() => {
    longPressTimer = null
    dragging.value = true
    suppressClick = true
    if (activePointerId !== null) {
      try { orbButton.value?.setPointerCapture?.(activePointerId) } catch { /* synthetic events may lack capture */ }
    }
  }, LONG_PRESS_MS)
}

function onPointerMove(event: PointerEvent) {
  if (activePointerId === null || (event.pointerId ?? 0) !== activePointerId) return
  const dx = event.clientX - startClientX
  const dy = event.clientY - startClientY
  if (!dragging.value) {
    if (Math.hypot(dx, dy) > 10) clearLongPressTimer()
    return
  }
  event.preventDefault()
  const clamped = clampOffsets(startRight - dx, startBottom - dy)
  rightOffset.value = clamped.right
  bottomOffset.value = clamped.bottom
}

function finishPointerInteraction(event?: PointerEvent) {
  clearLongPressTimer()
  const wasDragging = dragging.value
  if (wasDragging) {
    dragging.value = false
    if (event && activePointerId !== null) {
      try { orbButton.value?.releasePointerCapture?.(activePointerId) } catch { /* ignore */ }
    }
    persistPosition()
    setTimeout(() => { suppressClick = false }, 80)
  }
  activePointerId = null
}

function onTriggerClick(event: MouseEvent) {
  if (suppressClick) {
    suppressClick = false
    event.preventDefault()
    event.stopPropagation()
    return
  }
  emit('update:open', !props.open)
}

const opensBelow = computed(() => bottomOffset.value + ORB_SIZE / 2 > viewportHeight.value * 0.54)
const alignsLeft = computed(() => rightOffset.value + ORB_SIZE / 2 > viewportWidth.value * 0.5)
const pillOnRight = computed(() => viewportWidth.value - rightOffset.value - ORB_SIZE < 250)

const maxAvailableWidth = computed(() => Math.min(MAX_CABIN_WIDTH, Math.max(280, viewportWidth.value - EDGE_MARGIN * 2)))
const maxAvailableHeight = computed(() => {
  const raw = opensBelow.value
    ? bottomOffset.value - 28
    : viewportHeight.value - (bottomOffset.value + ORB_SIZE + 28)
  return Math.max(320, raw)
})
const effectiveCabinWidth = computed(() => clamp(cabinWidth.value, Math.min(MIN_CABIN_WIDTH, maxAvailableWidth.value), maxAvailableWidth.value))
const effectiveCabinHeight = computed(() => clamp(cabinHeight.value, Math.min(MIN_CABIN_HEIGHT, maxAvailableHeight.value), maxAvailableHeight.value))

function readStoredSize() {
  try {
    const raw = localStorage.getItem(SIZE_STORAGE_KEY)
    if (!raw) return
    const parsed = JSON.parse(raw) as { width?: number; height?: number }
    if (typeof parsed.width === 'number' && Number.isFinite(parsed.width)) {
      cabinWidth.value = clamp(parsed.width, MIN_CABIN_WIDTH, MAX_CABIN_WIDTH)
    }
    if (typeof parsed.height === 'number' && Number.isFinite(parsed.height)) {
      cabinHeight.value = Math.max(MIN_CABIN_HEIGHT, parsed.height)
    }
  } catch {
    // Ignore storage errors in restricted browsing contexts.
  }
}

function persistSize() {
  try {
    localStorage.setItem(SIZE_STORAGE_KEY, JSON.stringify({
      width: Math.round(cabinWidth.value),
      height: Math.round(cabinHeight.value),
    }))
  } catch {
    // Ignore storage errors in restricted browsing contexts.
  }
}

function resetCabinSize() {
  cabinWidth.value = DEFAULT_CABIN_WIDTH
  cabinHeight.value = DEFAULT_CABIN_HEIGHT
  persistSize()
}

type ResizeAxis = 'x' | 'y' | 'xy'
let cleanupResize: (() => void) | null = null

function startCabinResize(axis: ResizeAxis, event: PointerEvent) {
  if (typeof event.button === 'number' && event.button !== 0) return
  event.preventDefault()
  event.stopPropagation()
  cleanupResize?.()

  const rect = cabinEl.value?.getBoundingClientRect()
  const initialW = rect?.width || effectiveCabinWidth.value
  const initialH = rect?.height || effectiveCabinHeight.value
  const originX = event.clientX
  const originY = event.clientY
  const isLeftAligned = alignsLeft.value
  const isBelowOrb = opensBelow.value
  resizing.value = true

  const onMove = (ev: PointerEvent) => {
    const dx = ev.clientX - originX
    const dy = ev.clientY - originY
    if (axis === 'x' || axis === 'xy') {
      const rawW = isLeftAligned ? initialW + dx : initialW - dx
      cabinWidth.value = clamp(rawW, Math.min(MIN_CABIN_WIDTH, maxAvailableWidth.value), maxAvailableWidth.value)
    }
    if (axis === 'y' || axis === 'xy') {
      const rawH = isBelowOrb ? initialH + dy : initialH - dy
      cabinHeight.value = clamp(rawH, Math.min(MIN_CABIN_HEIGHT, maxAvailableHeight.value), maxAvailableHeight.value)
    }
  }

  const onEnd = () => {
    resizing.value = false
    persistSize()
    cleanupResize?.()
    cleanupResize = null
  }

  window.addEventListener('pointermove', onMove)
  window.addEventListener('pointerup', onEnd)
  window.addEventListener('pointercancel', onEnd)
  cleanupResize = () => {
    window.removeEventListener('pointermove', onMove)
    window.removeEventListener('pointerup', onEnd)
    window.removeEventListener('pointercancel', onEnd)
  }
}

const dockStyle = computed(() => ({
  right: `${rightOffset.value}px`,
  bottom: `${bottomOffset.value}px`,
}))

const cabinStyle = computed(() => {
  const panelW = effectiveCabinWidth.value
  const panelH = effectiveCabinHeight.value
  const maxHorizOffset = Math.max(EDGE_MARGIN, viewportWidth.value - panelW - EDGE_MARGIN)
  const horizontal = alignsLeft.value
    ? { left: `${clamp(viewportWidth.value - rightOffset.value - ORB_SIZE, EDGE_MARGIN, maxHorizOffset)}px` }
    : { right: `${clamp(rightOffset.value, EDGE_MARGIN, maxHorizOffset)}px` }

  const vertical = opensBelow.value
    ? { top: `${viewportHeight.value - bottomOffset.value + 12}px` }
    : { bottom: `${bottomOffset.value + ORB_SIZE + 12}px` }

  return {
    ...horizontal,
    ...vertical,
    width: `${Math.round(panelW)}px`,
    height: `${Math.round(panelH)}px`,
    '--cabin-origin': `${opensBelow.value ? 'top' : 'bottom'} ${alignsLeft.value ? 'left' : 'right'}`,
    '--cabin-shift-y': opensBelow.value ? '-16px' : '16px',
  }
})

const pillLabel = computed(() => {
  if (props.working) return props.statusText || tr('创作助手正在工作…')
  if (props.badgeCount > 0) return props.statusText || tr('有待确认的生成方案')
  return ''
})

function focusTrigger() {
  orbButton.value?.focus()
}

defineExpose({ focusTrigger })

onMounted(() => {
  void refreshPublicSiteSettings()
  handleResize()
  readStoredPosition()
  readStoredSize()
  window.addEventListener('resize', handleResize)
  window.addEventListener('keydown', handleKeydown)
})

onBeforeUnmount(() => {
  clearLongPressTimer()
  cleanupResize?.()
  window.removeEventListener('resize', handleResize)
  window.removeEventListener('keydown', handleKeydown)
})
</script>

<template>
  <Transition name="floating-assistant-cabin">
    <div
      v-if="open"
      ref="cabinEl"
      class="floating-assistant-cabin"
      :class="{
        'is-resizing': resizing,
        'is-align-left': alignsLeft,
        'is-opens-below': opensBelow,
      }"
      :style="cabinStyle"
      data-floating-assistant-cabin="true"
    >
      <div
        class="floating-assistant-resizer floating-assistant-resizer--x"
        data-resize-axis="x"
        :title="tr('拖动调整大小，双击恢复默认尺寸')"
        aria-hidden="true"
        @pointerdown="startCabinResize('x', $event)"
        @dblclick="resetCabinSize"
      />
      <div
        class="floating-assistant-resizer floating-assistant-resizer--y"
        data-resize-axis="y"
        :title="tr('拖动调整大小，双击恢复默认尺寸')"
        aria-hidden="true"
        @pointerdown="startCabinResize('y', $event)"
        @dblclick="resetCabinSize"
      />
      <div
        class="floating-assistant-resizer floating-assistant-resizer--corner"
        data-resize-axis="xy"
        :title="tr('拖动调整大小，双击恢复默认尺寸')"
        aria-hidden="true"
        @pointerdown="startCabinResize('xy', $event)"
        @dblclick="resetCabinSize"
      >
        <i />
      </div>
      <slot />
    </div>
  </Transition>

  <div
    class="floating-assistant-dock"
    :class="{ 'is-pill-right': pillOnRight, 'is-dragging': dragging }"
    :style="dockStyle"
  >
    <Transition name="floating-assistant-pill">
      <button
        v-if="!open && pillLabel"
        type="button"
        class="floating-assistant-pill"
        :class="{ 'is-working': working }"
        @click="emit('update:open', true)"
      >
        <Sparkles class="floating-assistant-pill__icon" :size="14" aria-hidden="true" />
        <span class="floating-assistant-pill__text">{{ pillLabel }}</span>
        <span v-if="working" class="floating-assistant-pill__dots" aria-hidden="true"><i /><i /><i /></span>
      </button>
    </Transition>

    <button
      ref="orbButton"
      type="button"
      class="floating-assistant-orb"
      :class="{ 'is-open': open, 'is-working': working, 'is-dragging': dragging }"
      :aria-expanded="open"
      :title="open ? tr('收起创作助手 (⌘J · 长按可拖动)') : tr('打开创作助手 (⌘J · 长按可拖动)')"
      @pointerdown="onPointerDown"
      @pointermove="onPointerMove"
      @pointerup="finishPointerInteraction"
      @pointercancel="finishPointerInteraction"
      @click="onTriggerClick"
    >
      <span v-if="working && !open" class="floating-assistant-orb__ripple" aria-hidden="true" />
      <span v-if="working" class="floating-assistant-orb__aurora" aria-hidden="true" />

      <span class="floating-assistant-orb__core" :class="{ 'has-custom-logo': hasCustomLogo && !open }">
        <X v-if="open" class="floating-assistant-orb__close-icon" :size="20" aria-hidden="true" />
        <img
          v-else
          :src="assistantLogoUrl"
          alt=""
          draggable="false"
          class="floating-assistant-orb__mascot"
          :class="{ 'is-custom-logo': hasCustomLogo }"
          @error="handleLogoError"
        />
      </span>

      <span v-if="working && !open" class="floating-assistant-orb__spark" aria-hidden="true">
        <Sparkles :size="11" />
      </span>
      <span v-else-if="!open && badgeCount > 0" class="floating-assistant-orb__badge" aria-hidden="true">
        {{ badgeCount }}
      </span>

      <span class="floating-assistant-orb__sr">{{ tr('创作助手') }}</span>
    </button>
  </div>
</template>

<style scoped>
.floating-assistant-cabin {
  position: fixed;
  z-index: 48;
  min-width: 280px;
  min-height: 320px;
  transform-origin: var(--cabin-origin, bottom right);
  will-change: transform, opacity;
}

.floating-assistant-cabin.is-resizing {
  user-select: none;
  transition: none !important;
}

.floating-assistant-resizer {
  position: absolute;
  z-index: 12;
  touch-action: none;
}

.floating-assistant-resizer--x {
  top: 20px;
  bottom: 20px;
  left: -5px;
  width: 10px;
  cursor: ew-resize;
}

.floating-assistant-cabin.is-align-left .floating-assistant-resizer--x {
  left: auto;
  right: -5px;
}

.floating-assistant-resizer--x::after,
.floating-assistant-resizer--y::after {
  content: '';
  position: absolute;
  border-radius: 999px;
  background: var(--app-accent);
  opacity: 0;
  transition: opacity 0.16s ease;
}

.floating-assistant-resizer--x::after {
  top: 50%;
  left: 4px;
  width: 3px;
  height: 44px;
  transform: translateY(-50%);
}

.floating-assistant-resizer--y {
  left: 20px;
  right: 20px;
  top: -5px;
  height: 10px;
  cursor: ns-resize;
}

.floating-assistant-cabin.is-opens-below .floating-assistant-resizer--y {
  top: auto;
  bottom: -5px;
}

.floating-assistant-resizer--y::after {
  left: 50%;
  top: 4px;
  width: 44px;
  height: 3px;
  transform: translateX(-50%);
}

.floating-assistant-resizer--x:hover::after,
.floating-assistant-resizer--y:hover::after,
.floating-assistant-cabin.is-resizing .floating-assistant-resizer--x::after,
.floating-assistant-cabin.is-resizing .floating-assistant-resizer--y::after {
  opacity: 0.72;
}

.floating-assistant-resizer--corner {
  top: -4px;
  left: -4px;
  width: 22px;
  height: 22px;
  display: grid;
  place-items: center;
  cursor: nwse-resize;
}

.floating-assistant-cabin.is-align-left:not(.is-opens-below) .floating-assistant-resizer--corner {
  left: auto;
  right: -4px;
  cursor: nesw-resize;
}

.floating-assistant-cabin.is-opens-below:not(.is-align-left) .floating-assistant-resizer--corner {
  top: auto;
  bottom: -4px;
  cursor: nesw-resize;
}

.floating-assistant-cabin.is-opens-below.is-align-left .floating-assistant-resizer--corner {
  top: auto;
  bottom: -4px;
  left: auto;
  right: -4px;
  cursor: nwse-resize;
}

.floating-assistant-resizer--corner i {
  width: 11px;
  height: 11px;
  border-top: 2px solid color-mix(in srgb, var(--app-accent) 62%, var(--app-text-muted));
  border-left: 2px solid color-mix(in srgb, var(--app-accent) 62%, var(--app-text-muted));
  border-top-left-radius: 7px;
  opacity: 0.35;
  transition: opacity 0.16s ease, transform 0.16s ease;
}

.floating-assistant-cabin.is-align-left:not(.is-opens-below) .floating-assistant-resizer--corner i {
  transform: rotate(90deg);
}

.floating-assistant-cabin.is-opens-below:not(.is-align-left) .floating-assistant-resizer--corner i {
  transform: rotate(-90deg);
}

.floating-assistant-cabin.is-opens-below.is-align-left .floating-assistant-resizer--corner i {
  transform: rotate(180deg);
}

.floating-assistant-resizer--corner:hover i,
.floating-assistant-cabin.is-resizing .floating-assistant-resizer--corner i {
  opacity: 0.95;
}

.floating-assistant-cabin-enter-active {
  transition:
    opacity 0.26s cubic-bezier(0.22, 1, 0.36, 1),
    transform 0.34s cubic-bezier(0.22, 1, 0.36, 1);
}

.floating-assistant-cabin-leave-active {
  transition:
    opacity 0.18s ease-in,
    transform 0.22s cubic-bezier(0.4, 0, 0.2, 1);
}

.floating-assistant-cabin-enter-from,
.floating-assistant-cabin-leave-to {
  opacity: 0;
  transform: translateY(var(--cabin-shift-y, 16px)) scale(0.76);
}

.floating-assistant-dock {
  position: fixed;
  z-index: 50;
  display: flex;
  align-items: center;
  gap: 10px;
  pointer-events: none;
}

.floating-assistant-dock.is-pill-right {
  flex-direction: row-reverse;
}

.floating-assistant-pill,
.floating-assistant-orb {
  pointer-events: auto;
}

.floating-assistant-pill {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  max-width: min(260px, calc(100vw - 112px));
  padding: 7px 13px;
  color: var(--app-text);
  border: 1px solid color-mix(in srgb, var(--app-accent) 36%, var(--app-border-strong));
  border-radius: 999px;
  background: color-mix(in srgb, var(--app-surface-raised) 94%, transparent);
  box-shadow:
    0 12px 28px rgb(15 18 32 / 18%),
    0 0 0 1px color-mix(in srgb, var(--app-accent) 12%, transparent);
  backdrop-filter: blur(14px);
  font-size: 12px;
  font-weight: 600;
  line-height: 1.3;
  cursor: pointer;
  transition: transform 0.2s cubic-bezier(0.22, 1, 0.36, 1), border-color 0.2s ease;
}

.floating-assistant-pill:hover {
  transform: translateY(-1px) scale(1.02);
  border-color: var(--app-accent);
}

.floating-assistant-pill:focus-visible {
  outline: 2px solid var(--app-accent);
  outline-offset: 2px;
}

.floating-assistant-pill__icon {
  flex: none;
  color: var(--app-accent);
}

.floating-assistant-pill.is-working .floating-assistant-pill__icon {
  animation: orb-sparkle-pulse 1.5s ease-in-out infinite;
}

.floating-assistant-pill__text {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.floating-assistant-pill__dots {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  flex: none;
}

.floating-assistant-pill__dots i {
  width: 4px;
  height: 4px;
  border-radius: 999px;
  background: var(--app-accent);
  animation: orb-dot-wave 1.2s ease-in-out infinite;
}

.floating-assistant-pill__dots i:nth-child(2) {
  animation-delay: 0.18s;
}

.floating-assistant-pill__dots i:nth-child(3) {
  animation-delay: 0.36s;
}

.floating-assistant-pill-enter-active,
.floating-assistant-pill-leave-active {
  transition: opacity 0.22s ease, transform 0.26s cubic-bezier(0.22, 1, 0.36, 1);
}

.floating-assistant-pill-enter-from,
.floating-assistant-pill-leave-to {
  opacity: 0;
  transform: translateX(8px) scale(0.92);
}

.floating-assistant-orb {
  position: relative;
  display: grid;
  place-items: center;
  width: 56px;
  height: 56px;
  padding: 0;
  border: 0;
  border-radius: 999px;
  color: #fff;
  background: transparent;
  cursor: pointer;
  user-select: none;
  touch-action: none;
  -webkit-tap-highlight-color: transparent;
  transition: transform 0.26s cubic-bezier(0.22, 1, 0.36, 1);
}

.floating-assistant-orb__core {
  position: relative;
  z-index: 2;
  display: grid;
  place-items: center;
  width: 100%;
  height: 100%;
  border-radius: 999px;
  background: linear-gradient(145deg, #986cf8, #7253f2);
  box-shadow:
    0 0 0 4px rgb(139 92 246 / 26%),
    0 14px 30px rgb(104 75 235 / 38%);
  transition:
    background 0.24s ease,
    color 0.24s ease,
    box-shadow 0.24s ease,
    transform 0.24s cubic-bezier(0.22, 1, 0.36, 1);
}

.floating-assistant-orb__core.has-custom-logo {
  overflow: hidden;
  background: var(--app-surface-raised);
  box-shadow:
    0 0 0 4px color-mix(in srgb, var(--app-accent) 24%, transparent),
    inset 0 0 0 1px var(--app-border),
    0 14px 30px rgb(12 15 28 / 26%);
}

.floating-assistant-orb.is-open .floating-assistant-orb__core {
  color: var(--app-text);
  background: var(--app-surface-raised);
  box-shadow:
    inset 0 0 0 1px var(--app-border-strong),
    0 12px 28px rgb(12 15 28 / 24%);
}

.floating-assistant-orb:hover:not(.is-dragging) {
  transform: scale(1.06);
}

.floating-assistant-orb:active:not(.is-dragging) {
  transform: scale(0.95);
}

.floating-assistant-orb.is-dragging {
  cursor: grabbing;
  transform: scale(1.1);
}

.floating-assistant-orb.is-dragging .floating-assistant-orb__core {
  box-shadow:
    0 0 0 6px color-mix(in srgb, var(--app-accent) 38%, transparent),
    0 20px 42px rgb(12 15 28 / 38%);
}

.floating-assistant-orb:focus-visible {
  outline: none;
}

.floating-assistant-orb:focus-visible .floating-assistant-orb__core {
  box-shadow:
    0 0 0 3px var(--app-surface),
    0 0 0 6px var(--app-accent),
    0 14px 30px rgb(12 15 28 / 28%);
}

.floating-assistant-orb__mascot {
  width: 39px;
  height: 39px;
  object-fit: contain;
  pointer-events: none;
  filter: drop-shadow(0 2px 4px rgb(12 15 28 / 26%));
  transition: transform 0.24s cubic-bezier(0.22, 1, 0.36, 1);
}

.floating-assistant-orb__mascot.is-custom-logo {
  width: 100%;
  height: 100%;
  border-radius: 999px;
  object-fit: cover;
  filter: none;
}

.floating-assistant-orb:hover:not(.is-dragging) .floating-assistant-orb__mascot {
  transform: scale(1.1) translateY(-1px);
}

.floating-assistant-orb:hover:not(.is-dragging) .floating-assistant-orb__mascot.is-custom-logo {
  transform: scale(1.04);
}

.floating-assistant-orb.is-working:not(.is-open) .floating-assistant-orb__mascot {
  animation: orb-cat-work 1.6s ease-in-out infinite;
}

.floating-assistant-orb__close-icon {
  transition: transform 0.22s cubic-bezier(0.22, 1, 0.36, 1);
}

.floating-assistant-orb.is-open:hover .floating-assistant-orb__close-icon {
  transform: rotate(90deg);
}

.floating-assistant-orb__aurora {
  position: absolute;
  inset: -4px;
  z-index: 1;
  border-radius: 999px;
  background: conic-gradient(
    from 0deg,
    transparent 0deg,
    color-mix(in srgb, var(--app-accent) 35%, transparent) 60deg,
    #38bdf8 150deg,
    #c084fc 235deg,
    #f472b6 305deg,
    transparent 360deg
  );
  mask: radial-gradient(farthest-side, transparent calc(100% - 3.5px), #000 calc(100% - 3px));
  -webkit-mask: radial-gradient(farthest-side, transparent calc(100% - 3.5px), #000 calc(100% - 3px));
  animation: orb-spin 1.5s linear infinite;
  pointer-events: none;
}

.floating-assistant-orb__ripple {
  position: absolute;
  inset: -2px;
  z-index: 0;
  border-radius: 999px;
  background: color-mix(in srgb, var(--app-accent) 36%, transparent);
  animation: orb-ripple 2s cubic-bezier(0, 0, 0.2, 1) infinite;
  pointer-events: none;
}

.floating-assistant-orb__spark {
  position: absolute;
  top: -3px;
  right: -3px;
  z-index: 3;
  display: grid;
  place-items: center;
  width: 20px;
  height: 20px;
  border-radius: 999px;
  color: #fff;
  border: 2px solid var(--app-surface);
  background: linear-gradient(135deg, #10b981, #38bdf8);
  box-shadow: 0 4px 10px rgb(16 185 129 / 40%);
  animation: orb-sparkle-pulse 1.5s ease-in-out infinite;
  pointer-events: none;
}

.floating-assistant-orb__badge {
  position: absolute;
  top: -2px;
  right: -2px;
  z-index: 3;
  display: grid;
  place-items: center;
  min-width: 19px;
  height: 19px;
  padding: 0 5px;
  border-radius: 999px;
  color: #fff;
  border: 2px solid var(--app-surface);
  background: #10b981;
  font-size: 10px;
  font-weight: 700;
  line-height: 1;
  pointer-events: none;
}

.floating-assistant-orb__sr {
  position: absolute;
  width: 1px;
  height: 1px;
  padding: 0;
  margin: -1px;
  overflow: hidden;
  clip: rect(0, 0, 0, 0);
  white-space: nowrap;
  border: 0;
}

@keyframes orb-spin {
  to {
    transform: rotate(360deg);
  }
}

@keyframes orb-ripple {
  0% {
    transform: scale(0.96);
    opacity: 0.72;
  }
  75%,
  100% {
    transform: scale(1.42);
    opacity: 0;
  }
}

@keyframes orb-cat-work {
  0%,
  100% {
    transform: translateY(0) rotate(0deg) scale(1);
  }
  30% {
    transform: translateY(-3px) rotate(-5deg) scale(1.06);
  }
  65% {
    transform: translateY(-2px) rotate(5deg) scale(1.05);
  }
}

@keyframes orb-sparkle-pulse {
  0%,
  100% {
    transform: scale(1);
    opacity: 1;
  }
  50% {
    transform: scale(1.16);
    opacity: 0.86;
  }
}

@keyframes orb-dot-wave {
  0%,
  80%,
  100% {
    transform: translateY(0);
    opacity: 0.45;
  }
  40% {
    transform: translateY(-3px);
    opacity: 1;
  }
}

@media (prefers-reduced-motion: reduce) {
  .floating-assistant-cabin-enter-active,
  .floating-assistant-cabin-leave-active,
  .floating-assistant-pill-enter-active,
  .floating-assistant-pill-leave-active,
  .floating-assistant-orb,
  .floating-assistant-orb__core,
  .floating-assistant-orb__mascot,
  .floating-assistant-orb__close-icon {
    transition: none;
  }
  .floating-assistant-orb__aurora,
  .floating-assistant-orb__ripple,
  .floating-assistant-orb__spark,
  .floating-assistant-orb.is-working:not(.is-open) .floating-assistant-orb__mascot,
  .floating-assistant-pill.is-working .floating-assistant-pill__icon,
  .floating-assistant-pill__dots i {
    animation: none;
  }
}
</style>
