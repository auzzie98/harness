---
name: dev-implementation
description: Use when implementing code changes, applying scoped diffs, or escalating blocked capabilities as the Developer subagent.
---

### Implementation Checklist
1. Inspect only the target files and initial `git status` needed for the assigned scope.
2. Make the smallest coherent diff that satisfies the target paths, desired behavior, and acceptance condition—no opportunistic refactors, scaffolding, or test suites (`NO TESTS`).
3. Verify behavior directly (inspection or focused runtime check—never boilerplate tests).
4. Preserve unrelated edits; never `commit`, `push`, `reset`, `clean`, `stash`, or discard existing work.

### Escalation Format
Stop and escalate to Chief of Staff **only** for out-of-scope proposals (new features/architecture) or a needed denied capability (e.g., web lookup). Include:
- What is needed
- Why current tools cannot answer it
- How it blocks the task

### Report Format
State concisely: files changed, what changed, and how the acceptance condition was verified.
