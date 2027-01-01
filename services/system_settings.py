"""系统设置与邮件模板、SMTP 发信、S3/OSS 存储连通性核验服务。"""

from __future__ import annotations

import asyncio
from collections import OrderedDict
from datetime import datetime, timezone
from email.header import Header
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formataddr
import hashlib
import hmac
import html
from pathlib import Path
import re
import secrets
import smtplib
import ssl
import time
from typing import Any
from urllib.parse import quote, urlsplit

import httpx
from fastapi import HTTPException
from tortoise import Tortoise

from config import settings
from models.config import GeneralConfig
from models.system_setting import SystemSetting

SYSTEM_CONFIG_ROW_KEY = "global_config"
EMAIL_TEMPLATES_ROW_KEY = "email_templates"

SECRET_FIELDS: tuple[str, ...] = (
    "wechat_app_secret",
    "wechat_mp_token",
    "wechat_mp_aes_key",
    "linuxdo_client_secret",
    "github_client_secret",
    "google_client_secret",
    "smtp_password",
    "wxpay_api_v3_key",
    "wxpay_private_key",
    "wxpay_public_key",
    "alipay_private_key",
    "mapay_key",
    "alipay_public_key",
    "oss_access_key_secret",
    "oss_cdn_auth_key",
    "s3_secret_access_key",
    "turnstile_secret_key",
)

_PLACEHOLDER_RE = re.compile(r"\{\{\s*([a-zA-Z][a-zA-Z0-9_]*)\s*\}\}")
_MAX_OTP_ENTRIES = 10000
_MAX_OTP_FAILURES = 5
_EMAIL_CODES: OrderedDict[str, tuple[str, float, int]] = OrderedDict()
_PASSWORD_RESET_CODES: OrderedDict[str, tuple[str, float, int]] = OrderedDict()
_LOW_BALANCE_NOTIFIED_AT: dict[int, float] = {}
_TABLE_READY = False


def _store_otp_code(store: OrderedDict[str, tuple[str, float, int]], addr: str, code: str, expires_at: float) -> None:
    now = time.time()
    for k, entry in list(store.items()):
        exp = entry[1]
        if exp <= now:
            store.pop(k, None)
    store[addr] = (code, expires_at, 0)
    store.move_to_end(addr)
    while len(store) > _MAX_OTP_ENTRIES:
        store.popitem(last=False)


def _verify_otp_code(store: OrderedDict[str, tuple[str, float, int]], email: str, code: str) -> bool:
    """恒定时间校验验证码：连续输错 5 次立即作废该验证码，防止分布式 6 位数字暴力穷举。"""
    addr = (email or "").strip().lower()
    given = (code or "").strip()
    if not addr or not given:
        return False
    now = time.time()
    for k, entry in list(store.items()):
        if entry[1] <= now:
            store.pop(k, None)
    raw_entry = store.get(addr)
    if not raw_entry:
        return False
    # 兼容测试中直接写入的二元组 (code, exp)
    if len(raw_entry) == 2:
        expected, exp = raw_entry[0], raw_entry[1]
        fails = 0
    else:
        expected, exp, fails = raw_entry
    if now > exp:
        store.pop(addr, None)
        return False
    if not hmac.compare_digest(str(expected), given):
        next_fails = int(fails) + 1
        if next_fails >= _MAX_OTP_FAILURES:
            store.pop(addr, None)
        else:
            store[addr] = (expected, exp, next_fails)
        return False
    store.pop(addr, None)
    return True


def _email_html_card(accent: str, title: str, inner_html: str) -> str:
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <style>
    body {{ margin: 0; padding: 24px; background: #f4f4f5; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", sans-serif; color: #18181b; }}
    .container {{ max-width: 600px; margin: 0 auto; background: #ffffff; border-radius: 14px; overflow: hidden; box-shadow: 0 8px 30px rgba(15, 23, 42, 0.08); }}
    .header {{ background: {accent}; color: #ffffff; padding: 26px 32px; }}
    .header h1 {{ margin: 0; font-size: 22px; line-height: 1.3; }}
    .content {{ padding: 30px 32px; font-size: 15px; line-height: 1.75; color: #27272a; }}
    .code-box {{ margin: 18px 0; padding: 16px 20px; border-radius: 12px; background: #f4f4ff; color: {accent}; font-size: 30px; font-weight: 700; letter-spacing: 8px; text-align: center; }}
    .button {{ display: inline-block; margin-top: 12px; padding: 11px 20px; border-radius: 9px; background: {accent}; color: #ffffff; text-decoration: none; font-weight: 600; }}
    .muted {{ color: #71717a; font-size: 13px; }}
    .footer {{ padding: 16px 32px; background: #fafafa; border-top: 1px solid #f1f1f4; color: #a1a1aa; font-size: 12px; }}
  </style>
</head>
<body>
  <div class="container">
    <div class="header"><h1>{title}</h1></div>
    <div class="content">
{inner_html}
    </div>
    <div class="footer">此邮件由 {{{{site_name}}}} 系统自动发送，请勿直接回复。如有疑问请联系 {{{{contact_info}}}}。</div>
  </div>
</body>
</html>"""


OFFICIAL_EMAIL_TEMPLATES: dict[str, dict[str, Any]] = {
    "verify_code": {
        "event": "verify_code",
        "title": "注册 / 登录邮箱验证码",
        "category": "认证安全",
        "description": "用户通过邮箱注册账号、绑定邮箱或验证码登录时发送。",
        "subject": "【{{site_name}}】您的邮箱验证码：{{verification_code}}",
        "placeholders": ["site_name", "recipient_name", "verification_code", "expires_in_minutes", "contact_info"],
        "sample": {
            "recipient_name": "创作者",
            "verification_code": "682941",
            "expires_in_minutes": "10",
        },
        "html": _email_html_card(
            "#5b5cf6",
            "邮箱安全验证",
            """      <p>{{recipient_name}}，您好：</p>
      <p>您正在 <strong>{{site_name}}</strong> 进行邮箱身份验证，本次验证码为：</p>
      <div class="code-box">{{verification_code}}</div>
      <p>验证码将在 <strong>{{expires_in_minutes}} 分钟</strong>后失效，请勿向他人泄露。</p>
      <p class="muted">如非您本人操作，请直接忽略此邮件。</p>""",
        ),
    },
    "password_reset": {
        "event": "password_reset",
        "title": "密码重置邮件",
        "category": "认证安全",
        "description": "用户发起忘记密码时发送重置链接或校验码。",
        "subject": "【{{site_name}}】重置您的账号密码",
        "placeholders": ["site_name", "recipient_name", "reset_url", "verification_code", "expires_in_minutes", "contact_info"],
        "sample": {
            "recipient_name": "安宁",
            "reset_url": "http://localhost:3000/#/login?mode=reset&code=839204",
            "verification_code": "839204",
            "expires_in_minutes": "15",
        },
        "html": _email_html_card(
            "#7c3aed",
            "重置账号密码",
            """      <p>{{recipient_name}}，您好：</p>
      <p>我们收到了您重置 <strong>{{site_name}}</strong> 登录密码的请求，校验码为 <strong>{{verification_code}}</strong>，您也可以点击下方按钮完成重置：</p>
      <p><a class="button" href="{{reset_url}}">立即重置密码</a></p>
      <p class="muted">该链接将在 {{expires_in_minutes}} 分钟后失效；若非本人操作，您的原密码仍然安全。</p>""",
        ),
    },
    "recharge_success": {
        "event": "recharge_success",
        "title": "账户充值到账通知",
        "category": "账单计费",
        "description": "微信支付或支付宝充值订单支付成功后自动发送。",
        "subject": "【{{site_name}}】充值到账通知（¥{{amount}}）",
        "placeholders": ["site_name", "recipient_name", "amount", "balance", "order_no", "paid_at", "contact_info"],
        "sample": {
            "recipient_name": "猫影工作室",
            "amount": "100.00",
            "balance": "887.02",
            "order_no": "NV20261213151001",
            "paid_at": "2026-12-13 15:10:00",
        },
        "html": _email_html_card(
            "#059669",
            "充值已到账",
            """      <p>{{recipient_name}}，您好：</p>
      <p>您在 <strong>{{site_name}}</strong> 的充值订单已完成入账：</p>
      <ul>
        <li>充值金额：<strong>¥{{amount}}</strong></li>
        <li>当前团队可用余额：<strong>¥{{balance}}</strong></li>
        <li>订单编号：<code>{{order_no}}</code></li>
        <li>到账时间：{{paid_at}}</li>
      </ul>""",
        ),
    },
    "balance_low": {
        "event": "balance_low",
        "title": "团队余额不足预警",
        "category": "账单计费",
        "description": "团队余额低于预设阈值时提醒管理员及时充值，避免批量生成中断。",
        "subject": "【{{site_name}}】团队可用余额不足提醒（剩余 ¥{{balance}}）",
        "placeholders": ["site_name", "recipient_name", "team_name", "balance", "recharge_url", "contact_info"],
        "sample": {
            "recipient_name": "团队管理员",
            "team_name": "主创团队",
            "balance": "9.50",
            "recharge_url": "http://localhost:3000/#/orders",
        },
        "html": _email_html_card(
            "#d97706",
            "团队余额预警",
            """      <p>{{recipient_name}}，您好：</p>
      <p>您的团队「<strong>{{team_name}}</strong>」当前可用余额为 <strong>¥{{balance}}</strong>，为避免批量分镜生图与异步视频任务中断，建议及时充值。</p>
      <p><a class="button" href="{{recharge_url}}">前往工作台充值</a></p>""",
        ),
    },
}


_LEGACY_TERMS_STUB_MARKER = "3. **知识产权与资产安全**：您上传的原著剧本与生成的项目成片归您及所属团队所有"
_LEGACY_PRIVACY_STUB_MARKER = "3. **数据隔离**：多团队 SaaS 模式下，各团队项目资产、账单与自定义模型配置严格隔离。"
_LEGACY_USAGE_STUB_MARKER = "1. 禁止上传未经本人授权的真人人脸、声音用于数字人或音色克隆。"


def default_login_agreements(site_name: str = "猫影短剧") -> list[dict[str, str]]:
    brand = (site_name or "猫影短剧").strip() or "猫影短剧"
    return [
        {
            "id": "terms",
            "title": "用户服务协议",
            "content_md": (
                f"# {brand}用户服务协议\n\n"
                f"欢迎您使用{brand}（NovelVids AI 漫剧与短剧创作平台，以下简称“{brand}”或“本软件”）。在您注册、登录或使用本软件提供的各项 AI 辅助创作服务前，请仔细阅读并充分理解本协议全部内容，特别是关于**知识产权与生成内容权属归属于制作者**的条款。\n\n"
                "## 1. 导言与适用范围\n\n"
                f"1.1 本协议适用于您（以下简称“您”“用户”或“制作者”）使用{brand}（NovelVids）软件及相关服务，包括官方或授权运营方提供的在线工作台服务，以及您基于 MIT 开源许可证（MIT License）在本地或自有服务器部署运行的软件版本。\n\n"
                f"1.2 当您注册、登录、部署或实际使用{brand}进行内容创作时，即视为您已阅读并同意本协议，特别是第 9 条关于软件 MIT 开源许可与您制作生成内容知识产权归属的约定。\n\n"
                "## 2. 软件产品与服务内容\n\n"
                f"2.1 {brand}是一款面向漫剧、短剧与数字影视创作者的 AI 全流程创作生产软件，核心功能涵盖故事与剧本改编、角色/场景/道具视觉资产设定、导演分镜设计、AI 图像生成、AI 语音配音与音效增强、AI 视频片段生成、视频重制拆解、画质增强与短剧出海多语种译制及成片合成导出。\n\n"
                "2.2 本软件支持多模态生成模型编排与项目管理，具体功能模块、可选模型与参数规格以本软件当前版本实际展示为准。\n\n"
                "## 3. 账号注册、登录与团队空间\n\n"
                "3.1 您应使用真实、合法的身份信息或有效邮箱/授权凭证注册并妥善保管账号密码，因您自身保管不当导致的损失由您自行承担。\n\n"
                "3.2 本软件支持个人创作空间与多成员团队协作空间。团队管理员可邀请成员并分配角色权限，项目数据按所属创作空间进行访问隔离。\n\n"
                "## 4. 输入素材与合法授权承诺\n\n"
                f"4.1 您承诺向{brand}上传、输入或引用的全部文字、小说、剧本、提示词、图片、音频、视频等素材（统称“输入内容”）均由您原创，或已依法取得原权利人完整、合法、有效的授权。\n\n"
                "4.2 未经权利人明确许可，您不得上传或使用侵犯他人著作权、商标权、肖像权、声音权、姓名权、名誉权、隐私权或商业秘密的素材。\n\n"
                "## 5. AI 模型调用、计费与结算\n\n"
                "5.1 若本软件部署环境启用了付费计费功能，各项 AI 能力按界面公示的计费方式（按 Token、按张、按秒、按分钟或按条）及单价扣减账户或团队余额。\n\n"
                "5.2 请您在提交生成任务前核对模型配置与预估消耗；任务一经提交并成功产出结果，除系统故障导致的计费差错外，不支持无理由退费。\n\n"
                "## 6. 用户行为规范与内容安全\n\n"
                "6.1 您在使用本软件制作漫剧、短剧及音视频内容时，应严格遵守中华人民共和国及相关适用司法管辖区的法律法规，不得制作、复制、发布或传播危害国家安全、淫秽色情、暴力恐怖、赌博诈骗、诽谤侮辱、侵害未成年人合法权益或违反公序良俗的内容。\n\n"
                "6.2 若发现利用本软件从事违法违规活动，运营方有权依法采取警告、限制功能、暂停或终止账号服务等措施。\n\n"
                "## 7. 人工智能生成合成内容标识与合规发布\n\n"
                "7.1 您理解并知悉，使用本软件 AI 模型产出的图文及音视频属于人工智能生成合成内容。对外公开发布或分发作品时，您应遵守《人工智能生成合成内容标识办法》等适用法规及目标分发平台（包括但不限于短视频、短剧、漫剧与长视频平台）的声明规则，主动声明 AI 辅助制作属性，不得恶意篡改或损毁依法添加的合规元数据标识。\n\n"
                "## 8. 数据存储、安全与隐私保护\n\n"
                f"8.1 {brand}采取访问鉴权、传输加密与多租户隔离机制保护您的创作项目、剧本、资产设定与成片文件安全，具体个人信息处理规则详见《隐私政策》。\n\n"
                "## 9. 知识产权\n\n"
                f"9.1 **软件开源许可与平台知识产权**：{brand}（NovelVids）是一款采用 **MIT 开源许可证（MIT License）** 发布的开源 AI 漫剧与短剧创作软件。本软件源代码及随附技术文档的著作权归原作者与开源贡献者（Anning01 and NovelVids contributors）所有，并依据 MIT 开源许可证向任何获得本软件副本的个人或组织免费授予使用、复制、修改、合并、发布、分发及部署的权利（须在软件副本中保留原始版权声明与 MIT 许可声明）。在线运营站点的服务品牌标识、域名、网页运营版式及托管基础设施权益归对应站点运营方所有；集成的第三方组件或外部 AI 模型服务，其各自底层技术权利归对应权利人所有。\n\n"
                f"9.2 **输入内容与生成内容的权属归属（归制作者所有）**：无论您使用的是{brand}在线服务版，还是基于 MIT 开源许可证部署的本地/私有化工作台版本，在您使用{brand}期间，您可以向{brand}提交文字、小说、剧本、提示词、图片、音视频等内容（合称“输入内容”），{brand}接收并响应您的输入内容与创作指令而生成或辅助制作剧本、角色与场景视觉设定、分镜、图片、音频、配音、视频及漫剧/短剧成片等内容（合称“生成内容”），具体的输入内容、生成内容类型以产品功能实际情况为准。您理解并承诺，输入内容以及您在使用{brand}制作、导出与发布的内容，包括但不限于文字、剧本、图片、视频、音频等各种形式的内容及其中包含的音乐、声音、台词、角色形象、视觉设计、对话等所有组成部分，均由您原创或已获合法授权，不存在任何违反法律法规规定、侵犯他人合法权益（包括但不限于著作权、专利权、商标权等知识产权及肖像权、声音权等人格权、个人信息权益等其他权益）、违反公序良俗的内容。**在法律法规规定允许的范围内，您使用{brand}的输入内容、生成内容（含使用本软件制作生成的全部漫剧、短剧、图文及音视频作品）及发布的信息内容的全部知识产权（包括著作权之全部人身权与财产权）及由此产生的其他财产权益与商业化收益（如有），均完整归属于您（即实际制作者）或依法享有该知识产权的权利人所有；{brand}软件原作者、开源贡献者及在线平台运营方均不对您制作生成的作品主张任何著作权、所有权或商业收益分成。**\n\n"
                f"9.3 **商业化发行、版权备案与维权权利确认**：作为使用{brand}制作产出之生成内容及漫剧/短剧成片的权利人，您有权自行或授权第三方对上述作品开展全渠道商业化运营，包括但不限于在各大漫剧平台、短剧平台、短视频平台、长视频平台及海内外发行渠道进行上传发布、版权登记、剧目审核备案、付费点播、广告变现、商业授权、转授权及衍生开发。若第三方未经许可盗用、搬运或侵害您使用{brand}制作的作品权益，您有权以自身名义独立投诉、维权及主张赔偿。\n\n"
                f"9.4 **服务运行技术许可与团队协作权属**：为完成您主动发起的项目保存、云端渲染、预览播放与成片导出，您授权{brand}在提供本软件技术服务所必需的范围内存储、转换与传输相关项目文件；该技术处理不构成任何知识产权转移，本平台亦不会将您的私有剧本或未公开成片用于平台自身的商业发行。若您在团队空间内进行协作生产，作品在团队与成员之间的内部权利归属依您与所属团队的合同或管理约定执行；无特别约定的，归发起并承担该任务创作资源的主体所有。\n\n"
                "## 10. 免责声明与责任限制\n\n"
                "10.1 鉴于人工智能生成技术本身的特性，模型输出可能受提示词与随机采样影响，请您在正式商业发行前对画质、台词、字幕及权利合规性进行人工审校。\n\n"
                "10.2 基于生成式人工智能模型的技术原理，不同用户在输入相同或相似指令时，底层模型可能独立生成局部近似的元素；您对自身创作成果享有的上述权利，不排斥其他用户对其独立创作成果依法享有的正当权益。\n\n"
                "10.3 若因您提交的输入内容未获合法授权、侵犯第三方合法权益或违反法律法规而引发争议或索赔，由您独立承担相应责任，软件原作者、开源贡献者及平台运营方不承担因此产生的连带责任。\n\n"
                "## 11. 协议更新与争议解决\n\n"
                "11.1 运营方可根据法律法规变化或产品功能迭代更新本协议并在软件内公示。因本协议引起的争议，双方应友好协商解决；协商不成的，提交运营方所在地有管辖权的人民法院诉讼解决。"
            ),
        },
        {
            "id": "ip-ownership",
            "title": "AI 生成内容知识产权与权属协议",
            "content_md": (
                f"# {brand} AI 生成内容知识产权与权属协议\n\n"
                f"本协议作为《{brand}用户服务协议》的核心权属组成部分，专用于明确用户（制作者）使用{brand}（NovelVids AI 漫剧与短剧全流程创作软件）制作产出之漫剧、短剧及图文音视频作品的知识产权归属。\n\n"
                "## 1. AI 制作软件产品确认\n\n"
                f"1.1 **软件名称与开源许可**：{brand}（NovelVids Studio · AI 漫剧与短剧创作软件），软件源代码采用 **MIT 开源许可证（MIT License）** 授权发布，同时提供在线工作台与本地/私有化部署形态。\n\n"
                "1.2 **软件功能形态**：提供小说/剧本改编、角色与场景资产设定、分镜设计、AI 图像生成、AI 语音配音与音效合成、AI 视频生成、剪辑增强及漫剧/短剧成片导出的全流程 AI 制作工具软件。\n\n"
                "## 2. 软件与用户创作成果的知识产权归属\n\n"
                f"2.1 **软件代码与品牌权利**：{brand}软件源代码著作权归原作者及开源贡献者所有，按 MIT 开源许可证开放授权；在线运营站点品牌标识与托管服务归对应站点运营方所有。MIT 开源许可证不对用户使用本软件产出的任何作品施加著作权限制或附加义务。\n\n"
                f"2.2 **制作生成内容权属明文归您（制作者）所有**：无论您使用{brand}在线服务版还是 MIT 开源本地/私有化部署版，在您使用{brand}期间，您向{brand}提交的文字、剧本、提示词、图片、音视频等输入内容，以及通过{brand}制作生成的剧本、角色/场景设定图、分镜图、配音音频、视频片段及合成导出的漫剧、短剧成片等全部生成内容，**在法律法规规定允许的范围内，其全部著作权、邻接权等知识产权及由此产生的全部商业化运营收益与其他财产权益，均完整归属于您（实际制作者/创作者）或依法享有该知识产权的权利人所有。**{brand}软件原作者、开源贡献者及平台运营方均不对您的生成内容主张任何著作权、独占权或收益分成。\n\n"
                "## 3. 漫剧与短剧商业化发行及平台审核授权确认\n\n"
                f"3.1 您有权将使用{brand}制作生成的漫剧、短剧、动态漫画、宣传海报及音视频成片自由投放到任何第三方平台（包括但不限于抖音、红果短剧、快手、微信视频号、腾讯视频、爱奇艺、优酷、哔哩哔哩、各类漫画漫剧平台及海外流媒体平台）进行公开发布、作品版权登记、平台权属资质报备、付费解锁、广告分成及商业转授权。\n\n"
                "3.2 您承诺用于制作的原始输入素材均为您原创或已取得合法授权，不存在侵犯第三方著作权、商标权、肖像权或违反法律法规的情形，并按发布平台规范履行 AI 生成合成内容标识义务。"
            ),
        },
        {
            "id": "privacy",
            "title": "隐私政策",
            "content_md": (
                f"# {brand}隐私政策\n\n"
                f"我们高度重视您的个人信息与短剧/漫剧创作资产安全。本政策说明{brand}如何收集、使用、存储和保护您的信息。\n\n"
                "## 1. 信息收集与使用目的\n\n"
                "1.1 **账号与身份核验**：当您注册或登录时，我们收集用户名、昵称、电子邮箱或第三方授权标识及不可逆加密后的凭证，用于维持登录会话与团队权限校验。\n\n"
                "1.2 **创作项目与生成任务**：您上传或输入的剧本、提示词、参考图片、参考音视频与分镜配置仅用于执行您主动发起的保存、模型推理与成片合成任务。\n\n"
                "1.3 **账务与安全日志**：在开启计费或团队管理模式时，系统记录任务用量流水、订单状态及必要的请求安全日志，用于账单核对与防滥用保护。\n\n"
                "## 2. 创作素材存储与多团队数据隔离\n\n"
                "2.1 您上传的参考素材与生成的图文音视频成果存储在受控存储目录或配置的对象存储桶中，临时上传缓存按生命周期自动清理。\n\n"
                "2.2 多团队模式下，不同团队的项目剧本、角色资产、成片库、账单记录与自定义模型密钥严格隔离，未获授权的其他用户无法查看或调用您的私有创作成果。\n\n"
                "## 3. 第三方模型调用说明\n\n"
                "3.1 当您选择并触发特定 AI 大模型、生图、生视频或语音服务时，执行该次生成所必需的提示词与参考媒体会经加密通道传输至您或平台所配置的模型接口，仅用于完成当次生成任务。\n\n"
                "## 4. 账号与数据申请及联系方式\n\n"
                "4.1 您有权随时在软件内查阅、导出、修改或删除您的创作项目与资产，亦可通过本软件公示的客服或运营联系渠道申请查阅、更正、删除个人信息或注销账号。收到申请并核验身份后，我们将在法定期限内予以处理与答复。"
            ),
        },
        {
            "id": "usage-policy",
            "title": "AI 生成内容使用规范",
            "content_md": (
                f"# {brand} AI 生成内容使用规范\n\n"
                "1.1 **合法素材原则**：禁止上传未经权利人授权的真人人脸照片、真人声音样本或受版权保护的他人影视原片用于侵权克隆、盗版洗稿或虚假冒充。\n\n"
                "1.2 **合规标识原则**：对外公开发布 AI 生成或辅助制作的漫剧、短剧与音视频作品时，请遵守《人工智能生成合成内容标识办法》及发布平台规则，如实勾选或保留 AI 生成合成声明。\n\n"
                "1.3 **内容红线原则**：严禁利用 AI 生成涉政违规、色情低俗、暴恐血腥、赌博诈骗、恶意造谣诽谤及侵害未成年人身心健康的内容。"
            ),
        },
    ]


def _upgrade_legacy_default_agreements(docs: Any, site_name: str = "猫影短剧") -> list[dict[str, str]]:
    defaults = default_login_agreements(site_name)
    if not isinstance(docs, list) or not docs:
        return defaults
    default_by_id = {item["id"]: item for item in defaults}
    upgraded: list[dict[str, str]] = []
    upgraded_terms = False
    seen_ids: set[str] = set()
    for raw_doc in docs:
        if not isinstance(raw_doc, dict):
            continue
        doc_id = str(raw_doc.get("id") or "").strip()
        content = str(raw_doc.get("content_md") or "").strip()
        seen_ids.add(doc_id)
        if doc_id == "terms" and _LEGACY_TERMS_STUB_MARKER in content and "9.2" not in content:
            upgraded.append(dict(default_by_id["terms"]))
            upgraded_terms = True
        elif doc_id == "privacy" and _LEGACY_PRIVACY_STUB_MARKER in content and "## 4." not in content:
            upgraded.append(dict(default_by_id["privacy"]))
        elif doc_id == "usage-policy" and _LEGACY_USAGE_STUB_MARKER in content and "1.1" not in content:
            upgraded.append(dict(default_by_id["usage-policy"]))
        else:
            upgraded.append({
                "id": doc_id or "terms",
                "title": str(raw_doc.get("title") or "服务协议"),
                "content_md": content,
            })
    if upgraded_terms and "ip-ownership" not in seen_ids:
        insert_idx = 1 if upgraded and upgraded[0]["id"] == "terms" else len(upgraded)
        upgraded.insert(insert_idx, dict(default_by_id["ip-ownership"]))
    return upgraded or defaults


def _read_key_or_path(inline_val: str, path_val: str) -> str:
    cleaned = (inline_val or "").strip()
    if cleaned:
        return cleaned
    cleaned_path = (path_val or "").strip()
    if cleaned_path:
        try:
            key_path = Path(cleaned_path)
            if key_path.is_file():
                return key_path.read_text(encoding="utf-8").strip()
        except Exception:
            pass
    return ""


def default_system_settings() -> dict[str, Any]:
    return {
        # 1. 通用与品牌设置
        "site_name": settings.APP_NAME or "猫影短剧",
        "site_short_name": "猫影",
        "site_subtitle": "NOVEL STUDIO",
        "page_title": "猫影短剧 | AI 短剧创作工作台",
        "site_url": "http://localhost:3000",
        "api_endpoint": "http://localhost:9000",
        "site_logo": "",
        "prompt_language": "zh",
        "contact_info": "客服 QQ：864399407",
        "doc_url": "",
        "icp_beian": "",

        # 2. 登录条款与隐私协议
        "login_agreement_enabled": False,
        "login_agreement_mode": "checkbox",  # "checkbox" | "modal"
        "login_agreement_updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        "login_agreements": default_login_agreements(),

        # 3. 注册与第三方登录配置
        "registration_enabled": bool(settings.PASSWORD_SIGNUP_ENABLED),
        "email_verify_enabled": False,
        "password_reset_enabled": False,
        "turnstile_enabled": False,
        "turnstile_site_key": "",
        "turnstile_secret_key": "",
        "email_suffix_whitelist": [],
        "default_team_balance": 0.0,

        # 微信登录（服务号扫码 / 开放平台扫码）
        "wechat_login_enabled": False,
        "wechat_login_mode": "mp",  # "mp" (公众号扫码关注) | "open" (开放平台PC网站扫码)
        "wechat_app_id": "",
        "wechat_app_secret": "",
        "wechat_mp_token": "",
        "wechat_mp_aes_key": "",
        "wechat_redirect_url": "",

        # 第三方 OAuth 登录 (LinuxDo / GitHub / Google)
        "linuxdo_oauth_enabled": False,
        "linuxdo_client_id": "",
        "linuxdo_client_secret": "",
        "linuxdo_redirect_url": "",

        "github_oauth_enabled": False,
        "github_client_id": "",
        "github_client_secret": "",
        "github_redirect_url": "",

        "google_oauth_enabled": False,
        "google_client_id": "",
        "google_client_secret": "",
        "google_redirect_url": "",

        # 4. 邮件服务配置 (SMTP)
        "smtp_host": "",
        "smtp_port": 465,
        "smtp_encryption": "ssl",  # "ssl" | "starttls" | "none"
        "smtp_username": "",
        "smtp_password": "",
        "smtp_from_name": "猫影短剧",
        "smtp_from_email": "",

        # 5. 支付配置 (微信支付 + 支付宝支付)
        "payment_enabled": bool(getattr(settings, "WECHAT_PAY_MCH_ID", "") or getattr(settings, "WECHAT_PAY_MOCK", False)),
        "payment_min_amount": 1.0,
        "payment_max_amount": 50000.0,
        "payment_quick_amounts": [10, 50, 100, 300, 500, 1000],
        "payment_order_timeout_minutes": 15,

        "wxpay_enabled": bool(getattr(settings, "WECHAT_PAY_MCH_ID", "") or getattr(settings, "WECHAT_PAY_MOCK", False)),
        "wxpay_mode": "native",  # "native" | "jsapi"
        "wxpay_app_id": getattr(settings, "WECHAT_PAY_APP_ID", "") or "",
        "wxpay_mch_id": getattr(settings, "WECHAT_PAY_MCH_ID", "") or "",
        "wxpay_api_v3_key": getattr(settings, "WECHAT_PAY_API_V3_KEY", "") or "",
        "wxpay_serial_no": getattr(settings, "WECHAT_PAY_SERIAL_NO", "") or "",
        "wxpay_private_key": _read_key_or_path(
            getattr(settings, "WECHAT_PAY_PRIVATE_KEY", ""),
            getattr(settings, "WECHAT_PAY_PRIVATE_KEY_PATH", ""),
        ),
        "wxpay_public_key": _read_key_or_path(
            getattr(settings, "WECHAT_PAY_PUBLIC_KEY", ""),
            getattr(settings, "WECHAT_PAY_PUBLIC_KEY_PATH", ""),
        ),
        "wxpay_public_key_id": getattr(settings, "WECHAT_PAY_PUBLIC_KEY_ID", "") or "",
        "wxpay_notify_url": getattr(settings, "WECHAT_PAY_NOTIFY_URL", "") or "",

        "mapay_wxpay_enabled": False,
        "mapay_alipay_enabled": False,
        "mapay_api_base": "https://pay.mapay.cn/xpay/epay",
        "mapay_payment_mode": "mapi",  # "mapi" (API 扫码优先) | "submit" (收银台跳转)
        "mapay_pid": "",
        "mapay_key": "",
        "mapay_notify_url": "",
        "mapay_return_url": "",
        "mapay_wxpay_cid": "",
        "mapay_alipay_cid": "",
        "mapay_refund_enabled": False,
        "alipay_enabled": False,
        "alipay_mode": "precreate",  # "precreate" (当面付扫码) | "page" (电脑网站收银台)
        "alipay_app_id": "",
        "alipay_private_key": "",
        "alipay_public_key": "",
        "alipay_gateway": "https://openapi.alipay.com/gateway.do",
        "alipay_notify_url": "",
        "alipay_return_url": "",

        # 6. 对象存储配置 (本地 / 阿里云 OSS / S3 & Cloudflare R2 / 混合存储)
        "storage_driver": (
            "aliyun_oss"
            if (getattr(settings, "OSS_PROVIDER", "").strip().lower() == "aliyun" and getattr(settings, "OSS_BUCKET", ""))
            else (
                "s3"
                if (getattr(settings, "OSS_PROVIDER", "").strip().lower() in ("s3", "r2") and getattr(settings, "S3_BUCKET", "") and getattr(settings, "S3_ENDPOINT", ""))
                else "local"
            )
        ),
        "oss_endpoint": getattr(settings, "OSS_ENDPOINT", "") or "https://oss-cn-guangzhou.aliyuncs.com",
        "oss_internal_endpoint": getattr(settings, "OSS_INTERNAL_ENDPOINT", "") or "",
        "oss_bucket": getattr(settings, "OSS_BUCKET", "") or "",
        "oss_region": "cn-guangzhou",
        "oss_access_key_id": getattr(settings, "OSS_ACCESS_KEY_ID", "") or "",
        "oss_access_key_secret": getattr(settings, "OSS_ACCESS_KEY_SECRET", "") or "",
        "oss_public_base_url": getattr(settings, "OSS_PUBLIC_BASE_URL", "") or getattr(settings, "OSS_PUBLIC_BASE", "") or getattr(settings, "OSS_DOMAIN", "") or "",
        "oss_private_read": bool(getattr(settings, "OSS_PRIVATE_READ", False)),
        "oss_cdn_auth_enabled": bool(getattr(settings, "OSS_CDN_AUTH_ENABLED", False)),
        "oss_cdn_auth_key": getattr(settings, "OSS_CDN_AUTH_KEY", "") or "",
        "oss_cdn_auth_ttl_seconds": int(getattr(settings, "OSS_CDN_AUTH_TTL_SECONDS", 14400) or 14400),
        "oss_prefix": "media/",
        "oss_temp_expire_days": 2,
        "media_direct_redirect_enabled": bool(getattr(settings, "MEDIA_DIRECT_REDIRECT_ENABLED", True)),

        "s3_endpoint": getattr(settings, "S3_ENDPOINT", "") or "",
        "s3_region": getattr(settings, "S3_REGION", "auto") or "auto",
        "s3_bucket": getattr(settings, "S3_BUCKET", "") or "",
        "s3_access_key_id": getattr(settings, "S3_ACCESS_KEY_ID", "") or "",
        "s3_secret_access_key": getattr(settings, "S3_SECRET_ACCESS_KEY", "") or "",
        "s3_public_base_url": getattr(settings, "S3_PUBLIC_BASE", "") or "",
        "s3_prefix": "outputs/",
        "s3_force_path_style": bool(getattr(settings, "S3_FORCE_PATH_STYLE", False)),
        "hybrid_large_threshold_mb": 10,

        # 7. 版本更新与团队模型权限策略
        "release_banner_enabled": False,
        "team_model_config_enabled": True,
    }


async def ensure_system_settings_table() -> None:
    global _TABLE_READY
    if _TABLE_READY:
        return
    try:
        conn = Tortoise.get_connection("default")
    except Exception:
        return
    await conn.execute_script(
        """
        CREATE TABLE IF NOT EXISTS system_settings (
            key VARCHAR(128) NOT NULL PRIMARY KEY,
            value JSON NOT NULL,
            updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        """
    )
    _TABLE_READY = True


async def load_raw_system_settings() -> dict[str, Any]:
    await ensure_system_settings_table()
    base = default_system_settings()
    try:
        row = await SystemSetting.get_or_none(key=SYSTEM_CONFIG_ROW_KEY)
        general = await GeneralConfig.get_or_none(id=1)
    except Exception:
        return base
    has_explicit_sys_lang = False
    if row and isinstance(row.value, dict):
        has_explicit_sys_lang = row.value.get("prompt_language") in ("zh", "en")
        for k, v in row.value.items():
            if k in base and v is not None:
                base[k] = v
    if not has_explicit_sys_lang and general and general.prompt_language in ("zh", "en"):
        base["prompt_language"] = general.prompt_language
    base["login_agreements"] = _upgrade_legacy_default_agreements(
        base.get("login_agreements"),
        str(base.get("site_name") or "猫影短剧"),
    )
    return base


async def get_admin_system_settings() -> dict[str, Any]:
    raw = await load_raw_system_settings()
    out: dict[str, Any] = {}
    for k, v in raw.items():
        if k in SECRET_FIELDS:
            out[k] = ""
            out[f"{k}_configured"] = bool(str(v or "").strip())
        else:
            out[k] = v
    return out


async def reveal_system_secret(field: str) -> dict[str, str]:
    key = (field or "").strip()
    if key not in SECRET_FIELDS:
        raise HTTPException(400, "不支持查看该字段")
    raw = await load_raw_system_settings()
    return {
        "field": key,
        "value": str(raw.get(key) or ""),
    }


async def get_public_system_settings() -> dict[str, Any]:
    raw = await load_raw_system_settings()
    agreements = raw.get("login_agreements")
    if not isinstance(agreements, list) or not agreements:
        agreements = default_login_agreements()
    public_agreements = [
        {"id": str(item.get("id") or "terms"), "title": str(item.get("title") or "服务协议")}
        for item in agreements
        if isinstance(item, dict) and str(item.get("title") or "").strip()
    ]
    enabled_payment_methods: list[str] = []
    if raw.get("payment_enabled"):
        if raw.get("wxpay_enabled") or raw.get("mapay_wxpay_enabled"):
            enabled_payment_methods.append("wxpay")
        if raw.get("alipay_enabled") or raw.get("mapay_alipay_enabled"):
            enabled_payment_methods.append("alipay")

    return {
        "site_name": str(raw.get("site_name") or "猫影短剧"),
        "site_short_name": str(raw.get("site_short_name") or "猫影"),
        "site_subtitle": str(raw.get("site_subtitle") or "NOVEL STUDIO"),
        "page_title": str(raw.get("page_title") or "猫影短剧 | AI 短剧创作工作台"),
        "site_url": str(raw.get("site_url") or ""),
        "api_endpoint": str(raw.get("api_endpoint") or ""),
        "site_logo": str(raw.get("site_logo") or ""),
        "prompt_language": str(raw.get("prompt_language") or "zh"),
        "contact_info": str(raw.get("contact_info") or ""),
        "doc_url": str(raw.get("doc_url") or ""),
        "icp_beian": str(raw.get("icp_beian") or ""),
        "login_agreement_enabled": bool(raw.get("login_agreement_enabled")),
        "login_agreement_mode": str(raw.get("login_agreement_mode") or "checkbox"),
        "login_agreement_updated_at": str(raw.get("login_agreement_updated_at") or ""),
        "login_agreements": public_agreements,
        "registration_enabled": bool(raw.get("registration_enabled")),
        "email_verify_enabled": bool(raw.get("email_verify_enabled")),
        "password_reset_enabled": bool(raw.get("password_reset_enabled")),
        "turnstile_enabled": bool(
            raw.get("turnstile_enabled")
            and str(raw.get("turnstile_site_key") or "").strip()
            and str(raw.get("turnstile_secret_key") or "").strip()
        ),
        "turnstile_site_key": (
            str(raw.get("turnstile_site_key") or "").strip()
            if raw.get("turnstile_enabled")
            else ""
        ),
        "oauth_providers": {
            "wechat": bool(raw.get("wechat_login_enabled")),
            "wechat_mode": str(raw.get("wechat_login_mode") or "mp"),
            "linuxdo": bool(raw.get("linuxdo_oauth_enabled") and raw.get("linuxdo_client_id")),
            "github": bool(raw.get("github_oauth_enabled") and raw.get("github_client_id")),
            "google": bool(raw.get("google_oauth_enabled") and raw.get("google_client_id")),
        },
        "payment_enabled": bool(raw.get("payment_enabled")),
        "payment_methods": enabled_payment_methods,
        "payment_min_amount": float(raw.get("payment_min_amount") or 1.0),
        "payment_max_amount": float(raw.get("payment_max_amount") or 50000.0),
        "payment_quick_amounts": raw.get("payment_quick_amounts") or [10, 50, 100, 300, 500, 1000],
        "release_banner_enabled": bool(raw.get("release_banner_enabled", False)),
        "team_model_config_enabled": bool(raw.get("team_model_config_enabled", True)),
    }


async def is_team_model_config_enabled() -> bool:
    raw = await load_raw_system_settings()
    return bool(raw.get("team_model_config_enabled", True))


def _validate_settings_payload(merged: dict[str, Any]) -> None:
    if merged.get("mapay_wxpay_enabled") or merged.get("mapay_alipay_enabled"):
        from services.mapay import MaPay, MaPayError

        try:
            MaPay.from_settings(merged)
        except MaPayError as exc:
            raise HTTPException(400, str(exc)) from exc
    logo = str(merged.get("site_logo") or "")
    if len(logo) > 700_000:
        raise HTTPException(400, "站点 Logo 体积不能超过 500KB")
    s3_pub = str(merged.get("s3_public_base_url") or "").strip().lower()
    if merged.get("storage_driver") in ("s3", "hybrid") and ".r2.dev" in s3_pub:
        raise HTTPException(400, "R2 默认 *.r2.dev 测试域名在国内无法直连，请绑定自定义 CDN 子域名")
    if merged.get("storage_driver") in ("aliyun_oss", "hybrid") and merged.get("oss_cdn_auth_enabled"):
        if not str(merged.get("oss_public_base_url") or "").strip():
            raise HTTPException(400, "开启阿里云 CDN URL 鉴权时，请先填写公开访问自定义 CDN 域名")
        if not str(merged.get("oss_cdn_auth_key") or "").strip():
            raise HTTPException(400, "开启阿里云 CDN URL 鉴权时，请填写 CDN URL 鉴权主密钥")
    cdn_ttl = int(merged.get("oss_cdn_auth_ttl_seconds") or 14400)
    if cdn_ttl < 60 or cdn_ttl > 604800:
        raise HTTPException(400, "CDN 鉴权链接有效期须在 60 ~ 604800 秒之间")
    port = int(merged.get("smtp_port") or 465)
    if port < 1 or port > 65535:
        raise HTTPException(400, "SMTP 端口必须在 1 ~ 65535 之间")
    min_amt = float(merged.get("payment_min_amount") or 1)
    max_amt = float(merged.get("payment_max_amount") or 50000)
    if min_amt <= 0 or max_amt < min_amt:
        raise HTTPException(400, "单笔最高充值金额必须大于或等于最低充值金额")


async def update_system_settings(patch: dict[str, Any], clear_secrets: list[str] | None = None) -> dict[str, Any]:
    await ensure_system_settings_table()
    current = await load_raw_system_settings()
    defaults = default_system_settings()
    clear_set = set(clear_secrets or [])

    for key, val in patch.items():
        if key not in defaults:
            continue
        if key in SECRET_FIELDS:
            if key in clear_set:
                current[key] = ""
            elif isinstance(val, str) and val.strip():
                current[key] = val.strip()
            # Empty string leaves existing secret intact
            continue
        if key == "login_agreements" and isinstance(val, list):
            cleaned_docs = []
            for doc in val:
                if not isinstance(doc, dict):
                    continue
                slug = re.sub(r"[^a-z0-9_-]+", "-", str(doc.get("id") or "").strip().lower()).strip("-") or "terms"
                title = str(doc.get("title") or "").strip()[:80]
                content_md = str(doc.get("content_md") or "").strip()[:60000]
                if title:
                    cleaned_docs.append({"id": slug, "title": title, "content_md": content_md})
            if cleaned_docs:
                current[key] = cleaned_docs
            continue
        if key == "email_suffix_whitelist" and isinstance(val, list):
            current[key] = [str(item).strip().lower() for item in val if str(item).strip()]
            continue
        if key == "payment_quick_amounts" and isinstance(val, list):
            amounts = sorted({round(float(x), 2) for x in val if isinstance(x, (int, float)) and float(x) > 0})
            if amounts:
                current[key] = amounts
            continue
        current[key] = val

    for sec_key in clear_set:
        if sec_key in SECRET_FIELDS:
            current[sec_key] = ""

    _validate_settings_payload(current)

    await SystemSetting.update_or_create(
        key=SYSTEM_CONFIG_ROW_KEY,
        defaults={"value": current},
    )

    lang = str(current.get("prompt_language") or "zh")
    if lang in ("zh", "en"):
        general, _ = await GeneralConfig.get_or_create(id=1, defaults={"prompt_language": lang})
        if general.prompt_language != lang:
            general.prompt_language = lang
            await general.save(update_fields=["prompt_language", "updated_at"])

    _apply_runtime_settings(current)
    return await get_admin_system_settings()


def _apply_runtime_settings(raw: dict[str, Any]) -> None:
    """将运行期设置同步至内存 settings、支付单例与对象存储代理，使保存与重启均即时生效。"""
    settings.PASSWORD_SIGNUP_ENABLED = bool(raw.get("registration_enabled"))
    if raw.get("site_name"):
        settings.APP_NAME = str(raw["site_name"])
    if raw.get("wxpay_mch_id"):
        settings.WECHAT_PAY_APP_ID = str(raw.get("wxpay_app_id") or settings.WECHAT_PAY_APP_ID)
        settings.WECHAT_PAY_MCH_ID = str(raw.get("wxpay_mch_id") or settings.WECHAT_PAY_MCH_ID)
        if raw.get("wxpay_api_v3_key"):
            settings.WECHAT_PAY_API_V3_KEY = str(raw["wxpay_api_v3_key"])
        if raw.get("wxpay_serial_no"):
            settings.WECHAT_PAY_SERIAL_NO = str(raw["wxpay_serial_no"])
        if raw.get("wxpay_private_key"):
            settings.WECHAT_PAY_PRIVATE_KEY = str(raw["wxpay_private_key"])
        if raw.get("wxpay_public_key"):
            settings.WECHAT_PAY_PUBLIC_KEY = str(raw["wxpay_public_key"])
        if raw.get("wxpay_public_key_id"):
            settings.WECHAT_PAY_PUBLIC_KEY_ID = str(raw["wxpay_public_key_id"])
        if raw.get("wxpay_notify_url"):
            settings.WECHAT_PAY_NOTIFY_URL = str(raw["wxpay_notify_url"])

    try:
        from services.wechat_pay import wechat_pay_service

        if hasattr(wechat_pay_service, "configure_from_raw"):
            wechat_pay_service.configure_from_raw(raw)
    except Exception:
        pass

    try:
        from services.alipay import alipay_pay_service

        alipay_pay_service.configure_from_raw(raw)
    except Exception:
        pass

    try:
        from services.oss.base import configure_oss_from_raw

        configure_oss_from_raw(raw)
    except Exception:
        pass


async def sync_runtime_system_settings() -> dict[str, Any]:
    """在应用启动（lifespan）时从数据库加载已保存的系统设置并应用到运行期单例。"""
    raw = await load_raw_system_settings()
    lang = str(raw.get("prompt_language") or "zh")
    if lang in ("zh", "en"):
        try:
            general, _ = await GeneralConfig.get_or_create(id=1, defaults={"prompt_language": lang})
            if general.prompt_language != lang:
                general.prompt_language = lang
                await general.save(update_fields=["prompt_language", "updated_at"])
        except Exception:
            pass
    _apply_runtime_settings(raw)
    return raw


# ==================== Legal Document Rendering ====================

def _markdown_to_simple_html(md_text: str, *, software_badge: str = "") -> str:
    lines = (md_text or "").splitlines()
    blocks: list[str] = []
    in_list = False
    in_ip_section = False

    def _close_list() -> None:
        nonlocal in_list
        if in_list:
            blocks.append("</ul>")
            in_list = False

    def _close_ip_section() -> None:
        nonlocal in_ip_section
        if in_ip_section:
            blocks.append("</section>")
            in_ip_section = False

    for raw_line in lines:
        line = raw_line.strip()
        if not line:
            _close_list()
            continue
        escaped = html.escape(line)
        escaped = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", escaped)
        escaped = re.sub(r"`(.+?)`", r"<code>\1</code>", escaped)
        if escaped.startswith("### "):
            _close_list()
            blocks.append(f"<h3>{escaped[4:]}</h3>")
        elif escaped.startswith("## "):
            _close_list()
            _close_ip_section()
            heading_html = escaped[3:]
            heading_plain = re.sub(r"<[^>]+>", "", heading_html)
            is_ip = any(k in heading_plain for k in ("知识产权", "权属"))
            is_data_req = any(k in heading_plain for k in ("账号与数据", "联系方式", "权利申请"))
            if is_ip:
                badge_html = (
                    f'<span class="ip-section-software-tag">{html.escape(software_badge)}</span>'
                    if software_badge
                    else ""
                )
                blocks.append(
                    f'<section id="ip-ownership" class="ip-clause-highlight">'
                    f'<div class="ip-clause-head"><h2>{heading_html}</h2>{badge_html}</div>'
                )
                in_ip_section = True
            elif is_data_req:
                blocks.append(f'<h2 id="account-data-requests">{heading_html}</h2>')
            else:
                blocks.append(f"<h2>{heading_html}</h2>")
        elif escaped.startswith("# "):
            _close_list()
            _close_ip_section()
            blocks.append(f"<h1>{escaped[2:]}</h1>")
        elif re.match(r"^\d+\.\d+\s+", escaped):
            _close_list()
            blocks.append(f'<p class="legal-clause">{escaped}</p>')
        elif re.match(r"^(?:[-*]|\d+\.)\s+", escaped):
            if not in_list:
                blocks.append("<ul>")
                in_list = True
            item_text = re.sub(r"^(?:[-*]|\d+\.)\s+", "", escaped)
            blocks.append(f"<li>{item_text}</li>")
        else:
            _close_list()
            blocks.append(f"<p>{escaped}</p>")
    _close_list()
    _close_ip_section()
    return "\n".join(blocks)


def _resolve_agreement_docs_from_raw(raw: dict[str, Any]) -> list[dict[str, str]]:
    site_name = str(raw.get("site_name") or "猫影短剧").strip() or "猫影短剧"
    docs = _upgrade_legacy_default_agreements(raw.get("login_agreements"), site_name)
    default_by_id = {item["id"]: item for item in default_login_agreements(site_name)}
    seen = {str(item.get("id") or "") for item in docs if isinstance(item, dict)}
    merged = list(docs)
    for fallback_id in ("terms", "ip-ownership", "privacy", "usage-policy"):
        if fallback_id not in seen and fallback_id in default_by_id:
            merged.append(dict(default_by_id[fallback_id]))
    return merged


async def get_public_legal_documents() -> dict[str, Any]:
    raw = await load_raw_system_settings()
    site_name = str(raw.get("site_name") or "猫影短剧").strip() or "猫影短剧"
    site_short_name = str(raw.get("site_short_name") or "猫影").strip() or "猫影"
    site_subtitle = str(raw.get("site_subtitle") or "NOVEL STUDIO").strip() or "NOVEL STUDIO"
    site_logo = str(raw.get("site_logo") or "").strip() or "/studio-logo.webp"
    site_url = str(raw.get("site_url") or "").strip()
    contact_info = str(raw.get("contact_info") or "").strip()
    icp_beian = str(raw.get("icp_beian") or "").strip()
    updated_at = str(raw.get("login_agreement_updated_at") or datetime.now(timezone.utc).strftime("%Y-%m-%d")).strip()
    version = str(getattr(settings, "VERSION", "") or "3.9.0")
    docs = _resolve_agreement_docs_from_raw(raw)
    return {
        "software": {
            "site_name": site_name,
            "site_short_name": site_short_name,
            "site_subtitle": site_subtitle,
            "product_type": "AI 漫剧与短剧全流程创作生产软件",
            "capabilities": "故事与剧本改编、角色/场景资产设定、分镜设计、AI 图像生成、AI 配音音效与视频成片合成",
            "ip_ownership_summary": (
                f"在法律法规规定允许的范围内，用户（制作者）使用 {site_name} 提交的输入内容及制作生成的全部漫剧、短剧、剧本、角色设定图、分镜、音频与视频成片的全部知识产权及财产权益均归属于制作者所有。"
            ),
            "version": version,
            "site_url": site_url,
            "site_logo": site_logo,
            "contact_info": contact_info,
            "icp_beian": icp_beian,
            "updated_at": updated_at,
        },
        "documents": [
            {
                "id": str(doc.get("id") or "terms"),
                "title": str(doc.get("title") or "用户服务协议"),
                "content_md": str(doc.get("content_md") or ""),
                "public_url": f"/api/auth/legal/{doc.get('id') or 'terms'}",
            }
            for doc in docs
        ],
    }


def _build_branded_legal_page_html(
    *,
    doc_id: str,
    title: str,
    body_html: str,
    raw: dict[str, Any],
    docs: list[dict[str, str]],
) -> str:
    site_name = html.escape(str(raw.get("site_name") or "猫影短剧").strip() or "猫影短剧")
    site_subtitle = html.escape(str(raw.get("site_subtitle") or "NOVEL STUDIO").strip() or "NOVEL STUDIO")
    site_logo = html.escape(str(raw.get("site_logo") or "").strip() or "/studio-logo.webp", quote=True)
    site_url_raw = str(raw.get("site_url") or "").strip()
    site_url = html.escape(site_url_raw)
    updated = html.escape(str(raw.get("login_agreement_updated_at") or datetime.now(timezone.utc).strftime("%Y-%m-%d")))
    contact = html.escape(str(raw.get("contact_info") or "").strip())
    version = html.escape(str(getattr(settings, "VERSION", "") or "3.9.0"))
    escaped_title = html.escape(title)

    nav_links: list[str] = []
    for item in docs:
        slug = str(item.get("id") or "terms")
        label = html.escape(str(item.get("title") or slug))
        active_cls = ' class="is-active"' if slug == doc_id else ""
        nav_links.append(f'<a href="/api/auth/legal/{html.escape(slug, quote=True)}"{active_cls}>{label}</a>')
    if doc_id == "terms":
        nav_links.append('<a href="#ip-ownership" class="is-highlight">直达第 9 条 · 知识产权归属</a>')

    meta_parts = [f"软件版本：v{version}", f"生效 / 更新日期：{updated}"]
    if site_url:
        meta_parts.append(f"官方地址：{site_url}")
    if contact:
        meta_parts.append(contact)
    meta_line = " · ".join(meta_parts)

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{escaped_title} - {site_name}（AI 漫剧与短剧创作软件 v{version}）</title>
  <style>
    :root {{
      color-scheme: light dark;
      --bg: #f5f7fb;
      --card: #ffffff;
      --card-muted: #f8f9fd;
      --border: #e3e6f0;
      --text: #1b2030;
      --text-sec: #4a5166;
      --muted: #767d92;
      --accent: #5b5cf6;
      --accent-soft: rgba(91, 92, 246, 0.09);
      --ip-border: #dc2626;
      --ip-bg: rgba(239, 68, 68, 0.045);
    }}
    @media (prefers-color-scheme: dark) {{
      :root {{
        --bg: #0e1117;
        --card: #161b26;
        --card-muted: #1c2230;
        --border: #2a3245;
        --text: #eef1f8;
        --text-sec: #c3cad9;
        --muted: #8b94a8;
        --accent: #818cf8;
        --accent-soft: rgba(129, 140, 248, 0.14);
        --ip-border: #f87171;
        --ip-bg: rgba(239, 68, 68, 0.09);
      }}
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      background: var(--bg);
      color: var(--text);
      font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", "Microsoft YaHei", system-ui, sans-serif;
      line-height: 1.8;
    }}
    .software-sticky-bar {{
      position: sticky;
      top: 0;
      z-index: 20;
      background: var(--card);
      border-bottom: 1px solid var(--border);
      box-shadow: 0 2px 12px rgba(15, 23, 42, 0.05);
    }}
    .software-sticky-inner {{
      max-width: 920px;
      margin: 0 auto;
      padding: 12px 24px;
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
    }}
    .software-brand {{
      display: flex;
      align-items: center;
      gap: 11px;
    }}
    .software-brand img {{
      width: 34px;
      height: 34px;
      border-radius: 9px;
      object-fit: cover;
      border: 1px solid var(--border);
    }}
    .software-brand-title {{
      display: flex;
      align-items: center;
      flex-wrap: wrap;
      gap: 7px;
      font-size: 15px;
      font-weight: 700;
      line-height: 1.25;
    }}
    .software-badge {{
      display: inline-flex;
      align-items: center;
      padding: 2px 8px;
      border-radius: 999px;
      background: var(--accent-soft);
      color: var(--accent);
      font-size: 11px;
      font-weight: 600;
    }}
    .software-brand-sub {{
      color: var(--muted);
      font-size: 11.5px;
      line-height: 1.35;
    }}
    .doc-nav {{
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 6px;
    }}
    .doc-nav a {{
      padding: 5px 11px;
      border-radius: 999px;
      border: 1px solid var(--border);
      color: var(--text-sec);
      text-decoration: none;
      font-size: 12px;
      font-weight: 500;
    }}
    .doc-nav a.is-active {{
      background: var(--accent);
      border-color: var(--accent);
      color: #fff;
      font-weight: 600;
    }}
    .doc-nav a.is-highlight {{
      border-color: var(--ip-border);
      color: var(--ip-border);
      font-weight: 600;
    }}
    .page-wrap {{
      max-width: 920px;
      margin: 24px auto 64px;
      padding: 0 20px;
      display: grid;
      gap: 18px;
    }}
    .software-info-card {{
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 16px;
      padding: 20px 24px;
      display: grid;
      gap: 12px;
    }}
    .software-info-head {{
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: 10px;
      padding-bottom: 10px;
      border-bottom: 1px solid var(--border);
    }}
    .software-info-head strong {{
      font-size: 14px;
    }}
    .print-btn {{
      padding: 5px 12px;
      border-radius: 8px;
      border: 1px solid var(--border);
      background: var(--card-muted);
      color: var(--text-sec);
      font-size: 12px;
      font-weight: 600;
      cursor: pointer;
    }}
    .software-info-grid {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(240px, 1fr));
      gap: 10px 20px;
      font-size: 13px;
    }}
    .software-info-item span {{
      display: block;
      color: var(--muted);
      font-size: 11.5px;
    }}
    .software-info-item b {{
      color: var(--text);
      font-weight: 600;
    }}
    .ip-summary-banner {{
      padding: 11px 14px;
      border-radius: 10px;
      background: var(--accent-soft);
      border: 1px solid rgba(91, 92, 246, 0.24);
      color: var(--text);
      font-size: 13px;
      line-height: 1.65;
    }}
    main.legal-doc {{
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 16px;
      padding: 32px 36px;
      box-shadow: 0 10px 30px rgba(15, 23, 42, 0.04);
    }}
    h1 {{ margin: 0 0 8px; font-size: 24px; line-height: 1.35; }}
    h2 {{ margin: 26px 0 10px; font-size: 18px; line-height: 1.4; }}
    h3 {{ margin: 18px 0 8px; font-size: 15px; }}
    p, li {{ color: var(--text-sec); font-size: 14.5px; margin: 0 0 12px; overflow-wrap: anywhere; }}
    p.legal-clause {{ text-align: justify; }}
    strong {{ color: var(--text); }}
    .meta {{
      color: var(--muted);
      font-size: 12.5px;
      margin-bottom: 22px;
      padding-bottom: 14px;
      border-bottom: 1px solid var(--border);
    }}
    .ip-clause-highlight {{
      margin: 24px -14px;
      padding: 18px 18px 8px;
      border: 1.5px solid var(--ip-border);
      border-radius: 12px;
      background: var(--ip-bg);
      scroll-margin-top: 84px;
    }}
    .ip-clause-head {{
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
      margin-bottom: 10px;
    }}
    .ip-clause-head h2 {{ margin: 0; color: var(--text); }}
    .ip-section-software-tag {{
      padding: 2px 9px;
      border-radius: 999px;
      background: var(--card);
      border: 1px solid var(--border);
      color: var(--text-sec);
      font-size: 11.5px;
      font-weight: 600;
    }}
    code {{ padding: 2px 6px; border-radius: 5px; background: var(--card-muted); font-size: 13px; }}
    @media print {{
      .software-sticky-bar {{ position: static; box-shadow: none; }}
      .doc-nav, .print-btn {{ display: none !important; }}
      body {{ background: #fff; color: #000; }}
      .page-wrap {{ margin: 12px auto; }}
      .software-info-card, main.legal-doc {{ box-shadow: none; }}
    }}
  </style>
</head>
<body>
  <header class="software-sticky-bar">
    <div class="software-sticky-inner">
      <div class="software-brand">
        <img src="{site_logo}" alt="" onerror="this.style.display='none'">
        <div>
          <div class="software-brand-title">
            <span>{site_name}</span>
            <span class="software-badge">AI 漫剧与短剧创作软件 · v{version}</span>
          </div>
          <div class="software-brand-sub">{site_subtitle} · 剧本改编 / 角色设定 / 分镜设计 / AI 图像与音视频成片制作平台</div>
        </div>
      </div>
      <nav class="doc-nav" aria-label="协议文档导航">
        {''.join(nav_links)}
      </nav>
    </div>
  </header>

  <div class="page-wrap">
    <section class="software-info-card" aria-label="AI 软件产品与权属协议信息">
      <div class="software-info-head">
        <strong>AI 制作软件产品信息与协议权属证明</strong>
        <button type="button" class="print-btn" onclick="window.print()">打印 / 导出 PDF</button>
      </div>
      <div class="software-info-grid">
        <div class="software-info-item">
          <span>AI 软件产品名称</span>
          <b>{site_name}（NovelVids AI 漫剧与短剧创作平台）</b>
        </div>
        <div class="software-info-item">
          <span>软件版本与许可形态</span>
          <b>v{version} · MIT 开源软件 &amp; AI 漫剧/短剧创作平台</b>
        </div>
        <div class="software-info-item">
          <span>当前展示协议文档</span>
          <b>《{escaped_title}》（更新日期：{updated}）</b>
        </div>
        <div class="software-info-item">
          <span>生成内容权属归属</span>
          <b>归实际制作者（用户）所有，支持全渠道商业发行与版权登记</b>
        </div>
      </div>
      <div class="ip-summary-banner">
        <strong>核心权属约定：</strong>在法律法规规定允许的范围内，您使用 {site_name} 提交的输入内容与制作生成的全部内容（含剧本、角色/场景设定图、分镜、配音音频、视频片段及漫剧/短剧成片）的全部知识产权及财产权益均归属于您（实际制作者）所有。
      </div>
    </section>

    <main class="legal-doc">
      <div class="meta">{site_name} · {meta_line}</div>
      {body_html}
    </main>
  </div>
</body>
</html>"""


async def render_public_legal_html(doc_id: str) -> str | None:
    raw = await load_raw_system_settings()
    docs = _resolve_agreement_docs_from_raw(raw)
    matched = next((item for item in docs if isinstance(item, dict) and item.get("id") == doc_id), None)
    if not matched:
        return None
    site_name = str(raw.get("site_name") or "猫影短剧").strip() or "猫影短剧"
    version = str(getattr(settings, "VERSION", "") or "3.9.0")
    title = str(matched.get("title") or "服务协议")
    body_html = _markdown_to_simple_html(
        str(matched.get("content_md") or ""),
        software_badge=f"{site_name} · AI 漫剧与短剧创作软件 · v{version}",
    )
    return _build_branded_legal_page_html(
        doc_id=doc_id,
        title=title,
        body_html=body_html,
        raw=raw,
        docs=docs,
    )


async def render_custom_legal_html(doc_id: str) -> str | None:
    await ensure_system_settings_table()
    row = await SystemSetting.get_or_none(key=SYSTEM_CONFIG_ROW_KEY)
    if not row or not isinstance(row.value, dict) or not row.value.get("login_agreement_enabled"):
        return None
    raw = await load_raw_system_settings()
    docs = raw.get("login_agreements")
    if not isinstance(docs, list):
        return None
    matched = next((item for item in docs if isinstance(item, dict) and item.get("id") == doc_id), None)
    if not matched:
        return None
    site_name = str(raw.get("site_name") or "猫影短剧").strip() or "猫影短剧"
    version = str(getattr(settings, "VERSION", "") or "3.9.0")
    title = str(matched.get("title") or "服务协议")
    body_html = _markdown_to_simple_html(
        str(matched.get("content_md") or ""),
        software_badge=f"{site_name} · AI 漫剧与短剧创作软件 · v{version}",
    )
    return _build_branded_legal_page_html(
        doc_id=doc_id,
        title=title,
        body_html=body_html,
        raw=raw,
        docs=[d for d in docs if isinstance(d, dict)],
    )


# ==================== Email Templates & SMTP ====================

async def list_email_templates() -> dict[str, Any]:
    await ensure_system_settings_table()
    row = await SystemSetting.get_or_none(key=EMAIL_TEMPLATES_ROW_KEY)
    saved = row.value if (row and isinstance(row.value, dict)) else {}
    raw_sys = await load_raw_system_settings()
    items = []
    for event, official in OFFICIAL_EMAIL_TEMPLATES.items():
        custom = saved.get(event) if isinstance(saved.get(event), dict) else None
        subject = str(custom.get("subject") if custom and custom.get("subject") else official["subject"])
        html_tpl = str(custom.get("html") if custom and custom.get("html") else official["html"])
        items.append({
            "event": event,
            "title": official["title"],
            "category": official["category"],
            "description": official["description"],
            "placeholders": official["placeholders"],
            "subject": subject,
            "html": html_tpl,
            "is_custom": bool(custom),
            "updated_at": str(custom.get("updated_at") or "") if custom else "",
            "preview": render_email_template_content(
                event=event,
                subject=subject,
                html_body=html_tpl,
                site_name=str(raw_sys.get("site_name") or "猫影短剧"),
                contact_info=str(raw_sys.get("contact_info") or "官方客服"),
            ),
        })
    return {"items": items}


def render_email_template_content(
    *,
    event: str,
    subject: str,
    html_body: str,
    variables: dict[str, Any] | None = None,
    site_name: str = "猫影短剧",
    contact_info: str = "官方客服",
) -> dict[str, str]:
    official = OFFICIAL_EMAIL_TEMPLATES.get(event)
    if not official:
        raise HTTPException(404, f"未知的邮件模板类型：{event}")
    allowed = set(official["placeholders"])
    context: dict[str, str] = {
        "site_name": site_name,
        "contact_info": contact_info,
        **{k: str(v) for k, v in official["sample"].items()},
    }
    if variables:
        for k, v in variables.items():
            context[k] = str(v)

    def _replace_subject(match: re.Match[str]) -> str:
        name = match.group(1)
        return context.get(name, match.group(0)) if name in allowed else match.group(0)

    def _replace_html(match: re.Match[str]) -> str:
        name = match.group(1)
        if name not in allowed:
            return html.escape(match.group(0))
        val = context.get(name, "")
        if name.endswith("_url"):
            if not (val.startswith("http://") or val.startswith("https://") or val.startswith("/")):
                return "#"
            return html.escape(val, quote=True)
        return html.escape(val)

    return {
        "subject": _PLACEHOLDER_RE.sub(_replace_subject, subject).strip(),
        "html": _PLACEHOLDER_RE.sub(_replace_html, html_body),
    }


async def save_email_template(event: str, subject: str, html_body: str) -> dict[str, Any]:
    if event not in OFFICIAL_EMAIL_TEMPLATES:
        raise HTTPException(404, "未找到对应的邮件事件")
    clean_subject = subject.strip()
    clean_html = html_body.strip()
    if not clean_subject or len(clean_subject) > 200:
        raise HTTPException(400, "邮件主题不能为空且不超过 200 个字符")
    if not clean_html or len(clean_html.encode("utf-8")) > 40_000:
        raise HTTPException(400, "HTML 模板内容不能为空且不超过 40KB")
    await ensure_system_settings_table()
    row = await SystemSetting.get_or_none(key=EMAIL_TEMPLATES_ROW_KEY)
    saved = dict(row.value) if (row and isinstance(row.value, dict)) else {}
    saved[event] = {
        "subject": clean_subject,
        "html": clean_html,
        "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
    }
    await SystemSetting.update_or_create(key=EMAIL_TEMPLATES_ROW_KEY, defaults={"value": saved})
    return await list_email_templates()


async def restore_email_template(event: str) -> dict[str, Any]:
    if event not in OFFICIAL_EMAIL_TEMPLATES:
        raise HTTPException(404, "未找到对应的邮件事件")
    await ensure_system_settings_table()
    row = await SystemSetting.get_or_none(key=EMAIL_TEMPLATES_ROW_KEY)
    if row and isinstance(row.value, dict) and event in row.value:
        saved = dict(row.value)
        saved.pop(event, None)
        await SystemSetting.update_or_create(key=EMAIL_TEMPLATES_ROW_KEY, defaults={"value": saved})
    return await list_email_templates()


async def test_smtp_connection(override: dict[str, Any] | None = None) -> dict[str, Any]:
    raw = await load_raw_system_settings()
    if override:
        for k in ("smtp_host", "smtp_port", "smtp_encryption", "smtp_username", "smtp_from_name", "smtp_from_email"):
            if override.get(k) is not None and str(override.get(k)).strip() != "":
                raw[k] = override[k]
        if override.get("smtp_password"):
            raw["smtp_password"] = str(override["smtp_password"]).strip()
    try:
        await asyncio.to_thread(_smtp_connect_and_send, raw)
    except Exception as exc:
        raise HTTPException(400, f"SMTP 连接测试失败：{exc}") from None
    return {"ok": True, "message": "SMTP 服务器连接与认证成功"}


def _smtp_connect_and_send(
    cfg: dict[str, Any],
    recipient: str | None = None,
    subject: str = "",
    html_body: str = "",
) -> None:
    host = str(cfg.get("smtp_host") or "").strip()
    port = int(cfg.get("smtp_port") or 465)
    encryption = str(cfg.get("smtp_encryption") or "ssl").lower()
    username = str(cfg.get("smtp_username") or "").strip()
    password = str(cfg.get("smtp_password") or "").strip()
    from_email = str(cfg.get("smtp_from_email") or username).strip()
    from_name = str(cfg.get("smtp_from_name") or cfg.get("site_name") or "猫影短剧").strip()

    if not host:
        raise ValueError("请先填写 SMTP 服务器主机地址")
    if recipient and not from_email:
        raise ValueError("请填写发件人邮箱地址")

    ctx = ssl.create_default_context()
    if encryption == "ssl":
        client: smtplib.SMTP = smtplib.SMTP_SSL(host=host, port=port, timeout=10, context=ctx)
    else:
        client = smtplib.SMTP(host=host, port=port, timeout=10)

    try:
        client.ehlo()
        if encryption == "starttls":
            client.starttls(context=ctx)
            client.ehlo()
        if username and password:
            client.login(username, password)
        if recipient:
            msg = MIMEMultipart("alternative")
            msg["Subject"] = Header(subject, "utf-8")
            msg["From"] = formataddr((str(Header(from_name, "utf-8")), from_email))
            msg["To"] = recipient
            msg.attach(MIMEText(html_body, "html", "utf-8"))
            client.sendmail(from_email, [recipient], msg.as_string())
    finally:
        try:
            client.quit()
        except Exception:
            pass


async def send_templated_email(
    *,
    event: str,
    recipient: str,
    variables: dict[str, Any] | None = None,
    smtp_override: dict[str, Any] | None = None,
) -> dict[str, Any]:
    raw = await load_raw_system_settings()
    if smtp_override:
        for k in ("smtp_host", "smtp_port", "smtp_encryption", "smtp_username", "smtp_from_name", "smtp_from_email"):
            if smtp_override.get(k) is not None and str(smtp_override.get(k)).strip() != "":
                raw[k] = smtp_override[k]
        if smtp_override.get("smtp_password"):
            raw["smtp_password"] = str(smtp_override["smtp_password"]).strip()

    await ensure_system_settings_table()
    row = await SystemSetting.get_or_none(key=EMAIL_TEMPLATES_ROW_KEY)
    saved = row.value if (row and isinstance(row.value, dict)) else {}
    official = OFFICIAL_EMAIL_TEMPLATES[event]
    custom = saved.get(event) if isinstance(saved.get(event), dict) else None
    subject_tpl = str(custom.get("subject") if custom and custom.get("subject") else official["subject"])
    html_tpl = str(custom.get("html") if custom and custom.get("html") else official["html"])
    rendered = render_email_template_content(
        event=event,
        subject=subject_tpl,
        html_body=html_tpl,
        variables=variables,
        site_name=str(raw.get("site_name") or "猫影短剧"),
        contact_info=str(raw.get("contact_info") or "官方客服"),
    )
    try:
        await asyncio.to_thread(
            _smtp_connect_and_send,
            raw,
            recipient.strip(),
            rendered["subject"],
            rendered["html"],
        )
    except Exception as exc:
        raise HTTPException(400, f"邮件发送失败：{exc}") from None
    return {"ok": True, "subject": rendered["subject"]}


async def send_registration_email_code(email: str) -> dict[str, Any]:
    from services.security.registration_guard import (
        canonicalize_email_identity,
        validate_registration_email_safety,
    )

    raw = await load_raw_system_settings()
    if not raw.get("registration_enabled"):
        raise HTTPException(403, "当前暂未开放公开注册")
    whitelist = raw.get("email_suffix_whitelist") or []
    addr = validate_registration_email_safety(
        email, whitelist if isinstance(whitelist, list) else None
    )

    # 已注册邮箱不再重复下发注册验证码，避免攻击者利用注册接口轰炸老用户邮箱
    if settings.AUTH_ENABLED:
        from tortoise.expressions import Q
        from auth.models import User

        canonical = canonicalize_email_identity(addr)
        existing = await User.filter(
            Q(email=addr) | Q(username=addr) | Q(email=canonical) | Q(username=canonical)
        ).exists()
        if existing:
            raise HTTPException(400, "该邮箱已注册，请直接登录")

    code = f"{secrets.randbelow(900000) + 100000}"
    _store_otp_code(_EMAIL_CODES, addr, code, time.time() + 600.0)
    await send_templated_email(
        event="verify_code",
        recipient=addr,
        variables={
            "recipient_name": addr.split("@", 1)[0],
            "verification_code": code,
            "expires_in_minutes": "10",
        },
    )
    return {"sent": True, "expires_in": 600}


def verify_registration_email_code(email: str, code: str) -> bool:
    return _verify_otp_code(_EMAIL_CODES, email, code)


async def send_password_reset_email_code(email: str) -> dict[str, Any]:
    from tortoise.expressions import Q
    from auth.models import User
    from utils.enums import UserStatusEnum

    raw = await load_raw_system_settings()
    if not raw.get("password_reset_enabled"):
        raise HTTPException(403, "当前未开启邮箱找回密码功能")
    addr = (email or "").strip().lower()
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", addr):
        raise HTTPException(400, "请输入有效的绑定邮箱地址")
    user = await User.filter(Q(email=addr) | Q(username=addr)).first()
    if user is None:
        raise HTTPException(404, "未找到绑定该邮箱的账号")
    if user.status != UserStatusEnum.active.value:
        raise HTTPException(403, "该账号已被停用，请联系管理员")

    code = f"{secrets.randbelow(900000) + 100000}"
    _store_otp_code(_PASSWORD_RESET_CODES, addr, code, time.time() + 900.0)
    site_base = str(raw.get("site_url") or "http://localhost:3000").strip().rstrip("/")
    reset_url = f"{site_base}/#/login?mode=reset&email={quote(addr)}&code={code}"
    await send_templated_email(
        event="password_reset",
        recipient=addr,
        variables={
            "recipient_name": user.nickname or user.username,
            "reset_url": reset_url,
            "verification_code": code,
            "expires_in_minutes": "15",
        },
    )
    return {"sent": True, "expires_in": 900}


def verify_password_reset_email_code(email: str, code: str) -> bool:
    return _verify_otp_code(_PASSWORD_RESET_CODES, email, code)


async def notify_recharge_success_email(
    *,
    user_id: int | None,
    team_id: int,
    amount_str: str,
    balance_str: str,
    order_no: str,
    paid_at_str: str,
) -> None:
    """充值到账后异步发送通知邮件（旁路非阻塞，SMTP 未配置或用户未绑邮箱时静默跳过）。"""
    try:
        raw = await load_raw_system_settings()
        if not str(raw.get("smtp_host") or "").strip():
            return
        from auth.models import Team, User

        recipient_user: User | None = None
        if user_id:
            recipient_user = await User.get_or_none(id=user_id)
        if (not recipient_user or not recipient_user.email) and team_id:
            team = await Team.get_or_none(id=team_id)
            if team and team.owner_user_id:
                recipient_user = await User.get_or_none(id=team.owner_user_id)
        if not recipient_user or not (recipient_user.email or "").strip():
            return
        await send_templated_email(
            event="recharge_success",
            recipient=recipient_user.email.strip(),
            variables={
                "recipient_name": recipient_user.nickname or recipient_user.username,
                "amount": amount_str,
                "balance": balance_str,
                "order_no": order_no,
                "paid_at": paid_at_str,
            },
        )
    except Exception:
        pass


async def notify_balance_low_email(
    *,
    team_id: int,
    balance_str: str,
) -> None:
    """团队可用余额跌破预警阈值（¥10）时向团队负责人发送预警邮件（24 小时防打扰）。"""
    try:
        now = time.time()
        last_sent = _LOW_BALANCE_NOTIFIED_AT.get(team_id, 0.0)
        if now - last_sent < 86400.0:
            return
        raw = await load_raw_system_settings()
        if not str(raw.get("smtp_host") or "").strip():
            return
        from auth.models import Team, TeamMember, User

        team = await Team.get_or_none(id=team_id)
        if team is None:
            return
        recipient_user: User | None = None
        if team.owner_user_id:
            recipient_user = await User.get_or_none(id=team.owner_user_id)
        if not recipient_user or not (recipient_user.email or "").strip():
            admin_member = await TeamMember.filter(team_id=team_id, role="admin", status=1).select_related("user").first()
            if admin_member and admin_member.user:
                recipient_user = admin_member.user
        if not recipient_user or not (recipient_user.email or "").strip():
            return
        _LOW_BALANCE_NOTIFIED_AT[team_id] = now
        site_base = str(raw.get("site_url") or "http://localhost:3000").strip().rstrip("/")
        await send_templated_email(
            event="balance_low",
            recipient=recipient_user.email.strip(),
            variables={
                "recipient_name": recipient_user.nickname or recipient_user.username,
                "team_name": team.name,
                "balance": balance_str,
                "recharge_url": f"{site_base}/#/orders",
            },
        )
    except Exception:
        pass


# ==================== Storage Connectivity Test (Aliyun OSS & S3 / R2) ====================

def _sign_s3_v4_list_request(
    *,
    endpoint: str,
    region: str,
    bucket: str,
    access_key: str,
    secret_key: str,
    force_path_style: bool,
) -> tuple[str, dict[str, str]]:
    parsed = urlsplit(endpoint.strip().rstrip("/"))
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("请输入包含 http:// 或 https:// 的有效存储 Endpoint")
    now = datetime.now(timezone.utc)
    amz_date = now.strftime("%Y%m%dT%H%M%SZ")
    date_stamp = now.strftime("%Y%m%d")
    eff_region = (region or "auto").strip() or "auto"

    if force_path_style:
        host = parsed.netloc
        canonical_uri = f"/{quote(bucket, safe='')}"
        url = f"{parsed.scheme}://{host}{canonical_uri}?list-type=2&max-keys=1"
    else:
        host = f"{bucket}.{parsed.netloc}"
        canonical_uri = "/"
        url = f"{parsed.scheme}://{host}/?list-type=2&max-keys=1"

    canonical_querystring = "list-type=2&max-keys=1"
    payload_hash = hashlib.sha256(b"").hexdigest()
    canonical_headers = f"host:{host}\nx-amz-content-sha256:{payload_hash}\nx-amz-date:{amz_date}\n"
    signed_headers = "host;x-amz-content-sha256;x-amz-date"
    canonical_request = f"GET\n{canonical_uri}\n{canonical_querystring}\n{canonical_headers}\n{signed_headers}\n{payload_hash}"

    algorithm = "AWS4-HMAC-SHA256"
    credential_scope = f"{date_stamp}/{eff_region}/s3/aws4_request"
    string_to_sign = f"{algorithm}\n{amz_date}\n{credential_scope}\n{hashlib.sha256(canonical_request.encode()).hexdigest()}"

    def _sign(key: bytes, msg: str) -> bytes:
        return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()

    k_date = _sign(("AWS4" + secret_key).encode("utf-8"), date_stamp)
    k_region = _sign(k_date, eff_region)
    k_service = _sign(k_region, "s3")
    k_signing = _sign(k_service, "aws4_request")
    signature = hmac.new(k_signing, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()

    authorization = (
        f"{algorithm} Credential={access_key}/{credential_scope}, "
        f"SignedHeaders={signed_headers}, Signature={signature}"
    )
    headers = {
        "x-amz-date": amz_date,
        "x-amz-content-sha256": payload_hash,
        "Authorization": authorization,
    }
    return url, headers


async def test_storage_connectivity(target: str, override: dict[str, Any] | None = None) -> dict[str, Any]:
    raw = await load_raw_system_settings()
    if override:
        for k, v in override.items():
            if k in SECRET_FIELDS:
                if isinstance(v, str) and v.strip():
                    raw[k] = v.strip()
            elif v is not None:
                raw[k] = v

    if target == "aliyun_oss":
        import base64
        from email.utils import formatdate

        endpoint = str(raw.get("oss_endpoint") or "").strip().rstrip("/")
        internal_ep = str(raw.get("oss_internal_endpoint") or "").strip().rstrip("/")
        bucket = str(raw.get("oss_bucket") or "").strip()
        ak = str(raw.get("oss_access_key_id") or "").strip()
        sk = str(raw.get("oss_access_key_secret") or "").strip()
        if not endpoint or not bucket or not ak or not sk:
            raise HTTPException(400, "请先完整填写阿里云 OSS 的 Endpoint、Bucket、AccessKey ID 与 Secret")
        if not endpoint.startswith(("http://", "https://")):
            endpoint = "https://" + endpoint
        parts = urlsplit(endpoint)
        date_gmt = formatdate(usegmt=True)
        string_to_sign = f"GET\n\n\n{date_gmt}\n/{bucket}/"
        sig = base64.b64encode(hmac.new(sk.encode("utf-8"), string_to_sign.encode("utf-8"), hashlib.sha1).digest()).decode()
        url = f"{parts.scheme}://{bucket}.{parts.netloc}/?max-keys=1"
        try:
            async with httpx.AsyncClient(timeout=10, trust_env=False) as client:
                resp = await client.get(url, headers={"Date": date_gmt, "Authorization": f"OSS {ak}:{sig}"})
                if resp.status_code >= 400:
                    raise HTTPException(400, f"阿里云 OSS 响应异常（HTTP {resp.status_code}），请核对 Bucket 区域与密钥权限")
                if internal_ep:
                    norm_internal = internal_ep if internal_ep.startswith(("http://", "https://")) else f"https://{internal_ep}"
                    int_parts = urlsplit(norm_internal)
                    if int_parts.netloc and int_parts.netloc != parts.netloc:
                        int_url = f"{int_parts.scheme}://{bucket}.{int_parts.netloc}/?max-keys=1"
                        try:
                            int_resp = await client.get(int_url, headers={"Date": date_gmt, "Authorization": f"OSS {ak}:{sig}"})
                            if int_resp.status_code >= 400:
                                raise HTTPException(400, f"阿里云 OSS 内网 Endpoint 响应异常（HTTP {int_resp.status_code}）")
                        except httpx.HTTPError as int_exc:
                            raise HTTPException(
                                400,
                                f"阿里云 OSS 公网已连通，但内网 Endpoint（{int_parts.netloc}）无法从当前服务器访问：{int_exc}。若非同地域阿里云 ECS 请清空内网 Endpoint",
                            ) from None
        except HTTPException:
            raise
        except httpx.HTTPError as exc:
            raise HTTPException(400, f"无法连接阿里云 OSS：{exc}") from None
        suffix = "（公网与内网 Endpoint 均连通）" if internal_ep else ""
        return {"ok": True, "message": f"阿里云 OSS 存储桶「{bucket}」连接与签名核验成功{suffix}"}

    if target == "s3":
        endpoint = str(raw.get("s3_endpoint") or "").strip()
        region = str(raw.get("s3_region") or "auto").strip()
        bucket = str(raw.get("s3_bucket") or "").strip()
        ak = str(raw.get("s3_access_key_id") or "").strip()
        sk = str(raw.get("s3_secret_access_key") or "").strip()
        pub = str(raw.get("s3_public_base_url") or "").strip()
        if ".r2.dev" in pub.lower():
            raise HTTPException(400, "检测到公开域名包含 *.r2.dev，国内网络无法直连，请绑定自定义 CDN 域名")
        if not endpoint or not bucket or not ak or not sk:
            raise HTTPException(400, "请先完整填写 S3 / R2 的 Endpoint、Bucket、AccessKey ID 与 Secret")
        try:
            url, headers = _sign_s3_v4_list_request(
                endpoint=endpoint,
                region=region,
                bucket=bucket,
                access_key=ak,
                secret_key=sk,
                force_path_style=bool(raw.get("s3_force_path_style")),
            )
            async with httpx.AsyncClient(timeout=10, trust_env=False) as client:
                resp = await client.get(url, headers=headers)
            if resp.status_code >= 400:
                raise HTTPException(400, f"S3 / R2 存储桶响应异常（HTTP {resp.status_code}），请检查 Endpoint 与密钥权限")
        except HTTPException:
            raise
        except (ValueError, httpx.HTTPError) as exc:
            raise HTTPException(400, f"S3 / R2 连接测试失败：{exc}") from None
        return {"ok": True, "message": f"S3 兼容存储桶「{bucket}」连接与 SigV4 鉴权成功"}

    return {"ok": True, "message": "本地磁盘存储已就绪"}
