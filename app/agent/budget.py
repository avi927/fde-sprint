"""Keep agent requests under the provider's tokens-per-minute limit (Groq free tier: 8,000)."""

import json
import time
from collections import deque
from collections.abc import Awaitable, Callable

import anyio

from app.agent.compact import estimate_tokens

TRIMMED = "[earlier tool result removed to save tokens; read it again if you need it]"


def estimate_request_tokens(messages: list[dict], tools: list[dict], max_output: int) -> int:
    """Rough size of one request: messages + tool definitions + the output we reserve."""
    return estimate_tokens(json.dumps(messages)) + estimate_tokens(json.dumps(tools)) + max_output


def trim_old_tool_results(messages: list[dict], keep_last: int = 2, min_chars: int = 400) -> int:
    """Replace large tool results older than the last `keep_last` with a short stub. Returns how many."""
    tool_indexes = [i for i, m in enumerate(messages) if m.get("role") == "tool"]
    old = tool_indexes[:-keep_last] if keep_last else tool_indexes
    trimmed = 0
    for index in old:
        content = messages[index].get("content", "")
        if content != TRIMMED and len(content) >= min_chars:
            messages[index] = {**messages[index], "content": TRIMMED}
            trimmed += 1
    return trimmed


class TokenPacer:
    """Sliding 60-second window: wait before a request that would go over the limit."""

    def __init__(
        self,
        tokens_per_minute: int = 8_000,
        safety: float = 0.9,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = anyio.sleep,
    ) -> None:
        self.budget = int(tokens_per_minute * safety)
        self.clock = clock
        self.sleep = sleep
        self.sent: deque[tuple[float, int]] = deque()  # (time, tokens)
        self.waited_seconds = 0.0

    def _used(self, now: float) -> int:
        while self.sent and now - self.sent[0][0] >= 60:
            self.sent.popleft()
        return sum(tokens for _, tokens in self.sent)

    async def wait_for(self, tokens: int) -> None:
        """Block until `tokens` fit in the window, then record them."""
        while self.sent and self._used(self.clock()) + tokens > self.budget:
            wait = 60 - (self.clock() - self.sent[0][0]) + 0.5
            self.waited_seconds += wait
            await self.sleep(wait)
        self.sent.append((self.clock(), tokens))