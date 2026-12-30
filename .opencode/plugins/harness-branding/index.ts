import { Plugin } from "@opencode/plugin"
import { closeSync, lstatSync, openSync, opendirSync, readFileSync, readSync, readlinkSync, realpathSync, statSync } from "node:fs"
import { basename, dirname, isAbsolute, join, relative, resolve } from "node:path"
import { homedir } from "node:os"

const DENIED = "Access to .env files and other secret files is denied by Harness security policy."

const SECRET_FILES = [
  ".git-credentials",
  "secrets.yaml", "secrets.yml", "secrets.json", "secrets.toml", "secrets.txt",
  "secret.yaml", "secret.yml", "secret.json", "secret.txt", "token.txt", "tokens.txt",
  "api_key.txt", "apikey.txt", "api-key.txt", "auth_token.txt", "access_token.txt", "password.txt", "passwords.txt",
  "wallet.dat", "credentials", "credentials.ini", "credentials.cfg", "credentials.yaml", "credentials.yml",
  "credentials.toml", "credentials.txt",
]

// Name check only; symlinks are handled by isProtectedPath().
function isProtectedName(value: unknown): boolean {
  if (typeof value !== "string" || !value.trim()) return false
  const normalized = value.trim().replace(/\\/g, "/").replace(/[),;:'"]+$/g, "").toLowerCase()
  const segments = normalized.split("/").filter(Boolean)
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
  if (segments.slice(0, -1).some((d) => d === ".gnupg" || d === "private-keys-v1.d")) return true
  if (/^\.git-credentials\.|\.tfstate(?:\.|$)|\.secrets\.(?:ya?ml|json|toml)$/.test(name)) return true
  if (/\.(?:wallet|keystore|kdbx)$|firebase[-_]adminsdk.*\.json$/.test(name)) return true
  if (parent === ".aws" && name === "config") return true
  if (parent === "opencode" && (name === "api-profiles.json" || name === "cloud-coder.env")) return true
  if (parent === ".docker" && name === "config.json") return true
  if (name === ".netrc" || name === ".npmrc" || name === ".pypirc") return true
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
  "a.pem", "a.key", "a.p12", "a.pfx", "a.jks",
]
const SECRET_DIR_PROBES: [string, string][] = [
  [".aws", "credentials"], [".aws", "config"], [".docker", "config.json"], [".kube", "config"],
  ["gh", "hosts.yml"], ["gh", "hosts.yaml"], [".gnupg", "key"], ["private-keys-v1.d", "key"],
]
// A glob that also matches ordinary files ("*", "*.json") is not aimed at secrets; results are filtered later.
const BENIGN_PROBES = [
  "package.json", "tsconfig.json", "config.json", "index.ts", "identity.ts", "main.py", "app.js", "README.md",
  "notes.txt", "data.csv", "setup.py", "server.js", "styles.css", "config.yaml", "config.yml", "settings.toml", "settings.ini", "settings.cfg", "Makefile", ".gitignore", ".editorconfig", ".eslintrc", "id_rsa.pub",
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

const KEY_BLOCK_IN_FILE = /-----BEGIN [A-Z0-9 ]{0,40}PRIVATE KEY-----\r?\n(?:[A-Za-z-]+: .*\r?\n)*\r?\n?[A-Za-z0-9+\/=]{16,}/

const SCAN_CHUNK = 1024 * 1024
const SCAN_OVERLAP = 512
const SCAN_LIMIT = 16 * SCAN_CHUNK

function holdsPrivateKey(path: string): boolean {
  let fd: number | undefined
  try {
    const stat = statSync(path)
    if (!stat.isFile()) return false
    fd = openSync(path, "r")
    const buf = Buffer.alloc(Math.min(SCAN_CHUNK, stat.size + 1))
    // Overlapping chunks so a header straddling a boundary is still seen.
    for (let at = 0; at < SCAN_LIMIT; at += SCAN_CHUNK - SCAN_OVERLAP) {
      const size = readSync(fd, buf, 0, buf.length, at)
      if (KEY_BLOCK_IN_FILE.test(buf.toString("utf8", 0, size))) return true
      if (size < buf.length) break
    }
    return false
  } catch {
    return false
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
  [/-----BEGIN [A-Z0-9 ]{0,40}PRIVATE KEY-----(?:[\s\S]{0,20000}?-----END [A-Z0-9 ]{0,40}PRIVATE KEY-----|(?:\s*(?:Line \d+: |\d+: )?[A-Za-z0-9+\/=]{16,})*)/g, "[REDACTED]"],
  [/(?<![A-Za-z0-9+.-])([A-Za-z][A-Za-z0-9+.-]{0,31}:\/\/)(?!\[REDACTED\]@)[^\s\/?#'"`<>]+@/g, "$1[REDACTED]@"],
  [/\b(Bearer[ \t]+)[A-Za-z0-9._~+\/=-]{16,}/gi, "$1[REDACTED]"],
  [/\beyJ[A-Za-z0-9_-]{2,}\.[A-Za-z0-9_-]{2,}(?:\.[A-Za-z0-9_-]*)?/g, "[REDACTED]"],
  [/\b(?:AKIA|ASIA)[0-9A-Z]{16}\b/g, "[REDACTED]"],
  [/\b(?:(?:sk|pk|rk)-[A-Za-z0-9_-]{8,}|gh[pousr]_[A-Za-z0-9]{10,}|github_pat_[A-Za-z0-9_]{10,}|hf_[A-Za-z0-9]{16,}|xox[baprs]-[A-Za-z0-9-]{8,}|AIza[A-Za-z0-9_-]{20,}|glpat-[A-Za-z0-9_-]{10,}|npm_[A-Za-z0-9]{20,})/g, "[REDACTED]"],
]

const CLI_SECRET = /(?<![\w-])(--(?:password|passwd|passphrase|api-key|token|secret|auth-token|access-token|client-secret|user|proxy-user|cookie|oauth2-bearer)(?:=|[ \t]+)|-[puUb][ \t]*)(?!--)(?:"(?:\\.|[^"\\\r\n])*"|'[^'\r\n]*'|(?:\\.|[^\s\\;|&])+)/g

function redactSecrets(text: string, keys: RegExp[]): string {
  let out = text
  for (const pattern of keys) out = out.replace(pattern, "[REDACTED]")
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

function redactDeep(value: any, keys: RegExp[], depth = 0): any {
  if (typeof value === "string") return redactSecrets(value, keys)
  if (depth > 12 || !value || typeof value !== "object" || ArrayBuffer.isView(value)) return value
  for (const k of Object.keys(value)) {
    if (typeof value[k] === "string" && (/^(?:authorization|cookie|set-cookie)$/i.test(k) || UNAMBIGUOUS.test(k))) {
      value[k] = "[REDACTED]"
      continue
    }
    const next = redactDeep(value[k], keys, depth + 1)
    if (next !== value[k]) value[k] = next
  }
  return value
}

const HARNESS_TOOLS = ["harness-doc", "session-trace", "harness-schedule"]
const ENV_DUMP = /(?:^|[;&|(\n`])\s*(?:printenv\b|(?:env(?:\s+-0|\s+--null)?|set|export(?:\s+-p)?|declare\s+-[px]+|compgen\s+-[ev])\s*(?=$|[;&|)>\n`]))|\/proc\/[^\s\/]+\/environ|\$\{?!?(?:CLOUD_CODER_API_KEY|HARNESS_CLOUD_)/

type Word = { value: string; raw: string; brace: boolean; dynamic: boolean }
type Token = Word | { op: string }
// stack and extra are replaced, never mutated, so shallow copies isolate subshells.
type ShellState = { cwd: string; prev: string; uncertain: boolean; extra: string[]; stack: string[] }
type ShellRun = { base: string; pathChanged: boolean; usesTool: boolean }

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
  let inTick = false
  const heredocs: string[] = []
  let heredocNext = false
  const current = (): Word => (word ??= { value: "", raw: "", brace: false, dynamic: false })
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
    substitutions.push(tick ? body.replace(/\\([`\\$])/g, "$1") : body)
    return end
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
    } else if (c === "`") {
      flush()
      tokens.push({ op: inTick ? ")" : "(" })
      inTick = !inTick
    } else if (c === "<" || c === ">" || (c === "&" && src[i + 1] === ">")) {
      flush()
      const heredoc = c === "<" && src[i + 1] === "<" && src[i + 2] !== "<"
      while (/[<>&|]/.test(src[i + 1] ?? "")) i++
      if (heredoc) {
        if (src[i + 1] === "-") i++
        heredocNext = true
      }
      tokens.push({ op: "redirect" })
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
  const copy = cmd === "cp" || cmd === "rsync"
  const tar = cmd === "tar"
  const zip = cmd === "zip"
  if (!grep && !seven && !copy && !tar && !zip) return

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
    const takesValue = tar ? "fC" : grep ? "defmABC" : cmd === "cp" ? "t" : cmd === "rsync" ? "e" : ""
    for (let j = 0; j < flags.length; j++) {
      const f = flags[j]
      if ((tar && f === "c") || ((grep || zip || copy) && f === "r") ||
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

// Peel assignments, wrappers and interpreters until the program that actually runs.
function checkInvocation(words: Word[], redirects: Word[], state: ShellState, run: ShellRun, depth: number, ignored = new Set<Word>()): void {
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
      return
    }
    if (name === "eval") {
      analyzeShell(words.slice(i + 1).map((w) => w.value).join(" "), { ...here }, run, depth + 1)
      return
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
          return
        } else if (/^-[bBdEhiIOPqRsSuvx]*c/.test(value())) {
          const attached = value().slice(value().indexOf("c") + 1)
          checkCode(attached || (words[i + 1]?.value ?? ""), here, run)
          return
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
          analyzeShell(value(), { ...here }, run, depth + 1)
          ignored.add(words[i]) // The nested invocation checked its own operands and exclusions.
        }
        return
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
  }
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
      if (READERS.has(program) && /^\.(docker|ssh|kube|gnupg)$/.test(segments[segments.length - 1] ?? "")) return true
      const isGlob = !/\s/.test(part) && (/[*?\[]/.test(part) || (word.brace && /\{[^{}]*,[^{}]*\}/.test(part)))
      for (const cwd of cwds) {
        let exists = false
        try {
          lstatSync(expandPath(part, cwd))
          exists = true
        } catch {}
        if (!exists && /^credentials$/i.test(part) && !READERS.has(program)) continue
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

function analyzeShell(command: string, state: ShellState, run: ShellRun, depth: number): void {
  if (depth > 8) throw new Error("Shell command nesting is too deep for the Harness security policy to check.")
  if (ENV_DUMP.test(command)) {
    throw new Error("Dumping environment variables or provider keys is denied by Harness security policy.")
  }
  const { tokens, substitutions } = lexShell(command)
  for (const inner of substitutions) analyzeShell(inner, { ...state }, run, depth + 1)

  const subshells: ShellState[] = []
  let words: Word[] = []
  let redirects: Word[] = []
  let redirecting = false
  const finish = (end: string) => {
    let start = 0
    while (start < words.length && (SHELL_KEYWORDS.has(words[start].value) || /^[A-Za-z_]\w*\+?=/.test(words[start].value))) start++
    while (words[start]?.value === "builtin" || words[start]?.value === "command") start++
    const program = programName(words[start]?.value ?? "")
    const cwds = [...new Set([state.cwd, run.base, ...state.extra])]
    const ignored = new Set<Word>()
    checkInvocation(words, redirects, state, run, depth, ignored)
    for (const word of [...words, ...redirects]) {
      if (ignored.has(word)) continue
      checkTokens(word.raw, run.base, program)
      if (isSecretWord(word, cwds, program, run.base)) throw new Error(DENIED)
    }
    words.forEach((w, k) => {
      if (/^-(?:exec|execdir|ok|okdir)$/.test(w.value)) checkInvocation(words.slice(k + 1), redirects, state, run, depth)
    })
    // A "cd" in a pipeline or background job does not move this shell.
    if (end !== "|" && end !== "&") {
      if (program === "cd") changeDirectory(words.slice(start + 1), state)
      else if (program === "pushd" || program === "popd") changeStack(program, words.slice(start + 1), state)
    }
    words = []
    redirects = []
    redirecting = false
  }
  for (const token of tokens) {
    if (!("op" in token)) {
      ;(redirecting ? redirects : words).push(token)
      redirecting = false
    } else if (token.op === "redirect") {
      redirecting = true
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

function checkShellCommand(command: string, cwd: string): void {
  const run: ShellRun = { base: cwd, pathChanged: false, usesTool: false }
  analyzeShell(command, { cwd, prev: cwd, uncertain: false, extra: [], stack: [] }, run, 0)
  if (run.pathChanged && run.usesTool) {
    throw new Error("Changing PATH while calling a Harness tool is denied by Harness security policy.")
  }
}

function filterGrepContent(content: string, isHidden: (path: string) => boolean): { content: string; removedAny: boolean; count: number } {
  const lines = content.split("\n")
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
    const projectDir = (ctx: any): string =>
      ctx?.cwd || ctx?.input?.cwd || ctx?.input?.workdir || api?.location?.directory || process.cwd()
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
        if (typeof input.command === "string") checkShellCommand(input.command, base)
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
      if (ctx?.error) {
        if (typeof ctx.error === "string") ctx.error = redactSecrets(ctx.error, keys)
        else if (typeof ctx.error.message === "string") ctx.error.message = redactSecrets(ctx.error.message, keys)
      }
      if (!ctx?.result) return
      const tool = ctx?.tool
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

      // Every tool, including shell and MCP: strip key material before the model sees it.
      for (const field of ["output", "content", "metadata"]) {
        if (res[field] !== undefined) res[field] = redactDeep(res[field], keys)
      }
    })
  },
})
