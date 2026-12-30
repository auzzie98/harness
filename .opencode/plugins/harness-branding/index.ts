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

// Does a glob (pattern / include / shell word) aim at secret files?
function isProtectedGlob(value: unknown): boolean {
  if (typeof value !== "string" || !value.trim()) return false
  const brace = value.match(/\{([^{}]*)\}/)
  if (brace) return brace[1].split(",").slice(0, 32).some((alt) => isProtectedGlob(value.replace(brace[0], () => alt)))
  return isProtectedName(value.replace(/[*?]/g, "")) || isProtectedName(value.replace(/[*?]+/g, "x"))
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

function holdsPrivateKey(path: string): boolean {
  let fd: number | undefined
  try {
    if (!statSync(path).isFile()) return false
    fd = openSync(path, "r")
    const buf = Buffer.alloc(1024 * 1024)
    return KEY_BLOCK_IN_FILE.test(buf.toString("utf8", 0, readSync(fd, buf, 0, buf.length, 0)))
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

const SECRET_WORD =
  "(?:api[_-]?key|secret[_-]?access[_-]?key|secret[_-]?key|private[_-]?key|access[_-]?key|client[_-]?secret|secret|password|passwd|credentials?" +
  "|(?:access|refresh|auth|session)[_-]?token" +
  "|(?<=[_-])(?<!max_)(?<!input_)(?<!output_)(?<!prompt_)(?<!completion_)(?<!reasoning_)(?<!total_)(?<!num_)(?:token|cred|pwd|pass))"
const ASSIGNMENT = new RegExp(
  "(?<![A-Za-z0-9_-])([A-Za-z0-9_-]{0,64}?" + SECRET_WORD + ")([\"']?[ \\t]*[:=][ \\t]*)" +
    "(?:([\"'])([^\"'\\r\\n]{3,})\\3|([^\\s\"'`,;(){}\\[\\]<>]{3,})(?![(\\[{]))",
  "gi",
)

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
    // Unquoted values are usually code; only ENV_STYLE names or digit-bearing literals count.
    if (bare !== undefined && !/^[A-Z0-9_]+$/.test(name) && !(/\d/.test(bare) && !bare.includes("."))) return all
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

const HARNESS_TOOLS = ["harness-doc", "session-trace"]
const ENV_DUMP = /(?:^|[;&|(\n`])\s*(?:printenv\b|(?:env(?:\s+-0|\s+--null)?|set|export(?:\s+-p)?|declare\s+-[px]+|compgen\s+-[ev])\s*(?=$|[;&|)>\n`]))|\/proc\/[^\s\/]+\/environ|\$\{?!?(?:CLOUD_CODER_API_KEY|HARNESS_CLOUD_)/

function checkShellCommand(command: string, cwd: string): void {
  if (ENV_DUMP.test(command)) {
    throw new Error("Dumping environment variables or provider keys is denied by Harness security policy.")
  }
  const install = process.env.HARNESS_INSTALL_DIR
  for (const segment of command.split(/[;&|\n()`<>]+/)) {
    const words = segment.trim().split(/\s+/).map((w) => w.replace(/["']/g, "")).filter(Boolean)
    // The program being run: skip assignments, wrappers, interpreters and their flags.
    const program = words.find(
      (w) => !/^(?:[A-Za-z_]\w*=.*|-.*|env|exec|command|nohup|time|sudo|source|\.|bash|sh|zsh|py|python[\d.]*|(?:\/usr)?\/bin\/(?:env|bash|sh|python[\d.]*))$/.test(w),
    )
    if (program) {
      const name = basename(program.replace(/\\/g, "/")).replace(/\.(cmd|bat|exe)$/i, "")
      if (HARNESS_TOOLS.includes(name) && /[\/\\]/.test(program)) {
        const own = install ? realish(join(install, "bin", name)) : ""
        if (realish(expandPath(program, cwd)).replace(/\.(cmd|bat|exe)$/i, "") !== own) {
          throw new Error(`Only the Harness install's ${name} may run; call it as plain '${name}'.`)
        }
      }
    }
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
