import json
from types import SimpleNamespace

import pytest

from auth.deps import AuthContext
from models.ai_task import AiTask
from models.agent_operation import AgentOperation
from services.diagnostics import recent_tasks


@pytest.mark.asyncio
async def test_recent_limits_before_export_and_isolates_users_and_teams():
    params = {'user_id':4,'team_id':5,'novel_id':17,'prompt':'private-manuscript','api_key':'secret-key'}
    tasks = [await AiTask.create(task_type=6,status=4,request_params=params,
        error_message='第 5 个视频片段分析失败：增量修复 private-manuscript') for _ in range(101)]
    for user,team in [(9,5),(4,9),(4,None),(None,None)]:
        await AiTask.create(task_type=6,status=4,request_params={'user_id':user,'team_id':team})
    await AgentOperation.create(task=tasks[-1],key='diagnostic:failure',state='completed',
        result={'exception':'ValueError','file':'services/remake/gateway.py','line':120,'payload':'private-manuscript'})
    result = await recent_tasks(AuthContext(user=SimpleNamespace(id=4),team_id=5))
    assert [r['task_id'] for r in result] == [str(t.id) for t in reversed(tasks[1:])]
    assert result[0]['reason']=='validation' and result[0]['clip']==5
    assert result[0]['file']=='services/remake/gateway.py' and result[0]['line']==120
    assert 'private-manuscript' not in json.dumps(result) and 'secret-key' not in json.dumps(result)
    assert len(await recent_tasks(AuthContext(user=SimpleNamespace(id=4)))) == 1
    assert len(await recent_tasks(AuthContext())) == 1


def test_interrupted_response_is_classified_as_connection_failure():
    from services.diagnostics import failure_category
    assert failure_category('分镜生成失败: peer closed connection without sending complete message body (incomplete chunked read)') == 'connection'
    assert failure_category('分镜生成失败 (耗时 83.98s): Upstream HTTP/2 stream failed') == 'connection'
    assert failure_category('分镜生成失败 (耗时 83.98s): 模型流式连接中断，本次未扣费') == 'connection'


@pytest.mark.asyncio
@pytest.mark.parametrize("recover", [True, False])
async def test_upload_diagnostics_survive_handled_video_failure(monkeypatch, tmp_path, recover, caplog):
    import httpx
    from config import settings
    from services.ai_task_executor import current_task_id
    from services.oss.studio_client import StudioMediaClient
    from services.video.base import VideoProviderError

    task = await AiTask.create(task_type=3, status=3 if recover else 4, request_params={})
    monkeypatch.setattr(settings, "STUDIO_MEDIA_CACHE_PATH", str(tmp_path / "cache"))
    client = StudioMediaClient("https://cat.example/v1", "nv_secret", 1)
    key = "studio-temporary/v1/1/" + "a" * 32 + ".png"
    ref = "https://cat-media.invalid/" + key
    calls = []

    def dispatch(request):
        calls.append(request.method)
        if request.method == "POST":
            return httpx.Response(200, json={"media_ref": ref, "headers": {}, "expires_at": 4102444800,
                "upload_url": "http://localhost/" + key + "?signature=private-token"})
        assert request.content == b"a"
        if len(calls) == 2:
            raise httpx.WriteTimeout("private-token")
        return httpx.Response(204 if recover else 503, text="private-token")

    original = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: original(transport=httpx.MockTransport(dispatch), **kw))
    token = current_task_id.set(task.id)
    try:
        if recover:
            assert await client.resolve("data:image/png;base64,YQ==") == ref
            assert await client.resolve("data:image/png;base64,YQ==") == ref
        else:
            with pytest.raises(VideoProviderError, match="503"):
                await client.resolve("data:image/png;base64,YQ==")
    finally:
        current_task_id.reset(token)
    assert calls == ["POST", "PUT", "PUT"] + ([] if recover else ["PUT"])
    row = (await recent_tasks(AuthContext()))[0]
    assert row["upload"]["outcome"] == ("recovered" if recover else "failed")
    failures = row["upload"]["failures"]
    assert failures[0]["stage"] == "upload" and failures[0]["cause"] == "write_timeout"
    if not recover:
        assert row["reason"] == "media_upload"
        assert failures[-1]["http_status"] == 503 and failures[-1]["attempt"] == 3
    assert "private-token" not in json.dumps(row) + caplog.text


def test_upload_projection_rejects_arbitrary_stored_values():
    from services.diagnostics import failure_category
    from services.oss.upload_diagnostics import public_upload

    assert failure_category("本地参考素材直传失败") == "media_upload"
    assert public_upload({"outcome": "failed", "failures": [
        {"stage": "ticket", "cause": "http", "http_status": 403, "attempt": "private", "url": "private"},
        {"stage": "private", "cause": "http"},
        {"stage": "upload", "cause": "private"},
    ]}) == {"outcome": "failed", "failures": [{"stage": "ticket", "cause": "http", "http_status": 403}]}


def test_upload_failure_classification():
    import errno
    import socket
    import ssl
    import httpx
    from services.oss.upload_diagnostics import classify

    for error, cause in [(PermissionError(), "permission"), (FileNotFoundError(), "missing"),
                         (OSError(errno.ENOSPC, "private"), "disk_full"), (httpx.ProxyError(""), "proxy"),
                         (httpx.ReadTimeout(""), "read_timeout"), (httpx.ConnectError(""), "connect")]:
        assert classify(error) == cause
    for nested, cause in [(socket.gaierror(), "dns"), (ssl.SSLCertVerificationError(), "tls")]:
        error = httpx.ConnectError("private")
        error.__cause__ = nested
        assert classify(error) == cause
