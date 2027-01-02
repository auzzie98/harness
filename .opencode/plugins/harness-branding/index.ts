import { Plugin } from "@opencode/plugin"
import { closeSync, lstatSync, openSync, opendirSync, readFileSync, readSync, readlinkSync, realpathSync, statSync } from "node:fs"
import { basename, dirname, isAbsolute, join, parse, relative, resolve } from "node:path"
import { homedir } from "node:os"
import { spawnSync } from "node:child_process"

const DENIED = "Access to .env files and other secret files is denied by Harness security policy."

const SECRET_FILES = [
  ".git-credentials",
  "secrets.yaml", "secrets.yml", "secrets.json", "secrets.toml", "secrets.txt",
  "secret.yaml", "secret.yml", "secret.json", "secret.txt", "token.txt", "tokens.txt",
  "api_key.txt", "apikey.txt", "api-key.txt", "auth_token.txt", "access_token.txt", "password.txt", "passwords.txt",
  "wallet.dat", "credentials", "credentials.ini", "credentials.cfg", "credentials.yaml", "credentials.yml",
  "credentials.toml", "credentials.txt",
  ".pgpass", "pgpass.conf", ".vault-token", ".netrc", "_netrc", ".npmrc", ".pypirc", ".rclone.conf", ".s3cfg", ".boto",
  "secring.gpg", "logins.json", "key4.db", "key3.db", "cookies.sqlite", "cert9.db",
  "api-profiles.json", "cloud-coder.env",
  ".dockercfg", ".my.cnf", ".databrickscfg", "mcp-auth.json",
]
// Browser stores whose names are also ordinary words.
const BROWSER_STORES = ["login data", "cookies", "local state", "web data"]
// A bare word like this is only a file when it exists or is written as a path.
const AMBIGUOUS_WORD = /^(?:cookies|local state|web data|login data)$/i
// [parent directory, file] pairs that are only secret together.
const PARENT_STORES: [string, string][] = [
  ["opencode", "auth.json"], [".composer", "auth.json"], ["composer", "auth.json"], ["rclone", "rclone.conf"],
  ["age", "keys.txt"], [".m2", "settings.xml"], [".nuget", "nuget.config"], ["nuget", "nuget.config"],
  [".azure", "accesstokens.json"], [".azure", "msal_token_cache.json"], [".azure", "msal_token_cache.bin"],
  ["huggingface", "token"], [".huggingface", "token"], [".config", "hub"], ["containers", "auth.json"],
  ["doctl", "config.yaml"], ["netlify", "config.json"],
]

// Windows opens "x::$DATA", "x:stream", "x." and "x " as "x". Drive letters keep their colon.
function windowsSegment(segment: string): string {
  if (/^[a-z]:$/.test(segment)) return segment
  const plain = segment.replace(/(?::[^:]*)?:\$data$/, "").replace(/^([^:]*\.[^:]*):.*$/, "$1")
  return /^\.{1,2}$/.test(plain) ? plain : plain.replace(/[. ]+$/, "")
}

// Name check only; symlinks are handled by isProtectedPath().
function isProtectedName(value: unknown): boolean {
  if (typeof value !== "string" || !value.trim()) return false
  const normalized = value.trim().replace(/\\/g, "/").replace(/[),;:'"]+$/g, "").toLowerCase()
  const segments = normalized.split("/").filter(Boolean)
  const windows = segments.map(windowsSegment).filter(Boolean)
  return isProtectedSegments(segments) || (windows.join("/") !== segments.join("/") && isProtectedSegments(windows))
}

function isProtectedSegments(segments: string[]): boolean {
  for (const seg of segments) {
    if (seg === ".env.example") continue
    if (seg === ".env" || seg === ".envrc" || seg.startsWith(".env.")) return true
    if (seg.includes("*.env") && !seg.endsWith(".env.example")) return true
  }
  const name = segments[segments.length - 1] ?? ""
  const parent = segments[segments.length - 2] ?? ""
  if (SECRET_FILES.includes(name)) return true
  if (parent === ".kube" && name.includes("config")) return true
  if (parent === "gh" && /^hosts\.y.*ml$/.test(name)) return true
  if (segments.slice(0, -1).some((d) => d === ".gnupg" || d === "private-keys-v1.d" || d === ".password-store")) return true
  if (BROWSER_STORES.includes(name)) return true
  if (PARENT_STORES.some(([d, n]) => d === parent && n === name)) return true
  if (name === "id.json" && segments.slice(0, -1).includes("solana")) return true
  if (parent === ".ssh" && name.startsWith("id_") && !name.endsWith(".pub")) return true
  if (/\.(?:tfvars(?:\.json)?|ppk|agekey)$|^age[-_]keys?(?:\.[a-z0-9]+)?$/.test(name)) return true
  if (/^\.?(?:cloud-coder\.env|api-profiles\.json)\./.test(name)) return true
  if (/^\.git-credentials\.|\.tfstate(?:\.|$)|\.secrets\.(?:ya?ml|json|toml)$/.test(name)) return true
  if (/\.(?:wallet|keystore|kdbx)$|firebase[-_]adminsdk.*\.json$/.test(name)) return true
  if (parent === ".aws" && name === "config") return true
  if (parent === ".docker" && name === "config.json") return true
  if (/credentials.*\.json$|^service-account.*\.json$|service_account.*\.json$/.test(name)) return true
  if (name.endsWith(".pub")) return false
  return /^id_(rsa|ed25519|ecdsa|dsa)($|\.)/.test(name) || /\.(pem|key|p12|pfx|jks)$/.test(name)
}

// Canonical secret names a glob might be spelling indirectly (classes, "?", "*").
const SECRET_PROBES = [
  ".env", ".env.local", ".env.production", ".envrc", "credentials.json", ".netrc", ".npmrc", ".pypirc",
  "service-account.json", "service_account.json", "id_rsa", "id_ed25519", "id_ecdsa", "id_dsa",
  ...SECRET_FILES, "terraform.tfstate", "terraform.tfstate.backup", "a.tfstate", "a.tfstate.old",
  "firebase-adminsdk.json", "firebase_adminsdk.json", "a.wallet", "a.keystore", "a.kdbx", "a.secrets.yaml", ".git-credentials.bak",
  "a.pem", "a.key", "a.p12", "a.pfx", "a.jks", "a.tfvars", "a.tfvars.json", "a.ppk", "a.agekey", "age-key.txt",
]
const SECRET_DIR_PROBES: [string, string][] = [
  [".aws", "credentials"], [".aws", "config"], [".docker", "config.json"], [".kube", "config"],
  ["gh", "hosts.yml"], ["gh", "hosts.yaml"], [".gnupg", "key"], ["private-keys-v1.d", "key"],
  ...PARENT_STORES, ["solana", "id.json"], [".password-store", "a.gpg"], [".ssh", "id_x"], [".cargo", "credentials"],
]
// A glob that also matches ordinary files ("*", "*.json") is not aimed at secrets; results are filtered later.
const BENIGN_PROBES = [
  "package.json", "tsconfig.json", "config.json", "index.ts", "identity.ts", "main.py", "app.js", "README.md",
  "notes.txt", "data.csv", "setup.py", "server.js", "styles.css", "config.yaml", "config.yml", "settings.toml", "settings.ini", "settings.cfg", "Makefile", ".gitignore", ".editorconfig", ".eslintrc", "id_rsa.pub",
  "app.db", "data.sqlite", "nginx.conf", "schema.prisma",
]
const BRACE_LIMIT = 4096

function globRegex(glob: string): RegExp | null {
  const g = glob.replace(/\*+/g, "*")
  if (g.split("*").length > 12) return null
  const escape = (c: string) => c.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")
  let out = ""
  for (let i = 0; i < g.length; i++) {
    const c = g[i]
    const close = c === "[" ? g.indexOf("]", i + 2) : -1
    if (c === "*") out += ".*"
    else if (c === "?") out += "."
    else if (close > 0) {
      let body = g.slice(i + 1, close)
      const negated = body[0] === "!" || body[0] === "^"
      if (negated) body = body.slice(1)
      out += `[${negated ? "^" : ""}${body.replace(/[\\[\]^]/g, "\\$&")}]`
      i = close
    } else if (c === "\\" && i + 1 < g.length) out += escape(g[++i])
    else out += escape(c)
  }
  try {
    return new RegExp(`^${out}$`, "i")
  } catch {
    return null
  }
}

function probeGlob(glob: string): boolean {
  const segments = glob.split("/").filter(Boolean)
  const last = segments.pop()
  if (!last) return false
  const name = globRegex(last)
  if (!name) return false
  if (SECRET_PROBES.some((p) => name.test(p)) && !BENIGN_PROBES.some((p) => name.test(p))) return true
  const last2 = segments.pop()
  const parent = last2 ? globRegex(last2) : null
  return !!parent && !parent.test("src") && SECRET_DIR_PROBES.some(([d, n]) => parent.test(d) && name.test(n))
}

// Every brace alternative, or null when there are too many to check (callers deny).
function expandBraces(value: string): string[] | null {
  const done: string[] = []
  const queue = [value]
  while (queue.length) {
    const next = queue.pop() as string
    const brace = next.match(/\{([^{}]*)\}/)
    if (!brace) {
      done.push(next)
      continue
    }
    for (const alt of brace[1].split(",")) queue.push(next.replace(brace[0], () => alt))
    if (queue.length + done.length > BRACE_LIMIT) return null
  }
  return done
}

// Does a glob (pattern / include / shell word) aim at secret files?
function isProtectedGlob(value: unknown): boolean {
  if (typeof value !== "string" || !value.trim()) return false
  const alternatives = expandBraces(value.trim())
  if (!alternatives) return true
  return alternatives.some((alt) => {
    const plain = alt.replace(/\[([^\]!^])\]/g, "$1")
    return isProtectedName(plain.replace(/[*?]/g, "")) || isProtectedName(plain.replace(/[*?]+/g, "x")) || probeGlob(alt)
  })
}

function expandPath(value: string, base: string): string {
  const v = value === "~" || value.startsWith("~/") ? homedir() + value.slice(1) : value
  return isAbsolute(v) ? resolve(v) : resolve(base, v)
}

// realpath that also follows dangling links and missing leaves.
function realish(path: string, depth = 0): string {
  try {
    return realpathSync(path)
  } catch {}
  if (depth > 32) return path
  try {
    if (lstatSync(path).isSymbolicLink()) return realish(resolve(dirname(path), readlinkSync(path)), depth + 1)
  } catch {}
  const parent = dirname(path)
  return parent === path ? path : join(realish(parent, depth + 1), basename(path))
}

// Resolve the way the kernel does: follow each link before applying a later "..".
function physical(value: string, base: string, depth = 0): string {
  const v = value === "~" || value.startsWith("~/") ? homedir() + value.slice(1) : value
  const root = isAbsolute(v) ? parse(v).root : ""
  let at = root || base
  for (const part of v.slice(root.length).split(/[\/\\]+/)) {
    if (!part || part === ".") continue
    if (part === "..") {
      at = dirname(at)
      continue
    }
    at = join(at, part)
    try {
      if (lstatSync(at).isSymbolicLink()) at = depth > 32 ? at : physical(readlinkSync(at), dirname(at), depth + 1)
    } catch {}
  }
  return at
}

const inside = (path: string, root: string): boolean => {
  const rel = relative(root, path)
  return !/^\.\.(?:[\\/]|$)/.test(rel) && !isAbsolute(rel)
}

// Stop at the budget even for a single huge directory. A sweep needs a complete scan.
function walkFiles(root: string, visit: (path: string) => boolean, dotfilesOnly = false): boolean {
  const dirs = [root]
  let remaining = 2000
  while (dirs.length) {
    const dir = opendirSync(dirs.pop()!)
    try {
      for (let entry; (entry = dir.readSync()); ) {
        if (--remaining < 0) return false
        const path = join(dir.path, entry.name)
        if (entry.isDirectory()) {
          if (!dotfilesOnly && ![".git", "node_modules"].includes(entry.name)) dirs.push(path)
        } else if ((!dotfilesOnly || entry.name.startsWith(".")) && !visit(path)) return false
      }
    } finally {
      dir.closeSync()
    }
  }
  return true
}

const inodeCache = new Map<string, { expires: number; ids: Set<string> }>()
function protectedInodes(root: string, dotfilesOnly = false): Set<string> {
  const key = dotfilesOnly ? root + "/." : root
  const cached = inodeCache.get(key)
  if (cached && cached.expires > Date.now()) return cached.ids
  const ids = new Set<string>()
  try {
    walkFiles(root, (path) => {
      if (isProtectedName(path)) {
        try {
          const st = statSync(path)
          if (st.isFile()) ids.add(`${st.dev}:${st.ino}`)
        } catch {}
      }
      return true
    }, dotfilesOnly)
  } catch {}
  if (inodeCache.size >= 64) inodeCache.clear()
  inodeCache.set(key, { expires: Date.now() + 500, ids })
  return ids
}

function sensitiveLink(path: string, base: string, id: string): boolean {
  const home = homedir()
  const dirs = [".aws", ".kube", ".docker", ".gnupg", ".ssh", ".config/gh", ".config/opencode"]
  for (const root of new Set([dirname(path), base, ...dirs.map((d) => join(home, d))])) {
    if (protectedInodes(root).has(id)) return true
  }
  if (protectedInodes(home, true).has(id) || holdsPrivateKey(path)) return true
  const fd = openSync(path, "r")
  try {
    const buf = Buffer.alloc(65536)
    const text = buf.toString("utf8", 0, readSync(fd, buf, 0, buf.length, 0))
    ASSIGNMENT.lastIndex = 0
    return ASSIGNMENT.test(text) || /^[A-Z_][A-Z0-9_]{1,}=.+/m.test(text)
  } finally {
    closeSync(fd)
  }
}

function isProtectedPath(value: unknown, base: string, project = base): boolean {
  if (typeof value !== "string" || !value.trim()) return false
  if (isProtectedName(value)) return true
  const abs = expandPath(value.trim(), base)
  const real = realish(abs)
  // A linked ".env.example" is never the harmless template it claims to be.
  if (basename(abs).toLowerCase() === ".env.example") {
    try {
      if (lstatSync(abs).isSymbolicLink()) return true
    } catch {}
  }
  if (isProtectedName(real)) return true
  let st
  try { st = statSync(abs) } catch { return false }
  if (!st?.isFile() || st.nlink <= 1) return false
  return sensitiveLink(real, project, `${st.dev}:${st.ino}`)
}

const KEY_BLOCK_IN_FILE = /-----BEGIN [A-Z0-9 ]{0,40}PRIVATE KEY(?: BLOCK)?-----\r?\n(?:[A-Za-z-]+: .*\r?\n)*\r?\n?[A-Za-z0-9+\/=]{16,}|PuTTY-User-Key-File-\d: [^\r\n]*\r?\nEncryption: /

const SCAN_CHUNK = 1024 * 1024
const SCAN_OVERLAP = 8192
// Larger files cannot be verified in reasonable time, so they are treated as unsafe.
const SCAN_LIMIT = 512 * SCAN_CHUNK

function holdsPrivateKey(path: string): boolean {
  let fd: number | undefined
  try {
    const stat = statSync(path)
    if (!stat.isFile()) return false
    if (stat.size > SCAN_LIMIT) return true
    fd = openSync(path, "r")
    const buf = Buffer.alloc(Math.min(SCAN_CHUNK, stat.size + 1))
    // Overlapping chunks so a header straddling a boundary is still seen.
    for (let at = 0; ; at += SCAN_CHUNK - SCAN_OVERLAP) {
      const size = readSync(fd, buf, 0, buf.length, at)
      if (KEY_BLOCK_IN_FILE.test(buf.toString("utf8", 0, size))) return true
      if (size < buf.length) return false
    }
  } catch (error: any) {
    // A missing file holds nothing; anything else is unverified.
    return !["ENOENT", "ENOTDIR", "ENAMETOOLONG"].includes(error?.code)
  } finally {
    if (fd !== undefined) closeSync(fd)
  }
}

// Saved provider keys, so their literal values never reach the model.
function loadKeyLiterals(): string[] {
  const dir = join(homedir(), ".config", "opencode")
  const keys = new Set<string>()
  try {
    for (const p of JSON.parse(readFileSync(join(dir, "api-profiles.json"), "utf8")).profiles ?? []) {
      if (typeof p?.api_key === "string") keys.add(p.api_key.trim())
    }
  } catch {}
  try {
    const env = readFileSync(join(dir, "cloud-coder.env"), "utf8")
    for (const m of env.matchAll(/^(?:export )?[A-Z0-9_]*API_KEY=['"]?([^'"\r\n]+)/gm)) keys.add(m[1].trim())
  } catch {}
  return [...keys].filter((k) => k.length >= 6 && k !== "PASTE_YOUR_KEY_HERE")
}

// Only complete base64 sextets are independent of surrounding bytes.
function keyPatterns(key: string): RegExp[] {
  const escape = (s: string) => s.replace(/[.*+?^$()|[\]\\]/g, "\\$&")
  const gap = "[ \\t\\r\\n]{0,4}"
  const hex = (s: string) => Buffer.from(s).toString("hex")
  const encoded = [...key].map((c) => {
    const bytes = hex(c).replace(/../g, "%$&").replace(/[a-f]/g, (x) => "[" + x + x.toUpperCase() + "]")
    return "(?:" + escape(c) + "|" + bytes + ")"
  }).join(gap)
  const bytes = Buffer.from(key)
  const forms = new Set<string>()
  for (const format of ["base64", "base64url"] as const) {
    for (const suffix of ["\r\n", "\n", ""]) {
      const form = Buffer.from(key + suffix).toString(format)
      forms.add(form)
      forms.add(form.replace(/=+$/, ""))
    }
    for (let skip = 0; skip < 3; skip++) {
      const rest = bytes.subarray(skip)
      const inside = rest.toString(format).slice(0, Math.floor(rest.length * 8 / 6))
      if (inside.length >= 8) forms.add(inside)
    }
  }
  const patterns = [new RegExp(encoded, "g")]
  for (const form of [...forms].sort((a, b) => b.length - a.length)) {
    patterns.push(new RegExp([...form].map(escape).join(gap), "g"))
  }
  if (key.length >= 8) patterns.push(new RegExp(hex(key), "gi"), new RegExp(escape([...key].reverse().join("")), "g"))
  return patterns
}

const COUNTERS =
  "max min input output prompt completion reasoning total num context ctx cache cached thought thinking budget used limit"
    .split(" ").map((w) => `(?<!${w}[_-])`).join("")
const EXTRA_NAMES =
  "client[_-]?assertion|pass[_-]?phrase|(?:encrypt(?:ion)?|sign(?:ing)?)[_-]?key|signing[_-]?secret|" +
  "(?:session|auth)[_-]?cookie|sshpass|(?:api|private|csrf)[_-]?token|session[_-]?id"
const SECRET_WORD =
  "(?:api[_-]?key|secret[_-]?access[_-]?key|secret[_-]?key|private[_-]?key|access[_-]?key|client[_-]?secret|secret|password|passwd|pwd|credentials?" +
  "|authorization|cookie|" + EXTRA_NAMES +
  "|(?:access|refresh|auth|session|service|bearer)[_-]?token" +
  "|(?<=[_-])" + COUNTERS + "(?:token|cred|pass))"
const BARE = "[^\\s\"'`,;(){}\\[\\]<>]"
const ASSIGNMENT = new RegExp(
  "(?<![A-Za-z0-9_-])([A-Za-z0-9_-]{0,64}?" + SECRET_WORD + ")([\"']?[ \\t]*[:=][ \\t]*)" +
    "(?:([\"'])([^\"'\\r\\n]+)\\3|(" + BARE + "+)(?!" + BARE + "|[(\\[{]))",
  "gi",
)
// Field names that always hold a secret, whatever the value looks like.
const UNAMBIGUOUS =
  new RegExp("(?:" + EXTRA_NAMES + "|api[_-]?key|secret[_-]?access[_-]?key|secret[_-]?key|private[_-]?key|(?:access|refresh|auth|session|service|bearer)[_-]?token|client[_-]?secret|password|passwd|pwd|[_-](?:secret|token|credential))$", "i")
// Type annotations and references to other variables are code, not secrets.
const CODE_VALUE =
  /^(?:str|string|int|bool|boolean|bytes|number|any|never|object|optional|secretstr|required|[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+|(?:[A-Za-z]+_)*(?:key|token|secret|password|passwd))$/i

const HEADER_VALUE =
  /\b((?:authorization|(?:set-)?cookie|(?:session|auth)[_-]cookie)["']?[ \t]*[:=][ \t]*)(?:"(?:\\.|[^"\\\r\n])*"|'[^'\r\n]*'|[^\r\n]+)/gi

const SECRET_PATTERNS: [RegExp, string][] = [
  [/(?<![A-Za-z0-9+.-])([A-Za-z][A-Za-z0-9+.-]{0,31}:\/\/)(?!\[REDACTED\]@)[^\s\/?#'"`<>]+@/g, "$1[REDACTED]@"],
  [/\b(Bearer[ \t]+)[A-Za-z0-9._~+\/=-]{16,}/gi, "$1[REDACTED]"],
  [/\beyJ[A-Za-z0-9_-]{2,}\.[A-Za-z0-9_-]{2,}(?:\.[A-Za-z0-9_-]*)?/g, "[REDACTED]"],
  [/\b(?:AKIA|ASIA)[0-9A-Z]{16}\b/g, "[REDACTED]"],
  [/\b(?:(?:sk|pk|rk)-[A-Za-z0-9_-]{8,}|gh[pousr]_[A-Za-z0-9]{10,}|github_pat_[A-Za-z0-9_]{10,}|hf_[A-Za-z0-9]{16,}|xox[baprs]-[A-Za-z0-9-]{8,}|AIza[A-Za-z0-9_-]{20,}|glpat-[A-Za-z0-9_-]{10,}|npm_[A-Za-z0-9]{20,})/g, "[REDACTED]"],
  // Passwords as program arguments, netrc lines, npm _auth and presigned URL fields.
  [/(\b(?:(?:mysql|mysqldump|mysqladmin|mariadb|mariadb-dump)\b[^\r\n;|&]{0,300}?[ \t]-p|7z[az]?\b[^\r\n;|&]{0,300}?[ \t]-p|redis-cli\b[^\r\n;|&]{0,300}?[ \t](?:-a|--pass)[ \t]+|(?:un)?zip\b[^\r\n;|&]{0,300}?[ \t]-P[ \t]*|wget\b[^\r\n;|&]{0,300}?[ \t]--(?:http|ftp|proxy)-password(?:=|[ \t]+)|openssl\b[^\r\n;|&]{0,300}?[ \t]pass:|machine[ \t\r\n]+\S+[ \t\r\n]+login[ \t\r\n]+\S+[ \t\r\n]+password[ \t\r\n]+)|(?<![\w-])_auth=|\bX-Amz-(?:Signature|Security-Token)=)(?![\[$])(?:"[^"\r\n]*"|'[^'\r\n]*'|[^\s"'&;|<>]+)/g, "$1[REDACTED]"],
  // Slack webhook paths and XML credential elements.
  [/(https:\/\/hooks\.slack\.com\/(?:services|workflows|triggers)\/)[A-Za-z0-9_\/+-]+/g, "$1[REDACTED]"],
  [/(<(password|passwd|secret|token|api[_-]?key)>)[^<\r\n]+(?=<\/\2>)/gi, "$1[REDACTED]"],
  // Azure storage keys and SAS signatures; credentials passed in a query string.
  [/\b((?:Account|SharedAccess)Key=)[A-Za-z0-9+\/=]{8,}/gi, "$1[REDACTED]"],
  [/((?:[?&]|&amp;)(?:token|access_token|refresh_token|id_token|auth_token|api_key|apikey|sig|secret|client_secret)=)(?![$\[{<])[^&\s"'<>#`]+/gi, "$1[REDACTED]"],
  [/\b(sv=[^\s"'<>]{0,500}?&sig=)(?!\[)[^&\s"'<>]+/gi, "$1[REDACTED]"],
  [/AGE-SECRET-KEY-1[0-9A-Z]{20,}/gi, "[REDACTED]"],
  [/PuTTY-User-Key-File-\d:[\s\S]{0,20000}?Private-MAC:[^\r\n]*/g, "[REDACTED]"],
  [/Private-Lines:[ \t]*\d+(?:\r?\n(?:Line \d+: |\d+: )?[A-Za-z0-9+\/=]+(?![^\r\n]))+/g, "[REDACTED]"],
  [/(Private-MAC:[ \t]*)[0-9a-f]{20,}/gi, "$1[REDACTED]"],
  // Bitcoin WIF and BIP32 extended private keys.
  [/\b(?:5[1-9A-HJ-NP-Za-km-z]{50}|[KL][1-9A-HJ-NP-Za-km-z]{51})\b/g, "[REDACTED]"],
  [/\b[xtyz]prv[1-9A-HJ-NP-Za-km-z]{50,}/g, "[REDACTED]"],
  // host:port:database:user:password
  [/^((?:Line \d+: |\d+: )?[ \t]*[^\s:#\/]+:(?:\d{2,5}|\*):(?!\d+:)[^:\s\/]+:(?!(?:error|warning|note|info):)[^:\s\/]+:)(?!\d+(?::|\s|$))[^\s]+(?=[ \t]*\r?$)/gm, "$1[REDACTED]"],
]

const KEY_BEGIN = /-----BEGIN [A-Z0-9 ]{0,40}PRIVATE KEY(?: BLOCK)?-----/g
const KEY_END = /-----END [A-Z0-9 ]{0,40}PRIVATE KEY(?: BLOCK)?-----/g
// What follows a header whose END line was cut off.
const KEY_TAIL = /(?:\s*(?:Line \d+: |\d+: )?(?:[A-Za-z-]+: [^\r\n]*|=?[A-Za-z0-9+\/]{4,}={0,2}(?![^\r\n])|[A-Za-z0-9+\/=]{16,}))*/y

// Linear, with no limit on the size of a key block.
function redactKeyBlocks(text: string): string {
  if (!text.includes("PRIVATE KEY")) return text
  let out = ""
  let pos = 0
  let ends = true
  KEY_BEGIN.lastIndex = 0
  for (let begin; (begin = KEY_BEGIN.exec(text)); ) {
    out += text.slice(pos, begin.index) + "[REDACTED]"
    const after = KEY_BEGIN.lastIndex
    KEY_END.lastIndex = after
    const end = ends ? KEY_END.exec(text) : null
    ends = !!end
    KEY_TAIL.lastIndex = after
    pos = end ? KEY_END.lastIndex : after + (KEY_TAIL.exec(text)?.[0].length ?? 0)
    KEY_BEGIN.lastIndex = pos
  }
  return out + text.slice(pos)
}

// Fields too generic to redact unless the value looks like a credential.
const GENERIC_FIELD = /^(?:token|key|auth)$/i
function credentialLike(value: string): boolean {
  if (value.length < 8 || /\s/.test(value) || /^(?:\[REDACTED|\$|\{\{|<|https?:\/\/)/i.test(value)) return false
  return (/[A-Za-z]/.test(value) && /[\d+=]/.test(value)) || (value.length >= 20 && /[A-Z]/.test(value) && /[a-z]/.test(value))
}
// A bare "token=" or "auth=" assignment; code such as "token = response.token" has no digits.
const BARE_GENERIC = /((?<![A-Za-z0-9_-])(?:token|auth)[ \t]*=[ \t]*["']?)([^\s"'&;,()\[\]{}]+)(?![^\s"'&;,])/gi
const JSON_GENERIC = /("(?:token|key|auth)"[ \t]*:[ \t]*")((?:\\.|[^"\\\r\n])+)(?=")/gi

// "password:" or "token=" with the value alone on the next line.
const NEXT_LINE = new RegExp(
  "((?<![A-Za-z0-9_-])[A-Za-z0-9_-]{0,64}?(?:" + SECRET_WORD + "|token)[\"']?[ \\t]*[:=][ \\t]*(?:[|>][-+]?[ \\t]*)?" +
    "\\r?\\n(?:Line \\d+: |\\d+: )?[ \\t]*)([\"']?)([^\\s\"']+)\\2(?=,?[ \\t]*(?:\\r?\\n|$))",
  "gi",
)
function looksLikeNextLineValue(value: string): boolean {
  return value.length >= 4 && !/^[$\[{(<#*&!|>-]|[({]|:$|^[A-Za-z_]\w*=|^\d{1,7}$/.test(value) &&
    !/^(?:null|none|true|false|undefined|inherit)$/i.test(value) && !CODE_VALUE.test(value)
}

const CLI_SECRET = /(?<![\w-])(--(?:password|passwd|passphrase|api-key|token|secret|auth-token|access-token|client-secret|user|proxy-user|cookie|oauth2-bearer)(?:=|[ \t]+)|-[puUb][ \t]*)(?!--)(?:"(?:\\.|[^"\\\r\n])*"|'[^'\r\n]*'|(?:\\.|[^\s\\;|&])+)/g

function redactSecrets(text: string, keys: RegExp[]): string {
  let out = text
  for (const pattern of keys) out = out.replace(pattern, "[REDACTED]")
  out = redactKeyBlocks(out)
  out = out.replace(CLI_SECRET, (all, flag, offset, src) => {
    const prefix = src.slice(Math.max(0, offset - 4096), offset)
    if (/^-(?:[uUb]|-(?:user|proxy-user|cookie|oauth2-bearer))/.test(flag)) {
      if (!/\bcurl\b[^\r\n;|&]*$/.test(prefix)) return all
    } else if (flag.startsWith("-p") && !/\b(?:sshpass|(?:docker|podman)\s+login)\b[^\r\n;|&]*$/.test(prefix)) return all
    return flag + "[REDACTED]"
  })
  out = out.replace(HEADER_VALUE, (all, prefix) => {
    const quote = all[prefix.length]
    return prefix + (quote === '"' || quote === "'" ? quote + "[REDACTED]" + quote : "[REDACTED]")
  })
  for (const [pattern, replacement] of SECRET_PATTERNS) out = out.replace(pattern, replacement)
  out = out.replace(BARE_GENERIC, (all, prefix, value) => (credentialLike(value) ? prefix + "[REDACTED]" : all))
  out = out.replace(JSON_GENERIC, (all, prefix, value) => (credentialLike(value) ? prefix + "[REDACTED]" : all))
  out = out.replace(NEXT_LINE, (all, prefix, quote, value) =>
    looksLikeNextLineValue(value) ? `${prefix}${quote}[REDACTED]${quote}` : all)
  return out.replace(ASSIGNMENT, (all, name, sep, quote, quoted, bare) => {
    const value: string = quoted ?? bare
    if (value.startsWith("$") || value.startsWith("[REDACTED") || /^(null|none|true|false|undefined)$/i.test(value)) return all
    if (UNAMBIGUOUS.test(name)) {
      if (!/[A-Za-z0-9]/.test(value)) return all
      if (bare !== undefined && (value === name || CODE_VALUE.test(value) || (/pwd$/i.test(name) && /^[\/~]/.test(value)))) return all
    } else {
      if (value.length < 3) return all
      // Unquoted values are usually code; only ENV_STYLE names or digit-bearing literals count.
      if (bare !== undefined && !/^[A-Z0-9_]+$/.test(name) && !(/\d/.test(bare) && !bare.includes("."))) return all
    }
    return quote ? `${name}${sep}${quote}[REDACTED]${quote}` : `${name}${sep}[REDACTED]`
  })
}

// Walks every level without recursion, so deeply nested results cannot hide a value.
function redactDeep(value: any, keys: RegExp[]): any {
  if (typeof value === "string") return redactSecrets(value, keys)
  if (!value || typeof value !== "object" || ArrayBuffer.isView(value)) return value
  const seen = new WeakSet<object>([value])
  const stack: any[] = [value]
  while (stack.length) {
    const node = stack.pop()
    for (const k of Object.keys(node)) {
      const item = node[k]
      if (typeof item === "string") {
        // OpenCode's own session ids must survive or subagent results cannot be resumed.
        const named = !/^ses_[A-Za-z0-9]+$/.test(item) &&
          (/^(?:authorization|cookie|set-cookie)$/i.test(k) || UNAMBIGUOUS.test(k) || (GENERIC_FIELD.test(k) && credentialLike(item)))
        const next = named ? "[REDACTED]" : redactSecrets(item, keys)
        if (next !== item) node[k] = next
      } else if (item && typeof item === "object" && !ArrayBuffer.isView(item) && !seen.has(item)) {
        seen.add(item)
        stack.push(item)
      }
    }
  }
  return value
}

// Values stored in the project's secret files, scrubbed from shell output however they were read.
function protectedValues(roots: string[]): RegExp[] {
  const values = new Set<string>()
  const secretName = /pass|pwd|secret|token|key|auth|credential/i
  // Paths, plain URLs and short settings such as a region name are not worth hiding.
  const ordinary = (v: string) => /\s/.test(v) || /^(?:[\/.~]|https?:\/\/(?![^\/]*@))/i.test(v)
  const random = (v: string) => v.length >= 12 && !ordinary(v) && ((/\d/.test(v) && /[A-Za-z]/.test(v)) || v.length >= 20)
  const named = (name: string, v: string) =>
    v.length >= 6 && !ordinary(v) &&
    (/pass|pwd|secret/i.test(name) || (secretName.test(name) && !/^[a-z]+(?:[-_][a-z]+)*$/.test(v)))
  const add = (v: string) => {
    if (v.length >= 4 && v !== "PASTE_YOUR_KEY_HERE" && values.size < 2000) values.add(v)
  }
  const collect = (file: string) => {
    const st = statSync(file)
    if (!st.isFile() || st.size > 65536) return
    for (const line of readFileSync(file, "utf8").split(/\r?\n/)) {
      for (const m of line.matchAll(/"([^"]*)"\s*:\s*"([^"]{6,})"/g)) if (named(m[1], m[2])) add(m[2])
      for (const m of line.matchAll(/:\/\/[^:\/@\s]*:([^@\/\s]+)@/g)) add(m[1])
      const fields = line.split(":")
      if (fields.length === 5 && !/\s/.test(line)) add(fields[4])
      const pair = line.match(/^\s*(?:export\s+)?([\w.\/-]+)\s*[=:]\s*(.*)$/)
      const value = (pair ? pair[2] : line).trim().replace(/^(["'])(.*)\1$/, "$2")
      if (random(value) || (pair && named(pair[1], value))) add(value)
    }
  }
  for (const root of new Set(roots)) {
    try {
      walkFiles(root, (path) => {
        if (isProtectedName(path)) {
          try {
            collect(path)
          } catch {}
        }
        return true
      })
    } catch {}
  }
  return [...values].sort((a, b) => b.length - a.length)
    .map((v) => new RegExp(v.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"), "g"))
}

const HARNESS_TOOLS = ["harness-doc", "session-trace", "harness-schedule"]
const ENV_DUMP = /(?:^|[;&|(\n`])\s*(?:printenv\b|(?:env(?:\s+-0|\s+--null)?|set|export(?:\s+-p)?|declare\s+-[px]+|compgen\s+-[ev])\s*(?=$|[;&|)>\n`]))|\/proc\/[^\s\/]+\/environ|\$\{?!?(?:CLOUD_CODER_API_KEY|HARNESS_CLOUD_)/

type Word = { value: string; raw: string; brace: boolean; dynamic: boolean; glob: boolean; subs?: string[] }
type Token = Word | { op: string; redirect?: string }
// stack, extra and vars are replaced, never mutated, so shallow copies isolate subshells.
// "captured" means the output feeds another command; "piped" is what the previous pipe stage printed.
type ShellState = {
  cwd: string; prev: string; uncertain: boolean; extra: string[]; stack: string[]
  vars: Record<string, string[]>; captured: boolean; piped?: { text: string; decoded: boolean }
  // A heredoc body that no shell runs: its "*" is prose, not a glob.
  prose?: boolean
}
type ShellRun = {
  base: string; project: string; agent: string; command: string
  dotglob: boolean; budget: number; pathChanged: boolean; usesTool: boolean
}

const ANSI_ESCAPES: Record<string, string> = {
  a: "\x07", b: "\b", e: "\x1b", E: "\x1b", f: "\f", n: "\n", r: "\r", t: "\t", v: "\v", "\\": "\\", "'": "'", '"': '"', "?": "?",
}

// Body of $'...' starting at "from"; end is the closing quote, or -1 when unmatched.
function decodeAnsi(src: string, from: number): { text: string; end: number } {
  const escape = /\\(?:x([0-9A-Fa-f]{1,2})|u([0-9A-Fa-f]{1,4})|U([0-9A-Fa-f]{1,8})|([0-7]{1,3})|c([\s\S])|([\s\S]))/y
  let text = ""
  for (let i = from; i < src.length; i++) {
    if (src[i] === "'") return { text: text.split("\0")[0], end: i }
    escape.lastIndex = i
    const m = src[i] === "\\" ? escape.exec(src) : null
    if (!m) {
      text += src[i]
      continue
    }
    const [all, x, u, U, octal, control, other] = m
    const hex = x ?? u ?? U
    if (hex) text += String.fromCodePoint(Math.min(parseInt(hex, 16), 0x10ffff))
    else if (octal) text += String.fromCharCode(parseInt(octal, 8) & 0xff)
    else if (control) text += String.fromCharCode(control === "?" ? 127 : control.toUpperCase().charCodeAt(0) & 31)
    else text += ANSI_ESCAPES[other] ?? all
    i += all.length - 1
  }
  return { text, end: -1 }
}

// Index of the closing backtick, or the source length.
function closeTick(src: string, from: number): number {
  let i = from
  while (i < src.length && src[i] !== "`") i += src[i] === "\\" ? 2 : 1
  return Math.min(i, src.length)
}

// Index of the double quote closing a string opened before "from", or the source length.
function closeDouble(src: string, from: number): number {
  for (let i = from; i < src.length; i++) {
    if (src[i] === "\\") i++
    else if (src[i] === '"') return i
    else if (src[i] === "`") i = closeTick(src, i + 1)
    else if (src[i] === "$" && src[i + 1] === "(") i = closeParen(src, i + 2)
  }
  return src.length
}

// Index of the ")" closing a "$(" opened before "from"; quoted, commented and heredoc parens do not count.
function closeParen(src: string, from: number): number {
  let depth = 1
  const heredocs: string[] = []
  for (let i = from; i < src.length; i++) {
    const c = src[i]
    if (c === "\\") i++
    else if (c === "$" && src[i + 1] === "'") {
      const { end } = decodeAnsi(src, i + 2)
      if (end >= 0) i = end
    } else if (c === "'") {
      const end = src.indexOf("'", i + 1)
      if (end >= 0) i = end
    } else if (c === '"') {
      const end = closeDouble(src, i + 1)
      if (end < src.length) i = end
    } else if (c === "`") i = closeTick(src, i + 1)
    else if (c === "#" && /[\s;&|(]/.test(src[i - 1] ?? "")) {
      while (i + 1 < src.length && src[i + 1] !== "\n") i++
    } else if (c === "<" && src[i + 1] === "<" && src[i + 2] === "<") i += 2
    else if (c === "<" && src[i + 1] === "<") {
      const word = /-?[ \t]*\\?(["']?)([A-Za-z_][\w.-]*)\1/y
      word.lastIndex = i + 2
      const m = word.exec(src)
      if (m) heredocs.push(m[2])
      i = m ? word.lastIndex - 1 : i + 1
    } else if (c === "\n") {
      while (heredocs.length) {
        const delimiter = heredocs.shift()
        while (i + 1 < src.length) {
          const end = src.indexOf("\n", i + 1)
          const line = src.slice(i + 1, end < 0 ? src.length : end)
          i = end < 0 ? src.length : end
          if (line.trim() === delimiter) break
        }
      }
    } else if (c === "(") depth++
    else if (c === ")" && --depth === 0) return i
  }
  return src.length
}

// Just enough shell lexing: quotes, backslashes, operators and substitutions.
function lexShell(src: string): { tokens: Token[]; substitutions: string[] } {
  const tokens: Token[] = []
  const substitutions: string[] = []
  let word: Word | null = null
  const heredocs: string[] = []
  let heredocNext = false
  const current = (): Word => (word ??= { value: "", raw: "", brace: false, dynamic: false, glob: false })
  const add = (value: string, raw = value) => {
    const w = current()
    w.value += value
    w.raw += raw
  }
  const flush = () => {
    if (word && heredocNext) {
      heredocs.push(word.value)
      heredocNext = false
    }
    if (word) tokens.push(word)
    word = null
  }
  // Command substitution inside double quotes still runs; returns where it closes.
  const substitution = (at: number): number => {
    const tick = src[at] === "`"
    const end = tick ? closeTick(src, at + 1) : closeParen(src, at + 2)
    const body = src.slice(at + (tick ? 1 : 2), end)
    ;(current().subs ??= []).push(tick ? body.replace(/\\([`\\$])/g, "$1") : body)
    return end
  }
  // "${...}" is one word even with spaces or commands inside; returns where it closes.
  const parameter = (at: number): number => {
    let open = 1
    for (let j = at + 2; j < src.length; j++) {
      if (src[j] === "\\") j++
      else if (src[j] === "'") j = Math.max(src.indexOf("'", j + 1), j)
      else if (src[j] === "`" || (src[j] === "$" && src[j + 1] === "(")) j = substitution(j)
      else if (src[j] === "{") open++
      else if (src[j] === "}" && --open === 0) return j
    }
    return -1
  }
  for (let i = 0; i < src.length; i++) {
    const c = src[i]
    if (c === "\\") {
      const next = src[++i] ?? ""
      if (next !== "\n") add(next, c + next)
    } else if (c === "#" && !word) {
      while (i + 1 < src.length && src[i + 1] !== "\n") i++
    } else if (c === "$" && src[i + 1] === '"') {
      continue
    } else if (c === "$" && src[i + 1] === "'") {
      const { text, end } = decodeAnsi(src, i + 2)
      if (end < 0) add(c)
      else {
        add(text)
        i = end
      }
    } else if (c === "'") {
      const end = src.indexOf("'", i + 1)
      // An unmatched quote must not swallow the commands after it.
      if (end < 0) add(c)
      else {
        add(src.slice(i + 1, end))
        i = end
      }
    } else if (c === '"') {
      current()
      for (i++; i < src.length && src[i] !== '"'; i++) {
        if (src[i] === "\\") {
          const next = src[++i] ?? ""
          if (next !== "\n") add(next, "\\" + next)
          continue
        }
        if (src[i] === "$" || src[i] === "`") current().dynamic = true
        if (src[i] === "`" || (src[i] === "$" && src[i + 1] === "(")) {
          // Consume it whole so quotes inside cannot end this string.
          const end = substitution(i)
          add(src.slice(i, end + 1))
          i = end
          continue
        }
        add(src[i])
      }
    } else if (c === " " || c === "\t" || c === "\r") {
      flush()
    } else if (c === "`" || (c === "$" && (src[i + 1] === "(" || src[i + 1] === "{"))) {
      const end = src[i + 1] === "{" && c === "$" ? parameter(i) : substitution(i)
      if (end < 0) add(c)
      else {
        add(src.slice(i, end + 1))
        current().dynamic = true
        i = end
      }
    } else if (c === "<" || c === ">" || (c === "&" && src[i + 1] === ">")) {
      flush()
      const heredoc = c === "<" && src[i + 1] === "<" && src[i + 2] !== "<"
      const from = i
      while (/[<>&|]/.test(src[i + 1] ?? "")) i++
      const operator = src.slice(from, i + 1)
      if (heredoc) {
        if (src[i + 1] === "-") i++
        heredocNext = true
      }
      tokens.push({ op: "redirect", redirect: operator })
    } else if (";&|()\n".includes(c)) {
      flush()
      const double = (c === "&" || c === "|") && src[i + 1] === c
      tokens.push({ op: double ? c + src[++i] : c })
      // Heredoc bodies are checked on their own, so their quotes cannot hide later commands.
      while (c === "\n" && heredocs.length) {
        const delimiter = heredocs.shift()
        const body: string[] = []
        while (i + 1 < src.length) {
          const end = src.indexOf("\n", i + 1)
          const line = src.slice(i + 1, end < 0 ? src.length : end)
          i = end < 0 ? src.length : end
          if (line.trim() === delimiter) break
          body.push(line)
        }
        substitutions.push(body.join("\n"))
      }
    } else {
      add(c)
      if ("*?[".includes(c)) current().glob = true
      if (c === "{") current().brace = true
      if (c === "$") current().dynamic = true
    }
  }
  flush()
  return { tokens, substitutions }
}

const SHELL_KEYWORDS = new Set(["{", "}", "!", "if", "then", "else", "elif", "do", "while", "until", "coproc"])
// Wrappers that run their arguments, with the flags that consume a following argument.
const WRAPPERS: Record<string, string[]> = {
  env: ["-u", "-C", "-S", "--unset", "--chdir", "--split-string"],
  exec: ["-a"],
  timeout: ["-k", "-s", "--kill-after", "--signal"],
  nice: ["-n", "--adjustment"],
  stdbuf: ["-i", "-o", "-e", "--input", "--output", "--error"],
  sudo: ["-u", "-g", "-C", "-D", "-h", "-p", "-r", "-R", "-t", "-T", "-U", "--user", "--group", "--close-from",
    "--chdir", "--host", "--prompt", "--role", "--chroot", "--type", "--command-timeout", "--other-user"],
  xargs: ["-n", "-I", "-P", "-d", "-L", "-s", "-E", "-a"],
  time: ["-o", "-f"],
  setsid: [], nohup: [], command: [], builtin: [], source: [], ".": [],
}
const READERS = new Set(
  "7za 7zz cat head tail less more grep egrep fgrep rg ag find tar zip gzip 7z cp mv rsync scp sftp base64 xxd od strings awk sed sort diff".split(" "),
)

const programName = (word: string) => basename(word.replace(/\\/g, "/")).replace(/\.(cmd|bat|exe)$/i, "")

function checkProgram(program: string, state: ShellState, run: ShellRun): void {
  const name = programName(program)
  if (!HARNESS_TOOLS.includes(name)) return
  run.usesTool = true
  if (!/[\/\\]/.test(program)) return
  const install = process.env.HARNESS_INSTALL_DIR
  const own = install ? realish(join(install, "bin", name)) : ""
  const unknownCwd = state.uncertain && !isAbsolute(program) && !program.startsWith("~")
  if (unknownCwd || realish(expandPath(program, state.cwd)).replace(/\.(cmd|bat|exe)$/i, "") !== own) {
    throw new Error(`Only the Harness install's ${name} may run; call it as plain '${name}'.`)
  }
}

// Harness tool paths mentioned inside interpreter code.
function checkCode(code: string, state: ShellState, run: ShellRun): void {
  const refs = code.replace(/\\/g, "").match(/[^\s'"`(),\[\]{}=;]*(?:harness-doc|session-trace|harness-schedule)(?:\.(?:cmd|bat|exe))?(?![\w.-])/g)
  for (const ref of refs ?? []) checkProgram(ref, state, run)
}

// Inspect sources only, after checkInvocation has resolved wrappers and their cwd.
function checkRecursiveSweep(words: Word[], cwds: string[], base: string, ignored: Set<Word>): void {
  const cmd = programName(words[0].value)
  const classicGrep = /^[ef]?grep$/.test(cmd)
  const grep = classicGrep || cmd === "rg" || cmd === "ag"
  const seven = /^7z[az]?$/.test(cmd)
  const copy = cmd === "cp" || cmd === "rsync" || cmd === "scp"
  const tar = cmd === "tar" || cmd === "bsdtar"
  const zip = cmd === "zip"
  // Both read whole trees with -r.
  const tree = cmd === "diff" || cmd === "gzip"
  if (!grep && !seven && !copy && !tar && !zip && !tree) return

  let recursive = grep && !classicGrep
  let hasPattern = false
  let targetDir = false
  let options = true
  let dirs = cwds
  const args: { value: string; dirs: string[] }[] = []
  const canExclude = classicGrep || tar || cmd === "rsync"
  const exclusions: RegExp[] = []
  const excludedDirs: RegExp[] = []
  function exclude(pattern: string, directory = false) {
    const normalized = pattern.replace(/^\.\//, "").replace(/\/$/, "")
    const re = globRegex(cmd === "rg" ? normalized.replace(/^\*\*\//, "") : normalized)
    if (re) (directory ? excludedDirs : exclusions).push(new RegExp(re.source))
  }
  for (let i = 1; i < words.length; i++) {
    const arg = words[i].value
    const legacy = tar && i === 1 && /^[a-zA-Z]+$/.test(arg)
    if (options && arg === "--") {
      options = false
      continue
    }
    if (!options || (!legacy && !/^-.+/.test(arg))) {
      args.push({ value: arg, dirs })
      continue
    }
    const flag = arg.split("=")[0]
    const take = () => arg.includes("=") ? arg.slice(arg.indexOf("=") + 1) : words[++i]?.value ?? ""
    if ((canExclude && (flag === "--exclude" || flag === "--exclude-dir")) ||
        (zip && (flag === "--exclude" || flag === "-x"))) {
      exclude(take(), flag === "--exclude-dir")
      if (words[i]) ignored.add(words[i])
      if (zip) {
        while (words[i + 1] && !words[i + 1].value.startsWith("-") && words[i + 1].value !== "@") {
          exclude(words[++i].value)
          ignored.add(words[i])
        }
      }
      continue
    }
    if (canExclude && flag === "--exclude-from") {
      const file = expandPath(take(), cwds[0])
      const st = statSync(file, { throwIfNoEntry: false })
      if (!st?.isFile() || st.size > 65536 || isProtectedPath(file, base)) throw new Error(DENIED)
      for (const line of readFileSync(file, "utf8").split(/\r?\n/)) {
        if (line && !/^[#;]/.test(line)) exclude(line)
      }
      continue
    }
    if (seven && /^-xr?!/.test(arg)) {
      exclude(arg.slice(arg.indexOf("!") + 1))
      ignored.add(words[i])
      continue
    }
    if (cmd === "rg" && (flag === "--glob" || arg.startsWith("-g"))) {
      const glob = arg.startsWith("-g") && arg.length > 2 ? arg.slice(2) : take()
      if (glob.startsWith("!")) {
        exclude(glob.slice(1))
        ignored.add(words[i])
      } else exclusions.length = 0
      continue
    }
    if (arg.startsWith("--")) {
      if (flag === "--recursive" || flag === "--dereference-recursive" ||
          (tar && flag === "--create") || (zip && flag === "--recurse-paths") ||
          (copy && flag === "--archive")) recursive = true
      if (grep && flag === "--directories" && take() === "recurse") recursive = true
      if (tar && flag === "--directory") {
        const dir = take()
        dirs = dirs.map((cwd) => realish(expandPath(dir, cwd)))
      }
      if (cmd === "cp" && flag === "--target-directory") {
        targetDir = true
        take()
      }
      if (grep && ["--regexp", "--file"].includes(flag)) {
        hasPattern = true
        take()
      }
      if (["--include", "--max-count", "--context", "--before-context", "--after-context",
           "--type", "--type-not", "--max-depth", "--encoding", "--color-profile", "--rsh"].includes(flag) ||
          (tar && flag === "--file")) take()
      continue
    }
    const flags = legacy ? arg : arg.slice(1)
    const takesValue = tar ? "fC" : grep ? "defmABC" : cmd === "cp" ? "t" : cmd === "rsync" ? "e"
      : cmd === "scp" ? "cDFiJloPSX" : cmd === "diff" ? "CUxXFILSW" : cmd === "gzip" ? "S" : ""
    for (let j = 0; j < flags.length; j++) {
      const f = flags[j]
      if ((tar && f === "c") || ((grep || zip || copy || tree) && f === "r") ||
          ((grep || cmd === "cp") && f === "R") || (copy && f === "a")) recursive = true
      if (!takesValue.includes(f)) continue
      const val = (!legacy && flags.slice(j + 1)) || words[++i]?.value || ""
      if (tar && f === "C") dirs = dirs.map((cwd) => realish(expandPath(val, cwd)))
      if (grep && f === "d" && val === "recurse") recursive = true
      if (grep && "ef".includes(f)) hasPattern = true
      if (cmd === "cp" && f === "t") targetDir = true
      if (!legacy) break
    }
  }
  if (seven) recursive = /^[au]$/.test(args.shift()?.value ?? "")
  if (!recursive) return
  if (zip || seven || (grep && !hasPattern)) args.shift()
  if (copy && !targetDir && (args.length > 1 || cmd === "cp")) args.pop()
  if (!args.length && (grep || seven)) args.push({ value: ".", dirs })
  const coversEnv = exclusions.some((re) => re.test(".env") && re.test(".env.local") && re.test(".envrc"))
  const project = realish(base)
  for (const source of args) {
    for (const cwd of source.dirs) {
      const path = source.value.replace(/^\$(?:HOME\b|\{HOME\})/, homedir()).replace(/^\$(?:PWD\b|\{PWD\})/, cwd)
      // For a wildcard source, inspect the directory before the first wildcard.
      const wildcard = path.search(/[*?\[]/)
      const prefix = wildcard < 0 ? path : path.slice(0, path.lastIndexOf("/", wildcard) + 1)
      const root = realish(expandPath(prefix || ".", cwd))
      const relProject = relative(root, project)
      const ancestor = !/^\.\.(?:[\\/]|$)/.test(relProject) && !isAbsolute(relProject)
      if (!coversEnv && (root === realish(homedir()) || ancestor || dirname(root) === root)) throw new Error(DENIED)
      if (!statSync(root, { throwIfNoEntry: false })?.isDirectory()) continue
      const safe = walkFiles(root, (file) => {
        // Never follow directory symlinks into a second, unbounded tree.
        if (!isProtectedPath(file, base) && !statSync(file, { throwIfNoEntry: false })?.isDirectory()) return true
        if (!coversEnv) return false
        const rel = relative(root, file).replace(/\\/g, "/")
        const parents = rel.split("/").slice(0, -1)
        return excludedDirs.some((re) => parents.some((d) => re.test(d))) ||
          exclusions.some((re) => re.test(basename(file)) ||
            (!classicGrep && (re.test(rel) || parents.some((d) => re.test(d)))))
      })
      if (!safe) throw new Error(DENIED)
    }
  }
}

// Text a command can produce or a variable can hold, as far as it can be known before running.
// "unknown": part of it is not knowable. "decoded": it is being assembled to hide what it is.
type Expansion = { texts: string[]; unknown: boolean; decoded: boolean }

const DECODERS = /\b(?:base64|base32|basenc|xxd|uudecode|openssl|rev|tr|od|gunzip|zcat)\b/

function expandWord(value: string, state: ShellState, depth = 0): Expansion {
  const out: Expansion = { texts: [""], unknown: false, decoded: false }
  const append = (options: string[]) => {
    const next = out.texts.flatMap((t) => options.map((o) => (t + o).slice(0, 4096)))
    if (next.length > 64) out.unknown = true
    out.texts = next.slice(0, 64)
  }
  const nested = (result: Expansion) => {
    out.unknown ||= result.unknown
    out.decoded ||= result.decoded
    append(result.texts)
  }
  const lookup = (name: string): string[] | undefined =>
    Object.hasOwn(state.vars, name) ? state.vars[name] : name === "HOME" ? [homedir()] : name === "PWD" ? [state.cwd] : undefined
  const variable = (name: string) => {
    const known = lookup(name)
    if (!known) out.unknown = true
    append(known ?? [""])
  }
  for (let i = 0; i < value.length; i++) {
    const c = value[i]
    const next = value[i + 1]
    if ((c === "$" && next === "(") || c === "`") {
      const end = c === "`" ? closeTick(value, i + 1) : closeParen(value, i + 2)
      const body = value.slice(i + (c === "`" ? 1 : 2), end)
      const printed = depth < 8 ? evaluateOutput(body, state, depth + 1) : null
      if (printed === null) {
        out.unknown = true
        if (DECODERS.test(body) || /\bprintf\b/.test(body)) out.decoded = true
      }
      append([printed ?? ""])
      i = end
    } else if (c === "$" && next === "{") {
      let open = 1
      let end = i + 2
      for (; end < value.length; end++) {
        if (value[end] === "{") open++
        else if (value[end] === "}" && --open === 0) break
      }
      const m = value.slice(i + 2, end).match(/^(!?#?)([A-Za-z_]\w*|[@*#?$!0-9-])(?:\[[^\]]*\])?([\s\S]*)$/)
      i = end
      if (!m || m[1] || depth >= 8) {
        out.unknown = true
        continue
      }
      const [, , name, op] = m
      const known = lookup(name)
      const word = () => {
        const inner = lexShell(op.replace(/^:?[-=+]/, "")).tokens.flatMap((t) => ("op" in t ? [] : [t.value]))
        return expandWord(inner.join(" "), state, depth + 1)
      }
      if (/^:?[-=]/.test(op)) {
        if (known?.some(Boolean)) append(known)
        else nested(word())
      } else if (/^:?\+/.test(op)) nested(word())
      else {
        // Substrings and replacements of a known value are deliberate reshaping.
        if (op && !/^:?\?/.test(op) && known) out.decoded = true
        if (op && !/^:?\?/.test(op)) out.unknown = true
        variable(name)
      }
    } else if (c === "$" && /[A-Za-z_]/.test(next ?? "")) {
      const name = value.slice(i + 1).match(/^\w+/)![0]
      variable(name)
      i += name.length
    } else append([c])
  }
  return out
}

const expanded = (word: Word, state: ShellState): Expansion =>
  word.dynamic ? expandWord(word.value, state) : { texts: [word.value], unknown: false, decoded: false }

// What "echo", "printf" or "pwd" would print; null for anything else.
function printed(words: Word[], state: ShellState, depth: number): string | null {
  const program = programName(words[0]?.value ?? "")
  if (program === "pwd") return state.cwd
  if (program !== "echo" && program !== "printf") return null
  const args: string[] = []
  for (const word of words.slice(1)) {
    const result = word.dynamic ? expandWord(word.value, state, depth) : { texts: [word.value], unknown: false }
    if (result.unknown) return null
    args.push(result.texts[0])
  }
  const escapes = (text: string) => decodeAnsi(text.replace(/'/g, "\\'") + "'", 0).text
  if (program === "echo") {
    let decode = false
    while (/^-[neE]+$/.test(args[0] ?? "")) decode = args.shift()!.includes("e") || decode
    return decode ? escapes(args.join(" ")) : args.join(" ")
  }
  if (args[0] === "-v") args.splice(0, 2)
  if (args[0] === "--") args.shift()
  const format = escapes(args.shift() ?? "")
  let out = ""
  for (let pass = 0; pass < 64; pass++) {
    let used = false
    out += format.replace(/%(%|[-+ #0]*\d*(?:\.\d+)?([sbqcdiuxXof]))/g, (all, spec, kind) => {
      if (spec === "%") return "%"
      used = true
      const arg = args.shift() ?? ""
      if (kind === "b") return escapes(arg)
      if (kind === "c") return arg.slice(0, 1)
      if ((kind === "x" || kind === "X" || kind === "o") && /^\d+$/.test(arg)) return Number(arg).toString(kind === "o" ? 8 : 16)
      return arg
    })
    if (!used || !args.length) break
  }
  return out.slice(0, 4096)
}

function evaluateOutput(body: string, state: ShellState, depth: number): string | null {
  const { tokens } = lexShell(body.trim())
  if (tokens.some((t) => "op" in t)) return null
  return printed(tokens as Word[], state, depth)?.replace(/\n+$/, "") ?? null
}

const GLOB_SEGMENT = /[*?]|\[[^\]]+\]/
const TOO_BROAD = "Shell glob is too broad for the Harness security policy to check."

// The existing files a shell would substitute for a pattern, within a fixed budget.
function expandGlob(pattern: string, cwd: string, run: ShellRun): string[] {
  const value = pattern.replace(/^~(?=[\/\\]|$)/, () => homedir())
  const root = isAbsolute(value) ? parse(value).root : ""
  const segments = value.slice(root.length).split("/").filter(Boolean)
  const list = (dir: string, visit: (name: string, isDirectory: boolean) => void) => {
    let handle
    try {
      handle = opendirSync(dir)
    } catch {
      return
    }
    try {
      for (let entry; (entry = handle.readSync()); ) {
        if (--run.budget < 0) throw new Error(TOO_BROAD)
        visit(entry.name, entry.isDirectory())
      }
    } finally {
      handle.closeSync()
    }
  }
  let found = [root || cwd]
  for (const [index, segment] of segments.entries()) {
    const next: string[] = []
    if (segment === "**") {
      const queue = [...found]
      next.push(...found)
      while (queue.length) {
        const dir = queue.pop()!
        list(dir, (name, isDirectory) => {
          if (name.startsWith(".") && !run.dotglob) return
          if (isDirectory) queue.push(join(dir, name))
          if (isDirectory || index === segments.length - 1) next.push(join(dir, name))
        })
      }
    } else if (!GLOB_SEGMENT.test(segment)) {
      next.push(...found.map((dir) => join(dir, segment)))
    } else {
      const re = globRegex(segment)
      if (!re) throw new Error(TOO_BROAD)
      for (const dir of found) {
        list(dir, (name) => {
          if (name.startsWith(".") && !segment.startsWith(".") && !run.dotglob) return
          if (re.test(name)) next.push(join(dir, name))
        })
      }
    }
    found = next
  }
  return found.filter((path) => {
    try {
      return !!lstatSync(path)
    } catch {
      return false
    }
  })
}

// Programs that show only names or metadata of their operands.
const NAME_ONLY = new Set("ls stat du wc rm rmdir mkdir touch chmod chown test [ [[ echo printf realpath readlink basename dirname".split(" "))

function namesOnly(program: string, words: Word[], state: ShellState, command: string): boolean {
  if (state.captured || /\b(?:xargs|parallel|read|mapfile|readarray)\b/.test(command)) return false
  if (program === "find") return !words.some((w) => /^-(?:exec|execdir|ok|okdir)$/.test(w.value))
  if (program === "git") return words.some((w) => /^(?:add|rm|mv|status|check-ignore|ls-files)$/.test(w.value))
  return NAME_ONLY.has(program)
}

const FULL_AGENTS = new Set(["developer", "worker", "solo", "build", "general"])
const SINK = /^(?:\/dev\/(?:null|stdout|stderr|tty|zero|fd\/\d+)|nul|\$null)$/i
const OUTSIDE = "Writing outside the project (directly or through a symlink) is denied for this agent by Harness security policy."

// Writes must miss every secret store and stay inside what the agent may change.
function assertWritable(path: string, cwd: string, project: string, agent: string): void {
  const abs = expandPath(path, cwd)
  const reals = [realish(abs), realish(physical(path, cwd))]
  if (isProtectedPath(path, cwd, project) || reals.some((r) => isProtectedName(r))) throw new Error(DENIED)
  const root = realish(project)
  if (reals.every((r) => inside(r, root))) return
  const install = process.env.HARNESS_INSTALL_DIR
  if (install && (agent === "session-trace" || agent === "prompter")) {
    const brain = realish(join(install, "brain"))
    if (reals.every((r) => inside(r, brain))) return
  }
  // Full agents may name an outside path openly; a link inside the project may not lead out.
  if (FULL_AGENTS.has(agent) && !inside(abs, resolve(project)) && !inside(abs, root)) return
  throw new Error(OUTSIDE)
}

function checkWrite(word: Word, state: ShellState, run: ShellRun): void {
  const { texts, unknown } = expanded(word, state)
  const scoped = !FULL_AGENTS.has(run.agent)
  for (const text of texts.flatMap((t) => expandBraces(t) ?? [t])) {
    if (SINK.test(word.value) || SINK.test(text)) continue
    if (scoped && (unknown || (state.uncertain && !isAbsolute(text) && !text.startsWith("~")))) throw new Error(OUTSIDE)
    if (!text) continue
    const cwds = state.uncertain ? [state.cwd, ...state.extra, run.base] : [state.cwd]
    for (const cwd of cwds) {
      const matches = GLOB_SEGMENT.test(text) ? expandGlob(text, cwd, run) : []
      for (const target of matches.length ? matches : [text]) assertWritable(target, cwd, run.project, run.agent)
    }
  }
}

function checkHarnessDoc(args: Word[], state: ShellState, run: ShellRun): void {
  const pos: Word[] = []
  let afterDoubleDash = false
  for (const w of args) {
    if (!afterDoubleDash && w.value === "--") {
      afterDoubleDash = true
      continue
    }
    if (!afterDoubleDash && w.value.startsWith("-")) continue
    pos.push(w)
  }
  if (pos.length === 0) return
  if (pos.length === 1) {
    if (!FULL_AGENTS.has(run.agent) && (pos[0].dynamic || expanded(pos[0], state).unknown)) throw new Error(OUTSIDE)
    return
  }
  checkWrite(pos[pos.length - 1], state, run)
  if (expanded(pos[0], state).texts.includes("reference") && pos.length > 2) checkWrite(pos[1], state, run)
}

// "<rev>:<path>" and ":<stage>:<path>" name a file without it being a path on disk.
function protectedRevision(arg: string): boolean {
  const m = arg.match(/^(?!-)[^:]*:(?:[0-3]:)?(.+)$/)
  return !!m && isProtectedName(m[1])
}

function git(args: string[], cwd: string): string | null {
  const result = spawnSync("git", ["--no-pager", "-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null", ...args], {
    cwd, encoding: "utf8", timeout: 15000, maxBuffer: 64 * 1024 * 1024, env: { ...process.env, GIT_OPTIONAL_LOCKS: "0" },
  })
  return result.status === 0 ? result.stdout : null
}

const PATCH_FLAG = /^(?:-p|-u|-U\d*|-c|-L.*|--patch(?:-with-\w+)?|--unified(?:=.*)?|--word-diff(?:[=-].*)?|--color-words(?:=.*)?|--cc|--full-diff|--binary|--remerge-diff)$/
const SUMMARY_FLAG = /^(?:-s|--no-patch|--stat(?:=.*)?|--name-only|--name-status|--numstat|--shortstat|--summary|--quiet|--exit-code)$/
const GIT_DENIED = "This git command would print secret file contents from the repository; Harness security policy denies it. Limit it to specific non-secret files (git diff -- <file>) or use --stat."

// Object and history dumps print file contents without naming the files.
function checkGit(argv: string[], unknown: boolean, here: ShellState, run: ShellRun): void {
  let cwd = here.cwd
  const repo: string[] = []
  let i = 1
  for (; i < argv.length && argv[i].startsWith("-"); i++) {
    if (argv[i] === "-C") cwd = expandPath(argv[++i] ?? ".", cwd)
    else if (argv[i] === "-c") i++
    else if (argv[i] === "--git-dir" || argv[i] === "--work-tree") repo.push(argv[i], argv[++i] ?? "")
    else if (/^--(?:git-dir|work-tree)=/.test(argv[i])) repo.push(argv[i])
  }
  const sub = argv[i] ?? ""
  const rest = argv.slice(i + 1)
  if (rest.some(protectedRevision)) throw new Error(DENIED)
  const has = (re: RegExp) => rest.some((a) => re.test(a))
  if (sub === "cat-file") {
    if (has(/^--batch-check/) && !has(/^--batch(?:$|=|-command)/)) return
    if (has(/^--batch/)) throw new Error(GIT_DENIED)
    if (has(/^-[tse]$/)) return
    if (has(/^[^-].*:./)) return
    if (has(/^(?:-p|--textconv|--filters|blob|tree|commit|tag)$/)) throw new Error(GIT_DENIED)
    return
  }
  const dash = rest.indexOf("--")
  const flags = dash < 0 ? rest : rest.slice(0, dash)
  const flag = (re: RegExp) => flags.some((a) => re.test(a))
  let patch = false
  if (sub === "diff") patch = flag(PATCH_FLAG) || !flag(SUMMARY_FLAG)
  else if (sub === "show") patch = flag(PATCH_FLAG) || !flag(SUMMARY_FLAG)
  else if (/^(?:log|whatchanged|reflog|diff-tree|diff-index|diff-files)$/.test(sub)) patch = flag(PATCH_FLAG)
  else if (sub === "stash") patch = /^(?:show|list)$/.test(rest[0] ?? "") && flag(PATCH_FLAG)
  else if (sub === "format-patch") patch = flag(/^--stdout$/)
  else if (sub === "grep") patch = !flag(/^(?:-l|-L|-c|--files-with(?:out)?-match(?:es)?|--name-only|--count)$/)
  else if (sub === "fast-export") patch = true
  if (!patch) return

  // These search files git does not track, so the index says nothing about what they print.
  const noIndex = sub === "grep" && flag(/^--no-index$/)
  const untracked = sub === "grep" && flag(/^--untracked$/)
  if (noIndex || (untracked && flag(/^--no-exclude-standard$/))) {
    const targets = dash < 0
      ? rest.filter((a) => !a.startsWith("-") && statSync(expandPath(a, cwd), { throwIfNoEntry: false }))
      : rest.slice(dash + 1)
    for (const target of targets.length ? targets : ["."]) {
      const root = expandPath(target, cwd)
      const directory = statSync(root, { throwIfNoEntry: false })?.isDirectory()
      if (directory ? !walkFiles(root, (file) => !isProtectedName(file)) : isProtectedPath(root, cwd, run.base)) {
        throw new Error(GIT_DENIED)
      }
    }
    if (noIndex) return
  }
  if (untracked) {
    const others = git([...repo, "ls-files", "-z", "--others", "--exclude-standard"], cwd)
    if (others?.split("\0").some((n) => n && isProtectedName(n))) throw new Error(GIT_DENIED)
  }

  const exists = (p: string) => !!statSync(expandPath(p, cwd), { throwIfNoEntry: false })
  const paths = dash < 0 ? rest.filter((a) => !a.startsWith("-") && exists(a)) : rest.slice(dash + 1)
  if (sub !== "grep" && paths.some((p) => isProtectedName(p) || isProtectedPath(p, cwd, run.base))) throw new Error(DENIED)
  const explicit = (p: string) => !p.startsWith(":") && !GLOB_SEGMENT.test(p) && statSync(expandPath(p, cwd), { throwIfNoEntry: false })?.isFile()
  if (paths.length && paths.every((p) => explicit(p) && !isProtectedPath(p, cwd, run.base))) return

  // A broad patch is harmless unless the repository holds a secret file it could print.
  const query = (args: string[]) => git([...repo, ...args], cwd)
  if (query(["rev-parse", "--git-dir"]) === null) return
  const history = () => query(["log", "--all", "--reflog", "-m", "--no-renames", "--name-only", "--format=", "-z"])
  const revisions = flags.filter((a) => !a.startsWith("-") && !exists(a))
  let names: (string | null)[]
  if (sub === "diff" && !unknown && !revisions.length) {
    const born = query(["rev-parse", "--verify", "-q", "HEAD"]) !== null
    names = [query(born ? ["diff-index", "--name-only", "-z", "HEAD", "--"] : ["ls-files", "-z"])]
  }
  else if (sub === "grep" && !unknown && !has(/^(?:HEAD\b.*|[0-9a-f]{7,40}|.*[~^]\d*)$/)) names = [query(["ls-files", "-z"])]
  else if (sub === "show" && !unknown) {
    const shown = flags.filter((a) => !a.startsWith("-"))
    if (shown.length && shown.every((a) => a.includes(":"))) return
    names = (shown.length ? shown : ["HEAD"]).filter((a) => !a.includes(":")).map((rev) => {
      const type = query(["cat-file", "-t", rev])?.trim()
      if (type === "tree") return ""
      if (type !== "commit" && type !== "tag") return history()
      return query(["diff-tree", "-r", "-m", "--root", "--no-commit-id", "--name-only", "-z", "--end-of-options", `${rev}^{commit}`])
    })
  } else names = [history()]
  if (names.some((list) => list === null || list.split(/[\0\n]/).some((n) => n && isProtectedName(n)))) throw new Error(GIT_DENIED)
}

const SECRET_SQL = /password|passwd|secret|credential|api_?key|private_?key|cookie|(?:access|refresh|auth|session|api|bearer)_?token|\btokens?\b|\blogins\b/i

function secretSchema(db: string): boolean {
  let fd: number | undefined
  try {
    fd = openSync(db, "r")
    const buf = Buffer.alloc(4 * 1024 * 1024)
    const text = buf.toString("latin1", 0, readSync(fd, buf, 0, buf.length, 0))
    return (text.match(/CREATE TABLE[^\0]{0,2000}/gi) ?? []).some((table) => SECRET_SQL.test(table))
  } catch {
    return false
  } finally {
    if (fd !== undefined) closeSync(fd)
  }
}

const DUMP_DENIED = "Printing archive or database contents that may hold secrets is denied by Harness security policy. Name the specific non-secret members or columns."

// Archives and databases hold secret files that the command line never names.
function checkDump(argv: string[], unknown: boolean, here: ShellState, run: ShellRun): void {
  const name = programName(argv[0])
  const deny = () => {
    throw new Error(DUMP_DENIED)
  }
  const safeMembers = (members: string[]) =>
    members.length > 0 && members.every((m) => m && !/[*?\[{]/.test(m) && !isProtectedName(m))
  if (name === "git") return checkGit(argv, unknown, here, run)
  if (name === "unzip") {
    let stdout = false
    const rest: string[] = []
    for (let i = 1; i < argv.length && argv[i] !== "-x"; i++) {
      if (argv[i] === "-P" || argv[i] === "-d") i++
      else if (/^-./.test(argv[i])) stdout ||= /[pc]/.test(argv[i])
      else rest.push(argv[i])
    }
    if (stdout && !safeMembers(rest.slice(1))) deny()
  } else if (name === "tar" || name === "bsdtar") {
    let stdout = false
    let wildcards = false
    const rest: string[] = []
    for (let i = 1; i < argv.length; i++) {
      const arg = argv[i]
      const legacy = i === 1 && /^[A-Za-z]+$/.test(arg)
      if (arg.startsWith("--")) {
        if (arg.startsWith("--to-command")) deny()
        if (arg === "--to-stdout") stdout = true
        if (arg === "--wildcards") wildcards = true
        if (/^--(?:file|directory|exclude|use-compress-program)$/.test(arg)) i++
      } else if (legacy || /^-./.test(arg)) {
        const letters = legacy ? arg : arg.slice(1)
        for (let j = 0; j < letters.length; j++) {
          if (letters[j] === "O") stdout = true
          if (!"fCbTXI".includes(letters[j])) continue
          if (legacy) i++
          else {
            if (j === letters.length - 1) i++
            break
          }
        }
      } else rest.push(arg)
    }
    if (stdout && (wildcards || !safeMembers(rest))) deny()
  } else if (/^7z[az]?$/.test(name)) {
    const rest = argv.slice(2).filter((a) => !a.startsWith("-"))
    if (/^[ex]$/.test(argv[1] ?? "") && argv.includes("-so") && !safeMembers(rest.slice(1))) deny()
  } else if (name === "sqlite3") {
    const rest: string[] = []
    let sql = ""
    for (let i = 1; i < argv.length; i++) {
      if (/^-{1,2}cmd$/.test(argv[i])) sql += ` ${argv[++i] ?? ""}`
      else if (/^-{1,2}(?:separator|newline|nullvalue|init|maxsize|mmap|vfs)$/.test(argv[i])) i++
      else if (!argv[i].startsWith("-")) rest.push(argv[i])
    }
    const [db, ...query] = rest
    if (!db) return
    sql += ` ${query.join(" ")}`
    if (isProtectedPath(db, here.cwd, run.base)) throw new Error(DENIED)
    if (/(?:^|[\s;])\.(?:dump|shell|system|clone|backup|save)\b/.test(sql) || SECRET_SQL.test(sql)) deny()
    // Everything, or SQL that arrives on stdin, from a database with secret columns.
    if ((!sql.trim() || /\*|\.read\b/.test(sql)) && secretSchema(expandPath(db, here.cwd))) deny()
  }
}

// "find ... -exec cat" reads whatever its tests match.
function checkFind(words: Word[], here: ShellState, run: ShellRun, fed: boolean): void {
  const args = words.map((w) => w.value)
  const reads = args.some((a, i) => /^-(?:exec|execdir|ok|okdir)$/.test(a) && READERS.has(programName(args[i + 1] ?? "")))
  if (!reads && !fed) return
  const names = args.flatMap((a, i) => (/^-i?name$/.test(a) ? [globRegex(args[i + 1] ?? "")] : []))
  const roots = []
  for (const a of args.slice(1)) {
    if (/^[-(!]/.test(a)) break
    roots.push(a)
  }
  for (const start of roots.length ? roots : ["."]) {
    const root = expandPath(start, here.cwd)
    if (!statSync(root, { throwIfNoEntry: false })?.isDirectory()) continue
    const safe = walkFiles(root, (file) =>
      (names.length > 0 && !names.some((re) => re?.test(basename(file)))) || !isProtectedPath(file, run.base))
    if (!safe) throw new Error(DENIED)
  }
}

// Peel assignments, wrappers and interpreters until the program that actually runs.
// Returns the name of the program that ends up running.
function checkInvocation(words: Word[], redirects: Word[], state: ShellState, run: ShellRun, depth: number, ignored = new Set<Word>()): string {
  let here = state
  let i = 0
  const value = () => words[i]?.value ?? ""
  const assignment = () => {
    if (/^PATH\+?=/i.test(value())) run.pathChanged = true
    return /^[A-Za-z_]\w*\+?=/.test(value())
  }
  while (i < words.length) {
    if (SHELL_KEYWORDS.has(value()) || assignment()) {
      i++
      continue
    }
    const name = programName(value())
    if (["export", "declare", "typeset", "readonly"].includes(name)) {
      if (words.some((w) => /^PATH\+?=/.test(w.value))) run.pathChanged = true
      return name
    }
    if (name === "eval") {
      analyzeShell(words.slice(i + 1).map((w) => expanded(w, here).texts[0]).join(" "), { ...here }, run, depth + 1)
      return name
    }
    if (/^(?:py|python[\d.]*)$/.test(name)) {
      for (i++; i < words.length && value().startsWith("-"); i++) {
        if (value() === "-W" || value() === "-X") i++
        else if (/^-[bBdEhiIOPqRsSuvx]*m/.test(value())) {
          const attached = value().slice(value().indexOf("m") + 1)
          const module = attached || (words[++i]?.value ?? "")
          // These modules run the script or code that follows them.
          if (/^(?:runpy|pdb|trace|cProfile|profile|timeit)$/.test(module)) {
            for (const { value: word } of words.slice(i + 1)) {
              // A script path may contain spaces; anything else may be inline code.
              if (HARNESS_TOOLS.includes(programName(word))) checkProgram(word, here, run)
              else checkCode(word, here, run)
            }
          }
          return name
        } else if (/^-[bBdEhiIOPqRsSuvx]*c/.test(value())) {
          const attached = value().slice(value().indexOf("c") + 1)
          checkCode(attached || (words[i + 1]?.value ?? ""), here, run)
          return name
        }
      }
      break
    }
    if (/^(?:sh|bash|zsh|dash|ksh)$/.test(name)) {
      let inline = false
      for (i++; i < words.length && /^[-+]./.test(value()); i++) {
        if (value() === "--") {
          i++
          break
        }
        if (value().startsWith("--")) {
          if (value() === "--rcfile" || value() === "--init-file") i++
          continue
        }
        if (/^-[A-Za-z]*c/.test(value())) inline = true
        if (/^[-+][A-Za-z]*[oO]$/.test(value())) i++
      }
      if (inline) {
        if (i < words.length) {
          analyzeShell(expanded(words[i], here).texts[0], { ...here }, run, depth + 1)
          ignored.add(words[i]) // The nested invocation checked its own operands and exclusions.
        }
        return name
      }
      break
    }
    if (!Object.hasOwn(WRAPPERS, name)) break
    for (i++; i < words.length; i++) {
      if (name === "env" && assignment()) continue
      const flag = value()
      if (flag === "--") {
        i++
        break
      }
      if (!flag.startsWith("-")) break
      let [key, ...rest] = flag.split("=")
      let argument = rest.join("=")
      let takesNext = WRAPPERS[name].includes(flag)
      if (!flag.startsWith("--")) {
        // Short flags may be bundled ("-iC dir") or carry their value ("-Cdir").
        const at = [...flag].findIndex((c, k) => k > 0 && WRAPPERS[name].includes(`-${c}`))
        key = at > 0 ? `-${flag[at]}` : flag
        argument = at > 0 ? flag.slice(at + 1) : ""
        takesNext = at === flag.length - 1
      }
      if (takesNext) argument = words[++i]?.value ?? ""
      if ((name === "env" && (key === "--chdir" || key === "-C")) || (name === "sudo" && (key === "--chdir" || key === "-D"))) {
        here = { ...here, cwd: realish(expandPath(argument, here.cwd)) }
        if (here.cwd.split(/[\/\\]/).includes(".aws")) throw new Error(DENIED)
      }
      if (name === "env" && (key === "--split-string" || key === "-S")) {
        analyzeShell(argument, { ...here }, run, depth + 1)
      }
    }
    if (name === "timeout") i++
  }
  if (i < words.length) {
    checkProgram(value(), here, run)
    const cwds = [here.cwd, ...here.extra]
    checkRecursiveSweep(words.slice(i), cwds, run.base, ignored)
    const name = programName(value())
    if (here !== state || i > 0) {
      for (const word of [...words.slice(i), ...redirects]) {
        if (!ignored.has(word) && isSecretWord(word, cwds, name, run.base)) throw new Error(DENIED)
      }
    }
    const results = words.slice(i).map((w) => expanded(w, here))
    const argv = results.map((r) => r.texts[0])
    checkDump(argv, results.some((r) => r.unknown), here, run)
    if (name === "find") {
      const fed = [...run.command.matchAll(/\bxargs\b([^;&|\n]*)/g)]
        .some((m) => m[1].split(/\s+/).some((w) => READERS.has(programName(w))))
      checkFind(words.slice(i), here, run, fed)
    }
    if (name === "tee") for (const word of words.slice(i + 1)) if (!word.value.startsWith("-")) checkWrite(word, here, run)
    if (name === "dd") {
      for (const word of words.slice(i + 1)) {
        if (word.value.startsWith("of=")) checkWrite({ ...word, value: word.value.slice(3) }, here, run)
      }
    }
    if (name === "harness-doc") checkHarnessDoc(words.slice(i + 1), here, run)
    return name
  }
  return ""
}

// Simulate "cd" so later words resolve from the right directory.
function changeDirectory(args: Word[], state: ShellState): void {
  const target = args.find((w) => w.value === "-" || !w.value.startsWith("-"))
  let next: string | undefined
  if (!target) next = homedir()
  else if (target.value === "-") next = state.prev
  else if (!target.dynamic && !/[*?\[]/.test(target.value)) {
    const abs = expandPath(target.value, state.cwd)
    try {
      if (statSync(abs).isDirectory()) next = realish(abs)
    } catch {}
  }
  if (next === undefined) {
    state.uncertain = true
    if (target) state.extra = [...state.extra, expandPath(target.value, state.cwd)]
    return
  }
  if (next.split(/[\/\\]/).includes(".aws")) throw new Error(DENIED)
  state.prev = state.cwd
  state.cwd = next
  if (!target || /^[\/~]/.test(target.value)) state.uncertain = false
}

// "pushd"/"popd" with the directory stack, including +n/-n rotation and removal.
function changeStack(program: string, args: Word[], state: ShellState): void {
  const rotation = args.find((w) => /^[+-]\d+$/.test(w.value))?.value
  const dirs = [state.cwd, ...[...state.stack].reverse()]
  const n = Number(rotation?.slice(1) ?? 0)
  const at = rotation?.startsWith("-") ? dirs.length - 1 - n : n
  const jump = (next: string[]) => {
    state.prev = state.cwd
    state.cwd = next[0]
    state.stack = next.slice(1).reverse()
  }
  if (program === "popd") {
    if (dirs.length < 2 || at < 0 || at >= dirs.length) state.uncertain = true
    else jump(dirs.filter((_, k) => k !== at))
    return
  }
  const target = args.find((w) => w.value === "-" || !w.value.startsWith("-"))
  if (rotation || !target) {
    if (dirs.length < 2 || at < 0 || at >= dirs.length) state.uncertain = true
    else jump(rotation ? [...dirs.slice(at), ...dirs.slice(0, at)] : [dirs[1], dirs[0], ...dirs.slice(2)])
    return
  }
  const before = state.cwd
  changeDirectory(args, state)
  // An unresolvable dynamic target probably still succeeds at run time.
  if (state.cwd !== before || target.dynamic || /[*?\[]/.test(target.value) || expandPath(target.value, before) === before) {
    state.stack = [...state.stack, before]
  }
}

function isSecretWord(word: Word, cwds: string[], program: string, base: string): boolean {
  for (const text of new Set([word.value, word.raw])) {
    for (const part of text.split("=")) {
      if (!part || part.startsWith("-")) continue
      const segments = part.replace(/\\/g, "/").toLowerCase().split("/").filter(Boolean)
      if (segments.includes(".aws")) return true
      if (READERS.has(program) && /^\.(docker|ssh|kube|gnupg|password-store)$/.test(segments[segments.length - 1] ?? "")) return true
      const isGlob = !/\s/.test(part) && (/[*?\[]/.test(part) || (word.brace && /\{[^{}]*,[^{}]*\}/.test(part)))
      for (const cwd of cwds) {
        let exists = false
        try {
          lstatSync(expandPath(part, cwd))
          exists = true
        } catch {}
        if (!exists && /^credentials$/i.test(part) && !READERS.has(program)) continue
        if (!exists && AMBIGUOUS_WORD.test(part)) continue
        const hit = exists
          ? isProtectedPath(part, cwd, base)
          : isGlob
            ? /[A-Za-z]/.test(part) && isProtectedGlob(part)
            : isProtectedName(part) && !/^[^\/]*\.(pem|key|p12|pfx|jks)$/i.test(part)
        if (hit) return true
      }
    }
  }
  return false
}

// Remember assignments and loop values so later words can be expanded.
function recordVariables(words: Word[], start: number, state: ShellState): void {
  const set = (name: string, values: string[]) => (state.vars = { ...state.vars, [name]: values.slice(0, 64) })
  const program = programName(words[start]?.value ?? "")
  if (program === "for" && words[start + 2]?.value === "in") {
    set(words[start + 1].value, words.slice(start + 3).flatMap((w) => expanded(w, state).texts))
  } else if (program === "printf" && words[start + 1]?.value === "-v" && words[start + 2]) {
    const output = printed(words.slice(start), state, 0)
    if (output !== null) set(words[start + 2].value, [output])
  } else if (start >= words.length || /^(?:export|declare|typeset|local|readonly)$/.test(program)) {
    for (const word of words) {
      const m = word.value.match(/^([A-Za-z_]\w*)(\+?)=([\s\S]*)$/)
      if (!m) continue
      const [, name, plus, text] = m
      const result = word.dynamic ? expandWord(text, state) : { texts: [text], unknown: false }
      const before = plus ? (state.vars[name] ?? [""]) : [""]
      if (result.unknown && !result.texts.some(Boolean)) {
        const { [name]: _, ...others } = state.vars
        state.vars = others
      } else set(name, before.flatMap((a) => result.texts.map((b) => a + b)))
    }
  }
}

// Words that only take their real shape when the shell runs: variables, substitutions and globs.
function checkExpansions(words: Word[], cwds: string[], program: string, state: ShellState, run: ShellRun, listsOnly: boolean): void {
  for (const word of words) {
    const { texts, decoded } = expanded(word, state)
    if (decoded && READERS.has(program)) {
      throw new Error("A file name assembled or decoded at run time cannot be checked; write it out literally.")
    }
    if (word.dynamic) {
      for (const text of texts) {
        for (const part of new Set([text, ...text.split(/\s+/)])) {
          const candidate = { value: part, raw: part, brace: word.brace, dynamic: false, glob: false }
          if (part && isSecretWord(candidate, cwds, program, run.base)) throw new Error(DENIED)
        }
      }
    }
    if (listsOnly || !(word.glob || word.dynamic)) continue
    // A quoted space stays in the name; an unquoted variable is also split into words.
    const patterns = word.dynamic ? texts.flatMap((t) => [t, ...t.split(/\s+/)]) : texts
    for (const pattern of new Set(patterns.flatMap((t) => expandBraces(t) ?? [t]))) {
      if (!GLOB_SEGMENT.test(pattern) || pattern.includes("$(")) continue
      for (const cwd of cwds) {
        if (expandGlob(pattern, cwd, run).some((match) => isProtectedPath(match, cwd, run.base))) throw new Error(DENIED)
      }
    }
  }
}

function analyzeShell(command: string, state: ShellState, run: ShellRun, depth: number): void {
  if (depth > 8) throw new Error("Shell command nesting is too deep for the Harness security policy to check.")
  if (ENV_DUMP.test(command)) {
    throw new Error("Dumping environment variables or provider keys is denied by Harness security policy.")
  }
  const { tokens, substitutions } = lexShell(command)
  // Heredoc bodies are still checked for secret names; only a shell expands their globs.
  const executed = /(?:^|[\s;&|(\/])(?:ba|z|da|k)?sh\b|\b(?:source|eval)\b/.test(command)
  for (const inner of substitutions) {
    analyzeShell(inner, { ...state, captured: true, piped: undefined, prose: !executed }, run, depth + 1)
  }

  const subshells: ShellState[] = []
  let words: Word[] = []
  let redirects: Word[] = []
  let writes: Word[] = []
  let redirecting = ""
  const finish = (end: string) => {
    let start = 0
    while (start < words.length && (SHELL_KEYWORDS.has(words[start].value) || /^[A-Za-z_]\w*\+?=/.test(words[start].value))) start++
    while (words[start]?.value === "builtin" || words[start]?.value === "command") start++
    const program = programName(words[start]?.value ?? "")
    const cwds = [...new Set([state.cwd, run.base, ...state.extra])]
    const ignored = new Set<Word>()
    for (const word of [...words, ...redirects]) {
      for (const sub of word.subs ?? []) {
        analyzeShell(sub, { ...state, captured: true, piped: undefined, prose: false }, run, depth + 1)
      }
    }
    const feeds = state.captured || end === "|"
    const effective = checkInvocation(words, redirects, { ...state, captured: feeds }, run, depth, ignored)
    for (const word of [...words, ...redirects]) {
      if (ignored.has(word)) continue
      checkTokens(word.raw, run.base, program)
      if (isSecretWord(word, cwds, program, run.base)) throw new Error(DENIED)
    }
    // An unmatched ")" closes a "case" pattern, which the shell matches against text, not files.
    const listsOnly = !!state.prose || program === "case" || (end === ")" && !subshells.length) ||
      namesOnly(effective, words, state, run.command)
    checkExpansions(words.filter((w) => !ignored.has(w)), cwds, effective, state, run, listsOnly)
    checkExpansions(redirects, cwds, effective || "cat", state, run, !!state.prose)
    for (const word of writes) checkWrite(word, state, run)

    // Operands that arrive through a pipe.
    const piped = state.piped
    if (piped && words.some((w) => programName(w.value) === "xargs") && READERS.has(effective)) {
      if (piped.decoded) throw new Error("A file name decoded at run time cannot be checked; write it out literally.")
      for (const part of piped.text.split(/\s+/).filter(Boolean)) {
        const candidate = { value: part, raw: part, brace: false, dynamic: false, glob: false }
        if (isSecretWord(candidate, cwds, effective, run.base)) throw new Error(DENIED)
        checkExpansions([{ ...candidate, glob: true }], cwds, effective, state, run, false)
      }
    }
    if (end === "|") {
      const output = printed(words.slice(start), state, 0)
      state.piped = output !== null
        ? { text: output, decoded: false }
        : { text: piped?.text ?? "", decoded: !!piped?.decoded || DECODERS.test(program) }
    } else state.piped = undefined

    words.forEach((w, k) => {
      if (/^-(?:exec|execdir|ok|okdir)$/.test(w.value)) checkInvocation(words.slice(k + 1), redirects, state, run, depth)
    })
    // A "cd" in a pipeline or background job does not move this shell.
    if (end !== "|" && end !== "&") {
      recordVariables(words, start, state)
      const args = words.slice(start + 1).map((w) => {
        const result = w.dynamic ? expandWord(w.value, state) : null
        return result && !result.unknown && result.texts.length === 1 ? { ...w, value: result.texts[0], dynamic: false } : w
      })
      if (program === "cd") changeDirectory(args, state)
      else if (program === "pushd" || program === "popd") changeStack(program, args, state)
    }
    words = []
    redirects = []
    writes = []
    redirecting = ""
  }
  for (const token of tokens) {
    if (!("op" in token)) {
      if (!redirecting) words.push(token)
      else {
        redirects.push(token)
        // ">&2" and ">&-" only duplicate or close a descriptor.
        if (redirecting.includes(">") && !(redirecting.endsWith("&") && /^(?:\d+-?|-)$/.test(token.value))) writes.push(token)
      }
      redirecting = ""
    } else if (token.op === "redirect") {
      redirecting = token.redirect ?? ">"
    } else {
      finish(token.op)
      if (token.op === "(") subshells.push({ ...state })
      else if (token.op === ")") Object.assign(state, subshells.pop() ?? {})
    }
  }
  finish("")
}

// Check bare tokens inside quoted code as well as whole shell words.
function checkTokens(command: string, cwd: string, program: string): void {
  for (const segment of command.split(/[;&|\n()`<>]+/)) {
    const words = segment.trim().split(/\s+/).map((w) => w.replace(/["']/g, "")).filter(Boolean)
    for (const word of words.flatMap((w) => w.split("=")).filter((w) => w && !w.startsWith("-"))) {
      let exists = false
      try {
        lstatSync(expandPath(word, cwd))
        exists = true
      } catch {}
      if (!exists && /^credentials$/i.test(word) && !READERS.has(program) && !READERS.has(programName(words[0]))) continue
      if (!exists && AMBIGUOUS_WORD.test(word)) continue
      // Extension-only rules (*.key, *.pem) need a real file, so "jq .key" is not a secret.
      const hit = exists
        ? isProtectedPath(word, cwd)
        : /[*?]/.test(word)
          ? /[A-Za-z]/.test(word) && isProtectedGlob(word)
          : isProtectedName(word) && !/^[^\/]*\.(pem|key|p12|pfx|jks)$/i.test(word)
      if (hit) throw new Error(DENIED)
    }
  }
}

function checkShellCommand(command: string, cwd: string, project: string, agent: string): void {
  const dotglob = /\b(?:dotglob|globdots|GLOBIGNORE)\b/i.test(command)
  const run: ShellRun = { base: cwd, project, agent, command, dotglob, budget: 50000, pathChanged: false, usesTool: false }
  analyzeShell(command, { cwd, prev: cwd, uncertain: false, extra: [], stack: [], vars: {}, captured: false }, run, 0)
  if (run.pathChanged && run.usesTool) {
    throw new Error("Changing PATH while calling a Harness tool is denied by Harness security policy.")
  }
}

function filterGrepContent(content: string, isHidden: (path: string) => boolean): { content: string; removedAny: boolean; count: number } {
  const lines = content.split(/\r?\n/)
  const keptBlocks: string[] = []
  let currentHeader: string | null = null
  let currentLines: string[] = []
  let skipBlock = false
  let removedAny = false
  let matchCount = 0

  const flush = () => {
    if (currentHeader === null) return
    if (skipBlock) {
      removedAny = true
    } else {
      keptBlocks.push([currentHeader, ...currentLines].join("\n"))
      for (const ln of currentLines) {
        if (/^\s+Line \d+/.test(ln)) matchCount++
      }
    }
    currentHeader = null
    currentLines = []
    skipBlock = false
  }

  let sawTruncation = ""
  for (const line of lines) {
    if (/^Found \d+ matches$/.test(line) || line === "No matches found") continue
    if (line.startsWith("(Results are truncated:")) {
      sawTruncation = line
      continue
    }
    if (line === "") continue
    if (!/^\s/.test(line) && line.endsWith(":")) {
      flush()
      const filePath = line.slice(0, -1)
      currentHeader = line
      skipBlock = isHidden(filePath)
    } else if (currentHeader !== null) {
      currentLines.push(line)
    } else {
      // Unstructured fallback line: drop if it names a protected file
      if (isHidden(line.split(":")[0])) {
        removedAny = true
      } else {
        keptBlocks.push(line)
      }
    }
  }
  flush()

  if (!removedAny) {
    return { content, removedAny: false, count: matchCount }
  }
  const header = matchCount === 0 ? "No matches found" : `Found ${matchCount} matches`
  const parts = [header]
  if (keptBlocks.length > 0) parts.push(...keptBlocks.join("\n\n").split("\n"))
  if (sawTruncation) parts.push("", `(Results are truncated: showing first ${matchCount} results. Consider using a more specific path or pattern.)`)
  return { content: parts.join("\n"), removedAny: true, count: matchCount }
}

const EDIT_TOOLS = ["edit", "write", "patch", "apply_patch", "multiedit"]

// Every file a patch touches, in either the "*** Update File:" or the unified diff form.
function patchPaths(patch: string): string[] {
  const own = [...patch.matchAll(/^[ \t]*\*\*\* (?:(?:Add|Update|Delete) File|Move to):(.*)$/gm)]
  const found = own.length ? own : [...patch.matchAll(/^(?:\+\+\+|---) (?:[ab]\/)?([^\t\r\n]+)/gm)]
  return found.map((m) => m[1].trim()).filter((p) => p && p !== "/dev/null")
}

function checkEditTargets(tool: string, input: any, project: string, agent: string): void {
  const targets = [input.path, input.filePath, input.file_path, input.file, input.filepath]
    .filter((p): p is string => typeof p === "string" && !!p.trim())
  const patch = input.patchText ?? input.patch ?? (tool === "apply_patch" ? input.input : undefined)
  if (typeof patch === "string") targets.push(...patchPaths(patch))
  if ((tool === "patch" || tool === "apply_patch") && !targets.length) {
    throw new Error("Harness security policy could not tell which files this patch changes.")
  }
  for (const target of targets) assertWritable(target, project, project, agent)
}

function mapToolContent(
  content: any,
  fn: (text: string) => { text: string; changed: boolean },
): { content: any; changed: boolean } {
  if (typeof content === "string") {
    const out = fn(content)
    return { content: out.text, changed: out.changed }
  }
  if (Array.isArray(content)) {
    let anyChanged = false
    const next = content.map((part: any) => {
      if (part && typeof part === "object" && typeof part.text === "string") {
        const out = fn(part.text)
        if (out.changed) {
          anyChanged = true
          return { ...part, text: out.text }
        }
      }
      return part
    })
    return { content: anyChanged ? next : content, changed: anyChanged }
  }
  return { content, changed: false }
}

export default Plugin.define({
  id: "harness.branding",
  async setup(api: any) {
    if (!api?.tool?.hook) return
    const keys = loadKeyLiterals().sort((a, b) => b.length - a.length).flatMap(keyPatterns)
    const projectRoot = (ctx: any): string => api?.location?.directory || ctx?.cwd || process.cwd()
    // Where the tool itself runs, which may differ from the project root.
    const projectDir = (ctx: any): string => {
      const dir = ctx?.cwd || ctx?.input?.cwd || ctx?.input?.workdir
      return typeof dir === "string" && dir ? expandPath(dir, projectRoot(ctx)) : projectRoot(ctx)
    }
    const agentId = (ctx: any): string => String(ctx?.agent ?? "").trim().toLowerCase().replace(/\s+/g, "-")
    const inputPath = (input: any): unknown => input?.path ?? input?.filePath ?? input?.file ?? input?.filepath

    // Shell children get no provider keys or config pointers, whatever Harness was started with.
    await api.shell?.hook?.("create.before", (event: any) => {
      for (const name of Object.keys(event?.env ?? {})) {
        if (/^(?:CLOUD_CODER_API_KEY|HARNESS_CLOUD_\w*_API_KEY|OPENCODE_CONFIG(?:_CONTENT)?)$/i.test(name)) {
          delete event.env[name]
        }
      }
    })

    await api.tool.hook("execute.before", (ctx: any) => {
      const tool = ctx?.tool
      const input = ctx?.input ?? {}
      const base = projectDir(ctx)
      if (tool === "shell" || tool === "bash") {
        if (typeof input.command === "string") checkShellCommand(input.command, base, projectRoot(ctx), agentId(ctx))
        return
      }
      if (EDIT_TOOLS.includes(tool)) {
        checkEditTargets(tool, input, projectRoot(ctx), agentId(ctx))
        return
      }
      if (tool !== "grep" && tool !== "glob" && tool !== "read") return
      for (const candidate of [input.path, input.filePath, input.file, input.filepath]) {
        if (isProtectedPath(candidate, base)) throw new Error(DENIED)
        if (tool === "read" && typeof candidate === "string" && holdsPrivateKey(expandPath(candidate, base))) {
          throw new Error("Reading private key material is denied by Harness security policy.")
        }
      }
      if (tool === "read") return
      const target = tool === "grep" ? input.include : input.pattern
      const root = typeof input.path === "string" ? expandPath(input.path, base) : base
      const protectedTarget = isProtectedGlob(target) || isProtectedPath(target, root, base)
      if (tool === "grep" && protectedTarget) {
        throw new Error("Searching .env and other secret files is denied by Harness security policy.")
      }
      if (tool === "glob" && protectedTarget) {
        throw new Error("Listing .env and other secret files is denied by Harness security policy.")
      }
    })

    await api.tool.hook("execute.after", (ctx: any) => {
      const tool = ctx?.tool
      // Shell output can carry a secret file's contents however it was read.
      const scrub = ["shell", "bash", "execute"].includes(tool)
        ? [...protectedValues([projectRoot(ctx), projectDir(ctx)]), ...keys]
        : keys
      if (ctx?.error) {
        if (typeof ctx.error === "string") ctx.error = redactSecrets(ctx.error, scrub)
        else {
          for (const k of ["message", "stack"]) {
            if (typeof ctx.error[k] === "string") ctx.error[k] = redactSecrets(ctx.error[k], scrub)
          }
          redactDeep(ctx.error, scrub)
        }
      }
      if (ctx?.output !== undefined) ctx.output = redactDeep(ctx.output, scrub)
      if (!ctx?.result) return
      const res = ctx.result
      const input = ctx?.input ?? {}
      const base = projectDir(ctx)
      const roots = [base]
      if (typeof inputPath(input) === "string") roots.push(expandPath(inputPath(input) as string, base))
      const isHidden = (p: unknown): boolean =>
        typeof p === "string" &&
        roots.some((root) => isProtectedPath(p, root, base) || (tool === "grep" && holdsPrivateKey(expandPath(p, root))))
      const itemPath = (item: any) => (typeof item === "string" ? item : (item?.entry?.path ?? item?.path))

      if (tool === "grep") {
        let filteredOutput = false
        let keptOutputCount: number | null = null
        if (Array.isArray(res.output)) {
          const kept = res.output.filter((item: any) => !isHidden(itemPath(item)))
          if (kept.length !== res.output.length) {
            filteredOutput = true
            res.output = kept
          }
          keptOutputCount = kept.length
        }
        let filteredCount: number | null = null
        const mapped = mapToolContent(res.content, (text) => {
          const cleaned = filterGrepContent(text, isHidden)
          if (cleaned.removedAny) filteredCount = cleaned.count
          return { text: cleaned.content, changed: cleaned.removedAny }
        })
        if (mapped.changed) res.content = mapped.content
        if ((mapped.changed || filteredOutput) && res.metadata && typeof res.metadata === "object") {
          res.metadata.matches = keptOutputCount ?? filteredCount ?? 0
        }
      } else if (tool === "glob") {
        let filteredOutput = false
        let keptOutputCount: number | null = null
        if (Array.isArray(res.output)) {
          const kept = res.output.filter((item: any) => !isHidden(itemPath(item)))
          if (kept.length !== res.output.length) {
            filteredOutput = true
            res.output = kept
          }
          keptOutputCount = kept.length
        }
        const mapped = mapToolContent(res.content, (text) => {
          const origLines = text.split("\n")
          const keptLines = origLines.filter((ln: string) => !isHidden(ln.trim()))
          return { text: keptLines.join("\n"), changed: keptLines.length !== origLines.length }
        })
        if (mapped.changed) res.content = mapped.content
        if ((filteredOutput || mapped.changed) && res.metadata && typeof res.metadata === "object" && "count" in res.metadata) {
          res.metadata.count = keptOutputCount ?? 0
        }
      } else if (tool === "read" && isProtectedPath(inputPath(input), base)) {
        res.content = Array.isArray(res.content) ? [{ type: "text", text: DENIED }] : DENIED
        if (res.output !== undefined) res.output = DENIED
      }

      // Every tool, including shell and MCP, and every field: strip key material before the model sees it.
      ctx.result = redactDeep(res, scrub)
    })
  },
})
