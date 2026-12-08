from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from app.agents.state import TaskType, WorkflowType
from app.core.security import AccessContext
from app.services.context_assembler import ContextAssembler
from app.services.intent_router import IntentRouter
from app.services.project_profile import read_project_profile


@pytest.mark.asyncio
async def test_closed_route_bypasses_classifier_only_for_scoped_exact_request():
    classifier = Mock()
    router = IntentRouter(semantic_task_classifier=classifier)
    decision = await router.route_layered("查看本次会议纪要。", meeting_id=8)
    assert decision.workflow_type == WorkflowType.MINUTES
    assert decision.reason == "rule_gate"
    classifier.detect_confident.assert_not_called()

    classifier.detect_confident.return_value = TaskType.QA
    decision = await router.route_layered("查看本次会议纪要。")
    assert decision.reason == "lightweight_classifier"


@pytest.mark.asyncio
@pytest.mark.parametrize("intent", [None, TaskType.MULTI])
async def test_uncertain_classifier_uses_complex_workflow(intent):
    router = IntentRouter(semantic_task_classifier=Mock(detect_confident=Mock(return_value=intent)))
    decision = await router.route_layered("这件事请处理一下")
    assert decision.workflow_type == WorkflowType.COMPLEX


@pytest.mark.asyncio
async def test_profile_filters_meetings_before_reading_current_actions():
    meeting = SimpleNamespace(id=3, title="上线会", status="completed", minutes="同意周五上线", summary=None)
    todo = SimpleNamespace(
        id=7, meeting_id=3, title="更新上线清单", assignee_name=None,
        due_date=None, status="in_progress", source_speech_id=11,
    )
    db = SimpleNamespace(execute=AsyncMock(side_effect=[
        Mock(all=Mock(return_value=[meeting])),
        Mock(all=Mock(return_value=[todo])),
    ]))
    profile = await read_project_profile(
        db, AccessContext(user_id=2, department="研发", meeting_ids=[3]),
        [99, 3, 3], action_first=True,
    )
    first_query = db.execute.await_args_list[0].args[0].compile()
    assert [3] in first_query.params.values()
    assert "meetings.organizer_id" in str(first_query) and "meetings.department" in str(first_query)
    assert profile[0]["ref"] == "meeting:3:todo:7"
    assert profile[0]["status"] == "in_progress"
    assert profile[0]["assignee"] is None and profile[0]["due_date"] is None
    assert profile[1]["ref"] == "meeting:3:minutes"


def test_project_profile_injection_is_bounded_and_marked_as_knowledge():
    profile = [{"ref": f"meeting:{index}:minutes", "excerpt": "决议" * 110} for index in range(30)]
    result = ContextAssembler(max_items=100).assemble_state(
        {"project_profile": profile}, max_chars=5000, consumer="test",
    )
    assert 0 < len(result.manifest["included"]) < 10
    assert len(result.text) < 2500
    assert "ref:meeting:0:minutes" in result.text
    assert "权限:knowledge" in result.text
