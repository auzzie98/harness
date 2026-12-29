// Local config bridge between the dashboard and the Harness repo. Node built-ins only.
import crypto from 'node:crypto'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { PRIVILEGED_TOOLS, READ_ONLY_ROLES } from '../src/data.js'

// `subagent` is deliberately absent: its allow list is per-target and must never become "*".
const EDITABLE_TOOLS = ['read', 'glob', 'grep', 'shell', 'edit', 'question', 'websearch', 'webfetch', 'duckduckgo_*', 'fetch_*']
const ENV_RULES = [
  { resource: '*.env', effect: 'deny' },
  { resource: '*.env.*', effect: 'deny' },
  { resource: '*.env.example', effect: 'allow' },
]
// The launcher's private settings file. Only its INTERFACE line is read or written; it also holds an API key.
const ENV_FILE = path.join(os.homedir(), '.config/opencode/cloud-coder.env')
const FRONTMATTER = /^(---\r?\n)([\s\S]*?)(\r?\n---[ \t]*(?:\r?\n|$))/

class BadRequest extends Error {}

const unquote = (raw = '') => raw.trim().replace(/^(["'])(.*)\1$/, '$2')

// ---------- agent markdown ----------

function splitAgent(text) {
  const match = text.match(FRONTMATTER)
  if (!match) throw new BadRequest('Agent file has no frontmatter')
  return {
    open: match[1],
    lines: match[2].split(/\r?\n/),
    close: match[3],
    body: text.slice(match[0].length),
    eol: match[1].endsWith('\r\n') ? '\r\n' : '\n',
  }
}

// The `permissions:` block as [start, end) plus one chunk of source lines per rule.
function readRules(lines) {
  const start = lines.findIndex((l) => /^permissions:\s*$/.test(l))
  if (start < 0) return null
  let end = start + 1
  while (end < lines.length && !/^[^\s#-]/.test(lines[end])) end++
  const lead = []
  const rules = []
  for (const line of lines.slice(start + 1, end)) {
    if (/^\s*-\s/.test(line)) rules.push({ lines: [line] })
    else (rules.at(-1)?.lines ?? lead).push(line)
  }
  for (const rule of rules) {
    for (const line of rule.lines) {
      const field = line.match(/^\s*(?:-\s+)?(action|resource|effect):\s*(.+?)\s*$/)
      if (field) rule[field[1]] = unquote(field[2])
    }
  }
  return { start, end, lead, rules }
}

function formatRule(action, resource, effect) {
  const q = (v) => (/^[a-z_-]+$/.test(v) ? v : JSON.stringify(v))
  return {
    action,
    resource,
    effect,
    lines: [`  - action: ${q(action)}`, `    resource: ${JSON.stringify(resource)}`, `    effect: ${effect}`],
  }
}

const allows = (rules, action) => rules.filter((r) => r.action === action && r.effect === 'allow')

function parseAgent(file, text) {
  const id = path.basename(file, '.md')
  const { lines } = splitAgent(text)
  const get = (re) => unquote(lines.map((l) => l.match(re)?.[1]).find((v) => v !== undefined))
  const block = readRules(lines)
  const rules = block?.rules ?? []
  const tools = [...EDITABLE_TOOLS, 'subagent'].filter((t) => allows(rules, t).length)
  const temperature = get(/^\s+temperature:\s*(.+)$/)
  const maxTokens = get(/^\s+max_tokens:\s*(.+)$/)
  return {
    id,
    name: get(/^name:\s*(.+)$/) || id,
    description: get(/^description:\s*(.+)$/),
    mode: get(/^mode:\s*(.+)$/),
    file: `.opencode/agents/${id}.md`,
    temperature: temperature ? Number(temperature) : null,
    maxTokens: maxTokens ? Number(maxTokens) : null,
    tools,
    // Allowed only for specific resources, e.g. edit on TASKS.md.
    scopedTools: tools.filter((t) => !allows(rules, t).some((r) => r.resource === '*')),
    skills: allows(rules, 'skill').map((r) => r.resource),
    permissions: rules.map(({ action, resource, effect }) => ({ action, resource, effect })),
  }
}

function setRequestValue(lines, key, value) {
  const index = lines.findIndex((l) => new RegExp(`^\\s+${key}:`).test(l))
  if (index >= 0) {
    lines[index] = lines[index].replace(/:.*$/, `: ${value}`)
    return
  }
  let body = lines.findIndex((l) => /^\s+body:\s*$/.test(l))
  if (body < 0) {
    if (lines.some((l) => /^request:/.test(l))) throw new BadRequest(`Cannot place ${key}: unexpected request block`)
    lines.push('request:', '  body:')
    body = lines.length - 1
  }
  lines.splice(body + 1, 0, `    ${key}: ${value}`)
}

function toggleTool(rules, action, enabled) {
  if (!enabled) return rules.filter((r) => !(r.action === action && r.effect === 'allow'))
  const rest = rules.filter((r) => r.action !== action)
  // Last match wins, so scoped denies must follow the broad allow.
  const denies = rules.filter((r) => r.action === action && r.effect === 'deny' && r.resource !== '*')
  // Env files stay denied for anything that can see or change file contents; only read excepts the example.
  const env = ['read', 'glob', 'grep', 'edit'].includes(action)
    ? ENV_RULES.filter((e) => action === 'read' || e.effect === 'deny')
    : []
  return [
    ...rest,
    formatRule(action, '*', 'allow'),
    ...denies.filter((d) => !env.some((e) => e.resource === d.resource)),
    ...env.map((e) => formatRule(action, e.resource, e.effect)),
  ]
}

function editAgent(text, patch, skillIds) {
  const current = parseAgent(`${patch.id}.md`, text)
  const parts = splitAgent(text)
  const lines = [...parts.lines]

  if (patch.temperature !== undefined) {
    const t = patch.temperature
    if (typeof t !== 'number' || !(t >= 0 && t <= 2)) throw new BadRequest(`${patch.id}: temperature must be 0–2`)
    setRequestValue(lines, 'temperature', Math.round(t * 100) / 100)
  }
  if (patch.maxTokens !== undefined) {
    const n = patch.maxTokens
    if (!Number.isInteger(n) || n < 256 || n > 1_000_000) throw new BadRequest(`${patch.id}: max_tokens must be an integer from 256 to 1000000`)
    setRequestValue(lines, 'max_tokens', n)
  }

  if (patch.tools !== undefined || patch.skills !== undefined) {
    const block = readRules(lines)
    if (!block) throw new BadRequest(`${patch.id}: no permissions block to edit`)
    let rules = block.rules
    if (patch.tools !== undefined) {
      if (!Array.isArray(patch.tools)) throw new BadRequest(`${patch.id}: tools must be a list`)
      for (const tool of EDITABLE_TOOLS) {
        const enabled = patch.tools.includes(tool)
        // Scoped allow lists (e.g. individual shell commands) are left exactly as written.
        if (current.scopedTools.includes(tool)) continue
        if (enabled === current.tools.includes(tool)) continue
        if (enabled && READ_ONLY_ROLES.includes(patch.id) && PRIVILEGED_TOOLS.includes(tool)) {
          throw new BadRequest(`${patch.id} is a read-only role and cannot be granted ${tool}`)
        }
        rules = toggleTool(rules, tool, enabled)
      }
    }
    if (patch.skills !== undefined) {
      if (!Array.isArray(patch.skills)) throw new BadRequest(`${patch.id}: skills must be a list`)
      for (const skill of patch.skills) {
        if (current.skills.includes(skill)) continue
        if (!skillIds.includes(skill)) throw new BadRequest(`${patch.id}: unknown skill "${skill}"`)
        rules = [...rules.filter((r) => !(r.action === 'skill' && r.resource === skill)), formatRule('skill', skill, 'allow')]
      }
      rules = rules.filter((r) => !(r.action === 'skill' && r.effect === 'allow' && !patch.skills.includes(r.resource)))
    }
    lines.splice(block.start + 1, block.end - block.start - 1, ...block.lead, ...rules.flatMap((r) => r.lines))
  }

  return parts.open + lines.join(parts.eol) + parts.close + parts.body
}

// ---------- JSONC (edit single values in place so comments and layout survive) ----------

function parseJsonc(text) {
  let pos = 0
  const skip = () => {
    const match = /(?:\s|\/\/[^\n]*|\/\*[\s\S]*?\*\/)*/y
    match.lastIndex = pos
    pos += match.exec(text)[0].length
  }
  const token = (re) => {
    re.lastIndex = pos
    const match = re.exec(text)
    if (!match) throw new Error(`Invalid JSONC at offset ${pos}`)
    pos += match[0].length
    return match[0]
  }
  const string = () => JSON.parse(token(/"(?:\\.|[^"\\])*"/y))
  const value = () => {
    skip()
    const start = pos
    const open = text[pos]
    const node = { start }
    if (open === '{' || open === '[') {
      const close = open === '{' ? '}' : ']'
      node.value = open === '{' ? {} : []
      if (open === '{') node.props = {}
      pos++
      for (;;) {
        skip()
        if (text[pos] === close) break
        if (open === '{') {
          const key = string()
          skip()
          token(/:/y)
          node.props[key] = value()
          node.value[key] = node.props[key].value
        } else {
          node.value.push(value().value)
        }
        skip()
        if (text[pos] === ',') pos++
        else if (text[pos] !== close) throw new Error(`Invalid JSONC at offset ${pos}`)
      }
      pos++
    } else if (open === '"') {
      node.value = string()
    } else {
      node.value = JSON.parse(token(/-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?|true|false|null/y))
    }
    node.end = pos
    return node
  }
  return value()
}

function setJsonc(text, keys, next) {
  let node = parseJsonc(text)
  let depth = 0
  while (depth < keys.length && node.props?.[keys[depth]]) node = node.props[keys[depth++]]
  if (depth === keys.length) return text.slice(0, node.start) + JSON.stringify(next) + text.slice(node.end)
  if (!node.props) throw new BadRequest(`opencode.jsonc: cannot set ${keys.join('.')}`)
  const wrapped = keys.slice(depth + 1).reduceRight((inner, key) => ({ [key]: inner }), next)
  const indent = text.slice(0, node.start).split('\n').at(-1).match(/^\s*/)[0] + '  '
  const comma = Object.keys(node.props).length ? ',' : ''
  const entry = `\n${indent}${JSON.stringify(keys[depth])}: ${JSON.stringify(wrapped)}${comma}`
  return text.slice(0, node.start + 1) + entry + text.slice(node.start + 1)
}

// ---------- repo ----------

const readEnv = (envFile) => (fs.existsSync(envFile) ? fs.readFileSync(envFile, 'utf8') : '')

// Same line rules as load_env_vars() in harness_cli.py.
function envAssignment(line) {
  const text = line.trim().replace(/^export /, '').trim()
  const at = text.indexOf('=')
  if (text.startsWith('#') || at < 0) return null
  return { key: text.slice(0, at).trim(), value: unquote(text.slice(at + 1)) }
}

// The last assignment wins, as in the CLI.
function readInterface(envFile) {
  const last = readEnv(envFile).split(/\r?\n/).map(envAssignment).findLast((a) => a?.key === 'INTERFACE')
  return last?.value.trim().toLowerCase() === 'frontend' ? 'frontend' : 'cli'
}

export function readConfig(root, envFile = ENV_FILE) {
  const agentsDir = path.join(root, '.opencode/agents')
  const skillsDir = path.join(root, '.opencode/skills')
  const agents = fs
    .readdirSync(agentsDir)
    .filter((f) => f.endsWith('.md'))
    .sort()
    .map((f) => parseAgent(f, fs.readFileSync(path.join(agentsDir, f), 'utf8')))
  const skills = fs.existsSync(skillsDir)
    ? fs
        .readdirSync(skillsDir)
        .filter((d) => fs.existsSync(path.join(skillsDir, d, 'SKILL.md')))
        .sort()
    : []
  const json = parseJsonc(fs.readFileSync(path.join(root, 'opencode.jsonc'), 'utf8')).value
  return {
    workspace: root,
    platform: process.platform,
    interface: readInterface(envFile),
    agents,
    skills,
    model: json.model?.model ?? '',
    providerID: json.model?.providerID ?? '',
    serverUrl: json.providers?.local?.settings?.baseURL ?? '',
    mcp: Object.entries(json.mcp?.servers ?? {}).map(([id, s]) => ({
      id,
      type: s.type ?? 'local',
      command: Array.isArray(s.command) ? s.command.join(' ') : (s.url ?? ''),
    })),
  }
}

export function writeConfig(root, patch, envFile = ENV_FILE) {
  const before = readConfig(root, envFile)
  const pending = new Map()

  for (const agentPatch of patch.agents ?? []) {
    // Ids are matched against the directory listing, so they can never escape it.
    const agent = before.agents.find((a) => a.id === agentPatch?.id)
    if (!agent) throw new BadRequest(`Unknown agent "${agentPatch?.id}"`)
    const file = path.join(root, agent.file)
    pending.set(file, editAgent(fs.readFileSync(file, 'utf8'), agentPatch, before.skills))
  }

  const jsoncFile = path.join(root, 'opencode.jsonc')
  const original = fs.readFileSync(jsoncFile, 'utf8')
  let jsonc = original
  if (patch.model !== undefined) {
    if (typeof patch.model !== 'string' || !/^[\w.:/-]+$/.test(patch.model)) throw new BadRequest('Invalid model id')
    jsonc = setJsonc(jsonc, ['model', 'model'], patch.model)
  }
  if (jsonc !== original) pending.set(jsoncFile, jsonc)

  if (patch.interface !== undefined) {
    if (!['cli', 'frontend'].includes(patch.interface)) throw new BadRequest('interface must be "cli" or "frontend"')
    if (!fs.existsSync(envFile)) {
      fs.mkdirSync(path.dirname(envFile), { recursive: true })
      fs.writeFileSync(envFile, '', { flag: 'wx', mode: 0o600 })
    }
    const kept = readEnv(envFile).split('\n').filter((l) => envAssignment(l)?.key !== 'INTERFACE')
    while (kept.at(-1) === '') kept.pop()
    pending.set(envFile, [...kept, `export INTERFACE='${patch.interface}'`, ''].join('\n'))
  }

  // Everything validated above; only now touch disk.
  for (const [file, content] of pending) {
    if (content === fs.readFileSync(file, 'utf8')) continue
    // Unguessable name plus exclusive create, so a planted file or symlink is never written through.
    const tmp = `${file}.tmp-${crypto.randomBytes(8).toString('hex')}`
    try {
      fs.writeFileSync(tmp, content, { flag: 'wx', mode: fs.statSync(file).mode })
      fs.renameSync(tmp, file)
    } catch (error) {
      if (error.code !== 'EEXIST') fs.rmSync(tmp, { force: true })
      throw error
    }
  }
  return readConfig(root, envFile)
}

// ---------- HTTP ----------

// This API can grant agents shell access, so only same-origin requests from this machine get through.
function isLocalRequest(req) {
  const host = req.headers.host ?? ''
  const origin = req.headers.origin
  return (
    /^(localhost|127\.0\.0\.1|\[::1\])(:\d+)?$/.test(host) &&
    ['127.0.0.1', '::1', '::ffff:127.0.0.1'].includes(req.socket.remoteAddress) &&
    (!origin || origin === `http://${host}`)
  )
}

async function readBody(req) {
  let raw = ''
  for await (const chunk of req) {
    raw += chunk
    if (raw.length > 100_000) throw new BadRequest('Request body too large')
  }
  try {
    const body = JSON.parse(raw)
    if (body && typeof body === 'object') return body
  } catch {
    // fall through
  }
  throw new BadRequest('Body must be a JSON object')
}

export function configApi(root) {
  const handle = async (req, res) => {
    const send = (status, data) => {
      res.writeHead(status, { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' })
      res.end(JSON.stringify(data))
    }
    try {
      if (!isLocalRequest(req)) return send(403, { error: 'Local same-origin requests only' })
      if (req.method === 'GET') return send(200, readConfig(root))
      if (req.method !== 'POST') return send(405, { error: 'Method not allowed' })
      if (!req.headers['content-type']?.startsWith('application/json')) return send(415, { error: 'Expected application/json' })
      return send(200, writeConfig(root, await readBody(req)))
    } catch (error) {
      return send(error instanceof BadRequest ? 400 : 500, { error: error.message })
    }
  }
  const mount = (server) => {
    server.middlewares.use('/api/config', handle)
  }
  return { name: 'harness-config-api', configureServer: mount, configurePreviewServer: mount }
}
