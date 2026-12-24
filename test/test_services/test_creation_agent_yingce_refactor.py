"""End-to-end regression tests for the Yingce-style Creation Agent refactor.

Covers:
1. Blank-project (0 chapters) screenplay & project profile creation + reversible undo.
2. Zero-to-one self-healing fallback when a model calls revise_episode_script on a 0-chapter project.
3. Multi-episode creation, episode-number addressing, and empty-chapter direct writing.
4. Same-turn blank-project pipeline: create_episode -> create_setting -> create_scene.
5. Yingce-style per-tool consecutive repair (3 attempts per write tool, 0 penalty on read/control tools,
   counter reset to 0 on write recovery, clean checkpoint on terminal exhaustion with Chinese reason).
6. Orphaned tool_calls healing in native_messages so cancelled/aborted turns never poison checkpoints.
7. Unused asset unlinking on contract-v1 / manual prompts & selected Scene 1 after=0 insertion.
8. Prompt template contract for blank-project, episode lifecycle, and language invariance.
"""

from __future__ import annotations

import json
from uuid import uuid4

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from pydantic_ai.messages import ModelRequest, SystemPromptPart, ToolReturnPart
from pydantic_ai.models.function import DeltaToolCall, FunctionModel

from auth.deps import AuthContext
from config import settings
from models.agent_operation import AgentOperation
from models.asset import Asset
from models.chapter import Chapter
from models.config import GeneralConfig
from models.creation_agent import AgentMessage, PromptChange
from models.novel import Novel
from models.scene import Scene
from prompts.deep_agent import instructions
from schemas.creation_agent import AgentRunRequest, AgentTarget, PromptChangeItemOut, WorkspaceContext
from schemas.creation_objects import CreationChangeSet
from services.ai_task_executor import AiTaskExecutor
from services.creation_agent.changes import CreationChanges
from services.creation_agent.deep_model import native_messages
from services.creation_agent.handler import CreationAgentTaskHandler
from services.creation_agent.sessions import agent_sessions
from services.creation_agent.tool_policy import (
    CONVERSATION_TOOL_REPAIR_LIMIT,
    is_observation_tool,
    is_read_only_allowed,
)
from test.test_services.creation_prompt_fixtures import person_traits
from test.test_services.test_creation_agent_sessions import session_fixture
from utils.enums import AiTaskTypeEnum


async def _blank_project_session():
    """Create a 0-chapter blank project matching '空白项目1' in production."""
    await GeneralConfig.update_or_create(id=1, defaults={'prompt_language': 'zh'})
    conversation, request, config = await session_fixture(runtime='deepagents')
    chapter_ids = await Chapter.filter(novel_id=conversation.novel_id).values_list('id', flat=True)
    if chapter_ids:
        await Scene.with_deleted().filter(chapter_id__in=list(chapter_ids)).delete()
    await Chapter.filter(novel_id=conversation.novel_id).delete()
    await Novel.filter(id=conversation.novel_id).update(
        name='空白项目1',
        total_chapters=0,
        story_outline='',
        project_setting='',
        audiovisual_guidance='保持特摄写实电影质感。',
    )
    blank_req = AgentRunRequest(
        request_id=uuid4(),
        message='帮我写一个剧本，故事是：天空突然裂开，奥特曼和怪兽跌落东京，然后大战，把东京毁掉了。',
        chapter_id=None,
        targets=[],
        workspace_context=WorkspaceContext(phase='script'),
        write_scope='project',
    )
    return conversation, blank_req, config


@pytest.mark.asyncio
async def test_blank_project_create_episode_and_project_profile_with_full_undo(monkeypatch, tmp_path):
    conversation, blank_req, _ = await _blank_project_session()
    monkeypatch.setattr(settings, 'CREATION_AGENT_CHECKPOINT_PATH', str(tmp_path / 'blank_project.db'))

    screenplay_ep1 = (
        "第1集　天裂东京\n\n"
        "1-1　涩谷十字路口　外　正午\n"
        "出场：佐藤遥、行人、奥特曼、巨兽哥尔赞\n"
        "关键道具：老式相机\n\n"
        "△ 正午晴空突然撕开一道紫黑色裂隙，巨兽与银红巨人先后坠落街心，冲击波掀翻广告牌。\n"
        "佐藤遥（压低声音）：快往地下通道跑！\n"
    )

    step = 0
    created_change_ids: list[int] = []

    async def respond_create(messages, info):
        nonlocal step
        step += 1
        system_text = '\n'.join(
            part.content for m in messages for part in m.parts if isinstance(part, SystemPromptPart)
        )
        assert '"episode_count": 0' in system_text
        assert '"episodes": []' in system_text
        if step == 1:
            # Verify get_creation_context(include_project=True, include_chapter=True) succeeds on 0-chapter project!
            yield {
                0: DeltaToolCall(
                    name='get_creation_context',
                    tool_call_id='ctx-blank',
                    json_args=json.dumps({'include_project': True, 'include_chapter': True}),
                )
            }
        elif step == 2:
            returns = [str(p.content) for m in messages for p in m.parts if isinstance(p, ToolReturnPart)]
            assert any('"chapter": null' in r for r in returns)
            yield {
                0: DeltaToolCall(
                    name='update_project_profile',
                    tool_call_id='upd-profile',
                    json_args=json.dumps({
                        'name': '天裂东京',
                        'story_outline': '苍穹撕裂，光之巨人与远古巨兽坠落东京展开毁灭级激战。',
                        'project_setting': '现代东京都市特摄灾难背景，巨物压迫感与地面平民视角交织。',
                    }),
                ),
                1: DeltaToolCall(
                    name='create_episode',
                    tool_call_id='create-ep1',
                    json_args=json.dumps({
                        'name': '第1集 天裂东京',
                        'screenplay': screenplay_ep1,
                    }),
                ),
            }
        else:
            for m in messages:
                for p in m.parts:
                    if isinstance(p, ToolReturnPart) and p.tool_name in {'update_project_profile', 'create_episode'}:
                        payload = p.content if isinstance(p.content, dict) else json.loads(p.content)
                        created_change_ids.append(payload['change_id'])
            yield '已为您更新项目大纲并新建《第 1 集 · 天裂东京》导演剧本。'

    monkeypatch.setattr(
        'services.creation_agent.handler.configured_model',
        lambda *a, **kw: FunctionModel(stream_function=respond_create),
    )
    executor = AiTaskExecutor()
    executor.register(AiTaskTypeEnum.creation_agent, CreationAgentTaskHandler())

    task1 = await agent_sessions.submit(conversation, blank_req, AuthContext())
    await executor.run(task1)
    await task1.refresh_from_db()
    assert task1.status == 3, task1.error_message

    novel = await Novel.get(id=conversation.novel_id)
    assert novel.name == '天裂东京'
    assert '苍穹撕裂' in (novel.story_outline or '')
    assert novel.total_chapters == 1

    chapters = await Chapter.filter(novel_id=novel.id).order_by('number')
    assert len(chapters) == 1
    assert chapters[0].number == 1
    assert chapters[0].name == '天裂东京'
    assert '1-1　涩谷十字路口' in (chapters[0].screenplay or '')

    changes = await PromptChange.filter(task_id=task1.id).order_by('id')
    assert len(changes) == 2
    for ch in changes:
        for item in ch.changes:
            PromptChangeItemOut.model_validate(item)

    # Zero repair operations should have been claimed
    assert await AgentOperation.filter(task_id=task1.id, key__startswith='recovery:repair').count() == 0

    # Turn 2: Conversational undo of both create_episode and update_project_profile
    undo_step = 0

    async def respond_undo(messages, info):
        nonlocal undo_step
        undo_step += 1
        if undo_step == 1:
            yield {
                0: DeltaToolCall(
                    name='undo_creation_change',
                    tool_call_id='undo-ep1',
                    json_args=json.dumps({'change_id': changes[1].id}),
                ),
                1: DeltaToolCall(
                    name='undo_creation_change',
                    tool_call_id='undo-prof',
                    json_args=json.dumps({'change_id': changes[0].id}),
                ),
            }
        else:
            yield '已撤销新建分集与项目大纲修改。'

    monkeypatch.setattr(
        'services.creation_agent.handler.configured_model',
        lambda *a, **kw: FunctionModel(stream_function=respond_undo),
    )
    undo_req = blank_req.model_copy(update={'request_id': uuid4(), 'message': '撤销刚才的全部修改'})
    task2 = await agent_sessions.submit(conversation, undo_req, AuthContext())
    await executor.run(task2)
    await task2.refresh_from_db()
    assert task2.status == 3, task2.error_message

    await novel.refresh_from_db()
    assert novel.name == '空白项目1'
    assert novel.story_outline == ''
    assert novel.total_chapters == 0
    assert await Chapter.filter(novel_id=novel.id).count() == 0


@pytest.mark.asyncio
async def test_blank_project_revise_episode_script_self_heals_even_after_failed_reads(monkeypatch, tmp_path):
    """Exact replay of MSG 1457 (空白项目1 + DeepSeek-V4.1-Flash):
    Even if the model probes read_episode_script(chapter_id=1) on a 0-chapter project
    and then calls revise_episode_script(chapter_id=1, content=...), read errors do NOT
    burn repair quota and revise_episode_script auto-creates Episode 1 cleanly.
    """
    conversation, blank_req, _ = await _blank_project_session()
    monkeypatch.setattr(settings, 'CREATION_AGENT_CHECKPOINT_PATH', str(tmp_path / 'msg1457_replay.db'))

    step = 0

    async def respond_msg1457(messages, info):
        nonlocal step
        step += 1
        if step == 1:
            yield {
                0: DeltaToolCall(
                    name='read_episode_script',
                    tool_call_id='probe-read',
                    json_args=json.dumps({'chapter_id': 1}),
                )
            }
        elif step == 2:
            # Probe read returned an observation error without consuming write repair
            returns = [str(p.content) for m in messages for p in m.parts if isinstance(p, ToolReturnPart)]
            assert any('尚无任何分集' in r or 'create_episode' in r for r in returns)
            yield {
                0: DeltaToolCall(
                    name='revise_episode_script',
                    tool_call_id='direct-revise-on-blank',
                    json_args=json.dumps({
                        'chapter_id': 1,
                        'content': '第1集　天裂东京\n\n1-1　东京塔上空　外　黄昏\n出场：奥特曼、怪兽\n\n△ 天空崩裂，两道巨影砸入市区。',
                    }),
                )
            }
        else:
            yield '已完成《第 1 集 · 天裂东京》剧本创作并保存。'

    monkeypatch.setattr(
        'services.creation_agent.handler.configured_model',
        lambda *a, **kw: FunctionModel(stream_function=respond_msg1457),
    )
    executor = AiTaskExecutor()
    executor.register(AiTaskTypeEnum.creation_agent, CreationAgentTaskHandler())

    task = await agent_sessions.submit(conversation, blank_req, AuthContext())
    await executor.run(task)
    await task.refresh_from_db()
    assert task.status == 3, task.error_message

    ep1 = await Chapter.get(novel_id=conversation.novel_id, number=1)
    assert ep1.name == '天裂东京'
    assert '1-1　东京塔上空' in (ep1.screenplay or '')
    assert (await Novel.get(id=conversation.novel_id)).total_chapters == 1


@pytest.mark.asyncio
async def test_same_turn_blank_project_creates_episode_assets_and_scenes_and_multi_episodes(monkeypatch, tmp_path):
    conversation, blank_req, _ = await _blank_project_session()
    monkeypatch.setattr(settings, 'CREATION_AGENT_CHECKPOINT_PATH', str(tmp_path / 'full_pipeline.db'))

    step = 0

    async def respond_pipeline(messages, info):
        nonlocal step
        step += 1
        if step == 1:
            yield {
                0: DeltaToolCall(
                    name='create_episode',
                    tool_call_id='ep-1',
                    json_args=json.dumps({'name': '第1集 裂空降临', 'screenplay': '1-1 涩谷 外 日\n出场：巨人\n△ 巨人落地。'}),
                ),
                1: DeltaToolCall(
                    name='create_episode',
                    tool_call_id='ep-2',
                    json_args=json.dumps({'name': '第2集 废墟决战', 'screenplay': '2-1 东京湾 外 夜\n出场：巨人\n△ 光线决胜。'}),
                ),
            }
        elif step == 2:
            # Because Episode 1 was auto-bound as active chapter on the 0-chapter run,
            # creating assets and shots without explicit chapter_id works in the same turn!
            yield {
                0: DeltaToolCall(
                    name='apply_creation_changes',
                    tool_call_id='batch-assets-scenes',
                    json_args=json.dumps({
                        'operations': [
                            {
                                'operation': 'create_setting',
                                'client_ref': 'hero_giant',
                                'asset_type': 1,
                                'name': '银红光之巨人',
                                'description': '身高五十米的银红流线型光之巨人',
                                'prompt': person_traits(性别='男性', 上身着装='银红相间流线型光之装甲，胸口嵌有蓝色计时核心'),
                            },
                            {
                                'operation': 'create_scene',
                                'client_ref': 'shot_1',
                                'duration': 6,
                                'description': '巨人坠落涩谷街头激起气浪',
                                'assets': ['hero_giant'],
                                'prompt': '0s-6s: @{银红光之巨人}单膝砸落柏油路面，气浪推开漫天烟尘。',
                            },
                        ]
                    }),
                )
            }
        elif step == 3:
            # Also test revising Episode 2 by episode_number after reading it by episode_number
            yield {
                0: DeltaToolCall(
                    name='read_episode_script',
                    tool_call_id='read-ep2',
                    json_args=json.dumps({'episode_number': 2}),
                )
            }
        elif step == 4:
            yield {
                0: DeltaToolCall(
                    name='revise_episode_script',
                    tool_call_id='revise-ep2',
                    json_args=json.dumps({
                        'episode_number': 2,
                        'content': '2-1 东京湾废墟 外 深夜\n出场：银红光之巨人\n△ 巨人蓄力释放十字光线。',
                    }),
                )
            }
        else:
            yield '已完成两集剧本、核心角色设定与首镜分镜创建。'

    monkeypatch.setattr(
        'services.creation_agent.handler.configured_model',
        lambda *a, **kw: FunctionModel(stream_function=respond_pipeline),
    )
    executor = AiTaskExecutor()
    executor.register(AiTaskTypeEnum.creation_agent, CreationAgentTaskHandler())

    task = await agent_sessions.submit(conversation, blank_req, AuthContext())
    await executor.run(task)
    await task.refresh_from_db()
    assert task.status == 3, task.error_message

    chapters = await Chapter.filter(novel_id=conversation.novel_id).order_by('number')
    assert [c.number for c in chapters] == [1, 2]
    assert '十字光线' in (chapters[1].screenplay or '')
    assert await Asset.filter(novel_id=conversation.novel_id, canonical_name='银红光之巨人').count() == 1
    assert await Scene.filter(chapter_id=chapters[0].id).count() == 1


@pytest.mark.asyncio
async def test_per_tool_consecutive_repair_resets_on_recovery_and_preserves_checkpoint_on_exhaustion(
    monkeypatch, tmp_path
):
    await GeneralConfig.update_or_create(id=1, defaults={'prompt_language': 'zh'})
    conversation, request, _ = await session_fixture(runtime='deepagents')
    monkeypatch.setattr(settings, 'CREATION_AGENT_CHECKPOINT_PATH', str(tmp_path / 'per_tool_repair.db'))

    scene = await Scene.get(chapter_id=request.chapter_id)
    scene.duration = 6
    scene.prompt = '0s-6s: 空站台远景。'
    await scene.save()

    # Turn 1:
    # - 2 read errors (read_file missing + read_creation_objects non-existent ID) -> 0 write quota used!
    # - 2 consecutive write errors on apply_creation_changes -> recovered on 3rd try (counter resets to 0!)
    # - 1 more write error on apply_creation_changes later in SAME turn -> recovered on next try!
    step = 0

    async def respond_recovering_turn(messages, info):
        nonlocal step
        step += 1
        if step == 1:
            yield {
                0: DeltaToolCall(name='read_file', tool_call_id='r-miss', json_args=json.dumps({'file_path': '/no/such.md'})),
                1: DeltaToolCall(
                    name='read_creation_objects',
                    tool_call_id='r-archived',
                    json_args=json.dumps({'targets': [{'kind': 'scene', 'id': 999999}]}),
                ),
            }
        elif step == 2:
            # Write failure #1 on apply_creation_changes (9s > 6s)
            yield {
                0: DeltaToolCall(
                    name='apply_creation_changes',
                    tool_call_id='w-fail-1',
                    json_args=json.dumps({
                        'operations': [{'operation': 'update_scene', 'scene_id': scene.id, 'fields': {'prompt': '0s-9s: 超时动作一。'}}]
                    }),
                )
            }
        elif step == 3:
            # Write failure #2 on apply_creation_changes (12s > 6s)
            yield {
                0: DeltaToolCall(
                    name='apply_creation_changes',
                    tool_call_id='w-fail-2',
                    json_args=json.dumps({
                        'operations': [{'operation': 'update_scene', 'scene_id': scene.id, 'fields': {'prompt': '0s-12s: 超时动作二。'}}]
                    }),
                )
            }
        elif step == 4:
            # Write recovery! Resets apply_creation_changes consecutive counter back to 0!
            yield {
                0: DeltaToolCall(
                    name='apply_creation_changes',
                    tool_call_id='w-ok-1',
                    json_args=json.dumps({
                        'operations': [{'operation': 'update_scene', 'scene_id': scene.id, 'fields': {'prompt': '0s-6s: 第一次成功修复。'}}]
                    }),
                )
            }
        elif step == 5:
            # Write failure again after reset (would have exceeded limit=3 if counter hadn't reset!)
            yield {
                0: DeltaToolCall(
                    name='apply_creation_changes',
                    tool_call_id='w-fail-after-reset',
                    json_args=json.dumps({
                        'operations': [{'operation': 'update_scene', 'scene_id': scene.id, 'fields': {'prompt': '0s-10s: 重置后再次轻微越界。'}}]
                    }),
                )
            }
        elif step == 6:
            yield {
                0: DeltaToolCall(
                    name='apply_creation_changes',
                    tool_call_id='w-ok-2',
                    json_args=json.dumps({
                        'operations': [{'operation': 'update_scene', 'scene_id': scene.id, 'fields': {'prompt': '0s-6s: 第二次成功修复落库。'}}]
                    }),
                )
            }
        else:
            yield '分镜已更新完毕。'

    monkeypatch.setattr(
        'services.creation_agent.handler.configured_model',
        lambda *a, **kw: FunctionModel(stream_function=respond_recovering_turn),
    )
    executor = AiTaskExecutor()
    executor.register(AiTaskTypeEnum.creation_agent, CreationAgentTaskHandler())

    req1 = request.model_copy(
        update={
            'request_id': uuid4(),
            'targets': [],
            'focus_targets': [AgentTarget(kind='scene', id=scene.id)],
            'write_scope': 'chapter',
            'message': '调整这镜画面',
        }
    )
    task1 = await agent_sessions.submit(conversation, req1, AuthContext())
    await executor.run(task1)
    await task1.refresh_from_db()
    assert task1.status == 3, task1.error_message
    assert (await Scene.get(id=scene.id)).prompt == '0s-6s: 第二次成功修复落库。'

    # Turn 2: 3 consecutive write failures on the same tool -> stops before 4th model call
    # AND surfaces the concrete Chinese business reason!
    fail_calls = 0

    async def respond_exhausted_turn(messages, info):
        nonlocal fail_calls
        fail_calls += 1
        yield {
            0: DeltaToolCall(
                name='apply_creation_changes',
                tool_call_id=f'always-bad-{fail_calls}',
                json_args=json.dumps({
                    'operations': [{'operation': 'update_scene', 'scene_id': scene.id, 'fields': {'prompt': '0s-20s: 始终超出时长。'}}]
                }),
            )
        }

    monkeypatch.setattr(
        'services.creation_agent.handler.configured_model',
        lambda *a, **kw: FunctionModel(stream_function=respond_exhausted_turn),
    )
    req2 = req1.model_copy(update={'request_id': uuid4(), 'message': '测试连续三次写校验失败'})
    task2 = await agent_sessions.submit(conversation, req2, AuthContext())
    await executor.run(task2)
    await task2.refresh_from_db()
    assert task2.status == 4
    assert fail_calls == CONVERSATION_TOOL_REPAIR_LIMIT
    assert '本次自动修复已结束：' in (task2.error_message or '')
    assert '动作时间轴超出分镜时长' in (task2.error_message or '')

    # Turn 3 in the SAME conversation MUST still work cleanly (checkpoint was NOT corrupted by Turn 2!)
    async def respond_turn3(messages, info):
        yield '下一轮对话正常恢复，检查点完好无损。'

    monkeypatch.setattr(
        'services.creation_agent.handler.configured_model',
        lambda *a, **kw: FunctionModel(stream_function=respond_turn3),
    )
    req3 = req1.model_copy(update={'request_id': uuid4(), 'message': '继续下一轮对话'})
    task3 = await agent_sessions.submit(conversation, req3, AuthContext())
    await executor.run(task3)
    await task3.refresh_from_db()
    assert task3.status == 3, task3.error_message


def test_orphaned_tool_calls_are_healed_and_tool_policies_are_consistent():
    assert is_observation_tool('get_creation_context')
    assert is_observation_tool('read_creation_objects')
    assert is_observation_tool('read_episode_script')
    assert not is_observation_tool('create_episode')
    assert not is_observation_tool('update_project_profile')
    assert not is_observation_tool('apply_creation_changes')
    assert not is_read_only_allowed('create_episode')
    assert not is_read_only_allowed('update_project_profile')
    assert not is_read_only_allowed('remember_creation_constraints')

    converted = native_messages([
        HumanMessage(content='第一轮'),
        AIMessage(content='', tool_calls=[{'name': 'apply_creation_changes', 'args': {'operations': []}, 'id': 'orphaned-1'}]),
        HumanMessage(content='用户取消后发送的新一轮'),
    ])
    # ModelResponse with ToolCallPart MUST be immediately followed by a synthesized ToolReturnPart
    assert isinstance(converted[2], ModelRequest)
    assert isinstance(converted[2].parts[0], ToolReturnPart)
    assert converted[2].parts[0].tool_call_id == 'orphaned-1'


@pytest.mark.asyncio
async def test_contract_v1_scene_unlinks_unused_assets_without_prompt_and_selected_first_scene_allows_prepend():
    conversation, request, _ = await session_fixture(runtime='deepagents')
    used_asset = await Asset.create(
        novel_id=conversation.novel_id,
        canonical_name='无招牌当铺大堂',
        asset_type=2,
        description='深色高木柜台与青砖地面',
        base_traits='深色高木柜台与青砖地面',
        source_chapters=[1],
    )
    unused_asset = await Asset.create(
        novel_id=conversation.novel_id,
        canonical_name='未出场人物',
        asset_type=1,
        description='未在本镜出现的人物',
        base_traits='未在本镜出现的人物',
        source_chapters=[1],
    )
    scene = await Scene.get(chapter_id=request.chapter_id)
    scene.duration = 10
    scene.description = '老鹰推入当铺'
    scene.prompt = '0s-10s: 镜头推入@{无招牌当铺大堂}。'
    scene.prompt_params = {
        'rendering_version': 'agent-skills-v1',
        'prompt_contract_version': 1,
        'visual_prose': '镜头推入@{无招牌当铺大堂}。',
        'shot_size_and_camera': '远景推近',
        'visual_style': '写实电影感',
        'time_setting': '雨夜',
        'environment': '当铺室内',
        'spatial_relationships': '柜台居中',
        'actions': ['0s-10s: 镜头推入@{无招牌当铺大堂}。'],
        'format_and_look': '球面镜头',
        'lenses_and_filtration': '35mm',
        'lighting_and_atmosphere': '冷雨暖烛',
        'grade_and_palette': '深棕冷蓝',
        'camera_movement': '前推',
        'transition': '连续',
    }
    await scene.save()
    await scene.assets.add(used_asset, unused_asset)

    from services.creation_agent.skill_execution import SkillExecution, current_execution, prepare_workflow
    from unittest.mock import AsyncMock

    workflow = await prepare_workflow({'novel_id': conversation.novel_id, 'prompt_language': 'zh'})
    task = await agent_sessions.submit(
        conversation,
        request.model_copy(
            update={
                'request_id': uuid4(),
                'targets': [AgentTarget(kind='scene', id=scene.id)],
                'write_scope': 'selected',
            }
        ),
        AuthContext(),
    )
    task.status = 2
    await task.save(update_fields=['status'])
    assistant = await AgentMessage.get(task=task, role='assistant')
    execution = SkillExecution({**workflow, 'task_id': str(task.id)}, assistant, AsyncMock())
    token = current_execution.set(execution)
    try:
        service = CreationChanges(
            novel_id=conversation.novel_id,
            task_id=task.id,
            request=request.model_copy(
                update={
                    'targets': [AgentTarget(kind='scene', id=scene.id)],
                    'write_scope': 'selected',
                }
            ),
            max_batch_size=8,
        )
        await service.prepare_context()

        # 1) Updating only assets on a contract-v1 skill scene succeeds without demanding full prompt re-upload
        await service.apply(
            CreationChangeSet.model_validate({
                'operations': [
                    {
                        'operation': 'update_scene',
                        'scene_id': scene.id,
                        'fields': {'assets': [used_asset.id], 'variant_refs': []},
                    }
                ]
            }),
            tool_call_id='unlink-unused',
        )
        await scene.refresh_from_db()
        assert await scene.assets.all().values_list('id', flat=True) == [used_asset.id]

        # 2) Selected Scene 1 allows inserting a new opening shot before it (after=0) without altering Scene 1
        await service.apply(
            CreationChangeSet.model_validate({
                'operations': [
                    {
                        'operation': 'create_scene',
                        'client_ref': 'opening_pre',
                        'after': 0,
                        'duration': 4,
                        'description': '高空雨云开场空镜',
                        'assets': [],
                        'prompt': '0s-4s: 暴雨夜空云层翻涌，闪电划破天际。',
                    }
                ]
            }),
            tool_call_id='prepend-before-selected-s1',
        )
        ordered = await Scene.filter(chapter_id=request.chapter_id).order_by('sequence')
        assert len(ordered) == 2
        assert ordered[0].description == '高空雨云开场空镜'
        assert ordered[1].id == scene.id
        assert ordered[1].description == '老鹰推入当铺'
    finally:
        current_execution.reset(token)


@pytest.mark.parametrize('language', ['zh', 'en'])
def test_deep_agent_prompt_includes_blank_project_episode_and_profile_guidance(language):
    rendered = instructions(
        language,
        {
            'project_facts': {'episode_count': 0, 'episodes': []},
            'workspace_context': {'phase': 'script'},
        },
    )
    assert f'language={language}' in rendered
    assert 'create_episode' in rendered
    assert 'update_project_profile' in rendered
    assert 'episode_count == 0' in rendered
    assert 'link_scene_references' in rendered
    assert "capabilities=['delete']" in rendered
