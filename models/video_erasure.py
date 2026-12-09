from tortoise import fields

from models._base import AbstractBaseModel
from utils.enums import TaskStatusEnum


class VideoErasureTask(AbstractBaseModel):
    """AI 去水印 / AI 去字幕任务记录。"""

    id = fields.UUIDField(primary_key=True, description="任务ID")
    kind = fields.CharField(
        max_length=24,
        db_index=True,
        description="处理类型：remove_watermark / remove_subtitles",
    )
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
    source_filename = fields.CharField(max_length=255, description="原始文件名")
    source_media_ref = fields.CharField(max_length=500, description="原视频媒体引用")
    source_size_bytes = fields.BigIntField(default=0, description="原视频大小（字节）")
    source_duration_seconds = fields.FloatField(default=0, description="原视频时长（秒）")
    source_width = fields.IntField(default=0, description="原视频宽度")
    source_height = fields.IntField(default=0, description="原视频高度")
    result_media_ref = fields.CharField(max_length=500, null=True, description="结果视频媒体引用")
    result_size_bytes = fields.BigIntField(null=True, description="结果视频大小（字节）")
    model_config_id = fields.IntField(null=True, description="使用的模型配置 ID")
    model_name = fields.CharField(max_length=100, null=True, description="模型名称快照")
    provider_task_id = fields.CharField(max_length=255, null=True, description="上游任务 ID")
    ai_task_id = fields.UUIDField(null=True, db_index=True, description="关联 AiTask ID")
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
    params = fields.JSONField(null=True, description="视频擦除区域与时间段参数")
    error_message = fields.TextField(null=True, description="失败原因")
    team_id = fields.IntField(null=True, db_index=True, description="所属团队")
    user_id = fields.IntField(null=True, db_index=True, description="创建人")
    finished_at = fields.DatetimeField(null=True, description="完成时间")

    class Meta:
        table = "video_erasure_tasks"
        table_description = "AI 去水印与去字幕任务表"
