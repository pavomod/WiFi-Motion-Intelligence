"""Optional PyTorch models for raw-CSI activity recognition.

Not imported by default: install ``torch`` and plug ``CSIActivityNet`` into a
custom classifier when a labelled CSI dataset is available. Input shape is
(batch, subcarriers, time) = sanitised amplitude windows from ``LinkProcessor``.
"""
from __future__ import annotations

try:
    import torch
    import torch.nn as nn

    TORCH_AVAILABLE = True
except Exception:  # pragma: no cover - torch is optional
    TORCH_AVAILABLE = False


if TORCH_AVAILABLE:

    class CSIActivityNet(nn.Module):
        """Small 1-D CNN + GRU over time. ~60k parameters, runs on CPU in real time."""

        def __init__(self, n_subcarriers: int = 52, n_classes: int = 4, hidden: int = 64):
            super().__init__()
            self.conv = nn.Sequential(
                nn.Conv1d(n_subcarriers, 64, kernel_size=5, padding=2), nn.BatchNorm1d(64), nn.ReLU(),
                nn.Conv1d(64, 64, kernel_size=5, padding=2), nn.BatchNorm1d(64), nn.ReLU(),
                nn.MaxPool1d(2),
            )
            self.gru = nn.GRU(64, hidden, batch_first=True)
            self.head = nn.Linear(hidden, n_classes)

        def forward(self, x):  # x: (B, K, T)
            h = self.conv(x).transpose(1, 2)
            _, last = self.gru(h)
            return self.head(last[-1])
