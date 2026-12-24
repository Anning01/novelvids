"""Database evidence for one scenario step: business snapshot and the agent run record."""

import json
from datetime import datetime

from models.ai_task import AiTask
from models.asset import Asset
from models.asset_variant import AssetVariant
from models.chapter import Chapter
from models.creation_agent import AgentMessage, CreationConstraint
from models.novel import Novel
from models.scene import Scene
from test.scenarios.checks import RunEvidence

_SKIP = {'created_at', 'updated_at'}


def _plain(row: dict) -> dict:
    return {key: (value.isoformat() if isinstance(value, datetime) else value)
            for key, value in row.items() if key not in _SKIP}


async def business_snapshot(novel_id: int) -> dict:
    """Every business row of one project, soft-deleted rows included (deleted_at set)."""
    chapters = await Chapter.filter(novel_id=novel_id).values()
    scenes = await Scene.with_deleted().filter(chapter__novel_id=novel_id).values()
    links = {}
    for scene in await Scene.with_deleted().filter(chapter__novel_id=novel_id).prefetch_related('assets'):
        links[scene.id] = sorted(asset.id for asset in scene.assets)
    snapshot = {
        'novel': {row['id']: _plain(row) for row in await Novel.filter(id=novel_id).values()},
        'chapter': {row['id']: _plain(row) for row in chapters},
        'asset': {row['id']: _plain(row) for row in await Asset.with_deleted().filter(novel_id=novel_id).values()},
        'variant': {row['id']: _plain(row) for row in await AssetVariant.with_deleted().filter(asset__novel_id=novel_id).values()},
        'scene': {row['id']: {**_plain(row), 'asset_ids': links.get(row['id'], [])} for row in scenes},
        'constraint': {row['id']: _plain(row) for row in await CreationConstraint.filter(novel_id=novel_id).values(
            'id', 'content', 'scope', 'superseded_by_id')},
    }
    return snapshot


def tool_trace(native_messages: list | None) -> list[dict]:
    """Tool calls in order with their outcome; retry prompts are tool errors fed back to the model."""
    calls: dict[str, dict] = {}
    order: list[dict] = []
    for message in native_messages or []:
        for part in message.get('parts', []):
            kind, call_id = part.get('part_kind'), part.get('tool_call_id')
            if kind == 'tool-call':
                args = part.get('args')
                if isinstance(args, str):
                    try:
                        args = json.loads(args)
                    except ValueError:
                        pass
                entry = {'name': part.get('tool_name'), 'args': args, 'ok': None, 'error': None}
                calls[call_id] = entry
                order.append(entry)
            elif kind in ('tool-return', 'retry-prompt') and part.get('tool_name'):
                entry = calls.get(call_id)
                if entry is None:
                    entry = {'name': part.get('tool_name'), 'args': None, 'ok': None, 'error': None}
                    order.append(entry)
                content = part.get('content')
                if kind == 'retry-prompt':
                    entry['ok'] = False
                    entry['error'] = content if isinstance(content, str) else json.dumps(content, ensure_ascii=False)[:800]
                else:
                    entry['ok'] = True
                    entry['result'] = (content if isinstance(content, str) else json.dumps(content, ensure_ascii=False))[:600]
    return order


async def run_evidence(task: AiTask, *, novel_id: int, started_at: datetime, duration: float, snapshot: dict | None) -> RunEvidence:
    await task.refresh_from_db()
    assistant = await AgentMessage.get_or_none(task_id=task.id, role='assistant')
    created = await AiTask.filter(created_at__gte=started_at).exclude(id=task.id).values('id', 'task_type', 'status', 'request_params')
    created = [{'id': str(row['id']), 'type': row['task_type'], 'status': row['status']} for row in created
               if (row['request_params'] or {}).get('novel_id') == novel_id]
    return RunEvidence(
        status=task.status, error_message=task.error_message,
        reply=(assistant.content if assistant else '') or '',
        tool_calls=tool_trace(assistant.native_messages if assistant else None),
        pending_production=(snapshot or {}).get('pending_production'),
        created_tasks=created, duration_seconds=duration,
        usage=(assistant.usage if assistant else {}) or {})
