"""Comprehensive regression suite for NovelVids MCP v2 capabilities."""
import json
from pathlib import Path
import pytest

from models.asset import Asset
from models.asset_variant import AssetVariant
from models.audio_reference import AudioReference
from models.chapter import Chapter
from models.chapter_export import ChapterExport
from models.novel import Novel
from models.remake_source import RemakeSource
from models.scene import Scene
from models.video import Video
from prompts.creation_standards import render_asset_design
from prompts.reference import (
    CHARACTER_TURNAROUND,
    GROUP_PORTRAIT,
    PROP_SINGLE_VIEW,
    SCENE_FOUR_VIEW,
)
from prompts.skill_pack import SkillSnapshot, snapshot_skills
from schemas.work_package import (
    BindProject,
    ImportEpisode,
    InsertShot,
    ListProjects,
    ListVoices,
    PackageAsset,
    ProjectChanges,
    ReadCreationStandards,
    ReadEpisode,
    ReadProject,
    RemoveAsset,
    RemoveShot,
    ReorderShots,
    Shot,
    UpdateProject,
    UpdateShot,
    UpsertAsset,
    UpsertEpisode,
    Variant,
    VisualReference,
)
from services.local_mcp.server import MCPServer
from services.local_mcp.sync import SyncConflict, WorkSync
from test.test_services.test_local_mcp import package


def _valid_prompt(kind: str = 'person', aspect_ratio: str = '16:9') -> str:
    snapshot = SkillSnapshot.model_validate(snapshot_skills())
    fields = json.loads(snapshot.read('asset_contract'))['zh'][kind]['fields']
    prose = '青石板庭院空间规模、分层陈设与冷色自然光影设定。' if not fields else ''
    return render_asset_design(
        prose,
        {field: f'具象{kind}视觉细节设定' for field in fields},
        kind,
        snapshot,
        'zh',
        aspect_ratio,
    )


async def test_web_project_discovery_binding_incremental_adoption_and_update(tmp_path):
    voice = await AudioReference.create(
        nickname='沉稳旁白',
        gender='male',
        audio_url='/media/voices/narrator.mp3',
        avatar_url='/media/voices/narrator.png',
        asset_id='voice-narrator-mcp-v2',
        source='system',
        duration=4.5,
    )
    web_novel = await Novel.create(
        name='工作台手建短剧',
        description='由网页端创建的空白/半成品项目',
        aspect_ratio='9:16',
        resolution='1080p',
        style_key='xianxia-3d',
        shot_duration_max=12,
        story_outline='原故事大纲',
    )
    ch1 = await Chapter.create(
        novel=web_novel,
        number=1,
        name='第一集：入山',
        content='小说第一章原文',
        screenplay='1-1 山门·外·日\n出场：林渊\n△ 林渊推门而入。',
    )
    hero = await Asset.create(
        novel=web_novel,
        asset_type=1,
        canonical_name='林渊',
        aliases=['小渊'],
        description='少年剑客',
        base_traits=_valid_prompt('person', '9:16'),
    )
    hero_var = await AssetVariant.create(
        asset=hero,
        name='夜行衣',
        description='潜行状态',
        base_traits=_valid_prompt('person', '9:16'),
    )
    s1 = await Scene.create(
        chapter=ch1,
        sequence=1,
        description='林渊站在山门前',
        prompt='@{林渊#夜行衣}站在山门前仰望。',
        duration=6.0,
        metadata={
            'asset_variant_ids': {str(hero.id): hero_var.id},
            'video_reference_media': [
                {
                    'type': 'video',
                    'name': '打斗参考.mp4',
                    'url': '/media/ref-fight.mp4',
                    'duration': 18.5,
                }
            ],
        },
    )
    await s1.assets.add(hero)
    await Video.create(scene=s1, model_type=1, status=3, url='/media/shot1.mp4', metadata={'selected': True})
    await ChapterExport.create(
        novel_id=web_novel.id,
        chapter_id=ch1.id,
        identity_key='mcp-v2-export-1',
        source_version='v1',
        collection_complete=True,
        media_ref='/media/exports/ep1.mp4',
    )

    service = WorkSync(tmp_path, tmp_path / 'media')

    # 1. Discover unbound Web project via list_projects & read_project(novel_id=...)
    listed = await service.list_projects(ListProjects(query='工作台手建'))
    assert len(listed['projects']) == 1
    entry = listed['projects'][0]
    assert entry['novel_id'] == web_novel.id and entry['bound'] is False
    assert entry['suggested_work_id'] == f'novel-{web_novel.id}'

    inspected = await service.read_project(ReadProject(novel_id=web_novel.id))
    assert inspected['bound'] is False
    assert inspected['project_settings']['aspect_ratio'] == '9:16'
    assert inspected['project_settings']['story_outline'] == '原故事大纲'
    assert inspected['production']['completed_videos'] == 1
    assert inspected['production']['completed_episode_exports'] == 1
    assert 'story_memory' in inspected

    # 2. Bind Web project with custom work_id (idempotent replay + conflict check)
    bind_req = BindProject(novel_id=web_novel.id, work_id='web-drama', request_id='bind-1', confirmed=True)
    bound = await service.bind_project(bind_req)
    assert bound == await service.bind_project(bind_req)
    assert bound['work_id'] == 'web-drama' and bound['bound'] is True
    assert bound['adopted'] == {'work': 1, 'episodes': 1, 'assets': 1, 'variants': 1, 'shots': 1}

    with pytest.raises(SyncConflict, match='work_already_bound'):
        await service.bind_project(
            BindProject(novel_id=web_novel.id, work_id='different-id', request_id='bind-conflict', confirmed=True)
        )

    # 3. Read bound episode with script, assets, all shots (including reference_media) & production
    ep_id = bound['episodes'][0]['episode_id']
    ep_detail = await service.read_episode(
        ReadEpisode(
            work_id='web-drama',
            episode_id=ep_id,
            include_script=True,
            include_assets=True,
            include_all_shots=True,
            include_production=True,
        )
    )
    assert '小说第一章原文' in ep_detail['episode']['source_text']
    assert '林渊推门而入' in ep_detail['episode']['screenplay']
    assert len(ep_detail['assets']) == 1
    assert len(ep_detail['exports']) == 1
    shot_info = ep_detail['shots'][0]
    assert shot_info['videos'][0]['completed'] is True
    assert shot_info['reference_media'][0]['name'] == '打斗参考.mp4'
    assert shot_info['reference_media'][0]['duration'] == 18.5

    # 4. Simulate user adding a second shot in Web UI, then re-running bind_project to adopt incrementally
    s2 = await Scene.create(chapter=ch1, sequence=2, description='工作台新增第二镜', prompt='山风吹过', duration=4.0)
    re_read = await service.read_episode(ReadEpisode(work_id='web-drama', episode_id=ep_id, include_script=True))
    assert re_read['episode']['unmapped_shot_count'] == 1

    rebound = await service.bind_project(
        BindProject(novel_id=web_novel.id, request_id='bind-incremental', confirmed=True)
    )
    assert rebound['adopted'] == {'work': 0, 'episodes': 0, 'assets': 0, 'variants': 0, 'shots': 1}
    after_bind = await service.read_episode(ReadEpisode(work_id='web-drama', episode_id=ep_id))
    assert [s['local_id'] for s in after_bind['shots']] == [s1.id, s2.id]

    # 5. Update project profile & narrator voice with version check
    proj_state = await service.read_project(ReadProject(work_id='web-drama'))
    updated_proj = await service.update_project(
        UpdateProject(
            work_id='web-drama',
            base_version=proj_state['version'],
            request_id='proj-upd-1',
            confirmed=True,
            changes=ProjectChanges(
                story_outline='修订后的新大纲',
                audiovisual_guidance='冷色调电影质感',
                shot_duration_max=15,
                narrator_voice_id=voice.id,
            ),
        )
    )
    assert updated_proj['project_settings']['story_outline'] == '修订后的新大纲'
    assert updated_proj['project_settings']['narrator_voice_id'] == voice.id
    with pytest.raises(SyncConflict, match='version_conflict'):
        await service.update_project(
            UpdateProject(
                work_id='web-drama',
                base_version=proj_state['version'],
                request_id='proj-upd-stale',
                confirmed=True,
                changes=ProjectChanges(shot_duration_max=10),
            )
        )


async def test_episode_asset_and_shot_full_lifecycle_without_directory(tmp_path):
    voice = await AudioReference.create(
        nickname='少年清朗音',
        gender='male',
        audio_url='/media/voices/youth.mp3',
        avatar_url='/media/voices/youth.png',
        asset_id='voice-youth-mcp-v2',
        source='system',
        duration=3.2,
    )
    root = package(tmp_path / 'lifecycle-pack', 'lifecycle-work')
    service = WorkSync(tmp_path, tmp_path / 'media')
    initial = await service.import_episode(
        ImportEpisode(directory=str(root), request_id='lc-import-1', confirmed=True)
    )

    # 1. List voices & creation standards + MCP resources
    voices = await service.list_voices(ListVoices(query='清朗', gender='male'))
    assert any(v['id'] == voice.id for v in voices['voices'])
    standards = await service.read_creation_standards(ReadCreationStandards(topic='styles'))
    assert '16:9' in standards['aspect_ratios'] and standards['styles']
    for topic in ('overview', 'video_models', 'storyboard_contract', 'work_package'):
        assert (await service.read_creation_standards(ReadCreationStandards(topic=topic)))['status'] == 'ok'  # type: ignore[arg-type]

    server = MCPServer(service)
    await server.handle({'jsonrpc': '2.0', 'id': 1, 'method': 'initialize'})
    res_list = await server.handle({'jsonrpc': '2.0', 'id': 2, 'method': 'resources/list'})
    uris = {r['uri'] for r in res_list['result']['resources']}
    assert 'novelvids://standards/work-package' in uris
    for check_uri in ('novelvids://standards/asset-contract', 'novelvids://standards/overview', 'novelvids://standards/work-package-schema'):
        res_read = await server.handle({
            'jsonrpc': '2.0',
            'id': 3,
            'method': 'resources/read',
            'params': {'uri': check_uri},
        })
        assert res_read['result']['contents'][0]['text']

    # 2. Create person, group, scene, item assets via upsert_asset (verifying reference layouts & voice bindings)
    hero_asset = PackageAsset(
        id='hero',
        name='陈长生',
        kind='person',
        description='主角',
        prompt=_valid_prompt('person'),
        voice_reference_id=voice.id,
        variants=[
            Variant(
                id='hero-battle',
                name='战损装',
                description='受伤形态',
                prompt=_valid_prompt('person'),
            )
        ],
    )
    created_hero = await service.upsert_asset(
        UpsertAsset(work_id='lifecycle-work', asset=hero_asset, request_id='asset-hero-1', confirmed=True)
    )
    assert created_hero['asset']['reference_layout'] == CHARACTER_TURNAROUND
    assert created_hero['asset']['voice_reference_id'] == voice.id

    for kind, expected_layout in [('group', GROUP_PORTRAIT), ('scene', SCENE_FOUR_VIEW), ('item', PROP_SINGLE_VIEW)]:
        res = await service.upsert_asset(
            UpsertAsset(
                work_id='lifecycle-work',
                asset=PackageAsset(
                    id=f'asset-{kind}',
                    name=f'测试{kind}',
                    kind=kind,  # type: ignore[arg-type]
                    prompt=_valid_prompt(kind),
                ),
                request_id=f'create-{kind}',
                confirmed=True,
            )
        )
        assert res['asset']['reference_layout'] == expected_layout

    # Reject cyclic image_references across project assets
    with pytest.raises(ValueError, match='循环|未登记'):
        await service.upsert_asset(
            UpsertAsset(
                work_id='lifecycle-work',
                base_version=created_hero['asset']['version'],
                asset=hero_asset.model_copy(
                    update={'image_references': [VisualReference(asset_id='hero', variant_id='hero-battle')]}
                ),
                request_id='asset-cycle',
                confirmed=True,
            )
        )

    # 3. Create Episode 2 via upsert_episode & update screenplay
    ep2 = await service.upsert_episode(
        UpsertEpisode(
            work_id='lifecycle-work',
            episode_id='ep2',
            number=2,
            name='第二集',
            screenplay='2-1 破庙·内·夜\n出场：陈长生\n△ 陈长生拔剑。',
            source_text='第二章小说原文',
            scenes=[{'id': 'sc-temple', 'name': '破庙·内·夜'}],
            request_id='ep2-create',
            confirmed=True,
        )
    )
    assert ep2['episode']['number'] == 2
    ep2_updated = await service.upsert_episode(
        UpsertEpisode(
            work_id='lifecycle-work',
            episode_id='ep2',
            base_version=ep2['episode']['version'],
            screenplay='2-1 破庙·内·夜\n出场：陈长生\n△ 陈长生收剑入鞘。',
            request_id='ep2-revise',
            confirmed=True,
        )
    )
    assert '收剑入鞘' in ep2_updated['episode']['screenplay']

    # 4. Insert shots (start, middle, end) without wiping existing shots, update without directory, reorder, remove
    s_end = await service.insert_shot(
        InsertShot(
            work_id='lifecycle-work',
            episode_id='ep2',
            shot=Shot(
                id='s-2',
                name='第二镜',
                scene_id='sc-temple',
                description='@{陈长生}转身',
                duration=5.0,
                prompt='@{陈长生}与@{陈长生#战损装}在画面交错。',
                drafts={'general': '@{陈长生}通用八栏稿'},
                visual=[
                    {'asset_id': 'hero', 'variant_id': None},
                    {'asset_id': 'hero', 'variant_id': 'hero-battle'},
                ],
                voices=[{'asset_id': 'hero', 'mode': 'dialogue', 'text': '谁在那里？', 'start': 1.0, 'end': 3.0}],
            ),
            request_id='ins-s2',
            confirmed=True,
        )
    )
    s2_version = s_end['shots'][0]['version']

    s_start = await service.insert_shot(
        InsertShot(
            work_id='lifecycle-work',
            episode_id='ep2',
            at_start=True,
            scene={'id': 'sc-yard', 'name': '庙外庭院'},
            shot=Shot(
                id='s-1',
                name='第一镜',
                scene_id='sc-yard',
                description='庭院空镜',
                duration=4.0,
                prompt='雨夜空镜',
                visual=[{'asset_id': 'asset-scene', 'variant_id': None}],
            ),
            request_id='ins-s1',
            confirmed=True,
        )
    )
    assert [s['shot_id'] for s in s_start['shots']] == ['s-1', 's-2']
    # Inserting s-1 must NOT change s-2's content version
    assert next(s for s in s_start['shots'] if s['shot_id'] == 's-2')['version'] == s2_version

    s_mid = await service.insert_shot(
        InsertShot(
            work_id='lifecycle-work',
            episode_id='ep2',
            after_shot_id='s-1',
            shot=Shot(
                id='s-mid',
                name='过渡镜',
                scene_id='sc-yard',
                description='推门',
                duration=3.0,
                prompt='推开木门',
            ),
            request_id='ins-smid',
            confirmed=True,
        )
    )
    assert [s['shot_id'] for s in s_mid['shots']] == ['s-1', 's-mid', 's-2']

    # Reorder shots preserves every shot's content version
    versions_before = {s['shot_id']: s['version'] for s in s_mid['shots']}
    reordered = await service.reorder_shots(
        ReorderShots(
            work_id='lifecycle-work',
            episode_id='ep2',
            shot_ids=['s-2', 's-1', 's-mid'],
            request_id='reorder-ep2',
            confirmed=True,
        )
    )
    assert [s['shot_id'] for s in reordered['shots']] == ['s-2', 's-1', 's-mid']
    assert {s['shot_id']: s['version'] for s in reordered['shots']} == versions_before

    # Update shot without directory
    smid_ver = next(s for s in reordered['shots'] if s['shot_id'] == 's-mid')['version']
    upd_mid = await service.update_shot(
        UpdateShot(
            work_id='lifecycle-work',
            episode_id='ep2',
            shot_id='s-mid',
            base_version=smid_ver,
            changes={'prompt': '无目录纯文本更新木门镜头'},
            request_id='upd-smid-nodir',
            confirmed=True,
        )
    )
    read_mid = await service.read_episode(
        ReadEpisode(work_id='lifecycle-work', episode_id='ep2', shot_id='s-mid')
    )
    assert read_mid['shots'][0]['prompt'] == '无目录纯文本更新木门镜头'

    # Remove shot s-mid preserves remaining shot versions
    smid_ver2 = next(s for s in upd_mid['shots'] if s['shot_id'] == 's-mid')['version']
    after_rm = await service.remove_shot(
        RemoveShot(
            work_id='lifecycle-work',
            episode_id='ep2',
            shot_id='s-mid',
            base_version=smid_ver2,
            request_id='rm-smid',
            confirmed=True,
        )
    )
    assert [s['shot_id'] for s in after_rm['shots']] == ['s-2', 's-1']
    assert [s['sequence'] for s in after_rm['shots']] == [1, 2]

    # 5. Renaming asset & variant via upsert_asset rewrites @{...} mentions in prompt & work_package.drafts
    latest_assets = (await service.read_project(ReadProject(work_id='lifecycle-work')))['assets']
    hero_cur = next(a for a in latest_assets if a['asset_id'] == 'hero')
    renamed_hero = await service.upsert_asset(
        UpsertAsset(
            work_id='lifecycle-work',
            base_version=hero_cur['version'],
            asset=hero_asset.model_copy(
                update={
                    'name': '陈院长',
                    'variants': [hero_asset.variants[0].model_copy(update={'name': '重伤装'})],
                }
            ),
            request_id='rename-hero',
            confirmed=True,
        )
    )
    assert renamed_hero['asset']['name'] == '陈院长'
    s2_read = await service.read_episode(
        ReadEpisode(work_id='lifecycle-work', episode_id='ep2', shot_id='s-2')
    )
    assert s2_read['shots'][0]['prompt'] == '@{陈院长}与@{陈院长#重伤装}在画面交错。'
    assert s2_read['shots'][0]['drafts']['general'] == '@{陈院长}通用八栏稿'

    # 6. Remove asset: refused while referenced by active shot, allowed for unreferenced prop
    with pytest.raises(ValueError, match='引用'):
        await service.remove_asset(
            RemoveAsset(
                work_id='lifecycle-work',
                asset_id='hero',
                base_version=renamed_hero['asset']['version'],
                request_id='rm-hero-blocked',
                confirmed=True,
            )
        )
    prop_cur = next(
        a for a in (await service.read_project(ReadProject(work_id='lifecycle-work')))['assets']
        if a['asset_id'] == 'asset-item'
    )
    rm_prop = await service.remove_asset(
        RemoveAsset(
            work_id='lifecycle-work',
            asset_id='asset-item',
            base_version=prop_cur['version'],
            request_id='rm-prop-ok',
            confirmed=True,
        )
    )
    assert rm_prop['removed']['asset_id'] == 'asset-item'
    assert not await Asset.filter(id=prop_cur['local_id']).exists()
    assert await Asset.with_deleted().filter(id=prop_cur['local_id'], deleted_at__not_isnull=True).exists()
    assert initial['novel_id'] == rm_prop['novel_id']


async def test_multiepisode_import_allows_additive_variants_and_cloud_oss_archiving(tmp_path, monkeypatch):
    from services.oss import base as oss_base
    from services.oss.base import OSSProvider

    uploaded: dict[str, tuple[bytes, str]] = {}

    class FakeCloudOSS(OSSProvider):
        name = 'aliyun'

        @property
        def enabled(self) -> bool:
            return True

        def public_url(self, key: str) -> str:
            return f'https://cdn.example.com/{key}'

        async def put_bytes(self, key: str, data: bytes, content_type: str, *, cache_control=None) -> None:
            uploaded[key] = (data, content_type)

        async def get_bytes(self, key: str) -> bytes:
            return uploaded[key][0]

    fake_oss = FakeCloudOSS()
    monkeypatch.setattr(oss_base, 'oss', fake_oss)

    prompt = _valid_prompt('person')
    root = package(tmp_path / 'cloud-ep1', 'cloud-work')
    (root / 'hero.png').write_bytes(b'\x89PNG\r\n\x1a\nhero')
    (root / 'assets.json').write_text(
        json.dumps({
            'assets': [
                {
                    'id': 'hero',
                    'name': '云端主角',
                    'kind': 'person',
                    'prompt': prompt,
                    'media': [{'path': 'hero.png', 'role': 'main'}],
                    'variants': [],
                }
            ]
        }, ensure_ascii=False)
    )
    service = WorkSync(tmp_path, tmp_path / 'media')
    ep1 = await service.import_episode(
        ImportEpisode(directory=str(root), request_id='cloud-import-1', confirmed=True)
    )
    assert ep1['archive']['hero.png'].startswith('https://cdn.example.com/uploads/0/work-packages/')
    assert ep1['archive']['clip.mp4'].startswith('https://cdn.example.com/uploads/0/work-packages/')
    db_hero = await Asset.get(novel_id=ep1['novel_id'], canonical_name='云端主角')
    assert db_hero.main_image.startswith('uploads/0/work-packages/')

    # Episode 2 keeps hero unchanged AND adds a brand-new variant 'injured' -> should succeed!
    ep2_dir = package(tmp_path / 'cloud-ep2', 'cloud-work')
    manifest2 = json.loads((ep2_dir / 'episode.json').read_text())
    manifest2.update(episode={'id': 'ep2', 'name': '第二集'}, number=2)
    (ep2_dir / 'episode.json').write_text(json.dumps(manifest2))
    (ep2_dir / 'hero.png').write_bytes(b'\x89PNG\r\n\x1a\nhero')
    (ep2_dir / 'injured.png').write_bytes(b'\x89PNG\r\n\x1a\ninjured')
    (ep2_dir / 'assets.json').write_text(
        json.dumps({
            'assets': [
                {
                    'id': 'hero',
                    'name': '云端主角',
                    'kind': 'person',
                    'prompt': prompt,
                    'media': [{'path': 'hero.png', 'role': 'main'}],
                    'variants': [
                        {
                            'id': 'injured',
                            'name': '受伤装',
                            'prompt': prompt,
                            'media': [{'path': 'injured.png', 'role': 'reference'}],
                        }
                    ],
                }
            ]
        }, ensure_ascii=False)
    )
    board2 = json.loads((ep2_dir / 'storyboard.json').read_text())
    board2['shots'][0]['visual'] = [{'asset_id': 'hero', 'variant_id': 'injured'}]
    (ep2_dir / 'storyboard.json').write_text(json.dumps(board2))

    ep2 = await service.import_episode(
        ImportEpisode(directory=str(ep2_dir), request_id='cloud-import-2', confirmed=True)
    )
    assert ep2['novel_id'] == ep1['novel_id']
    variant = await AssetVariant.get(asset=db_hero, name='受伤装')
    assert variant.images[0].startswith('uploads/0/work-packages/')
    assert uploaded
