import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from 'react'
import { api } from './api'
import type { FloorPlan, SeriesPoint, Snapshot, WmiEvent } from './types'

interface LiveState {
  connected: boolean
  snapshot: Snapshot | null
  series: SeriesPoint[]
  events: WmiEvent[]
  floorplan: FloorPlan | null
  linkHistory: Record<string, number[]>
  error: string | null
  selectLink: (id: string) => void
  refreshFloorplan: () => void
}

const Ctx = createContext<LiveState | null>(null)
const MAX_SERIES = 600 // 2 min @ 5 Hz
const MAX_EVENTS = 250

export function LiveProvider({ children }: { children: ReactNode }) {
  const [connected, setConnected] = useState(false)
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null)
  const [series, setSeries] = useState<SeriesPoint[]>([])
  const [events, setEvents] = useState<WmiEvent[]>([])
  const [floorplan, setFloorplan] = useState<FloorPlan | null>(null)
  const [linkHistory, setLinkHistory] = useState<Record<string, number[]>>({})
  const [error, setError] = useState<string | null>(null)
  const wsRef = useRef<WebSocket | null>(null)
  const sourceRef = useRef<string | null>(null)
  const fpRevRef = useRef<number | undefined>(undefined)

  const refreshFloorplan = useCallback(() => {
    api.get<FloorPlan>('/floorplan').then(setFloorplan).catch(() => {})
  }, [])

  const resetFor = useCallback((source: string) => {
    sourceRef.current = source
    setSeries([])
    setLinkHistory({})
    refreshFloorplan()
    if (source === 'demo' || source === 'live') {
      api.get<WmiEvent[]>(`/events?source=${source}&limit=80&hours=6`).then(setEvents).catch(() => setEvents([]))
    } else {
      setEvents([])
    }
  }, [refreshFloorplan])

  useEffect(() => {
    let stop = false
    let retry = 0
    let timer: number | undefined
    const connect = () => {
      const proto = location.protocol === 'https:' ? 'wss' : 'ws'
      const ws = new WebSocket(`${proto}://${location.host}/ws/live`)
      wsRef.current = ws
      ws.onopen = () => { setConnected(true); setError(null); retry = 0 }
      ws.onclose = () => {
        setConnected(false)
        if (!stop) timer = window.setTimeout(connect, Math.min(8000, 500 * 2 ** retry++))
      }
      ws.onerror = () => setError('Connessione al backend non disponibile')
      ws.onmessage = (ev) => {
        const msg = JSON.parse(ev.data)
        if (msg.type === 'hello' || msg.type === 'mode') {
          resetFor(msg.mode)
          return
        }
        if (msg.type === 'error') { setError(msg.message); return }
        if (msg.type !== 'snapshot') return
        const s = msg as Snapshot
        if (sourceRef.current !== s.source) resetFor(s.source)
        else if (s.floorplan_rev !== undefined && fpRevRef.current !== undefined && s.floorplan_rev !== fpRevRef.current) refreshFloorplan()
        fpRevRef.current = s.floorplan_rev
        setSnapshot(s)
        if (s.kpi) {
          const k = s.kpi
          setSeries((prev) => {
            const next = prev.length >= MAX_SERIES ? prev.slice(prev.length - MAX_SERIES + 1) : prev.slice()
            next.push({ t: s.ts, entities: k.entity_count ?? (k.motion_active ? 1 : 0), intensity: k.motion_intensity, quality: k.quality, activeLinks: s.links.filter((l) => l.active).length, epm: k.events_per_min })
            return next
          })
          setLinkHistory((prev) => {
            const next: Record<string, number[]> = {}
            for (const l of s.links) {
              const h = prev[l.link_id] ?? []
              next[l.link_id] = h.length >= 150 ? [...h.slice(h.length - 149), l.z] : [...h, l.z]
            }
            return next
          })
        }
        if (s.events_new?.length) setEvents((prev) => [...s.events_new.slice().reverse(), ...prev].slice(0, MAX_EVENTS))
      }
    }
    connect()
    return () => { stop = true; window.clearTimeout(timer); wsRef.current?.close() }
  }, [resetFor, refreshFloorplan])

  const selectLink = useCallback((id: string) => {
    wsRef.current?.send(JSON.stringify({ action: 'select_link', link_id: id }))
  }, [])

  return (
    <Ctx.Provider value={{ connected, snapshot, series, events, floorplan, linkHistory, error, selectLink, refreshFloorplan }}>
      {children}
    </Ctx.Provider>
  )
}

export function useLive(): LiveState {
  const c = useContext(Ctx)
  if (!c) throw new Error('useLive fuori da LiveProvider')
  return c
}
