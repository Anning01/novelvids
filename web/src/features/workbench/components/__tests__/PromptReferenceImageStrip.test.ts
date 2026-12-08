import type { MaterialMention } from '../materialMentionTypes';
import { fireEvent, render, screen } from '@testing-library/vue';
import { afterEach, describe, expect, it, vi } from 'vitest';
import PromptReferenceImageStrip from '../PromptReferenceImageStrip.vue';

afterEach(() => vi.useRealTimers());

const imageMention: MaterialMention = {
  nodeKey: 'asset-character',
  connectionKey: 'edge-character',
  edgeKey: 'edge-character:image:0',
  name: '将军-图1',
  sourceName: '将军',
  prompt: '古代将军',
  previewUrl: 'https://cdn.example.com/general.jpg',
  hasImage: true,
  mediaKind: 'image',
  mode: 'reference_image',
};

describe('promptReferenceImageStrip', () => {
  it('shows a numbered image preview and exposes focus and removal actions on hover', async () => {
    const view = render(PromptReferenceImageStrip, {
      props: { mentions: [imageMention] },
    });

    const thumbnail = screen.getByRole('button', { name: '参考图片 1：将军-图1，双击聚焦来源节点' });
    expect(thumbnail).toHaveTextContent('1');
    expect(screen.queryByLabelText('将军大图预览')).not.toBeInTheDocument();

    await fireEvent.mouseEnter(thumbnail.closest('li')!);
    const preview = screen.getByLabelText('将军大图预览');
    expect(preview).toBeInTheDocument();
    expect(preview.closest('.workbench-prompt-references-viewport')).toBeNull();
    expect(screen.getByText('将军')).toBeInTheDocument();
    expect(screen.getByText('双击可聚焦至节点')).toBeInTheDocument();

    await fireEvent.dblClick(thumbnail);
    expect(view.emitted().focus?.[0]).toEqual(['asset-character']);

    await fireEvent.keyDown(thumbnail, { key: 'Enter' });
    expect(view.emitted().focus?.[1]).toEqual(['asset-character']);

    await fireEvent.click(screen.getByRole('button', { name: '移除参考图片 1：将军-图1' }));
    expect(view.emitted().remove?.[0]).toEqual(['edge-character']);
  });

  it('keeps non-image references out of the image strip', () => {
    render(PromptReferenceImageStrip, {
      props: {
        mentions: [{
          ...imageMention,
          edgeKey: 'edge-audio',
          connectionKey: 'edge-audio',
          name: '旁白',
          mediaKind: 'audio',
          mode: 'reference_audio',
        }],
      },
    });

    expect(screen.queryByLabelText('Prompt 参考图片')).not.toBeInTheDocument();
  });

  it('previews reference images in a lightbox and reference videos in a video player on click', async () => {
    vi.useFakeTimers();
    const videoMention: MaterialMention = {
      nodeKey: 'video-123',
      connectionKey: 'edge-video',
      edgeKey: 'edge-video:video:0',
      name: '123',
      sourceName: '123',
      prompt: '',
      previewUrl: '/media/123.mp4',
      hasImage: false,
      mediaKind: 'video',
      mode: 'reference_video',
    };
    render(PromptReferenceImageStrip, {
      props: { mentions: [imageMention, videoMention] },
      global: { stubs: { Teleport: true } },
    });

    const imageThumb = screen.getByRole('button', { name: '参考图片 1：将军-图1，双击聚焦来源节点' });
    await fireEvent.click(imageThumb);
    await vi.advanceTimersByTimeAsync(200);
    expect(screen.getByRole('dialog', { name: '图片放大查看' })).toBeInTheDocument();

    const videoThumb = screen.getByRole('button', { name: '参考视频 1：123，点击播放，双击聚焦来源节点' });
    await fireEvent.mouseEnter(videoThumb.closest('li')!);
    expect(screen.getByLabelText('123视频预览')).toBeInTheDocument();

    await fireEvent.click(videoThumb);
    await vi.advanceTimersByTimeAsync(200);
    const videoDialog = screen.getByRole('dialog', { name: '123视频预览' });
    expect(videoDialog.querySelector('video')?.getAttribute('src')).toBe('/media/123.mp4');
  });
});
