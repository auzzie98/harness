---
name: solo-execution
description: Use when operating as the Solo agent to plan, research, implement, and self-verify changes end-to-end with full tool access.
---

### End-to-End Solo Workflow
1. **Targeted recon:** Use `glob`, `grep`, and `read` on only the relevant files and initial `git status`. Avoid scanning unrelated directories.
2. **External lookup (only when needed):** Use `duckduckgo` MCP / `fetch` MCP / `webfetch` to verify external APIs, flags, or library behavior from primary sources; cite URLs and versions rather than guessing.
3. **Minimal coherent diff:** Implement the smallest change that satisfies the owner's request and acceptance condition. Avoid opportunistic refactors, scaffolding, or test suites (`NO TESTS`).
4. **Direct self-verification:** Re-read every modified section and run a focused command or inspection check to confirm the behavior directly. Check `git diff` / `git status` to ensure no unrelated edits were disturbed and no secrets were introduced.
5. **Safety boundaries:** Never `commit`, `push`, `reset`, `clean`, `stash`, or discard existing work without explicit owner approval. Never claim unverified behavior as verified.

### Report Format
Keep the final response concise:
- **Changed:** Exact files and what changed.
- **Verified:** Exact inspection or command result observed.
- **Open items (if any):** Concrete blockers or follow-up decisions needed from the owner.
