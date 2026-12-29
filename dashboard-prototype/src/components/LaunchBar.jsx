import { useState } from 'react'
import { SlidersHorizontal, Terminal } from 'lucide-react'
import { PROVIDERS } from '../data'
import { launchCommand } from '../config'
import { cn, CopyButton, SegmentedControl } from './ui'

const OVERRIDES = [
  { key: 'localModel', label: 'Local model (--local-model)', modes: ['local', 'api'] },
  { key: 'apiProfile', label: 'API profile (--api-profile)', modes: ['api', 'cloud'] },
  { key: 'apiModel', label: 'API model (--api-model)', modes: ['api', 'cloud'] },
]

export default function LaunchBar({ launch, onChange, platform, dirty, saving, onSave }) {
  const [open, setOpen] = useState(false)
  const command = launchCommand(launch, platform)

  return (
    <div className="fixed inset-x-0 bottom-0 z-30 border-t border-line/80 bg-canvas/90 backdrop-blur-xl">
      <div className="mx-auto max-w-[1400px] space-y-2.5 px-4 py-3 sm:px-6 lg:px-8">
        {open && (
          <div className="animate-fade-up grid gap-2.5 sm:grid-cols-3">
            {OVERRIDES.filter((o) => o.modes.includes(launch.mode)).map((o) => (
              <label key={o.key} className="space-y-1 text-[10.5px] text-zinc-500">
                {o.label}
                <input
                  className="mono input text-[12px]"
                  value={launch[o.key]}
                  placeholder="harness default"
                  spellCheck={false}
                  onChange={(e) => onChange({ [o.key]: e.target.value })}
                />
              </label>
            ))}
          </div>
        )}

        {(dirty || (launch.stack === 'solo' && launch.mode === 'api')) && (
          <p className="text-[10.5px] text-amber">
            {dirty && 'Unsaved changes: the command uses what is on disk, so save first. '}
            {launch.stack === 'solo' && launch.mode === 'api' && 'Solo has no hybrid mode: “api” runs fully on the API.'}
          </p>
        )}

        <div className="flex flex-wrap items-center gap-2">
          <SegmentedControl options={PROVIDERS} value={launch.mode} onChange={(mode) => onChange({ mode })} />
          <div className="flex min-w-0 flex-1 basis-64 items-center gap-1.5 rounded-lg border border-line bg-surface px-2.5">
            <Terminal className="size-3.5 shrink-0 text-accent" />
            <code className="mono min-w-0 flex-1 overflow-x-auto whitespace-nowrap py-2 text-[11.5px] text-zinc-300">
              {command}
            </code>
            <CopyButton text={command} />
          </div>
          <button
            type="button"
            onClick={() => setOpen(!open)}
            aria-expanded={open}
            aria-label="Launch options"
            title="Launch options"
            className={cn(
              'focus-ring flex size-8 items-center justify-center rounded-lg border border-line bg-surface transition-colors hover:text-zinc-100',
              open ? 'text-accent' : 'text-zinc-400',
            )}
          >
            <SlidersHorizontal className="size-3.5" />
          </button>
          <button
            type="button"
            onClick={onSave}
            disabled={saving}
            className="focus-ring inline-flex h-8 items-center gap-1.5 rounded-lg bg-accent px-3.5 text-[12px] font-semibold text-canvas shadow-[0_0_20px_-6px_rgba(139,155,255,0.7)] transition-all hover:bg-[#a0adff] active:scale-[0.98] disabled:opacity-60"
          >
            {saving ? 'Saving…' : 'Save Configuration'}
          </button>
        </div>
      </div>
    </div>
  )
}
