<script setup lang="ts">
import { tr } from '@/i18n'
import ImageLightbox from '@/components/ImageLightbox.vue'
import VideoPreviewDialog from '@/components/VideoPreviewDialog.vue'

import type { MaterialMention } from './materialMentionTypes';
import { Play, X } from 'lucide-vue-next';
import { computed, onBeforeUnmount, ref } from 'vue';

const props = defineProps<{
  mentions: MaterialMention[];
}>();
const emit = defineEmits<{
  focus: [nodeKey: string];
  remove: [edgeKey: string];
}>();

const hoveredKey = ref('');
const lightboxMention = ref<MaterialMention | null>(null);
const videoPreviewMention = ref<MaterialMention | null>(null);
let previewTimer: ReturnType<typeof setTimeout> | null = null;

const mediaItems = computed(() => props.mentions.filter(mention => (
  (mention.mode === 'reference_image' || mention.mode === 'reference_video') && Boolean(mention.previewUrl)
)));
const imageItems = computed(() => mediaItems.value.filter(mention => mention.mode === 'reference_image'));
const videoItems = computed(() => mediaItems.value.filter(mention => mention.mode === 'reference_video'));
const hasVideoOnly = computed(() => imageItems.value.length === 0 && videoItems.value.length > 0);
const hoveredReference = computed(() => mediaItems.value.find(mention => mention.edgeKey === hoveredKey.value));
const lightboxImages = computed(() => imageItems.value.map(mention => ({
  src: mention.previewUrl,
  alt: assetNickname(mention),
})));

function imageNumber(mention: MaterialMention) {
  return imageItems.value.findIndex(item => item.edgeKey === mention.edgeKey) + 1;
}

function videoNumber(mention: MaterialMention) {
  return videoItems.value.findIndex(item => item.edgeKey === mention.edgeKey) + 1;
}

function removeReference(mention: MaterialMention) {
  const connectionKey = mention.connectionKey;
  if (connectionKey)
    emit('remove', connectionKey);
}

function assetNickname(mention: MaterialMention) {
  return mention.sourceName?.trim() || mention.name;
}

function clearPendingPreview() {
  if (!previewTimer)
    return;
  clearTimeout(previewTimer);
  previewTimer = null;
}

function openPreview(mention: MaterialMention) {
  clearPendingPreview();
  if (mention.mode === 'reference_video') {
    lightboxMention.value = null;
    videoPreviewMention.value = mention;
    return;
  }
  videoPreviewMention.value = null;
  lightboxMention.value = mention;
}

function schedulePreview(mention: MaterialMention) {
  clearPendingPreview();
  previewTimer = setTimeout(() => {
    previewTimer = null;
    openPreview(mention);
  }, 180);
}

function focusMention(mention: MaterialMention) {
  clearPendingPreview();
  lightboxMention.value = null;
  videoPreviewMention.value = null;
  emit('focus', mention.nodeKey);
}

function thumbnailLabel(mention: MaterialMention) {
  if (mention.mode === 'reference_video')
    return tr('参考视频 {p0}：{p1}，点击播放，双击聚焦来源节点', { p0: videoNumber(mention), p1: mention.name });
  return tr('参考图片 {p0}：{p1}，双击聚焦来源节点', { p0: imageNumber(mention), p1: mention.name });
}

onBeforeUnmount(clearPendingPreview);
</script>

<template>
  <div
    v-if="mediaItems.length"
    class="workbench-prompt-reference-strip"
    @mouseleave="hoveredKey = ''"
  >
    <div class="workbench-prompt-references-viewport nowheel" role="region" :aria-label="hasVideoOnly ? tr('Prompt 参考视频') : tr('Prompt 参考图片')">
      <ol class="workbench-prompt-references">
        <li
          v-for="mention in mediaItems"
          :key="mention.edgeKey"
          class="workbench-prompt-reference"
          @mouseenter="hoveredKey = mention.edgeKey"
          @focusin="hoveredKey = mention.edgeKey"
          @focusout="hoveredKey = ''"
        >
          <button
            type="button"
            class="workbench-prompt-reference__thumbnail"
            :class="{ 'is-video': mention.mode === 'reference_video' }"
            :aria-label="thumbnailLabel(mention)"
            @click.stop="schedulePreview(mention)"
            @dblclick.stop="focusMention(mention)"
            @keydown.enter.prevent="focusMention(mention)"
          >
            <video
              v-if="mention.mode === 'reference_video'"
              :src="mention.previewUrl"
              preload="metadata"
              muted
              playsinline
            />
            <img v-else :src="mention.previewUrl" :alt="mention.name" loading="lazy">
            <span v-if="mention.mode === 'reference_video'" :aria-hidden="true">
              <Play :size="10" fill="currentColor" />
            </span>
            <span v-else>{{ imageNumber(mention) }}</span>
          </button>

          <button
            v-if="hoveredKey === mention.edgeKey && mention.connectionKey"
            type="button"
            class="workbench-prompt-reference__remove"
            :aria-label="mention.mode === 'reference_video'
              ? tr('移除参考视频 {p0}：{p1}', { p0: videoNumber(mention), p1: mention.name })
              : tr('移除参考图片 {p0}：{p1}', { p0: imageNumber(mention), p1: mention.name })"
            :title="mention.mode === 'reference_video' ? tr('移除参考视频') : tr('移除参考图片')"
            @click.stop="removeReference(mention)"
          >
            <X :size="14" aria-hidden="true" />
          </button>
        </li>
      </ol>
    </div>

    <div
      v-if="hoveredReference?.previewUrl"
      class="workbench-prompt-reference__preview"
      role="img"
      :aria-label="hoveredReference.mode === 'reference_video'
        ? tr('{p0}视频预览', { p0: assetNickname(hoveredReference) })
        : tr('{p0}大图预览', { p0: assetNickname(hoveredReference) })"
      @click.stop="openPreview(hoveredReference)"
      @dblclick.stop="focusMention(hoveredReference)"
    >
      <video
        v-if="hoveredReference.mode === 'reference_video'"
        :src="hoveredReference.previewUrl"
        autoplay
        muted
        loop
        playsinline
      />
      <img v-else :src="hoveredReference.previewUrl" :alt="assetNickname(hoveredReference)">
    </div>
    <span v-if="hoveredReference" class="workbench-prompt-reference__tip">
      <strong>{{ assetNickname(hoveredReference) }}</strong>
      <span>{{ hoveredReference.mode === 'reference_video' ? tr('点击播放') : tr('点击放大') }}</span>
      <span>{{ tr('双击可聚焦至节点') }}</span>
    </span>

    <ImageLightbox
      :open="Boolean(lightboxMention?.previewUrl)"
      :images="lightboxImages"
      :src="lightboxMention?.previewUrl || ''"
      :alt="lightboxMention ? assetNickname(lightboxMention) : tr('参考图片')"
      @close="lightboxMention = null"
    />
    <VideoPreviewDialog
      :open="Boolean(videoPreviewMention?.previewUrl)"
      :src="videoPreviewMention?.previewUrl || ''"
      :title="videoPreviewMention ? assetNickname(videoPreviewMention) : tr('参考视频')"
      @close="videoPreviewMention = null"
    />
  </div>
</template>
