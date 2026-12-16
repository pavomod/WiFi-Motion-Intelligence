import { useState } from 'react'
import { Activity, Gauge, Radio, Router, Users, Zap, Clock3, Crosshair } from 'lucide-react'
import { useLive } from '../lib/live'
import FloorMap, { DEFAULT_LAYERS, type MapLayers } from '../components/FloorMap'
import { ActivityChart, LinkStrip, SignalCharts } from '../components/SignalCharts'
import EventTimeline from '../components/EventTimeline'
import { Bar, Empty, Kpi, Notice, Panel, Segmented, Toggle } from '../components/ui'
import { EVENT_LABEL, ago, fmtDur, headingLabel, trackColor } from '../lib/format'
import AnalysisIdle from './AnalysisIdle'

const QUALITY_LABEL: Record<string, string> = {
  nodi: 'Nodi online', link: 'Link attivi', snr: 'SNR', campionamento: 'Campionamento', calibrazione: 'Calibrazione', hardware: 'Capacità HW', geometria: 'Geometria',
}

/** In LIVE the floor plan is typed by the user, never detected: say so, and warn while it is the placeholder. */
export function FloorplanOriginBanner() {
  const { snapshot, floorplan } = useLive()
  if (snapshot?.source !== 'live' || !floorplan) return null
  const placeholder = floorplan.name.startsWith('Ambiente live (da configurare)')
  return (
    <Notice kind={placeholder ? 'warn' : 'info'}>
      {placeholder
        ? <>Planimetria <b>non configurata</b>: quella mostrata è un rettangolo segnaposto. Disegnare stanze, porte e dimensioni reali in <a className="underline" href="#/network">Rete di sensing → Planimetria ambiente live</a>.</>
        : <>La planimetria “{floorplan.name}” (stanze, pareti, porte) è quella <b>inserita manualmente</b> in Rete di sensing: il Wi-Fi non la rileva. Le posizioni delle persone invece sono stimate dai segnali.</>}
    </Notice>
  )
}

export function CalibrationBanner() {
  const { snapshot } = useLive()
  const c = snapshot?.calibration
  if (!c?.active) return null
  return (
    <div className="panel flex items-center gap-3 border-volt-500/40 px-4 py-2.5">
      <Crosshair size={16} className="pulse-dot text-volt-400" />
      <div className="text-[12.5px] text-ink-200">
        <b className="text-volt-300">Calibrazione in corso</b> — acquisizione della baseline del canale a stanza vuota. {snapshot?.source === 'demo' ? 'In DEMO l’ambiente viene svuotato automaticamente.' : 'Mantenere l’ambiente vuoto e immobile.'}
      </div>
      <Bar value={c.progress} className="ml-auto max-w-[240px]" />
      <span className="font-mono text-[11px] text-ink-400">{(c.progress * 100).toFixed(0)}%</span>
    </div>
  )
}

export default function Dashboard() {
  const { snapshot, series, events, floorplan, linkHistory, selectLink } = useLive()
  const [layers, setLayers] = useState<MapLayers>(DEFAULT_LAYERS)
  const [selTrack, setSelTrack] = useState<string | null>(null)
  if (snapshot?.source === 'analysis') return <AnalysisIdle />
  const k = snapshot?.kpi
  const caps = snapshot?.capabilities
  const loc = snapshot?.localization !== false
  const q = k?.quality ?? 0
  const qColor = q >= 75 ? '#22d39a' : q >= 50 ? '#f5b544' : '#ff6b81'
  const last = k?.last_event

  return (
    <div className="flex flex-col gap-3">
      <CalibrationBanner />
      <FloorplanOriginBanner />
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4 xl:grid-cols-7">
        <Kpi label="Access point attivi" value={k ? `${k.active_aps}` : '—'} unit={k ? `TX · ${k.active_nodes}/${k.total_nodes} nodi` : ''} icon={<Router size={15} />}
          sub={k ? `${k.active_links}/${k.total_links} link in acquisizione` : 'in attesa'} />
        <Kpi label="Entità rilevate" accent="signal" icon={<Users size={15} />}
          value={k ? (k.entity_count ?? (k.motion_active ? '≥1' : '0')) : '—'}
          sub={k ? (k.entity_count != null ? `stima ${k.entity_range[0]}–${k.entity_range[1]} (tracce confermate)` : 'conteggio non disponibile (solo RSSI)') : ''} />
        <Kpi label="Eventi movimento / min" value={k?.events_per_min ?? '—'} icon={<Activity size={15} />} accent="volt" sub="ultimi 60 s" />
        <Kpi label="Intensità variazioni" value={k ? k.motion_intensity.toFixed(1) : '—'} unit="z̄" icon={<Zap size={15} />} accent={k && k.motion_intensity > 3 ? 'amber' : 'ink'}
          sub={k?.motion_active ? 'attività in corso' : 'canale stabile'} />
        <div className="panel px-3.5 py-3">
          <div className="flex items-center justify-between"><span className="label">Qualità rilevamento</span><Gauge size={15} className="opacity-70" style={{ color: qColor }} /></div>
          <div className="mt-1.5 flex items-baseline gap-1"><span className="font-mono text-[26px] leading-none font-semibold" style={{ color: qColor }}>{k ? q.toFixed(0) : '—'}</span><span className="text-xs text-ink-400">/100</span></div>
          <Bar value={q / 100} color={qColor} className="mt-2" />
        </div>
        <Kpi label="Ultimo evento" value={<span className="text-[14px]">{last ? EVENT_LABEL[last.type] ?? last.type : '—'}</span>} icon={<Clock3 size={15} />} accent="ink"
          sub={last ? `${ago(last.ts)} · ${last.message}` : 'nessuno'} />
        <Kpi label="Stato sistema" value={<span className="text-[14px] uppercase">{snapshot?.status.state ?? '—'}</span>} icon={<Radio size={15} />}
          accent={snapshot?.status.state === 'operativo' ? 'signal' : snapshot?.status.state === 'degradato' ? 'amber' : 'volt'}
          sub={snapshot?.loc_error_m != null ? `errore medio vs ground truth: ${snapshot.loc_error_m} m` : snapshot?.status.message} />
      </div>

      <div className="grid grid-cols-1 gap-3 xl:grid-cols-12">
        <Panel className="xl:col-span-8" title={floorplan?.name ?? 'Mappa ambiente'} bodyClass="flex flex-col"
          right={<>
            <Segmented value={layers.heat} onChange={(h) => setLayers({ ...layers, heat: h })} options={[{ value: 'live', label: 'Heatmap live', hint: 'Mappa di probabilità di presenza calcolata ora dai link perturbati: dove è più chiara è più probabile che ci sia qualcuno.' }, { value: 'acc', label: 'Attività cumulata', hint: 'Attività accumulata negli ultimi minuti: mostra le zone più frequentate.' }, { value: 'none', label: 'Off', hint: 'Nasconde la mappa di calore.' }]} />
            <Toggle checked={layers.links} onChange={(v) => setLayers({ ...layers, links: v })} label="Link" hint="Mostra i collegamenti radio tra trasmettitore e ricevitore; si illuminano quando il segnale viene perturbato." />
            <Toggle checked={layers.coverage} onChange={(v) => setLayers({ ...layers, coverage: v })} label="Copertura" hint="Mostra le aree coperte dai link (ellissi di Fresnel): fuori da queste aree il movimento non è rilevabile." />
            {snapshot?.ground_truth && <Toggle checked={layers.groundTruth} onChange={(v) => setLayers({ ...layers, groundTruth: v })} label="Ground truth (sim.)" hint="Solo DEMO: mostra la posizione vera delle persone simulate, per confrontarla con la stima." />}
          </>}>
          <FloorMap className="h-[480px] w-full" floorplan={floorplan} nodes={snapshot?.nodes ?? []} links={snapshot?.links ?? []} tracks={snapshot?.tracks ?? []}
            heat={snapshot?.heatmap} heatAcc={snapshot?.heat_acc} zones={snapshot?.zones} groundTruth={snapshot?.ground_truth} localization={snapshot?.localization}
            layers={layers} selectedTrack={selTrack} onSelectTrack={setSelTrack} onSelectLink={selectLink} selectedLink={snapshot?.selected_link} />
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1 border-t border-ink-700/70 px-3.5 py-2 text-[11px] text-ink-400">
            <span className="flex items-center gap-1.5"><span className="inline-block h-2.5 w-2.5 rotate-45 border-2 border-signal-500" /> nodo ESP32</span>
            <span className="flex items-center gap-1.5"><span className="inline-block h-2.5 w-2.5 border-2 border-volt-400" /> router / AP</span>
            <span className="flex items-center gap-1.5"><span className="inline-block h-0.5 w-5 bg-signal-400" /> link perturbato</span>
            <span className="flex items-center gap-1.5"><span className="inline-block h-3 w-4 rounded-full border border-signal-500/60 bg-signal-500/10" /> incertezza 2σ</span>
            <span className="ml-auto">Posizioni = stime probabilistiche, non coordinate esatte</span>
          </div>
        </Panel>

        <div className="flex flex-col gap-3 xl:col-span-4">
          <Panel title="Pannello real-time" bodyClass="p-3.5 space-y-3">
            <div className="grid grid-cols-2 gap-2 text-[12px]">
              <div><div className="label">Modalità</div><div className="mt-0.5 font-mono text-ink-100">{snapshot?.source?.toUpperCase()} · CFG {snapshot?.config}</div></div>
              <div><div className="label">Sorgente dati</div><div className="mt-0.5 text-ink-100">{caps?.csi ? 'CSI + RSSI' : 'solo RSSI'}</div></div>
              <div><div className="label">Localizzazione</div><div className={`mt-0.5 ${loc ? 'text-signal-400' : 'text-amber-400'}`}>{loc ? 'probabilistica attiva' : 'non disponibile'}</div></div>
              <div><div className="label">Calibrazione</div><div className="mt-0.5 font-mono text-ink-100">{snapshot?.calibration ? `${snapshot.calibration.calibrated_links}/${snapshot.calibration.total_links} link` : '—'}</div></div>
            </div>
            <div>
              <div className="label mb-1.5">Componenti qualità</div>
              <div className="grid grid-cols-2 gap-x-4 gap-y-1.5">
                {k && Object.entries(k.quality_parts).map(([name, v]) => (
                  <div key={name} className="flex items-center gap-2 text-[11px]">
                    <span className="w-24 shrink-0 text-ink-400">{QUALITY_LABEL[name] ?? name}</span>
                    <Bar value={v} color={v > 0.75 ? '#22d39a' : v > 0.45 ? '#f5b544' : '#ff6b81'} />
                  </div>
                ))}
              </div>
            </div>
            {caps?.limitations?.length ? (
              <Notice kind={snapshot?.config === 'A' ? 'warn' : 'info'}>
                <ul className="list-disc space-y-0.5 pl-4">{caps.limitations.slice(0, 4).map((l) => <li key={l}>{l}</li>)}</ul>
              </Notice>
            ) : null}
          </Panel>
          <Panel title={`Tracce attive (${snapshot?.tracks.length ?? 0})`} className="min-h-[180px] flex-1" bodyClass="overflow-y-auto">
            {!snapshot?.tracks.length ? <Empty>{loc ? 'Nessuna traccia confermata' : 'Tracking spaziale non disponibile in questa configurazione'}</Empty> : (
              <table className="data">
                <thead><tr><th>ID</th><th>Zona</th><th>Vel.</th><th>Dir.</th><th>Perm.</th><th>Conf.</th></tr></thead>
                <tbody>
                  {snapshot.tracks.map((t) => (
                    <tr key={t.id} onClick={() => setSelTrack(t.id)} data-tip="Clic per evidenziare questa traccia sulla mappa." className={`cursor-pointer ${selTrack === t.id ? 'bg-volt-500/10' : ''}`}>
                      <td className="font-mono font-semibold" style={{ color: trackColor(t.id) }}>{t.id}{t.state === 'mantenuta' && <span className="ml-1 text-[9px] text-ink-500">ferma</span>}</td>
                      <td>{t.zone_name}</td>
                      <td className="font-mono">{t.speed.toFixed(2)}</td>
                      <td className="font-mono">{headingLabel(t.heading)}</td>
                      <td className="font-mono">{fmtDur(t.dwell_s)}</td>
                      <td><div className="flex items-center gap-1.5"><Bar value={t.confidence} color={trackColor(t.id)} className="w-10" /><span className="font-mono text-[10.5px]">{(t.confidence * 100).toFixed(0)}</span></div></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </Panel>
        </div>
      </div>

      <div className="grid grid-cols-1 gap-3 lg:grid-cols-2 xl:grid-cols-12">
        <Panel title="Segnale del link (CSI / RSSI)" className="h-[290px] xl:col-span-4">
          <SignalCharts chart={snapshot?.chart} links={snapshot?.links ?? []} selected={snapshot?.selected_link} onSelect={selectLink} />
        </Panel>
        <Panel title="Attività nel tempo (2 min)" className="h-[290px] xl:col-span-3" bodyClass="p-1">
          <ActivityChart series={series} localization={loc} />
        </Panel>
        <Panel title="Variazioni per link (z-score, 30 s)" className="h-[290px] xl:col-span-2">
          <LinkStrip links={snapshot?.links ?? []} history={linkHistory} onSelect={selectLink} selected={snapshot?.selected_link} />
        </Panel>
        <Panel title="Timeline eventi" className="h-[290px] xl:col-span-3">
          <EventTimeline events={events} />
        </Panel>
      </div>
    </div>
  )
}
