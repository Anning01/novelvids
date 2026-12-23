import json
from uuid import uuid4

import pytest
from fastapi import HTTPException
from pydantic_ai.models.function import DeltaToolCall, FunctionModel

from auth.deps import AuthContext
from config import settings
from controllers.scene import scene_controller
from models.ai_task import AiTask
from models.asset import Asset
from models.asset_variant import AssetVariant
from models.chapter import Chapter
from models.config import AiModelConfig
from models.creation_agent import PromptChange
from models.novel import Novel
from models.scene import Scene
from prompts.deep_agent import LIST_AVAILABLE_SKILLS_DESCRIPTION, instructions
from schemas.creation_agent import AgentTarget, WorkspaceContext
from schemas.creation_objects import CreationChangeSet
from schemas.user_skill import UserSkillInput
from services import user_skills
from services.ai_task_executor import AiTaskExecutor
from services.creation_agent.changes import CreationChanges
from services.creation_agent.deep_tools import business_tools
from services.creation_agent.handler import CreationAgentTaskHandler
from services.creation_agent.operations import CreationOperations
from services.creation_agent.runtime import CreationAgentDeps
from services.creation_agent.sessions import agent_sessions
from services.creation_agent.tools import PromptEditService
from test.creation_agent_evaluation import business_snapshot
from test.test_services.test_creation_agent_sessions import session_fixture
from test.test_services.test_strict_text_tasks import mock_model
from utils.enums import AiTaskTypeEnum, TaskStatusEnum


@pytest.fixture(autouse=True)
def disable_auth_for_v3_tests(monkeypatch):
    monkeypatch.setattr(settings, 'AUTH_ENABLED', False)


@pytest.mark.asyncio
async def test_default_storyboard_skill_is_1_5_and_scene_generate_avoids_false_409():
    snap = await user_skills.snapshot_method(77, 'storyboard')
    assert snap['id'] == -1
    assert snap['version_label'] == '1.5'
    assert snap['rendering_profile'] == 'director_1_5'

    # Other tasks still default to builtin 0
    assert (await user_skills.snapshot_method(77, 'story'))['id'] == 0

    await AiModelConfig.create(
        name='strict-agent',
        model='strict-model',
        task_type=AiTaskTypeEnum.creation_agent.value,
        base_url='https://model.invalid/v1',
        api_key='sk-test',
        is_active=True,
        supports_json_output=True,
        supports_strict_output=True,
    )
    novel = await Novel.create(name='默认1.5并发校验')
    chapter = await Chapter.create(novel=novel, number=1, name='第一集', content='天台夜雨。')

    # Legacy running task without creative_method stored: default call (1.5) reuses it, explicit 1.0 raises 409
    legacy_running = await AiTask.create(
        task_type=AiTaskTypeEnum.storyboard.value,
        status=TaskStatusEnum.pending.value,
        request_params={'chapter_id': chapter.id},
    )
    reused = await scene_controller.generate(chapter.id)
    assert reused.id == legacy_running.id

    with pytest.raises(HTTPException) as conflict:
        await scene_controller.generate(chapter.id, skill_id=0)
    assert conflict.value.status_code == 409


@pytest.mark.asyncio
async def test_focus_targets_keep_chapter_scope_make_focused_shared_assets_writable_and_block_cross_chapter():
    conversation, request, _ = await session_fixture(runtime='deepagents')
    ch1_scene = await Scene.get(chapter_id=request.chapter_id)
    ch2 = await Chapter.create(novel_id=conversation.novel_id, number=2, name='第二章', content='跨章内容')
    ch2_scene = await Scene.create(chapter=ch2, sequence=1, prompt='第二章站台', duration=5)

    shared_hero = await Asset.create(
        novel_id=conversation.novel_id,
        canonical_name='苏玄',
        asset_type=1,
        description='黑衣青年',
        base_traits='写实风格，16:9 横版参考图。\n\n**主体人物设定**：黑衣青年站在灰底前。\n\n**面部与发型**：黑发束冠\n**服装与配饰**：玄黑长袍\n**体态与辨识特征**：身姿挺拔',
        is_global=True,
        source_chapters=[1, 2],
    )
    unfocused_global = await Asset.create(
        novel_id=conversation.novel_id,
        canonical_name='凌清寒',
        asset_type=1,
        description='白衣女子',
        base_traits=shared_hero.base_traits.replace('黑衣青年', '白衣女子'),
        is_global=True,
        source_chapters=[1, 2],
    )
    ch2_only_asset = await Asset.create(
        novel_id=conversation.novel_id,
        canonical_name='第二章专属道具',
        asset_type=3,
        description='青铜钥匙',
        base_traits='写实风格，16:9 横版参考图。\n\n**道具主体设定**：青铜钥匙静置白底。\n\n**材质与结构**：青铜材质\n**尺寸与比例**：掌心大小\n**细节特征**：刻有云纹',
        is_global=False,
        source_chapters=[2],
    )
    shared_variant = await AssetVariant.create(
        asset=shared_hero,
        name='战损装',
        description='左袖破损',
        base_traits=shared_hero.base_traits.replace('玄黑长袍', '左袖破损的玄黑长袍'),
        chapter_numbers=[1, 2],
    )

    focused_req = request.model_copy(update={
        'targets': [],
        'focus_targets': [
            AgentTarget(kind='scene', id=ch1_scene.id),
            AgentTarget(kind='asset', id=shared_hero.id),
            AgentTarget(kind='variant', id=shared_variant.id),
        ],
        'workspace_context': WorkspaceContext(phase='storyboard'),
        'write_scope': 'chapter',
    })
    task = await agent_sessions.submit(conversation, focused_req, AuthContext())
    service = CreationChanges(novel_id=conversation.novel_id, task_id=task.id, request=focused_req, max_batch_size=8)
    await AiTask.filter(id=task.id).update(status=TaskStatusEnum.running.value)

    ctx = await service.prepare_context()
    assert ctx['workspace_context'] == {'phase': 'storyboard'}
    assert {item['id'] for item in ctx['focused_objects']} == {ch1_scene.id, shared_hero.id, shared_variant.id}

    # 1. Focused scene and focused shared/global asset & variant are directly writable without extra read
    from prompts.storyboard import format_storyboard_prompt
    from test.test_services.test_storyboard_prompts import _shot
    valid_new_scene_prompt = format_storyboard_prompt(_shot(2, '雨滴落在伞尖。').model_copy(update={
        'visual_prose': '雨滴落在伞尖。',
        'actions': ['0s-4s: 雨滴顺着伞尖滴落。'],
    }))
    await service.apply(
        CreationChangeSet.model_validate({'operations': [
            {'operation': 'update_scene', 'scene_id': ch1_scene.id, 'fields': {'prompt': '雨夜站台，暖黄路灯。'}},
            {'operation': 'update_setting', 'target': {'kind': 'variant', 'id': shared_variant.id}, 'fields': {'description': '战损染尘'}},
            {'operation': 'update_setting', 'target': {'kind': 'asset', 'id': shared_hero.id}, 'fields': {'description': '黑衣仗剑青年'}},
            {'operation': 'create_scene', 'client_ref': 'inserted', 'after': ch1_scene.id, 'description': '特写镜头', 'duration': 4, 'prompt': valid_new_scene_prompt},
        ]}),
        tool_call_id='focus-write-ok',
    )
    assert await Scene.filter(chapter_id=request.chapter_id).count() == 2

    # 2. Unfocused global/shared asset is STILL protected from accidental chapter-mode edits
    await service.read([AgentTarget(kind='asset', id=unfocused_global.id)])
    with pytest.raises(ValueError, match='跨章共享设定'):
        await service.apply(
            CreationChangeSet.model_validate({'operations': [
                {'operation': 'update_setting', 'target': {'kind': 'asset', 'id': unfocused_global.id}, 'fields': {'description': '误改全局设定'}},
            ]}),
            tool_call_id='unfocused-global-blocked',
        )

    # 3. Even if passed in focus_targets, cross-chapter Scene or Chapter-2-exclusive Asset is strictly blocked
    cross_req = focused_req.model_copy(update={
        'request_id': uuid4(),
        'focus_targets': [
            AgentTarget(kind='scene', id=ch2_scene.id),
            AgentTarget(kind='asset', id=ch2_only_asset.id),
        ],
    })
    cross_service = CreationChanges(novel_id=conversation.novel_id, task_id=task.id, request=cross_req, max_batch_size=8)
    await cross_service.prepare_context()
    with pytest.raises(ValueError, match='不在本轮章节范围'):
        await cross_service.apply(
            CreationChangeSet.model_validate({'operations': [
                {'operation': 'update_scene', 'scene_id': ch2_scene.id, 'fields': {'prompt': '越权改第二章'}},
            ]}),
            tool_call_id='cross-scene-blocked',
        )
    with pytest.raises(ValueError, match='不在本轮章节范围'):
        await cross_service.apply(
            CreationChangeSet.model_validate({'operations': [
                {'operation': 'update_setting', 'target': {'kind': 'asset', 'id': ch2_only_asset.id}, 'fields': {'description': '越权改第二章专属道具'}},
            ]}),
            tool_call_id='cross-asset-blocked',
        )

    # 4. Cross-project focus_targets rejected at session validation with 404
    other_novel = await Novel.create(name='他人的作品')
    other_ch = await Chapter.create(novel=other_novel, number=1, name='第一章', content='x')
    other_scene = await Scene.create(chapter=other_ch, sequence=1, prompt='x', duration=4)
    with pytest.raises(HTTPException) as not_found:
        await agent_sessions.validate_scope(
            conversation.novel_id,
            focused_req.model_copy(update={'focus_targets': [AgentTarget(kind='scene', id=other_scene.id)]}),
        )
    assert not_found.value.status_code == 404


@pytest.mark.asyncio
async def test_read_only_mode_hides_all_write_and_production_tools():
    conversation, request, _ = await session_fixture(runtime='deepagents')
    ro_req = request.model_copy(update={'targets': [], 'write_scope': 'read_only'})
    task = await agent_sessions.submit(conversation, ro_req, AuthContext())
    changes = CreationChanges(novel_id=conversation.novel_id, task_id=task.id, request=ro_req, max_batch_size=8)
    legacy = PromptEditService(novel_id=conversation.novel_id, task_id=task.id, allowed_targets=set(), max_batch_size=8)
    deps = CreationAgentDeps(service=legacy, changes=changes, context={})

    async def noop():
        return None

    tools = await business_tools(deps, FunctionModel(stream_function=lambda m, i: iter(())), noop)
    names = {tool.name for tool in tools}
    assert 'list_available_skills' in names
    assert 'get_creation_context' in names
    forbidden = {
        'apply_creation_changes', 'revise_creation_object', 'patch_creation_prompts',
        'create_creation_setting', 'undo_creation_change', 'submit_production',
        'remember_creation_constraints', 'revise_episode_script', 'edit_storyboard_sheet',
        'link_scene_references',
    }
    assert names.isdisjoint(forbidden)


@pytest.mark.asyncio
async def test_deep_structure_insert_split_merge_delete_declaration_and_single_undo(monkeypatch, tmp_path):
    from models.config import GeneralConfig
    await GeneralConfig.update_or_create(id=1, defaults={'prompt_language': 'zh'})
    conversation, request, _ = await session_fixture(runtime='deepagents')
    monkeypatch.setattr(settings, 'CREATION_AGENT_CHECKPOINT_PATH', str(tmp_path / 'structure.db'))
    s1 = await Scene.get(chapter_id=request.chapter_id)
    s1.duration = 6
    s1.description = '第一镜'
    s1.prompt = '空站台远景。'
    await s1.save()
    s2 = await Scene.create(chapter_id=request.chapter_id, sequence=2, description='第二镜', duration=4, prompt='列车进站。')

    snap_initial = await business_snapshot(conversation.novel_id)

    # Turn 1: Try deleting s2 WITHOUT declaring delete capability first -> rejected; then declare delete + split s1 & remove s2 in one batch
    step = 0

    async def respond_turn1(messages, info):
        nonlocal step
        step += 1
        tool_names = {t.name for t in info.function_tools}
        assert 'apply_creation_changes' in tool_names
        if step == 1:
            yield {0: DeltaToolCall(name='read_creation_objects', tool_call_id='read-s2', json_args=json.dumps({
                'targets': [{'kind': 'scene', 'id': s2.id}],
            }))}
        elif step == 2:
            # Attempt delete before declaring capability -> must fail with capability gate
            yield {0: DeltaToolCall(name='apply_creation_changes', tool_call_id='undeclared-del', json_args=json.dumps({
                'operations': [{'operation': 'delete', 'target': {'kind': 'scene', 'id': s2.id}}],
            }))}
        elif step == 3:
            from pydantic_ai.messages import RetryPromptPart, ToolReturnPart
            returns = [str(p.content) for m in messages for p in m.parts if isinstance(p, (ToolReturnPart, RetryPromptPart))]
            assert any('未启用所需写入能力' in r or '删除能力' in r for r in returns), returns
            # Declare delete capability explicitly
            yield {0: DeltaToolCall(name='get_creation_context', tool_call_id='declare-del', json_args=json.dumps({
                'capabilities': ['delete'],
            }))}
        elif step == 4:
            # Split s1 into two 3s shots + soft-delete s2 in one atomic CreationChangeSet
            yield {0: DeltaToolCall(name='apply_creation_changes', tool_call_id='batch-struct', json_args=json.dumps({
                'operations': [
                    {'operation': 'update_scene', 'scene_id': s1.id, 'fields': {'duration': 3, 'description': '第一镜前半', 'prompt': '0s-3s: 空站台远景。'}},
                    {'operation': 'create_scene', 'client_ref': 'split_tail', 'after': s1.id, 'duration': 3, 'description': '第一镜后半', 'prompt': '0s-3s: 站台灯光闪烁。'},
                    {'operation': 'delete', 'target': {'kind': 'scene', 'id': s2.id}},
                ],
            }))}
        else:
            yield '已完成分镜拆分与合并清理。'

    monkeypatch.setattr('services.creation_agent.handler.configured_model', lambda *a, **kw: FunctionModel(stream_function=respond_turn1))
    req1 = request.model_copy(update={
        'request_id': uuid4(),
        'targets': [],
        'focus_targets': [AgentTarget(kind='scene', id=s1.id)],
        'workspace_context': WorkspaceContext(phase='storyboard'),
        'write_scope': 'chapter',
        'message': '把第一镜拆成两个3秒镜头，并删掉第二镜',
    })
    task1 = await agent_sessions.submit(conversation, req1, AuthContext())
    executor = AiTaskExecutor()
    executor.register(AiTaskTypeEnum.creation_agent, CreationAgentTaskHandler())
    await executor.run(task1)
    await task1.refresh_from_db()
    assert task1.status == 3, task1.error_message
    assert step == 5  # Proves step 2 failed and step 4 succeeded after declaration

    changes = await PromptChange.filter(task_id=task1.id)
    assert len(changes) == 1
    change_id = changes[0].id
    active_scenes = await Scene.filter(chapter_id=request.chapter_id).order_by('sequence')
    assert [sc.description for sc in active_scenes] == ['第一镜前半', '第一镜后半']
    assert [sc.sequence for sc in active_scenes] == [1, 2]
    # s2 is soft-archived, not physically deleted
    assert await Scene.with_deleted().filter(id=s2.id).exists()

    # Turn 2: Single undo_creation_change restores exact business_snapshot
    undo_step = 0

    async def respond_turn2(messages, info):
        nonlocal undo_step
        undo_step += 1
        if undo_step == 1:
            yield {0: DeltaToolCall(name='undo_creation_change', tool_call_id='undo-1', json_args=json.dumps({
                'change_id': change_id,
            }))}
        else:
            yield '已撤销刚才的分镜调整。'

    monkeypatch.setattr('services.creation_agent.handler.configured_model', lambda *a, **kw: FunctionModel(stream_function=respond_turn2))
    req2 = req1.model_copy(update={'request_id': uuid4(), 'message': '撤销刚才的修改'})
    task2 = await agent_sessions.submit(conversation, req2, AuthContext())
    await executor.run(task2)
    await task2.refresh_from_db()
    assert task2.status == 3, task2.error_message
    assert await business_snapshot(conversation.novel_id) == snap_initial

    # Turn 3 & 4: Reorder s2 to the front (after=0) and restore via single undo_creation_change
    reorder_step = 0

    async def respond_turn3(messages, info):
        nonlocal reorder_step
        reorder_step += 1
        if reorder_step == 1:
            yield {0: DeltaToolCall(name='read_creation_objects', tool_call_id='read-s2-move', json_args=json.dumps({
                'targets': [{'kind': 'scene', 'id': s2.id}],
            }))}
        elif reorder_step == 2:
            yield {0: DeltaToolCall(name='apply_creation_changes', tool_call_id='move-s2-front', json_args=json.dumps({
                'operations': [{'operation': 'update_scene', 'scene_id': s2.id, 'fields': {'after': 0}}],
            }))}
        else:
            yield '已将第二镜调到开头。'

    monkeypatch.setattr('services.creation_agent.handler.configured_model', lambda *a, **kw: FunctionModel(stream_function=respond_turn3))
    req3 = req1.model_copy(update={'request_id': uuid4(), 'message': '把第二镜调到第一镜前面'})
    task3 = await agent_sessions.submit(conversation, req3, AuthContext())
    await executor.run(task3)
    await task3.refresh_from_db()
    assert task3.status == 3, task3.error_message
    reordered = await Scene.filter(chapter_id=request.chapter_id).order_by('sequence')
    assert [sc.id for sc in reordered] == [s2.id, s1.id]
    reorder_change = await PromptChange.get(task_id=task3.id)

    undo_move_step = 0

    async def respond_turn4(messages, info):
        nonlocal undo_move_step
        undo_move_step += 1
        if undo_move_step == 1:
            yield {0: DeltaToolCall(name='undo_creation_change', tool_call_id='undo-move', json_args=json.dumps({
                'change_id': reorder_change.id,
            }))}
        else:
            yield '已恢复分镜顺序。'

    monkeypatch.setattr('services.creation_agent.handler.configured_model', lambda *a, **kw: FunctionModel(stream_function=respond_turn4))
    req4 = req1.model_copy(update={'request_id': uuid4(), 'message': '撤销调序'})
    task4 = await agent_sessions.submit(conversation, req4, AuthContext())
    await executor.run(task4)
    await task4.refresh_from_db()
    assert task4.status == 3, task4.error_message
    assert await business_snapshot(conversation.novel_id) == snap_initial


@pytest.mark.asyncio
async def test_list_available_skills_and_revise_creation_object_with_skill_id(monkeypatch, tmp_path):
    conversation, request, config = await session_fixture(runtime='deepagents')
    config.supports_strict_output = True
    await config.save()
    monkeypatch.setattr(settings, 'CREATION_AGENT_CHECKPOINT_PATH', str(tmp_path / 'skills.db'))

    video_cfg = await AiModelConfig.create(
        name='HappyWan 2.6',
        model='happywan-2.6-i2v',
        task_type=AiTaskTypeEnum.video.value,
        video_model_type='wan_3',
        api_protocol='dashscope',
        base_url='https://video.invalid/v1',
        api_key='sk-test',
        is_active=True,
    )
    await Novel.filter(id=conversation.novel_id).update(video_model_config_id=video_cfg.id)

    custom = await user_skills.save_skill(0, UserSkillInput(
        task='storyboard',
        name='悬疑冷调分镜',
        description='强调局部特写与悬念留白',
        instructions='每个镜头先给局部遮挡物，再缓慢揭示主体。',
    ))
    foreign = await user_skills.save_skill(999, UserSkillInput(
        task='storyboard',
        name='他人私有技能',
        instructions='他人私有内容',
    ))

    scene = await Scene.get(chapter_id=request.chapter_id)
    strict_calls = mock_model(monkeypatch, {'prompt': '局部雨伞遮挡视线，缓慢上移揭示空站台。'})
    observed_tool_payloads = []
    turn = 0

    async def respond(messages, info):
        nonlocal turn
        turn += 1
        if turn == 1:
            yield {0: DeltaToolCall(name='list_available_skills', tool_call_id='list-skills', json_args=json.dumps({
                'task': 'storyboard',
            }))}
        elif turn == 2:
            from pydantic_ai.messages import ToolReturnPart
            returns = [p.content for m in messages for p in m.parts if isinstance(p, ToolReturnPart)]
            observed_tool_payloads.append(returns[-1])
            yield {0: DeltaToolCall(name='list_available_skills', tool_call_id='read-custom', json_args=json.dumps({
                'task': 'storyboard', 'skill_id': custom['id'],
            }))}
        elif turn == 3:
            from pydantic_ai.messages import ToolReturnPart
            returns = [p.content for m in messages for p in m.parts if isinstance(p, ToolReturnPart)]
            observed_tool_payloads.append(returns[-1])
            # Foreign skill read must fail cleanly
            yield {0: DeltaToolCall(name='list_available_skills', tool_call_id='read-foreign', json_args=json.dumps({
                'task': 'storyboard', 'skill_id': foreign['id'],
            }))}
        elif turn == 4:
            yield {0: DeltaToolCall(name='revise_creation_object', tool_call_id='revise-with-skill', json_args=json.dumps({
                'target': {'kind': 'scene', 'id': scene.id},
                'instructions': '按悬疑冷调技能改写本镜',
                'skill_id': custom['id'],
            }))}
        else:
            yield '已按悬疑冷调分镜技能改写当前镜头。'

    from services.creation_agent import handler as handler_mod
    real_configured = handler_mod.configured_model

    def route_model(*a, **kw):
        if kw.get('output_contract') is not None:
            return real_configured(*a, **kw)
        return FunctionModel(stream_function=respond)

    monkeypatch.setattr('services.creation_agent.handler.configured_model', route_model)
    req = request.model_copy(update={
        'request_id': uuid4(),
        'targets': [],
        'focus_targets': [AgentTarget(kind='scene', id=scene.id)],
        'write_scope': 'chapter',
        'message': '用悬疑冷调分镜技能改写这镜',
    })
    task = await agent_sessions.submit(conversation, req, AuthContext())
    executor = AiTaskExecutor()
    executor.register(AiTaskTypeEnum.creation_agent, CreationAgentTaskHandler())
    await executor.run(task)
    await task.refresh_from_db()
    assert task.status == 3, task.error_message

    summary_payload = json.loads(observed_tool_payloads[0]) if isinstance(observed_tool_payloads[0], str) else observed_tool_payloads[0]
    items_by_id = {item['id']: item for item in summary_payload['skills']['storyboard']['items']}
    assert -1 in items_by_id and 0 in items_by_id and custom['id'] in items_by_id
    assert items_by_id[-1]['entry_path'] == '/skills/novelvids-storyboard-v15/SKILL.md'
    assert items_by_id[0]['entry_path'] == '/skills/novelvids-storyboard/SKILL.md'
    assert items_by_id[custom['id']]['entry_path'] == f"/user_skills/skill-{custom['id']}/SKILL.md"
    assert foreign['id'] not in items_by_id
    assert summary_payload['current_video_model']['name'] == 'HappyWan 2.6'
    assert summary_payload['current_video_model']['optimizer_skill'] == 'happywan-pe'

    detail_payload = json.loads(observed_tool_payloads[1]) if isinstance(observed_tool_payloads[1], str) else observed_tool_payloads[1]
    assert '局部遮挡物' in detail_payload['skill']['instructions']
    assert detail_payload['skill']['entry_path'] == f"/user_skills/skill-{custom['id']}/SKILL.md"

    # Verify strict call received the custom skill instructions
    assert len(strict_calls) == 1
    assert '局部遮挡物' in json.dumps(strict_calls[0], ensure_ascii=False)
    assert (await Scene.get(id=scene.id)).prompt == '局部雨伞遮挡视线，缓慢上移揭示空站台。'


@pytest.mark.asyncio
async def test_save_scene_prompts_enforces_timing_and_dependencies_with_zero_false_positives():
    conversation, request, _ = await session_fixture(runtime='deepagents')
    scene = await Scene.get(chapter_id=request.chapter_id)
    scene.duration = 6
    await scene.save()
    hero = await Asset.create(
        novel_id=conversation.novel_id,
        canonical_name='林岚',
        asset_type=1,
        description='短发风衣女子',
        base_traits='短发风衣女子',
        source_chapters=[1],
    )
    await scene.assets.add(hero)

    task = await agent_sessions.submit(conversation, request, AuthContext())
    await AiTask.filter(id=task.id).update(status=TaskStatusEnum.running.value)
    service = CreationChanges(novel_id=conversation.novel_id, task_id=task.id, request=request, max_batch_size=8)
    await service.read([AgentTarget(kind='scene', id=scene.id)])

    # 1. Real out-of-range action timelines MUST be blocked
    for bad_timeline in (
        '0s-9s: @{林岚}走过站台。',
        '动作时间轴：0s-3s: 站定；3s-7.5s: 转身。',
        '时间范围：0s-8s\n@{林岚}抬头。',
        '[0s-8s] @{林岚}转身。',
        '【镜头1 · 0s-9s】@{林岚}转身。',
        '4s-2s: 倒序时间轴。',
    ):
        with pytest.raises(ValueError, match='时间轴超出分镜时长'):
            await service.save_scene_prompts({scene.id: bad_timeline}, tool_call_id=f'bad-{hash(bad_timeline)}')

    # 2. Unregistered @{...} asset reference MUST be blocked
    with pytest.raises(ValueError, match='未提供的资产'):
        await service.save_scene_prompts({scene.id: '0s-5s: @{未登记路人}走过站台。'}, tool_call_id='bad-ref')

    # 3. Zero false positives on decades, English s-words, shot labels, shutter speeds, relative pauses, and 1.5 format
    valid_prompts = [
        '80-90s 复古胶片质感，80s-90s 与 1990s-2000s 港风霓虹，@{林岚}停顿 1-2s 后转身。',
        '[Visual Aesthetic]: 10-15 shots of rain, 2-3 steps forward, 3-5 silhouettes, shutter 1/50s - 1/100s.',
        '镜头 3 - 2.5s 推近，Shot 4 - 2.0s 定格在@{林岚}侧脸。',
        '### 画面描写\n\n[画面美学风格]：Live-action digital cinema.\n\n镜号：1 | 场次：夜晚 | 站台 | 3.5s | 中景 | 平视 | 固定 | （<林岚>站在站台）<林岚>停顿 1-2s 后握紧雨伞。 | 备注：无\n台词：无对白\n音效：雨声',
        '0s-6s: @{林岚}握伞站在站台中央。',
    ]
    for idx, valid in enumerate(valid_prompts):
        CreationOperations.validate_timing(valid, 6.0)
        await service.read([AgentTarget(kind='scene', id=scene.id)])
        await service.save_scene_prompts({scene.id: valid}, tool_call_id=f'valid-{idx}')
        assert (await Scene.get(id=scene.id)).prompt == valid


@pytest.mark.parametrize('language', ['zh', 'en'])
def test_deep_agent_prompt_includes_focus_skill_and_delete_declaration_rules(language):
    rendered = instructions(language, {'focused_objects': [{'kind': 'scene', 'id': 1}], 'workspace_context': {'phase': 'storyboard'}})
    assert f'language={language}' in rendered
    assert 'list_available_skills' in rendered
    assert 'focused_targets' in rendered
    assert "capabilities=['delete']" in rendered
    assert 'skill_id' in LIST_AVAILABLE_SKILLS_DESCRIPTION
    assert 'revise_creation_object' in rendered
    assert '严格区分工作台「分镜卡片（scene' in rendered
    assert '100% 完整保留该分镜原有的全部子镜头' in rendered


@pytest.mark.asyncio
async def test_create_scene_links_catalog_assets_without_prereading_asset_prompts_and_rejects_foreign():
    conversation, request, _ = await session_fixture(runtime='deepagents')
    hero = await Asset.create(
        novel_id=conversation.novel_id, canonical_name='林岚', asset_type=1,
        description='灰色风衣短发女子', base_traits='灰色风衣短发女子', source_chapters=[1], is_global=False,
    )
    platform = await Asset.create(
        novel_id=conversation.novel_id, canonical_name='站台', asset_type=2,
        description='雨夜水泥站台', base_traits='雨夜水泥站台', source_chapters=[1], is_global=False,
    )
    foreign_novel = await Novel.create(name='外部作品')
    foreign_asset = await Asset.create(novel=foreign_novel, canonical_name='外部角色', asset_type=1, is_global=True)

    anchor = await Scene.get(chapter_id=request.chapter_id)
    req = request.model_copy(update={
        'targets': [],
        'focus_targets': [AgentTarget(kind='scene', id=anchor.id)],
        'write_scope': 'chapter',
    })
    task = await agent_sessions.submit(conversation, req, AuthContext())
    task.status = 2
    await task.save(update_fields=['status'])
    service = CreationChanges(novel_id=conversation.novel_id, task_id=task.id, request=req, max_batch_size=8)
    await service.prepare_context()

    # Linking registered project assets on create_scene succeeds directly without reading each asset's full prompt,
    # and CreateScene.structure unambiguously inherits description/duration/sequence when omitted inside structure.
    from test.test_services.test_storyboard_prompts import _shot
    shot_dict = _shot(2, '@{林岚}低头看向@{站台}。').model_copy(update={
        'visual_prose': '@{林岚}低头看向@{站台}。',
        'actions': ['0s-4s: @{林岚}低头看向@{站台}地面。'],
    }).model_dump()
    shot_dict.pop('sequence', None)
    shot_dict.pop('description', None)
    shot_dict.pop('duration', None)
    saved = await service.apply(
        CreationChangeSet.model_validate({'operations': [{
            'operation': 'create_scene',
            'client_ref': 'umbrella',
            'after': anchor.id,
            'duration': 4,
            'description': '伞尖滴水',
            'assets': [hero.id, platform.id],
            'structure': shot_dict,
        }]}),
        tool_call_id='insert-with-catalog-assets',
    )
    from prompts.storyboard import format_storyboard_prompt
    prompt = format_storyboard_prompt(_shot(2, '@{林岚}低头看向@{站台}。').model_copy(update={
        'visual_prose': '@{林岚}低头看向@{站台}。',
        'actions': ['0s-4s: @{林岚}低头看向@{站台}地面。'],
    }))
    created = await Scene.get(id=saved.changes[0]['target_id'])
    assert sorted(await created.assets.all().values_list('id', flat=True)) == sorted([hero.id, platform.id])

    # Modifying an unread asset itself STILL requires reading it first
    with pytest.raises(ValueError, match='先读取对象详情'):
        await service.apply(
            CreationChangeSet.model_validate({'operations': [{
                'operation': 'update_setting',
                'target': {'kind': 'asset', 'id': hero.id},
                'fields': {'description': '未经读取直接覆盖设定'},
            }]}),
            tool_call_id='unread-setting-write-blocked',
        )

    # Linking a foreign project's asset ID is rejected
    with pytest.raises(ValueError):
        await service.apply(
            CreationChangeSet.model_validate({'operations': [{
                'operation': 'create_scene',
                'client_ref': 'foreign_ref',
                'after': anchor.id,
                'duration': 4,
                'description': '越权引用',
                'assets': [foreign_asset.id],
                'prompt': prompt,
            }]}),
            tool_call_id='foreign-asset-link-blocked',
        )


@pytest.mark.parametrize('language', ['zh', 'en'])
def test_authorization_prompt_contract_preserves_language_and_parameter_rules(language):
    from prompts.skill_pack import SkillSnapshot, instructions as render_skill, snapshot_skills

    snapshot = SkillSnapshot.model_validate(snapshot_skills())
    rendered = render_skill(snapshot, language, 'authorization')
    assert f'language={language}' in rendered
    for keyword in (
        'source_quote',
        'focused_targets',
        'storyboard_options',
        'video_options',
        'media_model_config_id',
        'replace_existing',
        'storyboard_skills',
        'video_models',
    ):
        assert keyword in rendered


@pytest.mark.asyncio
async def test_storyboard_and_video_proposal_parameters_require_confirmation_sanitize_ids_and_passthrough():
    from unittest.mock import AsyncMock, patch
    from models.ai_task import AiTask
    from models.creation_agent import AgentMessage
    from schemas.agent_workflow import ProductionAuthorization, ProductionIntent
    from schemas.creation_agent import AgentRunRequest
    from services.creation_agent.authorization import pending_production, resolve_production_intents
    from services.creation_agent.intent_tools import submit_intent
    from services.creation_agent.production import conversation_for_task
    from services.creation_agent.skill_execution import SkillExecution, current_execution, prepare_workflow
    from test.test_services.test_skill_workflow import enabled_project

    novel, chapter, _ = await enabled_project()
    focused_scene = await Scene.create(chapter=chapter, sequence=1, description='雨夜站台', duration=6, prompt='雨夜站台')
    active_video = await AiModelConfig.create(
        name='HappyWan 2.6',
        model='happywan-2.6-i2v',
        task_type=AiTaskTypeEnum.video.value,
        video_model_type='wan_3',
        api_protocol='dashscope',
        base_url='https://video.invalid/v1',
        api_key='sk-test',
        is_active=True,
    )
    inactive_image = await AiModelConfig.create(
        name='Disabled Sheet Model',
        model='disabled-image',
        task_type=AiTaskTypeEnum.reference_image.value,
        api_protocol='openai',
        base_url='https://img.invalid/v1',
        api_key='sk-test',
        is_active=False,
    )

    msg_text = '请用分镜解析 1.5 重新生成本章分镜，单镜最长 10 秒，目标视频模型选 HappyWan 2.6，并开启空间定位图；再把当前镜头按 1080p 生成视频'
    workflow = await prepare_workflow({'novel_id': novel.id, 'prompt_language': 'zh'})
    task = await AiTask.create(task_type=7, status=2, request_params=workflow)
    assistant = await conversation_for_task(task)
    user_msg = await AgentMessage.get(task=task, role='user')
    request = AgentRunRequest(
        request_id=uuid4(),
        message=msg_text,
        chapter_id=chapter.id,
        targets=[],
        focus_targets=[AgentTarget(kind='scene', id=focused_scene.id)],
        workspace_context=WorkspaceContext(phase='storyboard'),
        write_scope='chapter',
    )
    user_msg.run_input = request.model_dump(mode='json')
    await user_msg.save()

    execution = SkillExecution({**workflow, 'task_id': str(task.id)}, assistant, AsyncMock())
    execution.generate = AsyncMock(return_value=ProductionAuthorization.model_validate({
        'intents': [
            {
                'operation': 'storyboard',
                'target_id': chapter.id,
                'source_quote': '请用分镜解析 1.5 重新生成本章分镜，单镜最长 10 秒，目标视频模型选 HappyWan 2.6，并开启空间定位图',
                'replace_existing': True,
                'storyboard_options': {
                    'skill_id': -1,
                    'shot_duration_max': 10,
                    'video_model_config_id': active_video.id,
                    'generate_blocking_maps': True,
                    # Inactive image model ID must be sanitized to None
                    'sheet_model_config_id': inactive_image.id,
                },
            },
            {
                'operation': 'video',
                'target_id': focused_scene.id,
                'source_quote': '再把当前镜头按 1080p 生成视频',
                'media_model_config_id': active_video.id,
                'video_options': {'resolution': '1080p'},
            },
        ],
    }))

    token = current_execution.set(execution)
    try:
        # 1. Unconfirmed proposal MUST NOT grant execution or create child tasks
        resolved = await resolve_production_intents(request, novel.id, user_msg)
        assert resolved.production_intents == []
        assert await AiTask.filter(task_type__in=[3, 4]).count() == 0

        # Verify classifier received real catalogs & focused_targets
        gen_ctx = execution.generate.call_args.args[1]
        assert any(s['id'] == -1 for s in gen_ctx['storyboard_skills'])
        assert any(m['id'] == active_video.id for m in gen_ctx['video_models'])
        assert gen_ctx['focused_targets'][0]['id'] == focused_scene.id

        # 2. Pending confirmation card exposes human-readable summary & omits unrequested video defaults
        proposal = await pending_production(task.id)
        sb_label = proposal['labels'][0]['target_label']
        assert '覆盖重拆' in sb_label
        assert '分镜解析 1.5' in sb_label
        assert '≤10s' in sb_label
        assert 'HappyWan 2.6' in sb_label
        assert '空间定位图' in sb_label
        vid_label = proposal['labels'][1]['target_label']
        assert 'HappyWan 2.6' in vid_label and '1080p' in vid_label

        raw_sb_proposal = proposal['intents'][0]
        assert raw_sb_proposal['storyboard_options']['sheet_model_config_id'] is None
        raw_vid_proposal = proposal['intents'][1]
        assert raw_vid_proposal['video_options'] == {'resolution': '1080p'}

        # 3. After confirmation, submit_intent forwards every storyboard parameter to scene_controller.generate
        sb_intent = ProductionIntent.model_validate(raw_sb_proposal)
        confirmed = request.model_copy(update={'production_intents': [sb_intent]})
        fake_sb_task = await AiTask.create(task_type=3, status=1, request_params={'chapter_id': chapter.id})
        with patch('controllers.scene.scene_controller.generate', new_callable=AsyncMock, return_value=fake_sb_task) as mock_gen:
            receipt = await submit_intent(sb_intent, request=confirmed, novel_id=novel.id)
            assert receipt == {'task_id': str(fake_sb_task.id), 'status': 'submitted'}
            mock_gen.assert_awaited_once_with(
                chapter.id,
                replace_existing=True,
                team_id=None,
                user_id=None,
                skill_id=-1,
                shot_duration_max=10,
                video_model_config_id=active_video.id,
                generate_blocking_maps=True,
            )
    finally:
        current_execution.reset(token)


@pytest.mark.asyncio
async def test_compacted_apply_creation_changes_schema_and_legacy_structured_visual_edit():
    from langchain_core.utils.function_calling import convert_to_openai_tool

    conversation, request, _ = await session_fixture(runtime='deepagents')
    req = request.model_copy(update={'targets': [], 'write_scope': 'chapter'})
    task = await agent_sessions.submit(conversation, req, AuthContext())
    task.status = 2
    await task.save(update_fields=['status'])
    changes = CreationChanges(novel_id=conversation.novel_id, task_id=task.id, request=req, max_batch_size=8)
    legacy = PromptEditService(novel_id=conversation.novel_id, task_id=task.id, allowed_targets=set(), max_batch_size=8)
    deps = CreationAgentDeps(service=legacy, changes=changes, context={})

    async def noop():
        return None

    tools = await business_tools(deps, FunctionModel(stream_function=lambda m, i: iter(())), noop)
    batch_tool = next(t for t in tools if t.name == 'apply_creation_changes')
    assert '空间定位图由工作台生成' in batch_tool.description
    oai_json = json.dumps(convert_to_openai_tool(batch_tool), ensure_ascii=False)
    assert len(oai_json) < 10000
    assert 'BlockingMap' not in oai_json

    from services.creation_agent.reliability import NON_REPAIR_TOOLS
    assert {'read_file', 'ls', 'glob', 'grep', 'list_available_skills'} <= NON_REPAIR_TOOLS

    # 1) Pre-agent-skills-v1 structured scene (including an existing blocking_map) can update fields.visual
    #    under SkillExecution without reformatting untouched legacy narration/dialogue or losing blocking_map.
    from unittest.mock import AsyncMock
    from prompts.storyboard import format_storyboard_prompt
    from services.creation_agent.skill_execution import SkillExecution, current_execution, prepare_workflow
    from test.test_services.test_storyboard_prompts import _shot
    from schemas.scene import BlockingMap
    existing_map = BlockingMap.model_validate({
        'orientation': '北在上',
        'assets': [{'name': '站台柱', 'x': 50, 'y': 50}],
        'cameras': [{'x': 20, 'y': 80, 'target': '站台柱'}],
    })
    shot_cfg = _shot(1, '空站台远景。').model_copy(update={
        'duration': '4s',
        'description': '第一镜',
        'spatial_relationships': '站台空旷。',
        'visual_prose': '空站台远景。',
        'actions': ['0s-4s: 雨水落下。'],
        'narration': ['远处传来列车的声音。'],
        'dialogue': [],
        'blocking_map': existing_map,
    })
    scene = await Scene.get(chapter_id=request.chapter_id)
    await scene.fetch_related('chapter__novel')
    strategy = scene.chapter.novel.storyboard_strategy
    from services.storyboard.strategies import storyboard_strategy_factory
    resolved_strategy = storyboard_strategy_factory.resolve(strategy)
    scene.duration = 4
    scene.description = '第一镜'
    scene.prompt = format_storyboard_prompt(shot_cfg, 'zh', entities=[], strategy=resolved_strategy)
    scene.prompt_params = {
        **shot_cfg.model_dump(exclude={'sequence', 'description', 'duration'}),
        'prompt_language': 'zh',
    }
    await scene.save()

    # 2) Pure handmade freeform scene (non-agent-skills-v1, empty prompt_params)
    handmade = await Scene.create(
        chapter_id=request.chapter_id,
        sequence=2,
        duration=5,
        description='手工第二镜',
        prompt='雨夜站台近景，冷白顶光落在黑色雨伞边缘，雨水顺伞骨滑落。',
        prompt_params={},
    )

    workflow = await prepare_workflow({'novel_id': conversation.novel_id, 'prompt_language': 'zh'})
    token = current_execution.set(SkillExecution({**workflow, 'task_id': str(task.id)}, None, AsyncMock()))
    try:
        await changes.read([AgentTarget(kind='scene', id=scene.id), AgentTarget(kind='scene', id=handmade.id)])
        await changes.apply(
            CreationChangeSet.model_validate({
                'operations': [{
                    'operation': 'update_scene',
                    'scene_id': scene.id,
                    'fields': {'visual': {'lighting_and_atmosphere': '柔和的暖黄色灯光'}},
                }],
            }),
            tool_call_id='legacy-visual-tweak',
        )
        # Pure handmade text rejects structured fields.visual with explicit guidance and updates cleanly via prompt_replacements
        with pytest.raises(ValueError, match='手工文本'):
            await changes.apply(
                CreationChangeSet.model_validate({
                    'operations': [{
                        'operation': 'update_scene',
                        'scene_id': handmade.id,
                        'fields': {'visual': {'lighting_and_atmosphere': '柔和的暖黄色灯光'}},
                    }],
                }),
                tool_call_id='handmade-visual-rejected',
            )
        await changes.apply(
            CreationChangeSet.model_validate({
                'operations': [{
                    'operation': 'update_scene',
                    'scene_id': handmade.id,
                    'fields': {'prompt_replacements': [{'old': '冷白顶光', 'new': '柔和暖黄灯光'}]},
                }],
            }),
            tool_call_id='handmade-local-patch',
        )
    finally:
        current_execution.reset(token)
    await scene.refresh_from_db()
    assert '柔和的暖黄色灯光' in scene.prompt
    assert scene.prompt_params.get('blocking_map') == existing_map.model_dump()
    assert scene.prompt_params.get('rendering_version') is None
    await handmade.refresh_from_db()
    assert handmade.prompt == '雨夜站台近景，柔和暖黄灯光落在黑色雨伞边缘，雨水顺伞骨滑落。'
    assert handmade.prompt_params.get('rendering_version') is None


@pytest.mark.asyncio
async def test_wrong_read_file_path_does_not_consume_repair_allowance_before_write_validation_error(monkeypatch, tmp_path):
    from models.agent_operation import AgentOperation
    from models.config import GeneralConfig

    await GeneralConfig.update_or_create(id=1, defaults={'prompt_language': 'zh'})
    conversation, request, _ = await session_fixture(runtime='deepagents')
    monkeypatch.setattr(settings, 'CREATION_AGENT_CHECKPOINT_PATH', str(tmp_path / 'repair_isolation.db'))
    scene = await Scene.get(chapter_id=request.chapter_id)
    scene.duration = 6
    scene.prompt = '空站台远景。'
    await scene.save()

    step = 0

    async def respond(messages, info):
        nonlocal step
        step += 1
        if step == 1:
            # 1) Misspelled skill path -> plain error, MUST NOT claim repair
            yield {0: DeltaToolCall(name='read_file', tool_call_id='bad-path', json_args=json.dumps({
                'file_path': '/skills/novelvids-screenboard/SKILL.md',
            }))}
        elif step == 2:
            # 2) Read real mounted 1.5 entry_path
            yield {0: DeltaToolCall(name='read_file', tool_call_id='good-v15-path', json_args=json.dumps({
                'file_path': '/skills/novelvids-storyboard-v15/SKILL.md',
            }))}
        elif step == 3:
            from pydantic_ai.messages import ToolReturnPart
            returns = [str(p.content) for m in messages for p in m.parts if isinstance(p, ToolReturnPart)]
            assert any('not found' in r.lower() for r in returns)
            assert any('novelvids-storyboard-v15' in r for r in returns)
            # 3) Hit one write parameter validation error (timeline 9s > scene duration 6s) -> consumes the 1 repair allowance
            yield {0: DeltaToolCall(name='apply_creation_changes', tool_call_id='bad-write', json_args=json.dumps({
                'operations': [{'operation': 'update_scene', 'scene_id': scene.id, 'fields': {'prompt': '0s-9s: 暖黄灯光洒在空站台。'}}],
            }))}
        elif step == 4:
            # 4) Repair write succeeds cleanly because step 1 did not waste the repair allowance
            yield {0: DeltaToolCall(name='apply_creation_changes', tool_call_id='fixed-write', json_args=json.dumps({
                'operations': [{'operation': 'update_scene', 'scene_id': scene.id, 'fields': {'prompt': '0s-6s: 暖黄灯光洒在空站台。'}}],
            }))}
        else:
            yield '已完成暖黄灯光调整。'

    monkeypatch.setattr('services.creation_agent.handler.configured_model', lambda *a, **kw: FunctionModel(stream_function=respond))
    req = request.model_copy(update={
        'request_id': uuid4(),
        'targets': [],
        'focus_targets': [AgentTarget(kind='scene', id=scene.id)],
        'workspace_context': WorkspaceContext(phase='storyboard'),
        'write_scope': 'chapter',
        'message': '把这一镜光线改成暖黄灯光',
    })
    task = await agent_sessions.submit(conversation, req, AuthContext())
    executor = AiTaskExecutor()
    executor.register(AiTaskTypeEnum.creation_agent, CreationAgentTaskHandler())
    await executor.run(task)
    await task.refresh_from_db()
    assert task.status == 3, task.error_message
    assert step == 5
    assert (await Scene.get(id=scene.id)).prompt == '0s-6s: 暖黄灯光洒在空站台。'
    repairs = await AgentOperation.filter(task_id=task.id, key='recovery:repair', state='completed')
    assert len(repairs) == 1
    assert repairs[0].result['issues'][0]['tool'] == 'apply_creation_changes'
