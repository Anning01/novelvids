from tortoise import fields

from models._base import AbstractBaseModel
from utils.enums import TaskStatusEnum


class DramaDubbingTask(AbstractBaseModel):
    """短剧出海（智能短剧多语言翻译与配音）任务记录。"""

    id = fields.UUIDField(primary_key=True, description="任务ID")
    status = fields.IntField(
        default=TaskStatusEnum.pending.value,
        db_index=True,
        description="任务状态",
    )
    stage = fields.CharField(
        max_length=32,
        default="queued",
        description="当前处理阶段",
    )
    progress = fields.IntField(default=0, description="任务进度 0-100")
    novel_id = fields.IntField(null=True, db_index=True, description="关联项目 ID（本地上传为空）")
    novel_name = fields.CharField(max_length=255, null=True, description="项目名称快照")
    chapter_id = fields.IntField(null=True, db_index=True, description="关联剧集章节 ID")
    episode_number = fields.IntField(null=True, description="剧集序号")
    episode_title = fields.CharField(max_length=255, null=True, description="剧集标题快照")
    source_filename = fields.CharField(max_length=255, description="原始文件名")
    source_media_ref = fields.CharField(max_length=500, description="源视频媒体引用")
    source_poster_ref = fields.CharField(max_length=500, null=True, description="源视频封面引用")
    source_size_bytes = fields.BigIntField(default=0, description="源视频大小（字节）")
    source_duration_seconds = fields.FloatField(default=0, description="源视频时长（秒）")
    source_width = fields.IntField(default=0, description="源视频宽度")
    source_height = fields.IntField(default=0, description="源视频高度")
    target_language = fields.CharField(max_length=24, db_index=True, description="目标语言代码")
    mode = fields.CharField(max_length=24, default="auto", description="配音模式：auto / custom_subtitle")
    dialogue_enhancement = fields.CharField(max_length=16, default="medium", description="人声增强档位")
    output_format = fields.CharField(max_length=16, default="wav", description="输出音轨编码格式")
    sample_rate = fields.IntField(default=44100, description="输出音频采样率")
    custom_subtitle_ref = fields.CharField(max_length=500, null=True, description="自定义目标语种 SRT 字幕引用")
    glossaries = fields.JSONField(null=True, description="术语词与热词列表")
    include_options = fields.JSONField(null=True, description="请求输出的附加产物配置")
    result_video_ref = fields.CharField(max_length=500, null=True, description="译制成片视频引用")
    result_video_size_bytes = fields.BigIntField(null=True, description="译制成片视频大小")
    result_audio_ref = fields.CharField(max_length=500, null=True, description="独立译制配音音轨引用")
    result_subtitle_ref = fields.CharField(max_length=500, null=True, description="目标语言 SRT 字幕引用")
    result_subtitle_jsonl_ref = fields.CharField(max_length=500, null=True, description="目标语言 JSONL 字幕引用")
    result_source_subtitle_ref = fields.CharField(max_length=500, null=True, description="源语言 SRT 字幕引用")
    result_source_subtitle_jsonl_ref = fields.CharField(max_length=500, null=True, description="源语言 JSONL 字幕引用")
    model_config_id = fields.IntField(null=True, description="使用的模型配置 ID")
    model_name = fields.CharField(max_length=100, null=True, description="模型名称快照")
    provider_task_id = fields.CharField(max_length=255, null=True, description="上游任务 ID")
    ai_task_id = fields.UUIDField(null=True, db_index=True, description="关联 AiTask ID")
    actual_duration_ms = fields.IntField(null=True, description="上游返回计费音频毫秒数")
    estimated_cost = fields.DecimalField(
        max_digits=18,
        decimal_places=6,
        default=0,
        description="预估费用（元）",
    )
    actual_cost = fields.DecimalField(
        max_digits=18,
        decimal_places=6,
        null=True,
        description="实际结算费用（元）",
    )
    pricing_snapshot = fields.JSONField(null=True, description="定价快照")
    error_message = fields.TextField(null=True, description="失败原因")
    team_id = fields.IntField(null=True, db_index=True, description="所属团队")
    user_id = fields.IntField(null=True, db_index=True, description="创建人")
    finished_at = fields.DatetimeField(null=True, description="完成时间")

    class Meta:
        table = "drama_dubbing_tasks"
        table_description = "短剧出海多语言翻译配音任务表"
