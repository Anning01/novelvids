"""Resolve project voice selections into provider-compatible audio references."""

from __future__ import annotations

from utils.messages import localized_message

import asyncio
import base64
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fastapi import HTTPException

from config import settings
from models.asset import Asset
from models.audio_reference import AudioReference
from models.asset_variant import AssetVariant
from models.novel import Novel
from models.scene import Scene
from services.audio_references import audio_reference_accessible
from services.oss import make_upload_key, oss, resolve_media_url
from services.video.capabilities import VideoModelCapabilities
from utils.enums import AssetTypeEnum


@dataclass(frozen=True)
class ResolvedVoiceReference:
    reference_id: int
    nickname: str
    kind: str
    subjects: tuple[str, ...]
    url: str
    source: str
    duration: float | None


def _positive_reference_id(value: Any) -> int | None:
    try:
        reference_id = int(value)
    except (TypeError, ValueError):
        return None
    return reference_id if reference_id > 0 else None


def _has_narrator(scene: Scene) -> bool:
    params = scene.prompt_params if isinstance(scene.prompt_params, dict) else {}
    tracks = params.get("narration")
    if isinstance(tracks, list):
        if any(isinstance(line, str) and re.search(r"(?:旁白|\bNarrator\b|\bVoice[ -]?over\b)\s*(?:[（(][^\n）)]*[）)])?\s*[:：]", line, re.I) for line in tracks):
            return True
    return bool(re.search(r"(?:旁白|\bNarrator\b|\bVoice[ -]?over\b)\s*(?:[（(][^\n）)]*[）)])?\s*[:：]", scene.prompt or "", re.I))


def _character_has_dialogue(scene: Scene, names: list[str]) -> bool:
    params = scene.prompt_params if isinstance(scene.prompt_params, dict) else {}
    narration = params.get("narration")
    narration_lines = narration if isinstance(narration, list) else []
    dialogue = params.get("dialogue")
    narration_lines = [*narration_lines, *(dialogue if isinstance(dialogue, list) else [])]
    text = "\n".join([
        scene.prompt or "",
        *(line for line in narration_lines if isinstance(line, str)),
    ])
    for name in names:
        escaped = re.escape(name)
        if re.search(rf"(?:@\{{?{escaped}\}}?|{escaped})\s*(?:[（(][^\n）)]*[）)])?\s*[:：]", text):
            return True
    return False


def _local_audio_path(url: str) -> Path:
    relative = Path(url.removeprefix("/media/")).as_posix()
    media_root = Path(settings.MEDIA_PATH).resolve()
    path = (media_root / relative).resolve()
    if media_root not in path.parents or not path.is_file():
        raise HTTPException(400, detail=localized_message('本地参考音频不存在'))
    return path


def _audio_data_uri(path: Path) -> str:
    extension = path.suffix.lower().lstrip(".")
    if extension not in {"mp3", "wav"}:
        raise HTTPException(400, detail=localized_message('本地参考音频仅支持 MP3 或 WAV'))
    encoded = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"data:audio/{extension};base64,{encoded}"


async def _provider_audio_url(
    reference: AudioReference,
    capabilities: VideoModelCapabilities,
    *,
    team_id: int | None,
    cat_media: bool,
) -> str:
    url = resolve_media_url(reference.audio_url) or reference.audio_url
    if cat_media and url.startswith(("/media/", "data:audio/")):
        return url
    if url.startswith("/media/"):
        if not capabilities.supports_audio_data_uri:
            if not oss.enabled and capabilities.supports_temporary_file_upload:
                # Wan 3 适配器会在提交前把该本地 data URI 上传到百炼临时存储，
                # 再以模型绑定的 oss:// URL 调用，不会把 Base64 直接交给模型。
                return await asyncio.to_thread(_audio_data_uri, _local_audio_path(url))
            if not oss.enabled:
                raise HTTPException(
                    400,
                    detail=localized_message('当前模型不支持本地音频 Base64，请启用 OSS 或为音色“{p1}”提供公网 URL', p1=f'{reference.nickname}'),
                )
            path = _local_audio_path(url)
            extension = path.suffix.lower()
            content_type = "audio/mpeg" if extension == ".mp3" else "audio/wav"
            key = make_upload_key(team_id, path.name)
            # OSS Provider 的 put_file 使用服务端内网 endpoint；只把公网 URL 交给模型。
            await oss.put_file(key, path, content_type)
            reference.audio_url = key
            update_fields = ["audio_url", "updated_at"]
            if reference.team_id is None and team_id is not None:
                reference.team_id = team_id
                update_fields.append("team_id")
            await reference.save(update_fields=update_fields)
            return resolve_media_url(key) or key
        return await asyncio.to_thread(_audio_data_uri, _local_audio_path(url))
    if url.startswith("data:audio/") and not capabilities.supports_audio_data_uri:
        if capabilities.supports_temporary_file_upload:
            return url
        raise HTTPException(400, detail=localized_message('当前模型的参考音频仅支持公网 URL'))
    if not url.startswith(("http://", "https://", "data:audio/")):
        raise HTTPException(400, detail=localized_message('音色“{p1}”没有可用的公网 URL', p1=f'{reference.nickname}'))
    return url


async def resolve_reference_audio_url(
    raw_url: str,
    capabilities: VideoModelCapabilities,
    *,
    team_id: int | None,
    cat_media: bool,
    label: str = "参考音频",
) -> str:
    url = resolve_media_url(raw_url) or raw_url
    if cat_media and url.startswith(("/media/", "data:audio/")):
        return url
    if url.startswith("/media/"):
        if not capabilities.supports_audio_data_uri:
            if not oss.enabled and capabilities.supports_temporary_file_upload:
                return await asyncio.to_thread(_audio_data_uri, _local_audio_path(url))
            if not oss.enabled:
                raise HTTPException(
                    400,
                    detail=localized_message('当前模型不支持本地音频 Base64，请启用 OSS 或为音色“{p1}”提供公网 URL', p1=f'{label}'),
                )
            path = _local_audio_path(url)
            extension = path.suffix.lower()
            content_type = "audio/mpeg" if extension == ".mp3" else "audio/wav"
            key = make_upload_key(team_id, path.name)
            await oss.put_file(key, path, content_type)
            return resolve_media_url(key) or oss.public_url(key)
        return await asyncio.to_thread(_audio_data_uri, _local_audio_path(url))
    if url.startswith("data:audio/") and not capabilities.supports_audio_data_uri:
        if capabilities.supports_temporary_file_upload:
            return url
        raise HTTPException(400, detail=localized_message('当前模型的参考音频仅支持公网 URL'))
    if not url.startswith(("http://", "https://", "data:audio/")):
        raise HTTPException(400, detail=localized_message('音色“{p1}”没有可用的公网 URL', p1=f'{label}'))
    return url


async def resolve_voice_references(
    *,
    scene: Scene,
    novel: Novel,
    subjects: list[dict[str, Any]],
    capabilities: VideoModelCapabilities,
    cat_media: bool = False,
) -> list[ResolvedVoiceReference]:
    """Resolve only voices actually used by this shot, deduplicated by audio asset."""
    assignments: list[tuple[int, str, str]] = []
    narrator_id = _positive_reference_id(novel.narrator_audio_reference_id)
    if narrator_id and _has_narrator(scene):
        assignments.append((narrator_id, "narrator", "旁白"))
    scene_assets = {
        asset.canonical_name: asset
        for asset in await scene.assets.all()
        if asset.asset_type == AssetTypeEnum.person.value
    }
    # Voice-only speakers have no image binding. Resolve them from the confirmed
    # speaker prefix within this project, not from names mentioned in the words.
    from services.storyboard.speech_tracks import spoken_parts
    tracks = scene.prompt_params or {}
    speakers = set()
    for field in ("dialogue", "narration"):
        lines = tracks.get(field)
        if isinstance(lines, list):
            for line in lines:
                if isinstance(line, str):
                    try:
                        _, name, _ = spoken_parts(line)
                    except ValueError:
                        continue  # Historical untimed tracks use the existing bound-asset lookup.
                    speakers.add(name)
    missing = speakers.difference(scene_assets)
    if missing:
        for asset in await Asset.filter(novel_id=novel.id, asset_type=AssetTypeEnum.person.value, canonical_name__in=missing):
            scene_assets[asset.canonical_name] = asset
    metadata = scene.metadata if isinstance(scene.metadata, dict) else {}
    imported_voice_ids = set()
    bindings = metadata.get("voice_asset_ids")
    package = metadata.get("work_package")
    if isinstance(bindings, dict) and isinstance(package, dict):
        for voice in package.get("voices") or []:
            if isinstance(voice, dict) and (identifier := _positive_reference_id(bindings.get(voice.get("asset_id")))):
                imported_voice_ids.add(identifier)
    if imported_voice_ids:
        for asset in await Asset.filter(novel_id=novel.id, asset_type=AssetTypeEnum.person.value, id__in=imported_voice_ids):
            scene_assets[asset.canonical_name] = asset
    from services.video.asset_resolver import normalize_selected_variant_ids, variant_selection_ids
    selected = normalize_selected_variant_ids(metadata.get('asset_variant_ids'))
    variants = {variant.id: variant for variant in await AssetVariant.filter(
        asset_id__in=[asset.id for asset in scene_assets.values()])}

    def asset_voice_reference_id(asset: Any, variant=None) -> int | None:
        asset_metadata = asset.metadata if isinstance(asset.metadata, dict) else {}
        reference_id = _positive_reference_id(asset_metadata.get("voice_reference_id"))
        if variant is not None and isinstance(variant.metadata, dict) and "voice_reference_id" in variant.metadata:
            reference_id = _positive_reference_id(variant.metadata["voice_reference_id"])
        return reference_id

    assigned_names: set[str] = set()
    for subject in subjects:
        display_name = str(subject.get("name") or "")
        name, _, suffix = display_name.partition("#")
        asset = scene_assets.get(name)
        reference_id = _positive_reference_id(subject.get("voice_reference_id"))
        if asset is not None:
            variant_name = subject.get('variant_name') or suffix
            variant = next((row for row in variants.values() if row.asset_id == asset.id and row.name == variant_name), None)
            identifiers = variant_selection_ids(selected.get(asset.id))
            if not variant_name and len(identifiers) == 1:
                variant = variants.get(identifiers[0])
            reference_id = asset_voice_reference_id(asset, variant)
        if reference_id and display_name:
            assignments.append((reference_id, "character", display_name))
            assigned_names.add(display_name)
    for asset in scene_assets.values():
        if asset.asset_type != AssetTypeEnum.person.value:
            continue
        identifiers = variant_selection_ids(selected.get(asset.id))
        for identifier in identifiers:
            variant = variants.get(identifier)
            name = f'{asset.canonical_name}#{variant.name}' if variant and len(identifiers) > 1 else asset.canonical_name
            if name in assigned_names:
                continue
            aliases = asset.aliases if isinstance(asset.aliases, list) else []
            if variant and len(identifiers) > 1:
                aliases = [f'{alias}#{variant.name}' for alias in aliases]
            if asset.id not in imported_voice_ids and not _character_has_dialogue(scene, [name, *aliases]):
                continue
            reference_id = asset_voice_reference_id(asset, variant)
            if reference_id:
                assignments.append((reference_id, "character", name))
    if not assignments:
        return []

    reference_ids = list(dict.fromkeys(item[0] for item in assignments))
    rows = await AudioReference.filter(id__in=reference_ids, is_active=True)
    references = {
        row.id: row
        for row in rows
        if await audio_reference_accessible(
            row,
            team_id=novel.team_id,
            created_by=novel.created_by,
        )
    }
    missing = [reference_id for reference_id in reference_ids if reference_id not in references]
    if missing:
        raise HTTPException(400, detail=localized_message('分镜使用的角色或旁白音色不存在，请重新选择'))

    grouped: dict[int, tuple[str, list[str]]] = {}
    for reference_id, kind, subject in assignments:
        current = grouped.get(reference_id)
        if current is None:
            grouped[reference_id] = (kind, [subject])
        elif subject not in current[1]:
            current[1].append(subject)
    if capabilities.max_reference_audios is not None:
        if capabilities.max_reference_audios <= 0 and grouped:
            raise HTTPException(400, detail=localized_message('当前模型不支持参考音频'))
        if len(grouped) > capabilities.max_reference_audios:
            raise HTTPException(
                400,
                detail=localized_message('当前模型单个镜头最多使用 {p1} 个不同音色，请合并或减少说话角色', p1=f'{capabilities.max_reference_audios}'),
            )

    known_total_duration = 0.0
    for reference_id in grouped:
        reference = references[reference_id]
        if reference.duration is None and isinstance(reference.audio_url, str) and reference.audio_url.startswith("/media/"):
            from pathlib import Path
            import asyncio
            from config import settings
            from services.video.reference_media import _audio_stream, _positive_float, _probe
            media_root = Path(settings.MEDIA_PATH).resolve()
            candidate = (media_root / Path(reference.audio_url.removeprefix("/media/")).as_posix()).resolve()
            if media_root in candidate.parents and candidate.is_file():
                if (
                    capabilities.reference_audio_max_size_mb is not None
                    and candidate.stat().st_size > capabilities.reference_audio_max_size_mb * 1024 * 1024
                ):
                    raise HTTPException(
                        400,
                        detail=localized_message('单段参考音频不能超过 {p1}MB', p1=f'{capabilities.reference_audio_max_size_mb}'),
                    )
                try:
                    probe = await asyncio.to_thread(_probe, candidate)
                    stream = _audio_stream(probe) or {}
                    probed = _positive_float(probe.get("format", {}).get("duration")) or _positive_float(stream.get("duration"))
                    if probed and probed > 0:
                        reference.duration = round(float(probed), 3)
                        await AudioReference.filter(id=reference.id, duration__isnull=True).update(duration=reference.duration)
                except HTTPException:
                    pass
        if reference.duration is None:
            continue
        duration = float(reference.duration)
        aud_max = capabilities.reference_audio_duration_max
        if duration < capabilities.reference_audio_duration_min or (aud_max is not None and duration > aud_max):
            raise HTTPException(
                400,
                detail=(
                    localized_message('音色“{p1}”时长为 {p3} 秒，当前模型要求单段参考音频为 {p5}-{p7} 秒', p1=f'{reference.nickname}', p3=f'{duration:g}', p5=f'{capabilities.reference_audio_duration_min}', p7=f'{aud_max if aud_max is not None else "∞"}')
                ),
            )
        known_total_duration += duration
    if (
        capabilities.reference_audio_total_duration_max is not None
        and known_total_duration > capabilities.reference_audio_total_duration_max + 0.001
    ):
        raise HTTPException(
            400,
            detail=(
                localized_message('当前镜头参考音频总时长为 {p1} 秒，当前模型最多允许 {p3} 秒', p1=f'{known_total_duration:g}', p3=f'{capabilities.reference_audio_total_duration_max}')
            ),
        )

    resolved: list[ResolvedVoiceReference] = []
    for reference_id, (kind, names) in grouped.items():
        reference = references[reference_id]
        resolved.append(ResolvedVoiceReference(
            reference_id=reference.id,
            nickname=reference.nickname,
            kind=kind,
            subjects=tuple(names),
            url=await _provider_audio_url(
                reference,
                capabilities,
                team_id=novel.team_id,
                cat_media=cat_media or capabilities.api_protocol == "novelvids",
            ),
            source=reference.source,
            duration=reference.duration,
        ))
    return resolved
