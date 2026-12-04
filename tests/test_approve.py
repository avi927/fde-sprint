"""The approval flow end to end: database (rolled back) + a fake GitHub that runs the real policy."""

from contextlib import contextmanager
from functools import partial

import anyio
import pytest

from app.agent.plan_store import get_plan, save_plan
from app.agent.policy import RepoTarget, check_call
from app.agent.publish import PublishError, approve_and_publish, reject
from app.agent.suite import FixVerdict, SuiteResult, SuiteRunError, compare
from tests.test_plan_store import PLAN, SOURCE

TARGET = RepoTarget("me", "proj", "bug-playground")


class FakeGitHub:
    """Serves the file for the fingerprint check; records writes; can fail on one tool."""

    target = TARGET

    def __init__(self, current_file: str = SOURCE, fail_on: str | None = None) -> None:
        self.current_file = current_file
        self.fail_on = fail_on
        self.writes: list[str] = []

    async def call(self, server, tool, arguments):
        check_call(server, tool, arguments, TARGET, writes_approved=True)
        if tool == "get_file_contents":
            return "successfully downloaded text file (SHA: 1)\n" + self.current_file
        if tool == self.fail_on:
            raise RuntimeError(f"{tool} failed on GitHub")
        self.writes.append(tool)
        self.last_arguments = arguments
        if tool == "create_pull_request":
            return '{"html_url": "https://github.com/me/proj/pull/9"}'
        return "ok"


def same_connection(conn):
    """Every 'new connection' is the test's connection, so the test can roll everything back."""

    @contextmanager
    def connect():
        yield conn

    return connect


def fake_test_run(ok: bool):
    """A fake test run: the fix either fixes test 'a', or fixes it but breaks test 'b'."""
    before = SuiteResult(frozenset({"b"}), frozenset({"a"}))
    after = SuiteResult(frozenset({"a", "b"}), frozenset()) if ok else SuiteResult(frozenset({"a"}), frozenset({"b"}))

    def verify(*_args) -> FixVerdict:
        return compare(before, after)

    return verify


def cannot_test(*_args) -> FixVerdict:
    raise SuiteRunError("git clone failed: network down")


def approve(plan_id, github, db, verify=None):
    return anyio.run(partial(approve_and_publish, plan_id, github, same_connection(db),
                             verify=verify or fake_test_run(ok=True)))


def test_approve_opens_a_draft_pr_and_records_it(db):
    plan_id = save_plan(db, PLAN, "bug-playground", "test-model")
    github = FakeGitHub()
    published = approve(plan_id, github, db)
    assert github.writes == ["create_branch", "push_files", "create_pull_request"]
    assert published.status == "published"
    assert published.branch == f"bugfix/7-plan-{plan_id}"
    assert published.pr_url == "https://github.com/me/proj/pull/9"


def test_changed_file_stops_before_any_write(db):
    plan_id = save_plan(db, PLAN, "bug-playground", "test-model")
    github = FakeGitHub(current_file=SOURCE + "# edited by someone\r\n")
    with pytest.raises(PublishError, match="changed on bug-playground"):
        approve(plan_id, github, db)
    assert github.writes == []
    assert get_plan(db, plan_id).status == "proposed"  # still open: a human can re-plan


def test_a_plan_cannot_be_published_twice(db):
    plan_id = save_plan(db, PLAN, "bug-playground", "test-model")
    approve(plan_id, FakeGitHub(), db)
    second = FakeGitHub()
    with pytest.raises(PublishError, match="already published"):
        approve(plan_id, second, db)
    assert second.writes == []


def test_github_failure_is_recorded(db):
    plan_id = save_plan(db, PLAN, "bug-playground", "test-model")
    github = FakeGitHub(fail_on="push_files")
    with pytest.raises(PublishError, match="leftover branch"):
        approve(plan_id, github, db)
    stored = get_plan(db, plan_id)
    assert stored.status == "failed"
    assert "push_files failed" in stored.publish_error
    assert github.writes == ["create_branch"]


def test_rejected_plan_can_never_be_published(db):
    plan_id = save_plan(db, PLAN, "bug-playground", "test-model")
    reject(plan_id, same_connection(db))
    github = FakeGitHub()
    with pytest.raises(PublishError, match="already rejected"):
        approve(plan_id, github, db)
    assert github.writes == []


def test_unknown_plan(db):
    with pytest.raises(PublishError, match="does not exist"):
        approve(999_999_999, FakeGitHub(), db)


def test_failing_tests_mean_no_pr(db):
    plan_id = save_plan(db, PLAN, "bug-playground", "test-model")
    github = FakeGitHub()
    with pytest.raises(PublishError, match="No PR"):
        approve(plan_id, github, db, verify=fake_test_run(ok=False))
    stored = get_plan(db, plan_id)
    assert github.writes == []
    assert stored.status == "proposed"  # the human decides: reject or re-plan
    assert "newly broken 1" in stored.test_summary


def test_tests_that_cannot_run_mean_no_pr(db):
    plan_id = save_plan(db, PLAN, "bug-playground", "test-model")
    github = FakeGitHub()
    with pytest.raises(PublishError, match="Could not run the tests"):
        approve(plan_id, github, db, verify=cannot_test)
    assert github.writes == []
    assert get_plan(db, plan_id).status == "proposed"


def test_pr_description_shows_the_test_result(db):
    plan_id = save_plan(db, PLAN, "bug-playground", "test-model")
    github = FakeGitHub()
    published = approve(plan_id, github, db)
    assert "fixed 1, newly broken 0" in github.last_arguments["body"]
    assert published.test_summary.endswith("fixed 1, newly broken 0")