import { reactive } from 'vue'
import { API_BASE } from '@/api'
import type { PublicSystemSettings } from '@/types'

export const siteSettings = reactive<{
  loaded: boolean
  data: PublicSystemSettings | null
}>({
  loaded: false,
  data: null,
})

let inflight: Promise<void> | null = null

export function applySiteBrandingToDocument(data: PublicSystemSettings | null) {
  if (!data || typeof document === 'undefined') return
  if (data.page_title?.trim()) {
    document.title = data.page_title.trim()
  }
  if (data.site_logo?.trim()) {
    let iconLink = document.querySelector<HTMLLinkElement>('link[rel="icon"]')
    if (!iconLink) {
      iconLink = document.createElement('link')
      iconLink.rel = 'icon'
      document.head.appendChild(iconLink)
    }
    iconLink.href = data.site_logo.trim()
  }
}

export async function refreshPublicSiteSettings(force = false): Promise<PublicSystemSettings | null> {
  if (siteSettings.loaded && !force) return siteSettings.data
  if (inflight && !force) {
    await inflight
    return siteSettings.data
  }
  if (typeof fetch !== 'function') return null
  inflight = (async () => {
    try {
      const resp = await fetch(`${API_BASE}/system-settings/public`, { cache: 'no-store' })
      if (!resp.ok) return
      const payload = (await resp.json()) as { code?: number; data?: PublicSystemSettings }
      if (payload?.code === 0 && payload.data) {
        siteSettings.data = payload.data
        siteSettings.loaded = true
        applySiteBrandingToDocument(payload.data)
      }
    } catch {
      // Silently ignore during unit tests or offline boot
    } finally {
      inflight = null
    }
  })()
  await inflight
  return siteSettings.data
}
