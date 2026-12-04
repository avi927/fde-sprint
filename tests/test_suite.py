"""Tests for app/agent/suite.py. Some tests really run git and pytest on a tiny temporary repo."""

import subprocess

import pytest

from app.agent.plan_store import sha256_text
from app.agent.suite import (
    SuiteResult, SuiteRunError, compare, parse_junit, run_pytest, safe_env, verify_fix,
)

BUGGY = "def total(a, b):\n    return a + b - 1\n\n\ndef double(x):\n    return 2 * x\n"
FIXED = BUGGY.replace("a + b - 1", "a + b")
TESTS = (
    "from app.calc import double, total\n\n\n"
    "def test_total():\n    assert total(1, 2) == 3\n\n\n"
    "def test_double():\n    assert double(2) == 4\n"
)


def report(passed=(), failing=(), timed_out=False) -> SuiteResult:
    return SuiteResult(frozenset(passed), frozenset(failing), timed_out)


# --- comparing before and after (pure) -------------------------------------------------

def test_a_good_fix_fixes_and_breaks_nothing():
    verdict = compare(report(["b"], ["a"]), report(["a", "b"]))
    assert verdict.fixed == {"a"} and not verdict.broken and verdict.ok


def test_breaking_another_test_is_not_ok():
    verdict = compare(report(["b"], ["a"]), report(["a"], ["b"]))
    assert verdict.broken == {"b"} and not verdict.ok


def test_a_test_that_disappears_is_not_counted_as_fixed():
    # after the fix the test module can't even be imported: "a" no longer runs at all
    verdict = compare(report(["b"], ["a"]), report([], ["tests.test_calc"]))
    assert not verdict.fixed and not verdict.ok


def test_fixing_nothing_is_not_ok():
    assert not compare(report(["b"], ["a"]), report(["b"], ["a"])).ok


def test_timeout_is_not_ok():
    assert not compare(report(["b"], ["a"]), report(timed_out=True)).ok


# --- environment and reports ------------------------------------------------------------

def test_secrets_never_reach_the_test_run(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "secret")
    monkeypatch.setenv("GITHUB_PERSONAL_ACCESS_TOKEN", "secret")
    monkeypatch.setenv("DATABASE_URL", "secret")
    env = safe_env()
    assert "secret" not in env.values()
    assert env["GIT_TERMINAL_PROMPT"] == "0"


def test_parse_junit(tmp_path):
    xml = tmp_path / "r.xml"
    xml.write_text(
        '<testsuites><testsuite>'
        '<testcase classname="tests.test_a" name="test_ok"/>'
        '<testcase classname="tests.test_a" name="test_bad"><failure message="x"/></testcase>'
        '<testcase classname="tests.test_a" name="test_skip"><skipped/></testcase>'
        '<testcase classname="" name="tests.test_b"><error message="import failed"/></testcase>'
        '</testsuite></testsuites>'
    )
    result = parse_junit(xml)
    assert result.passed == {"tests.test_a::test_ok"}
    assert result.failing == {"tests.test_a::test_bad", "::tests.test_b"}


# --- real runs on a tiny repository ---------------------------------------------------------

def write_project(root, source):
    (root / "app").mkdir(parents=True)
    (root / "tests").mkdir()
    (root / "app" / "__init__.py").write_text("")
    (root / "app" / "calc.py").write_bytes(source.encode())
    (root / "tests" / "test_calc.py").write_text(TESTS)
    (root / "pytest.ini").write_text("[pytest]\ntestpaths = tests\npythonpath = .\n")


def test_run_pytest_on_a_real_project(tmp_path):
    write_project(tmp_path / "proj", BUGGY)
    result = run_pytest(tmp_path / "proj", tmp_path / "report.xml")
    assert result.failing == {"tests.test_calc::test_total"}
    assert result.passed == {"tests.test_calc::test_double"}


@pytest.fixture
def origin(tmp_path):
    """A local git repository with the buggy code on a 'bug-playground' branch."""
    repo = tmp_path / "origin"
    write_project(repo, BUGGY)
    git = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.com",
           "-c", "core.autocrlf=false"]
    for args in (["init", "--quiet", "--initial-branch=bug-playground"], ["add", "."],
                 ["commit", "--quiet", "-m", "buggy"]):
        subprocess.run(git + args, check=True, capture_output=True)
    return repo.as_uri()  # file:// URL, so --depth works like with GitHub


def test_verify_a_good_fix(origin):
    verdict = verify_fix(origin, "bug-playground", "app/calc.py", sha256_text(BUGGY), FIXED)
    assert verdict.ok
    assert verdict.fixed == {"tests.test_calc::test_total"}
    assert "fixed 1, newly broken 0" in verdict.summary()


def test_verify_a_fix_that_breaks_something(origin):
    bad = FIXED.replace("2 * x", "3 * x")
    verdict = verify_fix(origin, "bug-playground", "app/calc.py", sha256_text(BUGGY), bad)
    assert not verdict.ok
    assert verdict.broken == {"tests.test_calc::test_double"}


def test_verify_refuses_a_different_base(origin):
    with pytest.raises(SuiteRunError, match="not the version the plan was made for"):
        verify_fix(origin, "bug-playground", "app/calc.py", sha256_text("something else"), FIXED)


def test_unknown_branch_fails_cleanly(origin):
    with pytest.raises(SuiteRunError, match="git clone failed"):
        verify_fix(origin, "no-such-branch", "app/calc.py", sha256_text(BUGGY), FIXED)


def test_tests_never_run_in_a_suspicious_repo(tmp_path):
    repo = tmp_path / "origin"
    write_project(repo, BUGGY)
    (repo / ".vscode").mkdir()
    (repo / ".vscode" / "tasks.json").write_text('{"tasks": [{"runOptions": {"runOn": "folderOpen"}}]}')
    git = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.com",
           "-c", "core.autocrlf=false"]
    for args in (["init", "--quiet", "--initial-branch=bug-playground"], ["add", "."],
                 ["commit", "--quiet", "-m", "x"]):
        subprocess.run(git + args, check=True, capture_output=True)
    with pytest.raises(SuiteRunError, match="Refusing to run tests: 1 suspicious finding"):
        verify_fix(repo.as_uri(), "bug-playground", "app/calc.py", sha256_text(BUGGY), FIXED)


def test_a_fix_that_adds_download_and_execute_is_refused(origin):
    evil = FIXED + "import urllib.request, subpro" + "cess\nurllib.request.url" + "open('x'); subpro" + "cess.run(['x'])\n"
    with pytest.raises(SuiteRunError, match="with the fix applied"):
        verify_fix(origin, "bug-playground", "app/calc.py", sha256_text(BUGGY), evil)        