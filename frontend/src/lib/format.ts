export const fmtTime = (ts: number) => new Date(ts * 1000).toLocaleTimeString('it-IT', { hour12: false })
export const fmtDateTime = (ts: number) =>
  new Date(ts * 1000).toLocaleString('it-IT', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false })
export const fmtShort = (ts: number) => new Date(ts * 1000).toLocaleTimeString('it-IT', { hour: '2-digit', minute: '2-digit', hour12: false })

export function fmtDur(s: number): string {
  if (s < 60) return `${s.toFixed(0)} s`
  if (s < 3600) return `${Math.floor(s / 60)}m ${Math.floor(s % 60)}s`
  return `${Math.floor(s / 3600)}h ${Math.floor((s % 3600) / 60)}m`
}

export function ago(ts: number | null | undefined): string {
  if (!ts) return '—'
  const d = Date.now() / 1000 - ts
  if (d < 2) return 'ora'
  if (d < 60) return `${d.toFixed(0)} s fa`
  if (d < 3600) return `${Math.floor(d / 60)} min fa`
  return `${Math.floor(d / 3600)} h fa`
}

export const headingLabel = (deg: number | null) => {
  if (deg === null) return '—'
  // floor-plan y grows downward on screen: 90° in plan coordinates points "south" on the map
  const dirs = ['E', 'SE', 'S', 'SO', 'O', 'NO', 'N', 'NE']
  return dirs[Math.round(deg / 45) % 8]
}

export const EVENT_LABEL: Record<string, string> = {
  track_new: 'Nuova traccia',
  track_lost: 'Traccia terminata',
  zone_enter: 'Cambio zona',
  zone_exit: 'Uscita zona',
  motion_start: 'Inizio attività',
  motion_end: 'Fine attività',
  anomaly: 'Anomalia',
  transient: 'Transitorio',
  node: 'Nodo',
  system: 'Sistema',
  calibration: 'Calibrazione',
}

export const EVENT_COLOR: Record<string, string> = {
  track_new: '#22d39a',
  track_lost: '#6b7480',
  zone_enter: '#4aaeff',
  motion_start: '#34e0a8',
  motion_end: '#949ca8',
  anomaly: '#f5b544',
  transient: '#c79bff',
  node: '#ff6b81',
  system: '#7cc4ff',
  calibration: '#7cc4ff',
}

export const TRACK_COLORS = ['#22d39a', '#4aaeff', '#f5b544', '#ff6b81', '#c79bff', '#6ef0c2', '#ff9f5a']
export function trackColor(id: string): string {
  const n = parseInt(id.replace(/\D/g, ''), 10) || 0
  return TRACK_COLORS[n % TRACK_COLORS.length]
}
