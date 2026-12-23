import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import { downsampleToPcm16, useVoiceInput } from './useVoiceInput'

class FakeWebSocket {
  static OPEN = 1
  static CONNECTING = 0
  readyState = FakeWebSocket.OPEN
  sent: Array<string | ArrayBuffer> = []
  onopen: (() => void) | null = null
  onmessage: ((event: MessageEvent) => void) | null = null
  onerror: (() => void) | null = null
  onclose: (() => void) | null = null

  send(data: string | ArrayBuffer) {
    this.sent.push(data)
  }

  close() {
    this.readyState = 3
  }

  emitMessage(payload: Record<string, unknown>) {
    this.onmessage?.({ data: JSON.stringify(payload) } as MessageEvent)
  }
}

class FakeAudioContext {
  sampleRate = 48000
  destination = {}
  processor: { onaudioprocess: ((event: AudioProcessingEvent) => void) | null; connect: ReturnType<typeof vi.fn>; disconnect: ReturnType<typeof vi.fn> } | null = null

  createMediaStreamSource() {
    return { connect: vi.fn(), disconnect: vi.fn() }
  }

  createScriptProcessor() {
    this.processor = { onaudioprocess: null, connect: vi.fn(), disconnect: vi.fn() }
    return this.processor
  }

  createGain() {
    return { gain: { value: 1 }, connect: vi.fn(), disconnect: vi.fn() }
  }

  close = vi.fn(() => Promise.resolve())
}

describe('useVoiceInput (WebSocket streaming + polish)', () => {
  const stopTrack = vi.fn()
  const getUserMedia = vi.fn()
  let latestAudioCtx: FakeAudioContext | null = null

  beforeEach(() => {
    vi.useFakeTimers()
    vi.clearAllMocks()
    latestAudioCtx = null
    getUserMedia.mockResolvedValue({
      getTracks: () => [{ stop: stopTrack }],
    })
    Object.defineProperty(navigator, 'mediaDevices', {
      configurable: true,
      value: { getUserMedia },
    })
    vi.stubGlobal('WebSocket', FakeWebSocket)
    vi.stubGlobal('AudioContext', class extends FakeAudioContext {
      constructor() {
        super()
        latestAudioCtx = this
      }
    })
  })

  afterEach(() => {
    vi.useRealTimers()
    vi.unstubAllGlobals()
  })

  it('downsamples Float32 audio to 16kHz Int16 PCM', () => {
    const pcm = downsampleToPcm16(new Float32Array(480), 48000, 16000)
    expect(pcm.byteLength).toBe(160 * 2)
  })

  it('streams PCM frames over WebSocket, updates live partial text, and emits polished final text', async () => {
    const onPartial = vi.fn()
    const onTranscribed = vi.fn()
    const socket = new FakeWebSocket()
    let api!: ReturnType<typeof useVoiceInput>

    const Host = defineComponent({
      setup() {
        api = useVoiceInput({
          getNovelId: () => 12,
          getModelId: () => '9',
          onPartial,
          onTranscribed,
          createWebSocket: () => socket as unknown as WebSocket,
        })
        return () => null
      },
    })

    const wrapper = mount(Host)
    await api.start()
    expect(api.status.value).toBe('connecting')

    socket.emitMessage({ type: 'ready' })
    expect(api.status.value).toBe('recording')

    // 模拟采集一帧音频并推送 PCM
    latestAudioCtx?.processor?.onaudioprocess?.({
      inputBuffer: { getChannelData: () => new Float32Array(4096).fill(0.2) },
    } as unknown as AudioProcessingEvent)
    expect(socket.sent.some(item => item instanceof ArrayBuffer)).toBe(true)

    // 后端实时推送流式中间字
    socket.emitMessage({ type: 'partial', text: '把第一镜头灯光调暗' })
    expect(api.liveText.value).toBe('把第一镜头灯光调暗')
    expect(onPartial).toHaveBeenCalledWith('把第一镜头灯光调暗')

    // 用户点击停止
    api.stop()
    expect(api.status.value).toBe('polishing')
    expect(stopTrack).toHaveBeenCalled()
    expect(socket.sent).toContain(JSON.stringify({ type: 'stop' }))

    // 后端推送纠错整理后的最终文本
    socket.emitMessage({ type: 'final', text: '把第一镜头的灯光调暖一点。', raw_text: '把第一镜头灯光调暗，不对调暖一点', polished: true, duration: 2.3 })
    await flushPromises()

    expect(onTranscribed).toHaveBeenCalledWith('把第一镜头的灯光调暖一点。')
    expect(api.status.value).toBe('idle')
    expect(api.liveText.value).toBe('')
    wrapper.unmount()
  })

  it('cancels recording cleanly and notifies server', async () => {
    const onTranscribed = vi.fn()
    const socket = new FakeWebSocket()
    let api!: ReturnType<typeof useVoiceInput>

    const Host = defineComponent({
      setup() {
        api = useVoiceInput({
          onTranscribed,
          createWebSocket: () => socket as unknown as WebSocket,
        })
        return () => null
      },
    })

    const wrapper = mount(Host)
    await api.start()
    socket.emitMessage({ type: 'ready' })
    api.cancel()

    expect(socket.sent).toContain(JSON.stringify({ type: 'cancel' }))
    expect(stopTrack).toHaveBeenCalled()
    expect(onTranscribed).not.toHaveBeenCalled()
    expect(api.status.value).toBe('idle')
    wrapper.unmount()
  })

  it('shows a clear message when microphone permission is denied', async () => {
    getUserMedia.mockRejectedValueOnce(new DOMException('denied', 'NotAllowedError'))
    let api!: ReturnType<typeof useVoiceInput>

    const Host = defineComponent({
      setup() {
        api = useVoiceInput({ onTranscribed: vi.fn() })
        return () => null
      },
    })

    const wrapper = mount(Host)
    await api.start()
    expect(api.status.value).toBe('idle')
    expect(api.error.value).toContain('麦克风权限被拒绝')
    wrapper.unmount()
  })
})
