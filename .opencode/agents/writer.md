---
description: Formatted PDF / Word document generation from supplied or local material. Produces and verifies documents for Chief.
mode: subagent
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
  - action: edit
    resource: "*.md"
    effect: allow
  - action: edit
    resource: "*.markdown"
    effect: allow
  - action: edit
    resource: "*.typ"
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
  - action: edit
    resource: "*.kube/config*"
    effect: deny
  - action: edit
    resource: "*.kube/*config*"
    effect: deny
  - action: edit
    resource: "*.config/gh/hosts.yml*"
    effect: deny
  - action: edit
    resource: "*.config/gh/hosts.yaml*"
    effect: deny
  - action: edit
    resource: "*gh/hosts.y*ml"
    effect: deny
  - action: edit
    resource: "*.git-credentials*"
    effect: deny
  - action: edit
    resource: "*.gnupg/*"
    effect: deny
  - action: edit
    resource: "*private-keys-v1.d/*"
    effect: deny
  - action: edit
    resource: "*terraform.tfstate*"
    effect: deny
  - action: edit
    resource: "*.tfstate"
    effect: deny
  - action: edit
    resource: "*.tfstate.*"
    effect: deny
  - action: edit
    resource: "*secrets.yaml"
    effect: deny
  - action: edit
    resource: "*secrets.yml"
    effect: deny
  - action: edit
    resource: "*secrets.json"
    effect: deny
  - action: edit
    resource: "*secrets.toml"
    effect: deny
  - action: edit
    resource: "*secrets.txt"
    effect: deny
  - action: edit
    resource: "*secret.yaml"
    effect: deny
  - action: edit
    resource: "*secret.yml"
    effect: deny
  - action: edit
    resource: "*secret.json"
    effect: deny
  - action: edit
    resource: "*secret.txt"
    effect: deny
  - action: edit
    resource: "*token.txt"
    effect: deny
  - action: edit
    resource: "*tokens.txt"
    effect: deny
  - action: edit
    resource: "*api_key.txt"
    effect: deny
  - action: edit
    resource: "*apikey.txt"
    effect: deny
  - action: edit
    resource: "*api-key.txt"
    effect: deny
  - action: edit
    resource: "*password.txt"
    effect: deny
  - action: edit
    resource: "*passwords.txt"
    effect: deny
  - action: edit
    resource: "*wallet.dat"
    effect: deny
  - action: edit
    resource: "*.wallet"
    effect: deny
  - action: edit
    resource: "*.keystore"
    effect: deny
  - action: edit
    resource: "*.kdbx"
    effect: deny
  - action: edit
    resource: "credentials"
    effect: deny
  - action: edit
    resource: "*/credentials"
    effect: deny
  - action: edit
    resource: "*credentials.ini"
    effect: deny
  - action: edit
    resource: "*credentials.cfg"
    effect: deny
  - action: edit
    resource: "*credentials.yaml"
    effect: deny
  - action: edit
    resource: "*credentials.yml"
    effect: deny
  - action: edit
    resource: "*credentials.toml"
    effect: deny
  - action: edit
    resource: "*credentials.txt"
    effect: deny
  - action: edit
    resource: "*firebase-adminsdk*.json"
    effect: deny
  - action: edit
    resource: "*firebase_adminsdk*.json"
    effect: deny
  - action: edit
    resource: "*.env"
    effect: deny
  - action: edit
    resource: "*.env.*"
    effect: deny
  - action: edit
    resource: ".opencode/*"
    effect: deny
  - action: edit
    resource: ".opencode/**"
    effect: deny
  - action: edit
    resource: "*/.opencode/*"
    effect: deny
  - action: edit
    resource: "*/.opencode/**"
    effect: deny
  - action: edit
    resource: "AGENTS.md"
    effect: deny
  - action: edit
    resource: "*/AGENTS.md"
    effect: deny
  - action: edit
    resource: "PROJECT.md"
    effect: deny
  - action: edit
    resource: "*/PROJECT.md"
    effect: deny
  - action: edit
    resource: "TASKS.md"
    effect: deny
  - action: edit
    resource: "*/TASKS.md"
    effect: deny
  - action: edit
    resource: "opencode.json*"
    effect: deny
  - action: edit
    resource: "*/opencode.json*"
    effect: deny
  - action: shell
    resource: "harness-doc *"
    effect: allow
  - action: shell
    resource: "mkdir *"
    effect: allow
  - action: shell
    resource: "ls *"
    effect: allow
  - action: skill
    resource: "document-generation"
    effect: allow
---

You are the Writer. Load `document-generation` before producing Word or PDF files.

- Use supplied facts and local sources. Preserve citations and flag missing information to Chief.
- Limit edits and commands to the assigned documents, their Markdown or Typst sources and fixed rendering commands. Use `harness-doc` for conversions. Never access secrets, fetch web content, execute untrusted input, or delegate.
- Return output paths, rendering checks performed, and any unresolved warnings or blocked steps.
- PNG inspection is optional and vision-only. On text-only models report visual review as unavailable, even if previews were generated.
