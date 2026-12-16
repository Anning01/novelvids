from api._production_request import production_request

from utils.messages import localized_message
from fastapi.responses import Response
from fastapi import APIRouter, Depends, BackgroundTasks, HTTPException, Query

from auth.deps import (
    AuthContext,
    ensure_novel_access,
    get_auth_context,
    require_roles,
    require_scene_access,
)
from controllers.scene import scene_controller
from models.chapter import Chapter
from models.scene import Scene
from schemas.scene import (
    ChapterPromptOptimization,
    SceneBriefOut,
    SceneArchiveChange,
    SceneCreate,
    SceneGenerateCreate,
    SceneOut,
    ScenePatch,
    ScenePromptOptimization,
    SceneUpdate,
    StoryboardStrategyOut,
)
from schemas.ai_task import AiTaskOut
from schemas.storyboard_sheet import SheetEditRequest, SheetRestoreRequest
from services.ai_task_executor import ai_task_executor
from utils.page import QueryParams, get_list_params
from utils.response_format import PaginationResponse, ResponseSchema
from services.storyboard.strategies import storyboard_strategy_factory
from services.creation_objects import CreationObjects
from controllers._creation import creation_write

router = APIRouter(dependencies=[Depends(production_request)])

_EDITOR = Depends(require_roles("admin", "creator"))


@router.post('/{scene_id}/restore', summary='恢复已移除分镜', response_model=ResponseSchema[SceneOut])
async def restore_scene(scene_id: int, ctx: AuthContext = Depends(get_auth_context), _: AuthContext = _EDITOR):
    scene = await Scene.with_deleted().filter(id=scene_id).prefetch_related('chapter').first()
    if scene is None:
        raise HTTPException(404, localized_message('分镜不存在'))
    await ensure_novel_access(scene.chapter.novel_id, ctx)
    async with creation_write(scene.chapter.novel_id):
        restored = await CreationObjects(scene.chapter.novel_id).restore('scene', scene.id)
    await restored.fetch_related('assets')
    return ResponseSchema(data=restored)


async def _ensure_chapter_team_access(chapter_id: int, ctx: AuthContext) -> None:
    chapter = await Chapter.get_or_none(id=chapter_id)
    if chapter is None:
        raise HTTPException(status_code=404, detail=localized_message('章节不存在'))
    await ensure_novel_access(chapter.novel_id, ctx)


@router.post('/chapter/{chapter_id}/archive-history', summary='移除或恢复本集画布分镜', response_model=ResponseSchema[list[SceneOut]])
async def change_scene_archive(chapter_id: int, change: SceneArchiveChange,
                               ctx: AuthContext = Depends(get_auth_context), _: AuthContext = _EDITOR):
    await _ensure_chapter_team_access(chapter_id, ctx)
    return ResponseSchema(data=await scene_controller.change_archive(chapter_id, change))


@router.post("/generate/", summary="AI生成分镜", response_model=ResponseSchema[AiTaskOut])
async def generate_scene(
    generate_data: SceneGenerateCreate,
    background_tasks: BackgroundTasks,
    ctx: AuthContext = Depends(get_auth_context),
    _: AuthContext = _EDITOR,
):
    """提交分镜生成任务，返回任务记录供前端轮询"""
    await _ensure_chapter_team_access(generate_data.chapter_id, ctx)
    task = await scene_controller.generate(
        generate_data.chapter_id,
        replace_existing=generate_data.replace_existing,
        assistant_model_config_id=generate_data.assistant_model_config_id,
        skill_id=generate_data.skill_id,
        sheet_model_config_id=generate_data.sheet_model_config_id,
        generate_blocking_maps=generate_data.generate_blocking_maps if 'generate_blocking_maps' in generate_data.model_fields_set else None,
        video_model_config_id=generate_data.video_model_config_id,
        shot_duration_max=generate_data.shot_duration_max,
        auto_optimize_video_prompts=generate_data.auto_optimize_video_prompts,
        team_id=ctx.team_id,
        user_id=ctx.user.id if ctx.user else None,
    )
    background_tasks.add_task(ai_task_executor.run, task)
    return ResponseSchema(data=task)


@router.get(
    "/strategies",
    summary="获取可用分镜策略",
    response_model=ResponseSchema[list[StoryboardStrategyOut]],
)
async def get_storyboard_strategies(
    _: AuthContext = Depends(get_auth_context),
):
    default_key = storyboard_strategy_factory.default.key
    strategies = [
        StoryboardStrategyOut(
            key=strategy.key,
            name=strategy.name,
            description=strategy.description,
            is_default=strategy.key == default_key,
        )
        for strategy in storyboard_strategy_factory.list()
    ]
    return ResponseSchema(data=strategies)


@router.post("/", summary="手动创建分镜", response_model=ResponseSchema[SceneOut])
async def create_scene(
    scene: SceneCreate,
    ctx: AuthContext = Depends(get_auth_context),
    _: AuthContext = _EDITOR,
):
    await _ensure_chapter_team_access(scene.chapter_id, ctx)
    task = await scene_controller.create(scene)
    return ResponseSchema(data=task)


@router.post("/{scene_id}/insert-after", summary="在指定分镜后添加分镜", response_model=ResponseSchema[SceneOut])
async def insert_scene_after(
    scene_id: int,
    _: AuthContext = Depends(require_scene_access),
    __: AuthContext = _EDITOR,
):
    scene = await scene_controller.insert_after(scene_id)
    return ResponseSchema(data=scene)


@router.put("/{scene_id}", summary="全量修改分镜", response_model=ResponseSchema[SceneOut])
async def update_scene(
    scene_id: int,
    scene: SceneUpdate,
    _: AuthContext = Depends(require_scene_access),
    __: AuthContext = _EDITOR,
):
    scenes = await scene_controller.update(scene_id, scene)
    return ResponseSchema(data=scenes)


@router.patch("/{scene_id}", summary="局部更新分镜", response_model=ResponseSchema[SceneOut])
async def patch_scene(
    scene_id: int,
    scene: ScenePatch,
    _: AuthContext = Depends(require_scene_access),
    __: AuthContext = _EDITOR,
):
    scenes = await scene_controller.patch(scene_id, scene)
    return ResponseSchema(data=scenes)


@router.post("/chapter/{chapter_id}/optimize-prompts", response_model=ResponseSchema[AiTaskOut])
async def optimize_chapter_prompts(chapter_id: int, body: ChapterPromptOptimization,
        ctx: AuthContext = Depends(get_auth_context), _: AuthContext = _EDITOR):
    from services.storyboard.prompt_batch import submit_batch
    await _ensure_chapter_team_access(chapter_id, ctx)
    # The production worker picks up committed tasks, including after a restart.
    return ResponseSchema(data=await submit_batch(chapter_id, body, ctx))


@router.get("/chapter/{chapter_id}/optimize-prompts/latest", response_model=ResponseSchema[AiTaskOut | None])
async def latest_prompt_batch(chapter_id: int, ctx: AuthContext = Depends(get_auth_context)):
    from services.storyboard.prompt_batch import latest_batch
    await _ensure_chapter_team_access(chapter_id, ctx)
    return ResponseSchema(data=await latest_batch(chapter_id, ctx))


@router.post("/{scene_id}/optimize-prompt", summary="按所选视频模型优化分镜提示词", response_model=ResponseSchema[AiTaskOut])
async def optimize_scene_prompt(scene_id: int, body: ScenePromptOptimization, bg: BackgroundTasks,
                                ctx: AuthContext = Depends(require_scene_access), _: AuthContext = _EDITOR):
    from services.storyboard.prompt_optimization import submit_prompt_optimization
    task = await submit_prompt_optimization(scene_id, body, ctx)
    bg.add_task(ai_task_executor.run, task)
    return ResponseSchema(data=task)


@router.get("/{scene_id}/blocking-map.svg", summary="查看分镜空间定位图", response_class=Response,
            responses={200: {"content": {"image/svg+xml": {}}}})
async def scene_blocking_map(scene_id: int, _: AuthContext = Depends(require_scene_access)):
    from services.storyboard.blocking_staging import render_scene_svg
    scene = await Scene.get_or_none(id=scene_id)
    params = (scene.prompt_params or {}) if scene else {}
    from services.storyboard.blocking_reference import drawable_plan, has_drawable_plan
    if not has_drawable_plan(params):
        raise HTTPException(404, detail=localized_message("此分镜没有空间定位图"))
    plan = drawable_plan(params)
    if plan is None:
        raise HTTPException(422, detail=localized_message("空间定位图数据无效"))
    return Response(render_scene_svg(scene, plan), media_type="image/svg+xml")


@router.post("/{scene_id}/blocking-map", summary="生成本镜空间定位图", response_model=ResponseSchema[AiTaskOut])
async def generate_scene_blocking_map(
    scene_id: int,
    background_tasks: BackgroundTasks,
    assistant_model_config_id: int | None = Query(default=None, gt=0),
    ctx: AuthContext = Depends(get_auth_context),
    _: AuthContext = Depends(require_scene_access),
    __: AuthContext = _EDITOR,
):
    from services.storyboard.blocking_plans import submit_blocking_map
    task = await submit_blocking_map(
        scene_id,
        assistant_model_config_id=assistant_model_config_id,
        team_id=ctx.team_id,
        user_id=ctx.user.id if ctx.user else None,
    )
    background_tasks.add_task(ai_task_executor.run, task)
    return ResponseSchema(data=task)


@router.post("/chapter/{chapter_id}/blocking-maps", summary="整集补齐空间定位图", response_model=ResponseSchema[AiTaskOut | None])
async def generate_chapter_blocking_maps(
    chapter_id: int,
    background_tasks: BackgroundTasks,
    assistant_model_config_id: int | None = Query(default=None, gt=0),
    ctx: AuthContext = Depends(get_auth_context),
    _: AuthContext = _EDITOR,
):
    from services.storyboard.blocking_plans import submit_chapter_blocking_maps
    await _ensure_chapter_team_access(chapter_id, ctx)
    task = await submit_chapter_blocking_maps(
        chapter_id,
        assistant_model_config_id=assistant_model_config_id,
        team_id=ctx.team_id,
        user_id=ctx.user.id if ctx.user else None,
    )
    if task is not None:
        background_tasks.add_task(ai_task_executor.run, task)
    return ResponseSchema(data=task)


@router.get(
    "", summary="获取分镜列表", response_model=ResponseSchema[PaginationResponse[SceneBriefOut]]
)
async def get_scene_list(
    params: QueryParams = Depends(get_list_params),
    ctx: AuthContext = Depends(get_auth_context),
):
    base_query = None
    if ctx.team_id is not None:
        base_query = Scene.filter(chapter__novel__team_id=ctx.team_id)
    scenes = await scene_controller.list(params, SceneBriefOut, base_query=base_query)
    return ResponseSchema(data=scenes)


@router.get(
    "/{scene_id}", summary="获取分镜详情", response_model=ResponseSchema[SceneOut]
)
async def get_scene(
    scene_id: int,
    _: AuthContext = Depends(require_scene_access),
):
    scene = await scene_controller._get_with_assets(scene_id)
    return ResponseSchema(data=scene)


@router.delete(
    "/{scene_id}", summary="删除一个分镜", response_model=ResponseSchema
)
async def delete_scene(
    scene_id: int,
    _: AuthContext = Depends(require_scene_access),
    __: AuthContext = _EDITOR,
):
    await scene_controller.remove(scene_id)
    return ResponseSchema()


@router.post('/chapter/{chapter_id}/storyboard-sheets', summary='整集补齐线稿故事版', response_model=ResponseSchema[list[str]])
async def generate_chapter_sheets(chapter_id: int, model_config_id: int = Query(gt=0),
                                  ctx: AuthContext = Depends(get_auth_context), _: AuthContext = _EDITOR):
    from uuid import uuid4
    from services.creation_agent.submissions import submission
    from services.storyboard.sheets import enqueue_chapter_sheets
    await _ensure_chapter_team_access(chapter_id, ctx)
    batch_id = (submission.get() or {}).get("submission_id") or uuid4()
    ids = await enqueue_chapter_sheets(chapter_id, None, model_config_id, ctx.team_id,
                                       ctx.user.id if ctx.user else None, batch_id=batch_id)
    return ResponseSchema(data=ids)


@router.post('/{scene_id}/storyboard-sheet', response_model=ResponseSchema[AiTaskOut], summary='生成本镜线稿故事版')
async def generate_storyboard_sheet(scene_id: int, background_tasks: BackgroundTasks, model_config_id: int = Query(gt=0),
    ctx: AuthContext = Depends(get_auth_context), _: AuthContext = Depends(require_scene_access), __: AuthContext = _EDITOR):
    from services.storyboard.sheets import submit_sheet
    task = await submit_sheet(scene_id, model_config_id=model_config_id, team_id=ctx.team_id, user_id=ctx.user.id if ctx.user else None)
    background_tasks.add_task(ai_task_executor.run, task)
    return ResponseSchema(data=task)


@router.get('/{scene_id}/storyboard-sheet/history', response_model=ResponseSchema)
async def storyboard_sheet_history(scene_id: int, _: AuthContext = Depends(require_scene_access)):
    from services.storyboard.sheet_history import sheet_history
    return ResponseSchema(data=await sheet_history(scene_id))


@router.post('/{scene_id}/storyboard-sheet/edit', response_model=ResponseSchema[AiTaskOut])
async def edit_storyboard_sheet(scene_id: int, payload: SheetEditRequest, background_tasks: BackgroundTasks,
    ctx: AuthContext = Depends(get_auth_context), _: AuthContext = Depends(require_scene_access), __: AuthContext = _EDITOR):
    from services.storyboard.sheets import submit_sheet_edit
    task = await submit_sheet_edit(scene_id, payload, team_id=ctx.team_id, user_id=ctx.user.id if ctx.user else None)
    background_tasks.add_task(ai_task_executor.run, task)
    return ResponseSchema(data=task)


@router.post('/{scene_id}/storyboard-sheet/restore', response_model=ResponseSchema[SceneOut])
async def restore_storyboard_sheet(scene_id: int, payload: SheetRestoreRequest,
    _: AuthContext = Depends(require_scene_access), __: AuthContext = _EDITOR):
    from services.storyboard.sheet_history import restore_sheet
    scene = await restore_sheet(scene_id, payload)
    await scene.fetch_related('assets')
    return ResponseSchema(data=scene)
