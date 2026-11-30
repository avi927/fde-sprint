"""The plan phase: Bug ID -> ticket -> analysis -> location -> proposed fix + diff. Read-only."""

import logging
from collections.abc import Callable
from dataclasses import dataclass

import anyio

from app.agent.analyze import BugAnalysis, analyze_bug
from app.agent.budget import TokenPacer
from app.agent.hub import McpHub
from app.agent.locate import LocateResult, locate_bug
from app.agent.patch import FixProposal, Patch
from app.agent.propose import propose_fix
from app.agent.repo_reader import RepoReader
from app.agent.tickets import BUG_FIELDS, BugTicket, parse_bug
from app.config import Settings, get_settings

logger = logging.getLogger(__name__)

ANALYZE_RESERVE = 2_000  # tokens: analysis prompt + ticket + max output
PROPOSE_RESERVE = 3_000  # tokens: fix prompt + ticket + code excerpt + max output


@dataclass
class FixPlan:
    """Everything a developer needs to approve or reject the fix."""

    ticket: BugTicket
    analysis: BugAnalysis
    location: LocateResult
    proposal: FixProposal
    patch: Patch
    locate_steps: int
    fix_attempts: int
    input_tokens: int
    output_tokens: int


async def plan_fix(
    bug_id: int,
    hub: McpHub,
    settings: Settings | None = None,
    *,
    analyze: Callable = analyze_bug,
    locate: Callable = locate_bug,
    propose: Callable = propose_fix,
    pacer: TokenPacer | None = None,
) -> FixPlan:
    """Run the whole read-only plan phase for one bug. Nothing is written anywhere."""
    settings = settings or get_settings()
    pacer = pacer or TokenPacer()

    raw = await hub.call(
        "ado", "wit_work_item",
        {"action": "get", "project": settings.ado_project, "id": bug_id, "fields": BUG_FIELDS},
    )
    ticket = parse_bug(raw)

    await pacer.wait_for(ANALYZE_RESERVE)
    analysis, usage = await anyio.to_thread.run_sync(analyze, ticket)

    reader = RepoReader(hub, settings.github_base_branch)
    run = await locate(ticket, analysis, reader, pacer=pacer)

    source = await reader.file_text(run.result.file)  # already cached by the locate step
    await pacer.wait_for(PROPOSE_RESERVE)
    fix = await anyio.to_thread.run_sync(propose, ticket, analysis, run.result, source)

    plan = FixPlan(
        ticket=ticket,
        analysis=analysis,
        location=run.result,
        proposal=fix.proposal,
        patch=fix.patch,
        locate_steps=run.steps,
        fix_attempts=fix.attempts,
        input_tokens=usage["input_tokens"] + run.input_tokens + fix.input_tokens,
        output_tokens=usage["output_tokens"] + run.output_tokens + fix.output_tokens,
    )
    logger.info(
        "bug_fix_planned",
        extra={"extra_fields": {"bug_id": ticket.id, "file": plan.patch.file,
                                "changed_lines": plan.patch.changed_lines,
                                "input_tokens": plan.input_tokens, "output_tokens": plan.output_tokens}},
    )
    return plan


def render_plan(plan: FixPlan) -> str:
    """Human-readable plan + diff, for the terminal now and the approval screen later."""
    location = plan.location
    return "\n".join([
        f"Bug {plan.ticket.id}: {plan.ticket.title}",
        "",
        "PROBLEM",
        f"  {plan.analysis.summary}",
        f"  Expected: {plan.analysis.expected}",
        f"  Actual:   {plan.analysis.actual}",
        "",
        "LOCATION",
        f"  {location.file} :: {location.function} (lines {location.start_line}-{location.end_line})",
        f"  {location.reason}",
        "",
        f"PROPOSED FIX (confidence: {plan.proposal.confidence})",
        f"  {plan.proposal.explanation}",
        "",
        f"DIFF ({plan.patch.changed_lines} changed lines)",
        plan.patch.diff.rstrip("\n"),
        "",
        f"Cost: {plan.input_tokens} input / {plan.output_tokens} output tokens, "
        f"{plan.locate_steps} locate steps, {plan.fix_attempts} fix attempt(s)",
        "Nothing has been written to GitHub or Azure Boards.",
    ])