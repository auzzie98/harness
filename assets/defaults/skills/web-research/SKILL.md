---
name: web-research
description: Use when performing live web searches, price/release lookups, or external documentation research with duckduckgo and fetch MCP tools.
---

### Research Procedure
1. **Search first:** Use the keyless `duckduckgo` MCP tool (`duckduckgo_*`), NOT built-in `websearch` (which is Exa-gated and unavailable without `OPENCODE_ENABLE_EXA=1`).
2. **Verify primary sources:** Use the keyless `fetch` MCP tool (`fetch_*`) or built-in `webfetch` on the top candidate pages to verify exact figures, versions, dates, or specs.
3. **Use local repo tools only when needed:** Use read-only `read`/`glob`/`grep` if codebase context is required to answer the question accurately.
4. **No guessing:** Never fabricate facts, prices, or links. If `duckduckgo` or `fetch` is unavailable or blocked, report that clearly.

### Output Format
Return a concise, structured summary directly answering the assigned question, with exact source URLs and relevant version/date details for every factual claim.
