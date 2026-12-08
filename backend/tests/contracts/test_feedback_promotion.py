from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from app.models.feedback import BadCaseCategory
from app.services.feedback_service import FeedbackService


@pytest.mark.asyncio
async def test_feedback_promotion_commits_link_once_and_reuses_case():
    feedback = SimpleNamespace(bad_case_id=None, input_text="question", output_text="answer")
    db = SimpleNamespace(
        execute=AsyncMock(return_value=Mock(scalar_one_or_none=Mock(return_value=feedback))),
        add=Mock(), flush=AsyncMock(), commit=AsyncMock(), get=AsyncMock(),
    )
    db.flush.side_effect = lambda: setattr(db.add.call_args.args[0], "id", 42)
    service = FeedbackService(db)
    case = await service.promote_feedback("feedback", BadCaseCategory.OTHER, priority="medium")
    db.get.return_value = case
    replay = await service.promote_feedback("feedback", BadCaseCategory.OTHER, priority="medium")
    assert case is replay
    assert feedback.bad_case_id == 42
    assert case.input_text == feedback.input_text
    db.add.assert_called_once()
    db.commit.assert_awaited_once()
