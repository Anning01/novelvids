"""Private cover storage for completed edits, including existing exports."""

import asyncio
from collections import OrderedDict
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

from fastapi import HTTPException

from services.media_processing import run_media
from services.oss import normalize_media_url, oss, resolve_verified_media_url
from services.video_enhancement.media import export_media
from utils.messages import localized_message as msg

_legacy_cover_slots = asyncio.Semaphore(2)
_MAX_CLOUD_COVER_CACHE = 4096
_UPLOADED_CLOUD_COVERS: OrderedDict[str, bool] = OrderedDict()


def _mark_cloud_cover_ready(key: str) -> None:
    _UPLOADED_CLOUD_COVERS[key] = True
    _UPLOADED_CLOUD_COVERS.move_to_end(key)
    while len(_UPLOADED_CLOUD_COVERS) > _MAX_CLOUD_COVER_CACHE:
        _UPLOADED_CLOUD_COVERS.popitem(last=False)


def _cover_filename(video_ref: str | None = None) -> str:
    name = Path(video_ref or '').name
    return f'{Path(name).stem}-cover.jpg' if re.fullmatch(r'edited-[0-9a-f]{32}\.mp4', name) else 'cover.jpg'


def cover_reference(export_id: int, video_ref: str | None = None) -> str:
    return f'/media/exports/{export_id}/{_cover_filename(video_ref)}'


def cloud_cover_reference(export_id: int, video_ref: str | None = None, team_id: int | None = None) -> str:
    norm = normalize_media_url(video_ref) or (video_ref or '')
    match = re.match(r'^uploads/(\d+)/', norm)
    resolved_team = int(match.group(1)) if match else (team_id or 0)
    return f'uploads/{resolved_team}/exports/{export_id}/{_cover_filename(norm)}'


def first_frame(video: Path, cover: Path) -> None:
    try:
        run_media([
            'ffmpeg', '-v', 'error', '-nostdin', '-y', '-threads', '1', '-i', str(video),
            '-map', '0:v:0', '-vf', "scale='min(960,iw)':-2",
            '-frames:v', '1', '-threads', '1', '-q:v', '3', str(cover),
        ], check=True, capture_output=True, timeout=30)
        if not cover.is_file() or not cover.stat().st_size:
            raise ValueError
    except (OSError, subprocess.SubprocessError, ValueError):
        raise ValueError(msg('无法从成片提取第一帧封面')) from None


async def save_cover(export_id: int, video: Path, directory: Path, *, video_ref: str | None = None) -> Path:
    temporary = directory / 'first-frame.jpg'
    await asyncio.to_thread(first_frame, video, temporary)
    reference = cover_reference(export_id, video_ref)
    await export_media.store(reference, temporary)
    saved_local = export_media.local_path(reference)
    norm_video = normalize_media_url(video_ref) or (video_ref or '')
    if oss.enabled and norm_video and not norm_video.startswith('/media/'):
        cloud_key = cloud_cover_reference(export_id, norm_video)
        await oss.put_file(cloud_key, saved_local, 'image/jpeg')
        _mark_cloud_cover_ready(cloud_key)
    return saved_local


async def get_cover(export) -> Path:
    path = export_media.local_path(cover_reference(export.id, export.media_ref))
    if path.is_file():
        return path
    async with _legacy_cover_slots:
        if path.is_file():
            return path
        try:
            async with export_media.materialize(export.media_ref) as video:
                with TemporaryDirectory(prefix='finished-cover-') as directory:
                    return await save_cover(export.id, video, Path(directory), video_ref=export.media_ref)
        except ValueError as error:
            raise HTTPException(422, str(error)) from None


async def resolve_cover_redirect_url(export) -> str | None:
    """若已开启云存储与 307 媒体直连，确保成片封面已同步至云存储并返回可缓存的 CDN/OSS 跳转地址。"""
    if not (oss.enabled and getattr(oss, 'direct_redirect_enabled', False)):
        return None
    norm_video = normalize_media_url(export.media_ref) or (export.media_ref or '')
    if not norm_video or norm_video.startswith('/media/'):
        return None
    cloud_key = cloud_cover_reference(export.id, norm_video, getattr(export, 'team_id', None))
    if cloud_key not in _UPLOADED_CLOUD_COVERS:
        async with _legacy_cover_slots:
            if cloud_key not in _UPLOADED_CLOUD_COVERS:
                local_cover = export_media.local_path(cover_reference(export.id, norm_video))
                if local_cover.is_file():
                    await oss.put_file(cloud_key, local_cover, 'image/jpeg')
                    _mark_cloud_cover_ready(cloud_key)
                else:
                    exists_remote = False
                    try:
                        async with oss.open_download(cloud_key, byte_range='bytes=0-0') as resp:
                            exists_remote = resp.status_code in (200, 206)
                    except Exception:
                        exists_remote = False
                    if exists_remote:
                        _mark_cloud_cover_ready(cloud_key)
                    else:
                        extracted = await get_cover(export)
                        if cloud_key not in _UPLOADED_CLOUD_COVERS and extracted.is_file():
                            await oss.put_file(cloud_key, extracted, 'image/jpeg')
                            _mark_cloud_cover_ready(cloud_key)
    target = await resolve_verified_media_url(cloud_key)
    if target and target.startswith(('http://', 'https://')):
        return target
    return None
