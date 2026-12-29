"""Retry deletion of managed files after the database change commits."""

import asyncio
import logging
import re
import time
from pathlib import Path
from urllib.parse import unquote, urlsplit

from tortoise.timezone import now

from config import settings
from models.ai_task import AiTask
from models.asset import Asset
from models.asset_variant import AssetVariant
from models.audio_reference import AudioReference
from models.chapter_export import ChapterExport
from models.digital_human import DigitalHuman
from models.drama_dubbing import DramaDubbingTask
from models.media_deletion import MediaDeletion
from models.novel import Novel
from models.remake_source import RemakeSource
from models.remake_upload import RemakeUpload
from models.resource_library import VideoResource
from models.scene import Scene
from models.video import Video
from models.video_edit import ChapterCanvasSnapshot, ChapterEditDraft, EditorAsset
from models.video_erasure import VideoErasureTask
from services.cover_derivatives import image_derivative_reference, local_media_path
from services.oss import normalize_media_url, oss
from services.video.poster import video_poster_reference

logger = logging.getLogger(__name__)

_ROOT_UPLOAD_FILENAME_RE = re.compile(r"^\d{14}_[0-9a-f]{8}_.+")
_TEMP_WORKDIR_NAMES = {".validate", ".trim", ".extract", ".stage-work"}
_TEMP_FILE_PATTERNS = (".tmp", ".downloading", ".uploading", ".part")

# Include archived rows since their media may still be used on restoration.
MEDIA_FIELDS = {
    Novel: ("cover",),
    Asset: ("main_image", "angle_image_1", "angle_image_2", "metadata"),
    AssetVariant: ("images", "metadata"),
    Scene: ("metadata", "prompt_params"),
    Video: ("url", "metadata"),
    ChapterExport: ("media_ref", "source_media_ref", "manifest"),
    ChapterCanvasSnapshot: ("layout",),
    ChapterEditDraft: ("document",),
    EditorAsset: ("media_ref", "poster_ref"),
    VideoResource: ("storage_ref", "poster_ref"),
    AudioReference: ("audio_url", "avatar_url"),
    DigitalHuman: ("image_url",),
    DramaDubbingTask: (
        "source_media_ref",
        "source_poster_ref",
        "custom_subtitle_ref",
        "result_video_ref",
        "result_audio_ref",
        "result_subtitle_ref",
        "result_subtitle_jsonl_ref",
        "result_source_subtitle_ref",
        "result_source_subtitle_jsonl_ref",
    ),
    VideoErasureTask: ("source_media_ref", "result_media_ref"),
    RemakeSource: ("object_key", "source_video_manifest"),
    RemakeUpload: ("object_key",),
    AiTask: ("response_data",),
}


def media_refs(value):
    if isinstance(value, dict):
        for item in value.values():
            yield from media_refs(item)
    elif isinstance(value, (tuple, list)):
        for item in value:
            yield from media_refs(item)
    elif isinstance(value, str):
        raw = normalize_media_url(value) or value
        if raw.startswith(("./media/", "media/")):
            raw = "/" + raw.removeprefix("./")
        raw = unquote(urlsplit(raw).path) if raw.startswith(("/media/", "uploads/", "remake/")) else ""
        if raw and ".." not in raw.split("/") and "\\" not in raw and len(raw) <= 1000:
            yield raw


def derivatives(ref):
    for kind in ("thumbnail", "preview"):
        for reference in (image_derivative_reference(ref, kind), video_poster_reference(ref, kind)):
            if reference:
                yield reference


def strip_media_refs(value, target_refs: set[str] | None = None):
    """从 JSON 结构中剥离指定（或全部受管）媒体引用，使已删资产/视频/项目的物理文件可被回收。"""
    if isinstance(value, dict):
        changed = False
        cleaned = {}
        for k, v in value.items():
            next_v, sub_changed = strip_media_refs(v, target_refs)
            changed = changed or sub_changed
            cleaned[k] = next_v
        return (cleaned if changed else value), changed
    if isinstance(value, list):
        changed = False
        cleaned_list = []
        for item in value:
            if isinstance(item, str):
                item_refs = set(media_refs(item))
                if item_refs and (target_refs is None or item_refs.intersection(target_refs)):
                    changed = True
                    continue
            next_item, sub_changed = strip_media_refs(item, target_refs)
            changed = changed or sub_changed
            cleaned_list.append(next_item)
        return (cleaned_list if changed else value), changed
    if isinstance(value, str):
        item_refs = set(media_refs(value))
        if item_refs and (target_refs is None or item_refs.intersection(target_refs)):
            return None, True
    return value, False


async def enqueue_media(values, team_id, *, asset_id=None, asset_ids=(), video_ids=()):
    all_asset_ids = ({asset_id} if asset_id is not None else set()) | set(asset_ids)
    generated_names = [rf"asset-{aid}(?:_[\w-]*)?\.[a-z]+" for aid in all_asset_ids]
    generated_names.extend(rf"(?:{identifier}\.mp4|last-frame-{identifier}\.png)" for identifier in video_ids)
    generated = re.compile(r"uploads/0/\d{8}/[0-9a-f]{12}-(?:" + "|".join(generated_names) + ")") if generated_names else None
    refs = {ref for ref in media_refs(values)
            if ref.startswith(("/media/", f"uploads/{team_id or 0}/", f"remake/sources/{team_id or 0}/",
                               f"remake/sources/history/{team_id or 0}/"))
            or (generated is not None and generated.fullmatch(ref))}
    refs.update(derivative for ref in tuple(refs) for derivative in derivatives(ref))
    if refs:
        await MediaDeletion.bulk_create([MediaDeletion(reference=ref) for ref in refs], ignore_conflicts=True)


async def collect_referenced_local_media() -> set[str]:
    referenced: set[str] = set()
    for model, columns in MEDIA_FIELDS.items():
        query = model.with_deleted() if hasattr(model, "with_deleted") else model.all()
        for row in await query.values_list(*columns):
            for ref in media_refs(row):
                if ref.startswith("/media/"):
                    referenced.add(ref)
                    referenced.update(derivatives(ref))
                elif ref.startswith("remake/"):
                    referenced.add(f"/media/{ref}")
    return referenced


async def drain_media_deletions():
    pending = await MediaDeletion.all().order_by("updated_at", "id").limit(200)
    if not pending:
        return
    unused = {row.reference for row in pending}
    for model, columns in MEDIA_FIELDS.items():
        query = model.with_deleted() if hasattr(model, "with_deleted") else model.all()
        for row in await query.values_list(*columns):
            for ref in media_refs(row):
                unused.discard(ref)
                if ref.startswith("remake/"):
                    unused.discard(f"/media/{ref}")
                unused.difference_update(derivatives(ref))
        if not unused:
            break
    for row in pending:
        try:
            ref = row.reference
            if ref in unused:
                if ref.startswith("/media/exports/"):
                    from services.video_enhancement.media import export_media
                    root = Path(settings.CHAPTER_EXPORT_PATH).resolve()
                    relative = ref.removeprefix("/media/exports/")
                    path = export_media.local_path(ref)
                else:
                    root = Path(settings.MEDIA_PATH).resolve()
                    relative = ref.removeprefix("/media/")
                    path = local_media_path(root, ref)
                if path is not None and path == root / relative:
                    await asyncio.to_thread(path.unlink, missing_ok=True)
                elif oss.enabled and ref.startswith(("uploads/", "remake/")):
                    await oss.delete(ref)
                elif ref.startswith(("uploads/", "remake/")):
                    await MediaDeletion.filter(id=row.id).update(updated_at=now())
                    continue
            await row.delete()
        except Exception:
            logger.warning("Could not clean deleted media job %s", row.id)
            await MediaDeletion.filter(id=row.id).update(updated_at=now())


def _is_stale_temp_media_file(path: Path, media_root: Path) -> bool:
    rel_parts = path.relative_to(media_root).parts
    if any(part in _TEMP_WORKDIR_NAMES for part in rel_parts[:-1]):
        return True
    name = path.name
    if any(name.endswith(suffix) for suffix in _TEMP_FILE_PATTERNS):
        return True
    if ".part." in name and name.startswith("."):
        return True
    return False


def _collect_stale_temp_and_root_candidates(
    media_root: Path,
    *,
    current_ts: float,
    temp_max_age_seconds: int,
    root_upload_max_age_seconds: int,
) -> tuple[list[Path], list[Path]]:
    if not media_root.is_dir():
        return [], []
    temp_cutoff = current_ts - max(60, temp_max_age_seconds)
    upload_cutoff = current_ts - max(60, root_upload_max_age_seconds)
    stale_temps: list[Path] = []
    root_uploads: list[Path] = []

    for entry in list(media_root.iterdir()):
        if entry.is_file() and _ROOT_UPLOAD_FILENAME_RE.match(entry.name):
            try:
                if entry.stat().st_mtime < upload_cutoff:
                    root_uploads.append(entry)
            except OSError:
                continue

    for file_path in media_root.rglob("*"):
        if not file_path.is_file():
            continue
        if _is_stale_temp_media_file(file_path, media_root):
            try:
                if file_path.stat().st_mtime < temp_cutoff:
                    stale_temps.append(file_path)
            except OSError:
                continue
    return stale_temps, root_uploads


async def sweep_expired_local_media(
    *,
    now_ts: float | None = None,
    temp_max_age_seconds: int = 6 * 3600,
    root_upload_max_age_seconds: int = 24 * 3600,
    studio_cache_max_age_seconds: int = 24 * 3600,
) -> dict[str, int]:
    """定期回收过期平台上传缓存、中断残留临时分片与未被引用的根目录临时上传文件。"""
    from services.oss.studio_client import prune_studio_media_cache

    current_ts = time.time() if now_ts is None else float(now_ts)
    studio_removed = await asyncio.to_thread(
        prune_studio_media_cache,
        now_ts=current_ts,
        original_max_age_seconds=studio_cache_max_age_seconds,
    )
    media_root = Path(settings.MEDIA_PATH).resolve()
    stale_temps, root_candidates = await asyncio.to_thread(
        _collect_stale_temp_and_root_candidates,
        media_root,
        current_ts=current_ts,
        temp_max_age_seconds=temp_max_age_seconds,
        root_upload_max_age_seconds=root_upload_max_age_seconds,
    )

    temp_removed = 0
    for path in stale_temps:
        try:
            await asyncio.to_thread(path.unlink, missing_ok=True)
            temp_removed += 1
        except OSError:
            continue

    upload_removed = 0
    if root_candidates:
        referenced = await collect_referenced_local_media()
        for path in root_candidates:
            ref = f"/media/{path.name}"
            if ref in referenced:
                continue
            try:
                await asyncio.to_thread(path.unlink, missing_ok=True)
                upload_removed += 1
            except OSError:
                continue

    return {
        "studio_cache": studio_removed,
        "temp_files": temp_removed,
        "root_uploads": upload_removed,
    }


async def clean_deleted_media_periodically():
    cycle = 0
    while True:
        try:
            await drain_media_deletions()
            if cycle % 20 == 0:
                await sweep_expired_local_media()
        except Exception:
            logger.warning("Could not process the media cleanup queue")
        cycle += 1
        await asyncio.sleep(30)
