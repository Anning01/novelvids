import { tr } from '@/i18n'

export interface VideoGenerationErrorInfo {
  title: string
  message: string
  raw: string
  errorCode?: string
  requestId?: string
  param?: string
  httpStatus?: number
  referenceImageNumber?: number
}

export function extractVideoErrorText(
  metadata: Record<string, unknown> | null | undefined,
  fallback = '',
): string {
  if (!metadata) return fallback
  for (const key of ['error_message', 'error', 'message', 'detail']) {
    const value = metadata[key]
    if (typeof value === 'string' && value.trim()) return value.trim()
    if (value && typeof value === 'object' && !Array.isArray(value)) {
      const record = value as Record<string, unknown>
      const nested = extractVideoErrorText(record, '')
      if (nested) {
        const code = record.code ?? record.type
        return typeof code === 'string' && code.trim() && !nested.includes(code.trim())
          ? `${nested}（${code.trim()}）`
          : nested
      }
    }
  }
  return fallback
}

export function formatVideoGenerationError(rawError: string): VideoGenerationErrorInfo {
  const raw = rawError.trim()
  let message = raw
  let errorCode: string | undefined
  let requestId: string | undefined
  let param: string | undefined
  let httpStatus: number | undefined

  // New studio records append transport fields as a separate paragraph.
  const boundary = raw.lastIndexOf('\n\n')
  const trailer = boundary >= 0 ? raw.slice(boundary + 2) : ''
  if (trailer && trailer.split('\n').every(line => /^(?:(?:error_code|request_id)=[\w.-]+|param=[\w.[\]-]+|HTTP [45]\d\d)$/u.test(line))) {
    message = raw.slice(0, boundary)
    errorCode = /^error_code=([\w.-]+)$/mu.exec(trailer)?.[1]
    requestId = /^request_id=([\w.-]+)$/mu.exec(trailer)?.[1]
    param = /^param=([\w.[\]-]+)$/mu.exec(trailer)?.[1]
    const status = /^HTTP ([45]\d\d)$/mu.exec(trailer)?.[1]
    httpStatus = status ? Number(status) : undefined
  } else {
    // Legacy records kept the same technical fields at the end of a single string.
    const http = /（HTTP\s+([45]\d\d)(?:[，,]\s*request_id=([\w.-]+))?）$/iu.exec(message)
    if (http) {
      httpStatus = Number(http[1])
      requestId = http[2]
      message = message.slice(0, http.index).trimEnd()
    }
    const code = /(?:（([\w.-]+)）| \(([\w.-]+)\))$/u.exec(message)
    if (code) {
      errorCode = code[1] ?? code[2]
      if (http || /Request id:\s*[\w.-]+\s*$/iu.test(message.slice(0, code.index))) {
        message = message.slice(0, code.index).trimEnd()
      }
    }
    const trace = /(?:^|\s)Request id:\s*([\w-]+)\.?$/iu.exec(message)
    if (trace) {
      requestId ??= trace[1]
      message = message.slice(0, trace.index).trimEnd()
    }
    message = message.replace(/^视频供应商(?:请求)?失败[：:]\s*/u, '')
  }

  const reference = /\bcontent\[(\d+)\](?!\.video_url)/u.exec(param ?? message)
  return {
    title: tr('视频生成失败'),
    message: message || tr('上游未提供具体错误原因。'),
    raw, errorCode, requestId, param, httpStatus,
    referenceImageNumber: reference ? Number(reference[1]) : undefined,
  }
}
