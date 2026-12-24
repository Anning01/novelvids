import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { PublicSystemSettings } from '@/types'
import { setLocale } from '@/i18n'
import {
  SITE_SETTINGS_CACHE_KEY,
  applySiteBrandingToDocument,
  readCachedSiteSettings,
  refreshPublicSiteSettings,
  siteSettings,
} from './siteSettingsStore'

const sampleSettings = {
  site_name: '星河短剧',
  site_short_name: '星河',
  site_subtitle: 'STAR STUDIO',
  page_title: '星河短剧 | 创作平台',
  site_logo: 'https://example.com/star-logo.png',
} as PublicSystemSettings

describe('siteSettingsStore', () => {
  beforeEach(() => {
    localStorage.clear()
    siteSettings.loaded = false
    siteSettings.data = null
    document.title = ''
    delete document.documentElement.dataset.customPageTitle
    document.head.innerHTML = '<link rel="icon" href="/favicon.ico" />'
  })

  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('persists fetched public settings to localStorage and applies document branding', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({
      ok: true,
      json: async () => ({ code: 0, data: sampleSettings }),
    }))

    const result = await refreshPublicSiteSettings(true)
    expect(result).toEqual(sampleSettings)
    expect(siteSettings.loaded).toBe(true)
    expect(readCachedSiteSettings()).toEqual(sampleSettings)
    expect(document.title).toBe('星河短剧 | 创作平台')
    expect(document.documentElement.dataset.customPageTitle).toBe('星河短剧 | 创作平台')
    expect(document.querySelector<HTMLLinkElement>('link[rel="icon"]')?.getAttribute('href')).toBe('https://example.com/star-logo.png')
  })

  it('preserves custom page_title when setLocale runs and restores default favicon when logo is cleared', () => {
    applySiteBrandingToDocument(sampleSettings)
    setLocale('zh')
    expect(document.title).toBe('星河短剧 | 创作平台')
    setLocale('en')
    expect(document.title).toBe('星河短剧 | 创作平台')

    applySiteBrandingToDocument({ ...sampleSettings, page_title: '', site_logo: '' })
    expect(document.documentElement.dataset.customPageTitle).toBeUndefined()
    expect(document.querySelector<HTMLLinkElement>('link[rel="icon"]')?.getAttribute('href')).toBe('/favicon.ico')
    setLocale('zh')
    expect(document.title).toBe('猫影短剧 | Cat Shadow Studio')
  })

  it('hydrates cached branding synchronously when the module is loaded', async () => {
    localStorage.setItem(SITE_SETTINGS_CACHE_KEY, JSON.stringify(sampleSettings))
    vi.resetModules()
    const fresh = await import('./siteSettingsStore')
    expect(fresh.siteSettings.data).toEqual(sampleSettings)
    expect(fresh.siteSettings.loaded).toBe(false)
    expect(document.title).toBe('星河短剧 | 创作平台')
    expect(document.querySelector<HTMLLinkElement>('link[rel="icon"]')?.getAttribute('href')).toBe('https://example.com/star-logo.png')
  })
})
