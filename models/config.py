from tortoise import fields

from models._base import AbstractBaseModel
from utils.enums import AiTaskTypeEnum
from utils.image_protocol import ImageApiProtocol


class AiModelConfig(AbstractBaseModel):
    """AI 模型配置表 - 每种任务类型可配置并同时启用多个。"""

    task_type = fields.IntField(
        db_index=True,
        description="主任务类型（兼容旧数据）",
    )
    task_types = fields.JSONField(
        default=list,
        description="模型支持的任务类型列表",
    )
    name = fields.CharField(
        max_length=100,
        description="配置名称，如 deepseek-v3、gpt-4o",
    )
    base_url = fields.CharField(
        max_length=500,
        description="API 地址",
    )
    api_key = fields.CharField(
        max_length=500,
        description="API Key",
    )
    model = fields.CharField(
        max_length=200,
        description="模型名称",
    )
    api_protocol = fields.CharField(
        max_length=40,
        default=ImageApiProtocol.openai_compatible.value,
        description="接口协议，生图任务用于选择供应商请求适配器",
    )
    image_model_type = fields.CharField(
        max_length=40,
        null=True,
        description="生图模型能力类型；非生图配置留空",
    )
    video_model_type = fields.CharField(
        max_length=40,
        null=True,
        description="视频生成模型能力类型；非视频配置留空",
    )
    is_active = fields.BooleanField(
        default=False,
        db_index=True,
        description="是否启用",
    )
    is_default = fields.BooleanField(
        default=False,
        db_index=True,
        description="是否为所属任务类型的默认优先模型",
    )
    local_enabled = fields.BooleanField(default=True, description="平台同步模型的本地启用选择，不受目录同步覆盖")
    group_id = fields.IntField(null=True, db_index=True, description="所属平台分组 ID")
    group_key = fields.CharField(max_length=64, default="default", db_index=True, description="所属分组唯一键")
    group_name = fields.CharField(max_length=120, null=True, description="所属分组显示名称")
    group_multiplier = fields.FloatField(null=True, description="所属分组倍率")
    group_description = fields.TextField(null=True, description="所属分组价格与特性说明")
    sort_order = fields.IntField(null=True, db_index=True, description="目录热度与推荐排序序号，越小越靠前")
    popularity_tag = fields.CharField(max_length=32, null=True, description="热门度标签：hot / popular / recommended")
    concurrency = fields.IntField(
        default=1,
        description="并发数",
    )
    supports_json_output = fields.BooleanField(
        default=False,
        description="是否支持 response_format=json_object",
    )
    supports_tool_calls = fields.BooleanField(default=False, description="是否支持多轮工具调用")
    text_api = fields.CharField(max_length=24, default="chat_completions", description="文本调用接口")
    supports_strict_output = fields.BooleanField(default=False, description="是否支持严格 JSON Schema 输出")
    schema_in_prompt = fields.BooleanField(
        default=False,
        description="是否把 JSON Schema 同时写进提示词；部分第三方网关不执行 response_format=json_schema 时靠它约束字段名",
    )
    max_context_characters = fields.IntField(
        null=True,
        description="四层业务消息允许的最大总字符数；留空表示不预检",
    )
    thinking = fields.CharField(
        max_length=64,
        null=True,
        description="thinking 参数：enabled/disabled 使用 type 对象，其他值使用顶层字符串；空值不指定",
    )
    reasoning_effort = fields.CharField(max_length=64, null=True, description='上游 reasoning_effort 值；空值不指定')
    max_tokens = fields.IntField(
        null=True,
        description="单次 LLM 请求最大输出 token 数；留空按模型默认",
    )
    pricing = fields.JSONField(
        null=True,
        description="计费费用模块，按任务类型分 text/image/video 三种结构",
    )
    platform_pricing = fields.JSONField(
        null=True,
        description="平台同步模型的上游基准价格快照，供本地改价对照与一键恢复",
    )
    local_pricing_override = fields.BooleanField(
        default=False,
        description="是否已在本地单独覆盖同步模型的费用配置（开启后重新同步不覆盖 pricing）",
    )
    processing_options = fields.JSONField(null=True, description="媒体处理能力、并发及访问设置")
    scope = fields.CharField(
        max_length=16,
        default="official",
        description="配置归属：official 官方配置（超管）/ team 团队自定义",
    )
    team_id = fields.IntField(
        null=True,
        db_index=True,
        description="所属团队；官方配置恒为 NULL（AUTH_ENABLED=true 时启用）",
    )

    class Meta:
        table = "ai_model_configs"
        table_description = "AI 模型配置表"
        unique_together = (("group_key", "task_type", "name"),)

    def __str__(self):
        status = "✓" if self.is_active else "✗"
        return f"[{status}] {self.name}({AiTaskTypeEnum(self.task_type).nickname})"


class GeneralConfig(AbstractBaseModel):
    """应用级通用配置。固定使用 id=1 的单例记录。"""

    prompt_language = fields.CharField(
        max_length=8,
        default="zh",
        description="新生成提示词使用的语言：zh/en",
    )

    class Meta:
        table = "general_configs"
        table_description = "应用级通用配置表"


class StudioPlatformConnection(AbstractBaseModel):
    api_key = fields.CharField(max_length=256)

    class Meta:
        table = "studio_platform_connection"
