"""视觉风格目录与团队自定义风格管理服务。"""

from __future__ import annotations

from fastapi import HTTPException
from tortoise.transactions import in_transaction

from models.novel import Novel
from models.visual_style import CustomVisualStyle
from services.oss import oss
from prompts.styles import (
    AUTO_STYLE_KEY,
    AUTO_STYLE_LABEL,
    StylePromptSet,
    get_style,
    image_project_style_suffix,
    list_styles as list_builtin_styles,
    video_project_style_suffix,
)
from schemas.visual_style import CustomVisualStyleInput
from utils.messages import localized_message

CUSTOM_STYLE_PREFIX = "custom:"


def normalize_style_team_id(team_id: int | None) -> int:
    return int(team_id) if team_id else 0


def parse_custom_style_id(style_key: str | None) -> int | None:
    if not style_key or not style_key.startswith(CUSTOM_STYLE_PREFIX):
        return None
    raw_id = style_key[len(CUSTOM_STYLE_PREFIX):].strip()
    if not raw_id.isdigit():
        return None
    value = int(raw_id)
    return value if value > 0 else None


def serialize_custom_style(row: CustomVisualStyle) -> dict:
    features = [
        str(oss.resolve_url(str(u).strip()) or "")
        for u in (row.feature_image_urls or [])
        if str(u).strip()
    ][:3]
    features = [u for u in features if u]
    raw_cover = (row.cover_url or "").strip()
    cover = str(oss.resolve_url(raw_cover) or "") if raw_cover else (features[0] if features else "")
    return {
        "key": f"{CUSTOM_STYLE_PREFIX}{row.id}",
        "id": row.id,
        "label": row.name,
        "category": "custom",
        "source": "custom",
        "thumbnail_url": cover,
        "feature_image_urls": features,
        "image_prompt_preview": row.image_prompt,
        "video_prompt_preview": row.video_prompt or row.image_prompt,
    }


def custom_row_to_prompt_set(row: CustomVisualStyle) -> StylePromptSet:
    return StylePromptSet(
        key=f"{CUSTOM_STYLE_PREFIX}{row.id}",
        label=row.name,
        image_prompt=row.image_prompt,
        video_prompt=row.video_prompt or row.image_prompt,
        category="custom",
    )


class VisualStyleService:
    """统一编排内置风格清单与团队可复用自定义风格。"""

    async def list_styles(self, *, team_id: int | None = None) -> list[dict]:
        scoped_team = normalize_style_team_id(team_id)
        custom_rows = await CustomVisualStyle.filter(team_id=scoped_team).order_by("-updated_at", "-id")
        return [
            *list_builtin_styles(),
            *(serialize_custom_style(row) for row in custom_rows),
        ]

    async def list_remake_styles(self, *, team_id: int | None = None) -> list[dict]:
        return [
            {
                "key": AUTO_STYLE_KEY,
                "label": AUTO_STYLE_LABEL,
                "category": "auto",
                "source": "system",
                "thumbnail_url": "",
                "feature_image_urls": [],
                "image_prompt_preview": "",
                "video_prompt_preview": "",
            },
            *(await self.list_styles(team_id=team_id)),
        ]

    async def create_custom_style(
        self,
        payload: CustomVisualStyleInput,
        *,
        team_id: int | None = None,
        created_by: int | None = None,
    ) -> dict:
        scoped_team = normalize_style_team_id(team_id)
        if await CustomVisualStyle.filter(team_id=scoped_team, name=payload.name).exists():
            raise HTTPException(status_code=409, detail=localized_message("同名自定义风格已存在"))
        normalized_features = [str(oss.normalize_media_ref(u) or u) for u in payload.feature_image_urls if u][:3]
        normalized_cover = str(oss.normalize_media_ref(payload.cover_url) or payload.cover_url) if payload.cover_url else (normalized_features[0] if normalized_features else "")
        row = await CustomVisualStyle.create(
            team_id=scoped_team,
            created_by=created_by,
            name=payload.name,
            image_prompt=payload.image_prompt,
            video_prompt=payload.video_prompt,
            cover_url=normalized_cover,
            feature_image_urls=normalized_features,
        )
        return serialize_custom_style(row)

    async def update_custom_style(
        self,
        style_id: int,
        payload: CustomVisualStyleInput,
        *,
        team_id: int | None = None,
    ) -> dict:
        scoped_team = normalize_style_team_id(team_id)
        row = await CustomVisualStyle.get_or_none(id=style_id, team_id=scoped_team)
        if row is None:
            raise HTTPException(status_code=404, detail=localized_message("自定义风格不存在"))
        if (
            payload.name != row.name
            and await CustomVisualStyle.filter(team_id=scoped_team, name=payload.name).exclude(id=row.id).exists()
        ):
            raise HTTPException(status_code=409, detail=localized_message("同名自定义风格已存在"))
        normalized_features = [str(oss.normalize_media_ref(u) or u) for u in payload.feature_image_urls if u][:3]
        normalized_cover = str(oss.normalize_media_ref(payload.cover_url) or payload.cover_url) if payload.cover_url else (normalized_features[0] if normalized_features else "")
        row.name = payload.name
        row.image_prompt = payload.image_prompt
        row.video_prompt = payload.video_prompt
        row.cover_url = normalized_cover
        row.feature_image_urls = normalized_features
        await row.save(
            update_fields=[
                "name",
                "image_prompt",
                "video_prompt",
                "cover_url",
                "feature_image_urls",
                "updated_at",
            ]
        )
        return serialize_custom_style(row)

    async def delete_custom_style(
        self,
        style_id: int,
        *,
        team_id: int | None = None,
    ) -> None:
        scoped_team = normalize_style_team_id(team_id)
        row = await CustomVisualStyle.get_or_none(id=style_id, team_id=scoped_team)
        if row is None:
            raise HTTPException(status_code=404, detail=localized_message("自定义风格不存在"))
        style_key = f"{CUSTOM_STYLE_PREFIX}{row.id}"
        snapshot_prompt = f"{row.name}: {row.image_prompt}"
        async with in_transaction() as connection:
            await Novel.filter(style_key=style_key).using_db(connection).update(
                style_key=None,
                custom_style_prompt=snapshot_prompt,
            )
            await row.delete(using_db=connection)

    async def ensure_accessible_style_key(
        self,
        style_key: str | None,
        *,
        team_id: int | None = None,
    ) -> bool:
        custom_id = parse_custom_style_id(style_key)
        if custom_id is None:
            return False
        scoped_team = normalize_style_team_id(team_id)
        return await CustomVisualStyle.filter(id=custom_id, team_id=scoped_team).exists()

    async def resolve_style(
        self,
        style_key: str | None,
        *,
        team_id: int | None = None,
        language: str = "zh",
    ) -> StylePromptSet | None:
        if not style_key:
            return None
        custom_id = parse_custom_style_id(style_key)
        if custom_id is not None:
            query = CustomVisualStyle.filter(id=custom_id)
            if team_id is not None:
                row = await query.filter(team_id=normalize_style_team_id(team_id)).first()
                if row is not None:
                    return custom_row_to_prompt_set(row)
            row = await query.first()
            return custom_row_to_prompt_set(row) if row is not None else None
        return get_style(style_key, language)

    async def resolve_project_prompt(
        self,
        project: Novel | None,
        *,
        kind: str = "image",
        language: str = "zh",
        with_label: bool = True,
    ) -> str:
        """统一解析项目级生图或生视频风格文本（兼容 custom_style_prompt、内置 key 与 custom:<id>）。"""
        if project is None:
            return ""
        custom_text = (project.custom_style_prompt or "").strip()
        if custom_text:
            return custom_text
        if parse_custom_style_id(project.style_key) is not None:
            resolved = await self.resolve_style(
                project.style_key,
                team_id=getattr(project, "team_id", None),
                language=language,
            )
            if resolved is None:
                return ""
            body = resolved.video_prompt if kind == "video" else resolved.image_prompt
            return f"{resolved.label}: {body}" if with_label else body
        if not with_label:
            builtin = get_style(project.style_key, language)
            if builtin is None:
                return ""
            return builtin.video_prompt if kind == "video" else builtin.image_prompt
        if kind == "video":
            return video_project_style_suffix(project.style_key, project.custom_style_prompt, language)
        return image_project_style_suffix(project.style_key, project.custom_style_prompt, language)


visual_style_service = VisualStyleService()
