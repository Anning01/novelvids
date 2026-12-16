"""鉴权 API 测试：登录 / 当前用户 / 登出 / 修改密码 / 会话过期 / 超管引导。

仅在 AUTH_ENABLED=true 时运行（见模块级 skipif）。
"""

from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from httpx import AsyncClient

from auth.bootstrap import ensure_super_admin
from auth.models import BalanceTransaction, Team, TeamMember, User, UserSession
from auth.security import hash_password, hash_token, verify_password
from config import settings
from utils.enums import TeamRoleEnum

pytestmark = pytest.mark.skipif(
    not settings.AUTH_ENABLED, reason="AUTH_ENABLED=false 时 auth 模块未注册"
)


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


async def _create_user(
    username: str = "alice",
    password: str = "password123",
    *,
    super_admin: bool = False,
) -> User:
    return await User.create(
        username=username,
        nickname=username,
        password_hash=hash_password(password),
        is_super_admin=super_admin,
    )


async def _login(client: AsyncClient, username: str, password: str) -> dict:
    response = await client.post(
        "/api/auth/login", json={"username": username, "password": password}
    )
    return response.json()


@pytest.mark.asyncio
async def test_login_success_and_me(client: AsyncClient):
    await _create_user()
    payload = await _login(client, "alice", "password123")
    assert payload["code"] == 0, payload
    token = payload["data"]["token"]
    assert payload["data"]["user"]["username"] == "alice"

    me = await client.get("/api/auth/me", headers=_auth(token))
    assert me.json()["code"] == 0
    assert me.json()["data"]["user"]["username"] == "alice"
    assert me.json()["data"]["is_super_admin"] is False


@pytest.mark.asyncio
async def test_login_wrong_password(client: AsyncClient):
    await _create_user()
    payload = await _login(client, "alice", "wrong-password")
    assert payload["code"] == 401


@pytest.mark.asyncio
async def test_login_unknown_user(client: AsyncClient):
    payload = await _login(client, "nobody", "password123")
    assert payload["code"] == 401


@pytest.mark.asyncio
async def test_login_rate_limit_returns_http_429_and_retry_after(
    client: AsyncClient, monkeypatch
):
    from services.security.login_throttle import login_throttle

    monkeypatch.setattr(settings, "LOGIN_RATE_LIMIT_ENABLED", True)
    monkeypatch.setattr(settings, "LOGIN_RATE_LIMIT_IP_ATTEMPTS", 100)
    monkeypatch.setattr(settings, "LOGIN_RATE_LIMIT_FAILURES", 2)
    monkeypatch.setattr(settings, "LOGIN_RATE_LIMIT_FAILURE_WINDOW_SECONDS", 60)
    await login_throttle.reset()

    await _create_user()
    for _ in range(2):
        response = await client.post(
            "/api/auth/login",
            json={"username": "alice", "password": "wrong-password"},
        )
        assert response.status_code == 200
        assert response.json()["code"] == 401

    limited = await client.post(
        "/api/auth/login",
        json={"username": "alice", "password": "wrong-password"},
    )
    assert limited.status_code == 429
    assert limited.json()["code"] == 429
    assert int(limited.headers["Retry-After"]) > 0


@pytest.mark.asyncio
async def test_successful_login_clears_principal_failure_window(
    client: AsyncClient, monkeypatch
):
    from services.security.login_throttle import login_throttle

    monkeypatch.setattr(settings, "LOGIN_RATE_LIMIT_ENABLED", True)
    monkeypatch.setattr(settings, "LOGIN_RATE_LIMIT_IP_ATTEMPTS", 100)
    monkeypatch.setattr(settings, "LOGIN_RATE_LIMIT_FAILURES", 2)
    await login_throttle.reset()

    await _create_user()
    wrong = await _login(client, "alice", "wrong-password")
    assert wrong["code"] == 401
    success = await _login(client, "alice", "password123")
    assert success["code"] == 0
    wrong_again = await _login(client, "alice", "wrong-password")
    assert wrong_again["code"] == 401



@pytest.mark.asyncio
async def test_disabled_user_cannot_login(client: AsyncClient):
    await _create_user()
    await User.filter(username="alice").update(status=0)
    payload = await _login(client, "alice", "password123")
    assert payload["code"] == 403


@pytest.mark.asyncio
async def test_me_without_token(client: AsyncClient):
    me = await client.get("/api/auth/me")
    assert me.json()["code"] == 401


@pytest.mark.asyncio
async def test_me_with_invalid_token(client: AsyncClient):
    me = await client.get("/api/auth/me", headers=_auth("bogus-token"))
    assert me.json()["code"] == 401


@pytest.mark.asyncio
async def test_logout_revokes_session(client: AsyncClient):
    await _create_user()
    payload = await _login(client, "alice", "password123")
    token = payload["data"]["token"]

    logout = await client.post("/api/auth/logout", headers=_auth(token))
    assert logout.json()["code"] == 0

    me = await client.get("/api/auth/me", headers=_auth(token))
    assert me.json()["code"] == 401


@pytest.mark.asyncio
async def test_expired_session_rejected_and_deleted(client: AsyncClient):
    user = await _create_user()
    session = await UserSession.create(
        token_hash=hash_token("expired-token"),
        user=user,
        expires_at=datetime.now(timezone.utc) - timedelta(seconds=1),
    )
    me = await client.get("/api/auth/me", headers=_auth("expired-token"))
    assert me.json()["code"] == 401
    assert await UserSession.filter(id=session.id).exists() is False


@pytest.mark.asyncio
async def test_change_password_flow(client: AsyncClient):
    await _create_user()
    payload = await _login(client, "alice", "password123")
    token = payload["data"]["token"]

    wrong_old = await client.post(
        "/api/auth/change-password",
        json={"old_password": "wrong", "new_password": "new-password-456"},
        headers=_auth(token),
    )
    assert wrong_old.json()["code"] == 400

    ok = await client.post(
        "/api/auth/change-password",
        json={"old_password": "password123", "new_password": "new-password-456"},
        headers=_auth(token),
    )
    assert ok.json()["code"] == 0

    old_login = await _login(client, "alice", "password123")
    assert old_login["code"] == 401
    new_login = await _login(client, "alice", "new-password-456")
    assert new_login["code"] == 0


@pytest.mark.asyncio
async def test_change_password_requires_login(client: AsyncClient):
    response = await client.post(
        "/api/auth/change-password",
        json={"old_password": "a", "new_password": "b" * 8},
    )
    assert response.json()["code"] == 401


@pytest.mark.asyncio
async def test_me_includes_membership(client: AsyncClient):
    user = await _create_user()
    team = await Team.create(name="测试团队")
    await TeamMember.create(team=team, user=user, role=TeamRoleEnum.creator.value)

    payload = await _login(client, "alice", "password123")
    me = await client.get("/api/auth/me", headers=_auth(payload["data"]["token"]))
    data = me.json()["data"]
    assert len(data["memberships"]) == 1
    assert data["memberships"][0]["team_id"] == team.id
    assert data["memberships"][0]["team_name"] == "测试团队"
    assert data["memberships"][0]["role"] == "creator"
    assert data["memberships"][0]["cost_limit"] is None
    assert data["memberships"][0]["team_balance"] == 0.0


@pytest.mark.asyncio
async def test_ensure_super_admin_creates_once(monkeypatch):
    monkeypatch.setattr(settings, "SUPER_ADMIN_USERNAME", "boss")
    monkeypatch.setattr(settings, "SUPER_ADMIN_PASSWORD", "boss-password-123")

    await ensure_super_admin()
    assert await User.filter(is_super_admin=True).count() == 1

    # 再次调用不应重复创建
    await ensure_super_admin()
    assert await User.filter(is_super_admin=True).count() == 1


@pytest.mark.asyncio
async def test_ensure_super_admin_skips_without_env(monkeypatch):
    monkeypatch.setattr(settings, "DEPLOYMENT_ROLE", "platform")
    monkeypatch.setattr(settings, "SUPER_ADMIN_USERNAME", "")
    monkeypatch.setattr(settings, "SUPER_ADMIN_PASSWORD", "")
    await ensure_super_admin()
    assert await User.filter(is_super_admin=True).count() == 0


@pytest.mark.asyncio
async def test_new_studio_defaults_and_restart_preserves_password_and_balance(client, monkeypatch):
    monkeypatch.setattr(settings, "DEPLOYMENT_ROLE", "studio")
    monkeypatch.setattr(settings, "AUTH_PROVIDER", "password")
    monkeypatch.setattr(settings, "SUPER_ADMIN_USERNAME", "")
    monkeypatch.setattr(settings, "SUPER_ADMIN_PASSWORD", "")

    await ensure_super_admin()
    login = (await client.post("/api/auth/login", json={"username": "admin", "password": "123456"})).json()
    assert login["code"] == 0 and login["data"]["user"]["is_super_admin"]
    user = await User.get(username="admin")
    team = await Team.get(owner_user_id=user.id)
    assert await TeamMember.filter(team=team, user=user, role="admin").exists()
    assert team.balance == Decimal("999999")
    assert (await BalanceTransaction.get(team=team)).change_amount == Decimal("999999")

    await User.filter(id=user.id).update(password_hash=hash_password("changed-for-test"))
    await Team.filter(id=team.id).update(balance=Decimal("50"))
    await ensure_super_admin()
    await user.refresh_from_db()
    await team.refresh_from_db()
    assert verify_password("changed-for-test", user.password_hash)
    assert team.balance == Decimal("50")
    assert await BalanceTransaction.filter(team=team).count() == 1


@pytest.mark.asyncio
async def test_studio_bootstrap_leaves_existing_team_balance_alone(monkeypatch):
    monkeypatch.setattr(settings, "DEPLOYMENT_ROLE", "studio")
    monkeypatch.setattr(settings, "AUTH_PROVIDER", "password")
    monkeypatch.setattr(settings, "SUPER_ADMIN_USERNAME", "admin")
    monkeypatch.setattr(settings, "SUPER_ADMIN_PASSWORD", "custom-test-password")
    team = await Team.create(name="既有团队", balance=20)

    await ensure_super_admin()

    await team.refresh_from_db()
    assert team.balance == Decimal("20") and await Team.all().count() == 1
    assert not await BalanceTransaction.filter(team=team).exists()


@pytest.mark.asyncio
async def test_ensure_super_admin_skips_occupied_username(monkeypatch):
    await _create_user(username="boss")
    monkeypatch.setattr(settings, "SUPER_ADMIN_USERNAME", "boss")
    monkeypatch.setattr(settings, "SUPER_ADMIN_PASSWORD", "boss-password-123")
    await ensure_super_admin()
    assert await User.filter(is_super_admin=True).count() == 0


@pytest.mark.asyncio
async def test_update_profile_nickname_and_bio(client: AsyncClient):
    user = await _create_user(username="creator_one")
    await User.filter(id=user.id).update(email="creator@studio.cn")
    payload = await _login(client, "creator_one", "password123")
    token = payload["data"]["token"]

    res = await client.patch(
        "/api/auth/profile",
        json={"nickname": "  猫影导演  ", "bio": "  专注奇幻与古风 AIGC 漫剧制作  "},
        headers=_auth(token),
    )
    body = res.json()
    assert body["code"] == 0, body
    assert body["data"]["nickname"] == "猫影导演"
    assert body["data"]["bio"] == "专注奇幻与古风 AIGC 漫剧制作"
    assert body["data"]["email"] == "creator@studio.cn"

    # 仅改昵称时不覆盖已有简介
    res2 = await client.patch(
        "/api/auth/profile",
        json={"nickname": "猫影总导演"},
        headers=_auth(token),
    )
    assert res2.json()["code"] == 0
    assert res2.json()["data"]["nickname"] == "猫影总导演"
    assert res2.json()["data"]["bio"] == "专注奇幻与古风 AIGC 漫剧制作"

    me = (await client.get("/api/auth/me", headers=_auth(token))).json()
    assert me["code"] == 0
    assert me["data"]["user"]["nickname"] == "猫影总导演"
    assert me["data"]["user"]["bio"] == "专注奇幻与古风 AIGC 漫剧制作"
    assert me["data"]["user"]["email"] == "creator@studio.cn"
