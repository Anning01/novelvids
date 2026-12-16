"""SeedAudio-1.5 client supporting both platform async gateway (`novelvids`) and direct Volcengine Ark."""
from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from decimal import Decimal
import logging
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from models.ai_task import AiTask
from models.usage_record import ModelUsageRecord
from schemas.platform_billing import PlatformReceiptOut
from services.billing.platform import (
    begin_platform_call,
    capture_platform_response,
    is_platform_model,
    settle_platform_call,
)
from services.billing.pricing import compute_seed_audio_cost
from services.billing.recorder import _consume_team_balance, billing_recorder
from services.oss.studio_client import cat_api_base_url
from services.platform.call_errors import platform_error_text, response_error_body
from utils.enums import AiTaskTypeEnum, TaskStatusEnum
from utils.messages import localized_message

logger = logging.getLogger(__name__)
POLL_INTERVAL_SECONDS = 2.5


@dataclass(frozen=True)
class SeedAudioProviderResult:
    provider_id: str
    video_url: str | None
    audio_url: str | None
    subtitle_srt_url: str | None
    subtitle_jsonl_url: str | None
    source_subtitle_srt_url: str | None
    source_subtitle_jsonl_url: str | None
    duration_ms: int
    final_duration_ms: int
    actual_cost: Decimal | None


def _ark_contents_endpoint(base_url: str) -> str:
    clean = (base_url or "https://ark.cn-beijing.volces.com/api/v3").strip().rstrip("/")
    if clean.endswith("/contents/generations"):
        return clean
    if clean.endswith("/api/v3"):
        return f"{clean}/contents/generations"
    return f"{clean}/api/v3/contents/generations"


def _parse_seed_audio_payload(data: dict[str, Any]) -> tuple[
    str,
    str | None,
    str | None,
    str | None,
    str | None,
    str | None,
    str | None,
    int,
    int,
]:
    provider_id = str(data.get("id") or "")
    content = data.get("content") if isinstance(data.get("content"), dict) else {}
    video_url = content.get("video_url") if isinstance(content.get("video_url"), str) else None

    audio_url: str | None = None
    audios = content.get("audios")
    if isinstance(audios, list):
        for item in audios:
            if isinstance(item, dict) and isinstance(item.get("url"), str) and item["url"].strip():
                audio_url = item["url"].strip()
                break

    def _pick_sub(items: Any, fmt: str) -> str | None:
        if not isinstance(items, list):
            return None
        for entry in items:
            if isinstance(entry, dict) and str(entry.get("format") or "").lower() == fmt:
                url = entry.get("url")
                if isinstance(url, str) and url.strip():
                    return url.strip()
        return None

    subtitles = content.get("subtitles")
    subtitles_src = content.get("subtitles_source")
    sub_srt = _pick_sub(subtitles, "srt")
    sub_jsonl = _pick_sub(subtitles, "jsonl")
    src_srt = _pick_sub(subtitles_src, "srt")
    src_jsonl = _pick_sub(subtitles_src, "jsonl")

    usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
    duration_ms = int(usage.get("duration_ms") or usage.get("final_duration_ms") or 0)
    final_duration_ms = int(usage.get("final_duration_ms") or duration_ms)
    return (
        provider_id,
        video_url,
        audio_url,
        sub_srt,
        sub_jsonl,
        src_srt,
        src_jsonl,
        duration_ms,
        final_duration_ms,
    )


class SeedAudioProviderClient:
    """Unified invoker & billing settler for SeedAudio-1.5 (`audio_enhancement` & `drama_dubbing`)."""

    async def execute(
        self,
        *,
        config,
        payload: dict[str, Any],
        billing_type: str,
        task_type: AiTaskTypeEnum,
        ai_task_id: str | UUID,
        request_key: str | UUID,
        novel_id: int = 0,
        video_id: int | None = None,
        team_id: int | None = None,
        user_id: int | None = None,
        fallback_duration_seconds: float = 0.0,
        on_progress: Callable[[int, str], Awaitable[None]] | None = None,
    ) -> SeedAudioProviderResult:
        if is_platform_model(config):
            return await self._execute_platform(
                config=config,
                payload=payload,
                billing_type=billing_type,
                task_type=task_type,
                ai_task_id=str(ai_task_id),
                request_key=request_key,
                novel_id=novel_id,
                video_id=video_id,
                team_id=team_id,
                user_id=user_id,
                fallback_duration_seconds=fallback_duration_seconds,
                on_progress=on_progress,
            )
        return await self._execute_direct_ark(
            config=config,
            payload=payload,
            billing_type=billing_type,
            task_type=task_type,
            ai_task_id=str(ai_task_id),
            novel_id=novel_id,
            video_id=video_id,
            team_id=team_id,
            user_id=user_id,
            fallback_duration_seconds=fallback_duration_seconds,
            on_progress=on_progress,
        )

    async def _execute_platform(
        self,
        *,
        config,
        payload: dict[str, Any],
        billing_type: str,
        task_type: AiTaskTypeEnum,
        ai_task_id: str,
        request_key: str | UUID,
        novel_id: int,
        video_id: int | None,
        team_id: int | None,
        user_id: int | None,
        fallback_duration_seconds: float,
        on_progress: Callable[[int, str], Awaitable[None]] | None,
    ) -> SeedAudioProviderResult:
        base_url = cat_api_base_url(config.base_url)
        row = await begin_platform_call(
            config,
            billing_type=billing_type,
            task_id=ai_task_id,
            video_id=None,  # Keep video_id dedicated to primary video generation ledger
            request_key=request_key,
            task_type=task_type.value,
            attribution={
                "novel_id": novel_id,
                "team_id": team_id,
                "user_id": user_id,
                "duration_seconds": fallback_duration_seconds,
            },
        )
        if video_id is not None:
            await ModelUsageRecord.filter(id=row.usage_record_id).update(video_id=video_id)

        headers = {
            "Authorization": f"Bearer {config.api_key}",
            "X-Cat-Model": config.model,
            "Idempotency-Key": str(row.request_key),
            **({"X-Cat-Group-Id": str(config.group_id)} if getattr(config, "group_id", None) else {}),
        }
        request_body = {**payload, "model": config.model}
        async with httpx.AsyncClient(timeout=120, follow_redirects=False, trust_env=False) as http:
            submit_resp = await http.post(
                f"{base_url}/api/v3/audio/tasks",
                headers=headers,
                json=request_body,
            )
            await capture_platform_response(row, submit_resp)
            if submit_resp.is_error:
                raise RuntimeError(
                    platform_error_text(
                        response_error_body(submit_resp),
                        secret=config.api_key,
                        status=submit_resp.status_code,
                        request_id=submit_resp.headers.get("X-Cat-Request-Id"),
                    )
                )
            submit_data = submit_resp.json()
            provider_task_id = submit_data.get("id")
            if not isinstance(provider_task_id, str) or not provider_task_id:
                raise RuntimeError(localized_message("平台未返回有效的 SeedAudio 任务 ID"))
            if on_progress:
                await on_progress(20, "processing")

            poll_url = f"{base_url}/api/v3/audio/tasks/{quote(provider_task_id, safe='')}"
            poll_headers = {
                "Authorization": f"Bearer {config.api_key}",
                "X-Cat-Model": config.model,
                **({"X-Cat-Group-Id": str(config.group_id)} if getattr(config, "group_id", None) else {}),
            }
            elapsed_steps = 0
            while True:
                await asyncio.sleep(POLL_INTERVAL_SECONDS)
                if await AiTask.filter(id=ai_task_id, status=TaskStatusEnum.cancelled.value).exists():
                    raise asyncio.CancelledError()
                resp = await http.get(poll_url, headers=poll_headers)
                if resp.is_error:
                    if resp.status_code >= 500:
                        continue
                    raise RuntimeError(
                        platform_error_text(response_error_body(resp), secret=config.api_key, status=resp.status_code)
                    )
                task_data = resp.json()
                status = str(task_data.get("status") or "").lower()
                if status in {"succeeded", "completed", "failed", "cancelled", "canceled", "expired"}:
                    break
                elapsed_steps += 1
                raw_prog = task_data.get("progress")
                pct = int(raw_prog) if isinstance(raw_prog, (int, float)) and raw_prog > 0 else min(88, 20 + elapsed_steps * 4)
                if on_progress:
                    await on_progress(max(20, min(88, pct)), "processing")

        if status not in {"succeeded", "completed"}:
            await self._settle_platform_receipt(base_url, config.api_key, row)
            err = task_data.get("error")
            err_msg = err.get("message") if isinstance(err, dict) else (str(err) if err else None)
            raise RuntimeError(err_msg or localized_message("SeedAudio-1.5 音频处理失败"))

        result_payload = task_data.get("result") if isinstance(task_data.get("result"), dict) else task_data
        (
            pid,
            video_url,
            audio_url,
            sub_srt,
            sub_jsonl,
            src_srt,
            src_jsonl,
            dur_ms,
            final_dur_ms,
        ) = _parse_seed_audio_payload(result_payload)
        actual_cost = await self._settle_platform_receipt(base_url, config.api_key, row)
        return SeedAudioProviderResult(
            provider_id=pid or provider_task_id,
            video_url=video_url,
            audio_url=audio_url,
            subtitle_srt_url=sub_srt,
            subtitle_jsonl_url=sub_jsonl,
            source_subtitle_srt_url=src_srt,
            source_subtitle_jsonl_url=src_jsonl,
            duration_ms=dur_ms,
            final_duration_ms=final_dur_ms,
            actual_cost=actual_cost,
        )

    @staticmethod
    async def _settle_platform_receipt(base_url: str, api_key: str, row) -> Decimal | None:
        try:
            async with httpx.AsyncClient(timeout=20, follow_redirects=False, trust_env=False) as http:
                resp = await http.get(
                    f"{base_url}/requests",
                    params={"request_key": str(row.request_key)},
                    headers={"Authorization": f"Bearer {api_key}"},
                )
                resp.raise_for_status()
                receipt = PlatformReceiptOut.model_validate(resp.json())
            await settle_platform_call(row.id, receipt)
            ledger = await ModelUsageRecord.get_or_none(id=row.usage_record_id)
            return ledger.cost if ledger else None
        except Exception:
            logger.warning("SeedAudio platform settlement deferred call_id=%s", row.id)
            return None

    async def _execute_direct_ark(
        self,
        *,
        config,
        payload: dict[str, Any],
        billing_type: str,
        task_type: AiTaskTypeEnum,
        ai_task_id: str,
        novel_id: int,
        video_id: int | None,
        team_id: int | None,
        user_id: int | None,
        fallback_duration_seconds: float,
        on_progress: Callable[[int, str], Awaitable[None]] | None,
    ) -> SeedAudioProviderResult:
        endpoint = _ark_contents_endpoint(config.base_url)
        model_name = (config.model or "").strip() or "doubao-seed-audio-1-5-261128"
        if model_name == "doubao-seed-audio-1-5-dubbing":
            model_name = "doubao-seed-audio-1-5-261128"
        request_body = {**payload, "model": model_name}
        headers = {
            "Authorization": f"Bearer {config.api_key}",
            "Content-Type": "application/json",
        }
        if on_progress:
            await on_progress(25, "processing")

        async with httpx.AsyncClient(timeout=1200, follow_redirects=False) as http:
            resp = await http.post(endpoint, headers=headers, json=request_body)
            if resp.is_error:
                await billing_recorder._create(
                    novel_id=novel_id or 0,
                    task_type=task_type.value,
                    billing_type=billing_type,
                    config=config,
                    fallback_model=model_name,
                    usage={"seconds": 0},
                    cost=Decimal("0"),
                    status=TaskStatusEnum.failed.value,
                    ai_task_id=ai_task_id,
                    video_id=video_id,
                    team_id=team_id,
                    user_id=user_id,
                )
                raise RuntimeError(
                    platform_error_text(response_error_body(resp), secret=config.api_key, status=resp.status_code)
                )
            data = resp.json()

        (
            pid,
            video_url,
            audio_url,
            sub_srt,
            sub_jsonl,
            src_srt,
            src_jsonl,
            dur_ms,
            final_dur_ms,
        ) = _parse_seed_audio_payload(data)
        billed_ms = dur_ms or final_dur_ms
        seconds = round(billed_ms / 1000.0, 3) if billed_ms > 0 else max(0.1, float(fallback_duration_seconds or 0.1))
        cost = (
            compute_seed_audio_cost(seconds, config.pricing, expected_type=billing_type)
            if isinstance(config.pricing, dict)
            else Decimal("0")
        )
        ledger = await billing_recorder._create(
            novel_id=novel_id or 0,
            task_type=task_type.value,
            billing_type=billing_type,
            config=config,
            fallback_model=model_name,
            usage={
                "seconds": seconds,
                "duration_ms": dur_ms or int(seconds * 1000),
                "final_duration_ms": billed_ms or int(seconds * 1000),
                "external_task_id": pid,
            },
            cost=cost,
            status=TaskStatusEnum.completed.value,
            duration_seconds=seconds,
            ai_task_id=ai_task_id,
            video_id=video_id,
            team_id=team_id,
            user_id=user_id,
        )
        if ledger is not None:
            await _consume_team_balance(ledger, team_id, user_id, strict=True)
        return SeedAudioProviderResult(
            provider_id=pid,
            video_url=video_url,
            audio_url=audio_url,
            subtitle_srt_url=sub_srt,
            subtitle_jsonl_url=sub_jsonl,
            source_subtitle_srt_url=src_srt,
            source_subtitle_jsonl_url=src_jsonl,
            duration_ms=dur_ms,
            final_duration_ms=final_dur_ms,
            actual_cost=cost,
        )


seed_audio_client = SeedAudioProviderClient()
