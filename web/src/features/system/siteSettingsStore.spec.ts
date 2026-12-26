import { defineComponent, nextTick } from 'vue'
import { mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { PublicSystemSettings } from '@/types'
import { setLocale } from '@/i18n'
import FloatingCreationOrb from '@/features/creation-agent/FloatingCreationOrb.vue'
import AgentConversationMenu from '@/features/creation-agent/AgentConversationMenu.vue'
import {
  DEFAULT_ASSISTANT_LOGO,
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

  it.each(['light', 'dark'])('synchronizes floating creation orb and assistant header logo with site_logo changes and error fallback (%s)', async theme => {
    document.documentElement.dataset.appTheme = theme
    siteSettings.loaded = true
    const PopoverStub = defineComponent({
      props: ['visible', 'disabled'],
      template: '<div><slot name="reference" /></div>',
    })
    const orb = mount(FloatingCreationOrb, { props: { open: false } })
    const menu = mount(AgentConversationMenu, {
      props: { conversations: [], deletedConversations: [], currentId: null, disabled: false },
      global: { stubs: { ElPopover: PopoverStub } },
    })
    try {
      // 1. Default state without custom site_logo -> renders /logo.png
      expect(orb.get('.floating-assistant-orb__mascot').attributes('src')).toBe(DEFAULT_ASSISTANT_LOGO)
      expect(orb.get('.floating-assistant-orb__core').classes()).not.toContain('has-custom-logo')
      expect(menu.get('.agent-conversations__mark img').attributes('src')).toBe(DEFAULT_ASSISTANT_LOGO)

      // 2. Admin saves a custom data URL / remote site_logo -> orb & menu update reactively
      const customDataUrl = 'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII='
      siteSettings.data = { ...sampleSettings, site_logo: customDataUrl }
      await nextTick()
      expect(orb.get('.floating-assistant-orb__mascot').attributes('src')).toBe(customDataUrl)
      expect(orb.get('.floating-assistant-orb__mascot').classes()).toContain('is-custom-logo')
      expect(orb.get('.floating-assistant-orb__core').classes()).toContain('has-custom-logo')
      expect(menu.get('.agent-conversations__mark img').attributes('src')).toBe(customDataUrl)
      expect(menu.get('.agent-conversations__mark').classes()).toContain('has-custom-logo')

      // 3. Broken image URL falls back gracefully to default /logo.png, then recovers on new valid logo
      siteSettings.data = { ...sampleSettings, site_logo: 'https://example.com/broken.png' }
      await nextTick()
      await orb.get('.floating-assistant-orb__mascot').trigger('error')
      await nextTick()
      expect(orb.get('.floating-assistant-orb__mascot').attributes('src')).toBe(DEFAULT_ASSISTANT_LOGO)
      expect(orb.get('.floating-assistant-orb__core').classes()).not.toContain('has-custom-logo')

      siteSettings.data = { ...sampleSettings, site_logo: 'https://example.com/recovered.png' }
      await nextTick()
      expect(orb.get('.floating-assistant-orb__mascot').attributes('src')).toBe('https://example.com/recovered.png')

      // 4. Clearing site_logo reverts back to default /logo.png
      siteSettings.data = { ...sampleSettings, site_logo: '' }
      await nextTick()
      expect(orb.get('.floating-assistant-orb__mascot').attributes('src')).toBe(DEFAULT_ASSISTANT_LOGO)
      expect(menu.get('.agent-conversations__mark img').attributes('src')).toBe(DEFAULT_ASSISTANT_LOGO)
    } finally {
      orb.unmount()
      menu.unmount()
      delete document.documentElement.dataset.appTheme
    }
  })
})
