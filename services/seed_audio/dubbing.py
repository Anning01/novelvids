"""Standalone short-drama overseas translation & dubbing (`短剧出海 / 智能短剧翻译`) powered by SeedAudio-1.5."""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
import logging
import math
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any
from uuid import UUID, uuid4

from fastapi import HTTPException, UploadFile

from auth.deps import AuthContext, auth_disabled
from config import settings
from controllers.config import ai_model_config_controller
from models.ai_task import AiTask
from models.chapter import Chapter
from models.config import AiModelConfig
from models.drama_dubbing import DramaDubbingTask
from schemas.drama_dubbing import (
    DubbingBatchCreateIn,
    DubbingCapabilitiesOut,
    DubbingTaskOut,
    SubtitleUploadOut,
)
from schemas.video_erasure import ErasureUploadOut
from services.ai_task_executor import BaseTaskHandler
from services.balance import ensure_solvent
from services.billing.platform import is_platform_model
from services.billing.pricing import compute_seed_audio_cost, validate_seed_audio_pricing
from services.deleted_media import enqueue_media
from services.model_resolution import resolve_scope_configs
from services.oss import oss, resolve_media_url
from services.seed_audio.audio_enhancement import to_seed_audio_model_option
from services.seed_audio.constants import (
    AUDIO_OUTPUT_FORMATS,
    DIALOGUE_ENHANCEMENTS,
    DUBBING_LANGUAGE_MAP,
    DUBBING_LANGUAGES,
    SAMPLE_RATES,
    SEED_AUDIO_MAX_GLOSSARIES,
    SEED_AUDIO_MAX_SUBTITLE_BYTES,
    SEED_AUDIO_MAX_VIDEO_BYTES,
    SEED_AUDIO_MAX_VIDEO_SECONDS,
    SEED_AUDIO_MIN_VIDEO_SECONDS,
    language_label,
    validate_srt_bytes,
)
from services.seed_audio.media import (
    download_remote_file,
    finalize_seed_video_output,
    materialize_media_ref,
    prepare_seed_audio_video,
    resolve_seed_input_url,
)
from services.seed_audio.provider import seed_audio_client
from services.video_erasure.history import stage_history_episode
from services.video_erasure.service import (
    prefer_local_media_storage,
    probe_video_file,
    resolve_erasure_poster_pair,
    store_media_file,
    try_extract_erasure_poster,
)
from utils.enums import AiTaskTypeEnum, TaskStatusEnum
from utils.image_protocol import is_cat_media_model
from utils.messages import localized_message

logger = logging.getLogger(__name__)
ALLOWED_DUBBING_VIDEO_EXTENSIONS = (".mp4", ".mov")
_UPLOAD_CHUNK_BYTES = 1024 * 1024


def _valid_dubbing_config(config: AiModelConfig) -> bool:
    if config.api_protocol not in {"novelvids", "volcengine_ark", "volcengine_seed_audio"}:
        return False
    try:
        validate_seed_audio_pricing(config.pricing, expected_type="drama_dubbing")
    except ValueError:
        return False
    return True


async def get_dubbing_capabilities(ctx: AuthContext) -> DubbingCapabilitiesOut:
    configs = await resolve_scope_configs(
        AiTaskTypeEnum.drama_dubbing.value,
        team_id=ctx.team_id,
        capability_filter=_valid_dubbing_config,
    )
    models = [to_seed_audio_model_option(cfg, expected_type="drama_dubbing") for cfg in configs]
    return DubbingCapabilitiesOut(
        available=bool(models),
        models=models,
        languages=list(DUBBING_LANGUAGES),
        dialogue_enhancements=list(DIALOGUE_ENHANCEMENTS),
        output_formats=list(AUDIO_OUTPUT_FORMATS),
        sample_rates=list(SAMPLE_RATES),
        max_duration_seconds=int(SEED_AUDIO_MAX_VIDEO_SECONDS),
        min_duration_seconds=int(SEED_AUDIO_MIN_VIDEO_SECONDS),
        max_bytes=SEED_AUDIO_MAX_VIDEO_BYTES,
        max_glossaries=SEED_AUDIO_MAX_GLOSSARIES,
        extensions=["mp4", "mov"],
    )


def _safe_dubbing_video_ref(ref: str) -> None:
    allowed = (
        "/media/drama-dubbing/",
        "uploads/drama-dubbing/",
        "/media/video-erasure/",
        "uploads/video-erasure/",
    )
    if ref.startswith(allowed) and ".." not in Path(ref).parts:
        return
    raise HTTPException(400, localized_message("无效的短剧出海视频媒体引用"))


def _safe_dubbing_subtitle_ref(ref: str) -> None:
    allowed = ("/media/drama-dubbing/subtitles/", "uploads/drama-dubbing/subtitles/")
    if ref.startswith(allowed) and ".." not in Path(ref).parts:
        return
    raise HTTPException(400, localized_message("无效的自定义 SRT 字幕文件引用"))


async def upload_dubbing_video(file: UploadFile, ctx: AuthContext) -> ErasureUploadOut:
    filename = Path(file.filename or "episode.mp4").name
    suffix = Path(filename).suffix.lower()
    if suffix not in ALLOWED_DUBBING_VIDEO_EXTENSIONS:
        raise HTTPException(422, localized_message("短剧出海仅支持 MP4 或 MOV 格式视频"))

    total = 0
    with NamedTemporaryFile(prefix="dubbing-up-", suffix=suffix, delete=False) as tmp:
        tmp_path = Path(tmp.name)
        try:
            while True:
                chunk = await file.read(_UPLOAD_CHUNK_BYTES)
                if not chunk:
                    break
                total += len(chunk)
                if total > SEED_AUDIO_MAX_VIDEO_BYTES:
                    raise HTTPException(413, localized_message("单集视频大小不能超过 200 MB"))
                tmp.write(chunk)
        except Exception:
            tmp_path.unlink(missing_ok=True)
            raise

    try:
        if total <= 0:
            raise HTTPException(422, localized_message("上传的视频文件为空"))
        duration, width, height = await probe_video_file(tmp_path)
        if duration > SEED_AUDIO_MAX_VIDEO_SECONDS + 0.4:
            raise HTTPException(
                422,
                localized_message("单集视频时长不能超过 360 秒（6 分钟），当前为 {p0} 秒", p0=round(duration, 1)),
            )
        mime = "video/quicktime" if suffix == ".mov" else "video/mp4"
        keep_local = await prefer_local_media_storage(
            ctx.team_id,
            task_types=(AiTaskTypeEnum.drama_dubbing.value,),
        )
        key = f"drama-dubbing/sources/{ctx.team_id or 0}/{uuid4().hex}{suffix}"
        ref = await store_media_file(tmp_path, key, mime, keep_local=keep_local)
        await try_extract_erasure_poster(tmp_path, ref, "dubbing-src")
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


async def upload_custom_subtitle(file: UploadFile, ctx: AuthContext) -> SubtitleUploadOut:
    filename = Path(file.filename or "subtitle.srt").name
    if Path(filename).suffix.lower() != ".srt":
        raise HTTPException(422, localized_message("仅支持上传 .srt 字幕文件"))
    raw = await file.read(SEED_AUDIO_MAX_SUBTITLE_BYTES + 1)
    if len(raw) > SEED_AUDIO_MAX_SUBTITLE_BYTES:
        raise HTTPException(413, localized_message("SRT 字幕文件不能超过 5 MB"))
    try:
        cue_count, max_end = validate_srt_bytes(raw)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None

    with NamedTemporaryFile(prefix="dubbing-srt-", suffix=".srt", delete=False) as tmp:
        tmp_path = Path(tmp.name)
        tmp.write(raw)
    try:
        keep_local = await prefer_local_media_storage(
            ctx.team_id,
            task_types=(AiTaskTypeEnum.drama_dubbing.value,),
        )
        key = f"drama-dubbing/subtitles/{ctx.team_id or 0}/{uuid4().hex}.srt"
        ref = await store_media_file(tmp_path, key, "application/x-subrip", keep_local=keep_local)
    finally:
        tmp_path.unlink(missing_ok=True)
    return SubtitleUploadOut(
        subtitle_ref=ref,
        filename=filename,
        cue_count=cue_count,
        max_end_seconds=max_end,
    )


async def _resolve_dubbing_config(model_config_id: int | None, team_id: int | None) -> AiModelConfig:
    configs = await resolve_scope_configs(
        AiTaskTypeEnum.drama_dubbing.value,
        team_id=team_id,
        capability_filter=_valid_dubbing_config,
    )
    if not configs:
        raise HTTPException(400, localized_message("当前未配置或未启用 SeedAudio-1.5 短剧出海模型"))
    if model_config_id is None:
        return configs[0]
    matched = next((item for item in configs if item.id == model_config_id), None)
    if matched is None:
        raise HTTPException(400, localized_message("所选短剧出海模型不可用或已停用"))
    return matched


async def create_dubbing_batch(
    payload: DubbingBatchCreateIn,
    ctx: AuthContext,
) -> list[tuple[DramaDubbingTask, AiTask]]:
    target_langs: list[str] = []
    for lang in payload.target_languages:
        clean_lang = lang.strip()
        if clean_lang not in DUBBING_LANGUAGE_MAP:
            raise HTTPException(422, localized_message("不支持的目标语言代码：{p0}", p0=clean_lang))
        if clean_lang not in target_langs:
            target_langs.append(clean_lang)

    if payload.mode == "custom_subtitle" and payload.custom_subtitle_ref:
        _safe_dubbing_subtitle_ref(payload.custom_subtitle_ref)

    config = await _resolve_dubbing_config(payload.model_config_id, ctx.team_id)
    pricing = validate_seed_audio_pricing(config.pricing, expected_type="drama_dubbing")

    # Resolve & probe all source items (either uploaded video refs or existing project episodes)
    staged_sources: list[dict[str, Any]] = []
    for item in payload.items:
        if item.chapter_id is not None:
            chapter = await Chapter.get_or_none(id=item.chapter_id).select_related("novel")
            if chapter is None:
                raise HTTPException(404, localized_message("剧集章节不存在：{p0}", p0=item.chapter_id))
            staged = await stage_history_episode(chapter.id, ctx)
            if staged.duration_seconds > SEED_AUDIO_MAX_VIDEO_SECONDS + 0.4:
                raise HTTPException(
                    422,
                    localized_message(
                        "第 {p0} 集时长为 {p1} 秒，超出 SeedAudio-1.5 单集 360 秒上限",
                        p0=chapter.number,
                        p1=round(staged.duration_seconds, 1),
                    ),
                )
            staged_sources.append({
                "novel_id": chapter.novel_id,
                "novel_name": chapter.novel.name,
                "chapter_id": chapter.id,
                "episode_number": chapter.number,
                "episode_title": chapter.name,
                "source_media_ref": staged.source_media_ref,
                "source_filename": staged.source_filename,
                "size_bytes": staged.size_bytes,
                "duration_seconds": staged.duration_seconds,
                "width": staged.width,
                "height": staged.height,
            })
        else:
            ref = str(item.source_media_ref or "").strip()
            _safe_dubbing_video_ref(ref)
            async with materialize_media_ref(ref) as src_path:
                size_bytes = src_path.stat().st_size
                if size_bytes > SEED_AUDIO_MAX_VIDEO_BYTES:
                    raise HTTPException(413, localized_message("单集视频大小不能超过 200 MB"))
                duration, width, height = await probe_video_file(src_path)
            if duration > SEED_AUDIO_MAX_VIDEO_SECONDS + 0.4:
                raise HTTPException(
                    422,
                    localized_message("单集视频时长不能超过 360 秒（6 分钟），当前为 {p0} 秒", p0=round(duration, 1)),
                )
            staged_sources.append({
                "novel_id": None,
                "novel_name": None,
                "chapter_id": None,
                "episode_number": None,
                "episode_title": None,
                "source_media_ref": ref,
                "source_filename": (item.source_filename or Path(ref).name or "episode.mp4")[:255],
                "size_bytes": size_bytes,
                "duration_seconds": duration,
                "width": width,
                "height": height,
            })

    total_estimated = Decimal("0")
    per_source_estimates: list[Decimal] = []
    for src in staged_sources:
        est = compute_seed_audio_cost(max(0.1, float(src["duration_seconds"])), pricing, expected_type="drama_dubbing")
        per_source_estimates.append(est)
        total_estimated += est * Decimal(len(target_langs))

    user_id = ctx.user.id if ctx.user else None
    should_reserve_balance = is_platform_model(config) or getattr(config, "scope", None) != "team"
    reserve = total_estimated if should_reserve_balance else None
    await ensure_solvent(ctx.team_id, user_id, reserve=reserve)

    glossaries_json = [g.model_dump(exclude_none=True) for g in payload.glossaries] if payload.mode == "auto" else []
    include_opts = {
        "include_subtitles": bool(payload.include_subtitles and payload.mode == "auto"),
        "include_source_subtitles": bool(payload.include_source_subtitles and payload.mode == "auto"),
    }

    created_pairs: list[tuple[DramaDubbingTask, AiTask]] = []
    for idx, src in enumerate(staged_sources):
        est_cost = per_source_estimates[idx]
        for lang in target_langs:
            dubbing_id = uuid4()
            ai_task = await AiTask.create(
                task_type=AiTaskTypeEnum.drama_dubbing.value,
                status=TaskStatusEnum.pending.value,
                stage="queued",
                progress=0,
                request_params={
                    "dubbing_id": str(dubbing_id),
                    "novel_id": src["novel_id"] or 0,
                    "chapter_id": src["chapter_id"],
                    "target_language": lang,
                    "duration_seconds": src["duration_seconds"],
                    "model_config_id": config.id,
                    "team_id": ctx.team_id,
                    "user_id": user_id,
                },
            )
            row = await DramaDubbingTask.create(
                id=dubbing_id,
                status=TaskStatusEnum.pending.value,
                stage="queued",
                progress=0,
                novel_id=src["novel_id"],
                novel_name=src["novel_name"],
                chapter_id=src["chapter_id"],
                episode_number=src["episode_number"],
                episode_title=src["episode_title"],
                source_filename=src["source_filename"],
                source_media_ref=src["source_media_ref"],
                source_size_bytes=src["size_bytes"],
                source_duration_seconds=src["duration_seconds"],
                source_width=src["width"],
                source_height=src["height"],
                target_language=lang,
                mode=payload.mode,
                dialogue_enhancement=payload.dialogue_enhancement,
                output_format=payload.output_format,
                sample_rate=payload.sample_rate,
                custom_subtitle_ref=payload.custom_subtitle_ref if payload.mode == "custom_subtitle" else None,
                glossaries=glossaries_json,
                include_options=include_opts,
                model_config_id=config.id,
                model_name=config.name,
                ai_task_id=ai_task.id,
                estimated_cost=est_cost,
                pricing_snapshot=pricing,
                team_id=ctx.team_id,
                user_id=user_id,
            )
            created_pairs.append((row, ai_task))
    return created_pairs


def _scope_query(ctx: AuthContext):
    query = DramaDubbingTask.all()
    if auth_disabled() or ctx.user is None:
        return query
    if ctx.is_super_admin and ctx.team_id is None:
        return query
    if ctx.team_id is not None:
        return query.filter(team_id=ctx.team_id)
    return query.filter(user_id=ctx.user.id)


def describe_dubbing_task(row: DramaDubbingTask) -> DubbingTaskOut:
    poster_ref = row.result_video_ref or row.source_media_ref
    poster_url, poster_thumbnail_url = resolve_erasure_poster_pair(poster_ref)
    if not poster_thumbnail_url and row.result_video_ref:
        poster_url, poster_thumbnail_url = resolve_erasure_poster_pair(row.source_media_ref)

    tid = str(row.id)
    return DubbingTaskOut(
        id=row.id,
        status=row.status,
        stage=row.stage,
        progress=row.progress,
        novel_id=row.novel_id,
        novel_name=row.novel_name,
        chapter_id=row.chapter_id,
        episode_number=row.episode_number,
        episode_title=row.episode_title,
        source_filename=row.source_filename,
        source_url=resolve_media_url(row.source_media_ref) or row.source_media_ref,
        poster_url=poster_url,
        poster_thumbnail_url=poster_thumbnail_url,
        source_size_bytes=row.source_size_bytes,
        source_duration_seconds=row.source_duration_seconds,
        source_width=row.source_width,
        source_height=row.source_height,
        target_language=row.target_language,
        target_language_label=language_label(row.target_language),
        mode=row.mode,
        dialogue_enhancement=row.dialogue_enhancement,
        output_format=row.output_format,
        sample_rate=row.sample_rate,
        glossaries=list(row.glossaries or []),
        result_video_url=resolve_media_url(row.result_video_ref) if row.result_video_ref else None,
        result_audio_url=resolve_media_url(row.result_audio_ref) if row.result_audio_ref else None,
        result_subtitle_url=resolve_media_url(row.result_subtitle_ref) if row.result_subtitle_ref else None,
        result_source_subtitle_url=resolve_media_url(row.result_source_subtitle_ref) if row.result_source_subtitle_ref else None,
        download_video_url=f"/api/drama-dubbing/tasks/{tid}/download?artifact=video" if row.result_video_ref else None,
        download_audio_url=f"/api/drama-dubbing/tasks/{tid}/download?artifact=audio" if row.result_audio_ref else None,
        download_subtitle_url=f"/api/drama-dubbing/tasks/{tid}/download?artifact=subtitle" if row.result_subtitle_ref else None,
        download_source_subtitle_url=(
            f"/api/drama-dubbing/tasks/{tid}/download?artifact=source_subtitle" if row.result_source_subtitle_ref else None
        ),
        model_config_id=row.model_config_id,
        model_name=row.model_name,
        estimated_cost=format(Decimal(str(row.estimated_cost or 0)), ".4f"),
        actual_cost=format(Decimal(str(row.actual_cost)), ".4f") if row.actual_cost is not None else None,
        error_message=row.error_message,
        created_at=row.created_at,
        updated_at=row.updated_at,
        finished_at=row.finished_at,
    )


async def list_dubbing_tasks(
    ctx: AuthContext,
    *,
    target_language: str | None = None,
    novel_id: int | None = None,
    page: int = 1,
    page_size: int = 20,
) -> dict[str, Any]:
    query = _scope_query(ctx)
    if target_language and target_language.strip():
        query = query.filter(target_language=target_language.strip())
    if novel_id is not None:
        query = query.filter(novel_id=novel_id)
    total = await query.count()
    rows = await query.order_by("-created_at").offset((page - 1) * page_size).limit(page_size)
    return {
        "items": [describe_dubbing_task(row) for row in rows],
        "pagination": {
            "total": total,
            "page": page,
            "page_size": page_size,
            "pages": math.ceil(total / page_size) if total else 0,
        },
    }


async def get_dubbing_task(task_id: UUID, ctx: AuthContext) -> DramaDubbingTask:
    row = await _scope_query(ctx).filter(id=task_id).first()
    if row is None:
        raise HTTPException(404, localized_message("短剧翻译任务不存在或无权访问"))
    return row


async def delete_dubbing_task(task_id: UUID, ctx: AuthContext) -> None:
    row = await get_dubbing_task(task_id, ctx)
    if row.status in {TaskStatusEnum.queued.value, TaskStatusEnum.pending.value, TaskStatusEnum.running.value}:
        if row.ai_task_id:
            await AiTask.filter(id=row.ai_task_id).update(status=TaskStatusEnum.cancelled.value)
    refs_to_cleanup: list[str] = [
        ref
        for ref in (
            row.result_video_ref,
            row.result_audio_ref,
            row.result_subtitle_ref,
            row.result_subtitle_jsonl_ref,
            row.result_source_subtitle_ref,
            row.result_source_subtitle_jsonl_ref,
        )
        if ref
    ]
    # Only delete source_media_ref if no other batch task shares the same source file
    if row.source_media_ref:
        shared = await DramaDubbingTask.filter(source_media_ref=row.source_media_ref).exclude(id=row.id).exists()
        if not shared:
            refs_to_cleanup.append(row.source_media_ref)
    if row.custom_subtitle_ref:
        shared_sub = await DramaDubbingTask.filter(custom_subtitle_ref=row.custom_subtitle_ref).exclude(id=row.id).exists()
        if not shared_sub:
            refs_to_cleanup.append(row.custom_subtitle_ref)
    await row.delete()
    for ref in refs_to_cleanup:
        await enqueue_media(ref, row.team_id)


def _audio_ext_and_mime(fmt: str) -> tuple[str, str]:
    if fmt == "mp3":
        return ".mp3", "audio/mpeg"
    if fmt == "ogg_opus":
        return ".ogg", "audio/ogg"
    return ".wav", "audio/wav"


class DramaDubbingTaskHandler(BaseTaskHandler):
    """Execute SeedAudio-1.5 `role=dubbing_video` multi-language translation & voice-cloned dubbing."""

    def timeout_seconds(self, request_params: dict) -> int:
        return 1800

    async def execute(self, request_params: dict) -> dict:
        row = await DramaDubbingTask.get(id=request_params["dubbing_id"])
        ai_task_id = str(row.ai_task_id)

        async def _update(pct: int, stage: str, *, status: int = TaskStatusEnum.running.value) -> None:
            await DramaDubbingTask.filter(id=row.id).update(status=status, stage=stage, progress=pct)
            await AiTask.filter(id=ai_task_id).update(stage=stage, progress=pct)

        try:
            config = await ai_model_config_controller.get_active(
                AiTaskTypeEnum.drama_dubbing.value,
                row.model_config_id,
                team_id=row.team_id,
            )
            await _update(8, "uploading")

            async with materialize_media_ref(row.source_media_ref) as src_path:
                orig_ext = src_path.suffix.lower() if src_path.suffix.lower() in {".mp4", ".mov"} else ".mp4"
                async with prepare_seed_audio_video(src_path) as prepared:
                    video_input_url = await resolve_seed_input_url(config, row.team_id, prepared.provider_path)
                    dubbing_cfg: dict[str, Any] = {
                        "target_language": row.target_language,
                        "dialogue_enhancement": row.dialogue_enhancement or "medium",
                    }
                    include_list: list[str] = ["video_url"]
                    inc_opts = row.include_options if isinstance(row.include_options, dict) else {}

                    if row.mode == "custom_subtitle" and row.custom_subtitle_ref:
                        sub_url = await resolve_seed_input_url(config, row.team_id, row.custom_subtitle_ref)
                        dubbing_cfg["custom_subtitle"] = {"format": "srt", "url": sub_url}
                    else:
                        if row.glossaries:
                            dubbing_cfg["glossaries"] = list(row.glossaries)[:SEED_AUDIO_MAX_GLOSSARIES]
                        if inc_opts.get("include_subtitles", True):
                            include_list.append("subtitles.srt")
                        if inc_opts.get("include_source_subtitles", True):
                            include_list.append("subtitles_source.srt")

                    # Per official SeedAudio-1.5 spec: dubbing mode accepts ONLY `dubbing_video` in content
                    # and ONLY `sample_rate` in `audio_config` (no text, no reference_audio, no speech/loudness/pitch rate).
                    ark_payload: dict[str, Any] = {
                        "content": [
                            {
                                "type": "video_url",
                                "role": "dubbing_video",
                                "video_url": {"url": video_input_url},
                            }
                        ],
                        "output_format": row.output_format or "wav",
                        "include": include_list,
                        "audio_config": {"sample_rate": int(row.sample_rate or 44100)},
                        "dubbing_config": dubbing_cfg,
                    }

                    await _update(15, "submitting")
                    result = await seed_audio_client.execute(
                        config=config,
                        payload=ark_payload,
                        billing_type="drama_dubbing",
                        task_type=AiTaskTypeEnum.drama_dubbing,
                        ai_task_id=ai_task_id,
                        request_key=row.id,
                        novel_id=row.novel_id or 0,
                        team_id=row.team_id,
                        user_id=row.user_id,
                        fallback_duration_seconds=prepared.original_duration,
                        on_progress=_update,
                    )

                    await _update(90, "saving")
                    from services.oss import should_keep_cat_media_local

                    keep_local = should_keep_cat_media_local(
                        is_cat_media_model(config) or is_platform_model(config)
                    )
                    base_prefix = f"drama-dubbing/results/{row.team_id or 0}/{row.id}"
                    out_video_path, video_bytes = await finalize_seed_video_output(
                        prepared,
                        result_video_url=result.video_url,
                        result_audio_url=result.audio_url,
                        output_ext=orig_ext,
                    )
                    try:
                        video_mime = "video/quicktime" if orig_ext == ".mov" else "video/mp4"
                        result_video_ref = await store_media_file(
                            out_video_path,
                            f"{base_prefix}-video{orig_ext}",
                            video_mime,
                            keep_local=keep_local,
                        )
                        await try_extract_erasure_poster(out_video_path, result_video_ref, str(row.id))
                    finally:
                        out_video_path.unlink(missing_ok=True)

            result_audio_ref: str | None = None
            if result.audio_url:
                audio_ext, audio_mime = _audio_ext_and_mime(row.output_format)
                aud_tmp, _ = await download_remote_file(result.audio_url, suffix=audio_ext)
                try:
                    result_audio_ref = await store_media_file(
                        aud_tmp,
                        f"{base_prefix}-audio{audio_ext}",
                        audio_mime,
                        keep_local=keep_local,
                    )
                finally:
                    aud_tmp.unlink(missing_ok=True)

            async def _save_optional(remote_url: str | None, suffix: str, mime: str) -> str | None:
                if not remote_url:
                    return None
                tmp, _ = await download_remote_file(remote_url, suffix=suffix)
                try:
                    return await store_media_file(tmp, f"{base_prefix}{suffix}", mime, keep_local=keep_local)
                finally:
                    tmp.unlink(missing_ok=True)

            result_sub_ref = await _save_optional(result.subtitle_srt_url, "-target.srt", "application/x-subrip")
            result_sub_jsonl_ref = await _save_optional(result.subtitle_jsonl_url, "-target.jsonl", "application/json")
            result_src_sub_ref = await _save_optional(result.source_subtitle_srt_url, "-source.srt", "application/x-subrip")
            result_src_jsonl_ref = await _save_optional(result.source_subtitle_jsonl_url, "-source.jsonl", "application/json")

            finished_at = datetime.now(timezone.utc)
            await DramaDubbingTask.filter(id=row.id).update(
                status=TaskStatusEnum.completed.value,
                stage="completed",
                progress=100,
                provider_task_id=result.provider_id,
                result_video_ref=result_video_ref,
                result_video_size_bytes=video_bytes,
                result_audio_ref=result_audio_ref,
                result_subtitle_ref=result_sub_ref,
                result_subtitle_jsonl_ref=result_sub_jsonl_ref,
                result_source_subtitle_ref=result_src_sub_ref,
                result_source_subtitle_jsonl_ref=result_src_jsonl_ref,
                actual_duration_ms=result.final_duration_ms or result.duration_ms,
                actual_cost=result.actual_cost,
                finished_at=finished_at,
            )
            return {
                "dubbing_id": str(row.id),
                "source_media_ref": row.source_media_ref,
                "result_video_ref": result_video_ref,
                "result_audio_ref": result_audio_ref,
                "result_subtitle_ref": result_sub_ref,
                "result_source_subtitle_ref": result_src_sub_ref,
                "url": result_video_ref,
                "actual_cost": float(result.actual_cost or 0),
            }
        except Exception as exc:
            message = str(exc.detail) if hasattr(exc, "detail") else str(exc) or localized_message("短剧出海翻译失败")
            await DramaDubbingTask.filter(id=row.id).update(
                status=TaskStatusEnum.failed.value,
                stage="failed",
                error_message=message[:500],
                finished_at=datetime.now(timezone.utc),
            )
            raise
