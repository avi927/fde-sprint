"""Unit tests for app/agent/budget.py (fake clock, no real waiting)."""

import anyio

from app.agent.budget import TRIMMED, TokenPacer, estimate_request_tokens, trim_old_tool_results


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.now += seconds


def test_requests_under_budget_do_not_wait():
    clock = FakeClock()
    pacer = TokenPacer(8_000, clock=clock, sleep=clock.sleep)

    async def scenario():
        await pacer.wait_for(3_000)
        await pacer.wait_for(3_000)

    anyio.run(scenario)
    assert pacer.waited_seconds == 0


def test_request_over_budget_waits_for_the_window():
    clock = FakeClock()
    pacer = TokenPacer(8_000, clock=clock, sleep=clock.sleep)  # budget 7,200

    async def scenario():
        await pacer.wait_for(5_000)
        clock.now = 10.0
        await pacer.wait_for(5_000)

    anyio.run(scenario)
    assert 50 <= pacer.waited_seconds <= 51  # waited until the first request left the 60 s window


def test_trim_keeps_last_results_and_small_ones():
    big = "x" * 500
    messages = [
        {"role": "system", "content": "s"},
        {"role": "tool", "tool_call_id": "1", "content": big},
        {"role": "tool", "tool_call_id": "2", "content": "small"},
        {"role": "tool", "tool_call_id": "3", "content": big},
        {"role": "tool", "tool_call_id": "4", "content": big},
    ]
    assert trim_old_tool_results(messages, keep_last=2) == 1
    assert messages[1]["content"] == TRIMMED
    assert messages[2]["content"] == "small"
    assert messages[3]["content"] == big and messages[4]["content"] == big
    assert messages[1]["tool_call_id"] == "1"  # the link to the tool call is kept


def test_estimate_includes_reserved_output():
    assert estimate_request_tokens([], [], max_output=1_000) > 1_000