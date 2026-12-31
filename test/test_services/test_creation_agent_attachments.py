"""Offline unit tests for Creation Agent document & image attachment support."""

from __future__ import annotations

from uuid import uuid4
import pytest

from models.ai_task import AiTask
from models.asset import Asset
from models.asset_variant import AssetVariant
from models.chapter import Chapter
from models.creation_agent import AgentConversation, AgentMessage
from models.novel import Novel
from models.scene import Scene
from schemas.creation_agent import AgentAttachment, AgentRunRequest, AgentTarget
from schemas.creation_objects import CreationChangeSet
from services.creation_agent.attachments import (
    ConversationAttachmentStore,
    parse_image_dimensions,
    split_document_sections,
)
from services.creation_agent.changes import CreationChanges
from services.creation_agent.deep_model import _human_message_to_user_part, _is_vision_unsupported_error
from test.scenarios.attachments import build_solid_png, materialize_attachment
from utils.enums import AiTaskTypeEnum, ImageSourceEnum, TaskStatusEnum


def test_attachment_section_splitter_and_png_dimensions_and_vision_fallback(tmp_path, monkeypatch):
    from config import settings
    from langchain_core.messages import HumanMessage
    from pydantic_ai.messages import BinaryContent

    monkeypatch.setattr(settings, 'MEDIA_PATH', str(tmp_path))

    sections = split_document_sections(
        '第1集 雨夜归来\n出场：顾辰\n△ 顾辰推门。\n\n第2集 堂前对峙\n出场：顾辰、苏清雪\n△ 两人对视。'
    )
    assert [(s.number, s.title) for s in sections] == [(1, '雨夜归来'), (2, '堂前对峙')]

    png_bytes = build_solid_png((200, 30, 40), width=128, height=72)
    assert parse_image_dimensions(png_bytes) == (128, 72, 'image/png')

    assert _is_vision_unsupported_error(RuntimeError('HTTP 400: model does not support image_url input')) is True
    assert _is_vision_unsupported_error(RuntimeError('HTTP 502: bad gateway')) is False

    msg = HumanMessage(content=[
        {'type': 'text', 'text': '{"user_request":"看图"}'},
        {'type': 'image_url', 'image_url': {'url': 'data:image/png;base64,' + __import__('base64').b64encode(png_bytes).decode('ascii')}},
    ])
    vision_part = _human_message_to_user_part(msg, allow_vision=True)
    assert isinstance(vision_part.content, list)
    assert any(isinstance(item, BinaryContent) and item.media_type == 'image/png' for item in vision_part.content)

    text_only_part = _human_message_to_user_part(msg, allow_vision=False)
    assert isinstance(text_only_part.content, str)
    assert '不支持直接查看图片像素内容' in text_only_part.content


def test_attachment_store_blocks_path_traversal_outside_media_root(tmp_path, monkeypatch):
    from config import settings
    from services.creation_agent.attachments import _resolve_local_media_file

    monkeypatch.setattr(settings, 'MEDIA_PATH', str(tmp_path))
    with pytest.raises(ValueError, match='超出受控媒体目录'):
        _resolve_local_media_file('/media/../../etc/passwd')


@pytest.mark.asyncio
async def test_import_uploaded_document_blank_asset_image_binding_and_undo(tmp_path, monkeypatch):
    from config import settings

    monkeypatch.setattr(settings, 'MEDIA_PATH', str(tmp_path))

    novel = await Novel.create(
        name='附件单测项目',
        author='测试',
        content='',
        total_chapters=0,
        storyboard_strategy='cinematic',
        style_key='realistic-general',
        workflow_kind='script',
        aspect_ratio='16:9',
        resolution='720p',
        shot_duration_max=15,
    )
    conv = await AgentConversation.create(novel=novel)
    task = await AiTask.create(
        task_type=AiTaskTypeEnum.creation_agent.value,
        status=TaskStatusEnum.running.value,
        request_params={'novel_id': novel.id, 'conversation_id': conv.id},
    )

    doc_meta = materialize_attachment('doc_three_eps_drama_docx', tmp_path, prefix='unit')
    img_hero = materialize_attachment('img_swordsman_shenguzhou', tmp_path, prefix='unit')
    img_side = materialize_attachment('img_zhouming_side', tmp_path, prefix='unit')
    img_frame = materialize_attachment('img_dock_shot1_first_frame', tmp_path, prefix='unit')
    img_ref = materialize_attachment('img_neon_rain_lighting_ref', tmp_path, prefix='unit')

    attachments = [
        AgentAttachment(kind='document', name=doc_meta['name'], url=doc_meta['url'], mime_type=doc_meta['mime_type']),
        AgentAttachment(kind='image', name=img_hero['name'], url=img_hero['url'], mime_type='image/png'),
        AgentAttachment(kind='image', name=img_side['name'], url=img_side['url'], mime_type='image/png'),
        AgentAttachment(kind='image', name=img_frame['name'], url=img_frame['url'], mime_type='image/png'),
        AgentAttachment(kind='image', name=img_ref['name'], url=img_ref['url'], mime_type='image/png'),
    ]
    await AgentMessage.create(
        conversation=conv,
        task=task,
        role='user',
        content='导入剧本并绑定图片',
        request_id=uuid4(),
        request_hash='h1',
        run_input={'attachments': [a.model_dump() for a in attachments]},
    )

    store = await ConversationAttachmentStore.load_for_conversation(
        conversation_id=conv.id,
        current_task_id=task.id,
        current_attachments=attachments,
    )
    assert len(store.current_items) == 5

    req = AgentRunRequest(
        request_id=uuid4(),
        message='导入剧本并绑定图片',
        attachments=attachments,
        write_scope='project',
    )
    changes = CreationChanges(novel_id=novel.id, task_id=task.id, request=req, max_batch_size=32)
    changes.attachment_store = store

    # 1. 0-chapter blank project: create global character asset directly with uploaded main_image!
    asset_change = await changes.apply(
        CreationChangeSet.model_validate({
            'operations': [{
                'operation': 'create_setting',
                'kind': 'asset',
                'client_ref': 'hero_ref',
                'asset_type': 1,
                'name': '沈孤舟',
                'description': '二十五岁冷峻剑客',
                'prompt': (
                    '**时代背景**: 古代江湖\n**国家背景**: 中国\n**人种**: 东亚人\n**风格**: 古风写实\n'
                    '**面部描述**: 剑眉星目\n**发型**: 黑色高马尾\n**耳饰**: 无耳饰\n**体型**: 修长挺拔\n'
                    '**身体比例**: 七头半身\n**上衣**: 素白交领剑袍\n**下装**: 深色长裤\n**鞋子**: 黑色长靴\n'
                    '**性别**: 男\n**年龄**: 25岁'
                ),
                'main_image': 'att_2',
            }]
        }),
        tool_call_id='tc_create_hero',
    )
    hero = await Asset.get(novel_id=novel.id, canonical_name='沈孤舟')
    assert hero.main_image == img_hero['url']
    assert hero.image_source == ImageSourceEnum.upload.value
    assert hero.is_global is True

    # 2. Update auxiliary angle image and create variant with image, then verify undo restores media!
    await changes.read([AgentTarget(kind='asset', id=hero.id)])
    upd_change = await changes.apply(
        CreationChangeSet.model_validate({
            'operations': [
                {
                    'operation': 'update_setting',
                    'target': {'kind': 'asset', 'id': hero.id},
                    'fields': {'angle_image_1': img_side['url']},
                },
                {
                    'operation': 'create_setting',
                    'kind': 'variant',
                    'client_ref': 'v_night',
                    'parent': hero.id,
                    'name': '夜行装',
                    'description': '夜间潜行黑衣造型',
                    'prompt': '黑色高马尾，剑眉星目，身穿玄黑劲装夜行服，背负青铜古剑。',
                    'images': [img_side['url']],
                },
            ]
        }),
        tool_call_id='tc_update_hero_media',
    )
    await hero.refresh_from_db()
    assert hero.angle_image_1 == img_side['url']
    variant = await AssetVariant.get(asset_id=hero.id, name='夜行装')
    assert variant.images == [img_side['url']]

    await changes.undo(upd_change.id)
    await hero.refresh_from_db()
    assert hero.angle_image_1 is None
    assert await AssetVariant.filter(asset_id=hero.id, name='夜行装').count() == 0

    # 3. Split and import 3-episode .docx screenplay in one shot!
    doc_change, imported = await changes.import_uploaded_document(
        attachment_id='att_1',
        target_field='screenplay',
        mode='split_chapters',
        tool_call_id='tc_import_3eps',
    )
    assert len(imported) == 3
    assert await Chapter.filter(novel_id=novel.id).count() == 3
    ch1 = await Chapter.get(novel_id=novel.id, number=1)
    assert '离婚协议' in (ch1.screenplay or '')

    # 4. Bind first_frame_url + reference_images to a shot and upgrade @参考图片 in prompt, then verify undo!
    scene = await Scene.create(chapter=ch1, sequence=1, description='办公室签字', duration=5, prompt='写实办公室中景，人物签字。')
    await changes.read([AgentTarget(kind='scene', id=scene.id)])
    sc_change = await changes.apply(
        CreationChangeSet.model_validate({
            'operations': [{
                'operation': 'update_scene',
                'scene_id': scene.id,
                'fields': {
                    'first_frame_url': 'att_4',
                    'reference_images': ['att_5'],
                    'prompt': '写实办公室中景，沿用 @{参考图片} 的冷蓝霓虹光影氛围，人物利落签字。',
                },
            }]
        }),
        tool_call_id='tc_scene_media',
    )
    await scene.refresh_from_db()
    assert scene.metadata['first_frame_url'] == img_frame['url']
    assert scene.metadata['video_reference_media'][0]['url'] == img_ref['url']
    assert '@{参考图片:%2Fmedia%2F' in (scene.prompt or '')

    await changes.undo(sc_change.id)
    await scene.refresh_from_db()
    assert scene.metadata.get('first_frame_url') is None
    assert not scene.metadata.get('video_reference_media')
    assert doc_change.id > 0 and asset_change.id > 0


@pytest.mark.asyncio
async def test_empty_uploaded_document_cannot_clear_existing_episode_screenplay(tmp_path, monkeypatch):
    from config import settings

    monkeypatch.setattr(settings, 'MEDIA_PATH', str(tmp_path))
    novel = await Novel.create(name='防清空测试', author='测试', content='', total_chapters=1)
    ch1 = await Chapter.create(novel=novel, number=1, name='第一集', content='原文', screenplay='原有珍贵第一集完整剧本')
    conv = await AgentConversation.create(novel=novel)
    task = await AiTask.create(
        task_type=AiTaskTypeEnum.creation_agent.value,
        status=TaskStatusEnum.running.value,
        request_params={'novel_id': novel.id, 'conversation_id': conv.id},
    )
    empty_doc = materialize_attachment('doc_empty_script_txt', tmp_path, prefix='empty')
    att = AgentAttachment(kind='document', name=empty_doc['name'], url=empty_doc['url'], mime_type='text/plain')
    store = await ConversationAttachmentStore.load_for_conversation(
        conversation_id=conv.id,
        current_task_id=task.id,
        current_attachments=[att],
    )
    req = AgentRunRequest(request_id=uuid4(), message='替换第1集剧本', attachments=[att], write_scope='project')
    changes = CreationChanges(novel_id=novel.id, task_id=task.id, request=req, max_batch_size=16)
    changes.attachment_store = store

    with pytest.raises(ValueError, match='内容为空'):
        await changes.import_uploaded_document(
            attachment_id='att_1', target_field='screenplay', episode_number=1, tool_call_id='tc_empty_1'
        )
    await changes.read_episode_script(ch1.id)
    with pytest.raises(ValueError, match='内容为空'):
        await changes.revise_episode_script(ch1.id, '假造内容', None, 'tc_empty_2')

    await ch1.refresh_from_db()
    assert ch1.screenplay == '原有珍贵第一集完整剧本'
