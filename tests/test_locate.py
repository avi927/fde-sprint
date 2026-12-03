"""Unit tests for app/agent/repo_reader.py and app/agent/locate.py (fake hub, fake LLM)."""

import json
from types import SimpleNamespace

import anyio
import pytest

from app.agent.analyze import BugAnalysis
from app.agent.locate import LocateFailedError, _is_tool_call_rejection, locate_bug
from app.agent.repo_reader import RepoReader, outline_python
from app.agent.tickets import BugTicket
from app.agent.budget import TRIMMED, TokenPacer
from app.agent.repo_reader import RepoReader, outline_python, strip_download_note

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
    
def run_locate(chat, pacer=None, hub=None):
    """Run the loop with a pacer that never waits, unless a test passes its own."""
    pacer = pacer or TokenPacer(tokens_per_minute=10**9)
    reader = RepoReader(hub or FakeHub(), "bug-playground")
    return anyio.run(locate_bug, TICKET, ANALYSIS, reader, chat, pacer)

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
    run = run_locate(chat)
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
    run = run_locate(chat)
    assert run.steps == 3
    assert "Invalid submission" in chat.seen[2][-1]["content"]


def test_unverified_submission_is_rejected_then_corrected():
    wrong = {**SUBMIT, "function": "does_not_exist"}
    chat = FakeChat([reply(tool_call("outline_file", {"path": "app/calc.py"}, "c1")),
                     reply(tool_call("submit_location", wrong, "c2")),
                     reply(tool_call("submit_location", SUBMIT, "c3"))])
    run = run_locate(chat)
    assert run.result.function == "buggy"
    assert run.rejected_submissions == 1
    assert "failed verification" in chat.seen[2][-1]["content"]


def test_step_limit_raises():
    chat = FakeChat([reply(tool_call("outline_file", {"path": "app/calc.py"}, f"c{n}")) for n in range(10)])
    with pytest.raises(LocateFailedError):
        run_locate(chat)


def test_outline_python_includes_module_constants():
    outline = outline_python('import re\n_PATTERN = re.compile("x")\n\n\ndef f():\n    LOCAL = 1\n')
    assert "2-2     var _PATTERN" in outline
    assert "LOCAL" not in outline  # only module-level names


def test_search_finds_lines_and_does_not_count_as_opening():
    reader = RepoReader(FakeHub(), "bug-playground")
    text = anyio.run(reader.search, "TOTAL - 1")
    assert text == "app/calc.py:10: return total - 1"
    assert reader.files == {}  # search alone is not evidence for verification


def test_search_without_matches():
    reader = RepoReader(FakeHub(), "bug-playground")
    assert anyio.run(reader.search, "nothing here").startswith("No matches")


def test_submit_after_search_only_is_rejected():
    chat = FakeChat([reply(tool_call("search", {"text": "total"}, "c1")),
                     reply(tool_call("submit_location", SUBMIT, "c2")),
                     reply(tool_call("read_lines", {"path": "app/calc.py", "start": 8, "end": 10}, "c3")),
                     reply(tool_call("submit_location", SUBMIT, "c4"))])
    run = run_locate(chat)
    assert run.rejected_submissions == 1
    assert run.tools_used == ["search", "submit_location", "read_lines", "submit_location"]


class RejectingChat(FakeChat):
    """First call fails the way Groq does when the model calls an unknown tool."""

    def __call__(self, messages, tools):
        if not self.seen:
            self.seen.append(list(messages))
            raise RuntimeError("Error code: 400 - Tool call validation failed: tool call validation "
                               "failed: attempted to call tool 'search_web' which was not in request.tools")
        return super().__call__(messages, tools)


def test_rejected_tool_call_becomes_feedback_and_loop_continues():
    chat = RejectingChat([reply(tool_call("outline_file", {"path": "app/calc.py"}, "c1")),
                          reply(tool_call("submit_location", SUBMIT, "c2"))])
    run = run_locate(chat)
    assert run.rejected_tool_calls == 1
    assert run.result.function == "buggy"
    assert "Only these tools exist" in chat.seen[1][-1]["content"]


def test_other_errors_are_not_swallowed():
    assert not _is_tool_call_rejection(RuntimeError("Error code: 429 - rate limit"))
    with pytest.raises(RuntimeError):
        class Broken(FakeChat):
            def __call__(self, messages, tools):
                raise RuntimeError("Error code: 500 - server error")
        run_locate(Broken([]))



class RateLimitedChat(FakeChat):
    """First call fails with 429, like Groq when the per-minute token window is full."""

    def __call__(self, messages, tools):
        if not self.seen:
            self.seen.append(list(messages))
            raise RuntimeError("Error code: 429 - Rate limit reached for tokens per minute (TPM)")
        return super().__call__(messages, tools)


def test_rate_limit_waits_then_retries_the_same_step():
    slept: list[float] = []

    async def fake_sleep(seconds):
        slept.append(seconds)

    chat = RateLimitedChat([reply(tool_call("outline_file", {"path": "app/calc.py"}, "c1")),
                            reply(tool_call("submit_location", SUBMIT, "c2"))])
    run = run_locate(chat, TokenPacer(tokens_per_minute=10**9, sleep=fake_sleep))
    assert slept == [20]
    assert run.waited_seconds == 20
    assert run.steps == 2  # the 429 did not use up a step
    assert run.rejected_tool_calls == 0


def test_request_too_large_is_not_retried():
    class TooLarge(FakeChat):
        def __call__(self, messages, tools):
            raise RuntimeError("Error code: 413 - Request too large ... Limit 8000, Requested 8626")

    with pytest.raises(RuntimeError, match="413"):
        run_locate(TooLarge([]))


class BigFileHub(FakeHub):
    """Same file plus 40 filler lines, so each read_lines result is large enough to trim."""

    async def call(self, server, tool, arguments):
        raw = await super().call(server, tool, arguments)
        if arguments["path"].endswith("/"):
            return raw
        return raw + "".join(f"\n# filler line {n} to make the file bigger" for n in range(40))


def test_old_tool_results_are_trimmed_but_the_last_two_are_kept():
    read = {"path": "app/calc.py", "start": 1, "end": 50}
    chat = FakeChat([reply(tool_call("read_lines", read, f"c{i}")) for i in range(1, 5)]
                    + [reply(tool_call("submit_location", SUBMIT, "c5"))])
    run = run_locate(chat, hub=BigFileHub())
    last_request = chat.seen[-1]
    tool_results = [m["content"] for m in last_request if m["role"] == "tool"]
    assert len(tool_results) == 4
    assert tool_results[:2] == [TRIMMED, TRIMMED]
    assert TRIMMED not in tool_results[2:]
    assert run.trimmed_results == 2        



def test_invalid_json_arguments_count_as_a_rejected_tool_call():
    assert _is_tool_call_rejection(RuntimeError("Error code: 400 - Failed to parse tool call arguments as JSON"))


def test_daily_limit_is_not_retried():
    slept: list[float] = []

    async def fake_sleep(seconds):
        slept.append(seconds)

    class DailyLimit(FakeChat):
        def __call__(self, messages, tools):
            raise RuntimeError("Error code: 429 - Rate limit reached on tokens per day (TPD): Limit 200000")

    with pytest.raises(RuntimeError, match="per day"):
        run_locate(DailyLimit([]), TokenPacer(tokens_per_minute=10**9, sleep=fake_sleep))
    assert slept == []  # no pointless 20-second retries    



def test_file_text_is_exact_including_the_final_newline():
    assert strip_download_note("successfully downloaded text file (SHA: 1)\nx = 1\n") == "x = 1\n"
    assert strip_download_note("x = 1\n") == "x = 1\n"



def test_unparsable_model_output_counts_as_a_rejected_tool_call():
    assert _is_tool_call_rejection(RuntimeError("Error code: 400 - Parsing failed. The model generated output that could not be parsed."))


def test_failure_keeps_a_trace_of_every_step():
    chat = FakeChat([reply(tool_call("outline_file", {"path": "app/calc.py"}, f"c{i}")) for i in range(10)])
    with pytest.raises(LocateFailedError) as error:
        run_locate(chat)
    assert len(error.value.trace) == 10
    assert error.value.trace[0].startswith("1: outline_file")



class RealisticHub(FakeHub):
    """Like the real GitHub server: the folder has an empty __init__.py, and fetching an
    empty file fails inside the MCP client (the server sends a resource without text)."""

    LISTING = json.dumps([
        {"type": "file", "path": "app/__init__.py", "size": 0},
        {"type": "file", "path": "app/calc.py", "size": 90},
        {"type": "file", "path": "app/odd.py", "size": 10},
    ])

    async def call(self, server, tool, arguments):
        self.calls.append(arguments["path"])
        if arguments["path"].endswith("/"):
            return self.LISTING
        if arguments["path"] in ("app/__init__.py", "app/odd.py"):
            raise RuntimeError("14 validation errors for CallToolResult")
        return "successfully downloaded text file (SHA: 1)\n" + SOURCE


def test_search_skips_empty_files_and_survives_unreadable_ones():
    hub = RealisticHub()
    text = anyio.run(RepoReader(hub, "bug-playground").search, "total - 1")
    assert "app/calc.py:10:" in text
    assert "(could not read: app/odd.py)" in text
    assert "app/__init__.py" not in hub.calls  # size 0: never fetched


def test_trace_marks_tool_errors():
    chat = FakeChat([reply(tool_call("read_lines", {"path": "app/calc.py", "start": 999, "end": 1000}, f"c{i}"))
                     for i in range(10)])
    with pytest.raises(LocateFailedError) as error:
        run_locate(chat)
    assert error.value.trace[0].endswith("-> ERROR")    