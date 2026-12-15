<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted } from 'vue'
import { Film, Music2, Type, Sticker, X, RotateCcw, Bold, Underline, Italic, AlignLeft, AlignCenter, AlignRight, Ban } from 'lucide-vue-next'
import AppSelect from '@/components/AppSelect.vue'
import AppSwitch from '@/components/AppSwitch.vue'
import { tr } from '@/i18n'
import { scaleSticker } from './stickerTransform'
import { presetPatch, presetSelected, presetSwatchFilter, presetSwatchStyle } from './subtitleStyle'
import { dbVolume, volumeDb, kindLabel, videoSourceEnd } from './model'
import type { EditClip, EditorMedia, ClipPatch, SubtitlePreset } from './types'
const props = defineProps<{ clip: EditClip | null; media?: EditorMedia; readOnly: boolean; open: boolean; browsing?: EditorMedia | null; selectionCount?: number; subtitleFonts?: Array<{value: string; label: string}>; subtitleStyles?: SubtitlePreset[] }>()
const emit = defineEmits<{ change: [patch: ClipPatch]; trim: [trimIn: number, trimOut: number, speed: number]; close: []; editStart: []; editEnd: [] }>()
let controlling = false
function beginControl(event: Event) {
  if (!(event.target instanceof HTMLInputElement || event.target instanceof HTMLTextAreaElement) || props.readOnly) return
  if (!controlling) { controlling = true; emit('editStart') }
}
function endControl() { if (controlling) { controlling = false; emit('editEnd') } }
function changedControl() { void nextTick(endControl) }
function keyEnded(event: KeyboardEvent) { if (event.target instanceof HTMLInputElement && event.target.type === 'range') endControl() }
onMounted(() => { window.addEventListener('pointerup', endControl); window.addEventListener('pointercancel', endControl) })
onBeforeUnmount(() => { endControl(); window.removeEventListener('pointerup', endControl); window.removeEventListener('pointercancel', endControl) })
const fontOptions = computed(() => props.subtitleFonts?.map(font => ({ ...font, label: tr(font.label) })) || [{value:'sans',label:tr('系统中文黑体')}])
const sourceDuration = computed(() => props.media?.duration || 0)
function number(event: Event) { return Number((event.target as HTMLInputElement).value) }
function speed(value: number) {
  const clip = props.clip
  if (!clip || clip.type !== 'video' || !Number.isFinite(value)) return
  const rate = Math.max(.1, Math.min(20, Math.round(value * 100) / 100))
  if (rate !== clip.speed || (props.selectionCount || 0)>1) emit('trim', clip.trim_in, videoSourceEnd(clip), rate)
}
function gain(value: number) {
  if (Number.isFinite(value)) emit('change', { volume: dbVolume(Math.max(-20, Math.min(20, value))) })
}
</script>
<template>
  <aside class="editor-inspector" :class="{ 'is-open': open }" :aria-label="tr('选中项属性')" @pointerdown.capture="beginControl" @input.capture="beginControl" @focusin.capture="beginControl" @focusout.capture="endControl" @change.capture="changedControl" @keydown.capture="beginControl" @keyup.capture="keyEnded">
    <header class="editor-panel-heading"><h2>{{ (selectionCount || 0) > 1 ? tr('批量属性') : clip ? tr('{p0}属性', { p0: kindLabel(clip.type) }) : tr('片段属性') }}</h2><button class="editor-icon-btn editor-mobile-only" :aria-label="tr('关闭属性')" @click="emit('close')"><X :size="16" /></button></header>
    <template v-if="clip">
      <div class="editor-inspector-item"><component :is="{ video: Film, audio: Music2, subtitle: Type, sticker: Sticker }[clip.type]" :size="19" /><div><strong :title="clip.type === 'subtitle' ? clip.text : clip.name">{{ clip.type === 'subtitle' ? tr('字幕片段') : clip.name }}</strong><small v-if="(selectionCount || 0)>1">{{ tr('已选 {p0} 个', {p0:selectionCount}) }}</small><small v-else-if="clip.type!=='subtitle'">{{ clip.duration.toFixed(2) }}s</small></div></div>
      <div class="editor-inspector-scroll"><p v-if="(selectionCount || 0)>1" class="editor-panel-note">{{ tr('以首个片段为初始值，仅同步修改的兼容属性。') }}</p>
        <section v-if="clip.type!=='subtitle'&&clip.type!=='sticker'" class="editor-property"><h3>{{ tr('素材信息') }}</h3><dl class="editor-media-info"><dt>{{ tr('时长') }}</dt><dd>{{ (sourceDuration || clip.duration).toFixed(2) }}s</dd><template v-if="media?.width && media?.height"><dt>{{ tr('分辨率') }}</dt><dd>{{ media.width }} × {{ media.height }}</dd></template><template v-if="media?.fps"><dt>{{ tr('帧率') }}</dt><dd>{{ media.fps }} fps</dd></template></dl></section>
        <fieldset :disabled="readOnly">
          <section v-if="clip.type === 'video'" class="editor-property"><h3>{{ tr('变速') }}</h3><div class="editor-control-group"><label class="editor-value-label" for="editor-speed">{{ tr('倍数') }}</label><div class="editor-value-control"><input id="editor-speed" :aria-label="tr('倍数')" type="range" min=".1" max="20" step=".01" :value="clip.speed" @input="speed(number($event))" /><div class="editor-number-unit"><input :aria-label="tr('倍速数值')" type="number" min=".1" max="20" step=".01" :value="clip.speed" @change="speed(number($event))" /><span>×</span></div></div></div><p v-if="clip.speed>16" class="editor-panel-note">{{ tr('超过 16× 使用静音抽帧预览，导出保留设定倍速与音频。') }}</p></section>
          <section v-if="clip.type === 'video' || clip.type === 'audio'" class="editor-property"><h3>{{ tr('声音') }}<small v-if="clip.volume===0" class="editor-muted-gain"> −∞ dB</small></h3><div class="editor-control-group"><label class="editor-value-label" for="editor-gain">{{ clip.type === 'audio' ? tr('BGM 音量') : tr('原视频声音') }}</label><div class="editor-value-control"><input id="editor-gain" :aria-label="tr('音量')" type="range" min="-20" max="20" step=".1" :value="volumeDb(clip.volume)" @input="gain(number($event))" /><div class="editor-number-unit"><input :aria-label="tr('音量数值')" type="number" min="-20" max="20" step=".1" :value="volumeDb(clip.volume)" @change="gain(number($event))" /><span>dB</span></div></div></div></section>
          <section v-if="clip.type === 'video'" class="editor-property"><h3>{{ tr('画面') }}</h3><label class="editor-slider"><span>{{ tr('缩放') }}</span><output>{{ Math.round(clip.scale * 100) }}%</output><input type="range" min=".1" max="4" step=".01" :value="clip.scale" @input="emit('change', { scale: number($event) })" /></label><div class="editor-control-group"><label class="editor-value-label" for="editor-rotation">{{ tr('旋转') }}</label><div class="editor-value-control"><input id="editor-rotation" :aria-label="tr('旋转')" type="range" min="-180" max="180" step=".01" :value="clip.rotation || 0" @input="emit('change', { rotation: number($event) })" /><div class="editor-number-unit"><input :aria-label="tr('旋转角度')" type="number" min="-180" max="180" step=".01" :value="clip.rotation || 0" @change="emit('change', { rotation: number($event) })" /><span>°</span></div></div></div><button class="editor-link" @click="emit('change', { scale: 1, fit: 'contain', rotation: 0 })"><RotateCcw :size="13" />{{ tr('重置画面') }}</button></section>
          <section v-if="clip.type === 'audio'" class="editor-property"><h3>{{ tr('淡入淡出') }}</h3><div class="editor-field-pair"><label>{{ tr('淡入（秒）') }}<input type="number" min="0" step=".1" :max="clip.duration" :value="clip.fade_in" @input="emit('change', { fade_in: number($event) })" /></label><label>{{ tr('淡出（秒）') }}<input type="number" min="0" step=".1" :max="clip.duration" :value="clip.fade_out" @input="emit('change', { fade_out: number($event) })" /></label></div><div class="editor-check"><AppSwitch size="sm" :model-value="Boolean(clip.loop)" :disabled="readOnly" :label="tr('循环到片段结束')" @update:model-value="emit('change', { loop: $event })" /></div></section>
          <template v-if="clip.type === 'subtitle'">
            <section class="editor-property editor-subtitle-content"><h3>{{ tr('文字内容') }}</h3><textarea :aria-label="tr('字幕内容')" rows="3" maxlength="2000" :value="clip.text" @input="emit('change', { text: ($event.target as HTMLTextAreaElement).value })"></textarea><p v-if="(selectionCount || 0)>1" class="editor-panel-note">{{ tr('修改内容会替换所有选中字幕的文字。') }}</p></section>
            <section class="editor-property"><h3>{{ tr('样式') }}</h3>
              <div class="editor-control-group editor-font-control"><span class="editor-value-label">{{ tr('字体') }}</span><AppSelect :model-value="clip.font" :options="fontOptions" :ariaLabel="tr('字体')" density="compact" :disabled="readOnly" @update:model-value="font => emit('change',{font})" /></div>
              <div class="editor-control-group"><label class="editor-value-label" for="editor-font-size">{{ tr('字号') }}</label>
              <div class="editor-value-control"><input id="editor-font-size" :aria-label="tr('字号')" type="range" min="12" max="160" step="1" :value="clip.font_size" @input="emit('change',{font_size:number($event)})"/><input :aria-label="tr('字号数值')" type="number" min="12" max="160" :value="clip.font_size" @change="emit('change',{font_size:number($event)})"/></div></div>
              <div class="editor-text-format" role="group" :aria-label="tr('文字样式')">
                <button type="button" class="editor-format-button" :aria-label="tr('加粗')" :aria-pressed="!!clip.bold" @click="emit('change',{bold:!clip.bold})"><Bold :size="17"/></button>
                <button type="button" class="editor-format-button" :aria-label="tr('下划线')" :aria-pressed="!!clip.underline" @click="emit('change',{underline:!clip.underline})"><Underline :size="17"/></button>
                <button type="button" class="editor-format-button" :aria-label="tr('斜体')" :aria-pressed="!!clip.italic" @click="emit('change',{italic:!clip.italic})"><Italic :size="17"/></button>
                <label class="editor-subtitle-color">{{ tr('颜色') }}<input type="color" :aria-label="tr('字幕颜色')" :value="clip.color" @input="emit('change',{color:($event.target as HTMLInputElement).value})"/></label>
                <label class="editor-subtitle-color">{{ tr('描边') }}<input type="color" :aria-label="tr('描边颜色')" :value="clip.stroke_color ?? '#000000'" @input="emit('change',{stroke_color:($event.target as HTMLInputElement).value,...((clip.stroke_width ?? 2) === 0 ? { stroke_width: 6 } : {}),...(clip.background_color ? { background_color: null } : {})})"/></label>
              </div>
              <label v-if="!clip.background_color" class="editor-slider"><span>{{ tr('描边粗细') }}</span><output>{{ clip.stroke_width ?? 2 }}</output><input :aria-label="tr('描边粗细')" type="range" min="0" max="10" step="0.5" :value="clip.stroke_width ?? 2" @input="emit('change',{stroke_width:number($event)})"/></label>
              <div class="editor-field-pair"><label>{{ tr('字间距') }}<input type="number" min="-5" max="50" step="1" :value="clip.letter_spacing??0" @change="emit('change',{letter_spacing:number($event)})"/></label><label>{{ tr('行间距') }}<input type="number" min="0" max="100" step="1" :value="clip.line_spacing??0" @change="emit('change',{line_spacing:number($event)})"/></label></div>
              <div class="editor-text-alignment" role="group" :aria-label="tr('对齐方式')"><span>{{ tr('对齐方式') }}</span><button v-for="item in ([{value:'left',label:tr('左对齐'),icon:AlignLeft},{value:'center',label:tr('居中对齐'),icon:AlignCenter},{value:'right',label:tr('右对齐'),icon:AlignRight}] as const)" :key="item.value" type="button" class="editor-format-button" :aria-label="item.label" :aria-pressed="(clip.align??'center')===item.value" @click="emit('change',{align:item.value})"><component :is="item.icon" :size="17"/></button></div>
            </section>
            <section class="editor-property"><h3>{{ tr('预设样式') }}</h3><div class="editor-subtitle-presets" role="group" :aria-label="tr('预设样式')"><button v-for="preset in subtitleStyles" :key="preset.id" type="button" class="editor-subtitle-preset" :class="{ 'is-box-preset': !!preset.background_color }" :aria-label="tr(preset.name)" :title="tr(preset.name)" :aria-pressed="presetSelected(clip,preset)" @click="emit('change',presetPatch(preset))"><Ban v-if="preset.id==='none'" :size="22"/><span v-else-if="preset.background_color" aria-hidden="true" :style="presetSwatchStyle(preset)">T</span><svg v-else class="editor-subtitle-preset__svg" viewBox="0 0 32 32" overflow="visible" aria-hidden="true"><text x="16" y="16.5" text-anchor="middle" dominant-baseline="central" :fill="preset.color" :stroke="preset.stroke_width ? preset.stroke_color : 'none'" :stroke-width="preset.stroke_width ? Math.max(3.2, preset.stroke_width * 0.9) : 0" stroke-linejoin="round" stroke-linecap="round" paint-order="stroke fill" :style="{ paintOrder: 'stroke fill', filter: presetSwatchFilter(preset) }">T</text></svg></button></div><p v-if="!subtitleStyles?.length" role="status" class="editor-panel-note">{{ tr('预设样式暂不可用，请重新加载') }}</p></section>
            <section class="editor-property"><label class="editor-slider"><span>{{ tr('透明度') }}</span><output>{{ Math.round((clip.opacity??1)*100) }}%</output><input :aria-label="tr('字幕透明度')" type="range" min="0" max="1" step=".01" :value="clip.opacity??1" @input="emit('change',{opacity:number($event)})"/></label></section>
          </template>
          <section v-if="clip.type === 'sticker'" class="editor-property"><h3>{{ tr('画面') }}</h3><label class="editor-slider"><span>{{ tr('缩放') }}</span><output>{{ Math.round(clip.scale * 100) }}%</output><input :aria-label="tr('贴纸缩放')" type="range" min=".1" max="4" step=".01" :value="clip.scale" @input="emit('change', scaleSticker(clip,number($event)))" /></label><div class="editor-check"><AppSwitch size="sm" :aria-label="tr('等比缩放')" :model-value="clip.lock_aspect!==false" :disabled="readOnly" :label="tr('等比缩放')" @update:model-value="emit('change',{lock_aspect:$event,scale_y:clip.scale_y??clip.scale})" /></div><label class="editor-slider"><span>{{ tr('透明度') }}</span><output>{{ Math.round(clip.opacity * 100) }}%</output><input :aria-label="tr('贴纸透明度')" type="range" min="0" max="1" step=".01" :value="clip.opacity" @input="emit('change', { opacity: number($event) })" /></label><button class="editor-link" @click="emit('change',{x:50,y:50,scale:1,scale_y:null,lock_aspect:true,rotation:0,opacity:1})"><RotateCcw :size="13"/>{{ tr('重置贴纸') }}</button></section>
        </fieldset>
      </div>
    </template><div v-else class="editor-empty"><Film :size="28" /><span>{{ browsing?.name || tr('选择时间线中的片段以编辑属性') }}</span><span v-if="browsing">{{ tr('浏览素材不会修改时间线，请点击加号添加') }}</span></div>
  </aside>
</template>
