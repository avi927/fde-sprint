"""Day 12: run the repo's own tests on a fix, in a temporary copy, before any PR is opened."""

import os
import subprocess
import sys
import tempfile
import uuid
import xml.etree.ElementTree as ET
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from app.agent.plan_store import sha256_text
from app.agent.preflight import scan_repo

TEST_TIMEOUT_SECONDS = 180
CLONE_TIMEOUT_SECONDS = 120
# The only environment variables the test run may see. No API keys, tokens or database URLs:
# the code under test was changed by an AI.
SAFE_ENV_NAMES = ("PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "COMSPEC", "TEMP", "TMP",
                  "HOME", "USERPROFILE", "LANG", "LC_ALL")
# The Docker command-line tool may need these to find Docker Desktop. None of them reach the container.
DOCKER_ENV_NAMES = ("DOCKER_HOST", "DOCKER_CONTEXT", "DOCKER_CONFIG", "APPDATA", "LOCALAPPDATA",
                    "PROGRAMDATA", "HOMEDRIVE", "HOMEPATH")
TEST_IMAGE = "fde-sprint-tests:latest"
REPORT_MARKER = "@@JUNIT-REPORT@@"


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


def _result_or_error(returncode: int, output: str, report: Path) -> SuiteResult:
    """Pytest exit codes 0/1 are normal results; 3, 4, 5 or a missing report mean it couldn't test."""
    if returncode in (3, 4, 5) or not report.exists() or report.stat().st_size == 0:
        tail = output.strip().splitlines()[-3:]
        raise SuiteRunError(f"pytest could not run the tests (exit code {returncode}): {' | '.join(tail)}")
    return parse_junit(report)


def run_pytest(workdir: Path, report: Path, timeout: int = TEST_TIMEOUT_SECONDS) -> SuiteResult:
    """Run the tests as a local process (only for our own unit tests: no isolation from this computer)."""
    command = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", f"--junitxml={report}"]
    try:
        result = subprocess.run(command, cwd=workdir, env=safe_env(), capture_output=True, text=True,
                                timeout=timeout)
    except subprocess.TimeoutExpired:
        return SuiteResult(frozenset(), frozenset(), timed_out=True)
    return _result_or_error(result.returncode, result.stdout + result.stderr, report)


def docker_command(name: str, workdir: Path, image: str = TEST_IMAGE) -> list[str]:
    """A throw-away container: no network, read-only files, limited memory/CPU/processes, no privileges.

    The repository is mounted read-only and nothing on this computer is writable from inside.
    The JUnit report is printed to stdout after a marker line instead of being written to a mount.
    """
    # A tiny Python launcher (no shell or other tools needed in the image): run pytest, then print
    # the marker and the report, and exit with pytest's exit code.
    inner = (
        "import pathlib, subprocess, sys; "
        "code = subprocess.call([sys.executable, '-m', 'pytest', '-q', '-p', 'no:cacheprovider', "
        "'--junitxml=/tmp/report.xml']); "
        "report = pathlib.Path('/tmp/report.xml'); "
        f"print('{REPORT_MARKER}'); print(report.read_text() if report.exists() else ''); "
        "sys.exit(code)"
    )
    return [
        "docker", "run", "--rm", "--name", name,
        "--pull", "never",  # only the image we built ourselves; never download one
        "--network", "none",
        "--read-only", "--tmpfs", "/tmp:rw,size=256m",
        "--memory", "1g", "--cpus", "2", "--pids-limit", "256",
        "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
        "--env", "PYTHONDONTWRITEBYTECODE=1",
        # resolve(): Windows temp paths can contain short names like AVIRAL~1 that Docker can't mount
        "--mount", f"type=bind,source={workdir.resolve()},target=/work,readonly",
        "--workdir", "/work",
        image, "python3", "-c", inner,
    ]


def docker_env() -> dict[str, str]:
    return {**safe_env(), **{name: os.environ[name] for name in DOCKER_ENV_NAMES if name in os.environ}}


def run_pytest_in_docker(workdir: Path, report: Path, timeout: int = TEST_TIMEOUT_SECONDS,
                         image: str = TEST_IMAGE) -> SuiteResult:
    """Run the repo's tests inside an isolated container (the default for real fixes)."""
    name = f"bugfix-tests-{uuid.uuid4().hex[:12]}"
    try:
        result = subprocess.run(docker_command(name, workdir, image), env=docker_env(),
                                capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError as error:
        raise SuiteRunError("Docker is not installed or not on PATH") from error
    except subprocess.TimeoutExpired:
        # Stopping the docker command does NOT stop the container: remove it explicitly.
        subprocess.run(["docker", "rm", "--force", name], env=docker_env(), capture_output=True, timeout=60)
        return SuiteResult(frozenset(), frozenset(), timed_out=True)
    if result.returncode in (125, 126, 127):  # Docker itself failed: daemon down, image missing, ...
        tail = result.stderr.strip().splitlines()[-2:]
        raise SuiteRunError(f"Docker could not start the test container: {' | '.join(tail)}")
    output, marker, junit = result.stdout.rpartition(REPORT_MARKER)
    if marker:
        report.write_text(junit.strip(), encoding="utf-8")
    return _result_or_error(result.returncode, (output or result.stdout) + result.stderr, report)


def docker_image_ready(image: str = TEST_IMAGE) -> bool:
    """True if Docker is running and the test image has been built."""
    try:
        return subprocess.run(["docker", "image", "inspect", image], env=docker_env(),
                              capture_output=True, timeout=30).returncode == 0
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return False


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


Runner = Callable[[Path, Path], SuiteResult]


def verify_fix(repo_url: str, branch: str, file_path: str, base_sha256: str, patched_content: str,
               runner: Runner | None = None) -> FixVerdict:
    """Clone the base branch, run the tests, apply the fix, run them again, compare.

    By default the tests run in the isolated Docker container. Our own unit tests pass
    `runner=run_pytest` so they work without Docker.
    """
    runner = runner or run_pytest_in_docker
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
        before = runner(work, reports / "before.xml")
        target.write_bytes(patched_content.encode("utf-8"))  # bytes: keep line endings exactly
        _refuse_if_suspicious(work, "the repository with the fix applied")
        after = runner(work, reports / "after.xml")
    return compare(before, after)