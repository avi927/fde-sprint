# Day 14 — Evals: Groq baseline, company model pending
**Date:** Mon 7 to Tue 8 Dec 2026  **Status:** Yellow (company model comparison waits for access)

## What I did
- Eval now records model and time per bug; account ids redacted in saved results
- Added the blind-test bug 14137 as eval case 7
- Groq baseline: **7/7** (file and symbol), 4.7 steps, ~8.5K tokens, ~170 s per bug
- Checked the company Ollama server: reachable, but 403 until access is granted

## Concepts I learned
- Comparing models fairly: same cases, same prompt, record model, tokens and time
- Wall-clock time vs model time: rate-limit waits dominate on free tiers
- Name clashes in Python imports (`time` module vs `datetime.time`)
- Why GPU matters for local models; why a company-hosted model fits company code

## Next
Run the same eval on the company model when access arrives, then write `docs/evals.md`.