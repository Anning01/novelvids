"""Media probing, SeedAudio-1.5 pixel/duration input adaptation, lossless remuxing, and public URL resolution."""
from __future__ import annotations

from contextlib import asynccontextmanager
from dataclasses import dataclass
import logging
import math
import mimetypes
from pathlib import Path
from tempfile import NamedTemporaryFile

from fastapi import HTTPException
import httpx

from config import settings
from services.media_processing import run_media_async
from services.oss import make_upload_key, oss
from services.oss.studio_client import cat_api_base_url, studio_client
from services.seed_audio.constants import (
    SEED_AUDIO_MAX_PIXELS,
    SEED_AUDIO_MAX_VIDEO_BYTES,
    SEED_AUDIO_MAX_VIDEO_SECONDS,
    SEED_AUDIO_MIN_PIXELS,
    SEED_AUDIO_MIN_VIDEO_SECONDS,
)
from services.video_erasure.service import probe_video_file
from utils.image_protocol import is_cat_media_model
from utils.messages import localized_message

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class PreparedSeedVideo:
    provider_path: Path
    original_path: Path
    original_duration: float
    original_width: int
    original_height: int
    needs_local_remux: bool


def _target_proxy_dimensions(width: int, height: int) -> tuple[int, int]:
    pixels = width * height
    if SEED_AUDIO_MIN_PIXELS <= pixels <= SEED_AUDIO_MAX_PIXELS:
        even_w = max(2, width - (width % 2))
        even_h = max(2, height - (height % 2))
        return even_w, even_h
    if pixels > SEED_AUDIO_MAX_PIXELS:
        scale = math.sqrt((SEED_AUDIO_MAX_PIXELS * 0.96) / pixels)
    else:
        scale = math.sqrt((SEED_AUDIO_MIN_PIXELS * 1.05) / max(1, pixels))
    target_w = max(2, int(round(width * scale / 2.0)) * 2)
    target_h = max(2, int(round(height * scale / 2.0)) * 2)
    while target_w * target_h > SEED_AUDIO_MAX_PIXELS and target_w > 4 and target_h > 4:
        target_w -= 2
        target_h -= 2
    return target_w, target_h


@asynccontextmanager
async def materialize_media_ref(media_ref: str):
    """Yield a local filesystem Path for either `/media/...`, OSS key, or HTTP(S) URL."""
    clean = (media_ref or "").strip()
    if clean.startswith("/media/"):
        root = Path(settings.MEDIA_PATH).resolve()
        path = (root / clean.removeprefix("/media/")).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            raise HTTPException(404, localized_message("源视频文件不存在或已被移除"))
        yield path
        return
    suffix = Path(clean.split("?", 1)[0]).suffix.lower() or ".mp4"
    with NamedTemporaryFile(prefix="seed-src-", suffix=suffix, delete=False) as tmp:
        tmp_path = Path(tmp.name)
    try:
        if clean.startswith(("http://", "https://")):
            dl_path, _ = await download_remote_file(clean, suffix=suffix)
            try:
                dl_path.replace(tmp_path)
            finally:
                dl_path.unlink(missing_ok=True)
        else:
            await oss.download_to_file(clean, tmp_path)
        yield tmp_path
    finally:
        tmp_path.unlink(missing_ok=True)


@asynccontextmanager
async def prepare_seed_audio_video(source_path: Path):
    """Ensure input video satisfies SeedAudio-1.5 [4s, 360s], [172800, 2086876] px, and <=200MB limits.

    When a source video is <4s (e.g. a 2.5s storyboard shot) or 2K/4K (>2.08M pixels),
    a temporary compliant proxy video is generated for SeedAudio-1.5 and `needs_local_remux=True`
    is set so the high-fidelity generated audio track is losslessly muxed back onto the
    original resolution & exact duration video stream!
    """
    duration, width, height = await probe_video_file(source_path)
    if duration > SEED_AUDIO_MAX_VIDEO_SECONDS + 0.4:
        raise HTTPException(
            422,
            localized_message("SeedAudio-1.5 单条视频时长上限为 360 秒（6 分钟），当前为 {p0} 秒", p0=round(duration, 1)),
        )

    pixels = width * height
    size_bytes = source_path.stat().st_size
    ext = source_path.suffix.lower()
    needs_pad = duration < SEED_AUDIO_MIN_VIDEO_SECONDS
    needs_scale = pixels < SEED_AUDIO_MIN_PIXELS or pixels > SEED_AUDIO_MAX_PIXELS
    needs_reencode = size_bytes > SEED_AUDIO_MAX_VIDEO_BYTES or ext not in {".mp4", ".mov"}

    if not (needs_pad or needs_scale or needs_reencode):
        yield PreparedSeedVideo(
            provider_path=source_path,
            original_path=source_path,
            original_duration=duration,
            original_width=width,
            original_height=height,
            needs_local_remux=False,
        )
        return

    target_w, target_h = _target_proxy_dimensions(width, height)
    pad_seconds = max(0.0, round(4.15 - duration, 3)) if needs_pad else 0.0
    vf_parts: list[str] = []
    if (target_w, target_h) != (width, height):
        vf_parts.append(f"scale={target_w}:{target_h}:flags=bicubic")
    else:
        vf_parts.append("scale=trunc(iw/2)*2:trunc(ih/2)*2")
    if pad_seconds > 0:
        vf_parts.append(f"tpad=stop_mode=clone:stop_duration={pad_seconds}")

    with NamedTemporaryFile(prefix="seed-proxy-", suffix=".mp4", delete=False) as tmp:
        proxy_path = Path(tmp.name)
    try:
        # Check if source has an audio stream
        probe_audio = await run_media_async(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "a",
                "-show_entries",
                "stream=index",
                "-of",
                "csv=p=0",
                str(source_path),
            ],
            check=False,
            capture_output=True,
            text=True,
            timeout=30,
        )
        has_audio = bool((probe_audio.stdout or "").strip())

        cmd = ["ffmpeg", "-y", "-i", str(source_path)]
        if not has_audio:
            total_dur = round(duration + pad_seconds, 3)
            cmd.extend(["-f", "lavfi", "-t", str(total_dur), "-i", "anullsrc=channel_layout=stereo:sample_rate=44100"])
        cmd.extend([
            "-vf", ",".join(vf_parts),
            "-c:v", "libx264",
            "-preset", "veryfast",
            "-crf", "23",
            "-pix_fmt", "yuv420p",
        ])
        if has_audio:
            if pad_seconds > 0:
                cmd.extend(["-af", f"apad=pad_dur={pad_seconds}"])
            cmd.extend(["-c:a", "aac", "-b:a", "128k"])
        else:
            cmd.extend(["-map", "0:v:0", "-map", "1:a:0", "-c:a", "aac", "-b:a", "128k", "-shortest"])
        cmd.extend(["-movflags", "+faststart", str(proxy_path)])
        await run_media_async(cmd, check=True, capture_output=True, text=True, timeout=300)
        yield PreparedSeedVideo(
            provider_path=proxy_path,
            original_path=source_path,
            original_duration=duration,
            original_width=width,
            original_height=height,
            needs_local_remux=True,
        )
    finally:
        proxy_path.unlink(missing_ok=True)


async def download_remote_file(url: str, *, suffix: str = ".bin", timeout: int = 300) -> tuple[Path, int]:
    with NamedTemporaryFile(prefix="seed-out-", suffix=suffix, delete=False) as tmp:
        tmp_path = Path(tmp.name)
    try:
        total = 0
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
            async with client.stream("GET", url) as response:
                response.raise_for_status()
                with tmp_path.open("wb") as handle:
                    async for chunk in response.aiter_bytes(1024 * 1024):
                        total += len(chunk)
                        handle.write(chunk)
        if total <= 0:
            raise RuntimeError(localized_message("上游返回的媒体文件为空"))
        return tmp_path, total
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


async def finalize_seed_video_output(
    prepared: PreparedSeedVideo,
    *,
    result_video_url: str | None,
    result_audio_url: str | None,
    output_ext: str = ".mp4",
) -> tuple[Path, int]:
    """Build final video file: direct download when unmodified, or lossless `-c:v copy` remux when adapted."""
    ext = output_ext if output_ext in {".mp4", ".mov"} else ".mp4"
    if not prepared.needs_local_remux and result_video_url and ext == ".mp4":
        return await download_remote_file(result_video_url, suffix=".mp4")

    audio_src_url = result_audio_url or result_video_url
    if not audio_src_url:
        raise RuntimeError(localized_message("SeedAudio-1.5 未返回可用的音频或视频结果"))

    audio_suffix = ".wav" if result_audio_url else ".mp4"
    audio_tmp, _ = await download_remote_file(audio_src_url, suffix=audio_suffix)
    with NamedTemporaryFile(prefix="seed-mux-", suffix=ext, delete=False) as out_tmp:
        out_path = Path(out_tmp.name)
    try:
        cmd = [
            "ffmpeg",
            "-y",
            "-i",
            str(prepared.original_path),
            "-i",
            str(audio_tmp),
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
            "-c:v",
            "copy",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-t",
            f"{prepared.original_duration:.3f}",
            "-movflags",
            "+faststart",
            str(out_path),
        ]
        await run_media_async(cmd, check=True, capture_output=True, text=True, timeout=300)
        size = out_path.stat().st_size
        if size <= 0:
            raise RuntimeError(localized_message("音视频封装输出为空"))
        return out_path, size
    except Exception:
        out_path.unlink(missing_ok=True)
        raise
    finally:
        audio_tmp.unlink(missing_ok=True)


async def resolve_seed_input_url(config, team_id: int | None, source: Path | str) -> str:
    """Resolve a local Path or `/media/...` ref into a CAT media reference or public OSS URL."""
    if isinstance(source, str) and source.startswith(("http://", "https://")):
        return source
    if is_cat_media_model(config):
        base_url = cat_api_base_url(config.base_url)
        client = studio_client(team_id, base_url=base_url, api_key=config.api_key)
        if client is None:
            raise RuntimeError(localized_message("平台临时存储不可用，请检查平台连接配置"))
        return await client.resolve(source)

    # Direct Volcengine Ark call: resolve through OSS if local
    if isinstance(source, str):
        if source.startswith("/media/"):
            root = Path(settings.MEDIA_PATH).resolve()
            local_path = (root / source.removeprefix("/media/")).resolve()
            if not local_path.is_relative_to(root) or not local_path.is_file():
                raise RuntimeError(localized_message("本地参考素材不存在"))
        else:
            return oss.public_url(source) if oss.enabled else source
    else:
        local_path = source

    if not oss.enabled:
        raise RuntimeError(localized_message("直连火山方舟 SeedAudio-1.5 需要启用对象存储（OSS）以提供公网媒体 URL"))
    content_type = (
        "application/x-subrip"
        if local_path.suffix.lower() == ".srt"
        else (mimetypes.guess_type(local_path.name)[0] or "application/octet-stream")
    )
    key = make_upload_key(team_id, local_path.name)
    await oss.put_file(key, local_path, content_type)
    return oss.public_url(key)
