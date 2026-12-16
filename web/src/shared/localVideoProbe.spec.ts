import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { probeLocalVideoFile } from './localVideoProbe'

describe('probeLocalVideoFile', () => {
  const originalCreateObjectURL = URL.createObjectURL
  const originalRevokeObjectURL = URL.revokeObjectURL
  const originalCreateElement = document.createElement.bind(document)

  beforeEach(() => {
    URL.createObjectURL = vi.fn(() => 'blob:local-staged-video')
    URL.revokeObjectURL = vi.fn()
  })

  afterEach(() => {
    vi.restoreAllMocks()
    URL.createObjectURL = originalCreateObjectURL
    URL.revokeObjectURL = originalRevokeObjectURL
  })

  it('reads duration, width, and height locally via objectUrl without revoking on success', async () => {
    vi.spyOn(document, 'createElement').mockImplementation(((tagName: string) => {
      const el = originalCreateElement(tagName)
      if (tagName === 'video') {
        Object.defineProperty(el, 'duration', { value: 26.4, configurable: true })
        Object.defineProperty(el, 'videoWidth', { value: 854, configurable: true })
        Object.defineProperty(el, 'videoHeight', { value: 480, configurable: true })
        queueMicrotask(() => {
          ;(el as HTMLVideoElement).onloadedmetadata?.(new Event('loadedmetadata'))
        })
      }
      return el
    }) as typeof document.createElement)

    const file = new File([new Uint8Array(2048)], '139.mp4', { type: 'video/mp4' })
    const probed = await probeLocalVideoFile(file)

    expect(probed).toEqual({
      objectUrl: 'blob:local-staged-video',
      durationSeconds: 26.4,
      width: 854,
      height: 480,
      sizeBytes: 2048,
      filename: '139.mp4',
    })
    expect(URL.revokeObjectURL).not.toHaveBeenCalled()
  })

  it('revokes objectUrl and rejects when video metadata has zero duration or dimensions', async () => {
    vi.spyOn(document, 'createElement').mockImplementation(((tagName: string) => {
      const el = originalCreateElement(tagName)
      if (tagName === 'video') {
        Object.defineProperty(el, 'duration', { value: 0, configurable: true })
        Object.defineProperty(el, 'videoWidth', { value: 0, configurable: true })
        Object.defineProperty(el, 'videoHeight', { value: 0, configurable: true })
        queueMicrotask(() => {
          ;(el as HTMLVideoElement).onloadedmetadata?.(new Event('loadedmetadata'))
        })
      }
      return el
    }) as typeof document.createElement)

    const file = new File([new Uint8Array(128)], 'broken.mp4', { type: 'video/mp4' })
    await expect(probeLocalVideoFile(file)).rejects.toThrow('broken.mp4')
    expect(URL.revokeObjectURL).toHaveBeenCalledWith('blob:local-staged-video')
  })

  it('revokes objectUrl and rejects when video element fires onerror', async () => {
    vi.spyOn(document, 'createElement').mockImplementation(((tagName: string) => {
      const el = originalCreateElement(tagName)
      if (tagName === 'video') {
        queueMicrotask(() => {
          ;(el as HTMLVideoElement).onerror?.(new Event('error'))
        })
      }
      return el
    }) as typeof document.createElement)

    const file = new File([new Uint8Array(128)], 'corrupt.mov', { type: 'video/quicktime' })
    await expect(probeLocalVideoFile(file)).rejects.toThrow('corrupt.mov')
    expect(URL.revokeObjectURL).toHaveBeenCalledWith('blob:local-staged-video')
  })
})
