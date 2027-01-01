"""Background task handler for AI watermark and subtitle removal."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from decimal import Decimal
import logging
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import quote

import httpx

from config import settings
from controllers.config import ai_model_config_controller
from models.ai_task import AiTask
from models.usage_record import ModelUsageRecord
from models.video_erasure import VideoErasureTask
from schemas.platform_billing import PlatformReceiptOut
from services.ai_task_executor import BaseTaskHandler
from services.billing.platform import (
    begin_platform_call,
    capture_platform_response,
    is_platform_model,
    settle_platform_call,
)
from services.billing.pricing import compute_erasure_cost
from services.billing.recorder import _consume_team_balance, billing_recorder
from services.oss import oss
from services.oss.studio_client import cat_api_base_url, studio_client
from services.platform.call_errors import platform_error_text, response_error_body
from services.video_erasure.service import (
    normalize_erasure_params,
    store_media_file,
    task_type_for_kind,
    try_extract_erasure_poster,
)
from utils.enums import TaskStatusEnum
from utils.image_protocol import is_cat_media_model
from utils.messages import localized_message


logger = logging.getLogger(__name__)
POLL_INTERVAL_SECONDS = 3.0
_UPLOAD_CHUNK_BYTES = 1024 * 1024


async def _stream_file_slice(
    path: Path,
    *,
    offset: int = 0,
    length: int | None = None,
    chunk_size: int = _UPLOAD_CHUNK_BYTES,
):
    fh = await asyncio.to_thread(path.open, "rb")
    try:
        if offset > 0:
            await asyncio.to_thread(fh.seek, offset)
        remaining = length
        while remaining is None or remaining > 0:
            read_size = chunk_size if remaining is None else min(chunk_size, remaining)
            chunk = await asyncio.to_thread(fh.read, read_size)
            if not chunk:
                break
            if remaining is not None:
                remaining -= len(chunk)
            yield chunk
    finally:
        await asyncio.to_thread(fh.close)


@asynccontextmanager
async def _materialize_source(source_media_ref: str):
    if source_media_ref.startswith("/media/"):
        path = (Path(settings.MEDIA_PATH).resolve() / source_media_ref.removeprefix("/media/")).resolve()
        yield path
        return
    with NamedTemporaryFile(prefix="erasure-src-", suffix=Path(source_media_ref).suffix or ".mp4", delete=False) as tmp:
        tmp_path = Path(tmp.name)
    try:
        await oss.download_to_file(source_media_ref, tmp_path)
        yield tmp_path
    finally:
        await asyncio.to_thread(tmp_path.unlink, True)


async def _upload_direct_wenew(client: httpx.AsyncClient, base_url: str, api_key: str, path: Path, filename: str) -> str:
    root = base_url.rstrip("/").split("/api/v1/", 1)[0].removesuffix("/api/v1")
    size = await asyncio.to_thread(lambda: path.stat().st_size)
    headers = {"Authorization": f"Bearer {api_key}"}
    sign = await client.post(f"{root}/api/v1/upload/sign", headers=headers, json={"filename": filename, "size_bytes": size})
    if sign.is_error:
        raise RuntimeError(platform_error_text(response_error_body(sign), secret=api_key, status=sign.status_code))
    ticket = sign.json()
    upload_headers = dict(ticket.get("upload_headers") or {})
    parts = ticket.get("parts")
    if isinstance(parts, list) and parts:
        part_size = int(ticket.get("part_size_bytes") or size)
        for part in parts:
            part_num = int(part["part_number"])
            part_offset = max(0, (part_num - 1) * part_size)
            part_length = max(0, min(part_size, size - part_offset)) if part_size > 0 else 0
            part_headers = dict(part.get("headers") or upload_headers)
            part_headers.setdefault("Content-Length", str(part_length))
            put_resp = await client.put(
                part["upload_url"],
                content=_stream_file_slice(path, offset=part_offset, length=part_length),
                headers=part_headers,
            )
            put_resp.raise_for_status()
    else:
        upload_headers.setdefault("Content-Type", "video/mp4")
        upload_headers.setdefault("Content-Length", str(size))
        put_resp = await client.put(
            ticket["upload_url"],
            content=_stream_file_slice(path, length=size),
            headers=upload_headers,
        )
        put_resp.raise_for_status()
    upload_id = ticket.get("upload_id")
    if not isinstance(upload_id, str) or not upload_id:
        raise RuntimeError(localized_message("视频上传未返回 upload_id"))
    return upload_id


async def _download_result_video(download_url: str) -> tuple[Path, int]:
    with NamedTemporaryFile(prefix="erasure-out-", suffix=".mp4", delete=False) as tmp:
        tmp_path = Path(tmp.name)
    try:
        total = 0
        async with httpx.AsyncClient(timeout=300, follow_redirects=True) as client:
            async with client.stream("GET", download_url) as response:
                response.raise_for_status()
                handle = await asyncio.to_thread(tmp_path.open, "wb")
                try:
                    async for chunk in response.aiter_bytes(_UPLOAD_CHUNK_BYTES):
                        total += len(chunk)
                        await asyncio.to_thread(handle.write, chunk)
                finally:
                    await asyncio.to_thread(handle.close)
        if total <= 0:
            raise RuntimeError(localized_message("处理后的视频文件为空"))
        return tmp_path, total
    except Exception:
        await asyncio.to_thread(tmp_path.unlink, True)
        raise


class VideoErasureHandler(BaseTaskHandler):
    def timeout_seconds(self, request_params: dict) -> int:
        duration = float(request_params.get("duration_seconds") or 60)
        return max(1800, min(14400, int(duration * 30)))

    async def execute(self, request_params: dict) -> dict:
        erasure = await VideoErasureTask.get(id=request_params["erasure_id"])
        ai_task_id = str(erasure.ai_task_id)
        kind = erasure.kind
        task_type = task_type_for_kind(kind).value
        try:
            config = await ai_model_config_controller.get_active(
                task_type,
                erasure.model_config_id,
                team_id=erasure.team_id,
            )
            platform = is_platform_model(config)
            await self._update_progress(erasure, ai_task_id, status=TaskStatusEnum.running.value, stage="uploading", progress=5)

            if platform:
                result = await self._execute_platform(erasure, ai_task_id, config)
            else:
                result = await self._execute_direct(erasure, ai_task_id, config)
            return result
        except Exception as exc:
            message = str(exc.detail) if hasattr(exc, "detail") else str(exc) or localized_message("视频处理失败")
            await VideoErasureTask.filter(id=erasure.id).update(
                status=TaskStatusEnum.failed.value,
                stage="failed",
                error_message=message,
                finished_at=datetime.now(timezone.utc),
            )
            raise

    @staticmethod
    async def _update_progress(erasure: VideoErasureTask, ai_task_id: str, *, status: int, stage: str, progress: int) -> None:
        await VideoErasureTask.filter(id=erasure.id).update(status=status, stage=stage, progress=progress)
        await AiTask.filter(id=ai_task_id).update(stage=stage, progress=progress)

    async def _execute_platform(self, erasure: VideoErasureTask, ai_task_id: str, config) -> dict:
        kind = erasure.kind
        base_url = cat_api_base_url(config.base_url)
        client = studio_client(erasure.team_id, base_url=base_url, api_key=config.api_key)
        if client is None:
            raise RuntimeError(localized_message("平台临时存储不可用"))
        async with _materialize_source(erasure.source_media_ref) as src_path:
            source_ref = await client.resolve(src_path)

        await self._update_progress(erasure, ai_task_id, status=TaskStatusEnum.running.value, stage="submitting", progress=12)
        row = await begin_platform_call(
            config,
            billing_type=kind,
            task_id=ai_task_id,
            request_key=erasure.id,
        )
        headers = {
            "Authorization": f"Bearer {config.api_key}",
            "X-Cat-Model": config.model,
            "Idempotency-Key": str(row.request_key),
            **({"X-Cat-Group-Id": str(config.group_id)} if getattr(config, "group_id", None) else {}),
        }
        resolved_params = normalize_erasure_params(erasure.params)
        async with httpx.AsyncClient(timeout=120, follow_redirects=False, trust_env=False) as http:
            submit_resp = await http.post(
                f"{base_url}/api/v1/tasks",
                headers=headers,
                json={"product": kind, "source_url": source_ref, "params": resolved_params},
            )
            await capture_platform_response(row, submit_resp)
            if submit_resp.is_error:
                raise RuntimeError(platform_error_text(
                    response_error_body(submit_resp),
                    secret=config.api_key,
                    status=submit_resp.status_code,
                    request_id=submit_resp.headers.get("X-Cat-Request-Id"),
                ))
            submit_data = submit_resp.json()
            provider_task_id = submit_data.get("id")
            if not isinstance(provider_task_id, str) or not provider_task_id:
                raise RuntimeError(localized_message("平台未返回有效的任务 ID"))
            await VideoErasureTask.filter(id=erasure.id).update(provider_task_id=provider_task_id, stage="processing", progress=15)
            await AiTask.filter(id=ai_task_id).update(stage="processing", progress=15)

            task_data = await self._poll_task(
                http,
                f"{base_url}/api/v1/tasks/{quote(provider_task_id, safe='')}",
                {
                    "Authorization": f"Bearer {config.api_key}",
                    "X-Cat-Model": config.model,
                    **({"X-Cat-Group-Id": str(config.group_id)} if getattr(config, "group_id", None) else {}),
                },
                config.api_key,
                erasure,
                ai_task_id,
            )

        status = str(task_data.get("status") or "").lower()
        if status != "succeeded":
            await self._settle_platform(base_url, config.api_key, row)
            err = task_data.get("error") or {}
            raise RuntimeError(err.get("message") or localized_message("视频处理失败"))

        download_url = (task_data.get("result") or {}).get("download_url")
        if not isinstance(download_url, str) or not download_url:
            raise RuntimeError(localized_message("处理完成但未返回下载链接"))

        await self._update_progress(erasure, ai_task_id, status=TaskStatusEnum.running.value, stage="saving", progress=92)
        out_path, size_bytes = await _download_result_video(download_url)
        try:
            from services.oss import should_keep_cat_media_local

            key = f"video-erasure/results/{erasure.team_id or 0}/{erasure.id}.mp4"
            result_ref = await store_media_file(
                out_path,
                key,
                "video/mp4",
                keep_local=should_keep_cat_media_local(True),
            )
            await try_extract_erasure_poster(out_path, result_ref, str(erasure.id))
        finally:
            out_path.unlink(missing_ok=True)

        await self._update_progress(erasure, ai_task_id, status=TaskStatusEnum.running.value, stage="settling", progress=96)
        actual_cost = await self._settle_platform(base_url, config.api_key, row)
        finished_at = datetime.now(timezone.utc)
        await VideoErasureTask.filter(id=erasure.id).update(
            status=TaskStatusEnum.completed.value,
            stage="completed",
            progress=100,
            result_media_ref=result_ref,
            result_size_bytes=size_bytes,
            actual_cost=actual_cost,
            finished_at=finished_at,
        )
        return {"erasure_id": str(erasure.id), "result_media_ref": result_ref, "actual_cost": float(actual_cost or 0)}

    async def _settle_platform(self, base_url: str, api_key: str, row) -> Decimal | None:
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
            logger.warning("Erasure platform settlement deferred call_id=%s", row.id)
            return None

    async def _execute_direct(self, erasure: VideoErasureTask, ai_task_id: str, config) -> dict:
        kind = erasure.kind
        root = config.base_url.rstrip("/").split("/api/v1/", 1)[0].removesuffix("/api/v1")
        headers = {"Authorization": f"Bearer {config.api_key}"}
        async with httpx.AsyncClient(timeout=300, follow_redirects=False) as http:
            async with _materialize_source(erasure.source_media_ref) as src_path:
                upload_id = await _upload_direct_wenew(http, root, config.api_key, src_path, erasure.source_filename)
            await self._update_progress(erasure, ai_task_id, status=TaskStatusEnum.running.value, stage="submitting", progress=12)
            resolved_params = normalize_erasure_params(erasure.params)
            submit_resp = await http.post(
                f"{root}/api/v1/tasks",
                headers=headers,
                json={"product": kind, "upload_id": upload_id, "params": resolved_params, "client_task_id": str(erasure.id)},
            )
            if submit_resp.is_error:
                raise RuntimeError(platform_error_text(response_error_body(submit_resp), secret=config.api_key, status=submit_resp.status_code))
            provider_task_id = submit_resp.json().get("id")
            if not isinstance(provider_task_id, str) or not provider_task_id:
                raise RuntimeError(localized_message("上游未返回有效的任务 ID"))
            await VideoErasureTask.filter(id=erasure.id).update(provider_task_id=provider_task_id, stage="processing", progress=15)
            await AiTask.filter(id=ai_task_id).update(stage="processing", progress=15)
            task_data = await self._poll_task(
                http,
                f"{root}/api/v1/tasks/{quote(provider_task_id, safe='')}",
                headers,
                config.api_key,
                erasure,
                ai_task_id,
            )

        if str(task_data.get("status") or "").lower() != "succeeded":
            err = task_data.get("error") or {}
            raise RuntimeError(err.get("message") or localized_message("视频处理失败"))

        download_url = (task_data.get("result") or {}).get("download_url")
        if not isinstance(download_url, str) or not download_url:
            raise RuntimeError(localized_message("处理完成但未返回下载链接"))

        await self._update_progress(erasure, ai_task_id, status=TaskStatusEnum.running.value, stage="saving", progress=92)
        out_path, size_bytes = await _download_result_video(download_url)
        try:
            from services.oss import should_keep_cat_media_local

            key = f"video-erasure/results/{erasure.team_id or 0}/{erasure.id}.mp4"
            result_ref = await store_media_file(
                out_path,
                key,
                "video/mp4",
                keep_local=should_keep_cat_media_local(is_cat_media_model(config)),
            )
            await try_extract_erasure_poster(out_path, result_ref, str(erasure.id))
        finally:
            out_path.unlink(missing_ok=True)

        duration_ms = (task_data.get("source") or {}).get("duration_ms")
        seconds = (float(duration_ms) / 1000.0) if duration_ms else float(erasure.source_duration_seconds)
        cost = compute_erasure_cost(seconds, config.pricing, expected_type=kind)
        ledger = await billing_recorder._create(
            novel_id=0,
            task_type=task_type_for_kind(kind).value,
            billing_type=kind,
            config=config,
            fallback_model=config.model,
            usage={"seconds": seconds, "external_task_id": provider_task_id, "erasure_id": str(erasure.id)},
            cost=cost,
            status=TaskStatusEnum.completed.value,
            duration_seconds=seconds,
            ai_task_id=ai_task_id,
            team_id=erasure.team_id,
            user_id=erasure.user_id,
        )
        if ledger is not None:
            await _consume_team_balance(ledger, erasure.team_id, erasure.user_id, strict=True)
        finished_at = datetime.now(timezone.utc)
        await VideoErasureTask.filter(id=erasure.id).update(
            status=TaskStatusEnum.completed.value,
            stage="completed",
            progress=100,
            result_media_ref=result_ref,
            result_size_bytes=size_bytes,
            actual_cost=cost,
            finished_at=finished_at,
        )
        return {"erasure_id": str(erasure.id), "result_media_ref": result_ref, "actual_cost": float(cost)}

    async def _poll_task(
        self,
        http: httpx.AsyncClient,
        url: str,
        headers: dict[str, str],
        secret: str,
        erasure: VideoErasureTask,
        ai_task_id: str,
    ) -> dict:
        while True:
            await asyncio.sleep(POLL_INTERVAL_SECONDS)
            if await AiTask.filter(id=ai_task_id, status=TaskStatusEnum.cancelled.value).exists():
                raise asyncio.CancelledError()
            resp = await http.get(url, headers=headers)
            if resp.is_error:
                if resp.status_code >= 500:
                    continue
                raise RuntimeError(platform_error_text(response_error_body(resp), secret=secret, status=resp.status_code))
            data = resp.json()
            status = str(data.get("status") or "").lower()
            if status in {"succeeded", "failed", "canceled", "cancelled", "expired"}:
                return data
            raw_progress = float(data.get("progress") or 0)
            pct = max(15, min(90, 15 + round(raw_progress * 75)))
            await self._update_progress(erasure, ai_task_id, status=TaskStatusEnum.running.value, stage="processing", progress=pct)
