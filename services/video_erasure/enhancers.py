"""Standalone execution & settlement collaborators for video and audio enhancement tasks."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from decimal import Decimal
import logging
from pathlib import Path

import httpx

from controllers.config import ai_model_config_controller
from models.ai_task import AiTask
from models.config import AiModelConfig
from models.studio_call import StudioCall
from models.usage_record import ModelUsageRecord
from models.video_erasure import VideoErasureTask
from schemas.platform_billing import PlatformReceiptOut
from services.billing.platform import is_platform_model, settle_platform_call
from services.billing.recorder import _consume_team_balance, billing_recorder
from services.oss import oss
from utils.image_protocol import is_cat_media_model
from services.seed_audio.media import (
    finalize_seed_video_output,
    materialize_media_ref,
    prepare_seed_audio_video,
    resolve_seed_input_url,
)
from services.seed_audio.provider import seed_audio_client
from services.video_enhancement.contract import (
    EnhancementOptions,
    RESOLUTION_SHORT_SIDE,
    enhancement_cost,
)
from services.video_enhancement.media import export_media
from services.video_enhancement.platform import request_key as platform_enhancement_request_key
from services.video_enhancement.provider import MediaKitClient
from services.video_erasure.handler import _download_result_video, _materialize_source
from services.video_erasure.service import (
    probe_video_file,
    store_media_file,
    try_extract_erasure_poster,
)
from utils.enums import AiTaskTypeEnum, TaskStatusEnum
from utils.messages import localized_message

logger = logging.getLogger(__name__)
VIDEO_ENHANCE_POLL_SECONDS = 3.0


def _scaled_dimensions(width: int, height: int, target_short_side: int) -> tuple[int, int]:
    if width <= 0 or height <= 0:
        return target_short_side, target_short_side
    short = min(width, height)
    scale = target_short_side / short
    out_w = max(2, int(round(width * scale / 2.0)) * 2)
    out_h = max(2, int(round(height * scale / 2.0)) * 2)
    return out_w, out_h


async def _update_task_progress(
    erasure: VideoErasureTask,
    ai_task_id: str,
    *,
    status: int,
    stage: str,
    progress: int,
) -> None:
    await VideoErasureTask.filter(id=erasure.id).update(status=status, stage=stage, progress=progress)
    if ai_task_id:
        await AiTask.filter(id=ai_task_id).update(stage=stage, progress=progress)


async def _mark_task_failed(erasure: VideoErasureTask, exc: Exception, fallback_label: str) -> None:
    message = str(exc.detail) if hasattr(exc, "detail") else str(exc) or localized_message(fallback_label)
    await VideoErasureTask.filter(id=erasure.id).update(
        status=TaskStatusEnum.failed.value,
        stage="failed",
        error_message=message,
        finished_at=datetime.now(timezone.utc),
    )


class StandaloneVideoEnhancementExecutor:
    """Execute MediaKit generative super-resolution on a standalone `VideoErasureTask`."""

    async def execute(self, request_params: dict) -> dict:
        erasure = await VideoErasureTask.get(id=request_params["erasure_id"])
        ai_task_id = str(erasure.ai_task_id or "")
        try:
            snapshot = dict(request_params.get("config_snapshot") or {})
            config = await ai_model_config_controller.get_active(
                AiTaskTypeEnum.video_enhancement.value,
                snapshot.get("id") or erasure.model_config_id,
                team_id=erasure.team_id,
            )
            if not snapshot:
                options = EnhancementOptions.model_validate(config.processing_options or {})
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
            else:
                options = EnhancementOptions.model_validate(snapshot.get("processing_options") or {})

            params = dict(erasure.params or {})
            resolution = str(params.get("resolution") or "1080p").lower()
            target_short_side = RESOLUTION_SHORT_SIDE[resolution]
            source_fps = float(params.get("source_fps") or 30.0)

            await _update_task_progress(
                erasure,
                ai_task_id,
                status=TaskStatusEnum.running.value,
                stage="uploading",
                progress=8,
            )

            async with httpx.AsyncClient(timeout=300, follow_redirects=False, trust_env=False) as http:
                client = MediaKitClient.for_snapshot(snapshot, config, http=http, task_id=ai_task_id)
                if erasure.source_media_ref.startswith("/media/") or snapshot.get("api_protocol") == "novelvids":
                    async with _materialize_source(erasure.source_media_ref) as src_path:
                        video_url = await client.upload(src_path, max_bytes=options.local_upload_max_bytes)
                else:
                    video_url = export_media.input_url(erasure.source_media_ref, options.media_base_url)

                await _update_task_progress(
                    erasure,
                    ai_task_id,
                    status=TaskStatusEnum.running.value,
                    stage="submitting",
                    progress=15,
                )
                provider_task_id = await client.submit(
                    video_url,
                    str(erasure.id),
                    queue_id=options.queue_id,
                    resolution=resolution,
                )
                await VideoErasureTask.filter(id=erasure.id).update(
                    provider_task_id=provider_task_id,
                    stage="processing",
                    progress=20,
                )
                if ai_task_id:
                    await AiTask.filter(id=ai_task_id).update(stage="processing", progress=20)

                poll_delay = min(float(options.poll_seconds), VIDEO_ENHANCE_POLL_SECONDS)
                step = 0
                while True:
                    await asyncio.sleep(poll_delay)
                    if ai_task_id and await AiTask.filter(
                        id=ai_task_id, status=TaskStatusEnum.cancelled.value
                    ).exists():
                        raise asyncio.CancelledError()
                    receipt = await client.query(provider_task_id)
                    if receipt.status in {"completed", "failed"}:
                        break
                    step += 1
                    pct = min(88, 20 + step * 5)
                    await _update_task_progress(
                        erasure,
                        ai_task_id,
                        status=TaskStatusEnum.running.value,
                        stage="processing",
                        progress=pct,
                    )

                if receipt.status == "failed":
                    if snapshot.get("api_protocol") == "novelvids":
                        await self._settle_platform(client, ai_task_id, completed=False)
                    else:
                        await self._record_direct_usage(
                            snapshot=snapshot,
                            ai_task_id=ai_task_id,
                            erasure=erasure,
                            provider_task_id=provider_task_id,
                            resolution=resolution,
                            reported_duration=0.0,
                            reported_fps=source_fps,
                            cost=Decimal(0),
                            completed=False,
                        )
                    err_msg = (receipt.error or {}).get("message") if isinstance(receipt.error, dict) else None
                    raise RuntimeError(err_msg or localized_message("视频画质增强失败"))

            result_info = receipt.result if isinstance(receipt.result, dict) else {}
            download_url = result_info.get("video_url") or result_info.get("url")
            if not isinstance(download_url, str) or not download_url.strip():
                raise RuntimeError(localized_message("画质增强完成但未返回下载链接"))

            await _update_task_progress(
                erasure,
                ai_task_id,
                status=TaskStatusEnum.running.value,
                stage="saving",
                progress=92,
            )
            out_path, size_bytes = await _download_result_video(download_url.strip())
            try:
                try:
                    out_dur, out_w, out_h = await probe_video_file(out_path)
                except Exception:
                    out_dur = float(result_info.get("duration") or erasure.source_duration_seconds)
                    out_w, out_h = _scaled_dimensions(erasure.source_width, erasure.source_height, target_short_side)
                from services.oss import should_keep_cat_media_local

                keep_local = should_keep_cat_media_local(
                    is_cat_media_model(config)
                    or is_platform_model(config)
                    or snapshot.get("api_protocol") == "novelvids"
                )
                key = f"video-erasure/results/{erasure.team_id or 0}/{erasure.id}.mp4"
                result_ref = await store_media_file(out_path, key, "video/mp4", keep_local=keep_local)
                await try_extract_erasure_poster(out_path, result_ref, str(erasure.id))
            finally:
                out_path.unlink(missing_ok=True)

            await _update_task_progress(
                erasure,
                ai_task_id,
                status=TaskStatusEnum.running.value,
                stage="settling",
                progress=96,
            )
            reported_duration = float(result_info.get("duration") or out_dur or erasure.source_duration_seconds)
            reported_fps = float(result_info.get("fps") or source_fps)

            if snapshot.get("api_protocol") == "novelvids":
                async with httpx.AsyncClient(timeout=20, follow_redirects=False, trust_env=False) as settle_http:
                    settle_client = MediaKitClient.for_snapshot(snapshot, config, http=settle_http)
                    actual_cost = await self._settle_platform(settle_client, ai_task_id, completed=True)
            else:
                computed = enhancement_cost(
                    reported_duration,
                    target_short_side,
                    reported_fps,
                    snapshot["pricing"],
                )
                actual_cost = await self._record_direct_usage(
                    snapshot=snapshot,
                    ai_task_id=ai_task_id,
                    erasure=erasure,
                    provider_task_id=provider_task_id,
                    resolution=resolution,
                    reported_duration=reported_duration,
                    reported_fps=reported_fps,
                    cost=computed,
                    completed=True,
                )

            updated_params = {
                **params,
                "resolution": resolution,
                "source_fps": source_fps,
                "result_width": out_w,
                "result_height": out_h,
                "result_duration_seconds": round(out_dur, 3),
            }
            await VideoErasureTask.filter(id=erasure.id).update(
                status=TaskStatusEnum.completed.value,
                stage="completed",
                progress=100,
                result_media_ref=result_ref,
                result_size_bytes=size_bytes,
                actual_cost=actual_cost,
                params=updated_params,
                finished_at=datetime.now(timezone.utc),
            )
            return {
                "erasure_id": str(erasure.id),
                "result_media_ref": result_ref,
                "actual_cost": float(actual_cost or 0),
            }
        except Exception as exc:
            await _mark_task_failed(erasure, exc, "视频画质增强失败")
            raise

    @staticmethod
    async def _settle_platform(client: MediaKitClient, ai_task_id: str, *, completed: bool) -> Decimal | None:
        try:
            req_key = platform_enhancement_request_key(ai_task_id)
            row = await StudioCall.get_or_none(request_key=req_key)
            if row is None:
                return None
            resp = await client.http.get(
                f"{client.base_url}/requests",
                params={"request_key": str(row.request_key)},
                headers={"Authorization": f"Bearer {client.api_key}"},
            )
            resp.raise_for_status()
            receipt = PlatformReceiptOut.model_validate(resp.json())
            if row.platform_request_id is None:
                await StudioCall.filter(id=row.id, platform_request_id=None).update(platform_request_id=receipt.id)
            await settle_platform_call(row.id, receipt)
            ledger = await ModelUsageRecord.get_or_none(id=row.usage_record_id)
            if ledger is not None:
                ledger.status = TaskStatusEnum.completed.value if completed else TaskStatusEnum.failed.value
                await ledger.save(update_fields=["status", "updated_at"])
                return ledger.cost
            return None
        except Exception:
            logger.warning("Standalone video enhancement platform settlement deferred task_id=%s", ai_task_id)
            return None

    @staticmethod
    async def _record_direct_usage(
        *,
        snapshot: dict,
        ai_task_id: str,
        erasure: VideoErasureTask,
        provider_task_id: str,
        resolution: str,
        reported_duration: float,
        reported_fps: float,
        cost: Decimal,
        completed: bool,
    ) -> Decimal:
        existing = await ModelUsageRecord.get_or_none(ai_task_id=ai_task_id, billing_type="media_processing")
        if existing is not None:
            return existing.cost
        cfg_obj = AiModelConfig(**snapshot)
        usage = {
            "seconds": reported_duration,
            "fps": reported_fps,
            "short_side": RESOLUTION_SHORT_SIDE[resolution],
            "resolution": resolution,
            "external_task_id": provider_task_id,
            "erasure_id": str(erasure.id),
            "usage_known": True,
            "missing_usage": False,
        }
        ledger = await billing_recorder._create(
            novel_id=0,
            task_type=AiTaskTypeEnum.video_enhancement.value,
            billing_type="media_processing",
            config=cfg_obj,
            fallback_model=cfg_obj.model,
            usage=usage,
            cost=cost if completed else Decimal(0),
            status=TaskStatusEnum.completed.value if completed else TaskStatusEnum.failed.value,
            ai_task_id=ai_task_id,
            team_id=erasure.team_id,
            user_id=erasure.user_id,
        )
        if ledger is not None and completed and cost > 0 and snapshot.get("scope") != "team":
            await _consume_team_balance(ledger, erasure.team_id, erasure.user_id, strict=True)
        return ledger.cost if ledger is not None else cost


class StandaloneAudioEnhancementExecutor:
    """Execute SeedAudio-1.5 audio enhancement on a standalone `VideoErasureTask`."""

    async def execute(self, request_params: dict) -> dict:
        erasure = await VideoErasureTask.get(id=request_params["erasure_id"])
        ai_task_id = str(erasure.ai_task_id or "")
        try:
            config = await ai_model_config_controller.get_active(
                AiTaskTypeEnum.audio_enhancement.value,
                erasure.model_config_id,
                team_id=erasure.team_id,
            )
            params = dict(erasure.params or {})
            prompt_text = str(params.get("prompt") or "").strip()
            output_format = str(params.get("output_format") or "wav").lower()
            sample_rate = int(params.get("sample_rate") or 44100)
            loudness = int(params.get("loudness_rate") or 0)
            pitch = int(params.get("pitch_rate") or 0)

            async def _on_progress(pct: int, stage: str) -> None:
                await _update_task_progress(
                    erasure,
                    ai_task_id,
                    status=TaskStatusEnum.running.value,
                    stage=stage,
                    progress=pct,
                )

            await _on_progress(10, "uploading")
            async with materialize_media_ref(erasure.source_media_ref) as src_path:
                orig_ext = src_path.suffix.lower() if src_path.suffix.lower() in {".mp4", ".mov"} else ".mp4"
                async with prepare_seed_audio_video(src_path) as prepared:
                    video_input_url = await resolve_seed_input_url(config, erasure.team_id, prepared.provider_path)
                    audio_cfg: dict[str, int] = {"sample_rate": sample_rate}
                    if loudness != 0:
                        audio_cfg["loudness_rate"] = loudness
                    if pitch != 0:
                        audio_cfg["pitch_rate"] = pitch
                    ark_payload = {
                        "content": [
                            {"type": "text", "text": prompt_text},
                            {"type": "video_url", "role": "reference_video", "video_url": {"url": video_input_url}},
                        ],
                        "output_format": output_format,
                        "include": ["video_url"],
                        "audio_config": audio_cfg,
                    }
                    result = await seed_audio_client.execute(
                        config=config,
                        payload=ark_payload,
                        billing_type="audio_enhancement",
                        task_type=AiTaskTypeEnum.audio_enhancement,
                        ai_task_id=ai_task_id,
                        request_key=ai_task_id or erasure.id,
                        novel_id=0,
                        video_id=None,
                        team_id=erasure.team_id,
                        user_id=erasure.user_id,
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
                        key = f"video-erasure/results/{erasure.team_id or 0}/{erasure.id}{orig_ext}"
                        result_ref = await store_media_file(out_path, key, mime, keep_local=keep_local)
                        await try_extract_erasure_poster(out_path, result_ref, str(erasure.id))
                    finally:
                        out_path.unlink(missing_ok=True)

            final_dur = (
                round((result.final_duration_ms or result.duration_ms) / 1000.0, 3)
                if (result.final_duration_ms or result.duration_ms)
                else erasure.source_duration_seconds
            )
            updated_params = {
                **params,
                "result_width": erasure.source_width,
                "result_height": erasure.source_height,
                "result_duration_seconds": final_dur,
            }
            await VideoErasureTask.filter(id=erasure.id).update(
                status=TaskStatusEnum.completed.value,
                stage="completed",
                progress=100,
                provider_task_id=result.provider_id or None,
                result_media_ref=result_ref,
                result_size_bytes=size_bytes,
                actual_cost=result.actual_cost,
                params=updated_params,
                finished_at=datetime.now(timezone.utc),
            )
            return {
                "erasure_id": str(erasure.id),
                "result_media_ref": result_ref,
                "actual_cost": float(result.actual_cost or 0),
            }
        except Exception as exc:
            await _mark_task_failed(erasure, exc, "音频增强失败")
            raise


standalone_video_enhancement_executor = StandaloneVideoEnhancementExecutor()
standalone_audio_enhancement_executor = StandaloneAudioEnhancementExecutor()
