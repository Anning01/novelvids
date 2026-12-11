"""重制 v6 对齐「短剧制作」严格资产协议的结构化 Schema（含必填视觉维度与角色多变装衍生形态）。"""

from __future__ import annotations

import json
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, create_model

from schemas.agent_workflow import CastAppearance, RemakeAssets


def _strict_fields_model(model_name: str, field_names: list[str], doc: str) -> type[BaseModel]:
    definitions: dict[str, Any] = {
        name: (str, Field(min_length=1, description=f"{name}（必填具体视觉设计结论，禁止填未知或留空）"))
        for name in field_names
    }
    return create_model(
        model_name,
        __config__=ConfigDict(extra="forbid"),
        __doc__=doc,
        **definitions,
    )


def build_v6_remake_asset_schema(snapshot: Any, language: str = "zh") -> type[RemakeAssets]:
    """根据当前 asset_contract.json 构建与短剧制作一致的严格资产提取契约，类名保持 RemakeTimedAssets 以兼容持久化凭据。"""
    lang_key = "en" if language == "en" else "zh"
    contracts = json.loads(snapshot.read("asset_contract")).get(lang_key, {})
    person_fields = list(contracts.get("person", {}).get("fields") or [])
    group_fields = list(contracts.get("group", {}).get("fields") or [])
    item_fields = list(contracts.get("item", {}).get("fields") or [])

    PersonFields = _strict_fields_model(
        "PersonVisualFields",
        person_fields,
        "单人或动物必填的 14 项标准视觉设定维度",
    )
    GroupFields = _strict_fields_model(
        "GroupVisualFields",
        group_fields,
        "群像必填的 15 项标准视觉设定维度",
    )
    PropFields = _strict_fields_model(
        "PropVisualFields",
        item_fields,
        "道具必填的 8 项标准单体静物设定维度",
    )

    class StrictCharacterVariant(BaseModel):
        model_config = ConfigDict(extra="forbid")
        name: str = Field(
            min_length=1,
            max_length=100,
            description="变装/衍生形态名称（如“樵夫形态”“白衣书生形态”，不含角色名前缀与 # 号）",
        )
        description: str = Field(
            min_length=1,
            max_length=2_000,
            description="该变装形态的剧情阶段与适用情境一句话简介（存入形态描述框，非生图提示词）",
        )
        change_reason: str = Field(
            min_length=1,
            max_length=1_000,
            description="原片中发生此次换装或造型变化的时间与画面依据",
        )
        design: str = Field(
            min_length=1,
            max_length=50_000,
            description="该变装形态的完整角色三视图生图设计正文：融合项目统一渲染画风，严格保持与主形象完全一致的脸型五官、骨相肤色、身高体型与年龄，仅替换为本形态的发型头饰、上下装、鞋履与穿戴配饰；自然站立、双手空手自然下垂，不含任何手持武器或道具",
        )
        visual_fields: PersonFields  # type: ignore[valid-type]
        appearances: list[CastAppearance] = Field(
            min_length=1,
            description="该变装形态在原片中实际出镜的时间区间列表",
        )

    class StrictSingleCharacter(BaseModel):
        model_config = ConfigDict(extra="forbid")
        name: str = Field(
            min_length=1,
            max_length=255,
            description="纯角色标准名称（如“男主”“红衣女子”“白狐”，严禁包含 # 号或剧情化身备注）",
        )
        label: Literal["人物", "动物"] = "人物"
        description: str = Field(
            min_length=1,
            max_length=2_000,
            description="简短的角色身份与本集剧情定位简介（1~2 句话，存入角色描述框，非生图提示词）",
        )
        design: str = Field(
            min_length=1,
            max_length=50_000,
            description="角色主形象（第 1 套主服装）的详尽正向视觉生图设计正文：融合项目统一渲染画风质感，详写年龄气质、骨相脸型、眉眼鼻唇、肤色肌理、发型发质与头饰、身高体态肌肉比例，以及第 1 套主装束的上下装、鞋履与穿戴配饰的材质、配色、剪裁与磨损细节；角色自然站立、双手空手放松下垂，严禁把多套服装塞入同一段，严禁包含任何手持武器或独立道具",
        )
        visual_fields: PersonFields  # type: ignore[valid-type]
        appearances: list[CastAppearance] = Field(
            min_length=1,
            description="主形象装束在原片中实际出镜或发声的时间区间列表",
        )
        variants: list[StrictCharacterVariant] = Field(
            default_factory=list,
            description="同一角色在本片中的其他换装/变装衍生形态列表：全片仅 1 套服装时必须为空数组 []；若角色在片中换过 N 套不同服装（如 4 套形态），主形象写第 1 套，此处依次列出其余 N-1 套变装版本（共形成 N 个完整服装版本）",
        )

    class StrictGroupCharacter(BaseModel):
        model_config = ConfigDict(extra="forbid")
        name: str = Field(min_length=1, max_length=255, description="群像标准名称（不含 # 号）")
        label: Literal["群像"] = "群像"
        description: str = Field(
            min_length=1,
            max_length=2_000,
            description="简短的群像身份与本集剧情定位简介",
        )
        design: str = Field(
            min_length=1,
            max_length=50_000,
            description="群像关系参考图的详尽正向视觉生图设计正文：融合项目统一渲染画风，写清人数规模、年龄性别构成、共同气质与个体面容高矮差异、统一服饰材质配色；空手站立不持独立道具",
        )
        visual_fields: GroupFields  # type: ignore[valid-type]
        appearances: list[CastAppearance] = Field(min_length=1)
        variants: list[StrictCharacterVariant] = Field(default_factory=list)

    class StrictTimedScene(BaseModel):
        model_config = ConfigDict(extra="forbid")
        name: str = Field(min_length=1, max_length=255, description="场景标准名称")
        description: str = Field(
            min_length=1,
            max_length=2_000,
            description="简短的场景剧情定位说明（1~2 句话，存入场景描述框，非生图提示词）",
        )
        design: str = Field(
            min_length=1,
            max_length=50_000,
            description="详尽连贯的空场景正向生图设计正文（与短剧制作一致，不拆杂乱标签）：融合项目统一渲染画风质感；交代时代地域建筑风格、室内/室外空间尺度、主轴与延伸方向；按近景、中景、远景分层描述地形、建筑结构与固定陈设的前后左右具体方位、距离比例、数量与连接关系；写清材质配色、表面肌理、稳定光源方向色温与天气氛围；全程只写静态无人空环境，不含任何人物、动物、可移动道具或爆炸烟雾",
        )
        appearances: list[CastAppearance] = Field(
            min_length=1,
            description="该场景在原片中实际入画的时间区间列表",
        )

    class StrictTimedProp(BaseModel):
        model_config = ConfigDict(extra="forbid")
        name: str = Field(min_length=1, max_length=255, description="道具标准名称")
        description: str = Field(
            min_length=1,
            max_length=2_000,
            description="简短的道具剧情用途说明（1~2 句话，存入道具描述框，非生图提示词）",
        )
        design: str = Field(
            min_length=1,
            max_length=50_000,
            description="正向纯粹的单件道具静物生图设计正文：融合项目统一渲染画风与材质精度，详写器物品类、整体立体轮廓、具体尺寸比例、材质配色、部件结构连接、表面纹理磨损与本体固有文字/识别特征；只正向描述静置在浅灰白无缝背景上的道具本体，不含任何人物、手部、握持动作、火光硝烟、剧情环境或负向解释性语句",
        )
        visual_fields: PropFields  # type: ignore[valid-type]
        appearances: list[CastAppearance] = Field(
            min_length=1,
            description="该道具在原片中实际入画的时间区间列表",
        )

    class StrictRemakeTimedAssets(RemakeAssets):
        model_config = ConfigDict(extra="forbid")
        characters: list[StrictSingleCharacter | StrictGroupCharacter] = Field(  # type: ignore[assignment]
            max_length=100,
            description="全集出镜人物、动物与群像（主形象 + 同一角色多套换装写入 variants）",
        )
        scenes: list[StrictTimedScene] = Field(  # type: ignore[assignment]
            max_length=100,
            description="全集出镜空场景环境设定",
        )
        objects: list[StrictTimedProp] = Field(  # type: ignore[assignment]
            max_length=100,
            description="全集出镜独立道具单体静物设定",
        )

    StrictRemakeTimedAssets.__name__ = "RemakeTimedAssets"
    return StrictRemakeTimedAssets
