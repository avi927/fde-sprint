"""Shrink MCP tool results before the LLM sees them (Groq free tier: 8,000 tokens/minute)."""

import json

MAX_FILE_CHARS = 10_000  # about 2,500 tokens
_DOWNLOAD_NOTE = "successfully downloaded"


def estimate_tokens(text: str) -> int:
    """Rough token count: about 4 characters per token for English and code."""
    return len(text) // 4 + 1


def compact_listing(raw: str) -> str:
    """GitHub folder listing (JSON with URLs, SHAs...) -> one short line per entry."""
    try:
        entries = json.loads(raw)
    except json.JSONDecodeError:
        return raw[:MAX_FILE_CHARS]
    if not isinstance(entries, list):
        return raw[:MAX_FILE_CHARS]

    lines = []
    for entry in sorted(entries, key=lambda e: (e.get("type") != "dir", e.get("path", ""))):
        if entry.get("type") == "dir":
            lines.append(f"dir   {entry.get('path')}/")
        else:
            lines.append(f"file  {entry.get('path')}  ({entry.get('size', '?')} bytes)")
    return "\n".join(lines)


def compact_file(raw: str, path: str, max_chars: int = MAX_FILE_CHARS) -> str:
    """File text -> numbered lines, without the download note, cut at max_chars."""
    lines = raw.splitlines()
    if lines and lines[0].startswith(_DOWNLOAD_NOTE):
        lines = lines[1:]

    numbered: list[str] = [f"# {path}"]
    used = len(numbered[0])
    for number, line in enumerate(lines, start=1):
        row = f"{number:>4}| {line}"
        if used + len(row) + 1 > max_chars:
            numbered.append(f"... [truncated at line {number - 1} of {len(lines)}]")
            break
        numbered.append(row)
        used += len(row) + 1
    return "\n".join(numbered)


def compact_for_llm(tool: str, arguments: dict, raw: str) -> str:
    """Pick the right shrinking for each tool result."""
    if tool == "get_file_contents":
        path = str(arguments.get("path", ""))
        if path.endswith("/") or path == "":
            return compact_listing(raw)
        return compact_file(raw, path)
    return raw[:MAX_FILE_CHARS]