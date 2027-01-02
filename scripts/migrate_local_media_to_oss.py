#!/usr/bin/env python3
"""将数据库仍在引用的本地 `/media/*` 与 `/media/exports/*` 历史媒体文件安全同步至已配置的云存储（OSS / S3）。

特点：
1. 默认 `--dry-run` 只扫描统计，传入 `--apply` 才执行上传与数据库引用切换；
2. 服务端上传自动走系统设置配置的 `oss_internal_endpoint`（同地域 ECS 内网免流量）并携带 30 天 immutable 缓存头；
3. 自动同步原图/原视频对应的本地 WebP 派生缩略图、海报与成片首帧封面；
4. 仅在对象及派生文件上传成功后更新对应数据库记录，不删除本地物理文件，可随时重跑（幂等）。
"""

from __future__ import annotations

import argparse
import asyncio
import copy
import mimetypes
from pathlib import Path
import sys
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tortoise import Tortoise

from config import settings
from main import tortoise_config
from models.asset import Asset
from models.asset_variant import AssetVariant
from models.chapter_export import ChapterExport
from models.drama_dubbing import DramaDubbingTask
from models.novel import Novel
from models.resource_library import VideoResource
from models.scene import Scene
from models.video import Video
from models.video_edit import ChapterCanvasSnapshot, ChapterEditDraft, EditorAsset
from models.video_erasure import VideoErasureTask
from services.cover_derivatives import image_derivative_reference
from services.oss import oss
from services.system_settings import sync_runtime_system_settings
from services.video.poster import video_poster_reference
from services.video_editor.finished_media import cloud_cover_reference, cover_reference
from services.video_enhancement.media import export_media

_SEED_PREFIXES = ("/media/audio_references/", "/media/digital_humans/", "/media/seed")

MIGRATION_TARGETS: tuple[tuple[Any, tuple[str, ...]], ...] = (
    (Novel, ("cover",)),
    (Asset, ("main_image", "angle_image_1", "angle_image_2", "metadata")),
    (AssetVariant, ("images", "metadata")),
    (Scene, ("metadata", "prompt_params")),
    (Video, ("url", "metadata")),
    (ChapterExport, ("media_ref", "source_media_ref", "manifest")),
    (ChapterCanvasSnapshot, ("layout",)),
    (ChapterEditDraft, ("document",)),
    (EditorAsset, ("media_ref", "poster_ref")),
    (VideoResource, ("storage_ref", "poster_ref")),
    (
        DramaDubbingTask,
        (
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
    ),
    (VideoErasureTask, ("source_media_ref", "result_media_ref")),
)


def _guess_mime(path: Path) -> str:
    ext = path.suffix.lower()
    if ext == ".webp":
        return "image/webp"
    if ext == ".mp4":
        return "video/mp4"
    if ext == ".mov":
        return "video/quicktime"
    if ext == ".srt":
        return "application/x-subrip"
    guessed, _ = mimetypes.guess_type(path.name)
    return guessed or "application/octet-stream"


def _normalize_local_candidate(raw: str) -> str | None:
    cleaned = raw.strip()
    if cleaned.startswith(("./media/", "media/")):
        cleaned = "/" + cleaned.removeprefix("./")
    if not cleaned.startswith("/media/"):
        return None
    base = cleaned.split("?", 1)[0]
    if ".." in base.split("/") or "\\" in base:
        return None
    if base.startswith(_SEED_PREFIXES):
        return None
    return base


def _resolve_local_file(local_ref: str, media_root: Path) -> Path | None:
    if local_ref.startswith("/media/exports/"):
        try:
            path = export_media.local_path(local_ref)
            return path if path.is_file() else None
        except Exception:
            return None
    rel = local_ref.removeprefix("/media/").lstrip("/")
    target = (media_root / rel).resolve()
    if not target.is_relative_to(media_root) or not target.is_file():
        return None
    return target


def _target_oss_key(local_ref: str, team_id: int | None = None) -> str:
    if local_ref.startswith("/media/exports/"):
        rel = local_ref.removeprefix("/media/exports/").lstrip("/")
        return f"uploads/{team_id or 0}/exports/{rel}"
    rel = local_ref.removeprefix("/media/").lstrip("/")
    return f"uploads/migrated/{rel}"


def _collect_local_refs(value: Any, out: set[str]) -> None:
    if isinstance(value, str):
        cand = _normalize_local_candidate(value)
        if cand:
            out.add(cand)
    elif isinstance(value, dict):
        for item in value.values():
            _collect_local_refs(item, out)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _collect_local_refs(item, out)


def _replace_refs(value: Any, mapping: dict[str, str]) -> tuple[Any, bool]:
    if isinstance(value, str):
        cand = _normalize_local_candidate(value)
        if cand and cand in mapping:
            return mapping[cand], True
        return value, False
    if isinstance(value, list):
        changed = False
        new_list = []
        for item in value:
            replaced, sub_changed = _replace_refs(item, mapping)
            changed = changed or sub_changed
            new_list.append(replaced)
        return (new_list if changed else value), changed
    if isinstance(value, dict):
        changed = False
        new_dict = {}
        for k, v in value.items():
            replaced, sub_changed = _replace_refs(v, mapping)
            changed = changed or sub_changed
            new_dict[k] = replaced
        return (new_dict if changed else value), changed
    return value, False


async def run_migration(*, apply_changes: bool, concurrency: int, skip_uploads: bool = False) -> int:
    await Tortoise.init(config=tortoise_config)
    try:
        await sync_runtime_system_settings()
        if not oss.enabled:
            print("ERROR: Cloud object storage (OSS / S3) is not enabled in system settings or .env.")
            return 2

        media_root = Path(settings.MEDIA_PATH).resolve()
        ref_to_key: dict[str, str] = {}
        upload_plan: dict[str, tuple[Path, str]] = {}

        # Scan all active DB rows first
        for model_cls, fields in MIGRATION_TARGETS:
            rows = await model_cls.all()
            for row in rows:
                team_id = getattr(row, "team_id", None)
                row_refs: set[str] = set()
                for field in fields:
                    _collect_local_refs(getattr(row, field, None), row_refs)
                for local_ref in row_refs:
                    local_file = _resolve_local_file(local_ref, media_root)
                    if local_file is None:
                        continue
                    oss_key = _target_oss_key(local_ref, team_id=team_id)
                    ref_to_key[local_ref] = oss_key
                    upload_plan[oss_key] = (local_file, _guess_mime(local_file))

                    # Include matching WebP derivatives / posters if present on disk
                    for kind in ("thumbnail", "preview"):
                        for deriv_fn in (image_derivative_reference, video_poster_reference):
                            local_deriv = deriv_fn(local_ref, kind)
                            cloud_deriv = deriv_fn(oss_key, kind)
                            if local_deriv and cloud_deriv:
                                deriv_file = _resolve_local_file(local_deriv, media_root)
                                if deriv_file is not None:
                                    ref_to_key[local_deriv] = cloud_deriv
                                    upload_plan[cloud_deriv] = (deriv_file, "image/webp")

                    # Include finished-episode local cover JPEG if migrating an export video
                    if model_cls is ChapterExport and local_ref.startswith("/media/exports/"):
                        local_cover_ref = cover_reference(row.id, local_ref)
                        cover_file = _resolve_local_file(local_cover_ref, media_root)
                        if cover_file is not None:
                            cloud_cover_key = cloud_cover_reference(row.id, oss_key, team_id)
                            upload_plan[cloud_cover_key] = (cover_file, "image/jpeg")

        total_bytes = sum(path.stat().st_size for path, _ in upload_plan.values())
        print(
            f"[{'APPLY' if apply_changes else 'DRY-RUN'}] Provider={oss.name} "
            f"files_to_upload={len(upload_plan)} db_refs_mapped={len(ref_to_key)} "
            f"total_size_mb={total_bytes / (1024 * 1024):.2f}"
        )
        if not apply_changes or not upload_plan:
            return 0

        uploaded = 0
        failed_keys: set[str] = set()

        if skip_uploads:
            uploaded = len(upload_plan)
            print(f"  skipping uploads (--skip-uploads), updating DB refs for {uploaded} pre-uploaded objects...")
        else:
            sem = asyncio.Semaphore(max(1, concurrency))

            async def _upload_one(target_key: str, src_path: Path, mime: str) -> None:
                nonlocal uploaded
                async with sem:
                    try:
                        await oss.put_file(target_key, src_path, mime)
                        uploaded += 1
                        if uploaded % 25 == 0 or uploaded == len(upload_plan):
                            print(f"  uploaded {uploaded}/{len(upload_plan)} objects...")
                    except Exception as exc:
                        failed_keys.add(target_key)
                        print(f"  FAILED upload {target_key} <- {src_path}: {exc}")

            await asyncio.gather(*(_upload_one(k, p, m) for k, (p, m) in upload_plan.items()))

        effective_mapping = {
            local_ref: target_key
            for local_ref, target_key in ref_to_key.items()
            if target_key not in failed_keys
        }

        updated_rows = 0
        for model_cls, fields in MIGRATION_TARGETS:
            rows = await model_cls.all()
            for row in rows:
                updates: dict[str, Any] = {}
                for field in fields:
                    current_val = getattr(row, field, None)
                    cloned = copy.deepcopy(current_val)
                    new_val, changed = _replace_refs(cloned, effective_mapping)
                    if changed:
                        updates[field] = new_val
                if updates:
                    await model_cls.filter(pk=row.pk).update(**updates)
                    updated_rows += 1

        print(
            f"Completed: uploaded={uploaded}/{len(upload_plan)} failed={len(failed_keys)} "
            f"db_rows_updated={updated_rows}"
        )
        return 1 if failed_keys else 0
    finally:
        await Tortoise.close_connections()


def main() -> int:
    parser = argparse.ArgumentParser(description="Migrate active local /media files to configured OSS/S3.")
    parser.add_argument("--apply", action="store_true", help="Execute uploads and update DB references.")
    parser.add_argument("--concurrency", type=int, default=6, help="Max concurrent OSS uploads (default: 6).")
    parser.add_argument("--skip-uploads", action="store_true", help="Update DB references when objects were already uploaded.")
    args = parser.parse_args()
    return asyncio.run(
        run_migration(
            apply_changes=bool(args.apply),
            concurrency=args.concurrency,
            skip_uploads=bool(args.skip_uploads),
        )
    )


if __name__ == "__main__":
    raise SystemExit(main())
