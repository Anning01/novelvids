import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { api } from '@/api'
import { AssetTypeEnum, type Asset, type ImageGenerationModel } from '@/types'
import AppButton from './AppButton.vue'
import AssetBatchGenerateDialog from './AssetBatchGenerateDialog.vue'

vi.mock('@/api', () => ({
  api: { imageGenerationModels: vi.fn() },
}))

const model: ImageGenerationModel = {
  config_id: 7,
  name: '测试生图模型',
  model: 'test-image-model',
  model_type: 'seedream_5_lite',
  concurrency: 3,
  capabilities: {
    clarities: ['1.5K'],
    aspect_ratios: ['16:9'],
    output_formats: ['png'],
    generation_counts: [1],
    default_clarity: '1.5K',
    default_aspect_ratio: '16:9',
    default_output_format: 'png',
    default_generation_count: 1,
  },
}

const assets: Asset[] = [
  { id: 1, novel_id: 9, asset_type: AssetTypeEnum.PERSON, canonical_name: '角色甲', created_at: '', updated_at: '' },
  { id: 2, novel_id: 9, asset_type: AssetTypeEnum.SCENE, canonical_name: '场景甲', created_at: '', updated_at: '' },
  { id: 3, novel_id: 9, asset_type: AssetTypeEnum.ITEM, canonical_name: '道具甲', created_at: '', updated_at: '' },
  { id: 4, novel_id: 9, asset_type: AssetTypeEnum.PERSON, canonical_name: '已完成角色', main_image: '/done.png', created_at: '', updated_at: '' },
]

async function mountDialog() {
  const wrapper = mount(AssetBatchGenerateDialog, {
    props: {
      open: false,
      assets,
      generatingIds: new Set<number>(),
      failedIds: new Set<number>(),
    },
    global: { components: { AppButton }, stubs: { Teleport: true } },
  })
  await wrapper.setProps({ open: true })
  await flushPromises()
  return wrapper
}

describe('AssetBatchGenerateDialog', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    vi.mocked(api.imageGenerationModels).mockResolvedValue({ code: 0, message: 'ok', data: [model] })
  })

  it('可同时整类选择角色、场景和道具并一次提交', async () => {
    const wrapper = await mountDialog()

    const typeButtons = wrapper.findAll('.batch-type')
    expect(typeButtons).toHaveLength(3)
    for (const button of typeButtons) await button.get('input').setValue(true)

    expect(wrapper.findAll('.batch-asset.is-selected')).toHaveLength(3)
    const submit = wrapper.findAll('button').find(button => button.text().includes('生成 3 个'))
    expect(submit).toBeDefined()
    await submit!.trigger('click')

    expect(wrapper.emitted('generate')?.[0]?.[0]).toMatchObject({
      assetIds: [1, 2, 3],
      modelConfigId: 7,
      concurrency: 3,
    })
  })

  it('全选会跨三种类型选择所有未完成资产', async () => {
    const wrapper = await mountDialog()

    const selectAll = wrapper.findAll('button').find(button => button.text() === '全选')
    expect(selectAll).toBeDefined()
    await selectAll!.trigger('click')

    expect(wrapper.findAll('.batch-asset.is-selected')).toHaveLength(3)
  })

  it('整类选择包含衍生形态，基础形象已完成时仍能单独生成缺图形态', async () => {
    const wrapper = await mountDialog()
    await wrapper.setProps({ assets: [...assets.slice(0, 3), {
      ...assets[3]!, variants: [
        { id: 41, asset_id: 4, name: '少年', images: [], created_at: '', updated_at: '' },
        { id: 42, asset_id: 4, name: '成年', images: ['/adult.png'], created_at: '', updated_at: '' },
      ],
    }] })
    await wrapper.findAll('.batch-type')[0]!.get('input').setValue(true)
    expect(wrapper.text()).toContain('已完成角色 · 少年')
    expect(wrapper.findAll('.batch-asset.is-selected')).toHaveLength(2)
    await wrapper.findAll('button').find(button => button.text().includes('生成 2 个'))!.trigger('click')
    expect(wrapper.emitted('generate')?.[0]?.[0]).toMatchObject({ assetIds: [1], variantIds: [41] })
    const base = wrapper.findAll('.batch-asset').find(row => row.text().includes('已完成角色') && row.text().includes('基础形象'))!
    const completed = wrapper.findAll('.batch-asset').find(row => row.text().includes('已完成角色 · 成年'))!
    expect(base.find('input').attributes('disabled')).toBeUndefined()
    expect(completed.find('input').attributes('disabled')).toBeUndefined()
    expect(base.text()).toContain('已生成')
    expect(completed.text()).toContain('已生成')
  })

  it('全选包含所有缺图形态，并允许取消单个形态', async () => {
    const wrapper = await mountDialog()
    await wrapper.setProps({ assets: [{ ...assets[0]!, variants: [
      { id: 11, asset_id: 1, name: '战斗', images: [], created_at: '', updated_at: '' },
      { id: 12, asset_id: 1, name: '日常', images: [], created_at: '', updated_at: '' },
    ] }] })
    await wrapper.findAll('button').find(button => button.text() === '全选')!.trigger('click')
    expect(wrapper.findAll('.batch-asset.is-selected')).toHaveLength(3)
    await wrapper.findAll('.batch-asset input')[1]!.setValue(false)
    await wrapper.findAll('button').find(button => button.text().includes('生成 2 个'))!.trigger('click')
    expect(wrapper.emitted('generate')?.[0]?.[0]).toMatchObject({ assetIds: [1], variantIds: [12] })
  })

  it('只禁用正在生成的目标，其他缺图形态仍可选择与重试', async () => {
    const wrapper = await mountDialog()
    await wrapper.setProps({
      assets: [{ ...assets[0]!, variants: [
        { id: 11, asset_id: 1, name: '战斗', images: [], created_at: '', updated_at: '' },
        { id: 12, asset_id: 1, name: '日常', images: [], created_at: '', updated_at: '' },
      ] }], generatingIds: new Set([1]), generatingTargets: new Set(['variant:11']), failedTargets: new Set(['variant:12']),
    })
    await wrapper.findAll('.batch-type')[0]!.get('input').setValue(true)
    expect(wrapper.findAll('.batch-asset.is-selected')).toHaveLength(2)
    const rows = wrapper.findAll('.batch-asset')
    expect(rows[1]!.text()).toContain('生成中')
    expect(rows[1]!.get('input').attributes('disabled')).toBeDefined()
    expect(rows[2]!.text()).toContain('上次失败，可重试')
    await rows[0]!.get('input').setValue(false)
    expect(rows[0]!.get('input').element).toHaveProperty('checked', true)
    expect(wrapper.findAll('.batch-asset')[0]!.text()).toContain('自动加入的参考图')
    await wrapper.findAll('button').find(button => button.text().includes('生成 2 个'))!.trigger('click')
    expect(wrapper.emitted('generate')?.[0]?.[0]).toMatchObject({ assetIds: [], variantIds: [12] })
  })
  it('选择衍生形态时展示主图依赖，等待与生成状态分开', async () => {
    const wrapper = await mountDialog()
    await wrapper.setProps({ assets: [{ ...assets[0]!, variants: [
      { id: 11, asset_id: 1, name: '十六年前', images: [], created_at: '', updated_at: '' },
    ] }] })
    await wrapper.findAll('.batch-asset input')[1]!.setValue(true)
    expect(wrapper.findAll('.batch-asset.is-selected')).toHaveLength(2)
    expect(wrapper.findAll('.batch-asset')[0]!.text()).toContain('自动加入的参考图')
    await wrapper.findAll('button').find(button => button.text().includes('生成 2 个'))!.trigger('click')
    expect(wrapper.emitted('generate')?.[0]?.[0]).toMatchObject({ assetIds: [], variantIds: [11] })
    await wrapper.setProps({ generatingTargets: new Set(['variant:11']), waitingTargets: new Set(['variant:11']) })
    expect(wrapper.findAll('.batch-asset')[1]!.text()).toContain('等待参考图')
    expect(wrapper.findAll('button').find(button => button.text().includes('生成 0 个'))!.attributes('disabled')).toBeDefined()
  })

  it.each(['light', 'dark'])('左下角提供场景四视图与单场景切换器并在提交时透传 (%s)', async theme => {
    document.documentElement.dataset.appTheme = theme
    const wrapper = await mountDialog()
    try {
      expect(wrapper.find('[data-test="batch-scene-layout-switch"]').exists()).toBe(true)
      expect(wrapper.get('[data-test="batch-scene-layout-four"]').attributes('aria-pressed')).toBe('true')
      expect(wrapper.get('[data-test="batch-scene-layout-four"]').classes()).toContain('is-active')
      expect(wrapper.get('[data-test="batch-scene-layout-single"]').attributes('aria-pressed')).toBe('false')

      await wrapper.get('[data-test="batch-scene-layout-single"]').trigger('click')
      expect(wrapper.get('[data-test="batch-scene-layout-single"]').attributes('aria-pressed')).toBe('true')
      expect(wrapper.get('[data-test="batch-scene-layout-single"]').classes()).toContain('is-active')
      expect(wrapper.get('[data-test="batch-scene-layout-four"]').attributes('aria-pressed')).toBe('false')

      await wrapper.setProps({ submitting: true })
      expect(wrapper.get('[data-test="batch-scene-layout-four"]').attributes('disabled')).toBeDefined()
      expect(wrapper.get('[data-test="batch-scene-layout-single"]').attributes('disabled')).toBeDefined()
      await wrapper.setProps({ submitting: false })

      await wrapper.findAll('.batch-type')[1]!.get('input').setValue(true)
      await wrapper.findAll('button').find(button => button.text().includes('生成 1 个'))!.trigger('click')
      expect(wrapper.emitted('generate')?.[0]?.[0]).toMatchObject({
        assetIds: [2],
        sceneReferenceLayout: 'scene_single_view',
      })
    } finally {
      wrapper.unmount()
      delete document.documentElement.dataset.appTheme
    }
  })

  it.each(['light', 'dark'])('支持单选已生成项目及开启包含已生成后全选或按类重新生成 (%s)', async theme => {
    document.documentElement.dataset.appTheme = theme
    const wrapper = await mountDialog()
    try {
      await wrapper.setProps({
        assets: [
          { ...assets[3]!, variants: [{ id: 42, asset_id: 4, name: '成年', images: ['/adult.png'], created_at: '', updated_at: '' }] },
          { id: 5, novel_id: 9, asset_type: AssetTypeEnum.SCENE, canonical_name: '已完成场景', main_image: '/scene.png', created_at: '', updated_at: '' },
          { id: 6, novel_id: 9, asset_type: AssetTypeEnum.ITEM, canonical_name: '生成中已出图道具', main_image: '/item.png', created_at: '', updated_at: '' },
        ],
        generatingIds: new Set([6]),
        generatingTargets: new Set(['asset:6']),
      })

      const rows = wrapper.findAll('.batch-asset')
      // 生成中即使已有旧图，仍然不可选且优先显示生成中
      expect(rows[3]!.text()).toContain('生成中')
      expect(rows[3]!.get('input').attributes('disabled')).toBeDefined()

      // 未开启「批量选择包含已生成」时，也可以直接单选已完成项目重新生成，且不牵连未选中的基础形象
      await wrapper.findAll('.batch-asset input')[1]!.setValue(true)
      expect(wrapper.findAll('.batch-asset')[1]!.text()).toContain('将重新生成')
      expect(wrapper.findAll('.batch-asset input')[0]!.element).toHaveProperty('checked', false)

      // 此时按类型（场景）原本不可用，勾选「批量选择包含已生成」后可整类及全选
      expect(wrapper.findAll('.batch-type')[1]!.get('input').attributes('disabled')).toBeDefined()
      await wrapper.get('[data-test="batch-include-completed"]').setValue(true)
      expect(wrapper.findAll('.batch-type')[1]!.get('input').attributes('disabled')).toBeUndefined()

      await wrapper.findAll('button').find(button => button.text() === '全选')!.trigger('click')
      expect(wrapper.findAll('.batch-asset.is-selected')).toHaveLength(3)

      await wrapper.findAll('button').find(button => button.text().includes('生成 3 个'))!.trigger('click')
      expect(wrapper.emitted('generate')?.[0]?.[0]).toMatchObject({
        assetIds: [4, 5],
        variantIds: [42],
        regenerateExisting: true,
      })
    } finally {
      wrapper.unmount()
      delete document.documentElement.dataset.appTheme
    }
  })

})
