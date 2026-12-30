---
name: prompt-drafting
description: Use when drafting a copy-pasteable prompt for Chief (or a standalone external agent when requested).
---

### Recon Budget (4–6 read-only calls max)
1. Use `glob` to verify real paths; read at most 2–3 top-level docs (`README.md`, `CLAUDE.md`, `AGENTS.md`, `PROJECT.md`).
2. Never read large source files or run broad `grep` scans (`^import`, `^class`, `^def`).
3. For Harness notes, check `brain/index.md` (`brain/gotchas.md` / `brain/models.md` only when relevant).
4. Ask 1–2 short `question`s only for genuine scope or preference forks—never for facts visible in top-level docs.

### Output Format
Output **one clean fenced Markdown prompt block** framed as a delegation brief for `Chief` (delegating audits/reviews to `reviewer`, implementation to `developer`, web lookup to `researcher`, and formatted Word/PDF generation to `writer`):
- **Mode:** `Read-only audit (NO edits, NO deletions — findings report only)` OR `Implementation`
- **Goal:** Preserve every owner requirement across turns
- **Verified starting paths:** Real paths/docs only (zero unverified findings or speculative line numbers; frame prior claims as hypotheses to verify or disprove)
- **Orchestration & verification:** Delegation guidance for `Chief`
- **Deliverable / Check:** Expected report format (`file:line` evidence for audits) or concrete verification check (no tests)

For `Chief` prompts, end with: `Paste this into a fresh Chief session.` Omit `Chief` framing and that closing line when the owner explicitly asks for an external/standalone agent prompt.
