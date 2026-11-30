"""Unit tests for app/agent/pipeline.py: the steps are wired together correctly (all fakes)."""

import json
from types import SimpleNamespace

import anyio

from app.agent.analyze import BugAnalysis
from app.agent.budget import TokenPacer
from app.agent.locate import LocateResult, LocateRun
from app.agent.patch import Edit, FixProposal, build_patch
from app.agent.pipeline import plan_fix, render_plan
from app.agent.propose import FixRun

SOURCE = "def buggy(a, b):\n    total = a + b\n    return total - 1\n"
WORK_ITEM = json.dumps({"id": 7, "fields": {
    "System.WorkItemType": "Bug", "System.Title": "BE - Sum is off by one", "System.State": "New",
    "Microsoft.VSTS.Common.Priority": 2, "Microsoft.VSTS.Common.Severity": "3 - Medium",
    "Microsoft.VSTS.TCM.ReproSteps": "<div>buggy(1, 2) returns 2</div>", "System.CommentCount": 0}})
ANALYSIS = BugAnalysis(summary="Sum is one too small.", expected="3", actual="2",
                       component_guess="calc", search_terms=["buggy"], confidence="high")
LOCATION = LocateResult(file="app/calc.py", function="buggy", start_line=3, end_line=3,
                        reason="returns total - 1", confidence="high")
PROPOSAL = FixProposal(file="app/calc.py",
                       edits=[Edit(old="    return total - 1\n", new="    return total\n")],
                       explanation="Remove the - 1.", confidence="high")
SETTINGS = SimpleNamespace(ado_project="Test Project", github_base_branch="bug-playground")


class FakeHub:
    target = SimpleNamespace(owner="me", repo="proj")

    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    async def call(self, server, tool, arguments):
        self.calls.append((server, tool))
        if server == "ado":
            return WORK_ITEM
        return "successfully downloaded text file (SHA: 1)\n" + SOURCE


def fake_analyze(ticket):
    return ANALYSIS, {"input_tokens": 10, "output_tokens": 1}


async def fake_locate(ticket, analysis, reader, pacer=None):
    return LocateRun(LOCATION, steps=3, input_tokens=100, output_tokens=10)


def fake_propose(ticket, analysis, location, source):
    assert source == SOURCE  # the real file text reaches the fix step
    return FixRun(PROPOSAL, build_patch(PROPOSAL, source), attempts=1, input_tokens=1000, output_tokens=100)


def run_plan(hub):
    return anyio.run(lambda: plan_fix(7, hub, SETTINGS, analyze=fake_analyze, locate=fake_locate,
                                      propose=fake_propose, pacer=TokenPacer(tokens_per_minute=10**9)))


def test_plan_runs_every_step_and_adds_up_tokens():
    plan = run_plan(FakeHub())
    assert plan.ticket.id == 7 and plan.ticket.area == "BE"
    assert plan.patch.file == "app/calc.py"
    assert (plan.input_tokens, plan.output_tokens) == (1110, 111)
    assert (plan.locate_steps, plan.fix_attempts) == (3, 1)


def test_plan_only_reads():
    hub = FakeHub()
    run_plan(hub)
    assert hub.calls == [("ado", "wit_work_item"), ("github", "get_file_contents")]


def test_render_shows_location_fix_and_diff():
    text = render_plan(run_plan(FakeHub()))
    assert "app/calc.py :: buggy (lines 3-3)" in text
    assert "-    return total - 1" in text and "+    return total" in text
    assert "Nothing has been written" in text