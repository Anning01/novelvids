"""Free text proposes production; only exact commands or UI actions grant execution."""

import logging
import re
from uuid import UUID, uuid5

logger = logging.getLogger(__name__)

from schemas.agent_workflow import (
    ProductionAuthorization,
    ProductionIntent,
    StoryboardProductionOptions,
)
from schemas.video import VideoGenerationOptions
from services.creation_agent.skill_execution import current_execution

INTERNAL_INPUT_KEYS = {"resolved_production_intents", "production_proposals"}


def public_run_input(value):
    return {key: item for key, item in value.items() if key not in INTERNAL_INPUT_KEYS}


# A deliberately small command vocabulary: full-message equality, not keyword
# matching. Other wording can propose a task for explicit UI confirmation.
DIRECT_COMMANDS = {
    "image": {
        "生成图片",
        "生成选中角色的图片",
        "generate image",
        "generate images",
        "generate the selected images",
    },
    "video": {
        "生成视频",
        "生成选中分镜的视频",
        "generate video",
        "generate videos",
        "generate the selected videos",
    },
    "assets": {"提取本章资产", "extract chapter assets"},
    "storyboard": {"生成本章分镜", "generate chapter storyboard"},
    "story": {"分析故事", "analyze story"},
    "compose": {"合成本章视频", "compose chapter video"},
}


def direct_operation(message: str):
    command = message.strip().casefold()
    command = re.sub(r"[。！.!]$", "", command)
    return next(
        (
            operation
            for operation, commands in DIRECT_COMMANDS.items()
            if command in commands
        ),
        None,
    )


def _serialize_intent(intent: ProductionIntent) -> dict:
    data = intent.model_dump(mode="json")
    if intent.video_options is not None:
        data["video_options"] = intent.video_options.model_dump(mode="json", exclude_unset=True)
    return data


async def _resolve_target_entries(raw_targets) -> list[dict]:
    from models.asset import Asset
    from models.asset_variant import AssetVariant
    from models.scene import Scene

    entries = []
    for target in raw_targets or ():
        model = {"asset": Asset, "scene": Scene, "variant": AssetVariant}.get(target.kind)
        if model is None:
            continue
        row = await model.get_or_none(id=target.id)
        if row:
            entries.append(
                {
                    "kind": target.kind,
                    "id": target.id,
                    "asset_id": row.asset_id if target.kind == "variant" else None,
                    "name": getattr(row, "canonical_name", None)
                    or getattr(row, "name", None)
                    or getattr(row, "description", ""),
                }
            )
    return entries


async def resolve_production_intents(request, novel_id, user_message):
    execution = current_execution.get()
    if request.write_scope == "read_only":
        return request.model_copy(update={"production_intents": []})
    saved = user_message.run_input.get("resolved_production_intents")
    if saved is not None:
        return request.model_copy(
            update={
                "production_intents": [
                    ProductionIntent.model_validate(item) for item in saved
                ]
            }
        )
    from config import settings
    from models.remake_source import RemakeSource
    from services import user_skills
    from services.model_resolution import resolve_scope_configs
    from utils.enums import AiTaskTypeEnum

    targets = await _resolve_target_entries(request.targets)
    focused_targets = await _resolve_target_entries(getattr(request, "focus_targets", ()))
    direct_candidates = targets or focused_targets
    operation = direct_operation(request.message)
    specifications = []
    if operation in {"image", "video"}:
        for target in direct_candidates:
            if operation == "image" and target["kind"] in {"asset", "variant"}:
                specifications.append(
                    {
                        "operation": operation,
                        "target_id": target["asset_id"] or target["id"],
                        **(
                            {"variant_id": target["id"]}
                            if target["kind"] == "variant"
                            else {}
                        ),
                    }
                )
            elif operation == "video" and target["kind"] == "scene":
                specifications.append(
                    {"operation": operation, "target_id": target["id"]}
                )
    elif operation == "story" and request.write_scope == "project":
        specifications = [{"operation": operation, "target_id": novel_id}]
    elif (
        operation in {"assets", "storyboard", "compose"}
        and request.chapter_id
        and request.write_scope in {"chapter", "project"}
    ):
        specifications = [{"operation": operation, "target_id": request.chapter_id}]

    if specifications:
        granted = True
    else:
        # This classifier can suggest targets and explicit parameters, but its output
        # can never authorize media calls without explicit UI confirmation.
        sources = await RemakeSource.filter(novel_id=novel_id).values(
            "id", "chapter_id", "episode_number", "media_status"
        )
        from models.asset import Asset
        from models.chapter import Chapter
        from models.chapter_export import ChapterExport
        from models.scene import Scene
        chapters = await Chapter.filter(novel_id=novel_id).order_by("number", "id").values(
            "id", "number", "name"
        )
        chapter_num_by_id = {row["id"]: row["number"] for row in chapters}
        scope_scenes: list[dict] = []
        scope_assets: list[dict] = []
        if request.write_scope in {"chapter", "project"}:
            scene_qs = (
                Scene.filter(chapter_id=request.chapter_id)
                if request.write_scope == "chapter" and request.chapter_id
                else Scene.filter(chapter__novel_id=novel_id)
            )
            for s_row in await scene_qs.order_by("chapter_id", "sequence", "id").limit(200).values(
                "id", "chapter_id", "sequence", "description"
            ):
                scope_scenes.append({
                    "kind": "scene",
                    "id": s_row["id"],
                    "chapter_id": s_row["chapter_id"],
                    "episode_number": chapter_num_by_id.get(s_row["chapter_id"]),
                    "sequence": s_row["sequence"],
                    "description": (s_row["description"] or "")[:80],
                })
            asset_rows = await Asset.filter(
                novel_id=novel_id, asset_type__in=[1, 2, 3]
            ).prefetch_related("variants").order_by("id").limit(200)
            active_ep = chapter_num_by_id.get(request.chapter_id) if request.chapter_id else None
            for a_obj in asset_rows:
                if (
                    request.write_scope == "chapter"
                    and active_ep is not None
                    and not a_obj.is_global
                    and a_obj.source_chapters
                    and active_ep not in a_obj.source_chapters
                ):
                    continue
                scope_assets.append({
                    "kind": "asset",
                    "id": a_obj.id,
                    "asset_type": a_obj.asset_type,
                    "name": a_obj.canonical_name,
                    "variants": [
                        {"kind": "variant", "id": v.id, "asset_id": a_obj.id, "name": v.name}
                        for v in a_obj.variants
                    ],
                })
        exports = await ChapterExport.filter(
            novel_id=novel_id, parent_export_id__isnull=True, source_sha256__not_isnull=True
        ).order_by('-id').limit(20).values('id', 'chapter_id', 'source_sha256')
        user_id = (execution.params.get("user_id") if execution else None) or 0
        team_id = (execution.params.get("team_id") if execution and settings.AUTH_ENABLED else None)
        skill_listing = await user_skills.list_skills(user_id, "storyboard")
        storyboard_skills = [
            {
                "id": entry["id"],
                "name": entry["name"],
                "version_label": entry.get("version_label"),
            }
            for entry in skill_listing.get("items", [])
            if entry.get("is_active", True)
        ]
        video_models = [
            {"id": cfg.id, "name": cfg.name, "model": cfg.model}
            for cfg in await resolve_scope_configs(AiTaskTypeEnum.video.value, team_id)
        ]
        image_models = [
            {"id": cfg.id, "name": cfg.name, "model": cfg.model}
            for cfg in await resolve_scope_configs(AiTaskTypeEnum.reference_image.value, team_id)
        ]
        valid_skill_ids = {entry["id"] for entry in storyboard_skills}
        valid_video_ids = {entry["id"] for entry in video_models}
        valid_image_ids = {entry["id"] for entry in image_models}

        result = await execution.generate(
            "authorization",
            {
                "user_message": request.message,
                "selected_targets": targets,
                "focused_targets": focused_targets,
                "chapter_id": request.chapter_id,
                "chapters": chapters,
                "scenes": scope_scenes,
                "assets": scope_assets,
                "project_id": novel_id,
                "remake_sources": sources,
                "chapter_exports": exports,
                "storyboard_skills": storyboard_skills,
                "video_models": video_models,
                "image_models": image_models,
                "write_scope": request.write_scope,
            },
            ProductionAuthorization,
        )
        from models.asset_variant import AssetVariant
        specifications = []
        for item in result.intents:
            quote = (item.source_quote or "").strip()
            if not quote or (item.source_quote not in request.message and quote not in request.message):
                continue
            spec: dict = {"operation": item.operation, "target_id": item.target_id}
            if item.operation == "image":
                if item.variant_id is not None:
                    spec["variant_id"] = item.variant_id
                else:
                    selected_variants = [
                        t for t in targets
                        if t["kind"] == "variant" and t["asset_id"] == item.target_id
                    ]
                    if request.write_scope == "selected" and len(selected_variants) == 1:
                        spec["variant_id"] = selected_variants[0]["id"]
                    elif not await Asset.filter(id=item.target_id, novel_id=novel_id).exists():
                        v_row = await AssetVariant.get_or_none(id=item.target_id, asset__novel_id=novel_id)
                        if v_row is not None:
                            spec["target_id"] = v_row.asset_id
                            spec["variant_id"] = v_row.id
                if item.media_model_config_id in valid_image_ids:
                    spec["media_model_config_id"] = item.media_model_config_id
            elif item.operation == "video":
                if item.media_model_config_id in valid_video_ids:
                    spec["media_model_config_id"] = item.media_model_config_id
                if item.video_options is not None:
                    v_opts = item.video_options.model_dump(exclude_none=True)
                    if v_opts:
                        spec["video_options"] = VideoGenerationOptions(**v_opts)
            elif item.operation == "storyboard":
                if item.replace_existing:
                    spec["replace_existing"] = True
                if item.storyboard_options is not None:
                    raw_sb = item.storyboard_options
                    clean_sb = {
                        key: val
                        for key, val in (
                            ("skill_id", raw_sb.skill_id if raw_sb.skill_id in valid_skill_ids else None),
                            ("shot_duration_max", raw_sb.shot_duration_max),
                            ("video_model_config_id", raw_sb.video_model_config_id if raw_sb.video_model_config_id in valid_video_ids else None),
                            ("generate_blocking_maps", raw_sb.generate_blocking_maps),
                            ("sheet_model_config_id", raw_sb.sheet_model_config_id if raw_sb.sheet_model_config_id in valid_image_ids else None),
                        )
                        if val is not None
                    }
                    if clean_sb:
                        spec["storyboard_options"] = StoryboardProductionOptions(**clean_sb)
            specifications.append(spec)
        granted = False
    intents = [
        ProductionIntent(
            **item,
            request_id=uuid5(UUID(execution.params["task_id"]), f"intent:{index}"),
        )
        for index, item in enumerate(specifications)
    ]
    # Scope checks apply before presenting proposals as well as before executing.
    from services.creation_agent.intent_tools import validate_intent_scope

    checked = []
    for intent in intents:
        try:
            await validate_intent_scope(intent, request=request, novel_id=novel_id)
            if intent.operation == 'enhance_export':
                from controllers.chapter_export import chapter_exports
                from services.creation_agent.handler import authorize_run
                from schemas.video_export import ExportEnhanceIn
                ctx = await authorize_run(execution.params)
                export = await chapter_exports.get(intent.target_id, ctx)
                models = await chapter_exports.configs(ctx)
                if not models:
                    continue
                quote = await chapter_exports.quote(export, models[0].id, ctx)
                intent = intent.model_copy(update={'enhancement':ExportEnhanceIn(model_config_id=models[0].id,
                    source_sha256=quote['source_sha256'], quote_version=quote['quote_version'])})
        except ValueError:
            continue
        checked.append(intent)
    user_message.run_input = {
        **user_message.run_input,
        "resolved_production_intents": [
            _serialize_intent(item) for item in checked
        ]
        if granted
        else [],
        "production_proposals": [_serialize_intent(item) for item in checked]
        if not granted
        else [],
    }
    await user_message.save(update_fields=["run_input"])
    return request.model_copy(update={"production_intents": checked if granted else []})


async def _production_proposal_detail(message, task):
    original = public_run_input(message.run_input)
    from utils.messages import localized_message

    intents = [
        ProductionIntent.model_validate(item)
        for item in message.run_input["production_proposals"]
    ]
    labels = []
    from models.asset import Asset
    from models.asset_variant import AssetVariant
    from models.scene import Scene
    from models.chapter import Chapter
    from models.novel import Novel
    from models.remake_source import RemakeSource
    from models.chapter_export import ChapterExport

    for intent in intents:
        model = {
            "image": Asset,
            "video": Scene,
            "story": Novel,
            "assets": Chapter,
            "storyboard": Chapter,
            "compose": Chapter,
            "remake": RemakeSource,
            'prepare_export': Chapter,
            'enhance_export': ChapterExport,
        }[intent.operation]
        row = await model.get_or_none(id=intent.target_id)
        label = (
            getattr(row, "canonical_name", None)
            or getattr(row, "name", None)
            or getattr(row, "description", None)
            or getattr(row, "original_filename", None)
            or str(intent.target_id)
        )
        if intent.variant_id:
            variant = await AssetVariant.get_or_none(
                id=intent.variant_id, asset_id=intent.target_id
            )
            label += " / " + (variant.name if variant else str(intent.variant_id))
        if intent.operation == "storyboard":
            from models.config import AiModelConfig
            from services import user_skills

            lang = task.request_params.get("prompt_language", "en")
            if intent.replace_existing:
                label += " · " + localized_message("覆盖重拆", _language=lang)
            if intent.storyboard_options:
                sb = intent.storyboard_options
                if sb.skill_id is not None:
                    try:
                        detail = await user_skills.detail_skill(
                            task.request_params.get("user_id") or 0, "storyboard", sb.skill_id
                        )
                        label += " · " + detail["name"]
                    except Exception as error:
                        logger.warning(
                            "Failed to load storyboard skill %s for proposal label: %s",
                            sb.skill_id,
                            type(error).__name__,
                        )
                if sb.shot_duration_max is not None:
                    label += f" · ≤{sb.shot_duration_max}s"
                if sb.video_model_config_id is not None:
                    cfg = await AiModelConfig.get_or_none(id=sb.video_model_config_id)
                    if cfg:
                        label += f" · {cfg.name}"
                if sb.generate_blocking_maps is True:
                    label += " · " + localized_message("空间定位图", _language=lang)
        elif intent.operation in {"video", "image"}:
            from models.config import AiModelConfig

            if intent.media_model_config_id:
                cfg = await AiModelConfig.get_or_none(id=intent.media_model_config_id)
                if cfg:
                    label += f" · {cfg.name}"
            if intent.operation == "video" and intent.video_options:
                raw_opts = intent.video_options.model_dump(exclude_unset=True)
                for key in ("resolution", "aspect_ratio"):
                    if raw_opts.get(key):
                        label += f" · {raw_opts[key]}"
                if raw_opts.get("duration"):
                    label += f" · {raw_opts['duration']}s"
        if intent.operation == 'enhance_export' and intent.enhancement:
            from controllers.chapter_export import chapter_exports
            from services.creation_agent.handler import authorize_run
            try:
                ctx = await authorize_run(task.request_params)
                quote = await chapter_exports.quote(row, intent.enhancement.model_config_id, ctx, intent.enhancement.resolution)
                if quote['quote_version'] == intent.enhancement.quote_version:
                    label += f" · {quote['config_snapshot']['name']} · {intent.enhancement.resolution} · ¥{quote['amount']}"
                else:
                    label += ' · ' + localized_message('来源或报价已变化，请重新确认')
            except Exception:
                label += ' · ' + localized_message('请先核对高清导出的来源与费用')
        labels.append({"operation": intent.operation, "target_label": label})
    return {
        "confirmation_request_id": str(
            uuid5(UUID(str(task.id)), "production-confirmation")
        ),
        "message": localized_message(
            "确认执行所列生成任务",
            _language=task.request_params.get("prompt_language", "en"),
        ),
        "labels": labels,
        "intents": message.run_input["production_proposals"],
        "chapter_id": original.get("chapter_id"),
        "targets": original.get("targets", []),
        "write_scope": original.get("write_scope", "selected"),
        "model_config_id": original.get("model_config_id"),
    }



async def pending_productions(tasks) -> dict[str, dict | None]:
    """Batch the confirmation gate for a history page; only real proposals resolve labels."""
    from models.creation_agent import AgentMessage

    pending: dict[str, dict | None] = {str(task.id): None for task in tasks}
    if not tasks:
        return pending
    proposals: dict[str, object] = {}
    confirmation_ids: dict[str, object] = {}
    for message in await AgentMessage.filter(task_id__in=[task.id for task in tasks], role="user"):
        if not (message.run_input or {}).get("production_proposals"):
            continue
        key = str(message.task_id)
        proposals[key] = message
        confirmation_ids[key] = uuid5(UUID(key), "production-confirmation")
    confirmed = set()
    if confirmation_ids:
        rows = await AgentMessage.filter(
            request_id__in=list(confirmation_ids.values()), role="user"
        ).values_list("conversation_id", "request_id")
        confirmed = {(conversation_id, str(request_id)) for conversation_id, request_id in rows}
    for task in tasks:
        message = proposals.get(str(task.id))
        if message is None or (message.conversation_id, str(confirmation_ids[str(task.id)])) in confirmed:
            continue
        pending[str(task.id)] = await _production_proposal_detail(message, task)
    from models.agent_operation import AgentOperation
    from services.creation_agent.plans import PLAN_KEY, plan_proposal
    plan_tasks = [task.id for task in tasks if task.request_params.get('has_creation_plan')]
    plans = await AgentOperation.filter(task_id__in=plan_tasks, key=PLAN_KEY, state='completed') if plan_tasks else []
    for row in plans:
        pending[str(row.task_id)] = await plan_proposal(row.task_id)
    return pending


async def pending_production(task_id):
    from models.ai_task import AiTask

    task = await AiTask.get(id=task_id)
    return (await pending_productions([task]))[str(task.id)]
