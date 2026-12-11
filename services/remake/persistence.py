"""重制拆解结果到通用资产、分镜模型的事务持久化。"""

from __future__ import annotations

import asyncio
import hashlib
import re
from typing import Any

from tortoise.backends.base.client import BaseDBAsyncClient
from tortoise.transactions import in_transaction

from models.asset import Asset
from models.asset_variant import AssetVariant
from models.chapter import Chapter
from models.novel import Novel
from models.remake_source import RemakeSource
from models.scene import Scene
from prompts.reference import CHARACTER_TURNAROUND, GROUP_PORTRAIT
from utils.enums import AssetTypeEnum, TaskStatusEnum, WorkflowStatus


class RemakePersistenceError(RuntimeError):
    pass


_ASSET_GROUPS = (
    ("characters", AssetTypeEnum.person),
    ("scenes", AssetTypeEnum.scene),
    ("objects", AssetTypeEnum.item),
)


def named_form(name):
    if "#" in name:
        base, _, form = name.partition("#")
        if base.strip() and form.strip():
            return base.strip(), form.strip()
    match = re.fullmatch(r"(.+?)[（(]([^（）()]+形态)[）)]", name)
    return (match[1].strip(), match[2].strip()) if match else (name, "")


def _remake_person_metadata(label: str, base_traits: str) -> dict[str, str]:
    from services.extraction.persistence import _normalize_age_group, _normalize_gender, _trait_value

    meta: dict[str, str] = {
        "reference_layout": GROUP_PORTRAIT if label == "群像" else CHARACTER_TURNAROUND,
    }
    if label == "群像":
        return meta
    gender = (
        "其他（动物）"
        if label == "动物"
        else (_normalize_gender(_trait_value(base_traits, "性别")) or _normalize_gender(_trait_value(base_traits, "Gender")))
    )
    age_group = _normalize_age_group(_trait_value(base_traits, "年龄")) or _normalize_age_group(_trait_value(base_traits, "Age"))
    if gender:
        meta["gender"] = gender
    if age_group:
        meta["age_group"] = age_group
    return meta


class RemakeResultPersistence:
    async def wait_for_seed(self, seed_task_id, source):
        """Other episodes can cut media now and read the first episode's committed identities before extraction."""
        from models.agent_operation import AgentOperation
        from models.ai_task import AiTask
        if not seed_task_id or not await RemakeSource.filter(novel_id=source.novel_id, analysis_task_id=seed_task_id).exists():
            return
        while await AiTask.filter(id=seed_task_id, status__in=[
            TaskStatusEnum.pending, TaskStatusEnum.queued, TaskStatusEnum.running,
        ]).exists():
            if await AgentOperation.filter(task_id=seed_task_id, key="remake:bindings", state="completed").exists():
                return
            await asyncio.sleep(.5)

    async def project_catalog(self, source):
        from prompts.remake_render import _asset_visual_content
        rows = await Asset.filter(novel_id=source.novel_id).order_by("id").values(
            "id", "canonical_name", "asset_type", "aliases", "description", "base_traits")
        types = {kind.value: group for group, kind in _ASSET_GROUPS}
        variants = {}
        for asset_id, name in await AssetVariant.filter(asset_id__in=[row["id"] for row in rows]).order_by("id").values_list("asset_id", "name"):
            variants.setdefault(asset_id, []).append(name)
        return [{"project_asset_id": row["id"], "forms": variants.get(row["id"], []), "name": row["canonical_name"], "type": types[row["asset_type"]],
                 "aliases": row["aliases"] or [], "visual_identity": _asset_visual_content(row.get("base_traits") or row["description"])[:350]}
                for row in rows if row["asset_type"] in types]

    async def bind_assets(self, source, assets, catalog, *, use_identity_evidence=False):
        """Resolve episode-local reference IDs before shot generation, in one short project transaction."""
        seen_ids = {item["project_asset_id"] for item in catalog}
        async with in_transaction() as connection:
            await Novel.filter(id=source.novel_id).using_db(connection).select_for_update().get()
            rows = await Asset.filter(novel_id=source.novel_id).using_db(connection).order_by("id")
            by_name = {(row.asset_type, row.canonical_name): row for row in rows}
            from services.remake.identity_evidence import identity_anchor, identity_name
            characters = {identity_name(named_form(p["name"])[0]) for p in assets.get("characters", [])}
            characters.update(identity_name(p["name"]) for p in catalog if p.get("type") == "character")
            witnessed = {}
            aliases = {}
            for row in rows:
                metadata = row.metadata or {}
                if anchor := metadata.get("remake_identity_anchor"):
                    witnessed.setdefault((row.asset_type, metadata.get("remake_identity_name", row.canonical_name), anchor), []).append(row)
                for alias in row.aliases or []:
                    aliases.setdefault((row.asset_type, alias), set()).add(row.canonical_name)
            canonical = {}
            for group, kind in _ASSET_GROUPS:
                canonical[group] = []
                for candidate in assets.get(group, []):
                    name = candidate["name"]
                    names = aliases.get((kind.value, name), set())
                    # An existing fully qualified historical asset remains addressable by its original ID.
                    name, form = (name, "") if (kind.value, name) in by_name else named_form(name)
                    anchor = identity_anchor(candidate, group, characters - {identity_name(name)}) if use_identity_evidence else None
                    matches = witnessed.get((kind.value, name, anchor), [])
                    original_name = name
                    existing = matches[0] if len(matches) == 1 else by_name.get((kind.value, name))
                    if existing is None and len(names) == 1:
                        existing = by_name[(kind.value, next(iter(names)))]
                    ambiguous = len(names - {name}) > 0 if existing and existing.canonical_name == name else len(names) > 1
                    if len(matches) > 1 or (existing and anchor and (existing.metadata or {}).get("remake_identity_anchor") not in (None, anchor)):
                        ambiguous = True
                    if candidate.get("identity_review") and existing:
                        ambiguous = True
                    known_label = existing.metadata.get("remake_label") if existing and isinstance(existing.metadata, dict) else None
                    if kind == AssetTypeEnum.person and known_label and candidate.get("label") and known_label != candidate["label"]:
                        ambiguous = True
                    if existing and existing.id not in seen_ids and len(matches) != 1 and (kind == AssetTypeEnum.item or existing.description != candidate["description"]):
                        # Another episode introduced this name after extraction. Name alone is not an identity.
                        ambiguous = True
                    if ambiguous:
                        suffix = f" · EP{source.episode_number}"
                        base = name
                        ordinal = 1
                        while (kind.value, base[:100 - len(suffix)] + suffix) in by_name:
                            ordinal += 1
                            suffix = f" · EP{source.episode_number}-{ordinal}"
                        name = base[:100 - len(suffix)] + suffix
                        existing = None
                    item = {**candidate, "name": existing.canonical_name if existing else name}
                    if anchor:
                        item.update(remake_identity_anchor=anchor, remake_identity_name=original_name)
                    if form:
                        item["form_name"] = form
                    if ambiguous:
                        item["identity_review"] = True
                    if existing:
                        item["project_asset_id"] = existing.id
                    canonical[group].append(item)
            bound = await self._persist_assets(connection, source=source, assets=canonical, preserve_existing=True)
            for items in canonical.values():
                for item in items:
                    asset = bound[item["id"]]
                    item["project_asset_id"] = asset.id
                    if form := item.get("form_name"):
                        v_desc = str(item.get("description", "")).strip()
                        v_traits = str(item.get("base_traits") or v_desc).strip()
                        v_meta: dict[str, Any] = {}
                        if asset.asset_type == AssetTypeEnum.person.value:
                            v_meta.update(_remake_person_metadata(str(item.get("label", "")), v_traits))
                        if item.get("change_reason"):
                            v_meta["change_reason"] = str(item["change_reason"]).strip()
                        variant, _ = await AssetVariant.get_or_create(
                            asset=asset,
                            name=form,
                            using_db=connection,
                            defaults={
                                "description": v_desc,
                                "base_traits": v_traits,
                                **({"metadata": v_meta} if v_meta else {}),
                            },
                        )
                        chapters = sorted(set(variant.chapter_numbers or []) | {source.episode_number})
                        if variant.chapter_numbers != chapters:
                            variant.chapter_numbers = chapters
                            await variant.save(using_db=connection, update_fields=["chapter_numbers", "updated_at"])
                        item["project_variant_id"] = variant.id
                        item["name"] = f"{asset.canonical_name}#{form}"
            return canonical

    async def persist(
        self,
        *,
        source: RemakeSource,
        assets: dict[str, list[dict[str, Any]]],
        prompt_document: dict[str, Any],
        pipeline_metadata: dict[str, Any],
    ) -> dict[str, int]:
        from prompts.skill_pack import SkillSnapshot, snapshot_skills
        from services.creation_agent.skill_execution import current_execution
        from services.language import task_language
        from services.remake.prompt_render import compact_catalog
        from services.remake.storyboards import prepare_remake_prompt

        execution = current_execution.get()
        snapshot = execution.snapshot if execution else SkillSnapshot.model_validate(snapshot_skills())
        project = await Novel.get(id=source.novel_id)
        language = execution.language if execution else task_language.get() or 'zh'
        catalog = compact_catalog(assets, snapshot=snapshot, language=language)
        prompts = [
            prepare_remake_prompt(item, catalog, snapshot, language, strategy_key=project.storyboard_strategy,
                                 duration_seconds=item.get('duration_seconds'))
            for item in prompt_document.get("prompts", [])
            if isinstance(item, dict)
        ]
        async with in_transaction() as connection:
            await Novel.filter(id=source.novel_id).using_db(connection).select_for_update().get()
            asset_index = await self._persist_assets(
                connection,
                source=source,
                assets=assets,
            )
            forms = {item["id"]: item.get("project_variant_id") for items in assets.values() for item in items
                     if item.get("project_asset_id")}
            variant_ids = {variant for variant in forms.values() if variant is not None}
            if variant_ids:
                variant_rows = (
                    await AssetVariant.filter(id__in=list(variant_ids))
                    .using_db(connection)
                    .select_for_update()
                )
                owners = {row.id: row.asset_id for row in variant_rows}
                if any(owners.get(variant) != asset_index[key].id for key, variant in forms.items() if variant is not None):
                    raise RemakePersistenceError("重制引用的资产形态已变化，请核对后再保存")
                variants_by_id = {row.id: row for row in variant_rows}
                for item in assets.get("characters", []):
                    vid = item.get("project_variant_id")
                    v_row = variants_by_id.get(vid) if vid is not None else None
                    if v_row is None:
                        continue
                    v_meta = dict(v_row.metadata) if isinstance(v_row.metadata, dict) else {}
                    v_layout = _remake_person_metadata(
                        str(item.get("label", "")),
                        str(item.get("base_traits") or item.get("description", "")),
                    )
                    missing_v = {k: v for k, v in v_layout.items() if not v_meta.get(k)}
                    if missing_v:
                        v_row.metadata = {**v_meta, **missing_v}
                        await v_row.save(using_db=connection, update_fields=["metadata", "updated_at"])
            scene_count = await self._persist_scenes(
                connection,
                source=source,
                prompts=prompts,
                asset_index=asset_index,
                forms=forms,
                pipeline_metadata=pipeline_metadata,
            )
            await Chapter.filter(id=source.chapter_id).using_db(connection).update(
                status=TaskStatusEnum.completed.value,
                workflow_status=WorkflowStatus.storyboard_ready.value,
            )
            await RemakeSource.filter(id=source.id).using_db(connection).update(
                media_status="completed"
            )
        source.media_status = "completed"
        return {"asset_count": len(asset_index), "scene_count": scene_count}

    async def _persist_assets(
        self,
        connection: BaseDBAsyncClient,
        *,
        source: RemakeSource,
        assets: dict[str, list[dict[str, Any]]],
        preserve_existing: bool = False,
    ) -> dict[str, Asset]:
        result: dict[str, Asset] = {}
        chapter = await Chapter.get(id=source.chapter_id).using_db(connection)
        for group, asset_type in _ASSET_GROUPS:
            for item in assets.get(group, []):
                if not isinstance(item, dict):
                    continue
                reference_id = str(item.get("id", "")).strip()
                name = str(item.get("name", "")).strip()
                if not reference_id or not name:
                    continue
                description = str(item.get("description", "")).strip()
                base_traits = str(item.get("base_traits") or description).strip()
                layout = (
                    _remake_person_metadata(str(item.get("label", "")), base_traits)
                    if asset_type == AssetTypeEnum.person
                    else {}
                )
                identity = item.get("project_asset_id")
                if identity is not None:
                    existing = await Asset.get_or_none(id=identity, novel_id=source.novel_id,
                                                       asset_type=asset_type.value).using_db(connection)
                    if existing is None:
                        raise RemakePersistenceError(f"重制资产已移除：{name}")
                else:
                    existing = await Asset.get_or_none(novel_id=source.novel_id, asset_type=asset_type.value,
                                                       canonical_name=name).using_db(connection)
                if existing is None:
                    existing = await Asset.create(
                        using_db=connection,
                        novel_id=source.novel_id,
                        asset_type=asset_type.value,
                        canonical_name=name,
                        aliases=[],
                        description=description,
                        base_traits=base_traits,
                        is_global=True,
                        source_chapters=[chapter.number],
                        last_updated_chapter=chapter.number,
                        metadata={
                            **layout,
                            "analysis_source": "remake_decomposition",
                            "remake_source_id": source.id,
                            "remake_source_ids": [source.id],
                            "remake_reference_id": reference_id,
                            "remake_label": str(item.get("label", "")),
                            **({k: item[k] for k in ("remake_identity_anchor", "remake_identity_name")}
                               if item.get("remake_identity_anchor") else {}),
                            **({"identity_review": True} if item.get("identity_review") else {}),
                        },
                    )
                else:
                    metadata = existing.metadata if isinstance(existing.metadata, dict) else {}
                    raw_source_ids = metadata.get("remake_source_ids")
                    source_ids = [
                        int(value)
                        for value in (raw_source_ids if isinstance(raw_source_ids, list) else [])
                        if isinstance(value, int)
                    ]
                    legacy_source_id = metadata.get("remake_source_id")
                    if isinstance(legacy_source_id, int) and legacy_source_id not in source_ids:
                        source_ids.append(legacy_source_id)
                    if source.id not in source_ids:
                        source_ids.append(source.id)
                        source_ids.sort()
                    owned = (
                        metadata.get("analysis_source") == "remake_decomposition"
                        and not preserve_existing
                        and identity is None
                        and not item.get("form_name")
                        and legacy_source_id == source.id
                    )
                    chapters = list(existing.source_chapters or [])
                    if chapter.number not in chapters:
                        chapters.append(chapter.number)
                        chapters.sort()
                    existing.source_chapters = chapters
                    if owned:
                        existing.description = description
                        existing.base_traits = base_traits
                        existing.last_updated_chapter = chapter.number
                        existing.metadata = {
                            **metadata,
                            **layout,
                            "remake_source_ids": source_ids,
                            "remake_reference_id": reference_id,
                            "remake_label": str(item.get("label", "")),
                        }
                        update_fields = [
                            "description",
                            "base_traits",
                            "source_chapters",
                            "last_updated_chapter",
                            "metadata",
                            "updated_at",
                        ]
                    else:
                        missing_layout = {k: v for k, v in layout.items() if not metadata.get(k)}
                        existing.metadata = {
                            **metadata,
                            **missing_layout,
                            "remake_source_ids": source_ids,
                        }
                        update_fields = ["source_chapters", "metadata", "updated_at"]
                    await existing.save(using_db=connection, update_fields=update_fields)
                result[reference_id] = existing
        return result

    async def save_available_shots(self, source, prompts, task_id):
        """Make completed prompts available without marking the failed asset branch complete."""
        async with in_transaction() as connection:
            await Novel.filter(id=source.novel_id).using_db(connection).select_for_update().get()
            if not await RemakeSource.filter(id=source.id, analysis_task_id=task_id).using_db(connection).exists():
                return
            await self._persist_scenes(connection, source=source, prompts=prompts, asset_index={}, forms={},
                pipeline_metadata={"asset_inventory": "failed"}, insert_only=True)

    async def _persist_scenes(
        self,
        connection: BaseDBAsyncClient,
        *,
        source: RemakeSource,
        prompts: list[dict[str, Any]],
        asset_index: dict[str, Asset],
        forms: dict,
        pipeline_metadata: dict[str, Any],
        insert_only: bool = False,
    ) -> int:
        sequences: set[int] = set()
        for position, item in enumerate(prompts, start=1):
            sequence = _positive_int(item.get("shot_index"), position)
            sequences.add(sequence)
            scene = await Scene.get_or_none(
                chapter_id=source.chapter_id,
                sequence=sequence,
            ).using_db(connection)
            if insert_only and scene is not None:
                continue
            metadata = scene.metadata if scene and isinstance(scene.metadata, dict) else {}
            if scene is not None and metadata.get("remake_source_id") != source.id:
                raise RemakePersistenceError(
                    f"第 {sequence} 个分镜已存在，无法覆盖非重制生成内容"
                )
            scene_metadata = {
                **metadata,
                "analysis_source": "remake_decomposition",
                "remake_source_id": source.id,
                "source_file": str(item.get("file", "")),
                "confidence": item.get("confidence"),
                "pipeline": dict(pipeline_metadata),
            }
            if isinstance(span := item.get("source_interval"), dict) and "start_seconds" in span and "end_seconds" in span:
                scene_metadata["source_range"] = {
                    "start": round(float(span["start_seconds"]), 3),
                    "end": round(float(span["end_seconds"]), 3),
                }
            summary_desc = _shot_timeline_summary(sequence, item)
            if insert_only:
                scene_metadata["partial_prompt_hash"] = hashlib.sha256(item["prompt"].encode()).hexdigest()
            elif saved_hash := scene_metadata.pop("partial_prompt_hash", None):
                if hashlib.sha256((scene.prompt or "").encode()).hexdigest() != saved_hash:
                    continue  # An editor has already changed this recovered prompt.
            if forms:
                bindings = {}
                for ref in item.get("asset_refs", []):
                    key = ref["asset_id"]
                    if key in forms:
                        choices = bindings.setdefault(str(asset_index[key].id), [])
                        if forms[key] not in choices:
                            choices.append(forms[key])
                scene_metadata["asset_variant_ids"] = bindings
            if scene is None:
                scene = await Scene.create(
                    using_db=connection,
                    chapter_id=source.chapter_id,
                    sequence=sequence,
                    description=summary_desc,
                    prompt_params=item,
                    prompt=str(item.get("prompt", "")),
                    duration=float(item.get("duration_seconds", 0) or 0),
                    status=TaskStatusEnum.pending.value,
                    metadata=scene_metadata,
                )
            else:
                scene.description = summary_desc
                scene.prompt_params = item
                scene.prompt = str(item.get("prompt", ""))
                scene.duration = float(item.get("duration_seconds", 0) or 0)
                scene.metadata = scene_metadata
                await scene.save(
                    using_db=connection,
                    update_fields=[
                        "description",
                        "prompt_params",
                        "prompt",
                        "duration",
                        "metadata",
                        "updated_at",
                    ],
                )
            await scene.assets.clear(using_db=connection)
            referenced = []
            for reference in item.get("asset_refs", []):
                if not isinstance(reference, dict):
                    continue
                asset = asset_index.get(str(reference.get("asset_id", "")))
                if asset is not None and asset not in referenced:
                    referenced.append(asset)
            if referenced:
                await scene.assets.add(*referenced, using_db=connection)

        if insert_only or len(sequences) < pipeline_metadata.get("segment_count", 0):
            return len(sequences)

        owned_scenes = await Scene.filter(chapter_id=source.chapter_id).using_db(connection)
        for scene in owned_scenes:
            metadata = scene.metadata if isinstance(scene.metadata, dict) else {}
            if (
                metadata.get("remake_source_id") == source.id
                and scene.sequence not in sequences
            ):
                await scene.delete(using_db=connection)
        return len(sequences)


def _shot_timeline_summary(sequence: int, item: dict[str, Any]) -> str:
    """构建 VIDEO.md L1 风格的紧凑单行镜头摘要，供分镜列表与创作助手检索按需读取。"""
    parts: list[str] = []
    span = item.get("source_interval")
    if isinstance(span, dict) and "start_seconds" in span and "end_seconds" in span:
        parts.append(f"[{float(span['start_seconds']):.1f}s-{float(span['end_seconds']):.1f}s]")
    desc = str(item.get("description") or item.get("visual_prose") or "").strip()
    if desc:
        parts.append(re.sub(r"\s+", " ", desc)[:90])
    dialogues = [str(line).strip() for line in (item.get("dialogue") or []) if str(line).strip()]
    if dialogues:
        parts.append(re.sub(r"\s+", " ", dialogues[0])[:60])
    if not desc and not dialogues:
        return f"重制镜头 {sequence}"
    return " ".join(parts)


def _positive_int(value: Any, fallback: int) -> int:
    try:
        result = int(value)
    except (TypeError, ValueError):
        return fallback
    return result if result > 0 else fallback


remake_result_persistence = RemakeResultPersistence()
