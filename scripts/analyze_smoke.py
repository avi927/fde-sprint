"""Day 9: read Bug tickets through the hub and let the LLM analyze them (no tools yet).

Usage: python -m scripts.analyze_smoke 14098 14101
"""

import sys

import anyio

from app.agent.analyze import analyze_bug
from app.agent.hub import McpHub
from app.agent.tickets import BUG_FIELDS, parse_bug
from app.config import get_settings

PAUSE_SECONDS = 5  # stay well under Groq's free-tier tokens per minute


async def main(bug_ids: list[int]) -> None:
    settings = get_settings()
    async with McpHub() as hub:
        for index, bug_id in enumerate(bug_ids):
            if index:
                await anyio.sleep(PAUSE_SECONDS)
            raw = await hub.call(
                "ado",
                "wit_work_item",
                {"action": "get", "project": settings.ado_project, "id": bug_id, "fields": BUG_FIELDS},
            )
            ticket = parse_bug(raw)
            analysis, usage = analyze_bug(ticket)
            print(f"\n=== Bug {ticket.id}: {ticket.title}")
            print(analysis.model_dump_json(indent=2))
            print(f"attempts={usage['attempts']} tokens={usage['input_tokens']}/{usage['output_tokens']} "
                  f"latency={usage['latency_ms']} ms")


if __name__ == "__main__":
    ids = [int(arg) for arg in sys.argv[1:]] or [14098]
    anyio.run(main, ids)