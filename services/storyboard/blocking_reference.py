"""Resolve a shot's actual overhead plan to a still image accepted by video providers."""
import asyncio
import hashlib
import logging
from pathlib import Path
import re
import sys
import subprocess
from tempfile import TemporaryDirectory
import xml.etree.ElementTree as ET

from fastapi import HTTPException

from config import settings
from services.media_processing import remote_processing_enabled, run_media_async
from services.remake.remote_media import RemoteMediaError
from utils.messages import localized_message


BLOCKING_ID = "novelvids:blocking-map"
logger = logging.getLogger(__name__)


def has_drawable_plan(params):
    plan = params.get("blocking_map") if isinstance(params, dict) else None
    return isinstance(plan, dict) and bool(plan.get("cameras")) and bool(plan.get("assets"))


def drawable_plan(params):
    """A stored plan only counts when it validates, so stale plans never fail a video."""
    from services.storyboard.blocking_diagram import drawable
    return drawable(params)


def blocking_sources(scene_id: int, metadata) -> tuple[str, ...]:
    imported = metadata.get("imported_media") if isinstance(metadata, dict) else None
    urls = [item['url'] for item in (imported if isinstance(imported, list) else [])
            if isinstance(item, dict) and item.get('role') == 'blocking'
            and isinstance(item.get('url'), str) and item['url']]
    return (*dict.fromkeys(urls), f"/api/scene/{scene_id}/blocking-map.svg")


def _imported_image_path(source: str) -> Path | None:
    if re.fullmatch(r"/media/(?:work-packages|project-imports/[0-9a-f]{32})/[0-9a-f]{64}\.(svg|png|jpe?g|webp)", source):
        return Path(settings.MEDIA_PATH) / source.removeprefix("/media/")
    return None


def blocking_source(scene_id, metadata, params):
    *imported, built_in = blocking_sources(scene_id, metadata)
    for source in imported:
        path = _imported_image_path(source)
        try:
            if path and path.is_file() and path.stat().st_size:
                return source
        except OSError:
            continue
    return built_in if drawable_plan(params) else None


async def resolve_provider_image(scene, sources: tuple[str, ...]) -> str | None:
    """Try imported images before the built-in diagram for this optional reference."""
    candidates = sources if has_drawable_plan(scene.prompt_params) else sources[:-1]
    for source in candidates:
        try:
            return await provider_image(scene, source)
        except HTTPException as error:
            if error.status_code != 422:
                raise
        except (OSError, RemoteMediaError):
            pass
        logger.info('Skipping unavailable blocking image for scene_id=%s', scene.id)
    return None


def standalone_svg(content: bytes) -> bytes:
    # Only self-contained vector art is passed to the platform's image decoder.
    if len(content) > 8_000_000 or b'<!DOCTYPE' in content.upper() or b'<!ENTITY' in content.upper():
        raise ValueError("Invalid SVG document")
    root = ET.fromstring(content)
    elements = {'svg', 'g', 'title', 'desc', 'defs', 'marker', 'clipPath', 'rect', 'circle',
                'ellipse', 'line', 'polyline', 'polygon', 'path', 'text', 'tspan',
                'linearGradient', 'radialGradient', 'stop'}
    for node in root.iter():
        if node.tag.rsplit('}', 1)[-1] not in elements:
            raise ValueError("Unsupported diagram element")
        for key, value in node.attrib.items():
            if key.rsplit('}', 1)[-1] in {'href', 'base'} or key.startswith('on') or re.search(
                r'url\(\s*(?!#[\w.-]+\))|@import|\\', value, re.I
            ):
                raise ValueError("Unsupported diagram attribute")
    return ET.tostring(root, encoding="utf-8")


async def rasterize(vector: Path, image: Path):
    if sys.platform == "darwin" and not remote_processing_enabled():
        await asyncio.to_thread(subprocess.run,
            ["sips", "-s", "format", "png", str(vector), "--out", str(image)],
            check=True, timeout=30, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        await run_media_async(["ffmpeg", "-y", "-i", str(vector), "-frames:v", "1", str(image)],
                              timeout=30, check=True)


async def provider_image(scene, source):
    if source == f"/api/scene/{scene.id}/blocking-map.svg":
        from services.storyboard.blocking_staging import render_scene_svg
        plan = drawable_plan(scene.prompt_params)
        if plan is None:
            raise HTTPException(422, localized_message("空间定位图数据无效，请重新生成空间定位图"))
        try:
            svg = render_scene_svg(scene, plan).encode()
        except (KeyError, TypeError, ValueError) as error:
            raise HTTPException(422, localized_message("空间定位图无法转为视频参考图，请提供 PNG 定位图")) from error
    else:
        path = _imported_image_path(source)
        if path is None:
            raise HTTPException(422, localized_message("空间定位图来源无效"))
        if not path.is_file():
            raise HTTPException(422, localized_message("空间定位图文件不存在"))
        if path.suffix != ".svg":
            import cv2
            try:
                image = await asyncio.to_thread(cv2.imread, str(path), cv2.IMREAD_REDUCED_GRAYSCALE_8)
            except cv2.error:
                image = None
            if image is None or not image.size:
                raise HTTPException(422, localized_message("空间定位图数据无效"))
            return source
        svg = await asyncio.to_thread(path.read_bytes)
    key = hashlib.sha256(svg).hexdigest() + ".png"
    directory = Path(settings.MEDIA_PATH).resolve() / "blocking-maps"
    destination = directory / key
    if not destination.is_file():
        directory.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=directory) as scratch:
            vector, image = Path(scratch) / "map.svg", Path(scratch) / "map.png"
            try:
                vector.write_bytes(standalone_svg(svg))
                await rasterize(vector, image)
                if not image.is_file() or not image.stat().st_size:
                    raise ValueError()
                image.replace(destination)
            except (OSError, ET.ParseError, ValueError, TimeoutError, subprocess.SubprocessError) as error:
                raise HTTPException(422, localized_message("空间定位图无法转为视频参考图，请提供 PNG 定位图")) from error
    return "/media/blocking-maps/" + key
