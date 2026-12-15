"""AI Agent + official `seed-audio-1-5-pe` skill streaming prompt generator & optimizer."""
from __future__ import annotations

import asyncio
from copy import copy
from dataclasses import asdict, is_dataclass
from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from typing import AsyncIterator
from uuid import UUID, uuid4

from ag_ui.core import RunAgentInput
import anyio
from fastapi import HTTPException
from pydantic_ai import BinaryContent
from pydantic_ai.messages import ModelRequest, SystemPromptPart, TextPart, UserPromptPart
from pydantic_ai.models import ModelRequestParameters
from pydantic_ai.ui.ag_ui import AGUIEventStream

from auth.deps import AuthContext, auth_disabled, ensure_novel_access
from config import settings
from models.ai_task import AiTask
from models.chapter import Chapter
from models.config import AiModelConfig
from models.scene import Scene
from models.video_erasure import VideoErasureTask
from prompts.seed_audio import (
    clean_optimized_seed_audio_prompt,
    parse_agent_audio_turn_output,
    render_seed_audio_agent_turn_prompt,
    render_seed_audio_pe_optimization_prompt,
)
from prompts.skill_pack import ROOT as RUNTIME_SKILLS_ROOT
from schemas.creation_agent import AgentConfiguration
from schemas.video_erasure import AudioAgentTurnIn, AudioPromptOptimizeIn
from services.balance import ensure_solvent
from services.billing.platform import active_model_call, finish_model_call
from services.billing.recorder import _consume_team_balance, billing_recorder
from services.creation_agent.handler import configured_model
from services.language import configured_language
from services.media_processing import run_media_async
from services.model_concurrency import model_slots
from services.model_resolution import resolve_scope_configs
from services.seed_audio.media import materialize_media_ref
from services.video_erasure.service import _local_media_file, _safe_erasure_ref, get_erasure_task
from utils.enums import AiTaskTypeEnum
from utils.messages import localized_message

logger = logging.getLogger(__name__)

SEED_AUDIO_SKILL_NAME = "seed-audio-1-5-pe"
RUNTIME_AUDIO_OPTIMIZERS_ROOT = RUNTIME_SKILLS_ROOT / "audio-optimizers"
MAX_SAMPLED_KEYFRAMES = 4
SSE_KEEPALIVE_SECONDS = 5.0
SSE_KEEPALIVE_FRAME = ": keepalive\n\n"
_STREAM_END = object()


async def _iter_with_keepalive(
    source: AsyncIterator[object],
    *,
    interval_seconds: float | None = None,
) -> AsyncIterator[tuple[bool, object]]:
    """Yield `(is_keepalive, item)` from `source`, emitting keepalives during silent reasoning pauses."""
    timeout = SSE_KEEPALIVE_SECONDS if interval_seconds is None else interval_seconds
    queue: asyncio.Queue[tuple[str, object]] = asyncio.Queue()

    async def _produce() -> None:
        try:
            async for item in source:
                await queue.put(("item", item))
        except BaseException as exc:
            await queue.put(("error", exc))
        finally:
            await queue.put(("end", _STREAM_END))

    producer = asyncio.create_task(_produce())
    try:
        while True:
            try:
                tag, payload = await asyncio.wait_for(queue.get(), timeout=timeout)
            except TimeoutError:
                yield (True, None)
                continue
            if tag == "item":
                yield (False, payload)
            elif tag == "error":
                assert isinstance(payload, BaseException)
                raise payload
            else:
                break
    finally:
        if not producer.done():
            producer.cancel()
            await asyncio.gather(producer, return_exceptions=True)


class SeedAudioPromptSkillLoader:
    """Loads the frozen official `seed-audio-1-5-pe` runtime skill package without executing files."""

    def __init__(
        self,
        *,
        runtime_root: Path = RUNTIME_AUDIO_OPTIMIZERS_ROOT,
        optional_root: Path | None = None,
    ) -> None:
        self.runtime_root = runtime_root
        self.optional_root = optional_root

    def load_files(self) -> dict[str, str]:
        candidates: list[Path] = []
        opt_root = self.optional_root or Path(settings.CREATION_AGENT_OPTIONAL_SKILLS_PATH or "")
        if str(opt_root).strip():
            candidates.append((opt_root / SEED_AUDIO_SKILL_NAME).resolve())
        candidates.append((self.runtime_root / SEED_AUDIO_SKILL_NAME).resolve())

        for package in candidates:
            entry = package / "SKILL.md"
            if not entry.is_file():
                continue
            files: dict[str, str] = {}
            for path in sorted(package.rglob("*")):
                if (
                    path.is_file()
                    and path.suffix in {".md", ".txt", ".json"}
                    and path.resolve().is_relative_to(package)
                ):
                    files[path.relative_to(package).as_posix()] = path.read_text(encoding="utf-8")
            if "SKILL.md" in files:
                return files
        raise HTTPException(500, localized_message("系统缺少官方 seed-audio-1-5-pe 提示词技能包"))


class VideoKeyframeSampler:
    """Samples up to 4 lightweight JPEG keyframes from an authorized source video for multimodal sound design."""

    @staticmethod
    async def verify_source_access(source_media_ref: str, ctx: AuthContext) -> None:
        _safe_erasure_ref(source_media_ref)
        if auth_disabled():
            return
        expected_segment = f"/video-erasure/sources/{ctx.team_id or 0}/"
        if expected_segment in source_media_ref:
            return
        # Fallback check for existing task references owned by this team/user
        query = VideoErasureTask.filter(source_media_ref=source_media_ref)
        if ctx.team_id is not None:
            query = query.filter(team_id=ctx.team_id)
        elif ctx.user is not None:
            query = query.filter(user_id=ctx.user.id)
        if not await query.exists():
            raise HTTPException(403, localized_message("无权访问该视频素材"))

    async def sample_frames(
        self,
        source_media_ref: str | None,
        *,
        duration_seconds: float | None,
        ctx: AuthContext,
    ) -> list[bytes]:
        ref = (source_media_ref or "").strip()
        if not ref:
            return []
        await self.verify_source_access(ref, ctx)
        if ref.startswith("/media/") and not _local_media_file(ref).is_file():
            return []

        total_dur = float(duration_seconds) if (duration_seconds and duration_seconds > 0) else 8.0
        timestamps = self._sample_timestamps(total_dur, count=MAX_SAMPLED_KEYFRAMES)
        frames: list[bytes] = []
        try:
            async with materialize_media_ref(ref) as video_path:
                with TemporaryDirectory(prefix="sa-pe-frames-") as tmp_dir:
                    out_dir = Path(tmp_dir)
                    for idx, ts in enumerate(timestamps):
                        frame_file = out_dir / f"frame-{idx}.jpg"
                        await run_media_async(
                            [
                                "ffmpeg",
                                "-y",
                                "-ss",
                                f"{ts:.2f}",
                                "-i",
                                str(video_path),
                                "-frames:v",
                                "1",
                                "-vf",
                                "scale='min(512,iw)':-2",
                                "-q:v",
                                "5",
                                str(frame_file),
                            ],
                            check=True,
                            capture_output=True,
                            timeout=15,
                        )
                        if frame_file.is_file():
                            data = await asyncio.to_thread(frame_file.read_bytes)
                            if data:
                                frames.append(data)
        except Exception as exc:
            logger.debug("Keyframe sampling skipped for %s (%s)", ref, type(exc).__name__)
            return []
        return frames

    @staticmethod
    def _sample_timestamps(duration_seconds: float, *, count: int) -> list[float]:
        safe_dur = max(0.5, min(duration_seconds, 360.0))
        if safe_dur <= 2.0 or count <= 1:
            return [round(safe_dur * 0.35, 2)]
        ratios = [0.12, 0.38, 0.65, 0.88][:count]
        return [round(min(safe_dur - 0.1, max(0.0, safe_dur * r)), 2) for r in ratios]


class SeedAudioPromptOptimizer:
    """Coordinates context assembly, LLM model selection, streaming SSE output, and usage settlement."""

    def __init__(
        self,
        *,
        skill_loader: SeedAudioPromptSkillLoader | None = None,
        frame_sampler: VideoKeyframeSampler | None = None,
    ) -> None:
        self.skill_loader = skill_loader or SeedAudioPromptSkillLoader()
        self.frame_sampler = frame_sampler or VideoKeyframeSampler()

    async def resolve_model(self, team_id: int | None, *, prefer_vision: bool) -> AiModelConfig:
        effective_team = team_id if settings.AUTH_ENABLED else None
        priority = (
            (
                AiTaskTypeEnum.remake_decomposition.value,
                AiTaskTypeEnum.creation_agent.value,
                AiTaskTypeEnum.prompt_optimization.value,
                AiTaskTypeEnum.project_analysis.value,
                AiTaskTypeEnum.extraction.value,
            )
            if prefer_vision
            else (
                AiTaskTypeEnum.creation_agent.value,
                AiTaskTypeEnum.prompt_optimization.value,
                AiTaskTypeEnum.project_analysis.value,
                AiTaskTypeEnum.remake_decomposition.value,
                AiTaskTypeEnum.extraction.value,
            )
        )
        for task_type in priority:
            configs = await resolve_scope_configs(task_type, effective_team)
            if configs:
                return copy(configs[0])
        raise HTTPException(
            422,
            localized_message("暂未配置可用的创作助手或视频理解模型，请先在「模型配置」中启用后再试"),
        )

    async def load_episode_script(self, chapter_id: int | None, ctx: AuthContext) -> str:
        if not chapter_id:
            return ""
        chapter = await Chapter.get_or_none(id=chapter_id)
        if chapter is None:
            return ""
        await ensure_novel_access(chapter.novel_id, ctx)
        scenes = await Scene.filter(chapter_id=chapter.id).order_by("sequence", "id")
        lines: list[str] = []
        for idx, sc in enumerate(scenes, start=1):
            body = ((sc.prompt or "").strip() or (sc.description or "").strip())
            if body:
                seq = int(sc.sequence or idx)
                lines.append(f"【镜头 {seq}】\n{body}")
        return "\n\n".join(lines)[:6000]

    async def prepare(self, body: AudioPromptOptimizeIn, ctx: AuthContext) -> dict:
        skill_files = self.skill_loader.load_files()
        episode_script = await self.load_episode_script(body.chapter_id, ctx)
        # Verify at least one active LLM exists and team is solvent before starting SSE response
        has_media = bool((body.source_media_ref or "").strip())
        chosen = await self.resolve_model(ctx.team_id, prefer_vision=has_media)
        user_id = ctx.user.id if ctx.user else None
        await ensure_solvent(ctx.team_id, user_id)
        language = await configured_language()
        return {
            "skill_files": skill_files,
            "episode_script": episode_script,
            "chosen": chosen,
            "language": language,
            "user_id": user_id,
        }

    async def stream(
        self,
        body: AudioPromptOptimizeIn,
        ctx: AuthContext,
        prepared: dict,
    ) -> AsyncIterator[str]:
        skill_files: dict[str, str] = prepared["skill_files"]
        episode_script: str = prepared["episode_script"]
        chosen: AiModelConfig = prepared["chosen"]
        language: str = prepared["language"]
        user_id: int | None = prepared["user_id"]

        def event(kind: str, **payload: object) -> str:
            return "data: " + json.dumps({"type": kind, **payload}, ensure_ascii=False) + "\n\n"

        yield event(
            "step",
            step="extracting_frames",
            message=localized_message("正在读取视频画面与场景上下文…"),
        )

        frames = await self.frame_sampler.sample_frames(
            body.source_media_ref,
            duration_seconds=body.duration_seconds,
            ctx=ctx,
        )
        if not frames and (body.source_media_ref or "").strip():
            # Re-pick text-first model if no frames were extracted
            chosen = await self.resolve_model(ctx.team_id, prefer_vision=False)

        yield event(
            "step",
            step="running_skill",
            skill=SEED_AUDIO_SKILL_NAME,
            model_name=chosen.name,
            has_frames=bool(frames),
            message=localized_message(
                "正在结合视频画面与官方 seed-audio-1-5-pe 技能生成声音提示词…"
                if frames
                else "正在按官方 seed-audio-1-5-pe 技能生成与优化声音提示词…"
            ),
        )

        raw_output = ""
        used_frames = bool(frames)
        try:
            raw_output = ""
            async for is_ping, item in _iter_with_keepalive(
                self._execute_single_attempt(
                    chosen=chosen,
                    skill_files=skill_files,
                    body=body,
                    episode_script=episode_script,
                    frames=frames,
                    language=language,
                    team_id=ctx.team_id,
                    user_id=user_id,
                )
            ):
                if is_ping:
                    yield SSE_KEEPALIVE_FRAME
                    continue
                chunk_kind, delta = item  # type: ignore[misc]
                if chunk_kind == "thinking":
                    yield event("thinking", delta=delta)
                elif chunk_kind == "output":
                    raw_output += delta
                    yield event("output", delta=delta)
        except Exception as first_exc:
            if frames and not raw_output:
                # Fallback to text-only if the configured text model does not support image inputs
                logger.info(
                    "Vision audio-prompt call rejected images (%s); falling back to text-only seed-audio-1-5-pe",
                    type(first_exc).__name__,
                )
                used_frames = False
                text_chosen = await self.resolve_model(ctx.team_id, prefer_vision=False)
                yield event(
                    "step",
                    step="running_skill",
                    skill=SEED_AUDIO_SKILL_NAME,
                    model_name=text_chosen.name,
                    has_frames=False,
                    message=localized_message("当前模型不支持图像输入，已切换文本模式按 seed-audio-1-5-pe 生成…"),
                )
                try:
                    async for is_ping, item in _iter_with_keepalive(
                        self._execute_single_attempt(
                            chosen=text_chosen,
                            skill_files=skill_files,
                            body=body,
                            episode_script=episode_script,
                            frames=[],
                            language=language,
                            team_id=ctx.team_id,
                            user_id=user_id,
                        )
                    ):
                        if is_ping:
                            yield SSE_KEEPALIVE_FRAME
                            continue
                        chunk_kind, delta = item  # type: ignore[misc]
                        if chunk_kind == "thinking":
                            yield event("thinking", delta=delta)
                        elif chunk_kind == "output":
                            raw_output += delta
                            yield event("output", delta=delta)
                except asyncio.CancelledError:
                    raise
                except Exception as retry_exc:
                    logger.warning("Text fallback audio-prompt optimization failed: %s", type(retry_exc).__name__)
                    yield event("error", message=localized_message("AI 提示词生成失败，请检查模型配置后重试"))
                    return
            elif isinstance(first_exc, asyncio.CancelledError):
                raise
            else:
                logger.warning("Audio-prompt optimization failed: %s", type(first_exc).__name__)
                yield event("error", message=localized_message("AI 提示词生成失败，请检查模型配置后重试"))
                return

        cleaned = clean_optimized_seed_audio_prompt(raw_output)
        if not cleaned:
            yield event("error", message=localized_message("模型未返回有效提示词，请重试"))
            return
        yield event(
            "done",
            prompt=cleaned,
            skill=SEED_AUDIO_SKILL_NAME,
            used_visual_frames=used_frames,
        )

    async def _execute_single_attempt(
        self,
        *,
        chosen: AiModelConfig,
        skill_files: dict[str, str],
        body: AudioPromptOptimizeIn,
        episode_script: str,
        frames: list[bytes],
        language: str,
        team_id: int | None,
        user_id: int | None,
    ) -> AsyncIterator[tuple[str, str]]:
        instructions, user_text = render_seed_audio_pe_optimization_prompt(
            skill_files=skill_files,
            user_input=body.user_prompt or "",
            intent_preset=body.intent_preset,
            duration_seconds=body.duration_seconds,
            output_format=body.output_format,
            sample_rate=body.sample_rate,
            episode_script=episode_script,
            has_visual_frames=bool(frames),
            language=language,
        )
        task = await AiTask.create(
            task_type=AiTaskTypeEnum.prompt_optimization.value,
            status=2,
            started_at=datetime.now(timezone.utc),
            request_params={
                "operation": "optimize_seed_audio_prompt",
                "skill": SEED_AUDIO_SKILL_NAME,
                "novel_id": 0,
                "team_id": team_id,
                "user_id": user_id,
                "model_config_id": chosen.id,
                "has_visual_frames": bool(frames),
            },
        )
        model = configured_model(chosen, AgentConfiguration(), structured_output=False)
        protocol = AGUIEventStream(
            run_input=RunAgentInput(
                thread_id=str(task.id),
                run_id=str(task.id),
                messages=[],
                tools=[],
                context=[],
                state={},
                forwarded_props={},
            )
        )
        user_part_content: str | list[object] = (
            [user_text, *(BinaryContent(data=frame, media_type="image/jpeg") for frame in frames)]
            if frames
            else user_text
        )
        messages = [ModelRequest(parts=[SystemPromptPart(instructions), UserPromptPart(user_part_content)])]

        call: dict = {}
        stream = None
        output = ""
        usage: dict = {}
        completed = False

        try:
            async with model_slots.hold(chosen.id):
                await ensure_solvent(team_id, user_id)
                token = active_model_call.set((SimpleNamespace(task_id=task.id, id=None), call))
                try:
                    async with model.request_stream(messages, None, ModelRequestParameters()) as stream:
                        async for item in stream:
                            async for public in protocol.handle_event(item):
                                if public.type == "TEXT_MESSAGE_CONTENT" and public.delta:
                                    output += public.delta
                                    yield ("output", public.delta)
                                elif public.type == "THINKING_TEXT_MESSAGE_CONTENT" and public.delta:
                                    yield ("thinking", public.delta)
                    if not output.strip():
                        raise ValueError("empty_prompt_output")
                    completed = True
                finally:
                    active_model_call.reset(token)
        except asyncio.CancelledError:
            task.status = 5
            raise
        finally:
            with anyio.CancelScope(shield=True):
                task.status = 3 if completed else (task.status if task.status == 5 else 4)
                task.finished_at = datetime.now(timezone.utc)
                if stream is not None:
                    raw_usage = stream.usage()
                    usage = asdict(raw_usage) if is_dataclass(raw_usage) else dict(vars(raw_usage))
                    usage["cache_usage_reported"] = bool(
                        usage.get("cache_read_tokens")
                        or (usage.get("details") or {}).get("cache_usage_reported")
                    )
                duration = (task.finished_at - task.started_at).total_seconds()
                task.response_data = {"output": clean_optimized_seed_audio_prompt(output), "usage": usage}
                await task.save(update_fields=["status", "finished_at", "response_data"])
                try:
                    await finish_model_call(call, completed=completed, usage=usage, duration=duration)
                    record = await billing_recorder.record_text(
                        novel_id=0,
                        task_type=task.task_type,
                        config_snapshot=chosen,
                        token_usage=usage,
                        status=task.status,
                        duration_seconds=duration,
                        ai_task_id=task.id,
                        team_id=team_id,
                        user_id=user_id,
                    )
                    if record is not None:
                        await _consume_team_balance(record, team_id, user_id=user_id)
                finally:
                    await model.client.close()


    async def list_capabilities(self, ctx: AuthContext) -> dict:
        effective_team = ctx.team_id if settings.AUTH_ENABLED else None
        seen_ids: set[int] = set()
        models_out: list[dict] = []
        for task_type in (
            AiTaskTypeEnum.creation_agent.value,
            AiTaskTypeEnum.remake_decomposition.value,
            AiTaskTypeEnum.prompt_optimization.value,
            AiTaskTypeEnum.project_analysis.value,
        ):
            rows = await resolve_scope_configs(task_type, effective_team)
            for cfg in rows:
                if cfg.id in seen_ids:
                    continue
                seen_ids.add(cfg.id)
                models_out.append(
                    {
                        "id": cfg.id,
                        "name": cfg.name,
                        "model": cfg.model,
                        "concurrency": int(getattr(cfg, "concurrency", 1) or 1),
                        "pricing": cfg.pricing,
                        "thinking": getattr(cfg, "thinking", None),
                        "reasoning_effort": getattr(cfg, "reasoning_effort", None),
                        "group_id": cfg.group_id,
                        "group_key": cfg.group_key,
                        "group_name": cfg.group_name,
                        "group_multiplier": cfg.group_multiplier,
                        "group_description": cfg.group_description,
                        "is_default": bool(cfg.is_default),
                    }
                )
        return {
            "enabled": bool(models_out),
            "skill": SEED_AUDIO_SKILL_NAME,
            "models": models_out,
        }

    async def get_task_messages(self, task_id: UUID, ctx: AuthContext) -> list[dict]:
        row = await get_erasure_task(task_id, ctx)
        params = row.params if isinstance(row.params, dict) else {}
        messages = params.get("agent_messages")
        return list(messages) if isinstance(messages, list) else []

    async def undo_task_change(self, task_id: UUID, change_id: str, ctx: AuthContext) -> dict:
        row = await get_erasure_task(task_id, ctx)
        params = dict(row.params or {})
        messages = [dict(m) for m in (params.get("agent_messages") or []) if isinstance(m, dict)]
        restored_prompt: str | None = None
        for msg in messages:
            change = msg.get("prompt_change")
            if isinstance(change, dict) and str(change.get("id")) == change_id:
                restored_prompt = str(change.get("before") or "")
                msg["prompt_change"] = {**change, "reverted": True}
                break
        if restored_prompt is None:
            raise HTTPException(404, localized_message("未找到可撤销的提示词修改记录"))
        params["agent_messages"] = messages
        if row.stage == "draft":
            params["prompt"] = restored_prompt
        row.params = params
        await row.save(update_fields=["params", "updated_at"])
        return {"prompt": restored_prompt, "messages": messages}

    async def resolve_requested_or_default_model(
        self,
        team_id: int | None,
        *,
        requested_id: int | None,
        prefer_vision: bool,
    ) -> AiModelConfig:
        if requested_id:
            effective_team = team_id if settings.AUTH_ENABLED else None
            for task_type in (
                AiTaskTypeEnum.creation_agent.value,
                AiTaskTypeEnum.remake_decomposition.value,
                AiTaskTypeEnum.prompt_optimization.value,
                AiTaskTypeEnum.project_analysis.value,
                AiTaskTypeEnum.extraction.value,
            ):
                rows = await resolve_scope_configs(task_type, effective_team)
                matched = next((r for r in rows if r.id == requested_id), None)
                if matched is not None:
                    return copy(matched)
        return await self.resolve_model(team_id, prefer_vision=prefer_vision)

    async def prepare_task_turn(
        self,
        task_id: UUID,
        body: AudioAgentTurnIn,
        ctx: AuthContext,
    ) -> dict:
        row = await get_erasure_task(task_id, ctx)
        if row.kind != "enhance_audio":
            raise HTTPException(400, localized_message("仅音频增强任务支持声音提示词创作助手"))
        skill_files = self.skill_loader.load_files()
        params = dict(row.params or {})
        episode_script = await self.load_episode_script(params.get("chapter_id"), ctx)
        requested_model_id = body.model_config_id or (
            int(params["agent_model_config_id"])
            if params.get("agent_model_config_id")
            else None
        )
        chosen = await self.resolve_requested_or_default_model(
            ctx.team_id,
            requested_id=requested_model_id,
            prefer_vision=bool(row.source_media_ref),
        )
        user_id = ctx.user.id if ctx.user else None
        await ensure_solvent(ctx.team_id, user_id)
        language = await configured_language()
        return {
            "row": row,
            "skill_files": skill_files,
            "episode_script": episode_script,
            "chosen": chosen,
            "language": language,
            "user_id": user_id,
        }

    async def stream_task_turn(
        self,
        body: AudioAgentTurnIn,
        ctx: AuthContext,
        prepared: dict,
    ) -> AsyncIterator[str]:
        row: VideoErasureTask = prepared["row"]
        skill_files: dict[str, str] = prepared["skill_files"]
        episode_script: str = prepared["episode_script"]
        chosen: AiModelConfig = prepared["chosen"]
        language: str = prepared["language"]
        user_id: int | None = prepared["user_id"]

        def event(kind: str, **payload: object) -> str:
            return "data: " + json.dumps({"type": kind, **payload}, ensure_ascii=False) + "\n\n"

        params = dict(row.params or {})
        history_list: list[dict] = [dict(m) for m in (params.get("agent_messages") or []) if isinstance(m, dict)]
        before_prompt = (
            body.current_prompt
            if body.current_prompt is not None
            else str(params.get("prompt") or "")
        ).strip()
        intent_preset = body.intent_preset or str(params.get("intent_preset") or "auto_foley")
        initial_wish = str(params.get("initial_wish") or "")

        now_iso = datetime.now(timezone.utc).isoformat()
        user_text_display = (body.message or "").strip() or (
            localized_message("请分析当前视频画面，并按官方 seed-audio-1-5-pe 技能生成具体的声音增强提示词")
        )
        user_msg_record = {
            "id": f"u-{uuid4().hex[:10]}",
            "role": "user",
            "content": user_text_display,
            "status": 3,
            "created_at": now_iso,
        }
        history_for_llm = [
            {"role": str(m.get("role") or "user"), "content": str(m.get("content") or "")}
            for m in history_list
        ]
        history_list.append(user_msg_record)
        yield event("user_message", message=user_msg_record)

        steps: list[dict] = []
        step1_start = datetime.now(timezone.utc).isoformat()
        step1 = {
            "id": "step-frames",
            "kind": "status",
            "label": localized_message("抽样读取原片关键画面与上下文"),
            "status": "running",
            "started_at": step1_start,
            "finished_at": None,
            "detail": "",
        }
        steps.append(step1)
        yield event("steps", steps=steps, started_at=step1_start)

        frames = await self.frame_sampler.sample_frames(
            row.source_media_ref,
            duration_seconds=row.source_duration_seconds,
            ctx=ctx,
        )
        step1["status"] = "completed"
        step1["finished_at"] = datetime.now(timezone.utc).isoformat()
        step1["detail"] = (
            localized_message("已提取 {p0} 帧关键画面用于声场与动作分析", p0=len(frames))
            if frames
            else localized_message("已载入视频时长规格与脚本上下文")
        )

        if not frames and not body.model_config_id and not params.get("agent_model_config_id"):
            chosen = await self.resolve_model(ctx.team_id, prefer_vision=False)

        step2_start = datetime.now(timezone.utc).isoformat()
        step2 = {
            "id": "step-skill",
            "kind": "thinking",
            "label": localized_message("执行官方 seed-audio-1-5-pe 技能生成提示词"),
            "status": "running",
            "started_at": step2_start,
            "finished_at": None,
            "detail": "",
        }
        steps.append(step2)
        yield event("steps", steps=steps, started_at=step1_start)

        raw_output = ""
        usage_snapshot: dict = {}

        # Run streaming generator so the frontend sees live thinking, live left-prompt updates, and reply text
        try:
            async for is_ping, item in _iter_with_keepalive(
                self._stream_agent_llm_events(
                    chosen=chosen,
                    frames=frames,
                    body=body,
                    row=row,
                    params=params,
                    skill_files=skill_files,
                    before_prompt=before_prompt,
                    history_for_llm=history_for_llm,
                    intent_preset=intent_preset,
                    initial_wish=initial_wish,
                    episode_script=episode_script,
                    language=language,
                    team_id=ctx.team_id,
                    user_id=user_id,
                    step2=step2,
                    steps=steps,
                    started_at=step1_start,
                )
            ):
                if is_ping:
                    yield SSE_KEEPALIVE_FRAME
                    continue
                ev = item  # type: ignore[assignment]
                assert isinstance(ev, dict)
                if ev["kind"] == "raw":
                    raw_output = str(ev["raw_output"])
                    usage_snapshot = dict(ev["usage"])
                else:
                    yield event(ev["kind"], **{k: v for k, v in ev.items() if k != "kind"})
        except Exception as first_exc:
            if frames and not raw_output:
                fallback_req_id = body.model_config_id or (
                    int(params["agent_model_config_id"])
                    if params.get("agent_model_config_id")
                    else None
                )
                text_chosen = await self.resolve_requested_or_default_model(
                    ctx.team_id,
                    requested_id=fallback_req_id,
                    prefer_vision=False,
                )
                step2["detail"] = localized_message("当前模型不支持图像输入，已切换文本模式继续生成…")
                yield event("steps", steps=steps, started_at=step1_start)
                try:
                    async for is_ping, item in _iter_with_keepalive(
                        self._stream_agent_llm_events(
                            chosen=text_chosen,
                            frames=[],
                            body=body,
                            row=row,
                            params=params,
                            skill_files=skill_files,
                            before_prompt=before_prompt,
                            history_for_llm=history_for_llm,
                            intent_preset=intent_preset,
                            initial_wish=initial_wish,
                            episode_script=episode_script,
                            language=language,
                            team_id=ctx.team_id,
                            user_id=user_id,
                            step2=step2,
                            steps=steps,
                            started_at=step1_start,
                        )
                    ):
                        if is_ping:
                            yield SSE_KEEPALIVE_FRAME
                            continue
                        ev = item  # type: ignore[assignment]
                        assert isinstance(ev, dict)
                        if ev["kind"] == "raw":
                            raw_output = str(ev["raw_output"])
                            usage_snapshot = dict(ev["usage"])
                        else:
                            yield event(ev["kind"], **{k: v for k, v in ev.items() if k != "kind"})
                except asyncio.CancelledError:
                    raise
                except Exception as retry_exc:
                    logger.warning("Audio agent fallback turn failed: %s", type(retry_exc).__name__)
                    step2["status"] = "failed"
                    step2["finished_at"] = datetime.now(timezone.utc).isoformat()
                    yield event("steps", steps=steps, started_at=step1_start)
                    yield event("error", message=localized_message("创作助手生成失败，请检查模型配置后重试"))
                    return
            elif isinstance(first_exc, asyncio.CancelledError):
                raise
            else:
                logger.warning("Audio agent turn failed: %s", type(first_exc).__name__)
                step2["status"] = "failed"
                step2["finished_at"] = datetime.now(timezone.utc).isoformat()
                yield event("steps", steps=steps, started_at=step1_start)
                yield event("error", message=localized_message("创作助手生成失败，请检查模型配置后重试"))
                return

        step2["status"] = "completed"
        step2["finished_at"] = datetime.now(timezone.utc).isoformat()

        updated_prompt, reply_text = parse_agent_audio_turn_output(raw_output)
        if updated_prompt is None and body.auto_initial and raw_output.strip():
            # Ensure initial auto-analysis always populates the left prompt box even if model omitted XML tags
            updated_prompt = clean_optimized_seed_audio_prompt(raw_output)
            reply_text = localized_message(
                "已结合视频画面与官方 seed-audio-1-5-pe 技能生成具体声音提示词，请在左侧查看或微调，确认无误后点击「确认提示词，开始音频增强」。"
            )
        if not reply_text:
            reply_text = localized_message(
                "已为你更新左侧声音增强提示词，确认无误后即可点击「确认提示词，开始音频增强」。"
            )

        prompt_change = None
        if updated_prompt and updated_prompt != before_prompt:
            step3_now = datetime.now(timezone.utc).isoformat()
            steps.append(
                {
                    "id": "step-apply",
                    "kind": "status",
                    "label": localized_message("已将生成的声音增强提示词同步至左侧编辑器"),
                    "status": "completed",
                    "started_at": step3_now,
                    "finished_at": step3_now,
                    "detail": "",
                }
            )
            prompt_change = {
                "id": f"chg-{uuid4().hex[:10]}",
                "before": before_prompt,
                "after": updated_prompt,
                "reverted": False,
            }

        finished_iso = datetime.now(timezone.utc).isoformat()
        assistant_msg_record = {
            "id": f"a-{uuid4().hex[:10]}",
            "role": "assistant",
            "content": reply_text,
            "status": 3,
            "steps": steps,
            "prompt_change": prompt_change,
            "usage": {
                "requests": 1,
                "input_tokens": int(usage_snapshot.get("input_tokens") or 0),
                "output_tokens": int(usage_snapshot.get("output_tokens") or 0),
                "cache_read_tokens": int(usage_snapshot.get("cache_read_tokens") or 0),
                "cache_write_tokens": int(usage_snapshot.get("cache_write_tokens") or 0),
                "cache_usage_reported": bool(usage_snapshot.get("cache_usage_reported")),
                "missing_usage": not bool(usage_snapshot.get("input_tokens") or usage_snapshot.get("output_tokens")),
                "calls": [],
            },
            "started_at": step1_start,
            "finished_at": finished_iso,
            "created_at": finished_iso,
        }
        history_list.append(assistant_msg_record)
        await row.refresh_from_db()
        latest_params = dict(row.params or {})
        latest_params["agent_messages"] = history_list[-30:]
        latest_params["intent_preset"] = intent_preset
        latest_params["agent_model_config_id"] = chosen.id
        if updated_prompt and row.stage == "draft":
            latest_params["prompt"] = updated_prompt
        row.params = latest_params
        await row.save(update_fields=["params", "updated_at"])

        yield event(
            "done",
            prompt=updated_prompt,
            message=assistant_msg_record,
        )

    async def _stream_agent_llm_events(
        self,
        *,
        chosen: AiModelConfig,
        frames: list[bytes],
        body: AudioAgentTurnIn,
        row: VideoErasureTask,
        params: dict,
        skill_files: dict[str, str],
        before_prompt: str,
        history_for_llm: list[dict[str, str]],
        intent_preset: str,
        initial_wish: str,
        episode_script: str,
        language: str,
        team_id: int | None,
        user_id: int | None,
        step2: dict,
        steps: list[dict],
        started_at: str,
    ) -> AsyncIterator[dict]:
        instructions, llm_user_text = render_seed_audio_agent_turn_prompt(
            skill_files=skill_files,
            current_prompt=before_prompt,
            user_message=(body.message or "").strip(),
            conversation_history=history_for_llm,
            auto_initial=body.auto_initial,
            intent_preset=intent_preset,
            initial_wish=initial_wish,
            duration_seconds=row.source_duration_seconds,
            output_format=str(params.get("output_format") or "wav"),
            sample_rate=int(params.get("sample_rate") or 48000),
            episode_script=episode_script,
            has_visual_frames=bool(frames),
            language=language,
        )
        ai_task = await AiTask.create(
            task_type=AiTaskTypeEnum.prompt_optimization.value,
            status=2,
            started_at=datetime.now(timezone.utc),
            request_params={
                "operation": "video_edit_audio_agent_turn",
                "erasure_id": str(row.id),
                "skill": SEED_AUDIO_SKILL_NAME,
                "novel_id": 0,
                "team_id": team_id,
                "user_id": user_id,
                "model_config_id": chosen.id,
                "has_visual_frames": bool(frames),
            },
        )
        model = configured_model(chosen, AgentConfiguration(), structured_output=False)
        protocol = AGUIEventStream(
            run_input=RunAgentInput(
                thread_id=str(row.id),
                run_id=str(ai_task.id),
                messages=[],
                tools=[],
                context=[],
                state={},
                forwarded_props={},
            )
        )
        part_body: str | list[object] = (
            [llm_user_text, *(BinaryContent(data=f, media_type="image/jpeg") for f in frames)]
            if frames
            else llm_user_text
        )
        messages = [ModelRequest(parts=[SystemPromptPart(instructions), UserPromptPart(part_body)])]
        call: dict = {}
        stream = None
        completed = False
        attempt_output = ""
        thinking_acc = ""
        last_live_prompt = ""
        failure_reason = ""
        usage: dict = {}

        try:
            async with model_slots.hold(chosen.id):
                await ensure_solvent(team_id, user_id)
                token = active_model_call.set((SimpleNamespace(task_id=ai_task.id, id=None), call))
                try:
                    async with model.request_stream(messages, None, ModelRequestParameters()) as stream:
                        async for item in stream:
                            async for public in protocol.handle_event(item):
                                if public.type == "THINKING_TEXT_MESSAGE_CONTENT" and public.delta:
                                    thinking_acc += public.delta
                                    step2["detail"] = thinking_acc
                                    yield {"kind": "steps", "steps": steps, "started_at": started_at}
                                elif public.type == "TEXT_MESSAGE_CONTENT" and public.delta:
                                    attempt_output += public.delta
                                    open_m = re.search(r"<updated_prompt>\s*", attempt_output, re.IGNORECASE)
                                    if open_m:
                                        after_open = attempt_output[open_m.end() :]
                                        close_m = re.search(r"\s*</updated_prompt>", after_open, re.IGNORECASE)
                                        live_prompt = (
                                            after_open[: close_m.start()]
                                            if close_m
                                            else re.sub(r"</?[a-z_]*$", "", after_open, flags=re.IGNORECASE)
                                        ).strip()
                                        if live_prompt and live_prompt != last_live_prompt:
                                            last_live_prompt = live_prompt
                                            yield {"kind": "prompt_delta", "prompt": live_prompt}
                                        if close_m:
                                            reply_preview = after_open[close_m.end() :].strip()
                                            if reply_preview:
                                                yield {"kind": "reply_preview", "content": reply_preview}
                                    elif "<" not in attempt_output:
                                        yield {"kind": "reply_preview", "content": attempt_output.strip()}
                        if not attempt_output.strip() and hasattr(stream, "get"):
                            final_resp = stream.get()
                            attempt_output = "".join(
                                part.content
                                for part in getattr(final_resp, "parts", [])
                                if isinstance(part, TextPart) and part.content
                            )
                    if not attempt_output.strip():
                        raise ValueError("empty_agent_turn_output")
                    completed = True
                finally:
                    active_model_call.reset(token)
        except asyncio.CancelledError:
            ai_task.status = 5
            raise
        except Exception as exc:
            failure_reason = f"{type(exc).__name__}: {str(exc)[:300]}"
            raise
        finally:
            with anyio.CancelScope(shield=True):
                ai_task.status = 3 if completed else (ai_task.status if ai_task.status == 5 else 4)
                ai_task.finished_at = datetime.now(timezone.utc)
                if failure_reason and not completed:
                    ai_task.error_message = failure_reason
                if stream is not None:
                    raw_u = stream.usage()
                    usage = asdict(raw_u) if is_dataclass(raw_u) else dict(vars(raw_u))
                    usage["cache_usage_reported"] = bool(
                        usage.get("cache_read_tokens")
                        or (usage.get("details") or {}).get("cache_usage_reported")
                    )
                dur = (ai_task.finished_at - ai_task.started_at).total_seconds()
                ai_task.response_data = {"output": attempt_output[:9800], "usage": usage}
                await ai_task.save(update_fields=["status", "finished_at", "response_data", "error_message"])
                try:
                    await finish_model_call(call, completed=completed, usage=usage, duration=dur)
                    rec = await billing_recorder.record_text(
                        novel_id=0,
                        task_type=ai_task.task_type,
                        config_snapshot=chosen,
                        token_usage=usage,
                        status=ai_task.status,
                        duration_seconds=dur,
                        ai_task_id=ai_task.id,
                        team_id=team_id,
                        user_id=user_id,
                    )
                    if rec is not None:
                        await _consume_team_balance(rec, team_id, user_id=user_id)
                finally:
                    await model.client.close()

        yield {"kind": "raw", "raw_output": attempt_output, "usage": usage}


seed_audio_prompt_optimizer = SeedAudioPromptOptimizer()
