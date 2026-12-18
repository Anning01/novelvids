"""Structured, human-readable diagnostics for reference image limit errors."""

from __future__ import annotations

import base64
import binascii
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from config import settings
from utils.enums import AssetTypeEnum


_SIZE_LIMIT_RE = re.compile(
    r"(?:不能超过|不得超过|超过|exceeds?|max(?:imum)?(?:\s+size)?(?:\s+of)?)\s*(\d+(?:\.\d+)?)\s*(MB|M)\b",
    re.IGNORECASE,
)
_COUNT_RANGE_RE = re.compile(r"参考图需为\s*(\d+)\s*[至到\-~]\s*(\d+)\s*张")


@dataclass(frozen=True)
class ReferenceImageDescriptor:
    category: str
    name: str
    source: str

    @property
    def display_label(self) -> str:
        name = self.name.strip()
        if name:
            return f"{self.category}「{name}」"
        return self.category


def asset_category_label(asset_type: int | None) -> str:
    if asset_type == AssetTypeEnum.person.value:
        return "出镜角色"
    if asset_type == AssetTypeEnum.scene.value:
        return "场景"
    if asset_type == AssetTypeEnum.item.value:
        return "道具"
    return "分镜资产"


def measure_reference_image_bytes(source: str) -> int | None:
    if not isinstance(source, str) or not source.strip():
        return None
    raw = source.strip()
    if raw.startswith("/media/"):
        media_root = Path(settings.MEDIA_PATH).resolve()
        candidate = (media_root / raw.removeprefix("/media/")).resolve()
        if media_root in candidate.parents and candidate.is_file():
            return candidate.stat().st_size
        return None
    if raw.startswith("data:image/"):
        header, sep, encoded = raw.partition(",")
        if not sep or ";base64" not in header.lower():
            return None
        try:
            return len(base64.b64decode(encoded, validate=False))
        except (ValueError, binascii.Error):
            return None
    return None


def _format_mb(size_bytes: int) -> str:
    return f"{size_bytes / (1024 * 1024):.2f} MB"


def _format_limit_mb(limit_mb: float) -> str:
    return f"{limit_mb:g} MB"


def format_reference_image_error(
    message: str,
    descriptors: Sequence[ReferenceImageDescriptor],
) -> str | None:
    """Turn raw upstream size/count rejections into asset-specific messages."""
    if not message or not descriptors:
        return None

    size_match = _SIZE_LIMIT_RE.search(message)
    if size_match and ("参考图" in message or "image" in message.lower()):
        limit_mb = float(size_match.group(1))
        limit_bytes = int(limit_mb * 1024 * 1024)
        oversized: list[tuple[ReferenceImageDescriptor, int]] = []
        for item in descriptors:
            size = measure_reference_image_bytes(item.source)
            if size is not None and size > limit_bytes:
                oversized.append((item, size))
        if oversized:
            oversized.sort(key=lambda pair: pair[1], reverse=True)
            details = "；".join(
                f"{item.display_label} 当前 {_format_mb(size)}（超出 {_format_mb(size - limit_bytes)}）"
                for item, size in oversized
            )
            return f"以下参考图超过单张 {_format_limit_mb(limit_mb)} 上限：{details}。请压缩或替换该图片后重试。"

    count_match = _COUNT_RANGE_RE.search(message)
    if count_match:
        max_count = int(count_match.group(2))
        total = len(descriptors)
        if total > max_count:
            extra = total - max_count
            preview = "、".join(item.display_label for item in descriptors[:6])
            suffix = " 等" if total > 6 else ""
            return (
                f"当前携带 {total} 张参考图，超出所选生图模型单次 {max_count} 张上限（多出 {extra} 张）："
                f"{preview}{suffix}。请减少关联资产或切换支持更多参考图的生图模型后重试。"
            )

    return None
