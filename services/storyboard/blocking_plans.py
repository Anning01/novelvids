"""Ask the selected text model to stage a shot when its storyboard lacks a diagram."""
from fastapi import HTTPException
from pydantic import ValidationError

from schemas.scene import BlockingMap, SceneLayout, ScenePromptSegment, SoraScenePromptConfig
from services.storyboard.blocking_diagram import build
from services.storyboard.blocking_reference import drawable_plan
from services.storyboard.blocking_staging import prompt_signature, stage
from services.storyboard.validation import validate_blocking_map
from utils.enums import AiTaskTypeEnum, TaskStatusEnum
from utils.messages import localized_message


class ShotPlacement(BlockingMap):
    # Known fixed geometry is attached by the server; the model supplies the entire overlay.
    layout: None = None


class NewLocationPlacement(BlockingMap):
    layout: SceneLayout


def ending_state(shot):
    return {'prompt': shot.prompt, 'spatial_relationships': shot.spatial_relationships, 'visual_prose': shot.visual_prose,
            'actions': shot.actions, 'transition': shot.transition,
            'map': shot.blocking_map.model_dump() if shot.blocking_map else None}


def _shot_from_scene(scene, data: dict) -> SoraScenePromptConfig:
    structure = {key: value for key, value in data.items()
                 if key in SoraScenePromptConfig.model_fields and key != 'blocking_map'}
    payload = {
        **structure,
        'sequence': scene.sequence,
        'duration': f'{scene.duration:g}s',
        'description': scene.description or '',
        'prompt': scene.prompt or '',
        # A stored plan may predate the current shape; rebuild it so staging can still resume.
        'blocking_map': build(data.get('blocking_map')),
    }
    try:
        return SoraScenePromptConfig.model_validate(payload)
    except ValidationError:
        raw_segments = data.get('segments')
        segments = []
        if isinstance(raw_segments, list):
            for item in raw_segments:
                try:
                    segments.append(ScenePromptSegment.model_validate(item))
                except ValidationError:
                    continue
        defaults = {
            'visual_style': '', 'format_and_look': '', 'lenses_and_filtration': '',
            'lighting_and_atmosphere': '', 'grade_and_palette': '', 'camera_movement': '',
            'time_setting': '', 'environment': '', 'spatial_relationships': '',
            'visual_prose': '', 'actions': [], 'narration': [], 'dialogue': [],
            'sound_design': '', 'transition': '', 'effect_restrictions': '',
            'allowed_effects': [], 'visible_asset_names': None,
            'source_scene_number': None, 'duration_split_part': None,
        }
        return SoraScenePromptConfig.model_construct(
            **{**defaults, **payload, 'segments': segments},
        )


def scene_has_blocking_content(scene) -> bool:
    return bool((scene.prompt or '').strip() or (scene.description or '').strip())


def needs_blocking_map(scene) -> bool:
    if not scene_has_blocking_content(scene):
        return False
    data = scene.prompt_params or {}
    return drawable_plan(data) is None or data.get('blocking_prompt_signature') != prompt_signature(scene.prompt)


async def place_shot(execution, shot, entities, layouts, previous, scene_text, segment, *, activity_label=None):
    visible = set(shot.visible_asset_names or [])
    locations = [e.name for e in entities if e.asset_type == "场景"]
    mentioned = [n for n in locations if n in (shot.prompt or '')]
    location = max(mentioned, key=len) if mentioned else next(
        (n for n in locations if n in visible), locations[0] if len(locations) == 1 else None)
    layout = next((item for item in layouts.values() if item["name"] == location), None)

    async def check(plan):
        if plan.layout is not None and location and plan.layout.name != location:
            raise ValueError(localized_message("请沿用当前场景的登记名"))
        combined = plan.model_dump()
        if layout:
            combined['layout'] = layout
        checked = BlockingMap.model_validate(combined)
        if not checked.layout or any(not cam.frame or not cam.framing for cam in checked.cameras):
            raise ValueError(localized_message("空间定位图须包含场地、机位、景别和取景范围"))
        if checked.layout.id in layouts and checked.layout.model_dump() != layouts[checked.layout.id]:
            raise ValueError(localized_message("同一场景形态的底图发生变化，请复用已确认的底图"))
        validate_blocking_map(shot.model_copy(update={'blocking_map': checked}), execution.snapshot, entities, required=True)
        return checked

    if shot.blocking_map and shot.blocking_map.layout:
        try:
            plan = await check(shot.blocking_map)
        except ValueError:
            plan = None
    else:
        plan = None
    if plan is None:
        facts = {'segment': segment, 'screenplay': scene_text, 'shot': shot.model_dump(exclude={'blocking_map'}),
                 'entities': [entity.model_dump() for entity in entities],
                 'location_name': location, 'fixed_layout': layout, 'previous_shot': previous}
        generated = await execution.generate('structured', facts, ShotPlacement if layout else NewLocationPlacement,
            activity_label=activity_label or localized_message('补充第 {p0} 镜空间定位图', p0=shot.sequence),
            additional_instructions=execution.snapshot.read('blocking_guide'), output_validator=check)
        plan = await check(generated)
    plan = stage(plan, shot.prompt, entities)
    layouts[plan.layout.id] = plan.layout.model_dump()
    return shot.model_copy(update={'blocking_map': plan})


async def fill_saved_shots(params):
    from models.chapter import Chapter
    from models.scene import Scene
    from services.creation_agent.skill_execution import current_execution
    from services.creation_objects import project_write
    from services.storyboard.chunking import screenplay_sections
    from services.storyboard.entities import entities_for_assets
    from services.storyboard.appearances import existing_scene_layouts

    execution = current_execution.get()
    chapter = await Chapter.get(id=params['chapter_id'], novel_id=params['novel_id'])
    sections = dict(screenplay_sections(chapter.production_text))
    scenes = await Scene.filter(chapter=chapter).order_by('sequence').prefetch_related('assets__variants')
    target_scene_id = params.get('scene_id')
    force = bool(params.get('force'))
    if target_scene_id is not None and not any(scene.id == target_scene_id for scene in scenes):
        raise ValueError(localized_message('分镜不存在'))
    entities_by_scene = {scene.id: entities_for_assets(list(scene.assets), chapter.number,
        (scene.metadata or {}).get('asset_variant_ids') or {}, scene.prompt) for scene in scenes}
    layouts = await existing_scene_layouts(chapter, [e for group in entities_by_scene.values() for e in group])
    previous, previous_scene, ids = None, None, []
    for scene in scenes:
        data = scene.prompt_params or {}
        shot = _shot_from_scene(scene, data)
        number = data.get('source_scene_number')
        same_scene = previous is not None and (
            number == previous_scene if number else not previous_scene and shot.duration_split_part is not None)
        previous_scene = number
        is_target = target_scene_id is None or scene.id == target_scene_id
        if not is_target:
            if shot.blocking_map and shot.blocking_map.layout:
                layouts[shot.blocking_map.layout.id] = shot.blocking_map.layout.model_dump()
            previous = ending_state(shot)
            continue
        if not scene_has_blocking_content(scene):
            if target_scene_id is not None:
                raise ValueError(localized_message('请先补充该分镜的描述或提示词，再生成空间定位图'))
            previous = ending_state(shot)
            continue
        signature = prompt_signature(scene.prompt)
        if not force and drawable_plan(data) is not None and data.get('blocking_prompt_signature') == signature:
            if shot.blocking_map and shot.blocking_map.layout:
                layouts[shot.blocking_map.layout.id] = shot.blocking_map.layout.model_dump()
            previous = ending_state(shot)
            if target_scene_id is not None:
                break
            continue
        await execution.before_request()
        entities = entities_by_scene[scene.id]
        if force or data.get('blocking_prompt_signature') != signature:
            shot = shot.model_copy(update={'blocking_map': None})
        source = sections.get(number, sections.get(None, chapter.production_text or ''))
        placed = await place_shot(
            execution,
            shot,
            entities,
            layouts,
            previous if same_scene else None,
            source,
            f'saved-shot:{scene.id}',
        )
        plan = placed.blocking_map.model_dump(exclude_none=True)
        previous = ending_state(placed)
        if data.get('blocking_map') != plan or data.get('blocking_prompt_signature') != signature:
            async with project_write(chapter.novel_id):
                current = await Scene.get(id=scene.id)
                if current.prompt != scene.prompt or current.prompt_params != data or current.sequence != scene.sequence:
                    raise ValueError(localized_message('分镜已更新，请重新生成空间定位图'))
                current.prompt_params = {**data, 'blocking_map': plan, 'blocking_prompt_signature': signature}
                await current.save(update_fields=['prompt_params', 'updated_at'])
        ids.append(scene.id)
        if target_scene_id is not None:
            break
    return {'scene_ids': ids, 'blocking_maps': len(ids)}


async def _submit_blocking_task(
    *,
    chapter,
    scene_id: int | None = None,
    force: bool = False,
    assistant_model_config_id: int | None = None,
    team_id: int | None = None,
    user_id: int | None = None,
):
    from controllers.config import general_config_controller
    from models.ai_task import AiTask
    from services.ai_task_executor import ai_task_executor
    from services.creation_agent.skill_execution import prepare_workflow, require_agent
    from services.creation_agent.submissions import bind_submission, previous_submission
    from services.creation_objects import project_write
    from services.video_enhancement.sources import require_generation_scope

    await require_generation_scope(chapter.novel_id, team_id)
    config, _ = await require_agent(team_id, assistant_model_config_id, strict_output=True)
    await ai_task_executor.cleanup_stale_tasks(AiTaskTypeEnum.storyboard)

    params = {
        'operation': 'blocking_maps',
        'chapter_id': chapter.id,
        'novel_id': chapter.novel_id,
        'assistant_model_config_id': config.id,
        'model_config_id': config.id,
        'model': config.model,
        'supports_json_output': config.supports_json_output,
        'max_context_characters': config.max_context_characters,
        'prompt_language': await general_config_controller.get_prompt_language(),
        'generate_blocking_maps': True,
        'force': force,
    }
    if scene_id is not None:
        params['scene_id'] = scene_id
    if getattr(config, 'thinking', None):
        params['thinking'] = config.thinking
    if config.reasoning_effort:
        params['reasoning_effort'] = config.reasoning_effort
    if getattr(config, 'max_tokens', None):
        params['max_tokens'] = config.max_tokens
    if team_id is not None:
        params['team_id'] = team_id
    if user_id is not None:
        params['user_id'] = user_id

    prepared = await prepare_workflow(params)

    async with project_write(chapter.novel_id) as db:
        previous = await previous_submission(AiTaskTypeEnum.storyboard, prepared, db)
        if previous:
            return previous
        active_tasks = await AiTask.filter(
            task_type=AiTaskTypeEnum.storyboard.value,
            status__in=[
                TaskStatusEnum.pending.value,
                TaskStatusEnum.running.value,
                TaskStatusEnum.queued.value,
            ],
        ).using_db(db)
        for task in active_tasks:
            task_params = task.request_params or {}
            if task_params.get('chapter_id') != chapter.id:
                continue
            if task_params.get('operation') != 'blocking_maps':
                raise HTTPException(409, localized_message('本集正在生成分镜，请等待完成后再生成空间定位图'))
            if task_params.get('scene_id') in (None, scene_id):
                if assistant_model_config_id is not None and task_params.get('assistant_model_config_id') != config.id:
                    raise HTTPException(409, localized_message('请等待当前空间定位图任务完成后再切换模型'))
                return await bind_submission(task, prepared)
        return await ai_task_executor.submit(AiTaskTypeEnum.storyboard, prepared, db_connection=db)


async def submit_blocking_map(
    scene_id: int,
    *,
    assistant_model_config_id: int | None = None,
    team_id: int | None = None,
    user_id: int | None = None,
):
    from models.scene import Scene

    scene = await Scene.get_or_none(id=scene_id).prefetch_related('chapter__novel')
    if scene is None:
        raise HTTPException(404, localized_message('分镜不存在'))
    if not scene_has_blocking_content(scene):
        raise HTTPException(422, localized_message('请先补充该分镜的描述或提示词，再生成空间定位图'))
    return await _submit_blocking_task(
        chapter=scene.chapter,
        scene_id=scene.id,
        force=True,
        assistant_model_config_id=assistant_model_config_id,
        team_id=team_id,
        user_id=user_id,
    )


async def submit_chapter_blocking_maps(
    chapter_id: int,
    *,
    assistant_model_config_id: int | None = None,
    team_id: int | None = None,
    user_id: int | None = None,
):
    from models.chapter import Chapter
    from models.scene import Scene

    chapter = await Chapter.get_or_none(id=chapter_id).prefetch_related('novel')
    if chapter is None:
        raise HTTPException(404, localized_message('章节不存在'))
    scenes = await Scene.filter(chapter=chapter).order_by('sequence')
    if not scenes:
        raise HTTPException(409, localized_message('本集暂无分镜'))
    if not any(needs_blocking_map(scene) for scene in scenes):
        return None
    return await _submit_blocking_task(
        chapter=chapter,
        scene_id=None,
        force=False,
        assistant_model_config_id=assistant_model_config_id,
        team_id=team_id,
        user_id=user_id,
    )
