import { useEffect, useMemo, useRef, useState } from 'react'
import { Area, CartesianGrid, ComposedChart, Legend, Line, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { Download, FileUp, Loader2, Play } from 'lucide-react'
import { api } from '../lib/api'
import type { FloorPlan, Heat, NodeInfo, Track, WmiEvent } from '../lib/types'
import FloorMap, { DEFAULT_LAYERS } from '../components/FloorMap'
import { Empty, Kpi, Notice, Panel } from '../components/ui'
import { EVENT_COLOR, EVENT_LABEL, fmtDateTime, trackColor } from '../lib/format'

interface Result {
  id: string; filename: string; created: number; processing_s: number
  summary: { duration_s: number; packets: number; links: number; csi: boolean; mean_rate_hz: number; motion_fraction: number; tracks: number; events: number; anomalies: number; geometry: string; calibration: string; localization: boolean }
  timeline: { t: number; intensity: number; entities: number | null; active_links: number; quality: number; motion: boolean }[]
  links: Record<string, number[]>
  events: (WmiEvent & { t_rel: number })[]
  tracks: { id: string; start_s: number; duration_s: number; path_m: number; zones: string[]; mean_conf: number; path: [number, number][] }[]
  nodes: NodeInfo[]; floorplan: FloorPlan; heatmap: Heat
}

const TT = { contentStyle: { background: '#121418', border: '1px solid #343a44', borderRadius: 6, fontSize: 11.5 } }

function LinkMatrix({ links }: { links: Record<string, number[]> }) {
  const ref = useRef<HTMLCanvasElement>(null)
  const ids = Object.keys(links).sort()
  useEffect(() => {
    const c = ref.current
    if (!c || !ids.length) return
    const W = c.clientWidth, H = c.clientHeight, dpr = window.devicePixelRatio || 1
    c.width = W * dpr; c.height = H * dpr
    const ctx = c.getContext('2d')!
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
    ctx.clearRect(0, 0, W, H)
    const lw = 110, rh = (H - 4) / ids.length
    ctx.font = '9px JetBrains Mono, Consolas, monospace'
    ids.forEach((id, r) => {
      const z = links[id]
      const cw = (W - lw) / z.length
      ctx.fillStyle = '#6b7480'
      if (rh >= 7) ctx.fillText(id, 2, r * rh + rh * 0.75)
      z.forEach((v, i) => {
        const a = Math.max(0, Math.min(1, (v - 1) / 12))
        if (a < 0.04) return
        ctx.fillStyle = a > 0.5 ? `rgba(34,211,154,${0.2 + a * 0.8})` : `rgba(47,155,255,${0.15 + a * 0.85})`
        ctx.fillRect(lw + i * cw, r * rh, cw + 0.5, rh - 0.5)
      })
    })
  }, [links, ids])
  return <canvas ref={ref} className="h-full w-full" />
}

export default function Analysis() {
  const [file, setFile] = useState<File | null>(null)
  const [calib, setCalib] = useState(0)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const [res, setRes] = useState<Result | null>(null)
  const [recent, setRecent] = useState<{ id: string; filename: string; created: number; summary: Result['summary'] }[]>([])
  const [drag, setDrag] = useState(false)

  useEffect(() => { api.get<typeof recent>('/analysis').then(setRecent).catch(() => {}) }, [res])

  const run = async () => {
    if (!file) return
    setBusy(true); setErr(null)
    const fd = new FormData()
    fd.append('file', file)
    fd.append('calibrate_first_s', String(calib))
    try { setRes(await api.upload<Result>('/analysis/upload', fd)) } catch (e) { setErr((e as Error).message) } finally { setBusy(false) }
  }

  const tracks: Track[] = useMemo(() => (res?.tracks ?? []).filter((t) => t.path.length > 1).map((t) => {
    const [x, y] = t.path[t.path.length - 1]
    return { id: t.id, x, y, vx: 0, vy: 0, speed: 0, heading: null, dwell_s: t.duration_s, state: 'mantenuta', confidence: t.mean_conf, ellipse: [0.3, 0.3, 0], zone: null, zone_name: t.zones.join(', '), activity: '—', category: '—', category_p: null, support: 0, doppler_speed: 0, history: t.path }
  }), [res])

  return (
    <div className="flex flex-col gap-3">
      <div className="grid grid-cols-1 gap-3 xl:grid-cols-[1fr_380px]">
        <Panel title="Analisi offline di dataset CSI / RSSI" bodyClass="p-4 space-y-3">
          <div onDragOver={(e) => { e.preventDefault(); setDrag(true) }} onDragLeave={() => setDrag(false)}
            onDrop={(e) => { e.preventDefault(); setDrag(false); if (e.dataTransfer.files[0]) setFile(e.dataTransfer.files[0]) }}
            className={`flex flex-col items-center justify-center rounded-xl border-2 border-dashed px-6 py-8 text-center transition ${drag ? 'border-volt-400 bg-volt-500/5' : 'border-ink-600'}`}>
            <FileUp className="text-volt-400" size={28} />
            <p className="mt-2 text-[13px] text-ink-200">{file ? <b>{file.name}</b> : 'Trascinare qui un file oppure selezionarlo'}</p>
            <p className="mt-1 text-[11.5px] text-ink-400">CSV (timestamp, link_id, rssi, amp, phase | csi), JSON con nodi e frame, log esp-csi (<code>CSI_DATA,…</code>)</p>
            <label className="btn mt-3 cursor-pointer" data-tip="Apri il selettore file per scegliere il dataset da analizzare (.json, .csv, .txt, .log)."><input type="file" className="hidden" accept=".csv,.json,.txt,.log" onChange={(e) => setFile(e.target.files?.[0] ?? null)} />Scegli file</label>
          </div>
          <div className="flex flex-wrap items-center gap-3 text-[12.5px]">
            <label className="flex items-center gap-2 text-ink-300" data-tip="Secondi iniziali del file registrati a stanza vuota, usati come riferimento (baseline). 0 = baseline adattiva automatica, meno precisa.">Calibra sui primi <input type="number" min={0} max={120} className="input w-16" value={calib} onChange={(e) => setCalib(+e.target.value)} /> s (stanza vuota)</label>
            <button className="btn btn-primary ml-auto" disabled={!file || busy} onClick={run} data-tip="Riproduce il file attraverso la pipeline completa (filtri, rilevamento, fusione, tracking) e mostra i risultati qui sotto.">{busy ? <Loader2 size={14} className="animate-spin" /> : <Play size={14} />}{busy ? 'Elaborazione…' : 'Analizza dataset'}</button>
          </div>
          {err && <Notice kind="warn">{err}</Notice>}
          <Notice>Il dataset viene riprodotto in tempo virtuale attraverso la stessa pipeline del real-time (DSP → rilevamento → sensor fusion → tracking). Senza coordinate dei nodi la localizzazione non è attendibile e viene segnalato. Con 0 s di calibrazione si usa una baseline adattiva.</Notice>
        </Panel>
        <Panel title="Dataset di esempio e storico" bodyClass="p-4 space-y-3 text-[12.5px]">
          <p className="text-ink-300">Dataset <b>simulato</b> (45 s, 28 link CSI, 20 Hz, primi 8 s a stanza vuota) per provare la modalità:</p>
          <div className="flex gap-2">
            <a className="btn" href="/api/analysis/sample?format=json" data-tip="Scarica un dataset di prova simulato in JSON, con posizione dei nodi e planimetria: la localizzazione funziona."><Download size={13} />JSON (con nodi)</a>
            <a className="btn" href="/api/analysis/sample?format=csv" data-tip="Scarica lo stesso dataset in CSV (senza coordinate dei nodi: solo rilevamento, niente localizzazione affidabile)."><Download size={13} />CSV</a>
          </div>
          <div className="label pt-2">Analisi recenti</div>
          {!recent.length ? <div className="text-ink-500">nessuna</div> : recent.map((r) => (
            <button key={r.id} onClick={() => api.get<Result>(`/analysis/${r.id}`).then(setRes)} data-tip="Riapri i risultati di questa analisi (conservate le ultime 8 in memoria)." className={`flex w-full justify-between rounded border px-2 py-1.5 text-left hover:bg-ink-700/40 ${res?.id === r.id ? 'border-volt-500/50' : 'border-ink-700'}`}>
              <span className="truncate">{r.filename}</span><span className="font-mono text-[11px] text-ink-400">{r.summary.duration_s}s · {fmtDateTime(r.created)}</span>
            </button>
          ))}
        </Panel>
      </div>

      {res && (
        <>
          <div className="grid grid-cols-2 gap-3 md:grid-cols-4 xl:grid-cols-7">
            <Kpi label="Durata" value={res.summary.duration_s} unit="s" sub={`${res.summary.packets.toLocaleString('it-IT')} pacchetti`} />
            <Kpi label="Link" value={res.summary.links} sub={`${res.summary.mean_rate_hz} Hz/link · ${res.summary.csi ? 'CSI' : 'solo RSSI'}`} />
            <Kpi label="Tempo con attività" value={(res.summary.motion_fraction * 100).toFixed(0)} unit="%" accent="signal" />
            <Kpi label="Tracce" value={res.summary.tracks} accent="signal" sub={res.summary.localization ? 'localizzazione attiva' : 'localizzazione non disponibile'} />
            <Kpi label="Eventi" value={res.summary.events} />
            <Kpi label="Anomalie / transitori" value={res.summary.anomalies} accent="amber" />
            <Kpi label="Elaborazione" value={res.processing_s} unit="s" accent="ink" sub={res.summary.calibration} />
          </div>
          {res.summary.geometry.startsWith('automatica') && <Notice kind="warn">Il dataset non contiene le coordinate dei nodi: layout automatico, le posizioni stimate non sono attendibili.</Notice>}
          <Panel title={`Timeline — ${res.filename}`} className="h-[260px]" bodyClass="p-1">
            <ResponsiveContainer width="100%" height="100%">
              <ComposedChart data={res.timeline} margin={{ top: 10, right: 8, left: -12, bottom: 0 }}>
                <defs><linearGradient id="ga" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stopColor="#22d39a" stopOpacity={0.35} /><stop offset="1" stopColor="#22d39a" stopOpacity={0} /></linearGradient></defs>
                <CartesianGrid strokeDasharray="2 4" vertical={false} />
                <XAxis dataKey="t" type="number" domain={['dataMin', 'dataMax']} tickFormatter={(v) => `${v}s`} />
                <YAxis yAxisId="i" width={40} />
                <YAxis yAxisId="e" orientation="right" width={30} allowDecimals={false} />
                <Tooltip {...TT} labelFormatter={(l) => `t = ${l} s`} />
                <Legend wrapperStyle={{ fontSize: 11 }} />
                <Area yAxisId="i" dataKey="intensity" name="intensità" stroke="#22d39a" fill="url(#ga)" isAnimationActive={false} />
                <Line yAxisId="e" type="stepAfter" dataKey="entities" name="entità stimate" stroke="#4aaeff" dot={false} strokeWidth={2} isAnimationActive={false} />
                <Line yAxisId="e" type="stepAfter" dataKey="active_links" name="link attivi" stroke="#f5b544" dot={false} strokeWidth={1} strokeDasharray="3 3" isAnimationActive={false} />
              </ComposedChart>
            </ResponsiveContainer>
          </Panel>
          <div className="grid grid-cols-1 gap-3 xl:grid-cols-2">
            <Panel title="Traiettorie ricostruite e attività cumulata" className="h-[420px]" bodyClass="h-full">
              <FloorMap className="h-full w-full" floorplan={res.floorplan} nodes={res.nodes} links={[]} tracks={tracks} heat={res.heatmap.data.length ? res.heatmap : null}
                layers={{ ...DEFAULT_LAYERS, coverage: false, links: false, fresnel: false, uncertainty: false, heat: 'live' }} localization={res.summary.localization} />
            </Panel>
            <Panel title="Variazioni per link nel tempo (z-score)" className="h-[420px]" bodyClass="p-2 h-full">
              <LinkMatrix links={res.links} />
            </Panel>
          </div>
          <div className="grid grid-cols-1 gap-3 xl:grid-cols-2">
            <Panel title="Tracce" className="max-h-[360px]" bodyClass="overflow-y-auto">
              {!res.tracks.length ? <Empty>Nessuna traccia confermata</Empty> : (
                <table className="data"><thead><tr><th>ID</th><th>Inizio</th><th>Durata</th><th>Percorso</th><th>Zone</th><th>Conf.</th></tr></thead>
                  <tbody>{res.tracks.map((t) => <tr key={t.id}><td className="font-mono font-semibold" style={{ color: trackColor(t.id) }}>{t.id}</td><td className="font-mono">{t.start_s}s</td><td className="font-mono">{t.duration_s}s</td><td className="font-mono">{t.path_m} m</td><td>{t.zones.join(', ')}</td><td className="font-mono">{(t.mean_conf * 100).toFixed(0)}%</td></tr>)}</tbody>
                </table>
              )}
            </Panel>
            <Panel title="Eventi rilevati" className="max-h-[360px]" bodyClass="overflow-y-auto">
              {!res.events.length ? <Empty>Nessun evento</Empty> : (
                <table className="data"><thead><tr><th>t</th><th>Tipo</th><th>Descrizione</th></tr></thead>
                  <tbody>{res.events.map((e, i) => <tr key={i}><td className="font-mono">{e.t_rel}s</td><td style={{ color: EVENT_COLOR[e.type] }}>{EVENT_LABEL[e.type] ?? e.type}</td><td className="text-ink-300">{e.message}</td></tr>)}</tbody>
                </table>
              )}
            </Panel>
          </div>
        </>
      )}
    </div>
  )
}
