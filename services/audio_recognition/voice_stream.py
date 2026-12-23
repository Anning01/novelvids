"""创作助手 WebSocket 流式语音识别与口语智能纠错整理服务。

上游对接 CatAPI（sub2API）火山引擎大模型双向流式语音识别（SAUC 2.0）方案 A（PCM + JSON）：
- 上游端点：WS {catapi_ws_base}/v1/api/v3/sauc/stream
- 默认模型：volc.seedasr.sauc.duration（优先通过同步后的 capabilities.streaming / capabilities.ws_path 动态发现）
- 按单次会话实际有效音频时长计费，不再重复轮询 /api/v3/auc/bigmodel。

协议说明（前端 <-> 猫影后端 WebSocket）：
- 前端发送：
  - 二进制帧：16kHz / 16-bit signed LE / 单声道 PCM 音频分片
  - 文本帧 JSON：{"type": "stop"} 表示说完结束；{"type": "cancel"} 表示取消
- 猫影后端推送 JSON：
  - {"type": "ready", "request_id": "..."}
  - {"type": "partial", "text": "..."}
  - {"type": "polishing", "raw_text": "..."}
  - {"type": "final", "text": "...", "raw_text": "...", "polished": true, "duration": 6.62, "request_id": "..."}
  - {"type": "error", "message": "..."}
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
import json
import logging
from typing import Any, Callable
from urllib.parse import urlsplit

from fastapi import HTTPException
import httpx
from openai import AsyncOpenAI
import websockets

from auth.deps import AuthContext
from controllers.config import ai_model_config_controller
from models.config import AiModelConfig
from prompts.voice_polish import VOICE_POLISH_SYSTEM_PROMPT, voice_polish_messages
from services.balance import ensure_solvent
from services.billing.recorder import billing_recorder
from services.oss.studio_client import cat_api_base_url
from utils.enums import AiTaskTypeEnum
from utils.image_protocol import is_cat_media_model
from utils.messages import localized_message as msg

logger = logging.getLogger(__name__)

PCM_SAMPLE_RATE = 16000
PCM_CHANNELS = 1
PCM_SAMPLE_WIDTH = 2  # 16-bit
PCM_BYTES_PER_SECOND = PCM_SAMPLE_RATE * PCM_CHANNELS * PCM_SAMPLE_WIDTH  # 32,000 bytes/s

MAX_STREAM_SECONDS = 120
MAX_PCM_BYTES = MAX_STREAM_SECONDS * PCM_BYTES_PER_SECOND
MIN_PCM_BYTES = int(0.3 * PCM_BYTES_PER_SECOND)  # 0.3s

DEFAULT_SAUC_MODEL = "volc.seedasr.sauc.duration"
DEFAULT_SAUC_WS_PATH = "/v1/api/v3/sauc/stream"
UPSTREAM_OPEN_TIMEOUT = 10.0
UPSTREAM_FINAL_TIMEOUT = 15.0
RECEIPT_TIMEOUT_SECONDS = 3.0
POLISH_TIMEOUT_SECONDS = 10.0


@dataclass(frozen=True)
class StreamingAsrTarget:
    config: AiModelConfig
    ws_url: str
    model: str
    api_key: str
    group_id: int | None = None
    http_root: str = ""


def pcm_duration_seconds(byte_count: int) -> float:
    return round(byte_count / PCM_BYTES_PER_SECOND, 3)


def build_cat_sauc_ws_url(base_url: str, ws_path: str = DEFAULT_SAUC_WS_PATH) -> str:
    """基于 CatAPI base_url 与动态发现的 ws_path 构造上游流式 ASR WebSocket 地址。"""
    root = cat_api_base_url(base_url)
    parts = urlsplit(root)
    ws_scheme = "wss" if parts.scheme == "https" else "ws"
    path = (ws_path or DEFAULT_SAUC_WS_PATH).strip()
    if not path.startswith("/"):
        path = "/" + path
    if path.startswith("/v1/") or path == "/v1":
        return f"{ws_scheme}://{parts.netloc}{path}"
    base_path = parts.path.rstrip("/")
    return f"{ws_scheme}://{parts.netloc}{base_path}{path}"


def _asr_caps(config: AiModelConfig) -> dict[str, Any]:
    opts = getattr(config, "processing_options", None) or {}
    caps = opts.get("asr_capabilities")
    return caps if isinstance(caps, dict) else {}


def _is_streaming_asr_config(config: AiModelConfig) -> bool:
    caps = _asr_caps(config)
    if caps.get("streaming") is True:
        return True
    model = (getattr(config, "model", "") or "").lower()
    return "sauc" in model


async def resolve_streaming_asr_target(ctx: AuthContext) -> StreamingAsrTarget:
    """动态发现可用的 CatAPI 流式语音识别（SAUC 2.0）目标。

    优先匹配团队/平台已激活且声明 `capabilities.streaming === true` 或 `sauc` 的模型；
    若尚未重新同步目录但已配置 CatAPI 托管的 ASR 模型，则回退到同一 CatAPI 网关的默认流式模型与路径。
    """
    candidates = await AiModelConfig.filter(
        task_type=AiTaskTypeEnum.audio_recognition.value,
        is_active=True,
    ).order_by("id")

    visible: list[AiModelConfig] = []
    for item in candidates:
        if not item.api_key or not item.base_url:
            continue
        if item.scope == "team" and item.team_id != ctx.team_id:
            continue
        visible.append(item)

    streaming_first = [c for c in visible if _is_streaming_asr_config(c) and is_cat_media_model(c)]
    chosen: AiModelConfig | None = streaming_first[0] if streaming_first else None

    if chosen is None:
        cat_candidates = [c for c in visible if is_cat_media_model(c)]
        if cat_candidates:
            chosen = cat_candidates[0]

    if chosen is None:
        try:
            active = await ai_model_config_controller.get_active(
                AiTaskTypeEnum.audio_recognition.value,
                team_id=ctx.team_id,
            )
            if active and active.api_key and active.base_url and is_cat_media_model(active):
                chosen = active
        except HTTPException:
            chosen = None

    if chosen is None:
        raise HTTPException(
            400,
            msg("尚未配置可用的 CatAPI 流式语音识别模型，请在设置中连接 CatAPI 并同步模型目录"),
        )

    if chosen.scope != "team":
        await ensure_solvent(ctx.team_id, ctx.user.id if ctx.user else None)

    caps = _asr_caps(chosen)
    ws_path = caps.get("ws_path") if isinstance(caps.get("ws_path"), str) else DEFAULT_SAUC_WS_PATH
    model = chosen.model if _is_streaming_asr_config(chosen) else DEFAULT_SAUC_MODEL
    http_root = cat_api_base_url(chosen.base_url)
    ws_url = build_cat_sauc_ws_url(chosen.base_url, ws_path)
    return StreamingAsrTarget(
        config=chosen,
        ws_url=ws_url,
        model=model,
        api_key=chosen.api_key.strip(),
        group_id=getattr(chosen, "group_id", None),
        http_root=http_root,
    )


def build_cat_sauc_headers(target: StreamingAsrTarget) -> dict[str, str]:
    headers: dict[str, str] = {
        "Authorization": f"Bearer {target.api_key}",
        "X-Api-Key": target.api_key,
        "X-Cat-Model": target.model,
    }
    if target.group_id is not None:
        headers["X-Cat-Group-Id"] = str(target.group_id)
    return headers


async def fetch_cat_request_receipt(
    http_root: str,
    api_key: str,
    request_id: str,
) -> dict[str, Any] | None:
    """按需查询 CatAPI GET /v1/requests/{id} 标准计费回执，失败时静默返回 None 不影响主流程。"""
    if not http_root or not api_key or not request_id:
        return None
    root = http_root.rstrip("/")
    url = f"{root}/requests/{request_id}" if root.endswith("/v1") else f"{root}/v1/requests/{request_id}"
    try:
        async with httpx.AsyncClient(timeout=RECEIPT_TIMEOUT_SECONDS, trust_env=False) as client:
            resp = await client.get(
                url,
                headers={"Authorization": f"Bearer {api_key}", "X-Api-Key": api_key},
            )
            if resp.status_code == 200 and resp.text:
                data = resp.json()
                return data if isinstance(data, dict) else None
    except Exception as exc:
        logger.debug("cat_sauc receipt lookup skipped request_id=%s error_type=%s", request_id, type(exc).__name__)
    return None


async def _resolve_polish_text_config(
    ctx: AuthContext,
    preferred_model_id: int | None = None,
) -> AiModelConfig | None:
    if preferred_model_id and preferred_model_id > 0:
        candidate = await AiModelConfig.get_or_none(id=preferred_model_id, is_active=True)
        if candidate and candidate.api_key and candidate.base_url:
            if (
                candidate.scope in {"official", "studio_platform"}
                or (ctx.team_id is not None and candidate.team_id == ctx.team_id)
                or (ctx.team_id is None and candidate.team_id is None)
            ):
                return candidate
    for task_type in (
        AiTaskTypeEnum.creation_agent.value,
        AiTaskTypeEnum.prompt_optimization.value,
        AiTaskTypeEnum.extraction.value,
    ):
        try:
            candidate = await ai_model_config_controller.find_active_default(
                task_type,
                team_id=ctx.team_id,
            )
            if candidate and candidate.api_key and candidate.base_url:
                return candidate
        except Exception:
            continue
    return None


def _extract_responses_output_text(response: Any) -> str:
    direct = getattr(response, "output_text", None)
    if isinstance(direct, str) and direct.strip():
        return direct.strip()
    parts: list[str] = []
    for item in getattr(response, "output", None) or []:
        for content in getattr(item, "content", None) or []:
            text = getattr(content, "text", None)
            if isinstance(text, str) and text.strip():
                parts.append(text.strip())
    return "\n".join(parts).strip()


async def polish_voice_transcript(
    raw_text: str,
    *,
    ctx: AuthContext,
    preferred_model_id: int | None = None,
) -> tuple[str, bool]:
    """使用轻量 LLM 对语音口语文本做同音纠错、去口头禅与改口整理。

    兼容 OpenAI Chat Completions 与 Responses API（含 CatAPI `studio_platform` 托管模型）；
    失败或超时时优雅降级返回原始文本，不阻断用户输入。
    """
    cleaned_raw = (raw_text or "").strip()
    if len(cleaned_raw) < 3:
        return cleaned_raw, False

    config = await _resolve_polish_text_config(ctx, preferred_model_id=preferred_model_id)
    if config is None:
        return cleaned_raw, False

    client: AsyncOpenAI | None = None
    try:
        headers: dict[str, str] = {}
        group_id = getattr(config, "group_id", None)
        if group_id is not None:
            headers["X-Cat-Group-Id"] = str(group_id)

        http_client = httpx.AsyncClient(timeout=POLISH_TIMEOUT_SECONDS, trust_env=False)
        client = AsyncOpenAI(
            base_url=config.base_url,
            api_key=config.api_key,
            max_retries=0,
            timeout=POLISH_TIMEOUT_SECONDS,
            default_headers=headers or None,
            http_client=http_client,
        )
        if getattr(config, "text_api", "chat_completions") == "responses":
            response = await asyncio.wait_for(
                client.responses.create(
                    model=config.model,
                    instructions=VOICE_POLISH_SYSTEM_PROMPT,
                    input=cleaned_raw,
                    max_output_tokens=min(2048, max(512, len(cleaned_raw) * 4)),
                ),
                timeout=POLISH_TIMEOUT_SECONDS,
            )
            content = _extract_responses_output_text(response)
        else:
            completion = await asyncio.wait_for(
                client.chat.completions.create(
                    model=config.model,
                    messages=voice_polish_messages(cleaned_raw),  # type: ignore[arg-type]
                    temperature=0.1,
                    max_tokens=min(1024, max(256, len(cleaned_raw) * 3)),
                ),
                timeout=POLISH_TIMEOUT_SECONDS,
            )
            content = (completion.choices[0].message.content or "").strip() if completion.choices else ""
        if content:
            return content, content != cleaned_raw
    except Exception as exc:
        logger.info("voice_stream polish skipped error_type=%s", type(exc).__name__)
    finally:
        if client is not None:
            await client.close()
    return cleaned_raw, False


class VoiceStreamSession:
    """桥接浏览器麦克风 PCM 流与 CatAPI SAUC 2.0 双向流式 WebSocket。"""

    def __init__(
        self,
        *,
        ctx: AuthContext,
        target: StreamingAsrTarget,
        send_json: Any,
        novel_id: int | None = None,
        model_id: int | None = None,
        connect_ws: Callable[..., Any] | None = None,
    ):
        self.ctx = ctx
        self.target = target
        self.send_json = send_json
        self.novel_id = novel_id
        self.model_id = model_id
        self._connect_ws = connect_ws or websockets.connect

        self._upstream: Any = None
        self._reader_task: asyncio.Task[None] | None = None
        self._final_event = asyncio.Event()
        self._closed = False
        self._stopping = False

        self.total_pcm_bytes = 0
        self.request_id: str | None = None
        self.last_partial_text = ""
        self._final_text: str | None = None
        self._final_duration: float | None = None
        self._upstream_error: str | None = None

    async def start(self) -> None:
        """建立到 CatAPI SAUC 2.0 的 WebSocket 连接并发送首条配置帧。"""
        headers = build_cat_sauc_headers(self.target)
        try:
            self._upstream = await self._connect_ws(
                self.target.ws_url,
                additional_headers=headers,
                open_timeout=UPSTREAM_OPEN_TIMEOUT,
                close_timeout=5.0,
                proxy=None,
            )
            # 等待上游 ready 帧
            raw_ready = await asyncio.wait_for(self._upstream.recv(), timeout=UPSTREAM_OPEN_TIMEOUT)
            if isinstance(raw_ready, str):
                ready_msg = json.loads(raw_ready)
                if isinstance(ready_msg, dict):
                    if ready_msg.get("type") == "error":
                        raise HTTPException(502, str(ready_msg.get("message") or msg("流式语音识别建连失败")))
                    req_id = ready_msg.get("request_id")
                    if isinstance(req_id, str) and req_id.strip():
                        self.request_id = req_id.strip()

            # 显式发送 start 配置帧（16kHz / 16-bit / 单声道 / 标点 + ITN）
            await self._upstream.send(json.dumps({
                "type": "start",
                "sample_rate": PCM_SAMPLE_RATE,
                "bits": PCM_SAMPLE_WIDTH * 8,
                "channels": PCM_CHANNELS,
                "enable_punc": True,
                "enable_itn": True,
                "show_utterances": True,
            }))
        except HTTPException:
            await self._close_upstream()
            raise
        except Exception as exc:
            await self._close_upstream()
            logger.warning("cat_sauc connect failed error_type=%s", type(exc).__name__)
            raise HTTPException(502, msg("无法连接流式语音识别服务，请稍后重试")) from None

        self._reader_task = asyncio.create_task(self._read_upstream_loop())

    async def forward_pcm(self, chunk: bytes) -> None:
        """将浏览器推送的 16kHz PCM 二进制帧直接转发给 CatAPI SAUC。"""
        if not chunk or self._closed or self._stopping or self._upstream is None:
            return
        remaining = MAX_PCM_BYTES - self.total_pcm_bytes
        if remaining <= 0:
            return
        payload = chunk[:remaining]
        self.total_pcm_bytes += len(payload)
        try:
            await self._upstream.send(payload)
        except Exception as exc:
            logger.debug("cat_sauc forward_pcm ended error_type=%s", type(exc).__name__)

    async def _read_upstream_loop(self) -> None:
        assert self._upstream is not None
        try:
            async for raw in self._upstream:
                if not isinstance(raw, str):
                    continue
                try:
                    data = json.loads(raw)
                except ValueError:
                    continue
                if not isinstance(data, dict):
                    continue

                req_id = data.get("request_id")
                if isinstance(req_id, str) and req_id.strip():
                    self.request_id = req_id.strip()

                msg_type = data.get("type")
                if msg_type == "partial":
                    text = str(data.get("text") or "").strip()
                    if text and text != self.last_partial_text and not self._closed:
                        self.last_partial_text = text
                        await self.send_json({"type": "partial", "text": text})
                elif msg_type == "final":
                    self._final_text = str(data.get("text") or "").strip()
                    dur = data.get("duration_seconds")
                    if isinstance(dur, (int, float)) and dur > 0:
                        self._final_duration = round(float(dur), 3)
                    self._final_event.set()
                    return
                elif msg_type == "error":
                    self._upstream_error = str(data.get("message") or msg("语音识别服务异常"))
                    self._final_event.set()
                    if not self._stopping and not self._closed:
                        await self.send_json({"type": "error", "message": self._upstream_error})
                    return
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.debug("cat_sauc reader closed error_type=%s", type(exc).__name__)
            if not self._final_event.is_set():
                self._final_event.set()

    async def _close_upstream(self) -> None:
        if self._upstream is not None:
            ws = self._upstream
            self._upstream = None
            try:
                await ws.close()
            except Exception:
                pass

    async def cancel(self) -> None:
        self._closed = True
        self._stopping = True
        if self._reader_task and not self._reader_task.done():
            self._reader_task.cancel()
            try:
                await self._reader_task
            except BaseException:
                pass
        await self._close_upstream()

    async def finish(self) -> dict[str, Any]:
        """结束录音，向 CatAPI 发送 stop 帧等待 final 结果，并静默执行口语纠错与计费记账。"""
        self._stopping = True
        if self.total_pcm_bytes < MIN_PCM_BYTES:
            await self.cancel()
            raise HTTPException(422, msg("说话时间太短，请再试一次"))

        if self._upstream is not None and not self._final_event.is_set():
            try:
                await self._upstream.send(json.dumps({"type": "stop"}))
            except Exception as exc:
                logger.debug("cat_sauc send stop skipped error_type=%s", type(exc).__name__)

        try:
            await asyncio.wait_for(self._final_event.wait(), timeout=UPSTREAM_FINAL_TIMEOUT)
        except TimeoutError:
            logger.warning("cat_sauc final timeout request_id=%s", self.request_id)
        finally:
            self._closed = True
            if self._reader_task and not self._reader_task.done():
                self._reader_task.cancel()
                try:
                    await self._reader_task
                except BaseException:
                    pass
            await self._close_upstream()

        if self._upstream_error and not self._final_text and not self.last_partial_text:
            raise HTTPException(502, self._upstream_error)

        raw_text = (self._final_text if self._final_text is not None else self.last_partial_text).strip()
        duration = self._final_duration if self._final_duration is not None else pcm_duration_seconds(self.total_pcm_bytes)

        # 按需查询 CatAPI 标准计费回执以校准计费时长
        if self.request_id:
            receipt = await fetch_cat_request_receipt(self.target.http_root, self.target.api_key, self.request_id)
            usage = receipt.get("usage") if isinstance(receipt, dict) else None
            if isinstance(usage, dict) and isinstance(usage.get("duration_seconds"), (int, float)) and usage["duration_seconds"] > 0:
                duration = round(float(usage["duration_seconds"]), 3)

        await billing_recorder.record_asr(
            novel_id=self.novel_id or 0,
            seconds=duration,
            model_config_id=self.target.config.id,
            config_snapshot=self.target.config,
            fallback_model=self.target.model,
            team_id=self.ctx.team_id,
            user_id=self.ctx.user.id if self.ctx.user else None,
        )

        if not raw_text:
            return {
                "text": "",
                "raw_text": "",
                "polished": False,
                "duration": duration,
                "request_id": self.request_id,
            }

        await self.send_json({"type": "polishing", "raw_text": raw_text})
        polished_text, polished = await polish_voice_transcript(
            raw_text,
            ctx=self.ctx,
            preferred_model_id=self.model_id,
        )
        return {
            "text": polished_text,
            "raw_text": raw_text,
            "polished": polished,
            "duration": duration,
            "request_id": self.request_id,
        }
