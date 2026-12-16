import { useEffect, useState } from 'react'
import { Brain, ExternalLink, Loader2, RotateCcw } from 'lucide-react'
import { api } from '../lib/api'
import { Notice, Panel } from '../components/ui'
import { fmtDur } from '../lib/format'

interface Sys { version: string; mode: string; config: string; simulated: boolean; storage: string; uptime_s: number; tick_s: number; loop_ms: number; clients: number; udp_port: number; capabilities: { csi: boolean; limitations: string[]; stats?: Record<string, number> } | null }
interface ML { available: boolean; trained: boolean; trained_at: number | null; samples: number; labels: Record<string, number>; features: string[]; report: { classes?: string[]; cv_accuracy?: number | null; n_samples?: number; feature_importance?: Record<string, number>; warning?: string }; min_probability: number }

const PIPE = [
  ['Acquisizione', 'ESP32 UDP · scansione RSSI · simulatore · replay dataset'],
  ['Elaborazione CSI', 'sanificazione fase (CFO/STO) · normalizzazione AGC'],
  ['Filtraggio rumore', 'Hampel · Butterworth zero-fase'],
  ['Anomalie del canale', 'PCA + RSSI · z-score robusto vs baseline vuota'],
  ['Feature', 'energia PCA · Doppler · varianza RSSI · SNR'],
  ['Sensor fusion', 'matched filter + matching pursuit sui link (RTI)'],
  ['Tracking', 'Kalman CV · Hungarian · M-of-N'],
  ['Classificazione', 'regole cinematiche · RandomForest opzionale'],
]

const ENDPOINTS = [
  ['GET', '/api/system', 'stato, modalità, capacità hardware'],
  ['POST', '/api/system/mode', 'cambia DEMO / LIVE / ANALYSIS e config A/B'],
  ['WS', '/ws/live', 'snapshot real-time (5 Hz)'],
  ['GET', '/api/snapshot', 'ultimo snapshot completo'],
  ['GET', '/api/tracks', 'tracce correnti'],
  ['GET/POST/PUT/DELETE', '/api/nodes', 'gestione nodi'],
  ['POST', '/api/nodes/discover', 'ricerca dispositivi'],
  ['POST', '/api/nodes/{id}/test', 'test qualità segnale'],
  ['POST', '/api/nodes/sync', 'sincronizzazione temporale'],
  ['POST', '/api/calibration/start', 'calibrazione ambiente'],
  ['GET', '/api/analytics/*', 'history, hourly, spatial, frequency, anomalies, compare'],
  ['GET', '/api/export', 'CSV / JSON di eventi, tracce, metriche'],
  ['POST', '/api/analysis/upload', 'analisi offline dataset'],
  ['POST', '/api/ml/classifier/train', 'addestramento classificatore'],
]

export default function SystemPage() {
  const [sys, setSys] = useState<Sys | null>(null)
  const [ml, setMl] = useState<ML | null>(null)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  useEffect(() => {
    const f = () => { api.get<Sys>('/system').then(setSys).catch(() => {}); api.get<ML>('/ml/classifier').then(setMl).catch(() => {}) }
    f()
    const i = setInterval(f, 3000)
    return () => clearInterval(i)
  }, [])
  const train = async () => {
    setBusy(true); setErr(null)
    try { await api.post('/ml/classifier/train'); setMl(await api.get<ML>('/ml/classifier')) } catch (e) { setErr((e as Error).message) } finally { setBusy(false) }
  }

  return (
    <div className="grid grid-cols-1 gap-3 xl:grid-cols-3">
      <Panel title="Stato del sistema" bodyClass="p-4">
        {sys && (
          <dl className="grid grid-cols-2 gap-y-2 text-[12.5px]">
            <dt className="text-ink-400">Versione</dt><dd className="font-mono">{sys.version}</dd>
            <dt className="text-ink-400">Modalità</dt><dd className="font-mono">{sys.mode.toUpperCase()} · CFG {sys.config}</dd>
            <dt className="text-ink-400">Dati</dt><dd>{sys.simulated ? <span className="text-amber-400">simulati</span> : sys.mode === 'live' ? <span className="text-signal-400">reali</span> : 'dataset'}</dd>
            <dt className="text-ink-400">Storage</dt><dd className="font-mono">{sys.storage}</dd>
            <dt className="text-ink-400">Uptime</dt><dd className="font-mono">{fmtDur(sys.uptime_s)}</dd>
            <dt className="text-ink-400">Ciclo elaborazione</dt><dd className="font-mono">{sys.loop_ms} ms / {sys.tick_s * 1000} ms</dd>
            <dt className="text-ink-400">Client WebSocket</dt><dd className="font-mono">{sys.clients}</dd>
            <dt className="text-ink-400">Porta UDP CSI</dt><dd className="font-mono">{sys.udp_port}</dd>
            {sys.capabilities?.stats && <><dt className="text-ink-400">Pacchetti live</dt><dd className="font-mono">{sys.capabilities.stats.packets ?? 0} (scartati {sys.capabilities.stats.bad_packets ?? 0})</dd></>}
          </dl>
        )}
        <div className="mt-4 flex gap-2">
          <a className="btn btn-primary" href="/docs" data-tip="Documentazione interattiva delle API REST: permette di provare ogni chiamata dal browser." target="_blank" rel="noreferrer"><ExternalLink size={13} />Swagger UI</a>
          <a className="btn" href="/redoc" data-tip="Documentazione delle API in formato leggibile (sola consultazione)." target="_blank" rel="noreferrer"><ExternalLink size={13} />ReDoc</a>
          <a className="btn" href="/openapi.json" data-tip="Specifica OpenAPI in JSON, per generare client o importare le API in altri strumenti." target="_blank" rel="noreferrer">OpenAPI</a>
        </div>
      </Panel>

      <Panel title="Motion Detection Engine — pipeline" bodyClass="p-4" className="xl:col-span-2">
        <div className="grid grid-cols-2 gap-2 md:grid-cols-4">
          {PIPE.map(([t, d], i) => (
            <div key={t} className="relative rounded-lg border border-ink-700 bg-ink-900/60 p-2.5">
              <div className="font-mono text-[10px] text-volt-400">{String(i + 1).padStart(2, '0')}</div>
              <div className="text-[12.5px] font-semibold text-ink-100">{t}</div>
              <div className="mt-0.5 text-[11px] leading-snug text-ink-400">{d}</div>
            </div>
          ))}
        </div>
        <p className="mt-3 text-[11.5px] leading-relaxed text-ink-400">
          Backend Python (FastAPI, NumPy, SciPy, scikit-learn; PyTorch opzionale) · WebSocket per lo stream · SQLite di default, PostgreSQL + TimescaleDB con <code>WMI_DATABASE_URL</code>.
          Ogni record ha il campo <code>source</code> (demo / live / analysis): i dati simulati non si mescolano mai con quelli reali.
        </p>
      </Panel>

      <Panel title="Classificatore ML (persona / oggetto)" bodyClass="p-4 space-y-3 text-[12.5px]">
        {ml && (
          <>
            <div className="flex items-center gap-2"><Brain size={16} className="text-volt-400" />{ml.trained ? <span className="text-signal-400">addestrato</span> : <span className="text-ink-300">non addestrato — categoria mostrata come “non classificata”</span>}</div>
            <div className="text-ink-300">Campioni raccolti: <b className="font-mono">{ml.samples}</b> {Object.entries(ml.labels).map(([k, v]) => <span key={k} className="ml-2 font-mono text-[11px] text-ink-400">{k}: {v}</span>)}</div>
            {ml.report?.cv_accuracy != null && <div>Accuratezza cross-validation: <b className="font-mono text-signal-400">{(ml.report.cv_accuracy * 100).toFixed(1)}%</b> su {ml.report.n_samples} campioni</div>}
            {ml.report?.feature_importance && (
              <div className="space-y-1">{Object.entries(ml.report.feature_importance).map(([k, v]) => (
                <div key={k} className="flex items-center gap-2 text-[11px]"><span className="w-28 font-mono text-ink-400">{k}</span><div className="h-1.5 flex-1 rounded bg-ink-700"><div className="h-full rounded bg-volt-500" style={{ width: `${v * 100}%` }} /></div></div>
              ))}</div>
            )}
            <div className="flex gap-2">
              <button className="btn btn-primary" onClick={train} disabled={busy || !ml.available} data-tip="Addestra il classificatore (Random Forest) che stima il tipo di entità dalle caratteristiche del segnale. In DEMO usa le etichette della simulazione.">{busy ? <Loader2 size={13} className="animate-spin" /> : <Brain size={13} />}Addestra</button>
              <button className="btn" onClick={() => api.post<ML>('/ml/classifier/reset').then(setMl)} data-tip="Elimina il modello addestrato: le entità torneranno “non classificate” finché non si riaddestra."><RotateCcw size={13} />Reset</button>
            </div>
            {err && <Notice kind="warn">{err}</Notice>}
            <Notice kind="warn">In DEMO le etichette provengono dalla ground truth del simulatore: il modello va validato su dati reali etichettati prima dell’uso. Sotto il {(ml.min_probability * 100).toFixed(0)}% di probabilità la categoria è “non determinata”.</Notice>
          </>
        )}
      </Panel>

      <Panel title="API REST & WebSocket" bodyClass="overflow-y-auto max-h-[380px]" className="xl:col-span-2">
        <table className="data">
          <thead><tr><th>Metodo</th><th>Endpoint</th><th>Descrizione</th></tr></thead>
          <tbody>{ENDPOINTS.map(([m, p, d]) => <tr key={p + m}><td className="font-mono text-[11px] text-volt-300">{m}</td><td className="font-mono text-[11.5px]">{p}</td><td className="text-ink-300">{d}</td></tr>)}</tbody>
        </table>
      </Panel>

      <Panel title="Principi e limiti" bodyClass="p-4 text-[12px] leading-relaxed text-ink-300 space-y-2" className="xl:col-span-3">
        <p><b className="text-ink-100">Solo radio, solo passivo.</b> Il rilevamento si basa esclusivamente sulle variazioni del canale Wi-Fi (CSI/RSSI). Nessuna telecamera, microfono o GPS.</p>
        <p><b className="text-ink-100">Nessuna identificazione.</b> Le tracce hanno ID temporanei, non sono associate a persone né a dispositivi; il sistema non riconosce individui.</p>
        <p><b className="text-ink-100">Incertezza esplicita.</b> Posizioni come stime probabilistiche con ellisse di confidenza; conteggio con intervallo; capacità e limiti dell’hardware sempre mostrati. Le funzioni non supportate dai dati (es. localizzazione con solo RSSI, classificazione senza modello) sono disattivate e indicate come tali.</p>
        {sys?.capabilities?.limitations && <ul className="list-disc pl-5 text-ink-400">{sys.capabilities.limitations.map((l) => <li key={l}>{l}</li>)}</ul>}
      </Panel>
    </div>
  )
}
