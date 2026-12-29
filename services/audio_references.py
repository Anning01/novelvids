"""User-uploaded reusable voice reference validation and persistence."""

from __future__ import annotations

from services.media_processing import run_media

from utils.messages import localized_message

import asyncio
import json
import shutil
import subprocess
from pathlib import Path
from uuid import uuid4

import httpx
from fastapi import HTTPException, UploadFile
from tortoise.expressions import Q

from config import settings
from models.audio_reference import AudioReference
from services.oss import make_upload_key, oss


MAX_AUDIO_BYTES = 15 * 1024 * 1024
MIN_AUDIO_DURATION = 1.0
MAX_AUDIO_DURATION = 30.0
AUTO_VOICE_MIN_DURATION = 2.0
AUTO_VOICE_PADDED_DURATION = 2.2
AUTO_VOICE_TRIM_THRESHOLD = 6.5
AUTO_VOICE_TARGET_DURATION = 6.0
SUPPORTED_AUDIO_EXTENSIONS = {".mp3", ".wav"}
MAX_TRIM_SOURCE_BYTES = 200 * 1024 * 1024


async def audio_reference_accessible(
    reference: AudioReference,
    *,
    team_id: int | None,
    created_by: int | None,
) -> bool:
    """公共音色可跨团队复用，普通用户历史音色仍按原归属隔离。"""
    from services.resource_permissions import is_public_resource
    if await is_public_resource(reference):
        return True
    if reference.source == "system":
        return True
    if reference.team_id is not None:
        return reference.team_id == team_id
    if created_by is not None:
        return reference.created_by == created_by
    return team_id is None and reference.created_by is None


def audio_reference_scope_query(
    *,
    team_id: int | None,
    created_by: int | None,
) -> Q:
    """构造与 ``audio_reference_accessible`` 一致的音色库查询范围。"""
    from services.resource_permissions import public_scope
    scope = Q(source="system") | public_scope()
    if team_id is not None:
        scope |= Q(team_id=team_id)
    elif created_by is None:
        scope |= Q(team_id=None, created_by=None)
    if created_by is not None:
        scope |= Q(team_id=None, created_by=created_by)
    return scope


def _validate_extension(filename: str) -> str:
    extension = Path(filename).suffix.lower()
    if extension not in SUPPORTED_AUDIO_EXTENSIONS:
        raise HTTPException(400, detail=localized_message('参考音频仅支持 MP3 或 WAV'))
    return extension


def _probe_audio(path: Path) -> float:
    try:
        result = run_media(
            [
                "ffprobe", "-v", "error", "-show_entries",
                "format=duration:stream=codec_type,duration", "-of", "json", str(path),
            ],
            check=True,
            capture_output=True,
            text=True,
            timeout=30,
        )
        payload = json.loads(result.stdout)
    except (FileNotFoundError, subprocess.SubprocessError, json.JSONDecodeError) as exc:
        raise HTTPException(400, detail=localized_message('无法读取参考音频，请确认文件没有损坏')) from exc
    if not any(stream.get("codec_type") == "audio" for stream in payload.get("streams", [])):
        raise HTTPException(400, detail=localized_message('上传文件中没有可用音轨'))
    try:
        duration = float(payload.get("format", {}).get("duration") or 0)
    except (TypeError, ValueError):
        duration = 0
    if duration <= 0:
        raise HTTPException(400, detail=localized_message('无法读取参考音频时长'))
    return round(duration, 3)


async def _validate_audio_file(path: Path) -> float:
    if path.stat().st_size > MAX_AUDIO_BYTES:
        raise HTTPException(400, detail=localized_message('参考音频不能超过 15MB'))
    duration = await asyncio.to_thread(_probe_audio, path)
    if not MIN_AUDIO_DURATION <= duration <= MAX_AUDIO_DURATION:
        raise HTTPException(400, detail=localized_message('参考音频时长必须为 1-30 秒'))
    return duration


async def _download_external_audio(url: str, destination: Path) -> None:
    size = 0
    try:
        async with httpx.AsyncClient(timeout=120, follow_redirects=True) as client:
            async with client.stream("GET", url) as response:
                response.raise_for_status()
                with destination.open("wb") as target:
                    async for chunk in response.aiter_bytes(chunk_size=1024 * 1024):
                        size += len(chunk)
                        if size > MAX_TRIM_SOURCE_BYTES:
                            raise HTTPException(400, detail=localized_message('原音频过大，无法在线裁剪'))
                        target.write(chunk)
    except HTTPException:
        raise
    except httpx.HTTPError as exc:
        raise HTTPException(400, detail=localized_message('原音频下载失败，无法在线裁剪')) from exc


async def _materialize_media_source(
    raw: str,
    destination: Path,
    *,
    missing_message: str = '原音频文件不存在',
    invalid_url_message: str = '原音频地址无法裁剪',
) -> None:
    if oss.enabled:
        object_key = oss.normalize_media_ref(raw) if hasattr(oss, "normalize_media_ref") else raw
        if object_key and not object_key.startswith(("/media/", "http://", "https://")):
            # OSS 必须使用 Provider 的服务端内网 endpoint。
            await oss.download_to_file(object_key, destination)
            return
    if raw.startswith("/media/"):
        media_root = Path(settings.MEDIA_PATH).resolve()
        source = (media_root / raw.removeprefix("/media/")).resolve()
        if media_root not in source.parents or not source.is_file():
            raise HTTPException(404, detail=localized_message(missing_message))
        await asyncio.to_thread(shutil.copyfile, source, destination)
        return
    if raw.startswith("http://") or raw.startswith("https://"):
        await _download_external_audio(raw, destination)
        return
    raise HTTPException(400, detail=localized_message(invalid_url_message))


async def _materialize_reference_audio(reference: AudioReference, destination: Path) -> None:
    await _materialize_media_source(reference.audio_url, destination)


def _trim_audio_file(source: Path, destination: Path, *, start: float, duration: float) -> None:
    try:
        run_media(
            [
                "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                "-i", str(source), "-ss", f"{start:.3f}", "-t", f"{duration:.3f}",
                "-vn", "-ac", "1", "-ar", "44100", "-c:a", "pcm_s16le",
                str(destination),
            ],
            check=True,
            capture_output=True,
            timeout=120,
        )
    except FileNotFoundError as exc:
        raise HTTPException(500, detail=localized_message('服务器未安装 ffmpeg，无法裁剪音频')) from exc
    except (subprocess.SubprocessError, OSError) as exc:
        raise HTTPException(400, detail=localized_message('音频裁剪失败，请确认原文件未损坏')) from exc


def _pad_audio_file(source: Path, destination: Path, *, target_duration: float) -> None:
    try:
        run_media(
            [
                "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                "-i", str(source),
                "-af", f"apad=whole_dur={target_duration:.3f}",
                "-t", f"{target_duration:.3f}",
                "-vn", "-ac", "1", "-ar", "44100", "-c:a", "pcm_s16le",
                str(destination),
            ],
            check=True,
            capture_output=True,
            timeout=60,
        )
    except FileNotFoundError as exc:
        raise HTTPException(500, detail=localized_message('服务器未安装 ffmpeg，无法裁剪音频')) from exc
    except (subprocess.SubprocessError, OSError) as exc:
        raise HTTPException(400, detail=localized_message('音频裁剪失败，请确认原文件未损坏')) from exc


async def normalize_auto_voice_sample(path: Path) -> float:
    """保证自动设计的角色音色处于主流视频模型兼容时长区间（2-6.5s）与 15MB 限制内。"""
    file_size = path.stat().st_size
    duration = await asyncio.to_thread(_probe_audio, path)
    if AUTO_VOICE_MIN_DURATION <= duration <= AUTO_VOICE_TRIM_THRESHOLD and file_size <= MAX_AUDIO_BYTES:
        return await _validate_audio_file(path)

    normalized = path.with_name(f"{path.stem}-normalized.wav")
    try:
        if duration > AUTO_VOICE_TRIM_THRESHOLD or file_size > MAX_AUDIO_BYTES:
            target = min(duration, AUTO_VOICE_TARGET_DURATION)
            await asyncio.to_thread(
                _trim_audio_file,
                path,
                normalized,
                start=0.0,
                duration=target,
            )
        else:
            await asyncio.to_thread(
                _pad_audio_file,
                path,
                normalized,
                target_duration=AUTO_VOICE_PADDED_DURATION,
            )
        shutil.move(str(normalized), path)
        return await _validate_audio_file(path)
    finally:
        normalized.unlink(missing_ok=True)


async def _create_reference(
    *,
    nickname: str,
    gender: str,
    audio_url: str,
    duration: float,
    team_id: int | None,
    created_by: int | None,
) -> AudioReference:
    normalized_nickname = nickname.strip()
    if not normalized_nickname:
        raise HTTPException(400, detail=localized_message('音色名称不能为空'))
    return await AudioReference.create(
        nickname=normalized_nickname,
        gender=gender.strip() or "未设置",
        audio_url=audio_url,
        avatar_url="",
        asset_id=f"upload-{uuid4().hex}",
        source="upload",
        duration=duration,
        team_id=team_id,
        created_by=created_by,
        is_active=True,
    )


async def save_uploaded_audio_reference(
    file: UploadFile,
    *,
    nickname: str,
    gender: str,
    team_id: int | None,
    created_by: int | None,
) -> AudioReference:
    original_name = Path(file.filename or "voice.mp3").name
    extension = _validate_extension(original_name)
    directory = Path(settings.MEDIA_PATH) / "audio-references"
    directory.mkdir(parents=True, exist_ok=True)
    filename = f"{uuid4().hex}{extension}"
    destination = directory / filename
    temporary = directory / f".{filename}.uploading"
    size = 0
    try:
        with temporary.open("wb") as target:
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)
                if size > MAX_AUDIO_BYTES:
                    raise HTTPException(400, detail=localized_message('参考音频不能超过 15MB'))
                target.write(chunk)
        duration = await _validate_audio_file(temporary)
        shutil.move(str(temporary), destination)
    except Exception:
        temporary.unlink(missing_ok=True)
        destination.unlink(missing_ok=True)
        raise
    finally:
        await file.close()
    return await _create_reference(
        nickname=nickname,
        gender=gender,
        audio_url=f"/media/audio-references/{filename}",
        duration=duration,
        team_id=team_id,
        created_by=created_by,
    )


async def finalize_oss_audio_reference(
    *,
    key: str,
    filename: str,
    nickname: str,
    gender: str,
    team_id: int | None,
    created_by: int | None,
) -> AudioReference:
    if not oss.enabled:
        raise HTTPException(400, detail=localized_message('未启用对象存储'))
    expected_prefix = f"uploads/{team_id or 0}/"
    if not key.startswith(expected_prefix):
        raise HTTPException(400, detail=localized_message('参考音频对象不属于当前团队'))
    extension = _validate_extension(filename)
    temporary_dir = Path(settings.MEDIA_PATH) / "audio-references" / ".validate"
    temporary_dir.mkdir(parents=True, exist_ok=True)
    temporary = temporary_dir / f"{uuid4().hex}{extension}"
    try:
        # OSS provider uses its internal endpoint here; the signed public URL is never downloaded.
        await oss.download_to_file(key, temporary)
        duration = await _validate_audio_file(temporary)
    finally:
        temporary.unlink(missing_ok=True)
    return await _create_reference(
        nickname=nickname,
        gender=gender,
        audio_url=key,
        duration=duration,
        team_id=team_id,
        created_by=created_by,
    )


async def trim_audio_reference(
    reference: AudioReference,
    *,
    start: float,
    end: float,
    team_id: int | None,
    created_by: int | None,
) -> AudioReference:
    """裁剪用户上传的音色并创建新副本，原音色与已有引用均不受影响。"""
    if reference.source != "upload":
        raise HTTPException(400, detail=localized_message('系统音色不支持裁剪'))
    duration = end - start
    if start < 0 or duration < MIN_AUDIO_DURATION or duration > MAX_AUDIO_DURATION:
        raise HTTPException(400, detail=localized_message('裁剪片段必须为 1-30 秒'))

    temporary_dir = Path(settings.MEDIA_PATH) / "audio-references" / ".trim"
    temporary_dir.mkdir(parents=True, exist_ok=True)
    source = temporary_dir / f"{uuid4().hex}.source"
    output = temporary_dir / f"{uuid4().hex}.wav"
    try:
        await _materialize_reference_audio(reference, source)
        if source.stat().st_size > MAX_TRIM_SOURCE_BYTES:
            raise HTTPException(400, detail=localized_message('原音频过大，无法在线裁剪'))
        source_duration = await asyncio.to_thread(_probe_audio, source)
        if start >= source_duration or end > source_duration + 0.05:
            raise HTTPException(400, detail=localized_message('裁剪范围超出原音频时长 {p1} 秒', p1=f'{source_duration:g}'))
        await asyncio.to_thread(
            _trim_audio_file,
            source,
            output,
            start=start,
            duration=duration,
        )
        clipped_duration = await _validate_audio_file(output)
        if oss.enabled:
            key = make_upload_key(team_id, f"{Path(reference.asset_id).stem}-trim.wav")
            await oss.put_file(key, output, "audio/wav")
            audio_url = key
        else:
            filename = f"{uuid4().hex}.wav"
            destination = Path(settings.MEDIA_PATH) / "audio-references" / filename
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(output), destination)
            audio_url = f"/media/audio-references/{filename}"
        return await _create_reference(
            nickname=f"{reference.nickname} · 裁剪"[:100],
            gender=reference.gender,
            audio_url=audio_url,
            duration=clipped_duration,
            team_id=team_id,
            created_by=created_by,
        )
    finally:
        source.unlink(missing_ok=True)
        output.unlink(missing_ok=True)


def _video_version_tag(metadata: object) -> str:
    if not isinstance(metadata, dict):
        return ""
    if metadata.get("audio_enhanced") is True:
        return "音频增强"
    if metadata.get("enhancement_source_video_id"):
        resolution = str(metadata.get("resolution") or "HD").upper()
        return f"{resolution} 高清"
    return ""


def _video_hint_duration(video_metadata: object, scene_duration: float | None) -> float | None:
    if isinstance(video_metadata, dict):
        raw = video_metadata.get("duration")
        if isinstance(raw, (int, float)) and not isinstance(raw, bool) and raw > 0:
            return round(float(raw), 1)
    if isinstance(scene_duration, (int, float)) and scene_duration > 0:
        return round(float(scene_duration), 1)
    return None


async def list_project_voice_video_sources(novel_id: int) -> list[dict]:
    """列出项目内各集各分镜已完成生成的视频版本，供用户截取角色原声复用。"""
    from models.video import Video
    from utils.enums import TaskStatusEnum

    rows = await Video.filter(
        scene__chapter__novel_id=novel_id,
        scene__deleted_at__isnull=True,
    ).select_related("scene", "scene__chapter").order_by(
        "scene__chapter__number",
        "scene__chapter_id",
        "scene__sequence",
        "scene_id",
        "id",
    )
    grouped: dict[int, list[Video]] = {}
    for row in rows:
        grouped.setdefault(row.scene_id, []).append(row)

    sources: list[dict] = []
    for scene_videos in grouped.values():
        scene = scene_videos[0].scene
        chapter = scene.chapter
        completed = [
            (index, item)
            for index, item in enumerate(scene_videos, start=1)
            if item.status == TaskStatusEnum.completed.value and bool((item.url or "").strip())
        ]
        if not completed:
            continue
        scene_meta = scene.metadata if isinstance(scene.metadata, dict) else {}
        configured_id = scene_meta.get("current_video_id")
        completed_ids = {item.id for _, item in completed}
        current_id = configured_id if configured_id in completed_ids else completed[-1][1].id
        description = (scene.description or "").strip().replace("\n", " ")
        if len(description) > 60:
            description = f"{description[:60]}…"
        for version_number, video in completed:
            sources.append({
                "video_id": video.id,
                "chapter_id": chapter.id,
                "chapter_number": chapter.number,
                "chapter_name": chapter.name or "",
                "scene_id": scene.id,
                "scene_sequence": scene.sequence,
                "scene_description": description,
                "version_number": version_number,
                "is_current": video.id == current_id,
                "tag": _video_version_tag(video.metadata),
                "video_url": (video.url or "").strip(),
                "duration": _video_hint_duration(video.metadata, scene.duration),
            })
    return sources


async def extract_audio_reference_from_video(
    *,
    novel_id: int,
    video_id: int,
    start: float,
    end: float,
    nickname: str,
    gender: str,
    team_id: int | None,
    created_by: int | None,
) -> AudioReference:
    """从指定项目的分镜视频中截取一段声音并登记为可复用角色音色。"""
    from models.video import Video
    from utils.enums import TaskStatusEnum

    duration = end - start
    if start < 0 or duration < MIN_AUDIO_DURATION or duration > MAX_AUDIO_DURATION:
        raise HTTPException(400, detail=localized_message('截取片段必须为 1-30 秒'))

    video = await Video.filter(
        id=video_id,
        scene__chapter__novel_id=novel_id,
        scene__deleted_at__isnull=True,
    ).first()
    if video is None:
        raise HTTPException(404, detail=localized_message('分镜视频不存在'))
    if video.status != TaskStatusEnum.completed.value or not (video.url or "").strip():
        raise HTTPException(400, detail=localized_message('该分镜视频尚未生成完成，暂时无法截取音色'))

    temporary_dir = Path(settings.MEDIA_PATH) / "audio-references" / ".extract"
    temporary_dir.mkdir(parents=True, exist_ok=True)
    source = temporary_dir / f"{uuid4().hex}.video"
    output = temporary_dir / f"{uuid4().hex}.wav"
    try:
        await _materialize_media_source(
            video.url.strip(),
            source,
            missing_message='原分镜视频文件不存在',
            invalid_url_message='原分镜视频地址无法读取',
        )
        if source.stat().st_size > MAX_TRIM_SOURCE_BYTES:
            raise HTTPException(400, detail=localized_message('原视频过大，无法在线截取音色'))
        try:
            source_duration = await asyncio.to_thread(_probe_audio, source)
        except HTTPException as exc:
            if "没有可用音轨" in str(exc.detail):
                raise HTTPException(
                    400,
                    detail=localized_message('所选分镜视频没有可用音轨，请选择包含角色说话声音的视频'),
                ) from exc
            raise
        if start >= source_duration or end > source_duration + 0.05:
            raise HTTPException(
                400,
                detail=localized_message('截取范围超出视频时长 {p1} 秒', p1=f'{source_duration:g}'),
            )
        await asyncio.to_thread(
            _trim_audio_file,
            source,
            output,
            start=start,
            duration=duration,
        )
        clipped_duration = await _validate_audio_file(output)
        if oss.enabled:
            key = make_upload_key(team_id, f"scene-video-{video.id}-voice.wav")
            await oss.put_file(key, output, "audio/wav")
            audio_url = key
        else:
            filename = f"{uuid4().hex}.wav"
            destination = Path(settings.MEDIA_PATH) / "audio-references" / filename
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(output), destination)
            audio_url = f"/media/audio-references/{filename}"
        return await _create_reference(
            nickname=nickname,
            gender=gender,
            audio_url=audio_url,
            duration=clipped_duration,
            team_id=team_id,
            created_by=created_by,
        )
    finally:
        source.unlink(missing_ok=True)
        output.unlink(missing_ok=True)
