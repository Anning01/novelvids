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
