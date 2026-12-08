<script setup lang="ts">
import { computed, nextTick, ref } from 'vue'
import { tr } from '@/i18n'
import { notice } from '@/shared/notice'
import { useCreationAgentWorkspace } from '@/features/creation-agent/workspace'
import SaveVideoToLibrary from '@/features/resource-library/SaveVideoToLibrary.vue'
import type { ResourceImport } from '@/features/resource-library/types'
import type { Scene, Video } from '@/types'
import { activeVideoForScene } from '../graph/videoVersions'
import { WORKBENCH_NODE_MARKER_COLORS } from '../graph/nodeAppearance'
import { nodeCapabilities } from '../config/nodeCapabilities'
import { useWorkbenchStore } from '../store/workbenchStore'
import type { WorkbenchEdge } from '../types/workbenchTypes'

const props = defineProps<{ edges: WorkbenchEdge[]; assistant: boolean }>()
const emit = defineEmits<{ locate: [key: string] }>()
const store = useWorkbenchStore()
const menu = ref<HTMLElement>()
const key = ref('')
const section = ref<'' | 'inputs' | 'outputs' | 'colors'>('')
const node = computed(() => store.nodeByKey(key.value))
const capabilities = computed(() => nodeCapabilities(node.value?.kind))
const inputs = computed(() => [...new Set(props.edges.filter(e => e.target === key.value).map(e => e.source))])
const outputs = computed(() => [...new Set(props.edges.filter(e => e.source === key.value).map(e => e.target))])
const source = computed<ResourceImport | undefined>(() => {
  const n = node.value
  if (!n) return
  if (n.kind === 'video_media' && n.data.upload_source_id)
    return { source: 'upload', source_id: Number(n.data.upload_source_id), name: n.title }
  const video = n.kind === 'shot' ? activeVideoForScene(n.data.scene as Scene, store.videos[n.id] || []) : n.data.video as Video | undefined
  if (video?.url) return { source: 'video', source_id: video.id, name: n.title }
})

async function open(event: MouseEvent, id: string) {
  key.value = id
  section.value = ''
  store.selectNode(id)
  await nextTick()
  const el = menu.value
  if (!el) return
  el.showPopover()
  el.style.left = Math.max(4, Math.min(event.clientX, window.innerWidth - el.offsetWidth - 4)) + 'px'
  el.style.top = Math.max(4, Math.min(event.clientY, window.innerHeight - el.offsetHeight - 4)) + 'px'
  el.querySelector<HTMLButtonElement>('button:not(:disabled)')?.focus({ preventScroll: true })
}
defineExpose({ open })
function close() { menu.value?.hidePopover() }
async function action(which: 'copy' | 'duplicate' | 'delete' | 'chat') {
  const n = node.value
  if (!n) return
  close()
  store.selectNode(n.key)
  try {
    if (which === 'delete') { await store.deleteSelection(); return }
    if (which === 'chat') {
      useCreationAgentWorkspace().editTargets(store.novelId, store.chapterId, [{ target: { kind: 'scene', id: n.id }, label: n.title }])
      return
    }
    store.copySelection()
    if (which === 'duplicate') await store.paste()
    else notice.success(tr('已复制节点'))
  } catch (error) { notice.error((error as Error).message) }
}
function mark(color: string) { store.setNodeColors([key.value], color); close() }
function locate(id: string) { close(); emit('locate', id) }
</script>

<template>
  <div ref="menu" popover="auto" class="video-node-menu" role="group" :aria-label="tr('视频节点操作')" @keydown.stop @contextmenu.prevent>
    <template v-if="!section">
      <strong>{{ node?.title }}</strong>
      <button :disabled="!capabilities.copyable" @click="action('copy')">{{ tr('复制节点') }}</button>
      <button :disabled="!capabilities.copyable" @click="action('duplicate')">{{ tr('创建副本') }}</button>
      <button @click="section = 'colors'">{{ tr('颜色标签') }} ›</button>
      <button @click="section = 'inputs'">{{ tr('本节点引用了谁') }} ({{ inputs.length }}) ›</button>
      <button @click="section = 'outputs'">{{ tr('谁引用了本节点') }} ({{ outputs.length }}) ›</button>
      <SaveVideoToLibrary v-if="source" :source="source" @opened="close" />
      <button v-if="assistant && node?.kind === 'shot'" @click="action('chat')">{{ tr('添加到对话') }}</button>
      <button v-if="capabilities.deletable" @click="action('delete')">{{ tr('删除节点') }}</button>
    </template>
    <template v-else>
      <button @click="section = ''">‹ {{ tr('返回') }}</button>
      <div v-if="section === 'colors'" class="video-node-swatches">
        <button v-for="color in WORKBENCH_NODE_MARKER_COLORS" :key="color" :style="{backgroundColor: color}" :aria-label="color" @click="mark(color)" />
        <button @click="mark('')">{{ tr('清除') }}</button>
      </div>
      <template v-else>
        <button v-for="id in section === 'inputs' ? inputs : outputs" :key="id" @click="locate(id)">{{ store.nodeByKey(id)?.title || id }}</button>
        <span v-if="!(section === 'inputs' ? inputs : outputs).length">{{ tr('暂无关联节点') }}</span>
      </template>
    </template>
  </div>
</template>
<style scoped>
.video-node-menu { position:fixed; inset:auto; margin:0; width:min(220px,95vw); max-height:min(46vh,360px); overflow:auto; padding:6px; border:1px solid var(--app-border); border-radius:12px; color:var(--app-text); background:var(--app-surface); box-shadow:var(--app-shadow); }
.video-node-menu :is(button,strong,span) { display:block; width:100%; padding:7px 10px; text-align:start; }
.video-node-menu button { border:0; border-radius:6px; background:transparent; color:inherit; cursor:pointer; }
.video-node-menu button:is(:hover,:focus-visible) { background:var(--app-accent-soft); }
.video-node-menu button:disabled { opacity:.45; }
.video-node-swatches { display:grid; grid-template-columns:repeat(3,1fr); gap:5px; padding:5px; }
.video-node-swatches button { min-height:25px; }
</style>
