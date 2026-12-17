<script setup lang="ts">
import { tr } from '@/i18n'

import { computed } from 'vue'
import { LocateFixed, RefreshCw, TriangleAlert } from 'lucide-vue-next'
import AppButton from '@/components/AppButton.vue'
import { formatVideoGenerationError } from '@/shared/videoGenerationError'
import VideoTaskIdentity from '@/components/VideoTaskIdentity.vue'
import type { Video, VideoGenerationModel, VideoInputImageReference } from '@/types'

const props = defineProps<{
  error: string
  busy?: boolean
  recoveryExpired?: boolean
  reference?: VideoInputImageReference
  video?: Video | null
  models?: VideoGenerationModel[]
}>()

const emit = defineEmits<{
  retry: []
  locateReference: [number: number]
}>()

const details = computed(() => formatVideoGenerationError(props.error))
</script>

<template>
  <div class="video-generation-error" role="alert">
    <span class="video-generation-error__icon"><TriangleAlert :size="24" /></span>
    <strong>{{ recoveryExpired ? tr('同步已停止') : details.title }}</strong>
    <p class="video-generation-error__message">{{ details.message }}</p>

    <button
      v-if="reference"
      type="button"
      class="video-generation-error__reference"
      :aria-label="tr('定位参考图 {p0}', { p0: reference.label })"
      @click="emit('locateReference', reference.number)"
    >
      <img :src="reference.url" :alt="reference.label" />
      <span><small>{{ tr('问题素材') }}</small><strong>{{ reference.label }}</strong></span>
      <LocateFixed :size="14" />
    </button>

    <VideoTaskIdentity :video="video" :models="models" />

    <details v-if="details.errorCode || details.requestId || details.httpStatus || details.param" class="video-generation-error__technical">
      <summary>{{ tr('技术详情') }}</summary>
      <dl>
        <template v-if="details.errorCode">
          <dt>{{ tr('错误码') }}</dt><dd>{{ details.errorCode }}</dd>
        </template>
        <template v-if="details.param">
          <dt>{{ tr('参数') }}</dt><dd>{{ details.param }}</dd>
        </template>
        <template v-if="details.httpStatus">
          <dt>HTTP</dt><dd>{{ details.httpStatus }}</dd>
        </template>
        <template v-if="details.requestId">
          <dt>{{ tr('请求编号') }}</dt><dd>{{ details.requestId }}</dd>
        </template>
      </dl>
      <p>{{ details.raw }}</p>
    </details>

    <AppButton v-if="!recoveryExpired" variant="soft" size="sm" :disabled="busy" @click="emit('retry')">
      <RefreshCw :size="13" />{{ tr('重新生成') }} </AppButton>
  </div>
</template>

<style scoped>
.video-generation-error__message { white-space: pre-wrap; overflow-wrap: anywhere; }
.video-generation-error {
  display: grid;
  width: min(430px, calc(100% - 40px));
  max-height: calc(100% - 40px);
  justify-items: center;
  gap: 8px;
  padding: 18px 20px;
  overflow: auto;
  color: var(--app-text);
  border: 1px solid color-mix(in srgb, var(--creation-danger) 42%, var(--app-border));
  border-radius: 12px;
  background: color-mix(in srgb, var(--creation-danger) 8%, var(--app-surface));
  text-align: center;
  scrollbar-width: none;
}

.video-generation-error::-webkit-scrollbar { display: none; }
.video-generation-error__icon { display: grid; width: 40px; height: 40px; place-items: center; color: var(--creation-danger); border-radius: 10px; background: color-mix(in srgb, var(--creation-danger) 12%, transparent); }
.video-generation-error > strong { font-size: 14px; line-height: 1.4; }
.video-generation-error > p { margin: 0; font-size: 13px; line-height: 1.65; }
.video-generation-error__reference { display: grid; width: min(270px,100%); grid-template-columns: 38px minmax(0,1fr) auto; align-items: center; gap: 9px; padding: 6px; border: 1px solid var(--app-border); border-radius: 9px; color: var(--app-text); background: var(--app-surface); text-align: left; cursor: pointer; transition: border-color .16s ease,background .16s ease,transform .16s ease; }
.video-generation-error__reference:hover { border-color: var(--creation-danger); background: var(--app-surface-muted); transform: translateY(-1px); }
.video-generation-error__reference img { width: 38px; height: 30px; border-radius: 6px; object-fit: cover; }
.video-generation-error__reference span { min-width: 0; }
.video-generation-error__reference small,.video-generation-error__reference strong { display: block; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.video-generation-error__reference small { margin-bottom: 2px; color: var(--app-text-secondary); font-size: 8px; }
.video-generation-error__reference strong { font-size: 10px; }
.video-generation-error__technical { width: 100%; color: var(--app-text-secondary); border-top: 1px solid var(--app-border); font-size: 10px; text-align: left; }
.video-generation-error__technical summary { width: max-content; margin: 9px auto 0; color: var(--creation-danger); cursor: pointer; user-select: none; }
.video-generation-error__technical dl { display: grid; grid-template-columns: max-content minmax(0,1fr); gap: 5px 10px; margin: 10px 0 0; }
.video-generation-error__technical dt { color: var(--app-text-secondary); }
.video-generation-error__technical dd { min-width: 0; margin: 0; overflow-wrap: anywhere; }
.video-generation-error__technical p { max-height: 72px; margin: 9px 0 0; padding: 8px; overflow: auto; color: var(--app-text-secondary); border-radius: 7px; background: var(--app-surface-muted); line-height: 1.5; overflow-wrap: anywhere; scrollbar-width: none; }
.video-generation-error__technical p::-webkit-scrollbar { display: none; }
.video-generation-error button { margin-top: 2px; color: var(--app-text); border-color: var(--app-border); background: var(--app-surface-muted); }
</style>
