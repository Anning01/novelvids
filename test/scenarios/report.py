"""Turn results.jsonl into a summary, failure clusters and a fix brief for follow-up sessions."""

import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

REPRO = 'uv run python -m test.scenarios.runner'


def signature(text: str) -> str:
    match = re.match(r'^(\[[a-z_]+\]\s*)(.*)$', text, re.S)
    prefix, text = (match.group(1), match.group(2)) if match else ('', text)
    if text.startswith('运行未完成'):
        text = '运行未完成：' + text.split('：', 1)[-1] if '：' in text else '运行未完成'
    text = re.sub(r'\{[^{}]*(\{[^{}]*\}[^{}]*)*\}', '{…}', text)       # object dumps
    text = re.sub(r"\[[^\[\]]*\]", '[…]', text)
    text = re.sub(r'\d+(\.\d+)?', 'N', text)
    return (prefix + text)[:160]


def tool_signature(call: dict) -> str:
    error = str(call.get('error') or '').splitlines()[0] if call.get('error') else ''
    return f"{call.get('name')}: {re.sub(r'[0-9]+', 'N', error)[:100]}"


def load(run_dir: Path) -> list[dict]:
    path = run_dir / 'results.jsonl'
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip()]


def summarize(records: list[dict]) -> dict:
    by_area, by_priority = defaultdict(Counter), defaultdict(Counter)
    for record in records:
        by_area[record['area']][record['status']] += 1
        by_priority[record['priority']][record['status']] += 1
    failures, tools, raw = defaultdict(set), defaultdict(set), defaultdict(set)
    for record in records:
        for step in record.get('steps', []):
            for message in step.get('raw_errors') or []:
                raw[re.sub(r'\d+', 'N', message.splitlines()[0])[:160]].add(record['scenario_id'])
            for failure in step.get('failures', []):
                failures[signature(failure)].add(record['scenario_id'])
            for call in step.get('tool_calls', []):
                if call.get('error'):
                    tools[tool_signature(call)].add(record['scenario_id'])
        if record['status'] == 'error':
            failures['测试框架异常：' + (record.get('error') or '').strip().splitlines()[-1][:100]].add(record['scenario_id'])
    total = len(records)
    passed = sum(record['status'] == 'pass' for record in records)
    outcomes = defaultdict(set)
    for record in records:
        outcomes[record['scenario_id']].add(record['status'] == 'pass')
    return {
        'total': total, 'passed': passed, 'failed': total - passed,
        'pass_rate': round(passed / total * 100, 1) if total else 0.0,
        'scenarios': len(outcomes),
        'flaky': sorted(id for id, seen in outcomes.items() if seen == {True, False}),
        'always_failing': sorted(id for id, seen in outcomes.items() if seen == {False}),
        'by_area': {area: dict(counter) for area, counter in sorted(by_area.items())},
        'by_priority': {key: dict(counter) for key, counter in sorted(by_priority.items())},
        'failure_clusters': sorted(([sig, sorted(ids)] for sig, ids in failures.items()), key=lambda item: -len(item[1])),
        'tool_error_clusters': sorted(([sig, sorted(ids)] for sig, ids in tools.items()), key=lambda item: -len(item[1])),
        'raw_error_clusters': sorted(([sig, sorted(ids)] for sig, ids in raw.items()), key=lambda item: -len(item[1])),
    }


def _trace(step: dict) -> str:
    parts = []
    for call in step.get('tool_calls', []):
        mark = '✗' if call.get('error') else '✓'
        detail = f" — {str(call['error'])[:140]}" if call.get('error') else ''
        parts.append(f"{mark} {call.get('name')}{detail}")
    return '\n'.join(f'    {line}' for line in parts) or '    （没有调用工具）'


def write_report(run_dir: Path) -> Path:
    records = load(run_dir)
    meta = json.loads((run_dir / 'meta.json').read_text()) if (run_dir / 'meta.json').exists() else {}
    summary = summarize(records)
    (run_dir / 'summary.json').write_text(json.dumps({'meta': meta, **summary}, ensure_ascii=False, indent=2))
    lines = [f"# 创作助手场景验收报告 {meta.get('run_id', run_dir.name)}", '',
             f"- 模型：{', '.join(m['name'] for m in meta.get('models', []))}",
             f"- 结果：{summary['passed']}/{summary['total']} 通过（{summary['pass_rate']}%），模型费用约 ¥{meta.get('cost_cny', '?')}"
             + ('，因预算上限提前停止' if meta.get('stopped_for_budget') else ''),
             f"- 开始 {meta.get('started_at', '?')}，结束 {meta.get('finished_at', '?')}", '']
    if summary['flaky']:
        lines += [f"- 不稳定（同一场景时过时不过）{len(summary['flaky'])} 个：`{' '.join(summary['flaky'])}`",
                  f"- 稳定失败 {len(summary['always_failing'])} 个：`{' '.join(summary['always_failing'])}`", '']
    lines += ['## 分区通过情况', '', '| 分区 | 通过 | 失败 | 异常 |', '| --- | --- | --- | --- |']
    for area, counter in summary['by_area'].items():
        lines.append(f"| {area} | {counter.get('pass', 0)} | {counter.get('fail', 0)} | {counter.get('error', 0)} |")
    lines += ['', '| 优先级 | 通过 | 失败 | 异常 |', '| --- | --- | --- | --- |']
    for key, counter in summary['by_priority'].items():
        lines.append(f"| {key} | {counter.get('pass', 0)} | {counter.get('fail', 0)} | {counter.get('error', 0)} |")
    lines += ['', '## 失败聚类（按影响场景数排序）', '']
    for sig, ids in summary['failure_clusters']:
        lines.append(f"- **{len(ids)}** × {sig}  \n  `{' '.join(ids[:20])}{' …' if len(ids) > 20 else ''}`")
    lines += ['', '## 运行中断的原始错误（用户只看到“创作助手执行失败/自动修复已结束”）', '']
    for sig, ids in summary.get('raw_error_clusters', []):
        lines.append(f"- **{len(ids)}** × `{sig}`  \n  `{' '.join(ids[:15])}{' …' if len(ids) > 15 else ''}`")
    lines += ['', '## 工具报错聚类（模型调用工具被拒绝的原因）', '']
    for sig, ids in summary['tool_error_clusters'][:40]:
        lines.append(f"- **{len(ids)}** × `{sig}`  \n  `{' '.join(ids[:15])}{' …' if len(ids) > 15 else ''}`")
    lines += ['', '## 失败场景明细', '']
    order = {'P0': 0, 'P1': 1, 'P2': 2}
    for record in sorted((r for r in records if r['status'] != 'pass'), key=lambda r: (order.get(r['priority'], 9), r['scenario_id'])):
        lines += [f"### {record['scenario_id']} [{record['priority']}] {record['title']}",
                  f"世界 `{record['world']}` · 模型 {record['model']['name']} · 项目 #{record.get('novel_id')} · "
                  f"复现 `{REPRO} --only {record['scenario_id']}`", '']
        if record['status'] == 'error':
            lines += ['```', (record.get('error') or '')[-1500:], '```', '']
            continue
        for step in record['steps']:
            if not step.get('failures') and not step.get('warnings'):
                continue
            lines += [f"**第 {step['index']} 轮** `{step['phase'] or '-'} / {step['write_scope']}"
                      f"{' / 第' + str(step['chapter']) + '集' if step.get('chapter') else ''}"
                      f"{' / 选中 ' + ','.join(step['targets']) if step.get('targets') else ''}` 期望 **{step['expected_outcome']}**",
                      f"> {step['message'][:300]}", '']
            lines += [f'- ❌ {failure}' for failure in step.get('failures', [])]
            lines += [f'- 🔎 原始错误：{message[:300]}' for message in step.get('raw_errors') or []]
            lines += [f'- ⚠️ {warning}' for warning in step.get('warnings', [])]
            reply = (step.get('reply') or '').strip().replace('\n', ' ')
            lines += ['', f"助手回复：{reply[:400]}{'…' if len(reply) > 400 else ''}", '', '工具轨迹：', _trace(step), '']
    path = run_dir / 'report.md'
    path.write_text('\n'.join(lines), encoding='utf-8')
    write_fix_brief(run_dir, summary)
    return path


def write_fix_brief(run_dir: Path, summary: dict) -> Path:
    lines = ['# 修复任务简报', '',
             f'场景验收运行 `{run_dir.name}` 失败 {summary["failed"]}/{summary["total"]}。完整证据见 '
             f'`logs/creation-agent-scenarios/{run_dir.name}/report.md`，原始数据 `results.jsonl`。', '',
             '## 规则', '',
             '1. 先读 `test/scenarios/README.md`，再读 report.md 中对应场景的回复与工具轨迹，定位根因（工具缺失、工具报错文案、上下文缺失、Prompt/技能指引、范围授权）。',
             '2. 修复根因而不是场景：不要修改 `test/scenarios/catalog` 的期望来让测试通过；只有期望确实违背产品规则时才改，并在 notes 写明理由。',
             '3. 补充离线回归测试（pytest），Prompt 只改 `prompts/`。',
             f'4. 修完先跑相关场景：`{REPRO} --only <ID>`，再跑 `{REPRO} --rerun-failed {run_dir.name}`，最后跑 `--priority P0` 确认没有回退。', '',
             '## 待修问题（按影响面排序）', '']
    for number, (sig, ids) in enumerate(summary['failure_clusters'][:15], start=1):
        lines.append(f"{number}. {sig} —— 影响 {len(ids)} 个场景：`{' '.join(ids[:12])}`")
    if summary.get('raw_error_clusters'):
        lines += ['', '## 运行中断的原始错误', '']
        lines += [f"- {sig} × {len(ids)}：`{' '.join(ids[:10])}`" for sig, ids in summary['raw_error_clusters'][:15]]
    if summary['tool_error_clusters']:
        lines += ['', '## 高频工具报错（模型反复撞墙的地方）', '']
        lines += [f"- {sig} × {len(ids)}" for sig, ids in summary['tool_error_clusters'][:15]]
    path = run_dir / 'FIX_BRIEF.md'
    path.write_text('\n'.join(lines), encoding='utf-8')
    return path


def merge_runs(output: str, sources: list[str]) -> Path:
    """Combine runs (e.g. baseline + rerun of failures) so flaky scenarios become visible."""
    from test.scenarios.runner import LOG_ROOT, resolve_run
    target = LOG_ROOT / output
    target.mkdir(parents=True, exist_ok=True)
    metas = [json.loads((resolve_run(s) / 'meta.json').read_text()) for s in sources]
    lines = [line for s in sources for line in (resolve_run(s) / 'results.jsonl').read_text(encoding='utf-8').splitlines() if line.strip()]
    (target / 'results.jsonl').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    cost = sum(float(m.get('cost_cny') or 0) for m in metas)
    (target / 'meta.json').write_text(json.dumps({'run_id': output, 'merged_from': sources, 'models': metas[0].get('models', []),
        'started_at': metas[0].get('started_at'), 'finished_at': metas[-1].get('finished_at'), 'cost_cny': f'{cost:.6f}'},
        ensure_ascii=False, indent=2))
    return write_report(target)


if __name__ == '__main__':
    from test.scenarios.runner import resolve_run
    if len(sys.argv) > 3 and sys.argv[1] == 'merge':
        print(merge_runs(sys.argv[2], sys.argv[3:]))
    else:
        print(write_report(resolve_run(sys.argv[1] if len(sys.argv) > 1 else 'latest')))
