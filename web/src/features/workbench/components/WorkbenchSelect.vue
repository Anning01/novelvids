<script setup lang="ts">
import { tr } from '@/i18n'

import { ArrowDownWideNarrow, Check, ChevronDown, ChevronLeft, ChevronRight } from 'lucide-vue-next'
import type { Component } from 'vue'
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { claimExclusivePopover } from '@/shared/exclusivePopover'
import { tokenizePricingDetail, type DiscountTone, type PopularityTone } from '@/shared/groupedModelOptions'

const props = defineProps<{
  modelValue: string
  options: Array<{
    label: string
    value: string
    disabled?: boolean
    icon?: Component
    description?: string
    searchKeywords?: string
    groupKey?: string
    groupName?: string
    discountBadge?: string
    discountTone?: DiscountTone
    discountSort?: number
    billingModeBadge?: string
    pricingDetail?: string
    perkNote?: string
    priceBadge?: string
    isDefault?: boolean
    popularityBadge?: string
    popularityTone?: PopularityTone
  }>
  label: string
  placeholder?: string
  iconOnly?: boolean
  fallbackIcon?: Component
  disabled?: boolean
}>()

const emit = defineEmits<{ 'update:modelValue': [value: string] }>()
const container = ref<HTMLElement | null>(null)
const pillsEl = ref<HTMLElement | null>(null)
const open = ref(false)
const openAbove = ref(false)
const search = ref('')
const activeGroup = ref('')
const sortByDiscount = ref(false)
const canScrollLeft = ref(false)
const canScrollRight = ref(false)
const isDraggingPills = ref(false)
let suppressNextPillClick = false
let cleanupPillDrag: (() => void) | null = null
const exclusiveSource = Symbol('workbench-select')
let releaseExclusive: (() => void) | null = null
const selectedOption = computed(() => props.options.find(option => option.value === props.modelValue))
const hasGroupedOptions = computed(() => props.options.some(option => Boolean(option.groupName || option.priceBadge || option.pricingDetail || option.discountBadge)))
const showSearch = computed(() => hasGroupedOptions.value && props.options.length >= 4)
const hasDiscountSorting = computed(() => hasGroupedOptions.value && props.options.filter(o => typeof o.discountSort === 'number').length >= 2)

const distinctGroups = computed(() => {
  if (!hasGroupedOptions.value) return []
  const map = new Map<string, { key: string; name: string; shortDiscount: string; tone: DiscountTone; count: number }>()
  for (const opt of props.options) {
    if (!opt.groupName) continue
    const key = opt.groupKey || opt.groupName
    const existing = map.get(key)
    if (existing) {
      existing.count += 1
    } else {
      map.set(key, {
        key,
        name: opt.groupName,
        shortDiscount: (opt.discountBadge || '').replace(/^官方/, '').replace(/\s*倍率$/, ''),
        tone: opt.discountTone || 'neutral',
        count: 1,
      })
    }
  }
  return map.size >= 2 ? [...map.values()] : []
})

const filteredOptions = computed(() => {
  const kw = search.value.trim().toLocaleLowerCase()
  const base = props.options.filter(opt => {
    if (activeGroup.value) {
      const key = opt.groupKey || opt.groupName || ''
      if (key !== activeGroup.value) return false
    }
    if (!kw) return true
    const text = [opt.label, opt.searchKeywords, opt.description, opt.groupName, opt.discountBadge, opt.billingModeBadge, opt.pricingDetail, opt.perkNote, opt.priceBadge, opt.popularityBadge].filter(Boolean).join(' ').toLocaleLowerCase()
    return text.includes(kw)
  })
  if (!sortByDiscount.value) return base
  return [...base].sort((a, b) => (a.discountSort ?? 999) - (b.discountSort ?? 999))
})

function updatePlacement() {
  const trigger = container.value?.querySelector<HTMLElement>('.workbench-select__trigger')
  const boundary = container.value?.closest<HTMLElement>('.workbench-prompt-panel')
  if (!trigger) return
  const triggerRect = trigger.getBoundingClientRect()
  const boundaryRect = boundary?.getBoundingClientRect()
  const scale = trigger.offsetHeight > 0 ? triggerRect.height / trigger.offsetHeight : 1
  const rawMax = hasGroupedOptions.value ? 392 : 260
  const perItem = hasGroupedOptions.value ? 66 : 34
  const menuHeight = (Math.min(props.options.length * perItem + (hasGroupedOptions.value ? 84 : 12), rawMax) + 5) * scale
  const lowerBoundary = Math.min(window.innerHeight, boundaryRect?.bottom ?? window.innerHeight)
  const upperBoundary = Math.max(0, hasGroupedOptions.value ? 16 : (boundaryRect?.top ?? 0))
  const spaceBelow = lowerBoundary - triggerRect.bottom
  const spaceAbove = triggerRect.top - upperBoundary
  openAbove.value = spaceBelow < menuHeight && spaceAbove > spaceBelow
}

function beginExclusiveSession() {
  releaseExclusive?.()
  releaseExclusive = claimExclusivePopover(exclusiveSource, close)
}

function toggle() {
  if (props.disabled) return
  if (open.value) {
    close()
    return
  }
  search.value = ''
  activeGroup.value = ''
  updatePlacement()
  beginExclusiveSession()
  open.value = true
  nextTick(() => {
    updatePillsScroll()
    if (typeof requestAnimationFrame === 'function') requestAnimationFrame(updatePillsScroll)
  })
}

function select(value: string) {
  emit('update:modelValue', value)
  close()
}

function close() {
  cleanupPillDrag?.()
  cleanupPillDrag = null
  isDraggingPills.value = false
  open.value = false
  releaseExclusive?.()
  releaseExclusive = null
}

function handleFocusOut(event: FocusEvent) {
  const next = event.relatedTarget as Node | null
  if (!next || !container.value?.contains(next)) close()
}

async function openAndFocus(last = false) {
  if (props.disabled) return
  search.value = ''
  activeGroup.value = ''
  updatePlacement()
  beginExclusiveSession()
  open.value = true
  await nextTick()
  updatePillsScroll()
  const options = [...(container.value?.querySelectorAll<HTMLButtonElement>('[role="option"]:not(:disabled)') ?? [])]
  const selected = options.find(option => option.ariaSelected === 'true')
  ;(selected ?? options[last ? options.length - 1 : 0])?.focus()
}

function moveOptionFocus(event: KeyboardEvent, direction: 1 | -1) {
  const options = [...(container.value?.querySelectorAll<HTMLButtonElement>('[role="option"]:not(:disabled)') ?? [])]
  if (!options.length) return
  const index = options.indexOf(document.activeElement as HTMLButtonElement)
  options[(index + direction + options.length) % options.length]?.focus()
  event.preventDefault()
}

function closeAndFocus() {
  close()
  container.value?.querySelector<HTMLButtonElement>('.workbench-select__trigger')?.focus()
}

function updatePillsScroll() {
  const el = pillsEl.value
  if (!el) {
    canScrollLeft.value = false
    canScrollRight.value = false
    return
  }
  canScrollLeft.value = el.scrollLeft > 2
  canScrollRight.value = el.scrollLeft + el.clientWidth < el.scrollWidth - 2
}

function scrollPills(direction: -1 | 1) {
  const el = pillsEl.value
  if (!el) return
  const step = Math.max(140, Math.round((el.clientWidth || 240) * 0.72))
  const target = Math.max(0, Math.min(Math.max(0, el.scrollWidth - el.clientWidth), el.scrollLeft + direction * step))
  const prevLeft = el.scrollLeft
  if (typeof el.scrollTo === 'function') {
    try {
      el.scrollTo({ left: target, behavior: 'smooth' })
    } catch {
      el.scrollLeft = target
    }
    if (typeof navigator !== 'undefined' && /jsdom/i.test(navigator.userAgent) && el.scrollLeft === prevLeft) {
      el.scrollLeft = target
    }
  } else {
    el.scrollLeft = target
  }
  updatePillsScroll()
  setTimeout(updatePillsScroll, 220)
}

function onSelectPill(key: string, event: MouseEvent) {
  if (suppressNextPillClick) {
    suppressNextPillClick = false
    return
  }
  activeGroup.value = key
  const el = pillsEl.value
  const btn = event.currentTarget as HTMLElement | null
  if (el && btn && el.scrollWidth > el.clientWidth) {
    const target = Math.max(0, Math.min(el.scrollWidth - el.clientWidth, btn.offsetLeft - el.clientWidth / 2 + btn.offsetWidth / 2))
    if (typeof el.scrollTo === 'function') {
      try { el.scrollTo({ left: target, behavior: 'smooth' }) } catch { el.scrollLeft = target }
    } else {
      el.scrollLeft = target
    }
    setTimeout(updatePillsScroll, 220)
  }
}

function onPillsPointerDown(event: PointerEvent) {
  if (event.button !== 0) return
  const el = pillsEl.value
  if (!el || el.scrollWidth <= el.clientWidth) return
  cleanupPillDrag?.()
  const startX = event.clientX
  const startScrollLeft = el.scrollLeft
  let moved = false

  const onMove = (ev: PointerEvent) => {
    const dx = ev.clientX - startX
    if (!moved && Math.abs(dx) <= 4) return
    moved = true
    isDraggingPills.value = true
    el.scrollLeft = startScrollLeft - dx
    updatePillsScroll()
  }
  const onUp = () => {
    cleanupPillDrag?.()
    cleanupPillDrag = null
    isDraggingPills.value = false
    if (moved) {
      suppressNextPillClick = true
      setTimeout(() => { suppressNextPillClick = false }, 80)
    }
  }
  window.addEventListener('pointermove', onMove)
  window.addEventListener('pointerup', onUp)
  window.addEventListener('pointercancel', onUp)
  cleanupPillDrag = () => {
    window.removeEventListener('pointermove', onMove)
    window.removeEventListener('pointerup', onUp)
    window.removeEventListener('pointercancel', onUp)
  }
}

function onPillsWheel(event: WheelEvent) {
  const el = event.currentTarget as HTMLElement | null
  if (!el || el.scrollWidth <= el.clientWidth) return
  const delta = Math.abs(event.deltaY) > Math.abs(event.deltaX) ? event.deltaY : event.deltaX
  if (delta !== 0) {
    event.preventDefault()
    el.scrollLeft += delta
    updatePillsScroll()
  }
}

watch(pillsEl, (el, _, onCleanup) => {
  updatePillsScroll()
  if (!el || typeof ResizeObserver === 'undefined') return
  const ro = new ResizeObserver(() => updatePillsScroll())
  ro.observe(el)
  onCleanup(() => ro.disconnect())
})

onBeforeUnmount(close)
watch(() => props.disabled, value => { if (value) close() })
</script>

<template>
  <div
    ref="container"
    class="workbench-select nodrag nowheel"
    :class="{ 'is-open': open, 'is-above': openAbove }"
    @focusout="handleFocusOut"
    @pointerdown.stop
    @click.stop
    @wheel.stop
  >
    <button
      type="button"
      class="workbench-select__trigger nodrag nowheel"
      :aria-label="label"
      :title="selectedOption?.groupName ? `${selectedOption.label} (${selectedOption.groupName})` : (selectedOption?.label || label)"
      aria-haspopup="listbox"
      :aria-expanded="open"
      :disabled="disabled"
      :data-state="open ? 'open' : 'closed'"
      @click="toggle"
      @keydown.down.stop.prevent="openAndFocus()"
      @keydown.up.stop.prevent="openAndFocus(true)"
      @keydown.esc.stop.prevent="close"
    >
      <component
        :is="selectedOption?.icon || fallbackIcon"
        v-if="iconOnly && (selectedOption?.icon || fallbackIcon)"
        :size="18"
        aria-hidden="true"
      />
      <span v-else :class="{ 'is-placeholder': !selectedOption }">{{ selectedOption?.label || placeholder || tr('请选择') }}</span>
      <ChevronDown v-if="!iconOnly" :size="15" aria-hidden="true" />
    </button>
    <div
      v-if="open"
      class="workbench-select__content workbench-scroll-region nowheel"
      :class="{ 'is-above': openAbove, 'is-grouped': hasGroupedOptions }"
      role="listbox"
      :aria-label="tr('{p0}选项', { p0: label })"
      @keydown.down.stop="moveOptionFocus($event, 1)"
      @keydown.up.stop="moveOptionFocus($event, -1)"
      @keydown.home.stop.prevent="openAndFocus()"
      @keydown.end.stop.prevent="openAndFocus(true)"
      @keydown.esc.stop.prevent="closeAndFocus"
    >
      <div v-if="showSearch || hasDiscountSorting || distinctGroups.length" class="workbench-select__filters">
        <div v-if="showSearch || hasDiscountSorting" class="workbench-select__search-row">
          <input
            v-if="showSearch"
            v-model="search"
            type="search"
            class="workbench-select__search nodrag"
            :placeholder="tr('搜索模型、渠道分组或价格…')"
            @keydown.stop
          />
          <button
            v-if="hasDiscountSorting"
            type="button"
            class="workbench-select__sort"
            :class="{ 'is-active': sortByDiscount }"
            :title="tr('按官方折扣从低到高排序')"
            @pointerdown.prevent
            @click.stop="sortByDiscount = !sortByDiscount"
          >
            <ArrowDownWideNarrow :size="12" aria-hidden="true" />
            <span>{{ tr('折扣优先') }}</span>
          </button>
        </div>
        <div
          v-if="distinctGroups.length"
          class="workbench-select__pills-bar"
          :class="{
            'has-overflow': canScrollLeft || canScrollRight,
            'can-scroll-left': canScrollLeft,
            'can-scroll-right': canScrollRight,
          }"
        >
          <button
            v-if="canScrollLeft || canScrollRight"
            type="button"
            class="workbench-select__pills-nav workbench-select__pills-nav--prev"
            :disabled="!canScrollLeft"
            :aria-label="tr('向左滑动分组')"
            :title="tr('向左滑动分组')"
            @pointerdown.prevent
            @click.stop="scrollPills(-1)"
          ><ChevronLeft :size="14" aria-hidden="true" /></button>
          <div
            ref="pillsEl"
            class="workbench-select__pills"
            :class="{ 'is-dragging': isDraggingPills }"
            @wheel="onPillsWheel"
            @scroll.passive="updatePillsScroll"
            @pointerdown="onPillsPointerDown"
          >
            <button
              type="button"
              class="workbench-select__pill"
              :class="{ 'is-active': !activeGroup }"
              @pointerdown.prevent
              @click.stop="onSelectPill('', $event)"
            >{{ tr('全部') }}</button>
            <button
              v-for="grp in distinctGroups"
              :key="grp.key"
              type="button"
              class="workbench-select__pill"
              :class="{ 'is-active': activeGroup === grp.key }"
              :title="grp.shortDiscount ? `${grp.name} (${grp.shortDiscount})` : grp.name"
              @pointerdown.prevent
              @click.stop="onSelectPill(grp.key, $event)"
            >
              <span class="workbench-select__pill-name">{{ grp.name }}</span>
              <b v-if="grp.shortDiscount" class="workbench-select__pill-discount" :class="`tone-${grp.tone}`">{{ grp.shortDiscount }}</b>
              <em class="workbench-select__pill-count">{{ grp.count }}</em>
            </button>
          </div>
          <button
            v-if="canScrollLeft || canScrollRight"
            type="button"
            class="workbench-select__pills-nav workbench-select__pills-nav--next"
            :disabled="!canScrollRight"
            :aria-label="tr('向右滑动分组')"
            :title="tr('向右滑动分组')"
            @pointerdown.prevent
            @click.stop="scrollPills(1)"
          ><ChevronRight :size="14" aria-hidden="true" /></button>
        </div>
      </div>
      <button
        v-for="option in filteredOptions"
        :key="option.value"
        type="button"
        class="workbench-select__item"
        :class="{ 'is-rich': Boolean(option.pricingDetail || option.discountBadge || option.groupName || option.popularityBadge) }"
        role="option"
        :disabled="option.disabled"
        :aria-selected="option.value === modelValue"
        :data-state="option.value === modelValue ? 'checked' : 'unchecked'"
        @pointerdown.prevent
        @click="select(option.value)"
      >
        <span v-if="option.pricingDetail || option.discountBadge || option.popularityBadge" class="workbench-select__rich-card">
          <span class="workbench-select__rich-head">
            <span class="workbench-select__rich-title-wrap">
              <span class="workbench-select__rich-title">{{ option.label }}</span>
              <span v-if="option.isDefault" class="workbench-select__default-badge">★ {{ tr('默认') }}</span>
              <span
                v-if="option.popularityBadge"
                class="workbench-select__hot-badge"
                :class="`is-${option.popularityTone || 'hot'}`"
              >{{ tr(option.popularityBadge) }}</span>
            </span>
            <span class="workbench-select__rich-head-right">
              <span v-if="option.discountBadge" class="workbench-select__discount" :class="`tone-${option.discountTone || 'neutral'}`">{{ option.discountBadge }}</span>
              <Check v-if="option.value === modelValue" :size="14" aria-hidden="true" />
            </span>
          </span>
          <span v-if="option.billingModeBadge || option.pricingDetail" class="workbench-select__rich-pricing">
            <b v-if="option.billingModeBadge" class="workbench-select__billing">{{ option.billingModeBadge }}</b>
            <span class="workbench-select__pricing-tokens">
              <span v-for="(tok, idx) in tokenizePricingDetail(option.pricingDetail)" :key="idx" :class="`wb-tok--${tok.kind}`">{{ tok.text }}</span>
            </span>
          </span>
          <small v-if="option.groupName || option.perkNote" class="workbench-select__rich-sub">
            <span v-if="option.groupName" class="workbench-select__rich-group">{{ option.groupName }}</span>
            <span v-if="option.perkNote" class="workbench-select__rich-perk">{{ option.perkNote }}</span>
          </small>
        </span>
        <template v-else>
          <span class="workbench-select__option">
            <component :is="option.icon" v-if="option.icon" :size="16" aria-hidden="true" />
            <span class="workbench-select__option-label">
              {{ option.label }}<span v-if="option.isDefault" class="workbench-select__default">★</span><small v-if="option.description" class="workbench-select__description">{{ option.description }}</small>
            </span>
          </span>
          <Check v-if="option.value === modelValue" :size="13" aria-hidden="true" />
        </template>
      </button>
    </div>
  </div>
</template>

<style scoped>
.workbench-select__description { margin-left: 8px; font-size: 10px; font-weight: 400; opacity: .78; }
.workbench-select__default { margin-left: 5px; color: #d97706; font-size: 10px; }
.workbench-select__trigger:disabled { opacity: .55; cursor: default; }

.workbench-select__content.is-grouped {
  max-height: min(392px, calc(100vh - 64px)) !important;
  padding: 6px !important;
  border-radius: 12px !important;
  scrollbar-width: none;
}
.workbench-select__content.is-grouped::-webkit-scrollbar {
  display: none;
}

.workbench-select__filters {
  position: sticky;
  top: -6px;
  z-index: 3;
  display: grid;
  min-width: 0;
  max-width: 100%;
  gap: 6px;
  margin: -6px -6px 5px;
  padding: 7px 7px 6px;
  background: var(--app-surface);
  border-bottom: 1px solid var(--app-border, rgb(128 128 128 / 18%));
}

.workbench-select__search-row {
  display: flex;
  gap: 6px;
  align-items: center;
}

.workbench-select__search {
  flex: 1;
  min-width: 0;
  width: 100%;
  height: 32px !important;
  min-height: 32px !important;
  box-sizing: border-box;
  padding: 0 10px !important;
  border: 1px solid var(--app-border, rgb(128 128 128 / 28%));
  border-radius: 7px !important;
  background: var(--app-surface-muted, transparent);
  color: var(--app-text, inherit);
  font-size: 12px !important;
  font-weight: 400;
}
.workbench-select__search:focus-visible {
  outline: 2px solid var(--app-accent);
  outline-offset: -2px;
}

.workbench-select__sort {
  display: inline-flex !important;
  flex: 0 0 auto;
  width: auto !important;
  min-width: 0 !important;
  height: 32px !important;
  min-height: 32px !important;
  box-sizing: border-box;
  align-items: center;
  justify-content: center;
  gap: 4px !important;
  padding: 0 10px !important;
  border: 1px solid var(--app-border, rgb(128 128 128 / 28%));
  border-radius: 7px !important;
  background: var(--app-surface);
  color: var(--app-text-secondary, inherit);
  font-size: 11px !important;
  font-weight: 500 !important;
  cursor: pointer;
  white-space: nowrap;
  transition: border-color .14s ease, color .14s ease, background-color .14s ease;
}
.workbench-select__sort:hover {
  border-color: var(--app-border-strong, currentColor);
  color: var(--app-text, inherit);
}
.workbench-select__sort.is-active {
  border-color: rgb(16 185 129 / 45%);
  color: #047857;
  background: rgb(16 185 129 / 13%);
  font-weight: 600 !important;
}

.workbench-select__pills-bar {
  display: flex;
  align-items: center;
  gap: 4px;
  min-width: 0;
  max-width: 100%;
}

.workbench-select__pills-nav {
  display: inline-flex !important;
  flex: 0 0 auto;
  width: 24px !important;
  min-width: 24px !important;
  max-width: 24px !important;
  height: 24px !important;
  min-height: 24px !important;
  align-items: center;
  justify-content: center;
  padding: 0 !important;
  border: 1px solid var(--app-border-strong, var(--app-border, rgb(128 128 128 / 32%)));
  border-radius: 999px !important;
  background: var(--app-surface);
  color: var(--app-text-secondary, inherit);
  box-shadow: 0 1px 3px rgb(15 23 42 / 7%);
  cursor: pointer;
  transition: border-color .14s ease, color .14s ease, background-color .14s ease, opacity .14s ease;
}
.workbench-select__pills-nav:hover:not(:disabled) {
  border-color: var(--app-accent);
  color: var(--app-accent);
  background: var(--app-accent-soft, rgb(99 102 241 / 10%));
}
.workbench-select__pills-nav:disabled {
  opacity: .32;
  cursor: default;
  box-shadow: none;
}

.workbench-select__pills {
  display: flex;
  flex: 1;
  width: 100%;
  max-width: 100%;
  min-width: 0;
  gap: 5px;
  padding: 1px;
  overflow-x: auto;
  overscroll-behavior-x: contain;
  scrollbar-width: none;
  user-select: none;
}
.workbench-select__pills-bar.has-overflow .workbench-select__pills {
  cursor: grab;
}
.workbench-select__pills.is-dragging {
  cursor: grabbing !important;
}
.workbench-select__pills-bar.can-scroll-left.can-scroll-right .workbench-select__pills {
  -webkit-mask-image: linear-gradient(to right, transparent 0, #000 12px, #000 calc(100% - 12px), transparent 100%);
  mask-image: linear-gradient(to right, transparent 0, #000 12px, #000 calc(100% - 12px), transparent 100%);
}
.workbench-select__pills-bar.can-scroll-right:not(.can-scroll-left) .workbench-select__pills {
  -webkit-mask-image: linear-gradient(to right, #000 0, #000 calc(100% - 14px), transparent 100%);
  mask-image: linear-gradient(to right, #000 0, #000 calc(100% - 14px), transparent 100%);
}
.workbench-select__pills-bar.can-scroll-left:not(.can-scroll-right) .workbench-select__pills {
  -webkit-mask-image: linear-gradient(to right, transparent 0, #000 14px, #000 100%);
  mask-image: linear-gradient(to right, transparent 0, #000 14px, #000 100%);
}
.workbench-select__pills::-webkit-scrollbar { display: none; }

.workbench-select__pill {
  display: inline-flex !important;
  flex: 0 0 auto;
  width: auto !important;
  min-width: 0 !important;
  max-width: 224px;
  height: 25px !important;
  min-height: 25px !important;
  align-items: center;
  justify-content: center;
  gap: 4px !important;
  padding: 0 9px !important;
  border: 1px solid var(--app-border, rgb(128 128 128 / 25%));
  border-radius: 999px !important;
  background: var(--app-surface);
  color: var(--app-text-secondary, inherit);
  font-size: 11px !important;
  font-weight: 500 !important;
  cursor: pointer;
  white-space: nowrap;
}
.workbench-select__pill:hover {
  border-color: var(--app-border-strong, currentColor);
  color: var(--app-text, inherit);
}
.workbench-select__pill.is-active {
  border-color: var(--app-accent);
  color: var(--app-accent);
  background: var(--app-accent-soft, rgb(99 102 241 / 10%));
  font-weight: 600 !important;
}
.workbench-select__pill-name {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.workbench-select__pill-discount {
  flex: 0 0 auto;
  padding: 0 5px;
  border-radius: 999px;
  font-size: 10px;
  font-weight: 600;
  line-height: 1.45;
}
.workbench-select__pill-discount.tone-emerald { color: #047857; background: rgb(16 185 129 / 15%); }
.workbench-select__pill-discount.tone-sky { color: #0369a1; background: rgb(14 165 233 / 15%); }
.workbench-select__pill-discount.tone-amber { color: #b45309; background: rgb(245 158 11 / 16%); }
.workbench-select__pill-discount.tone-neutral { color: var(--app-text-secondary); background: var(--app-surface-muted); }
.workbench-select__pill-count {
  flex: 0 0 auto;
  font-style: normal;
  opacity: .68;
  font-size: 10px;
}

.workbench-select__item.is-rich {
  min-width: 0 !important;
  height: auto !important;
  min-height: 54px !important;
  align-items: flex-start;
  margin-bottom: 2px;
  padding: 8px 10px !important;
  border-radius: 8px !important;
  font-weight: 400 !important;
}

.workbench-select__rich-card {
  display: grid;
  flex: 1;
  min-width: 0;
  gap: 4px;
  text-align: left;
  white-space: normal;
}

.workbench-select__rich-head {
  display: flex;
  min-width: 0;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
}

.workbench-select__rich-title-wrap {
  display: flex;
  min-width: 0;
  flex: 1;
  flex-wrap: wrap;
  align-items: center;
  gap: 5px;
}

.workbench-select__rich-title {
  font-size: 12.5px;
  font-weight: 600;
  line-height: 1.35;
}

.workbench-select__default-badge {
  flex: 0 0 auto;
  padding: 1px 6px;
  border-radius: 999px;
  color: #b45309;
  background: rgb(245 158 11 / 15%);
  font-size: 10px;
  font-weight: 600;
  line-height: 1.4;
}

.workbench-select__hot-badge {
  flex: 0 0 auto;
  padding: 1px 6px;
  border-radius: 999px;
  font-size: 10px;
  font-weight: 600;
  line-height: 1.4;
  white-space: nowrap;
}
.workbench-select__hot-badge.is-hot {
  color: color-mix(in srgb, #ef4444 82%, var(--app-text, #1f2937));
  background: rgb(239 68 68 / 14%);
}
.workbench-select__hot-badge.is-popular {
  color: color-mix(in srgb, #0284c7 82%, var(--app-text, #1f2937));
  background: rgb(14 165 233 / 14%);
}
.workbench-select__hot-badge.is-recommended {
  color: var(--app-accent);
  background: var(--app-accent-soft, rgb(99 102 241 / 12%));
}

.workbench-select__rich-head-right {
  display: inline-flex;
  flex: 0 0 auto;
  align-items: center;
  gap: 5px;
}

.workbench-select__discount {
  flex: 0 0 auto;
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 10.5px;
  font-weight: 700;
  line-height: 1.35;
  white-space: nowrap;
}
.workbench-select__discount.tone-emerald {
  color: #047857;
  background: rgb(16 185 129 / 15%);
  border: 1px solid rgb(16 185 129 / 30%);
}
.workbench-select__discount.tone-sky {
  color: #0369a1;
  background: rgb(14 165 233 / 14%);
  border: 1px solid rgb(14 165 233 / 28%);
}
.workbench-select__discount.tone-amber {
  color: #b45309;
  background: rgb(245 158 11 / 15%);
  border: 1px solid rgb(245 158 11 / 30%);
}
.workbench-select__discount.tone-neutral {
  color: var(--app-text-secondary, inherit);
  background: var(--app-surface-muted, rgb(128 128 128 / 16%));
  border: 1px solid var(--app-border, rgb(128 128 128 / 24%));
}

.workbench-select__rich-pricing {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 5px;
  font-size: 11px;
  line-height: 1.45;
}

.workbench-select__billing {
  flex: 0 0 auto;
  padding: 1px 5px;
  border-radius: 4px;
  color: var(--app-text, inherit);
  background: color-mix(in srgb, var(--app-text, #1f2937) 8%, transparent);
  font-size: 10px;
  font-weight: 600;
  line-height: 1.35;
}

.workbench-select__pricing-tokens {
  min-width: 0;
  color: var(--app-text-secondary, inherit);
}

.wb-tok--amount { color: #059669; font-weight: 700; }
.wb-tok--official { color: var(--app-text-muted, inherit); opacity: .78; font-size: 10px; font-weight: 400; }
.wb-tok--sep { color: var(--app-text-muted, inherit); opacity: .5; }
.wb-tok--text { font-weight: 500; }

.workbench-select__rich-sub {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px 6px;
  color: var(--app-text-muted, inherit);
  opacity: .85;
  font-size: 10.5px;
  line-height: 1.35;
}
.workbench-select__rich-perk {
  color: #0d9488;
  font-weight: 500;
}
.workbench-select__rich-group + .workbench-select__rich-perk::before {
  content: "· ";
  color: var(--app-text-muted, inherit);
  font-weight: 400;
}
</style>
