import { useEffect, useRef, useState } from 'react'
import type { FloorPlan, GroundTruth, Heat, LinkInfo, NodeInfo, Track } from '../lib/types'
import { headingLabel, trackColor } from '../lib/format'

export interface MapLayers {
  rooms: boolean
  coverage: boolean
  links: boolean
  fresnel: boolean
  heat: 'live' | 'acc' | 'none'
  trails: boolean
  uncertainty: boolean
  groundTruth: boolean
}

export const DEFAULT_LAYERS: MapLayers = {
  rooms: true, coverage: true, links: true, fresnel: true, heat: 'live', trails: true, uncertainty: true, groundTruth: false,
}

interface Props {
  floorplan: FloorPlan | null
  nodes: NodeInfo[]
  links: LinkInfo[]
  tracks: Track[]
  heat?: Heat | null
  heatAcc?: Heat | null
  zones?: Record<string, number>
  groundTruth?: GroundTruth[]
  localization?: boolean
  layers: MapLayers
  selectedTrack?: string | null
  onSelectTrack?: (id: string | null) => void
  onSelectLink?: (id: string) => void
  selectedLink?: string | null
  editNodes?: boolean
  onMoveNode?: (id: string, x: number, y: number) => void
  className?: string
}

// transparent -> deep blue -> electric blue -> green -> amber
const STOPS: [number, [number, number, number, number]][] = [
  [0.0, [10, 20, 40, 0]],
  [0.15, [26, 90, 200, 70]],
  [0.4, [47, 155, 255, 140]],
  [0.65, [34, 211, 154, 180]],
  [0.85, [245, 181, 68, 210]],
  [1.0, [255, 107, 129, 230]],
]
const LUT = (() => {
  const lut = new Uint8ClampedArray(256 * 4)
  for (let i = 0; i < 256; i++) {
    const v = i / 255
    let k = 0
    while (k < STOPS.length - 2 && v > STOPS[k + 1][0]) k++
    const [a, ca] = STOPS[k]
    const [b, cb] = STOPS[k + 1]
    const f = Math.min(1, Math.max(0, (v - a) / (b - a)))
    for (let c = 0; c < 4; c++) lut[i * 4 + c] = ca[c] + (cb[c] - ca[c]) * f
  }
  return lut
})()

const esc = (s: string) => s.replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]!)

interface Anim { x: number; y: number; ex: number; ey: number; ea: number; eb: number; eang: number }

export default function FloorMap(props: Props) {
  const wrapRef = useRef<HTMLDivElement>(null)
  const canvasRef = useRef<HTMLCanvasElement>(null)
  const dataRef = useRef(props)
  const animRef = useRef<Map<string, Anim>>(new Map())
  const heatCanvas = useRef<HTMLCanvasElement | null>(null)
  const heatKey = useRef<string>('')
  const viewRef = useRef({ scale: 40, ox: 20, oy: 20, w: 800, h: 500 })
  const dragRef = useRef<{ id: string } | null>(null)
  const [hover, setHover] = useState<{ x: number; y: number; html: string } | null>(null)
  dataRef.current = props

  // resize
  useEffect(() => {
    const el = wrapRef.current
    if (!el) return
    const ro = new ResizeObserver(() => {
      const c = canvasRef.current
      if (!c) return
      const dpr = window.devicePixelRatio || 1
      const w = el.clientWidth
      const h = el.clientHeight
      c.width = w * dpr
      c.height = h * dpr
      c.style.width = `${w}px`
      c.style.height = `${h}px`
      viewRef.current.w = w
      viewRef.current.h = h
    })
    ro.observe(el)
    return () => ro.disconnect()
  }, [])

  // draw loop
  useEffect(() => {
    let raf = 0
    let last = performance.now()
    const draw = (now: number) => {
      raf = requestAnimationFrame(draw)
      const dt = Math.min(0.1, (now - last) / 1000)
      last = now
      const c = canvasRef.current
      if (!c) return
      const ctx = c.getContext('2d')
      if (!ctx) return
      const d = dataRef.current
      const fp = d.floorplan
      const v = viewRef.current
      const dpr = window.devicePixelRatio || 1
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
      ctx.clearRect(0, 0, v.w, v.h)
      if (!fp) return
      const pad = 28
      v.scale = Math.min((v.w - 2 * pad) / fp.width, (v.h - 2 * pad) / fp.height)
      v.ox = (v.w - fp.width * v.scale) / 2
      v.oy = (v.h - fp.height * v.scale) / 2
      const S = v.scale
      const X = (x: number) => v.ox + x * S
      const Y = (y: number) => v.oy + y * S
      const L = d.layers
      const t = now / 1000

      // floor
      ctx.fillStyle = '#12151a'
      ctx.fillRect(X(0), Y(0), fp.width * S, fp.height * S)
      // metric grid
      ctx.strokeStyle = 'rgba(47,155,255,0.06)'
      ctx.lineWidth = 1
      ctx.beginPath()
      for (let gx = 0; gx <= fp.width; gx += 1) { ctx.moveTo(X(gx) + 0.5, Y(0)); ctx.lineTo(X(gx) + 0.5, Y(fp.height)) }
      for (let gy = 0; gy <= fp.height; gy += 1) { ctx.moveTo(X(0), Y(gy) + 0.5); ctx.lineTo(X(fp.width), Y(gy) + 0.5) }
      ctx.stroke()

      // zone activity tint
      if (L.rooms && d.zones) {
        for (const r of fp.rooms) {
          const a = d.zones[r.id] ?? 0
          if (a > 0.02) {
            ctx.fillStyle = `rgba(34,211,154,${Math.min(0.16, a * 0.25)})`
            ctx.fillRect(X(r.x), Y(r.y), r.w * S, r.h * S)
          }
        }
      }

      // coverage
      const nodeMap = new Map(d.nodes.map((n) => [n.id, n]))
      if (L.coverage) {
        for (const n of d.nodes) {
          if (!n.registered || n.status === 'offline') continue
          const R = (n.kind === 'router' || n.kind === 'ap' ? 9 : 6.5) * S
          const g = ctx.createRadialGradient(X(n.x), Y(n.y), 0, X(n.x), Y(n.y), R)
          g.addColorStop(0, 'rgba(47,155,255,0.10)')
          g.addColorStop(1, 'rgba(47,155,255,0)')
          ctx.fillStyle = g
          ctx.beginPath()
          ctx.arc(X(n.x), Y(n.y), R, 0, Math.PI * 2)
          ctx.fill()
        }
      }

      // heatmap
      const hm = L.heat === 'live' ? d.heat : L.heat === 'acc' ? d.heatAcc : null
      if (hm && hm.data?.length === hm.nx * hm.ny) {
        const key = `${L.heat}:${hm.nx}:${hm.data.length}:${hm.data[0]}:${hm.data[Math.floor(hm.data.length / 2)]}:${hm.max ?? ''}:${hm.data.reduce((a, b) => a + b, 0)}`
        if (key !== heatKey.current) {
          heatKey.current = key
          const hc = heatCanvas.current ?? document.createElement('canvas')
          heatCanvas.current = hc
          hc.width = hm.nx
          hc.height = hm.ny
          const hctx = hc.getContext('2d')!
          const img = hctx.createImageData(hm.nx, hm.ny)
          for (let i = 0; i < hm.data.length; i++) {
            const k = hm.data[i] * 4
            img.data[i * 4] = LUT[k]
            img.data[i * 4 + 1] = LUT[k + 1]
            img.data[i * 4 + 2] = LUT[k + 2]
            img.data[i * 4 + 3] = LUT[k + 3]
          }
          hctx.putImageData(img, 0, 0)
        }
        if (heatCanvas.current) {
          ctx.save()
          ctx.imageSmoothingEnabled = true
          ctx.imageSmoothingQuality = 'high'
          ctx.globalCompositeOperation = 'lighter'
          ctx.drawImage(heatCanvas.current, X(0), Y(0), hm.nx * hm.res * S, hm.ny * hm.res * S)
          ctx.restore()
        }
      }

      // rooms outline + labels
      if (L.rooms) {
        if (fp.walls?.length) {
          // walls with door openings
          ctx.strokeStyle = '#59626f'
          ctx.lineWidth = 3.5
          ctx.lineCap = 'butt'
          for (const w of fp.walls) { ctx.beginPath(); ctx.moveTo(X(w[0]), Y(w[1])); ctx.lineTo(X(w[2]), Y(w[3])); ctx.stroke() }
        } else {
          ctx.strokeStyle = '#3a414c'
          ctx.lineWidth = 2
          for (const r of fp.rooms) ctx.strokeRect(X(r.x), Y(r.y), r.w * S, r.h * S)
        }
        ctx.font = '600 10px Inter, Segoe UI, sans-serif'
        ctx.fillStyle = '#6b7480'
        for (const r of fp.rooms) ctx.fillText(r.name.toUpperCase(), X(r.x) + 8, Y(r.y) + 16)
      }
      ctx.strokeStyle = '#4a525e'
      ctx.lineWidth = 2.5
      ctx.strokeRect(X(0), Y(0), fp.width * S, fp.height * S)

      // links
      if (L.links) {
        for (const l of d.links) {
          const a = nodeMap.get(l.tx)
          const b = nodeMap.get(l.rx)
          if (!a || !b) continue
          const zc = Math.max(0, Math.min(1, (l.z - 2) / 10))
          const sel = d.selectedLink === l.link_id
          if (L.fresnel && l.active && !l.stale) {
            // sensitivity region: ellipse with foci at TX/RX and excess path 0.35 m
            const d0 = Math.hypot(a.x - b.x, a.y - b.y)
            const ea = (d0 + 0.35) / 2
            const eb = Math.sqrt(Math.max(0.01, ea * ea - (d0 / 2) ** 2))
            ctx.save()
            ctx.translate(X((a.x + b.x) / 2), Y((a.y + b.y) / 2))
            ctx.rotate(Math.atan2(b.y - a.y, b.x - a.x))
            ctx.beginPath()
            ctx.ellipse(0, 0, ea * S, eb * S, 0, 0, Math.PI * 2)
            ctx.fillStyle = `rgba(34,211,154,${0.025 + 0.05 * zc})`
            ctx.fill()
            ctx.restore()
          }
          ctx.beginPath()
          ctx.moveTo(X(a.x), Y(a.y))
          ctx.lineTo(X(b.x), Y(b.y))
          if (l.stale) {
            ctx.setLineDash([4, 4])
            ctx.strokeStyle = 'rgba(255,107,129,0.45)'
            ctx.lineWidth = 1
          } else if (l.active) {
            ctx.setLineDash([])
            ctx.strokeStyle = `rgba(52,224,168,${0.45 + 0.5 * zc})`
            ctx.lineWidth = 1.2 + 2.2 * zc
          } else {
            ctx.setLineDash([])
            ctx.strokeStyle = sel ? 'rgba(124,196,255,0.7)' : 'rgba(74,174,255,0.14)'
            ctx.lineWidth = sel ? 1.6 : 1
          }
          if (sel) { ctx.shadowColor = '#4aaeff'; ctx.shadowBlur = 8 }
          ctx.stroke()
          ctx.shadowBlur = 0
          ctx.setLineDash([])
          // traveling packet dot
          if (!l.stale && (l.active || sel)) {
            const f = (t * 0.6 + (l.link_id.length % 7) / 7) % 1
            ctx.fillStyle = l.active ? '#6ef0c2' : '#7cc4ff'
            ctx.beginPath()
            ctx.arc(X(a.x + (b.x - a.x) * f), Y(a.y + (b.y - a.y) * f), 2, 0, Math.PI * 2)
            ctx.fill()
          }
        }
      }

      // animate tracks toward their latest estimate
      const anims = animRef.current
      const ids = new Set(d.tracks.map((tr) => tr.id))
      for (const k of [...anims.keys()]) if (!ids.has(k)) anims.delete(k)
      const k = 1 - Math.exp(-dt * 8)
      for (const tr of d.tracks) {
        const an = anims.get(tr.id)
        if (!an) anims.set(tr.id, { x: tr.x, y: tr.y, ex: tr.ellipse[0], ey: tr.ellipse[1], ea: tr.ellipse[0], eb: tr.ellipse[1], eang: tr.ellipse[2] })
        else {
          an.x += (tr.x - an.x) * k
          an.y += (tr.y - an.y) * k
          an.ea += (tr.ellipse[0] - an.ea) * k
          an.eb += (tr.ellipse[1] - an.eb) * k
          an.eang = tr.ellipse[2]
        }
      }

      // trails
      if (L.trails) {
        for (const tr of d.tracks) {
          const h = tr.history
          if (h.length < 2) continue
          const col = trackColor(tr.id)
          for (let i = 1; i < h.length; i++) {
            ctx.strokeStyle = col
            ctx.globalAlpha = 0.08 + 0.6 * (i / h.length)
            ctx.lineWidth = 2
            ctx.beginPath()
            ctx.moveTo(X(h[i - 1][0]), Y(h[i - 1][1]))
            ctx.lineTo(X(h[i][0]), Y(h[i][1]))
            ctx.stroke()
          }
          ctx.globalAlpha = 1
        }
      }

      // ground truth (demo validation only)
      if (L.groundTruth && d.groundTruth) {
        for (const g of d.groundTruth) {
          const gx = X(g.x), gy = Y(g.y)
          ctx.strokeStyle = 'rgba(255,255,255,0.75)'
          ctx.lineWidth = 1.2
          ctx.beginPath()
          ctx.moveTo(gx, gy - 6); ctx.lineTo(gx + 6, gy); ctx.lineTo(gx, gy + 6); ctx.lineTo(gx - 6, gy); ctx.closePath()
          ctx.stroke()
          ctx.font = '9px JetBrains Mono, Consolas, monospace'
          ctx.fillStyle = 'rgba(255,255,255,0.6)'
          ctx.fillText(`GT ${g.category === 'oggetto' ? 'obj' : ''}`, gx + 8, gy + 3)
        }
      }

      // tracks
      for (const tr of d.tracks) {
        const an = anims.get(tr.id)!
        const col = trackColor(tr.id)
        const px = X(an.x), py = Y(an.y)
        const held = tr.state === 'mantenuta'
        if (L.uncertainty) {
          ctx.save()
          ctx.translate(px, py)
          ctx.rotate((an.eang * Math.PI) / 180)
          ctx.beginPath()
          ctx.ellipse(0, 0, Math.max(4, 2 * an.ea * S), Math.max(4, 2 * an.eb * S), 0, 0, Math.PI * 2)
          ctx.fillStyle = col + (held ? '0d' : '1c')
          ctx.fill()
          ctx.setLineDash(held ? [3, 4] : [])
          ctx.strokeStyle = col + '88'
          ctx.lineWidth = 1
          ctx.stroke()
          ctx.restore()
        }
        // pulse
        const pulse = (t * 1.2 + (tr.id.charCodeAt(tr.id.length - 1) % 10) / 10) % 1
        if (!held) {
          ctx.beginPath()
          ctx.arc(px, py, 7 + pulse * 16, 0, Math.PI * 2)
          ctx.strokeStyle = col
          ctx.globalAlpha = 0.55 * (1 - pulse)
          ctx.lineWidth = 1.5
          ctx.stroke()
          ctx.globalAlpha = 1
        }
        // velocity arrow
        if (tr.speed > 0.15) {
          const len = Math.min(1.6, tr.speed) * S * 0.9
          const ang = Math.atan2(tr.vy, tr.vx)
          const ax = px + Math.cos(ang) * len, ay = py + Math.sin(ang) * len
          ctx.strokeStyle = col
          ctx.lineWidth = 2
          ctx.beginPath(); ctx.moveTo(px, py); ctx.lineTo(ax, ay); ctx.stroke()
          ctx.beginPath()
          ctx.moveTo(ax, ay)
          ctx.lineTo(ax - Math.cos(ang - 0.45) * 7, ay - Math.sin(ang - 0.45) * 7)
          ctx.lineTo(ax - Math.cos(ang + 0.45) * 7, ay - Math.sin(ang + 0.45) * 7)
          ctx.closePath(); ctx.fillStyle = col; ctx.fill()
        }
        ctx.beginPath()
        ctx.arc(px, py, d.selectedTrack === tr.id ? 8 : 6, 0, Math.PI * 2)
        ctx.fillStyle = held ? '#12151a' : col
        ctx.fill()
        ctx.lineWidth = 2
        ctx.strokeStyle = held ? col : '#0d0f12'
        ctx.stroke()
        if (d.selectedTrack === tr.id) {
          ctx.beginPath(); ctx.arc(px, py, 12, 0, Math.PI * 2); ctx.strokeStyle = '#fff'; ctx.lineWidth = 1; ctx.stroke()
        }
        ctx.font = '600 10.5px JetBrains Mono, Consolas, monospace'
        const label = `${tr.id}  ${(tr.confidence * 100).toFixed(0)}%`
        const tw = ctx.measureText(label).width
        ctx.fillStyle = 'rgba(13,15,18,0.82)'
        ctx.fillRect(px + 10, py - 20, tw + 8, 15)
        ctx.fillStyle = col
        ctx.fillText(label, px + 14, py - 9)
      }

      // nodes
      for (const n of d.nodes) {
        if (!n.registered) continue
        const nx = X(n.x), ny = Y(n.y)
        const col = n.status === 'online' ? (n.role === 'tx' ? '#4aaeff' : '#22d39a') : n.status === 'offline' ? '#ff6b81' : '#f5b544'
        ctx.save()
        ctx.shadowColor = col
        ctx.shadowBlur = n.status === 'online' ? 10 : 0
        ctx.fillStyle = '#0d0f12'
        ctx.strokeStyle = col
        ctx.lineWidth = 2
        if (n.kind === 'router' || n.kind === 'ap') {
          ctx.beginPath(); ctx.rect(nx - 7, ny - 7, 14, 14); ctx.fill(); ctx.stroke()
          ctx.beginPath(); ctx.arc(nx, ny - 1, 4, Math.PI * 1.15, Math.PI * 1.85); ctx.stroke()
        } else if (n.kind === 'host') {
          ctx.beginPath(); ctx.rect(nx - 9, ny - 6, 18, 12); ctx.fill(); ctx.stroke()
        } else {
          ctx.beginPath(); ctx.moveTo(nx, ny - 8); ctx.lineTo(nx + 8, ny); ctx.lineTo(nx, ny + 8); ctx.lineTo(nx - 8, ny); ctx.closePath(); ctx.fill(); ctx.stroke()
          ctx.fillStyle = col; ctx.beginPath(); ctx.arc(nx, ny, 2.2, 0, Math.PI * 2); ctx.fill()
        }
        ctx.restore()
        ctx.font = '600 9.5px JetBrains Mono, Consolas, monospace'
        ctx.fillStyle = '#c3c9d2'
        const lx = Math.min(v.w - 60, Math.max(4, nx + 10))
        ctx.fillText(n.id, lx, ny + (n.y > fp.height - 1 ? -10 : 18))
      }

      if (d.localization === false) {
        const msg = 'Localizzazione non disponibile con l’hardware attuale — rilevamento presenza/movimento per link'
        ctx.font = '500 12px Inter, Segoe UI, sans-serif'
        const w = ctx.measureText(msg).width + 24
        ctx.fillStyle = 'rgba(13,15,18,0.85)'
        const by = Math.min(v.h - 34, v.oy + fp.height * v.scale + 8)   // below the plan: never covers nodes
        ctx.fillRect(v.w / 2 - w / 2, by, w, 26)
        ctx.strokeStyle = '#f5b544'
        ctx.strokeRect(v.w / 2 - w / 2 + 0.5, by + 0.5, w - 1, 25)
        ctx.fillStyle = '#f5b544'
        ctx.fillText(msg, v.w / 2 - w / 2 + 12, by + 17)
      }
      // scale bar
      ctx.fillStyle = '#6b7480'
      ctx.fillRect(X(0), Y(fp.height) + 10, S, 2)
      ctx.font = '9.5px JetBrains Mono, Consolas, monospace'
      ctx.fillText('1 m', X(0) + S + 6, Y(fp.height) + 14)
    }
    raf = requestAnimationFrame(draw)
    return () => cancelAnimationFrame(raf)
  }, [])

  const toPlan = (e: React.MouseEvent) => {
    const r = canvasRef.current!.getBoundingClientRect()
    const v = viewRef.current
    return { mx: e.clientX - r.left, my: e.clientY - r.top, x: (e.clientX - r.left - v.ox) / v.scale, y: (e.clientY - r.top - v.oy) / v.scale }
  }

  const pick = (x: number, y: number) => {
    const d = dataRef.current
    const S = viewRef.current.scale
    const tol = 14 / S
    const tr = d.tracks.find((t) => Math.hypot(t.x - x, t.y - y) < Math.max(tol, 0.5))
    if (tr) return { kind: 'track' as const, tr }
    const n = d.nodes.find((nn) => nn.registered && Math.hypot(nn.x - x, nn.y - y) < tol)
    if (n) return { kind: 'node' as const, n }
    // nearest link within tolerance
    const nodeMap = new Map(d.nodes.map((nn) => [nn.id, nn]))
    let best: { l: LinkInfo; dist: number } | null = null
    for (const l of d.links) {
      const a = nodeMap.get(l.tx), b = nodeMap.get(l.rx)
      if (!a || !b) continue
      const dx = b.x - a.x, dy = b.y - a.y
      const u = Math.max(0, Math.min(1, ((x - a.x) * dx + (y - a.y) * dy) / (dx * dx + dy * dy)))
      const dist = Math.hypot(a.x + u * dx - x, a.y + u * dy - y)
      if (dist < tol * 0.6 && (!best || dist < best.dist)) best = { l, dist }
    }
    if (best) return { kind: 'link' as const, l: best.l }
    return null
  }

  const onMove = (e: React.MouseEvent) => {
    const p = toPlan(e)
    const d = dataRef.current
    if (dragRef.current && d.onMoveNode && d.floorplan) {
      const x = Math.max(0, Math.min(d.floorplan.width, p.x)), y = Math.max(0, Math.min(d.floorplan.height, p.y))
      d.onMoveNode(dragRef.current.id, Math.round(x * 10) / 10, Math.round(y * 10) / 10)
      return
    }
    const h = pick(p.x, p.y)
    if (!h) { setHover(null); return }
    let html = ''
    if (h.kind === 'track') {
      const t = h.tr
      html = `<b style="color:${trackColor(t.id)}">${esc(t.id)}</b> · ${esc(t.zone_name)}<br/>pos. stimata (${t.x.toFixed(1)}, ${t.y.toFixed(1)}) m ± ${(t.ellipse[0]).toFixed(1)} m<br/>velocità rel. ${t.speed.toFixed(2)} m/s · dir. ${headingLabel(t.heading)}<br/>${esc(t.activity)} · conf. ${(t.confidence * 100).toFixed(0)}% · ${t.support} link`
    } else if (h.kind === 'node') {
      const n = h.n
      html = `<b>${esc(n.id)}</b> · ${esc(n.name)}<br/>${esc(n.kind.toUpperCase())} · ruolo ${n.role.toUpperCase()} · ${n.status}<br/>(${n.x.toFixed(1)}, ${n.y.toFixed(1)}, ${n.z.toFixed(1)}) m · ${n.sample_rate_hz.toFixed(0)} Hz${n.rssi != null ? ` · ${n.rssi.toFixed(0)} dBm` : ''}`
    } else {
      const l = h.l
      html = `<b>${esc(l.link_id)}</b><br/>z-score ${l.z.toFixed(1)} · ${l.active ? 'ATTIVO' : 'quiete'}<br/>RSSI ${l.rssi_mean?.toFixed(1) ?? '—'} dBm · ${l.pkt_rate.toFixed(l.pkt_rate < 10 ? 1 : 0)} pkt/s${l.snr_db != null ? ` · SNR ${l.snr_db.toFixed(0)} dB` : ''}`
    }
    setHover({ x: p.mx, y: p.my, html })
  }

  const onDown = (e: React.MouseEvent) => {
    const p = toPlan(e)
    const h = pick(p.x, p.y)
    const d = dataRef.current
    if (d.editNodes && h?.kind === 'node') { dragRef.current = { id: h.n.id }; return }
    if (h?.kind === 'track') d.onSelectTrack?.(h.tr.id === d.selectedTrack ? null : h.tr.id)
    else if (h?.kind === 'link') d.onSelectLink?.(h.l.link_id)
    else d.onSelectTrack?.(null)
  }

  return (
    <div ref={wrapRef} className={`relative grid-bg ${props.className ?? ''}`}>
      <canvas ref={canvasRef} className={props.editNodes ? 'cursor-move' : 'cursor-crosshair'} onMouseMove={onMove}
        onMouseDown={onDown} onMouseUp={() => (dragRef.current = null)} onMouseLeave={() => { setHover(null); dragRef.current = null }} />
      {hover && (
        <div className="pointer-events-none absolute z-10 rounded-md border border-ink-600 bg-ink-900/95 px-2.5 py-1.5 text-[11.5px] leading-snug text-ink-200 shadow-xl"
          style={{ left: Math.min(hover.x + 14, (viewRef.current.w || 600) - 240), top: hover.y + 12, maxWidth: 260 }}
          dangerouslySetInnerHTML={{ __html: hover.html }} />
      )}
    </div>
  )
}
