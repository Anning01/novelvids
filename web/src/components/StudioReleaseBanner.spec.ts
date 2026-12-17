import { mount, flushPromises } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import { createPinia } from 'pinia'
import { useAuthStore } from '@/features/auth/authStore'
import { setLocale } from '@/i18n'
import StudioReleaseBanner from './StudioReleaseBanner.vue'

afterEach(() => { vi.unstubAllGlobals(); vi.unstubAllEnvs(); localStorage.clear() })
async function render(admin: boolean, build = 'old', required: string[] = []) {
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
it.each([true,false])('distinguishes deployment owner and member, admin=%s', async admin => {
  const w = await render(admin, 'old', ['pixel_tier_images'])
  expect(w.text().includes('升级工作台') && w.find('button').exists()).toBe(admin)
  expect(w.text().includes('请联系部署管理员')).toBe(!admin)
  expect(w.text()).not.toContain('刷新页面')
  w.unmount()
})
it('only offers a manual refresh after frontend replacement and honors a draft guard', async () => {
  const guard = vi.fn((e: Event) => e.preventDefault())
  window.addEventListener('studio-before-refresh', guard)
  const w = await render(false,'new')
  expect(guard).not.toHaveBeenCalled()
  await w.get('button').trigger('click')
  expect(w.text()).toContain('分镜修改尚未保存')
  window.removeEventListener('studio-before-refresh', guard)
  w.unmount()
})
it.each([true, false])('reopens a dismissed optional release after reload, admin=%s', async admin => {
  const first = await render(admin)
  await first.get('button[aria-expanded="true"]').trigger('click')
  expect(first.text()).not.toContain('支持新模型')
  expect(localStorage.getItem('studio-release-dismissed')).toBe('1.2.0')
  first.unmount()

  const reopened = await render(admin)
  const toggle = reopened.get('button[aria-expanded="false"]')
  expect(toggle.text()).toContain('查看工作台更新')
  await toggle.trigger('click')
  expect(toggle.attributes('aria-expanded')).toBe('true')
  expect(reopened.text()).toContain('支持新模型')
  expect(reopened.text().includes('升级工作台')).toBe(admin)
  expect(reopened.text().includes('请联系部署管理员')).toBe(!admin)
  expect(localStorage.getItem('studio-release-dismissed')).toBeNull()
  reopened.unmount()
})

it('shows a new optional release even when the previous version was dismissed', async () => {
  localStorage.setItem('studio-release-dismissed', '1.1.1')
  const w = await render(false)
  expect(w.text()).toContain('支持新模型')
  w.unmount()
})

it('never renders upgrade banner when installed version equals or exceeds latest version', async () => {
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

it('never renders upgrade banner in local source/Git runtime mode', async () => {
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
