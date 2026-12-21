from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query

from auth.deps import AuthContext, get_auth_context, require_roles, require_task_access
from controllers.ai_task import MAX_BATCH_TASK_IDS, ai_task_controller
from schemas.ai_task import AiTaskOut
from utils.messages import localized_message
from utils.response_format import ResponseSchema

router = APIRouter()

_EDITOR = Depends(require_roles("admin", "creator"))


@router.get(
    "/batch",
    summary="批量查询任务状态",
    response_model=ResponseSchema[dict[str, AiTaskOut]],
)
async def get_tasks_batch(
    ids: str = Query("", max_length=8192, description="逗号分隔的任务 UUID 列表"),
    ctx: AuthContext = Depends(get_auth_context),
):
    raw_tokens = [part.strip() for part in (ids or "").split(",") if part.strip()]
    unique_tokens = list(dict.fromkeys(raw_tokens))
    if len(unique_tokens) > MAX_BATCH_TASK_IDS:
        raise HTTPException(status_code=422, detail=localized_message("单次批量查询任务数量不能超过 100 个"))
    parsed_ids: list[UUID] = []
    for token in unique_tokens:
        try:
            parsed_ids.append(UUID(token))
        except ValueError:
            raise HTTPException(status_code=422, detail=localized_message("无效的任务 ID")) from None
    tasks = await ai_task_controller.get_batch(parsed_ids, ctx)
    return ResponseSchema(data=tasks)


@router.get(
    "/{task_id}", summary="查询任务状态", response_model=ResponseSchema[AiTaskOut]
)
async def get_task(
    task_id: UUID,
    _: AuthContext = Depends(require_task_access),
):
    task = await ai_task_controller.get(task_id)
    return ResponseSchema(data=task)


@router.post(
    "/{task_id}/cancel", summary="取消任务", response_model=ResponseSchema[AiTaskOut]
)
async def cancel_task(
    task_id: UUID,
    _: AuthContext = Depends(require_task_access),
    __: AuthContext = _EDITOR,
):
    task = await ai_task_controller.cancel(task_id)
    return ResponseSchema(data=task)


@router.post('/{task_id}/retry', summary='重置失败任务并继续未完成步骤', response_model=ResponseSchema[AiTaskOut])
async def retry_task(task_id: UUID, ctx: AuthContext = Depends(require_task_access), _: AuthContext = _EDITOR):
    from services.media_tasks import is_media_task, retry_media_task
    task = await ai_task_controller.get(task_id)
    if is_media_task(task.request_params):
        return ResponseSchema(data=await retry_media_task(task))
    from services.creation_agent.production_resume import resume_production
    return ResponseSchema(data=await resume_production(task_id, ctx))
