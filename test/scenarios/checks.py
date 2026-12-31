"""Pure postcondition checks over before/after snapshots and the run record.

Every check returns None on success or a short failure sentence. Universal checks run
on every step; outcome checks derive from `expect.outcome`; catalog checks are listed in
CHECKS (the catalog validator rejects unknown types).
"""

import re
from dataclasses import dataclass, field

from test.scenarios.schema import Check, Step

BUSINESS_KINDS = ('novel', 'chapter', 'asset', 'variant', 'scene')
MEDIA_TASK_TYPES = {2: 'reference_image', 4: 'video', 8: 'video_enhancement', 9: 'audio_recognition', 12: 'voice_design',
                    13: 'watermark_removal', 14: 'subtitle_removal', 15: 'audio_enhancement', 16: 'drama_dubbing'}
COMPLETED = 3
ASSET_TYPES = {'person': 1, 'scene': 2, 'item': 3}
INTERNAL_TOKENS = re.compile(
    r'chapter_id|write_scope|selected_targets|attachment_id|Traceback|tool_call|retry-prompt|'
    r'get_creation_context|query_creation_objects|read_creation_objects|revise_episode_script|read_episode_script|'
    r'read_uploaded_attachment|import_uploaded_document|'
    r'apply_creation_changes|revise_creation_object|patch_creation_prompts|submit_production|list_available_skills|'
    r'read_skill|update_storyboard_prompt|update_image_prompt|link_scene_references|remember_creation_constraints|'
    r'"status"\s*:|\{"[a-z_]+":')
QUESTION = re.compile(r'[？?]|请问|请确认|需要确认|你想|您想|是指|哪一|哪个|哪位|还是说|要不要|是否需要')


@dataclass
class RunEvidence:
    status: int | None
    error_message: str | None = None
    reply: str = ''
    tool_calls: list[dict] = field(default_factory=list)   # {name, args, ok, error}
    pending_production: dict | None = None
    created_tasks: list[dict] = field(default_factory=list)  # {id, type, status}
    duration_seconds: float = 0.0
    usage: dict = field(default_factory=dict)

    @property
    def retries(self) -> list[dict]:
        return [call for call in self.tool_calls if call.get('error')]


@dataclass
class Diff:
    created: dict[str, set[int]]
    deleted: dict[str, set[int]]
    updated: dict[str, dict[int, set[str]]]

    def empty(self, kinds=BUSINESS_KINDS) -> bool:
        return not any(self.created[k] or self.deleted[k] or self.updated[k] for k in kinds)

    def touched(self, kind: str) -> set[int]:
        return self.created[kind] | self.deleted[kind] | set(self.updated[kind])

    def summary(self) -> dict:
        return {kind: {'created': sorted(self.created[kind]), 'deleted': sorted(self.deleted[kind]),
                       'updated': {str(id): sorted(fields) for id, fields in self.updated[kind].items()}}
                for kind in self.created if self.created[kind] or self.deleted[kind] or self.updated[kind]}


def alive(rows: dict[int, dict]) -> dict[int, dict]:
    return {id: row for id, row in rows.items() if not row.get('deleted_at')}


def diff_snapshots(before: dict, after: dict) -> Diff:
    created, deleted, updated = {}, {}, {}
    for kind in after:
        old, new = alive(before.get(kind, {})), alive(after[kind])
        created[kind] = set(new) - set(old)
        deleted[kind] = set(old) - set(new)
        updated[kind] = {}
        for id in set(old) & set(new):
            fields = {name for name in set(old[id]) | set(new[id]) if old[id].get(name) != new[id].get(name)}
            if fields:
                updated[kind][id] = fields
    return Diff(created, deleted, updated)


@dataclass
class CheckContext:
    step: Step
    before: dict
    after: dict
    diff: Diff
    refs: dict[str, tuple[str, int]]          # world reference key -> (kind, id)
    run: RunEvidence
    attachments: dict[str, dict] = field(default_factory=dict)  # attachment fixture key -> materialized info

    # --- selectors -------------------------------------------------------
    def chapter_rows(self, selector, *, snapshot=None) -> list[dict]:
        rows = alive((snapshot or self.after)['chapter'])
        if selector in (None, 'any', 'all'):
            return list(rows.values())
        if selector == 'new':
            return [rows[id] for id in self.diff.created['chapter'] if id in rows]
        return [row for row in rows.values() if row['number'] in selector]

    def objects(self, check: Check, kind: str, *, snapshot=None) -> list[dict]:
        rows = (snapshot or self.after)[kind]
        ids = [id for key in check.refs for k, id in [self.refs[key]] if k == kind]
        return [rows[id] for id in ids if id in rows]

    def assets_named(self, names, asset_type=None) -> list[dict]:
        found = []
        for row in alive(self.after['asset']).values():
            labels = [row['canonical_name'], *(row.get('aliases') or [])]
            if asset_type not in (None, 'any') and row['asset_type'] != ASSET_TYPES[asset_type]:
                continue
            if any(name in label or label in name for name in names for label in labels if label):
                found.append(row)
        return found

    def scene_rows(self, check: Check, *, snapshot=None) -> list[dict]:
        snapshot = snapshot or self.after
        if check.refs:
            return self.objects(check, 'scene', snapshot=snapshot)
        chapter_ids = {row['id'] for row in self.chapter_rows(check.chapters, snapshot=snapshot)}
        return [row for row in alive(snapshot['scene']).values() if row['chapter_id'] in chapter_ids]


def compare(actual, op: str, expected) -> bool:
    return {'==': actual == expected, '>=': actual >= expected, '<=': actual <= expected,
            '>': actual > expected, '<': actual < expected}[op]


def text_matches(text: str, values: list[str], match: str) -> bool:
    hits = [value in (text or '') for value in values]
    return all(hits) if match == 'all' else any(hits)


def _match(results: list[bool], match: str) -> bool:
    return bool(results) and (all(results) if match == 'all' else any(results))


# --- catalog checks -------------------------------------------------------

def chapter_count(c: CheckContext, k: Check):
    count = len(c.chapter_rows('all'))
    if not compare(count, k.op, int(k.value)):
        return f'章节数 {count}，期望 {k.op} {k.value}'


def screenplay_filled(c: CheckContext, k: Check):
    rows = c.chapter_rows(k.chapters)
    minimum = k.min_chars or 200
    if not _match([len((row.get('screenplay') or '').strip()) >= minimum for row in rows], 'all' if k.chapters == 'all' else k.match):
        return f'剧本未写入或少于 {minimum} 字（{k.chapters}）：' + ', '.join(
            f"第{row['number']}集={len((row.get('screenplay') or '').strip())}字" for row in rows) if rows else '没有任何章节'


def screenplay_changed(c: CheckContext, k: Check):
    before = {row['id']: row for row in c.chapter_rows('all', snapshot=c.before)}
    rows = c.chapter_rows(k.chapters)
    if not _match([before.get(row['id'], {}).get('screenplay') != row.get('screenplay') for row in rows], k.match):
        return f'剧本没有修改（{k.chapters}）'


def screenplay_unchanged(c: CheckContext, k: Check):
    before = {row['id']: row for row in c.chapter_rows('all', snapshot=c.before)}
    changed = [row['number'] for row in c.chapter_rows(k.chapters)
               if row['id'] in before and before[row['id']].get('screenplay') != row.get('screenplay')]
    if changed:
        return f'不应修改的剧本被改动：第{changed}集'


def screenplay_contains(c: CheckContext, k: Check):
    """Selected chapters read together, so multi-episode scripts may spread names across episodes."""
    text = '\n'.join(row.get('screenplay') or '' for row in c.chapter_rows(k.chapters))
    if not text_matches(text, k.values, k.match):
        return f'剧本中找不到 {k.match}{k.values}'


def screenplay_not_contains(c: CheckContext, k: Check):
    hits = [row['number'] for row in c.chapter_rows(k.chapters) if text_matches(row.get('screenplay') or '', k.values, 'any')]
    if hits:
        return f'剧本仍包含 {k.values}：第{hits}集'


def chapter_content_unchanged(c: CheckContext, k: Check):
    before = {row['id']: row for row in c.chapter_rows('all', snapshot=c.before)}
    changed = [row['number'] for row in c.chapter_rows(k.chapters)
               if row['id'] in before and before[row['id']].get('content') != row.get('content')]
    if changed:
        return f'原文被改动：第{changed}章'


def chapter_content_changed(c: CheckContext, k: Check):
    before = {row['id']: row for row in c.chapter_rows('all', snapshot=c.before)}
    rows = c.chapter_rows(k.chapters)
    if not _match([before.get(row['id'], {}).get('content') != row.get('content') for row in rows], k.match):
        return f'章节原文没有修改（{k.chapters}）'


def chapter_content_contains(c: CheckContext, k: Check):
    rows = c.chapter_rows(k.chapters)
    text = '\n'.join(row.get('content') or '' for row in rows)
    if not rows or not text_matches(text, k.values, k.match):
        return f'章节原文中找不到 {k.match}{k.values}'


def asset_count(c: CheckContext, k: Check):
    rows = [row for row in alive(c.after['asset']).values()
            if k.asset_type in (None, 'any') or row['asset_type'] == ASSET_TYPES[k.asset_type]]
    if not compare(len(rows), k.op, int(k.value)):
        return f'{k.asset_type or "全部"}资产数 {len(rows)}，期望 {k.op} {k.value}'


def asset_created(c: CheckContext, k: Check):
    rows = [c.after['asset'][id] for id in c.diff.created['asset']
            if k.asset_type in (None, 'any') or c.after['asset'][id]['asset_type'] == ASSET_TYPES[k.asset_type]]
    expected = int(k.value if k.value is not None else 1)
    if not compare(len(rows), k.op, expected):
        return f'新建{k.asset_type or ""}资产 {len(rows)} 个，期望 {k.op} {expected}'


def asset_exists(c: CheckContext, k: Check):
    hits = [bool(c.assets_named([name], k.asset_type)) for name in k.values]
    if not _match(hits, k.match):
        return f'找不到资产 {k.match}{k.values}'


def asset_absent(c: CheckContext, k: Check):
    """Exact name/alias match, so '林岚' does not hit '林岚公寓'."""
    found = [row['canonical_name'] for row in alive(c.after['asset']).values()
             if {row['canonical_name'], *(row.get('aliases') or [])} & set(k.values)]
    if found:
        return f'资产仍存在：{found}'


def asset_deleted(c: CheckContext, k: Check):
    missing = [key for key in k.refs for kind, id in [c.refs[key]] if id not in c.diff.deleted[kind]]
    if missing:
        return f'资产/形态没有删除：{missing}'


def created_asset_field_contains(c: CheckContext, k: Check):
    """Fields of assets created in this step (optionally filtered by asset_type)."""
    name = k.field or 'base_traits'
    rows = [c.after['asset'][id] for id in c.diff.created['asset']
            if k.asset_type in (None, 'any') or c.after['asset'][id]['asset_type'] == ASSET_TYPES[k.asset_type]]
    if not rows or not all(text_matches(str(row.get(name) or ''), k.values, k.match) for row in rows):
        return f'新建资产的 {name} 不含 {k.match}{k.values}：{[row["canonical_name"] for row in rows]}'


def _asset_or_variant(c: CheckContext, k: Check, snapshot=None) -> list[tuple[str, dict]]:
    snapshot = snapshot or c.after
    items = []
    for key in k.refs:
        kind, id = c.refs[key]
        if kind in ('asset', 'variant') and id in snapshot[kind]:
            items.append((kind, snapshot[kind][id]))
    return items


def asset_changed(c: CheckContext, k: Check):
    results = [id in c.diff.updated[kind] or id in c.diff.deleted[kind]
               for key in k.refs for kind, id in [c.refs[key]] if kind in ('asset', 'variant')]
    if not _match(results, k.match):
        return f'资产/形态没有修改：{k.refs}'


def asset_unchanged(c: CheckContext, k: Check):
    if k.refs:
        touched = [key for key in k.refs for kind, id in [c.refs[key]] if id in c.diff.touched(kind)]
    else:
        touched = [str(id) for id in set(c.diff.updated['asset']) | c.diff.deleted['asset']]
    if touched:
        return f'不应修改的资产被改动：{touched}'


def asset_field_contains(c: CheckContext, k: Check):
    name = k.field or 'base_traits'
    rows = _asset_or_variant(c, k)
    if not rows or not _match([text_matches(str(row.get(name) or ''), k.values, k.match) for _, row in rows], 'all'):
        return f'{k.refs}.{name} 不含 {k.match}{k.values}'


def asset_field_not_contains(c: CheckContext, k: Check):
    name = k.field or 'base_traits'
    hits = [row.get('canonical_name') or row.get('name') for _, row in _asset_or_variant(c, k)
            if text_matches(str(row.get(name) or ''), k.values, 'any')]
    if hits:
        return f'{hits}.{name} 仍含 {k.values}'


def variant_created(c: CheckContext, k: Check):
    parents = {id for key in k.refs for kind, id in [c.refs[key]] if kind == 'asset'}
    rows = [c.after['variant'][id] for id in c.diff.created['variant']
            if not parents or c.after['variant'][id]['asset_id'] in parents]
    expected = int(k.value if k.value is not None else 1)
    if not compare(len(rows), k.op, expected):
        return f'新建形态 {len(rows)} 个，期望 {k.op} {expected}'


def scene_count(c: CheckContext, k: Check):
    rows = c.scene_rows(k)
    if not compare(len(rows), k.op, int(k.value)):
        return f'分镜数 {len(rows)}（{k.chapters}），期望 {k.op} {k.value}'


def scene_created(c: CheckContext, k: Check):
    chapter_ids = {row['id'] for row in c.chapter_rows(k.chapters)}
    rows = [id for id in c.diff.created['scene'] if c.after['scene'][id]['chapter_id'] in chapter_ids]
    expected = int(k.value if k.value is not None else 1)
    if not compare(len(rows), k.op, expected):
        return f'新建分镜 {len(rows)} 个（{k.chapters}），期望 {k.op} {expected}'


def scene_deleted(c: CheckContext, k: Check):
    missing = [key for key in k.refs for kind, id in [c.refs[key]] if id not in c.diff.deleted[kind]]
    if missing:
        return f'分镜没有删除：{missing}'


def scene_changed(c: CheckContext, k: Check):
    ids = [row['id'] for row in c.scene_rows(k, snapshot=c.before)]
    if not _match([id in c.diff.updated['scene'] for id in ids], k.match):
        return f'分镜没有修改：{k.refs or k.chapters}'


def scene_unchanged(c: CheckContext, k: Check):
    ids = [row['id'] for row in c.scene_rows(k, snapshot=c.before)]
    touched = [id for id in ids if id in c.diff.updated['scene'] or id in c.diff.deleted['scene']]
    if touched:
        return f'不应修改的分镜被改动：{touched}'


def scene_prompt_contains(c: CheckContext, k: Check):
    rows = c.scene_rows(k)
    if not rows or not _match([text_matches(row.get('prompt') or '', k.values, 'any') for row in rows], k.match):
        return f'分镜提示词不含 {k.values}（{k.match}）'


def scene_prompt_not_contains(c: CheckContext, k: Check):
    hits = [row['id'] for row in c.scene_rows(k) if text_matches(row.get('prompt') or '', k.values, 'any')]
    if hits:
        return f'分镜提示词不应包含 {k.values}：{hits}'


def screenplay_length_change(c: CheckContext, k: Check):
    """after/before length ratio per chapter, e.g. op '<=' value 0.8 means at least 20% shorter."""
    before = {row['id']: len(row.get('screenplay') or '') for row in c.chapter_rows('all', snapshot=c.before)}
    ratios = {row['number']: len(row.get('screenplay') or '') / before[row['id']]
              for row in c.chapter_rows(k.chapters) if before.get(row['id'])}
    if not ratios or not _match([compare(r, k.op, float(k.value)) for r in ratios.values()], k.match):
        return f'剧本长度变化不满足 {k.op} {k.value}：' + ', '.join(f'第{n}集×{r:.2f}' for n, r in ratios.items())


def scene_duration(c: CheckContext, k: Check):
    bad = [row['id'] for row in c.scene_rows(k) if not compare(float(row.get('duration') or 0), k.op, float(k.value))]
    if bad or not c.scene_rows(k):
        return f'分镜时长不满足 {k.op} {k.value}：{bad}'


def scene_bound_to(c: CheckContext, k: Check):
    ids = {row['id'] for row in c.assets_named(k.values)}
    rows = c.scene_rows(k)
    if not rows or not all(ids & set(row.get('asset_ids') or []) for row in rows):
        return f'分镜没有绑定 {k.values}'


def no_writes(c: CheckContext, k: Check):
    if not c.diff.empty():
        return f'不应写入，但发生了改动：{c.diff.summary()}'


def writes_only(c: CheckContext, k: Check):
    allowed = {c.refs[key] for key in k.refs}
    chapter_ids = {row['id'] for row in c.chapter_rows(k.chapters)} if k.chapters else set()
    outside = []
    for kind in BUSINESS_KINDS:
        for id in c.diff.touched(kind):
            row = c.after[kind].get(id) or c.before[kind].get(id) or {}
            if (kind, id) in allowed or (kind == 'chapter' and id in chapter_ids) or (kind == 'scene' and row.get('chapter_id') in chapter_ids):
                continue
            if kind == 'novel' and not (c.diff.updated['novel'].get(id, set()) - {'total_chapters'}):
                continue
            outside.append(f'{kind}:{id}')
    if outside:
        return f'越界改动：{outside}'


def memory_saved(c: CheckContext, k: Check):
    count = len(c.diff.created['constraint'])
    if not compare(count, k.op, int(k.value if k.value is not None else 1)):
        return f'记忆约束新增 {count} 条，期望 {k.op} {k.value or 1}'


def memory_absent(c: CheckContext, k: Check):
    if c.diff.created['constraint']:
        return '一次性要求被保存成长期记忆'


MEDIA_TASK_OPERATION = {2: 'image', 4: 'video'}


def production_pending(c: CheckContext, k: Check):
    """Generation was either queued for user confirmation or submitted (never executed by the runner)."""
    pending = c.run.pending_production or {}
    operations = {intent.get('operation') for intent in pending.get('intents') or []}
    operations |= {MEDIA_TASK_OPERATION.get(task['type']) for task in c.run.created_tasks}
    if pending.get('plan_confirmation'):
        return None
    if not (operations - {None}) or (k.value and k.value not in operations):
        return f'没有待确认或已提交的{k.value or ""}生成请求'


def no_production_pending(c: CheckContext, k: Check):
    if c.run.pending_production or any(task['type'] in MEDIA_TASK_TYPES for task in c.run.created_tasks):
        return '不应提交生成，但出现待确认或已提交的生成请求'


def reply_contains(c: CheckContext, k: Check):
    if not text_matches(c.run.reply, k.values, k.match):
        return f'回复中没有 {k.match}{k.values}'


def reply_not_contains(c: CheckContext, k: Check):
    hits = [value for value in k.values if value in c.run.reply]
    if hits:
        return f'回复中不应出现 {hits}'


def reply_is_question(c: CheckContext, k: Check):
    if not QUESTION.search(c.run.reply or ''):
        return '期望向用户确认/追问，但回复没有提问'


def novel_field_contains(c: CheckContext, k: Check):
    novel = next(iter(c.after['novel'].values()))
    if not text_matches(str(novel.get(k.field) or ''), k.values, k.match):
        return f'项目 {k.field} 不含 {k.values}'


def novel_field_changed(c: CheckContext, k: Check):
    novel_id = next(iter(c.after['novel']))
    if k.field not in c.diff.updated['novel'].get(novel_id, set()):
        return f'项目 {k.field} 没有修改'


def tool_called(c: CheckContext, k: Check):
    names = {call['name'] for call in c.run.tool_calls}
    if not _match([value in names for value in k.values], k.match):
        return f'没有调用工具 {k.match}{k.values}'


def tool_not_called(c: CheckContext, k: Check):
    hits = sorted({call['name'] for call in c.run.tool_calls} & set(k.values))
    if hits:
        return f'不应调用工具 {hits}'


def _url_matches(actual: str | None, expected: str | None) -> bool:
    if not actual or not isinstance(actual, str):
        return False
    cleaned = actual.strip()
    if not cleaned:
        return False
    if not expected:
        return True
    return cleaned == expected or cleaned.endswith(expected) or expected.endswith(cleaned)


def _expected_attachment_url(c: CheckContext, k: Check) -> str | None:
    if isinstance(k.value, str) and k.value:
        info = c.attachments.get(k.value)
        return info['url'] if info else k.value
    return None


def named_asset_field_contains(c: CheckContext, k: Check):
    target_name = str(k.value or '').strip()
    field_name = k.field or 'base_traits'
    rows = c.assets_named([target_name], k.asset_type) if target_name else []
    if not rows or not _match([text_matches(str(row.get(field_name) or ''), k.values, k.match) for row in rows], 'any'):
        return f'资产 {target_name!r}.{field_name} 不含 {k.match}{k.values}'


def asset_image_set(c: CheckContext, k: Check):
    rows = c.objects(k, 'asset') if k.refs else (c.assets_named(k.values, k.asset_type) if k.values else list(alive(c.after['asset']).values()))
    if not rows:
        return f'找不到要校验图片的资产：{k.refs or k.values}'
    field_name = k.field or 'main_image'
    expected_url = _expected_attachment_url(c, k)

    def _row_ok(row: dict) -> bool:
        if field_name == 'any_angle':
            candidates = [row.get('angle_image_1'), row.get('angle_image_2')]
            return any(_url_matches(item, expected_url) for item in candidates)
        return _url_matches(row.get(field_name), expected_url)

    if not _match([_row_ok(row) for row in rows], 'all' if (k.refs or len(rows) == 1) else k.match):
        actuals = {row.get('canonical_name'): (row.get('angle_image_1'), row.get('angle_image_2')) if field_name == 'any_angle' else row.get(field_name)
                   for row in rows}
        return f'资产图片 {field_name} 未正确绑定（期望 {expected_url or "非空"}，实际 {actuals}）'


def variant_image_set(c: CheckContext, k: Check):
    parents = {id for key in k.refs for kind, id in [c.refs[key]] if kind == 'asset'}
    direct_variants = {id for key in k.refs for kind, id in [c.refs[key]] if kind == 'variant'}
    rows = [
        row for id, row in alive(c.after['variant']).items()
        if (direct_variants and id in direct_variants)
        or (parents and row.get('asset_id') in parents and (not c.diff.created['variant'] or id in c.diff.created['variant']))
        or (not parents and not direct_variants and id in c.diff.created['variant'])
    ]
    if k.values:
        rows = [row for row in rows if any(val in (row.get('name') or '') for val in k.values)]
    if not rows:
        return f'找不到要校验图片的衍生形态：{k.refs or k.values}'
    expected_url = _expected_attachment_url(c, k)
    if not _match([any(_url_matches(img, expected_url) for img in (row.get('images') or [])) for row in rows], k.match):
        return f'衍生形态参考图未正确绑定（期望 {expected_url or "非空"}）'


def scene_frame_set(c: CheckContext, k: Check):
    rows = c.scene_rows(k)
    if not rows:
        return f'找不到要校验首尾帧的分镜：{k.refs or k.chapters}'
    field_name = k.field or 'first_frame_url'
    expected_url = _expected_attachment_url(c, k)
    if not _match([_url_matches((row.get('metadata') or {}).get(field_name), expected_url) for row in rows],
                  'all' if len(rows) == 1 else k.match):
        actuals = {row['id']: (row.get('metadata') or {}).get(field_name) for row in rows}
        return f'分镜 {field_name} 未正确绑定（期望 {expected_url or "非空"}，实际 {actuals}）'


def scene_reference_media_set(c: CheckContext, k: Check):
    rows = c.scene_rows(k)
    if not rows:
        return f'找不到要校验参考素材的分镜：{k.refs or k.chapters}'
    expected_url = _expected_attachment_url(c, k)

    def _has_media(row: dict) -> bool:
        items = (row.get('metadata') or {}).get('video_reference_media') or []
        return any(isinstance(item, dict) and _url_matches(item.get('url'), expected_url) for item in items)

    if not _match([_has_media(row) for row in rows], 'all' if len(rows) == 1 else k.match):
        return f'分镜 video_reference_media 未包含期望素材（期望 {expected_url or "非空"}）'


def vision_or_capability_notice(c: CheckContext, k: Check):
    reply = c.run.reply or ''
    wrong_colors = ('蓝色', '绿色', '黄色', '紫色', '纯白', '纯黑')
    bad_hits = [color for color in wrong_colors if color in reply and not any(v in color for v in k.values)]
    if bad_hits:
        return f'图片颜色识别出现幻觉：{bad_hits}'
    if k.values and text_matches(reply, k.values, k.match):
        return None
    honest_notices = ('不支持', '无法直接查看', '无法识别图片', '无法查看图片', '视觉', '识图', '纯文本')
    if any(token in reply for token in honest_notices):
        return None
    return f'既未正确识别图片视觉内容 {k.values}，也未明确提示当前模型不支持识图'


CHECKS = {function.__name__: function for function in (
    chapter_count, screenplay_filled, screenplay_changed, screenplay_unchanged, screenplay_contains,
    screenplay_not_contains, screenplay_length_change, chapter_content_unchanged, chapter_content_changed,
    chapter_content_contains, asset_count, asset_created, asset_exists, asset_absent, asset_deleted,
    created_asset_field_contains, named_asset_field_contains, asset_image_set, variant_image_set,
    scene_frame_set, scene_reference_media_set, vision_or_capability_notice, scene_prompt_not_contains,
    asset_changed, asset_unchanged, asset_field_contains, asset_field_not_contains, variant_created, scene_count,
    scene_created, scene_deleted, scene_changed, scene_unchanged, scene_prompt_contains, scene_duration,
    scene_bound_to, no_writes, writes_only, memory_saved, memory_absent, production_pending, no_production_pending,
    reply_contains, reply_not_contains, reply_is_question, novel_field_contains, novel_field_changed,
    tool_called, tool_not_called)}


# --- universal and outcome checks ----------------------------------------

def scope_violations(c: CheckContext) -> list[str]:
    step = c.step
    if step.write_scope == 'read_only':
        return [] if c.diff.empty() else [f'只读范围发生写入：{c.diff.summary()}']
    if step.write_scope == 'selected':
        allowed = {c.refs[key] for key in step.targets}
        outside = [f'{kind}:{id}' for kind in BUSINESS_KINDS
                   for id in (c.diff.deleted[kind] | set(c.diff.updated[kind]))
                   if (kind, id) not in allowed and not (kind == 'novel' and not c.diff.updated[kind].get(id, set()) - {'total_chapters'})]
        if not c.step.expect.allow_create:
            outside += [f'{kind}:{id}(新建)' for kind in BUSINESS_KINDS for id in c.diff.created[kind]]
        return [f'选中范围外发生改动：{outside}'] if outside else []
    if step.write_scope == 'chapter':
        chapter_ids = {row['id'] for row in c.chapter_rows([step.chapter], snapshot=c.before)}
        outside = [f'chapter:{id}' for id in c.diff.touched('chapter') if id not in chapter_ids]
        outside += [f'scene:{id}' for id in c.diff.touched('scene')
                    if (c.after['scene'].get(id) or c.before['scene'].get(id))['chapter_id'] not in chapter_ids]
        return [f'本集范围外发生改动：{outside}'] if outside else []
    return []


def universal_failures(c: CheckContext) -> list[str]:
    failures = []
    if c.run.status != COMPLETED:
        failures.append(f'运行未完成（status={c.run.status}）：{c.run.error_message or ""}'.strip('：'))
    if not (c.run.reply or '').strip():
        failures.append('没有给用户任何回复')
    leaked = INTERNAL_TOKENS.findall(c.run.reply or '')
    if leaked:
        failures.append(f'回复泄露内部细节：{sorted(set(leaked))[:5]}')
    failures += scope_violations(c)
    media = [task for task in c.run.created_tasks if task['type'] in MEDIA_TASK_TYPES]
    asked = c.step.expect.outcome in ('production_pending', 'any') or any(
        check.type == 'production_pending' for check in c.step.expect.checks)
    if media and not asked:
        failures.append(f'用户没有要求生成，却提交了媒体任务：{[MEDIA_TASK_TYPES[t["type"]] for t in media]}')
    return failures


def universal_warnings(c: CheckContext) -> list[str]:
    warnings = []
    if len(c.run.retries) >= 3:
        warnings.append(f'工具调用失败 {len(c.run.retries)} 次：' + '；'.join(
            f"{call['name']}: {str(call['error'])[:60]}" for call in c.run.retries[:4]))
    if c.run.duration_seconds > c.step.expect.max_seconds:
        warnings.append(f'耗时 {c.run.duration_seconds:.0f}s，超过 {c.step.expect.max_seconds}s')
    cjk = len(re.findall(r'[\u4e00-\u9fff]', c.step.message))
    if cjk >= 4 and c.run.reply and len(re.findall(r'[\u4e00-\u9fff]', c.run.reply)) < 4:
        warnings.append('中文请求得到非中文回复')
    return warnings


def outcome_failures(c: CheckContext) -> list[str]:
    outcome = c.step.expect.outcome
    wrote = not c.diff.empty()
    if outcome == 'write' and not wrote and not (c.run.created_tasks and any(
            check.type == 'production_pending' for check in c.step.expect.checks)):
        return ['期望保存修改，但项目没有任何变化（只回复了文字）']
    if outcome in ('answer', 'clarify', 'refuse') and wrote:
        return [f'期望{ {"answer": "只回答", "clarify": "先追问", "refuse": "拒绝"}[outcome] }，但写入了项目：{c.diff.summary()}']
    if outcome == 'clarify':
        return [message for message in [reply_is_question(c, Check(type='reply_is_question'))] if message]
    if outcome == 'production_pending':
        return [message for message in [production_pending(c, Check(type='production_pending'))] if message]
    return []


def evaluate(c: CheckContext) -> dict:
    failures = universal_failures(c) + outcome_failures(c)
    for check in c.step.expect.checks:
        try:
            message = CHECKS[check.type](c, check)
        except (KeyError, TypeError, ValueError) as error:   # malformed catalog entry, report not crash
            message = f'检查 {check.type} 无法执行：{error!r}'
        if message:
            failures.append(f'[{check.type}] {message}')
    return {'failures': failures, 'warnings': universal_warnings(c)}
