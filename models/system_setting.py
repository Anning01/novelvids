from tortoise import fields, models


class SystemSetting(models.Model):
    """全局系统设置键值存储（站点品牌、注册认证、SMTP邮件模板、支付与对象存储配置）。"""

    key = fields.CharField(primary_key=True, max_length=128)
    value = fields.JSONField(default=dict)
    updated_at = fields.DatetimeField(auto_now=True)

    class Meta:
        table = "system_settings"
