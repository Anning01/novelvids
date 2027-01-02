"""Run with python -m services.local_mcp.server --allow-root PATH (stdio only)."""
import argparse
import asyncio
import json
import logging
from pathlib import Path
import sys
from pydantic import ValidationError
from fastapi import HTTPException
from services.local_mcp.access import ConnectionRequired, LocalMcpAccess
from tortoise import Tortoise
from config import settings
from schemas.work_package import (
    BindProject,
    ImportEpisode,
    InsertShot,
    ListProjects,
    ListVoices,
    ReadCreationStandards,
    ReadEpisode,
    ReadProject,
    RemoveAsset,
    RemoveShot,
    ReorderShots,
    UpdateProject,
    UpdateShot,
    UpsertAsset,
    UpsertEpisode,
)
from services.creation_objects import CreationNameConflict
from services.local_mcp.catalog import MCP_RESOURCES
from services.local_mcp.sync import SyncConflict, WorkSync

TOOLS = {
    'list_projects': (ListProjects, '列出当前空间可访问的猫影作品（含工作台/创作助手创建的作品及已绑定 work_id 状态）。'),
    'bind_project': (BindProject, '将工作台已有作品及其中未登记的分集、资产、形态、分镜绑定稳定 ID，供外部 MCP 工具增量读写。'),
    'read_project': (ReadProject, '读取作品完整设置、分集目录、资产与衍生形态、已入库故事记忆及生成/成片进度摘要。'),
    'update_project': (UpdateProject, '用户明确确认时，按 base_version 更新作品画幅、清晰度、风格、大纲、视听指导、旁白音色等全局设置。'),
    'import_episode': (ImportEpisode, '导入用户已确认的一集剧本或已完成拆解的重制作品包；首次导入或相同请求重试，不覆盖已有集。'),
    'read_episode': (ReadEpisode, '读取作品/集定位与镜头当前版本、内容（可选一并返回剧本原文、资产清单与视频/成片状态）；同步前用于比较本地修改。'),
    'upsert_episode': (UpsertEpisode, '用户明确确认时，新建普通剧本分集或按 base_version 更新已有分集的标题、导演剧本、小说原文与场次目录。'),
    'upsert_asset': (UpsertAsset, '用户明确确认时，新建或按 base_version 更新人物/群像/场景/道具资产、衍生形态、参考图依赖与角色音色绑定。'),
    'remove_asset': (RemoveAsset, '用户明确确认时，按 base_version 软归档未被任何有效分镜引用的资产或单个衍生形态（保留历史恢复快照）。'),
    'insert_shot': (InsertShot, '用户明确确认时，在指定分集的开头、结尾或指定镜头之后插入一个新镜头，不覆盖或改动已有镜头与视频。'),
    'update_shot': (UpdateShot, '用户明确要求同步时，按稳定 ID 和 base_version 更新一个镜头；冲突停止，不影响顺序或旧视频。'),
    'remove_shot': (RemoveShot, '用户明确确认时，按 base_version 软归档一个空闲镜头并自动重排剩余镜头序号，不改变其余镜头版本。'),
    'reorder_shots': (ReorderShots, '用户明确确认时，按给定完整镜头稳定 ID 顺序调整本集镜头排序，不改变任何镜头内容版本。'),
    'list_voices': (ListVoices, '查询猫影当前可用的系统音色与团队上传参考音频目录，用于绑定角色或旁白音色。'),
    'read_creation_standards': (ReadCreationStandards, '读取猫影当前生效的画幅/清晰度/风格注册表、视频模型能力、资产输出协议与分镜八栏规范。'),
}
READ_ONLY_TOOLS = {
    'list_projects',
    'read_project',
    'read_episode',
    'list_voices',
    'read_creation_standards',
}
DESTRUCTIVE_TOOLS = {'remove_asset', 'remove_shot'}
VERSIONS = {'2024-11-05', '2025-03-26', '2025-06-18', '2025-11-25'}


class MCPServer:
    def __init__(self, sync, access=None):
        self.access = access
        self.sync = sync
        self.initialized = False

    def _error_content(self, payload: dict) -> dict:
        return {
            'content': [{'type': 'text', 'text': json.dumps(payload, ensure_ascii=False)}],
            'isError': True,
        }

    async def _scoped_sync(self, *, writing: bool):
        sync = self.sync
        if self.access is not None:
            ctx = await self.access.authorize(writing=writing)
            sync = sync.for_context(ctx)
        return sync

    async def handle(self, message):
        if not isinstance(message, dict) or message.get('jsonrpc') != '2.0' or not isinstance(message.get('method'), str):
            return {'jsonrpc': '2.0', 'id': None, 'error': {'code': -32600, 'message': 'Invalid Request'}}
        if 'id' not in message:
            return None
        response = {'jsonrpc': '2.0', 'id': message['id']}
        method, params = message['method'], message.get('params', {})
        if not isinstance(params, dict):
            return {**response, 'error': {'code': -32602, 'message': 'Invalid params'}}
        if method == 'initialize':
            self.initialized = True
            version = params.get('protocolVersion')
            result = {
                'protocolVersion': version if isinstance(version, str) and version in VERSIONS else '2025-03-26',
                'capabilities': {
                    'tools': {'listChanged': False},
                    'resources': {'subscribe': False, 'listChanged': False},
                },
                'serverInfo': {'name': 'novelvids-local', 'version': '2.0.0'},
            }
        elif method == 'ping':
            result = {}
        elif not self.initialized:
            return {**response, 'error': {'code': -32000, 'message': 'Initialize first'}}
        elif method == 'resources/list':
            result = {
                'resources': [
                    {k: item[k] for k in ('uri', 'name', 'description', 'mimeType')}
                    for item in MCP_RESOURCES
                ]
            }
        elif method == 'resources/read':
            uri = params.get('uri')
            if not isinstance(uri, str) or not uri.strip():
                return {**response, 'error': {'code': -32602, 'message': 'Invalid resource URI'}}
            try:
                sync = await self._scoped_sync(writing=False)
                result = await sync.read_resource(uri.strip())
            except ConnectionRequired as exc:
                return {**response, 'error': {'code': -32001, 'message': str(exc), 'data': {'url': exc.url}}}
            except HTTPException as exc:
                return {**response, 'error': {'code': -32002, 'message': str(exc.detail)}}
            except ValueError as exc:
                return {**response, 'error': {'code': -32602, 'message': str(exc)}}
        elif method == 'tools/list':
            result = {
                'tools': [
                    {
                        'name': name,
                        'description': description,
                        'inputSchema': model.model_json_schema(),
                        'annotations': {
                            'readOnlyHint': name in READ_ONLY_TOOLS,
                            'destructiveHint': name in DESTRUCTIVE_TOOLS,
                            'idempotentHint': True,
                        },
                    }
                    for name, (model, description) in TOOLS.items()
                ]
            }
        elif method == 'tools/call':
            name = params.get('name')
            if not isinstance(name, str) or name not in TOOLS:
                return {**response, 'error': {'code': -32602, 'message': 'Unknown tool'}}
            try:
                request = TOOLS[name][0].model_validate(params.get('arguments', {}))
                sync = await self._scoped_sync(writing=name not in READ_ONLY_TOOLS)
                value = await getattr(sync, name)(request)
                result = {'content': [{'type': 'text', 'text': json.dumps(value, ensure_ascii=False)}], 'isError': False}
            except ConnectionRequired as exc:
                result = self._error_content({'status': 'authorization_required', 'url': exc.url, 'message': str(exc)})
            except HTTPException as exc:
                result = self._error_content({'status': 'denied', 'code': exc.status_code, 'message': str(exc.detail)})
            except SyncConflict as exc:
                result = self._error_content(exc.details)
            except CreationNameConflict as exc:
                result = self._error_content(exc.result())
            except ValidationError as exc:
                result = self._error_content({'status': 'invalid_input', 'fields': [list(e['loc']) for e in exc.errors()]})
            except (ValueError, OSError) as exc:
                # Do not echo paths, source text, credentials or database queries.
                value = {'status': 'rejected', 'error_type': type(exc).__name__}
                if isinstance(exc, ValueError):
                    value['message'] = str(exc)
                result = self._error_content(value)
            except Exception:
                result = self._error_content({'status': 'failed', 'message': '同步失败；数据库事务已回滚，请检查本地服务'})
        else:
            return {**response, 'error': {'code': -32601, 'message': 'Method not found'}}
        return {**response, 'result': result}


async def run(args):
    import models
    await Tortoise.init(db_url=settings.DATABASE_URL,
                        modules={'models': [f'models.{name}' for name in models.__all__] + (['auth.models'] if settings.AUTH_ENABLED else [])}, use_tz=True, timezone=settings.TIMEZONE)
    try:
        # Only additive missing tables; no seeds, migrations, analysis or background jobs.
        if not settings.AUTH_ENABLED:
            from services.schema_compat import ensure_chapter_screenplay_schema
            await ensure_chapter_screenplay_schema()
            await Tortoise.generate_schemas(safe=True)
        try:
            from services.system_settings import sync_runtime_system_settings
            await sync_runtime_system_settings()
        except Exception:
            logging.getLogger(__name__).debug('Runtime system settings table unavailable; using env defaults')
        access = LocalMcpAccess(args.app_url) if settings.AUTH_ENABLED else None
        server = MCPServer(WorkSync(args.allow_root.resolve(strict=True), Path(settings.MEDIA_PATH).resolve(), args.app_url), access)
        while line := await asyncio.to_thread(sys.stdin.buffer.readline):
            try:
                message = json.loads(line)
            except (ValueError, UnicodeError):
                response = {'jsonrpc': '2.0', 'id': None, 'error': {'code': -32700, 'message': 'Parse error'}}
            else:
                response = await server.handle(message)
            if response is not None:
                print(json.dumps(response, ensure_ascii=False), flush=True)
    finally:
        await Tortoise.close_connections()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--allow-root', type=Path, required=True, help='Only read/write package directories beneath this root')
    parser.add_argument('--app-url', default='http://localhost:3000', help='Browser URL of the local NovelVids frontend')
    args = parser.parse_args()
    logging.basicConfig(stream=sys.stderr, level=logging.WARNING)
    try:
        asyncio.run(run(args))
    except Exception as exc:
        print(f'MCP startup failed: {type(exc).__name__}', file=sys.stderr)
        sys.exit(1)


if __name__ == '__main__':
    main()
