from enum import IntEnum, StrEnum
from typing import TypeVar

T = TypeVar("T")


def enum_description(enum_cls: type[T]) -> type[T]:
    """生成枚举描述（值=昵称）"""
    enum_cls.__doc__ = ", ".join([f"{m.value}={m.nickname}" for m in enum_cls])
    return enum_cls


class NicknameIntEnum(IntEnum):
    """Enum with nickname and description."""

    def __new__(cls, value, nickname):
        obj = int.__new__(cls, value)
        obj._value_ = value
        obj.nickname = nickname
        return obj

    @classmethod
    def values(cls):
        return [member.value for member in cls.__members__.values()]


class NicknameStrEnum(StrEnum):
    """Enum with nickname and description."""

    def __new__(cls, value, nickname):
        obj = str.__new__(cls, value)
        obj._value_ = value
        obj.nickname = nickname
        return obj


@enum_description
class TaskStatusEnum(NicknameIntEnum):
    pending = 1, "待处理"
    running = 2, "处理中"
    completed = 3, "已完成"
    failed = 4, "处理失败"
    cancelled = 5, "已取消"
    queued = 6, "队列中"


@enum_description
class AssetTypeEnum(NicknameIntEnum):
    """资产类型。"""

    person = 1, "人物"
    scene = 2, "场景"
    item = 3, "物品"
    product = 4, "商品"
    style = 5, "风格"

@enum_description
class ImageSourceEnum(NicknameIntEnum):
    """图片来源。"""

    ai = 1, "AI 生成"
    upload = 2, "用户上传"

@enum_description
class WorkflowStatus(NicknameIntEnum):
    """小说工作流状态 - 状态机。

    工作流顺序：
    draft -> chapters_extracted -> characters_extracted -> storyboard_ready -> generating -> completed

    状态转换规则：
    - draft: 初始状态，小说刚上传
    - chapters_extracted: 章节已提取（需要 total_chapters > 0）
    - characters_extracted: 角色已提取（需要有 characters）
    - storyboard_ready: 分镜已就绪（需要有 scenes）
    - generating: 正在生成视频
    - completed: 全部完成
    """

    draft = 1, "草稿 - 刚上传"
    chapters_extracted = 2, "已分章"
    characters_extracted = 3, "已提取角色"
    storyboard_ready = 4, "分镜就绪"
    generating = 5, "生成中"
    completed = 6, "已完成"

    @classmethod
    def get_order(cls) -> list["WorkflowStatus"]:
        """获取工作流顺序。"""
        return [
            cls.draft,
            cls.chapters_extracted,
            cls.characters_extracted,
            cls.storyboard_ready,
            cls.generating,
            cls.completed,
        ]

    def can_transition_to(self, target: "WorkflowStatus") -> bool:
        """检查是否可以转换到目标状态。"""
        order = self.get_order()
        current_idx = order.index(self)
        target_idx = order.index(target)
        # 只能向前进一步，或者保持原状态
        return target_idx == current_idx or target_idx == current_idx + 1

    def get_next(self) -> "WorkflowStatus | None":
        """获取下一个状态。"""
        order = self.get_order()
        current_idx = order.index(self)
        if current_idx < len(order) - 1:
            return order[current_idx + 1]
        return None


@enum_description
class AiTaskTypeEnum(NicknameIntEnum):
    """AI 任务类型。"""

    extraction = 1, "提取任务"
    reference_image = 2, "生成参考图"
    storyboard = 3, "生成分镜"
    video = 4, "生成视频"
    project_analysis = 5, "项目分析"
    remake_decomposition = 6, "重制"
    creation_agent = 7, "创作助手"
    video_enhancement = 8, "视频画质增强"
    audio_recognition = 9, "语音识别"
    screenplay = 10, "生成本集剧本"
    prompt_optimization = 11, "模型提示词优化"
    voice_design = 12, "音色设计"
    watermark_removal = 13, "AI去水印"
    subtitle_removal = 14, "AI去字幕"
    audio_enhancement = 15, "音频质感增强"
    drama_dubbing = 16, "短剧出海翻译"


@enum_description
class VideoModelTypeEnum(NicknameIntEnum):
    """历史视频供应商类型，仅用于兼容已有视频记录。"""
    viduq2 = 1, "Viduq2"
    sora2 = 2, "Sora2"
    seedance = 3, "Seedance/即梦"
    veo3 = 4, "Veo3"
    minimax = 5, "MiniMax"
    wan = 6, "Wan/万相"
    muse = 7, "Muse"
    grok = 8, "Grok Imagine"
    platform_video = 9, "平台视频"


@enum_description
class VideoGenerationModelTypeEnum(NicknameStrEnum):
    """后台允许配置的视频生成模型类型。"""

    seedance_2 = "seedance_2", "Doubao Seedance 2.0"
    seedance_2_fast = "seedance_2_fast", "Doubao Seedance 2.0 Fast"
    seedance_2_mini = "seedance_2_mini", "Doubao Seedance 2.0 Mini"
    seedance_2_5 = "seedance_2_5", "Doubao Seedance 2.5"
    seedance_2_5_flash = "seedance_2_5_flash", "Doubao Seedance 2.5 Flash"
    minimax_h3 = "minimax_h3", "MiniMax H3"
    minimax_h3_autodl = "minimax_h3_autodl", "MiniMax H3 · AutoDL"
    guangying_100 = "guangying_100", "光影 gy-model-100"
    wan_3 = "wan_3", "Wan 3.0"
    happywan = "happywan", "HappyWan"


@enum_description
class ImageModelTypeEnum(NicknameStrEnum):
    """后台允许启用的生图模型类型。"""

    seedream_5_lite = "seedream_5_lite", "Doubao Seedream 5.0 Lite"
    seedream_5_5 = "seedream_5_5", "Doubao Seedream 5.5"
    seedream_5_pro = "seedream_5_pro", "Doubao Seedream 5.0 Pro"
    seedream_5_flash = "seedream_5_flash", "Doubao Seedream 5.0 Flash"
    gpt_image_1_5 = "gpt_image_1_5", "GPT Image 1.5"
    gpt_image_2 = "gpt_image_2", "GPT Image 2"
    gpt_image_2_5 = "gpt_image_2_5", "GPT Image 2.5"
    gpt_image_2_6 = "gpt_image_2_6", "GPT Image 2.6"
    gpt_image_2_6_sunburst = "gpt_image_2_6_sunburst", "GPT Image 2.6 Sunburst"
    gpt_image_2_6_flare = "gpt_image_2_6_flare", "GPT Image 2.6 Flare"


@enum_description
class TeamRoleEnum(NicknameStrEnum):
    """团队成员角色。仅 AUTH_ENABLED=true 时生效。"""

    admin = "admin", "团队管理员"
    creator = "creator", "创作者"
    viewer = "viewer", "查看者"


@enum_description
class UserStatusEnum(NicknameIntEnum):
    """用户账号状态。仅 AUTH_ENABLED=true 时生效。"""

    disabled = 0, "已停用"
    active = 1, "正常"
