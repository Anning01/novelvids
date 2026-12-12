"""Transactional persistence for extracted project assets."""

import re

from tortoise.backends.base.client import BaseDBAsyncClient
from tortoise.expressions import Q

from models.asset import Asset
from models.asset_variant import AssetVariant
from services.creation_objects import project_write
from services.extraction.context import normalize_source_chapters
from services.extraction.extractor import (
    AssetExtractionResult,
    Item,
    Person,
    Scene,
)
from utils.enums import AssetTypeEnum
from utils.messages import localized_message


RESULT_ASSET_MAP = [
    (AssetTypeEnum.person, "persons"),
    (AssetTypeEnum.scene, "scenes"),
    (AssetTypeEnum.item, "items"),
]

ExtractedAsset = Person | Scene | Item

GENDER_ALIASES = (
    ("女", (r"女(?:性|子|生|士|人|孩|童|儿)?", r"\bfemale\b", r"\bwoman\b", r"\bgirl\b")),
    ("男", (r"男(?:性|子|生|士|人|孩|童|儿)?", r"\bmale\b", r"\bman\b", r"\bboy\b")),
)
AGE_ALIASES = (
    ("中年", (r"中年", r"middle[- ]?aged", r"\bmidlife\b")),
    ("老年", (r"老年", r"高龄", r"年迈", r"\belderly\b", r"\bsenior\b", r"\baged\b")),
    ("少年", (r"少年", r"青少年", r"\badolescent\b", r"\bteen(?:ager)?\b")),
    ("儿童", (r"儿童", r"幼年", r"孩童", r"\bchild(?:hood)?\b", r"\bkid\b")),
    ("青年", (r"青年", r"年轻成人", r"young[- ]?adult", r"\badult\b")),
)
CHINESE_DECADE_AGE_GROUPS = (
    ("老年", ("六十", "七十", "八十", "九十", "百岁")),
    ("中年", ("四十", "五十")),
    ("青年", ("二十", "三十")),
)


def _identity_key(value: str) -> str:
    return re.sub(r"[\W_]+", "", (value or "").casefold())


def _match_identity(item: ExtractedAsset, assets: list[Asset], batch_names: set[str]) -> Asset | None:
    name = _identity_key(item.name)
    exact = [asset for asset in assets if name == _identity_key(asset.canonical_name)]
    if exact:
        candidates = exact
    else:
        aliases = {_identity_key(alias) for alias in item.aliases if _identity_key(alias)}
        # Shared titles such as “master” are not identity evidence. Distinct
        # canonical names in this response also cannot collapse into each other.
        candidates = [
            asset for asset in assets
            if name in {_identity_key(alias) for alias in asset.aliases or []}
            or _identity_key(asset.canonical_name) in aliases
        ]
    if len(candidates) > 1:
        raise ValueError(localized_message("资产名称匹配到多个对象，请修改别名后重试"))
    if not exact and candidates and _identity_key(candidates[0].canonical_name) in batch_names:
        return None
    return candidates[0] if candidates else None


def _ordered_strings(*groups: list[str] | None) -> list[str]:
    result: list[str] = []
    for values in groups:
        for value in values or []:
            value = value.strip()
            if value and value not in result:
                result.append(value)
    return result


def _trait_value(base_traits: str, label: str) -> str:
    match = re.search(
        rf"(?:^|\n)\s*(?:[-*]\s*)?\**{re.escape(label)}\**\s*[:：]\s*(.+?)(?=\r?\n|$)",
        base_traits or "",
        flags=re.IGNORECASE,
    )
    return match.group(1).strip(" *_`。.;；,，") if match else ""


def _normalize_gender(value: str) -> str | None:
    normalized = value.casefold()
    if "男" in normalized and "女" in normalized:
        return None
    for result, patterns in GENDER_ALIASES:
        if any(re.search(pattern, normalized) for pattern in patterns):
            return result
    return None


def _age_group_for_number(age: int) -> str | None:
    if age < 0 or age > 150:
        return None
    if age < 12:
        return "儿童"
    if age < 18:
        return "少年"
    if age < 40:
        return "青年"
    if age < 60:
        return "中年"
    return "老年"


def _normalize_age_group(value: str) -> str | None:
    normalized = value.casefold()
    numeric_age = re.search(
        r"(?<!\d)(\d{1,3})(?!\d)[-\s]*(?:岁|years?(?:[-\s]*old)?)",
        normalized,
    )
    if numeric_age:
        return _age_group_for_number(int(numeric_age.group(1)))
    for result, markers in CHINESE_DECADE_AGE_GROUPS:
        if any(marker in normalized for marker in markers):
            return result
    if (
        re.search(r"十[二三四五六七八九](?:岁|周岁)", normalized)
        or "十多岁" in normalized
    ):
        return "少年"
    for result, patterns in AGE_ALIASES:
        if any(re.search(pattern, normalized) for pattern in patterns):
            return result
    return None


def _person_metadata(item: Person) -> dict[str, str]:
    metadata = {"reference_layout": item.reference_layout}
    if item.label == "群像":
        return metadata
    gender = (
        "其他（动物）"
        if item.label == "动物"
        else _normalize_gender(_trait_value(item.base_traits, "性别"))
    )
    age_group = _normalize_age_group(_trait_value(item.base_traits, "年龄"))
    if gender:
        metadata["gender"] = gender
    if age_group:
        metadata["age_group"] = age_group
    return metadata


class AssetUpsertService:
    """Merge one extraction result atomically into the project asset registry."""

    async def save_result(
        self,
        *,
        novel_id: int,
        chapter_number: int,
        result: AssetExtractionResult,
        preserve_existing: bool = False,
        include_ids: bool = False,
        repair_asset_ids: frozenset[int] = frozenset(),
        repair_variant_ids: frozenset[int] = frozenset(),
    ) -> dict[str, list[dict[str, str | int]]]:
        summary: dict[str, list[dict[str, str | int]]] = {}
        async with project_write(novel_id) as connection:
            # Removed assets still reserve their canonical names within each type.
            names_by_type = Q(*(
                Q(asset_type=kind.value, canonical_name__in={item.name for item in getattr(result, key)})
                for kind, key in RESULT_ASSET_MAP
            ), join_type=Q.OR)
            removed_assets = await Asset.with_deleted().filter(
                names_by_type, novel_id=novel_id, deleted_at__not_isnull=True,
            ).using_db(connection).order_by("id").values_list("asset_type", "canonical_name")

            item_type = AssetTypeEnum.item.value
            removed_props = {name for kind, name in removed_assets if kind == item_type}
            if removed_props:
                people = await Asset.filter(
                    novel_id=novel_id, asset_type=AssetTypeEnum.person.value,
                ).using_db(connection).values_list("canonical_name", "aliases")
                # A removed prop with a uniquely matching character is a likely duplicate.
                retained_items = [
                    item for item in result.items
                    if item.name not in removed_props or sum(
                        item.name == name or item.name in (aliases or []) or name in item.aliases
                        for name, aliases in people
                    ) != 1
                ]
                result = result.model_copy(update={"items": retained_items})
                retained_names = {item.name for item in retained_items}
                removed_assets = [
                    (kind, name) for kind, name in removed_assets
                    if kind != item_type or name in retained_names
                ]

            removed_names = dict.fromkeys(name for _, name in removed_assets)
            if removed_names:
                raise ValueError(localized_message(
                    "本章提取到已移除的同名设定（{p0}）。请恢复这些设定后重新提取。",
                    p0="、".join(removed_names),
                ))
            for asset_type, result_key in RESULT_ASSET_MAP:
                summary[result_key] = await self._save_assets(
                    connection=connection,
                    novel_id=novel_id,
                    chapter_number=chapter_number,
                    asset_type=asset_type,
                    items=getattr(result, result_key),
                    preserve_existing=preserve_existing,
                    include_ids=include_ids,
                    repair_asset_ids=repair_asset_ids, repair_variant_ids=repair_variant_ids,
                )
        return summary

    async def _save_assets(
        self,
        *,
        connection: BaseDBAsyncClient,
        novel_id: int,
        chapter_number: int,
        asset_type: AssetTypeEnum,
        items: list[ExtractedAsset],
        preserve_existing: bool = False,
        include_ids: bool = False,
        repair_asset_ids: frozenset[int] = frozenset(),
        repair_variant_ids: frozenset[int] = frozenset(),
    ) -> list[dict[str, str | int]]:
        saved: list[dict[str, str | int]] = []
        existing_assets = await Asset.filter(
            novel_id=novel_id,
            asset_type=asset_type.value,
        ).using_db(connection)
        batch_names = {_identity_key(item.name) for item in items}

        for item in sorted(items, key=lambda entry: entry.variant is not None):
            item_metadata: dict[str, str] = {}
            if asset_type == AssetTypeEnum.person:
                item_metadata = _person_metadata(item)

            existing = _match_identity(item, existing_assets, batch_names)

            if existing:
                existing_last_chapter = int(existing.last_updated_chapter or 0)
                existing_metadata = (
                    dict(existing.metadata)
                    if isinstance(existing.metadata, dict)
                    else {}
                )
                replaces_project_analysis = (
                    existing_metadata.get("analysis_source") == "project_analysis"
                    and bool(item.base_traits.strip())
                )
                needs_base_design = (
                    replaces_project_analysis
                    or not (existing.base_traits or '').strip()
                    or existing.id in repair_asset_ids
                )
                merged_aliases = _ordered_strings(
                    existing.aliases,
                    [item.name] if item.name != existing.canonical_name else [],
                    item.aliases,
                )
                existing_source_chapters = normalize_source_chapters(
                    existing.source_chapters
                )
                source_chapters = normalize_source_chapters(
                    (*existing_source_chapters, chapter_number)
                )

                existing.aliases = merged_aliases
                if needs_base_design and item.description.strip():
                    existing.description = item.description
                if needs_base_design and item.base_traits.strip():
                    existing.base_traits = item.base_traits
                if replaces_project_analysis:
                    existing_metadata.pop("analysis_source", None)
                metadata_updates: dict[str, str] = {}
                if asset_type == AssetTypeEnum.person and needs_base_design:
                    metadata_updates = item_metadata
                existing.metadata = {**existing_metadata, **metadata_updates}
                existing.source_chapters = list(source_chapters)
                existing.last_updated_chapter = (
                    chapter_number
                    if replaces_project_analysis
                    else max(existing_last_chapter, chapter_number)
                )
                await existing.save(
                    using_db=connection,
                    update_fields=[
                        "aliases",
                        "description",
                        "base_traits",
                        "metadata",
                        "source_chapters",
                        "last_updated_chapter",
                        "updated_at",
                    ],
                )
                variant = await self._save_variant(existing, item, chapter_number, connection, repair_variant_ids)
                saved.append({"name": item.name,
                    "action": "updated" if needs_base_design or variant or not preserve_existing else "preserved",
                    **({'asset_id': existing.id} if include_ids else {}),
                    **({'variant_id': variant.id, 'variant_name': variant.name} if variant else {})})
                continue

            created = await Asset.create(
                using_db=connection,
                novel_id=novel_id,
                asset_type=asset_type.value,
                canonical_name=item.name,
                aliases=item.aliases,
                description=item.description,
                base_traits=item.base_traits,
                metadata=item_metadata,
                source_chapters=[chapter_number],
                last_updated_chapter=chapter_number,
            )
            existing_assets.append(created)
            variant = await self._save_variant(created, item, chapter_number, connection, repair_variant_ids)
            saved.append({"name": item.name, "action": "created", **({'asset_id': created.id} if include_ids else {}),
                **({'variant_id': variant.id, 'variant_name': variant.name} if variant else {})})

        return saved

    @staticmethod
    async def _save_variant(asset: Asset, item: ExtractedAsset, chapter_number: int,
                            connection: BaseDBAsyncClient, repair_ids: frozenset[int] = frozenset()) -> AssetVariant | None:
        if item.variant is None:
            return None
        from services.creation_objects import CreationObjects

        incoming = item.variant
        variants = AssetVariant.filter(asset_id=asset.id).using_db(connection)
        if incoming.existing_variant_id is None:
            variant = await variants.filter(name=incoming.name).first()
        else:
            variant = await variants.filter(id=incoming.existing_variant_id).first()
            if variant is None:
                raise ValueError(localized_message('绑定形态不存在、已移除或不属于出镜设定'))
            if variant.name != incoming.name and await variants.filter(name=incoming.name).exists():
                raise ValueError(localized_message('形态编号与登记名称不一致，请重新选择形态'))
        objects = CreationObjects(asset.novel_id)
        if variant:
            if variant.id in repair_ids:
                variant.base_traits = incoming.base_traits
                variant.description = incoming.description
            chapters = list(normalize_source_chapters([*(variant.chapter_numbers or []), chapter_number]))
            variant.chapter_numbers = chapters
            await variant.save(using_db=connection, update_fields=['chapter_numbers', 'base_traits', 'description', 'updated_at'])
            return variant
        return await objects.create_variant(asset.id, {
            'name': incoming.name, 'description': incoming.description,
            'base_traits': incoming.base_traits, 'chapter_numbers': [chapter_number],
            'metadata': {'change_reason': incoming.change_reason},
        })
