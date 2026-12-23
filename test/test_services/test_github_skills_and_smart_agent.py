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


def test_all_six_step_skills_and_video_optimizers_are_chinese_and_free_of_npx_commands():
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
        for file in pkg.files:
            if file['encoding'] == 'utf-8':
                assert 'npx --yes skills@latest' not in file['content']

    h3_pkg = builtin_package('video', folder_override='video-optimizers/h3-prompt-writing')
    h3_text = '\n'.join(f['content'] for f in h3_pkg.files if f['encoding'] == 'utf-8')
    assert '英文自然散文' not in h3_text
    assert '始终使用英文' not in h3_text
    assert '当前任务语言' in h3_text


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

    # 2. Downloaded custom skill for current step is automatically resolved & mounted
    custom = await user_skills.save_skill(42, user_skills.package_from_input(SimpleNamespace(
        files=None,
        task='storyboard',
        instructions='按港风警匪片快切节奏设计每个镜头。',
        references=[SimpleNamespace(model_dump=lambda: {'name': '港风运镜', 'content': '手持变焦与霓虹反光'})],
        description='港风快切分镜',
    )) if False else __import__('schemas.user_skill', fromlist=['UserSkillInput']).UserSkillInput(
        task='storyboard',
        name='港风快切分镜',
        description='港风警匪片节奏',
        instructions='按港风警匪片快切节奏设计每个镜头。',
    ))
    await user_skills.set_default(42, 'storyboard', custom['id'])
    active_summary, mounted = await resolve_active_step_skill(42, 'storyboard', request)
    assert active_summary is not None
    assert active_summary['id'] == custom['id']
    assert active_summary['name'] == '港风快切分镜'
    assert '港风警匪片快切节奏' in active_summary['instructions']
    assert '/skills/active-step-skill/SKILL.md' in mounted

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
    monkeypatch.setattr(asset_controller, 'reference', fake_reference)

    asset_request = request.model_copy(update={
        'request_id': uuid4(),
        'message': '把衣服改成玄色劲装，重新生成图片',
        'targets': [AgentTarget(kind='asset', id=asset.id)],
        'write_scope': 'selected',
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
