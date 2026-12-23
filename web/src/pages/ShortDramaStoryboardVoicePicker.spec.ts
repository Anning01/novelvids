import { createPinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import ShortDramaStoryboardPage from './ShortDramaStoryboardPage.vue'
import AppButton from '@/components/AppButton.vue'
import SceneAssetVariantPicker from '@/components/SceneAssetVariantPicker.vue'
import ImageLightbox from '@/components/ImageLightbox.vue'
import ScenePromptEditor from '@/components/ScenePromptEditor.vue'
import { api } from '@/api'
import { AssetTypeEnum } from '@/types'
import type { Asset, AssetVariant, AudioReference } from '@/types'

vi.mock('@/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api')>()
  return {
    ...actual,
    api: {
      ...actual.api,
      novelMeta: vi.fn(),
      chapters: vi.fn(),
      videoGenerationModels: vi.fn(),
      workbenchBootstrap: vi.fn(),
      audioReferences: vi.fn(),
      updateAsset: vi.fn(),
      updateAssetVariant: vi.fn(),
      updateScene: vi.fn(),
    },
  }
})

const chapter = {
  id: 348,
  novel_id: 8,
  number: 1,
  name: '第一章',
  content: '章节内容',
  created_at: '',
  updated_at: '',
}

const variant: AssetVariant = {
  id: 101,
  asset_id: 10,
  name: '退休形态',
  chapter_numbers: [1],
  images: [],
  metadata: {
    voice: '老头声音',
    voice_reference_id: 2,
    editor_form: { age_group: '老年', voice: '老头声音', voice_reference_id: 2 },
  },
  created_at: '',
  updated_at: '',
}

const character: Asset = {
  id: 10,
  novel_id: 8,
  asset_type: AssetTypeEnum.PERSON,
  canonical_name: '总工程师',
  source_chapters: [1],
  main_image: '/media/assets/chief.png',
  main_image_thumbnail: '/media/assets/derivatives/chief-thumbnail.webp',
  main_image_preview: '/media/assets/derivatives/chief-preview.webp',
  metadata: { voice: '儒雅逸辰', voice_reference_id: 1 },
  variants: [variant],
  created_at: '',
  updated_at: '',
}

const selectedVoice: AudioReference = {
  id: 9,
  nickname: '沉稳男声',
  gender: '男',
  audio_url: '/media/voice.mp3',
  avatar_url: '',
  asset_id: '',
  is_active: true,
  created_at: '',
  updated_at: '',
}

const currentVoice: AudioReference = {
  ...selectedVoice,
  id: 2,
  nickname: '老头声音',
  audio_url: '/media/current-voice.mp3',
}

const AudioReferencePickerStub = defineComponent({
  name: 'AudioReferencePicker',
  props: {
    open: Boolean,
    selectedId: { type: Number, default: null },
    novelId: { type: Number, default: undefined },
  },
  emits: ['close', 'choose'],
  template: '<div v-if="open" data-testid="audio-reference-picker" />',
})

function bootstrap(assetVariantId: number | null | Array<number | null>) {
  return {
    code: 0,
    message: 'ok',
    data: {
      chapter,
      assets: [character],
      scenes: [{
        id: 201,
        chapter_id: chapter.id,
        sequence: 1,
        description: '办公室里的对话',
        prompt: '@总工程师开口说话',
        duration: 6,
        asset_ids: [character.id],
        metadata: { asset_variant_ids: { [character.id]: assetVariantId } },
        created_at: '',
        updated_at: '',
      }],
      videos: {},
    },
  }
}

async function mountPage() {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ path: '/create/short-drama/storyboard/:projectId', component: ShortDramaStoryboardPage }],
  })
  await router.push('/create/short-drama/storyboard/8?chapter=348')
  await router.isReady()
  return mount(ShortDramaStoryboardPage, {
    global: {
      plugins: [router, createPinia()],
      components: { AppButton },
      stubs: {
        Teleport: true,
        ImageLightbox: true,
        AudioReferencePicker: AudioReferencePickerStub,
        ShortDramaWorkspaceShell: { template: '<div><slot name="header-end" /><slot /></div>' },
      },
    },
  })
}

function openVoicePicker(wrapper: Awaited<ReturnType<typeof mountPage>>) {
  const picker = wrapper.findAllComponents(AudioReferencePickerStub).find(item => item.props('open'))
  if (!picker) throw new Error('音色选择器未打开')
  return picker
}

describe('分镜角色音色选择', () => {
  it.each([AssetTypeEnum.PERSON, AssetTypeEnum.SCENE, AssetTypeEnum.ITEM])('passes all project assets and chapter number to picker so cross-episode variants remain selectable (%s)', async assetType => {
    const response = bootstrap(null)
    const current = { ...character, asset_type: assetType, variants: [variant,
      { ...variant, id: 102, name: '第二章形态', chapter_numbers: [2] },
      { ...variant, id: 103, name: '未关联形态', chapter_numbers: [] }] }
    const historical = { ...character, id: 11, asset_type: assetType, canonical_name: '旧镜头资产', source_chapters: [2], is_global: true,
      variants: [{ ...variant, id: 201, asset_id: 11, name: '旧形态', chapter_numbers: [2] }] }
    response.data.assets = [current, historical, { ...historical, id: 12, source_chapters: [], canonical_name: '未关联资产' }]
    response.data.scenes[0]!.asset_ids = [historical.id]
    response.data.scenes[0]!.metadata.asset_variant_ids = { [historical.id]: 201 }
    response.data.scenes[0]!.prompt = '@{旧镜头资产}'
    vi.mocked(api.workbenchBootstrap).mockResolvedValue(response as never)
    const wrapper = await mountPage()
    await flushPromises()
    const pickers = wrapper.findAllComponents(SceneAssetVariantPicker)
    const picker = pickers.find(item => item.props('assets').some(asset => asset.id === current.id))!
    expect(picker.props('chapterNumber')).toBe(1)
    expect(picker.props('assets').map(asset => asset.id)).toEqual([current.id, historical.id, 12])
    expect(picker.props('assets')[0]!.variants?.map(form => form.id)).toEqual([variant.id, 102, 103])
    expect(picker.props('selectedAssetIds')).toEqual([historical.id])
    expect(wrapper.findAll('.asset-name-button').map(item => item.text())).toEqual(['旧镜头资产 · 旧形态'])
    expect(response.data.assets[0]!.variants).toHaveLength(3)
    wrapper.unmount()
  })

  it('renders and preserves a qualified form reference restored from MCP metadata', async () => {
    const response = bootstrap(variant.id)
    response.data.assets = [{ ...character, variants: [{ ...variant, images: ['/media/imported-form.png'] }] }]
    response.data.scenes[0]!.prompt = '@{总工程师#退休形态}伸手，随后@{总工程师#退休形态}转身。'
    vi.mocked(api.workbenchBootstrap).mockResolvedValue(response as never)
    const wrapper = await mountPage()
    await flushPromises()
    const editor = wrapper.findComponent(ScenePromptEditor)
    const tokens = editor.findAll('[data-mention-kind="person"]')
    expect(tokens).toHaveLength(2)
    expect(tokens.map(token => token.attributes('data-syntax'))).toEqual(['@{总工程师#退休形态}', '@{总工程师#退休形态}'])
    expect(tokens[0]!.get('img').attributes('src')).toBe('/media/imported-form.png')
    await editor.get('.scene-prompt-editor__input').trigger('input')
    expect(editor.emitted('update:modelValue')).toBeUndefined()
    wrapper.unmount()
  })
  it('restores multiple forms as separate rows and saves the remaining forms after one is unchecked', async () => {
    const response = bootstrap([null, variant.id, 102])
    response.data.assets = [{ ...character, variants: [variant, { ...variant, id: 102, name: '少年形态', metadata: {} }] }]
    vi.mocked(api.workbenchBootstrap).mockResolvedValue(response as never)
    vi.mocked(api.updateScene).mockImplementation(async (_id, patch) => ({ code: 0, message: '', data: { ...response.data.scenes[0]!, ...patch } }))
    const wrapper = await mountPage()
    await flushPromises()
    expect(wrapper.findAll('.asset-name-button').map(row => row.text())).toEqual(['总工程师', '总工程师 · 退休形态', '总工程师 · 少年形态'])
    const options = wrapper.findComponent(ScenePromptEditor).props('options')
    expect(options.map(option => option.syntax)).toEqual(expect.arrayContaining(['@{总工程师}', '@{总工程师#退休形态}', '@{总工程师#少年形态}']))
    const picker = wrapper.findAllComponents(SceneAssetVariantPicker)[0]!
    picker.vm.$emit('select', { assetId: character.id, variantId: variant.id, selected: false })
    await flushPromises()
    expect(wrapper.findAll('.asset-name-button').map(row => row.text())).toEqual(['总工程师', '总工程师 · 少年形态'])
    await vi.waitFor(() => expect(api.updateScene).toHaveBeenCalled(), { timeout: 1500 })
    expect(vi.mocked(api.updateScene).mock.lastCall?.[1]).toMatchObject({ asset_ids: [character.id], metadata: { asset_variant_ids: { [character.id]: [null, 102] } } })
    wrapper.unmount()
  })
  beforeEach(() => {
    vi.clearAllMocks()
    sessionStorage.clear()
    vi.mocked(api.novelMeta).mockResolvedValue({
      code: 0,
      message: 'ok',
      data: {
        id: 8,
        name: '雾城',
        author: 'Agent 创建',
        description: 'Agent 模式 · 9:16 · 720p · 写实通用',
        total_chapters: 1,
        content_length: 10,
        created_at: '',
        updated_at: '',
      },
    })
    vi.mocked(api.chapters).mockResolvedValue({
      code: 0,
      message: 'ok',
      data: { items: [chapter], pagination: { total: 1, page: 1, page_size: 100, pages: 1 } },
    } as never)
    vi.mocked(api.videoGenerationModels).mockResolvedValue({ code: 0, message: 'ok', data: [] } as never)
    vi.mocked(api.workbenchBootstrap).mockResolvedValue(bootstrap(variant.id) as never)
    vi.mocked(api.audioReferences).mockResolvedValue({
      code: 0,
      message: 'ok',
      data: { items: [currentVoice], pagination: { total: 1, page: 1, page_size: 24, pages: 1 } },
    })
  })

  it.each([2, 9])('counts narrator and selected variant voices once per reference and blocks excess audio (%s)', async narratorId => {
    const novel = await api.novelMeta(8)
    vi.mocked(api.novelMeta).mockResolvedValue({
      ...novel, data: { ...novel.data, narrator_audio_reference_id: narratorId },
    })
    const response = bootstrap(variant.id)
    response.data.scenes[0]!.prompt = '@{总工程师}（平静）：你好。\n旁白（平静）：他终于开口。'
    vi.mocked(api.workbenchBootstrap).mockResolvedValue(response as never)
    vi.mocked(api.videoGenerationModels).mockResolvedValue({ code: 0, message: 'ok', data: [{
      config_id: 7, name: 'Test video', model: 'test', model_type: 'minimax_h3_autodl', concurrency: 1,
      capabilities: {
        resolutions: ['720p'], default_resolution: '720p', aspect_ratios: ['16:9'],
        aspect_ratios_by_mode: { reference: ['16:9'] }, default_aspect_ratio: '16:9',
        output_formats: ['mp4'], default_output_format: 'mp4', generation_modes: ['reference'],
        supports_audio: true, default_generate_audio: true, duration_min: 1, duration_max: 15,
        max_reference_images: 9, max_reference_videos: 0, max_reference_audios: 1,
        reference_audio_duration_min: 2, reference_audio_duration_max: 15, reference_audio_total_duration_max: 15,
        reference_image_formats: ['jpg'], reference_video_formats: [],
      },
    }] } as never)
    vi.mocked(api.audioReferences).mockImplementation(async (_page, _search, filters) => ({
      code: 0, message: 'ok', data: {
        items: [{ ...currentVoice, id: filters?.id as number, duration: 5 }],
        pagination: { total: 1, page: 1, page_size: 24, pages: 1 },
      },
    }))
    const wrapper = await mountPage()
    await flushPromises()
    const bar = wrapper.getComponent({ name: 'SceneReferenceMediaBar' })
    expect(bar.props('audioDurations')).toHaveLength(narratorId === 2 ? 1 : 2)
    expect(bar.text()).toContain(narratorId === 2 ? '音频 1/1' : '音频 2/1')
    if (narratorId === 9) {
      expect(bar.get('[role="alert"]').text()).toContain('参考音频超过 1 个')
      expect(wrapper.get('[aria-label="生成视频"]').attributes('disabled')).toBeDefined()
    }
    wrapper.unmount()
  })

  it('opens the shot gallery from pictures and the replacement picker only from names', async () => {
    const response = bootstrap([null, variant.id])
    const location = { ...character, id: 11, asset_type: AssetTypeEnum.SCENE, canonical_name: '办公室', main_image: '/office.jpg', main_image_thumbnail: '', angle_image_1_thumbnail: '/side-thumb.jpg', variants: [] }
    const prop = { ...location, id: 12, asset_type: AssetTypeEnum.ITEM, canonical_name: '钥匙', main_image: '/key.jpg' }
    response.data.assets.push(location, prop)
    response.data.scenes[0]!.asset_ids.push(location.id, prop.id)
    vi.mocked(api.workbenchBootstrap).mockResolvedValue(response as never)
    const wrapper = await mountPage()
    try {
      await flushPromises()
      const cards = wrapper.findAll('.selected-assets article')
      expect(cards).toHaveLength(4)
      expect(cards[2]!.get('.asset-thumb img').attributes('src')).toBe(location.main_image)
      expect(cards[1]!.get('.asset-thumb').attributes('disabled')).toBeDefined()
      for (const i of [0, 2, 3]) {
        const card = cards[i]!
        const name = card.get('.asset-name-button')
        expect(card.find('.asset-voice-button').exists()).toBe(i === 0)
        expect(card.get('.scene-asset-actions__trigger').attributes('aria-label')).toContain(name.text())
        await card.get('button.asset-thumb').trigger('click')
        const viewer = wrapper.findAllComponents(ImageLightbox).find(item => item.props('open'))!
        expect(viewer.props('src')).toBe([character.main_image, '', location.main_image, prop.main_image][i])
        expect(viewer.props('images')?.map(image => image.src)).toEqual([character.main_image, location.main_image, prop.main_image])
        expect(name.attributes('aria-expanded')).toBe('false')
        viewer.vm.$emit('close')
        await name.trigger('click')
        expect(name.attributes('aria-expanded')).toBe('true')
        expect(wrapper.findAllComponents(ImageLightbox).some(item => item.props('open'))).toBe(false)
        await name.trigger('click')
      }
    } finally { wrapper.unmount() }
  })

  it('分镜侧栏使用缩略图而不是直接加载资产原图', async () => {
    vi.mocked(api.workbenchBootstrap).mockResolvedValue(bootstrap(null) as never)
    const wrapper = await mountPage()
    await flushPromises()

    const thumbnail = wrapper.get<HTMLImageElement>('.selected-asset-row .asset-thumb img')
    expect(thumbnail.attributes('src')).toBe('/media/assets/derivatives/chief-thumbnail.webp')
    expect(thumbnail.attributes('loading')).toBe('lazy')
    expect(thumbnail.attributes('decoding')).toBe('async')
    await thumbnail.trigger('error')
    expect(thumbnail.attributes('src')).toBe(character.main_image)
    wrapper.unmount()
  })

  it('点击当前衍生形态的音色后打开项目音频库，并立即保存到该形态', async () => {
    const updatedVariant: AssetVariant = {
      ...variant,
      metadata: {
        ...variant.metadata,
        voice: selectedVoice.nickname,
        voice_reference_id: selectedVoice.id,
        editor_form: { age_group: '老年', voice: selectedVoice.nickname, voice_reference_id: selectedVoice.id },
      },
    }
    vi.mocked(api.updateAssetVariant).mockResolvedValue({ code: 0, message: 'ok', data: updatedVariant })

    const wrapper = await mountPage()
    await flushPromises()
    expect(wrapper.text()).toContain('【角色 / 道具 / 场景引用】')
    expect(wrapper.text()).toContain('角色音色参考：')
    expect(wrapper.text()).toContain('不得复述样本原话')
    expect(wrapper.get('[data-mention-kind="audio"]').text()).toContain('音频1 · 老头声音')
    await wrapper.get('button[aria-label="为总工程师 · 退休形态更换音色"]').trigger('click')

    const picker = openVoicePicker(wrapper)
    expect(picker.props()).toMatchObject({ open: true, selectedId: 2, novelId: 8 })
    picker.vm.$emit('choose', selectedVoice)
    await flushPromises()

    expect(api.updateAssetVariant).toHaveBeenCalledWith(10, 101, {
      metadata: expect.objectContaining({
        voice: '沉稳男声',
        voice_reference_id: 9,
        editor_form: expect.objectContaining({
          age_group: '老年',
          voice: '沉稳男声',
          voice_reference_id: 9,
        }),
      }),
    })
    expect(api.updateAsset).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('沉稳男声')
    expect(picker.props('open')).toBe(false)
  })

  it('当前选择主形象时只保存主形象音色', async () => {
    vi.mocked(api.workbenchBootstrap).mockResolvedValue(bootstrap(null) as never)
    vi.mocked(api.updateAsset).mockResolvedValue({
      code: 0,
      message: 'ok',
      data: {
        ...character,
        metadata: { voice: selectedVoice.nickname, voice_reference_id: selectedVoice.id },
      },
    })

    const wrapper = await mountPage()
    await flushPromises()
    await wrapper.get('button[aria-label="为总工程师更换音色"]').trigger('click')
    const picker = openVoicePicker(wrapper)
    expect(picker.props('selectedId')).toBe(1)
    picker.vm.$emit('choose', selectedVoice)
    await flushPromises()

    expect(api.updateAsset).toHaveBeenCalledWith(10, {
      metadata: expect.objectContaining({ voice: '沉稳男声', voice_reference_id: 9 }),
    })
    expect(api.updateAssetVariant).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('沉稳男声')
  })
})
