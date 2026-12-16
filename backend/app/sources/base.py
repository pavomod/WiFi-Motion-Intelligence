"""Data-source abstraction. The engine only talks to this interface, so demo,
live hardware and offline replay are interchangeable."""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Dict, List, Optional

from ..domain import FloorPlan, GroundTruthEntity, LinkFrames, Node


class DataSource(ABC):
    #: "demo" | "live" | "analysis" — copied onto every stored record
    kind: str = "demo"
    #: "A" (existing Wi-Fi, RSSI only) | "B" (dedicated CSI sensing network)
    config: str = "B"

    @abstractmethod
    def start(self) -> None: ...

    @abstractmethod
    def stop(self) -> None: ...

    @abstractmethod
    def floorplan(self) -> FloorPlan: ...

    @abstractmethod
    def nodes(self) -> List[Node]:
        """All known nodes (registered and pending)."""

    @abstractmethod
    def read(self) -> List[LinkFrames]:
        """Return packets received since the previous call (non-blocking)."""

    def capabilities(self) -> Dict[str, object]:
        return {"csi": False, "rssi": True, "localization": False, "limitations": []}

    def ground_truth(self) -> Optional[List[GroundTruthEntity]]:
        """Only the simulator knows the truth. Real sources return None."""
        return None

    # --- node management hooks (overridden where meaningful) -------------
    def discover(self) -> List[Node]:
        return []

    def register_node(self, node: Node) -> Node:
        raise NotImplementedError("Questa sorgente non supporta la registrazione di nodi")

    def update_node(self, node_id: str, **fields) -> Node:
        raise NotImplementedError

    def remove_node(self, node_id: str) -> None:
        raise NotImplementedError

    def time_sync(self) -> Dict[str, float]:
        return {}

    def set_empty_room(self, empty: bool) -> None:
        """Simulator only: emulate the operator clearing the room for calibration."""
        return None
