import { useEffect, useMemo, useRef, useState } from 'react'
import { Canvas, useFrame } from '@react-three/fiber'
import { Html, Line, OrbitControls } from '@react-three/drei'
import * as THREE from 'three'
import { useLive } from '../lib/live'
import type { FloorPlan, Heat, LinkInfo, NodeInfo, Track } from '../lib/types'
import { trackColor } from '../lib/format'
import { Panel, Toggle } from '../components/ui'
import AnalysisIdle from './AnalysisIdle'

const WALL_H = 2.6

function useHeatTexture(heat?: Heat | null) {
  const tex = useMemo(() => {
    const t = new THREE.DataTexture(new Uint8Array(4), 1, 1, THREE.RGBAFormat)
    t.magFilter = THREE.LinearFilter
    t.minFilter = THREE.LinearFilter
    return t
  }, [])
  useEffect(() => {
    if (!heat || heat.data.length !== heat.nx * heat.ny) return
    const buf = new Uint8Array(heat.nx * heat.ny * 4)
    for (let i = 0; i < heat.ny; i++) {
      for (let j = 0; j < heat.nx; j++) {
        const v = heat.data[i * heat.nx + j] / 255
        // flip rows: texture v=0 is bottom
        const o = ((heat.ny - 1 - i) * heat.nx + j) * 4
        buf[o] = 40 + 200 * Math.min(1, v * 1.4) * (v > 0.6 ? 1 : 0.3)
        buf[o + 1] = 120 + 110 * v
        buf[o + 2] = 255 * (1 - v * 0.6)
        buf[o + 3] = Math.min(255, v * 330)
      }
    }
    tex.image = { data: buf, width: heat.nx, height: heat.ny } as unknown as ImageData
    tex.needsUpdate = true
  }, [heat, tex])
  return tex
}

/** Text label rendered to a CanvasTexture sprite (no DOM roots: safe to mount/unmount at 5 Hz). */
function Label({ text, color = '#c3c9d2', position, size = 0.32 }: { text: string; color?: string; position: [number, number, number]; size?: number }) {
  const tex = useMemo(() => {
    const c = document.createElement('canvas')
    const ctx = c.getContext('2d')!
    const font = '600 40px Consolas, monospace'
    ctx.font = font
    const w = Math.ceil(ctx.measureText(text).width) + 24
    c.width = w
    c.height = 56
    ctx.font = font
    ctx.fillStyle = 'rgba(13,15,18,0.78)'
    ctx.fillRect(0, 0, w, 56)
    ctx.fillStyle = color
    ctx.textBaseline = 'middle'
    ctx.fillText(text, 12, 29)
    const t = new THREE.CanvasTexture(c)
    t.colorSpace = THREE.SRGBColorSpace
    return { t, aspect: w / 56 }
  }, [text, color])
  useEffect(() => () => tex.t.dispose(), [tex])
  return (
    <sprite position={position} scale={[size * tex.aspect, size, 1]}>
      <spriteMaterial map={tex.t} transparent depthTest={false} />
    </sprite>
  )
}

function Rooms({ fp }: { fp: FloorPlan }) {
  return (
    <group>
      {fp.walls?.length ? fp.walls.map(([x1, y1, x2, y2], i) => (
        <mesh key={`w${i}`} position={[(x1 + x2) / 2 - fp.width / 2, WALL_H / 2, (y1 + y2) / 2 - fp.height / 2]} rotation={[0, -Math.atan2(y2 - y1, x2 - x1), 0]}>
          <boxGeometry args={[Math.hypot(x2 - x1, y2 - y1), WALL_H, 0.08]} />
          <meshStandardMaterial color="#5a6676" transparent opacity={0.22} depthWrite={false} />
        </mesh>
      )) : null}
      {fp.rooms.map((r) => {
        const edges: [number, number, number, number][] = fp.walls?.length ? [] : [
          [r.x, r.y, r.x + r.w, r.y], [r.x + r.w, r.y, r.x + r.w, r.y + r.h], [r.x, r.y + r.h, r.x + r.w, r.y + r.h], [r.x, r.y, r.x, r.y + r.h],
        ]
        return (
          <group key={r.id}>
            {edges.map(([x1, y1, x2, y2], i) => {
              const len = Math.hypot(x2 - x1, y2 - y1)
              return (
                <mesh key={i} position={[(x1 + x2) / 2 - fp.width / 2, WALL_H / 2, (y1 + y2) / 2 - fp.height / 2]} rotation={[0, -Math.atan2(y2 - y1, x2 - x1), 0]}>
                  <boxGeometry args={[len, WALL_H, 0.06]} />
                  <meshStandardMaterial color="#5a6676" transparent opacity={0.14} depthWrite={false} />
                </mesh>
              )
            })}
            <Html position={[r.x + r.w / 2 - fp.width / 2, 0.05, r.y + r.h / 2 - fp.height / 2]} center style={{ pointerEvents: 'none' }}>
              <div className="text-[10px] font-semibold tracking-widest whitespace-nowrap text-ink-400 uppercase">{r.name}</div>
            </Html>
          </group>
        )
      })}
    </group>
  )
}

function NodeMesh({ n, fp }: { n: NodeInfo; fp: FloorPlan }) {
  const col = n.status === 'online' ? (n.role === 'tx' ? '#4aaeff' : '#22d39a') : n.status === 'offline' ? '#ff6b81' : '#f5b544'
  const isAp = n.kind === 'router' || n.kind === 'ap'
  return (
    <group position={[n.x - fp.width / 2, n.z, n.y - fp.height / 2]}>
      <mesh>
        {isAp ? <boxGeometry args={[0.28, 0.08, 0.2]} /> : <octahedronGeometry args={[0.13]} />}
        <meshStandardMaterial color={col} emissive={col} emissiveIntensity={0.8} />
      </mesh>
      <mesh position={[0, -n.z / 2, 0]}>
        <cylinderGeometry args={[0.008, 0.008, n.z]} />
        <meshBasicMaterial color={col} transparent opacity={0.35} />
      </mesh>
      <Label text={n.id} position={[0, 0.3, 0]} size={0.24} />
    </group>
  )
}

function Links({ links, nodes, fp }: { links: LinkInfo[]; nodes: Map<string, NodeInfo>; fp: FloorPlan }) {
  return (
    <group>
      {links.map((l) => {
        const a = nodes.get(l.tx), b = nodes.get(l.rx)
        if (!a || !b) return null
        const zc = Math.max(0, Math.min(1, (l.z - 2) / 10))
        return (
          <Line key={l.link_id} points={[[a.x - fp.width / 2, a.z, a.y - fp.height / 2], [b.x - fp.width / 2, b.z, b.y - fp.height / 2]]}
            color={l.stale ? '#ff6b81' : l.active ? '#34e0a8' : '#2f9bff'} lineWidth={l.active ? 1.5 + 2.5 * zc : 1}
            transparent opacity={l.active ? 0.6 + 0.4 * zc : 0.18} dashed={l.stale} />
        )
      })}
    </group>
  )
}

function Entity({ t, fp }: { t: Track; fp: FloorPlan }) {
  const ref = useRef<THREE.Group>(null)
  const ring = useRef<THREE.Mesh>(null)
  const col = trackColor(t.id)
  useFrame((_, dt) => {
    if (!ref.current) return
    const k = 1 - Math.exp(-dt * 8)
    ref.current.position.x += (t.x - fp.width / 2 - ref.current.position.x) * k
    ref.current.position.z += (t.y - fp.height / 2 - ref.current.position.z) * k
    if (ring.current) {
      const s = 1 + ((performance.now() / 900) % 1) * 1.5
      ring.current.scale.set(s, s, s)
      ;(ring.current.material as THREE.MeshBasicMaterial).opacity = 0.6 * (1 - (s - 1) / 1.5)
    }
  })
  return (
    <group ref={ref} position={[t.x - fp.width / 2, 0, t.y - fp.height / 2]}>
      <mesh position={[0, 0.85, 0]}>
        <capsuleGeometry args={[0.18, 1.1, 6, 12]} />
        <meshStandardMaterial color={col} emissive={col} emissiveIntensity={0.35} transparent opacity={t.state === 'mantenuta' ? 0.35 : 0.85} />
      </mesh>
      <mesh rotation={[-Math.PI / 2, 0, -(t.ellipse[2] * Math.PI) / 180]} position={[0, 0.02, 0]} scale={[2 * t.ellipse[0], 2 * t.ellipse[1], 1]}>
        <circleGeometry args={[1, 40]} />
        <meshBasicMaterial color={col} transparent opacity={0.16} depthWrite={false} />
      </mesh>
      <mesh ref={ring} rotation={[-Math.PI / 2, 0, 0]} position={[0, 0.03, 0]}>
        <ringGeometry args={[0.28, 0.32, 40]} />
        <meshBasicMaterial color={col} transparent opacity={0.5} />
      </mesh>
      <Label text={`${t.id} · ${Math.round(t.confidence * 10) * 10}%`} color={col} position={[0, 2.0, 0]} />
    </group>
  )
}

function Scene({ fp, nodes, links, tracks, heat, showLinks, showTrails, showHeat }: { fp: FloorPlan; nodes: NodeInfo[]; links: LinkInfo[]; tracks: Track[]; heat?: Heat | null; showLinks: boolean; showTrails: boolean; showHeat: boolean }) {
  const tex = useHeatTexture(heat)
  const nodeMap = useMemo(() => new Map(nodes.map((n) => [n.id, n])), [nodes])
  return (
    <>
      <ambientLight intensity={0.5} />
      <directionalLight position={[6, 12, 4]} intensity={0.9} />
      <mesh rotation={[-Math.PI / 2, 0, 0]} receiveShadow>
        <planeGeometry args={[fp.width, fp.height]} />
        <meshStandardMaterial color="#14181e" />
      </mesh>
      <gridHelper args={[Math.max(fp.width, fp.height), Math.max(fp.width, fp.height), '#22303f', '#1a2230']} position={[0, 0.005, 0]} />
      {showHeat && heat && (
        <mesh rotation={[-Math.PI / 2, 0, 0]} position={[0, 0.012, 0]}>
          <planeGeometry args={[heat.nx * heat.res, heat.ny * heat.res]} />
          <meshBasicMaterial map={tex} transparent depthWrite={false} blending={THREE.AdditiveBlending} />
        </mesh>
      )}
      <Rooms fp={fp} />
      {nodes.filter((n) => n.registered).map((n) => <NodeMesh key={n.id} n={n} fp={fp} />)}
      {showLinks && <Links links={links} nodes={nodeMap} fp={fp} />}
      {tracks.map((t) => <Entity key={t.id} t={t} fp={fp} />)}
      {showTrails && tracks.filter((t) => t.history.length > 1).map((t) => (
        <Line key={`tr-${t.id}`} points={t.history.map(([x, y]) => [x - fp.width / 2, 0.05, y - fp.height / 2] as [number, number, number])} color={trackColor(t.id)} lineWidth={2} transparent opacity={0.7} />
      ))}
      <OrbitControls makeDefault maxPolarAngle={Math.PI / 2.1} target={[0, 0, 0]} />
    </>
  )
}

export default function Map3DPage() {
  const { snapshot, floorplan } = useLive()
  const [showLinks, setShowLinks] = useState(true)
  const [showTrails, setShowTrails] = useState(true)
  const [showHeat, setShowHeat] = useState(true)
  if (snapshot?.source === 'analysis') return <AnalysisIdle />
  return (
    <Panel title={`Vista 3D — ${floorplan?.name ?? ''}`} className="h-full min-h-[600px]" bodyClass="relative"
      right={<>
        <Toggle checked={showLinks} onChange={setShowLinks} label="Link" hint="Mostra i collegamenti radio TX ↔ RX nella scena 3D." />
        <Toggle checked={showTrails} onChange={setShowTrails} label="Traiettorie" hint="Mostra il percorso recente delle tracce." />
        <Toggle checked={showHeat} onChange={setShowHeat} label="Heatmap" hint="Mostra sul pavimento la probabilità di presenza." />
      </>}>
      {floorplan && (
        <Canvas camera={{ position: [0, floorplan.width * 0.9, floorplan.height * 1.15], fov: 45 }} dpr={[1, 2]} style={{ position: 'absolute', inset: 0 }}>
          <color attach="background" args={['#0d0f12']} />
          <fog attach="fog" args={['#0d0f12', 18, 40]} />
          <Scene fp={floorplan} nodes={snapshot?.nodes ?? []} links={snapshot?.links ?? []} tracks={snapshot?.tracks ?? []} heat={snapshot?.heatmap}
            showLinks={showLinks} showTrails={showTrails} showHeat={showHeat} />
        </Canvas>
      )}
      <div className="pointer-events-none absolute bottom-3 left-3 rounded bg-ink-950/70 px-2 py-1 text-[11px] text-ink-400">
        Trascina per ruotare · rotella per zoom · tasto destro per spostare. Altezza delle entità simbolica: la stima è solo planare (2D).
      </div>
    </Panel>
  )
}
