from utils.messages import public_generation_error
"""Public task receipts contain state and identifiers, never model credentials."""

from models.ai_task import AiTask
from models.agent_operation import AgentOperation
from services.oss import resolve_media_url


def _safe_public_media_urls(raw_urls) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for item in raw_urls or ():
        if not isinstance(item, str):
            continue
        cleaned = item.strip()
        if not cleaned or (cleaned.startswith('data:') and len(cleaned) > 2048):
            continue
        resolved = resolve_media_url(cleaned) or cleaned
        if resolved not in seen:
            seen.add(resolved)
            result.append(resolved)
    return result


def _extract_input_images(params: dict) -> list[str]:
    candidates: list[str] = []
    source_sheet = params.get('source_sheet')
    if isinstance(source_sheet, dict) and isinstance(source_sheet.get('image_url'), str):
        candidates.append(source_sheet['image_url'])
    for key in ('reference_images', 'extra_reference_urls'):
        items = params.get(key)
        if isinstance(items, list):
            candidates.extend(val for val in items if isinstance(val, str))
    for key in ('first_frame_url', 'last_frame_url'):
        val = params.get(key)
        if isinstance(val, str):
            candidates.append(val)
    ref_media = params.get('reference_media')
    if isinstance(ref_media, list):
        for item in ref_media:
            if isinstance(item, dict) and item.get('type', 'image') == 'image' and isinstance(item.get('url'), str):
                candidates.append(item['url'])
    return _safe_public_media_urls(candidates)


def _extract_output_images(data: dict) -> list[str]:
    candidates: list[str] = []
    images = data.get('images')
    if isinstance(images, list):
        candidates.extend(val for val in images if isinstance(val, str))
    for key in ('image_url', 'main_image'):
        val = data.get(key)
        if isinstance(val, str):
            candidates.append(val)
    sheet = data.get('sheet')
    if isinstance(sheet, dict) and isinstance(sheet.get('image_url'), str):
        candidates.append(sheet['image_url'])
    return _safe_public_media_urls(candidates)


def receipt_of(task, *, target_label: str | None = None) -> dict:
    """Project one task the way production receipts have always reported it."""
    params = task.request_params or {}
    operation = params.get("operation")
    data = task.response_data or {}
    resolved_operation = operation or {
        1: "assets",
        2: "image",
        3: "storyboard",
        5: "story",
        6: "remake",
    }.get(task.task_type, "video")
    story_progress = {}
    if operation == 'story_memory_recheck' and isinstance(data.get('completed'), list):
        total = data.get('total')
        if isinstance(total, int) and total > 0:
            story_progress['story_review_progress'] = {'completed': len(data['completed']), 'total': total}

    variant_id = params.get('variant_id') or data.get('variant_id')
    asset_id = params.get('asset_id')
    scene_id = params.get('scene_id') or data.get('scene_id')
    chapter_id = params.get('chapter_id') or data.get('chapter_id')
    target_kind = (
        'variant' if variant_id else
        'asset' if asset_id else
        'scene' if scene_id else
        'chapter' if chapter_id else
        None
    )
    target_id = variant_id or asset_id or scene_id or chapter_id
    input_images = _extract_input_images(params)
    output_images = _extract_output_images(data)
    raw_video = (
        (data.get('video_url') or data.get('url') or data.get('merged_url'))
        if resolved_operation in {'video', 'compose', 'prepare_export', 'enhance_export'}
        else None
    )
    output_video = (resolve_media_url(raw_video) or raw_video) if isinstance(raw_video, str) and raw_video.strip() else None
    edit_instruction = params.get('edit_instruction')

    media_meta = {}
    if target_kind and target_id:
        media_meta['target_kind'] = target_kind
        media_meta['target_id'] = target_id
    if asset_id:
        media_meta['asset_id'] = asset_id
    if variant_id:
        media_meta['variant_id'] = variant_id
    if scene_id and operation not in {"storyboard_sheet", "storyboard_sheet_edit"}:
        media_meta['scene_id'] = scene_id
    if target_label:
        media_meta['target_label'] = target_label
    if input_images:
        media_meta['input_images'] = input_images
    if output_images:
        media_meta['output_images'] = output_images
    if output_video:
        media_meta['output_video'] = output_video
    if isinstance(edit_instruction, str) and edit_instruction.strip():
        media_meta['edit_instruction'] = edit_instruction.strip()[:240]

    return {
        "task_id": str(task.id),
        **story_progress,
        **({"scene_id": params.get("scene_id"), "saved": data.get("saved")}
           if operation in {"storyboard_sheet", "storyboard_sheet_edit"} else {}),
        **media_meta,
        "operation": resolved_operation,
        "status": task.status,
        "progress": task.progress if isinstance(getattr(task, "progress", None), int) else 0,
        "stage": task.stage,
        "started_at": task.started_at.isoformat() if task.started_at else None,
        "finished_at": task.finished_at.isoformat() if task.finished_at else None,
        "error": public_generation_error(task.error_message),
    }


async def _resolve_child_target_labels(children: list) -> dict[str, str]:
    from models.asset import Asset
    from models.asset_variant import AssetVariant
    from models.scene import Scene

    asset_ids: set[int] = set()
    variant_ids: set[int] = set()
    scene_ids: set[int] = set()
    for child in children:
        params = child.request_params or {}
        data = child.response_data or {}
        if isinstance(params.get('asset_id'), int):
            asset_ids.add(params['asset_id'])
        vid = params.get('variant_id') or data.get('variant_id')
        if isinstance(vid, int):
            variant_ids.add(vid)
        sid = params.get('scene_id') or data.get('scene_id')
        if isinstance(sid, int):
            scene_ids.add(sid)

    assets = {row.id: row.canonical_name for row in await Asset.filter(id__in=asset_ids).only('id', 'canonical_name')} if asset_ids else {}
    variants = {row.id: (row.asset_id, row.name) for row in await AssetVariant.filter(id__in=variant_ids).only('id', 'asset_id', 'name')} if variant_ids else {}
    missing_parent_ids = {aid for aid, _ in variants.values() if aid not in assets}
    if missing_parent_ids:
        assets.update({row.id: row.canonical_name for row in await Asset.filter(id__in=missing_parent_ids).only('id', 'canonical_name')})
    scenes = {row.id: row.sequence for row in await Scene.filter(id__in=scene_ids).only('id', 'sequence')} if scene_ids else {}

    labels: dict[str, str] = {}
    for child in children:
        params = child.request_params or {}
        data = child.response_data or {}
        vid = params.get('variant_id') or data.get('variant_id')
        aid = params.get('asset_id')
        sid = params.get('scene_id') or data.get('scene_id')
        if isinstance(vid, int) and vid in variants:
            parent_id, vname = variants[vid]
            parent_name = assets.get(parent_id, '')
            labels[str(child.id)] = f'{parent_name} · {vname}' if parent_name else vname
        elif isinstance(aid, int) and aid in assets:
            labels[str(child.id)] = assets[aid]
        elif isinstance(sid, int) and sid in scenes:
            labels[str(child.id)] = f'镜头 #{scenes[sid]}'
    return labels


async def production_receipts_for(tasks) -> dict[str, list[dict]]:
    """Batch receipts for a history page: one operation query and one child lookup."""
    receipts = {
        str(task.id): ([receipt_of(task)]
                       if task.request_params.get("workflow_version") and task.task_type != 7 else [])
        for task in tasks
    }
    if not tasks:
        return receipts
    operations = await AgentOperation.filter(
        task_id__in=[task.id for task in tasks], state="completed", key__startswith="submit:"
    )
    child_ids = [row.result.get("task_id") for row in operations if row.result.get("task_id")]
    child_rows = await AiTask.filter(id__in=child_ids) if child_ids else []
    children = {str(child.id): child for child in child_rows}
    labels = await _resolve_child_target_labels(child_rows) if child_rows else {}
    for row in operations:
        cid = str(row.result.get("task_id"))
        child = children.get(cid)
        if child:
            receipts[str(row.task_id)].append(receipt_of(child, target_label=labels.get(cid)))
    return receipts


async def production_receipts(task_id):
    task = await AiTask.get(id=task_id)
    return (await production_receipts_for([task]))[str(task.id)]


async def usage_summaries(messages) -> dict[int, dict]:
    """Aggregate child-run usage per message; one conversation load for a whole page."""
    from models.creation_agent import AgentMessage

    summaries = {message.id: dict(message.usage or {}) for message in messages}
    if not messages:
        return summaries
    children: dict[str, list] = {}
    rows = await AgentMessage.filter(
        conversation_id__in={message.conversation_id for message in messages}, role="assistant"
    ).select_related("task")
    plan_runs = {str(message.task_id) for message in messages
                 if (message.run_input or {}).get('creation_run_id') == str(message.task_id)}
    if plan_runs:
        operations = await AgentOperation.filter(task_id__in=list(plan_runs), key__startswith='submit:', state='completed')
        ids = [row.result['task_id'] for row in operations if row.result.get('task_id')]
        conversations = await AgentMessage.filter(task_id__in=ids).values_list('conversation_id', flat=True)
        extra = await AgentMessage.filter(conversation_id__in=list(set(conversations)), role='assistant').select_related('task')
        known = {row.id for row in rows}
        rows.extend(row for row in extra if row.id not in known)
    for child in rows:
        parent = (child.task.request_params or {}).get("parent_task_id")
        if parent:
            children.setdefault(parent, []).append(child)
        run = (child.task.request_params or {}).get('creation_run_id')
        if run in plan_runs and str(child.task_id) != run and parent != run:
            children.setdefault(run, []).append(child)
    for message in messages:
        summary = summaries[message.id]
        for child in children.get(str(message.task_id), ()):
            for key in (
                "requests",
                "input_tokens",
                "output_tokens",
                "cache_read_tokens",
                "summary_requests",
            ):
                summary[key] = summary.get(key, 0) + (child.usage or {}).get(key, 0)
            summary["missing_usage"] = summary.get("missing_usage", False) or (
                child.usage or {}
            ).get("missing_usage", False)
    return summaries


async def usage_summary(message):
    return (await usage_summaries([message]))[message.id]
