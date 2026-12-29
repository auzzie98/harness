import { Layers, Users, Split, Zap, Check } from 'lucide-react'
import { cn, Panel, PanelHeader } from './ui'

const ICONS = { zap: Zap, split: Split, users: Users }

export default function StackSelector({ stacks, value, onChange }) {
  return (
    <Panel>
      <PanelHeader
        icon={Layers}
        title="Stack Selection"
        subtitle="Choose the agent topology launched before the session starts"
        right={
          <span className="mono rounded-md border border-line bg-surface-2 px-2 py-0.5 text-[10.5px] text-zinc-500">
            --stack {value}
          </span>
        }
      />
      <div className="grid gap-3 p-5 sm:grid-cols-3">
        {stacks.map((stack) => {
          const Icon = ICONS[stack.icon]
          const active = stack.id === value
          return (
            <button
              key={stack.id}
              type="button"
              role="radio"
              aria-checked={active}
              onClick={() => onChange(stack.id)}
              style={active ? { '--stack-accent': stack.accent } : undefined}
              className={cn(
                'focus-ring group relative flex flex-col rounded-xl border p-4 text-left transition-all duration-150',
                active
                  ? 'border-accent/60 bg-[linear-gradient(180deg,rgba(139,155,255,0.09),rgba(139,155,255,0.02))] shadow-[0_0_0_1px_rgba(139,155,255,0.15),0_14px_30px_-18px_rgba(139,155,255,0.5)]'
                  : 'border-line bg-surface-2/60 hover:-translate-y-px hover:border-zinc-700 hover:bg-surface-2',
              )}
            >
              <div className="mb-3 flex items-center justify-between">
                <span
                  className={cn(
                    'flex size-9 items-center justify-center rounded-lg border transition-colors',
                    active
                      ? 'border-accent/30 bg-accent/15 text-accent'
                      : 'border-line bg-surface-3 text-zinc-400 group-hover:text-zinc-200',
                  )}
                >
                  <Icon className="size-4" strokeWidth={2} />
                </span>
                <span
                  className={cn(
                    'flex size-5 items-center justify-center rounded-full border transition-all',
                    active
                      ? 'border-accent bg-accent text-canvas'
                      : 'border-line bg-surface-3 text-transparent',
                  )}
                >
                  <Check className="size-3" strokeWidth={3} />
                </span>
              </div>

              <div className="flex items-baseline justify-between gap-2">
                <span className="text-[14px] font-semibold tracking-tight text-zinc-50">{stack.name}</span>
                <span className="mono text-[10px] text-zinc-600">{stack.id}</span>
              </div>
              <span className="mt-0.5 text-[11.5px] font-medium text-zinc-400">{stack.tagline}</span>
              <p className="mt-2 text-[11.5px] leading-relaxed text-zinc-500">{stack.description}</p>

              <div className="mt-3 flex items-center justify-between border-t border-line-soft pt-2.5">
                <span className="mono text-[10px] text-zinc-600">{stack.slots}</span>
                <span
                  className={cn(
                    'mono text-[10px]',
                    active ? 'text-accent' : 'text-zinc-600',
                  )}
                >
                  {stack.agents.length} role{stack.agents.length > 1 ? 's' : ''}
                </span>
              </div>
            </button>
          )
        })}
      </div>
    </Panel>
  )
}
