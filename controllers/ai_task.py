
from uuid import UUID

from fastapi import HTTPException

from auth.deps import AuthContext, auth_disabled
from models.ai_task import AiTask
from models.chapter import Chapter
from models.novel import Novel
from utils.enums import AiTaskTypeEnum

MAX_BATCH_TASK_IDS = 100


def _positive_int(raw: object) -> int | None:
    if isinstance(raw, bool) or raw is None:
        return None
    try:
        val = int(raw)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return val if val > 0 else None


class AiTaskController:
    """AI 任务控制器 - 仅对外暴露查询和取消。"""

    async def get(self, task_id: UUID) -> AiTask:
        task = await AiTask.get_or_none(id=task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="AiTask not found")
        from services.extraction.errors import describe_extraction_failure
        return await describe_extraction_failure(task)

    async def get_batch(self, task_ids: list[UUID], ctx: AuthContext) -> dict[str, AiTask]:
        unique_ids = list(dict.fromkeys(task_ids))
        if not unique_ids:
            return {}
        tasks = await AiTask.filter(id__in=unique_ids)
        if not tasks:
            return {}

        unrestricted = auth_disabled() or ctx.user is None or ctx.is_super_admin
        standard_tasks: list[AiTask] = []
        accessible: list[AiTask] = []

        for task in tasks:
            if task.task_type == AiTaskTypeEnum.creation_agent.value:
                from services.creation_agent.sessions import agent_sessions
                try:
                    await agent_sessions.for_task(task.id, ctx)
                    accessible.append(task)
                except HTTPException:
                    continue
            else:
                standard_tasks.append(task)

        if unrestricted:
            accessible.extend(standard_tasks)
        elif standard_tasks:
            unresolved_chapter_ids: set[int] = set()
            task_direct_novel: dict[UUID, int | None] = {}
            task_chapter: dict[UUID, int | None] = {}
            for task in standard_tasks:
                params = task.request_params or {}
                novel_id = _positive_int(params.get("novel_id"))
                chapter_id = _positive_int(params.get("chapter_id")) if novel_id is None else None
                task_direct_novel[task.id] = novel_id
                task_chapter[task.id] = chapter_id
                if chapter_id is not None:
                    unresolved_chapter_ids.add(chapter_id)

            chapter_to_novel: dict[int, int] = {}
            if unresolved_chapter_ids:
                rows = await Chapter.filter(id__in=unresolved_chapter_ids).values_list("id", "novel_id")
                chapter_to_novel = {int(cid): int(nid) for cid, nid in rows if nid is not None}

            task_novel: dict[UUID, int | None] = {}
            needed_novel_ids: set[int] = set()
            for task in standard_tasks:
                nid = task_direct_novel[task.id]
                if nid is None:
                    cid = task_chapter[task.id]
                    nid = chapter_to_novel.get(cid) if cid is not None else None
                task_novel[task.id] = nid
                if nid is not None:
                    needed_novel_ids.add(nid)

            allowed_novels: set[int] = set()
            if needed_novel_ids and ctx.team_id is not None:
                allowed_rows = await Novel.with_deleted().filter(
                    id__in=needed_novel_ids,
                    team_id=ctx.team_id,
                ).values_list("id", flat=True)
                allowed_novels = {int(nid) for nid in allowed_rows}

            for task in standard_tasks:
                nid = task_novel[task.id]
                if nid is None or nid in allowed_novels:
                    accessible.append(task)

        from services.extraction.errors import describe_extraction_failure
        result: dict[str, AiTask] = {}
        for task in accessible:
            described = await describe_extraction_failure(task)
            result[str(described.id)] = described
        return result

    async def cancel(self, task_id: UUID) -> AiTask:
        from services.task_cancellation import cancel_task
        return await cancel_task(task_id)


ai_task_controller = AiTaskController()
