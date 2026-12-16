import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Area, Bar, BarChart, CartesianGrid, ComposedChart, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { Download, RefreshCw } from 'lucide-react'
import { api, qs } from '../lib/api'
import type { FloorPlan, WmiEvent } from '../lib/types'
import { Bar as PBar, Empty, Notice, Panel, Segmented, SourceBadge } from '../components/ui'
import { EVENT_COLOR, EVENT_LABEL, fmtDateTime, fmtShort } from '../lib/format'
import { useLive } from '../lib/live'

const TT = { contentStyle: { background: '#121418', border: '1px solid #343a44', borderRadius: 6, fontSize: 11.5 }, labelStyle: { color: '#949ca8' } }

interface Hourly { hour: number; presence_min: number; movements: number; anomalies: number }
interface Spatial { nx: number; ny: number; res: number; data: number[]; zones: { zone: string; name: string; share: number; seconds: number }[]; points: number }
interface Freq { types: string[]; series: Record<string, number>[]; totals: Record<string, number>; bucket_s: number }
interface Hist { series: { t: number; entities: number; entities_max: number; intensity: number; events_per_min: number; quality: number }[] }
interface Anom { events: WmiEvent[]; by_type: Record<string, number>; intensity_outliers: { ts: number; intensity: number; z: number }[] }
interface PeriodSum { has_data: boolean; movement_events: number; movement_events_per_h: number; anomalies: number; distinct_tracks: number; presence_hours: number; mean_intensity: number; mean_quality: number; top_zone: string | null }
interface Cmp { a: PeriodSum; b: PeriodSum; delta_pct: Record<string, number | null>; hourly_a: Hourly[]; hourly_b: Hourly[] }

const PERIODS = { '24h': 24, '7g': 168, '30g': 720 } as const
type P = keyof typeof PERIODS

function SpatialCanvas({ sp, fp }: { sp: Spatial; fp: FloorPlan | null }) {
  const ref = useRef<HTMLCanvasElement>(null)
  useEffect(() => {
    const c = ref.current
    if (!c || !fp) return
    const W = c.clientWidth, H = c.clientHeight, dpr = window.devicePixelRatio || 1
    c.width = W * dpr; c.height = H * dpr
    const ctx = c.getContext('2d')!
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
    ctx.clearRect(0, 0, W, H)
    const S = Math.min((W - 20) / fp.width, (H - 20) / fp.height)
    const ox = (W - fp.width * S) / 2, oy = (H - fp.height * S) / 2
    ctx.fillStyle = '#12151a'; ctx.fillRect(ox, oy, fp.width * S, fp.height * S)
    for (let i = 0; i < sp.ny; i++) for (let j = 0; j < sp.nx; j++) {
      const v = Math.sqrt(sp.data[i * sp.nx + j])
      if (v < 0.02) continue
      ctx.fillStyle = v > 0.66 ? `rgba(245,181,68,${0.3 + v * 0.6})` : v > 0.33 ? `rgba(34,211,154,${0.25 + v * 0.6})` : `rgba(47,155,255,${0.15 + v * 0.8})`
      ctx.fillRect(ox + j * sp.res * S, oy + i * sp.res * S, sp.res * S + 0.5, sp.res * S + 0.5)
    }
    ctx.strokeStyle = '#3a414c'; ctx.lineWidth = 1.5
    ctx.font = '600 10px Inter, sans-serif'
    for (const r of fp.rooms) {
      ctx.strokeRect(ox + r.x * S, oy + r.y * S, r.w * S, r.h * S)
      ctx.fillStyle = '#949ca8'; ctx.fillText(r.name.toUpperCase(), ox + r.x * S + 6, oy + r.y * S + 14)
    }
  }, [sp, fp])
  return <canvas ref={ref} className="h-full w-full" />
}

export default function Analytics() {
  const { snapshot } = useLive()
  const [source, setSource] = useState<'demo' | 'live'>(snapshot?.source === 'live' ? 'live' : 'demo')
  const [period, setPeriod] = useState<P>('7g')
  const [hourly, setHourly] = useState<Hourly[]>([])
  const [spatial, setSpatial] = useState<Spatial | null>(null)
  const [freq, setFreq] = useState<Freq | null>(null)
  const [hist, setHist] = useState<Hist | null>(null)
  const [anom, setAnom] = useState<Anom | null>(null)
  const [cmp, setCmp] = useState<Cmp | null>(null)
  const [fp, setFp] = useState<FloorPlan | null>(null)
  const [loading, setLoading] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const hours = PERIODS[period]

  const load = useCallback(async () => {
    setLoading(true); setErr(null)
    const now = Date.now() / 1000
    const p = qs({ source, hours })
    try {
      const [h, s, f, hi, a, c] = await Promise.all([
        api.get<Hourly[]>(`/analytics/hourly${p}`),
        api.get<Spatial>(`/analytics/spatial${p}`),
        api.get<Freq>(`/analytics/frequency${qs({ source, hours, buckets: period === '24h' ? 48 : period === '7g' ? 56 : 60 })}`),
        api.get<Hist>(`/analytics/history${qs({ source, hours, points: 300 })}`),
        api.get<Anom>(`/analytics/anomalies${p}`),
        api.get<Cmp>(`/analytics/compare${qs({ source, a_since: now - 2 * hours * 3600, a_until: now - hours * 3600, b_since: now - hours * 3600, b_until: now })}`),
      ])
      setHourly(h); setSpatial(s); setFreq(f); setHist(hi); setAnom(a); setCmp(c)
    } catch (e) { setErr((e as Error).message) } finally { setLoading(false) }
  }, [source, hours, period])
  useEffect(() => { load() }, [load])
  useEffect(() => {
    api.get<FloorPlan>(`/floorplan?source=${source}`).then(setFp).catch(() => setFp(null))
  }, [source])

  const histRows = useMemo(() => (hist?.series ?? []).map((r) => ({ ...r, label: period === '24h' ? fmtShort(r.t) : fmtDateTime(r.t) })), [hist, period])
  const freqRows = useMemo(() => (freq?.series ?? []).map((r) => ({ ...r, label: period === '24h' ? fmtShort(r.t) : fmtDateTime(r.t) })), [freq, period])
  const cmpRows = useMemo(() => (cmp?.hourly_a ?? []).map((a, i) => ({ hour: a.hour, prec: a.movements, corr: cmp?.hourly_b[i]?.movements ?? 0 })), [cmp])
  const exportUrl = (kind: string, format: string) => `/api/export${qs({ kind, format, source, hours })}`

  return (
    <div className="flex flex-col gap-3">
      <div className="panel flex flex-wrap items-center gap-3 px-4 py-2.5">
        <span className="label">Sorgente</span>
        <Segmented value={source} onChange={setSource} options={[{ value: 'demo', label: 'Demo (simulati)', hint: 'Storico generato in modalità DEMO (dati simulati).' }, { value: 'live', label: 'Live (reali)', hint: 'Storico registrato dall’hardware reale in modalità LIVE.' }]} />
        <SourceBadge source={source} />
        <span className="label ml-3">Periodo</span>
        <Segmented value={period} onChange={setPeriod} options={[{ value: '24h', label: '24 ore', hint: 'Analizza le ultime 24 ore (confronto con le 24 ore precedenti).' }, { value: '7g', label: '7 giorni', hint: 'Analizza gli ultimi 7 giorni (confronto con la settimana precedente).' }, { value: '30g', label: '30 giorni', hint: 'Analizza gli ultimi 30 giorni (confronto con i 30 giorni precedenti).' }]} />
        <button className="btn" onClick={load} disabled={loading} data-tip="Ricarica statistiche e grafici con i dati più recenti."><RefreshCw size={13} className={loading ? 'animate-spin' : ''} />Aggiorna</button>
        <div className="ml-auto flex flex-wrap items-center gap-1.5">
          <span className="label mr-1">Esporta</span>
          {(['events', 'tracks', 'metrics'] as const).map((k) => (
            <span key={k} className="inline-flex overflow-hidden rounded-md border border-ink-600">
              <span className="bg-ink-800 px-2 py-1 text-[11px] text-ink-300">{k === 'events' ? 'Eventi' : k === 'tracks' ? 'Tracce' : 'Metriche'}</span>
              <a href={exportUrl(k, 'csv')} data-tip={`Scarica ${k === 'events' ? 'gli eventi' : k === 'tracks' ? 'le posizioni delle tracce (1 al secondo)' : 'le metriche per minuto'} del periodo selezionato in CSV (apribile con Excel).`} className="flex items-center gap-1 border-l border-ink-600 px-2 py-1 text-[11px] text-volt-300 hover:bg-ink-700"><Download size={11} />CSV</a>
              <a href={exportUrl(k, 'json')} data-tip={`Scarica ${k === 'events' ? 'gli eventi' : k === 'tracks' ? 'le posizioni delle tracce' : 'le metriche'} in JSON, con indicazione se i dati sono simulati.`} className="flex items-center gap-1 border-l border-ink-600 px-2 py-1 text-[11px] text-volt-300 hover:bg-ink-700"><Download size={11} />JSON</a>
            </span>
          ))}
        </div>
      </div>
      {source === 'demo' && <Notice>Lo storico DEMO contiene <b>dati simulati</b> (generati all’avvio e dalla simulazione in corso), tenuti separati dai dati LIVE in archivio e negli export (campo <code>source</code>).</Notice>}
      {err && <Notice kind="warn">{err}</Notice>}

      <Panel title="Storico movimenti" className="h-[260px]" bodyClass="p-1">
        {!histRows.length ? <Empty>Nessun dato per il periodo selezionato</Empty> : (
          <ResponsiveContainer width="100%" height="100%">
            <ComposedChart data={histRows} margin={{ top: 10, right: 8, left: -12, bottom: 0 }}>
              <defs><linearGradient id="gh" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stopColor="#22d39a" stopOpacity={0.35} /><stop offset="1" stopColor="#22d39a" stopOpacity={0} /></linearGradient></defs>
              <CartesianGrid strokeDasharray="2 4" vertical={false} />
              <XAxis dataKey="label" minTickGap={60} />
              <YAxis yAxisId="i" width={40} />
              <YAxis yAxisId="e" orientation="right" width={30} allowDecimals={false} />
              <Tooltip {...TT} />
              <Legend wrapperStyle={{ fontSize: 11 }} />
              <Area yAxisId="i" dataKey="intensity" name="intensità media" stroke="#22d39a" fill="url(#gh)" isAnimationActive={false} />
              <Line yAxisId="e" type="stepAfter" dataKey="entities_max" name="entità (max)" stroke="#4aaeff" dot={false} isAnimationActive={false} />
              <Line yAxisId="e" dataKey="events_per_min" name="eventi/min" stroke="#f5b544" dot={false} strokeWidth={1} isAnimationActive={false} />
            </ComposedChart>
          </ResponsiveContainer>
        )}
      </Panel>

      <div className="grid grid-cols-1 gap-3 xl:grid-cols-2">
        <Panel title="Attività per fascia oraria (media giornaliera)" className="h-[290px]" bodyClass="p-1">
          <ResponsiveContainer width="100%" height="100%">
            <ComposedChart data={hourly} margin={{ top: 10, right: 8, left: -12, bottom: 0 }}>
              <CartesianGrid strokeDasharray="2 4" vertical={false} />
              <XAxis dataKey="hour" tickFormatter={(h) => `${h}h`} />
              <YAxis yAxisId="p" width={40} />
              <YAxis yAxisId="m" orientation="right" width={30} />
              <Tooltip {...TT} labelFormatter={(h) => `ore ${h}:00–${h}:59`} />
              <Legend wrapperStyle={{ fontSize: 11 }} />
              <Bar yAxisId="p" dataKey="presence_min" name="presenza tracciata (min)" fill="#2f9bff" fillOpacity={0.7} radius={[3, 3, 0, 0]} isAnimationActive={false} />
              <Line yAxisId="m" dataKey="movements" name="eventi di movimento" stroke="#22d39a" strokeWidth={2} dot={false} isAnimationActive={false} />
              <Line yAxisId="m" dataKey="anomalies" name="anomalie" stroke="#f5b544" strokeWidth={1} strokeDasharray="3 3" dot={false} isAnimationActive={false} />
            </ComposedChart>
          </ResponsiveContainer>
        </Panel>
        <Panel title={`Distribuzione spaziale delle rilevazioni${spatial ? ` (${spatial.points.toLocaleString('it-IT')} punti)` : ''}`} className="h-[290px]" bodyClass="grid grid-cols-[1fr_190px] gap-2 p-2 h-full">
          {spatial && fp ? <SpatialCanvas sp={spatial} fp={fp} /> : <Empty>{spatial ? 'Planimetria della sorgente non disponibile' : 'Nessun dato'}</Empty>}
          <div className="space-y-1.5 overflow-y-auto pr-1">
            {spatial?.zones.map((z) => (
              <div key={z.zone} className="text-[11.5px]">
                <div className="flex justify-between"><span className="text-ink-300">{z.name}</span><span className="font-mono text-ink-400">{(z.share * 100).toFixed(1)}%</span></div>
                <PBar value={z.share} color="#22d39a" />
              </div>
            ))}
          </div>
        </Panel>
      </div>

      <div className="grid grid-cols-1 gap-3 xl:grid-cols-2">
        <Panel title="Frequenza degli eventi" className="h-[280px]" bodyClass="p-1">
          {!freqRows.length ? <Empty>Nessun evento</Empty> : (
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={freqRows} margin={{ top: 10, right: 8, left: -12, bottom: 0 }}>
                <CartesianGrid strokeDasharray="2 4" vertical={false} />
                <XAxis dataKey="label" minTickGap={50} />
                <YAxis width={36} allowDecimals={false} />
                <Tooltip {...TT} />
                <Legend wrapperStyle={{ fontSize: 11 }} formatter={(v) => EVENT_LABEL[v as string] ?? v} />
                {(freq?.types ?? []).filter((t) => t !== 'system' && t !== 'calibration').map((t) => (
                  <Bar key={t} dataKey={t} stackId="a" fill={EVENT_COLOR[t] ?? '#6b7480'} isAnimationActive={false} />
                ))}
              </BarChart>
            </ResponsiveContainer>
          )}
        </Panel>
        <Panel title={`Confronto periodi: ${period} precedenti vs ultimi ${period}`} className="h-[280px]" bodyClass="grid grid-cols-[230px_1fr] gap-2 p-2 h-full">
          <div className="space-y-1.5 overflow-y-auto text-[11.5px]">
            {cmp && !cmp.a.has_data && <div className="rounded border border-amber-400/30 px-2 py-1 text-amber-300">Periodo precedente senza dati: variazioni non calcolabili</div>}
            {cmp && ([
              ['movement_events_per_h', 'Eventi movimento/h'],
              ['distinct_tracks', 'Tracce distinte'],
              ['presence_hours', 'Ore di presenza'],
              ['mean_intensity', 'Intensità media'],
              ['anomalies', 'Anomalie'],
              ['mean_quality', 'Qualità media'],
            ] as const).map(([k, l]) => {
              const d = cmp.delta_pct[k]
              return (
                <div key={k} className="flex items-center justify-between rounded border border-ink-700 px-2 py-1">
                  <span className="text-ink-300">{l}</span>
                  <span className="font-mono"><span className="text-ink-500">{cmp.a[k]}</span> → <b>{cmp.b[k]}</b>
                    {d != null && <span className={`ml-1.5 ${d > 0 ? 'text-signal-400' : d < 0 ? 'text-rose-400' : 'text-ink-400'}`}>{d > 0 ? '+' : ''}{d}%</span>}</span>
                </div>
              )
            })}
          </div>
          <ResponsiveContainer width="100%" height="100%">
            <LineChart data={cmpRows} margin={{ top: 10, right: 8, left: -18, bottom: 0 }}>
              <CartesianGrid strokeDasharray="2 4" vertical={false} />
              <XAxis dataKey="hour" tickFormatter={(h) => `${h}h`} />
              <YAxis width={36} />
              <Tooltip {...TT} />
              <Legend wrapperStyle={{ fontSize: 11 }} />
              <Line dataKey="prec" name="periodo precedente" stroke="#6b7480" strokeDasharray="4 3" dot={false} isAnimationActive={false} />
              <Line dataKey="corr" name="periodo corrente" stroke="#22d39a" strokeWidth={2} dot={false} isAnimationActive={false} />
            </LineChart>
          </ResponsiveContainer>
        </Panel>
      </div>

      <Panel title="Analisi delle anomalie" bodyClass="grid grid-cols-1 gap-3 p-3 xl:grid-cols-[260px_1fr]">
        <div className="space-y-2 text-[12px]">
          <div className="label">Per tipo</div>
          {anom && Object.entries(anom.by_type).map(([t, n]) => (
            <div key={t} className="flex justify-between"><span style={{ color: EVENT_COLOR[t] }}>{EVENT_LABEL[t] ?? t}</span><span className="font-mono">{n}</span></div>
          ))}
          <div className="label pt-2">Picchi anomali di intensità (z robusto &gt; 4)</div>
          {anom?.intensity_outliers.length ? anom.intensity_outliers.slice(0, 8).map((o) => (
            <div key={o.ts} className="flex justify-between font-mono text-[11px]"><span className="text-ink-300">{fmtDateTime(o.ts)}</span><span className="text-amber-400">z {o.z}</span></div>
          )) : <div className="text-ink-500">nessuno</div>}
          <p className="pt-2 text-[11px] leading-relaxed text-ink-500">Le attivazioni isolate su un singolo link vengono scartate dalla sensor fusion (nessuna conferma multi-nodo) e registrate come anomalie; le tracce non confermate come transitori.</p>
        </div>
        <div className="max-h-72 overflow-y-auto">
          <table className="data">
            <thead><tr><th>Data/ora</th><th>Tipo</th><th>Severità</th><th>Descrizione</th></tr></thead>
            <tbody>{anom?.events.slice(0, 150).map((e, i) => (
              <tr key={`${e.id}-${i}`}><td className="font-mono text-[11px] whitespace-nowrap">{fmtDateTime(e.ts)}</td><td style={{ color: EVENT_COLOR[e.type] }}>{EVENT_LABEL[e.type] ?? e.type}</td><td>{e.severity}</td><td className="text-ink-300">{e.message}</td></tr>
            ))}</tbody>
          </table>
        </div>
      </Panel>
    </div>
  )
}
