import { useState } from 'react'
import { useLive } from '../lib/live'
import FloorMap, { DEFAULT_LAYERS, type MapLayers } from '../components/FloorMap'
import { Bar, Notice, Panel, Segmented, Toggle } from '../components/ui'
import { headingLabel, trackColor } from '../lib/format'
import AnalysisIdle from './AnalysisIdle'
import { CalibrationBanner, FloorplanOriginBanner } from './Dashboard'

export default function MapPage() {
  const { snapshot, floorplan, selectLink } = useLive()
  const [layers, setLayers] = useState<MapLayers>({ ...DEFAULT_LAYERS, fresnel: true })
  const [sel, setSel] = useState<string | null>(null)
  if (snapshot?.source === 'analysis') return <AnalysisIdle />
  const set = (k: keyof MapLayers) => (v: boolean) => setLayers({ ...layers, [k]: v })
  const zones = snapshot?.zones ?? {}
  const tr = snapshot?.tracks.find((t) => t.id === sel)

  return (
    <div className="flex h-full flex-col gap-3">
      <CalibrationBanner />
      <FloorplanOriginBanner />
      <div className="grid min-h-0 flex-1 grid-cols-1 gap-3 xl:grid-cols-[1fr_300px]">
        <Panel title={floorplan?.name} bodyClass="h-full" className="min-h-[560px]"
          right={<Segmented value={layers.heat} onChange={(h) => setLayers({ ...layers, heat: h })} options={[{ value: 'live', label: 'Heatmap live', hint: 'Mappa di probabilità di presenza calcolata ora dai link perturbati: dove è più chiara è più probabile che ci sia qualcuno.' }, { value: 'acc', label: 'Cumulata', hint: 'Attività accumulata negli ultimi minuti: mostra le zone più frequentate.' }, { value: 'none', label: 'Off', hint: 'Nasconde la mappa di calore.' }]} />}>
          <FloorMap className="h-full min-h-[520px] w-full" floorplan={floorplan} nodes={snapshot?.nodes ?? []} links={snapshot?.links ?? []} tracks={snapshot?.tracks ?? []}
            heat={snapshot?.heatmap} heatAcc={snapshot?.heat_acc} zones={snapshot?.zones} groundTruth={snapshot?.ground_truth} localization={snapshot?.localization}
            layers={layers} selectedTrack={sel} onSelectTrack={setSel} onSelectLink={selectLink} selectedLink={snapshot?.selected_link} />
        </Panel>
        <div className="flex flex-col gap-3">
          <Panel title="Livelli" bodyClass="p-3.5 space-y-2.5">
            <Toggle checked={layers.rooms} onChange={set('rooms')} label="Planimetria e zone" hint="Pareti, porte e nomi degli ambienti; le zone si colorano in base all’attività rilevata." />
            <Toggle checked={layers.coverage} onChange={set('coverage')} label="Aree di copertura radio" hint="Zona attorno a ciascun link in cui il passaggio di una persona altera il segnale." />
            <Toggle checked={layers.links} onChange={set('links')} label="Collegamenti TX ↔ RX" hint="Linee tra trasmettitori e ricevitori. Più sono luminose, più il segnale è perturbato. Clic su un link per vederne i grafici." />
            <Toggle checked={layers.fresnel} onChange={set('fresnel')} label="Zone di sensibilità (ellissi di Fresnel)" hint="Ellissi attorno a ogni link: un corpo al loro interno attenua il segnale diretto in modo misurabile." />
            <Toggle checked={layers.trails} onChange={set('trails')} label="Traiettorie" hint="Percorso recente di ciascuna traccia anonima." />
            <Toggle checked={layers.uncertainty} onChange={set('uncertainty')} label="Ellissi di confidenza (2σ)" hint="Area in cui la persona si trova con circa il 95% di probabilità: la posizione è una stima, non un punto esatto." />
            {snapshot?.ground_truth && <Toggle checked={layers.groundTruth} onChange={set('groundTruth')} label="Ground truth simulata (validazione)" hint="Solo DEMO: posizione vera delle persone simulate, per valutare l’errore della stima." />}
          </Panel>
          <Panel title="Attività per zona" bodyClass="p-3.5 space-y-2">
            {floorplan?.rooms.map((r) => (
              <div key={r.id} className="flex items-center gap-2 text-[12px]">
                <span className="w-24 shrink-0 text-ink-300">{r.name}</span>
                <Bar value={zones[r.id] ?? 0} color="#22d39a" />
                <span className="w-9 text-right font-mono text-[10.5px] text-ink-400">{((zones[r.id] ?? 0) * 100).toFixed(0)}%</span>
              </div>
            ))}
          </Panel>
          <Panel title={tr ? `Traccia ${tr.id}` : 'Dettaglio traccia'} bodyClass="p-3.5">
            {!tr ? <p className="text-[12px] text-ink-400">Clic su un marker per i dettagli. Clic su un link per vederne il segnale.</p> : (
              <dl className="grid grid-cols-2 gap-y-1.5 text-[12px]">
                <dt className="text-ink-400">Posizione stimata</dt><dd className="font-mono">({tr.x.toFixed(1)}, {tr.y.toFixed(1)}) m</dd>
                <dt className="text-ink-400">Incertezza 1σ</dt><dd className="font-mono">{tr.ellipse[0].toFixed(2)} × {tr.ellipse[1].toFixed(2)} m</dd>
                <dt className="text-ink-400">Zona</dt><dd>{tr.zone_name}</dd>
                <dt className="text-ink-400">Velocità relativa</dt><dd className="font-mono">{tr.speed.toFixed(2)} m/s</dd>
                <dt className="text-ink-400">Direzione</dt><dd className="font-mono">{headingLabel(tr.heading)} {tr.heading != null ? `(${tr.heading.toFixed(0)}°)` : ''}</dd>
                <dt className="text-ink-400">Attività</dt><dd>{tr.activity}</dd>
                <dt className="text-ink-400">Categoria</dt><dd>{tr.category}{tr.category_p != null ? ` (${(tr.category_p * 100).toFixed(0)}%)` : ''}</dd>
                <dt className="text-ink-400">Link a supporto</dt><dd className="font-mono">{tr.support}</dd>
                <dt className="text-ink-400">Confidenza</dt><dd className="font-mono" style={{ color: trackColor(tr.id) }}>{(tr.confidence * 100).toFixed(0)}%</dd>
              </dl>
            )}
          </Panel>
          {snapshot?.localization === false && <Notice kind="warn">Con l’hardware attuale non è possibile stimare posizioni: vengono evidenziati solo i link perturbati. Passare alla configurazione B (nodi ESP32) per la localizzazione.</Notice>}
        </div>
      </div>
    </div>
  )
}
