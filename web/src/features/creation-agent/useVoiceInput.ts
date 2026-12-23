import { computed, onBeforeUnmount, ref } from 'vue'
import { tr } from '@/i18n'
import { agentApi } from './api'

export type VoiceInputStatus = 'idle' | 'connecting' | 'recording' | 'polishing'

const TARGET_SAMPLE_RATE = 16000
const MAX_RECORDING_SECONDS = 120
const SCRIPT_BUFFER_SIZE = 4096

/** 将浏览器 AudioContext 采样的 Float32 单声道音频重采样为 16kHz 16-bit LE PCM。 */
export function downsampleToPcm16(input: Float32Array, sourceRate: number, targetRate = TARGET_SAMPLE_RATE): ArrayBuffer {
  if (input.length === 0) return new ArrayBuffer(0)
  const ratio = sourceRate / targetRate
  const outputLength = Math.max(1, Math.round(input.length / ratio))
  const buffer = new ArrayBuffer(outputLength * 2)
  const view = new DataView(buffer)
  for (let i = 0; i < outputLength; i++) {
    const srcIndex = Math.min(input.length - 1, Math.floor(i * ratio))
    const sample = Math.max(-1, Math.min(1, input[srcIndex] ?? 0))
    view.setInt16(i * 2, sample < 0 ? sample * 0x8000 : sample * 0x7fff, true)
  }
  return buffer
}

function formatPermissionError(err: unknown): string {
  const name = err instanceof DOMException ? err.name : (err as { name?: string })?.name
  if (name === 'NotAllowedError' || name === 'PermissionDeniedError') {
    return tr('麦克风权限被拒绝，请在浏览器地址栏允许访问麦克风后重试')
  }
  if (name === 'NotFoundError' || name === 'DevicesNotFoundError') {
    return tr('未检测到可用的麦克风设备')
  }
  if (name === 'NotReadableError' || name === 'TrackStartError') {
    return tr('麦克风正被其他应用占用，请关闭后重试')
  }
  return err instanceof Error && err.message ? err.message : tr('无法启动麦克风录音')
}

export interface UseVoiceInputOptions {
  getNovelId?: () => number | undefined
  getModelId?: () => string | undefined
  onPartial?: (text: string) => void
  onTranscribed: (text: string) => void
  onCancel?: () => void
  createWebSocket?: (url: string) => WebSocket
}

export function useVoiceInput(options: UseVoiceInputOptions) {
  const status = ref<VoiceInputStatus>('idle')
  const elapsedSeconds = ref(0)
  const liveText = ref('')
  const error = ref('')

  const supported = computed(() =>
    typeof window !== 'undefined'
    && typeof navigator !== 'undefined'
    && Boolean(navigator.mediaDevices?.getUserMedia)
    && typeof WebSocket !== 'undefined'
    && (typeof AudioContext !== 'undefined' || typeof (window as unknown as { webkitAudioContext?: unknown }).webkitAudioContext !== 'undefined'),
  )

  const formattedElapsed = computed(() => {
    const mins = Math.floor(elapsedSeconds.value / 60)
    const secs = elapsedSeconds.value % 60
    return `${String(mins).padStart(2, '0')}:${String(secs).padStart(2, '0')}`
  })

  let ws: WebSocket | null = null
  let stream: MediaStream | null = null
  let audioCtx: AudioContext | null = null
  let sourceNode: MediaStreamAudioSourceNode | null = null
  let processorNode: ScriptProcessorNode | null = null
  let sinkGain: GainNode | null = null
  let timer: ReturnType<typeof setInterval> | null = null
  let stopping = false
  let cancelled = false
  let disposed = false

  function stopAudioCapture() {
    if (timer) {
      clearInterval(timer)
      timer = null
    }
    if (processorNode) {
      processorNode.onaudioprocess = null
      try { processorNode.disconnect() } catch { /* ignore */ }
      processorNode = null
    }
    if (sourceNode) {
      try { sourceNode.disconnect() } catch { /* ignore */ }
      sourceNode = null
    }
    if (sinkGain) {
      try { sinkGain.disconnect() } catch { /* ignore */ }
      sinkGain = null
    }
    if (audioCtx) {
      try { void audioCtx.close() } catch { /* ignore */ }
      audioCtx = null
    }
    if (stream) {
      stream.getTracks().forEach(track => track.stop())
      stream = null
    }
  }

  function closeSocket() {
    if (ws) {
      const socket = ws
      ws = null
      socket.onopen = null
      socket.onmessage = null
      socket.onerror = null
      socket.onclose = null
      if (socket.readyState === WebSocket.OPEN || socket.readyState === WebSocket.CONNECTING) {
        try { socket.close() } catch { /* ignore */ }
      }
    }
  }

  function resetToIdle() {
    stopAudioCapture()
    closeSocket()
    if (!disposed) {
      status.value = 'idle'
      elapsedSeconds.value = 0
      liveText.value = ''
    }
    stopping = false
    cancelled = false
  }

  function clearError() {
    error.value = ''
  }

  function startAudioPipeline(mediaStream: MediaStream, socket: WebSocket) {
    const AudioCtxCtor = window.AudioContext || (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext
    const ctx = new AudioCtxCtor()
    audioCtx = ctx
    sourceNode = ctx.createMediaStreamSource(mediaStream)
    processorNode = ctx.createScriptProcessor(SCRIPT_BUFFER_SIZE, 1, 1)
    sinkGain = ctx.createGain()
    sinkGain.gain.value = 0

    processorNode.onaudioprocess = (event: AudioProcessingEvent) => {
      if (status.value !== 'recording' || stopping || cancelled) return
      if (socket.readyState !== WebSocket.OPEN) return
      const channel = event.inputBuffer.getChannelData(0)
      const pcm = downsampleToPcm16(channel, ctx.sampleRate, TARGET_SAMPLE_RATE)
      if (pcm.byteLength > 0) {
        socket.send(pcm)
      }
    }

    sourceNode.connect(processorNode)
    processorNode.connect(sinkGain)
    sinkGain.connect(ctx.destination)
  }

  async function start() {
    if (status.value !== 'idle') return
    error.value = ''
    liveText.value = ''
    stopping = false
    cancelled = false

    if (!supported.value) {
      error.value = tr('当前浏览器不支持流式语音输入，请使用新版 Chrome、Edge 或 Safari')
      return
    }

    status.value = 'connecting'
    try {
      const mediaStream = await navigator.mediaDevices.getUserMedia({
        audio: {
          channelCount: 1,
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
        },
      })
      if (disposed || cancelled) {
        mediaStream.getTracks().forEach(track => track.stop())
        resetToIdle()
        return
      }
      stream = mediaStream

      const url = agentApi.voiceStreamUrl(options.getNovelId?.(), options.getModelId?.())
      const socket = options.createWebSocket ? options.createWebSocket(url) : new WebSocket(url)
      ws = socket

      socket.onmessage = (event: MessageEvent) => {
        if (disposed || typeof event.data !== 'string') return
        let payload: { type?: string; text?: string; raw_text?: string; message?: string }
        try {
          payload = JSON.parse(event.data)
        } catch {
          return
        }

        if (payload.type === 'ready') {
          if (cancelled || !stream) {
            resetToIdle()
            return
          }
          status.value = 'recording'
          elapsedSeconds.value = 0
          startAudioPipeline(stream, socket)
          timer = setInterval(() => {
            elapsedSeconds.value += 1
            if (elapsedSeconds.value >= MAX_RECORDING_SECONDS) {
              stop()
            }
          }, 1000)
          return
        }

        if (payload.type === 'partial') {
          if (typeof payload.text === 'string' && payload.text.trim()) {
            const next = payload.text.trim()
            liveText.value = next
            options.onPartial?.(next)
          }
          return
        }

        if (payload.type === 'polishing') {
          status.value = 'polishing'
          if (typeof payload.raw_text === 'string' && payload.raw_text.trim()) {
            const next = payload.raw_text.trim()
            liveText.value = next
            options.onPartial?.(next)
          }
          return
        }

        if (payload.type === 'final') {
          const finalText = (payload.text || '').trim()
          resetToIdle()
          if (!finalText) {
            error.value = tr('未识别到清晰语音，请靠近麦克风重试')
          } else {
            options.onTranscribed(finalText)
          }
          return
        }

        if (payload.type === 'error') {
          const message = payload.message || tr('语音识别失败，请稍后重试')
          resetToIdle()
          error.value = message
        }
      }

      socket.onerror = () => {
        if (disposed || cancelled) return
        resetToIdle()
        error.value = tr('语音流连接失败，请检查网络或稍后重试')
      }

      socket.onclose = () => {
        if (disposed || cancelled) return
        if (status.value === 'connecting' || status.value === 'recording' || status.value === 'polishing') {
          const fallback = liveText.value.trim()
          resetToIdle()
          if (fallback) {
            options.onTranscribed(fallback)
          } else if (!error.value) {
            error.value = tr('语音连接已断开，请重试')
          }
        }
      }
    } catch (err) {
      resetToIdle()
      error.value = formatPermissionError(err)
    }
  }

  function stop() {
    if (status.value !== 'recording' || stopping) return
    stopping = true
    stopAudioCapture()
    status.value = 'polishing'
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ type: 'stop' }))
    } else {
      const fallback = liveText.value.trim()
      resetToIdle()
      if (fallback) options.onTranscribed(fallback)
    }
  }

  function cancel() {
    if (status.value === 'idle') return
    cancelled = true
    if (ws && ws.readyState === WebSocket.OPEN) {
      try { ws.send(JSON.stringify({ type: 'cancel' })) } catch { /* ignore */ }
    }
    resetToIdle()
    options.onCancel?.()
  }

  function toggle() {
    if (status.value === 'recording') {
      stop()
    } else if (status.value === 'idle') {
      void start()
    }
  }

  onBeforeUnmount(() => {
    disposed = true
    cancelled = true
    if (ws && ws.readyState === WebSocket.OPEN) {
      try { ws.send(JSON.stringify({ type: 'cancel' })) } catch { /* ignore */ }
    }
    stopAudioCapture()
    closeSocket()
  })

  return {
    status,
    elapsedSeconds,
    formattedElapsed,
    liveText,
    error,
    supported,
    start,
    stop,
    cancel,
    toggle,
    clearError,
  }
}
