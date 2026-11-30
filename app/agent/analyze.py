"""Step 1 of the agent: turn a BugTicket into a structured BugAnalysis (LLM, no tools)."""

import logging
import re
from collections.abc import Callable
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.agent.tickets import BugTicket
from app.llm_clients import LLMResult, call_openai
from app.prompts import load_prompt
from app.text_utils import strip_code_fences

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 3
_TICKET_TAGS = re.compile(r"</?\s*ticket\b[^>]*>", re.IGNORECASE)

LLMCall = Callable[..., LLMResult]


class AnalysisFailedError(Exception):
    """Raised when the model never returns a valid BugAnalysis."""


class BugAnalysis(BaseModel):
    """What the LLM understood about the bug."""

    model_config = ConfigDict(extra="forbid")

    summary: str = Field(min_length=1, max_length=400)
    expected: str = Field(min_length=1, max_length=400)
    actual: str = Field(min_length=1, max_length=400)
    component_guess: str = Field(min_length=1, max_length=100)
    search_terms: list[str] = Field(min_length=1, max_length=8)
    confidence: Literal["low", "medium", "high"]


def ticket_message(ticket: BugTicket) -> str:
    """The ticket as data inside <ticket> tags (tags inside the text are removed)."""
    def clean(text: str) -> str:
        return _TICKET_TAGS.sub("", text)

    return (
        "<ticket>\n"
        f"Title: {clean(ticket.title)}\n"
        f"Area: {ticket.area or 'unknown'}\n"
        f"Priority: {ticket.priority} | Severity: {ticket.severity}\n"
        f"Repro steps:\n{clean(ticket.repro_steps)}\n"
        "</ticket>"
    )


def analyze_bug(ticket: BugTicket, llm: LLMCall = call_openai) -> tuple[BugAnalysis, dict]:
    """Return (analysis, usage). Retries with feedback when the JSON is invalid."""
    system_prompt = load_prompt("bugfix_analyze", "v1")
    base = ticket_message(ticket)
    message = base
    usage = {"attempts": 0, "input_tokens": 0, "output_tokens": 0, "latency_ms": 0.0}

    for attempt in range(1, MAX_ATTEMPTS + 1):
        result = llm(message, system_prompt=system_prompt)
        usage["attempts"] = attempt
        usage["input_tokens"] += result.input_tokens
        usage["output_tokens"] += result.output_tokens
        usage["latency_ms"] = round(usage["latency_ms"] + result.latency_ms, 1)
        try:
            analysis = BugAnalysis.model_validate_json(strip_code_fences(result.text))
        except ValidationError as error:
            problems = "\n".join(
                f"- {'.'.join(str(p) for p in issue['loc']) or 'response'}: {issue['msg']}"
                for issue in error.errors()
            )
            logger.warning(
                "bug_analysis_invalid",
                extra={"extra_fields": {"bug_id": ticket.id, "attempt": attempt}},
            )
            message = (
                f"{base}\n\nYour previous answer was not valid. Problems:\n{problems}\n\n"
                "Return ONLY the JSON object with exactly the required fields."
            )
            continue

        logger.info(
            "bug_analysis_completed",
            extra={"extra_fields": {"bug_id": ticket.id, **usage, "confidence": analysis.confidence}},
        )
        return analysis, usage

    raise AnalysisFailedError(f"No valid analysis for bug {ticket.id} after {MAX_ATTEMPTS} attempts")