"""LIVE MODE: acquisition from real hardware.

Config B — dedicated sensing network
    ESP32 (or other CSI-capable receivers) stream packets over UDP to
    ``WMI_UDP_PORT`` (default 5500). Each datagram is either an esp-csi text
    line or a JSON object (see ``csi_parse``). The UDP sender address
    identifies the receiving node; the packet's transmitter MAC / id identifies
    the TX side of the link.

Config A — existing Wi-Fi only
    The host's own Wi-Fi adapter is scanned periodically (``netsh`` on
    Windows, ``nmcli`` on Linux) to read the RSSI of the surrounding access
    points. No CSI, low sampling rate: presence/motion only, no localisation.

Node registry (coordinates, names, roles) is persisted in
``data/nodes_live.json``; unknown senders appear as *pending* nodes until
registered from the Network page.
"""
from __future__ import annotations

import json
import logging
import platform
import re
import socket
import subprocess
import threading
import time
from collections import defaultdict, deque
from pathlib import Path
from typing import Deque, Dict, List, Optional, Tuple

import numpy as np

from ..config import BASE_DIR
from ..domain import FloorPlan, LinkFrames, Node, Room
from .base import DataSource
from .csi_parse import parse_datagram

log = logging.getLogger("wmi.live")
DATA_DIR = BASE_DIR / "data"
NODES_FILE = DATA_DIR / "nodes_live_{config}.json"   # one registry per configuration (A / B)
FLOOR_FILE = DATA_DIR / "floorplan_live.json"


def load_floorplan() -> FloorPlan:
    if FLOOR_FILE.exists():
        try:
            d = json.loads(FLOOR_FILE.read_text(encoding="utf-8"))
            return FloorPlan.from_dict(d)
        except Exception as e:
            log.error("floorplan_live.json non valido: %s", e)
    return FloorPlan("Ambiente live (da configurare)", 10.0, 8.0, [Room("area", "Area monitorata", 0, 0, 10.0, 8.0)])


def save_floorplan(fp: FloorPlan) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    FLOOR_FILE.write_text(json.dumps(fp.to_dict(), indent=2), encoding="utf-8")


class _PacketBuffer:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.data: Dict[Tuple[str, str], List[Tuple[float, float, Optional[np.ndarray]]]] = defaultdict(list)

    def add(self, tx: str, rx: str, t: float, rssi: float, csi: Optional[np.ndarray]) -> None:
        with self.lock:
            lst = self.data[(tx, rx)]
            lst.append((t, rssi, csi))
            if len(lst) > 5000:   # consumer stalled: drop oldest
                del lst[:-5000]

    def drain(self) -> Dict[Tuple[str, str], List[Tuple[float, float, Optional[np.ndarray]]]]:
        with self.lock:
            d, self.data = self.data, defaultdict(list)
            return d


class LiveSource(DataSource):
    kind = "live"

    def __init__(self, config: str = "B", udp_host: str = "0.0.0.0", udp_port: int = 5500,
                 host_scan: bool = True, scan_interval: float = 2.0):
        self.config = config
        self.udp_host, self.udp_port = udp_host, udp_port
        self.host_scan = host_scan and config == "A"
        self.scan_interval = scan_interval
        # packet rate a healthy link should reach (used by the node signal test)
        self.nominal_rate_hz = 1.0 / scan_interval if config == "A" else 50.0
        self.fp = load_floorplan()
        self._nodes: Dict[str, Node] = {}
        self._lock = threading.RLock()
        self.buf = _PacketBuffer()
        self._stop = threading.Event()
        self._threads: List[threading.Thread] = []
        self._sock: Optional[socket.socket] = None
        self._rates: Dict[str, Deque[float]] = defaultdict(lambda: deque(maxlen=400))
        self._offsets: Dict[str, Deque[float]] = defaultdict(lambda: deque(maxlen=200))
        self.errors: Deque[str] = deque(maxlen=20)
        self.stats = {"packets": 0, "bad_packets": 0, "scans": 0}
        self._load_nodes()

    # -------------------------------------------------------- persistence
    def _load_nodes(self) -> None:
        f = Path(str(NODES_FILE).format(config=self.config))
        if f.exists():
            try:
                for d in json.loads(f.read_text(encoding="utf-8")):
                    n = Node(**d)
                    n.status, n.source = "offline", "live"
                    self._nodes[n.id] = n
            except Exception as e:
                self.errors.append(f"nodes_live.json non leggibile: {e}")

    def _save_nodes(self) -> None:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        reg = [n.to_dict() for n in self._nodes.values() if n.registered]
        Path(str(NODES_FILE).format(config=self.config)).write_text(json.dumps(reg, indent=2), encoding="utf-8")

    # ---------------------------------------------------------- lifecycle
    def start(self) -> None:
        self._stop.clear()
        if self.config == "B":
            try:
                self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                self._sock.bind((self.udp_host, self.udp_port))
                self._sock.settimeout(0.5)
                t = threading.Thread(target=self._udp_loop, name="wmi-udp", daemon=True)
                t.start()
                self._threads.append(t)
                log.info("UDP CSI receiver on %s:%d", self.udp_host, self.udp_port)
            except OSError as e:
                self.errors.append(f"Impossibile aprire UDP {self.udp_port}: {e}")
                log.error("UDP bind failed: %s", e)
        if self.host_scan:
            t = threading.Thread(target=self._scan_loop, name="wmi-scan", daemon=True)
            t.start()
            self._threads.append(t)

    def stop(self) -> None:
        self._stop.set()
        if self._sock:
            try:
                self._sock.close()
            except OSError:
                pass
        for t in self._threads:
            t.join(timeout=2)
        self._threads.clear()

    def floorplan(self) -> FloorPlan:
        return self.fp

    def set_floorplan(self, fp: FloorPlan) -> None:
        self.fp = fp
        save_floorplan(fp)

    def nodes(self) -> List[Node]:
        now = time.time()
        with self._lock:
            for n in self._nodes.values():
                if n.last_seen is None:
                    n.status = "offline" if n.registered else "pending"
                elif n.registered:
                    age = now - n.last_seen
                    n.status = "online" if age < 3 * max(1.0, self.scan_interval if n.kind in ("ap", "router", "host") and self.config == "A" else 1.0) else "offline"
                r = self._rates.get(n.id)
                if r and len(r) > 2:
                    recent = [t for t in r if t > now - 5]
                    n.sample_rate_hz = round(len(recent) / 5.0, 1)
            return list(self._nodes.values())

    def capabilities(self) -> Dict[str, object]:
        lim = []
        if self.config == "A":
            lim = [
                "Configurazione A: solo RSSI dei beacon letti dalla scheda Wi-Fi del server (nessun CSI).",
                f"Campionamento lento (~{1 / self.scan_interval:.1f} Hz, limitato dal driver): rileva solo variazioni marcate.",
                "Un solo ricevitore: nessuna localizzazione né tracking spaziale.",
                "Il driver può restituire valori in cache: la sensibilità dipende dal sistema operativo.",
            ]
        else:
            lim = [
                "Richiede nodi ESP32 con firmware CSI che inviano pacchetti UDP al server.",
                "Localizzazione possibile solo con ≥ 3 link con coordinate configurate e geometria non a stella.",
                "Eseguire la calibrazione a stanza vuota prima dell'uso.",
            ]
        lim += self.errors
        csi = self.config == "B"
        return {"csi": csi, "rssi": True, "localization": csi, "limitations": lim,
                "udp_port": self.udp_port if self.config == "B" else None, "stats": dict(self.stats)}

    # ------------------------------------------------------- acquisition
    def _node_for_sender(self, ip: str, hint: Optional[str]) -> Node:
        with self._lock:
            if hint:
                n = self._nodes.get(hint)   # explicit node id in the packet wins (several nodes may share a gateway IP)
            else:
                n = next((x for x in self._nodes.values() if x.ip == ip and x.role != "tx"), None)
            if n is None:
                nid = hint or f"ESP32-{ip.split('.')[-1]}"
                n = Node(nid, f"Nodo {nid}", "esp32", "rx", ip=ip, status="pending", csi_capable=True,
                         registered=False, source="live")
                self._nodes[nid] = n
                log.info("Nuovo nodo scoperto: %s (%s)", nid, ip)
            n.ip = ip
            return n

    MAX_PENDING_TX = 16

    def _learn_mac(self, rx: Node, mac: str) -> None:
        """A sensing node reports its own MAC: frames it transmits are then attributed to it, and any
        placeholder transmitter created earlier for that MAC (before the node was known) is dropped."""
        with self._lock:
            if rx.mac.lower() == mac:
                return
            rx.mac = mac
            for nid, n in list(self._nodes.items()):
                if n is not rx and not n.registered and n.mac.lower() == mac:
                    del self._nodes[nid]
            if rx.registered:
                self._save_nodes()

    def _tx_node(self, tx: str) -> Optional[Node]:
        with self._lock:
            for n in self._nodes.values():
                if n.id == tx or (n.mac and n.mac.lower() == tx.lower()):
                    return n
            # unknown transmitter: keep a bounded number of placeholders so that stray devices
            # captured in promiscuous mode cannot grow the registry without limit
            pending = sum(1 for n in self._nodes.values() if not n.registered and n.role == "tx")
            if pending >= self.MAX_PENDING_TX:
                return None
            n = Node(tx if not re.match(r"^[0-9a-f:]{17}$", tx.lower()) else f"TX-{tx[-5:].replace(':', '').upper()}",
                     f"Trasmettitore {tx}", "ap", "tx", mac=tx if ":" in tx else "", status="pending",
                     registered=False, source="live")
            self._nodes[n.id] = n
            return n

    def _udp_loop(self) -> None:
        while not self._stop.is_set():
            try:
                payload, (ip, _port) = self._sock.recvfrom(8192)
            except socket.timeout:
                continue
            except OSError:
                break
            now = time.time()
            try:
                pkt = parse_datagram(payload)
                if pkt is None:
                    continue
                rx = self._node_for_sender(ip, pkt.get("node"))
                if pkt.get("mac"):
                    self._learn_mac(rx, pkt["mac"])
                tx = self._tx_node(pkt.get("tx") or "AP")
                if tx is None:
                    self.stats["ignored_tx"] = self.stats.get("ignored_tx", 0) + 1
                    continue
                rx.last_seen = tx.last_seen = now
                rx.rssi = pkt["rssi"] if np.isfinite(pkt["rssi"]) else rx.rssi
                rx.csi_active = pkt["csi"] is not None
                self._rates[rx.id].append(now)
                ts = pkt.get("ts")
                if isinstance(ts, (int, float)) and ts > 0:
                    ts = ts / 1000.0 if ts > 1e11 else ts
                    self._offsets[rx.id].append(now - ts)
                self.stats["packets"] += 1
                if rx.registered and tx.registered:
                    self.buf.add(tx.id, rx.id, now, pkt["rssi"], pkt["csi"])
            except Exception as e:
                self.stats["bad_packets"] += 1
                if self.stats["bad_packets"] % 100 == 1:
                    self.errors.append(f"Pacchetto non valido da {ip}: {e}")

    def _scan_loop(self) -> None:
        host = self._ensure_host()
        while not self._stop.is_set():
            t0 = time.time()
            try:
                res = scan_wifi()
                self.stats["scans"] += 1
                host.last_seen = t0
                host.status = "online"
                for bssid, ssid, rssi in res:
                    nid = "AP-" + bssid.replace(":", "")[-6:].upper()
                    with self._lock:
                        n = self._nodes.get(nid)
                        if n is None:
                            n = Node(nid, ssid or "(nascosta)", "ap", "tx", mac=bssid, status="pending", csi_capable=False,
                                     registered=False, source="live", notes="Rilevato dalla scansione del server")
                            self._nodes[nid] = n
                    n.rssi, n.last_seen = rssi, t0
                    self._rates[nid].append(t0)
                    if n.registered:
                        self.buf.add(nid, host.id, t0, rssi, None)
            except Exception as e:
                msg = f"Scansione Wi-Fi fallita: {e}"
                if not self.errors or self.errors[-1] != msg:
                    self.errors.append(msg)
            self._stop.wait(max(0.2, self.scan_interval - (time.time() - t0)))

    def _ensure_host(self) -> Node:
        with self._lock:
            if "HOST" not in self._nodes:
                self._nodes["HOST"] = Node("HOST", f"Server ({platform.node()})", "host", "rx", 5.0, 4.0, 1.0,
                                           status="online", registered=True, source="live", firmware=platform.system())
            return self._nodes["HOST"]

    def read(self) -> List[LinkFrames]:
        out = []
        for (tx, rx), pk in self.buf.drain().items():
            if not pk:
                continue
            t = np.array([p[0] for p in pk])
            r = np.array([p[1] for p in pk], dtype=float)
            csis = [p[2] for p in pk]
            csi = None
            if all(c is not None for c in csis):
                sizes = {c.size for c in csis}
                if len(sizes) == 1:
                    csi = np.vstack(csis)
            r = np.where(np.isfinite(r), r, np.nanmean(r) if np.isfinite(r).any() else -90.0)
            out.append(LinkFrames(f"{tx}->{rx}", tx, rx, t, r, csi))
        return out

    # --------------------------------------------------- node management
    def discover(self) -> List[Node]:
        """Broadcast a discovery probe (firmware answers by starting to stream) and list pending nodes."""
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            s.sendto(json.dumps({"cmd": "discover", "server_port": self.udp_port}).encode(), ("255.255.255.255", self.udp_port + 1))
            s.close()
        except OSError as e:
            self.errors.append(f"Broadcast di discovery fallito: {e}")
        if self.config == "A":
            self._ensure_host()
            try:
                for bssid, ssid, rssi in scan_wifi():
                    nid = "AP-" + bssid.replace(":", "")[-6:].upper()
                    with self._lock:
                        if nid not in self._nodes:
                            self._nodes[nid] = Node(nid, ssid or "(nascosta)", "ap", "tx", mac=bssid, rssi=rssi, status="pending",
                                                    registered=False, source="live", last_seen=time.time())
            except Exception as e:
                self.errors.append(f"Scansione Wi-Fi fallita: {e}")
        with self._lock:
            return [n for n in self._nodes.values() if not n.registered]

    def register_node(self, node: Node) -> Node:
        with self._lock:
            n = self._nodes.get(node.id)
            if n is None:
                n = node
                n.name = n.name or n.id
                self._nodes[n.id] = n
            n.name, n.kind, n.role = node.name or n.name, node.kind or n.kind, node.role or n.role
            n.x, n.y, n.z = node.x, node.y, node.z
            n.ip = node.ip or n.ip
            n.mac = node.mac or n.mac
            n.registered, n.source = True, "live"
            if n.status == "pending":
                n.status = "offline"
            self._save_nodes()
            return n

    def update_node(self, node_id: str, **fields) -> Node:
        with self._lock:
            n = self._nodes.get(node_id)
            if n is None:
                raise KeyError(node_id)
            for k, v in fields.items():
                if v is not None and hasattr(n, k):
                    setattr(n, k, v)
            self._save_nodes()
            return n

    def remove_node(self, node_id: str) -> None:
        with self._lock:
            if self._nodes.pop(node_id, None) is None:
                raise KeyError(node_id)
            self._save_nodes()

    def time_sync(self) -> Dict[str, float]:
        """Estimate per-node clock offsets from packet timestamps and broadcast server time."""
        res = {}
        with self._lock:
            for nid, offs in self._offsets.items():
                if len(offs) >= 5:
                    o = float(np.median(offs)) * 1000
                    res[nid] = round(o, 2)
                    if nid in self._nodes:
                        self._nodes[nid].clock_offset_ms = round(o, 2)
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            s.sendto(json.dumps({"cmd": "sync", "server_time": time.time()}).encode(), ("255.255.255.255", self.udp_port + 1))
            s.close()
        except OSError:
            pass
        return res


# ---------------------------------------------------------------- scanning
def _pct_to_dbm(p: float) -> float:
    return p / 2.0 - 100.0


def scan_wifi() -> List[Tuple[str, str, float]]:
    """Return [(bssid, ssid, rssi_dBm)] for visible access points. Read-only OS query."""
    system = platform.system()
    if system == "Windows":
        out = subprocess.run(["netsh", "wlan", "show", "networks", "mode=bssid"], capture_output=True, text=True,
                             timeout=10, errors="ignore").stdout
        res, ssid, bssid = [], "", None
        for line in out.splitlines():
            line = line.strip()
            m = re.match(r"^SSID \d+\s*:\s*(.*)$", line)
            if m:
                ssid = m.group(1).strip()
                continue
            m = re.match(r"^BSSID \d+\s*:\s*([0-9a-fA-F:]{17})", line)
            if m:
                bssid = m.group(1).lower()
                continue
            m = re.match(r"^[^:]+:\s*(\d+)%\s*$", line)  # "Signal : 87%" (localised label)
            if m and bssid:
                res.append((bssid, ssid, _pct_to_dbm(float(m.group(1)))))
                bssid = None
        # connected AP is refreshed more often than the cached scan list
        out2 = subprocess.run(["netsh", "wlan", "show", "interfaces"], capture_output=True, text=True, timeout=10, errors="ignore").stdout
        # label is localised ("BSSID", "BSSID AP", ...): accept any text before the colon
        b = re.search(r"BSSID[^:\r\n]*:\s*([0-9a-fA-F:]{17})", out2)
        r = re.search(r"Rssi\s*:\s*(-?\d+)", out2)
        p = re.search(r":\s*(\d+)%", out2)
        if b and (r or p):
            bs = b.group(1).lower()
            val = float(r.group(1)) if r else _pct_to_dbm(float(p.group(1)))
            res = [x for x in res if x[0] != bs] + [(bs, next((x[1] for x in res if x[0] == bs), "connessa"), val)]
        if not res and "wlan" not in out.lower() and not out.strip():
            raise RuntimeError("netsh non disponibile o nessuna scheda Wi-Fi")
        return res
    if system == "Linux":
        out = subprocess.run(["nmcli", "-t", "-f", "BSSID,SIGNAL,SSID", "dev", "wifi", "list", "--rescan", "no"],
                             capture_output=True, text=True, timeout=10).stdout
        res = []
        for line in out.splitlines():
            parts = re.split(r"(?<!\\):", line)
            if len(parts) >= 8:
                bssid = ":".join(parts[:6]).replace("\\", "").lower()
                res.append((bssid, parts[7], _pct_to_dbm(float(parts[6] or 0))))
        return res
    raise RuntimeError(f"Scansione RSSI non supportata su {system}")
