"""共享视频引用的团队、生命周期和模型能力校验。"""
from utils.messages import localized_message
from fastapi import HTTPException
from utils.media_name import video_display_name

from models.resource_library import VideoResource
from services.oss import resolve_media_url
from services.video.reference_media import _validate_probe, media_kind_for_extension


async def resource_for(team_id: int | None, resource_id: int, *, ready: bool = True, kind: str | None = 'video', writable: bool = False) -> VideoResource:
    from services.resource_permissions import readable_scope, owner_scope
    resource = await VideoResource.filter(owner_scope(team_id) if writable else readable_scope(team_id), id=resource_id).first()
    if resource is None or (ready and resource.state != "ready") or (kind is not None and resource.kind != kind):
        raise HTTPException(404, detail="资源视频不存在、正在删除或已删除，请重新选择")
    return resource


def reference_dict(resource: VideoResource) -> dict:
    return {
        "type": reference_kind(resource), "url": resolve_media_url(resource.storage_ref) or resource.storage_ref,
        "mention_url": resource.storage_ref, "name": video_display_name(resource.name),
        "library_resource_id": resource.id,
        **{key: value for key, value in resource.media.items() if not key.startswith("_")},
    }


def reference_kind(resource: VideoResource) -> str:
    if resource.kind == 'video':
        return 'video'
    if resource.kind in {'image', 'sticker'}:
        return 'image'
    if resource.kind in {'bgm', 'sound'}:
        return 'audio'
    raise HTTPException(422, detail=localized_message('此资源不能作为参考图片或视频'))


def validate_resource_model(resource: VideoResource, capabilities) -> None:
    kind = reference_kind(resource)
    if kind == 'video' and not capabilities.max_reference_videos:
        raise HTTPException(400, detail="当前模型不支持参考视频")
    if kind == 'audio' and not capabilities.max_reference_audios:
        raise HTTPException(400, detail=localized_message('当前模型不支持参考音频'))
    media_kind_for_extension(resource.filename, capabilities)
    if kind == 'image' and not capabilities.max_reference_images:
        raise HTTPException(400, detail=localized_message('当前模型不支持参考图片'))
    _validate_probe(kind, resource.media.get("_probe", {}), resource.media.get("size_bytes", 0), capabilities)
