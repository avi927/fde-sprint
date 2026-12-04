"""Day 11: a developer reviews stored plans. Only 'approve' writes to GitHub (a draft PR).

Usage:
  python -m scripts.review_plan list
  python -m scripts.review_plan show 12
  python -m scripts.review_plan approve 12
  python -m scripts.review_plan reject 12
"""

import argparse

import anyio

from app.agent.hub import McpHub
from app.agent.plan_store import StoredPlan, get_plan, list_plans
from app.agent.publish import PublishError, approve_and_publish, reject
from app.db import get_connection


def describe(plan: StoredPlan) -> str:
    lines = [
        f"Plan #{plan.id} for bug {plan.bug_id}: {plan.status}",
        f"  {plan.file_path} :: {plan.symbol} (confidence: {plan.confidence})",
        f"  {plan.explanation}",
    ]
    if plan.test_summary:
        lines.append(f"  Tests: {plan.test_summary}")
    if plan.pr_url:
        lines.append(f"  PR: {plan.pr_url}")
    if plan.publish_error:
        lines.append(f"  Error: {plan.publish_error}")
    lines += ["", plan.diff.rstrip("\n")]
    return "\n".join(lines)


def load(plan_id: int) -> StoredPlan:
    with get_connection() as conn:
        plan = get_plan(conn, plan_id)
    if plan is None:
        raise SystemExit(f"Plan #{plan_id} does not exist.")
    return plan


def cmd_list(_: argparse.Namespace) -> None:
    with get_connection() as conn:
        rows = list_plans(conn)
    if not rows:
        print("No plans yet. Make one with: python -m scripts.plan_smoke <bug id>")
    for plan_id, bug_id, status, file_path, created_at, pr_url in rows:
        print(f"#{plan_id:<4} bug {bug_id}  {status:<9} {file_path:<24} {created_at:%Y-%m-%d %H:%M}  {pr_url or ''}")


def cmd_show(args: argparse.Namespace) -> None:
    print(describe(load(args.plan_id)))


def cmd_approve(args: argparse.Namespace) -> None:
    plan = load(args.plan_id)
    print(describe(plan))
    answer = input(f"\nType 'approve {plan.id}' to open a DRAFT pull request: ").strip()
    if answer != f"approve {plan.id}":
        print("Not approved. Nothing was changed.")
        return
    print("\nChecking the file on GitHub, then running the repo's tests before and after the fix "
          "(about 20-60 seconds)...")
    
    async def publish() -> StoredPlan:
        async with McpHub(writes_approved=True) as hub:  # the only place writes are switched on
            return await approve_and_publish(plan.id, hub)

    try:
        published = anyio.run(publish)
    except PublishError as error:
        raise SystemExit(f"NOT PUBLISHED: {error}") from None
    print(f"\nDraft PR opened: {published.pr_url or '(link not returned; check GitHub)'}")
    print(f"Branch: {published.branch}. A developer reviews, tests and merges it. The agent never merges.")


def cmd_reject(args: argparse.Namespace) -> None:
    try:
        reject(args.plan_id)
    except PublishError as error:
        raise SystemExit(str(error)) from None
    print(f"Plan #{args.plan_id} rejected. Nothing was written to GitHub.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Review bug-fix plans")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list", help="newest plans").set_defaults(run=cmd_list)
    for name, run in (("show", cmd_show), ("approve", cmd_approve), ("reject", cmd_reject)):
        command = commands.add_parser(name)
        command.add_argument("plan_id", type=int)
        command.set_defaults(run=run)
    args = parser.parse_args()
    args.run(args)


if __name__ == "__main__":
    main()