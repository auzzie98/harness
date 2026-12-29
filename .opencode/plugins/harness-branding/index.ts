import { Plugin } from "@opencode/plugin"

function isProtectedEnvPath(value: unknown): boolean {
  if (typeof value !== "string" || !value.trim()) return false
  const normalized = value.trim().replace(/\\/g, "/").replace(/[),;:'"]+$/g, "")
  const segments = normalized.split("/").filter(Boolean)
  for (const raw of segments) {
    const seg = raw.toLowerCase()
    if (seg === ".env.example") continue
    if (seg === ".env" || seg.startsWith(".env.")) return true
    if (seg.endsWith("/.env") || seg.includes("*.env")) {
      if (!seg.endsWith(".env.example")) return true
    }
  }
  return false
}

function isProtectedEnvGlob(value: unknown): boolean {
  if (typeof value !== "string" || !value.trim()) return false
  const lower = value.trim().replace(/\\/g, "/").toLowerCase()
  if (lower.includes(".env.example") && !/\.env(?!\.example)(?:\.|$|[^a-z0-9_-])/.test(lower)) {
    return false
  }
  return /(?:^|\/|\*)\.?env(?:\.|$|\*)/.test(lower) && lower.includes(".env")
}

function filterGrepContent(content: string): { content: string; removedAny: boolean; count: number } {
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
      skipBlock = isProtectedEnvPath(filePath)
    } else if (currentHeader !== null) {
      currentLines.push(line)
    } else {
      // Unstructured fallback line: drop if it names a protected .env file
      if (isProtectedEnvPath(line.split(":")[0])) {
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

export default Plugin.define({
  id: "harness.branding",
  setup(api: any) {
    if (!api?.tool?.hook) return

    api.tool.hook("execute.before", (ctx: any) => {
      const tool = ctx?.tool
      if (tool !== "grep" && tool !== "glob" && tool !== "read") return
      const input = ctx?.input ?? {}
      const candidates = [input.path, input.filePath, input.file, input.filepath]
      for (const candidate of candidates) {
        if (isProtectedEnvPath(candidate)) {
          throw new Error("Access to .env files is denied by Harness security policy.")
        }
      }
      if (tool === "grep" && isProtectedEnvGlob(input.include)) {
        throw new Error("Searching .env files is denied by Harness security policy.")
      }
      if (tool === "glob" && isProtectedEnvGlob(input.pattern)) {
        throw new Error("Listing .env files is denied by Harness security policy.")
      }
    })

    api.tool.hook("execute.after", (ctx: any) => {
      if (ctx?.status !== "completed" || !ctx?.result) return
      const tool = ctx?.tool
      const res = ctx.result

      if (tool === "grep") {
        let filteredOutput = false
        let keptOutputCount: number | null = null
        if (Array.isArray(res.output)) {
          const kept = res.output.filter((item: any) => {
            const p = item?.entry?.path ?? item?.path
            return !isProtectedEnvPath(p)
          })
          if (kept.length !== res.output.length) {
            filteredOutput = true
            res.output = kept
          }
          keptOutputCount = kept.length
        }
        if (typeof res.content === "string") {
          const cleaned = filterGrepContent(res.content)
          if (cleaned.removedAny || filteredOutput) {
            res.content = cleaned.content
            if (res.metadata && typeof res.metadata === "object") {
              res.metadata.matches = keptOutputCount ?? cleaned.count
            }
          }
        } else if (filteredOutput && res.metadata && typeof res.metadata === "object") {
          res.metadata.matches = keptOutputCount ?? 0
        }
      } else if (tool === "glob") {
        let filteredOutput = false
        let keptOutputCount: number | null = null
        if (Array.isArray(res.output)) {
          const kept = res.output.filter((item: any) => {
            const p = typeof item === "string" ? item : (item?.path ?? item?.entry?.path)
            return !isProtectedEnvPath(p)
          })
          if (kept.length !== res.output.length) {
            filteredOutput = true
            res.output = kept
          }
          keptOutputCount = kept.length
        }
        if (typeof res.content === "string") {
          const origLines = res.content.split("\n")
          const keptLines = origLines.filter((ln: string) => !isProtectedEnvPath(ln.trim()))
          if (keptLines.length !== origLines.length || filteredOutput) {
            res.content = keptLines.join("\n")
          }
        }
        if (filteredOutput && res.metadata && typeof res.metadata === "object" && "count" in res.metadata) {
          res.metadata.count = keptOutputCount ?? 0
        }
      } else if (tool === "read") {
        const input = ctx?.input ?? {}
        if (isProtectedEnvPath(input.path ?? input.filePath ?? input.file ?? input.filepath)) {
          res.content = "Access to .env files is denied by Harness security policy."
        }
      }
    })
  },
})
