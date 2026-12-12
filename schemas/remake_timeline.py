"""New jobs return the text to save, with source times for display in the editor."""
from pydantic import BaseModel, ConfigDict, Field

from schemas.remake_motion import RemakeShot as MotionShot, ShortMotionShot
from schemas.remake_short import RemakeShortStoryboard as BaseBatch, Text


class TimedAction(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    start: float = Field(ge=0)
    end: float = Field(ge=0)
    text: Text = Field(
        description="该时间段内 @角色名 的肢体动作、与 @道具名 的交互状态变化、面部表情眼神及镜内机位切换；严禁描写角色的衣服颜色款式、帽子头巾发型、袖口布料、肤色皱纹或道具固有配色"
    )


class RemakeShot(MotionShot):
    actions: list[TimedAction] = Field(min_length=1)


class ShortTimelineShot(ShortMotionShot):
    actions: list[TimedAction] = Field(min_length=1)


class RemakeShortStoryboard(BaseBatch):
    shot_type = RemakeShot
    shots: list[ShortTimelineShot] = Field(min_length=1)
