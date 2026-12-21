from api._production_request import production_request

from utils.messages import localized_message
from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Request, UploadFile

from pydantic import BaseModel, Field

from auth.deps import (
    AuthContext,
    get_auth_context,
    require_chapter_access,
    require_roles,
    require_scene_access,
    require_team_access,
    require_video_access,
)
from controllers.video import video_controller
from models.video import Video
from schemas.video import (
    VideoBriefOut,
    VideoGenerateRequest,
    VideoOut,
    VideoQueryOut,
    VideoMergeRequest,
    VideoMergeOut,
    VideoReferenceMedia,
    VideoBatchGenerateRequest,
)
from controllers.config import ai_model_config_controller
from models.config import AiModelConfig
from services.video.capabilities import VideoModelCapabilities, capabilities_for_config
from services.video.reference_media import save_reference_upload
from utils.enums import AiTaskTypeEnum
from utils.page import QueryParams, get_list_params
from utils.response_format import PaginationResponse, ResponseSchema

router = APIRouter(dependencies=[Depends(production_request)])

_EDITOR = Depends(require_roles("admin", "creator"))


@router.post('/batch', summary='后台逐一生成并衔接尾帧')
async def generate_video_batch(req: VideoBatchGenerateRequest, request: Request, ctx: AuthContext = _EDITOR):
    from services.video.batches import submit_batch
    from schemas.ai_task import AiTaskOut
    for item in req.requests:
        await require_scene_access(item.scene_id, ctx)
    task = await submit_batch(req, media_base_url=str(request.base_url).rstrip('/'),
        team_id=ctx.team_id, user_id=ctx.user.id if ctx.user else None)
    return ResponseSchema(data=AiTaskOut.model_validate(task))


@router.get('/batch/latest/{chapter_id}', summary='恢复当前章节连续生成进度')
async def get_video_batch(chapter_id: int, ctx: AuthContext = Depends(get_auth_context)):
    from services.video.batches import latest_batch
    from schemas.ai_task import AiTaskOut
    await require_chapter_access(chapter_id, ctx)
    task = await latest_batch(chapter_id)
    return ResponseSchema(data=AiTaskOut.model_validate(task) if task else None)


@router.post("/generate/", summary="提交视频生成", response_model=ResponseSchema[VideoOut])
async def generate_video(
    req: VideoGenerateRequest,
    request: Request,
    ctx: AuthContext = Depends(get_auth_context),
    _: AuthContext = _EDITOR,
):
    """提交视频生成请求，返回 Video 记录"""
    await require_scene_access(req.scene_id, ctx)
    video = await video_controller.generate(
        req,
        media_base_url=str(request.base_url).rstrip("/"),
        team_id=ctx.team_id,
        user_id=ctx.user.id if ctx.user else None,
    )
    return ResponseSchema(data=video)


class VideoReferenceOssFinalizeIn(BaseModel):
    model_config_id: int = Field(ge=1)
    key: str = Field(min_length=1, max_length=500)
    filename: str = Field(min_length=1, max_length=255)
    duration: float | None = Field(default=None, gt=0)
    width: int | None = Field(default=None, gt=0)
    height: int | None = Field(default=None, gt=0)
    size_bytes: int | None = Field(default=None, ge=0)


IMAGE_REFERENCE_CAPABILITIES = VideoModelCapabilities(
    resolutions=("default",),
    aspect_ratios=("default",),
    aspect_ratios_by_mode={"reference": ("default",)},
    output_formats=("png", "jpeg", "webp"),
    generation_modes=("reference",),
    duration_min=0,
    duration_max=0,
    supports_auto_duration=False,
    supports_audio=False,
    max_reference_images=10,
    max_reference_videos=0,
    max_reference_audios=0,
    reference_video_duration_max=0,
    reference_video_total_duration_max=0,
    reference_audio_duration_max=0,
    reference_audio_total_duration_max=0,
    reference_audio_duration_min=0,
    max_request_size_mb=30,
    reference_image_formats=("png", "jpg", "jpeg", "webp"),
    reference_video_formats=(),
    reference_image_max_size_mb=20,
    reference_video_max_size_mb=0,
    reference_media_ratio_min=0.125,
    reference_media_ratio_max=8.0,
    reference_media_side_min=64,
    reference_media_side_max=8000,
)


async def _reference_capabilities(config_id: int, ctx: AuthContext) -> VideoModelCapabilities:
    config = await AiModelConfig.get_or_none(id=config_id, is_active=True)
    if config is None:
        raise HTTPException(status_code=400, detail=localized_message('所选模型未启用或已被删除'))
    task_type = AiTaskTypeEnum.video if config.video_model_type else AiTaskTypeEnum.reference_image
    config = await ai_model_config_controller.get_active(task_type.value, config_id, team_id=ctx.team_id)
    return capabilities_for_config(config) if config.video_model_type else IMAGE_REFERENCE_CAPABILITIES


@router.post("/reference/oss-finalize", summary="OSS 直传后登记视频或生图参考素材（不再经过服务器）")
async def finalize_video_reference_oss(
    payload: VideoReferenceOssFinalizeIn,
    ctx: AuthContext = _EDITOR,
):
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from services.oss import oss
    from services.video.reference_media import (
        media_kind_for_extension,
        probe_reference_path,
        validate_reference_metadata,
    )

    if not oss.enabled:
        from fastapi import HTTPException

        raise HTTPException(status_code=400, detail=localized_message('未启用对象存储'))
    capabilities = await _reference_capabilities(payload.model_config_id, ctx)
    kind = media_kind_for_extension(payload.filename, capabilities)
    metadata: dict = {}
    if kind == "audio" and payload.duration is not None:
        metadata = validate_reference_metadata(
            kind,
            size_bytes=payload.size_bytes,
            duration=payload.duration,
            capabilities=capabilities,
        )
    elif payload.width is not None and payload.height is not None and (kind == "image" or payload.duration is not None):
        metadata = validate_reference_metadata(
            kind,
            width=payload.width,
            height=payload.height,
            size_bytes=payload.size_bytes,
            duration=payload.duration,
            capabilities=capabilities,
        )
    elif kind in {"video", "audio"}:
        default_suffix = ".mp3" if kind == "audio" else ".mp4"
        suffix = Path(payload.filename).suffix.lower() or default_suffix
        with TemporaryDirectory() as temp_dir:
            temp_path = Path(temp_dir) / f"reference{suffix}"
            await oss.download_to_file(payload.key, temp_path)
            metadata = await probe_reference_path(kind, temp_path, capabilities)
            if payload.size_bytes is None:
                payload.size_bytes = temp_path.stat().st_size
    url = oss.public_url(payload.key)
    return ResponseSchema(
        data={
            "type": kind,
            "url": url,
            "name": payload.filename,
            "content_type": payload.filename.rsplit(".", 1)[-1].lower(),
            **({"size_bytes": payload.size_bytes} if payload.size_bytes is not None else {}),
            **metadata,
        }
    )


@router.post("/reference/upload", summary="上传视频或生图参考素材", response_model=ResponseSchema[VideoReferenceMedia])
async def upload_video_reference(
    model_config_id: int = Form(..., ge=1),
    file: UploadFile = File(...),
    ctx: AuthContext = _EDITOR,
):
    capabilities = await _reference_capabilities(model_config_id, ctx)
    return ResponseSchema(data=await save_reference_upload(file, capabilities))


@router.get("/query/{video_id}", summary="查询视频生成状态", response_model=ResponseSchema[VideoQueryOut])
async def query_video(
    video_id: int,
    _: AuthContext = Depends(require_video_access),
):
    """轮询查询视频生成进度"""
    video = await video_controller.query_status(video_id)
    return ResponseSchema(data=video)


@router.get(
    "/scene/{scene_id}/generation-history",
    summary="获取分镜视频生成记录",
    response_model=ResponseSchema[list[VideoOut]],
)
async def get_video_generation_history(
    scene_id: int,
    _: AuthContext = Depends(require_scene_access),
):
    videos = await video_controller.generation_history(scene_id)
    return ResponseSchema(data=[VideoOut.model_validate(video) for video in videos])


@router.get(
    "/audio-enhancement/models",
    summary="获取可用的 SeedAudio-1.5 音频质感增强模型与定价",
    response_model=ResponseSchema,
)
async def get_audio_enhancement_models(ctx: AuthContext = Depends(get_auth_context)):
    from services.seed_audio.audio_enhancement import list_audio_enhancement_models
    return ResponseSchema(data=await list_audio_enhancement_models(ctx))


@router.get(
    "/{video_id}/audio-enhancement/draft",
    summary="提取视频原始分镜台词与音色绑定草稿（用于手动修复读错字与音效补全）",
    response_model=ResponseSchema,
)
async def get_video_audio_enhancement_draft(
    video_id: int,
    ctx: AuthContext = Depends(require_video_access),
):
    from services.seed_audio.audio_enhancement import build_video_audio_enhancement_draft
    return ResponseSchema(data=await build_video_audio_enhancement_draft(video_id, ctx))


@router.post(
    "/{video_id}/audio-enhancement",
    summary="对已有视频执行 SeedAudio-1.5 音频质感增强与台词重配（保留原视频并生成可切换新版本）",
    response_model=ResponseSchema[VideoOut],
)
async def submit_video_audio_enhancement(
    video_id: int,
    payload: dict,
    background_tasks: BackgroundTasks,
    ctx: AuthContext = Depends(require_video_access),
    __: AuthContext = _EDITOR,
):
    from schemas.drama_dubbing import VideoAudioEnhanceIn
    from services.ai_task_executor import ai_task_executor
    from services.seed_audio.audio_enhancement import enhance_existing_video_audio

    parsed = VideoAudioEnhanceIn.model_validate(payload)
    video, ai_task = await enhance_existing_video_audio(video_id, parsed, ctx)
    background_tasks.add_task(ai_task_executor.run, ai_task)
    return ResponseSchema(data=VideoOut.model_validate(video))


@router.post(
    "/{video_id}/last-frame",
    summary="补提已完成视频尾帧并衔接下一分镜（不重新生成）",
    response_model=ResponseSchema[VideoOut],
)
async def extract_video_last_frame(
    video_id: int,
    _: AuthContext = Depends(require_video_access),
    __: AuthContext = _EDITOR,
):
    video = await video_controller.extract_last_frame(video_id)
    return ResponseSchema(data=VideoOut.model_validate(video))


@router.post(
    "/{video_id}/select-current",
    summary="将视频生成记录设为当前版本",
    response_model=ResponseSchema[VideoOut],
)
async def select_current_video(
    video_id: int,
    _: AuthContext = Depends(require_video_access),
    __: AuthContext = _EDITOR,
):
    video = await video_controller.select_current(video_id)
    return ResponseSchema(data=VideoOut.model_validate(video))


@router.get("", summary="获取视频列表", response_model=ResponseSchema[PaginationResponse[VideoBriefOut]])
async def get_video_list(
    params: QueryParams = Depends(get_list_params),
    ctx: AuthContext = Depends(get_auth_context),
):
    base_query = Video.filter(scene__deleted_at__isnull=True)
    if ctx.team_id is not None:
        base_query = base_query.filter(scene__chapter__novel__team_id=ctx.team_id)
    videos = await video_controller.list(params, VideoBriefOut, base_query=base_query)
    return ResponseSchema(data=videos)


@router.get("/{video_id}", summary="获取视频详情", response_model=ResponseSchema[VideoOut])
async def get_video(
    video_id: int,
    _: AuthContext = Depends(require_video_access),
):
    video = await video_controller.get(video_id)
    return ResponseSchema(data=video)


@router.delete("/{video_id}", summary="删除视频", response_model=ResponseSchema)
async def delete_video(
    video_id: int,
    _: AuthContext = Depends(require_video_access),
    __: AuthContext = _EDITOR,
):
    await video_controller.remove(video_id)
    return ResponseSchema()


@router.post("/merge", summary="合并章节视频", response_model=ResponseSchema[VideoMergeOut])
async def merge_chapter_videos(
    req: VideoMergeRequest,
    ctx: AuthContext = Depends(get_auth_context),
    _: AuthContext = _EDITOR,
):
    await require_chapter_access(req.chapter_id, ctx)
    result = await video_controller.merge_chapter_videos(req.chapter_id, strict=req.strict, team_id=ctx.team_id, user_id=ctx.user.id if ctx.user else None)
    return ResponseSchema(data=result)


@router.get("/merge/{chapter_id}", summary="查询章节合并视频")
async def get_merged_video(
    chapter_id: int,
    _: AuthContext = Depends(require_chapter_access),
):
    result = await video_controller.get_merged_video(chapter_id)
    if result is None:
        return ResponseSchema(code=1, data=None, message="未找到合并视频")
    return ResponseSchema(data=result)


@router.delete("/merge/{chapter_id}", summary="永久删除合并视频", response_model=ResponseSchema)
async def delete_merged_video(
    chapter_id: int,
    _: AuthContext = Depends(require_chapter_access),
    __: AuthContext = _EDITOR,
):
    from models.chapter import Chapter
    from services.creative_deletion import delete_composition

    chapter = await Chapter.get(id=chapter_id)
    await delete_composition(chapter.id, chapter.novel_id)
    return ResponseSchema()


@router.get("/chapter/{chapter_id}", summary="获取章节下所有分镜的视频")
async def get_chapter_videos(
    chapter_id: int,
    _: AuthContext = Depends(require_chapter_access),
):
    videos = await video_controller.get_chapter_videos(chapter_id)
    return ResponseSchema(data=videos)

@router.get("/novel/{novel_id}", summary="获取小说下的所有视频")
async def get_novel_videos(
    novel_id: int,
    _: AuthContext = Depends(require_team_access),
):
    videos = await video_controller.get_novel_videos(novel_id)
    return ResponseSchema(data=videos)
