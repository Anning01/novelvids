"""猫影用户会话服务。"""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import secrets

from fastapi import HTTPException
from tortoise.exceptions import IntegrityError
from tortoise.expressions import Q
from tortoise.transactions import in_transaction
from utils.messages import localized_message
from utils.enums import UserStatusEnum

from auth.models import QilingIdentity, Team, TeamMember, User, UserSession
from auth.schemas import LoginIn, RegisterIn, LoginOut, MeOut, MembershipOut, UserOut
from auth.security import hash_password, verify_password, hash_token, new_session_token
from config import settings


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _derive_defaults_from_email(email_clean: str | None, explicit_username: str | None, explicit_nickname: str) -> tuple[str, str]:
    local_part = email_clean.split("@", 1)[0] if email_clean and "@" in email_clean else ""
    if explicit_username:
        uname = explicit_username
    elif email_clean and len(email_clean) <= 100:
        uname = email_clean
    else:
        uname = f"{(local_part or 'user')[:60]}_{secrets.token_hex(4)}"

    nick = explicit_nickname.strip()
    if not nick:
        nick = (local_part[:48] if local_part else uname)[:100] or "创作者"
    return uname, nick


class AuthService:
    """发放和撤销本地会话并返回团队成员身份。"""

    async def login(self, data: LoginIn) -> LoginOut:
        identifier = data.username.strip()
        ident_lower = identifier.lower()
        user = await User.filter(email=ident_lower).first()
        if user is None:
            user = await User.get_or_none(username=identifier)
        if user is None and ident_lower != identifier:
            user = await User.get_or_none(username=ident_lower)
        if user is None or not verify_password(data.password, user.password_hash):
            raise HTTPException(status_code=401, detail=localized_message('用户名或密码错误'))
        if user.status != UserStatusEnum.active.value:
            raise HTTPException(status_code=403, detail=localized_message('账号已停用，请联系管理员'))
        return await self.issue_session(user)

    async def register(self, data: RegisterIn) -> LoginOut:
        """创建普通账号和自有团队（支持仅传邮箱+密码自动生成默认用户名与昵称）；邀请注册保留原有团队加入规则。"""
        from services.invites import register_via_invite
        from services.team_provisioning import create_owned_team

        email_clean = (data.email or "").strip().lower() or None
        resolved_username, resolved_nickname = _derive_defaults_from_email(
            email_clean, data.username, data.nickname
        )

        if data.invite_token is not None:
            if email_clean and await User.filter(Q(email=email_clean) | Q(username=email_clean)).exists():
                raise HTTPException(400, "该邮箱已注册，请直接登录")
            user, _ = await register_via_invite(
                resolved_username, data.password, resolved_nickname, data.invite_token
            )
            if email_clean and not user.email:
                user.email = email_clean
                await user.save(update_fields=["email", "updated_at"])
            return await self.issue_session(user)

        from services.security.registration_guard import (
            canonicalize_email_identity,
            validate_registration_email_safety,
        )
        from services.system_settings import load_raw_system_settings, verify_registration_email_code

        sys_cfg = await load_raw_system_settings()
        if not sys_cfg.get("registration_enabled"):
            raise HTTPException(403, localized_message('暂未开放账号注册，请使用邀请链接'))
        if email_clean:
            whitelist = sys_cfg.get("email_suffix_whitelist") or []
            email_clean = validate_registration_email_safety(
                email_clean, whitelist if isinstance(whitelist, list) else None
            )
        if sys_cfg.get("email_verify_enabled"):
            if not email_clean or not data.email_code or not verify_registration_email_code(email_clean, data.email_code):
                raise HTTPException(400, "邮箱验证码无效或已过期，请重新获取")
        if email_clean:
            canonical = canonicalize_email_identity(email_clean)
            existing_users = await User.filter(
                Q(email=email_clean) | Q(username=email_clean) | Q(email=canonical) | Q(username=canonical)
            ).all()
            if existing_users:
                raise HTTPException(400, "该邮箱已注册，请直接登录")
            # Gmail 点号变体二次核验（如 a.b@gmail.com 与 ab@gmail.com）
            if canonical.endswith("@gmail.com"):
                gmail_candidates = await User.filter(email__icontains="@gmail.com").values_list("email", flat=True)
                if any(canonicalize_email_identity(str(e or "")) == canonical for e in gmail_candidates):
                    raise HTTPException(400, "该邮箱已注册，请直接登录")

        # 若自动生成的用户名意外与某个非邮箱旧用户名冲突，自动追加随机短后缀避免误报
        if not data.username and await User.filter(username=resolved_username).exists():
            prefix = (email_clean.split("@", 1)[0] if email_clean else "user")[:60]
            resolved_username = f"{prefix}_{secrets.token_hex(4)}"

        password_hash = hash_password(data.password)
        async with in_transaction():
            try:
                user = await User.create(
                    username=resolved_username,
                    nickname=resolved_nickname,
                    email=email_clean,
                    password_hash=password_hash,
                    is_super_admin=False,
                )
            except IntegrityError:
                msg_text = "该邮箱已注册，请直接登录" if (email_clean and not data.username) else localized_message('用户名已被使用')
                raise HTTPException(400, msg_text) from None
            await create_owned_team(user.id)
            return await self.issue_session(user)

    async def issue_session(self, user: User) -> LoginOut:
        token = new_session_token()
        await UserSession.create(
            token_hash=hash_token(token),
            user=user,
            expires_at=_now() + timedelta(hours=settings.SESSION_TTL_HOURS),
        )
        return LoginOut(token=token, user=UserOut.model_validate(user))

    async def me(self, user: User) -> MeOut:
        memberships = await (
            TeamMember.filter(user=user).select_related("team").all()
        )
        total = sum(
            (item.total_cost for item in memberships),
            Decimal("0"),
        )
        return MeOut(
            user=UserOut.model_validate(user),
            memberships=[
                MembershipOut(
                    team_id=item.team_id,
                    team_name=item.team.name,
                    role=item.role,
                    status=item.status,
                    team_status=item.team.status,
                    is_owner=item.team.owner_user_id == user.id,
                    total_cost=float(item.total_cost),
                    cost_limit=(
                        float(item.cost_limit)
                        if item.cost_limit is not None
                        else None
                    ),
                    team_balance=float(item.team.balance),
                    joined_at=item.created_at,
                    member_limit=item.team.member_limit,
                )
                for item in memberships
            ],
            is_super_admin=user.is_super_admin,
            qiling_bound=await QilingIdentity.filter(user_id=user.id).exists(),
            owns_team=await Team.filter(owner_user_id=user.id).exists(),
            total_cost=float(total),
        )

    async def logout(self, token: str | None) -> None:
        if token:
            await UserSession.filter(token_hash=hash_token(token)).delete()

    async def change_password(
        self, user: User, old_password: str, new_password: str
    ) -> None:
        if not verify_password(old_password, user.password_hash):
            raise HTTPException(status_code=400, detail=localized_message('当前密码不正确'))
        user.password_hash = hash_password(new_password)
        await user.save(update_fields=["password_hash", "updated_at"])

    async def reset_password_by_email(
        self, email: str, email_code: str, new_password: str
    ) -> LoginOut:
        from services.system_settings import (
            load_raw_system_settings,
            verify_password_reset_email_code,
        )

        sys_cfg = await load_raw_system_settings()
        if not sys_cfg.get("password_reset_enabled"):
            raise HTTPException(403, "当前未开启邮箱找回密码功能")
        addr = (email or "").strip().lower()
        if not addr or not verify_password_reset_email_code(addr, email_code):
            raise HTTPException(400, "邮箱验证码无效或已过期，请重新获取")
        user = await User.filter(Q(email=addr) | Q(username=addr)).first()
        if user is None:
            raise HTTPException(404, "未找到绑定该邮箱的账号")
        if user.status != UserStatusEnum.active.value:
            raise HTTPException(status_code=403, detail=localized_message('账号已停用，请联系管理员'))
        user.password_hash = hash_password(new_password)
        update_fields = ["password_hash", "updated_at"]
        if not user.email:
            user.email = addr
            update_fields.append("email")
        await user.save(update_fields=update_fields)
        await UserSession.filter(user_id=user.id).delete()
        return await self.issue_session(user)


auth_service = AuthService()
