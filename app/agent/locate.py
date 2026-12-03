"""Step 2 of the agent: the LLM explores the repo (read-only) and names the faulty code."""

import json
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal

import anyio
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.agent.analyze import BugAnalysis, ticket_message
from app.agent.budget import TokenPacer, estimate_request_tokens, trim_old_tool_results
from app.agent.repo_reader import RepoReader
from app.agent.tickets import BugTicket
from app.agent.verify import verify_location
from app.config import get_settings
from app.llm_clients import get_openai_client
from app.prompts import load_prompt

logger = logging.getLogger(__name__)

MAX_STEPS = 10
MAX_RETRIES_PER_STEP = 3
RATE_LIMIT_WAIT_SECONDS = 20
PROMPT_VERSION = "v2"
TOOL_NAMES = "list_folder, outline_file, read_lines, search, submit_location"


def _is_tool_call_rejection(error: Exception) -> bool:
    """Groq refused the model's output itself (HTTP 400): bad tool call, invalid JSON, or unparsable output."""
    text = str(error).lower()
    return (
        "tool call validation failed" in text
        or "failed to parse tool call arguments" in text
        or "parsing failed" in text
    )


def is_daily_limit(error: object) -> bool:
    """429 on tokens or requests per DAY: waiting 20 seconds will not help."""
    return "per day" in str(error)


def _is_rate_limit(error: Exception) -> bool:
    """429 on the per-MINUTE limit: waiting a little fixes it (a 413 or a daily limit does not)."""
    return "Error code: 429" in str(error) and not is_daily_limit(error)


class LocateFailedError(Exception):
    """Raised when the model doesn't submit a valid location within the step limit."""

    def __init__(self, message: str, trace: list[str] | None = None) -> None:
        super().__init__(message)
        self.trace = trace or []  # one short line per step, to see what the model did


class LocateResult(BaseModel):
    """Where the model thinks the bug is."""

    model_config = ConfigDict(extra="forbid")

    file: str = Field(min_length=1)
    function: str = Field(min_length=1)
    start_line: int = Field(ge=1)
    end_line: int = Field(ge=1)
    reason: str = Field(min_length=1, max_length=600)
    confidence: Literal["low", "medium", "high"]


@dataclass
class LocateRun:
    """The result plus what happened along the way (for logs and evals)."""

    result: LocateResult
    steps: int
    input_tokens: int
    output_tokens: int
    tools_used: list[str] = field(default_factory=list)
    rejected_submissions: int = 0
    rejected_tool_calls: int = 0
    trimmed_results: int = 0
    waited_seconds: float = 0.0


def _function(name: str, description: str, properties: dict, required: list[str]) -> dict:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {"type": "object", "properties": properties, "required": required},
        },
    }


TOOLS = [
    _function(
        "list_folder",
        "List files and sub-folders of a folder in the repository, e.g. 'app/'.",
        {"path": {"type": "string"}},
        ["path"],
    ),
    _function(
        "outline_file",
        "Show the module-level constants, classes and functions of a Python file with their line ranges.",
        {"path": {"type": "string"}},
        ["path"],
    ),
    _function(
        "read_lines",
        "Read a range of lines (max 100) from a file, with line numbers.",
        {
            "path": {"type": "string"},
            "start": {"type": "integer", "minimum": 1},
            "end": {"type": "integer", "minimum": 1},
        },
        ["path", "start", "end"],
    ),
    _function(
        "search",
        "Case-insensitive text search in the Python files under app/. Returns up to 15 'path:line: code'.",
        {"text": {"type": "string"}},
        ["text"],
    ),
    _function(
        "submit_location",
        "Submit your final answer: the file, the function or module-level variable, and the line range that contain the bug.",
        {
            "file": {"type": "string"},
            "function": {"type": "string"},
            "start_line": {"type": "integer", "minimum": 1},
            "end_line": {"type": "integer", "minimum": 1},
            "reason": {"type": "string"},
            "confidence": {"type": "string", "enum": ["low", "medium", "high"]},
        },
        ["file", "function", "start_line", "end_line", "reason", "confidence"],
    ),
]


def _default_chat(messages: list[dict], tools: list[dict]) -> Any:
    settings = get_settings()
    return get_openai_client().chat.completions.create(
        model=settings.openai_model,
        messages=messages,
        tools=tools,
        max_completion_tokens=settings.llm_max_output_tokens,
    )


async def _run_tool(reader: RepoReader, name: str, arguments: dict) -> str:
    """Run one exploration tool; errors become text the model can react to."""
    try:
        if name == "list_folder":
            return await reader.list_folder(arguments["path"])
        if name == "outline_file":
            return await reader.outline(arguments["path"])
        if name == "read_lines":
            return await reader.read_lines(arguments["path"], arguments["start"], arguments["end"])
        if name == "search":
            return await reader.search(arguments["text"])
        return f"Unknown tool: {name}"
    except Exception as error:  # noqa: BLE001 - report any failure back to the model
        return f"ERROR: {type(error).__name__}: {error}"


async def _ask_model(chat: Callable, messages: list[dict], pacer: TokenPacer, max_output: int) -> Any:
    """One model call that respects the per-minute budget; waits and retries on 429."""
    for attempt in range(1, MAX_RETRIES_PER_STEP + 1):
        await pacer.wait_for(estimate_request_tokens(messages, TOOLS, max_output))
        try:
            return await anyio.to_thread.run_sync(chat, messages, TOOLS)
        except Exception as error:
            if not _is_rate_limit(error) or attempt == MAX_RETRIES_PER_STEP:
                raise
            logger.warning("llm_rate_limited", extra={"extra_fields": {"attempt": attempt}})
            pacer.waited_seconds += RATE_LIMIT_WAIT_SECONDS
            await pacer.sleep(RATE_LIMIT_WAIT_SECONDS)
    raise AssertionError("unreachable")


async def locate_bug(
    ticket: BugTicket,
    analysis: BugAnalysis,
    reader: RepoReader,
    chat: Callable[[list[dict], list[dict]], Any] = _default_chat,
    pacer: TokenPacer | None = None,
) -> LocateRun:
    """Let the model explore with read-only tools until it submits a location."""
    pacer = pacer or TokenPacer()
    max_output = get_settings().llm_max_output_tokens
    root = await reader.list_folder("app/")
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": load_prompt("bugfix_locate", PROMPT_VERSION)},
        {
            "role": "user",
            "content": (
                f"{ticket_message(ticket)}\n\n"
                f"<analysis>\n{analysis.model_dump_json(indent=2)}\n</analysis>\n\n"
                f"<repository_folder path=\"app/\">\n{root}\n</repository_folder>"
            ),
        },
    ]
    tools_used: list[str] = []
    input_tokens = output_tokens = 0
    rejected = 0
    bad_tool_calls = 0
    trace: list[str] = []

    trimmed = 0
    for step in range(1, MAX_STEPS + 1):
        # Keep the request small: stub old tool results, all of them if still too big.
        trimmed += trim_old_tool_results(messages, keep_last=2)
        if estimate_request_tokens(messages, TOOLS, max_output) > pacer.budget:
            trimmed += trim_old_tool_results(messages, keep_last=0, min_chars=200)
        try:
            response = await _ask_model(chat, messages, pacer, max_output)
        except Exception as error:
            if not _is_tool_call_rejection(error):
                raise
            bad_tool_calls += 1
            trace.append(f"{step}: (output rejected by Groq)")
            detail = str(error).split("validation failed:")[-1].strip()[:300]
            messages.append(
                {
                    "role": "user",
                    "content": f"Your last tool call was rejected: {detail}\n"
                    f"Only these tools exist: {TOOL_NAMES}. Always pass every required argument.",
                }
            )
            continue
        if response.usage:
            input_tokens += response.usage.prompt_tokens
            output_tokens += response.usage.completion_tokens
        message = response.choices[0].message

        if not message.tool_calls:
            trace.append(f"{step}: (answered without a tool call)")
            messages.append({"role": "assistant", "content": message.content or ""})
            messages.append({"role": "user", "content": "Use the tools. Finish by calling submit_location."})
            continue

        messages.append(
            {
                "role": "assistant",
                "content": message.content,
                "tool_calls": [
                    {
                        "id": call.id,
                        "type": "function",
                        "function": {"name": call.function.name, "arguments": call.function.arguments},
                    }
                    for call in message.tool_calls
                ],
            }
        )

        for call in message.tool_calls:
            name = call.function.name
            tools_used.append(name)
            try:
                arguments = json.loads(call.function.arguments or "{}")
            except json.JSONDecodeError:
                arguments = None

            if name == "submit_location" and arguments is not None:
                try:
                    result = LocateResult.model_validate(arguments)
                except ValidationError as error:
                    content = f"Invalid submission: {error.errors()[0]['msg']}. Submit again."
                else:
                    problems = verify_location(
                        result.file, result.function, result.start_line, result.end_line, reader.files
                    )
                    if problems:
                        rejected += 1
                        trace.append(f"{step}: submit {result.file}::{result.function} "
                                     f"{result.start_line}-{result.end_line} REJECTED: {'; '.join(problems)}")
                        content = "Your submission failed verification:\n- " + "\n- ".join(problems)
                        content += "\nFix this and call submit_location again."
                    else:
                        logger.info(
                            "bug_located",
                            extra={"extra_fields": {"bug_id": ticket.id, "steps": step, "file": result.file,
                                                    "tools_used": len(tools_used), "rejected": rejected,
                                                    "rejected_tool_calls": bad_tool_calls,
                                                    "waited_seconds": round(pacer.waited_seconds, 1)}},
                        )
                        return LocateRun(
                            result, step, input_tokens, output_tokens, tools_used, rejected,
                            bad_tool_calls, trimmed, round(pacer.waited_seconds, 1),
                        )
            elif arguments is None:
                content = "ERROR: arguments were not valid JSON."
            else:
                content = await _run_tool(reader, name, arguments)
                outcome = " -> ERROR" if content.startswith("ERROR") else ""
                trace.append(f"{step}: {name} {json.dumps(arguments)[:100]}{outcome}")

            messages.append({"role": "tool", "tool_call_id": call.id, "content": content})

    raise LocateFailedError(f"No valid location for bug {ticket.id} after {MAX_STEPS} steps", trace)