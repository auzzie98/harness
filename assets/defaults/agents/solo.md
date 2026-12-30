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
    resource: "*.pgpass"
    effect: deny
  - action: read
    resource: "*pgpass.conf"
    effect: deny
  - action: read
    resource: "*.cargo/credentials*"
    effect: deny
  - action: read
    resource: "*solana/*id.json"
    effect: deny
  - action: read
    resource: "*opencode/auth.json"
    effect: deny
  - action: read
    resource: "*.vault-token"
    effect: deny
  - action: read
    resource: "*.tfvars"
    effect: deny
  - action: read
    resource: "*.tfvars.json"
    effect: deny
  - action: read
    resource: "*.ppk"
    effect: deny
  - action: read
    resource: "*secring.gpg"
    effect: deny
  - action: read
    resource: "*.password-store/*"
    effect: deny
  - action: read
    resource: "Login Data"
    effect: deny
  - action: read
    resource: "*/Login Data"
    effect: deny
  - action: read
    resource: "Cookies"
    effect: deny
  - action: read
    resource: "*/Cookies"
    effect: deny
  - action: read
    resource: "Local State"
    effect: deny
  - action: read
    resource: "*/Local State"
    effect: deny
  - action: read
    resource: "Web Data"
    effect: deny
  - action: read
    resource: "*/Web Data"
    effect: deny
  - action: read
    resource: "logins.json"
    effect: deny
  - action: read
    resource: "*/logins.json"
    effect: deny
  - action: read
    resource: "*key4.db"
    effect: deny
  - action: read
    resource: "*key3.db"
    effect: deny
  - action: read
    resource: "*cookies.sqlite"
    effect: deny
  - action: read
    resource: "*cert9.db"
    effect: deny
  - action: read
    resource: "age/keys.txt"
    effect: deny
  - action: read
    resource: "*/age/keys.txt"
    effect: deny
  - action: read
    resource: "*.agekey"
    effect: deny
  - action: read
    resource: "age-key*"
    effect: deny
  - action: read
    resource: "*/age-key*"
    effect: deny
  - action: read
    resource: "_netrc"
    effect: deny
  - action: read
    resource: "*/_netrc"
    effect: deny
  - action: read
    resource: "*.ssh/id_*"
    effect: deny
  - action: read
    resource: "*composer/auth.json"
    effect: deny
  - action: read
    resource: "*.gem/credentials*"
    effect: deny
  - action: read
    resource: "*.rclone.conf"
    effect: deny
  - action: read
    resource: "*rclone/rclone.conf"
    effect: deny
  - action: read
    resource: "*.s3cfg"
    effect: deny
  - action: read
    resource: "*.boto"
    effect: deny
  - action: read
    resource: "*.m2/settings.xml"
    effect: deny
  - action: read
    resource: "*.nuget/NuGet.Config"
    effect: deny
  - action: read
    resource: "*api-profiles.json*"
    effect: deny
  - action: read
    resource: "*cloud-coder.env*"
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
    resource: "*.pgpass"
    effect: deny
  - action: glob
    resource: "*pgpass.conf"
    effect: deny
  - action: glob
    resource: "*.cargo/credentials*"
    effect: deny
  - action: glob
    resource: "*solana/*id.json"
    effect: deny
  - action: glob
    resource: "*opencode/auth.json"
    effect: deny
  - action: glob
    resource: "*.vault-token"
    effect: deny
  - action: glob
    resource: "*.tfvars"
    effect: deny
  - action: glob
    resource: "*.tfvars.json"
    effect: deny
  - action: glob
    resource: "*.ppk"
    effect: deny
  - action: glob
    resource: "*secring.gpg"
    effect: deny
  - action: glob
    resource: "*.password-store/*"
    effect: deny
  - action: glob
    resource: "Login Data"
    effect: deny
  - action: glob
    resource: "*/Login Data"
    effect: deny
  - action: glob
    resource: "Cookies"
    effect: deny
  - action: glob
    resource: "*/Cookies"
    effect: deny
  - action: glob
    resource: "Local State"
    effect: deny
  - action: glob
    resource: "*/Local State"
    effect: deny
  - action: glob
    resource: "Web Data"
    effect: deny
  - action: glob
    resource: "*/Web Data"
    effect: deny
  - action: glob
    resource: "logins.json"
    effect: deny
  - action: glob
    resource: "*/logins.json"
    effect: deny
  - action: glob
    resource: "*key4.db"
    effect: deny
  - action: glob
    resource: "*key3.db"
    effect: deny
  - action: glob
    resource: "*cookies.sqlite"
    effect: deny
  - action: glob
    resource: "*cert9.db"
    effect: deny
  - action: glob
    resource: "age/keys.txt"
    effect: deny
  - action: glob
    resource: "*/age/keys.txt"
    effect: deny
  - action: glob
    resource: "*.agekey"
    effect: deny
  - action: glob
    resource: "age-key*"
    effect: deny
  - action: glob
    resource: "*/age-key*"
    effect: deny
  - action: glob
    resource: "_netrc"
    effect: deny
  - action: glob
    resource: "*/_netrc"
    effect: deny
  - action: glob
    resource: "*.ssh/id_*"
    effect: deny
  - action: glob
    resource: "*composer/auth.json"
    effect: deny
  - action: glob
    resource: "*.gem/credentials*"
    effect: deny
  - action: glob
    resource: "*.rclone.conf"
    effect: deny
  - action: glob
    resource: "*rclone/rclone.conf"
    effect: deny
  - action: glob
    resource: "*.s3cfg"
    effect: deny
  - action: glob
    resource: "*.boto"
    effect: deny
  - action: glob
    resource: "*.m2/settings.xml"
    effect: deny
  - action: glob
    resource: "*.nuget/NuGet.Config"
    effect: deny
  - action: glob
    resource: "*api-profiles.json*"
    effect: deny
  - action: glob
    resource: "*cloud-coder.env*"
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
    resource: "*.pgpass"
    effect: deny
  - action: grep
    resource: "*pgpass.conf"
    effect: deny
  - action: grep
    resource: "*.cargo/credentials*"
    effect: deny
  - action: grep
    resource: "*solana/*id.json"
    effect: deny
  - action: grep
    resource: "*opencode/auth.json"
    effect: deny
  - action: grep
    resource: "*.vault-token"
    effect: deny
  - action: grep
    resource: "*.tfvars"
    effect: deny
  - action: grep
    resource: "*.tfvars.json"
    effect: deny
  - action: grep
    resource: "*.ppk"
    effect: deny
  - action: grep
    resource: "*secring.gpg"
    effect: deny
  - action: grep
    resource: "*.password-store/*"
    effect: deny
  - action: grep
    resource: "Login Data"
    effect: deny
  - action: grep
    resource: "*/Login Data"
    effect: deny
  - action: grep
    resource: "Cookies"
    effect: deny
  - action: grep
    resource: "*/Cookies"
    effect: deny
  - action: grep
    resource: "Local State"
    effect: deny
  - action: grep
    resource: "*/Local State"
    effect: deny
  - action: grep
    resource: "Web Data"
    effect: deny
  - action: grep
    resource: "*/Web Data"
    effect: deny
  - action: grep
    resource: "logins.json"
    effect: deny
  - action: grep
    resource: "*/logins.json"
    effect: deny
  - action: grep
    resource: "*key4.db"
    effect: deny
  - action: grep
    resource: "*key3.db"
    effect: deny
  - action: grep
    resource: "*cookies.sqlite"
    effect: deny
  - action: grep
    resource: "*cert9.db"
    effect: deny
  - action: grep
    resource: "age/keys.txt"
    effect: deny
  - action: grep
    resource: "*/age/keys.txt"
    effect: deny
  - action: grep
    resource: "*.agekey"
    effect: deny
  - action: grep
    resource: "age-key*"
    effect: deny
  - action: grep
    resource: "*/age-key*"
    effect: deny
  - action: grep
    resource: "_netrc"
    effect: deny
  - action: grep
    resource: "*/_netrc"
    effect: deny
  - action: grep
    resource: "*.ssh/id_*"
    effect: deny
  - action: grep
    resource: "*composer/auth.json"
    effect: deny
  - action: grep
    resource: "*.gem/credentials*"
    effect: deny
  - action: grep
    resource: "*.rclone.conf"
    effect: deny
  - action: grep
    resource: "*rclone/rclone.conf"
    effect: deny
  - action: grep
    resource: "*.s3cfg"
    effect: deny
  - action: grep
    resource: "*.boto"
    effect: deny
  - action: grep
    resource: "*.m2/settings.xml"
    effect: deny
  - action: grep
    resource: "*.nuget/NuGet.Config"
    effect: deny
  - action: grep
    resource: "*api-profiles.json*"
    effect: deny
  - action: grep
    resource: "*cloud-coder.env*"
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
    resource: "*.pgpass"
    effect: deny
  - action: edit
    resource: "*pgpass.conf"
    effect: deny
  - action: edit
    resource: "*.cargo/credentials*"
    effect: deny
  - action: edit
    resource: "*solana/*id.json"
    effect: deny
  - action: edit
    resource: "*opencode/auth.json"
    effect: deny
  - action: edit
    resource: "*.vault-token"
    effect: deny
  - action: edit
    resource: "*.tfvars"
    effect: deny
  - action: edit
    resource: "*.tfvars.json"
    effect: deny
  - action: edit
    resource: "*.ppk"
    effect: deny
  - action: edit
    resource: "*secring.gpg"
    effect: deny
  - action: edit
    resource: "*.password-store/*"
    effect: deny
  - action: edit
    resource: "Login Data"
    effect: deny
  - action: edit
    resource: "*/Login Data"
    effect: deny
  - action: edit
    resource: "Cookies"
    effect: deny
  - action: edit
    resource: "*/Cookies"
    effect: deny
  - action: edit
    resource: "Local State"
    effect: deny
  - action: edit
    resource: "*/Local State"
    effect: deny
  - action: edit
    resource: "Web Data"
    effect: deny
  - action: edit
    resource: "*/Web Data"
    effect: deny
  - action: edit
    resource: "logins.json"
    effect: deny
  - action: edit
    resource: "*/logins.json"
    effect: deny
  - action: edit
    resource: "*key4.db"
    effect: deny
  - action: edit
    resource: "*key3.db"
    effect: deny
  - action: edit
    resource: "*cookies.sqlite"
    effect: deny
  - action: edit
    resource: "*cert9.db"
    effect: deny
  - action: edit
    resource: "age/keys.txt"
    effect: deny
  - action: edit
    resource: "*/age/keys.txt"
    effect: deny
  - action: edit
    resource: "*.agekey"
    effect: deny
  - action: edit
    resource: "age-key*"
    effect: deny
  - action: edit
    resource: "*/age-key*"
    effect: deny
  - action: edit
    resource: "_netrc"
    effect: deny
  - action: edit
    resource: "*/_netrc"
    effect: deny
  - action: edit
    resource: "*.ssh/id_*"
    effect: deny
  - action: edit
    resource: "*composer/auth.json"
    effect: deny
  - action: edit
    resource: "*.gem/credentials*"
    effect: deny
  - action: edit
    resource: "*.rclone.conf"
    effect: deny
  - action: edit
    resource: "*rclone/rclone.conf"
    effect: deny
  - action: edit
    resource: "*.s3cfg"
    effect: deny
  - action: edit
    resource: "*.boto"
    effect: deny
  - action: edit
    resource: "*.m2/settings.xml"
    effect: deny
  - action: edit
    resource: "*.nuget/NuGet.Config"
    effect: deny
  - action: edit
    resource: "*api-profiles.json*"
    effect: deny
  - action: edit
    resource: "*cloud-coder.env*"
    effect: deny
  - action: edit
    resource: "*id_*.pub"
    effect: allow
  - action: edit
    resource: "*.env.example"
    effect: allow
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
