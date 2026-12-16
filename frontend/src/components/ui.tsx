import { useEffect, useState, type ReactNode } from 'react'
import { AlertTriangle, Info } from 'lucide-react'

export function Panel({ title, right, children, className = '', bodyClass = '' }: { title?: ReactNode; right?: ReactNode; children: ReactNode; className?: string; bodyClass?: string }) {
  return (
    <section className={`panel flex min-h-0 flex-col ${className}`}>
      {(title || right) && (
        <header className="flex items-center justify-between gap-2 border-b border-ink-700/70 px-3.5 py-2">
          <h3 className="label !text-ink-300">{title}</h3>
          <div className="flex items-center gap-2">{right}</div>
        </header>
      )}
      <div className={`min-h-0 flex-1 ${bodyClass}`}>{children}</div>
    </section>
  )
}

export function Kpi({ label, value, unit, sub, accent = 'volt', icon }: { label: string; value: ReactNode; unit?: string; sub?: ReactNode; accent?: 'volt' | 'signal' | 'amber' | 'rose' | 'ink'; icon?: ReactNode }) {
  const color = { volt: 'text-volt-400', signal: 'text-signal-400', amber: 'text-amber-400', rose: 'text-rose-400', ink: 'text-ink-100' }[accent]
  return (
    <div className="panel relative overflow-hidden px-3.5 py-3">
      <div className="flex items-center justify-between">
        <span className="label">{label}</span>
        <span className={`${color} opacity-70`}>{icon}</span>
      </div>
      <div className="mt-1.5 flex items-baseline gap-1">
        <span className={`font-mono text-[26px] leading-none font-semibold ${color}`}>{value}</span>
        {unit && <span className="text-xs text-ink-400">{unit}</span>}
      </div>
      {sub && <div className="mt-1.5 truncate text-[11px] text-ink-400">{sub}</div>}
    </div>
  )
}

const STATE_STYLE: Record<string, string> = {
  operativo: 'bg-signal-500/15 text-signal-400 border-signal-500/40',
  degradato: 'bg-amber-400/10 text-amber-400 border-amber-400/40',
  calibrazione: 'bg-volt-500/15 text-volt-300 border-volt-500/40',
  'nessun dato': 'bg-rose-400/10 text-rose-400 border-rose-400/40',
  'analisi offline': 'bg-ink-600/40 text-ink-200 border-ink-500',
  disconnesso: 'bg-rose-400/10 text-rose-400 border-rose-400/40',
}

export function StatePill({ state }: { state: string }) {
  return (
    <span data-tip="Stato del sistema: operativo = tutto regolare; degradato = funziona con qualità ridotta (es. non calibrato, nodi offline); calibrazione = acquisizione baseline; nessun dato = nessun pacchetto ricevuto." className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[11px] font-semibold uppercase tracking-wider ${STATE_STYLE[state] ?? STATE_STYLE['analisi offline']}`}>
      <span className="pulse-dot h-1.5 w-1.5 rounded-full bg-current" />
      {state}
    </span>
  )
}

export function Bar({ value, color = '#2f9bff', className = '' }: { value: number; color?: string; className?: string }) {
  return (
    <div className={`h-1.5 w-full overflow-hidden rounded-full bg-ink-700 ${className}`}>
      <div className="h-full rounded-full transition-all duration-500" style={{ width: `${Math.max(0, Math.min(100, value * 100))}%`, background: color }} />
    </div>
  )
}

export function Notice({ kind = 'info', children }: { kind?: 'info' | 'warn'; children: ReactNode }) {
  const warn = kind === 'warn'
  return (
    <div className={`flex gap-2 rounded-lg border px-3 py-2 text-[12px] leading-relaxed ${warn ? 'border-amber-400/30 bg-amber-400/5 text-amber-200' : 'border-volt-500/25 bg-volt-500/5 text-ink-200'}`}>
      {warn ? <AlertTriangle size={15} className="mt-0.5 shrink-0 text-amber-400" /> : <Info size={15} className="mt-0.5 shrink-0 text-volt-400" />}
      <div>{children}</div>
    </div>
  )
}

export function Segmented<T extends string>({ value, options, onChange }: { value: T; options: { value: T; label: ReactNode; hint?: string }[]; onChange: (v: T) => void }) {
  return (
    <div className="inline-flex rounded-lg border border-ink-600 bg-ink-900 p-0.5">
      {options.map((o) => (
        <button key={o.value} onClick={() => onChange(o.value)} data-tip={o.hint}
          className={`rounded-md px-2.5 py-1 text-[11.5px] font-medium transition ${value === o.value ? 'bg-volt-600 text-white' : 'text-ink-300 hover:text-ink-100'}`}>
          {o.label}
        </button>
      ))}
    </div>
  )
}

export function Toggle({ checked, onChange, label, hint }: { checked: boolean; onChange: (v: boolean) => void; label: ReactNode; hint?: string }) {
  return (
    <label className="flex cursor-pointer items-center gap-2 text-[12px] text-ink-300 select-none" data-tip={hint}>
      <span onClick={() => onChange(!checked)} className={`relative h-4 w-7 rounded-full transition ${checked ? 'bg-volt-600' : 'bg-ink-600'}`}>
        <span className={`absolute top-0.5 h-3 w-3 rounded-full bg-white transition-all ${checked ? 'left-3.5' : 'left-0.5'}`} />
      </span>
      <span onClick={() => onChange(!checked)}>{label}</span>
    </label>
  )
}

export function SourceBadge({ source }: { source: string }) {
  const map: Record<string, string> = {
    demo: 'border-amber-400/40 bg-amber-400/10 text-amber-300',
    live: 'border-signal-500/40 bg-signal-500/10 text-signal-400',
    analysis: 'border-volt-500/40 bg-volt-500/10 text-volt-300',
  }
  const label: Record<string, string> = { demo: 'DATI SIMULATI', live: 'DATI REALI', analysis: 'DATASET OFFLINE' }
  return <span data-tip="Origine dei dati mostrati: SIMULATI (modalità DEMO), REALI (hardware collegato) o DATASET OFFLINE (file caricato). I dati non vengono mai mescolati." className={`rounded border px-1.5 py-0.5 font-mono text-[10px] font-semibold tracking-wider ${map[source] ?? map.analysis}`}>{label[source] ?? source}</span>
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="flex h-full min-h-24 items-center justify-center px-4 text-center text-[12px] text-ink-400">{children}</div>
}

/** Global tooltip: any element with a `data-tip` attribute explains itself on hover or keyboard focus. */
export function TooltipLayer() {
  const [tip, setTip] = useState<{ text: string; x: number; y: number; above: boolean } | null>(null)
  useEffect(() => {
    let current: Element | null = null
    const show = (target: EventTarget | null) => {
      const el = target instanceof Element ? target.closest('[data-tip]') : null
      if (el === current) return
      current = el
      const text = el?.getAttribute('data-tip')
      if (!el || !text) { setTip(null); return }
      const r = el.getBoundingClientRect()
      const above = r.bottom + 90 > window.innerHeight
      setTip({ text, x: Math.min(Math.max(r.left + r.width / 2, 170), window.innerWidth - 170), y: above ? r.top - 8 : r.bottom + 8, above })
    }
    const over = (e: Event) => show(e.target)
    const hide = () => { current = null; setTip(null) }
    document.addEventListener('pointerover', over)
    document.addEventListener('focusin', over)
    document.addEventListener('scroll', hide, true)
    document.addEventListener('pointerdown', hide)
    return () => {
      document.removeEventListener('pointerover', over)
      document.removeEventListener('focusin', over)
      document.removeEventListener('scroll', hide, true)
      document.removeEventListener('pointerdown', hide)
    }
  }, [])
  if (!tip) return null
  return (
    <div role="tooltip" className="pointer-events-none fixed z-[100] w-max max-w-[320px] rounded-md border border-volt-500/30 bg-ink-950/95 px-2.5 py-1.5 text-[11.5px] leading-snug text-ink-100 shadow-xl"
      style={{ left: tip.x, top: tip.y, transform: `translate(-50%, ${tip.above ? '-100%' : '0'})` }}>
      {tip.text}
    </div>
  )
}
