"""系统设置管理与公开站点品牌信息 API。"""

from typing import Any, Literal
from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, Field

from auth.deps import require_super_admin
from services.system_settings import (
    default_login_agreements,
    get_admin_system_settings,
    get_public_legal_documents,
    get_public_system_settings,
    list_email_templates,
    render_email_template_content,
    restore_email_template,
    reveal_system_secret,
    save_email_template,
    send_templated_email,
    test_smtp_connection,
    test_storage_connectivity,
    update_system_settings,
    load_raw_system_settings,
)
from utils.response_format import ResponseSchema

router = APIRouter()
_SUPER_ADMIN = Depends(require_super_admin)


class SystemSettingsUpdateIn(BaseModel):
    settings: dict[str, Any] = Field(default_factory=dict)
    clear_secrets: list[str] = Field(default_factory=list)


class SystemSecretRevealIn(BaseModel):
    field: str = Field(min_length=1, max_length=64)


class EmailTemplateSaveIn(BaseModel):
    subject: str = Field(min_length=1, max_length=200)
    html: str = Field(min_length=1, max_length=40000)


class EmailTemplatePreviewIn(BaseModel):
    event: str = Field(min_length=1, max_length=64)
    subject: str = Field(min_length=1, max_length=200)
    html: str = Field(min_length=1, max_length=40000)


class SmtpTestIn(BaseModel):
    smtp: dict[str, Any] = Field(default_factory=dict)
    recipient: str | None = None
    event: str = "verify_code"


class StorageTestIn(BaseModel):
    target: Literal["local", "aliyun_oss", "s3"] = "aliyun_oss"
    config: dict[str, Any] = Field(default_factory=dict)


@router.get("/public", summary="获取公开站点品牌与认证开关配置", response_model=ResponseSchema[dict])
async def read_public_system_settings(response: Response):
    response.headers["Cache-Control"] = "no-store"
    return ResponseSchema(data=await get_public_system_settings())


@router.get("/legal-documents", summary="获取公开软件产品信息与权属协议文档", response_model=ResponseSchema[dict])
async def read_public_legal_documents(response: Response):
    response.headers["Cache-Control"] = "no-store"
    return ResponseSchema(data=await get_public_legal_documents())


@router.get("/default-agreements", summary="获取官方标准服务协议与知识产权权属模板（超管）", dependencies=[_SUPER_ADMIN], response_model=ResponseSchema[dict])
async def read_default_login_agreements(response: Response):
    response.headers["Cache-Control"] = "no-store"
    raw = await load_raw_system_settings()
    site_name = str(raw.get("site_name") or "猫影短剧").strip() or "猫影短剧"
    return ResponseSchema(data={"items": default_login_agreements(site_name)})


@router.get("", summary="获取完整系统设置（超管）", dependencies=[_SUPER_ADMIN], response_model=ResponseSchema[dict])
async def read_admin_system_settings(response: Response):
    response.headers["Cache-Control"] = "no-store"
    return ResponseSchema(data=await get_admin_system_settings())


@router.put("", summary="更新系统设置（超管）", dependencies=[_SUPER_ADMIN], response_model=ResponseSchema[dict])
async def write_admin_system_settings(payload: SystemSettingsUpdateIn, response: Response):
    response.headers["Cache-Control"] = "no-store"
    return ResponseSchema(data=await update_system_settings(payload.settings, payload.clear_secrets))


@router.post("/reveal-secret", summary="按需查看单个已配置系统密钥（超管）", dependencies=[_SUPER_ADMIN], response_model=ResponseSchema[dict])
async def read_single_admin_system_secret(payload: SystemSecretRevealIn, response: Response):
    response.headers["Cache-Control"] = "no-store"
    return ResponseSchema(data=await reveal_system_secret(payload.field))


@router.get("/email-templates", summary="获取邮件 HTML 模板列表（超管）", dependencies=[_SUPER_ADMIN], response_model=ResponseSchema[dict])
async def read_email_templates(response: Response):
    response.headers["Cache-Control"] = "no-store"
    return ResponseSchema(data=await list_email_templates())


@router.put("/email-templates/{event}", summary="保存自定义邮件主题与 HTML 模板（超管）", dependencies=[_SUPER_ADMIN], response_model=ResponseSchema[dict])
async def write_email_template(event: str, payload: EmailTemplateSaveIn, response: Response):
    response.headers["Cache-Control"] = "no-store"
    return ResponseSchema(data=await save_email_template(event, payload.subject, payload.html))


@router.post("/email-templates/{event}/restore", summary="恢复官方默认邮件模板（超管）", dependencies=[_SUPER_ADMIN], response_model=ResponseSchema[dict])
async def reset_email_template(event: str, response: Response):
    response.headers["Cache-Control"] = "no-store"
    return ResponseSchema(data=await restore_email_template(event))


@router.post("/email-templates/preview", summary="实时预览邮件主题与 HTML 模板（超管）", dependencies=[_SUPER_ADMIN], response_model=ResponseSchema[dict])
async def preview_email_template(payload: EmailTemplatePreviewIn):
    raw = await load_raw_system_settings()
    return ResponseSchema(
        data=render_email_template_content(
            event=payload.event,
            subject=payload.subject,
            html_body=payload.html,
            site_name=str(raw.get("site_name") or "猫影短剧"),
            contact_info=str(raw.get("contact_info") or "官方客服"),
        )
    )


@router.post("/email/test-connection", summary="测试 SMTP 服务器连接（超管）", dependencies=[_SUPER_ADMIN], response_model=ResponseSchema[dict])
async def check_smtp_connection(payload: SmtpTestIn):
    return ResponseSchema(data=await test_smtp_connection(payload.smtp))


@router.post("/email/send-test", summary="发送测试邮件（超管）", dependencies=[_SUPER_ADMIN], response_model=ResponseSchema[dict])
async def trigger_test_email(payload: SmtpTestIn):
    if not payload.recipient or not payload.recipient.strip():
        from fastapi import HTTPException
        raise HTTPException(400, "请输入测试收件人邮箱地址")
    return ResponseSchema(
        data=await send_templated_email(
            event=payload.event if payload.event in ("verify_code", "password_reset", "recharge_success", "balance_low") else "verify_code",
            recipient=payload.recipient.strip(),
            smtp_override=payload.smtp,
        )
    )


@router.post("/storage/test", summary="测试阿里云 OSS 或 S3/R2 对象存储连通性（超管）", dependencies=[_SUPER_ADMIN], response_model=ResponseSchema[dict])
async def check_storage_connection(payload: StorageTestIn):
    return ResponseSchema(data=await test_storage_connectivity(payload.target, payload.config))
