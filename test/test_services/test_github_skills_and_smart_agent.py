"""Regression tests for Chinese skills, GitHub import, step-scoped agent, and media receipts."""

import io
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4
import zipfile

from fastapi import FastAPI
import httpx
import pytest

from api.user_skill import router as skill_router
from auth.deps import AuthContext, get_auth_context
from models.agent_operation import AgentOperation
from models.ai_task import AiTask
from models.asset import Asset
from models.chapter import Chapter
from models.config import AiModelConfig
from models.creation_agent import PromptChange
from models.novel import Novel
from schemas.creation_agent import AgentTarget
from prompts.skill_packages import builtin_package
from prompts.text_tasks import VIDEO_BUILTIN_PRESETS, builtin_methods
from services import user_skills
from services.creation_agent.changes import CreationChanges
from services.creation_agent.deep_execution import resolve_active_step_skill
from services.creation_agent.image_edit_tools import modify_image
from services.creation_agent.receipts import production_receipts_for
from services.creation_agent.scene_prompt_run import is_scene_prompt_run
from services.creation_agent.skill_execution import SkillExecution, current_execution, prepare_workflow
from services.github_skills import download_github_skill, parse_github_skill_locator
from test.test_services.test_creation_agent_sessions import session_fixture
from utils.enums import AiTaskTypeEnum


def _github_zip(files: dict[str, str], top_folder: str = 'repo-main') -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as archive:
        for rel_path, content in files.items():
            archive.writestr(f'{top_folder}/{rel_path}', content.encode('utf-8'))
    return buf.getvalue()


def test_official_video_and_audio_optimizer_skills_remain_unmodified_upstream_packages():
    from prompts.deep_agent import instructions as deep_agent_instructions
    from prompts.skill_pack import ROOT, read_skill
    from prompts.text_tasks import render_text_task
    from prompts.video_optimizer import (
        fuse_storyboard_method_with_optimizer,
        normalize_fused_model_prompt,
        render_optimizer_instructions,
        strip_skill_self_update_notice,
    )

    for task in ('story', 'screenplay', 'assets', 'storyboard', 'image', 'video'):
        pkg = builtin_package(task)
        assert pkg.by_path['SKILL.md']['content'].startswith('---')
        pkg.linked_paths()
        items = builtin_methods(task, include_files=False)
        assert len(items) >= 1

    assert len(VIDEO_BUILTIN_PRESETS) == 6
    for preset in VIDEO_BUILTIN_PRESETS:
        pkg = builtin_package('video', folder_override=preset['package_folder'])
        pkg.linked_paths()

    # Official MiniMax H3 skill must stay untouched in English so H3 prompts render in English
    h3_pkg = builtin_package('video', folder_override='video-optimizers/h3-prompt-writing')
    assert set(h3_pkg.by_path) == {'SKILL.md', 'references/base-en.txt', 'references/ref-en.txt'}
    h3_skill = h3_pkg.by_path['SKILL.md']['content']
    h3_text = '\n'.join(f['content'] for f in h3_pkg.files if f['encoding'] == 'utf-8')
    assert '# H3 Prompt Writing' in h3_skill
    assert 'Write rewrite sections in English; preserve dialogue, lyrics, and visible scene text in their original language.' in h3_skill
    assert '当前任务语言' not in h3_text
    assert len(h3_pkg.by_path['references/base-en.txt']['content'].splitlines()) > 200
    assert len(h3_pkg.by_path['references/ref-en.txt']['content'].splitlines()) > 300

    # Official Wan 3.0, Seedance 2.0 / 2.5, and SeedAudio skills remain unmodified upstream packages
    wan_pkg = builtin_package('video', folder_override='video-optimizers/wan3-pe')
    assert '# Wan 3.0 Prompt Optimization' in wan_pkg.by_path['SKILL.md']['content']
    assert '[Core Task]' in wan_pkg.by_path['SKILL.md']['content']
    sd2_pkg = builtin_package('video', folder_override='video-optimizers/sd2-pe')
    assert '# Seedance 2.0 Prompt Optimizer\n' in sd2_pkg.by_path['SKILL.md']['content']
    sd25_pkg = builtin_package('video', folder_override='video-optimizers/sd25-pe')
    assert '# Seedance 2.5 Prompt Optimizer\n' in sd25_pkg.by_path['SKILL.md']['content']
    seed_audio_md = (ROOT / 'audio-optimizers/seed-audio-1-5-pe/SKILL.md').read_text(encoding='utf-8')
    assert '# SeedAudio 提示词优化 skill\n' in seed_audio_md

    # Host language & contract rules must honor official optimizer language requirements even when language='zh'
    assert '专项稿用英文描述画面和声音，台词、歌词和可见文字保留原语言' in read_skill('model_optimization')
    opt_instr = render_optimizer_instructions(
        'h3-prompt-writing',
        {f['path']: f['content'] for f in h3_pkg.files if f['encoding'] == 'utf-8'},
    )
    assert 'Follow the output language rules specified by the official reference package itself' in opt_instr
    assert 'Write rewrite sections in English' in opt_instr
    assert '遵循当前任务语言' not in opt_instr

    fused = fuse_storyboard_method_with_optimizer(
        {'instructions': '分镜规范', 'references': []},
        {'mode': 'optimize', 'model_type': 'minimax_h3', 'skill': 'h3-prompt-writing', 'files': {'SKILL.md': h3_skill}},
    )
    assert '即使项目 `language=zh`，`model_prompt` 描述正文也必须按官方技能使用英文撰写' in fused['instructions']

    sys_zh, _ = render_text_task(language='zh', skill=fused, context={'input': {}})
    assert '除 creative_method 明确规定了特定输出语种' in sys_zh
    assert 'h3-prompt-writing' in deep_agent_instructions('zh', {})

    # Unmodified official self-update notices are stripped cleanly by host post-processing
    noisy = '本次未能自动升级 sd25-pe，将按当前本地版本继续。\n\nintegrated_multimodal_description:\n[Shot 1] @{苏玄} stands.'
    assert strip_skill_self_update_notice(noisy) == 'integrated_multimodal_description:\n[Shot 1] @{苏玄} stands.'
    assert normalize_fused_model_prompt(noisy, '@{苏玄}站立') == 'integrated_multimodal_description:\n[Shot 1] @{苏玄} stands.'


@pytest.mark.asyncio
async def test_github_skill_import_supports_monorepo_subpaths_and_blocks_ssrf():
    with pytest.raises(ValueError, match='仅支持从 https://github.com'):
        parse_github_skill_locator('http://127.0.0.1:9000/internal/secret')
    with pytest.raises(ValueError, match='仅支持从 https://github.com'):
        parse_github_skill_locator('https://evil.example.com/owner/repo')
    with pytest.raises(ValueError, match='上级目录'):
        parse_github_skill_locator('https://github.com/owner/repo/tree/main/skills/../../etc')

    monorepo_archive = _github_zip({
        'README.md': '# Skills Monorepo',
        'skills/noir-storyboard/SKILL.md': (
            '---\n'
            'name: Noir_Storyboard Pro\n'
            '---\n\n'
            '# 黑色电影分镜技法\n\n'
            '强化明暗对比、百叶窗投影与悬疑留白。参考 [镜头词典](references/lexicon.md) 与 [仓库说明](../../README.md)。\n'
        ),
        'skills/noir-storyboard/references/lexicon.md': '低调布光、荷兰角与慢推近景。',
        'skills/other-skill/SKILL.md': '---\nname: other\ndescription: 另一个技能\n---\n内容',
    }, top_folder='skills-monorepo-main')

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == 'codeload.github.com'
        return httpx.Response(200, content=monorepo_archive)

    draft = await download_github_skill(
        'https://github.com/ddcat-demo/skills-monorepo/tree/main/skills/noir-storyboard',
        transport=httpx.MockTransport(handler),
    )
    assert draft['name'] == 'Noir_Storyboard Pro'
    assert draft['slug'] == 'noir-storyboard-pro'
    assert '强化明暗对比' in draft['description']
    assert {f['path'] for f in draft['files']} == {'SKILL.md', 'references/lexicon.md'}

    app = FastAPI()
    app.include_router(skill_router, prefix='/skills')
    ctx = AuthContext(user=SimpleNamespace(id=77), is_super_admin=True)
    app.dependency_overrides[get_auth_context] = lambda: ctx

    # Test API endpoint with mocked download_github_skill
    import services.github_skills as gh_mod
    original_dl = gh_mod.download_github_skill
    gh_mod.download_github_skill = lambda url: download_github_skill(url, transport=httpx.MockTransport(handler))
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
            resp = await client.post('/skills/import-github', json={
                'task': 'storyboard',
                'url': 'https://github.com/ddcat-demo/skills-monorepo/tree/main/skills/noir-storyboard',
                'save': True,
                'set_as_default': True,
            })
            assert resp.status_code == 200, resp.text
            saved = resp.json()['data']
            assert saved['name'] == 'Noir_Storyboard Pro'
            assert saved['set_as_default'] is True
            listing = (await client.get('/skills?task=storyboard')).json()['data']
            assert listing['default_skill_id'] == saved['id']
    finally:
        gh_mod.download_github_skill = original_dl


@pytest.mark.asyncio
async def test_step_scoped_skill_injection_image_edit_tool_and_media_receipts(monkeypatch):
    _, request, _ = await session_fixture(runtime='deepagents')

    # 1. Tool-requiring intents on selected scenes must NOT be hijacked by tool-less scene_prompt_run
    assert is_scene_prompt_run(request)
    assert not is_scene_prompt_run(request.model_copy(update={'message': '修改这张分镜图片，加上火把'}))
    assert not is_scene_prompt_run(request.model_copy(update={'message': '把这个镜头拆成两个分镜'}))

    # 2. When user does NOT specify skill_id, NO active_step_skill is force-injected;
    #    instead all builtin + custom skills are mounted in /skills/ for Codex-style keyword auto-triggering.
    from services.creation_agent.deep_execution import runtime_extra_skill_files, skill_files
    from utils.skill_package import entry_metadata

    custom = await user_skills.save_skill(42, __import__('schemas.user_skill', fromlist=['UserSkillInput']).UserSkillInput(
        task='storyboard',
        name='港风快切分镜',
        description='港风警匪片节奏',
        instructions='按港风警匪片快切节奏设计每个镜头。',
    ))
    await user_skills.set_default(42, 'storyboard', custom['id'])

    no_forced_summary, no_forced_mount = await resolve_active_step_skill(42, 'storyboard', request)
    assert no_forced_summary is None
    assert no_forced_mount == {}

    def _file_text(file_data: dict) -> str:
        c = file_data['content']
        return '\n'.join(c) if isinstance(c, list) else c

    base_tree = skill_files()
    extra_tree = await runtime_extra_skill_files(42, reserved_paths=set(base_tree))
    full_tree = {**base_tree, **extra_tree}
    for expected_slug in (
        'novelvids-story',
        'novelvids-screenplay',
        'novelvids-assets',
        'novelvids-storyboard',
        'novelvids-storyboard-v15',
        'novelvids-image',
        'novelvids-video',
        'sd25-pe',
        'sd2-pe',
        'h3-prompt-writing',
        'wan3-pe',
        'happywan-pe',
    ):
        skill_path = f'/skills/{expected_slug}/SKILL.md'
        assert skill_path in full_tree
        meta, _ = entry_metadata(_file_text(full_tree[skill_path]))
        assert meta['name'] == expected_slug

    # Custom skill is mounted both at /user_skills/skill-{id}/SKILL.md and inside /skills/<matching-slug>/SKILL.md
    assert f"/user_skills/skill-{custom['id']}/SKILL.md" in full_tree
    custom_skill_paths = [
        p for p in full_tree
        if p.startswith('/skills/') and p.endswith('/SKILL.md') and '港风警匪片快切节奏' in _file_text(full_tree[p])
    ]
    assert len(custom_skill_paths) == 1
    custom_slug = custom_skill_paths[0].split('/')[2]
    custom_meta, _ = entry_metadata(_file_text(full_tree[custom_skill_paths[0]]))
    assert custom_meta['name'] == custom_slug

    # When user EXPLICITLY selects skill_id in the assistant, it IS injected for that turn
    explicit_req = request.model_copy(update={'skill_id': custom['id'], 'skill_task': 'storyboard'})
    active_summary, mounted = await resolve_active_step_skill(42, 'storyboard', explicit_req)
    assert active_summary is not None
    assert active_summary['id'] == custom['id']
    assert active_summary['explicitly_selected'] is True
    assert active_summary['name'] == '港风快切分镜'
    assert '港风警匪片快切节奏' in active_summary['instructions']
    assert '/pinned_skill/SKILL.md' in mounted

    # 3. Direct modify_image tool preserves existing main_image as input reference & produces rich input->output receipt
    novel = await Novel.get(id=(await Chapter.get(id=request.chapter_id)).novel_id)
    asset = await Asset.create(
        novel=novel,
        asset_type=1,
        canonical_name='岑鹤生',
        description='少年猎户',
        base_traits='旧提示词',
        main_image='/media/assets/cen_input.png',
        source_chapters=[1],
    )
    parent_task = await AiTask.create(
        task_type=AiTaskTypeEnum.creation_agent.value,
        status=2,
        request_params={'novel_id': novel.id, 'user_id': 42},
    )
    captured_ref: dict = {}

    async def fake_reference(asset_id, *, variant_id=None, reference_images=None, media_model_config_id=None, team_id=None, user_id=None):
        captured_ref.update(asset_id=asset_id, variant_id=variant_id, reference_images=reference_images)
        return await AiTask.create(
            task_type=AiTaskTypeEnum.reference_image.value,
            status=3,
            request_params={
                'asset_id': asset_id,
                'variant_id': variant_id,
                'reference_images': reference_images or [],
            },
            response_data={'images': ['/media/assets/cen_output.png']},
        )

    from controllers.asset import asset_controller
    from schemas.agent_workflow import ProductionIntent
    monkeypatch.setattr(asset_controller, 'reference', fake_reference)

    asset_request = request.model_copy(update={
        'request_id': uuid4(),
        'message': '把衣服改成玄色劲装，重新生成图片',
        'targets': [AgentTarget(kind='asset', id=asset.id)],
        'write_scope': 'selected',
        'production_intents': [
            ProductionIntent(operation='image', target_id=asset.id, request_id=uuid4()),
        ],
    })
    service = CreationChanges(
        novel_id=novel.id,
        task_id=str(parent_task.id),
        request=asset_request,
        max_batch_size=8,
        authorization_check=AsyncMock(),
    )
    exec_params = await prepare_workflow({'novel_id': novel.id, 'user_id': 42, 'task_id': str(parent_task.id)})
    execution = SkillExecution(exec_params, None, AsyncMock())
    token = current_execution.set(execution)
    try:
        tool_result = await modify_image(
            service,
            asset_request.targets[0],
            updated_prompt='16:9 横幅设定图\n\n角色设计\n\n**服装**：玄色暗纹劲装',
            use_current_image_as_reference=True,
            tool_call_id='call-img-1',
        )
    finally:
        current_execution.reset(token)

    assert tool_result['status'] == 'submitted'
    assert tool_result['used_input_image'] is True
    assert captured_ref['reference_images'] == ['/media/assets/cen_input.png']
    assert await PromptChange.filter(task_id=parent_task.id).count() == 1
    assert await AgentOperation.filter(task_id=parent_task.id, key__startswith='submit:image-edit:').count() == 1

    receipts_map = await production_receipts_for([parent_task])
    receipts = receipts_map[str(parent_task.id)]
    assert len(receipts) == 1
    media_receipt = receipts[0]
    assert media_receipt['target_kind'] == 'asset'
    assert media_receipt['target_id'] == asset.id
    assert media_receipt['target_label'] == '岑鹤生'
    assert media_receipt['input_images'] == ['/media/assets/cen_input.png']
    assert media_receipt['output_images'] == ['/media/assets/cen_output.png']
