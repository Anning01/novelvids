"""视频控制器 - 生成、查询、CRUD。"""

from __future__ import annotations

from utils.messages import localized_message
from prompts.video import render_voice_reference_instruction



import asyncio
import logging
import os
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import httpx
from fastapi import HTTPException
from tortoise.transactions import in_transaction

from controllers.config import ai_model_config_controller
from config import settings
from models.novel import Novel
from models.scene import Scene
from models.chapter import Chapter
from models.video import Video
from schemas.video import VideoGenerateRequest, VideoReferenceMedia
from services.billing.recorder import billing_recorder
from services.oss import normalize_media_url, resolve_media_url
from services.video import get_generator, get_record_model_type
from services.video.base import VideoProviderError, VideoRequestNotFound
from services.video.asset_resolver import (
    normalize_selected_variant_ids,
    resolve_assets,
    resolve_image_source,
)
from services.video.capabilities import validate_selection
from services.video.capabilities import capabilities_for_config
from services.video.content import limit_subject_images
from services.video.reference_media import (
    reference_mention_syntax,
    render_reference_mentions,
    select_referenced_media,
    verify_local_reference,
)
from services.video.last_frame import last_frame_service
from services.video.poster import video_poster_reference, video_poster_service
from prompts.video import (
    inject_last_frame_continuity_prompt,
    render_last_frame_continuity_instruction,
    strip_last_frame_continuity_prompt,
)
from services.video.voice_references import resolve_voice_references
from prompts.styles import video_project_style_suffix
from services.video.merge import video_merger
from utils.crud import CRUDBase
from utils.enums import AiTaskTypeEnum, TaskStatusEnum
from utils.image_protocol import cat_api_root, is_cat_media_model
from services.video import recovery
from controllers._creation import creation_write
from services.creation_objects import CreationObjects

logger = logging.getLogger(__name__)


async def _ensure_video_posters(
    video_url: str,
    poster_id: int,
) -> dict[str, str]:
    """尽力为生成视频补齐海报；海报失败不影响视频结果交付。"""
    if video_url.startswith("/media/"):
        references = {
            "poster_thumbnail_url": video_poster_reference(video_url, "thumbnail"),
            "poster_url": video_poster_reference(video_url, "preview"),
        }
        local_paths = [
            Path(settings.MEDIA_PATH) / str(reference).removeprefix("/media/")
            for reference in references.values()
            if reference
        ]
        if len(local_paths) == 2 and all(path.is_file() for path in local_paths):
            return {key: str(value) for key, value in references.items()}
    try:
        return await video_poster_service.extract_and_store(video_url, poster_id)
    except Exception as error:
        logger.warning(
            "Video poster generation skipped: poster_id=%s error=%s",
            poster_id,
            type(error).__name__,
        )
        return {}


async def _upload_generated_file(key: str, path: Path, content_type: str) -> None:
    from services.oss import oss
    if settings.MEDIA_PROCESSING_REMOTE_ENABLED:
        await oss.put_file(key, path, content_type)
    else:
        with path.open('rb') as source:
            await oss.put_bytes(key, source.read(), content_type)


_PARALLEL_RANGE_THRESHOLD_BYTES = 2 * 1024 * 1024
_PARALLEL_RANGE_SLICE_BYTES = 1024 * 1024
_PARALLEL_RANGE_MAX_SLICES = 64
_PARALLEL_RANGE_CONCURRENCY = 8
_PARALLEL_RANGE_SLICE_RETRIES = 3
_DOWNLOAD_CHUNK_BYTES = 256 * 1024


class _RangeUnsupportedError(Exception):
    """Raised when an origin ignores Range requests instead of returning 206."""


async def _fetch_range_segment_to_file(
    client: httpx.AsyncClient,
    url: str,
    start: int,
    end: int,
    destination: Path,
    semaphore: asyncio.Semaphore,
) -> int:
    expected = end - start + 1
    async with semaphore:
        for attempt in range(_PARALLEL_RANGE_SLICE_RETRIES):
            written = 0
            buffer = bytearray()
            try:
                async with client.stream("GET", url, headers={"Range": f"bytes={start}-{end}"}) as resp:
                    if resp.status_code != 206:
                        raise _RangeUnsupportedError(f"Expected 206 for range, got {resp.status_code}")
                    handle = await asyncio.to_thread(destination.open, "wb")
                    try:
                        async for chunk in resp.aiter_bytes():
                            if not chunk:
                                continue
                            buffer.extend(chunk)
                            written += len(chunk)
                            if len(buffer) >= _DOWNLOAD_CHUNK_BYTES:
                                await asyncio.to_thread(handle.write, bytes(buffer))
                                buffer.clear()
                        if buffer:
                            await asyncio.to_thread(handle.write, bytes(buffer))
                    finally:
                        await asyncio.to_thread(handle.close)
                if written != expected:
                    raise httpx.RemoteProtocolError(
                        f"Incomplete video range {start}-{end}: got {written}, expected {expected}"
                    )
                return written
            except (httpx.TransportError, TimeoutError):
                destination.unlink(missing_ok=True)
                if attempt + 1 >= _PARALLEL_RANGE_SLICE_RETRIES:
                    raise
    raise ValueError(f"Failed video range {start}-{end}")


def _append_segment_files(target_path: Path, segment_paths: list[Path]) -> None:
    with target_path.open("ab") as out:
        for seg in segment_paths:
            with seg.open("rb") as src:
                while buf := src.read(1024 * 1024):
                    out.write(buf)


async def _download_parallel_ranges(
    client: httpx.AsyncClient,
    final_url: str,
    expected_total: int,
    part_path: Path,
    video_dir: str,
    video_id: int,
) -> None:
    step = max(
        _PARALLEL_RANGE_SLICE_BYTES,
        (expected_total + _PARALLEL_RANGE_MAX_SLICES - 1) // _PARALLEL_RANGE_MAX_SLICES,
    )
    ranges: list[tuple[int, int]] = []
    pos = 0
    while pos < expected_total:
        end = min(expected_total - 1, pos + step - 1)
        ranges.append((pos, end))
        pos = end + 1

    semaphore = asyncio.Semaphore(_PARALLEL_RANGE_CONCURRENCY)
    # Probe slice 0 first to confirm 206 Range support before spawning sibling slices.
    await _fetch_range_segment_to_file(
        client, final_url, ranges[0][0], ranges[0][1], part_path, semaphore
    )
    seg_paths = [
        Path(video_dir) / f".{video_id}.mp4.part.{idx}"
        for idx in range(1, len(ranges))
    ]
    try:
        if seg_paths:
            await asyncio.gather(
                *(
                    _fetch_range_segment_to_file(client, final_url, start, end, seg_path, semaphore)
                    for (start, end), seg_path in zip(ranges[1:], seg_paths, strict=True)
                )
            )
            await asyncio.to_thread(_append_segment_files, part_path, seg_paths)
    finally:
        for seg_path in seg_paths:
            seg_path.unlink(missing_ok=True)
    if part_path.stat().st_size != expected_total:
        raise ValueError("Incomplete parallel video download")


async def _finalize_downloaded_video(
    local_path: str, video_id: int, duration_seconds: float | None, *, keep_local: bool,
) -> tuple[str, dict[str, str | float]]:
    """成片落盘后的收尾：上传 OSS、提取海报，返回可访问地址与元数据。"""
    filename = os.path.basename(local_path)
    media_url = f"/media/videos/{filename}"
    from services.oss import make_upload_key, oss

    if oss.enabled and not keep_local:
        key = make_upload_key(None, f"videos/{filename}")
        await _upload_generated_file(key, Path(local_path), "video/mp4")
        # 落库存 key，读取时由 OUT schema 解析为公共 URL
        media_url = key
    posters: dict[str, str | float] = {}
    try:
        posters = await video_poster_service.extract_file_and_store(
            Path(local_path),
            media_url,
            video_id,
        )
    except Exception as error:
        logger.exception("Video poster extraction failed: video_id=%s", video_id)
        posters["poster_extraction_error"] = type(error).__name__
    posters.update(duration_seconds=duration_seconds,
                   duration_source_ref=normalize_media_url(media_url) or media_url)
    if oss.enabled and not keep_local:
        os.remove(local_path)
    logger.info("Video downloaded: video_id=%s -> %s", video_id, media_url)
    return media_url, posters


async def _download_video(remote_url: str, video_id: int, *, keep_local=False, download_headers=None) -> tuple[str, dict[str, str | float]]:
    """将远程视频支持断点续传与并发分片地下载到本地 MEDIA_PATH/videos/ 目录，返回可访问的 /media/ 路径。"""
    video_dir = os.path.join(settings.MEDIA_PATH, "videos")
    os.makedirs(video_dir, exist_ok=True)

    filename = f"{video_id}.mp4"
    local_path = os.path.join(video_dir, filename)
    part_path = Path(video_dir) / f".{video_id}.mp4.part"

    from services.video.duration import measure_video_duration

    if os.path.isfile(local_path) and os.path.getsize(local_path) > 0:
        # 成片已下完、但后续步骤（如 OSS 上传）失败时，直接复用本地文件，避免从头重下。
        try:
            cached_duration = await asyncio.to_thread(measure_video_duration, Path(local_path))
        except Exception:
            cached_duration = None
        if cached_duration and cached_duration > 0:
            logger.info("Video download reused local file: video_id=%s", video_id)
            return await _finalize_downloaded_video(local_path, video_id, cached_duration, keep_local=keep_local)

    existing_bytes = part_path.stat().st_size if part_path.is_file() else 0
    logger.info("Video download start: video_id=%s resume_offset=%s", video_id, existing_bytes)
    stream_timeout = httpx.Timeout(connect=30.0, read=90.0, write=30.0, pool=30.0)
    keep_partial = False
    wrote_valid_chunk = existing_bytes > 0
    allow_parallel = existing_bytes == 0 and not download_headers
    try:
        async with httpx.AsyncClient(timeout=stream_timeout, follow_redirects=True) as client:
            for attempt_range in (True, False):
                req_headers = (
                    {"Range": f"bytes={existing_bytes}-"}
                    if attempt_range and existing_bytes > 0
                    else {}
                )
                req_headers.update(download_headers or {})
                try:
                    parallel_target: tuple[str, int] | None = None
                    async with client.stream("GET", remote_url, headers=req_headers) as resp:
                        status_code = getattr(resp, "status_code", 200)
                        if status_code == 416 and existing_bytes > 0 and attempt_range:
                            part_path.unlink(missing_ok=True)
                            existing_bytes = 0
                            wrote_valid_chunk = False
                            continue
                        resp.raise_for_status()
                        content_type = resp.headers.get("content-type", "").partition(";")[0].strip().lower()
                        if content_type and content_type not in {"video/mp4", "video/webm", "video/quicktime", "application/octet-stream"}:
                            raise ValueError("Video download returned a non-video response")
                        is_partial = status_code == 206 and existing_bytes > 0
                        mode = "ab" if is_partial else "wb"
                        start_offset = existing_bytes if is_partial else 0
                        expected_total: int | None = None
                        if is_partial:
                            content_range = resp.headers.get("content-range", "")
                            if "/" in content_range:
                                total_token = content_range.rsplit("/", 1)[-1].strip()
                                if total_token.isdigit():
                                    expected_total = int(total_token)
                        if expected_total is None:
                            cl = resp.headers.get("content-length")
                            if cl and cl.isdigit() and resp.headers.get("content-encoding", "identity").lower() == "identity":
                                expected_total = start_offset + int(cl)

                        can_parallel = (
                            allow_parallel
                            and not is_partial
                            and status_code == 200
                            and expected_total is not None
                            and expected_total >= _PARALLEL_RANGE_THRESHOLD_BYTES
                            and resp.headers.get("accept-ranges", "").strip().lower() != "none"
                            and resp.headers.get("content-encoding", "identity").lower() == "identity"
                        )
                        if can_parallel and expected_total is not None:
                            parallel_target = (str(resp.url), expected_total)
                        else:
                            written = start_offset
                            with part_path.open(mode) as target:
                                async for chunk in resp.aiter_bytes():
                                    target.write(chunk)
                                    written += len(chunk)
                                    if chunk:
                                        wrote_valid_chunk = True
                            if written <= 0:
                                raise ValueError("Empty video")
                            if expected_total is not None and written != expected_total:
                                raise ValueError("Incomplete video download")

                    if parallel_target is not None:
                        await _download_parallel_ranges(
                            client,
                            parallel_target[0],
                            parallel_target[1],
                            part_path,
                            video_dir,
                            video_id,
                        )
                        wrote_valid_chunk = True
                    break
                except _RangeUnsupportedError:
                    allow_parallel = False
                    part_path.unlink(missing_ok=True)
                    existing_bytes = 0
                    wrote_valid_chunk = False
                    continue
        duration_seconds = await asyncio.to_thread(measure_video_duration, part_path)
        part_path.replace(local_path)
    except (TimeoutError, asyncio.CancelledError, httpx.TransportError, httpx.HTTPStatusError):
        # HTTP 错误（如签名过期 403）也保留已写入分片，刷新地址后可断点续传。
        keep_partial = part_path.is_file() and part_path.stat().st_size > 0
        raise
    finally:
        if not keep_partial:
            part_path.unlink(missing_ok=True)

    return await _finalize_downloaded_video(local_path, video_id, duration_seconds, keep_local=keep_local)


async def _download_last_frame(remote_url: str, video_id: int, *, keep_local=False) -> str:
    """持久化供应商尾帧，避免下一镜头生成时引用临时 URL。"""
    directory = Path(settings.MEDIA_PATH) / "video-references"
    directory.mkdir(parents=True, exist_ok=True)
    destination = directory / f"last-frame-{video_id}.png"
    temporary = directory / f".last-frame-{video_id}.downloading"
    size_bytes = 0
    try:
        async with httpx.AsyncClient(timeout=60, follow_redirects=True) as client:
            async with client.stream("GET", remote_url) as response:
                response.raise_for_status()
                with temporary.open("wb") as target:
                    async for chunk in response.aiter_bytes(chunk_size=8192):
                        size_bytes += len(chunk)
                        if size_bytes > 30 * 1024 * 1024:
                            raise ValueError(localized_message('尾帧图片超过 30MB'))
                        target.write(chunk)
        os.replace(temporary, destination)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise
    from services.oss import make_upload_key, oss

    if oss.enabled and not keep_local:
        key = make_upload_key(None, f"video-references/last-frame-{video_id}.png")
        await _upload_generated_file(key, destination, "image/png")
        destination.unlink(missing_ok=True)
        # 落库存 key，读取时由 OUT schema 解析为公共 URL
        return key
    return f"/media/video-references/{destination.name}"


def _compose_video_prompt(
    scene_prompt: str,
    referenced_media,
    style_key: str | None,
    custom_style_prompt: str | None = None,
    language: str = "zh",
    image_indices: dict[str, int] | None = None,
    image_format: str = "[图{}]",
    audio_indices: dict[str, int] | None = None,
    audio_format: str = "@音频{}",
) -> str:
    """组合视频生成提示词：分镜提示词 + 参考素材提及 + 风格定调。"""
    from prompts.video import normalize_last_frame_continuity_prompt
    prompt = render_reference_mentions(
        normalize_last_frame_continuity_prompt(scene_prompt, language),
        referenced_media,
        image_indices=image_indices,
        image_format=image_format,
        audio_indices=audio_indices,
        audio_format=audio_format,
    )
    style_suffix = video_project_style_suffix(style_key, custom_style_prompt, language)
    if style_suffix:
        prompt = f"{prompt}\n\n{style_suffix}".strip()
    return prompt


async def _next_scene(scene: Scene) -> Scene | None:
    """按小说章节与镜头顺序找到下一镜头，章节末尾自动跨到下一章。"""
    next_in_chapter = await Scene.filter(
        chapter_id=scene.chapter_id,
        sequence__gt=scene.sequence,
    ).order_by("sequence", "id").first()
    if next_in_chapter is not None:
        return next_in_chapter

    chapter = await Chapter.get(id=scene.chapter_id)
    next_chapter = await Chapter.filter(
        novel_id=chapter.novel_id,
        number__gt=chapter.number,
    ).order_by("number", "id").first()
    if next_chapter is None:
        return None
    return await Scene.filter(chapter_id=next_chapter.id).order_by("sequence", "id").first()


async def _inject_last_frame_reference(video: Video, last_frame_url: str) -> dict | None:
    """将尾帧及其首帧用途写入下一镜头，保持操作幂等。"""
    source_scene = await Scene.get(id=video.scene_id)
    if (source_scene.metadata or {}).get("current_video_id") not in (None, video.id):
        return None
    target_scene = await _next_scene(source_scene)
    if target_scene is None:
        return None

    reference = {
        "type": "image",
        "url": last_frame_url,
        "mention_url": last_frame_url,
        "name": f"分镜{source_scene.sequence}生成尾帧.png",
        "content_type": "image/png",
        "source": "previous_scene_last_frame",
        "source_scene_id": source_scene.id,
        "source_video_id": video.id,
    }
    target_metadata = target_scene.metadata if isinstance(target_scene.metadata, dict) else {}
    raw_media = target_metadata.get("video_reference_media")
    media = [item for item in raw_media if isinstance(item, dict)] if isinstance(raw_media, list) else []
    media = [
        item for item in media
        if not (
            item.get("source") == "previous_scene_last_frame"
            and item.get("source_scene_id") == source_scene.id
        )
    ]
    mention = reference_mention_syntax("image", last_frame_url)
    language = (target_scene.prompt_params or {}).get("prompt_language", (video.metadata or {}).get("prompt_language", "zh"))
    prompt_instruction = render_last_frame_continuity_instruction(mention, language)

    workbench_meta = target_metadata.get("workbench")
    is_keyframes_mode = target_metadata.get("video_generation_mode") == "keyframes" or (
        isinstance(workbench_meta, dict) and workbench_meta.get("useLastFrame") is True
    )
    next_metadata: dict = {
        **target_metadata,
        "previous_scene_last_frame_reference": reference,
        "previous_scene_last_frame_prompt_instruction": prompt_instruction,
    }
    if is_keyframes_mode:
        target_scene.prompt = strip_last_frame_continuity_prompt(target_scene.prompt or "")
        next_metadata["video_reference_media"] = media
        existing_first = str(target_metadata.get("first_frame_url") or "").strip()
        if not existing_first or target_metadata.get("first_frame_source") == "previous_scene_last_frame":
            next_metadata["first_frame_url"] = last_frame_url
            next_metadata["first_frame_source"] = "previous_scene_last_frame"
            if isinstance(workbench_meta, dict):
                next_metadata["workbench"] = {**workbench_meta, "firstFrameUrl": last_frame_url}
    else:
        target_scene.prompt = inject_last_frame_continuity_prompt(
            target_scene.prompt or "",
            mention,
            language,
        )
        next_metadata["video_reference_media"] = [reference, *media]

    target_scene.metadata = next_metadata
    await target_scene.save(update_fields=["prompt", "metadata", "updated_at"])
    return {
        "scene_id": target_scene.id,
        "reference": reference,
        "prompt_instruction": prompt_instruction,
    }


class VideoController(CRUDBase[Video, dict, dict]):
    def __init__(self):
        super().__init__(model=Video)
        # 页面轮询和后端自动收口可能同时命中同一任务。按 video_id 串行化，
        # 避免完成瞬间重复下载、写流水和扣余额。
        self._query_locks: dict[int, asyncio.Lock] = {}

    @staticmethod
    async def _set_scene_current_video(scene: Scene, video_id: int) -> None:
        """记录分镜当前展示的视频版本，不覆盖其他分镜元数据。"""
        current_scene = await Scene.get(id=scene.id)
        metadata = current_scene.metadata if isinstance(current_scene.metadata, dict) else {}
        current_scene.metadata = {**metadata, "current_video_id": video_id}
        await current_scene.save(update_fields=["metadata", "updated_at"])

    async def generation_history(self, scene_id: int) -> list[Video]:
        """返回分镜的全部视频生成版本，最新记录在前。"""
        if not await Scene.exists(id=scene_id):
            raise HTTPException(404, detail=localized_message('分镜 {p1} 不存在', p1=f'{scene_id}'))
        return await Video.filter(scene_id=scene_id).order_by("-id")

    async def select_current(self, video_id: int) -> Video:
        """将已完成的视频历史版本恢复为分镜当前版本。"""
        video = await self.get(video_id)
        if video.status != TaskStatusEnum.completed.value or not video.url:
            raise HTTPException(400, detail=localized_message('只有已完成且包含视频文件的记录可以设为当前版本'))
        scene = await Scene.get(id=video.scene_id)
        await self._set_scene_current_video(scene, video.id)
        return video

    async def extract_last_frame(self, video_id: int) -> Video:
        """补提已完成视频的尾帧，复用衔接写入，不查询或提交供应商任务。"""
        lock = self._query_locks.setdefault(video_id, asyncio.Lock())
        async with lock:
            video = await self.get(video_id)
            if video.status != TaskStatusEnum.completed.value or not video.url:
                raise HTTPException(400, detail=localized_message('只有已完成且包含视频文件的记录可以提取尾帧'))
            metadata = video.metadata or {}
            # last_frame_url 也可能是生成请求的输入尾帧，只有带输出来源的才可复用。
            frame = metadata.get("last_frame_url") if metadata.get("last_frame_source") in {"provider", "ffmpeg"} else None
            source = metadata.get("last_frame_source") if frame else "ffmpeg"
            if not isinstance(frame, str) or not frame:
                source = "ffmpeg"
                scene = await Scene.get(id=video.scene_id)
                chapter = await Chapter.get(id=scene.chapter_id)
                novel = await Novel.get(id=chapter.novel_id)
                from services.oss import should_keep_cat_media_local
                try:
                    frame = await last_frame_service.extract_and_store(video.url, video.id, team_id=novel.team_id,
                        **({"keep_local": True} if should_keep_cat_media_local(bool(metadata.get("platform_request_key"))) else {}))
                except Exception as error:
                    logger.warning("Last frame recovery failed: video_id=%s error=%s", video.id, type(error).__name__)
                    raise HTTPException(503, detail=localized_message('尾帧提取失败，原视频未更改，请稍后重试')) from error
            async with in_transaction():
                video = await self.get(video_id)
                propagation = await _inject_last_frame_reference(video, frame)
                video.metadata = {
                    **(video.metadata or {}),
                    "last_frame_url": frame,
                    "last_frame_source": source,
                    "last_frame_injected_scene_id": propagation["scene_id"] if propagation else None,
                    "last_frame_reference": propagation["reference"] if propagation else None,
                    "last_frame_prompt_instruction": propagation["prompt_instruction"] if propagation else None,
                }
                video.metadata.pop("last_frame_extraction_error", None)
                video.metadata.pop("last_frame_propagation_error", None)
                await video.save(update_fields=["metadata", "updated_at"])
            return video

    async def generate(self, req: VideoGenerateRequest, media_base_url: str = "", team_id=None, user_id=None):
        from services.creation_agent.video_jobs import submit_video
        return await submit_video(req, media_base_url=media_base_url, team_id=team_id, user_id=user_id)

    async def _submit_generation(
        self,
        req: VideoGenerateRequest,
        media_base_url: str = "",
        team_id: int | None = None,
        user_id: int | None = None,
        reserved_video_id: int | None = None,
    ) -> Video:
        """提交视频生成请求。

        1. 获取 Scene (含关联 chapter -> novel)
        2. 根据 model_config_id 查找用户已启用的 AiModelConfig
        3. 解析 prompt 中的 @资产昵称 -> subjects
        4. 调用生成器 submit()
        5. 创建 Video 记录 (status=pending)
        """
        scene = await Scene.get_or_none(id=req.scene_id)
        if not scene:
            raise HTTPException(404, detail=localized_message('分镜 {p1} 不存在', p1=f'{req.scene_id}'))

        # 获取 novel_id (通过 chapter)
        # SQLite 测试和开发环境使用单连接；分开预取，避免并发 relation 查询争用连接。
        await scene.fetch_related("chapter")
        await scene.fetch_related("assets")
        novel_id = scene.chapter.novel_id

        # 查找启用的视频配置（团队自定义优先，官方兜底）
        config = await ai_model_config_controller.get_active(
            AiTaskTypeEnum.video.value,
            req.model_config_id,
            team_id=team_id,
        )

        # 解析 @资产昵称，并采用分镜中显式选择的资产衍生状态。
        from services.language import generation_language
        from prompts.video import normalize_last_frame_continuity_prompt
        prompt_language = await generation_language()
        prompt = normalize_last_frame_continuity_prompt(scene.prompt or "", prompt_language)
        metadata = scene.metadata if isinstance(scene.metadata, dict) else {}
        prompt_model = metadata.get("video_prompt_model")
        if prompt_model and prompt_model != config.video_model_type:
            raise HTTPException(409, localized_message("请恢复通用稿或选择与专项稿匹配的视频模型"))
        from prompts.storyboard_sheet_binding import model_image_format
        image_format = model_image_format(prompt_model) if prompt_model else "[图{}]"
        general = (metadata.get("generic_video_prompt") or (scene.prompt_params or {}).get("generic_prompt")
                   or ((metadata.get("work_package") or {}).get("drafts") or {}).get("general")
                   or (metadata.get("work_package") or {}).get("prompt") or "")
        from services.storyboard.blocking_reference import BLOCKING_ID, blocking_sources, resolve_provider_image
        from services.video.reference_media import reference_mention_syntax
        from prompts.storyboard_sheet_binding import bind_blocking, blocking_rules, unbind_blocking
        references = list(req.reference_media)
        if req.generation_mode == "reference":
            sources = blocking_sources(scene.id, metadata)
            image_url = await resolve_provider_image(scene, sources)
            references = [item for item in references
                          if item.mention_url != BLOCKING_ID and item.url not in sources and item.url != image_url]
            marker = reference_mention_syntax("image", BLOCKING_ID)
            if image_url:
                references.append(VideoReferenceMedia(type="image", url=image_url, mention_url=BLOCKING_ID,
                                                       name=localized_message("空间定位图")))
                rules = blocking_rules(metadata.get("prompt_language", prompt_language))
                prompt = bind_blocking(prompt, rules.get(prompt_model, rules["general"]), marker)
            else:
                prompt = unbind_blocking(prompt, marker)
                general = unbind_blocking(general, marker)
        asset_prompt = general + "\n" + prompt if prompt_model else prompt
        try:
            subjects = await resolve_assets(
                (general or prompt) if prompt_model else asset_prompt, novel_id, chapter_number=scene.chapter.number,
                selected_asset_ids=[asset.id for asset in scene.assets],
                selected_variant_ids=normalize_selected_variant_ids(metadata.get("asset_variant_ids")),
                **({"include_selected": True} if prompt_model and req.generation_mode == "reference" else {}),
            )
        except ValueError as error:
            raise HTTPException(409, detail=str(error)) from None
        logger.info(
            "Video resolve_assets: scene_id=%s, novel_id=%s, prompt_len=%d, subject_count=%d",
            scene.id, novel_id, len(prompt), len(subjects),
        )

        # 获取生成器并提交
        generator = get_generator(config)
        record_model_type = get_record_model_type(config)
        duration = req.duration if req.duration is not None else int(scene.duration or 6)
        capabilities = capabilities_for_config(config)
        selection = validate_selection(
            capabilities,
            generation_mode=req.generation_mode,
            resolution=req.resolution,
            aspect_ratio=req.aspect_ratio,
            duration=duration,
            output_format=req.output_format,
            generate_audio=req.generate_audio,
            return_last_frame=req.return_last_frame,
        )
        if req.generation_mode == "keyframes" and not (req.first_frame_url and req.last_frame_url):
            raise HTTPException(400, detail=localized_message('首尾帧模式必须同时上传首帧和尾帧'))
        if req.generation_mode == "keyframes" and req.reference_media:
            raise HTTPException(400, detail=localized_message('首尾帧模式不能同时使用全模态参考素材'))
        first_frame = req.first_frame_url
        last_frame = req.last_frame_url
        if req.generation_mode == "keyframes":
            # 首尾帧落库存 key：生成前先按当前时间重新签发，再交给供应商/本地解析。
            first_frame = resolve_media_url(req.first_frame_url) or req.first_frame_url
            last_frame = resolve_media_url(req.last_frame_url) or req.last_frame_url
            try:
                first_frame = resolve_image_source(first_frame)
                last_frame = resolve_image_source(last_frame)
            except FileNotFoundError as error:
                raise HTTPException(400, detail=localized_message('首尾帧图片不存在：{p1}', p1=f'{error}')) from error
        reference_images: list[str] = []
        image_mentions: dict[str, str] = {}
        reference_videos: list[str] = []
        reference_video_names: list[str] = []
        reference_video_duration = 0.0
        reference_audios: list[str] = []
        audio_mentions: dict[str, str] = {}
        reference_audio_durations: dict[str, float] = {}
        seen_references: set[tuple[str, str]] = set()
        referenced_media = select_referenced_media(asset_prompt, references)
        novel = await Novel.get_or_none(id=novel_id)
        cat_media = is_cat_media_model(config)
        use_reference_audio = selection.generate_audio or capabilities.reference_audio_without_output_toggle
        voice_references = await resolve_voice_references(
            scene=scene,
            novel=novel,
            subjects=subjects,
            capabilities=capabilities,
            cat_media=cat_media,
        ) if novel and req.generation_mode == "reference" and use_reference_audio else []
        from services.creation_agent.skill_execution import current_execution
        logger.info(
            "Video reference filter: scene_id=%s, supplied=%d, referenced=%d",
            scene.id,
            len(references),
            len(referenced_media),
        )
        for reference_index, reference in enumerate(referenced_media, start=1):
            library_verified = None
            if reference.library_resource_id is not None:
                from services.resource_references import resource_for, validate_resource_model, reference_kind
                resource = await resource_for((novel.team_id or 0) if settings.AUTH_ENABLED and novel else 0, reference.library_resource_id, kind=None)
                validate_resource_model(resource, capabilities)
                if reference.type != reference_kind(resource):
                    raise HTTPException(400, detail=localized_message("引用类型与资源类型不一致"))
                reference.mention_url = reference.mention_url or reference.url
                reference.url = resource.storage_ref
                for field in ("duration", "width", "height", "fps", "codec", "content_type", "size_bytes"):
                    if field in resource.media:
                        setattr(reference, field, resource.media[field])
                library_verified = resource.media
            identity = (reference.type, reference.url)
            if identity in seen_references:
                continue
            seen_references.add(identity)
            verified = library_verified or await verify_local_reference(reference.type, reference.url, capabilities)
            if reference.type == "image":
                try:
                    reference_images.append(
                        resolve_image_source(resolve_media_url(reference.url) or reference.url)
                    )
                    image_mentions[reference.mention_url or reference.url] = reference_images[-1]
                except FileNotFoundError as error:
                    raise HTTPException(400, detail=localized_message('参考图片不存在：{p1}', p1=f'{error}')) from error
                continue
            if reference.type == "audio":
                from services.video.voice_references import resolve_reference_audio_url
                if capabilities.max_reference_audios is not None and capabilities.max_reference_audios <= 0:
                    raise HTTPException(400, detail=localized_message('当前模型不支持参考音频'))
                if not use_reference_audio:
                    raise HTTPException(400, detail=localized_message('使用参考音频时需开启生成音频'))
                if (
                    capabilities.reference_audio_max_size_mb is not None
                    and reference.size_bytes is not None
                    and reference.size_bytes > capabilities.reference_audio_max_size_mb * 1024 * 1024
                ):
                    raise HTTPException(
                        400,
                        detail=localized_message('单段参考音频不能超过 {p1}MB', p1=f'{capabilities.reference_audio_max_size_mb}'),
                    )
                duration_value = (verified or {}).get("duration") or reference.duration
                if not duration_value:
                    raise HTTPException(400, detail=localized_message('无法校验参考音频时长，请重新上传该音频'))
                audio_duration = float(duration_value)
                audio_max = capabilities.reference_audio_duration_max
                if audio_duration < capabilities.reference_audio_duration_min or (
                    audio_max is not None and audio_duration > audio_max
                ):
                    raise HTTPException(
                        400,
                        detail=localized_message(
                            '当前模型要求单段参考音频时长为 {p1}-{p3} 秒',
                            p1=f'{capabilities.reference_audio_duration_min}',
                            p3=f'{audio_max if audio_max is not None else "∞"}',
                        ),
                    )
                raw_audio_name = str(reference.mention_name or reference.name or f"参考音频 {reference_index}")
                resolved_audio = await resolve_reference_audio_url(
                    reference.url,
                    capabilities,
                    team_id=team_id,
                    cat_media=cat_media or capabilities.api_protocol.value == "novelvids",
                    label=raw_audio_name,
                )
                reference_audios.append(resolved_audio)
                audio_mentions[reference.mention_url or reference.url] = resolved_audio
                reference_audio_durations.setdefault(resolved_audio, audio_duration)
                continue
            duration_value = (verified or {}).get("duration") or reference.duration
            if not duration_value:
                raise HTTPException(400, detail=localized_message('无法校验参考视频时长，请重新上传该视频'))
            reference_video_duration += float(duration_value)
            raw_video_name = str(
                (reference.name or reference.mention_name)
                if reference.library_resource_id is not None
                else (reference.mention_name or reference.name)
                or f"参考视频 {reference_index}"
            ) or f"参考视频 {reference_index}"
            reference_video_names.append(raw_video_name.replace("【", "(").replace("】", ")"))
            if reference.url.startswith("/media/"):
                if cat_media or capabilities.supports_temporary_file_upload:
                    reference_videos.append(reference.url)
                elif not media_base_url:
                    raise HTTPException(400, detail=localized_message('本地参考视频缺少可访问的媒体地址'))
                else:
                    reference_videos.append(f"{media_base_url}{reference.url}")
            else:
                reference_videos.append(resolve_media_url(reference.url) or reference.url)

        subjects = (
            limit_subject_images(subjects, capabilities.max_reference_images, reference_images)
            if capabilities.max_reference_images is not None
            else subjects
        )
        ordered_images = list(dict.fromkeys([image for subject in subjects for image in subject.get('images', [])] + reference_images))
        if capabilities.max_reference_images is not None and len(ordered_images) > capabilities.max_reference_images:
            if capabilities.max_reference_images <= 0:
                raise HTTPException(400, detail=localized_message('当前模型不支持参考图片'))
            raise HTTPException(
                400,
                detail=(
                    localized_message('当前模型最多接收 {p1} 张参考图片，已包含分镜所选资产图', p1=f'{capabilities.max_reference_images}')
                ),
            )
        if capabilities.max_reference_videos is not None and len(reference_videos) > capabilities.max_reference_videos:
            if capabilities.max_reference_videos <= 0:
                raise HTTPException(400, detail=localized_message('当前模型不支持参考视频'))
            raise HTTPException(400, detail=localized_message('当前模型最多接收 {p1} 个参考视频', p1=f'{capabilities.max_reference_videos}'))
        if (
            capabilities.reference_video_total_duration_max is not None
            and reference_video_duration > capabilities.reference_video_total_duration_max + 0.001
        ):
            raise HTTPException(
                400,
                detail=localized_message('当前模型参考视频总时长不能超过 {p1} 秒', p1=f'{capabilities.reference_video_total_duration_max}'),
            )
        if (
            capabilities.input_output_video_duration_max is not None
            and selection.duration != -1
            and reference_video_duration + selection.duration
            > capabilities.input_output_video_duration_max + 0.001
        ):
            raise HTTPException(
                400,
                detail=(
                    localized_message('当前模型要求输入参考视频与输出视频总时长不超过 {p1} 秒', p1=f'{capabilities.input_output_video_duration_max}')
                ),
            )
        image_indices = {mention: ordered_images.index(url) + 1 for mention, url in image_mentions.items()}
        # Audio URLs are deduplicated by the shared content builder. Use the same
        # order here, including voice bindings and uploaded reference audios.
        audio_urls = list(dict.fromkeys([*(item.url for item in voice_references), *reference_audios]))
        if capabilities.max_reference_audios is not None and len(audio_urls) > capabilities.max_reference_audios:
            raise HTTPException(
                400,
                detail=localized_message('当前模型最多接收 {p1} 段参考音频', p1=f'{capabilities.max_reference_audios}'),
            )
        total_reference_count = len(ordered_images) + len(reference_videos) + len(audio_urls)
        if capabilities.max_total_references is not None and total_reference_count > capabilities.max_total_references:
            raise HTTPException(
                400,
                detail=localized_message(
                    '当前模型最多接收 {p1} 个参考素材（当前图片、视频与音频共 {p3} 个）',
                    p1=f'{capabilities.max_total_references}',
                    p3=f'{total_reference_count}',
                ),
            )
        audio_durations_by_url: dict[str, float] = {}
        for item in voice_references:
            if item.duration is not None:
                audio_durations_by_url.setdefault(item.url, float(item.duration))
        for url, audio_duration in reference_audio_durations.items():
            audio_durations_by_url.setdefault(url, audio_duration)
        total_audio_duration = sum(audio_durations_by_url.get(url, 0.0) for url in audio_urls)
        if (
            capabilities.reference_audio_total_duration_max is not None
            and total_audio_duration > capabilities.reference_audio_total_duration_max + 0.001
        ):
            raise HTTPException(
                400,
                detail=localized_message(
                    '当前镜头参考音频总时长为 {p1} 秒，当前模型最多允许 {p3} 秒',
                    p1=f'{total_audio_duration:g}',
                    p3=f'{capabilities.reference_audio_total_duration_max}',
                ),
            )
        audio_indices = {mention: audio_urls.index(url) + 1 for mention, url in audio_mentions.items()}
        if image_format.startswith("<Picture") or (
            not prompt_model
            and config.video_model_type in ("minimax_h3", "minimax_h3_autodl")
            and config.api_protocol != "novelvids"
        ):
            audio_format = "<Audio {}>"
        elif image_format == "图{}":
            audio_format = "音频{}"
        else:
            audio_format = "@音频{}"
        effective_custom_style = novel.custom_style_prompt if novel else None
        effective_style_key = novel.style_key if novel else None
        if novel and not effective_custom_style:
            from services.visual_styles import parse_custom_style_id, visual_style_service
            if parse_custom_style_id(effective_style_key) is not None:
                effective_custom_style = await visual_style_service.resolve_project_prompt(
                    novel,
                    kind="video",
                    language=prompt_language,
                    with_label=True,
                )
                effective_style_key = None
        provider_prompt = _compose_video_prompt(
            prompt,
            referenced_media,
            effective_style_key,
            effective_custom_style,
            language=prompt_language,
            image_indices=image_indices,
            image_format=image_format,
            audio_indices=audio_indices,
            audio_format=audio_format,
        )
        if current_execution.get() or prompt_model:
            from prompts.video import normalize_last_frame_continuity_prompt
            provider_prompt = render_reference_mentions(
                normalize_last_frame_continuity_prompt(prompt, prompt_language),
                referenced_media,
                image_indices=image_indices,
                image_format=image_format,
                audio_indices=audio_indices,
                audio_format=audio_format,
            )
        if req.generation_mode == "keyframes":
            input_image_count = int(bool(first_frame)) + int(bool(last_frame))
        else:
            input_image_count = len({
                image
                for subject in subjects
                for image in subject.get("images", [])
            }.union(reference_images))
        voice_bindings = [
            {"index": audio_urls.index(item.url) + 1, "kind": item.kind, "subjects": list(item.subjects)}
            for item in voice_references
        ]
        if current_execution.get():
            from prompts.skill_pack import render_voice_bindings
            voice_instruction = render_voice_bindings(voice_bindings)
        else:
            voice_instruction = render_voice_reference_instruction(
                voice_bindings, language=prompt_language
            ) if use_reference_audio else ""
        if voice_instruction:
            provider_prompt += "\n\n" + voice_instruction
        video_metadata = {
            "prompt_language": prompt_language,
            "source_prompt": (general or prompt).strip(),
            "generation_prompt": prompt.strip(),
            "generation_mode": req.generation_mode,
            "first_frame_url": req.first_frame_url,
            "last_frame_url": req.last_frame_url,
            "model_config_id": config.id,
            "novel_id": novel_id,
            "has_video_reference": len(reference_videos) > 0,
            "input_video_seconds": reference_video_duration,
            "input_image_count": input_image_count,
            "model_name": config.name,
            "model": config.model,
            "video_model_type": config.video_model_type,
            "api_protocol": config.api_protocol,
            "group_name": config.group_name,
            "resolution": selection.resolution,
            "aspect_ratio": selection.aspect_ratio,
            "duration": selection.duration,
            "output_format": selection.output_format,
            "generate_audio": selection.generate_audio,
            "return_last_frame": selection.return_last_frame,
            "reference_media": [item.model_dump() for item in referenced_media],
            "voice_references": [
                {
                    "reference_id": item.reference_id,
                    "nickname": item.nickname,
                    "kind": item.kind,
                    "subjects": list(item.subjects),
                    "source": item.source,
                }
                for item in voice_references
            ],
        }
        if is_cat_media_model(config):
            video_metadata["platform_request_key"] = str(uuid4())
            video_metadata["platform_base_url"] = cat_api_root(config.base_url)
        elif config.api_protocol in ("guangying", "video_tasks"):
            video_metadata["provider_request_key"] = str(uuid4())
        if team_id is not None:
            video_metadata["team_id"] = team_id
        if user_id is not None:
            video_metadata["user_id"] = user_id
        # Reserve an active generation before the external call. Deletion sees
        # this row atomically, without holding a database lock over the network.
        await scene.fetch_related('chapter')
        async with creation_write(scene.chapter.novel_id):
            await CreationObjects(scene.chapter.novel_id).get('scene', scene.id)
            if reserved_video_id is not None:
                video = await Video.get(id=reserved_video_id, scene_id=scene.id)
                if video.status != TaskStatusEnum.queued.value:
                    raise HTTPException(409, localized_message("视频任务已停止或已提交"))
                video_metadata = {**video.metadata, **video_metadata}
                video.metadata = {**video_metadata, 'submission_pending': True}
                video.status = TaskStatusEnum.running.value
                await video.save(update_fields=['metadata', 'status'])
            else:
                video = await Video.create(scene_id=scene.id, model_type=record_model_type.value,
                    external_task_id=None, status=TaskStatusEnum.running.value,
                    metadata={**video_metadata, 'submission_pending': True})
        try:
            external_task_id = await generator.submit(
                prompt=provider_prompt,
                subjects=subjects if subjects and req.generation_mode == "reference" else None,
                duration=selection.duration,
                aspect_ratio=selection.aspect_ratio,
                resolution=selection.resolution,
                output_format=selection.output_format,
                generate_audio=selection.generate_audio,
                generation_mode=req.generation_mode,
                first_frame_url=first_frame,
                last_frame_url=last_frame,
                reference_images=reference_images,
                reference_videos=reference_videos,
                reference_video_names=reference_video_names,
                reference_audios=audio_urls,
                return_last_frame=selection.return_last_frame,
                team_id=team_id,
                **({"provider_request_key": video_metadata["provider_request_key"]} if "provider_request_key" in video_metadata else {}),
                **({"platform_request_key":video_metadata["platform_request_key"], "billing_video_id": video.id} if "platform_request_key" in video_metadata else {}),
            )
        except VideoProviderError as error:
            persisted = await Video.get(id=video.id)
            if persisted.status in (TaskStatusEnum.completed.value, TaskStatusEnum.cancelled.value) or (
                persisted.status == TaskStatusEnum.failed.value and persisted.metadata.get("provider_terminal")
            ):
                return persisted
            video_metadata = {**persisted.metadata, **video_metadata}
            video_metadata.pop("submission_pending", None)
            # 供应商在提交阶段直接拒绝请求时也创建失败记录，让异常在预览区可见，
            # 并使分镜状态在刷新页面后仍保持为红色。
            video.status = TaskStatusEnum.failed.value
            video.metadata = {**video_metadata, 'error': str(error)}
            if error.submission_uncertain:
                video.metadata.update(submission_uncertain=True, recovery_from_uncertain=True,
                    error=localized_message('视频生成未完成，可以重新生成') + '：' + str(error))
                if key := video_metadata.get("platform_request_key"):
                    video.status = TaskStatusEnum.pending.value
                    video.external_task_id = "req-" + key
                    video.metadata.update(sync_state="checking", error=localized_message("提交结果待确认，后台将核对原任务，请勿重新生成。"))
            await video.save(update_fields=['external_task_id', 'status', 'metadata', 'updated_at'])
            await self._set_scene_current_video(scene, video.id)
            if video.status == TaskStatusEnum.failed.value:
                err_str = str(video.metadata.get("error") or error)[:1000]
                if agent_run_id := video_metadata.get("agent_run_id"):
                    from models.ai_task import AiTask
                    await AiTask.filter(id=agent_run_id, error_message__isnull=True).update(error_message=err_str)
                from services.billing.platform import is_platform_model
                if not is_platform_model(config) and video_metadata.get("novel_id") is not None:
                    from models.usage_record import ModelUsageRecord
                    if not await ModelUsageRecord.filter(video_id=video.id, billing_type="video").exists():
                        try:
                            rec = await billing_recorder.record_video(
                                novel_id=video_metadata.get("novel_id"),
                                model_config_id=config.id,
                                seconds=0.0,
                                resolution=video_metadata.get("resolution"),
                                input_video_seconds=video_metadata.get("input_video_seconds", 0),
                                has_video_reference=video_metadata.get("has_video_reference", False),
                                input_image_count=video_metadata.get("input_image_count", 0),
                                status=TaskStatusEnum.failed.value,
                                duration_seconds=0.0,
                                video_id=video.id,
                                team_id=team_id,
                                user_id=user_id,
                            )
                            if rec is not None:
                                rec.usage = {**(rec.usage or {}), "error_message": err_str}
                                await rec.save(update_fields=["usage"])
                        except Exception:
                            logger.exception("billing record failed for rejected video submit %s", video.id)
            logger.warning(
                "Video submit rejected: video_id=%s, scene_id=%s, model_config_id=%s",
                video.id,
                scene.id,
                config.id,
            )
            return video

        except BaseException:
            persisted = await Video.get(id=video.id)
            if persisted.status in (TaskStatusEnum.completed.value, TaskStatusEnum.cancelled.value) or (
                persisted.status == TaskStatusEnum.failed.value and persisted.metadata.get("provider_terminal")
            ):
                raise
            video_metadata = {**persisted.metadata, **video_metadata}
            video_metadata.pop("submission_pending", None)
            video.status = TaskStatusEnum.failed.value
            video.metadata = {**video_metadata, 'submission_uncertain': True, 'recovery_from_uncertain': True, 'error': '视频生成未完成，可以重新生成'}
            if key := video_metadata.get("platform_request_key"):
                video.status = TaskStatusEnum.pending.value
                video.external_task_id = "req-" + key
                video.metadata.update(sync_state="checking", error=localized_message("提交结果待确认，后台将核对原任务，请勿重新生成。"))
            await video.save(update_fields=['external_task_id', 'status', 'metadata', 'updated_at'])
            raise

        # 创建 Video 记录
        video.external_task_id = external_task_id
        video.status = TaskStatusEnum.pending.value
        persisted = await Video.get(id=video.id)
        if persisted.status in (TaskStatusEnum.completed.value, TaskStatusEnum.cancelled.value) or (
            persisted.status == TaskStatusEnum.failed.value and persisted.metadata.get("provider_terminal")
        ):
            return persisted
        video.metadata = {**persisted.metadata, **video_metadata}
        video.metadata.pop("submission_pending", None)
        await video.save(update_fields=['external_task_id', 'status', 'metadata', 'updated_at'])
        await self._set_scene_current_video(scene, video.id)
        logger.info(
            "Video generate: video_id=%s, scene_id=%s, task_id=%s",
            video.id, scene.id, external_task_id,
        )
        return video

    async def query_status(self, video_id: int) -> Video:
        """查询视频生成状态，如有变化则更新 Video 记录。"""
        lock = self._query_locks.setdefault(video_id, asyncio.Lock())
        async with lock:
            return await recovery.query_with_recovery(await self.get(video_id), self._query_status_unlocked)

    async def _query_status_unlocked(self, video_id: int) -> Video:
        """在单视频互斥锁内查询并收口供应商任务。"""
        video = await self.get(video_id)

        if recovery.recoverable(video):
            video.status = TaskStatusEnum.pending.value
            video.external_task_id = video.external_task_id or "req-" + video.metadata["platform_request_key"]
            video.metadata = {**video.metadata, "sync_state": "checking", "recovery_from_uncertain": True}
            video.metadata.pop("error", None)
            await video.save(update_fields=["status", "external_task_id", "metadata", "updated_at"])

        metadata_revision = dict(video.metadata or {})

        # 已完成或已失败的不再查询
        if video.status in (
            TaskStatusEnum.completed.value,
            TaskStatusEnum.failed.value,
            TaskStatusEnum.cancelled.value,
        ):
            if (video.metadata or {}).get('agent_run_id'):
                from services.creation_agent.video_settlement import settle_video
                await settle_video(video)
            return video

        if not video.external_task_id:
            if (video.metadata or {}).get('submission_pending') or (video.status == TaskStatusEnum.queued.value and (video.metadata or {}).get('agent_run_id')):
                return video
            raise HTTPException(400, detail=localized_message('该视频无外部任务ID，无法查询'))

        # 新记录保存了配置 ID：即使管理员之后停用它，也要用原配置完成状态查询。
        # 历史记录没有配置 ID 时，继续回退到当前启用配置。
        # 团队作用域从视频元数据读取（生成时固化）。
        metadata = video.metadata or {}
        team_id = metadata.get("team_id")
        config_id = metadata.get("model_config_id")
        if config_id is not None:
            config = await ai_model_config_controller.get_configured_for_task(
                AiTaskTypeEnum.video.value,
                int(config_id),
                team_id=team_id,
            )
        else:
            config = await ai_model_config_controller.get_active(
                AiTaskTypeEnum.video.value, team_id=team_id
            )

        if metadata.get("legacy_video_query"):
            from services.video.ark_migration import legacy_query_config
            config = legacy_query_config(config) or config
        if metadata.get("platform_base_url") and metadata["platform_base_url"] != cat_api_root(config.base_url):
            raise HTTPException(409, localized_message("原任务的平台连接已变更，请恢复原连接后同步。请勿重新生成。"))
        # Upstream credentials are not the local login. Preserve accepted jobs
        # and pause denied queries until the configured connection changes.
        query_blocked = metadata.get('query_blocked') or {}
        config_version = str(config.updated_at)
        query_help = {
            401: localized_message('视频结果查询权限已失效，请重新连接模型平台后刷新状态。原任务已保留，请勿重新生成。'),
            403: localized_message('模型平台拒绝读取此视频，请检查账号和模型权限后重新连接。原任务已保留，请勿重新生成。'),
        }
        if query_blocked.get('config_version') == config_version:
            raise HTTPException(409, query_blocked.get('reason') or query_help[query_blocked['http_status']])
        generator = get_generator(config)
        try:
            if metadata.get("cloud_result") and not metadata.get("result_refresh_required"):
                result = {**metadata["cloud_result"], "status": TaskStatusEnum.completed}
            elif (metadata.get("platform_base_url") or is_cat_media_model(config)) and config.api_protocol != "novelvids":
                from services.video.cat_recovery import query_result
                result = await query_result(config, video)
            elif config.api_protocol == "novelvids" and metadata.get("download_retry_pending"):
                result = await generator.query(video.external_task_id, refresh=True)
            else:
                result = await generator.query(video.external_task_id)
        except VideoRequestNotFound as error:
            if not await recovery.missing_request_expired(video):
                raise HTTPException(404, detail=str(error)) from None
            result = {
                "status": TaskStatusEnum.failed,
                "metadata": {"error": localized_message("多次查询仍未找到视频任务，已停止等待。请核对生成记录后重试。")},
            }
        except VideoProviderError as error:
            cat_detail = str(error) if config.api_protocol == "novelvids" else None
            if error.status_code not in {401, 403}:
                if cat_detail:
                    raise HTTPException(error.status_code or 502, detail=cat_detail) from None
                raise
            reason = cat_detail or query_help[error.status_code]
            await Video.filter(id=video.id).update(metadata={**metadata, 'query_blocked': {
                'config_version': config_version, 'http_status': error.status_code, 'reason':reason}})
            logger.warning('Video query authorization blocked: video_id=%s http_status=%s', video_id, error.status_code)
            raise HTTPException(409, reason) from None
        metadata.pop('query_blocked', None)
        metadata.pop('request_missing_since', None)
        video.metadata = metadata
        logger.info(
            "Video query result: video_id=%s, status=%s, has_url=%s",
            video_id, result.get("status"), bool(result.get("url")),
        )

        # 更新 Video 记录
        new_status = result["status"].value
        result_metadata = result.get("metadata") if isinstance(result.get("metadata"), dict) else {}
        raw_progress = result.get("progress")
        metadata.update(cloud_generation_status=TaskStatusEnum(new_status).name.lower())
        if new_status == TaskStatusEnum.completed.value:
            metadata["progress"] = 100
        elif isinstance(raw_progress, (int, float)) and not isinstance(raw_progress, bool):
            clamped_progress = max(0, min(100, int(round(raw_progress))))
            prev_progress = metadata.get("progress")
            if (
                new_status == TaskStatusEnum.running.value
                and isinstance(prev_progress, (int, float))
                and not isinstance(prev_progress, bool)
            ):
                metadata["progress"] = max(int(round(prev_progress)), clamped_progress)
            else:
                metadata["progress"] = clamped_progress
        metadata.pop("submission_uncertain", None)
        metadata.pop("submission_pending", None)
        if new_status in (TaskStatusEnum.failed.value, TaskStatusEnum.cancelled.value):
            metadata.update(provider_terminal=True, sync_state="failed")
        elif new_status == TaskStatusEnum.completed.value:
            metadata["cloud_result"] = {"url": result.get("url"), "metadata": result_metadata}
            metadata.pop("result_refresh_required", None)
            if not await Video.filter(id=video.id, metadata=metadata_revision,
                                      status__in=recovery.ACTIVE_STATUSES).update(
                metadata=metadata, updated_at=datetime.now(timezone.utc)):
                return await self.get(video.id)
            await video.refresh_from_db()
            metadata = video.metadata
            metadata_revision = dict(metadata)
        video.metadata = metadata
        update_fields = ["status", "metadata"]

        video.status = new_status

        # 视频完成时，下载到本地替换临时 URL
        from services.oss import should_keep_cat_media_local
        keep_cat_local = should_keep_cat_media_local(is_cat_media_model(config))
        remote_url = result.get("url")
        if remote_url:
            try:
                options = {"keep_local": True} if keep_cat_local else {}
                if config.api_protocol == "video_tasks":
                    remote_url, options["download_headers"] = generator.download(remote_url)
                downloaded = await _download_video(remote_url, video.id, **options)
                if isinstance(downloaded, tuple):
                    media_url, posters = downloaded
                    video.metadata = {**(video.metadata or {}), **posters}
                    if "metadata" not in update_fields:
                        update_fields.append("metadata")
                else:  # 兼容测试替身和旧扩展实现
                    media_url = downloaded
                video.url = media_url
                if isinstance(video.metadata, dict):
                    if video.metadata.pop("download_retry_pending", None) and "metadata" not in update_fields:
                        update_fields.append("metadata")
                update_fields.append("url")
                video.metadata.update(sync_state="completed")
                video.metadata.pop("error", None)
                video.metadata.pop("cloud_result", None)
                video.metadata.pop("sync_error_type", None)
            except Exception as e:
                video.status = TaskStatusEnum.running.value
                video.metadata = {**metadata, "download_retry_pending": True, "sync_state": "pending",
                                  "sync_error_type": type(e).__name__, "error": localized_message("云端已生成，正在重试同步原视频，请勿重新生成。")}
                if isinstance(e, httpx.HTTPStatusError) and e.response.status_code in {301, 302, 303, 307, 308, 401, 403, 404, 410}:
                    video.metadata["result_refresh_required"] = True
                await Video.filter(id=video.id, metadata=metadata_revision, status__in=recovery.ACTIVE_STATUSES).update(
                    status=video.status, metadata=video.metadata, updated_at=datetime.now(timezone.utc))
                return await self.get(video.id)
        elif new_status == TaskStatusEnum.completed.value:
            video.status = TaskStatusEnum.running.value
            video.metadata.update(download_retry_pending=True, sync_state="pending",
                                  result_refresh_required=True,
                                  error=localized_message("云端已生成，正在等待可用的成片地址，请勿重新生成。"))
            await Video.filter(id=video.id, metadata=metadata_revision, status__in=recovery.ACTIVE_STATUSES).update(
                status=video.status, metadata=video.metadata, updated_at=datetime.now(timezone.utc))
            return await self.get(video.id)

        if result.get("metadata"):
            video.metadata = {**(video.metadata or {}), **result["metadata"]}
            if "metadata" not in update_fields:
                update_fields.append("metadata")

        provider_last_frame_url = result_metadata.get("last_frame_url")
        if (
            new_status == TaskStatusEnum.completed.value
            and (video.metadata or {}).get("return_last_frame") is True
        ):
            persisted_last_frame_url: str | None = None
            last_frame_source: str | None = None
            try:
                if isinstance(provider_last_frame_url, str) and provider_last_frame_url:
                    persisted_last_frame_url = await _download_last_frame(
                        provider_last_frame_url,
                        video.id,
                        **({"keep_local": True} if keep_cat_local else {}),
                    )
                    last_frame_source = "provider"
            except Exception as error:
                logger.warning(
                    "Provider last frame download failed; falling back to FFmpeg: video_id=%s, error=%s",
                    video.id,
                    error,
                )

            if persisted_last_frame_url is None:
                video_source = video.url or remote_url
                try:
                    if not isinstance(video_source, str) or not video_source:
                        raise ValueError(localized_message('生成视频没有可读取的文件地址'))
                    persisted_last_frame_url = await last_frame_service.extract_and_store(
                        video_source,
                        video.id,
                        team_id=metadata.get("team_id"),
                        **({"keep_local": True} if keep_cat_local else {}),
                    )
                    last_frame_source = "ffmpeg"
                except Exception as error:
                    logger.exception("Last frame extraction failed: video_id=%s", video.id)
                    video.metadata = {
                        **(video.metadata or {}),
                        "last_frame_extraction_error": str(error)[:300],
                    }

            if persisted_last_frame_url is not None:
                try:
                    propagation = await _inject_last_frame_reference(video, persisted_last_frame_url)
                    video.metadata = {
                        **(video.metadata or {}),
                        "last_frame_url": persisted_last_frame_url,
                        "last_frame_source": last_frame_source,
                        "last_frame_injected_scene_id": propagation["scene_id"] if propagation else None,
                        "last_frame_reference": propagation["reference"] if propagation else None,
                        "last_frame_prompt_instruction": (
                            propagation["prompt_instruction"] if propagation else None
                        ),
                    }
                except Exception as error:
                    logger.exception("Last frame propagation failed: video_id=%s", video.id)
                    video.metadata = {
                        **(video.metadata or {}),
                        "last_frame_url": persisted_last_frame_url,
                        "last_frame_source": last_frame_source,
                        "last_frame_propagation_error": str(error)[:300],
                    }

            if "metadata" not in update_fields:
                update_fields.append("metadata")

        agent_settlement = bool(metadata.get("agent_run_id") and new_status in {3, 4, 5})
        if agent_settlement:
            video.metadata = {**(video.metadata or {}), "provider_accounting": {
                "status": new_status,
                "usage_reported": result_metadata.get("duration") is not None,
                "reported_seconds": result_metadata.get("duration"),
                **({"video_count": int(new_status == TaskStatusEnum.completed.value)}
                   if (config.pricing or {}).get("billing_unit") == "per_video" else {}),
                "seconds": (result_metadata["duration"] if result_metadata.get("duration") is not None else metadata.get("duration")) if new_status == 3 else 0,
            }, "billing_pending": True}
            if "metadata" not in update_fields:
                update_fields.append("metadata")

        # Save the result and its existing settlement receipt atomically, so a
        # crash cannot leave a completed video with no retryable accounting work.
        changes = {field: getattr(video, field) for field in update_fields}
        async with in_transaction():
            if not await Video.filter(id=video.id, status__in=recovery.ACTIVE_STATUSES,
                                      metadata=metadata_revision).update(**changes, updated_at=datetime.now(timezone.utc)):
                return await self.get(video.id)
            if agent_settlement:
                from models.agent_operation import AgentOperation
                await AgentOperation.get_or_create(task_id=metadata['agent_run_id'], key='billing:video')
        await video.refresh_from_db()

        if (
            metadata.get("agent_run_id")
            and new_status in {TaskStatusEnum.pending.value, TaskStatusEnum.running.value, TaskStatusEnum.queued.value}
            and isinstance(video.progress, int)
        ):
            from models.ai_task import AiTask
            await AiTask.filter(
                id=metadata["agent_run_id"],
                status__in=[TaskStatusEnum.pending.value, TaskStatusEnum.running.value, TaskStatusEnum.queued.value],
            ).update(progress=video.progress)

        if agent_settlement:
            from services.creation_agent.video_settlement import settle_video
            await settle_video(video)
            return video

        try:
            if metadata.get("novel_id") is not None:
                duration_seconds = None
                if video.created_at:
                    duration_seconds = max(0.0, (datetime.now(timezone.utc) - video.created_at).total_seconds())
                if new_status == TaskStatusEnum.completed.value:
                    seconds = result_metadata.get("duration") or metadata.get("duration")
                    record = await billing_recorder.record_video(
                        novel_id=metadata.get("novel_id"),
                        model_config_id=metadata.get("model_config_id"),
                        seconds=seconds,
                        resolution=metadata.get("resolution"),
                        input_video_seconds=metadata.get("input_video_seconds", 0),
                        has_video_reference=metadata.get("has_video_reference", False),
                        input_image_count=metadata.get("input_image_count", 0),
                        status=TaskStatusEnum.completed.value,
                        duration_seconds=duration_seconds,
                        video_id=video.id,
                        team_id=metadata.get("team_id"),
                        user_id=metadata.get("user_id"),
                    )
                    await self._consume_balance(record, metadata.get("team_id"), user_id=metadata.get("user_id"))
                elif new_status in (TaskStatusEnum.failed.value, TaskStatusEnum.cancelled.value):
                    record = await billing_recorder.record_video(
                        novel_id=metadata.get("novel_id"),
                        model_config_id=metadata.get("model_config_id"),
                        seconds=0.0,
                        resolution=metadata.get("resolution"),
                        input_video_seconds=metadata.get("input_video_seconds", 0),
                        has_video_reference=metadata.get("has_video_reference", False),
                        input_image_count=metadata.get("input_image_count", 0),
                        status=TaskStatusEnum.failed.value,
                        duration_seconds=duration_seconds,
                        video_id=video.id,
                        team_id=metadata.get("team_id"),
                        user_id=metadata.get("user_id"),
                    )
                    await self._consume_balance(record, metadata.get("team_id"), user_id=metadata.get("user_id"))
        except Exception:
            logger.exception("billing record failed for video %s", video.id)

        await video.save(update_fields=update_fields)
        return video

    @staticmethod
    async def _consume_balance(record, team_id, user_id=None) -> None:
        from services.billing.recorder import _consume_team_balance
        await _consume_team_balance(record, team_id, user_id)

    async def remove(self, video_id: int) -> None:
        from services.creative_deletion import delete_video

        instance = await self.get(video_id)
        scene = await Scene.with_deleted().filter(id=instance.scene_id).select_related("chapter").get()
        await delete_video(video_id, scene.chapter.novel_id)

    async def get_chapter_videos(self, chapter_id: int) -> list[dict]:
        """获取章节下所有分镜的视频，按 scene.sequence 排序。

        Returns:
            [
                {
                    "scene_id": 1,
                    "sequence": 1,
                    "description": "镜头描述",
                    "duration": 4.0,
                    "video": {
                        "id": 10,
                        "url": "/media/videos/10.mp4",
                        "status": 3,
                        "model_type": 4
                    } | None
                },
                ...
            ]
        """
        # 查询该章节的所有分镜，按 sequence 排序
        scenes = await Scene.filter(chapter_id=chapter_id).order_by("sequence")

        result = []
        for scene in scenes:
            # 优先使用用户从生成记录中选定的版本，再回退到最新完成版本。
            metadata = scene.metadata if isinstance(scene.metadata, dict) else {}
            current_video_id = metadata.get("current_video_id")
            video = None
            if isinstance(current_video_id, int):
                video = await Video.filter(
                    id=current_video_id,
                    scene_id=scene.id,
                    status=TaskStatusEnum.completed.value,
                ).first()
            if video is None:
                video = await Video.filter(
                    scene_id=scene.id,
                    status=TaskStatusEnum.completed.value,
                ).order_by("-id").first()

            item = {
                "scene_id": scene.id,
                "sequence": scene.sequence,
                "description": scene.description,
                "duration": scene.duration,
                "video": None
            }

            if video:
                item["video"] = {
                    "id": video.id,
                    "url": video.url,
                    "status": video.status,
                    "model_type": video.model_type
                }

            result.append(item)

        return result

    async def get_novel_videos(self, novel_id: int) -> list[dict]:
        """获取小说下所有视频。

        Args:
            novel_id: 小说 ID

        Returns:
            [
                {
                    "id": 10,
                    "url": "/media/videos/10.mp4",
                    "status": 3,
                    "model_type": 4
                },
                ...
            ]
        """
        videos = await Video.filter(
            scene__chapter__novel_id=novel_id, scene__deleted_at__isnull=True
        ).order_by("-created_at")
        return [
        {
            "id": video.id,
            "url": video.url,
            "status": video.status,
            "model_type": video.model_type
        }
        for video in videos
    ]

    async def merge_chapter_videos(self, chapter_id: int, *, strict: bool = False, team_id=None, user_id=None) -> dict:
        from services.creation_agent.composition import submit_composition
        from services.ai_task_executor import ai_task_executor
        task = await submit_composition(chapter_id, strict=strict, team_id=team_id, user_id=user_id)
        # Preserve the existing synchronous response while the durable worker also
        # owns recovery if this HTTP request is interrupted.
        await ai_task_executor.run(task)
        await task.refresh_from_db()
        if task.status != TaskStatusEnum.completed.value:
            raise HTTPException(409, detail=task.error_message or '合成任务仍在后台执行')
        return task.response_data

    async def _compose_chapter(self, chapter_id: int, *, strict: bool = False) -> dict:
        """合并章节下所有已完成的视频。

        Args:
            chapter_id: 章节 ID

        Returns:
            {
                "chapter_id": 123,
                "merged_url": "/media/videos/merged/chapter_123_merged.mp4",
                "video_count": 5,
                "total_duration": 45.0
            }
        """
        chapter = await Chapter.get(id=chapter_id).select_related("novel")

        # 获取章节所有分镜
        scenes = await Scene.filter(chapter_id=chapter_id).order_by("sequence")

        # 只收集当前已经完成的视频；尚未生成或失败的分镜不阻塞本次下载。
        # scenes 已按 sequence 排序，因此传给合并器的顺序就是最终播放顺序。
        videos_to_merge: list[Video] = []
        total_duration = 0.0
        missing_sequences: list[int] = []

        for scene in scenes:
            metadata = scene.metadata if isinstance(scene.metadata, dict) else {}
            workbench = metadata.get("workbench") if isinstance(metadata.get("workbench"), dict) else {}
            current_video_id = metadata.get("current_video_id") or workbench.get("activeVideoId")
            video = None
            if isinstance(current_video_id, int):
                video = await Video.filter(
                    id=current_video_id,
                    scene_id=scene.id,
                    status=TaskStatusEnum.completed.value,
                ).first()
            if video is None and (not strict or not isinstance(current_video_id, int)):
                video = await Video.filter(
                    scene_id=scene.id,
                    status=TaskStatusEnum.completed.value,
                ).order_by("-id").first()

            if video:
                videos_to_merge.append(video)
                total_duration += scene.duration or 0
            elif strict:
                missing_sequences.append(scene.sequence)

        if strict and missing_sequences:
            labels = "、".join(f"镜头 {sequence}" for sequence in missing_sequences)
            raise HTTPException(
                400,
                detail=localized_message('{p0} 的当前视频尚未全部生成完成，无法合成', p0=f'{labels}'),
            )

        if not videos_to_merge:
            raise HTTPException(
                400,
                detail=localized_message('当前章节还没有已生成的视频，无法合并'),
            )

        # 调用合并服务
        from services.ai_task_executor import current_task_id

        run_id = current_task_id.get()
        try:
            merged_url = await video_merger.merge_videos_from_storage(
                videos_to_merge,
                chapter_id,
                team_id=chapter.novel.team_id,
                **({"output_filename": f"chapter_{chapter_id}_merged_{run_id}.mp4"} if run_id else {}),
            )
        except ValueError as e:
            raise HTTPException(400, detail=str(e))
        except RuntimeError as e:
            raise HTTPException(500, detail=str(e))

        posters = await _ensure_video_posters(merged_url, chapter_id)
        async with creation_write(chapter.novel_id):
            chapter_exists = await Chapter.filter(id=chapter_id).exists()
            if not chapter_exists:
                from services.deleted_media import enqueue_media
                await enqueue_media([merged_url, posters], chapter.novel.team_id)
        if not chapter_exists:
            raise HTTPException(404, localized_message("章节不存在"))
        return {
            "chapter_id": chapter_id,
            "merged_url": merged_url,
            "video_count": len(videos_to_merge),
            "total_duration": round(total_duration, 1),
            **posters,
        }

    async def get_merged_video(self, chapter_id: int) -> dict | None:
        """查询章节是否已有合并好的视频。

        Args:
            chapter_id: 章节 ID

        Returns:
            如果存在返回合并信息，否则返回 None
        """
        from models.media_deletion import MediaDeletion
        from services.creative_deletion import composition_tasks

        for task in await composition_tasks(chapter_id):
            if task.request_params.get("composition_deleted"):
                return None
            if task.status == TaskStatusEnum.completed.value and (task.response_data or {}).get("merged_url"):
                return task.response_data
        merged_dir = os.path.join(settings.MEDIA_PATH, "videos", "merged")
        filename = f"chapter_{chapter_id}_merged.mp4"
        if await MediaDeletion.filter(reference=f"/media/videos/merged/{filename}").exists():
            return None
        file_path = os.path.join(merged_dir, filename)

        if not os.path.exists(file_path):
            return None

        # 获取该章节的视频统计
        scenes = await Scene.filter(chapter_id=chapter_id).order_by("sequence")
        video_count = 0
        total_duration = 0.0

        for scene in scenes:
            video = await Video.filter(
                scene_id=scene.id,
                status=TaskStatusEnum.completed.value
            ).order_by("-id").first()
            if video:
                video_count += 1
                total_duration += scene.duration or 0

        merged_url = f"/media/videos/merged/{filename}"
        posters = await _ensure_video_posters(merged_url, chapter_id)
        return {
            "chapter_id": chapter_id,
            "merged_url": merged_url,
            "video_count": video_count,
            "total_duration": round(total_duration, 1),
            **posters,
        }


video_controller = VideoController()
