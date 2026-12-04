"""Day 12: run the repo's own tests on a fix, in a temporary copy, before any PR is opened."""

import os
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from app.agent.preflight import scan_repo
from app.agent.plan_store import sha256_text

TEST_TIMEOUT_SECONDS = 180
CLONE_TIMEOUT_SECONDS = 120
# The only environment variables the test run may see. No API keys, tokens or database URLs:
# the code under test was changed by an AI.
SAFE_ENV_NAMES = ("PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "COMSPEC", "TEMP", "TMP",
                  "HOME", "USERPROFILE", "LANG", "LC_ALL")


class SuiteRunError(Exception):
    """The tests could not be run (clone failed, pytest didn't start, wrong base...)."""


@dataclass(frozen=True)
class SuiteResult:
    passed: frozenset[str]
    failing: frozenset[str]  # failed or errored, including modules that could not even be imported
    timed_out: bool = False


@dataclass(frozen=True)
class FixVerdict:
    before: SuiteResult
    after: SuiteResult
    fixed: frozenset[str]   # failing before, passing after
    broken: frozenset[str]  # failing after, but not failing before

    @property
    def ok(self) -> bool:
        """The fix helps (at least one test fixed) and hurts nothing."""
        return bool(self.fixed) and not self.broken and not self.after.timed_out

    def summary(self) -> str:
        if self.after.timed_out:
            return f"tests timed out after the fix (limit {TEST_TIMEOUT_SECONDS}s)"
        return (f"tests: {len(self.before.failing)} failing before, {len(self.after.failing)} after; "
                f"fixed {len(self.fixed)}, newly broken {len(self.broken)}")

def github_clone_url(owner: str, repo: str) -> str:
    """Public HTTPS URL. No token in the URL: it would show up in process lists and error messages."""
    return f"https://github.com/{owner}/{repo}.git"


def safe_env() -> dict[str, str]:
    env = {name: os.environ[name] for name in SAFE_ENV_NAMES if name in os.environ}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["GIT_TERMINAL_PROMPT"] = "0"  # never wait for a password prompt
    return env


def parse_junit(path: Path) -> SuiteResult:
    """pytest's JUnit XML report -> which tests passed and which failed."""
    passed: set[str] = set()
    failing: set[str] = set()
    for case in ET.parse(path).getroot().iter("testcase"):
        test_id = f"{case.get('classname', '')}::{case.get('name', '')}"
        outcomes = {child.tag for child in case}
        if outcomes & {"failure", "error"}:
            failing.add(test_id)
        elif "skipped" not in outcomes:
            passed.add(test_id)
    return SuiteResult(frozenset(passed), frozenset(failing))


def run_pytest(workdir: Path, report: Path, timeout: int = TEST_TIMEOUT_SECONDS) -> SuiteResult:
    """Run the repo's tests in a separate process with a time limit and a secret-free environment."""
    command = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", f"--junitxml={report}"]
    try:
        result = subprocess.run(command, cwd=workdir, env=safe_env(), capture_output=True, text=True,
                                timeout=timeout)
    except subprocess.TimeoutExpired:
        return SuiteResult(frozenset(), frozenset(), timed_out=True)
    if result.returncode in (3, 4, 5) or not report.exists():  # internal error, usage error, no tests
        tail = (result.stdout + result.stderr).strip().splitlines()[-3:]
        raise SuiteRunError(f"pytest could not run the tests (exit code {result.returncode}): {' | '.join(tail)}")
    return parse_junit(report)


def clone_branch(repo_url: str, branch: str, dest: Path) -> None:
    """Shallow copy of one branch, byte-exact (no line-ending conversion)."""
    command = ["git", "-c", "core.autocrlf=false", "clone", "--quiet", "--depth", "1",
               "--branch", branch, repo_url, str(dest)]
    try:
        result = subprocess.run(command, env=safe_env(), capture_output=True, text=True,
                                timeout=CLONE_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired as error:
        raise SuiteRunError(f"git clone took longer than {CLONE_TIMEOUT_SECONDS}s") from error
    if result.returncode != 0:
        raise SuiteRunError(f"git clone failed: {result.stderr.strip()[-300:]}")

def _refuse_if_suspicious(work: Path, what: str) -> None:
    """Never run tests in a repo that contains code which runs on its own or downloads programs."""
    findings = scan_repo(work)
    if findings:
        listed = "; ".join(str(finding) for finding in findings[:5])
        raise SuiteRunError(f"Refusing to run tests: {len(findings)} suspicious finding(s) in {what}: {listed}")

def compare(before: SuiteResult, after: SuiteResult) -> FixVerdict:
    return FixVerdict(
        before=before,
        after=after,
        fixed=before.failing & after.passed,   # must really pass now, not just disappear
        broken=after.failing - before.failing,
    )


def verify_fix(repo_url: str, branch: str, file_path: str, base_sha256: str, patched_content: str) -> FixVerdict:
    """Clone the base branch, run the tests, apply the fix, run them again, compare."""
    with tempfile.TemporaryDirectory(prefix="bugfix-", ignore_cleanup_errors=True) as tmp:
        work, reports = Path(tmp) / "repo", Path(tmp) / "reports"
        reports.mkdir()
        clone_branch(repo_url, branch, work)

        target = (work / file_path).resolve()
        if not target.is_relative_to(work.resolve()) or not target.is_file():
            raise SuiteRunError(f"{file_path} is not a file in the repository")
        if sha256_text(target.read_bytes().decode("utf-8")) != base_sha256:
            raise SuiteRunError(f"{file_path} on {branch} is not the version the plan was made for")

        _refuse_if_suspicious(work, "the repository")
        before = run_pytest(work, reports / "before.xml")
        target.write_bytes(patched_content.encode("utf-8"))  # bytes: keep line endings exactly
        _refuse_if_suspicious(work, "the repository with the fix applied")
        after = run_pytest(work, reports / "after.xml")
    return compare(before, after)