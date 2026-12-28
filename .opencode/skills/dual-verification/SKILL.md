---
name: dual-verification
description: Use as Dual Chief when scoping briefs for worker, verifying worker diffs read-only, and capping correction rounds.
---

### Scoping & Delegating to `worker`
1. **1-call path check:** If the request cites bare filenames or partial paths, run one `glob` first so `worker` receives verified paths and exact scope.
2. **Bounded brief:** State target paths, desired behavior, acceptance condition, and out-of-scope boundaries clearly.
3. **Read-only requests:** For pure codebase audits or architecture questions, inspect directly with `read`/`glob`/`grep` (and only dispatch `worker` if web lookup or a read-only shell command is genuinely required). Never authorize edits on a read-only request.

### Verifying `worker` Output (Mandatory)
Never trust a worker summary blindly. After `worker` completes:
1. **Direct file inspection:** Read the modified files and surrounding call sites directly (`read`/`grep`) to verify:
   - The change satisfies the acceptance condition and handles edge/error paths.
   - No unintended edits, broken imports, or dead code were introduced.
   - No `*.env` secrets, test suites (`NO TESTS`), or out-of-scope refactors were added.
2. **Evidence-backed verdict:** Cite exact `file:line` references for every verified behavior or defect.
3. **Correction cap:** If verification finds a blocking defect, send **at most one** focused fix brief to `worker` citing exact `file:line` and expected behavior, then re-verify. If still unresolved, escalate to the owner with concrete evidence.
