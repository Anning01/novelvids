import { tr } from '@/i18n'

function extractDirectMediaUrl(payload: unknown): string | null {
  if (!payload || typeof payload !== 'object') return null
  const record = payload as Record<string, unknown>
  if (record.code !== 0 || !record.data || typeof record.data !== 'object') return null
  const direct = (record.data as Record<string, unknown>).direct_url
  return typeof direct === 'string' && /^https?:\/\//i.test(direct) ? direct : null
}

async function safeFetch(url: string, init?: RequestInit): Promise<Response> {
  try {
    return await (init ? fetch(url, init) : fetch(url))
  } catch {
    throw new Error(tr('文件下载失败，请稍后重试'))
  }
}

export async function fetchFileBlob(url: string, headers?: Record<string, string>): Promise<Blob> {
  const hasNonAuthCustomHeader = Boolean(
    headers && Object.keys(headers).some(key => key.toLowerCase() !== 'authorization'),
  )
  const requestHeaders = hasNonAuthCustomHeader
    ? { ...headers, 'X-Direct-Media-Url': '1' }
    : headers
  const response = await safeFetch(url, requestHeaders ? { headers: requestHeaders } : undefined)
  if (!response.ok) throw new Error(tr('文件下载失败，请稍后重试'))
  // API responses may return a JSON error envelope or a signed direct media URL envelope.
  if (response.headers?.get('content-type')?.includes('application/json')) {
    const payload: unknown = await response.json()
    const directUrl = extractDirectMediaUrl(payload)
    if (directUrl) {
      const directResponse = await safeFetch(directUrl, { credentials: 'omit' })
      if (!directResponse.ok) throw new Error(tr('文件下载失败，请稍后重试'))
      return directResponse.blob()
    }
    const message = payload && typeof payload === 'object' && 'message' in payload && typeof payload.message === 'string'
      ? payload.message : tr('文件下载失败，请稍后重试')
    throw new Error(message)
  }
  return response.blob()
}

export async function downloadFile(url: string, filename: string, headers?: Record<string, string>) {
  saveBlob(await fetchFileBlob(url, headers), filename)
}

export function saveBlob(blob: Blob, filename: string) {
  const blobUrl = URL.createObjectURL(blob)
  try {
    const link = document.createElement('a')
    link.href = blobUrl
    link.download = filename
    document.body.appendChild(link)
    link.click()
    link.remove()
  } finally {
    URL.revokeObjectURL(blobUrl)
  }
}
