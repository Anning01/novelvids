from decimal import Decimal
import pytest

from controllers.config import _validate_image_pricing, _validate_video_pricing
from services.billing.pricing import (
    compute_image_cost,
    compute_image_token_cost,
    compute_input_image_cost,
    compute_video_cost,
)
from fastapi import HTTPException
from services.system_settings import (
    _read_key_or_path,
    render_email_template_content,
    reveal_system_secret,
)


def test_image_token_pricing_validation_and_cost_calculation():
    pricing = {
        "type": "image",
        "billing_unit": "token",
        "currency": "CNY",
        "input_price_per_1m": 2.0,
        "cache_input_price_per_1m": 0.5,
        "output_price_per_1m": 30.0,
        "input_image": {"first_free": 2, "price_per_image": 0.05},
        "discount": 1.5,
    }
    _validate_image_pricing(pricing, "gpt_image_2_6")

    usage = {"input_tokens": 100_000, "cache_read_tokens": 40_000, "output_tokens": 50_000}
    # ((60k * 2.0 + 40k * 0.5 + 50k * 30.0) / 1M) * 1.5 = (0.12 + 0.02 + 1.50) * 1.5 = 2.46
    token_cost = compute_image_token_cost(usage, pricing)
    input_img_cost = compute_input_image_cost(4, pricing)  # (4 - 2) * 0.05 * 1.5 = 0.15
    assert token_cost == Decimal("2.460000")
    assert input_img_cost == Decimal("0.150000")
    assert compute_image_cost(2, "1K", pricing) == Decimal("0")


def test_flexible_video_billing_unit_and_uppercase_or_768p_token_cost():
    token_pricing = {
        "type": "video",
        "billing_unit": "token",
        "currency": "CNY",
        "prices": {"768p": 10.0, "2K": 20.0},
        "video_reference_prices": {"768p": 15.0, "2K": 25.0},
        "input_image": {"first_free": 1, "price_per_image": 0.1},
        "discount": 1.2,
    }
    _validate_video_pricing(token_pricing, "minimax_h3")  # Previously locked to 'second' only!

    # 5s at 768p (27648 tok/s) + 3s ref video = 8s * 27648 = 221,184 tokens
    # 221,184 / 1M * 15.0 * 1.2 = 3.981312 + (3 - 1) * 0.1 * 1.2 (0.24) = 4.221312
    cost = compute_video_cost(
        seconds=5,
        resolution="768p",
        pricing=token_pricing,
        input_video_seconds=3,
        has_video_reference=True,
        input_image_count=3,
    )
    assert cost == Decimal("4.221312")


def test_email_template_renderer_escapes_html_and_blocks_unsafe_urls():
    rendered = render_email_template_content(
        event="password_reset",
        subject="【{{site_name}}】密码重置",
        html_body='<p>{{recipient_name}}</p><a href="{{reset_url}}">Reset</a>',
        variables={
            "recipient_name": "<script>alert(1)</script>",
            "reset_url": "javascript:alert(1)",
        },
        site_name="猫影短剧",
    )
    assert rendered["subject"] == "【猫影短剧】密码重置"
    assert "<script>" not in rendered["html"]
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in rendered["html"]
    assert 'href="#"' in rendered["html"]


def test_read_key_or_path_falls_back_to_pem_file(tmp_path):
    pem_file = tmp_path / "apiclient_key.pem"
    pem_file.write_text("-----BEGIN PRIVATE KEY-----\nDEMO\n-----END PRIVATE KEY-----\n", encoding="utf-8")
    assert _read_key_or_path("inline-key", str(pem_file)) == "inline-key"
    assert "BEGIN PRIVATE KEY" in _read_key_or_path("", str(pem_file))
    assert _read_key_or_path("", str(tmp_path / "missing.pem")) == ""


@pytest.mark.asyncio
async def test_reveal_system_secret_rejects_non_secret_fields():
    with pytest.raises(HTTPException) as exc:
        await reveal_system_secret("site_name")
    assert exc.value.status_code == 400


def test_wechat_pay_hot_reload_from_system_settings():
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat, PublicFormat
    from services.wechat_pay import WeChatPayService

    priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    bare_priv = "".join(
        line
        for line in priv.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()).decode().splitlines()
        if not line.startswith("-----")
    )
    bare_pub = "".join(
        line
        for line in priv.public_key().public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo).decode().splitlines()
        if not line.startswith("-----")
    )

    svc = WeChatPayService()
    svc.configure_from_raw(
        {
            "wxpay_app_id": "wx_hot_reload_app",
            "wxpay_mch_id": "mch_test_example",
            "wxpay_api_v3_key": "0123456789abcdef0123456789abcdef",
            "wxpay_serial_no": "SERIAL_HOT_001",
            "wxpay_private_key": bare_priv,
            "wxpay_public_key": bare_pub,
            "wxpay_public_key_id": "PUB_ID_HOT",
            "api_endpoint": "https://studio.example.com",
        }
    )
    assert svc.is_configured() is True
    assert svc.mch_id == "mch_test_example"
    auth_header = svc.build_authorization("POST", "/v3/pay/transactions/native", "{}")
    assert 'mchid="mch_test_example"' in auth_header
    assert 'serial_no="SERIAL_HOT_001"' in auth_header


@pytest.mark.asyncio
async def test_alipay_rsa2_sign_verify_and_page_or_precreate_orders(monkeypatch):
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat, PublicFormat
    from services.alipay import AlipayError, AlipayService

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    priv_b64 = "".join(
        line
        for line in key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()).decode().splitlines()
        if not line.startswith("-----")
    )
    pub_b64 = "".join(
        line
        for line in key.public_key().public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo).decode().splitlines()
        if not line.startswith("-----")
    )

    ali = AlipayService()
    ali.configure_from_raw(
        {
            "alipay_enabled": True,
            "alipay_mode": "page",
            "alipay_app_id": "alipay_app_test_example",
            "alipay_private_key": priv_b64,
            "alipay_public_key": pub_b64,
            "alipay_gateway": "https://openapi.alipay.com/gateway.do",
            "site_url": "https://studio.example.com",
            "api_endpoint": "https://api.example.com",
        }
    )
    assert ali.is_configured() is True

    # 1. 电脑网站收银台签名跳转 URL
    page_order = await ali.create_order(
        out_trade_no="REC_ALI_PAGE_01",
        amount_yuan=Decimal("88.50"),
        subject="团队充值 - 测试组",
        timeout_minutes=20,
    )
    assert page_order["payment_method"] == "alipay_page"
    assert page_order["code_url"].startswith("https://openapi.alipay.com/gateway.do?")
    assert "alipay.trade.page.pay" in page_order["code_url"]

    # 2. 异步回调 RSA2 验签 + 金额校验
    notify_payload = {
        "app_id": "alipay_app_test_example",
        "out_trade_no": "REC_ALI_PAGE_01",
        "trade_no": "202612132200149999",
        "trade_status": "TRADE_SUCCESS",
        "total_amount": "88.50",
        "sign_type": "RSA2",
    }
    notify_payload["sign"] = ali.sign_params({k: v for k, v in notify_payload.items() if k != "sign_type"})
    assert ali.verify_notify(notify_payload) is True
    ali.validate_payment(notify_payload, "REC_ALI_PAGE_01", Decimal("88.50"))

    with pytest.raises(AlipayError):
        ali.validate_payment(notify_payload, "REC_ALI_PAGE_01", Decimal("999.00"))

    # 篡改金额后验签必须失败
    tampered = {**notify_payload, "total_amount": "0.01"}
    assert ali.verify_notify(tampered) is False


@pytest.mark.asyncio
async def test_s3_hybrid_and_dynamic_oss_proxy_routing(monkeypatch, tmp_path):
    import httpx
    from services.oss.aliyun import AliyunProvider
    from services.oss.base import configure_oss_from_raw, oss
    from services.oss.hybrid import HybridProvider
    from services.oss.s3 import S3Provider

    calls: list[tuple[str, str]] = []

    class FakeClient:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def put(self, url, *, content, headers):
            calls.append(("PUT", url))
            return httpx.Response(200, request=httpx.Request("PUT", url))

        async def get(self, url, *, headers):
            calls.append(("GET", url))
            req = httpx.Request("GET", url)
            if "r2.cloudflarestorage.com" in url and "fallback" in url:
                resp = httpx.Response(404, request=req)
                raise httpx.HTTPStatusError("not found", request=req, response=resp)
            return httpx.Response(200, content=b"from-bucket", request=req)

    monkeypatch.setattr("services.oss.s3.httpx.AsyncClient", FakeClient)
    monkeypatch.setattr("services.oss.aliyun.httpx.AsyncClient", FakeClient)

    s3 = S3Provider(
        endpoint="https://acc123.r2.cloudflarestorage.com",
        bucket="cat-outputs",
        access_key_id="r2_ak",
        secret_access_key="r2_sk",
        region="auto",
        public_base="https://cdn.cat.example",
        prefix="outputs/",
    )
    assert s3.enabled is True
    assert s3.force_path_style is True
    policy = s3.sign_form_upload("uploads/1/20261213/img.png", "image/png", 10 * 1024 * 1024)
    assert policy["method"] == "PUT"
    assert policy["url"].startswith("https://acc123.r2.cloudflarestorage.com/cat-outputs/uploads/1/20261213/img.png?")
    assert "X-Amz-Signature=" in policy["url"]
    assert policy["headers"]["Content-Type"] == "image/png"
    presigned = s3.presign_put_url("uploads/1/20261213/img.png", "image/png")
    assert "X-Amz-Signature=" in presigned
    assert s3.resolve_url("uploads/1/20261213/img.png") == "https://cdn.cat.example/uploads/1/20261213/img.png"
    assert s3.normalize_media_ref("https://cdn.cat.example/uploads/1/20261213/img.png?v=1") == "uploads/1/20261213/img.png"

    aws_s3 = S3Provider(
        endpoint="https://s3.ap-east-1.amazonaws.com",
        bucket="cat-aws",
        access_key_id="aws_ak",
        secret_access_key="aws_sk",
        region="ap-east-1",
    )
    aws_policy = aws_s3.sign_form_upload("uploads/1/20261213/img.png", "image/png", 10 * 1024 * 1024)
    assert aws_policy["method"] == "POST"
    assert aws_policy["url"] == "https://cat-aws.s3.ap-east-1.amazonaws.com/"
    assert aws_policy["fields"]["x-amz-algorithm"] == "AWS4-HMAC-SHA256"

    ali = AliyunProvider(
        bucket="cat-gz-temp",
        endpoint="https://oss-cn-guangzhou.aliyuncs.com",
        internal_endpoint="https://oss-cn-guangzhou.aliyuncs.com",
        public_base="https://gz-temp.cat.example",
        access_key_id="ali_ak",
        access_key_secret="ali_sk",
    )
    registry_file = tmp_path / "hybrid_temp_keys.json"
    hybrid = HybridProvider(
        primary=s3,
        temp_oss=ali,
        large_threshold_mb=1,
        registry_path=registry_file,
    )  # 1MB threshold for test

    # 小图片 (<= 1MB) 走 Cloudflare R2
    await hybrid.put_bytes("uploads/1/small.webp", b"x" * 1024, "image/webp")
    assert "r2.cloudflarestorage.com" in calls[-1][1]
    assert hybrid.resolve_url("uploads/1/small.webp") == "https://cdn.cat.example/uploads/1/small.webp"

    # 大参考视频 (> 1MB) 自动分流至阿里云广州 OSS，且重启后新实例仍保留路由记录
    await hybrid.put_bytes("uploads/1/big_ref.mp4", b"v" * (1024 * 1024 + 64), "video/mp4")
    assert "cat-gz-temp.oss-cn-guangzhou.aliyuncs.com" in calls[-1][1]
    assert hybrid.resolve_url("uploads/1/big_ref.mp4") == "https://gz-temp.cat.example/uploads/1/big_ref.mp4"

    restarted_hybrid = HybridProvider(
        primary=s3,
        temp_oss=ali,
        large_threshold_mb=1,
        registry_path=registry_file,
    )
    assert restarted_hybrid.resolve_url("uploads/1/big_ref.mp4") == "https://gz-temp.cat.example/uploads/1/big_ref.mp4"

    # 正式成片（/results/、/merged/ 等）即使 > 1MB 也必须永久写入 Cloudflare R2 主桶，绝不误入 2 天过期的临时桶
    await hybrid.put_bytes(
        "uploads/drama-dubbing/results/2/ep1-video.mp4",
        b"v" * (1024 * 1024 + 64),
        "video/mp4",
    )
    assert "r2.cloudflarestorage.com" in calls[-1][1]
    assert hybrid.resolve_url("uploads/drama-dubbing/results/2/ep1-video.mp4") == (
        "https://cdn.cat.example/uploads/drama-dubbing/results/2/ep1-video.mp4"
    )

    # R2 404 时自动回退到阿里云 OSS 读取
    data = await hybrid.get_bytes("uploads/1/fallback.mp4")
    assert data == b"from-bucket"
    assert "cat-gz-temp.oss-cn-guangzhou.aliyuncs.com" in calls[-1][1]

    # 动态代理热切换验证（测试完毕恢复为 local）
    try:
        configure_oss_from_raw(
            {
                "storage_driver": "s3",
                "s3_endpoint": "https://acc123.r2.cloudflarestorage.com",
                "s3_bucket": "cat-outputs",
                "s3_access_key_id": "r2_ak",
                "s3_secret_access_key": "r2_sk",
                "s3_public_base_url": "https://cdn.cat.example",
            }
        )
        assert oss.enabled is True
        assert oss.name == "s3"
        assert oss.studio_direct_enabled is True
        assert oss.resolve_url("uploads/9/demo.png") == "https://cdn.cat.example/uploads/9/demo.png"
    finally:
        configure_oss_from_raw({"storage_driver": "local"})
        assert oss.enabled is False
        assert oss.name == "local"
        assert oss.studio_direct_enabled is False


@pytest.mark.asyncio
async def test_aliyun_oss_internal_endpoint_cdn_type_a_auth_and_cache_control(monkeypatch):
    import hashlib
    import httpx
    from urllib.parse import parse_qs, urlsplit
    from services.oss.base import IMMUTABLE_MEDIA_CACHE_CONTROL, configure_oss_from_raw, normalize_media_url, oss, resolve_media_url
    from services.system_settings import SECRET_FIELDS

    assert "oss_cdn_auth_key" in SECRET_FIELDS

    put_requests: list[tuple[str, dict[str, str]]] = []

    class FakeClient:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def put(self, url, *, content, headers):
            put_requests.append((url, dict(headers)))
            return httpx.Response(200, request=httpx.Request("PUT", url))

    monkeypatch.setattr("services.oss.aliyun.httpx.AsyncClient", FakeClient)
    monkeypatch.setattr("config.settings.OSS_PUBLIC_BASE", "https://demo-bucket.oss-cn-guangzhou.aliyuncs.com")

    try:
        configure_oss_from_raw(
            {
                "storage_driver": "aliyun_oss",
                "media_direct_redirect_enabled": True,
                "oss_bucket": "demo-bucket",
                "oss_endpoint": "https://oss-cn-guangzhou.aliyuncs.com",
                "oss_internal_endpoint": "oss-cn-guangzhou-internal.aliyuncs.com",
                "oss_public_base_url": "https://cdn.drama.example",
                "oss_access_key_id": "ali_ak_demo",
                "oss_access_key_secret": "ali_sk_demo",
                "oss_cdn_auth_enabled": True,
                "oss_cdn_auth_key": "cdn_type_a_secret_key",
                "oss_cdn_auth_ttl_seconds": 3600,
            }
        )
        assert oss.enabled is True
        assert oss.direct_redirect_enabled is True

        # 1. 前端表单直传必须保持指向原始 OSS Bucket 域名（CNAME 不支持 POST 表单直传）
        form = oss.sign_form_upload("uploads/1/20270101/clip.mp4", "video/mp4", 50 * 1024 * 1024)
        assert form["url"] == "https://demo-bucket.oss-cn-guangzhou.aliyuncs.com"

        # 2. 服务端写入必须走内网 Endpoint，且默认附加 30 天 immutable 缓存头
        await oss.put_bytes("uploads/1/20270101/clip.mp4", b"video-bytes", "video/mp4")
        assert len(put_requests) == 1
        put_url, put_headers = put_requests[0]
        assert put_url == "https://demo-bucket.oss-cn-guangzhou-internal.aliyuncs.com/uploads/1/20270101/clip.mp4"
        assert put_headers.get("Cache-Control") == IMMUTABLE_MEDIA_CACHE_CONTROL

        # 3. 对外访问按阿里云 CDN A 方式生成 auth_key，且同时间窗口内 URL 稳定可缓存
        key = "uploads/1/20270101/第一集.mp4"
        signed_1 = resolve_media_url(key)
        signed_2 = oss.delegate.sign_get_url(key)
        assert signed_1 == signed_2
        parsed = urlsplit(signed_1)
        assert f"{parsed.scheme}://{parsed.netloc}" == "https://cdn.drama.example"
        assert parsed.path == "/uploads/1/20270101/%E7%AC%AC%E4%B8%80%E9%9B%86.mp4"
        auth_key = parse_qs(parsed.query)["auth_key"][0]
        exp_str, rand_str, uid_str, md5_hex = auth_key.split("-")
        expected_md5 = hashlib.md5(
            f"{parsed.path}-{exp_str}-{rand_str}-{uid_str}-cdn_type_a_secret_key".encode("utf-8")
        ).hexdigest()
        assert md5_hex == expected_md5

        # 4. 当前 CDN 鉴权链接与历史裸 OSS 源站链接均可无损归一为同一对象 key
        assert normalize_media_url(signed_1) == key
        assert normalize_media_url(
            "https://demo-bucket.oss-cn-guangzhou.aliyuncs.com/uploads/1/20270101/%E7%AC%AC%E4%B8%80%E9%9B%86.mp4"
        ) == key
    finally:
        configure_oss_from_raw({"storage_driver": "local"})


@pytest.mark.asyncio
async def test_public_legal_agreements_always_serve_software_info_and_creator_ip_ownership(monkeypatch):
    import httpx
    from fastapi import FastAPI
    from auth.api import public_router as auth_public_router
    from api.system_settings import router as sys_router
    from config import settings
    from models.system_setting import SystemSetting
    from services.legal_documents import FIELDS
    from services.system_settings import SYSTEM_CONFIG_ROW_KEY, ensure_system_settings_table

    # Simulate default deployment (such as novelvids.xiazq.com or source deployment) where LEGAL_* env vars are empty
    monkeypatch.setattr(settings, "AUTH_PROVIDER", "password")
    for variable in FIELDS.values():
        monkeypatch.setattr(settings, variable, "")

    await ensure_system_settings_table()
    # Seed legacy 3-line stub in DB to verify seamless upgrade without overwriting custom docs
    await SystemSetting.update_or_create(
        key=SYSTEM_CONFIG_ROW_KEY,
        defaults={
            "value": {
                "site_name": "猫影短剧",
                "login_agreement_enabled": False,
                "login_agreements": [
                    {
                        "id": "terms",
                        "title": "用户服务协议",
                        "content_md": (
                            "# 用户服务协议\n\n"
                            "3. **知识产权与资产安全**：您上传的原著剧本与生成的项目成片归您及所属团队所有，平台仅在提供服务所必需的范围内存储与处理。"
                        ),
                    },
                    {
                        "id": "custom-clause",
                        "title": "企业补充约定",
                        "content_md": "# 企业补充约定\n\n保留自定义补充内容不被覆盖。",
                    },
                ],
            }
        },
    )

    app = FastAPI()
    app.include_router(auth_public_router, prefix="/api/auth")
    app.include_router(sys_router, prefix="/api/system-settings")

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        for slug in ("terms", "ip-ownership", "privacy", "usage-policy", "custom-clause"):
            resp = await client.get(f"/api/auth/legal/{slug}")
            assert resp.status_code == 200, f"{slug} returned {resp.status_code}: {resp.text}"
            assert resp.headers["content-type"].startswith("text/html")
            assert "AI 漫剧与短剧创作软件" in resp.text
            assert "猫影短剧" in resp.text

        terms_html = (await client.get("/api/auth/legal/terms")).text
        assert 'id="ip-ownership"' in terms_html
        assert "MIT 开源许可证" in terms_html
        assert "9.1" in terms_html and "9.2" in terms_html and "9.3" in terms_html
        assert "输入内容" in terms_html and "生成内容" in terms_html
        assert "归属于您（即实际制作者）" in terms_html
        assert "**" not in terms_html

        custom_html = (await client.get("/api/auth/legal/custom-clause")).text
        assert "保留自定义补充内容不被覆盖" in custom_html

        json_resp = await client.get("/api/system-settings/legal-documents")
        assert json_resp.status_code == 200
        payload = json_resp.json()["data"]
        assert payload["software"]["site_name"] == "猫影短剧"
        assert payload["software"]["version"] == settings.VERSION
        doc_ids = [d["id"] for d in payload["documents"]]
        assert "terms" in doc_ids and "ip-ownership" in doc_ids and "custom-clause" in doc_ids

        missing_resp = await client.get("/api/auth/legal/non-existent-doc")
        assert missing_resp.status_code == 404
