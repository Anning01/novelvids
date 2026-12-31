"""Run catalog scenarios through the production assistant path with real configured models.

Isolation: the runner works on its own SQLite copy of the local database
(`logs/creation-agent-scenarios/work.db`, refreshed with --refresh-db), so model
configurations, platform keys and team membership match what the user sees, while
synthetic projects never touch the real data. Only text task handlers are registered;
image/video generation can never execute (production stays a pending confirmation).

Usage (see test/scenarios/README.md):
  uv run python -m test.scenarios.runner --list
  uv run python -m test.scenarios.runner --only SCRIPT-001 --only 'SB-*'
  uv run python -m test.scenarios.runner --priority P0 --concurrency 4
  uv run python -m test.scenarios.runner --rerun-failed latest
"""

import argparse
import asyncio
import fnmatch
import json
import os
import shutil
import sqlite3
import sys
import time
import traceback
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
LOG_ROOT = ROOT / 'logs' / 'creation-agent-scenarios'
WORK_DB = LOG_ROOT / 'work.db'
WORK_MEDIA = LOG_ROOT / 'media'
TEXT_TASK_TYPES = (1, 3, 5, 7, 10, 11)   # extraction, storyboard text, analysis, agent, screenplay, prompt optimisation

# Point every project module at the runner's own database copy BEFORE anything imports
# `config.settings` (worlds/checks import models). Runner.setup() re-verifies this.
os.environ['DATABASE_URL'] = f'sqlite://{WORK_DB}'
os.environ['CREATION_AGENT_CHECKPOINT_PATH'] = str(LOG_ROOT / 'checkpoints.db')
os.environ['MEDIA_PATH'] = str(WORK_MEDIA)


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description='创作助手用户场景验收')
    parser.add_argument('--only', action='append', default=[], help='场景 ID 或通配符，可重复')
    parser.add_argument('--area', action='append', default=[])
    parser.add_argument('--tag', action='append', default=[])
    parser.add_argument('--priority', action='append', default=[])
    parser.add_argument('--world', action='append', default=[])
    parser.add_argument('--rerun-failed', metavar='RUN_ID', help='只重跑某次运行中失败的场景（latest 表示最近一次）')
    parser.add_argument('--model', default='', help='模型配置 ID 或名称片段，逗号分隔做矩阵；all 表示全部助手模型')
    parser.add_argument('--repeat', type=int, default=1)
    parser.add_argument('--concurrency', type=int, default=3)
    parser.add_argument('--max-cost-cny', type=float, default=30.0, help='累计模型费用达到后不再启动新场景')
    parser.add_argument('--source-db', default=str(ROOT / 'data' / 'novelvids.db'))
    parser.add_argument('--refresh-db', action='store_true', help='重新从本地数据库复制工作库')
    parser.add_argument('--user-id', type=int)
    parser.add_argument('--team-id', type=int)
    parser.add_argument('--run-id', default=datetime.now().strftime('%Y%m%d-%H%M%S'))
    parser.add_argument('--list', action='store_true', help='只列出将要运行的场景')
    parser.add_argument('--dry-run', action='store_true', help='只构建项目状态，不调用模型')
    return parser.parse_args(argv)


def select(scenarios, args):
    if args.rerun_failed:
        run_dir = resolve_run(args.rerun_failed)
        failed = {json.loads(line)['scenario_id'] for line in (run_dir / 'results.jsonl').read_text().splitlines()
                  if line.strip() and json.loads(line)['status'] != 'pass'}
        scenarios = [s for s in scenarios if s.id in failed]
    def keep(s):
        return ((not args.only or any(fnmatch.fnmatch(s.id, pattern) for pattern in args.only))
                and (not args.area or s.area in args.area) and (not args.priority or s.priority in args.priority)
                and (not args.world or s.world in args.world) and (not args.tag or set(args.tag) & set(s.tags)))
    return [s for s in scenarios if keep(s)]


def resolve_run(run_id: str) -> Path:
    if run_id == 'latest':
        return (LOG_ROOT / 'latest').resolve()
    return LOG_ROOT / run_id


def prepare_database(source: Path, refresh: bool) -> Path:
    LOG_ROOT.mkdir(parents=True, exist_ok=True)
    work = WORK_DB
    if source.resolve() == work.resolve():
        raise SystemExit('source-db 不能是工作库本身')
    if refresh or not work.exists():
        tmp = work.with_suffix('.tmp')
        tmp.unlink(missing_ok=True)
        with sqlite3.connect(f'file:{source}?mode=ro', uri=True) as src, sqlite3.connect(tmp) as dst:
            src.backup(dst)     # consistent copy while the dev server keeps writing
        tmp.replace(work)
        (LOG_ROOT / 'checkpoints.db').unlink(missing_ok=True)
    return work


def verify_isolation():
    """Abort unless every connection targets the runner copy, never the user's database."""
    from config import settings
    if (
        settings.DATABASE_URL != f'sqlite://{WORK_DB}'
        or Path(settings.CREATION_AGENT_CHECKPOINT_PATH) != LOG_ROOT / 'checkpoints.db'
        or Path(settings.MEDIA_PATH).resolve() != WORK_MEDIA.resolve()
    ):
        raise SystemExit(f'拒绝运行：数据库或媒体目录未指向验收副本（{settings.DATABASE_URL}, {settings.MEDIA_PATH}）')


class Runner:
    def __init__(self, args, run_dir: Path):
        self.args = args
        self.run_dir = run_dir
        self.cost = Decimal('0')
        self.results_path = run_dir / 'results.jsonl'
        self.lock = asyncio.Lock()
        self.stopped_for_budget = False

    async def setup(self):
        verify_isolation()
        from tortoise import Tortoise
        from config import settings
        import models
        modules = [f'models.{module}' for module in models.__all__]
        if settings.AUTH_ENABLED:
            modules.append('auth.models')
        await Tortoise.init(config={'connections': {'default': settings.DATABASE_URL},
                                    'apps': {'models': {'models': modules, 'default_connection': 'default'}},
                                    'use_tz': True, 'timezone': settings.TIMEZONE})
        from services.system_settings import sync_runtime_system_settings
        await sync_runtime_system_settings()
        self.register_handlers()
        self.capture_raw_errors()
        self.ctx, self.owner = await self.auth_context()
        self.models = await self.resolve_models()

    raw_errors: dict[str, list[str]] = {}

    @classmethod
    def capture_raw_errors(cls):
        """Evidence only: keep the unredacted RUN_ERROR text the user-facing copy hides."""
        from services.ai_task_executor import current_task_id
        from services.creation_agent import handler as handler_module
        public = handler_module.public_run_error

        def recording(message, calls, **kwargs):
            cls.raw_errors.setdefault(str(current_task_id.get()), []).append(str(message)[:2000])
            return public(message, calls, **kwargs)
        handler_module.public_run_error = recording

    @staticmethod
    def register_handlers():
        from services.ai_task_executor import ai_task_executor
        from services.creation_agent.handler import CreationAgentTaskHandler
        from services.extraction.handler import ExtractionTaskHandler
        from services.storyboard.handler import StoryboardTaskHandler
        from services.project_analysis.handler import ProjectAnalysisTaskHandler
        from services.chapter_screenplay import ScreenplayHandler
        from services.storyboard.prompt_optimization import PromptOptimizationHandler
        from utils.enums import AiTaskTypeEnum as T
        for task_type, handler in ((T.creation_agent, CreationAgentTaskHandler()), (T.extraction, ExtractionTaskHandler()),
                                   (T.storyboard, StoryboardTaskHandler()), (T.project_analysis, ProjectAnalysisTaskHandler()),
                                   (T.screenplay, ScreenplayHandler()), (T.prompt_optimization, PromptOptimizationHandler())):
            ai_task_executor.register(task_type, handler)

    async def auth_context(self):
        from auth.deps import AuthContext, context_for_team
        from config import settings
        from models.ai_task import AiTask
        from utils.enums import AiTaskTypeEnum
        latest = await AiTask.filter(task_type=AiTaskTypeEnum.creation_agent.value).order_by('-created_at').first()
        params = latest.request_params if latest else {}
        user_id = self.args.user_id or params.get('user_id')
        team_id = self.args.team_id or params.get('team_id')
        self.default_model_id = params.get('assistant_model_config_id') or params.get('model_config_id')
        if not settings.AUTH_ENABLED:
            return AuthContext(), {'team_id': None, 'user_id': None}
        from auth.models import User
        user = await User.get(id=user_id)
        ctx = await context_for_team(user, team_id)
        return ctx, {'team_id': ctx.team_id, 'user_id': user.id}

    async def resolve_models(self):
        from services.creation_agent.sessions import agent_models
        available = await agent_models(self.ctx)
        if not available:
            raise SystemExit('当前用户没有可用的创作助手模型')
        wanted = [part.strip() for part in self.args.model.split(',') if part.strip()]
        if wanted == ['all']:
            return available
        if not wanted:
            chosen = [m for m in available if m.id == self.default_model_id] or available[:1]
            return chosen
        chosen = []
        for token in wanted:
            matches = [m for m in available if str(m.id) == token or token.lower() in (m.name or '').lower()]
            if not matches:
                raise SystemExit(f'找不到模型 {token!r}；可用：' + ', '.join(f'{m.id}:{m.name}' for m in available))
            chosen.append(matches[0])
        return chosen

    async def run_all(self, scenarios):
        semaphore = asyncio.Semaphore(self.args.concurrency)
        jobs = [(s, m, r) for s in scenarios for m in self.models for r in range(1, self.args.repeat + 1)]
        done = 0

        async def one(scenario, model, repetition):
            nonlocal done
            async with semaphore:
                if self.cost >= Decimal(str(self.args.max_cost_cny)):
                    self.stopped_for_budget = True
                    return
                record = await self.run_scenario(scenario, model, repetition)
                async with self.lock:
                    with self.results_path.open('a', encoding='utf-8') as handle:
                        handle.write(json.dumps(record, ensure_ascii=False, default=str) + '\n')
                    done += 1
                    mark = {'pass': 'PASS', 'fail': 'FAIL', 'error': 'ERR '}[record['status']]
                    first = next((f for step in record['steps'] for f in step.get('failures', [])), '')
                    print(f'[{done}/{len(jobs)}] {mark} {scenario.id} {scenario.title} ¥{self.cost:.3f} {first[:90]}', flush=True)

        await asyncio.gather(*(one(*job) for job in jobs))

    async def run_scenario(self, scenario, model, repetition) -> dict:
        from config import settings
        from services.creation_agent.sessions import agent_sessions
        from test.scenarios.attachments import materialize_attachment
        from test.scenarios.worlds import build_world
        record = {'scenario_id': scenario.id, 'area': scenario.area, 'priority': scenario.priority, 'title': scenario.title,
                  'world': scenario.world, 'tags': scenario.tags, 'model': {'id': model.id, 'name': model.name},
                  'repetition': repetition, 'steps': [], 'status': 'pass'}
        try:
            world = await build_world(scenario.world, self.owner, scenario.id)
            record['novel_id'] = world.novel_id
            if self.args.dry_run:
                for index, step in enumerate(scenario.steps, start=1):
                    for key in step.attachments:
                        materialize_attachment(key, Path(settings.MEDIA_PATH), prefix=f'{scenario.id}_r{repetition}_s{index}')
                record['status'] = 'pass'
                return record
            conversation = await agent_sessions.create(world.novel_id, self.ctx)
            conversation_attachments: dict[str, dict] = {}
            for index, step in enumerate(scenario.steps, start=1):
                if step.new_conversation:
                    conversation = await agent_sessions.create(world.novel_id, self.ctx)
                    conversation_attachments = {}
                step_attachments = []
                for key in step.attachments:
                    item = materialize_attachment(key, Path(settings.MEDIA_PATH), prefix=f'{scenario.id}_r{repetition}_s{index}')
                    conversation_attachments[key] = item
                    step_attachments.append(item)
                result = await self.run_step(
                    scenario, step, world, conversation, model,
                    step_attachments=step_attachments,
                    conversation_attachments=dict(conversation_attachments),
                )
                result['index'] = index
                record['steps'].append(result)
                if result['failures']:
                    record['status'] = 'fail'
            record['conversation_id'] = conversation.id
        except Exception as error:  # harness/setup failure: keep running the rest of the catalog
            record['status'] = 'error'
            record['error'] = ''.join(traceback.format_exception(error))[-3000:]
        return record

    async def run_step(self, scenario, step, world, conversation, model, *,
                       step_attachments: list[dict] | None = None,
                       conversation_attachments: dict[str, dict] | None = None) -> dict:
        from fastapi import HTTPException
        from pydantic import ValidationError
        from controllers.creation_agent import creation_agent_controller
        from schemas.creation_agent import AgentRunRequest, AgentTarget, WorkspaceContext
        from services.ai_task_executor import ai_task_executor
        from services.billing.pricing import compute_text_cost
        from services.creation_agent.sessions import agent_sessions
        from test.scenarios.checks import CheckContext, RunEvidence, diff_snapshots, evaluate
        from test.scenarios.evidence import business_snapshot, run_evidence
        from services.creation_agent.sessions import ACTIVE_STATUSES

        targets = [AgentTarget(kind=kind, id=id) for kind, id in (world.ref(key) for key in step.targets)]
        focus = [AgentTarget(kind=kind, id=id) for kind, id in (world.ref(key) for key in step.focus)]
        request_payload = dict(
            request_id=uuid4(), message=step.message, model_config_id=model.id,
            chapter_id=world.chapters.get(step.chapter) if step.chapter else None,
            targets=targets, focus_targets=focus, write_scope=step.write_scope,
            workspace_context=WorkspaceContext(phase=step.phase) if step.phase else None,
        )
        if step_attachments:
            request_payload['attachments'] = [
                {k: item[k] for k in ('kind', 'name', 'url', 'mime_type')}
                for item in step_attachments
            ]
        result = {'message': step.message, 'phase': step.phase, 'write_scope': step.write_scope, 'chapter': step.chapter,
                  'targets': step.targets, 'attachments': [item['key'] for item in (step_attachments or [])],
                  'expected_outcome': step.expect.outcome}
        try:
            request = AgentRunRequest(**request_payload)
        except ValidationError as error:
            result.update(failures=[f'请求协议尚未支持该参数（ValidationError）：{error.errors()[0].get("msg", str(error))}'],
                          warnings=[], tool_calls=[])
            return result
        result['request'] = request.model_dump(mode='json', exclude_none=True)
        before = await business_snapshot(world.novel_id)
        started_at, started = datetime.now(timezone.utc), time.monotonic()
        try:
            task = await agent_sessions.submit(conversation, request, self.ctx)
        except HTTPException as error:
            result.update(failures=[f'提交被拒绝（HTTP {error.status_code}）：{error.detail}'], warnings=[], tool_calls=[])
            return result
        if task.status in ACTIVE_STATUSES:
            try:
                await asyncio.wait_for(ai_task_executor.run(task), timeout=step.expect.max_seconds * 2)
            except asyncio.TimeoutError:
                result['timeout'] = True
        await self.drain_child_tasks(world.novel_id, started_at, deadline=time.monotonic() + step.expect.max_seconds)
        duration = time.monotonic() - started
        try:
            snapshot = (await creation_agent_controller.snapshot(task.id, self.ctx)).model_dump(mode='json')
        except Exception:  # non-agent task types (e.g. chat-triggered extraction) have no agent snapshot
            snapshot = None
        evidence: RunEvidence = await run_evidence(task, novel_id=world.novel_id, started_at=started_at,
                                                   duration=duration, snapshot=snapshot)
        after = await business_snapshot(world.novel_id)
        diff = diff_snapshots(before, after)
        verdict = evaluate(CheckContext(
            step=step, before=before, after=after, diff=diff, refs=world.refs, run=evidence,
            attachments=conversation_attachments or {},
        ))
        cost = None
        if evidence.usage and not evidence.usage.get('missing_usage') and getattr(model, 'pricing', None):
            try:
                cost = compute_text_cost(evidence.usage, model.pricing)
                async with self.lock:
                    self.cost += Decimal(str(cost))
            except Exception:  # pricing shape differs; cost stays unknown rather than wrong
                cost = None
        result.update(
            task_id=str(task.id), task_type=task.task_type, status=evidence.status, error_message=evidence.error_message,
            raw_errors=self.raw_errors.pop(str(task.id), []),
            reply=evidence.reply, tool_calls=evidence.tool_calls, created_tasks=evidence.created_tasks,
            pending_production=bool(evidence.pending_production), diff=diff.summary(),
            duration_seconds=round(duration, 1), cost_cny=str(cost) if cost is not None else None,
            usage={key: evidence.usage.get(key) for key in ('requests', 'input_tokens', 'output_tokens', 'cache_read_tokens')},
            failures=verdict['failures'], warnings=verdict['warnings'])
        return result

    @staticmethod
    async def drain_child_tasks(novel_id: int, since: datetime, deadline: float):
        """Run text tasks the agent queued (the API would run them in the background)."""
        from models.ai_task import AiTask
        from services.ai_task_executor import ai_task_executor
        from services.creation_agent.sessions import ACTIVE_STATUSES
        while time.monotonic() < deadline:
            rows = [row for row in await AiTask.filter(created_at__gte=since, status__in=list(ACTIVE_STATUSES))
                    if (row.request_params or {}).get('novel_id') == novel_id]
            if not rows:
                return
            runnable = [row for row in rows if row.task_type in TEXT_TASK_TYPES and not ai_task_executor.is_executing(row.id)]
            if runnable:
                await asyncio.gather(*(ai_task_executor.run(row) for row in runnable), return_exceptions=True)
            elif all(row.task_type not in TEXT_TASK_TYPES for row in rows):
                return          # only media tasks left: they never execute here
            else:
                await asyncio.sleep(2)


async def main(argv=None):
    args = parse_args(argv)
    from test.scenarios.schema import load_catalog
    from test.scenarios.validate import catalog_errors
    selected = select(load_catalog(), args)
    errors = catalog_errors(selected)
    if errors:
        print('\n'.join(errors))
        raise SystemExit('场景目录校验失败')
    if args.list:
        for s in selected:
            print(f'{s.id:12} {s.priority} {s.area:11} {s.world:18} {s.title}')
        print(f'{len(selected)} scenarios')
        return
    if not selected:
        raise SystemExit('没有匹配的场景')
    prepare_database(Path(args.source_db), args.refresh_db)
    verify_isolation()
    work_db = WORK_DB
    run_dir = LOG_ROOT / args.run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    runner = Runner(args, run_dir)
    import logging
    handler = logging.FileHandler(run_dir / 'runner.log', encoding='utf-8')
    handler.setFormatter(logging.Formatter('%(asctime)s %(levelname)s %(name)s %(message)s'))
    logging.basicConfig(level=logging.WARNING, handlers=[handler], force=True)
    await runner.setup()
    meta = {'run_id': args.run_id, 'started_at': datetime.now().isoformat(), 'argv': sys.argv[1:],
            'models': [{'id': m.id, 'name': m.name} for m in runner.models], 'scenarios': len(selected),
            'repeat': args.repeat, 'work_db': str(work_db), 'dry_run': args.dry_run}
    (run_dir / 'meta.json').write_text(json.dumps(meta, ensure_ascii=False, indent=2))
    print(f'运行 {args.run_id}：{len(selected)} 个场景 × {len(runner.models)} 个模型 × {args.repeat} 次；'
          f'模型 {", ".join(m.name for m in runner.models)}；结果 {run_dir}', flush=True)
    try:
        await runner.run_all(selected)
    finally:
        meta.update(finished_at=datetime.now().isoformat(), cost_cny=str(runner.cost),
                    stopped_for_budget=runner.stopped_for_budget)
        (run_dir / 'meta.json').write_text(json.dumps(meta, ensure_ascii=False, indent=2))
        latest = LOG_ROOT / 'latest'
        if latest.is_symlink() or latest.exists():
            latest.unlink()
        latest.symlink_to(run_dir.name)
        from test.scenarios.report import write_report
        path = write_report(run_dir)
        print(f'报告：{path}')
        from tortoise import Tortoise
        await Tortoise.close_connections()


if __name__ == '__main__':
    asyncio.run(main())
