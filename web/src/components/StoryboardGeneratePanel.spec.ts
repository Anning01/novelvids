import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import AppButton from '@/components/AppButton.vue'
import StoryboardGeneratePanel from '@/components/StoryboardGeneratePanel.vue'
import { skillsApi, type CreativeSkill } from '@/features/creation-agent/skillsApi'
import MaterialMentionInput from '@/features/workbench/components/MaterialMentionInput.vue'
import { buildVoiceReferenceMappings, injectEditableVoiceReferenceInstruction } from '@/shared/voiceReferencePrompt'
import type { Chapter, VideoGenerationCapabilities, VideoGenerationModel } from '@/types'

const baseCaps: VideoGenerationCapabilities = {
  resolutions: ['720p', '1080p'],
  aspect_ratios: ['16:9', '9:16'],
  aspect_ratios_by_mode: { reference: ['16:9', '9:16'], keyframes: ['16:9', '9:16'] },
  output_formats: ['mp4'],
  generation_modes: ['reference', 'keyframes'],
  duration_min: 4,
  duration_max: 30,
  supports_auto_duration: true,
  supports_audio: true,
  supports_return_last_frame: true,
  max_reference_images: 10,
  max_reference_videos: 3,
  max_reference_audios: 3,
  reference_video_duration_max: 30,
  reference_video_total_duration_max: 30,
  reference_audio_duration_max: 30,
  reference_audio_total_duration_max: 30,
  reference_image_formats: ['png', 'jpg'],
  reference_video_formats: ['mp4'],
  reference_video_codecs: ['h264'],
  reference_video_audio_codecs: ['aac'],
  reference_video_resolutions: ['720p'],
  reference_image_max_size_mb: 20,
  reference_video_max_size_mb: 100,
  reference_media_duration_min: 2,
  reference_media_ratio_min: 0.4,
  reference_media_ratio_max: 2.5,
  reference_media_side_min: 300,
  reference_media_side_max: 4096,
  reference_video_pixels_min: 409600,
  reference_video_pixels_max: 8295044,
  reference_video_fps_min: 24,
  reference_video_fps_max: 60,
  default_resolution: '720p',
  default_aspect_ratio: '16:9',
  default_output_format: 'mp4',
  default_generate_audio: true,
}

const videoModels: VideoGenerationModel[] = [
  {
    config_id: 101,
    name: 'Seedance-2.5',
    model: 'doubao-seedance-2-5',
    model_type: 'seedance_2_5',
    concurrency: 3,
    is_default: true,
    optimizer_skill: 'sd25-pe',
    capabilities: { ...baseCaps, duration_min: 4, duration_max: 30 },
  },
  {
    config_id: 102,
    name: 'Seedance-2.0',
    model: 'doubao-seedance-2-0',
    model_type: 'seedance_2',
    concurrency: 3,
    optimizer_skill: 'sd2-pe',
    capabilities: { ...baseCaps, duration_min: 4, duration_max: 15 },
  },
  {
    config_id: 103,
    name: 'HappyWan-2.6',
    model: 'happywan-2.6-i2v',
    model_type: 'wan_3',
    concurrency: 2,
    optimizer_skill: 'happywan-pe',
    capabilities: { ...baseCaps, duration_min: 5, duration_max: 45 },
  },
]

const skillItems: CreativeSkill[] = [
  {
    id: -1,
    task: 'storyboard',
    name: '分镜解析 1.5',
    description: '新增导演级分镜规划，优化角色站位和动作情绪，丰富镜头内容表达和提升分镜连贯',
    version_label: '1.5',
    instructions: '',
    references: [],
    is_active: true,
    builtin: true,
  },
  {
    id: 0,
    task: 'storyboard',
    name: '分镜解析 1.0',
    description: '官方标准分镜解析版本，忠实还原剧本场次、动作与对白时间轴',
    version_label: '1.0',
    instructions: '',
    references: [],
    is_active: true,
    builtin: true,
  },
  {
    id: 12,
    task: 'storyboard',
    name: '我的爽剧分镜',
    description: '高密度反转特调',
    version: 2,
    version_label: 'v2',
    instructions: '',
    references: [],
    is_active: true,
    builtin: false,
  },
]

const chapter: Chapter = {
  id: 1,
  novel_id: 9,
  number: 1,
  name: '断情绝义',
  content: '苏玄走进大殿。',
  created_at: '',
  updated_at: '',
}

describe('StoryboardGeneratePanel', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
    sessionStorage.clear()
    vi.spyOn(skillsApi, 'list').mockResolvedValue({
      code: 0,
      message: 'ok',
      data: { items: skillItems, default_skill_id: -1 },
    })
    vi.spyOn(skillsApi, 'models').mockResolvedValue({
      code: 0,
      message: 'ok',
      data: [{ id: 33, name: 'GPT-5.4 Strict', model: 'gpt-5.4', is_default: true }],
    })
  })

  it.each(['light', 'dark'])('页面内联展示分镜版本卡片、按视频模型联动置灰时长档位并一次提交融合参数 (%s)', async theme => {
    document.documentElement.dataset.appTheme = theme
    const wrapper = mount(StoryboardGeneratePanel, {
      props: {
        projectId: 9,
        chapter,
        videoModels,
        initialShotDurationMax: 30,
      },
      global: { components: { AppButton } },
    })
    try {
      await flushPromises()
      // 页面内联直显，无弹窗遮罩，无重复手动创建按钮，推理模型与辅助生成直接展开
      expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
      expect(wrapper.find('[data-test="sb-manual-create"]').exists()).toBe(false)
      expect(wrapper.find('button[aria-label="选择分镜模型"]').exists()).toBe(true)
      expect(wrapper.find('[role="switch"][aria-label="生成空间定位图"]').exists()).toBe(true)
      expect(wrapper.find('[role="switch"][aria-label="同时生成故事版"]').exists()).toBe(true)

      // 默认选中导演级 1.5 版本（default_skill_id = -1）
      expect(wrapper.get('[data-test="sb-skill-trigger"]').text()).toContain('1.5')
      expect(wrapper.get('[data-test="sb-skill-trigger"]').text()).toContain('分镜解析 1.5')
      // 默认选中 Seedance-2.5 (上限 30s, sd25-pe)：30s 可选且选中，45s 置灰禁用
      expect(wrapper.get('[data-test="sb-optimizer-bar"]').text()).toContain('sd25-pe')
      expect(wrapper.get('[data-test="sb-duration-30"]').attributes('aria-checked')).toBe('true')
      expect(wrapper.get('[data-test="sb-duration-45"]').attributes('disabled')).toBeDefined()

      // 打开版本下拉切换到用户自定义版本 v2
      await wrapper.get('[data-test="sb-skill-trigger"]').trigger('click')
      expect(wrapper.findAll('[role="option"]')).toHaveLength(3)
      await wrapper.get('[data-test="sb-skill-option-12"]').trigger('click')
      expect(wrapper.get('[data-test="sb-skill-trigger"]').text()).toContain('v2')

      // 切换目标视频模型到 Seedance-2.0 (上限 15s) -> 时长自动从 30s 收敛到 15s，20s/30s/45s 全部禁用
      await wrapper.setProps({ initialVideoModelId: '102' })
      await flushPromises()
      expect(wrapper.get('[data-test="sb-optimizer-bar"]').text()).toContain('sd2-pe')
      expect(wrapper.get('[data-test="sb-duration-15"]').attributes('aria-checked')).toBe('true')
      expect(wrapper.get('[data-test="sb-duration-20"]').attributes('disabled')).toBeDefined()
      expect(wrapper.get('[data-test="sb-duration-30"]').attributes('disabled')).toBeDefined()

      // 切换到 HappyWan-2.6 (上限 45s, happywan-pe) -> 45s 解锁可选
      await wrapper.setProps({ initialVideoModelId: '103' })
      await flushPromises()
      expect(wrapper.get('[data-test="sb-optimizer-bar"]').text()).toContain('happywan-pe')
      // 默认关闭直出提示词优化
      const optimizeSwitch = wrapper.get('[data-test="sb-optimizer-bar"] [role="switch"]')
      expect(optimizeSwitch.attributes('aria-checked')).toBe('false')
      expect(wrapper.get('[data-test="sb-duration-45"]').attributes('disabled')).toBeUndefined()
      await wrapper.get('[data-test="sb-duration-45"]').trigger('click')
      expect(wrapper.get('[data-test="sb-duration-45"]').attributes('aria-checked')).toBe('true')

      // 默认未开启时提交 autoOptimizeVideoPrompts: false
      await wrapper.get('[data-test="sb-confirm-generate"]').trigger('click')
      expect(wrapper.emitted('confirm')?.[0]?.[0]).toEqual({
        skillId: 12,
        assistantModelConfigId: 33,
        videoModelConfigId: 103,
        shotDurationMax: 45,
        autoOptimizeVideoPrompts: false,
        generateBlockingMaps: false,
        storyboardEnabled: false,
        sheetModelConfigId: undefined,
        replaceExisting: false,
      })

      // 手动打开开关后提交 autoOptimizeVideoPrompts: true
      await optimizeSwitch.trigger('click')
      expect(optimizeSwitch.attributes('aria-checked')).toBe('true')
      await wrapper.get('[data-test="sb-confirm-generate"]').trigger('click')
      expect(wrapper.emitted('confirm')?.[1]?.[0]).toEqual({
        skillId: 12,
        assistantModelConfigId: 33,
        videoModelConfigId: 103,
        shotDurationMax: 45,
        autoOptimizeVideoPrompts: true,
        generateBlockingMaps: false,
        storyboardEnabled: false,
        sheetModelConfigId: undefined,
        replaceExisting: false,
      })
    } finally {
      wrapper.unmount()
      delete document.documentElement.dataset.appTheme
    }
  })

  it.each(['light', 'dark'])('覆盖加载态、空态、错误重试、键盘 Escape 与 1.5 素材引用音色胶囊渲染 (%s)', async theme => {
    document.documentElement.dataset.appTheme = theme
    let resolveSkills!: (val: Awaited<ReturnType<typeof skillsApi.list>>) => void
    vi.spyOn(skillsApi, 'list').mockImplementationOnce(
      () => new Promise(resolve => {
        resolveSkills = resolve
      }),
    )

    const wrapper = mount(StoryboardGeneratePanel, {
      props: {
        projectId: 9,
        chapter,
        videoModels: [],
        replaceExisting: true,
        existingSceneCount: 8,
        errorMessage: '上游连接超时，请重试',
      },
      global: { components: { AppButton } },
    })
    try {
      // 1. 加载态、无视频模型空态与错误提示横幅
      expect(wrapper.get('[data-test="sb-skill-trigger"]').attributes('disabled')).toBeDefined()
      expect(wrapper.get('[data-test="sb-skill-trigger"]').text()).toContain('正在读取分镜版本')
      expect(wrapper.text()).toContain('当前暂未启用视频模型')
      expect(wrapper.get('[role="alert"]').text()).toContain('上游连接超时，请重试')

      // 2. 空技能列表态 -> 失败态 -> 点击重试恢复 1.5 / 1.0 / v2 列表与徽标样式
      resolveSkills({ code: 0, message: 'ok', data: { items: [], default_skill_id: -1 } })
      await flushPromises()
      expect(wrapper.get('[data-test="sb-skill-trigger"]').text()).toContain('暂无可用分镜技能')

      vi.spyOn(skillsApi, 'list').mockRejectedValueOnce(new Error('技能读取失败'))
      await (wrapper.vm as unknown as { $: { setupState: { loadSkills: () => Promise<void> } } }).$.setupState.loadSkills()
      await flushPromises()
      expect(wrapper.text()).toContain('技能读取失败')

      vi.spyOn(skillsApi, 'list').mockResolvedValueOnce({
        code: 0,
        message: 'ok',
        data: { items: skillItems, default_skill_id: -1 },
      })
      const retryBtn = wrapper.findAll('button').find(btn => btn.text() === '重试')!
      await retryBtn.trigger('click')
      await flushPromises()

      expect(wrapper.get('.sb-skill-badge').classes()).toContain('is-v15')
      await wrapper.get('[data-test="sb-skill-trigger"]').trigger('click')
      expect(wrapper.find('[data-test="sb-skill-menu"]').exists()).toBe(true)
      expect(wrapper.get('[data-test="sb-skill-option--1"] .sb-skill-badge').classes()).toContain('is-v15')
      expect(wrapper.get('[data-test="sb-skill-option-0"] .sb-skill-badge').classes()).toContain('is-v10')
      expect(wrapper.get('[data-test="sb-skill-option-12"] .sb-skill-badge').classes()).toContain('is-custom')

      // 键盘 Escape 先收起版本下拉，再次按 Escape 退出重新解析面板
      window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
      await flushPromises()
      expect(wrapper.find('[data-test="sb-skill-menu"]').exists()).toBe(false)
      window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
      expect(wrapper.emitted('cancel')).toHaveLength(1)

      // 3. 验证 1.5 提示词在 ### 素材引用 注入角色音色参考后，在编辑器内正确渲染角色与音频胶囊
      const rawDirectorPrompt = [
        '画风: 3D写实国风',
        '',
        '### 素材引用',
        '【人物】',
        '@{苏玄}对应苏玄，只采用外貌、发型和服装。',
        '【场景】',
        '@{天衍宗宫殿内殿}参考天衍宗宫殿内殿，只采用空间布局、建筑和光线，不采用图中人物。',
        '',
        '### 画面描写',
        '',
        '镜号：1 | 场次：夜晚 | 天衍宗宫殿内殿 | 2.5s | 近景 | 平视 | 固定 | （苏玄停在门前）苏玄侧头开口。 | 备注：无',
        '台词：[冷硬] 苏玄: 不用你管！',
        '音效：无',
      ].join('\n')

      const mappings = buildVoiceReferenceMappings({
        prompt: rawDirectorPrompt,
        assets: [{ assetId: 1, name: '苏玄', aliases: [], referenceId: 77 }],
      })
      const withVoice = injectEditableVoiceReferenceInstruction(rawDirectorPrompt, mappings)
      expect(withVoice).toContain('### 素材引用\n【人物】\n@{苏玄}对应苏玄')
      expect(withVoice).toContain('角色音色参考：\n@音频1 对应角色 @{苏玄}')

      const editorWrapper = mount(MaterialMentionInput, {
        props: {
          modelValue: withVoice,
          materials: [],
          mentions: [
            {
              edgeKey: 'char-1',
              nodeKey: 'char-1',
              name: '苏玄',
              syntax: '@{苏玄}',
              prompt: '',
              previewUrl: '/media/su.png',
              hasImage: true,
              mediaKind: 'image',
              assetCategory: 'person',
              mode: 'reference_image',
            },
            {
              edgeKey: 'audio-1',
              nodeKey: 'audio-1',
              name: '青年清冷男声',
              syntax: '@音频1',
              prompt: '',
              previewUrl: '',
              hasImage: false,
              mediaKind: 'audio',
              mode: 'reference_audio',
            },
          ],
          label: '分镜提示词',
        },
      })
      await flushPromises()
      const chips = editorWrapper.findAll('.workbench-inline-mention')
      expect(chips.length).toBeGreaterThanOrEqual(3) // @{苏玄} x2 + @音频1
      expect(chips.some(c => c.attributes('data-marker') === '@{苏玄}')).toBe(true)
      expect(chips.some(c => c.attributes('data-marker') === '@音频1')).toBe(true)
      editorWrapper.unmount()
    } finally {
      wrapper.unmount()
      delete document.documentElement.dataset.appTheme
    }
  })
})
