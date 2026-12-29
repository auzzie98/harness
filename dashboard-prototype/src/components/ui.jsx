import { useState } from 'react'
import { Check, ChevronDown, Copy, Minus, X } from 'lucide-react'

export function cn(...parts) {
  return parts.filter(Boolean).join(' ')
}

export function CopyButton({ text }) {
  const [result, setResult] = useState(null)
  const flash = (next) => {
    setResult(next)
    window.setTimeout(() => setResult(null), 1500)
  }
  return (
    <button
      type="button"
      aria-label="Copy"
      title={result === 'failed' ? 'Copy failed: select the text manually' : 'Copy'}
      onClick={() => {
        // navigator.clipboard is missing outside secure contexts.
        if (!navigator.clipboard) return flash('failed')
        navigator.clipboard.writeText(text).then(
          () => flash('copied'),
          () => flash('failed'),
        )
      }}
      className="focus-ring flex size-7 shrink-0 items-center justify-center rounded-md text-zinc-600 transition-colors hover:bg-surface-3 hover:text-zinc-300"
    >
      {result === 'copied' ? (
        <Check className="size-3.5 text-mint" />
      ) : result === 'failed' ? (
        <X className="size-3.5 text-amber" />
      ) : (
        <Copy className="size-3.5" />
      )}
    </button>
  )
}

export function Panel({ children, className = '', ...props }) {
  return (
    <section className={cn('panel min-w-0', className)} {...props}>
      {children}
    </section>
  )
}

export function PanelHeader({ icon: Icon, title, subtitle, accent = 'text-accent', right }) {
  return (
    <header className="panel-header">
      {Icon && (
        <span className={cn('flex size-7 shrink-0 items-center justify-center rounded-md border border-line bg-surface-2', accent)}>
          <Icon className="size-3.5" strokeWidth={2} />
        </span>
      )}
      <div className="min-w-0 flex-1">
        <h2 className="truncate text-[13px] font-semibold tracking-tight text-zinc-100">{title}</h2>
        {subtitle && <p className="truncate text-[11.5px] text-zinc-500">{subtitle}</p>}
      </div>
      {right}
    </header>
  )
}

export function Checkbox({
  checked,
  indeterminate = false,
  disabled = false,
  onChange,
  label,
  className = '',
}) {
  return (
    <button
      type="button"
      role="checkbox"
      aria-checked={indeterminate ? 'mixed' : checked}
      aria-label={label}
      disabled={disabled}
      onClick={() => onChange(!checked)}
      className={cn(
        'focus-ring flex size-3.5 shrink-0 items-center justify-center rounded-[4px] border transition-all',
        checked || indeterminate
          ? 'border-accent bg-accent text-canvas shadow-[0_0_10px_-2px_rgba(139,155,255,0.6)]'
          : 'border-zinc-600 bg-surface-2 hover:border-zinc-400',
        disabled && 'cursor-not-allowed opacity-40',
        className,
      )}
    >
      {indeterminate ? (
        <Minus className="size-2.5" strokeWidth={3.5} />
      ) : (
        checked && <Check className="size-2.5" strokeWidth={3.5} />
      )}
    </button>
  )
}

export function Switch({ checked, onChange, label, disabled = false }) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      aria-label={label}
      disabled={disabled}
      onClick={() => onChange(!checked)}
      className={cn(
        'focus-ring relative h-5 w-9 shrink-0 rounded-full border transition-colors',
        checked ? 'border-accent/70 bg-accent/80' : 'border-line bg-surface-3',
        disabled && 'cursor-not-allowed opacity-40',
      )}
    >
      <span
        className={cn(
          'absolute top-1/2 size-3.5 -translate-y-1/2 rounded-full bg-white shadow-sm transition-transform',
          checked ? 'translate-x-[18px]' : 'translate-x-[1px]',
        )}
      />
    </button>
  )
}

export function SegmentedControl({ options, value, onChange, className = '' }) {
  return (
    <div
      role="radiogroup"
      className={cn('inline-flex rounded-lg border border-line bg-surface-2 p-0.5', className)}
    >
      {options.map((opt) => {
        const active = opt.id === value
        return (
          <button
            key={opt.id}
            type="button"
            role="radio"
            aria-checked={active}
            title={opt.hint}
            onClick={() => onChange(opt.id)}
            className={cn(
              'focus-ring relative flex-1 rounded-md px-2.5 py-1 text-[12px] font-medium transition-all',
              active
                ? 'bg-surface-3 text-zinc-50 shadow-[0_1px_0_0_rgba(255,255,255,0.06)_inset,0_2px_6px_-2px_rgba(0,0,0,0.7)] ring-1 ring-white/10'
                : 'text-zinc-500 hover:text-zinc-200',
            )}
          >
            {opt.label}
          </button>
        )
      })}
    </div>
  )
}

export function Chip({ children, className = '' }) {
  return (
    <span
      className={cn(
        'inline-flex items-center gap-1 rounded-md border border-line bg-surface-2 px-1.5 py-0.5 font-mono text-[10.5px] text-zinc-400',
        className,
      )}
    >
      {children}
    </span>
  )
}

export function Select({ value, options, onChange, className = '', 'aria-label': ariaLabel }) {
  return (
    <div className={cn('relative', className)}>
      <select
        aria-label={ariaLabel}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        className="mono input h-9 appearance-none pr-8 text-[12.5px]"
      >
        {options.map((opt) => (
          <option key={opt.id} value={opt.id} className="bg-surface-2 text-zinc-100">
            {opt.label}
          </option>
        ))}
      </select>
      <ChevronDown
        className="pointer-events-none absolute right-2.5 top-1/2 size-3.5 -translate-y-1/2 text-zinc-500"
        strokeWidth={2}
      />
    </div>
  )
}

export function Field({ label, hint, children, className = '' }) {
  return (
    <div className={cn('space-y-2', className)}>
      <div className="flex items-baseline justify-between gap-2">
        <label className="field-label">{label}</label>
        {hint && <span className="text-[11px] text-zinc-600">{hint}</span>}
      </div>
      {children}
    </div>
  )
}
