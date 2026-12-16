import { useMemo, useState } from 'react'
import { CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { useLive } from '../lib/live'
import FloorMap, { DEFAULT_LAYERS } from '../components/FloorMap'
import { Bar, Empty, Notice, Panel } from '../components/ui'
import { fmtDur, headingLabel, trackColor } from '../lib/format'
import AnalysisIdle from './AnalysisIdle'

export default function Tracking() {
  const { snapshot, floorplan } = useLive()
  const [sel, setSel] = useState<string | null>(null)
  const tracks = snapshot?.tracks ?? []
  const tr = tracks.find((t) => t.id === sel) ?? tracks[0]
  const hist = useMemo(() => (tr?.history ?? []).map(([x, y], i) => ({ i, x, y })), [tr])
  if (snapshot?.source === 'analysis') return <AnalysisIdle />

  return (
    <div className="flex flex-col gap-3">
      <Notice>
        Ogni traccia riceve un <b>identificativo temporaneo</b> (es. T-0012) generato alla conferma e scartato alla scomparsa: il sistema non associa
        le tracce a identità personali e non riconosce le persone. Posizione, velocità e direzione sono <b>stime</b> con incertezza esplicita.
      </Notice>
      <Panel title={`Tracce confermate (${tracks.length})`} bodyClass="overflow-x-auto">
        {!tracks.length ? <Empty>{snapshot?.localization === false ? 'Tracking spaziale non disponibile: la configurazione corrente non consente la localizzazione.' : 'Nessuna traccia attiva al momento.'}</Empty> : (
          <table className="data">
            <thead><tr><th>ID temporaneo</th><th>Stato</th><th>Posizione stimata</th><th>Incertezza 1σ</th><th>Zona</th><th>Direzione</th><th>Velocità rel.</th><th>Permanenza</th><th>Attività</th><th>Categoria</th><th>Link</th><th>Confidenza</th></tr></thead>
            <tbody>
              {tracks.map((t) => (
                <tr key={t.id} onClick={() => setSel(t.id)} data-tip="Clic per vedere storico spostamenti e coordinate nel tempo di questa traccia." className={`cursor-pointer ${tr?.id === t.id ? 'bg-volt-500/10' : ''}`}>
                  <td className="font-mono font-semibold" style={{ color: trackColor(t.id) }}>{t.id}</td>
                  <td>{t.state === 'attiva' ? <span className="text-signal-400">in movimento</span> : <span className="text-ink-400">posizione mantenuta</span>}</td>
                  <td className="font-mono">({t.x.toFixed(1)}, {t.y.toFixed(1)}) m</td>
                  <td className="font-mono">± {t.ellipse[0].toFixed(2)} m</td>
                  <td>{t.zone_name}</td>
                  <td className="font-mono">{headingLabel(t.heading)}{t.heading != null && <span className="text-ink-500"> {t.heading.toFixed(0)}°</span>}</td>
                  <td className="font-mono">{t.speed.toFixed(2)} m/s</td>
                  <td className="font-mono">{fmtDur(t.dwell_s)}</td>
                  <td>{t.activity}</td>
                  <td className="text-ink-300">{t.category}{t.category_p != null ? ` ${(t.category_p * 100).toFixed(0)}%` : ''}</td>
                  <td className="font-mono">{t.support}</td>
                  <td><div className="flex items-center gap-2"><Bar value={t.confidence} color={trackColor(t.id)} className="w-16" /><span className="font-mono">{(t.confidence * 100).toFixed(0)}%</span></div></td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Panel>
      <div className="grid grid-cols-1 gap-3 xl:grid-cols-2">
        <Panel title={tr ? `Storico spostamenti ${tr.id}` : 'Storico spostamenti'} className="h-[420px]" bodyClass="h-full">
          <FloorMap className="h-full w-full" floorplan={floorplan} nodes={snapshot?.nodes ?? []} links={[]} tracks={tr ? [tr] : []} localization={snapshot?.localization}
            layers={{ ...DEFAULT_LAYERS, heat: 'none', coverage: false, links: false, fresnel: false }} selectedTrack={tr?.id} />
        </Panel>
        <Panel title="Coordinate stimate nel tempo (ultimi ~30 s)" className="h-[420px]" bodyClass="p-2">
          {!hist.length ? <Empty>Selezionare una traccia</Empty> : (
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={hist} margin={{ top: 10, right: 10, left: -10, bottom: 0 }}>
                <CartesianGrid strokeDasharray="2 4" vertical={false} />
                <XAxis dataKey="i" tick={false} />
                <YAxis domain={[0, Math.max(floorplan?.width ?? 10, floorplan?.height ?? 10)]} unit=" m" />
                <Tooltip contentStyle={{ background: '#121418', border: '1px solid #343a44', fontSize: 11.5 }} formatter={(v, n) => [`${Number(v).toFixed(2)} m`, n]} />
                <Line dataKey="x" name="x" stroke="#4aaeff" dot={false} strokeWidth={1.6} isAnimationActive={false} />
                <Line dataKey="y" name="y" stroke="#22d39a" dot={false} strokeWidth={1.6} isAnimationActive={false} />
              </LineChart>
            </ResponsiveContainer>
          )}
        </Panel>
      </div>
    </div>
  )
}
