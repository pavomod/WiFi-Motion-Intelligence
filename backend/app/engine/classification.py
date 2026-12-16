"""Activity classification.

Two layers:
1. ``rule_activity``: transparent rules on kinematic + radio features, always on.
2. ``MLClassifier``: optional scikit-learn RandomForest for the *category*
   (persona / oggetto) and activity. It must be trained before it is used; in
   demo mode labelled samples come from the simulator ground truth, in live
   mode from labelled recordings. Predictions below ``min_p`` are reported as
   "non determinata" — the system never guesses a category it cannot support.

A PyTorch model for raw CSI windows can be plugged in via ``ml/torch_models.py``.
"""
from __future__ import annotations

import threading
import time
from collections import deque
from typing import Deque, Dict, List, Optional, Tuple

import numpy as np

FEATURES = ["speed", "doppler_speed", "mean_z", "support", "sigma", "strength"]


def rule_activity(speed: float, mean_z: float, doppler_speed: float) -> str:
    if speed < 0.2 and doppler_speed < 0.15:
        return "presenza statica"
    if speed < 1.6:
        return "camminata"
    return "movimento rapido"


def feature_vector(track) -> List[float]:
    return [track.speed, track.doppler_speed, track.mean_z, float(track.support), track.sigma, track.strength]


class MLClassifier:
    def __init__(self, min_p: float = 0.7, max_samples: int = 20000):
        self.min_p = min_p
        self.samples: Deque[Tuple[List[float], str]] = deque(maxlen=max_samples)
        self.model = None
        self.trained_at: Optional[float] = None
        self.report: Dict[str, object] = {}
        self._lock = threading.Lock()

    def add_sample(self, x: List[float], label: str) -> None:
        self.samples.append((x, label))

    def info(self) -> Dict[str, object]:
        labels: Dict[str, int] = {}
        for _, y in self.samples:
            labels[y] = labels.get(y, 0) + 1
        return {
            "available": self._sklearn_ok(),
            "trained": self.model is not None,
            "trained_at": self.trained_at,
            "samples": len(self.samples),
            "labels": labels,
            "features": FEATURES,
            "report": self.report,
            "min_probability": self.min_p,
        }

    @staticmethod
    def _sklearn_ok() -> bool:
        try:
            import sklearn  # noqa: F401
            return True
        except Exception:
            return False

    def train(self) -> Dict[str, object]:
        if not self._sklearn_ok():
            raise RuntimeError("scikit-learn non installato")
        from sklearn.ensemble import RandomForestClassifier
        from sklearn.model_selection import cross_val_score

        data = list(self.samples)
        if len(data) < 60:
            raise ValueError(f"Campioni insufficienti ({len(data)}/60). Lasciare girare la demo con entità in movimento.")
        X = np.array([d[0] for d in data])
        y = np.array([d[1] for d in data])
        classes = sorted(set(y))
        if len(classes) < 2:
            raise ValueError(f"Serve almeno 2 classi, trovate: {classes}")
        clf = RandomForestClassifier(n_estimators=120, max_depth=8, class_weight="balanced", random_state=0)
        folds = int(min(5, min(np.sum(y == c) for c in classes)))
        cv = cross_val_score(clf, X, y, cv=folds).tolist() if folds >= 2 else []
        clf.fit(X, y)
        with self._lock:
            self.model = clf
            self.trained_at = time.time()
            self.report = {
                "classes": classes,
                "cv_accuracy": round(float(np.mean(cv)), 3) if cv else None,
                "cv_folds": folds,
                "n_samples": int(len(y)),
                "feature_importance": dict(zip(FEATURES, np.round(clf.feature_importances_, 3).tolist())),
                "warning": "Modello addestrato su etichette simulate: validare su dati reali prima dell'uso operativo.",
            }
        return self.report

    def predict(self, x: List[float]) -> Tuple[str, Optional[float]]:
        with self._lock:
            if self.model is None:
                return "non classificata", None
            proba = self.model.predict_proba([x])[0]
            k = int(np.argmax(proba))
            p = float(proba[k])
            label = str(self.model.classes_[k])
        if p < self.min_p:
            return "non determinata", p
        return label, p
