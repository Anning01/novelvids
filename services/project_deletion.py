"""Remove a project from creation surfaces while retaining its settlement graph."""
from datetime import datetime, timezone
from uuid import uuid4

from fastapi import HTTPException

from models.ai_task import AiTask
from models.agent_operation import AgentOperation
from models.asset import Asset
from models.chapter import Chapter
from models.novel import Novel
from models.scene import Scene
from services.creation_objects import project_write
from utils.enums import TaskStatusEnum

ACTIVE = {TaskStatusEnum.pending.value, TaskStatusEnum.running.value, TaskStatusEnum.queued.value}


async def project_tasks(novel_id: int) -> list[AiTask]:
    chapters = set(await Chapter.filter(novel_id=novel_id).values_list('id', flat=True))
    scenes = set(await Scene.with_deleted().filter(chapter_id__in=chapters).values_list('id', flat=True))
    assets = set(await Asset.with_deleted().filter(novel_id=novel_id).values_list('id', flat=True))
    all_tasks = await AiTask.all()
    related = {task.id: task for task in all_tasks if (
        str((task.request_params or {}).get('novel_id')) == str(novel_id)
        or (task.request_params or {}).get('chapter_id') in chapters
        or (task.request_params or {}).get('scene_id') in scenes
        or (task.request_params or {}).get('asset_id') in assets
    )}
    while True:
        ids = {str(key) for key in related}
        children = [task for task in all_tasks if task.id not in related and any(
            str((task.request_params or {}).get(key)) in ids for key in ('parent_task_id', 'origin_run_id'))]
        if not children:
            return list(related.values())
        related.update({task.id: task for task in children})


async def remove_project(project) -> None:
    from services.task_cancellation import cancel_task

    original_cover = project.cover
    async with project_write(project.id) as connection:
        tasks = await project_tasks(project.id)
        # Internal model steps finish their own accounting after the parent stops.
        for task in tasks:
            if task.status in ACTIVE and not (task.request_params or {}).get('parent_task_id'):
                try:
                    await cancel_task(task.id)
                except HTTPException as error:
                    latest = await AiTask.get_or_none(id=task.id)
                    if error.status_code != 400 or latest is None or latest.status in ACTIVE:
                        raise
        ids = [task.id for task in tasks]
        uncertain_ids = await AgentOperation.filter(task_id__in=ids, external=True, state='uncertain').values_list('task_id', flat=True)
        await AiTask.filter(id__in=uncertain_ids, status=TaskStatusEnum.cancelled.value).update(
            status=TaskStatusEnum.failed.value, stage='needs_review')
        deleted_at = datetime.now(timezone.utc)
        for task in await AiTask.filter(id__in=ids):
            params = dict(task.request_params or {})
            params['deleted_project'] = {'id': project.id, 'name': project.name, 'deleted_at': deleted_at.isoformat()}
            # Legacy chapter-only tasks must retain their original billing scope.
            params.setdefault('novel_id', project.id)
            await AiTask.filter(id=task.id).update(request_params=params)
        # Keep FK targets for late usage/callbacks; active queries hide this tombstone.
        # Release the title without changing the existing ownership/name index.
        await Novel.filter(id=project.id).using_db(connection).update(
            deleted_at=deleted_at, name=f'deleted:{project.id}:{uuid4().hex}',
            content=None, description=None, story_outline=None, project_setting=None,
            storyboard_setting=None, custom_style_prompt=None, cover=None, updated_at=deleted_at,
        )

    await _release_deleted_project_media(project, original_cover, ids, deleted_at)


async def _release_deleted_project_media(
    project: Novel,
    original_cover: str | None,
    task_ids: list,
    deleted_at: datetime,
) -> None:
    """释放已删除项目的音视频与图片物理文件，同时完整保留计费结算所需的数据库外键行与账务元数据。"""
    from models.asset_variant import AssetVariant
    from models.chapter_export import ChapterExport
    from models.remake_source import RemakeSource
    from models.remake_upload import RemakeUpload
    from models.video import Video
    from models.video_edit import ChapterCanvasSnapshot, ChapterEditDraft
    from services.creative_deletion import (
        _export_is_committed,
        _export_media_refs,
        _video_is_committed,
        composition_paths,
    )
    from services.deleted_media import enqueue_media, strip_media_refs

    import asyncio

    collected: list = [original_cover]
    tasks_q = (
        AiTask.filter(id__in=task_ids).exclude(status__in=ACTIVE).only("id", "response_data")
        if task_ids
        else None
    )
    terminal_tasks, chapter_ids, assets = await asyncio.gather(
        tasks_q if tasks_q is not None else asyncio.sleep(0, result=[]),
        Chapter.filter(novel_id=project.id).values_list("id", flat=True),
        Asset.with_deleted().filter(novel_id=project.id),
    )
    chapter_ids = list(chapter_ids)

    for task in terminal_tasks:
        if not task.response_data:
            continue
        collected.append(task.response_data)
        cleaned_resp, changed = strip_media_refs(task.response_data)
        if changed:
            await AiTask.filter(id=task.id).update(response_data=cleaned_resp)

    for cid in chapter_ids:
        collected.extend(composition_paths(cid, project.team_id))

    if chapter_ids:
        scenes, exports, snapshots, drafts, remake_sources = await asyncio.gather(
            Scene.with_deleted().filter(chapter_id__in=chapter_ids),
            ChapterExport.filter(chapter_id__in=chapter_ids),
            ChapterCanvasSnapshot.filter(chapter_id__in=chapter_ids),
            ChapterEditDraft.filter(chapter_id__in=chapter_ids),
            RemakeSource.filter(chapter_id__in=chapter_ids),
        )
        scene_ids = [scene.id for scene in scenes]
        for scene in scenes:
            collected.extend([scene.metadata, scene.prompt_params])
            next_meta, meta_changed = strip_media_refs(scene.metadata)
            next_params, params_changed = strip_media_refs(scene.prompt_params)
            if meta_changed or params_changed:
                await Scene.with_deleted().filter(id=scene.id).update(
                    metadata=next_meta,
                    prompt_params=next_params,
                    updated_at=deleted_at,
                )

        released_video_ids: list[int] = []
        if scene_ids:
            videos = await Video.filter(scene_id__in=scene_ids)
            for video in videos:
                if _video_is_committed(video):
                    continue
                released_video_ids.append(video.id)
                collected.extend([video.url, video.metadata])
                next_vmeta, _ = strip_media_refs(video.metadata)
                await Video.filter(id=video.id).update(
                    url=None,
                    metadata=next_vmeta if isinstance(next_vmeta, dict) else {},
                    updated_at=deleted_at,
                )

        releasable_exports = [exp for exp in exports if not _export_is_committed(exp)]
        if releasable_exports:
            collected.extend(_export_media_refs(releasable_exports))
            for exp in releasable_exports:
                await ChapterExport.filter(id=exp.id).update(
                    media_ref=None,
                    source_media_ref="",
                    manifest={},
                    updated_at=deleted_at,
                )

        for snapshot in snapshots:
            collected.append(snapshot.layout)
            await ChapterCanvasSnapshot.filter(id=snapshot.id).update(
                layout={}, updated_at=deleted_at
            )

        for draft in drafts:
            collected.append(draft.document)
            await ChapterEditDraft.filter(id=draft.id).update(
                document={}, updated_at=deleted_at
            )

        if remake_sources:
            for rsrc in remake_sources:
                ref = f"/media/{rsrc.object_key.removeprefix('/media/')}" if rsrc.storage_provider == "local" else rsrc.object_key
                collected.extend([ref, rsrc.source_video_manifest])
            await RemakeUpload.filter(
                team_id=project.team_id,
                status="committed",
                object_key__in=[r.object_key for r in remake_sources],
            ).delete()
            await RemakeSource.filter(id__in=[r.id for r in remake_sources]).delete()
    else:
        released_video_ids = []

    asset_ids = [asset.id for asset in assets]
    for asset in assets:
        collected.extend([asset.main_image, asset.angle_image_1, asset.angle_image_2, asset.metadata])
        next_ameta, _ = strip_media_refs(asset.metadata)
        await Asset.with_deleted().filter(id=asset.id).update(
            main_image=None,
            angle_image_1=None,
            angle_image_2=None,
            metadata=next_ameta if isinstance(next_ameta, dict) else {},
            updated_at=deleted_at,
        )

    if asset_ids:
        variants = await AssetVariant.with_deleted().filter(asset_id__in=asset_ids)
        for variant in variants:
            collected.extend([variant.images, variant.metadata])
            next_var_meta, _ = strip_media_refs(variant.metadata)
            await AssetVariant.with_deleted().filter(id=variant.id).update(
                images=[],
                metadata=next_var_meta if isinstance(next_var_meta, dict) else {},
                updated_at=deleted_at,
            )

    await enqueue_media(
        collected,
        project.team_id,
        asset_ids=asset_ids,
        video_ids=released_video_ids,
    )
