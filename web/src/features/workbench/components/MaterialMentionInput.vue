<script setup lang="ts">
import { tr } from '@/i18n'

import type { MaterialMention, MaterialMentionOption } from './materialMentionTypes';
import { AudioLines, Clock3, FileText, Film, Image as ImageIcon, Search } from 'lucide-vue-next';
import { computed, h, nextTick, onBeforeUnmount, onMounted, ref, render, watch } from 'vue';
import { DURATION_MENTION_SOURCE, parseDurationMention } from '@/shared/durationMention';
import { findPlainDirectorCutDuration, splitDirectorDialogueLine } from '@/shared/directorPromptTokens';

const props = defineProps<{
  modelValue: string;
  materials: MaterialMentionOption[];
  mentions: MaterialMention[];
  label: string;
  imageLimit?: number;
  videoLimit?: number;
  audioLimit?: number;
  hint?: string;
  placeholder?: string;
  showHint?: boolean;
  showReferenceCounts?: boolean;
  menuBoundary?: 'editor' | 'viewport';
}>();
const emit = defineEmits<{
  'update:modelValue': [value: string];
  'add': [material: MaterialMentionOption, prompt: string];
}>();

interface MentionTrigger {
  start: number;
  end: number;
  query: string;
}

interface EditorSelection {
  anchorOffset: number;
  focusOffset: number;
}

interface MentionHistoryEntry {
  before: string;
  after: string;
  undoCaretOffset: number;
  redoCaretOffset: number;
}

const editor = ref<HTMLDivElement | null>(null);
const container = ref<HTMLDivElement | null>(null);
const optionList = ref<HTMLDivElement | null>(null);
const trigger = ref<MentionTrigger | null>(null);
const menuStyle = ref<Record<string, string>>({});
const activeIndex = ref(0);
const focused = ref(false);
const selectedMentionElement = ref<HTMLElement | null>(null);
const durationAnchor = ref<HTMLElement | null>(null);
const durationInput = ref<HTMLInputElement | null>(null);
const durationEditorOpen = ref(false);
const durationValue = ref<string | number>('');
const durationPosition = ref({ left: 0, top: 0 });
const durationStyle = computed(() => ({ left: `${durationPosition.value.left}px`, top: `${durationPosition.value.top}px` }));
const durationNumber = computed(() => Number(durationValue.value));
const durationIsValid = computed(() => Number.isFinite(durationNumber.value) && durationNumber.value > 0 && durationNumber.value <= 30);
const failedPreviewUrls = ref(new Set<string>());
const listboxId = `material-mentions-${Math.random().toString(36).slice(2, 9)}`;
let applyingDom = false;
let pendingCaretOffset: number | null = null;
let lastExternalPointerDownAt = 0;
let previousMentionNames = new Map(props.mentions.map(item => [item.edgeKey, item.name]));
const mentionUndoStack: MentionHistoryEntry[] = [];
const mentionRedoStack: MentionHistoryEntry[] = [];
const machineMentionPattern = /[ \t]*@([0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}|[0-9a-f]{40,})(?=$|[\s，。！？、,.;；:：])/gi;

interface MentionNameChange {
  previousName: string;
  currentName?: string;
}

function escapeRegExp(value: string) {
  return value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

function cleanupMentionWhitespace(value: string) {
  return value
    .replace(/[ \t]{2,}/g, ' ')
    .replace(/(^|\n)[ \t]+/g, '$1')
    .replace(/[ \t]+(?=\n|$)/g, '');
}

function rewriteMentionMarkers(value: string, changes: MentionNameChange[]) {
  let rewritten = value;
  const replacements: Array<{ placeholder: string; value: string }> = [];
  let removed = false;

  changes.forEach((change, index) => {
    const previousName = change.previousName.trim();
    if (!previousName)
      return;
    const escapedName = escapeRegExp(previousName);
    const placeholder = (kind: string) => `\uE000mention-${index}-${kind}\uE001`;
    const nextName = change.currentName?.trim();
    const patterns = [
      { kind: 'wrapped-at', pattern: new RegExp(`【@${escapedName}】`, 'g'), next: nextName ? `【@${nextName}】` : '' },
      { kind: 'wrapped', pattern: new RegExp(`【${escapedName}】`, 'g'), next: nextName ? `【${nextName}】` : '' },
      { kind: 'braced-at', pattern: new RegExp(`@\\{${escapedName}\\}`, 'g'), next: nextName ? `@{${nextName}}` : '' },
      {
        kind: 'at',
        pattern: new RegExp(`@${escapedName}(?=$|[\\s，。！？、,.;；:：)）\\]】}])`, 'g'),
        next: nextName ? `@${nextName}` : '',
      },
    ];
    for (const item of patterns) {
      const marker = placeholder(item.kind);
      if (!item.pattern.test(rewritten))
        continue;
      item.pattern.lastIndex = 0;
      rewritten = rewritten.replace(item.pattern, marker);
      replacements.push({ placeholder: marker, value: item.next });
      removed ||= !nextName;
    }
  });

  for (const replacement of replacements)
    rewritten = rewritten.split(replacement.placeholder).join(replacement.value);
  return removed ? cleanupMentionWhitespace(rewritten) : rewritten;
}

const filteredMaterials = computed(() => {
  const query = trigger.value?.query.trim().toLocaleLowerCase() ?? '';
  return props.materials.filter((item) => {
    if (!query)
      return true;
    return item.name.toLocaleLowerCase().includes(query)
      || item.prompt.toLocaleLowerCase().includes(query);
  });
});
const menuOpen = computed(() => focused.value && trigger.value !== null);
const activeOptionId = computed(() => menuOpen.value && filteredMaterials.value[activeIndex.value]
  ? `${listboxId}-option-${activeIndex.value}`
  : undefined);

watch(() => trigger.value?.query, () => {
  activeIndex.value = 0;
  void nextTick(() => {
    scrollActiveOptionIntoView();
    updateMentionMenuPosition();
  });
});
watch(() => filteredMaterials.value.length, (length) => {
  activeIndex.value = Math.min(activeIndex.value, Math.max(0, length - 1));
  void nextTick(updateMentionMenuPosition);
});
watch(
  () => [props.modelValue, props.mentions.map(item => `${item.edgeKey}:${item.mode}:${item.name}:${item.previewUrl}:${item.assetCategory ?? ''}:${item.syntax ?? ''}`).join('|')],
  () => void nextTick(() => {
    const currentMentionNames = new Map(props.mentions.map(item => [item.edgeKey, item.name]));
    const connectedNames = new Set(props.mentions.map(item => item.name.toLocaleLowerCase()));
    const changes: MentionNameChange[] = [];
    for (const [edgeKey, previousName] of previousMentionNames) {
      const currentName = currentMentionNames.get(edgeKey);
      if (currentName !== previousName)
        changes.push({ previousName, currentName });
    }
    const sanitized = rewriteMentionMarkers(props.modelValue, changes).replace(machineMentionPattern, (marker, name: string) => {
      return connectedNames.has(name.toLocaleLowerCase()) ? marker : '';
    });
    previousMentionNames = currentMentionNames;
    if (sanitized !== props.modelValue) {
      emit('update:modelValue', sanitized);
      return;
    }
    syncEditor();
    if (pendingCaretOffset === null)
      return;
    placeCaretAtOffset(pendingCaretOffset);
    pendingCaretOffset = null;
  }),
  { immediate: true },
);
onMounted(() => {
  window.addEventListener('keydown', handleCapturedKeydown, true);
  window.addEventListener('pointerdown', handleCapturedPointerdown, true);
  window.addEventListener('resize', updateMentionMenuPosition);
  void nextTick(syncEditor);
});
onBeforeUnmount(() => {
  clearDurationIcons();
  window.removeEventListener('keydown', handleCapturedKeydown, true);
  window.removeEventListener('pointerdown', handleCapturedPointerdown, true);
  window.removeEventListener('resize', updateMentionMenuPosition);
});

function mentionPattern() {
  const names = props.mentions.map(item => item.name).filter(Boolean).sort((left, right) => right.length - left.length);
  const escaped = names.map(name => name.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'));
  const options = escaped.join('|');
  const explicit = props.mentions.flatMap(item => item.syntax ? [escapeRegExp(item.syntax)] : []);
  const named = names.length ? [`@\\{(?:${options})\\}`, `@(?:${options})`, `【@?(?:${options})】`] : [];
  return new RegExp([...explicit, ...named, DURATION_MENTION_SOURCE].join('|'), 'g');
}

function markerName(marker: string) {
  if (marker.startsWith('@{'))
    return marker.slice(2, -1);
  if (marker.startsWith('【@'))
    return marker.slice(2, -1);
  return marker.startsWith('【') ? marker.slice(1, -1) : marker.slice(1);
}

function appendText(container: HTMLElement, value: string) {
  if (value)
    container.append(document.createTextNode(value));
}

function createAudioFallbackElement() {
  const fallback = document.createElement('span');
  fallback.className = 'workbench-inline-mention__fallback is-audio';
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('viewBox', '0 0 24 24');
  svg.setAttribute('width', '14');
  svg.setAttribute('height', '14');
  svg.setAttribute('fill', 'none');
  svg.setAttribute('stroke', 'currentColor');
  svg.setAttribute('stroke-width', '2');
  svg.setAttribute('stroke-linecap', 'round');
  for (const pathData of ['M2 10v3', 'M6 6v11', 'M10 3v18', 'M14 8v7', 'M18 5v13', 'M22 10v3']) {
    const path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
    path.setAttribute('d', pathData);
    svg.append(path);
  }
  fallback.append(svg);
  return fallback;
}

function markPreviewFailed(url: string) {
  failedPreviewUrls.value = new Set([...failedPreviewUrls.value, url]);
}

function createMentionElement(mention: MaterialMention, marker = `@{${mention.name}}`) {
  const token = document.createElement('span');
  token.className = [
    'workbench-inline-mention',
    `is-${mention.mode}`,
    mention.assetCategory ? `is-asset-${mention.assetCategory}` : '',
  ].filter(Boolean).join(' ');
  token.contentEditable = 'false';
  token.dataset.edgeKey = mention.edgeKey;
  token.dataset.marker = marker;
  if (mention.assetCategory)
    token.dataset.assetCategory = mention.assetCategory;
  token.setAttribute('role', 'button');
  token.setAttribute('tabindex', '-1');
  token.setAttribute('aria-label', tr('素材引用 {p0}', { p0: mention.name }));
  token.title = tr('{p0}：{p1}（点击后按 Backspace/Delete 删除）', { p0: mention.mode === 'reference_image' ? tr('参考图') : mention.mode === 'reference_video' ? tr('参考视频') : mention.mode === 'reference_audio' ? tr('参考音频') : tr('文字素材'), p1: mention.name });

  if (mention.mode === 'reference_audio') {
    if (mention.previewUrl) {
      const image = document.createElement('img');
      image.src = mention.previewUrl;
      image.alt = '';
      image.className = 'workbench-inline-mention__audio-avatar';
      image.addEventListener('error', () => image.replaceWith(createAudioFallbackElement()), { once: true });
      token.append(image);
    }
    else {
      token.append(createAudioFallbackElement());
    }
  }
  else if (mention.mode === 'reference_image' || mention.mode === 'reference_video') {
    if (mention.previewUrl) {
      if (mention.mode === 'reference_video') {
        const video = document.createElement('video');
        video.src = mention.previewUrl;
        video.muted = true;
        video.preload = 'metadata';
        token.append(video);
      }
      else {
        const image = document.createElement('img');
        image.src = mention.previewUrl;
        image.alt = '';
        token.append(image);
      }
    }
    else {
      const icon = document.createElement('span');
      icon.className = 'workbench-inline-mention__fallback';
      icon.textContent = '▧';
      token.append(icon);
    }
  }
  const name = document.createElement('span');
  name.className = 'workbench-inline-mention__name';
  name.textContent = `@${mention.name}`;
  name.title = `@${mention.name}`;
  token.append(name);
  return token;
}

function clearDurationIcons() {
  editor.value?.querySelectorAll<HTMLElement>('.workbench-inline-mention__duration-icon').forEach(host => render(null, host));
}

function createDurationElement(marker: string, seconds: number | null) {
  const label = seconds === null ? tr('请设置时长') : `${seconds}s`;
  const token = createMentionElement({ nodeKey: '', edgeKey: '', name: label, prompt: '', previewUrl: '',
    hasImage: false, mediaKind: 'text', mode: 'prompt_injection' }, marker);
  token.classList.replace('is-prompt_injection', 'is-duration');
  token.removeAttribute('data-edge-key');
  token.querySelector('.workbench-inline-mention__name')!.textContent = label;
  token.setAttribute('aria-label', seconds === null ? label : tr('视频时长 {p0} 秒', { p0: seconds }));
  token.title = token.getAttribute('aria-label')!;
  const icon = document.createElement('span');
  icon.className = 'workbench-inline-mention__duration-icon';
  icon.setAttribute('aria-hidden', 'true');
  render(h(Clock3, { size: 13 }), icon);
  token.prepend(icon);
  return token;
}

function appendSegmentWithMentions(target: HTMLElement, segment: string, pattern: RegExp | null) {
  if (!segment)
    return;
  const plainDuration = findPlainDirectorCutDuration(segment);
  let cursor = 0;
  if (pattern) {
    pattern.lastIndex = 0;
    for (const match of segment.matchAll(pattern)) {
      const index = match.index ?? 0;
      if (plainDuration && plainDuration.index >= cursor && plainDuration.index < index) {
        appendText(target, segment.slice(cursor, plainDuration.index));
        target.append(createDurationElement(plainDuration.raw, plainDuration.seconds));
        cursor = plainDuration.index + plainDuration.length;
      }
      if (index < cursor)
        continue;
      appendText(target, segment.slice(cursor, index));
      const duration = parseDurationMention(match[0]);
      const mention = props.mentions.find(item => item.syntax === match[0])
        || props.mentions.find(item => item.name === markerName(match[0]));
      if (duration) {
        target.append(createDurationElement(match[0], duration.seconds));
      }
      else if (mention) {
        target.append(createMentionElement(mention, match[0]));
      }
      else {
        appendText(target, match[0]);
      }
      cursor = index + match[0].length;
    }
  }
  if (plainDuration && plainDuration.index >= cursor) {
    appendText(target, segment.slice(cursor, plainDuration.index));
    target.append(createDurationElement(plainDuration.raw, plainDuration.seconds));
    cursor = plainDuration.index + plainDuration.length;
  }
  appendText(target, segment.slice(cursor));
}

function syncEditor() {
  const root = editor.value;
  if (!root || (document.activeElement === root && serializeEditor() === props.modelValue))
    return;
  const preservedSelection = pendingCaretOffset === null ? currentEditorSelection() : null;
  applyingDom = true;
  clearDurationIcons();
  root.replaceChildren();
  const pattern = mentionPattern();
  const lines = props.modelValue.split('\n');
  lines.forEach((line, lineIndex) => {
    if (lineIndex > 0)
      appendText(root, '\n');
    const dialogue = splitDirectorDialogueLine(line);
    if (dialogue) {
      appendSegmentWithMentions(root, dialogue.prefix, pattern);
      const pill = document.createElement('span');
      pill.className = 'workbench-inline-dialogue';
      pill.dataset.dialoguePill = 'true';
      appendText(pill, dialogue.speech);
      root.append(pill);
    }
    else {
      appendSegmentWithMentions(root, line, pattern);
    }
  });
  applyingDom = false;
  if (preservedSelection) {
    placeSelectionAtOffsets(
      Math.min(preservedSelection.anchorOffset, props.modelValue.length),
      Math.min(preservedSelection.focusOffset, props.modelValue.length),
    );
  }
}

function logicalOffsetAt(container: Node, offset: number) {
  const root = editor.value;
  if (!root || (container !== root && !root.contains(container)))
    return null;
  const range = document.createRange();
  range.selectNodeContents(root);
  try {
    range.setEnd(container, offset);
  }
  catch {
    return null;
  }
  return Array.from(range.cloneContents().childNodes).map(serializeNode).join('').length;
}

function currentEditorSelection(): EditorSelection | null {
  const root = editor.value;
  const selection = window.getSelection();
  if (!root || document.activeElement !== root || !selection?.rangeCount)
    return null;
  const current = selection.getRangeAt(0);
  if (!root.contains(current.commonAncestorContainer))
    return null;
  const anchorOffset = selection.anchorNode ? logicalOffsetAt(selection.anchorNode, selection.anchorOffset) : null;
  const focusOffset = selection.focusNode ? logicalOffsetAt(selection.focusNode, selection.focusOffset) : null;
  return anchorOffset === null || focusOffset === null ? null : { anchorOffset, focusOffset };
}

function currentCaretOffset() {
  const selection = window.getSelection();
  const current = currentEditorSelection();
  return selection?.isCollapsed && current ? current.anchorOffset : null;
}

function domPointAtOffset(offset: number): { container: Node; offset: number } | null {
  const root = editor.value;
  if (!root)
    return null;
  let remaining = Math.max(0, offset);

  function visit(container: Node): { container: Node; offset: number } | null {
    for (const [index, child] of Array.from(container.childNodes).entries()) {
      const length = serializeNode(child).length;
      if (child.nodeType === Node.TEXT_NODE && remaining <= length)
        return { container: child, offset: remaining };
      if (child instanceof HTMLElement && child.classList.contains('workbench-inline-mention') && remaining <= length)
        return { container, offset: index + 1 };
      if (remaining < length && child.childNodes.length) {
        const nested = visit(child);
        if (nested)
          return nested;
      }
      remaining -= length;
    }
    return null;
  }

  return visit(root) ?? { container: root, offset: root.childNodes.length };
}

function placeSelectionAtOffsets(anchorOffset: number, focusOffset: number) {
  const root = editor.value;
  if (!root)
    return;
  // Focusing a contenteditable can reset its selection to the beginning.
  // Focus first, then restore both ends so selected text survives an external
  // model refresh just like a collapsed caret does.
  root.focus();
  const selection = window.getSelection();
  const anchor = domPointAtOffset(anchorOffset);
  const focus = domPointAtOffset(focusOffset);
  if (!selection || !anchor || !focus)
    return;
  selection.removeAllRanges();
  selection.setBaseAndExtent(anchor.container, anchor.offset, focus.container, focus.offset);
}

function placeCaretAtOffset(offset: number) {
  placeSelectionAtOffsets(offset, offset);
}

function serializeNode(node: Node): string {
  if (node instanceof HTMLElement && node.classList.contains('workbench-inline-mention'))
    return node.dataset.marker ?? '';
  if (node.nodeType === Node.TEXT_NODE)
    return node.textContent ?? '';
  if (node instanceof HTMLBRElement)
    return '\n';
  const content = Array.from(node.childNodes).map(serializeNode).join('');
  return node instanceof HTMLDivElement && node !== editor.value ? `${content}\n` : content;
}

function serializeEditor() {
  return editor.value ? Array.from(editor.value.childNodes).map(serializeNode).join('').replace(/\n+$/, '') : '';
}

function textBeforeCaret() {
  const root = editor.value;
  const selection = window.getSelection();
  if (!root || !selection?.rangeCount)
    return serializeEditor();
  const current = selection.getRangeAt(0);
  if (!root.contains(current.startContainer))
    return serializeEditor();
  const range = document.createRange();
  range.selectNodeContents(root);
  range.setEnd(current.startContainer, current.startOffset);
  return Array.from(range.cloneContents().childNodes).map(serializeNode).join('');
}

function currentCaretRect() {
  const root = editor.value;
  const selection = window.getSelection();
  if (!root || !selection?.rangeCount || !selection.isCollapsed)
    return null;
  const current = selection.getRangeAt(0);
  if (!root.contains(current.startContainer))
    return null;
  const caret = current.cloneRange();
  caret.collapse(false);
  let rect = caret.getBoundingClientRect();
  if (rect.height || rect.width)
    return rect;
  if (caret.startContainer.nodeType === Node.TEXT_NODE && caret.startOffset > 0) {
    caret.setStart(caret.startContainer, caret.startOffset - 1);
    rect = caret.getBoundingClientRect();
    if (rect.height || rect.width) {
      return {
        top: rect.top,
        right: rect.right,
        bottom: rect.bottom,
        left: rect.right,
        width: 0,
        height: rect.height,
        x: rect.right,
        y: rect.top,
        toJSON: () => ({}),
      } as DOMRect;
    }
  }
  return null;
}

function updateMentionMenuPosition() {
  if (!menuOpen.value)
    return;
  const root = editor.value;
  const host = container.value;
  const caretRect = currentCaretRect();
  if (!root || !host || !caretRect)
    return;
  const hostRect = host.getBoundingClientRect();
  const scaleY = host.offsetHeight > 0 ? hostRect.height / host.offsetHeight : 1;
  const caretTop = (caretRect.top - hostRect.top) / scaleY;
  const caretBottom = (caretRect.bottom - hostRect.top) / scaleY;
  const useViewport = props.menuBoundary === 'viewport';
  const edgePadding = 8;
  const gap = 6;
  const headerAndBorder = 38;
  const maxOptionsHeight = useViewport ? 318 : 216;
  const upperBound = useViewport ? (edgePadding - hostRect.top) / scaleY : 0;
  const lowerBound = useViewport ? (window.innerHeight - edgePadding - hostRect.top) / scaleY : host.offsetHeight;
  const spaceAbove = Math.max(0, caretTop - gap - upperBound);
  const spaceBelow = Math.max(0, lowerBound - caretBottom - gap);
  const optionHeight = Math.min(filteredMaterials.value.length * 44 + 10, maxOptionsHeight);
  const menuHeight = headerAndBorder + (filteredMaterials.value.length ? optionHeight : 55);
  const openAbove = spaceBelow < menuHeight && spaceAbove > spaceBelow;
  const availableOptionsHeight = (openAbove ? spaceAbove : spaceBelow) - headerAndBorder;
  menuStyle.value = {
    top: openAbove ? 'auto' : `${Math.round(caretBottom + gap)}px`,
    bottom: openAbove ? `${Math.round(host.offsetHeight - caretTop + gap)}px` : 'auto',
    '--workbench-mention-options-height': `${Math.min(maxOptionsHeight, Math.max(44, availableOptionsHeight))}px`,
  };
}

function refreshTrigger() {
  const beforeCaret = textBeforeCaret();
  const match = /@([^@\s，。！？、,.;；:：]*)$/.exec(beforeCaret);
  trigger.value = match && match.index !== undefined
    ? { start: match.index, end: beforeCaret.length, query: match[1] ?? '' }
    : null;
  if (trigger.value)
    void nextTick(updateMentionMenuPosition);
}

function handleInput(event: InputEvent) {
  if (applyingDom)
    return;
  selectedMentionElement.value = null;
  emit('update:modelValue', serializeEditor());
  // An existing inline mention serializes to `@name` too. Only arm mention
  // search when the user actually inserts a new `@`; otherwise clicking or
  // editing next to an existing token would reopen the picker and cover the
  // editor. Once armed, subsequent input keeps the current query updated.
  if (trigger.value || event.data?.includes('@'))
    refreshTrigger();
  else
    trigger.value = null;
}

function insertPlainTextAtSelection(value: string) {
  const root = editor.value;
  if (!root)
    return;
  const text = value.replace(/\r\n?/g, '\n');
  const selection = window.getSelection();
  const current = selection?.rangeCount ? selection.getRangeAt(0) : null;
  const range = current && root.contains(current.commonAncestorContainer)
    ? current
    : document.createRange();
  if (!current || !root.contains(current.commonAncestorContainer)) {
    range.selectNodeContents(root);
    range.collapse(false);
  }
  range.deleteContents();
  const textNode = document.createTextNode(text);
  range.insertNode(textNode);
  range.setStartAfter(textNode);
  range.collapse(true);
  selection?.removeAllRanges();
  selection?.addRange(range);
  root.normalize();
}

function handlePaste(event: ClipboardEvent) {
  event.preventDefault();
  event.stopPropagation();
  const clipboard = event.clipboardData;
  let text = clipboard?.getData('text/plain') ?? '';
  if (!text && Array.from(clipboard?.types ?? []).includes('text/html')) {
    const fallback = document.createElement('div');
    fallback.innerHTML = clipboard?.getData('text/html') ?? '';
    text = fallback.textContent ?? '';
  }
  insertPlainTextAtSelection(text);
  selectedMentionElement.value = null;
  emit('update:modelValue', serializeEditor());
  refreshTrigger();
}

function recordMentionHistory(entry: MentionHistoryEntry) {
  if (entry.before === entry.after)
    return;
  mentionUndoStack.push(entry);
  if (mentionUndoStack.length > 100)
    mentionUndoStack.shift();
  mentionRedoStack.length = 0;
}

function applyMentionHistory(direction: 'undo' | 'redo') {
  const source = direction === 'undo' ? mentionUndoStack : mentionRedoStack;
  const target = direction === 'undo' ? mentionRedoStack : mentionUndoStack;
  const entry = source.at(-1);
  const current = serializeEditor();
  const expected = direction === 'undo' ? entry?.after : entry?.before;
  if (!entry || current !== expected)
    return false;
  source.pop();
  target.push(entry);
  selectedMentionElement.value = null;
  trigger.value = null;
  pendingCaretOffset = direction === 'undo' ? entry.undoCaretOffset : entry.redoCaretOffset;
  emit('update:modelValue', direction === 'undo' ? entry.before : entry.after);
  return true;
}

function mentionHistoryDirection(event: Pick<KeyboardEvent, 'key' | 'ctrlKey' | 'metaKey' | 'shiftKey' | 'altKey'>) {
  if ((!event.ctrlKey && !event.metaKey) || event.altKey)
    return null;
  const key = event.key.toLocaleLowerCase();
  if (key === 'z')
    return event.shiftKey ? 'redo' : 'undo';
  if (key === 'y' && !event.shiftKey)
    return 'redo';
  return null;
}

function handleBeforeInput(event: InputEvent) {
  const direction = event.inputType === 'historyUndo'
    ? 'undo'
    : event.inputType === 'historyRedo' ? 'redo' : null;
  if (direction && applyMentionHistory(direction)) {
    event.preventDefault();
    event.stopPropagation();
  }
}

function adjacentMention(direction: 'backward' | 'forward') {
  const root = editor.value;
  const selection = window.getSelection();
  if (!root || !selection?.rangeCount || !selection.isCollapsed)
    return null;
  const range = selection.getRangeAt(0);
  let candidate: Node | null = null;
  if (range.startContainer === root) {
    candidate = root.childNodes[range.startOffset + (direction === 'backward' ? -1 : 0)] ?? null;
  }
  else if (range.startContainer.nodeType === Node.TEXT_NODE) {
    const textNode = range.startContainer;
    const atBoundary = direction === 'backward' ? range.startOffset === 0 : range.startOffset === (textNode.textContent?.length ?? 0);
    if (atBoundary)
      candidate = direction === 'backward' ? textNode.previousSibling : textNode.nextSibling;
  }
  return candidate instanceof HTMLElement && candidate.classList.contains('workbench-inline-mention') ? candidate : null;
}

function removeMentionElement(element: HTMLElement | null) {
  if (!element)
    return false;
  const before = serializeEditor();
  const undoCaretOffset = currentCaretOffset() ?? before.length;
  const next = element.nextSibling;
  const previous = element.previousSibling;
  element.remove();
  if (next?.nodeType === Node.TEXT_NODE && next.textContent?.startsWith(' '))
    next.textContent = next.textContent.slice(1);
  else if (previous?.nodeType === Node.TEXT_NODE && previous.textContent?.endsWith(' '))
    previous.textContent = previous.textContent.slice(0, -1);
  const after = serializeEditor();
  recordMentionHistory({
    before,
    after,
    undoCaretOffset,
    redoCaretOffset: Math.min(undoCaretOffset, after.length),
  });
  selectedMentionElement.value = null;
  emit('update:modelValue', after);
  return true;
}

function handleKeydown(event: KeyboardEvent) {
  // Keep editor keystrokes inside the editor. In particular, Escape followed
  // by Delete must never fall through to Vue Flow's selected-node shortcuts.
  event.stopPropagation();
  const historyDirection = mentionHistoryDirection(event);
  if (historyDirection && applyMentionHistory(historyDirection)) {
    event.preventDefault();
    return;
  }
  if ((event.key === 'Backspace' || event.key === 'Delete') && removeMentionElement(
    selectedMentionElement.value ?? adjacentMention(event.key === 'Backspace' ? 'backward' : 'forward'),
  )) {
    event.preventDefault();
    return;
  }
  if (!menuOpen.value)
    return;
  if (event.key === 'Escape') {
    cancelMentionSearch(event);
    return;
  }
  if (!filteredMaterials.value.length)
    return;
  if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
    event.preventDefault();
    const offset = event.key === 'ArrowDown' ? 1 : -1;
    moveActiveOption(offset);
    return;
  }
  if (event.key === 'Enter' || event.key === 'Tab') {
    event.preventDefault();
    chooseMaterial(filteredMaterials.value[activeIndex.value]!);
  }
}

function handleCapturedKeydown(event: KeyboardEvent) {
  if ((event.key === 'Escape' || event.key === 'Esc') && durationEditorOpen.value) {
    event.preventDefault();
    closeDurationEditor();
    return;
  }
  if ((event.key === 'Escape' || event.key === 'Esc') && menuOpen.value && document.activeElement === editor.value)
    cancelMentionSearch(event);
}

function handleCapturedPointerdown(event: PointerEvent) {
  const target = event.target;
  if (durationEditorOpen.value && target instanceof Element && !target.closest('.workbench-duration-editor') && !target.closest('.workbench-inline-mention.is-duration'))
    closeDurationEditor();
  if (container.value?.contains(target as Node))
    lastExternalPointerDownAt = 0;
  else
    lastExternalPointerDownAt = Date.now();
}

function cancelMentionSearch(event: KeyboardEvent) {
  const triggerEnd = trigger.value?.end ?? currentCaretOffset() ?? 0;
  event.preventDefault();
  event.stopImmediatePropagation();
  trigger.value = null;
  placeCaretAtOffset(triggerEnd);
  // Re-apply once after Chrome finishes the key event. This protects against
  // native contenteditable Escape behavior without exposing it to the canvas.
  window.setTimeout(placeCaretAtOffset, 0, triggerEnd);
}

function moveActiveOption(offset: 1 | -1) {
  const length = filteredMaterials.value.length;
  const previous = activeIndex.value;
  const next = (previous + offset + length) % length;
  activeIndex.value = next;
  const wrappedToStart = offset === 1 && next < previous;
  const wrappedToEnd = offset === -1 && next > previous;
  void nextTick(() => scrollActiveOptionIntoView(wrappedToStart ? 'start' : wrappedToEnd ? 'end' : undefined));
}

function scrollActiveOptionIntoView(edge?: 'start' | 'end') {
  const container = optionList.value;
  const option = container?.children[activeIndex.value] as HTMLElement | undefined;
  if (!container || !option)
    return;
  if (edge === 'start') {
    container.scrollTop = 0;
    return;
  }
  if (edge === 'end') {
    container.scrollTop = Math.max(0, container.scrollHeight - container.clientHeight);
    return;
  }
  const top = option.offsetTop;
  const bottom = top + option.offsetHeight;
  if (top < container.scrollTop)
    container.scrollTop = top;
  else if (bottom > container.scrollTop + container.clientHeight)
    container.scrollTop = bottom - container.clientHeight;
}

function chooseMaterial(material: MaterialMentionOption) {
  if (material.disabledReason || !trigger.value)
    return;
  const currentPrompt = serializeEditor();
  const currentTrigger = trigger.value;
  const marker = material.syntax || `@{${material.name}}`;
  const nextPrompt = `${currentPrompt.slice(0, currentTrigger.start)}${marker} ${currentPrompt.slice(currentTrigger.end)}`;
  pendingCaretOffset = currentTrigger.start + marker.length + 1;
  recordMentionHistory({
    before: currentPrompt,
    after: nextPrompt,
    undoCaretOffset: currentTrigger.end,
    redoCaretOffset: pendingCaretOffset,
  });
  trigger.value = null;
  emit('add', material, nextPrompt);
}

function parseDurationMarkerSeconds(marker = '') {
  const mention = parseDurationMention(marker);
  if (mention?.seconds !== null && mention?.seconds !== undefined)
    return String(mention.seconds);
  const plain = /^(\d+(?:\.\d+)?)(?:s|秒)$/i.exec(marker.trim());
  return plain ? plain[1]! : '';
}

function openDurationEditor(anchor: HTMLElement) {
  durationAnchor.value = anchor;
  durationValue.value = parseDurationMarkerSeconds(anchor.dataset.marker);
  const rect = anchor.getBoundingClientRect();
  const width = Math.min(236, window.innerWidth - 24);
  const left = Math.max(12, Math.min(rect.left, window.innerWidth - width - 12));
  const desiredTop = rect.bottom + 8;
  durationPosition.value = {
    left,
    top: desiredTop + 160 > window.innerHeight ? Math.max(12, rect.top - 168) : desiredTop,
  };
  durationEditorOpen.value = true;
  trigger.value = null;
  void nextTick(() => durationInput.value?.focus());
}

function closeDurationEditor() {
  durationEditorOpen.value = false;
  durationAnchor.value = null;
}

function confirmDuration() {
  if (!durationIsValid.value || !durationAnchor.value)
    return;
  const anchor = durationAnchor.value;
  const normalized = durationNumber.value;
  const before = serializeEditor();
  const plainSeconds = /^\d+(?:\.\d+)?(?:s|秒)$/i.test((anchor.dataset.marker || '').trim());
  anchor.dataset.marker = plainSeconds ? `${normalized}s` : tr('@{镜头时长:{p0}s}', { p0: normalized });
  const label = anchor.querySelector('.workbench-inline-mention__name');
  if (label)
    label.textContent = `${normalized}s`;
  anchor.setAttribute('aria-label', tr('视频时长 {p0} 秒', { p0: normalized }));
  anchor.title = anchor.getAttribute('aria-label')!;
  const after = serializeEditor();
  if (after !== before) {
    recordMentionHistory({
      before,
      after,
      undoCaretOffset: before.length,
      redoCaretOffset: after.length,
    });
    emit('update:modelValue', after);
  }
  closeDurationEditor();
}

function handleEditorClick(event: MouseEvent) {
  const token = (event.target as HTMLElement).closest<HTMLElement>('.workbench-inline-mention');
  editor.value?.querySelectorAll('.workbench-inline-mention.is-selected').forEach(item => item.classList.remove('is-selected'));
  token?.classList.add('is-selected');
  selectedMentionElement.value = token ?? null;
  trigger.value = null;
  if (token?.classList.contains('is-duration'))
    openDurationEditor(token);
}

function closeAfterBlur() {
  const triggerEnd = trigger.value?.end ?? null;
  window.setTimeout(() => {
    focused.value = document.activeElement === editor.value;
    if (!focused.value) {
      const activeElement = document.activeElement;
      const escapedToPage = triggerEnd !== null
        && Date.now() - lastExternalPointerDownAt > 250
        && (activeElement === document.body || activeElement === document.documentElement);
      trigger.value = null;
      selectedMentionElement.value = null;
      if (escapedToPage)
        placeCaretAtOffset(triggerEnd);
    }
  }, 0);
}
function insertMaterial(material: MaterialMentionOption) {
  const offset = currentCaretOffset() ?? serializeEditor().length;
  editor.value?.focus();
  trigger.value = { start: offset, end: offset, query: '' };
  chooseMaterial(material);
}

defineExpose({ focus: () => editor.value?.focus(), insertMaterial });
</script>

<template>
  <div ref="container" class="workbench-mention-editor nodrag nowheel" :class="{ 'is-focused': focused }" @pointerdown.stop @wheel.stop>
    <div
      ref="editor"
      class="workbench-mention-editor__input workbench-shot-prompt workbench-scroll-region"
      role="textbox"
      contenteditable="true"
      :aria-label="label"
      :data-placeholder="placeholder"
      aria-multiline="true"
      aria-autocomplete="list"
      :aria-expanded="menuOpen"
      :aria-controls="menuOpen ? listboxId : undefined"
      :aria-activedescendant="activeOptionId"
      @focus="focused = true"
      @blur="closeAfterBlur"
      @beforeinput="handleBeforeInput"
      @input="handleInput"
      @paste="handlePaste"
      @click="handleEditorClick"
      @keydown="handleKeydown"
      @scroll="updateMentionMenuPosition"
    />
    <span v-if="showHint !== false" class="workbench-mention-editor__hint">{{ hint || tr('输入 @ 引用图片、视频、音频或文字素材') }}</span>

    <div v-if="menuOpen" :id="listboxId" class="workbench-mention-menu" :style="menuStyle" role="listbox" :aria-label="tr('{p0}素材选择', { p0: label })">
      <div class="workbench-mention-menu__header">
        <Search :size="14" aria-hidden="true" />
        <span>{{ trigger?.query ? tr('搜索“{p0}”', { p0: trigger.query }) : tr('选择素材') }}</span>
        <small v-if="showReferenceCounts !== false"> {{ tr('图片') }} {{ mentions.filter(item => item.mode === 'reference_image').length }}/{{ imageLimit ?? 9 }}
          <template v-if="(videoLimit ?? 3) > 0"> {{ tr('· 视频') }} {{ mentions.filter(item => item.mode === 'reference_video').length }}/{{ videoLimit ?? 3 }}</template>
          <template v-if="(audioLimit ?? 0) > 0"> {{ tr('· 音频') }} {{ mentions.filter(item => item.mode === 'reference_audio').length }}/{{ audioLimit ?? 3 }}</template>
        </small>
      </div>
      <div v-if="filteredMaterials.length" ref="optionList" class="workbench-mention-menu__options workbench-scroll-region">
        <button
          v-for="(material, index) in filteredMaterials"
          :id="`${listboxId}-option-${index}`"
          :key="material.mentionKey || material.nodeKey"
          type="button"
          role="option"
          :aria-selected="activeIndex === index"
          :aria-disabled="Boolean(material.disabledReason)"
          :disabled="Boolean(material.disabledReason)"
          :class="{ 'is-active': activeIndex === index }"
          @pointermove="activeIndex = index"
          @mousedown.prevent="chooseMaterial(material)"
        >
          <video v-if="material.mediaKind === 'video' && material.previewUrl" :src="material.previewUrl" muted preload="metadata" aria-hidden="true" />
          <img
            v-else-if="material.previewUrl && !failedPreviewUrls.has(material.previewUrl)"
            :src="material.previewUrl"
            alt=""
            :class="{ 'is-audio-avatar': material.mediaKind === 'audio' }"
            @error="markPreviewFailed(material.previewUrl)"
          >
          <span v-else class="workbench-mention-menu__type" :class="{ 'is-audio': material.mediaKind === 'audio' }" aria-hidden="true">
            <Film v-if="material.mediaKind === 'video'" :size="16" />
            <AudioLines v-else-if="material.mediaKind === 'audio'" :size="16" />
            <ImageIcon v-else-if="material.hasImage" :size="16" />
            <FileText v-else :size="16" />
          </span>
          <span class="workbench-mention-menu__copy">
            <strong>{{ material.name }}</strong>
            <small>{{ material.disabledReason || (material.mediaKind === 'video' ? tr('视频素材 · 默认作为参考视频') : material.mediaKind === 'audio' ? tr('音频素材 · 默认作为参考音频') : material.hasImage ? tr('图片素材 · 默认作为参考图') : tr('文字素材 · 注入提示词')) }}</small>
          </span>
          <Film v-if="material.mediaKind === 'video'" :size="15" aria-hidden="true" />
          <AudioLines v-else-if="material.mediaKind === 'audio'" :size="15" aria-hidden="true" />
          <ImageIcon v-else-if="material.hasImage" :size="15" aria-hidden="true" />
        </button>
      </div>
      <p v-else> {{ tr('没有可引用的素材') }} </p>
    </div>

    <Teleport to="body">
      <form
        v-if="durationEditorOpen"
        class="workbench-duration-editor"
        :style="durationStyle"
        @submit.prevent="confirmDuration"
        @pointerdown.stop
      >
        <strong>{{ tr('更改时间') }}</strong>
        <label>
          <input
            ref="durationInput"
            v-model="durationValue"
            type="number"
            min="0.5"
            max="30"
            step="any"
            inputmode="decimal"
            :placeholder="tr('时长（秒）')"
            :aria-label="tr('时长（秒）')"
          >
          <span>s</span>
        </label>
        <div class="workbench-duration-editor__actions">
          <button type="button" class="workbench-duration-editor__btn" @click="closeDurationEditor">{{ tr('取消') }}</button>
          <button type="submit" class="workbench-duration-editor__btn is-primary" :disabled="!durationIsValid">{{ tr('确认') }}</button>
        </div>
      </form>
    </Teleport>
  </div>
</template>

<style scoped>
.workbench-duration-editor { position: fixed; z-index: 1650; display: grid; width: min(236px, calc(100vw - 24px)); gap: 10px; padding: 13px; border: 1px solid var(--vf-border-subtle, var(--app-border, #e3e5ec)); border-radius: 13px; color: var(--vf-text-primary, var(--app-text, #303442)); background: var(--vf-bg-elevated, var(--app-surface-raised, #fff)); box-shadow: 0 14px 34px rgb(15 23 42 / 18%); }
.workbench-duration-editor > strong { font-size: 12px; font-weight: 650; }
.workbench-duration-editor > label { display: grid; grid-template-columns: minmax(0, 1fr) auto; align-items: center; gap: 8px; }
.workbench-duration-editor input { width: 100%; min-width: 0; height: 34px; padding: 0 10px; border: 1px solid var(--vf-border-subtle, var(--app-border, #e3e5ec)); border-radius: 8px; outline: 0; color: inherit; background: var(--vf-bg-muted, var(--app-surface, #f8f9fc)); font: inherit; font-size: 12px; }
.workbench-duration-editor input:focus { border-color: var(--vf-accent, var(--app-accent, #5b5cf6)); box-shadow: 0 0 0 2px color-mix(in srgb, var(--vf-accent, var(--app-accent, #5b5cf6)) 16%, transparent); }
.workbench-duration-editor > label > span { color: var(--vf-text-secondary, var(--app-text-secondary, #656b7b)); font-size: 11px; font-weight: 650; }
.workbench-duration-editor__actions { display: flex; justify-content: flex-end; gap: 8px; }
.workbench-duration-editor__btn { height: 28px; padding: 0 11px; border: 1px solid var(--vf-border-subtle, var(--app-border, #e3e5ec)); border-radius: 7px; color: var(--vf-text-secondary, var(--app-text-secondary, #656b7b)); background: var(--vf-bg-muted, var(--app-surface-muted, #f2f3f7)); font: inherit; font-size: 11px; font-weight: 600; cursor: pointer; }
.workbench-duration-editor__btn:hover:not(:disabled) { color: var(--vf-text-primary, var(--app-text, #303442)); border-color: var(--vf-border-strong, var(--app-border-strong, #d3d6e0)); }
.workbench-duration-editor__btn.is-primary { border-color: var(--vf-accent, var(--app-accent, #5b5cf6)); color: #fff; background: var(--vf-accent, var(--app-accent, #5b5cf6)); }
.workbench-duration-editor__btn:disabled { opacity: .5; cursor: not-allowed; }
.workbench-duration-editor__btn:focus-visible { outline: 2px solid var(--vf-accent, var(--app-accent, #5b5cf6)); outline-offset: 1px; }
</style>
