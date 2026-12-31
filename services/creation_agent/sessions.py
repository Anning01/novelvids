"""Private conversations and atomic admission into the existing task executor."""

from utils.messages import localized_message

import hashlib
import json
import re
from datetime import datetime, timezone

from fastapi import HTTPException
from tortoise.transactions import in_transaction
from tortoise.expressions import F

from auth.deps import AuthContext, ensure_novel_access, require_roles
from models.ai_task import AiTask
from models.asset import Asset
from models.asset_variant import AssetVariant
from models.chapter import Chapter
from models.creation_agent import AgentConversation, AgentMessage, AgentSettings
from models.novel import Novel
from models.scene import Scene
from schemas.creation_agent import AgentConfiguration, AgentRunRequest, PromptStatusRequest, stored_agent_configuration
from services.ai_task_executor import ai_task_executor
from services.model_resolution import resolve_scope_configs
from utils.enums import AiTaskTypeEnum, TaskStatusEnum


ACTIVE_STATUSES = (TaskStatusEnum.pending.value, TaskStatusEnum.queued.value, TaskStatusEnum.running.value)


async def agent_configuration() -> AgentConfiguration:
    row = await AgentSettings.get_or_none(id=1)
    return stored_agent_configuration(row.configuration if row else None)


async def agent_models(ctx: AuthContext):
    return await resolve_scope_configs(AiTaskTypeEnum.creation_agent.value, ctx.team_id,
        capability_filter=lambda config: config.supports_tool_calls)


async def chapter_extraction_from_chat(conversation, request, ctx):
    if (request.write_scope != 'chapter' or not request.chapter_id or request.targets
            or getattr(request, 'attachments', None)
            or request.production_intents or request.plan_confirmation or request.resume_from_task_id):
        return None
    command = request.message.casefold().strip().rstrip('。！!.').strip()
    explicit = re.fullmatch(r'(?:请)?(?:帮我)?(?:再|重新|再次)?提取(?:一次)?(?:本[章集]的?)?(?:全部|所有)?资产(?:一次)?', command)
    explicit = bool(explicit or command in {'extract assets', 'extract chapter assets', 'extract assets again'})
    if not explicit and command not in {'再提取一次', '重新提取', '再次提取', '重新提取一次', '再执行一次', '再试一次', '重试', 'try again', 'retry'}:
        return None

    last = await AgentMessage.filter(conversation=conversation, role='user').select_related('task').order_by('-id').first()
    prior = {}
    if last and last.task.task_type == AiTaskTypeEnum.extraction and last.task.status in (3, 4, 5):
        params = last.task.request_params
        if (params.get('chapter_id') == request.chapter_id and params.get('team_id') == ctx.team_id
                and not params.get('origin_run_id')):
            prior = params
    if not explicit and not prior:
        return None

    from controllers.chapter import chapter_controller
    return await chapter_controller.extract(request.chapter_id, conversation_id=conversation.id,
        user_id=ctx.user.id if ctx.user else None, team_id=ctx.team_id,
        assistant_model_config_id=request.model_config_id or prior.get('assistant_model_config_id'),
        skill_id=prior.get('creative_method', {}).get('id'), require_new_task=True)


class AgentSessions:
    async def create(self, novel_id: int, ctx: AuthContext) -> AgentConversation:
        return await self._project_conversation(novel_id, ctx, reuse=False)

    async def default(self, novel_id: int, ctx: AuthContext, conversation_id: int | None = None) -> AgentConversation:
        if conversation_id is not None:
            conversation = await self.get(conversation_id, ctx)
            if conversation.novel_id != novel_id:
                raise HTTPException(404, localized_message('会话不属于当前项目'))
            return conversation
        return await self._project_conversation(novel_id, ctx, reuse=True)

    async def _project_conversation(self, novel_id: int, ctx: AuthContext, *, reuse: bool) -> AgentConversation:
        await ensure_novel_access(novel_id, ctx)
        async with in_transaction() as connection:
            await Novel.filter(id=novel_id).using_db(connection).update(updated_at=F('updated_at'))
            novel = await Novel.get_or_none(id=novel_id).using_db(connection)
            if novel is None:
                raise HTTPException(404, localized_message('项目不存在'))
            owner = ctx.user.id if ctx.user else None
            if reuse:
                conversation = await AgentConversation.filter(novel_id=novel_id, created_by=owner,
                    team_id=novel.team_id, deleted_at__isnull=True).using_db(connection).order_by('-updated_at', '-id').first()
                if conversation is not None:
                    return conversation
            return await AgentConversation.create(novel=novel, created_by=owner, team_id=novel.team_id, using_db=connection)

    async def get(self, conversation_id: int, ctx: AuthContext, *, include_deleted: bool = False, include_deleted_project: bool = False) -> AgentConversation:
        query = AgentConversation.filter(id=conversation_id, created_by=ctx.user.id if ctx.user else None)
        conversation = await (query if include_deleted else query.filter(deleted_at__isnull=True)).first()
        if conversation is None:
            raise HTTPException(404, localized_message('会话不存在'))
        await ensure_novel_access(conversation.novel_id, ctx, include_deleted=include_deleted_project)
        return conversation

    async def set_deleted(self, conversation_id: int, ctx: AuthContext, *, deleted: bool) -> AgentConversation:
        conversation = await self.get(conversation_id, ctx, include_deleted=True)
        async with in_transaction() as connection:
            # Same row lock as submit: a concurrent run cannot be admitted after removal.
            await AgentConversation.filter(id=conversation.id).using_db(connection).update(updated_at=F('updated_at'))
            current = await AgentConversation.get(id=conversation.id).using_db(connection)
            if deleted and current.active_task_id and await AiTask.filter(
                id=current.active_task_id, status__in=ACTIVE_STATUSES).using_db(connection).exists():
                raise HTTPException(409, localized_message('会话正在运行，请先停止后再删除'))
            if (current.deleted_at is not None) != deleted:
                current.deleted_at = datetime.now(timezone.utc) if deleted else None
                await current.save(using_db=connection, update_fields=['deleted_at'])
            return current

    async def for_task(self, task_id, ctx: AuthContext) -> tuple[AgentConversation, AgentMessage]:
        message = await AgentMessage.get_or_none(task_id=task_id, role="assistant")
        if message is None:
            raise HTTPException(404, localized_message('运行不存在'))
        return await self.get(message.conversation_id, ctx, include_deleted_project=True), message

    async def validate_scope(self, novel_id: int, request: AgentRunRequest | PromptStatusRequest) -> None:
        if request.chapter_id and not await Chapter.filter(id=request.chapter_id, novel_id=novel_id).exists():
            raise HTTPException(404, localized_message('章节不存在'))
        for target in [*request.targets, *getattr(request, "focus_targets", ())]:
            if target.kind == "scene":
                query = Scene.filter(id=target.id, chapter__novel_id=novel_id)
            elif target.kind == "asset":
                query = Asset.filter(id=target.id, novel_id=novel_id)
            else:
                query = AssetVariant.filter(id=target.id, asset__novel_id=novel_id)
            if not await query.exists():
                raise HTTPException(404, localized_message('当前项目内不存在该目标'))

    async def submit(self, conversation: AgentConversation, request: AgentRunRequest, ctx: AuthContext) -> AiTask:
        conversation = await self.get(conversation.id, ctx)
        await require_roles("admin", "creator")(ctx)
        recovery = None
        if request.resume_from_task_id:
            from models.agent_operation import AgentOperation
            if not await AgentMessage.filter(task_id=request.resume_from_task_id, conversation_id=conversation.id, role='user').exists():
                raise HTTPException(404, '当前会话不存在该任务')
            resumed = await AgentOperation.get_or_none(task_id=request.resume_from_task_id, key='recovery:resumed', state='completed')
            if resumed:
                return await AiTask.get(id=resumed.result['task_id'])
            from services.creation_agent.run_recovery import resume_source
            recovery = await resume_source(conversation, request.resume_from_task_id)
            if recovery[0].request_params.get('user_id') != (ctx.user.id if ctx.user else None) or recovery[0].request_params.get('team_id') != ctx.team_id:
                raise HTTPException(403, '只能在原团队中恢复自己的任务')
            request = recovery[2].model_copy(update={'request_id': request.request_id,
                'resume_from_task_id': request.resume_from_task_id})
        configuration = await agent_configuration()
        if len(request.targets) > configuration.max_targets:
            raise HTTPException(422, localized_message('选中目标超过本次运行上限'))
        await self.validate_scope(conversation.novel_id, request)
        models = await agent_models(ctx)
        payload = request.model_dump(mode="json")
        if request.resume_from_task_id is None:
            payload.pop('resume_from_task_id', None)
        if request.plan_confirmation is None:
            payload.pop('plan_confirmation', None)
        if not request.focus_targets:
            payload.pop('focus_targets', None)
        if not request.attachments:
            payload.pop('attachments', None)
        if request.workspace_context is None:
            payload.pop('workspace_context', None)
        if 'write_scope' not in request.model_fields_set:
            # Older clients retain their original selected-prompt contract.
            payload.pop('write_scope', None)
        digest = hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        async with in_transaction() as connection:
            # A row write serializes admission on SQLite as well as PostgreSQL.
            await AgentConversation.filter(id=conversation.id).using_db(connection).update(updated_at=datetime.now(timezone.utc))
            current = await AgentConversation.get(id=conversation.id).using_db(connection)
            if current.deleted_at is not None:
                raise HTTPException(404, localized_message('会话已删除，请先恢复后继续'))
            previous = await AgentMessage.filter(conversation=current, request_id=request.request_id, role="user").using_db(connection).first()
            if previous:
                if previous.request_hash != digest:
                    raise HTTPException(409, localized_message('同一请求标识不能对应不同内容'))
                return await AiTask.get(id=previous.task_id).using_db(connection)
            if recovery:
                from models.agent_operation import AgentOperation
                resumed = await AgentOperation.get_or_none(task_id=request.resume_from_task_id, key='recovery:resumed', state='completed')
                if resumed:
                    return await AiTask.get(id=resumed.result['task_id'])
            if current.active_task_id and await AiTask.filter(id=current.active_task_id, status__in=ACTIVE_STATUSES).using_db(connection).exists():
                raise HTTPException(409, localized_message('当前会话仍在执行，请等待完成或停止后继续'))
            extraction = await chapter_extraction_from_chat(current, request, ctx)
            if extraction:
                from services.creation_agent.skill_execution import require_workflow_model
                chosen, _ = await require_workflow_model(extraction.request_params)
                return await self._record_run(current, extraction, request, payload, digest, chosen, connection)
            chosen_id = recovery[0].request_params['model_config_id'] if recovery else request.model_config_id
            chosen = next((model for model in models if chosen_id is None or model.id == chosen_id), None)
            if chosen is None:
                raise HTTPException(422, localized_message('请配置已启用且支持工具调用的创作助手模型'))
            if recovery and chosen.id != recovery[0].request_params['model_config_id']:
                raise HTTPException(409, '恢复任务必须使用原模型')
            if recovery:
                from services.creation_agent.run_recovery import resume_source
                recovery = await resume_source(current, request.resume_from_task_id)
            plan = None
            if request.plan_confirmation:
                from services.creation_agent.plans import confirmed_plan
                from models.agent_operation import AgentOperation
                if not await AgentMessage.filter(task_id=request.plan_confirmation.task_id,
                        conversation_id=current.id, role='user').using_db(connection).exists():
                    raise HTTPException(404, localized_message('当前会话不存在该创作方案'))
                confirmed = await AgentOperation.get_or_none(task_id=request.plan_confirmation.task_id,
                    key='creation:confirmed', state='completed').using_db(connection)
                if confirmed:
                    if confirmed.result['revision'] != request.plan_confirmation.revision:
                        raise HTTPException(409, localized_message('方案版本已变化'))
                    return await AiTask.get(id=confirmed.result['task_id']).using_db(connection)
                plan = await confirmed_plan(current, request.plan_confirmation)
            from services.creation_agent.skill_execution import prepare_workflow
            workflow = await prepare_workflow({
                "novel_id": conversation.novel_id, "conversation_id": conversation.id,
                "team_id": ctx.team_id, "user_id": ctx.user.id if ctx.user else None,
                "model_config_id": chosen.id, "assistant_model_config_id": chosen.id, "agent_configuration": configuration.model_dump(),
                "agent_runtime": recovery[0].request_params.get("agent_runtime", "pydantic_ai") if recovery else configuration.runtime,
            })
            if recovery:
                original, source, _, _, root = recovery
                workflow = {**original.request_params, 'instruction_message_id': source.id,
                    'recovery_root_task_id': root, 'resumed_from_task_id': str(original.id)}
                workflow.pop('task_id', None)
                workflow.pop('submission_id', None)
                workflow.pop('submission_hash', None)
            if plan:
                workflow.update(operation='creation_plan', creation_plan_id=str(request.plan_confirmation.task_id),
                    instruction_message_id=plan.source_message_id)
            task = await ai_task_executor.submit(AiTaskTypeEnum.creation_agent, workflow, db_connection=connection)
            task.request_params = {**task.request_params, "task_id": str(task.id)}
            if plan:
                task.request_params['creation_run_id'] = str(task.id)
                await AgentOperation.create(task_id=request.plan_confirmation.task_id, key='creation:confirmed',
                    state='completed', result={'task_id': str(task.id), 'revision': request.plan_confirmation.revision}, using_db=connection)
            await task.save(using_db=connection, update_fields=["request_params"])
            if recovery:
                from services.creation_agent.run_recovery import copy_planning_receipts
                await copy_planning_receipts(recovery[3], task)
                await AgentOperation.create(task_id=request.resume_from_task_id, key='recovery:resumed',
                    state='completed', result={'task_id': str(task.id)})
            return await self._record_run(current, task, request, payload, digest, chosen, connection)

    @staticmethod
    async def _record_run(current, task, request, payload, digest, chosen, connection):
        await AgentMessage.create(conversation=current, task=task, request_id=request.request_id,
            request_hash=digest, role="user", content=request.message, run_input=payload, using_db=connection)
        await AgentMessage.create(conversation=current, task=task, request_id=request.request_id,
            request_hash=digest, role="assistant", model_snapshot={
                "id": chosen.id, "name": chosen.name, "model": chosen.model,
                "scope": chosen.scope, "pricing": chosen.pricing,
                "image_model_type": None, "video_model_type": None,
            }, using_db=connection)
        await AgentConversation.filter(id=current.id).using_db(connection).update(active_task_id=task.id)
        return task


agent_sessions = AgentSessions()
