import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { createPinia, setActivePinia } from 'pinia'
import { flushPromises, mount } from '@vue/test-utils'
import { nextTick } from 'vue'
import { parse } from '@vue/compiler-sfc'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { agentApi } from '@/features/creation-agent/api'
import { skillsApi } from '@/features/creation-agent/skillsApi'
import { api } from '@/api'
import AppButton from '@/components/AppButton.vue'
import AssetCreateDialog from '@/components/AssetCreateDialog.vue'
import { appConfirmState, resolveAppConfirm } from '@/shared/confirmDialog'
import { notice } from '@/shared/notice'
import { AssetTypeEnum, type Asset } from '@/types'
import ShortDramaManualPage from './ShortDramaManualPage.vue'
import manualPageSource from './ShortDramaManualPage.vue?raw'

const appThemeCss = readFileSync(resolve(process.cwd(), 'src/app-theme.css'), 'utf8')

const { routeQuery } = vi.hoisted(() => ({ routeQuery: { chapter: '2162' } as Record<string, string> }))

vi.mock('vue-router', () => ({
  useRoute: () => ({ params: { projectId: '9' }, query: routeQuery }),
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), back: vi.fn() }),
}))

vi.mock('@/api', () => ({
  getAuthToken: () => null,
  getActiveTeamId: () => null,
  api: {
    novel: vi.fn(),
    novelMeta: vi.fn(),
    chapters: vi.fn(),
    chaptersPage: vi.fn(),
    assets: vi.fn(),
    asset: vi.fn(),
    assetDeletionImpact: vi.fn(),
    deleteAsset: vi.fn(),
    projectAssetLibrary: vi.fn(),
    reuseAsset: vi.fn(),
    chapter: vi.fn(),
    latestExtraction: vi.fn(),
    extract: vi.fn(),
    updateAsset: vi.fn(),
    generateAsset: vi.fn(),
    generateAssetBatch: vi.fn(),
    activeAssetGenerations: vi.fn(),
    task: vi.fn(),
  },
  sleep: vi.fn(),
  statusLabel: vi.fn(() => ''),
}))

const chapter = {
  id: 2162,
  novel_id: 9,
  number: 1,
  name: '高武开学',
  content: '第一章正文',
  created_at: '2026-08-06T00:00:00.000Z',
  updated_at: '2026-08-06T00:00:00.000Z',
}

function buildInitialAssets(): Asset[] {
  return [
    {
      id: 101,
      novel_id: 9,
      asset_type: AssetTypeEnum.PERSON,
      canonical_name: '吴志豪',
      description: '备考系统扎实的学生',
      source_chapters: [1],
      created_at: '2026-08-06T00:00:00.000Z',
      updated_at: '2026-08-06T00:00:00.000Z',
    },
    {
      id: 102,
      novel_id: 9,
      asset_type: AssetTypeEnum.PERSON,
      canonical_name: '张永',
      description: '侦缉局干员',
      source_chapters: [1],
      created_at: '2026-08-06T00:00:00.000Z',
      updated_at: '2026-08-06T00:00:00.000Z',
    },
    {
      id: 103,
      novel_id: 9,
      asset_type: AssetTypeEnum.PERSON,
      canonical_name: '方平',
      description: '高三（4）班主角',
      source_chapters: [1],
      created_at: '2026-08-06T00:00:00.000Z',
      updated_at: '2026-08-06T00:00:00.000Z',
    },
    {
      id: 104,
      novel_id: 9,
      asset_type: AssetTypeEnum.PERSON,
      canonical_name: '班同学群像',
      description: '课间讨论的同学群像',
      source_chapters: [1],
      created_at: '2026-08-06T00:00:00.000Z',
      updated_at: '2026-08-06T00:00:00.000Z',
    },
    {
      id: 201,
      novel_id: 9,
      asset_type: AssetTypeEnum.SCENE,
      canonical_name: '阳城一中教室',
      description: '高三教室场景',
      source_chapters: [1],
      created_at: '2026-08-06T00:00:00.000Z',
      updated_at: '2026-08-06T00:00:00.000Z',
    },
  ]
}

describe('ShortDramaManualPage batch asset deletion', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.clearAllMocks()
    if (appConfirmState.open) resolveAppConfirm(false)
    delete document.documentElement.dataset.appTheme
    delete routeQuery.asset
    delete routeQuery.variant

    vi.spyOn(skillsApi, 'models').mockResolvedValue({ code: 0, message: '', data: [{ id: 22, name: 'Asset text', model: 'b' }] })
    vi.spyOn(agentApi, 'capabilities').mockResolvedValue({ data: { models: [{ id: 22, name: 'Asset text', model: 'b' }] } } as never)
    vi.mocked(api.novelMeta).mockResolvedValue({
      code: 0,
      message: 'ok',
      data: {
        id: 9,
        name: '全球高武',
        author: 'Agent 创建',
        description: 'Agent 模式 · 9:16 · 720p · 写实通用',
        content_length: 0,
        created_at: '2026-08-06T00:00:00.000Z',
        updated_at: '2026-08-06T00:00:00.000Z',
      },
    })
    vi.mocked(api.chapter).mockResolvedValue({ code: 0, message: 'ok', data: chapter })
    vi.mocked(api.chapters).mockResolvedValue({
      code: 0,
      message: 'ok',
      data: { items: [chapter], pagination: { total: 1, page: 1, page_size: 30, pages: 1 } },
    })
    vi.mocked(api.latestExtraction).mockResolvedValue({ code: 0, message: 'ok', data: null })
    vi.mocked(api.activeAssetGenerations).mockResolvedValue({ code: 0, message: 'ok', data: [] })
    vi.mocked(api.assets).mockResolvedValue({
      code: 0,
      message: 'ok',
      data: {
        items: buildInitialAssets(),
        pagination: { total: 5, page: 1, page_size: 100, pages: 1 },
      },
    })
    vi.mocked(api.assetDeletionImpact).mockResolvedValue({ code: 0, message: 'ok', data: [] })
    vi.mocked(api.deleteAsset).mockResolvedValue({ code: 0, message: 'ok', data: null })
  })

  it.each(['light', 'dark'] as const)(
    'supports low-footprint batch selection, shift-range, confirm cancel, and confirmed deletion in %s theme',
    async (theme) => {
      document.documentElement.dataset.appTheme = theme
      const successSpy = vi.spyOn(notice, 'success')

      const wrapper = mount(ShortDramaManualPage, {
        global: {
          components: { AppButton },
          stubs: {
            CreationAgentPanel: true,
            AssetCreateDialog: {
              name: 'AssetCreateDialog',
              props: ['open', 'asset'],
              template: '<div class="asset-create-dialog-stub" />',
            },
            AssetBatchGenerateDialog: true,
          },
        },
      })

      try {
        await flushPromises()

        // Default state keeps cards clean without checkboxes and keeps batch entry inside search bar
        expect(wrapper.findAll('.asset-batch-check')).toHaveLength(0)
        const toggleButton = wrapper.get('.asset-search-bar .asset-batch-toggle')
        expect(toggleButton.text()).toContain('批量删除')
        expect(wrapper.findAll('.asset-card')[0]!.attributes('draggable')).toBe('true')

        const rightPanel = wrapper.findComponent(AssetCreateDialog)
        expect(rightPanel.props('asset')?.id).toBe(101)

        // Enter batch-select mode
        await toggleButton.trigger('click')
        await nextTick()
        expect(wrapper.get('.asset-search-bar').classes()).toContain('is-batch-mode')
        expect(wrapper.findAll('.asset-batch-check')).toHaveLength(4)
        expect(wrapper.findAll('.asset-card-actions')).toHaveLength(0)
        expect(wrapper.findAll('.asset-card')[0]!.attributes('draggable')).toBe('false')

        const confirmBtn = () => wrapper.get('.asset-batch-delete-confirm')
        expect(confirmBtn().attributes('disabled')).toBeDefined()
        expect(wrapper.get('.asset-batch-count').text()).toContain('已选择 0 项')

        // Clicking a card in batch mode toggles selection instead of switching the right split pane
        const cards = wrapper.findAll('.asset-card')
        await cards[0]!.get('.asset-card-open').trigger('click')
        await nextTick()
        expect(rightPanel.props('asset')?.id).toBe(101)
        expect(cards[0]!.classes()).toContain('is-batch-checked')
        expect(cards[0]!.get('.asset-batch-check').attributes('aria-checked')).toBe('true')

        // Shift + Click selects contiguous range (101..103 -> 吴志豪, 张永, 方平; unselect 方平 afterwards)
        await cards[2]!.get('.asset-card-open').trigger('click', { shiftKey: true })
        await nextTick()
        expect(wrapper.get('.asset-batch-count').text()).toContain('已选择 3 项')
        expect(rightPanel.props('asset')?.id).toBe(101)

        await cards[2]!.get('.asset-batch-check').trigger('click')
        await nextTick()
        expect(wrapper.get('.asset-batch-count').text()).toContain('已选择 2 项')

        // Trigger batch delete -> cancel confirmation keeps selection intact
        vi.mocked(api.assetDeletionImpact).mockResolvedValueOnce({
          code: 0,
          message: 'ok',
          data: [{ chapter_number: 1, sequence: 2 }],
        })
        const firstAttempt = confirmBtn().trigger('click')
        await flushPromises()
        expect(appConfirmState.open).toBe(true)
        expect(appConfirmState.title).toContain('永久删除选中的 2 项资产？')
        expect(appConfirmState.details).toEqual(['第 1 集 · 分镜 2'])

        // Pressing Escape while confirmation modal is open must not discard batch selection
        window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
        resolveAppConfirm(false)
        await firstAttempt
        await flushPromises()
        expect(api.deleteAsset).not.toHaveBeenCalled()
        expect(wrapper.get('.asset-search-bar').classes()).toContain('is-batch-mode')
        expect(wrapper.get('.asset-batch-count').text()).toContain('已选择 2 项')

        // Confirm deletion -> deletes 101 & 102 sequentially, updates right split-pane to remaining asset 103
        const secondAttempt = confirmBtn().trigger('click')
        await flushPromises()
        expect(appConfirmState.open).toBe(true)
        resolveAppConfirm(true)
        await secondAttempt
        await flushPromises()

        expect(vi.mocked(api.deleteAsset).mock.calls.map(call => call[0])).toEqual([101, 102])
        expect(wrapper.findAll('.asset-card')).toHaveLength(2)
        expect(wrapper.text()).not.toContain('吴志豪')
        expect(wrapper.text()).not.toContain('张永')
        expect(wrapper.text()).toContain('方平')
        expect(wrapper.get('.asset-search-bar').classes()).not.toContain('is-batch-mode')
        expect(rightPanel.props('asset')?.id).toBe(103)
        expect(successSpy).toHaveBeenCalledWith('已删除 2 项角色')
      } finally {
        wrapper.unmount()
        delete document.documentElement.dataset.appTheme
      }
    },
  )

  it('supports filtered select-all, partial failure recovery, Escape exit, and tab-switch cleanup', async () => {
    const errorSpy = vi.spyOn(notice, 'error')
    vi.mocked(api.deleteAsset)
      .mockResolvedValueOnce({ code: 0, message: 'ok', data: null })
      .mockRejectedValueOnce(new Error('网络中断'))

    const wrapper = mount(ShortDramaManualPage, {
      global: {
        components: { AppButton },
        stubs: {
          CreationAgentPanel: true,
          AssetCreateDialog: true,
          AssetBatchGenerateDialog: true,
        },
      },
    })

    try {
      await flushPromises()
      await wrapper.get('.asset-batch-toggle').trigger('click')

      // Filter by "群像" and click 全选 -> only matching card (104) is selected
      const searchInput = wrapper.get('.asset-search-bar__input')
      await searchInput.setValue('群像')
      await nextTick()
      expect(wrapper.findAll('.asset-card')).toHaveLength(1)

      const selectAllBtn = () => wrapper.findAll('.asset-batch-actions button').find(
        btn => btn.text() === '全选' || btn.text() === '取消全选',
      )!
      await selectAllBtn().trigger('click')
      expect(wrapper.get('.asset-batch-count').text()).toContain('已选择 1 项')
      expect(selectAllBtn().text()).toBe('取消全选')

      // Clear search -> selection (104) is preserved, add 101 -> total 2 selected
      await searchInput.setValue('')
      await nextTick()
      await wrapper.findAll('.asset-card')[0]!.get('.asset-batch-check').trigger('click')
      expect(wrapper.get('.asset-batch-count').text()).toContain('已选择 2 项')

      // Partial failure: first succeeds (101), second fails (104) -> 101 removed, 104 remains selected in batch mode
      const attempt = wrapper.get('.asset-batch-delete-confirm').trigger('click')
      await flushPromises()
      resolveAppConfirm(true)
      await attempt
      await flushPromises()

      expect(wrapper.findAll('.asset-card')).toHaveLength(3)
      expect(wrapper.text()).not.toContain('吴志豪')
      expect(wrapper.text()).toContain('班同学群像')
      expect(wrapper.get('.asset-search-bar').classes()).toContain('is-batch-mode')
      expect(wrapper.get('.asset-batch-count').text()).toContain('已选择 1 项')
      expect(errorSpy).toHaveBeenCalledWith('已删除 1 项，剩余资产删除失败：网络中断')

      // Escape exits batch mode when search query is empty
      window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
      await nextTick()
      expect(wrapper.get('.asset-search-bar').classes()).not.toContain('is-batch-mode')

      // Re-enter batch mode, select one, switch tab -> exits batch mode cleanly
      await wrapper.get('.asset-batch-toggle').trigger('click')
      await wrapper.findAll('.asset-card')[0]!.get('.asset-batch-check').trigger('click')
      expect(wrapper.get('.asset-batch-count').text()).toContain('已选择 1 项')

      const sceneTab = wrapper.findAll('.asset-toolbar nav button').find(btn => btn.text().includes('场景'))!
      await sceneTab.trigger('click')
      await nextTick()
      expect(wrapper.get('.asset-search-bar').classes()).not.toContain('is-batch-mode')
      expect(wrapper.findAll('.asset-batch-check')).toHaveLength(0)
    } finally {
      wrapper.unmount()
    }
  })

  it('uses theme tokens for both light and dark batch-selection styles', () => {
    const styles = parse(manualPageSource).descriptor.styles.map(block => block.content).join('\n')
    expect(styles).toContain('.asset-card.is-batch-checked')
    expect(styles).toContain('var(--creation-danger)')
    expect(appThemeCss).toContain(":root[data-app-theme='dark'] .manual-page .asset-card.is-batch-checked")
    expect(appThemeCss).toContain(":root[data-app-theme='dark'] .manual-page .asset-search-bar .app-button--danger")
  })
})
