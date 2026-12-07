"""Day 9 eval: can the agent find the code behind each planted bug?

Usage: python -m scripts.run_locate_eval            (all bugs in evals/bugfix_cases.json)
       python -m scripts.run_locate_eval 14099 14100 (only these bugs)
"""

import json
import re
import sys
import time
from datetime import datetime
from pathlib import Path

import anyio

from app.agent.analyze import AnalysisFailedError, analyze_bug
from app.agent.budget import TokenPacer
from app.agent.hub import McpHub
from app.agent.locate import PROMPT_VERSION, LocateFailedError, is_daily_limit, locate_bug
from app.agent.repo_reader import RepoReader
from app.agent.tickets import BUG_FIELDS, parse_bug
from app.config import PROJECT_ROOT, get_settings

CASES_PATH = PROJECT_ROOT / "evals" / "bugfix_cases.json"
RESULTS_DIR = PROJECT_ROOT / "evals" / "results"
ANALYZE_RESERVE = 2_000  # tokens: analysis prompt + ticket + max output
AGENT_FAILURES = (AnalysisFailedError, LocateFailedError)  # the agent tried and failed

def redact(text: str) -> str:
    """Provider account ids appear in rate-limit messages; never save them in result files."""
    return re.sub(r"org_[A-Za-z0-9]+", "org_[redacted]", text)


def error_kind(error: Exception) -> str:
    """'agent' = a wrong or missing answer; 'infra' = network, rate limit, MCP server, config."""
    return "agent" if isinstance(error, AGENT_FAILURES) else "infra"


def score_case(case: dict, file: str | None, symbol: str | None) -> dict:
    """Compare the agent's answer with the answer key."""
    file_hit = file is not None and file.strip().lstrip("/") in case["expected_files"]
    symbol_hit = file_hit and symbol in case["expected_symbols"]
    return {"file_hit": file_hit, "symbol_hit": symbol_hit}


async def run_case(hub: McpHub, case: dict, pacer: TokenPacer) -> dict:
    settings = get_settings()
    row: dict = {"bug_id": case["bug_id"], "name": case["name"], "prompt": f"bugfix_locate_{PROMPT_VERSION}","model": settings.openai_model}
    started = time.monotonic()
    try:
        raw = await hub.call(
            "ado",
            "wit_work_item",
            {"action": "get", "project": settings.ado_project, "id": case["bug_id"], "fields": BUG_FIELDS},
        )
        ticket = parse_bug(raw)
        await pacer.wait_for(ANALYZE_RESERVE)
        analysis, usage = analyze_bug(ticket)
        run = await locate_bug(ticket, analysis, RepoReader(hub, settings.github_base_branch), pacer=pacer)
    except Exception as error:  # noqa: BLE001 - one failing bug must not stop the eval
        row.update({"error": redact(f"{type(error).__name__}: {error}")[:300], "error_kind": error_kind(error),
        "daily_limit": is_daily_limit(error), **score_case(case, None, None),
        "seconds": round(time.monotonic() - started)})
        return row

    row.update(
        {
            "file": run.result.file,
            "symbol": run.result.function,
            "lines": [run.result.start_line, run.result.end_line],
            "confidence": run.result.confidence,
            "steps": run.steps,
            "rejected": run.rejected_submissions,
            "rejected_tool_calls": run.rejected_tool_calls,
            "tools": run.tools_used,
            "trimmed": run.trimmed_results,
            "waited_seconds": run.waited_seconds,
            "tokens_in": usage["input_tokens"] + run.input_tokens,
            "tokens_out": usage["output_tokens"] + run.output_tokens,
            **score_case(case, run.result.file, run.result.function),
            "seconds": round(time.monotonic() - started),
        }
    )
    return row


async def main(selected: list[int]) -> None:
    cases = json.loads(CASES_PATH.read_text(encoding="utf-8"))
    if selected:
        cases = [case for case in cases if case["bug_id"] in selected]

    print(f"Model: {get_settings().openai_model} | prompt: bugfix_locate_{PROMPT_VERSION} | bugs: {len(cases)}\n")
    rows = []
    pacer = TokenPacer()  # one pacer for the whole eval: the per-minute limit spans all bugs
    async with McpHub() as hub:
        for case in cases:
            row = await run_case(hub, case, pacer)
            rows.append(row)
            if row.get("error_kind") == "infra":
                mark = "ERR"
            else:
                mark = "OK " if row["symbol_hit"] else ("~  " if row["file_hit"] else "X  ")
            found = row.get("error") or f"{row['file']} :: {row['symbol']} (lines {row['lines']})"
            print(f"{mark} {row['bug_id']} {row['name']:<24} -> {found}", flush=True)
            if row.get("daily_limit"):
                print("\nGroq daily token limit reached - stopping early. Run again after it resets.")
                break

    infra = [row for row in rows if row.get("error_kind") == "infra"]
    scored = [row for row in rows if row.get("error_kind") != "infra"]  # agent failures count as misses
    done = [row for row in rows if "error" not in row]
    print(f"\nScored bugs: {len(scored)} (infra errors not scored: {len(infra)})")
    print(f"File hit:    {sum(r['file_hit'] for r in scored)}/{len(scored)}")
    print(f"Symbol hit:  {sum(r['symbol_hit'] for r in scored)}/{len(scored)}")
    print(f"Agent gave up: {len(scored) - len(done)}")
    if done:
        print(f"Avg steps:  {sum(r['steps'] for r in done) / len(done):.1f}   "
              f"rejected submissions: {sum(r['rejected'] for r in done)}   "
              f"rejected tool calls: {sum(r['rejected_tool_calls'] for r in done)}")
        print(f"Trimmed tool results: {sum(r['trimmed'] for r in done)}   "
              f"waited for rate limit: {pacer.waited_seconds:.0f}s total")
        print(f"Avg time:   {sum(r['seconds'] for r in done) / len(done):.0f}s per bug (including waits)")
        print(f"Avg tokens: {sum(r['tokens_in'] for r in done) // len(done)} in / "
              f"{sum(r['tokens_out'] for r in done) // len(done)} out per bug")

    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    out = RESULTS_DIR / f"locate_{datetime.now():%Y%m%d-%H%M%S}.json"
    out.write_text(json.dumps(rows, indent=2), encoding="utf-8")
    print(f"\nSaved: {out.relative_to(PROJECT_ROOT)}")


if __name__ == "__main__":
    anyio.run(main, [int(arg) for arg in sys.argv[1:]])