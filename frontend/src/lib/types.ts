export type Mode = 'demo' | 'live' | 'analysis'
export type Config = 'A' | 'B'

export interface Room { id: string; name: string; x: number; y: number; w: number; h: number }
export interface FloorPlan { name: string; width: number; height: number; rooms: Room[]; walls?: number[][]; doors?: number[][] }

export interface NodeInfo {
  id: string; name: string; kind: string; role: 'tx' | 'rx' | 'txrx'
  x: number; y: number; z: number; ip: string; mac: string
  status: 'online' | 'degraded' | 'offline' | 'pending'
  rssi: number | null; sample_rate_hz: number; csi_capable: boolean; csi_active: boolean
  last_seen: number | null; firmware: string; clock_offset_ms: number | null
  registered: boolean; source: string; notes: string
}

export interface LinkInfo {
  link_id: string; tx: string; rx: string; has_csi: boolean
  stat: number; z: number; p: number; active: boolean; pkt_rate: number
  rssi_mean: number | null; rssi_std: number; doppler_hz: number; speed_rel: number
  snr_db: number | null; pc_ratio: number; calibrated: boolean; last_t: number; stale: boolean
}

export interface Track {
  id: string; x: number; y: number; vx: number; vy: number; speed: number; heading: number | null
  dwell_s: number; state: 'attiva' | 'mantenuta'; confidence: number; ellipse: [number, number, number]
  zone: string | null; zone_name: string; activity: string; category: string; category_p: number | null
  support: number; doppler_speed: number; history: [number, number][]
}

export interface WmiEvent {
  id?: number | null; ts: number; type: string; severity: 'info' | 'warning' | 'alert'
  zone: string | null; track_id: string | null; confidence: number | null; message: string; source: string
}

export interface Heat { nx: number; ny: number; res: number; max?: number; data: number[] }

export interface Kpi {
  active_nodes: number; total_nodes: number; active_aps: number; active_links: number; total_links: number
  entity_count: number | null; entity_range: [number, number | null]; events_per_min: number
  motion_intensity: number; motion_active: boolean; quality: number; quality_parts: Record<string, number>
  last_event: WmiEvent | null
}

export interface Capabilities { csi: boolean; rssi: boolean; localization: boolean; limitations: string[]; udp_port?: number | null; stats?: Record<string, number> }

export interface ChartData {
  link_id?: string; t?: number[]; rssi?: number[]; amp_mean_db?: number[]; amp_var?: number[]
  phase_sc?: number[]; phase_sc2?: number[]; spectrum_db?: number[]; phase_profile?: number[]
}

export interface GroundTruth { id: string; category: string; x: number; y: number; vx: number; vy: number; activity: string }

export interface Snapshot {
  type: 'snapshot'; ts: number; source: Mode; mode?: Mode; config: Config
  status: { state: string; message: string }
  capabilities?: Capabilities; kpi: Kpi | null
  nodes: NodeInfo[]; links: LinkInfo[]; tracks: Track[]
  detections: { x: number; y: number; sigma: number; support: number; confidence: number }[]
  heatmap?: Heat | null; heat_acc?: Heat | null; zones?: Record<string, number>
  localization?: boolean
  calibration?: { active: boolean; progress: number; calibrated_links: number; total_links: number }
  selected_link?: string | null; chart?: ChartData; events_new: WmiEvent[]; error?: string | null
  ground_truth?: GroundTruth[]; loc_error_m?: number | null; loop_ms?: number; floorplan_rev?: number
}

export interface SeriesPoint { t: number; entities: number; intensity: number; quality: number; activeLinks: number; epm: number }
