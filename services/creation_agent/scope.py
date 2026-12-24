"""Frozen run scope, independent of the model's proposed tool arguments."""

from utils.messages import localized_message

from models.asset import Asset
from models.asset_variant import AssetVariant
from models.novel import Novel
from models.scene import Scene
from models.chapter import Chapter
from schemas.creation_agent import AgentRunRequest
from services.creation_objects import CreationObjects


class CreationWriteScope:
    def __init__(self, novel_id: int, request: AgentRunRequest):
        self.novel_id = novel_id
        self.request = request.model_copy(deep=True)
        self.selected = frozenset((t.kind, t.id) for t in request.targets)
        self.focused = frozenset((t.kind, t.id) for t in getattr(request, 'focus_targets', ()))

    def writable(self):
        if self.request.write_scope == 'read_only':
            raise ValueError(localized_message('本轮为只读查询，不能写入'))

    def can_manage_project(self):
        self.writable()
        if self.selected or self.request.write_scope == 'selected':
            raise ValueError(localized_message('当前为指定对象范围；新建分集或修改全项目设定请切换到「全项目」范围'))
        if self.request.write_scope != 'project' and self.request.chapter_id is not None:
            raise ValueError(localized_message('新建其他分集或修改全项目设定请将操作范围切换为「全项目」'))

    def bind_created_chapter(self, chapter_id: int) -> None:
        if self.request.chapter_id is None:
            self.request.chapter_id = chapter_id

    async def missing_chapter_message(self, *, plural: bool = False) -> str:
        head = localized_message('请指定不重复的适用章节') if plural else localized_message('请先指定要操作的章节')
        rows = await Chapter.filter(novel_id=self.novel_id).order_by('number', 'id').values('id', 'number', 'name')
        if not rows:
            return f"{head}（当前项目尚无分集，请先调用 create_episode 新建分集）"
        hint = '、'.join(f"第{row['number']}集（{row['name']}，chapter_id={row['id']}）" for row in rows[:20])
        return f"{head}（当前项目可选分集：{hint}）"

    async def chapter(self, chapter_id: int | None):
        self.writable()
        chapter_id = chapter_id or self.request.chapter_id
        if chapter_id is None:
            raise ValueError(await self.missing_chapter_message(plural=False))
        chapter = await CreationObjects(self.novel_id).chapter(chapter_id)
        if self.request.write_scope != 'project' and chapter.id != self.request.chapter_id:
            raise ValueError(localized_message('目标章节超出本轮授权范围'))
        return chapter

    async def target(self, kind: str, target, *, new: bool = False):
        self.writable()
        if new:
            return
        if isinstance(target, Novel):
            self.can_manage_project()
            return
        if self.selected:
            if (kind, target.id) not in self.selected:
                raise ValueError(localized_message('目标不在本轮指定的对象范围内'))
            return
        if self.request.write_scope == 'selected':
            raise ValueError(localized_message('本轮没有指定可修改对象'))
        if self.request.write_scope == 'project':
            return
        chapter = await self.chapter(self.request.chapter_id)
        if isinstance(target, Chapter):
            if target.id != chapter.id:
                raise ValueError(localized_message('目标章节超出本轮授权范围'))
        elif isinstance(target, Scene):
            if target.chapter_id != chapter.id:
                raise ValueError(localized_message('目标分镜不在本轮章节范围内'))
        elif isinstance(target, Asset):
            is_focused = ('asset', target.id) in self.focused
            belongs = chapter.number in (target.source_chapters or []) or await Scene.filter(
                chapter_id=chapter.id, assets__id=target.id).exists()
            if not belongs and not (is_focused and (target.is_global or not target.source_chapters)):
                raise ValueError(localized_message('目标设定不在本轮章节范围内'))
            if not is_focused:
                other_uses = await Scene.filter(assets__id=target.id).exclude(chapter_id=chapter.id).exists()
                if target.is_global or other_uses or set(target.source_chapters or []) - {chapter.number}:
                    raise ValueError(localized_message('这是跨章共享设定，当前「当前章」范围禁止修改其全局名称或基础设定（请勿重复重试 update_setting；如需全剧统一修改请告知用户切换到「全项目」范围，若仅改本章外观请创建或编辑本章形态）'))
        elif isinstance(target, AssetVariant):
            if ('variant', target.id) in self.focused:
                if target.chapter_numbers and chapter.number not in target.chapter_numbers:
                    raise ValueError(localized_message('该形态适用范围超出本章；请指定该形态或使用本章形态'))
            elif chapter.number not in (target.chapter_numbers or []) or set(target.chapter_numbers or []) - {chapter.number}:
                raise ValueError(localized_message('该形态适用范围超出本章；请指定该形态或使用本章形态'))

    async def creation(self, *, kind: str, chapter_ids: list[int], parent_id: int | None = None, anchor_id: int | None = None):
        self.writable()
        for chapter_id in chapter_ids:
            await self.chapter(chapter_id)
        if self.selected or self.request.write_scope == 'selected':
            if kind == 'variant':
                allowed = ('asset', parent_id) in self.selected
            elif kind == 'scene':
                if ('scene', anchor_id) in self.selected:
                    allowed = True
                elif anchor_id == 0 and chapter_ids:
                    first_scene = await Scene.filter(chapter_id=chapter_ids[0]).order_by('sequence', 'id').only('id').first()
                    allowed = bool(first_scene and ('scene', first_scene.id) in self.selected)
                else:
                    allowed = False
            else:
                allowed = False
            if not allowed:
                raise ValueError(localized_message('新增对象超出指定对象范围；请使用本章范围，或为指定角色创建形态、在指定分镜后插入'))
