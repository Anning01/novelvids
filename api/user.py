"""用户管理 API（仅超级管理员）。仅在 AUTH_ENABLED=true 时注册。"""

from fastapi import APIRouter, Depends, Query

from auth.api import password_provider
from auth.deps import AuthContext, require_super_admin
from controllers.user import user_controller
from schemas.user import UserCreateIn, UserOut, UserPatchIn, UserStatsOut
from utils.page import get_list_params
from utils.response_format import PaginationResponse, ResponseSchema

router = APIRouter()

_SUPER = Depends(require_super_admin)


def _operator_id(ctx: AuthContext) -> int:
    return ctx.user.id if ctx.user else 0


@router.get(
    "/stats",
    summary="用户与团队总览统计（仅超级管理员）",
    response_model=ResponseSchema[UserStatsOut],
)
async def get_user_stats(_: AuthContext = _SUPER):
    return ResponseSchema(data=await user_controller.stats())


@router.get(
    "",
    summary="用户列表（仅超级管理员）",
    response_model=ResponseSchema[PaginationResponse[UserOut]],
)
async def list_users(
    _: AuthContext = _SUPER,
    params=Depends(get_list_params),
    search: str | None = Query(default=None, max_length=100),
    status: int | None = Query(default=None, description="登录状态筛选：0 禁用 / 1 正常"),
    role: str | None = Query(default=None, description="角色筛选：super 超管 / normal 普通"),
    start_date: str | None = Query(default=None, description="注册开始日期 YYYY-MM-DD"),
    end_date: str | None = Query(default=None, description="注册结束日期 YYYY-MM-DD"),
    sort_by: str | None = Query(default=None, description="排序字段"),
    sort_order: str | None = Query(default=None, description="asc 或 desc"),
):
    return ResponseSchema(
        data=await user_controller.list_users(
            params.page,
            params.page_size,
            search=search,
            status=status,
            role=role,
            start_date=start_date,
            end_date=end_date,
            sort_by=sort_by,
            sort_order=sort_order,
        )
    )


@router.post(
    "",
    summary="手动创建用户（仅超级管理员）",
    response_model=ResponseSchema[UserOut],
    dependencies=[Depends(password_provider)],
)
async def create_user(payload: UserCreateIn, _: AuthContext = _SUPER):
    return ResponseSchema(
        data=await user_controller.create_user(
            payload.username, payload.password, payload.nickname
        )
    )


@router.patch(
    "/{user_id}",
    summary="修改用户资料或禁用/启用登录（仅超级管理员）",
    response_model=ResponseSchema[UserOut],
)
async def patch_user(
    user_id: int,
    payload: UserPatchIn,
    ctx: AuthContext = _SUPER,
):
    return ResponseSchema(
        data=await user_controller.patch_user(
            user_id,
            _operator_id(ctx),
            status=payload.status,
            nickname=payload.nickname,
        )
    )


@router.delete(
    "/{user_id}",
    summary="删除用户（仅超级管理员）",
    response_model=ResponseSchema[None],
)
async def delete_user(
    user_id: int,
    ctx: AuthContext = _SUPER,
    archive_team_id: list[int] | None = Query(None, description="经管理员明确确认一起归档的团队 ID"),
):
    await user_controller.remove_user(user_id, _operator_id(ctx), archive_team_id)
    return ResponseSchema(data=None, message="用户已删除")
