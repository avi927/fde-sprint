"""Step 3 of the agent: the LLM proposes a minimal fix for the verified location (no tools, no writes)."""

import logging
from collections.abc import Callable
from dataclasses import dataclass

from pydantic import ValidationError

from app.agent.analyze import BugAnalysis, ticket_message
from app.agent.locate import LocateResult
from app.agent.patch import FixProposal, Patch, PatchError, build_patch
from app.agent.tickets import BugTicket
from app.agent.verify import find_symbol
from app.llm_clients import LLMResult, call_openai
from app.prompts import load_prompt
from app.text_utils import strip_code_fences

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 3
CONTEXT_LINES = 5  # extra lines shown above and below the faulty code
PROMPT_VERSION = "v1"

LLMCall = Callable[..., LLMResult]


class ProposeFailedError(Exception):
    """Raised when the model never returns a fix that passes the checks."""


@dataclass
class FixRun:
    proposal: FixProposal
    patch: Patch
    attempts: int
    input_tokens: int
    output_tokens: int


def code_excerpt(source: str, location: LocateResult) -> tuple[int, int, str]:
    """The faulty symbol plus a few lines around it, exactly as in the file (no line numbers)."""
    lines = source.replace("\r\n", "\n").splitlines(keepends=True)  # the model always sees \n
    start, end = find_symbol(source, location.function) or (location.start_line, location.end_line)
    first = max(1, start - CONTEXT_LINES)
    last = min(len(lines), end + CONTEXT_LINES)
    return first, last, "".join(lines[first - 1:last])


def fix_message(ticket: BugTicket, analysis: BugAnalysis, location: LocateResult, source: str) -> str:
    first, last, excerpt = code_excerpt(source, location)
    return (
        f"{ticket_message(ticket)}\n\n"
        f"<analysis>\n{analysis.model_dump_json(indent=2)}\n</analysis>\n\n"
        f"<location>\nfile: {location.file}\nsymbol: {location.function}\n"
        f"lines: {location.start_line}-{location.end_line}\nreason: {location.reason}\n</location>\n\n"
        f'<code file="{location.file}" lines="{first}-{last}">\n{excerpt}</code>'
    )


def _problems_from(error: ValidationError) -> list[str]:
    return [f"{'.'.join(str(p) for p in issue['loc']) or 'response'}: {issue['msg']}"
            for issue in error.errors()]


def propose_fix(
    ticket: BugTicket,
    analysis: BugAnalysis,
    location: LocateResult,
    source: str,
    llm: LLMCall = call_openai,
) -> FixRun:
    """Ask for a fix, check it in code, give feedback until it passes (max 3 attempts)."""
    system_prompt = load_prompt("bugfix_propose", PROMPT_VERSION)
    base = fix_message(ticket, analysis, location, source)
    message = base
    input_tokens = output_tokens = 0

    for attempt in range(1, MAX_ATTEMPTS + 1):
        result = llm(message, system_prompt=system_prompt)
        input_tokens += result.input_tokens
        output_tokens += result.output_tokens
        try:
            proposal = FixProposal.model_validate_json(strip_code_fences(result.text))
            if proposal.file.strip().lstrip("/") != location.file:
                raise PatchError([f"Only change {location.file}, not {proposal.file}."])
            patch = build_patch(proposal, source)
        except ValidationError as error:
            problems = _problems_from(error)
        except PatchError as error:
            problems = error.problems
        else:
            logger.info(
                "bug_fix_proposed",
                extra={"extra_fields": {"bug_id": ticket.id, "attempts": attempt, "file": patch.file,
                                        "changed_lines": patch.changed_lines}},
            )
            return FixRun(proposal, patch, attempt, input_tokens, output_tokens)

            logger.warning("bug_fix_rejected", extra={"extra_fields": {"bug_id": ticket.id, "attempt": attempt,
                                                                    "problems": problems}})
        message = (
            f"{base}\n\nYour previous fix was rejected. Problems:\n- " + "\n- ".join(problems)
            + "\n\nReturn ONLY the corrected JSON object."
        )

    raise ProposeFailedError(
        f"No valid fix for bug {ticket.id} after {MAX_ATTEMPTS} attempts. Last problems: {'; '.join(problems)}"
    )