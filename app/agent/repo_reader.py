"""Read-only view of the repository branch, through the hub (cached, compact, line-based)."""

import ast
import json

from app.agent.compact import compact_listing

_DOWNLOAD_NOTE = "successfully downloaded"
MAX_LINES_PER_READ = 100
MAX_SEARCH_HITS = 15


class RepoReadError(Exception):
    """Raised when a path can't be read."""


def strip_download_note(raw: str) -> str:
    """Remove the server's first line ('successfully downloaded ...'); keep the file text EXACTLY."""
    if raw.startswith(_DOWNLOAD_NOTE):
        return raw.partition("\n")[2]
    return raw

def outline_python(source: str) -> str:
    """Module constants, classes and functions with line ranges, e.g. '  137-148  def reciprocal_rank_fusion'."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return "(not valid Python; use read_lines instead)"
    rows = []
    for node in tree.body:  # module-level constants, e.g. regexes
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                if isinstance(target, ast.Name):
                    rows.append((node.lineno, f"{node.lineno:>5}-{node.end_lineno:<5} var {target.id}"))
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            kind = "class" if isinstance(node, ast.ClassDef) else "def"
            rows.append((node.lineno, f"{node.lineno:>5}-{node.end_lineno:<5} {kind} {node.name}"))
    return "\n".join(row for _, row in sorted(rows)) or "(no functions or classes)"


class RepoReader:
    """Fetches each file once from the hub, then serves outlines and line ranges from memory."""

    def __init__(self, hub, branch: str) -> None:
        self.hub = hub
        self.branch = branch
        self._cache: dict[str, str] = {}  # path -> full text (everything fetched, e.g. by search)
        self.files: dict[str, str] = {}  # only files the agent opened with outline/read_lines

    def _arguments(self, path: str) -> dict:
        return {
            "owner": self.hub.target.owner,
            "repo": self.hub.target.repo,
            "path": path,
            "ref": f"refs/heads/{self.branch}",
        }

    async def list_folder(self, path: str) -> str:
        path = path.strip().lstrip("/")
        if not path.endswith("/"):
            path += "/"
        raw = await self.hub.call("github", "get_file_contents", self._arguments(path))
        return compact_listing(raw)

    async def file_text(self, path: str) -> str:
        path = path.strip().lstrip("/")
        if path not in self._cache:
            raw = await self.hub.call("github", "get_file_contents", self._arguments(path))
            self._cache[path] = strip_download_note(raw)
        return self._cache[path]

    async def _open(self, path: str) -> str:
        """Fetch (or reuse) a file and record that the agent opened it."""
        path = path.strip().lstrip("/")
        text = await self.file_text(path)
        self.files[path] = text
        return text

    async def search(self, text: str, folder: str = "app/") -> str:
        """Case-insensitive text search over the Python files of a folder: 'path:line: code'."""
        needle = text.strip().lower()
        if not needle:
            return "ERROR: empty search text"
        raw = await self.hub.call("github", "get_file_contents", self._arguments(folder))
        paths = [
            e["path"] for e in json.loads(raw)
            if e.get("type") == "file" and e["path"].endswith(".py") and e.get("size", 1) > 0  # empty: nothing to find
        ]
        hits: list[str] = []
        unreadable: list[str] = []
        for path in sorted(paths):
            try:
                source = await self.file_text(path)
            except Exception:  # noqa: BLE001 - one unreadable file must not break the whole search
                unreadable.append(path)
                continue
            for number, line in enumerate(source.splitlines(), start=1):
                if needle in line.lower():
                    hits.append(f"{path}:{number}: {line.strip()[:160]}")
        note = f"\n(could not read: {', '.join(unreadable)})" if unreadable else ""
        if not hits:
            return f"No matches for {text!r} in {folder}{note}"
        more = f"\n... {len(hits) - MAX_SEARCH_HITS} more matches" if len(hits) > MAX_SEARCH_HITS else ""
        return "\n".join(hits[:MAX_SEARCH_HITS]) + more + note

    async def outline(self, path: str) -> str:
        text = await self._open(path)
        total = len(text.splitlines())
        if path.endswith(".py"):
            return f"# {path} ({total} lines)\n{outline_python(text)}"
        return f"# {path} ({total} lines) - not Python; use read_lines"

    async def read_lines(self, path: str, start: int, end: int) -> str:
        lines = (await self._open(path)).splitlines()
        if not lines:
            return f"# {path} is empty"
        start = max(1, int(start))
        end = min(len(lines), int(end), start + MAX_LINES_PER_READ - 1)
        if start > len(lines):
            raise RepoReadError(f"{path} has only {len(lines)} lines")
        body = "\n".join(f"{n:>4}| {lines[n - 1]}" for n in range(start, end + 1))
        return f"# {path} lines {start}-{end} of {len(lines)}\n{body}"