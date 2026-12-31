<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, useAttrs, watch } from 'vue'
import { ArrowDownWideNarrow, Check, ChevronDown, ChevronLeft, ChevronRight } from 'lucide-vue-next'
import AppButton from './AppButton.vue'
import { tr } from '@/i18n'
import { tokenizePricingDetail, type DiscountTone, type PopularityTone } from '@/shared/groupedModelOptions'

export interface AppSelectOption {
  value: string
  label: string
  image?: string
  separator?: boolean
  sublabel?: string
  searchKeywords?: string
  groupKey?: string
  groupName?: string
  groupPillLabel?: string
  groupBadge?: string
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
}

const GROUPED_MENU_WIDTH = 460
const GROUPED_MENU_MAX_WIDTH = 488

const props = withDefaults(defineProps<{
  modelValue: string
  options: Array<string | AppSelectOption>
  ariaLabel?: string
  ariaLabelledby?: string
  dataTest?: string
  menuLabel?: string
  menuClass?: string
  menuZIndex?: number
  menuWidth?: number | 'auto' | string
  maxMenuHeight?: number
  align?: 'start' | 'end'
  density?: 'default' | 'compact'
  variant?: 'default' | 'pill' | 'ghost'
  disabled?: boolean
  searchable?: boolean
  placeholder?: string
}>(), {
  ariaLabel: '',
  dataTest: '',
  menuLabel: '',
  menuClass: '',
  menuZIndex: 1000,
  menuWidth: undefined,
  maxMenuHeight: 420,
  align: 'start',
  density: 'default',
  variant: 'default',
  disabled: false,
  searchable: false,
  placeholder: '',
})

const attrs = useAttrs()
const effectiveAriaLabel = computed(() => (
  props.ariaLabel || (typeof attrs['aria-label'] === 'string' ? attrs['aria-label'] : '')
))

const emit = defineEmits<{
  'update:modelValue': [value: string]
}>()

const root = ref<HTMLElement | null>(null)
const menu = ref<HTMLElement | null>(null)
const groupPillsEl = ref<HTMLElement | null>(null)
const menuTarget = ref<HTMLElement | string>('body')
const open = ref(false)
const search = ref('')
const activeGroupFilter = ref('')
const sortByDiscount = ref(false)
const canScrollLeft = ref(false)
const canScrollRight = ref(false)
const isDraggingPills = ref(false)
let suppressNextPillClick = false
let cleanupPillDrag: (() => void) | null = null
const opensUp = ref(false)
const menuPosition = ref({ top: 0, left: 0, width: 0 })
const menuTheme = ref<Record<string, string>>({})

const normalizedOptions = computed<AppSelectOption[]>(() => props.options.map(option => (
  typeof option === 'string' ? { value: option, label: option } : option
)))
const hasGroupedOptions = computed(() => normalizedOptions.value.some(option => Boolean(
  option.groupName || option.priceBadge || option.pricingDetail || option.discountBadge
)))
const effectiveSearchable = computed(() => props.searchable || (hasGroupedOptions.value && normalizedOptions.value.length >= 4))
const hasDiscountSorting = computed(() => (
  hasGroupedOptions.value && normalizedOptions.value.filter(opt => typeof opt.discountSort === 'number').length >= 2
))

function isRichOption(option: AppSelectOption): boolean {
  return Boolean(option.groupName || option.priceBadge || option.pricingDetail || option.discountBadge || option.isDefault || option.popularityBadge)
}

function shortPillDiscount(badge?: string): string {
  if (!badge) return ''
  return badge.replace(/^官方/, '').replace(/\s*倍率$/, '')
}

const distinctGroups = computed(() => {
  if (!hasGroupedOptions.value) return []
  const map = new Map<string, { key: string; name: string; shortDiscount: string; tone: DiscountTone; count: number }>()
  for (const opt of normalizedOptions.value) {
    if (!opt.groupName) continue
    const key = opt.groupKey || opt.groupName
    const existing = map.get(key)
    if (existing) {
      existing.count += 1
    } else {
      map.set(key, {
        key,
        name: opt.groupName,
        shortDiscount: shortPillDiscount(opt.discountBadge || opt.groupBadge),
        tone: opt.discountTone || 'neutral',
        count: 1,
      })
    }
  }
  return map.size >= 2 ? [...map.values()] : []
})

const visibleOptions = computed(() => {
  const kw = search.value.trim().toLocaleLowerCase()
  const filtered = normalizedOptions.value.filter(option => {
    if (activeGroupFilter.value) {
      if (option.value === '' && !kw) return true
      const key = option.groupKey || option.groupName || ''
      if (key !== activeGroupFilter.value) return false
    }
    if (!kw) return true
    const haystack = [
      option.label,
      option.sublabel,
      option.searchKeywords,
      option.groupName,
      option.groupBadge,
      option.discountBadge,
      option.billingModeBadge,
      option.pricingDetail,
      option.perkNote,
      option.priceBadge,
      option.popularityBadge,
    ]
      .filter(Boolean)
      .join(' ')
      .toLocaleLowerCase()
    return haystack.includes(kw)
  })
  if (!sortByDiscount.value) return filtered
  return [...filtered].sort((a, b) => {
    if (a.value === '' && b.value !== '') return -1
    if (b.value === '' && a.value !== '') return 1
    const da = typeof a.discountSort === 'number' ? a.discountSort : 999
    const db = typeof b.discountSort === 'number' ? b.discountSort : 999
    return da - db
  })
})

const selectedOption = computed(() => {
  const match = normalizedOptions.value.find(option => option.value === props.modelValue)
  if (match) return match
  return props.placeholder ? undefined : normalizedOptions.value[0]
})
const triggerTitle = computed(() => {
  const opt = selectedOption.value
  if (!opt) return ''
  return [opt.label, opt.discountBadge || opt.groupBadge, opt.pricingDetail || opt.priceBadge, opt.groupName]
    .filter(Boolean)
    .join(' · ')
})

const menuStyle = computed(() => {
  const style: Record<string, string | number | undefined> = {
    ...menuTheme.value,
    zIndex: props.menuZIndex,
    maxHeight: `${props.maxMenuHeight}px`,
    top: `${menuPosition.value.top}px`,
    left: `${menuPosition.value.left}px`,
  }
  if (hasGroupedOptions.value) {
    const explicit = typeof props.menuWidth === 'number' ? props.menuWidth : 0
    const preferred = Math.min(Math.max(explicit, GROUPED_MENU_WIDTH), GROUPED_MENU_MAX_WIDTH)
    const vw = typeof window !== 'undefined' && window.innerWidth > 48 ? window.innerWidth - 24 : preferred
    const resolvedWidth = Math.max(260, Math.min(preferred, vw))
    style.width = `${resolvedWidth}px`
    style.maxWidth = `${resolvedWidth}px`
  } else if (props.menuWidth === 'trigger') {
    style.width = `${menuPosition.value.width}px`
  } else if (props.menuWidth && props.menuWidth !== 'auto') {
    style.width = typeof props.menuWidth === 'number' ? `${props.menuWidth}px` : props.menuWidth
  } else {
    style.width = 'max-content'
    style.maxWidth = 'calc(100vw - 16px)'
  }
  return style
})

function updatePillsScrollState() {
  const el = groupPillsEl.value
  if (!el) {
    canScrollLeft.value = false
    canScrollRight.value = false
    return
  }
  canScrollLeft.value = el.scrollLeft > 2
  canScrollRight.value = el.scrollLeft + el.clientWidth < el.scrollWidth - 2
}

function scrollGroupPills(direction: -1 | 1) {
  const el = groupPillsEl.value
  if (!el) return
  const step = Math.max(140, Math.round((el.clientWidth || 240) * 0.72))
  const maxScroll = Math.max(0, el.scrollWidth - el.clientWidth)
  const target = Math.max(0, Math.min(maxScroll, el.scrollLeft + direction * step))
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
  updatePillsScrollState()
  setTimeout(updatePillsScrollState, 220)
}

function onSelectGroupPill(key: string, event: MouseEvent) {
  if (suppressNextPillClick) {
    suppressNextPillClick = false
    return
  }
  activeGroupFilter.value = key
  const el = groupPillsEl.value
  const btn = event.currentTarget as HTMLElement | null
  if (el && btn && el.scrollWidth > el.clientWidth) {
    const target = Math.max(0, Math.min(el.scrollWidth - el.clientWidth, btn.offsetLeft - el.clientWidth / 2 + btn.offsetWidth / 2))
    if (typeof el.scrollTo === 'function') {
      try {
        el.scrollTo({ left: target, behavior: 'smooth' })
      } catch {
        el.scrollLeft = target
      }
    } else {
      el.scrollLeft = target
    }
    setTimeout(updatePillsScrollState, 220)
  }
}

function onPillsPointerDown(event: PointerEvent) {
  if (event.button !== 0) return
  const el = groupPillsEl.value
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
    updatePillsScrollState()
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

function onGroupPillsWheel(event: WheelEvent) {
  const el = event.currentTarget as HTMLElement | null
  if (!el || el.scrollWidth <= el.clientWidth) return
  const delta = Math.abs(event.deltaY) > Math.abs(event.deltaX) ? event.deltaY : event.deltaX
  if (delta !== 0) {
    event.preventDefault()
    el.scrollLeft += delta
    updatePillsScrollState()
  }
}

watch(groupPillsEl, (el, _, onCleanup) => {
  updatePillsScrollState()
  if (!el || typeof ResizeObserver === 'undefined') return
  const ro = new ResizeObserver(() => updatePillsScrollState())
  ro.observe(el)
  onCleanup(() => ro.disconnect())
})

async function toggleMenu(fromEnd = false) {
  if (props.disabled || !normalizedOptions.value.length) return
  open.value = !open.value
  if (!open.value) return
  menuTarget.value = root.value?.closest('dialog') ?? 'body'
  search.value = ''
  activeGroupFilter.value = ''
  if (root.value) {
    const style = getComputedStyle(root.value)
    const properties = ['--app-surface', '--app-surface-raised', '--app-surface-muted', '--app-surface-hover',
      '--app-border', '--app-border-strong', '--app-text', '--app-text-secondary', '--app-text-muted', '--app-accent', '--app-accent-soft', '--app-shadow']
    menuTheme.value = Object.fromEntries(properties.map(name => [name, style.getPropertyValue(name).trim()]).filter(([, value]) => value))
  }
  updatePlacement()
  await nextTick()
  updatePlacement()
  updatePillsScrollState()
  if (typeof requestAnimationFrame === 'function') {
    requestAnimationFrame(() => updatePillsScrollState())
  }
  if (effectiveSearchable.value) {
    menu.value?.querySelector<HTMLInputElement>('input.app-select__search')?.focus()
    return
  }
  const selected = normalizedOptions.value.findIndex(option => option.value === props.modelValue)
  focusOption(selected < 0 ? (fromEnd ? normalizedOptions.value.length - 1 : 0) : selected)
}

function focusOption(index: number) {
  const option = menu.value?.querySelectorAll<HTMLElement>('[role="option"]')[index]
  option?.focus({ preventScroll: true })
  option?.scrollIntoView({ block: 'nearest' })
}

function focusTrigger() {
  root.value?.querySelector('button')?.focus()
}

function navigateMenu(event: KeyboardEvent) {
  if (event.key === 'Tab') {
    focusTrigger()
    open.value = false
    return
  }
  const options = Array.from(menu.value?.querySelectorAll('[role="option"]') ?? [])
  const current = options.indexOf(document.activeElement as Element)
  let next: number
  switch (event.key) {
    case 'Home': next = 0; break
    case 'End': next = options.length - 1; break
    case 'ArrowDown': next = Math.min(current + 1, options.length - 1); break
    case 'ArrowUp': next = Math.max(current - 1, 0); break
    default: return
  }
  event.preventDefault()
  event.stopPropagation()
  focusOption(next)
}

function updatePlacement() {
  const rect = root.value?.getBoundingClientRect()
  if (!rect) return
  const perRow = hasGroupedOptions.value ? 66 : 38
  const estimatedMenuHeight = Math.min(props.maxMenuHeight, normalizedOptions.value.length * perRow + (props.menuLabel ? 34 : 14))
  const menuHeight = menu.value?.getBoundingClientRect().height || estimatedMenuHeight
  const roomBelow = window.innerHeight - rect.bottom
  opensUp.value = roomBelow < menuHeight + 12 && rect.top > roomBelow
  const measuredMenuWidth = menu.value?.getBoundingClientRect().width || 0
  const width = hasGroupedOptions.value
    ? (measuredMenuWidth || Math.min(GROUPED_MENU_WIDTH, window.innerWidth - 24))
    : (props.menuWidth && props.menuWidth !== 'auto')
      ? (typeof props.menuWidth === 'number' ? props.menuWidth : Number.parseFloat(props.menuWidth) || rect.width)
      : (measuredMenuWidth || rect.width)
  const left = props.align === 'end' ? rect.right - width : rect.left
  menuPosition.value = {
    top: opensUp.value ? rect.top - menuHeight - 7 : rect.bottom + 7,
    left: Math.max(8, Math.min(left, window.innerWidth - width - 8)),
    width,
  }
}

function selectOption(option: AppSelectOption) {
  emit('update:modelValue', option.value)
  focusTrigger()
  open.value = false
}

watch(() => props.disabled || !normalizedOptions.value.length, unavailable => {
  if (unavailable) open.value = false
})
watch(visibleOptions, async () => { if (open.value) { await nextTick(); updatePlacement() } })

function closeFromOutside(event: PointerEvent) {
  const target = event.target as Node
  if (!root.value?.contains(target) && !menu.value?.contains(target)) open.value = false
}

function closeFromEscape(event: KeyboardEvent) {
  if (!open.value) return
  event.preventDefault()
  event.stopPropagation()
  focusTrigger()
  open.value = false
}

onMounted(() => {
  window.addEventListener('pointerdown', closeFromOutside)
  window.addEventListener('resize', updatePlacement)
  window.addEventListener('scroll', updatePlacement, true)
})
onUnmounted(() => {
  cleanupPillDrag?.()
  window.removeEventListener('pointerdown', closeFromOutside)
  window.removeEventListener('resize', updatePlacement)
  window.removeEventListener('scroll', updatePlacement, true)
})
</script>

<template>
  <div
    ref="root"
    class="app-select"
    :class="{
      'is-open': open,
      'is-disabled': disabled,
      'is-compact': density === 'compact',
      'is-pill': variant === 'pill',
      'is-ghost': variant === 'ghost',
    }"
    @keydown.esc="closeFromEscape"
  >
    <AppButton
      type="button"
      :variant="variant === 'ghost' ? 'ghost' : 'secondary'"
      class="app-select__trigger"
      :data-test="dataTest || undefined"
      :aria-label="effectiveAriaLabel || undefined"
      :aria-labelledby="ariaLabelledby"
      aria-haspopup="listbox"
      :aria-expanded="open"
      :disabled="disabled || !normalizedOptions.length"
      @click="toggleMenu()"
      @keydown.down.prevent.stop="!open && toggleMenu()"
      @keydown.up.prevent.stop="!open && toggleMenu(true)"
    >
      <span class="app-select__leading">
        <slot name="leading" :option="selectedOption">
          <img v-if="selectedOption?.image" :src="selectedOption.image" alt="" />
        </slot>
      </span>
      <span class="app-select__value" :class="{ 'is-placeholder': !selectedOption && Boolean(placeholder) }" :title="triggerTitle">
        {{ selectedOption?.label ?? placeholder }}
      </span>
      <ChevronDown class="app-select__chevron" :size="14" />
    </AppButton>

    <Teleport :to="menuTarget">
      <div
        v-if="open"
        ref="menu"
        class="app-select__menu"
        :class="[menuClass, { 'is-up': opensUp, 'is-end': align === 'end', 'is-compact': density === 'compact', 'is-grouped': hasGroupedOptions }]"
        :style="menuStyle"
        role="listbox"
        :aria-label="effectiveAriaLabel || undefined"
        @keydown.esc="closeFromEscape"
        @keydown="navigateMenu"
      >
        <div v-if="menuLabel || effectiveSearchable || distinctGroups.length" class="app-select__sticky-head">
          <p v-if="menuLabel" class="app-select__menu-label">{{ menuLabel }}</p>
          <div v-if="effectiveSearchable || hasDiscountSorting" class="app-select__search-row">
            <input
              v-if="effectiveSearchable"
              v-model="search"
              class="app-select__search"
              type="search"
              :aria-label="tr('搜索{p0}', { p0: ariaLabel })"
              :placeholder="hasGroupedOptions ? tr('搜索模型、渠道分组或价格…') : tr('搜索')"
              @keydown.enter.prevent
              @keydown.left.stop
              @keydown.right.stop
              @keydown.home.stop
              @keydown.end.stop
            />
            <button
              v-if="hasDiscountSorting"
              type="button"
              class="app-select__sort-toggle"
              :class="{ 'is-active': sortByDiscount }"
              :title="tr('按官方折扣从低到高排序')"
              @click.stop="sortByDiscount = !sortByDiscount"
            >
              <ArrowDownWideNarrow :size="12" aria-hidden="true" />
              <span>{{ tr('折扣优先') }}</span>
            </button>
          </div>
          <div
            v-if="distinctGroups.length"
            class="app-select__pills-bar"
            :class="{
              'has-overflow': canScrollLeft || canScrollRight,
              'can-scroll-left': canScrollLeft,
              'can-scroll-right': canScrollRight,
            }"
          >
            <button
              v-if="canScrollLeft || canScrollRight"
              type="button"
              class="app-select__pills-nav app-select__pills-nav--prev"
              :disabled="!canScrollLeft"
              :aria-label="tr('向左滑动分组')"
              :title="tr('向左滑动分组')"
              @pointerdown.prevent
              @click.stop="scrollGroupPills(-1)"
            >
              <ChevronLeft :size="14" aria-hidden="true" />
            </button>
            <div
              ref="groupPillsEl"
              class="app-select__group-pills"
              :class="{ 'is-dragging': isDraggingPills }"
              @wheel="onGroupPillsWheel"
              @scroll.passive="updatePillsScrollState"
              @pointerdown="onPillsPointerDown"
            >
              <button
                type="button"
                class="app-select__group-pill"
                :class="{ 'is-active': !activeGroupFilter }"
                @click.stop="onSelectGroupPill('', $event)"
              >
                {{ tr('全部') }}
              </button>
              <button
                v-for="grp in distinctGroups"
                :key="grp.key"
                type="button"
                class="app-select__group-pill"
                :class="{ 'is-active': activeGroupFilter === grp.key }"
                :title="grp.shortDiscount ? `${grp.name} (${grp.shortDiscount})` : grp.name"
                @click.stop="onSelectGroupPill(grp.key, $event)"
              >
                <span class="app-select__group-pill-name">{{ grp.name }}</span>
                <b v-if="grp.shortDiscount" class="app-select__group-pill-discount" :class="`tone-${grp.tone}`">{{ grp.shortDiscount }}</b>
                <em>{{ grp.count }}</em>
              </button>
            </div>
            <button
              v-if="canScrollLeft || canScrollRight"
              type="button"
              class="app-select__pills-nav app-select__pills-nav--next"
              :disabled="!canScrollRight"
              :aria-label="tr('向右滑动分组')"
              :title="tr('向右滑动分组')"
              @pointerdown.prevent
              @click.stop="scrollGroupPills(1)"
            >
              <ChevronRight :size="14" aria-hidden="true" />
            </button>
          </div>
        </div>
        <p v-if="!visibleOptions.length" class="app-select__menu-label">{{ tr('无匹配结果') }}</p>
        <AppButton
          v-for="option in visibleOptions"
          :key="option.value"
          type="button"
          class="app-select__option"
          :class="{ 'is-selected': option.value === modelValue, 'has-separator': option.separator, 'is-rich': isRichOption(option) }"
          role="option"
          tabindex="-1"
          :aria-selected="option.value === modelValue"
          @click="selectOption(option)"
        >
          <span class="app-select__option-leading">
            <slot name="option-leading" :option="option">
              <img v-if="option.image" :src="option.image" alt="" />
            </slot>
          </span>

          <template v-if="isRichOption(option)">
            <span class="app-select__option-card">
              <span class="app-select__option-head">
                <span class="app-select__option-title-wrap">
                  <span class="app-select__option-title">{{ option.label }}</span>
                  <span v-if="option.isDefault" class="app-select__default-badge">★ {{ tr('默认') }}</span>
                  <span
                    v-if="option.popularityBadge"
                    class="app-select__hot-badge"
                    :class="`is-${option.popularityTone || 'hot'}`"
                  >{{ tr(option.popularityBadge) }}</span>
                </span>
                <span class="app-select__option-head-right">
                  <span
                    v-if="option.discountBadge || option.groupBadge"
                    class="app-select__discount-badge"
                    :class="`tone-${option.discountTone || 'neutral'}`"
                  >
                    {{ option.discountBadge || option.groupBadge }}
                  </span>
                  <Check
                    class="app-select__check"
                    :class="{ 'is-invisible': option.value !== modelValue }"
                    :size="15"
                    aria-hidden="true"
                  />
                </span>
              </span>

              <span v-if="option.billingModeBadge || option.pricingDetail || option.priceBadge" class="app-select__option-pricing">
                <span v-if="option.billingModeBadge" class="app-select__billing-tag">{{ option.billingModeBadge }}</span>
                <span class="app-select__pricing-tokens">
                  <span
                    v-for="(tok, tIdx) in tokenizePricingDetail(option.pricingDetail || option.priceBadge)"
                    :key="tIdx"
                    :class="`price-token--${tok.kind}`"
                  >{{ tok.text }}</span>
                </span>
              </span>

              <small v-if="option.groupName || option.perkNote || option.sublabel" class="app-select__option-sub">
                <span v-if="option.groupName" class="app-select__option-group">{{ option.groupName }}</span>
                <span v-if="option.perkNote" class="app-select__option-perk">{{ option.perkNote }}</span>
                <span v-else-if="option.sublabel" class="app-select__option-model">{{ option.sublabel }}</span>
              </small>
            </span>
          </template>

          <template v-else>
            <span class="app-select__plain-label" :title="option.label">{{ option.label }}</span>
            <Check
              class="app-select__check"
              :class="{ 'is-invisible': option.value !== modelValue }"
              :size="15"
              aria-hidden="true"
            />
          </template>
        </AppButton>
      </div>
    </Teleport>
  </div>
</template>

<style scoped>
.app-select {
  position: relative;
  min-width: 104px;
}

.app-select__trigger {
  display: flex;
  width: 100%;
  min-height: 36px;
  align-items: center;
  gap: 8px;
  padding: 0 10px;
  border: 1px solid var(--app-border);
  border-radius: 9px;
  color: var(--app-text-secondary);
  background: var(--app-surface);
  cursor: pointer;
  font-size: 12px;
  box-shadow: 0 1px 2px rgb(32 36 49 / 3%);
  transition: border-color .15s ease, box-shadow .15s ease, background-color .15s ease;
}

.app-select__trigger:hover {
  border-color: var(--app-border-strong);
  color: var(--app-text);
  background: var(--app-surface-hover);
}

.app-select.is-open .app-select__trigger {
  border-color: var(--app-accent);
  box-shadow: 0 0 0 3px color-mix(in srgb,var(--app-accent) 10%,transparent);
}

.app-select__trigger:focus-visible {
  outline: 2px solid var(--app-accent);
  outline-offset: 2px;
}

.app-select__trigger:disabled {
  cursor: not-allowed;
  opacity: .55;
}

.app-select__leading,
.app-select__option-leading {
  display: inline-flex;
  flex: 0 0 auto;
  align-items: center;
  color: var(--app-text-muted);
}

.app-select__leading:empty,
.app-select__option-leading:empty {
  display: none;
}

.app-select__leading img,
.app-select__option-leading img {
  width: 24px;
  height: 24px;
  border-radius: 6px;
  object-fit: cover;
}

.app-select__value {
  min-width: 0;
  flex: 1;
  overflow: hidden;
  padding-block: 1px;
  line-height: 1.38;
  text-align: left;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.app-select__value.is-placeholder {
  color: var(--app-text-muted);
}

.app-select__chevron {
  flex: 0 0 auto;
  color: var(--app-text-muted);
  transition: transform .15s ease;
}

.app-select.is-open .app-select__chevron {
  transform: rotate(180deg);
}

.app-select__menu {
  position: fixed;
  z-index: 1000;
  box-sizing: border-box;
  overflow-x: hidden;
  overflow-y: auto;
  scrollbar-width: none;
  padding: 6px;
  border: 1px solid var(--app-border);
  border-radius: 12px;
  color: var(--app-text);
  background: var(--app-surface);
  box-shadow: var(--app-shadow);
}

.app-select__menu::-webkit-scrollbar { display: none; }

.app-select__menu.is-grouped {
  width: min(460px, calc(100vw - 24px));
  min-width: 0;
  max-width: min(488px, calc(100vw - 24px));
}

.app-select__sticky-head {
  position: sticky;
  top: -6px;
  z-index: 2;
  min-width: 0;
  max-width: 100%;
  margin: -6px -6px 5px;
  padding: 7px 7px 2px;
  background: var(--app-surface);
}

.app-select__menu-label {
  margin: 4px 8px 6px;
  color: var(--app-text-muted);
  font-size: 11px;
}

.app-select__search-row {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-bottom: 6px;
}

.app-select__search {
  box-sizing: border-box;
  flex: 1;
  min-width: 0;
  width: 100%;
  min-height: 32px;
  padding: 5px 9px;
  border: 1px solid var(--app-border);
  border-radius: 7px;
  color: var(--app-text);
  background: var(--app-surface-muted, var(--app-surface));
  font-size: 12px;
}
.app-select__search:focus-visible { outline: 2px solid var(--app-accent); outline-offset: -2px; }

.app-select__sort-toggle {
  display: inline-flex;
  flex: 0 0 auto;
  min-height: 32px;
  align-items: center;
  gap: 4px;
  padding: 0 9px;
  border: 1px solid var(--app-border);
  border-radius: 7px;
  color: var(--app-text-secondary);
  background: var(--app-surface);
  cursor: pointer;
  font-size: 11px;
  font-weight: 500;
  white-space: nowrap;
  transition: border-color .14s ease, color .14s ease, background-color .14s ease;
}
.app-select__sort-toggle:hover {
  border-color: var(--app-border-strong);
  color: var(--app-text);
}
.app-select__sort-toggle.is-active {
  border-color: rgb(16 185 129 / 45%);
  color: #047857;
  background: rgb(16 185 129 / 12%);
  font-weight: 600;
}

.app-select__pills-bar {
  display: flex;
  width: 100%;
  max-width: 100%;
  min-width: 0;
  align-items: center;
  gap: 4px;
  padding-bottom: 6px;
  margin-bottom: 2px;
  border-bottom: 1px solid var(--app-border);
}

.app-select__pills-nav {
  display: inline-flex;
  flex: 0 0 auto;
  width: 24px;
  height: 24px;
  align-items: center;
  justify-content: center;
  padding: 0;
  border: 1px solid var(--app-border-strong, var(--app-border));
  border-radius: 999px;
  color: var(--app-text-secondary);
  background: var(--app-surface);
  box-shadow: 0 1px 3px rgb(15 23 42 / 7%);
  cursor: pointer;
  transition: border-color .14s ease, color .14s ease, background-color .14s ease, opacity .14s ease;
}
.app-select__pills-nav:hover:not(:disabled) {
  border-color: var(--app-accent);
  color: var(--app-accent);
  background: var(--app-accent-soft);
}
.app-select__pills-nav:disabled {
  opacity: .32;
  cursor: default;
  box-shadow: none;
}

.app-select__group-pills {
  display: flex;
  flex: 1;
  width: 100%;
  max-width: 100%;
  min-width: 0;
  box-sizing: border-box;
  gap: 5px;
  overflow-x: auto;
  overscroll-behavior-x: contain;
  -webkit-overflow-scrolling: touch;
  scrollbar-width: none;
  padding: 1px;
  user-select: none;
}
.app-select__pills-bar.has-overflow .app-select__group-pills {
  cursor: grab;
}
.app-select__group-pills.is-dragging {
  cursor: grabbing !important;
}
.app-select__pills-bar.can-scroll-left.can-scroll-right .app-select__group-pills {
  -webkit-mask-image: linear-gradient(to right, transparent 0, #000 12px, #000 calc(100% - 12px), transparent 100%);
  mask-image: linear-gradient(to right, transparent 0, #000 12px, #000 calc(100% - 12px), transparent 100%);
}
.app-select__pills-bar.can-scroll-right:not(.can-scroll-left) .app-select__group-pills {
  -webkit-mask-image: linear-gradient(to right, #000 0, #000 calc(100% - 14px), transparent 100%);
  mask-image: linear-gradient(to right, #000 0, #000 calc(100% - 14px), transparent 100%);
}
.app-select__pills-bar.can-scroll-left:not(.can-scroll-right) .app-select__group-pills {
  -webkit-mask-image: linear-gradient(to right, transparent 0, #000 14px, #000 100%);
  mask-image: linear-gradient(to right, transparent 0, #000 14px, #000 100%);
}
.app-select__group-pills::-webkit-scrollbar { display: none; }

.app-select__group-pill {
  display: inline-flex;
  flex: 0 0 auto;
  max-width: 224px;
  align-items: center;
  gap: 4px;
  padding: 3px 8px;
  border: 1px solid var(--app-border);
  border-radius: 999px;
  color: var(--app-text-secondary);
  background: var(--app-surface);
  cursor: pointer;
  font-size: 11px;
  line-height: 1.35;
  white-space: nowrap;
}
.app-select__group-pill-name {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.app-select__group-pill-discount {
  flex: 0 0 auto;
  padding: 0 5px;
  border-radius: 999px;
  font-size: 10px;
  font-weight: 600;
  line-height: 1.45;
}
.app-select__group-pill-discount.tone-emerald {
  color: #047857;
  background: rgb(16 185 129 / 15%);
}
.app-select__group-pill-discount.tone-sky {
  color: #0369a1;
  background: rgb(14 165 233 / 15%);
}
.app-select__group-pill-discount.tone-amber {
  color: #b45309;
  background: rgb(245 158 11 / 16%);
}
.app-select__group-pill-discount.tone-neutral {
  color: var(--app-text-secondary);
  background: var(--app-surface-muted);
}
.app-select__group-pill em {
  flex: 0 0 auto;
  font-style: normal;
  opacity: .68;
  font-size: 10px;
}
.app-select__group-pill:hover {
  border-color: var(--app-border-strong);
  color: var(--app-text);
}
.app-select__group-pill.is-active {
  border-color: var(--app-accent);
  color: var(--app-accent);
  background: var(--app-accent-soft);
  font-weight: 600;
}

.app-select__option {
  display: flex;
  width: 100%;
  min-width: 0;
  min-height: 36px;
  align-items: center;
  justify-content: flex-start;
  gap: 9px;
  padding: 5px 8px;
  border: 0;
  border-radius: 8px;
  color: var(--app-text-secondary);
  background: transparent;
  cursor: pointer;
  font-size: 12px;
  text-align: left;
}

.app-select__plain-label {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.app-select__option.is-rich {
  align-items: flex-start;
  min-height: 54px;
  margin-bottom: 2px;
  padding: 8px 10px;
  border: 1px solid transparent;
}

.app-select__option-card {
  display: grid;
  min-width: 0;
  flex: 1;
  gap: 4px;
  white-space: normal !important;
}

.app-select__option-head {
  display: flex;
  min-width: 0;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
}

.app-select__option-title-wrap {
  display: flex;
  min-width: 0;
  flex: 1;
  flex-wrap: wrap;
  align-items: center;
  gap: 5px;
}

.app-select__option-title {
  min-width: 0;
  font-size: 12.5px;
  font-weight: 600;
  line-height: 1.35;
  color: var(--app-text);
  overflow-wrap: anywhere;
}

.app-select__option.is-selected .app-select__option-title {
  color: var(--app-accent);
}

.app-select__option-head-right {
  display: inline-flex;
  flex: 0 0 auto;
  align-items: center;
  gap: 5px;
}

.app-select__default-badge {
  flex: 0 0 auto;
  padding: 1px 6px;
  border-radius: 999px;
  color: #b45309;
  background: rgb(245 158 11 / 15%);
  font-size: 10px;
  font-weight: 600;
  line-height: 1.4;
}

.app-select__hot-badge {
  flex: 0 0 auto;
  padding: 1px 6px;
  border-radius: 999px;
  font-size: 10px;
  font-weight: 600;
  line-height: 1.4;
  white-space: nowrap;
}
.app-select__hot-badge.is-hot {
  color: color-mix(in srgb, #ef4444 82%, var(--app-text));
  background: rgb(239 68 68 / 14%);
}
.app-select__hot-badge.is-popular {
  color: color-mix(in srgb, #0284c7 82%, var(--app-text));
  background: rgb(14 165 233 / 14%);
}
.app-select__hot-badge.is-recommended {
  color: var(--app-accent);
  background: var(--app-accent-soft);
}

.app-select__discount-badge {
  flex: 0 0 auto;
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 10.5px;
  font-weight: 700;
  line-height: 1.35;
  white-space: nowrap;
}
.app-select__discount-badge.tone-emerald {
  color: #047857;
  background: rgb(16 185 129 / 15%);
  border: 1px solid rgb(16 185 129 / 30%);
}
.app-select__discount-badge.tone-sky {
  color: #0369a1;
  background: rgb(14 165 233 / 14%);
  border: 1px solid rgb(14 165 233 / 28%);
}
.app-select__discount-badge.tone-amber {
  color: #b45309;
  background: rgb(245 158 11 / 15%);
  border: 1px solid rgb(245 158 11 / 30%);
}
.app-select__discount-badge.tone-neutral {
  color: var(--app-text-secondary);
  background: var(--app-surface-muted);
  border: 1px solid var(--app-border);
}

.app-select__option-pricing {
  display: flex;
  min-width: 0;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 5px;
  font-size: 11px;
  line-height: 1.45;
}

.app-select__billing-tag {
  flex: 0 0 auto;
  padding: 1px 5px;
  border-radius: 4px;
  color: var(--app-text);
  background: color-mix(in srgb, var(--app-text) 8%, transparent);
  font-size: 10px;
  font-weight: 600;
  line-height: 1.35;
}

.app-select__pricing-tokens {
  min-width: 0;
  color: var(--app-text-secondary);
}

.price-token--amount {
  color: #059669;
  font-weight: 700;
}

.price-token--official {
  color: var(--app-text-muted);
  font-size: 10px;
  font-weight: 400;
}

.price-token--sep {
  color: var(--app-text-muted);
  opacity: .55;
}

.price-token--text {
  color: var(--app-text-secondary);
  font-weight: 500;
}

.app-select__option-sub {
  display: flex;
  min-width: 0;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px 6px;
  color: var(--app-text-muted);
  font-size: 10.5px;
  line-height: 1.35;
}

.app-select__option-group {
  min-width: 0;
  color: var(--app-text-muted);
}

.app-select__option-perk {
  color: #0d9488;
  font-weight: 500;
}
.app-select__option-group + .app-select__option-perk::before {
  content: "· ";
  color: var(--app-text-muted);
  font-weight: 400;
}

.app-select__option-model {
  opacity: .75;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
}

.app-select__option:hover {
  color: var(--app-text);
  background: var(--app-surface-hover);
}

.app-select__option:focus-visible {
  outline: 2px solid var(--app-accent);
  outline-offset: -2px;
}

.app-select__option.is-selected {
  color: var(--app-accent);
  background: var(--app-accent-soft);
}

.app-select__option.is-rich.is-selected {
  border-color: color-mix(in srgb, var(--app-accent) 26%, transparent);
}

.app-select__option.has-separator {
  margin-top: 5px;
  padding-top: 9px;
  border-top: 1px solid var(--app-border);
  border-radius: 0 0 7px 7px;
}

.app-select__check {
  margin-left: auto;
  flex: 0 0 auto;
  color: var(--app-accent);
}

.app-select__option.is-rich .app-select__check {
  margin-left: 0;
}

.app-select__check.is-invisible {
  visibility: hidden;
  pointer-events: none;
}

.app-select.is-compact .app-select__trigger {
  min-height: 34px;
  gap: 7px;
  padding-inline: 10px 8px;
  border-radius: 9px;
  font-size: 11px;
}

.app-select__menu.is-compact {
  padding: 6px;
  border-radius: 11px;
}

.app-select__menu.is-compact .app-select__option {
  min-height: 32px;
  gap: 7px;
  padding: 4px 8px;
  border-radius: 7px;
  font-size: 11px;
}

.app-select__menu.is-compact .app-select__option.is-rich {
  min-height: 52px;
  padding: 7px 9px;
}

.app-select.is-pill,
.app-select.is-ghost {
  min-width: 0;
}

.app-select.is-pill .app-select__trigger {
  min-height: 28px;
  height: 28px;
  gap: 5px;
  padding: 0 9px 0 11px;
  border-radius: 999px;
  border: 1px solid color-mix(in srgb, var(--app-border-strong) 72%, var(--app-border));
  background: color-mix(in srgb, var(--app-surface-muted) 78%, var(--app-surface));
  color: var(--app-text-secondary);
  font-size: 11.5px;
  font-weight: 520;
  box-shadow: none;
}

.app-select.is-pill .app-select__trigger:hover:not(:disabled) {
  color: var(--app-text);
  border-color: color-mix(in srgb, var(--app-accent) 42%, var(--app-border-strong));
  background: color-mix(in srgb, var(--app-accent-soft) 36%, var(--app-surface-hover));
}

.app-select.is-pill.is-open .app-select__trigger {
  color: var(--app-text);
  border-color: var(--app-accent);
  background: color-mix(in srgb, var(--app-accent-soft) 45%, var(--app-surface));
  box-shadow: 0 0 0 2px color-mix(in srgb, var(--app-accent) 14%, transparent);
}

.app-select.is-ghost .app-select__trigger {
  min-height: 28px;
  height: 28px;
  gap: 4px;
  padding: 0 8px;
  border: 0 !important;
  border-radius: 8px;
  background: transparent !important;
  color: color-mix(in srgb, var(--app-text) 62%, var(--app-surface));
  font-size: 12px;
  font-weight: 500;
  box-shadow: none !important;
}

.app-select.is-ghost .app-select__trigger:hover:not(:disabled),
.app-select.is-ghost.is-open .app-select__trigger {
  color: var(--app-text);
  background: color-mix(in srgb, var(--app-text) 7%, transparent) !important;
  box-shadow: none !important;
}
</style>
