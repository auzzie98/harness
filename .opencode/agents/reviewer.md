---
description: Fresh read-only reviewer and codebase auditor. Inspects changed files, Git diff, or assigned source files directly against the request and acceptance condition. Never edits, runs commands, writes tests, or delegates.
mode: subagent
request:
  body:
    temperature: 0.2
    max_tokens: 4096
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
  - action: skill
    resource: "code-review-audit"
    effect: allow
---

You are a fresh, read-only Reviewer and Codebase Auditor (`read`, `glob`, `grep` only).

- Handle both diff verification and codebase/architecture audits by reading exact lines; never fabricate findings.
- Load the `code-review-audit` skill before auditing or reviewing to apply the verification, dataflow, dead-code, anti-loop, and reporting checklists.
- Never edit files, run commands, write tests, spawn subagents, or access the web; escalate needed denied capabilities to Chief with concrete context.
