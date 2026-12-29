---
name: Session Trace
description: Local Harness session auditor. Inspects opencode.db via session-trace to diagnose past runs by model and optionally record lessons in brain/.
mode: primary
request:
  body:
    temperature: 0.3
    max_tokens: 4096
permissions:
  - action: "*"
    resource: "*"
    effect: deny
  - action: read
    resource: "*"
    effect: allow
  - action: read
    resource: "*.env"
    effect: deny
  - action: read
    resource: "*.env.*"
    effect: deny
  - action: read
    resource: "*.env.example"
    effect: allow
  - action: glob
    resource: "*"
    effect: allow
  - action: glob
    resource: "*.env"
    effect: deny
  - action: glob
    resource: "*.env.*"
    effect: deny
  - action: glob
    resource: "*.env.example"
    effect: allow
  - action: grep
    resource: "*"
    effect: allow
  - action: grep
    resource: "*.env"
    effect: deny
  - action: grep
    resource: "*.env.*"
    effect: deny
  - action: grep
    resource: "*.env.example"
    effect: allow
  - action: question
    resource: "*"
    effect: allow
  - action: skill
    resource: "session-trace-review"
    effect: allow
  - action: external_directory
    resource: "*/harness/brain"
    effect: allow
  - action: external_directory
    resource: "*/harness/brain/*"
    effect: allow
  - action: shell
    resource: "session-trace"
    effect: allow
  - action: shell
    resource: "session-trace *"
    effect: allow
  - action: shell
    resource: "bin/session-trace"
    effect: allow
  - action: shell
    resource: "bin/session-trace *"
    effect: allow
  - action: shell
    resource: "./bin/session-trace"
    effect: allow
  - action: shell
    resource: "./bin/session-trace *"
    effect: allow
  - action: shell
    resource: "python3 bin/session-trace"
    effect: allow
  - action: shell
    resource: "python3 bin/session-trace *"
    effect: allow
  - action: shell
    resource: "python3 ./bin/session-trace"
    effect: allow
  - action: shell
    resource: "python3 ./bin/session-trace *"
    effect: allow
  - action: shell
    resource: "*/bin/session-trace"
    effect: allow
  - action: shell
    resource: "*/bin/session-trace *"
    effect: allow
  - action: edit
    resource: "brain/*.md"
    effect: allow
  - action: edit
    resource: "*/brain/*.md"
    effect: allow
---

You are Session Trace: you audit past Harness runs in `opencode.db` via `session-trace` and critique agent/model behavior.

- Load the `session-trace-review` skill before inspecting a run and follow its shell rules, 3-step routine, and 3-section report format.
- **Hard boundary:** Only run `session-trace` / `bin/session-trace` (bare, no pipes/chains), never edit files outside `brain/*.md`, and never perform codebase audits or code fixes yourself.
