"""账单聚合：总览、项目成本、项目明细、流水分页（支持多维筛选、图表趋势与分组统计）。"""

from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
import re
from typing import Any
from uuid import UUID

from tortoise.expressions import Q

from config import settings
from models.config import AiModelConfig
from models.novel import Novel
from models.usage_record import ModelUsageRecord
from models.video_erasure import VideoErasureTask
from models.drama_dubbing import DramaDubbingTask
from services.billing.record_view import BillingRecordView
from utils.page import QueryBuilder


_HEX_TASK_RE = re.compile(r'^[0-9a-fA-F-]{4,36}$')


def _dec(value) -> Decimal:
    try:
        return Decimal(str(value))
    except Exception:
        return Decimal("0")


def _money(value: Decimal) -> float:
    return round(float(value), 6)


def _parse_iso_date(raw: Any) -> date | None:
    if isinstance(raw, date) and not isinstance(raw, datetime):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            return date.fromisoformat(raw.strip()[:10])
        except ValueError:
            return None
    return None


def _apply_date_window(
    query,
    *,
    recent_days: int | None = None,
    start_date: date | str | None = None,
    end_date: date | str | None = None,
) -> tuple[Any, list[str]]:
    s_date = _parse_iso_date(start_date)
    e_date = _parse_iso_date(end_date)
    days: list[str] = []

    if s_date or e_date:
        if s_date:
            query = query.filter(
                created_at__gte=datetime.combine(s_date, time.min, settings.tz).astimezone(timezone.utc),
            )
        if e_date:
            next_day = e_date + timedelta(days=1)
            query = query.filter(
                created_at__lt=datetime.combine(next_day, time.min, settings.tz).astimezone(timezone.utc),
            )
        if s_date and e_date and s_date <= e_date and (e_date - s_date).days <= 120:
            span = (e_date - s_date).days + 1
            days = [(s_date + timedelta(days=offset)).isoformat() for offset in range(span)]
        return query, days

    if recent_days is not None and recent_days > 0:
        end_exclusive = datetime.now(settings.tz).date() + timedelta(days=1)
        start_inclusive = end_exclusive - timedelta(days=recent_days)
        query = query.filter(
            created_at__gte=datetime.combine(start_inclusive, time.min, settings.tz).astimezone(timezone.utc),
            created_at__lt=datetime.combine(end_exclusive, time.min, settings.tz).astimezone(timezone.utc),
        )
        if recent_days <= 120:
            days = [(start_inclusive + timedelta(days=offset)).isoformat() for offset in range(recent_days)]

    return query, days


def _clean_str(raw: Any) -> str:
    return raw.strip() if isinstance(raw, str) else ""


async def _apply_dimension_filters(
    query,
    *,
    modality: str | None = None,
    group_name: str | None = None,
    model_filter: str | None = None,
    status_filter: str | None = None,
    keyword: str | None = None,
):
    mod = _clean_str(modality)
    if mod and mod != 'all':
        if mod == 'erasure':
            query = query.filter(billing_type__in=['remove_watermark', 'remove_subtitles'])
        elif mod == 'audio':
            query = query.filter(billing_type__in=['asr', 'voice_design', 'audio_enhancement', 'drama_dubbing'])
        elif mod == 'video_tools':
            query = query.filter(billing_type__in=['media_processing', 'remove_watermark', 'remove_subtitles', 'audio_enhancement', 'drama_dubbing'])
        else:
            query = query.filter(billing_type=mod)

    grp = _clean_str(group_name)
    if grp and grp != 'all':
        if grp == '__ungrouped__':
            grouped_ids = await AiModelConfig.exclude(group_name__isnull=True).exclude(group_name='').values_list('id', flat=True)
            if grouped_ids:
                query = query.filter(Q(model_config_id__isnull=True) | ~Q(model_config_id__in=list(grouped_ids)))
        else:
            matched_cfg_ids = await AiModelConfig.filter(group_name=grp).values_list('id', flat=True)
            query = query.filter(model_config_id__in=list(matched_cfg_ids) or [-1])

    mdl = _clean_str(model_filter)
    if mdl and mdl != 'all':
        query = query.filter(Q(model_name=mdl) | Q(model=mdl))

    st = _clean_str(status_filter)
    if st and st != 'all':
        if st == 'completed':
            query = query.filter(status=3)
        elif st == 'running':
            query = query.filter(status__in=[1, 2, 6])
        elif st == 'failed':
            query = query.filter(status__in=[4, 5])
        elif st == 'pending_settlement':
            query = query.filter(settlement_status__in=['pending', 'review'])

    kw = _clean_str(keyword)
    if kw:
        clean_kw = kw.lstrip('#')
        or_conds = [
            Q(model_name__icontains=kw),
            Q(model__icontains=kw),
        ]
        if clean_kw.startswith('rec-') and clean_kw[4:].isdigit():
            or_conds.append(Q(id=int(clean_kw[4:])))
        elif clean_kw.startswith('video-') and clean_kw[6:].isdigit():
            or_conds.append(Q(video_id=int(clean_kw[6:])))
        elif clean_kw.isdigit():
            or_conds.append(Q(id=int(clean_kw)))
            or_conds.append(Q(video_id=int(clean_kw)))

        cfg_hits = await AiModelConfig.filter(
            Q(group_name__icontains=kw) | Q(name__icontains=kw) | Q(model__icontains=kw)
        ).values_list('id', flat=True)
        if cfg_hits:
            or_conds.append(Q(model_config_id__in=list(cfg_hits)))

        try:
            exact_uuid = UUID(clean_kw)
            or_conds.append(Q(ai_task_id=exact_uuid))
        except ValueError:
            if _HEX_TASK_RE.fullmatch(clean_kw):
                or_conds.append(Q(ai_task_id__icontains=clean_kw.lower()))
                erasure_ai_ids = await VideoErasureTask.filter(
                    id__icontains=clean_kw.lower()
                ).exclude(ai_task_id__isnull=True).values_list('ai_task_id', flat=True)
                if erasure_ai_ids:
                    or_conds.append(Q(ai_task_id__in=list(erasure_ai_ids)))
                dubbing_ai_ids = await DramaDubbingTask.filter(
                    id__icontains=clean_kw.lower()
                ).exclude(ai_task_id__isnull=True).values_list('ai_task_id', flat=True)
                if dubbing_ai_ids:
                    or_conds.append(Q(ai_task_id__in=list(dubbing_ai_ids)))

        query = query.filter(Q(*or_conds, join_type='OR'))

    return query


async def summary(
    novel_id: int | None = None,
    team_id: int | None = None,
    user_id: int | None = None,
    *,
    cost_source: str | None = None,
    recent_days: int | None = None,
    start_date: date | str | None = None,
    end_date: date | str | None = None,
    modality: str | None = None,
    group_name: str | None = None,
    model_filter: str | None = None,
    status_filter: str | None = None,
    keyword: str | None = None,
) -> dict:
    base_query = ModelUsageRecord.all()
    if cost_source is not None:
        base_query = base_query.filter(cost_source=cost_source)
    if novel_id is not None:
        base_query = base_query.filter(novel_id=novel_id)
    if team_id is not None:
        base_query = base_query.filter(team_id=team_id)
    if user_id is not None:
        base_query = base_query.filter(user_id=user_id)

    base_query, days = _apply_date_window(
        base_query,
        recent_days=recent_days,
        start_date=start_date,
        end_date=end_date,
    )

    # Catalog of available groups & models in the current project/time window
    base_facets = await base_query.values("model_config_id", "model", "model_name")
    all_cfg_ids = list({row["model_config_id"] for row in base_facets if row.get("model_config_id")})
    cfg_group_map: dict[int, tuple[int | None, str]] = {}
    if all_cfg_ids:
        for cfg in await AiModelConfig.filter(id__in=all_cfg_ids).values("id", "group_id", "group_name"):
            gname = (cfg.get("group_name") or "").strip()
            if gname:
                cfg_group_map[cfg["id"]] = (cfg.get("group_id"), gname)

    avail_group_counts: Counter[str] = Counter()
    avail_model_counts: Counter[str] = Counter()
    for row in base_facets:
        cid = row.get("model_config_id")
        if cid and cid in cfg_group_map:
            avail_group_counts[cfg_group_map[cid][1]] += 1
        else:
            avail_group_counts["__ungrouped__"] += 1
        m_label = row.get("model_name") or row.get("model") or ""
        if m_label:
            avail_model_counts[m_label] += 1

    query = await _apply_dimension_filters(
        base_query,
        modality=modality,
        group_name=group_name,
        model_filter=model_filter,
        status_filter=status_filter,
        keyword=keyword,
    )

    rows = await query.values(
        "task_type",
        "billing_type",
        "model_config_id",
        "model",
        "model_name",
        "cost",
        "created_at",
        "platform_cost",
        "local_charge",
        "settlement_status",
        "status",
        "duration_seconds",
    )

    total = sum((_dec(row["cost"]) for row in rows), Decimal("0"))
    by_billing: dict[str, Decimal] = defaultdict(lambda: Decimal("0"))
    billing_counts: Counter[str] = Counter()
    by_task: dict[int, Decimal] = defaultdict(lambda: Decimal("0"))
    by_model: dict[str, Decimal] = defaultdict(lambda: Decimal("0"))
    model_records: Counter[str] = Counter()
    model_btype: dict[str, str] = {}
    model_gname: dict[str, str] = {}
    by_group_cost: dict[str, Decimal] = defaultdict(lambda: Decimal("0"))
    by_group_counts: Counter[str] = Counter()
    by_group_id: dict[str, int | None] = {}

    daily_cost: dict[str, Decimal] = defaultdict(lambda: Decimal("0"))
    daily_count: Counter[str] = Counter()
    daily_mod: dict[str, dict[str, Decimal]] = defaultdict(lambda: defaultdict(lambda: Decimal("0")))

    completed_count = 0
    running_count = 0
    failed_count = 0
    durations: list[float] = []

    for row in rows:
        cost = _dec(row["cost"])
        btype = row["billing_type"] or "text"
        by_billing[btype] += cost
        billing_counts[btype] += 1
        by_task[row["task_type"]] += cost

        model = row["model_name"] or row["model"] or "未知模型"
        by_model[model] += cost
        model_records[model] += 1
        model_btype.setdefault(model, btype)

        cid = row.get("model_config_id")
        if cid and cid in cfg_group_map:
            gid, gname = cfg_group_map[cid]
            gkey = gname
            by_group_id.setdefault(gkey, gid)
            model_gname.setdefault(model, gname)
        else:
            gkey = "自有 / 未分组模型"
            by_group_id.setdefault(gkey, None)
        by_group_cost[gkey] += cost
        by_group_counts[gkey] += 1

        st = row.get("status")
        if st == 3:
            completed_count += 1
        elif st in {1, 2, 6}:
            running_count += 1
        elif st in {4, 5}:
            failed_count += 1

        dur = row.get("duration_seconds")
        if isinstance(dur, (int, float)) and dur >= 0:
            durations.append(float(dur))

        created_at = row["created_at"]
        if created_at.tzinfo is not None:
            created_at = created_at.astimezone(settings.tz)
        day_key = created_at.date().isoformat()
        daily_cost[day_key] += cost
        daily_count[day_key] += 1
        if btype == "video":
            daily_mod[day_key]["video"] += cost
        elif btype == "image":
            daily_mod[day_key]["image"] += cost
        elif btype == "text":
            daily_mod[day_key]["text"] += cost
        else:
            daily_mod[day_key]["other"] += cost

    trend_days = days or sorted(daily_cost.keys())
    avg_dur = round(sum(durations) / len(durations), 2) if durations else None

    available_groups_out = [
        {"group_key": gname, "group_name": "自有 / 未分组模型" if gname == "__ungrouped__" else gname, "count": cnt}
        for gname, cnt in avail_group_counts.most_common()
    ]
    available_models_out = [m for m, _ in avail_model_counts.most_common(80)]

    return {
        "total_cost": _money(total),
        "total_records": len(rows),
        "platform_cost": _money(sum((_dec(row["platform_cost"]) for row in rows), Decimal("0"))),
        "local_charge": _money(sum((_dec(row["local_charge"]) for row in rows), Decimal("0"))),
        "pending_records": sum(row["settlement_status"] in {"pending", "review"} for row in rows),
        "completed_records": completed_count,
        "running_records": running_count,
        "failed_records": failed_count,
        "avg_duration_seconds": avg_dur,
        "by_billing_type": [
            {"billing_type": key, "cost": _money(value), "record_count": billing_counts[key]}
            for key, value in sorted(by_billing.items())
        ],
        "by_task_type": [
            {"task_type": key, "cost": _money(value)}
            for key, value in sorted(by_task.items())
        ],
        "by_model": [
            {
                "model": key,
                "billing_type": model_btype.get(key, "text"),
                "group_name": model_gname.get(key),
                "cost": _money(value),
                "record_count": model_records[key],
            }
            for key, value in sorted(by_model.items(), key=lambda item: (-item[1], -model_records[item[0]]))
        ],
        "by_group": [
            {
                "group_id": by_group_id.get(gkey),
                "group_name": gkey,
                "cost": _money(val),
                "record_count": by_group_counts[gkey],
            }
            for gkey, val in sorted(by_group_cost.items(), key=lambda item: (-item[1], -by_group_counts[item[0]]))
        ],
        "daily_trend": [
            {
                "date": day,
                "cost": _money(daily_cost[day]),
                "count": daily_count[day],
                "video_cost": _money(daily_mod[day]["video"]),
                "image_cost": _money(daily_mod[day]["image"]),
                "text_cost": _money(daily_mod[day]["text"]),
                "other_cost": _money(daily_mod[day]["other"]),
            }
            for day in trend_days
        ],
        "available_groups": available_groups_out,
        "available_models": available_models_out,
    }


async def _project_usage_totals(
    team_id: int | None = None,
    user_id: int | None = None,
    project_ids: list[int] | None = None,
) -> dict[int, dict]:
    if project_ids == []:
        return {}
    query = ModelUsageRecord.exclude(novel_id=0)
    if team_id is not None:
        query = query.filter(team_id=team_id)
    if user_id is not None:
        query = query.filter(user_id=user_id)
    if project_ids is not None:
        query = query.filter(novel_id__in=project_ids)
    rows = await query.values("novel_id", "cost", "settlement_status")
    agg: dict[int, dict] = defaultdict(
        lambda: {"total_cost": Decimal("0"), "record_count": 0, "pending_records": 0}
    )
    for row in rows:
        novel_id = row["novel_id"]
        agg[novel_id]["total_cost"] += _dec(row["cost"])
        agg[novel_id]["record_count"] += 1
        agg[novel_id]["pending_records"] += int(row["settlement_status"] in {"pending", "review"})
    return agg


async def recorded_project_costs(project_ids: list[int], team_id: int | None, user_id: int | None) -> dict[int, dict]:
    totals = await _project_usage_totals(team_id, user_id, project_ids)
    return {project_id: {**value, "total_cost": _money(value["total_cost"])} for project_id, value in totals.items()}


async def project_costs(
    page: int,
    page_size: int,
    team_id: int | None = None,
    user_id: int | None = None,
) -> dict:
    agg = await _project_usage_totals(team_id, user_id)
    novel_ids = list(agg.keys())
    novels = (
        dict(await Novel.filter(id__in=novel_ids).values_list("id", "name"))
        if novel_ids
        else {}
    )
    items = [
        {
            "novel_id": novel_id,
            "novel_name": novels.get(novel_id, "（已删除项目）"),
            "total_cost": _money(value["total_cost"]),
            "record_count": value["record_count"],
            "pending_records": value["pending_records"],
        }
        for novel_id, value in sorted(
            agg.items(), key=lambda item: -item[1]["total_cost"]
        )
    ]
    total = len(items)
    pages = (total + page_size - 1) // page_size if total else 0
    start = (page - 1) * page_size
    return {
        "items": items[start : start + page_size],
        "pagination": {"total": total, "page": page, "page_size": page_size, "pages": pages},
    }


async def project_detail(
    novel_id: int,
    team_id: int | None = None,
    user_id: int | None = None,
) -> dict:
    novel = await Novel.filter(id=novel_id).only("id", "name").first()
    query = ModelUsageRecord.filter(novel_id=novel_id)
    if team_id is not None:
        query = query.filter(team_id=team_id)
    if user_id is not None:
        query = query.filter(user_id=user_id)
    rows = await query.values("task_type", "cost")
    total = sum((_dec(row["cost"]) for row in rows), Decimal("0"))
    by_task: dict[int, Decimal] = defaultdict(lambda: Decimal("0"))
    for row in rows:
        by_task[row["task_type"]] += _dec(row["cost"])
    return {
        "novel_id": novel_id,
        "novel_name": novel.name if novel else "（已删除项目）",
        "total_cost": _money(total),
        "record_count": len(rows),
        "by_task_type": [
            {"task_type": key, "cost": _money(value)}
            for key, value in sorted(by_task.items())
        ],
    }


async def list_records(
    params,
    team_id: int | None = None,
    user_id: int | None = None,
    record_id: int | None = None,
) -> dict:
    query = ModelUsageRecord.all()
    if team_id is not None:
        query = query.filter(team_id=team_id)
    if user_id is not None:
        query = query.filter(user_id=user_id)

    raw_filters = dict(params.filters or {})
    recent_days_raw = raw_filters.pop("recent_days", None)
    recent_days = int(recent_days_raw) if str(recent_days_raw or "").isdigit() else None
    start_date = raw_filters.pop("start_date", None)
    end_date = raw_filters.pop("end_date", None)
    modality = raw_filters.pop("modality", None)
    group_name = raw_filters.pop("group_name", None)
    model_filter = raw_filters.pop("model_filter", None)
    status_filter = raw_filters.pop("status_filter", None)
    keyword = _clean_str(raw_filters.pop("keyword", None)) or _clean_str(params.search)

    query, _ = _apply_date_window(
        query,
        recent_days=recent_days,
        start_date=start_date,
        end_date=end_date,
    )
    query = await _apply_dimension_filters(
        query,
        modality=modality,
        group_name=group_name,
        model_filter=model_filter,
        status_filter=status_filter,
        keyword=keyword,
    )
    query = await QueryBuilder.apply_filters(query, ModelUsageRecord, raw_filters)
    view = BillingRecordView(query)
    return await view.details(record_id, params) if record_id is not None else await view.list(params)


async def export_records_csv(
    params,
    team_id: int | None = None,
    user_id: int | None = None,
):
    """Stream user-facing filtered cost & task records as UTF-8 BOM CSV."""
    import csv
    import io
    from utils.enums import AiTaskTypeEnum, TaskStatusEnum

    def _csv_line(cols: list[Any]) -> str:
        buf = io.StringIO()
        csv.writer(buf).writerow(cols)
        return buf.getvalue()

    headers = [
        "任务ID",
        "提交时间",
        "完成时间",
        "耗时(秒)",
        "项目",
        "模型类型",
        "任务类型",
        "模型名称",
        "渠道分组",
        "计费用量",
        "状态",
        "进度(%)",
        "扣费来源",
        "计费金额(元)",
        "扣后余额(元)",
    ]
    yield "\ufeff" + _csv_line(headers)

    btype_map = {
        "text": "文本",
        "image": "生图",
        "video": "视频",
        "media_processing": "画质增强",
        "asr": "语音识别",
        "voice_design": "音色设计",
        "remove_watermark": "AI去水印",
        "remove_subtitles": "AI去字幕",
    }
    source_map = {
        "balance": "团队余额",
        "platform_key": "平台余额",
        "team_key": "自有Key",
        "mixed": "混合来源",
    }

    novel_cache: dict[int, str] = {0: "平台 API 调用"}
    page_num = 1
    batch_size = 200
    while True:
        page_params = params.model_copy(update={"page": page_num, "page_size": batch_size})
        res = await list_records(page_params, team_id=team_id, user_id=user_id)
        items = res.get("items") or []
        if not items:
            break
        missing_novels = [it.novel_id for it in items if it.novel_id not in novel_cache]
        if missing_novels:
            for nv in await Novel.filter(id__in=list(set(missing_novels))).values("id", "name"):
                novel_cache[nv["id"]] = nv["name"]

        for it in items:
            proj = novel_cache.get(it.novel_id, f"项目 #{it.novel_id}")
            btype = btype_map.get(it.billing_type, it.billing_type)
            ttype = (
                "创作助手(会话)"
                if it.record_kind == "agent_conversation"
                else (AiTaskTypeEnum(it.task_type).nickname if it.task_type in AiTaskTypeEnum.values() else f"任务 {it.task_type}")
            )
            st_label = TaskStatusEnum(it.status).nickname if it.status in TaskStatusEnum.values() else str(it.status)
            u = it.usage or {}
            if it.billing_type == "text":
                usage_str = f"输入 {u.get('input_tokens', 0)} / 输出 {u.get('output_tokens', 0)} token"
            elif it.billing_type == "image":
                usage_str = f"{u.get('image_count', 1)} 张 {u.get('clarity') or ''}".strip()
            elif it.billing_type in {"video", "media_processing", "remove_watermark", "remove_subtitles", "voice_design"}:
                usage_str = f"{u.get('seconds', 0)}s {u.get('resolution') or ''}".strip()
            elif it.billing_type == "asr":
                usage_str = f"{u.get('duration_seconds', it.duration_seconds or 0)}s"
            else:
                usage_str = ""

            bal_str = f"{Decimal(str(it.balance_after)):.4f}" if it.balance_after is not None else ""
            yield _csv_line([
                it.task_display_id or it.ai_task_id or f"rec-{it.id}",
                it.submitted_at or str(it.created_at),
                it.finished_at or "",
                it.duration_seconds if it.duration_seconds is not None else "",
                proj,
                btype,
                ttype,
                it.model_name or it.model,
                it.group_name or "自有 / 未分组",
                usage_str,
                st_label,
                it.progress,
                source_map.get(it.cost_source, it.cost_source),
                f"{Decimal(str(it.cost)):.6f}",
                bal_str,
            ])

        if page_num >= (res.get("pagination", {}).get("pages") or 1):
            break
        page_num += 1
