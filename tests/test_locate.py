"""Unit tests for app/agent/repo_reader.py and app/agent/locate.py (fake hub, fake LLM)."""

import json
from types import SimpleNamespace

import anyio
import pytest

from app.agent.analyze import BugAnalysis
from app.agent.locate import LocateFailedError, locate_bug
from app.agent.repo_reader import RepoReader, outline_python
from app.agent.tickets import BugTicket

SOURCE = '''"""Doc."""


def helper(x):
    return x + 1


def buggy(a, b):
    total = a + b
    return total - 1
'''

LISTING = json.dumps([{"type": "file", "path": "app/calc.py", "size": 90}])
TICKET = BugTicket(id=1, title="BE - Sum is off by one", area="BE", state="New", priority=2,
                   severity="3 - Medium", repro_steps="buggy(1, 2) returns 2, expected 3", comment_count=0)
ANALYSIS = BugAnalysis(summary="s", expected="e", actual="a", component_guess="calc",
                       search_terms=["buggy"], confidence="high")


class FakeHub:
    target = SimpleNamespace(owner="me", repo="proj")

    def __init__(self) -> None:
        self.calls: list[str] = []

    async def call(self, server, tool, arguments):
        self.calls.append(arguments["path"])
        if arguments["path"].endswith("/"):
            return LISTING
        return "successfully downloaded text file (SHA: 1)\n" + SOURCE


def tool_call(name: str, arguments: dict, call_id: str) -> SimpleNamespace:
    return SimpleNamespace(id=call_id, function=SimpleNamespace(name=name, arguments=json.dumps(arguments)))


def reply(*calls) -> SimpleNamespace:
    message = SimpleNamespace(content=None, tool_calls=list(calls) or None)
    usage = SimpleNamespace(prompt_tokens=100, completion_tokens=20)
    return SimpleNamespace(choices=[SimpleNamespace(message=message)], usage=usage)


class FakeChat:
    def __init__(self, replies) -> None:
        self.replies = list(replies)
        self.seen: list[list[dict]] = []

    def __call__(self, messages, tools):
        self.seen.append(list(messages))
        return self.replies.pop(0)


SUBMIT = {"file": "app/calc.py", "function": "buggy", "start_line": 10, "end_line": 10,
          "reason": "returns total - 1", "confidence": "high"}


def test_outline_python_lists_functions_with_line_ranges():
    outline = outline_python(SOURCE)
    assert "4-5     def helper" in outline
    assert "8-10    def buggy" in outline


def test_reader_fetches_each_file_once():
    hub = FakeHub()
    reader = RepoReader(hub, "bug-playground")

    async def scenario():
        await reader.outline("app/calc.py")
        return await reader.read_lines("app/calc.py", 8, 10)

    text = anyio.run(scenario)
    assert "  10|     return total - 1" in text
    assert hub.calls == ["app/calc.py"]


def test_read_lines_is_clamped_to_the_file():
    reader = RepoReader(FakeHub(), "bug-playground")
    text = anyio.run(reader.read_lines, "app/calc.py", 0, 999)
    assert text.startswith("# app/calc.py lines 1-10 of 10")


def test_locate_loop_explores_then_submits():
    chat = FakeChat([
        reply(tool_call("outline_file", {"path": "app/calc.py"}, "c1")),
        reply(tool_call("read_lines", {"path": "app/calc.py", "start": 8, "end": 10}, "c2")),
        reply(tool_call("submit_location", SUBMIT, "c3")),
    ])
    run = anyio.run(locate_bug, TICKET, ANALYSIS, RepoReader(FakeHub(), "bug-playground"), chat)
    assert run.result.function == "buggy"
    assert run.steps == 3
    assert run.tools_used == ["outline_file", "read_lines", "submit_location"]
    assert run.input_tokens == 300
    # the tool result from step 2 was given back to the model in step 3
    assert any("return total - 1" in str(m.get("content")) for m in chat.seen[2])


def test_invalid_submission_gets_feedback_then_retries():
    bad = {**SUBMIT, "confidence": "certain"}
    chat = FakeChat([reply(tool_call("outline_file", {"path": "app/calc.py"}, "c1")),
                     reply(tool_call("submit_location", bad, "c2")),
                     reply(tool_call("submit_location", SUBMIT, "c3"))])
    run = anyio.run(locate_bug, TICKET, ANALYSIS, RepoReader(FakeHub(), "bug-playground"), chat)
    assert run.steps == 3
    assert "Invalid submission" in chat.seen[2][-1]["content"]


def test_unverified_submission_is_rejected_then_corrected():
    wrong = {**SUBMIT, "function": "does_not_exist"}
    chat = FakeChat([reply(tool_call("outline_file", {"path": "app/calc.py"}, "c1")),
                     reply(tool_call("submit_location", wrong, "c2")),
                     reply(tool_call("submit_location", SUBMIT, "c3"))])
    run = anyio.run(locate_bug, TICKET, ANALYSIS, RepoReader(FakeHub(), "bug-playground"), chat)
    assert run.result.function == "buggy"
    assert run.rejected_submissions == 1
    assert "failed verification" in chat.seen[2][-1]["content"]


def test_step_limit_raises():
    chat = FakeChat([reply(tool_call("outline_file", {"path": "app/calc.py"}, f"c{n}")) for n in range(10)])
    with pytest.raises(LocateFailedError):
        anyio.run(locate_bug, TICKET, ANALYSIS, RepoReader(FakeHub(), "bug-playground"), chat)


def test_outline_python_includes_module_constants():
    outline = outline_python('import re\n_PATTERN = re.compile("x")\n\n\ndef f():\n    LOCAL = 1\n')
    assert "2-2     var _PATTERN" in outline
    assert "LOCAL" not in outline  # only module-level names