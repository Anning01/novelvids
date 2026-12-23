<script setup lang="ts">
import { LoaderCircle } from 'lucide-vue-next';

withDefaults(defineProps<{
  running?: boolean;
  failed?: boolean;
  error?: string | null;
  progress?: number;
  runningLabel: string;
  failureLabel: string;
  emptyLabel: string;
  aspectRatio?: string;
}>(), {
  running: false,
  failed: false,
  error: '',
  progress: 0,
  aspectRatio: '16 / 9',
});
</script>

<template>
  <div
    class="workbench-media-placeholder"
    :class="{ 'is-generating': running, 'is-failed': failed }"
    :style="{ aspectRatio }"
    :role="failed ? 'alert' : 'status'"
    :aria-live="failed ? 'assertive' : 'polite'"
  >
    <div class="workbench-media-placeholder__state">
      <LoaderCircle v-if="running" class="workbench-media-placeholder__spinner" :size="34" aria-hidden="true" />
      <strong>{{ failed ? failureLabel : running ? runningLabel : emptyLabel }}</strong>
      <span v-if="failed && error" class="workbench-media-placeholder__error">{{ error }}</span>
      <span v-if="running">{{ Math.round(progress) }}%</span>
      <div
        v-if="running && progress > 0"
        class="workbench-media-placeholder__bar"
        role="progressbar"
        aria-valuemin="0"
        aria-valuemax="100"
        :aria-valuenow="Math.min(100, Math.max(0, Math.round(progress)))"
      >
        <i :style="{ width: `${Math.min(100, Math.max(0, progress))}%` }" />
      </div>
    </div>
  </div>
</template>

<style scoped>
.workbench-media-placeholder__bar {
  width: min(168px, 68%);
  height: 5px;
  overflow: hidden;
  border-radius: 999px;
  background: color-mix(in srgb, var(--app-border-strong) 55%, var(--app-surface));
}
.workbench-media-placeholder__bar > i {
  display: block;
  height: 100%;
  border-radius: inherit;
  background: linear-gradient(90deg, #8b5cf6, #6366f1);
  transition: width 0.4s cubic-bezier(0.22, 1, 0.36, 1);
}
</style>
