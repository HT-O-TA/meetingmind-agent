from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.api.v1.endpoints.users import logout
from app.core.security import create_access_token


@pytest.mark.asyncio
async def test_logout_writes_only_current_session_fingerprint():
    first = create_access_token({"sub": "7"})
    second = create_access_token({"sub": "7"})
    assert first != second
    db = SimpleNamespace(execute=AsyncMock(), commit=AsyncMock())

    await logout(authorization=f"Bearer {first}", db=db, current_user=SimpleNamespace(id=7))

    db.commit.assert_awaited_once()
    statement = db.execute.await_args_list[0].args[0].compile()
    assert first not in str(statement.params)
    assert len(statement.params["fingerprint"]) == 64
