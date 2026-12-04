"""Day 13: before running anything in a cloned repo, look for code that runs on its own.

We found exactly these things in our own repo: a VS Code task that ran on folder open,
an obfuscated JavaScript file, and Python code that downloaded and executed a program.
If any rule matches, the agent refuses to run the tests and a human has to look.
"""

import json
import re
from dataclasses import dataclass
from pathlib import Path

MAX_FILE_BYTES = 1_000_000
MAX_LINE_CHARS = 1_000  # real source code is never this wide; minified/obfuscated code is
CODE_SUFFIXES = {".py", ".js", ".cjs", ".mjs", ".ts", ".sh", ".cmd", ".bat", ".ps1", ""}
VSCODE_ALLOWED = {"settings.json", "extensions.json", "launch.json"}
AUTO_LOADED_PYTHON = {"sitecustomize.py", "usercustomize.py"}

# Each pattern has one letter in [brackets]: it still matches the real word, but this file's own
# source no longer contains the word, so the scanner doesn't flag itself.
_FETCH = re.compile(r"url[o]pen|urll[i]b\.request|request[s]\.(get|post)|htt[p]x\.|socke[t]\.|htt[p]\.client")
_EXECUTE = re.compile(r"subproces[s]|os\.syste[m]|os\.pope[n]|\bexe[c]\(|\beva[l]\(|__impor[t]__\(")
_BLOCKCHAIN = re.compile(r"eth_getTransactio[n]|eth_cal[l]|eth_getBloc[k]|ethplore[r]|publicnod[e]|infur[a]\.io", re.I)


@dataclass(frozen=True)
class Finding:
    path: str
    rule: str
    detail: str

    def __str__(self) -> str:
        return f"{self.path}: {self.rule} ({self.detail})"


def _read_text(path: Path) -> str | None:
    """Text of a small file, or None for big/binary files."""
    try:
        if path.stat().st_size > MAX_FILE_BYTES:
            return None
        return path.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def _check_vscode(root: Path) -> list[Finding]:
    findings: list[Finding] = []
    folder = root / ".vscode"
    if not folder.is_dir():
        return findings
    for path in sorted(folder.rglob("*")):
        if path.is_dir():
            continue
        relative = path.relative_to(root).as_posix()
        text = _read_text(path) or ""
        if path.name == "tasks.json" and "folderopen" in text.lower():
            findings.append(Finding(relative, "auto-run task", "a task runs when the folder is opened"))
        elif path.name == "settings.json" and re.search(r'"task\.allowAutomaticTasks"\s*:\s*(true|"on")', text):
            findings.append(Finding(relative, "auto-run allowed", "settings allow tasks to run automatically"))
        elif path.name not in VSCODE_ALLOWED | {"tasks.json"}:
            findings.append(Finding(relative, "unexpected file", "editor folder should only hold settings"))
    return findings


def _check_file(root: Path, path: Path) -> list[Finding]:
    relative = path.relative_to(root).as_posix()
    if path.name in AUTO_LOADED_PYTHON or path.suffix == ".pth":
        return [Finding(relative, "auto-loaded by Python", "runs on every Python start")]
    if path.suffix.lower() not in CODE_SUFFIXES:
        return []
    text = _read_text(path)
    if text is None:
        return []
    findings: list[Finding] = []
    longest = max((len(line) for line in text.splitlines()), default=0)
    if longest > MAX_LINE_CHARS:
        findings.append(Finding(relative, "obfuscated or minified code", f"a line of {longest} characters"))
    if path.suffix == ".py" and _FETCH.search(text) and _EXECUTE.search(text):
        findings.append(Finding(relative, "download and execute", "fetches from the network and runs code"))
    if _BLOCKCHAIN.search(text):
        findings.append(Finding(relative, "blockchain loader", "talks to a blockchain node"))
    return findings


def scan_repo(root: Path) -> list[Finding]:
    """All findings for a checked-out repository (the .git folder is skipped)."""
    findings = _check_vscode(root)
    for path in sorted(root.rglob("*")):
        parts = path.relative_to(root).parts
        if path.is_dir() or parts[0] in (".git", ".vscode"):
            continue
        findings.extend(_check_file(root, path))
    return findings