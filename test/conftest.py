import asyncio
import os
import time
import logging
from pathlib import Path
from typing import Generator, List, Dict, Any
import pytest

_EXPLICIT_AUTH_ENABLED = os.environ.get("AUTH_ENABLED", "").strip().lower() in {"1", "true", "yes", "on"}
if not _EXPLICIT_AUTH_ENABLED:
    os.environ["AUTH_ENABLED"] = "false"

from config import settings
if not _EXPLICIT_AUTH_ENABLED:
    settings.AUTH_ENABLED = False

from tortoise import Tortoise
from tortoise.contrib.test import finalizer, initializer
from httpx import AsyncClient, ASGITransport
from main import app
from pyinstrument import Profiler

# Configure logging to capture SQL
logging.basicConfig(level=logging.INFO)
# 测试时抑制噪音日志，只保留 CRITICAL
for _logger_name in ("httpx", "httpcore", "tortoise", "tortoise.db_client", "services.ai_task_executor"):
    _lg = logging.getLogger(_logger_name)
    _lg.setLevel(logging.CRITICAL)
    _lg.propagate = False


# --- 美化测试结果输出 ---

def pytest_runtest_logreport(report):
    """每个测试阶段结束后打印美化结果。"""
    if report.when != "call":
        return

    nodeid = report.nodeid
    # 提取文件短名 + 测试函数名
    parts = nodeid.split("::")
    file_part = parts[0].split("/")[-1].replace(".py", "")
    test_name = parts[-1] if len(parts) > 1 else nodeid

    duration = f"{report.duration:.3f}s"

    if report.passed:
        print(f"\n  \033[32m PASS \033[0m {file_part} > {test_name}  ({duration})")
    elif report.failed:
        short_err = ""
        if report.longrepr:
            lines = str(report.longrepr).strip().splitlines()
            short_err = lines[-1] if lines else ""
        print(f"\n  \033[31m FAIL \033[0m {file_part} > {test_name}  ({duration})")
        if short_err:
            print(f"         {short_err}")
    elif report.skipped:
        print(f"\n  \033[33m SKIP \033[0m {file_part} > {test_name}")


def _load_test_env() -> dict:
    """从 test/.test.env 加载测试配置。"""
    env_path = Path(__file__).parent / ".test.env"
    config = {}
    if env_path.exists():
        for line in env_path.read_text().splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            key, _, value = line.partition("=")
            config[key.strip()] = value.strip()
    return config


TEST_ENV = _load_test_env()


def pytest_runtest_setup(item):
    # Live model acceptance needs its dedicated configuration; never inherit a
    # developer's .env credentials merely because the ordinary suite was run.
    if item.get_closest_marker('real_llm') and not (Path(__file__).parent / '.test.env').is_file():
        pytest.skip('缺少 test/.test.env，按项目规范跳过真实模型测试')


@pytest.fixture(scope="session")
def test_env() -> dict:
    """返回 .test.env 配置字典。"""
    return TEST_ENV

# Removed explicit event_loop fixture to rely on pytest-asyncio's auto loop management
# consistent with asyncio_default_fixture_loop_scope="session" in pyproject.toml

@pytest.fixture(scope="session", autouse=True)
async def initialize_db():
    """Initialize DB for the test session."""
    # Default to memory; PostgreSQL acceptance must explicitly select a fresh local test database.
    db_url = os.environ.get('NOVELVIDS_TEST_POSTGRES_URL', 'sqlite://:memory:')
    if db_url != 'sqlite://:memory:':
        from urllib.parse import urlsplit
        target = urlsplit(db_url)
        if (target.scheme not in {'postgres', 'postgresql'} or target.hostname != '127.0.0.1'
                or not target.path.startswith('/novelvids_mcp_test_')):
            raise ValueError('PostgreSQL tests require an isolated local novelvids_mcp_test_* database')

    # Initialize Tortoise
    # We need to discover models. Based on models/__init__.py logic or explicit list.
    # The main.py uses [f"models.{module}" for module in __import__("models").__all__]
    # We replicate similar logic or hardcode common ones if imports are tricky in tests.
    # Let's try to load dynamically as the app does.
    import models
    model_modules = [f"models.{module}" for module in models.__all__]
    # Direct service tests exercise auth contexts even when HTTP auth is disabled.
    # Production registration remains conditional in main.py.
    model_modules.append("auth.models")

    await Tortoise.init(
        db_url=db_url,
        modules={"models": model_modules},
        timezone="Asia/Shanghai"
    )
    if db_url != 'sqlite://:memory:':
        tables = await Tortoise.get_connection('default').execute_query_dict(
            "SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
        if tables:
            await Tortoise.close_connections()
            raise ValueError('PostgreSQL test database must be empty')
    await Tortoise.generate_schemas()

    yield

    await Tortoise.close_connections()

@pytest.fixture(autouse=True)
def pin_default_auth_disabled(monkeypatch):
    """Pin AUTH_ENABLED=False regardless of local .env; tests needing auth enable it explicitly."""
    if not _EXPLICIT_AUTH_ENABLED:
        monkeypatch.setattr(settings, "AUTH_ENABLED", False)


@pytest.fixture(scope="function", autouse=True)
async def clear_db():
    """Clear data between tests but keep schema."""
    from models.story_memory import StoryCommit, StoryFact, StorySnapshot, StorySubject
    await StorySnapshot.all().delete()
    await StoryFact.all().delete()
    await StoryCommit.all().delete()
    await StorySubject.all().delete()
    from models.studio_call import StudioCall
    from models.user_skill import UserSkill, TaskSkillPreference
    from models.visual_style import CustomVisualStyle
    await TaskSkillPreference.all().delete()
    await UserSkill.all().delete()
    await CustomVisualStyle.all().delete()
    from models.work_sync import WorkSyncObject, WorkSyncRequest
    await WorkSyncRequest.all().delete()
    await WorkSyncObject.all().delete()
    from models.config import StudioPlatformConnection
    await StudioCall.all().delete()
    await StudioPlatformConnection.all().delete()
    # Manual cleanup for core models we use in tests
    from models.novel import Novel
    from models.chapter import Chapter
    from models.chapter_export import ChapterExport
    from models.media_deletion import MediaDeletion
    await ChapterExport.all().delete()
    await MediaDeletion.all().delete()
    from models.asset import Asset
    from models.asset_variant import AssetVariant
    from models.scene import Scene
    from models.ai_task import AiTask
    from models.config import AiModelConfig, GeneralConfig
    from models.usage_record import ModelUsageRecord
    from models.video import Video
    from models.audio_reference import AudioReference
    from models.digital_human import DigitalHuman
    from models.remake_source import RemakeSource
    from models.remake_upload import RemakeUpload
    from models.creation_agent import AgentSettings
    from services.security.login_throttle import login_throttle
    from services.security.registration_guard import registration_guard

    await login_throttle.reset()
    await registration_guard.reset()

    from models.resource_library import ResourceFolder, VideoResource, ResourcePlacement, ProjectResource
    await ProjectResource.all().delete()
    await ResourcePlacement.all().delete()
    await VideoResource.all().delete()
    await ResourceFolder.all().delete()
    await AudioReference.all().delete()
    await DigitalHuman.all().delete()
    await Video.all().delete()
    await RemakeSource.all().delete()
    await RemakeUpload.all().delete()
    from models.video_erasure import VideoErasureTask
    await VideoErasureTask.all().delete()
    from models.agent_submission import AgentSubmission
    await AgentSubmission.all().delete()
    await AiTask.all().delete()
    await Scene.all().delete()
    await Chapter.all().delete()
    await AssetVariant.all().delete()
    await Asset.all().delete()
    await Novel.with_deleted().delete()
    await AiModelConfig.all().delete()
    from auth.models import PlatformCallReceipt, StudioMediaLease
    await StudioMediaLease.all().delete()
    await PlatformCallReceipt.all().delete()
    await ModelUsageRecord.all().delete()
    await GeneralConfig.all().delete()
    await AgentSettings.all().delete()

    from auth.models import (
        BalanceTransaction,
        Team,
        TeamInvite,
        TeamMember,
        User,
        UserSession,
    )

    await TeamInvite.all().delete()
    await BalanceTransaction.all().delete()
    await UserSession.all().delete()
    await TeamMember.all().delete()
    await User.all().delete()
    await Team.all().delete()


@pytest.fixture(scope="module")
async def client() -> AsyncClient:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


@pytest.fixture
async def editor_headers():
    from uuid import uuid4

    from auth.models import Team, TeamMember, User
    from test.test_auth import issue_test_session

    user = await User.create(username="editor-" + uuid4().hex, password_hash="!")
    team = await Team.create(name="Upload test")
    await TeamMember.create(team=team, user=user, role="creator")
    token = await issue_test_session(user.username)
    return {"Authorization": f"Bearer {token}", "X-Team-Id": str(team.id)}


# --- Performance & SQL Profiling Fixtures ---

class SQLQueryRecorder(logging.Handler):
    def __init__(self):
        super().__init__()
        self.queries: List[Dict[str, Any]] = []

    def emit(self, record):
        # Tortoise logs SQL at DEBUG level in tortoise.db_client
        # Format usually: "sql" or similar.
        # Actually Tortoise logs via `tortoise.db_client`.
        # We capture the message.
        if hasattr(record, 'sql'):
             self.queries.append({
                'sql': record.sql,
                'time': getattr(record, 'duration', 0), # Some drivers might add duration
                'timestamp': time.time()
            })
        else:
            # Fallback for standard parsing if custom attributes aren't present
            # Tortoise standard log message: query params
            self.queries.append({
                'msg': record.getMessage(),
                'timestamp': time.time()
            })

@pytest.fixture
async def sql_profiler():
    """
    Fixture to capture SQL queries.
    Usage:
        async with sql_profiler as p:
            await do_something()
        print(p.queries)
    """

    # We need to enable DEBUG logging for tortoise.db_client to see SQL
    logger = logging.getLogger("tortoise.db_client")
    original_level = logger.level
    logger.setLevel(logging.DEBUG)

    recorder = SQLQueryRecorder()
    logger.addHandler(recorder)

    class ProfilerContext:
        def __init__(self):
            self.recorder = recorder
            self.start_time = 0
            self.end_time = 0

        @property
        def queries(self):
            return self.recorder.queries

        @property
        def query_count(self):
            return len(self.recorder.queries)

        @property
        def duration(self):
            return self.end_time - self.start_time

        async def __aenter__(self):
            self.recorder.queries = []
            self.start_time = time.time()
            return self

        async def __aexit__(self, exc_type, exc_val, exc_tb):
            self.end_time = time.time()
            # Restore logger
            logger.removeHandler(recorder)
            logger.setLevel(original_level)

    return ProfilerContext()

@pytest.fixture
async def performance_profiler():
    """
    Fixture using pyinstrument to profile code execution.
    Usage:
        async with performance_profiler as p:
            await code()
        p.print()
    """
    profiler = Profiler()

    class InstrumentContext:
        async def __aenter__(self):
            profiler.start()
            return profiler

        async def __aexit__(self, exc_type, exc_val, exc_tb):
            profiler.stop()
            # Auto print or save? Let user decide in test or just print to stdout
            # print(profiler.output_text(unicode=True, color=True))

    return InstrumentContext()


@pytest.fixture
async def configured_creation_agent():
    """Explicit prerequisite for tests exercising the new production entrypoints."""
    from models.creation_agent import AgentSettings
    from models.config import AiModelConfig
    await AgentSettings.update_or_create(id=1, defaults={'configuration': {'enabled': True}})
    return await AiModelConfig.create(name='production-assistant', model='mock-model',
        task_type=7, supports_tool_calls=True, supports_json_output=True, supports_strict_output=True,
        base_url='https://mock.api.com/v1', api_key='test-agent-key', is_active=True)
