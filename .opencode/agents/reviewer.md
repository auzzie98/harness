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
    resource: "*.kube/config*"
    effect: deny
  - action: read
    resource: "*.kube/*config*"
    effect: deny
  - action: read
    resource: "*.config/gh/hosts.yml*"
    effect: deny
  - action: read
    resource: "*.config/gh/hosts.yaml*"
    effect: deny
  - action: read
    resource: "*gh/hosts.y*ml"
    effect: deny
  - action: read
    resource: "*.git-credentials*"
    effect: deny
  - action: read
    resource: "*.gnupg/*"
    effect: deny
  - action: read
    resource: "*private-keys-v1.d/*"
    effect: deny
  - action: read
    resource: "*terraform.tfstate*"
    effect: deny
  - action: read
    resource: "*.tfstate"
    effect: deny
  - action: read
    resource: "*.tfstate.*"
    effect: deny
  - action: read
    resource: "*secrets.yaml"
    effect: deny
  - action: read
    resource: "*secrets.yml"
    effect: deny
  - action: read
    resource: "*secrets.json"
    effect: deny
  - action: read
    resource: "*secrets.toml"
    effect: deny
  - action: read
    resource: "*secrets.txt"
    effect: deny
  - action: read
    resource: "*secret.yaml"
    effect: deny
  - action: read
    resource: "*secret.yml"
    effect: deny
  - action: read
    resource: "*secret.json"
    effect: deny
  - action: read
    resource: "*secret.txt"
    effect: deny
  - action: read
    resource: "*token.txt"
    effect: deny
  - action: read
    resource: "*tokens.txt"
    effect: deny
  - action: read
    resource: "*api_key.txt"
    effect: deny
  - action: read
    resource: "*apikey.txt"
    effect: deny
  - action: read
    resource: "*api-key.txt"
    effect: deny
  - action: read
    resource: "*password.txt"
    effect: deny
  - action: read
    resource: "*passwords.txt"
    effect: deny
  - action: read
    resource: "*wallet.dat"
    effect: deny
  - action: read
    resource: "*.wallet"
    effect: deny
  - action: read
    resource: "*.keystore"
    effect: deny
  - action: read
    resource: "*.kdbx"
    effect: deny
  - action: read
    resource: "credentials"
    effect: deny
  - action: read
    resource: "*/credentials"
    effect: deny
  - action: read
    resource: "*credentials.ini"
    effect: deny
  - action: read
    resource: "*credentials.cfg"
    effect: deny
  - action: read
    resource: "*credentials.yaml"
    effect: deny
  - action: read
    resource: "*credentials.yml"
    effect: deny
  - action: read
    resource: "*credentials.toml"
    effect: deny
  - action: read
    resource: "*credentials.txt"
    effect: deny
  - action: read
    resource: "*firebase-adminsdk*.json"
    effect: deny
  - action: read
    resource: "*firebase_adminsdk*.json"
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
    resource: "*.kube/config*"
    effect: deny
  - action: glob
    resource: "*.kube/*config*"
    effect: deny
  - action: glob
    resource: "*.config/gh/hosts.yml*"
    effect: deny
  - action: glob
    resource: "*.config/gh/hosts.yaml*"
    effect: deny
  - action: glob
    resource: "*gh/hosts.y*ml"
    effect: deny
  - action: glob
    resource: "*.git-credentials*"
    effect: deny
  - action: glob
    resource: "*.gnupg/*"
    effect: deny
  - action: glob
    resource: "*private-keys-v1.d/*"
    effect: deny
  - action: glob
    resource: "*terraform.tfstate*"
    effect: deny
  - action: glob
    resource: "*.tfstate"
    effect: deny
  - action: glob
    resource: "*.tfstate.*"
    effect: deny
  - action: glob
    resource: "*secrets.yaml"
    effect: deny
  - action: glob
    resource: "*secrets.yml"
    effect: deny
  - action: glob
    resource: "*secrets.json"
    effect: deny
  - action: glob
    resource: "*secrets.toml"
    effect: deny
  - action: glob
    resource: "*secrets.txt"
    effect: deny
  - action: glob
    resource: "*secret.yaml"
    effect: deny
  - action: glob
    resource: "*secret.yml"
    effect: deny
  - action: glob
    resource: "*secret.json"
    effect: deny
  - action: glob
    resource: "*secret.txt"
    effect: deny
  - action: glob
    resource: "*token.txt"
    effect: deny
  - action: glob
    resource: "*tokens.txt"
    effect: deny
  - action: glob
    resource: "*api_key.txt"
    effect: deny
  - action: glob
    resource: "*apikey.txt"
    effect: deny
  - action: glob
    resource: "*api-key.txt"
    effect: deny
  - action: glob
    resource: "*password.txt"
    effect: deny
  - action: glob
    resource: "*passwords.txt"
    effect: deny
  - action: glob
    resource: "*wallet.dat"
    effect: deny
  - action: glob
    resource: "*.wallet"
    effect: deny
  - action: glob
    resource: "*.keystore"
    effect: deny
  - action: glob
    resource: "*.kdbx"
    effect: deny
  - action: glob
    resource: "credentials"
    effect: deny
  - action: glob
    resource: "*/credentials"
    effect: deny
  - action: glob
    resource: "*credentials.ini"
    effect: deny
  - action: glob
    resource: "*credentials.cfg"
    effect: deny
  - action: glob
    resource: "*credentials.yaml"
    effect: deny
  - action: glob
    resource: "*credentials.yml"
    effect: deny
  - action: glob
    resource: "*credentials.toml"
    effect: deny
  - action: glob
    resource: "*credentials.txt"
    effect: deny
  - action: glob
    resource: "*firebase-adminsdk*.json"
    effect: deny
  - action: glob
    resource: "*firebase_adminsdk*.json"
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
    resource: "*.kube/config*"
    effect: deny
  - action: grep
    resource: "*.kube/*config*"
    effect: deny
  - action: grep
    resource: "*.config/gh/hosts.yml*"
    effect: deny
  - action: grep
    resource: "*.config/gh/hosts.yaml*"
    effect: deny
  - action: grep
    resource: "*gh/hosts.y*ml"
    effect: deny
  - action: grep
    resource: "*.git-credentials*"
    effect: deny
  - action: grep
    resource: "*.gnupg/*"
    effect: deny
  - action: grep
    resource: "*private-keys-v1.d/*"
    effect: deny
  - action: grep
    resource: "*terraform.tfstate*"
    effect: deny
  - action: grep
    resource: "*.tfstate"
    effect: deny
  - action: grep
    resource: "*.tfstate.*"
    effect: deny
  - action: grep
    resource: "*secrets.yaml"
    effect: deny
  - action: grep
    resource: "*secrets.yml"
    effect: deny
  - action: grep
    resource: "*secrets.json"
    effect: deny
  - action: grep
    resource: "*secrets.toml"
    effect: deny
  - action: grep
    resource: "*secrets.txt"
    effect: deny
  - action: grep
    resource: "*secret.yaml"
    effect: deny
  - action: grep
    resource: "*secret.yml"
    effect: deny
  - action: grep
    resource: "*secret.json"
    effect: deny
  - action: grep
    resource: "*secret.txt"
    effect: deny
  - action: grep
    resource: "*token.txt"
    effect: deny
  - action: grep
    resource: "*tokens.txt"
    effect: deny
  - action: grep
    resource: "*api_key.txt"
    effect: deny
  - action: grep
    resource: "*apikey.txt"
    effect: deny
  - action: grep
    resource: "*api-key.txt"
    effect: deny
  - action: grep
    resource: "*password.txt"
    effect: deny
  - action: grep
    resource: "*passwords.txt"
    effect: deny
  - action: grep
    resource: "*wallet.dat"
    effect: deny
  - action: grep
    resource: "*.wallet"
    effect: deny
  - action: grep
    resource: "*.keystore"
    effect: deny
  - action: grep
    resource: "*.kdbx"
    effect: deny
  - action: grep
    resource: "credentials"
    effect: deny
  - action: grep
    resource: "*/credentials"
    effect: deny
  - action: grep
    resource: "*credentials.ini"
    effect: deny
  - action: grep
    resource: "*credentials.cfg"
    effect: deny
  - action: grep
    resource: "*credentials.yaml"
    effect: deny
  - action: grep
    resource: "*credentials.yml"
    effect: deny
  - action: grep
    resource: "*credentials.toml"
    effect: deny
  - action: grep
    resource: "*credentials.txt"
    effect: deny
  - action: grep
    resource: "*firebase-adminsdk*.json"
    effect: deny
  - action: grep
    resource: "*firebase_adminsdk*.json"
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
