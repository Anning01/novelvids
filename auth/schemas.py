"""鉴权 API 的请求/响应模型。"""

import re
from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field, field_serializer, field_validator, model_validator

from config import settings


def _serialize_datetime(value: datetime | None) -> str:
    if value is None:
        return ""
    return value.strftime(settings.DATETIME_FORMAT)


def _serialize_money(value: Decimal | None) -> float:
    try:
        return round(float(value or 0), 6)
    except (TypeError, ValueError):
        return 0.0


class LoginIn(BaseModel):
    username: str = Field(min_length=1, max_length=160, description="登录邮箱或用户名")
    password: str = Field(min_length=1, max_length=200, description="密码")


class ChangePasswordIn(BaseModel):
    old_password: str = Field(min_length=1, max_length=200, description="当前密码")
    new_password: str = Field(
        min_length=8, max_length=200, description="新密码（至少 8 位）"
    )


class RegisterIn(BaseModel):
    """注册普通账号（支持仅传 email + password 自动生成默认用户名与昵称；兼容旧版 username 参数）。"""

    model_config = ConfigDict(extra="forbid")

    username: str | None = Field(None, max_length=100, description="可选用户名（留空时由邮箱自动生成）")
    password: str = Field(min_length=8, max_length=200, description="密码（至少 8 位）")
    nickname: str = Field("", max_length=100, description="可选昵称（留空时默认取邮箱前缀）")
    invite_token: str | None = Field(None, min_length=1, max_length=64, description="可选邀请令牌")
    email: str | None = Field(None, max_length=160, description="注册邮箱")
    email_code: str | None = Field(None, max_length=16, description="邮箱验证码")
    website: str = Field("", max_length=200, description="反机器人蜜罐字段（正常用户恒为空）")
    turnstile_token: str | None = Field(None, max_length=2048, description="Cloudflare Turnstile 人机验证令牌")

    @field_validator("username")
    @classmethod
    def normalize_username(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("用户名不能为空")
        return value

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip().lower()
        if not cleaned:
            return None
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", cleaned):
            raise ValueError("请输入有效的邮箱地址")
        return cleaned

    @model_validator(mode="after")
    def require_email_or_username(self) -> "RegisterIn":
        if not self.email and not self.username:
            raise ValueError("请输入注册邮箱")
        return self


class ProfileUpdateIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    nickname: str = Field(min_length=1, max_length=100)
    bio: str | None = Field(None, max_length=200)


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    username: str
    nickname: str = ""
    bio: str = ""
    email: str | None = None
    avatar_url: str = ""
    is_super_admin: bool = False
    created_at: datetime | str | None = ""

    @field_serializer("avatar_url")
    def _ser_avatar_url(self, value):
        from services.oss import resolve_media_url
        return resolve_media_url(value) or ""

    @field_serializer("created_at", when_used="json")
    def _ser_created_at(self, value):
        return _serialize_datetime(value)


class MembershipOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    team_id: int
    team_name: str = ""
    role: str
    status: int = 1
    team_status: int = 1
    is_owner: bool = False
    total_cost: float = 0.0
    cost_limit: Decimal | float | str | None = None
    team_balance: Decimal | float | str | None = None
    joined_at: datetime | str | None = ""
    member_limit: int | None = None

    @field_serializer("joined_at", when_used="json")
    def _ser_joined_at(self, value):
        return _serialize_datetime(value)


class MeOut(BaseModel):
    """当前用户信息 + 团队成员身份 + 累计消耗（用户中心展示）。"""

    user: UserOut
    memberships: list[MembershipOut] = []
    is_super_admin: bool = False
    total_cost: float = 0.0
    qiling_bound: bool = False
    owns_team: bool = False


class LoginOut(BaseModel):
    token: str
    user: UserOut
