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

from decimal import Decimal

from auth.deps import AuthContext
from config import settings
from controllers.config import ai_model_config_controller
from models.ai_task import AiTask
from models.config import AiModelConfig
from models.video_erasure import VideoErasureTask
from prompts.seed_audio import build_seed_audio_enhancement_script
from schemas.video_erasure import (
    AudioDraftPatchIn,
    AudioTaskStartIn,
    ErasureCapabilitiesOut,
    ErasureKind,
    ErasureModelOptionOut,
    ErasurePriceTierOut,
    ErasureTaskCreateIn,
    ErasureTaskOut,
    ErasureUploadOut,
)
from services.balance import ensure_solvent
from services.billing.platform import is_platform_model
from services.billing.pricing import (
    compute_erasure_cost,
    compute_seed_audio_cost,
    validate_erasure_pricing,
    validate_seed_audio_pricing,
)
from services.cover_derivatives import local_media_path
from services.deleted_media import enqueue_media
from services.language import configured_language
from services.media_processing import run_media_async
from services.model_resolution import resolve_scope_configs
from services.oss import normalize_media_url, oss, resolve_media_url
from services.seed_audio.constants import (
    AUDIO_OUTPUT_FORMATS,
    SAMPLE_RATES,
    SEED_AUDIO_MAX_PIXELS,
    SEED_AUDIO_MAX_VIDEO_BYTES,
    SEED_AUDIO_MAX_VIDEO_SECONDS,
    SEED_AUDIO_MIN_PIXELS,
    SEED_AUDIO_MIN_VIDEO_SECONDS,
)
from services.video.poster import video_poster_reference, video_poster_service
from services.video_enhancement.contract import (
    EnhancementOptions,
    EnhancementPricing,
    MediaProbe,
    RESOLUTION_SHORT_SIDE,
    enhancement_cost,
    require_upscale,
    validate_source,
)
from utils.enums import AiTaskTypeEnum, TaskStatusEnum
from utils.messages import localized_message

logger = logging.getLogger(__name__)


ALLOWED_ERASURE_EXTENSIONS = (".mp4", ".m4v", ".mov", ".webm", ".mkv")
MAX_ERASURE_BYTES = 3 * 1024**3  # 3 GiB (WeNew limit)
MAX_VIDEO_EDIT_UPLOAD_BYTES = 5 * 1024**3  # 5 GiB (supports long episode video enhancement)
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
    mapping = {
        "remove_watermark": AiTaskTypeEnum.watermark_removal,
        "remove_subtitles": AiTaskTypeEnum.subtitle_removal,
        "enhance_video": AiTaskTypeEnum.video_enhancement,
        "enhance_audio": AiTaskTypeEnum.audio_enhancement,
    }
    return mapping[kind]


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


def _parse_frame_rate(raw: str | None) -> float | None:
    if not raw or not isinstance(raw, str):
        return None
    clean = raw.strip()
    if "/" in clean:
        num_s, den_s = clean.split("/", 1)
        try:
            num, den = float(num_s), float(den_s)
            if den > 0 and num > 0 and math.isfinite(num / den):
                return round(num / den, 3)
        except ValueError:
            return None
        return None
    try:
        val = float(clean)
        return round(val, 3) if val > 0 and math.isfinite(val) else None
    except ValueError:
        return None


async def probe_video_fps_safe(path: Path, default_fps: float = 30.0) -> float:
    try:
        result = await run_media_async(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_entries",
                "stream=avg_frame_rate,r_frame_rate",
                "-of",
                "json",
                str(path),
            ],
            check=True,
            capture_output=True,
            text=True,
            timeout=15,
        )
        payload = json.loads(result.stdout or "{}")
        stream = (payload.get("streams") or [{}])[0]
        fps = _parse_frame_rate(stream.get("avg_frame_rate")) or _parse_frame_rate(stream.get("r_frame_rate"))
        if fps and 1.0 <= fps <= 240.0:
            return fps
    except Exception:
        pass
    return default_fps


async def prefer_local_media_storage(
    team_id: int | None,
    *,
    task_types: tuple[int, ...] = (),
) -> bool:
    """Return True when local disk (`MEDIA_PATH`) should store uploaded/staged media.

    Local disk is always used when OSS is disabled; when cloud storage is explicitly enabled
    in system settings (`studio_direct_enabled`), media is stored directly in OSS/S3.
    """
    if not oss.enabled:
        return True
    if getattr(oss, "studio_direct_enabled", False) is True:
        return False
    if not task_types:
        return False
    from services.oss import should_keep_cat_media_local
    from utils.image_protocol import is_cat_media_model

    for task_type in task_types:
        configs = await resolve_scope_configs(task_type, team_id=team_id)
        if any(is_cat_media_model(cfg) or is_platform_model(cfg) for cfg in configs):
            return should_keep_cat_media_local(True)
    return False


async def store_media_file(
    path: Path,
    key: str,
    content_type: str = "video/mp4",
    *,
    keep_local: bool = False,
) -> str:
    clean_key = key.strip().lstrip("/")
    if clean_key.startswith("media/"):
        clean_key = clean_key.removeprefix("media/")
    if oss.enabled and not keep_local:
        oss_key = clean_key if clean_key.startswith("uploads/") else f"uploads/{clean_key}"
        await oss.put_file(oss_key, path, content_type)
        return oss_key
    local_rel = clean_key.removeprefix("uploads/")
    root = Path(settings.MEDIA_PATH).resolve()
    dest = (root / local_rel).resolve()
    if not dest.is_relative_to(root):
        raise ValueError("Invalid local media storage path")
    dest.parent.mkdir(parents=True, exist_ok=True)
    if path.resolve() != dest:
        await _copy_file(path, dest)
    return f"/media/{local_rel}"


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
    stored = (media_ref if media_ref.startswith("/media/") else (normalize_media_url(media_ref) or media_ref))
    prev_ref = video_poster_reference(stored, "preview")
    thumb_ref = video_poster_reference(stored, "thumbnail")
    if not prev_ref or not thumb_ref:
        return None, None
    if thumb_ref.startswith("/media/"):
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
    media_root = Path(settings.MEDIA_PATH)
    for ref in (row.result_media_ref, row.source_media_ref):
        if not ref or not ref.startswith("/media/"):
            continue
        thumb_ref = video_poster_reference(ref, "thumbnail")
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
                if total > MAX_VIDEO_EDIT_UPLOAD_BYTES:
                    raise HTTPException(413, localized_message("视频文件不能超过 5 GB"))
                handle.write(chunk)
        if total <= 0:
            raise HTTPException(422, localized_message("上传的视频文件为空"))
        duration, width, height = await probe_video_file(tmp_path)
        fps = await probe_video_fps_safe(tmp_path)
        keep_local = await prefer_local_media_storage(
            ctx.team_id,
            task_types=(
                AiTaskTypeEnum.watermark_removal.value,
                AiTaskTypeEnum.subtitle_removal.value,
                AiTaskTypeEnum.video_enhancement.value,
                AiTaskTypeEnum.audio_enhancement.value,
            ),
        )
        key = f"video-erasure/sources/{ctx.team_id or 0}/{uuid4().hex}{suffix}"
        ref = await store_media_file(tmp_path, key, file.content_type or "video/mp4", keep_local=keep_local)
        await try_extract_erasure_poster(tmp_path, ref, "upload")
    finally:
        tmp_path.unlink(missing_ok=True)
    poster_url, poster_thumbnail_url = resolve_erasure_poster_pair(ref)
    lang = await configured_language()
    return ErasureUploadOut(
        source_media_ref=ref,
        source_url=resolve_media_url(ref) or ref,
        source_filename=filename,
        size_bytes=total,
        duration_seconds=duration,
        width=width,
        height=height,
        fps=fps,
        poster_url=poster_url,
        poster_thumbnail_url=poster_thumbnail_url,
        default_audio_prompt=build_seed_audio_enhancement_script("", duration_seconds=duration, language=lang),
    )


async def list_erasure_models(kind: ErasureKind, team_id: int | None) -> list[AiModelConfig]:
    task_type = task_type_for_kind(kind).value
    if kind == "enhance_video":
        configs = await resolve_scope_configs(
            task_type,
            team_id=team_id,
            capability_filter=lambda row: row.api_protocol == "novelvids"
            or (row.api_protocol == "volcengine_mediakit" and row.model == "enhance-video-generative"),
        )
        valid_video: list[AiModelConfig] = []
        for cfg in configs:
            try:
                EnhancementOptions.model_validate(cfg.processing_options or {})
                EnhancementPricing.model_validate(cfg.pricing or {})
            except Exception:
                continue
            valid_video.append(cfg)
        return valid_video
    if kind == "enhance_audio":
        configs = await resolve_scope_configs(task_type, team_id=team_id)
        valid_audio: list[AiModelConfig] = []
        for cfg in configs:
            if cfg.api_protocol not in {"novelvids", "volcengine_ark", "volcengine_seed_audio"}:
                continue
            try:
                validate_seed_audio_pricing(cfg.pricing, expected_type="audio_enhancement")
            except ValueError:
                continue
            valid_audio.append(cfg)
        return valid_audio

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
    models: list[ErasureModelOptionOut] = []
    if kind == "enhance_video":
        max_upload_bytes = MAX_VIDEO_EDIT_UPLOAD_BYTES
        max_long_side = 1920
        for cfg in configs:
            options = EnhancementOptions.model_validate(cfg.processing_options or {})
            pricing = EnhancementPricing.model_validate(cfg.pricing or {})
            max_upload_bytes = max(max_upload_bytes, int(options.local_upload_max_bytes))
            max_long_side = max(max_long_side, int(options.input_long_side_max))
            tiers = sorted(pricing.tiers, key=lambda t: (t.short_side_max, t.fps_max))
            default_ppm = float(tiers[0].price) if tiers else 0.0
            models.append(
                ErasureModelOptionOut(
                    id=cfg.id,
                    name=cfg.name,
                    model=cfg.model,
                    api_protocol=cfg.api_protocol,
                    price_per_second=round(default_ppm / 60.0, 6),
                    price_per_minute=default_ppm,
                    billing_unit="minute",
                    discount=float(pricing.discount),
                    discount_description=pricing.discount_description,
                    concurrency=cfg.concurrency,
                    group_id=cfg.group_id,
                    group_key=cfg.group_key,
                    group_name=cfg.group_name,
                    group_multiplier=cfg.group_multiplier,
                    group_description=cfg.group_description,
                    is_default=bool(cfg.is_default),
                    sort_order=cfg.sort_order,
                    popularity_tag=cfg.popularity_tag,
                    output_resolutions=list(options.output_resolutions),
                    input_short_side_min=options.input_short_side_min,
                    input_short_side_max=options.input_short_side_max,
                    input_long_side_max=options.input_long_side_max,
                    input_fps_min=float(options.input_fps_min),
                    input_fps_max=float(options.input_fps_max),
                    max_duration_seconds=float(options.max_duration_seconds) if options.max_duration_seconds else None,
                    price_tiers=[
                        ErasurePriceTierOut(
                            short_side_max=t.short_side_max,
                            fps_max=float(t.fps_max),
                            price_per_minute=float(t.price),
                        )
                        for t in tiers
                    ],
                )
            )
        return ErasureCapabilitiesOut(
            kind=kind,
            extensions=[ext.lstrip(".") for ext in ALLOWED_ERASURE_EXTENSIONS],
            max_bytes=max_upload_bytes,
            max_width=max_long_side,
            max_height=max_long_side,
            models=models,
        )

    if kind == "enhance_audio":
        lang = await configured_language()
        for cfg in configs:
            pricing = validate_seed_audio_pricing(cfg.pricing, expected_type="audio_enhancement")
            ppm = float(pricing["price_per_minute"])
            discount = float(pricing.get("discount", 1) or 1)
            models.append(
                ErasureModelOptionOut(
                    id=cfg.id,
                    name=cfg.name,
                    model=cfg.model,
                    api_protocol=cfg.api_protocol,
                    price_per_second=round(ppm / 60.0, 6),
                    price_per_minute=ppm,
                    billing_unit="minute",
                    discount=discount,
                    discount_description=pricing.get("discount_description"),
                    concurrency=cfg.concurrency,
                    group_id=cfg.group_id,
                    group_key=cfg.group_key,
                    group_name=cfg.group_name,
                    group_multiplier=cfg.group_multiplier,
                    group_description=cfg.group_description,
                    is_default=bool(cfg.is_default),
                    sort_order=cfg.sort_order,
                    popularity_tag=cfg.popularity_tag,
                    max_duration_seconds=SEED_AUDIO_MAX_VIDEO_SECONDS,
                )
            )
        return ErasureCapabilitiesOut(
            kind=kind,
            extensions=[ext.lstrip(".") for ext in ALLOWED_ERASURE_EXTENSIONS],
            max_bytes=MAX_ERASURE_BYTES,
            max_width=3840,
            max_height=3840,
            min_duration_seconds=SEED_AUDIO_MIN_VIDEO_SECONDS,
            max_duration_seconds=SEED_AUDIO_MAX_VIDEO_SECONDS,
            min_pixels=SEED_AUDIO_MIN_PIXELS,
            max_pixels=SEED_AUDIO_MAX_PIXELS,
            default_prompt=build_seed_audio_enhancement_script("", language=lang),
            output_formats=list(AUDIO_OUTPUT_FORMATS),
            sample_rates=list(SAMPLE_RATES),
            models=models,
        )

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
                sort_order=cfg.sort_order,
                popularity_tag=cfg.popularity_tag,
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


async def _resolve_lineage_params(parent_task_id: str | None, ctx: AuthContext) -> dict[str, str]:
    if not parent_task_id:
        return {}
    try:
        parent_uuid = UUID(str(parent_task_id).strip())
    except ValueError:
        raise HTTPException(422, localized_message("无效的父版本任务 ID")) from None
    parent = await get_erasure_task(parent_uuid, ctx)
    parent_params = parent.params if isinstance(parent.params, dict) else {}
    root_id = str(parent_params.get("root_task_id") or parent.id)
    return {
        "parent_task_id": str(parent.id),
        "root_task_id": root_id,
    }


async def create_erasure_task(payload: ErasureTaskCreateIn, ctx: AuthContext) -> tuple[VideoErasureTask, AiTask | None]:
    _safe_erasure_ref(payload.source_media_ref)
    if payload.source_media_ref.startswith("/media/") and not _local_media_file(payload.source_media_ref).is_file():
        raise HTTPException(404, localized_message("上传的原视频不存在或已被清理，请重新上传"))
    task_type = task_type_for_kind(payload.kind)
    config = await ai_model_config_controller.get_active(
        task_type.value,
        payload.model_config_id,
        team_id=ctx.team_id,
    )
    raw_params = payload.params.model_dump(exclude_none=True) if payload.params is not None else {}
    lineage = await _resolve_lineage_params(raw_params.pop("parent_task_id", None), ctx)
    is_audio_draft = payload.kind == "enhance_audio" and not payload.start_immediately

    erasure_id = uuid4()
    extra_request_params: dict = {}

    if payload.kind == "enhance_video":
        if config.api_protocol not in {"novelvids", "volcengine_mediakit"} or (
            config.api_protocol == "volcengine_mediakit" and config.model != "enhance-video-generative"
        ):
            raise HTTPException(400, localized_message("所选模型不支持 MediaKit 视频画质增强"))
        try:
            options = EnhancementOptions.model_validate(config.processing_options or {})
            EnhancementPricing.model_validate(config.pricing or {})
        except Exception as exc:
            raise HTTPException(400, str(exc)) from None
        resolution = str(raw_params.get("resolution") or (options.output_resolutions[0] if options.output_resolutions else "1080p")).lower()
        if resolution not in options.output_resolutions or resolution not in RESOLUTION_SHORT_SIDE:
            raise HTTPException(422, localized_message("增强服务未启用所选清晰度"))
        fps_val = float(raw_params.get("source_fps") or 30.0)
        probe = MediaProbe(
            duration=Decimal(str(payload.duration_seconds)),
            width=payload.width,
            height=payload.height,
            fps=Decimal(str(fps_val)),
            size=payload.size_bytes,
        )
        try:
            require_upscale(probe, RESOLUTION_SHORT_SIDE[resolution])
            validate_source(probe, options)
            estimated_cost = enhancement_cost(
                probe.duration,
                RESOLUTION_SHORT_SIDE[resolution],
                probe.fps,
                config.pricing,
            )
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        should_reserve = is_platform_model(config) or config.scope != "team"
        if should_reserve:
            await ensure_solvent(ctx.team_id, ctx.user.id if ctx.user else None, reserve=estimated_cost)
        normalized_params = {
            "resolution": resolution,
            "source_fps": round(fps_val, 3),
            **lineage,
        }
        snapshot = {
            name: getattr(config, name)
            for name in (
                "id",
                "name",
                "model",
                "base_url",
                "api_protocol",
                "scope",
                "team_id",
                "processing_options",
                "pricing",
                "concurrency",
            )
        }
        snapshot["processing_options"] = options.model_dump(mode="json")
        extra_request_params["config_snapshot"] = snapshot

    elif payload.kind == "enhance_audio":
        if config.api_protocol not in {"novelvids", "volcengine_ark", "volcengine_seed_audio"}:
            raise HTTPException(400, localized_message("所选模型不支持 SeedAudio-1.5 音频增强"))
        try:
            validate_seed_audio_pricing(config.pricing, expected_type="audio_enhancement")
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
        if payload.duration_seconds > SEED_AUDIO_MAX_VIDEO_SECONDS + 0.4:
            raise HTTPException(
                422,
                localized_message(
                    "SeedAudio-1.5 单条视频时长上限为 360 秒（6 分钟），当前为 {p0} 秒",
                    p0=round(payload.duration_seconds, 1),
                ),
            )
        lang = await configured_language()
        raw_prompt_value = str(raw_params.get("prompt") or "").strip()
        if is_audio_draft:
            prompt_text = raw_prompt_value
        else:
            prompt_text = raw_prompt_value or build_seed_audio_enhancement_script(
                "",
                duration_seconds=payload.duration_seconds,
                language=lang,
            )
        output_format = str(raw_params.get("output_format") or "wav").lower()
        if output_format not in AUDIO_OUTPUT_FORMATS:
            raise HTTPException(422, localized_message("不支持的音频输出格式"))
        sample_rate = int(raw_params.get("sample_rate") or 44100)
        if sample_rate not in SAMPLE_RATES:
            raise HTTPException(422, localized_message("不支持的音频采样率"))
        loudness_rate = int(raw_params.get("loudness_rate") or 0)
        pitch_rate = int(raw_params.get("pitch_rate") or 0)
        estimated_cost = compute_seed_audio_cost(
            payload.duration_seconds,
            config.pricing,
            expected_type="audio_enhancement",
        )
        should_reserve = (not is_audio_draft) and (is_platform_model(config) or config.scope != "team")
        if should_reserve:
            await ensure_solvent(ctx.team_id, ctx.user.id if ctx.user else None, reserve=estimated_cost)
        normalized_params = {
            "prompt": prompt_text,
            "output_format": output_format,
            "sample_rate": sample_rate,
            "loudness_rate": loudness_rate,
            "pitch_rate": pitch_rate,
            **({"intent_preset": raw_params["intent_preset"]} if raw_params.get("intent_preset") else {}),
            **({"initial_wish": str(raw_params["initial_wish"]).strip()} if str(raw_params.get("initial_wish") or "").strip() else {}),
            **({"chapter_id": int(raw_params["chapter_id"])} if raw_params.get("chapter_id") else {}),
            **({"agent_model_config_id": int(raw_params["agent_model_config_id"])} if raw_params.get("agent_model_config_id") else {}),
            **lineage,
        }

    else:
        if payload.size_bytes > MAX_ERASURE_BYTES:
            raise HTTPException(413, localized_message("去水印/去字幕单视频不能超过 3 GB"))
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
        erasure_only = {k: v for k, v in raw_params.items() if k in {"mode", "regions", "force_regions", "protect_regions"}}
        normalized_params = {
            **normalize_erasure_params(
                erasure_only if erasure_only else None,
                duration_seconds=payload.duration_seconds,
            ),
            **lineage,
        }

    if is_audio_draft:
        erasure = await VideoErasureTask.create(
            id=erasure_id,
            kind=payload.kind,
            status=TaskStatusEnum.pending.value,
            stage="draft",
            progress=0,
            source_filename=payload.source_filename,
            source_media_ref=payload.source_media_ref,
            source_size_bytes=payload.size_bytes,
            source_duration_seconds=payload.duration_seconds,
            source_width=payload.width,
            source_height=payload.height,
            model_config_id=config.id,
            model_name=config.name,
            ai_task_id=None,
            estimated_cost=estimated_cost,
            pricing_snapshot=config.pricing,
            params=normalized_params,
            team_id=ctx.team_id,
            user_id=ctx.user.id if ctx.user else None,
        )
        return erasure, None

    request_params = {
        "erasure_id": str(erasure_id),
        "kind": payload.kind,
        "model_config_id": config.id,
        "team_id": ctx.team_id,
        "user_id": ctx.user.id if ctx.user else None,
        "duration_seconds": payload.duration_seconds,
        "params": normalized_params,
        **extra_request_params,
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


async def update_audio_task_draft(
    task_id: UUID,
    body: AudioDraftPatchIn,
    ctx: AuthContext,
) -> VideoErasureTask:
    row = await get_erasure_task(task_id, ctx)
    if row.kind != "enhance_audio":
        raise HTTPException(400, localized_message("仅音频增强任务支持声音提示词草稿编辑"))
    if row.stage != "draft":
        raise HTTPException(409, localized_message("该版本已开始处理，修改提示词后请直接生成新版本"))

    params = dict(row.params or {})
    if body.prompt is not None:
        params["prompt"] = body.prompt.strip()
    if body.output_format is not None:
        if body.output_format not in AUDIO_OUTPUT_FORMATS:
            raise HTTPException(422, localized_message("不支持的音频输出格式"))
        params["output_format"] = body.output_format
    if body.sample_rate is not None:
        if body.sample_rate not in SAMPLE_RATES:
            raise HTTPException(422, localized_message("不支持的音频采样率"))
        params["sample_rate"] = int(body.sample_rate)
    if body.intent_preset is not None:
        params["intent_preset"] = body.intent_preset
    if body.agent_model_config_id is not None:
        params["agent_model_config_id"] = int(body.agent_model_config_id)

    update_fields = ["params", "updated_at"]
    if body.model_config_id is not None and body.model_config_id != row.model_config_id:
        config = await ai_model_config_controller.get_active(
            AiTaskTypeEnum.audio_enhancement.value,
            body.model_config_id,
            team_id=ctx.team_id,
        )
        validate_seed_audio_pricing(config.pricing, expected_type="audio_enhancement")
        row.model_config_id = config.id
        row.model_name = config.name
        row.pricing_snapshot = config.pricing
        row.estimated_cost = compute_seed_audio_cost(
            row.source_duration_seconds,
            config.pricing,
            expected_type="audio_enhancement",
        )
        update_fields.extend(["model_config_id", "model_name", "pricing_snapshot", "estimated_cost"])

    row.params = params
    await row.save(update_fields=update_fields)
    return row


async def start_audio_enhancement_task(
    task_id: UUID,
    body: AudioTaskStartIn,
    ctx: AuthContext,
) -> tuple[VideoErasureTask, AiTask]:
    row = await get_erasure_task(task_id, ctx)
    if row.kind != "enhance_audio":
        raise HTTPException(400, localized_message("仅音频增强任务支持确认提示词启动"))
    if row.source_media_ref.startswith("/media/") and not _local_media_file(row.source_media_ref).is_file():
        raise HTTPException(404, localized_message("原视频文件不存在或已被清理，请重新上传"))

    stored_params = dict(row.params or {})
    prompt_text = (body.prompt if body.prompt is not None else str(stored_params.get("prompt") or "")).strip()
    if not prompt_text:
        raise HTTPException(422, localized_message("请先由右侧创作助手生成或手动填写具体的声音增强提示词"))

    output_format = str(body.output_format or stored_params.get("output_format") or "wav").lower()
    if output_format not in AUDIO_OUTPUT_FORMATS:
        raise HTTPException(422, localized_message("不支持的音频输出格式"))
    sample_rate = int(body.sample_rate or stored_params.get("sample_rate") or 48000)
    if sample_rate not in SAMPLE_RATES:
        raise HTTPException(422, localized_message("不支持的音频采样率"))

    target_model_id = body.model_config_id or row.model_config_id
    config = await ai_model_config_controller.get_active(
        AiTaskTypeEnum.audio_enhancement.value,
        target_model_id,
        team_id=ctx.team_id,
    )
    if config.api_protocol not in {"novelvids", "volcengine_ark", "volcengine_seed_audio"}:
        raise HTTPException(400, localized_message("所选模型不支持 SeedAudio-1.5 音频增强"))
    validate_seed_audio_pricing(config.pricing, expected_type="audio_enhancement")

    # Case 1: Transition existing draft V1 -> queued execution in-place
    if row.stage == "draft" and row.ai_task_id is None:
        estimated_cost = compute_seed_audio_cost(
            row.source_duration_seconds,
            config.pricing,
            expected_type="audio_enhancement",
        )
        should_reserve = is_platform_model(config) or config.scope != "team"
        if should_reserve:
            await ensure_solvent(ctx.team_id, ctx.user.id if ctx.user else None, reserve=estimated_cost)

        stored_params["prompt"] = prompt_text
        stored_params["output_format"] = output_format
        stored_params["sample_rate"] = sample_rate
        exec_params = {k: v for k, v in stored_params.items() if k != "agent_messages"}

        ai_task = await AiTask.create(
            id=uuid4(),
            task_type=AiTaskTypeEnum.audio_enhancement.value,
            status=TaskStatusEnum.queued.value,
            stage="queued",
            progress=0,
            request_params={
                "erasure_id": str(row.id),
                "kind": "enhance_audio",
                "model_config_id": config.id,
                "team_id": ctx.team_id,
                "user_id": ctx.user.id if ctx.user else None,
                "duration_seconds": row.source_duration_seconds,
                "params": exec_params,
            },
        )
        row.status = TaskStatusEnum.queued.value
        row.stage = "queued"
        row.progress = 0
        row.ai_task_id = ai_task.id
        row.model_config_id = config.id
        row.model_name = config.name
        row.pricing_snapshot = config.pricing
        row.estimated_cost = estimated_cost
        row.params = stored_params
        row.error_message = None
        await row.save(
            update_fields=[
                "status",
                "stage",
                "progress",
                "ai_task_id",
                "model_config_id",
                "model_name",
                "pricing_snapshot",
                "estimated_cost",
                "params",
                "error_message",
                "updated_at",
            ]
        )
        return row, ai_task

    # Case 2: Already executed version -> spawn a new linked version V{next} and start immediately
    from schemas.video_erasure import ErasureParamsIn

    new_erasure, new_ai_task = await create_erasure_task(
        ErasureTaskCreateIn(
            kind="enhance_audio",
            model_config_id=config.id,
            source_media_ref=row.source_media_ref,
            source_filename=row.source_filename,
            size_bytes=row.source_size_bytes,
            duration_seconds=row.source_duration_seconds,
            width=row.source_width,
            height=row.source_height,
            start_immediately=True,
            params=ErasureParamsIn(
                prompt=prompt_text,
                output_format=output_format,
                sample_rate=sample_rate,
                intent_preset=stored_params.get("intent_preset"),
                initial_wish=stored_params.get("initial_wish"),
                chapter_id=stored_params.get("chapter_id"),
                agent_model_config_id=stored_params.get("agent_model_config_id"),
                parent_task_id=str(row.id),
            ),
        ),
        ctx,
    )
    assert new_ai_task is not None
    # Carry conversation history forward so the right-side Agent remembers prior context on V{next}
    if stored_params.get("agent_messages"):
        merged_params = dict(new_erasure.params or {})
        merged_params["agent_messages"] = list(stored_params["agent_messages"])[-24:]
        new_erasure.params = merged_params
        await new_erasure.save(update_fields=["params"])
    return new_erasure, new_ai_task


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


async def list_erasure_task_versions(task_id: UUID, ctx: AuthContext) -> list[ErasureTaskOut]:
    target = await get_erasure_task(task_id, ctx)
    target_params = target.params if isinstance(target.params, dict) else {}
    root_id = str(target_params.get("root_task_id") or target.id)
    candidates = await VideoErasureTask.filter(_scope_filter(ctx)).filter(
        Q(source_media_ref=target.source_media_ref) | Q(id=target.id)
    ).order_by("created_at", "id")
    seen_ids = {row.id for row in candidates}
    try:
        root_uuid = UUID(root_id)
        if root_uuid not in seen_ids:
            root_row = await VideoErasureTask.filter(_scope_filter(ctx), id=root_uuid).first()
            if root_row is not None:
                candidates.insert(0, root_row)
    except ValueError:
        pass
    if candidates:
        await asyncio.gather(*(ensure_local_erasure_posters(r) for r in candidates))
    return [
        describe_erasure_task(row, version_number=index)
        for index, row in enumerate(candidates, start=1)
    ]


async def delete_erasure_task(task_id: UUID, ctx: AuthContext) -> None:
    row = await get_erasure_task(task_id, ctx)
    if row.status in {TaskStatusEnum.pending.value, TaskStatusEnum.queued.value, TaskStatusEnum.running.value}:
        raise HTTPException(409, localized_message("进行中的任务不可删除"))
    source_shared = bool(
        row.source_media_ref
        and await VideoErasureTask.exclude(id=row.id).filter(source_media_ref=row.source_media_ref).exists()
    )
    result_shared = bool(
        row.result_media_ref
        and await VideoErasureTask.exclude(id=row.id).filter(
            Q(result_media_ref=row.result_media_ref) | Q(source_media_ref=row.result_media_ref)
        ).exists()
    )
    deletable_refs: list[str] = []
    for media_ref, is_shared in (
        (row.source_media_ref, source_shared),
        (row.result_media_ref, result_shared),
    ):
        if not media_ref or is_shared:
            continue
        deletable_refs.append(media_ref)
        stored = normalize_media_url(media_ref) or media_ref
        for kind in ("thumbnail", "preview"):
            poster_ref = video_poster_reference(stored, kind)
            if poster_ref:
                deletable_refs.append(poster_ref)
    if deletable_refs:
        await enqueue_media(deletable_refs, row.team_id)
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
        fallback_map = {
            "remove_watermark": "AI 视频去水印",
            "remove_subtitles": "AI 视频去字幕",
            "enhance_video": "AI 视频画质增强",
            "enhance_audio": "AI 音频质感增强",
        }
        return fallback_map.get(kind, "AI 视频编辑")
    return cleaned


def describe_erasure_task(row: VideoErasureTask, *, version_number: int | None = None) -> ErasureTaskOut:
    pricing = row.pricing_snapshot or {}
    raw_params = row.params if isinstance(row.params, dict) else {}
    default_params = {"mode": "auto"} if row.kind in {"remove_watermark", "remove_subtitles"} else {}
    params = {k: v for k, v in raw_params.items() if k != "agent_messages"} if raw_params else default_params
    result_width = int(params["result_width"]) if isinstance(params.get("result_width"), (int, float)) else None
    result_height = int(params["result_height"]) if isinstance(params.get("result_height"), (int, float)) else None
    result_duration = float(params["result_duration_seconds"]) if isinstance(params.get("result_duration_seconds"), (int, float)) else None
    parent_task_id = str(params["parent_task_id"]) if params.get("parent_task_id") else None
    root_task_id = str(params.get("root_task_id") or row.id)
    pps: float | None = None
    if "price_per_second" in pricing:
        pps = float(pricing["price_per_second"])
    elif "price_per_minute" in pricing:
        pps = round(float(pricing["price_per_minute"]) / 60.0, 6)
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
        result_width=result_width,
        result_height=result_height,
        result_duration_seconds=result_duration,
        poster_url=res_poster_url or src_poster_url,
        poster_thumbnail_url=res_poster_thumb or src_poster_thumb,
        source_poster_url=src_poster_url,
        source_poster_thumbnail_url=src_poster_thumb,
        model_config_id=row.model_config_id,
        model_name=_public_erasure_model_name(row.model_name, row.kind),
        estimated_cost=float(row.estimated_cost or 0),
        actual_cost=float(row.actual_cost) if row.actual_cost is not None else None,
        price_per_second=pps,
        discount=float(pricing["discount"]) if pricing.get("discount") is not None else None,
        params=params,
        root_task_id=root_task_id,
        parent_task_id=parent_task_id,
        version_number=version_number,
        error_message=row.error_message,
        created_at=row.created_at,
        updated_at=row.updated_at,
        finished_at=row.finished_at,
    )
