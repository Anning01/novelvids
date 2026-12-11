"""Independent source-grounded shot requests. No shot waits for another model response."""
import asyncio
import time
from contextlib import aclosing
from collections import defaultdict
from hashlib import sha256

from models.asset import Asset



async def analyze_source_shots(paths, durations, evidence, gateway, strategy, saved, report, catalog):
    async def ready():
        for path, duration in zip(paths, durations, strict=True):
            yield path, duration, evidence[path.name]["interval"], len(paths)

    return await analyze_ready_shots(ready(), gateway, strategy, saved, report, catalog)


async def analyze_ready_shots(ready, gateway, strategy, saved, report, catalog):
    completed = sum(key.startswith("model:remake:RemakeShot:") and key.rsplit(":", 1)[1].isdigit() for key in saved)
    from services.creation_agent.skill_execution import current_execution
    from schemas.remake_motion import shot_contracts
    shot_schema, _ = shot_contracts(getattr(current_execution.get(), "params", {}))
    schema = shot_schema.model_json_schema()
    tasks = []
    returned = {}

    async def shot(i, path, previous, facts, total):
        nonlocal completed
        key = f'model:remake:RemakeShot:{i}'
        if key in saved:
            return {**saved[key], 'shot_index': i, 'file': path.name, 'source_interval': facts['source_interval']}
        prior = returned.get(i - 1) or saved.get(f'model:remake:RemakeShot:{i-1}')
        if facts['source_interval'] and 'output_seconds' in facts['source_interval'] and prior:
            from services.remake.handoff import end_state_memory
            facts['confirmed_handoff'] = end_state_memory(prior, i - 1)
        result = await gateway.analyze_one(index=i, path=path, prompt='', context=facts,
            schema_name='professional_video_prompt_material', response_schema=schema, previous_path=previous)
        returned[i] = result
        completed += 1
        if report:
            await report(completed, total)
        return {**result, 'shot_index': i, 'file': path.name, 'source_interval': facts['source_interval']}

    previous = previous_interval = None
    try:
        async with aclosing(ready):
            async for path, duration, interval, total in ready:
                if not tasks and report:
                    await report(completed, total)
                facts = {'assets': catalog, 'duration_seconds': interval.get('output_seconds', duration) if interval else duration, 'storyboard_strategy': strategy,
                         'source_interval': interval}
                if previous:
                    facts['preceding_source_interval'] = previous_interval
                tasks.append(asyncio.create_task(shot(len(tasks) + 1, path, previous, facts, total)))
                previous, previous_interval = path, interval
        results = await asyncio.gather(*tasks, return_exceptions=True)
    finally:
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
    for result in results:
        if isinstance(result, BaseException):
            raise result
    return list(results)


async def stream_source_analysis(detector, source_path, directory, gateway, strategy, catalog, saved,
                                 checkpoint, report, phase_times, *, cache):
    from services.remake.checkpoints import shot_evidence, write_scene_manifest
    from services.remake.media_capacity import finish_thread, media_capacity
    from services.remake.pipeline import RemakePipelineError
    from utils.messages import localized_message

    paths, durations, evidence = [], [], {}
    started = time.monotonic()
    first_ready = None
    previous_timeline = saved.get("remake:timeline")

    async def verify(key, value):
        async def snapshot():
            return value
        if await checkpoint(key, snapshot) != value:
            raise RemakePipelineError(localized_message('切片内容或边界已变化，不能复用旧分镜'))

    async def ready():
        nonlocal first_ready
        async with media_capacity(), aclosing(detector.ready_clips(source_path, directory)) as clips:
            async for path, interval, total in clips:
                duration = interval["end_seconds"] - interval["start_seconds"]
                item = await finish_thread(shot_evidence, path, duration, interval)
                if previous_timeline is not None and (len(previous_timeline) != total or previous_timeline.get(path.name) != item):
                    raise RemakePipelineError(localized_message('切片内容或边界已变化，不能复用旧分镜'))
                await verify("remake:clip:" + path.name, {**item, "total": total})
                paths.append(path)
                durations.append(duration)
                evidence[path.name] = item
                if first_ready is None:
                    first_ready = time.monotonic()
                    phase_times["first_clip_ready_ms"] = round((first_ready - started) * 1000)
                yield path, duration, interval, total
        await verify("remake:timeline", evidence)
        if cache:
            write_scene_manifest(directory, paths, durations)
        phase_times["media_ms"] = round((time.monotonic() - started) * 1000)

    results = await analyze_ready_shots(ready(), gateway, strategy, saved, report, catalog)
    phase_times["shot_analysis_ms"] = round((time.monotonic() - first_ready) * 1000) if first_ready is not None else 0
    return paths, durations, results


def missing_visual_groups(shots, assets):
    """Recover empty inventory categories from subjects explicitly observed in this episode."""
    groups = {kind: group for kind, group in (('character', 'characters'), ('scene', 'scenes'), ('object', 'objects')) if not assets.get(group)}
    missing = {}
    for shot in shots:
        for ref in shot['asset_refs']:
            group = groups.get(ref['asset_type'])
            if not group:
                continue
            name = ref['asset_name'].strip()
            if not name:
                continue
            entries = missing.setdefault(group, {})
            description = ref.get('visual_description') or name
            if name.casefold() not in entries:
                limit = Asset._meta.fields_map["canonical_name"].max_length
                canonical = name if len(name) <= limit else name[:limit-9] + "-" + sha256(name.encode()).hexdigest()[:8]
                entries[name.casefold()] = {'name': canonical, 'description': description, 'visual_fields': {}, 'source_names': [name]}
            asset = entries[name.casefold()]
            if asset['description'] == name:
                asset['description'] = description
    return {group: list(entries.values()) for group, entries in missing.items()}


def bind_shot_references(shots, assets, *, registered_ids=False):
    """IDs are shot-local unless the request received the bound episode catalog."""
    by_id = {}
    by_name = defaultdict(list)
    timed = []
    for group, kind in (('characters', 'character'), ('scenes', 'scene'), ('objects', 'object')):
        for asset in assets.get(group, []):
            if registered_ids:
                by_id[kind, asset['id']] = asset
            if asset.get('appearances'):
                timed.append((kind, asset))
            names = {asset['name'], *(asset.get('aliases') or []), *(asset.get('source_names') or [])}
            if asset.get('form_name'):
                names.add(asset['name'].partition('#')[0])
            for name in {value.strip().casefold() for value in names}:
                by_name[kind, name].append(asset)
    bound = []
    for shot in shots:
        resolved, missing = [], []
        for ref in shot['asset_refs']:
            matches = by_name[ref['asset_type'], ref['asset_name'].strip().casefold()]
            supplied = by_id.get((ref['asset_type'], ref['asset_id']))
            if supplied is not None and (not matches or supplied in matches):
                matches = [supplied]
            if len(matches) == 1:
                item = matches[0]
                resolved.append({**ref, 'asset_id': item['id'], 'asset_name': item['name']})
            else:
                missing.append(ref)
        interval = shot.get('source_interval')
        present_names = []
        if interval:
            resolved_ids = {ref['asset_id'] for ref in resolved}
            for kind, asset in timed:
                if any(span['start_seconds'] < interval['end_seconds'] and interval['start_seconds'] < span['end_seconds']
                       for span in asset['appearances']):
                    present_names.append(asset['name'])
                    if asset['id'] not in resolved_ids:
                        resolved.append({'asset_id': asset['id'], 'asset_name': asset['name'], 'asset_type': kind})
                        resolved_ids.add(asset['id'])
        item = {**shot, 'asset_refs': resolved, **({'unresolved_asset_refs': missing} if missing else {})}
        if present_names and shot.get('visible_asset_names') is not None:
            item['visible_asset_names'] = list(dict.fromkeys([*shot['visible_asset_names'], *present_names]))
        bound.append(item)
    return bound


async def analyze_short_storyboard(source_path, paths, evidence, gateway, strategy, saved, checkpoint, report, catalog, params):
    """Read the short film once, then commit each validated shot under its normal receipt key."""
    from schemas.remake_motion import shot_contracts
    _, RemakeShortStoryboard = shot_contracts(params)
    direct = params.get("remake_action_memory") == "timeline"
    from services.remake.delivered_output import delivered_batch
    results = {}
    intervals = []
    for i, path in enumerate(paths, 1):
        stored = saved.get(f'model:remake:RemakeShot:{i}')
        if stored is not None:
            results[i] = stored
        else:
            span = {"sequence": i, **evidence[path.name]["interval"]}
            prior = saved.get(f'model:remake:RemakeShot:{i-1}')
            if "output_seconds" in span and prior:
                from services.remake.handoff import end_state_memory
                span["confirmed_handoff"] = end_state_memory(prior, i-1)
            intervals.append(span)
    await report(len(results), len(paths))
    async def save(i, material):
        async def value():
            return material
        results[i] = await checkpoint(f"model:remake:RemakeShot:{i}", value)

    if intervals:
        # The original batch receipt survives a crash between individual local commits.
        stored_batch = saved.get("model:remake:RemakeShortStoryboard:1")
        if stored_batch is not None and direct:
            material = delivered_batch(stored_batch, [{"sequence": i, **evidence[p.name]["interval"]} for i,p in enumerate(paths,1)])
        elif stored_batch is not None:
            batch = RemakeShortStoryboard.model_validate({key: stored_batch[key] for key in ("looks", "shots")})
            indices = {shot.sequence for shot in batch.shots}
            source_intervals = [{"sequence": i, **evidence[p.name]["interval"]} for i,p in enumerate(paths,1)
                                if i in indices]
            material = batch.materialize(source_intervals)
        else:
            from services.remake.short_admission import run_admitted
            async def input_manifest():
                return {"intervals": intervals}
            if await checkpoint("remake:short-input", input_manifest) != {"intervals": intervals}:
                raise ValueError("Requested shot intervals changed")
            async def request(segment):
                return await gateway.analyze_one(index=1, path=source_path, prompt="", schema_name="short_video_storyboard",
                    response_schema=RemakeShortStoryboard.model_json_schema(), include_segment_metadata=False,
                    context={"assets": catalog, "intervals": intervals, "storyboard_strategy": strategy},
                    **({"readmission_segment": segment} if segment else {}))
            try:
                raw = await run_admitted(request, gateway.config, params, "RemakeShortStoryboard")
            except (Exception, asyncio.CancelledError) as exc:
                from services.remake.output_recovery import latest_response_text, recover_short_rows
                material = {}
                for segment in ("1-readmit", "1"):
                    text = await latest_response_text(params["task_id"], f"model:remake:RemakeShortStoryboard:{segment}")
                    if text:
                        material = recover_short_rows(text, intervals, RemakeShortStoryboard)
                        break
                for i, item in material.items():
                    await save(i, item)
                if isinstance(exc, asyncio.CancelledError) or len(material) != len(intervals):
                    raise
            else:
                material = delivered_batch(raw, intervals) if direct else RemakeShortStoryboard.model_validate(raw).materialize(intervals)
        if not direct and not {span["sequence"] for span in intervals}.issubset(material):
            raise ValueError("Saved storyboard does not cover every unfinished source interval")
        for span in intervals:
            i = span["sequence"]
            if i not in results and i in material:
                await save(i, material[i])
        await report(len(results), len(paths))
    return [{**results[i], "shot_index": i, "file": path.name, "source_interval": evidence[path.name]["interval"]}
            for i,path in enumerate(paths,1) if i in results]


def _norm_speech_chars(text: str) -> str:
    return "".join(ch.casefold() for ch in (text or "") if ch.isalnum())


def _attach_asr_dialogue_timestamps(lines: list[str], utterances: list[dict]) -> list[str]:
    """当模型漏写对白行首起止秒数时，依据本区间 SeedASR 毫秒级时间戳做无歧义确定性归位。"""
    from prompts.storyboard import split_storyboard_voice_track
    from services.remake.handoff import _RANGE, normalize_voice_timestamp_prefix

    if not lines:
        return lines
    normalized_lines = [normalize_voice_timestamp_prefix(str(line)) for line in lines]
    if not utterances or all(_RANGE.match(line) for line in normalized_lines):
        return normalized_lines

    prepared_utts = []
    for u in utterances:
        if not isinstance(u, dict):
            continue
        u_norm = _norm_speech_chars(str(u.get("text") or ""))
        u_start = u.get("start_seconds")
        u_end = u.get("end_seconds")
        if u_norm and isinstance(u_start, (int, float)) and isinstance(u_end, (int, float)) and u_end > u_start:
            prepared_utts.append((float(u_start), float(u_end), u_norm))
    if not prepared_utts:
        return normalized_lines

    u_cursor = 0
    char_cursor = 0
    out: list[str] = []
    for line in normalized_lines:
        if _RANGE.match(line):
            out.append(line)
            continue
        _, body = split_storyboard_voice_track(line)
        body_norm = _norm_speech_chars(body or line)
        if len(body_norm) < 2:
            out.append(line)
            continue
        matched_span: tuple[float, float] | None = None
        for idx in range(u_cursor, len(prepared_utts)):
            u_start, u_end, u_norm = prepared_utts[idx]
            search_from = char_cursor if idx == u_cursor else 0
            pos = u_norm.find(body_norm, search_from)
            if pos >= 0:
                total = max(1, len(u_norm))
                end_pos = min(total, pos + len(body_norm))
                seg_start = round(u_start + (u_end - u_start) * (pos / total), 3)
                seg_end = round(u_start + (u_end - u_start) * (end_pos / total), 3)
                if seg_end <= seg_start:
                    seg_end = round(min(u_end, seg_start + 0.2), 3)
                matched_span = (seg_start, seg_end)
                if end_pos >= total:
                    u_cursor = idx + 1
                    char_cursor = 0
                else:
                    u_cursor = idx
                    char_cursor = end_pos
                break
            if search_from == 0 and u_norm in body_norm and len(u_norm) >= 4:
                matched_span = (round(u_start, 3), round(u_end, 3))
                u_cursor = idx + 1
                char_cursor = 0
                break
            if search_from == 0:
                line_bigrams = {body_norm[k : k + 2] for k in range(len(body_norm) - 1)}
                utt_bigrams = {u_norm[k : k + 2] for k in range(len(u_norm) - 1)}
                if line_bigrams and utt_bigrams:
                    overlap = len(line_bigrams & utt_bigrams) / min(len(line_bigrams), len(utt_bigrams))
                    if overlap >= 0.65:
                        matched_span = (round(u_start, 3), round(u_end, 3))
                        u_cursor = idx + 1
                        char_cursor = 0
                        break
        if matched_span is not None:
            out.append(f"{matched_span[0]:g}s-{matched_span[1]:g}s: {line.strip()}")
        else:
            out.append(line)
    return out


def _can_split_failed_batch(exc: BaseException) -> bool:
    if isinstance(exc, asyncio.CancelledError):
        return False
    if getattr(exc, "public_model_error", None) is not None:
        return False
    code = getattr(exc, "error_code", None)
    if code == "REMAKE_ANALYSIS_OUTPUT_INVALID":
        return True
    if code not in {None, "REMAKE_VIDEO_ANALYSIS_FAILED", "REMAKE_ANALYSIS_FAILED"}:
        return False
    text = str(exc).casefold()
    return any(
        marker in text
        for marker in (
            "output validation",
            "validation error",
            "json",
            "输出被截断",
            "格式无效",
        )
    )


async def analyze_frame_sheet_batches(
    *,
    source_path,
    paths,
    tail_paths,
    evidence,
    audio_evidence,
    gateway,
    strategy,
    saved,
    checkpoint,
    report,
    catalog,
    params,
    work_dir,
    media_mode: str = "frames",
):
    """默认单镜并发（1..N 每镜独立并发发送关键帧网格拼图与前置 ASR 台词），按单镜 Receipt 幂等落盘。"""
    from schemas.remake_motion import shot_contracts
    from services.remake.audio_evidence import slice_shot_audio
    from services.remake.delivered_output import delivered_batch
    from services.remake.frame_sheets import encode_lowres_clip
    from services.remake.media_capacity import finish_thread, media_capacity
    from services.remake.short_admission import run_admitted

    _, RemakeShortStoryboard = shot_contracts(params)
    direct = params.get("remake_action_memory") == "timeline"
    batch_size = max(1, int(params.get("remake_batch_shots") or 1))
    has_asr = (audio_evidence or {}).get("asr_status") == "ok"

    results = {}
    for i in range(1, len(paths) + 1):
        stored = saved.get(f"model:remake:RemakeShot:{i}")
        if stored is not None:
            results[i] = stored

    progress_lock = asyncio.Lock()
    if report:
        await report(len(results), len(paths))

    async def save_shot(i: int, material: dict) -> None:
        async def value():
            return material

        committed = await checkpoint(f"model:remake:RemakeShot:{i}", value)
        async with progress_lock:
            results[i] = committed
            if report:
                await report(len(results), len(paths))

    batches = [
        (b_idx, list(range(start, min(len(paths) + 1, start + batch_size))))
        for b_idx, start in enumerate(range(1, len(paths) + 1, batch_size), start=1)
    ]

    async def run_batch(b_idx: int, seqs: list[int], *, segment_label: str | None = None) -> None:
        pending_seqs = [i for i in seqs if i not in results]
        if not pending_seqs:
            return
        seg_key = segment_label or str(b_idx)

        intervals = []
        for pos, i in enumerate(pending_seqs):
            raw_span = dict(evidence[paths[i - 1].name]["interval"])
            raw_span.pop("tail_file", None)
            audio_slice = slice_shot_audio(
                audio_evidence or {},
                float(raw_span["start_seconds"]),
                float(raw_span["end_seconds"]),
            )
            span = {
                "sequence": i,
                **raw_span,
                "audio_cues": audio_slice["audio_cues"],
            }
            if has_asr:
                span["heard_utterances"] = audio_slice["heard_utterances"]
            if pos == 0 and i > 1:
                prior = results.get(i - 1) or saved.get(f"model:remake:RemakeShot:{i - 1}")
                if "output_seconds" in span and prior:
                    from services.remake.handoff import end_state_memory

                    span["confirmed_handoff"] = end_state_memory(prior, i - 1)
            intervals.append(span)

        stored_batch = saved.get(f"model:remake:RemakeShortStoryboard:{seg_key}")
        if stored_batch is not None and direct:
            batch_intervals = [{"sequence": i, **evidence[paths[i - 1].name]["interval"]} for i in seqs]
            material = delivered_batch(stored_batch, batch_intervals)
        elif stored_batch is not None:
            batch_obj = RemakeShortStoryboard.model_validate(
                {key: stored_batch[key] for key in ("looks", "shots")}
            )
            indices = {shot.sequence for shot in batch_obj.shots}
            sub_intervals = [
                {"sequence": i, **evidence[paths[i - 1].name]["interval"]}
                for i in seqs
                if i in indices
            ]
            material = batch_obj.materialize(sub_intervals)
        else:
            input_key = f"remake:short-input:{seg_key}"

            async def input_manifest():
                return {"intervals": intervals}

            if await checkpoint(input_key, input_manifest) != {"intervals": intervals}:
                raise ValueError("Requested shot intervals changed")

            sheet_media = []
            first_seq = pending_seqs[0]
            has_previous_tail = False
            if (
                first_seq > 1
                and first_seq - 2 < len(tail_paths)
                and tail_paths[first_seq - 2] is not None
                and tail_paths[first_seq - 2].is_file()
            ):
                sheet_media.append(tail_paths[first_seq - 2])
                has_previous_tail = True
            sheet_media.extend(paths[i - 1] for i in pending_seqs)

            primary_media = sheet_media
            fallback_media = None
            if media_mode == "video_lowres" and source_path.is_file():
                clip_start = float(intervals[0]["start_seconds"])
                clip_dur = max(0.2, float(intervals[-1]["end_seconds"]) - clip_start)
                clip_dest = work_dir / "lowres" / f"batch-{seg_key}.mp4"
                async with media_capacity():
                    lowres = await finish_thread(
                        encode_lowres_clip,
                        source_path,
                        clip_start,
                        clip_dur,
                        clip_dest,
                        include_audio=not has_asr,
                    )
                primary_media = [lowres]
                fallback_media = sheet_media

            batch_context = {
                "assets": catalog,
                "intervals": intervals,
                "storyboard_strategy": strategy,
                "has_asr": has_asr,
                "has_previous_tail": has_previous_tail,
            }

            async def request(segment):
                effective_seg = segment or (seg_key if segment_label is not None else None)
                return await gateway.analyze_one(
                    index=b_idx,
                    path=primary_media[-1],
                    media_paths=primary_media,
                    fallback_media_paths=fallback_media,
                    prompt="",
                    schema_name="frame_sheet_storyboard",
                    response_schema=RemakeShortStoryboard.model_json_schema(),
                    include_segment_metadata=False,
                    context=batch_context,
                    **({"readmission_segment": effective_seg} if effective_seg else {}),
                )

            try:
                raw = await run_admitted(
                    request,
                    gateway.config,
                    params,
                    "RemakeShortStoryboard",
                    segment=seg_key,
                )
            except (Exception, asyncio.CancelledError) as exc:
                from services.remake.output_recovery import latest_response_text, recover_short_rows

                material = {}
                for seg in (f"{seg_key}-frames", f"{seg_key}-readmit", seg_key):
                    text = await latest_response_text(
                        params["task_id"],
                        f"model:remake:RemakeShortStoryboard:{seg}",
                    )
                    if text:
                        material = recover_short_rows(text, intervals, RemakeShortStoryboard)
                        if material:
                            break
                for seq_no, item in material.items():
                    await save_shot(seq_no, item)
                remaining = [i for i in pending_seqs if i not in results]
                if not remaining:
                    return
                if len(pending_seqs) > 1 and _can_split_failed_batch(exc):
                    sub_tasks = [
                        asyncio.create_task(
                            run_batch(b_idx, [seq_no], segment_label=f"{seg_key}-s{seq_no}")
                        )
                        for seq_no in remaining
                    ]
                    try:
                        sub_outcomes = await asyncio.gather(*sub_tasks, return_exceptions=True)
                    finally:
                        for st in sub_tasks:
                            if not st.done():
                                st.cancel()
                        await asyncio.gather(*sub_tasks, return_exceptions=True)
                    for sub_outcome in sub_outcomes:
                        if isinstance(sub_outcome, BaseException):
                            raise sub_outcome
                    return
                raise
            else:
                material = (
                    delivered_batch(raw, intervals)
                    if direct
                    else RemakeShortStoryboard.model_validate(raw).materialize(intervals)
                )

        if not direct and not {span["sequence"] for span in intervals}.issubset(material):
            raise ValueError("Saved storyboard does not cover every unfinished source interval")
        for span in intervals:
            seq_no = span["sequence"]
            if seq_no not in results and seq_no in material:
                shot_item = material[seq_no]
                utts = span.get("heard_utterances") or []
                if isinstance(shot_item, dict) and isinstance(shot_item.get("dialogue"), list):
                    shot_item = {
                        **shot_item,
                        "dialogue": _attach_asr_dialogue_timestamps(shot_item["dialogue"], utts),
                    }
                await save_shot(seq_no, shot_item)

    tasks = [asyncio.create_task(run_batch(b_idx, seqs)) for b_idx, seqs in batches]
    try:
        outcomes = await asyncio.gather(*tasks, return_exceptions=True)
    finally:
        for t in tasks:
            if not t.done():
                t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
    for outcome in outcomes:
        if isinstance(outcome, BaseException):
            raise outcome

    return [
        {
            **results[i],
            "shot_index": i,
            "file": path.name,
            "source_interval": evidence[path.name]["interval"],
        }
        for i, path in enumerate(paths, 1)
        if i in results
    ]
