"""Runtime configuration, read from environment variables (prefix WMI_)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def _env(name: str, default: str) -> str:
    return os.environ.get(f"WMI_{name}", default)


@dataclass
class Settings:
    # "demo" | "live" | "analysis"
    start_mode: str = field(default_factory=lambda: _env("MODE", "demo"))
    # "A" = existing Wi-Fi only (RSSI), "B" = dedicated CSI sensing network
    start_config: str = field(default_factory=lambda: _env("CONFIG", "B"))
    # Engine tick (seconds). Each tick: read frames -> DSP -> fusion -> tracking -> broadcast
    tick_s: float = field(default_factory=lambda: float(_env("TICK_S", "0.2")))
    # Storage: sqlite (default, zero setup) or postgres/timescale via DATABASE_URL
    database_url: str = field(default_factory=lambda: _env("DATABASE_URL", f"sqlite:///{BASE_DIR / 'data' / 'wmi.db'}"))
    # Live acquisition: UDP port where ESP32 CSI nodes stream packets
    udp_port: int = field(default_factory=lambda: int(_env("UDP_PORT", "5500")))
    udp_host: str = field(default_factory=lambda: _env("UDP_HOST", "0.0.0.0"))
    # Live acquisition: scan RSSI of nearby APs from this host (Config A)
    host_rssi_scan: bool = field(default_factory=lambda: _env("HOST_RSSI_SCAN", "1") == "1")
    host_rssi_interval_s: float = field(default_factory=lambda: float(_env("HOST_RSSI_INTERVAL_S", "2.0")))
    # Backfill N days of simulated history for demo analytics on first start
    demo_history_days: int = field(default_factory=lambda: int(_env("DEMO_HISTORY_DAYS", "14")))
    random_seed: int = field(default_factory=lambda: int(_env("SEED", "7")))
    cors_origins: str = field(default_factory=lambda: _env("CORS_ORIGINS", "*"))


settings = Settings()
