import { tr } from '@/i18n'

export interface LocalVideoProbeResult {
  objectUrl: string
  durationSeconds: number
  width: number
  height: number
  sizeBytes: number
  filename: string
}

export interface LocalAudioProbeResult {
  objectUrl: string
  durationSeconds: number
  sizeBytes: number
  filename: string
}

/**
 * 在浏览器本地通过 Blob URL 秒级读取音频时长，不发起任何网络或 OSS 上传。
 */
export function probeLocalAudioFile(file: File): Promise<LocalAudioProbeResult> {
  return new Promise((resolve, reject) => {
    const objectUrl = URL.createObjectURL(file)
    const audio = document.createElement('audio')
    let settled = false

    const cleanupAudio = () => {
      audio.onloadedmetadata = null
      audio.onerror = null
      audio.removeAttribute('src')
      try {
        audio.load()
      } catch {
        // jsdom does not implement HTMLMediaElement.load()
      }
    }

    audio.preload = 'metadata'
    audio.onloadedmetadata = () => {
      if (settled) return
      settled = true
      const durationSeconds = Number.isFinite(audio.duration) && audio.duration > 0 ? audio.duration : 0
      cleanupAudio()
      if (durationSeconds <= 0) {
        URL.revokeObjectURL(objectUrl)
        reject(new Error(tr('无法读取音频「{p0}」的时长，请确认文件未损坏', { p0: file.name })))
        return
      }
      resolve({
        objectUrl,
        durationSeconds,
        sizeBytes: file.size,
        filename: file.name,
      })
    }

    audio.onerror = () => {
      if (settled) return
      settled = true
      cleanupAudio()
      URL.revokeObjectURL(objectUrl)
      reject(new Error(tr('无法解析音频文件「{p0}」，请确认格式受支持且文件未损坏', { p0: file.name })))
    }

    audio.src = objectUrl
  })
}

/**
 * 在浏览器本地通过 Blob URL 秒级读取视频时长与分辨率，不发起任何网络或 OSS 上传。
 */
export function probeLocalVideoFile(file: File): Promise<LocalVideoProbeResult> {
  return new Promise((resolve, reject) => {
    const objectUrl = URL.createObjectURL(file)
    const video = document.createElement('video')
    let settled = false

    const cleanupVideo = () => {
      video.onloadedmetadata = null
      video.onerror = null
      video.removeAttribute('src')
      try {
        video.load()
      } catch {
        // jsdom does not implement HTMLMediaElement.load()
      }
    }

    video.preload = 'metadata'
    video.muted = true
    video.playsInline = true

    video.onloadedmetadata = () => {
      if (settled) return
      settled = true
      const durationSeconds = Number.isFinite(video.duration) && video.duration > 0 ? video.duration : 0
      const width = video.videoWidth || 0
      const height = video.videoHeight || 0
      cleanupVideo()
      if (durationSeconds <= 0 || width <= 0 || height <= 0) {
        URL.revokeObjectURL(objectUrl)
        reject(new Error(tr('无法读取视频「{p0}」的时长或分辨率，请确认文件未损坏', { p0: file.name })))
        return
      }
      resolve({
        objectUrl,
        durationSeconds,
        width,
        height,
        sizeBytes: file.size,
        filename: file.name,
      })
    }

    video.onerror = () => {
      if (settled) return
      settled = true
      cleanupVideo()
      URL.revokeObjectURL(objectUrl)
      reject(new Error(tr('无法解析视频文件「{p0}」，请确认格式受支持且文件未损坏', { p0: file.name })))
    }

    video.src = objectUrl
  })
}
