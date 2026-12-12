"""Bounded local rendering from validated edit objects, never caller filter strings."""
import asyncio
import os
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from config import settings
from schemas.video_edit import EditDocument, StickerClip, SubtitleClip
from services.video_editor.fonts import cached_subtitle_font
from services.video_editor.sources import source_key
from services.video_editor.subtitles import wrap_subtitle, subtitle_ass_many
from services.video_enhancement.media import inspect_media
from utils.messages import localized_message as msg


def subtitle_font() -> Path:
    result = subprocess.run(['fc-match', '-f', '%{file}', 'sans-serif:lang=zh-cn'],
                            capture_output=True, check=True, timeout=10)
    path = Path(result.stdout.decode().strip())
    if not path.is_file():
        raise ValueError(msg('服务器缺少可用的字幕字体'))
    return path


def filter_path(path: Path) -> str:
    return str(path).replace('\\', '\\\\').replace(':', '\\:').replace("'", "'\\''")


def tempo(speed):
    parts = []
    while speed < .5:
        parts.append('atempo=0.5'); speed /= .5
    while speed > 2:
        parts.append('atempo=2'); speed /= 2
    return ','.join([*parts, f'atempo={speed:.8f}'])


class EditRenderer:
    def __init__(self, *, cancelled, progress):
        self.cancelled, self.progress = cancelled, progress
        self.process = None

    async def command(self, args, *, cwd):
        import re
        from services.media_processing import run_media_async
        if await self.cancelled():
            raise asyncio.CancelledError
        extra_files = [Path(path) for value in args for path in re.findall(r"(?:filename|fontsdir)='([^']+)'", value)]
        communication = asyncio.create_task(run_media_async(
            ['ffmpeg', '-hide_banner', '-v', 'error', '-nostdin', '-y', '-xerror',
             '-filter_complex_threads', '1', '-filter_threads', '1', *args],
            cwd=cwd, extra_files=extra_files, timeout=settings.VIDEO_EDITOR_RENDER_TIMEOUT))
        try:
            while not communication.done():
                if await self.cancelled():
                    raise asyncio.CancelledError
                await asyncio.wait({communication}, timeout=.5)
            result = await communication
            if result.returncode:
                # Do not send paths, subtitles or source-specific FFmpeg output into public errors/logs.
                raise ValueError(msg('成片渲染失败，请检查素材是否可解码及服务器字体'))
        finally:
            if not communication.done():
                communication.cancel()
            await asyncio.gather(communication, return_exceptions=True)
            self.process = None

    @staticmethod
    def encoding(document, audio_codec='aac'):
        return ['-c:v', 'libx264', '-preset', 'veryfast', '-crf', '20', '-pix_fmt', 'yuv420p',
                '-threads', '2', '-r', str(document.fps), '-c:a', audio_codec, '-ar', '48000', '-ac', '2',
                '-movflags', '+faststart']

    async def segment(self, clip, document, source, target, directory):
        width, height, fps = document.width, document.height, document.fps
        # Disable frame reordering so even very short segments concatenate with monotonic DTS.
        if clip is None:
            duration = source
            await self.command(['-f', 'lavfi', '-i', f'color=c=black:s={width}x{height}:r={fps}',
                '-f', 'lavfi', '-i', 'anullsrc=r=48000:cl=stereo', '-t', str(duration),
                *self.encoding(document, 'pcm_s16le'), '-bf', '0', str(target)], cwd=directory)
            return
        path, info = source
        duration = clip.duration
        source_duration = clip.source_end - clip.trim_in
        speed = clip.playback_rate
        sw, sh = max(2, round(width * clip.scale / 2) * 2), max(2, round(height * clip.scale / 2) * 2)
        mode = 'decrease' if clip.fit == 'contain' else 'increase'
        # Normalize each clip before concatenating: only one video decoder/encoder is active.
        video = (f'trim=duration={source_duration:.8f},setpts=(PTS-STARTPTS)/{speed},'
                 f'scale={width}:{height}:force_original_aspect_ratio={mode}:force_divisible_by=2,'
                 f"crop=w='min(iw,{width})':h='min(ih,{height})',"
                 f'pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:black')
        if clip.scale != 1:
            video += f',scale={sw}:{sh}'
        if clip.rotation:
            angle = f'{clip.rotation:.8f}*PI/180'
            video += f",rotate={angle}:ow='ceil(rotw({angle})/2)*2':oh='ceil(roth({angle})/2)*2':fillcolor=black"
        if clip.scale != 1 or clip.rotation:
            video += (f",crop=w='min(iw,{width})':h='min(ih,{height})',"
                      f'pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:black')
        # Source audio/video can end before the frame-aligned timeline boundary.
        # Equal segment lengths prevent concat timestamps drifting at every cut.
        video += (f',setsar=1,fps={fps},tpad=stop_mode=clone:stop_duration={duration:.8f},'
                  f'trim=duration={duration:.8f}')
        args = ['-ss', str(clip.trim_in), '-threads', '1', '-i', str(path)]
        audio_index = 0
        if not info.get('has_audio'):
            args += ['-f', 'lavfi', '-i', 'anullsrc=r=48000:cl=stereo']
            audio_index = 1
        audio = (f'atrim=duration={source_duration:.8f},asetpts=PTS-STARTPTS,'
                 f'{tempo(speed)},volume={clip.volume},aresample=48000,'
                 f'apad=whole_dur={duration:.8f},atrim=duration={duration:.8f}')
        args += ['-filter_complex', f'[0:v]{video}[v];[{audio_index}:a]{audio}[a]',
                 '-map', '[v]', '-map', '[a]', '-t', f'{duration:.8f}',
                 *self.encoding(document, 'pcm_s16le'), '-bf', '0', str(target)]
        await self.command(args, cwd=directory)

    async def render(self, document: EditDocument, sources: dict, directory: Path) -> Path:
        duration = max((c.start + c.duration for c in document.clips), default=0)
        if not duration:
            raise ValueError(msg('时间线没有可导出的片段'))
        videos = sorted((c for c in document.clips if c.type == 'video'), key=lambda c: c.start)
        segments, cursor = [], 0.0
        for clip in videos:
            if clip.start - cursor > .5 / document.fps:
                segments.append((None, clip.start - cursor))
            segments.append((clip, sources[source_key(clip.source)]))
            cursor = clip.start + clip.duration
        if duration - cursor > .5 / document.fps:
            segments.append((None, duration - cursor))
        paths = []
        for i, (clip, source) in enumerate(segments):
            path = directory / f'segment-{i}.mov'
            await self.segment(clip, document, source, path, directory)
            paths.append(path)
            await self.progress(10 + int(50 * (i + 1) / len(segments)), 'editor_video')
        concat = directory / 'concat.txt'
        # newline='' 必写：Windows 下 write_text 默认把 \n 转成 \r\n，而 ffmpeg 的
        # concat demuxer 只按 \n 切行，行尾残留的 \r 会拼进文件名导致 "No such file"。
        # Linux 上 write_text 不做换行转换，加不加等价。
        concat.write_text('\n'.join(f"file '{path.name}'" for path in paths), newline='')
        base = directory / 'base.mp4'
        # PCM segments have no per-clip AAC priming delay; encode the continuous audio once.
        await self.command(['-f', 'concat', '-safe', '1', '-i', str(concat), '-map', '0:v', '-map', '0:a',
                            '-c:v', 'copy', '-c:a', 'aac', '-af', 'asetpts=N/SR/TB', '-ar', '48000', '-ac', '2',
                            '-t', str(duration), str(base)], cwd=directory)
        for path in paths:
            path.unlink()
        overlay_clips = [c for c in document.clips if c.type in {'subtitle', 'sticker'}]
        font_ids = {clip.font for clip in overlay_clips if clip.type == 'subtitle'}
        fonts_dir = directory / 'fonts'
        if font_ids:
            default_font = await asyncio.to_thread(subtitle_font)
            if font_ids == {'sans'}:
                fonts_dir = default_font.parent
            else:
                fonts_dir.mkdir()
                (fonts_dir / default_font.name).symlink_to(default_font)
                for font_id in sorted(font_ids - {'sans'}):
                    font = await cached_subtitle_font(font_id)
                    (fonts_dir / font.name).symlink_to(font)
        # Consecutive captions share one ASS pass, preserving their order relative to stickers.
        overlay_groups: list[StickerClip | list[SubtitleClip]] = []
        for clip in overlay_clips:
            if clip.type == 'subtitle':
                if overlay_groups and isinstance(overlay_groups[-1], list):
                    overlay_groups[-1].append(clip)
                else:
                    overlay_groups.append([clip])
            else:
                overlay_groups.append(clip)
        # A bounded number of still-image decoders prevents large sticker sets exhausting memory.
        for offset in range(0, len(overlay_groups), 4):
            batch = overlay_groups[offset:offset + 4]
            args, filters, current, input_index = ['-threads', '1', '-i', str(base)], [], '0:v', 1
            for i, clip in enumerate(batch):
                out = f'o{i}'
                if isinstance(clip, list):
                    textfile = directory / f'subtitle-{offset+i}.ass'
                    textfile.write_text(subtitle_ass_many(clip, document.width, document.height), encoding='utf-8')
                    filters.append(f"[{current}]ass=filename='{filter_path(textfile)}':fontsdir='{filter_path(fonts_dir)}'[{out}]")
                else:
                    enabled = f'gte(t,{clip.start:.8f})*lt(t,{clip.start + clip.duration:.8f})'
                    path, _ = sources[source_key(clip.source)]
                    args += ['-loop', '1', '-framerate', str(document.fps), '-threads', '1', '-i', str(path)]
                    sw = max(2, round(document.width * .25 * clip.scale / 2) * 2)
                    sticker = f'[{input_index}:v]scale={sw}:-2'
                    if clip.scale_y is not None and clip.scale_y != clip.scale:
                        sticker += f",scale=iw:'max(2,round(ih*{clip.scale_y/clip.scale:.8f}/2)*2)'"
                    sticker += f',format=rgba,colorchannelmixer=aa={clip.opacity}'
                    if clip.rotation:
                        angle = f'{clip.rotation:.8f}*PI/180'
                        sticker += f",rotate={angle}:ow='ceil(rotw({angle})/2)*2':oh='ceil(roth({angle})/2)*2':fillcolor=none"
                    filters.append(f'{sticker}[s{i}]')
                    filters.append(f"[{current}][s{i}]overlay=x=W*{clip.x/100:.8f}-w/2:y=H*{clip.y/100:.8f}-h/2:"
                                   f"eof_action=repeat:enable='{enabled}'[{out}]")
                    input_index += 1
                current = out
            rendered = directory / f'overlay-{offset}.mp4'
            await self.command([*args, '-filter_complex', ';'.join(filters), '-map', f'[{current}]', '-map', '0:a',
                '-t', str(duration), *self.encoding(document), str(rendered)], cwd=directory)
            base.unlink(); base = rendered
            await self.progress(65 + int(15 * min(offset + 4, len(overlay_groups)) / len(overlay_groups)), 'editor_overlays')
        audio_clips = [c for c in document.clips if c.type == 'audio']
        if audio_clips:
            args, filters, labels = ['-i', str(base)], [], ['[0:a]']
            for index, clip in enumerate(audio_clips, 1):
                path, info = sources[source_key(clip.source)]
                trimmed = directory / f'music-{index}.wav'
                await self.command(['-ss', str(clip.trim_in), '-i', str(path), '-vn', '-t',
                    str(min(clip.duration, info['duration'] - clip.trim_in)), '-c:a', 'pcm_s16le',
                    '-ar', '48000', '-ac', '2', str(trimmed)], cwd=directory)
                args += [*(['-stream_loop', '-1'] if clip.loop else []), '-i', str(trimmed)]
                fade = f'afade=t=in:st=0:d={clip.fade_in},' if clip.fade_in else ''
                if clip.fade_out:
                    fade += f'afade=t=out:st={clip.duration-clip.fade_out:.8f}:d={clip.fade_out},'
                filters.append(f'[{index}:a]atrim=duration={clip.duration:.8f},asetpts=PTS-STARTPTS,'
                    f'volume={clip.volume},{fade}adelay={round(clip.start*1000)}:all=1[a{index}]')
                labels.append(f'[a{index}]')
            filters.append(''.join(labels) + f'amix=inputs={len(labels)}:duration=longest:normalize=0,alimiter=limit=0.95[a]')
            result = directory / 'mixed.mp4'
            await self.command([*args, '-filter_complex', ';'.join(filters), '-map', '0:v', '-map', '[a]',
                '-c:v', 'copy', '-c:a', 'aac', '-ar', '48000', '-ac', '2', '-t', str(duration),
                '-movflags', '+faststart', str(result)], cwd=directory)
            base.unlink(); base = result
        await self.progress(95, 'editor_saving')
        actual = await asyncio.to_thread(inspect_media, base)
        if (actual.width != document.width or actual.height != document.height
                or abs(float(actual.duration) - duration) > 2/document.fps + .05
                or abs(float(actual.fps) - document.fps) > .01 or not actual.audio_streams):
            raise ValueError(msg('导出结果的画面或时长与剪辑草稿不一致'))
        return base
