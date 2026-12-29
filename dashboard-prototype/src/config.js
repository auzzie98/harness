// Talking to /api/config, diffing edits, and building the launch command.
import { DEFAULT_CONFIG, INITIAL_AGENTS, SKILLS } from './data'

export const PREVIEW = {
  live: false,
  workspace: '.',
  platform: '',
  interface: 'cli',
  skills: SKILLS,
  agents: INITIAL_AGENTS,
  ...DEFAULT_CONFIG,
}

// Repo values win; curated display names and roles come from the defaults.
function toState(data) {
  return {
    ...data,
    live: true,
    agents: data.agents.map((agent) => {
      const known = INITIAL_AGENTS.find((a) => a.id === agent.id)
      return {
        ...agent,
        name: known?.name ?? agent.name,
        role: known?.role ?? agent.mode,
        temperature: agent.temperature ?? known?.temperature ?? 0.4,
        maxTokens: agent.maxTokens ?? known?.maxTokens ?? 4096,
      }
    }),
  }
}

async function request(options) {
  const res = await fetch('/api/config', options)
  // A static host answers with HTML or a 404, which means there is no API here.
  if (!res.headers.get('content-type')?.includes('application/json')) throw new Error('Config API unavailable')
  const data = await res.json()
  if (!res.ok) throw new Error(data.error || `Request failed (${res.status})`)
  return toState(data)
}

export const fetchConfig = () => request()

export const postConfig = (patch) =>
  request({ method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(patch) })

const sameSet = (a, b) => a.length === b.length && a.every((x) => b.includes(x))

// Only changed fields are sent, so edits made on disk in the meantime are not overwritten.
export function buildPatch(saved, draft) {
  const patch = {}
  const agents = draft.agents.flatMap((agent) => {
    const before = saved.agents.find((a) => a.id === agent.id)
    const change = {}
    for (const key of ['temperature', 'maxTokens']) if (agent[key] !== before[key]) change[key] = agent[key]
    for (const key of ['tools', 'skills']) if (!sameSet(agent[key], before[key])) change[key] = agent[key]
    return Object.keys(change).length ? [{ id: agent.id, ...change }] : []
  })
  if (agents.length) patch.agents = agents
  for (const key of ['model', 'interface']) if (draft[key] !== saved[key]) patch[key] = draft[key]
  return patch
}

function quote(value, platform) {
  if (/^[\w./:@-]+$/.test(value)) return value
  return platform === 'win32' ? `"${value}"` : `'${value.replaceAll("'", "'\\''")}'`
}

export function launchCommand({ dir, stack, mode, localModel, apiProfile, apiModel }, platform) {
  const flags = [['--dir', dir], ['--stack', stack]]
  if (mode !== 'cloud') flags.push(['--local-model', localModel])
  if (mode !== 'local') flags.push(['--api-profile', apiProfile], ['--api-model', apiModel])
  const args = flags.filter(([, value]) => value.trim()).map(([flag, value]) => `${flag} ${quote(value.trim(), platform)}`)
  return ['harness', ...args, mode].join(' ')
}
