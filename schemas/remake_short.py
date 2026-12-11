"""Compact wire format for shots of one short source. The saved format is RemakeShot."""
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from typing import Annotated, ClassVar

from schemas.agent_workflow import RemakeReference, RemakeShot

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class ShotLook(BaseModel):
    model_config = ConfigDict(extra="forbid")
    visual_style: Text = Field(
        description="摄影纪实/影视语言与表演质感基调；严禁描写具体人物的外貌服饰、头饰或特定衣料材质"
    )
    format_and_look: Text
    lenses_and_filtration: Text
    lighting_and_atmosphere: Text
    grade_and_palette: Text = Field(
        description="画面整体高光、中间调、暗部的光影冷暖倾向；严禁列举任何角色的服装/帽子头巾颜色或原片建筑/道具固有色块"
    )
    effect_restrictions: list[str]


class ShortShot(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sequence: int = Field(ge=1)
    look: int = Field(ge=1, description="1-based index in looks")
    description: Text = Field(
        description="概括本镜故事节拍、出镜 @角色名 调度顺序与戏剧冲突，不写角色外貌服装或帽子头饰"
    )
    shot_size_and_camera: Text
    time_setting: Text
    environment: Text = Field(
        description="引用 @场景名 交代本镜光线明暗层次与环境气氛，不写死原片墙皮瓦片等建筑材质颜色，以免与替换后的新场景冲突"
    )
    spatial_relationships: Text = Field(
        description="各 @角色名、@道具名 在 @场景名 中的前后左右相对站位、身体朝向与视线锁定关系，不描写外观服饰"
    )
    visual_prose: Text = Field(
        description="仅描写本镜 0s 首格这一个静态画面的景别构图、焦点及在场 @角色名 / @道具名 的初始动作姿态；严禁出现“随后切、再切、接着”等后续切镜过程（后续切镜一律写入 actions），严禁描写角色的衣服颜色款式、帽子头巾发型、袖口材质或肤色皱纹"
    )
    actions: list[Text] = Field(min_length=1)
    camera_movement: Text
    sound_design: Text
    narration: list[str] = Field(
        default_factory=list,
        description="镜头内旁白与人物内心 OS；每项必须严格以原片绝对起止秒数开头，写成 '<起秒>s-<止秒>s: @说话者（语气）：旁白正文'，时间后和说话者后都必须有冒号；无旁白时返回 []",
    )
    dialogue: list[str] = Field(
        default_factory=list,
        description="镜头内人物同期台词；每项必须严格以原片绝对起止秒数开头（对齐 heard_utterances 秒数），写成 '<起秒>s-<止秒>s: @角色名（语气/语速）：台词原文'，时间后和角色名后都必须有冒号；无台词时返回 []",
    )
    transition: Text = Field(
        description="末格收尾构图及 @角色名 / @道具名 的最终动作姿态与表情眼神；严禁描写衣服、帽子头巾、发型或外貌特征"
    )
    asset_refs: list[RemakeReference]


class RemakeShortStoryboard(BaseModel):
    shot_type: ClassVar[type[RemakeShot]] = RemakeShot
    model_config = ConfigDict(extra="forbid")
    looks: list[ShotLook] = Field(min_length=1)
    shots: list[ShortShot] = Field(min_length=1)

    def materialize(self, intervals):
        expected = {item["sequence"]: item for item in intervals}
        indices = [shot.sequence for shot in self.shots]
        if len(indices) != len(expected) or set(indices) != set(expected):
            raise ValueError("Shot numbers do not match the source intervals")
        result = {}
        for shot in self.shots:
            if shot.look > len(self.looks):
                raise ValueError("Unknown shot look")
            span = expected[shot.sequence]
            value = self.shot_type.model_validate({
                **self.looks[shot.look - 1].model_dump(), **shot.model_dump(exclude={"look"}),
                "duration": f"{span['output_seconds']}s" if "output_seconds" in span else f"{span['end_seconds'] - span['start_seconds']:.6f}s",
            })
            if len({ref.asset_id for ref in value.asset_refs}) != len(value.asset_refs):
                raise ValueError("Shot-local asset IDs must be unique")
            result[shot.sequence] = value.model_dump(mode="json")
        return result
