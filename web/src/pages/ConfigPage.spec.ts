import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import AppButton from '@/components/AppButton.vue'
import AppMultiSelect from '@/components/AppMultiSelect.vue'
import AppSelect from '@/components/AppSelect.vue'
import ConfigPage from './ConfigPage.vue'
import { api } from '@/api'
import { useAuthStore } from '@/features/auth/authStore'
import { notice } from '@/shared/notice'

vi.mock('@/shared/notice', () => ({ notice: { success: vi.fn(), error: vi.fn() } }))

function baseMocks() {
  vi.spyOn(api, 'enums').mockResolvedValue({
    data: {
      ai_task_type: [{ value: 1, label: '内容理解' }],
      image_model_type: [],
      video_model_type: [],
    },
  } as never)
  vi.spyOn(api, 'generationCapabilities').mockResolvedValue({
    data: { image: {}, video: {} },
  } as never)
}

function mountPage(pinia: Pinia) {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ path: '/settings', component: ConfigPage }],
  })
  return mount(ConfigPage, { global: { plugins: [pinia, router], components: { AppButton } } })
}

function teamAdminStore(): Pinia {
  const pinia = createPinia()
  setActivePinia(pinia)
  const store = useAuthStore(pinia)
  store.$patch({
    enabled: true,
    token: 't',
    user: { id: 1, username: 'admin', nickname: '', avatar_url: '', is_super_admin: false },
    memberships: [{ team_id: 9, team_name: '测试团队', role: 'admin' }],
    activeTeamId: 9,
  })
  return pinia
}

describe('reasoning parameter controls', () => {
  beforeEach(() => vi.restoreAllMocks())
  it.each(['official', 'studio_platform'])('saves arbitrary upstream values for %s models', async scope => {
    baseMocks()
    const pinia = createPinia()
    useAuthStore(pinia).$patch({ enabled: true, user: { id: 1, username: 'admin', is_super_admin: true, nickname: '', avatar_url: '' } })
    vi.spyOn(api, 'studioPlatform').mockResolvedValue({ code: 0, message: '', data: { connected: true, key_management_url: '' } })
    vi.spyOn(api, 'configs').mockResolvedValue({ data: { items: [{ id: 31, name: '推理模型', task_type: 7, task_types: [7],
      scope, model: 'configured', api_protocol: 'openai_compatible', base_url: 'https://upstream.invalid', api_key: 'fixture',
      is_active: true, concurrency: 1, thinking: 'enabled', reasoning_effort: null,
      pricing: { type: 'text', input_price_per_1m: 1, output_price_per_1m: 2 } }] } } as never)
    const update = vi.spyOn(api, 'updateConfig').mockResolvedValue({ data: {} } as never)
    const wrapper = mountPage(pinia)
    await flushPromises()
    await (scope === 'studio_platform' ? wrapper.findAll('.config-actions button').find(button => button.text() === '本地设置')! : wrapper.get('[aria-label="编辑配置"]')).trigger('click')
    const thinking = wrapper.get('input[name="model-thinking"]')
    const effort = wrapper.get('input[name="model-reasoning-effort"]')
    expect(thinking.element).toHaveValue('enabled')
    expect(thinking.attributes('list')).toBeTruthy()
    await thinking.setValue('low')
    await effort.setValue('provider-effort')
    await wrapper.get('form.model-modal').trigger('submit')
    await flushPromises()
    expect(update).toHaveBeenCalledWith(31, expect.objectContaining({ thinking: 'low', reasoning_effort: 'provider-effort' }))
    if (scope === 'studio_platform') expect(Object.keys(update.mock.calls[0]![1]).sort()).toEqual(['pricing', 'reasoning_effort', 'thinking'])
    wrapper.unmount()
  })
})

it.each([
  { theme: 'light', strict: true, inPrompt: false, initial: 'json_schema', next: 'json_schema_prompt' },
  { theme: 'dark', strict: true, inPrompt: true, initial: 'json_schema_prompt', next: 'text' },
  { theme: 'dark', strict: false, inPrompt: false, initial: 'text', next: 'json_schema' },
])('loads $initial and saves $next in $theme', async ({ theme, strict, inPrompt, initial, next }) => {
  document.documentElement.dataset.appTheme = theme
  baseMocks()
  vi.spyOn(api, 'configs').mockResolvedValue({ data: { items: [{ id: 32, name: '结构化模型', task_type: 7, task_types: [7],
    scope: 'team', team_id: 9, model: 'structured', api_protocol: 'openai_compatible', base_url: 'https://upstream.invalid', api_key: 'fixture',
    is_active: true, concurrency: 1, supports_json_output: true, supports_strict_output: strict, schema_in_prompt: inPrompt,
    pricing: { type: 'text', input_price_per_1m: 1, output_price_per_1m: 2 } }] } } as never)
  const update = vi.spyOn(api, 'updateConfig').mockResolvedValue({ data: {} } as never)
  const wrapper = mountPage(teamAdminStore())
  try {
    await flushPromises()
    await wrapper.get('[aria-label="编辑配置"]').trigger('click')
    const form = wrapper.get('form.model-modal')
    const format = form.findAllComponents(AppSelect).find((select: VueWrapper<InstanceType<typeof AppSelect>>) => select.props('ariaLabel') === '结构化输出')!
    expect(format.props('modelValue')).toBe(initial)
    expect(form.find('input[name="schema_in_prompt"]').exists()).toBe(false)
    format.vm.$emit('update:modelValue', next)
    form.findAllComponents(AppSelect).find((select: VueWrapper<InstanceType<typeof AppSelect>>) => select.props('ariaLabel') === '文本接口')!.vm.$emit('update:modelValue', 'responses')
    await form.trigger('submit')
    await flushPromises()
    expect(update).toHaveBeenCalledWith(32, expect.objectContaining({
      supports_json_output: next !== 'text', supports_strict_output: next !== 'text',
      schema_in_prompt: next === 'json_schema_prompt', text_api: 'responses',
    }))
  } finally {
    wrapper.unmount()
    delete document.documentElement.dataset.appTheme
  }
})

it('keeps platform connection unavailable without a super administrator session', async () => {
  baseMocks()
  vi.spyOn(api, 'configs').mockResolvedValue({ data: { items: [] } } as never)
  const status = vi.spyOn(api, 'studioPlatform')
  const pinia = createPinia()
  useAuthStore(pinia).$patch({ enabled: false })
  const wrapper = mountPage(pinia)
  await flushPromises()
  expect(wrapper.get('.model-header-actions').text()).toBe('添加模型')
  expect(status).not.toHaveBeenCalled()
  wrapper.unmount()
})

it.each(['light', 'dark'])('lets the studio owner toggle a synced model without exposing upstream edit actions in %s', async theme => {
  document.documentElement.dataset.appTheme = theme
  baseMocks()
  const pinia = teamAdminStore()
  useAuthStore(pinia).user!.is_super_admin = true
  const remote = { id: 77, name: '远程文本模型', scope: 'studio_platform', task_type: 7, task_types: [7],
    model: 'nv-77', is_active: true, concurrency: 1, pricing: { type: 'text', input_price_per_1m: 1, output_price_per_1m: 2 } }
  vi.spyOn(api, 'configs').mockImplementation(async () => ({ data: { items: [{ ...remote }] } }) as never)
  vi.spyOn(api, 'studioPlatform').mockResolvedValue({ data: { connected: false } } as never)
  const off = vi.spyOn(api, 'deactivateConfig').mockImplementation(async () => {
    remote.is_active = false
    return { data: { ...remote } } as never
  })
  const on = vi.spyOn(api, 'activateConfig').mockImplementation(async () => {
    remote.is_active = true
    return { data: { ...remote } } as never
  })
  const wrapper = mountPage(pinia)
  try {
    await flushPromises()
    const card = wrapper.get('.model-config-card')
    expect(card.text()).toContain('本地设置')
    expect(card.find('[aria-label="编辑配置"]').exists()).toBe(false)
    expect(card.find('[aria-label="删除配置"]').exists()).toBe(false)
    await card.get('[aria-label="停用模型 远程文本模型"]').trigger('click')
    await flushPromises()
    expect(off).toHaveBeenCalledWith(77)
    await wrapper.get('[aria-label="启用模型 远程文本模型"]').trigger('click')
    await flushPromises()
    expect(on).toHaveBeenCalledWith(77)
  } finally {
    wrapper.unmount()
    delete document.documentElement.dataset.appTheme
  }
})

it.each([{ superAdmin: false, deployment: 'studio' as const }, { superAdmin: true, deployment: 'platform' as const }])('keeps synced model toggles unavailable for $deployment super=$superAdmin', async ({ superAdmin, deployment }) => {
  baseMocks()
  const pinia = teamAdminStore()
  const auth = useAuthStore(pinia)
  auth.user!.is_super_admin = superAdmin
  auth.deploymentRole = deployment
  vi.spyOn(api, 'configs').mockResolvedValue({ data: { items: [{ id: 77, name: 'Remote', scope: 'studio_platform', task_type: 7, task_types: [7], model: 'nv-77', is_active: true, concurrency: 1 }] } } as never)
  const wrapper = mountPage(pinia)
  try {
    await flushPromises()
    expect(wrapper.get('.config-actions').text()).toBe('只读')
  } finally { wrapper.unmount() }
})

it('blocks repeated toggle requests while saving and recovers after a failed toggle', async () => {
  baseMocks()
  const pinia = teamAdminStore()
  useAuthStore(pinia).user!.is_super_admin = true
  vi.spyOn(api, 'studioPlatform').mockResolvedValue({ data: { connected: false } } as never)
  vi.spyOn(api, 'configs').mockResolvedValue({ data: { items: [{ id: 77, name: 'Remote', scope: 'studio_platform', task_type: 7, task_types: [7], model: 'nv-77', is_active: true, concurrency: 1 }] } } as never)
  let rejectRequest: ((error: Error) => void) | undefined
  const off = vi.spyOn(api, 'deactivateConfig').mockImplementation(() => new Promise((_resolve, reject) => { rejectRequest = reject }))
  const wrapper = mountPage(pinia)
  try {
    await flushPromises()
    const button = wrapper.get('[aria-label="停用模型 Remote"]')
    await button.trigger('click')
    await button.trigger('click')
    expect(off).toHaveBeenCalledOnce()
    expect(button.attributes('aria-busy')).toBe('true')
    expect(button.attributes('disabled')).toBeDefined()
    rejectRequest?.(new Error('操作失败'))
    await flushPromises()
    expect(notice.error).toHaveBeenCalledWith('操作失败')
    expect(button.attributes('disabled')).toBeUndefined()
  } finally { wrapper.unmount() }
})

it.each(['light', 'dark'])('defaults a new text model to the creation purpose without claiming strict support in %s', async theme => {
  document.documentElement.dataset.appTheme = theme
  baseMocks()
  vi.spyOn(api, 'configs').mockResolvedValue({ data: { items: [] } } as never)
  const wrapper = mountPage(teamAdminStore())
  try {
    await flushPromises()
    await wrapper.findAll('.model-header-actions button').find(button => button.text() === '添加模型')!.trigger('click')
    const form = wrapper.get('form.model-modal')
    expect(form.getComponent(AppMultiSelect).props('modelValue')).toEqual(['7'])
    expect(form.text()).toContain('剧本、设定和分镜文本使用「创作助手」用途')
    const format = form.findAllComponents(AppSelect).find((select: VueWrapper<InstanceType<typeof AppSelect>>) => select.props('ariaLabel') === '结构化输出')!
    expect(format.props('modelValue')).toBe('text')
    expect(format.props('options')).toEqual([
      { value: 'text', label: '不支持' },
      { value: 'json_schema', label: 'JSON Schema' },
      { value: 'json_schema_prompt', label: 'JSON Schema（兼容模式）' },
    ])
  } finally {
    wrapper.unmount()
    delete document.documentElement.dataset.appTheme
  }
})

it('opens platform connection and account in dialogs outside the model layout', async () => {
  baseMocks()
  vi.spyOn(api, 'configs').mockResolvedValue({ data: { items: [] } } as never)
  vi.spyOn(api, 'studioPlatform').mockResolvedValue({ code: 0, message: '', data: { connected: false, key_management_url: 'https://platform.example/#/platform/keys' } })
  const connect = vi.spyOn(api, 'connectStudioPlatform').mockRejectedValueOnce(new Error('连接失败'))
    .mockResolvedValueOnce({ code: 0, message: '', data: { synced: 1 } })
  const pinia = createPinia()
  useAuthStore(pinia).$patch({ enabled: true, user: { id: 1, username: 'admin', is_super_admin: true, nickname: '', avatar_url: '' } })
  const wrapper = mountPage(pinia)
  try {
    await flushPromises()
    expect(wrapper.find('.model-category-grid').exists()).toBe(true)
    expect(document.body.querySelector('.platform-connection')).toBeNull()
    const click = async (label: string) => wrapper.findAll('.model-header-actions button').find(button => button.text() === label)!.trigger('click')
    await click('连接开放平台')
    await flushPromises()
    const form = document.body.querySelector<HTMLFormElement>('.platform-connection')!
    const help = form.querySelector('#studio-platform-key-help')!
    expect(help.textContent).toContain('猫影工作台')
    expect(help.querySelector('a')?.getAttribute('href')).toBe('https://platform.example/#/platform/keys')
    const key = form.querySelector('input')!
    expect(key.getAttribute('aria-describedby')).toBe(help.id)
    key.value = 'nv_test'
    key.dispatchEvent(new Event('input', { bubbles: true }))
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }))
    await flushPromises()
    expect(form.querySelector('[role="alert"]')?.textContent).toBe('连接失败')
    expect(key.value).toBe('nv_test')
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }))
    await flushPromises()
    expect(connect).toHaveBeenLastCalledWith('nv_test')
    expect(key.value).toBe('')
    await click('平台账户')
    await flushPromises()
    expect(document.body.querySelector('.platform-account-settings')).not.toBeNull()
    expect(wrapper.find('.platform-account-settings').exists()).toBe(false)
  } finally {
    wrapper.unmount()
  }
})

it.each(['light', 'dark'])('GPT Image 型号按 1K/2K/4K 分辨率计价，并保留自定义渠道（%s）', async theme => {
  document.documentElement.dataset.appTheme = theme
  baseMocks()
  const models = ['gpt_image_2', 'gpt_image_2_5', 'gpt_image_2_6', 'gpt_image_2_6_sunburst', 'gpt_image_2_6_flare']
  vi.mocked(api.enums).mockResolvedValue({ data: { ai_task_type: [{ value: 2, label: '参考图' }],
    image_model_type: models.map(value => ({ value, label: value })), video_model_type: [] } } as never)
  vi.mocked(api.generationCapabilities).mockResolvedValue({ data: { image: Object.fromEntries(models.map(model => [model, ['1K', '2K', '4K']])),
    image_protocols: { ...Object.fromEntries(models.map(model => [model, ['openai_compatible']])),
      seedream_5_lite: ['volcengine_ark', 'openrouter_compatible'] }, video: {} } } as never)
  vi.spyOn(api, 'configs').mockResolvedValue({ data: { items: [] } } as never)
  let rejectSave: (error: Error) => void = () => {}
  const create = vi.spyOn(api, 'createConfig').mockImplementationOnce(() => new Promise((_resolve, reject) => { rejectSave = reject }))
    .mockResolvedValue({ data: {} } as never)
  const wrapper = mountPage(createPinia())
  await flushPromises()
  await wrapper.get('.model-category-card.is-image').trigger('click')
  expect(wrapper.find('.model-empty-state').exists()).toBe(true)
  await wrapper.get('.model-config-section header button').trigger('click')
  await wrapper.get('input[name="model-config-name"]').setValue('我的生图渠道')
  await wrapper.get('input[name="model-service-base-url"]').setValue('https://custom.example/proxy/v1')
  await wrapper.get('input[name="model-service-api-key"]').setValue('test-key')
  await wrapper.get('input[name="model-id"]').setValue('supplier-model-alias')
  const modelSelect = wrapper.findAllComponents(AppSelect).find(item => item.props('ariaLabel') === '生图模型类型')!
  for (const model of models) {
    modelSelect.vm.$emit('update:modelValue', model)
    await flushPromises()
    expect(wrapper.findAll('.pricing-editor .pricing-grid label').slice(0, 3).map(label => label.text())).toEqual(['清晰度 1K', '清晰度 2K', '清晰度 4K'])
    const protocol = wrapper.findAllComponents(AppSelect).find(item => item.props('ariaLabel') === '接口协议')!
    expect(protocol.props('modelValue')).toBe('openai_compatible')
    expect(protocol.props('options')).toHaveLength(1)
  }
  modelSelect.vm.$emit('update:modelValue', 'seedream_5_lite')
  await flushPromises()
  expect(wrapper.findAllComponents(AppSelect).find(item => item.props('ariaLabel') === '接口协议')!.props('modelValue')).toBe('volcengine_ark')
  modelSelect.vm.$emit('update:modelValue', 'gpt_image_2_6_flare')
  await flushPromises()
  await wrapper.get('form.model-modal').trigger('submit')
  expect(create).not.toHaveBeenCalled()
  expect(notice.error).toHaveBeenCalledWith('请配置全部清晰度档位的输出图单价')
  for (const [index, price] of [0.06, 0.08, 0.16].entries()) {
    await wrapper.findAll('.pricing-editor .pricing-grid label').at(index)!.get('input').setValue(price)
  }
  await modelSelect.get('button').trigger('mouseenter')
  await modelSelect.get('button').trigger('focus')
  await modelSelect.get('button').trigger('keydown', { key: 'ArrowDown' })
  expect(document.querySelector('[role="listbox"][aria-label="生图模型类型"]')).not.toBeNull()
  await modelSelect.get('button').trigger('keydown', { key: 'Escape' })
  await wrapper.get('form.model-modal').trigger('submit')
  expect(wrapper.get('button[type="submit"]').attributes('disabled')).toBeDefined()
  expect(wrapper.get('button[type="submit"]').attributes('aria-busy')).toBe('true')
  rejectSave(new Error('渠道保存失败'))
  await flushPromises()
  expect(notice.error).toHaveBeenCalledWith('渠道保存失败')
  expect(wrapper.find('form.model-modal').exists()).toBe(true)
  expect(wrapper.get('button[type="submit"]').attributes('disabled')).toBeUndefined()
  await wrapper.get('form.model-modal').trigger('submit')
  await flushPromises()
  expect(create).toHaveBeenLastCalledWith(expect.objectContaining({ image_model_type: 'gpt_image_2_6_flare',
    base_url: 'https://custom.example/proxy/v1', model: 'supplier-model-alias', api_protocol: 'openai_compatible',
    pricing: expect.objectContaining({ prices: { '1K': 0.06, '2K': 0.08, '4K': 0.16 } }) }))
  expect(wrapper.find('form.model-modal').exists()).toBe(false)
  wrapper.unmount()
  delete document.documentElement.dataset.appTheme
})

it.each(['light', 'dark'])('旧质量单价需要手动填写分辨率单价，不自动换算（%s）', async theme => {
  document.documentElement.dataset.appTheme = theme
  baseMocks()
  vi.mocked(api.generationCapabilities).mockResolvedValue({ data: { image: { gpt_image_2: ['1K', '2K', '4K'] },
    image_protocols: { gpt_image_2: ['openai_compatible'] }, video: {} } } as never)
  vi.spyOn(api, 'configs').mockResolvedValue({ data: { items: [{ id: 12, name: 'GPT Image 2', task_type: 2,
    task_types: [2], image_model_type: 'gpt_image_2', model: 'gpt-image-2', api_protocol: 'openai_compatible',
    base_url: 'https://custom.example/v1', api_key: 'test', is_active: true, concurrency: 1,
    pricing: { type: 'image', prices: { low: 0.06, medium: 0.08, high: 0.16 } } }] } } as never)
  const update = vi.spyOn(api, 'updateConfig').mockResolvedValue({ data: {} } as never)
  const wrapper = mountPage(createPinia())
  await flushPromises()
  await wrapper.get('.model-category-card.is-image').trigger('click')
  await wrapper.get('[aria-label="编辑配置"]').trigger('click')
  const prices = wrapper.findAll('.pricing-editor .pricing-grid label').slice(0, 3)
  expect(prices.map(item => item.text())).toEqual(['清晰度 1K', '清晰度 2K', '清晰度 4K'])
  expect(prices.map(item => item.get<HTMLInputElement>('input').element.value)).toEqual(['', '', ''])
  await wrapper.get('form.model-modal').trigger('submit')
  expect(update).not.toHaveBeenCalled()
  expect(notice.error).toHaveBeenCalledWith('请配置全部清晰度档位的输出图单价')
  for (const [index, price] of [0, 0.2, 0.4].entries()) await prices[index]!.get('input').setValue(price)
  await wrapper.get('form.model-modal').trigger('submit')
  await flushPromises()
  expect(update).toHaveBeenCalledWith(12, expect.objectContaining({
    pricing: expect.objectContaining({ prices: { '1K': 0, '2K': 0.2, '4K': 0.4 } }),
  }))
  wrapper.unmount()
  delete document.documentElement.dataset.appTheme
})

describe('ConfigPage 平台配置仅超管可见', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.restoreAllMocks()
  })

  it.each(['light', 'dark'])('超管切到团队后仍可编辑平台模型（%s）', async theme => {
    document.documentElement.dataset.appTheme = theme
    baseMocks()
    const pinia = teamAdminStore()
    const auth = useAuthStore(pinia)
    auth.user!.is_super_admin = true
    auth.deploymentRole = 'platform'
    vi.spyOn(api, 'configs').mockResolvedValue({ data: { items: [{
      id: 1, name: '平台模型', scope: 'official', task_type: 1, task_types: [1],
      api_protocol: 'openai_compatible', model: 'model', concurrency: 1, is_active: true,
    }] } } as never)
    const wrapper = mountPage(pinia)
    await flushPromises()
    expect(wrapper.find('.model-source-banner').exists()).toBe(false)
    expect(wrapper.get('[aria-label="编辑配置"]').isVisible()).toBe(true)
    expect(wrapper.find('.official-badge').exists()).toBe(false)
    wrapper.unmount()
    delete document.documentElement.dataset.appTheme
  })

  it.each(['light', 'dark'])('配置卡片隐藏服务来源，地址仅在编辑表单中显示并保留（%s）', async theme => {
    document.documentElement.dataset.appTheme = theme
    baseMocks()
    const baseUrl = 'https://private-gateway.example.test/internal/v1'
    const categories = [
      { id: 'llm', task: 1 }, { id: 'image', task: 2 }, { id: 'video', task: 4 },
      { id: 'enhancement', task: 8 }, { id: 'asr', task: 9 },
    ]
    const items = categories.map((category, index) => ({
      id: index + 1, name: `配置 ${category.id}`, task_type: category.task, task_types: [category.task],
      model: 'configured-model', base_url: baseUrl, api_key: 'test-only-key', api_protocol: 'unified_video',
      video_model_type: category.id === 'video' ? 'seedance_2_5' : null,
      is_active: index % 2 === 0, concurrency: 10, scope: 'official',
    }))
    vi.spyOn(api, 'configs').mockResolvedValue({ data: { items } } as never)
    const update = vi.spyOn(api, 'updateConfig').mockResolvedValue({ data: {} } as never)
    const wrapper = mountPage(createPinia())
    await flushPromises()
    for (const category of categories) {
      await wrapper.get(`.model-category-card.is-${category.id}`).trigger('click')
      const card = wrapper.get('.model-config-card')
      expect(card.text()).toContain(`配置 ${category.id}`)
      expect(card.text()).toContain('configured-model')
      expect(card.html()).not.toContain('private-gateway.example.test')
      expect(card.html()).not.toContain(baseUrl)
      expect(card.html()).not.toContain('test-only-key')
      expect(card.find('.config-metadata .lucide-server').exists()).toBe(false)
    }
    await wrapper.get('.model-category-card.is-video').trigger('click')
    await wrapper.get('[aria-label="编辑配置"]').trigger('click')
    expect(wrapper.get<HTMLInputElement>('input[name="model-service-base-url"]').element.value).toBe(baseUrl)
    await wrapper.get('form.model-modal').trigger('submit')
    await flushPromises()
    expect(update).toHaveBeenCalledWith(3, expect.objectContaining({ base_url: baseUrl, api_key: 'test-only-key' }))
    expect(wrapper.find('form.model-modal').exists()).toBe(false)
    expect(wrapper.get('.model-config-card').html()).not.toContain('private-gateway.example.test')
    wrapper.unmount()
    delete document.documentElement.dataset.appTheme
  })

  it.each(['light', 'dark'])('保留缓存价并独立调整倍率，官方价使用后台配置（%s）', async (theme) => {
    document.documentElement.dataset.theme = theme
    baseMocks()
    vi.mocked(api.generationCapabilities).mockResolvedValue({ data: { image: {}, video: {}, text_pricing: {
      'deepseek-flash': { type: 'text', currency: 'CNY', input_price_per_1m: 2, cache_input_price_per_1m: 0.04, output_price_per_1m: 8 },
    } } } as never)
    vi.spyOn(api, 'configs').mockResolvedValue({ data: { items: [{
      id: 1, name: 'DeepSeek', task_type: 7, task_types: [7], model: 'deepseek-flash', base_url: 'https://test.invalid',
      api_key: 'test', api_protocol: 'openai_compatible', concurrency: 1, is_active: false,
      pricing: { type: 'text', currency: 'CNY', input_price_per_1m: 12, output_price_per_1m: 24, cache_input_price_per_1m: 0.15, discount: 1.5 },
    }], pagination: { total: 1, page: 1, page_size: 100, pages: 1 } } } as never)
    const update = vi.spyOn(api, 'updateConfig').mockResolvedValue({ data: {} } as never)
    const wrapper = mountPage(createPinia())
    await flushPromises()
    await wrapper.get('[aria-label="编辑配置"]').trigger('click')
    const cache = wrapper.get<HTMLInputElement>('[aria-describedby="cache-price-hint"]')
    expect(cache.element.value).toBe('0.15')
    expect(wrapper.get('#cache-price-hint').text()).toContain('填 0')
    await wrapper.findAll('button').find(button => button.text() === '填入官方基准价')!.trigger('click')
    expect(cache.element.value).toBe('0.04')
    await wrapper.get('form.model-modal').trigger('submit')
    await flushPromises()
    expect(update).toHaveBeenCalledWith(1, expect.objectContaining({ pricing: expect.objectContaining({
      input_price_per_1m: 2, cache_input_price_per_1m: 0.04, output_price_per_1m: 8, discount: 1.5,
    }) }))
    wrapper.unmount()
    delete document.documentElement.dataset.theme
  })

  it.each([['1.125', 1.125], ['１。２５', 1.25], ['0.005', 0.005]] as const)(
    '按输入的小数倍率保存 %s，并拒绝无效倍率', async (input, expected) => {
      baseMocks()
      vi.spyOn(api, 'configs').mockResolvedValue({ data: { items: [] } } as never)
      const save = vi.spyOn(api, 'createConfig').mockResolvedValue({ data: {} } as never)
      const wrapper = mountPage(createPinia())
      try {
        await flushPromises()
        await wrapper.get('.model-config-section button').trigger('click')
        const multiplier = wrapper.get<HTMLInputElement>('input[name="billing-multiplier"]')
        const form = wrapper.get('form.model-modal')
        for (const invalid of ['', '0', '-1', '1..2', '0x10', '1e999']) {
          await multiplier.setValue(invalid)
          await form.trigger('submit')
          expect(save).not.toHaveBeenCalled()
        }
        await multiplier.setValue('1.')
        expect(multiplier.element.value).toBe('1.')
        await multiplier.setValue(input)
        await form.trigger('submit')
        expect(save).toHaveBeenCalledWith(expect.objectContaining({
          pricing: expect.objectContaining({ discount: expected }),
        }))
      } finally {
        wrapper.unmount()
      }
    },
  )

  it.each(['', '0', '0.001'])('任意文本模型保存可选缓存价 %s 并显示失败/加载反馈', async (value) => {
    baseMocks()
    vi.spyOn(api, 'configs').mockResolvedValue({ data: { items: [], pagination: { total: 0, page: 1, page_size: 100, pages: 0 } } } as never)
    let rejectSave: (error: Error) => void = () => {}
    const create = vi.spyOn(api, 'createConfig').mockImplementation(() => new Promise((_resolve, reject) => { rejectSave = reject }))
    const wrapper = mountPage(createPinia())
    await flushPromises()
    await wrapper.get('.model-config-section button').trigger('click')
    await wrapper.get('input[name="model-config-name"]').setValue('Other model')
    await wrapper.get('input[name="model-service-base-url"]').setValue('https://test.invalid')
    await wrapper.get('input[name="model-service-api-key"]').setValue('test')
    await wrapper.get('input[name="model-id"]').setValue('another-provider-model')
    expect(wrapper.text()).not.toContain('填入官方基准价')
    await wrapper.get('[aria-describedby="cache-price-hint"]').setValue(value)
    await wrapper.get('form.model-modal').trigger('submit')
    expect(wrapper.get('button[type="submit"]').attributes('disabled')).toBeDefined()
    const saved = create.mock.calls[0]![0].pricing!
    if (value === '') expect(saved).not.toHaveProperty('cache_input_price_per_1m')
    else expect(saved.cache_input_price_per_1m).toBe(Number(value))
    rejectSave(new Error('Save failed'))
    await flushPromises()
    expect(notice.error).toHaveBeenCalledWith('Save failed')
    expect(wrapper.find('form.model-modal').exists()).toBe(true)
    expect(wrapper.get('button[type="submit"]').attributes('disabled')).toBeUndefined()
    wrapper.unmount()
  })

  it('creates MediaKit processing configuration with server-provided minute prices', async () => {
    baseMocks()
    vi.mocked(api.generationCapabilities).mockResolvedValue({ data: { image: {}, video: {}, media_processing: {
      base_url: 'https://mediakit.cn-beijing.volces.com', model: 'enhance-video-generative', api_protocol: 'volcengine_mediakit',
      processing_options: { poll_seconds: 15, input_short_side_min: 360 },
      pricing: { type: 'media_processing', currency: 'CNY', billing_unit: 'minute', tiers: [
        { short_side_max: 1080, fps_max: 30, price: 5 }, { short_side_max: 1080, fps_max: 60, price: 10 },
        { short_side_max: 1080, fps_max: 120, price: 20 },
      ] },
    } } } as never)
    vi.spyOn(api, 'configs').mockResolvedValue({ data: { items: [] } } as never)
    const createConfig = vi.spyOn(api, 'createConfig').mockResolvedValue({ data: {} } as never)
    const wrapper = mountPage(teamAdminStore())
    await flushPromises()
    await wrapper.get('.model-category-card.is-enhancement').trigger('click')
    await wrapper.get('.model-config-section > header button').trigger('click')
    expect((wrapper.get('input[name="model-service-base-url"]').element as HTMLInputElement).value).toBe('https://mediakit.cn-beijing.volces.com')
    expect(wrapper.text()).toContain('增强费用（元 / 输出分钟）')
    await wrapper.get('input[name="model-config-name"]').setValue('团队画质增强')
    await wrapper.get('input[name="model-service-api-key"]').setValue('test-only-key')
    await wrapper.get('form.model-modal').trigger('submit')
    await flushPromises()
    expect(createConfig).toHaveBeenCalledWith(expect.objectContaining({
      task_type: 8, task_types: [8], api_protocol: 'volcengine_mediakit', model: 'enhance-video-generative',
      processing_options: expect.objectContaining({ poll_seconds: 15 }),
      pricing: expect.objectContaining({ type: 'media_processing', billing_unit: 'minute', tiers: expect.arrayContaining([
        { short_side_max: 1080, fps_max: 30, price: 5 },
      ]) }),
    }))
  })

  it('团队管理员只看到本团队配置，并提示未配置时使用平台模型', async () => {
    baseMocks()
    vi.spyOn(api, 'configs').mockResolvedValue({
      data: {
        items: [
          { id: 2, name: '团队自建模型', scope: 'team', team_id: 9, task_type: 1, task_types: [1], base_url: 'https://y/v1', api_key: 'team-key', model: 'm2', api_protocol: 'openai_compatible', is_active: false, concurrency: 1, supports_json_output: false, created_at: '', updated_at: '' },
        ],
        pagination: { total: 1, page: 1, page_size: 100, pages: 1 },
      },
    } as never)

    const wrapper = mountPage(teamAdminStore())
    await flushPromises()

    expect(wrapper.text()).toContain('本团队已配置 1 个模型')
    expect(wrapper.text()).toContain('费用从团队余额扣除')
    expect(wrapper.text()).not.toContain('官方文本模型')
    const card = wrapper.find('.model-config-card')
    expect(card.find('[aria-label="删除配置"]').exists()).toBe(true)
  })

  it('未配置团队模型时提示使用平台模型', async () => {
    baseMocks()
    vi.spyOn(api, 'configs').mockResolvedValue({
      data: { items: [], pagination: { total: 0, page: 1, page_size: 100, pages: 0 } },
    } as never)

    const wrapper = mountPage(teamAdminStore())
    await flushPromises()

    expect(wrapper.text()).toContain('尚未配置团队模型')
    expect(wrapper.text()).toContain('费用从团队余额扣除')
  })

  it('平台已配置可用模型时，团队模型配置页展示平台就绪状态而非尚未启用', async () => {
    baseMocks()
    vi.spyOn(api, 'configs').mockResolvedValue({
      data: { items: [], pagination: { total: 0, page: 1, page_size: 100, pages: 0 } },
    } as never)
    vi.spyOn(api, 'platformModelSummary').mockResolvedValue({
      code: 0,
      message: 'ok',
      data: {
        team_model_config_enabled: true,
        official_active_count: 3,
        official_active_task_groups: [[1, 3, 5, 6, 7], [1, 3, 5, 6, 7], [2]],
      },
    })

    const wrapper = mountPage(teamAdminStore())
    await flushPromises()

    expect(wrapper.text()).toContain('当前已默认使用平台模型，无需额外配置')
    expect(wrapper.text()).toContain('使用平台模型 · 2 个可用')
    expect(wrapper.text()).toContain('使用平台模型 · 1 个可用')
    expect(wrapper.text()).toContain('平台已启用 2 个LLM 大模型，可直接使用')
    expect(wrapper.text()).toContain('添加团队自建配置（可选）')
  })

  it('超管关闭允许团队自配模型后，团队视图只读展示平台统一托管且隐藏添加按钮', async () => {
    baseMocks()
    vi.spyOn(api, 'configs').mockResolvedValue({
      data: { items: [], pagination: { total: 0, page: 1, page_size: 100, pages: 0 } },
    } as never)
    vi.spyOn(api, 'platformModelSummary').mockResolvedValue({
      code: 0,
      message: 'ok',
      data: {
        team_model_config_enabled: false,
        official_active_count: 1,
        official_active_task_groups: [[1, 3, 5, 6, 7]],
      },
    })

    const wrapper = mountPage(teamAdminStore())
    await flushPromises()

    expect(wrapper.text()).toContain('当前由平台统一托管模型配置')
    expect(wrapper.text()).toContain('使用平台模型 · 1 个可用')
    expect(wrapper.text()).not.toContain('添加模型')
    expect(wrapper.text()).not.toContain('添加第一个配置')
    expect(wrapper.text()).not.toContain('添加团队自建配置')
  })

  it('超管看到平台/团队配置徽章并可管理', async () => {
    baseMocks()
    vi.spyOn(api, 'configs').mockResolvedValue({
      data: {
        items: [
          { id: 1, name: '官方文本模型', scope: 'official', team_id: null, task_type: 1, task_types: [1, 3, 5], base_url: 'https://x/v1', api_key: 'k', model: 'm1', api_protocol: 'openai_compatible', is_active: true, concurrency: 1, supports_json_output: true, created_at: '', updated_at: '' },
          { id: 2, name: '团队自建模型', scope: 'team', team_id: 9, task_type: 1, task_types: [1], base_url: 'https://y/v1', api_key: 'team-key', model: 'm2', api_protocol: 'openai_compatible', is_active: false, concurrency: 1, supports_json_output: false, created_at: '', updated_at: '' },
        ],
        pagination: { total: 2, page: 1, page_size: 100, pages: 1 },
      },
    } as never)
    const pinia = createPinia()
    setActivePinia(pinia)
    const store = useAuthStore(pinia)
    store.$patch({
      enabled: true,
      token: 't',
      user: { id: 9, username: 'boss', nickname: '', avatar_url: '', is_super_admin: true },
      memberships: [],
      activeTeamId: null,
    })

    const wrapper = mountPage(pinia)
    await flushPromises()

    expect(wrapper.find('.model-source-banner').exists()).toBe(false)
    const cards = wrapper.findAll('.model-config-card')
    expect(cards).toHaveLength(2)
    expect(cards[0].text()).toContain('平台配置')
    expect(cards[1].text()).toContain('团队配置')
    expect(cards[0].find('[aria-label="删除配置"]').exists()).toBe(true)
  })

  it('将重制拆解作为可选择的 LLM 能力用途保存', async () => {
    baseMocks()
    vi.mocked(api.enums).mockResolvedValue({
      data: {
        ai_task_type: [
          { value: 1, label: '提取任务' },
          { value: 3, label: '生成分镜' },
          { value: 5, label: '项目分析' },
          { value: 6, label: '重制' },
        ],
        image_model_type: [],
        video_model_type: [],
      },
    } as never)
    vi.spyOn(api, 'configs').mockResolvedValue({
      data: { items: [], pagination: { total: 0, page: 1, page_size: 100, pages: 0 } },
    } as never)
    const createConfig = vi.spyOn(api, 'createConfig').mockResolvedValue({ data: {} } as never)

    const pinia = createPinia()
    setActivePinia(pinia)
    const wrapper = mountPage(pinia)
    await flushPromises()

    await wrapper.get('.model-config-section button').trigger('click')
    const capabilitySelect = wrapper.getComponent(AppMultiSelect)
    expect(capabilitySelect.props('options')).toContainEqual({ value: '6', label: '重制' })
    capabilitySelect.vm.$emit('update:modelValue', ['1', '6'])
    await wrapper.get('input[name="model-config-name"]').setValue('重制理解模型')
    await wrapper.get('input[name="model-service-base-url"]').setValue('https://model.example.com/v1')
    await wrapper.get('input[name="model-service-api-key"]').setValue('test-key')
    await wrapper.get('input[name="model-id"]').setValue('remake-model')
    await wrapper.get('form.model-modal').trigger('submit')
    await flushPromises()

    expect(createConfig).toHaveBeenCalledWith(expect.objectContaining({
      task_type: 1,
      task_types: [1, 6],
    }))
  })

  it('选择 MiniMax H3 时填入官方端点、模型名和协议', async () => {
    baseMocks()
    vi.mocked(api.enums).mockResolvedValue({
      data: {
        ai_task_type: [{ value: 4, label: '视频生成' }],
        image_model_type: [],
        video_model_type: [
          { value: 'seedance_2', name: 'seedance_2', label: 'Doubao Seedance 2.0' },
          { value: 'minimax_h3', name: 'minimax_h3', label: 'MiniMax H3' },
        ],
      },
    } as never)
    vi.mocked(api.generationCapabilities).mockResolvedValue({
      data: {
        image: {},
        video: { seedance_2: ['720p'], minimax_h3: ['768P', '2K'] },
        video_pricing: {
          minimax_h3: {
            type: 'video',
            currency: 'CNY',
            billing_unit: 'second',
            prices: { '768P': 0.5, '2K': 0.8 },
            video_reference_prices: { '768P': 0.5, '2K': 0.8 },
            input_image: { first_free: 5, price_per_image: 0.2 },
          },
        },
      },
    } as never)
    vi.spyOn(api, 'configs').mockResolvedValue({
      data: { items: [], pagination: { total: 0, page: 1, page_size: 100, pages: 0 } },
    } as never)

    const pinia = createPinia()
    setActivePinia(pinia)
    const wrapper = mountPage(pinia)
    await flushPromises()

    await wrapper.get('.model-category-card.is-video').trigger('click')
    await wrapper.get('.model-config-section button').trigger('click')
    const videoTypeSelect = wrapper.findAllComponents(AppSelect).find(item => item.props('ariaLabel') === '视频模型类型')
    expect(videoTypeSelect).toBeTruthy()
    videoTypeSelect!.vm.$emit('update:modelValue', 'minimax_h3')
    await flushPromises()

    expect((wrapper.get('input[name="model-service-base-url"]').element as HTMLInputElement).value).toBe('https://api.minimaxi.com')
    expect((wrapper.get('input[name="model-id"]').element as HTMLInputElement).value).toBe('MiniMax-H3')
    expect(wrapper.get('[aria-label="视频接口协议"]').text()).toBe('MiniMax 官方')
    expect(wrapper.text()).toContain('/v2/video_generation')
    expect(wrapper.text()).toContain('生成视频（元 / 秒）')
    expect(wrapper.text()).toContain('输入音频免费')
    const pricingInputs = wrapper.findAll('.pricing-editor input[type="number"]')
    expect(pricingInputs.some(input => (input.element as HTMLInputElement).value === '0.5')).toBe(true)
    expect(pricingInputs.some(input => (input.element as HTMLInputElement).value === '0.8')).toBe(true)
    expect(pricingInputs.some(input => (input.element as HTMLInputElement).value === '5')).toBe(true)
    expect(pricingInputs.some(input => (input.element as HTMLInputElement).value === '0.2')).toBe(true)
  })
})

it('enables higher output tiers from server presets while preserving existing configured prices', async () => {
  baseMocks()
  const rates = [30, 60, 120].map((fps, index) => ({ short_side_max: 1080, fps_max: fps, price: 7 * 2 ** index }))
  const higher = [30, 60, 120].map((fps, index) => ({ short_side_max: 1440, fps_max: fps, price: 10 * 2 ** index }))
  vi.mocked(api.generationCapabilities).mockResolvedValue({ data: { image: {}, video: {}, media_processing: {
    base_url: 'https://mediakit.example', model: 'enhance-video-generative', api_protocol: 'volcengine_mediakit',
    processing_options: { output_resolutions: ['1080p','2k'] }, resolutions: [{ value: '1080p', short_side: 1080 }, { value: '2k', short_side: 1440 }],
    pricing: { type: 'media_processing', currency: 'CNY', billing_unit: 'minute', tiers: [...rates, ...higher] },
  } } } as never)
  vi.spyOn(api, 'configs').mockResolvedValue({ data: { items: [{ id: 12, name: '增强服务', task_type: 8, task_types: [8],
    scope: 'team', team_id: 9, model: 'enhance-video-generative', base_url: 'https://mediakit.example', api_key: 'test-only', api_protocol: 'volcengine_mediakit',
    concurrency: 1, processing_options: {}, pricing: { type: 'media_processing', currency: 'CNY', billing_unit: 'minute', tiers: rates } }] } } as never)
  const update = vi.spyOn(api, 'updateConfig').mockResolvedValue({ data: {} } as never)
  const wrapper = mountPage(teamAdminStore()); await flushPromises()
  await wrapper.get('.model-category-card.is-enhancement').trigger('click')
  await wrapper.get('[aria-label="编辑配置"]').trigger('click')
  const input = wrapper.findAll('.enhancement-resolution-options label').find(item => item.text() === '2K')!.get('input')
  expect(wrapper.text()).not.toContain('本地成片通过MediaKit临时上传读取')
  expect(wrapper.text()).not.toContain('默认价格来自后台能力配置')
  await input.setValue(true); await input.setValue(false); await input.setValue(true)
  await wrapper.get('form.model-modal').trigger('submit'); await flushPromises()
  expect(update).toHaveBeenCalledWith(12, expect.objectContaining({ processing_options: { output_resolutions: ['1080p','2k'] },
    pricing: expect.objectContaining({ tiers: [...rates,...higher] }) }))
  wrapper.unmount()
})

it('固定选项使用共享选择器，思考参数支持自定义输入', async () => {
  baseMocks()
  vi.mocked(api.enums).mockResolvedValue({
    data: {
      ai_task_type: [{ value: 1, label: '内容理解' }],
      image_model_type: [{ value: 'seedream_5_lite', label: 'Doubao Seedream 5.0 Lite' }],
      video_model_type: [{ value: 'minimax_h3', label: 'MiniMax H3' }],
    },
  } as never)
  vi.spyOn(api, 'configs').mockResolvedValue({ data: { items: [] } } as never)

  const pinia = createPinia()
  setActivePinia(pinia)
  const wrapper = mountPage(pinia)
  await flushPromises()

  const openModal = async (category: string) => {
    await wrapper.get(`.model-category-card.is-${category}`).trigger('click')
    await wrapper.get('.model-config-section button').trigger('click')
    await flushPromises()
  }
  const closeModal = async () => {
    await wrapper.get('.model-modal header [aria-label="关闭"]').trigger('click')
    await flushPromises()
  }
  const selectorLabels = () => wrapper.findAllComponents(AppSelect).map(item => item.props('ariaLabel'))

  await openModal('llm')
  expect(wrapper.findAll('form.model-modal select')).toHaveLength(0)
  expect(wrapper.get('input[name="model-thinking"]').attributes('list')).toBeTruthy()
  expect(wrapper.get('input[name="model-reasoning-effort"]').attributes('list')).toBeTruthy()

  await closeModal()
  await openModal('image')
  expect(wrapper.findAll('form.model-modal select')).toHaveLength(0)
  expect(selectorLabels()).toContain('生图模型类型')
  expect(selectorLabels()).toContain('接口协议')

  await closeModal()
  await openModal('video')
  expect(wrapper.findAll('form.model-modal select')).toHaveLength(0)
  expect(selectorLabels()).toContain('视频模型类型')
  wrapper.unmount()
})

it('Esc 关闭模型配置弹窗，展开的下拉菜单优先收起', async () => {
  baseMocks()
  vi.mocked(api.enums).mockResolvedValue({
    data: {
      ai_task_type: [{ value: 2, label: '角色与场景参考图' }],
      image_model_type: [{ value: 'seedream_5_lite', label: 'Doubao Seedream 5.0 Lite' }],
      video_model_type: [],
    },
  } as never)
  vi.spyOn(api, 'configs').mockResolvedValue({ data: { items: [] } } as never)

  const pinia = createPinia()
  setActivePinia(pinia)
  const wrapper = mountPage(pinia)
  await flushPromises()

  await wrapper.get('.model-category-card.is-image').trigger('click')
  await wrapper.get('.model-config-section button').trigger('click')
  await flushPromises()
  expect(wrapper.find('form.model-modal').exists()).toBe(true)

  // 下拉菜单展开时，Esc 只收起菜单，弹窗保持打开
  const imageTypeSelect = wrapper.findAllComponents(AppSelect).find(item => item.props('ariaLabel') === '生图模型类型')!
  await imageTypeSelect.get('button').trigger('click')
  await flushPromises()
  expect(document.querySelector('.app-select__menu')).not.toBeNull()
  await imageTypeSelect.get('button').trigger('keydown', { key: 'Escape' })
  await flushPromises()
  expect(document.querySelector('.app-select__menu')).toBeNull()
  expect(wrapper.find('form.model-modal').exists()).toBe(true)

  // 焦点在弹窗内时 Esc 直接关闭弹窗
  await wrapper.get('input[name="model-config-name"]').trigger('keydown', { key: 'Escape' })
  await flushPromises()
  expect(wrapper.find('form.model-modal').exists()).toBe(false)

  // 焦点不在弹窗内时 Esc 同样关闭弹窗
  await wrapper.get('.model-config-section button').trigger('click')
  await flushPromises()
  expect(wrapper.find('form.model-modal').exists()).toBe(true)
  window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
  await flushPromises()
  expect(wrapper.find('form.model-modal').exists()).toBe(false)
  wrapper.unmount()
})

it.each([
  ['image', '生图模型类型', '请选择受支持的模型'],
  ['video', '视频模型类型', '请选择受支持的视频模型'],
] as const)('未选择 %s 模型类型时阻止提交并提示缺少模型类型', async (category, label, message) => {
  baseMocks()
  vi.mocked(api.enums).mockResolvedValue({
    data: {
      ai_task_type: [{ value: 2, label: '角色与场景参考图' }],
      image_model_type: [{ value: 'seedream_5_lite', label: 'Doubao Seedream 5.0 Lite' }],
      video_model_type: [],
    },
  } as never)
  vi.spyOn(api, 'configs').mockResolvedValue({ data: { items: [] } } as never)
  const createConfig = vi.spyOn(api, 'createConfig').mockResolvedValue({ data: {} } as never)

  const pinia = createPinia()
  setActivePinia(pinia)
  const wrapper = mountPage(pinia)
  await flushPromises()

  await wrapper.get(`.model-category-card.is-${category}`).trigger('click')
  await wrapper.get('.model-config-section button').trigger('click')
  await flushPromises()

  const typeSelect = wrapper.findAllComponents(AppSelect).find(item => item.props('ariaLabel') === label)
  expect(typeSelect).toBeTruthy()
  typeSelect!.vm.$emit('update:modelValue', '')
  await flushPromises()

  await wrapper.get('input[name="model-config-name"]').setValue('缺少模型类型')
  await wrapper.get('form.model-modal').trigger('submit')
  await flushPromises()

  expect(createConfig).not.toHaveBeenCalled()
  expect(notice.error).toHaveBeenCalledWith(message)
  wrapper.unmount()
})

it.each(['light', 'dark'])('selects a video model from the shared popup and submits its preset (%s)', async theme => {
  document.documentElement.dataset.appTheme = theme
  baseMocks()
  vi.mocked(api.enums).mockResolvedValue({ data: {
    ai_task_type: [{ value: 4, label: '视频片段生成' }], image_model_type: [],
    video_model_type: [{ value: 'seedance_2', label: 'Doubao Seedance 2.0' }, { value: 'minimax_h3', label: 'MiniMax H3' }],
  } } as never)
  vi.spyOn(api, 'configs').mockResolvedValue({ data: { items: [] } } as never)
  const createConfig = vi.spyOn(api, 'createConfig').mockResolvedValue({ data: {} } as never)
  const pinia = createPinia()
  setActivePinia(pinia)
  const wrapper = mountPage(pinia)
  await flushPromises()
  await wrapper.get('.model-category-card.is-video').trigger('click')
  await wrapper.get('.model-config-section button').trigger('click')
  await wrapper.get('button[aria-label="视频模型类型"]').trigger('click')
  await flushPromises()
  const menu = document.querySelector<HTMLElement>('[role="listbox"][aria-label="视频模型类型"]')!
  expect(menu.style.zIndex).toBe('2000')
  const option = [...menu.querySelectorAll<HTMLButtonElement>('[role="option"]')].find(item => item.textContent?.trim() === 'MiniMax H3')!
  option.click()
  await flushPromises()
  expect(wrapper.get('button[aria-label="视频模型类型"]').text()).toBe('MiniMax H3')
  expect(document.querySelector('[role="listbox"][aria-label="视频模型类型"]')).toBeNull()
  await wrapper.get('input[name="model-config-name"]').setValue('Video model')
  await wrapper.get('input[name="model-service-api-key"]').setValue('test-only-key')
  await wrapper.get('form.model-modal').trigger('submit')
  await flushPromises()
  expect(createConfig).toHaveBeenCalledWith(expect.objectContaining({ video_model_type: 'minimax_h3', base_url: 'https://api.minimaxi.com', model: 'MiniMax-H3', api_protocol: 'minimax' }))
  wrapper.unmount()
})

it.each(['light', 'dark'])('selects AutoDL from the shared popup and submits its workflow (%s)', async theme => {
  document.documentElement.dataset.appTheme = theme
  baseMocks()
  vi.mocked(api.enums).mockResolvedValue({ data: {
    ai_task_type: [{ value: 4, label: '视频片段生成' }], image_model_type: [],
    video_model_type: [{ value: 'seedance_2', label: 'Doubao Seedance 2.0' }, { value: 'minimax_h3_autodl', label: 'MiniMax H3 · AutoDL' }],
  } } as never)
  vi.spyOn(api, 'configs').mockResolvedValue({ data: { items: [] } } as never)
  const createConfig = vi.spyOn(api, 'createConfig').mockResolvedValue({ data: {} } as never)
  const pinia = createPinia()
  setActivePinia(pinia)
  const wrapper = mountPage(pinia)
  await flushPromises()
  await wrapper.get('.model-category-card.is-video').trigger('click')
  await wrapper.get('.model-config-section button').trigger('click')
  await wrapper.get('button[aria-label="视频模型类型"]').trigger('click')
  await flushPromises()
  const menu = document.querySelector<HTMLElement>('[role="listbox"][aria-label="视频模型类型"]')!
  expect(menu.style.zIndex).toBe('2000')
  const option = [...menu.querySelectorAll<HTMLButtonElement>('[role="option"]')].find(item => item.textContent?.trim() === 'MiniMax H3 · AutoDL')!
  option.click()
  await flushPromises()
  expect(wrapper.get('button[aria-label="视频模型类型"]').text()).toBe('MiniMax H3 · AutoDL')
  expect(document.querySelector('[role="listbox"][aria-label="视频模型类型"]')).toBeNull()
  await wrapper.get('input[name="model-config-name"]').setValue('Video model')
  await wrapper.get('input[name="model-service-api-key"]').setValue('test-only-key')
  await wrapper.get('form.model-modal').trigger('submit')
  await flushPromises()
  expect(createConfig).toHaveBeenCalledWith(expect.objectContaining({ video_model_type: 'minimax_h3_autodl', base_url: 'https://autodl.art/api/v1/comfyui', model: 'minimax_h3_zm_u24', api_protocol: 'autodl' }))
  wrapper.unmount()
})

it.each(['light', 'dark'])('配置视频协议，保留编辑值并显示加载、失败和成功状态（%s）', async theme => {
  document.documentElement.dataset.appTheme = theme
  baseMocks()
  vi.mocked(api.enums).mockResolvedValue({ data: {
    ai_task_type: [{ value: 4, label: '视频片段生成' }], image_model_type: [],
    video_model_type: [{ value: 'seedance_2', label: 'Doubao Seedance 2.0' }],
  } } as never)
  vi.mocked(api.generationCapabilities).mockResolvedValue({ data: { image: {},
    video: { seedance_2: ['480p', '720p', '1080p', '4k'] },
    video_protocols: { seedance_2: [
      { value: 'volcengine_ark', label: '火山方舟', resolutions: ['480p', '720p', '1080p', '4k'] },
      { value: 'novelvids', label: '猫影开放平台', resolutions: ['480p', '720p', '1080p'] },
    ] },
  } } as never)
  vi.spyOn(api, 'configs').mockResolvedValue({ data: { items: [] } } as never)
  let rejectSave: (error: Error) => void = () => {}
  const create = vi.spyOn(api, 'createConfig').mockImplementation(() => new Promise((_resolve, reject) => { rejectSave = reject }))
  const update = vi.spyOn(api, 'updateConfig').mockResolvedValue({ data: {} } as never)
  const wrapper = mountPage(createPinia())
  await flushPromises()
  await wrapper.get('.model-category-card.is-video').trigger('click')
  expect(wrapper.find('.model-empty-state').exists()).toBe(true)
  await wrapper.get('.model-config-section button').trigger('click')
  const protocol = wrapper.get('button[aria-label="视频接口协议"]')
  await protocol.trigger('focus')
  await protocol.trigger('keydown', { key: 'ArrowDown' })
  await flushPromises()
  const menu = document.querySelector<HTMLElement>('[role="listbox"][aria-label="视频接口协议"]')!
  expect(menu).not.toBeNull()
  const option = [...menu.querySelectorAll<HTMLButtonElement>('[role="option"]')].find(item => item.textContent?.trim() === '猫影开放平台')!
  option.dispatchEvent(new MouseEvent('mouseenter'))
  option.click()
  await flushPromises()
  expect(protocol.text()).toBe('猫影开放平台')
  expect(wrapper.text()).not.toContain('4k')
  expect(wrapper.text()).not.toMatch(/通用视频接口/i)
  expect(wrapper.get<HTMLInputElement>('input[name="model-service-base-url"]').element.value).toBe('')
  expect(wrapper.get<HTMLInputElement>('input[name="model-id"]').element.value).toBe('')
  await wrapper.get('input[name="model-config-name"]').setValue('视频服务')
  await wrapper.get('input[name="model-service-base-url"]').setValue('https://video.example.test/v1')
  await wrapper.get('input[name="model-id"]').setValue('configured-model')
  await wrapper.get('input[name="model-service-api-key"]').setValue('key')
  await wrapper.get('form.model-modal').trigger('submit')
  expect(wrapper.get('button[type="submit"]').attributes('disabled')).toBeDefined()
  expect(create).toHaveBeenCalledWith(expect.objectContaining({
    api_protocol: 'novelvids', video_model_type: 'seedance_2', model: 'configured-model',
    base_url: 'https://video.example.test/v1', pricing: expect.objectContaining({ prices: { '480p': 0, '720p': 0, '1080p': 0 } }),
  }))
  rejectSave(new Error('保存失败'))
  await flushPromises()
  expect(notice.error).toHaveBeenCalledWith('保存失败')
  expect(wrapper.find('form.model-modal').exists()).toBe(true)
  create.mockResolvedValueOnce({ data: {} } as never)
  vi.mocked(api.configs).mockResolvedValue({ data: { items: [{ id: 9, ...create.mock.calls[0]![0] }] } } as never)
  await wrapper.get('form.model-modal').trigger('submit')
  await flushPromises()
  expect(wrapper.find('form.model-modal').exists()).toBe(false)
  await wrapper.get('[aria-label="编辑配置"]').trigger('click')
  expect(wrapper.get('button[aria-label="视频接口协议"]').text()).toBe('猫影开放平台')
  expect(wrapper.get<HTMLInputElement>('input[name="model-service-base-url"]').element.value).toBe('https://video.example.test/v1')
  await wrapper.get('form.model-modal').trigger('submit')
  await flushPromises()
  expect(update).toHaveBeenCalledWith(9, expect.objectContaining({ api_protocol: 'novelvids' }))
  wrapper.unmount()
  delete document.documentElement.dataset.appTheme
})

it.each(['light', 'dark'])('只展示模型配置，不加载旧通用配置（%s）', async theme => {
  document.documentElement.dataset.appTheme = theme
  baseMocks()
  vi.spyOn(api, 'configs').mockResolvedValue({ data: { items: [] } } as never)
  const generalConfig = vi.spyOn(api, 'generalConfig')
  const wrapper = mountPage(teamAdminStore())
  await flushPromises()

  expect(wrapper.get('h1').text()).toBe('模型配置')
  expect(wrapper.find('.model-category-grid').exists()).toBe(true)
  expect(wrapper.find('.model-config-section').exists()).toBe(true)
  expect(wrapper.find('.settings-section-tabs').exists()).toBe(false)
  expect(wrapper.find('.general-settings-section').exists()).toBe(false)
  expect(wrapper.text()).not.toContain('通用配置')
  expect(wrapper.text()).not.toContain('创作偏好')
  expect(generalConfig).not.toHaveBeenCalled()
  wrapper.unmount()
})

it('creates ASR configuration with server-provided defaults and minute pricing',async()=>{
  baseMocks()
  vi.mocked(api.generationCapabilities).mockResolvedValue({data:{image:{},video:{},audio_recognition:{base_url:'https://openspeech.bytedance.com/api/v3/auc/bigmodel',model:'volc.seedasr.auc',api_protocol:'volcengine_openspeech',pricing:{type:'asr',currency:'CNY',billing_unit:'minute',price_per_minute:.031}}}} as never)
  vi.spyOn(api,'configs').mockResolvedValue({data:{items:[]}} as never)
  const create=vi.spyOn(api,'createConfig').mockResolvedValue({data:{}} as never)
  const wrapper=mountPage(teamAdminStore());await flushPromises()
  await wrapper.findAll('.model-category-card').find(card=>card.text().includes('语音识别'))!.trigger('click')
  await wrapper.get('.model-config-section > header button').trigger('click')
  await wrapper.get('input[name="model-config-name"]').setValue('ASR test')
  await wrapper.get('input[name="model-service-api-key"]').setValue('test-key')
  expect((wrapper.get('[aria-label="ASR price per minute"]').element as HTMLInputElement).value).toBe('0.031')
  await wrapper.get('form.model-modal').trigger('submit');await flushPromises()
  expect(create).toHaveBeenCalledWith(expect.objectContaining({task_type:9,model:'volc.seedasr.auc',api_protocol:'volcengine_openspeech',pricing:expect.objectContaining({type:'asr',price_per_minute:.031,billing_unit:'minute'})}))
  wrapper.unmount()
})

it('configures a dedicated voice design model with an explicit output-second price', async () => {
  baseMocks()
  vi.spyOn(api, 'configs').mockResolvedValue({ data: { items: [] } } as never)
  const create = vi.spyOn(api, 'createConfig').mockResolvedValue({ data: {} } as never)
  const wrapper = mountPage(teamAdminStore())
  await flushPromises()
  await wrapper.get('.model-category-card.is-voice_design').trigger('click')
  await wrapper.get('.model-config-section > header button').trigger('click')
  await wrapper.get('input[name="model-config-name"]').setValue('MiMo VoiceDesign')
  await wrapper.get('input[name="model-service-base-url"]').setValue('https://mimo.example/v1')
  await wrapper.get('input[name="model-service-api-key"]').setValue('test-key')
  await wrapper.get('input[name="model-id"]').setValue('mimo-v2.5-tts-voicedesign')
  await wrapper.get('form.model-modal').trigger('submit')
  expect(create).not.toHaveBeenCalled()
  await wrapper.get('input[name="voice-design-price"]').setValue('0.025')
  await wrapper.get('form.model-modal').trigger('submit')
  await flushPromises()
  expect(create).toHaveBeenCalledWith(expect.objectContaining({
    task_type: 12, task_types: [12], api_protocol: 'mimo_voice_design',
    pricing: expect.objectContaining({ type: 'voice_design', billing_unit: 'second', price_per_second: 0.025 }),
  }))
  wrapper.unmount()
})

it.each(['dark', 'light'])('previews channel pixel prices before saving a synced image model (%s)', async theme => {
  document.documentElement.dataset.appTheme = theme
  baseMocks()
  const pinia = teamAdminStore()
  useAuthStore(pinia).$patch({ deploymentRole: 'studio' })
  useAuthStore(pinia).user!.is_super_admin = true
  const current = { id: 55, name: 'Pro', scope: 'studio_platform', task_type: 2, task_types: [2],
    image_model_type: 'seedream_5_pro', api_protocol: 'novelvids', model: 'nv-55', concurrency: 1,
    is_active: true, pricing: { type: 'image', prices: { '2K': 1 } } }
  vi.spyOn(api, 'configs').mockResolvedValue({ data: { items: [current] } } as never)
  vi.spyOn(api, 'studioPlatform').mockResolvedValue({ data: { connected: false } } as never)
  vi.spyOn(api, 'generationCapabilities').mockResolvedValue({ data: { image: { seedream_5_pro: ['2K'] }, video: {} } } as never)
  const tariff = { type: 'image', currency: 'CNY', billing_unit: 'pixel_tier',
    prices: { single_low: .3, single_high: .6, layer_low: .15, layer_high: .3 },
    input_image: { first_free: 1, price_per_image: .02 } }
  const read = vi.spyOn(api, 'platformImageTariff').mockResolvedValue({ data: tariff } as never)
  const update = vi.spyOn(api, 'updateConfig').mockResolvedValue({ data: current } as never)
  const wrapper = mountPage(pinia)
  try {
    await flushPromises()
    await wrapper.get('.model-category-card.is-image').trigger('click')
    const click = async (label: string) => {
      await wrapper.findAll('button').find(button => button.text() === label)!.trigger('click')
      await flushPromises()
    }
    await click('编辑本地价格')
    await click('填入该渠道的平台价')
    expect(read).toHaveBeenCalledWith(55)
    expect(update).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('图层 · 超过 261 万像素')
    await wrapper.get('form.model-modal').trigger('submit')
    await flushPromises()
    expect(update).toHaveBeenCalledWith(55, { pricing: expect.objectContaining(tariff) })
  } finally {
    wrapper.unmount()
    delete document.documentElement.dataset.appTheme
  }
})

it.each(['light', 'dark'])('selects the Flash preset with only its supported resolution tiers (%s)', async theme => {
  document.documentElement.dataset.appTheme = theme
  baseMocks()
  vi.spyOn(api, 'configs').mockResolvedValue({ data: { items: [] } } as never)
  vi.mocked(api.enums).mockResolvedValue({ data: {
    ai_task_type: [{ value: 4, label: '视频生成' }], image_model_type: [],
    video_model_type: [{ value: 'seedance_2_5_flash', name: 'seedance_2_5_flash', label: 'Doubao Seedance 2.5 Flash' }],
  } } as never)
  vi.mocked(api.generationCapabilities).mockResolvedValue({ data: {
    image: {}, video: { seedance_2_5_flash: ['480p', '720p'] },
  } } as never)
  const pinia = createPinia()
  setActivePinia(pinia)
  const wrapper = mountPage(pinia)
  await flushPromises()
  await wrapper.get('.model-category-card.is-video').trigger('click')
  await wrapper.get('.model-config-section button').trigger('click')
  wrapper.findAllComponents(AppSelect).find(item => item.props('ariaLabel') === '视频模型类型')!
    .vm.$emit('update:modelValue', 'seedance_2_5_flash')
  await flushPromises()
  expect((wrapper.get('input[name="model-id"]').element as HTMLInputElement).value).toBe('doubao-seedance-2-5-flash-261115')
  expect((wrapper.get('input[name="model-service-base-url"]').element as HTMLInputElement).value).toBe('https://ark.cn-beijing.volces.com/api/v3')
  expect(wrapper.get('[aria-label="视频接口协议"]').text()).toContain('火山方舟')
  expect(wrapper.get('.pricing-editor').text()).toContain('480p')
  expect(wrapper.get('.pricing-editor').text()).toContain('720p')
  expect(wrapper.get('.pricing-editor').text()).not.toContain('1080p')
  wrapper.unmount()
  delete document.documentElement.dataset.appTheme
})

it.each([['dark', 'minimax_h3'], ['light', 'minimax_h3'], ['light', 'future_video']])(
  'edits synced resolution tiers and zero input rates (%s, %s)', async (theme, modelType) => {
  document.documentElement.dataset.appTheme = theme
  baseMocks()
  const pinia = teamAdminStore()
  useAuthStore(pinia).$patch({ deploymentRole: 'studio' })
  useAuthStore(pinia).user!.is_super_admin = true
  const pricing = { type: 'video', currency: 'CNY', billing_unit: 'second', discount: 0.6,
    prices: { '480p': 0.08, '768p': 0.1 }, video_reference_prices: { '480p': 0, '768p': 0 },
    input_image: { first_free: 9, price_per_image: 0 } }
  const current = { id: 14, scope: 'studio_platform', task_type: 4, task_types: [4], name: 'MiniMax H3',
    model: 'nv-14', video_model_type: modelType, api_protocol: 'novelvids', pricing, concurrency: 1, is_active: true }
  vi.spyOn(api, 'configs').mockResolvedValue({ data: { items: [current] } } as never)
  vi.spyOn(api, 'studioPlatform').mockResolvedValue({ data: { connected: true } } as never)
  vi.spyOn(api, 'generationCapabilities').mockResolvedValue({ data: { image: {}, video: { minimax_h3: ['768P', '2K'] } } } as never)
  const update = vi.spyOn(api, 'updateConfig').mockResolvedValue({ data: current } as never)
  const wrapper = mountPage(pinia)
  try {
    await flushPromises()
    await wrapper.get('.model-category-card.is-video').trigger('click')
    await wrapper.findAll('button').find(button => button.text() === '编辑本地价格')!.trigger('click')
    const modal = wrapper.get('form.model-modal')
    expect(modal.text()).not.toContain('2K')
    expect(modal.findAll('.pricing-editor label').slice(0, 4).map(label =>
      [label.text(), label.get('input').element.value])).toEqual([
      ['分辨率 480p', '0.08'], ['分辨率 768p', '0.1'], ['分辨率 480p', '0'], ['分辨率 768p', '0'],
    ])
    await modal.trigger('submit')
    await flushPromises()
    expect(update).toHaveBeenCalledWith(14, { pricing: expect.objectContaining(pricing) })
  } finally {
    wrapper.unmount()
    delete document.documentElement.dataset.appTheme
  }
})

it.each(['light', 'dark'])('keeps video routing options when editing a local channel (%s)', async theme => {
  document.documentElement.dataset.appTheme = theme
  baseMocks()
  vi.mocked(api.enums).mockResolvedValue({ data: {
    ai_task_type: [{ value: 4, label: '视频生成' }],
    image_model_type: [],
    video_model_type: [{ value: 'seedance_2_5', name: 'seedance_2_5', label: 'Seedance 2.5' }],
  } } as never)
  vi.mocked(api.generationCapabilities).mockResolvedValue({ data: {
    image: {}, video: { seedance_2_5: ['720p'] },
  } } as never)
  const processingOptions = { supplemental: true, request_model: 'gy-model-146',
    video_limits: { resolutions: ['720p', '1080p'], aspect_ratios: ['16:9', '9:16'], duration_min: 4 } }
  const current = { id: 406, scope: 'team', team_id: 9, task_type: 4, task_types: [4], name: '本地余额 B2',
    base_url: 'https://api.guangying.store/v1', api_key: 'test-only', model: 'local-sd25-b2',
    api_protocol: 'guangying', video_model_type: 'seedance_2_5', concurrency: 1, is_active: true,
    pricing: { type: 'video', currency: 'CNY', billing_unit: 'per_video', prices: { '720p': 6.5 }, discount: 1 },
    processing_options: processingOptions }
  vi.spyOn(api, 'configs').mockResolvedValue({ data: { items: [current] } } as never)
  const update = vi.spyOn(api, 'updateConfig').mockResolvedValue({ data: current } as never)
  const wrapper = mountPage(teamAdminStore())
  try {
    await flushPromises()
    await wrapper.get('.model-category-card.is-video').trigger('click')
    await wrapper.get('[aria-label="编辑配置"]').trigger('click')
    await wrapper.get('form.model-modal').trigger('submit')
    await flushPromises()
    expect(update).toHaveBeenCalledWith(406, expect.objectContaining({ processing_options: processingOptions }))
  } finally {
    wrapper.unmount()
    delete document.documentElement.dataset.appTheme
  }
})

it.each(['dark', 'light'])('edits only the published fixed-price tier for a synced channel (%s)', async theme => {
  document.documentElement.dataset.appTheme = theme
  baseMocks()
  const pinia = teamAdminStore()
  useAuthStore(pinia).$patch({ deploymentRole: 'studio' })
  useAuthStore(pinia).user!.is_super_admin = true
  const pricing = { type: 'video', currency: 'CNY', billing_unit: 'per_video', prices: { '720p': 5 }, discount: 1 }
  const current = { id: 851, scope: 'studio_platform', task_type: 4, task_types: [4], name: '测试渠道',
    model: 'nv-851', video_model_type: 'seedance_2_5', api_protocol: 'novelvids', pricing, concurrency: 1, is_active: true }
  vi.spyOn(api, 'configs').mockResolvedValue({ data: { items: [current] } } as never)
  vi.spyOn(api, 'studioPlatform').mockResolvedValue({ data: { connected: true } } as never)
  vi.spyOn(api, 'generationCapabilities').mockResolvedValue({ data: { image: {}, video: { seedance_2_5: ['480p', '720p', '1080p'] } } } as never)
  const update = vi.spyOn(api, 'updateConfig').mockResolvedValue({ data: current } as never)
  const wrapper = mountPage(pinia)
  try {
    await flushPromises()
    await wrapper.get('.model-category-card.is-video').trigger('click')
    await wrapper.findAll('button').find(button => button.text() === '编辑本地价格')!.trigger('click')
    const editor = wrapper.get('.pricing-editor')
    expect(editor.text()).toContain('生成视频（元 / 条）')
    expect(editor.findAll('label').map(label => [label.text(), label.get('input').element.value])).toEqual([['分辨率 720p', '5']])
    await wrapper.get('form.model-modal').trigger('submit')
    await flushPromises()
    expect(update).toHaveBeenCalledWith(851, { pricing })
  } finally {
    wrapper.unmount()
    delete document.documentElement.dataset.appTheme
  }
})

it.each([
  ['watermark_removal', 'remove_watermark', 13],
  ['subtitle_removal', 'remove_subtitles', 14],
] as const)('configures %s model with wenew_erasure protocol and per-second price', async (categoryId, pricingType, taskType) => {
  baseMocks()
  vi.spyOn(api, 'configs').mockResolvedValue({ data: { items: [] } } as never)
  const create = vi.spyOn(api, 'createConfig').mockResolvedValue({ data: {} } as never)
  const wrapper = mountPage(teamAdminStore())
  await flushPromises()
  await wrapper.get(`.model-category-card.is-${categoryId}`).trigger('click')
  await wrapper.get('.model-config-section > header button').trigger('click')
  await wrapper.get('input[name="model-config-name"]').setValue(`WeNew ${pricingType}`)
  await wrapper.get('input[name="model-service-api-key"]').setValue('test-key')
  await wrapper.get('input[name="erasure-price"]').setValue('0.03')
  await wrapper.get('form.model-modal').trigger('submit')
  await flushPromises()
  expect(create).toHaveBeenCalledWith(expect.objectContaining({
    task_type: taskType,
    task_types: [taskType],
    api_protocol: 'wenew_erasure',
    base_url: 'https://api.wenew.tv',
    model: pricingType,
    pricing: expect.objectContaining({ type: pricingType, billing_unit: 'second', price_per_second: 0.03 }),
  }))
  wrapper.unmount()
})
