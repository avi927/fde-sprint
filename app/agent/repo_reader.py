"""Read-only view of the repository branch, through the hub (cached, compact, line-based)."""

import ast

from app.agent.compact import compact_listing

_DOWNLOAD_NOTE = "successfully downloaded"
MAX_LINES_PER_READ = 150


class RepoReadError(Exception):
    """Raised when a path can't be read."""


def strip_download_note(raw: str) -> str:
    lines = raw.splitlines()
    if lines and lines[0].startswith(_DOWNLOAD_NOTE):
        lines = lines[1:]
    return "\n".join(lines)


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
        self.files: dict[str, str] = {}  # path -> full text (only files actually fetched)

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
        if path not in self.files:
            raw = await self.hub.call("github", "get_file_contents", self._arguments(path))
            self.files[path] = strip_download_note(raw)
        return self.files[path]

    async def outline(self, path: str) -> str:
        text = await self.file_text(path)
        total = len(text.splitlines())
        if path.endswith(".py"):
            return f"# {path} ({total} lines)\n{outline_python(text)}"
        return f"# {path} ({total} lines) - not Python; use read_lines"

    async def read_lines(self, path: str, start: int, end: int) -> str:
        lines = (await self.file_text(path)).splitlines()
        if not lines:
            return f"# {path} is empty"
        start = max(1, int(start))
        end = min(len(lines), int(end), start + MAX_LINES_PER_READ - 1)
        if start > len(lines):
            raise RepoReadError(f"{path} has only {len(lines)} lines")
        body = "\n".join(f"{n:>4}| {lines[n - 1]}" for n in range(start, end + 1))
        return f"# {path} lines {start}-{end} of {len(lines)}\n{body}"