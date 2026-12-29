import { Activity, Cpu, FolderOpen, Globe, HardDrive, Plug, Server, Settings2, Terminal } from 'lucide-react'
import { Chip, CopyButton, Panel, PanelHeader, SegmentedControl } from './ui'

const INTERFACES = [
  { id: 'cli', label: 'CLI', hint: 'Terminal menu (default)' },
  { id: 'frontend', label: 'Frontend', hint: 'Open this dashboard when running harness' },
]

export default function EnvironmentPanel({ dir, onDirChange, model, serverUrl, mcp, harnessInterface, onChange }) {
  return (
    <div className="grid gap-4 xl:grid-cols-2">
      <Panel className="min-w-0">
        <PanelHeader
          icon={Settings2}
          title="Environment Settings"
          subtitle="Project directory, default model, and local model server"
        />
        <div className="grid gap-4 p-5 sm:grid-cols-2">
          <div className="space-y-2 sm:col-span-2">
            <label className="field-label" htmlFor="workspace">
              Project directory (--dir)
            </label>
            <div className="relative">
              <FolderOpen className="pointer-events-none absolute left-3 top-1/2 size-3.5 -translate-y-1/2 text-zinc-500" />
              <input
                id="workspace"
                className="mono input pl-9 pr-10 text-[12px]"
                value={dir}
                spellCheck={false}
                onChange={(e) => onDirChange(e.target.value)}
              />
              <span className="absolute right-1.5 top-1/2 -translate-y-1/2">
                <CopyButton text={dir} />
              </span>
            </div>
          </div>

          <div className="space-y-2">
            <label className="field-label" htmlFor="default-model">
              Default model
            </label>
            <input
              id="default-model"
              className="mono input text-[12px]"
              value={model}
              spellCheck={false}
              onChange={(e) => onChange({ model: e.target.value })}
            />
            <p className="text-[10.5px] text-zinc-600">opencode.jsonc · the launcher picks its own model</p>
          </div>

          <div className="space-y-2">
            <label className="field-label" htmlFor="server-url">
              Model server URL
            </label>
            <div className="relative">
              <Server className="pointer-events-none absolute left-3 top-1/2 size-3.5 -translate-y-1/2 text-zinc-500" />
              <input
                id="server-url"
                className="mono input pl-9 pr-3 text-[12px]"
                value={serverUrl}
                readOnly
              />
            </div>
          </div>

          <div className="space-y-2 sm:col-span-2">
            <span className="field-label block">Interface</span>
            <SegmentedControl
              options={INTERFACES}
              value={harnessInterface}
              onChange={(next) => onChange({ interface: next })}
            />
            <p className="text-[10.5px] text-zinc-600">
              What plain <code className="mono">harness</code> opens. <code className="mono">harness settings</code> always
              uses the CLI.
            </p>
          </div>

          <div className="sm:col-span-2 flex items-start gap-2.5 rounded-lg border border-accent/15 bg-accent/[0.05] px-3 py-2.5">
            <Activity className="mt-0.5 size-3.5 shrink-0 text-accent" />
            <p className="text-[11px] leading-relaxed text-zinc-400">
              All local inference is routed to the single <code className="mono text-zinc-200">llama.cpp</code> server.
              Compute mode is set in <code className="mono text-zinc-200">harness settings</code>.
            </p>
          </div>
        </div>
      </Panel>

      <Panel className="min-w-0">
        <PanelHeader
          icon={Plug}
          title="MCP Servers"
          subtitle="Loaded from opencode.jsonc · mcp.servers"
          accent="text-violet-300"
          right={
            <span className="mono rounded-md border border-line bg-surface-2 px-2 py-0.5 text-[10.5px] text-zinc-500">
              {mcp.length} configured
            </span>
          }
        />
        <div className="space-y-2.5 p-5">
          {mcp.map((server) => (
            <div
              key={server.id}
              className="rounded-lg border border-line bg-surface-2/50 p-3.5"
            >
              <div className="flex items-start gap-3">
                <span className="mt-0.5 flex size-7 shrink-0 items-center justify-center rounded-md border border-violet-400/20 bg-violet-400/10 text-violet-300">
                  <Globe className="size-3.5" />
                </span>
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-2">
                    <h3 className="mono text-[12.5px] font-semibold text-zinc-100">{server.id}</h3>
                    <Chip className="border-violet-400/20 bg-violet-400/10 text-violet-300">{server.type}</Chip>
                  </div>
                  <div className="mt-1.5 flex items-center gap-1.5 rounded-md border border-line-soft bg-surface px-2.5 py-1.5">
                    <Terminal className="size-3 shrink-0 text-zinc-600" />
                    <code className="mono min-w-0 flex-1 truncate text-[11px] text-zinc-400">{server.command}</code>
                    <CopyButton text={server.command} />
                  </div>
                  <div className="mt-2 flex flex-wrap items-center gap-1.5">
                    <span className="text-[10.5px] text-zinc-600">Exposes</span>
                    <Chip className="border-violet-400/20 bg-violet-400/10 text-violet-300">{server.id}_*</Chip>
                  </div>
                </div>
              </div>
            </div>
          ))}

          <div className="flex items-center justify-between rounded-lg border border-dashed border-line px-3.5 py-2.5 text-[11px] text-zinc-600">
            <span className="inline-flex items-center gap-1.5">
              <HardDrive className="size-3.5" />
              Servers are launched on demand via <code className="mono text-zinc-500">uvx</code>
            </span>
            <Cpu className="size-3.5" />
          </div>
        </div>
      </Panel>
    </div>
  )
}
