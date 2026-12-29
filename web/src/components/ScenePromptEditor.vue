<script setup lang="ts">
import type { Scene } from '@/types'
import { useSceneBlockingMap } from '@/shared/useSceneBlockingMap'
import { tr } from '@/i18n'

import { computed, inject, h, nextTick, onBeforeUnmount, onMounted, ref, render, watch } from 'vue'
import { AtSign, Boxes, Clock3, Film, Image as ImageIcon, Map as MapIcon, Pause, UserRound, Volume2 } from 'lucide-vue-next'
import VideoPreviewDialog from './VideoPreviewDialog.vue'
import AppButton from './AppButton.vue'
import ImageLightbox from './ImageLightbox.vue'
import { storyboardGalleryKey } from '@/shared/imageGallery'
import { fallbackImage } from '@/shared/mediaFallback'
import { DURATION_MENTION_SOURCE, parseDurationMention } from '@/shared/durationMention'
import { findPlainDirectorCutDuration, splitDirectorDialogueLine } from '@/shared/directorPromptTokens'

export type ScenePromptMentionKind = 'person' | 'scene' | 'item' | 'image' | 'video' | 'audio' | 'duration'

export interface ScenePromptMentionOption {
  id: string
  kind: ScenePromptMentionKind
  label: string
  syntax: string
  group: string
  previewUrl?: string
  audioUrl?: string
  thumbnailUrl?: string
  fallbackUrl?: string
  description?: string
  displayOnly?: boolean
  blockingPreview?: boolean
  aliases?: string[]
}

const props = withDefaults(defineProps<{
  modelValue: string
  options: ScenePromptMentionOption[]
  scene?: Scene
  placeholder?: string
  embedded?: boolean
  focusMode?: boolean
}>(), {
  get placeholder() { return tr('请输入分镜视频提示词。描述镜头、主体动作、运镜、光线、画面风格和声音。') },
  embedded: false,
  focusMode: false,
})

const emit = defineEmits<{
  'update:modelValue': [value: string]
}>()

const editor = ref<HTMLElement | null>(null)
const mentionList = ref<HTMLElement | null>(null)
const menuOpen = ref(false)
const query = ref('')
const activeIndex = ref(0)
const menuPosition = ref({ left: 0, top: 0 })
const triggerTextNode = ref<Text | null>(null)
const triggerStartOffset = ref(0)
const previewOption = ref<ScenePromptMentionOption | null>(null)
const hoverPreviewOption = ref<ScenePromptMentionOption | null>(null)
const hoverPreviewPosition = ref({ left: 0, top: 0 })
const durationAnchor = ref<HTMLElement | null>(null)
const durationInput = ref<HTMLInputElement | null>(null)
const durationEditorOpen = ref(false)
const durationValue = ref<string | number>('')
const durationPosition = ref({ left: 0, top: 0 })
const playingAudioMentionId = ref('')
let playingAudio: HTMLAudioElement | null = null

const DURATION_MENTION_PATTERN = new RegExp(DURATION_MENTION_SOURCE, 'g')
const MAX_UNDO_HISTORY = 100
let historyEntries: string[] = [props.modelValue]
let historyIndex = 0
let lastTypingCommitAt = 0
let applyingHistory = false
let trackedSceneId: number | undefined = props.scene?.id

function resetHistory(initialValue = props.modelValue) {
  trackedSceneId = props.scene?.id
  historyEntries = [initialValue]
  historyIndex = 0
  lastTypingCommitAt = 0
}

function recordHistory(value: string, mergeTyping = false) {
  if (applyingHistory) return
  const current = historyEntries[historyIndex]
  if (value === current) return
  historyEntries = historyEntries.slice(0, historyIndex + 1)
  const now = Date.now()
  if (
    mergeTyping
    && historyIndex > 0
    && now - lastTypingCommitAt < 450
    && !value.slice(-1).includes('\n')
    && Math.abs(value.length - (current?.length ?? 0)) <= 6
  ) {
    historyEntries[historyIndex] = value
  } else {
    historyEntries.push(value)
    if (historyEntries.length > MAX_UNDO_HISTORY) historyEntries.shift()
    historyIndex = historyEntries.length - 1
  }
  lastTypingCommitAt = mergeTyping ? now : 0
}

const { image: blockingImage } = useSceneBlockingMap(() =>
  props.options.some(option => option.blockingPreview) ? props.scene : undefined)
const renderedOptions = computed(() => props.options.map(option => option.blockingPreview && blockingImage.value
  ? { ...option, previewUrl: blockingImage.value, thumbnailUrl: blockingImage.value } : option))

const filteredOptions = computed(() => {
  const normalized = query.value.trim().toLocaleLowerCase()
  return renderedOptions.value.filter(option => !option.displayOnly).filter(option => !normalized
    || option.label.toLocaleLowerCase().includes(normalized)
    || option.group.toLocaleLowerCase().includes(normalized))
})

const groupedOptions = computed(() => {
  const groups = new Map<string, ScenePromptMentionOption[]>()
  for (const option of filteredOptions.value.filter(item => item.kind !== 'duration')) {
    const items = groups.get(option.group) || []
    items.push(option)
    groups.set(option.group, items)
  }
  return [...groups.entries()].map(([label, items]) => ({ label, items }))
})

const activeOption = computed(() => filteredOptions.value[activeIndex.value] || null)
const durationMentionOption = computed(() => filteredOptions.value.find(item => item.kind === 'duration') || null)
const imagePreview = computed(() => previewOption.value?.kind !== 'video' ? previewOption.value : null)
const chapterSheets = inject(storyboardGalleryKey, computed(() => []))
const previewGallery = computed(() => chapterSheets.value.some(item => item.src === imagePreview.value?.previewUrl)
  ? chapterSheets.value
  : renderedOptions.value.filter(item => item.previewUrl && ['person', 'scene', 'item', 'image'].includes(item.kind))
    .map(item => ({src: item.previewUrl!, alt: item.label})))
const hoverPreviewSource = computed(() => hoverPreviewOption.value?.previewUrl || hoverPreviewOption.value?.thumbnailUrl || '')
const hoverPreviewStyle = computed(() => ({ left: `${hoverPreviewPosition.value.left}px`, top: `${hoverPreviewPosition.value.top}px` }))
const menuStyle = computed(() => ({ left: `${menuPosition.value.left}px`, top: `${menuPosition.value.top}px` }))
const durationStyle = computed(() => ({ left: `${durationPosition.value.left}px`, top: `${durationPosition.value.top}px` }))
const durationField = computed(() => {
  const prefix = durationAnchor.value?.previousSibling?.textContent ?? ''
  if (/(?:总时长|total duration)\s*[:：]\s*$/i.test(prefix)) return 'total'
  if (/(?:【镜头|\[shot)\s*\d+\s*[·•|｜]\s*$/i.test(prefix)) {
    const segmentCount = (props.modelValue.match(/(?:【镜头|\[shot\s*)\d+\s*[·•|｜]/gi) || []).length
    return /(?:时间范围|time range)\s*[:：]/i.test(props.modelValue) || segmentCount > 1 ? 'internal' : 'total'
  }
  if (/[|｜]\s*$/.test(prefix) && /(?:^|\n)\s*(?:镜号|Shot)\s*[：:]/i.test(props.modelValue)) {
    return 'internal'
  }
  return 'other'
})
const durationNumber = computed(() => Number(durationValue.value))
const durationIsValid = computed(() => {
  const value = durationNumber.value
  if (!Number.isFinite(value) || value <= 0 || value > 30) return false
  if (durationField.value === 'total') return Number.isInteger(value)
  return durationField.value === 'internal' || value >= 1
})

function iconFor(kind: ScenePromptMentionKind) {
  if (kind === 'person') return UserRound
  if (kind === 'scene') return MapIcon
  if (kind === 'item') return Boxes
  if (kind === 'video') return Film
  if (kind === 'audio') return Volume2
  if (kind === 'duration') return Clock3
  return ImageIcon
}

function createMentionNode(option: ScenePromptMentionOption) {
  const mention = document.createElement('span')
  mention.className = `scene-prompt-editor__mention is-${option.kind}`
  mention.contentEditable = 'false'
  mention.dataset.mentionId = option.id
  mention.dataset.mentionKind = option.kind
  mention.dataset.syntax = option.syntax
  const interactive = Boolean(option.previewUrl || option.audioUrl) || option.kind === 'duration'
  mention.setAttribute('role', interactive ? 'button' : 'note')
  mention.setAttribute('aria-label', option.kind === 'duration'
    ? tr('{p0}，点击更改时间', { p0: option.label })
    : option.kind === 'audio' && option.audioUrl
      ? tr('{p0}，点击播放音色参考', { p0: option.label })
      : option.previewUrl ? tr('{p0}，点击预览', { p0: option.label }) : option.label)
  if (interactive) mention.tabIndex = 0

  const thumbnail = option.thumbnailUrl || option.previewUrl
  if (option.kind === 'duration') {
    const icon = document.createElement('span')
    icon.className = 'scene-prompt-editor__duration-icon'
    icon.setAttribute('aria-hidden', 'true')
    render(h(Clock3, { size: 13, strokeWidth: 2.2 }), icon)
    mention.append(icon)
  }
  if (option.kind === 'audio') {
    const icon = document.createElement('span')
    icon.className = 'scene-prompt-editor__audio-icon'
    icon.setAttribute('aria-hidden', 'true')
    render(h(playingAudioMentionId.value === option.id ? Pause : Volume2, { size: 13, strokeWidth: 2.2 }), icon)
    mention.classList.toggle('is-playing', playingAudioMentionId.value === option.id)
    mention.append(icon)
  }
  if (thumbnail && option.kind !== 'duration') {
    if (option.kind === 'video') {
      const video = document.createElement('video')
      video.src = thumbnail
      video.muted = true
      video.preload = 'metadata'
      video.playsInline = true
      video.tabIndex = -1
      mention.append(video)
    } else {
      const image = document.createElement('img')
      image.src = thumbnail
      image.alt = ''
      image.draggable = false
      image.addEventListener('error', event => fallbackImage(event, option.fallbackUrl || option.previewUrl))
      mention.append(image)
    }
  } else if (option.kind !== 'duration' && option.kind !== 'audio') {
    const icon = document.createElement('span')
    icon.className = 'scene-prompt-editor__kind-icon'
    icon.setAttribute('aria-hidden', 'true')
    render(h(iconFor(option.kind), { size: 12, strokeWidth: 2.1 }), icon)
    mention.append(icon)
  }

  const label = document.createElement('span')
  label.textContent = option.label
  mention.append(label)
  return mention
}

function findNextMention(value: string, start: number) {
  let match: { option: ScenePromptMentionOption; index: number; length: number } | null = null
  for (const option of renderedOptions.value.filter(item => item.kind !== 'duration')) {
    const assetReference = option.syntax.match(/^@\{([^{}:#]+)(#[^{}]+)?\}$/)
    const qualifiedNames = assetReference
      ? [assetReference[1]! + (assetReference[2] || ''), ...(option.aliases || []).map(name =>
          assetReference[2] && !name.includes('#') ? name + assetReference[2] : name)]
      : option.aliases || []
    const allowBareAt = Boolean(assetReference) || (!option.displayOnly && (option.kind === 'image' || option.kind === 'video' || option.kind === 'audio'))
    const syntaxes = [option.syntax, ...qualifiedNames.map(name => `@{${name}}`),
      ...(allowBareAt ? qualifiedNames.map(name => `@${name}`) : [])]
    for (const syntax of syntaxes) {
      let index = value.indexOf(syntax, start)
      // Short names must not consume an unknown form or a longer numbered reference.
      while (index >= 0 && (value.charAt(index + syntax.length) === '#'
        || (!syntax.startsWith('@{') && /[0-9]/.test(value.charAt(index + syntax.length))))) {
        index = value.indexOf(syntax, index + syntax.length)
      }
      if (index < 0 || (match && (index > match.index || (index === match.index && syntax.length <= match.length)))) continue
      const resolved = syntax.includes('#') && !option.syntax.includes('#')
        ? { ...option, syntax: syntax.startsWith('@{') ? syntax : `@{${syntax.slice(1)}}` }
        : option
      match = { option: resolved, index, length: syntax.length }
    }
  }
  DURATION_MENTION_PATTERN.lastIndex = start
  const durationMatch = DURATION_MENTION_PATTERN.exec(value)
  if (durationMatch && (!match || durationMatch.index < match.index)) {
    const configured = props.options.find(item => item.kind === 'duration')
    const seconds = durationMatch[1]
    match = {
      index: durationMatch.index,
      length: durationMatch[0].length,
      option: {
        id: `duration-${durationMatch.index}-${durationMatch[0]}`,
        kind: 'duration',
        label: seconds ? `${Number(seconds)}s` : tr('请设置时长'),
        syntax: durationMatch[0],
        group: configured?.group || tr('镜头参数'),
        description: configured?.description || tr('设置 1–30 秒'),
      },
    }
  }
  return match
}

function createDialogueNode(speech: string) {
  const pill = document.createElement('span')
  pill.className = 'scene-prompt-editor__dialogue'
  pill.dataset.dialoguePill = 'true'
  pill.append(document.createTextNode(speech))
  return pill
}

function appendRichSegment(target: DocumentFragment | HTMLElement, segment: string, lineTag: string) {
  if (!segment) return
  const plainDuration = findPlainDirectorCutDuration(segment)
  const configuredDuration = props.options.find(item => item.kind === 'duration')
  let offset = 0
  while (offset < segment.length) {
    let match = findNextMention(segment, offset)
    if (
      plainDuration
      && plainDuration.index >= offset
      && (!match || plainDuration.index < match.index)
    ) {
      match = {
        index: plainDuration.index,
        length: plainDuration.length,
        option: {
          id: `duration-${lineTag}-${plainDuration.index}-${plainDuration.raw}`,
          kind: 'duration',
          label: `${plainDuration.seconds}s`,
          syntax: plainDuration.raw,
          group: configuredDuration?.group || tr('镜头参数'),
          description: configuredDuration?.description || tr('设置 1–30 秒'),
        },
      }
    }
    if (!match) {
      target.append(document.createTextNode(segment.slice(offset)))
      break
    }
    if (match.index > offset) {
      target.append(document.createTextNode(segment.slice(offset, match.index)))
    }
    target.append(createMentionNode(match.option))
    offset = match.index + match.length
  }
}

function renderValue(value = props.modelValue, preserveCaret = true) {
  if (!editor.value) return
  closeHoverPreview()
  // Rebuilding the DOM drops the native selection; keep the caret where the user was typing.
  const caret = preserveCaret && editor.value.contains(document.activeElement) ? currentSerializedSelection() : null
  const previousValue = caret ? editorValue() : ''
  // Emptying the element also resets its scroll position, which makes the view jump back to the first line.
  const previousScrollTop = editor.value.scrollTop
  const previousScrollLeft = editor.value.scrollLeft
  const previousCaretTop = caret ? caretOffsetInContent() : null
  editor.value.querySelectorAll<HTMLElement>('.scene-prompt-editor__duration-icon, .scene-prompt-editor__audio-icon, .scene-prompt-editor__kind-icon').forEach(host => render(null, host))
  const fragment = document.createDocumentFragment()
  if (value) {
    const lines = value.split('\n')
    lines.forEach((line, lineIndex) => {
      const dialogue = splitDirectorDialogueLine(line)
      if (dialogue) {
        appendRichSegment(fragment, dialogue.prefix, `L${lineIndex}`)
        fragment.append(createDialogueNode(dialogue.speech))
      } else {
        appendRichSegment(fragment, line, `L${lineIndex}`)
      }
      if (lineIndex < lines.length - 1) {
        fragment.append(document.createElement('br'))
      }
    })
  } else {
    fragment.append(document.createElement('br'))
  }
  editor.value.replaceChildren(fragment)
  editor.value.dataset.empty = value ? 'false' : 'true'
  if (caret) placeCaretAtSerializedOffset(preservedCaretOffset(previousValue, caret.start, value))
  editor.value.scrollLeft = previousScrollLeft
  if (caret && previousCaretTop !== null) {
    const caretTop = caretOffsetInContent()
    if (caretTop !== null) {
      editor.value.scrollTop = previousScrollTop + (caretTop - previousCaretTop)
      return
    }
  }
  editor.value.scrollTop = previousScrollTop
}

// Caret line position measured inside the scrollable content, so it survives scroll offsets.
function caretOffsetInContent(): number | null {
  const root = editor.value
  const rect = caretRect()
  if (!root || !rect) return null
  return rect.top - root.getBoundingClientRect().top + root.scrollTop
}

function caretRect(): DOMRect | null {
  const root = editor.value
  const selection = window.getSelection()
  if (!root || !selection?.rangeCount) return null
  const range = selection.getRangeAt(0)
  if (!root.contains(range.startContainer)) return null
  // jsdom implements neither geometry API; without a rect there is simply nothing to keep in view.
  const rects = typeof range.getClientRects === 'function' ? range.getClientRects() : []
  const rect = rects[0] || (typeof range.getBoundingClientRect === 'function' ? range.getBoundingClientRect() : null)
  return rect && (rect.width || rect.height) ? rect : null
}

// Scroll just enough to bring the caret line back into the visible area.
function revealCaret() {
  const root = editor.value
  const rect = caretRect()
  if (!root || !rect) return
  const top = rect.top - root.getBoundingClientRect().top
  if (top < 0) root.scrollTop += top - 4
  else if (top + rect.height > root.clientHeight) root.scrollTop += top + rect.height - root.clientHeight + 4
}

// Locate the old caret inside the rebuilt text by its surrounding context first; fall back to
// the raw offset when the edit changed the text right around the caret.
function preservedCaretOffset(previous: string, start: number, next: string) {
  const contextBefore = previous.slice(Math.max(0, start - 24), start)
  const contextAfter = previous.slice(start, start + 24)
  const anchored = next.indexOf(`${contextBefore}${contextAfter}`)
  if (anchored >= 0) return anchored + contextBefore.length
  // Storyboard lines repeat, so always take the occurrence closest to where the caret was.
  if (contextAfter) {
    const after = nearestIndex(next, contextAfter, start)
    if (after >= 0) return after
  }
  for (const length of [24, 16, 8]) {
    if (contextBefore.length < length) continue
    const before = nearestIndex(next, contextBefore.slice(-length), start)
    if (before >= 0) return before + length
  }
  return Math.min(start, next.length)
}

function nearestIndex(value: string, needle: string, position: number) {
  let best = -1
  for (let index = value.indexOf(needle); index >= 0; index = value.indexOf(needle, index + 1)) {
    if (best < 0 || Math.abs(index - position) < Math.abs(best - position)) best = index
  }
  return best
}

function serializeNode(node: Node): string {
  if (node.nodeType === Node.TEXT_NODE) return node.textContent || ''
  if (!(node instanceof HTMLElement)) return ''
  if (node.dataset.syntax) return node.dataset.syntax
  if (node.tagName === 'BR') return '\n'
  const content = [...node.childNodes].map(serializeNode).join('')
  return node.tagName === 'DIV' || node.tagName === 'P' ? `${content}\n` : content
}

function editorValue() {
  if (!editor.value) return ''
  return [...editor.value.childNodes]
    .map(serializeNode)
    .join('')
    .replace(/\u00a0/g, ' ')
    .replace(/\n$/, '')
}

function emitEditorValue(mergeTyping = false) {
  const value = editorValue()
  recordHistory(value, mergeTyping)
  if (value !== props.modelValue) emit('update:modelValue', value)
}

function serializedOffsetForPoint(root: HTMLElement, targetContainer: Node, targetOffset: number): number {
  let count = 0
  let found = false
  function walk(node: Node) {
    if (found) return
    if (node === targetContainer) {
      if (node.nodeType === Node.TEXT_NODE) {
        count += Math.min(targetOffset, (node.textContent || '').replace(/\u00a0/g, ' ').length)
      } else {
        const limit = Math.min(targetOffset, node.childNodes.length)
        for (let i = 0; i < limit; i++) {
          count += serializeNode(node.childNodes[i]!).replace(/\u00a0/g, ' ').length
        }
      }
      found = true
      return
    }
    if (node.nodeType === Node.TEXT_NODE) {
      count += (node.textContent || '').replace(/\u00a0/g, ' ').length
      return
    }
    if (!(node instanceof HTMLElement)) return
    if (node.dataset.syntax) {
      if (node.contains(targetContainer)) {
        count += targetOffset > 0 ? node.dataset.syntax.length : 0
        found = true
      } else {
        count += node.dataset.syntax.length
      }
      return
    }
    if (node.tagName === 'BR') {
      count += 1
      return
    }
    for (const child of node.childNodes) {
      walk(child)
      if (found) return
    }
    if (node.tagName === 'DIV' || node.tagName === 'P') count += 1
  }
  walk(root)
  return count
}

function currentSerializedSelection(): { start: number; end: number } | null {
  const root = editor.value
  const selection = window.getSelection()
  if (!root || !selection?.rangeCount) return null
  const range = selection.getRangeAt(0)
  if (!root.contains(range.startContainer) || !root.contains(range.endContainer)) return null
  const a = serializedOffsetForPoint(root, range.startContainer, range.startOffset)
  const b = range.collapsed ? a : serializedOffsetForPoint(root, range.endContainer, range.endOffset)
  return a <= b ? { start: a, end: b } : { start: b, end: a }
}

function placeCaretAtSerializedOffset(targetOffset: number) {
  const root = editor.value
  const selection = window.getSelection()
  if (!root || !selection) return
  let remaining = Math.max(0, targetOffset)
  const range = document.createRange()
  let placed = false

  function locate(parent: Node): boolean {
    for (const child of parent.childNodes) {
      if (child.nodeType === Node.TEXT_NODE) {
        const len = (child.textContent || '').length
        if (remaining <= len) {
          range.setStart(child, remaining)
          range.collapse(true)
          placed = true
          return true
        }
        remaining -= len
      } else if (child instanceof HTMLElement) {
        if (child.dataset.syntax) {
          const len = child.dataset.syntax.length
          if (remaining === 0) {
            range.setStartBefore(child)
            range.collapse(true)
            placed = true
            return true
          }
          if (remaining <= len) {
            range.setStartAfter(child)
            range.collapse(true)
            placed = true
            return true
          }
          remaining -= len
        } else if (child.tagName === 'BR') {
          if (remaining === 0) {
            range.setStartBefore(child)
            range.collapse(true)
            placed = true
            return true
          }
          remaining -= 1
          if (remaining === 0) {
            range.setStartAfter(child)
            range.collapse(true)
            placed = true
            return true
          }
        } else if (locate(child)) {
          return true
        }
      }
    }
    return false
  }

  locate(root)
  if (!placed) {
    range.selectNodeContents(root)
    range.collapse(false)
  }
  selection.removeAllRanges()
  selection.addRange(range)
}

function applyHistoryStep(delta: -1 | 1): boolean {
  const currentDom = editorValue()
  if (delta === -1 && currentDom !== historyEntries[historyIndex]) {
    recordHistory(currentDom, false)
  }
  const nextIndex = historyIndex + delta
  if (nextIndex < 0 || nextIndex >= historyEntries.length) return false
  applyingHistory = true
  try {
    historyIndex = nextIndex
    const target = historyEntries[historyIndex] ?? ''
    menuOpen.value = false
    closeDurationEditor()
    renderValue(target)
    editor.value?.focus()
    placeCaretAtSerializedOffset(target.length)
    if (target !== props.modelValue) emit('update:modelValue', target)
    return true
  } finally {
    applyingHistory = false
  }
}

function handlePaste(event: ClipboardEvent) {
  const rawText = event.clipboardData?.getData('text/plain')
  if (rawText === undefined || rawText === null) return
  event.preventDefault()
  const before = editorValue()
  recordHistory(before, false)
  const cleanPasted = rawText.replace(/\r\n?/g, '\n')
  const sel = currentSerializedSelection() ?? { start: before.length, end: before.length }
  const next = `${before.slice(0, sel.start)}${cleanPasted}${before.slice(sel.end)}`
  menuOpen.value = false
  renderValue(next)
  editor.value?.focus()
  placeCaretAtSerializedOffset(sel.start + cleanPasted.length)
  recordHistory(next, false)
  if (next !== props.modelValue) emit('update:modelValue', next)
}

function selectionInsideEditor() {
  const selection = window.getSelection()
  const node = selection?.anchorNode
  return Boolean(selection && node && editor.value?.contains(node))
}

function placeMenu(rect?: DOMRect) {
  const anchor = rect || editor.value?.getBoundingClientRect()
  if (!anchor) return
  const width = Math.min(340, window.innerWidth - 24)
  const preferredLeft = rect ? rect.left : anchor.left + 14
  const left = Math.max(12, Math.min(preferredLeft, window.innerWidth - width - 12))
  const desiredTop = rect ? rect.bottom + 8 : anchor.top + 42
  const top = desiredTop + 340 > window.innerHeight
    ? Math.max(12, (rect?.top || anchor.top) - 348)
    : desiredTop
  menuPosition.value = { left, top }
}

function refreshMentionTrigger() {
  const selection = window.getSelection()
  if (!selection?.rangeCount || !selectionInsideEditor()) {
    menuOpen.value = false
    return
  }
  const node = selection.anchorNode
  if (!(node instanceof Text)) {
    menuOpen.value = false
    return
  }
  const textBeforeCaret = node.data.slice(0, selection.anchorOffset)
  const match = textBeforeCaret.match(/@([^@\s{}]*)$/)
  if (!match) {
    menuOpen.value = false
    return
  }
  triggerTextNode.value = node
  triggerStartOffset.value = selection.anchorOffset - match[0].length
  query.value = match[1] || ''
  activeIndex.value = 0
  const range = selection.getRangeAt(0)
  placeMenu(typeof range.getBoundingClientRect === 'function' ? range.getBoundingClientRect() : undefined)
  menuOpen.value = true
}

function handleInput() {
  if (editor.value) editor.value.dataset.empty = editorValue() ? 'false' : 'true'
  emitEditorValue(true)
  refreshMentionTrigger()
}

function setCaretAfter(node: Node) {
  const range = document.createRange()
  range.setStartAfter(node)
  range.collapse(true)
  const selection = window.getSelection()
  selection?.removeAllRanges()
  selection?.addRange(range)
}

function selectMention(option: ScenePromptMentionOption) {
  const selection = window.getSelection()
  const textNode = triggerTextNode.value
  if (!selection?.rangeCount || !textNode || !editor.value?.contains(textNode)) return
  const range = document.createRange()
  range.setStart(textNode, Math.min(triggerStartOffset.value, textNode.length))
  range.setEnd(selection.anchorNode || textNode, selection.anchorOffset)
  range.deleteContents()
  const mention = createMentionNode(option)
  const spacer = document.createTextNode(' ')
  range.insertNode(spacer)
  range.insertNode(mention)
  setCaretAfter(spacer)
  menuOpen.value = false
  query.value = ''
  emitEditorValue()
  if (option.kind === 'duration') openDurationEditor(mention)
  else editor.value.focus()
}

function openPreview(option: ScenePromptMentionOption) {
  closeHoverPreview()
  if (option.previewUrl) previewOption.value = option
}

function closeHoverPreview() {
  hoverPreviewOption.value = null
}

function placeHoverPreview(anchor: HTMLElement) {
  const rect = anchor.getBoundingClientRect()
  const width = Math.min(420, window.innerWidth - 24)
  const height = Math.min(width * 9 / 16, window.innerHeight - 24)
  const gap = 12
  const left = Math.max(12, Math.min(
    rect.left + rect.width / 2 - width / 2,
    window.innerWidth - width - 12,
  ))
  const spaceAbove = rect.top - gap
  const spaceBelow = window.innerHeight - rect.bottom - gap
  const showAbove = spaceAbove >= height || spaceAbove >= spaceBelow
  const preferredTop = showAbove ? rect.top - height - gap : rect.bottom + gap
  const top = Math.max(12, Math.min(preferredTop, window.innerHeight - height - 12))
  hoverPreviewPosition.value = { left, top }
}

function showHoverPreview(mention: HTMLElement) {
  if (!props.focusMode) return
  const option = renderedOptions.value.find(item => item.id === mention.dataset.mentionId)
  if (!option || option.kind === 'audio' || option.kind === 'duration' || !(option.previewUrl || option.thumbnailUrl)) return
  placeHoverPreview(mention)
  hoverPreviewOption.value = option
}

function mentionFromEvent(event: Event) {
  const target = event.target
  return target instanceof Element ? target.closest<HTMLElement>('[data-mention-id]') : null
}

function handleEditorPointerover(event: PointerEvent) {
  const mention = mentionFromEvent(event)
  if (!mention || (event.relatedTarget instanceof Node && mention.contains(event.relatedTarget))) return
  showHoverPreview(mention)
}

function handleEditorPointerout(event: PointerEvent) {
  const mention = mentionFromEvent(event)
  if (!mention || (event.relatedTarget instanceof Node && mention.contains(event.relatedTarget))) return
  if (hoverPreviewOption.value?.id === mention.dataset.mentionId) closeHoverPreview()
}

function handleEditorFocusin(event: FocusEvent) {
  const mention = mentionFromEvent(event)
  if (mention) showHoverPreview(mention)
}

function handleEditorFocusout(event: FocusEvent) {
  const related = event.relatedTarget
  if (!(related instanceof Element) || (!editor.value?.contains(related) && !related.closest('.scene-prompt-mentions') && !related.closest('.scene-duration-editor'))) {
    const current = editorValue()
    if (current.includes('@')) {
      renderValue(current, false)
      emitEditorValue()
    }
  }
  const mention = mentionFromEvent(event)
  if (!mention || (related instanceof Node && mention.contains(related))) return
  if (hoverPreviewOption.value?.id === mention.dataset.mentionId) closeHoverPreview()
}

function syncAudioMentionState() {
  editor.value?.querySelectorAll<HTMLElement>('[data-mention-kind="audio"]').forEach(mention => {
    const isPlaying = mention.dataset.mentionId === playingAudioMentionId.value
    mention.classList.toggle('is-playing', isPlaying)
    mention.setAttribute('aria-pressed', String(isPlaying))
    const icon = mention.querySelector<HTMLElement>('.scene-prompt-editor__audio-icon')
    if (icon) render(h(isPlaying ? Pause : Volume2, { size: 13, strokeWidth: 2.2 }), icon)
  })
}

function stopAudioReference() {
  const audio = playingAudio
  playingAudio = null
  if (audio) {
    audio.onended = null
    audio.onerror = null
    audio.pause()
  }
  playingAudioMentionId.value = ''
  syncAudioMentionState()
}

function toggleAudioReference(option: ScenePromptMentionOption) {
  if (!option.audioUrl) return
  if (playingAudioMentionId.value === option.id && playingAudio) {
    stopAudioReference()
    return
  }
  stopAudioReference()
  const audio = new Audio(option.audioUrl)
  playingAudio = audio
  playingAudioMentionId.value = option.id
  const finish = () => {
    if (playingAudio === audio) stopAudioReference()
  }
  audio.onended = finish
  audio.onerror = finish
  syncAudioMentionState()
  void audio.play().catch(finish)
}

function activateMention(option: ScenePromptMentionOption) {
  if (option.kind === 'audio') toggleAudioReference(option)
  else openPreview(option)
}

function parseDurationSyntax(value = '') {
  const mention = parseDurationMention(value)
  if (mention?.seconds !== null && mention?.seconds !== undefined) return String(mention.seconds)
  const plain = /^(\d+(?:\.\d+)?)s$/i.exec(value.trim())
  return plain ? plain[1]! : ''
}

function placeDurationEditor(anchor: HTMLElement) {
  const rect = anchor.getBoundingClientRect()
  const width = Math.min(248, window.innerWidth - 24)
  const left = Math.max(12, Math.min(rect.left, window.innerWidth - width - 12))
  const desiredTop = rect.bottom + 8
  durationPosition.value = {
    left,
    top: desiredTop + 174 > window.innerHeight ? Math.max(12, rect.top - 182) : desiredTop,
  }
}

function openDurationEditor(anchor: HTMLElement) {
  durationAnchor.value = anchor
  durationValue.value = parseDurationSyntax(anchor.dataset.syntax)
  placeDurationEditor(anchor)
  durationEditorOpen.value = true
  menuOpen.value = false
  void nextTick(() => durationInput.value?.focus())
}

function closeDurationEditor() {
  durationEditorOpen.value = false
  durationAnchor.value = null
}

function confirmDuration() {
  if (!durationIsValid.value || !durationAnchor.value) return
  const anchor = durationAnchor.value
  const normalized = durationNumber.value
  const plainSecondsSyntax = /^\d+(?:\.\d+)?s$/i.test((anchor.dataset.syntax || '').trim())
  anchor.dataset.syntax = plainSecondsSyntax ? `${normalized}s` : tr('@{镜头时长:{p0}s}', { p0: normalized })
  anchor.dataset.mentionId = `duration-${normalized}`
  anchor.setAttribute('aria-label', tr('{p0}s，点击更改时间', { p0: normalized }))
  const label = anchor.querySelector(':scope > span:last-child')
  if (label) label.textContent = `${normalized}s`
  emitEditorValue()
  closeDurationEditor()
  // The parent may rewrite other lines (time ranges) in response, which rebuilds the editor and
  // replaces this pill; remember its position so the caret still lands right after the new one.
  const durationIndex = [...(editor.value?.querySelectorAll('[data-mention-kind="duration"]') ?? [])].indexOf(anchor)
  void nextTick(() => {
    const root = editor.value
    if (!root) return
    const target = root.contains(anchor)
      ? anchor
      : root.querySelectorAll<HTMLElement>('[data-mention-kind="duration"]')[durationIndex]
    if (!target || !root.contains(target)) return
    const scrollTop = root.scrollTop
    root.focus()
    setCaretAfter(target)
    // Focusing can scroll the editor; keep the line the user was editing in view.
    if (root.scrollTop !== scrollTop) root.scrollTop = scrollTop
    revealCaret()
  })
}

function handleEditorClick(event: MouseEvent) {
  const target = event.target
  if (!(target instanceof Element)) return
  const mention = target.closest<HTMLElement>('[data-mention-id]')
  if (!mention) return
  if (mention.dataset.mentionKind === 'duration') {
    openDurationEditor(mention)
    return
  }
  const option = renderedOptions.value.find(item => item.id === mention.dataset.mentionId)
  if (option) activateMention(option)
}

function handleEditorPointerdown(event: PointerEvent) {
  const target = event.target
  if (!(target instanceof Element)) return
  const mention = target.closest<HTMLElement>('[data-mention-kind="audio"]')
  if (!mention) return
  // 音色标签是播放控件，不参与富文本选区，避免点击后出现浏览器蓝色选中态。
  event.preventDefault()
}

function deleteMentionAtSelection(backward: boolean) {
  const root = editor.value
  const selection = window.getSelection()
  if (!root || !selection?.rangeCount) return false
  const range = selection.getRangeAt(0).cloneRange()
  if (!root.contains(range.startContainer) || !root.contains(range.endContainer)) return false
  if (!range.collapsed) {
    const mentions = [...root.querySelectorAll<HTMLElement>('[data-mention-id]')]
      .filter(mention => range.intersectsNode(mention))
    if (!mentions.length) return false
    for (const mention of mentions) {
      if (mention.contains(range.startContainer)) range.setStartBefore(mention)
      if (mention.contains(range.endContainer)) range.setEndAfter(mention)
    }
  } else {
    const container = range.startContainer
    const element = container instanceof Element ? container : container.parentElement
    let mention = element?.closest<HTMLElement>('[data-mention-id]') || null
    if (!mention) {
      let node: Node | null = container
      const offset = range.startOffset
      if (container instanceof Text) {
        if (backward ? offset !== 0 : offset !== container.length) return false
      } else {
        const child = container.childNodes[backward ? offset - 1 : offset]
        if (child) node = child
      }
      if (node === container) {
        while (node && node !== root && !(backward ? node.previousSibling : node.nextSibling)) node = node.parentNode
        node = node && node !== root ? (backward ? node.previousSibling : node.nextSibling) : null
      }
      while (node) {
        if (node instanceof HTMLElement && node.dataset.mentionId) { mention = node; break }
        if (node instanceof Text) {
          if (node.data.replace(/\u200b/g, '')) return false
          node = backward ? node.previousSibling : node.nextSibling
        } else {
          node = backward ? node.lastChild : node.firstChild
        }
      }
    }
    if (!mention || !root.contains(mention)) return false
    range.selectNode(mention)
  }
  range.deleteContents()
  range.collapse(true)
  root.focus()
  selection.removeAllRanges()
  selection.addRange(range)
  menuOpen.value = false
  closeHoverPreview()
  handleInput()
  return true
}

function handleBeforeInput(event: InputEvent) {
  if (event.isComposing) return
  if (event.inputType === 'historyUndo') {
    event.preventDefault()
    applyHistoryStep(-1)
    return
  }
  if (event.inputType === 'historyRedo') {
    event.preventDefault()
    applyHistoryStep(1)
    return
  }
  if (event.inputType === 'deleteContentBackward' || event.inputType === 'deleteContentForward') {
    recordHistory(editorValue(), false)
    if (deleteMentionAtSelection(event.inputType === 'deleteContentBackward')) event.preventDefault()
  }
}

function handleEditorKeydown(event: KeyboardEvent) {
  if (!event.isComposing && (event.ctrlKey || event.metaKey) && !event.altKey) {
    const lower = event.key.toLowerCase()
    if (lower === 'z' && !event.shiftKey) {
      event.preventDefault()
      applyHistoryStep(-1)
      return
    }
    if ((lower === 'z' && event.shiftKey) || (!event.metaKey && lower === 'y')) {
      event.preventDefault()
      applyHistoryStep(1)
      return
    }
  }
  if (!event.isComposing && (event.key === 'Backspace' || event.key === 'Delete')) {
    recordHistory(editorValue(), false)
    if (deleteMentionAtSelection(event.key === 'Backspace')) {
      event.preventDefault()
      return
    }
  }
  const target = event.target
  if (target instanceof Element) {
    const mention = target.closest<HTMLElement>('[data-mention-id]')
    if (mention && (event.key === 'Enter' || event.key === ' ')) {
      event.preventDefault()
      if (mention.dataset.mentionKind === 'duration') {
        openDurationEditor(mention)
        return
      }
      const option = renderedOptions.value.find(item => item.id === mention.dataset.mentionId)
      if (option) activateMention(option)
      return
    }
  }
  if (!menuOpen.value) return
  if (event.key === 'ArrowDown') {
    event.preventDefault()
    activeIndex.value = filteredOptions.value.length ? (activeIndex.value + 1) % filteredOptions.value.length : 0
  } else if (event.key === 'ArrowUp') {
    event.preventDefault()
    activeIndex.value = filteredOptions.value.length ? (activeIndex.value - 1 + filteredOptions.value.length) % filteredOptions.value.length : 0
  } else if (event.key === 'Enter' && activeOption.value) {
    event.preventDefault()
    selectMention(activeOption.value)
  } else if (event.key === 'Escape') {
    event.preventDefault()
    menuOpen.value = false
  }
}

function closeMenuFromOutside(event: PointerEvent) {
  const target = event.target
  if (!(target instanceof Element)) return
  if (!target.closest('.scene-prompt-editor') && !target.closest('.scene-prompt-mentions')) menuOpen.value = false
  if (!target.closest('.scene-duration-editor') && !target.closest('[data-mention-kind="duration"]')) closeDurationEditor()
}

function closePreview() {
  previewOption.value = null
}

function consumeEscape() {
  if (durationEditorOpen.value) {
    closeDurationEditor()
    return true
  }
  if (previewOption.value) {
    closePreview()
    return true
  }
  if (menuOpen.value) {
    menuOpen.value = false
    return true
  }
  return false
}

function handleWindowKeydown(event: KeyboardEvent) {
  if (event.key === 'Escape' && consumeEscape()) event.preventDefault()
}

watch(() => props.scene?.id, id => {
  if (id !== trackedSceneId) {
    resetHistory(props.modelValue)
  }
})

watch(() => props.modelValue, nextValue => {
  if (props.scene?.id !== trackedSceneId) {
    resetHistory(nextValue)
  } else if (!applyingHistory) {
    recordHistory(nextValue, false)
  }
  if (editorValue() === nextValue) return
  renderValue(nextValue)
})

watch(() => renderedOptions.value.map(option => [
  option.id,
  option.kind,
  option.label,
  option.syntax,
  option.previewUrl || '',
  option.audioUrl || '',
  option.thumbnailUrl || '',
  option.description || '',
  (option.aliases || []).join('\u0003'),
].join('\u0001')).join('\u0002'), () => {
  renderValue()
})

watch(filteredOptions, items => {
  if (activeIndex.value >= items.length) activeIndex.value = 0
})

watch([menuOpen, activeOption, filteredOptions], () => {
  const list = mentionList.value
  const selected = list?.querySelector<HTMLElement>('[role="option"][aria-selected="true"]')
  if (!menuOpen.value || !list || !selected) return
  const top = list.getBoundingClientRect().top + list.clientTop
  const bounds = selected.getBoundingClientRect()
  // Scroll only the menu; scrollIntoView can also move the editor and page.
  if (bounds.top < top) list.scrollTop += bounds.top - top
  else if (bounds.bottom > top + list.clientHeight) list.scrollTop += bounds.bottom - top - list.clientHeight
}, { flush: 'post' })

onMounted(() => {
  renderValue()
  document.addEventListener('pointerdown', closeMenuFromOutside)
  window.addEventListener('keydown', handleWindowKeydown)
})

onBeforeUnmount(() => {
  stopAudioReference()
  editor.value?.querySelectorAll<HTMLElement>('.scene-prompt-editor__duration-icon, .scene-prompt-editor__audio-icon, .scene-prompt-editor__kind-icon').forEach(host => render(null, host))
  document.removeEventListener('pointerdown', closeMenuFromOutside)
  window.removeEventListener('keydown', handleWindowKeydown)
})
</script>

<template>
  <section class="scene-prompt-editor" :class="{ 'is-embedded': embedded, 'is-focus-mode': focusMode }">
    <div
      ref="editor"
      class="scene-prompt-editor__input"
      contenteditable="true"
      role="textbox"
      aria-multiline="true"
      :aria-label="tr('分镜视频提示词，输入艾特符号可添加引用')"
      :data-placeholder="placeholder"
      spellcheck="true"
      @beforeinput="handleBeforeInput"
      @input="handleInput"
      @paste="handlePaste"
      @scroll.passive="closeHoverPreview"
      @pointerdown="handleEditorPointerdown"
      @pointerover="handleEditorPointerover"
      @pointerout="handleEditorPointerout"
      @click="handleEditorClick"
      @focusin="handleEditorFocusin"
      @focusout="handleEditorFocusout"
      @keydown="handleEditorKeydown"
    />

    <Teleport to="body">
      <Transition name="scene-prompt-hover-preview">
        <aside
          v-if="focusMode && hoverPreviewOption && hoverPreviewSource"
          class="scene-prompt-hover-preview"
          :class="`is-${hoverPreviewOption.kind}`"
          :style="hoverPreviewStyle"
          role="tooltip"
          :aria-label="tr('{p0}预览', { p0: hoverPreviewOption.label })"
        >
          <video v-if="hoverPreviewOption.kind === 'video'" :src="hoverPreviewSource" muted autoplay loop playsinline preload="metadata" />
          <img v-else :src="hoverPreviewSource" :alt="hoverPreviewOption.label" />
        </aside>
      </Transition>
    </Teleport>

    <Teleport to="body">
      <Transition name="scene-prompt-menu">
        <section v-if="menuOpen" class="scene-prompt-mentions" :style="menuStyle" role="listbox" :aria-label="tr('选择提示词引用')" @pointerdown.stop>
          <header><AtSign :size="14" /><span>{{ tr('选择引用') }}</span><small>{{ tr('输入名称筛选') }}</small></header>
          <div v-if="filteredOptions.length" ref="mentionList" class="scene-prompt-mentions__groups">
            <section v-for="group in groupedOptions" :key="group.label">
              <h3>{{ group.label }}</h3>
              <button
                v-for="option in group.items"
                :key="option.id"
                type="button"
                role="option"
                :aria-selected="activeOption?.id === option.id"
                :class="{ 'is-active': activeOption?.id === option.id }"
                @pointerdown.prevent="selectMention(option)"
              >
                <span class="scene-prompt-mentions__thumb">
                  <component :is="iconFor(option.kind)" :size="16" />
                  <img v-if="option.thumbnailUrl && option.kind !== 'video'" :src="option.thumbnailUrl" alt="" @error="fallbackImage($event, option.fallbackUrl || option.previewUrl)" />
                  <video v-else-if="option.thumbnailUrl && option.kind === 'video'" :src="option.thumbnailUrl" muted playsinline preload="metadata" />
                </span>
                <span><strong>{{ option.label }}</strong><small>{{ option.description || option.group }}</small></span>
              </button>
            </section>
            <section v-if="durationMentionOption" class="scene-prompt-mentions__actions">
              <button
                type="button"
                role="option"
                :aria-selected="activeOption?.id === durationMentionOption.id"
                :class="{ 'is-active': activeOption?.id === durationMentionOption.id }"
                @pointerdown.prevent="selectMention(durationMentionOption)"
              >
                <span class="scene-prompt-mentions__action-icon"><Clock3 :size="17" /></span>
                <span><strong>{{ tr('添加镜头时长') }}</strong><small>{{ tr('插入后可点击修改 1–30 秒') }}</small></span>
              </button>
            </section>
          </div>
          <p v-else>{{ tr('没有匹配的引用') }}</p>
          <footer><kbd>↑</kbd><kbd>↓</kbd>{{ tr('选择') }} <kbd>Enter</kbd>{{ tr('插入') }} <kbd>Esc</kbd>{{ tr('关闭') }}</footer>
        </section>
      </Transition>
    </Teleport>

    <Teleport to="body">
      <Transition name="scene-prompt-menu">
        <form v-if="durationEditorOpen" class="scene-duration-editor" :style="durationStyle" @submit.prevent="confirmDuration" @pointerdown.stop>
          <strong>{{ tr('更改时间') }}</strong>
          <label>
            <input ref="durationInput" v-model="durationValue" type="number" :min="durationField === 'internal' ? 0 : 1" max="30" :step="durationField === 'total' ? 1 : 'any'" :inputmode="durationField === 'total' ? 'numeric' : 'decimal'" :placeholder="durationField === 'internal' ? tr('时长（秒）') : tr('请输入时长（1-30）')" :aria-label="durationField === 'internal' ? tr('时长（秒）') : tr('镜头时长，1 到 30 秒')" />
            <span>s</span>
          </label>
          <div>
            <AppButton type="button" variant="secondary" size="sm" @click="closeDurationEditor">{{ tr('取消') }}</AppButton>
            <AppButton type="submit" variant="primary" size="sm" :disabled="!durationIsValid">{{ tr('确认') }}</AppButton>
          </div>
        </form>
      </Transition>
    </Teleport>

    <ImageLightbox
      :open="Boolean(imagePreview?.previewUrl)"
      :images="previewGallery"
      :src="imagePreview?.previewUrl || ''"
      :alt="imagePreview?.label || tr('引用图片')"
      @close="closePreview"
    />
    <VideoPreviewDialog
      :open="Boolean(previewOption?.kind === 'video' && previewOption.previewUrl)"
      :src="previewOption?.previewUrl || ''"
      :title="previewOption?.label || tr('参考视频')"
      @close="closePreview"
    />
  </section>
</template>

<style scoped>
.scene-prompt-editor { display: grid; min-width: 0; min-height: 420px; grid-template-rows: minmax(0,1fr); overflow: hidden; border: 1px solid color-mix(in srgb,var(--app-border) 84%,transparent); border-radius: 14px; color: var(--app-text); background: var(--app-surface); box-shadow: 0 1px 2px rgb(17 24 39 / 3%),0 8px 24px rgb(17 24 39 / 2%); transition: border-color .18s ease,box-shadow .18s ease; }
.scene-prompt-editor:focus-within { border-color: color-mix(in srgb,var(--app-accent) 46%,var(--app-border)); box-shadow: 0 0 0 3px color-mix(in srgb,var(--app-accent) 9%,transparent),0 10px 28px rgb(17 24 39 / 4%); }
.scene-prompt-editor.is-embedded { min-height: 320px; align-self: stretch; border: 0; border-radius: 0; background: transparent; box-shadow: none; }
.scene-prompt-editor.is-embedded:focus-within { border-color: transparent; box-shadow: none; }
.scene-prompt-editor.is-focus-mode { width: 100%; height: 100%; min-height: 0; max-height: none; border: 0; border-radius: 0; background: transparent; box-shadow: none; }
.scene-prompt-editor.is-focus-mode:focus-within { border-color: transparent; box-shadow: none; }
.scene-prompt-editor__input { min-width: 0; min-height: 420px; overflow: auto; padding: 1px 16px 20px; outline: 0; color: var(--app-text-secondary); background: var(--app-surface); font-size: 11px; line-height: 1.9; white-space: pre-wrap; overflow-wrap: anywhere; caret-color: var(--app-accent); }
/* Limit content-driven height, but fill any taller row established by the adjacent panels. */
.scene-prompt-editor.is-embedded .scene-prompt-editor__input { min-height: 100%; max-height: 600px; overflow-y: auto; background: transparent; scrollbar-width: none; }
.scene-prompt-editor.is-embedded .scene-prompt-editor__input::-webkit-scrollbar { display: none; }
.scene-prompt-editor.is-focus-mode .scene-prompt-editor__input { height: 100%; min-height: 0; max-height: none; padding: 24px 28px 40px; background: transparent; font-size: 14px; line-height: 2; scrollbar-width: thin; scrollbar-color: var(--app-border-strong) transparent; }
.scene-prompt-editor__input:focus { background: color-mix(in srgb,var(--app-surface) 98%,var(--app-accent)); }
.scene-prompt-editor__input[data-empty='true']::before { color: var(--app-text-muted); content: attr(data-placeholder); pointer-events: none; }
.scene-prompt-editor__input :deep(.scene-prompt-editor__mention) { display: inline-flex; max-width: 220px; min-height: 24px; align-items: center; gap: 5px; margin: 0 2px; padding: 2px 7px 2px 3px; border-radius: 7px; color: var(--app-text-secondary); background: var(--app-surface-muted); box-shadow: inset 0 0 0 1px var(--app-border); font-size: 10px; font-weight: 650; line-height: 20px; vertical-align: middle; user-select: all; }
.scene-prompt-editor__input :deep(.scene-prompt-editor__mention[role='button']) { cursor: zoom-in; }
.scene-prompt-editor__input :deep(.scene-prompt-editor__mention.is-audio[role='button']),.scene-prompt-editor__input :deep(.scene-prompt-editor__mention.is-duration[role='button']) { cursor: pointer; }
.scene-prompt-editor__input :deep(.scene-prompt-editor__mention[role='button']:hover),.scene-prompt-editor__input :deep(.scene-prompt-editor__mention[role='button']:focus-visible) { color: var(--app-accent); background: var(--app-accent-soft); box-shadow: inset 0 0 0 1px var(--app-border-strong); }
.scene-prompt-editor__input :deep(.scene-prompt-editor__mention img),.scene-prompt-editor__input :deep(.scene-prompt-editor__mention video) { width: 22px; height: 20px; flex: 0 0 22px; border-radius: 5px; object-fit: cover; pointer-events: none; }
.scene-prompt-editor__input :deep(.scene-prompt-editor__kind-icon) { display: inline-grid; width: 18px; height: 18px; flex: 0 0 18px; place-items: center; border-radius: 5px; color: var(--app-accent); background: color-mix(in srgb,var(--app-accent) 10%,transparent); }
.scene-prompt-editor__input :deep(.scene-prompt-editor__mention > span) { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.scene-prompt-editor__input :deep(.scene-prompt-editor__mention.is-duration) { padding-left: 7px; color: var(--app-accent); background: var(--app-accent-soft); }
.scene-prompt-editor__input :deep(.scene-prompt-editor__dialogue) { display: inline; margin: 0 2px; padding: 2px 8px 2px 7px; border-radius: 7px; color: var(--app-text); background: color-mix(in srgb,var(--app-accent) 7%,var(--app-surface-muted)); box-shadow: inset 0 0 0 1px color-mix(in srgb,var(--app-accent) 20%,var(--app-border)); font-weight: 500; -webkit-box-decoration-break: clone; box-decoration-break: clone; }
.scene-prompt-editor__input :deep(.scene-prompt-editor__dialogue:empty) { display: none; }
.scene-prompt-editor__input :deep(.scene-prompt-editor__dialogue::before) { content: ''; display: inline-block; width: 13px; height: 13px; margin-right: 5px; vertical-align: -2px; background-color: var(--app-accent); -webkit-mask: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='black' stroke-width='2.1' stroke-linecap='round' stroke-linejoin='round'%3E%3Crect width='18' height='14' x='3' y='5' rx='3'/%3E%3Cpath d='M7 10h10M7 14h6'/%3E%3C/svg%3E") center / contain no-repeat; mask: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='black' stroke-width='2.1' stroke-linecap='round' stroke-linejoin='round'%3E%3Crect width='18' height='14' x='3' y='5' rx='3'/%3E%3Cpath d='M7 10h10M7 14h6'/%3E%3C/svg%3E") center / contain no-repeat; }
.scene-prompt-editor.is-focus-mode .scene-prompt-editor__input :deep(.scene-prompt-editor__mention) { min-height: 26px; font-size: 12px; }
.scene-prompt-editor.is-focus-mode .scene-prompt-editor__input :deep(.scene-prompt-editor__dialogue::before) { width: 14px; height: 14px; vertical-align: -2.5px; }
.scene-prompt-editor__input :deep(.scene-prompt-editor__mention.is-audio) { min-height: 22px; gap: 4px; padding: 1px 7px 1px 3px; border-radius: 8px; color: var(--app-text-secondary); background: color-mix(in srgb,var(--app-accent) 6%,var(--app-surface)); box-shadow: inset 0 0 0 1px color-mix(in srgb,var(--app-accent) 16%,var(--app-border)); user-select: none; -webkit-user-select: none; }
.scene-prompt-editor__input :deep(.scene-prompt-editor__mention.is-audio:hover),.scene-prompt-editor__input :deep(.scene-prompt-editor__mention.is-audio:focus-visible) { color: var(--app-accent); background: color-mix(in srgb,var(--app-accent) 9%,var(--app-surface)); box-shadow: inset 0 0 0 1px color-mix(in srgb,var(--app-accent) 28%,var(--app-border)); }
.scene-prompt-editor__input :deep(.scene-prompt-editor__mention.is-audio.is-playing) { color: var(--app-accent); background: color-mix(in srgb,var(--app-accent) 11%,var(--app-surface)); box-shadow: inset 0 0 0 1px color-mix(in srgb,var(--app-accent) 38%,var(--app-border)); }
.scene-prompt-editor__input :deep(.scene-prompt-editor__duration-icon),.scene-prompt-editor__input :deep(.scene-prompt-editor__audio-icon) { display: inline-grid; width: 14px; height: 14px; flex: 0 0 14px; place-items: center; color: currentColor; }
.scene-prompt-editor__input :deep(.scene-prompt-editor__audio-icon) { width: 18px; height: 18px; flex-basis: 18px; border-radius: 6px; color: var(--app-accent); background: color-mix(in srgb,var(--app-accent) 10%,transparent); transition: color .16s ease,background .16s ease,transform .16s ease; }
.scene-prompt-editor__input :deep(.scene-prompt-editor__mention.is-audio.is-playing .scene-prompt-editor__audio-icon) { color: #fff; background: var(--app-accent); transform: scale(.94); }
.scene-prompt-hover-preview { position: fixed; z-index: 178; display: block; width: min(420px,calc(100vw - 24px)); aspect-ratio: 16/9; overflow: hidden; border: 0; border-radius: 16px; background: transparent; box-shadow: none; pointer-events: none; }
.scene-prompt-hover-preview > img,.scene-prompt-hover-preview > video { display: block; width: 100%; height: 100%; border: 0; background: transparent; object-fit: cover; }
.scene-prompt-hover-preview-enter-active,.scene-prompt-hover-preview-leave-active { transition: opacity .14s ease,transform .16s cubic-bezier(.2,.72,.2,1); transform-origin: center; }
.scene-prompt-hover-preview-enter-from,.scene-prompt-hover-preview-leave-to { opacity: 0; transform: translateY(4px) scale(.985); }
.scene-prompt-mentions { position: fixed; z-index: 170; display: grid; width: min(340px,calc(100vw - 24px)); max-height: 340px; grid-template-rows: auto minmax(0,1fr) auto; overflow: hidden; border-radius: 13px; color: var(--app-text-secondary); background: var(--app-surface-raised); box-shadow: var(--app-shadow), inset 0 0 0 1px var(--app-border); backdrop-filter: blur(16px); }
.scene-prompt-mentions > header { display: flex; min-height: 40px; align-items: center; gap: 7px; padding: 0 11px; border-bottom: 1px solid var(--app-border); }
.scene-prompt-mentions > header svg { color: var(--app-accent); }
.scene-prompt-mentions > header span { font-size: 11px; font-weight: 750; }
.scene-prompt-mentions > header small { margin-left: auto; color: var(--app-text-muted); font-size: 8px; }
.scene-prompt-mentions__groups { overflow-y: auto; padding: 5px; scrollbar-width: none; }
.scene-prompt-mentions__groups::-webkit-scrollbar { display: none; }
.scene-prompt-mentions__groups section + section { margin-top: 4px; padding-top: 4px; border-top: 1px solid var(--app-border); }
.scene-prompt-mentions h3 { margin: 0; padding: 5px 7px 3px; color: var(--app-text-muted); font-size: 8px; font-weight: 700; letter-spacing: .08em; }
.scene-prompt-mentions button { display: grid; width: 100%; min-width: 0; grid-template-columns: 34px minmax(0,1fr); align-items: center; gap: 8px; padding: 6px; border: 0; border-radius: 9px; color: var(--app-text-secondary); background: transparent; font: inherit; text-align: left; cursor: pointer; }
.scene-prompt-mentions button:hover,.scene-prompt-mentions button.is-active { color: var(--app-accent); background: var(--app-accent-soft); }
.scene-prompt-mentions__thumb { position: relative; display: grid; width: 34px; height: 30px; overflow: hidden; place-items: center; border-radius: 7px; color: var(--app-text-muted); background: var(--app-surface-muted); }
.scene-prompt-mentions__thumb img,.scene-prompt-mentions__thumb video { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: cover; }
.scene-prompt-mentions__actions button { grid-template-columns: 34px minmax(0,1fr); }
.scene-prompt-mentions__action-icon { display: grid; width: 34px; height: 30px; place-items: center; border-radius: 7px; color: var(--app-text-secondary); background: var(--app-surface-muted); }
.scene-prompt-mentions button > span:last-child { display: grid; min-width: 0; gap: 2px; }
.scene-prompt-mentions button strong,.scene-prompt-mentions button small { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.scene-prompt-mentions button strong { font-size: 10px; }
.scene-prompt-mentions button small { color: var(--app-text-muted); font-size: 8px; font-weight: 450; }
.scene-prompt-mentions > p { margin: 0; padding: 28px 12px; color: var(--app-text-muted); font-size: 10px; text-align: center; }
.scene-prompt-mentions > footer { display: flex; min-height: 30px; align-items: center; gap: 4px; padding: 0 10px; border-top: 1px solid var(--app-border); color: var(--app-text-muted); font-size: 8px; }
.scene-prompt-mentions kbd { padding: 2px 4px; border-radius: 4px; color: var(--app-text-secondary); background: var(--app-surface-muted); box-shadow: inset 0 0 0 1px var(--app-border); font: inherit; }
.scene-prompt-menu-enter-active,.scene-prompt-menu-leave-active { transition: opacity .16s ease,transform .18s cubic-bezier(.2,.72,.2,1); transform-origin: top left; }
.scene-prompt-menu-enter-from,.scene-prompt-menu-leave-to { opacity: 0; transform: translateY(-4px) scale(.98); }
.scene-duration-editor { position: fixed; z-index: 175; display: grid; width: min(248px,calc(100vw - 24px)); gap: 10px; padding: 14px; border-radius: 14px; color: var(--app-text); background: var(--app-surface-raised); box-shadow: var(--app-shadow),inset 0 0 0 1px var(--app-border); }
.scene-duration-editor > strong { font-size: 12px; }
.scene-duration-editor > label { display: grid; grid-template-columns: minmax(0,1fr) auto; align-items: center; gap: 8px; }
.scene-duration-editor input { width: 100%; min-width: 0; height: 38px; padding: 0 10px; border: 1px solid var(--app-border); border-radius: 9px; outline: 0; color: var(--app-text); background: var(--app-surface); font: inherit; font-size: 11px; }
.scene-duration-editor input:focus { border-color: var(--app-accent); box-shadow: 0 0 0 3px color-mix(in srgb,var(--app-accent) 10%,transparent); }
.scene-duration-editor > label > span { color: var(--app-text-secondary); font-size: 11px; font-weight: 650; }
.scene-duration-editor > div { display: flex; justify-content: flex-end; gap: 8px; }
@media (max-width: 520px) {
  .scene-prompt-editor { min-height: 320px; }
  .scene-prompt-editor__input { min-height: 320px; }
}
@media (hover: none) { .scene-prompt-hover-preview { display: none; } }
@media (prefers-reduced-motion: reduce) {
  .scene-prompt-menu-enter-active,.scene-prompt-menu-leave-active,.scene-prompt-hover-preview-enter-active,.scene-prompt-hover-preview-leave-active { transition-duration: .01ms !important; }
}
</style>
