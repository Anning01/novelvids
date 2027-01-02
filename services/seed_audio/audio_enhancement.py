"""SeedAudio-1.5 audio enhancement (TV2A / TAV2A): draft builder, manual & automatic post-video workflow."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import logging
from pathlib import Path
from typing import Any

from fastapi import HTTPException

from auth.deps import AuthContext
from controllers.config import ai_model_config_controller
from models.agent_operation import AgentOperation
from models.ai_task import AiTask
from models.asset import Asset
from models.audio_reference import AudioReference
from models.config import AiModelConfig
from models.novel import Novel
from models.scene import Scene
from models.video import Video
from prompts.seed_audio import build_seed_audio_enhancement_script
from schemas.drama_dubbing import (
    AudioEnhancementActiveTaskOut,
    AudioEnhancementDraftOut,
    AudioEnhancementVersionOut,
    AudioEnhancementVoiceRefOut,
    SeedAudioModelOption,
    VideoAudioEnhanceIn,
)
from schemas.video_defaults import AutoAudioEnhancement
from services.ai_task_executor import BaseTaskHandler, ai_task_executor
from services.audio_references import audio_reference_accessible
from services.balance import ensure_solvent
from services.billing.platform import estimate_platform_cost, is_platform_model
from services.billing.pricing import validate_seed_audio_pricing
from services.creation_objects import project_write
from services.language import configured_language
from services.model_resolution import resolve_scope_configs
from models.usage_record import ModelUsageRecord
from services.oss import normalize_media_url, resolve_media_url
from services.seed_audio.constants import SEED_AUDIO_MAX_REFERENCE_AUDIOS
from services.seed_audio.media import (
    finalize_seed_video_output,
    materialize_media_ref,
    prepare_seed_audio_video,
    resolve_seed_input_url,
)
from services.seed_audio.provider import seed_audio_client
from services.video_erasure.service import store_media_file, try_extract_erasure_poster
from utils.image_protocol import is_cat_media_model
from utils.enums import AiTaskTypeEnum, AssetTypeEnum, TaskStatusEnum
from utils.messages import localized_message

logger = logging.getLogger(__name__)

KEY = "followup:auto_audio_enhancement"
CONFIG_FIELDS = ("id", "model", "base_url", "api_protocol", "scope", "team_id", "pricing")


def _valid_audio_enhancement_config(config: AiModelConfig) -> bool:
    if config.api_protocol not in {"novelvids", "volcengine_ark", "volcengine_seed_audio"}:
        return False
    try:
        validate_seed_audio_pricing(config.pricing, expected_type="audio_enhancement")
    except ValueError:
        return False
    return True


def to_seed_audio_model_option(config: AiModelConfig, *, expected_type: str) -> SeedAudioModelOption:
    pricing = validate_seed_audio_pricing(config.pricing, expected_type=expected_type)
    ppm = float(pricing["price_per_minute"])
    discount = float(pricing.get("discount", 1.0))
    effective_ppm = round(ppm * discount, 6)
    return SeedAudioModelOption(
        id=config.id,
        name=config.name,
        model=config.model,
        price_per_minute=effective_ppm,
        price_per_second=round(effective_ppm / 60.0, 6),
        discount=discount,
        currency=str(pricing.get("currency") or "CNY"),
        group_id=getattr(config, "group_id", None),
        group_key=getattr(config, "group_key", None),
        group_name=getattr(config, "group_name", None),
        group_description=getattr(config, "group_description", None),
        group_multiplier=getattr(config, "group_multiplier", None),
        is_default=bool(getattr(config, "is_default", False)),
        sort_order=getattr(config, "sort_order", None),
        popularity_tag=getattr(config, "popularity_tag", None),
    )


async def list_audio_enhancement_models(ctx: AuthContext) -> list[SeedAudioModelOption]:
    configs = await resolve_scope_configs(
        AiTaskTypeEnum.audio_enhancement.value,
        team_id=ctx.team_id,
        capability_filter=_valid_audio_enhancement_config,
    )
    return [to_seed_audio_model_option(cfg, expected_type="audio_enhancement") for cfg in configs]


def audio_configuration_snapshot(config: AiModelConfig) -> dict[str, Any]:
    return {key: getattr(config, key, None) for key in CONFIG_FIELDS}


async def resolve_audio_enhancement_config(model_config_id: int | None, team_id: int | None) -> AiModelConfig:
    configs = await resolve_scope_configs(
        AiTaskTypeEnum.audio_enhancement.value,
        team_id=team_id,
        capability_filter=_valid_audio_enhancement_config,
    )
    if not configs:
        raise HTTPException(400, localized_message("当前未配置或未启用 SeedAudio-1.5 音频增强模型"))
    if model_config_id is None:
        return configs[0]
    matched = next((item for item in configs if item.id == model_config_id), None)
    if matched is None:
        raise HTTPException(400, localized_message("所选音频增强模型不可用或已停用"))
    return matched


async def audio_enhancement_snapshot(request: AutoAudioEnhancement, team_id: int | None) -> dict[str, Any]:
    config = await resolve_audio_enhancement_config(request.model_config_id, team_id)
    return audio_configuration_snapshot(config)


async def _collect_video_voice_bindings(video: Video, scene: Scene, novel: Novel | None) -> list[dict[str, Any]]:
    """Collect up to 6 voice references (`reference_id`, `nickname`, `subjects`, `audio_url`) for a video."""
    meta = video.metadata if isinstance(video.metadata, dict) else {}
    saved_refs = meta.get("voice_references")
    team_id = novel.team_id if novel else meta.get("team_id")
    raw_user_id = meta.get("user_id")
    created_by = raw_user_id if isinstance(raw_user_id, int) else (getattr(novel, "created_by", None) if novel else None)

    candidates: list[tuple[int, str, list[str]]] = []
    seen_ids: set[int] = set()
    if isinstance(saved_refs, list):
        for entry in saved_refs:
            if not isinstance(entry, dict):
                continue
            try:
                ref_id = int(entry.get("reference_id") or 0)
            except (TypeError, ValueError):
                continue
            if ref_id <= 0 or ref_id in seen_ids:
                continue
            seen_ids.add(ref_id)
            subjects = [str(s).strip() for s in (entry.get("subjects") or []) if str(s).strip()]
            nickname = str(entry.get("nickname") or "").strip()
            candidates.append((ref_id, nickname, subjects))

    if not candidates and novel is not None:
        if novel.narrator_audio_reference_id:
            try:
                nid = int(novel.narrator_audio_reference_id)
                if nid > 0:
                    seen_ids.add(nid)
                    candidates.append((nid, "旁白", ["旁白"]))
            except (TypeError, ValueError):
                pass
        def _asset_voice_id(asset_obj: Asset) -> int:
            ameta = asset_obj.metadata if isinstance(asset_obj.metadata, dict) else {}
            try:
                return int(ameta.get("voice_reference_id") or 0)
            except (TypeError, ValueError):
                return 0

        for asset in await scene.assets.all():
            if asset.asset_type == AssetTypeEnum.person.value:
                rid = _asset_voice_id(asset)
                if rid > 0 and rid not in seen_ids:
                    seen_ids.add(rid)
                    candidates.append((rid, asset.canonical_name, [asset.canonical_name]))
        if len(candidates) < SEED_AUDIO_MAX_REFERENCE_AUDIOS:
            person_assets = await Asset.filter(
                novel_id=novel.id,
                asset_type=AssetTypeEnum.person.value,
            )
            prompt_text = f"{meta.get('source_prompt') or ''}\n{scene.prompt or ''}"
            for asset in person_assets:
                rid = _asset_voice_id(asset)
                if rid <= 0 or rid in seen_ids:
                    continue
                if asset.canonical_name and asset.canonical_name in prompt_text:
                    seen_ids.add(rid)
                    candidates.append((rid, asset.canonical_name, [asset.canonical_name]))

    if not candidates:
        return []

    ref_rows: dict[int, AudioReference] = {}
    for row in await AudioReference.filter(id__in=[cid for cid, _, _ in candidates]):
        if not (row.audio_url or "").strip():
            continue
        if await audio_reference_accessible(row, team_id=team_id, created_by=created_by):
            ref_rows[row.id] = row
    bindings: list[dict[str, Any]] = []
    for ref_id, nickname, subjects in candidates:
        row = ref_rows.get(ref_id)
        if row is None:
            continue
        bindings.append({
            "reference_id": row.id,
            "nickname": nickname or row.nickname,
            "subjects": subjects,
            "audio_url": row.audio_url,
        })
        if len(bindings) >= SEED_AUDIO_MAX_REFERENCE_AUDIOS:
            break
    return bindings


def _select_preserved_prompt(video: Video, scene: Scene) -> str:
    """Pick the richest preserved text prompt so spoken dialogue is never inferred via ASR."""
    meta = video.metadata if isinstance(video.metadata, dict) else {}
    vreq = meta.get("video_request") if isinstance(meta.get("video_request"), dict) else {}
    for candidate in (
        meta.get("source_prompt"),
        meta.get("generation_prompt"),
        vreq.get("prompt"),
        scene.prompt,
        scene.description,
    ):
        if isinstance(candidate, str) and candidate.strip():
            return candidate.strip()
    return ""


async def _resolve_root_source_video(video: Video) -> Video:
    """Walk back to the unenhanced root video of the scene so re-enhancement always starts from clean video."""
    meta = video.metadata if isinstance(video.metadata, dict) else {}
    raw_root_id = meta.get("audio_enhancement_source_video_id")
    try:
        root_id = int(raw_root_id or 0)
    except (TypeError, ValueError):
        root_id = 0
    if root_id > 0 and root_id != video.id:
        root = await Video.get_or_none(id=root_id, scene_id=video.scene_id)
        if root is not None:
            return root
    return video


def _current_scene_video_id(scene: Scene, scene_videos: list[Video], fallback_id: int) -> int:
    smeta = scene.metadata if isinstance(scene.metadata, dict) else {}
    raw_chosen = smeta.get("current_video_id") or (
        (smeta.get("workbench") if isinstance(smeta.get("workbench"), dict) else {}) or {}
    ).get("activeVideoId")
    try:
        chosen = int(raw_chosen or 0)
    except (TypeError, ValueError):
        chosen = 0
    if chosen > 0 and any(v.id == chosen and v.status == TaskStatusEnum.completed.value and v.url for v in scene_videos):
        return chosen
    for v in reversed(scene_videos):
        if v.status == TaskStatusEnum.completed.value and v.url:
            return v.id
    return fallback_id


async def _collect_audio_enhancement_versions(
    root_source: Video,
    target_video: Video,
    scene: Scene,
) -> tuple[int, list[AudioEnhancementVersionOut], AudioEnhancementActiveTaskOut | None]:
    scene_videos = await Video.filter(scene_id=scene.id).order_by("id")
    current_id = _current_scene_video_id(scene, scene_videos, target_video.id)
    versions: list[AudioEnhancementVersionOut] = []
    for item in scene_videos:
        imeta = item.metadata if isinstance(item.metadata, dict) else {}
        is_orig = item.id == root_source.id
        try:
            src_id = int(imeta.get("audio_enhancement_source_video_id") or 0)
        except (TypeError, ValueError):
            src_id = 0
        if not is_orig and src_id != root_source.id:
            continue
        if item.status != TaskStatusEnum.completed.value or not (item.url or "").strip():
            continue
        poster_raw = imeta.get("poster_thumbnail_url") or imeta.get("poster_url")
        raw_cost = imeta.get("actual_cost")
        actual_cost = float(raw_cost) if isinstance(raw_cost, (int, float)) else None
        versions.append(
            AudioEnhancementVersionOut(
                video_id=item.id,
                is_original=is_orig,
                applied_to_scene=(item.id == current_id),
                status=int(item.status),
                url=resolve_media_url(item.url),
                poster_url=resolve_media_url(poster_raw) if isinstance(poster_raw, str) and poster_raw else None,
                prompt=str(imeta.get("audio_enhancement_prompt") or "") or None,
                output_format=str(imeta.get("audio_enhancement_output_format") or "") or None,
                actual_cost=actual_cost,
                created_at=item.created_at,
            )
        )

    active_task: AudioEnhancementActiveTaskOut | None = None
    for candidate in (root_source, target_video):
        cmeta = candidate.metadata if isinstance(candidate.metadata, dict) else {}
        state = cmeta.get("auto_audio_enhancement")
        if not isinstance(state, dict):
            continue
        tid = str(state.get("task_id") or "").strip()
        stage = str(state.get("stage") or "").strip()
        if stage in {"enhancing", "waiting_video"} and tid:
            task_row = await AiTask.get_or_none(id=tid)
            if task_row and task_row.status in {1, 2, 6}:
                active_task = AudioEnhancementActiveTaskOut(
                    task_id=tid,
                    stage=str(task_row.stage or "enhancing"),
                    progress=int(task_row.progress or 15),
                )
                break
        elif stage == "failed":
            active_task = AudioEnhancementActiveTaskOut(
                task_id=tid,
                stage="failed",
                progress=0,
                error=str(state.get("error") or "") or None,
            )
    return current_id, versions, active_task


async def build_video_audio_enhancement_draft(video_id: int, ctx: AuthContext) -> AudioEnhancementDraftOut:
    video = await Video.get_or_none(id=video_id).select_related("scene__chapter__novel")
    if video is None:
        raise HTTPException(404, localized_message("视频记录不存在"))
    scene = video.scene
    novel = scene.chapter.novel
    root_source = await _resolve_root_source_video(video)
    meta = video.metadata if isinstance(video.metadata, dict) else {}
    root_meta = root_source.metadata if isinstance(root_source.metadata, dict) else {}
    duration = float(meta.get("duration") or root_meta.get("duration") or scene.duration or 6.0)
    lang = str(meta.get("prompt_language") or root_meta.get("prompt_language") or await configured_language() or "zh")
    source_prompt = _select_preserved_prompt(root_source, scene) or _select_preserved_prompt(video, scene)
    bindings = await _collect_video_voice_bindings(root_source, scene, novel)
    if not bindings and root_source.id != video.id:
        bindings = await _collect_video_voice_bindings(video, scene, novel)
    default_prompt = build_seed_audio_enhancement_script(
        source_prompt,
        duration_seconds=duration,
        voice_bindings=bindings,
        language=lang,
    )
    models = await list_audio_enhancement_models(ctx)
    current_id, versions, active_task = await _collect_audio_enhancement_versions(root_source, video, scene)
    voice_out = [
        AudioEnhancementVoiceRefOut(
            tag=f"@音频{idx}",
            nickname=item["nickname"],
            subjects=item["subjects"],
        )
        for idx, item in enumerate(bindings, start=1)
    ]
    return AudioEnhancementDraftOut(
        video_id=video.id,
        root_source_video_id=root_source.id,
        scene_id=scene.id,
        current_scene_video_id=current_id,
        duration_seconds=duration,
        default_prompt=default_prompt,
        source_prompt=source_prompt,
        voice_references=voice_out,
        models=models,
        versions=versions,
        active_task=active_task,
    )


async def enhance_existing_video_audio(
    video_id: int,
    payload: VideoAudioEnhanceIn,
    ctx: AuthContext,
    *,
    origin_task_id: str | None = None,
) -> tuple[Video, AiTask]:
    video = await Video.get_or_none(id=video_id).select_related("scene__chapter__novel")
    if video is None:
        raise HTTPException(404, localized_message("视频记录不存在"))
    if video.status != TaskStatusEnum.completed.value or not (video.url or "").strip():
        raise HTTPException(409, localized_message("请等待视频生成完成后再执行音频增强"))

    scene = video.scene
    novel = scene.chapter.novel
    root_source = await _resolve_root_source_video(video)
    team_id = novel.team_id if novel.team_id is not None else ctx.team_id
    user_id = ctx.user.id if ctx.user else (root_source.metadata or {}).get("user_id")
    config = await resolve_audio_enhancement_config(payload.model_config_id, team_id)

    root_meta = dict(root_source.metadata or {})
    meta = dict(video.metadata or {})
    for check_meta in (root_meta, meta):
        active_state = check_meta.get("auto_audio_enhancement")
        if isinstance(active_state, dict) and active_state.get("stage") in {"enhancing"} and origin_task_id is None:
            existing_tid = active_state.get("task_id")
            if existing_tid:
                existing_task = await AiTask.get_or_none(id=existing_tid)
                if existing_task and existing_task.status in {1, 2, 6}:
                    raise HTTPException(409, localized_message("当前视频正在执行音频增强，请稍候"))

    duration = float(root_meta.get("duration") or meta.get("duration") or scene.duration or 6.0)
    should_reserve_balance = is_platform_model(config) or getattr(config, "scope", None) != "team"
    reserve = (
        estimate_platform_cost(config, "audio_enhancement", {"duration_seconds": duration})
        if should_reserve_balance
        else None
    )
    await ensure_solvent(team_id, user_id, reserve=reserve)

    raw_video_ref = (
        normalize_media_url(str(root_meta.get("raw_video_url") or root_source.url))
        or str(root_meta.get("raw_video_url") or root_source.url)
    )
    bindings = await _collect_video_voice_bindings(root_source, scene, novel)
    if not bindings and root_source.id != video.id:
        bindings = await _collect_video_voice_bindings(video, scene, novel)
    request_params = {
        "novel_id": novel.id,
        "chapter_id": scene.chapter_id,
        "scene_id": scene.id,
        "video_id": root_source.id,
        "trigger_video_id": video.id,
        "team_id": team_id,
        "user_id": user_id,
        "model_config_id": config.id,
        "prompt": payload.prompt.strip(),
        "output_format": payload.output_format,
        "sample_rate": payload.sample_rate,
        "loudness_rate": payload.loudness_rate,
        "pitch_rate": payload.pitch_rate,
        "source_media_ref": raw_video_ref,
        "duration_seconds": duration,
        "voice_bindings": bindings,
        **({"origin_task_id": str(origin_task_id)} if origin_task_id else {}),
    }

    enhancing_state = {
        "stage": "enhancing",
        "model_config_id": config.id,
    }
    async with project_write(novel.id) as db:
        ai_task = await AiTask.create(
            task_type=AiTaskTypeEnum.audio_enhancement.value,
            status=TaskStatusEnum.pending.value,
            stage="queued",
            progress=5,
            request_params=request_params,
            using_db=db,
        )
        enhancing_state = {**enhancing_state, "task_id": str(ai_task.id)}
        root_source.metadata = {
            **root_meta,
            "auto_audio_enhancement": enhancing_state,
        }
        await root_source.save(using_db=db, update_fields=["metadata", "updated_at"])
        if video.id != root_source.id:
            video.metadata = {
                **meta,
                "auto_audio_enhancement": enhancing_state,
            }
            await video.save(using_db=db, update_fields=["metadata", "updated_at"])
    return video, ai_task


class AudioEnhancementTaskHandler(BaseTaskHandler):
    """Execute SeedAudio-1.5 TV2A/TAV2A audio enhancement and replace `video.url` in-place."""

    def timeout_seconds(self, request_params: dict) -> int:
        if "erasure_id" in (request_params or {}):
            duration = float(request_params.get("duration_seconds") or 60)
            return max(1500, min(3600, int(duration * 12)))
        return 1500

    async def execute(self, request_params: dict) -> dict:
        if "erasure_id" in (request_params or {}):
            from services.video_erasure.enhancers import standalone_audio_enhancement_executor
            return await standalone_audio_enhancement_executor.execute(request_params)
        video_id = int(request_params["video_id"])
        novel_id = int(request_params["novel_id"])
        team_id = request_params.get("team_id")
        user_id = request_params.get("user_id")
        video = await Video.get_or_none(id=video_id)
        if video is None:
            raise RuntimeError(localized_message("关联视频记录已被删除"))

        from services.ai_task_executor import current_task_id
        ai_task_id = str(current_task_id.get() or "")

        try:
            config = await ai_model_config_controller.get_active(
                AiTaskTypeEnum.audio_enhancement.value,
                request_params.get("model_config_id"),
                team_id=team_id,
            )
            source_ref = str(request_params.get("source_media_ref") or (video.metadata or {}).get("raw_video_url") or video.url)
            prompt_text = str(request_params.get("prompt") or "").strip()
            bindings = request_params.get("voice_bindings") if isinstance(request_params.get("voice_bindings"), list) else []

            async def _on_progress(pct: int, stage: str) -> None:
                if ai_task_id:
                    await AiTask.filter(id=ai_task_id).update(progress=pct, stage=stage)

            await _on_progress(10, "uploading")
            async with materialize_media_ref(source_ref) as src_path:
                orig_ext = src_path.suffix.lower() if src_path.suffix.lower() in {".mp4", ".mov"} else ".mp4"
                async with prepare_seed_audio_video(src_path) as prepared:
                    video_input_url = await resolve_seed_input_url(config, team_id, prepared.provider_path)
                    content: list[dict[str, Any]] = [
                        {"type": "text", "text": prompt_text},
                        {"type": "video_url", "role": "reference_video", "video_url": {"url": video_input_url}},
                    ]
                    for idx, item in enumerate(bindings[:SEED_AUDIO_MAX_REFERENCE_AUDIOS], start=1):
                        tag = f"@音频{idx}"
                        audio_ref = str(item.get("audio_url") or "").strip()
                        if not audio_ref or tag not in prompt_text:
                            # Keep positional indexing exact when higher tags are used
                            higher_used = any(
                                f"@音频{later}" in prompt_text
                                for later in range(idx, min(len(bindings), SEED_AUDIO_MAX_REFERENCE_AUDIOS) + 1)
                            )
                            if not audio_ref or not higher_used:
                                continue
                        resolved_audio = await resolve_seed_input_url(config, team_id, audio_ref)
                        content.append({
                            "type": "audio_url",
                            "role": "reference_audio",
                            "audio_url": {"url": resolved_audio},
                        })

                    audio_cfg: dict[str, Any] = {
                        "sample_rate": int(request_params.get("sample_rate") or 44100),
                    }
                    loudness = int(request_params.get("loudness_rate") or 0)
                    pitch = int(request_params.get("pitch_rate") or 0)
                    if loudness != 0:
                        audio_cfg["loudness_rate"] = loudness
                    if pitch != 0:
                        audio_cfg["pitch_rate"] = pitch

                    ark_payload: dict[str, Any] = {
                        "content": content,
                        "output_format": str(request_params.get("output_format") or "wav"),
                        "include": ["video_url"],
                        "audio_config": audio_cfg,
                    }

                    result = await seed_audio_client.execute(
                        config=config,
                        payload=ark_payload,
                        billing_type="audio_enhancement",
                        task_type=AiTaskTypeEnum.audio_enhancement,
                        ai_task_id=ai_task_id,
                        request_key=ai_task_id,
                        novel_id=novel_id,
                        video_id=video.id,
                        team_id=team_id,
                        user_id=user_id,
                        fallback_duration_seconds=prepared.original_duration,
                        on_progress=_on_progress,
                    )

                    await _on_progress(92, "saving")
                    out_path, size_bytes = await finalize_seed_video_output(
                        prepared,
                        result_video_url=result.video_url,
                        result_audio_url=result.audio_url,
                        output_ext=orig_ext,
                    )
                    try:
                        from services.oss import should_keep_cat_media_local

                        mime = "video/quicktime" if orig_ext == ".mov" else "video/mp4"
                        keep_local = should_keep_cat_media_local(
                            is_cat_media_model(config) or is_platform_model(config)
                        )
                        key = f"seed-audio/enhanced/{team_id or 0}/{video.id}-{ai_task_id[:8]}{orig_ext}"
                        enhanced_ref = await store_media_file(out_path, key, mime, keep_local=keep_local)
                        await try_extract_erasure_poster(out_path, enhanced_ref, f"ae-{video.id}")
                    finally:
                        out_path.unlink(missing_ok=True)

            trigger_video_id = int(request_params.get("trigger_video_id") or video.id)
            enhanced_video_id = video.id
            applied_to_scene = False
            async with project_write(novel_id) as db:
                fresh = await Video.filter(id=video.id).using_db(db).select_for_update().first()
                if fresh is not None:
                    meta = dict(fresh.metadata or {})
                    raw_saved = normalize_media_url(str(meta.get("raw_video_url") or fresh.url)) or source_ref
                    root_source_id = int(meta.get("audio_enhancement_source_video_id") or fresh.id)
                    inherited_keys = {
                        "poster_url",
                        "poster_thumbnail_url",
                        "first_frame_url",
                        "last_frame_url",
                        "ratio",
                        "aspect_ratio",
                        "width",
                        "height",
                        "fps",
                        "duration",
                        "resolution",
                        "source_prompt",
                        "generation_prompt",
                        "video_request",
                        "voice_references",
                        "prompt_language",
                        "team_id",
                        "user_id",
                    }
                    inherited_meta = {k: v for k, v in meta.items() if k in inherited_keys}
                    scene_row = await Scene.filter(id=fresh.scene_id).using_db(db).select_for_update().first()
                    smeta = dict(scene_row.metadata or {}) if scene_row and isinstance(scene_row.metadata, dict) else {}
                    raw_chosen = smeta.get("current_video_id") or (
                        (smeta.get("workbench") if isinstance(smeta.get("workbench"), dict) else {}) or {}
                    ).get("activeVideoId")
                    try:
                        chosen_id = int(raw_chosen or 0)
                    except (TypeError, ValueError):
                        chosen_id = 0
                    current_vid = (
                        await Video.filter(id=chosen_id, scene_id=fresh.scene_id).using_db(db).first()
                        if chosen_id > 0
                        else await Video.filter(scene_id=fresh.scene_id, status=TaskStatusEnum.completed.value)
                        .using_db(db)
                        .order_by("-id")
                        .first()
                    )
                    current_root = (
                        int((current_vid.metadata or {}).get("audio_enhancement_source_video_id") or current_vid.id)
                        if current_vid is not None
                        else root_source_id
                    )
                    same_source = current_vid is None or current_root == root_source_id

                    enhanced_video = await Video.create(
                        using_db=db,
                        scene_id=fresh.scene_id,
                        model_type=fresh.model_type,
                        status=TaskStatusEnum.completed.value,
                        url=enhanced_ref,
                        metadata={
                            **inherited_meta,
                            "raw_video_url": raw_saved,
                            "size_bytes": size_bytes,
                            "audio_enhanced": True,
                            "audio_enhancement_task_id": ai_task_id,
                            "audio_enhancement_source_video_id": root_source_id,
                            "audio_enhancement_parent_video_id": fresh.id,
                            "audio_enhancement_prompt": prompt_text,
                            "audio_enhancement_output_format": str(request_params.get("output_format") or "wav"),
                            "actual_cost": float(result.actual_cost or 0),
                        },
                    )
                    enhanced_video_id = enhanced_video.id
                    if same_source and scene_row is not None:
                        scene_row.metadata = {**smeta, "current_video_id": enhanced_video.id}
                        await scene_row.save(using_db=db, update_fields=["metadata", "updated_at"])
                        applied_to_scene = True

                    completion_state = {
                        "stage": "completed",
                        "task_id": ai_task_id,
                        "result_video_id": enhanced_video.id,
                        "applied_to_scene": applied_to_scene,
                        "result_url": enhanced_ref,
                        "actual_cost": float(result.actual_cost or 0),
                    }
                    fresh.metadata = {
                        **meta,
                        "auto_audio_enhancement": completion_state,
                    }
                    await fresh.save(using_db=db, update_fields=["metadata", "updated_at"])

                    if trigger_video_id and trigger_video_id != fresh.id:
                        trig = await Video.filter(id=trigger_video_id).using_db(db).select_for_update().first()
                        if trig is not None:
                            trig.metadata = {
                                **(trig.metadata or {}),
                                "auto_audio_enhancement": completion_state,
                            }
                            await trig.save(using_db=db, update_fields=["metadata", "updated_at"])

                    if ai_task_id:
                        await ModelUsageRecord.filter(ai_task_id=ai_task_id).using_db(db).update(video_id=enhanced_video.id)

            return {
                "video_id": video.id,
                "result_video_id": enhanced_video_id,
                "applied_to_scene": applied_to_scene,
                "source_media_ref": source_ref,
                "result_media_ref": enhanced_ref,
                "url": enhanced_ref,
                "duration_ms": result.final_duration_ms or result.duration_ms,
                "actual_cost": float(result.actual_cost or 0),
            }
        except Exception as exc:
            err_text = str(exc.detail) if hasattr(exc, "detail") else str(exc) or localized_message("音频增强失败")
            trigger_video_id = int(request_params.get("trigger_video_id") or video.id)
            failed_state = {
                "stage": "failed",
                "task_id": ai_task_id,
                "error": err_text[:240],
            }
            async with project_write(novel_id) as db:
                fresh = await Video.filter(id=video.id).using_db(db).select_for_update().first()
                if fresh is not None:
                    fresh.metadata = {
                        **(fresh.metadata or {}),
                        "auto_audio_enhancement": failed_state,
                    }
                    await fresh.save(using_db=db, update_fields=["metadata", "updated_at"])
                if trigger_video_id and trigger_video_id != video.id:
                    trig = await Video.filter(id=trigger_video_id).using_db(db).select_for_update().first()
                    if trig is not None:
                        trig.metadata = {
                            **(trig.metadata or {}),
                            "auto_audio_enhancement": failed_state,
                        }
                        await trig.save(using_db=db, update_fields=["metadata", "updated_at"])
            raise


async def advance_auto_audio(operation: AgentOperation) -> tuple[dict[str, Any], bool]:
    """Advance automatic post-generation SeedAudio-1.5 enhancement one durable step at a time."""
    from services.video_enhancement.automatic import execution_context

    parent = await AiTask.get(id=operation.task_id)
    params = parent.request_params or {}
    video = await Video.get_or_none(id=params.get("video_id"))
    if video is None or parent.status in {4, 5} or video.status in {4, 5}:
        child_tid = (operation.result or {}).get("audio_task_id")
        if child_tid:
            from controllers.ai_task import ai_task_controller
            child_task = await AiTask.get_or_none(id=child_tid)
            if child_task and child_task.status in {1, 2, 6}:
                await ai_task_controller.cancel(child_task.id)
        return {"stage": "cancelled"}, True

    state = dict(operation.result or {})
    if video.status != 3 or (video.metadata or {}).get("billing_pending"):
        return state, False

    if state.get("audio_task_id"):
        child_task = await AiTask.get_or_none(id=state["audio_task_id"])
        if child_task is None:
            return {**state, "stage": "failed", "error": localized_message("音频增强子任务不存在")}, True
        if child_task.status in {1, 2, 6}:
            if child_task.status in {1, 6} and not ai_task_executor.is_executing(child_task.id):
                asyncio.create_task(ai_task_executor.run(child_task))
            return {**state, "stage": "enhancing"}, False
        if child_task.status == 3:
            resp = child_task.response_data or {}
            return {
                **state,
                "stage": "completed",
                "result_video_id": resp.get("result_video_id"),
                "applied_to_scene": resp.get("applied_to_scene"),
                "result_url": resp.get("url"),
                "actual_cost": resp.get("actual_cost"),
            }, True
        return {
            **state,
            "stage": "failed",
            "error": child_task.error_message or localized_message("音频增强失败"),
        }, True

    raw_auto = (params.get("video_request") or {}).get("auto_audio_enhancement")
    request = AutoAudioEnhancement.model_validate(raw_auto or {"enabled": True})
    ctx = await execution_context(params)
    draft = await build_video_audio_enhancement_draft(video.id, ctx)
    _, child_task = await enhance_existing_video_audio(
        video.id,
        VideoAudioEnhanceIn(
            model_config_id=request.model_config_id,
            prompt=draft.default_prompt,
            output_format=request.output_format,
            sample_rate=request.sample_rate,
        ),
        ctx,
        origin_task_id=str(parent.id),
    )
    asyncio.create_task(ai_task_executor.run(child_task))
    return {**state, "stage": "enhancing", "audio_task_id": str(child_task.id)}, False


class AutomaticAudioEnhancementRecovery:
    def __init__(self) -> None:
        self.jobs: dict[int, asyncio.Task] = {}

    async def start(self) -> None:
        await AgentOperation.filter(key=KEY, state="running", external=False).update(state="pending")

    async def step(self, operation: AgentOperation) -> None:
        if not await AgentOperation.filter(id=operation.id, state="pending").update(state="running"):
            return
        done = False
        try:
            result, done = await advance_auto_audio(operation)
        except asyncio.CancelledError:
            await AgentOperation.filter(id=operation.id).update(state="pending")
            raise
        except HTTPException as error:
            result = {**(operation.result or {}), "stage": "failed", "error": str(error.detail)}
            done = True
        except Exception as error:
            result = {
                **(operation.result or {}),
                "stage": "failed",
                "error": localized_message("自动音频增强未完成，可在视频预览区手动点击音频增强重试"),
                "error_type": type(error).__name__,
            }
            done = True

        parent = await AiTask.get(id=operation.task_id)
        try:
            async with project_write(parent.request_params["novel_id"]) as db:
                await AgentOperation.filter(id=operation.id).using_db(db).update(
                    state="completed" if done else "pending",
                    result=result,
                    updated_at=datetime.now(timezone.utc),
                )
                video = await Video.filter(id=parent.request_params.get("video_id")).using_db(db).select_for_update().first()
                if video:
                    video.metadata = {**(video.metadata or {}), "auto_audio_enhancement": result}
                    await video.save(using_db=db, update_fields=["metadata", "updated_at"])
        except BaseException:
            await AgentOperation.filter(id=operation.id, state="running").update(state="pending")
            raise

    async def collect(self) -> None:
        for job in self.jobs.values():
            if job.done() and not job.cancelled():
                job.exception()
        self.jobs = {key: job for key, job in self.jobs.items() if not job.done()}
        for row in await AgentOperation.filter(key=KEY, state="pending").order_by("updated_at").limit(20):
            if row.id not in self.jobs and len(self.jobs) < 2:
                self.jobs[row.id] = asyncio.create_task(self.step(row))

    async def stop(self) -> None:
        for job in self.jobs.values():
            job.cancel()
        await asyncio.gather(*self.jobs.values(), return_exceptions=True)


automatic_audio_enhancements = AutomaticAudioEnhancementRecovery()
