"""Direct image modification & generation tool with input-image reference preservation."""

from uuid import UUID, uuid5

from schemas.creation_agent import AgentTarget
from schemas.creation_objects import CreationChangeSet
from services.creation_agent.operation_receipts import execute_step
from services.creation_agent.sheet_tools import edit_sheet
from services.creation_agent.skill_execution import current_execution
from services.creation_agent.submissions import submission
from services.video_enhancement.media import digest
from utils.enums import AiTaskTypeEnum
from utils.messages import localized_message as msg


def _current_target_image(kind: str, obj) -> str | None:
    if kind == 'variant':
        images = getattr(obj, 'images', None) or []
        return images[0] if images and isinstance(images[0], str) and images[0].strip() else None
    if kind == 'asset':
        main_image = getattr(obj, 'main_image', None)
        return main_image.strip() if isinstance(main_image, str) and main_image.strip() else None
    return None


async def modify_image(
    service,
    target: AgentTarget,
    *,
    updated_prompt: str | None = None,
    use_current_image_as_reference: bool = True,
    model_config_id: int | None = None,
    tool_call_id: str = '',
) -> dict:
    execution = current_execution.get()
    if execution is None:
        raise ValueError(msg('此历史运行不支持生成'))
    await service.authorize()
    obj = await service.objects.get(target.kind, target.id)
    await service.scope.target(target.kind, obj)
    params = execution.params
    team_id = params.get('team_id')
    user_id = params.get('user_id')

    if target.kind == 'scene':
        from controllers.config import ai_model_config_controller
        from models.novel import Novel
        from services.storyboard.sheet_history import current_sheet, sheet_revision
        from services.storyboard.sheets import submit_sheet

        sheet = current_sheet(obj)
        if sheet.get('image_url'):
            return await edit_sheet(service, target.id, sheet_revision(obj), model_config_id)

        novel = await Novel.get_or_none(id=service.novel_id)
        if novel and not novel.storyboard_enabled:
            novel.storyboard_enabled = True
            await novel.save(update_fields=['storyboard_enabled', 'updated_at'])

        resolved_model_id = model_config_id
        if resolved_model_id is None:
            default_cfg = await ai_model_config_controller.find_active_default(
                AiTaskTypeEnum.reference_image.value, team_id=team_id
            )
            if default_cfg is None:
                raise ValueError(msg('请选择生图模型'))
            resolved_model_id = default_cfg.id

        key = 'submit:sheet-create:' + digest([target.id, resolved_model_id, service.request.message])

        async def submit_new_sheet():
            token = submission.set({
                'submission_id': str(uuid5(UUID(str(service.task_id)), key)),
                'submission_hash': digest(key),
            })
            try:
                task = await submit_sheet(
                    target.id,
                    model_config_id=resolved_model_id,
                    team_id=team_id,
                    user_id=user_id,
                )
            finally:
                submission.reset(token)
            return {
                'task_id': str(task.id),
                'scene_id': target.id,
                'operation': 'storyboard_sheet',
                'status': 'submitted',
            }

        return await execute_step(service.task_id, key, submit_new_sheet, atomic=True)

    # Asset or Variant image generation / modification
    source_image_url = _current_target_image(target.kind, obj)
    change_id: int | None = None
    cleaned_prompt = (updated_prompt or '').strip()
    if cleaned_prompt and cleaned_prompt != (getattr(obj, 'base_traits', None) or '').strip():
        await service.read([target], use_cache=True)
        change = await service.apply(
            CreationChangeSet.model_validate({
                'operations': [{
                    'operation': 'update_setting',
                    'target': target.model_dump(),
                    'fields': {'prompt': cleaned_prompt},
                }],
            }),
            tool_call_id=tool_call_id,
        )
        change_id = change.id

    asset_id = obj.asset_id if target.kind == 'variant' else obj.id
    variant_id = obj.id if target.kind == 'variant' else None
    ref_images = [source_image_url] if (use_current_image_as_reference and source_image_url) else None

    key = 'submit:image-edit:' + digest([
        target.kind,
        target.id,
        cleaned_prompt,
        ref_images,
        model_config_id,
    ])

    async def submit_asset_image():
        from controllers.asset import asset_controller

        token = submission.set({
            'submission_id': str(uuid5(UUID(str(service.task_id)), key)),
            'submission_hash': digest(key),
        })
        try:
            task = await asset_controller.reference(
                asset_id,
                variant_id=variant_id,
                reference_images=ref_images,
                media_model_config_id=model_config_id,
                team_id=team_id,
                user_id=user_id,
            )
        finally:
            submission.reset(token)
        return {
            'task_id': str(task.id),
            'target_kind': target.kind,
            'target_id': target.id,
            'asset_id': asset_id,
            'variant_id': variant_id,
            'used_input_image': bool(ref_images),
            'change_id': change_id,
            'operation': 'image',
            'status': 'submitted',
        }

    return await execute_step(service.task_id, key, submit_asset_image, atomic=True)
