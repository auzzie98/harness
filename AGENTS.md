# Working Rules

- **Agent stacks & chain of command:** Harness supports three selectable stacks (`--stack solo|dual|team` or in-menu):
  - **Full Team (`team`):** Owner → `Chief` (`primary` coordinator: scoping, decisions, delegation, synthesis only — never audits, edits production code, or searches the web directly) → specialists (`developer`, `reviewer`, `researcher`, `writer`).
  - **Dual (`dual`):** Owner → `Dual Chief` (`primary` coordinator & verifier: scopes, delegates execution to `worker`, and directly verifies changed files read-only) → `worker` (executes edits, shell commands, and web lookup).
  - **Solo (`solo`):** Owner → `Solo` (`primary` full-access engineer: plans, researches, implements, and verifies end-to-end with all tools).
  - Subagents cannot spawn subagents. Every active agent obeys its own role file and permission whitelist.
- **Autonomy & escalation:** Workers act autonomously inside assigned scope (smallest coherent diff). Escalate to `Chief` *only* for out-of-scope proposals or a needed denied capability — always with concrete context (what is needed, why current tools cannot answer it, and how it blocks the task).
- **Minimal code, no slop:** Use existing tools, OpenCode native config, and Markdown roles/skills. No opportunistic refactors, speculative abstractions, or scaffolding.
- **NO TESTS:** Do not generate test suites, test harnesses, benchmarks, or boilerplate tests. Verify via direct inspection, real-task observation, or fresh read-only review.
- **Local model routing:** Each agent uses only its configured model (no silent cloud fallback). Keep local inference on the single `llama.cpp` server (`http://127.0.0.1:8080/v1`); never start a second concurrent server.
- **Least-privilege permissions:** Every agent starts with `* -> deny` and explicitly whitelists only its role's tools, skills, and (for `Chief`) approved custom subagents (never `resource: "*"` under `subagent`; always deny `*.env` and `*.env.*`). Audit all agents whenever adding a new agent, tool, skill, or MCP server.
- **Protect existing work & Harness updates:** Inspect only relevant files and initial Git status. Preserve unrelated edits. Never commit, push, reset, clean, stash, or discard without owner approval. Never claim unverified behavior as verified. When finishing edits to the Harness repo itself, explicitly note that changes are uncommitted and offer to commit them on `master` so `Update Harness` can pull them into the personal install.
