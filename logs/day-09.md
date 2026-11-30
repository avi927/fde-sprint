# Day 9 — Bug-fix agent, project day 4: analyze + locate
**Date:** Mon 30 Nov 2026  **Status:** Yellow (full eval waiting for Groq's daily limit)

## Goal
Given a Bug ID, the agent understands the ticket and names the file, function and lines
that contain the bug — read-only, verified in code, measured with an eval.

## What I built
- `app/agent/compact.py` — shrink MCP results before the LLM
- `app/agent/analyze.py` + `prompts/bugfix_analyze_v1.md` — ticket → BugAnalysis
- `app/agent/repo_reader.py` — list, outline, read lines, search (read-only, cached)
- `app/agent/verify.py` — check the model's answer against the real code
- `app/agent/locate.py` + `prompts/bugfix_locate_v1.md`, `v2.md` — the tool loop
- `app/agent/budget.py` — trimming + token pacer
- `evals/bugfix_cases.json` + `scripts/run_locate_eval.py`
- Scripts: compact_smoke, analyze_smoke, locate_smoke
- Tests: 109 passing

## Concepts I learned
- Workflow vs free agent; facade tools; verifying LLM claims in code
- Function calling / tool loops; feedback instead of crashing
- Context growth in agent loops; trimming old tool results
- Rate limits: 413 (one request too big) vs 429 per minute vs 429 per day
- Sliding-window pacing; injecting a fake clock in tests
- Prompt versioning; hidden answer keys; infra errors vs agent failures

## Results
| Run | Score | Notes |
|---|---|---|
| Single run 14098 | found | `app/chunking.py::_overlap_tail`, 3 steps, ~4.9K tokens |
| Eval v1 | 2/6 | 4 errors: calls to non-existent tools |
| Eval v2 | 2/6 | 4 errors: 413/429 rate limits, 1 step limit |
| Eval v3 | 1/1 scored | 5 not scored: Groq daily limit reached |

## Problems and findings
| Finding | Fix |
|---|---|
| Model called tools that don't exist | Real `search` tool, rejection → feedback, prompt v2 |
| Model submitted without reading the file | Verification + track opened files |
| Prompt examples leaked a planted bug | Neutral examples only |
| Requests grew past 8K tokens | Trimming, pacer, smaller caps |
| Model wrote invalid JSON for a tool call | Treated as a rejected tool call → feedback |
| Daily limit (200K tokens) | Don't retry; stop the eval; run again after reset |

## Next
Re-run the full eval when Groq's daily limit resets, then Day 10: propose a fix and
show the diff for approval.