# Demo script — bug-fix agent (10–12 minutes)

**Story:** a tester reports a bug → the agent finds the cause and proposes a 1-line fix →
a developer approves → the agent proves the fix with the tests and opens a draft PR.
**Bug used:** 14137, "Assistant says valid order numbers are invalid".

## The day before
- [ ] Full dry run of this script, timed; record it as a **backup video**
- [ ] Save a backup of the plan output:
      `python -m scripts.plan_smoke 14137 | Tee-Object -FilePath demo_plan_output.txt` (don't commit it)
- [ ] Close any open agent PRs from the dry run (don't merge) and delete their branches

## One hour before
- [ ] Docker Desktop running → `docker compose up -d` → `pytest -q` (all pass)
- [ ] `docker image ls fde-sprint-tests` shows the test image
- [ ] No evals today (they use most of the free daily token budget)
- [ ] Browser tabs: the ticket in Azure Boards · `app/tools.py` on `bug-playground` · the agent guide
      (`docs/bugfix-agent.md`, for the diagram) · the repo's Pull requests page
- [ ] Terminal: project folder, venv active, large font, `cls`
- [ ] `.env` closed; notifications off; share **one window**, not the whole screen

## The script
| Time | Show | Command / action | Say |
|---|---|---|---|
| 0:00 | Ticket in Azure Boards | — | "A tester reports: valid order numbers are rejected. Only symptoms — no file, no code." |
| 1:00 | Terminal | `python -m scripts.agent_hub_smoke` | "Before anything else: the agent sees only 5 tools, and dangerous calls like merge or writing to Azure Boards are blocked." |
| 2:30 | Terminal | `python -m scripts.plan_smoke 14137` | "From just the Bug ID, it reads the ticket and searches the code — read-only." |
| 3:00 | Agent guide (diagram) while it runs | — | "Every claim the model makes is checked in code; it can't invent a file or line." |
| 4:30 | Terminal: the plan | — | "It found `GetOrderStatusArgs` in `app/tools.py`: the rule says 3 digits instead of 4. A 1-line fix. Nothing written yet." |
| 5:30 | Terminal | `python -m scripts.review_plan approve <N>` → type `approve <N>` | "A developer decides. Now the agent scans the repo and runs our tests before and after the fix — in a locked container with no network." |
| 7:00 | Terminal: result | — | "9 failing before, 8 after: the fix makes the bug's test pass and breaks nothing. Only then does it open a PR." |
| 7:30 | The PR on GitHub | Files changed, Tests section | "A draft. One line. The test result is in the description. A human reviews and merges — the agent never does." |
| 8:30 | Eval + tests | `docs/bugfix-agent.md` → Results | "Measured, not guessed: 7 of 7 planted bugs found, a blind bug solved, 215 tests including attack tests." |
| 9:30 | `docs/security.md` | — | "12 safety layers; we test them assuming the model is completely fooled." |
| 10:30 | — | — | "Limits: Python backend, one file, needs a test. Next: company-hosted model, a bot account, a pilot repo." |

## Plan B
| If this happens | Do this |
|---|---|
| "Groq daily token limit reached" | Open `demo_plan_output.txt`: "The free tier has a daily limit — here is this morning's run." |
| `Connection closed` / Docker errors | Start Docker Desktop, wait ~30 s, run again |
| Approve fails or is slow | Show draft PR #6 from the blind test: same bug, same fix, same Tests section |
| Anything else live fails | Play the backup video from the dry run |

## After the demo
- Close the demo PR **without merging** and delete its branch (the bug stays planted)
- Note questions you couldn't answer → add them to the guide

## Likely questions
| Question | Answer |
|---|---|
| What if the model is wrong? | Its location is verified in code, the fix must pass the tests, and a human reviews every PR. |
| Can it merge or push to main? | No: the merge tool is removed, the policy blocks it, the token can't, and GitHub rulesets forbid it. |
| What about our secrets? | Never sent to the model, logs or PRs; the test container gets no variables at all (tested). |
| What if there's no test for the bug? | It still finds the cause and proposes a diff; a developer adds a test before a PR is opened. |
| Does it work on our repos? | Python backend repos, today. Needs: an approved model, a bot account, a pilot with good tests. |
| What does it cost? | Free tier for this prototype (~9K tokens per bug); for company code: the company-hosted model. |
| Why MCP? | Official servers from GitHub and Microsoft — no custom integration code to maintain. |