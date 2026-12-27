import { mount, flushPromises } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import { createPinia } from 'pinia'
import { useAuthStore } from '@/features/auth/authStore'
import { siteSettings } from '@/features/system/siteSettingsStore'
import { setLocale } from '@/i18n'
import StudioReleaseBanner from './StudioReleaseBanner.vue'

afterEach(() => {
  vi.unstubAllGlobals()
  vi.unstubAllEnvs()
  localStorage.clear()
  siteSettings.data = null
  siteSettings.loaded = false
})

async function render(admin: boolean, build = 'old', required: string[] = [], bannerEnabled = true) {
  siteSettings.data = { release_banner_enabled: bannerEnabled } as never
  vi.stubEnv('VITE_STUDIO_BUILD', 'old')
  vi.stubGlobal('fetch', vi.fn(async(url: string) => ({json: async () => url.includes('studio-build') ? {build} :
    {data: {installed:'1.1.0', latest:{version:'1.2.0', required, online:true, summary:'支持新模型'}, updater:{phase:'idle'}}}})))
  const pinia = createPinia()
  useAuthStore(pinia).$patch({user:{is_super_admin:admin}})
  setLocale('zh')
  const wrapper = mount(StudioReleaseBanner, {global:{plugins:[pinia]}})
  await flushPromises()
  return wrapper
}

it('stays hidden by default when release_banner_enabled is off (even with required minimum features)', async () => {
  const w = await render(false, 'old', ['pixel_tier_images'], false)
  expect(w.find('.studio-release').exists()).toBe(false)
  w.unmount()
})

it.each([true,false])('distinguishes deployment owner and member when enabled, admin=%s', async admin => {
  const w = await render(admin, 'old', ['pixel_tier_images'], true)
  expect(w.findAll('button').some(btn => btn.text() === '升级工作台')).toBe(admin)
  expect(w.text().includes('提醒设置')).toBe(admin)
  expect(w.text().includes('请联系部署管理员')).toBe(!admin)
  expect(w.text()).not.toContain('刷新页面')
  w.unmount()
})

it('only offers a manual refresh after frontend replacement and honors a draft guard', async () => {
  const guard = vi.fn((e: Event) => e.preventDefault())
  window.addEventListener('studio-before-refresh', guard)
  const w = await render(false, 'new', [], false)
  expect(guard).not.toHaveBeenCalled()
  await w.get('button').trigger('click')
  expect(w.text()).toContain('分镜修改尚未保存')
  window.removeEventListener('studio-before-refresh', guard)
  w.unmount()
})

it.each([true, false])('completely hides a dismissed release banner across reloads, admin=%s', async admin => {
  const first = await render(admin)
  expect(first.find('.studio-release').exists()).toBe(true)
  await first.get('[data-test="dismiss-release-banner"]').trigger('click')
  expect(first.find('.studio-release').exists()).toBe(false)
  expect(localStorage.getItem('studio-release-dismissed')).toBe('1.2.0')
  first.unmount()

  const reloaded = await render(admin)
  expect(reloaded.find('.studio-release').exists()).toBe(false)
  reloaded.unmount()
})

it('shows a new optional release even when the previous version was dismissed', async () => {
  localStorage.setItem('studio-release-dismissed', '1.1.1')
  const w = await render(false)
  expect(w.text()).toContain('支持新模型')
  w.unmount()
})

it('never renders upgrade banner when installed version equals or exceeds latest version', async () => {
  siteSettings.data = { release_banner_enabled: true } as never
  vi.stubEnv('VITE_STUDIO_BUILD', 'old')
  vi.stubGlobal('fetch', vi.fn(async (url: string) => ({
    json: async () => url.includes('studio-build')
      ? { build: 'old' }
      : { data: { installed: '2.2.0', has_update: false, latest: { version: '2.2.0', required: [], online: true, summary: '工作台 2.2.0', summary_en: 'Studio 2.2.0' }, updater: null } },
  })))
  const pinia = createPinia()
  useAuthStore(pinia).$patch({ user: { is_super_admin: true } })
  setLocale('zh')
  const w = mount(StudioReleaseBanner, { global: { plugins: [pinia] } })
  await flushPromises()
  expect(w.find('.studio-release').exists()).toBe(false)
  w.unmount()
})

it('never renders upgrade banner in local source/Git runtime mode even when banner switch is on', async () => {
  siteSettings.data = { release_banner_enabled: true } as never
  vi.stubEnv('VITE_STUDIO_BUILD', 'old')
  vi.stubGlobal('fetch', vi.fn(async (url: string) => ({
    json: async () => url.includes('studio-build')
      ? { build: 'old' }
      : {
          data: {
            installed: '3.0.0',
            has_update: true,
            runtime: { mode: 'source', branch: 'develop', commit: '185aefd7' },
            latest: { version: '3.2.0', required: ['pixel_tier_images'], online: true, summary: '工作台 3.2.0', summary_en: 'Studio 3.2.0' },
            updater: null,
          },
        },
  })))
  const pinia = createPinia()
  useAuthStore(pinia).$patch({ user: { is_super_admin: true } })
  setLocale('zh')
  const w = mount(StudioReleaseBanner, { global: { plugins: [pinia] } })
  await flushPromises()
  expect(w.find('.studio-release').exists()).toBe(false)
  w.unmount()
})
