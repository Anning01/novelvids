from __future__ import annotations

from utils.messages import localized_message

import logging
from datetime import datetime, timezone
from typing import Any, Optional, Type
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel, ValidationError
from tortoise.queryset import QuerySet

from controllers.config import ai_model_config_controller, general_config_controller
from models.ai_task import AiTask
from models.asset import Asset
from models.scene import Scene
from models.asset_variant import AssetVariant
from models.chapter import Chapter
from schemas.asset import AssetCreate, AssetImageEditCreate, AssetReferenceCreate, AssetUpdate
from schemas.asset_variant import AssetVariantCreate, AssetVariantPatch
from services.ai_task_executor import ai_task_executor
from services.cover_derivatives import ensure_image_derivatives
from services.prompt_revision import apply_prompt_precondition
from services.image_generation.capabilities import validate_selection
from services.oss import normalize_media_url, oss
from utils.crud import CRUDBase
from utils.decorators import atomic
from utils.enums import AiTaskTypeEnum, ImageSourceEnum, TaskStatusEnum
from utils.page import QueryBuilder, QueryParams
from controllers._creation import creation_write
from services.creation_objects import CreationObjects


def _normalize_asset_media(data: dict) -> dict:
    """写库前把资产图片字段中的签名 URL 降级为 OSS key，避免过期 403。"""
    for key in ("main_image", "angle_image_1", "angle_image_2"):
        raw = data.get(key)
        if isinstance(raw, str) and raw:
            data[key] = normalize_media_url(raw) or raw
    metadata = data.get("metadata")
    if isinstance(metadata, dict):
        gallery = metadata.get("image_gallery")
        if isinstance(gallery, list):
            metadata["image_gallery"] = [
                normalize_media_url(item) or item
                for item in gallery
                if isinstance(item, str)
            ]
        references = metadata.get("generation_reference_images")
        if isinstance(references, list):
            metadata["generation_reference_images"] = [
                normalize_media_url(item) or item
                for item in references
                if isinstance(item, str)
            ]
    return data


def _normalize_image_list(images: list[str]) -> list[str]:
    return [normalize_media_url(item) or item for item in images if item]


def _asset_image_references(data: dict) -> list[str]:
    references = [
        value
        for key in ("main_image", "angle_image_1", "angle_image_2")
        if isinstance((value := data.get(key)), str) and value
    ]
    metadata = data.get("metadata")
    if isinstance(metadata, dict):
        gallery = metadata.get("image_gallery")
        if isinstance(gallery, list):
            references.extend(
                value for value in gallery if isinstance(value, str) and value
            )
    return list(dict.fromkeys(references))


async def _ensure_asset_image_derivatives(references: list[str]) -> None:
    for reference in references:
        try:
            await ensure_image_derivatives(reference)
        except Exception as error:
            logger.warning(
                "asset image derivative failed: ref=%s error=%s",
                reference[:120],
                type(error).__name__,
            )


logger = logging.getLogger(__name__)


def _non_empty(value: Any) -> bool:
    return value not in (None, "", [], {})


def _ordered_union(*values: list[Any] | None) -> list[Any]:
    result: list[Any] = []
    for items in values:
        for item in items or []:
            if item not in result:
                result.append(item)
    return result


def _deep_merge(older: Any, newer: Any) -> Any:
    """Recursively merge dictionaries without letting empty new values erase data."""
    if not isinstance(older, dict) or not isinstance(newer, dict):
        return newer if _non_empty(newer) else older
    result = dict(older)
    for key, value in newer.items():
        if key in result:
            result[key] = _deep_merge(result[key], value)
        elif _non_empty(value):
            result[key] = value
    return result


def _asset_rank(asset: Asset) -> tuple[int, float, int]:
    updated_at = asset.updated_at or asset.created_at
    if updated_at is None:
        updated_at = datetime.min.replace(tzinfo=timezone.utc)
    if updated_at.tzinfo is None:
        updated_at = updated_at.replace(tzinfo=timezone.utc)
    return (
        int(asset.last_updated_chapter or 0),
        updated_at.timestamp(),
        int(asset.id),
    )


class AssetController(CRUDBase[Asset, AssetCreate, AssetUpdate]):
    def __init__(self):
        super().__init__(model=Asset)

    async def list(
        self,
        params: "QueryParams",
        response_model: Type[BaseModel],
        search_fields: Optional[list[str]] = None,
        base_query: Optional["QuerySet"] = None,
        *,
        source_chapter_numbers: list[int] | None = None,
    ) -> dict[str, dict[str, int | Any] | Any]:
        """
        按章节关联筛选资产，兼容单章 ID 和多章序号。
        """
        if base_query is None:
            base_query = self.model.all()
        # Load variants for the paginated asset set without one request per asset.
        base_query = base_query.prefetch_related("variants")

        required_chapter = None
        if params.filters and "chapter_id" in params.filters:
            try:
                chapter_id = int(params.filters.pop("chapter_id"))
                chapter = await Chapter.get_or_none(id=chapter_id)
                if chapter is None:
                    return await super().list(
                        params,
                        response_model,
                        search_fields,
                        base_query.filter(id__in=[]),
                    )
                required_chapter = chapter.number
                base_query = base_query.filter(novel_id=chapter.novel_id)
            except (ValueError, TypeError):
                pass  # 忽略无效的 chapter_id

        if required_chapter is not None or source_chapter_numbers:
            numbers = set(source_chapter_numbers or [])
            scoped = await QueryBuilder.apply_filters(base_query, self.model, params.filters)
            sources = await scoped.values_list("id", "source_chapters")
            matching_ids = []
            for asset_id, raw_chapters in sources:
                chapters = raw_chapters or []
                if required_chapter is not None and required_chapter not in chapters:
                    continue
                if not numbers or not numbers.isdisjoint(chapters):
                    matching_ids.append(asset_id)
            base_query = base_query.filter(id__in=matching_ids)

        effective_search_fields = search_fields or (
            ["canonical_name", "description"]
            if isinstance(params.search, str) and params.search
            else []
        )
        return await super().list(
            params,
            response_model,
            effective_search_fields,
            base_query,
        )

    async def create(self, obj_in: AssetCreate, *, number_if_taken: bool = False, **kwargs) -> Asset:
        data = obj_in.model_dump(exclude_unset=True)
        chapter_id = data.pop("chapter_id", None)
        data = _normalize_asset_media(data)
        if chapter_id is not None:
            chapter = await Chapter.get_or_none(id=chapter_id)
            if chapter is None:
                raise HTTPException(status_code=404, detail=localized_message('章节不存在'))
            if chapter.novel_id != data["novel_id"]:
                raise HTTPException(status_code=400, detail=localized_message('章节不属于当前项目'))
            source_chapters = list(data.get("source_chapters") or [])
            if chapter.number not in source_chapters:
                source_chapters.append(chapter.number)
            data["source_chapters"] = sorted(source_chapters)
            data["last_updated_chapter"] = max(
                int(data.get("last_updated_chapter") or 0),
                chapter.number,
            )
        novel_id = data.pop('novel_id')
        async with creation_write(novel_id):
            if chapter_id is not None and not await Chapter.filter(id=chapter_id, novel_id=novel_id, number=chapter.number).exists():
                raise HTTPException(409, localized_message('章节已移除或集号已修改，请重新选择'))
            if number_if_taken:
                base = data["canonical_name"]
                taken = set(await Asset.with_deleted().filter(
                    novel_id=novel_id, asset_type=data["asset_type"],
                ).values_list("canonical_name", flat=True))
                number = 2
                while data["canonical_name"] in taken:
                    suffix = f" {number}"
                    data["canonical_name"] = base[:100 - len(suffix)] + suffix
                    number += 1
            asset = await CreationObjects(novel_id).create_setting({**data, **kwargs})
        await _ensure_asset_image_derivatives(_asset_image_references(data))
        return asset

    async def update(self, asset_id: int, obj_in: AssetUpdate) -> Asset:
        return await self._edit_asset(asset_id, obj_in)

    async def _edit_asset(self, asset_id: int, obj_in: BaseModel) -> Asset:
        instance = await self.get(asset_id)
        data = _normalize_asset_media(obj_in.model_dump(exclude_unset=True))
        references = _asset_image_references(data)
        async with creation_write(instance.novel_id):
            instance = await self.get(asset_id)
            if data.pop('novel_id', instance.novel_id) != instance.novel_id:
                raise ValueError(localized_message('设定不能通过普通编辑转移项目'))
            data.pop('chapter_id', None)
            old_name = instance.canonical_name
            name = data.get('canonical_name', old_name)
            if name != old_name:
                data['aliases'] = list(dict.fromkeys([*(data.get('aliases', instance.aliases) or []), old_name]))
                await instance.fetch_related('scenes')
                for scene in instance.scenes:
                    values = CreationObjects.rename_reference_values({key: getattr(scene, key) for key in ('prompt', 'prompt_params', 'description')}, old_name, name)
                    if values:
                        await CreationObjects(instance.novel_id).ensure_idle('scene', scene)
                        scene.update_from_dict(values)
                        await scene.save(update_fields=[*values, 'updated_at'])
            if not await apply_prompt_precondition(instance, data, "base_traits"):
                instance = await super().patch(instance, data)
        await _ensure_asset_image_derivatives(references)
        return instance

    async def patch(self, asset_id: int, obj_in: AssetUpdate) -> Asset:
        return await self._edit_asset(asset_id, obj_in)

    async def remove(self, asset_id: int) -> None:
        from services.creative_deletion import delete_asset

        instance = await self.get(asset_id)
        await delete_asset(instance.id, instance.novel_id)

    async def reuse_in_chapter(self, asset_id: int, chapter_id: int) -> Asset:
        asset = await self.get(asset_id)
        async with creation_write(asset.novel_id):
            asset = await self.get(asset_id)
            chapter = await Chapter.get_or_none(id=chapter_id)
            if chapter is None:
                raise HTTPException(status_code=404, detail=localized_message('章节不存在'))
            if chapter.novel_id != asset.novel_id:
                raise HTTPException(status_code=400, detail=localized_message('资产与章节不属于同一项目'))
            source_chapters = list(asset.source_chapters or [])
            if chapter.number not in source_chapters:
                source_chapters.append(chapter.number)
                asset.source_chapters = sorted(source_chapters)
                asset.last_updated_chapter = max(
                    int(asset.last_updated_chapter or 0),
                    chapter.number,
                )
                await asset.save(
                    update_fields=[
                        "source_chapters",
                        "last_updated_chapter",
                        "updated_at",
                    ]
                )
            await asset.fetch_related("variants")
            return asset

    async def get_with_variants(self, asset_id: int) -> Asset:
        instance = await self.get(asset_id)
        await instance.fetch_related("variants")
        return instance

    async def merge(self, source_asset_id: int, target_asset_id: int) -> dict[str, Any]:
        source = await self.get(source_asset_id)
        async with creation_write(source.novel_id):
            return await self._merge_locked(source_asset_id, target_asset_id)

    async def _merge_locked(self, source_asset_id: int, target_asset_id: int) -> dict[str, Any]:
        """Merge source into target, preserving target identity and every useful field."""
        if source_asset_id == target_asset_id:
            raise HTTPException(status_code=400, detail=localized_message('不能合并同一个资产'))

        locked_assets = await Asset.filter(
            id__in=[source_asset_id, target_asset_id]
        ).select_for_update()
        by_id = {asset.id: asset for asset in locked_assets}
        source = by_id.get(source_asset_id)
        target = by_id.get(target_asset_id)
        if source is None or target is None:
            raise HTTPException(status_code=404, detail=localized_message('待合并资产不存在'))
        if source.novel_id != target.novel_id:
            raise HTTPException(status_code=400, detail=localized_message('只能合并同一项目内的资产'))
        if source.asset_type != target.asset_type:
            raise HTTPException(status_code=400, detail=localized_message('只能合并相同类型的资产'))

        if (await Scene.with_deleted().filter(assets__id__in=[source.id, target.id], deleted_at__not_isnull=True).exists()
            or await AssetVariant.with_deleted().filter(asset_id__in=[source.id, target.id], deleted_at__not_isnull=True).exists()):
            raise HTTPException(409, localized_message('资产关联了已移除的分镜或形态，请先恢复相关对象再合并，以保留恢复关系'))

        active_tasks = await AiTask.filter(
            task_type=AiTaskTypeEnum.reference_image.value,
            status__in=[
                TaskStatusEnum.pending.value,
                TaskStatusEnum.running.value,
                TaskStatusEnum.queued.value,
            ],
        )
        busy_ids = {
            int(task.request_params.get("asset_id"))
            for task in active_tasks
            if task.request_params.get("asset_id") is not None
        }
        if source.id in busy_ids or target.id in busy_ids:
            raise HTTPException(
                status_code=409,
                detail=localized_message('资产正在生成参考图，请等待任务完成后再合并'),
            )

        newer, older = sorted((source, target), key=_asset_rank, reverse=True)
        final_name = newer.canonical_name or older.canonical_name
        aliases = _ordered_union(
            [source.canonical_name, target.canonical_name],
            source.aliases,
            target.aliases,
        )
        aliases = [value for value in aliases if value and value != final_name]
        source_chapters = sorted({
            int(chapter)
            for chapter in _ordered_union(
                source.source_chapters,
                target.source_chapters,
            )
        })

        image_candidates: list[tuple[str, Asset]] = []
        for asset in (newer, older):
            for image in (
                asset.main_image,
                asset.angle_image_1,
                asset.angle_image_2,
            ):
                if image and all(existing[0] != image for existing in image_candidates):
                    image_candidates.append((image, asset))
        selected_images = image_candidates[:3]
        image_source_asset = selected_images[0][1] if selected_images else None

        merged_metadata = _deep_merge(
            older.metadata if isinstance(older.metadata, dict) else {},
            newer.metadata if isinstance(newer.metadata, dict) else {},
        )
        merge_history = list(merged_metadata.get("merge_history") or [])
        merge_history.append({
            "source_asset_id": source.id,
            "source_name": source.canonical_name,
            "target_asset_id": target.id,
            "target_name": target.canonical_name,
            "data_source_asset_id": newer.id,
            "image_source_asset_id": image_source_asset.id if image_source_asset else None,
            "merged_at": datetime.now(timezone.utc).isoformat(),
        })
        merged_metadata["merge_history"] = merge_history
        extra_images = [image for image, _ in image_candidates[3:]]
        if extra_images:
            merged_metadata["merged_reference_images"] = _ordered_union(
                merged_metadata.get("merged_reference_images"),
                extra_images,
            )

        await source.fetch_related("scenes", "variants")
        await target.fetch_related("scenes", "variants")
        target_scene_ids = {scene.id for scene in target.scenes}
        for scene in source.scenes:
            if scene.id not in target_scene_ids:
                await scene.assets.add(target)

        target_variants = {variant.name: variant for variant in target.variants}
        for source_variant in list(source.variants):
            target_variant = target_variants.get(source_variant.name)
            if target_variant is None:
                source_variant.asset_id = target.id
                await source_variant.save(update_fields=["asset_id", "updated_at"])
                target_variants[source_variant.name] = source_variant
                continue

            variant_newer, variant_older = sorted(
                (source_variant, target_variant),
                key=lambda variant: (
                    variant.updated_at or variant.created_at,
                    variant.id,
                ),
                reverse=True,
            )
            target_variant.description = (
                variant_newer.description or variant_older.description
            )
            target_variant.base_traits = (
                variant_newer.base_traits or variant_older.base_traits
            )
            target_variant.chapter_numbers = sorted({
                int(chapter)
                for chapter in _ordered_union(
                    source_variant.chapter_numbers,
                    target_variant.chapter_numbers,
                )
            })
            target_variant.images = _ordered_union(
                variant_newer.images,
                variant_older.images,
            )
            target_variant.metadata = _deep_merge(
                variant_older.metadata,
                variant_newer.metadata,
            )
            await target_variant.save()
            await source_variant.delete()

        # Delete the source before applying a source canonical name to avoid the
        # project/type/name unique constraint. Scene and variant links are already moved.
        await source.delete()

        target.canonical_name = final_name
        target.aliases = aliases
        target.description = newer.description or older.description
        target.base_traits = newer.base_traits or older.base_traits
        target.main_image = selected_images[0][0] if len(selected_images) > 0 else None
        target.angle_image_1 = selected_images[1][0] if len(selected_images) > 1 else None
        target.angle_image_2 = selected_images[2][0] if len(selected_images) > 2 else None
        target.image_source = (
            image_source_asset.image_source
            if image_source_asset is not None
            else newer.image_source
        )
        target.is_global = bool(source.is_global or target.is_global)
        target.source_chapters = source_chapters
        target.last_updated_chapter = max(
            int(source.last_updated_chapter or 0),
            int(target.last_updated_chapter or 0),
        )
        target.metadata = merged_metadata
        await target.save()
        await _ensure_asset_image_derivatives(
            [image for image, _asset in image_candidates]
        )
        await target.fetch_related("variants")

        summary = [
            f"资料采用「{newer.canonical_name}」的较新版本",
            f"合并 {len(source_chapters)} 个出现章节",
        ]
        if selected_images:
            summary.append(f"保留 {len(image_candidates)} 张参考图片")
        if target.variants:
            summary.append(f"保留 {len(target.variants)} 个视觉形态")

        return {
            "asset": target,
            "removed_asset_id": source.id,
            "data_source_asset_id": newer.id,
            "image_source_asset_id": (
                image_source_asset.id if image_source_asset else None
            ),
            "summary": summary,
        }

    async def list_variants(self, asset_id: int) -> list[AssetVariant]:
        await self.get(asset_id)
        return await AssetVariant.filter(asset_id=asset_id).order_by("id")

    async def create_variant(self, asset_id: int, obj_in: AssetVariantCreate) -> AssetVariant:
        asset = await self.get(asset_id)
        data = obj_in.model_dump(exclude_unset=True)
        if isinstance(data.get("images"), list):
            data["images"] = _normalize_image_list(data["images"])
        async with creation_write(asset.novel_id):
            variant = await CreationObjects(asset.novel_id).create_variant(asset_id, data)
        await _ensure_asset_image_derivatives(list(variant.images or []))
        return variant

    async def patch_variant(
        self,
        asset_id: int,
        variant_id: int,
        obj_in: AssetVariantPatch,
    ) -> AssetVariant:
        asset = await self.get(asset_id)
        data = obj_in.model_dump(exclude_unset=True)
        if isinstance(data.get("images"), list):
            data["images"] = _normalize_image_list(data["images"])
        async with creation_write(asset.novel_id):
            variant = await AssetVariant.get_or_none(id=variant_id, asset_id=asset_id)
            if variant is None:
                raise HTTPException(status_code=404, detail=localized_message('资产形态不存在'))
            if data.get('name', variant.name) != variant.name:
                for scene in await Scene.filter(assets__id=asset.id):
                    values = CreationObjects.rename_reference_values(
                        {key: getattr(scene, key) for key in ('prompt', 'prompt_params', 'description')},
                        f'{asset.canonical_name}#{variant.name}', f"{asset.canonical_name}#{data['name']}", variant=variant.name)
                    if values:
                        await CreationObjects(asset.novel_id).ensure_idle('scene', scene)
                        scene.update_from_dict(values)
                        await scene.save(update_fields=[*values, 'updated_at'])
            if not await apply_prompt_precondition(variant, data, "base_traits"):
                variant.update_from_dict(data)
                await variant.save(update_fields=[*data, 'updated_at'])
        if isinstance(data.get("images"), list):
            await _ensure_asset_image_derivatives(data["images"])
        return variant

    async def assign_variant_to_chapter(
        self,
        asset_id: int,
        variant_id: int,
        chapter_number: int,
    ) -> list[AssetVariant]:
        """Make exactly one variant of an asset active for a chapter number."""
        asset = await self.get(asset_id)
        async with creation_write(asset.novel_id):
            await self.get(asset_id)
            variants = await AssetVariant.filter(asset_id=asset_id).order_by("id")
            target = next((variant for variant in variants if variant.id == variant_id), None)
            if target is None:
                raise HTTPException(status_code=404, detail=localized_message('资产形态不存在'))

            for variant in variants:
                chapters = {
                    int(value)
                    for value in (variant.chapter_numbers or [])
                    if isinstance(value, int) and value > 0
                }
                if variant.id == variant_id:
                    chapters.add(chapter_number)
                else:
                    chapters.discard(chapter_number)
                normalized = sorted(chapters)
                if normalized != list(variant.chapter_numbers or []):
                    variant.chapter_numbers = normalized
                    await variant.save(update_fields=["chapter_numbers", "updated_at"])
            return variants

    async def remove_variant(self, asset_id: int, variant_id: int) -> None:
        from services.creative_deletion import delete_asset

        asset = await self.get(asset_id)
        await delete_asset(asset.id, asset.novel_id, variant_id)

    async def generation_history(self, asset_id: int, *, variant_id: int | None = None) -> list[dict[str, Any]]:
        """Return sanitized asset or variant image-generation history."""
        asset = await self.get(asset_id)
        variant = await AssetVariant.get_or_none(id=variant_id, asset_id=asset_id) if variant_id is not None else None
        if variant_id is not None and variant is None:
            raise HTTPException(status_code=404, detail=localized_message('资产形态不存在'))
        tasks = await AiTask.filter(
            task_type=AiTaskTypeEnum.reference_image.value,
        ).order_by("-created_at")
        records: list[dict[str, Any]] = []
        for task in tasks:
            request_params = task.request_params or {}
            if (
                request_params.get("asset_id") != asset_id
                or request_params.get("variant_id") != variant_id
            ):
                continue
            response_data = task.response_data or {}
            if response_data.get("generation_history_deleted"):
                continue
            raw_images = response_data.get("images", [])
            images = (
                [image for image in raw_images if isinstance(image, str)]
                if isinstance(raw_images, list)
                else []
            )
            raw_references = request_params.get("reference_images", [])
            reference_images = (
                [ref for ref in raw_references if isinstance(ref, str) and ref.strip()]
                if isinstance(raw_references, list)
                else []
            )
            raw_bindings = request_params.get("image_reference_bindings", [])
            bindings = (
                [
                    {
                        "asset_id": item.get("asset_id"),
                        "variant_id": item.get("variant_id"),
                        "image_number": item.get("image_number"),
                        "name": str(item.get("name") or ""),
                    }
                    for item in raw_bindings
                    if isinstance(item, dict) and isinstance(item.get("image_number"), int)
                ]
                if isinstance(raw_bindings, list)
                else []
            )
            records.append({
                "id": task.id,
                "status": task.status,
                "is_current": False,
                "images": images,
                "error_message": task.error_message,
                "model": request_params.get("model"),
                "clarity": request_params.get("clarity"),
                "aspect_ratio": request_params.get("aspect_ratio"),
                "output_format": request_params.get("output_format"),
                "reference_images": reference_images,
                "image_reference_bindings": bindings,
                "created_at": task.created_at,
                "finished_at": task.finished_at,
            })
        target_image = (variant.images[0] if variant and variant.images else None) if variant_id is not None else asset.main_image
        current_image = normalize_media_url(target_image) or target_image
        if current_image:
            matching_records = [
                record
                for record in records
                if any(
                    (normalize_media_url(image) or image) == current_image
                    for image in record["images"]
                )
            ]
            metadata = asset.metadata if isinstance(asset.metadata, dict) else {}
            preferred_task_ids = {
                str(task_id)
                for key in ("restored_generation_task_id", "edited_generation_task_id")
                if (task_id := metadata.get(key))
            }
            current_record = next(
                (
                    record
                    for record in matching_records
                    if str(record["id"]) in preferred_task_ids
                ),
                matching_records[0] if matching_records else None,
            )
            if current_record is not None:
                current_record["is_current"] = True
        return records

    @atomic()
    async def delete_failed_generation(self, asset_id: int, task_id: UUID) -> None:
        await self.get(asset_id)
        task = await AiTask.filter(id=task_id, task_type=AiTaskTypeEnum.reference_image.value).select_for_update().first()
        params = task.request_params if task else {}
        if task is None or params.get('asset_id') != asset_id or params.get('variant_id') is not None:
            raise HTTPException(404, localized_message('该生成记录不存在'))
        if task.status != TaskStatusEnum.failed.value:
            raise HTTPException(400, localized_message('只能删除生成失败的记录'))
        # Keep task and billing references intact; removal applies to asset history only.
        task.response_data = {**(task.response_data or {}), 'generation_history_deleted': True}
        await task.save(update_fields=['response_data'])

    @atomic()
    async def record_image_edit(
        self,
        asset_id: int,
        payload: AssetImageEditCreate,
    ) -> Asset:
        """Store a raster annotation as the current asset image and a restorable history run."""
        asset = await self.get(asset_id)
        now = datetime.now(timezone.utc)
        metadata = asset.metadata if isinstance(asset.metadata, dict) else {}
        image_url = normalize_media_url(payload.image_url) or payload.image_url
        source_image_url = (
            normalize_media_url(payload.source_image_url)
            if payload.source_image_url
            else None
        )
        # OSS 直传的标注图：先从内网拉取验证对象真实存在且可读，再落库，
        # 避免把无效 key 写入资产图片字段。
        if image_url.startswith("uploads/") and oss.enabled:
            try:
                await oss.get_bytes(image_url)
            except Exception as error:  # noqa: BLE001 - 统一转为用户可读错误
                logger.warning("annotation oss object unreadable: %s (%s)", image_url, error)
                raise HTTPException(400, detail=localized_message('标注图对象不存在或无法读取，请重新上传后再保存')) from error
        task = await AiTask.create(
            task_type=AiTaskTypeEnum.reference_image.value,
            status=TaskStatusEnum.completed.value,
            request_params={
                "asset_id": asset.id,
                "variant_id": None,
                "operation": "image_annotation",
                "model": "图片标注编辑",
                "aspect_ratio": metadata.get("aspect_ratio"),
                "clarity": metadata.get("clarity") or metadata.get("resolution"),
                "output_format": payload.output_format,
                "source_image_url": source_image_url,
            },
            response_data={"images": [image_url]},
            started_at=now,
            finished_at=now,
        )
        existing_gallery = metadata.get("image_gallery")
        gallery = existing_gallery if isinstance(existing_gallery, list) else []
        image_gallery = [
            image_url,
            *[
                normalize_media_url(image) or image
                for image in gallery
                if isinstance(image, str) and image != image_url
            ],
        ]
        asset.main_image = image_url
        asset.metadata = {
            **metadata,
            "image_gallery": image_gallery,
            "edited_generation_task_id": str(task.id),
        }
        await _ensure_asset_image_derivatives([image_url])
        await asset.save(update_fields=["main_image", "metadata", "updated_at"])
        return asset

    async def restore_generation(self, asset_id: int, task_id: UUID) -> Asset:
        """Restore a completed image-generation result as the asset's current image."""
        asset = await self.get(asset_id)
        task = await AiTask.get_or_none(
            id=task_id,
            task_type=AiTaskTypeEnum.reference_image.value,
        )
        request_params = task.request_params if task else {}
        if (
            task is None
            or request_params.get("asset_id") != asset_id
            or request_params.get("variant_id") is not None
        ):
            raise HTTPException(status_code=404, detail=localized_message('该生成记录不存在'))
        if task.status != TaskStatusEnum.completed.value:
            raise HTTPException(status_code=400, detail=localized_message('只有生成成功的记录可以设为当前图片'))
        response_data = task.response_data or {}
        raw_images = response_data.get("images", [])
        images = (
            [image for image in raw_images if isinstance(image, str) and image]
            if isinstance(raw_images, list)
            else []
        )
        if not images:
            raise HTTPException(status_code=400, detail=localized_message('该生成记录没有可恢复的图片'))

        await _ensure_asset_image_derivatives(images)

        metadata = asset.metadata if isinstance(asset.metadata, dict) else {}
        asset.main_image = images[0]
        asset.image_source = ImageSourceEnum.ai.value
        asset.metadata = {
            **metadata,
            "image_gallery": images,
            "restored_generation_task_id": str(task.id),
        }
        await asset.save(update_fields=[
            "main_image",
            "image_source",
            "metadata",
            "updated_at",
        ])
        return asset

    async def reference_batch(self, payload, *, team_id=None, user_id=None):
        from uuid import uuid4, uuid5
        from schemas.asset import AssetPatch
        from schemas.asset_variant import AssetVariantPatch
        from services.creation_agent.submissions import submission, previous_submission

        envelope = submission.get() or {}
        batch_id = UUID(envelope['submission_id']) if envelope else uuid4()
        tasks, skipped, skipped_variants = [], [], []
        identifiers = list(dict.fromkeys(payload.asset_ids))
        variant_ids = list(dict.fromkeys(payload.variant_ids))
        # Commit the complete queue together; disconnects never discard an
        # unsubmitted tail, and admission errors leave no partial paid batch.
        async with creation_write(payload.novel_id) as connection:
            variants = {variant.id: variant for variant in await AssetVariant.filter(
                asset__novel_id=payload.novel_id, id__in=variant_ids)}
            asset_ids = set(identifiers) | {variant.asset_id for variant in variants.values()}
            assets = {asset.id: asset for asset in await Asset.filter(novel_id=payload.novel_id, id__in=asset_ids)}
            if len(assets) != len(asset_ids) or len(variants) != len(variant_ids):
                raise HTTPException(404, localized_message('当前项目内不存在该目标'))
            active = {(item['asset_id'], item['variant_id']) for item in await self.active_generations(payload.novel_id)}
            targets = [(assets[identifier], None) for identifier in identifiers]
            targets.extend((assets[variants[identifier].asset_id], variants[identifier]) for identifier in variant_ids)
            from services.reference.dependencies import ReferenceGraph, dependency_has_failed
            graph = await ReferenceGraph.load(payload.novel_id)
            allow_existing = bool(getattr(payload, 'regenerate_existing', False))
            requested = {(asset.id, variant.id if variant else None) for asset, variant in targets}
            for asset, variant in targets:
                if not allow_existing and graph.image((asset.id, variant.id if variant else None)):
                    (skipped_variants if variant else skipped).append(variant.id if variant else asset.id)
            ordered = graph.missing_ordered(
                [(asset.id, variant.id if variant else None) for asset, variant in targets],
                regenerate=requested if allow_existing else None,
            )
            targets = [(graph.assets[asset_id], graph.variants.get(variant_id)) for asset_id, variant_id in ordered]
            prompt_language = (
                await general_config_controller.get_prompt_language()
                if payload.scene_reference_layout
                else None
            )
            from prompts.reference import apply_scene_reference_layout
            from utils.enums import AssetTypeEnum
            settings = {'model_config_id': payload.model_config_id, 'clarity': payload.clarity,
                'resolution': payload.clarity, 'aspect_ratio': payload.aspect_ratio,
                'output_format': payload.output_format, 'generation_count': 1}
            for asset, variant in targets:
                identity = (asset.id, variant.id if variant else None)
                if identity not in requested and await dependency_has_failed(*identity):
                    continue
                target = variant or asset
                target_key = f'variant:{variant.id}' if variant else f'asset:{asset.id}'
                token = submission.set({**envelope, 'submission_id': str(uuid5(batch_id, target_key)),
                    'submission_hash': envelope.get('submission_hash', str(batch_id))})
                try:
                    previous = await previous_submission(2, {'team_id': team_id, 'user_id': user_id}, connection)
                    if previous:
                        tasks.append(previous)
                        continue
                    already_has_image = bool(variant.images if variant else asset.main_image)
                    if (not allow_existing and already_has_image) or (asset.id, variant.id if variant else None) in active:
                        (skipped_variants if variant else skipped).append(target.id)
                        continue
                    metadata = {**(target.metadata or {}), **settings}
                    next_traits: str | None = None
                    if payload.scene_reference_layout and asset.asset_type == AssetTypeEnum.scene.value:
                        metadata['reference_layout'] = payload.scene_reference_layout
                        source_traits = (target.base_traits or asset.base_traits or '').strip()
                        if source_traits:
                            next_traits = apply_scene_reference_layout(
                                source_traits,
                                layout=payload.scene_reference_layout,
                                aspect_ratio=payload.aspect_ratio,
                                language=prompt_language or 'zh',
                            )
                        if isinstance(metadata.get('editor_form'), dict):
                            metadata['editor_form'] = {
                                **metadata['editor_form'],
                                'reference_layout': payload.scene_reference_layout,
                                **({'base_traits': next_traits} if next_traits is not None else {}),
                            }
                    if variant:
                        patch_payload = (
                            AssetVariantPatch(metadata=metadata, base_traits=next_traits)
                            if next_traits is not None
                            else AssetVariantPatch(metadata=metadata)
                        )
                        await self.patch_variant(asset.id, variant.id, patch_payload)
                        task = await self.reference(asset.id, variant_id=variant.id, team_id=team_id, user_id=user_id)
                    else:
                        patch_payload = (
                            AssetPatch(metadata=metadata, base_traits=next_traits)
                            if next_traits is not None
                            else AssetPatch(metadata=metadata)
                        )
                        await self.patch(asset.id, patch_payload)
                        task = await self.reference(asset.id, team_id=team_id, user_id=user_id)
                    tasks.append(task)
                finally:
                    submission.reset(token)
        return {'tasks': tasks, 'skipped_asset_ids': skipped, 'skipped_variant_ids': skipped_variants}

    async def reference(
        self,
        asset_id: int,
        variant_id: int | None = None,
        reference_images: list[str] | None = None,
        media_model_config_id: int | None = None,
        team_id: int | None = None,
        user_id: int | None = None,
    ) -> AiTask:
        """提交参考图生成任务。"""
        asset = await self.get(asset_id)
        if (asset.metadata or {}).get('analysis_source') == 'project_analysis':
            raise HTTPException(409, localized_message('这是故事分析的人物参考，请先完成资产提取再生成图片。'))
        variant = None
        if variant_id is not None:
            variant = await AssetVariant.get_or_none(id=variant_id, asset_id=asset.id)
            if variant is None:
                raise HTTPException(status_code=404, detail=localized_message('资产形态不存在'))

        # 1. 获取任务配置
        metadata = asset.metadata or {}
        variant_metadata = (
            variant.metadata
            if variant and isinstance(variant.metadata, dict)
            else {}
        )
        effective_metadata = {**metadata, **variant_metadata}
        requested_config_id = media_model_config_id or effective_metadata.get("model_config_id")
        config = await ai_model_config_controller.get_active(
            AiTaskTypeEnum.reference_image.value,
            int(requested_config_id) if requested_config_id else None,
            team_id=team_id,
        )
        workbench = effective_metadata.get("workbench")
        if not isinstance(workbench, dict):
            workbench = {}
        selection = validate_selection(
            config,
            frame_count=effective_metadata.get("frame_count"),
            frame_duration_ms=effective_metadata.get("frame_duration_ms"),
            clarity=(
                effective_metadata.get("clarity")
                or effective_metadata.get("resolution")
                or workbench.get("clarity")
                or workbench.get("resolution")
            ),
            aspect_ratio=(
                effective_metadata.get("aspect_ratio")
                or workbench.get("aspectRatio")
            ),
            output_format=(
                effective_metadata.get("output_format")
                or workbench.get("outputFormat")
                or workbench.get("format")
            ),
            generation_count=(
                effective_metadata.get("generation_count")
                or workbench.get("generationCount")
            ),
        )

        prompt_language = await general_config_controller.get_prompt_language()

        # 2. 清理超时异常任务
        await ai_task_executor.cleanup_stale_tasks(AiTaskTypeEnum.reference_image)

        # 4. 提交任务
        request_params = {
            "asset_id": asset.id,
            "novel_id": asset.novel_id,
            "model_config_id": config.id,
            "group_id": config.group_id,
            "base_url": config.base_url,
            "api_key": config.api_key,
            "model": config.model,
            "api_protocol": config.api_protocol,
            "variant_id": variant.id if variant else None,
            "prompt_language": prompt_language,
            "clarity": selection.clarity,
            "resolution": selection.provider_size,
            "aspect_ratio": selection.aspect_ratio,
            "output_format": selection.output_format,
            "quality": selection.provider_quality,
            "generation_count": selection.generation_count,
            **({"frame_count": selection.frame_count, "frame_duration_ms": selection.frame_duration_ms} if selection.frame_count is not None else {}),
        }
        # Drawer mentions are numbered against the saved list. Canvas inputs follow it.
        saved_references = effective_metadata.get("generation_reference_images") or []
        try:
            saved_references = AssetReferenceCreate(reference_images=saved_references).reference_images
        except ValidationError as error:
            raise HTTPException(422, localized_message('参考图片不存在或已失效')) from error
        normalized_reference_images = list(dict.fromkeys(_normalize_image_list([*saved_references, *(reference_images or [])])))
        from services.image_generation.capabilities import capabilities_for_config as image_capabilities_for_config
        img_caps = image_capabilities_for_config(config)
        if normalized_reference_images:
            if img_caps.max_reference_images == 0:
                raise HTTPException(status_code=400, detail=localized_message('当前生图模型不支持参考图片'))
            if img_caps.max_reference_images is not None and len(normalized_reference_images) > img_caps.max_reference_images:
                raise HTTPException(
                    status_code=400,
                    detail=localized_message('资产设定图最多支持 {p0} 张参考图片', p0=f'{img_caps.max_reference_images}'),
                )
            if img_caps.reference_image_max_size_mb is not None:
                from pathlib import Path
                from config import settings
                media_root = Path(settings.MEDIA_PATH).resolve()
                max_img_bytes = img_caps.reference_image_max_size_mb * 1024 * 1024
                for ref_url in normalized_reference_images:
                    if isinstance(ref_url, str) and ref_url.startswith("/media/"):
                        candidate = (media_root / Path(ref_url.removeprefix("/media/")).as_posix()).resolve()
                        if media_root in candidate.parents and candidate.is_file() and candidate.stat().st_size > max_img_bytes:
                            raise HTTPException(
                                status_code=400,
                                detail=localized_message('单张参考图片不能超过 {p1}MB', p1=f'{img_caps.reference_image_max_size_mb}'),
                            )
            request_params["reference_images"] = normalized_reference_images
        if team_id is not None:
            request_params["team_id"] = team_id
        if user_id is not None:
            request_params["user_id"] = user_id

        from services.reference.dependencies import ReferenceGraph, dependency_has_failed
        graph = await ReferenceGraph.load(asset.novel_id)
        target_key = (asset.id, variant_id)
        graph.ordered([target_key])
        # Single-image and batch buttons share the same prerequisite admission.
        # Worker resumptions never come here, so a failed prerequisite is not retried automatically.
        from services.creation_agent.submissions import submission
        from uuid import uuid5, NAMESPACE_URL
        envelope = submission.get() or {}
        for source_key in graph.references(target_key):
            if graph.image(source_key) or await dependency_has_failed(*source_key):
                continue
            token = submission.set({**envelope, 'submission_id': str(uuid5(NAMESPACE_URL,
                f"{envelope['submission_id']}:image-reference:{source_key}"))} if envelope else None)
            try:
                await self.reference(source_key[0], variant_id=source_key[1],
                    media_model_config_id=config.id, team_id=team_id, user_id=user_id)
            finally:
                submission.reset(token)

        async with creation_write(asset.novel_id) as connection:
            from services.creation_agent.submissions import previous_submission, bind_submission
            previous = await previous_submission(2, {**request_params, "team_id": team_id, "user_id": user_id}, connection)
            if previous:
                return previous
            # New clicks may retry terminal jobs without replaying their original receipts.
            active_tasks = await AiTask.filter(
                task_type=AiTaskTypeEnum.reference_image.value,
                status__in=[TaskStatusEnum.pending.value, TaskStatusEnum.running.value, TaskStatusEnum.queued.value],
            ).using_db(connection).order_by('-created_at')
            for existing in active_tasks:
                prior = existing.request_params or {}
                if prior.get('asset_id') == asset.id and prior.get('variant_id') == variant_id:
                    return await bind_submission(existing, {**request_params, "team_id": team_id, "user_id": user_id})
            objects = CreationObjects(asset.novel_id)
            await objects.get('asset', asset.id)
            if variant:
                await objects.get('variant', variant.id)
            from services.media_tasks import prepare_media_task
            request_params = await prepare_media_task(request_params)
            task = await ai_task_executor.submit(AiTaskTypeEnum.reference_image, request_params, db_connection=connection)
            task.request_params = {**(task.request_params or request_params), 'generation_run_id': str(task.id)}
            await task.save(update_fields=['request_params', 'updated_at'])
        return task

    async def active_generations(self, novel_id: int) -> list[dict]:
        """返回指定项目内仍在进行中的参考图生成任务（用于刷新后恢复生成中状态）。"""
        tasks = await AiTask.filter(
            task_type=AiTaskTypeEnum.reference_image.value,
            status__in=[
                TaskStatusEnum.pending.value,
                TaskStatusEnum.running.value,
                TaskStatusEnum.queued.value,
            ],
        ).only("id", "status", "request_params")
        result: list[dict] = []
        for task in tasks:
            params = task.request_params or {}
            if params.get("novel_id") != novel_id:
                continue
            asset_id = params.get("asset_id")
            if asset_id is None:
                continue
            result.append(
                {
                    "asset_id": int(asset_id),
                    "variant_id": params.get("variant_id"),
                    "task_id": str(task.id),
                    "status": task.status,
                }
            )
        return result


asset_controller = AssetController()
