"""Public password signup creates an ordinary account with an isolated workspace."""

import asyncio
from unittest.mock import AsyncMock

import pytest

from auth.models import Team, TeamMember, User, UserSession
from auth.schemas import RegisterIn
from auth.security import hash_token, verify_password
from auth.service import auth_service
from config import settings
from services.invites import create_invite

pytestmark = [pytest.mark.asyncio, pytest.mark.skipif(not settings.AUTH_ENABLED, reason='requires auth')]


@pytest.fixture(autouse=True)
def password_signup(monkeypatch):
    monkeypatch.setattr(settings, 'AUTH_PROVIDER', 'password')
    monkeypatch.setattr(settings, 'PASSWORD_SIGNUP_ENABLED', True, raising=False)


async def test_public_signup_creates_an_ordinary_user_and_own_team(client):
    unrelated = await Team.create(name='Existing team')
    response = await client.post('/api/auth/register', json={
        'username': ' new-creator ', 'nickname': '小影', 'password': 'a-long-password',
    })
    payload = response.json()
    assert payload['code'] == 0, payload
    user = await User.get(username='new-creator')
    assert not user.is_super_admin and user.nickname == '小影'
    assert verify_password('a-long-password', user.password_hash)
    assert 'password_hash' not in payload['data']['user']
    team = await Team.get(owner_user_id=user.id)
    assert team.balance == 0
    assert await TeamMember.filter(user=user).count() == 1
    assert not await TeamMember.filter(user=user, team=unrelated).exists()
    token = payload['data']['token']
    assert await UserSession.filter(user=user, token_hash=hash_token(token)).exists()
    headers = {'Authorization': f'Bearer {token}'}
    me = (await client.get('/api/auth/me', headers=headers)).json()
    assert me['data']['is_super_admin'] is False
    assert me['data']['memberships'][0]['team_id'] == team.id
    assert (await client.get('/api/users', headers=headers)).json()['code'] == 403
    assert (await client.post('/api/auth/login', json={
        'username': 'new-creator', 'password': 'a-long-password',
    })).json()['code'] == 0


@pytest.mark.parametrize('extra', [{'is_super_admin': True}, {'role': 'admin'}, {'status': 1}])
async def test_public_signup_rejects_privilege_fields(client, extra):
    response = await client.post('/api/auth/register', json={
        'username': 'ordinary', 'password': 'a-long-password', **extra,
    })
    assert response.json()['code'] == 422
    assert not await User.filter(username='ordinary').exists()


@pytest.mark.parametrize('changes', [{'username': '   '}, {'password': 'short'}, {'invite_token': ''}])
async def test_signup_validates_credentials_before_creating_data(client, changes):
    response = await client.post('/api/auth/register', json={
        'username': 'ordinary', 'password': 'a-long-password', **changes,
    })
    assert response.json()['code'] == 422
    assert not await User.all().exists()


async def test_duplicate_signup_is_atomic_and_does_not_create_more_teams(client):
    body = {'username': 'same-name', 'password': 'a-long-password'}
    replies = await asyncio.gather(*(client.post('/api/auth/register', json=body) for _ in range(2)))
    assert sorted(reply.json()['code'] for reply in replies) == [0, 400]
    assert await User.filter(username='same-name').count() == 1
    assert await Team.all().count() == 1
    assert await TeamMember.all().count() == 1
    assert await UserSession.all().count() == 1


async def test_failed_workspace_creation_rolls_back_user_and_session(monkeypatch):
    monkeypatch.setattr('services.team_provisioning.create_owned_team', AsyncMock(side_effect=RuntimeError('workspace unavailable')))
    with pytest.raises(RuntimeError, match='workspace unavailable'):
        await auth_service.register(RegisterIn(username='rollback', password='a-long-password'))
    assert not await User.filter(username='rollback').exists()
    assert not await UserSession.all().exists()


async def test_signup_switch_does_not_disable_existing_invitation_registration(client, monkeypatch):
    monkeypatch.setattr(settings, 'PASSWORD_SIGNUP_ENABLED', False)
    status = (await client.get('/api/auth/status')).json()['data']
    assert status['registration_enabled'] is False
    body = {'username': 'invited', 'password': 'a-long-password'}
    assert (await client.post('/api/auth/register', json=body)).json()['code'] == 403
    team = await Team.create(name='Inviting team')
    invite = await create_invite(team.id, 'creator')
    reply = (await client.post('/api/auth/register', json={**body, 'invite_token': invite.token})).json()
    assert reply['code'] == 0, reply
    user = await User.get(username='invited')
    assert not user.is_super_admin
    assert (await TeamMember.get(user=user, team=team)).role == 'creator'


async def test_qiling_provider_never_exposes_password_signup(client, monkeypatch):
    monkeypatch.setattr(settings, 'AUTH_PROVIDER', 'qiling')
    assert (await client.get('/api/auth/status')).json()['data']['registration_enabled'] is False
    response = await client.post('/api/auth/register', json={'username': 'ordinary', 'password': 'a-long-password'})
    assert response.json()['code'] == 404
    assert not await User.all().exists()


async def test_status_reports_password_registration_available(client):
    assert (await client.get('/api/auth/status')).json()['data']['registration_enabled'] is True


async def test_invalid_invite_never_falls_back_to_public_signup(client):
    response = await client.post('/api/auth/register', json={
        'username': 'bad-invite', 'password': 'a-long-password', 'invite_token': 'missing',
    })
    assert response.json()['code'] == 404
    assert not await User.all().exists()


async def test_public_signup_uses_existing_ip_rate_limit(client, monkeypatch):
    monkeypatch.setattr(settings, 'LOGIN_RATE_LIMIT_ENABLED', True)
    monkeypatch.setattr(settings, 'LOGIN_RATE_LIMIT_IP_ATTEMPTS', 2)
    for number in range(2):
        assert (await client.post('/api/auth/register', json={
            'username': f'limited-{number}', 'password': 'a-long-password',
        })).json()['code'] == 0
    response = await client.post('/api/auth/register', json={
        'username': 'limited-third', 'password': 'a-long-password',
    })
    assert response.status_code == 429
    assert int(response.headers['Retry-After']) > 0
    assert not await User.filter(username='limited-third').exists()


async def test_email_only_signup_defaults_username_and_nickname_and_reset_password_auto_logins(client):
    import time
    from services import system_settings

    # 1. 注册仅传邮箱与密码 -> 自动生成默认用户名与昵称
    reg_resp = await client.post('/api/auth/register', json={
        'email': '  DirectorAlice@Example.com  ',
        'password': 'initial-password-123',
    })
    reg_body = reg_resp.json()
    assert reg_body['code'] == 0, reg_body
    old_token = reg_body['data']['token']
    user = await User.get(email='directoralice@example.com')
    assert user.username == 'directoralice@example.com'
    assert user.nickname == 'directoralice'

    # 2. 使用邮箱 + 密码直接登录
    login_resp = await client.post('/api/auth/login', json={
        'username': 'DirectorAlice@example.com',
        'password': 'initial-password-123',
    })
    assert login_resp.json()['code'] == 0

    # 3. 找回密码：输入邮箱 + 验证码 + 新密码 -> 重置后直接返回新会话（无需二次登录），旧会话自动失效
    await system_settings.update_system_settings({'password_reset_enabled': True})
    system_settings._PASSWORD_RESET_CODES['directoralice@example.com'] = ('839204', time.time() + 600.0)

    reset_resp = await client.post('/api/auth/password-reset/confirm', json={
        'email': 'DirectorAlice@example.com',
        'email_code': '839204',
        'new_password': 'brand-new-password-456',
    })
    reset_body = reset_resp.json()
    assert reset_body['code'] == 0, reset_body
    new_token = reset_body['data']['token']
    assert new_token and new_token != old_token
    assert reset_body['data']['user']['email'] == 'directoralice@example.com'

    # 旧会话已吊销，新会话直接进入系统可用
    old_me = await client.get('/api/auth/me', headers={'Authorization': f'Bearer {old_token}'})
    assert old_me.json()['code'] == 401
    new_me = await client.get('/api/auth/me', headers={'Authorization': f'Bearer {new_token}'})
    assert new_me.json()['code'] == 0
    assert new_me.json()['data']['user']['nickname'] == 'directoralice'


async def test_anti_bot_registration_defenses_block_honeypot_disposable_aliases_otp_bruteforce_and_ip_flood(client, monkeypatch):
    import time
    from services import system_settings

    # 1. 蜜罐字段（Honeypot）拦截自动化填表机器人
    hp_resp = await client.post('/api/auth/register', json={
        'email': 'human@outlook.com',
        'password': 'valid-password-123',
        'website': 'https://spam-bot.example',
    })
    assert hp_resp.json()['code'] == 400
    assert not await User.filter(email='human@outlook.com').exists()

    # 2. 一次性临时接码邮箱黑名单拦截
    disp_resp = await client.post('/api/auth/register', json={
        'email': 'bot99@mailinator.com',
        'password': 'valid-password-123',
    })
    assert disp_resp.json()['code'] == 400
    assert '临时或一次性' in disp_resp.json()['message']

    # 3. `+` 号别名刷号拦截 + Gmail 点号变体防重复领赠金
    plus_resp = await client.post('/api/auth/register', json={
        'email': 'farmer+001@gmail.com',
        'password': 'valid-password-123',
    })
    assert plus_resp.json()['code'] == 400
    assert '别名' in plus_resp.json()['message']

    g1 = await client.post('/api/auth/register', json={
        'email': 'creator.studio@gmail.com',
        'password': 'valid-password-123',
    })
    assert g1.json()['code'] == 0
    g2 = await client.post('/api/auth/register', json={
        'email': 'creatorstudio@gmail.com',
        'password': 'valid-password-123',
    })
    assert g2.json()['code'] == 400
    assert '已注册' in g2.json()['message']

    # 4. 6 位邮箱验证码连续输错 5 次后立即作废（即使第 6 次提交正确验证码也拒绝）
    await system_settings.update_system_settings({'email_verify_enabled': True})
    try:
        system_settings._store_otp_code(
            system_settings._EMAIL_CODES, 'target@qq.com', '667788', time.time() + 600.0
        )
        for i in range(5):
            wrong = await client.post('/api/auth/register', json={
                'email': 'target@qq.com',
                'email_code': f'00000{i}',
                'password': 'valid-password-123',
            })
            assert wrong.json()['code'] == 400
        # 5 次错误后验证码在服务端已被立即销毁，且同 IP 触发 429 锁定、换新代理 IP 提交真实验证码也返回 400！
        assert 'target@qq.com' not in system_settings._EMAIL_CODES
        same_ip_locked = await client.post('/api/auth/register', json={
            'email': 'target@qq.com',
            'email_code': '667788',
            'password': 'valid-password-123',
        })
        assert same_ip_locked.status_code == 429
        rotated_ip_burned = await client.post(
            '/api/auth/register',
            headers={'X-Forwarded-For': '203.0.113.88'},
            json={
                'email': 'target@qq.com',
                'email_code': '667788',
                'password': 'valid-password-123',
            },
        )
        assert rotated_ip_burned.json()['code'] == 400
        assert not await User.filter(email='target@qq.com').exists()
    finally:
        await system_settings.update_system_settings({'email_verify_enabled': False})

    # 5. 单 IP 每小时成功注册账号数上限拦截批量注册机
    monkeypatch.setattr(settings, 'LOGIN_RATE_LIMIT_ENABLED', True)
    monkeypatch.setattr(settings, 'LOGIN_RATE_LIMIT_IP_ATTEMPTS', 100)
    monkeypatch.setattr(settings, 'REGISTER_RATE_LIMIT_IP_HOURLY_ACCOUNTS', 2)
    fresh_ip = {'X-Forwarded-For': '198.51.100.77'}
    for idx in range(2):
        ok = await client.post('/api/auth/register', headers=fresh_ip, json={
            'email': f'legit{idx}@qq.com',
            'password': 'valid-password-123',
        })
        assert ok.json()['code'] == 0
    flood = await client.post('/api/auth/register', headers=fresh_ip, json={
        'email': 'legit3@qq.com',
        'password': 'valid-password-123',
    })
    assert flood.status_code == 429
    assert int(flood.headers['Retry-After']) > 0
    assert not await User.filter(email='legit3@qq.com').exists()


@pytest.mark.asyncio
async def test_turnstile_verification_gates_registration_when_enabled(client, monkeypatch):
    from unittest.mock import AsyncMock, MagicMock, patch
    from services import system_settings

    monkeypatch.setattr(settings, 'AUTH_PROVIDER', 'password')
    monkeypatch.setattr(settings, 'PASSWORD_SIGNUP_ENABLED', True)
    monkeypatch.setattr(settings, 'LOGIN_RATE_LIMIT_ENABLED', False)
    await system_settings.update_system_settings({
        'turnstile_enabled': True,
        'turnstile_site_key': '0x4AAAAAATestSiteKey',
        'turnstile_secret_key': '0x4AAAAAATestSecretKey',
    })
    try:
        # Public settings exposes site_key, never secret_key
        pub = (await client.get('/api/system-settings/public')).json()['data']
        assert pub['turnstile_enabled'] is True
        assert pub['turnstile_site_key'] == '0x4AAAAAATestSiteKey'
        assert 'turnstile_secret_key' not in pub

        # Missing token rejected
        missing = await client.post('/api/auth/register', json={
            'email': 'ts-missing@qq.com',
            'password': 'valid-password-123',
        })
        assert missing.json()['code'] == 400

        # Invalid siteverify response rejected
        fake_bad = MagicMock(status_code=200)
        fake_bad.json.return_value = {'success': False, 'error-codes': ['invalid-input-response']}
        fake_client = AsyncMock()
        fake_client.post.return_value = fake_bad
        fake_client.__aenter__.return_value = fake_client
        with patch('httpx.AsyncClient', return_value=fake_client):
            bad = await client.post('/api/auth/register', json={
                'email': 'ts-bad@qq.com',
                'password': 'valid-password-123',
                'turnstile_token': 'bad-token',
            })
            assert bad.json()['code'] == 400

        # Valid siteverify response succeeds
        fake_ok = MagicMock(status_code=200)
        fake_ok.json.return_value = {'success': True, 'action': 'signup', 'hostname': 'test'}
        fake_client.post.return_value = fake_ok
        with patch('httpx.AsyncClient', return_value=fake_client):
            ok = await client.post('/api/auth/register', json={
                'email': 'ts-ok@qq.com',
                'password': 'valid-password-123',
                'turnstile_token': 'valid-token',
            })
            assert ok.json()['code'] == 0
    finally:
        await system_settings.update_system_settings({'turnstile_enabled': False})
