"""Step 3 of the agent: turn the model's proposed edits into a checked unified diff (in memory only)."""

import ast
import difflib
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.agent.policy import PolicyViolation, _check_path

MAX_CHANGED_LINES = 20  # a bug fix should be small; bigger changes need a human


class Edit(BaseModel):
    """Replace one exact piece of text in the file."""

    model_config = ConfigDict(extra="forbid")

    old: str = Field(min_length=1)  # copied exactly from the file, without line numbers
    new: str


class FixProposal(BaseModel):
    """What the model wants to change, and why."""

    model_config = ConfigDict(extra="forbid")

    file: str = Field(min_length=1)
    edits: list[Edit] = Field(min_length=1, max_length=3)
    explanation: str = Field(min_length=1, max_length=600)
    confidence: Literal["low", "medium", "high"]


class PatchError(Exception):
    """The proposal can't be applied safely. `problems` is feedback the model can act on."""

    def __init__(self, problems: list[str]) -> None:
        super().__init__("; ".join(problems))
        self.problems = problems


@dataclass(frozen=True)
class Patch:
    file: str
    before: str
    after: str
    diff: str
    changed_lines: int


def apply_edits(source: str, edits: list[Edit]) -> str:
    """Apply each edit to text that must appear exactly once."""
    for number, edit in enumerate(edits, start=1):
        if edit.old == edit.new:
            raise PatchError([f"Edit {number} changes nothing (old and new are the same)."])
        count = source.count(edit.old)
        if count == 0:
            raise PatchError([f"Edit {number}: the old text was not found. Copy it exactly from the file, "
                              "without line numbers."])
        if count > 1:
            raise PatchError([f"Edit {number}: the old text appears {count} times. Include more "
                              "surrounding lines so it is unique."])
        source = source.replace(edit.old, edit.new, 1)
    return source


def make_diff(path: str, before: str, after: str) -> str:
    """Standard unified diff, the same format git and GitHub show."""
    lines = difflib.unified_diff(
        before.splitlines(keepends=True), after.splitlines(keepends=True),
        fromfile=f"a/{path}", tofile=f"b/{path}",
    )
    return "".join(lines)


def changed_line_count(diff: str) -> int:
    """Added + removed lines, not counting the ---/+++ file headers."""
    return sum(
        1 for line in diff.splitlines()
        if line[:1] in "+-" and not line.startswith(("+++", "---"))
    )


def validate_patch(path: str, after: str, diff: str) -> list[str]:
    """Checks done in code, not by the model. Empty list = OK."""
    problems: list[str] = []
    try:
        _check_path(path)  # same rule as the write policy: app/ only, never tests/
    except PolicyViolation as error:
        problems.append(str(error))
    if not path.endswith(".py"):
        problems.append(f"Only Python files can be fixed, not {path}.")
    if not diff:
        problems.append("The edits do not change the file.")
    try:
        ast.parse(after)
    except SyntaxError as error:
        problems.append(f"The changed file is not valid Python (line {error.lineno}: {error.msg}).")
    changed = changed_line_count(diff)
    if changed > MAX_CHANGED_LINES:
        problems.append(f"The change touches {changed} lines; the limit is {MAX_CHANGED_LINES}. "
                        "Make the smallest change that fixes the bug.")
    return problems


def line_ending(source: str) -> str:
    """'\r\n' if every line ends with CRLF (Windows), '\n' otherwise. Mixed files are refused."""
    crlf = source.count("\r\n")
    if crlf == 0:
        return "\n"
    if crlf == source.count("\n"):
        return "\r\n"
    raise PatchError(["The file mixes Windows and Unix line endings; it must be fixed by hand."])


def build_patch(proposal: FixProposal, source: str) -> Patch:
    """Apply the proposal to the current file text and validate the result.

    Matching and the diff use Unix line endings (that is what the model sees and writes);
    the patched file keeps the original line endings, so the PR changes only real code.
    """
    path = proposal.file.strip().lstrip("/")
    newline = line_ending(source)
    before = source.replace("\r\n", "\n")
    edits = [Edit(old=e.old.replace("\r\n", "\n"), new=e.new.replace("\r\n", "\n")) for e in proposal.edits]
    after = apply_edits(before, edits)
    diff = make_diff(path, before, after)
    problems = validate_patch(path, after, diff)
    if problems:
        raise PatchError(problems)
    return Patch(path, source, after.replace("\n", newline), diff, changed_line_count(diff))