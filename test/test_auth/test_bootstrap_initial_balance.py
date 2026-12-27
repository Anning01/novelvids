from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from auth.bootstrap import ensure_super_admin
from config import settings


@pytest.mark.asyncio
@pytest.mark.parametrize(("configured", "expected"), [(10.0, Decimal("10.0")), (0.0, None)])
async def test_new_team_initial_balance_is_configurable(monkeypatch, configured, expected):
    from services import balance, team_provisioning

    monkeypatch.setattr(settings, "AUTH_PROVIDER", "password")
    monkeypatch.setattr(settings, "DEPLOYMENT_ROLE", "studio")
    monkeypatch.setattr(settings, "SUPER_ADMIN_USERNAME", "root")
    monkeypatch.setattr(settings, "SUPER_ADMIN_PASSWORD", "pw")
    monkeypatch.setattr(settings, "NEW_TEAM_INITIAL_BALANCE", configured)
    monkeypatch.setattr(
        team_provisioning,
        "create_owned_team",
        AsyncMock(return_value=SimpleNamespace(id=7)),
    )
    top_up = AsyncMock()
    monkeypatch.setattr(balance, "top_up", top_up)

    await ensure_super_admin()

    if expected is None:
        top_up.assert_not_awaited()
    else:
        top_up.assert_awaited_once()
        assert top_up.await_args.args[0] == 7
        assert top_up.await_args.args[1] == expected
