import { defineComponent } from 'vue'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'

vi.mock('vue-element-plus-x', () => ({
  BubbleList: defineComponent({
    props: ['list'],
    setup(_, { expose }) {
      expose({ scrollToBottom: vi.fn() })
    },
    template: '<div><div v-for="item in list" :key="item.id"><slot name="content" :item="item"/></div></div>',
  }),
  XSender: defineComponent({
    props: ['placeholder', 'disabled', 'loading'],
    emits: ['change', 'submit', 'cancel'],
    setup(_, { expose }) {
      expose({
        focus: vi.fn(),
        getModelValue: () => ({ text: '' }),
        getSender: () => ({ reset: vi.fn().mockResolvedValue(undefined) }),
      })
    },
    template: '<div><div contenteditable="true" /><slot name="footer" /></div>',
  }),
}))

import VideoEditDetailPage from './VideoEditDetailPage.vue'
import { api } from '@/api'
import { TaskStatusEnum, type ErasureTaskItem } from '@/types'

function buildCompletedAudioTask(id: string, versionNumber: number, prompt: string): ErasureTaskItem {
  return {
    id,
    kind: 'enhance_audio',
    status: TaskStatusEnum.COMPLETED,
    stage: 'completed',
    progress: 100,
    source_filename: 'bamboo-duel.mp4',
    source_media_ref: '/media/video-erasure/sources/1/bamboo-duel.mp4',
    source_url: '/media/video-erasure/sources/1/bamboo-duel.mp4',
    source_size_bytes: 5_000_000,
    source_duration_seconds: 14,
    source_width: 1080,
    source_height: 1920,
    result_media_ref: `/media/video-erasure/results/${id}.mp4`,
    result_url: `/media/video-erasure/results/${id}.mp4`,
    result_width: 1080,
    result_height: 1920,
    result_duration_seconds: 14,
    model_config_id: 31,
    model_name: 'SeedAudio 1.5',
    estimated_cost: 1.4,
    actual_cost: 1.4,
    version_number: versionNumber,
    root_task_id: 'ver-1',
    parent_task_id: versionNumber > 1 ? 'ver-1' : null,
    params: {
      prompt,
      output_format: 'wav',
      sample_rate: 48000,
    },
    created_at: '2026-12-15T10:00:00Z',
    updated_at: '2026-12-15T10:02:00Z',
  }
}

describe('VideoEditDetailPage', () => {
  afterEach(() => {
    vi.restoreAllMocks()
    vi.useRealTimers()
    delete document.documentElement.dataset.appTheme
  })

  it.each(['dark', 'light'] as const)('renders overlay & side-by-side comparison, version switching, A/B audio toggle, zoom controls, and re-edit navigation (%s)', async theme => {
    document.documentElement.dataset.appTheme = theme

    const v1 = buildCompletedAudioTask('ver-1', 1, 'V1 环境风声与雨滴声')
    const v2 = buildCompletedAudioTask('ver-2', 2, 'V2 强化拔剑金属回响与远雷')

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/video-edit/:taskId', component: VideoEditDetailPage },
        { path: '/create/video-edit', component: { template: '<div>edit</div>' } },
        { path: '/projects', component: { template: '<div>projects</div>' } },
      ],
    })
    await router.push('/video-edit/ver-2')
    const pushSpy = vi.spyOn(router, 'push')

    vi.spyOn(api, 'erasureTask').mockImplementation(async id => ({
      code: 0,
      message: 'ok',
      data: id === 'ver-1' ? v1 : v2,
    }))
    vi.spyOn(api, 'erasureTaskVersions').mockResolvedValue({
      code: 0,
      message: 'ok',
      data: [v1, v2],
    })
    vi.spyOn(api, 'erasureAudioAgentCapabilities').mockResolvedValue({
      code: 0,
      message: 'ok',
      data: {
        enabled: true,
        skill: 'seed-audio-1-5-pe',
        models: [
          { id: 85, name: 'claude-sonnet-5-5', model: 'claude-sonnet-5-5', concurrency: 4, is_default: false },
          { id: 94, name: 'gpt-6.3-astra', model: 'gpt-6.3-astra', concurrency: 10, is_default: true },
        ],
      },
    })
    vi.spyOn(api, 'erasureAudioAgentMessages').mockResolvedValue({
      code: 0,
      message: 'ok',
      data: [],
    })
    const downloadSpy = vi.spyOn(api, 'downloadErasureVideo').mockResolvedValue(undefined as never)

    const wrapper = mount(VideoEditDetailPage, {
      global: { plugins: [router] },
    })
    await flushPromises()

    // Displays A original and B result cards without any upload dropzone
    expect(wrapper.find('input[type="file"]').exists()).toBe(false)
    expect(wrapper.get('[data-test="media-card-a"]').text()).toContain('原片 · bamboo-duel.mp4')
    expect(wrapper.get('[data-test="media-card-b"]').text()).toContain('V2 · 音频增强')
    expect(wrapper.get('[data-test="audio-prompt-snapshot"]').text()).toContain('V2 强化拔剑金属回响与远雷')

    // Default mode is 重叠对比 (overlay) with split at 50%
    expect(wrapper.get('[data-compare-mode="overlay"]').attributes('aria-selected')).toBe('true')
    expect(wrapper.get('[data-test="overlay-layer-b"]').attributes('style')).toContain('inset(0 0 0 50%)')

    // Adjust split handle with keyboard ArrowRight -> 53%
    const splitHandle = wrapper.get('[data-test="split-handle"]')
    await splitHandle.trigger('keydown', { key: 'ArrowRight' })
    expect(wrapper.get('[data-test="overlay-layer-b"]').attributes('style')).toContain('inset(0 0 0 53%)')

    // Zoom in and reset to 1:1
    await wrapper.get('[data-test="zoom-in"]').trigger('click')
    expect(wrapper.get('.compare-media-transform').attributes('style')).toContain('scale(1.25)')
    await wrapper.get('[data-test="zoom-reset"]').trigger('click')
    expect(wrapper.get('.compare-media-transform').attributes('style')).toContain('scale(1)')

    // Toggle audio track between B result and A original
    const videosInOverlay = wrapper.findAll('video.compare-video')
    expect(videosInOverlay).toHaveLength(2)
    await wrapper.get('[data-audio-source="source"]').trigger('click')
    expect((videosInOverlay[0]!.element as HTMLVideoElement).muted).toBe(false)
    expect((videosInOverlay[1]!.element as HTMLVideoElement).muted).toBe(true)

    await wrapper.get('[data-audio-source="result"]').trigger('click')
    expect((videosInOverlay[0]!.element as HTMLVideoElement).muted).toBe(true)
    expect((videosInOverlay[1]!.element as HTMLVideoElement).muted).toBe(false)

    // Switch to 独立对比 (side-by-side)
    await wrapper.get('[data-compare-mode="side-by-side"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-test="side-by-side-grid"]').exists()).toBe(true)
    expect(wrapper.findAll('[data-test="side-by-side-grid"] video.compare-video')).toHaveLength(2)

    // Switch version in left sidebar from V2 -> V1
    await wrapper.get('[data-version-id="ver-1"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-test="media-card-b"]').text()).toContain('V1 · 音频增强')
    expect(wrapper.get('[data-test="audio-prompt-snapshot"]').text()).toContain('V1 环境风声与雨滴声')

    // Download output
    await wrapper.get('[data-test="download-result-btn"]').trigger('click')
    expect(downloadSpy).toHaveBeenCalledWith('ver-1', 'bamboo-duel-audio-enhanced.mp4')

    // Click 基于此配置重新编辑 -> navigates to /create/video-edit?from=ver-1&kind=enhance_audio
    await wrapper.get('[data-test="sidebar-reedit-btn"]').trigger('click')
    expect(pushSpy).toHaveBeenCalledWith({
      path: '/create/video-edit',
      query: { from: 'ver-1', kind: 'enhance_audio' },
    })

    wrapper.unmount()
  })

  it('polls an active processing task while previewing original A and unlocks comparison once completed', async () => {
    vi.useFakeTimers()
    const runningTask: ErasureTaskItem = {
      id: 've-run-1',
      kind: 'enhance_video',
      status: TaskStatusEnum.PROCESSING,
      stage: 'processing',
      progress: 45,
      source_filename: 'episode-cut.mp4',
      source_media_ref: '/media/video-erasure/sources/1/episode-cut.mp4',
      source_url: '/media/video-erasure/sources/1/episode-cut.mp4',
      source_size_bytes: 10_000_000,
      source_duration_seconds: 120,
      source_width: 720,
      source_height: 1280,
      model_config_id: 21,
      model_name: 'MediaKit 画质增强',
      estimated_cost: 2.4,
      actual_cost: null,
      params: { resolution: '1080p' },
      created_at: '2026-12-15T10:00:00Z',
      updated_at: '2026-12-15T10:00:10Z',
    }
    const doneTask: ErasureTaskItem = {
      ...runningTask,
      status: TaskStatusEnum.COMPLETED,
      stage: 'completed',
      progress: 100,
      result_url: '/media/video-erasure/results/episode-cut-1080p.mp4',
      result_width: 1080,
      result_height: 1920,
      actual_cost: 2.4,
    }

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/video-edit/:taskId', component: VideoEditDetailPage }],
    })
    await router.push('/video-edit/ve-run-1')

    let callCount = 0
    vi.spyOn(api, 'erasureTask').mockImplementation(async () => {
      callCount += 1
      return { code: 0, message: 'ok', data: callCount === 1 ? runningTask : doneTask }
    })
    vi.spyOn(api, 'erasureTaskVersions').mockImplementation(async () => ({
      code: 0,
      message: 'ok',
      data: [callCount <= 1 ? runningTask : doneTask],
    }))

    const wrapper = mount(VideoEditDetailPage, { global: { plugins: [router] } })
    await flushPromises()

    expect(wrapper.text()).toContain('45%')
    expect(wrapper.find('[data-test="split-handle"]').exists()).toBe(false)

    await vi.advanceTimersByTimeAsync(2600)
    await flushPromises()

    expect(wrapper.find('[data-test="split-handle"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('720×1280')
    expect(wrapper.text()).toContain('1080×1920')
    wrapper.unmount()
  })

  it.each(['dark', 'light'] as const)('auto-runs right-side Creation Agent on audio draft, supports undo & manual edits, and starts synthesis only after user confirms (%s)', async theme => {
    document.documentElement.dataset.appTheme = theme

    const draftTask: ErasureTaskItem = {
      id: 'audio-draft-1',
      kind: 'enhance_audio',
      status: TaskStatusEnum.PENDING,
      stage: 'draft',
      progress: 0,
      source_filename: '139.mp4',
      source_media_ref: '/media/video-erasure/sources/1/139.mp4',
      source_url: '/media/video-erasure/sources/1/139.mp4',
      source_size_bytes: 18_454_937,
      source_duration_seconds: 26.08,
      source_width: 854,
      source_height: 480,
      model_config_id: 31,
      model_name: 'SeedAudio 1.5',
      estimated_cost: 2.61,
      actual_cost: null,
      version_number: 1,
      params: {
        intent_preset: 'cinematic_bgm',
        initial_wish: '古风屏风烛火',
        agent_model_config_id: 85,
        output_format: 'wav',
        sample_rate: 48000,
      },
      created_at: '2026-12-15T10:00:00Z',
      updated_at: '2026-12-15T10:00:00Z',
    }

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/video-edit/:taskId', component: VideoEditDetailPage }],
    })
    await router.push('/video-edit/audio-draft-1')

    vi.spyOn(api, 'erasureTask').mockResolvedValue({ code: 0, message: 'ok', data: draftTask })
    vi.spyOn(api, 'erasureTaskVersions').mockResolvedValue({ code: 0, message: 'ok', data: [draftTask] })
    vi.spyOn(api, 'erasureAudioAgentCapabilities').mockResolvedValue({
      code: 0,
      message: 'ok',
      data: {
        enabled: true,
        skill: 'seed-audio-1-5-pe',
        models: [
          { id: 85, name: 'claude-sonnet-5-5', model: 'claude-sonnet-5-5', concurrency: 4, is_default: false },
          { id: 94, name: 'gpt-6.3-astra', model: 'gpt-6.3-astra', concurrency: 10, is_default: true },
        ],
      },
    })
    vi.spyOn(api, 'erasureAudioAgentMessages').mockResolvedValue({
      code: 0,
      message: 'ok',
      data: [],
    })

    const generatedPrompt = '总时长 26.08 秒。古雅室内烛火细微跳动，伴随青年抚胸动作补充轻柔衣料摩擦声，疏朗古琴轻声铺底，结尾柔和收束。'
    let turnCallCount = 0
    const agentTurnSpy = vi.spyOn(api, 'runErasureAudioAgentTurn').mockImplementation(async (_id, payload, onEvent) => {
      turnCallCount += 1
      if (turnCallCount === 1) {
        expect(payload.auto_initial).toBe(true)
        // Must use the exact model chosen by the user on the entry page (85), NEVER silently default to 94!
        expect(payload.model_config_id).toBe(85)
        onEvent({
          type: 'user_message',
          message: {
            id: 'u-1',
            role: 'user',
            content: '请分析当前视频画面，并按官方 seed-audio-1-5-pe 技能生成具体的声音增强提示词',
            status: 3,
            created_at: '2026-12-15T10:00:01Z',
          },
        })
        onEvent({
          type: 'steps',
          started_at: '2026-12-15T10:00:01Z',
          steps: [
            { id: 'step-frames', kind: 'status', label: '抽样读取原片关键画面与上下文', status: 'completed', detail: '已提取 4 帧关键画面' },
            { id: 'step-skill', kind: 'thinking', label: '执行官方 seed-audio-1-5-pe 技能生成提示词', status: 'running', detail: '识别到烛光屏风与抚胸动作…' },
          ],
        })
        onEvent({ type: 'prompt_delta', prompt: generatedPrompt })
        onEvent({
          type: 'done',
          prompt: generatedPrompt,
          message: {
            id: 'a-1',
            role: 'assistant',
            content: '已结合视频画面与官方 seed-audio-1-5-pe 技能生成第一版声音提示词，请在左侧确认或继续修改。',
            status: 3,
            steps: [
              { id: 'step-frames', kind: 'status', label: '抽样读取原片关键画面与上下文', status: 'completed' },
              { id: 'step-skill', kind: 'thinking', label: '执行官方 seed-audio-1-5-pe 技能生成提示词', status: 'completed' },
            ],
            prompt_change: {
              id: 'chg-1',
              before: '',
              after: generatedPrompt,
              reverted: false,
            },
            usage: { requests: 1, input_tokens: 800, output_tokens: 160 },
            created_at: '2026-12-15T10:00:03Z',
          },
        })
      } else {
        const revised = '总时长 26.08 秒。古雅室内烛火细微跳动，伴随青年抚胸动作补充轻柔衣料摩擦声，窗外夜风低回，不要音乐。'
        onEvent({
          type: 'done',
          prompt: revised,
          message: {
            id: 'a-2',
            role: 'assistant',
            content: '已去掉背景配乐，只保留真实环境底声与动作拟音。',
            status: 3,
            prompt_change: {
              id: 'chg-2',
              before: generatedPrompt,
              after: revised,
              reverted: false,
            },
            created_at: '2026-12-15T10:00:08Z',
          },
        })
      }
    })

    const undoSpy = vi.spyOn(api, 'undoErasureAudioAgentChange').mockResolvedValue({
      code: 0,
      message: 'ok',
      data: {
        prompt: generatedPrompt,
        messages: [
          {
            id: 'a-1',
            role: 'assistant',
            content: '已还原到上一版声音提示词。',
            status: 3,
            prompt_change: { id: 'chg-2', before: generatedPrompt, after: 'x', reverted: true },
            created_at: '2026-12-15T10:00:09Z',
          },
        ],
      },
    })

    vi.spyOn(api, 'patchErasureAudioDraft').mockImplementation(async (_id, body) => ({
      code: 0,
      message: 'ok',
      data: {
        ...draftTask,
        params: { ...draftTask.params, prompt: body.prompt ?? '' },
      },
    }))

    const startSpy = vi.spyOn(api, 'startErasureAudioTask').mockImplementation(async (_id, body) => ({
      code: 0,
      message: 'ok',
      data: {
        ...draftTask,
        status: TaskStatusEnum.COMPLETED,
        stage: 'completed',
        progress: 100,
        result_url: '/media/video-erasure/results/139-enhanced.mp4',
        actual_cost: 2.61,
        params: { ...draftTask.params, prompt: body.prompt },
      },
    }))

    const wrapper = mount(VideoEditDetailPage, { global: { plugins: [router] } })
    await flushPromises()

    // Right-side Creation Agent panel is open and automatically ran initial prompt generation into center workbench
    expect(wrapper.find('[data-test="video-edit-agent-panel"]').exists()).toBe(true)
    expect(agentTurnSpy).toHaveBeenCalledTimes(1)
    const promptBox = wrapper.get('[data-test="detail-audio-prompt"]')
    expect((promptBox.element as HTMLTextAreaElement).value).toBe(generatedPrompt)
    expect(wrapper.get('[data-test="audio-prompt-char-count"]').text()).toBe(`${generatedPrompt.length} / 4000`)

    // Spacious resizable prompt workbench defaults to 44% height and supports one-click expand (64%) & keyboard resize
    const promptWorkbench = wrapper.get('[data-test="detail-audio-workbench"]')
    expect(promptWorkbench.attributes('style')).toContain('height: 44%')
    await wrapper.get('[data-test="toggle-prompt-expand"]').trigger('click')
    expect(promptWorkbench.attributes('style')).toContain('height: 64%')
    expect(wrapper.get('[data-test="toggle-prompt-expand"]').text()).toContain('还原比例')
    await wrapper.get('[data-test="toggle-prompt-expand"]').trigger('click')
    expect(promptWorkbench.attributes('style')).toContain('height: 44%')
    const paneResizer = wrapper.get('[data-test="prompt-pane-resizer"]')
    await paneResizer.trigger('keydown', { key: 'ArrowUp' })
    expect(promptWorkbench.attributes('style')).toContain('height: 48%')
    await paneResizer.trigger('keydown', { key: 'Home' })
    expect(promptWorkbench.attributes('style')).toContain('height: 44%')

    // Before synthesis: Card A (Original) is active, Card B is pending, single-row toolbar shows Step 2/2 & A/B track status, and video uses native controls
    expect(wrapper.get('[data-test="media-card-a"]').classes()).toContain('is-active')
    expect(wrapper.get('[data-test="media-card-b"]').classes()).toContain('is-pending')
    expect(wrapper.get('[data-test="media-card-b"]').classes()).not.toContain('is-active')
    expect(wrapper.get('.stage-toolbar [data-test="draft-step-banner"]').text()).toContain('步骤 2 / 2')
    expect(wrapper.find('.overlay-frame [data-test="draft-step-banner"]').exists()).toBe(false)
    expect(wrapper.get('[data-audio-source="source"]').classes()).toContain('is-active')
    expect(wrapper.get('[data-audio-source="result"]').attributes('disabled')).toBeDefined()
    expect(wrapper.get('[data-audio-source="result"]').text()).toContain('增强音轨 B · 待合成')
    expect(wrapper.get('video.compare-video').attributes('controls')).toBeDefined()
    expect(wrapper.find('.stage-transport').exists()).toBe(false)

    // User clicks quick suggestion chip in right-side Agent ("不要背景配乐") -> updates center prompt box
    const noMusicChip = wrapper.findAll('.video-edit-agent-panel__chip').find(btn => btn.text().includes('不要背景配乐'))
    expect(noMusicChip).toBeDefined()
    await noMusicChip!.trigger('click')
    await flushPromises()
    expect(agentTurnSpy).toHaveBeenCalledTimes(2)
    expect((promptBox.element as HTMLTextAreaElement).value).toContain('不要音乐')

    // User clicks Undo on the Agent's change card -> restores previous prompt
    const undoButtons = wrapper.findAll('[data-test="undo-audio-prompt-change"]')
    await undoButtons[undoButtons.length - 1]!.trigger('click')
    await flushPromises()
    expect(undoSpy).toHaveBeenCalledWith('audio-draft-1', 'chg-2')
    expect((promptBox.element as HTMLTextAreaElement).value).toBe(generatedPrompt)

    // User manually edits the prompt in the center textarea
    const manualEdited = `${generatedPrompt} 脚步落在木地板上清晰沉稳。`
    await promptBox.setValue(manualEdited)

    // User confirms prompt and starts audio enhancement
    const startBtn = wrapper.get('[data-test="confirm-start-audio-btn"]')
    expect(startBtn.text()).toContain('确认提示词，开始音频增强')
    await startBtn.trigger('click')
    await flushPromises()

    expect(startSpy).toHaveBeenCalledWith('audio-draft-1', expect.objectContaining({
      prompt: manualEdited,
      output_format: 'wav',
      sample_rate: 48000,
    }))
    // Unlocks Before/After comparison handle on the stage and auto-switches top audio switcher to enhanced B
    expect(wrapper.find('[data-test="split-handle"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="draft-step-banner"]').exists()).toBe(false)
    expect(wrapper.get('[data-test="media-card-b"]').classes()).toContain('is-active')
    expect(wrapper.get('[data-audio-source="result"]').attributes('disabled')).toBeUndefined()
    expect(wrapper.get('[data-audio-source="result"]').classes()).toContain('is-active')

    // Left media cards A and B also toggle the top active audio track directly
    await wrapper.get('[data-test="media-card-a"]').trigger('click')
    expect(wrapper.get('[data-test="media-card-a"]').classes()).toContain('is-active')
    expect(wrapper.get('[data-audio-source="source"]').classes()).toContain('is-active')
    await wrapper.get('[data-test="media-card-b"]').trigger('click')
    expect(wrapper.get('[data-test="media-card-b"]').classes()).toContain('is-active')
    expect(wrapper.get('[data-audio-source="result"]').classes()).toContain('is-active')

    wrapper.unmount()
  })

  it.each(['dark', 'light'] as const)('automatically recovers backend-persisted prompt and messages if SSE stream disconnects during slow reasoning (%s)', async theme => {
    document.documentElement.dataset.appTheme = theme
    const recoveredPrompt = '总时长 26.08 秒。完整保留原片对白，补充古典室内烛火微响、丝绸摩擦与木地板远去脚步声。'

    const initialDraft: ErasureTaskItem = {
      id: 'slow-reasoning-draft',
      kind: 'enhance_audio',
      status: TaskStatusEnum.PENDING,
      stage: 'draft',
      progress: 0,
      source_filename: '139.mp4',
      source_media_ref: '/media/video-erasure/sources/2/139.mp4',
      source_url: '/media/video-erasure/sources/2/139.mp4',
      source_size_bytes: 18_454_937,
      source_duration_seconds: 26.08,
      source_width: 854,
      source_height: 480,
      model_config_id: 315,
      model_name: 'SeedAudio 1.5',
      estimated_cost: 2.61,
      params: {
        intent_preset: 'auto_foley',
        agent_model_config_id: 94,
        output_format: 'wav',
        sample_rate: 48000,
      },
      created_at: '2026-12-15T10:41:02Z',
      updated_at: '2026-12-15T10:41:02Z',
    }

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/video-edit/:taskId', component: VideoEditDetailPage }],
    })
    await router.push('/video-edit/slow-reasoning-draft')

    let taskFetchCount = 0
    vi.spyOn(api, 'erasureTask').mockImplementation(async () => {
      taskFetchCount += 1
      if (taskFetchCount === 1) {
        return { code: 0, message: 'ok', data: initialDraft }
      }
      return {
        code: 0,
        message: 'ok',
        data: {
          ...initialDraft,
          params: { ...initialDraft.params, prompt: recoveredPrompt },
        },
      }
    })
    vi.spyOn(api, 'erasureTaskVersions').mockResolvedValue({ code: 0, message: 'ok', data: [initialDraft] })
    vi.spyOn(api, 'erasureAudioAgentCapabilities').mockResolvedValue({
      code: 0,
      message: 'ok',
      data: {
        enabled: true,
        skill: 'seed-audio-1-5-pe',
        models: [{ id: 94, name: 'gpt-6.3-astra', model: 'gpt-6.3-astra', concurrency: 10, is_default: true }],
      },
    })

    let msgFetchCount = 0
    vi.spyOn(api, 'erasureAudioAgentMessages').mockImplementation(async () => {
      msgFetchCount += 1
      if (msgFetchCount === 1) {
        return { code: 0, message: 'ok', data: [] }
      }
      return {
        code: 0,
        message: 'ok',
        data: [
          {
            id: 'u-1',
            role: 'user',
            content: '请分析当前视频画面，并按官方 seed-audio-1-5-pe 技能生成具体的声音增强提示词',
            status: 3,
            created_at: '2026-12-15T10:41:03Z',
          },
          {
            id: 'a-1',
            role: 'assistant',
            content: '已为你生成具体声音增强提示词，请确认后点击开始音频增强。',
            status: 3,
            prompt_change: { id: 'chg-rec', before: '', after: recoveredPrompt, reverted: false },
            created_at: '2026-12-15T10:42:29Z',
          },
        ],
      }
    })

    vi.spyOn(api, 'runErasureAudioAgentTurn').mockImplementation(async (_id, _payload, onEvent) => {
      onEvent({
        type: 'steps',
        started_at: '2026-12-15T10:41:03Z',
        steps: [{ id: 'step-skill', kind: 'thinking', label: '执行官方 seed-audio-1-5-pe 技能生成提示词', status: 'running' }],
      })
      throw new Error('network stream closed by proxy')
    })

    const wrapper = mount(VideoEditDetailPage, { global: { plugins: [router] } })
    await flushPromises()

    // Recovered backend prompt seamlessly without displaying a false failure alert
    const promptBox = wrapper.get('[data-test="detail-audio-prompt"]')
    expect((promptBox.element as HTMLTextAreaElement).value).toBe(recoveredPrompt)
    expect(wrapper.find('.video-edit-agent-panel__retry').exists()).toBe(false)
    expect(wrapper.get('[data-test="confirm-start-audio-btn"]').attributes('disabled')).toBeUndefined()
    expect(wrapper.get('.stage-toolbar [data-test="draft-step-banner"]').text()).toContain('步骤 2 / 2')

    wrapper.unmount()
  })

  it('does not silently pick a default model or auto-run if a legacy draft has no agent_model_config_id', async () => {
    const legacyDraft: ErasureTaskItem = {
      id: 'legacy-audio-draft',
      kind: 'enhance_audio',
      status: TaskStatusEnum.PENDING,
      stage: 'draft',
      progress: 0,
      source_filename: 'legacy.mp4',
      source_media_ref: '/media/video-erasure/sources/1/legacy.mp4',
      source_url: '/media/video-erasure/sources/1/legacy.mp4',
      source_size_bytes: 4096,
      source_duration_seconds: 12,
      source_width: 854,
      source_height: 480,
      model_config_id: 31,
      model_name: 'SeedAudio 1.5',
      estimated_cost: 1.2,
      params: {
        intent_preset: 'auto_foley',
        output_format: 'wav',
        sample_rate: 48000,
      },
      created_at: '2026-12-15T10:00:00Z',
      updated_at: '2026-12-15T10:00:00Z',
    }

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/video-edit/:taskId', component: VideoEditDetailPage }],
    })
    await router.push('/video-edit/legacy-audio-draft')

    vi.spyOn(api, 'erasureTask').mockResolvedValue({ code: 0, message: 'ok', data: legacyDraft })
    vi.spyOn(api, 'erasureTaskVersions').mockResolvedValue({ code: 0, message: 'ok', data: [legacyDraft] })
    vi.spyOn(api, 'erasureAudioAgentCapabilities').mockResolvedValue({
      code: 0,
      message: 'ok',
      data: {
        enabled: true,
        skill: 'seed-audio-1-5-pe',
        models: [{ id: 94, name: 'gpt-6.3-astra', model: 'gpt-6.3-astra', concurrency: 10, is_default: true }],
      },
    })
    vi.spyOn(api, 'erasureAudioAgentMessages').mockResolvedValue({ code: 0, message: 'ok', data: [] })
    const turnSpy = vi.spyOn(api, 'runErasureAudioAgentTurn')

    const wrapper = mount(VideoEditDetailPage, { global: { plugins: [router] } })
    await flushPromises()

    expect(turnSpy).not.toHaveBeenCalled()
    expect(wrapper.get('[aria-label="助手模型"]').text()).toContain('选择助手模型')
    wrapper.unmount()
  })
})
