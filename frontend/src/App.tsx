import { lazy, Suspense, useEffect, useState } from 'react'
import { Activity, BarChart3, Boxes, Cpu, FileSearch, LayoutTemplate, Map as MapIcon, Radar, Route, Wifi, WifiOff } from 'lucide-react'
import { useLive } from './lib/live'
import { api } from './lib/api'
import type { Config, Mode } from './lib/types'
import { SourceBadge, StatePill, TooltipLayer } from './components/ui'
import Dashboard from './pages/Dashboard'
import MapPage from './pages/MapPage'
import Tracking from './pages/Tracking'
import Network from './pages/Network'
import Analytics from './pages/Analytics'
import Analysis from './pages/Analysis'
import SystemPage from './pages/SystemPage'
import Mapping from './pages/Mapping'

const Map3DPage = lazy(() => import('./pages/Map3DPage'))

const NAV = [
  { id: 'dashboard', label: 'Centro di controllo', icon: Radar, hint: 'Panoramica in tempo reale: indicatori, mappa, segnali dei link, tracce attive ed eventi.' },
  { id: 'map', label: 'Mappa spaziale 2D', icon: MapIcon, hint: 'Mappa a tutto schermo con livelli attivabili: copertura radio, link, zone di sensibilità, traiettorie, incertezza.' },
  { id: 'map3d', label: 'Vista 3D', icon: Boxes, hint: 'Ambiente in 3D con nodi, link e tracce. Trascina per ruotare, rotella per lo zoom.' },
  { id: 'tracking', label: 'Tracking entità', icon: Route, hint: 'Elenco delle tracce anonime con posizione stimata, velocità, direzione, permanenza e storico.' },
  { id: 'network', label: 'Rete di sensing', icon: Cpu, hint: 'Gestione dei nodi: ricerca, registrazione, coordinate, test del segnale, sincronizzazione, calibrazione e planimetria.' },
  { id: 'mapping', label: 'Ricostruzione ambiente', icon: LayoutTemplate, hint: 'Stima sperimentale di pareti, porte e ambienti dalle traiettorie accumulate e dall’attenuazione dei link.' },
  { id: 'analytics', label: 'Analytics & storico', icon: BarChart3, hint: 'Statistiche storiche: andamento, profilo orario, mappa delle zone, anomalie, confronto tra periodi ed esportazione.' },
  { id: 'analysis', label: 'Analisi offline', icon: FileSearch, hint: 'Carica un file CSI/RSSI registrato (JSON, CSV o log esp-csi) e rielaboralo con la stessa pipeline.' },
  { id: 'system', label: 'Sistema & API', icon: Activity, hint: 'Stato del sistema, classificatore ML e documentazione delle API.' },
] as const

type PageId = (typeof NAV)[number]['id']

function usePage(): [PageId, (p: PageId) => void] {
  const get = () => (location.hash.replace('#/', '') || 'dashboard') as PageId
  const [p, setP] = useState<PageId>(get)
  useEffect(() => {
    const f = () => setP(get())
    window.addEventListener('hashchange', f)
    return () => window.removeEventListener('hashchange', f)
  }, [])
  return [p, (np) => { location.hash = `#/${np}` }]
}

function Clock() {
  const [t, setT] = useState(new Date())
  useEffect(() => { const i = setInterval(() => setT(new Date()), 1000); return () => clearInterval(i) }, [])
  return <span className="font-mono text-[12px] text-ink-300">{t.toLocaleTimeString('it-IT', { hour12: false })}</span>
}

function ModeSwitch() {
  const { snapshot } = useLive()
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const mode = (snapshot?.mode ?? snapshot?.source ?? 'demo') as Mode
  const config = (snapshot?.config ?? 'B') as Config
  const set = async (m: Mode, c: Config) => {
    setBusy(true); setErr(null)
    try { await api.post('/system/mode', { mode: m, config: c }) } catch (e) { setErr((e as Error).message) } finally { setBusy(false) }
  }
  const modes: { id: Mode; label: string; title: string }[] = [
    { id: 'demo', label: 'DEMO', title: 'DEMO: simulazione fisica realistica (persone, pareti, rumore radio). Nessun hardware richiesto; tutti i dati sono marcati come simulati.' },
    { id: 'live', label: 'LIVE', title: 'LIVE: dati reali. Config A legge l’RSSI del Wi-Fi tramite la scheda di rete di questo PC; Config B riceve CSI dai nodi ESP32 sulla porta UDP 5500.' },
    { id: 'analysis', label: 'ANALYSIS', title: 'ANALYSIS: ferma l’acquisizione e permette di elaborare file registrati nella pagina “Analisi offline”.' },
  ]
  return (
    <div className="flex items-center gap-2">
      <div className="inline-flex rounded-lg border border-ink-600 bg-ink-900 p-0.5" data-tip={err ?? undefined}>
        {modes.map((m) => (
          <button key={m.id} disabled={busy} data-tip={m.title} onClick={() => set(m.id, config)}
            className={`rounded-md px-2.5 py-1 font-mono text-[11px] font-semibold tracking-wider transition ${mode === m.id ? (m.id === 'demo' ? 'bg-amber-400/90 text-ink-950' : m.id === 'live' ? 'bg-signal-500 text-ink-950' : 'bg-volt-600 text-white') : 'text-ink-400 hover:text-ink-100'}`}>
            {m.label}
          </button>
        ))}
      </div>
      {mode !== 'analysis' && (
        <div className="inline-flex rounded-lg border border-ink-600 bg-ink-900 p-0.5">
          {(['A', 'B'] as Config[]).map((c) => (
            <button key={c} disabled={busy} onClick={() => set(mode, c)}
              data-tip={c === 'A' ? 'Configurazione A — usa il Wi-Fi già presente (router/AP). Solo RSSI: rileva presenza e movimento marcato, nessuna localizzazione.' : 'Configurazione B — rete dedicata di nodi ESP32 con firmware CSI: più link incrociati, localizzazione probabilistica e tracking.'}
              aria-label={c === 'A' ? 'Configurazione A — Wi-Fi esistente (solo RSSI)' : 'Configurazione B — Rete di sensing dedicata (CSI, ESP32)'}
              className={`rounded-md px-2 py-1 font-mono text-[11px] font-semibold transition ${config === c ? 'bg-ink-600 text-white' : 'text-ink-400 hover:text-ink-100'}`}>
              CFG {c}
            </button>
          ))}
        </div>
      )}
    </div>
  )
}

export default function App() {
  const [page, setPage] = usePage()
  const { connected, snapshot } = useLive()
  const [collapsed, setCollapsed] = useState(false)
  const state = connected ? snapshot?.status?.state ?? '…' : 'disconnesso'

  return (
    <div className="flex h-full">
      <TooltipLayer />
      <aside className={`flex shrink-0 flex-col border-r border-ink-700/80 bg-ink-900/80 transition-all ${collapsed ? 'w-[60px]' : 'w-[220px]'} max-md:w-[60px]`}>
        <button onClick={() => setCollapsed(!collapsed)} data-tip={collapsed ? 'Espandi il menu laterale' : 'Comprimi il menu laterale (solo icone)'} className="flex items-center gap-2.5 border-b border-ink-700/80 px-4 py-4 text-left">
          <div className="relative flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-gradient-to-br from-volt-600 to-signal-600 shadow-[0_0_18px_-2px_rgba(47,155,255,0.6)]">
            <Wifi size={17} className="text-white" />
          </div>
          {!collapsed && (
            <div className="leading-tight max-md:hidden">
              <div className="text-[13px] font-bold tracking-wide text-ink-100">Wi-Fi Motion</div>
              <div className="text-[10.5px] font-semibold tracking-[0.18em] text-volt-400">INTELLIGENCE</div>
            </div>
          )}
        </button>
        <nav className="flex-1 space-y-0.5 overflow-y-auto p-2">
          {NAV.map((n) => {
            const Icon = n.icon
            const active = page === n.id
            return (
              <button key={n.id} onClick={() => setPage(n.id)} data-tip={n.hint} aria-label={n.label}
                className={`group flex w-full items-center gap-3 rounded-lg px-3 py-2 text-[12.5px] font-medium transition ${active ? 'bg-volt-500/12 text-volt-300 shadow-[inset_2px_0_0_#2f9bff]' : 'text-ink-300 hover:bg-ink-800 hover:text-ink-100'}`}>
                <Icon size={16} className={active ? 'text-volt-400' : 'text-ink-400 group-hover:text-ink-200'} />
                {!collapsed && <span className="truncate max-md:hidden">{n.label}</span>}
              </button>
            )
          })}
        </nav>
        {!collapsed && (
          <div className="border-t border-ink-700/80 p-3 text-[10.5px] leading-relaxed text-ink-500 max-md:hidden">
            Rilevamento passivo da variazioni del canale radio. Nessuna telecamera, microfono o GPS. Tracce anonime e temporanee.
          </div>
        )}
      </aside>

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex flex-wrap items-center gap-3 border-b border-ink-700/80 bg-ink-900/60 px-4 py-2.5 backdrop-blur">
          <h1 className="text-[14px] font-semibold text-ink-100">{NAV.find((n) => n.id === page)?.label}</h1>
          <StatePill state={state} />
          {snapshot && <SourceBadge source={snapshot.source} />}
          {snapshot?.status?.message && <span className="hidden truncate text-[11.5px] text-ink-400 xl:inline">{snapshot.status.message}</span>}
          <div className="ml-auto flex items-center gap-3">
            <ModeSwitch />
            <span className="flex items-center gap-1.5 text-[11px] text-ink-400" data-tip={connected ? 'Collegamento in tempo reale col server attivo. Il numero è il tempo di elaborazione di un ciclo (ms).' : 'Collegamento col server interrotto: riconnessione automatica in corso.'}>
              {connected ? <Wifi size={14} className="text-signal-400" /> : <WifiOff size={14} className="text-rose-400" />}
              {snapshot?.loop_ms != null && <span className="font-mono">{snapshot.loop_ms.toFixed(0)} ms</span>}
            </span>
            <Clock />
          </div>
        </header>
        <main className="min-h-0 flex-1 overflow-auto p-3">
          {page === 'dashboard' && <Dashboard />}
          {page === 'map' && <MapPage />}
          {page === 'map3d' && <Suspense fallback={<div className="p-6 text-ink-400">Caricamento vista 3D…</div>}><Map3DPage /></Suspense>}
          {page === 'tracking' && <Tracking />}
          {page === 'network' && <Network />}
          {page === 'mapping' && <Mapping />}
          {page === 'analytics' && <Analytics />}
          {page === 'analysis' && <Analysis />}
          {page === 'system' && <SystemPage />}
        </main>
      </div>
    </div>
  )
}
