"""光影异步视频生成与素材上传协议。"""
import logging
import mimetypes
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
from services.video.capabilities import capabilities_for_config, validate_selection
from services.video.content import prepare_video_content, render_reference_prompt
from services.video.provider_http import public_provider_error, request_id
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


class GuangyingGenerator(BaseVideoGenerator):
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
            raise VideoProviderError("光影接口网络请求失败", submission_uncertain=uncertain) from None
        logger.info("guangying_response operation=%s status=%d", method, response.status_code)
        try:
            body = response.json()
        except ValueError:
            body = None
        if not response.is_success:
            raise VideoProviderError(public_provider_error(body, status_code=response.status_code,
                transport_request_id=request_id(response), secrets=(self.config.api_key,)),
                status_code=response.status_code,
                submission_uncertain=bool(request_key) and (response.status_code >= 500 or response.status_code == 408))
        if not isinstance(body, dict) or not isinstance(body.get("data"), dict):
            raise VideoProviderError("光影接口返回了无效响应", submission_uncertain=bool(request_key))
        return body["data"]

    async def _upload(self, kind, name, source):
        async def upload_file(local, content_type=None):
            with open_source(local) as (detected_type, stream):
                mime = content_type or detected_type
                if mime.split("/", 1)[0] != kind:
                    raise VideoProviderError("光影参考素材类型与文件不符")
                filename = name + (mimetypes.guess_extension(mime) or "")
                return await self._request("POST", "media/uploads", data={"type": kind},
                                           files={"file": (filename, stream, mime)})
        if source.startswith(("data:", "/media/")):
            data = await upload_file(source)
        elif source.startswith("https://") and not (normalize_media_url(source) or source).startswith("uploads/"):
            with TemporaryDirectory(prefix="guangying-reference-") as directory:
                suppress_signed_queries()
                try:
                    original = await retain_remote(source, Path(directory))
                except (httpx.HTTPError, ValueError, OSError):
                    raise VideoProviderError("光影远程参考素材读取失败") from None
                data = await upload_file(original.path, original.content_type)
        else:
            from services.resource_storage import resource_storage
            async with resource_storage.materialize(source) as local:
                data = await upload_file(local)
        try:
            file_id = Receipt.model_validate(data).id
        except ValidationError:
            raise VideoProviderError("光影未返回素材编号") from None
        return {"type": kind, "name": name, "fileId": file_id}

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
        if not rendered.strip() or len(rendered) > 20000:
            raise VideoProviderError("光影视频提示词须为 1–20000 个字符")
        if (prepared.reference_image_count > caps.max_reference_images
            or prepared.reference_video_count > caps.max_reference_videos
            or prepared.reference_audio_count > caps.max_reference_audios):
            raise VideoProviderError("光影参考素材数量超出模型限制")
        counts = Counter()
        assets = []
        for item in prepared.items[1:]:
            kind = item["type"].removesuffix("_url")
            counts[kind] += 1
            assets.append(await self._upload(kind, f"{kind}{counts[kind]}", item[item["type"]]["url"]))
        payload = {"model": self.config.model, "prompt": rendered, "ratio": selected.aspect_ratio,
                   "resolution": selected.resolution, "duration": selected.duration, "assets": assets, "nativeFace": False}
        logger.info("guangying_submit resolution=%s duration=%d assets=%d", selected.resolution, selected.duration, len(assets))
        data = await self._request("POST", "video/generations", request_key=str(kwargs.get("provider_request_key") or uuid4()), json=payload)
        try:
            return Receipt.model_validate(data).id
        except ValidationError:
            raise VideoProviderError("光影未返回任务编号", submission_uncertain=True) from None

    async def query(self, external_task_id):
        data = await self._request("GET", "tasks/" + quote(external_task_id, safe=""))
        try:
            task = Task.model_validate(data)
        except ValidationError:
            raise VideoProviderError("光影返回了无效任务状态") from None
        if task.status == "succeeded":
            url = task.downloadUrl or next((result.url for result in task.results if result.url), None)
            if not url:
                raise VideoProviderError("光影任务已完成，成片地址尚未就绪")
            return self._build_result(TaskStatusEnum.completed, progress=100, url=public_media_url(url))
        if task.status == "failed":
            return self._build_result(TaskStatusEnum.failed, error=public_provider_error(data, secrets=(self.config.api_key,)))
        if task.status == "requires_attention":
            raise VideoProviderError("光影任务需人工核对，请保留任务编号")
        states = {"queued": TaskStatusEnum.queued, "processing": TaskStatusEnum.running}
        if task.status not in states:
            raise VideoProviderError("光影返回未知任务状态")
        return self._build_result(states[task.status], progress=task.progress if task.progress is not None else task.estimatedProgress)
