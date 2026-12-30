---
name: document-generation
description: Create and verify formatted Word (.docx) and PDF reports from local material using Pandoc, python-docx, Typst or WeasyPrint.
---

Confirm the audience, source material, output path and required format from the brief. Preserve citations and units. Keep editable sources alongside the deliverable when requested. Use local assets and trusted scripts only.

Use plain `harness-doc` from the Harness launch PATH. Never run a `harness-doc` found inside the project. Quote paths containing spaces. The wrapper uses fixed renderer arguments, locates the bundled templates and removes `CLOUD_CODER_API_KEY` from child environments. Writer must use these conversions. Report missing tools or unsupported layouts to Chief. Never pass filters, scripts or arbitrary commands to a renderer.

## Word

Default to Markdown with YAML metadata, semantic headings and simple pipe tables. For example, start `report.md` with

```markdown
---
title: Library hours pilot
author: Operations team
date: 2026-12-28
---

# Evening attendance

Staff counted visits at the door.
```

```sh
harness-doc docx report.md report.docx
```

The wrapper runs Pandoc with `--reference-doc` pointing to the bundled `templates/reference.docx` for typography, layout and page numbers. To regenerate a standalone reference, run `harness-doc reference custom-reference.docx`. This invokes only the bundled `docx_helpers.py` via uv with python-docx.

For custom covers, callouts and styled tables, Solo or Worker can use `new_report`, `heading`, `callout` and `styled_table` from the helper in a trusted project script. Writer should hand off any layout that requires custom code.

## PDF

- For layout control, adapt a project copy of `templates/report.typ`. Replace the running title, sample text and data. Run `harness-doc pdf report.typ report.pdf` for Typst compilation.
- For Markdown, run `harness-doc pdf report.md report.pdf`. This uses Pandoc with `--pdf-engine=typst`.
- If Typst is unavailable, Solo or Worker can use local HTML and print CSS with WeasyPrint. Writer should report the missing dependency.

## Verify before delivery

1. Check for exit code zero and a fresh, nonempty file with `ls -l`. Resolve missing fonts, glyphs, images and overflow warnings. Rebuild after changes.
2. Compare titles, values, links, citations and section order with the source. Remove sample content.
3. Optional previews require `pdftoppm` and, for Word, LibreOffice. Run `mkdir -p preview` then `harness-doc preview report.docx preview/page` or `harness-doc preview report.pdf preview/page`. The last argument is a PNG filename prefix.
4. **Optional, vision-only.** If you can actually view the PNGs, inspect page breaks, clipping, tables, contrast and numbering. Text-only models must report visual inspection as unavailable. Generating previews alone gives no evidence of layout quality.
5. Report output paths, checks actually performed and unresolved warnings.
