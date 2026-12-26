import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import AppButton from '@/components/AppButton.vue'
import AppSelect from '@/components/AppSelect.vue'
import { api, request } from '@/api'
import { useAuthStore } from '@/features/auth/authStore'
import { catalogApi } from '@/features/resource-library/catalog'
import { appConfirmState, resolveAppConfirm } from '@/shared/confirmDialog'
import { AssetTypeEnum, type Asset, type Chapter } from '@/types'
import VideosPage from './VideosPage.vue'

vi.mock('@/api', async original => ({
  ...await original<typeof import('@/api')>(),
  request: vi.fn(),
  api: {
    ...(await original<typeof import('@/api')>()).api,
    assetDeletionImpact: vi.fn(),
    deleteAsset: vi.fn(),
  },
}))

vi.mock('@/features/resource-library/catalog', () => ({
  catalogApi: {
    projects: vi.fn(),
    publish: vi.fn(),
  },
}))

const mockChapters: Chapter[] = [
  {
    id: 11,
    novel_id: 2,
    number: 1,
    name: '高武开学',
    content: '',
    created_at: '2026-10-01T00:00:00Z',
    updated_at: '2026-10-01T00:00:00Z',
  },
  {
    id: 12,
    novel_id: 2,
    number: 2,
    name: '侦缉局任务',
    content: '',
    created_at: '2026-10-02T00:00:00Z',
    updated_at: '2026-10-02T00:00:00Z',
  },
]

function buildMockAssets(): Asset[] {
  return [
    {
      id: 301,
      novel_id: 2,
      asset_type: AssetTypeEnum.PERSON,
      canonical_name: '方平',
      aliases: ['方老板'],
      description: '阳城一中高三（4）班学生。',
      main_image: '/media/assets/fangping.png',
      main_image_thumbnail: '/media/assets/fangping-thumb.webp',
      source_chapters: [1, 2],
      variants: [
        {
          id: 901,
          asset_id: 301,
          name: '作战服形态',
          description: '身穿黑色武者作战服。',
          images: ['/media/assets/fangping-combat.png'],
          image_thumbnails: ['/media/assets/fangping-combat-thumb.webp'],
          created_at: '2026-10-02T00:00:00Z',
          updated_at: '2026-10-02T00:00:00Z',
        },
      ],
      created_at: '2026-10-01T00:00:00Z',
      updated_at: '2026-10-02T00:00:00Z',
    },
    {
      id: 302,
      novel_id: 2,
      asset_type: AssetTypeEnum.PERSON,
      canonical_name: '谭振平',
      description: '侦缉局小队长，未生成图片。',
      source_chapters: [2],
      variants: [],
      created_at: '2026-10-02T00:00:00Z',
      updated_at: '2026-10-03T00:00:00Z',
    },
    {
      id: 303,
      novel_id: 2,
      asset_type: AssetTypeEnum.PERSON,
      canonical_name: '旁白路人群像',
      description: '跨集通用背景路人。',
      source_chapters: [],
      variants: [],
      created_at: '2026-10-01T00:00:00Z',
      updated_at: '2026-10-01T00:00:00Z',
    },
  ]
}

describe('VideosPage hierarchical project assets & filtering', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.clearAllMocks()
    if (appConfirmState.open) resolveAppConfirm(false)

    vi.mocked(catalogApi.projects).mockResolvedValue({
      data: {
        items: [
          {
            id: 99,
            name: '单次测试片段',
            author: '片段创作',
            workflow_kind: 'script',
            chapter_count: 0,
            asset_count: 0,
            character_count: 0,
            scene_count: 0,
            prop_count: 0,
            created_at: '2026-10-05T00:00:00Z',
            updated_at: '2026-10-05T00:00:00Z',
          },
          {
            id: 1,
            name: '空白草稿项目',
            workflow_kind: 'script',
            chapter_count: 1,
            asset_count: 0,
            character_count: 0,
            scene_count: 0,
            prop_count: 0,
            created_at: '2026-10-04T00:00:00Z',
            updated_at: '2026-10-04T00:00:00Z',
          },
          {
            id: 2,
            name: '《全球高武》1-74',
            workflow_kind: 'script',
            chapter_count: 2,
            asset_count: 5,
            character_count: 3,
            scene_count: 1,
            prop_count: 1,
            created_at: '2026-10-01T00:00:00Z',
            updated_at: '2026-10-03T00:00:00Z',
          },
        ],
      },
    } as never)

    vi.mocked(request).mockImplementation((async (url: string) => {
      if (url.startsWith('/chapter?')) {
        return {
          data: {
            items: url.includes('novel_id=2') ? mockChapters : [],
            pagination: { page: 1, pages: 1, total: 2, page_size: 100 },
          },
        }
      }
      if (url.startsWith('/asset?')) {
        return {
          data: {
            items: url.includes('novel_id=2') ? buildMockAssets() : [],
            pagination: { page: 1, pages: 1, total: 3, page_size: 100 },
          },
        }
      }
      return { data: { items: [], pagination: { page: 1, pages: 1, total: 0, page_size: 100 } } }
    }) as never)

    vi.mocked(api.assetDeletionImpact).mockResolvedValue({ code: 0, message: 'ok', data: [] })
    vi.mocked(api.deleteAsset).mockResolvedValue({ code: 0, message: 'ok', data: null })
  })

  afterEach(() => {
    document.body.innerHTML = ''
    document.documentElement.removeAttribute('data-app-theme')
  })

  it.each(['light', 'dark'] as const)(
    'auto-selects populated project, renders episode hierarchy & variant switching, and filters cleanly (%s)',
    async (theme) => {
      document.documentElement.dataset.appTheme = theme
      const pinia = createPinia()
      setActivePinia(pinia)
      useAuthStore().enabled = false
      const wrapper = mount(VideosPage, {
        attachTo: document.body,
        global: {
          plugins: [pinia],
          components: { AppButton },
          stubs: {
            RouterLink: { props: ['to'], template: '<a :href="to"><slot /></a>' },
          },
        },
      })

      try {
        await flushPromises()

        // Smart initial project selection skips 0-asset clip/draft and lands on 《全球高武》1-74
        const projectSelect = wrapper.findComponent(AppSelect)
        expect(projectSelect.props('ariaLabel')).toBe('项目')
        expect(projectSelect.props('searchable')).toBe(true)
        expect(projectSelect.props('modelValue')).toBe('2')

        // Filter chip "仅看有资产" hides empty draft project from project options
        expect(projectSelect.props('options')).toHaveLength(2)
        await wrapper.get('.asset-project-chip').trigger('click')
        expect(projectSelect.props('options')).toHaveLength(1)

        // When "全部" is selected, all assets render directly in one unified grid without splitting by episode
        expect(wrapper.findAll('.episode-group')).toHaveLength(0)
        const allCards = wrapper.findAll('.project-asset-card')
        expect(allCards).toHaveLength(3)
        expect(wrapper.text()).toContain('方平')
        expect(wrapper.text()).toContain('谭振平')
        expect(wrapper.text()).toContain('旁白路人群像')

        // Variant sub-level hierarchy switches image & description right on the card
        const fangPingCard = allCards[0]!
        expect(fangPingCard.get('img').attributes('src')).toBe('/media/assets/fangping-thumb.webp')
        const variantButtons = fangPingCard.findAll('.project-asset-variants button')
        expect(variantButtons.map(b => b.text())).toEqual(['主形象', '作战服形态'])
        await variantButtons[1]!.trigger('click')
        expect(fangPingCard.get('img').attributes('src')).toBe('/media/assets/fangping-combat-thumb.webp')
        expect(fangPingCard.text()).toContain('身穿黑色武者作战服。')

        // Clicking image opens full preview dialog with variant switching
        await fangPingCard.get('.project-asset-card__media').trigger('click')
        await flushPromises()
        const dialog = document.body.querySelector('.asset-preview-dialog')
        expect(dialog).toBeTruthy()
        expect(dialog!.textContent).toContain('方老板')
        window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
        await flushPromises()
        expect(document.body.querySelector('.asset-preview-dialog')).toBeNull()

        // Selecting Episode 2 pill shows ALL assets appearing in Ep 2 (both recurring 方平 & debut 谭振平)
        const ep2Pill = wrapper.findAll('.episode-pill').find(btn => btn.text().includes('第 2 集'))!
        await ep2Pill.trigger('click')
        await flushPromises()
        const ep2Cards = wrapper.findAll('.project-asset-card')
        expect(ep2Cards).toHaveLength(2)
        expect(wrapper.text()).toContain('方平')
        expect(wrapper.text()).toContain('谭振平')
        expect(wrapper.text()).not.toContain('旁白路人群像')

        // Batch delete inside Project Assets
        await wrapper.get('.project-batch-toggle').trigger('click')
        await wrapper.findAll('.project-asset-check')[1]!.trigger('click')
        expect(wrapper.get('.project-batch-count').text()).toContain('已选择 1 项')

        const deletePromise = wrapper.get('.project-batch-confirm').trigger('click')
        await flushPromises()
        expect(appConfirmState.open).toBe(true)
        resolveAppConfirm(true)
        await deletePromise
        await flushPromises()

        expect(api.deleteAsset).toHaveBeenCalledWith(302)
        expect(wrapper.findAll('.project-asset-card')).toHaveLength(1)
        expect(wrapper.text()).not.toContain('谭振平')
      } finally {
        wrapper.unmount()
      }
    },
  )
})
