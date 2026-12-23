import { mount } from '@vue/test-utils'
import { afterEach, describe, expect, it } from 'vitest'
import SceneAssetVariantPicker from './SceneAssetVariantPicker.vue'
import { AssetTypeEnum, type Asset } from '@/types'

const assets: Asset[] = [
  {
    id: 1,
    novel_id: 7,
    asset_type: AssetTypeEnum.PERSON,
    canonical_name: '艾伦',
    aliases: ['团长'],
    main_image: '/media/eren-base.png',
    main_image_thumbnail: '/media/derivatives/eren-base-thumbnail.webp',
    variants: [
      {
        id: 11,
        asset_id: 1,
        name: '日常便装与义肢',
        description: '受伤后的便装形态',
        images: ['/media/eren-injured.png'],
        image_thumbnails: ['/media/derivatives/eren-injured-thumbnail.webp'],
        created_at: '',
        updated_at: '',
      },
    ],
    created_at: '',
    updated_at: '',
  },
  {
    id: 2,
    novel_id: 7,
    asset_type: AssetTypeEnum.PERSON,
    canonical_name: '雷恩',
    variants: [],
    created_at: '',
    updated_at: '',
  },
]

afterEach(() => {
  document.body.innerHTML = ''
})

describe('SceneAssetVariantPicker', () => {
  it('shows both base and derived forms checked and deselects only the requested form', async () => {
    const wrapper = mount(SceneAssetVariantPicker, {
      props: { open: true, anchorId: 'missing', label: '出镜角色', assets, selectedAssetIds: [1], selectedVariantIds: { 1: [null, 11] } },
      global: { stubs: { Teleport: true } },
    })
    const buttons = wrapper.findAll('.scene-asset-variant-picker__variants button')
    expect(buttons.map(button => button.attributes('aria-pressed'))).toEqual(['true', 'true'])
    await buttons[1]!.trigger('click')
    expect(wrapper.emitted('select')?.[0]).toEqual([{ assetId: 1, variantId: 11, selected: false }])
  })
  it('shows asset subjects and their variants in separate columns', () => {
    const wrapper = mount(SceneAssetVariantPicker, {
      props: {
        open: true,
        anchorId: 'missing-test-anchor',
        label: '出镜角色',
        assets,
        selectedAssetIds: [],
        selectedVariantIds: {},
      },
      global: { stubs: { Teleport: true } },
    })

    expect(wrapper.text()).toContain('艾伦')
    expect(wrapper.text()).toContain('1 个衍生状态')
    expect(wrapper.text()).toContain('基础形态')
    expect(wrapper.text()).toContain('艾伦 · 日常便装与义肢')
  })

  it('uses the original image when a generated thumbnail is unavailable', async () => {
    const wrapper = mount(SceneAssetVariantPicker, {
      props: { open: true, anchorId: 'missing-test-anchor', label: '出镜角色', assets, selectedAssetIds: [], selectedVariantIds: {} },
      global: { stubs: { Teleport: true } },
    })
    const image = wrapper.get('nav .scene-asset-variant-picker__thumb img')
    await image.trigger('error')
    expect(image.attributes('src')).toBe('/media/eren-base.png')
  })

  it('emits the concrete asset variant selection and can deselect it', async () => {
    const wrapper = mount(SceneAssetVariantPicker, {
      props: {
        open: true,
        anchorId: 'missing-test-anchor',
        label: '出镜角色',
        assets,
        selectedAssetIds: [],
        selectedVariantIds: {},
      },
      global: { stubs: { Teleport: true } },
    })

    const variantButton = wrapper.findAll('.scene-asset-variant-picker__variants button')[1]!
    await variantButton.trigger('click')
    expect(wrapper.emitted('select')).toEqual([[{ assetId: 1, variantId: 11, selected: true }]])

    await wrapper.setProps({ selectedAssetIds: [1], selectedVariantIds: { 1: 11 } })
    await variantButton.trigger('click')
    expect(wrapper.emitted('select')?.[1]).toEqual([{ assetId: 1, variantId: 11, selected: false }])
  })

  it('shows the resolved derived state as selected instead of highlighting the base form', () => {
    const wrapper = mount(SceneAssetVariantPicker, {
      props: {
        open: true,
        anchorId: 'missing-test-anchor',
        label: '出镜角色',
        assets,
        selectedAssetIds: [1],
        selectedVariantIds: { 1: 11 },
        initialAssetId: 1,
        selectionMode: 'replace',
      },
      global: { stubs: { Teleport: true } },
    })

    const subjectThumbnail = wrapper.get('.scene-asset-variant-picker nav img')
    const [baseButton, derivedButton] = wrapper.findAll('.scene-asset-variant-picker__variants button')
    expect(subjectThumbnail.attributes('src')).toBe('/media/derivatives/eren-injured-thumbnail.webp')
    expect(baseButton!.get('img').attributes('src')).toBe('/media/derivatives/eren-base-thumbnail.webp')
    expect(baseButton!.classes()).not.toContain('is-selected')
    expect(derivedButton!.classes()).toContain('is-selected')
    expect(derivedButton!.find('.scene-asset-variant-picker__check svg').exists()).toBe(true)
  })

  it('searches aliases and variant names and closes with Escape', async () => {
    const wrapper = mount(SceneAssetVariantPicker, {
      props: {
        open: true,
        anchorId: 'missing-test-anchor',
        label: '出镜角色',
        assets,
        selectedAssetIds: [],
        selectedVariantIds: {},
      },
      global: { stubs: { Teleport: true } },
    })

    await wrapper.get('input[type="search"]').setValue('义肢')
    expect(wrapper.text()).toContain('艾伦')
    expect(wrapper.text()).not.toContain('雷恩')

    await wrapper.get('input[type="search"]').trigger('keydown', { key: 'Escape' })
    expect(wrapper.emitted('close')).toHaveLength(1)
  })

  it('always selects one result in replacement mode instead of toggling it off', async () => {
    const wrapper = mount(SceneAssetVariantPicker, {
      props: {
        open: true,
        anchorId: 'missing-test-anchor',
        label: '出镜角色',
        assets,
        selectedAssetIds: [1],
        selectedVariantIds: { 1: null },
        initialAssetId: 1,
        selectionMode: 'replace',
        placement: 'below',
      },
      global: { stubs: { Teleport: true } },
    })

    expect(wrapper.get('[role="dialog"]').attributes('aria-label')).toBe('替换出镜角色及衍生状态')
    expect(wrapper.get('input[type="search"]').attributes('placeholder')).toBe('搜索替换出镜角色或衍生状态')
    await wrapper.findAll('.scene-asset-variant-picker__variants button')[0]!.trigger('click')
    expect(wrapper.emitted('select')).toEqual([[{ assetId: 1, variantId: null, selected: true }]])
  })

  it('shows an empty disabled placeholder for a derived variant without an image', async () => {
    const assetsWithEmptyVariant: Asset[] = [{
      ...assets[0]!,
      variants: [
        ...assets[0]!.variants!,
        {
          id: 12,
          asset_id: 1,
          name: '练气期',
          description: '尚未生成的形态',
          images: [],
          created_at: '',
          updated_at: '',
        },
      ],
    }]
    const wrapper = mount(SceneAssetVariantPicker, {
      props: {
        open: true,
        anchorId: 'missing-test-anchor',
        label: '出镜角色',
        assets: assetsWithEmptyVariant,
        selectedAssetIds: [],
        selectedVariantIds: {},
      },
      global: { stubs: { Teleport: true } },
    })

    const emptyVariantButton = wrapper.findAll('.scene-asset-variant-picker__variants button')
      .find(button => button.text().includes('练气期'))!
    expect(emptyVariantButton.attributes('disabled')).toBeDefined()
    expect(emptyVariantButton.attributes('aria-disabled')).toBe('true')
    expect(emptyVariantButton.classes()).toContain('is-unavailable')
    expect(emptyVariantButton.text()).toContain('尚未生成')
    expect(emptyVariantButton.find('.scene-asset-variant-picker__thumb img').exists()).toBe(false)
    expect(emptyVariantButton.find('.scene-asset-variant-picker__thumb').text()).toBe('')

    await emptyVariantButton.trigger('click')
    expect(wrapper.emitted('select')).toBeUndefined()
  })

  it('shows all variants with current-episode variants prioritized and allows selecting cross-episode variants', async () => {
    const crossEpisodeAssets: Asset[] = [
      {
        ...assets[0]!,
        source_chapters: [1],
        variants: [
          {
            id: 21,
            asset_id: 1,
            name: '南山车祸重伤血衣态',
            description: '重伤血衣形态',
            chapter_numbers: [3, 8, 11],
            images: ['/media/bloody.png'],
            created_at: '',
            updated_at: '',
          },
          {
            id: 22,
            asset_id: 1,
            name: '海边洁白婚纱礼服态',
            chapter_numbers: [1],
            images: [],
            created_at: '',
            updated_at: '',
          },
        ],
      },
      {
        ...assets[1]!,
        source_chapters: [3],
        variants: [
          {
            id: 31,
            asset_id: 2,
            name: '第三集形态',
            chapter_numbers: [3],
            images: ['/media/other.png'],
            created_at: '',
            updated_at: '',
          },
        ],
      },
    ]

    const wrapper = mount(SceneAssetVariantPicker, {
      props: {
        open: true,
        anchorId: 'missing-test-anchor',
        label: '出镜角色',
        assets: crossEpisodeAssets,
        chapterNumber: 1,
        selectedAssetIds: [1],
        selectedVariantIds: { 1: null },
        initialAssetId: 1,
        selectionMode: 'replace',
      },
      global: { stubs: { Teleport: true } },
    })

    // Default scope shows current-episode assets; all variants of active asset are listed with 本集 first
    expect(wrapper.findAll('nav button').map(btn => btn.text())).toHaveLength(1)
    expect(wrapper.get('nav button').text()).toContain('2 个衍生状态')

    const variantButtons = wrapper.findAll('.scene-asset-variant-picker__variants button')
    expect(variantButtons).toHaveLength(3)
    expect(variantButtons[1]!.text()).toContain('海边洁白婚纱礼服态')
    expect(variantButtons[1]!.text()).toContain('本集')
    expect(variantButtons[2]!.text()).toContain('南山车祸重伤血衣态')
    expect(variantButtons[2]!.attributes('disabled')).toBeUndefined()

    await variantButtons[2]!.trigger('click')
    expect(wrapper.emitted('select')).toEqual([[{ assetId: 1, variantId: 21, selected: true }]])

    // Switching scope to 全部 reveals assets from other episodes
    const scopeButtons = wrapper.findAll('.scene-asset-variant-picker__scope button')
    expect(scopeButtons.map(btn => btn.text())).toEqual(['本集', '全部'])
    await scopeButtons[1]!.trigger('click')
    expect(wrapper.findAll('nav button')).toHaveLength(2)
    expect(wrapper.findAll('nav button')[1]!.text()).toContain('雷恩')

    // Searching in 本集 scope still finds assets from other episodes
    await scopeButtons[0]!.trigger('click')
    expect(wrapper.findAll('nav button')).toHaveLength(1)
    await wrapper.get('input[type="search"]').setValue('雷恩')
    expect(wrapper.findAll('nav button')).toHaveLength(1)
    expect(wrapper.get('nav button').text()).toContain('雷恩')
  })
})
