"""ImagineArt 视频生成适配器。

Submit: POST {base_url}/video/generate
Query:  GET  {base_url}/generations/{task_id}/status
Auth:   Bearer {api_key}

模型目录（https://api.imagine.art/v1/models）里 Seedance 与 MiniMax H3
按用途拆成三个变体：纯文本用基础模型，首尾帧用 ``-frames``，
参考素材用 ``-references``（MiniMax H3 没有参考素材变体）。
只发送目录里声明的输入。
"""

from __future__ import annotations

import logging
import re
from typing import Any

import httpx

from services import imagineart
from services.video.base import BaseVideoGenerator, VideoProviderError
from services.video.capabilities import capabilities_for_config, validate_selection
from services.video.content import prepare_video_content, render_reference_prompt
from services.video.public_media import public_media_url
from utils.enums import TaskStatusEnum

logger = logging.getLogger(__name__)


def _base_model(model: str) -> str:
    base = (model or "").strip()
    for suffix in ("-frames", "-references"):
        base = base.removesuffix(suffix)
    return base


class ImagineArtVideoGenerator(BaseVideoGenerator):
    """ImagineArt 异步视频接口（Seedance / MiniMax H3）。"""

    async def submit(
        self,
        prompt: str,
        negative_prompt: str = "",
        subjects: list[dict[str, Any]] | None = None,
        duration: float = 6.0,
        aspect_ratio: str = "16:9",
        **kwargs,
    ) -> str:
        del negative_prompt  # ImagineArt 目录里没有独立的 negative_prompt 输入。
        base_model = _base_model(self.config.model)
        is_minimax = base_model.lower().startswith("minimax-")
        if not is_minimax and not base_model.lower().startswith("seedance-"):
            raise VideoProviderError(
                "ImagineArt 视频协议目前支持 Seedance 与 MiniMax H3，"
                "请填写模型目录中的模型 ID（如 seedance-2.0、minimax-h3）",
                submission_uncertain=False,
            )
        mode = str(kwargs.get("generation_mode") or "reference")
        caps = capabilities_for_config(self.config)
        selection = validate_selection(
            caps, generation_mode=mode, resolution=kwargs.get("resolution"),
            aspect_ratio=aspect_ratio, duration=duration,
            output_format=kwargs.get("output_format"),
            generate_audio=kwargs.get("generate_audio"),
            return_last_frame=kwargs.get("return_last_frame"),
        )
        images = kwargs.get("reference_images") or []
        videos = kwargs.get("reference_videos") or []
        prepared = prepare_video_content(
            prompt=prompt, subjects=subjects, generation_mode=mode,
            max_reference_images=caps.max_reference_images,
            first_frame_url=kwargs.get("first_frame_url"),
            last_frame_url=kwargs.get("last_frame_url"),
            reference_images=images, reference_videos=videos,
            reference_audios=kwargs.get("reference_audios") or [],
        )
        final_prompt = render_reference_prompt(
            prepared, images, videos, kwargs.get("reference_video_names") or []
        )
        if len(final_prompt) > 2000:
            raise VideoProviderError(
                "ImagineArt 视频提示词不能超过 2000 个字符", submission_uncertain=False
            )

        frames: dict[str, str] = {}
        references: dict[str, list[str]] = {
            "reference_image": [], "reference_video": [], "reference_audio": [],
        }
        for item in prepared.items[1:]:
            url = item[item["type"]]["url"]
            if item["role"] in {"first_frame", "last_frame"}:
                frames[item["role"]] = url
            else:
                references[item["role"]].append(url)

        model_input: dict[str, Any] = {"prompt": final_prompt}
        if selection.duration != -1:
            model_input["duration"] = selection.duration
        # 目录里分辨率写作 720P / 768P，后台能力表里是 720p。
        model_input["resolution"] = re.sub(r"(\d)p$", r"\1P", selection.resolution)
        model_input["aspect_ratio"] = selection.aspect_ratio

        if mode == "keyframes":
            if "first_frame" not in frames:
                raise VideoProviderError(
                    "首尾帧模式需要首帧图片", submission_uncertain=False
                )
            model = f"{base_model}-frames"
            model_input["image_url"] = frames["first_frame"]
            if "last_frame" in frames:
                model_input["end_image_url"] = frames["last_frame"]
            if is_minimax:
                model_input["generate_audio"] = selection.generate_audio
        elif references["reference_video"]:
            raise VideoProviderError(
                "ImagineArt 的 Seedance / MiniMax H3 不接受参考视频",
                submission_uncertain=False,
            )
        elif is_minimax:
            if references["reference_image"] or references["reference_audio"]:
                raise VideoProviderError(
                    "MiniMax H3 在 ImagineArt 目录中没有参考素材变体，"
                    "请用首尾帧或纯文本生成",
                    submission_uncertain=False,
                )
            model = base_model
            model_input["generate_audio"] = selection.generate_audio
        elif references["reference_image"] or references["reference_audio"]:
            if not references["reference_image"]:
                raise VideoProviderError(
                    "参考音频需要同时提供参考图片", submission_uncertain=False
                )
            model = f"{base_model}-references"
            model_input["reference_image_urls"] = references["reference_image"]
            if references["reference_audio"]:
                model_input["reference_audio_urls"] = references["reference_audio"]
            # 只有 -references 变体声明了 generate_audio。
            model_input["generate_audio"] = selection.generate_audio
        else:
            model = base_model

        logger.info(
            "imagineart_video_outbound model=%s mode=%s images=%d audios=%d "
            "duration=%s resolution=%s ratio=%s",
            model, mode, len(references["reference_image"]),
            len(references["reference_audio"]), selection.duration,
            model_input["resolution"], selection.aspect_ratio,
        )
        try:
            async with httpx.AsyncClient(timeout=60) as client:
                resolved: dict[str, str] = {}

                async def resolve(source: str) -> str:
                    if source not in resolved:
                        resolved[source] = await imagineart.resolve_media_url(
                            client, self.config.base_url, self.config.api_key, source
                        )
                    return resolved[source]

                for key in ("image_url", "end_image_url"):
                    if key in model_input:
                        model_input[key] = await resolve(model_input[key])
                for key in ("reference_image_urls", "reference_audio_urls"):
                    if key in model_input:
                        model_input[key] = [await resolve(url) for url in model_input[key]]
                return await imagineart.submit(
                    client, self.config.base_url, self.config.api_key,
                    "video", model, model_input,
                )
        except imagineart.ImagineArtError as exc:
            message = str(exc)
            if self.config.api_key:
                message = message.replace(self.config.api_key, "[redacted]")
            raise VideoProviderError(
                message, submission_uncertain=exc.submission_uncertain,
                status_code=exc.status_code,
            ) from exc

    async def query(self, external_task_id: str) -> dict[str, Any]:
        try:
            async with httpx.AsyncClient(timeout=60) as client:
                data = await imagineart.generation_status(
                    client, self.config.base_url, self.config.api_key, external_task_id
                )
        except imagineart.ImagineArtError as exc:
            message = str(exc)
            if self.config.api_key:
                message = message.replace(self.config.api_key, "[redacted]")
            raise VideoProviderError(
                message, submission_uncertain=False, status_code=exc.status_code
            ) from exc
        status = str(data.get("status") or "").lower()
        logger.info("imagineart_video_query task=%s status=%s", external_task_id, status)
        if status == "completed":
            outputs = data.get("videos")
            url = outputs[0].get("url") if isinstance(outputs, list) and outputs \
                and isinstance(outputs[0], dict) else None
            if not isinstance(url, str) or not url:
                raise VideoProviderError("ImagineArt 视频任务已完成但未返回成片地址")
            return self._build_result(
                TaskStatusEnum.completed, progress=100, url=public_media_url(url)
            )
        if status == "failed":
            return self._build_result(
                TaskStatusEnum.failed, error="ImagineArt 视频生成任务失败"
            )
        if status in {"pending", "queued"}:
            return self._build_result(TaskStatusEnum.queued)
        if status in {"processing", "running", "in_progress"}:
            return self._build_result(TaskStatusEnum.running)
        raise VideoProviderError(f"ImagineArt 返回未知任务状态：{status or 'empty'}")
