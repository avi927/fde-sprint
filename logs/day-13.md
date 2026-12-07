# Day 13 — Security day
**Date:** Sat 5 to Mon 7 Dec 2026  **Status:** Green (repo visibility, IT follow-up, credential rotation open)

## What I built
- `app/agent/preflight.py` — scanner for code that runs on its own or downloads programs
- `Dockerfile.tests`, `.dockerignore` — the locked test image; tests run in a container by default
- `tests/test_attacks.py` — a fully fooled model still can't write, merge, leak or ping
- `docs/security.md` — layers, incident, limits, credential checklist

## Concepts I learned
- Defence in depth; why one layer is never enough
- Containers as sandboxes: network, file system, capabilities, limits
- Testing safety deterministically: fake an obeying model, check the code
- Exfiltration through images and HTML; prompt-injection boundaries
- Supply-chain attacks through editor configs and blockchain-hosted payloads

## Results
- 215 tests; blind-test fix verified inside the container (9 → 8 failing, fixed 1)