"""Read-only conversation grouping & fast batch task/media enrichment; never writes or recalculates billing records."""

from datetime import datetime
from decimal import Decimal
import re
from typing import Any

from tortoise.queryset import QuerySet

from config import settings
from auth.models import BalanceTransaction
from models.ai_task import AiTask
from models.chapter_export import ChapterExport
from models.config import AiModelConfig
from models.creation_agent import AgentMessage
from models.usage_record import ModelUsageRecord
from models.video import Video
from models.video_erasure import VideoErasureTask
from models.drama_dubbing import DramaDubbingTask
from schemas.billing import ModelUsageRecordOut
from utils.enums import AiTaskTypeEnum


QUERY_BATCH_SIZE = 500
TOKEN_FIELDS = (
    'input_tokens',
    'output_tokens',
    'cache_read_tokens',
    'cache_write_tokens',
    'summary_requests',
    'summary_input_tokens',
    'summary_output_tokens',
)


def _fmt_local_dt(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is not None:
        dt = dt.astimezone(settings.tz)
    return dt.strftime('%Y-%m-%d %H:%M:%S')


def _sanitize_local_media_url(raw: Any) -> str | None:
    """Only allow local /media/... or platform-configured public domains (never raw upstream URLs)."""
    if not isinstance(raw, str):
        return None
    url = raw.strip()
    if not url:
        return None
    if url.startswith('/media/'):
        return url
    if url.startswith('media/'):
        return '/' + url
    allowed_prefixes = [
        'http://localhost:',
        'http://127.0.0.1:',
    ]
    oss_base = getattr(settings, 'OSS_PUBLIC_BASE', '').strip().rstrip('/')
    if oss_base:
        allowed_prefixes.append(oss_base)
    if any(url.startswith(prefix) for prefix in allowed_prefixes):
        return url
    return None


def _extract_prompt_preview(billing_type: str, task_type: int, req_params: Any, video_meta: Any) -> str | None:
    if task_type == AiTaskTypeEnum.creation_agent.value or billing_type not in {'image', 'video', 'audio_enhancement'}:
        return None
    candidates: list[Any] = []
    if isinstance(video_meta, dict):
        vreq = video_meta.get('video_request')
        if isinstance(vreq, dict):
            candidates.append(vreq.get('prompt'))
        candidates.append(video_meta.get('prompt'))
    if isinstance(req_params, dict):
        vreq = req_params.get('video_request')
        if isinstance(vreq, dict):
            candidates.append(vreq.get('prompt'))
        for key in ('prompt', 'prompt_text', 'base_traits', 'description'):
            candidates.append(req_params.get(key))
    for item in candidates:
        if isinstance(item, str) and item.strip():
            return item.strip()[:360]
    return None


def _sanitize_error_text(raw: Any) -> str | None:
    if isinstance(raw, dict):
        for key in ('message', 'error_message', 'detail', 'reason', 'error'):
            candidate = raw.get(key)
            if isinstance(candidate, (str, dict)):
                extracted = _sanitize_error_text(candidate)
                if extracted:
                    code = raw.get('code') or raw.get('type')
                    if isinstance(code, str) and code.strip() and code not in extracted:
                        return f"{extracted}（{code.strip()[:80]}）"[:1000]
                    return extracted
        return None
    if not isinstance(raw, str) or not raw.strip():
        return None
    text = raw.strip()
    text = re.sub(r"(?i)(?:https?://|data:[^\s,]*,)[^\s，。；<>\"')）]+", "[地址已隐去]", text)
    text = re.sub(r"(?i)\b(?:bearer\s+|(?:(?:sk|ark|secret)[_-]|nv_|cat-(?:key|sk|secret)[_-]))[\w.=/+-]+", "[已隐去]", text)
    return text.strip()[:1000] or None


class BillingRecordView:
    """Group only the already-filtered visible ledger, before applying pagination."""

    def __init__(self, query: QuerySet[ModelUsageRecord]):
        self.query = query

    async def _groups(self) -> dict[tuple, list[int]]:
        rows = await self.query.order_by('-id').values('id', 'novel_id', 'ai_task_id', 'task_type', 'team_id', 'currency')
        task_ids = list({row['ai_task_id'] for row in rows
                         if row['task_type'] == AiTaskTypeEnum.creation_agent.value and row['ai_task_id']})
        conversations = {}
        for start in range(0, len(task_ids), QUERY_BATCH_SIZE):
            messages = await AgentMessage.filter(role='assistant', task_id__in=task_ids[start:start + QUERY_BATCH_SIZE]).values(
                'task_id', 'conversation_id', 'conversation__novel_id')
            for message in messages:
                conversations[(message['task_id'], message['conversation__novel_id'])] = message['conversation_id']
        groups = {}
        for row in rows:
            conversation = conversations.get((row['ai_task_id'], row['novel_id'])) if row['task_type'] == AiTaskTypeEnum.creation_agent.value else None
            # Currency/team boundaries remain explicit even for inconsistent old data.
            key = ('conversation', conversation, row['novel_id'], row['team_id'], row['currency']) if conversation else ('record', row['id'])
            groups.setdefault(key, []).append(row['id'])
        return groups

    async def _records(self, ids: list[int]) -> list[ModelUsageRecord]:
        records = []
        for start in range(0, len(ids), QUERY_BATCH_SIZE):
            records.extend(await self.query.filter(id__in=ids[start:start + QUERY_BATCH_SIZE]))
        return sorted(records, key=lambda item: item.id, reverse=True)

    @staticmethod
    def _conversation(records: list[ModelUsageRecord], conversation_id: int) -> ModelUsageRecordOut:
        latest = records[0]
        earliest = records[-1]
        row = ModelUsageRecordOut.model_validate(latest)
        usage = {key: sum(int(record.usage.get(key) or 0) for record in records) for key in TOKEN_FIELDS}
        usage['requests'] = sum(int(record.usage.get('requests') or 1) for record in records)
        usage['missing_usage'] = any(record.usage.get('missing_usage') for record in records)
        usage['cache_usage_reported'] = all(record.usage.get('cache_usage_reported') is True for record in records)
        sources = {record.cost_source for record in records}
        statuses = sorted({record.status for record in records})
        is_running = any(st in {1, 2, 6} for st in statuses)
        latest_updated = max(record.updated_at for record in records)
        # No single price/discount/model config can describe a mixed conversation.
        return row.model_copy(update={
            'record_kind': 'agent_conversation', 'conversation_id': conversation_id,
            'record_count': len(records), 'turn_count': len({record.ai_task_id for record in records}),
            'statuses': statuses,
            'cost': float(sum((record.cost for record in records), Decimal('0'))),
            'platform_cost': sum((record.platform_cost for record in records), Decimal('0'))
                if all(record.platform_cost is not None for record in records) else None,
            'local_charge': sum((record.local_charge for record in records), Decimal('0'))
                if all(record.local_charge is not None for record in records) else None,
            'settlement_status': ('review' if any(record.settlement_status == 'review' for record in records) else
                'pending' if any(record.settlement_status == 'pending' for record in records) else
                'settled' if all(record.settlement_status == 'settled' for record in records) else 'legacy'),
            'usage': usage, 'ai_task_id': None, 'model_config_id': None, 'pricing_snapshot': None,
            'model': '、'.join(sorted({record.model for record in records})),
            'model_name': '、'.join(sorted({record.model_name or record.model for record in records})),
            'cost_source': next(iter(sources)) if len(sources) == 1 else 'mixed',
            'duration_seconds': sum(record.duration_seconds for record in records)
                if all(record.duration_seconds is not None for record in records) else None,
            'user_id': latest.user_id if all(record.user_id == latest.user_id for record in records) else None,
            'updated_at': latest_updated,
            'task_display_id': f'conv-{conversation_id}',
            'submitted_at': _fmt_local_dt(earliest.created_at),
            'finished_at': None if is_running else _fmt_local_dt(latest_updated),
            'progress': 55 if is_running else 100,
            'preview_kind': 'conversation',
        })

    @staticmethod
    async def _enrich_items(items: list[ModelUsageRecordOut], raw_map: dict[int, ModelUsageRecord]) -> list[ModelUsageRecordOut]:
        if not items:
            return items

        cfg_ids = list({item.model_config_id for item in items if item.model_config_id})
        task_ids = list({item.ai_task_id for item in items if item.ai_task_id})
        video_ids = list({item.video_id for item in items if item.video_id})
        rec_ids = [item.id for item in items]

        balance_after_map: dict[int, Decimal] = {}
        if rec_ids:
            refunded_ids = set(
                await BalanceTransaction.filter(
                    type='adjust', change_amount__gt=0, usage_record_id__in=rec_ids
                ).values_list('usage_record_id', flat=True)
            )
            for tx in await BalanceTransaction.filter(type='consume', usage_record_id__in=rec_ids).values('usage_record_id', 'balance_after'):
                uid = tx.get('usage_record_id')
                if uid is not None and uid not in refunded_ids and tx.get('balance_after') is not None:
                    balance_after_map[uid] = tx['balance_after']

        cfg_map: dict[int, dict[str, Any]] = {}
        if cfg_ids:
            for row in await AiModelConfig.filter(id__in=cfg_ids).values('id', 'name', 'group_id', 'group_name'):
                cfg_map[row['id']] = row

        task_map: dict[Any, dict[str, Any]] = {}
        if task_ids:
            for row in await AiTask.filter(id__in=task_ids).values(
                'id', 'status', 'progress', 'stage', 'started_at', 'finished_at',
                'created_at', 'request_params', 'response_data', 'error_message',
            ):
                task_map[row['id']] = row

        video_map: dict[int, dict[str, Any]] = {}
        if video_ids:
            for row in await Video.filter(id__in=video_ids).values(
                'id', 'url', 'external_task_id', 'status', 'metadata', 'created_at', 'updated_at',
            ):
                video_map[row['id']] = row

        enhance_task_ids = [
            item.ai_task_id for item in items
            if item.ai_task_id and (item.billing_type == 'media_processing' or item.task_type == 8)
        ]
        export_map: dict[Any, dict[str, Any]] = {}
        if enhance_task_ids:
            for row in await ChapterExport.filter(task_id__in=enhance_task_ids).values(
                'id', 'task_id', 'media_ref', 'source_media_ref',
            ):
                export_map[row['task_id']] = row

        erasure_task_ids = [
            item.ai_task_id for item in items
            if item.ai_task_id and (item.billing_type in {'remove_watermark', 'remove_subtitles'} or item.task_type in {13, 14})
        ]
        erasure_map: dict[Any, dict[str, Any]] = {}
        if erasure_task_ids:
            for row in await VideoErasureTask.filter(ai_task_id__in=erasure_task_ids).values(
                'id', 'ai_task_id', 'progress', 'stage', 'source_media_ref', 'result_media_ref', 'finished_at', 'error_message',
            ):
                erasure_map[row['ai_task_id']] = row

        dubbing_task_ids = [
            item.ai_task_id for item in items
            if item.ai_task_id and (item.billing_type == 'drama_dubbing' or item.task_type == 16)
        ]
        dubbing_map: dict[Any, dict[str, Any]] = {}
        if dubbing_task_ids:
            for row in await DramaDubbingTask.filter(ai_task_id__in=dubbing_task_ids).values(
                'id', 'ai_task_id', 'progress', 'stage', 'source_media_ref', 'result_video_ref', 'result_audio_ref', 'finished_at', 'error_message',
            ):
                dubbing_map[row['ai_task_id']] = row

        enriched: list[ModelUsageRecordOut] = []
        for item in items:
            if item.record_kind == 'agent_conversation':
                bal = balance_after_map.get(item.id)
                enriched.append(item.model_copy(update={'balance_after': bal}) if bal is not None else item)
                continue

            raw_rec = raw_map.get(item.id)
            cfg = cfg_map.get(item.model_config_id) if item.model_config_id else None
            task = task_map.get(item.ai_task_id) if item.ai_task_id else None
            video = video_map.get(item.video_id) if item.video_id else None
            export = export_map.get(item.ai_task_id) if item.ai_task_id else None
            erasure = erasure_map.get(item.ai_task_id) if item.ai_task_id else None
            dubbing = dubbing_map.get(item.ai_task_id) if item.ai_task_id else None

            # Group metadata
            group_id = cfg.get('group_id') if cfg else None
            group_name = (cfg.get('group_name') or '').strip() or None if cfg else None

            # Task ID
            if erasure and erasure.get('id'):
                task_display_id = str(erasure['id'])
            elif dubbing and dubbing.get('id'):
                task_display_id = str(dubbing['id'])
            elif item.ai_task_id:
                task_display_id = str(item.ai_task_id)
            elif item.video_id:
                task_display_id = f'video-{item.video_id}'
            else:
                task_display_id = f'rec-{item.id}'

            # Timestamps & Duration
            start_dt = (
                (task.get('started_at') or task.get('created_at')) if task else None
            ) or (video.get('created_at') if video else None) or (raw_rec.created_at if raw_rec else None)

            is_terminal = item.status in {3, 4, 5}
            end_dt = None
            if is_terminal:
                end_dt = (
                    (task.get('finished_at') if task else None)
                    or (erasure.get('finished_at') if erasure else None)
                    or (dubbing.get('finished_at') if dubbing else None)
                    or (video.get('updated_at') if video and video.get('status') in {3, 4} else None)
                    or (raw_rec.updated_at if raw_rec else None)
                )

            duration_val = item.duration_seconds
            if duration_val is None and start_dt is not None and end_dt is not None:
                try:
                    delta = (end_dt - start_dt).total_seconds()
                    if delta >= 0:
                        duration_val = round(delta, 2)
                except TypeError:
                    pass

            # Progress & Stage
            stage = (erasure.get('stage') if erasure else None) or (dubbing.get('stage') if dubbing else None) or (task.get('stage') if task else None)
            if item.status == 3:
                progress = 100
            elif erasure and erasure.get('progress') is not None:
                progress = max(0, min(100, int(erasure['progress'])))
            elif dubbing and dubbing.get('progress') is not None:
                progress = max(0, min(100, int(dubbing['progress'])))
            elif task and task.get('progress'):
                progress = max(0, min(100, int(task['progress'])))
            elif item.status in {1, 6}:
                progress = 10
            elif item.status == 2:
                progress = 45
            else:
                progress = 0

            # Local Media Preview URLs (strictly local / platform-safe)
            media_urls: list[str] = []
            source_media_url: str | None = None
            resp_data = task.get('response_data') if task and isinstance(task.get('response_data'), dict) else {}
            req_params = task.get('request_params') if task and isinstance(task.get('request_params'), dict) else {}

            if item.billing_type == 'audio_enhancement' or item.task_type == 15:
                vmeta = (video.get('metadata') if video and isinstance(video.get('metadata'), dict) else None) or {}
                for cand in (resp_data.get('result_media_ref'), resp_data.get('url'), video.get('url') if video else None):
                    clean = _sanitize_local_media_url(cand)
                    if clean and clean not in media_urls:
                        media_urls.append(clean)
                source_media_url = _sanitize_local_media_url(
                    resp_data.get('source_media_ref') or req_params.get('source_media_ref') or vmeta.get('raw_video_url')
                )
            elif item.billing_type == 'drama_dubbing' or item.task_type == 16:
                for cand in (
                    dubbing.get('result_video_ref') if dubbing else None,
                    resp_data.get('result_video_ref'),
                    resp_data.get('url'),
                    dubbing.get('result_audio_ref') if dubbing else None,
                ):
                    clean = _sanitize_local_media_url(cand)
                    if clean and clean not in media_urls:
                        media_urls.append(clean)
                source_media_url = _sanitize_local_media_url(
                    (dubbing.get('source_media_ref') if dubbing else None) or resp_data.get('source_media_ref')
                )
            elif item.billing_type == 'video' or item.video_id is not None:
                vmeta = (video.get('metadata') if video and isinstance(video.get('metadata'), dict) else None) or {}
                for cand in (
                    vmeta.get('raw_video_url'),
                    video.get('url') if video else None,
                    resp_data.get('url'),
                    resp_data.get('video_url'),
                ):
                    clean = _sanitize_local_media_url(cand)
                    if clean and clean not in media_urls:
                        media_urls.append(clean)
            elif item.billing_type == 'media_processing' or item.task_type == 8:
                for cand in (export.get('media_ref') if export else None, resp_data.get('media_ref'), resp_data.get('url')):
                    clean = _sanitize_local_media_url(cand)
                    if clean and clean not in media_urls:
                        media_urls.append(clean)
                source_media_url = _sanitize_local_media_url(export.get('source_media_ref') if export else None)
            elif item.billing_type in {'remove_watermark', 'remove_subtitles'} or item.task_type in {13, 14}:
                for cand in (erasure.get('result_media_ref') if erasure else None, resp_data.get('result_media_ref'), resp_data.get('url')):
                    clean = _sanitize_local_media_url(cand)
                    if clean and clean not in media_urls:
                        media_urls.append(clean)
                source_media_url = _sanitize_local_media_url(erasure.get('source_media_ref') if erasure else None)
            elif item.billing_type == 'image' or item.task_type in {2, 3}:
                imgs = resp_data.get('images')
                if isinstance(imgs, list):
                    for cand in imgs:
                        clean = _sanitize_local_media_url(cand)
                        if clean and clean not in media_urls:
                            media_urls.append(clean)
                for key in ('image_url', 'url', 'main_image', 'storyboard_url'):
                    clean = _sanitize_local_media_url(resp_data.get(key))
                    if clean and clean not in media_urls:
                        media_urls.append(clean)
            elif item.billing_type in {'voice_design', 'asr'}:
                for key in ('audio_url', 'media_ref', 'url'):
                    clean = _sanitize_local_media_url(resp_data.get(key))
                    if clean and clean not in media_urls:
                        media_urls.append(clean)

            if media_urls:
                if item.billing_type == 'image':
                    preview_kind = 'image'
                elif item.billing_type in {'voice_design', 'asr'}:
                    preview_kind = 'audio'
                else:
                    preview_kind = 'video'
            elif item.billing_type == 'text':
                preview_kind = 'text'
            else:
                preview_kind = 'none'

            prompt_preview = _extract_prompt_preview(
                item.billing_type,
                item.task_type,
                req_params,
                video.get('metadata') if video else None,
            )
            v_meta = (video.get('metadata') if video and isinstance(video.get('metadata'), dict) else None) or {}
            rec_usage = (raw_rec.usage if raw_rec and isinstance(raw_rec.usage, dict) else None) or {}
            err_msg = _sanitize_error_text(
                (erasure.get('error_message') if erasure else None)
                or (dubbing.get('error_message') if dubbing else None)
                or v_meta.get('error_message')
                or v_meta.get('error')
                or (task.get('error_message') if task else None)
                or rec_usage.get('error_message')
                or rec_usage.get('error')
            )

            enriched.append(
                item.model_copy(
                    update={
                        'task_display_id': task_display_id,
                        'submitted_at': _fmt_local_dt(start_dt),
                        'finished_at': _fmt_local_dt(end_dt),
                        'duration_seconds': duration_val,
                        'progress': progress,
                        'stage': stage,
                        'group_id': group_id,
                        'group_name': group_name,
                        'preview_kind': preview_kind,
                        'media_urls': media_urls,
                        'source_media_url': source_media_url,
                        'prompt_preview': prompt_preview,
                        'error_message': err_msg,
                        'balance_after': balance_after_map.get(item.id),
                    }
                )
            )
        return enriched

    @staticmethod
    def _page(items: list[ModelUsageRecordOut], total: int, params) -> dict:
        return {
            'items': items,
            'pagination': {
                'total': total,
                'page': params.page,
                'page_size': params.page_size,
                'pages': (total + params.page_size - 1) // params.page_size if params.page_size else 0,
            },
        }

    async def list(self, params) -> dict:
        groups = await self._groups()
        start = (params.page - 1) * params.page_size
        visible = list(groups.items())[start:start + params.page_size]
        rows = {row.id: row for row in await self._records([id for _, ids in visible for id in ids])}
        items: list[ModelUsageRecordOut] = []
        for key, ids in visible:
            records = [rows[id] for id in ids if id in rows]
            if not records:
                continue
            items.append(
                self._conversation(records, key[1])
                if key[0] == 'conversation'
                else ModelUsageRecordOut.model_validate(records[0])
            )
        items = await self._enrich_items(items, rows)
        return self._page(items, len(groups), params)

    async def details(self, record_id: int, params) -> dict:
        groups = await self._groups()
        ids = next((ids for ids in groups.values() if record_id in ids), None)
        if ids is None:
            raise LookupError('当前范围内不存在该流水')
        start = (params.page - 1) * params.page_size
        raw_list = await self._records(ids[start:start + params.page_size])
        raw_map = {row.id: row for row in raw_list}
        items = [ModelUsageRecordOut.model_validate(row) for row in raw_list]
        items = await self._enrich_items(items, raw_map)
        return self._page(items, len(ids), params)
