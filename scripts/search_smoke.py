"""Diagnostic: what does the search tool really return? Read-only, 0 Groq tokens.

Usage: python -m scripts.search_smoke citation
"""

import sys

import anyio

from app.agent.hub import McpHub
from app.agent.repo_reader import RepoReader
from app.config import get_settings


async def main(text: str) -> None:
    settings = get_settings()
    async with McpHub() as hub:
        reader = RepoReader(hub, settings.github_base_branch)
        raw = await hub.call("github", "get_file_contents", reader._arguments("app/"))
        print("RAW folder answer starts with:", repr(raw[:300]))
        print()
        try:
            print(await reader.search(text))
        except Exception as error:
            print(f"SEARCH FAILED: {type(error).__name__}: {error}")


if __name__ == "__main__":
    anyio.run(main, sys.argv[1] if len(sys.argv) > 1 else "citation")