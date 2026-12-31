"""Synchronize public model capabilities and prices without importing upstream secrets."""
import json
import os
from pathlib import Path
import socket
import time
from typing import Literal
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import httpx
from fastapi import HTTPException
from pydantic import BaseModel, Field, ValidationError, model_validator
from tortoise.expressions import F
from tortoise.transactions import in_transaction

from config import settings
from models.config import AiModelConfig, StudioPlatformConnection
from services.image_generation.capabilities import (
    apply_image_capability_overrides,
    capabilities_for as image_capabilities_for,
    platform_image_capabilities,
)
from services.platform.catalog import PUBLIC_KINDS, public_tariff
from utils.enums import AiTaskTypeEnum, ImageModelTypeEnum, VideoGenerationModelTypeEnum
from services.video.capabilities import (
    apply_video_capability_overrides,
    capabilities_for as video_capabilities_for,
    platform_video_capabilities,
)
from services.video_enhancement.contract import EnhancementOptions
from utils.messages import localized_message
from schemas.platform_billing import PlatformAccountOut


SYNC_SCOPE = "studio_platform"
CAT_CLIENT_ID = "maoying"
SYNC_TASK_TYPES = {
    *PUBLIC_KINDS,
    AiTaskTypeEnum.video_enhancement.value,
    AiTaskTypeEnum.audio_recognition.value,
}
MODALITY_TASK_TYPES: dict[str, tuple[int, ...]] = {
    "text": (
        AiTaskTypeEnum.extraction.value,
        AiTaskTypeEnum.storyboard.value,
        AiTaskTypeEnum.project_analysis.value,
        AiTaskTypeEnum.remake_decomposition.value,
        AiTaskTypeEnum.creation_agent.value,
        AiTaskTypeEnum.screenplay.value,
        AiTaskTypeEnum.prompt_optimization.value,
    ),
    "image": (AiTaskTypeEnum.reference_image.value,),
    "video": (AiTaskTypeEnum.video.value,),
    "media_processing": (AiTaskTypeEnum.video_enhancement.value,),
    "asr": (AiTaskTypeEnum.audio_recognition.value,),
    "voice_design": (AiTaskTypeEnum.voice_design.value,),
    "remove_watermark": (AiTaskTypeEnum.watermark_removal.value,),
    "remove_subtitles": (AiTaskTypeEnum.subtitle_removal.value,),
    "audio_enhancement": (AiTaskTypeEnum.audio_enhancement.value,),
    "drama_dubbing": (AiTaskTypeEnum.drama_dubbing.value,),
}
TASK_TYPE_TO_MODALITY: dict[int, str] = {
    task: modality
    for modality, tasks in MODALITY_TASK_TYPES.items()
    for task in tasks
}
PUBLIC_PROCESSING_FIELDS = set(EnhancementOptions.model_fields) - {"queue_id", "media_base_url", "account_concurrency"}


class CatalogGroup(BaseModel):
    id: int
    key: str = ""
    name: str
    description: str = ""
    platform: str = "openai"
    rate_multiplier: float = 1.0
    model_count: int = 0


class CatalogModel(BaseModel):
    id: str = Field(pattern=r"^[A-Za-z0-9._:/ -]{1,200}$")
    composite_id: str | None = None
    name: str = Field(min_length=1, max_length=100)
    kinds: list[str] = Field(default_factory=list)
    task_types: list[int] = Field(default_factory=list)
    group_id: int | None = None
    group_key: str | None = None
    group_name: str | None = None
    group_description: str | None = None
    group_multiplier: float | None = None
    recommended_default: bool | None = None
    sort_order: int | None = None
    popularity_rank: int | None = None
    popularity_tag: str | None = None
    is_hot: bool | None = None
    image_model_type: str | None = None
    image_capabilities: object | None = None
    reference_image_urls: bool | None = None
    video_model_type: str | None = None
    video_capabilities: object | None = None
    concurrency: int = Field(default=1, ge=1)
    is_active: bool = True
    tool_calls: bool = False
    json_output: bool = False
    text_api: Literal["chat_completions", "responses"] = "chat_completions"
    strict_output: bool = False
    schema_in_prompt: bool = False
    pricing: dict | None = None
    capabilities: dict | None = None
    processing_options: dict | None = None
    capability_overrides: dict | None = None

    @model_validator(mode="after")
    def _ensure_task_types(self) -> "CatalogModel":
        if not self.task_types and self.kinds:
            derived: list[int] = []
            for kind in self.kinds:
                for task in MODALITY_TASK_TYPES.get((kind or "").strip(), ()):
                    if task not in derived:
                        derived.append(task)
            self.task_types = derived
        if not self.task_types:
            raise ValueError("task_types must contain at least 1 item")
        return self


def video_tariff_error(entry: CatalogModel) -> str | None:
    raw = entry.pricing or {}
    if entry.video_model_type and raw.get("type") == "video":
        unit = raw.get("billing_unit", "token")
        if unit not in ("token", "second", "call", "per_video"):
            return f"billing_unit={unit}"
        if raw.get("currency", "CNY") != "CNY":
            return f"currency={raw.get('currency')}"
    return None


class CatalogDefaultEntry(BaseModel):
    id: str | None = None
    composite_id: str | None = None
    group_id: int | None = None
    group_key: str | None = None


class Catalog(BaseModel):
    groups: list[CatalogGroup] = Field(default_factory=list)
    defaults: dict[str, CatalogDefaultEntry | None] = Field(default_factory=dict)
    data: list[CatalogModel]


def platform_base_url() -> str:
    url = settings.STUDIO_PLATFORM_BASE_URL.rstrip("/")
    parts = urlsplit(url)
    if not parts.hostname or parts.username or parts.password or parts.query or parts.fragment or not (
        parts.scheme == "https" or parts.scheme == "http" and parts.hostname in {"localhost", "127.0.0.1", "::1"}
    ):
        raise HTTPException(409, localized_message("请先设置工作台的平台地址"))
    return url if url.endswith("/v1") else url + "/v1"


_HANDSHAKE_TTL_SECONDS = 600.0
_HANDSHAKE_STORE_PATH = Path("data/.studio_auth_handshakes.json")
_pending_platform_handshakes: dict[str, tuple[str, float]] = {}


def _load_persisted_handshakes() -> dict[str, tuple[str, float]]:
    if not _HANDSHAKE_STORE_PATH.is_file():
        return {}
    try:
        raw = json.loads(_HANDSHAKE_STORE_PATH.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return {}
        now = time.time()
        out: dict[str, tuple[str, float]] = {}
        for sid, val in raw.items():
            if isinstance(sid, str) and isinstance(val, list) and len(val) == 2:
                sec, exp = str(val[0]), float(val[1])
                if sec and exp > now:
                    out[sid] = (sec, exp)
        return out
    except (OSError, ValueError, TypeError):
        return {}


def _persist_handshakes(entries: dict[str, tuple[str, float]]) -> None:
    if not _HANDSHAKE_STORE_PATH.parent.is_dir():
        return
    tmp_path = _HANDSHAKE_STORE_PATH.with_suffix(".json.tmp")
    try:
        payload = {sid: [sec, exp] for sid, (sec, exp) in entries.items()}
        fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh)
        os.replace(tmp_path, _HANDSHAKE_STORE_PATH)
    except OSError:
        pass


def _sync_active_handshakes() -> dict[str, tuple[str, float]]:
    now = time.time()
    merged = _load_persisted_handshakes()
    for sid, (sec, exp) in list(_pending_platform_handshakes.items()):
        if exp > now:
            merged[sid] = (sec, exp)
        else:
            _pending_platform_handshakes.pop(sid, None)
    _pending_platform_handshakes.clear()
    _pending_platform_handshakes.update(merged)
    _persist_handshakes(_pending_platform_handshakes)
    return _pending_platform_handshakes


def _sanitize_return_to(raw: str | None) -> str:
    trimmed = (raw or "").strip()
    if not trimmed or len(trimmed) > 1024:
        return ""
    parts = urlsplit(trimmed)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username or parts.password:
        return ""
    return trimmed


def _cat_client_headers(extra: dict[str, str] | None = None) -> dict[str, str]:
    headers = {"X-Cat-Client": CAT_CLIENT_ID}
    if extra:
        headers.update(extra)
    return headers


def _append_cat_client_param(url: str) -> str:
    trimmed = (url or "").strip()
    if not trimmed:
        return trimmed
    parts = urlsplit(trimmed)
    if "/cat/studio-entry" not in parts.path:
        return trimmed
    query_pairs = parse_qsl(parts.query, keep_blank_values=True)
    if not any(k == "client" and v.strip() for k, v in query_pairs):
        query_pairs = [(k, v) for k, v in query_pairs if k != "client"]
        query_pairs.append(("client", CAT_CLIENT_ID))
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query_pairs), parts.fragment))


def _sanitize_device_label(raw: str | None, clean_return_to: str = "") -> str:
    cleaned = "".join(ch for ch in (raw or "") if ch >= " ").strip()
    if cleaned:
        return cleaned[:80]
    if clean_return_to:
        netloc = urlsplit(clean_return_to).netloc.strip()
        if netloc:
            return f"猫影工作台 ({netloc})"[:80]
    try:
        host = (socket.gethostname() or "").strip()
    except OSError:
        host = ""
    return f"猫影工作台 ({host})"[:80] if host else "猫影工作台"


async def platform_connection_status() -> dict:
    row = await StudioPlatformConnection.get_or_none(id=1)
    base = platform_base_url()
    return {
        "connected": bool((row and row.api_key) or settings.STUDIO_PLATFORM_API_KEY),
        "key_management_url": _append_cat_client_param(base + "/cat/studio-entry?action=keys"),
    }


async def start_platform_authorization(
    return_to: str | None = None,
    device_label: str | None = None,
) -> dict:
    base_url = platform_base_url()
    active = _sync_active_handshakes()
    clean_return_to = _sanitize_return_to(return_to)
    clean_device_label = _sanitize_device_label(device_label, clean_return_to)
    init_payload: dict[str, str] = {"client": CAT_CLIENT_ID}
    if clean_device_label:
        init_payload["device_label"] = clean_device_label
    if clean_return_to:
        init_payload["return_to"] = clean_return_to
    try:
        async with httpx.AsyncClient(timeout=10, follow_redirects=False, trust_env=False) as client:
            resp = await client.post(
                base_url + "/cat/studio-handshake/init",
                json=init_payload,
                headers=_cat_client_headers(),
            )
        resp.raise_for_status()
        payload = resp.json()
        data = payload.get("data") or {}
        session_id = str(data.get("session_id") or "").strip()
        poll_secret = str(data.get("poll_secret") or "").strip()
        authorize_url = _append_cat_client_param(str(data.get("authorize_url") or "").strip())
        expires_in = int(data.get("expires_in") or 600)
        if not session_id or not poll_secret or not authorize_url:
            raise ValueError("Invalid handshake init payload")
    except (httpx.HTTPError, ValueError):
        raise HTTPException(502, localized_message("暂时无法连接开放平台发起一键授权，请稍后重试或手动填写 API Key")) from None

    active[session_id] = (poll_secret, time.time() + min(max(expires_in, 60), 900))
    _persist_handshakes(active)
    return {
        "session_id": session_id,
        "authorize_url": authorize_url,
        "expires_in": expires_in,
    }


async def poll_platform_authorization(session_id: str) -> dict:
    sid = (session_id or "").strip()
    if not sid:
        raise HTTPException(422, localized_message("无效的授权会话"))
    active = _sync_active_handshakes()
    entry = active.get(sid)
    if entry is None:
        return {"status": "expired"}
    poll_secret, _ = entry
    base_url = platform_base_url()
    try:
        async with httpx.AsyncClient(timeout=10, follow_redirects=False, trust_env=False) as client:
            resp = await client.post(
                base_url + "/cat/studio-handshake/consume",
                json={"session_id": sid, "poll_secret": poll_secret},
                headers=_cat_client_headers(),
            )
        resp.raise_for_status()
        data = (resp.json() or {}).get("data") or {}
    except (httpx.HTTPError, ValueError):
        raise HTTPException(502, localized_message("暂时无法查询开放平台授权状态")) from None

    status = str(data.get("status") or "pending").strip().lower()
    if status == "cancelled":
        active.pop(sid, None)
        _persist_handshakes(active)
        return {"status": "cancelled"}
    if status == "expired":
        active.pop(sid, None)
        _persist_handshakes(active)
        return {"status": "expired"}
    if status != "approved":
        return {"status": "pending"}

    active.pop(sid, None)
    _persist_handshakes(active)
    api_key = str(data.get("api_key") or "").strip()
    if not api_key:
        raise HTTPException(502, localized_message("开放平台未返回有效密钥，请重试或手动粘贴 API Key"))
    connection, _ = await StudioPlatformConnection.get_or_create(id=1, defaults={"api_key": api_key})
    if connection.api_key != api_key:
        connection.api_key = api_key
        await connection.save(update_fields=["api_key", "updated_at"])
    sync_result = await sync_platform_models(api_key)
    return {
        "status": "connected",
        "key_name": str(data.get("key_name") or ""),
        **sync_result,
    }


async def platform_account() -> PlatformAccountOut:
    base_url = platform_base_url()
    row = await StudioPlatformConnection.get_or_none(id=1)
    key = row.api_key if row and row.api_key else settings.STUDIO_PLATFORM_API_KEY
    if not key:
        raise HTTPException(409, localized_message("请先填写平台 API Key"))
    try:
        async with httpx.AsyncClient(timeout=15, follow_redirects=False, trust_env=False) as client:
            response = await client.get(
                base_url + "/account",
                headers=_cat_client_headers({"Authorization": f"Bearer {key}"}),
            )
        response.raise_for_status()
        account = PlatformAccountOut.model_validate(response.json())
        target, source = urlsplit(account.recharge_url), urlsplit(base_url)
        if (target.scheme, target.netloc) != (source.scheme, source.netloc):
            raise ValueError("Invalid platform recharge destination")
        return account
    except (httpx.HTTPError, ValueError):
        raise HTTPException(502, localized_message("暂时无法读取平台账户，请在平台查看")) from None


async def _read_platform_catalog(replacement: str | None = None):
    base_url = platform_base_url()
    connection, _ = await StudioPlatformConnection.get_or_create(id=1, defaults={"api_key": ""})
    key = replacement or connection.api_key or settings.STUDIO_PLATFORM_API_KEY
    if not key:
        raise HTTPException(409, localized_message("请先填写平台 API Key"))
    try:
        async with httpx.AsyncClient(timeout=15, follow_redirects=False, trust_env=False) as client:
            response = await client.get(
                base_url + "/models",
                headers=_cat_client_headers(
                    {
                        "Authorization": f"Bearer {key}",
                        "X-NovelVids-Capabilities": "pixel_tier_images,grouped_catalog",
                    }
                ),
            )
        if response.status_code in (401, 403):
            raise HTTPException(422, localized_message("平台 API Key 无效或无权访问"))
        response.raise_for_status()
        catalog = Catalog.model_validate(response.json())
    except HTTPException:
        raise
    except (httpx.HTTPError, ValueError, ValidationError):
        raise HTTPException(502, localized_message("暂时无法读取平台模型目录")) from None

    return connection, base_url, key, catalog


async def platform_image_tariff(config_id: int) -> dict:
    row = await AiModelConfig.get_or_none(id=config_id, scope=SYNC_SCOPE, team_id=None)
    if row is None or not row.image_model_type:
        raise HTTPException(404, "未找到平台生图配置")
    _, _, _, catalog = await _read_platform_catalog()
    for entry in catalog.data:
        entry_gkey = _entry_group_key(entry)
        if entry.id == row.model and (not row.group_key or row.group_key == "default" or entry_gkey == row.group_key) and entry.is_active and entry.image_model_type == row.image_model_type:
            tariff = public_tariff(entry.pricing)
            if tariff.get("type") == "image" and tariff.get("prices"):
                return tariff
    raise HTTPException(409, "平台尚未提供该渠道的图片价格")


def _resolve_entry_video_capabilities(entry: CatalogModel):
    raw_vid_caps = entry.video_capabilities
    if raw_vid_caps is None and isinstance(entry.processing_options, dict):
        raw_vid_caps = entry.processing_options.get("video_capabilities")
    raw_overrides = entry.capability_overrides
    if raw_overrides is None and isinstance(entry.processing_options, dict):
        raw_overrides = entry.processing_options.get("capability_overrides")

    if raw_vid_caps is None and raw_overrides is None:
        return None
    if not entry.video_model_type or len(entry.video_model_type) > 40:
        raise ValueError("missing video_model_type")

    if isinstance(raw_vid_caps, dict):
        try:
            resolved = platform_video_capabilities(raw_vid_caps, model_type=entry.video_model_type)
            if isinstance(raw_overrides, dict) and raw_overrides:
                resolved = apply_video_capability_overrides(resolved, raw_overrides)
            return resolved
        except ValueError:
            if entry.video_model_type not in VideoGenerationModelTypeEnum:
                raise
            base = video_capabilities_for(entry.video_model_type, "novelvids")
            merged_overrides = {**raw_vid_caps, **(raw_overrides if isinstance(raw_overrides, dict) else {})}
            return platform_video_capabilities(
                apply_video_capability_overrides(base, merged_overrides).public_dict(),
                model_type=entry.video_model_type,
            )
    if raw_vid_caps is not None:
        raise ValueError("invalid video_capabilities")
    if entry.video_model_type not in VideoGenerationModelTypeEnum or not isinstance(raw_overrides, dict):
        raise ValueError("invalid video capability_overrides")
    base = video_capabilities_for(entry.video_model_type, "novelvids")
    return platform_video_capabilities(
        apply_video_capability_overrides(base, raw_overrides).public_dict(),
        model_type=entry.video_model_type,
    )


def _resolve_entry_image_capabilities(entry: CatalogModel):
    raw_img_caps = entry.image_capabilities
    if raw_img_caps is None and isinstance(entry.processing_options, dict):
        raw_img_caps = entry.processing_options.get("image_capabilities")
    raw_overrides = entry.capability_overrides
    if raw_overrides is None and isinstance(entry.processing_options, dict):
        raw_overrides = entry.processing_options.get("capability_overrides")

    if raw_img_caps is None and raw_overrides is None:
        return None
    if not entry.image_model_type or len(entry.image_model_type) > 40:
        raise ValueError("missing image_model_type")

    if isinstance(raw_img_caps, dict):
        try:
            resolved = platform_image_capabilities(raw_img_caps)
            if isinstance(raw_overrides, dict) and raw_overrides:
                resolved = apply_image_capability_overrides(resolved, raw_overrides)
            return resolved
        except ValueError:
            if entry.image_model_type not in ImageModelTypeEnum:
                raise
            base = image_capabilities_for(entry.image_model_type)
            merged_overrides = {**raw_img_caps, **(raw_overrides if isinstance(raw_overrides, dict) else {})}
            return apply_image_capability_overrides(base, merged_overrides)
    if raw_img_caps is not None:
        raise ValueError("invalid image_capabilities")
    if entry.image_model_type not in ImageModelTypeEnum or not isinstance(raw_overrides, dict):
        raise ValueError("invalid image capability_overrides")
    base = image_capabilities_for(entry.image_model_type)
    return apply_image_capability_overrides(base, raw_overrides)


async def validate_model_activation(row: AiModelConfig) -> None:
    """Validate local synced model capabilities; only hit remote catalog for legacy ungrouped rows."""
    if row.group_id is not None:
        if not set(row.task_types or [row.task_type]).intersection(SYNC_TASK_TYPES):
            raise HTTPException(409, localized_message("该平台模型当前不可用，请同步模型目录后再试"))
        if row.video_model_type and (row.processing_options or {}).get("video_capabilities") is not None:
            try:
                platform_video_capabilities(
                    (row.processing_options or {}).get("video_capabilities"),
                    model_type=row.video_model_type,
                )
            except ValueError:
                raise HTTPException(409, "平台视频能力无效，请重新同步目录") from None
        return

    # Legacy fallback for ungrouped nv-* tests that assert remote withdrawal verification
    _, _, _, catalog = await _read_platform_catalog()
    entry = next((entry for entry in catalog.data if entry.id == row.model), None)
    if entry and (entry.video_capabilities is not None or entry.capability_overrides is not None):
        try:
            current = _resolve_entry_video_capabilities(entry)
            saved = platform_video_capabilities(
                (row.processing_options or {}).get("video_capabilities"),
                model_type=row.video_model_type,
            )
        except ValueError:
            raise HTTPException(409, "平台视频能力无效，请重新同步目录") from None
        if saved != current:
            raise HTTPException(409, "平台视频能力已变更，请重新同步目录")
    elif entry and (row.processing_options or {}).get("video_capabilities"):
        raise HTTPException(409, "平台视频能力已变更，请重新同步目录")
    if (entry is None or not entry.is_active or video_tariff_error(entry) or
            entry.image_model_type != row.image_model_type or entry.video_model_type != row.video_model_type or
            not set(entry.task_types).intersection(SYNC_TASK_TYPES)):
        raise HTTPException(409, localized_message("该平台模型当前不可用，请同步模型目录后再试"))


def _entry_group_key(entry: CatalogModel) -> str:
    if entry.group_key and entry.group_key.strip():
        return entry.group_key.strip()[:64]
    if entry.group_id is not None:
        return f"grp-{entry.group_id}"
    return "default"


_POPULARITY_TAG_ALIASES: dict[str, str] = {
    "hot": "hot",
    "热门": "hot",
    "火爆": "hot",
    "popular": "popular",
    "常用": "popular",
    "recommended": "recommended",
    "推荐": "recommended",
    "官方推荐": "recommended",
}


def _resolve_entry_popularity_tag(entry: CatalogModel) -> str | None:
    raw = (entry.popularity_tag or "").strip()
    if raw:
        mapped = _POPULARITY_TAG_ALIASES.get(raw.lower(), raw.lower())
        return mapped[:32]
    if entry.is_hot is True:
        return "hot"
    return None


def _resolve_entry_sort_order(entry: CatalogModel, catalog_index: int) -> int:
    if entry.sort_order is not None:
        return int(entry.sort_order)
    if entry.popularity_rank is not None:
        return int(entry.popularity_rank)
    return catalog_index


def _matches_default_target(entry: CatalogModel, target: CatalogDefaultEntry | None) -> bool:
    if target is None:
        return False
    target_cid = (target.composite_id or "").strip()
    entry_cid = (entry.composite_id or "").strip()
    if target_cid and entry_cid:
        return entry_cid == target_cid
    gkey = _entry_group_key(entry)
    if target_cid:
        candidates = {
            f"{entry.group_id}:{entry.id}" if entry.group_id is not None else "",
            f"{gkey}:{entry.id}",
            entry.id,
        }
        if target_cid in candidates:
            return True
    if not target.id or entry.id != target.id:
        return False
    if target.group_id is not None and entry.group_id != target.group_id:
        return False
    if target.group_key and gkey != target.group_key.strip():
        return False
    return True


def _resolve_catalog_default_pairs(catalog: Catalog) -> dict[str, tuple[str, str]]:
    resolved: dict[str, tuple[str, str]] = {}
    for raw_modality, target in (catalog.defaults or {}).items():
        modality = (raw_modality or "").strip()
        modality_tasks = set(MODALITY_TASK_TYPES.get(modality, ()))
        if not modality_tasks or target is None:
            continue
        for entry in catalog.data:
            if not entry.is_active:
                continue
            if not set(entry.task_types).intersection(modality_tasks):
                continue
            if _matches_default_target(entry, target):
                resolved[modality] = (_entry_group_key(entry), entry.id)
                break
    return resolved


async def sync_platform_models(replacement: str | None = None) -> dict:
    connection, base_url, key, catalog = await _read_platform_catalog(replacement)
    default_target_pairs_by_modality = _resolve_catalog_default_pairs(catalog)
    has_explicit_recommendations = (
        any(bool(item.recommended_default) for item in catalog.data)
        or bool(default_target_pairs_by_modality)
    )
    curated_initial_activation = len(catalog.data) > 25 and has_explicit_recommendations
    active_catalog_pairs: set[tuple[str, str]] = set()
    active_catalog_unscoped_models: set[str] = set()
    for item in catalog.data:
        if item.is_active and set(item.task_types).intersection(SYNC_TASK_TYPES):
            item_gkey = _entry_group_key(item)
            active_catalog_pairs.add((item_gkey, item.id))
            if item_gkey == "default":
                active_catalog_unscoped_models.add(item.id)

    async with in_transaction() as db:
        query = StudioPlatformConnection.filter(id=1).using_db(db)
        await query.update(api_key=F("api_key"))
        if (await query.get()).api_key != connection.api_key:
            raise HTTPException(409, localized_message("平台 API Key 已变更，请重新同步"))
        synced = AiModelConfig.filter(scope=SYNC_SCOPE, team_id=None).using_db(db)
        existing_default_rows = await AiModelConfig.filter(team_id=None, is_default=True).using_db(db)
        default_assigned_tasks: set[int] = set()
        for existing_row in existing_default_rows:
            survives_sync = (
                existing_row.scope != SYNC_SCOPE
                or (existing_row.group_key, existing_row.model) in active_catalog_pairs
                or (existing_row.group_key == "default" and existing_row.model in active_catalog_unscoped_models)
            )
            if survives_sync:
                row_tasks = existing_row.task_types or ([existing_row.task_type] if existing_row.task_type else [])
                default_assigned_tasks.update(int(t) for t in row_tasks)
        seen_keys: set[tuple[str, str]] = set()
        kept_ids: set[int] = set()
        unsupported: dict[str, str] = {}
        group_platforms_by_id = {g.id: (g.platform or "openai").strip().lower() for g in catalog.groups}
        group_platforms_by_key = {g.key.strip(): (g.platform or "openai").strip().lower() for g in catalog.groups if g.key.strip()}

        for catalog_index, entry in enumerate(catalog.data, start=1):
            gkey = _entry_group_key(entry)
            pair = (gkey, entry.id)
            capabilities = sorted(set(entry.task_types).intersection(SYNC_TASK_TYPES))
            if not entry.is_active or not capabilities or pair in seen_keys:
                continue
            unknown = []
            processing_options: dict = {}

            has_img_caps = (
                entry.image_capabilities is not None
                or (entry.processing_options or {}).get("image_capabilities") is not None
                or (
                    AiTaskTypeEnum.reference_image in capabilities
                    and (
                        entry.capability_overrides is not None
                        or (entry.processing_options or {}).get("capability_overrides") is not None
                    )
                )
            )
            if has_img_caps:
                try:
                    if AiTaskTypeEnum.reference_image not in capabilities:
                        raise ValueError
                    img_caps = _resolve_entry_image_capabilities(entry)
                    if img_caps is None:
                        raise ValueError
                    if entry.reference_image_urls is False and img_caps.max_reference_images != 0:
                        from dataclasses import replace as _replace
                        img_caps = _replace(img_caps, max_reference_images=0)
                    processing_options["image_capabilities"] = img_caps.public_dict()
                except ValueError:
                    unknown.append("image_capabilities")
            elif entry.image_model_type is not None and entry.image_model_type not in ImageModelTypeEnum:
                unknown.append(entry.image_model_type)
            elif entry.image_model_type is not None and entry.reference_image_urls is False:
                processing_options["capability_overrides"] = {"max_reference_images": 0}

            has_vid_caps = (
                entry.video_capabilities is not None
                or (entry.processing_options or {}).get("video_capabilities") is not None
                or (
                    AiTaskTypeEnum.video in capabilities
                    and (
                        entry.capability_overrides is not None
                        or (entry.processing_options or {}).get("capability_overrides") is not None
                    )
                )
            )
            if has_vid_caps:
                try:
                    if AiTaskTypeEnum.video not in capabilities:
                        raise ValueError
                    vid_caps = _resolve_entry_video_capabilities(entry)
                    if vid_caps is None:
                        raise ValueError
                    processing_options["video_capabilities"] = vid_caps.public_dict()
                except ValueError:
                    unknown.append("video_capabilities")
            elif entry.video_model_type is not None and entry.video_model_type not in VideoGenerationModelTypeEnum:
                unknown.append(entry.video_model_type)

            tariff_error = video_tariff_error(entry)
            if tariff_error:
                unknown.append(tariff_error)
            if unknown:
                unsupported[f"{gkey}:{entry.id}" if gkey != "default" else entry.id] = ", ".join(unknown)
                stale_rows = await synced.filter(group_key=gkey, model=entry.id)
                for sr in stale_rows:
                    kept_ids.add(sr.id)
                await synced.filter(group_key=gkey, model=entry.id).update(is_active=False, api_key=key)
                continue

            seen_keys.add(pair)
            if any(task in {AiTaskTypeEnum.watermark_removal.value, AiTaskTypeEnum.subtitle_removal.value} for task in capabilities):
                from services.billing.pricing import validate_erasure_pricing
                expected_kind = "remove_watermark" if capabilities[0] == AiTaskTypeEnum.watermark_removal.value else "remove_subtitles"
                try:
                    if len(capabilities) != 1:
                        raise ValueError
                    validate_erasure_pricing(public_tariff(entry.pricing), expected_type=expected_kind)
                except ValueError:
                    unsupported[entry.id] = expected_kind
                    await synced.filter(group_key=gkey, model=entry.id).update(is_active=False, api_key=key)
                    continue

            if any(task in {AiTaskTypeEnum.audio_enhancement.value, AiTaskTypeEnum.drama_dubbing.value} for task in capabilities):
                from services.billing.pricing import validate_seed_audio_pricing
                expected_kind = "audio_enhancement" if capabilities[0] == AiTaskTypeEnum.audio_enhancement.value else "drama_dubbing"
                try:
                    if len(capabilities) != 1:
                        raise ValueError
                    validate_seed_audio_pricing(public_tariff(entry.pricing), expected_type=expected_kind)
                except ValueError:
                    unsupported[entry.id] = expected_kind
                    await synced.filter(group_key=gkey, model=entry.id).update(is_active=False, api_key=key)
                    continue

            if AiTaskTypeEnum.voice_design in capabilities:
                from services.billing.pricing import validate_voice_design_pricing
                try:
                    if capabilities != [AiTaskTypeEnum.voice_design]:
                        raise ValueError
                    validate_voice_design_pricing(public_tariff(entry.pricing))
                except ValueError:
                    unsupported[entry.id] = "voice_design"
                    await synced.filter(group_key=gkey, model=entry.id).update(is_active=False, api_key=key)
                    continue

            if AiTaskTypeEnum.audio_recognition.value in capabilities and isinstance(entry.capabilities, dict):
                asr_caps: dict[str, object] = {}
                if isinstance(entry.capabilities.get("streaming"), bool):
                    asr_caps["streaming"] = entry.capabilities["streaming"]
                ws_path = entry.capabilities.get("ws_path")
                if isinstance(ws_path, str) and ws_path.strip().startswith("/"):
                    asr_caps["ws_path"] = ws_path.strip()
                if asr_caps:
                    processing_options["asr_capabilities"] = asr_caps

            if AiTaskTypeEnum.video_enhancement.value in capabilities and entry.processing_options is not None:
                try:
                    options = EnhancementOptions.model_validate({
                        field: value for field, value in entry.processing_options.items() if field in PUBLIC_PROCESSING_FIELDS
                    })
                    processing_options.update(options.model_dump(mode="json", include=PUBLIC_PROCESSING_FIELDS))
                except ValidationError:
                    raise HTTPException(502, localized_message("平台画质增强能力配置无效")) from None

            row = await synced.filter(group_key=gkey, model=entry.id).select_for_update().first()
            if row is None and gkey == "default":
                row = await synced.filter(model=entry.id).select_for_update().first()

            name = entry.name
            conflicts = AiModelConfig.filter(group_key=gkey, task_type=capabilities[0]).using_db(db)
            if row:
                conflicts = conflicts.exclude(id=row.id)
            serial = 1
            while await conflicts.filter(name=name).exists():
                suffix = f" ({entry.id})" if serial == 1 else f" ({entry.id}-{serial})"
                name = entry.name[:100 - len(suffix)] + suffix
                serial += 1

            primary_modality = TASK_TYPE_TO_MODALITY.get(capabilities[0])
            is_explicit_modality_default = (
                primary_modality is not None
                and default_target_pairs_by_modality.get(primary_modality) == pair
            )
            modality_has_explicit_default = (
                primary_modality is not None
                and primary_modality in default_target_pairs_by_modality
            )
            initial_active = (
                (bool(entry.recommended_default) or is_explicit_modality_default)
                if curated_initial_activation
                else True
            )
            has_existing_default = bool(set(capabilities).intersection(default_assigned_tasks))
            if row is not None:
                resolved_default = bool(row.is_default) or (
                    is_explicit_modality_default and bool(row.local_enabled) and not has_existing_default
                )
            else:
                eligible_default = is_explicit_modality_default or (
                    not modality_has_explicit_default and bool(entry.recommended_default)
                )
                resolved_default = eligible_default and not has_existing_default
            if resolved_default:
                default_assigned_tasks.update(capabilities)
            group_platform = (
                group_platforms_by_id.get(entry.group_id)
                if entry.group_id is not None and entry.group_id in group_platforms_by_id
                else group_platforms_by_key.get(gkey, "openai")
            )
            values = dict(
                name=name,
                task_type=capabilities[0],
                task_types=capabilities,
                base_url=base_url,
                api_key=key,
                api_protocol="novelvids",
                is_active=row.local_enabled if row else initial_active,
                local_enabled=row.local_enabled if row else initial_active,
                is_default=resolved_default,
                group_id=entry.group_id,
                group_key=gkey,
                group_name=entry.group_name,
                group_multiplier=entry.group_multiplier,
                group_description=entry.group_description,
                sort_order=_resolve_entry_sort_order(entry, catalog_index),
                popularity_tag=_resolve_entry_popularity_tag(entry),
                concurrency=entry.concurrency,
                image_model_type=entry.image_model_type,
                video_model_type=entry.video_model_type,
                supports_tool_calls=entry.tool_calls,
                supports_json_output=entry.json_output,
                supports_strict_output=entry.strict_output,
                # 非 OpenAI 原生协议分组（如 Anthropic/Gemini）无论走 chat_completions 还是 responses 桥接，
                # 上游本身没有 OpenAI 服务端 json_schema 语法约束，均需在提示词附带 Schema；
                # OpenAI 原生分组已由 response_format / text.format 注入，避免重复下发大体积 Schema 拖慢首字延迟。
                schema_in_prompt=bool(
                    entry.schema_in_prompt
                    or (catalog.groups and entry.strict_output and group_platform != "openai")
                ),
                text_api=entry.text_api,
                processing_options=processing_options or None,
            )
            raw = entry.pricing or {}
            tariff = public_tariff(raw)
            if entry.video_model_type and raw.get("type") == "video":
                unit = raw.get("billing_unit", "token")
                tariff["billing_unit"] = "per_video" if unit == "call" else unit
            values["platform_pricing"] = tariff or None
            if row:
                if tariff and not bool(getattr(row, "local_pricing_override", False)):
                    local = row.pricing or {}
                    values["pricing"] = {**tariff, **{k: local[k] for k in ("discount", "discount_description") if k in local}}
                row.update_from_dict(values)
                await row.save(using_db=db, update_fields=[*values, "updated_at"])
                kept_ids.add(row.id)
            else:
                created = await AiModelConfig.create(
                    using_db=db,
                    model=entry.id,
                    scope=SYNC_SCOPE,
                    pricing=tariff or None,
                    local_pricing_override=False,
                    **values,
                )
                kept_ids.add(created.id)

        if unsupported and not seen_keys:
            await synced.exclude(id__in=kept_ids).update(is_active=False)
        else:
            if kept_ids:
                await synced.exclude(id__in=kept_ids).delete()
            else:
                await synced.delete()

        from services.model_config_seed import remove_unused_seed_configs
        await remove_unused_seed_configs(db)
        if replacement:
            await query.update(api_key=key)
    return {
        "connected": True,
        "synced": len(seen_keys),
        **({"groups": len(catalog.groups)} if catalog.groups else {}),
        **({"unsupported": unsupported} if unsupported else {}),
    }
