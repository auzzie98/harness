import {
  Bot,
  ChevronDown,
  Cloud,
  Cpu,
  FileCode2,
  Globe,
  Server,
  Sparkles,
  Terminal,
  Wrench,
  Thermometer,
} from 'lucide-react'
import { PRIVILEGED_TOOLS, PROVIDERS, READ_ONLY_ROLES, TOOLS } from '../data'
import { Checkbox, Chip, cn } from './ui'

const PROVIDER_ICONS = { local: Cpu, api: Server, cloud: Cloud }

const TOGGLEABLE = TOOLS.filter((t) => !t.locked).map((t) => t.id)

const optionClass = (checked) =>
  cn(
    'flex items-center gap-2 rounded-md border px-2 py-1.5 text-left transition-all',
    checked
      ? 'border-accent/30 bg-accent/[0.08] text-zinc-100'
      : 'border-line-soft bg-surface text-zinc-500 hover:border-zinc-700 hover:text-zinc-300',
  )

function ProviderBadge({ provider }) {
  const meta = PROVIDERS.find((p) => p.id === provider)
  const Icon = PROVIDER_ICONS[provider] ?? Cpu
  return (
    <span
      className={cn(
        'inline-flex items-center gap-1.5 rounded-md border px-2 py-0.5 text-[11px] font-medium',
        provider === 'local' && 'border-accent/25 bg-accent/10 text-accent',
        provider === 'api' && 'border-mint/25 bg-mint/10 text-mint',
        provider === 'cloud' && 'border-amber/25 bg-amber/10 text-amber',
      )}
    >
      <Icon className="size-3" strokeWidth={2} />
      {meta?.label ?? provider}
    </span>
  )
}

export default function AgentCard({ agent, savedTools, provider, model, skills, expanded, onToggle, onChange }) {
  const update = (patch) => onChange(agent.id, patch)
  const toolCount = agent.tools.length
  const skillList = [...new Set([...skills, ...agent.skills])].sort()

  const toggle = (key, id, enabled) =>
    update({ [key]: enabled ? [...agent[key], id] : agent[key].filter((x) => x !== id) })
  // Locked and scoped tools keep whatever they already have.
  const clearTools = () =>
    update({ tools: agent.tools.filter((t) => !TOGGLEABLE.includes(t) || agent.scopedTools.includes(t)) })
  // A saved grant can be re-checked before saving, but a read-only role cannot gain a new one.
  const outsideRole = (id) =>
    READ_ONLY_ROLES.includes(agent.id) && PRIVILEGED_TOOLS.includes(id) && !savedTools.includes(id)

  return (
    <article
      className={cn(
        'group rounded-xl border bg-surface transition-all duration-200',
        expanded
          ? 'border-accent/40 shadow-[0_0_0_1px_rgba(139,155,255,0.12),0_18px_40px_-24px_rgba(0,0,0,0.95)]'
          : 'border-line hover:border-zinc-700',
      )}
    >
      <button
        type="button"
        onClick={() => onToggle(agent.id)}
        aria-expanded={expanded}
        className="focus-ring flex w-full items-center gap-3.5 rounded-xl px-4 py-3.5 text-left"
      >
        <span
          className={cn(
            'flex size-9 shrink-0 items-center justify-center rounded-lg border transition-colors',
            expanded
              ? 'border-accent/30 bg-accent/15 text-accent'
              : 'border-line bg-surface-2 text-zinc-400 group-hover:text-zinc-200',
          )}
        >
          <Bot className="size-4" strokeWidth={2} />
        </span>

        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5">
            <h3 className="text-[13.5px] font-semibold tracking-tight text-zinc-50">{agent.name}</h3>
            <span className="text-[11.5px] text-zinc-500">· {agent.role}</span>
          </div>
          <div className="mt-1 flex flex-wrap items-center gap-1.5">
            <ProviderBadge provider={provider} />
            <Chip className="border-line bg-surface-2 text-zinc-400">
              <Cpu className="size-2.5 text-zinc-600" />
              {model}
            </Chip>
            <Chip className="border-line bg-surface-2 text-zinc-500">
              <Thermometer className="size-2.5 text-zinc-600" />
              {agent.temperature.toFixed(2)}
            </Chip>
            <Chip className="border-line bg-surface-2 text-zinc-500">
              {agent.maxTokens.toLocaleString()} tok
            </Chip>
            <Chip className="border-line bg-surface-2 text-zinc-500">
              <Wrench className="size-2.5 text-zinc-600" />
              {toolCount}/{TOOLS.length} tools
            </Chip>
            <Chip className="border-line bg-surface-2 text-zinc-500">
              <Sparkles className="size-2.5 text-zinc-600" />
              {agent.skills.length} skill{agent.skills.length === 1 ? '' : 's'}
            </Chip>
          </div>
        </div>

        <ChevronDown
          className={cn(
            'size-4 shrink-0 text-zinc-500 transition-transform duration-200',
            expanded && 'rotate-180 text-accent',
          )}
          strokeWidth={2}
        />
      </button>

      {expanded && (
        <div className="animate-fade-up space-y-4 border-t border-line-soft px-4 pb-4 pt-4">
          <p className="text-[12px] leading-relaxed text-zinc-500">{agent.description}</p>

          <div className="grid gap-4 lg:grid-cols-2">
            {/* Model */}
            <div className="space-y-3.5 rounded-lg border border-line-soft bg-surface-2/60 p-3.5">
              <div className="space-y-1.5">
                <span className="field-label">Model at launch</span>
                <div className="flex flex-wrap items-center gap-2">
                  <ProviderBadge provider={provider} />
                  <span className="mono text-[12px] text-zinc-300">{model}</span>
                </div>
                <p className="text-[10.5px] text-zinc-600">
                  {PROVIDERS.find((p) => p.id === provider)?.hint}. Set by the launch mode below, not by this file.
                </p>
              </div>

              <div className="space-y-1.5">
                <div className="flex items-center justify-between">
                  <label className="flex items-center gap-1.5 text-[11px] text-zinc-500">
                    <Thermometer className="size-3" />
                    Temperature
                  </label>
                  <span className="mono rounded border border-line bg-surface-3 px-1.5 py-px text-[11px] text-accent">
                    {agent.temperature.toFixed(2)}
                  </span>
                </div>
                <input
                  type="range"
                  aria-label={`${agent.name} temperature`}
                  className="slider"
                  min="0"
                  max="1"
                  step="0.05"
                  value={agent.temperature}
                  style={{ '--slider-fill': `${agent.temperature * 100}%` }}
                  onChange={(e) => update({ temperature: Number(e.target.value) })}
                />
                <div className="mono flex justify-between text-[9.5px] text-zinc-600">
                  <span>0.0 precise</span>
                  <span>0.5</span>
                  <span>1.0 creative</span>
                </div>
              </div>

              <div className="space-y-1.5">
                <label className="flex items-center gap-1.5 text-[11px] text-zinc-500">
                  <Terminal className="size-3" />
                  Max tokens
                </label>
                <input
                  type="number"
                  min="256"
                  step="256"
                  className="mono input"
                  aria-label={`${agent.name} max tokens`}
                  value={agent.maxTokens}
                  onChange={(e) => update({ maxTokens: Number(e.target.value) || 0 })}
                />
              </div>
            </div>

            {/* Tools & skills */}
            <div className="flex flex-col rounded-lg border border-line-soft bg-surface-2/60 p-3.5">
              <div className="flex items-center justify-between gap-2">
                <span className="flex items-center gap-1.5 text-[11px] text-zinc-500">
                  <Wrench className="size-3" />
                  Tool whitelist
                </span>
                <button
                  type="button"
                  onClick={clearTools}
                  className="focus-ring rounded px-1.5 py-0.5 text-[10.5px] text-zinc-500 transition-colors hover:bg-surface-3 hover:text-zinc-200"
                >
                  None
                </button>
              </div>

              <div className="mt-3 grid grid-cols-2 gap-1.5">
                {TOOLS.map((tool) => {
                  const checked = agent.tools.includes(tool.id)
                  const scoped = agent.scopedTools.includes(tool.id)
                  const blocked = outsideRole(tool.id)
                  const locked = tool.locked || scoped || blocked
                  return (
                    <label
                      key={tool.id}
                      title={
                        blocked
                          ? 'Outside this read-only role'
                          : locked
                            ? 'Limited to specific resources; edit the agent file to change'
                            : undefined
                      }
                      className={cn(optionClass(checked), locked ? 'cursor-not-allowed opacity-60' : 'cursor-pointer')}
                    >
                      <Checkbox
                        checked={checked}
                        disabled={locked}
                        onChange={(next) => toggle('tools', tool.id, next)}
                        label={`Toggle ${tool.id}`}
                      />
                      <span className="mono truncate text-[11px]">{tool.label}</span>
                      {scoped && <span className="text-[9.5px] text-amber">scoped</span>}
                      <span
                        className={cn(
                          'ml-auto size-1.5 shrink-0 rounded-full',
                          tool.group === 'mcp' && 'bg-violet-400/70',
                          tool.group === 'web' && 'bg-sky-400/70',
                          tool.group === 'core' && 'bg-zinc-600',
                        )}
                      />
                    </label>
                  )
                })}
              </div>

              <div className="mt-3 flex items-center gap-1.5 text-[11px] text-zinc-500">
                <Sparkles className="size-3" />
                Skills
              </div>
              <div className="mb-3 mt-2 grid grid-cols-2 gap-1.5">
                {skillList.map((skill) => {
                  const checked = agent.skills.includes(skill)
                  return (
                    <label key={skill} title={skill} className={cn(optionClass(checked), 'cursor-pointer')}>
                      <Checkbox
                        checked={checked}
                        onChange={(next) => toggle('skills', skill, next)}
                        label={`Toggle skill ${skill}`}
                      />
                      <span className="mono truncate text-[11px]">{skill}</span>
                    </label>
                  )
                })}
              </div>

              <div className="mt-auto flex flex-wrap items-center gap-x-3 gap-y-1 border-t border-line-soft pt-3 text-[10px] text-zinc-600">
                <span className="inline-flex items-center gap-1.5">
                  <span className="size-1.5 rounded-full bg-zinc-600" /> Core
                </span>
                <span className="inline-flex items-center gap-1.5">
                  <span className="size-1.5 rounded-full bg-sky-400/70" /> Web
                </span>
                <span className="inline-flex items-center gap-1.5">
                  <span className="size-1.5 rounded-full bg-violet-400/70" /> MCP
                </span>
                <span className="ml-auto inline-flex items-center gap-1.5">
                  <Globe className="size-3" />
                  MCP scopes resolve to opencode.jsonc servers
                </span>
              </div>
            </div>
          </div>

          <div className="flex items-center gap-1.5 text-[10.5px] text-zinc-600">
            <FileCode2 className="size-3" />
            <span className="mono">{agent.file}</span>
            <span>· written on Save</span>
          </div>
        </div>
      )}
    </article>
  )
}
