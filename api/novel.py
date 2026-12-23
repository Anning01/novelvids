from api._production_request import production_request
from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, Query, UploadFile

from auth.deps import AuthContext, ensure_project_creation_team, get_auth_context, require_roles, require_team_access
from controllers.novel import novel_controller
from schemas.project_overview import ProjectEpisodesOverview, ProjectOverview
from schemas.ai_task import AiTaskOut
from schemas.novel import NovelBriefOut, NovelCreate, NovelUpdate, NovelPatch, NovelMetaOut, NovelOut
from schemas.video_defaults import ApplyVideoDefaults
from services.ai_task_executor import ai_task_executor
from utils.page import QueryParams, get_list_params
from utils.response_format import PaginationResponse, ResponseSchema

router = APIRouter(dependencies=[Depends(production_request)])

_EDITOR = Depends(require_roles("admin", "creator"))


@router.post('/{novel_id}/video-defaults', summary='应用本章视频参数并保存项目默认值')
async def apply_video_defaults(novel_id: int, payload: ApplyVideoDefaults,
    ctx: AuthContext = Depends(require_team_access), _: AuthContext = _EDITOR):
    from services.video_defaults import apply_defaults
    return ResponseSchema(data=await apply_defaults(novel_id, payload, ctx))


@router.post("", summary="创建小说/剧本", response_model=ResponseSchema[NovelBriefOut])
async def create_novel(
    novel: NovelCreate,
    ctx: AuthContext = Depends(get_auth_context),
    _: AuthContext = _EDITOR,
):
    ensure_project_creation_team(ctx)
    novels = await novel_controller.create(
        novel,
        team_id=ctx.team_id,
        created_by=ctx.user.id if ctx.user else None,
    )
    return ResponseSchema(data=novels)


@router.get("/{novel_id}/transfer", summary="读取作品迁移清单")
async def export_project(novel_id: int, ctx: AuthContext = Depends(require_team_access), _: AuthContext = _EDITOR):
    return await transfer_plan(novel_id)


@router.post("/{novel_id}/transfer", summary="包含本机画布的作品迁移清单", include_in_schema=False)
async def export_with_canvases(novel_id:int, layouts:dict[str,dict], _:AuthContext=Depends(require_team_access),
                               __:AuthContext=_EDITOR):
    return await transfer_plan(novel_id, layouts)


async def transfer_plan(novel_id, layouts=None):
    from models.novel import Novel
    from services.project_transfer.archive import ArchiveError
    from services.project_transfer.downloads import export_plan
    from services.project_transfer.snapshot import project_snapshot
    project = await Novel.get_or_none(id=novel_id)
    if project is None:
        raise HTTPException(404, "项目不存在")
    try:
        return ResponseSchema(data=export_plan(await project_snapshot(novel_id,browser_layouts=layouts), project.team_id))
    except ArchiveError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/import-project", summary="从迁移包导入新作品")
async def import_project(file: UploadFile = File(...), ctx: AuthContext = Depends(get_auth_context), _: AuthContext = _EDITOR):
    from pathlib import Path
    from xml.etree.ElementTree import ParseError
    from tortoise.exceptions import IntegrityError, ValidationError
    from config import settings
    from services.project_transfer.install import install_project
    ensure_project_creation_team(ctx)
    try:
        project = await install_project(file.file, media_root=Path(settings.MEDIA_PATH),
            exports_root=Path(settings.CHAPTER_EXPORT_PATH), team_id=ctx.team_id, user_id=ctx.user.id if ctx.user else None)
    except (ValueError, TypeError, KeyError, ParseError, ValidationError, IntegrityError) as exc:
        from services.project_transfer.archive import ArchiveError
        raise HTTPException(422, str(exc) if isinstance(exc, ArchiveError) else "作品包内容无效，未导入项目") from exc
    return ResponseSchema(data={"id": project.id, "name": project.name})


@router.put("/{novel_id}", summary="全量修改小说/剧本", response_model=ResponseSchema[NovelOut])
async def update_novel(
    novel_id: int,
    novel: NovelUpdate,
    _: AuthContext = Depends(require_team_access),
    __: AuthContext = _EDITOR,
):
    novels = await novel_controller.update(novel_id, novel)
    return ResponseSchema(data=novels)


@router.patch("/{novel_id}", summary="局部更新小说/剧本", response_model=ResponseSchema[NovelMetaOut])
async def patch_novel(
    novel_id: int,
    novel: NovelPatch,
    _: AuthContext = Depends(require_team_access),
    __: AuthContext = _EDITOR,
):
    novels = await novel_controller.patch(novel_id, novel)
    return ResponseSchema(data=novels)


@router.get(
    "", summary="获取小说/剧本列表", response_model=ResponseSchema[PaginationResponse[NovelBriefOut]]
)
async def get_novel_list(
    params: QueryParams = Depends(get_list_params),
    ctx: AuthContext = Depends(get_auth_context),
):
    novels = await novel_controller.list(
        params, NovelBriefOut, search_fields=['name', 'author'], team_id=ctx.team_id
    )
    return ResponseSchema(data=novels)


@router.get("/overview", summary="项目概览与当前制作进度", response_model=ResponseSchema[ProjectOverview])
async def get_project_overview(ctx: AuthContext = Depends(get_auth_context)):
    return ResponseSchema(data=await novel_controller.overview(ctx.team_id))


@router.get(
    "/{novel_id}/episodes",
    summary="获取单个项目的全部分集制作进度与成片概览",
    response_model=ResponseSchema[ProjectEpisodesOverview],
)
async def get_project_episodes_overview(
    novel_id: int,
    _: AuthContext = Depends(require_team_access),
):
    from services.project_episodes import load_project_episodes
    return ResponseSchema(data=await load_project_episodes(novel_id))


@router.get(
    "/{novel_id}/meta", summary="获取小说/剧本元信息（不含正文）", response_model=ResponseSchema[NovelMetaOut]
)
async def get_novel_meta(
    novel_id: int,
    _: AuthContext = Depends(require_team_access),
):
    return ResponseSchema(data=await novel_controller.meta(novel_id))


@router.get(
    "/{novel_id}", summary="获取小说/剧本详情", response_model=ResponseSchema[NovelOut]
)
async def get_novel(
    novel_id: int,
    _: AuthContext = Depends(require_team_access),
):
    novel = await novel_controller.get(novel_id)
    return ResponseSchema(data=novel)


@router.delete(
    "/{novel_id}", summary="删除一个小说/剧本", response_model=ResponseSchema
)
async def delete_novel(
    novel_id: int,
    ctx: AuthContext = Depends(require_team_access),
    __: AuthContext = _EDITOR,
):
    from models.novel import Novel
    from services.resource_permissions import ensure_resource_write
    await ensure_resource_write(ctx, [await Novel.get_or_none(id=novel_id)])
    await novel_controller.remove(novel_id)
    return ResponseSchema()


@router.post("/{novel_id}/split", summary="使用nlp智能拆分章节", response_model=ResponseSchema[NovelBriefOut])
@router.get("/{novel_id}/split", summary="使用nlp智能拆分章节（兼容）", response_model=ResponseSchema[NovelBriefOut])
async def split_novel(
    novel_id: int,
    ctx: AuthContext = Depends(require_team_access),
    __: AuthContext = _EDITOR,
):
    novel = await novel_controller.split(novel_id, ctx=ctx)
    return ResponseSchema(data=novel)


@router.post("/{novel_id}/analyze", summary="分析 Agent 项目", response_model=ResponseSchema[AiTaskOut])
async def analyze_novel(
    novel_id: int,
    bg: BackgroundTasks,
    cover_model_config_id: int | None = Query(default=None, gt=0),
    assistant_model_config_id: int | None = Query(default=None, gt=0),
    skill_id: int | None = Query(default=None, ge=0),
    ctx: AuthContext = Depends(require_team_access),
    _: AuthContext = _EDITOR,
):
    task = await novel_controller.analyze(
        novel_id,
        team_id=ctx.team_id,
        cover_model_config_id=cover_model_config_id,
        assistant_model_config_id=assistant_model_config_id,
        skill_id=skill_id,
        user_id=ctx.user.id if ctx.user else None,
    )
    bg.add_task(ai_task_executor.run, task)
    return ResponseSchema(data=task)


@router.post("/{novel_id}/cover", summary="生成项目封面", response_model=ResponseSchema[AiTaskOut])
async def generate_novel_cover(
    novel_id: int,
    bg: BackgroundTasks,
    model_config_id: int = Query(gt=0),
    ctx: AuthContext = Depends(require_team_access),
    _: AuthContext = _EDITOR,
):
    task = await novel_controller.analyze(
        novel_id, team_id=ctx.team_id, user_id=ctx.user.id if ctx.user else None,
        cover_model_config_id=model_config_id, cover_only=True,
    )
    bg.add_task(ai_task_executor.run, task)
    return ResponseSchema(data=task)


@router.get(
    "/{novel_id}/analysis",
    summary="获取最近一次 Agent 项目分析任务",
    response_model=ResponseSchema[AiTaskOut | None],
)
async def get_novel_analysis(
    novel_id: int,
    _: AuthContext = Depends(require_team_access),
):
    task = await novel_controller.latest_analysis(novel_id)
    return ResponseSchema(data=task)
