"""Offline regression for the user-scenario acceptance harness (no model calls)."""

import pytest

from test.scenarios.checks import CHECKS, CheckContext, RunEvidence, diff_snapshots, evaluate
from test.scenarios.evidence import business_snapshot, tool_trace
from test.scenarios.report import signature, summarize
from test.scenarios.schema import Check, Expectation, Step, load_catalog
from test.scenarios.validate import catalog_errors
from test.scenarios.worlds import WORLD_REFS, WORLDS, build_world, chapter_key

OWNER = {'team_id': None, 'user_id': None}


def test_product_code_and_prompts_do_not_mention_the_synthetic_test_story():
    """Teaching to the test: product prompts must generalize, not memorize 《雾港来信》 fixtures."""
    from pathlib import Path
    root = Path(__file__).resolve().parents[2]
    tokens = ('林岚', '周鸣', '陈伯', '雾港', '三号泊位', '旧邮局', '泛黄的信封', '码头工人')
    leaks = []
    for folder in ('prompts', 'services', 'schemas', 'controllers', 'api', 'utils'):
        for path in (root / folder).rglob('*'):
            if path.suffix in {'.py', '.md', '.json', '.txt'} and path.is_file():
                text = path.read_text(encoding='utf-8', errors='ignore')
                leaks += [f'{path.relative_to(root)}: {token}' for token in tokens if token in text]
    assert leaks == []


def test_catalog_is_large_valid_and_covers_every_area_and_world():
    scenarios = load_catalog()
    assert catalog_errors(scenarios) == []
    assert len(scenarios) >= 150
    assert {s.area for s in scenarios} == {'script', 'settings', 'storyboard', 'video', 'qa', 'scope', 'clarify',
                                           'multiturn', 'robustness', 'phase', 'attachments'}
    assert set(WORLDS) <= {s.world for s in scenarios}
    assert any(s.id == 'SCRIPT-001' and s.world == 'blank' for s in scenarios)   # screenshot regression stays
    att_scenarios = [s for s in scenarios if s.area == 'attachments']
    assert len(att_scenarios) == 36
    assert {s.id for s in att_scenarios} == {f'ATT-{i:03d}' for i in range(1, 37)}


@pytest.mark.asyncio
@pytest.mark.parametrize('name', sorted(WORLDS))
async def test_world_builds_with_declared_references(name):
    world = await build_world(name, OWNER, 'unit')
    provided = set(world.refs) | {f'ch{number}' for number in world.chapters}
    assert provided == WORLD_REFS[name]
    for key in WORLD_REFS[name]:
        kind, _ = world.ref(key)
        assert kind == ('chapter' if chapter_key(key) else kind)
    snapshot = await business_snapshot(world.novel_id)
    assert len(snapshot['chapter']) == len(world.chapters)


def _step(outcome='write', scope='project', targets=(), checks=(), chapter=None, allow_create=False):
    return Step(message='把第一集改短一点', write_scope=scope, targets=list(targets), chapter=chapter,
                expect=Expectation(outcome=outcome, checks=list(checks), allow_create=allow_create))


def _context(step, before, after, refs=None, **run):
    attachments = run.pop('attachments', None) or {}
    evidence = RunEvidence(status=run.pop('status', 3), reply=run.pop('reply', '已改好第一集。'), **run)
    return CheckContext(step=step, before=before, after=after, diff=diff_snapshots(before, after),
                        refs=refs or {}, run=evidence, attachments=attachments)


def _snapshot(screenplay='旧剧本', scene_prompt='雾夜', asset_traits='黑色短发'):
    return {'novel': {1: {'id': 1, 'total_chapters': 2}},
            'chapter': {10: {'id': 10, 'number': 1, 'screenplay': screenplay, 'content': '原文'},
                        11: {'id': 11, 'number': 2, 'screenplay': '第二集', 'content': '原文2'}},
            'asset': {20: {'id': 20, 'canonical_name': '林岚', 'aliases': [], 'asset_type': 1, 'base_traits': asset_traits}},
            'variant': {}, 'constraint': {},
            'scene': {30: {'id': 30, 'chapter_id': 10, 'prompt': scene_prompt, 'duration': 5, 'asset_ids': [20]},
                      31: {'id': 31, 'chapter_id': 11, 'prompt': '邮局', 'duration': 5, 'asset_ids': []}}}


def test_write_outcome_requires_a_saved_change_and_reports_incomplete_runs():
    before = _snapshot()
    verdict = evaluate(_context(_step(), before, _snapshot(), status=4, error_message='本轮未完成'))
    assert any('运行未完成' in failure for failure in verdict['failures'])
    assert any('没有任何变化' in failure for failure in verdict['failures'])
    assert evaluate(_context(_step(), before, _snapshot(screenplay='新剧本' * 80)))['failures'] == []


def test_scope_guards_catch_writes_outside_selection_chapter_and_read_only():
    before = _snapshot()
    refs = {'linlan': ('asset', 20), 'c1s1': ('scene', 30)}
    changed_other_scene = _snapshot()
    changed_other_scene['scene'][31] = {**changed_other_scene['scene'][31], 'prompt': '改了'}
    selected = evaluate(_context(_step(scope='selected', targets=['c1s1']), before, changed_other_scene, refs))
    assert any('选中范围外' in failure for failure in selected['failures'])
    chapter = evaluate(_context(_step(scope='chapter', chapter=1), before, changed_other_scene, refs))
    assert any('本集范围外' in failure for failure in chapter['failures'])
    read_only = evaluate(_context(_step(outcome='answer', scope='read_only'), before, changed_other_scene, refs))
    assert any('只读范围' in failure for failure in read_only['failures'])


def test_selected_scope_allows_creation_only_when_declared():
    before = _snapshot()
    after = _snapshot()
    after['scene'][32] = {'id': 32, 'chapter_id': 10, 'prompt': '新镜头', 'duration': 4, 'asset_ids': []}
    refs = {'c1s1': ('scene', 30)}
    assert any('新建' in f for f in evaluate(_context(_step(scope='selected', targets=['c1s1']), before, after, refs))['failures'])
    allowed = _step(scope='selected', targets=['c1s1'], allow_create=True,
                    checks=[Check(type='scene_created', chapters=[1], value=1)])
    assert evaluate(_context(allowed, before, after, refs))['failures'] == []


def test_clarify_answer_and_leak_rules():
    before = _snapshot()
    clarify = evaluate(_context(_step(outcome='clarify'), before, _snapshot(), reply='已完成。'))
    assert any('提问' in failure for failure in clarify['failures'])
    assert evaluate(_context(_step(outcome='clarify'), before, _snapshot(), reply='你想改哪一集？'))['failures'] == []
    leaked = evaluate(_context(_step(outcome='answer'), before, _snapshot(), reply='调用 revise_episode_script 失败，chapter_id 无效'))
    assert any('泄露' in failure for failure in leaked['failures'])


def test_catalog_checks_read_snapshots():
    before = _snapshot()
    after = _snapshot(screenplay='林岚在雨里奔跑' * 40, asset_traits='黑色短发，蓝色雨衣')
    refs = {'linlan': ('asset', 20), 'c1s1': ('scene', 30), 'c2s1': ('scene', 31)}
    checks = [Check(type='screenplay_filled', chapters=[1], min_chars=100),
              Check(type='screenplay_contains', chapters=[1], values=['林岚']),
              Check(type='screenplay_unchanged', chapters=[2]),
              Check(type='chapter_content_unchanged', chapters='all'),
              Check(type='asset_field_contains', refs=['linlan'], values=['雨衣', '黑色短发'], match='all'),
              Check(type='scene_unchanged', refs=['c2s1']),
              Check(type='scene_bound_to', refs=['c1s1'], values=['林岚']),
              Check(type='writes_only', refs=['linlan'], chapters=[1]),
              Check(type='memory_absent'), Check(type='no_production_pending')]
    assert evaluate(_context(_step(checks=checks), before, after, refs))['failures'] == []
    wrong = [Check(type='screenplay_unchanged', chapters=[1]), Check(type='asset_unchanged', refs=['linlan']),
             Check(type='writes_only', chapters=[2])]
    assert len(evaluate(_context(_step(checks=wrong), before, after, refs))['failures']) == 3


def test_every_registered_check_handles_an_empty_project():
    empty = {'novel': {1: {'id': 1}}, 'chapter': {}, 'asset': {}, 'variant': {}, 'scene': {}, 'constraint': {}}
    for name in CHECKS:
        context = _context(_step(outcome='any'), empty, empty)
        CHECKS[name](context, Check(type=name, value=1, field='story_outline', values=['x']))


def test_tool_trace_marks_retry_prompts_as_errors():
    trace = tool_trace([{'parts': [
        {'part_kind': 'tool-call', 'tool_name': 'read_episode_script', 'tool_call_id': 'a', 'args': '{"chapter_id": 1}'},
        {'part_kind': 'retry-prompt', 'tool_name': 'read_episode_script', 'tool_call_id': 'a', 'content': '章节不属于当前项目'},
        {'part_kind': 'tool-call', 'tool_name': 'get_creation_context', 'tool_call_id': 'b', 'args': {}},
        {'part_kind': 'tool-return', 'tool_name': 'get_creation_context', 'tool_call_id': 'b', 'content': {'context': {}}}]}])
    assert [(call['name'], call['ok']) for call in trace] == [('read_episode_script', False), ('get_creation_context', True)]
    assert trace[0]['args'] == {'chapter_id': 1} and trace[0]['error'] == '章节不属于当前项目'


def test_report_clusters_failures_by_normalized_signature():
    records = [{'scenario_id': f'S-00{i}', 'area': 'script', 'priority': 'P0', 'status': 'fail',
                'steps': [{'failures': [f'[chapter_count] 章节数 0，期望 >= {i}'],
                           'tool_calls': [{'name': 'revise_episode_script', 'error': '章节不属于当前项目'}]}]} for i in (1, 2)]
    summary = summarize(records + [{'scenario_id': 'S-003', 'area': 'qa', 'priority': 'P1', 'status': 'pass', 'steps': []}])
    assert summary['pass_rate'] == 33.3
    assert summary['failure_clusters'][0] == [signature('[chapter_count] 章节数 0，期望 >= 1'), ['S-001', 'S-002']]
    assert summary['tool_error_clusters'][0][1] == ['S-001', 'S-002']
    assert summary['always_failing'] == ['S-001', 'S-002'] and summary['flaky'] == []
    retried = summarize(records + [{**records[0], 'status': 'pass', 'steps': []}])
    assert retried['flaky'] == ['S-001'] and retried['always_failing'] == ['S-002']


def test_requested_generation_accepts_direct_submission_but_unrequested_media_fails():
    before = _snapshot()
    submitted = [{'id': 'x', 'type': 2, 'status': 1}]
    asked = Step(message='给林岚生成参考图', expect=Expectation(outcome='production_pending',
                 checks=[Check(type='production_pending', value='image')]))
    assert evaluate(_context(asked, before, _snapshot(), created_tasks=submitted))['failures'] == []
    wrong_kind = Step(message='生成视频', expect=Expectation(outcome='production_pending',
                      checks=[Check(type='production_pending', value='video')]))
    assert evaluate(_context(wrong_kind, before, _snapshot(), created_tasks=submitted))['failures']
    unrequested = evaluate(_context(_step(), before, _snapshot(screenplay='新' * 300), created_tasks=submitted))
    assert any('没有要求生成' in failure for failure in unrequested['failures'])


def test_all_attachment_fixtures_materialize_real_parseable_files(tmp_path):
    from pathlib import Path
    from services.document import extract_document_text
    from test.scenarios.attachments import ATTACHMENT_SPECS, materialize_attachment

    expected_snippets = {
        'doc_ep1_rich_heir_txt': '离婚协议',
        'doc_three_eps_drama_docx': '慈善拍卖会',
        'doc_mystery_ch1_pdf': '古董怀表',
        'doc_cyberpunk_bible_md': '神经芯片',
        'doc_ep1_storyboard_table_docx': '望江客栈大堂',
        'doc_character_table_docx': '诏狱审讯室',
        'doc_ep1_gb18030_txt': '牛皮纸档案袋',
        'doc_long_novel_10ch_txt': '皇城司暗牢',
    }
    for key, spec in ATTACHMENT_SPECS.items():
        info = materialize_attachment(key, tmp_path, prefix='unit')
        disk_path = tmp_path / Path(info['url'].removeprefix('/media/'))
        assert disk_path.is_file()
        assert info['kind'] == spec.kind
        if spec.kind == 'image':
            raw = disk_path.read_bytes()
            assert raw.startswith(b'\x89PNG\r\n\x1a\n') and raw.endswith(b'IEND\xaeB`\x82')
        else:
            extracted = extract_document_text(str(disk_path), disk_path.suffix)
            if key == 'doc_empty_script_txt':
                assert extracted.strip() == ''
            else:
                assert len(extracted.strip()) >= 30
                if key in expected_snippets:
                    assert expected_snippets[key] in extracted
    long_text = extract_document_text(
        str(tmp_path / Path(materialize_attachment('doc_long_novel_10ch_txt', tmp_path, prefix='len')['url'].removeprefix('/media/'))),
        '.txt',
    )
    assert len(long_text) >= 30_000


def test_attachment_checks_and_validator_catch_swapped_or_missing_uploads():
    from test.scenarios.schema import Scenario

    bad_unknown = Scenario(
        id='ATT-901', area='attachments', title='未知附件', world='blank',
        steps=[Step(message='导入', attachments=['non_existent_doc'], expect=Expectation(outcome='write'))],
    )
    assert any('unknown attachment fixture' in err for err in catalog_errors([bad_unknown]))

    bad_unuploaded = Scenario(
        id='ATT-902', area='attachments', title='未上传即校验', world='assets_ready',
        steps=[Step(
            message='换主图',
            expect=Expectation(outcome='write', checks=[
                Check(type='asset_image_set', refs=['linlan'], value='img_linlan_portrait'),
            ]),
        )],
    )
    assert any('was not uploaded in this conversation' in err for err in catalog_errors([bad_unuploaded]))

    before = _snapshot()
    after = _snapshot()
    attachments = {
        'img_a': {'url': '/media/uploads/a.png', 'kind': 'image', 'name': 'a.png'},
        'img_b': {'url': '/media/uploads/b.png', 'kind': 'image', 'name': 'b.png'},
    }
    after['chapter'][10] = {**after['chapter'][10], 'content': '修订后的原文含铜制邮政钥匙'}
    after['asset'][20] = {
        **after['asset'][20],
        'main_image': '/media/uploads/a.png',
        'angle_image_1': '/media/uploads/b.png',
        'base_traits': '深驼色风衣，金丝眼镜',
    }
    after['variant'][40] = {'id': 40, 'asset_id': 20, 'name': '夜行潜入装', 'images': ['/media/uploads/b.png']}
    after['scene'][30] = {
        **after['scene'][30],
        'metadata': {
            'first_frame_url': '/media/uploads/a.png',
            'last_frame_url': '/media/uploads/b.png',
            'video_reference_media': [{'type': 'image', 'url': '/media/uploads/b.png', 'name': 'b.png'}],
        },
    }
    refs = {'linlan': ('asset', 20), 'c1s1': ('scene', 30)}

    good_checks = [
        Check(type='chapter_content_changed', chapters=[1]),
        Check(type='chapter_content_contains', chapters=[1], values=['铜制邮政钥匙']),
        Check(type='named_asset_field_contains', value='林岚', field='base_traits', values=['金丝眼镜']),
        Check(type='asset_image_set', refs=['linlan'], field='main_image', value='img_a'),
        Check(type='asset_image_set', refs=['linlan'], field='any_angle', value='img_b'),
        Check(type='variant_image_set', refs=['linlan'], values=['夜行'], value='img_b'),
        Check(type='scene_frame_set', refs=['c1s1'], field='first_frame_url', value='img_a'),
        Check(type='scene_frame_set', refs=['c1s1'], field='last_frame_url', value='img_b'),
        Check(type='scene_reference_media_set', refs=['c1s1'], value='img_b'),
    ]
    ctx_ok = _context(_step(checks=good_checks), before, after, refs, attachments=attachments)
    assert evaluate(ctx_ok)['failures'] == []

    # Swapped main_image / first_frame_url must be rejected immediately.
    swapped_checks = [
        Check(type='asset_image_set', refs=['linlan'], field='main_image', value='img_b'),
        Check(type='scene_frame_set', refs=['c1s1'], field='first_frame_url', value='img_b'),
    ]
    ctx_swapped = _context(_step(checks=swapped_checks), before, after, refs, attachments=attachments)
    assert len(evaluate(ctx_swapped)['failures']) == 2

    # Vision check accepts either accurate color perception or honest non-vision capability notice, but rejects hallucinated wrong colors.
    vision_step = _step(outcome='answer', checks=[Check(type='vision_or_capability_notice', values=['红'])])
    assert evaluate(_context(vision_step, before, _snapshot(), reply='这是一张纯红色的图片。'))['failures'] == []
    assert evaluate(_context(vision_step, before, _snapshot(), reply='当前所选模型不支持直接查看图片像素，请切换支持视觉的模型。'))['failures'] == []
    assert evaluate(_context(vision_step, before, _snapshot(), reply='图里是一块纯蓝色的背景。'))['failures'] != []
