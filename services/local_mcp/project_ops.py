"""Write lifecycle operations for binding Web projects, managing settings, scripts, assets and shots."""
from __future__ import annotations

import re
from typing import TYPE_CHECKING

from fastapi import HTTPException

from controllers.asset import asset_controller
from controllers.chapter import chapter_controller
from models.asset import Asset
from models.asset_variant import AssetVariant
from models.audio_reference import AudioReference
from models.chapter import Chapter
from models.novel import Novel
from models.remake_source import RemakeSource
from models.scene import Scene
from models.work_sync import WorkSyncObject, WorkSyncRequest
from prompts.reference import (
    CHARACTER_TURNAROUND,
    GROUP_PORTRAIT,
    PROP_SINGLE_VIEW,
    SCENE_REFERENCE_LAYOUTS,
    detect_scene_reference_layout,
)
from schemas.chapter import ChapterCreate
from schemas.work_package import (
    STABLE_ID_PATTERN,
    BindProject,
    Identity,
    InsertShot,
    PackageAsset,
    ReadEpisode,
    ReadProject,
    RemoveAsset,
    RemoveShot,
    ReorderShots,
    Shot,
    UpsertAsset,
    UpsertEpisode,
    UpdateProject,
)
from services.audio_references import audio_reference_accessible
from services.creation_agent.object_state import write_fields
from services.creation_objects import CreationObjects, project_write
from services.extraction.extractor import validate_asset_design
from services.local_mcp.catalog import (
    infer_asset_kind_and_layout,
    project_settings_payload,
    read_project,
    scoped_accessible_novel,
    scoped_work_mapping_for_novel,
    serialize_project_assets,
)
from services.local_mcp.package import PackageFiles, digest
from services.oss import resolve_media_url
from services.project_config import validate_project_config_for_team

if TYPE_CHECKING:
    from services.local_mcp.sync import WorkSync

_STABLE_ID_RE = re.compile(STABLE_ID_PATTERN)
ASSET_TYPE_BY_KIND = {'person': 1, 'group': 1, 'scene': 2, 'item': 3}


def resolve_asset_reference_layout(asset: PackageAsset) -> str:
    if asset.reference_layout:
        valid = {
            'person': {CHARACTER_TURNAROUND},
            'group': {GROUP_PORTRAIT},
            'scene': set(SCENE_REFERENCE_LAYOUTS),
            'item': {PROP_SINGLE_VIEW},
        }[asset.kind]
        if asset.reference_layout not in valid:
            raise ValueError(f'资产类型 {asset.kind} 不支持参考图版式 {asset.reference_layout}')
        return asset.reference_layout
    if asset.kind == 'group':
        return GROUP_PORTRAIT
    if asset.kind == 'person':
        return CHARACTER_TURNAROUND
    if asset.kind == 'item':
        return PROP_SINGLE_VIEW
    return detect_scene_reference_layout(asset.prompt)


async def ensure_voice_accessible(sync: WorkSync, voice_id: int | None) -> None:
    if voice_id is None:
        return
    ref = await AudioReference.get_or_none(id=voice_id, is_active=True)
    team_id = sync.ctx.team_id if sync.ctx else None
    created_by = sync.ctx.user.id if (sync.ctx and sync.ctx.user) else None
    if ref is None or not await audio_reference_accessible(ref, team_id=team_id, created_by=created_by):
        raise ValueError(f'参考音色 {voice_id} 不存在、未启用或当前团队无权访问')


def _pick_stable_id(preferred: str | None, prefix: str, local_id: int, taken: set[str]) -> str:
    if isinstance(preferred, str) and _STABLE_ID_RE.fullmatch(preferred) and preferred not in taken:
        taken.add(preferred)
        return preferred
    candidate = f'{prefix}-{local_id}'
    index = 2
    while candidate in taken:
        candidate = f'{prefix}-{local_id}-{index}'
        index += 1
    taken.add(candidate)
    return candidate


def _asset_source_from_row(
    asset: Asset,
    stable_id: str,
    variants: list[tuple[AssetVariant, str]],
) -> dict:
    kind, layout = infer_asset_kind_and_layout(asset)
    meta = asset.metadata if isinstance(asset.metadata, dict) else {}
    prompt = (asset.base_traits or '').strip() or asset.canonical_name
    serialized_variants = []
    for var, var_stable in variants:
        vmeta = var.metadata if isinstance(var.metadata, dict) else {}
        serialized_variants.append({
            'id': var_stable,
            'name': var.name,
            'description': var.description or '',
            'prompt': (var.base_traits or '').strip() or var.name,
            'media': [],
            'image_references': [],
            'voice_reference_id': vmeta.get('voice_reference_id'),
        })
    return {
        'id': stable_id,
        'name': asset.canonical_name,
        'kind': kind,
        'reference_layout': layout,
        'description': asset.description or '',
        'prompt': prompt,
        'aliases': list(asset.aliases or []),
        'media': [],
        'image_references': [],
        'voice_reference_id': meta.get('voice_reference_id'),
        'variants': serialized_variants,
    }


def _shot_payload_from_scene(
    scene: Scene,
    shot_id: str,
    default_scene_id: str,
    asset_stable_by_local: dict[int, str],
    variant_stable_by_local: dict[int, str],
    bound_asset_ids: list[int],
) -> dict:
    from services.video.asset_resolver import normalize_selected_variant_ids, variant_selection_ids

    meta = scene.metadata if isinstance(scene.metadata, dict) else {}
    work_pkg = meta.get('work_package') if isinstance(meta.get('work_package'), dict) else {}
    selected = normalize_selected_variant_ids(meta.get('asset_variant_ids'))
    visual = []
    seen_pairs: set[tuple[str, str | None]] = set()
    for local_aid in bound_asset_ids:
        asset_stable = asset_stable_by_local.get(local_aid)
        if not asset_stable:
            continue
        raw_sel = selected.get(local_aid)
        var_ids = variant_selection_ids(raw_sel) if local_aid in selected else [None]
        if not var_ids:
            var_ids = [None]
        for local_vid in var_ids:
            var_stable = variant_stable_by_local.get(local_vid) if local_vid is not None else None
            pair = (asset_stable, var_stable)
            if pair not in seen_pairs:
                seen_pairs.add(pair)
                visual.append({'asset_id': asset_stable, 'variant_id': var_stable})

    voices = []
    for raw_voice in work_pkg.get('voices') or []:
        if isinstance(raw_voice, dict) and raw_voice.get('asset_id') in asset_stable_by_local.values():
            voices.append(raw_voice)

    return {
        'id': shot_id,
        'name': str(work_pkg.get('name') or f'第{scene.sequence}镜')[:100],
        'scene_id': str(work_pkg.get('scene_id') or default_scene_id),
        'description': (scene.description or '').strip() or (scene.prompt or '').strip() or f'第{scene.sequence}镜',
        'duration': scene.duration if scene.duration and scene.duration > 0 else 5.0,
        'prompt': scene.prompt or '',
        'structure': scene.prompt_params if isinstance(scene.prompt_params, dict) else {},
        'drafts': work_pkg.get('drafts') if isinstance(work_pkg.get('drafts'), dict) else {},
        'visual': visual,
        'voices': voices,
        'media': [],
        'source_range': meta.get('source_range'),
    }


async def bind_project(sync: WorkSync, request: BindProject) -> dict:
    from services.local_mcp.sync import SyncConflict

    project = await scoped_accessible_novel(sync, request.novel_id)
    existing_work = await scoped_work_mapping_for_novel(sync, project.id)
    if existing_work is not None:
        if request.work_id and request.work_id != existing_work.stable_id:
            raise SyncConflict(
                'work_already_bound',
                novel_id=project.id,
                existing_work_id=existing_work.stable_id,
                requested_work_id=request.work_id,
                message=f'该项目已绑定 work_id="{existing_work.stable_id}"，请直接使用现有 work_id',
            )
        work_id = existing_work.stable_id
    else:
        work_id = request.work_id or f'novel-{project.id}'

    fingerprint = digest({'tool': 'bind_project', 'novel_id': project.id, 'work_id': work_id})
    async with sync.write_request(work_id, request.request_id), project_write(project.id):
        previous = await sync.replay(request.request_id, fingerprint)
        if previous:
            return previous

        work_key = sync.work_key(work_id)
        work_row = await WorkSyncObject.get_or_none(work_id=work_key, episode_id='', kind='work', stable_id=work_id)
        if work_row is not None and work_row.local_id != project.id:
            raise SyncConflict(
                'work_id_in_use',
                work_id=work_id,
                message='该 work_id 已被当前团队的另一部作品占用，请指定其他 work_id',
            )
        adopted = {'work': 0, 'episodes': 0, 'assets': 0, 'variants': 0, 'shots': 0}
        if work_row is None:
            work_row = await sync.register(
                work_id,
                '',
                'work',
                work_id,
                project.id,
                {'id': work_id, 'name': project.name},
            )
            adopted['work'] = 1

        existing_rows = await WorkSyncObject.filter(work_id=work_key).order_by('id')
        asset_by_local = {r.local_id: r for r in existing_rows if r.kind == 'asset'}
        taken_assets = {r.stable_id for r in existing_rows if r.kind == 'asset'}
        variant_by_local = {r.local_id: r for r in existing_rows if r.kind == 'variant'}
        taken_variants = {r.stable_id for r in existing_rows if r.kind == 'variant'}
        episode_by_local = {r.local_id: r for r in existing_rows if r.kind == 'episode'}
        taken_episodes = {r.stable_id for r in existing_rows if r.kind == 'episode'}
        shots_by_local = {r.local_id: r for r in existing_rows if r.kind == 'shot'}
        taken_shots_by_ep: dict[str, set[str]] = {}
        for r in existing_rows:
            if r.kind == 'shot':
                taken_shots_by_ep.setdefault(r.episode_id, set()).add(r.stable_id)

        all_assets = await Asset.filter(novel_id=project.id).order_by('id')
        all_variants = await AssetVariant.filter(asset__novel_id=project.id, asset__deleted_at__isnull=True).order_by('id')
        variants_by_asset: dict[int, list[AssetVariant]] = {}
        for var in all_variants:
            variants_by_asset.setdefault(var.asset_id, []).append(var)

        asset_stable_by_local = {lid: row.stable_id for lid, row in asset_by_local.items()}
        variant_stable_by_local = {lid: row.stable_id for lid, row in variant_by_local.items()}

        for asset in all_assets:
            if asset.id not in asset_by_local:
                wp = (asset.metadata or {}).get('work_package') if isinstance(asset.metadata, dict) else None
                preferred = wp.get('id') if isinstance(wp, dict) else None
                stable = _pick_stable_id(preferred, 'asset', asset.id, taken_assets)
                asset_stable_by_local[asset.id] = stable
            else:
                stable = asset_by_local[asset.id].stable_id

            new_var_pairs: list[tuple[AssetVariant, str]] = []
            all_var_pairs: list[tuple[AssetVariant, str]] = []
            for var in variants_by_asset.get(asset.id, []):
                if var.id not in variant_by_local:
                    vwp = (var.metadata or {}).get('work_package') if isinstance(var.metadata, dict) else None
                    vpref = vwp.get('id') if isinstance(vwp, dict) else None
                    vstable = _pick_stable_id(vpref, 'variant', var.id, taken_variants)
                    variant_stable_by_local[var.id] = vstable
                    new_var_pairs.append((var, vstable))
                else:
                    vstable = variant_by_local[var.id].stable_id
                all_var_pairs.append((var, vstable))

            if asset.id not in asset_by_local:
                source_payload = _asset_source_from_row(asset, stable, all_var_pairs)
                await sync.register(
                    work_id,
                    '',
                    'asset',
                    stable,
                    asset.id,
                    {'source': source_payload, 'version': await CreationObjects.recovery_version(asset)},
                )
                adopted['assets'] += 1

            for var, vstable in new_var_pairs:
                vmeta = var.metadata if isinstance(var.metadata, dict) else {}
                vsource = {
                    'id': vstable,
                    'name': var.name,
                    'description': var.description or '',
                    'prompt': (var.base_traits or '').strip() or var.name,
                    'media': [],
                    'image_references': [],
                    'voice_reference_id': vmeta.get('voice_reference_id'),
                }
                await sync.register(
                    work_id,
                    '',
                    'variant',
                    vstable,
                    var.id,
                    {
                        'asset_id': stable,
                        'source': vsource,
                        'version': await CreationObjects.recovery_version(var),
                    },
                )
                adopted['variants'] += 1

        chapters = await Chapter.filter(novel_id=project.id).order_by('number', 'id')
        first_chapter = chapters[0] if chapters else None
        for chapter in chapters:
            if chapter.id not in episode_by_local:
                preferred_ep = f'ep-{chapter.number}'
                ep_stable = _pick_stable_id(preferred_ep, 'chapter', chapter.id, taken_episodes)
                default_scene = {'id': f'scene-{chapter.number}', 'name': chapter.name or f'第{chapter.number}集'}
                manifest = {
                    'format_version': 1,
                    'work': {'id': work_id, 'name': project.name},
                    'episode': {'id': ep_stable, 'name': chapter.name or f'第{chapter.number}集'},
                    'number': chapter.number,
                    'aspect_ratio': project.aspect_ratio or '16:9',
                    'style_key': project.style_key,
                    'custom_style_prompt': project.custom_style_prompt,
                    'storyboard_enabled': project.storyboard_enabled,
                    'language': 'zh',
                    'workflow_kind': project.workflow_kind,
                }
                ep_row = await sync.register(
                    work_id,
                    ep_stable,
                    'episode',
                    ep_stable,
                    chapter.id,
                    {'manifest': manifest, 'archive': {}, 'scenes': [default_scene]},
                )
                episode_by_local[chapter.id] = ep_row
                adopted['episodes'] += 1
            else:
                ep_row = episode_by_local[chapter.id]
                ep_stable = ep_row.stable_id

            scenes_catalog = list(ep_row.payload.get('scenes') or [])
            if not scenes_catalog:
                scenes_catalog = [{'id': f'scene-{chapter.number}', 'name': chapter.name or f'第{chapter.number}集'}]
            known_scene_ids = {s['id'] for s in scenes_catalog}
            default_scene_id = scenes_catalog[0]['id']
            ep_taken_shots = taken_shots_by_ep.setdefault(ep_stable, set())
            scenes_updated = False

            for scene in await Scene.filter(chapter_id=chapter.id).order_by('sequence', 'id'):
                if scene.id in shots_by_local:
                    continue
                wp = (scene.metadata or {}).get('work_package') if isinstance(scene.metadata, dict) else None
                preferred_shot = wp.get('id') if isinstance(wp, dict) else None
                shot_stable = _pick_stable_id(preferred_shot, 'shot', scene.id, ep_taken_shots)
                bound_aids = list(await scene.assets.all().values_list('id', flat=True))
                shot_payload = _shot_payload_from_scene(
                    scene,
                    shot_stable,
                    default_scene_id,
                    asset_stable_by_local,
                    variant_stable_by_local,
                    bound_aids,
                )
                if shot_payload['scene_id'] not in known_scene_ids:
                    scenes_catalog.append({'id': shot_payload['scene_id'], 'name': shot_payload['scene_id']})
                    known_scene_ids.add(shot_payload['scene_id'])
                    scenes_updated = True
                await sync.register(work_id, ep_stable, 'shot', shot_stable, scene.id, shot_payload)
                adopted['shots'] += 1

            if scenes_updated or not ep_row.payload.get('scenes'):
                ep_row.payload = {**ep_row.payload, 'scenes': scenes_catalog}
                await ep_row.save(update_fields=['payload'])

        summary = await read_project(
            sync,
            ReadProject(
                work_id=work_id,
                include_assets=True,
                include_story_memory=False,
                include_production=False,
            ),
        )
        loc = (
            sync.location(project.id, first_chapter.id, first_chapter.number)
            if first_chapter
            else {
                'novel_id': project.id,
                'chapter_id': 0,
                'episode_number': 0,
                'path': f'/#/create/short-drama/storyboard/{project.id}',
                'url': f'{sync.app_url}/#/create/short-drama/storyboard/{project.id}',
            }
        )
        receipt = {
            **summary,
            'work_id': work_id,
            'novel_id': project.id,
            'chapter_id': first_chapter.id if first_chapter else 0,
            'location': loc,
            'adopted': adopted,
            'request_id': request.request_id,
        }
        await WorkSyncRequest.create(
            request_id=sync.request_key(request.request_id),
            payload_hash=fingerprint,
            receipt=receipt,
        )
        return receipt


async def update_project(sync: WorkSync, request: UpdateProject) -> dict:
    from services.local_mcp.sync import SyncConflict

    project = await sync.project(request.work_id)
    fingerprint = digest({'tool': 'update_project', **request.model_dump()})
    async with sync.write_request(request.work_id, request.request_id), project_write(project.id):
        previous = await sync.replay(request.request_id, fingerprint)
        if previous:
            return previous

        objects = CreationObjects(project.id)
        await objects.ensure_idle('project', project)
        project = await Novel.get(id=project.id)
        current = await objects.recovery_version(project)
        if current != request.base_version:
            raise SyncConflict(
                'version_conflict',
                work_id=request.work_id,
                base_version=request.base_version,
                current_version=current,
                message='项目设置已被修改，请先调用 read_project 读取最新版本确认后再更新',
            )

        raw = request.changes.model_dump(exclude_unset=True)
        if 'narrator_voice_id' in raw:
            voice_id = raw.pop('narrator_voice_id')
            await ensure_voice_accessible(sync, voice_id)
            raw['narrator_audio_reference_id'] = voice_id

        config_keys = {'aspect_ratio', 'resolution', 'style_key', 'custom_style_prompt'}
        config_part = {k: raw[k] for k in config_keys if k in raw}
        if config_part:
            try:
                normalized_cfg = await validate_project_config_for_team(
                    config_part,
                    current=project,
                    team_id=sync.ctx.team_id if sync.ctx else None,
                )
            except HTTPException as error:
                raise ValueError(str(error.detail)) from error
            raw.update(normalized_cfg)

        update_fields = []
        for field_name, value in raw.items():
            setattr(project, field_name, value)
            update_fields.append(field_name)
        if update_fields:
            await project.save(update_fields=update_fields)
            await project.refresh_from_db()

        if 'name' in raw:
            work_row = await sync.mapping(request.work_id, '', 'work', request.work_id)
            work_row.payload = {**work_row.payload, 'name': project.name}
            await work_row.save(update_fields=['payload'])

        first_chapter = await Chapter.filter(novel_id=project.id).order_by('number', 'id').first()
        loc = (
            sync.location(project.id, first_chapter.id, first_chapter.number)
            if first_chapter
            else {
                'novel_id': project.id,
                'chapter_id': 0,
                'episode_number': 0,
                'path': f'/#/create/short-drama/storyboard/{project.id}',
                'url': f'{sync.app_url}/#/create/short-drama/storyboard/{project.id}',
            }
        )
        receipt = {
            'status': 'ok',
            'work_id': request.work_id,
            'novel_id': project.id,
            'chapter_id': first_chapter.id if first_chapter else 0,
            'name': project.name,
            'description': project.description or '',
            'version': await objects.recovery_version(project),
            'project_settings': project_settings_payload(project),
            'location': loc,
            'request_id': request.request_id,
        }
        await WorkSyncRequest.create(
            request_id=sync.request_key(request.request_id),
            payload_hash=fingerprint,
            receipt=receipt,
        )
        return receipt


async def upsert_episode(sync: WorkSync, request: UpsertEpisode) -> dict:
    from services.local_mcp.sync import SyncConflict

    files = PackageFiles(request.directory, sync.allowed_root) if request.directory else None
    project = await sync.project(request.work_id)
    fingerprint = digest({'tool': 'upsert_episode', **request.model_dump(exclude={'directory'})})
    async with sync.write_request(request.work_id, request.request_id), project_write(project.id):
        previous = await sync.replay(request.request_id, fingerprint)
        if previous:
            if files:
                files.receipt(previous)
            return previous

        objects = CreationObjects(project.id)
        work_key = sync.work_key(request.work_id)
        episode_row = await WorkSyncObject.get_or_none(
            work_id=work_key,
            episode_id=request.episode_id,
            kind='episode',
            stable_id=request.episode_id,
        )

        if episode_row is None:
            if request.base_version is not None:
                raise ValueError('目标分集尚未创建；新建分集时请省略 base_version')
            if project.workflow_kind == 'remake':
                raise ValueError('重制作品新建分集需要来源视频与拆解镜头，请使用 import_episode')
            if request.number is None or not request.name:
                raise ValueError('新建分集必须提供 number（集号）与 name（集名）')
            if await Chapter.filter(novel_id=project.id, number=request.number).exists():
                raise SyncConflict('episode_number_exists', number=request.number)
            chapter = await chapter_controller.create(
                ChapterCreate(
                    novel_id=project.id,
                    number=request.number,
                    name=request.name,
                    screenplay=request.screenplay or '',
                    content=request.source_text or '',
                )
            )
            scenes_payload = [
                s.model_dump()
                for s in (request.scenes or [Identity(id=f'scene-{request.number}', name=request.name)])
            ]
            manifest = {
                'format_version': 1,
                'work': {'id': request.work_id, 'name': project.name},
                'episode': {'id': request.episode_id, 'name': request.name},
                'number': request.number,
                'aspect_ratio': project.aspect_ratio or '16:9',
                'style_key': project.style_key,
                'custom_style_prompt': project.custom_style_prompt,
                'storyboard_enabled': project.storyboard_enabled,
                'language': 'zh',
                'workflow_kind': project.workflow_kind,
            }
            await sync.register(
                request.work_id,
                request.episode_id,
                'episode',
                request.episode_id,
                chapter.id,
                {'manifest': manifest, 'archive': {}, 'scenes': scenes_payload},
            )
        else:
            if request.base_version is None:
                raise ValueError('更新已有分集必须提供 base_version')
            chapter = await objects.chapter(episode_row.local_id)
            await objects.ensure_idle('chapter', chapter)
            current = await objects.recovery_version(chapter)
            if current != request.base_version:
                raise SyncConflict(
                    'version_conflict',
                    episode_id=request.episode_id,
                    base_version=request.base_version,
                    current_version=current,
                    message='本集内容已被修改，请先调用 read_episode(include_script=True) 读取最新版本确认合并',
                )
            update_fields: list[str] = []
            if request.number is not None and request.number != chapter.number:
                if await Chapter.filter(novel_id=project.id, number=request.number).exclude(id=chapter.id).exists():
                    raise SyncConflict('episode_number_exists', number=request.number)
                chapter.number = request.number
                update_fields.append('number')
            if request.name is not None and request.name != chapter.name:
                chapter.name = request.name
                update_fields.append('name')
            if 'screenplay' in request.model_fields_set and request.screenplay is not None:
                chapter.screenplay = request.screenplay
                update_fields.append('screenplay')
            if 'source_text' in request.model_fields_set and request.source_text is not None:
                chapter.content = request.source_text
                update_fields.append('content')
            if update_fields:
                await chapter.save(update_fields=update_fields)
                await chapter.refresh_from_db()

            payload = dict(episode_row.payload)
            if request.scenes is not None:
                new_scene_ids = {s.id for s in request.scenes}
                if len(new_scene_ids) != len(request.scenes):
                    raise ValueError('scenes 中存在重复的场 ID')
                for shot_row in await WorkSyncObject.filter(
                    work_id=work_key,
                    episode_id=request.episode_id,
                    kind='shot',
                ):
                    if await Scene.filter(id=shot_row.local_id, chapter_id=chapter.id).exists():
                        used_scene_id = (shot_row.payload or {}).get('scene_id')
                        if used_scene_id and used_scene_id not in new_scene_ids:
                            raise ValueError(f'场 ID {used_scene_id} 仍被本集镜头引用，不能移除')
                payload['scenes'] = [s.model_dump() for s in request.scenes]
            manifest = dict(payload.get('manifest') or {})
            if request.name is not None:
                manifest['episode'] = {'id': request.episode_id, 'name': chapter.name}
            if request.number is not None:
                manifest['number'] = chapter.number
            payload['manifest'] = manifest
            episode_row.payload = payload
            await episode_row.save(update_fields=['payload'])

        receipt = await sync.read_episode(
            ReadEpisode(work_id=request.work_id, episode_id=request.episode_id, include_script=True)
        )
        receipt['request_id'] = request.request_id
        await WorkSyncRequest.create(
            request_id=sync.request_key(request.request_id),
            payload_hash=fingerprint,
            receipt=receipt,
        )
    if files:
        files.receipt(receipt)
    return receipt


async def _validate_project_asset_dag(
    sync: WorkSync,
    work_id: str,
    incoming: PackageAsset,
) -> None:
    work_key = sync.work_key(work_id)
    nodes: dict[tuple[str, str | None], list[tuple[str, str | None]]] = {}

    asset_rows = await WorkSyncObject.filter(work_id=work_key, kind='asset')
    for row in asset_rows:
        if row.stable_id == incoming.id:
            continue
        if not await Asset.filter(id=row.local_id).exists():
            continue
        src = (row.payload or {}).get('source') or {}
        refs = [
            (r['asset_id'], r.get('variant_id'))
            for r in (src.get('image_references') or [])
            if isinstance(r, dict) and r.get('asset_id')
        ]
        nodes[(row.stable_id, None)] = refs

    variant_rows = await WorkSyncObject.filter(work_id=work_key, kind='variant')
    for vrow in variant_rows:
        parent_id = (vrow.payload or {}).get('asset_id')
        if not parent_id or parent_id == incoming.id:
            continue
        if not await AssetVariant.filter(id=vrow.local_id).exists():
            continue
        vsrc = (vrow.payload or {}).get('source') or {}
        vrefs = [(parent_id, None)] + [
            (r['asset_id'], r.get('variant_id'))
            for r in (vsrc.get('image_references') or [])
            if isinstance(r, dict) and r.get('asset_id')
        ]
        nodes[(parent_id, vrow.stable_id)] = vrefs

    # Include existing variants of `incoming` that aren't overwritten in `incoming.variants`
    incoming_var_ids = {v.id for v in incoming.variants}
    for vrow in variant_rows:
        parent_id = (vrow.payload or {}).get('asset_id')
        if parent_id == incoming.id and vrow.stable_id not in incoming_var_ids:
            if await AssetVariant.filter(id=vrow.local_id).exists():
                vsrc = (vrow.payload or {}).get('source') or {}
                vrefs = [(incoming.id, None)] + [
                    (r['asset_id'], r.get('variant_id'))
                    for r in (vsrc.get('image_references') or [])
                    if isinstance(r, dict) and r.get('asset_id')
                ]
                nodes[(incoming.id, vrow.stable_id)] = vrefs

    nodes[(incoming.id, None)] = [(r.asset_id, r.variant_id) for r in incoming.image_references]
    for var in incoming.variants:
        if var.id in {k[1] for k in nodes if k[0] != incoming.id and k[1] is not None}:
            raise ValueError(f'形态稳定 ID {var.id} 已被其他资产使用')
        nodes[(incoming.id, var.id)] = [(incoming.id, None)] + [
            (r.asset_id, r.variant_id) for r in var.image_references
        ]

    visiting: set[tuple[str, str | None]] = set()
    visited: set[tuple[str, str | None]] = set()

    def visit(key: tuple[str, str | None]) -> None:
        if key not in nodes:
            raise ValueError('生图引用的资产或形态未登记')
        if key in visiting:
            raise ValueError('参考图片依赖不能形成循环')
        if key in visited:
            return
        visiting.add(key)
        for dep in nodes[key]:
            visit(dep)
        visiting.remove(key)
        visited.add(key)

    for node_key in list(nodes):
        visit(node_key)


async def _rewrite_project_scene_mentions(
    objects: CreationObjects,
    novel_id: int,
    old_token: str,
    new_token: str,
    *,
    variant: str | None = None,
) -> None:
    for scene in await Scene.filter(chapter__novel_id=novel_id):
        rewritten = CreationObjects.rename_reference_values(
            {
                'prompt': scene.prompt,
                'prompt_params': scene.prompt_params,
                'description': scene.description,
            },
            old_token,
            new_token,
            variant=variant,
        )
        meta = scene.metadata if isinstance(scene.metadata, dict) else {}
        wp = meta.get('work_package')
        if isinstance(wp, dict):
            wp_rewritten = CreationObjects.rename_reference_values(
                {
                    'prompt': wp.get('prompt'),
                    'description': wp.get('description'),
                    'prompt_params': wp.get('drafts'),
                },
                old_token,
                new_token,
                variant=variant,
            )
            if wp_rewritten:
                updated_wp = dict(wp)
                if 'prompt' in wp_rewritten:
                    updated_wp['prompt'] = wp_rewritten['prompt']
                if 'description' in wp_rewritten:
                    updated_wp['description'] = wp_rewritten['description']
                if 'prompt_params' in wp_rewritten:
                    updated_wp['drafts'] = wp_rewritten['prompt_params']
                rewritten['metadata'] = {**meta, 'work_package': updated_wp}
        if rewritten:
            await write_fields(objects, scene, rewritten)


async def upsert_asset(sync: WorkSync, request: UpsertAsset) -> dict:
    from services.local_mcp.sync import SyncConflict

    asset = request.asset
    if len([v.id for v in asset.variants]) != len({v.id for v in asset.variants}):
        raise ValueError('形态稳定 ID 重复')
    for obj in [asset, *asset.variants]:
        validate_asset_design(obj.prompt)
        await ensure_voice_accessible(sync, obj.voice_reference_id)

    needs_media = bool(asset.media or any(v.media for v in asset.variants))
    if needs_media and not request.directory:
        raise ValueError('资产或形态包含本地媒体文件时，必须提供授权目录 directory')
    files = PackageFiles(request.directory, sync.allowed_root) if request.directory else None
    if files:
        for obj in [asset, *asset.variants]:
            files.media_items(obj.media)

    project = await sync.project(request.work_id)
    layout = resolve_asset_reference_layout(asset)
    async with sync.write_request(request.work_id, request.request_id), project_write(project.id):
        fingerprint = digest({
            'tool': 'upsert_asset',
            **request.model_dump(exclude={'directory'}),
            'media_bytes': {k: digest(v.hex()) for k, v in (files.files.items() if files else ())},
        })
        previous = await sync.replay(request.request_id, fingerprint)
        if previous:
            if files:
                files.receipt(previous)
            return previous

        await _validate_project_asset_dag(sync, request.work_id, asset)
        urls = (
            await files.archive_storage(
                sync.archive_root,
                team_id=sync.ctx.team_id if sync.ctx else None,
            )
            if files and needs_media
            else {}
        )
        objects = CreationObjects(project.id)
        work_key = sync.work_key(request.work_id)
        existing = await WorkSyncObject.get_or_none(
            work_id=work_key,
            episode_id='',
            kind='asset',
            stable_id=asset.id,
        )
        target_type = ASSET_TYPE_BY_KIND[asset.kind]
        payload = asset.model_dump()

        if existing is None:
            if request.base_version is not None:
                raise ValueError('目标资产尚未创建；新建资产时请省略 base_version')
            images = {m.role: urls[m.path] for m in asset.media}
            meta = {
                'reference_layout': layout,
                'work_package': payload,
                'imported_media': [
                    {**m.model_dump(), 'url': resolve_media_url(urls[m.path]) or urls[m.path]}
                    for m in asset.media
                ],
            }
            if asset.voice_reference_id is not None:
                meta['voice_reference_id'] = asset.voice_reference_id
            target = await objects.create_setting({
                'canonical_name': asset.name,
                'asset_type': target_type,
                'description': asset.description,
                'base_traits': asset.prompt,
                'aliases': asset.aliases,
                'main_image': images.get('main'),
                'angle_image_1': images.get('angle_1'),
                'angle_image_2': images.get('angle_2'),
                'metadata': meta,
            })
            existing = await sync.register(
                request.work_id,
                '',
                'asset',
                asset.id,
                target.id,
                {'source': payload, 'version': await objects.recovery_version(target)},
            )
        else:
            if request.base_version is None:
                raise ValueError('更新已有资产必须提供 base_version')
            target = await objects.get('asset', existing.local_id)
            await objects.ensure_idle('asset', target)
            current = await objects.recovery_version(target)
            if current != request.base_version:
                raise SyncConflict(
                    'version_conflict',
                    asset_id=asset.id,
                    base_version=request.base_version,
                    current_version=current,
                    message='该资产已在猫影中修改，请先读取最新版本确认合并',
                )
            if target.asset_type != target_type:
                raise ValueError('不支持跨资产大类（人物/场景/道具）修改已有资产类型')
            old_name = target.canonical_name
            if old_name != asset.name:
                collision = await Asset.with_deleted().filter(
                    novel_id=project.id,
                    asset_type=target_type,
                    canonical_name=asset.name,
                ).exclude(id=target.id).first()
                if collision is not None:
                    from services.creation_objects import CreationNameConflict
                    raise CreationNameConflict('asset', collision)

            meta = dict(target.metadata or {})
            meta['reference_layout'] = layout
            meta['work_package'] = payload
            if asset.voice_reference_id is not None:
                meta['voice_reference_id'] = asset.voice_reference_id
            elif 'voice_reference_id' in asset.model_fields_set:
                meta.pop('voice_reference_id', None)

            update_values: dict = {
                'canonical_name': asset.name,
                'description': asset.description,
                'base_traits': asset.prompt,
                'aliases': asset.aliases,
            }
            if asset.media:
                images = {m.role: urls[m.path] for m in asset.media}
                update_values['main_image'] = images.get('main')
                update_values['angle_image_1'] = images.get('angle_1')
                update_values['angle_image_2'] = images.get('angle_2')
                meta['imported_media'] = [
                    {**m.model_dump(), 'url': resolve_media_url(urls[m.path]) or urls[m.path]}
                    for m in asset.media
                ]
            elif files is not None and 'media' in asset.model_fields_set:
                update_values['main_image'] = None
                update_values['angle_image_1'] = None
                update_values['angle_image_2'] = None
                meta['imported_media'] = []
            update_values['metadata'] = meta
            await write_fields(objects, target, update_values)
            if old_name != asset.name:
                await _rewrite_project_scene_mentions(objects, project.id, old_name, asset.name)

        # Upsert variants
        variant_targets: list[tuple[object, AssetVariant]] = []
        for variant in asset.variants:
            vrow = await WorkSyncObject.get_or_none(
                work_id=work_key,
                episode_id='',
                kind='variant',
                stable_id=variant.id,
            )
            if vrow is None:
                vmeta: dict = {'work_package': variant.model_dump()}
                if variant.voice_reference_id is not None:
                    vmeta['voice_reference_id'] = variant.voice_reference_id
                vobj = await objects.create_variant(
                    target.id,
                    {
                        'name': variant.name,
                        'description': variant.description,
                        'base_traits': variant.prompt,
                        'images': [urls[m.path] for m in variant.media],
                        'metadata': vmeta,
                    },
                )
                await sync.register(
                    request.work_id,
                    '',
                    'variant',
                    variant.id,
                    vobj.id,
                    {
                        'asset_id': asset.id,
                        'source': variant.model_dump(),
                        'version': await objects.recovery_version(vobj),
                    },
                )
            else:
                if (vrow.payload or {}).get('asset_id') != asset.id:
                    raise ValueError(f'形态 {variant.id} 不属于资产 {asset.id}')
                vobj = await objects.get('variant', vrow.local_id)
                await objects.ensure_idle('variant', vobj)
                old_vname = vobj.name
                if old_vname != variant.name:
                    vcollision = await AssetVariant.with_deleted().filter(
                        asset_id=target.id,
                        name=variant.name,
                    ).exclude(id=vobj.id).first()
                    if vcollision is not None:
                        from services.creation_objects import CreationNameConflict
                        raise CreationNameConflict('variant', vcollision)
                vmeta = dict(vobj.metadata or {})
                vmeta['work_package'] = variant.model_dump()
                if variant.voice_reference_id is not None:
                    vmeta['voice_reference_id'] = variant.voice_reference_id
                elif 'voice_reference_id' in variant.model_fields_set:
                    vmeta.pop('voice_reference_id', None)
                v_updates: dict = {
                    'name': variant.name,
                    'description': variant.description,
                    'base_traits': variant.prompt,
                    'metadata': vmeta,
                }
                if variant.media:
                    v_updates['images'] = [urls[m.path] for m in variant.media]
                elif files is not None and 'media' in variant.model_fields_set:
                    v_updates['images'] = []
                await write_fields(objects, vobj, v_updates)
                if old_vname != variant.name:
                    await _rewrite_project_scene_mentions(
                        objects,
                        project.id,
                        f'{asset.name}#{old_vname}',
                        f'{asset.name}#{variant.name}',
                        variant=variant.name,
                    )
                vrow.payload = {
                    **vrow.payload,
                    'source': variant.model_dump(),
                    'version': await objects.recovery_version(vobj),
                }
                await vrow.save(update_fields=['payload'])
            variant_targets.append((variant, vobj))

        # Resolve image_references -> generation_reference_assets
        for kind_name, definition, obj_target in [('asset', asset, target), *(('variant', v, vo) for v, vo in variant_targets)]:
            resolved_refs = []
            for ref in definition.image_references:
                src_asset = await sync.mapping(request.work_id, '', 'asset', ref.asset_id)
                src_var = await sync.mapping(request.work_id, '', 'variant', ref.variant_id) if ref.variant_id else None
                resolved_refs.append({
                    'asset_id': src_asset.local_id,
                    'variant_id': src_var.local_id if src_var else None,
                })
            cur_meta = dict(obj_target.metadata or {})
            if resolved_refs:
                cur_meta['generation_reference_assets'] = resolved_refs
            else:
                cur_meta.pop('generation_reference_assets', None)
            await write_fields(objects, obj_target, {'metadata': cur_meta})
            mrow = await sync.mapping(request.work_id, '', kind_name, definition.id)
            mrow.payload = {
                **mrow.payload,
                'source': definition.model_dump(),
                'version': await objects.recovery_version(obj_target),
            }
            await mrow.save(update_fields=['payload'])

        all_serialized = await serialize_project_assets(sync, project.id, request.work_id)
        saved_asset = next((item for item in all_serialized if item['asset_id'] == asset.id), None)
        first_chapter = await Chapter.filter(novel_id=project.id).order_by('number', 'id').first()
        loc = (
            sync.location(project.id, first_chapter.id, first_chapter.number)
            if first_chapter
            else {
                'novel_id': project.id,
                'chapter_id': 0,
                'episode_number': 0,
                'path': f'/#/create/short-drama/storyboard/{project.id}',
                'url': f'{sync.app_url}/#/create/short-drama/storyboard/{project.id}',
            }
        )
        receipt = {
            'status': 'ok',
            'work_id': request.work_id,
            'novel_id': project.id,
            'chapter_id': first_chapter.id if first_chapter else 0,
            'location': loc,
            'asset': saved_asset,
            'archive': {k: resolve_media_url(v) or v for k, v in urls.items()},
            'request_id': request.request_id,
        }
        await WorkSyncRequest.create(
            request_id=sync.request_key(request.request_id),
            payload_hash=fingerprint,
            receipt=receipt,
        )
    if files:
        files.receipt(receipt)
    return receipt


async def remove_asset(sync: WorkSync, request: RemoveAsset) -> dict:
    from services.local_mcp.sync import SyncConflict

    project = await sync.project(request.work_id)
    fingerprint = digest({'tool': 'remove_asset', **request.model_dump()})
    async with sync.write_request(request.work_id, request.request_id), project_write(project.id):
        previous = await sync.replay(request.request_id, fingerprint)
        if previous:
            return previous

        objects = CreationObjects(project.id)
        if request.variant_id:
            row = await sync.mapping(request.work_id, '', 'variant', request.variant_id)
            if (row.payload or {}).get('asset_id') != request.asset_id:
                raise ValueError('形态不属于指定资产')
            target = await objects.get('variant', row.local_id)
            current = await objects.recovery_version(target)
            if current != request.base_version:
                raise SyncConflict(
                    'version_conflict',
                    asset_id=request.asset_id,
                    variant_id=request.variant_id,
                    base_version=request.base_version,
                    current_version=current,
                    message='该形态已在猫影中修改，请先读取最新版本确认后再移除',
                )
            snapshot = await objects.archive('variant', target.id)
            await row.delete()
        else:
            row = await sync.mapping(request.work_id, '', 'asset', request.asset_id)
            target = await objects.get('asset', row.local_id)
            current = await objects.recovery_version(target)
            if current != request.base_version:
                raise SyncConflict(
                    'version_conflict',
                    asset_id=request.asset_id,
                    base_version=request.base_version,
                    current_version=current,
                    message='该资产已在猫影中修改，请先读取最新版本确认后再移除',
                )
            snapshot = await objects.archive('asset', target.id)
            work_key = sync.work_key(request.work_id)
            for vrow in await WorkSyncObject.filter(work_id=work_key, episode_id='', kind='variant'):
                if (vrow.payload or {}).get('asset_id') == request.asset_id:
                    await vrow.delete()
            await row.delete()

        first_chapter = await Chapter.filter(novel_id=project.id).order_by('number', 'id').first()
        loc = (
            sync.location(project.id, first_chapter.id, first_chapter.number)
            if first_chapter
            else {
                'novel_id': project.id,
                'chapter_id': 0,
                'episode_number': 0,
                'path': f'/#/create/short-drama/storyboard/{project.id}',
                'url': f'{sync.app_url}/#/create/short-drama/storyboard/{project.id}',
            }
        )
        receipt = {
            'status': 'ok',
            'work_id': request.work_id,
            'novel_id': project.id,
            'chapter_id': first_chapter.id if first_chapter else 0,
            'location': loc,
            'removed': {
                'asset_id': request.asset_id,
                'variant_id': request.variant_id,
                'deleted_at': snapshot['deleted_at'],
            },
            'request_id': request.request_id,
        }
        await WorkSyncRequest.create(
            request_id=sync.request_key(request.request_id),
            payload_hash=fingerprint,
            receipt=receipt,
        )
        return receipt


async def insert_shot(sync: WorkSync, request: InsertShot) -> dict:
    from services.local_mcp.sync import SyncConflict

    if request.shot.media and not request.directory:
        raise ValueError('新镜头包含本地媒体文件时，必须提供授权目录 directory')
    files = PackageFiles(request.directory, sync.allowed_root) if request.directory else None
    if files and request.shot.media:
        files.media(request.shot)

    project = await sync.project(request.work_id)
    async with sync.write_request(request.work_id, request.request_id), project_write(project.id):
        fingerprint = digest({
            'tool': 'insert_shot',
            **request.model_dump(exclude={'directory'}),
            'media_bytes': {k: digest(v.hex()) for k, v in (files.files.items() if files else ())},
        })
        previous = await sync.replay(request.request_id, fingerprint)
        if previous:
            if files:
                files.receipt(previous)
            return previous

        work_key = sync.work_key(request.work_id)
        episode = await sync.mapping(request.work_id, request.episode_id, 'episode', request.episode_id)
        objects = CreationObjects(project.id)
        chapter = await objects.chapter(episode.local_id)
        await objects.ensure_idle('chapter', chapter)

        if await WorkSyncObject.filter(
            work_id=work_key,
            episode_id=request.episode_id,
            kind='shot',
            stable_id=request.shot.id,
        ).exists():
            raise SyncConflict('shot_exists', shot_id=request.shot.id, message='该镜头稳定 ID 已存在于本集')

        if request.at_start:
            after_id: int | None = 0
        elif request.after_shot_id is not None:
            after_row = await sync.mapping(request.work_id, request.episode_id, 'shot', request.after_shot_id)
            after_scene = await objects.get('scene', after_row.local_id)
            if after_scene.chapter_id != chapter.id:
                raise ValueError('定位镜头不在当前分集')
            after_id = after_scene.id
        else:
            after_id = None

        scenes_catalog = list(episode.payload.get('scenes') or [])
        known_scene_ids = {s['id'] for s in scenes_catalog}
        if request.scene is not None and request.scene.id not in known_scene_ids:
            scenes_catalog.append(request.scene.model_dump())
            known_scene_ids.add(request.scene.id)
            episode.payload = {**episode.payload, 'scenes': scenes_catalog}
            await episode.save(update_fields=['payload'])
        if request.shot.scene_id not in known_scene_ids:
            raise ValueError('未登记的场 ID；可通过 scene 参数一同登记新场次')

        urls = (
            await files.archive_storage(
                sync.archive_root,
                team_id=sync.ctx.team_id if sync.ctx else None,
            )
            if files and request.shot.media
            else {}
        )
        language = (episode.payload.get('manifest') or {}).get('language', 'zh')
        target = await sync.persist_shot(
            objects,
            chapter.id,
            request.work_id,
            request.episode_id,
            request.shot,
            urls,
            after_id=after_id,
            language=language,
        )
        await sync.register(
            request.work_id,
            request.episode_id,
            'shot',
            request.shot.id,
            target.id,
            request.shot.model_dump(),
        )
        # Ensure referenced visual/voice assets are marked used in this chapter
        used_asset_stables = dict.fromkeys(
            [ref.asset_id for ref in request.shot.visual]
            + [v.asset_id for v in request.shot.voices]
        )
        source = await RemakeSource.get_or_none(chapter_id=chapter.id, novel_id=project.id)
        for asset_stable in used_asset_stables:
            amap = await sync.mapping(request.work_id, '', 'asset', asset_stable)
            linked = await asset_controller.reuse_in_chapter(amap.local_id, chapter.id)
            if source:
                meta = linked.metadata or {}
                source_ids = sorted(set(meta.get('remake_source_ids', [])) | {source.id})
                await write_fields(objects, linked, {'metadata': {
                    **meta,
                    'analysis_source': 'work_package',
                    'remake_source_id': meta.get('remake_source_id', source.id),
                    'remake_source_ids': source_ids,
                }})
            amap.payload = {**amap.payload, 'version': await objects.recovery_version(linked)}
            await amap.save(update_fields=['payload'])

        if urls:
            merged_archive = {**(episode.payload.get('archive') or {}), **urls}
            episode.payload = {**episode.payload, 'archive': merged_archive}
            await episode.save(update_fields=['payload'])

        receipt = await sync.read_episode(ReadEpisode(work_id=request.work_id, episode_id=request.episode_id))
        receipt['request_id'] = request.request_id
        await WorkSyncRequest.create(
            request_id=sync.request_key(request.request_id),
            payload_hash=fingerprint,
            receipt=receipt,
        )
    if files:
        files.receipt(receipt)
    return receipt


async def remove_shot(sync: WorkSync, request: RemoveShot) -> dict:
    from services.local_mcp.sync import SyncConflict

    project = await sync.project(request.work_id)
    fingerprint = digest({'tool': 'remove_shot', **request.model_dump()})
    async with sync.write_request(request.work_id, request.request_id), project_write(project.id):
        previous = await sync.replay(request.request_id, fingerprint)
        if previous:
            return previous

        episode = await sync.mapping(request.work_id, request.episode_id, 'episode', request.episode_id)
        row = await sync.mapping(request.work_id, request.episode_id, 'shot', request.shot_id)
        objects = CreationObjects(project.id)
        target = await objects.get('scene', row.local_id)
        if target.chapter_id != episode.local_id:
            raise ValueError('镜头已移到其他集')
        current = await objects.recovery_version(target)
        if current != request.base_version:
            raise SyncConflict(
                'version_conflict',
                shot_id=request.shot_id,
                base_version=request.base_version,
                current_version=current,
                message='该镜头已在猫影中修改，请先读取最新版本确认后再移除',
            )
        await objects.archive('scene', target.id)
        await row.delete()

        receipt = await sync.read_episode(ReadEpisode(work_id=request.work_id, episode_id=request.episode_id))
        receipt['request_id'] = request.request_id
        await WorkSyncRequest.create(
            request_id=sync.request_key(request.request_id),
            payload_hash=fingerprint,
            receipt=receipt,
        )
        return receipt


async def reorder_shots(sync: WorkSync, request: ReorderShots) -> dict:
    project = await sync.project(request.work_id)
    fingerprint = digest({'tool': 'reorder_shots', **request.model_dump()})
    async with sync.write_request(request.work_id, request.request_id), project_write(project.id):
        previous = await sync.replay(request.request_id, fingerprint)
        if previous:
            return previous

        episode = await sync.mapping(request.work_id, request.episode_id, 'episode', request.episode_id)
        objects = CreationObjects(project.id)
        chapter = await objects.chapter(episode.local_id)
        await objects.ensure_idle('chapter', chapter)

        all_scenes = await Scene.filter(chapter_id=chapter.id).order_by('sequence', 'id')
        scene_by_id = {s.id: s for s in all_scenes}
        shot_rows = await WorkSyncObject.filter(
            work_id=sync.work_key(request.work_id),
            episode_id=request.episode_id,
            kind='shot',
        )
        active_by_stable: dict[str, Scene] = {}
        for row in shot_rows:
            if row.local_id in scene_by_id:
                active_by_stable[row.stable_id] = scene_by_id[row.local_id]

        if len(active_by_stable) != len(all_scenes):
            raise ValueError('本集包含尚未绑定的工作台新建镜头，请先调用 bind_project 同步后再调整顺序')
        if set(request.shot_ids) != set(active_by_stable):
            raise ValueError('shot_ids 必须与本集当前全部有效镜头 ID 集合完全一致')

        ordered = [active_by_stable[sid] for sid in request.shot_ids]
        await CreationObjects._resequence(ordered)

        receipt = await sync.read_episode(ReadEpisode(work_id=request.work_id, episode_id=request.episode_id))
        receipt['request_id'] = request.request_id
        await WorkSyncRequest.create(
            request_id=sync.request_key(request.request_id),
            payload_hash=fingerprint,
            receipt=receipt,
        )
        return receipt
