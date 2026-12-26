import { computed, reactive, ref, watch } from 'vue'
import { API_BASE } from '@/api'
import type { PublicSystemSettings } from '@/types'

export const SITE_SETTINGS_CACHE_KEY = 'novelvids_public_site_settings'
export const DEFAULT_ASSISTANT_LOGO = '/logo.png'

export function readCachedSiteSettings(): PublicSystemSettings | null {
  if (typeof localStorage === 'undefined') return null
  try {
    const raw = localStorage.getItem(SITE_SETTINGS_CACHE_KEY)
    if (!raw) return null
    const parsed = JSON.parse(raw)
    if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
      return parsed as PublicSystemSettings
    }
  } catch {
    // Ignore invalid or inaccessible storage
  }
  return null
}

function writeCachedSiteSettings(data: PublicSystemSettings) {
  if (typeof localStorage === 'undefined') return
  try {
    localStorage.setItem(SITE_SETTINGS_CACHE_KEY, JSON.stringify(data))
  } catch {
    // Fallback if site_logo is a large data URL that exceeds storage quota
    try {
      const { site_logo: _ignored, ...compact } = data
      localStorage.setItem(SITE_SETTINGS_CACHE_KEY, JSON.stringify(compact))
    } catch {
      // Ignore storage quota or privacy-mode errors
    }
  }
}

const initialCachedSettings = readCachedSiteSettings()

export const siteSettings = reactive<{
  loaded: boolean
  data: PublicSystemSettings | null
}>({
  loaded: false,
  data: initialCachedSettings,
})

let inflight: Promise<void> | null = null

export function applySiteBrandingToDocument(data: PublicSystemSettings | null) {
  if (!data || typeof document === 'undefined') return
  const customTitle = data.page_title?.trim() || ''
  if (customTitle) {
    document.title = customTitle
    document.documentElement.dataset.customPageTitle = customTitle
  } else {
    delete document.documentElement.dataset.customPageTitle
  }
  const iconHref = data.site_logo?.trim() || '/favicon.ico'
  let iconLink = document.querySelector<HTMLLinkElement>('link[rel="icon"]')
  if (!iconLink) {
    iconLink = document.createElement('link')
    iconLink.rel = 'icon'
    document.head.appendChild(iconLink)
  }
  iconLink.href = iconHref
}

if (initialCachedSettings) {
  applySiteBrandingToDocument(initialCachedSettings)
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
        writeCachedSiteSettings(payload.data)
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

export function useAssistantBranding(defaultLogo = DEFAULT_ASSISTANT_LOGO) {
  const customLogo = computed(() => siteSettings.data?.site_logo?.trim() || '')
  const customLogoFailed = ref(false)
  watch(customLogo, () => {
    customLogoFailed.value = false
  })
  const hasCustomLogo = computed(() => Boolean(customLogo.value && !customLogoFailed.value))
  const assistantLogoUrl = computed(() => (hasCustomLogo.value ? customLogo.value : defaultLogo))
  function handleLogoError() {
    if (customLogo.value) customLogoFailed.value = true
  }
  return {
    hasCustomLogo,
    assistantLogoUrl,
    handleLogoError,
  }
}
