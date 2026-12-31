import httpx
import pytest

from config import settings
from models.config import AiModelConfig, StudioPlatformConnection
from services import studio_platform
from services.model_resolution import resolve_scope_configs


@pytest.mark.asyncio
async def test_grouped_catalog_sync_toggle_and_default_pinning(monkeypatch):
    from fastapi import FastAPI
    from auth.deps import AuthContext, get_auth_context
    from api.config import router

    monkeypatch.setattr(settings, "DEPLOYMENT_ROLE", "studio")
    monkeypatch.setattr(settings, "STUDIO_PLATFORM_BASE_URL", "http://127.0.0.1:8080")
    await StudioPlatformConnection.all().delete()
    await AiModelConfig.all().delete()

    app = FastAPI()
    app.include_router(router, prefix="/api/config")
    app.dependency_overrides[get_auth_context] = lambda: AuthContext(is_super_admin=True)

    grouped_catalog = {
        "groups": [
            {"id": 3, "key": "grp-3", "name": "Claude 对话 · 特惠正价", "platform": "anthropic", "rate_multiplier": 0.075, "model_count": 1},
            {"id": 8, "key": "grp-8", "name": "Claude 对话 · 长期高稳正价", "platform": "anthropic", "rate_multiplier": 0.525, "model_count": 1},
            {"id": 21, "key": "grp-21", "name": "Gemini Nano Banana 原生4K生图", "platform": "gemini", "rate_multiplier": 0.135, "model_count": 1},
        ],
        "data": [
            {
                "id": "claude-sonnet-5-5",
                "name": "claude-sonnet-5-5",
                "group_id": 3,
                "group_key": "grp-3",
                "group_name": "Claude 对话 · 特惠正价",
                "group_multiplier": 0.075,
                "group_description": "• 现价：0.075x",
                "recommended_default": True,
                "task_types": [1, 3, 5, 6, 7],
                "tool_calls": True,
                "json_output": True,
                "strict_output": True,
                "pricing": {"type": "text", "currency": "CNY", "input_price_per_1m": 0.225, "output_price_per_1m": 1.125},
            },
            {
                "id": "claude-sonnet-5-5",
                "name": "claude-sonnet-5-5",
                "group_id": 8,
                "group_key": "grp-8",
                "group_name": "Claude 对话 · 长期高稳正价",
                "group_multiplier": 0.525,
                "group_description": "• 现价：0.525x",
                "recommended_default": False,
                "task_types": [1, 3, 5, 6, 7],
                "tool_calls": True,
                "json_output": True,
                "strict_output": True,
                "pricing": {"type": "text", "currency": "CNY", "input_price_per_1m": 1.575, "output_price_per_1m": 7.875},
            },
            {
                "id": "gemini-3-pro-image-preview",
                "name": "Gemini 3 Pro 原生4K生图",
                "group_id": 21,
                "group_key": "grp-21",
                "group_name": "Gemini Nano Banana 原生4K生图",
                "group_multiplier": 0.135,
                "recommended_default": True,
                "task_types": [2],
                "image_model_type": "nano_banana_pro",
                "image_capabilities": {
                    "clarities": ["1K", "2K", "4K"],
                    "aspect_ratios": ["1:1", "16:9", "9:16"],
                    "output_formats": ["png", "jpeg"],
                    "generation_counts": [1, 2],
                    "default_clarity": "2K",
                    "default_aspect_ratio": "16:9",
                    "default_output_format": "png",
                    "default_generation_count": 1,
                },
                "pricing": {"type": "image", "currency": "CNY", "prices": {"1K": 0.225, "2K": 0.225, "4K": 0.225}},
            },
        ],
    }

    orig_client = httpx.AsyncClient
    monkeypatch.setattr(
        studio_platform.httpx,
        "AsyncClient",
        lambda **kw: orig_client(**kw, transport=httpx.MockTransport(lambda _: httpx.Response(200, json=grouped_catalog))),
    )

    async with orig_client(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.put("/api/config/studio-platform", json={"api_key": "sk-catapi_test_key_123456"})
        assert resp.status_code == 200, resp.text
        assert resp.json()["data"] == {"connected": True, "synced": 3, "groups": 3}

        # Both Claude Sonnet rows across grp-3 and grp-8 coexist without overwriting each other
        claude_rows = await AiModelConfig.filter(model="claude-sonnet-5-5").order_by("group_id")
        assert [r.group_id for r in claude_rows] == [3, 8]
        assert claude_rows[0].is_default is True and claude_rows[1].is_default is False
        assert all(r.schema_in_prompt is True for r in claude_rows)

        patch_resp = await client.patch(f"/api/config/{claude_rows[0].id}", json={"schema_in_prompt": False})
        assert patch_resp.status_code == 200 and patch_resp.json()["data"]["schema_in_prompt"] is False
        await claude_rows[0].refresh_from_db()
        assert claude_rows[0].schema_in_prompt is False

        # Pin grp-8 as default -> resolve_scope_configs returns grp-8 first!
        pin_resp = await client.post(f"/api/config/{claude_rows[1].id}/set-default")
        assert pin_resp.status_code == 200 and pin_resp.json()["data"]["is_default"] is True
        ordered = await resolve_scope_configs(7, team_id=None)
        assert ordered[0].group_id == 8

        # Dynamic image capabilities for nano_banana_pro are listed in /api/config/image-generation/models
        img_resp = await client.get("/api/config/image-generation/models")
        assert img_resp.status_code == 200
        imgs = img_resp.json()["data"]
        assert len(imgs) == 1 and imgs[0]["model_type"] == "nano_banana_pro"
        assert imgs[0]["group_name"] == "Gemini Nano Banana 原生4K生图"
        assert imgs[0]["capabilities"]["clarities"] == ["1K", "2K", "4K"]

        # Batch group toggle disables grp-8 cleanly
        tog_resp = await client.post("/api/config/groups/grp-8/toggle", json={"is_active": False})
        assert tog_resp.status_code == 200 and tog_resp.json()["data"]["updated"] == 1
        await claude_rows[1].refresh_from_db()
        assert claude_rows[1].is_active is False and claude_rows[1].local_enabled is False


@pytest.mark.asyncio
async def test_grouped_catalog_syncs_openai_responses_and_non_openai_schema_in_prompt(monkeypatch):
    monkeypatch.setattr(settings, "DEPLOYMENT_ROLE", "studio")
    monkeypatch.setattr(settings, "STUDIO_PLATFORM_BASE_URL", "http://127.0.0.1:8080")
    await StudioPlatformConnection.all().delete()
    await AiModelConfig.all().delete()

    catalog_payload = {
        "groups": [
            {"id": 4, "key": "grp-4", "name": "ChatGPT 对话", "platform": "openai", "rate_multiplier": 1.0, "model_count": 1},
            {"id": 3, "key": "grp-3", "name": "Claude 对话", "platform": "anthropic", "rate_multiplier": 1.0, "model_count": 1},
        ],
        "data": [
            {
                "id": "gpt-6.3-astra",
                "name": "GPT 6.3 Astra",
                "group_id": 4,
                "group_key": "grp-4",
                "group_name": "ChatGPT 对话",
                "task_types": [1, 3, 5, 6, 7],
                "tool_calls": True,
                "json_output": True,
                "strict_output": True,
                "text_api": "responses",
                "schema_in_prompt": False,
                "pricing": {"type": "text", "currency": "CNY", "input_price_per_1m": 5.0, "output_price_per_1m": 15.0},
            },
            {
                "id": "claude-sonnet-5-5",
                "name": "Claude Sonnet 5.5",
                "group_id": 3,
                "group_key": "grp-3",
                "group_name": "Claude 对话",
                "task_types": [1, 3, 5, 6, 7],
                "tool_calls": True,
                "json_output": True,
                "strict_output": True,
                "text_api": "responses",
                "pricing": {"type": "text", "currency": "CNY", "input_price_per_1m": 3.0, "output_price_per_1m": 15.0},
            },
        ],
    }

    orig_client = httpx.AsyncClient
    monkeypatch.setattr(
        studio_platform.httpx,
        "AsyncClient",
        lambda **kw: orig_client(**kw, transport=httpx.MockTransport(lambda _: httpx.Response(200, json=catalog_payload))),
    )

    await studio_platform.sync_platform_models("sk-catapi_test_responses")
    gpt_row = await AiModelConfig.get(model="gpt-6.3-astra")
    claude_row = await AiModelConfig.get(model="claude-sonnet-5-5")
    assert gpt_row.text_api == "responses"
    assert gpt_row.schema_in_prompt is False
    assert claude_row.text_api == "responses"
    assert claude_row.schema_in_prompt is True


@pytest.mark.asyncio
async def test_cat_connect_handshake_statuses_headers_and_defaults_autobinding(monkeypatch, tmp_path):
    import json
    from fastapi import FastAPI
    from auth.deps import AuthContext, get_auth_context
    from api.config import router

    monkeypatch.setattr(settings, "DEPLOYMENT_ROLE", "studio")
    monkeypatch.setattr(settings, "STUDIO_PLATFORM_BASE_URL", "http://127.0.0.1:8080")
    monkeypatch.setattr(settings, "STUDIO_PLATFORM_API_KEY", "")
    monkeypatch.setattr(studio_platform, "_HANDSHAKE_STORE_PATH", tmp_path / ".handshakes.json")
    studio_platform._pending_platform_handshakes.clear()
    await StudioPlatformConnection.all().delete()
    await AiModelConfig.all().delete()

    app = FastAPI()
    app.include_router(router, prefix="/api/config")
    app.dependency_overrides[get_auth_context] = lambda: AuthContext(is_super_admin=True)

    init_bodies: list[dict] = []
    seen_headers: dict[str, dict[str, str]] = {}
    session_counter = 0
    consume_Statuses: dict[str, list[dict]] = {}
    fail_first_catalog = {"active": True}

    cat_catalog = {
        "groups": [
            {"id": 3, "key": "grp-3", "name": "Claude 对话", "platform": "anthropic", "rate_multiplier": 0.1, "model_count": 1},
            {"id": 4, "key": "grp-4", "name": "ChatGPT 首选", "platform": "openai", "rate_multiplier": 0.05, "model_count": 1},
            {"id": 23, "key": "grp-23", "name": "GPT Image 2.6", "platform": "openai", "rate_multiplier": 1.0, "model_count": 1},
            {"id": 35, "key": "grp-35", "name": "H3 视频", "platform": "openai", "rate_multiplier": 1.0, "model_count": 1},
            {"id": 40, "key": "grp-40", "name": "语音识别", "platform": "openai", "rate_multiplier": 1.0, "model_count": 1},
        ],
        "defaults": {
            "text": {"id": "gpt-6.3", "composite_id": "4:gpt-6.3", "group_id": 4},
            "image": {"id": "gpt-image-2.6", "composite_id": "23:gpt-image-2.6", "group_id": 23},
            "video": {"id": "h3_video", "composite_id": "35:h3_video", "group_id": 35},
            "asr": {"id": "seed-asr-2", "composite_id": "40:seed-asr-2", "group_id": 40},
        },
        "data": [
            {
                "id": "claude-sonnet-5-5",
                "composite_id": "3:claude-sonnet-5-5",
                "name": "claude-sonnet-5-5",
                "kinds": ["text"],
                "task_types": [1, 3, 5, 6, 7, 10, 11],
                "group_id": 3,
                "group_key": "grp-3",
                "group_name": "Claude 对话",
                "recommended_default": True,
                "pricing": {"type": "text", "currency": "CNY", "input_price_per_1m": 0.3, "output_price_per_1m": 1.5},
            },
            {
                "id": "gpt-6.3",
                "composite_id": "4:gpt-6.3",
                "name": "gpt-6.3",
                "kinds": ["text"],
                "task_types": [1, 3, 5, 6, 7, 10, 11],
                "group_id": 4,
                "group_key": "grp-4",
                "group_name": "ChatGPT 首选",
                "recommended_default": False,
                "pricing": {"type": "text", "currency": "CNY", "input_price_per_1m": 0.1, "output_price_per_1m": 0.4},
            },
            {
                "id": "gpt-image-2.6",
                "composite_id": "23:gpt-image-2.6",
                "name": "GPT Image 2.6",
                "kinds": ["image"],
                "task_types": [2],
                "group_id": 23,
                "group_key": "grp-23",
                "group_name": "GPT Image 2.6",
                "image_model_type": "seedream_5_5",
                "pricing": {"type": "image", "currency": "CNY", "prices": {"1K": 0.02, "2K": 0.024, "4K": 0.03}},
            },
            {
                "id": "h3_video",
                "composite_id": "35:h3_video",
                "name": "MiniMax H3",
                "kinds": ["video"],
                "task_types": [4],
                "group_id": 35,
                "group_key": "grp-35",
                "group_name": "H3 视频",
                "video_model_type": "minimax_h3",
                "pricing": {"type": "video", "currency": "CNY", "billing_unit": "second", "prices": {"768p": 0.04, "1080p": 0.08}},
            },
            {
                "id": "seed-asr-2",
                "composite_id": "40:seed-asr-2",
                "name": "Seed ASR 2",
                "kinds": ["asr"],
                "group_id": 40,
                "group_key": "grp-40",
                "group_name": "语音识别",
                "pricing": {"type": "asr", "currency": "CNY", "price_per_minute": 0.02},
            },
        ],
    }

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        seen_headers[path] = dict(request.headers)
        if path == "/v1/cat/studio-handshake/init":
            nonlocal session_counter
            session_counter += 1
            body = json.loads(request.content.decode("utf-8"))
            init_bodies.append(body)
            sid = f"sess-cat-{session_counter:04d}"
            return httpx.Response(
                200,
                json={
                    "data": {
                        "session_id": sid,
                        "poll_secret": f"sec-{sid}",
                        "authorize_url": f"http://127.0.0.1:8080/v1/cat/studio-entry?action=authorize&session={sid}",
                        "expires_in": 600,
                    }
                },
            )
        if path == "/v1/cat/studio-handshake/consume":
            body = json.loads(request.content.decode("utf-8"))
            sid = body["session_id"]
            queue = consume_Statuses[sid]
            payload = queue.pop(0) if len(queue) > 1 else queue[0]
            return httpx.Response(200, json={"data": payload})
        if path == "/v1/models":
            if fail_first_catalog["active"]:
                fail_first_catalog["active"] = False
                return httpx.Response(502, json={"message": "temporary upstream hiccup"})
            return httpx.Response(200, json=cat_catalog)
        raise AssertionError(f"Unexpected path: {path}")

    orig_client = httpx.AsyncClient
    monkeypatch.setattr(
        studio_platform.httpx,
        "AsyncClient",
        lambda **kw: orig_client(**kw, transport=httpx.MockTransport(handler)),
    )

    async with orig_client(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        # Point 4: key_management_url carries client=maoying
        status_resp = await client.get("/api/config/studio-platform")
        assert status_resp.status_code == 200
        assert status_resp.json()["data"]["key_management_url"] == "http://127.0.0.1:8080/v1/cat/studio-entry?action=keys&client=maoying"

        # Point 1 & 4: init sends client=maoying, device_label, return_to (omitted when desktop mode), and appends client=maoying to studio-entry
        s1 = (
            await client.post(
                "/api/config/studio-platform/authorize/start",
                json={"return_to": "http://localhost:3000/#/models", "device_label": "猫影工作台 (localhost:3000)"},
            )
        ).json()["data"]
        assert init_bodies[-1] == {
            "client": "maoying",
            "device_label": "猫影工作台 (localhost:3000)",
            "return_to": "http://localhost:3000/#/models",
        }
        assert seen_headers["/v1/cat/studio-handshake/init"]["x-cat-client"] == "maoying"
        assert s1["authorize_url"].endswith(f"session={s1['session_id']}&client=maoying")

        # Point 2a: cancelled stops polling and clears local session
        consume_Statuses[s1["session_id"]] = [{"status": "pending"}, {"status": "cancelled"}]
        p_pending = (await client.post("/api/config/studio-platform/authorize/poll", json={"session_id": s1["session_id"]})).json()["data"]
        assert p_pending == {"status": "pending"}
        p_cancel = (await client.post("/api/config/studio-platform/authorize/poll", json={"session_id": s1["session_id"]})).json()["data"]
        assert p_cancel == {"status": "cancelled"}
        p_after_cancel = (await client.post("/api/config/studio-platform/authorize/poll", json={"session_id": s1["session_id"]})).json()["data"]
        assert p_after_cancel == {"status": "expired"}

        # Desktop mode (no return_to) omits return_to while still sending client & device_label
        s2 = (await client.post("/api/config/studio-platform/authorize/start")).json()["data"]
        assert init_bodies[-1]["client"] == "maoying"
        assert "return_to" not in init_bodies[-1]
        assert bool(init_bodies[-1].get("device_label"))

        # Point 2b: burn-after-reading safety — approved immediately saves api_key even if first /v1/models fails
        consume_Statuses[s2["session_id"]] = [{"status": "approved", "api_key": "sk-cat-burned-once", "key_name": "Maoying"}]
        failed_sync_poll = await client.post("/api/config/studio-platform/authorize/poll", json={"session_id": s2["session_id"]})
        assert failed_sync_poll.status_code == 502
        saved_conn = await StudioPlatformConnection.get(id=1)
        assert saved_conn.api_key == "sk-cat-burned-once"

        # Point 3: subsequent sync sends X-Cat-Client: maoying and auto-binds top-level defaults
        sync_resp = await client.post("/api/config/studio-platform/sync")
        assert sync_resp.status_code == 200
        assert seen_headers["/v1/models"]["x-cat-client"] == "maoying"
        assert sync_resp.json()["data"]["synced"] == 5

        gpt_row = await AiModelConfig.get(group_key="grp-4", model="gpt-6.3")
        claude_row = await AiModelConfig.get(group_key="grp-3", model="claude-sonnet-5-5")
        img_row = await AiModelConfig.get(group_key="grp-23", model="gpt-image-2.6")
        vid_row = await AiModelConfig.get(group_key="grp-35", model="h3_video")
        asr_row = await AiModelConfig.get(group_key="grp-40", model="seed-asr-2")
        assert gpt_row.is_default is True and claude_row.is_default is False
        assert img_row.is_default is True
        assert vid_row.is_default is True
        assert asr_row.is_default is True and asr_row.task_types == [9]

        # Re-sync after user pins claude_row preserves user's local default choice
        await client.post(f"/api/config/{claude_row.id}/set-default")
        await client.post("/api/config/studio-platform/sync")
        await gpt_row.refresh_from_db()
        await claude_row.refresh_from_db()
        assert claude_row.is_default is True and gpt_row.is_default is False


@pytest.mark.asyncio
async def test_popularity_tag_and_sort_order_sync_resolution_and_schema_compat(monkeypatch):
    from fastapi import FastAPI
    from auth.deps import AuthContext, get_auth_context
    from api.config import router
    from services.schema_compat import ensure_grouped_model_config_schema

    monkeypatch.setattr(settings, "DEPLOYMENT_ROLE", "studio")
    monkeypatch.setattr(settings, "STUDIO_PLATFORM_BASE_URL", "http://127.0.0.1:8080")
    await StudioPlatformConnection.all().delete()
    await AiModelConfig.all().delete()

    # Repeated startup schema compatibility calls must be idempotent and preserve legacy rows
    await ensure_grouped_model_config_schema()
    await ensure_grouped_model_config_schema()

    legacy_manual = await AiModelConfig.create(
        task_type=7,
        task_types=[7],
        name="自建兜底模型",
        base_url="https://api.example.com/v1",
        api_key="sk-manual-local",
        model="custom-llm",
        api_protocol="openai_compatible",
        is_active=True,
        is_default=False,
        supports_tool_calls=True,
        supports_json_output=True,
        scope="official",
    )
    assert legacy_manual.sort_order is None
    assert legacy_manual.popularity_tag is None

    popularity_catalog = {
        "groups": [
            {"id": 4, "key": "grp-4", "name": "ChatGPT 高热池", "platform": "openai", "rate_multiplier": 0.07, "model_count": 2},
            {"id": 5, "key": "grp-5", "name": "DeepSeek 官方池", "platform": "deepseek", "rate_multiplier": 0.5, "model_count": 2},
        ],
        "defaults": {
            "text": {"id": "deepseek-v4.1-flash-1214", "composite_id": "5:deepseek-v4.1-flash-1214", "group_id": 5},
        },
        "data": [
            {
                "id": "deepseek-v4.1-flash-1214",
                "name": "DeepSeek-V4.1-Flash-1214",
                "group_id": 5,
                "group_key": "grp-5",
                "group_name": "DeepSeek 官方池",
                "group_multiplier": 0.5,
                "sort_order": 1,
                "popularity_tag": "hot",
                "task_types": [1, 3, 5, 6, 7],
                "tool_calls": True,
                "json_output": True,
                "pricing": {"type": "text", "currency": "CNY", "input_price_per_1m": 0.5, "output_price_per_1m": 2.0},
            },
            {
                "id": "gpt-6.3-astra",
                "name": "GPT 6.3 Astra",
                "group_id": 4,
                "group_key": "grp-4",
                "group_name": "ChatGPT 高热池",
                "group_multiplier": 0.07,
                "sort_order": 2,
                "is_hot": True,
                "task_types": [1, 3, 5, 6, 7],
                "tool_calls": True,
                "json_output": True,
                "pricing": {"type": "text", "currency": "CNY", "input_price_per_1m": 0.56, "output_price_per_1m": 2.8},
            },
            {
                # Omitted sort_order falls back to 1-based catalog index (3) instead of inverting order by -id
                "id": "gpt-6.2-sol",
                "name": "GPT 6.2 Sol",
                "group_id": 4,
                "group_key": "grp-4",
                "group_name": "ChatGPT 高热池",
                "group_multiplier": 0.07,
                "popularity_tag": "popular",
                "task_types": [1, 3, 5, 6, 7],
                "tool_calls": True,
                "json_output": True,
                "pricing": {"type": "text", "currency": "CNY", "input_price_per_1m": 0.2, "output_price_per_1m": 1.0},
            },
            {
                "id": "deepseek-v4.1-reasoner",
                "name": "DeepSeek-V4.1-Reasoner",
                "group_id": 5,
                "group_key": "grp-5",
                "group_name": "DeepSeek 官方池",
                "group_multiplier": 0.5,
                "popularity_rank": 4,
                "popularity_tag": "recommended",
                "task_types": [1, 3, 5, 6, 7],
                "tool_calls": True,
                "json_output": True,
                "pricing": {"type": "text", "currency": "CNY", "input_price_per_1m": 1.0, "output_price_per_1m": 4.0},
            },
        ],
    }

    orig_client = httpx.AsyncClient
    monkeypatch.setattr(
        studio_platform.httpx,
        "AsyncClient",
        lambda **kw: orig_client(**kw, transport=httpx.MockTransport(lambda _: httpx.Response(200, json=popularity_catalog))),
    )

    app = FastAPI()
    app.include_router(router, prefix="/api/config")
    app.dependency_overrides[get_auth_context] = lambda: AuthContext(is_super_admin=True)

    async with orig_client(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.put("/api/config/studio-platform", json={"api_key": "sk-catapi_popularity_key"})
        assert resp.status_code == 200, resp.text

        ordered = await resolve_scope_configs(7, team_id=None)
        assert [cfg.model for cfg in ordered] == [
            "deepseek-v4.1-flash-1214",
            "gpt-6.3-astra",
            "gpt-6.2-sol",
            "deepseek-v4.1-reasoner",
            "custom-llm",
        ]
        assert [cfg.sort_order for cfg in ordered] == [1, 2, 3, 4, None]
        assert [cfg.popularity_tag for cfg in ordered] == ["hot", "hot", "popular", "recommended", None]

        list_resp = await client.get("/api/config?page=1&page_size=20")
        assert list_resp.status_code == 200
        by_model = {item["model"]: item for item in list_resp.json()["data"]["items"]}
        assert by_model["deepseek-v4.1-flash-1214"]["popularity_tag"] == "hot"
        assert by_model["deepseek-v4.1-flash-1214"]["sort_order"] == 1
        assert by_model["gpt-6.3-astra"]["popularity_tag"] == "hot"
        assert by_model["gpt-6.2-sol"]["popularity_tag"] == "popular"
        assert by_model["gpt-6.2-sol"]["sort_order"] == 3
        assert by_model["deepseek-v4.1-reasoner"]["popularity_tag"] == "recommended"
        assert by_model["deepseek-v4.1-reasoner"]["sort_order"] == 4
