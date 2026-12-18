"""Alibaba Model Studio Wan 3.0 asynchronous video adapter."""

from __future__ import annotations

from utils.messages import localized_message

import asyncio
import logging
import re
from typing import Any
from urllib.parse import quote, urlsplit

import httpx
from services.platform.http_contract import check_upstream_response, public_task_error

from services.video.cat_recovery import submission_options
from services.video.base import BaseVideoGenerator, VideoProviderError
from services.video.capabilities import capabilities_for
from services.video.content import PreparedVideoContent, prepare_video_content, reference_indexes, replace_display_mentions
from services.video.dashscope_upload import DashScopeTemporaryFileUploader
from services.image_inputs import resolve_image_source
from services.video.public_media import PublicMediaResolver, native_video_content
from utils.image_protocol import is_cat_media_model
from services.video.provider_http import (
    http_provider_error,
    last_frame_url as provider_last_frame_url,
    network_error_detail,
    provider_error,
    request_id,
    safe_endpoint,
    video_url,
)
from utils.enums import TaskStatusEnum


logger = logging.getLogger(__name__)


class Wan3GenerationError(VideoProviderError):
    """Sanitized Wan 3 provider error safe for persistence and UI display."""


_SUBMIT_PATH = "/api/v1/services/aigc/video-generation/video-synthesis"
_TASKS_PATH = "/api/v1/tasks"
_MEDIA_TYPE_BY_ROLE = {
    "first_frame": "first_frame",
    "last_frame": "last_frame",
    "reference_image": "reference_image",
    "reference_video": "reference_video",
    "reference_audio": "reference_audio",
}


def _wan_root(base_url: str) -> str:
    root = base_url.rstrip("/")
    for marker in (_SUBMIT_PATH, _TASKS_PATH):
        if marker in root:
            root = root.split(marker, 1)[0]
    return root.rstrip("/")


def _wan_endpoint(base_url: str, operation: str, task_id: str | None = None) -> str:
    root = _wan_root(base_url)
    if operation == "submit":
        return f"{root}{_SUBMIT_PATH}"
    if operation == "query" and task_id:
        return f"{root}{_TASKS_PATH}/{quote(task_id, safe='')}"
    raise ValueError(f"Unsupported Wan operation: {operation}")


def _wan_prompt(
    prompt: str,
    *,
    image_indexes: list[int],
    video_indexes: list[int],
) -> str:
    """Translate shared factory references to Wan's documented 图/视频/音频 syntax."""
    rendered = replace_display_mentions(
        prompt,
        mention_label="图片",
        reference_label="图",
        indexes=image_indexes,
    )
    rendered = replace_display_mentions(
        rendered,
        mention_label="视频",
        reference_label="视频",
        indexes=video_indexes,
    )
    rendered = re.sub(r"\[(图|视频|音频)(\d+)]", r"\1\2", rendered)
    return re.sub(
        r"@\{?(图片|图|视频|音频)(\d+)\}?",
        lambda match: f"图{match.group(2)}" if match.group(1) in {"图", "图片"} else f"{match.group(1)}{match.group(2)}",
        rendered,
    )


def _wan_media(prepared: PreparedVideoContent) -> list[dict[str, str]]:
    media: list[dict[str, str]] = []
    for item in prepared.items:
        role = str(item.get("role") or "")
        media_type = _MEDIA_TYPE_BY_ROLE.get(role)
        if media_type is None:
            continue
        item_type = str(item.get("type") or "")
        value = item.get(item_type)
        url = value.get("url") if isinstance(value, dict) else None
        if isinstance(url, str) and url.strip():
            media.append({"type": media_type, "url": url.strip()})
    return media


async def _resolve_wan_media(
    media: list[dict[str, str]],
    *,
    api_key: str,
    model: str,
) -> list[dict[str, str]]:
    uploader = DashScopeTemporaryFileUploader(api_key=api_key, model=model)
    resolved: list[dict[str, str]] = []
    for item in media:
        resolved.append({**item, "url": await uploader.resolve(item["url"])})
    return resolved


def _uses_dashscope_uploads(base_url: str) -> bool:
    # Only an official model endpoint shares its credential with Alibaba's upload service.
    url = urlsplit(base_url)
    host = url.hostname or ""
    return url.scheme == "https" and (
        host.endswith(".maas.aliyuncs.com")
        or host in {"dashscope.aliyuncs.com", "dashscope-intl.aliyuncs.com", "dashscope-us.aliyuncs.com"}
    )


async def _provider_media(config, team_id, prepared: PreparedVideoContent) -> list[dict[str, str]]:
    media = _wan_media(await native_video_content(config, team_id, prepared))
    if not media or is_cat_media_model(config):
        return media
    if _uses_dashscope_uploads(config.base_url):
        return await _resolve_wan_media(media, api_key=config.api_key, model=config.model)

    public = PublicMediaResolver(team_id=team_id, model_config=config)
    for item in media:
        source = item["url"]
        if item["type"] in {"first_frame", "last_frame", "reference_image"}:
            if source.startswith("/media/"):
                item["url"] = await asyncio.to_thread(resolve_image_source, source)
                continue
            if source.startswith("data:image/") and source.partition(",")[0].endswith(";base64"):
                continue
        item["url"] = await public.resolve(source)
    return media


class Wan3Generator(BaseVideoGenerator):
    """Wan 3.0 All-in-One video generation through DashScope async tasks."""

    async def submit(
        self,
        prompt: str,
        negative_prompt: str = "",
        subjects: list[dict[str, Any]] | None = None,
        duration: float = 5.0,
        aspect_ratio: str = "adaptive",
        **kwargs,
    ) -> str:
        del negative_prompt
        if len(prompt) > 20_000:
            raise Wan3GenerationError("Wan 3 视频提示词不能超过 20000 个字符")
        generation_mode = str(kwargs.get("generation_mode") or "reference")
        capabilities = capabilities_for(self.config.video_model_type)
        prepared = prepare_video_content(
            prompt=prompt,
            subjects=subjects,
            generation_mode=generation_mode,
            max_reference_images=capabilities.max_reference_images,
            first_frame_url=kwargs.get("first_frame_url"),
            last_frame_url=kwargs.get("last_frame_url"),
            reference_images=kwargs.get("reference_images") or [],
            reference_videos=kwargs.get("reference_videos") or [],
            reference_audios=kwargs.get("reference_audios") or [],
        )
        media = await _provider_media(self.config, kwargs.get("team_id"), prepared)
        input_payload: dict[str, Any] = {
            "prompt": _wan_prompt(
                prepared.prompt,
                image_indexes=reference_indexes(
                    prepared,
                    "reference_image",
                    list(kwargs.get("reference_images") or []),
                ),
                video_indexes=reference_indexes(
                    prepared,
                    "reference_video",
                    list(kwargs.get("reference_videos") or []),
                ),
            )
        }
        if media:
            input_payload["media"] = media
        raw_generate_audio = kwargs.get("generate_audio")
        generate_audio = (
            capabilities.default_generate_audio
            if raw_generate_audio is None
            else bool(raw_generate_audio)
        )
        payload = {
            "model": self.config.model,
            "input": input_payload,
            "parameters": {
                "resolution": str(kwargs.get("resolution") or capabilities.default_resolution),
                "ratio": aspect_ratio or capabilities.default_aspect_ratio,
                "duration": int(duration),
                "audio": generate_audio,
                "prompt_extend": True,
                "watermark": False,
            },
        }
        url = _wan_endpoint(self.config.base_url, "submit")
        safe_url = safe_endpoint(url)
        headers = {
            "Authorization": f"Bearer {self.config.api_key}",
            "Content-Type": "application/json",
            "X-DashScope-Async": "enable",
        }
        if any(item["url"].startswith("oss://") for item in media):
            headers["X-DashScope-OssResourceResolve"] = "enable"
        logger.info(
            "wan3_outbound endpoint=%s model=%s mode=%s images=%d videos=%d audios=%d duration=%s resolution=%s ratio=%s",
            safe_url,
            self.config.model,
            generation_mode,
            prepared.reference_image_count,
            prepared.reference_video_count,
            prepared.reference_audio_count,
            payload["parameters"]["duration"],
            payload["parameters"]["resolution"],
            payload["parameters"]["ratio"],
        )
        async with httpx.AsyncClient(timeout=30, **submission_options(self.config, kwargs)) as client:
            try:
                response = await client.post(url, headers=headers, json=payload)
            except httpx.HTTPError as exc:
                logger.warning("wan3_network_error endpoint=%s error_type=%s", safe_url, type(exc).__name__)
                raise Wan3GenerationError(
                    "Wan 3 视频供应商网络请求失败："
                    + network_error_detail(exc, secrets=(self.config.api_key,))
                ) from exc
        response_request_id = request_id(response)
        check_upstream_response(response)
        if response.status_code >= 400:
            detail = http_provider_error(response)
            suffix = f"，request_id={response_request_id}" if response_request_id else ""
            if detail:
                raise Wan3GenerationError(
                    f"Wan 3 视频请求失败：{detail}（HTTP {response.status_code}{suffix}）"
                )
            raise Wan3GenerationError(f"Wan 3 视频请求失败（HTTP {response.status_code}{suffix}）")
        try:
            data = response.json()
        except ValueError as exc:
            raise Wan3GenerationError("Wan 3 返回了无法解析的响应") from exc
        if error := provider_error(data):
            raise Wan3GenerationError(f"Wan 3 返回错误：{error}")
        output = data.get("output")
        task_id = output.get("task_id") if isinstance(output, dict) else None
        if not isinstance(task_id, str) or not task_id.strip():
            raise Wan3GenerationError("Wan 3 未返回任务 ID")
        return task_id.strip()

    async def query(self, external_task_id: str) -> dict[str, Any]:
        url = _wan_endpoint(self.config.base_url, "query", external_task_id)
        safe_url = safe_endpoint(url)
        headers = {"Authorization": f"Bearer {self.config.api_key}"}
        async with httpx.AsyncClient(timeout=30) as client:
            try:
                response = await client.get(url, headers=headers)
            except httpx.HTTPError as exc:
                logger.warning("wan3_query_network_error endpoint=%s error_type=%s", safe_url, type(exc).__name__)
                raise Wan3GenerationError(
                    "查询 Wan 3 视频任务时网络请求失败："
                    + network_error_detail(exc, secrets=(self.config.api_key,))
                ) from exc
        response_request_id = request_id(response)
        check_upstream_response(response)
        if response.status_code >= 400:
            detail = http_provider_error(response)
            suffix = f"，request_id={response_request_id}" if response_request_id else ""
            if detail:
                raise Wan3GenerationError(
                    f"查询 Wan 3 视频任务失败：{detail}（HTTP {response.status_code}{suffix}）"
                )
            raise Wan3GenerationError(f"查询 Wan 3 视频任务失败（HTTP {response.status_code}{suffix}）")
        try:
            data = response.json()
        except ValueError as exc:
            raise Wan3GenerationError("Wan 3 返回了无法解析的任务状态") from exc
        output = data.get("output")
        if not isinstance(output, dict):
            raise Wan3GenerationError("Wan 3 任务响应缺少 output 数据")
        status = str(output.get("task_status") or "").upper()
        logger.info(
            "wan3_query task=%s status=%s request_id=%s",
            external_task_id,
            status,
            response_request_id or data.get("request_id") or "-",
        )
        if status == "SUCCEEDED":
            usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
            metadata: dict[str, Any] = {
                "usage": usage,
                "duration": usage.get("output_video_duration", usage.get("duration")),
                "resolution": usage.get("SR"),
                "ratio": usage.get("ratio"),
                "fps": usage.get("fps"),
            }
            if last_frame_url := provider_last_frame_url(output):
                metadata["last_frame_url"] = last_frame_url
            return self._build_result(
                TaskStatusEnum.completed,
                progress=100,
                url=video_url(output),
                **metadata,
            )
        if status == "FAILED":
            return self._build_result(
                TaskStatusEnum.failed,
                error=public_task_error(output, provider_error(output) or localized_message('Wan 3 视频生成任务失败')),
            )
        if status == "CANCELED":
            return self._build_result(
                TaskStatusEnum.cancelled,
                error=public_task_error(output, provider_error(output) or "Wan 3 视频生成任务已取消"),
            )
        if status == "UNKNOWN":
            return self._build_result(
                TaskStatusEnum.failed,
                error="Wan 3 任务不存在或已超过 24 小时有效期",
            )
        if status == "PENDING":
            return self._build_result(TaskStatusEnum.queued)
        if status == "RUNNING":
            return self._build_result(TaskStatusEnum.running)
        raise Wan3GenerationError(f"Wan 3 返回未知任务状态：{status or 'empty'}")
