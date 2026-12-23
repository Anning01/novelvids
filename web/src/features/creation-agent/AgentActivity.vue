<script setup lang="ts">
import { Sparkles } from 'lucide-vue-next'
defineProps<{ text: string; active: boolean }>()
</script>

<template>
  <span class="agent-activity" :class="{ 'is-active': active }" role="status">
    <Sparkles v-if="active" :size="13" aria-hidden="true" />
    <span class="agent-activity__text">{{ text }}</span>
  </span>
</template>

<style scoped>
/* Beautiful UI ThinkingState shimmer adapted for light & dark themes. */
.agent-activity {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  color: var(--app-text-secondary);
  font-size: 11.5px;
  font-weight: 500;
}

.agent-activity__text {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.is-active {
  color: var(--app-text);
}

.is-active svg {
  color: var(--app-accent);
  animation: agent-pulse 1.5s ease-in-out infinite;
}

.is-active .agent-activity__text {
  background-image: linear-gradient(
    110deg,
    var(--app-text) 32%,
    var(--app-accent) 50%,
    var(--app-text) 68%
  );
  background-size: 220% 100%;
  -webkit-background-clip: text;
  background-clip: text;
  -webkit-text-fill-color: transparent;
  animation: agent-text-shimmer 2.2s linear infinite;
}

@keyframes agent-pulse {
  50% {
    opacity: 0.45;
    transform: scale(0.92);
  }
}

@keyframes agent-text-shimmer {
  0% {
    background-position: 100% 0;
  }
  100% {
    background-position: -100% 0;
  }
}

@media (prefers-reduced-motion: reduce) {
  .is-active svg,
  .is-active .agent-activity__text {
    animation: none;
    background-image: none;
    -webkit-text-fill-color: currentColor;
  }
}
</style>
