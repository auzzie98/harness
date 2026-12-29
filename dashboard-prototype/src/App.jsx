import { useEffect, useRef, useState } from 'react'
import {
  Bot,
  ChevronDown,
  CircleAlert,
  CircleCheck,
  Command,
  Cpu,
  Info,
  Layers,
  RotateCcw,
  Server,
  Settings2,
  ShieldCheck,
  Sparkles,
  Users,
} from 'lucide-react'
import { STACKS } from './data'
import { buildPatch, fetchConfig, postConfig, PREVIEW } from './config'
import { cn } from './components/ui'
import StackSelector from './components/StackSelector'
import AgentCard from './components/AgentCard'
import EnvironmentPanel from './components/EnvironmentPanel'
import LaunchBar from './components/LaunchBar'

const INITIAL_EXPANDED = { 'chief-of-staff': true }

const INITIAL_LAUNCH = { dir: '', stack: 'team', mode: 'local', localModel: '', apiProfile: '', apiModel: '' }

const STACK_TABS = [
  { id: 'team', label: 'Full Team', icon: Users },
  { id: 'dual', label: 'Dual', icon: Layers },
  { id: 'solo', label: 'Solo', icon: Sparkles },
]

const STATUS_LABEL = { live: 'Live repo', preview: 'Preview mode', loading: 'Connecting…' }

export default function App() {
  const [status, setStatus] = useState('loading')
  const [saved, setSaved] = useState(PREVIEW)
  const [draft, setDraft] = useState(PREVIEW)
  const [launch, setLaunch] = useState(INITIAL_LAUNCH)
  const [expanded, setExpanded] = useState(INITIAL_EXPANDED)
  const [notice, setNotice] = useState(null)
  const [saving, setSaving] = useState(false)
  const noticeTimer = useRef()

  const showNotice = (message, tone = 'success') => {
    window.clearTimeout(noticeTimer.current)
    setNotice({ message, tone })
    noticeTimer.current = window.setTimeout(() => setNotice(null), tone === 'error' ? 6000 : 2500)
  }

  const load = (config) => {
    setSaved(config)
    setDraft(config)
  }

  useEffect(() => {
    fetchConfig().then(
      (config) => {
        load(config)
        setLaunch((prev) => ({ ...prev, dir: prev.dir || config.workspace }))
        setStatus('live')
      },
      (error) => {
        setStatus('preview')
        // A broken repo config must not look like a plain static build.
        if (error.message !== 'Config API unavailable') showNotice(error.message, 'error')
      },
    )
  }, [])

  const { stack } = launch
  const { agents } = draft
  const dirty = Object.keys(buildPatch(saved, draft)).length > 0
  const stacks = STACKS.map((s) => ({ ...s, agents: s.agents.filter((id) => agents.some((a) => a.id === id)) }))
  const activeStack = stacks.find((s) => s.id === stack)
  const visibleAgents = activeStack.agents.map((id) => agents.find((a) => a.id === id))
  const otherAgents = agents.filter((a) => !activeStack.agents.includes(a.id))
  const writerMissing = status === 'live' && !agents.some((a) => a.id === 'writer')

  // Mirrors the launcher: which roles go to the API depends on mode and stack.
  const providerFor = (id) => {
    if (launch.mode === 'cloud' || (launch.mode === 'api' && stack === 'solo')) return 'cloud'
    return launch.mode === 'api' && activeStack.apiAgents.includes(id) ? 'api' : 'local'
  }
  const modelFor = (provider) =>
    provider === 'local' ? launch.localModel || draft.model : launch.apiModel || launch.apiProfile || 'saved API profile'

  const visibleLocal = visibleAgents.filter((a) => providerFor(a.id) === 'local').length

  const updateDraft = (patch) => setDraft((prev) => ({ ...prev, ...patch }))
  const updateAgent = (id, patch) =>
    setDraft((prev) => ({ ...prev, agents: prev.agents.map((a) => (a.id === id ? { ...a, ...patch } : a)) }))
  const updateLaunch = (patch) => setLaunch((prev) => ({ ...prev, ...patch }))

  const toggleExpanded = (id) => setExpanded((prev) => ({ ...prev, [id]: !prev[id] }))

  const changeStack = (nextStack) => {
    if (nextStack === stack) return
    updateLaunch({ stack: nextStack })
    const target = STACKS.find((s) => s.id === nextStack)
    setExpanded(target?.startAgent ? { [target.startAgent]: true } : {})
  }

  const resetAll = () => {
    setDraft(saved)
    setLaunch({ ...INITIAL_LAUNCH, dir: status === 'live' ? saved.workspace : '' })
    setExpanded(INITIAL_EXPANDED)
    showNotice(status === 'live' ? 'Unsaved edits discarded' : 'Defaults restored')
  }

  const save = async () => {
    if (status !== 'live') return showNotice('Preview mode: run “npm run dev” to write configuration', 'error')
    const patch = buildPatch(saved, draft)
    if (!Object.keys(patch).length) return showNotice('No changes to save')
    setSaving(true)
    try {
      load(await postConfig(patch))
      showNotice('Configuration saved to the repo')
    } catch (error) {
      showNotice(`Save failed: ${error.message}`, 'error')
    } finally {
      setSaving(false)
    }
  }

  const card = (agent) => (
    <AgentCard
      key={agent.id}
      agent={agent}
      savedTools={saved.agents.find((a) => a.id === agent.id).tools}
      provider={providerFor(agent.id)}
      model={modelFor(providerFor(agent.id))}
      skills={draft.skills}
      expanded={!!expanded[agent.id]}
      onToggle={toggleExpanded}
      onChange={updateAgent}
    />
  )

  const stats = [
    { label: 'Active roles', value: visibleAgents.length, icon: Users, tone: 'text-accent' },
    { label: 'Local agents', value: visibleLocal, icon: Cpu, tone: 'text-mint' },
    { label: 'MCP servers', value: draft.mcp.length, icon: Server, tone: 'text-violet-300' },
  ]

  return (
    <div className="min-h-screen">
      {/* Top bar */}
      <header className="sticky top-0 z-30 border-b border-line/80 bg-canvas/80 backdrop-blur-xl">
        <div className="mx-auto flex h-14 max-w-[1400px] items-center gap-3 px-4 sm:px-6 lg:px-8">
          <div className="flex items-center gap-2.5">
            <span className="flex size-7 items-center justify-center rounded-lg border border-accent/30 bg-accent/10">
              <Command className="size-3.5 text-accent" strokeWidth={2.4} />
            </span>
            <div className="leading-tight">
              <div className="flex items-center gap-1.5 text-[13px] font-semibold tracking-tight text-zinc-50">
                Harness
                <span className="rounded border border-line bg-surface-2 px-1.5 py-px text-[9.5px] font-medium uppercase tracking-wider text-zinc-500">
                  Pre-launch
                </span>
              </div>
              <div className="text-[10.5px] text-zinc-500">Configuration Dashboard</div>
            </div>
          </div>

          <nav className="ml-auto hidden items-center gap-0.5 text-[12px] font-medium md:flex">
            {[
              { id: 'stacks', label: 'Stacks', icon: Layers },
              { id: 'agents', label: 'Agents', icon: Bot },
              { id: 'env', label: 'Environment', icon: Settings2 },
            ].map((item) => {
              const Icon = item.icon
              return (
                <a
                  key={item.id}
                  href={`#${item.id}`}
                  className="focus-ring flex items-center gap-1.5 rounded-md px-2.5 py-1.5 text-zinc-400 transition-colors hover:bg-surface-2 hover:text-zinc-100"
                >
                  <Icon className="size-3.5" />
                  {item.label}
                </a>
              )
            })}
          </nav>

          <div className="ml-auto flex items-center gap-2 md:ml-0">
            <span
              title={status === 'live' ? draft.workspace : 'Built-in defaults; nothing is read or written'}
              className="inline-flex items-center gap-1.5 rounded-md border border-line bg-surface px-2 py-1 text-[10.5px] text-zinc-500"
            >
              <span
                className={cn(
                  'size-1.5 rounded-full',
                  status === 'live' ? 'bg-mint' : status === 'preview' ? 'bg-amber' : 'bg-zinc-600',
                )}
              />
              {STATUS_LABEL[status]}
            </span>
            <button
              type="button"
              onClick={resetAll}
              disabled={saving}
              className="focus-ring inline-flex h-8 items-center gap-1.5 rounded-lg border border-line bg-surface px-2.5 text-[12px] font-medium text-zinc-400 transition-colors hover:border-zinc-700 hover:text-zinc-100"
            >
              <RotateCcw className="size-3.5" />
              <span className="hidden sm:inline">Reset</span>
            </button>
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-[1400px] space-y-5 px-4 pb-48 pt-6 sm:px-6 lg:px-8">
        {/* Hero */}
        <div className="flex flex-col gap-4 xl:flex-row xl:items-center xl:justify-between">
          <div className="max-w-2xl">
            <div className="mb-1.5 inline-flex items-center gap-1.5 rounded-full border border-line bg-surface px-2.5 py-0.5 text-[10.5px] font-medium text-zinc-500">
              <ShieldCheck className="size-3 text-accent" />
              Everything local · env files stay denied
            </div>
            <h1 className="text-[26px] font-semibold leading-tight tracking-[-0.02em] text-zinc-50 sm:text-[30px]">
              Pre-launch Configuration
            </h1>
            <p className="mt-1.5 text-[13px] leading-relaxed text-zinc-500">
              Tune the agent stack, sampling, tool and skill whitelists, and runtime environment before the session
              starts. Save writes to the repo; then copy the launch command.
            </p>
          </div>

          <div className="grid grid-cols-3 gap-2.5 xl:min-w-[440px]">
            {stats.map((stat) => {
              const Icon = stat.icon
              return (
                <div key={stat.label} className="rounded-lg border border-line bg-surface px-3 py-2.5">
                  <div className="flex items-center gap-1.5 text-[10.5px] text-zinc-500">
                    <Icon className={cn('size-3', stat.tone)} />
                    {stat.label}
                  </div>
                  <div className="mono mt-1 text-lg font-semibold tracking-tight text-zinc-100">{stat.value}</div>
                </div>
              )
            })}
          </div>
        </div>

        {/* Edits are blocked while loading or saving, since the incoming config would overwrite them. */}
        <fieldset disabled={status === 'loading' || saving} className="min-w-0 space-y-5">
          {/* 1. Stack Selection */}
          <div id="stacks" className="scroll-mt-20">
            <StackSelector stacks={stacks} value={stack} onChange={changeStack} />
          </div>

          {/* 2. Agents */}
          <section id="agents" className="scroll-mt-20 space-y-3">
            <div className="flex flex-col gap-3 px-1 sm:flex-row sm:items-end sm:justify-between">
              <div>
                <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                  <Bot className="size-4 text-accent" />
                  <h2 className="text-[15px] font-semibold tracking-tight text-zinc-50">Agent Configuration</h2>
                  <span className="mono rounded-md border border-line bg-surface-2 px-1.5 py-0.5 text-[10px] text-zinc-500">
                    {visibleAgents.length} active role{visibleAgents.length === 1 ? '' : 's'}
                  </span>
                </div>
                <p className="mt-0.5 text-[12px] text-zinc-500">
                  Click a role to edit its temperature, token budget, tools, and skills.
                </p>
              </div>

              <div className="flex items-center gap-1 self-start rounded-lg border border-line bg-surface p-0.5 sm:self-auto">
                {STACK_TABS.map((tab) => {
                  const Icon = tab.icon
                  const active = tab.id === stack
                  return (
                    <button
                      key={tab.id}
                      type="button"
                      onClick={() => changeStack(tab.id)}
                      className={cn(
                        'focus-ring inline-flex items-center gap-1.5 rounded-md px-2.5 py-1 text-[11.5px] font-medium transition-colors',
                        active ? 'bg-surface-3 text-zinc-100 ring-1 ring-white/10' : 'text-zinc-500 hover:text-zinc-300',
                      )}
                    >
                      <Icon className="size-3" />
                      {tab.label}
                    </button>
                  )
                })}
              </div>
            </div>

            {writerMissing && stack === 'team' && (
              <p className="px-1 text-[11px] text-amber">Writer is not in this repo yet (.opencode/agents/writer.md).</p>
            )}

            <div className="space-y-2.5">{visibleAgents.map(card)}</div>

            {otherAgents.length > 0 && (
              <details className="group rounded-xl border border-dashed border-line bg-surface/40">
                <summary className="focus-ring flex cursor-pointer list-none items-center gap-2 px-4 py-2.5 text-[12px] text-zinc-500 transition-colors hover:text-zinc-300 [&::-webkit-details-marker]:hidden">
                  <ChevronDown className="size-3.5 shrink-0 transition-transform group-open:rotate-180" />
                  <span className="shrink-0">
                    {otherAgents.length} role{otherAgents.length > 1 ? 's' : ''} outside this stack
                  </span>
                  <span className="mono ml-auto truncate text-[10.5px] text-zinc-600">
                    {otherAgents.map((a) => a.name).join(' · ')}
                  </span>
                </summary>
                <div className="space-y-2.5 border-t border-line-soft px-3 pb-3 pt-3">{otherAgents.map(card)}</div>
              </details>
            )}
          </section>

          {/* 3. Environment */}
          <div id="env" className="scroll-mt-20">
            <EnvironmentPanel
              dir={launch.dir}
              onDirChange={(dir) => updateLaunch({ dir })}
              model={draft.model}
              serverUrl={draft.serverUrl}
              mcp={draft.mcp}
              harnessInterface={draft.interface}
              onChange={updateDraft}
            />
          </div>
        </fieldset>

        <div className="flex items-start gap-2.5 rounded-xl border border-line bg-surface/60 px-4 py-3 text-[11.5px] leading-relaxed text-zinc-500">
          <Info className="mt-0.5 size-3.5 shrink-0 text-zinc-600" />
          <p>
            Save writes temperature, max tokens, tools, and skills to{' '}
            <code className="mono text-zinc-400">.opencode/agents/*.md</code>, the default model to{' '}
            <code className="mono text-zinc-400">opencode.jsonc</code>, and the interface choice to your Harness settings
            file. Stack and launch mode go into the command.
          </p>
        </div>
      </main>

      {notice && (
        <div
          role="status"
          className="pointer-events-none fixed bottom-32 left-1/2 z-40 w-max max-w-[92vw] -translate-x-1/2"
        >
          <div className="animate-toast-in flex items-center gap-2.5 rounded-xl border border-line bg-surface-2 px-3.5 py-2.5 text-[12px] text-zinc-200 shadow-2xl">
            {notice.tone === 'error' ? (
              <CircleAlert className="size-4 shrink-0 text-amber" />
            ) : (
              <CircleCheck className="size-4 shrink-0 text-mint" />
            )}
            {notice.message}
          </div>
        </div>
      )}

      <LaunchBar
        launch={launch}
        onChange={updateLaunch}
        platform={draft.platform}
        dirty={dirty}
        saving={saving}
        onSave={save}
      />
    </div>
  )
}
