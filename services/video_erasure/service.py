"""Upload validation, media persistence, and task lifecycle helpers for AI video erasure."""
from __future__ import annotations

import asyncio
import json
import logging
import math
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import UUID, uuid4

from fastapi import HTTPException, UploadFile
from tortoise.expressions import Q

from auth.deps import AuthContext
from config import settings
from controllers.config import ai_model_config_controller
from models.ai_task import AiTask
from models.config import AiModelConfig
from models.video_erasure import VideoErasureTask
from schemas.video_erasure import (
    ErasureCapabilitiesOut,
    ErasureKind,
    ErasureModelOptionOut,
    ErasureTaskCreateIn,
    ErasureTaskOut,
    ErasureUploadOut,
)
from services.balance import ensure_solvent
from services.billing.pricing import compute_erasure_cost, validate_erasure_pricing
from services.cover_derivatives import local_media_path
from services.deleted_media import enqueue_media
from services.media_processing import run_media_async
from services.model_resolution import resolve_scope_configs
from services.oss import normalize_media_url, oss, resolve_media_url
from services.video.poster import video_poster_reference, video_poster_service
from utils.enums import AiTaskTypeEnum, TaskStatusEnum
from utils.messages import localized_message

logger = logging.getLogger(__name__)


ALLOWED_ERASURE_EXTENSIONS = (".mp4", ".m4v", ".mov", ".webm", ".mkv")
MAX_ERASURE_BYTES = 3 * 1024**3  # 3 GiB (WeNew limit)
MAX_ERASURE_WIDTH = 1920
MAX_ERASURE_HEIGHT = 1080
MAX_ERASURE_REGIONS = 20
_UPLOAD_CHUNK_BYTES = 1024 * 1024


def _finite_number(value) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return float(value)


def _normalize_region(raw: dict, label: str, *, duration_ms: int | None = None) -> dict:
    if not isinstance(raw, dict):
        raise HTTPException(422, localized_message("{p0} 必须是区域对象", p0=label))
    unit = raw.get("unit", "ratio")
    if unit not in {"ratio", "px"}:
        raise HTTPException(422, localized_message("{p0}.unit 仅支持 ratio 或 px", p0=label))
    x = _finite_number(raw.get("x"))
    y = _finite_number(raw.get("y"))
    width = _finite_number(raw.get("width"))
    height = _finite_number(raw.get("height"))
    if x is None or y is None or width is None or height is None or width <= 0 or height <= 0:
        raise HTTPException(422, localized_message("{p0} 的位置与宽高必须为大于 0 的有效数值", p0=label))
    if unit == "ratio":
        if x < 0 or x >= 1 or y < 0 or y >= 1 or x + width > 1.0001 or y + height > 1.0001:
            raise HTTPException(422, localized_message("{p0} 的比例坐标必须位于画面范围内 (0–1)", p0=label))
        x = round(x, 6)
        y = round(y, 6)
        width = round(min(width, max(1.0 - x, 1e-6)), 6)
        height = round(min(height, max(1.0 - y, 1e-6)), 6)
    elif x < 0 or y < 0:
        raise HTTPException(422, localized_message("{p0} 的像素坐标不能为负数", p0=label))

    start_ms = raw.get("start_ms")
    end_ms = raw.get("end_ms")
    if start_ms is not None and (isinstance(start_ms, bool) or not isinstance(start_ms, int) or start_ms < 0):
        raise HTTPException(422, localized_message("{p0}.start_ms 必须为非负整数", p0=label))
    if end_ms is not None:
        if isinstance(end_ms, bool) or not isinstance(end_ms, int) or end_ms <= (start_ms if start_ms is not None else 0):
            raise HTTPException(422, localized_message("{p0}.end_ms 必须大于开始时间", p0=label))
        if duration_ms is not None and end_ms > duration_ms + 50:
            raise HTTPException(422, localized_message("{p0}.end_ms 不能超过视频总时长", p0=label))

    out = {"unit": unit, "x": x, "y": y, "width": width, "height": height}
    if start_ms is not None:
        out["start_ms"] = start_ms
    if end_ms is not None:
        out["end_ms"] = min(end_ms, duration_ms) if (duration_ms is not None and end_ms > duration_ms) else end_ms
    return out


def normalize_erasure_params(
    raw_params: dict | None,
    *,
    duration_seconds: float | None = None,
    max_regions: int = MAX_ERASURE_REGIONS,
) -> dict:
    if raw_params is None:
        return {"mode": "auto"}
    if not isinstance(raw_params, dict):
        raise HTTPException(422, localized_message("params 必须是对象"))
    mode = raw_params.get("mode", "auto")
    if mode not in {"auto", "regions"}:
        raise HTTPException(422, localized_message("处理模式仅支持 auto 或 regions"))
    if mode == "auto" and raw_params.get("regions") is not None:
        raise HTTPException(422, localized_message("全画面自动识别模式下不能指定识别框"))

    duration_ms = math.ceil(duration_seconds * 1000) if duration_seconds and duration_seconds > 0 else None
    out: dict = {"mode": mode}
    for key in ("regions", "force_regions", "protect_regions"):
        items = raw_params.get(key)
        if items is None:
            continue
        if not isinstance(items, list):
            raise HTTPException(422, localized_message("params.{p0} 必须是数组", p0=key))
        if len(items) > max_regions:
            raise HTTPException(422, localized_message("每个选区列表最多支持 {p0} 个框", p0=max_regions))
        normalized = [_normalize_region(item, f"params.{key}[{idx}]", duration_ms=duration_ms) for idx, item in enumerate(items)]
        if normalized:
            out[key] = normalized
    if mode == "regions" and not out.get("regions"):
        raise HTTPException(422, localized_message("指定区域识别模式下至少需要绘制 1 个识别区域"))
    return out


def task_type_for_kind(kind: ErasureKind) -> AiTaskTypeEnum:
    return AiTaskTypeEnum.watermark_removal if kind == "remove_watermark" else AiTaskTypeEnum.subtitle_removal


def _local_media_file(ref: str) -> Path:
    root = Path(settings.MEDIA_PATH).resolve()
    target = (root / ref.removeprefix("/media/")).resolve()
    if not ref.startswith("/media/") or not target.is_relative_to(root):
        raise HTTPException(400, localized_message("无效的媒体文件引用"))
    return target


def _safe_erasure_ref(ref: str) -> None:
    if ref.startswith("/media/video-erasure/") or ref.startswith("uploads/video-erasure/"):
        if ".." not in Path(ref).parts:
            return
    raise HTTPException(400, localized_message("无效的去水印/去字幕媒体引用"))


async def probe_video_file(path: Path) -> tuple[float, int, int]:
    result = await run_media_async(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration:stream=codec_type,width,height,duration",
            "-of",
            "json",
            str(path),
        ],
        check=True,
        capture_output=True,
        text=True,
        timeout=60,
    )
    payload = json.loads(result.stdout or "{}")
    streams = payload.get("streams") or []
    video_stream = next((item for item in streams if item.get("codec_type") == "video"), None)
    if not video_stream:
        raise HTTPException(422, localized_message("上传的文件未检测到有效视频流"))
    width = int(video_stream.get("width") or 0)
    height = int(video_stream.get("height") or 0)
    raw_duration = payload.get("format", {}).get("duration") or video_stream.get("duration")
    try:
        duration = float(raw_duration)
    except (TypeError, ValueError):
        duration = 0.0
    if width <= 0 or height <= 0 or not math.isfinite(duration) or duration <= 0:
        raise HTTPException(422, localized_message("无法读取视频尺寸或时长"))
    return round(duration, 3), width, height


async def store_media_file(path: Path, key: str, content_type: str = "video/mp4") -> str:
    if oss.enabled:
        await oss.put_file(key, path, content_type)
        return key
    dest = Path(settings.MEDIA_PATH).resolve() / key
    dest.parent.mkdir(parents=True, exist_ok=True)
    if path.resolve() != dest:
        await _copy_file(path, dest)
    return f"/media/{key}"


async def _copy_file(src: Path, dest: Path) -> None:
    import asyncio
    import shutil
    await asyncio.to_thread(shutil.copyfile, src, dest)


async def try_extract_erasure_poster(video_path: Path, media_ref: str, tag: str | int = "erasure") -> None:
    """Best-effort WebP poster + thumbnail generation so list views never preload .mp4 streams."""
    try:
        await video_poster_service.extract_file_and_store(video_path, media_ref, tag)
    except Exception as exc:
        logger.debug("Skipped erasure poster extraction for %s: %s", media_ref, exc)


def resolve_erasure_poster_pair(media_ref: str | None) -> tuple[str | None, str | None]:
    if not media_ref:
        return None, None
    stored = normalize_media_url(media_ref) or media_ref
    prev_ref = video_poster_reference(stored, "preview")
    thumb_ref = video_poster_reference(stored, "thumbnail")
    if not prev_ref or not thumb_ref:
        return None, None
    if not oss.enabled and thumb_ref.startswith("/media/"):
        media_root = Path(settings.MEDIA_PATH)
        thumb_path = local_media_path(media_root, thumb_ref)
        if thumb_path is None or not thumb_path.is_file():
            return None, None
        prev_path = local_media_path(media_root, prev_ref)
        prev_url = resolve_media_url(prev_ref) if (prev_path and prev_path.is_file()) else resolve_media_url(thumb_ref)
        return prev_url, resolve_media_url(thumb_ref)
    return resolve_media_url(prev_ref), resolve_media_url(thumb_ref)


async def ensure_local_erasure_posters(row: VideoErasureTask) -> None:
    """Lazily backfill missing local WebP posters once for historical erasure tasks."""
    if oss.enabled:
        return
    media_root = Path(settings.MEDIA_PATH)
    for ref in (row.result_media_ref, row.source_media_ref):
        if not ref or not ref.startswith("/media/"):
            continue
        stored = normalize_media_url(ref) or ref
        thumb_ref = video_poster_reference(stored, "thumbnail")
        if not thumb_ref:
            continue
        thumb_path = local_media_path(media_root, thumb_ref)
        if thumb_path is not None and thumb_path.is_file():
            continue
        video_path = local_media_path(media_root, ref)
        if video_path is not None and video_path.is_file():
            await try_extract_erasure_poster(video_path, ref, str(row.id))


async def upload_source_video(file: UploadFile, ctx: AuthContext) -> ErasureUploadOut:
    filename = Path(file.filename or "video.mp4").name
    suffix = Path(filename).suffix.lower()
    if suffix not in ALLOWED_ERASURE_EXTENSIONS:
        raise HTTPException(
            422,
            localized_message("仅支持 MP4、M4V、MOV、WebM 或 MKV 视频文件"),
        )
    total = 0
    with NamedTemporaryFile(prefix="erasure-up-", suffix=suffix, delete=False) as tmp:
        tmp_path = Path(tmp.name)
    try:
        with tmp_path.open("wb") as handle:
            while chunk := await file.read(_UPLOAD_CHUNK_BYTES):
                total += len(chunk)
                if total > MAX_ERASURE_BYTES:
                    raise HTTPException(413, localized_message("视频文件不能超过 3 GB"))
                handle.write(chunk)
        if total <= 0:
            raise HTTPException(422, localized_message("上传的视频文件为空"))
        duration, width, height = await probe_video_file(tmp_path)
        key = f"{'uploads/' if oss.enabled else ''}video-erasure/sources/{ctx.team_id or 0}/{uuid4().hex}{suffix}"
        ref = await store_media_file(tmp_path, key, file.content_type or "video/mp4")
        await try_extract_erasure_poster(tmp_path, ref, "upload")
    finally:
        tmp_path.unlink(missing_ok=True)
    poster_url, poster_thumbnail_url = resolve_erasure_poster_pair(ref)
    return ErasureUploadOut(
        source_media_ref=ref,
        source_url=resolve_media_url(ref) or ref,
        source_filename=filename,
        size_bytes=total,
        duration_seconds=duration,
        width=width,
        height=height,
        poster_url=poster_url,
        poster_thumbnail_url=poster_thumbnail_url,
    )


async def list_erasure_models(kind: ErasureKind, team_id: int | None) -> list[AiModelConfig]:
    task_type = task_type_for_kind(kind).value
    configs = await resolve_scope_configs(task_type, team_id=team_id)
    valid: list[AiModelConfig] = []
    for cfg in configs:
        try:
            validate_erasure_pricing(cfg.pricing, expected_type=kind)
        except ValueError:
            continue
        valid.append(cfg)
    return valid


async def get_capabilities(kind: ErasureKind, ctx: AuthContext) -> ErasureCapabilitiesOut:
    configs = await list_erasure_models(kind, ctx.team_id)
    models = []
    for cfg in configs:
        pricing = cfg.pricing or {}
        models.append(
            ErasureModelOptionOut(
                id=cfg.id,
                name=cfg.name,
                model=cfg.model,
                api_protocol=cfg.api_protocol,
                price_per_second=float(pricing.get("price_per_second", 0)),
                discount=float(pricing.get("discount", 1) or 1),
                discount_description=pricing.get("discount_description"),
                concurrency=cfg.concurrency,
                group_id=cfg.group_id,
                group_key=cfg.group_key,
                group_name=cfg.group_name,
                group_multiplier=cfg.group_multiplier,
                group_description=cfg.group_description,
                is_default=bool(cfg.is_default),
            )
        )
    return ErasureCapabilitiesOut(
        kind=kind,
        extensions=[ext.lstrip(".") for ext in ALLOWED_ERASURE_EXTENSIONS],
        max_bytes=MAX_ERASURE_BYTES,
        max_width=MAX_ERASURE_WIDTH,
        max_height=MAX_ERASURE_HEIGHT,
        models=models,
    )


async def create_erasure_task(payload: ErasureTaskCreateIn, ctx: AuthContext) -> tuple[VideoErasureTask, AiTask]:
    _safe_erasure_ref(payload.source_media_ref)
    if payload.source_media_ref.startswith("/media/") and not _local_media_file(payload.source_media_ref).is_file():
        raise HTTPException(404, localized_message("上传的原视频不存在或已被清理，请重新上传"))
    task_type = task_type_for_kind(payload.kind)
    config = await ai_model_config_controller.get_active(
        task_type.value,
        payload.model_config_id,
        team_id=ctx.team_id,
    )
    try:
        validate_erasure_pricing(config.pricing, expected_type=payload.kind)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    if config.scope != "team":
        await ensure_solvent(ctx.team_id, ctx.user.id if ctx.user else None)
    estimated_cost = compute_erasure_cost(
        payload.duration_seconds,
        config.pricing,
        expected_type=payload.kind,
    )
    normalized_params = normalize_erasure_params(
        payload.params.model_dump(exclude_none=True) if payload.params is not None else None,
        duration_seconds=payload.duration_seconds,
    )
    erasure_id = uuid4()
    request_params = {
        "erasure_id": str(erasure_id),
        "kind": payload.kind,
        "model_config_id": config.id,
        "team_id": ctx.team_id,
        "user_id": ctx.user.id if ctx.user else None,
        "duration_seconds": payload.duration_seconds,
        "params": normalized_params,
    }
    ai_task = await AiTask.create(
        id=uuid4(),
        task_type=task_type.value,
        status=TaskStatusEnum.queued.value,
        stage="queued",
        progress=0,
        request_params=request_params,
    )
    erasure = await VideoErasureTask.create(
        id=erasure_id,
        kind=payload.kind,
        status=TaskStatusEnum.queued.value,
        stage="queued",
        progress=0,
        source_filename=payload.source_filename,
        source_media_ref=payload.source_media_ref,
        source_size_bytes=payload.size_bytes,
        source_duration_seconds=payload.duration_seconds,
        source_width=payload.width,
        source_height=payload.height,
        model_config_id=config.id,
        model_name=config.name,
        ai_task_id=ai_task.id,
        estimated_cost=estimated_cost,
        pricing_snapshot=config.pricing,
        params=normalized_params,
        team_id=ctx.team_id,
        user_id=ctx.user.id if ctx.user else None,
    )
    return erasure, ai_task


def _scope_filter(ctx: AuthContext):
    if ctx.user is None:
        return Q()
    if ctx.is_super_admin and ctx.team_id is None:
        return Q()
    if ctx.team_id is not None:
        return Q(team_id=ctx.team_id)
    return Q(user_id=ctx.user.id)


async def get_erasure_task(task_id: UUID, ctx: AuthContext) -> VideoErasureTask:
    row = await VideoErasureTask.get_or_none(id=task_id)
    if row is None:
        raise HTTPException(404, localized_message("任务不存在"))
    if ctx.user is not None:
        if ctx.team_id is not None and row.team_id != ctx.team_id:
            raise HTTPException(403, localized_message("无权访问该任务"))
        if ctx.team_id is None and not ctx.is_super_admin and row.user_id != ctx.user.id:
            raise HTTPException(403, localized_message("无权访问该任务"))
    await ensure_local_erasure_posters(row)
    return row


async def list_erasure_tasks(
    kind: ErasureKind | None,
    ctx: AuthContext,
    *,
    page: int = 1,
    page_size: int = 20,
) -> dict:
    page = max(1, page)
    page_size = max(1, min(100, page_size))
    query = VideoErasureTask.filter(_scope_filter(ctx))
    if kind is not None:
        query = query.filter(kind=kind)
    total = await query.count()
    rows = await query.order_by("-created_at", "-id").offset((page - 1) * page_size).limit(page_size)
    if rows:
        await asyncio.gather(*(ensure_local_erasure_posters(r) for r in rows))
    return {
        "items": [describe_erasure_task(row) for row in rows],
        "pagination": {
            "total": total,
            "page": page,
            "page_size": page_size,
            "pages": (total + page_size - 1) // page_size,
        },
    }


async def delete_erasure_task(task_id: UUID, ctx: AuthContext) -> None:
    row = await get_erasure_task(task_id, ctx)
    if row.status in {TaskStatusEnum.pending.value, TaskStatusEnum.queued.value, TaskStatusEnum.running.value}:
        raise HTTPException(409, localized_message("进行中的任务不可删除"))
    refs: list[str] = []
    for media_ref in (row.source_media_ref, row.result_media_ref):
        if not media_ref:
            continue
        refs.append(media_ref)
        stored = normalize_media_url(media_ref) or media_ref
        for kind in ("thumbnail", "preview"):
            poster_ref = video_poster_reference(stored, kind)
            if poster_ref:
                refs.append(poster_ref)
    if refs:
        await enqueue_media(refs, row.team_id)
    await row.delete()


_LEGACY_VENDOR_NAME_PATTERNS = ("wenew", "http://", "https://")


def _public_erasure_model_name(raw_name: str | None, kind: str) -> str | None:
    if not raw_name:
        return None
    cleaned = raw_name.strip()
    if not cleaned:
        return None
    lower = cleaned.lower()
    if any(token in lower for token in _LEGACY_VENDOR_NAME_PATTERNS):
        return "AI 视频去水印" if kind == "remove_watermark" else "AI 视频去字幕"
    return cleaned


def describe_erasure_task(row: VideoErasureTask) -> ErasureTaskOut:
    pricing = row.pricing_snapshot or {}
    src_poster_url, src_poster_thumb = resolve_erasure_poster_pair(row.source_media_ref)
    res_poster_url, res_poster_thumb = resolve_erasure_poster_pair(row.result_media_ref)
    return ErasureTaskOut(
        id=str(row.id),
        kind=row.kind,
        status=row.status,
        stage=row.stage,
        progress=row.progress,
        source_filename=row.source_filename,
        source_media_ref=row.source_media_ref,
        source_url=resolve_media_url(row.source_media_ref) or row.source_media_ref,
        source_size_bytes=row.source_size_bytes,
        source_duration_seconds=row.source_duration_seconds,
        source_width=row.source_width,
        source_height=row.source_height,
        result_media_ref=row.result_media_ref,
        result_url=(resolve_media_url(row.result_media_ref) or row.result_media_ref) if row.result_media_ref else None,
        result_size_bytes=row.result_size_bytes,
        poster_url=res_poster_url or src_poster_url,
        poster_thumbnail_url=res_poster_thumb or src_poster_thumb,
        source_poster_url=src_poster_url,
        source_poster_thumbnail_url=src_poster_thumb,
        model_config_id=row.model_config_id,
        model_name=_public_erasure_model_name(row.model_name, row.kind),
        estimated_cost=float(row.estimated_cost or 0),
        actual_cost=float(row.actual_cost) if row.actual_cost is not None else None,
        price_per_second=float(pricing["price_per_second"]) if "price_per_second" in pricing else None,
        discount=float(pricing["discount"]) if pricing.get("discount") is not None else None,
        params=row.params or {"mode": "auto"},
        error_message=row.error_message,
        created_at=row.created_at,
        updated_at=row.updated_at,
        finished_at=row.finished_at,
    )
