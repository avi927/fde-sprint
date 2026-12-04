# Day 12 — Test the fix before the PR, blind test, security clean-up
**Date:** Thu 3 to Sat 5 Dec 2026  **Status:** Green (security follow-up with IT open)

## What I built
- `app/agent/suite.py` — clone, test before/after, compare (JUnit XML), safe environment
- Approval runs the tests first; no PR unless fixed ≥ 1 and newly broken = 0
- Migration 008 (`test_summary`), "Tests" section in the PR, `scripts/suite_smoke.py`
- `tests/test_suite.py` — real git + real pytest on a tiny repo

## Results
- Eval: **6/6** bugs located (file and symbol)
- Plan #18 check: 8 failing before, 7 after; fixed 1, newly broken 0
- Blind test: bug 14137 → `app/tools.py :: GetOrderStatusArgs`, draft PR #6, closed
- 180 tests

## Concepts I learned
- Before/after test comparison; why "disappeared" is not "fixed"
- Unit vs integration vs end-to-end tests; regression tests
- Subprocesses with time limits and a minimal environment
- pytest collects anything named `test*` / `Test*`
- Separation of duties: humans define correct, the agent changes code

## Security incident
- Found malicious `.vscode` auto-run task + obfuscated loader + blockchain loader in the repo
- Removed from both branches; `.env` never pushed; follow-up with IT and credential rotation