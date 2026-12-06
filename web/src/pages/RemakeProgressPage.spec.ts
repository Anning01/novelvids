import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { api } from '@/api'
import AppSelect from '@/components/AppSelect.vue'
import { TaskStatusEnum, type RemakeProgressSnapshot } from '@/types'
import RemakeProgressPage from './RemakeProgressPage.vue'

const push = vi.fn()
const replace = vi.fn()

vi.mock('vue-router', () => ({
  useRoute: () => ({ params: { projectId: '28' } }),
  useRouter: () => ({ push, replace }),
}))

vi.mock('@/api', () => ({
  api: {
    remakeProjectProgress: vi.fn(),
    remakeCapabilities: vi.fn(),
    streamRemakeProjectProgress: vi.fn(),
    retryRemakeSource: vi.fn(),
  },
}))

function progressSnapshot(overrides: Partial<RemakeProgressSnapshot> = {}): RemakeProgressSnapshot {
  return {
    novel_id: 28,
    name: '酱板鸭',
    aggregate_status: 'processing',
    terminal: false,
    overall_progress: 42,
    source_summary: { total: 1, queued: 0, processing: 1, completed: 0, failed: 0 },
    sources: [{
      source_id: 9,
      chapter_id: 18,
      episode_number: 1,
      original_filename: '酱板鸭.mp4',
      media_status: 'processing',
      task: {
        id: 'task-1',
        model_config_id: 11,
        status: TaskStatusEnum.PROCESSING,
        stage: 'detecting_scenes',
        progress: 42,
        error_message: null,
        updated_at: '2026-08-29T08:00:00+08:00',
      },
    }],
    entry_path: '/create/short-drama/manual/28',
    updated_at: '2026-08-29T08:00:00+08:00',
    ...overrides,
  }
}

beforeEach(() => {
  vi.clearAllMocks()
  vi.mocked(api.remakeCapabilities).mockResolvedValue({
    code: 0, message: 'ok', data: {
      analysis_models: [{ id: 11, name: '分析模型 A' }, { id: 22, name: '分析模型 B' }],
      media: { extensions: [], max_bytes: 0, max_duration_seconds: 0 }, aspect_ratios: [], resolutions: [], styles: [],
      source_modes: { single_upload: true, folder_upload: true, history: true },
    },
  })
  vi.mocked(api.remakeProjectProgress).mockResolvedValue({
    code: 0,
    message: 'ok',
    data: progressSnapshot(),
  })
})

describe('RemakeProgressPage', () => {
  it.each(['light', 'dark'])('shows retry errors and allows another attempt in %s mode', async theme => {
    document.documentElement.dataset.appTheme = theme
    const failed = progressSnapshot({ aggregate_status: 'failed', terminal: true })
    failed.sources[0].task!.status = TaskStatusEnum.FAILED
    failed.sources[0].task!.error_message = '原任务失败'
    vi.mocked(api.remakeProjectProgress).mockResolvedValue({ code: 0, message: 'ok', data: failed })
    let rejectRetry!: (reason: Error) => void
    vi.mocked(api.retryRemakeSource).mockImplementationOnce(() => new Promise((_resolve, reject) => {
      rejectRetry = reject
    }))
    const wrapper = mount(RemakeProgressPage)
    await flushPromises()
    const retry = () => wrapper.findAll('button').find(button => button.text().includes('重试'))!

    await retry().trigger('click')
    expect(retry().attributes('disabled')).toBeDefined()
    expect(retry().attributes('aria-busy')).toBe('true')
    await retry().trigger('click')
    expect(api.retryRemakeSource).toHaveBeenCalledOnce()
    expect(api.retryRemakeSource).toHaveBeenCalledWith(28, 9, 11)
    rejectRetry(new Error('重制来源不存在'))
    await flushPromises()

    expect(wrapper.get('[role="alert"]').text()).toBe('重制来源不存在')
    expect(wrapper.text()).toContain('原任务失败')
    expect(retry().attributes('disabled')).toBeUndefined()

    vi.mocked(api.retryRemakeSource).mockResolvedValueOnce({ code: 0, message: 'ok', data: { source_id: 9, task_id: 'task-2', status: 'queued' } })
    vi.mocked(api.remakeProjectProgress).mockResolvedValueOnce({ code: 0, message: 'ok', data: progressSnapshot() })
    vi.mocked(api.streamRemakeProjectProgress).mockImplementation(async (_project, _callback, signal) => {
      await new Promise<void>(resolve => signal.addEventListener('abort', () => resolve(), { once: true }))
    })
    await retry().trigger('click')
    await flushPromises()

    expect(wrapper.find('[role="alert"]').exists()).toBe(false)
    expect(wrapper.text()).toContain('正在拆解视频')
    expect(api.retryRemakeSource).toHaveBeenCalledTimes(2)
    wrapper.unmount()
    delete document.documentElement.dataset.appTheme
  })

  it('requires a replacement when the previous model is no longer available', async () => {
    const failed = progressSnapshot({ aggregate_status: 'failed', terminal: true })
    Object.assign(failed.sources[0].task!, { status: TaskStatusEnum.FAILED, model_config_id: 77 })
    vi.mocked(api.remakeProjectProgress).mockResolvedValue({ code: 0, message: 'ok', data: failed })
    const wrapper = mount(RemakeProgressPage)
    await flushPromises()
    const select = wrapper.getComponent(AppSelect)
    const retry = wrapper.findAll('button').find(button => button.text() === '重试')!
    expect(api.remakeCapabilities).toHaveBeenCalledWith(28)
    expect(select.props('modelValue')).toBe('')
    expect(retry.attributes('disabled')).toBeDefined()
    select.vm.$emit('update:modelValue', '22')
    await flushPromises()
    expect(api.retryRemakeSource).not.toHaveBeenCalled()
    await retry.trigger('click')
    expect(api.retryRemakeSource).toHaveBeenCalledWith(28, 9, 22)
    wrapper.unmount()
  })

  it('shows persisted decomposition progress and only aborts the SSE observer on leave', async () => {
    let streamSignal: AbortSignal | undefined
    vi.mocked(api.streamRemakeProjectProgress).mockImplementation(async (_projectId, _onSnapshot, signal) => {
      streamSignal = signal
      await new Promise<void>(resolve => signal.addEventListener('abort', () => resolve(), { once: true }))
    })

    const wrapper = mount(RemakeProgressPage)
    await flushPromises()

    expect(wrapper.text()).toContain('正在拆解视频')
    expect(wrapper.text()).toContain('检测并切分镜头')
    expect(wrapper.text()).toContain('42%')
    expect(wrapper.text()).toContain('关闭或离开本页面不会中断后台任务')
    expect(api.streamRemakeProjectProgress).toHaveBeenCalledOnce()

    wrapper.unmount()
    expect(streamSignal?.aborted).toBe(true)
    expect(api.retryRemakeSource).not.toHaveBeenCalled()
  })

  it('enters the settings workspace after an SSE completion event', async () => {
    vi.mocked(api.streamRemakeProjectProgress).mockImplementation(async (_projectId, onSnapshot) => {
      onSnapshot(progressSnapshot({
        aggregate_status: 'completed',
        terminal: true,
        overall_progress: 100,
        source_summary: { total: 1, queued: 0, processing: 0, completed: 1, failed: 0 },
        sources: [{
          ...progressSnapshot().sources[0],
          media_status: 'completed',
          task: {
            ...progressSnapshot().sources[0].task!,
            status: TaskStatusEnum.COMPLETED,
            stage: 'completed',
            progress: 100,
          },
        }],
      }))
    })

    mount(RemakeProgressPage)
    await flushPromises()

    expect(replace).toHaveBeenCalledWith('/create/short-drama/manual/28')
  })
})

it('marks the interrupted stage and always offers retry of unfinished clips', async () => {
  const snapshot = progressSnapshot({aggregate_status:'failed', terminal:true, overall_progress:59})
  Object.assign(snapshot.sources[0]!.task!, {status:TaskStatusEnum.FAILED, stage:'needs_review', progress:59,
    awaiting_platform_result:true, error_message:'已受理，结果待核对'})
  vi.mocked(api.remakeProjectProgress).mockResolvedValue({code:0,message:'ok',data:snapshot})
  const wrapper = mount(RemakeProgressPage)
  await flushPromises()
  expect(wrapper.get('.pipeline-list .is-failed').text()).toContain('生成专业分镜')
  expect(wrapper.findAll('button').some(button => button.text().includes('重试'))).toBe(true)
  wrapper.unmount()
})

it('shows the saved clip count from the progress snapshot after reopening the page', async () => {
  const snapshot = progressSnapshot({overall_progress:59,terminal:true,aggregate_status:'failed'})
  Object.assign(snapshot.sources[0]!.task!, {stage:'generating_storyboards', progress:59,completed_clips:14,total_clips:103})
  vi.mocked(api.remakeProjectProgress).mockResolvedValue({code:0,message:'ok',data:snapshot})
  const wrapper = mount(RemakeProgressPage)
  await flushPromises()
  expect(wrapper.text()).toContain('已生成 14/103 个分镜')
  expect(api.retryRemakeSource).not.toHaveBeenCalled()
  wrapper.unmount()
})

it('offers retry for untouched clips while submitted clips await results', async () => {
  const snapshot = progressSnapshot({aggregate_status:'failed', terminal:true, overall_progress:59})
  Object.assign(snapshot.sources[0]!.task!, {status:TaskStatusEnum.FAILED, stage:'needs_review',
    awaiting_platform_result:true, completed_clips:14, total_clips:103, retryable_clips:79})
  vi.mocked(api.remakeProjectProgress).mockResolvedValue({code:0,message:'ok',data:snapshot})
  const wrapper = mount(RemakeProgressPage)
  await flushPromises()
  expect(wrapper.findAll('button').some(button => button.text().includes('重试未完成片段（79）'))).toBe(true)
  wrapper.unmount()
})

it('shows simultaneous stages and real shot states without marking a pending shot confirmed', async () => {
  vi.mocked(api.streamRemakeProjectProgress).mockImplementation(async (_id, _update, signal) => {
    await new Promise<void>(resolve => signal.addEventListener('abort', () => resolve(), { once: true }))
  })
  const snap = progressSnapshot()
  const first = snap.sources[0]!
  first.task = {...first.task!, stage:'assets_and_scenes'}
  snap.sources.push({...first, source_id:10, episode_number:2, task:{...first.task, id:'second', stage:'generating_storyboards',
    completed_clips:1,total_clips:4,shot_states:{1:'completed',2:'boundary_pending',3:'waiting_capacity'}}})
  snap.source_summary = {total:2,queued:0,processing:2,completed:0,failed:0}
  vi.mocked(api.remakeProjectProgress).mockResolvedValue({code:0,message:'ok',data:snap})
  const wrapper = mount(RemakeProgressPage)
  await flushPromises()
  expect(wrapper.findAll('.pipeline-list .is-active')).toHaveLength(3)
  expect(wrapper.get('.episode-counts').text()).toContain('处理中 2')
  const dialog = wrapper.get<HTMLDialogElement>('dialog')
  expect(dialog.element.open).toBe(false)
  expect(wrapper.findAll('.episode-item li')).toHaveLength(0)
  expect(wrapper.findAll('.details-trigger')).toHaveLength(1)
  await wrapper.get('.details-trigger').trigger('click')
  expect(dialog.element.open).toBe(true)
  expect(dialog.get('h2').text()).toContain('第 2 集')
  expect(dialog.findAll('li').map(item => item.text().replace(/\s/g,''))).toEqual(['镜头1已确认','镜头2待衔接校对','镜头3等待模型名额','镜头4待处理'])
  expect(wrapper.find('.episode-list dialog').exists()).toBe(false)
  const update = vi.mocked(api.streamRemakeProjectProgress).mock.calls[0]![1]
  const revised = structuredClone(snap)
  revised.sources[1]!.task!.shot_states = {2:'completed'}
  update(revised)
  await flushPromises()
  expect(dialog.findAll('li')[1]!.text()).toContain('已确认')
  await dialog.get('button').trigger('click')
  expect(dialog.element.open).toBe(false)
  expect(dialog.findAll('li')).toHaveLength(0)
  wrapper.unmount()
})

it.each([0, 2])('shows the failed asset step and links only to written shots (%i)', async count => {
  const snap = progressSnapshot({aggregate_status:'failed',terminal:true,overall_progress:87,
    source_summary:{total:1,queued:0,processing:0,completed:0,failed:1}})
  const source = snap.sources[0]!
  Object.assign(source,{media_status:'failed',saved_scene_count:count})
  Object.assign(source.task!,{status:TaskStatusEnum.FAILED,stage:'failed',failed_stage:'extracting_assets',
    progress:87,completed_clips:2,total_clips:2})
  vi.mocked(api.remakeProjectProgress).mockResolvedValue({code:0,message:'ok',data:snap})
  const wrapper = mount(RemakeProgressPage, {global:{stubs:{RouterLink:{props:['to'],template:'<a><slot /></a>'}}}})
  await flushPromises()
  expect(wrapper.get('h1').text()).toBe('资产识别未完成')
  expect(wrapper.get('.pipeline-list .is-failed').text()).toContain('识别全局设定')
  expect(wrapper.findAll('.pipeline-list .is-completed').map(s=>s.text()).join(' ')).toContain('生成专业分镜')
  expect(wrapper.find('.storyboard-link').exists()).toBe(Boolean(count))
  expect(wrapper.text()).not.toContain('87%')
  expect(wrapper.text()).toContain('重试资产识别')
  expect(replace).not.toHaveBeenCalled()
  wrapper.unmount()
})
