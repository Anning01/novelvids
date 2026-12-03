import pytest

from test.remake_fixtures import synthetic_snapshot


@pytest.mark.parametrize('reply', ['请提供原视频后再生成设定。', '{"error":"missing video"}', '{"characters":"name"}'])
def test_reply_without_inventory_sections_cannot_complete_asset_identification(reply):
    from services.remake.delivered_output import delivered_assets
    with pytest.raises(ValueError, match="资产清单"):
        delivered_assets(reply, synthetic_snapshot(), 'zh', '9:16')


def test_explicit_empty_inventory_remains_valid():
    from services.remake.delivered_output import delivered_assets
    empty = {'characters': [], 'scenes': [], 'objects': []}
    assert delivered_assets(empty, synthetic_snapshot(), 'zh', '9:16') == empty


@pytest.mark.asyncio
@pytest.mark.parametrize('batch', [False, True])
async def test_json_shot_cannot_complete_or_be_recovered_from_a_plain_reply(monkeypatch, batch):
    from unittest.mock import AsyncMock
    from pydantic_ai.models.function import FunctionModel
    from models.ai_task import AiTask
    from models.agent_operation import AgentOperation
    from models.config import AiModelConfig
    from schemas.remake_motion import shot_contracts
    from services.creation_agent.production import conversation_for_task
    from services.creation_agent.skill_execution import SkillExecution, prepare_workflow
    from services.remake.output_recovery import recover_failed_material
    from test.test_services.test_skill_workflow import enabled_project

    novel, _, _ = await enabled_project()
    workflow = await prepare_workflow({'novel_id': novel.id, 'prompt_language': 'zh'})
    workflow.update(remake_action_memory='timeline', remake_context_version=5)
    await AiModelConfig.filter(id=workflow['assistant_model_config_id']).update(supports_json_output=True)
    task = await AiTask.create(task_type=6, status=2, request_params=workflow)
    message = await conversation_for_task(task)
    calls = []
    async def respond(messages, info):
        calls.append(info)
        yield '请提供原始视频。'
    model = FunctionModel(stream_function=respond)
    model.client = AsyncMock()
    monkeypatch.setattr('services.creation_agent.handler.configured_model', lambda *args, **kwargs: model)
    execution = SkillExecution({**workflow, 'task_id': str(task.id)}, message, AsyncMock())
    shot_schema, batch_schema = shot_contracts(workflow)
    if batch:
        await AgentOperation.create(task=task, key='remake:short-input', state='completed',
                                    result={'intervals': [{'sequence': 1}]})
    with pytest.raises(ValueError, match='未返回分镜'):
        await execution.generate('remake', {'output_kind': 'short_video_storyboard' if batch else 'shot',
                                            'segment': 1}, batch_schema if batch else shot_schema)
    await recover_failed_material(task)
    assert len(calls) == 1
    assert not await AgentOperation.filter(task=task, state='completed', key__startswith='model:remake:').exists()
    assert not await AgentOperation.filter(task=task, key__startswith='remake:recovered-shot:').exists()


def test_broken_inventory_keeps_named_assets_and_unmodified_model_reply():
    from services.remake.delivered_output import delivered_assets
    raw = '{"characters":[{"name":"男子","description":"坐在红椅上"},{"name":"海鸥","description":"灰翅","visual_fields":"物种"}],"scenes":"name"}'
    assets = delivered_assets(raw, synthetic_snapshot(), 'zh', '9:16')
    assert [row['name'] for row in assets['characters']] == ['男子','海鸥']
    assert '灰翅' in assets['characters'][1]['description']
    assert assets['objects'] == assets['scenes'] == []


def test_incomplete_shot_rows_are_saved_individually_without_a_model_repair():
    from services.remake.delivered_output import delivered_batch
    spans = [{'sequence':i,'start_seconds':(i-1)*4,'end_seconds':i*4,'output_seconds':4} for i in (1,2,3)]
    result = delivered_batch({'shots':[{'sequence':1,'prompt':'第一镜原文'}, {'sequence':3,'description':'第三镜原文'}]},spans)
    assert list(result) == [1,3]
    assert result[1]['source_prompt_text'] == '第一镜原文'
    assert '第三镜原文' in result[3]['source_prompt_text']


@pytest.mark.asyncio
@pytest.mark.parametrize('json_mode', [True, False])
async def test_model_reply_is_saved_once_without_a_repair_turn(monkeypatch, json_mode):
    from unittest.mock import AsyncMock
    from pydantic_ai.models.function import FunctionModel, DeltaToolCall
    from schemas.agent_workflow import RemakeTimedAssets
    from models.config import AiModelConfig
    from models.ai_task import AiTask
    from models.agent_operation import AgentOperation
    from services.creation_agent.skill_execution import SkillExecution, prepare_workflow
    from services.creation_agent.production import conversation_for_task
    from test.test_services.test_skill_workflow import enabled_project

    novel, _, _ = await enabled_project()
    workflow = await prepare_workflow({'novel_id':novel.id,'prompt_language':'zh'})
    await AiModelConfig.filter(id=workflow['assistant_model_config_id']).update(supports_json_output=json_mode)
    task = await AiTask.create(task_type=6,status=2,request_params=workflow)
    msg = await conversation_for_task(task)
    calls = []
    async def respond(messages, info):
        calls.append(info)
        raw = '{"characters":[{"name":"海鸥","description":"展开翅膀","visual_fields":"物种"}],"scenes":"name"}'
        if json_mode:
            yield raw
        else:
            yield {0:DeltaToolCall(name=info.output_tools[0].name,json_args=raw,tool_call_id='inventory')}
    model = FunctionModel(stream_function=respond)
    model.client = AsyncMock()
    monkeypatch.setattr('services.creation_agent.handler.configured_model',lambda *a,**kw:model)
    execution = SkillExecution({**workflow,'remake_context_version':5,'remake_action_memory':'timeline',
                                'task_id':str(task.id)},msg,AsyncMock())
    result = await execution.generate('remake',{'output_kind':'global_key_assets','segment':1},RemakeTimedAssets)
    assert [v['name'] for v in result['characters']] == ['海鸥'] and len(calls)==1
    assert (await AgentOperation.get(task=task,key='model:remake:RemakeTimedAssets:1')).result == result

def test_plain_text_reaches_the_saved_prompt_even_without_structured_fields():
    from services.remake.delivered_output import delivered_shot
    from services.remake.handoff import finalize_generation_shots
    from services.remake.storyboards import prepare_remake_prompt
    prompt = '海滩上，女人举着甜筒。'
    shot = delivered_shot(prompt)
    material, = finalize_generation_shots([{**shot, 'shot_index':1, 'source_interval':{
        'start_seconds':0, 'end_seconds':4.2, 'output_seconds':4}}], 'zh')
    result = prepare_remake_prompt(material, [], synthetic_snapshot(), 'zh')
    assert result['prompt'] == prompt and result['duration_seconds'] == 4


def test_optional_reference_design_survives_structured_and_free_text_shots():
    from schemas.remake_motion import shot_contracts
    from services.remake.delivered_output import delivered_batch, raw_shot
    from test.test_services.test_remake_short_storyboard import sample

    old, _ = shot_contracts({'remake_action_memory':'timeline'})
    new, _ = shot_contracts({'remake_action_memory':'timeline','remake_visible_references':True})
    assert 'VisibleReference' not in old.model_json_schema()['$defs']
    assert 'visual_description' in new.model_json_schema()['$defs']['VisibleReference']['properties']
    wire = sample(1)
    ref = {'asset_type':'scene','asset_id':'local','asset_name':'阁楼','visual_description':'木梁和斜顶。'}
    row = wire['shots'][0]
    row.update(actions=[{'start':0,'end':4,'text':'阳光照在木梁上。'}],
               sound_design={'ambience':'风声'},asset_refs=[ref])
    span = {'sequence':1,'start_seconds':0,'end_seconds':4,'output_seconds':4}
    assert delivered_batch(wire,[span])[1]['asset_refs'] == [ref]
    assert raw_shot({'prompt':'阳光照进阁楼。', 'asset_refs':[ref]})['asset_refs'] == [ref]


def test_truncated_inventory_does_not_discard_a_closed_cast_array():
    from services.remake.delivered_output import delivered_assets
    raw = '{"characters":[{"name":"旅客","label":"人物","description":"短发","appearances":[{"start_seconds":2,"end_seconds":3}]}],"scenes":[{"name":"未写完'
    assets = delivered_assets(raw, synthetic_snapshot(), 'zh', '9:16')
    assert [v['name'] for v in assets['characters']] == ['旅客']
    assert assets['characters'][0]['appearances'] == [{'start_seconds':2,'end_seconds':3}]
    assert not assets['scenes'] and not assets['objects']


def test_sound_cue_text_keeps_structured_shot_in_editor():
    from schemas.remake_visible_refs import RemakeShot
    from services.remake.delivered_output import delivered_shot
    from services.remake.handoff import finalize_generation_shots
    from services.remake.storyboards import prepare_remake_prompt
    from test.remake_fixtures import remake_shot, synthetic_snapshot

    raw = {key: value for key, value in remake_shot(refs=[]).items() if key in RemakeShot.model_fields}
    raw.update(actions=[{'start': 0, 'end': 2, 'text': '阳光照进空地。'}],
               sound_design={'ambience': '风声', 'cues': [{'start': 1, 'end': 2, 'text': '树叶沙沙响'}]})
    shot = delivered_shot(raw)
    assert 'source_prompt_text' not in shot
    span = {'start_seconds': 0, 'end_seconds': 4.2, 'output_seconds': 4}
    row, = finalize_generation_shots([{**shot, 'source_interval': span, 'shot_index': 1}], 'zh')
    prompt = prepare_remake_prompt(row, [], synthetic_snapshot(), 'zh')['prompt']
    assert '树叶沙沙响' in prompt and '阳光照进空地' in prompt
