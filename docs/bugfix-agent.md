# Bug-fix agent

Give it a **Bug ID** from Azure Boards. It reads the ticket, finds the faulty code on GitHub,
proposes a small fix with a diff, and — after a developer approves — tests the fix in a locked
container and opens a **draft** pull request. It never merges and never changes Azure Boards.

## How it works

```mermaid
flowchart LR
    T[Bug ID] --> R[Read ticket<br/>Azure DevOps MCP, read-only]
    R --> A[Analyze<br/>LLM: structured summary]
    A --> L[Locate<br/>LLM + 4 read-only tools<br/>GitHub MCP]
    L --> V{Verified<br/>in code?}
    V -- no --> L
    V -- yes --> P[Propose fix<br/>exact edits, checked diff]
    P --> S[(Save plan<br/>Postgres + fingerprint)]
    S --> H{Developer:<br/>approve N?}
    H -- reject --> X[Nothing written]
    H -- approve --> C[Scan repo, then run tests<br/>in a locked container]
    C -- not OK --> X2[No PR, reason saved]
    C -- OK --> PR[Branch, push, draft PR<br/>a human reviews and merges]
```

| Step | What happens | Code |
|---|---|---|
| Read | One ticket, only the fields needed; ticket text is treated as data | `app/agent/tickets.py`, `hub.py`, `policy.py` |
| Analyze | Ticket → expected vs actual, component, search terms (validated JSON) | `analyze.py` |
| Locate | The model explores with `list_folder`, `outline_file`, `read_lines`, `search`; its answer is checked against the real code | `locate.py`, `repo_reader.py`, `verify.py`, `budget.py` |
| Propose | Exact text replacements → diff; only the located `app/` file, valid Python, ≤ 20 lines | `propose.py`, `patch.py` |
| Save | Plan + diff + full new file + fingerprint of the original | `pipeline.py`, `plan_store.py` |
| Approve | Fingerprint check → scan → tests before/after in a container → claim → draft PR | `publish.py`, `preflight.py`, `suite.py` |

## Setup

**You need:** Python 3.14, Git, Docker Desktop (running), Node.js (for the Azure DevOps MCP server),
a GitHub fine-grained token (this repo only; Contents + Pull requests read/write), an Azure DevOps
token (Work Items **read** only) and an LLM endpoint (OpenAI-compatible).

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env          # then fill in .env (never commit it)
docker compose up -d            # Postgres
python -m scripts.migrate       # creates the bugfix_plans table (migrations 006-008)
docker build -f Dockerfile.tests -t fde-sprint-tests:latest .   # the locked test image
pytest                          # all tests should pass
```

## Run it

```powershell
python -m scripts.plan_smoke <bug id>          # plan + diff, saved as plan #N (read-only)
python -m scripts.review_plan list             # newest plans
python -m scripts.review_plan show <N>         # plan, diff, test summary, PR link
python -m scripts.review_plan approve <N>      # type "approve N": tests, then a draft PR
python -m scripts.review_plan reject <N>       # nothing is written
```

**A good ticket:** type **Bug**, title starting with `BE - `, repro steps with **expected** and
**actual** behaviour. A developer adds a **unit test** that fails because of the bug: no PR is
opened unless at least one test goes from failing to passing and none newly fails.

## Checks and tools

| Command | Checks |
|---|---|
| `python -m scripts.mcp_github_smoke` | GitHub MCP server: tools and one file read |
| `python -m scripts.mcp_ado_smoke <ids>` | Azure DevOps MCP server: read tickets |
| `python -m scripts.agent_hub_smoke` | Both servers + the allowlist (dangerous calls blocked) |
| `python -m scripts.search_smoke <text>` | The search tool on the real repository |
| `python -m scripts.suite_smoke <N>` | Tests before/after for a stored plan (in the container) |
| `python -m scripts.run_locate_eval` | Eval: does the agent find the right file and symbol? |

## Results

- **Eval (7 planted bugs, `openai/gpt-oss-120b` on Groq):** 7/7 right file and symbol,
  4.7 steps and ~8.5K input tokens per bug, ~170 s per bug (mostly waiting for the free tier's
  8K tokens/minute limit).
- **Blind test:** a new bug planted by a human (an order-number rule inside a class) was found
  and fixed with a 1-line change, verified by the tests, as a draft PR.
- **215 automated tests**, including attack tests that assume a completely fooled model.

## Safety

See [security.md](security.md): 12 protection layers, the incident of 4 Dec 2026, open items and a
credential checklist.

## Limits

- Python code under `app/` only; one file per fix, ≤ 20 changed lines; no frontend (FE) bugs yet.
- Needs a test that reproduces the bug to open a PR (the plan and diff work without one).
- PRs are authored by the token owner's account; a bot identity is the next step for team use.
- Free cloud LLM tiers are not for company code: use an approved provider or a company-hosted model.

## Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `MCPError: Connection closed` at start | Docker Desktop is not running (GitHub MCP server runs in Docker) | Start Docker Desktop |
| `ModuleNotFoundError: app` | Command run from the wrong folder | `cd` into the project folder |
| `connection timeout` to port 5433 / DB tests skipped | Postgres container not running | `docker compose up -d` |
| `Groq daily token limit reached` | 200K tokens per rolling 24 hours | Wait; the limit is not reset at midnight |
| `Docker could not start the test container` | Test image not built, or Docker stopped | `docker build -f Dockerfile.tests -t fde-sprint-tests:latest .` |
| `Refusing to run tests: N suspicious finding(s)` | The pre-flight scanner found auto-run or loader code | A human must inspect the repository before anything runs |
| `No PR for plan #N: ... fixed 0` | No test reproduces the bug | Add a unit test that fails because of the bug |
| `403 Forbidden` from a model server | No access yet | Ask the server's owners for access; never work around it |