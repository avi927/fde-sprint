# Day 10 — Propose a fix, build a checked diff, save the plan
**Date:** Tue 1 Dec 2026  **Status:** Green

## What I built
- `app/agent/patch.py` — exact-text edits → checked diff (path, Python, size, line endings)
- `app/agent/propose.py` + `prompts/bugfix_propose_v1.md` — the LLM proposes a minimal fix
- `app/agent/pipeline.py` — Bug ID → ticket → analysis → location → fix → plan (read-only)
- `app/agent/plan_store.py` + migration 006 — plans saved with a fingerprint
- `scripts/plan_smoke.py` — print and save a plan for a real bug

## Concepts I learned
- Search/replace edits vs line numbers vs whole files
- Unified diffs (`difflib`); CRLF vs LF; byte-exact file handling
- Pipelines with dependency injection; testing the wiring with fakes
- SHA-256 fingerprints; database CHECK constraints; atomic status changes
- Rolling 24-hour rate limits (not a midnight reset)

## Results
- Bug 14098: `_overlap_tail`, fix `>=` → `>`, accepted on the first attempt, ~8K tokens
- 140 tests

## Problems and fixes
| Problem | Fix |
|---|---|
| Final newline lost when reading files | Keep the file text exactly (`partition`) |
| Fix rejected 3× on a Windows file | Match on `\n`, restore CRLF |
| `raise` inside the retry loop | Indentation fixed |
| Script printed nothing | Missing `if __name__ == "__main__":` |