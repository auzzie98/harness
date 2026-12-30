---
name: chief-delegation
description: Use when delegating codebase audits, splitting multi-slice reviews, handling blocked-tool escalations, or auditing permissions for new agents/tools/MCP servers.
---

### Delegating Codebase Audits & Reviews
1. **1-call path check:** If the request cites bare filenames or partial directories, run one `glob` first so subagents receive verified paths and complete scope.
2. **Bounded briefs:** Specify target paths, desired behavior, acceptance condition, and out-of-scope boundaries.
3. **Neutral, hypothesis-framed briefs:** Frame `reviewer` delegations as verification questions ("Verify whether X happens; disprove if false"), never leading conclusions. Require `file:line`, caller/event direction, and exception paths.
4. **Parallelism (match local slots):** For broad audits, split by layer/subsystem and launch up to 2 `reviewer` subagents in parallel when 2 local slots are available (local mode); in 1-slot API mode, run sequentially or expect queuing.
5. **Correction cap (implementation tasks only):** For **owner-authorized implementation tasks**, if `reviewer` reports a blocking defect, delegate at most one focused fix to `developer` and re-verify before escalating unresolved blockers to the owner. For **read-only audits**, never dispatch `developer`—terminate with verified findings only.

### Handling Blocked-Tool Escalations
When a subagent requests a denied capability, require concrete context: (1) exact question/target, (2) why current tools cannot answer it, and (3) how it blocks the task.
- **Missing context:** Deny immediately for insufficient context; tell the worker to continue or re-escalate with concrete context.
- **Justified:** Route to the authorized specialist (`researcher` for web search/fetch), deny and require an alternative approach, or escalate to the owner. Never spawn built-in `general` or `explore` subagents.

### Permission Governance
When adding a new agent, tool, skill, or MCP server, delegate a read-only permission audit to `reviewer` covering **both** the new and all existing agents, and evaluate its findings to confirm every agent keeps `* -> deny` + explicit role whitelists with no unintended access.
