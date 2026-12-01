"""Day 10: plan a fix for one real bug, print the plan + diff, and save it. Read-only on GitHub/ADO.

Usage: python -m scripts.plan_smoke 14098
"""

import sys

import anyio

from app.agent.analyze import AnalysisFailedError
from app.agent.hub import McpHub
from app.agent.locate import LocateFailedError, is_daily_limit
from app.agent.pipeline import plan_fix, render_plan
from app.agent.plan_store import save_plan
from app.agent.propose import ProposeFailedError
from app.config import get_settings
from app.db import get_connection

AGENT_FAILURES = (AnalysisFailedError, LocateFailedError, ProposeFailedError)


async def main(bug_id: int) -> None:
    async with McpHub() as hub:
        try:
            plan = await plan_fix(bug_id, hub)
        except AGENT_FAILURES as error:
            print(f"AGENT FAILED ({type(error).__name__}): {error}")
            return
        except Exception as error:
            if not is_daily_limit(error):
                raise
            print("Groq daily token limit reached. It is a rolling 24-hour window; try again later.")
            return
    print(render_plan(plan))

    settings = get_settings()
    with get_connection() as conn:
        plan_id = save_plan(conn, plan, settings.github_base_branch, settings.openai_model)
    print(f"\nSaved as plan #{plan_id} (status: proposed). Approval comes on Day 11.")


if __name__ == "__main__":
    anyio.run(main, int(sys.argv[1]) if len(sys.argv) > 1 else 14098)