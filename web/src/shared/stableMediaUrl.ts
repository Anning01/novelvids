import { computed, ref, watch, type ComputedRef } from 'vue'

const VOLATILE_SIGN_PARAMS = new Set([
  'ossaccesskeyid',
  'expires',
  'signature',
  'security-token',
  'x-oss-process',
  'x-oss-security-token',
  'x-oss-date',
  'x-oss-expires',
  'x-oss-signature',
  'x-oss-signature-version',
  'x-oss-credential',
  'x-amz-algorithm',
  'x-amz-credential',
  'x-amz-date',
  'x-amz-expires',
  'x-amz-signedheaders',
  'x-amz-signature',
  'x-amz-security-token',
])

/**
 * 提取媒体地址的稳定资源标识（剥离 OSS / S3 动态预签名参数，保留真实对象路径与业务查询参数）。
 */
export function canonicalMediaIdentity(rawUrl: string | null | undefined): string {
  const trimmed = (rawUrl || '').trim()
  if (!trimmed || trimmed.startsWith('blob:') || trimmed.startsWith('data:')) {
    return trimmed
  }
  const qIndex = trimmed.indexOf('?')
  if (qIndex < 0) return trimmed

  const base = trimmed.slice(0, qIndex)
  const hashIndex = trimmed.indexOf('#', qIndex)
  const queryPart = hashIndex >= 0 ? trimmed.slice(qIndex + 1, hashIndex) : trimmed.slice(qIndex + 1)
  const params = new URLSearchParams(queryPart)
  const kept: Array<[string, string]> = []
  for (const [k, v] of params.entries()) {
    if (!VOLATILE_SIGN_PARAMS.has(k.toLowerCase())) {
      kept.push([k, v])
    }
  }
  if (!kept.length) return base
  kept.sort((a, b) => a[0].localeCompare(b[0]) || a[1].localeCompare(b[1]))
  const normalized = new URLSearchParams(kept).toString()
  return `${base}?${normalized}`
}

/**
 * 当轮询返回同一媒体文件的新预签名 URL 时，保持返回首次锁定的有效 URL，
 * 避免 `<video>` / `<img>` 因 `src` 字符串变化而中断播放并从 0:00 循环重播。
 */
export function useStableMediaUrl(getter: () => string | null | undefined): ComputedRef<string> {
  const lockedUrl = ref('')
  const lockedIdentity = ref('')

  watch(
    getter,
    nextRaw => {
      const next = (nextRaw || '').trim()
      if (!next) {
        lockedUrl.value = ''
        lockedIdentity.value = ''
        return
      }
      const nextId = canonicalMediaIdentity(next)
      if (!lockedUrl.value || nextId !== lockedIdentity.value) {
        lockedUrl.value = next
        lockedIdentity.value = nextId
      }
    },
    { immediate: true },
  )

  return computed(() => lockedUrl.value)
}
