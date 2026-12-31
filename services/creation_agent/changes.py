"""Atomic creative change sets, scoped discovery and conflict-aware undo."""

from utils.messages import localized_message

from collections.abc import Awaitable, Callable
from copy import deepcopy
from datetime import datetime, timezone
import re

from tortoise.exceptions import IntegrityError

from models.ai_task import AiTask
from models.asset import Asset
from models.asset_variant import AssetVariant
from models.chapter import Chapter
from models.creation_agent import AgentMessage, PromptChange
from models.novel import Novel
from models.scene import Scene
from schemas.creation_agent import AgentConfiguration, AgentRunRequest, AgentTarget, PromptStatusRequest
from schemas.creation_objects import CreationChangeSet
from services.creation_agent.catalog import CreationCatalog
from services.creation_agent.memory import creation_memory
from services.creation_agent.object_state import creation_version, media_undo_state, object_label, object_state, object_version, write_fields
from services.creation_agent.scope import CreationWriteScope
from services.creation_agent.prompt_standards import CreationPromptStandards
from services.creation_agent.tools import PromptEditConflict, PromptEditService, _digest
from services.creation_objects import CreationObjects, project_write
from utils.enums import TaskStatusEnum


class CreationChanges:
    def __init__(self, *, novel_id: int, task_id, request: AgentRunRequest, max_batch_size: int,
                 authorization_check: Callable[[], Awaitable[None]] | None = None,
                 max_context_characters: int | None = 32000):
        self.novel_id = novel_id
        self.task_id = task_id
        self.request = request.model_copy(deep=True)
        self.max_batch_size = max_batch_size
        self.authorization_check = authorization_check
        self.chapter_character_budget = max(500, max_context_characters // 3) if max_context_characters is not None else AgentConfiguration().context_page_characters
        self.scope = CreationWriteScope(novel_id, request)
        self.objects = CreationObjects(novel_id)
        self.prompt_standards = CreationPromptStandards(novel_id)
        self.catalog = CreationCatalog(novel_id, request.chapter_id)
        self.observed: dict[tuple[str, int], str] = {}
        self.rules: dict[tuple[str, int], list[dict]] = {}
        self.creation_rules: dict[int, list[dict]] = {}
        self.read_snapshots: dict = {}
        self.observed_dependencies: dict[tuple[str, int], str] = {}
        self.partial_prompts: set[tuple[str, int]] = set()
        self.turn_refs: dict[str, tuple[str, int]] = {}
        self.attachment_store = None

    async def authorize(self):
        if self.authorization_check:
            await self.authorization_check()

    @staticmethod
    def _extract_episode_title(text: str, number: int) -> str:
        for raw_line in (text or '').splitlines():
            line = raw_line.strip().lstrip('#').strip()
            if not line:
                continue
            match = re.match(r'^第\s*[0-9一二三四五六七八九十百千万]+\s*[集章回]\s*[：:·\s\u3000-]*(.+)$', line)
            if match and match.group(1).strip():
                return match.group(1).strip()[:80]
            break
        return localized_message('第 {p0} 集', p0=number)

    async def _resolve_episode(self, chapter_id: int | None, episode_number: int | None = None) -> Chapter:
        if chapter_id is not None:
            chapter = await Chapter.get_or_none(id=chapter_id, novel_id=self.novel_id)
            if chapter is not None:
                return chapter
            rows = await Chapter.filter(novel_id=self.novel_id).order_by('number', 'id').values('id', 'number', 'name')
            if not rows:
                raise ValueError(localized_message('章节不属于当前项目（当前项目尚无任何分集，请直接调用 create_episode 新建第 1 集并写入剧本）'))
            hint = '、'.join(f"第{r['number']}集({r['name']}, id={r['id']})" for r in rows[:12])
            raise ValueError(f"章节不属于当前项目（当前可用分集：{hint}；也可传 episode_number 按集号指定）")
        if episode_number is not None:
            chapter = await Chapter.get_or_none(novel_id=self.novel_id, number=episode_number)
            if chapter is None:
                raise ValueError(localized_message('当前项目不存在第 {p0} 集；如需新建请调用 create_episode', p0=episode_number))
            return chapter
        if self.request.chapter_id is not None:
            return await self.objects.chapter(self.request.chapter_id)
        raise ValueError(localized_message('请指定要操作的分集，或调用 create_episode 新建分集'))

    async def read_episode_script(self, chapter_id: int | None = None, page: int = 1, *, episode_number: int | None = None):
        from services.creation_agent.object_state import object_version
        await self.authorize()
        if chapter_id is None and episode_number is None and self.request.chapter_id is None:
            rows = await Chapter.filter(novel_id=self.novel_id).order_by('number', 'id').values(
                'id', 'number', 'name', 'content', 'screenplay'
            )
            return {
                'chapter': None,
                'episode_count': len(rows),
                'episodes': [
                    {
                        'chapter_id': row['id'],
                        'number': row['number'],
                        'name': row['name'],
                        'has_source_text': bool((row.get('content') or '').strip()),
                        'has_screenplay': bool((row.get('screenplay') or '').strip()),
                    }
                    for row in rows
                ],
            }
        chapter = await self._resolve_episode(chapter_id, episode_number)
        size = self.chapter_character_budget
        version = await object_version(chapter)
        self.observed[('chapter', chapter.id)] = version
        read = self.read_snapshots.setdefault(('chapter', chapter.id), {'version': version, 'pages': set()})
        if read['version'] != version:
            read.update(version=version, pages=set())
        read['pages'].add(page)
        return {'id': chapter.id, 'number': chapter.number, 'name': chapter.name, 'version': version,
            'content': chapter.production_text[(page - 1) * size:page * size], 'page': page, 'has_more': page * size < len(chapter.production_text)}

    async def create_episode(
        self,
        *,
        name: str | None = None,
        screenplay: str | None = None,
        content: str | None = None,
        source_text: str | None = None,
        number: int | None = None,
        tool_call_id: str,
    ):
        from controllers.chapter import chapter_controller
        from schemas.chapter import ChapterCreate

        if not tool_call_id or len(tool_call_id) > 200:
            raise ValueError(localized_message('工具调用标识无效'))
        if self.attachment_store is not None and self.attachment_store.current_turn_only_empty_documents:
            raise ValueError('上传的文档内容为空（0 个有效字符），已阻止用空文档新建或覆盖分集，请直接提醒用户检查上传文件')
        clean_source = source_text.strip() if (source_text and source_text.strip()) else ''
        clean_screenplay = (
            screenplay.strip()
            if (screenplay and screenplay.strip())
            else (content.strip() if (content and content.strip() and not clean_source) else None)
        )
        if clean_screenplay is None and not clean_source:
            raise ValueError(localized_message('新建分集请至少提供导演剧本 screenplay 或故事正文 source_text'))
        digest = _digest({
            'op': 'create_episode',
            'name': name,
            'screenplay': clean_screenplay,
            'source_text': clean_source,
            'number': number,
        })
        async with project_write(self.novel_id):
            await self.authorize()
            self.scope.can_manage_project()
            prior = await PromptChange.get_or_none(task_id=self.task_id, tool_call_id=tool_call_id, novel_id=self.novel_id)
            if prior:
                if prior.request_hash != digest:
                    raise ValueError('同一操作标识不能对应不同内容')
                return prior
            await self.require_running()
            if number is None:
                last = await Chapter.filter(novel_id=self.novel_id).order_by('-number').first()
                target_number = (last.number + 1) if last else 1
            else:
                if await Chapter.filter(novel_id=self.novel_id, number=number).exists():
                    raise ValueError(localized_message('第 {p0} 集已存在；修改已有分集剧本请调用 revise_episode_script', p0=number))
                target_number = number
            title_basis = clean_screenplay or clean_source
            resolved_title = (name or '').strip() or self._extract_episode_title(title_basis, target_number)
            chapter = await chapter_controller.create(
                ChapterCreate(
                    novel_id=self.novel_id,
                    number=target_number,
                    name=resolved_title,
                    content=clean_source,
                    screenplay=clean_screenplay,
                )
            )
            await chapter.refresh_from_db()
            after = await object_state(chapter)
            version = await object_version(chapter)
            c_version = await creation_version(chapter)
            change = await PromptChange.create(
                novel_id=self.novel_id,
                task_id=self.task_id,
                tool_call_id=tool_call_id,
                request_hash=digest,
                changes=[
                    {
                        'kind': 'chapter',
                        'operation': 'create',
                        'target_id': chapter.id,
                        'chapter_id': chapter.id,
                        'target_label': await object_label(chapter),
                        'before': {},
                        'after': after,
                        'after_version': version,
                        'recovery': {'creation_version': c_version},
                    }
                ],
            )
            self.observed[('chapter', chapter.id)] = version
            pages = max(1, (len(chapter.production_text) + self.chapter_character_budget - 1) // self.chapter_character_budget)
            self.read_snapshots[('chapter', chapter.id)] = {'version': version, 'pages': set(range(1, pages + 1))}
            await self.read_creation_context(chapter.id)
            if self.request.chapter_id is None:
                self.request.chapter_id = chapter.id
                self.scope.bind_created_chapter(chapter.id)
                self.catalog.chapter_id = chapter.id
            await self.refresh_observed_dependencies_after_own_write()
            return change

    async def revise_episode_script(
        self,
        chapter_id: int | None,
        content: str,
        name: str | None,
        tool_call_id: str,
        *,
        episode_number: int | None = None,
    ):
        from models.creation_agent import PromptChange
        from services.creation_agent.object_state import object_state, object_version, object_label
        from services.creation_objects import project_write
        from services.creation_agent.tools import _digest
        from controllers.chapter import chapter_controller
        from schemas.chapter import ChapterPatch

        if self.attachment_store is not None and self.attachment_store.current_turn_only_empty_documents:
            raise ValueError('上传的文档内容为空（0 个有效字符），已阻止覆盖或清空已有分集剧本，请直接提醒用户检查上传文件')

        # Zero-to-one self-healing: if the project has 0 episodes and the model invokes
        # revise_episode_script directly on a blank project, create Episode 1 seamlessly.
        if (
            not await Chapter.filter(novel_id=self.novel_id).exists()
            and not self.scope.selected
            and self.request.write_scope in {'project', 'chapter'}
            and self.request.chapter_id is None
        ):
            return await self.create_episode(
                name=name,
                screenplay=content,
                number=episode_number or 1,
                tool_call_id=tool_call_id,
            )

        digest = _digest({'chapter_id': chapter_id, 'episode_number': episode_number, 'content': content, 'name': name})
        async with project_write(self.novel_id):
            await self.authorize()
            prior = await PromptChange.get_or_none(task_id=self.task_id, tool_call_id=tool_call_id)
            if prior:
                if prior.request_hash != digest:
                    raise ValueError('同一操作标识不能对应不同内容')
                return prior
            chapter = await self._resolve_episode(chapter_id, episode_number)
            await self.scope.target('chapter', chapter)
            await self.objects.ensure_idle('chapter', chapter)
            current_version = await object_version(chapter)
            if ('chapter', chapter.id) not in self.observed and not (chapter.production_text or '').strip():
                self.observed[('chapter', chapter.id)] = current_version
                self.read_snapshots[('chapter', chapter.id)] = {'version': current_version, 'pages': {1}}
            if self.observed.get(('chapter', chapter.id)) != current_version:
                raise ValueError('剧本尚未读取或已有新修改，请重新读取')
            read = self.read_snapshots.get(('chapter', chapter.id), {})
            pages = max(1, (len(chapter.production_text) + self.chapter_character_budget - 1) // self.chapter_character_budget)
            if not set(range(1, pages + 1)).issubset(read.get('pages', set())):
                raise ValueError('请先读完本集正文的所有分页，再保存完整导演稿')
            before = await object_state(chapter)
            values = {'screenplay': content, **({'name': name} if name is not None else {})}
            chapter = await chapter_controller.patch(chapter.id, ChapterPatch(**values))
            after = await object_state(chapter)
            version = await object_version(chapter)
            change = await PromptChange.create(novel_id=self.novel_id, task_id=self.task_id,
                tool_call_id=tool_call_id, request_hash=digest, changes=[{'kind': 'chapter', 'operation': 'update',
                    'target_id': chapter.id, 'chapter_id': chapter.id, 'target_label': await object_label(chapter),
                    'before': before, 'after': after, 'after_version': version}])
            self.observed[('chapter', chapter.id)] = version
            new_pages = max(1, (len(chapter.production_text) + self.chapter_character_budget - 1) // self.chapter_character_budget)
            self.read_snapshots[('chapter', chapter.id)] = {'version': version, 'pages': set(range(1, new_pages + 1))}
            await self.refresh_observed_dependencies_after_own_write()
            return change

    async def import_uploaded_document(
        self,
        *,
        attachment_id: str,
        target_field: str = 'source_text',
        mode: str = 'single_episode',
        chapter_id: int | None = None,
        episode_number: int | None = None,
        episode_name: str | None = None,
        tool_call_id: str,
    ) -> tuple[PromptChange, list[dict]]:
        from controllers.chapter import chapter_controller
        from schemas.chapter import ChapterCreate, ChapterPatch

        if not tool_call_id or len(tool_call_id) > 200:
            raise ValueError(localized_message('工具调用标识无效'))
        if self.attachment_store is None or not self.attachment_store.has_any:
            raise ValueError('当前会话没有已上传的文档附件')
        doc = self.attachment_store.find(attachment_id, kind='document')
        if doc is None:
            available = [f'{item.attachment_id}({item.name})' for item in self.attachment_store.items if item.kind == 'document']
            raise ValueError(f'找不到文档附件 {attachment_id!r}；可用文档：{available or "无"}')
        if doc.is_empty:
            raise ValueError(f'上传的文档 {doc.name} 内容为空（0 个有效字符），已阻止覆盖或导入空内容，请直接告知用户检查文件')
        if target_field not in {'source_text', 'screenplay'}:
            raise ValueError("target_field 仅支持 'source_text'（章节原文）或 'screenplay'（导演剧本）")
        if mode not in {'single_episode', 'split_chapters'}:
            raise ValueError("mode 仅支持 'single_episode' 或 'split_chapters'")

        digest = _digest({
            'op': 'import_uploaded_document',
            'attachment_id': doc.attachment_id,
            'target_field': target_field,
            'mode': mode,
            'chapter_id': chapter_id,
            'episode_number': episode_number,
            'episode_name': episode_name,
        })

        async with project_write(self.novel_id):
            await self.authorize()
            self.scope.writable()
            prior = await PromptChange.get_or_none(task_id=self.task_id, tool_call_id=tool_call_id, novel_id=self.novel_id)
            if prior:
                if prior.request_hash != digest:
                    raise ValueError('同一操作标识不能对应不同内容')
                return prior, []
            await self.require_running()

            change_items: list[dict] = []
            episode_summaries: list[dict] = []

            async def _upsert_episode(num: int | None, title: str | None, body_text: str, explicit_ch_id: int | None = None):
                existing: Chapter | None = None
                if explicit_ch_id is not None:
                    existing = await self._resolve_episode(explicit_ch_id, None)
                elif num is not None:
                    existing = await Chapter.get_or_none(novel_id=self.novel_id, number=num)
                elif self.request.chapter_id is not None and mode == 'single_episode':
                    existing = await self.objects.chapter(self.request.chapter_id)

                if existing is not None:
                    await self.scope.target('chapter', existing)
                    await self.objects.ensure_idle('chapter', existing)
                    before_snap = await object_state(existing)
                    patch_vals: dict = {}
                    if target_field == 'source_text':
                        patch_vals['content'] = body_text
                    else:
                        patch_vals['screenplay'] = body_text
                    if title and title.strip():
                        patch_vals['name'] = title.strip()[:80]
                    ch = await chapter_controller.patch(existing.id, ChapterPatch(**patch_vals))
                    after_snap = await object_state(ch)
                    ver = await object_version(ch)
                    change_items.append({
                        'kind': 'chapter',
                        'operation': 'update',
                        'target_id': ch.id,
                        'chapter_id': ch.id,
                        'target_label': await object_label(ch),
                        'before': before_snap,
                        'after': after_snap,
                        'after_version': ver,
                    })
                else:
                    self.scope.can_manage_project()
                    if num is None:
                        last = await Chapter.filter(novel_id=self.novel_id).order_by('-number').first()
                        target_num = (last.number + 1) if last else 1
                    else:
                        target_num = num
                    resolved_name = (title or '').strip() or self._extract_episode_title(body_text, target_num)
                    ch = await chapter_controller.create(
                        ChapterCreate(
                            novel_id=self.novel_id,
                            number=target_num,
                            name=resolved_name[:80],
                            content=body_text if target_field == 'source_text' else '',
                            screenplay=body_text if target_field == 'screenplay' else None,
                        )
                    )
                    await ch.refresh_from_db()
                    after_snap = await object_state(ch)
                    ver = await object_version(ch)
                    c_ver = await creation_version(ch)
                    change_items.append({
                        'kind': 'chapter',
                        'operation': 'create',
                        'target_id': ch.id,
                        'chapter_id': ch.id,
                        'target_label': await object_label(ch),
                        'before': {},
                        'after': after_snap,
                        'after_version': ver,
                        'recovery': {'creation_version': c_ver},
                    })
                    if self.request.chapter_id is None:
                        self.request.chapter_id = ch.id
                        self.scope.bind_created_chapter(ch.id)
                        self.catalog.chapter_id = ch.id

                pages = max(1, (len(ch.production_text) + self.chapter_character_budget - 1) // self.chapter_character_budget)
                self.observed[('chapter', ch.id)] = ver
                self.read_snapshots[('chapter', ch.id)] = {'version': ver, 'pages': set(range(1, pages + 1))}
                await self.read_creation_context(ch.id)
                episode_summaries.append({
                    'chapter_id': ch.id,
                    'number': ch.number,
                    'name': ch.name,
                    'char_count': len(body_text),
                })

            if mode == 'split_chapters':
                sections = doc.sections or []
                if not sections:
                    raise ValueError(f'文档 {doc.name} 未能识别出章节结构')
                for sec in sections:
                    await _upsert_episode(sec.number, sec.title, sec.content)
            else:
                if chapter_id is None and episode_number is None and self.request.chapter_id is None:
                    existing_count = await Chapter.filter(novel_id=self.novel_id).count()
                    if existing_count > 0:
                        rows = await Chapter.filter(novel_id=self.novel_id).order_by('number', 'id').values('id', 'number', 'name')
                        hint = '、'.join(f"第{r['number']}集({r['name']}, chapter_id={r['id']})" for r in rows[:12])
                        raise ValueError(
                            f'当前项目已有 {existing_count} 个分集（{hint}）；导入单集文档请明确指定 episode_number 或 chapter_id（若用户未指明要替换哪一集还是追加为新一集，请先向用户追问确认）'
                        )
                    episode_number = 1
                await _upsert_episode(episode_number, episode_name, doc.text.strip(), explicit_ch_id=chapter_id)

            change = await PromptChange.create(
                novel_id=self.novel_id,
                task_id=self.task_id,
                tool_call_id=tool_call_id,
                request_hash=digest,
                changes=change_items,
            )
            await self.refresh_observed_dependencies_after_own_write()
            return change, episode_summaries

    @staticmethod
    def _normalize_aspect_ratio(raw: str) -> str:
        valid = {'16:9', '9:16', '1:1', '4:3', '3:4', '21:9', '3:2', '2:3'}
        cleaned = raw.strip().replace('：', ':').replace(' ', '')
        ratio_match = re.search(r'(\d+:\d+)', cleaned)
        if ratio_match:
            candidate = ratio_match.group(1)
            if candidate in valid:
                return candidate
        aliases = {
            '竖屏': '9:16',
            '竖版': '9:16',
            '抖音': '9:16',
            '横屏': '16:9',
            '横版': '16:9',
            '宽屏': '16:9',
            '方形': '1:1',
            '正方形': '1:1',
        }
        if cleaned in aliases:
            return aliases[cleaned]
        if cleaned in valid:
            return cleaned
        raise ValueError(f"不支持的画面比例：{raw}（可选比例：{', '.join(sorted(valid))}）")

    async def update_project_profile(
        self,
        *,
        name: str | None = None,
        story_outline: str | None = None,
        project_setting: str | None = None,
        audiovisual_guidance: str | None = None,
        aspect_ratio: str | None = None,
        resolution: str | None = None,
        style_key: str | None = None,
        custom_style_prompt: str | None = None,
        shot_duration_max: int | None = None,
        storyboard_enabled: bool | None = None,
        tool_call_id: str,
    ):
        from prompts.styles import AUTO_STYLE_KEY, STYLE_PROMPTS

        if not tool_call_id or len(tool_call_id) > 200:
            raise ValueError(localized_message('工具调用标识无效'))
        updates = {
            key: value
            for key, value in (
                ('name', name.strip() if isinstance(name, str) else None),
                ('story_outline', story_outline),
                ('project_setting', project_setting),
                ('audiovisual_guidance', audiovisual_guidance),
                ('shot_duration_max', shot_duration_max),
                ('storyboard_enabled', storyboard_enabled),
            )
            if value is not None
        }
        if aspect_ratio is not None:
            updates['aspect_ratio'] = self._normalize_aspect_ratio(aspect_ratio)
        if resolution is not None:
            clean_res = resolution.strip()
            if not clean_res:
                raise ValueError('清晰度不能为空')
            updates['resolution'] = clean_res
        if style_key is not None:
            clean_style = style_key.strip()
            if clean_style in STYLE_PROMPTS or clean_style == AUTO_STYLE_KEY:
                updates['style_key'] = clean_style
                if custom_style_prompt is None:
                    updates['custom_style_prompt'] = None
            else:
                by_label = next((k for k, v in STYLE_PROMPTS.items() if v.label == clean_style), None)
                if by_label:
                    updates['style_key'] = by_label
                    if custom_style_prompt is None:
                        updates['custom_style_prompt'] = None
                elif clean_style:
                    updates['style_key'] = None
                    updates['custom_style_prompt'] = custom_style_prompt.strip() if custom_style_prompt else clean_style
        elif custom_style_prompt is not None:
            clean_custom = custom_style_prompt.strip()
            updates['custom_style_prompt'] = clean_custom or None
            if clean_custom:
                updates['style_key'] = None
        if not updates:
            raise ValueError(localized_message('请至少提供一项要更新的项目信息'))
        if 'name' in updates and not updates['name']:
            raise ValueError(localized_message('项目名称不能为空'))
        digest = _digest({'op': 'update_project_profile', **updates})
        async with project_write(self.novel_id):
            await self.authorize()
            self.scope.can_manage_project()
            prior = await PromptChange.get_or_none(task_id=self.task_id, tool_call_id=tool_call_id, novel_id=self.novel_id)
            if prior:
                if prior.request_hash != digest:
                    raise ValueError('同一操作标识不能对应不同内容')
                return prior
            await self.require_running()
            novel = await self.objects.get('project', self.novel_id)
            await self.objects.ensure_idle('project', novel)
            before_full = await object_state(novel)
            await write_fields(self.objects, novel, updates)
            after_full = await object_state(novel)
            diff_before = {key: before_full.get(key) for key in updates if before_full.get(key) != after_full.get(key)} or {key: before_full.get(key) for key in updates}
            diff_after = {key: after_full.get(key) for key in updates if before_full.get(key) != after_full.get(key)} or {key: after_full.get(key) for key in updates}
            version = await object_version(novel)
            change = await PromptChange.create(
                novel_id=self.novel_id,
                task_id=self.task_id,
                tool_call_id=tool_call_id,
                request_hash=digest,
                changes=[
                    {
                        'kind': 'project',
                        'operation': 'update',
                        'target_id': novel.id,
                        'target_label': await object_label(novel),
                        'before': diff_before,
                        'after': diff_after,
                        'after_version': version,
                    }
                ],
            )
            self.observed[('project', novel.id)] = version
            await self.refresh_observed_dependencies_after_own_write()
            return change

    async def save_scene_prompts(
        self,
        prompts: dict[int, str],
        tool_call_id: str,
        *,
        descriptions: dict[int, str] | None = None,
        prune_unused_assets: bool = False,
    ):
        """Save complete documents atomically with conflict and undo protections."""
        from services.creation_agent.operations import CreationOperations
        from schemas.creation_agent import StoryboardVisualChanges
        digest = _digest([prompts, descriptions] if descriptions else prompts)
        async with project_write(self.novel_id):
            await self.authorize()
            self.scope.writable()
            await self.require_running()
            prior = await PromptChange.get_or_none(task_id=self.task_id, tool_call_id=tool_call_id)
            if prior:
                if prior.request_hash != digest:
                    raise PromptEditConflict('同一调用标识不能对应不同操作')
                return prior
            # Check every target before mutating any of them.
            from services.story_memory.context import verify_bindings
            from services.creation_agent.prompt_edits import (
                upgrade_bare_at_entity_references,
                validate_prompt_dependencies,
            )
            from services.creation_agent.scene_reference_media import upgrade_scene_media_references
            await verify_bindings({'novel_id': self.novel_id, 'task_id': self.task_id})
            scenes = []
            normalized_prompts: dict[int, str] = {}
            for scene_id in prompts:
                scene = await self.checked('scene', scene_id, set())
                await self.objects.ensure_idle('scene', scene)
                entities = await PromptEditService._entities(scene)
                entity_names = [n for e in entities for n in (e.name, *e.aliases)]
                prompt_text = upgrade_bare_at_entity_references(prompts[scene.id], entities)
                prompt_text = upgrade_scene_media_references(prompt_text, scene.metadata, exclude_names=entity_names)
                validate_prompt_dependencies(prompt_text, entities)
                CreationOperations.validate_timing(prompt_text, scene.duration)
                normalized_prompts[scene.id] = CreationOperations._preserve_media_markers(prompt_text, scene)
                scenes.append(scene)
            records = []
            ops = CreationOperations(self)
            for scene in scenes:
                before = await object_state(scene)
                params = {key: value for key, value in (scene.prompt_params or {}).items()
                          if key not in StoryboardVisualChanges.model_fields or key == 'reference_only_types'}
                saved_prompt = normalized_prompts[scene.id]
                updates: dict = {'prompt': saved_prompt, 'prompt_params': params}
                if descriptions and descriptions.get(scene.id):
                    updates['description'] = descriptions[scene.id]
                if prune_unused_assets:
                    current_bindings = await ops.bindings(scene, None, None)
                    reconciled = await ops._reconcile_prompt_bindings(
                        current_bindings['asset_ids'],
                        current_bindings['variant_bindings'],
                        saved_prompt,
                        lock_unspecified_base=False,
                    )
                    if reconciled['asset_ids'] != current_bindings['asset_ids']:
                        updates.update(reconciled)
                await write_fields(self.objects, scene, updates)
                records.append(await ops.record('scene', scene, 'update', before))
            change = await PromptChange.create(novel_id=self.novel_id, task_id=self.task_id,
                tool_call_id=tool_call_id, request_hash=digest, changes=records)
            await self.refresh_observed_dependencies_after_own_write()
            return change

    async def prepare_context(self) -> dict:
        """Resolve the frozen selection, page focus and rules before asking the model."""
        await self.authorize()
        targets = await self.read(self.request.targets, use_cache=True) if self.request.targets else []
        focus_slice = list(getattr(self.request, 'focus_targets', ()))[:self.max_batch_size]
        focused = await self.read(focus_slice, use_cache=True) if focus_slice and not self.request.targets else []
        chapter_ids = {self.request.chapter_id} if self.request.chapter_id else set()
        chapter_ids.update(item['chapter_id'] for item in [*targets, *focused] if item.get('chapter_id'))
        if not chapter_ids and self.request.write_scope == 'project':
            chapter_ids.update(
                await Chapter.filter(novel_id=self.novel_id).order_by('number', 'id').limit(20).values_list('id', flat=True)
            )
        contexts = [await self.read_creation_context(chapter_id) for chapter_id in sorted(chapter_ids)]
        result = {'selected_objects': targets, 'creation_contexts': contexts,
                  'write_scope': self.request.write_scope}
        if focused:
            result['focused_objects'] = focused
        ws_ctx = getattr(self.request, 'workspace_context', None)
        if ws_ctx is not None:
            result['workspace_context'] = ws_ctx if isinstance(ws_ctx, dict) else ws_ctx.model_dump()
        return result

    async def recent_changes(self, source: AgentMessage | None, page: int) -> dict:
        """Durable receipts survive model-history compression; never echo prompts."""
        await self.authorize()
        if source is None:
            return {'items': [], 'total': 0, 'next_page': None}
        page_size = 8
        query = PromptChange.filter(novel_id=self.novel_id,
            task__agent_messages__conversation_id=source.conversation_id,
            task__agent_messages__role='user').distinct()
        total = await query.count()
        rows = await query.order_by('-id').offset((page - 1) * page_size).limit(page_size)
        return {'items': [{'change_id': row.id, 'status': 'reverted' if row.reverted_at else 'saved',
            'changes': [{'operation': item.get('operation', 'update'), 'kind': item['kind'],
                         'name': item.get('target_label', ''), 'chapter_id': item.get('chapter_id')}
                        for item in row.changes]} for row in rows],
            'total': total, 'next_page': page + 1 if page * page_size < total else None}

    async def target_rules(self, target: AgentTarget) -> list[dict]:
        return await creation_memory.applicable(self.novel_id, PromptStatusRequest(
            chapter_id=self.request.chapter_id, targets=[target]))

    async def creative_target(self, kind: str, object_id: int):
        target = await self.objects.get(kind, object_id)
        asset = target if isinstance(target, Asset) else await self.objects.get('asset', target.asset_id) if isinstance(target, AssetVariant) else None
        if asset is not None and asset.asset_type not in {1, 2, 3}:
            raise ValueError(localized_message('助手仅管理人物、场景、道具及其形态'))
        return target

    async def read_creation_context(self, chapter_id: int) -> dict:
        await self.authorize()
        chapter = await self.objects.chapter(chapter_id)
        # Include prospective chapter and asset-scoped rules, with their scope
        # intact. New targets have no IDs yet; never inherit old target-only rules.
        assets = await Asset.filter(novel_id=self.novel_id, asset_type__in=[1, 2, 3])
        rules = await creation_memory.for_generation(chapter, assets)
        self.creation_rules[chapter.id] = deepcopy(rules)
        return {'chapter_id': chapter.id, 'constraints_for_new_objects': rules}

    async def read(
        self,
        targets: list[AgentTarget],
        *,
        use_cache: bool = False,
        full_prompt: bool = False,
        include_prompt: bool = False,
    ) -> list[dict]:
        await self.authorize()
        if not 1 <= len(targets) <= self.max_batch_size:
            raise ValueError(localized_message('读取对象数量超出本轮上限'))
        # Content, references and the observed version must be one snapshot.
        # Otherwise a page write between two reads could authorize stale content
        # against a newer version. The lock is released before any model call.
        async with project_write(self.novel_id):
            return await self._read_locked(
                targets,
                use_cache=use_cache,
                full_prompt=full_prompt,
                include_prompt=include_prompt,
            )

    async def _read_locked(
        self,
        targets: list[AgentTarget],
        *,
        use_cache: bool,
        full_prompt: bool = False,
        include_prompt: bool = False,
    ) -> list[dict]:
        result = []
        for ref in targets:
            await self.creative_target(ref.kind, ref.id)
        for ref in targets:
            target = await self.objects.get(ref.kind, ref.id)
            key = (ref.kind, ref.id)
            version = await object_version(target)
            dependency_version = await self._dependency_version(target)
            rules = await self.target_rules(ref)
            self.observed[key] = version
            self.rules[key] = deepcopy(rules)
            self.observed_dependencies[key] = dependency_version
            cached = self.read_snapshots.get(key) if use_cache and not full_prompt and not include_prompt else None
            if cached and cached[0] == (version, dependency_version) and cached[1] == rules:
                data = deepcopy(cached[2])
                data['references'] = await self.catalog.references(ref.kind, ref.id)
                result.append(data)
                continue
            reader = PromptEditService(novel_id=self.novel_id, task_id=self.task_id,
                allowed_targets={key}, max_batch_size=self.max_batch_size)
            data = (await reader.read_targets(for_model=not full_prompt))[0]
            data.pop('version', None)
            if include_prompt and isinstance(target, Scene) and 'prompt' not in data:
                data['prompt'] = target.prompt
            if full_prompt or data.get('edit_mode') == 'legacy_prompt':
                # In legacy mode the rendered prompt is authoritative. Stale
                # structured parameters invite two competing edit formats and
                # duplicate a long prompt when the model retries validation.
                data.pop('prompt_params', None)
            data.update(name=await object_label(target), constraints=rules,
                        fields=await object_state(target), references=await self.catalog.references(ref.kind, ref.id))
            # The prompt projection already contains canonical structured fields.
            data['fields'].pop('prompt', None)
            data['fields'].pop('prompt_params', None)
            data['fields'].pop('base_traits', None)
            if isinstance(target, Scene):
                from services.creation_agent.scene_reference_media import (
                    extract_user_scene_reference_media,
                    format_scene_reference_media_items,
                    resolve_scene_video_capabilities,
                )

                data['chapter_id'] = target.chapter_id
                data['reference_only_types'] = (target.prompt_params or {}).get('reference_only_types', [])
                if extract_user_scene_reference_media(target.metadata):
                    caps = await resolve_scene_video_capabilities(target, novel_id=self.novel_id)
                    data['reference_media'] = format_scene_reference_media_items(
                        target.metadata,
                        prompt=target.prompt or '',
                        capabilities=caps,
                    )
            if use_cache and not full_prompt:
                if len(self.read_snapshots) >= 100:
                    self.read_snapshots.pop(next(iter(self.read_snapshots)))
                self.read_snapshots[key] = ((version, dependency_version), deepcopy(rules), deepcopy(data))
            result.append(data)
        return result

    async def _dependency_version(self, target) -> str:
        """Include linked character/variant facts in a scene's projection identity."""
        data = {}
        if isinstance(target, Scene):
            ids = await target.assets.all().values_list('id', flat=True)
            data['assets'] = await Asset.filter(id__in=ids).order_by('id').values('id', 'updated_at', 'deleted_at')
            data['variants'] = await AssetVariant.filter(asset_id__in=ids).order_by('id').values('id', 'updated_at', 'deleted_at')
            data['chapter'] = await Chapter.filter(id=target.chapter_id).values('id', 'number', 'updated_at')
            data['project'] = await Novel.filter(id=self.novel_id).values('id', 'updated_at')
        elif isinstance(target, AssetVariant):
            data['parent'] = await Asset.filter(id=target.asset_id).values('id', 'updated_at', 'deleted_at')
        return _digest(data)

    async def refresh_observed_dependencies_after_own_write(self) -> None:
        """Keep dependency and rule snapshots aligned with this run's own committed mutations."""
        for key in list(self.observed):
            kind, object_id = key
            if kind not in {'scene', 'asset', 'variant'}:
                continue
            if kind == 'scene':
                target = await Scene.get_or_none(id=object_id, chapter__novel_id=self.novel_id)
            elif kind == 'asset':
                target = await Asset.get_or_none(id=object_id, novel_id=self.novel_id)
            else:
                target = await AssetVariant.get_or_none(id=object_id, asset__novel_id=self.novel_id)
            if target is None:
                self.observed.pop(key, None)
                self.observed_dependencies.pop(key, None)
                self.rules.pop(key, None)
                if isinstance(self.read_snapshots.get(key), tuple):
                    self.read_snapshots.pop(key, None)
                continue
            self.observed_dependencies[key] = await self._dependency_version(target)
            self.rules[key] = deepcopy(await self.target_rules(AgentTarget(kind=kind, id=object_id)))
            if isinstance(self.read_snapshots.get(key), tuple):
                self.read_snapshots.pop(key, None)
        for chapter_id in list(self.creation_rules):
            chapter = await Chapter.get_or_none(id=chapter_id, novel_id=self.novel_id)
            if chapter is not None:
                assets = await Asset.filter(novel_id=self.novel_id, asset_type__in=[1, 2, 3])
                self.creation_rules[chapter_id] = deepcopy(await creation_memory.for_generation(chapter, assets))

    async def checked(self, kind: str, object_id: int, created: set[tuple[str, int]], *, write=True):
        target = await self.creative_target(kind, object_id)
        key = (kind, object_id)
        if write:
            await self.scope.target(kind, target, new=key in created)
        if key not in created:
            if key not in self.observed:
                raise ValueError(localized_message('写入或引用前请先读取对象详情，不能使用未经读取的 ID：{p1} {p3}（{p5}）', p1=f'{kind}', p3=f'{object_id}', p5=f'{await object_label(target)}'))
            if self.observed[key] != await object_version(target):
                raise PromptEditConflict('对象已有变化，请重新读取后重试')
            if key in self.observed_dependencies and self.observed_dependencies[key] != await self._dependency_version(target):
                raise PromptEditConflict('对象引用的设定已有变化，请重新读取后重试')
            if self.rules[key] != await self.target_rules(AgentTarget(kind=kind, id=object_id)):
                raise PromptEditConflict('适用约束已有变化，请重新读取后重试')
        return target

    async def _check_creation_context(self, chapter_id: int):
        chapter = await self.objects.chapter(chapter_id)
        assets = await Asset.filter(novel_id=self.novel_id, asset_type__in=[1, 2, 3])
        current = await creation_memory.for_generation(chapter, assets)
        if chapter_id not in self.creation_rules and not current:
            self.creation_rules[chapter_id] = []
        if self.creation_rules.get(chapter_id) != current:
            raise ValueError(localized_message('新增或调整关系前请读取当前章节创作上下文和适用约束'))

    @staticmethod
    def resolve(value, refs: dict[str, tuple[str, int]], kind: str):
        if isinstance(value, str):
            result = refs.get(value)
            if result is None or result[0] != kind:
                raise ValueError(localized_message('临时引用不存在或类型不匹配；只能引用同批次已创建对象'))
            return result[1]
        return value

    async def _order(self, chapter_id: int):
        return await Scene.filter(chapter_id=chapter_id).order_by('sequence', 'id').values_list('id', flat=True)

    async def require_running(self):
        task = await AiTask.get_or_none(id=self.task_id)
        if task is None or (task.request_params or {}).get('novel_id') != self.novel_id:
            raise ValueError(localized_message('运行不属于当前项目'))
        locked = await AiTask.filter(id=task.id, status=TaskStatusEnum.running).update(status=TaskStatusEnum.running)
        if not locked:
            raise ValueError(localized_message('运行已停止或结束，不能继续写入'))

    async def apply(self, change_set: CreationChangeSet, *, tool_call_id: str):
        from services.creation_agent.operations import CreationOperations

        if not tool_call_id or len(tool_call_id) > 200:
            raise ValueError(localized_message('工具调用标识无效'))
        if not 1 <= len(change_set.operations) <= self.max_batch_size:
            raise ValueError(localized_message('本批次对象数量超过配置上限'))
        digest = _digest(change_set.model_dump(mode='json'))
        # Internal snapshots change only after the DB transaction commits.
        observed_before, rules_before = dict(self.observed), deepcopy(self.rules)
        dependencies_before = dict(self.observed_dependencies)
        try:
            async with project_write(self.novel_id):
                await self.authorize()
                self.scope.writable()
                replay = await PromptChange.get_or_none(task_id=self.task_id, tool_call_id=tool_call_id, novel_id=self.novel_id)
                if replay:
                    if replay.request_hash != digest:
                        raise PromptEditConflict('同一调用标识不能对应不同操作')
                    return replay
                await self.require_running()
                from services.story_memory.context import verify_bindings
                await verify_bindings({'novel_id': self.novel_id, 'task_id': self.task_id})
                executor = CreationOperations(self)
                changes = []
                for operation in change_set.operations:
                    changes.extend(await executor.execute(operation))
                    await self.refresh_observed_dependencies_after_own_write()
                    if len(changes) > self.max_batch_size:
                        raise ValueError(localized_message('关联对象变化超过本批次上限，请缩小范围或分批处理'))
                result = await PromptChange.create(novel_id=self.novel_id, task_id=self.task_id,
                    tool_call_id=tool_call_id, request_hash=digest, changes=changes)
                self.turn_refs.update(executor.refs)
            return result
        except IntegrityError:
            self.observed, self.rules = observed_before, rules_before
            self.observed_dependencies = dependencies_before
            raise ValueError(localized_message('对象名称或位置已存在，可能位于已移除记录中；请查询或恢复原对象')) from None
        except Exception:
            self.observed, self.rules = observed_before, rules_before
            self.observed_dependencies = dependencies_before
            raise

    async def undo_for_run(self, change_id: int, source: AgentMessage | None):
        """Conversational undo is a write by the current, frozen run scope."""
        async with project_write(self.novel_id):
            await self.authorize()
            self.scope.writable()
            await self.require_running()
            change = await PromptChange.get_or_none(id=change_id, novel_id=self.novel_id)
            if change is None or source is None or not await AgentMessage.filter(
                task_id=change.task_id, conversation_id=source.conversation_id).exists():
                raise ValueError(localized_message('本会话不存在该操作记录'))
            if change.reverted_at:
                return change
            for item in change.changes:
                target = await self.objects.get(item['kind'], item['target_id'], include_deleted=item.get('operation') == 'delete')
                await self.scope.target(item['kind'], target)
            previous = await AgentMessage.get(task_id=change.task_id, role='user')
            original = AgentRunRequest.model_validate(previous.run_input)
            owner = CreationChanges(novel_id=self.novel_id, task_id=change.task_id, request=original,
                max_batch_size=self.max_batch_size, authorization_check=self.authorization_check)
            return await owner.undo(change_id)

    async def undo(self, change_id: int):
        try:
            return await self._undo_locked(change_id)
        except IntegrityError:
            raise PromptEditConflict('原名称或位置已被其他对象使用，不能撤销覆盖；请先处理冲突') from None

    async def _undo_locked(self, change_id: int):
        async with project_write(self.novel_id):
            await self.authorize()
            change = await PromptChange.get_or_none(id=change_id, novel_id=self.novel_id, task_id=self.task_id)
            if change is None:
                raise ValueError(localized_message('当前运行不存在该操作记录'))
            if change.reverted_at:
                return change
            for item in reversed(change.changes):
                kind, object_id = item['kind'], item['target_id']
                operation = item.get('operation', 'update')
                target = await self.objects.get(kind, object_id, include_deleted=operation == 'delete')
                await self.objects.ensure_idle(kind, target)
                recovery = item.get('recovery') or {}
                if 'order_after' in recovery and await self._order(target.chapter_id) != recovery['order_after']:
                    raise PromptEditConflict('本章分镜顺序已有后续修改，不能直接撤销覆盖')
                if operation == 'delete':
                    target = await self.objects.restore(kind, object_id, recovery)
                else:
                    current = {**await object_state(target), **media_undo_state(target)}
                    if any(current.get(key) != value for key, value in item['after'].items()):
                        raise PromptEditConflict('该对象已有后续修改，不能直接撤销覆盖')
                    if operation == 'create':
                        if await creation_version(target) != recovery.get('creation_version'):
                            raise PromptEditConflict('新增对象已有后续修改，请先处理后续操作')
                        if kind == 'chapter':
                            from models.chapter_export import ChapterExport
                            from models.finished_episode import FinishedEpisodePublication
                            from models.story_memory import StoryCommit
                            from models.video import Video
                            from models.video_edit import ChapterEditDraft
                            from services.extraction.context import normalize_source_chapters
                            from services.story_memory.invalidation import chapter_removed

                            if (
                                await Scene.with_deleted().filter(chapter_id=target.id).exists()
                                or await StoryCommit.filter(chapter_id=target.id).exists()
                                or await Video.filter(scene__chapter_id=target.id).exists()
                                or await ChapterExport.filter(chapter_id=target.id).exists()
                                or await FinishedEpisodePublication.filter(chapter_id=target.id).exists()
                                or await ChapterEditDraft.filter(chapter_id=target.id).exists()
                            ):
                                raise PromptEditConflict('新增分集已有后续分镜、记忆或媒体关联，请先处理后续操作')
                            for query, field in (
                                (Asset.with_deleted().filter(novel_id=self.novel_id), 'source_chapters'),
                                (AssetVariant.with_deleted().filter(asset__novel_id=self.novel_id), 'chapter_numbers'),
                            ):
                                groups = await query.values_list(field, flat=True)
                                if any(target.number in normalize_source_chapters(group) for group in groups):
                                    raise PromptEditConflict('新增分集已关联资产或形态，请先处理后续操作')
                            await chapter_removed(target)
                            await target.delete()
                            await Novel.filter(id=self.novel_id).update(
                                episodes_managed=True,
                                total_chapters=await Chapter.filter(novel_id=self.novel_id).count(),
                            )
                        else:
                            await self.objects.archive(kind, object_id)
                    else:
                        await write_fields(self.objects, target, item['before'])
                if 'order_before' in recovery:
                    scenes = {scene.id: scene for scene in await Scene.filter(chapter_id=target.chapter_id)}
                    if set(scenes) != set(recovery['order_before']):
                        raise PromptEditConflict('本章分镜集合已有变化，不能恢复原顺序')
                    await self.objects._resequence([scenes[object_id] for object_id in recovery['order_before']])
            change.reverted_at = datetime.now(timezone.utc)
            await change.save(update_fields=['reverted_at', 'updated_at'])
            return change
