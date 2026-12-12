"""重制视频全局资产与逐镜头专业 Prompt 拆解流水线。"""

from __future__ import annotations

from utils.messages import localized_message

from contextlib import nullcontext
import asyncio
import json
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from prompts.remake import ASSET_SCHEMA, render_remake_prompt
from prompts.skill_pack import SkillSnapshot, snapshot_skills
from schemas.agent_workflow import RemakeShot
from services.language import task_language
from services.remake.checkpoints import clip_evidence, completed_outputs, read_scene_manifest, write_scene_manifest
from services.remake.gateway import MAX_MODEL_VIDEO_BYTES, RemakeVideoAnalysisError, RemakeVideoAnalysisGateway
from services.remake.media_capacity import finish_thread, media_capacity
from services.remake.media_prepare import prepare_video_for_model_input, probe_media_duration
from services.remake.remote_media import RemoteMediaError, RemoteMediaSession, media_session
from services.remake.prompt_render import (
    compact_catalog,
    normalize_global_assets,
)
from services.remake.scene_detection import SceneDetector, scene_detector
from services.remake.storyboards import prepare_remake_prompt
from services.remake.asset_validation import render_remake_assets
from services.remake.audio_evidence import (
    collect_remake_audio_evidence,
    episode_transcript_context,
)
from services.remake.frame_sheets import (
    RemakeSheetsBundle,
    build_remake_sheets,
    encode_lowres_clip,
)
from services.storyboard.strategies import storyboard_strategy_factory


class RemakePipelineError(RuntimeError):
    pass


class RemakeAwaitingResults(RemakePipelineError):
    pass


ProgressCallback = Callable[[int, str], Awaitable[None]]


@dataclass(frozen=True)
class RemakePipelineResult:
    assets: dict[str, list[dict[str, Any]]]
    prompt_document: dict[str, list[dict[str, Any]]]
    metadata: dict[str, Any]
    token_usage: dict[str, int]


class RemakeDecompositionPipeline:
    def __init__(
        self,
        *,
        scene_detector: SceneDetector = scene_detector,
        gateway_factory: Callable[[Any], RemakeVideoAnalysisGateway] = RemakeVideoAnalysisGateway,
        prepare_video: Callable[..., Path] = prepare_video_for_model_input,
        sheet_builder: Callable[..., RemakeSheetsBundle] = build_remake_sheets,
        audio_collector: Callable[..., Awaitable[dict[str, Any]]] = collect_remake_audio_evidence,
        probe_duration: Callable[[Path], float] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.scene_detector = scene_detector
        self.gateway_factory = gateway_factory
        self.prepare_video = prepare_video
        self.sheet_builder = sheet_builder
        self.audio_collector = audio_collector
        self.probe_duration = probe_duration or _probe_media_duration
        self.clock = clock

    async def run(
        self,
        *,
        source_path: Path,
        model_config: Any,
        work_dir: Path,
        progress: ProgressCallback | None = None,
        storyboard_strategy: str | None = None,
        aspect_ratio: str = '16:9',
        scene_cache: Path | None = None,
        source=None,
    ) -> RemakePipelineResult:
        from services.creation_agent.skill_execution import current_execution
        execution = current_execution.get()
        is_v6 = bool(source is not None and execution and (execution.params.get("remake_context_version") or 0) >= 6)
        cached = read_scene_manifest(scene_cache) if scene_cache else None
        if is_v6 and cached is not None and _read_cached_sheets(scene_cache, cached) is None:
            cached = None
        async with (nullcontext(None) if cached else media_session()) as remote:
            return await self._run(source_path=source_path, model_config=model_config, work_dir=work_dir,
                                   progress=progress, storyboard_strategy=storyboard_strategy,
                                   aspect_ratio=aspect_ratio, remote=remote, scene_cache=scene_cache, cached=cached, source=source)

    async def _run(
        self, *, source_path: Path, model_config: Any, work_dir: Path,
        progress: ProgressCallback | None, storyboard_strategy: str | None,
        aspect_ratio: str, remote: RemoteMediaSession | None, scene_cache: Path | None, cached, source,
    ) -> RemakePipelineResult:
        pipeline_started_at = self.clock()
        if not source_path.is_file():
            raise RemakePipelineError(localized_message('来源视频不存在'))
        work_dir.mkdir(parents=True, exist_ok=True)
        await _report(progress, 10, "preparing")
        gateway = self.gateway_factory(model_config)
        from services.creation_agent.skill_execution import current_execution
        execution = current_execution.get()
        snapshot = execution.snapshot if execution else SkillSnapshot.model_validate(snapshot_skills())
        language = execution.language if execution else task_language.get() or 'zh'
        strategy = storyboard_strategy_factory.resolve(storyboard_strategy).key
        saved = await completed_outputs({**execution.params, 'retry_of_task_id': execution.params.get('task_id') or execution.params.get('retry_of_task_id'), 'model_config_id':model_config.id}) if execution else {}
        shot_limit = execution.params.get("remake_shot_limit") if execution else None
        assets_first = bool(execution and execution.params.get("remake_assets_first"))
        context_version = (execution.params.get("remake_context_version") or 0) if execution else 0
        if source is not None and execution and context_version >= 6:
            return await self._run_frame_sheet_v6(
                pipeline_started_at=pipeline_started_at,
                source_path=source_path,
                model_config=model_config,
                work_dir=work_dir,
                progress=progress,
                strategy=strategy,
                aspect_ratio=aspect_ratio,
                remote=remote,
                scene_cache=scene_cache,
                cached=cached,
                source=source,
                gateway=gateway,
                execution=execution,
                snapshot=snapshot,
                language=language,
                saved=saved,
                shot_limit=shot_limit,
            )
        if assets_first and remote is not None and not remote.natural_cuts_available:
            raise RemoteMediaError(localized_message("请更新媒体工作机以支持项目分镜时长"))
        if shot_limit is not None and remote is not None and not remote.production_ranges_available:
            raise RemoteMediaError(localized_message("请更新媒体工作机以支持项目分镜时长"))
        detector = SceneDetector(shot_limit, natural_cuts=assets_first) if shot_limit is not None else self.scene_detector
        raw_assets = saved.get('model:remake:RemakeAssets:1')
        short_storyboard = bool(execution and execution.params.get("remake_short_storyboard"))
        needs_short_video = short_storyboard and "model:remake:RemakeShortStoryboard:1" not in saved and (
            cached is None or any(f"model:remake:RemakeShot:{i}" not in saved for i in range(1, len(cached[0]) + 1))
        )
        model_source_path = source_path
        if cached is None or raw_assets is None or needs_short_video:
            async with media_capacity():
                if remote:
                    model_source_path = await remote.prepare(source_path, work_dir / "model-input", max_bytes=MAX_MODEL_VIDEO_BYTES)
                else:
                    model_source_path = await finish_thread(
                        self.prepare_video, source_path, work_dir / "model-input", max_bytes=MAX_MODEL_VIDEO_BYTES,
                    )

        continuous = source is not None
        await _report(progress, 20, "assets_and_scenes" if continuous and not assets_first else "extracting_assets")
        from services.creation_agent.operation_receipts import execute_step
        from services.remake.persistence import remake_result_persistence
        from prompts.remake import project_asset_context

        async def checkpoint(key, action):
            if key in saved:
                return saved[key]
            if execution:
                return await execute_step(execution.params["task_id"], key, action, atomic=True)
            return await action()

        phase_times = {}
        async def timed(name, action):
            started = time.monotonic()
            try:
                return await action()
            finally:
                phase_times[name] = round((time.monotonic() - started) * 1000)

        single_wave = bool(continuous and execution and execution.params.get("remake_context_version") == 5)
        initial_catalog = []
        if single_wave:
            initial_catalog = await checkpoint("remake:catalog", lambda: remake_result_persistence.project_catalog(source))

        async def extract():
            raw = raw_assets
            context = {}
            identity_catalog = []
            if continuous:
                if execution and "remake:catalog" not in saved:
                    await remake_result_persistence.wait_for_seed(execution.params.get("catalog_seed_task_id"), source)
                identity_catalog = initial_catalog if single_wave else await checkpoint("remake:catalog", lambda: remake_result_persistence.project_catalog(source))
                context = {"context": project_asset_context(identity_catalog, language)}
            if raw is None:
                async def request_assets(segment):
                    return await gateway.analyze_one(
                        index=1, path=model_source_path,
                        prompt="" if execution else render_remake_prompt("assets", task_language.get() or "zh"),
                        schema_name="global_key_assets", response_schema=ASSET_SCHEMA,
                        include_segment_metadata=False, **context,
                        **({"readmission_segment": segment} if segment else {}))
                if short_storyboard or assets_first:
                    from services.remake.short_admission import run_admitted
                    from schemas.agent_workflow import remake_asset_schema
                    receipt_name = remake_asset_schema(execution.params).__name__
                    raw = await run_admitted(request_assets, model_config, execution.params, receipt_name)
                else:
                    raw = await request_assets(None)
            if not execution:
                raw = render_remake_assets(raw, snapshot, language, aspect_ratio)
            normalized = normalize_global_assets(raw, language, separate_conflicts=bool(
                continuous and (not execution or execution.params.get("remake_context_version", 0) >= 2)))
            if continuous:
                if execution and "remake:bindings" not in saved:
                    await remake_result_persistence.wait_for_seed(execution.params.get("catalog_previous_task_id"), source)
                options = {"use_identity_evidence": True} if single_wave and execution.params.get("remake_identity_evidence") else {}
                bound = await checkpoint("remake:bindings", lambda: remake_result_persistence.bind_assets(
                    source, normalized, identity_catalog, **options))
                if single_wave:
                    aliases = {item["project_asset_id"]: item["aliases"] for item in identity_catalog}
                    for group, items in normalized.items():
                        source_names = {item["id"]: item["name"] for item in items}
                        for item in bound[group]:
                            item["source_names"] = [source_names[item["id"]], *aliases.get(item.get("project_asset_id"), [])]
                return bound
            return normalized

        directory = scene_cache or work_dir / "scenes"

        async def split():
            if cached:
                return cached
            async with media_capacity():
                if remote:
                    paths, lengths = await remote.split(directory, **({"timeline": True} if continuous else {}),
                                                        **({"shot_limit": shot_limit} if shot_limit is not None else {}),
                                                        **({"natural_cuts": True} if assets_first else {}))
                else:
                    splitter = detector.split_timeline if continuous else detector.split
                    paths = await finish_thread(splitter, model_source_path, directory)
                    if not paths:
                        raise RemakePipelineError(localized_message('来源视频没有可分析的镜头'))
                    if continuous:
                        bounds = json.loads((directory / "boundaries.json").read_text())
                        lengths = [bounds[path.name]['end_seconds'] - bounds[path.name]['start_seconds'] for path in paths]
                    else:
                        lengths = [await finish_thread(self.probe_duration, path) for path in paths]
            if scene_cache:
                write_scene_manifest(scene_cache, paths, lengths)
            return paths, lengths

        async def timeline(paths, lengths):
            evidence = await finish_thread(clip_evidence, directory, paths, lengths)
            async def snapshot_timeline():
                return evidence
            stored_clips = {k.removeprefix("remake:clip:"): v for k, v in saved.items() if k.startswith("remake:clip:")}
            if any(name not in evidence or {**evidence[name], "total": len(paths)} != value
                   for name, value in stored_clips.items()):
                raise RemakePipelineError(localized_message('切片内容或边界已变化，不能复用旧分镜'))
            if await checkpoint("remake:timeline", snapshot_timeline) != evidence:
                raise RemakePipelineError(localized_message('切片内容或边界已变化，不能复用旧分镜'))
            return evidence

        async def report_scene_progress(completed: int, total: int) -> None:
            await _report(progress, min(87, 55 + round(completed * 32 / max(1, total))), "generating_storyboards")

        async def split_and_analyze(shot_catalog):
            from services.remake.single_wave import analyze_source_shots
            if short_storyboard:
                from services.remake.single_wave import analyze_short_storyboard
                paths, lengths = await timed("media_ms", split)
                evidence = await timeline(paths, lengths)
                results = await timed("shot_analysis_ms", lambda: analyze_short_storyboard(
                    model_source_path, paths, evidence, gateway, strategy, saved, checkpoint, report_scene_progress, shot_catalog, execution.params))
                return paths, lengths, results
            if not assets_first and not cached and remote is None and hasattr(detector, "ready_clips"):
                from services.remake.single_wave import stream_source_analysis
                return await stream_source_analysis(
                    detector, model_source_path, directory, gateway, strategy, shot_catalog,
                    saved, checkpoint, report_scene_progress, phase_times, cache=scene_cache is not None)
            paths, lengths = await timed("media_ms", split)
            evidence = await timeline(paths, lengths)
            if assets_first:
                await _report(progress, 55, "generating_storyboards")
            results = await timed("shot_analysis_ms", lambda: analyze_source_shots(
                paths, lengths, evidence, gateway, strategy, saved, report_scene_progress, shot_catalog))
            return paths, lengths, results

        shots_started = time.monotonic()
        if assets_first:
            assets = await timed("assets_ms", extract)
            shot_catalog = compact_catalog(assets, snapshot=snapshot, language=language)
            await _report(progress, 42, "detecting_scenes")
            media_results = await timed("shot_branch_ms", lambda: split_and_analyze(shot_catalog))
            scene_paths, durations = media_results[:2]
        elif continuous:
            # Drain both branches before removing local or remote media on an error.
            media_branch = timed("shot_branch_ms", lambda: split_and_analyze(initial_catalog)) if single_wave else timed("media_ms", split)
            branches = [asyncio.create_task(timed("assets_ms", extract)), asyncio.create_task(media_branch)]
            try:
                artifacts = await asyncio.gather(*branches, return_exceptions=True)
            finally:
                await asyncio.gather(*branches, return_exceptions=True)
            asset_result, shot_result = artifacts
            if single_wave and shot_limit and isinstance(asset_result, RemakeVideoAnalysisError) and not isinstance(shot_result, BaseException):
                from services.remake.handoff import finalize_generation_shots
                prompts = []
                for shot in finalize_generation_shots(shot_result[2], language):
                    refs = [{"id": ref["asset_id"], "name": ref["asset_name"], "type": ref["asset_type"], "description": ""}
                            for ref in shot["asset_refs"]]
                    prompts.append(prepare_remake_prompt(shot, refs, snapshot, language, strategy_key=strategy))
                await remake_result_persistence.save_available_shots(source, prompts, execution.params["task_id"])
            for artifact in artifacts:
                if isinstance(artifact, BaseException):
                    raise artifact
            assets, media_results = artifacts
            scene_paths, durations = media_results[:2]
        else:
            assets = await extract()
            await _report(progress, 42, "detecting_scenes")
            scene_paths, durations = await split()

        ranges = {}
        if continuous and not single_wave:
            evidence = await timeline(scene_paths, durations)
            ranges = {name: item["interval"] for name, item in evidence.items() if item["interval"] is not None}
        if single_wave and execution.params.get("remake_action_memory") == "timeline":
            from services.remake.single_wave import missing_visual_groups
            missing = missing_visual_groups(media_results[2], assets)
            if missing:
                async def bind_missing():
                    rendered = render_remake_assets(missing, snapshot, language, aspect_ratio)
                    return await remake_result_persistence.bind_assets(source, normalize_global_assets(rendered, language),
                        await remake_result_persistence.project_catalog(source))
                extra = await checkpoint("remake:shot-bindings", bind_missing)
                assets = {group: [*items, *extra[group]] for group, items in assets.items()}
        catalog = compact_catalog(assets, snapshot=snapshot, language=language)
        if not single_wave:
            await _report(progress, 55, "generating_storyboards")

        completed = {i: saved[f'model:remake:RemakeShot:{i}'] for i in range(1, len(scene_paths) + 1)
                     if f'model:remake:RemakeShot:{i}' in saved}
        held = frozenset(execution.params.get("held_shots", [])) - completed.keys() if execution else set()
        params = execution.params if execution else {}
        block_size = None if params.get("remake_context_version", 0) >= 3 else params.get("remake_block_size", 0)
        if single_wave:
            from services.remake.single_wave import bind_shot_references
            raw_prompts = bind_shot_references(media_results[2], assets, registered_ids=assets_first)
        else:
            shots_started = time.monotonic()
            raw_prompts = await gateway.analyze_many(
                scene_paths,
                prompt="" if execution else render_remake_prompt("shots", task_language.get() or "zh"),
                schema_name="professional_video_prompt_material",
                response_schema=RemakeShot.model_json_schema(),
                context_builder=lambda index: {'assets': catalog, 'duration_seconds': durations[index - 1],
                                              'storyboard_strategy': strategy,
                                              **({'source_interval': ranges[scene_paths[index - 1].name]}
                                                 if scene_paths[index - 1].name in ranges else {})},
                **({'continuity_language': language,
                    'block_size': block_size,
                    'audit_results': {i: saved[f'model:structured:RemakeContinuityVerdict:{i}'] for i in range(1, len(scene_paths) + 1)
                                     if f'model:structured:RemakeContinuityVerdict:{i}' in saved},
                    'draft_results': {i: saved[f'model:remake:RemakeShot:draft-{i}'] for i in range(1, len(scene_paths) + 1)
                                      if f'model:remake:RemakeShot:draft-{i}' in saved}} if continuous else {}),
                on_completed=report_scene_progress,
                **({"held_shots": held} if held else {}),
                **({"completed_results": completed} if completed else {}),
            )
            if held:
                await _report(progress, 55 + round(32 * len(raw_prompts) / len(scene_paths)), "needs_review")
                raise RemakeAwaitingResults("剩余片段未完成，可以重试")
            phase_times["shot_analysis_ms"] = round((time.monotonic() - shots_started) * 1000)
        speech_reviews = []
        if not single_wave and execution and execution.params.get("remake_context_version", 0) >= 2:
            from services.remake.speech_boundary import repeated_lines, review_speech
            if any(list(repeated_lines(a,b)) for a,b in zip(raw_prompts,raw_prompts[1:])):
                await _report(progress, 87, "reviewing_continuity")
                raw_prompts, speech_reviews = await timed("speech_review_ms", lambda: review_speech(
                    raw_prompts, scene_paths, gateway, saved, language))
        if single_wave and shot_limit:
            from services.remake.handoff import finalize_generation_shots
            raw_prompts = finalize_generation_shots(raw_prompts, language)
        prompts = [prepare_remake_prompt(raw, catalog, snapshot, language,
            strategy_key=strategy, duration_seconds=durations[index]) for index, raw in enumerate(raw_prompts)]

        await _report(progress, 88, "persisting")
        analysis_requests = [dict(item) for item in gateway.timings]
        metadata = {
            "pipeline": "remake_continuity_v1" if continuous else "global_assets_professional_prompts_v4",
            "segment_count": len(scene_paths),
            "asset_call_count": int("model:remake:RemakeAssets:1" not in saved),
            "prompt_call_count": len(scene_paths) - len(completed),
            "asset_count": sum(
                len(assets[key]) for key in ("characters", "scenes", "objects")
            ),
            "shot_count": len(prompts),
            "model_config_id": model_config.id,
            "model_name": model_config.model,
            "analysis_requests": analysis_requests,
            "analysis_duration_ms": sum(
                int(item.get("duration_ms", 0)) for item in analysis_requests
            ),
            "decomposition_duration_ms": max(
                0,
                round((self.clock() - pipeline_started_at) * 1000),
            ),
        }
        if single_wave:
            metadata["pipeline"] = "assets_first_parallel_shots" if assets_first else "parallel_source_shots"
            metadata["unresolved_reference_count"] = sum(len(shot.get("unresolved_asset_refs", [])) for shot in raw_prompts)
        if continuous:
            phase_times["shot_batch_ms"] = round((time.monotonic() - shots_started) * 1000)
            metadata["phase_times"] = phase_times
            metadata["speech_boundary_reviews"] = speech_reviews
            metadata["prompt_call_count"] = sum(t["schema_name"] in {"professional_video_prompt_material", "short_video_storyboard"} for t in analysis_requests)
            metadata["boundary_checks"] = sum(t["schema_name"] == "shot_continuity_check" for t in analysis_requests)
            metadata["draft_call_count"] = sum(t.get("draft") is True for t in analysis_requests)
        return RemakePipelineResult(
            assets=assets,
            prompt_document={"prompts": prompts},
            metadata=metadata,
            token_usage=dict(gateway.usage),
        )

    async def _run_frame_sheet_v6(
        self,
        *,
        pipeline_started_at: float,
        source_path: Path,
        model_config: Any,
        work_dir: Path,
        progress: ProgressCallback | None,
        strategy: str,
        aspect_ratio: str,
        remote: RemoteMediaSession | None,
        scene_cache: Path | None,
        cached: tuple[list[Path], list[float]] | None,
        source: Any,
        gateway: RemakeVideoAnalysisGateway,
        execution: Any,
        snapshot: SkillSnapshot,
        language: str,
        saved: dict[str, Any],
        shot_limit: int | None,
    ) -> RemakePipelineResult:
        from prompts.remake import project_asset_context
        from schemas.agent_workflow import remake_asset_schema
        from services.creation_agent.operation_receipts import execute_step
        from services.remake.handoff import finalize_generation_shots
        from services.remake.persistence import remake_result_persistence
        from services.remake.short_admission import run_admitted
        from services.remake.single_wave import (
            analyze_frame_sheet_batches,
            bind_shot_references,
            missing_visual_groups,
        )

        options = getattr(model_config, "processing_options", None)
        configured_mode = options.get("remake_media_mode") if isinstance(options, dict) else None
        media_mode = str(configured_mode or execution.params.get("remake_media_mode") or "frames")
        if media_mode not in {"frames", "video_lowres"}:
            media_mode = "frames"

        if remote is not None and not getattr(remote, "frame_sheets_available", False):
            raise RemoteMediaError(localized_message("请更新媒体工作机以支持关键帧拼图拆解"))

        async def checkpoint(key, action):
            if key in saved:
                return saved[key]
            return await execute_step(execution.params["task_id"], key, action, atomic=True)

        phase_times: dict[str, int] = {}

        async def timed(name: str, action):
            started = time.monotonic()
            try:
                return await action()
            finally:
                phase_times[name] = round((time.monotonic() - started) * 1000)

        directory = scene_cache or work_dir / "sheets"
        detector = SceneDetector(shot_limit, natural_cuts=True) if shot_limit is not None else self.scene_detector

        async def prepare_sheets() -> RemakeSheetsBundle:
            if cached is not None:
                loaded = _read_cached_sheets(directory, cached)
                if loaded is not None:
                    return loaded
            async with media_capacity():
                if remote is not None:
                    bundle = await remote.build_sheets(
                        source_path,
                        directory,
                        shot_limit=shot_limit,
                        natural_cuts=True,
                    )
                else:
                    bundle = await finish_thread(
                        self.sheet_builder,
                        source_path,
                        directory,
                        shot_limit=shot_limit,
                        natural_cuts=True,
                        detector=detector,
                    )
            if not bundle.shot_sheet_paths:
                raise RemakePipelineError(localized_message("来源视频没有可分析的镜头"))
            if scene_cache:
                write_scene_manifest(scene_cache, bundle.shot_sheet_paths, bundle.durations)
            return bundle

        async def prepare_audio() -> dict[str, Any]:
            return await self.audio_collector(
                source_path,
                work_dir / "audio",
                novel_id=execution.params.get("novel_id"),
                team_id=execution.params.get("team_id"),
                user_id=execution.params.get("user_id"),
                saved=saved,
                checkpoint=checkpoint,
            )

        prep_branches = [
            asyncio.create_task(timed("media_ms", prepare_sheets)),
            asyncio.create_task(timed("asr_ms", prepare_audio)),
        ]
        try:
            prep_outcomes = await asyncio.gather(*prep_branches, return_exceptions=True)
        finally:
            for task in prep_branches:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*prep_branches, return_exceptions=True)
        for outcome in prep_outcomes:
            if isinstance(outcome, BaseException):
                raise outcome
        bundle, audio_ev = prep_outcomes

        evidence = await finish_thread(clip_evidence, directory, bundle.shot_sheet_paths, bundle.durations)
        stored_clips = {k.removeprefix("remake:clip:"): v for k, v in saved.items() if k.startswith("remake:clip:")}
        if any(
            name not in evidence or {**evidence[name], "total": len(bundle.shot_sheet_paths)} != value
            for name, value in stored_clips.items()
        ):
            raise RemakePipelineError(localized_message("切片内容或边界已变化，不能复用旧分镜"))
        if await checkpoint("remake:timeline", lambda: _async_val(evidence)) != evidence:
            raise RemakePipelineError(localized_message("切片内容或边界已变化，不能复用旧分镜"))

        await _report(progress, 20, "extracting_assets")

        async def extract_assets() -> dict[str, list[dict[str, Any]]]:
            if "remake:catalog" not in saved:
                await remake_result_persistence.wait_for_seed(execution.params.get("catalog_seed_task_id"), source)
            identity_catalog = await checkpoint(
                "remake:catalog",
                lambda: remake_result_persistence.project_catalog(source),
            )
            raw = saved.get("model:remake:RemakeAssets:1")
            if raw is None:
                asset_ctx: dict[str, Any] = {
                    **project_asset_context(identity_catalog, language),
                    "overview_timeline": bundle.overview_timeline,
                }
                transcript_lines = episode_transcript_context(audio_ev)
                if transcript_lines:
                    asset_ctx["audio_transcript"] = transcript_lines

                primary_asset_media = bundle.overview_paths
                fallback_asset_media = None
                if media_mode == "video_lowres" and source_path.is_file():
                    total_dur = sum(bundle.durations) or 10.0
                    proxy_dest = work_dir / "lowres" / "overview-480p.mp4"
                    async with media_capacity():
                        lowres_whole = await finish_thread(
                            encode_lowres_clip,
                            source_path,
                            0.0,
                            total_dur,
                            proxy_dest,
                            include_audio=not bool(transcript_lines),
                        )
                    primary_asset_media = [lowres_whole]
                    fallback_asset_media = bundle.overview_paths

                from schemas.remake_strict_assets import build_v6_remake_asset_schema

                strict_asset_schema = build_v6_remake_asset_schema(snapshot, language)
                receipt_name = strict_asset_schema.__name__

                async def request_assets(segment):
                    return await gateway.analyze_one(
                        index=1,
                        path=primary_asset_media[-1],
                        media_paths=primary_asset_media,
                        fallback_media_paths=fallback_asset_media,
                        prompt="",
                        schema_name="global_key_assets",
                        response_schema=strict_asset_schema.model_json_schema(),
                        include_segment_metadata=False,
                        context=asset_ctx,
                        **({"readmission_segment": segment} if segment else {}),
                    )

                raw = await run_admitted(request_assets, model_config, execution.params, receipt_name)

            if isinstance(raw, dict) and any(
                isinstance(entry, dict) and ("design" in entry or "variants" in entry)
                for grp in ("characters", "scenes", "objects")
                for entry in (raw.get(grp) or [])
            ):
                from services.remake.delivered_output import delivered_assets

                raw = delivered_assets(raw, snapshot, language, aspect_ratio)

            normalized = normalize_global_assets(raw, language, separate_conflicts=True)
            original_names = {
                group: {item["id"]: item["name"] for item in items}
                for group, items in normalized.items()
            }
            if int(execution.params.get("remake_episode_count") or 1) <= 1:
                normalized = _promote_single_episode_base_forms(normalized, identity_catalog)
            if "remake:bindings" not in saved:
                await remake_result_persistence.wait_for_seed(execution.params.get("catalog_previous_task_id"), source)
            bind_opts = {"use_identity_evidence": True} if execution.params.get("remake_identity_evidence") else {}
            bound = await checkpoint(
                "remake:bindings",
                lambda: remake_result_persistence.bind_assets(source, normalized, identity_catalog, **bind_opts),
            )
            aliases = {item["project_asset_id"]: item["aliases"] for item in identity_catalog}
            for group, items in normalized.items():
                source_names = {item["id"]: item["name"] for item in items}
                raw_group_names = original_names.get(group, {})
                for item in bound[group]:
                    item["source_names"] = list(
                        dict.fromkeys(
                            [
                                source_names[item["id"]],
                                *([raw_group_names[item["id"]]] if raw_group_names.get(item["id"]) else []),
                                *aliases.get(item.get("project_asset_id"), []),
                            ]
                        )
                    )
            return bound

        assets = await timed("assets_ms", extract_assets)
        shot_catalog = compact_catalog(assets, snapshot=snapshot, language=language)

        await _report(progress, 42, "detecting_scenes")
        await _report(progress, 55, "generating_storyboards")

        async def report_scene_progress(completed_count: int, total_count: int) -> None:
            await _report(progress, min(87, 55 + round(completed_count * 32 / max(1, total_count))), "generating_storyboards")

        shots_started = time.monotonic()
        raw_shots = await timed(
            "shot_analysis_ms",
            lambda: analyze_frame_sheet_batches(
                source_path=source_path,
                paths=bundle.shot_sheet_paths,
                tail_paths=bundle.tail_frame_paths,
                evidence=evidence,
                audio_evidence=audio_ev,
                gateway=gateway,
                strategy=strategy,
                saved=saved,
                checkpoint=checkpoint,
                report=report_scene_progress,
                catalog=shot_catalog,
                params=execution.params,
                work_dir=work_dir,
                media_mode=media_mode,
            ),
        )
        phase_times["shot_batch_ms"] = round((time.monotonic() - shots_started) * 1000)

        if execution.params.get("remake_action_memory") == "timeline":
            missing = missing_visual_groups(raw_shots, assets)
            if missing:
                async def bind_missing():
                    rendered = render_remake_assets(missing, snapshot, language, aspect_ratio)
                    return await remake_result_persistence.bind_assets(
                        source,
                        normalize_global_assets(rendered, language),
                        await remake_result_persistence.project_catalog(source),
                    )

                extra_assets = await checkpoint("remake:shot-bindings", bind_missing)
                assets = {group: [*items, *extra_assets[group]] for group, items in assets.items()}

        catalog = compact_catalog(assets, snapshot=snapshot, language=language)
        raw_prompts = bind_shot_references(raw_shots, assets, registered_ids=True)
        if shot_limit:
            raw_prompts = finalize_generation_shots(raw_prompts, language)
        prompts = [
            prepare_remake_prompt(
                raw,
                catalog,
                snapshot,
                language,
                strategy_key=strategy,
                duration_seconds=bundle.durations[index],
            )
            for index, raw in enumerate(raw_prompts)
        ]

        await _report(progress, 88, "persisting")
        analysis_requests = [dict(item) for item in gateway.timings]
        metadata = {
            "pipeline": "frame_sheets_micro_batch_v6",
            "media_mode": media_mode,
            "asr_status": audio_ev.get("asr_status", "not_configured"),
            "overview_sheet_count": len(bundle.overview_paths),
            "segment_count": len(bundle.shot_sheet_paths),
            "asset_call_count": int("model:remake:RemakeAssets:1" not in saved),
            "prompt_call_count": sum(
                t["schema_name"] in {"professional_video_prompt_material", "short_video_storyboard", "frame_sheet_storyboard"}
                for t in analysis_requests
            ),
            "boundary_checks": 0,
            "draft_call_count": 0,
            "asset_count": sum(len(assets[key]) for key in ("characters", "scenes", "objects")),
            "shot_count": len(prompts),
            "unresolved_reference_count": sum(len(shot.get("unresolved_asset_refs", [])) for shot in raw_prompts),
            "model_config_id": model_config.id,
            "model_name": model_config.model,
            "analysis_requests": analysis_requests,
            "analysis_duration_ms": sum(int(item.get("duration_ms", 0)) for item in analysis_requests),
            "decomposition_duration_ms": max(0, round((self.clock() - pipeline_started_at) * 1000)),
            "phase_times": phase_times,
            "speech_boundary_reviews": [],
        }
        return RemakePipelineResult(
            assets=assets,
            prompt_document={"prompts": prompts},
            metadata=metadata,
            token_usage=dict(gateway.usage),
        )


async def _async_val(value: Any) -> Any:
    return value


def _promote_single_episode_base_forms(
    normalized: dict[str, list[dict[str, Any]]],
    identity_catalog: list[dict[str, Any]],
) -> dict[str, list[dict[str, Any]]]:
    """单集重制中，若新主体尚无主卡且无不带 # 的主条目，将首套造型直接作为主卡，避免生成提示词完全一致的重复衍生形态卡。"""
    from services.remake.persistence import named_form

    promoted: dict[str, list[dict[str, Any]]] = {}
    for group, catalog_type in (("characters", "character"), ("scenes", "scene"), ("objects", "object")):
        known_bases = {
            str(entry["name"]).strip()
            for entry in identity_catalog
            if entry.get("type") == catalog_type and str(entry.get("name", "")).strip()
        }
        rows = [dict(item) for item in normalized.get(group, [])]
        for item in rows:
            base, form = named_form(item["name"])
            if not form:
                known_bases.add(base)
        for item in rows:
            base, form = named_form(item["name"])
            if form and base not in known_bases:
                item["name"] = base
                known_bases.add(base)
        promoted[group] = rows
    return {**normalized, **promoted}


def _read_cached_sheets(
    directory: Path | None,
    cached: tuple[list[Path], list[float]],
) -> RemakeSheetsBundle | None:
    if directory is None:
        return None
    overview_file = directory / "overview.json"
    boundaries_file = directory / "boundaries.json"
    if not (overview_file.is_file() and boundaries_file.is_file()):
        return None
    try:
        overview_meta = json.loads(overview_file.read_text())
        boundaries = json.loads(boundaries_file.read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(overview_meta, dict) or not isinstance(boundaries, dict):
        return None
    shot_paths, durations = cached
    overview_names = overview_meta.get("files") or []
    if not overview_names or not all(isinstance(n, str) for n in overview_names):
        return None
    overview_paths = [directory / name for name in overview_names]
    if any(p.parent != directory or not p.is_file() or p.stat().st_size == 0 for p in overview_paths):
        return None
    tail_paths = []
    for index, shot_path in enumerate(shot_paths, start=1):
        span = boundaries.get(shot_path.name)
        if not isinstance(span, dict):
            return None
        tail_name = span.get("tail_file") or f"tail-{index:03d}.jpg"
        tail_path = directory / tail_name
        if tail_path.parent != directory or not tail_path.is_file() or tail_path.stat().st_size == 0:
            return None
        tail_paths.append(tail_path)
    return RemakeSheetsBundle(
        overview_paths=overview_paths,
        shot_sheet_paths=shot_paths,
        tail_frame_paths=tail_paths,
        durations=durations,
        boundaries=boundaries,
        overview_timeline=overview_meta.get("timeline") or [],
    )


async def _report(callback: ProgressCallback | None, value: int, stage: str) -> None:
    if callback is not None:
        await callback(value, stage)


def _probe_media_duration(path: Path) -> float:
    try:
        return probe_media_duration(path)
    except RuntimeError as error:
        raise RemakePipelineError(str(error)) from error


remake_decomposition_pipeline = RemakeDecompositionPipeline()
