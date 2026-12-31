"""Creation-assistant application flows and private response projections."""

from services.creation_agent.authorization import pending_productions, public_run_input
from utils.messages import localized_message


from fastapi import HTTPException
from tortoise.functions import Min

from auth.deps import AuthContext, ensure_novel_access, require_roles
from models.ai_task import AiTask
from models.creation_agent import AgentConversation, AgentMessage, PromptChange, AgentSettings
from schemas.creation_agent import AgentConfiguration, AgentConversationOut, AgentRunOut, AgentRunRequest, PromptStatusRequest
from services.creation_agent.memory import creation_memory
from services.creation_agent.handler import authorize_run
from services.creation_agent.sessions import ACTIVE_STATUSES, agent_sessions, agent_configuration, agent_models
from services.creation_agent.tools import PromptEditService, PromptEditConflict
from services.creation_agent.changes import CreationChanges
from services.creation_agent.event_log import agent_event_log
from services.creation_agent.receipts import production_receipts_for, usage_summaries
from services.creation_agent.results import changes_by_message, message_changes, query_results
from services.creation_agent.activity import activity_for_messages, run_timing
from services.creation_agent.reliability import recovery_summary, recovery_summaries


def change_projection(change: PromptChange) -> dict:
    return {"id": change.id, "task_id": str(change.task_id), "changes": change.changes,
            "reverted_at": change.reverted_at, "created_at": change.created_at}


class CreationAgentController:
    async def prompt_status(self, novel_id: int, request: PromptStatusRequest, ctx: AuthContext):
        await ensure_novel_access(novel_id, ctx)
        await agent_sessions.validate_scope(novel_id, request)
        return await creation_memory.prompt_status(novel_id, request)

    async def configuration(self):
        return await agent_configuration()

    async def update_configuration(self, body: AgentConfiguration):
        await AgentSettings.update_or_create(id=1, defaults={"configuration": body.model_dump()})
        return body

    async def capabilities(self, novel_id: int, ctx: AuthContext):
        await ensure_novel_access(novel_id, ctx)
        limits = await agent_configuration()
        try:
            await require_roles('admin', 'creator')(ctx)
            can_write = True
        except HTTPException:
            can_write = False
        models = await agent_models(ctx)
        return {"enabled": bool(models), "can_write": can_write, "max_targets": limits.max_targets,
                "models": [{"id": item.id, "name": item.name, "model": item.model, "concurrency": item.concurrency,
                            "pricing": item.pricing, "group_id": item.group_id, "group_key": item.group_key,
                            "group_name": item.group_name, "group_multiplier": item.group_multiplier,
                            "group_description": item.group_description, "is_default": bool(item.is_default),
                            "sort_order": item.sort_order, "popularity_tag": item.popularity_tag} for item in models]}

    async def conversations(self, novel_id: int, ctx: AuthContext, *, deleted: bool = False):
        await ensure_novel_access(novel_id, ctx)
        rows = await AgentConversation.filter(novel_id=novel_id, created_by=ctx.user.id if ctx.user else None,
            deleted_at__isnull=not deleted).order_by('-deleted_at' if deleted else '-updated_at', '-id').limit(30)
        if not rows:
            return []
        first_messages = await AgentMessage.filter(conversation_id__in=[row.id for row in rows], role='user').annotate(
            first_id=Min('id')).group_by('conversation_id').values('first_id')
        messages = await AgentMessage.filter(id__in=[item['first_id'] for item in first_messages]).values('conversation_id', 'content')
        titles = {item['conversation_id']: ' '.join(item['content'].split())[:40] for item in messages}
        return [AgentConversationOut.model_validate(row).model_copy(update={'title': titles.get(row.id) or '新会话'}) for row in rows]

    async def create(self, novel_id: int, ctx: AuthContext):
        return await agent_sessions.create(novel_id, ctx)

    async def delete_conversation(self, conversation_id: int, ctx: AuthContext):
        await agent_sessions.set_deleted(conversation_id, ctx, deleted=True)

    async def restore_conversation(self, conversation_id: int, ctx: AuthContext):
        return await agent_sessions.set_deleted(conversation_id, ctx, deleted=False)

    async def submit(self, conversation_id: int, request: AgentRunRequest, ctx: AuthContext):
        conversation = await agent_sessions.get(conversation_id, ctx)
        return await agent_sessions.submit(conversation, request, ctx)

    async def snapshot(self, task_id, ctx: AuthContext) -> AgentRunOut:
        conversation, assistant = await agent_sessions.for_task(task_id, ctx)
        task = await AiTask.get(id=task_id)
        events = (await agent_event_log.load_projection_many([assistant]))[assistant.id]
        changes = await message_changes(assistant, conversation.novel_id, events)
        assistant.task = task
        production = await production_receipts_for([task])
        activity = await activity_for_messages([assistant], {assistant.id: events}, production)
        return AgentRunOut(background=bool(task.request_params.get('background')), recovery=await recovery_summary(task), activity=activity[assistant.id], **run_timing(task, production[str(task.id)]), pending_production=(await pending_productions([task]))[str(task.id)],
            production=production[str(task.id)], task_id=task.id, conversation_id=conversation.id, status=task.status,
            content=assistant.content, error_message=task.error_message,
            changes=[change_projection(change) for change in changes], usage=(await usage_summaries([assistant]))[assistant.id],
            event_count=await agent_event_log.size(assistant), query_results=query_results(events))

    async def messages(self, conversation_id: int, ctx: AuthContext, before: int | None):
        conversation = await agent_sessions.get(conversation_id, ctx)
        query = AgentMessage.filter(conversation=conversation)
        if before is not None:
            query = query.filter(id__lt=before)
        rows = await query.order_by('-id').select_related('task').limit(50)
        visible = [row for row in rows if not (row.run_input or {}).get("internal_production_step")
                   and not row.task.request_params.get('story_recheck_id')]
        assistants = [row for row in visible if row.role == 'assistant']
        events = await agent_event_log.load_projection_many(assistants)
        changes = await changes_by_message(assistants, conversation.novel_id, events)
        usages = await usage_summaries(assistants)
        pending = await pending_productions([row.task for row in assistants])
        production = await production_receipts_for([row.task for row in assistants])
        activity = await activity_for_messages(assistants, events, production)
        recovery = await recovery_summaries([row.task for row in assistants])
        return {"items": [{"id": row.id, "role": row.role, "content": row.content,
                           "attachments": ((row.run_input or {}).get("attachments") or []) if row.role == 'user' else [],
                           "recovery": recovery.get(str(row.task_id)) if row.role == 'assistant' else None,
                           "task_id": str(row.task_id), "status": row.task.status,
                           "created_at": row.created_at,
                           **run_timing(row.task, production.get(str(row.task_id), [])),
                           "activity": activity.get(row.id, []),
                           "changes": [change_projection(change) for change in changes.get(row.id, [])],
                           "query_results": query_results(events[row.id]) if row.role == 'assistant' else [],
                           "usage": usages.get(row.id, {}) if row.role == 'assistant' else {},
                           "pending_production": pending.get(str(row.task_id)) if row.role == 'assistant' else None,
                           "production": production.get(str(row.task_id), []) if row.role == 'assistant' else []}
                          for row in reversed(visible)],
                "next_before": rows[-1].id if len(rows) == 50 else None}

    async def stop(self, task_id, ctx: AuthContext):
        await agent_sessions.for_task(task_id, ctx)
        await require_roles('admin', 'creator')(ctx)
        from controllers.ai_task import ai_task_controller
        task = await AiTask.get(id=task_id)
        if task.status in ACTIVE_STATUSES:
            await ai_task_controller.cancel(task_id)
        return await self.snapshot(task_id, ctx)

    async def undo(self, change_id: int, ctx: AuthContext):
        change = await PromptChange.get_or_none(id=change_id)
        if change is None:
            raise HTTPException(404, localized_message('修改记录不存在'))
        await agent_sessions.for_task(change.task_id, ctx)
        await require_roles('admin', 'creator')(ctx)
        task = await AiTask.get(id=change.task_id)
        user_message = await AgentMessage.get(task=task, role='user')
        request = AgentRunRequest.model_validate(public_run_input(user_message.run_input))
        limits = AgentConfiguration.model_validate(task.request_params['agent_configuration'])
        async def check():
            await authorize_run(task.request_params)
        if any('operation' in item for item in change.changes):
            service = CreationChanges(novel_id=change.novel_id, task_id=task.id, request=request,
                max_batch_size=limits.max_targets, authorization_check=check)
        else:
            service = PromptEditService(novel_id=change.novel_id, task_id=task.id,
                allowed_targets={(target.kind, target.id) for target in request.targets}, max_batch_size=limits.max_targets,
                authorization_check=check)
        try:
            result = await service.undo(change_id)
        except PromptEditConflict as exc:
            raise HTTPException(409, str(exc)) from None
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        return change_projection(result)


creation_agent_controller = CreationAgentController()
