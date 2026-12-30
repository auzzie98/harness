import { Plugin } from "@opencode/plugin"
import { closeSync, lstatSync, openSync, readFileSync, readSync, readlinkSync, realpathSync, statSync } from "node:fs"
import { basename, dirname, isAbsolute, join, resolve } from "node:path"
import { homedir } from "node:os"

const DENIED = "Access to .env files and other secret files is denied by Harness security policy."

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
  if (parent === ".aws" && (name === "credentials" || name === "config")) return true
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
  "a.pem", "a.key", "a.p12", "a.pfx", "a.jks",
]
const SECRET_DIR_PROBES: [string, string][] = [[".aws", "credentials"], [".aws", "config"], [".docker", "config.json"]]
// A glob that also matches ordinary files ("*", "*.json") is not aimed at secrets; results are filtered later.
const BENIGN_PROBES = [
  "package.json", "tsconfig.json", "config.json", "index.ts", "identity.ts", "main.py", "app.js", "README.md",
  "notes.txt", "data.csv", "setup.py", "server.js", "styles.css", "config.yaml", "Makefile", ".gitignore", ".editorconfig", ".eslintrc", "id_rsa.pub",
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

function isProtectedPath(value: unknown, base: string): boolean {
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
  return isProtectedName(real)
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

const COUNTERS =
  "max min input output prompt completion reasoning total num context ctx cache cached thought thinking budget used limit"
    .split(" ").map((w) => `(?<!${w}[_-])`).join("")
const SECRET_WORD =
  "(?:api[_-]?key|secret[_-]?access[_-]?key|secret[_-]?key|private[_-]?key|access[_-]?key|client[_-]?secret|secret|password|passwd|pwd|credentials?" +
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
  /(?:api[_-]?key|secret[_-]?access[_-]?key|secret[_-]?key|private[_-]?key|(?:access|refresh|auth|session|service|bearer)[_-]?token|client[_-]?secret|password|passwd|pwd|[_-](?:secret|token|credential))$/i
// Type annotations and references to other variables are code, not secrets.
const CODE_VALUE =
  /^(?:str|string|int|bool|boolean|bytes|number|any|never|object|optional|secretstr|required|[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+|(?:[A-Za-z]+_)*(?:key|token|secret|password|passwd))$/i

const SECRET_PATTERNS: [RegExp, string][] = [
  [/-----BEGIN [A-Z0-9 ]{0,40}PRIVATE KEY-----(?:[\s\S]{0,20000}?-----END [A-Z0-9 ]{0,40}PRIVATE KEY-----|(?:\s*(?:Line \d+: |\d+: )?[A-Za-z0-9+\/=]{16,})*)/g, "[REDACTED]"],
  [/(?<![A-Za-z0-9+.-])([A-Za-z][A-Za-z0-9+.-]{0,31}:\/\/)(?!\[REDACTED\]@)[^\s\/?#'"`<>]+@/g, "$1[REDACTED]@"],
  [/\b(authorization["']?[ \t]*[:=][ \t]*["']?(?:(?:Bearer|Basic|Token)[ \t]+)?)(?!Bearer\b|Basic\b|Token\b)[A-Za-z0-9._~+\/=-]{8,}/gi, "$1[REDACTED]"],
  [/\b(Bearer[ \t]+)[A-Za-z0-9._~+\/=-]{16,}/gi, "$1[REDACTED]"],
  [/\beyJ[A-Za-z0-9_-]{2,}\.[A-Za-z0-9_-]{2,}(?:\.[A-Za-z0-9_-]*)?/g, "[REDACTED]"],
  [/\b(?:AKIA|ASIA)[0-9A-Z]{16}\b/g, "[REDACTED]"],
  [/\b(?:(?:sk|pk|rk)-[A-Za-z0-9_-]{8,}|gh[pousr]_[A-Za-z0-9]{10,}|github_pat_[A-Za-z0-9_]{10,}|hf_[A-Za-z0-9]{16,}|xox[baprs]-[A-Za-z0-9-]{8,}|AIza[A-Za-z0-9_-]{20,}|glpat-[A-Za-z0-9_-]{10,}|npm_[A-Za-z0-9]{20,})/g, "[REDACTED]"],
]

function redactSecrets(text: string, keys: string[]): string {
  let out = text
  for (const key of keys) out = out.split(key).join("[REDACTED]")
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

function redactDeep(value: any, keys: string[], depth = 0): any {
  if (typeof value === "string") return redactSecrets(value, keys)
  if (depth > 12 || !value || typeof value !== "object" || ArrayBuffer.isView(value)) return value
  for (const k of Object.keys(value)) {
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
  "cat head tail less more grep egrep fgrep rg ag find tar zip gzip 7z cp mv rsync scp sftp base64 xxd od strings awk sed sort diff".split(" "),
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

// Peel assignments, wrappers and interpreters until the program that actually runs.
function checkInvocation(words: Word[], redirects: Word[], state: ShellState, run: ShellRun, depth: number): void {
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
        if (i < words.length) analyzeShell(value(), { ...here }, run, depth + 1)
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
        // The command now resolves its paths from there, so check them again.
        const rest = [...words.slice(i + 1), ...redirects]
        const reader = rest.map((w) => programName(w.value)).find((n) => READERS.has(n)) ?? ""
        if (here.cwd.split(/[\/\\]/).includes(".aws") || rest.some((w) => isSecretWord(w, [here.cwd], reader))) {
          throw new Error(DENIED)
        }
      }
      if (name === "env" && (key === "--split-string" || key === "-S")) {
        analyzeShell(argument, { ...here }, run, depth + 1)
      }
    }
    if (name === "timeout") i++
  }
  if (i < words.length) checkProgram(value(), here, run)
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

function isSecretWord(word: Word, cwds: string[], program: string): boolean {
  for (const text of new Set([word.value, word.raw])) {
    for (const part of text.split("=")) {
      if (!part || part.startsWith("-")) continue
      const segments = part.replace(/\\/g, "/").toLowerCase().split("/").filter(Boolean)
      if (segments.includes(".aws")) return true
      if (READERS.has(program) && /^\.(docker|ssh)$/.test(segments[segments.length - 1] ?? "")) return true
      const isGlob = !/\s/.test(part) && (/[*?\[]/.test(part) || (word.brace && /\{[^{}]*,[^{}]*\}/.test(part)))
      for (const cwd of cwds) {
        let exists = false
        try {
          lstatSync(expandPath(part, cwd))
          exists = true
        } catch {}
        const hit = exists
          ? isProtectedPath(part, cwd)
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
    for (const word of [...words, ...redirects]) {
      if (isSecretWord(word, cwds, program)) throw new Error(DENIED)
    }
    checkInvocation(words, redirects, state, run, depth)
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

// First pass: every bare token, including ones inside quoted code.
function checkTokens(command: string, cwd: string): void {
  for (const segment of command.split(/[;&|\n()`<>]+/)) {
    const words = segment.trim().split(/\s+/).map((w) => w.replace(/["']/g, "")).filter(Boolean)
    for (const word of words.flatMap((w) => w.split("=")).filter((w) => w && !w.startsWith("-"))) {
      let exists = false
      try {
        lstatSync(expandPath(word, cwd))
        exists = true
      } catch {}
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
  checkTokens(command, cwd)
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
    const keys = loadKeyLiterals()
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
      if (tool === "grep" && isProtectedGlob(input.include)) {
        throw new Error("Searching .env and other secret files is denied by Harness security policy.")
      }
      if (tool === "glob" && isProtectedGlob(input.pattern)) {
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
        roots.some((root) => isProtectedPath(p, root) || (tool === "grep" && holdsPrivateKey(expandPath(p, root))))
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
