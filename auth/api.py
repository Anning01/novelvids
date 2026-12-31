"""鉴权 API：状态探测 / 登录 / 当前用户 / 登出。

`public_router`（/status）在两种模式下都注册，供前端判断开关状态；
其余路由仅在 AUTH_ENABLED=true 时由 main.py 注册。
"""

import hashlib
import hmac
import secrets
from urllib.parse import urlencode
import httpx
from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse
from pydantic import BaseModel, Field

from auth import qiling
from auth.deps import AuthContext, extract_bearer_token, get_auth_context, get_current_user
from uuid import UUID
from auth.schemas import ChangePasswordIn, LoginIn, LoginOut, MeOut, ProfileUpdateIn, RegisterIn, UserOut
from auth.service import auth_service
from config import settings
from services.security.login_throttle import login_throttle
from utils.response_format import ResponseSchema
from services.legal_documents import profile_status, render
from typing import Literal

public_router = APIRouter()

router = APIRouter()


@router.post("/local-mcp/{code}/approve", summary="授权本机 MCP 连接当前团队")
async def approve_local_mcp(code: UUID, request: Request, ctx: AuthContext = Depends(get_auth_context)):
    from services.local_mcp.access import approve
    if not ctx.team_id or request.headers.get("X-Team-Id") != str(ctx.team_id):
        raise HTTPException(403, "请选择本次连接的目标团队")
    await approve(code, extract_bearer_token(request) or "", ctx)
    return ResponseSchema(data={"team_id": ctx.team_id})


@public_router.get("/status", summary="登录功能状态探测", response_model=ResponseSchema[dict])
async def auth_status():
    from services.system_settings import get_public_system_settings

    legal, missing = profile_status()
    pub = await get_public_system_settings()
    custom_legal_enabled = bool(pub.get("login_agreement_enabled"))
    reg_enabled = bool(
        settings.AUTH_ENABLED
        and settings.AUTH_PROVIDER == "password"
        and pub.get("registration_enabled")
    )
    return ResponseSchema(
        data={
            "enabled": settings.AUTH_ENABLED,
            "provider": settings.AUTH_PROVIDER,
            "registration_enabled": reg_enabled,
            "email_verify_enabled": bool(pub.get("email_verify_enabled")),
            "password_reset_enabled": bool(pub.get("password_reset_enabled") and settings.AUTH_PROVIDER == "password"),
            "deployment_role": settings.DEPLOYMENT_ROLE,
            "qiling_enabled": qiling.enabled(),
            "legal_ready": custom_legal_enabled or (legal is not None),
            "legal_missing": [] if custom_legal_enabled else missing,
            "login_agreement_mode": pub.get("login_agreement_mode", "checkbox"),
            "login_agreements": pub.get("login_agreements", []) if custom_legal_enabled else [],
            "oauth_providers": pub.get("oauth_providers", {}),
        }
    )


@public_router.get("/legal/{kind}", response_class=HTMLResponse)
async def legal_document(kind: str):
    from services.system_settings import render_custom_legal_html, render_public_legal_html

    custom_html = await render_custom_legal_html(kind)
    if custom_html is not None:
        return HTMLResponse(custom_html, headers={"Cache-Control": "no-store"})
    profile, _ = profile_status()
    if profile is not None and kind in ("terms", "privacy"):
        return HTMLResponse(render(kind), headers={"Cache-Control": "no-store"})
    if settings.AUTH_PROVIDER == "qiling" and profile is None and kind in ("terms", "privacy"):
        return HTMLResponse(render(kind), headers={"Cache-Control": "no-store"})
    public_html = await render_public_legal_html(kind)
    if public_html is not None:
        return HTMLResponse(public_html, headers={"Cache-Control": "no-store"})
    raise HTTPException(404, "未找到该协议文档")


def password_provider():
    if settings.AUTH_PROVIDER != "password":
        raise HTTPException(404, "账号密码登录未启用")


@router.post("/login", response_model=ResponseSchema[LoginOut], dependencies=[Depends(password_provider)])
async def password_login(data: LoginIn, request: Request):
    attempt = await login_throttle.before_attempt(
        request, data.username, credential=data.password
    )
    try:
        result = await auth_service.login(data)
    except HTTPException:
        await login_throttle.record_failure(attempt)
        raise
    await login_throttle.record_success(attempt)
    return ResponseSchema(data=result)


@router.post("/register", response_model=ResponseSchema[LoginOut], dependencies=[Depends(password_provider)])
async def password_register(data: RegisterIn, request: Request):
    from services.security.registration_guard import registration_guard, verify_turnstile_if_enabled

    ip = await registration_guard.before_register(request, honeypot=data.website)
    await verify_turnstile_if_enabled(request, data.turnstile_token, expected_action="signup")
    reg_target = f"register:{data.username or data.email or 'register'}"
    attempt = await login_throttle.before_attempt(
        request, reg_target, failure_limit=5
    )
    try:
        result = await auth_service.register(data)
    except HTTPException:
        await login_throttle.record_failure(attempt)
        raise
    await login_throttle.record_success(attempt)
    if data.invite_token is None:
        await registration_guard.record_registered(ip)
    await login_throttle.clear_account_failures(data.username or data.email or "")
    return ResponseSchema(data=result)


@router.post("/change-password", dependencies=[Depends(password_provider)])
async def password_change(data: ChangePasswordIn, user=Depends(get_current_user)):
    await auth_service.change_password(user, data.old_password, data.new_password)
    return ResponseSchema(data=None, message="密码已修改")


class QilingPollIn(BaseModel):
    attempt: str = Field(min_length=32, max_length=64)


@router.post("/qiling/start")
async def qiling_start(request: Request):
    await login_throttle.before_attempt(request, "qiling-start")
    return ResponseSchema(data=await qiling.start())


@router.post("/qiling/poll")
async def qiling_poll(data: QilingPollIn, request: Request):
    await login_throttle.before_attempt(request, "qiling-poll")
    return ResponseSchema(data=await qiling.poll(data.attempt))


@router.post("/qiling/bind/start")
async def qiling_bind_start(request: Request, user=Depends(get_current_user)):
    await login_throttle.before_attempt(request, "qiling-bind-start")
    return ResponseSchema(data=await qiling.start(user))


@router.post("/qiling/bind/poll")
async def qiling_bind_poll(data: QilingPollIn, request: Request, user=Depends(get_current_user)):
    await login_throttle.before_attempt(request, "qiling-bind-poll")
    return ResponseSchema(data=await qiling.poll(data.attempt, user))


@router.get("/me", summary="当前用户信息", response_model=ResponseSchema[MeOut])
async def me(user=Depends(get_current_user)):
    return ResponseSchema(data=await auth_service.me(user))


@router.patch('/profile', summary='修改本人的个人资料（昵称与简介）', response_model=ResponseSchema[UserOut])
async def update_profile(data: ProfileUpdateIn, user=Depends(get_current_user)):
    from services.user_profile import update_nickname
    return ResponseSchema(data=await update_nickname(user, data.nickname, data.bio))


@router.post('/avatar', summary='上传本人的头像', response_model=ResponseSchema[UserOut])
async def upload_avatar(file: UploadFile = File(...), user=Depends(get_current_user)):
    from services.user_profile import update_avatar
    return ResponseSchema(data=await update_avatar(user, file))


class SendEmailCodeIn(BaseModel):
    email: str = Field(min_length=5, max_length=160)


@router.post("/send-email-code", summary="发送注册邮箱验证码")
async def send_email_code(data: SendEmailCodeIn, request: Request):
    from services.security.registration_guard import registration_guard
    from services.system_settings import send_registration_email_code

    await registration_guard.before_send_email_code(request, data.email)
    try:
        res = await send_registration_email_code(data.email)
    except HTTPException:
        await registration_guard.clear_email_cooldown(data.email)
        raise
    return ResponseSchema(data=res)


class PasswordResetConfirmIn(BaseModel):
    email: str = Field(min_length=5, max_length=160)
    email_code: str = Field(min_length=4, max_length=16)
    new_password: str = Field(min_length=8, max_length=200)


@router.post("/password-reset/send-code", summary="发送找回密码邮箱验证码", dependencies=[Depends(password_provider)])
async def send_password_reset_code(data: SendEmailCodeIn, request: Request):
    from services.security.registration_guard import registration_guard
    from services.system_settings import send_password_reset_email_code

    await registration_guard.before_send_email_code(request, data.email)
    try:
        res = await send_password_reset_email_code(data.email)
    except HTTPException:
        await registration_guard.clear_email_cooldown(data.email)
        raise
    return ResponseSchema(data=res)


@router.post("/password-reset/confirm", summary="校验邮箱验证码重置密码并直接登录", response_model=ResponseSchema[LoginOut], dependencies=[Depends(password_provider)])
async def confirm_password_reset(data: PasswordResetConfirmIn, request: Request):
    attempt = await login_throttle.before_attempt(request, f"pwd-reset-confirm:{data.email.strip().lower()}")
    try:
        login_out = await auth_service.reset_password_by_email(data.email, data.email_code, data.new_password)
    except HTTPException:
        await login_throttle.record_failure(attempt)
        raise
    await login_throttle.record_success(attempt)
    await login_throttle.clear_account_failures(data.email)
    return ResponseSchema(data=login_out, message="密码已重置并自动登录")


@public_router.get("/wechat/mp-webhook", summary="微信服务号服务器配置 Token 签名校验", response_class=PlainTextResponse)
async def wechat_mp_webhook_verify(
    signature: str = "",
    timestamp: str = "",
    nonce: str = "",
    echostr: str = "",
):
    from services.system_settings import load_raw_system_settings

    raw = await load_raw_system_settings()
    token = str(raw.get("wechat_mp_token") or "").strip()
    if not token or not signature or not timestamp or not nonce:
        raise HTTPException(403, "微信服务号 Token 未配置或校验参数缺失")
    digest = hashlib.sha1("".join(sorted([token, timestamp, nonce])).encode("utf-8")).hexdigest()
    if not hmac.compare_digest(digest, signature.strip().lower()):
        raise HTTPException(403, "微信服务号签名校验失败")
    return PlainTextResponse(echostr)


_OAUTH_STATES: dict[str, tuple[str, str]] = {}


def _resolve_oauth_callback_url(raw_cfg: dict, provider: str, request: Request) -> str:
    configured = str(raw_cfg.get(f"{provider}_redirect_url") or "").strip()
    if configured:
        return configured
    api_base = str(raw_cfg.get("api_endpoint") or "").strip().rstrip("/")
    if not api_base:
        api_base = f"{request.url.scheme}://{request.url.netloc}"
    return f"{api_base}/api/auth/oauth/{provider}/callback"


@router.get("/oauth/{provider}/start", summary="发起第三方 OAuth 授权跳转")
async def oauth_start(provider: Literal["github", "google", "linuxdo", "wechat"], request: Request, redirect: str = "/"):
    from services.system_settings import load_raw_system_settings

    raw = await load_raw_system_settings()
    state = secrets.token_urlsafe(24)
    safe_redirect = redirect if (redirect.startswith("/") and not redirect.startswith("//")) else "/"
    _OAUTH_STATES[state] = (provider, safe_redirect)
    if len(_OAUTH_STATES) > 500:
        _OAUTH_STATES.pop(next(iter(_OAUTH_STATES)), None)

    callback_url = _resolve_oauth_callback_url(raw, provider, request)

    if provider == "github":
        if not raw.get("github_oauth_enabled") or not raw.get("github_client_id"):
            raise HTTPException(400, "GitHub 登录尚未启用或未配置 Client ID")
        params = {"client_id": raw["github_client_id"], "redirect_uri": callback_url, "scope": "read:user user:email", "state": state}
        return RedirectResponse("https://github.com/login/oauth/authorize?" + urlencode(params))

    if provider == "google":
        if not raw.get("google_oauth_enabled") or not raw.get("google_client_id"):
            raise HTTPException(400, "Google 登录尚未启用或未配置 Client ID")
        params = {
            "client_id": raw["google_client_id"],
            "redirect_uri": callback_url,
            "response_type": "code",
            "scope": "openid email profile",
            "state": state,
        }
        return RedirectResponse("https://accounts.google.com/o/oauth2/v2/auth?" + urlencode(params))

    if provider == "linuxdo":
        if not raw.get("linuxdo_oauth_enabled") or not raw.get("linuxdo_client_id"):
            raise HTTPException(400, "LinuxDo 登录尚未启用或未配置 Client ID")
        params = {
            "client_id": raw["linuxdo_client_id"],
            "redirect_uri": callback_url,
            "response_type": "code",
            "scope": "read",
            "state": state,
        }
        return RedirectResponse("https://connect.linux.do/oauth2/authorize?" + urlencode(params))

    if provider == "wechat":
        if not raw.get("wechat_login_enabled") or not raw.get("wechat_app_id"):
            raise HTTPException(400, "微信登录尚未启用或未配置 AppID")
        mode = str(raw.get("wechat_login_mode") or "mp")
        if mode == "open":
            params = {
                "appid": raw["wechat_app_id"],
                "redirect_uri": callback_url,
                "response_type": "code",
                "scope": "snsapi_login",
                "state": state,
            }
            return RedirectResponse("https://open.weixin.qq.com/connect/qrconnect?" + urlencode(params) + "#wechat_redirect")
        params = {
            "appid": raw["wechat_app_id"],
            "redirect_uri": callback_url,
            "response_type": "code",
            "scope": "snsapi_userinfo",
            "state": state,
        }
        return RedirectResponse("https://open.weixin.qq.com/connect/oauth2/authorize?" + urlencode(params) + "#wechat_redirect")

    raise HTTPException(404, "不支持的登录方式")


@router.get("/oauth/{provider}/callback", summary="处理第三方 OAuth 授权回调")
async def oauth_callback(provider: Literal["github", "google", "linuxdo", "wechat"], request: Request, code: str = "", state: str = ""):
    from auth.models import User
    from auth.security import hash_password
    from services.system_settings import load_raw_system_settings
    from services.team_provisioning import create_owned_team

    saved = _OAUTH_STATES.pop(state, None)
    if not saved or saved[0] != provider or not code:
        raise HTTPException(400, "第三方登录状态已过期或无效，请返回登录页重试")
    _, redirect_path = saved
    raw = await load_raw_system_settings()
    callback_url = _resolve_oauth_callback_url(raw, provider, request)

    ext_id = ""
    nickname = ""
    ext_email: str | None = None
    async with httpx.AsyncClient(timeout=12, trust_env=False) as client:
        if provider == "github":
            tok = await client.post(
                "https://github.com/login/oauth/access_token",
                headers={"Accept": "application/json"},
                json={
                    "client_id": raw.get("github_client_id"),
                    "client_secret": raw.get("github_client_secret"),
                    "code": code,
                    "redirect_uri": callback_url,
                },
            )
            access_token = (tok.json() or {}).get("access_token")
            if not access_token:
                raise HTTPException(400, "GitHub 授权换取令牌失败")
            prof = (await client.get("https://api.github.com/user", headers={"Authorization": f"Bearer {access_token}"})).json()
            ext_id = str(prof.get("id") or "")
            nickname = str(prof.get("name") or prof.get("login") or "")
            ext_email = str(prof.get("email") or "").strip().lower() or None
        elif provider == "google":
            tok = await client.post(
                "https://oauth2.googleapis.com/token",
                data={
                    "client_id": raw.get("google_client_id"),
                    "client_secret": raw.get("google_client_secret"),
                    "code": code,
                    "grant_type": "authorization_code",
                    "redirect_uri": callback_url,
                },
            )
            access_token = (tok.json() or {}).get("access_token")
            if not access_token:
                raise HTTPException(400, "Google 授权换取令牌失败")
            prof = (await client.get("https://www.googleapis.com/oauth2/v3/userinfo", headers={"Authorization": f"Bearer {access_token}"})).json()
            ext_id = str(prof.get("sub") or "")
            nickname = str(prof.get("name") or prof.get("email") or "")
            ext_email = str(prof.get("email") or "").strip().lower() or None
        elif provider == "linuxdo":
            tok = await client.post(
                "https://connect.linux.do/oauth2/token",
                data={
                    "client_id": raw.get("linuxdo_client_id"),
                    "client_secret": raw.get("linuxdo_client_secret"),
                    "code": code,
                    "grant_type": "authorization_code",
                    "redirect_uri": callback_url,
                },
            )
            access_token = (tok.json() or {}).get("access_token")
            if not access_token:
                raise HTTPException(400, "LinuxDo 授权换取令牌失败")
            prof = (await client.get("https://connect.linux.do/api/user", headers={"Authorization": f"Bearer {access_token}"})).json()
            ext_id = str(prof.get("id") or prof.get("username") or "")
            nickname = str(prof.get("name") or prof.get("username") or "")
            ext_email = str(prof.get("email") or "").strip().lower() or None
        elif provider == "wechat":
            tok = await client.get(
                "https://api.weixin.qq.com/sns/oauth2/access_token",
                params={
                    "appid": raw.get("wechat_app_id"),
                    "secret": raw.get("wechat_app_secret"),
                    "code": code,
                    "grant_type": "authorization_code",
                },
            )
            tdata = tok.json() or {}
            ext_id = str(tdata.get("unionid") or tdata.get("openid") or "")
            access_token = str(tdata.get("access_token") or "")
            openid = str(tdata.get("openid") or "")
            if access_token and openid:
                uinfo = (await client.get("https://api.weixin.qq.com/sns/userinfo", params={"access_token": access_token, "openid": openid, "lang": "zh_CN"})).json() or {}
                nickname = str(uinfo.get("nickname") or "微信用户")

    if not ext_id:
        raise HTTPException(400, "未能获取第三方平台用户标识")

    synthetic_username = f"{provider}_{ext_id}"[:96]
    user = await User.get_or_none(username=synthetic_username)
    if user is None:
        usable_email = ext_email if (ext_email and not await User.filter(email=ext_email).exists()) else None
        user = await User.create(
            username=synthetic_username,
            nickname=(nickname or synthetic_username)[:96],
            email=usable_email,
            password_hash=hash_password(secrets.token_urlsafe(32)),
            is_super_admin=False,
        )
        await create_owned_team(user.id)
    elif ext_email and not user.email and not await User.filter(email=ext_email).exists():
        user.email = ext_email
        await user.save(update_fields=["email", "updated_at"])

    login_out = await auth_service.issue_session(user)
    site_base = str(raw.get("site_url") or "").strip().rstrip("/")
    if not site_base:
        site_base = f"{request.url.scheme}://{request.url.hostname}:3000" if request.url.port == 9000 else f"{request.url.scheme}://{request.url.netloc}"
    return RedirectResponse(f"{site_base}/#/login?oauth_token={login_out.token}&redirect={redirect_path}")


@router.post("/logout", summary="退出登录", response_model=ResponseSchema[None])
async def logout(request: Request):
    await auth_service.logout(extract_bearer_token(request))
    return ResponseSchema(data=None, message="已退出登录")
