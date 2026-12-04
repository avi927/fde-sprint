"""Day 12: run the repo's tests on a stored plan's fix. 0 Groq tokens; nothing is written to GitHub.

Usage: python -m scripts.suite_smoke 18
"""

import sys
import time

from app.agent.plan_store import get_plan
from app.agent.suite import SuiteRunError, verify_fix
from app.config import get_settings
from app.db import get_connection


def main(plan_id: int) -> None:
    settings = get_settings()
    with get_connection() as conn:
        plan = get_plan(conn, plan_id)
    if plan is None:
        raise SystemExit(f"Plan #{plan_id} does not exist.")

    repo_url = f"https://github.com/{settings.github_owner}/{settings.github_repo}.git"
    print(f"Testing plan #{plan.id} ({plan.file_path}) against {plan.base_branch} ...")
    started = time.monotonic()
    try:
        verdict = verify_fix(repo_url, plan.base_branch, plan.file_path, plan.base_sha256, plan.patched_content)
    except SuiteRunError as error:
        raise SystemExit(f"COULD NOT TEST: {error}") from None

    print(verdict.summary())
    for test in sorted(verdict.fixed):
        print(f"  fixed:  {test}")
    for test in sorted(verdict.broken):
        print(f"  BROKEN: {test}")
    print(f"VERDICT: {'OK - safe to open a PR' if verdict.ok else 'NOT OK - no PR'} "
          f"({time.monotonic() - started:.0f}s)")


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 18)