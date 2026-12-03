"""Day 9: analyze + locate real bugs (read-only).

Usage: python -m scripts.locate_smoke 14098
       python -m scripts.locate_smoke 14098 14101   (pauses between bugs for Groq's rate limit)
"""

import sys

import anyio

from app.agent.analyze import analyze_bug
from app.agent.hub import McpHub
from app.agent.locate import LocateFailedError, locate_bug
from app.agent.repo_reader import RepoReader
from app.agent.tickets import BUG_FIELDS, parse_bug
from app.config import get_settings

PAUSE_BETWEEN_BUGS = 30  # seconds; Groq's free tier counts tokens per minute


async def main(bug_ids: list[int]) -> None:
    settings = get_settings()
    async with McpHub() as hub:
        for index, bug_id in enumerate(bug_ids):
            if index:
                print(f"\n(waiting {PAUSE_BETWEEN_BUGS}s for the rate limit window)")
                await anyio.sleep(PAUSE_BETWEEN_BUGS)

            raw = await hub.call(
                "ado",
                "wit_work_item",
                {"action": "get", "project": settings.ado_project, "id": bug_id, "fields": BUG_FIELDS},
            )
            ticket = parse_bug(raw)
            analysis, usage = analyze_bug(ticket)
            reader = RepoReader(hub, settings.github_base_branch)
            try:
                run = await locate_bug(ticket, analysis, reader)
            except LocateFailedError as error:
                print(f"\n=== Bug {ticket.id}: {ticket.title}\nFAILED: {error}")
                print(f"search terms: {analysis.search_terms}")
                print("\n".join(error.trace))
                continue

            print(f"\n=== Bug {ticket.id}: {ticket.title}")
            print(run.result.model_dump_json(indent=2))
            print(f"tools: {' -> '.join(run.tools_used)}")
            print(f"steps={run.steps} rejected={run.rejected_submissions} "
                  f"tokens analyze={usage['input_tokens']}/{usage['output_tokens']} "
                  f"locate={run.input_tokens}/{run.output_tokens}")


if __name__ == "__main__":
    ids = [int(arg) for arg in sys.argv[1:]] or [14098]
    anyio.run(main, ids)