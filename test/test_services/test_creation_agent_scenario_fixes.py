"""Offline regression suite for baseline-20261223 Creation Agent scenario root-cause fixes."""

from __future__ import annotations

import json
from uuid import uuid4

import pytest
from pydantic_ai.messages import RetryPromptPart, ToolReturnPart
from pydantic_ai.models.function import DeltaToolCall, FunctionModel

from auth.deps import AuthContext
from config import settings
from models.asset import Asset
from models.chapter import Chapter
from models.config import AiModelConfig, GeneralConfig
from models.novel import Novel
from models.scene import Scene
from prompts.deep_agent import instructions
from prompts.storyboard import format_storyboard_prompt
from schemas.creation_agent import AgentRunRequest, AgentTarget, WorkspaceContext
from schemas.creation_objects import CreateScene, CreationChangeSet
from schemas.scene import SceneEntity, SoraScenePromptConfig
from services.ai_task_executor import AiTaskExecutor
from services.creation_agent.deep_model import _finalize_tool_args_json, _repair_unescaped_json_quotes
from services.creation_agent.handler import CreationAgentTaskHandler
from services.creation_agent.scene_prompt_run import is_scene_prompt_run
from services.creation_agent.sessions import agent_sessions
from services.storyboard.validation import validate_skill_storyboard_timing
from test.test_services.test_creation_agent_crud import crud
from test.test_services.test_creation_agent_sessions import session_fixture
from utils.enums import AiTaskTypeEnum


def test_scene_prompt_run_routes_video_duration_add_shot_and_conflicting_number_to_agent():
    base = AgentRunRequest(
        request_id=uuid4(),
        message='调整光线更温暖柔和',
        chapter_id=1,
        targets=[AgentTarget(kind='scene', id=10)],
        workspace_context=WorkspaceContext(phase='storyboard'),
        write_scope='selected',
    )
    assert is_scene_prompt_run(base)
    assert not is_scene_prompt_run(base.model_copy(update={'workspace_context': WorkspaceContext(phase='video')}))
    assert not is_scene_prompt_run(base.model_copy(update={'message': '这个特写拉长到8秒'}))
    assert not is_scene_prompt_run(base.model_copy(update={'message': '这个镜头延长到20秒'}))
    assert not is_scene_prompt_run(base.model_copy(update={'message': '在这个镜头后面加一个林岚冲出邮局的镜头'}))
    assert not is_scene_prompt_run(base.model_copy(update={'message': '加上几只海鸥飞过，再生成'}))
    assert not is_scene_prompt_run(base.model_copy(update={'message': '把第五镜改成仰拍'}))


def test_create_scene_local_normalization_coerces_lists_timelines_and_voices():
    created = CreateScene.model_validate({
        'operation': 'create_scene',
        'client_ref': 'dock_shot',
        'duration': '5s',
        'description': '林岚在雾港码头接过泛黄信封',
        'structure': {
            'shot_size_and_camera': '近景过肩机位',
            'visual_style': '冷调写实悬疑',
            'effect_restrictions': '禁止廉价发光特效；禁止字幕水印',
            'allowed_effects': '无特殊效果',
            'time_setting': '深夜浓雾',
            'environment': '雾港码头三号泊位昏黄钠灯',
            'spatial_relationships': '@{林岚}站立在泊位右侧，@{陈伯}在左侧递信',
            'visual_prose': '@{陈伯}将@{泛黄的信封}递向@{林岚}，海雾在灯影下流动。',
            'actions': '0-3秒：@{陈伯}伸手递出信封\n3-6秒：@{林岚}接过信封低头端详',
            'narration': '无旁白',
            'dialogue': ['陈伯（低声）“林小姐，@{林岚}收好这封信。”'],
        },
    })
    assert created.duration == 5.0
    assert created.structure is not None
    assert created.structure.effect_restrictions == ['禁止廉价发光特效', '禁止字幕水印']
    assert created.structure.allowed_effects == []
    assert created.structure.narration == []
    assert len(created.structure.actions) == 2
    assert created.structure.actions[0].startswith('0s-2.5s: ')
    assert created.structure.actions[1].startswith('2.5s-5s: ')
    assert len(created.structure.dialogue) == 1
    assert '@{' not in created.structure.dialogue[0].split('：', 1)[1]
    validate_skill_storyboard_timing(created.structure)


def test_streamed_tool_json_repairs_unescaped_inner_quotes_and_flags_broken_json():
    broken_with_inner_quotes = (
        '{"operations": [{"operation": "update_scene", "scene_id": 12, '
        '"fields": {"description": "男主低声说"信收好，别回头", 并转身护住女主", '
        '"actions": ["0s-3s: 女主喊"注意时间": 指着挂钟",],},},]}'
    )
    repaired = _repair_unescaped_json_quotes(broken_with_inner_quotes)
    assert repaired is not None
    parsed = json.loads(repaired)
    assert parsed['operations'][0]['scene_id'] == 12
    assert '信收好，别回头' in parsed['operations'][0]['fields']['description']
    assert '注意时间' in parsed['operations'][0]['fields']['actions'][0]

    truncated = '{"operations": [{"operation": "create_scene"'
    fallback = json.loads(_finalize_tool_args_json({'args_parts': [truncated]}))
    assert '__json_decode_error__' in fallback


@pytest.mark.asyncio
async def test_production_context_handles_platform_nano_banana_and_skips_broken_configs(monkeypatch, tmp_path):
    await GeneralConfig.update_or_create(id=1, defaults={'prompt_language': 'zh'})
    conversation, request, _ = await session_fixture(runtime='deepagents')
    monkeypatch.setattr(settings, 'CREATION_AGENT_CHECKPOINT_PATH', str(tmp_path / 'prod_ctx.db'))

    await AiModelConfig.create(
        task_type=2,
        task_types=[2],
        name='nano-banana-3',
        base_url='https://api.example.com/v1',
        api_key='sk-test-redacted',
        model='gemini-3-pro-image-preview',
        api_protocol='novelvids',
        image_model_type='nano_banana_pro',
        is_active=True,
        local_enabled=True,
        scope='studio_platform',
        pricing={'type': 'image', 'currency': 'CNY', 'price_per_image': 0.35},
        processing_options={
            'image_capabilities': {
                'clarities': ['1K', '2K'],
                'aspect_ratios': ['1:1', '16:9', '9:16'],
                'output_formats': ['png'],
                'generation_counts': [1],
                'default_clarity': '1K',
                'default_aspect_ratio': '16:9',
            }
        },
    )
    await AiModelConfig.create(
        task_type=2,
        task_types=[2],
        name='broken-legacy-image',
        base_url='https://api.example.com/v1',
        api_key='sk-test-redacted',
        model='legacy-unknown',
        api_protocol='openai_compatible',
        image_model_type='totally_unknown_type',
        is_active=True,
        local_enabled=True,
        scope='official',
    )

    step = 0
    seen_payload: dict = {}

    async def respond(messages, info):
        nonlocal step, seen_payload
        step += 1
        if step == 1:
            yield {
                0: DeltaToolCall(
                    name='get_production_context',
                    tool_call_id='prod-ctx-1',
                    json_args='{}',
                )
            }
        else:
            for m in messages:
                for p in m.parts:
                    if isinstance(p, ToolReturnPart) and p.tool_name == 'get_production_context':
                        seen_payload = p.content if isinstance(p.content, dict) else json.loads(p.content)
            yield '已读取当前可用模型与单价信息，单张图片约 0.35 元。'

    monkeypatch.setattr(
        'services.creation_agent.handler.configured_model',
        lambda *a, **kw: FunctionModel(stream_function=respond),
    )
    executor = AiTaskExecutor()
    executor.register(AiTaskTypeEnum.creation_agent, CreationAgentTaskHandler())

    vid_req = request.model_copy(update={
        'request_id': uuid4(),
        'message': '第一集出图和出视频大概要花多少钱？',
        'targets': [],
        'write_scope': 'project',
        'workspace_context': WorkspaceContext(phase='video'),
    })
    task = await agent_sessions.submit(conversation, vid_req, AuthContext())
    await executor.run(task)
    await task.refresh_from_db()
    assert task.status == 3, task.error_message
    names = [m['name'] for m in seen_payload.get('models', [])]
    assert 'nano-banana-3' in names
    assert 'broken-legacy-image' not in names
    nano_entry = next(m for m in seen_payload['models'] if m['name'] == 'nano-banana-3')
    assert nano_entry['pricing']['price_per_image'] == 0.35


@pytest.mark.asyncio
async def test_update_project_profile_aspect_ratio_and_revise_script_screenplay_alias(monkeypatch, tmp_path):
    await GeneralConfig.update_or_create(id=1, defaults={'prompt_language': 'zh'})
    conversation, request, _ = await session_fixture(runtime='deepagents')
    monkeypatch.setattr(settings, 'CREATION_AGENT_CHECKPOINT_PATH', str(tmp_path / 'proj_settings.db'))
    chapter = await Chapter.get(id=request.chapter_id)
    chapter.content = ''
    chapter.screenplay = None
    await chapter.save()

    step = 0
    aspect_change_id: int | None = None

    async def respond(messages, info):
        nonlocal step, aspect_change_id
        step += 1
        if step == 1:
            yield {
                0: DeltaToolCall(
                    name='update_project_profile',
                    tool_call_id='set-916',
                    json_args=json.dumps({'aspect_ratio': '竖屏9：16', 'resolution': '1080p', 'shot_duration_max': 12}),
                ),
                1: DeltaToolCall(
                    name='revise_episode_script',
                    tool_call_id='rev-alias',
                    json_args=json.dumps({
                        'chapter_id': chapter.id,
                        'screenplay': '第1集 雾夜来信\n\n1-1 雾港码头 外 夜\n出场：林岚\n△ 海雾弥漫。',
                    }),
                ),
            }
        else:
            for m in messages:
                for p in m.parts:
                    if isinstance(p, ToolReturnPart) and p.tool_name == 'update_project_profile':
                        payload = p.content if isinstance(p.content, dict) else json.loads(p.content)
                        aspect_change_id = payload['change_id']
            yield '已将项目画幅改为竖屏 9:16 并保存第 1 集剧本。'

    monkeypatch.setattr(
        'services.creation_agent.handler.configured_model',
        lambda *a, **kw: FunctionModel(stream_function=respond),
    )
    executor = AiTaskExecutor()
    executor.register(AiTaskTypeEnum.creation_agent, CreationAgentTaskHandler())

    req = request.model_copy(update={
        'request_id': uuid4(),
        'message': '画幅改成竖屏9:16，并保存第一集剧本',
        'targets': [],
        'write_scope': 'project',
        'workspace_context': WorkspaceContext(phase='video'),
    })
    task = await agent_sessions.submit(conversation, req, AuthContext())
    await executor.run(task)
    await task.refresh_from_db()
    assert task.status == 3, task.error_message

    novel = await Novel.get(id=conversation.novel_id)
    assert novel.aspect_ratio == '9:16'
    assert novel.resolution == '1080p'
    assert novel.shot_duration_max == 12
    await chapter.refresh_from_db()
    assert '1-1 雾港码头' in (chapter.screenplay or '')
    assert aspect_change_id is not None


@pytest.mark.asyncio
async def test_broken_tool_json_triggers_retry_instead_of_silent_fake_completion(monkeypatch, tmp_path):
    await GeneralConfig.update_or_create(id=1, defaults={'prompt_language': 'zh'})
    conversation, request, _ = await session_fixture(runtime='deepagents')
    monkeypatch.setattr(settings, 'CREATION_AGENT_CHECKPOINT_PATH', str(tmp_path / 'broken_json.db'))

    step = 0

    async def respond(messages, info):
        nonlocal step
        step += 1
        if step == 1:
            # Truncated unparseable JSON that previously fell into AIMessage.invalid_tool_calls and stopped silently!
            yield {
                0: DeltaToolCall(
                    name='update_project_profile',
                    tool_call_id='broken-call',
                    json_args='{"aspect_ratio": "9:16"',
                )
            }
        elif step == 2:
            retries = [p.content for m in messages for p in m.parts if isinstance(p, RetryPromptPart)]
            assert any('JSON 格式无效' in str(r) for r in retries)
            yield {
                0: DeltaToolCall(
                    name='update_project_profile',
                    tool_call_id='fixed-call',
                    json_args='{"aspect_ratio": "9:16"}',
                )
            }
        else:
            yield '已修复参数并将画幅更新为 9:16。'

    monkeypatch.setattr(
        'services.creation_agent.handler.configured_model',
        lambda *a, **kw: FunctionModel(stream_function=respond),
    )
    executor = AiTaskExecutor()
    executor.register(AiTaskTypeEnum.creation_agent, CreationAgentTaskHandler())

    req = request.model_copy(update={
        'request_id': uuid4(),
        'message': '画幅改成9:16',
        'targets': [],
        'write_scope': 'project',
    })
    task = await agent_sessions.submit(conversation, req, AuthContext())
    await executor.run(task)
    await task.refresh_from_db()
    assert task.status == 3, task.error_message
    assert step == 3
    assert (await Novel.get(id=conversation.novel_id)).aspect_ratio == '9:16'


@pytest.mark.asyncio
async def test_update_scene_rescales_structured_duration_and_enforces_max_duration_and_binds_location():
    service, scene, hero, _, _ = await crud()
    dock = await Asset.create(
        novel_id=service.novel_id,
        canonical_name='雾港码头',
        asset_type=2,
        description='夜雾笼罩的三号泊位',
        base_traits='夜雾笼罩的港口三号泊位，昏黄钠灯与集装箱',
        source_chapters=[1],
    )
    entities = [
        SceneEntity(asset_id=hero.id, name=hero.canonical_name, aliases=[], asset_type='人物', description=hero.base_traits),
        SceneEntity(asset_id=dock.id, name=dock.canonical_name, aliases=[], asset_type='场景', description=dock.base_traits),
    ]
    shot_cfg = SoraScenePromptConfig(
        sequence=1,
        description='雾中等待',
        duration='5s',
        shot_size_and_camera='中景侧面机位',
        visual_style='冷调写实悬疑',
        effect_restrictions=['禁止廉价特效'],
        time_setting='深夜浓雾',
        environment='海雾流动',
        spatial_relationships='人物位于中央',
        visual_prose='@{女主}站在@{雾港码头}灯下。',
        actions=['0s-5s: @{女主}站在@{雾港码头}灯下抬腕看表。'],
        format_and_look='35mm 数字摄影',
        lenses_and_filtration='35mm 球面镜头',
        lighting_and_atmosphere='昏黄钠灯',
        grade_and_palette='青灰暗部',
        camera_movement='缓慢推镜',
        sound_design='远处汽笛',
        narration=[],
        dialogue=['1s-4s: 女主（低声）：怎么还没来。'],
        transition='自然切入下一镜',
    )
    await scene.assets.add(hero, dock)
    await Scene.filter(id=scene.id).update(
        description='雾中等待',
        duration=5,
        prompt_params=shot_cfg.model_dump(mode='json'),
        prompt=format_storyboard_prompt(shot_cfg, entities=entities),
    )
    await service.read_creation_context(scene.chapter_id)
    await service.read([AgentTarget(kind='scene', id=scene.id)])

    # 1) Duration > shot_duration_max (15s) is rejected
    with pytest.raises(ValueError, match='单分镜最长时长'):
        await service.apply(
            CreationChangeSet.model_validate({
                'operations': [{'operation': 'update_scene', 'scene_id': scene.id, 'fields': {'duration': 20}}]
            }),
            tool_call_id='too-long',
        )

    # 2) Structured duration change (5s -> 8s) rescales actions and dialogue automatically
    saved = await service.apply(
        CreationChangeSet.model_validate({
            'operations': [{'operation': 'update_scene', 'scene_id': scene.id, 'fields': {'duration': 8}}]
        }),
        tool_call_id='stretch-8s',
    )
    updated_scene = await Scene.get(id=scene.id)
    assert updated_scene.duration == 8
    assert '0s-8s:' in (updated_scene.prompt or '')
    assert saved.changes[0]['after']['duration'] == 8

    # 3) CreateScene with structure mentioning 码头 without explicitly passing dock.id auto-binds dock!
    created_change = await service.apply(
        CreationChangeSet.model_validate({
            'operations': [
                {
                    'operation': 'create_scene',
                    'client_ref': 'dock_new',
                    'after': scene.id,
                    'duration': 6,
                    'description': '女主在雾港码头转身望向浓雾深处',
                    'assets': [hero.id],
                    'structure': {
                        'shot_size_and_camera': '近景正面机位',
                        'visual_style': '冷调写实悬疑',
                        'effect_restrictions': '禁止违和特效',
                        'time_setting': '深夜浓雾',
                        'environment': '雾港码头三号泊位湿滑地面',
                        'spatial_relationships': '@{女主}站在泊位边缘面向浓雾',
                        'visual_prose': '@{女主}在码头昏黄灯影下猛然转身。',
                        'actions': ['@{女主}猛然转身看向雾气深处'],
                    },
                }
            ]
        }),
        tool_call_id='create-dock-auto',
    )
    new_scene = await Scene.get(id=created_change.changes[0]['target_id'])
    bound_ids = sorted(await new_scene.assets.all().values_list('id', flat=True))
    assert bound_ids == sorted([hero.id, dock.id])


def test_deep_agent_prompt_includes_clarify_readonly_scope_and_language_rules():
    from prompts.skill_pack import SkillSnapshot, instructions as render_skill, snapshot_skills

    zh_prompt = instructions('zh', {'project_facts': {'episode_count': 0}})
    en_prompt = instructions('en', {'project_facts': {'episode_count': 0}})
    assert '【五、先追问确认 vs 直接执行的边界】' in zh_prompt
    assert 'read_only（只读/仅咨询模式）' in zh_prompt
    assert 'update_project_profile' in zh_prompt
    assert '最小改动原则' in zh_prompt
    assert '严格区分工作台「分镜卡片（scene' in zh_prompt
    assert '100% 完整保留该分镜原有的全部子镜头' in zh_prompt
    assert 'language=zh' in zh_prompt
    assert 'language=en' in en_prompt

    auth_rendered = render_skill(SkillSnapshot.model_validate(snapshot_skills()), 'zh', 'authorization')
    assert 'kind="scene"' in auth_rendered
    assert '就是分镜/镜头' in auth_rendered


def test_scene_fields_drops_redundant_name_and_coerces_misrouted_update_setting():
    cs = CreationChangeSet.model_validate({
        'operations': [
            {
                'operation': 'update_setting',
                'target': {'kind': 'scene', 'id': 42},
                'fields': {'description': '翻看邮戳', 'name': '第 1 章 · 分镜 5'},
            }
        ]
    })
    op = cs.operations[0]
    assert op.operation == 'update_scene'
    assert op.scene_id == 42
    assert op.fields.description == '翻看邮戳'


def test_create_and_update_scene_normalize_empty_prompt_dual_prompt_and_misplaced_fields():
    c1 = CreateScene.model_validate({
        'operation': 'create_scene',
        'client_ref': 'shot_a',
        'duration': 5,
        'description': '推门进入室内',
        'prompt': '',
        'structure': {'visual_prose': '主角推开木门走入室内。', 'actions': ['0s-5s: 主角推门而入']},
    })
    assert c1.prompt is None and c1.structure is not None

    c2 = CreateScene.model_validate({
        'operation': 'create_scene',
        'client_ref': 'shot_b',
        'duration': 5,
        'description': '停步回望',
        'prompt': '重复传入的整段文本',
        'structure': {'visual_prose': '主角停步回望走廊。', 'actions': ['0s-5s: 主角停步回望']},
    })
    assert c2.prompt is None and c2.structure is not None

    cs = CreationChangeSet.model_validate({
        'operations': [
            {
                'operation': 'update_scene',
                'scene_id': 11,
                'prompt': '0s-4s: 新的完整镜头文本。',
                'assets': [1, 2],
            },
            {
                'operation': 'update_scene',
                'scene_id': 12,
                'fields': {
                    'prompt': '',
                    'visual': {
                        'duration': '6s',
                        'description': '更新后的镜头概述',
                        'camera_movement': '缓慢向右横移',
                    },
                },
            },
        ]
    })
    op0, op1 = cs.operations
    assert op0.fields.prompt == '0s-4s: 新的完整镜头文本。'
    assert op0.fields.assets == [1, 2]
    assert op1.fields.prompt is None
    assert op1.fields.duration == 6.0
    assert op1.fields.description == '更新后的镜头概述'
    assert op1.fields.visual is not None and op1.fields.visual.camera_movement == '缓慢向右横移'


@pytest.mark.asyncio
async def test_project_scope_missing_chapter_lists_options_and_location_binding_rejects_suffix_guessing():
    service, scene, hero, _, _ = await crud()
    ch2 = await Chapter.create(novel_id=service.novel_id, number=2, name='雨夜追踪', content='雨夜')
    warehouse = await Asset.create(
        novel_id=service.novel_id,
        canonical_name='城西废弃仓库',
        aliases=['西郊旧仓'],
        asset_type=2,
        description='铁皮锈蚀的空旷厂房',
        base_traits='铁皮锈蚀的空旷厂房，高窗透入冷光',
        source_chapters=[1],
    )

    # 1) Project scope without request.chapter_id or explicit chapter_ids must NOT default to Episode 1
    service.request.write_scope = 'project'
    service.request.chapter_id = None
    service.scope.request.write_scope = 'project'
    service.scope.request.chapter_id = None
    with pytest.raises(ValueError) as exc_info:
        await service.apply(
            CreationChangeSet.model_validate({
                'operations': [
                    {
                        'operation': 'create_setting',
                        'kind': 'asset',
                        'client_ref': 'new_prop',
                        'asset_type': 3,
                        'name': '旧怀表',
                        'description': '铜壳怀表',
                        'prompt': '铜壳怀表，白底罗马数字表盘',
                    }
                ]
            }),
            tool_call_id='missing-ch',
        )
    assert '请指定不重复的适用章节' in str(exc_info.value)
    assert f'chapter_id={ch2.id}' in str(exc_info.value)

    # 2) Scene location binding must NOT guess by 2-4 trailing chars ('仓库'), only full name or alias
    service.request.chapter_id = scene.chapter_id
    service.scope.request.chapter_id = scene.chapter_id
    await service.read_creation_context(scene.chapter_id)
    suffix_only = await service.apply(
        CreationChangeSet.model_validate({
            'operations': [
                {
                    'operation': 'create_scene',
                    'client_ref': 'suffix_shot',
                    'after': scene.id,
                    'duration': 5,
                    'description': '女主躲在仓库角落屏住呼吸',
                    'assets': [hero.id],
                    'structure': {
                        'visual_prose': '@{女主}半蹲在昏暗仓库角落。',
                        'environment': '堆满木箱的仓库角落',
                        'actions': ['0s-5s: @{女主}屏住呼吸观察门口'],
                    },
                }
            ]
        }),
        tool_call_id='no-suffix-guess',
    )
    suffix_scene = await Scene.get(id=suffix_only.changes[0]['target_id'])
    assert warehouse.id not in await suffix_scene.assets.all().values_list('id', flat=True)

    alias_match = await service.apply(
        CreationChangeSet.model_validate({
            'operations': [
                {
                    'operation': 'create_scene',
                    'client_ref': 'alias_shot',
                    'after': suffix_scene.id,
                    'duration': 5,
                    'description': '女主走入西郊旧仓中央',
                    'assets': [hero.id],
                    'structure': {
                        'visual_prose': '@{女主}缓步走入西郊旧仓高窗下。',
                        'environment': '西郊旧仓空旷铁皮室内',
                        'actions': ['0s-5s: @{女主}抬头观察高窗'],
                    },
                }
            ]
        }),
        tool_call_id='exact-alias-bind',
    )
    alias_scene = await Scene.get(id=alias_match.changes[0]['target_id'])
    assert warehouse.id in await alias_scene.assets.all().values_list('id', flat=True)


@pytest.mark.asyncio
async def test_repeated_identical_tool_error_converges_even_when_interspersed_with_successes():
    from services.creation_agent.reliability import RepairExhausted
    from services.creation_agent.tool_policy import CONVERSATION_SAME_ERROR_LIMIT, ConversationToolRepairTracker

    tracker = ConversationToolRepairTracker(repair_root=None, message_id=1)
    repeated_err = "[{'type': 'value_error', 'loc': ('operations', 0, 'create_scene'), 'msg': '新增分镜必须提供完整文本或完整结构，二选一'}]"
    for idx in range(CONVERSATION_SAME_ERROR_LIMIT - 1):
        await tracker.record_failure('apply_creation_changes', repeated_err)
        tracker.raise_if_exhausted()
        # Even if a single-shot call succeeds in between, non-resettable signature count keeps climbing
        tracker.record_success('apply_creation_changes')
    await tracker.record_failure('apply_creation_changes', repeated_err.replace('0', '3'))
    with pytest.raises(RepairExhausted):
        tracker.raise_if_exhausted()


@pytest.mark.asyncio
async def test_own_writes_refresh_observed_dependencies_and_create_episode_writes_screenplay():
    service, scene1, hero, _, _ = await crud()
    service.request.write_scope = 'project'
    service.scope.request.write_scope = 'project'
    scene2 = await Scene.create(
        chapter_id=scene1.chapter_id,
        sequence=2,
        description='第二镜',
        duration=5,
        prompt='0s-5s: @{女主}在门口停步，女主轻声开口。',
    )
    await scene1.assets.add(hero)
    await scene2.assets.add(hero)
    await Scene.filter(id=scene1.id).update(prompt='0s-6s: @{女主}推门观察。')

    # Pre-read all targets once at start of turn
    await service.read([
        AgentTarget(kind='asset', id=hero.id),
        AgentTarget(kind='scene', id=scene1.id),
        AgentTarget(kind='scene', id=scene2.id),
    ])
    await service.read_episode_script(scene1.chapter_id)

    # 1) create_episode with content=... must write into screenplay, leaving content empty (PHASE-005)
    ep_change = await service.create_episode(
        name='第2集 暗线浮现',
        content='第2集 暗线浮现\n\n2-1 走廊 内 夜\n△ 灯光闪烁。',
        tool_call_id='create-ep-2',
    )
    ep2 = await Chapter.get(id=ep_change.changes[0]['target_id'])
    assert '2-1 走廊' in (ep2.screenplay or '')
    assert ep2.content == ''

    # 2) update_project_profile and revise_episode_script must NOT invalidate already-read scenes (SCOPE-008)
    await service.update_project_profile(project_setting='更新后的世界观人物总表', tool_call_id='upd-proj')
    await service.revise_episode_script(scene1.chapter_id, '第1集 修订稿\n\n1-1 室内 内 夜\n△ 推门。', None, 'rev-ep1')

    # 3) Multi-op batch: update_setting (with rename) + update_scene + delete in one batch (ROB-012 & SCOPE-008)
    await service.apply(
        CreationChangeSet.model_validate({
            'operations': [
                {
                    'operation': 'update_setting',
                    'target': {'kind': 'asset', 'id': hero.id},
                    'fields': {'name': '沈青', 'description': '改名后的主角'},
                },
                {
                    'operation': 'update_scene',
                    'scene_id': scene2.id,
                    'fields': {
                        'prompt_replacements': [
                            {'old': '@{女主}在门口停步，女主轻声开口。', 'new': '@{沈青}在门口停步，沈青轻声开口。'},
                        ]
                    },
                },
                {
                    'operation': 'delete',
                    'target': {'kind': 'scene', 'id': scene1.id},
                },
            ]
        }),
        tool_call_id='multi-op-batch',
    )
    assert (await Asset.get(id=hero.id)).canonical_name == '沈青'
    updated_p2 = (await Scene.get(id=scene2.id)).prompt or ''
    assert '@{沈青}在门口停步' in updated_p2 and '女主' not in updated_p2
    assert not await Scene.filter(id=scene1.id).exists()


@pytest.mark.asyncio
async def test_modify_image_uses_shared_production_authorization_without_keyword_regex(monkeypatch):
    from unittest.mock import AsyncMock
    from controllers.asset import asset_controller
    from models.ai_task import AiTask
    from models.creation_agent import AgentConversation, AgentMessage
    from schemas.agent_workflow import ProductionAuthorization
    from services.creation_agent.authorization import pending_production
    from services.creation_agent.image_edit_tools import modify_image
    from services.creation_agent.skill_execution import SkillExecution, current_execution

    service, _, hero, _, _ = await crud()
    conv = await AgentConversation.create(novel_id=service.novel_id)
    called = False

    async def forbidden_reference(*args, **kwargs):
        nonlocal called
        called = True
        raise AssertionError('unconfirmed free-text request must not submit paid reference_image task')

    monkeypatch.setattr(asset_controller, 'reference', forbidden_reference)

    # 1) Text-only setting edit -> authorization returns empty intents -> no task & no pending proposal
    task1 = await AiTask.create(task_type=7, status=2, request_params={'novel_id': service.novel_id, 'prompt_language': 'zh'})
    service.task_id = task1.id
    service.request = service.request.model_copy(update={
        'message': '把女主的衣服换成黑色皮夹克，别的不变，脸千万别动',
        'write_scope': 'selected',
        'targets': [AgentTarget(kind='asset', id=hero.id)],
        'production_intents': [],
    })
    user1 = await AgentMessage.create(
        conversation=conv,
        task=task1,
        role='user',
        request_id=uuid4(),
        request_hash='u1',
        run_input=service.request.model_dump(mode='json'),
    )
    assistant1 = await AgentMessage.create(
        conversation=conv,
        task=task1,
        role='assistant',
        request_id=user1.request_id,
        request_hash='u1',
    )
    exec1 = SkillExecution({'novel_id': service.novel_id, 'user_id': 1, 'task_id': str(task1.id)}, assistant1, AsyncMock())
    exec1.generate = AsyncMock(return_value=ProductionAuthorization(intents=[]))
    token = current_execution.set(exec1)
    try:
        res1 = await modify_image(
            service,
            AgentTarget(kind='asset', id=hero.id),
            updated_prompt='黑色皮夹克，面容保持不变',
            tool_call_id='text-only-img-call',
            source_message=user1,
        )
    finally:
        current_execution.reset(token)

    assert not called
    assert res1['submitted'] is False
    assert res1['status'] == 'not_authorized'
    assert await pending_production(task1.id) is None
    assert '黑色皮夹克' in ((await Asset.get(id=hero.id)).base_traits or '')

    # 2) Free-text image request -> authorization returns image proposal -> confirmation_required (pending_production populated, 0 AiTasks created)
    task2 = await AiTask.create(task_type=7, status=2, request_params={'novel_id': service.novel_id, 'prompt_language': 'zh'})
    service.task_id = task2.id
    msg_img = '把她的皮夹克换成驼色风衣，然后重新出一张图'
    service.request = service.request.model_copy(update={
        'message': msg_img,
        'write_scope': 'selected',
        'targets': [AgentTarget(kind='asset', id=hero.id)],
        'production_intents': [],
    })
    user2 = await AgentMessage.create(
        conversation=conv,
        task=task2,
        role='user',
        request_id=uuid4(),
        request_hash='u2',
        run_input=service.request.model_dump(mode='json'),
    )
    assistant2 = await AgentMessage.create(
        conversation=conv,
        task=task2,
        role='assistant',
        request_id=user2.request_id,
        request_hash='u2',
    )
    exec2 = SkillExecution({'novel_id': service.novel_id, 'user_id': 1, 'task_id': str(task2.id)}, assistant2, AsyncMock())
    exec2.generate = AsyncMock(return_value=ProductionAuthorization.model_validate({
        'intents': [{'operation': 'image', 'target_id': hero.id, 'source_quote': '重新出一张图'}],
    }))
    token = current_execution.set(exec2)
    try:
        res2 = await modify_image(
            service,
            AgentTarget(kind='asset', id=hero.id),
            updated_prompt='驼色风衣，面容保持不变',
            tool_call_id='propose-img-call',
            source_message=user2,
        )
    finally:
        current_execution.reset(token)

    assert not called
    assert res2['submitted'] is False
    assert res2['status'] == 'confirmation_required'
    proposal = await pending_production(task2.id)
    assert proposal is not None
    assert proposal['intents'][0]['operation'] == 'image'
    assert proposal['intents'][0]['target_id'] == hero.id
    assert '驼色风衣' in ((await Asset.get(id=hero.id)).base_traits or '')


@pytest.mark.asyncio
async def test_structured_scene_prompt_replacements_sync_structure_and_include_prompt_on_explicit_read():
    service, scene, hero, _, _ = await crud()
    entities = [
        SceneEntity(asset_id=hero.id, name=hero.canonical_name, aliases=[], asset_type='人物', description=hero.base_traits),
    ]
    shot_cfg = SoraScenePromptConfig(
        sequence=1,
        description='推门入内',
        duration='5s',
        shot_size_and_camera='近景平视机位',
        visual_style='写实电影质感',
        effect_restrictions=['禁止廉价发光特效'],
        time_setting='夜晚室内',
        environment='老旧走廊',
        spatial_relationships='人物位于画面中央',
        visual_prose='@{女主}掋开木门步入走廊。',
        actions=['0s-5s: @{女主}掋开木门步入走廊。'],
        format_and_look='35mm 数字摄影',
        lenses_and_filtration='35mm 球面镜头',
        lighting_and_atmosphere='走廊暖黄壁灯',
        grade_and_palette='沉稳电影调色',
        camera_movement='平稳跟拍',
        sound_design='木门吱呀声与纸面抳动的轻响',
        narration=[],
        dialogue=[],
        transition='自然衔接下一镜',
    )
    await scene.assets.add(hero)
    await Scene.filter(id=scene.id).update(
        description='推门入内',
        duration=5,
        prompt_params=shot_cfg.model_dump(mode='json'),
        prompt=format_storyboard_prompt(shot_cfg, entities=entities),
    )

    # Explicit include_prompt returns rendered prompt even when edit_mode == 'changes'
    compact = (await service.read([AgentTarget(kind='scene', id=scene.id)], use_cache=True))[0]
    assert compact['edit_mode'] == 'changes' and 'prompt' not in compact
    with_prompt = (await service.read([AgentTarget(kind='scene', id=scene.id)], use_cache=True, include_prompt=True))[0]
    assert 'prompt' in with_prompt and '掋开木门' in with_prompt['prompt']

    # prompt_replacements on structured scene updates both prompt_params and rendered prompt even when phrase is mirrored
    await service.apply(
        CreationChangeSet.model_validate({
            'operations': [
                {
                    'operation': 'update_scene',
                    'scene_id': scene.id,
                    'fields': {
                        'prompt_replacements': [
                            {'old': '掋开', 'new': '推开'},
                            {'old': '纸面抳动的轻响', 'new': '纸面摩挲的轻响'},
                        ]
                    },
                }
            ]
        }),
        tool_call_id='fix-structured-typos',
    )
    refreshed = await Scene.get(id=scene.id)
    assert '推开木门' in (refreshed.prompt or '') and '掋开' not in (refreshed.prompt or '')
    assert '推开木门' in json.dumps(refreshed.prompt_params, ensure_ascii=False)
    assert '纸面摩挲的轻响' in (refreshed.prompt or '')

    # Rendered label prefix ('视觉风格：...') and cross-batch turn_refs + non-ASCII client_ref normalization
    await service.apply(
        CreationChangeSet.model_validate({
            'operations': [
                {
                    'operation': 'update_scene',
                    'scene_id': scene.id,
                    'fields': {
                        'prompt_replacements': [
                            {'old': '视觉风格：写实电影质感', 'new': '视觉风格：冷峻悬疑胶片质感'},
                        ]
                    },
                }
            ]
        }),
        tool_call_id='fix-prefixed-label',
    )
    assert '冷峻悬疑胶片质感' in ((await Scene.get(id=scene.id)).prompt or '')

    await service.read_creation_context(scene.chapter_id)
    b1 = await service.apply(
        CreationChangeSet.model_validate({
            'operations': [
                {
                    'operation': 'create_scene',
                    'client_ref': '1_摊位前镜',
                    'after': scene.id,
                    'duration': 4,
                    'description': '主角停步',
                    'assets': [hero.id],
                    'structure': {'visual_prose': '@{女主}在门口停步。', 'actions': ['0s-4s: @{女主}在门口停步。']},
                }
            ]
        }),
        tool_call_id='batch-ref-1',
    )
    s_b1_id = b1.changes[0]['target_id']
    b2 = await service.apply(
        CreationChangeSet.model_validate({
            'operations': [
                {
                    'operation': 'create_scene',
                    'client_ref': 's_next',
                    'after': '1_摊位前镜',
                    'duration': 4,
                    'description': '主角转身',
                    'assets': [hero.id],
                    'structure': {'visual_prose': '@{女主}缓缓转身。', 'actions': ['0s-4s: @{女主}缓缓转身。']},
                }
            ]
        }),
        tool_call_id='batch-ref-2',
    )
    s_b2 = await Scene.get(id=b2.changes[0]['target_id'])
    s_b1 = await Scene.get(id=s_b1_id)
    assert s_b2.sequence == s_b1.sequence + 1


def test_current_storyboard_structure_tolerates_reordered_entity_reference_header():
    from prompts.storyboard import CINEMATIC_STORYBOARD_STRATEGY
    from services.creation_agent.prompt_edits import current_storyboard_structure

    e1 = SceneEntity(asset_id=1, name='角色甲', aliases=[], asset_type='人物', description='黑色短发外套')
    e2 = SceneEntity(asset_id=2, name='角色乙', aliases=[], asset_type='人物', description='灰色长衫')
    cfg = SoraScenePromptConfig(
        sequence=3,
        description='推门对视',
        duration='5s',
        shot_size_and_camera='全景',
        visual_style='冷色写实悬疑风',
        effect_restrictions=['禁止廉价发光特效'],
        time_setting='深夜',
        environment='室内走廊',
        spatial_relationships='两人相对站立',
        visual_prose='@{角色乙}站在门口，@{角色甲}转身看他。',
        actions=['0s-5s: @{角色乙}站在门口，@{角色甲}转身看他。'],
        format_and_look='35mm 数字摄影',
        lenses_and_filtration='35mm 球面镜头',
        lighting_and_atmosphere='冷调顶光',
        grade_and_palette='低饱和青灰',
        camera_movement='缓慢推镜',
        sound_design='走廊风声',
        narration=[],
        dialogue=[],
        transition='自然切入下一镜',
    )
    rendered_reversed = format_storyboard_prompt(cfg, entities=[e2, e1])
    parsed = current_storyboard_structure(
        prompt=rendered_reversed,
        params=cfg.model_dump(mode='json'),
        sequence=3,
        description='推门对视',
        duration=5.0,
        entities=[e1, e2],
        strategy=CINEMATIC_STORYBOARD_STRATEGY,
    )
    assert parsed is not None


@pytest.mark.parametrize("blocking_map", [None, {}, {"assets": [], "cameras": []}])
def test_current_storyboard_structure_treats_empty_blocking_map_as_absent(blocking_map):
    from prompts.storyboard import CINEMATIC_STORYBOARD_STRATEGY
    from services.creation_agent.prompt_edits import current_storyboard_structure

    params = {
        "sequence": 1, "description": "推门", "duration": "5s",
        "shot_size_and_camera": "全景", "visual_style": "写实", "effect_restrictions": [],
        "time_setting": "夜", "environment": "走廊", "spatial_relationships": "无",
        "visual_prose": "人走过来", "actions": ["0s-5s: 人走过来"], "format_and_look": "35mm",
        "lenses_and_filtration": "无", "lighting_and_atmosphere": "顶光", "grade_and_palette": "青灰",
        "camera_movement": "固定", "sound_design": "风声", "transition": "切",
        "rendering_version": "agent-skills-v1", "blocking_map": blocking_map,
    }
    parsed = current_storyboard_structure(
        prompt=None, params=params, sequence=1, description="推门", duration=5.0,
        entities=[], strategy=CINEMATIC_STORYBOARD_STRATEGY,
    )
    assert parsed is not None


@pytest.mark.asyncio
async def test_create_scene_preserves_single_explicit_location_while_pruning_unmentioned_characters():
    service, scene, hero, _, _ = await crud()
    bystander = await Asset.create(
        novel_id=service.novel_id,
        canonical_name='无关路人',
        asset_type=1,
        description='未出镜角色',
        base_traits='黑色卫衣路人',
        source_chapters=[1],
    )
    office = await Asset.create(
        novel_id=service.novel_id,
        canonical_name='城西旧办公楼',
        asset_type=2,
        description='老旧走廊与铁皮档案柜',
        base_traits='老旧走廊与铁皮档案柜，百叶窗斜光',
        source_chapters=[1],
    )
    await service.read_creation_context(scene.chapter_id)
    created = await service.apply(
        CreationChangeSet.model_validate({
            'operations': [
                {
                    'operation': 'create_scene',
                    'client_ref': 'closeup_drawer',
                    'after': scene.id,
                    'duration': 5,
                    'description': '特写拉开铁皮档案柜抽屉翻找卷宗',
                    'assets': [hero.id, bystander.id, office.id],
                    'structure': {
                        'visual_prose': '@{女主}指尖划过发黄卷宗封面。',
                        'environment': '铁皮档案柜前百叶窗斜光',
                        'actions': ['0s-5s: @{女主}拉开抽屉抽出卷宗'],
                    },
                }
            ]
        }),
        tool_call_id='keep-explicit-loc',
    )
    new_scene = await Scene.get(id=created.changes[0]['target_id'])
    bound_ids = set(await new_scene.assets.all().values_list('id', flat=True))
    assert hero.id in bound_ids
    assert office.id in bound_ids
    assert bystander.id not in bound_ids


@pytest.mark.asyncio
async def test_transient_stream_drop_retries_transparently_without_losing_tool_call(monkeypatch, tmp_path):
    import httpx
    await GeneralConfig.update_or_create(id=1, defaults={'prompt_language': 'zh'})
    conversation, request, _ = await session_fixture(runtime='deepagents')
    monkeypatch.setattr(settings, 'CREATION_AGENT_CHECKPOINT_PATH', str(tmp_path / 'stream_retry.db'))

    calls = 0

    async def flaky_stream(messages, info):
        nonlocal calls
        calls += 1
        if calls == 1:
            yield '正在更新项目画幅。'
            raise httpx.RemoteProtocolError(
                'peer closed connection without sending complete message body (incomplete chunked read)'
            )
        elif calls == 2:
            yield '正在更新项目画幅。'
            yield {
                0: DeltaToolCall(
                    name='update_project_profile',
                    tool_call_id='retry-ok-1',
                    json_args='{"aspect_ratio": "9:16"}',
                )
            }
        else:
            yield '项目画幅已更新为 9:16。'

    monkeypatch.setattr(
        'services.creation_agent.handler.configured_model',
        lambda *a, **kw: FunctionModel(stream_function=flaky_stream),
    )
    executor = AiTaskExecutor()
    executor.register(AiTaskTypeEnum.creation_agent, CreationAgentTaskHandler())

    req = request.model_copy(update={
        'request_id': uuid4(),
        'message': '把画幅改成9:16',
        'targets': [],
        'write_scope': 'project',
    })
    task = await agent_sessions.submit(conversation, req, AuthContext())
    await executor.run(task)
    await task.refresh_from_db()
    assert task.status == 3, task.error_message
    assert calls == 3
    assert (await Novel.get(id=conversation.novel_id)).aspect_ratio == '9:16'


@pytest.mark.asyncio
async def test_variant_refs_auto_bind_parent_asset_and_infer_omitted_operation_and_clean_segment_numbers():
    service, scene, hero, variant, _ = await crud()
    await service.read_creation_context(scene.chapter_id)
    cs = CreationChangeSet.model_validate({
        'operations': [
            {
                'client_ref': 'auto_op_prop',
                'asset_type': 3,
                'name': '旧铁盒',
                'description': '生锈铁盒',
                'prompt': '生锈铁盒，边缘斑驳',
            },
            {
                'operation': 'create_scene',
                'client_ref': 'var_shot',
                'after': scene.id,
                'duration': 6,
                'description': '主角抱着旧铁盒走过街角',
                'assets': ['auto_op_prop'],
                'variant_refs': [variant.id],
                'structure': {
                    'visual_prose': '@{女主#雨夜}抱着@{旧铁盒}走过街角。',
                    'actions': ['0s-6s: @{女主#雨夜}抱着@{旧铁盒}走过街角。'],
                    'segments': [
                        {
                            'sequence': 1,
                            'duration': 6,
                            'description': '镜头1：街角跟随',
                            'shot_size_and_camera': '中景跟拍',
                            'visual_prose': '（镜头1）@{女主#雨夜}抱着@{旧铁盒}快步前行。',
                            'actions': ['0s-6s: 镜头1：@{女主#雨夜}快步前行。'],
                            'camera_movement': '侧向平稳跟拍',
                        }
                    ],
                },
            },
        ]
    })
    saved = await service.apply(cs, tool_call_id='variant-auto-parent')
    new_scene = await Scene.get(id=saved.changes[1]['target_id'])
    bound_ids = set(await new_scene.assets.all().values_list('id', flat=True))
    assert hero.id in bound_ids
    assert new_scene.metadata['asset_variant_ids'][str(hero.id)] == variant.id


@pytest.mark.asyncio
async def test_save_scene_prompts_normalizes_bare_linked_references_and_rejects_unlinked():
    from models.asset import Asset
    from schemas.creation_agent import AgentTarget
    from services.creation_agent.deep_model import _is_transient_stream_drop

    assert _is_transient_stream_drop(RuntimeError('Upstream response stream was interrupted'))
    assert not _is_transient_stream_drop(ValueError('素材引用格式无效，请只使用 @{完整实体名}'))

    service, scene, hero, _, _ = await crud()
    dock = await Asset.create(
        novel_id=service.novel_id,
        canonical_name='东区旧仓库',
        aliases=[],
        asset_type=2,
        description='夜晚浓雾笼罩的旧仓库',
        base_traits='夜晚浓雾笼罩的旧仓库，冷蓝色调',
        source_chapters=[1],
    )
    await scene.assets.add(hero, dock)
    await service.read([AgentTarget(kind='scene', id=scene.id)], full_prompt=True)

    change = await service.save_scene_prompts(
        {scene.id: '0s-6s: @{女主}站在夜晚浓雾的@东区旧仓库中央，冷蓝逆光勾勒女主肩线。'},
        'bare-ref-ok',
    )
    assert change is not None
    await scene.refresh_from_db()
    assert '@{东区旧仓库}' in scene.prompt
    assert '勾勒女主肩线' in scene.prompt

    # Unlinked bare @reference must still be rejected
    await service.read([AgentTarget(kind='scene', id=scene.id)], full_prompt=True)
    with pytest.raises(ValueError, match='素材引用格式无效'):
        await service.save_scene_prompts(
            {scene.id: '0s-6s: @{女主}看着@未关联角色转身离开。'},
            'unlinked-ref-bad',
        )


@pytest.mark.asyncio
async def test_cross_batch_created_asset_version_stays_aligned_for_subsequent_variant_and_delete_shorthand():
    from models.asset import Asset
    from services.creation_agent.object_state import object_version

    service, scene, _, _, _ = await crud()
    service.request.write_scope = 'project'
    service.scope.request.write_scope = 'project'
    await service.read_creation_context(scene.chapter_id)

    batch1 = await service.apply(
        CreationChangeSet.model_validate({
            'operations': [
                {
                    'operation': 'create_setting',
                    'kind': 'asset',
                    'asset_type': 2,
                    'chapter_ids': [scene.chapter_id],
                    'client_ref': 's_station',
                    'name': '南站货运场',
                    'description': '晴夜货运站场',
                    'prompt': '空旷的现代货运站场，水泥地面与钢梁雨棚。',
                }
            ]
        }),
        tool_call_id='batch1-create-parent',
    )
    parent_id = batch1.changes[0]['target_id']
    reloaded = await Asset.get(id=parent_id)
    assert service.observed[('asset', parent_id)] == await object_version(reloaded)

    # Batch 2 in the SAME turn creates a variant referencing batch 1's client_ref AND numeric ID without re-reading
    batch2 = await service.apply(
        CreationChangeSet.model_validate({
            'operations': [
                {
                    'operation': 'create_setting',
                    'kind': 'variant',
                    'chapter_ids': [scene.chapter_id],
                    'client_ref': 'v_station_rain',
                    'parent': 's_station',
                    'name': '南站货运场·暴雨夜',
                    'description': '暴雨夜货运站场',
                    'prompt': '暴雨倾盆的现代货运站场，水泥地面水洼反光。',
                },
                {
                    'operation': 'create_setting',
                    'kind': 'variant',
                    'chapter_ids': [scene.chapter_id],
                    'client_ref': 'v_station_dawn',
                    'parent': parent_id,
                    'name': '南站货运场·黎明',
                    'description': '黎明货运站场',
                    'prompt': '黎明薄雾中的现代货运站场，天际泛起冷白晨光。',
                },
            ]
        }),
        tool_call_id='batch2-create-variants',
    )
    assert len(batch2.changes) == 2

    # Unambiguous DeleteObject shorthand (scene_id) and UpdateScene redundant target are normalized cleanly
    parsed = CreationChangeSet.model_validate({
        'operations': [
            {'operation': 'update_scene', 'scene_id': scene.id, 'target': {'kind': 'scene', 'id': scene.id}, 'duration': 5},
            {'operation': 'delete', 'scene_id': scene.id},
            {
                'operation': 'create_setting',
                'client_ref': 'str_type_char',
                'asset_type': '1',
                'chapter_id': str(scene.chapter_id),
                'name': '夜班门卫',
                'description': '值班门卫',
                'prompt': '老门卫，深蓝制服',
            },
        ]
    })
    assert parsed.operations[0].scene_id == scene.id
    assert parsed.operations[1].target.kind == 'scene' and parsed.operations[1].target.id == scene.id
    assert parsed.operations[2].asset_type == 1
    assert parsed.operations[2].chapter_ids == [scene.chapter_id]


@pytest.mark.asyncio
async def test_cross_model_responses_stream_drop_strict_json_repair_and_catalog_summary_contract():
    from pydantic_ai.exceptions import ModelHTTPError
    from schemas.creation_objects import CreationObjectQuery
    from services.creation_agent.deep_model import _is_transient_stream_drop
    from services.creation_agent.strict_text import parse_strict_json

    # 1) Transient HTTP 502 / 503 / 429 are retried; permanent 503 'No available accounts' and 401 are NOT retried
    assert _is_transient_stream_drop(
        ModelHTTPError(status_code=502, model_name='m', body={'message': 'Upstream service temporarily unavailable'})
    )
    assert _is_transient_stream_drop(
        ModelHTTPError(status_code=503, model_name='m', body={'message': 'Service temporarily unavailable'})
    )
    assert _is_transient_stream_drop(RuntimeError('Concurrency limit exceeded for account, please retry later'))
    assert _is_transient_stream_drop(RuntimeError('Upstream response failed (server_error): Upstream error'))
    assert _is_transient_stream_drop(RuntimeError('Streamed response ended without content or tool calls'))
    assert not _is_transient_stream_drop(
        ModelHTTPError(status_code=503, model_name='m', body={'message': 'No available accounts: no available accounts'})
    )
    assert not _is_transient_stream_drop(
        ModelHTTPError(status_code=401, model_name='m', body={'message': 'Incorrect API key provided'})
    )

    # 2) parse_strict_json repairs unambiguous extra `}` right before trailing top-level key
    broken_extra_brace = '{"prompts":{"9954":"冷色写实风\\n镜头1：人物停步。"}}, "reply":"已将自行车改为三轮车。"}'
    repaired = parse_strict_json(broken_extra_brace)
    assert repaired == {
        'prompts': {'9954': '冷色写实风\n镜头1：人物停步。'},
        'reply': '已将自行车改为三轮车。',
    }

    # 3) CreationCatalog.search must NOT expose a misleading `read_only: True` flag
    service, _, _, _, _ = await crud()
    catalog_data = await service.catalog.search(CreationObjectQuery(scope='project'))
    assert 'read_only' not in catalog_data

    # 4) sub2API insufficient balance maps to clear user-facing balance message
    from services.creation_agent.handler import public_run_error
    err_copy = public_run_error(
        "status_code: 403, model_name: m, body: {'message': 'insufficient balance', 'type': 'billing_error'}",
        [],
    )
    assert '额度不足' in err_copy or 'balance' in err_copy.lower()
