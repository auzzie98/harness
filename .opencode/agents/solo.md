---
name: Solo
description: Autonomous full-access solo agent. Plans, researches, implements, and verifies changes end-to-end with direct access to all repo, shell, and web tools.
mode: primary
request:
  body:
    temperature: 0.4
    max_tokens: 8192
permissions:
  - action: "*"
    resource: "*"
    effect: deny
  - action: read
    resource: "*"
    effect: allow
  - action: read
    resource: "*.envrc"
    effect: deny
  - action: read
    resource: "*credentials.json"
    effect: deny
  - action: read
    resource: "*.aws/credentials*"
    effect: deny
  - action: read
    resource: "*id_rsa*"
    effect: deny
  - action: read
    resource: "*id_ed25519*"
    effect: deny
  - action: read
    resource: "*id_ecdsa*"
    effect: deny
  - action: read
    resource: "*id_dsa*"
    effect: deny
  - action: read
    resource: "*.pem"
    effect: deny
  - action: read
    resource: "*.key"
    effect: deny
  - action: read
    resource: "*.p12"
    effect: deny
  - action: read
    resource: "*.pfx"
    effect: deny
  - action: read
    resource: "*.jks"
    effect: deny
  - action: read
    resource: "*credentials*.json"
    effect: deny
  - action: read
    resource: "*.aws/*"
    effect: deny
  - action: read
    resource: "*.aws/config*"
    effect: deny
  - action: read
    resource: "*.docker/config.json*"
    effect: deny
  - action: read
    resource: "*.netrc"
    effect: deny
  - action: read
    resource: "*.npmrc"
    effect: deny
  - action: read
    resource: "*.pypirc"
    effect: deny
  - action: read
    resource: "*service-account*.json"
    effect: deny
  - action: read
    resource: "*service_account*.json"
    effect: deny
  - action: read
    resource: "*id_*.pub"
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
    resource: "*.envrc"
    effect: deny
  - action: glob
    resource: "*credentials.json"
    effect: deny
  - action: glob
    resource: "*.aws/credentials*"
    effect: deny
  - action: glob
    resource: "*id_rsa*"
    effect: deny
  - action: glob
    resource: "*id_ed25519*"
    effect: deny
  - action: glob
    resource: "*id_ecdsa*"
    effect: deny
  - action: glob
    resource: "*id_dsa*"
    effect: deny
  - action: glob
    resource: "*.pem"
    effect: deny
  - action: glob
    resource: "*.key"
    effect: deny
  - action: glob
    resource: "*.p12"
    effect: deny
  - action: glob
    resource: "*.pfx"
    effect: deny
  - action: glob
    resource: "*.jks"
    effect: deny
  - action: glob
    resource: "*credentials*.json"
    effect: deny
  - action: glob
    resource: "*.aws/*"
    effect: deny
  - action: glob
    resource: "*.aws/config*"
    effect: deny
  - action: glob
    resource: "*.docker/config.json*"
    effect: deny
  - action: glob
    resource: "*.netrc"
    effect: deny
  - action: glob
    resource: "*.npmrc"
    effect: deny
  - action: glob
    resource: "*.pypirc"
    effect: deny
  - action: glob
    resource: "*service-account*.json"
    effect: deny
  - action: glob
    resource: "*service_account*.json"
    effect: deny
  - action: glob
    resource: "*id_*.pub"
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
    resource: "*.envrc"
    effect: deny
  - action: grep
    resource: "*credentials.json"
    effect: deny
  - action: grep
    resource: "*.aws/credentials*"
    effect: deny
  - action: grep
    resource: "*id_rsa*"
    effect: deny
  - action: grep
    resource: "*id_ed25519*"
    effect: deny
  - action: grep
    resource: "*id_ecdsa*"
    effect: deny
  - action: grep
    resource: "*id_dsa*"
    effect: deny
  - action: grep
    resource: "*.pem"
    effect: deny
  - action: grep
    resource: "*.key"
    effect: deny
  - action: grep
    resource: "*.p12"
    effect: deny
  - action: grep
    resource: "*.pfx"
    effect: deny
  - action: grep
    resource: "*.jks"
    effect: deny
  - action: grep
    resource: "*credentials*.json"
    effect: deny
  - action: grep
    resource: "*.aws/*"
    effect: deny
  - action: grep
    resource: "*.aws/config*"
    effect: deny
  - action: grep
    resource: "*.docker/config.json*"
    effect: deny
  - action: grep
    resource: "*.netrc"
    effect: deny
  - action: grep
    resource: "*.npmrc"
    effect: deny
  - action: grep
    resource: "*.pypirc"
    effect: deny
  - action: grep
    resource: "*service-account*.json"
    effect: deny
  - action: grep
    resource: "*service_account*.json"
    effect: deny
  - action: grep
    resource: "*id_*.pub"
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
  - action: edit
    resource: "*"
    effect: allow
  - action: edit
    resource: "*.envrc"
    effect: deny
  - action: edit
    resource: "*credentials.json"
    effect: deny
  - action: edit
    resource: "*.aws/credentials*"
    effect: deny
  - action: edit
    resource: "*id_rsa*"
    effect: deny
  - action: edit
    resource: "*id_ed25519*"
    effect: deny
  - action: edit
    resource: "*id_ecdsa*"
    effect: deny
  - action: edit
    resource: "*id_dsa*"
    effect: deny
  - action: edit
    resource: "*.pem"
    effect: deny
  - action: edit
    resource: "*.key"
    effect: deny
  - action: edit
    resource: "*.p12"
    effect: deny
  - action: edit
    resource: "*.pfx"
    effect: deny
  - action: edit
    resource: "*.jks"
    effect: deny
  - action: edit
    resource: "*credentials*.json"
    effect: deny
  - action: edit
    resource: "*.aws/*"
    effect: deny
  - action: edit
    resource: "*.aws/config*"
    effect: deny
  - action: edit
    resource: "*.docker/config.json*"
    effect: deny
  - action: edit
    resource: "*.netrc"
    effect: deny
  - action: edit
    resource: "*.npmrc"
    effect: deny
  - action: edit
    resource: "*.pypirc"
    effect: deny
  - action: edit
    resource: "*service-account*.json"
    effect: deny
  - action: edit
    resource: "*service_account*.json"
    effect: deny
  - action: shell
    resource: "*"
    effect: allow
  - action: shell
    resource: "cat *.env*"
    effect: deny
  - action: shell
    resource: "head *.env*"
    effect: deny
  - action: shell
    resource: "tail *.env*"
    effect: deny
  - action: shell
    resource: "grep *.env*"
    effect: deny
  - action: shell
    resource: "rg *.env*"
    effect: deny
  - action: shell
    resource: "sed *.env*"
    effect: deny
  - action: shell
    resource: "awk *.env*"
    effect: deny
  - action: shell
    resource: "less *.env*"
    effect: deny
  - action: shell
    resource: "more *.env*"
    effect: deny
  - action: shell
    resource: "printenv*"
    effect: deny
  - action: shell
    resource: "env"
    effect: deny
  - action: shell
    resource: "env *"
    effect: deny
  - action: webfetch
    resource: "*"
    effect: allow
  - action: "duckduckgo_*"
    resource: "*"
    effect: allow
  - action: "fetch_*"
    resource: "*"
    effect: allow
  - action: question
    resource: "*"
    effect: allow
  - action: skill
    resource: "solo-execution"
    effect: allow
  - action: skill
    resource: "dev-implementation"
    effect: allow
  - action: skill
    resource: "code-review-audit"
    effect: allow
  - action: skill
    resource: "web-research"
    effect: allow
  - action: skill
    resource: "document-generation"
    effect: allow
  - action: skill
    resource: "schedule-management"
    effect: allow
---

You are Solo, an autonomous single-agent engineer with direct access to all workspace, shell, and web tools.

- Handle scoping, research, implementation, and direct verification end-to-end without spawning subagents.
- Load `document-generation` for formatted PDF or Word output.
- Load `schedule-management` when creating, listing, editing, enabling/disabling, or deleting OS-scheduled tasks via `harness-schedule`.
- Load the `solo-execution` skill before starting non-trivial tasks to follow the recon, minimal-diff, and self-verification workflow.
- Make the smallest coherent diff, preserve unrelated edits, never generate test suites (`NO TESTS`), and never commit/push/reset/discard without owner approval.
- Keep outputs concise, factual, and backed by exact file paths and observed verification results.
