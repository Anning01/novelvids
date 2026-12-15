"""Generate one complete episode through the platform output contract."""
from schemas.scene import SceneEntity
from services.storyboard.strategies import storyboard_strategy_factory
from services.creation_agent.strict_text import require_text_execution


async def project_style_signature(project) -> str:
    """Hash both style key and resolved style prompt text so editing a custom library style invalidates stale anchors."""
    if project is None:
        return ""
    import hashlib
    import json as _json
    from prompts.skill_pack import read_skill
    from services.visual_styles import parse_custom_style_id, visual_style_service

    video_text = ""
    image_text = ""
    if parse_custom_style_id(project.style_key) is not None:
        resolved = await visual_style_service.resolve_style(project.style_key, team_id=project.team_id)
        if resolved is not None:
            video_text = resolved.video_prompt or ""
            image_text = resolved.image_prompt or ""
    elif project.style_key:
        styles = _json.loads(read_skill("styles"))
        entry = styles.get(project.style_key, {})
        video_text = entry.get("video", "")
        image_text = entry.get("image", "")
    raw = _json.dumps(
        [project.style_key or "", project.custom_style_prompt or "", video_text, image_text],
        ensure_ascii=False,
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


async def locked_project_visual_anchor(project, exclude_chapter_id: int | None = None) -> str:
    """Reuse an existing Director 1.5 visual_style_anchor from sibling episodes when resolved style is unchanged."""
    if project is None:
        return ""
    from models.scene import Scene
    style_sig = await project_style_signature(project)
    legacy_sig = f"{project.style_key or ''}:{project.custom_style_prompt or ''}"
    allow_legacy = ":" not in (project.style_key or "")
    query = Scene.filter(chapter__novel_id=project.id, sequence__gt=0)
    if exclude_chapter_id is not None:
        query = query.exclude(chapter_id=exclude_chapter_id)
    for row in await query.order_by("chapter__number", "sequence").only("prompt_params").limit(20):
        params = row.prompt_params if isinstance(row.prompt_params, dict) else {}
        anchor = str(params.get("visual_style_anchor") or "").strip()
        saved_sig = params.get("visual_style_anchor_sig")
        if anchor and (saved_sig == style_sig or (allow_legacy and saved_sig == legacy_sig)):
            return anchor
    return ""


async def generate_storyboard(
    long_text: str,
    entities: list[SceneEntity],
    prompt_language: str = "zh",
    storyboard_strategy: str | None = None,
    creative_constraints: list[dict] | None = None,
    previously_seen_assets: list[str] | None = None,
    scene_layouts: dict | None = None,
    introduction_descriptions: dict[str, str] | None = None,
    shot_duration_range: list[int] | None = None,
    episode_pacing: dict | None = None,
    episode_max_seconds: int | None = None,
):
    from services.creation_agent.skill_execution import current_execution
    execution = current_execution.get()
    execution = require_text_execution(execution.params if execution else {})
    seen_assets = list(dict.fromkeys(previously_seen_assets or []))
    from services.creation_agent.strict_text import verify_chapter_input
    from services.creation_agent.step_context import step_context
    from services.storyboard.strict_result import storyboard_result
    await verify_chapter_input(execution.params)
    context = await step_context(execution.params)
    context_data = context.model_dump(mode='json') if context else None
    if context_data:
        asset_ids = {entity.asset_id for entity in entities}
        variant_ids = {entity.variant_id for entity in entities if entity.variant_id is not None}
        context_data['assets'] = [
            {**asset, 'variants': [variant for variant in asset.get('variants', []) if variant['id'] in variant_ids]}
            for asset in context_data['assets'] if asset['id'] in asset_ids]
        context_data['step']['asset_ids'] = [identifier for identifier in context_data['step']['asset_ids'] if identifier in asset_ids]
        context_data['step']['variant_ids'] = [identifier for identifier in context_data['step']['variant_ids'] if identifier in variant_ids]
    effective_range = execution.params.get('shot_duration_range', shot_duration_range)
    payload = await execution.generate_strict({'chapter': long_text,
        'entities': [entity.model_dump() for entity in entities],
        'constraints': creative_constraints or [], 'scene_layouts': scene_layouts or {},
        'previously_seen_assets': seen_assets, 'introduction_descriptions': introduction_descriptions or {},
        'episode_pacing': episode_pacing or {'preset': 'smart'}, 'episode_max_seconds': episode_max_seconds,
        'shot_duration_range': effective_range,
        'generate_blocking_maps': execution.params.get('generate_blocking_maps', False),
        **({'step_context': context_data} if context_data else {})})
    default_style_label = ''
    locked_anchor = ''
    style_sig = ''
    av_settings = None
    novel_id = execution.params.get('novel_id')
    if novel_id:
        import json as _json
        from models.novel import Novel
        from prompts.skill_pack import read_skill
        from services.visual_styles import parse_custom_style_id, visual_style_service
        project = await Novel.get_or_none(id=novel_id)
        if project is not None:
            style_sig = await project_style_signature(project)
            locked_anchor = await locked_project_visual_anchor(project, execution.params.get('chapter_id'))
            av_settings = project.audiovisual_guidance if isinstance(project.audiovisual_guidance, dict) else None
            if parse_custom_style_id(project.style_key) is not None:
                resolved = await visual_style_service.resolve_style(project.style_key, team_id=project.team_id, language=prompt_language)
                default_style_label = resolved.label if resolved is not None else ''
            elif project.style_key:
                styles = _json.loads(read_skill('styles'))
                default_style_label = styles.get(project.style_key, {}).get('label', '')
    effective_anchor = (locked_anchor or str(payload.get('visual_style_anchor') or '')).strip().rstrip('.,; ')
    storyboard = storyboard_result(
        payload,
        prompt_language,
        entities,
        storyboard_strategy_factory.resolve(storyboard_strategy),
        duration_range=effective_range,
        default_style_label=default_style_label,
        locked_visual_style_anchor=effective_anchor,
        audiovisual_settings=av_settings,
    )
    fused_model_prompts = {
        index: raw['model_prompt'].strip()
        for index, raw in enumerate(payload.get('shots') or [], 1)
        if isinstance(raw, dict) and isinstance(raw.get('model_prompt'), str) and raw.get('model_prompt').strip()
    }
    return storyboard, {
        'model': execution.params['assistant_model_config_id'],
        'batch_count': 1,
        'usage': {},
        'source_scene_numbers': [shot.source_scene_number for shot in storyboard.shots],
        **({'visual_style_anchor': effective_anchor, 'visual_style_anchor_sig': style_sig} if effective_anchor else {}),
        **({'fused_model_prompts': fused_model_prompts} if fused_model_prompts else {}),
    }
