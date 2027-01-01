import json
import os
from pathlib import Path
import time

import httpx
import pytest

from config import settings
from controllers.novel import novel_controller
from models.ai_task import AiTask
from models.asset import Asset
from models.chapter import Chapter
from models.config import AiModelConfig
from models.novel import Novel
from models.scene import Scene
from models.usage_record import ModelUsageRecord
from models.video import Video
from services.creative_deletion import delete_video
from services.deleted_media import drain_media_deletions, sweep_expired_local_media
from services.image_generation.gateway import _parse_images
from services.oss.base import OSSProvider, configure_oss_from_raw, oss, should_keep_cat_media_local
from services.oss.studio_client import StudioMediaClient
from utils.enums import AiTaskTypeEnum, AssetTypeEnum, TaskStatusEnum


class _FakeCloudOSS(OSSProvider):
    name = "aliyun"

    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}

    @property
    def enabled(self) -> bool:
        return True

    def sign_form_upload(self, key: str, content_type: str, max_size: int) -> dict:
        return {"url": "https://novelvids.oss-cn-guangzhou.aliyuncs.com", "fields": {"key": key}}

    def public_url(self, key: str) -> str:
        return f"https://novelvids.oss-cn-guangzhou.aliyuncs.com/{key}"

    async def put_bytes(self, key: str, data: bytes, content_type: str, *, cache_control: str | None = None) -> None:
        self.objects[key] = data

    async def put_file(self, key: str, source: Path, content_type: str) -> None:
        self.objects[key] = source.read_bytes()

    async def download_to_file(self, key: str, destination: Path) -> None:
        destination.write_bytes(self.objects[key])

    async def delete(self, key: str) -> None:
        self.objects.pop(key, None)


def test_should_keep_cat_media_local_respects_system_settings_cloud_storage():
    prev_delegate = oss.delegate
    prev_direct = oss.studio_direct_enabled
    try:
        configure_oss_from_raw({"storage_driver": "local"})
        assert should_keep_cat_media_local(True) is True
        assert should_keep_cat_media_local(False) is False

        oss.set_delegate(_FakeCloudOSS(), studio_direct=True)
        assert should_keep_cat_media_local(True) is False
        parsed = _parse_images(
            {"data": [{"url": "https://cdn.example/out.png"}]},
            keep_local=should_keep_cat_media_local(True),
        )
        assert parsed[0].keep_local is False
    finally:
        oss.set_delegate(prev_delegate, studio_direct=prev_direct)


@pytest.mark.asyncio
async def test_upload_policy_uses_direct_oss_for_platform_models_when_system_oss_enabled(client, editor_headers, monkeypatch):
    prev_delegate = oss.delegate
    prev_direct = oss.studio_direct_enabled
    fake_oss = _FakeCloudOSS()
    oss.set_delegate(fake_oss, studio_direct=True)
    monkeypatch.setattr(settings, "DEPLOYMENT_ROLE", "studio")
    monkeypatch.setattr(settings, "STUDIO_PLATFORM_BASE_URL", "https://cat.example/v1")
    monkeypatch.setattr(settings, "STUDIO_PLATFORM_API_KEY", "nv_test_key")
    try:
        platform_cfg = await AiModelConfig.create(
            name="CatAPI 生图",
            model="nv-img",
            task_type=AiTaskTypeEnum.reference_image.value,
            base_url="https://cat.example/v1",
            api_key="nv_test_key",
            api_protocol="novelvids",
            is_active=True,
        )
        resp = await client.get(
            "/api/file/upload-policy",
            headers=editor_headers,
            params={
                "filename": "ref.png",
                "content_type": "image/png",
                "model_config_id": platform_cfg.id,
            },
        )
        assert resp.status_code == 200
        assert resp.json()["data"]["direct"] is True
        assert resp.json()["data"]["key"].startswith("uploads/")
    finally:
        oss.set_delegate(prev_delegate, studio_direct=prev_direct)


@pytest.mark.asyncio
async def test_studio_media_client_resolves_oss_object_keys_via_internal_download(monkeypatch, tmp_path):
    prev_delegate = oss.delegate
    prev_direct = oss.studio_direct_enabled
    fake_oss = _FakeCloudOSS()
    fake_oss.objects["uploads/7/20261229/hero.png"] = b"PNG_FROM_OSS"
    oss.set_delegate(fake_oss, studio_direct=True)
    monkeypatch.setattr(settings, "MEDIA_PATH", str(tmp_path / "media"))
    monkeypatch.setattr(settings, "STUDIO_MEDIA_CACHE_PATH", str(tmp_path / "studio-cache"))

    ref_key = "studio-temporary/v1/7/" + "c" * 32 + ".png"
    private_ref = "https://cat-media.invalid/" + ref_key
    uploaded_payloads: list[bytes] = []

    def dispatch(req: httpx.Request) -> httpx.Response:
        if req.method == "POST" and req.url.path == "/v1/media/uploads":
            return httpx.Response(200, json={
                "upload_url": f"https://bucket.oss-cn-guangzhou.aliyuncs.com/{ref_key}?sig=1",
                "media_ref": private_ref,
                "headers": {"content-type": "image/png"},
                "expires_at": 4102444800,
            })
        if req.method == "PUT":
            uploaded_payloads.append(req.content)
            return httpx.Response(204)
        raise AssertionError(f"Unexpected HTTP call: {req.method} {req.url}")

    orig_client = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: orig_client(**kw, transport=httpx.MockTransport(dispatch)))
    try:
        studio = StudioMediaClient("https://cat.example/v1", "nv_key", 7)
        resolved = await studio.resolve("uploads/7/20261229/hero.png")
        assert resolved == private_ref
        assert uploaded_payloads == [b"PNG_FROM_OSS"]
    finally:
        oss.set_delegate(prev_delegate, studio_direct=prev_direct)


@pytest.mark.asyncio
async def test_delete_video_and_delete_project_reclaim_physical_files_even_with_aitask_history(monkeypatch, tmp_path):
    media_root = tmp_path / "media"
    (media_root / "videos").mkdir(parents=True)
    (media_root / "assets").mkdir(parents=True)
    (media_root / "covers").mkdir(parents=True)
    monkeypatch.setattr(settings, "MEDIA_PATH", str(media_root))

    prev_delegate = oss.delegate
    prev_direct = oss.studio_direct_enabled
    configure_oss_from_raw({"storage_driver": "local"})
    try:
        project = await Novel.create(name="待删媒体回收剧", cover="/media/covers/p1.png", team_id=3)
        chapter = await Chapter.create(novel=project, number=1, name="第一集", content="正文")
        scene = await Scene.create(chapter=chapter, sequence=1, description="镜头")

        v1_file = media_root / "videos" / "901.mp4"
        v2_file = media_root / "videos" / "902.mp4"
        asset_main = media_root / "assets" / "501.png"
        asset_candidate = media_root / "assets" / "501_candidate2.png"
        cover_file = media_root / "covers" / "p1.png"
        for f in (v1_file, v2_file, asset_main, asset_candidate, cover_file):
            f.write_bytes(b"media-bytes")

        v1 = await Video.create(id=901, scene=scene, model_type=1, status=TaskStatusEnum.completed.value, url="/media/videos/901.mp4")
        v2 = await Video.create(
            id=902,
            scene=scene,
            model_type=1,
            status=TaskStatusEnum.completed.value,
            url="/media/videos/902.mp4",
            metadata={"provider_accounting": {"seconds": 5, "status": 3}, "billing_pending": False},
        )
        asset = await Asset.create(
            id=501,
            novel_id=project.id,
            asset_type=AssetTypeEnum.person.value,
            canonical_name="林舟",
            main_image="/media/assets/501.png",
        )
        # 历史已完成任务 response_data 里带有视频与未采用候选图片路径
        await AiTask.create(
            task_type=AiTaskTypeEnum.video.value,
            status=TaskStatusEnum.completed.value,
            request_params={"novel_id": project.id, "scene_id": scene.id, "video_id": v1.id},
            response_data={"url": "/media/videos/901.mp4"},
        )
        await AiTask.create(
            task_type=AiTaskTypeEnum.reference_image.value,
            status=TaskStatusEnum.completed.value,
            request_params={"novel_id": project.id, "asset_id": asset.id},
            response_data={"images": ["/media/assets/501.png", "/media/assets/501_candidate2.png"]},
        )
        ledger = await ModelUsageRecord.create(
            novel_id=project.id,
            video_id=v2.id,
            task_type=AiTaskTypeEnum.video.value,
            billing_type="video",
            model="seedance",
            cost="1.50",
        )

        # 1) 单独删除视频 v1，即使 AiTask.response_data 曾记录该 URL，物理文件也应被回收
        await delete_video(v1.id, project.id)
        await drain_media_deletions()
        assert not v1_file.exists()
        assert v2_file.exists()

        # 2) 删除整个项目：账单与外键行保留，但封面、剩余视频、资产图及候选图物理文件全部回收
        await novel_controller.remove(project.id)
        await drain_media_deletions()

        assert not v2_file.exists()
        assert not asset_main.exists()
        assert not asset_candidate.exists()
        assert not cover_file.exists()

        # 计费账本与外键目标完好无损
        assert await ModelUsageRecord.filter(id=ledger.id).exists()
        retained_v2 = await Video.get(id=v2.id)
        assert retained_v2.url is None
        assert retained_v2.metadata["provider_accounting"] == {"seconds": 5, "status": 3}
    finally:
        oss.set_delegate(prev_delegate, studio_direct=prev_direct)


@pytest.mark.asyncio
async def test_sweep_expired_local_media_cleans_studio_cache_temp_parts_and_unreferenced_root_uploads(monkeypatch, tmp_path):
    media_root = tmp_path / "media"
    cache_root = tmp_path / "studio-cache"
    media_root.mkdir(parents=True)
    cache_root.mkdir(parents=True)
    monkeypatch.setattr(settings, "MEDIA_PATH", str(media_root))
    monkeypatch.setattr(settings, "STUDIO_MEDIA_CACHE_PATH", str(cache_root))

    now_ts = time.time()
    old_ts = now_ts - 30 * 3600

    # 1) Studio 媒体缓存：过期租约与超 24h 的 originals 清理，未过期的保留
    acct = cache_root / "acct1"
    orig_dir = acct / "originals"
    orig_dir.mkdir(parents=True)
    expired_json = acct / "expired.json"
    expired_json.write_text(json.dumps({"url": "https://cat-media.invalid/1", "expires_at": int(now_ts - 10)}))
    active_json = acct / "active.json"
    active_json.write_text(json.dumps({"url": "https://cat-media.invalid/2", "expires_at": int(now_ts + 3600)}))
    stale_bin = orig_dir / ("a" * 64)
    stale_bin.write_bytes(b"old-cache")
    os.utime(stale_bin, (old_ts, old_ts))
    fresh_bin = orig_dir / ("b" * 64)
    fresh_bin.write_bytes(b"fresh-cache")

    # 2) 中断分片与临时裁剪残留：超 6h 清理，刚创建的保留
    (media_root / "videos").mkdir()
    stale_part = media_root / "videos" / ".88.mp4.part"
    stale_part.write_bytes(b"partial")
    os.utime(stale_part, (now_ts - 8 * 3600, now_ts - 8 * 3600))
    fresh_part = media_root / "videos" / ".89.mp4.part"
    fresh_part.write_bytes(b"active-download")

    # 3) 根目录 /api/file/upload 散落文件：超 24h 且无 DB 引用的清理；仍被 Asset 引用或未满 24h 的保留
    orphan_upload = media_root / "20261220120000_1a2b3c4d_帝霸前十章.txt"
    orphan_upload.write_text("章节正文")
    os.utime(orphan_upload, (old_ts, old_ts))

    referenced_upload = media_root / "20261220120000_deadbeef_角色图.png"
    referenced_upload.write_bytes(b"png")
    os.utime(referenced_upload, (old_ts, old_ts))
    project = await Novel.create(name="引用根目录图片剧")
    await Asset.create(
        novel_id=project.id,
        asset_type=AssetTypeEnum.person.value,
        canonical_name="被引角色",
        main_image=f"/media/{referenced_upload.name}",
    )

    recent_upload = media_root / "20261229170000_cafebabe_新书稿.txt"
    recent_upload.write_text("刚上传")

    stats = await sweep_expired_local_media(now_ts=now_ts)
    assert stats == {"studio_cache": 2, "temp_files": 1, "root_uploads": 1}

    assert not expired_json.exists()
    assert active_json.exists()
    assert not stale_bin.exists()
    assert fresh_bin.exists()
    assert not stale_part.exists()
    assert fresh_part.exists()
    assert not orphan_upload.exists()
    assert referenced_upload.exists()
    assert recent_upload.exists()


@pytest.mark.asyncio
async def test_migrate_local_media_to_oss_uploads_active_refs_and_derivatives_idempotently(monkeypatch, tmp_path):
    from models.chapter_export import ChapterExport
    from scripts.migrate_local_media_to_oss import _replace_refs, _target_oss_key
    from services.cover_derivatives import image_derivative_reference
    from services.video.poster import video_poster_reference

    assert _target_oss_key("/media/videos/55.mp4") == "uploads/migrated/videos/55.mp4"
    assert _target_oss_key("/media/exports/12/edited.mp4", team_id=3) == "uploads/3/exports/12/edited.mp4"
    assert video_poster_reference("uploads/migrated/videos/55.mp4", "thumbnail") == (
        "uploads/migrated/videos/posters/55-thumbnail.webp"
    )
    assert image_derivative_reference("uploads/migrated/assets/88.png", "preview") == (
        "uploads/migrated/assets/derivatives/88-preview.webp"
    )

    nested = {
        "poster_url": "/media/videos/posters/55-preview.webp",
        "clips": ["/media/videos/55.mp4", "/media/audio_references/seed.mp3"],
    }
    mapping = {
        "/media/videos/55.mp4": "uploads/migrated/videos/55.mp4",
        "/media/videos/posters/55-preview.webp": "uploads/migrated/videos/posters/55-preview.webp",
    }
    replaced, changed = _replace_refs(nested, mapping)
    assert changed is True
    assert replaced == {
        "poster_url": "uploads/migrated/videos/posters/55-preview.webp",
        "clips": ["uploads/migrated/videos/55.mp4", "/media/audio_references/seed.mp3"],
    }
    _, changed_again = _replace_refs(replaced, mapping)
    assert changed_again is False
    assert ChapterExport is not None
