"""Unit tests for app/agent/publish.py. The fake hub runs the REAL policy check on every call."""

from dataclasses import replace
from datetime import datetime, timezone

import anyio
import pytest
from app.agent.suite import SuiteResult, compare
from app.agent.plan_store import StoredPlan, sha256_text
from app.agent.policy import RepoTarget, check_call
from app.agent.publish import (
    branch_name, check_ready, open_draft_pr, pr_body, pr_title, pr_url_from,
)

ORIGINAL = "def buggy(a, b):\r\n    return a + b - 1\r\n"
PLAN = StoredPlan(
    id=12, bug_id=14098, status="proposed", base_branch="bug-playground",
    file_path="app/calc.py", symbol="buggy", base_sha256=sha256_text(ORIGINAL),
    diff="--- a/app/calc.py\n+++ b/app/calc.py\n@@ -1,2 +1,2 @@\n def buggy(a, b):\n-    return a + b - 1\n+    return a + b\n",
    patched_content="def buggy(a, b):\r\n    return a + b\r\n",
    explanation="The - 1 is wrong. @someone please look.", confidence="high",
    created_at=datetime.now(timezone.utc), decided_at=None,
)
TARGET = RepoTarget("me", "proj", "bug-playground")


class PolicyCheckedHub:
    """Records calls and applies the real policy, as if writes were approved."""

    target = TARGET

    def __init__(self, pr_answer: str = '{"html_url": "https://github.com/me/proj/pull/5"}') -> None:
        self.calls: list[tuple[str, dict]] = []
        self.pr_answer = pr_answer

    async def call(self, server, tool, arguments):
        check_call(server, tool, arguments, TARGET, writes_approved=True)  # raises if not allowed
        self.calls.append((tool, arguments))
        return self.pr_answer if tool == "create_pull_request" else "ok"


def test_ready_when_proposed_and_file_unchanged():
    assert check_ready(PLAN, ORIGINAL) == []


def test_not_ready_when_the_file_changed():
    problems = check_ready(PLAN, ORIGINAL + "# someone edited this\r\n")
    assert any("changed on bug-playground" in problem for problem in problems)


def test_not_ready_when_already_decided():
    assert any("already rejected" in p for p in check_ready(replace(PLAN, status="rejected"), ORIGINAL))


def test_names_follow_the_rules():
    assert branch_name(PLAN) == "bugfix/14098-plan-12"
    assert pr_title(PLAN) == "[Draft] Bug 14098: fix buggy in app/calc.py"


def test_body_has_diff_and_no_live_mentions():
    body = pr_body(PLAN)
    assert "```diff\n--- a/app/calc.py" in body
    assert "@someone" not in body  # the model's text can't ping people
    assert "plan #12" in body and "never merges" in body


def test_backticks_in_the_diff_cannot_break_the_code_block():
    body = pr_body(replace(PLAN, diff='+    x = "```"\n'))
    assert "````diff" in body


def test_three_writes_in_order_and_all_pass_the_policy():
    hub = PolicyCheckedHub()
    branch, url = anyio.run(open_draft_pr, hub, PLAN)
    assert [tool for tool, _ in hub.calls] == ["create_branch", "push_files", "create_pull_request"]
    assert branch == "bugfix/14098-plan-12"
    assert url == "https://github.com/me/proj/pull/5"
    pushed = hub.calls[1][1]["files"][0]
    assert pushed == {"path": "app/calc.py", "content": PLAN.patched_content}  # exactly the stored file
    assert hub.calls[2][1]["draft"] is True


def test_a_plan_for_tests_is_blocked_by_the_policy():
    hub = PolicyCheckedHub()
    with pytest.raises(Exception, match="may not change"):
        anyio.run(open_draft_pr, hub, replace(PLAN, file_path="tests/test_calc.py"))
    assert [tool for tool, _ in hub.calls] == ["create_branch"]  # stopped before pushing


@pytest.mark.parametrize("raw, expected", [
    ('{"html_url": "https://github.com/me/proj/pull/5"}', "https://github.com/me/proj/pull/5"),
    ('{"id": "1", "url": "https://github.com/me/proj/pull/6"}', "https://github.com/me/proj/pull/6"),
    ("Created https://github.com/me/proj/pull/7 as draft", "https://github.com/me/proj/pull/7"),
    ('{"id": "1"}', None),
])
def test_pr_url_from_different_answers(raw, expected):
    assert pr_url_from(raw) == expected


def test_body_without_a_test_run_has_no_tests_section():
    assert "### Tests" not in pr_body(PLAN)


def test_body_lists_fixed_tests():
    verdict = compare(SuiteResult(frozenset(), frozenset({"tests.test_x::test_a"})),
                      SuiteResult(frozenset({"tests.test_x::test_a"}), frozenset()))
    body = pr_body(PLAN, verdict)
    assert "### Tests" in body and "- fixed: `tests.test_x::test_a`" in body    