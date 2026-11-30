"""Unit tests for app/agent/propose.py (fake LLM, no network)."""

import json

import pytest

from app.agent.analyze import BugAnalysis
from app.agent.locate import LocateResult
from app.agent.propose import ProposeFailedError, code_excerpt, fix_message, propose_fix
from app.agent.tickets import BugTicket
from app.llm_clients import LLMResult

SOURCE = '''"""Doc."""


def helper(x):
    return x + 1


def buggy(a, b):
    total = a + b
    return total - 1
'''

TICKET = BugTicket(id=1, title="BE - Sum is off by one", area="BE", state="New", priority=2,
                   severity="3 - Medium", repro_steps="buggy(1, 2) returns 2, expected 3", comment_count=0)
ANALYSIS = BugAnalysis(summary="s", expected="e", actual="a", component_guess="calc",
                       search_terms=["buggy"], confidence="high")
LOCATION = LocateResult(file="app/calc.py", function="buggy", start_line=10, end_line=10,
                        reason="returns total - 1", confidence="high")
GOOD = {"file": "app/calc.py",
        "edits": [{"old": "    return total - 1\n", "new": "    return total\n"}],
        "explanation": "The - 1 makes every sum one too small.", "confidence": "high"}


class FakeLLM:
    def __init__(self, *answers: str) -> None:
        self.answers = list(answers)
        self.prompts: list[str] = []

    def __call__(self, prompt: str, system_prompt: str = "") -> LLMResult:
        self.prompts.append(prompt)
        return LLMResult(provider="fake", model="fake", text=self.answers.pop(0),
                         input_tokens=100, output_tokens=20, latency_ms=1.0)


def test_excerpt_is_the_symbol_with_context_and_no_line_numbers():
    first, last, excerpt = code_excerpt(SOURCE, LOCATION)
    assert (first, last) == (3, 10)
    assert "def buggy(a, b):\n    total = a + b\n    return total - 1\n" in excerpt
    assert "10|" not in excerpt


def test_message_contains_ticket_location_and_code():
    message = fix_message(TICKET, ANALYSIS, LOCATION, SOURCE)
    assert "<ticket>" in message and "<location>" in message
    assert '<code file="app/calc.py" lines="3-10">' in message


def test_good_fix_is_accepted_first_time():
    run = propose_fix(TICKET, ANALYSIS, LOCATION, SOURCE, llm=FakeLLM(json.dumps(GOOD)))
    assert run.attempts == 1
    assert "+    return total\n" in run.patch.diff
    assert run.input_tokens == 100


def test_old_text_not_found_gets_feedback_then_retry():
    wrong = {**GOOD, "edits": [{"old": "return total-1", "new": "return total"}]}
    llm = FakeLLM(json.dumps(wrong), json.dumps(GOOD))
    run = propose_fix(TICKET, ANALYSIS, LOCATION, SOURCE, llm=llm)
    assert run.attempts == 2
    assert "not found" in llm.prompts[1]


def test_other_file_is_rejected():
    other = {**GOOD, "file": "app/other.py"}
    llm = FakeLLM(json.dumps(other), json.dumps(GOOD))
    run = propose_fix(TICKET, ANALYSIS, LOCATION, SOURCE, llm=llm)
    assert run.attempts == 2
    assert "Only change app/calc.py" in llm.prompts[1]


def test_invalid_json_gets_feedback():
    llm = FakeLLM("not json", json.dumps(GOOD))
    run = propose_fix(TICKET, ANALYSIS, LOCATION, SOURCE, llm=llm)
    assert run.attempts == 2
    assert "previous fix was rejected" in llm.prompts[1]


def test_gives_up_after_three_bad_answers():
    with pytest.raises(ProposeFailedError):
        propose_fix(TICKET, ANALYSIS, LOCATION, SOURCE, llm=FakeLLM("x", "y", "z"))


def test_excerpt_never_shows_windows_line_endings():
    _, _, excerpt = code_excerpt(SOURCE.replace("\n", "\r\n"), LOCATION)
    assert "\r" not in excerpt


def test_failure_message_says_why():
    with pytest.raises(ProposeFailedError, match="Last problems"):
        propose_fix(TICKET, ANALYSIS, LOCATION, SOURCE, llm=FakeLLM("x", "y", "z"))