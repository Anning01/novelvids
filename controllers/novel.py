
from utils.messages import localized_message
from prompts.project_settings import audiovisual_guidance
import asyncio
from itertools import count

from fastapi import HTTPException
from tortoise.exceptions import IntegrityError

from models.ai_task import AiTask
from models.chapter import Chapter
from controllers.config import ai_model_config_controller, general_config_controller
from services.ai_task_executor import ai_task_executor
from services.chapter_titles import normalize_chapter_title
from services.document import analyze_oss_document
from services.audio_references import audio_reference_accessible
from services.oss import oss
from services.project_config import validate_project_config_for_team
from services.nlp import (
    ChapterSplitError,
    RegexChapterRecognitionStrategy,
    NovelText,
    validate_chapter_split,
)
from utils.crud import CRUDBase
from models.novel import Novel
from models.audio_reference import AudioReference
from schemas.novel import NovelCreate, NovelPatch, NovelUpdate
from utils.enums import AiTaskTypeEnum


class NovelController(CRUDBase[Novel, NovelCreate, NovelUpdate]):
    async def overview(self, team_id: int | None = None):
        from services.project_overview import project_overview
        return await project_overview(team_id)

    async def meta(self, novel_id: int) -> dict:
        """轻量元信息：不返回书稿正文，节约流量。"""
        novel = await self.get(novel_id)
        active_cover = next((task for task in await AiTask.filter(task_type=5, status__in=[1, 2, 6]).order_by('-created_at')
            if task.request_params.get('novel_id') == novel_id and task.request_params.get('operation') == 'project_cover'), None)
        return {
            'active_cover_task_id': str(active_cover.id) if active_cover else None,
            "id": novel.id,
            "name": novel.name,
            "author": novel.author,
            "description": novel.description,
            "cover": novel.cover,
            "total_chapters": novel.total_chapters,
            "tags": novel.tags,
            "story_outline": novel.story_outline,
            "episodes_managed": novel.episodes_managed,
            "audiovisual_guidance": audiovisual_guidance(novel.audiovisual_guidance),
            "shot_duration_max": novel.shot_duration_max,
            "storyboard_enabled": novel.storyboard_enabled,
            "project_type": novel.project_type,
            "project_setting": novel.project_setting,
            "storyboard_strategy": novel.storyboard_strategy,
            "storyboard_setting": novel.storyboard_setting,
            "style_key": getattr(novel, "style_key", None),
            "workflow_kind": getattr(novel, "workflow_kind", "script"),
            "aspect_ratio": getattr(novel, "aspect_ratio", None),
            "resolution": getattr(novel, "resolution", None),
            "custom_style_prompt": getattr(novel, "custom_style_prompt", None),
            "video_model_config_id": getattr(novel, "video_model_config_id", None),
            "video_generation_defaults": novel.video_generation_defaults,
            "narrator_audio_reference_id": getattr(novel, "narrator_audio_reference_id", None),
            "content_length": len(novel.content or ""),
            "created_at": novel.created_at,
            "updated_at": novel.updated_at,
        }

    def __init__(self):
        super().__init__(model=Novel)

    async def create(
        self,
        obj_in: NovelCreate,
        team_id: int | None = None,
        created_by: int | None = None,
    ) -> Novel:
        """创建项目；AUTH_ENABLED 时由 API 层传入 team_id / created_by。

        OSS 直传后前端只回传 `source_key`：服务端经内网读取并解析正文，
        避免书稿正文经浏览器中转（也避免超大 JSON 请求体）。
        """
        data = obj_in.model_dump(exclude_unset=True)
        source_kind = data.pop("source_kind", "novel")
        if obj_in.video_generation_defaults:
            from services.video_defaults import validate_defaults
            await validate_defaults(obj_in.video_generation_defaults, team_id)
        source_key = data.pop("source_key", None)
        source_filename = data.pop("source_filename", None) or "书稿.txt"
        if source_key:
            if not oss.enabled:
                raise HTTPException(status_code=400, detail=localized_message('未启用对象存储'))
            try:
                analysis = await analyze_oss_document(source_key, source_filename)
            except HTTPException:
                raise
            except Exception as error:  # 读取/解析失败统一转 400
                raise HTTPException(
                    status_code=400, detail=localized_message('从对象存储读取书稿失败：{p1}', p1=f'{error}')
                ) from error
            text = (analysis["text_content"] or "").strip()
            if not text:
                raise HTTPException(
                    status_code=400,
                    detail=localized_message('未能从上传文件读取正文，请转换为 TXT、MD、DOCX 或文本型 PDF 后重试'),
                )
            validation = analysis["chapter_validation"]
            if source_kind == "novel" and validation and not validation["valid"]:
                raise HTTPException(status_code=422, detail=validation["message"])
            data["content"] = text
        screenplay_chapters = None
        if source_kind == "screenplay":
            text = (data.get("content") or "").strip()
            if not text:
                raise HTTPException(422, detail=localized_message('请提供剧本内容'))
            screenplay_chapters = await asyncio.to_thread(self._parse_chapters, text, screenplay=True)
            data.update(content="", episodes_managed=True, total_chapters=len(screenplay_chapters))
        data = await validate_project_config_for_team(data, team_id=team_id)
        narrator_reference_id = data.get("narrator_audio_reference_id")
        if narrator_reference_id is not None:
            reference = await AudioReference.get_or_none(
                id=narrator_reference_id,
                is_active=True,
            )
            if reference is None or (
                not await audio_reference_accessible(
                    reference,
                    team_id=team_id,
                    created_by=created_by,
                )
            ):
                raise HTTPException(400, detail=localized_message('选择的旁白音色不存在或不可用'))
        # Only names within this ownership scope compete; other teams keep the original title.
        name_scope = {"team_id": team_id}
        if team_id is None:
            name_scope["created_by"] = created_by
        base_name = data["name"]
        max_length = Novel._meta.fields_map["name"].max_length
        for number in count(1):
            suffix = f" ({number})" if number > 1 else ""
            candidate = base_name[:max_length - len(suffix)] + suffix
            if await Novel.filter(name=candidate, **name_scope).exists():
                continue
            try:
                if screenplay_chapters is None:
                    return await super().create(
                        {**data, "name": candidate}, team_id=team_id, created_by=created_by,
                    )
                from tortoise.transactions import in_transaction

                async with in_transaction() as connection:
                    novel = await super().create(
                        {**data, "name": candidate}, team_id=team_id, created_by=created_by,
                    )
                    await Chapter.bulk_create([
                        Chapter(novel_id=novel.id, number=index + 1,
                            name=normalize_chapter_title(chapter.title, fallback=novel.name),
                            content="", screenplay=chapter.content)
                        for index, chapter in enumerate(screenplay_chapters)
                    ], using_db=connection)
                    return novel
            except IntegrityError:
                # A concurrent request may have claimed the name after our check.
                if not await Novel.filter(name=candidate, **name_scope).exists():
                    raise

    async def list(
        self,
        params,
        response_model,
        search_fields=None,
        team_id: int | None = None,
    ) -> dict:
        """项目列表；team_id 非空时仅返回本团队项目（超管传 None 看全部）。"""
        base_query = None
        if team_id is not None:
            base_query = Novel.filter(team_id=team_id)
        return await super().list(params, response_model, search_fields, base_query)

    async def update(self, novel_id: int, obj_in: NovelUpdate) -> Novel:
        instance = await self.get(novel_id)
        await self._validate_video_model_preference(instance, obj_in)
        await self._validate_narrator_audio_reference(instance, obj_in)
        data = await validate_project_config_for_team(
            obj_in.model_dump(exclude_unset=True, exclude={"id", "source_kind"}),
            current=instance,
            team_id=instance.team_id,
        )
        return await super().update(instance, data)

    async def patch(self, novel_id: int, obj_in: NovelPatch) -> Novel:
        if "content" in obj_in.model_fields_set:
            instance = await self.get(novel_id)
        else:
            fields_without_content = [f for f in Novel._meta.db_fields if f != "content"]
            instance = await self.model.filter(id=novel_id).only(*fields_without_content).first()
            if not instance:
                raise HTTPException(status_code=404, detail="Item not found")
        await self._validate_video_model_preference(instance, obj_in)
        await self._validate_narrator_audio_reference(instance, obj_in)
        data = await validate_project_config_for_team(
            obj_in.model_dump(exclude_unset=True, exclude={"id", "source_kind"}),
            current=instance,
            team_id=instance.team_id,
        )
        return await super().patch(instance, data)

    @staticmethod
    async def _validate_video_model_preference(
        instance: Novel,
        obj_in: NovelUpdate | NovelPatch,
    ) -> None:
        if obj_in.video_generation_defaults:
            from services.video_defaults import validate_defaults
            await validate_defaults(obj_in.video_generation_defaults, instance.team_id)
        if (
            "video_model_config_id" in obj_in.model_fields_set
            and obj_in.video_model_config_id is not None
        ):
            await ai_model_config_controller.get_active(
                AiTaskTypeEnum.video.value,
                obj_in.video_model_config_id,
                team_id=instance.team_id,
            )

    @staticmethod
    async def _validate_narrator_audio_reference(
        instance: Novel,
        obj_in: NovelUpdate | NovelPatch,
    ) -> None:
        if "narrator_audio_reference_id" not in obj_in.model_fields_set:
            return
        reference_id = obj_in.narrator_audio_reference_id
        if reference_id is None:
            return
        reference = await AudioReference.get_or_none(id=reference_id, is_active=True)
        if reference is None:
            raise HTTPException(400, detail=localized_message('选择的旁白音色不存在或已停用'))
        if not await audio_reference_accessible(
            reference,
            team_id=instance.team_id,
            created_by=instance.created_by,
        ):
            raise HTTPException(404, detail=localized_message('选择的旁白音色不存在'))

    async def remove(self, novel_id: int) -> None:
        instance = await self.get(novel_id)
        from services.project_deletion import remove_project
        await remove_project(instance)

    async def split(self, novel_id: int, *, ctx=None, assistant_model_config_id=None):
        """使用nlp拆分章节"""
        # 使用 NLP 服务识别章节
        novel = await self.get(novel_id)

        # 如果已经有章节了，禁止使用此方法
        if await novel.chapters:
            raise HTTPException(400, detail=localized_message('已有章节，不支持分章。'))

        # 章节识别 + 质量校验是 CPU 密集操作，放到线程池执行，
        # 避免在单 worker 的 uvicorn 事件循环里阻塞其他请求（如 /api/auth/status）。
        parsed_chapters = await asyncio.to_thread(
            self._parse_chapters, novel.content or ""
        )

        from services.creation_objects import project_write
        async with project_write(novel_id) as connection:
            novel = await self.get(novel_id)
            if novel.episodes_managed or await Chapter.filter(novel_id=novel_id).exists():
                return novel
            # 批量创建章节，避免上千章书稿逐条写库造成长时间等待。
            await Chapter.bulk_create([
                Chapter(
                    novel_id=novel.id,
                    number=idx + 1,
                    name=normalize_chapter_title(
                        chapter_result.title,
                        fallback=novel.name,
                    ),
                    content=chapter_result.content,
                )
                for idx, chapter_result in enumerate(parsed_chapters)
            ])

            # 更新小说的总章节数和状态
            await novel.update_from_dict(
                {
                    "total_chapters": len(parsed_chapters),
                }
            )
            await novel.save(update_fields=["total_chapters", "updated_at"])
            if len(parsed_chapters) > 1 and novel.workflow_kind == 'script':
                from models.story_memory import StoryMemoryProject
                await StoryMemoryProject.get_or_create(novel_id=novel_id, using_db=connection)
                if ctx is not None:
                    from services.story_memory.automatic import queue_memory
                    await queue_memory(novel_id, None, ctx, model_id=assistant_model_config_id)
        return novel

    @staticmethod
    def _parse_chapters(content: str, *, screenplay: bool = False):
        """识别章节并做质量校验（纯 CPU，供线程池调用）。"""
        novel_text = NovelText.from_string(content)
        parsed_chapters = RegexChapterRecognitionStrategy().recognize(novel_text)

        try:
            validate_chapter_split(content, parsed_chapters, require_multiple_for_long=not screenplay)
        except ChapterSplitError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error

        # 短篇无章节标记时仍可作为单章；长篇会在上面的质量校验中被拒绝。
        if not parsed_chapters:
            parsed_chapters = [
                type(
                    "ParsedChapterResult",
                    (),
                    {
                        "title": "第一章",
                        "content": content,
                        "start_index": 0,
                        "end_index": len(content),
                        "confidence": 1.0,
                    },
                )()
            ]
        return parsed_chapters

    async def analyze(
        self,
        novel_id: int,
        team_id: int | None = None,
        user_id: int | None = None,
        include_cover: bool = True,
        cover_model_config_id: int | None = None,
        *,
        cover_only: bool = False,
        assistant_model_config_id: int | None = None,
        skill_id: int | None = None,
    ) -> AiTask:
        """提交 Agent 项目分析任务，模型密钥始终只从本地配置读取。"""
        novel = await self.get(novel_id)
        if cover_only and cover_model_config_id is None:
            raise HTTPException(422, detail=localized_message("请选择生图模型"))
        if not cover_only and not (novel.content or "").strip() and not await Chapter.filter(novel_id=novel_id).exclude(
            screenplay__isnull=True).exclude(screenplay="").exists():
            raise HTTPException(status_code=400, detail=localized_message('项目没有可分析的书稿内容'))

        include_cover = include_cover and cover_model_config_id is not None
        if include_cover:
            await ai_model_config_controller.get_active(
                AiTaskTypeEnum.reference_image, cover_model_config_id, team_id=team_id,
            )
        prompt_language = await general_config_controller.get_prompt_language()
        await ai_task_executor.cleanup_stale_tasks(AiTaskTypeEnum.project_analysis)

        params = {
            "novel_id": novel_id,
            "resolution": "1K",
            "include_cover": include_cover,
            "background_media": True,
            "assistant_model_config_id": assistant_model_config_id,
            **({"operation": "project_cover"} if cover_only else {}),
            **({"cover_model_config_id": cover_model_config_id} if include_cover else {}),
            "prompt_language": prompt_language,
        }
        if team_id is not None:
            params["team_id"] = team_id
        if user_id is not None:
            params["user_id"] = user_id
        from services.creation_agent.strict_text import prepare_text_workflow
        if cover_only:
            from services.media_tasks import prepare_media_task
            params = await prepare_media_task(params)
        else:
            params = await prepare_text_workflow(params, 'story', skill_id)
        from services.creation_objects import project_write
        async with project_write(novel_id) as connection:
            from services.creation_agent.submissions import previous_submission, bind_submission
            previous = await previous_submission(5, {**params, "team_id": team_id, "user_id": user_id}, connection)
            if previous:
                return previous
            for existing in await AiTask.filter(task_type=AiTaskTypeEnum.project_analysis.value, status__in=[1,2,6]).using_db(connection):
                if (existing.request_params.get('operation') in {None, 'story', 'project_cover'}
                    and existing.request_params.get('novel_id') == novel_id
                    and (existing.request_params.get('operation') == 'project_cover') == cover_only):
                    if assistant_model_config_id is not None and existing.request_params.get('assistant_model_config_id') != assistant_model_config_id:
                        raise HTTPException(409, localized_message('已有分析任务正在运行，请等待完成后再切换分析模型'))
                    if not cover_only and existing.request_params.get('creative_method') != params['creative_method']:
                        raise HTTPException(409, localized_message('已有任务正在运行，请等待完成后再切换技能'))
                    if (existing.request_params.get('cover_model_config_id') != params.get('cover_model_config_id')
                            or existing.request_params.get('operation') != params.get('operation')):
                        raise HTTPException(409, localized_message('项目已有分析任务，请等待完成后再调整封面模型'))
                    return await bind_submission(existing, {**params, "team_id": team_id, "user_id": user_id})
            return await ai_task_executor.submit(AiTaskTypeEnum.project_analysis, params, db_connection=connection)

    async def latest_analysis(self, novel_id: int) -> AiTask | None:
        await self.get(novel_id)
        tasks = await AiTask.filter(
            task_type=AiTaskTypeEnum.project_analysis.value,
        ).order_by("-created_at")
        from services.project_analysis.results import expose_saved_analysis
        return await expose_saved_analysis(next(
            (task for task in tasks if task.request_params.get("novel_id") == novel_id
             and task.request_params.get("operation") in {None, 'story'}),
            None,
        ))


novel_controller = NovelController()
