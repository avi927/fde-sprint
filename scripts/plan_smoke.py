"""Day 10: plan a fix for one real bug and print the plan + diff. Read-only.

Usage: python -m scripts.plan_smoke 14098
"""

import sys

import anyio

from app.agent.analyze import AnalysisFailedError
from app.agent.hub import McpHub
from app.agent.locate import LocateFailedError
from app.agent.pipeline import plan_fix, render_plan
from app.agent.propose import ProposeFailedError

AGENT_FAILURES = (AnalysisFailedError, LocateFailedError, ProposeFailedError)


async def main(bug_id: int) -> None:
    async with McpHub() as hub:
        try:
            plan = await plan_fix(bug_id, hub)
        except AGENT_FAILURES as error:
            print(f"AGENT FAILED ({type(error).__name__}): {error}")
            return
    print(render_plan(plan))
    
if __name__ == "__main__":
    anyio.run(main, int(sys.argv[1]) if len(sys.argv) > 1 else 14098)