import { flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import { beforeEach, expect, it, vi } from 'vitest'
import HomePage from './HomePage.vue'
import { applySavedLocale, beginLocaleChange, setLocale, tr } from '@/i18n'
import { api } from '@/api'
import { clipApi } from '@/features/creation-agent/clipApi'
import type { ClipSession } from '@/features/creation-agent/clipApi'
import type { VideoGenerationModel, ImageGenerationModel } from '@/types'

const ok = <T,>(data: T) => ({ code: 0, message: 'ok', data })
const video = { config_id: 22, name: '团队视频模型', capabilities: { aspect_ratios: ['16:9', '9:16'], resolutions: ['720p', '1080p'], duration_min: 5, duration_max: 10, max_reference_images: 9, max_reference_videos: 3, max_reference_audios: 3, default_aspect_ratio: '16:9' } } as VideoGenerationModel
const image = { config_id: 31, name: '团队图片模型', capabilities: { aspect_ratios: ['1:1', '16:9'], clarities: ['2K'], default_aspect_ratio: '1:1' } } as ImageGenerationModel
const select = { props: ['modelValue', 'options', 'ariaLabel', 'disabled'], emits: ['update:modelValue'], template: `<select :aria-label="ariaLabel" :value="modelValue" :disabled="disabled" @change="$emit('update:modelValue', $event.target.value)"><option v-for="option in options" :key="typeof option === 'string' ? option : option.value" :value="typeof option === 'string' ? option : option.value">{{ typeof option === 'string' ? option : option.label }}</option></select>` }

beforeEach(() => {
  vi.restoreAllMocks()
  vi.spyOn(api, 'videoGenerationModels').mockResolvedValue(ok([video]))
  vi.spyOn(api, 'imageGenerationModels').mockResolvedValue(ok([image]))
  vi.spyOn(api, 'experienceShowcase').mockResolvedValue(ok([]))
  vi.spyOn(clipApi, 'recent').mockResolvedValue(ok([]))
  vi.spyOn(clipApi, 'quote').mockResolvedValue(ok({estimated_cost:'0.5',available_balance:'10',shortfall:'0',currency:'CNY',allowed:true,reason:'',note:'按实际用量结算'}))
})
async function settleQuote() { await new Promise(resolve => setTimeout(resolve, 275)); await flushPromises() }
async function render(path = '/') {
  const router = createRouter({ history: createMemoryHistory(), routes: [
    { path: '/', component: {template:'<div />'} },
    { path: '/create/clip/:projectId', name: 'clip-studio', component: {template:'<div />'} },
  ] })
  await router.push(path); await router.isReady()
  const wrapper = mount(HomePage, { global: { plugins: [createPinia(), router], stubs: { AppSelect: select, ClipReferencePrompt: {props:['modelValue','references','placeholder'],emits:['update:modelValue','remove'],template:'<div><textarea id="clip-idea" :value="modelValue" :placeholder="placeholder" @input="$emit(\'update:modelValue\', $event.target.value)" /><slot name="inspirations" /><slot name="upload" /></div>'} } } })
  await flushPromises()
  await settleQuote()
  return {wrapper, router}
}
it('uses configured models, real empty works, and keeps series in My Creation', async () => {
  const {wrapper} = await render()
  expect(wrapper.text()).toContain('具现想象')
  expect(wrapper.findAll('.home-shortcuts > a')).toHaveLength(4)
  expect(wrapper.text()).toContain('团队视频模型')
  expect(wrapper.text()).toContain('还没有公开作品')
  expect(wrapper.get('a[href="/projects"]').text()).toContain('我的创作')
  expect(wrapper.text()).not.toContain('42.8w')
  expect(wrapper.text()).not.toContain('Wan 3.0')
  expect(wrapper.get('[aria-label="立即生成"]').attributes('disabled')).toBeDefined()
})

it('shows only the three most recent clips in the returned order',async()=>{
  vi.mocked(clipApi.recent).mockResolvedValue(ok(Array.from({length:8},(_,index)=>({
    project_id:108-index,name:`片段 ${108-index}`,aspect_ratio:'16:9',created_at:'2026-11-10T00:00:00Z',
  }))))
  const {wrapper}=await render()
  const links=wrapper.findAll('.recent-list a')
  expect(links).toHaveLength(3)
  expect(links.map(link=>link.attributes('href'))).toEqual(['/create/clip/108','/create/clip/107','/create/clip/106'])
  expect(wrapper.get('.recent-list').text()).not.toContain('片段 105')
  wrapper.unmount()
})

it.each(['light','dark'])('keeps the sliding switch, selected state and draft synchronized during rapid switching (%s)',async theme=>{
  document.documentElement.dataset.appTheme=theme
  const {wrapper}=await render()
  const control=wrapper.get('.composer-tabs')
  const [videoButton,imageButton]=control.findAll('button')
  await wrapper.get('#clip-idea').setValue('保留这个画面描述')
  expect(control.classes()).not.toContain('is-image')
  expect(videoButton!.attributes('aria-pressed')).toBe('true')
  await imageButton!.trigger('click')
  expect(control.classes()).toContain('is-image')
  expect(imageButton!.attributes('aria-pressed')).toBe('true')
  expect(wrapper.text()).toContain('团队图片模型')
  await videoButton!.trigger('click')
  await imageButton!.trigger('click')
  await videoButton!.trigger('click')
  expect(control.classes()).not.toContain('is-image')
  expect(videoButton!.attributes('aria-pressed')).toBe('true')
  expect(imageButton!.attributes('aria-pressed')).toBe('false')
  expect(wrapper.text()).toContain('团队视频模型')
  expect((wrapper.get('#clip-idea').element as HTMLTextAreaElement).value).toBe('保留这个画面描述')
  wrapper.unmount()
  delete document.documentElement.dataset.appTheme
})

it.each(['light','dark'])('defaults to direct creation and switches Agent/direct without losing the draft (%s)',async theme=>{
  document.documentElement.dataset.appTheme=theme
  const create=vi.spyOn(clipApi,'create').mockRejectedValue(new Error('保留界面用于测试'))
  const {wrapper}=await render()
  const control=wrapper.get('.composer-mode-switch')
  const [agent,direct]=control.findAll('button')
  expect(control.findAll('button').map(button=>button.text())).toEqual(['Agent','直创'])
  expect(control.classes()).toContain('is-direct')
  expect(direct!.attributes('aria-pressed')).toBe('true')
  expect(wrapper.find('select[aria-label="创作方式"]').exists()).toBe(false)
  expect(clipApi.quote).toHaveBeenLastCalledWith(expect.objectContaining({mode:'direct'}),expect.any(AbortSignal))
  await wrapper.get('#clip-idea').setValue('保留原样的创意描述')
  await agent!.trigger('click')
  expect(control.classes()).not.toContain('is-direct')
  expect(agent!.attributes('aria-pressed')).toBe('true')
  expect(wrapper.get('[aria-label="开始创作"]').attributes('disabled')).toBeDefined()
  expect(wrapper.get('[aria-label="开始创作"]').attributes('aria-busy')).toBe('true')
  await settleQuote()
  expect(clipApi.quote).toHaveBeenLastCalledWith(expect.objectContaining({mode:'agent'}),expect.any(AbortSignal))
  await wrapper.get('[aria-label="开始创作"]').trigger('click');await flushPromises()
  expect(create).toHaveBeenLastCalledWith(expect.objectContaining({mode:'agent',prompt:'保留原样的创意描述'}))
  const restored=wrapper.get('.composer-mode-switch')
  await restored.findAll('button')[1]!.trigger('click');await settleQuote()
  expect(restored.classes()).toContain('is-direct')
  expect((wrapper.get('#clip-idea').element as HTMLTextAreaElement).value).toBe('保留原样的创意描述')
  await wrapper.get('[aria-label="立即生成"]').trigger('click');await flushPromises()
  expect(create).toHaveBeenLastCalledWith(expect.objectContaining({mode:'direct',prompt:'保留原样的创意描述'}))
  wrapper.unmount()
  delete document.documentElement.dataset.appTheme
})

it.each(['light', 'dark'])('renders the English home, categories and quote warnings without rewriting user content (%s)', async theme => {
  document.documentElement.dataset.appTheme = theme
  setLocale('en')
  vi.mocked(clipApi.quote).mockResolvedValue(ok({ estimated_cost: '0.5', available_balance: null, shortfall: null,
    currency: 'CNY', allowed: false, reason: '请先切换到要创建作品的团队', note: '' }))
  const work = { id: 'work-1', title: '保留原作标题', cover: '', video_url: '', episodes_count: 1, duration: '00:05',
    category: '写实通用', tags: [], heat: '', description: '创作者的原文说明', author: '作者原名', novel_id: 1 }
  vi.mocked(api.experienceShowcase).mockResolvedValue(ok([work, { ...work, id: 'work-2', category: '3D仙侠', novel_id: 2 }]))
  const { wrapper } = await render()
  expect(wrapper.get('.home-heading').text()).toContain('Imagine it')
  expect(wrapper.get('.home-heading').text()).not.toMatch(/[\u4e00-\u9fff]/)
  for (const selector of ['.composer-tabs', '.models-label', '.inspiration-list', '.upload-reference', '.composer-settings', '.composer-actions', '.home-shortcuts', '.gallery-heading', '.showcase-filters', '.composer-quote-warning']) {
    expect(wrapper.get(selector).text(), selector).not.toMatch(/[\u4e00-\u9fff]/)
  }
  expect(wrapper.get('.showcase-filters').text()).toContain('General realism')
  expect(wrapper.get('.showcase-filters').text()).toContain('3D xianxia')
  expect(wrapper.get('.composer-quote-warning').text()).toContain('Switch to the team you want to create in first')
  expect(wrapper.get('.work-title').text()).toBe(work.title)
  expect(wrapper.get('.work-description').text()).toBe(work.description)
  await wrapper.get('#clip-idea').setValue('保留我的提示词 @{图片1}')
  setLocale('zh')
  await flushPromises()
  expect(wrapper.get('.home-heading').text()).toContain('具现想象')
  expect((wrapper.get('textarea').element as HTMLTextAreaElement).value).toBe('保留我的提示词 @{图片1}')
  wrapper.unmount()
  delete document.documentElement.dataset.appTheme
})

it('uses the current language for inspiration only when the user chooses it', async () => {
  const { wrapper } = await render()
  await wrapper.findAll('.inspiration-list button')[0]!.trigger('click')
  const chineseDraft = (wrapper.get('textarea').element as HTMLTextAreaElement).value
  setLocale('en')
  await flushPromises()
  expect((wrapper.get('textarea').element as HTMLTextAreaElement).value).toBe(chineseDraft)
  expect(wrapper.findAll('.inspiration-list button')[0]!.text()).toBe('Rainy pursuit')
  await wrapper.findAll('.inspiration-list button')[0]!.trigger('click')
  const englishDraft = (wrapper.get('textarea').element as HTMLTextAreaElement).value
  expect(englishDraft).toContain('On a rainy street at night')
  expect(englishDraft).not.toMatch(/[\u4e00-\u9fff]/)
  setLocale('zh')
  await flushPromises()
  expect((wrapper.get('textarea').element as HTMLTextAreaElement).value).toBe(englishDraft)
})

it('updates already displayed load errors when the language changes', async () => {
  vi.mocked(api.videoGenerationModels).mockRejectedValue(new Error('unavailable'))
  vi.mocked(api.experienceShowcase).mockRejectedValue(new Error('unavailable'))
  const { wrapper } = await render()
  expect(wrapper.get('.home-error').text()).toContain('部分创作配置未能加载')
  setLocale('en')
  await flushPromises()
  expect(wrapper.get('.home-error').text()).toContain('Some creation settings could not load')
  expect(wrapper.get('.gallery-state').text()).toContain('Works are temporarily unavailable')
  setLocale('zh')
  await flushPromises()
  expect(wrapper.get('.home-error').text()).toContain('部分创作配置未能加载')
  expect(api.videoGenerationModels).toHaveBeenCalledOnce()
})

it('waits for language persistence before refreshing quote messages or starting a creation', async () => {
  const { wrapper } = await render()
  await wrapper.get('#clip-idea').setValue('Keep this draft')
  const previousRequests = vi.mocked(clipApi.quote).mock.calls.length
  beginLocaleChange('en')
  await settleQuote()
  expect(clipApi.quote).toHaveBeenCalledTimes(previousRequests)
  expect(wrapper.get('.generate-action-btn').attributes('disabled')).toBeDefined()
  expect((wrapper.get('textarea').element as HTMLTextAreaElement).value).toBe('Keep this draft')
  applySavedLocale('en')
  await settleQuote()
  expect(clipApi.quote).toHaveBeenCalledTimes(previousRequests + 1)
  expect(wrapper.get('.generate-action-btn').attributes('disabled')).toBeUndefined()
})
it('switches model capabilities and sends selected settings to the real clip API', async () => {
  vi.spyOn(clipApi, 'create').mockResolvedValue(ok({project_id: 90} as ClipSession))
  const {wrapper, router} = await render()
  await wrapper.get('#clip-idea').setValue('我的完整提示词')
  await wrapper.get('select[aria-label="画面比例"]').setValue('9:16')
  await wrapper.get('select[aria-label="清晰度"]').setValue('1080p')
  await wrapper.get('select[aria-label="片段时长"]').setValue('8')
  await settleQuote()
  await wrapper.get('[aria-label="立即生成"]').trigger('click')
  await flushPromises()
  expect(clipApi.create).toHaveBeenCalledWith(expect.objectContaining({prompt:'我的完整提示词', mode:'direct', model_config_id:22, aspect_ratio:'9:16', resolution:'1080p', duration:8}))
  expect(router.currentRoute.value.fullPath).toBe('/create/clip/90?start=1')
  expect(wrapper.find('.showcase-section').exists()).toBe(false)
  expect(wrapper.find('.home-shortcuts').exists()).toBe(false)
})
it('retains input and reuses the request ID after an uncertain creation failure', async () => {
  const create = vi.spyOn(clipApi, 'create').mockRejectedValue(new Error('连接中断'))
  const {wrapper} = await render()
  await wrapper.get('#clip-idea').setValue('保留这个想法')
  await wrapper.get('[aria-label="立即生成"]').trigger('click'); await flushPromises()
  expect(wrapper.get('[role="alert"]').text()).toContain('连接中断')
  expect((wrapper.get('textarea').element as HTMLTextAreaElement).value).toBe('保留这个想法')
  await wrapper.get('[aria-label="立即生成"]').trigger('click'); await flushPromises()
  expect(create.mock.calls[0]?.[0].request_id).toBe(create.mock.calls[1]?.[0].request_id)
})
it('supports real image capabilities and reference image upload', async () => {
  const {wrapper} = await render()
  await wrapper.get('select[aria-label="画面比例"]').setValue('9:16')
  await wrapper.findAll('.composer-tabs button')[1]!.trigger('click'); await flushPromises()
  expect(wrapper.text()).toContain('团队图片模型')
  expect(wrapper.find('[aria-label="片段时长"]').exists()).toBe(false)
  expect(wrapper.find('[aria-label="上传参考素材"]').exists()).toBe(true)
  expect(wrapper.find('input[type="file"]').attributes('accept')).toBe('image/*')
  expect(wrapper.text()).not.toContain('先做参考图')
  expect((wrapper.get('select[aria-label="画面比例"]').element as HTMLSelectElement).value).toBe('1:1')
})

it.each(['light', 'dark'])('offers GIF only from backend capabilities and passes GIF frame parameters to quote and generation (%s)', async theme => {
  document.documentElement.dataset.appTheme = theme
  const gifModel: ImageGenerationModel = { ...image, config_id:32, name:'GPT Image 2.6', model:'supplier-alias', model_type:'gpt_image_2_6',
    capabilities:{...image.capabilities,clarities:['1K','2K','4K'],output_formats:['png','gif'],frame_counts:[2,4,9,16],default_frame_count:9,default_frame_duration_ms:200,frame_duration_ms_min:20,frame_duration_ms_max:655350,clarities_by_format:{gif:['1K']}} }
  vi.mocked(api.imageGenerationModels).mockResolvedValue(ok([gifModel,{...gifModel,config_id:33,name:'GPT Image 2.5',model_type:'gpt_image_2_5',capabilities:{...gifModel.capabilities,output_formats:['png']}}]))
  const create = vi.spyOn(clipApi,'create').mockRejectedValue(new Error('test-stop-before-navigation'))
  const { wrapper } = await render()
  await wrapper.findAll('.composer-tabs button')[1]!.trigger('click')
  await flushPromises()
  expect(wrapper.get('select[aria-label="图片格式"]').text()).toContain('PNG 静态图')
  expect(wrapper.get('select[aria-label="图片格式"]').text()).toContain('GIF 动图')
  await wrapper.get('select[aria-label="图片格式"]').setValue('gif')
  expect(wrapper.find('select[aria-label="清晰度"]').exists()).toBe(false)
  expect(wrapper.find('.generate-btn-discount').exists()).toBe(false)
  expect(wrapper.text()).not.toContain('¥2.38')
  expect(wrapper.find('select[aria-label="动图时长"]').exists()).toBe(false)
  expect(wrapper.text()).not.toContain('目标时长')
  expect(wrapper.get<HTMLSelectElement>('select[aria-label="动图帧数"]').element.value).toBe('9')
  const interval=wrapper.get<HTMLInputElement>('input[aria-label="每帧间隔"]')
  expect(interval.element.value).toBe('200')
  await interval.setValue(19)
  expect(interval.attributes('aria-invalid')).toBe('true')
  expect(wrapper.get('[aria-label="立即生成"]').attributes('disabled')).toBeDefined()
  await wrapper.get('select[aria-label="动图帧数"]').setValue('4')
  await interval.setValue(100)
  await wrapper.get('#clip-idea').setValue('风吹竹叶，首尾循环')
  expect(wrapper.find('.composer-gif-hint').exists()).toBe(false)
  expect(wrapper.get('#clip-idea').attributes('placeholder')).toContain('运动与循环方式')
  expect(wrapper.get('#clip-idea').attributes('placeholder')).toContain('输入 @')
  await settleQuote()
  expect(clipApi.quote).toHaveBeenLastCalledWith(expect.objectContaining({output_format:'gif',frame_count:4,frame_duration_ms:100}),expect.any(AbortSignal))
  await wrapper.get('[aria-label="立即生成"]').trigger('click')
  await flushPromises()
  expect(create).toHaveBeenLastCalledWith(expect.objectContaining({model_config_id:32,output_format:'gif',resolution:'1K',frame_count:4,frame_duration_ms:100,prompt:'风吹竹叶，首尾循环'}))
  await wrapper.get('select[aria-label="生成模型"]').setValue('33')
  expect(wrapper.find('select[aria-label="图片格式"]').exists()).toBe(false)
  expect(wrapper.find('select[aria-label="动图帧数"]').exists()).toBe(false)
  expect(wrapper.find('input[aria-label="每帧间隔"]').exists()).toBe(false)
  expect(wrapper.get('#clip-idea').attributes('placeholder')).toBeUndefined()
  await settleQuote()
  await wrapper.get('[aria-label="立即生成"]').trigger('click')
  await flushPromises()
  expect(create).toHaveBeenLastCalledWith(expect.objectContaining({model_config_id:33,output_format:'png'}))
  expect(create.mock.calls.at(-1)?.[0]).not.toHaveProperty('frame_count')
  expect(create.mock.calls.at(-1)?.[0]).not.toHaveProperty('frame_duration_ms')
  expect(wrapper.text()).not.toContain('SVG')
  wrapper.unmount()
  delete document.documentElement.dataset.appTheme
})
it('shows unavailable models and load failures instead of demo success', async () => {
  vi.mocked(api.videoGenerationModels).mockRejectedValue(new Error('unavailable'))
  const {wrapper} = await render()
  await wrapper.get('#clip-idea').setValue('一个想法')
  expect(wrapper.text()).toContain('暂未配置可用模型')
  expect(wrapper.get('[aria-label="立即生成"]').attributes('disabled')).toBeDefined()
  expect(wrapper.get('[role="alert"]').text()).toContain('未能加载')
})


it('uses inspiration only as editable input without submitting a generation', async () => {
  const create = vi.spyOn(clipApi, 'create')
  const {wrapper} = await render()
  await wrapper.findAll('.inspiration-list button')[0]!.trigger('click')
  expect((wrapper.get('textarea').element as HTMLTextAreaElement).value).toContain('雨夜街头')
  expect(create).not.toHaveBeenCalled()
  expect(wrapper.get('[aria-label="立即生成"]').attributes('disabled')).toBeUndefined()
})

it.each(['light','dark'])('switches to looping GIF inspirations, preserves drafts and restores ordinary inspirations (%s)',async theme=>{
  document.documentElement.dataset.appTheme=theme
  vi.mocked(api.imageGenerationModels).mockResolvedValue(ok([{...image,model_type:'gpt_image_2_6',capabilities:{
    ...image.capabilities,clarities:['1K'],output_formats:['png','gif'],frame_counts:[2,9,16],clarities_by_format:{gif:['1K']},
  }}]))
  const create=vi.spyOn(clipApi,'create')
  const {wrapper}=await render()
  await wrapper.get('#clip-idea').setValue('保留我的草稿')
  await wrapper.findAll('.composer-tabs button')[1]!.trigger('click')
  await wrapper.get('select[aria-label="图片格式"]').setValue('gif')
  expect(wrapper.get('.inspiration-list').text()).toContain('试试这些动效')
  expect(wrapper.findAll('.inspiration-list button').map(button=>button.text())).toEqual(['弹跳小球','挥爪小猫','蒸汽咖啡','流动云海'])
  expect((wrapper.get('textarea').element as HTMLTextAreaElement).value).toBe('保留我的草稿')
  for(const button of wrapper.findAll('.inspiration-list button')) {
    await button.trigger('click')
    const prompt=(wrapper.get('textarea').element as HTMLTextAreaElement).value
    expect(prompt).toContain('GIF')
    expect(prompt).toContain('首尾无缝循环')
    expect(prompt).toContain('所选帧数和帧间隔')
  }
  const chineseDraft=(wrapper.get('textarea').element as HTMLTextAreaElement).value
  setLocale('en');await flushPromises()
  expect(wrapper.get('.inspiration-list').text()).toContain('Try these animations')
  expect((wrapper.get('textarea').element as HTMLTextAreaElement).value).toBe(chineseDraft)
  for(const button of wrapper.findAll('.inspiration-list button')) {
    await button.trigger('click')
    const prompt=(wrapper.get('textarea').element as HTMLTextAreaElement).value
    expect(prompt).toContain('animated GIF')
    expect(prompt).toContain('seamless loop')
    expect(prompt).toContain('selected frame count and frame interval')
    expect(prompt).not.toMatch(/[\u4e00-\u9fff]/)
  }
  const gifDraft=(wrapper.get('textarea').element as HTMLTextAreaElement).value
  await wrapper.get(`select[aria-label="${tr('图片格式')}"]`).setValue('png')
  expect(wrapper.findAll('.inspiration-list button')[0]!.text()).toBe('Rainy pursuit')
  expect((wrapper.get('textarea').element as HTMLTextAreaElement).value).toBe(gifDraft)
  expect(create).not.toHaveBeenCalled()
  setLocale('zh');wrapper.unmount()
  delete document.documentElement.dataset.appTheme
})

it('shows real work details, filters real categories and preserves native cover proportions', async () => {
  const work = {id:'work-1',title:'真实作品',cover:'/media/cover.jpg',video_url:'',episodes_count:1,duration:'01:12',category:'悬疑',tags:['悬疑'],heat:'',description:'雨夜发生的一次重逢。',author:'创作者',novel_id:13}
  vi.mocked(api.experienceShowcase).mockResolvedValue(ok([work,{...work,id:'work-2',title:'另一部作品',category:'古风',novel_id:14}]))
  const {wrapper} = await render()
  expect(wrapper.findAll('.showcase-card')).toHaveLength(2)
  await wrapper.findAll('.showcase-filters button').find(button=>button.text()==='悬疑')!.trigger('click')
  expect(wrapper.findAll('.showcase-card')).toHaveLength(1)
  expect(wrapper.find('.showcase-masonry').exists()).toBe(true)
  expect(wrapper.find('.is-single').exists()).toBe(false)
  expect(wrapper.get('.work-description').text()).toBe(work.description)
  expect(wrapper.get('.work-duration').text()).toBe('01:12')
  const image = wrapper.get('.work-visual img')
  Object.defineProperties(image.element,{naturalWidth:{value:1920},naturalHeight:{value:1080}})
  await image.trigger('load')
  expect(wrapper.get('.work-visual').attributes('style')).toContain('1920')
  expect(wrapper.get('.showcase-card').attributes('aria-haspopup')).toBe('dialog')
  expect(wrapper.text()).not.toContain('热度')
})

it('keeps decorative GIFs looping without a pause control', async () => {
  const {wrapper} = await render()
  const pictures = wrapper.findAll('.shortcut-art')
  expect(pictures).toHaveLength(2)
  expect(pictures.map(picture => picture.get('img').attributes('src'))).toEqual([
    '/home-art/cloud-palace-v1.gif', '/home-art/rain-street-v1.gif',
  ])
  expect(wrapper.find('.shortcut-heading button').exists()).toBe(false)
  expect(wrapper.text()).not.toContain('暂停动效')
  expect(wrapper.text()).not.toContain('播放动效')
})

it('names uploads sequentially, silently drops unmentioned uploads, and binds both clicked @{...} and hand-typed @图片/@视频 mentions', async () => {
  vi.spyOn(api,'uploadVideoReference').mockResolvedValueOnce({type:'image',url:'/media/one.png',name:'微信图片_20261211220024_78_11.jpg'})
    .mockResolvedValueOnce({type:'image',url:'/media/two.png',name:'女主参考图.png'})
    .mockResolvedValueOnce({type:'video',url:'/media/motion.mp4',name:'打斗动作片段.mp4',duration:4})
  vi.spyOn(clipApi,'create').mockResolvedValue(ok({project_id:90} as ClipSession))
  const {wrapper}=await render()
  const picker=wrapper.get('input[type="file"]')
  Object.defineProperty(picker.element,'files',{configurable:true,value:[
    new File(['one'],'微信图片_20261211220024_78_11.jpg',{type:'image/jpeg'}),
    new File(['two'],'女主参考图.png',{type:'image/png'}),
    new File(['vid'],'打斗动作片段.mp4',{type:'video/mp4'}),
  ]})
  await picker.trigger('change');await flushPromises()
  await wrapper.get('#clip-idea').setValue('让画面里的人物慢慢转身微笑。')
  await settleQuote()
  expect(clipApi.quote).toHaveBeenLastCalledWith(expect.objectContaining({
    prompt:'',
    reference_binding:'mentions',
    reference_media:[
      expect.objectContaining({name:'图片1',mention_name:'图片1'}),
      expect.objectContaining({name:'图片2',mention_name:'图片2'}),
      expect.objectContaining({name:'视频1',mention_name:'视频1'}),
    ],
  }),expect.anything())

  await wrapper.get('#clip-idea').setValue('让@图片2中的人物按照@{视频1}的动作转身微笑。')
  await settleQuote()
  expect(clipApi.quote).toHaveBeenLastCalledWith(expect.objectContaining({
    prompt:'@{图片2} @{视频1}',
    reference_binding:'mentions',
    reference_media:[
      expect.objectContaining({name:'图片1',mention_name:'图片1'}),
      expect.objectContaining({name:'图片2',mention_name:'图片2'}),
      expect.objectContaining({name:'视频1',mention_name:'视频1'}),
    ],
  }),expect.anything())
  await wrapper.get('[aria-label="立即生成"]').trigger('click');await flushPromises()
  expect(clipApi.create).toHaveBeenCalledWith(expect.objectContaining({
    prompt:'让@图片2中的人物按照@{视频1}的动作转身微笑。',
    reference_binding:'mentions',
    reference_media:[
      expect.objectContaining({name:'图片1',mention_name:'图片1'}),
      expect.objectContaining({name:'图片2',mention_name:'图片2'}),
      expect.objectContaining({name:'视频1',mention_name:'视频1'}),
    ],
  }))
})

it('rejects reference videos or audios clearly when the selected video model does not support them', async () => {
  vi.mocked(api.videoGenerationModels).mockResolvedValueOnce(ok([{
    ...video,
    capabilities:{ ...video.capabilities, max_reference_images:9, max_reference_videos:0, max_reference_audios:0 },
  }]))
  const {wrapper}=await render()
  const picker=wrapper.get('input[type="file"]')
  expect(picker.attributes('accept')).toBe('image/*')
  Object.defineProperty(picker.element,'files',{configurable:true,value:[new File(['vid'],'clip.mp4',{type:'video/mp4'})]})
  await picker.trigger('change');await flushPromises()
  expect(wrapper.get('[role="alert"]').text()).toContain('当前模型不支持参考视频')
  Object.defineProperty(picker.element,'files',{configurable:true,value:[new File(['aud'],'bgm.mp3',{type:'audio/mpeg'})]})
  await picker.trigger('change');await flushPromises()
  expect(wrapper.get('[role="alert"]').text()).toContain('当前模型不支持参考音频')
})


it('shows the estimate and blocks a positive balance below the estimated cost', async () => {
  vi.mocked(clipApi.quote).mockResolvedValue(ok({estimated_cost:'0.5',available_balance:'0.49',shortfall:'0.01',currency:'CNY',allowed:false,reason:'团队余额不足，请先充值',note:''}))
  const create=vi.spyOn(clipApi,'create')
  const {wrapper}=await render()
  await wrapper.get('#clip-idea').setValue('雨夜街头')
  expect(wrapper.get('.generate-btn-discount').text()).toBe('¥0.50')
  expect(wrapper.get('.composer-quote').text()).toContain('还差 ¥0.01')
  expect(wrapper.get('[aria-label="立即生成"]').attributes('disabled')).toBeDefined()
  expect(create).not.toHaveBeenCalled()
})

it('invalidates the old estimate immediately when parameters change',async()=>{
  const {wrapper}=await render()
  await wrapper.get('#clip-idea').setValue('雨夜街头')
  expect(wrapper.get('[aria-label="立即生成"]').attributes('disabled')).toBeUndefined()
  vi.mocked(clipApi.quote).mockResolvedValue(ok({estimated_cost:'1',available_balance:'0.5',shortfall:'0.5',currency:'CNY',allowed:false,reason:'团队余额不足，请先充值',note:''}))
  await wrapper.get('select[aria-label="片段时长"]').setValue('10')
  expect(wrapper.get('[aria-label="立即生成"]').attributes('disabled')).toBeDefined()
  await settleQuote()
  expect(wrapper.get('.generate-btn-discount').text()).toBe('¥1.00')
})

it('rechecks funds before navigation and never proceeds with an unavailable quote',async()=>{
  const {wrapper,router}=await render()
  const create=vi.spyOn(clipApi,'create')
  await wrapper.get('#clip-idea').setValue('雨夜街头')
  vi.mocked(clipApi.quote).mockResolvedValue(ok({estimated_cost:'0.5',available_balance:'0',shortfall:'0.5',currency:'CNY',allowed:false,reason:'团队余额不足，请先充值',note:''}))
  await wrapper.get('[aria-label="立即生成"]').trigger('click');await flushPromises()
  expect(create).not.toHaveBeenCalled()
  expect(router.currentRoute.value.path).toBe('/')
  expect(wrapper.find('.entry-state').exists()).toBe(false)
})

it('ignores an older response after a newer quote has blocked generation',async()=>{
  let resolveFirst!: (value: Awaited<ReturnType<typeof clipApi.quote>>) => void
  vi.mocked(clipApi.quote).mockImplementationOnce(() => new Promise(resolve => {resolveFirst=resolve}))
  const {wrapper}=await render()
  await wrapper.get('#clip-idea').setValue('雨夜街头')
  vi.mocked(clipApi.quote).mockResolvedValue(ok({estimated_cost:'1',available_balance:'0.5',shortfall:'0.5',currency:'CNY',allowed:false,reason:'余额不足',note:''}))
  await wrapper.get('select[aria-label="片段时长"]').setValue('10')
  await settleQuote()
  resolveFirst(ok({estimated_cost:'0.1',available_balance:'10',shortfall:'0',currency:'CNY',allowed:true,reason:'',note:''}))
  await flushPromises()
  expect(wrapper.get('[aria-label="立即生成"]').attributes('disabled')).toBeDefined()
  expect(wrapper.get('.generate-btn-discount').text()).toBe('¥1.00')
  expect(wrapper.get('.generate-btn-discount').text()).not.toBe('¥0.10')
})

it('displays the action button with estimated prices, strikethrough original price and discount badge', async () => {
  vi.mocked(clipApi.quote).mockResolvedValue(ok({
    estimated_cost: '2.38',
    original_cost: '5.96',
    discount: '0.4',
    discount_description: '限时4折',
    available_balance: '989.087584',
    shortfall: '0',
    currency: 'CNY',
    allowed: true,
    reason: '',
    note: '图片/视频按当前参数估算，助手费用按实际用量另计。',
  }))
  const {wrapper} = await render()
  const btn = wrapper.get('.generate-action-btn')
  expect(btn.text()).toContain('生成')
  expect(btn.text()).toContain('约')
  expect(btn.get('.generate-btn-original').text()).toBe('¥5.96')
  expect(btn.get('.generate-btn-discount').text()).toBe('¥2.38')
  expect(btn.find('.discount-badge-svg').exists()).toBe(true)
  expect(wrapper.find('.composer-estimation').exists()).toBe(false)
  expect(wrapper.text()).not.toContain('预计生成费用')
  expect(wrapper.text()).not.toContain('可用余额')
})

it('keeps model controls usable while recent clips and the gallery wait, and retries only the failed section', async () => {
  let rejectRecent!: (reason: Error) => void
  let rejectGallery!: (reason: Error) => void
  vi.mocked(clipApi.recent).mockReturnValueOnce(new Promise((_resolve, reject) => { rejectRecent = reject }))
  vi.mocked(api.experienceShowcase).mockReturnValueOnce(new Promise((_resolve, reject) => { rejectGallery = reject }))
  const { wrapper } = await render()
  expect(wrapper.get('.upload-reference').attributes('disabled')).toBeUndefined()
  expect(wrapper.find('.gallery-loading').exists()).toBe(true)
  expect(wrapper.find('.recent-section [role="status"]').exists()).toBe(true)
  rejectRecent(new Error('offline'))
  rejectGallery(new Error('offline'))
  await flushPromises()
  await wrapper.get('.gallery-state button').trigger('click')
  await flushPromises()
  expect(api.experienceShowcase).toHaveBeenCalledTimes(2)
  expect(clipApi.recent).toHaveBeenCalledTimes(1)
  await wrapper.get('.recent-section button').trigger('click')
  await flushPromises()
  expect(clipApi.recent).toHaveBeenCalledTimes(2)
  expect(api.videoGenerationModels).toHaveBeenCalledTimes(1)
  expect(wrapper.find('.recent-section').exists()).toBe(false)
  wrapper.unmount()
})

it('opens the linked model as a draft and never submits it on load', async () => {
  const create = vi.spyOn(clipApi, 'create')
  vi.mocked(api.videoGenerationModels).mockResolvedValue(ok([video, {
    ...video, config_id: 52, name: '光影', capabilities: {
      ...video.capabilities, default_aspect_ratio: '9:16', resolutions: ['720p'], duration_max: 30,
    },
  }]))
  const {wrapper} = await render('/?videoConfig=52&prompt=橘猫走过窗台')
  expect(wrapper.get('textarea').element.value).toBe('橘猫走过窗台')
  expect(clipApi.quote).toHaveBeenLastCalledWith(expect.objectContaining({
    model_config_id: 52, mode: 'direct', resolution: '720p', duration: 5, aspect_ratio: '9:16',
  }), expect.any(AbortSignal))
  expect(create).not.toHaveBeenCalled()
  wrapper.unmount()
})

it('requires the linked model to be enabled before generating', async () => {
  const {wrapper} = await render('/?videoConfig=52&prompt=测试')
  expect(wrapper.text()).toContain('请先在模型设置中填写 API Key')
  expect(wrapper.get('[aria-label="立即生成"]').attributes('disabled')).toBeDefined()
  expect(clipApi.quote).not.toHaveBeenCalled()
  wrapper.unmount()
})


it.each(['video', 'image'])('only shows the linked model setup hint after a successful video catalog response (%s failure)', async failed => {
  vi.mocked(failed === 'video' ? api.videoGenerationModels : api.imageGenerationModels).mockRejectedValue(new Error('offline'))
  const {wrapper} = await render('/?videoConfig=52&prompt=测试')
  expect(wrapper.get('[role="alert"]').text()).toContain('未能加载')
  expect(wrapper.text().includes('请先在模型设置中填写 API Key')).toBe(failed === 'image')
  expect(wrapper.get('[aria-label="立即生成"]').attributes('disabled')).toBeDefined()
  expect(clipApi.quote).not.toHaveBeenCalled()
  wrapper.unmount()
})

it('counts reference images, videos, and audios separately using the selected model limits and inserts @音频1 on click', async () => {
  vi.mocked(api.videoGenerationModels).mockResolvedValueOnce(ok([{
    ...video, capabilities: { ...video.capabilities, max_reference_images: 50, max_reference_videos: 10, max_reference_audios: 2 },
  }]))
  const upload = vi.spyOn(api, 'uploadVideoReference').mockImplementation(async file => ({
    type: file.type === 'video/mp4' ? 'video' : file.type.startsWith('audio/') ? 'audio' : 'image',
    url: '/media/' + file.name,
    ...(file.type.startsWith('audio/') ? { duration: 5 } : {}),
  }))
  const { wrapper } = await render()
  const picker = wrapper.get('input[type=file]')
  expect(picker.attributes('accept')).toContain('.mp3')
  expect(picker.attributes('accept')).toContain('.wav')
  async function add(files: File[]) {
    Object.defineProperty(picker.element, 'files', { configurable: true, value: files })
    await picker.trigger('change')
    await flushPromises()
  }
  const images = Array.from({ length: 51 }, (_, i) => new File(['img'], i + '.png', { type: 'image/png' }))
  const videos = Array.from({ length: 11 }, (_, i) => new File(['vid'], i + '.mp4', { type: 'video/mp4' }))
  const audios = Array.from({ length: 3 }, (_, i) => new File(['aud'], i + '.mp3', { type: 'audio/mpeg' }))
  await add(images.slice(0, 50))
  expect(upload).toHaveBeenCalledTimes(50)
  await add(images.slice(50))
  expect(wrapper.get('[role=alert]').text()).toContain('50')
  await add(videos.slice(0, 10))
  expect(upload).toHaveBeenCalledTimes(60)
  expect(wrapper.find('[role=alert]').exists()).toBe(false)
  await add(videos.slice(10))
  expect(wrapper.get('[role=alert]').text()).toContain('10')
  expect(upload).toHaveBeenCalledTimes(60)
  await add(audios.slice(0, 2))
  expect(upload).toHaveBeenCalledTimes(62)
  await wrapper.get('#clip-idea').setValue('人物随着 @音频1 与 @{音频2} 的鼓点前进')
  await settleQuote()
  expect(clipApi.quote).toHaveBeenLastCalledWith(
    expect.objectContaining({
      prompt: '@{音频1} @{音频2}',
      reference_media: expect.arrayContaining([
        expect.objectContaining({ type: 'audio', name: '音频1', mention_name: '音频1' }),
        expect.objectContaining({ type: 'audio', name: '音频2', mention_name: '音频2' }),
      ]),
    }),
    expect.any(AbortSignal),
  )
  await add(audios.slice(2))
  expect(wrapper.get('[role=alert]').text()).toContain('2')
  expect(upload).toHaveBeenCalledTimes(62)
  wrapper.unmount()
})

it('limits video durations by selected resolution on HomePage and clamps when switching to 1080p', async () => {
  vi.mocked(api.videoGenerationModels).mockResolvedValueOnce(ok([{
    ...video,
    config_id: 311,
    name: 'MiniMax H3 标准视频',
    capabilities: {
      ...video.capabilities,
      resolutions: ['768p', '1080p'],
      default_resolution: '768p',
      duration_min: 4,
      duration_max: 30,
      duration_max_by_resolution: { '768p': 30, '1080p': 15 },
    },
  }]))
  const { wrapper } = await render()
  const resolutionSelect = wrapper.get<HTMLSelectElement>('select[aria-label="清晰度"]')
  const durationSelect = wrapper.get<HTMLSelectElement>('select[aria-label="片段时长"]')

  expect(resolutionSelect.element.value).toBe('768p')
  expect(durationSelect.findAll('option').map(o => o.element.value)).toHaveLength(27) // 4..30

  await durationSelect.setValue('20')
  await flushPromises()
  expect(durationSelect.element.value).toBe('20')

  await resolutionSelect.setValue('1080p')
  await settleQuote()
  expect(resolutionSelect.element.value).toBe('1080p')
  expect(durationSelect.findAll('option').map(o => o.element.value)).toHaveLength(12) // 4..15
  expect(durationSelect.element.value).toBe('15')
  expect(clipApi.quote).toHaveBeenLastCalledWith(
    expect.objectContaining({ model_config_id: 311, resolution: '1080p', duration: 15 }),
    expect.any(AbortSignal),
  )
  wrapper.unmount()
})

it('shows a gentle inline preview bar for unbound/unused uploads without trapping or forcing binding', async () => {
  vi.spyOn(api, 'uploadVideoReference')
    .mockResolvedValueOnce({ type: 'image', url: '/media/poster.jpg', name: 'poster.jpg' })
  const createSpy = vi.spyOn(clipApi, 'create').mockResolvedValue(ok({ project_id: 95 } as ClipSession))

  const { wrapper } = await render()
  const picker = wrapper.get('input[type="file"]')
  Object.defineProperty(picker.element, 'files', {
    configurable: true,
    value: [new File(['a'], 'poster.jpg', { type: 'image/jpeg' })],
  })
  await picker.trigger('change')
  await flushPromises()

  await wrapper.get('#clip-idea').setValue('参考图1，生成一个和这个类似的推广兴趣班的海报')
  await settleQuote()

  // 1) First click on Generate shows gentle inline bar (no modal), does not submit yet
  await wrapper.get('[aria-label="立即生成"]').trigger('click')
  await flushPromises()
  expect(createSpy).not.toHaveBeenCalled()
  expect(wrapper.get('[data-test="composer-gentle-hint"]').text()).toContain('图1')

  // 2) User clicks "帮我替换看看" -> previews replacement right in input box without auto-submitting!
  await wrapper.get('[data-test="gentle-hint-apply"]').trigger('click')
  await settleQuote()
  expect(createSpy).not.toHaveBeenCalled()
  expect((wrapper.get('#clip-idea').element as HTMLTextAreaElement).value).toBe(
    '参考@{图片1}，生成一个和这个类似的推广兴趣班的海报',
  )

  // 3) User decides it's NOT what they wanted -> clicks "恢复原文", then clicks Generate -> passes straight through!
  await wrapper.get('[data-test="gentle-hint-revert"]').trigger('click')
  await settleQuote()
  expect((wrapper.get('#clip-idea').element as HTMLTextAreaElement).value).toBe(
    '参考图1，生成一个和这个类似的推广兴趣班的海报',
  )
  await wrapper.get('[aria-label="立即生成"]').trigger('click')
  await flushPromises()
  expect(createSpy).toHaveBeenCalledTimes(1)
  expect(createSpy).toHaveBeenLastCalledWith(
    expect.objectContaining({ prompt: '参考图1，生成一个和这个类似的推广兴趣班的海报' }),
  )
  wrapper.unmount()
})

it('submits previewed @ replacement when satisfied, or passes straight through on second Generate click without nagging', async () => {
  vi.spyOn(api, 'uploadVideoReference')
    .mockResolvedValueOnce({ type: 'image', url: '/media/p1.jpg', name: 'p1.jpg' })
  const createSpy = vi.spyOn(clipApi, 'create').mockResolvedValue(ok({ project_id: 96 } as ClipSession))

  const { wrapper } = await render()
  const picker = wrapper.get('input[type="file"]')
  Object.defineProperty(picker.element, 'files', {
    configurable: true,
    value: [new File(['a'], 'p1.jpg', { type: 'image/jpeg' })],
  })
  await picker.trigger('change')
  await flushPromises()

  // Uploaded an image without writing @ or 图1 at all: first click gently reminds, second click on Generate passes straight through!
  await wrapper.get('#clip-idea').setValue('生成一个推广兴趣班的海报')
  await settleQuote()
  await wrapper.get('[aria-label="立即生成"]').trigger('click')
  await flushPromises()
  expect(createSpy).not.toHaveBeenCalled()
  expect(wrapper.get('[data-test="composer-gentle-hint"]').text()).toContain('图片1')

  // Clicking Generate a second time respects user choice and submits immediately without forcing!
  await wrapper.get('[aria-label="立即生成"]').trigger('click')
  await flushPromises()
  expect(createSpy).toHaveBeenCalledWith(
    expect.objectContaining({ prompt: '生成一个推广兴趣班的海报' }),
  )
  wrapper.unmount()
})

it('preserves uploaded reference media when switching models or switching between video and image tabs', async () => {
  const secondImageModel = {
    ...image,
    config_id: 92,
    name: 'gpt-image-2.6-sunburst',
    capabilities: { ...image.capabilities, max_reference_images: 5 },
  }
  const noRefImageModel = {
    ...image,
    config_id: 93,
    name: 'text-only-image',
    capabilities: { ...image.capabilities, max_reference_images: 0 },
  }
  vi.mocked(api.imageGenerationModels).mockResolvedValueOnce(ok([image, secondImageModel, noRefImageModel]))
  vi.spyOn(api, 'uploadVideoReference')
    .mockResolvedValueOnce({ type: 'image', url: '/media/keep1.png', name: 'keep1.png' })
    .mockResolvedValueOnce({ type: 'video', url: '/media/keepv.mp4', name: 'keepv.mp4', duration: 4 })

  const { wrapper } = await render()
  const picker = wrapper.get('input[type="file"]')
  Object.defineProperty(picker.element, 'files', {
    configurable: true,
    value: [
      new File(['i'], 'keep1.png', { type: 'image/png' }),
      new File(['v'], 'keepv.mp4', { type: 'video/mp4' }),
    ],
  })
  await picker.trigger('change')
  await flushPromises()

  // Switch from video tab to image tab -> image reference is preserved!
  const imageTabBtn = wrapper.findAll('.composer-tabs button')[1]!
  await imageTabBtn.trigger('click')
  await flushPromises()
  await wrapper.get('#clip-idea').setValue('保持@{图片1}的人物服装与神态')
  await settleQuote()
  expect(clipApi.quote).toHaveBeenLastCalledWith(
    expect.objectContaining({
      task_type: 'image',
      prompt: '@{图片1}',
      reference_media: [expect.objectContaining({ url: '/media/keep1.png', mention_name: '图片1' })],
    }),
    expect.anything(),
  )

  // Switch to another image model (gpt-image-2.6-sunburst) -> reference is STILL preserved!
  const modelSelect = wrapper.get<HTMLSelectElement>('select[aria-label="生成模型"]')
  await modelSelect.setValue('92')
  await settleQuote()
  expect(clipApi.quote).toHaveBeenLastCalledWith(
    expect.objectContaining({
      model_config_id: 92,
      prompt: '@{图片1}',
      reference_media: [expect.objectContaining({ url: '/media/keep1.png', mention_name: '图片1' })],
    }),
    expect.anything(),
  )

  // Switch to a text-only image model -> reference chip is NOT wiped, warning shown, button disabled
  await modelSelect.setValue('93')
  await flushPromises()
  expect(wrapper.get('.composer-quote').text()).toContain('当前模型不支持参考图片')
  expect(wrapper.get('[aria-label="立即生成"]').attributes('disabled')).toBeDefined()

  // Switch back to video tab -> BOTH image AND video references are still intact!
  const videoTabBtn = wrapper.findAll('.composer-tabs button')[0]!
  await videoTabBtn.trigger('click')
  await wrapper.get('#clip-idea').setValue('@{图片1} 按 @{视频1} 动作转身')
  await settleQuote()
  expect(clipApi.quote).toHaveBeenLastCalledWith(
    expect.objectContaining({
      task_type: 'video',
      prompt: '@{图片1} @{视频1}',
      reference_media: [
        expect.objectContaining({ url: '/media/keep1.png', mention_name: '图片1' }),
        expect.objectContaining({ url: '/media/keepv.mp4', mention_name: '视频1' }),
      ],
    }),
    expect.anything(),
  )
  wrapper.unmount()
})
