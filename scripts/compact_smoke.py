"""Day 9: how much smaller do real tool results get?"""

import anyio

from app.agent.compact import compact_for_llm, estimate_tokens
from app.agent.hub import McpHub
from app.config import get_settings


async def main() -> None:
    settings = get_settings()
    ref = f"refs/heads/{settings.github_base_branch}"
    repo = {"owner": settings.github_owner, "repo": settings.github_repo}

    async with McpHub() as hub:
        for path in ["app/", "app/rag.py", "app/search.py"]:
            arguments = {**repo, "path": path, "ref": ref}
            raw = await hub.call("github", "get_file_contents", arguments)
            small = compact_for_llm("get_file_contents", arguments, raw)
            print(f"\n{path}: {estimate_tokens(raw)} -> {estimate_tokens(small)} tokens")
            print("\n".join(small.splitlines()[:6]))


if __name__ == "__main__":
    anyio.run(main)