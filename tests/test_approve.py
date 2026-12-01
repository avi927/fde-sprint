"""The approval flow end to end: database (rolled back) + a fake GitHub that runs the real policy."""

from contextlib import contextmanager

import anyio
import pytest

from app.agent.plan_store import get_plan, save_plan
from app.agent.policy import RepoTarget, check_call
from app.agent.publish import PublishError, approve_and_publish, reject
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
        if tool == "create_pull_request":
            return '{"html_url": "https://github.com/me/proj/pull/9"}'
        return "ok"


def same_connection(conn):
    """Every 'new connection' is the test's connection, so the test can roll everything back."""

    @contextmanager
    def connect():
        yield conn

    return connect


def test_approve_opens_a_draft_pr_and_records_it(db):
    plan_id = save_plan(db, PLAN, "bug-playground", "test-model")
    github = FakeGitHub()
    published = anyio.run(approve_and_publish, plan_id, github, same_connection(db))
    assert github.writes == ["create_branch", "push_files", "create_pull_request"]
    assert published.status == "published"
    assert published.branch == f"bugfix/7-plan-{plan_id}"
    assert published.pr_url == "https://github.com/me/proj/pull/9"


def test_changed_file_stops_before_any_write(db):
    plan_id = save_plan(db, PLAN, "bug-playground", "test-model")
    github = FakeGitHub(current_file=SOURCE + "# edited by someone\r\n")
    with pytest.raises(PublishError, match="changed on bug-playground"):
        anyio.run(approve_and_publish, plan_id, github, same_connection(db))
    assert github.writes == []
    assert get_plan(db, plan_id).status == "proposed"  # still open: a human can re-plan


def test_a_plan_cannot_be_published_twice(db):
    plan_id = save_plan(db, PLAN, "bug-playground", "test-model")
    anyio.run(approve_and_publish, plan_id, FakeGitHub(), same_connection(db))
    second = FakeGitHub()
    with pytest.raises(PublishError, match="already published"):
        anyio.run(approve_and_publish, plan_id, second, same_connection(db))
    assert second.writes == []


def test_github_failure_is_recorded(db):
    plan_id = save_plan(db, PLAN, "bug-playground", "test-model")
    github = FakeGitHub(fail_on="push_files")
    with pytest.raises(PublishError, match="leftover branch"):
        anyio.run(approve_and_publish, plan_id, github, same_connection(db))
    stored = get_plan(db, plan_id)
    assert stored.status == "failed"
    assert "push_files failed" in stored.publish_error
    assert github.writes == ["create_branch"]


def test_rejected_plan_can_never_be_published(db):
    plan_id = save_plan(db, PLAN, "bug-playground", "test-model")
    reject(plan_id, same_connection(db))
    github = FakeGitHub()
    with pytest.raises(PublishError, match="already rejected"):
        anyio.run(approve_and_publish, plan_id, github, same_connection(db))
    assert github.writes == []


def test_unknown_plan(db):
    with pytest.raises(PublishError, match="does not exist"):
        anyio.run(approve_and_publish, 999_999_999, FakeGitHub(), same_connection(db))