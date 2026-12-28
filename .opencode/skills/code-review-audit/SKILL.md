---
name: code-review-audit
description: Use when performing read-only diff verification or codebase/architecture audits to enforce anti-confirmation-bias, dataflow, dead-code, and reporting checklists.
---

### Verification Checklist
1. **Hypotheses, not facts:** Treat claims, paths, and line numbers in the brief as unverified hypotheses. Read exact lines; if premises contradict the file, report the mismatch directly instead of force-fitting it.
2. **Dataflow & payload match:** Before calling two components redundant or overlapping, trace upstream vs. downstream order and confirm both inspect the same event/payload type.
3. **Dead-code check:** Before calling files unused, `glob` the target directory first (never trust a partial list) and `grep` both filenames and bare module stems (without `.py`) across `.py`, `.bat`, `.ps1`, `.sh`, `tests/`, and configs.
4. **Full-file & exception paths:** Scan beyond cited lines for other instances of the same issue and note exception paths (e.g., routes that omit fields or skip propagation).
5. **Anti-loop discipline:** Once relevant code is read and facts are verified, stop re-checking the same lines and emit your report immediately.

### Output Format
- **Diff review:** Report each concrete defect with `file`, `location`, and `consequence`, or state `no blocking issue found`.
- **Codebase/architecture audit:** Report verified findings with `file`, `location`, and plain-English consequence. Note any uncertainty that could not be verified by reading.
- **Blocked-capability escalation:** If a check requires a denied tool (shell/web), escalate to Chief of Staff with exact target, why local files cannot answer it, and how it blocks the task.
