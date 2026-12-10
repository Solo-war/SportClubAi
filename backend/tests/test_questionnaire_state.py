from types import SimpleNamespace
from unittest.mock import Mock


def test_read_overlapping_discard_keeps_captured_draft_status(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://unused@localhost/unused")
    from backend.clients.questionnaire import state

    db = Mock()
    db.get.return_value = SimpleNamespace(state="discarded", answers={"limitations_status": "unknown"})
    context = SimpleNamespace(draft_revision_id="draft-id", completed_revision_id=None,
                              profile_id=None, context_version="captured-context")
    result = state(db, context)
    assert result["status"] == "draft"
    assert result["revision_id"] == "draft-id"
    assert result["readiness"] == "incomplete"
