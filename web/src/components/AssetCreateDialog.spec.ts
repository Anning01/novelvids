import { flushPromises, mount } from '@vue/test-utils'
import { parse } from '@vue/compiler-sfc'
import { beforeEach, expect, it, vi } from 'vitest'
import { api } from '@/api'
import MaterialMentionInput from '@/features/workbench/components/MaterialMentionInput.vue'
import CatalogResourcePicker from '@/features/resource-library/CatalogResourcePicker.vue'
import { catalogApi } from '@/features/resource-library/catalog'
import AppSelect from './AppSelect.vue'
import { AssetTypeEnum, TaskStatusEnum, type Asset, type AssetVariant, type AudioReference, type DigitalHuman, type ImageGenerationModel, type PaginationResponse } from '@/types'
import AppButton from './AppButton.vue'
import AssetCreateDialog from './AssetCreateDialog.vue'
import AudioReferencePicker from './AudioReferencePicker.vue'
import EpisodeSelectionPicker from './EpisodeSelectionPicker.vue'
import ImageAnnotationEditor from './ImageAnnotationEditor.vue'
import assetDialogSource from './AssetCreateDialog.vue?raw'
import annotationEditorSource from './ImageAnnotationEditor.vue?raw'
import { appConfirm } from '@/shared/confirmDialog'
vi.mock('@/shared/confirmDialog', () => ({ appConfirm: vi.fn() }))

vi.mock('@/api', () => ({
  mediaUrl: (path?: string | null) => path ?? '',
  persistedMediaRef: (uploaded: { key?: string; url?: string; filename: string }) =>
    uploaded.key || uploaded.url || `/media/${uploaded.filename}`,
  api: {
    imageGenerationModels: vi.fn(),
    digitalHumans: vi.fn(),
    assetLibrary: vi.fn(),
    asset: vi.fn(),
    assetGenerationHistory: vi.fn(),
    deleteFailedAssetGeneration: vi.fn(),
    assetVariants: vi.fn(),
    autoDesignVoice: vi.fn(),
    createAssetVariant: vi.fn(),
    updateAssetVariant: vi.fn(),
    updateAsset: vi.fn(),
    createAsset: vi.fn(),
    assignAssetVariantToChapter: vi.fn(),
    deleteAssetVariant: vi.fn(),
    generateAsset: vi.fn(),
    task: vi.fn(),
    upload: vi.fn(),
    recordAssetImageEdit: vi.fn(),
    restoreAssetGeneration: vi.fn(),
    referencePromptPreview: vi.fn(),
  },
}))

vi.mock('@/features/resource-library/catalog', async (load) => {
  const original = await load<typeof import('@/features/resource-library/catalog')>()
  return { ...original, catalogApi: { ...original.catalogApi, projects: vi.fn(), projectAssets: vi.fn(), projectCharacters: vi.fn() } }
})

beforeEach(() => {
  vi.mocked(catalogApi.projects).mockResolvedValue({ data: { items: [] } } as never)
  vi.mocked(api.assetGenerationHistory).mockResolvedValue({ code: 0, message: 'ok', data: [] })
  vi.mocked(api.assetVariants).mockResolvedValue({ code: 0, message: 'ok', data: [] })
})

it.each(['light', 'dark'])('filters the character library by project and discards outdated responses (%s)', async theme => {
  document.documentElement.dataset.appTheme = theme
  vi.mocked(api.digitalHumans).mockResolvedValue(digitalHumanPage)
  const empty = { code: 0, message: '', data: { items: [], pagination: { page: 1, pages: 0, page_size: 24, total: 0 } } }
  vi.mocked(api.assetLibrary).mockResolvedValue(empty)
  vi.mocked(api.imageGenerationModels).mockResolvedValue({ code: 0, message: '', data: [] })
  vi.mocked(catalogApi.projects).mockResolvedValue({ ...empty, data: { ...empty.data,
    items: [{ id: 20, name: '第一部作品' }, { id: 21, name: '第二部作品' }] } } as never)
  let finishFirst!: (result: PaginationResponse<Asset>) => void
  const first = { ...editedAsset, id: 80, novel_id: 20, canonical_name: '第一部的人物', main_image: '/media/first.png' }
  const second = { ...editedAsset, id: 81, novel_id: 21, canonical_name: '第二部的人物', main_image: '/media/second.png' }
  vi.mocked(catalogApi.projectCharacters)
    .mockImplementationOnce(() => new Promise(resolve => { finishFirst = resolve }))
    .mockResolvedValueOnce({ ...empty, data: { ...empty.data, items: [second] } })
  const w = mount(AssetCreateDialog, { props: { open: true, kind: 'character', novelId: 9, initialMode: 'library' },
    global: { components: { AppButton }, stubs: { Teleport: true } } })
  await flushPromises()
  await w.findAll('.asset-library nav button').find(button => button.text() === '项目人物')!.trigger('click')
  await flushPromises()
  const picker = w.findAllComponents(AppSelect).find(component => component.props('ariaLabel') === '按项目筛选')!
  expect(picker.props('searchable')).toBe(true)
  expect(picker.props('options')).toContainEqual({ value: '21', label: '第二部作品' })
  picker.vm.$emit('update:modelValue', '20')
  await w.vm.$nextTick()
  expect(w.get('.asset-library [role="status"]').text()).toContain('正在加载')
  picker.vm.$emit('update:modelValue', '21')
  await flushPromises()
  finishFirst({ ...empty, data: { ...empty.data, items: [first] } })
  await flushPromises()
  expect(w.findAll('.asset-library__card').map(card => card.text())).toEqual([`${second.canonical_name}${second.description}`])
  expect(catalogApi.projectCharacters).toHaveBeenNthCalledWith(1, 20)
  expect(catalogApi.projectCharacters).toHaveBeenNthCalledWith(2, 21)
  w.unmount()
  vi.mocked(catalogApi.projectCharacters).mockClear()
  delete document.documentElement.dataset.appTheme
})

it.each(['light', 'dark'])('keeps library originals and falls back to them when editor derivatives are missing (%s)', async theme => {
  document.documentElement.dataset.appTheme = theme
  vi.mocked(api.digitalHumans).mockResolvedValue(digitalHumanPage)
  const source = { ...editedAsset, id: 81, novel_id: 80, canonical_name:'角色库人物',
    main_image:'/media/source.png', main_image_thumbnail:'/media/derivatives/source-thumbnail.webp' }
  const current = { ...editedAsset, main_image:'/media/current.png', main_image_preview:'/media/derivatives/current-preview.webp' }
  vi.mocked(api.assetLibrary).mockResolvedValue({code:0,message:'',data:{items:[source],pagination:{page:1,pages:1,page_size:24,total:1}}})
  vi.mocked(api.imageGenerationModels).mockResolvedValue({code:0,message:'',data:[]})
  vi.mocked(api.asset).mockResolvedValue({code:0,message:'',data:current})
  vi.mocked(api.referencePromptPreview).mockResolvedValue({code:0,message:'',data:{prompt:'用户设定',prompt_language:'zh'}})
  vi.mocked(api.updateAsset).mockResolvedValue({code:0,message:'',data:{...current, main_image:source.main_image}})
  const w = mount(AssetCreateDialog,{props:{open:true,kind:'character',novelId:9,asset:current},global:{components:{AppButton},stubs:{Teleport:true}}})
  await flushPromises()
  const preview = w.get('.asset-generated-preview__viewer img')
  await preview.trigger('error')
  expect(preview.attributes('src')).toBe(current.main_image)
  const baseThumbnail = w.get('.asset-variant-item.is-base img')
  await baseThumbnail.trigger('error')
  expect(baseThumbnail.attributes('src')).toBe(current.main_image)
  await w.findAll('.asset-mode button').find(button => button.text().includes('从角色库选择'))!.trigger('click')
  const libraryCard = w.findAll('.asset-library__card').find(card => card.text().includes(source.canonical_name))!
  expect(libraryCard.get('img').attributes('src')).toBe(source.main_image_thumbnail)
  await libraryCard.trigger('click')
  await w.get('form').trigger('submit')
  await flushPromises()
  expect(api.updateAsset).toHaveBeenCalledWith(current.id,expect.objectContaining({main_image:source.main_image}),expect.anything())
  w.unmount()
  delete document.documentElement.dataset.appTheme
})

it('adds references from the character library, own variants and resources and keeps @ bindings after removal', async () => {
  vi.mocked(api.digitalHumans).mockResolvedValue(digitalHumanPage)
  vi.mocked(api.assetLibrary).mockResolvedValue({code:0,message:'',data:{items:[],pagination:{page:1,pages:0,page_size:24,total:0}}})
  vi.mocked(api.imageGenerationModels).mockResolvedValue({code:0,message:'',data:[imageModel(12,'图生图模型')]})
  const variant: AssetVariant = {id:31,asset_id:7,name:'白衣形态',images:['/media/white.png'],created_at:'',updated_at:''}
  vi.mocked(api.assetVariants).mockResolvedValue({code:0,message:'',data:[variant]})
  vi.mocked(api.asset).mockResolvedValue({code:0,message:'',data:editedAsset})
  vi.mocked(api.referencePromptPreview).mockResolvedValue({code:0,message:'',data:{prompt:'外观设定',prompt_language:'zh'}})
  vi.mocked(api.updateAsset).mockImplementation(async (_id,payload) => ({code:0,message:'',data:{...editedAsset,...payload} as Asset}))
  vi.mocked(api.generateAsset).mockResolvedValue({code:0,message:'',data:{id:'refs',task_type:2,status:TaskStatusEnum.COMPLETED,created_at:''}})
  const w = mount(AssetCreateDialog,{props:{open:true,kind:'character',novelId:9,asset:editedAsset},global:{components:{AppButton},stubs:{Teleport:true,CatalogResourcePicker:true}}})
  await flushPromises()
  await w.findAll('.asset-reference-sources button').find(button => button.text()==='角色库')!.trigger('click')
  await w.get('[aria-label="添加参考：多肉/花卉种植员"]').trigger('click')
  await w.findAll('.asset-reference-sources button').find(button => button.text()==='自身形态')!.trigger('click')
  await w.get('[aria-label="添加参考：白衣形态"]').trigger('click')
  await w.findAll('.asset-reference-sources button').find(button => button.text()==='资源库')!.trigger('click')
  w.getComponent(CatalogResourcePicker).vm.$emit('choose',[{url:'/media/costume.png'}])
  await flushPromises()
  expect(w.findAll('.asset-reference-input__grid figure')).toHaveLength(3)
  await w.get('[aria-label="引用参考图 2"]').trigger('click')
  await flushPromises()
  const editor = w.getComponent(MaterialMentionInput)
  expect(editor.props('modelValue')).toContain('@{参考图2}')
  expect(w.findAll('.workbench-inline-mention')).toHaveLength(1)
  await w.get('[aria-label="移除图生图参考图片 1"]').trigger('click')
  await flushPromises()
  expect(w.getComponent(MaterialMentionInput).props('modelValue')).toContain('@{参考图1}')
  expect(w.getComponent(MaterialMentionInput).props('mentions')[0]!.previewUrl).toBe('/media/white.png')
  await w.findAll('.asset-dialog__footer button').find(button => button.text().includes('生成图片'))!.trigger('click')
  await flushPromises()
  expect(api.generateAsset).toHaveBeenCalledWith(7,undefined,['/media/white.png','/media/costume.png'])
  expect(api.updateAsset).toHaveBeenCalledWith(7,expect.objectContaining({base_traits:expect.stringContaining('@{参考图1}'),metadata:expect.objectContaining({generation_reference_images:['/media/white.png','/media/costume.png']})}),expect.anything())
  w.unmount()
})

it('recovers an older library import whose main image was saved as a thumbnail', async () => {
  const original = { ...editedAsset, id:81, main_image:'/media/old-source.png', main_image_thumbnail:'/media/derivatives/old-source-thumbnail.webp' }
  const current = { ...editedAsset, main_image:original.main_image_thumbnail, metadata:{library_source:'project',source_asset_id:original.id} }
  vi.mocked(api.digitalHumans).mockResolvedValue(digitalHumanPage)
  vi.mocked(api.assetLibrary).mockResolvedValue({code:0,message:'',data:{items:[],pagination:{page:1,pages:0,page_size:24,total:0}}})
  vi.mocked(api.imageGenerationModels).mockResolvedValue({code:0,message:'',data:[]})
  vi.mocked(api.asset).mockImplementation(async id => ({code:0,message:'',data:id === original.id ? original : current}))
  vi.mocked(api.referencePromptPreview).mockResolvedValue({code:0,message:'',data:{prompt:'用户设定',prompt_language:'zh'}})
  const w = mount(AssetCreateDialog,{props:{open:true,kind:'character',novelId:9,asset:current},global:{components:{AppButton},stubs:{Teleport:true}}})
  await flushPromises()
  const preview = w.get('.asset-generated-preview__viewer img')
  await preview.trigger('error')
  expect(preview.attributes('src')).toBe(original.main_image)
  w.unmount()
})

const humans: DigitalHuman[] = [
  {
    id: 1,
    country: '荷兰',
    age: 22,
    gender: '女性',
    occupation: '多肉/花卉种植员',
    asset_id: 'human-one',
    image_url: '/media/human-one.png',
    is_active: true,
    created_at: '2026-07-26T00:00:00.000Z',
    updated_at: '2026-07-26T00:00:00.000Z',
  },
  {
    id: 2,
    country: '南非',
    age: 24,
    gender: '女性',
    occupation: '模特',
    asset_id: 'human-two',
    image_url: '/media/human-two.png',
    is_active: true,
    created_at: '2026-07-26T00:00:00.000Z',
    updated_at: '2026-07-26T00:00:00.000Z',
  },
]

const digitalHumanPage: PaginationResponse<DigitalHuman> = {
  code: 0,
  message: 'ok',
  data: {
    items: humans,
    pagination: { total: humans.length, page: 1, page_size: 24, pages: 1 },
  },
}

const editedAsset: Asset = {
  id: 7,
  novel_id: 9,
  asset_type: AssetTypeEnum.PERSON,
  canonical_name: '李火旺',
  description: '被困在诡异溶洞中的少年，性格偏执。',
  base_traits: `**时代基底**: 架空
**脸型**: 清瘦冷硬
**发型**: 黑发粗麻绳束起
**性别**: 男
**年龄**: 中年，约45岁`,
  metadata: {},
  created_at: '2026-07-26T00:00:00.000Z',
  updated_at: '2026-07-26T00:00:00.000Z',
}

function imageModel(id: number, name: string): ImageGenerationModel {
  return {
    config_id: id,
    name,
    model: `model-${id}`,
    model_type: 'gpt_image_2',
    concurrency: 1,
    capabilities: {
      clarities: ['1K', '2K', '4K'],
      aspect_ratios: ['1:1', '3:2', '2:3'],
      output_formats: ['png', 'jpeg', 'webp'],
      generation_counts: [1],
      default_clarity: '1K',
      default_aspect_ratio: '1:1',
      default_output_format: 'png',
      default_generation_count: 1,
    },
  }
}

it('lists every running image model and hides stopped models', async () => {
  vi.clearAllMocks()
  vi.mocked(api.assetLibrary).mockResolvedValue({
    code: 0,
    message: 'ok',
    data: { items: [], pagination: { total: 0, page: 1, page_size: 24, pages: 0 } },
  })
  vi.mocked(api.imageGenerationModels).mockResolvedValue({
    code: 0,
    message: 'ok',
    data: [imageModel(1, '运行模型 A'), imageModel(2, '运行模型 B')],
  })

  const wrapper = mount(AssetCreateDialog, {
    props: { open: true, kind: 'scene', novelId: 9 },
    global: { components: { AppButton }, stubs: { Teleport: true } },
  })
  await flushPromises()

  await wrapper.get('button[aria-label="选择生图模型"]').trigger('click')
  const options = wrapper.findAll('[role="option"]').map(option => option.text())
  expect(options).toContain('运行模型 A')
  expect(options).toContain('运行模型 B')
  expect(options).not.toContain('停用模型 C')
})

it('keeps the drawer header compact', () => {
  const styles = parse(assetDialogSource).descriptor.styles.map(block => block.content).join('\n')
  expect(styles).toContain('grid-template-columns: 36px 1fr 32px')
  expect(styles).toContain('padding: 11px 18px')
  expect(styles).toContain('width: 36px; height: 36px')
})

it.each(['character', 'scene', 'prop'] as const)('binds a new %s to the current chapter and notifies generation before closing', async kind => {
  vi.clearAllMocks()
  const created = { ...editedAsset, id: 21, asset_type: AssetTypeEnum.SCENE, canonical_name: '办公室' }
  vi.mocked(api.assetLibrary).mockResolvedValue({ code: 0, message: '', data: { items: [], pagination: { total: 0, page: 1, page_size: 24, pages: 0 } } })
  vi.mocked(api.imageGenerationModels).mockResolvedValue({ code: 0, message: '', data: [imageModel(1, '运行模型')] })
  vi.mocked(api.createAsset).mockResolvedValue({ code: 0, message: '', data: created })
  vi.mocked(api.generateAsset).mockResolvedValue({ code: 0, message: '', data: {
    id: 'new-image', task_type: 2, status: TaskStatusEnum.PENDING, created_at: '',
  } })
  const wrapper = mount(AssetCreateDialog, { props: { open: true, kind, novelId: 9, chapterId: 77, chapterNumber: 2 },
    global: { components: { AppButton }, stubs: { Teleport: true } } })
  await flushPromises()
  await wrapper.get('input[placeholder="请输入"]').setValue('办公室')
  if (kind === 'character') {
    wrapper.findAllComponents(AppSelect).find(select => select.props('ariaLabel') === '选择性别')!.vm.$emit('update:modelValue', '男')
    wrapper.findAllComponents(AppSelect).find(select => select.props('ariaLabel') === '选择年龄阶段')!.vm.$emit('update:modelValue', '青年')
  }
  wrapper.getComponent(MaterialMentionInput).vm.$emit('update:modelValue', '保存的完整场景提示词')
  await flushPromises()
  await wrapper.get('form').trigger('submit')
  await flushPromises()
  expect(api.createAsset).toHaveBeenCalledWith(expect.objectContaining({ novel_id: 9, chapter_id: 77, is_global: false }))
  expect(api.generateAsset).toHaveBeenCalledOnce()
  expect(wrapper.emitted('created')).toEqual([[created]])
  expect(wrapper.emitted('generation-started')).toEqual([[{ asset_id: 21, task_id: 'new-image', status: TaskStatusEnum.PENDING }]])
  expect(wrapper.emitted('close')).toHaveLength(1)
})

it('keeps the selected library card outline inside the scroll viewport', async () => {
  const style = document.createElement('style')
  style.textContent = parse(assetDialogSource).descriptor.styles.map(block => block.content).join('\n')
  document.head.append(style)

  vi.mocked(api.digitalHumans).mockResolvedValue(digitalHumanPage)
  vi.mocked(api.assetLibrary).mockResolvedValue({
    code: 0,
    message: 'ok',
    data: { items: [], pagination: { total: 0, page: 1, page_size: 24, pages: 0 } },
  })
  vi.mocked(api.imageGenerationModels).mockResolvedValue({
    code: 0,
    message: 'ok',
    data: [],
  })
  vi.mocked(api.asset).mockResolvedValue({ code: 0, message: 'ok', data: editedAsset })
  vi.mocked(api.referencePromptPreview).mockResolvedValue({
    code: 0,
    message: 'ok',
    data: {
      prompt: '任务：完成角色的上半身正面平视特写和该角色的全身三视图。\n\n角色描述：\n时代基底：架空；脸型：清瘦冷硬；发型：黑发粗麻绳束起',
      prompt_language: 'zh',
    },
  })

  const wrapper = mount(AssetCreateDialog, {
    attachTo: document.body,
    props: { open: true, kind: 'character', novelId: 9, asset: editedAsset },
    global: { components: { AppButton }, stubs: { Teleport: true } },
  })
  await flushPromises()

  expect(wrapper.getComponent(MaterialMentionInput).props('modelValue')).toContain('上半身正面平视特写')
  expect(wrapper.getComponent(MaterialMentionInput).props('modelValue')).not.toContain(editedAsset.description)

  const libraryMode = wrapper.findAll('button').find(button => button.text().includes('从角色库选择'))
  expect(libraryMode).toBeDefined()
  await libraryMode!.trigger('click')
  await wrapper.vm.$nextTick()

  const cards = wrapper.findAll('.asset-library__card')
  expect(cards).toHaveLength(2)
  await cards[1].trigger('click')
  await flushPromises()

  const selectedCard = wrapper.get('.asset-library__card.is-active')
  expect(getComputedStyle(selectedCard.element).boxShadow).toMatch(/^inset 0 0 0 2px/)
  style.remove()
})

it('fills legacy character gender and age from returned traits without another AI request', async () => {
  vi.clearAllMocks()
  vi.mocked(api.digitalHumans).mockResolvedValue(digitalHumanPage)
  vi.mocked(api.assetLibrary).mockResolvedValue({
    code: 0,
    message: 'ok',
    data: { items: [], pagination: { total: 0, page: 1, page_size: 24, pages: 0 } },
  })
  vi.mocked(api.imageGenerationModels).mockResolvedValue({
    code: 0,
    message: 'ok',
    data: [],
  })
  vi.mocked(api.asset).mockResolvedValue({ code: 0, message: 'ok', data: editedAsset })
  vi.mocked(api.referencePromptPreview).mockResolvedValue({
    code: 0,
    message: 'ok',
    data: { prompt: editedAsset.base_traits || '', prompt_language: 'zh' },
  })

  const wrapper = mount(AssetCreateDialog, {
    props: { open: true, kind: 'character', novelId: 9, asset: editedAsset },
    global: { components: { AppButton }, stubs: { Teleport: true } },
  })
  await flushPromises()

  expect(wrapper.get('button[aria-label="选择性别"]').text()).toContain('男')
  expect(wrapper.get('button[aria-label="选择年龄阶段"]').text()).toContain('中年')
  expect(api.asset).toHaveBeenCalledTimes(1)
})

it('选择角色音色后立即保存绑定并更新当前资产', async () => {
  vi.clearAllMocks()
  const selectedVoice: AudioReference = {
    id: 19,
    nickname: '沉稳男声',
    gender: '男',
    audio_url: '/media/audio-references/steady.mp3',
    avatar_url: '',
    asset_id: 'upload-steady',
    source: 'upload',
    duration: 4,
    is_active: true,
    created_at: '',
    updated_at: '',
  }
  const asset = { ...editedAsset, canonical_name: '总工程师', metadata: {} }
  const updated = {
    ...asset,
    metadata: { voice: selectedVoice.nickname, voice_reference_id: selectedVoice.id },
  }
  vi.mocked(api.digitalHumans).mockResolvedValue(digitalHumanPage)
  vi.mocked(api.assetLibrary).mockResolvedValue({
    code: 0,
    message: 'ok',
    data: { items: [], pagination: { total: 0, page: 1, page_size: 24, pages: 0 } },
  })
  vi.mocked(api.imageGenerationModels).mockResolvedValue({ code: 0, message: 'ok', data: [] })
  vi.mocked(api.asset).mockResolvedValue({ code: 0, message: 'ok', data: asset })
  vi.mocked(api.referencePromptPreview).mockResolvedValue({
    code: 0,
    message: 'ok',
    data: { prompt: asset.base_traits || '', prompt_language: 'zh' },
  })
  vi.mocked(api.updateAsset).mockResolvedValue({ code: 0, message: 'ok', data: updated })

  const wrapper = mount(AssetCreateDialog, {
    props: { open: true, kind: 'character', novelId: 9, asset },
    global: { components: { AppButton }, stubs: { Teleport: true } },
  })
  await flushPromises()

  wrapper.findComponent(AudioReferencePicker).vm.$emit('choose', selectedVoice)
  await flushPromises()

  expect(api.updateAsset).toHaveBeenCalledWith(asset.id, {
    metadata: { voice: '沉稳男声', voice_reference_id: 19 },
  })
  expect(wrapper.emitted('saved')?.[0]).toEqual([updated])
  expect(wrapper.text()).toContain('沉稳男声')
})

async function mountVoiceEditor(asset: Asset, variant?: AssetVariant) {
  vi.mocked(api.digitalHumans).mockResolvedValue(digitalHumanPage)
  vi.mocked(api.assetLibrary).mockResolvedValue({ code: 0, message: 'ok', data: { items: [], pagination: { total: 0, page: 1, page_size: 24, pages: 0 } } })
  vi.mocked(api.imageGenerationModels).mockResolvedValue({ code: 0, message: 'ok', data: [] })
  vi.mocked(api.asset).mockResolvedValue({ code: 0, message: 'ok', data: asset })
  vi.mocked(api.assetVariants).mockResolvedValue({ code: 0, message: 'ok', data: variant ? [variant] : [] })
  vi.mocked(api.referencePromptPreview).mockResolvedValue({ code: 0, message: 'ok', data: { prompt: asset.base_traits || '', prompt_language: 'zh' } })
  const wrapper = mount(AssetCreateDialog, {
    props: { open: true, kind: 'character', novelId: 9, asset },
    global: { components: { AppButton }, stubs: { Teleport: true } },
  })
  await flushPromises()
  if (variant) await wrapper.get(`button[aria-label="切换到${variant.name}"]`).trigger('click')
  return wrapper
}

it.each(['light', 'dark'])('confirms replacement and binds the original form after switching forms (%s)', async theme => {
  document.documentElement.dataset.appTheme = theme
  const asset = { ...editedAsset, metadata: { voice: '基础音色', voice_reference_id: 19 } }
  const variant: AssetVariant = {
    id: 31, asset_id: asset.id, name: '青年', base_traits: '青年形象', images: [],
    metadata: { voice: '原青年音色', voice_reference_id: 20 }, created_at: '', updated_at: '',
  }
  const newVoice = { id: 25, nickname: '新青年音色', gender: '男', audio_url: '/media/design.wav',
    avatar_url: '', asset_id: 'voice-25', is_active: true, created_at: '', updated_at: '' }
  const response = { code: 0, message: '', data: {
    reference: newVoice, metadata: { voice: newVoice.nickname, voice_reference_id: newVoice.id },
  } }
  let finish!: (value: typeof response) => void
  vi.mocked(api.autoDesignVoice).mockClear().mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
  vi.mocked(appConfirm).mockResolvedValueOnce(false).mockResolvedValueOnce(true)
  const wrapper = await mountVoiceEditor(asset, variant)
  const actions = wrapper.get('.asset-voice-actions')
  expect(actions.get('.asset-voice-choice').attributes('title')).toBe('原青年音色')
  const trigger = actions.get('.asset-voice-design')
  await trigger.trigger('click')
  await flushPromises()
  expect(api.autoDesignVoice).not.toHaveBeenCalled()
  await trigger.trigger('click')
  await flushPromises()
  expect(api.autoDesignVoice).toHaveBeenCalledWith({
    asset_id: asset.id, variant_id: variant.id, expected_voice_reference_id: 20, expected_voice: '原青年音色',
  })
  expect(trigger.attributes('aria-busy')).toBe('true')
  expect(trigger.attributes('disabled')).toBeDefined()
  await wrapper.get('.asset-variant-item.is-base').trigger('click')
  finish(response)
  await flushPromises()
  expect(wrapper.get('.asset-voice-choice').text()).toBe('基础音色')
  expect(wrapper.emitted('saved')).toBeUndefined()
  await wrapper.get('button[aria-label="切换到青年"]').trigger('click')
  expect(wrapper.get('.asset-voice-choice').text()).toBe('新青年音色')
  wrapper.unmount()
  delete document.documentElement.dataset.appTheme
})

it('hides voice design for an unsaved character form and keeps voice selection available after an error', async () => {
  const wrapper = await mountVoiceEditor({ ...editedAsset, metadata: {} })
  vi.mocked(api.autoDesignVoice).mockRejectedValueOnce(new Error('服务暂不可用'))
  await wrapper.get('.asset-voice-design').trigger('click')
  await flushPromises()
  expect(wrapper.get('.asset-voice-design').attributes('disabled')).toBeUndefined()
  expect(wrapper.get('.asset-voice-choice').text()).toBe('选择音色')
  await wrapper.get('.asset-variant-item.is-add').trigger('click')
  expect(wrapper.find('.asset-voice-design').exists()).toBe(false)
  wrapper.unmount()
})

it.each(['light', 'dark'])('clears and persists the voice in %s mode with saving feedback', async theme => {
  document.documentElement.dataset.appTheme = theme
  const asset = { ...editedAsset, metadata: { voice: '沉稳男声', voice_reference_id: 19, gender: '男' } }
  const cleared = { ...asset, metadata: { ...asset.metadata, voice: '', voice_reference_id: null } }
  let finishSave!: (value: Awaited<ReturnType<typeof api.updateAsset>>) => void
  vi.mocked(api.updateAsset).mockImplementationOnce(() => new Promise(resolve => { finishSave = resolve }))
  const wrapper = await mountVoiceEditor(asset)
  try {
    await wrapper.get('button[aria-label="清除音色"]').trigger('click')
    expect(wrapper.get('button[aria-label="清除音色"]').attributes('disabled')).toBeDefined()
    expect(wrapper.get('.asset-voice-choice').attributes('aria-busy')).toBe('true')
    expect(api.updateAsset).toHaveBeenLastCalledWith(asset.id, { metadata: cleared.metadata })
    finishSave({ code: 0, message: 'ok', data: cleared })
    await flushPromises()
    expect(wrapper.find('button[aria-label="清除音色"]').exists()).toBe(false)
    expect(wrapper.get('.asset-voice-choice').text()).toBe('选择音色')
    expect(wrapper.findComponent(AudioReferencePicker).props('selectedId')).toBeNull()
    expect(wrapper.emitted('saved')?.at(-1)).toEqual([cleared])
    wrapper.unmount()
    const reopened = await mountVoiceEditor(cleared)
    expect(reopened.get('.asset-voice-choice').text()).toBe('选择音色')
    expect(reopened.findComponent(AudioReferencePicker).props('selectedId')).toBeNull()
  } finally {
    delete document.documentElement.dataset.appTheme
  }
})

it('restores the selected voice if clearing fails', async () => {
  const asset = { ...editedAsset, metadata: { voice: '沉稳男声', voice_reference_id: 19 } }
  vi.mocked(api.updateAsset).mockRejectedValueOnce(new Error('Save failed'))
  const wrapper = await mountVoiceEditor(asset)
  await wrapper.get('button[aria-label="清除音色"]').trigger('click')
  await flushPromises()
  expect(wrapper.get('.asset-voice-choice').text()).toBe('沉稳男声')
  expect(wrapper.get('button[aria-label="清除音色"]').attributes('disabled')).toBeUndefined()
  expect(wrapper.findComponent(AudioReferencePicker).props('selectedId')).toBe(19)
})

it('keeps a cleared variant voice empty after reopening without changing the base voice', async () => {
  const asset = { ...editedAsset, metadata: { voice: '沉稳男声', voice_reference_id: 19 } }
  const variant: AssetVariant = { id: 31, asset_id: asset.id, name: '青年', base_traits: '青年形象', images: [],
    metadata: { voice: '青年音色', voice_reference_id: 20 }, created_at: '', updated_at: '' }
  const cleared: AssetVariant = { ...variant, metadata: { voice: '', voice_reference_id: null,
    editor_form: { voice: '', voice_reference_id: null } } }
  vi.mocked(api.updateAssetVariant).mockResolvedValueOnce({ code: 0, message: 'ok', data: cleared })
  const wrapper = await mountVoiceEditor(asset, variant)
  await wrapper.get('button[aria-label="清除音色"]').trigger('click')
  await flushPromises()
  expect(api.updateAssetVariant).toHaveBeenLastCalledWith(asset.id, variant.id, { metadata: cleared.metadata })
  await wrapper.get('button[aria-label="切换到主形象"]').trigger('click')
  expect(wrapper.get('.asset-voice-choice').text()).toBe('沉稳男声')
  wrapper.unmount()
  const reopened = await mountVoiceEditor(asset, cleared)
  expect(reopened.get('.asset-voice-choice').text()).toBe('选择音色')
  expect(reopened.findComponent(AudioReferencePicker).props('selectedId')).toBeNull()
})

it('shows an existing generated image and closes quickly with Escape', async () => {
  vi.clearAllMocks()
  const assetWithImage = { ...editedAsset, main_image: '/media/generated-character.png' }
  vi.mocked(api.digitalHumans).mockResolvedValue(digitalHumanPage)
  vi.mocked(api.assetLibrary).mockResolvedValue({
    code: 0,
    message: 'ok',
    data: { items: [], pagination: { total: 0, page: 1, page_size: 24, pages: 0 } },
  })
  vi.mocked(api.imageGenerationModels).mockResolvedValue({ code: 0, message: 'ok', data: [] })
  vi.mocked(api.asset).mockResolvedValue({ code: 0, message: 'ok', data: assetWithImage })
  vi.mocked(api.referencePromptPreview).mockResolvedValue({
    code: 0,
    message: 'ok',
    data: { prompt: editedAsset.base_traits || '', prompt_language: 'zh' },
  })

  const wrapper = mount(AssetCreateDialog, {
    props: { open: true, kind: 'character', novelId: 9, asset: assetWithImage },
    global: { components: { AppButton }, stubs: { Teleport: true } },
  })
  await flushPromises()

  const image = wrapper.get<HTMLImageElement>('.asset-generated-preview img')
  expect(image.attributes('src')).toBe('/media/derivatives/generated-character-preview.webp')
  expect(image.attributes('alt')).toBe('李火旺的生成图片')

  window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
  expect(wrapper.emitted('close')).toHaveLength(1)
  wrapper.unmount()
})

it('keeps image annotation available for a selected variant and stores the result on that variant', async () => {
  vi.clearAllMocks()
  const assetWithImage = { ...editedAsset, main_image: '/media/base.png' }
  const variants: AssetVariant[] = [
    { id: 31, asset_id: 7, name: '练气期', images: ['/media/variant.png'], created_at: editedAsset.created_at, updated_at: editedAsset.updated_at },
    { id: 32, asset_id: 7, name: '受伤状态', images: [], created_at: editedAsset.created_at, updated_at: editedAsset.updated_at },
  ]
  vi.mocked(api.digitalHumans).mockResolvedValue(digitalHumanPage)
  vi.mocked(api.assetLibrary).mockResolvedValue({ code: 0, message: 'ok', data: { items: [], pagination: { total: 0, page: 1, page_size: 24, pages: 0 } } })
  vi.mocked(api.imageGenerationModels).mockResolvedValue({ code: 0, message: 'ok', data: [] })
  vi.mocked(api.asset).mockResolvedValue({ code: 0, message: 'ok', data: assetWithImage })
  vi.mocked(api.assetVariants).mockResolvedValue({ code: 0, message: 'ok', data: variants })
  vi.mocked(api.referencePromptPreview).mockResolvedValue({ code: 0, message: 'ok', data: { prompt: editedAsset.base_traits || '', prompt_language: 'zh' } })
  vi.mocked(api.upload).mockResolvedValue({
    filename: 'assets/variant-annotated.png',
    original_filename: 'variant-annotated.png',
    content_type: 'image/png',
    file_path: '/tmp/variant-annotated.png',
  })
  const annotatedVariant: AssetVariant = {
    ...variants[0]!,
    images: ['/media/assets/variant-annotated.png', '/media/variant.png'],
  }
  vi.mocked(api.updateAssetVariant).mockResolvedValue({ code: 0, message: 'ok', data: annotatedVariant })

  const wrapper = mount(AssetCreateDialog, {
    props: { open: true, kind: 'character', novelId: 9, asset: assetWithImage },
    global: { components: { AppButton }, stubs: { Teleport: true } },
  })
  await flushPromises()

  expect(wrapper.get<HTMLImageElement>('.asset-generated-preview img').attributes('src')).toBe('/media/derivatives/base-preview.webp')
  await wrapper.get('button[aria-label="切换到练气期"]').trigger('click')
  expect(wrapper.get<HTMLImageElement>('.asset-generated-preview img').attributes('src')).toBe('/media/derivatives/variant-preview.webp')
  expect(wrapper.get('.asset-generated-preview > header strong').text()).toContain('练气期')
  const editButton = wrapper.get('button[aria-label="编辑当前图片标注"]')
  await editButton.trigger('click')
  const editor = wrapper.getComponent(ImageAnnotationEditor)
  expect(editor.props('open')).toBe(true)
  expect(editor.props('imageUrl')).toBe('/media/variant.png')

  editor.vm.$emit('save', new Blob(['annotated variant'], { type: 'image/png' }))
  await flushPromises()

  expect(api.updateAssetVariant).toHaveBeenCalledWith(editedAsset.id, variants[0]!.id, {
    images: ['/media/assets/variant-annotated.png', '/media/variant.png'],
  })
  expect(api.recordAssetImageEdit).not.toHaveBeenCalled()
  expect(editor.props('open')).toBe(false)
  expect(wrapper.get<HTMLImageElement>('.asset-generated-preview img').attributes('src')).toBe('/media/assets/derivatives/variant-annotated-preview.webp')

  await wrapper.get('button[aria-label="切换到受伤状态"]').trigger('click')
  expect(wrapper.find('.asset-generated-preview img').exists()).toBe(false)
  expect(wrapper.get('.asset-generated-preview__empty').text()).toContain('暂无图片')
  expect(wrapper.get('.asset-generated-preview > header span').text()).toBe('尚未生成')

  await wrapper.get('button[aria-label="切换到主形象"]').trigger('click')
  expect(wrapper.get<HTMLImageElement>('.asset-generated-preview img').attributes('src')).toBe('/media/derivatives/base-preview.webp')
})

it('uses application theme tokens for the preview edit action and annotation editor', () => {
  expect(assetDialogSource).toContain('color: var(--app-text-secondary)')
  expect(assetDialogSource).toContain('background: var(--app-surface-raised)')
  expect(annotationEditorSource).toContain('color:var(--app-text)')
  expect(annotationEditorSource).toContain('background:var(--app-surface)')
  expect(annotationEditorSource).toContain('border:1px solid var(--app-border-strong)')
  expect(annotationEditorSource).toContain('background:var(--app-accent-soft)')
})

it('shows a live animated generation state immediately after regeneration starts', async () => {
  vi.useFakeTimers()
  vi.clearAllMocks()
  const assetWithBaseImage = { ...editedAsset, main_image: '/media/base.png' }
  const pendingVariant: AssetVariant = {
    id: 31,
    asset_id: editedAsset.id,
    name: '测试形态',
    description: '尚未生成图片的衍生形态',
    images: [],
    created_at: editedAsset.created_at,
    updated_at: editedAsset.updated_at,
  }
  vi.mocked(api.digitalHumans).mockResolvedValue(digitalHumanPage)
  vi.mocked(api.assetLibrary).mockResolvedValue({ code: 0, message: 'ok', data: { items: [], pagination: { total: 0, page: 1, page_size: 24, pages: 0 } } })
  vi.mocked(api.imageGenerationModels).mockResolvedValue({ code: 0, message: 'ok', data: [imageModel(12, '生成模型')] })
  vi.mocked(api.asset).mockResolvedValue({ code: 0, message: 'ok', data: assetWithBaseImage })
  vi.mocked(api.assetVariants).mockResolvedValue({ code: 0, message: 'ok', data: [pendingVariant] })
  vi.mocked(api.referencePromptPreview).mockResolvedValue({ code: 0, message: 'ok', data: { prompt: editedAsset.base_traits || '', prompt_language: 'zh' } })
  vi.mocked(api.updateAssetVariant).mockResolvedValue({ code: 0, message: 'ok', data: pendingVariant })
  vi.mocked(api.generateAsset).mockResolvedValue({
    code: 0,
    message: 'ok',
    data: {
      id: 'generation-pending',
      task_type: 4,
      status: TaskStatusEnum.PENDING,
      created_at: '2026-08-14T10:00:00.000Z',
    },
  })
  vi.mocked(api.task).mockResolvedValue({
    code: 0,
    message: 'ok',
    data: {
      id: 'generation-pending',
      task_type: 4,
      status: TaskStatusEnum.PROCESSING,
      created_at: '2026-08-14T10:00:00.000Z',
    },
  })

  const wrapper = mount(AssetCreateDialog, {
    props: { open: true, kind: 'character', novelId: 9, asset: assetWithBaseImage },
    global: { components: { AppButton }, stubs: { Teleport: true } },
  })
  await flushPromises()

  await wrapper.get('button[aria-label="切换到测试形态"]').trigger('click')
  const regenerateButton = wrapper.findAll('button').find(button => button.text().includes('生成图片'))
  expect(regenerateButton).toBeDefined()
  await regenerateButton!.trigger('click')
  await flushPromises()

  expect(api.generateAsset).toHaveBeenCalledWith(assetWithBaseImage.id, pendingVariant.id)
  expect(wrapper.emitted('generation-started')).toEqual([[{ asset_id: editedAsset.id, variant_id: pendingVariant.id, task_id: 'generation-pending', status: TaskStatusEnum.PENDING }]])
  expect(wrapper.get('.asset-generated-preview > header strong').text()).toContain('测试形态')
  expect(wrapper.get('.asset-generated-preview__generating').text()).toContain('生成中')
  expect(wrapper.get('.asset-generated-preview__generating').text()).toContain('自动显示最新结果')
  expect(wrapper.find('.asset-generated-preview__loader').exists()).toBe(true)
  expect(wrapper.get('.asset-generated-preview__status').text()).toContain('生成中')
  expect(regenerateButton!.attributes('aria-busy')).toBe('true')
  expect(regenerateButton!.text()).toContain('生成中')

  vi.mocked(api.task).mockResolvedValue({ code: 0, message: '', data: {
    id: 'generation-pending', task_type: 2, status: TaskStatusEnum.PROCESSING,
    stage: 'waiting_dependencies', created_at: '',
  } })
  await vi.advanceTimersByTimeAsync(2000)
  await flushPromises()
  expect(wrapper.get('.asset-generated-preview__generating').text()).toContain('等待参考图')
  expect(wrapper.get('.asset-generated-preview__generating').text()).toContain('上游失败时会保持等待')
  expect(wrapper.get('.asset-generated-preview__generating').attributes('role')).toBe('status')
  wrapper.unmount()
  vi.useRealTimers()
})

it('uploads an image-to-image reference and sends it with storyboard asset generation', async () => {
  vi.clearAllMocks()
  Object.defineProperty(URL, 'createObjectURL', { configurable: true, value: vi.fn(() => 'blob:reference-preview') })
  Object.defineProperty(URL, 'revokeObjectURL', { configurable: true, value: vi.fn() })
  const assetWithImage = { ...editedAsset, main_image: '/media/base.png' }
  vi.mocked(api.digitalHumans).mockResolvedValue(digitalHumanPage)
  vi.mocked(api.assetLibrary).mockResolvedValue({ code: 0, message: 'ok', data: { items: [], pagination: { total: 0, page: 1, page_size: 24, pages: 0 } } })
  vi.mocked(api.imageGenerationModels).mockResolvedValue({ code: 0, message: 'ok', data: [imageModel(12, '图生图模型')] })
  vi.mocked(api.asset).mockResolvedValue({ code: 0, message: 'ok', data: assetWithImage })
  vi.mocked(api.referencePromptPreview).mockResolvedValue({ code: 0, message: 'ok', data: { prompt: editedAsset.base_traits || '', prompt_language: 'zh' } })
  vi.mocked(api.upload).mockResolvedValue({
    filename: 'reference.png',
    original_filename: 'reference.png',
    content_type: 'image/png',
    file_path: '/tmp/reference.png',
    key: 'uploads/9/reference.png',
  })
  vi.mocked(api.updateAsset).mockImplementation(async (_id, payload) => ({
    code: 0,
    message: 'ok',
    data: { ...assetWithImage, ...payload } as Asset,
  }))
  vi.mocked(api.generateAsset).mockResolvedValue({
    code: 0,
    message: 'ok',
    data: {
      id: 'generation-with-reference',
      task_type: 4,
      status: TaskStatusEnum.COMPLETED,
      created_at: '2026-08-22T10:00:00.000Z',
    },
  })

  const wrapper = mount(AssetCreateDialog, {
    props: { open: true, kind: 'character', novelId: 9, asset: assetWithImage },
    global: { components: { AppButton }, stubs: { Teleport: true } },
  })
  await flushPromises()

  const input = wrapper.get<HTMLInputElement>('.asset-reference-input input[type="file"]')
  const file = new File(['reference'], 'reference.png', { type: 'image/png' })
  Object.defineProperty(input.element, 'files', { configurable: true, value: [file] })
  await input.trigger('change')
  expect(wrapper.get('.asset-reference-input').text()).toContain('1/10')

  const generateButton = wrapper.findAll('button').find(button => button.text().includes('生成图片'))
  expect(generateButton).toBeDefined()
  await generateButton!.trigger('click')
  await flushPromises()

  expect(api.upload).toHaveBeenCalledWith(file, 12)
  expect(api.updateAsset).toHaveBeenCalledWith(assetWithImage.id, expect.objectContaining({
    metadata: expect.objectContaining({
      generation_reference_images: ['uploads/9/reference.png'],
    }),
  }), assetWithImage.base_traits)
  expect(api.generateAsset).toHaveBeenCalledWith(
    assetWithImage.id,
    undefined,
    ['uploads/9/reference.png'],
  )
  wrapper.unmount()
})

it('creates a derived state only from the drawer footer and persists the AI-assisted episode range', async () => {
  vi.clearAllMocks()
  const assetWithImage = { ...editedAsset, main_image: '/media/base.png' }
  const createdVariant: AssetVariant = {
    id: 45,
    asset_id: 7,
    name: '战损状态',
    description: '左臂受伤，衣服沾血',
    chapter_numbers: [2, 3, 4, 8],
    images: [],
    created_at: editedAsset.created_at,
    updated_at: editedAsset.updated_at,
  }
  vi.mocked(api.digitalHumans).mockResolvedValue(digitalHumanPage)
  vi.mocked(api.assetLibrary).mockResolvedValue({ code: 0, message: 'ok', data: { items: [], pagination: { total: 0, page: 1, page_size: 24, pages: 0 } } })
  vi.mocked(api.imageGenerationModels).mockResolvedValue({ code: 0, message: 'ok', data: [] })
  vi.mocked(api.asset).mockResolvedValue({ code: 0, message: 'ok', data: assetWithImage })
  vi.mocked(api.assetVariants).mockResolvedValue({ code: 0, message: 'ok', data: [] })
  vi.mocked(api.referencePromptPreview).mockResolvedValue({ code: 0, message: 'ok', data: { prompt: editedAsset.base_traits || '', prompt_language: 'zh' } })
  vi.mocked(api.createAssetVariant).mockResolvedValue({ code: 0, message: 'ok', data: createdVariant })

  const wrapper = mount(AssetCreateDialog, {
    props: { open: true, kind: 'character', novelId: 9, asset: assetWithImage, chapterNumber: 2, episodeNumbers: Array.from({ length: 10 }, (_, index) => index + 1) },
    global: { components: { AppButton }, stubs: { Teleport: true } },
  })
  await flushPromises()

  await wrapper.get('.asset-variant-item.is-add').trigger('click')
  await wrapper.get('.asset-variant-editor label:first-of-type input').setValue('战损状态')
  wrapper.getComponent(EpisodeSelectionPicker).vm.$emit('update:modelValue', [2, 3, 4, 8])
  await wrapper.get('.asset-variant-editor .is-description input').setValue('左臂受伤，衣服沾血')
  expect(wrapper.find('.asset-generated-preview img').exists()).toBe(false)
  expect(api.createAssetVariant).not.toHaveBeenCalled()

  await wrapper.get('.asset-dialog').trigger('submit')
  await flushPromises()

  expect(api.createAssetVariant).toHaveBeenCalledWith(7, expect.objectContaining({
    name: '战损状态',
    description: '左臂受伤，衣服沾血',
    chapter_numbers: [2, 3, 4, 8],
    metadata: expect.objectContaining({ editor_form: expect.objectContaining({ version: 1 }) }),
  }))
  expect(api.updateAsset).not.toHaveBeenCalled()
})

it('switches and persists an independent JSON form version for each derived state', async () => {
  vi.clearAllMocks()
  const assetWithBaseVersion: Asset = {
    ...editedAsset,
    main_image: '/media/base.png',
    metadata: {
      gender: '男',
      age_group: '中年',
      model_config_id: 12,
      clarity: '1K',
      aspect_ratio: '1:1',
      output_format: 'png',
    },
  }
  const editorForm = {
    version: 1 as const,
    canonical_name: '李火旺·练气期',
    description: '练气期的独立角色描述',
    base_traits: '练气期白衣形态提示词',
    prompt_touched: true,
    creation_mode: 'ai' as const,
    gender: '男',
    age_group: '青年',
    voice: '青年音色',
    reference_layout: 'character_turnaround',
    model_config_id: 12,
    image_parameters: {
      clarity: '4K',
      aspect_ratio: '3:2',
      output_format: 'webp',
      generation_count: 1,
    },
    library_selection: { key: '', scope: 'all' as const },
  }
  const variant: AssetVariant = {
    id: 31,
    asset_id: 7,
    name: '练气期',
    base_traits: editorForm.base_traits,
    images: [],
    metadata: { editor_form: editorForm },
    created_at: editedAsset.created_at,
    updated_at: editedAsset.updated_at,
  }
  vi.mocked(api.digitalHumans).mockResolvedValue(digitalHumanPage)
  vi.mocked(api.assetLibrary).mockResolvedValue({ code: 0, message: 'ok', data: { items: [], pagination: { total: 0, page: 1, page_size: 24, pages: 0 } } })
  vi.mocked(api.imageGenerationModels).mockResolvedValue({ code: 0, message: 'ok', data: [imageModel(12, '版本模型')] })
  vi.mocked(api.asset).mockResolvedValue({ code: 0, message: 'ok', data: assetWithBaseVersion })
  vi.mocked(api.assetVariants).mockResolvedValue({ code: 0, message: 'ok', data: [variant] })
  vi.mocked(api.referencePromptPreview).mockResolvedValue({ code: 0, message: 'ok', data: { prompt: editedAsset.base_traits || '', prompt_language: 'zh' } })
  vi.mocked(api.updateAssetVariant).mockResolvedValue({
    code: 0,
    message: 'ok',
    data: variant,
  })

  const wrapper = mount(AssetCreateDialog, {
    props: { open: true, kind: 'character', novelId: 9, asset: assetWithBaseVersion },
    global: { components: { AppButton }, stubs: { Teleport: true } },
  })
  await flushPromises()

  await wrapper.get('button[aria-label="切换到练气期"]').trigger('click')
  expect(wrapper.get<HTMLInputElement>('.asset-form-grid input').element.value).toBe('李火旺·练气期')
  expect(wrapper.getComponent(MaterialMentionInput).props('modelValue')).toBe('练气期白衣形态提示词')
  expect(wrapper.findAll<HTMLTextAreaElement>('.asset-field textarea').at(-1)!.element.value).toBe('练气期的独立角色描述')

  await wrapper.get('button[aria-label="切换到主形象"]').trigger('click')
  expect(wrapper.get<HTMLInputElement>('.asset-form-grid input').element.value).toBe('李火旺')
  await wrapper.get('button[aria-label="切换到练气期"]').trigger('click')
  await wrapper.get<HTMLInputElement>('.asset-form-grid input').setValue('李火旺·练气后期')
  wrapper.getComponent(MaterialMentionInput).vm.$emit('update:modelValue', '练气后期的新提示词')
  await flushPromises()
  await wrapper.get('.asset-dialog').trigger('submit')
  await flushPromises()

  expect(api.updateAssetVariant).toHaveBeenCalledWith(7, 31, expect.objectContaining({
    base_traits: '练气后期的新提示词',
    metadata: expect.objectContaining({
      model_config_id: 12,
      clarity: '4K',
      aspect_ratio: '3:2',
      output_format: 'webp',
      editor_form: expect.objectContaining({
        version: 1,
        canonical_name: '李火旺·练气后期',
        base_traits: '练气后期的新提示词',
      }),
    }),
  }), '练气期白衣形态提示词')
  expect(api.updateAsset).not.toHaveBeenCalled()
})

it('renders as a right drawer and lists previous generation images', async () => {
  vi.clearAllMocks()
  const assetWithImage = { ...editedAsset, main_image: '/media/current.png' }
  vi.mocked(api.digitalHumans).mockResolvedValue(digitalHumanPage)
  vi.mocked(api.assetLibrary).mockResolvedValue({
    code: 0,
    message: 'ok',
    data: { items: [], pagination: { total: 0, page: 1, page_size: 24, pages: 0 } },
  })
  vi.mocked(api.imageGenerationModels).mockResolvedValue({ code: 0, message: 'ok', data: [] })
  vi.mocked(api.asset).mockResolvedValue({ code: 0, message: 'ok', data: assetWithImage })
  vi.mocked(api.referencePromptPreview).mockResolvedValue({ code: 0, message: 'ok', data: { prompt: editedAsset.base_traits || '', prompt_language: 'zh' } })
  const fullFailureReason = '生图供应商返回错误（ROUTER_VALIDATION_ERROR，上游 HTTP 请求参数不符合模型协议，请检查图片尺寸和输出格式）'
  vi.mocked(api.assetGenerationHistory).mockResolvedValue({
    code: 0,
    message: 'ok',
    data: [
      {
        id: 'run-current',
        status: 3,
        is_current: true,
        images: ['/media/current.png'],
        model: 'gpt-image-2',
        created_at: '2026-08-13T09:01:00.000Z',
      },
      {
        id: 'run-1',
        status: 3,
        images: ['/media/history.png'],
        model: 'gpt-image-2',
        clarity: 'high',
        aspect_ratio: '3:2',
        output_format: 'png',
        created_at: '2026-08-13T09:00:00.000Z',
      },
      {
        id: 'run-failed',
        status: 4,
        images: [],
        error_message: fullFailureReason,
        model: 'gpt-image-2',
        created_at: '2026-08-13T08:58:00.000Z',
      },
      {
        id: 'run-failed-short',
        status: 4,
        images: [],
        error_message: '服务暂时不可用',
        model: 'gpt-image-2',
        created_at: '2026-08-13T08:57:00.000Z',
      },
    ],
  })
  vi.mocked(api.restoreAssetGeneration).mockResolvedValue({
    code: 0,
    message: 'ok',
    data: { ...assetWithImage, main_image: '/media/history.png' },
  })

  const wrapper = mount(AssetCreateDialog, {
    props: { open: true, kind: 'character', novelId: 9, asset: assetWithImage },
    global: { components: { AppButton }, stubs: { Teleport: true } },
  })
  await flushPromises()

  expect(assetDialogSource).toContain('right: 0')
  expect(assetDialogSource).toContain('translateX(100%)')
  expect(wrapper.get('.asset-generated-preview > header span').text()).toBe('PNG')
  expect(wrapper.get<HTMLImageElement>('.asset-generation-history__list img').attributes('src')).toBe('/media/derivatives/history-thumbnail.webp')
  expect(wrapper.get('.asset-generation-history > header').text()).toContain('3 次')
  expect(wrapper.get('.asset-generation-history__list').text()).not.toContain('当前使用')
  expect(wrapper.get('.asset-generation-history__list').text()).toContain('gpt-image-2 / 3:2 / high / PNG')
  const historyList = wrapper.get('.asset-generation-history__list')
  expect(historyList.text()).toContain('服务暂时不可用')
  expect(wrapper.findAll('button[aria-label*="失败详情"]')).toHaveLength(1)
  const failureButton = wrapper.get('button[aria-label*="失败详情"]')
  expect(failureButton.text()).toContain('查看详情')
  expect(historyList.text()).not.toContain(fullFailureReason)
  expect(historyList.text()).toContain(`${fullFailureReason.slice(0, 20)}...`)
  expect(assetDialogSource).toContain('color: var(--creation-danger)')
  expect(assetDialogSource).toContain('font-size: 8px')
  await failureButton.trigger('click')
  expect(wrapper.get('.asset-generation-error-detail pre').text()).toContain(fullFailureReason)
  expect(assetDialogSource).toContain('overflow-wrap: anywhere')
  expect(assetDialogSource).toContain('overflow-x: hidden')
  await wrapper.get('button[aria-label="关闭失败详情"]').trigger('click')
  expect(wrapper.find('.asset-generation-error-detail').exists()).toBe(false)

  const restoreButton = wrapper.findAll('button').find(button => button.text().includes('设为当前'))
  expect(restoreButton).toBeDefined()
  await restoreButton!.trigger('click')
  await flushPromises()
  expect(api.restoreAssetGeneration).toHaveBeenCalledWith(editedAsset.id, 'run-1')
  expect(wrapper.emitted('saved')?.[0]?.[0]).toMatchObject({ main_image: '/media/history.png' })
  expect(wrapper.get<HTMLImageElement>('.asset-generated-preview img').attributes('src')).toBe('/media/derivatives/history-preview.webp')
  const visibleHistoryImages = wrapper.findAll<HTMLImageElement>('.asset-generation-history__list img').map(image => image.attributes('src'))
  expect(visibleHistoryImages).toContain('/media/derivatives/current-thumbnail.webp')
  expect(visibleHistoryImages).not.toContain('/media/derivatives/history-thumbnail.webp')

  await wrapper.get('.asset-generated-preview__viewer').trigger('click')
  await wrapper.vm.$nextTick()
  expect(wrapper.get('.image-lightbox').attributes('aria-label')).toBe('图片放大查看')
  expect(wrapper.get<HTMLImageElement>('.image-lightbox__stage:not([inert]) img').attributes('src')).toBe('/media/history.png')
  window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
  await wrapper.vm.$nextTick()
  expect(wrapper.get<HTMLDialogElement>('.image-lightbox').element.open).toBe(false)
  expect(wrapper.emitted('close')).toBeUndefined()
  wrapper.unmount()
})

it('opens the image annotation editor and stores its export as a new generation record', async () => {
  vi.clearAllMocks()
  const assetWithImage = { ...editedAsset, main_image: '/media/assets/current.png' }
  const annotatedAsset: Asset = {
    ...assetWithImage,
    main_image: '/media/assets/annotated.png',
    metadata: {
      image_gallery: ['/media/assets/annotated.png', '/media/assets/current.png'],
      edited_generation_task_id: 'annotation-run',
    },
  }
  vi.mocked(api.digitalHumans).mockResolvedValue(digitalHumanPage)
  vi.mocked(api.assetLibrary).mockResolvedValue({
    code: 0,
    message: 'ok',
    data: { items: [], pagination: { total: 0, page: 1, page_size: 24, pages: 0 } },
  })
  vi.mocked(api.imageGenerationModels).mockResolvedValue({ code: 0, message: 'ok', data: [] })
  vi.mocked(api.asset).mockResolvedValue({ code: 0, message: 'ok', data: assetWithImage })
  vi.mocked(api.assetGenerationHistory).mockResolvedValue({ code: 0, message: 'ok', data: [] })
  vi.mocked(api.referencePromptPreview).mockResolvedValue({
    code: 0,
    message: 'ok',
    data: { prompt: editedAsset.base_traits || '', prompt_language: 'zh' },
  })
  vi.mocked(api.upload).mockResolvedValue({
    filename: 'assets/annotated.png',
    original_filename: 'annotated.png',
    content_type: 'image/png',
    file_path: '/tmp/annotated.png',
  })
  vi.mocked(api.recordAssetImageEdit).mockResolvedValue({ code: 0, message: 'ok', data: annotatedAsset })

  const wrapper = mount(AssetCreateDialog, {
    props: { open: true, kind: 'character', novelId: 9, asset: assetWithImage },
    global: { components: { AppButton }, stubs: { Teleport: true } },
  })
  await flushPromises()

  await wrapper.get('button[aria-label="编辑当前图片标注"]').trigger('click')
  const editor = wrapper.getComponent(ImageAnnotationEditor)
  expect(editor.props('open')).toBe(true)
  expect(editor.props('imageUrl')).toBe('/media/assets/current.png')

  editor.vm.$emit('save', new Blob(['annotated image'], { type: 'image/png' }))
  await flushPromises()

  expect(api.upload).toHaveBeenCalledTimes(1)
  const uploadedFile = vi.mocked(api.upload).mock.calls[0]?.[0]
  expect(uploadedFile).toBeInstanceOf(File)
  expect(uploadedFile?.type).toBe('image/png')
  expect(api.recordAssetImageEdit).toHaveBeenCalledWith(editedAsset.id, {
    image_url: '/media/assets/annotated.png',
    source_image_url: '/media/assets/current.png',
    output_format: 'png',
  })
  expect(wrapper.emitted('saved')?.[0]?.[0]).toEqual(annotatedAsset)
  expect(editor.props('open')).toBe(false)
  expect(api.assetGenerationHistory).toHaveBeenCalledTimes(2)
})

it('保存标注图时只向服务端传 key（OSS 直传），避免签名 URL 过期', async () => {
  vi.clearAllMocks()
  const assetWithImage = { ...editedAsset, main_image: '/media/assets/current.png' }
  vi.mocked(api.digitalHumans).mockResolvedValue(digitalHumanPage)
  vi.mocked(api.assetLibrary).mockResolvedValue({
    code: 0,
    message: 'ok',
    data: { items: [], pagination: { total: 0, page: 1, page_size: 24, pages: 0 } },
  })
  vi.mocked(api.imageGenerationModels).mockResolvedValue({ code: 0, message: 'ok', data: [] })
  vi.mocked(api.asset).mockResolvedValue({ code: 0, message: 'ok', data: assetWithImage })
  vi.mocked(api.referencePromptPreview).mockResolvedValue({
    code: 0,
    message: 'ok',
    data: { prompt: '', prompt_language: 'zh' },
  })
  // 直传 OSS：返回带签名的 public_url 与裸 key；我们应当只把 key 传给后端。
  vi.mocked(api.upload).mockResolvedValue({
    filename: '李七夜-annotation-1787227618985.png',
    original_filename: '李七夜-annotation-1787227618985.png',
    content_type: 'image/png',
    file_path: 'https://dramas-x.oss-cn-guangzhou.aliyuncs.com/uploads/.../x.png?Expires=...&Signature=...',
    url: 'https://dramas-x.oss-cn-guangzhou.aliyuncs.com/uploads/.../x.png?Expires=...&Signature=...',
    key: 'uploads/0/20260820/abc-李七夜-annotation-1787227618985.png',
  })
  vi.mocked(api.recordAssetImageEdit).mockResolvedValue({
    code: 0,
    message: 'ok',
    data: { ...assetWithImage, main_image: 'uploads/0/20260820/abc-李七夜-annotation-1787227618985.png' },
  })

  const wrapper = mount(AssetCreateDialog, {
    props: { open: true, kind: 'character', novelId: 9, asset: assetWithImage },
    global: { components: { AppButton }, stubs: { Teleport: true } },
  })
  await flushPromises()

  await wrapper.get('button[aria-label="编辑当前图片标注"]').trigger('click')
  const editor = wrapper.getComponent(ImageAnnotationEditor)
  editor.vm.$emit('save', new Blob(['annotated'], { type: 'image/png' }))
  await flushPromises()

  expect(api.recordAssetImageEdit).toHaveBeenCalledWith(editedAsset.id, {
    image_url: 'uploads/0/20260820/abc-李七夜-annotation-1787227618985.png',
    source_image_url: '/media/assets/current.png',
    output_format: 'png',
  })
})

it('opens the requested variant with its own prompt without requiring a manual selection', async () => {
  const variant: AssetVariant = { id: 31, asset_id: 7, name: '雨衣形态', base_traits: '独立的蓝色雨衣设定', images: [], created_at: '', updated_at: '' }
  vi.mocked(api.digitalHumans).mockResolvedValue(digitalHumanPage)
  vi.mocked(api.assetLibrary).mockResolvedValue({ code: 0, message: '', data: { items: [], pagination: { total: 0, page: 1, page_size: 24, pages: 0 } } })
  vi.mocked(api.imageGenerationModels).mockResolvedValue({ code: 0, message: '', data: [] })
  vi.mocked(api.asset).mockResolvedValue({ code: 0, message: '', data: editedAsset })
  vi.mocked(api.assetVariants).mockResolvedValue({ code: 0, message: '', data: [variant] })
  vi.mocked(api.referencePromptPreview).mockResolvedValue({ code: 0, message: '', data: { prompt: '', prompt_language: 'zh' } })
  const wrapper = mount(AssetCreateDialog, { props: { open: true, kind: 'character', novelId: 9, asset: editedAsset, initialVariantId: 31 }, global: { stubs: { Teleport: true } } })
  await flushPromises()
  expect(wrapper.getComponent(MaterialMentionInput).props('modelValue')).toContain(variant.base_traits)
  expect(wrapper.getComponent(MaterialMentionInput).props('modelValue')).toContain('@{参考图1}')
  expect(wrapper.get('.asset-variant-item.is-selected').text()).toContain('雨衣形态')
  wrapper.unmount()
})

it.each(['light', 'dark'])('deletes only failed history after confirmation and keeps errors retryable (%s)', async theme => {
  document.documentElement.dataset.appTheme = theme
  vi.mocked(api.imageGenerationModels).mockResolvedValue({ code: 0, message: '', data: [] })
  vi.mocked(api.assetGenerationHistory).mockResolvedValue({ code: 0, message: '', data: [
    { id: 'failed', status: TaskStatusEnum.FAILED, images: [], error_message: '失败', created_at: '2026-11-15T10:00:00Z' },
    { id: 'done', status: TaskStatusEnum.COMPLETED, images: ['/media/old.png'], created_at: '2026-11-15T09:00:00Z' },
    { id: 'running', status: TaskStatusEnum.PROCESSING, images: [], created_at: '2026-11-15T11:00:00Z' },
  ] })
  vi.mocked(api.deleteFailedAssetGeneration).mockClear()
  const wrapper = mount(AssetCreateDialog, { props: { open: true, kind: 'character', novelId: 9, asset: editedAsset },
    global: { components: { AppButton }, stubs: { Teleport: true } } })
  try {
    await flushPromises()
    expect(wrapper.findAll('[aria-label="删除失败记录"]')).toHaveLength(1)
    vi.mocked(appConfirm).mockResolvedValueOnce(false)
    await wrapper.get('[aria-label="删除失败记录"]').trigger('click')
    await flushPromises()
    expect(api.deleteFailedAssetGeneration).not.toHaveBeenCalled()
    vi.mocked(appConfirm).mockResolvedValue(true)
    vi.mocked(api.deleteFailedAssetGeneration).mockRejectedValueOnce(new Error('删除失败'))
    await wrapper.get('[aria-label="删除失败记录"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[aria-label="删除失败记录"]').exists()).toBe(true)
    let finish!: (value: { code: number; message: string; data: null }) => void
    vi.mocked(api.deleteFailedAssetGeneration).mockReturnValueOnce(new Promise(resolve => { finish = resolve }))
    await wrapper.get('[aria-label="删除失败记录"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[aria-label="删除失败记录"]').attributes('disabled')).toBeDefined()
    finish({ code: 0, message: '', data: null })
    await flushPromises()
    expect(api.deleteFailedAssetGeneration).toHaveBeenLastCalledWith(editedAsset.id, 'failed')
    expect(wrapper.find('[aria-label="删除失败记录"]').exists()).toBe(false)
    expect(wrapper.get('.asset-generation-history > header').text()).toContain('2 次')
  } finally {
    wrapper.unmount()
    delete document.documentElement.dataset.appTheme
  }
})

it.each(['light', 'dark'])('browses the asset list with one image per form instead of generation history (%s)', async theme => {
  const { default: ImageLightbox } = await import('./ImageLightbox.vue')
  document.documentElement.dataset.appTheme = theme
  vi.mocked(api.imageGenerationModels).mockResolvedValue({code:0,message:'',data:[]})
  vi.mocked(api.digitalHumans).mockResolvedValue(digitalHumanPage)
  vi.mocked(api.assetLibrary).mockResolvedValue({code:0,message:'',data:{items:[],pagination:{page:1,pages:0,page_size:24,total:0}}})
  const form = {id:70,asset_id:editedAsset.id,name:'前世',images:['/past.png','/past-2.png'],chapter_numbers:[1],created_at:'',updated_at:''}
  const first = {...editedAsset, main_image:'/base.png',angle_image_1:'/alternate.png',variants:[form]}
  const second = {...editedAsset,id:999,canonical_name:'小伙伴',main_image:'/friend.png',variants:[]}
  vi.mocked(api.assetVariants).mockResolvedValue({code:0,message:'',data:[form]})
  const wrapper = mount(AssetCreateDialog,{props:{open:true,kind:'character',novelId:9,asset:first,previewAssets:[first,second]},global:{components:{AppButton},stubs:{Teleport:true}}})
  await flushPromises()
  await wrapper.get('.asset-generated-preview__viewer').trigger('click')
  const viewer = wrapper.getComponent(ImageLightbox)
  expect(viewer.props('images')!.map((image: {src:string}) => image.src)).toEqual(['/base.png','/past.png','/friend.png'])
  expect(viewer.props('src')).toBe('/base.png')
  delete document.documentElement.dataset.appTheme
})

it.each(['light', 'dark'])('allows overwriting a variant image with the current asset primary look in library mode (%s)', async theme => {
  document.documentElement.dataset.appTheme = theme
  vi.mocked(api.imageGenerationModels).mockResolvedValue({ code: 0, message: '', data: [] })
  vi.mocked(api.digitalHumans).mockResolvedValue(digitalHumanPage)
  vi.mocked(api.assetLibrary).mockResolvedValue({ code: 0, message: '', data: { items: [], pagination: { page: 1, pages: 0, page_size: 24, total: 0 } } })
  const variant: AssetVariant = { id: 88, asset_id: editedAsset.id, name: '狐妖化身', images: ['/media/armed.png'], chapter_numbers: [1], created_at: '', updated_at: '' }
  const parentAsset: Asset = { ...editedAsset, novel_id: 94, canonical_name: '红衣女子', main_image: '/media/base-clean.png', variants: [variant] }
  vi.mocked(api.asset).mockResolvedValue({ code: 0, message: '', data: parentAsset })
  vi.mocked(api.assetVariants).mockResolvedValue({ code: 0, message: '', data: [variant] })
  vi.mocked(api.referencePromptPreview).mockResolvedValue({ code: 0, message: '', data: { prompt: '红裙设定', prompt_language: 'zh' } })
  vi.mocked(api.updateAssetVariant).mockImplementation(async (_aid, _vid, payload) => ({
    code: 0,
    message: '',
    data: { ...variant, ...payload, images: payload.images || variant.images } as AssetVariant,
  }))
  const wrapper = mount(AssetCreateDialog, {
    props: { open: true, kind: 'character', novelId: 94, asset: parentAsset },
    global: { components: { AppButton }, stubs: { Teleport: true } },
  })
  try {
    await flushPromises()
    // 编辑主形象本身时不出现自身主形象卡片
    await wrapper.findAll('.asset-mode button').find(btn => btn.text().includes('从角色库选择'))!.trigger('click')
    expect(wrapper.findAll('.asset-library__card').some(card => card.text().includes('红衣女子 · 主形象'))).toBe(false)

    // 切换到衍生形态「狐妖化身」后，「红衣女子 · 主形象」出现在列表首位并可直接选择覆盖
    await wrapper.get('[aria-label="切换到狐妖化身"]').trigger('click')
    await flushPromises()
    await wrapper.findAll('.asset-mode button').find(btn => btn.text().includes('从角色库选择'))!.trigger('click')
    await wrapper.findAll('.asset-library nav button').find(btn => btn.text().includes('项目人物'))!.trigger('click')
    const baseCard = wrapper.findAll('.asset-library__card').find(card => card.text().includes('红衣女子 · 主形象'))
    expect(baseCard).toBeDefined()
    await baseCard!.trigger('click')
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(api.updateAssetVariant).toHaveBeenCalledWith(
      parentAsset.id,
      variant.id,
      expect.objectContaining({
        images: ['/media/base-clean.png', '/media/armed.png'],
      }),
      null,
    )
  } finally {
    wrapper.unmount()
    delete document.documentElement.dataset.appTheme
  }
})

it.each([
  ['scene', AssetTypeEnum.SCENE, '从场景库选择', '暂无可用场景资产', '场景库'],
  ['prop', AssetTypeEnum.ITEM, '从道具库选择', '暂无可用道具资产', '道具库'],
] as const)(
  'filters %s library and reference picker by project across light/dark themes and async states',
  async (kind, expectedType, modeLabel, emptyText, refBtnLabel) => {
    for (const theme of ['light', 'dark'] as const) {
      document.documentElement.dataset.appTheme = theme
      const empty = { code: 0, message: '', data: { items: [], pagination: { page: 1, pages: 0, page_size: 24, total: 0 } } }
      vi.mocked(api.assetLibrary).mockResolvedValue(empty)
      vi.mocked(api.imageGenerationModels).mockResolvedValue({ code: 0, message: '', data: [] })

      let resolveProjects!: (val: unknown) => void
      vi.mocked(catalogApi.projects).mockImplementationOnce(() => new Promise(resolve => { resolveProjects = resolve }) as never)

      const wrapper = mount(AssetCreateDialog, {
        props: { open: true, kind, novelId: 9 },
        global: { components: { AppButton }, stubs: { Teleport: true } },
      })
      try {
        await flushPromises()
        // 1) 切换到「从场景库/道具库选择」，项目选择器在项目列表加载中处于 disabled 态
        await wrapper.findAll('.asset-mode button').find(btn => btn.text().includes(modeLabel))!.trigger('click')
        await wrapper.vm.$nextTick()
        let picker = wrapper.findAllComponents(AppSelect).find(c => c.props('ariaLabel') === '按项目筛选')!
        expect(picker).toBeDefined()
        expect(picker.props('disabled')).toBe(true)

        resolveProjects({ ...empty, data: { ...empty.data, items: [{ id: 31, name: '山村短剧' }, { id: 32, name: '竹林仙侠' }] } })
        await flushPromises()
        picker = wrapper.findAllComponents(AppSelect).find(c => c.props('ariaLabel') === '按项目筛选')!
        expect(picker.props('disabled')).toBe(false)
        expect(picker.props('options')).toEqual([
          { value: '', label: '全部项目' },
          { value: '31', label: '山村短剧' },
          { value: '32', label: '竹林仙侠' },
        ])
        expect(wrapper.get('.asset-library__state').text()).toContain(emptyText)

        // 2) 选择项目失败态与重试恢复成功态
        const targetItem: Asset = {
          ...editedAsset,
          id: 501,
          novel_id: 31,
          asset_type: expectedType,
          canonical_name: kind === 'scene' ? '山村农家院坝' : '老式铁剪刀',
          description: '项目专属设定',
          main_image: '/media/proj-asset.png',
        }
        vi.mocked(catalogApi.projectAssets)
          .mockRejectedValueOnce(new Error('项目资产加载超时'))
          .mockResolvedValueOnce({ ...empty, data: { ...empty.data, items: [targetItem] } } as never)

        picker.vm.$emit('update:modelValue', '31')
        await flushPromises()
        const alertBox = wrapper.get('.asset-library [role="alert"]')
        expect(alertBox.text()).toContain('项目资产加载超时')
        await alertBox.get('button').trigger('click')
        await flushPromises()

        expect(catalogApi.projectAssets).toHaveBeenLastCalledWith(31, expectedType)
        const card = wrapper.get('.asset-library__card')
        expect(card.text()).toContain(targetItem.canonical_name)
        await card.trigger('click')
        expect(card.classes()).toContain('is-active')

        // 3) 切回 AI 生成 -> 图生图参考图片的「场景库 / 道具库」同样具备按项目筛选下拉框
        await wrapper.findAll('.asset-mode button').find(btn => btn.text().includes('AI 生成'))!.trigger('click')
        await wrapper.findAll('.asset-reference-sources button').find(btn => btn.text().includes(refBtnLabel))!.trigger('click')
        await flushPromises()
        const refPicker = wrapper.findAllComponents(AppSelect).find(c => c.props('ariaLabel') === '按项目筛选')
        expect(refPicker).toBeDefined()
      } finally {
        wrapper.unmount()
        vi.mocked(catalogApi.projectAssets).mockReset()
        delete document.documentElement.dataset.appTheme
      }
    }
  },
)

it.each(['light', 'dark'])('switches scene prompt between four-view and single-scene and persists layout (%s)', async theme => {
  document.documentElement.dataset.appTheme = theme
  const fourViewPrompt =
    '生成四宫格画面，展示同一个空场景的四个环境机位，画幅 16:9。左上平视正面，右上高位俯瞰整体布局，左下移到空间另一端朝相反方向回看，右下从侧面呈现纵深。四格均使用透视，保持建筑、固定陈设、材料和尺度一致。只绘制静态环境，四格均无人物、动物、群像或临时道具。禁止生成任何文字、标签、Logo 或水印。\n\n' +
    '场景描述:\n\n' +
    '天衍宗宫殿内部是一处宽阔而幽静的东方修真宗门上位者寝殿，硬木雕花床榻与高脚青铜烛台。\n\n' +
    '四格都是空场景：只保留环境与固定陈设。包括远景、门窗及反射在内，画面中没有人物、动物、剪影或角色倒影。'
  const sceneAsset: Asset = {
    ...editedAsset,
    id: 95,
    asset_type: AssetTypeEnum.SCENE,
    canonical_name: '天衍宗宫殿',
    description: '宗门寝殿',
    base_traits: fourViewPrompt,
    metadata: { aspect_ratio: '16:9' },
  }
  const empty = { code: 0, message: '', data: { items: [], pagination: { page: 1, pages: 0, page_size: 24, total: 0 } } }
  const baseModel = imageModel(12, '场景模型')
  const sceneModel: ImageGenerationModel = {
    ...baseModel,
    capabilities: { ...baseModel.capabilities, aspect_ratios: ['16:9', '1:1'], default_aspect_ratio: '16:9' },
  }
  vi.mocked(api.assetLibrary).mockResolvedValue(empty)
  vi.mocked(api.imageGenerationModels).mockResolvedValue({ code: 0, message: '', data: [sceneModel] })
  vi.mocked(api.asset).mockResolvedValue({ code: 0, message: '', data: sceneAsset })
  vi.mocked(api.referencePromptPreview).mockResolvedValue({ code: 0, message: '', data: { prompt: fourViewPrompt, prompt_language: 'zh' } })
  vi.mocked(api.updateAsset).mockImplementation(async (_id, payload) => ({ code: 0, message: '', data: { ...sceneAsset, ...payload } as Asset }))
  vi.mocked(api.generateAsset).mockResolvedValue({ code: 0, message: '', data: { id: 'scene-task', task_type: 2, status: TaskStatusEnum.COMPLETED, created_at: '' } })

  // Character drawer must NOT render scene layout switcher
  const charWrapper = mount(AssetCreateDialog, {
    props: { open: true, kind: 'character', novelId: 9 },
    global: { components: { AppButton }, stubs: { Teleport: true } },
  })
  await flushPromises()
  expect(charWrapper.find('[data-test="scene-layout-switch"]').exists()).toBe(false)
  charWrapper.unmount()

  const wrapper = mount(AssetCreateDialog, {
    props: { open: true, kind: 'scene', novelId: 9, asset: sceneAsset },
    global: { components: { AppButton }, stubs: { Teleport: true } },
  })
  try {
    await flushPromises()
    const fourBtn = wrapper.get('[data-test="scene-layout-four"]')
    const singleBtn = wrapper.get('[data-test="scene-layout-single"]')
    expect(fourBtn.attributes('aria-pressed')).toBe('true')
    expect(fourBtn.classes()).toContain('is-active')
    expect(singleBtn.attributes('aria-pressed')).toBe('false')

    await singleBtn.trigger('click')
    await flushPromises()
    expect(singleBtn.attributes('aria-pressed')).toBe('true')
    expect(singleBtn.classes()).toContain('is-active')
    const singlePrompt = wrapper.getComponent(MaterialMentionInput).props('modelValue')
    expect(singlePrompt).toContain('生成单幅空场景画面，画幅 16:9。')
    expect(singlePrompt).not.toContain('四宫格')
    expect(singlePrompt).not.toContain('四格')
    expect(singlePrompt).toContain('天衍宗宫殿内部是一处宽阔而幽静的东方修真宗门上位者寝殿')

    // Round-trip back to four-view and then back to single-scene before submitting
    await fourBtn.trigger('click')
    await flushPromises()
    expect(wrapper.getComponent(MaterialMentionInput).props('modelValue')).toBe(fourViewPrompt)

    await singleBtn.trigger('click')
    await flushPromises()
    await wrapper.findAll('.asset-dialog__footer button').find(btn => btn.text().includes('生成图片'))!.trigger('click')
    await flushPromises()

    expect(api.updateAsset).toHaveBeenCalledWith(
      95,
      expect.objectContaining({
        base_traits: expect.stringContaining('生成单幅空场景画面，画幅 16:9。'),
        metadata: expect.objectContaining({ reference_layout: 'scene_single_view' }),
      }),
      expect.anything(),
    )
  } finally {
    wrapper.unmount()
    delete document.documentElement.dataset.appTheme
  }
})

it.each(['light', 'dark'] as const)('renders inline in panel mode without backdrop, emits prev/next navigation, and flushes pending auto-save when switching assets (%s)', async (theme) => {
  document.documentElement.dataset.appTheme = theme
  document.body.style.overflow = ''
  const firstAsset: Asset = {
    id: 101,
    novel_id: 9,
    asset_type: AssetTypeEnum.PERSON,
    canonical_name: '林月儿',
    description: '天衍宗弟子',
    main_image: '/media/lin.png',
    metadata: { gender: '女', age_group: '青年' },
    created_at: '',
    updated_at: '',
  }
  const secondAsset: Asset = {
    id: 102,
    novel_id: 9,
    asset_type: AssetTypeEnum.PERSON,
    canonical_name: '苏玄',
    description: '杂役弟子',
    main_image: '/media/su.png',
    metadata: { gender: '男', age_group: '青年' },
    created_at: '',
    updated_at: '',
  }
  vi.mocked(api.imageGenerationModels).mockResolvedValue({ code: 0, message: '', data: [] })
  vi.mocked(api.digitalHumans).mockResolvedValue(digitalHumanPage)
  vi.mocked(api.assetLibrary).mockResolvedValue({
    code: 0,
    message: '',
    data: { items: [], pagination: { page: 1, pages: 0, page_size: 24, total: 0 } },
  })
  vi.mocked(api.asset).mockImplementation(async id => ({
    code: 0,
    message: '',
    data: id === 102 ? secondAsset : firstAsset,
  }))
  vi.mocked(api.referencePromptPreview).mockResolvedValue({
    code: 0,
    message: '',
    data: { prompt: '角色四视图设定', prompt_language: 'zh' },
  })
  vi.mocked(api.updateAsset).mockImplementation(async (id, payload) => ({
    code: 0,
    message: '',
    data: { ...(id === 102 ? secondAsset : firstAsset), canonical_name: payload.canonical_name || '林月儿' },
  }))

  const wrapper = mount(AssetCreateDialog, {
    props: {
      presentation: 'panel',
      open: true,
      kind: 'character',
      novelId: 9,
      asset: firstAsset,
      canPrevAsset: true,
      canNextAsset: true,
    },
    global: { components: { AppButton }, stubs: { Teleport: true } },
  })
  try {
    await flushPromises()
    expect(wrapper.find('.asset-dialog.is-panel').exists()).toBe(true)
    expect(wrapper.find('.asset-dialog-backdrop').exists()).toBe(false)
    expect(document.body.style.overflow).toBe('')
    expect(wrapper.get('.asset-dialog__header.is-panel-header h2').text()).toBe('林月儿')
    expect(wrapper.find('.asset-dialog__body .asset-variant-strip').exists()).toBe(true)

    await wrapper.get('.asset-stage-nav.is-prev').trigger('click')
    await wrapper.get('.asset-stage-nav.is-next').trigger('click')
    expect(wrapper.emitted('prev-asset')).toHaveLength(1)
    expect(wrapper.emitted('next-asset')).toHaveLength(1)

    // Modify firstAsset name to queue debounced auto-save, then switch to secondAsset immediately
    vi.mocked(api.updateAsset).mockClear()
    const nameInput = wrapper.get('.asset-form-grid input[type="text"], .asset-form-grid input:not([type])')
    await nameInput.setValue('林月儿·内门')
    await wrapper.setProps({ asset: secondAsset })
    await flushPromises()

    expect(api.updateAsset).toHaveBeenCalledTimes(1)
    expect(api.updateAsset).toHaveBeenCalledWith(
      101,
      expect.objectContaining({ canonical_name: '林月儿·内门' }),
      null,
    )
    expect(wrapper.get('.asset-dialog__header.is-panel-header h2').text()).toBe('苏玄')
  } finally {
    wrapper.unmount()
    delete document.documentElement.dataset.appTheme
  }
})

it.each(['light', 'dark'])('shows auto-referenced base image, prompt guidance, and reference history for variants (%s)', async theme => {
  document.documentElement.dataset.appTheme = theme
  vi.clearAllMocks()
  const baseAsset: Asset = {
    ...editedAsset,
    id: 915,
    canonical_name: '余白',
    main_image: '/media/assets/yubai.png',
  }
  const youngVariant: AssetVariant = {
    id: 30,
    asset_id: 915,
    name: '少年余白',
    base_traits: '十五岁少年余白角色设定',
    images: [],
    created_at: editedAsset.created_at,
    updated_at: editedAsset.updated_at,
  }
  vi.mocked(api.digitalHumans).mockResolvedValue(digitalHumanPage)
  vi.mocked(api.assetLibrary).mockResolvedValue({ code: 0, message: 'ok', data: { items: [], pagination: { total: 0, page: 1, page_size: 24, pages: 0 } } })
  vi.mocked(api.imageGenerationModels).mockResolvedValue({ code: 0, message: 'ok', data: [imageModel(12, '版本模型')] })
  vi.mocked(api.asset).mockResolvedValue({ code: 0, message: 'ok', data: baseAsset })
  vi.mocked(api.assetVariants).mockResolvedValue({ code: 0, message: 'ok', data: [youngVariant] })
  vi.mocked(api.referencePromptPreview).mockResolvedValue({ code: 0, message: 'ok', data: { prompt: editedAsset.base_traits || '', prompt_language: 'zh' } })
  vi.mocked(api.assetGenerationHistory).mockImplementation(async (_id, variantId) => ({
    code: 0,
    message: 'ok',
    data: variantId === 30
      ? [{
          id: 'variant-run-1',
          status: TaskStatusEnum.FAILED,
          images: [],
          error_message: '单张参考图不能超过 8 MB。',
          model: 'gpt-image-2.5-sunburst',
          clarity: '2K',
          aspect_ratio: '16:9',
          output_format: 'png',
          reference_images: ['/media/assets/yubai.png'],
          image_reference_bindings: [{ asset_id: 915, variant_id: null, image_number: 1, name: '余白' }],
          created_at: '2026-12-15T17:05:25.000Z',
        }]
      : [],
  }))

  const wrapper = mount(AssetCreateDialog, {
    props: { open: true, kind: 'character', novelId: 9, asset: baseAsset },
    global: { components: { AppButton }, stubs: { Teleport: true } },
  })
  try {
    await flushPromises()
    await wrapper.get('button[aria-label="切换到少年余白"]').trigger('click')
    await flushPromises()

    expect(wrapper.get('.asset-reference-input > header span').text()).toBe('1/10')
    expect(wrapper.get('.asset-reference-input__grid').text()).toContain('参考图 1 · 主形象')
    expect(wrapper.get<HTMLImageElement>('.asset-reference-input__grid img').attributes('src')).toBe('/media/assets/derivatives/yubai-thumbnail.webp')
    expect(wrapper.find('.asset-reference-input__grid .reference-media-strip__card-remove').exists()).toBe(false)

    expect(wrapper.find('[data-test="asset-prompt-auto-ref"]').exists()).toBe(false)
    const promptEditor = wrapper.getComponent(MaterialMentionInput)
    expect(promptEditor.props('modelValue')).toContain('十五岁少年余白角色设定')
    expect(promptEditor.props('modelValue')).toContain('资产一致性参考：@{参考图1}：余白')
    expect(promptEditor.props('mentions')).toEqual(expect.arrayContaining([
      expect.objectContaining({ syntax: '@{参考图1}', hasImage: true }),
    ]))

    // 用户可以直接编辑或删掉 @ 引用，保存时记录 identity_reference_omitted
    vi.mocked(api.updateAssetVariant).mockResolvedValue({ code: 0, message: 'ok', data: youngVariant })
    promptEditor.vm.$emit('update:modelValue', '用户手动改写后的纯文本提示词')
    await flushPromises()
    await wrapper.get('.asset-dialog').trigger('submit')
    await flushPromises()
    expect(api.updateAssetVariant).toHaveBeenCalledWith(
      915,
      30,
      expect.objectContaining({
        base_traits: '用户手动改写后的纯文本提示词',
        metadata: expect.objectContaining({
          identity_reference_omitted: true,
        }),
      }),
      '十五岁少年余白角色设定',
    )

    expect(api.assetGenerationHistory).toHaveBeenCalledWith(915, 30)
    expect(wrapper.get('[data-test="asset-history-refs"]').text()).toContain('已引用：参考图 1（余白）')

    // When the base asset does not have a main image yet, show a pending placeholder card instead of an empty strip.
    await wrapper.setProps({ asset: { ...baseAsset, main_image: undefined } })
    await flushPromises()
    expect(wrapper.get('.asset-reference-input__grid').text()).toContain('参考图 1 · 主形象')
    expect(wrapper.get('.asset-reference-input__grid').text()).toContain('待生成')
  } finally {
    wrapper.unmount()
    delete document.documentElement.dataset.appTheme
  }
})

it.each([
  ['prop', AssetTypeEnum.ITEM, '薯根', '掰开的两块薯根', '道具一致性参考：@{参考图1}：薯根'],
  ['scene', AssetTypeEnum.SCENE, '破败山神庙', '暴雨夜破败山神庙', '场景一致性参考：@{参考图1}：破败山神庙'],
] as const)('injects %s-specific @ reference syntax directly into editable prompt', async (kind, assetType, baseName, variantName, expectedPrefix) => {
  vi.clearAllMocks()
  const baseAsset: Asset = {
    ...editedAsset,
    id: 932,
    asset_type: assetType,
    canonical_name: baseName,
    main_image: '/media/assets/base.png',
  }
  const variant: AssetVariant = {
    id: 32,
    asset_id: 932,
    name: variantName,
    base_traits: `${variantName}设计描述`,
    images: [],
    created_at: editedAsset.created_at,
    updated_at: editedAsset.updated_at,
  }
  vi.mocked(api.assetLibrary).mockResolvedValue({ code: 0, message: 'ok', data: { items: [], pagination: { total: 0, page: 1, page_size: 24, pages: 0 } } })
  vi.mocked(api.imageGenerationModels).mockResolvedValue({ code: 0, message: 'ok', data: [] })
  vi.mocked(api.asset).mockResolvedValue({ code: 0, message: 'ok', data: baseAsset })
  vi.mocked(api.assetVariants).mockResolvedValue({ code: 0, message: 'ok', data: [variant] })
  vi.mocked(api.referencePromptPreview).mockResolvedValue({ code: 0, message: 'ok', data: { prompt: '', prompt_language: 'zh' } })

  const wrapper = mount(AssetCreateDialog, {
    props: { open: true, kind, novelId: 9, asset: baseAsset, initialVariantId: 32 },
    global: { components: { AppButton }, stubs: { Teleport: true } },
  })
  try {
    await flushPromises()
    const promptValue = wrapper.getComponent(MaterialMentionInput).props('modelValue') as string
    expect(promptValue).toContain(expectedPrefix)
    expect(promptValue).not.toContain('年龄')
    expect(promptValue).not.toContain('装束')
  } finally {
    wrapper.unmount()
  }
})

it.each(['light', 'dark'])('persists variant episode selection via footer save and auto-save on switch without regenerating (%s)', async theme => {
  document.documentElement.dataset.appTheme = theme
  vi.clearAllMocks()
  const baseAsset: Asset = { ...editedAsset, id: 940, canonical_name: '苏灿', main_image: '/media/assets/sucan.png' }
  const variant: AssetVariant = {
    id: 41,
    asset_id: 940,
    name: '苏灿·锦缎常服',
    description: '富家公子日常形态',
    base_traits: '锦缎常服提示词',
    chapter_numbers: [4, 5, 6, 7, 8, 9],
    images: ['/media/assets/sucan-variant.png'],
    created_at: editedAsset.created_at,
    updated_at: editedAsset.updated_at,
  }
  vi.mocked(api.digitalHumans).mockResolvedValue(digitalHumanPage)
  vi.mocked(api.assetLibrary).mockResolvedValue({ code: 0, message: 'ok', data: { items: [], pagination: { total: 0, page: 1, page_size: 24, pages: 0 } } })
  vi.mocked(api.imageGenerationModels).mockResolvedValue({ code: 0, message: 'ok', data: [imageModel(12, 'Seedream')] })
  vi.mocked(api.asset).mockResolvedValue({ code: 0, message: 'ok', data: baseAsset })
  vi.mocked(api.assetVariants).mockResolvedValue({ code: 0, message: 'ok', data: [variant] })
  vi.mocked(api.referencePromptPreview).mockResolvedValue({ code: 0, message: 'ok', data: { prompt: '', prompt_language: 'zh' } })
  vi.mocked(api.updateAssetVariant).mockImplementation(async (_aid, _vid, payload) => ({
    code: 0,
    message: 'ok',
    data: { ...variant, ...payload, chapter_numbers: payload.chapter_numbers ?? variant.chapter_numbers } as AssetVariant,
  }))

  const wrapper = mount(AssetCreateDialog, {
    props: {
      open: true,
      kind: 'character',
      novelId: 9,
      asset: baseAsset,
      presentation: 'panel',
      episodeNumbers: Array.from({ length: 12 }, (_, i) => i + 1),
    },
    global: { components: { AppButton }, stubs: { Teleport: true } },
  })
  try {
    await flushPromises()
    await wrapper.get('button[aria-label="切换到苏灿·锦缎常服"]').trigger('click')
    await flushPromises()
    expect(api.updateAssetVariant).not.toHaveBeenCalled()

    const saveVariantButton = wrapper.findAll('.asset-dialog__footer button').find(btn => btn.text().includes('保存此版本'))
    expect(saveVariantButton).toBeDefined()

    wrapper.getComponent(EpisodeSelectionPicker).vm.$emit('update:modelValue', [1, 2, 3])
    await flushPromises()
    await saveVariantButton!.trigger('click')
    await wrapper.get('.asset-dialog').trigger('submit')
    await flushPromises()

    expect(api.updateAssetVariant).toHaveBeenCalledWith(940, 41, expect.objectContaining({
      name: '苏灿·锦缎常服',
      chapter_numbers: [1, 2, 3],
    }), '锦缎常服提示词')
    expect(api.generateAsset).not.toHaveBeenCalled()

    vi.mocked(api.updateAssetVariant).mockClear()
    wrapper.getComponent(EpisodeSelectionPicker).vm.$emit('update:modelValue', [5, 6])
    await flushPromises()
    await wrapper.get('button[aria-label="切换到主形象"]').trigger('click')
    await flushPromises()

    expect(api.updateAssetVariant).toHaveBeenCalledWith(940, 41, expect.objectContaining({
      chapter_numbers: [5, 6],
    }), expect.stringContaining('锦缎常服提示词'))
    expect(api.generateAsset).not.toHaveBeenCalled()

    await wrapper.get('button[aria-label="切换到苏灿·锦缎常服"]').trigger('click')
    await flushPromises()
    vi.mocked(api.updateAssetVariant).mockClear()
    await wrapper.get('.asset-variant-editor .is-description input').setValue('')
    await wrapper.get('.asset-dialog').trigger('submit')
    await flushPromises()
    expect(api.updateAssetVariant).toHaveBeenCalledWith(940, 41, expect.objectContaining({
      description: '',
    }), expect.stringContaining('锦缎常服提示词'))
  } finally {
    wrapper.unmount()
  }
})

it('real EpisodeSelectionPicker flow auto-saves after debounce, queues concurrent edits, and flushes on close or asset switch', async () => {
  vi.clearAllMocks()
  const assetA: Asset = { ...editedAsset, id: 950, canonical_name: '苏灿', main_image: '/media/assets/sucan.png' }
  const assetB: Asset = { ...editedAsset, id: 951, canonical_name: '赵无极', main_image: '/media/assets/zhao.png' }
  const variantA: AssetVariant = {
    id: 51,
    asset_id: 950,
    name: '苏灿·锦缎常服',
    description: '原描述',
    base_traits: '锦缎常服提示词',
    chapter_numbers: [4, 5],
    images: ['/media/assets/sucan-variant.png'],
    created_at: editedAsset.created_at,
    updated_at: editedAsset.updated_at,
  }
  vi.mocked(api.digitalHumans).mockResolvedValue(digitalHumanPage)
  vi.mocked(api.assetLibrary).mockResolvedValue({ code: 0, message: 'ok', data: { items: [], pagination: { total: 0, page: 1, page_size: 24, pages: 0 } } })
  vi.mocked(api.imageGenerationModels).mockResolvedValue({ code: 0, message: 'ok', data: [imageModel(12, 'Seedream')] })
  vi.mocked(api.asset).mockImplementation(async id => ({ code: 0, message: 'ok', data: id === 951 ? assetB : assetA }))
  vi.mocked(api.assetVariants).mockImplementation(async id => ({ code: 0, message: 'ok', data: id === 950 ? [variantA] : [] }))
  vi.mocked(api.referencePromptPreview).mockResolvedValue({ code: 0, message: 'ok', data: { prompt: '', prompt_language: 'zh' } })

  let resolveFirstSave!: (value: { code: number; message: string; data: AssetVariant }) => void
  vi.mocked(api.updateAssetVariant)
    .mockImplementationOnce((_aid, _vid, payload) => new Promise(resolve => {
      resolveFirstSave = resolve
      void payload
    }))
    .mockImplementation(async (_aid, _vid, payload) => ({
      code: 0,
      message: 'ok',
      data: { ...variantA, ...payload, chapter_numbers: payload.chapter_numbers ?? variantA.chapter_numbers } as AssetVariant,
    }))

  const wrapper = mount(AssetCreateDialog, {
    props: {
      open: true,
      kind: 'character',
      novelId: 9,
      asset: assetA,
      presentation: 'panel',
      chapterNumber: 4,
      episodeNumbers: [1, 2, 3, 4, 5, 6, 7, 8],
    },
    global: { components: { AppButton } },
  })
  try {
    await flushPromises()
    await wrapper.get('button[aria-label="切换到苏灿·锦缎常服"]').trigger('click')
    await flushPromises()

    // 1) Interact with real EpisodeSelectionPicker DOM (teleported to document.body): open popover, toggle episode 6, click 完成
    await wrapper.get('.episode-picker__trigger').trigger('click')
    const ep6 = Array.from(document.body.querySelectorAll<HTMLButtonElement>('.episode-picker__grid button')).find(btn => btn.textContent?.trim() === '6')!
    ep6.click()
    const done1 = Array.from(document.body.querySelectorAll<HTMLButtonElement>('.episode-picker__panel footer button')).find(btn => btn.textContent?.trim() === '完成')!
    done1.click()
    await flushPromises()
    expect(api.updateAssetVariant).not.toHaveBeenCalled()

    // Wait past 600ms debounce -> 1st auto-save starts (still in-flight)
    await new Promise(resolve => setTimeout(resolve, 650))
    await flushPromises()
    expect(api.updateAssetVariant).toHaveBeenCalledTimes(1)
    expect(api.updateAssetVariant).toHaveBeenNthCalledWith(1, 950, 51, expect.objectContaining({
      chapter_numbers: [4, 5, 6],
    }), '锦缎常服提示词')

    // 2) While 1st auto-save is STILL in-flight, user clears episodes and switches to Asset B -> queued save must NOT be dropped
    await wrapper.get('.episode-picker__trigger').trigger('click')
    const clearBtn = Array.from(document.body.querySelectorAll<HTMLButtonElement>('.episode-picker__toolbar button')).find(btn => btn.textContent?.trim() === '清空')!
    clearBtn.click()
    const done2 = Array.from(document.body.querySelectorAll<HTMLButtonElement>('.episode-picker__panel footer button')).find(btn => btn.textContent?.trim() === '完成')!
    done2.click()
    await flushPromises()
    await wrapper.setProps({ asset: assetB })
    await flushPromises()
    expect(api.updateAssetVariant).toHaveBeenCalledTimes(1)

    // Resolve 1st auto-save -> queued 2nd save immediately fires for Asset A's variant 51 with chapter_numbers: []
    resolveFirstSave({
      code: 0,
      message: 'ok',
      data: { ...variantA, base_traits: '更新后的提示词', chapter_numbers: [4, 5, 6] },
    })
    await flushPromises()
    expect(api.updateAssetVariant).toHaveBeenCalledTimes(2)
    expect(api.updateAssetVariant).toHaveBeenNthCalledWith(2, 950, 51, expect.objectContaining({
      chapter_numbers: [],
    }), '更新后的提示词')
  } finally {
    wrapper.unmount()
  }
})

it('does not auto-create a new variant or save empty variant names, and recovers cleanly after a save error', async () => {
  vi.useFakeTimers()
  vi.clearAllMocks()
  const baseAsset: Asset = { ...editedAsset, id: 960, canonical_name: '苏灿', main_image: '/media/assets/sucan.png' }
  const createdVariant: AssetVariant = {
    id: 61,
    asset_id: 960,
    name: '夜行衣',
    description: '',
    base_traits: '夜行衣提示词',
    chapter_numbers: [7, 8],
    images: [],
    created_at: editedAsset.created_at,
    updated_at: editedAsset.updated_at,
  }
  vi.mocked(api.digitalHumans).mockResolvedValue(digitalHumanPage)
  vi.mocked(api.assetLibrary).mockResolvedValue({ code: 0, message: 'ok', data: { items: [], pagination: { total: 0, page: 1, page_size: 24, pages: 0 } } })
  vi.mocked(api.imageGenerationModels).mockResolvedValue({ code: 0, message: 'ok', data: [imageModel(12, 'Seedream')] })
  vi.mocked(api.asset).mockResolvedValue({ code: 0, message: 'ok', data: baseAsset })
  vi.mocked(api.assetVariants).mockResolvedValue({ code: 0, message: 'ok', data: [] })
  vi.mocked(api.referencePromptPreview).mockResolvedValue({ code: 0, message: 'ok', data: { prompt: '', prompt_language: 'zh' } })
  vi.mocked(api.createAssetVariant).mockResolvedValue({ code: 0, message: 'ok', data: createdVariant })
  vi.mocked(api.updateAssetVariant)
    .mockRejectedValueOnce(new Error('临时网络波动'))
    .mockResolvedValueOnce({ code: 0, message: 'ok', data: { ...createdVariant, chapter_numbers: [7, 8, 9] } })

  const wrapper = mount(AssetCreateDialog, {
    props: {
      open: true,
      kind: 'character',
      novelId: 9,
      asset: baseAsset,
      presentation: 'panel',
      episodeNumbers: [1, 2, 3, 4, 5, 6, 7, 8, 9],
    },
    global: { components: { AppButton }, stubs: { Teleport: true } },
  })
  try {
    await vi.advanceTimersByTimeAsync(0)
    await wrapper.get('.asset-variant-item.is-add').trigger('click')
    await wrapper.get('.asset-variant-editor label:first-of-type input').setValue('夜行衣')
    wrapper.getComponent(EpisodeSelectionPicker).vm.$emit('update:modelValue', [7, 8])
    await vi.advanceTimersByTimeAsync(1000)
    expect(api.createAssetVariant).not.toHaveBeenCalled()

    // Explicit save via footer button creates the new variant without generating an image
    await wrapper.get('.asset-dialog').trigger('submit')
    await vi.advanceTimersByTimeAsync(0)
    expect(api.createAssetVariant).toHaveBeenCalledTimes(1)
    expect(api.generateAsset).not.toHaveBeenCalled()

    // Empty name disables save and prevents auto-save
    await wrapper.get('.asset-variant-editor label:first-of-type input').setValue('   ')
    await vi.advanceTimersByTimeAsync(1000)
    expect(api.updateAssetVariant).not.toHaveBeenCalled()
    expect(wrapper.findAll('.asset-dialog__footer button').find(btn => btn.text().includes('保存此版本'))!.attributes('disabled')).toBeDefined()

    // Restore name, edit episodes -> 1st auto-save fails -> manual retry via submit succeeds
    await wrapper.get('.asset-variant-editor label:first-of-type input').setValue('夜行衣')
    wrapper.getComponent(EpisodeSelectionPicker).vm.$emit('update:modelValue', [7, 8, 9])
    await vi.advanceTimersByTimeAsync(600)
    expect(api.updateAssetVariant).toHaveBeenCalledTimes(1)

    await wrapper.get('.asset-dialog').trigger('submit')
    await vi.advanceTimersByTimeAsync(0)
    expect(api.updateAssetVariant).toHaveBeenCalledTimes(2)
    expect(api.updateAssetVariant).toHaveBeenLastCalledWith(960, 61, expect.objectContaining({
      chapter_numbers: [7, 8, 9],
    }), '夜行衣提示词')
  } finally {
    wrapper.unmount()
    vi.useRealTimers()
  }
})
