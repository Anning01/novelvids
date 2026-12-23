"""异步视频生成与素材上传协议。"""
import logging
import mimetypes
import re
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import quote
from uuid import uuid4

import httpx
from pydantic import BaseModel, Field, ValidationError

from services.oss import normalize_media_url
from services.oss.studio_client import open_source, retain_remote
from services.oss.temporary import suppress_signed_queries
from services.video.base import BaseVideoGenerator, VideoProviderError
from services.video.capabilities import capabilities_for_config, validate_selection, video_limits
from services.video.content import prepare_video_content, render_reference_prompt
from services.video.provider_http import network_error_detail, public_provider_error, request_id
from services.video.public_media import public_media_url
from utils.enums import TaskStatusEnum

logger = logging.getLogger(__name__)


class Receipt(BaseModel):
    id: str = Field(min_length=1, pattern=r"\S")


class Output(BaseModel):
    url: str | None = None


class Task(BaseModel):
    status: str
    progress: int | None = Field(default=None, ge=0, le=100)
    estimatedProgress: int | None = Field(default=None, ge=0, le=100)
    downloadUrl: str | None = None
    results: list[Output] = Field(default_factory=list)


class ReferenceTaskGenerator(BaseVideoGenerator):
    @property
    def request_model(self):
        return (self.config.processing_options or {}).get("request_model") or self.config.model

    async def _request(self, method, path, *, request_key=None, **kwargs):
        root = self.config.base_url.rstrip("/").removesuffix("/video/generations").removesuffix("/v1")
        headers = {"Authorization": f"Bearer {self.config.api_key}"}
        if request_key:
            headers["Idempotency-Key"] = request_key
        try:
            async with httpx.AsyncClient(timeout=60) as client:
                response = await client.request(method, f"{root}/v1/{path}", headers=headers, **kwargs)
        except httpx.HTTPError as exc:
            uncertain = bool(request_key) and not isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout))
            raise VideoProviderError(
                "接口网络请求失败：" + network_error_detail(exc, secrets=(self.config.api_key,)),
                submission_uncertain=uncertain,
            ) from None
        logger.info("video_response operation=%s status=%d", method, response.status_code)
        try:
            body = response.json()
        except ValueError:
            body = None
        if not response.is_success:
            raise VideoProviderError(public_provider_error(body, status_code=response.status_code,
                transport_request_id=request_id(response), secrets=(self.config.api_key,)),
                status_code=response.status_code,
                submission_uncertain=bool(request_key) and (response.status_code >= 500 or response.status_code == 408))
        if not isinstance(body, dict):
            raise VideoProviderError("视频接口返回了无效响应", submission_uncertain=bool(request_key))
        return self._decode(body, bool(request_key))

    def _decode(self, body, submitting):
        if not isinstance(body.get("data"), dict):
            raise VideoProviderError("视频接口返回了无效响应", submission_uncertain=submitting)
        return body["data"]

    async def _upload(self, kind, name, source):
        async def upload_file(local, content_type=None):
            with open_source(local) as (detected_type, stream):
                mime = content_type or detected_type
                if mime.split("/", 1)[0] != kind:
                    raise VideoProviderError("参考素材类型与文件不符")
                filename = name + (mimetypes.guess_extension(mime) or "")
                return await self._send_file(kind, (filename, stream, mime))
        if source.startswith(("data:", "/media/")):
            data = await upload_file(source)
        elif source.startswith("https://") and not (normalize_media_url(source) or source).startswith("uploads/"):
            with TemporaryDirectory(prefix="guangying-reference-") as directory:
                suppress_signed_queries()
                try:
                    original = await retain_remote(source, Path(directory))
                except (httpx.HTTPError, ValueError, OSError):
                    raise VideoProviderError("远程参考素材读取失败") from None
                data = await upload_file(original.path, original.content_type)
        else:
            from services.resource_storage import resource_storage
            async with resource_storage.materialize(source) as local:
                data = await upload_file(local)
        return self._asset(kind, name, data)

    async def submit(self, prompt, negative_prompt="", subjects=None, duration=5, aspect_ratio="9:16", **kwargs):
        caps = capabilities_for_config(self.config)
        mode = kwargs.get("generation_mode", "reference")
        selected = validate_selection(caps, generation_mode=mode, resolution=kwargs.get("resolution"),
            aspect_ratio=aspect_ratio, duration=duration, output_format=kwargs.get("output_format"),
            generate_audio=kwargs.get("generate_audio"), return_last_frame=kwargs.get("return_last_frame"))
        images = kwargs.get("reference_images") or []
        videos = kwargs.get("reference_videos") or []
        prepared = prepare_video_content(prompt=prompt, subjects=subjects, generation_mode=mode,
            max_reference_images=caps.max_reference_images, reference_images=images,
            reference_videos=videos, reference_audios=kwargs.get("reference_audios"))
        rendered = render_reference_prompt(prepared, images, videos, kwargs.get("reference_video_names") or [])
        limits = video_limits(self.config)
        maximum = limits.max_prompt_length if limits else 20000
        if not rendered.strip() or len(rendered) > maximum:
            raise VideoProviderError(f"视频提示词须为 1–{maximum} 个字符")
        if limits and len(prepared.items) - 1 > limits.max_references:
            raise VideoProviderError("参考素材总数超出模型限制")
        if (
            (caps.max_reference_images is not None and prepared.reference_image_count > caps.max_reference_images)
            or (caps.max_reference_videos is not None and prepared.reference_video_count > caps.max_reference_videos)
            or (caps.max_reference_audios is not None and prepared.reference_audio_count > caps.max_reference_audios)
        ):
            raise VideoProviderError("参考素材数量超出模型限制")
        counts = Counter()
        assets = []
        for item in prepared.items[1:]:
            kind = item["type"].removesuffix("_url")
            counts[kind] += 1
            assets.append(await self._upload(kind, f"{kind}{counts[kind]}", item[item["type"]]["url"]))
        key = str(kwargs.get("provider_request_key") or uuid4())
        data = await self._create(rendered, selected, assets, key)
        try:
            return Receipt.model_validate(data).id
        except ValidationError:
            raise VideoProviderError("未返回任务编号", submission_uncertain=True) from None


class GuangyingGenerator(ReferenceTaskGenerator):
    async def _send_file(self, kind, file):
        return await self._request("POST", "media/uploads", data={"type": kind}, files={"file": file})

    def _asset(self, kind, name, data):
        try:
            file_id = Receipt.model_validate(data).id
        except ValidationError:
            raise VideoProviderError("未返回素材编号") from None
        return {"type": kind, "name": name, "fileId": file_id}

    async def _create(self, rendered, selected, assets, key):
        payload = {"model": self.request_model, "prompt": rendered, "ratio": selected.aspect_ratio,
                   "resolution": selected.resolution, "duration": selected.duration, "assets": assets, "nativeFace": False}
        return await self._request("POST", "video/generations", request_key=key, json=payload)

    async def query(self, external_task_id):
        data = await self._request("GET", "tasks/" + quote(external_task_id, safe=""))
        try:
            task = Task.model_validate(data)
        except ValidationError:
            raise VideoProviderError("返回了无效任务状态") from None
        if task.status == "succeeded":
            url = task.downloadUrl or next((result.url for result in task.results if result.url), None)
            if not url:
                raise VideoProviderError("任务已完成，成片地址尚未就绪")
            return self._build_result(TaskStatusEnum.completed, progress=100, url=public_media_url(url))
        if task.status == "failed":
            return self._build_result(TaskStatusEnum.failed, error=public_provider_error(data, secrets=(self.config.api_key,)))
        if task.status == "requires_attention":
            raise VideoProviderError("任务需人工核对，请保留任务编号")
        states = {"queued": TaskStatusEnum.queued, "processing": TaskStatusEnum.running}
        if task.status not in states:
            raise VideoProviderError("返回未知任务状态")
        return self._build_result(states[task.status], progress=task.progress if task.progress is not None else task.estimatedProgress)


class VideoTasksGenerator(ReferenceTaskGenerator):
    def _decode(self, body, submitting):
        return body

    async def _send_file(self, kind, file):
        return await self._request("POST", "input-assets", params={"kind": kind}, files={"files": file})

    def _asset(self, kind, name, data):
        try:
            url = Output.model_validate(data["data"][0]).url
        except (ValidationError, IndexError, KeyError, TypeError):
            url = None
        if not url or not url.startswith("https://"):
            raise VideoProviderError("参考素材上传未返回有效地址")
        return kind, public_media_url(url)

    async def _create(self, rendered, selected, assets, key):
        labels = {"image": "图片", "video": "视频", "audio": "音频"}
        prompt = re.sub(r"@(image|video|audio)(\d+)", lambda m: labels[m[1]] + m[2], rendered)
        payload = dict(model=self.request_model, prompt=prompt, aspect_ratio=selected.aspect_ratio,
                       duration=selected.duration, resolution=selected.resolution)
        fields = {"image": "images", "video": "videos", "audio": "audio"}
        for kind, url in assets:
            payload.setdefault(fields[kind], []).append(url)
        body = await self._request("POST", "videos/generations", request_key=key, json=payload)
        if body.get("status") in ("failed", "cancelled", "canceled"):
            raise VideoProviderError(public_provider_error(body, secrets=(self.config.api_key,)) or "视频任务未受理")
        return body

    def download(self, url):
        if url.startswith("https://"):
            return public_media_url(url), {}
        if not re.fullmatch(r"/v1/videos/[A-Za-z0-9_-]+/content(?:\?[^#\s]*)?", url):
            raise VideoProviderError("成片地址无效")
        root = self.config.base_url.rstrip("/").removesuffix("/v1")
        return root + url, {"Authorization": f"Bearer {self.config.api_key}"}

    async def query(self, external_task_id):
        body = await self._request("GET", "videos/" + quote(external_task_id, safe=""))
        status = body.get("status")
        if status == "succeeded":
            url = body.get("download_url")
            if not isinstance(url, str):
                raise VideoProviderError("成片地址尚未就绪")
            self.download(url)
            return self._build_result(TaskStatusEnum.completed, progress=100, url=url)
        if status in ("failed", "cancelled", "canceled"):
            return self._build_result(TaskStatusEnum.failed, error=public_provider_error(body, secrets=(self.config.api_key,)) or "视频任务失败或已取消")
        progress = body.get("progress")
        if type(progress) is not int or not 0 <= progress <= 100:
            progress = None
        if status in ("created", "queued", "pending"):
            return self._build_result(TaskStatusEnum.queued, progress=progress)
        if status in ("submitting", "running", "processing", "in_progress"):
            return self._build_result(TaskStatusEnum.running, progress=progress)
        raise VideoProviderError("视频任务状态未知")
