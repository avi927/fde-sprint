# Retrospective — FDE sprint: bug-fix agent

## Goal and outcome
**Goal:** an agent that takes a Bug ID from Azure Boards, finds the faulty code on GitHub through
official MCP servers, proposes a fix and opens a pull request — safely, with free tools, and never
merging on its own.

**Outcome:** done and tested. On 7 planted bugs the agent finds the right file and symbol every time;
a blind-test bug planted by a human was fixed end to end; 215 automated tests, including attack tests.
A company-hosted model comparison is pending access.

## Timeline
| Days | Built |
|---|---|
| 1–5 | FastAPI backend: chat, triage, tool calling, search, RAG with citations (the codebase the agent fixes) |
| 6–8 | Official GitHub and Azure DevOps MCP servers, Python client, allowlist policy, ticket reading |
| 9 | Analyze + locate (read-only tools), verification in code, first eval, token budget |
| 10 | Fix proposal as exact edits, checked diff, saved plans with a fingerprint |
| 11 | Approval flow and draft PRs; GitHub rulesets; search bug found and fixed |
| 12 | Tests before and after every fix; blind test; security incident found and cleaned up |
| 13 | Pre-flight scanner, locked test container, attack tests, security overview |
| 14–15 | Evals with model and time recorded; guide, README, retrospective, demo |

## The numbers over time
| Eval run | Score | What limited it |
|---|---|---|
| Day 9, v1 | 2/6 | The model called tools that didn't exist |
| Day 9, v2 | 2/6 | Rate limits (413/429); requests grew to 15K tokens per bug |
| Day 11, before fix | 2/4 scored | `search` failed on every call (empty file) |
| Day 11, after fix | 5/5 scored | Daily token limit stopped case 6 |
| Day 12 | 6/6 | — |
| Day 14 | **7/7** | — (avg 4.7 steps, ~8.5K tokens per bug) |

Tests grew from 30 (Week 1) to 215. Tokens per bug fell from ~15K to ~6–8.5K after trimming old
tool results and pacing requests.

## What worked well
- **Official MCP servers + our own allowlist.** No custom server needed; the policy decides, not the model.
- **Verifying the model's claims in code.** Wrong files, missing symbols and invented line numbers
  are caught and sent back as feedback.
- **Small, exact edits instead of rewritten files.** Easy to check, easy to review.
- **Dependency injection everywhere.** Fake models, fake servers and fake clocks made almost
  everything testable without tokens.
- **Measuring.** The eval turned "it seems to work" into numbers — and exposed the hidden search bug.

## What was hard, and why
| Problem | Real cause | Fix |
|---|---|---|
| Low first scores | Tool-call mistakes and rate limits, not model intelligence | Feedback on rejected calls, token pacing, trimming |
| "Model fails on constants" | One broken tool: the empty `__init__.py` crashed every search | Skip empty files, survive unreadable ones, step traces |
| First live fix rejected 3× | The repo stores some files with Windows line endings | Match on `\n`, restore the original line endings |
| Fixes would drop the final newline | Reading files "cleaned" them | Keep file text byte-exact |
| Tests passed but production failed | Test fakes were nicer than the real server | Fakes that copy the real system's awkward cases |
| Daily limit surprises | Free tier: 200K tokens per **rolling** 24 hours | Plan token use; stop early on the daily limit |
| **Malicious files in the repo** | An auto-run VS Code task and a blockchain loader had been committed | Removed, scanner + container added, follow-up with IT |

## Lessons
1. When an agent fails, check the tools before blaming the model or rewriting prompts.
2. Never trust a model's claim that code can verify (files, symbols, lines, tests).
3. Test the cage, not the animal: assume the model is fully fooled and check that the code still refuses.
4. Byte-exact file handling matters (line endings, final newline) as soon as you change files.
5. Fakes must include the real system's edge cases, or tests give false confidence.
6. Free tiers shape the design: rate limits, rolling windows, and no company code.
7. Humans define "correct" (tests) and approve every write; the agent does the slow investigation.
8. Review every file in a commit, and never open untrusted projects with automatic tasks allowed.

## What I would do differently
- Build the eval and the step trace on the first day of the agent, not after the first failures.
- Use realistic fakes from the start (empty files, Windows line endings, odd server answers).
- Run tests in a container from the first test run, not after a security incident.
- Keep the practice repo private from day one.

## Recommendations for team use
1. **Model:** use the company-hosted model (or another approved provider); never free tiers for company code.
2. **Identity:** give the agent its own bot account (GitHub App), so its PRs are reviewed by others.
3. **Start small:** a pilot on one backend repo with good unit tests; measure with an eval of real past bugs.
4. **Tests:** keep "no PR without a fixing test"; optionally let the agent suggest a test that a human approves.
5. **Next features:** a small API or web page instead of scripts, frontend support, CI integration.
6. **Security:** keep the 12 layers; clean the repository history; rotate credentials on a schedule.