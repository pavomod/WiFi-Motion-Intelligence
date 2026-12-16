import type { WmiEvent } from '../lib/types'
import { EVENT_COLOR, EVENT_LABEL, fmtTime } from '../lib/format'
import { Empty } from './ui'

export default function EventTimeline({ events, max = 80, compact = false }: { events: WmiEvent[]; max?: number; compact?: boolean }) {
  if (!events.length) return <Empty>Nessun evento registrato</Empty>
  return (
    <ol className="relative h-full overflow-y-auto px-3 py-2">
      <span className="absolute top-0 bottom-0 left-[22px] w-px bg-ink-700" />
      {events.slice(0, max).map((e, i) => {
        const col = EVENT_COLOR[e.type] ?? '#949ca8'
        return (
          <li key={`${e.id ?? ''}-${e.ts}-${i}`} className={`relative flex gap-3 py-1.5 ${i === 0 ? 'fade-in' : ''}`}>
            <span className="relative z-10 mt-1 h-2.5 w-2.5 shrink-0 translate-x-[4px] rounded-full ring-4 ring-ink-850" style={{ background: col }} />
            <div className="min-w-0 flex-1">
              <div className="flex items-center gap-2 text-[11px]">
                <span className="font-mono text-ink-400">{fmtTime(e.ts)}</span>
                <span className="font-semibold uppercase tracking-wide" style={{ color: col }}>{EVENT_LABEL[e.type] ?? e.type}</span>
                {e.confidence != null && <span className="font-mono text-ink-500">{(e.confidence * 100).toFixed(0)}%</span>}
                {e.severity !== 'info' && <span className={`rounded px-1 text-[9.5px] font-bold uppercase ${e.severity === 'alert' ? 'bg-rose-400/15 text-rose-400' : 'bg-amber-400/15 text-amber-400'}`}>{e.severity}</span>}
              </div>
              {!compact && <div className="truncate text-[12px] text-ink-200" title={e.message}>{e.message}</div>}
            </div>
          </li>
        )
      })}
    </ol>
  )
}
