import { createPinia, setActivePinia } from 'pinia'
import { flushPromises, mount } from '@vue/test-utils'
import { nextTick } from 'vue'
import { parse } from '@vue/compiler-sfc'
import { beforeEach, expect, it, vi } from 'vitest'
import { agentApi } from '@/features/creation-agent/api'
import { skillsApi } from '@/features/creation-agent/skillsApi'
import { api } from '@/api'
import AppButton from '@/components/AppButton.vue'
import AssetBatchGenerateDialog from '@/components/AssetBatchGenerateDialog.vue'
import AssetCreateDialog from '@/components/AssetCreateDialog.vue'
import { AssetTypeEnum, TaskStatusEnum, type Asset } from '@/types'
import ShortDramaManualPage from './ShortDramaManualPage.vue'
import manualPageSource from './ShortDramaManualPage.vue?raw'

const { routeQuery } = vi.hoisted(() => ({ routeQuery: { chapter: '2162' } as Record<string, string> }))

vi.mock('vue-router', () => ({
  useRoute: () => ({ params: { projectId: '9' }, query: routeQuery }),
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), back: vi.fn() }),
}))

vi.mock('@/api', () => ({
  getAuthToken: () => null, getActiveTeamId: () => null,
  api: {
    novel: vi.fn(),
    novelMeta: vi.fn(),
    chapters: vi.fn(),
    chaptersPage: vi.fn(),
    assets: vi.fn(),
    asset: vi.fn(),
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
  name: '厄运之手',
  content: '第一章正文',
  created_at: '2026-08-06T00:00:00.000Z',
  updated_at: '2026-08-06T00:00:00.000Z',
}

beforeEach(() => {
  setActivePinia(createPinia())
  vi.clearAllMocks()
  localStorage.removeItem('novelvids:short-drama-assets:left-split-percent')
  delete document.documentElement.dataset.appTheme
  vi.spyOn(skillsApi, 'models').mockResolvedValue({ code: 0, message: '', data: [{ id: 22, name: 'Asset text', model: 'b' }] })
  vi.spyOn(agentApi, 'capabilities').mockResolvedValue({data:{models:[{id:22,name:'Asset text',model:'b'}]}} as never)
  delete routeQuery.asset
  delete routeQuery.variant
  vi.mocked(api.novelMeta).mockResolvedValue({
    code: 0,
    message: 'ok',
    data: {
      id: 9,
      name: '厄运之手',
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
  vi.mocked(api.assets).mockImplementation(async (_novelId, _page, _pageSize, chapterId) => {
    const allAssets = [
        {
          id: 31,
          novel_id: 9,
          asset_type: AssetTypeEnum.PERSON,
          canonical_name: '宫平',
          description: '这是一段很长很长的角色简介，用于验证卡片底部信息超过限制后会显示三个英文点并保持卡片简洁。',
          source_chapters: [1],
          created_at: '2026-08-06T00:00:00.000Z',
          updated_at: '2026-08-06T00:00:00.000Z',
        },
        {
          id: 33,
          novel_id: 9,
          asset_type: AssetTypeEnum.PERSON,
          canonical_name: '云薇子',
          source_chapters: [2],
          created_at: '2026-08-06T00:00:00.000Z',
          updated_at: '2026-08-06T00:00:00.000Z',
        },
        {
          id: 32,
          novel_id: 9,
          asset_type: AssetTypeEnum.SCENE,
          canonical_name: '山门广场',
          source_chapters: [1],
          created_at: '2026-08-06T00:00:00.000Z',
          updated_at: '2026-08-06T00:00:00.000Z',
        },
        {
          id: 34,
          novel_id: 9,
          asset_type: AssetTypeEnum.ITEM,
          canonical_name: '青铜令牌',
          source_chapters: [1],
          created_at: '2026-08-06T00:00:00.000Z',
          updated_at: '2026-08-06T00:00:00.000Z',
        },
      ]
    const items = chapterId ? allAssets.filter(asset => asset.source_chapters.includes(1)) : allAssets
    return {
      code: 0,
      message: 'ok',
      data: {
        items,
        pagination: { total: items.length, page: 1, page_size: 100, pages: 1 },
      },
    }
  })
  vi.mocked(api.updateAsset).mockImplementation(async (assetId, payload) => ({
    code: 0,
    message: 'ok',
    data: {
      id: assetId,
      novel_id: 9,
      asset_type: assetId === 32
        ? AssetTypeEnum.SCENE
        : assetId === 34 ? AssetTypeEnum.ITEM : AssetTypeEnum.PERSON,
      canonical_name: assetId === 32 ? '山门广场' : assetId === 34 ? '青铜令牌' : '宫平',
      source_chapters: [1],
      metadata: payload.metadata,
      created_at: '2026-08-06T00:00:00.000Z',
      updated_at: '2026-08-06T00:00:00.000Z',
    } as Asset,
  }))
  vi.mocked(api.generateAssetBatch).mockImplementation(async payload => ({
    code: 0, message: 'ok', data: {
      tasks: payload.asset_ids.map(id => ({
        id: `batch-${id}`, task_type: 2, status: TaskStatusEnum.PENDING,
        request_params: { asset_id: id }, created_at: '', updated_at: '',
      })), skipped_asset_ids: [],
    },
  }))
  vi.mocked(api.task).mockImplementation(async id => ({
    code: 0, message: 'ok', data: { id, task_type: 2, status: TaskStatusEnum.COMPLETED,
      request_params: {}, created_at: '', updated_at: '' },
  }))
  vi.mocked(api.generateAsset).mockResolvedValue({
    code: 0,
    message: 'ok',
    data: {
      id: 'completed-reference-task',
      task_type: 2,
      status: TaskStatusEnum.COMPLETED,
      request_params: {},
      created_at: '2026-08-06T00:00:00.000Z',
      updated_at: '2026-08-06T00:00:00.000Z',
    },
  })
})

async function mountInCurrentChapterScope() {
  const wrapper = mount(ShortDramaManualPage, {
    global: {
      components: { AppButton },
      stubs: {
        AssetCreateDialog: true,
        AssetBatchGenerateDialog: true,
      },
    },
  })
  await flushPromises()
  const currentChapterButton = wrapper.findAll('button').find(button => button.text().includes('当前章节'))
  expect(currentChapterButton).toBeDefined()
  await currentChapterButton!.trigger('click')
  await flushPromises()
  return wrapper
}

it('adds an existing asset to the selected chapter and shows it in the chapter setting list', async () => {
  const projectAssets = await api.assets(9, 1, 100)
  const people = projectAssets.data.items.filter(asset => asset.asset_type === AssetTypeEnum.PERSON)
  const reused = { ...people[1], source_chapters: [1, 2] } as Asset
  vi.mocked(api.projectAssetLibrary).mockResolvedValueOnce({
    ...projectAssets, data: { ...projectAssets.data, items: people },
  })
  vi.mocked(api.reuseAsset)
    .mockRejectedValueOnce(new Error('Temporary failure'))
    .mockResolvedValueOnce({ code: 0, message: '', data: reused })
  const wrapper = await mountInCurrentChapterScope()
  try {
    expect(wrapper.findAll('.asset-card')).toHaveLength(1)
    await wrapper.get('button[aria-haspopup="dialog"]').trigger('click')
    await flushPromises()
    const dialog = wrapper.get<HTMLDialogElement>('dialog[open]')
    expect(api.projectAssetLibrary).toHaveBeenCalledWith(9, 1, '', 24, AssetTypeEnum.PERSON, [])
    expect(dialog.text()).toContain('已在本章')
    expect(dialog.text()).toContain('出现于第 2 章')
    expect(dialog.findAll('input[type="radio"]')).toHaveLength(1)
    await dialog.get('input[type="radio"]').setValue()
    await dialog.get('.chapter-reuse__form').trigger('submit')
    await flushPromises()
    expect(dialog.get('[role="alert"]').text()).toContain('加入本章失败')
    expect(dialog.get<HTMLInputElement>('input[type="radio"]').element.checked).toBe(true)
    expect(wrapper.findAll('.asset-card')).toHaveLength(1)
    await dialog.get('.chapter-reuse__form').trigger('submit')
    await flushPromises()
    expect(api.reuseAsset).toHaveBeenCalledWith(33, chapter.id)
    expect(wrapper.find('dialog[open]').exists()).toBe(false)
    expect(wrapper.findAll('.asset-card')).toHaveLength(2)
    expect(wrapper.get('.asset-grid').text()).toContain('云薇子')
  } finally {
    wrapper.unmount()
  }
})

it('searches and pages through project assets of the active type', async () => {
  const projectAssets = await api.assets(9, 1, 100)
  const firstLocation = projectAssets.data.items.find(asset => asset.asset_type === AssetTypeEnum.SCENE)!
  const nextLocation = { ...firstLocation, id: 37, canonical_name: '山门小道', source_chapters: [] }
  vi.mocked(api.projectAssetLibrary)
    .mockRejectedValueOnce(new Error('Temporary failure'))
    .mockResolvedValueOnce({ ...projectAssets, data: {
      items: [firstLocation], pagination: { total: 2, page: 1, page_size: 1, pages: 2 },
    } })
    .mockResolvedValueOnce({ ...projectAssets, data: {
      items: [nextLocation], pagination: { total: 2, page: 2, page_size: 1, pages: 2 },
    } })
    .mockResolvedValueOnce({ ...projectAssets, data: {
      items: [], pagination: { total: 0, page: 1, page_size: 24, pages: 0 },
    } })
  const wrapper = await mountInCurrentChapterScope()
  try {
    await wrapper.get('nav[aria-label="项目资产类型"]').findAll('button')[1]!.trigger('click')
    await wrapper.get('button[aria-haspopup="dialog"]').trigger('click')
    await flushPromises()
    const dialog = wrapper.get('dialog[open]')
    expect(dialog.get('[role="alert"]').text()).toBe('项目资产加载失败')
    await dialog.get('.chapter-reuse__state button').trigger('click')
    await flushPromises()
    await dialog.get('.chapter-reuse__more').trigger('click')
    await flushPromises()
    expect(api.projectAssetLibrary).toHaveBeenLastCalledWith(9, 2, '', 24, AssetTypeEnum.SCENE, [])
    expect(dialog.text()).toContain('山门广场')
    expect(dialog.text()).toContain('山门小道')
    await dialog.get('input[type="search"]').setValue('  岔路  ')
    await dialog.get('form[role="search"]').trigger('submit')
    await flushPromises()
    expect(api.projectAssetLibrary).toHaveBeenLastCalledWith(9, 1, '岔路', 24, AssetTypeEnum.SCENE, [])
    expect(dialog.get('[role="status"]').text()).toBe('未找到匹配的场景')
    expect(api.reuseAsset).not.toHaveBeenCalled()
  } finally {
    wrapper.unmount()
  }
})

it('combines multiple source chapters with name search and ignores stale filter results', async () => {
  const list = await api.chapters(9)
  vi.mocked(api.chapters).mockResolvedValueOnce({
    ...list, data: { ...list.data, items: [chapter, { ...chapter, id: 2164, number: 3, name: '山门' }] },
  })
  const projectAssets = await api.assets(9, 1, 100)
  const people = projectAssets.data.items.filter(asset => asset.asset_type === AssetTypeEnum.PERSON)
  const result = (items: Asset[]) => ({
    ...projectAssets, data: { items, pagination: { total: items.length, page: 1, page_size: 24, pages: 1 } },
  })
  let completeFirstFilter!: (data: ReturnType<typeof result>) => void
  vi.mocked(api.projectAssetLibrary)
    .mockResolvedValueOnce(result(people))
    .mockImplementationOnce(() => new Promise(resolve => { completeFirstFilter = resolve }))
    .mockResolvedValueOnce(result([people[1]!]))
    .mockResolvedValueOnce(result([people[1]!]))
    .mockResolvedValueOnce(result(people))
  const wrapper = await mountInCurrentChapterScope()
  try {
    await wrapper.get('button[aria-haspopup="dialog"]').trigger('click')
    await flushPromises()
    const dialog = wrapper.get('dialog[open]')
    const options = dialog.findAll('input[type="checkbox"]')
    await options[0]!.setValue(true)
    await options[1]!.setValue(true)
    await flushPromises()
    expect(api.projectAssetLibrary).toHaveBeenLastCalledWith(9, 1, '', 24, AssetTypeEnum.PERSON, [1, 3])
    completeFirstFilter(result([people[0]!]))
    await flushPromises()
    expect(dialog.findAll('.chapter-reuse__card')).toHaveLength(1)
    expect(dialog.get('.chapter-reuse__card').text()).toContain('云薇子')
    await dialog.get('form[role="search"] input').setValue('云')
    await dialog.get('form[role="search"]').trigger('submit')
    await flushPromises()
    expect(api.projectAssetLibrary).toHaveBeenLastCalledWith(9, 1, '云', 24, AssetTypeEnum.PERSON, [1, 3])
    await dialog.get('.chapter-reuse__filter-heading button').trigger('click')
    await flushPromises()
    expect(api.projectAssetLibrary).toHaveBeenLastCalledWith(9, 1, '云', 24, AssetTypeEnum.PERSON, [])
  } finally {
    wrapper.unmount()
  }
})

it('switches the settings cards and counts between all project assets and current chapter assets', async () => {
  const wrapper = mount(ShortDramaManualPage, {
    global: {
      components: { AppButton },
      stubs: {
        AssetCreateDialog: true,
        AssetBatchGenerateDialog: true,
      },
    },
  })
  await flushPromises()

  expect(wrapper.findAll('.asset-card')).toHaveLength(2)
  const currentChapterButton = wrapper.findAll('button').find(button => button.text().includes('当前章节'))
  expect(currentChapterButton).toBeDefined()
  if (!currentChapterButton) return

  await currentChapterButton.trigger('click')
  await flushPromises()

  const cards = wrapper.findAll('.asset-card')
  expect(cards).toHaveLength(1)
  expect(cards[0].text()).toContain('宫平')
  expect(wrapper.text()).toContain('角色总计 1')
  expect(api.assets).toHaveBeenLastCalledWith(9, 1, 100, 2162)
})

it('uses image-first cards with three hover actions and opens upload in the drawer', async () => {
  const wrapper = await mountInCurrentChapterScope()
  const card = wrapper.get('.asset-card')

  expect(card.findAll('.asset-card-action')).toHaveLength(3)
  expect(card.find('[aria-label*="衍生形态"]').exists()).toBe(false)
  expect(card.get('.asset-visual').classes()).toContain('is-empty')
  expect(card.get('.asset-card-info p').text()).toMatch(/\.\.\.$/)
  const styles = parse(manualPageSource).descriptor.styles.map(block => block.content).join('\n')
  expect(styles).toContain('flex-direction: row-reverse')
  expect(styles).toContain('.asset-visual.is-empty .asset-card-info')
  expect(styles).toContain('opacity: 1')
  expect(styles).toContain('background: var(--app-surface-raised)')
  expect(styles).toContain('rgb(20 22 28 / 94%)')

  await card.get('button[aria-label="为宫平本地上传图片"]').trigger('click')
  await flushPromises()

  const drawer = wrapper.findComponent(AssetCreateDialog)
  expect(drawer.props('open')).toBe(true)
  expect(drawer.props('initialMode')).toBe('upload')
})

it('does not split UTF-16 characters when truncating visible asset text', async () => {
  const response = await api.assets(9, 1, 100)
  const items = response.data.items.map((asset) => {
    if (asset.id === 31) {
      return { ...asset, description: `${'a'.repeat(31)}😀tail` }
    }
    if (asset.id === 33) {
      return {
        ...asset,
        source_chapters: [1],
        canonical_name: `${'n'.repeat(15)}😀tail`,
        description: 'd'.repeat(32),
        main_image: '/base.png',
      }
    }
    if (asset.id === 32) {
      return {
        ...asset,
        asset_type: AssetTypeEnum.PERSON,
        canonical_name: '普通文本',
        description: 'x'.repeat(33),
        source_chapters: [1],
      }
    }
    return asset
  })
  vi.mocked(api.assets).mockResolvedValue({
    ...response,
    data: { ...response.data, items },
  })
  const wrapper = await mountInCurrentChapterScope()
  try {
    const cards = wrapper.findAll('.asset-card')
    const descriptionBoundaryCard = cards.find(card => card.get('.asset-card-title').text() === '宫平')!
    const exactLimitCard = cards.find(card => card.get('.asset-card-title').text() === `${'n'.repeat(15)}😀tail`)!
    const ordinaryTextCard = cards.find(card => card.get('.asset-card-title').text() === '普通文本')!
    expect(descriptionBoundaryCard.get('.asset-card-info p').text()).toBe(`${'a'.repeat(31)}...`)
    expect(exactLimitCard.get('.asset-card-info p').text()).toBe('d'.repeat(32))
    expect(exactLimitCard.get('.asset-card-info strong').text()).toBe(`${'n'.repeat(15)}...`)
    expect(ordinaryTextCard.get('.asset-card-info p').text()).toBe(`${'x'.repeat(32)}...`)
  } finally {
    wrapper.unmount()
  }
})

it('keeps the current chapter filter when the toolbar refreshes assets', async () => {
  const wrapper = await mountInCurrentChapterScope()
  vi.mocked(api.assets).mockClear()

  await wrapper.get('button[aria-label="刷新"]').trigger('click')
  await flushPromises()

  expect(api.assets).toHaveBeenCalledTimes(1)
  expect(api.assets).toHaveBeenLastCalledWith(9, 1, 100, 2162)
})

it('keeps the current chapter filter after batch generation finishes', async () => {
  const wrapper = await mountInCurrentChapterScope()
  vi.mocked(api.assets).mockClear()

  wrapper.findComponent(AssetBatchGenerateDialog).vm.$emit('generate', {
    assetIds: [31],
    modelConfigId: 2,
    concurrency: 1,
    clarity: '1.5K',
    ratio: '16:9',
    outputFormat: 'png',
    generationCount: 1,
  })
  await flushPromises()

  expect(api.assets).toHaveBeenCalled()
  expect(api.assets).toHaveBeenLastCalledWith(9, 1, 100, 2162)
})

it('submits selected assets across character, scene, and prop types in one batch', async () => {
  const wrapper = await mountInCurrentChapterScope()
  vi.mocked(api.updateAsset).mockClear()

  wrapper.findComponent(AssetBatchGenerateDialog).vm.$emit('generate', {
    assetIds: [31, 32, 34],
    modelConfigId: 2,
    concurrency: 3,
    clarity: '1.5K',
    ratio: '16:9',
    outputFormat: 'png',
    generationCount: 1,
  })
  await flushPromises()

  expect(api.generateAssetBatch).toHaveBeenCalledExactlyOnceWith({
    novel_id: 9, asset_ids: [31, 32, 34], model_config_id: 2,
    clarity: '1.5K', aspect_ratio: '16:9', output_format: 'png',
  })
  expect(api.updateAsset).not.toHaveBeenCalled()
  expect(api.generateAsset).not.toHaveBeenCalled()
})

it('shows loading for every queued asset and hides title and description before workers start', async () => {
  const wrapper = await mountInCurrentChapterScope()
  vi.mocked(api.generateAssetBatch).mockImplementation(() => new Promise(() => {}))

  wrapper.findComponent(AssetBatchGenerateDialog).vm.$emit('generate', {
    assetIds: [31, 32, 34],
    modelConfigId: 2,
    concurrency: 1,
    clarity: '1.5K',
    ratio: '16:9',
    outputFormat: 'png',
    generationCount: 1,
  })
  await nextTick()

  const assertVisibleAssetIsLoading = () => {
    expect(wrapper.get('.asset-generating-placeholder').text()).toContain('正在生成参考图')
    expect(wrapper.find('.asset-card-info').exists()).toBe(false)
  }
  assertVisibleAssetIsLoading()

  const sceneTab = wrapper.findAll('.asset-toolbar nav button').find(button => button.text().includes('场景'))
  await sceneTab!.trigger('click')
  await nextTick()
  assertVisibleAssetIsLoading()

  const propTab = wrapper.findAll('.asset-toolbar nav button').find(button => button.text().includes('道具'))
  await propTab!.trigger('click')
  await nextTick()
  assertVisibleAssetIsLoading()
})

it('submits missing variants even when the base image is complete', async () => {
  const asset: Asset = {
    id: 31, novel_id: 9, asset_type: AssetTypeEnum.PERSON, canonical_name: '宫平', main_image: '/base.png',
    created_at: '', updated_at: '', source_chapters: [1], variants: [
      { id: 311, asset_id: 31, name: '少年', images: [], created_at: '', updated_at: '' },
      { id: 312, asset_id: 31, name: '成年', images: ['/adult.png'], created_at: '', updated_at: '' },
    ],
  }
  vi.mocked(api.assets).mockResolvedValue({ code: 0, message: '', data: {
    items: [asset], pagination: { total: 1, page: 1, page_size: 100, pages: 1 },
  } })
  const wrapper = await mountInCurrentChapterScope()
  wrapper.findComponent(AssetBatchGenerateDialog).vm.$emit('generate', {
    assetIds: [31], variantIds: [311, 312], modelConfigId: 2, concurrency: 1,
    clarity: '1.5K', ratio: '16:9', outputFormat: 'png', generationCount: 1,
  })
  await flushPromises()
  expect(api.generateAssetBatch).toHaveBeenCalledExactlyOnceWith({
    novel_id: 9, asset_ids: [], variant_ids: [311], model_config_id: 2,
    clarity: '1.5K', aspect_ratio: '16:9', output_format: 'png',
  })
})

it('forwards completed assets and variants when regenerateExisting is enabled', async () => {
  const asset: Asset = {
    id: 31, novel_id: 9, asset_type: AssetTypeEnum.PERSON, canonical_name: '宫平', main_image: '/base.png',
    created_at: '', updated_at: '', source_chapters: [1], variants: [
      { id: 312, asset_id: 31, name: '成年', images: ['/adult.png'], created_at: '', updated_at: '' },
    ],
  }
  vi.mocked(api.assets).mockResolvedValue({ code: 0, message: '', data: {
    items: [asset], pagination: { total: 1, page: 1, page_size: 100, pages: 1 },
  } })
  const wrapper = await mountInCurrentChapterScope()
  wrapper.findComponent(AssetBatchGenerateDialog).vm.$emit('generate', {
    assetIds: [31], variantIds: [312], modelConfigId: 2, concurrency: 1,
    clarity: '2K', ratio: '16:9', outputFormat: 'png', generationCount: 1, regenerateExisting: true,
  })
  await flushPromises()
  expect(api.generateAssetBatch).toHaveBeenCalledExactlyOnceWith({
    novel_id: 9, asset_ids: [31], variant_ids: [312], model_config_id: 2,
    clarity: '2K', aspect_ratio: '16:9', output_format: 'png', regenerate_existing: true,
  })
})

it('opens the exact asset and variant from an assistant result link outside the loaded page', async () => {
  routeQuery.asset = '901'
  routeQuery.variant = '807'
  const asset: Asset = { id: 901, novel_id: 9, canonical_name: '雨夜站台', asset_type: AssetTypeEnum.SCENE,
    created_at: '', updated_at: '', variants: [{ id: 807, asset_id: 901, name: '雨夜', images: [], created_at: '', updated_at: '' }] }
  vi.mocked(api.asset).mockResolvedValue({ code: 0, message: '', data: asset })
  const wrapper = mount(ShortDramaManualPage, { global: { stubs: { AssetCreateDialog: true, AssetBatchGenerateDialog: true } } })
  await flushPromises()
  const drawer = wrapper.findComponent(AssetCreateDialog)
  expect(api.asset).toHaveBeenCalledWith(901)
  expect(drawer.props()).toMatchObject({ open: true, kind: 'scene', asset, initialVariantId: 807 })
  wrapper.unmount()
})

it('reconciles an old failed extraction with the latest completed task on window focus', async () => {
  vi.mocked(api.latestExtraction).mockResolvedValueOnce({ code: 0, message: '', data: {
    id: 'old-failure', task_type: 1, status: TaskStatusEnum.FAILED,
    error_message: '旧的提取失败', created_at: '',
  } }).mockResolvedValue({ code: 0, message: '', data: {
    id: 'new-success', task_type: 1, status: TaskStatusEnum.COMPLETED, created_at: '',
  } })
  const wrapper = await mountInCurrentChapterScope()
  expect(wrapper.text()).toContain('旧的提取失败')
  window.dispatchEvent(new Event('focus'))
  await flushPromises()
  expect(api.latestExtraction).toHaveBeenLastCalledWith(2162)
  expect(wrapper.text()).not.toContain('旧的提取失败')
  expect(wrapper.find('.extraction-task-status').exists()).toBe(false)
  expect(api.generateAsset).not.toHaveBeenCalled()
  const calls = vi.mocked(api.latestExtraction).mock.calls.length
  wrapper.unmount()
  window.dispatchEvent(new Event('focus'))
  await flushPromises()
  expect(api.latestExtraction).toHaveBeenCalledTimes(calls)
})

it('dismisses the current extraction failure across refreshes and shows a new failure', async () => {
  const failure = { id: 'dismissible-extraction', task_type: 1, status: TaskStatusEnum.FAILED,
    error_message: '第一次提取失败', created_at: '' }
  vi.mocked(api.latestExtraction).mockResolvedValue({ code: 0, message: '', data: failure })
  const wrapper = await mountInCurrentChapterScope()
  const banner = '.extraction-task-status'
  expect(wrapper.get(banner).text()).toContain(failure.error_message)
  await wrapper.get('[aria-label="关闭资产提取提示"]').trigger('click')
  await wrapper.get('[aria-label="刷新"]').trigger('click')
  await flushPromises()
  expect(wrapper.find(banner).exists()).toBe(false)
  wrapper.unmount()

  const reopened = await mountInCurrentChapterScope()
  expect(reopened.find(banner).exists()).toBe(false)
  vi.mocked(api.latestExtraction).mockResolvedValue({ code: 0, message: '',
    data: { ...failure, id: 'next-extraction', error_message: '第二次提取失败' } })
  await reopened.get('[aria-label="刷新"]').trigger('click')
  await flushPromises()
  expect(reopened.get(banner).text()).toContain('第二次提取失败')
  reopened.unmount()
})

it('retries through the chapter extraction endpoint from the failure banner', async () => {
  vi.mocked(api.latestExtraction).mockResolvedValue({ code: 0, message: '',
    data: { id: 'retry-extraction', task_type: 1, status: TaskStatusEnum.FAILED, created_at: '' } })
  vi.mocked(api.extract).mockResolvedValue({ code: 0, message: '',
    data: { id: 'successful-retry', task_type: 1, status: TaskStatusEnum.COMPLETED, created_at: '' } })
  const wrapper = await mountInCurrentChapterScope()
  await wrapper.get('[aria-label="选择资产提取模型"]').trigger('click')
  document.querySelector<HTMLElement>('[role="option"] [title="Asset text"]')!.click()
  await flushPromises()
  await wrapper.findAll('.extraction-task-status button').find(button => button.text() === '重新提取本章资产')!.trigger('click')
  await flushPromises()
  expect(api.extract).toHaveBeenCalledWith(chapter.id, undefined, 22, undefined)
  expect(wrapper.find('.extraction-task-status').exists()).toBe(false)
  wrapper.unmount()
})

it('refreshes extraction state as well as assets through the existing refresh button', async () => {
  vi.mocked(api.latestExtraction).mockResolvedValueOnce({ code: 0, message: '', data: {
    id: 'old-failure', task_type: 1, status: TaskStatusEnum.FAILED, error_message: '旧失败', created_at: '',
  } }).mockResolvedValue({ code: 0, message: '', data: null })
  const wrapper = await mountInCurrentChapterScope()
  expect(wrapper.text()).toContain('旧失败')
  await wrapper.get('[aria-label="刷新"]').trigger('click')
  await flushPromises()
  expect(wrapper.text()).not.toContain('旧失败')
  expect(api.latestExtraction).toHaveBeenCalledTimes(2)
})

it('does not let a late poll for an old task overwrite a reconciled success', async () => {
  let finish!: (response: Awaited<ReturnType<typeof api.task>>) => void
  vi.mocked(api.latestExtraction).mockResolvedValueOnce({ code: 0, message: '', data: {
    id: 'old-running', task_type: 1, status: TaskStatusEnum.PROCESSING, created_at: '',
  } }).mockResolvedValue({ code: 0, message: '', data: {
    id: 'new-success', task_type: 1, status: TaskStatusEnum.COMPLETED, created_at: '',
  } })
  vi.mocked(api.task).mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
  const wrapper = await mountInCurrentChapterScope()
  window.dispatchEvent(new Event('focus'))
  await flushPromises()
  finish({ code: 0, message: '', data: { id: 'old-running', task_type: 1,
    status: TaskStatusEnum.FAILED, error_message: '迟到的旧失败', created_at: '' } })
  await flushPromises()
  expect(wrapper.text()).not.toContain('迟到的旧失败')
  expect(wrapper.find('.extraction-task-status').exists()).toBe(false)
})


it('shows the outer card animation for a drawer generation and completes after the drawer closes', async () => {
  let finish!: (response: Awaited<ReturnType<typeof api.task>>) => void
  vi.mocked(api.task).mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
  const wrapper = await mountInCurrentChapterScope()
  const drawer = wrapper.findComponent(AssetCreateDialog)
  const generation = { asset_id: 31, task_id: 'drawer-image', status: TaskStatusEnum.PROCESSING }
  drawer.vm.$emit('generation-started', generation)
  await nextTick()
  expect(wrapper.get('.asset-generating-placeholder').text()).toContain('正在生成参考图')
  expect(wrapper.get('.asset-visual').classes()).toContain('is-generating')
  expect(wrapper.get('.asset-state-badge').text()).toContain('生成中')
  drawer.vm.$emit('close')
  await flushPromises()
  expect(wrapper.find('.asset-generating-placeholder').exists()).toBe(true)
  // Discovering the same request again must not create another card polling loop.
  vi.mocked(api.activeAssetGenerations).mockResolvedValue({ code: 0, message: '', data: [generation] })
  await wrapper.get('[aria-label="刷新"]').trigger('click')
  await flushPromises()
  expect(api.task).toHaveBeenCalledOnce()
  vi.mocked(api.assets).mockResolvedValue({ code: 0, message: '', data: { items: [{
    id: 31, novel_id: 9, canonical_name: '宫平', asset_type: AssetTypeEnum.PERSON, main_image: '/media/completed.png',
    created_at: '', updated_at: '',
  }], pagination: { total: 1, page: 1, page_size: 100, pages: 1 } } })
  finish({ code: 0, message: '', data: { id: 'drawer-image', task_type: 2, status: TaskStatusEnum.COMPLETED, created_at: '' } })
  await flushPromises()
  expect(wrapper.find('.asset-generating-placeholder').exists()).toBe(false)
  expect(wrapper.get('.asset-visual img').attributes('src')).toBe('/media/completed.png')
  expect(api.generateAsset).not.toHaveBeenCalled()
})

it('recovers an externally submitted generation and stops the animation on failure', async () => {
  let finish!: (response: Awaited<ReturnType<typeof api.task>>) => void
  vi.mocked(api.task).mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
  const wrapper = await mountInCurrentChapterScope()
  vi.mocked(api.activeAssetGenerations).mockResolvedValue({ code: 0, message: '', data: [
    { asset_id: 31, task_id: 'assistant-image', status: TaskStatusEnum.QUEUED },
  ] })
  window.dispatchEvent(new Event('focus'))
  await flushPromises()
  expect(wrapper.find('.asset-generating-placeholder').exists()).toBe(true)
  finish({ code: 0, message: '', data: { id: 'assistant-image', task_type: 2, status: TaskStatusEnum.FAILED, created_at: '' } })
  await flushPromises()
  expect(wrapper.find('.asset-generating-placeholder').exists()).toBe(false)
  expect(wrapper.get('.asset-state-badge').text()).toBe('生成失败')
})

it('discovers assistant image tasks while the page stays visible and stops checking after unmount', async () => {
  vi.useFakeTimers()
  try {
    let finish!: (response: Awaited<ReturnType<typeof api.task>>) => void
    vi.mocked(api.task).mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
    const wrapper = await mountInCurrentChapterScope()
    vi.mocked(api.activeAssetGenerations).mockResolvedValue({ code: 0, message: '', data: [
      { asset_id: 31, task_id: 'background-image', status: TaskStatusEnum.PROCESSING },
    ] })
    await vi.advanceTimersByTimeAsync(5000)
    await flushPromises()
    expect(wrapper.find('.asset-generating-placeholder').exists()).toBe(true)
    const calls = vi.mocked(api.activeAssetGenerations).mock.calls.length
    wrapper.unmount()
    await vi.advanceTimersByTimeAsync(10000)
    finish({ code: 0, message: '', data: { id: 'background-image', task_type: 2, status: TaskStatusEnum.COMPLETED, created_at: '' } })
    await flushPromises()
    expect(api.activeAssetGenerations).toHaveBeenCalledTimes(calls)
    expect(api.generateAsset).not.toHaveBeenCalled()
  } finally { vi.useRealTimers() }
})

it('keeps the animation until all generations for an asset finish', async () => {
  const finishes = new Map<string, (response: Awaited<ReturnType<typeof api.task>>) => void>()
  vi.mocked(api.task).mockImplementation(taskId => new Promise(resolve => { finishes.set(taskId, resolve) }))
  const wrapper = await mountInCurrentChapterScope()
  const drawer = wrapper.findComponent(AssetCreateDialog)
  for (const taskId of ['main-image', 'variant-image']) {
    drawer.vm.$emit('generation-started', { asset_id: 31, task_id: taskId, status: TaskStatusEnum.PROCESSING })
  }
  await flushPromises()
  finishes.get('main-image')!({ code: 0, message: '', data: { id: 'main-image', task_type: 2, status: TaskStatusEnum.CANCELLED, created_at: '' } })
  await flushPromises()
  expect(wrapper.find('.asset-generating-placeholder').exists()).toBe(true)
  finishes.get('variant-image')!({ code: 0, message: '', data: { id: 'variant-image', task_type: 2, status: TaskStatusEnum.COMPLETED, created_at: '' } })
  await flushPromises()
  expect(wrapper.find('.asset-generating-placeholder').exists()).toBe(false)
})


it('submits the entire selection before unmount and does not depend on page workers', async () => {
  const wrapper = await mountInCurrentChapterScope()
  let complete!: (result: Awaited<ReturnType<typeof api.generateAssetBatch>>) => void
  vi.mocked(api.generateAssetBatch).mockImplementation(() => new Promise(resolve => { complete = resolve }))
  wrapper.findComponent(AssetBatchGenerateDialog).vm.$emit('generate', {
    assetIds: [31, 32, 34], modelConfigId: 2, concurrency: 1,
    clarity: '1.5K', ratio: '16:9', outputFormat: 'png', generationCount: 1,
  })
  await nextTick()
  expect(api.generateAssetBatch).toHaveBeenCalledTimes(1)
  expect(vi.mocked(api.generateAssetBatch).mock.calls[0]?.[0].asset_ids).toEqual([31, 32, 34])
  wrapper.unmount()
  complete({ code: 0, message: '', data: { tasks: [], skipped_asset_ids: [] } })
  await flushPromises()
  expect(api.generateAsset).not.toHaveBeenCalled()
})

it('submits extraction with its own selected model', async () => {
  vi.mocked(api.latestExtraction).mockResolvedValue({data:null} as never)
  vi.mocked(api.extract).mockRejectedValue(new Error('test submission'))
  const wrapper = await mountInCurrentChapterScope()
  await wrapper.get('[aria-label="选择资产提取模型"]').trigger('click')
  document.querySelector<HTMLElement>('[role="option"] [title="Asset text"]')!.click()
  await flushPromises()
  await wrapper.findAll('button').find(button => button.text() === '提取本章资产')!.trigger('click')
  await flushPromises()
  expect(api.extract).toHaveBeenCalledWith(chapter.id, undefined, 22, undefined)
  wrapper.unmount()
})

it('hides the empty-state extract CTA on an empty tab once chapter extraction has completed and switches toolbar to re-extract', async () => {
  vi.mocked(api.latestExtraction).mockResolvedValue({
    code: 0,
    message: 'ok',
    data: { id: 'completed-extraction', task_type: 1, status: TaskStatusEnum.COMPLETED, created_at: '' },
  })
  vi.mocked(api.assets).mockResolvedValue({
    code: 0,
    message: 'ok',
    data: {
      items: [{
        id: 31,
        novel_id: 9,
        asset_type: AssetTypeEnum.PERSON,
        canonical_name: '宫平',
        source_chapters: [1],
        created_at: '2026-08-06T00:00:00.000Z',
        updated_at: '2026-08-06T00:00:00.000Z',
      }],
      pagination: { total: 1, page: 1, page_size: 100, pages: 1 },
    },
  })
  const wrapper = await mountInCurrentChapterScope()
  expect(wrapper.findAll('.asset-toolbar button').some(button => button.text() === '重新提取本章资产')).toBe(true)
  expect(wrapper.findAll('button').some(button => button.text() === '提取本章资产')).toBe(false)

  await wrapper.findAll('.asset-toolbar nav button').find(button => button.text().includes('场景'))!.trigger('click')
  await flushPromises()
  expect(wrapper.get('.empty-state').text()).toContain('暂无场景')
  expect(wrapper.find('.empty-state .stage-actions').exists()).toBe(false)
  expect(wrapper.findAll('.empty-state button').map(button => button.text())).toEqual(['添加场景'])
  expect(wrapper.findAll('.asset-toolbar button').some(button => button.text() === '重新提取本章资产')).toBe(true)
  expect(wrapper.findAll('button').some(button => button.text() === '提取本章资产')).toBe(false)
  wrapper.unmount()
})

it('forwards sceneReferenceLayout to generateAssetBatch when selected in batch dialog', async () => {
  const wrapper = await mountInCurrentChapterScope()
  wrapper.findComponent(AssetBatchGenerateDialog).vm.$emit('generate', {
    assetIds: [31, 32, 34],
    modelConfigId: 2,
    concurrency: 3,
    clarity: '1.5K',
    ratio: '16:9',
    outputFormat: 'png',
    generationCount: 1,
    sceneReferenceLayout: 'scene_single_view',
  })
  await flushPromises()
  expect(api.generateAssetBatch).toHaveBeenCalledExactlyOnceWith({
    novel_id: 9,
    asset_ids: [31, 32, 34],
    model_config_id: 2,
    clarity: '1.5K',
    aspect_ratio: '16:9',
    output_format: 'png',
    scene_reference_layout: 'scene_single_view',
  })
  wrapper.unmount()
})

it.each(['light', 'dark'] as const)('renders a split-pane workspace by default, switches active cards inline, and filters by search query (%s)', async (theme) => {
  document.documentElement.dataset.appTheme = theme
  const wrapper = mount(ShortDramaManualPage, {
    global: {
      components: { AppButton },
      stubs: {
        AssetCreateDialog: true,
        AssetBatchGenerateDialog: true,
      },
    },
  })
  try {
    await flushPromises()
    const shell = wrapper.get('.manual-split-shell')
    const panel = wrapper.findComponent(AssetCreateDialog)
    expect(shell.classes()).toContain('is-split-open')
    expect(shell.attributes('style')).toContain('--manual-left-pane-width: 60%')
    expect(shell.attributes('style')).toContain('--manual-right-pane-width: 40%')
    expect(panel.props('presentation')).toBe('panel')
    expect(panel.props('open')).toBe(true)
    expect(panel.props('asset')?.id).toBe(31)
    expect(panel.props('canPrevAsset')).toBe(false)
    expect(panel.props('canNextAsset')).toBe(true)

    const cards = wrapper.findAll('.asset-card')
    expect(cards[0]?.classes()).toContain('is-selected')
    expect(cards[1]?.classes()).not.toContain('is-selected')

    // Navigate via next-asset / prev-asset from the right detail stage
    panel.vm.$emit('next-asset')
    await nextTick()
    expect(panel.props('asset')?.id).toBe(33)
    expect(panel.props('canPrevAsset')).toBe(true)
    expect(panel.props('canNextAsset')).toBe(false)
    expect(wrapper.findAll('.asset-card')[1]?.classes()).toContain('is-selected')

    panel.vm.$emit('prev-asset')
    await nextTick()
    expect(panel.props('asset')?.id).toBe(31)

    // Filter cards with the search input and recover from zero matches
    const searchInput = wrapper.get('.asset-search-bar__input')
    await searchInput.setValue('云薇')
    await nextTick()
    expect(wrapper.findAll('.asset-card')).toHaveLength(1)
    expect(wrapper.get('.asset-card').text()).toContain('云薇子')

    await searchInput.setValue('不存在的角色名')
    await nextTick()
    expect(wrapper.findAll('.asset-card')).toHaveLength(0)
    expect(wrapper.get('.asset-search-empty').text()).toContain('未找到匹配的角色')
    await wrapper.get('.asset-search-empty button').trigger('click')
    await nextTick()
    expect(wrapper.findAll('.asset-card')).toHaveLength(2)

    // Closing the right panel keeps DOM nodes mounted for smooth CSS collapse transition without flashing create mode
    panel.vm.$emit('close')
    await nextTick()
    expect(shell.classes()).not.toContain('is-split-open')
    expect(wrapper.get('.manual-split-resizer').classes()).toContain('is-collapsed')
    expect(wrapper.get('.manual-right-pane').attributes('style') ?? '').not.toContain('display: none')
    expect(panel.props('asset')?.id).toBe(31)
    expect(wrapper.findAll('.asset-card').some(card => card.classes().includes('is-selected'))).toBe(false)

    const styles = parse(manualPageSource).descriptor.styles.map(block => block.content).join('\n')
    expect(styles).toContain('calc(var(--manual-right-pane-width, 40%) - 10px)')
    expect(styles).toMatch(/\.manual-right-pane\s*\{[\s\S]*transition:[\s\S]*flex-basis/)

    await wrapper.findAll('.asset-card')[1]!.get('.asset-card-open').trigger('click')
    await nextTick()
    expect(shell.classes()).toContain('is-split-open')
    expect(wrapper.get('.manual-split-resizer').classes()).not.toContain('is-collapsed')
    expect(panel.props('open')).toBe(true)
    expect(panel.props('asset')?.id).toBe(33)
  } finally {
    wrapper.unmount()
    delete document.documentElement.dataset.appTheme
  }
})

it('resizes the split panes via pointer drag, keyboard arrows, and double-click reset with localStorage persistence', async () => {
  const wrapper = mount(ShortDramaManualPage, {
    global: {
      components: { AppButton },
      stubs: {
        AssetCreateDialog: true,
        AssetBatchGenerateDialog: true,
      },
    },
  })
  try {
    await flushPromises()
    const shell = wrapper.get('.manual-split-shell')
    vi.spyOn(shell.element, 'getBoundingClientRect').mockReturnValue({
      x: 0,
      y: 0,
      left: 0,
      top: 0,
      right: 1000,
      bottom: 800,
      width: 1000,
      height: 800,
      toJSON: () => ({}),
    })

    const resizer = wrapper.get('.manual-split-resizer')
    expect(resizer.attributes('aria-valuenow')).toBe('60')

    resizer.element.dispatchEvent(new PointerEvent('pointerdown', { bubbles: true, button: 0, clientX: 600 }))
    await nextTick()
    expect(shell.classes()).toContain('is-resizing')
    window.dispatchEvent(new PointerEvent('pointermove', { clientX: 480 }))
    await nextTick()
    expect(shell.attributes('style')).toContain('--manual-left-pane-width: 48%')
    expect(shell.attributes('style')).toContain('--manual-right-pane-width: 52%')
    window.dispatchEvent(new PointerEvent('pointerup'))
    await nextTick()
    expect(shell.classes()).not.toContain('is-resizing')
    expect(localStorage.getItem('novelvids:short-drama-assets:left-split-percent')).toBe('48')

    // Clamp when dragged past max bound
    resizer.element.dispatchEvent(new PointerEvent('pointerdown', { bubbles: true, button: 0, clientX: 480 }))
    window.dispatchEvent(new PointerEvent('pointermove', { clientX: 920 }))
    window.dispatchEvent(new PointerEvent('pointerup'))
    await nextTick()
    expect(resizer.attributes('aria-valuenow')).toBe('74')

    // Keyboard resize & double-click reset back to 3/5 : 2/5 (60% : 40%)
    await resizer.trigger('keydown', { key: 'ArrowLeft' })
    expect(resizer.attributes('aria-valuenow')).toBe('71')
    await resizer.trigger('dblclick')
    expect(resizer.attributes('aria-valuenow')).toBe('60')
    expect(shell.attributes('style')).toContain('--manual-right-pane-width: 40%')
    expect(localStorage.getItem('novelvids:short-drama-assets:left-split-percent')).toBe('60')
  } finally {
    wrapper.unmount()
  }
})
