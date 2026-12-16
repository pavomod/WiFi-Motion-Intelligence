import { useCallback, useEffect, useRef, useState } from 'react'
import { Layers, Play, Save } from 'lucide-react'
import { api, qs } from '../lib/api'
import { useLive } from '../lib/live'
import type { FloorPlan, NodeInfo } from '../lib/types'
import { Bar, Notice, Panel, Segmented, Toggle } from '../components/ui'

interface Wall { x1: number; y1: number; x2: number; y2: number; confidence: number }
interface Door { x: number; y: number; width: number; crossings: number }
interface EstRoom { id: string; name: string; x: number; y: number; w: number; h: number; area_m2: number; usage: number }
interface Estimate {
  status: string; message?: string; source: string; simulated: boolean
  width: number; height: number; res: number; n_points: number; n_segments?: number; hours: number
  occupancy: number[][] | null; walls: Wall[]; doors: Door[]; rooms: EstRoom[]
  wall_loss_db: number | null; path_loss_exp?: number; rf_fit_r2?: number; quality: number
  assumptions: string[]; verdict?: string; reliable?: boolean
  validation?: { wall_recall: number; wall_precision: number; tolerance_m: number; true_interior_wall_m: number; estimated_wall_m: number }
}

const HOURS = [
  { value: '1', label: '1 h' }, { value: '6', label: '6 h' }, { value: '24', label: '24 h' }, { value: '168', label: '7 g' },
] as const
type H = (typeof HOURS)[number]['value']

function MappingCanvas({ est, plan, nodes, layers }: { est: Estimate | null; plan: FloorPlan | null; nodes: NodeInfo[]; layers: Record<string, boolean> }) {
  const ref = useRef<HTMLCanvasElement>(null)
  const draw = useCallback(() => {
    const cv = ref.current
    if (!cv) return
    const W = est?.width ?? plan?.width ?? 10, Hh = est?.height ?? plan?.height ?? 8
    const box = cv.parentElement!.getBoundingClientRect()
    const dpr = window.devicePixelRatio || 1
    cv.width = box.width * dpr; cv.height = box.height * dpr
    const ctx = cv.getContext('2d')!
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
    ctx.clearRect(0, 0, box.width, box.height)
    const pad = 28
    const S = Math.min((box.width - 2 * pad) / W, (box.height - 2 * pad) / Hh)
    const ox = (box.width - W * S) / 2, oy = (box.height - Hh * S) / 2
    const X = (x: number) => ox + x * S, Y = (y: number) => oy + y * S
    ctx.fillStyle = '#0b1118'; ctx.fillRect(X(0), Y(0), W * S, Hh * S)
    // occupancy (where tracks were observed)
    if (layers.occ && est?.occupancy) {
      const g = est.occupancy, gh = g.length, gw = g[0]?.length ?? 0
      const off = document.createElement('canvas')
      off.width = gw; off.height = gh
      const img = off.getContext('2d')!.createImageData(gw, gh)
      for (let j = 0; j < gh; j++) for (let i = 0; i < gw; i++) {
        const v = g[j][i] / 255, k = 4 * (j * gw + i)
        img.data[k] = 34; img.data[k + 1] = 211; img.data[k + 2] = 154
        img.data[k + 3] = v < 0.02 ? 0 : Math.round(255 * Math.min(0.75, 0.08 + v * 0.8))
      }
      off.getContext('2d')!.putImageData(img, 0, 0)
      ctx.imageSmoothingEnabled = true
      ctx.drawImage(off, X(0), Y(0), W * S, Hh * S)
    }
    // reference plan (true plan in DEMO, configured plan in LIVE)
    if (layers.ref && plan) {
      ctx.strokeStyle = 'rgba(160,175,195,0.55)'; ctx.lineWidth = 1.5; ctx.setLineDash([5, 4])
      for (const w of plan.walls ?? []) { ctx.beginPath(); ctx.moveTo(X(w[0]), Y(w[1])); ctx.lineTo(X(w[2]), Y(w[3])); ctx.stroke() }
      ctx.setLineDash([])
    }
    if (est) {
      if (layers.rooms) {
        ctx.font = '600 11px ui-monospace, monospace'
        for (const r of est.rooms) {
          ctx.strokeStyle = 'rgba(74,174,255,0.55)'; ctx.lineWidth = 1; ctx.setLineDash([2, 3])
          ctx.strokeRect(X(r.x) + 2, Y(r.y) + 2, r.w * S - 4, r.h * S - 4); ctx.setLineDash([])
          ctx.fillStyle = '#9cc8ff'
          ctx.fillText(`${r.name.toUpperCase()} · ${r.area_m2} m²`, X(r.x) + 7, Y(r.y) + 15)
        }
      }
      for (const w of est.walls) {
        ctx.strokeStyle = `rgba(255,255,255,${0.35 + 0.65 * w.confidence})`; ctx.lineWidth = 4; ctx.lineCap = 'round'
        ctx.beginPath(); ctx.moveTo(X(w.x1), Y(w.y1)); ctx.lineTo(X(w.x2), Y(w.y2)); ctx.stroke()
      }
      for (const d of est.doors) {
        ctx.fillStyle = '#f5b544'
        ctx.beginPath(); ctx.arc(X(d.x), Y(d.y), 5, 0, 2 * Math.PI); ctx.fill()
      }
    }
    ctx.strokeStyle = 'rgba(120,140,160,0.6)'; ctx.lineWidth = 1; ctx.strokeRect(X(0), Y(0), W * S, Hh * S)
    if (layers.nodes) {
      for (const n of nodes) {
        ctx.fillStyle = n.kind === 'esp32' ? '#22d39a' : '#4aaeff'
        ctx.fillRect(X(n.x) - 4, Y(n.y) - 4, 8, 8)
      }
    }
    // scale bar
    ctx.strokeStyle = '#8796a8'; ctx.lineWidth = 2
    ctx.beginPath(); ctx.moveTo(X(0), Y(Hh) + 14); ctx.lineTo(X(1), Y(Hh) + 14); ctx.stroke()
    ctx.fillStyle = '#8796a8'; ctx.font = '10px ui-monospace, monospace'; ctx.fillText('1 m', X(1) + 6, Y(Hh) + 18)
  }, [est, plan, nodes, layers])
  useEffect(() => {
    draw()
    const ro = new ResizeObserver(draw)
    if (ref.current?.parentElement) ro.observe(ref.current.parentElement)
    return () => ro.disconnect()
  }, [draw])
  return <div className="relative h-[560px] w-full"><canvas ref={ref} className="absolute inset-0 h-full w-full" /></div>
}

export default function Mapping() {
  const { snapshot, floorplan, refreshFloorplan } = useLive()
  const source = snapshot?.source === 'live' ? 'live' : 'demo'
  const [hours, setHours] = useState<H>('24')
  const [est, setEst] = useState<Estimate | null>(null)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const [saved, setSaved] = useState(false)
  const [layers, setLayers] = useState({ occ: true, rooms: true, ref: true, nodes: true })

  const run = useCallback(async () => {
    setBusy(true); setErr(null); setSaved(false)
    try { setEst(await api.get<Estimate>(`/mapping/estimate${qs({ source, hours })}`)) } catch (e) { setErr((e as Error).message) } finally { setBusy(false) }
  }, [source, hours])
  useEffect(() => { run() }, [run])

  const apply = async () => {
    if (!est) return
    try {
      await api.put('/floorplan', {
        name: 'Planimetria stimata dal Wi-Fi', width: est.width, height: est.height,
        rooms: est.rooms.map(({ id, name, x, y, w, h }) => ({ id, name, x, y, w, h })),
        walls: est.walls.map((w) => [w.x1, w.y1, w.x2, w.y2]),
        doors: est.doors.map((d) => [d.x, d.y, d.width]),
      })
      refreshFloorplan(); setSaved(true)
    } catch (e) { setErr((e as Error).message) }
  }

  const ok = est?.status === 'ok'
  return (
    <div className="grid grid-cols-1 gap-3 xl:grid-cols-12">
      <Panel className="xl:col-span-8" title="Ricostruzione ambiente — stima di pareti, porte e ambienti"
        right={<>
          <Segmented value={hours} options={HOURS.map((h) => ({ value: h.value, label: h.label, hint: `Usa le traiettorie delle ultime ${h.label.replace('g', 'giorni').replace('h', 'ore')}: più dati = stima più affidabile.` }))} onChange={setHours} />
          <button className="btn" onClick={run} disabled={busy} data-tip="Ricalcola la stima di pareti, porte e ambienti con i dati del periodo selezionato."><Play size={13} /> {busy ? 'Calcolo…' : 'Ricalcola'}</button>
        </>}>
        <div className="flex flex-wrap items-center gap-4 border-b border-ink-700/60 px-3.5 py-2 text-xs">
          <Toggle checked={layers.occ} onChange={(v) => setLayers({ ...layers, occ: v })} label="Spazio frequentato" hint="Zone in cui sono passate le tracce: lo spazio mai attraversato appare scuro." />
          <Toggle checked={layers.rooms} onChange={(v) => setLayers({ ...layers, rooms: v })} label="Ambienti stimati" hint="Pareti (linee), porte (varchi) e ambienti dedotti dall’algoritmo." />
          <Toggle checked={layers.ref} onChange={(v) => setLayers({ ...layers, ref: v })} label={source === 'demo' ? 'Planimetria reale (sim.)' : 'Planimetria attuale'} hint="Sovrappone, tratteggiata, la planimetria attualmente impostata per confrontarla con la stima." />
          <Toggle checked={layers.nodes} onChange={(v) => setLayers({ ...layers, nodes: v })} label="Nodi" hint="Mostra la posizione dei nodi radio." />
        </div>
        <MappingCanvas est={est} plan={floorplan} nodes={snapshot?.nodes ?? []} layers={layers} />
        <div className="flex flex-wrap gap-4 border-t border-ink-700/60 px-3.5 py-2 text-[11px] text-ink-400">
          <span><span className="mr-1 inline-block h-1 w-5 rounded bg-white align-middle" /> parete stimata (opacità = confidenza)</span>
          <span><span className="mr-1 inline-block h-2.5 w-2.5 rounded-full bg-amber align-middle" /> porta / passaggio</span>
          <span><span className="mr-1 inline-block h-2.5 w-4 bg-signal/50 align-middle" /> zone percorse</span>
          <span><span className="mr-1 inline-block w-5 border-t border-dashed border-ink-300 align-middle" /> riferimento</span>
        </div>
      </Panel>

      <div className="flex flex-col gap-3 xl:col-span-4">
        <Panel title="Esito" bodyClass="space-y-3 p-3.5 text-sm">
          {err && <Notice kind="warn">{err}</Notice>}
          {est && !ok && <Notice kind="warn">{est.message ?? est.status}</Notice>}
          {est && (
            <>
              <div className="flex items-end justify-between">
                <div><div className="label">Affidabilità stima</div><div className="font-mono text-2xl text-volt-300">{est.quality}<span className="text-sm text-ink-400"> /100</span></div></div>
                <div className="text-right text-xs text-ink-400">{est.n_points.toLocaleString('it-IT')} posizioni · {est.n_segments ?? 0} spostamenti<br />{est.hours} h di storico {est.simulated ? '(simulato)' : '(reale)'}</div>
              </div>
              <Bar value={est.quality / 100} />
              {ok && est.verdict && <Notice kind={est.reliable ? 'info' : 'warn'}>{est.verdict}</Notice>}
              {ok && (
                <div className="grid grid-cols-3 gap-2 text-center">
                  <div className="rounded bg-ink-800/70 p-2"><div className="font-mono text-lg">{est.walls.length}</div><div className="label">pareti</div></div>
                  <div className="rounded bg-ink-800/70 p-2"><div className="font-mono text-lg">{est.doors.length}</div><div className="label">porte</div></div>
                  <div className="rounded bg-ink-800/70 p-2"><div className="font-mono text-lg">{est.rooms.length}</div><div className="label">ambienti</div></div>
                </div>
              )}
              {est.wall_loss_db !== null && (
                <div className="text-xs text-ink-300">
                  <div className="label mb-1">Verifica radio (RSSI statico dei link)</div>
                  Attenuazione stimata per parete: <b className="font-mono">{est.wall_loss_db} dB</b> (R² {est.rf_fit_r2}, esponente {est.path_loss_exp}).{' '}
                  {est.wall_loss_db >= 2 && est.wall_loss_db <= 12 ? 'Valore fisicamente plausibile: i link che attraversano le pareti stimate sono effettivamente più attenuati.' : 'Valore non plausibile: le pareti stimate non trovano conferma nell’attenuazione dei link.'}
                </div>
              )}
              {est.validation && (
                <div className="text-xs text-ink-300">
                  <div className="label mb-1">Validazione vs planimetria reale (solo simulazione)</div>
                  Pareti interne ritrovate: <b className="font-mono">{Math.round(est.validation.wall_recall * 100)}%</b> · pareti stimate corrette: <b className="font-mono">{Math.round(est.validation.wall_precision * 100)}%</b> (tolleranza ±{est.validation.tolerance_m} m)
                </div>
              )}
              {source === 'live' && ok && (
                <button className="btn w-full justify-center" onClick={apply} disabled={!est.rooms.length || !est.reliable} data-tip={est.reliable ? 'Sostituisce la planimetria del sistema con quella stimata (solo modalità LIVE). Controllarla prima di applicarla.' : 'Disponibile solo quando la stima è affidabile: servono più dati e pareti confermate dal controllo radio.'}>
                  <Save size={13} /> Usa come planimetria (modificabile in Rete di sensing)
                </button>
              )}
              {saved && <Notice>Planimetria stimata applicata: verificare e correggere nomi e confini degli ambienti.</Notice>}
            </>
          )}
        </Panel>
        <Panel title={<span className="flex items-center gap-1.5"><Layers size={13} /> Come funziona</span>} bodyClass="space-y-2 p-3.5 text-xs leading-relaxed text-ink-300">
          <p>Il Wi-Fi a 20 MHz non “vede” le pareti. La stima usa ciò che è osservabile:</p>
          <p><b>1 · Traiettorie</b> — dove le tracce passano c’è spazio libero; una linea dritta che le tracce avvicinano da entrambi i lati ma quasi non attraversano è una parete; un breve tratto dove gli attraversamenti si concentrano è una porta.</p>
          <p><b>2 · Attenuazione</b> — l’RSSI a stanza vuota dei link conferma (o smentisce) le pareti: i link che le attraversano devono perdere qualche dB in più.</p>
          <ul className="list-disc space-y-1 pl-4 text-ink-400">{(est?.assumptions ?? []).map((a) => <li key={a}>{a}</li>)}</ul>
          <p className="text-ink-400">Nomi e funzione degli ambienti non sono deducibili: vengono numerati.</p>
        </Panel>
      </div>
    </div>
  )
}
