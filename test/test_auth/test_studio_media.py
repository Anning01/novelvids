import asyncio
import base64
from datetime import datetime, timedelta, timezone
from hashlib import md5
import json
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi import FastAPI
from api.platform import developer_router
from auth.deps import AuthContext
from auth.models import StudioMediaLease, Team, TeamMember, User
from config import settings
from models.config import AiModelConfig
from services.oss.temporary import TemporaryBucket
from services.platform.access import create_key
from services.platform.temporary_media import expire_uploads
from test.test_auth import issue_test_session

PUT_HEADERS = {"content-type":"image/png", "content-length":"8", "content-md5":"bW9jay1jaGVja3N1bS0wMA==",
               "x-oss-object-acl":"private", "x-oss-forbid-overwrite":"true"}


@pytest.mark.skipif(not settings.AUTH_ENABLED, reason="requires authenticated user")
async def test_reference_upload_policy_prefers_local_for_studio_storage(client, monkeypatch):
    from unittest.mock import Mock

    user = await User.create(username="reference-upload-owner", password_hash="!")
    team = await Team.create(name="参考素材团队")
    await TeamMember.create(team=team, user=user, role="creator")
    headers = {"Authorization": "Bearer " + await issue_test_session(user.username), "X-Team-Id": str(team.id)}
    platform = await AiModelConfig.create(name="平台模型", model="nv-1", task_type=2,
        base_url="https://platform.example/v1", api_key="test", api_protocol="novelvids", is_active=True)
    custom = await AiModelConfig.create(name="自有模型", model="custom", task_type=4,
        base_url="https://custom.example/v1", api_key="test", is_active=True)
    oss = Mock(enabled=True)
    oss.name = "legacy-oss"
    oss.sign_form_upload.return_value = {"url": "https://legacy.example/upload", "fields": {}}
    oss.public_url.return_value = "https://legacy.example/reference.png"
    monkeypatch.setattr("api.file.oss", oss)
    monkeypatch.setattr(settings, "STUDIO_PLATFORM_BASE_URL", "")
    monkeypatch.setattr(settings, "STUDIO_PLATFORM_API_KEY", "")

    async def policy(**params):
        response = await client.get("/api/file/upload-policy", headers=headers,
            params={"filename": "reference.png", "content_type": "image/png", **params})
        return response.json()["data"]["direct"]

    assert await policy(model_config_id=platform.id) is False
    assert await policy(model_config_id=custom.id) is False
    monkeypatch.setattr(settings, "STUDIO_PLATFORM_BASE_URL", "https://platform.example/v1")
    monkeypatch.setattr(settings, "STUDIO_PLATFORM_API_KEY", "nv_test")
    assert await policy(model_config_id=custom.id) is False
    assert await policy() is False


@pytest.mark.parametrize("method,ttl,headers,expected", [
    ("GET",172800,{},"82bb3075ecd6b81faf65a9433b32dacdfeca8173cc849cabae61d637d23f28a1"),
    ("PUT",600,PUT_HEADERS,"8acb0c7a2f6232d1953bcd761f9820c8c480da3922c617c9fb0ebf02a21237ae"),
    ("DELETE",60,{},"2657de0d99176cc8aebeacc501b0bd5d7cf1c472e3420efadd923334e9036359"),
])
def test_v4_presign_matches_official_aliyun_sdk_vectors(method,ttl,headers,expected):
    # Expected signatures generated with Alibaba Cloud OSS Python SDK v2, SignerV4.
    bucket=TemporaryBucket("example-bucket","cn-hangzhou","test-id","test-secret")
    query=parse_qs(urlsplit(bucket.sign(method,"studio-temporary/v1/7/test.png",
        datetime(2026,1,1,tzinfo=timezone.utc),ttl,headers)).query)
    assert query["x-oss-signature"] == [expected] and query["x-oss-expires"] == [str(ttl)]


@pytest.mark.skipif(not settings.AUTH_ENABLED,reason="requires authenticated user")
async def test_legacy_studio_key_uploads_directly_and_reclaims_expired_leases(monkeypatch,tmp_path):
    app=FastAPI()
    app.include_router(developer_router, prefix="/v1")
    route="/v1/studio/media-lease"
    assert route not in app.openapi()["paths"]
    user=await User.create(username="media-key-owner",password_hash="!")
    team=await Team.create(name="媒体团队")
    member=await TeamMember.create(team=team,user=user,role="creator")
    ctx=AuthContext(user=user,team_id=team.id,membership=member)
    general=(await create_key(ctx,"external"))["key"]
    key=(await create_key(ctx,"workspace",studio=True))["key"]
    content=b"local file content"
    check64=base64.b64encode(md5(content,usedforsecurity=False).digest()).decode()
    for k,v in {"STUDIO_PLATFORM_BASE_URL":"https://platform.example/v1","STUDIO_PLATFORM_API_KEY":key,
        "STUDIO_TEMP_BUCKET":"example-bucket","STUDIO_TEMP_REGION":"cn-hangzhou","OSS_ACCESS_KEY_ID":"test-id",
        "OSS_ACCESS_KEY_SECRET":"test-secret","MEDIA_PATH":str(tmp_path/"media"),"STUDIO_MEDIA_CACHE_PATH":str(tmp_path/"cache"),
        "DEPLOYMENT_ROLE":"studio"}.items():
        monkeypatch.setattr(settings,k,v)
    orig=httpx.AsyncClient
    backend=httpx.ASGITransport(app=app)
    async with orig(transport=backend,base_url="https://platform.example") as api:
        assert (await api.post(route,headers={"Authorization":"Bearer "+general},json={"content_type":"image/png",
            "byte_length":len(content),"content_md5":check64})).status_code==403
    objects={}
    posts=[]
    async def dispatch(req):
        if req.url.host=="platform.example":
            assert req.method=="POST" and req.url.path==route
            data=json.loads(await req.aread())
            assert data=={"content_md5":check64,"content_type":"image/png","byte_length":len(content)}
            assert req.headers["Authorization"]=="Bearer "+key
            posts.append(data)
            return await backend.handle_async_request(req)
        assert req.url.host=="example-bucket.oss-cn-hangzhou.aliyuncs.com" and "authorization" not in req.headers
        if req.method=="PUT":
            assert req.headers["x-oss-object-acl"]=="private" and req.headers["content-md5"]==check64
            assert int(req.headers["content-length"])==len(content) and req.url.params["x-oss-expires"]=="600"
            objects[req.url.path]=await req.aread()
            return httpx.Response(200)
        if req.method=="DELETE":
            objects.pop(req.url.path,None)
            return httpx.Response(204)
        assert req.method=="GET" and req.headers["range"]=="bytes=0-0"
        return httpx.Response(206 if req.url.path in objects else 404,content=b"x")
    monkeypatch.setattr(httpx,"AsyncClient",lambda *a,**kw: orig(*a,**kw,transport=httpx.MockTransport(dispatch)))
    # Exercise signed URLs issued to older workstations by the bundled platform.
    async with httpx.AsyncClient(base_url="https://platform.example") as http:
        async def upload():
            reply = await http.post(route, headers={"Authorization": "Bearer " + key},
                json={"content_md5": check64, "content_type": "image/png", "byte_length": len(content)})
            reply.raise_for_status()
            ticket = reply.json()
            assert parse_qs(urlsplit(ticket["read_url"]).query)["x-oss-expires"] == ["172800"]
            uploaded = await http.put(ticket["upload_url"], headers=ticket["headers"], content=content)
            uploaded.raise_for_status()
            return ticket["read_url"]

        first = await upload()
        second = await upload()
        assert first != second and len(posts) == 2
        assert list(objects.values()) == [content, content]
        assert (await http.get(first, headers={"Range": "bytes=0-0"})).status_code == 206
        await StudioMediaLease.filter(object_key=urlsplit(first).path.lstrip("/")).update(
            expires_epoch=int(datetime.now(timezone.utc).timestamp()) - 1)
        await expire_uploads()
        assert (await http.get(first, headers={"Range": "bytes=0-0"})).status_code == 404
        assert objects[urlsplit(second).path] == content


async def test_expiry_retries_storage_failure_without_deleting_other_objects(monkeypatch):
    from services.platform import temporary_media
    from unittest.mock import Mock
    monkeypatch.setattr(temporary_media, "bucket_config",lambda: TemporaryBucket("example-bucket","cn-hangzhou","test-id","test-secret"))
    now=datetime.now(timezone.utc)
    async def lease(name,expiry):
        return await StudioMediaLease.create(team_id=99, bucket="example-bucket",region="cn-hangzhou",
            object_key="studio-temporary/v1/99/"+name, byte_length=123, expires_epoch=int(expiry.timestamp()))
    past=await lease("expired.png",now-timedelta(seconds=1))
    future=await lease("recent.png",now+timedelta(hours=1))
    orig=httpx.AsyncClient
    storage=Mock(return_value=httpx.Response(503))
    monkeypatch.setattr(httpx,"AsyncClient",lambda **kw:orig(**kw,transport=httpx.MockTransport(storage)))
    await expire_uploads()
    await past.refresh_from_db()
    assert past.retry_epoch > int(now.timestamp()) and await StudioMediaLease.filter(id=future.id).exists()
    storage.assert_called_once()
    await expire_uploads()
    storage.assert_called_once()
    await StudioMediaLease.filter(id=past.id).update(retry_epoch=int(now.timestamp()))
    storage.return_value=httpx.Response(404)
    await expire_uploads()
    assert not await StudioMediaLease.filter(id=past.id).exists() and await StudioMediaLease.filter(id=future.id).exists()


@pytest.mark.parametrize("query", ["x-oss-signature=private-read-permission", "token=source-token", "signature=signed-put"])
def test_signed_query_is_not_written_to_http_log(query):
    import logging
    from services.oss.temporary import redact_signed_urls
    url=httpx.URL("https://bucket.example/file?" + query)
    record=logging.LogRecord("httpx", logging.INFO, "", 0, "HTTP Request: %s %s", ("GET",url),None)
    assert redact_signed_urls(record)
    assert record.getMessage()=="HTTP Request: GET https://bucket.example/file"


async def test_direct_image_model_forwards_inline_without_platform_upload(monkeypatch):
    from unittest.mock import AsyncMock
    from services.image_generation.gateway import generate_images
    from services.oss import studio_client as local
    reader=AsyncMock()
    reader.resolve.return_value="https://example.invalid/signed-file.png"
    monkeypatch.setattr(local,"studio_client",lambda *a,**kw:reader)
    original=httpx.AsyncClient
    def vendor(req):
        body=json.loads(req.content)
        assert body['image']==["data:image/png;base64,YQ=="]
        return httpx.Response(200,json={"data":[{"url":"https://example.invalid/result.png"}]})
    monkeypatch.setattr(httpx,"AsyncClient",lambda **kw:original(**kw,transport=httpx.MockTransport(vendor)))
    results=await generate_images(base_url="https://example.invalid/v3",api_key="custom-test",model="model",prompt="test",
        api_protocol="volcengine_ark",extra_body={"image":["data:image/png;base64,YQ=="]})
    assert results[0].url.endswith("/result.png")
    reader.resolve.assert_not_awaited()


@pytest.mark.parametrize("use_oss", [False, True])
async def test_cat_upload_accepts_only_matching_oss_tickets(tmp_path, monkeypatch, use_oss):
    from services.oss.studio_client import StudioMediaClient
    monkeypatch.setattr(settings, "MEDIA_PATH", str(tmp_path/"projects"))
    monkeypatch.setattr(settings, "STUDIO_MEDIA_CACHE_PATH", str(tmp_path/"cache"))
    root = tmp_path/"projects"
    root.mkdir()
    (root/"frame.png").write_bytes(b"frame")
    (root/"novel.txt").write_text("private novel")
    key = "1/" + "a"*32 + ".png"
    ref = "https://cat-media.invalid/studio-temporary/v1/"+key
    put = ("https://bucket.oss-cn-guangzhou.aliyuncs.com/studio-temporary/v1/" if use_oss
           else "https://cat.example/v1/media/temporary/")+key+"?signature=test"
    sent = []
    def dispatch(req):
        sent.append(req.method)
        if req.method == "POST":
            assert req.url.host == "cat.example"
            assert json.loads(req.content)["byte_length"] == 5
            return httpx.Response(200, json={"media_ref":ref, "upload_url":put,
                "headers":{"content-type":"image/png"}, "expires_at":4102444800})
        assert req.method == "PUT" and str(req.url) == put
        assert "authorization" not in req.headers and req.content == b"frame"
        return httpx.Response(204)
    orig = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: orig(transport=httpx.MockTransport(dispatch), **kw))
    client = StudioMediaClient("https://cat.example/v1", "nv_test", 1)
    from services.video.base import VideoProviderError
    with pytest.raises(VideoProviderError):
        await client.resolve("/media/novel.txt")
    assert await client.resolve(ref) == ref
    if not use_oss:
        with pytest.raises(VideoProviderError, match="OSS"):
            await client.resolve("/media/frame.png")
        assert sent == ["POST"]
        return
    assert await client.resolve("/media/frame.png") == ref
    assert await client.resolve("/media/frame.png") == ref
    assert sent == ["POST", "PUT"] and (root/"novel.txt").exists()


@pytest.mark.parametrize(("mime", "extension"), [
    ("image/png", "png"), ("video/mp4", "mp4"), ("audio/mp3", "mp3"),
])
async def test_cat_uploads_media_once_and_renews_expired_reference(tmp_path, monkeypatch, mime, extension):
    from services.oss.studio_client import StudioMediaClient

    monkeypatch.setattr(settings, "STUDIO_MEDIA_CACHE_PATH", str(tmp_path / "cache"))
    client = StudioMediaClient("https://cat.example/v1", "nv_test", 1)
    content = b"reference" * 160_000
    uri = f"data:{mime};base64," + base64.b64encode(content).decode()
    calls = []
    refs = []
    puts = []

    def dispatch(request):
        calls.append(request.method)
        if request.method == "POST":
            assert request.url.path == "/v1/media/uploads"
            assert request.headers["authorization"] == "Bearer nv_test"
            assert json.loads(request.content) == {
                "byte_length": len(content),
                "content_type": "audio/mpeg" if extension == "mp3" else mime,
                "content_md5": base64.b64encode(md5(content, usedforsecurity=False).digest()).decode(),
            }
            key = f"studio-temporary/v1/1/{len(refs):032x}.{extension}"
            refs.append("https://cat-media.invalid/" + key)
            puts.append("https://example.oss-cn-guangzhou.aliyuncs.com/" + key + "?write=1")
            return httpx.Response(200, json={"upload_url": puts[-1], "media_ref": refs[-1],
                                            "headers": {}, "expires_at": 4102444800})
        assert request.method == "PUT" and str(request.url) == puts[-1]
        assert request.content == content and "authorization" not in request.headers
        return httpx.Response(204)

    original = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: original(transport=httpx.MockTransport(dispatch), **kw))
    results = await asyncio.gather(client.resolve(uri), client.resolve(uri))
    assert results == [refs[0], refs[0]]
    assert await client.resolve(refs[0]) == refs[0]
    assert calls == ["POST", "PUT"]
    cache, = client.directory.glob("*.json")
    cached = json.loads(cache.read_text())
    cached["expires_at"] = 0
    cache.write_text(json.dumps(cached))
    assert await client.resolve(uri) == refs[1]
    assert refs[1] != refs[0] and calls == ["POST", "PUT", "POST", "PUT"]
    # Old workstations may have cached a signed read URL with time left on its lease.
    cache.write_text(json.dumps({"url": puts[0].partition("?")[0] + "?read=1", "expires_at": 4102444800}))
    assert await client.resolve(uri) == refs[2]
    assert calls[-2:] == ["POST", "PUT"]


async def test_remote_reference_is_downloaded_then_uploaded_without_forwarding_credentials(tmp_path, monkeypatch):
    from services.oss.studio_client import StudioMediaClient

    monkeypatch.setattr(settings, "STUDIO_MEDIA_CACHE_PATH", str(tmp_path / "cache"))
    client = StudioMediaClient("https://cat.example/v1", "nv_test", 1)
    ref_key = "studio-temporary/v1/1/" + "f" * 32 + ".mp4"
    ref = "https://cat-media.invalid/" + ref_key
    calls = []

    def dispatch(request):
        calls.append(request.method)
        if request.method == "GET":
            assert "authorization" not in request.headers
            if request.url.path == "/redirect":
                return httpx.Response(302, headers={"location": "/clip"})
            return httpx.Response(200, content=b"video", headers={"content-type": "video/mp4"})
        if request.method == "POST":
            assert request.url.path == "/v1/media/uploads"
            assert json.loads(request.content)["content_type"] == "video/mp4"
            return httpx.Response(200, json={"upload_url": "https://bucket.oss-cn-hangzhou.aliyuncs.com/" + ref_key,
                "media_ref": ref, "headers": {}, "expires_at": 4102444800})
        assert request.method == "PUT" and request.content == b"video" and "authorization" not in request.headers
        return httpx.Response(204)

    original = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: original(transport=httpx.MockTransport(dispatch), **kw))
    assert await client.resolve("https://8.8.8.8/redirect") == ref
    assert calls == ["GET", "GET", "POST", "PUT"]


@pytest.mark.parametrize("status", ["legacy", "put_failed"])
async def test_cat_requires_successful_upload_and_private_ref(tmp_path, monkeypatch, status):
    from services.oss.studio_client import StudioMediaClient
    from services.video.base import VideoProviderError
    monkeypatch.setattr(settings, "STUDIO_MEDIA_CACHE_PATH", str(tmp_path / "cache"))
    client = StudioMediaClient("https://cat.example/v1", "nv_test", 1)
    key = "studio-temporary/v1/1/" + "a" * 32 + ".png"
    put = "https://bucket.oss-cn-hangzhou.aliyuncs.com/" + key
    ref = {"read_url": put + "?read=1"} if status == "legacy" else {"media_ref": "https://cat-media.invalid/" + key}
    calls = []
    def dispatch(request):
        calls.append(request.method)
        if request.method == "POST":
            return httpx.Response(200, json={"upload_url": put, "headers": {}, "expires_at": 4102444800, **ref})
        return httpx.Response(503)
    original = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: original(transport=httpx.MockTransport(dispatch), **kw))
    with pytest.raises(VideoProviderError):
        await client.resolve("data:image/png;base64,YQ==")
    assert calls == (["POST"] if status == "legacy" else ["POST", "PUT", "PUT", "PUT"])
    assert not list(client.directory.glob("*.json"))


@pytest.mark.parametrize("base", [
    "https://cat.example/workspace", "https://cat.example/workspace/v1/",
    "https://cat.example/workspace/v1/api/v3/auc/bigmodel",
    "https://cat.example/workspace/api/v3/contents/generations/tasks",
    "https://cat.example/workspace/v2/video_generation",
    "https://cat.example/workspace/api/v1/services/aigc/video-generation/video-synthesis",
])
def test_native_cat_models_upload_at_the_same_api_root(base):
    from services.oss.studio_client import cat_api_base_url
    assert cat_api_base_url(base) == "https://cat.example/workspace/v1"

@pytest.mark.parametrize("redirect", [False, True])
async def test_private_remote_reference_never_reaches_storage(monkeypatch, tmp_path, redirect):
    from services.oss.studio_client import StudioMediaClient
    from services.video.base import VideoProviderError

    monkeypatch.setattr(settings, "STUDIO_MEDIA_CACHE_PATH", str(tmp_path / "cache"))
    client = StudioMediaClient("https://cat.example/v1", "nv_test", 1)
    calls = []
    def dispatch(request):
        calls.append((request.method, request.url.host))
        return httpx.Response(302, headers={"location": "https://127.0.0.1/video.mp4"})

    original = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: original(transport=httpx.MockTransport(dispatch), **kw))
    with pytest.raises(VideoProviderError, match="远程参考素材读取失败"):
        await client.resolve("https://8.8.8.8/start" if redirect else "https://127.0.0.1/video.mp4")
    assert calls == ([("GET", "8.8.8.8")] if redirect else [])


@pytest.mark.parametrize("kind", ["image", "video"])
@pytest.mark.parametrize("failure", [None, "lease", "upload", "missing_ref", "disk_ticket", "different_object"])
async def test_cat_generation_sends_only_uploaded_references(tmp_path, monkeypatch, kind, failure):
    from services.image_generation.gateway import generate_images, ImageGenerationError
    from services.video.base import VideoProviderError
    from services.video.unified import UnifiedVideoGenerator

    root = tmp_path / "media"
    root.mkdir()
    monkeypatch.setattr(settings, "MEDIA_PATH", str(root))
    monkeypatch.setattr(settings, "STUDIO_MEDIA_CACHE_PATH", str(tmp_path / "cache"))
    monkeypatch.setattr(settings, "DEPLOYMENT_ROLE", "studio")
    local_image = b"x" * (1024**2 + 1)
    (root / "second.png").write_bytes(local_image)
    public = "https://8.8.8.8/reference.png"
    images = ["data:image/png;base64,YQ==", public, "/media/second.png"]
    media = [("image/png", b"a"), ("image/png", b"public"), ("image/png", local_image)]
    if kind == "video":
        media.extend([("video/mp4", b"video"), ("audio/mpeg", b"audio")])

    refs, uploads, submissions = [], [], []
    def dispatch(request):
        if request.method == "GET" and request.url.host == "8.8.8.8":
            assert "authorization" not in request.headers
            return httpx.Response(200, headers={"content-type": "image/png"}, content=b"public")
        if request.url.path == "/v1/openapi.json":
            pytest.fail("Cat generation must not infer inline support from the ticket schema")
        if request.url.path == "/v1/media/uploads":
            index = len(uploads)
            mime, content = media[index]
            assert request.headers["authorization"] == "Bearer nv_test"
            assert json.loads(request.content) == {
                "byte_length": len(content), "content_type": mime,
                "content_md5": base64.b64encode(md5(content, usedforsecurity=False).digest()).decode(),
            }
            extension = {"image/png":"png", "audio/mpeg":"mp3", "video/mp4":"mp4"}[mime]
            key = f"studio-temporary/v1/1/{index:032x}.{extension}"
            ref = "https://cat-media.invalid/" + key
            put = "https://test-bucket.oss-cn-guangzhou.aliyuncs.com/" + key
            refs.append(ref)
            if index == 1 and failure == "lease":
                return httpx.Response(503)
            ticket = {"upload_url": put + "?write=test", "headers": {"content-type": mime},
                      "media_ref": ref, "expires_at": 4102444800}
            if index == 1 and failure == "disk_ticket":
                ticket["upload_url"] = "https://cat.example/v1/media/temporary/" + key.split("/", 2)[2]
            if index == 1 and failure == "different_object":
                ticket["upload_url"] = put.replace("/v1/1/", "/v1/2/")
            if index == 1 and failure == "missing_ref":
                del ticket["media_ref"]
                ticket["read_url"] = put + "?read=test"
            return httpx.Response(200, json=ticket)
        if request.method == "PUT":
            assert request.url.host == "test-bucket.oss-cn-guangzhou.aliyuncs.com"
            assert "authorization" not in request.headers
            assert request.content == media[len(refs) - 1][1]
            uploads.append(request.content)
            return httpx.Response(503 if failure == "upload" and len(refs) == 2 else 204)
        assert request.url.path == ("/v1/images/generations" if kind == "image" else "/v1/videos")
        submissions.append(request.content)
        assert request.headers["content-type"] == "application/json"
        assert b"data:" not in request.content and len(request.content) < 1024**2
        body = json.loads(request.content)
        expected = refs
        if kind == "image":
            assert body["image"] == expected
            return httpx.Response(200, json={"data":[{"url":"https://cdn.example/result.png"}]})
        assert [ref["url"] for ref in body["references"]] == expected
        assert [ref["type"] for ref in body["references"]] == ["image"] * 3 + ["video", "audio"]
        return httpx.Response(200, json={"id":"video-task"})

    original = httpx.AsyncClient
    def mock_client(**kwargs):
        kwargs["transport"] = httpx.MockTransport(dispatch)
        return original(**kwargs)
    monkeypatch.setattr(httpx, "AsyncClient", mock_client)
    config = dict(api_protocol="novelvids", base_url="https://cat.example/v1", api_key="nv_test", model="nv-test")
    if kind == "image":
        submit = generate_images(**config, prompt="test", extra_body={"image": images})
    else:
        generator = UnifiedVideoGenerator(AiModelConfig(**config, video_model_type="seedance_2"))
        submit = generator.submit(prompt="test", reference_images=images,
            reference_videos=["data:video/mp4;base64,dmlkZW8="], reference_audios=["data:audio/mp3;base64,YXVkaW8="])
    if failure:
        with pytest.raises(ImageGenerationError if kind == "image" else VideoProviderError) as caught:
            await submit
        assert not caught.value.submission_uncertain
        assert len(refs) == (4 if failure == "lease" else 2)
        assert len(uploads) == (4 if failure == "upload" else 1)
        assert not submissions
    else:
        await submit
        assert len(uploads) == len(media) and len(submissions) == 1


async def test_local_reference_read_error_precedes_generation(monkeypatch, tmp_path):
    from services.image_generation.gateway import ImageGenerationError, generate_images
    from services.oss import studio_client
    def fail_read(*args):
        raise OSError("private file name")
    monkeypatch.setattr(studio_client, "retain_original", fail_read)
    monkeypatch.setattr(settings, "STUDIO_MEDIA_CACHE_PATH", str(tmp_path / "cache"))
    monkeypatch.setattr(httpx.AsyncClient, "post", lambda *a, **kw: pytest.fail("unexpected POST"))
    with pytest.raises(ImageGenerationError) as error:
        await generate_images(api_protocol="novelvids", base_url="https://cat.example/v1", api_key="nv_test",
                              model="nv-test", prompt="test", extra_body={"image":["/media/frame.png"]})
    assert not error.value.submission_uncertain
    assert "private file name" not in str(error.value)


@pytest.mark.parametrize("scenario", ["conflict", "denied", "ticket_retry", "cancel", "invalid"])
async def test_upload_retry_boundaries(tmp_path, monkeypatch, scenario):
    from services.oss.studio_client import StudioMediaClient
    from services.video.base import VideoProviderError

    monkeypatch.setattr(settings, "STUDIO_MEDIA_CACHE_PATH", str(tmp_path / "cache"))
    client = StudioMediaClient("https://cat.example/v1", "nv_test", 1)
    calls, refs = [], []

    def dispatch(request):
        calls.append(request.method)
        if request.method == "POST":
            if scenario == "ticket_retry" and len(calls) == 1:
                raise httpx.ConnectTimeout("secret")
            if scenario == "invalid":
                return httpx.Response(200, text="secret")
            key = f"studio-temporary/v1/1/{len(refs):032x}.png"
            refs.append("https://cat-media.invalid/" + key)
            return httpx.Response(200, json={"upload_url": "http://localhost/" + key,
                "media_ref": refs[-1], "headers": {}, "expires_at": 4102444800})
        assert request.content == b"a" and refs[-1].endswith(request.url.path)
        if scenario == "conflict" and len(calls) == 2:
            raise httpx.RemoteProtocolError("secret")
        if scenario == "conflict" and len(calls) == 3:
            return httpx.Response(409)
        if scenario == "cancel":
            raise asyncio.CancelledError()
        return httpx.Response(403 if scenario == "denied" else 200)

    original = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: original(transport=httpx.MockTransport(dispatch), **kw))
    pending = client.resolve("data:image/png;base64,YQ==")
    if scenario in {"conflict", "ticket_retry"}:
        assert await pending == refs[-1]
        assert calls == (["POST", "PUT", "PUT", "POST", "PUT"] if scenario == "conflict" else ["POST", "POST", "PUT"])
    else:
        with pytest.raises(asyncio.CancelledError if scenario == "cancel" else VideoProviderError) as caught:
            await pending
        assert "secret" not in str(caught.value)
        assert calls == (["POST"] if scenario == "invalid" else ["POST", "PUT"])
        assert not list(client.directory.glob("*.json"))
