from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from app.core.config import settings
from app.services import risk_rule_service
from app.services.risk_rule_service import RiskRuleService
from app.services.semantic_risk_service import SemanticRiskService


@pytest.mark.asyncio
async def test_semantic_risk_uses_configured_model_and_parses_chat_text(monkeypatch):
    monkeypatch.setattr(settings, "LLM_MODEL", "configured-model")
    llm = SimpleNamespace(chat=AsyncMock(return_value='{"risk_level":"HIGH","confidence":0.9}'))
    result = await SemanticRiskService().assess_risk("发布数据", llm)
    assert llm.chat.await_args.kwargs["model"] == "configured-model"
    assert result.risk_level == "HIGH"


@pytest.mark.asyncio
async def test_rules_load_in_async_context_and_filter_tenant(monkeypatch):
    rule = Mock()
    rule.to_dict.return_value = {
        "name": "租户规则", "keywords": ["归档"], "level": "HIGH", "tenant_id": "a",
    }
    db = SimpleNamespace(execute=AsyncMock(return_value=Mock(scalars=Mock(
        return_value=Mock(all=Mock(return_value=[rule])),
    ))))

    @asynccontextmanager
    async def session():
        yield db

    monkeypatch.setattr(risk_rule_service, "AsyncSessionLocal", session, raising=False)
    service = RiskRuleService()
    assert (await service.evaluate_risk("归档", "a"))[:2] == ("HIGH", True)
    assert (await service.evaluate_risk("归档"))[:2] == ("LOW", False)
    assert db.execute.await_count == 1
    service.reload()
    db.execute.side_effect = ConnectionError("fixture unavailable")
    assert (await service.evaluate_risk("删除文档"))[:2] == ("CRITICAL", True)
