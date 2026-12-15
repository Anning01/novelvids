"""Freeze only the selected, installed official prompt skill; never execute its files."""

import json
from pathlib import Path

from config import settings
from models.novel import Novel
from prompts.skill_pack import ROOT, read_skill

RUNTIME_OPTIMIZERS_ROOT = ROOT / 'video-optimizers'


def _match_profile(registry: dict, candidate: str | None) -> dict | None:
    token = (candidate or '').strip().casefold()
    if not token:
        return None
    for key, item in registry.items():
        aliases = {key.casefold(), *(alias.casefold() for alias in item.get('aliases', ())) }
        if token in aliases:
            return item
    # Match model IDs such as "happywan-2.6-i2v-pro" by explicit prefix/substring alias
    for key, item in registry.items():
        if any(len(alias) >= 6 and alias.casefold() in token for alias in (key, *item.get('aliases', ()))):
            return item
    return None


def _read_package_files(package: Path) -> dict[str, str]:
    files = {}
    for path in sorted(package.rglob('*')):
        if path.is_file() and path.suffix in {'.md', '.txt', '.json'} and path.resolve().is_relative_to(package):
            # as_posix() 不能省：消费方（提示词契约、技能文件清单）一律用正斜杠做 key，
            # Windows 上的反斜杠会让这些文件查不到（Linux 上二者等价）。
            files[path.relative_to(package).as_posix()] = path.read_text(encoding='utf-8')
    return files


def snapshot_optimizer(
    model_type: str | None,
    root: Path,
    model_name: str | None = None,
    fallback_root: Path | None = None,
) -> dict:
    registry = json.loads(read_skill('video_prompt_models'))
    profile = _match_profile(registry, model_name) or _match_profile(registry, model_type)
    if profile is None:
        return {'mode': 'generic', 'model_type': model_type}
    name = profile['skill']
    package = (root / name).resolve()
    entry = package / 'SKILL.md'
    if not entry.is_file() and fallback_root is not None:
        alt_package = (fallback_root / name).resolve()
        if (alt_package / 'SKILL.md').is_file():
            package = alt_package
            entry = package / 'SKILL.md'
    if not entry.is_file():
        return {'mode': 'missing', 'model_type': model_type, 'skill': name}
    return {'mode': 'optimize', 'model_type': model_type, 'skill': name, 'files': _read_package_files(package)}


def _default_fallback_root() -> Path | None:
    configured = str(settings.CREATION_AGENT_OPTIONAL_SKILLS_PATH or '').strip()
    return RUNTIME_OPTIMIZERS_ROOT if configured in {'', '.agents/skills', './.agents/skills'} else None


def optimizer_for_config(config) -> dict:
    return snapshot_optimizer(
        getattr(config, 'video_model_type', None),
        Path(settings.CREATION_AGENT_OPTIONAL_SKILLS_PATH),
        getattr(config, 'model', None) or getattr(config, 'name', None),
        _default_fallback_root(),
    )


def optimizer_skill_for_config(config) -> str | None:
    resolved = optimizer_for_config(config)
    return resolved.get('skill') if resolved.get('mode') == 'optimize' else None


async def project_optimizer(novel_id: int, team_id: int | None = None) -> dict:
    novel = await Novel.get(id=novel_id)
    if not novel.video_model_config_id:
        return {'mode': 'generic', 'model_type': None}
    from controllers.config import ai_model_config_controller
    config = await ai_model_config_controller.get_active(4, novel.video_model_config_id, team_id=team_id)
    return optimizer_for_config(config)


def optimizer_instructions(optimizer: dict) -> str:
    if optimizer.get('mode') != 'optimize':
        return ''
    from prompts.video_optimizer import render_optimizer_instructions
    return render_optimizer_instructions(optimizer['skill'], optimizer['files'])
