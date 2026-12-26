
from utils.messages import localized_message

import base64
import binascii
import logging
import os
import re
from pathlib import Path
from urllib.parse import urlparse

import httpx

from config import settings
from models.asset import Asset
from models.asset_variant import AssetVariant
from services.ai_task_executor import BaseTaskHandler
from prompts.styles import image_project_style_suffix
from services.cover_derivatives import (
    ensure_image_derivatives,
    write_local_cover_derivatives,
)
from services.image_inputs import resolve_reference_images
from services.reference.generator import generate_for_sora_consistency
from utils.enums import AssetTypeEnum, ImageSourceEnum
from utils.image_protocol import is_cat_media_api

logger = logging.getLogger(__name__)


def _generation_suffix(
    run_id: object,
    index: int,
    variant_id: int | None = None,
) -> str:
    safe_run_id = re.sub(r"[^a-zA-Z0-9_-]", "", str(run_id or ""))
    if not safe_run_id:
        if variant_id is not None:
            return f"_variant{variant_id}_{index + 1}"
        return "" if index == 0 else f"_candidate{index + 1}"
    variant_part = f"_variant{variant_id}" if variant_id is not None else ""
    image_part = "" if index == 0 else f"_{index + 1}"
    return f"{variant_part}_generation_{safe_run_id}{image_part}"


def _image_extension(content: bytes) -> str:
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if content.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if content.startswith(b"RIFF") and content[8:12] == b"WEBP":
        return ".webp"
    if content.startswith((b"GIF87a", b"GIF89a")):
        return ".gif"
    raise RuntimeError(localized_message('生图供应商返回了不支持的图片格式'))


async def _store_asset_image(content: bytes, extension: str, asset_id: int, suffix: str = "", *, keep_local=False) -> str:
    """图片落库：OSS 启用时经内网上传并返回公网 URL，否则存本地磁盘。"""
    from services.oss import make_upload_key, oss

    if oss.enabled and not keep_local:
        key = make_upload_key(None, f"asset-{asset_id}{suffix}{extension}")
        await oss.put_bytes(key, content, _content_type_for(extension))
        try:
            await ensure_image_derivatives(key, content, force=True)
        except ValueError:
            logger.warning(
                "Generated asset image has no decodable thumbnail: asset_id=%s",
                asset_id,
            )
        # 落库存 key，读取时再由 resolve_media_url 重新签发临时 URL
        return key
    asset_dir = os.path.join(settings.MEDIA_PATH, "assets")
    os.makedirs(asset_dir, exist_ok=True)
    filename = f"{asset_id}{suffix}{extension}"
    destination = Path(asset_dir) / filename
    temporary = destination.with_suffix(destination.suffix + ".tmp")
    temporary.write_bytes(content)
    temporary.replace(destination)
    reference = f"/media/assets/{filename}"
    try:
        write_local_cover_derivatives(
            Path(settings.MEDIA_PATH),
            reference,
            content,
            force=True,
        )
    except ValueError:
        logger.warning(
            "Generated asset image has no decodable thumbnail: asset_id=%s",
            asset_id,
        )
    return reference


def _content_type_for(extension: str) -> str:
    return {
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".webp": "image/webp",
        ".gif": "image/gif",
    }.get(extension, "application/octet-stream")


def _save_base64_image(encoded: str, asset_id: int, suffix: str = "") -> str:
    payload = (
        encoded.split(",", 1)[1]
        if encoded.startswith("data:") and "," in encoded
        else encoded
    )
    try:
        content = base64.b64decode(payload, validate=True)
    except (binascii.Error, ValueError) as error:
        raise RuntimeError(localized_message('生图供应商返回了无效的 base64 图片')) from error
    extension = _image_extension(content)
    # 与 _store_asset_image 的本地分支保持一致（OSS 场景由异步包装处理）
    asset_dir = os.path.join(settings.MEDIA_PATH, "assets")
    os.makedirs(asset_dir, exist_ok=True)
    filename = f"{asset_id}{suffix}{extension}"
    destination = Path(asset_dir) / filename
    temporary = destination.with_suffix(destination.suffix + ".tmp")
    temporary.write_bytes(content)
    temporary.replace(destination)
    reference = f"/media/assets/{filename}"
    try:
        write_local_cover_derivatives(
            Path(settings.MEDIA_PATH),
            reference,
            content,
            force=True,
        )
    except ValueError:
        logger.warning(
            "Generated asset image has no decodable thumbnail: asset_id=%s",
            asset_id,
        )
    return reference


async def _download_image(remote_url: str, asset_id: int, suffix: str = "") -> str:
    """下载远程图片到本地 MEDIA_PATH/assets/ 目录，返回可访问的相对路径。

    Args:
        remote_url: 远程图片 URL
        asset_id: 资产 ID（用于文件名）
        suffix: 文件名后缀，如 "_angle1"

    Returns:
        可通过 /media/ 前缀访问的路径，如 /media/assets/42.png
    """
    async with httpx.AsyncClient(timeout=60, follow_redirects=True) as client:
        response = await client.get(remote_url)
        response.raise_for_status()
        content = response.content
    return await _store_asset_image(content, _image_extension(content), asset_id, suffix)


async def _persist_generated_image(image, asset_id: int, suffix: str) -> str:
    from services.oss import oss

    remote_url = getattr(image, "url", None)
    if isinstance(remote_url, str) and remote_url:
        if getattr(image, "keep_local", False):
            content = await _fetch_image_bytes(remote_url)
            return await _store_asset_image(content, _image_extension(content), asset_id, suffix, keep_local=True)
        if oss.enabled:
            content = await _fetch_image_bytes(remote_url)
            return await _store_asset_image(content, _image_extension(content), asset_id, suffix)
        return await _download_image(remote_url, asset_id, suffix)
    encoded = getattr(image, "b64_json", None)
    if isinstance(encoded, str) and encoded:
        if oss.enabled:
            content = _decode_base64_image(encoded)
            return await _store_asset_image(content, _image_extension(content), asset_id, suffix)
        return _save_base64_image(encoded, asset_id, suffix)
    raise RuntimeError(localized_message('生图供应商返回的图片缺少 URL 和 base64 内容'))


async def _fetch_image_bytes(remote_url: str) -> bytes:
    import httpx

    async with httpx.AsyncClient(timeout=120, follow_redirects=True) as client:
        response = await client.get(remote_url)
        response.raise_for_status()
        return response.content


def _decode_base64_image(encoded: str) -> bytes:
    payload = (
        encoded.split(",", 1)[1]
        if encoded.startswith("data:") and "," in encoded
        else encoded
    )
    try:
        return base64.b64decode(payload, validate=True)
    except (binascii.Error, ValueError) as error:
        raise RuntimeError(localized_message('生图供应商返回了无效的 base64 图片')) from error


class AssetReferenceHandler(BaseTaskHandler):
    """资产参考图生成任务处理器。"""

    async def execute(self, request_params: dict) -> dict:
        """
        request_params:
            asset_id: int
            base_url: str
            api_key: str
            model: str
        """
        if request_params.get('operation') == 'storyboard_sheet_edit':
            from services.storyboard.sheets import execute_sheet_edit
            return await execute_sheet_edit(request_params)
        if request_params.get('operation') == 'storyboard_sheet':
            from services.storyboard.sheets import execute_sheet
            return await execute_sheet(request_params)
        asset_id = request_params["asset_id"]
        base_url = request_params["base_url"]
        api_key = request_params["api_key"]
        model = request_params["model"]
        api_protocol = request_params.get("api_protocol", "openai_compatible")
        variant_id = request_params.get("variant_id")
        generation_run_id = request_params.get("generation_run_id")
        prompt_language = request_params.get("prompt_language", "en")
        raw_reference_images = request_params.get("reference_images") or []
        try:
            reference_images = resolve_reference_images(raw_reference_images, cat_api=is_cat_media_api(api_protocol, api_key, base_url))
        except FileNotFoundError as error:
            raise RuntimeError(localized_message('参考图片不存在或已失效')) from error

        asset = await Asset.get(id=asset_id)
        variant = None
        if variant_id is not None:
            variant = await AssetVariant.get(id=variant_id, asset_id=asset_id)

        from services.creation_agent.media_execution import prepare_image_prompt
        await prepare_image_prompt(asset, variant, request_params)

        # 项目视觉风格 → 生图提示词定调（未知/未设置风格不注入）
        novel = await asset.novel
        from services.visual_styles import visual_style_service
        style_prompt = await visual_style_service.resolve_project_prompt(
            novel,
            kind="image",
            language=prompt_language,
            with_label=True,
        )
        from services.creation_agent.skill_execution import current_execution
        execution = current_execution.get()
        if execution or request_params.get('execution_mode') == 'media':
            style_prompt = ""


        # 构造生成所需的数据
        try:
            asset_type_enum = AssetTypeEnum(asset.asset_type)
            asset_type_name = asset_type_enum.name
        except ValueError:
            if asset.asset_type == 1:
                asset_type_name = "person"
            elif asset.asset_type == 2:
                asset_type_name = "scene"
            elif asset.asset_type == 3:
                asset_type_name = "item"
            else:
                asset_type_name = "unknown"

        metadata = {
            **(asset.metadata or {}),
            **((variant.metadata or {}) if variant else {}),
        }
        workbench = (
            metadata.get("workbench")
            if isinstance(metadata.get("workbench"), dict)
            else {}
        )
        resolution = request_params.get("resolution") or metadata.get("resolution") or workbench.get("resolution") or "2K"
        aspect_ratio = (
            request_params.get("aspect_ratio")
            or metadata.get("aspect_ratio")
            or workbench.get("aspectRatio")
            or "16:9"
        )
        generation_count = (
            request_params.get("generation_count")
            or metadata.get("generation_count")
            or workbench.get("generationCount")
            or 1
        )
        output_format = request_params.get("output_format") or "png"
        quality = request_params.get("quality")
        data = {
            "type": asset_type_name,
            "image_reference_bindings": request_params.get('image_reference_bindings', []),
            "canonical_name": asset.canonical_name,
            "base_traits": (
                variant.base_traits
                if variant and variant.base_traits
                else asset.base_traits
            ),
            "description": (
                variant.description
                if variant and variant.description
                else asset.description
            ),
            "metadata": metadata,
        }

        try:
            image_list = await generate_for_sora_consistency(
                data,
                base_url=base_url,
                api_key=api_key,
                api_protocol=api_protocol,
                model=model,
                reference_images=reference_images,
                resolution=resolution,
                aspect_ratio=aspect_ratio,
                count=generation_count,
                output_format=output_format,
                group_id=request_params.get("group_id"),
                config_id=request_params.get("model_config_id"),
                quality=quality,
                prompt_language=prompt_language,
                style_prompt=style_prompt,
                **({"frame_count": request_params.get("frame_count", 9), "frame_duration_ms": request_params.get("frame_duration_ms", 200)} if output_format == "gif" else {}),
            )

            result_urls = []
            not_applied_reason = None
            if image_list:
                for index, image in enumerate(image_list):
                    try:
                        suffix = _generation_suffix(
                            generation_run_id,
                            index,
                            variant.id if variant else None,
                        )
                        result_urls.append(
                            await _persist_generated_image(image, asset_id, suffix)
                        )
                    except Exception as error:
                        remote_url = getattr(image, "url", None)
                        logger.warning(
                            "Reference image download failed: asset_id=%s "
                            "image=%d host=%s error=%s",
                            asset_id,
                            index + 1,
                            urlparse(remote_url).netloc if remote_url else "base64",
                            type(error).__name__,
                        )

                from services.creation_objects import project_write
                async with project_write(asset.novel_id):
                    if not await Asset.with_deleted().filter(id=asset.id).exists() or (
                        variant and not await AssetVariant.with_deleted().filter(id=variant.id, asset_id=asset.id).exists()
                    ):
                        from models.novel import Novel
                        from services.deleted_media import enqueue_media
                        project = await Novel.get(id=asset.novel_id)
                        await enqueue_media(result_urls, project.team_id, asset_id=asset.id)
                        return {"image_count": len(image_list)}
                    if execution and execution.params.get('creation_plan_id'):
                        from services.creation_agent.media_preparation import validate_prepared_media
                        try:
                            await validate_prepared_media(execution, variant or asset)
                        except ValueError:
                            not_applied_reason = localized_message('生成期间内容已有新修改，图片已保留，未替换当前素材')
                    if request_params.get('execution_mode') == 'media':
                        from services.media_tasks import media_input_matches
                        if not await media_input_matches(request_params):
                            not_applied_reason = localized_message('生成期间内容已有新修改，图片已保留，未替换当前素材')
                    if not not_applied_reason:
                        if variant:
                            variant.images = result_urls
                            await variant.save(update_fields=["images", "updated_at"])
                        elif result_urls:
                            asset.main_image = result_urls[0]
                            asset.angle_image_1 = result_urls[1] if len(result_urls) > 1 else None
                            asset.angle_image_2 = result_urls[2] if len(result_urls) > 2 else None
                            asset.image_source = ImageSourceEnum.ai.value
                            asset.metadata = {**(asset.metadata or {}), "image_gallery": result_urls}
                            await asset.save(update_fields=["main_image", "angle_image_1", "angle_image_2", "image_source", "metadata", "updated_at"])

            if not result_urls:
                failure = RuntimeError(localized_message('参考图生成完成，但没有可持久化的图片'))
                failure.image_count = len(image_list or [])
                raise failure

            result = {"images": result_urls, "variant_id": variant.id if variant else None}
            if not_applied_reason:
                result['not_applied_reason'] = not_applied_reason
            if execution or request_params.get('execution_mode') == 'media':
                result["image_count"] = len(image_list)
            if reference_images:
                result["input_image_count"] = len(reference_images)
            return result

        except Exception as error:
            error_str = str(error)
            if "OutputImageSensitiveContentDetected" in error_str:
                raise RuntimeError(
                    localized_message('生成图像描述词过于血腥或者暴力，请修改提示词再次尝试')
                ) from error
            if raw_reference_images:
                from services.image_generation.reference_diagnostics import (
                    ReferenceImageDescriptor,
                    asset_category_label,
                    format_reference_image_error,
                )
                bindings = request_params.get("image_reference_bindings") or []
                category = asset_category_label(asset.asset_type)
                default_name = f"{asset.canonical_name}（{variant.name}）" if variant and variant.name else asset.canonical_name
                descriptors = []
                for idx, src in enumerate(raw_reference_images):
                    binding = bindings[idx] if idx < len(bindings) and isinstance(bindings[idx], dict) else {}
                    label_name = str(binding.get("label") or binding.get("name") or default_name).strip()
                    descriptors.append(ReferenceImageDescriptor(category=category, name=label_name, source=src))
                if friendly := format_reference_image_error(error_str, descriptors):
                    raise RuntimeError(friendly) from error
            raise
