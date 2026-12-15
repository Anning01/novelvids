"""重制视频音轨特征提取、现有 SeedASR 前置时间轴转录与跨切口台词无歧义归属。"""

from __future__ import annotations

import json
import logging
import math
import subprocess
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import numpy as np
from fastapi import HTTPException

from controllers.config import ai_model_config_controller
from services.audio_recognition.volc_seedasr import RecognitionRejected, VolcSeedAsrClient
from services.balance import ensure_solvent
from services.billing.recorder import billing_recorder
from services.remake.media_capacity import finish_thread
from services.video.base import VideoProviderError
from utils.enums import AiTaskTypeEnum
from utils.image_protocol import is_cat_media_model

logger = logging.getLogger(__name__)

SAMPLE_RATE = 16000
WINDOW_SECONDS = 0.1
SILENCE_FLOOR_DB = -48.0
TRANSIENT_SPIKE_DB = 8.5
TRANSIENT_MIN_DB = -34.0
TRANSIENT_MIN_GAP_S = 0.4
CROSS_CUT_BLEED_SECONDS = 0.22


@dataclass(frozen=True)
class ExtractedRemakeAudio:
    has_audio: bool
    is_silent: bool
    duration_seconds: float
    mp3_bytes: bytes
    window_db: list[float]
    transients: list[float]


def extract_remake_audio_sync(video_path: Path, work_dir: Path) -> ExtractedRemakeAudio:
    """单次解码来源音轨：生成 16kHz 单声道 64k MP3，并测量 100ms 音量包络与突发声响峰值。"""
    try:
        probe = subprocess.run(
            [
                "ffprobe", "-v", "error",
                "-select_streams", "a:0",
                "-show_entries", "stream=codec_type:format=duration",
                "-of", "json",
                str(video_path),
            ],
            check=True,
            capture_output=True,
            text=True,
        )
        meta = json.loads(probe.stdout or "{}")
    except (OSError, subprocess.CalledProcessError, ValueError):
        return ExtractedRemakeAudio(False, True, 0.0, b"", [], [])

    streams = meta.get("streams") or []
    duration = float((meta.get("format") or {}).get("duration") or 0.0)
    if not streams:
        return ExtractedRemakeAudio(False, True, max(0.0, duration), b"", [], [])

    work_dir.mkdir(parents=True, exist_ok=True)
    pcm_path = work_dir / "remake_audio_16k.pcm"
    mp3_path = work_dir / "remake_audio_16k.mp3"
    try:
        subprocess.run(
            [
                "ffmpeg", "-v", "error", "-nostdin", "-y",
                "-threads", "1", "-i", str(video_path),
                "-vn", "-ac", "1", "-ar", str(SAMPLE_RATE), "-f", "s16le", "-c:a", "pcm_s16le", str(pcm_path),
                "-vn", "-ac", "1", "-ar", str(SAMPLE_RATE), "-c:a", "libmp3lame", "-b:a", "64k", str(mp3_path),
            ],
            check=True,
            capture_output=True,
            text=True,
        )
        pcm_raw = pcm_path.read_bytes() if pcm_path.is_file() else b""
        mp3_raw = mp3_path.read_bytes() if mp3_path.is_file() else b""
    except (OSError, subprocess.CalledProcessError):
        return ExtractedRemakeAudio(False, True, max(0.0, duration), b"", [], [])
    finally:
        pcm_path.unlink(missing_ok=True)

    if len(pcm_raw) < 4:
        return ExtractedRemakeAudio(False, True, max(0.0, duration), b"", [], [])

    samples = np.frombuffer(pcm_raw, dtype=np.int16).astype(np.float32) / 32768.0
    measured_duration = duration if duration > 0 else len(samples) / float(SAMPLE_RATE)
    win = max(1, int(round(SAMPLE_RATE * WINDOW_SECONDS)))
    n_win = math.ceil(len(samples) / win)
    padded = np.pad(samples, (0, n_win * win - len(samples)))
    frames = padded.reshape(n_win, win)
    rms = np.sqrt(np.mean(frames * frames, axis=1) + 1e-12)
    db = (20.0 * np.log10(np.maximum(rms, 1e-5))).astype(np.float32)

    peak_db = float(np.max(db)) if db.size else -99.0
    is_silent = peak_db < SILENCE_FLOOR_DB

    transients: list[float] = []
    if not is_silent and db.size >= 3:
        radius = 6  # ±0.6s 局部声学底噪
        last_t = -99.0
        for idx in range(db.size):
            lo, hi = max(0, idx - radius), min(db.size, idx + radius + 1)
            local_med = float(np.median(db[lo:hi]))
            val = float(db[idx])
            t_sec = round(idx * WINDOW_SECONDS, 2)
            if (
                val >= TRANSIENT_MIN_DB
                and val - local_med >= TRANSIENT_SPIKE_DB
                and t_sec - last_t >= TRANSIENT_MIN_GAP_S
            ):
                transients.append(t_sec)
                last_t = t_sec

    return ExtractedRemakeAudio(
        has_audio=True,
        is_silent=is_silent,
        duration_seconds=round(measured_duration, 3),
        mp3_bytes=mp3_raw if not is_silent else b"",
        window_db=[round(float(v), 1) for v in db.tolist()],
        transients=transients,
    )


def normalize_asr_utterances(raw_utterances: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """清洗并标准化 SeedASR 返回的分句时间轴（毫秒 -> 秒）与可选说话人标签。"""
    cleaned: list[dict[str, Any]] = []
    for item in raw_utterances or []:
        if not isinstance(item, dict):
            continue
        text = str(item.get("text") or "").strip()
        if not text:
            continue
        try:
            start_ms = float(item.get("start_time", 0))
            end_ms = float(item.get("end_time", 0))
        except (TypeError, ValueError):
            continue
        if not (math.isfinite(start_ms) and math.isfinite(end_ms)) or end_ms <= start_ms:
            continue
        additions = item.get("additions") if isinstance(item.get("additions"), dict) else {}
        speaker = str(item.get("speaker") or additions.get("speaker") or "").strip()
        entry: dict[str, Any] = {
            "start_seconds": round(max(0.0, start_ms / 1000.0), 3),
            "end_seconds": round(end_ms / 1000.0, 3),
            "text": text,
        }
        if speaker:
            entry["speaker_hint"] = f"S{speaker}" if speaker.isdigit() else speaker[:24]
        cleaned.append(entry)
    cleaned.sort(key=lambda row: (row["start_seconds"], row["end_seconds"]))
    return cleaned


async def collect_remake_audio_evidence(
    source_path: Path,
    work_dir: Path,
    *,
    novel_id: int | None,
    team_id: int | None,
    user_id: int | None,
    saved: dict[str, Any],
    checkpoint: Callable[[str, Callable[[], Awaitable[dict[str, Any]]]], Awaitable[dict[str, Any]]],
    extractor: Callable[[Path, Path], ExtractedRemakeAudio] = extract_remake_audio_sync,
) -> dict[str, Any]:
    """提取音轨声学包络并在配置了语音识别模型时执行幂等转录与计费，无配置或异常时优雅降级。"""
    if "remake:asr" in saved and isinstance(saved["remake:asr"], dict):
        return saved["remake:asr"]

    extracted = await finish_thread(extractor, source_path, work_dir)
    base_payload: dict[str, Any] = {
        "has_audio": extracted.has_audio,
        "is_silent": extracted.is_silent,
        "duration_seconds": extracted.duration_seconds,
        "window_db": extracted.window_db,
        "transients": extracted.transients,
        "utterances": [],
    }
    if not extracted.has_audio or extracted.is_silent or not extracted.mp3_bytes:
        payload = {**base_payload, "asr_status": "no_speech" if extracted.has_audio else "no_audio"}
        return await checkpoint("remake:asr", _const(payload))

    try:
        asr_config = await ai_model_config_controller.get_active(
            AiTaskTypeEnum.audio_recognition.value,
            team_id=team_id,
        )
    except HTTPException:
        asr_config = None

    if asr_config is None or not getattr(asr_config, "api_key", None):
        return {**base_payload, "asr_status": "not_configured"}

    async def recognize_and_settle() -> dict[str, Any]:
        if getattr(asr_config, "scope", "official") != "team":
            await ensure_solvent(team_id, user_id)
        if is_cat_media_model(asr_config):
            from services.oss.studio_client import MediaBytes, cat_api_base_url, studio_client

            media = studio_client(team_id, base_url=asr_config.base_url, api_key=asr_config.api_key)
            if media is None:
                return {**base_payload, "asr_status": "degraded"}
            audio_ref = await media.resolve(MediaBytes(extracted.mp3_bytes, "audio/mpeg"))
            client = VolcSeedAsrClient(
                api_key=asr_config.api_key,
                cat_model=asr_config.model,
                cat_group_id=getattr(asr_config, "group_id", None),
                base_url=cat_api_base_url(asr_config.base_url) + "/api/v3/auc/bigmodel",
            )
            raw_utterances = await client.recognize(
                audio_url=audio_ref,
                format="mp3",
                enable_speaker_info=True,
            )
        else:
            client = VolcSeedAsrClient(
                api_key=asr_config.api_key,
                model=asr_config.model,
                base_url=asr_config.base_url or "https://openspeech.bytedance.com/api/v3/auc/bigmodel",
            )
            raw_utterances = await client.recognize(
                audio_bytes=extracted.mp3_bytes,
                format="mp3",
                enable_speaker_info=True,
            )

        utterances = normalize_asr_utterances(raw_utterances)
        if novel_id is not None and extracted.duration_seconds > 0:
            record = await billing_recorder.record_asr(
                novel_id=novel_id,
                seconds=extracted.duration_seconds,
                model_config_id=asr_config.id,
                config_snapshot=asr_config,
                fallback_model=asr_config.model,
                team_id=team_id,
                user_id=user_id,
            )
            if record and team_id:
                from services.billing.recorder import _consume_team_balance

                await _consume_team_balance(record, team_id, user_id=user_id)

        return {
            **base_payload,
            "asr_status": "ok",
            "asr_model": asr_config.model,
            "utterances": utterances,
        }

    try:
        return await checkpoint("remake:asr", recognize_and_settle)
    except (RecognitionRejected, VideoProviderError, TimeoutError, httpx.HTTPError) as exc:
        logger.warning("remake_asr_degraded error_type=%s", type(exc).__name__)
        return {**base_payload, "asr_status": "degraded"}


def episode_transcript_context(audio_evidence: dict[str, Any], *, max_lines: int = 80) -> list[dict[str, Any]]:
    """供全局资产阶段辨认角色称呼的全集精简台词列表。"""
    utterances = audio_evidence.get("utterances") or []
    if not utterances:
        return []
    if len(utterances) <= max_lines:
        return list(utterances)
    step = len(utterances) / float(max_lines)
    return [utterances[int(i * step)] for i in range(max_lines)]


def slice_shot_audio(audio_evidence: dict[str, Any], start_s: float, end_s: float) -> dict[str, Any]:
    """将全片 ASR 台词与声学峰值无歧义切片到当前生成区间，自动过滤跨切口微小尾音残留。"""
    has_audio = bool(audio_evidence.get("has_audio"))
    window_db: list[float] = audio_evidence.get("window_db") or []
    lo_idx = max(0, int(math.floor(start_s / WINDOW_SECONDS)))
    hi_idx = min(len(window_db), max(lo_idx + 1, int(math.ceil(end_s / WINDOW_SECONDS))))
    seg_db = window_db[lo_idx:hi_idx]
    mean_db = round(float(np.mean(seg_db)), 1) if seg_db else -99.0
    peak_db = round(float(np.max(seg_db)), 1) if seg_db else -99.0
    has_sound = has_audio and peak_db >= SILENCE_FLOOR_DB

    transients = [
        round(t, 2)
        for t in (audio_evidence.get("transients") or [])
        if start_s <= t < end_s
    ][:4]

    heard: list[dict[str, Any]] = []
    for item in audio_evidence.get("utterances") or []:
        u_start = float(item["start_seconds"])
        u_end = float(item["end_seconds"])
        if u_end <= start_s or u_start >= end_s:
            continue
        # 上一镜已说完、仅不到 0.22s 尾音余振滑过切点时直接丢弃，防止相邻分镜重复写同一句台词
        if u_start < start_s and (u_end - start_s) < CROSS_CUT_BLEED_SECONDS:
            continue
        # 本镜末尾刚起音不足 0.15s 且主要发音在下一镜时归入下一镜
        if u_end > end_s and (end_s - u_start) < 0.15 and (u_end - end_s) >= CROSS_CUT_BLEED_SECONDS:
            continue
        entry: dict[str, Any] = {
            "start_seconds": round(max(start_s, u_start), 3),
            "end_seconds": round(min(end_s, u_end), 3),
            "text": item["text"],
        }
        if item.get("speaker_hint"):
            entry["speaker_hint"] = item["speaker_hint"]
        if u_start < start_s:
            entry["crosses_from_previous"] = True
            entry["utterance_onset_seconds"] = round(u_start, 3)
        if u_end > end_s + 0.15:
            entry["crosses_to_next"] = True
        heard.append(entry)

    return {
        "asr_status": audio_evidence.get("asr_status", "not_configured"),
        "heard_utterances": heard,
        "audio_cues": {
            "has_sound": has_sound,
            "mean_db": mean_db,
            "transient_seconds": transients,
        },
    }


def _const(value: dict[str, Any]) -> Callable[[], Awaitable[dict[str, Any]]]:
    async def _fn() -> dict[str, Any]:
        return value

    return _fn
