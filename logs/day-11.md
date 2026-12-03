# Day 11 — Approve a plan, open a draft PR, fix search
**Date:** Wed 2 to Thu 3 Dec 2026  **Status:** Green

## What I built
- `app/agent/publish.py` — readiness check, claim, 3 GitHub writes, record the result
- Migration 007 — branch, PR link, error; statuses proposed/approved/rejected/published/failed
- `scripts/review_plan.py` — list / show / approve / reject
- `tests/conftest.py` — shared database fixture (rolled back after each test)
- GitHub rulesets for `bug-playground` and `main`
- Search fix, step traces, `scripts/search_smoke.py`

## Results
- First real agent PR: draft #2, `bugfix/14098-plan-18` → `bug-playground`, 1 line changed.
  Closed without merging to keep the planted bug.
- Eval v4: **5/5 scored bugs found** (file and symbol); 14103 not run (daily limit)
- 163 tests

## Problems and findings
| Finding | Fix |
|---|---|
| Compare page showed 19 files | It compared with `main`; the real PR targets `bug-playground` |
| Plan IDs jump (#18) | Sequences never roll back; gaps are normal |
| 14100/14101 failed: 10 searches, no file opened | Empty `__init__.py` broke every search; skip empty files |
| "Parsing failed" from Groq | Treated as a model mistake → feedback and retry |
| Groq org ID in result files | Redacted before saving |

## Next
Run 14103 tomorrow. Day 12: run the repo's tests on the fix before opening the PR.