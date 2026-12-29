import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { api } from '@/api'
import AppButton from '@/components/AppButton.vue'
import AudioReferencePicker from './AudioReferencePicker.vue'
import type { AudioReference } from '@/types'

vi.mock('@/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api')>()
  return {
    ...actual,
    api: {
      ...actual.api,
      audioReferences: vi.fn(),
      uploadAudioReference: vi.fn(),
      trimAudioReference: vi.fn(),
      projectVoiceVideos: vi.fn(),
      extractAudioReferenceFromVideo: vi.fn(),
    },
  }
})

const voice: AudioReference = {
  id: 9,
  nickname: '羽宁参考音色',
  gender: '女',
  audio_url: '/media/audio-references/yuning.wav',
  avatar_url: '',
  asset_id: 'upload-yuning',
  source: 'upload',
  duration: 4.5,
  is_active: true,
  created_at: '',
  updated_at: '',
}

function mountPicker(
  startInUpload = false,
  novelId?: number,
  extraProps: Record<string, unknown> = {},
) {
  return mount(AudioReferencePicker, {
    props: { open: true, startInUpload, novelId, ...extraProps },
    global: {
      components: { AppButton },
      stubs: { Teleport: true },
    },
  })
}

describe('AudioReferencePicker', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    vi.mocked(api.audioReferences).mockResolvedValue({
      code: 0,
      message: 'ok',
      data: {
        items: [voice],
        pagination: { total: 1, page: 1, page_size: 24, pages: 1 },
      },
    })
  })

  it('加载音频库并返回选中的音色', async () => {
    const wrapper = mountPicker(false, 17)
    await flushPromises()

    expect(api.audioReferences).toHaveBeenCalledWith(1, '', {}, 17)
    expect(wrapper.text()).toContain('羽宁参考音色')
    expect(wrapper.text()).toContain('0:04.5')
    expect(wrapper.get('.audio-picker__list').attributes()).toMatchObject({
      tabindex: '0',
      'aria-label': '音色列表，可滚动浏览',
      'aria-busy': 'false',
    })
    await wrapper.get('.audio-picker__item-main').trigger('click')
    expect(wrapper.emitted('choose')?.[0]).toEqual([voice])
  })

  it('从音频库入口直接打开上传表单并选择上传结果', async () => {
    vi.mocked(api.uploadAudioReference).mockResolvedValue({
      code: 0,
      message: 'ok',
      data: voice,
    })
    const wrapper = mountPicker(true, 17)
    await flushPromises()
    const file = new File([new Uint8Array([1, 2, 3])], 'yuning.WAV', { type: 'audio/wav' })
    const input = wrapper.get<HTMLInputElement>('input[type="file"]')
    Object.defineProperty(input.element, 'files', { configurable: true, value: [file] })
    await input.trigger('change')
    await wrapper.get('form').trigger('submit')
    await flushPromises()

    expect(api.uploadAudioReference).toHaveBeenCalledWith(file, 'yuning', '未设置', 17)
    expect(wrapper.emitted('choose')?.[0]).toEqual([voice])
  })

  it('用户上传音色可裁剪为新副本并保留原音色', async () => {
    const clipped = { ...voice, id: 10, nickname: '羽宁参考音色 · 裁剪', duration: 2.5 }
    vi.mocked(api.trimAudioReference).mockResolvedValue({ code: 0, message: 'ok', data: clipped })
    const wrapper = mountPicker(false, 17)
    await flushPromises()

    await wrapper.get('button[aria-label="裁剪羽宁参考音色"]').trigger('click')
    expect(wrapper.text()).toContain('裁剪音色副本')
    expect(wrapper.find('.audio-picker__existing-trim input[type="number"]').exists()).toBe(false)
    const inputs = wrapper.findAll<HTMLInputElement>('.audio-picker__existing-trim input[type="range"]')
    expect(inputs).toHaveLength(2)
    expect(inputs[0]!.attributes('aria-label')).toBe('裁剪开始时间')
    expect(inputs[1]!.attributes('aria-label')).toBe('裁剪结束时间')
    await inputs[0]!.setValue('1')
    await wrapper.findAll<HTMLInputElement>('.audio-picker__existing-trim input[type="range"]')[1]!.setValue('3.5')
    expect(wrapper.text()).toContain('已选 2.5s')
    await wrapper.get('.audio-picker__existing-trim footer button').trigger('click')
    await flushPromises()

    expect(api.trimAudioReference).toHaveBeenCalledWith(9, 1, 3.5, 17)
    expect(wrapper.emitted('choose')?.at(-1)).toEqual([clipped])
  })

  it('支持选择第几集、第几个分镜、第几个版本并按起止秒数截取绑定为角色音色', async () => {
    vi.mocked(api.projectVoiceVideos).mockResolvedValue({
      code: 0,
      message: 'ok',
      data: [
        {
          video_id: 91,
          chapter_id: 1,
          chapter_number: 1,
          chapter_name: '初入武科',
          scene_id: 21,
          scene_sequence: 1,
          scene_description: '@{陈凡}在教室思考报名费',
          version_number: 1,
          is_current: true,
          tag: '',
          video_url: '/media/videos/91.mp4',
          duration: 8,
        },
        {
          video_id: 101,
          chapter_id: 2,
          chapter_number: 2,
          chapter_name: '雨夜质问',
          scene_id: 31,
          scene_sequence: 1,
          scene_description: '@{陆衍}推门质问',
          version_number: 1,
          is_current: true,
          tag: '',
          video_url: '/media/videos/101.mp4',
          duration: 8,
        },
        {
          video_id: 102,
          chapter_id: 2,
          chapter_number: 2,
          chapter_name: '雨夜质问',
          scene_id: 31,
          scene_sequence: 1,
          scene_description: '@{陆衍}推门质问',
          version_number: 2,
          is_current: false,
          tag: '',
          video_url: '/media/videos/102.mp4',
          duration: 10,
        },
      ],
    })
    const extracted: AudioReference = {
      ...voice,
      id: 25,
      nickname: '陆衍 · 第2集分镜1原声',
      gender: '男',
      duration: 4.5,
    }
    vi.mocked(api.extractAudioReferenceFromVideo).mockResolvedValue({
      code: 0,
      message: 'ok',
      data: extracted,
    })

    const wrapper = mountPicker(false, 17, {
      defaultName: '陆衍',
      defaultGender: '男',
      initialChapterId: 1,
    })
    await flushPromises()

    const extractBtn = wrapper.findAll('button').find(btn => btn.text().includes('从分镜视频截取'))
    expect(extractBtn).toBeTruthy()
    await extractBtn!.trigger('click')
    await flushPromises()

    expect(api.projectVoiceVideos).toHaveBeenCalledWith(17)
    // 初始定位到第 1 集，且分镜文案清理了 @{...} 标记
    expect(wrapper.find('.audio-picker__video-extract video.audio-range__video').attributes('src')).toBe('/media/videos/91.mp4')
    expect(wrapper.text()).toContain('陈凡在教室思考报名费')
    expect(wrapper.text()).not.toContain('@{陈凡}')

    // 三级联动：切换到第 2 集 -> 分镜 1 -> 第 2 个版本
    const findSelect = (label: string) =>
      wrapper.findAllComponents({ name: 'AppSelect' }).find(item => item.props('ariaLabel') === label)!
    findSelect('选择集数').vm.$emit('update:modelValue', '2')
    await flushPromises()
    expect(wrapper.find('.audio-picker__video-extract video.audio-range__video').attributes('src')).toBe('/media/videos/101.mp4')

    findSelect('选择视频版本').vm.$emit('update:modelValue', '102')
    await flushPromises()

    expect(wrapper.find('.audio-picker__video-extract video.audio-range__video').attributes('src')).toBe('/media/videos/102.mp4')
    const ranges = wrapper.findAll<HTMLInputElement>('.audio-picker__video-extract input[type="range"]')
    expect(ranges).toHaveLength(2)
    await ranges[0]!.setValue('1.5')
    await wrapper.findAll<HTMLInputElement>('.audio-picker__video-extract input[type="range"]')[1]!.setValue('6')
    expect(wrapper.text()).toContain('已选 4.5s')

    await wrapper.get('form.audio-picker__video-extract').trigger('submit')
    await flushPromises()

    expect(api.extractAudioReferenceFromVideo).toHaveBeenCalledWith({
      novel_id: 17,
      video_id: 102,
      start: 1.5,
      end: 6,
      nickname: '陆衍 · 第2集分镜1原声',
      gender: '男',
    })
    expect(wrapper.emitted('choose')?.at(-1)).toEqual([extracted])
  })
})
