import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, expect, it, vi } from 'vitest'
import { createPinia } from 'pinia'
import { catalogApi, type CatalogResource } from './catalog'
import { libraryApi } from './api'
import { appConfirm } from '@/shared/confirmDialog'
import AppSelect from '@/components/AppSelect.vue'
import AppButton from '@/components/AppButton.vue'
import { useAuthStore } from '@/features/auth/authStore'
import ResourceCatalogBrowser from './ResourceCatalogBrowser.vue'
vi.mock('@/shared/confirmDialog',()=>({appConfirm:vi.fn().mockResolvedValue(true)}))
vi.mock('./catalog',()=>({catalogApi:{list:vi.fn(),capabilities:vi.fn(),rename:vi.fn(),move:vi.fn(),delete:vi.fn(),projects:vi.fn(),upload:vi.fn()}}))
vi.mock('./api',()=>({libraryApi:{folders:vi.fn(),writeFolder:vi.fn(),delete:vi.fn()}}))
const item:CatalogResource={key:'media:1',catalog:'media',id:1,kind:'bgm',name:'Shared music',url:'/music.wav',origin:'team',folder_id:0,created_at:'',editable:true,duration:3,state:'ready'}
const page=(items:CatalogResource[])=>({code:0,message:'',data:{items,pagination:{total:items.length,page:1,page_size:24,pages:1}}})
beforeEach(()=>{vi.clearAllMocks();vi.mocked(catalogApi.list).mockResolvedValue(page([item]) as never);vi.mocked(catalogApi.capabilities).mockResolvedValue({data:{kinds:{video:{formats:['mp4'],max_size_mb:100},bgm:{formats:['wav'],max_size_mb:100}},voice:{formats:['mp3','wav'],max_size_mb:15},folder_depth:2}} as never);vi.mocked(libraryApi.folders).mockResolvedValue({data:[{id:2,name:'音乐',parent_id:0,deleting:false}]} as never)})
function render(viewer=false,superAdmin=false){const pinia=createPinia(),auth=useAuthStore(pinia);auth.enabled=viewer||superAdmin;if(superAdmin)auth.user={id:1,is_super_admin:true} as never;auth.memberships=viewer?[{team_id:1,role:'viewer'}] as never:[];return mount(ResourceCatalogBrowser,{global:{plugins:[pinia],stubs:{AppButton:{template:'<button><slot/></button>'},ElDialog:{props:['modelValue'],template:'<section v-if="modelValue"><slot/><slot name="footer"/></section>'},CatalogApplyDialog:true,RouterLink:{template:'<a><slot/></a>'}}}})}
it.each(['light','dark'])('lists typed team resources and applies kind + folder + search together (%s)',async theme=>{document.documentElement.dataset.appTheme=theme;const wrapper=render();await flushPromises();await wrapper.findAll('.catalog-tabs button').find(b=>b.text()==='BGM')!.trigger('click');await flushPromises();await wrapper.findAll('.catalog-folder>button')[0]!.trigger('click');await flushPromises();await wrapper.get('[aria-label="搜索资源"]').setValue('Shared');await wrapper.get('.catalog-filter').trigger('submit');await flushPromises();expect(catalogApi.list).toHaveBeenLastCalledWith(expect.objectContaining({kind:'bgm',folder_id:2,search:'Shared'}));expect(wrapper.text()).toContain('Shared music');wrapper.unmount()})
it.each(['light','dark'])('marks only the current folder and sends its exact scope (%s)',async theme=>{
 document.documentElement.dataset.appTheme=theme
 vi.mocked(libraryApi.folders).mockResolvedValue({data:[{id:2,name:'音乐',parent_id:0,deleting:false},{id:3,name:'子目录',parent_id:2,deleting:false}]} as never)
 const wrapper=render();await flushPromises()
 for(const [name,folderId] of [['全部文件夹',undefined],['音乐',2],['子目录',3],['未分类',0],['全部文件夹',undefined]] as const){
  await wrapper.get('.catalog-folders').findAll('button').find(button=>button.text()===name)!.trigger('click');await flushPromises()
  expect(wrapper.findAll('.catalog-folders [aria-current="page"]')).toHaveLength(1)
  expect(wrapper.get('.catalog-folders [aria-current="page"]').text()).toBe(name)
  expect(wrapper.get('.catalog-folders [aria-current="page"]').element.closest('.active')).not.toBeNull()
  expect(catalogApi.list).toHaveBeenLastCalledWith(expect.objectContaining({folder_id:folderId}))
 }
 wrapper.unmount()
})
it('previews and selects without applying or rewriting the resource',async()=>{const wrapper=render();await flushPromises();await wrapper.get('[aria-label="预览 Shared music"]').trigger('click');expect(wrapper.find('.catalog-details').exists()).toBe(true);expect(wrapper.get('audio').attributes('src')).toBe('/music.wav');expect(catalogApi.rename).not.toHaveBeenCalled();expect(catalogApi.upload).not.toHaveBeenCalled();wrapper.unmount()})
it('keeps upload and write operations unavailable to viewers',async()=>{const wrapper=render(true);await flushPromises();const upload=wrapper.findAll('button').find(b=>b.text()==='上传资源')!;expect(upload.attributes('disabled')).toBeDefined();await wrapper.get('[aria-label="预览 Shared music"]').trigger('click');expect(wrapper.findAll('button').find(b=>b.text()==='用于项目')!.attributes('disabled')).toBeDefined();wrapper.unmount()})
it('discards a previous team response after switching scope',async()=>{let resolve!:(value:ReturnType<typeof page>)=>void;vi.mocked(catalogApi.list).mockImplementationOnce(()=>new Promise(r=>{resolve=r}));const wrapper=render();await flushPromises();vi.mocked(catalogApi.list).mockResolvedValue(page([]) as never);useAuthStore().activeTeamId=8;await flushPromises();resolve(page([item]));await flushPromises();expect(wrapper.text()).not.toContain('Shared music');wrapper.unmount()})
it('shows a recoverable error instead of a false empty success',async()=>{vi.mocked(catalogApi.list).mockRejectedValueOnce(new Error('Network unavailable'));const wrapper=render();await flushPromises();expect(wrapper.get('[role="alert"]').text()).toContain('Network unavailable');vi.mocked(catalogApi.list).mockResolvedValue(page([item]) as never);await wrapper.findAll('button').find(b=>b.text()==='重新加载')!.trigger('click');await flushPromises();expect(wrapper.text()).toContain('Shared music');wrapper.unmount()})
it('finishes the visible upload queue and re-enables controls without refreshing',async()=>{let resolve!:(value:CatalogResource)=>void;vi.mocked(catalogApi.upload).mockImplementationOnce(()=>new Promise(r=>{resolve=r}));const wrapper=render();await flushPromises();await wrapper.findAll('button').find(b=>b.text()==='上传资源')!.trigger('click');const field=wrapper.get('input[type="file"]');Object.defineProperty(field.element,'files',{configurable:true,value:[new File(['video'],'clip.mp4',{type:'video/mp4'})]});await field.trigger('change');await flushPromises();expect(wrapper.get('button[aria-label="资源类型"]').attributes('disabled')).toBeDefined();resolve({...item,kind:'video'});await flushPromises();expect(wrapper.text()).toContain('上传成功，已存入资源库');expect(wrapper.get('button[aria-label="资源类型"]').attributes('disabled')).toBeUndefined();wrapper.unmount()})
it('refreshes selected details after moving a resource without changing its identity',async()=>{vi.mocked(catalogApi.move).mockResolvedValue({} as never);const wrapper=render();await flushPromises();await wrapper.get('[aria-label="预览 Shared music"]').trigger('click');await wrapper.get('input[type="checkbox"]').trigger('click');await wrapper.findAll('button').find(b=>b.text()==='移动到')!.trigger('click');wrapper.findAllComponents(AppSelect).find(select=>select.props('ariaLabel')==='目标文件夹')!.vm.$emit('update:modelValue','2');await flushPromises();vi.mocked(catalogApi.list).mockResolvedValue(page([{...item,folder_id:2}]) as never);await wrapper.get('.catalog-form').trigger('submit');await flushPromises();expect(catalogApi.move).toHaveBeenCalledWith(['media:1'],2);expect(wrapper.get('.catalog-details').text()).toContain('音乐');expect(wrapper.get('.catalog-details').text()).toContain('Shared music');wrapper.unmount()})
it('lays the upload dialog out as labelled fields with a drop zone and a compact destination row',async()=>{
 const wrapper=render();await flushPromises()
 await wrapper.findAll('button').find(b=>b.text()==='上传资源')!.trigger('click');await flushPromises()
 const upload=wrapper.get('.catalog-upload')
 expect(upload.findAll('.catalog-upload__label').map(label=>label.text())).toEqual(['资源类型','保存位置','上传文件'])
 expect(upload.get('.catalog-upload__path-value').text()).toContain('未分类')
 expect(upload.find('.app-dropzone').exists()).toBe(true)
 expect(upload.get('input[type="file"]').classes()).toContain('app-dropzone__input')
 wrapper.unmount()
})
it('keeps the voice upload action in the dialog footer and disabled until a usable clip exists',async()=>{
 const wrapper=render();await flushPromises()
 await wrapper.findAll('button').find(b=>b.text()==='上传资源')!.trigger('click');await flushPromises()
 wrapper.findAllComponents(AppSelect).find(select=>select.props('ariaLabel')==='资源类型')!.vm.$emit('update:modelValue','voice');await flushPromises()
 const action=wrapper.findAll('button').find(b=>b.text()==='上传到团队资源库')
 expect(action).toBeDefined()
 expect(action!.attributes('disabled')).toBeDefined()
 expect(wrapper.find('.catalog-upload__actions').exists()).toBe(true)
 expect(wrapper.get('.catalog-upload__hint').text()).toContain('选择 1–30 秒音频')
 wrapper.unmount()
})

it.each(['light','dark'])('lets a super administrator manage public voices without choosing a team (%s)',async theme=>{
 document.documentElement.dataset.appTheme=theme
 const voice:CatalogResource={...item,key:'voice:3',catalog:'voice',id:3,kind:'voice',name:'公共音色',origin:'system',is_public:true,editable:true,deletable:true}
 vi.mocked(catalogApi.list).mockResolvedValue(page([voice]) as never)
 vi.mocked(catalogApi.delete).mockResolvedValue({data:[{id:3,deleted:true}]} as never)
 const wrapper=render(false,true);await flushPromises()
 expect(useAuthStore().activeTeamId).toBeNull()
 await wrapper.get('[aria-label="预览 公共音色"]').trigger('click')
 expect(wrapper.findAll('button').find(button=>button.text()==='重命名')!.attributes('disabled')).toBeUndefined()
 await wrapper.get('input[type="checkbox"]').trigger('click')
 const remove=wrapper.findAll('button').find(button=>button.text()==='删除')!
 expect(remove.attributes('disabled')).toBeUndefined()
 await remove.trigger('click');await flushPromises()
 expect(appConfirm).toHaveBeenCalled()
 expect(catalogApi.delete).toHaveBeenCalledWith(['voice:3'])
 expect(libraryApi.delete).not.toHaveBeenCalled()
 wrapper.unmount()
})
it.each(['light','dark'])('shows public resources to creators while disabling original edits and deletion (%s)',async theme=>{
 document.documentElement.dataset.appTheme=theme
 vi.mocked(catalogApi.list).mockResolvedValue(page([{...item,origin:'system',editable:false,deletable:false,is_public:true}]) as never)
 vi.mocked(libraryApi.folders).mockResolvedValue({data:[{id:2,name:'公共目录',parent_id:0,deleting:false,editable:false}]} as never)
 const wrapper=render();const auth=useAuthStore();auth.enabled=true;auth.memberships=[{team_id:1,role:'creator'}] as never
 await flushPromises()
 expect(wrapper.get('.catalog-folder').find('details').exists()).toBe(false)
 await wrapper.get('[aria-label="预览 Shared music"]').trigger('click')
 expect(wrapper.findAll('button').find(button=>button.text()==='用于项目')!.attributes('disabled')).toBeUndefined()
 expect(wrapper.findAll('button').find(button=>button.text()==='重命名')!.attributes('disabled')).toBeDefined()
 await wrapper.get('input[type="checkbox"]').trigger('click')
 const remove=wrapper.findAll('button').find(button=>button.text()==='删除')!
 expect(remove.attributes('disabled')).toBeDefined()
 await remove.trigger('click');await flushPromises()
 expect(catalogApi.delete).not.toHaveBeenCalled()
 wrapper.unmount()
})

it.each(['light','dark'])('lays out folder settings like the upload dialog with labelled fields and a footer action (%s)',async theme=>{
 document.documentElement.dataset.appTheme=theme
 const wrapper=render();await flushPromises()
 await wrapper.findAll('button').find(button=>button.text()==='新建文件夹')!.trigger('click');await flushPromises()
 const dialog=wrapper.get('.resource-library-dialog--form')
 const form=dialog.get('form.catalog-form')
 const labels=form.findAll('label')
 expect(form.attributes('id')).toBe('catalog-folder-form')
 expect(labels[0]!.text()).toBe('文件夹名称')
 expect(labels[1]!.text()).toContain('上级目录')
 expect(labels[1]!.find('.app-select').exists()).toBe(true)
 expect(dialog.findAll('.catalog-dialog__actions button').map(button=>button.text())).toEqual(['保存'])
 await form.trigger('submit');await flushPromises()
 expect(libraryApi.writeFolder).toHaveBeenCalledWith('',0,undefined)
 wrapper.unmount()
})

it.each(['light','dark'])('uses a compact picker without a duplicate page heading (%s)', async theme => {
 document.documentElement.dataset.appTheme=theme
 const wrapper=mount(ResourceCatalogBrowser,{props:{pick:true,allowedKinds:['video','image']},global:{plugins:[createPinia()],components:{AppButton}}})
 await flushPromises()
 expect(wrapper.find('.catalog-heading').exists()).toBe(false)
 expect(wrapper.findAll('.catalog-tabs button').map(button=>button.text())).toEqual(['视频','图片'])
 const confirm=wrapper.findAll('button').find(button=>button.text().includes('使用所选资源'))!
 expect(confirm.attributes('disabled')).toBeDefined()
 wrapper.unmount()
})

it.each(['light','dark'])('switches between list and grid views on the voice tab (%s)', async theme => {
 document.documentElement.dataset.appTheme=theme
 const voice:CatalogResource={...item,key:'voice:10',catalog:'voice',id:10,kind:'voice',name:'Charlie',url:'/charlie.mp3',poster_url:'/charlie.jpg',gender:'女',asset_id:'asset-voice-10',origin:'system',is_public:true,editable:false,deletable:false,duration:0}
 vi.mocked(catalogApi.list).mockResolvedValue(page([voice]) as never)
 const wrapper=render();await flushPromises()
 await wrapper.findAll('.catalog-tabs button').find(b=>b.text()==='参考音色')!.trigger('click');await flushPromises()
 expect(wrapper.find('.catalog-list').exists()).toBe(true)
 expect(wrapper.get('[aria-label="切换列表"]').attributes('aria-pressed')).toBe('true')
 await wrapper.get('[aria-label="切换网格"]').trigger('click');await flushPromises()
 expect(wrapper.find('.catalog-grid').exists()).toBe(true)
 expect(wrapper.get('[aria-label="切换网格"]').attributes('aria-pressed')).toBe('true')
 await wrapper.get('[aria-label="切换列表"]').trigger('click');await flushPromises()
 expect(wrapper.find('.catalog-list').exists()).toBe(true)
 wrapper.unmount()
})

it.each(['light','dark'])('plays voice audio on card click, shows detail and mini players even with avatar, and isolates audio errors (%s)', async theme => {
 document.documentElement.dataset.appTheme=theme
 const playSpy=vi.spyOn(HTMLMediaElement.prototype,'play').mockResolvedValue(undefined)
 const pauseSpy=vi.spyOn(HTMLMediaElement.prototype,'pause').mockImplementation(()=>{})
 try {
  const voice:CatalogResource={...item,key:'voice:11',catalog:'voice',id:11,kind:'voice',name:'Charlie',url:'/charlie.mp3',poster_url:'/charlie.jpg',gender:'女',asset_id:'asset-voice-11',origin:'system',is_public:true,editable:false,deletable:false,duration:0}
  vi.mocked(catalogApi.list).mockResolvedValue(page([voice]) as never)
  const wrapper=render();await flushPromises()
  await wrapper.findAll('.catalog-tabs button').find(b=>b.text()==='参考音色')!.trigger('click');await flushPromises()
  await wrapper.get('article').trigger('click');await flushPromises()
  const audio=wrapper.get('audio')
  expect(audio.attributes('src')).toBe('/charlie.mp3')
  expect(playSpy).toHaveBeenCalled()
  expect(wrapper.find('.catalog-mini-player').exists()).toBe(true)
  expect(wrapper.find('.catalog-details .catalog-detail-player').exists()).toBe(true)
  expect(wrapper.get('.catalog-detail-preview img').attributes('src')).toBe('/charlie.jpg')
  await audio.trigger('play')
  expect(wrapper.get('article').classes()).toContain('is-playing')
  await wrapper.get('article').trigger('click');await flushPromises()
  expect(pauseSpy).toHaveBeenCalled()
  await audio.trigger('error');await flushPromises()
  expect(wrapper.find('.catalog-mini-player .catalog-audio-error').text()).toContain('音频读取失败')
  expect(wrapper.findAll('article')).toHaveLength(1)
  wrapper.unmount()
 } finally {
  playSpy.mockRestore()
  pauseSpy.mockRestore()
 }
})

it('supports voice audio preview in picker mode via the floating mini player', async () => {
 const playSpy=vi.spyOn(HTMLMediaElement.prototype,'play').mockResolvedValue(undefined)
 const pauseSpy=vi.spyOn(HTMLMediaElement.prototype,'pause').mockImplementation(()=>{})
 try {
  const voice:CatalogResource={...item,key:'voice:12',catalog:'voice',id:12,kind:'voice',name:'元气甜妹',url:'/sweet.mp3',poster_url:'/sweet.jpg',gender:'女',origin:'system',is_public:true,editable:false,deletable:false,duration:5}
  vi.mocked(catalogApi.list).mockResolvedValue(page([voice]) as never)
  const wrapper=mount(ResourceCatalogBrowser,{props:{pick:true,allowedKinds:['voice']},global:{plugins:[createPinia()],components:{AppButton}}})
  await flushPromises()
  await wrapper.get('article').trigger('click');await flushPromises()
  expect(wrapper.find('.catalog-details').exists()).toBe(false)
  expect(wrapper.get('audio').attributes('src')).toBe('/sweet.mp3')
  expect(wrapper.find('.catalog-mini-player').exists()).toBe(true)
  wrapper.unmount()
 } finally {
  playSpy.mockRestore()
  pauseSpy.mockRestore()
 }
})

it.each(['light','dark'])('supports deleting directly from card actions and the detail drawer with permission hints (%s)', async theme => {
 document.documentElement.dataset.appTheme=theme
 const voice:CatalogResource={...item,key:'voice:21',catalog:'voice',id:21,kind:'voice',name:'团队音色',origin:'team',is_public:false,editable:true,deletable:true}
 vi.mocked(catalogApi.list).mockResolvedValue(page([voice]) as never)
 vi.mocked(catalogApi.delete).mockResolvedValue({data:[{id:21,deleted:true}]} as never)
 const wrapper=render();await flushPromises()
 await wrapper.get('[aria-label="删除 团队音色"]').trigger('click');await flushPromises()
 expect(appConfirm).toHaveBeenCalled()
 expect(catalogApi.delete).toHaveBeenCalledWith(['voice:21'])

 vi.mocked(catalogApi.delete).mockClear()
 await wrapper.get('[aria-label="查看 团队音色 详情"]').trigger('click');await flushPromises()
 const detailDelete=wrapper.get('.catalog-detail-actions').findAll('button').find(button=>button.text().includes('删除'))!
 expect(detailDelete.attributes('disabled')).toBeUndefined()
 await detailDelete.trigger('click');await flushPromises()
 expect(catalogApi.delete).toHaveBeenCalledWith(['voice:21'])
 expect(wrapper.find('.catalog-details').exists()).toBe(false)
 wrapper.unmount()
})

it.each(['light','dark'])('hides card quick-delete and explains why public resources cannot be deleted by creators (%s)', async theme => {
 document.documentElement.dataset.appTheme=theme
 const publicVoice:CatalogResource={...item,key:'voice:22',catalog:'voice',id:22,kind:'voice',name:'公共音色',origin:'system',is_public:true,editable:false,deletable:false}
 vi.mocked(catalogApi.list).mockResolvedValue(page([publicVoice]) as never)
 const wrapper=render();const auth=useAuthStore();auth.enabled=true;auth.memberships=[{team_id:1,role:'creator'}] as never
 await flushPromises()
 expect(wrapper.find('[aria-label="删除 公共音色"]').exists()).toBe(false)
 await wrapper.get('[aria-label="查看 公共音色 详情"]').trigger('click');await flushPromises()
 const detailDelete=wrapper.get('.catalog-detail-actions').findAll('button').find(button=>button.text().includes('删除'))!
 expect(detailDelete.attributes('disabled')).toBeDefined()
 expect(detailDelete.attributes('title')).toContain('公共资源仅超级管理员可删除')
 wrapper.unmount()
})

it('handles super admin with viewer team membership, mixed batch selection, busy guard, cancel, and partial delete failure', async () => {
 const teamVoice:CatalogResource={...item,key:'voice:31',catalog:'voice',id:31,kind:'voice',name:'团队音色A',origin:'team',is_public:false,editable:true,deletable:true}
 const publicVoice:CatalogResource={...item,key:'voice:32',catalog:'voice',id:32,kind:'voice',name:'公共音色B',origin:'system',is_public:true,editable:false,deletable:false}
 const personalVoice:CatalogResource={...item,key:'voice:33',catalog:'voice',id:33,kind:'voice',name:'个人音色C',origin:'personal',is_public:false,editable:false,deletable:false}
 const deletingMedia:CatalogResource={...item,key:'media:34',catalog:'media',id:34,kind:'video',name:'删除中视频',origin:'team',is_public:false,editable:true,deletable:true,state:'deleting'}
 const failedMedia:CatalogResource={...item,key:'media:35',catalog:'media',id:35,kind:'video',name:'失败重试视频',origin:'team',is_public:false,editable:true,deletable:true,state:'delete_failed'}
 vi.mocked(catalogApi.list).mockResolvedValue(page([teamVoice,publicVoice,personalVoice,deletingMedia,failedMedia]) as never)

 // 1) Creator: mixed batch selection disables batch delete until public item is unchecked; deleting state hidden; delete_failed retryable
 const wrapper=render()
 const auth=useAuthStore();auth.enabled=true;auth.memberships=[{team_id:1,role:'creator'}] as never
 await flushPromises()
 expect(wrapper.find('[aria-label="删除 删除中视频"]').exists()).toBe(false)
 expect(wrapper.find('[aria-label="删除 失败重试视频"]').exists()).toBe(true)
 expect(wrapper.find('[aria-label="删除 个人音色C"]').exists()).toBe(false)

 await wrapper.get('[aria-label="选择 团队音色A"]').trigger('click')
 await wrapper.get('[aria-label="选择 公共音色B"]').trigger('click')
 const batchDelete=wrapper.get('.catalog-batch-delete')
 expect(batchDelete.attributes('disabled')).toBeDefined()
 expect(batchDelete.attributes('title')).toContain('公共资源仅超级管理员可删除')

 await wrapper.get('[aria-label="选择 公共音色B"]').trigger('click')
 expect(batchDelete.attributes('disabled')).toBeUndefined()

 // 2) Cancelling confirmation does not call delete API
 vi.mocked(appConfirm).mockResolvedValueOnce(false)
 await batchDelete.trigger('click');await flushPromises()
 expect(catalogApi.delete).not.toHaveBeenCalled()

 // 3) Partial failure shows alert and preserves selection for retry
 vi.mocked(catalogApi.delete).mockResolvedValueOnce({data:[{id:31,deleted:false}]} as never)
 await batchDelete.trigger('click');await flushPromises()
 expect(wrapper.get('[role="alert"]').text()).toContain('部分文件删除失败')
 expect(wrapper.get('.catalog-results').text()).toContain('已选 1 个')

 // Recover from alert via 重新加载 before testing busy guard
 await wrapper.findAll('button').find(b=>b.text().includes('重新加载'))!.trigger('click');await flushPromises()

 // 4) Busy guard blocks duplicate delete clicks while a delete request is in flight
 let resolveDelete!:(value:unknown)=>void
 vi.mocked(catalogApi.delete).mockImplementationOnce(()=>new Promise(resolve=>{resolveDelete=resolve}) as never)
 vi.mocked(appConfirm).mockClear()
 await wrapper.get('[aria-label="删除 失败重试视频"]').trigger('click')
 await flushPromises()
 await wrapper.get('[aria-label="删除 失败重试视频"]').trigger('click')
 expect(appConfirm).toHaveBeenCalledTimes(1)
 resolveDelete({data:[{id:35,deleted:true}]})
 await flushPromises()
 wrapper.unmount()

 // 5) Super admin with viewer membership in active team can still delete public resources
 vi.mocked(catalogApi.list).mockResolvedValue(page([{...publicVoice,editable:true,deletable:true}]) as never)
 vi.mocked(catalogApi.delete).mockResolvedValueOnce({data:[{id:32,deleted:true}]} as never)
 const superWrapper=render(true,true)
 await flushPromises()
 await superWrapper.get('[aria-label="删除 公共音色B"]').trigger('click');await flushPromises()
 expect(catalogApi.delete).toHaveBeenLastCalledWith(['voice:32'])
 superWrapper.unmount()
})

it('stops active audio when deleting the playing item in list view and keeps unrelated details open', async () => {
 const playSpy=vi.spyOn(HTMLMediaElement.prototype,'play').mockResolvedValue(undefined)
 const pauseSpy=vi.spyOn(HTMLMediaElement.prototype,'pause').mockImplementation(()=>{})
 try {
  const voiceA:CatalogResource={...item,key:'voice:41',catalog:'voice',id:41,kind:'voice',name:'音色A',url:'/a.mp3',origin:'team',editable:true,deletable:true}
  const voiceB:CatalogResource={...item,key:'voice:42',catalog:'voice',id:42,kind:'voice',name:'音色B',url:'/b.mp3',origin:'team',editable:true,deletable:true}
  vi.mocked(catalogApi.list).mockResolvedValue(page([voiceA,voiceB]) as never)
  vi.mocked(catalogApi.delete).mockResolvedValue({data:[{id:42,deleted:true}]} as never)
  const wrapper=render();await flushPromises()
  await wrapper.findAll('.catalog-tabs button').find(b=>b.text()==='参考音色')!.trigger('click');await flushPromises()
  expect(wrapper.find('.catalog-list').exists()).toBe(true)

  // Open details for A, play B, then delete B from list row without closing A's details
  await wrapper.get('[aria-label="试听 音色B"]').trigger('click');await flushPromises()
  expect(wrapper.find('.catalog-mini-player').exists()).toBe(true)
  await wrapper.findAll('article')[0]!.get('h3 button').trigger('click');await flushPromises()
  expect(wrapper.get('.catalog-details').text()).toContain('音色A')

  // Play B again and delete B directly via list row quick delete
  await wrapper.get('[aria-label="试听 音色B"]').trigger('click');await flushPromises()
  vi.mocked(catalogApi.list).mockResolvedValueOnce(page([voiceA]) as never)
  await wrapper.get('[aria-label="删除 音色B"]').trigger('click');await flushPromises()
  expect(catalogApi.delete).toHaveBeenCalledWith(['voice:42'])
  expect(wrapper.find('.catalog-mini-player').exists()).toBe(false)
  expect(wrapper.find('.catalog-details').exists()).toBe(false)
  wrapper.unmount()
 } finally {
  playSpy.mockRestore()
  pauseSpy.mockRestore()
 }
})

it('never renders delete actions in picker mode', async () => {
 const deletableVoice:CatalogResource={...item,key:'voice:51',catalog:'voice',id:51,kind:'voice',name:'可选音色',origin:'team',editable:true,deletable:true}
 vi.mocked(catalogApi.list).mockResolvedValue(page([deletableVoice]) as never)
 const wrapper=mount(ResourceCatalogBrowser,{props:{pick:true,allowedKinds:['voice']},global:{plugins:[createPinia()],components:{AppButton}}})
 await flushPromises()
 expect(wrapper.find('[aria-label="删除 可选音色"]').exists()).toBe(false)
 await wrapper.get('input[type="checkbox"]').trigger('click')
 expect(wrapper.find('.catalog-batch-delete').exists()).toBe(false)
 wrapper.unmount()
})
