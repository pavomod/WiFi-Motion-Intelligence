import { useEffect, useMemo, useState } from 'react'
import { Clock, Crosshair, Gauge, Plus, Save, Search, Trash2 } from 'lucide-react'
import { useLive } from '../lib/live'
import { api } from '../lib/api'
import type { NodeInfo } from '../lib/types'
import FloorMap, { DEFAULT_LAYERS } from '../components/FloorMap'
import { Empty, Notice, Panel } from '../components/ui'
import { ago } from '../lib/format'
import AnalysisIdle from './AnalysisIdle'
import { CalibrationBanner } from './Dashboard'

interface TestResult { node: string; verdict: string; issues?: string[]; advice: string; links: { link: string; pkt_rate: number; loss_pct: number; rssi_mean: number | null; rssi_std: number; snr_db: number | null; stale: boolean }[] }

const STATUS_COLOR: Record<string, string> = { online: 'text-signal-400', offline: 'text-rose-400', pending: 'text-amber-400', degraded: 'text-amber-400' }

export default function Network() {
  const { snapshot, floorplan, refreshFloorplan } = useLive()
  const [draft, setDraft] = useState<Record<string, { x: number; y: number; z: number }>>({})
  const [discovered, setDiscovered] = useState<NodeInfo[] | null>(null)
  const [reg, setReg] = useState<Record<string, { x: number; y: number; z: number; role: string }>>({})
  const [test, setTest] = useState<TestResult | null>(null)
  const [sync, setSync] = useState<Record<string, number> | null>(null)
  const [msg, setMsg] = useState<{ kind: 'ok' | 'err'; text: string } | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const [calDur, setCalDur] = useState(8)
  const [manual, setManual] = useState({ id: '', kind: 'esp32', role: 'rx', x: 1, y: 1, z: 1, ip: '' })

  const nodes = useMemo(() => (snapshot?.nodes ?? []).filter((n) => n.registered), [snapshot?.nodes])
  const pending = (snapshot?.nodes ?? []).filter((n) => !n.registered)
  const viewNodes = nodes.map((n) => (draft[n.id] ? { ...n, ...draft[n.id] } : n))
  const isLive = snapshot?.source === 'live'
  useEffect(() => { if (msg) { const t = setTimeout(() => setMsg(null), 5000); return () => clearTimeout(t) } }, [msg])
  if (snapshot?.source === 'analysis') return <AnalysisIdle />

  const run = async (key: string, fn: () => Promise<void>) => {
    setBusy(key)
    try { await fn() } catch (e) { setMsg({ kind: 'err', text: (e as Error).message }) } finally { setBusy(null) }
  }
  const saveCoords = (id: string) => run(`save-${id}`, async () => {
    await api.put(`/nodes/${id}`, draft[id])
    setDraft((d) => { const n = { ...d }; delete n[id]; return n })
    setMsg({ kind: 'ok', text: `Coordinate di ${id} salvate. Ricalibrare i link interessati.` })
  })
  const discover = () => run('discover', async () => {
    const r = await api.post<NodeInfo[]>('/nodes/discover')
    setDiscovered(r)
    setReg(Object.fromEntries(r.map((n) => [n.id, { x: floorplan ? floorplan.width / 2 : 1, y: floorplan ? floorplan.height / 2 : 1, z: 1, role: n.role }])))
    setMsg({ kind: 'ok', text: r.length ? `${r.length} dispositivi trovati non registrati` : 'Nessun nuovo dispositivo trovato' })
  })
  const register = (n: NodeInfo) => run(`reg-${n.id}`, async () => {
    const r = reg[n.id]
    await api.post('/nodes', { id: n.id, name: n.name, kind: n.kind, role: r.role, x: r.x, y: r.y, z: r.z, ip: n.ip, mac: n.mac })
    setDiscovered((d) => d?.filter((x) => x.id !== n.id) ?? null)
    setMsg({ kind: 'ok', text: `Nodo ${n.id} registrato` })
  })
  const registerManual = () => run('manual', async () => {
    if (!manual.id) throw new Error('ID dispositivo obbligatorio')
    await api.post('/nodes', { ...manual, name: manual.id })
    setMsg({ kind: 'ok', text: `Nodo ${manual.id} registrato` })
  })
  const remove = (id: string) => run(`del-${id}`, async () => {
    if (!confirm(`Rimuovere il nodo ${id} dalla rete di sensing?`)) return
    await api.del(`/nodes/${id}`)
    setMsg({ kind: 'ok', text: `Nodo ${id} rimosso` })
  })
  const doTest = (id: string) => run(`test-${id}`, async () => { setTest(await api.post<TestResult>(`/nodes/${id}/test`)) })
  const doSync = () => run('sync', async () => {
    const r = await api.post<{ offsets_before_ms: Record<string, number> }>('/nodes/sync')
    setSync(r.offsets_before_ms)
    setMsg({ kind: 'ok', text: 'Sincronizzazione temporale completata' })
  })
  const calibrate = () => run('cal', async () => {
    if (isLive && !confirm('La calibrazione richiede l’ambiente VUOTO e immobile per tutta la durata. Procedere?')) return
    await api.post('/calibration/start', { duration_s: calDur })
  })

  return (
    <div className="flex flex-col gap-3">
      <CalibrationBanner />
      {msg && <div className={`panel fade-in px-4 py-2 text-[12.5px] ${msg.kind === 'ok' ? 'border-signal-500/40 text-signal-300' : 'border-rose-400/40 text-rose-300'}`}>{msg.text}</div>}

      <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
        <div className={`panel p-4 ${snapshot?.config === 'A' ? 'ring-1 ring-volt-500/60' : ''}`}>
          <div className="flex items-center justify-between"><h3 className="text-[13px] font-semibold">Configurazione A — Wi-Fi esistente</h3>{snapshot?.config === 'A' && <span className="label !text-volt-300">attiva</span>}</div>
          <p className="mt-1.5 text-[12px] leading-relaxed text-ink-300">Usa router e access point già presenti. Le schede Wi-Fi commerciali espongono solo l’RSSI dei beacon: rilevamento di presenza/movimento marcato, nessuna localizzazione, campionamento lento.</p>
        </div>
        <div className={`panel p-4 ${snapshot?.config === 'B' ? 'ring-1 ring-signal-500/60' : ''}`}>
          <div className="flex items-center justify-between"><h3 className="text-[13px] font-semibold">Configurazione B — Rete di sensing dedicata</h3>{snapshot?.config === 'B' && <span className="label !text-signal-400">attiva</span>}</div>
          <p className="mt-1.5 text-[12px] leading-relaxed text-ink-300">Nodi ESP32 con firmware CSI distribuiti nell’ambiente (UDP {snapshot?.capabilities?.udp_port ?? 5500}). Molti link incrociati permettono correlazione multi-nodo, localizzazione probabilistica e tracking.</p>
        </div>
      </div>

      <div className="grid grid-cols-1 gap-3 xl:grid-cols-[1fr_420px]">
        <Panel title={`Nodi registrati (${nodes.length})`} bodyClass="overflow-x-auto"
          right={<>
            <button className="btn" onClick={discover} disabled={busy === 'discover'} data-tip="Cerca nuovi dispositivi: in Config A le reti Wi-Fi visibili dal PC, in Config B i nodi ESP32 che inviano pacchetti al server. Compaiono in “Dispositivi scoperti”."><Search size={14} />Ricerca dispositivi</button>
            <button className="btn" onClick={doSync} disabled={busy === 'sync'} data-tip="Allinea gli orologi dei nodi a quello del server e mostra lo scarto misurato. Utile se le misure dei link risultano sfasate nel tempo."><Clock size={14} />Sincronizza</button>
          </>}>
          {floorplan && nodes.some((n) => n.x < 0 || n.y < 0 || n.x > floorplan.width || n.y > floorplan.height) && (
            <div className="p-2"><Notice kind="warn">
              Alcuni nodi ({nodes.filter((n) => n.x < 0 || n.y < 0 || n.x > floorplan.width || n.y > floorplan.height).map((n) => n.id).join(', ')}) sono fuori dalla planimetria ({floorplan.width} × {floorplan.height} m): aggiornare le dimensioni in “Planimetria ambiente live” oppure correggere le coordinate.
            </Notice></div>
          )}
          {!nodes.length ? <Empty>{isLive ? 'Nessun nodo registrato. Avviare i nodi ESP32 (inviano pacchetti UDP al server) e usare “Ricerca dispositivi”, oppure registrare manualmente.' : 'Nessun nodo'}</Empty> : (
            <table className="data">
              <thead><tr><th>ID</th><th>Tipo</th><th>Ruolo</th><th>X</th><th>Y</th><th>Z</th><th>IP</th><th>Stato</th><th>RSSI</th><th>Camp.</th><th>CSI</th><th>Ultima com.</th><th>Clock</th><th /></tr></thead>
              <tbody>
                {viewNodes.map((n) => {
                  const dirty = !!draft[n.id]
                  const inp = (k: 'x' | 'y' | 'z') => (
                    <input type="number" step={0.1} className="input w-16 font-mono" value={n[k]} data-tip={k === 'x' ? 'Coordinata X in metri: distanza dal bordo sinistro della planimetria. Dopo la modifica premere il pulsante Salva.' : k === 'y' ? 'Coordinata Y in metri: distanza dal bordo superiore della planimetria. Dopo la modifica premere il pulsante Salva.' : 'Altezza dal pavimento in metri (consigliata 0,8–1,5 m, simile per tutti i nodi).'}
                      onChange={(e) => setDraft((d) => ({ ...d, [n.id]: { ...{ x: n.x, y: n.y, z: n.z }, ...d[n.id], [k]: parseFloat(e.target.value) || 0 } }))} />
                  )
                  return (
                    <tr key={n.id}>
                      <td><div className="font-mono font-semibold">{n.id}</div><div className="text-[10.5px] text-ink-400">{n.name}</div></td>
                      <td className="uppercase">{n.kind}</td>
                      <td className="font-mono uppercase">{n.role}</td>
                      <td>{inp('x')}</td><td>{inp('y')}</td><td>{inp('z')}</td>
                      <td className="font-mono text-[11px]">{n.ip || '—'}</td>
                      <td className={`font-semibold ${STATUS_COLOR[n.status]}`}>{n.status}</td>
                      <td className="font-mono">{n.rssi != null ? `${n.rssi.toFixed(0)} dBm` : '—'}</td>
                      <td className="font-mono">{n.sample_rate_hz.toFixed(0)} Hz</td>
                      <td>{n.csi_capable ? (n.csi_active ? <span className="text-signal-400">attivo</span> : <span className="text-amber-400">inattivo</span>) : <span className="text-ink-500">non supp.</span>}</td>
                      <td className="text-[11px] text-ink-300">{ago(n.last_seen)}</td>
                      <td className="font-mono text-[11px]">{n.clock_offset_ms != null ? `${n.clock_offset_ms.toFixed(1)} ms` : '—'}</td>
                      <td className="whitespace-nowrap">
                        {dirty && <button className="btn btn-primary !px-2 !py-1" data-tip="Salva le nuove coordinate del nodo. La geometria dei link viene ricalcolata; è consigliabile ripetere la calibrazione." onClick={() => saveCoords(n.id)}><Save size={13} /></button>}
                        <button className="btn btn-ghost !px-2 !py-1" data-tip="Test qualità segnale: misura per ogni link del nodo pacchetti al secondo, perdita, RSSI e rapporto segnale/rumore, con un giudizio e consigli." onClick={() => doTest(n.id)}><Gauge size={13} /></button>
                        <button className="btn btn-ghost !px-2 !py-1 text-rose-400" data-tip="Rimuove il nodo dal sistema. Se continua a trasmettere ricomparirà tra i dispositivi scoperti." onClick={() => remove(n.id)}><Trash2 size={13} /></button>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          )}
        </Panel>

        <Panel title="Posizionamento (trascina i nodi)" className="h-[420px]" bodyClass="h-full">
          <FloorMap className="h-full w-full" floorplan={floorplan} nodes={viewNodes} links={snapshot?.links ?? []} tracks={[]}
            layers={{ ...DEFAULT_LAYERS, heat: 'none', fresnel: false, trails: false }} editNodes
            onMoveNode={(id, x, y) => setDraft((d) => ({ ...d, [id]: { ...{ z: nodes.find((n) => n.id === id)?.z ?? 1 }, ...d[id], x, y } }))} />
        </Panel>
      </div>

      <div className="grid grid-cols-1 gap-3 xl:grid-cols-3">
        <Panel title="Dispositivi scoperti" bodyClass="p-3 space-y-2">
          {(discovered ?? pending).length === 0 ? <Empty>Usare “Ricerca dispositivi” per individuare nuovi nodi in rete</Empty> : (discovered ?? pending).map((n) => {
            const r = reg[n.id] ?? { x: 1, y: 1, z: 1, role: n.role }
            const upd = (k: string, v: string | number) => setReg((s) => ({ ...s, [n.id]: { ...r, [k]: v } }))
            return (
              <div key={n.id} className="rounded-lg border border-ink-700 p-2.5">
                <div className="flex items-center justify-between text-[12px]"><span className="font-mono font-semibold">{n.id}</span><span className="text-ink-400">{n.kind.toUpperCase()} · {n.ip || n.mac} {n.rssi != null && `· ${n.rssi.toFixed(0)} dBm`}</span></div>
                <div className="mt-2 flex flex-wrap items-center gap-1.5 text-[11px] text-ink-400">
                  X <input type="number" step={0.1} className="input w-14" data-tip="Coordinata X in metri: distanza dal bordo sinistro della planimetria." value={r.x} onChange={(e) => upd('x', +e.target.value)} />
                  Y <input type="number" step={0.1} className="input w-14" data-tip="Coordinata Y in metri: distanza dal bordo superiore della planimetria." value={r.y} onChange={(e) => upd('y', +e.target.value)} />
                  Z <input type="number" step={0.1} className="input w-14" data-tip="Altezza dal pavimento in metri (consigliata 0,8–1,5 m, simile per tutti i nodi)." value={r.z} onChange={(e) => upd('z', +e.target.value)} />
                  <select className="input" data-tip="Ruolo radio: TX = solo trasmette, RX = solo riceve e misura, TX+RX = entrambi (consigliato per gli ESP32: più link)." value={r.role} onChange={(e) => upd('role', e.target.value)}><option value="rx">RX</option><option value="tx">TX</option><option value="txrx">TX+RX</option></select>
                  <button className="btn btn-primary ml-auto !py-1" data-tip="Aggiunge il dispositivo al sistema con la posizione e il ruolo indicati: i suoi link entrano subito nell’elaborazione." onClick={() => register(n)} disabled={busy === `reg-${n.id}`}><Plus size={13} />Registra</button>
                </div>
              </div>
            )
          })}
          <details className="rounded-lg border border-ink-700 p-2.5 text-[12px]">
            <summary className="cursor-pointer text-ink-300" data-tip="Registra un nodo a mano, senza attendere che venga scoperto (ad esempio prima di accenderlo).">Registrazione manuale</summary>
            <div className="mt-2 grid grid-cols-3 gap-1.5">
              <input className="input col-span-3" data-tip="Nome univoco del nodo. Per gli ESP32 deve coincidere con il node_id configurato nel firmware." placeholder="ID dispositivo (es. ESP-09)" value={manual.id} onChange={(e) => setManual({ ...manual, id: e.target.value })} />
              <select className="input" data-tip="Tipo di dispositivo: esp32 = nodo CSI dedicato; router/ap = punto di accesso Wi-Fi; sensor/receiver = altri ricevitori." value={manual.kind} onChange={(e) => setManual({ ...manual, kind: e.target.value })}>{['esp32', 'router', 'ap', 'sensor', 'receiver'].map((k) => <option key={k}>{k}</option>)}</select>
              <select className="input" data-tip="Ruolo radio: TX = solo trasmette, RX = solo riceve e misura, TX+RX = entrambi (consigliato per gli ESP32: più link)." value={manual.role} onChange={(e) => setManual({ ...manual, role: e.target.value })}><option value="rx">RX</option><option value="tx">TX</option><option value="txrx">TX+RX</option></select>
              <input className="input" data-tip="Indirizzo IP del dispositivo in rete locale (facoltativo, solo informativo)." placeholder="IP" value={manual.ip} onChange={(e) => setManual({ ...manual, ip: e.target.value })} />
              <input type="number" step={0.1} className="input" placeholder="X (m)" data-tip="Coordinata X in metri: distanza dal bordo sinistro della planimetria." value={manual.x} onChange={(e) => setManual({ ...manual, x: +e.target.value })} />
              <input type="number" step={0.1} className="input" placeholder="Y (m)" data-tip="Coordinata Y in metri: distanza dal bordo superiore della planimetria." value={manual.y} onChange={(e) => setManual({ ...manual, y: +e.target.value })} />
              <input type="number" step={0.1} className="input" placeholder="Z (m)" data-tip="Altezza dal pavimento in metri (consigliata 0,8–1,5 m, simile per tutti i nodi)." value={manual.z} onChange={(e) => setManual({ ...manual, z: +e.target.value })} />
              <button className="btn btn-primary col-span-3 justify-center" data-tip="Crea il nodo con i dati inseriti." onClick={registerManual}><Plus size={13} />Registra nodo</button>
            </div>
          </details>
        </Panel>

        <Panel title="Test qualità segnale" bodyClass="p-3">
          {!test ? <Empty>Premere l’icona <Gauge size={12} className="mx-1 inline" /> su un nodo per analizzare i suoi link</Empty> : (
            <div className="space-y-2 text-[12px]">
              <div className="flex items-center justify-between"><span className="font-mono font-semibold">{test.node}</span>
                <span className={`rounded px-2 py-0.5 text-[11px] font-bold uppercase ${test.verdict === 'ottimo' ? 'bg-signal-500/15 text-signal-400' : test.verdict === 'sufficiente' ? 'bg-amber-400/15 text-amber-400' : 'bg-rose-400/15 text-rose-400'}`}>{test.verdict}</span></div>
              <p className="text-ink-300">{test.advice}</p>
              <div className="max-h-56 overflow-y-auto">
                <table className="data"><thead><tr><th>Link</th><th>pkt/s</th><th>perdita</th><th>RSSI</th><th>SNR</th></tr></thead>
                  <tbody>{test.links.map((l) => <tr key={l.link}><td className="font-mono text-[10.5px]">{l.link}</td><td className="font-mono">{l.pkt_rate}</td><td className="font-mono">{l.loss_pct}%</td><td className="font-mono">{l.rssi_mean ?? '—'}±{l.rssi_std}</td><td className="font-mono">{l.snr_db ?? '—'}</td></tr>)}</tbody>
                </table>
              </div>
            </div>
          )}
        </Panel>

        <Panel title="Calibrazione e sincronizzazione" bodyClass="p-3 space-y-3">
          <Notice kind="warn">La calibrazione acquisisce la firma del canale radio con l’ambiente <b>vuoto e immobile</b>: è la baseline rispetto a cui si misurano le variazioni. Ripeterla dopo aver spostato nodi o mobili.</Notice>
          <div className="flex items-center gap-2 text-[12px]">
            Durata <input type="number" min={3} max={120} data-tip="Secondi di acquisizione della baseline (3–120). Più lunga = riferimento più stabile; 15–30 s sono in genere sufficienti." className="input w-16" value={calDur} onChange={(e) => setCalDur(+e.target.value)} /> s
            <button className="btn btn-primary ml-auto" data-tip="Registra la firma radio dell’ambiente vuoto. Uscire dalla stanza e non muovere nulla per tutta la durata." onClick={calibrate} disabled={busy === 'cal' || !!snapshot?.calibration?.active}><Crosshair size={14} />Avvia calibrazione</button>
          </div>
          <div className="text-[12px] text-ink-300">Link calibrati: <b className="font-mono">{snapshot?.calibration?.calibrated_links ?? 0}/{snapshot?.calibration?.total_links ?? 0}</b></div>
          {sync && (
            <div>
              <div className="label mb-1">Offset di clock prima della sincronizzazione</div>
              <div className="grid grid-cols-3 gap-1 font-mono text-[11px]">
                {Object.entries(sync).map(([k, v]) => <span key={k} className="text-ink-300">{k}: <b className={Math.abs(v) > 2 ? 'text-amber-400' : 'text-signal-400'}>{v} ms</b></span>)}
              </div>
            </div>
          )}
          {isLive && <FloorplanEditor onSaved={refreshFloorplan} />}
        </Panel>
      </div>
    </div>
  )
}

function FloorplanEditor({ onSaved }: { onSaved: () => void }) {
  const { floorplan } = useLive()
  const [text, setText] = useState('')
  const [dirty, setDirty] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  // follow the active plan (mode switch, edits from elsewhere) unless the user is editing the text
  useEffect(() => { if (floorplan && !dirty) setText(JSON.stringify(floorplan, null, 1)) }, [floorplan, dirty])
  const save = async () => {
    try { await api.put('/floorplan', JSON.parse(text)); setErr(null); setDirty(false); onSaved() } catch (e) { setErr((e as Error).message) }
  }
  return (
    <details className="text-[12px]">
      <summary className="cursor-pointer text-ink-300" data-tip="Dimensioni dell’ambiente, stanze e porte in formato JSON. Le pareti vengono ricavate dai bordi delle stanze lasciando i varchi delle porte.">Planimetria ambiente live (JSON)</summary>
      <textarea data-tip="width/height = dimensioni in metri; rooms = stanze {id, name, x, y, w, h}; doors = porte [x, y, larghezza] sul bordo tra due stanze." className="input mt-2 h-40 w-full font-mono text-[11px]" value={text} onChange={(e) => { setText(e.target.value); setDirty(true) }} />
      {err && <div className="text-rose-400">{err}</div>}
      <button className="btn mt-1" data-tip="Applica la planimetria: mappe, zone e tracking si aggiornano subito." onClick={save}><Save size={13} />Salva planimetria</button>
    </details>
  )
}
