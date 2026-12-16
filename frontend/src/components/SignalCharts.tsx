import { useMemo, useState } from 'react'
import { Area, AreaChart, CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis, ComposedChart, Bar } from 'recharts'
import type { ChartData, LinkInfo, SeriesPoint } from '../lib/types'
import { Empty, Segmented } from './ui'

const TT = { contentStyle: { background: '#121418', border: '1px solid #343a44', borderRadius: 6, fontSize: 11.5 }, labelStyle: { color: '#949ca8' } }

type Tab = 'rssi' | 'amp' | 'phase' | 'spectrum'

export function SignalCharts({ chart, links, selected, onSelect }: { chart?: ChartData; links: LinkInfo[]; selected?: string | null; onSelect: (id: string) => void }) {
  const [tab, setTab] = useState<Tab>('amp')
  const hasCsi = !!chart?.amp_mean_db
  const rows = useMemo(() => {
    if (!chart?.t) return []
    const t0 = chart.t[chart.t.length - 1]
    return chart.t.map((t, i) => ({
      t: +(t - t0).toFixed(2),
      rssi: chart.rssi?.[i],
      amp: chart.amp_mean_db?.[i],
      var: chart.amp_var?.[i],
      ph1: chart.phase_sc?.[i],
      ph2: chart.phase_sc2?.[i],
    }))
  }, [chart])
  const spec = useMemo(() => (chart?.spectrum_db ?? []).map((a, i) => ({ k: i - 26 + (i >= 26 ? 1 : 0), amp: a, ph: chart?.phase_profile?.[i] })), [chart])
  const link = links.find((l) => l.link_id === (selected ?? chart?.link_id))

  return (
    <div className="flex h-full flex-col">
      <div className="flex flex-wrap items-center gap-2 px-3 pt-2">
        <Segmented<Tab> value={hasCsi ? tab : 'rssi'} onChange={setTab} options={[
          { value: 'rssi', label: 'RSSI', hint: 'Potenza del segnale ricevuto (dBm) nel tempo: cala quando qualcuno si frappone tra i nodi.' },
          ...(hasCsi ? [{ value: 'amp' as Tab, label: 'Ampiezza CSI', hint: 'Ampiezza media e varianza delle sottoportanti CSI: la varianza cresce con il movimento.' }, { value: 'phase' as Tab, label: 'Fase', hint: 'Fase CSI ripulita da offset hardware su due sottoportanti: oscilla con piccoli movimenti.' }, { value: 'spectrum' as Tab, label: 'Sottoportanti', hint: 'Profilo di ampiezza e fase sulle 52 sottoportanti nell’ultimo istante.' }] : []),
        ]} />
        <select data-tip="Scegli il link (trasmettitore → ricevitore) di cui vedere i grafici. Il pallino ● indica un link attualmente perturbato." className="input ml-auto max-w-[190px] font-mono text-[11px]" value={selected ?? chart?.link_id ?? ''} onChange={(e) => onSelect(e.target.value)}>
          {links.map((l) => <option key={l.link_id} value={l.link_id}>{l.link_id}{l.active ? ' ●' : ''}</option>)}
        </select>
      </div>
      {link && (
        <div className="flex flex-wrap gap-x-4 gap-y-0.5 px-3 pt-1.5 font-mono text-[10.5px] text-ink-400">
          <span>z <b className={link.active ? 'text-signal-400' : 'text-ink-200'}>{link.z.toFixed(1)}</b></span>
          <span>{link.pkt_rate.toFixed(link.pkt_rate < 10 ? 1 : 0)} pkt/s</span>
          {link.snr_db != null && <span>SNR {link.snr_db.toFixed(0)} dB</span>}
          {link.has_csi && <span>f<sub>D</sub> {link.doppler_hz.toFixed(1)} Hz</span>}
          {link.has_csi && <span>PCA {(link.pc_ratio * 100).toFixed(0)}%</span>}
          {!link.has_csi && <span className="text-amber-400">solo RSSI</span>}
        </div>
      )}
      <div className="min-h-0 flex-1 px-1 pb-1">
        {!rows.length ? <Empty>In attesa di campioni…</Empty> : (
          <ResponsiveContainer width="100%" height="100%">
            {(!hasCsi || tab === 'rssi') ? (
              <AreaChart data={rows} margin={{ top: 8, right: 10, left: -18, bottom: 0 }}>
                <defs><linearGradient id="gR" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stopColor="#2f9bff" stopOpacity={0.35} /><stop offset="1" stopColor="#2f9bff" stopOpacity={0} /></linearGradient></defs>
                <CartesianGrid strokeDasharray="2 4" vertical={false} />
                <XAxis dataKey="t" type="number" domain={['dataMin', 0]} tickFormatter={(v) => `${v}s`} />
                <YAxis domain={['auto', 'auto']} unit="" width={48} />
                <Tooltip {...TT} formatter={(v) => [`${Number(v).toFixed(1)} dBm`, 'RSSI']} labelFormatter={(l) => `${l} s`} />
                <Area type="stepAfter" dataKey="rssi" stroke="#4aaeff" fill="url(#gR)" strokeWidth={1.5} isAnimationActive={false} dot={false} />
              </AreaChart>
            ) : tab === 'amp' ? (
              <ComposedChart data={rows} margin={{ top: 8, right: 4, left: -18, bottom: 0 }}>
                <CartesianGrid strokeDasharray="2 4" vertical={false} />
                <XAxis dataKey="t" type="number" domain={['dataMin', 0]} tickFormatter={(v) => `${v}s`} />
                <YAxis yAxisId="a" domain={['auto', 'auto']} width={48} tickFormatter={(v) => Number(v).toFixed(1)} />
                <YAxis yAxisId="v" orientation="right" domain={[0, 'auto']} width={40} tickFormatter={(v) => Number(v).toFixed(2)} />
                <Tooltip {...TT} formatter={(v, n) => [Number(v).toFixed(3), n === 'amp' ? '|H| medio (dB)' : 'dispersione sottoportanti']} />
                <Line yAxisId="a" dataKey="amp" stroke="#22d39a" strokeWidth={1.5} dot={false} isAnimationActive={false} />
                <Line yAxisId="v" dataKey="var" stroke="#f5b544" strokeWidth={1} dot={false} isAnimationActive={false} strokeOpacity={0.8} />
              </ComposedChart>
            ) : tab === 'phase' ? (
              <LineChart data={rows} margin={{ top: 8, right: 10, left: -18, bottom: 0 }}>
                <CartesianGrid strokeDasharray="2 4" vertical={false} />
                <XAxis dataKey="t" type="number" domain={['dataMin', 0]} tickFormatter={(v) => `${v}s`} />
                <YAxis domain={['auto', 'auto']} width={48} tickFormatter={(v) => Number(v).toFixed(2)} />
                <Tooltip {...TT} formatter={(v, n) => [`${Number(v).toFixed(3)} rad`, n === 'ph1' ? 'sottoportante -13' : 'sottoportante +13']} />
                <Line dataKey="ph1" stroke="#7cc4ff" strokeWidth={1.4} dot={false} isAnimationActive={false} />
                <Line dataKey="ph2" stroke="#c79bff" strokeWidth={1.4} dot={false} isAnimationActive={false} />
              </LineChart>
            ) : (
              <ComposedChart data={spec} margin={{ top: 8, right: 4, left: -18, bottom: 0 }}>
                <CartesianGrid strokeDasharray="2 4" vertical={false} />
                <XAxis dataKey="k" interval={7} />
                <YAxis yAxisId="a" domain={['auto', 'auto']} width={48} tickFormatter={(v) => Number(v).toFixed(0)} />
                <YAxis yAxisId="p" orientation="right" domain={[-3.2, 3.2]} width={34} tickFormatter={(v) => Number(v).toFixed(1)} />
                <Tooltip {...TT} formatter={(v, n) => [Number(v).toFixed(2), n === 'amp' ? '|H| (dB)' : 'fase sanificata (rad)']} labelFormatter={(l) => `sottoportante ${l}`} />
                <Bar yAxisId="a" dataKey="amp" fill="#2f9bff" fillOpacity={0.55} isAnimationActive={false} />
                <Line yAxisId="p" dataKey="ph" stroke="#22d39a" dot={false} strokeWidth={1.4} isAnimationActive={false} />
              </ComposedChart>
            )}
          </ResponsiveContainer>
        )}
      </div>
    </div>
  )
}

export function ActivityChart({ series, localization }: { series: SeriesPoint[]; localization?: boolean }) {
  const rows = useMemo(() => {
    if (!series.length) return []
    const t0 = series[series.length - 1].t
    return series.filter((_, i) => i % 2 === 0 || i === series.length - 1).map((p) => ({ ...p, t: +(p.t - t0).toFixed(1) }))
  }, [series])
  if (!rows.length) return <Empty>In attesa di dati…</Empty>
  return (
    <ResponsiveContainer width="100%" height="100%">
      <ComposedChart data={rows} margin={{ top: 8, right: 4, left: -18, bottom: 0 }}>
        <defs><linearGradient id="gI" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stopColor="#22d39a" stopOpacity={0.35} /><stop offset="1" stopColor="#22d39a" stopOpacity={0} /></linearGradient></defs>
        <CartesianGrid strokeDasharray="2 4" vertical={false} />
        <XAxis dataKey="t" type="number" domain={['dataMin', 0]} tickFormatter={(v) => `${v}s`} />
        <YAxis yAxisId="i" width={44} domain={[0, 'auto']} tickFormatter={(v) => Number(v).toFixed(0)} />
        <YAxis yAxisId="e" orientation="right" width={30} allowDecimals={false} domain={[0, (m: number) => Math.max(3, m + 1)]} />
        <Tooltip {...TT} formatter={(v, n) => [n === 'intensity' ? Number(v).toFixed(2) : v, n === 'intensity' ? 'intensità variazioni (z medio)' : n === 'entities' ? (localization ? 'entità stimate' : 'movimento (0/1)') : 'link attivi']} labelFormatter={(l) => `${l} s`} />
        <Area yAxisId="i" dataKey="intensity" stroke="#22d39a" fill="url(#gI)" strokeWidth={1.5} isAnimationActive={false} />
        <Line yAxisId="e" type="stepAfter" dataKey="entities" stroke="#4aaeff" strokeWidth={2} dot={false} isAnimationActive={false} />
        <Line yAxisId="e" type="stepAfter" dataKey="activeLinks" stroke="#f5b544" strokeWidth={1} strokeDasharray="3 3" dot={false} isAnimationActive={false} />
      </ComposedChart>
    </ResponsiveContainer>
  )
}

export function LinkStrip({ links, history, onSelect, selected }: { links: LinkInfo[]; history: Record<string, number[]>; onSelect: (id: string) => void; selected?: string | null }) {
  const sorted = [...links].sort((a, b) => a.link_id.localeCompare(b.link_id))
  return (
    <div className="h-full overflow-y-auto px-3 py-2">
      {sorted.map((l) => {
        const h = history[l.link_id] ?? []
        return (
          <button key={l.link_id} onClick={() => onSelect(l.link_id)} data-tip="Barra = variazione del link rispetto alla stanza vuota (z-score). Clic per vederne i grafici." className={`flex w-full items-center gap-2 rounded px-1 py-[1px] text-left hover:bg-ink-700/40 ${selected === l.link_id ? 'bg-volt-500/10' : ''}`}>
            <span className={`w-[104px] shrink-0 truncate font-mono text-[10px] ${l.stale ? 'text-rose-400 line-through' : l.active ? 'text-signal-400' : 'text-ink-400'}`}>{l.link_id}</span>
            <span className="flex h-3 flex-1 overflow-hidden rounded-sm bg-ink-900">
              {h.map((z, i) => {
                const v = Math.max(0, Math.min(1, (z - 1) / 12))
                return <span key={i} className="h-full flex-1" style={{ background: v < 0.05 ? 'transparent' : `rgba(${v > 0.5 ? '34,211,154' : '47,155,255'},${0.15 + v * 0.85})` }} />
              })}
            </span>
            <span className={`w-9 text-right font-mono text-[10px] ${l.active ? 'text-signal-400' : 'text-ink-500'}`}>{l.z.toFixed(1)}</span>
          </button>
        )
      })}
    </div>
  )
}
