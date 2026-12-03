"""Unit tests for the scoring in scripts/run_locate_eval.py."""

from scripts.run_locate_eval import score_case
from app.agent.locate import LocateFailedError
from scripts.run_locate_eval import error_kind, redact, score_case

CASE = {"expected_files": ["app/context.py"], "expected_symbols": ["build_context"]}


def test_right_file_and_symbol():
    assert score_case(CASE, "app/context.py", "build_context") == {"file_hit": True, "symbol_hit": True}


def test_right_file_wrong_symbol():
    assert score_case(CASE, "/app/context.py", "sanitize") == {"file_hit": True, "symbol_hit": False}


def test_wrong_file_never_counts_the_symbol():
    assert score_case(CASE, "app/rag.py", "build_context") == {"file_hit": False, "symbol_hit": False}


def test_no_answer_scores_nothing():
    assert score_case(CASE, None, None) == {"file_hit": False, "symbol_hit": False}


def test_agent_failures_are_scored_as_misses():
    assert error_kind(LocateFailedError("no valid location after 10 steps")) == "agent"


def test_rate_limits_and_server_errors_are_infra():
    assert error_kind(RuntimeError("Error code: 413 - Request too large")) == "infra"    


def test_account_ids_are_redacted_from_saved_errors():
    text = redact("Rate limit reached in organization `org_01abcDEF123` on tokens per day")
    assert "org_01abcDEF123" not in text
    assert "org_[redacted]" in text    