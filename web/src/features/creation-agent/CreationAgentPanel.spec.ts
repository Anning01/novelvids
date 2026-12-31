import { applySavedLocale } from '@/i18n'
import { createPinia } from 'pinia'
import { defineComponent } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import CreationAgentPanel from './CreationAgentPanel.vue'
import { agentApi, runSubscription } from './api'
import { skillsApi } from './skillsApi'
import { api } from '@/api'
import { useCreationAgentStore } from './store'

const { push, scrollToBottom } = vi.hoisted(() => ({ push: vi.fn(), scrollToBottom: vi.fn() }))
vi.mock('vue-router', () => ({ useRouter: () => ({ push }) }))
vi.mock('./api', () => ({ agentApi: { promptStatus: vi.fn(), capabilities: vi.fn(), conversations: vi.fn(), history: vi.fn(), snapshot: vi.fn() }, runSubscription: vi.fn() }))
vi.mock('./skillsApi', () => ({ skillsApi: { list: vi.fn(), detail: vi.fn(), models: vi.fn(), create: vi.fn(), update: vi.fn(), setDefault: vi.fn(), importGithub: vi.fn() } }))
vi.mock('@/api', () => ({ api: { assets: vi.fn(), scenes: vi.fn(), scene: vi.fn(), upload: vi.fn() }, getAuthToken: () => null, getActiveTeamId: () => null }))
vi.mock('element-plus', () => ({ ElPopover: defineComponent({ props: ['visible'], emits: ['update:visible'], template: `<div><div @click="$emit('update:visible', !visible)"><slot name="reference" /></div><slot v-if="visible" /></div>` }) }))
vi.mock('vue-element-plus-x', () => ({
  BubbleList: defineComponent({ props: ['list'], setup(_, { expose }) { expose({ scrollToBottom }) }, template: '<div><div v-for="item in list" :key="item.id"><slot name="content" :item="item"/><slot name="footer" :item="item"/></div></div>' }),
}))

vi.mock('./AgentComposer.vue', () => ({ default: defineComponent({
  setup(_, { expose }) { expose({ focus: vi.fn() }) },
  name: 'AgentComposer', props: ['modelValue', 'modelId', 'models', 'disabled', 'busy'], emits: ['submit', 'update:modelValue', 'update:modelId'],
  template: `<div><slot name="context"/><slot name="tools"/><button data-testid="sender" :disabled="disabled || busy" @click="$emit('submit', modelValue || '灯光柔和一点')">发送</button><textarea aria-label="创作要求" :value="modelValue" @input="$emit('update:modelValue', $event.target.value)"/><select aria-label="助手模型" :value="modelId" @change="$emit('update:modelId', $event.target.value)"><option v-for="model in models" :key="model.id" :value="String(model.id)">{{ model.name }}</option></select></div>`,
}) }))

beforeEach(() => {
  vi.resetAllMocks()
  vi.mocked(agentApi.promptStatus).mockResolvedValue({ code: 0, message: "", data: [] })
  vi.mocked(agentApi.capabilities).mockResolvedValue({ code: 0, message: '', data: { enabled: true, can_write: true, max_targets: 2, models: [{ id: 1, name: '助手模型', model: 'model', concurrency: 4 }] } })
  vi.mocked(agentApi.conversations).mockResolvedValue({ code: 0, message: '', data: [] })
  vi.mocked(api.assets).mockResolvedValue({ code: 0, message: '', data: { items: [], pagination: { page: 1, pages: 1, total: 0, page_size: 50 } } })
  vi.mocked(api.scenes).mockResolvedValue({ code: 0, message: '', data: { items: [{ id: 9, chapter_id: 3, sequence: 1, description: '夜晚车站', created_at: '', updated_at: '' }], pagination: { page: 1, pages: 1, total: 1, page_size: 100 } } })
  vi.mocked(skillsApi.list).mockResolvedValue({ code: 0, message: '', data: {
    default_skill_id: -1,
    items: [
      { id: -1, task: 'storyboard', name: '分镜解析 1.5', description: '', instructions: '', references: [], builtin: true, is_active: true },
      { id: 0, task: 'storyboard', name: '分镜解析 1.0', description: '', instructions: '', references: [], builtin: true, is_active: true },
    ],
  } })
  vi.mocked(skillsApi.setDefault).mockResolvedValue({ code: 0, message: '', data: null })
})

it('confirms a server-owned creation plan without sending client-authored operations', async () => {
  const pinia = createPinia()
  const wrapper = mount(CreationAgentPanel, { props: { projectId: 7, chapterId: 3 }, global: { plugins: [pinia] } })
  await flushPromises()
  const store = useCreationAgentStore(pinia)
  const pending = { confirmation_request_id: 'confirm-plan', message: '确认执行创作方案',
    plan_confirmation: { task_id: 'plan', revision: 'a'.repeat(64) }, summary: '先读十章，高潮前置。',
    read_chapters: ['1 · 第一章', '8 · 城门'], labels: [{ operation: 'storyboard', target_label: '第一章', mode: 'revise' as const }],
    intents: [], chapter_id: 3, targets: [], write_scope: 'chapter' as const, model_config_id: 1 }
  store.messages = [{ id: 2, role: 'assistant', content: '方案已准备', task_id: 'plan', status: 3,
    changes: [], usage: {}, created_at: '', pending_production: pending }]
  const send = vi.spyOn(store, 'send').mockResolvedValue(true)
  await flushPromises()
  expect(wrapper.get('[aria-label="创作方案"]').text()).toContain('高潮前置')
  const button = wrapper.findAll('button').find(item => item.text() === '确认生成并计费')!
  await button.trigger('click')
  expect(send).toHaveBeenCalledWith({ request_id: 'confirm-plan', message: pending.message, chapter_id: 3,
    targets: [], write_scope: 'chapter', model_config_id: 1, plan_confirmation: pending.plan_confirmation })
  await wrapper.setProps({ suspended: true })
  expect(button.attributes('disabled')).toBeDefined()
  wrapper.unmount()
})

describe('creation assistant panel', () => {
  it('follows nested thought growth even when the capped thought box no longer grows', async () => {
    const pinia = createPinia()
    const wrapper = mount(CreationAgentPanel, { props: { projectId: 7, chapterId: 3 }, global: { plugins: [pinia] } })
    await flushPromises()
    const store = useCreationAgentStore(pinia)
    store.currentRun = { task_id: 'stream', conversation_id: 1, status: 2, content: '', error_message: null, changes: [], usage: {}, event_count: 0 }
    store.messages = [{ id: 2, role: 'assistant', task_id: 'stream', status: 2, content: '', changes: [], usage: {}, created_at: '',
      activity: [{ id: 'thought', kind: 'thinking', status: 'running', label: '思考过程', detail: '第一段' }] }]
    await flushPromises()
    scrollToBottom.mockClear()
    store.messages[0]!.activity![0]!.detail += '流式追加的新内容'
    await flushPromises()
    await new Promise(resolve => requestAnimationFrame(resolve))
    expect(scrollToBottom).toHaveBeenCalledWith(false)
    wrapper.unmount()
  })
  it.each(['light', 'dark'])('offers real checkpoint resume for a stopped production in %s', async theme => {
    document.documentElement.dataset.appTheme = theme
    const pinia = createPinia()
    const wrapper = mount(CreationAgentPanel, { props: { projectId: 7, chapterId: 3 }, global: { plugins: [pinia] } })
    await flushPromises()
    const store = useCreationAgentStore(pinia)
    store.currentRun = { task_id: 'old-production', conversation_id: 1, status: 5, content: '', error_message: null,
      changes: [], usage: {}, event_count: 0, recovery: { can_resume_production: true, can_resume: false,
        reusable_count: 15, pending_count: 0, responses_saved: 10, failure_step: null, error_code: null } }
    const resume = vi.spyOn(store, 'resume').mockResolvedValue()
    const send = vi.spyOn(store, 'send')
    await flushPromises()
    const button = wrapper.findAll('button').find(item => item.text() === '从断点继续')!
    expect(button).toBeDefined()
    expect(wrapper.text()).toContain('复用已完成步骤')
    expect(wrapper.text()).not.toContain('继续对话')
    await button.trigger('click')
    expect(resume).toHaveBeenCalledOnce()
    expect(send).not.toHaveBeenCalled()
    store.submitting = true
    store.error = '核对中'
    await flushPromises()
    expect(wrapper.findAll('button').find(item => item.text() === '正在恢复…')?.attributes('disabled')).toBeDefined()
    wrapper.unmount()
    delete document.documentElement.dataset.appTheme
  })
  it.each(['light','dark'])('keeps ordinary media progress free of reconnection notices and retains real failure recovery (%s)',async theme=>{
    document.documentElement.dataset.appTheme=theme
    const pinia=createPinia()
    const wrapper=mount(CreationAgentPanel,{props:{projectId:7,chapterId:3},global:{plugins:[pinia]}})
    await flushPromises()
    const store=useCreationAgentStore(pinia)
    store.messages=[{id:2,role:'assistant',content:'',task_id:'image-run',status:2,changes:[],usage:{},
      created_at:'2026-11-10T04:00:00Z',production:[{task_id:'image-run',operation:'image',status:2}]}]
    store.currentRun={task_id:'image-run',conversation_id:1,status:2,content:'',error_message:null,changes:[],usage:{},event_count:0}
    store.streamConnected=false
    store.statusText='正在处理你的创作要求'
    await flushPromises()
    expect(wrapper.text()).toContain('图片生成中')
    expect(wrapper.find('.creation-agent-panel__run-details').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('重新连接')
    store.messages[0]!.production![0]!.stage='billing_pending'
    await flushPromises()
    expect(wrapper.text()).toContain('用量正在结算')
    store.error='暂时无法更新进度'
    await flushPromises()
    expect(wrapper.get('.creation-agent-panel__run-details').text()).toContain('暂时无法更新进度')
    expect(wrapper.findAll('button').some(button=>button.text()==='重新连接')).toBe(true)
    wrapper.unmount()
    delete document.documentElement.dataset.appTheme
  })
  it('folds all messages without hiding the composer or triggering another request', async () => {
    const pinia = createPinia()
    const wrapper = mount(CreationAgentPanel, { props: { projectId: 7, chapterId: 3 }, global: { plugins: [pinia] } })
    await flushPromises()
    const store = useCreationAgentStore(pinia)
    store.messages = [
      { id: 1, role: 'user', content: '保留角色，只改光线', task_id: 'done', status: 3, changes: [], usage: {}, created_at: '' },
      { id: 2, role: 'assistant', content: '已调整光线。\n\n人物保持一致。', task_id: 'done', status: 3, changes: [], usage: {}, created_at: '' },
    ]
    const send = vi.spyOn(store, 'send')
    await flushPromises()
    expect(wrapper.findAll('.creation-agent-panel__message p')).toHaveLength(3)
    await wrapper.get('[aria-label="折叠全部消息"]').trigger('click')
    expect(wrapper.findAll('.creation-agent-panel__message-group.is-open')).toHaveLength(0)
    expect(wrapper.find('[aria-label="创作要求"]').exists()).toBe(true)
    await wrapper.get('[aria-label="展开全部消息"]').trigger('click')
    expect(wrapper.findAll('.creation-agent-panel__message-group.is-open')).toHaveLength(2)
    expect(send).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('keeps the active assistant visible with its current execution state', async () => {
    const pinia = createPinia()
    const wrapper = mount(CreationAgentPanel, { props: { projectId: 7, chapterId: 3 }, global: { plugins: [pinia] } })
    await flushPromises()
    const store = useCreationAgentStore(pinia)
    store.messages = [{ id: 2, role: 'assistant', content: '', task_id: 'active', status: 2, changes: [], usage: { requests: 1 }, created_at: '' }]
    store.currentRun = { task_id: 'active', conversation_id: 1, status: 2, content: '', error_message: '', changes: [], usage: {}, event_count: 1 }
    store.statusText = '正在整理上下文'
    await flushPromises()
    expect(wrapper.findAll('.creation-agent-panel__message-group')).toHaveLength(1)
    expect(wrapper.get('[aria-label="执行过程"]').text()).toContain('正在整理上下文')
    expect(wrapper.findAll('.agent-activity.is-active')).toHaveLength(1)
    store.messages[0]!.content = '我会先核对主角在本章的外貌设定。'
    await flushPromises()
    expect(wrapper.get('.creation-agent-panel__message').text()).toContain('我会先核对主角')
    wrapper.unmount()
  })

  it('keeps child generation progress visible after the assistant has submitted it', async () => {
    const pinia = createPinia()
    const wrapper = mount(CreationAgentPanel, { props: { projectId: 7, chapterId: 3 }, global: { plugins: [pinia] } })
    await flushPromises()
    const store = useCreationAgentStore(pinia)
    store.messages = [{ id: 2, role: 'assistant', content: '已提交提取任务', task_id: 'submitted', status: 3,
      changes: [], usage: {}, created_at: '2026-11-07T04:00:00Z', started_at: '2026-11-07T04:00:00Z', finished_at: null,
      production: [{ task_id: 'child', operation: 'assets', status: 2 }],
      activity: [{ id: 'child:extract', kind: 'status', label: '正在提取本章资产', status: 'running' }],
    }]
    store.currentRun = { task_id: 'submitted', conversation_id: 1, status: 3, content: '已提交提取任务', error_message: null, changes: [], usage: {}, event_count: 1 }
    store.statusText = '回复已完成'
    await flushPromises()
    expect(wrapper.get('[aria-label="执行过程"]').text()).toContain('正在提取本章资产')
    expect(wrapper.text()).not.toContain('回复已完成')
    expect(wrapper.findAll('.agent-activity.is-active')).toHaveLength(1)
    expect(store.currentRun.status).toBe(3)
    expect(store.busy).toBe(false)
    wrapper.unmount()
  })

  it('distinguishes automatic chapter scope from explicit read-only scope without selecting objects', async () => {
    const pinia = createPinia()
    const wrapper = mount(CreationAgentPanel, { props: { projectId: 7, chapterId: 3 }, global: { plugins: [pinia] } })
    await flushPromises()
    const send = vi.spyOn(useCreationAgentStore(pinia), 'send').mockResolvedValue(true)
    await wrapper.get('[data-testid="sender"]').trigger('click')
    expect(send).toHaveBeenLastCalledWith(expect.objectContaining({ targets: [], write_scope: 'chapter' }))
    await wrapper.get('button[aria-label="助手操作范围"]').trigger('click')
    const options = [...document.querySelectorAll<HTMLButtonElement>('[role="listbox"][aria-label="助手操作范围"] [role="option"]')]
    options.find(option => option.textContent?.trim() === '只查询')!.click()
    await flushPromises()
    await wrapper.get('[data-testid="sender"]').trigger('click')
    expect(send).toHaveBeenLastCalledWith(expect.objectContaining({ targets: [], write_scope: 'read_only' }))
    wrapper.unmount()
  })

  it('shows conversation history and new conversation above messages, with model selection below the sender', async () => {
    vi.mocked(agentApi.conversations).mockResolvedValue({ code: 0, message: '', data: [
      { id: 8, novel_id: 7, active_task_id: null, created_at: '2026-09-05T08:00:00Z', updated_at: '2026-09-05T09:30:00Z' },
      { id: 3, novel_id: 7, active_task_id: null, created_at: '2026-09-04T08:00:00Z', updated_at: '2026-09-04T09:30:00Z' },
    ] })
    const pinia = createPinia()
    const wrapper = mount(CreationAgentPanel, { props: { projectId: 7, chapterId: 3 }, global: { plugins: [pinia] } })
    await flushPromises()

    expect(wrapper.get('[aria-label="对话记录"]').text()).toContain('新会话')
    expect(wrapper.findAll('button').some(button => button.text().includes('新会话'))).toBe(true)
    const senderElement = wrapper.get('[data-testid="sender"]').element
    const modelElement = wrapper.get('[aria-label="助手模型"]').element
    expect(senderElement.compareDocumentPosition(modelElement) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()

    const store = useCreationAgentStore(pinia)
    const createConversation = vi.spyOn(store, 'newConversation').mockResolvedValue(undefined)
    await wrapper.get('button[aria-label="新建对话"]').trigger('click')
    expect(createConversation).toHaveBeenCalledOnce()
    wrapper.unmount()
  })

  it('preserves manual scope when the page refreshes the same default target', async () => {
    const pinia = createPinia()
    const wrapper = mount(CreationAgentPanel, { props: { projectId: 7, chapterId: 3, selectedTargets: [{ kind: 'scene', id: 9 }] }, global: { plugins: [pinia] } })
    await flushPromises()
    await wrapper.get('button[aria-label="选择修改对象"]').trigger('click')
    expect((wrapper.get('input[value="scene:9"]').element as HTMLInputElement).checked).toBe(false)
    await wrapper.get('input[value="scene:9"]').setValue(true)
    expect(wrapper.text()).toContain('指定对象')
    await wrapper.setProps({ selectedTargets: [{ kind: 'scene', id: 10 }] })
    const send = vi.spyOn(useCreationAgentStore(pinia), 'send').mockResolvedValue(true)
    await wrapper.get('[data-testid="sender"]').trigger('click')
    expect(send).toHaveBeenCalledWith(expect.objectContaining({ targets: [{ kind: 'scene', id: 9 }], write_scope: 'selected' }))
    wrapper.unmount()
  })

  it('can send in project scope before the first episode exists', async () => {
    const pinia = createPinia()
    const wrapper = mount(CreationAgentPanel, {props: {projectId: 7, chapterId: 0}, global: {plugins: [pinia]}})
    await flushPromises()
    const send = vi.spyOn(useCreationAgentStore(pinia), 'send').mockResolvedValue(true)
    expect(wrapper.get('button[aria-label="助手操作范围"]').text()).toContain('全项目')
    await wrapper.get('[data-testid="sender"]').trigger('click')
    expect(send).toHaveBeenCalledWith(expect.objectContaining({chapter_id: null, write_scope: 'project', targets: []}))
    wrapper.unmount()
  })

  it('selects an existing variant independently from its parent asset', async () => {
    vi.mocked(api.assets).mockResolvedValue({ code: 0, message: '', data: {
      items: [{ id: 8, novel_id: 7, asset_type: 1, canonical_name: '女主', created_at: '', updated_at: '',
        variants: [{ id: 701, asset_id: 8, name: '雨夜风衣', images: [], created_at: '', updated_at: '' }] }],
      pagination: { page: 1, pages: 1, total: 1, page_size: 50 },
    } })
    const pinia = createPinia()
    const wrapper = mount(CreationAgentPanel, { props: { projectId: 7, chapterId: 3 }, global: { plugins: [pinia] } })
    await flushPromises()
    await wrapper.get('button[aria-label="选择修改对象"]').trigger('click')
    expect(wrapper.text()).toContain('女主 · 雨夜风衣')
    await wrapper.get('input[value="variant:701"]').setValue(true)
    const send = vi.spyOn(useCreationAgentStore(pinia), 'send').mockResolvedValue(true)
    await wrapper.get('[data-testid="sender"]').trigger('click')
    expect(send).toHaveBeenCalledWith(expect.objectContaining({ targets: [{ kind: 'variant', id: 701 }] }))
    wrapper.unmount()
  })

  it('sends passive page focus as focus_targets while keeping chapter write_scope', async () => {
    const pinia = createPinia()
    const wrapper = mount(CreationAgentPanel, { props: { projectId: 7, chapterId: 3, phase: 'storyboard', selectedTargets: [{ kind: 'scene', id: 9 }] }, global: { plugins: [pinia] } })
    await flushPromises()
    expect(wrapper.get('[aria-label="当前页面焦点"]').text()).toContain('夜晚车站')
    const store = useCreationAgentStore(pinia)
    const send = vi.spyOn(store, 'send').mockResolvedValue(true)
    await wrapper.get('[data-testid="sender"]').trigger('click')
    expect(send).toHaveBeenCalledWith({
      message: '灯光柔和一点',
      chapter_id: 3,
      model_config_id: null,
      targets: [],
      focus_targets: [{ kind: 'scene', id: 9 }],
      workspace_context: { phase: 'storyboard' },
      write_scope: 'chapter',
    })
  })

  it('disables sending when no assistant model is available', async () => {
    vi.mocked(agentApi.capabilities).mockResolvedValue({ code: 0, message: '', data: { enabled: false, can_write: true, max_targets: 2, models: [] } })
    const wrapper = mount(CreationAgentPanel, { props: { projectId: 7, chapterId: 3 }, global: { plugins: [createPinia()] } })
    await flushPromises()
    expect(wrapper.text()).toContain('还需要配置一个对话模型')
    expect(wrapper.find('[data-testid="sender"]').exists()).toBe(false)
    expect(wrapper.find('[aria-label="助手连接状态"]').exists()).toBe(true)
    await wrapper.get('[aria-label="关闭创作助手"]').trigger('click')
    expect(wrapper.emitted('close')).toHaveLength(1)
  })

  it('passes the exact change id from the reusable card to undo', async () => {
    const pinia = createPinia()
    const wrapper = mount(CreationAgentPanel, { props: { projectId: 7, chapterId: 3 }, global: { plugins: [pinia] } })
    await flushPromises()
    const store = useCreationAgentStore(pinia)
    store.messages = [{ id: 1, role: 'assistant', content: '已修改', task_id: 'task', status: 3, usage: {}, created_at: '',
      changes: [{ id: 13, task_id: 'task', changes: [], created_at: '', reverted_at: null }] }]
    const undo = vi.spyOn(store, 'undo').mockResolvedValue(undefined)
    await flushPromises()
    const button = wrapper.get('button[aria-label="撤销这次修改"]')
    await button.trigger('click')
    expect(undo).toHaveBeenCalledWith(13)
  })
})

it('locates a variant through its parent asset even when the catalog does not contain it', async () => {
  const pinia = createPinia()
  const wrapper = mount(CreationAgentPanel, { props: { projectId: 7, chapterId: 3 }, global: { plugins: [pinia] } })
  await flushPromises()
  const store = useCreationAgentStore(pinia)
  store.messages = [{ id: 1, role: 'assistant', content: '已修改', task_id: 'task', status: 3, usage: {}, created_at: '',
    changes: [{ id: 13, task_id: 'task', created_at: '', reverted_at: null,
      changes: [{ kind: 'variant', target_id: 31, asset_id: 8, before: {}, after: { base_traits: '雨衣' }, after_version: 'v1' }] }] }]
  await flushPromises()
  await wrapper.get('.prompt-change-card button[aria-expanded="false"]').trigger('click')
  await wrapper.findAll('button').find(button => button.text().includes('查看图片设定'))!.trigger('click')
  expect(push).toHaveBeenCalledWith({ path: '/create/short-drama/manual/7', query: { chapter: 3, asset: 8, variant: 31 } })
  wrapper.unmount()
})

it('keeps the dock nonmodal on narrow screens and supports Escape to close', async () => {
  vi.stubGlobal('innerWidth', 390)
  const wrapper = mount(CreationAgentPanel, { props: { projectId: 7, chapterId: 3 }, global: { plugins: [createPinia()] } })
  try {
    await flushPromises()
    expect(wrapper.attributes('aria-modal')).toBeUndefined()
    expect(wrapper.attributes('role')).not.toBe('dialog')
    await wrapper.trigger('keydown', { key: 'Escape' })
    expect(wrapper.emitted('close')).toHaveLength(1)
  } finally {
    wrapper.unmount()
    vi.unstubAllGlobals()
  }
})

it('shows scoped pending rules without sending a request or changing selection', async () => {
  vi.mocked(agentApi.promptStatus).mockResolvedValue({ code: 0, message: '', data: [
    { kind: 'scene', id: 9, pending_constraints: [{ id: 4, content: '当前场景使用柔和暖光' }] },
  ] })
  const pinia = createPinia()
  const wrapper = mount(CreationAgentPanel, { props: { projectId: 7, chapterId: 3 }, global: { plugins: [pinia] } })
  await flushPromises()
  const send = vi.spyOn(useCreationAgentStore(pinia), 'send')
  expect(wrapper.text()).toContain('1 个对象有新设定待应用')
  await wrapper.findAll('button').find(button => button.text().includes('新设定待应用'))!.trigger('click')
  await flushPromises()
  expect(wrapper.text()).toContain('新增创作要求')
  expect(wrapper.text()).toContain('当前场景使用柔和暖光')
  expect(wrapper.get<HTMLInputElement>('input[type="checkbox"]').element.checked).toBe(false)
  expect(send).not.toHaveBeenCalled()
  vi.mocked(agentApi.promptStatus).mockResolvedValue({ code: 0, message: '', data: [{ kind: 'scene', id: 9, pending_constraints: [] }] })
  useCreationAgentStore(pinia).changesRevision += 1
  await flushPromises()
  expect(wrapper.text()).not.toContain('新增创作要求')
  wrapper.unmount()
})

it('does not show status returned for a previous chapter after switching chapters', async () => {
  let resolveOld: (value: Awaited<ReturnType<typeof agentApi.promptStatus>>) => void = () => {}
  vi.mocked(agentApi.promptStatus).mockImplementationOnce(() => new Promise(resolve => { resolveOld = resolve }))
  const wrapper = mount(CreationAgentPanel, { props: { projectId: 7, chapterId: 3 }, global: { plugins: [createPinia()] } })
  await flushPromises()
  await wrapper.setProps({ chapterId: 4 })
  await flushPromises()
  resolveOld({ code: 0, message: '', data: [{ kind: 'scene', id: 9, pending_constraints: [{ id: 1, content: '前章旧状态' }] }] })
  await flushPromises()
  expect(wrapper.text()).not.toContain('新设定待应用')
  wrapper.unmount()
})

it('only overrides the extraction model when the user chooses a model', async () => {
  const pinia = createPinia()
  const wrapper = mount(CreationAgentPanel, { props: { projectId: 7, chapterId: 3 }, global: { plugins: [pinia] } })
  await flushPromises()
  const send = vi.spyOn(useCreationAgentStore(pinia), 'send').mockResolvedValue(true)
  await wrapper.get('[aria-label="创作要求"]').setValue('提取资产')
  await wrapper.get('[data-testid="sender"]').trigger('click')
  expect(send).toHaveBeenLastCalledWith(expect.objectContaining({ model_config_id: null }))
  await wrapper.get('[aria-label="助手模型"]').setValue('1')
  await wrapper.get('[aria-label="创作要求"]').setValue('提取资产')
  await wrapper.get('[data-testid="sender"]').trigger('click')
  expect(send).toHaveBeenLastCalledWith(expect.objectContaining({ model_config_id: 1 }))
  wrapper.unmount()
})

it('preserves draft and model choice after closing and reopening the assistant', async () => {
  vi.mocked(agentApi.capabilities).mockResolvedValue({ code: 0, message: '', data: {
    enabled: true, can_write: true, max_targets: 2, models: [{ id: 1, name: '默认模型', model: 'first', concurrency: 4 }, { id: 2, name: '所选模型', model: 'second', concurrency: 4 }],
  } })
  const pinia = createPinia()
  const settings = { props: { projectId: 7, chapterId: 3 }, global: { plugins: [pinia] } }
  const first = mount(CreationAgentPanel, settings)
  await flushPromises()
  await first.get('[aria-label="创作要求"]').setValue('先保留草稿，不要发送')
  await first.get('[aria-label="助手模型"]').setValue('2')
  first.unmount()
  const reopened = mount(CreationAgentPanel, settings)
  await flushPromises()
  expect(reopened.get<HTMLTextAreaElement>('[aria-label="创作要求"]').element.value).toBe('先保留草稿，不要发送')
  expect(reopened.get<HTMLSelectElement>('[aria-label="助手模型"]').element.value).toBe('2')
  await reopened.setProps({ chapterId: 4 })
  await flushPromises()
  expect(reopened.get<HTMLTextAreaElement>('[aria-label="创作要求"]').element.value).toBe('先保留草稿，不要发送')
  expect(reopened.get<HTMLSelectElement>('[aria-label="助手模型"]').element.value).toBe('2')
  reopened.unmount()
})

it('opens the exact story review and keeps its batch progress and pause state in the assistant', async () => {
  const { useCreationAgentWorkspace } = await import('./workspace')
  const pinia = createPinia()
  const workspace = useCreationAgentWorkspace(pinia)
  const production = [{ task_id: 'review', operation: 'story_memory_recheck', status: 2, stage: 'needs_review',
    story_review_progress: { completed: 1, total: 185 } }]
  const activity = [{ id: 'extract', kind: 'status' as const, status: 'completed' as const, label: '提取故事事实候选' }]
  vi.mocked(agentApi.conversations).mockResolvedValue({ code: 0, message: '', data: [
    { id: 41, novel_id: 7, active_task_id: null, created_at: '', updated_at: '' },
    { id: 42, novel_id: 7, active_task_id: 'another-task', created_at: '', updated_at: '' },
  ] })
  vi.mocked(agentApi.history).mockResolvedValue({ code: 0, message: '', data: { next_before: 1, items: [] } })
  vi.mocked(agentApi.snapshot).mockResolvedValue({ code: 0, message: '', data: { task_id: 'review',
    conversation_id: 42, status: 2, content: '', error_message: null, event_count: 2, changes: [], usage: {}, production, activity } })
  vi.mocked(runSubscription).mockResolvedValue({ runAgent: vi.fn().mockResolvedValue({}), abortRun: vi.fn() } as unknown as Awaited<ReturnType<typeof runSubscription>>)
  workspace.showProductionRun(7, { taskId: 'review', conversationId: 42 })
  const wrapper = mount(CreationAgentPanel, { props: { projectId: 7, chapterId: 3 }, global: { plugins: [pinia] } })
  await flushPromises()
  expect(workspace.isOpen).toBe(true)
  expect(agentApi.history).toHaveBeenCalledWith(42, undefined)
  expect(agentApi.snapshot).toHaveBeenCalledWith('review')
  expect(agentApi.snapshot).not.toHaveBeenCalledWith('another-task')
  expect(wrapper.get('progress').attributes()).toMatchObject({ value: '1', max: '185' })
  expect(wrapper.text()).toContain('等待确认故事记忆')
  expect(wrapper.get('[aria-label="执行过程"]').text()).not.toContain('用时')
  workspace.showProductionRun(7, { taskId: 'review', conversationId: 42 })
  await flushPromises()
  expect(agentApi.history).toHaveBeenCalledTimes(1)
  expect(runSubscription).not.toHaveBeenCalled()
})

it('sends an explicit page selection even beyond the first catalog page', async () => {
  const { useCreationAgentWorkspace } = await import('./workspace')
  const pinia = createPinia()
  const workspace = useCreationAgentWorkspace(pinia)
  workspace.editTargets(7, 3, [{ target: { kind: 'asset', id: 999 }, label: '远页角色' }])
  const wrapper = mount(CreationAgentPanel, { props: { projectId: 7, chapterId: 3 }, global: { plugins: [pinia] } })
  await flushPromises()
  expect(wrapper.get('[aria-label="已选修改对象"]').text()).toContain('远页角色')
  expect(agentApi.promptStatus).toHaveBeenLastCalledWith(7, 3, expect.arrayContaining([{ kind: 'asset', id: 999 }]))
  const send = vi.spyOn(useCreationAgentStore(pinia), 'send').mockResolvedValue(true)
  await wrapper.get('[data-testid="sender"]').trigger('click')
  expect(send).toHaveBeenCalledWith(expect.objectContaining({ targets: [{ kind: 'asset', id: 999 }] }))
  workspace.editTargets(7, 3, [{ target: { kind: 'scene', id: 1000 }, label: '另一个分镜' }])
  await flushPromises()
  expect(agentApi.promptStatus).toHaveBeenLastCalledWith(7, 3, expect.arrayContaining([{ kind: 'scene', id: 1000 }]))
  await wrapper.get('[data-testid="sender"]').trigger('click')
  expect(send).toHaveBeenLastCalledWith(expect.objectContaining({ targets: [{ kind: 'scene', id: 1000 }] }))
  wrapper.unmount()
})

it('filters the object picker without losing selected targets', async () => {
  const wrapper = mount(CreationAgentPanel, { props: { projectId: 7, chapterId: 3 }, global: { plugins: [createPinia()] } })
  await flushPromises()
  await wrapper.get('button[aria-label="选择修改对象"]').trigger('click')
  await wrapper.get('input[value="scene:9"]').setValue(true)
  await wrapper.get('[aria-label="搜索修改对象"]').setValue('不存在的角色')
  expect(wrapper.find('input[type="checkbox"]').exists()).toBe(false)
  expect(wrapper.text()).toContain('修改对象 · 1')
  await wrapper.get('[aria-label="搜索修改对象"]').setValue('车站')
  expect(wrapper.get<HTMLInputElement>('input[type="checkbox"]').element.checked).toBe(true)
  wrapper.unmount()
})

it('keeps failed rounds visible and restores the request for editing without resubmission', async () => {
  const pinia = createPinia()
  const wrapper = mount(CreationAgentPanel, { props: { projectId: 7, chapterId: 3 }, global: { plugins: [pinia] } })
  await flushPromises()
  const store = useCreationAgentStore(pinia)
  store.messages = [
    { id: 1, role: 'user', content: '保留人物，调柔灯光', task_id: 'failed', status: 4, changes: [], usage: {}, created_at: '' },
    { id: 2, role: 'assistant', content: '', task_id: 'failed', status: 4, changes: [], usage: {}, created_at: '' },
  ]
  store.currentRun = { task_id: 'failed', conversation_id: 1, status: 4, content: '', error_message: '模型输出达到上限', changes: [], usage: {}, event_count: 1 }
  store.error = '模型输出达到上限'
  await flushPromises()
  const send = vi.spyOn(store, 'send')
  expect(wrapper.text()).toContain('本轮未完成，尚未保存修改')
  await wrapper.findAll('button').find(button => button.text() === '编辑后重试')!.trigger('click')
  expect(wrapper.get<HTMLTextAreaElement>('[aria-label="创作要求"]').element.value).toBe('保留人物，调柔灯光')
  expect(send).not.toHaveBeenCalled()
  wrapper.unmount()
})

it('opens restored history at the latest message', async () => {
  const pinia = createPinia()
  const wrapper = mount(CreationAgentPanel, { props: { projectId: 7, chapterId: 3 }, global: { plugins: [pinia] } })
  await flushPromises()
  const store = useCreationAgentStore(pinia)
  store.loading = true
  await flushPromises()
  store.messages = [{ id: 1, role: 'assistant', content: '最新修改已完成', task_id: 'done', status: 3, changes: [], usage: {}, created_at: '' }]
  store.loading = false
  await flushPromises()
  expect(scrollToBottom).toHaveBeenCalledWith(false)
  wrapper.unmount()
})

it('shows the exact proposed operations and sends the frozen grant only after confirmation', async () => {
  const pinia = createPinia()
  const wrapper = mount(CreationAgentPanel, { props: { projectId: 7, chapterId: 3 }, global: { plugins: [pinia] } })
  await flushPromises()
  const store = useCreationAgentStore(pinia)
  const send = vi.spyOn(store, 'send').mockResolvedValue(true)
  const pending = { confirmation_request_id: 'confirmation-1', message: 'Confirm listed tasks',
    labels: [{ operation: 'image', target_label: 'Alex Chen' }], intents: [{ operation: 'image' as const, target_id: 17, request_id: 'intent-1' }],
    chapter_id: 3, targets: [{ kind: 'asset' as const, id: 17 }], write_scope: 'selected' as const, model_config_id: 1 }
  store.messages = [{ id: 4, role: 'assistant', content: 'Please confirm', task_id: 'proposal-run', status: 3,
    changes: [], usage: {}, created_at: '', pending_production: pending }]
  await flushPromises()
  expect(wrapper.text()).toContain('Alex Chen')
  expect(wrapper.text()).toContain('确认后会调用模型并产生费用')
  expect(send).not.toHaveBeenCalled()
  const button = wrapper.findAll('button').find(item => item.text().includes('确认生成并计费'))!
  await button.trigger('click')
  expect(send).toHaveBeenCalledWith({ request_id: pending.confirmation_request_id, message: pending.message,
    production_intents: pending.intents, chapter_id: 3, targets: pending.targets, write_scope: 'selected', model_config_id: 1 })
  wrapper.unmount()
})

it('distinguishes source preparation from paid enhancement in chat confirmation', async () => {
  const pinia = createPinia()
  const wrapper = mount(CreationAgentPanel, { props: { projectId: 7, chapterId: 3 }, global: { plugins: [pinia] } })
  await flushPromises()
  const store = useCreationAgentStore(pinia)
  store.messages = [{ id: 5, role: 'assistant', content: 'Please confirm preparation', task_id: 'prepare-proposal', status: 3,
    changes: [], usage: {}, created_at: '', pending_production: {
      confirmation_request_id: 'confirmation-source', message: 'Prepare source',
      labels: [{ operation: 'prepare_export', target_label: 'Episode 1' }],
      intents: [{ operation: 'prepare_export', target_id: 3, request_id: 'intent-source' }],
      chapter_id: 3, targets: [], write_scope: 'chapter', model_config_id: 1,
    } }]
  await flushPromises()
  expect(wrapper.text()).toContain('不会提交付费画质增强')
  expect(wrapper.text()).not.toContain('确认后会调用模型并产生费用')
  expect(wrapper.findAll('button').some(button => button.text() === '准备当前原片')).toBe(true)
  wrapper.unmount()
})

it('retains clip model, ratio and references when an agent proposal leaves options unset', async () => {
  const pinia = createPinia()
  const references = [{ type: 'image' as const, url: '/media/reference.png' }]
  const wrapper = mount(CreationAgentPanel, { props: { projectId: 7, chapterId: 3,
    videoDefaults: { model_config_id: 22, aspect_ratio: '9:16', resolution: '1080p', duration: 8, reference_media: references },
  }, global: { plugins: [pinia] } })
  await flushPromises()
  const store = useCreationAgentStore(pinia)
  const send = vi.spyOn(store, 'send').mockResolvedValue(true)
  const options = JSON.parse('{"aspect_ratio":null,"resolution":null,"duration":null,"reference_media":[]}') as import('@/types').VideoGenerationOptions
  store.messages = [{ id: 4, role: 'assistant', content: '准备生成', task_id: 'proposal', status: 3, changes: [], usage: {}, created_at: '',
    pending_production: { confirmation_request_id: 'confirmed', message: '生成视频', labels: [{operation:'video',target_label:'镜头'}],
      intents: [{operation:'video',target_id:9,request_id:'intent',video_options:options}], chapter_id:3,
      targets:[{kind:'scene',id:9}], write_scope:'selected',model_config_id:1 } }]
  await flushPromises()
  await wrapper.findAll('button').find(item=>item.text().includes('确认生成并计费'))!.trigger('click')
  expect(send).toHaveBeenCalledWith(expect.objectContaining({production_intents:[expect.objectContaining({
    media_model_config_id:22,video_options:expect.objectContaining({aspect_ratio:'9:16',resolution:'1080p',duration:8,reference_media:references}),
  })]}))
  wrapper.unmount()
})

it('retains history while payment recovery suspends new requests', async () => {
  const pinia = createPinia()
  const wrapper = mount(CreationAgentPanel, {props:{projectId:7,chapterId:3,suspended:true},global:{plugins:[pinia]}})
  await flushPromises()
  const store = useCreationAgentStore(pinia)
  store.messages = [{id:1,role:'user',content:'保留这段创作',task_id:'old',status:3,changes:[],usage:{},created_at:''}]
  const send = vi.spyOn(store,'send').mockResolvedValue(true)
  await flushPromises()
  expect(wrapper.text()).toContain('保留这段创作')
  expect(wrapper.get('[data-testid="sender"]').attributes('disabled')).toBeDefined()
  expect(send).not.toHaveBeenCalled()
  await wrapper.setProps({suspended:false})
  expect(wrapper.get('[data-testid="sender"]').attributes('disabled')).toBeUndefined()
  wrapper.unmount()
})

it('presents a completed image job once without a redundant status paragraph or bullet list', async () => {
  const pinia = createPinia()
  const wrapper = mount(CreationAgentPanel, { props: { projectId: 7, chapterId: 3 }, global: { plugins: [pinia] } })
  await flushPromises()
  const store = useCreationAgentStore(pinia)
  store.messages = [{ id: 2, role: 'assistant', content: '已完成', task_id: 'image', status: 3,
    changes: [], usage: {}, created_at: '2026-11-07T04:00:00Z', started_at: '2026-11-07T04:00:00Z', finished_at: '2026-11-07T04:00:51Z',
    production: [{ task_id: 'image', operation: 'image', status: 3 }],
  }]
  await flushPromises()
  expect(wrapper.text()).toContain('图片生成 · 已完成')
  expect(wrapper.text()).toContain('用时 51 秒')
  expect(wrapper.text().match(/已完成/g)).toHaveLength(1)
  expect(wrapper.find('.creation-agent-panel__message').exists()).toBe(false)
  expect(wrapper.find('.creation-agent-panel__production').exists()).toBe(false)
  // Legacy completed jobs still have a result line without recorded timings.
  store.messages[0]!.started_at = undefined
  store.messages[0]!.finished_at = undefined
  await flushPromises()
  expect(wrapper.text()).toContain('图片生成 · 已完成')
  wrapper.unmount()
})


it.each([
  ['screenplay', '剧本改编', 'Screenplay adaptation'],
  ['story', '项目分析', 'Project analysis'],
  ['assets', '资产提取', 'Asset extraction'],
  ['storyboard', '分镜生成', 'Storyboard generation'],
])('localizes the %s skill label and updates it when the UI language changes', async (operation, chinese, english) => {
  applySavedLocale('zh')
  const pinia = createPinia()
  const wrapper = mount(CreationAgentPanel, { props: { projectId: 7, chapterId: 3 }, global: { plugins: [pinia] } })
  try {
    await flushPromises()
    useCreationAgentStore(pinia).messages = [{ id: 2, role: 'assistant', content: '', task_id: 'text-run', status: 3,
      changes: [], usage: {}, created_at: '', production: [{ task_id: 'text-run', operation, status: 3 }] }]
    await flushPromises()
    expect(wrapper.get('.agent-run-activity__header').text()).toContain(chinese)
    applySavedLocale('en')
    await flushPromises()
    expect(wrapper.get('.agent-run-activity__header').text()).toContain(english)
  } finally {
    wrapper.unmount()
    applySavedLocale('zh')
  }
})

it.each(['light', 'dark'])('shows memory before the screenplay and keeps the saved-script refresh after it (%s)', async theme => {
  document.documentElement.dataset.appTheme = theme
  const pinia = createPinia()
  const wrapper = mount(CreationAgentPanel, { props: { projectId: 7, chapterId: 3 }, global: { plugins: [pinia] } })
  await flushPromises()
  const store = useCreationAgentStore(pinia)
  const memory = { task_id: 'memory', operation: 'story_memory_analyze', status: 2 }
  const screenplay = { task_id: 'script', operation: 'screenplay', status: 2 }
  const first = { id: 'model:memory', kind: 'status' as const, label: '整理世界观与剧情进展', status: 'running' as const }
  const second = { id: 'model:script', kind: 'status' as const, label: '编写本集剧本', status: 'running' as const }
  const base = { changes: [], usage: {}, created_at: '', status: 2, content: '' }
  store.messages = [
    { ...base, id: 1, role: 'user', task_id: 'script', content: '生成本集剧本' },
    { ...base, id: 2, role: 'assistant', task_id: 'script', production: [screenplay, memory], activity: [first] },
    { ...base, id: 3, role: 'user', task_id: 'memory', content: '分析故事记忆候选' },
    { ...base, id: 4, role: 'assistant', task_id: 'memory', production: [memory], activity: [first] },
  ]
  await flushPromises()
  const groups = () => wrapper.findAll('.creation-agent-panel__message-group')
  expect(groups()[2]!.text()).toContain('整理世界观与剧情进展')
  expect(groups()[3]!.text()).toContain('等待故事记忆')
  expect(groups()[3]!.text()).not.toContain('整理世界观与剧情进展')
  store.messages[1]!.activity = [{ ...first, status: 'completed' }, second]
  store.messages[1]!.production = [screenplay, { ...memory, status: 3 }]
  Object.assign(store.messages[3]!, { status: 3, activity: [{ ...first, status: 'completed' }], production: [{ ...memory, status: 3 }] })
  store.messages.push({ ...base, id: 5, role: 'user', task_id: 'after-save', content: '更新成稿记忆' })
  await flushPromises()
  expect(groups()[3]!.text()).toContain('编写本集剧本')
  expect(groups()[4]!.text()).toContain('更新成稿记忆')
  wrapper.unmount()
})

it('orders receipt-only progress before history has loaded its child messages', async () => {
  const pinia = createPinia()
  const wrapper = mount(CreationAgentPanel, { props: { projectId: 7, chapterId: 3 }, global: { plugins: [pinia] } })
  await flushPromises()
  const store = useCreationAgentStore(pinia)
  store.messages = [{ id: 1, task_id: 'script', role: 'assistant', status: 2, content: '', usage: {}, changes: [], created_at: '',
    production: [{ task_id: 'script', operation: 'screenplay', status: 2 },
      { task_id: 'memory', operation: 'story_memory_analyze', status: 2 }] }]
  await flushPromises()
  expect(wrapper.findAll('.creation-agent-panel__production li').map(el => el.text())).toEqual([
    '分析故事记忆候选 · 处理中', '剧本改编 · 等待故事记忆',
  ])
  wrapper.unmount()
})

it('gives proposal parameters priority over videoDefaults on same model and never mixes defaults into a different model', async () => {
  const pinia = createPinia()
  const references = [{ type: 'image' as const, url: '/media/reference.png' }]
  const wrapper = mount(CreationAgentPanel, {
    props: {
      projectId: 7,
      chapterId: 3,
      videoDefaults: {
        model_config_id: 22,
        aspect_ratio: '9:16',
        resolution: '720p',
        duration: 8,
        generation_mode: 'keyframes',
        return_last_frame: true,
        reference_media: references,
      },
    },
    global: { plugins: [pinia] },
  })
  await flushPromises()
  const store = useCreationAgentStore(pinia)
  const send = vi.spyOn(store, 'send').mockResolvedValue(true)
  store.messages = [{
    id: 4,
    role: 'assistant',
    content: '请确认生成',
    task_id: 'proposal-params',
    status: 3,
    changes: [],
    usage: {},
    created_at: '',
    pending_production: {
      confirmation_request_id: 'confirmed-params',
      message: '确认执行所列生成任务',
      labels: [
        { operation: 'storyboard', target_label: '第1章 · 分镜解析 1.5 · ≤10s' },
        { operation: 'video', target_label: '第1镜 · 默认模型 · 2K' },
        { operation: 'video', target_label: '第2镜 · HappyWan · 1080p' },
      ],
      intents: [
        {
          operation: 'storyboard',
          target_id: 3,
          request_id: 'intent-sb',
          replace_existing: true,
          storyboard_options: { skill_id: -1, shot_duration_max: 10, video_model_config_id: 33, generate_blocking_maps: true },
        },
        {
          operation: 'video',
          target_id: 9,
          request_id: 'intent-vid-same',
          video_options: { resolution: '2K' },
        },
        {
          operation: 'video',
          target_id: 10,
          request_id: 'intent-vid-other-model',
          media_model_config_id: 33,
          video_options: { resolution: '1080p' },
        },
      ],
      chapter_id: 3,
      targets: [],
      write_scope: 'chapter',
      model_config_id: 1,
    },
  }]
  await flushPromises()
  await wrapper.findAll('button').find(item => item.text().includes('确认生成并计费'))!.trigger('click')
  expect(send).toHaveBeenCalledWith(expect.objectContaining({
    production_intents: [
      {
        operation: 'storyboard',
        target_id: 3,
        request_id: 'intent-sb',
        replace_existing: true,
        storyboard_options: { skill_id: -1, shot_duration_max: 10, video_model_config_id: 33, generate_blocking_maps: true },
      },
      {
        operation: 'video',
        target_id: 9,
        request_id: 'intent-vid-same',
        media_model_config_id: 22,
        video_options: expect.objectContaining({
          resolution: '2K',
          aspect_ratio: '9:16',
          duration: 8,
          generation_mode: 'keyframes',
          return_last_frame: true,
          reference_media: references,
        }),
      },
      {
        operation: 'video',
        target_id: 10,
        request_id: 'intent-vid-other-model',
        media_model_config_id: 33,
        video_options: { resolution: '1080p' },
      },
    ],
  }))
  wrapper.unmount()
})

it.each(['light', 'dark'])('opens the skill library modal from the toolbar trigger, selects and unpins skills across themes (%s)', async theme => {
  document.documentElement.dataset.appTheme = theme
  const host = document.createElement('div')
  host.dataset.appTheme = theme
  document.body.append(host)
  vi.mocked(skillsApi.list).mockImplementation(async (task) => ({
    code: 0,
    message: '',
    data: {
      default_skill_id: -1,
      items: [
        { id: -1, task, name: '分镜解析 1.5', description: '导演级镜头拆解', instructions: '', references: [], builtin: true, is_active: true },
        { id: 0, task, name: '分镜解析 1.0', description: '基础分镜拆解', instructions: '', references: [], builtin: true, is_active: true },
      ],
    },
  }))
  const pinia = createPinia()
  const wrapper = mount(CreationAgentPanel, {
    attachTo: host,
    props: { projectId: 7, chapterId: 3, phase: 'storyboard' },
    global: { plugins: [pinia] },
  })
  try {
    await flushPromises()
    // No GitHub download button in the composer
    expect(wrapper.find('.capsule-github-btn').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('从 GitHub 下载技能')

    // On open, NO skill is pre-selected or force-pinned in the chat assistant
    expect(wrapper.find('.agent-context-chip.is-skill').exists()).toBe(false)
    expect(wrapper.get('button[aria-label="打开技能库"]').text()).not.toContain('1')

    const skillBtn = wrapper.get('button[aria-label="打开技能库"]')
    expect(skillBtn.text()).toContain('技能')
    await skillBtn.trigger('click')
    await flushPromises()

    const dialog = document.querySelector('[role="dialog"][aria-label="技能库"]')!
    expect(dialog).not.toBeNull()
    expect(dialog.textContent).toContain('分镜解析 1.5')
    expect(dialog.textContent).toContain('分镜解析 1.0')
    expect(dialog.querySelector('.agent-skill-library-count')?.textContent).toContain('0')

    const useButtons = [...dialog.querySelectorAll<HTMLButtonElement>('.agent-skill-card__action')]
    expect(useButtons.every(btn => btn.textContent?.includes('选用'))).toBe(true)
    const pickSecond = useButtons[1]!
    pickSecond.click()
    await flushPromises()

    // Selecting a skill in chat does NOT overwrite workflow button defaults
    expect(skillsApi.setDefault).not.toHaveBeenCalled()
    // Modal closes and explicitly chosen skill appears as a removable context chip
    expect(wrapper.get('.agent-context-chip.is-skill').text()).toContain('分镜解析 1.0')
    expect(wrapper.get('button[aria-label="打开技能库"]').text()).toContain('1')

    await wrapper.get('button[aria-label="取消固定技能"]').trigger('click')
    expect(wrapper.find('.agent-context-chip.is-skill').exists()).toBe(false)

    await wrapper.setProps({ suspended: true })
    expect(wrapper.get('button[aria-label="打开技能库"]').attributes('disabled')).toBeDefined()
  } finally {
    applySavedLocale('zh')
    wrapper.unmount()
    host.remove()
  }
})

it.each(['light', 'dark'])('renders inline input-to-output image comparison cards in chat and locates target (%s)', async theme => {
  document.documentElement.dataset.appTheme = theme
  const pinia = createPinia()
  const wrapper = mount(CreationAgentPanel, {
    props: { projectId: 7, chapterId: 3, phase: 'video' },
    global: { plugins: [pinia] },
  })
  try {
    await flushPromises()
    expect(wrapper.find('button[aria-label="打开技能库"]').exists()).toBe(true)
    const store = useCreationAgentStore(pinia)
    store.messages = [
      {
        id: 1,
        role: 'user',
        content: '把岑鹤生的衣服改成玄色劲装',
        task_id: 'img-edit-1',
        status: 3,
        changes: [],
        usage: {},
        created_at: '2026-12-22T04:00:00Z',
      },
      {
        id: 2,
        role: 'assistant',
        content: '已按原图参考生成新版设定图。',
        task_id: 'img-edit-1',
        status: 3,
        changes: [],
        usage: {},
        created_at: '2026-12-22T04:00:15Z',
        production: [
          {
            task_id: 'child-img-1',
            operation: 'image',
            status: 3,
            target_kind: 'asset',
            target_id: 88,
            asset_id: 88,
            target_label: '岑鹤生',
            input_images: ['/media/assets/cen_in.png'],
            output_images: ['/media/assets/cen_out.png'],
          },
        ],
      },
    ]
    await flushPromises()

    // User bubble is expanded by default
    expect(wrapper.findAll('.creation-agent-panel__message-group.is-open')).toHaveLength(2)

    // Media comparison card renders both input reference image and output generated image
    const card = wrapper.get('.agent-media-card.has-comparison')
    expect(card.text()).toContain('岑鹤生')
    expect(card.text()).toContain('原图参考改图')
    expect(card.text()).toContain('输入图片')
    expect(card.text()).toContain('输出图片')
    const imgs = card.findAll('img').map(img => img.attributes('src'))
    expect(imgs).toEqual(['/media/assets/cen_in.png', '/media/assets/cen_out.png'])

    await card.get('button.agent-media-card__locate').trigger('click')
    await flushPromises()
    expect(push).toHaveBeenCalledWith({
      path: '/create/short-drama/manual/7',
      query: { chapter: 3, asset: 88, variant: undefined },
    })
  } finally {
    wrapper.unmount()
    delete document.documentElement.dataset.appTheme
  }
})

it('uploads script and image attachments from the plus menu, renders chips in dark/light themes, and submits them with the run', async () => {
  vi.mocked(api.upload)
    .mockResolvedValueOnce({ filename: 'ep2.txt', original_filename: '第2集新稿.txt', content_type: 'text/plain', file_path: '/media/uploads/ep2.txt', url: '/media/uploads/ep2.txt', message: 'ok' })
    .mockResolvedValueOnce({ filename: 'hero.png', original_filename: '男主定妆.png', content_type: 'image/png', file_path: '/media/uploads/hero.png', url: '/media/uploads/hero.png', message: 'ok' })

  document.documentElement.dataset.appTheme = 'dark'
  const pinia = createPinia()
  const wrapper = mount(CreationAgentPanel, { props: { projectId: 7, chapterId: 3 }, global: { plugins: [pinia] } })
  try {
    await flushPromises()
    const store = useCreationAgentStore(pinia)
    const sendSpy = vi.spyOn(store, 'send').mockResolvedValue(true)

    await wrapper.get('.agent-target-trigger').trigger('click')
    await flushPromises()

    const docInput = wrapper.get('input[accept=".txt,.md,.docx,.pdf"]')
    const scriptFile = new File(['第2集 新剧本内容'], '第2集新稿.txt', { type: 'text/plain' })
    Object.defineProperty(docInput.element, 'files', { value: [scriptFile], configurable: true })
    await docInput.trigger('change')
    await flushPromises()

    await wrapper.get('.agent-target-trigger').trigger('click')
    await flushPromises()
    const imgInput = wrapper.get('input[accept=".png,.jpg,.jpeg,.webp"]')
    const imgFile = new File([new Uint8Array([137, 80, 78, 71])], '男主定妆.png', { type: 'image/png' })
    Object.defineProperty(imgInput.element, 'files', { value: [imgFile], configurable: true })
    await imgInput.trigger('change')
    await flushPromises()

    document.documentElement.dataset.appTheme = 'light'
    await flushPromises()

    const chips = wrapper.findAll('.agent-context-chip.is-attachment')
    expect(chips).toHaveLength(2)
    expect(chips.map(c => c.text())).toEqual(['第2集新稿.txt', '男主定妆.png'])

    await wrapper.get('textarea[aria-label="创作要求"]').setValue('用这份稿子替换第 2 集并绑定男主参考图')
    await wrapper.get('[data-testid="sender"]').trigger('click')
    await flushPromises()

    expect(sendSpy).toHaveBeenCalledWith(expect.objectContaining({
      message: '用这份稿子替换第 2 集并绑定男主参考图',
      attachments: [
        { kind: 'document', name: '第2集新稿.txt', url: '/media/uploads/ep2.txt', mime_type: 'text/plain' },
        { kind: 'image', name: '男主定妆.png', url: '/media/uploads/hero.png', mime_type: 'image/png' },
      ],
    }))
    expect(wrapper.findAll('.agent-context-chip.is-attachment')).toHaveLength(0)
  } finally {
    wrapper.unmount()
    delete document.documentElement.dataset.appTheme
  }
})
