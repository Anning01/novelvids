"""团队可复用自定义视觉风格模型。"""

from tortoise import fields

from models._base import AbstractBaseModel


class CustomVisualStyle(AbstractBaseModel):
    team_id = fields.IntField(default=0, db_index=True, description="所属团队ID；无鉴权模式为0")
    created_by = fields.IntField(null=True, description="创建人用户ID")
    name = fields.CharField(max_length=64, description="自定义风格名称")
    image_prompt = fields.TextField(description="生图视觉风格提示词")
    video_prompt = fields.TextField(default="", description="生视频运动与镜头风格提示词；为空时复用生图提示词")
    cover_url = fields.CharField(max_length=500, default="", description="风格卡片封面图地址")
    feature_image_urls = fields.JSONField(default=list, description="悬停示例图片地址列表（最多3张）")

    class Meta:
        table = "custom_visual_styles"
