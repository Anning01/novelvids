"""Snapshots and field restoration for durable, reversible creation changes."""

from utils.messages import localized_message

from copy import deepcopy
from datetime import datetime, timezone
from tortoise.timezone import localtime

from models.asset import Asset
from models.asset_variant import AssetVariant
from models.novel import Novel
from models.scene import Scene
from models.chapter import Chapter
from services.creation_agent.tools import _digest
from services.creation_objects import CreationObjects


async def object_state(target) -> dict:
    if isinstance(target, Novel):
        return {
            'name': target.name,
            'story_outline': target.story_outline,
            'project_setting': target.project_setting,
            'audiovisual_guidance': target.audiovisual_guidance,
            'aspect_ratio': target.aspect_ratio,
            'resolution': target.resolution,
            'style_key': target.style_key,
            'custom_style_prompt': target.custom_style_prompt,
            'shot_duration_max': target.shot_duration_max,
            'storyboard_enabled': target.storyboard_enabled,
        }
    if isinstance(target, Chapter):
        return {'name': target.name, 'content': target.content, **({'screenplay': target.screenplay} if target.screenplay is not None else {})}
    if isinstance(target, Scene):
        return {'description': target.description, 'prompt': target.prompt,
                'prompt_params': deepcopy(target.prompt_params), 'duration': target.duration,
                'asset_ids': sorted(await target.assets.all().values_list('id', flat=True)),
                'variant_bindings': deepcopy((target.metadata or {}).get('asset_variant_ids', {}))}
    if isinstance(target, Asset):
        return {name: deepcopy(getattr(target, name)) for name in (
            'canonical_name', 'aliases', 'description', 'base_traits', 'source_chapters', 'is_global', 'last_updated_chapter', 'metadata')}
    return {name: deepcopy(getattr(target, name)) for name in ('name', 'description', 'base_traits', 'chapter_numbers')}


def media_undo_state(target) -> dict:
    """Media-only fields excluded from `object_state` (so storyboard text hashes stay stable), tracked for undo."""
    if isinstance(target, Asset):
        return {
            'main_image': target.main_image,
            'angle_image_1': target.angle_image_1,
            'angle_image_2': target.angle_image_2,
            'image_source': target.image_source,
        }
    if isinstance(target, AssetVariant):
        return {'images': deepcopy(target.images or [])}
    if isinstance(target, Scene):
        meta = target.metadata if isinstance(target.metadata, dict) else {}
        return {
            'scene_media_metadata': {
                'first_frame_url': meta.get('first_frame_url'),
                'last_frame_url': meta.get('last_frame_url'),
                'video_reference_media': deepcopy(meta.get('video_reference_media')),
            }
        }
    return {}


def _persisted_ts(value):
    return localtime(value) if isinstance(value, datetime) and value.tzinfo else value


async def object_version(target) -> str:
    data = await object_state(target)
    return _digest({
        'state': data,
        'updated_at': _persisted_ts(target.updated_at),
        'deleted_at': _persisted_ts(getattr(target, 'deleted_at', None)),
        **({'sequence': target.sequence} if isinstance(target, Scene) else {}),
    })


async def creation_version(target) -> str:
    # Automatic reordering changes sequence/updated_at during the same batch.
    # User content, references and media settings are the undo precondition.
    if isinstance(target, Chapter):
        extra_fields = ('status', 'workflow_status')
    elif isinstance(target, Novel):
        extra_fields = ('style_key', 'aspect_ratio')
    elif isinstance(target, Scene):
        extra_fields = ('metadata', 'status')
    elif isinstance(target, AssetVariant):
        extra_fields = ('metadata', 'images')
    else:
        extra_fields = ('metadata', 'main_image', 'angle_image_1', 'angle_image_2', 'image_source')
    return _digest({'fields': await object_state(target), **{key: getattr(target, key) for key in extra_fields}})


async def write_fields(objects: CreationObjects, target, fields: dict):
    values = deepcopy(fields)
    if isinstance(target, Chapter) and "content" in fields:
        values.setdefault("screenplay", None)  # Restoring a pre-adaptation snapshot.
    if isinstance(target, Scene):
        if 'asset_ids' in values or 'variant_bindings' in values:
            asset_ids = values.get('asset_ids', await target.assets.all().values_list('id', flat=True))
            bindings = values.get('variant_bindings', (target.metadata or {}).get('asset_variant_ids') or {})
            await objects.validate_variant_bindings(asset_ids, bindings)
        if 'asset_ids' in values:
            await objects.bind_assets(target, values.pop('asset_ids'))
        if 'variant_bindings' in values:
            values['metadata'] = {**(values.get('metadata') or target.metadata or {}), 'asset_variant_ids': values.pop('variant_bindings')}
        if 'scene_media_metadata' in values:
            media_patch = values.pop('scene_media_metadata') or {}
            next_meta = dict(values.get('metadata') or target.metadata or {})
            for m_key in ('first_frame_url', 'last_frame_url', 'video_reference_media'):
                if m_key in media_patch:
                    if media_patch[m_key] is None:
                        next_meta.pop(m_key, None)
                    else:
                        next_meta[m_key] = deepcopy(media_patch[m_key])
            values['metadata'] = next_meta
    if values:
        values['updated_at'] = datetime.now(timezone.utc)
        if isinstance(target, (Chapter, Novel)):
            for key, value in values.items():
                setattr(target, key, value)
            await target.save(update_fields=list(values))
        else:
            changed = await type(target).filter(id=target.id).update(**values)
            if not changed:
                raise ValueError(localized_message('对象已被移除，请重新读取'))
    await target.refresh_from_db()


async def object_label(target) -> str:
    if isinstance(target, Novel):
        return f'项目设定 · {target.name}'
    if isinstance(target, Chapter):
        return f'第 {target.number} 集 · {target.name}'
    if isinstance(target, Scene):
        await target.fetch_related('chapter')
        return f'第 {target.chapter.number} 章 · 分镜 {target.sequence}'
    if isinstance(target, AssetVariant):
        parent = await Asset.get(id=target.asset_id)
        return f'{parent.canonical_name} · {target.name}'
    return target.canonical_name
