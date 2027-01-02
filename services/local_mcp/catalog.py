"""Read-only project discovery, rich projections, voice library and creation standards for MCP."""
from __future__ import annotations

import json
from typing import TYPE_CHECKING

from fastapi import HTTPException
from tortoise.expressions import Q

from auth.deps import ensure_novel_access
from config import settings
from models.ai_task import AiTask
from models.asset import Asset
from models.asset_variant import AssetVariant
from models.audio_reference import AudioReference
from models.chapter import Chapter
from models.chapter_export import ChapterExport
from models.finished_episode import FinishedEpisodePublication
from models.novel import Novel
from models.remake_source import RemakeSource
from models.scene import Scene
from models.video import Video
from models.work_sync import WorkSyncObject
from prompts.reference import (
    CHARACTER_TURNAROUND,
    GROUP_PORTRAIT,
    PROP_SINGLE_VIEW,
    SCENE_FOUR_VIEW,
    SCENE_REFERENCE_LAYOUTS,
)
from prompts.skill_pack import read_skill
from schemas.work_package import (
    ListProjects,
    ListVoices,
    ReadCreationStandards,
    ReadProject,
)
from services.audio_references import audio_reference_scope_query
from services.creation_agent.scene_reference_media import (
    format_scene_reference_media_items,
    resolve_scene_video_capabilities,
)
from services.creation_objects import ACTIVE_TASK_STATUSES, CreationObjects
from services.local_mcp.remake import remake_source_summary
from services.oss import resolve_media_url
from services.project_config import project_aspect_ratios, project_resolutions
from utils.enums import AiTaskTypeEnum, TaskStatusEnum

if TYPE_CHECKING:
    from services.local_mcp.sync import WorkSync

MCP_RESOURCES = (
    {
        'uri': 'novelvids://standards/overview',
        'name': '猫影创作规范总览',
        'description': '支持的画幅、清晰度、风格列表、视频模型优化器与作品包协议索引。',
        'mimeType': 'application/json',
        'topic': 'overview',
    },
    {
        'uri': 'novelvids://standards/work-package',
        'name': '作品包与 MCP 同步规范',
        'description': '猫影作品包目录结构、稳定 ID、资产/分镜协议与 MCP 工具调用约定。',
        'mimeType': 'text/markdown',
        'topic': 'work_package',
    },
    {
        'uri': 'novelvids://standards/work-package-schema',
        'name': '作品包与 MCP 工具 JSON Schema',
        'description': 'episode.json、assets.json、storyboard.json 与全部 MCP 工具参数 Schema。',
        'mimeType': 'application/json',
        'topic': 'work_package_schema',
    },
    {
        'uri': 'novelvids://standards/styles',
        'name': '视觉风格与画幅配置',
        'description': '系统内置视觉风格、当前团队自定义风格及项目画幅与清晰度枚举。',
        'mimeType': 'application/json',
        'topic': 'styles',
    },
    {
        'uri': 'novelvids://standards/video-models',
        'name': '视频模型能力与专项提示词注册表',
        'description': '当前可用视频模型、时长/参考视频上限及对应专项提示词优化器。',
        'mimeType': 'application/json',
        'topic': 'video_models',
    },
    {
        'uri': 'novelvids://standards/asset-contract',
        'name': '资产设定与生图提示词协议',
        'description': '人物、群像、场景、道具的标准字段结构与参考图版式规范。',
        'mimeType': 'application/json',
        'topic': 'asset_contract',
    },
    {
        'uri': 'novelvids://standards/storyboard-contract',
        'name': '分镜八栏与人声时间轴协议',
        'description': '分镜通用八栏提示词结构、语速基线与空间定位图规范。',
        'mimeType': 'application/json',
        'topic': 'storyboard_contract',
    },
)


def project_settings_payload(project: Novel) -> dict:
    return {
        'style_key': project.style_key,
        'custom_style_prompt': project.custom_style_prompt,
        'storyboard_enabled': project.storyboard_enabled,
        'aspect_ratio': project.aspect_ratio,
        'resolution': project.resolution,
        'shot_duration_max': project.shot_duration_max,
        'storyboard_strategy': project.storyboard_strategy,
        'storyboard_setting': project.storyboard_setting,
        'story_outline': project.story_outline,
        'project_type': project.project_type,
        'project_setting': project.project_setting,
        'audiovisual_guidance': project.audiovisual_guidance,
        'narrator_voice_id': project.narrator_audio_reference_id,
    }


def infer_asset_kind_and_layout(asset: Asset) -> tuple[str, str]:
    metadata = asset.metadata if isinstance(asset.metadata, dict) else {}
    stored_layout = metadata.get('reference_layout')
    if asset.asset_type == 3:
        return 'item', PROP_SINGLE_VIEW
    if asset.asset_type == 2:
        layout = stored_layout if stored_layout in SCENE_REFERENCE_LAYOUTS else SCENE_FOUR_VIEW
        return 'scene', layout
    if stored_layout == GROUP_PORTRAIT:
        return 'group', GROUP_PORTRAIT
    return 'person', CHARACTER_TURNAROUND


async def scoped_work_mapping_for_novel(sync: WorkSync, novel_id: int) -> WorkSyncObject | None:
    rows = await WorkSyncObject.filter(kind='work', local_id=novel_id).order_by('id')
    for row in rows:
        if row.work_id == sync.work_key(row.stable_id):
            return row
    return None


async def scoped_accessible_novel(sync: WorkSync, novel_id: int) -> Novel:
    project = await Novel.get_or_none(id=novel_id)
    if project is None:
        raise ValueError('作品不存在或已移除')
    if sync.ctx:
        await ensure_novel_access(project.id, sync.ctx)
        if project.team_id != sync.ctx.team_id:
            raise HTTPException(404, '作品不属于当前团队')
    elif settings.AUTH_ENABLED:
        raise HTTPException(401, 'MCP 尚未连接猫影登录会话')
    elif project.team_id is not None:
        raise ValueError('本地 MCP 不支持团队作品；请使用独立的本地无登录实例')
    return project


async def serialize_project_assets(
    sync: WorkSync,
    novel_id: int,
    work_id: str | None,
) -> list[dict]:
    assets = await Asset.filter(novel_id=novel_id).order_by('asset_type', 'id')
    if not assets:
        return []
    asset_ids = [a.id for a in assets]
    variants = await AssetVariant.filter(asset_id__in=asset_ids).order_by('id')
    variants_by_asset: dict[int, list[AssetVariant]] = {aid: [] for aid in asset_ids}
    for var in variants:
        variants_by_asset.setdefault(var.asset_id, []).append(var)

    asset_stable_by_local: dict[int, str] = {}
    variant_stable_by_local: dict[int, str] = {}
    if work_id:
        work_key = sync.work_key(work_id)
        for row in await WorkSyncObject.filter(work_id=work_key, kind__in=['asset', 'variant']):
            if row.kind == 'asset':
                asset_stable_by_local[row.local_id] = row.stable_id
            elif row.kind == 'variant':
                variant_stable_by_local[row.local_id] = row.stable_id

    def _serialize_refs(metadata: dict | None) -> list[dict]:
        raw_refs = (metadata or {}).get('generation_reference_assets')
        if not isinstance(raw_refs, list):
            return []
        formatted = []
        for item in raw_refs:
            if not isinstance(item, dict):
                continue
            local_aid = item.get('asset_id')
            local_vid = item.get('variant_id')
            formatted.append({
                'asset_id': asset_stable_by_local.get(local_aid),
                'variant_id': variant_stable_by_local.get(local_vid) if local_vid else None,
                'local_asset_id': local_aid,
                'local_variant_id': local_vid,
            })
        return formatted

    result = []
    for asset in assets:
        kind, layout = infer_asset_kind_and_layout(asset)
        meta = asset.metadata if isinstance(asset.metadata, dict) else {}
        serialized_variants = []
        for var in variants_by_asset.get(asset.id, []):
            vmeta = var.metadata if isinstance(var.metadata, dict) else {}
            serialized_variants.append({
                'variant_id': variant_stable_by_local.get(var.id),
                'local_id': var.id,
                'name': var.name,
                'description': var.description or '',
                'prompt': var.base_traits or '',
                'voice_reference_id': vmeta.get('voice_reference_id'),
                'chapter_numbers': list(var.chapter_numbers or []),
                'images': [resolve_media_url(img) or img for img in (var.images or []) if img],
                'image_references': _serialize_refs(vmeta),
                'version': await CreationObjects.recovery_version(var),
            })
        result.append({
            'asset_id': asset_stable_by_local.get(asset.id),
            'local_id': asset.id,
            'kind': kind,
            'reference_layout': layout,
            'name': asset.canonical_name,
            'aliases': list(asset.aliases or []),
            'description': asset.description or '',
            'prompt': asset.base_traits or '',
            'voice_reference_id': meta.get('voice_reference_id'),
            'main_image': resolve_media_url(asset.main_image) if asset.main_image else None,
            'angle_image_1': resolve_media_url(asset.angle_image_1) if asset.angle_image_1 else None,
            'angle_image_2': resolve_media_url(asset.angle_image_2) if asset.angle_image_2 else None,
            'image_references': _serialize_refs(meta),
            'source_chapters': list(asset.source_chapters or []),
            'version': await CreationObjects.recovery_version(asset),
            'variants': serialized_variants,
        })
    return result


async def serialize_episode_production(novel_id: int, chapter_id: int, scene_ids: list[int]) -> dict:
    videos_by_scene: dict[int, list[dict]] = {sid: [] for sid in scene_ids}
    if scene_ids:
        for video in await Video.filter(scene_id__in=scene_ids).order_by('-id'):
            meta = video.metadata if isinstance(video.metadata, dict) else {}
            videos_by_scene.setdefault(video.scene_id, []).append({
                'video_id': video.id,
                'status': video.status,
                'completed': video.status == TaskStatusEnum.completed.value,
                'active': video.status in [s.value for s in ACTIVE_TASK_STATUSES],
                'url': resolve_media_url(video.url) if video.url else None,
                'selected': bool(meta.get('selected') or meta.get('is_selected')),
                'progress': video.progress,
            })
    exports = await ChapterExport.filter(novel_id=novel_id, chapter_id=chapter_id).order_by('-id').limit(10)
    publication = await FinishedEpisodePublication.get_or_none(chapter_id=chapter_id)
    published_export_id = publication.export_id if publication else None
    serialized_exports = [
        {
            'export_id': exp.id,
            'collection_complete': exp.collection_complete,
            'media_url': resolve_media_url(exp.media_ref) if exp.media_ref else None,
            'published': exp.id == published_export_id,
            'featured': bool(publication and publication.featured and exp.id == published_export_id),
            'output_probe': exp.output_probe or {},
            'created_at': exp.created_at.isoformat() if exp.created_at else None,
        }
        for exp in exports
    ]
    return {
        'videos_by_scene': videos_by_scene,
        'exports': serialized_exports,
    }


async def enrich_shot_details(
    target: Scene,
    *,
    novel_id: int,
    team_id: int | None,
    videos_by_scene: dict[int, list[dict]] | None = None,
) -> dict:
    capabilities = await resolve_scene_video_capabilities(target, novel_id=novel_id, team_id=team_id)
    reference_media = format_scene_reference_media_items(
        target.metadata,
        prompt=target.prompt or '',
        capabilities=capabilities,
    )
    meta = target.metadata if isinstance(target.metadata, dict) else {}
    work_pkg = meta.get('work_package') if isinstance(meta.get('work_package'), dict) else {}
    details = {
        'description': target.description,
        'prompt': target.prompt,
        'duration': target.duration,
        'structure': target.prompt_params,
        'drafts': work_pkg.get('drafts') or {},
        'metadata': target.metadata,
        'source_range': meta.get('source_range'),
        'asset_ids': await target.assets.all().values_list('id', flat=True),
    }
    if reference_media:
        details['reference_media'] = reference_media
    if videos_by_scene is not None:
        details['videos'] = videos_by_scene.get(target.id, [])
    return details


async def list_projects(sync: WorkSync, request: ListProjects) -> dict:
    if settings.AUTH_ENABLED and sync.ctx is None:
        raise HTTPException(401, 'MCP 尚未连接猫影登录会话')
    query = Novel.filter(team_id=sync.ctx.team_id) if sync.ctx else Novel.filter(team_id__isnull=True)
    if request.workflow_kind:
        query = query.filter(workflow_kind=request.workflow_kind)
    if request.query and request.query.strip():
        kw = request.query.strip()
        query = query.filter(Q(name__icontains=kw) | Q(description__icontains=kw))
    novels = await query.order_by('-updated_at', '-id').limit(request.limit)
    novel_ids = [n.id for n in novels]

    work_by_novel: dict[int, str] = {}
    if novel_ids:
        for row in await WorkSyncObject.filter(kind='work', local_id__in=novel_ids).order_by('id'):
            if row.local_id not in work_by_novel and row.work_id == sync.work_key(row.stable_id):
                work_by_novel[row.local_id] = row.stable_id

    items = []
    for project in novels:
        first_chapter = await Chapter.filter(novel_id=project.id).order_by('number', 'id').first()
        episode_count = await Chapter.filter(novel_id=project.id).count()
        asset_count = await Asset.filter(novel_id=project.id).count()
        bound_work_id = work_by_novel.get(project.id)
        loc = (
            sync.location(project.id, first_chapter.id, first_chapter.number)
            if first_chapter
            else {
                'novel_id': project.id,
                'chapter_id': None,
                'episode_number': None,
                'path': f'/#/create/short-drama/storyboard/{project.id}',
                'url': f'{sync.app_url}/#/create/short-drama/storyboard/{project.id}',
            }
        )
        items.append({
            'novel_id': project.id,
            'work_id': bound_work_id,
            'suggested_work_id': bound_work_id or f'novel-{project.id}',
            'bound': bound_work_id is not None,
            'name': project.name,
            'description': project.description or '',
            'workflow_kind': project.workflow_kind,
            'aspect_ratio': project.aspect_ratio,
            'resolution': project.resolution,
            'style_key': project.style_key,
            'storyboard_enabled': project.storyboard_enabled,
            'shot_duration_max': project.shot_duration_max,
            'episode_count': episode_count,
            'asset_count': asset_count,
            'updated_at': project.updated_at.isoformat() if project.updated_at else None,
            'location': loc,
        })
    return {'status': 'ok', 'projects': items}


async def read_project(sync: WorkSync, request: ReadProject) -> dict:
    if request.work_id:
        project = await sync.project(request.work_id)
        if request.novel_id is not None and project.id != request.novel_id:
            raise ValueError('work_id 与 novel_id 指向的不是同一个作品')
        work_id: str | None = request.work_id
    else:
        assert request.novel_id is not None
        project = await scoped_accessible_novel(sync, request.novel_id)
        mapping = await scoped_work_mapping_for_novel(sync, project.id)
        work_id = mapping.stable_id if mapping else None

    chapters = await Chapter.filter(novel_id=project.id).order_by('number', 'id')
    episode_map: dict[int, WorkSyncObject] = {}
    mapped_shots_by_episode: dict[str, set[int]] = {}
    if work_id:
        work_key = sync.work_key(work_id)
        for row in await WorkSyncObject.filter(work_id=work_key, kind__in=['episode', 'shot']):
            if row.kind == 'episode':
                episode_map[row.local_id] = row
            elif row.kind == 'shot':
                mapped_shots_by_episode.setdefault(row.episode_id, set()).add(row.local_id)

    sources = {
        s.chapter_id: s
        for s in await RemakeSource.filter(novel_id=project.id)
        if s.chapter_id is not None
    }

    episodes = []
    for chapter in chapters:
        ep_row = episode_map.get(chapter.id)
        ep_stable = ep_row.stable_id if ep_row else None
        active_scene_ids = list(
            await Scene.filter(chapter_id=chapter.id).order_by('sequence', 'id').values_list('id', flat=True)
        )
        mapped_ids = (mapped_shots_by_episode.get(ep_stable, set()) & set(active_scene_ids)) if ep_stable else set()
        episodes.append({
            'episode_id': ep_stable,
            'chapter_id': chapter.id,
            'number': chapter.number,
            'name': chapter.name,
            'version': await CreationObjects.recovery_version(chapter),
            'has_screenplay': bool((chapter.screenplay or '').strip()),
            'has_source_text': bool((chapter.content or '').strip()),
            'shot_count': len(active_scene_ids),
            'mapped_shot_count': len(mapped_ids),
            'unmapped_shot_count': len(active_scene_ids) - len(mapped_ids),
            'remake_source': remake_source_summary(sources.get(chapter.id)),
            'location': sync.location(project.id, chapter.id, chapter.number),
        })

    response: dict = {
        'status': 'ok',
        'novel_id': project.id,
        'work_id': work_id,
        'suggested_work_id': work_id or f'novel-{project.id}',
        'bound': work_id is not None,
        'name': project.name,
        'description': project.description or '',
        'workflow_kind': project.workflow_kind,
        'version': await CreationObjects.recovery_version(project),
        'project_settings': project_settings_payload(project),
        'episodes': episodes,
    }

    if request.include_assets:
        response['assets'] = await serialize_project_assets(sync, project.id, work_id)

    if request.include_story_memory:
        from services.story_memory.context import story_context
        from services.story_memory.status import memory_status

        response['story_memory'] = {
            'status': await memory_status(project.id),
            'context': await story_context(project.id, None),
        }

    if request.include_production:
        all_scene_ids = list(
            await Scene.filter(chapter__novel_id=project.id).values_list('id', flat=True)
        )
        completed_videos = (
            await Video.filter(scene_id__in=all_scene_ids, status=TaskStatusEnum.completed.value).count()
            if all_scene_ids
            else 0
        )
        active_videos = (
            await Video.filter(
                scene_id__in=all_scene_ids,
                status__in=[s.value for s in ACTIVE_TASK_STATUSES],
            ).count()
            if all_scene_ids
            else 0
        )
        active_tasks = []
        for task in await AiTask.filter(status__in=ACTIVE_TASK_STATUSES).order_by('-id'):
            params = task.request_params or {}
            if params.get('novel_id') == project.id or params.get('chapter_id') in {c.id for c in chapters}:
                active_tasks.append({
                    'task_id': task.id,
                    'task_type': task.task_type,
                    'status': task.status,
                    'stage': getattr(task, 'stage', None),
                })
        exports_count = await ChapterExport.filter(novel_id=project.id, collection_complete=True).count()
        response['production'] = {
            'total_shots': len(all_scene_ids),
            'completed_videos': completed_videos,
            'active_video_generations': active_videos,
            'completed_episode_exports': exports_count,
            'active_tasks': active_tasks,
        }
    return response


async def list_voices(sync: WorkSync, request: ListVoices) -> dict:
    if settings.AUTH_ENABLED and sync.ctx is None:
        raise HTTPException(401, 'MCP 尚未连接猫影登录会话')
    team_id = sync.ctx.team_id if sync.ctx else None
    created_by = sync.ctx.user.id if (sync.ctx and sync.ctx.user) else None
    query = AudioReference.filter(is_active=True).filter(
        audio_reference_scope_query(team_id=team_id, created_by=created_by)
    )
    if request.gender and request.gender.strip():
        query = query.filter(gender__iexact=request.gender.strip())
    if request.source:
        query = query.filter(source=request.source)
    if request.query and request.query.strip():
        kw = request.query.strip()
        query = query.filter(Q(nickname__icontains=kw) | Q(asset_id__icontains=kw))
    rows = await query.order_by('source', 'id').limit(request.limit)
    return {
        'status': 'ok',
        'voices': [
            {
                'id': row.id,
                'nickname': row.nickname,
                'gender': row.gender,
                'source': row.source,
                'duration': row.duration,
                'audio_url': resolve_media_url(row.audio_url) or row.audio_url,
                'avatar_url': resolve_media_url(row.avatar_url) or row.avatar_url,
            }
            for row in rows
        ],
    }


async def read_creation_standards(sync: WorkSync, request: ReadCreationStandards) -> dict:
    if settings.AUTH_ENABLED and sync.ctx is None:
        raise HTTPException(401, 'MCP 尚未连接猫影登录会话')
    team_id = sync.ctx.team_id if sync.ctx else None
    lang = request.language

    if request.topic == 'styles':
        from services.visual_styles import visual_style_service

        return {
            'status': 'ok',
            'topic': 'styles',
            'aspect_ratios': list(project_aspect_ratios()),
            'resolutions': list(project_resolutions()),
            'styles': await visual_style_service.list_styles(team_id=team_id),
        }

    if request.topic == 'video_models':
        from controllers.config import ai_model_config_controller
        from services.creation_agent.video_optimizer import optimizer_skill_for_config
        from services.video.capabilities import CAPABILITIES, capabilities_for_config

        prompt_registry = json.loads(read_skill('video_prompt_models'))
        default_cfg = await ai_model_config_controller.find_active_default(
            AiTaskTypeEnum.video.value,
            team_id=team_id,
        )
        default_summary = None
        if default_cfg is not None:
            try:
                caps = capabilities_for_config(default_cfg)
                cap_dict = {
                    'aspect_ratios': list(caps.aspect_ratios),
                    'resolutions': list(caps.resolutions),
                    'duration_min': caps.duration_min,
                    'duration_max': caps.duration_max,
                    'max_reference_videos': caps.max_reference_videos,
                    'reference_video_duration_max': caps.reference_video_duration_max,
                }
            except Exception:
                cap_dict = {}
            default_summary = {
                'id': default_cfg.id,
                'name': default_cfg.name,
                'model': default_cfg.model,
                'video_model_type': default_cfg.video_model_type,
                'optimizer_skill': optimizer_skill_for_config(default_cfg),
                'capabilities': cap_dict,
            }
        capability_matrix = {
            str(model_type): {
                'aspect_ratios': list(cap.aspect_ratios),
                'resolutions': list(cap.resolutions),
                'duration_min': cap.duration_min,
                'duration_max': cap.duration_max,
                'max_reference_videos': cap.max_reference_videos,
                'reference_video_duration_max': cap.reference_video_duration_max,
            }
            for model_type, cap in CAPABILITIES.items()
        }
        return {
            'status': 'ok',
            'topic': 'video_models',
            'default_video_model': default_summary,
            'prompt_optimizers': prompt_registry,
            'capabilities_by_type': capability_matrix,
        }

    if request.topic == 'asset_contract':
        contracts = json.loads(read_skill('asset_contract'))
        return {
            'status': 'ok',
            'topic': 'asset_contract',
            'language': lang,
            'reference_layouts': [
                CHARACTER_TURNAROUND,
                GROUP_PORTRAIT,
                SCENE_FOUR_VIEW,
                'scene_single_view',
                PROP_SINGLE_VIEW,
            ],
            'contract': contracts.get(lang) or contracts.get('zh'),
        }

    if request.topic == 'storyboard_contract':
        return {
            'status': 'ok',
            'topic': 'storyboard_contract',
            'contract': json.loads(read_skill('storyboard_contract')),
        }

    if request.topic == 'work_package':
        return {
            'status': 'ok',
            'topic': 'work_package',
            'markdown': read_skill('work_package'),
        }

    from services.visual_styles import visual_style_service

    styles = await visual_style_service.list_styles(team_id=team_id)
    return {
        'status': 'ok',
        'topic': 'overview',
        'available_topics': [
            'overview',
            'styles',
            'video_models',
            'asset_contract',
            'storyboard_contract',
            'work_package',
        ],
        'aspect_ratios': list(project_aspect_ratios()),
        'resolutions': list(project_resolutions()),
        'style_keys': [item['key'] for item in styles],
        'resources': [item['uri'] for item in MCP_RESOURCES],
    }


async def read_mcp_resource(sync: WorkSync, uri: str) -> dict:
    matched = next((item for item in MCP_RESOURCES if item['uri'] == uri), None)
    if matched is None:
        raise ValueError(f'未知的 MCP 资源 URI: {uri}')
    topic = matched['topic']
    if topic == 'work_package':
        text = read_skill('work_package')
    elif topic == 'work_package_schema':
        text = read_skill('work_package_schema')
    else:
        payload = await read_creation_standards(
            sync,
            ReadCreationStandards(topic=topic, language='zh'),  # type: ignore[arg-type]
        )
        text = json.dumps(payload, ensure_ascii=False, indent=2)
    return {
        'contents': [
            {
                'uri': uri,
                'mimeType': matched['mimeType'],
                'text': text,
            }
        ]
    }
