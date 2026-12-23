import pytest
import asyncio

from models.asset import Asset
from models.asset_variant import AssetVariant
from models.chapter import Chapter
from models.scene import Scene
from models.creation_agent import PromptChange
from schemas.creation_agent import AgentRunRequest, AgentTarget
from schemas.creation_objects import CreationChangeSet
from services.creation_agent.changes import CreationChanges
from test.test_services.test_creation_agent_tools import setup_service
from test.test_services.creation_prompt_fixtures import full_scene_prompt, person_traits


async def crud(scope='chapter', targets=None):
    legacy, scene, asset, variant, task = await setup_service()
    await scene.fetch_related('chapter')
    asset.source_chapters = [scene.chapter.number]
    asset.is_global = False
    await asset.save()
    request = AgentRunRequest(request_id=task.id, message='本章创作验收', chapter_id=scene.chapter_id,
                              write_scope=scope, targets=targets or [])
    service = CreationChanges(novel_id=legacy.novel_id, task_id=task.id, request=request, max_batch_size=8)
    await service.read([AgentTarget(kind='scene', id=scene.id), AgentTarget(kind='asset', id=asset.id)])
    await service.read_creation_context(scene.chapter_id)
    return service, scene, asset, variant, task


@pytest.mark.asyncio
async def test_legacy_scene_projection_omits_stale_structured_prompt_fields():
    legacy, scene, _, _, task = await setup_service()
    await Scene.filter(id=scene.id).update(prompt='用户手工维护的完整提示词', prompt_params={
        'visual_prose': '已经过时的结构画面',
    })
    request = AgentRunRequest(request_id=task.id, message='把英文改成中文', chapter_id=scene.chapter_id,
                              write_scope='selected', targets=[AgentTarget(kind='scene', id=scene.id)])
    service = CreationChanges(novel_id=legacy.novel_id, task_id=task.id, request=request, max_batch_size=8)

    projected = (await service.read(request.targets))[0]

    assert projected['edit_mode'] == 'legacy_prompt'
    assert projected['prompt'] == '用户手工维护的完整提示词'
    assert 'prompt_params' not in projected


@pytest.mark.asyncio
async def test_prompt_only_edit_preserves_legacy_empty_variant_binding():
    service, scene, asset, _, _ = await crud()
    await scene.assets.add(asset)
    await Scene.filter(id=scene.id).update(metadata={'asset_variant_ids': {str(asset.id): None}})
    await service.read([AgentTarget(kind='scene', id=scene.id)])

    saved = await service.apply(CreationChangeSet.model_validate({'operations': [{
        'operation': 'update_scene', 'scene_id': scene.id,
        'fields': {'prompt': '@{女主}站在空站台，画面描述全部使用中文。'},
    }]}), tool_call_id='legacy-empty-binding')

    await scene.refresh_from_db()
    assert saved.changes[0]['after']['prompt'].startswith('@{女主}站在空站台，画面描述全部使用中文。')
    assert scene.metadata['asset_variant_ids'] == {str(asset.id): None}


@pytest.mark.asyncio
async def test_create_dependent_asset_scene_is_atomic_idempotent_and_undoable():
    service, scene, _, _, _ = await crud()
    changes = CreationChangeSet.model_validate({'operations': [
        {'operation': 'create_setting', 'client_ref': 'coat', 'name': '蓝色雨衣', 'asset_type': 3,
         'description': '蓝色长款雨衣', 'prompt': '蓝色长款雨衣，完整展示材质与轮廓'},
        {'operation': 'create_scene', 'client_ref': 'rain', 'after': scene.id, 'description': '雨衣特写',
         'duration': 3, 'assets': ['coat'], 'prompt': full_scene_prompt('@{蓝色雨衣}挂在衣架上，细雨从窗外落下。')},
    ]})
    saved = await service.apply(changes, tool_call_id='create')
    repeated = await service.apply(changes, tool_call_id='create')
    assert repeated.id == saved.id
    assert [item['operation'] for item in saved.changes] == ['create', 'create']
    new_scene = await Scene.get(id=saved.changes[1]['target_id'])
    new_asset = await Asset.get(id=saved.changes[0]['target_id'])
    assert new_asset.id in await new_scene.assets.all().values_list('id', flat=True)
    assert '蓝色长款雨衣' in new_scene.prompt
    await service.undo(saved.id)
    assert not await Scene.filter(id=new_scene.id).exists()
    assert not await Asset.filter(id=new_asset.id).exists()
    assert await Scene.filter(id=scene.id).exists()


@pytest.mark.asyncio
async def test_dependent_failure_does_not_leave_new_asset():
    service, scene, _, _, _ = await crud()
    batch = CreationChangeSet.model_validate({'operations': [
        {'operation': 'create_setting', 'client_ref': 'coat', 'name': '蓝色雨衣', 'asset_type': 3,
         'description': '雨衣', 'prompt': '蓝色雨衣'},
        {'operation': 'create_scene', 'client_ref': 'rain', 'duration': 3, 'assets': ['missing'],
         'description': '雨衣特写', 'prompt': '完整画面'},
    ]})
    with pytest.raises(ValueError):
        await service.apply(batch, tool_call_id='bad')
    assert not await Asset.filter(canonical_name='蓝色雨衣').exists()
    assert await PromptChange.all().count() == 0


@pytest.mark.asyncio
async def test_updates_and_delete_restore_preserve_later_nonedited_fields():
    service, scene, asset, _, _ = await crud()
    batch = CreationChangeSet.model_validate({'operations': [{'operation': 'update_setting',
        'target': {'kind': 'asset', 'id': asset.id}, 'fields': {'description': '新的描述', 'prompt': person_traits(上身着装='灰色风衣')}}]})
    saved = await service.apply(batch, tool_call_id='update')
    await Asset.filter(id=asset.id).update(main_image='later.png')
    await service.undo(saved.id)
    await asset.refresh_from_db()
    assert asset.base_traits == '灰色风衣' and asset.main_image == 'later.png'
    await service.read([AgentTarget(kind='scene', id=scene.id)])
    deleted = await service.apply(CreationChangeSet.model_validate({'operations': [
        {'operation': 'delete', 'target': {'kind': 'scene', 'id': scene.id}}]}), tool_call_id='delete')
    assert not await Scene.filter(id=scene.id).exists()
    await service.undo(deleted.id)
    assert await Scene.filter(id=scene.id).exists()


@pytest.mark.asyncio
async def test_read_only_selected_scope_and_concurrent_edit_cannot_write():
    service, scene, asset, _, task = await crud('read_only')
    batch = CreationChangeSet.model_validate({'operations': [{'operation': 'update_setting',
        'target': {'kind': 'asset', 'id': asset.id}, 'fields': {'prompt': '错误修改'}}]})
    with pytest.raises(ValueError, match='只读'):
        await service.apply(batch, tool_call_id='readonly')
    service = CreationChanges(novel_id=service.novel_id, task_id=task.id,
        request=service.request.model_copy(update={'write_scope': 'selected'}), max_batch_size=8)
    await service.read([AgentTarget(kind='asset', id=asset.id)])
    with pytest.raises(ValueError, match='指定'):
        await service.apply(batch, tool_call_id='empty-selection')
    service = CreationChanges(novel_id=service.novel_id, task_id=task.id,
        request=service.request.model_copy(update={'write_scope': 'chapter'}), max_batch_size=8)
    await service.read([AgentTarget(kind='asset', id=asset.id)])
    await Asset.filter(id=asset.id).update(base_traits='用户最新手工修改')
    with pytest.raises(ValueError, match='重新读取|变化'):
        await service.apply(batch, tool_call_id='stale')
    await service.read([AgentTarget(kind='asset', id=asset.id)])
    await type(task).filter(id=task.id).update(status=5)
    with pytest.raises(ValueError, match='停止|结束'):
        await service.apply(batch, tool_call_id='stopped')


@pytest.mark.asyncio
async def test_multiple_insertions_and_undo_are_one_consistent_change_set():
    service, scene, _, _, _ = await crud()
    batch = CreationChangeSet.model_validate({'operations': [
        {'operation': 'create_scene', 'client_ref': 'one', 'after': scene.id,
         'description': '第一幅空镜', 'duration': 3, 'prompt': full_scene_prompt('雨夜空荡的站台。')},
        {'operation': 'create_scene', 'client_ref': 'two', 'after': 'one',
         'description': '第二幅空镜', 'duration': 3, 'prompt': full_scene_prompt('站台水洼中的暖色倒影。')},
    ]})
    saved = await service.apply(batch, tool_call_id='two')
    await service.undo(saved.id)
    assert await Scene.filter(chapter_id=scene.chapter_id).values_list('id', flat=True) == [scene.id]


@pytest.mark.asyncio
async def test_chapter_scope_cannot_change_shared_identity_or_other_chapter():
    service, scene, asset, _, _ = await crud()
    second = await Chapter.create(novel_id=service.novel_id, number=2, name='清晨', content='第二章')
    other_scene = await Scene.create(chapter=second, sequence=1, prompt='清晨阳光', duration=3)
    await other_scene.assets.add(asset)
    await service.read([AgentTarget(kind='asset', id=asset.id), AgentTarget(kind='scene', id=other_scene.id)])
    batch = CreationChangeSet.model_validate({'operations': [{'operation': 'update_setting',
        'target': {'kind': 'asset', 'id': asset.id}, 'fields': {'prompt': '蓝色雨衣'}}]})
    with pytest.raises(ValueError, match='跨章共享'):
        await service.apply(batch, tool_call_id='shared')
    with pytest.raises(ValueError, match='章节范围'):
        await service.apply(CreationChangeSet.model_validate({'operations': [
            {'operation': 'delete', 'target': {'kind': 'scene', 'id': other_scene.id}}]}), tool_call_id='other-chapter')
    assert await PromptChange.all().count() == 0


@pytest.mark.asyncio
async def test_duration_edit_rejects_unsynchronized_legacy_timeline():
    service, scene, _, _, _ = await crud()
    await Scene.filter(id=scene.id).update(prompt='0s-6s: 雨落在空站台。')
    await service.read([AgentTarget(kind='scene', id=scene.id)])
    batch = CreationChangeSet.model_validate({'operations': [
        {'operation': 'update_scene', 'scene_id': scene.id, 'fields': {'duration': 3}}]})
    with pytest.raises(ValueError, match='时间轴'):
        await service.apply(batch, tool_call_id='duration')
    assert (await Scene.get(id=scene.id)).duration == 6
    batch.operations[0].fields = type(batch.operations[0].fields)(duration=3, prompt='0s-3s: 雨落在空站台。')
    saved = await service.apply(batch, tool_call_id='duration-corrected')
    assert saved.changes[0]['after']['duration'] == 3


@pytest.mark.asyncio
async def test_new_setting_cannot_be_undone_after_later_references():
    service, scene, _, _, _ = await crud()
    saved = await service.apply(CreationChangeSet.model_validate({'operations': [
        {'operation': 'create_setting', 'client_ref': 'coat', 'asset_type': 3, 'name': '蓝色雨衣', 'description': '雨衣', 'prompt': '完整的蓝色雨衣'}]}), tool_call_id='new-coat')
    asset = await Asset.get(id=saved.changes[0]['target_id'])
    await scene.assets.add(asset)
    with pytest.raises(ValueError, match='引用'):
        await service.undo(saved.id)
    assert await Asset.filter(id=asset.id).exists()


@pytest.mark.asyncio
async def test_details_and_observed_version_are_atomic_with_page_edits(monkeypatch):
    from services.creation_agent.tools import PromptEditService

    service, _, asset, _, _ = await crud()
    projected = asyncio.Event()
    writer_started = asyncio.Event()
    original = PromptEditService.read_targets

    async def delayed_projection(reader, **kwargs):
        result = await original(reader, **kwargs)
        projected.set()
        await writer_started.wait()
        return result

    async def page_write():
        await projected.wait()
        writer_started.set()
        asset.base_traits = '用户新改的蓝色雨衣'
        await asset.save(update_fields=['base_traits', 'updated_at'])

    monkeypatch.setattr(PromptEditService, 'read_targets', delayed_projection)
    details, _ = await asyncio.wait_for(asyncio.gather(
        service.read([AgentTarget(kind='asset', id=asset.id)]), page_write()), timeout=3)
    assert details[0]['prompt'] == '灰色风衣'
    with pytest.raises(ValueError, match='变化'):
        await service.apply(CreationChangeSet.model_validate({'operations': [{
            'operation': 'update_setting', 'target': {'kind': 'asset', 'id': asset.id},
            'fields': {'prompt': '基于旧画面的调整'},
        }]}), tool_call_id='stale-read')
    assert (await Asset.get(id=asset.id)).base_traits == '用户新改的蓝色雨衣'


@pytest.mark.asyncio
@pytest.mark.parametrize('kind', ['scene', 'asset'])
async def test_conversational_undo_obeys_current_scope_status_and_conversation(kind):
    from models.ai_task import AiTask
    from models.creation_agent import AgentConversation, AgentMessage

    service, scene, asset, _, original_task = await crud()
    target = scene if kind == 'scene' else asset
    unrelated = AgentTarget(kind='asset', id=asset.id) if kind == 'scene' else AgentTarget(kind='scene', id=scene.id)
    saved = await service.apply(CreationChangeSet.model_validate({'operations': [
        {'operation': 'delete', 'target': {'kind': kind, 'id': target.id}},
    ]}), tool_call_id='remove')
    conversation = await AgentConversation.create(novel_id=service.novel_id)
    await AgentMessage.create(conversation=conversation, task=original_task, role='user',
        request_id=original_task.id, request_hash='original', run_input=service.request.model_dump(mode='json'))
    task = await AiTask.create(task_type=1, status=2, request_params={'novel_id': service.novel_id})
    source = await AgentMessage.create(conversation=conversation, task=task, role='user', request_id=task.id, request_hash='undo')

    def current(scope='chapter', targets=None):
        return CreationChanges(novel_id=service.novel_id, task_id=task.id,
            request=service.request.model_copy(update={'request_id': task.id, 'write_scope': scope, 'targets': targets or []}), max_batch_size=8)

    with pytest.raises(ValueError, match='只读'):
        await current('read_only').undo_for_run(saved.id, source)
    with pytest.raises(ValueError, match='指定'):
        await current('selected', [unrelated]).undo_for_run(saved.id, source)
    await AiTask.filter(id=task.id).update(status=5)
    with pytest.raises(ValueError, match='停止'):
        await current().undo_for_run(saved.id, source)
    await AiTask.filter(id=task.id).update(status=2)
    other = await AgentConversation.create(novel_id=service.novel_id)
    source.conversation_id = other.id
    with pytest.raises(ValueError, match='本会话'):
        await current().undo_for_run(saved.id, source)
    source.conversation_id = conversation.id
    restored = await current().undo_for_run(saved.id, source)
    assert restored.reverted_at
    assert await type(target).filter(id=target.id).exists()
    assert (await current().undo_for_run(saved.id, source)).id == saved.id


@pytest.mark.asyncio
async def test_chapter_variant_and_structured_scenes_keep_independent_identity_and_numbering():
    import re
    from test.test_services.test_storyboard_handler import _shot

    service, old_scene, asset, _, _ = await crud()
    second = await Chapter.create(novel_id=service.novel_id, number=2, name='咖啡馆', content='晨光')
    await Asset.filter(id=asset.id).update(source_chapters=[1, 2])
    other = await Scene.create(chapter=second, sequence=1, prompt='女主穿灰色风衣。', duration=3)
    await other.assets.add(asset)
    # Existing chapter-one variant is edited, without changing its parent.
    variant = await AssetVariant.get(asset_id=asset.id)
    await service.read([AgentTarget(kind='asset', id=asset.id), AgentTarget(kind='variant', id=variant.id)])
    await service.apply(CreationChangeSet.model_validate({'operations': [{
        'operation': 'update_setting', 'target': {'kind': 'variant', 'id': variant.id},
        'fields': {'name': '蓝雨衣', 'description': '同一人物的雨衣形态', 'prompt': person_traits(发型='齐肩黑发', 上身着装='深蓝色长款连帽雨衣', 性别='女性')},
    }]}), tool_call_id='costume')
    await service.read_creation_context(old_scene.chapter_id)
    shot = _shot(1, '@{女主}站在雨夜站台。').model_dump()
    shot.update(duration='3s', actions=['0s-3s: @{女主}看向远处。'], segments=[{
        'duration': 1, 'description': '站台人物', 'shot_size_and_camera': '中景',
        'visual_prose': '@{女主}站在站台，面向轨道。', 'actions': ['细雨飘落。'], 'camera_movement': '固定机位',
    } for _ in range(3)])
    saved = await service.apply(CreationChangeSet.model_validate({'operations': [
        {'operation': 'create_scene', 'client_ref': ref, 'duration': 3, 'description': f'{ref}雨夜站台',
         'assets': [asset.id], 'variant_refs': [variant.id], 'structure': shot}
        for ref in ['first', 'second']
    ]}), tool_call_id='two-independent')
    for item in saved.changes:
        created = await Scene.get(id=item['target_id'])
        assert re.findall(r'\[Shot (\d+)', created.prompt) == ['1', '2', '3']
        assert '深蓝色长款连帽雨衣' in created.prompt
        assert created.metadata['asset_variant_ids'] == {str(asset.id): variant.id}
    await asset.refresh_from_db(); await other.refresh_from_db()
    assert asset.base_traits == '灰色风衣'
    assert other.prompt == '女主穿灰色风衣。'


@pytest.mark.asyncio
async def test_rename_synchronizes_exact_references_atomically_and_respects_batch_limit():
    service, scene, asset, _, _ = await crud()
    await Scene.filter(id=scene.id).update(prompt='@{女主}站在门口。', description='@{女主}入场')
    await scene.assets.add(asset)
    await service.read([AgentTarget(kind='asset', id=asset.id), AgentTarget(kind='scene', id=scene.id)])
    batch = CreationChangeSet.model_validate({'operations': [{
        'operation': 'update_setting', 'target': {'kind': 'asset', 'id': asset.id}, 'fields': {'name': '林夏'},
    }]})
    service.max_batch_size = 1
    with pytest.raises(ValueError, match='上限'):
        await service.apply(batch, tool_call_id='too-many')
    assert (await Asset.get(id=asset.id)).canonical_name == '女主'

    assert (await Scene.get(id=scene.id)).prompt == '@{女主}站在门口。'
    service.max_batch_size = 8
    saved = await service.apply(batch, tool_call_id='rename')
    assert len(saved.changes) == 2
    assert (await Scene.get(id=scene.id)).prompt == '@{林夏}站在门口。'
    assert '女主' in (await Asset.get(id=asset.id)).aliases
    await service.undo(saved.id)
    assert (await Scene.get(id=scene.id)).prompt == '@{女主}站在门口。'
    assert (await Asset.get(id=asset.id)).canonical_name == '女主'

@pytest.mark.asyncio
async def test_new_variant_schema_and_creation_preserve_parent_identity():
    service, scene, asset, _, _ = await crud()
    second = await Chapter.create(novel_id=service.novel_id, number=2, name='咖啡馆', content='清晨')
    service.request.chapter_id = second.id
    service.scope.request.chapter_id = second.id
    await service.read_creation_context(second.id)
    batch = CreationChangeSet.model_validate({'operations': [{
        'operation': 'create_setting', 'kind': 'variant', 'client_ref': 'coat',
        'parent': asset.id, 'name': '咖啡馆雨衣', 'description': '本章临时雨衣形态',
        'prompt': person_traits(发型='齐肩黑发', 上身着装='深蓝色长款连帽雨衣', 性别='女性'),
    }]})
    assert 'asset_type' not in CreationChangeSet.model_json_schema()['$defs']['CreateVariantSetting']['properties']
    saved = await service.apply(batch, tool_call_id='variant')
    variant = await AssetVariant.get(id=saved.changes[0]['target_id'])
    assert variant.asset_id == asset.id and variant.chapter_numbers == [2]
    assert (await Asset.get(id=asset.id)).base_traits == '灰色风衣'
    await service.undo(saved.id)
    assert not await AssetVariant.filter(id=variant.id).exists()


@pytest.mark.asyncio
async def test_qualified_reference_renames_preserve_prose_and_reject_running_scenes():
    from models.video import Video

    service, scene, asset, variant, _ = await crud()
    text = '@{女主#雨夜}站在门口，女主望向@{女主同伴}。'
    await Scene.filter(id=scene.id).update(prompt=text, description='@{女主#雨夜}入场')
    await scene.assets.add(asset)
    await service.read([AgentTarget(kind='asset', id=asset.id), AgentTarget(kind='variant', id=variant.id),
                        AgentTarget(kind='scene', id=scene.id)])
    rename = CreationChangeSet.model_validate({'operations': [{
        'operation': 'update_setting', 'target': {'kind': 'variant', 'id': variant.id}, 'fields': {'name': '晨光'},
    }]})
    video = await Video.create(scene=scene, model_type=1, status=2)
    with pytest.raises(ValueError, match='生成任务'):
        await service.apply(rename, tool_call_id='busy-rename')
    assert (await AssetVariant.get(id=variant.id)).name == '雨夜'
    assert (await Scene.get(id=scene.id)).prompt == text
    await Video.filter(id=video.id).update(status=3)
    saved = await service.apply(rename, tool_call_id='variant-rename')
    assert (await Scene.get(id=scene.id)).prompt == text.replace('@{女主#雨夜}', '@{女主#晨光}')
    await service.undo(saved.id)
    await service.read([AgentTarget(kind='asset', id=asset.id), AgentTarget(kind='scene', id=scene.id)])
    await service.apply(CreationChangeSet.model_validate({'operations': [{
        'operation': 'update_setting', 'target': {'kind': 'asset', 'id': asset.id}, 'fields': {'name': '林夏'},
    }]}), tool_call_id='parent-rename')
    assert (await Scene.get(id=scene.id)).prompt == text.replace('@{女主#雨夜}', '@{林夏#雨夜}')


@pytest.mark.asyncio
async def test_global_identity_requires_explicit_target_even_with_one_source_chapter():
    service, _, asset, _, _ = await crud()
    await Asset.filter(id=asset.id).update(is_global=True)
    await service.read([AgentTarget(kind='asset', id=asset.id)])
    with pytest.raises(ValueError, match='跨章共享'):
        await service.apply(CreationChangeSet.model_validate({'operations': [{
            'operation': 'update_setting', 'target': {'kind': 'asset', 'id': asset.id}, 'fields': {'prompt': '蓝色雨衣'},
        }]}), tool_call_id='global-base')
    assert (await Asset.get(id=asset.id)).base_traits == '灰色风衣'


@pytest.mark.asyncio
async def test_existing_unsupported_setting_cannot_be_managed_by_discovered_id():
    service, _, _, _, _ = await crud()
    product = await Asset.create(novel_id=service.novel_id, canonical_name='历史商品', asset_type=4)
    variant = await AssetVariant.create(asset=product, name='历史形态')
    for kind, target in [('asset', product), ('variant', variant)]:
        with pytest.raises(ValueError, match='人物、场景、道具'):
            await service.read([AgentTarget(kind=kind, id=target.id)])


@pytest.mark.asyncio
async def test_undo_rename_reports_occupied_name_without_overwriting_either_setting():
    service, _, asset, _, _ = await crud()
    saved = await service.apply(CreationChangeSet.model_validate({'operations': [{
        'operation': 'update_setting', 'target': {'kind': 'asset', 'id': asset.id}, 'fields': {'name': '林夏'},
    }]}), tool_call_id='rename')
    later = await Asset.create(novel_id=service.novel_id, canonical_name='女主', asset_type=1)
    with pytest.raises(ValueError, match='原名称或位置'):
        await service.undo(saved.id)
    assert (await Asset.get(id=asset.id)).canonical_name == '林夏'
    assert (await Asset.get(id=later.id, canonical_name='女主')).exists() if False else await Asset.filter(id=later.id, canonical_name='女主').exists()
    assert (await PromptChange.get(id=saved.id)).reverted_at is None


@pytest.mark.asyncio
async def test_create_and_revise_scene_prune_unreferenced_assets_lock_base_look_and_sync_description():
    service, scene, hero, _, _ = await crud()
    hall = await Asset.create(
        novel_id=service.novel_id,
        canonical_name='无招牌当铺大堂',
        asset_type=2,
        description='深夜暖黄烛火基础照明当铺室内',
        base_traits='深夜暖黄烛火基础照明当铺室内',
        source_chapters=[1],
        is_global=False,
    )
    await AssetVariant.create(
        asset=hall,
        name='诡异绿焰契约异象态',
        description='森冷幽绿鬼火',
        base_traits='森冷幽绿鬼火',
        chapter_numbers=[1],
    )
    clock = await Asset.create(
        novel_id=service.novel_id,
        canonical_name='墙上老钟',
        asset_type=3,
        description='圆钟面长短针可辨',
        base_traits='圆钟面长短针可辨',
        source_chapters=[1],
        is_global=False,
    )
    await service.read_creation_context(scene.chapter_id)

    # 1) create_scene 即使误传了未出镜的 hero，也会自动剔除未引用资产，且基础 @{无招牌当铺大堂} 锁定主形象而非误绑绿焰形态
    saved = await service.apply(CreationChangeSet.model_validate({'operations': [{
        'operation': 'create_scene',
        'client_ref': 'eagle_open',
        'after': 0,
        'duration': 5,
        'description': '雨夜鹰影推入当铺老钟',
        'assets': [hero.id, hall.id, clock.id],
        'prompt': full_scene_prompt('0s-5s: 镜头推入@{无招牌当铺大堂}，定格在@{墙上老钟}指针上。'),
    }]}), tool_call_id='eagle-open-clean')

    created = await Scene.get(id=saved.changes[0]['target_id'])
    linked_ids = sorted(await created.assets.all().values_list('id', flat=True))
    assert linked_ids == sorted([hall.id, clock.id])
    assert hero.id not in linked_ids
    assert created.metadata['asset_variant_ids'] == {str(hall.id): None, str(clock.id): None}
    assert '森冷幽绿鬼火' not in created.prompt
    assert '深夜暖黄烛火基础照明当铺室内' in created.prompt

    # 2) 单镜改写同步更新 description 并剔除不再出镜的资产，且支持完整撤销恢复
    await scene.assets.add(hero, hall, clock)
    await Scene.filter(id=scene.id).update(description='旧分镜描述', duration=5)
    await service.read([AgentTarget(kind='scene', id=scene.id)])
    revised = await service.save_scene_prompts(
        {scene.id: '0s-5s: 空镜缓推@{墙上老钟}。'},
        'revise-sync-desc-and-assets',
        descriptions={scene.id: '老钟特写空镜'},
        prune_unused_assets=True,
    )
    await scene.refresh_from_db()
    assert scene.description == '老钟特写空镜'
    assert await scene.assets.all().values_list('id', flat=True) == [clock.id]

    await service.undo(revised.id)
    await scene.refresh_from_db()
    assert scene.description == '旧分镜描述'
    assert sorted(await scene.assets.all().values_list('id', flat=True)) == sorted([hero.id, hall.id, clock.id])


@pytest.mark.asyncio
async def test_manual_prompt_with_stale_skill_params_allows_removing_unused_assets_without_resurrecting_old_tracks():
    service, scene, hero, _, _ = await crud()
    hall = await Asset.create(
        novel_id=service.novel_id,
        canonical_name='无招牌当铺大堂',
        asset_type=2,
        description='深夜暖黄烛火基础照明当铺室内',
        base_traits='深夜暖黄烛火基础照明当铺室内',
        source_chapters=[1],
        is_global=False,
    )
    green_variant = await AssetVariant.create(
        asset=hall,
        name='诡异绿焰契约异象态',
        description='森冷幽绿鬼火',
        base_traits='森冷幽绿鬼火',
        chapter_numbers=[1],
    )
    clock = await Asset.create(
        novel_id=service.novel_id,
        canonical_name='墙上老钟',
        asset_type=3,
        description='圆钟面长短针可辨',
        base_traits='圆钟面长短针可辨',
        source_chapters=[1],
        is_global=False,
    )
    extra_role = await Asset.create(
        novel_id=service.novel_id,
        canonical_name='陆衍',
        asset_type=1,
        description='黑风衣高大青年',
        base_traits='黑风衣高大青年',
        source_chapters=[1],
        is_global=False,
    )
    await service.read_creation_context(scene.chapter_id)

    eagle_prompt = (
        '【生成目标】\n10秒写实电影开场，跟随一只老鹰从雨夜高空转向当铺，缓慢推入店内，落在老钟指针上。\n'
        '【参考素材职责】\n@{无招牌当铺大堂}仅参考大堂空间、建筑与光线。@{墙上老钟}仅参考圆钟结构、材质与颜色。\n'
        '【镜头序列】\n镜头1：仰视远景转俯视，再平视前推至特写。\n'
        '0—2.5秒：一只老鹰自画左掠过云层较亮处。\n'
        '2.5—6秒：顺着鹰翼倾斜的方向缓缓下摇，落在@{无招牌当铺大堂}门楣。\n'
        '6—8秒：镜头推入室内，@{墙上老钟}渐入画面中央。\n'
        '8—10秒：焦点移到指针，延续微弱前推势头接下一镜。\n'
        '【声音与衔接】\n高空风雨声转为密雨敲瓦声，老钟走针声逐渐清晰。无对白、无旁白、无配乐。'
    )
    stale_params = {
        'rendering_version': 'agent-skills-v1',
        'prompt_contract_version': 2,
        'prompt_language': 'zh',
        'visual_prose': '@{陆衍}冒雨撞开当铺木门，拍下染血婚戒。',
        'dialogue': [
            '17.5s-19s: @{陆衍}（沙哑）：沈玥瑶。',
            '25.5s-28s: @{陆衍}（低哑）：我找了她三年。',
        ],
        'narration': ['15.5s-17.5s: @{女主}（内心OS）：是我的字。'],
        'sound_design': '瓷盏在青砖上摔得粉碎，碎片弹跳声',
    }
    await scene.assets.clear()
    await scene.assets.add(hero, extra_role, hall, clock)
    await Scene.filter(id=scene.id).update(
        duration=15.0,
        prompt=eagle_prompt,
        prompt_params=stale_params,
        metadata={'asset_variant_ids': {str(hall.id): green_variant.id}},
    )

    # 1) 仍被正文引用的资产（墙上老钟）若在不改 prompt 的情况下被移除，必须拦截提示同步改 prompt
    await service.read([AgentTarget(kind='scene', id=scene.id)])
    with pytest.raises(ValueError, match='历史手工提示词'):
        await service.apply(CreationChangeSet.model_validate({'operations': [{
            'operation': 'update_scene',
            'scene_id': scene.id,
            'fields': {'assets': [hall.id], 'variant_refs': []},
        }]}), tool_call_id='reject-removing-referenced-clock')

    # 2) 仅删除未使用的出镜资产（无需重传 prompt）：直接成功、清理过期 28s 台词轨道并锁定基础主形象
    await service.read([AgentTarget(kind='scene', id=scene.id)])
    await service.apply(CreationChangeSet.model_validate({'operations': [{
        'operation': 'update_scene',
        'scene_id': scene.id,
        'fields': {'assets': [hall.id, clock.id], 'variant_refs': []},
    }]}), tool_call_id='prune-unused-without-prompt')

    await scene.refresh_from_db()
    assert sorted(await scene.assets.all().values_list('id', flat=True)) == sorted([hall.id, clock.id])
    assert scene.metadata['asset_variant_ids'] == {str(hall.id): None, str(clock.id): None}
    assert '25.5s-28s' not in scene.prompt
    assert '我找了她三年' not in scene.prompt
    assert '森冷幽绿鬼火' not in scene.prompt
    assert '深夜暖黄烛火基础照明当铺室内' in scene.prompt
    assert 'dialogue' not in scene.prompt_params
    assert 'narration' not in scene.prompt_params
    assert 'rendering_version' not in scene.prompt_params

    # 3) 同时携带完整 prompt 调用（对应 link_scene_references 传 prompt）也同样不会复活旧 28s 台词导致时间轴越界
    await Scene.filter(id=scene.id).update(prompt_params=stale_params)
    await scene.assets.clear()
    await scene.assets.add(hero, extra_role, hall, clock)
    await service.read([AgentTarget(kind='scene', id=scene.id)])
    await service.apply(CreationChangeSet.model_validate({'operations': [{
        'operation': 'update_scene',
        'scene_id': scene.id,
        'fields': {'assets': [hall.id, clock.id], 'variant_refs': [], 'prompt': eagle_prompt},
    }]}), tool_call_id='prune-unused-with-prompt')

    await scene.refresh_from_db()
    assert sorted(await scene.assets.all().values_list('id', flat=True)) == sorted([hall.id, clock.id])
    assert '25.5s-28s' not in scene.prompt
    assert 'dialogue' not in scene.prompt_params
