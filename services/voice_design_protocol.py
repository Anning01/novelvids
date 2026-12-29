"""OpenAI-style non-streaming voice design with a WAV payload."""

import base64
from dataclasses import dataclass
from io import BytesIO
import wave

import httpx
from fastapi import HTTPException
from schemas.voice_design import VoiceDesignRequest

from services.audio_references import MAX_AUDIO_BYTES
from services.platform.call_errors import platform_error_text
from utils.messages import localized_message as msg


VOICE_PROTOCOLS = {"mimo_voice_design", "openai_compatible", "novelvids"}
MAX_RAW_VOICE_BYTES = max(MAX_AUDIO_BYTES, 50 * 1024 * 1024)


@dataclass(frozen=True)
class VoiceSample:
    data: bytes
    seconds: float
    response: dict


async def synthesize_voice(client: httpx.AsyncClient, config, request: VoiceDesignRequest) -> VoiceSample:
    header = {"api-key": config.api_key} if config.api_protocol == "mimo_voice_design" else {
        "Authorization": f"Bearer {config.api_key}"}
    if getattr(config, "group_id", None):
        header["X-Cat-Group-Id"] = str(config.group_id)
    header["Accept-Language"] = "zh-CN, zh;q=0.9"
    payload = request.model_dump(mode="json")
    payload["model"] = config.model
    response = await client.post(config.base_url.rstrip("/") + "/chat/completions", headers=header, json=payload)
    response.raise_for_status()
    try:
        body = response.json()
        if isinstance(body, dict) and (body.get("error") or body.get("status") in {"failed","cancelled","canceled"}):
            raise HTTPException(502, platform_error_text(body, secret=config.api_key,
                                request_id=response.headers.get("X-Cat-Request-Id")))
        choice = body["choices"][0]
        if choice.get("error"):
            raise HTTPException(502, platform_error_text(choice, secret=config.api_key,
                                request_id=response.headers.get("X-Cat-Request-Id")))
        encoded = choice["message"]["audio"]["data"]
        if not isinstance(encoded, str) or len(encoded) > ((MAX_RAW_VOICE_BYTES + 2) // 3) * 4:
            raise ValueError("Invalid WAV size")
        data = base64.b64decode(encoded, validate=True)
        with wave.open(BytesIO(data), "rb") as audio:
            frames = audio.getnframes()
            size = frames * audio.getsampwidth() * audio.getnchannels()
            if not frames or len(audio.readframes(frames)) != size or len(data) > MAX_RAW_VOICE_BYTES:
                raise ValueError("Invalid WAV data")
            seconds = frames / audio.getframerate()
    except (KeyError, IndexError, TypeError, ValueError, wave.Error, EOFError):
        raise HTTPException(502, msg("音色模型返回了无效的 WAV 音频")) from None
    return VoiceSample(data, seconds, body)
