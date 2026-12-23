"""CatAPI SAUC 2.0 双向流式语音识别桥接与口语纠错整理回归测试。"""
import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

from fastapi import HTTPException
import pytest

from prompts.voice_polish import voice_polish_messages
from services.audio_recognition import voice_stream


def _make_ctx(team_id: int | None = 1, user_id: int = 10):
    return SimpleNamespace(team_id=team_id, user=SimpleNamespace(id=user_id))


def _make_target(group_id: int | None = 4):
    cfg = SimpleNamespace(
        id=9,
        scope="studio_platform",
        api_key="sk-cat-test",
        model="volc.seedasr.sauc.duration",
        base_url="https://cat.example.com/v1",
        group_id=group_id,
        pricing={"type": "asr", "currency": "CNY", "billing_unit": "minute", "price_per_minute": 0.016667},
        processing_options={"asr_capabilities": {"streaming": True, "ws_path": "/v1/api/v3/sauc/stream"}},
    )
    return voice_stream.StreamingAsrTarget(
        config=cfg,
        ws_url="wss://cat.example.com/v1/api/v3/sauc/stream",
        model="volc.seedasr.sauc.duration",
        api_key="sk-cat-test",
        group_id=group_id,
        http_root="https://cat.example.com/v1",
    )


class FakeUpstreamWs:
    def __init__(self, incoming: list[dict]):
        self._queue: asyncio.Queue[str | None] = asyncio.Queue()
        for item in incoming:
            self._queue.put_nowait(json.dumps(item))
        self.sent: list[str | bytes] = []
        self.closed = False

    async def recv(self):
        item = await self._queue.get()
        if item is None:
            raise StopAsyncIteration
        return item

    def __aiter__(self):
        return self

    async def __anext__(self):
        item = await self._queue.get()
        if item is None:
            raise StopAsyncIteration
        return item

    async def send(self, payload: str | bytes):
        self.sent.append(payload)

    def push(self, payload: dict):
        self._queue.put_nowait(json.dumps(payload))

    async def close(self):
        self.closed = True
        self._queue.put_nowait(None)


def test_voice_polish_messages_contains_system_rules_and_user_transcript():
    msgs = voice_polish_messages("把那个第一镜头的分件，不对，分镜调暗一点")
    assert len(msgs) == 2
    assert msgs[0]["role"] == "system"
    assert "猫影" in msgs[0]["content"]
    assert "分禁" in msgs[0]["content"]
    assert "改口" in msgs[0]["content"]
    assert msgs[1] == {"role": "user", "content": "把那个第一镜头的分件，不对，分镜调暗一点"}


def test_build_cat_sauc_ws_url_and_headers():
    assert voice_stream.build_cat_sauc_ws_url("https://cat.example.com/v1", "/v1/api/v3/sauc/stream") == "wss://cat.example.com/v1/api/v3/sauc/stream"
    assert voice_stream.build_cat_sauc_ws_url("https://cat.example.com/v1", "/api/v3/sauc/stream") == "wss://cat.example.com/v1/api/v3/sauc/stream"
    assert voice_stream.build_cat_sauc_ws_url("http://127.0.0.1:8080/v1") == "ws://127.0.0.1:8080/v1/api/v3/sauc/stream"

    headers = voice_stream.build_cat_sauc_headers(_make_target(group_id=4))
    assert headers == {
        "Authorization": "Bearer sk-cat-test",
        "X-Api-Key": "sk-cat-test",
        "X-Cat-Model": "volc.seedasr.sauc.duration",
        "X-Cat-Group-Id": "4",
    }


@pytest.mark.asyncio
async def test_voice_stream_session_bridges_cat_sauc_and_polishes_final(monkeypatch):
    upstream = FakeUpstreamWs([
        {"type": "ready", "request_id": "req-sauc-001", "model": "volc.seedasr.sauc.duration"},
    ])
    captured_connect: dict = {}

    async def fake_connect(url, **kwargs):
        captured_connect["url"] = url
        captured_connect["headers"] = kwargs.get("additional_headers")
        captured_connect["proxy"] = kwargs.get("proxy", "MISSING")
        return upstream

    sent_to_client: list[dict] = []

    async def send_json(payload: dict):
        sent_to_client.append(payload)

    monkeypatch.setattr(
        voice_stream,
        "fetch_cat_request_receipt",
        AsyncMock(return_value={"status": "completed", "usage": {"duration_seconds": 6.624}}),
    )
    polish_mock = AsyncMock(return_value=("把第一镜头的灯光调暖一点。", True))
    monkeypatch.setattr(voice_stream, "polish_voice_transcript", polish_mock)
    record_asr_mock = AsyncMock()
    monkeypatch.setattr(voice_stream.billing_recorder, "record_asr", record_asr_mock)

    session = voice_stream.VoiceStreamSession(
        ctx=_make_ctx(team_id=3, user_id=22),
        target=_make_target(group_id=7),
        send_json=send_json,
        novel_id=18,
        model_id=5,
        connect_ws=fake_connect,
    )

    await session.start()
    assert captured_connect["url"] == "wss://cat.example.com/v1/api/v3/sauc/stream"
    assert captured_connect["proxy"] is None
    assert captured_connect["headers"]["X-Cat-Model"] == "volc.seedasr.sauc.duration"
    assert captured_connect["headers"]["X-Cat-Group-Id"] == "7"
    assert session.request_id == "req-sauc-001"

    # 第一条发往上游的是 start 配置帧
    start_frame = json.loads(upstream.sent[0])
    assert start_frame["type"] == "start"
    assert start_frame["sample_rate"] == 16000

    # 转发浏览器 PCM 分片（0.5s）
    pcm_chunk = b"\x00\x01" * 8000
    await session.forward_pcm(pcm_chunk)
    assert upstream.sent[1] == pcm_chunk

    # 上游推送 partial，应实时透传给前端
    upstream.push({"type": "partial", "text": "把第一镜头灯光调暗", "request_id": "req-sauc-001"})
    await asyncio.sleep(0.02)
    assert {"type": "partial", "text": "把第一镜头灯光调暗"} in sent_to_client

    # 结束录音，上游返回 final
    finish_task = asyncio.create_task(session.finish())
    await asyncio.sleep(0.02)
    assert json.loads(upstream.sent[-1]) == {"type": "stop"}

    upstream.push({
        "type": "final",
        "text": "把第一镜头灯光调暗，不对调暖一点",
        "duration_seconds": 6.5,
        "request_id": "req-sauc-001",
    })
    result = await finish_task

    assert result == {
        "text": "把第一镜头的灯光调暖一点。",
        "raw_text": "把第一镜头灯光调暗，不对调暖一点",
        "polished": True,
        "duration": 6.624,
        "request_id": "req-sauc-001",
    }
    assert upstream.closed is True
    polish_mock.assert_awaited_once()
    record_asr_mock.assert_awaited_once()
    assert record_asr_mock.call_args.kwargs["novel_id"] == 18
    assert record_asr_mock.call_args.kwargs["seconds"] == 6.624


@pytest.mark.asyncio
async def test_voice_stream_session_surfaces_upstream_error(monkeypatch):
    upstream = FakeUpstreamWs([
        {"type": "ready", "request_id": "req-err-1", "model": "volc.seedasr.sauc.duration"},
    ])

    async def fake_connect(_url, **_kwargs):
        return upstream

    sent_to_client: list[dict] = []

    async def send_json(payload: dict):
        sent_to_client.append(payload)

    session = voice_stream.VoiceStreamSession(
        ctx=_make_ctx(),
        target=_make_target(),
        send_json=send_json,
        connect_ws=fake_connect,
    )
    await session.start()
    await session.forward_pcm(b"\x00\x01" * 8000)

    upstream.push({"type": "error", "code": "upstream_error", "message": "音频通道异常", "request_id": "req-err-1"})
    await asyncio.sleep(0.02)
    assert {"type": "error", "message": "音频通道异常"} in sent_to_client

    with pytest.raises(HTTPException) as exc:
        await session.finish()
    assert exc.value.status_code == 502
    assert "音频通道异常" in exc.value.detail


@pytest.mark.asyncio
async def test_polish_voice_transcript_falls_back_to_raw_when_no_text_model(monkeypatch):
    monkeypatch.setattr(voice_stream, "_resolve_polish_text_config", AsyncMock(return_value=None))
    text, polished = await voice_stream.polish_voice_transcript(
        "把镜头一的背景换一下",
        ctx=_make_ctx(),
    )
    assert text == "把镜头一的背景换一下"
    assert polished is False


@pytest.mark.asyncio
async def test_polish_voice_transcript_supports_studio_platform_and_responses_api(monkeypatch):
    platform_responses_cfg = SimpleNamespace(
        id=352,
        scope="studio_platform",
        team_id=None,
        is_active=True,
        api_key="sk-cat-text",
        base_url="https://cat.example.com/v1",
        model="gpt-6.3-astra",
        text_api="responses",
        group_id=43,
    )
    monkeypatch.setattr(
        voice_stream.AiModelConfig,
        "get_or_none",
        AsyncMock(return_value=platform_responses_cfg),
    )

    resolved = await voice_stream._resolve_polish_text_config(_make_ctx(team_id=1), preferred_model_id=352)
    assert resolved is platform_responses_cfg

    captured: dict = {}

    class FakeResponsesApi:
        async def create(self, **kwargs):
            captured["responses_kwargs"] = kwargs
            return SimpleNamespace(output_text="什么情况？不是让你帮我删除分镜一里没有用到的这些资产吗？")

    class FakeOpenAIClient:
        def __init__(self, **kwargs):
            captured["client_kwargs"] = kwargs
            self.responses = FakeResponsesApi()
            self.closed = False

        async def close(self):
            self.closed = True
            captured["closed"] = True

    monkeypatch.setattr(voice_stream, "AsyncOpenAI", FakeOpenAIClient)

    polished_text, changed = await voice_stream.polish_voice_transcript(
        "什么情况？不是让你帮我删除分禁一里没有用到的这些资产吗？",
        ctx=_make_ctx(team_id=1),
        preferred_model_id=352,
    )

    assert changed is True
    assert polished_text == "什么情况？不是让你帮我删除分镜一里没有用到的这些资产吗？"
    assert captured["client_kwargs"]["default_headers"] == {"X-Cat-Group-Id": "43"}
    assert captured["responses_kwargs"]["model"] == "gpt-6.3-astra"
    assert "分禁→分镜" in captured["responses_kwargs"]["instructions"]
    assert captured["closed"] is True
