"""模型配置作用域解析：团队自定义优先，官方配置兜底。

运行时唯一事实来源：
- `team_id=None`（超管 / 关闭开关）：仅官方配置参与解析；
- `team_id=X`：按团队「模型配置来源」模式决定——
  - `official`：仅使用官方启用配置；
  - `custom`（默认历史行为）：团队启用配置优先，该任务类型无团队配置时回退官方。
"""

from models.config import AiModelConfig


def _config_sort_key(config: AiModelConfig) -> tuple:
    """默认首选模型始终置顶；平台同步模型按上游热度/目录顺序正序排列；手动无序模型按最近更新倒序。"""
    order = getattr(config, "sort_order", None)
    has_order = order is not None
    updated_at = getattr(config, "updated_at", None)
    ts = updated_at.timestamp() if updated_at is not None else 0.0
    return (
        0 if getattr(config, "is_default", False) else 1,
        0 if has_order else 1,
        int(order) if has_order else 0,
        -ts,
        -(getattr(config, "id", 0) or 0),
    )


async def resolve_scope_configs(
    task_type: int,
    team_id: int | None = None,
    capability_filter=None,
) -> list[AiModelConfig]:
    """返回按任务类型解析后的启用配置候选（默认置顶 + 平台热度正序 / 手动最近更新倒序）。

    `capability_filter(config) -> bool` 由调用方注入（控制器内聚其能力校验）。
    """
    official = list(await AiModelConfig.filter(is_active=True, team_id=None))
    official.sort(key=_config_sort_key)
    official = [c for c in official if task_type in _task_capabilities(c)]
    if capability_filter is not None:
        official = [c for c in official if capability_filter(c)]

    if team_id is None:
        return official

    from services.system_settings import is_team_model_config_enabled

    if not await is_team_model_config_enabled():
        return official

    # 团队「模型配置来源」为 official 时，仅用官方配置（含官方折扣），
    # 忽略团队自有配置，使开关真正生效。
    from auth.models import Team

    team = await Team.get_or_none(id=team_id)
    if team is not None and team.model_config_source == "official":
        return official

    team_configs = list(await AiModelConfig.filter(is_active=True, team_id=team_id))
    team_configs.sort(key=_config_sort_key)
    team_configs = [
        c for c in team_configs if task_type in _task_capabilities(c)
    ]
    if capability_filter is not None:
        team_configs = [c for c in team_configs if capability_filter(c)]
    # Explicitly supplemental models stay selectable without displacing the existing default.
    extras = [c for c in team_configs if (c.processing_options or {}).get("supplemental") is True]
    if extras:
        primary = [c for c in team_configs if c not in extras] or official
        return sorted(primary, key=_config_sort_key) + sorted(extras, key=_config_sort_key)
    return team_configs or official


def _task_capabilities(config: AiModelConfig) -> list[int]:
    """兼容旧数据：task_types 缺失时回退主任务类型。"""
    task_types = config.task_types or []
    if not task_types and config.task_type:
        return [config.task_type]
    return task_types
