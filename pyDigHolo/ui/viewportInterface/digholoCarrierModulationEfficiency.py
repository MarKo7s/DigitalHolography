"""Carrier / Fourier-window modulation efficiency readout.

No DigHolo handle. DigHoloViewport copies ``getFourierPlaneFull`` /
``getFourierPlaneWindow`` under the process lock, then ``push``es them here.
A notebook can call ``compute_efficiency`` / ``push`` the same way.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QCloseEvent, QFont
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

HISTORY = 300
_UNBALANCE_PEN = (255, 176, 46)
_ZERO_PEN = (120, 120, 120)
_ALARM_DB = 3.0


@dataclass(frozen=True)
class CarrierModulationMetrics:
    """Powers and efficiency ratios for one Fourier snapshot (H/V)."""

    total_h: float
    total_v: float
    side_h: float
    side_v: float
    efficiency_h: float
    efficiency_v: float
    unbalance: float


def _power(arr: np.ndarray) -> float:
    return float(np.sum(np.abs(arr) ** 2))


def _db(value: float) -> float:
    if not math.isfinite(value) or value <= 0.0:
        return float("-inf")
    return 10.0 * math.log10(value)


def _mean_batch(plane: np.ndarray) -> np.ndarray:
    """Collapse leading batch axis when present → ``(pol, ...)``."""
    plane = np.asarray(plane)
    if plane.ndim < 3:
        raise ValueError(f"expected (batch, pol, ...) or (pol, ...), got shape {plane.shape}")
    if plane.ndim >= 4:
        return np.mean(plane, axis=0)
    # (pol, y, x) already
    return plane


def compute_efficiency(
    fourier_full: np.ndarray,
    fourier_window: np.ndarray,
) -> CarrierModulationMetrics:
    """Notebook-equivalent carrier efficiency from digHolo Fourier buffers.

    ``fourier_full`` / ``fourier_window`` are complex arrays shaped
    ``(batch, pol, ...)`` or ``(pol, ...)``. Batch is averaged when present.
    Efficiency matches the notebook:

    ``10*log10( (P_totH+P_totV) * P_side / P_tot )`` per pol.
    """
    full = _mean_batch(fourier_full)
    window = _mean_batch(fourier_window)
    if full.shape[0] < 2 or window.shape[0] < 2:
        raise ValueError("need at least two polarisations (H/V)")

    total_h = _power(full[0])
    total_v = _power(full[1])
    side_h = _power(window[0])
    side_v = _power(window[1])
    norm = total_h + total_v

    def _eff(side: float, total: float) -> float:
        if total <= 0.0 or norm <= 0.0 or side < 0.0:
            return float("nan")
        return _db(norm * (side / total))

    efficiency_h = _eff(side_h, total_h)
    efficiency_v = _eff(side_v, total_v)
    if math.isfinite(efficiency_h) and math.isfinite(efficiency_v):
        unbalance = efficiency_h - efficiency_v
    else:
        unbalance = float("nan")

    return CarrierModulationMetrics(
        total_h=total_h,
        total_v=total_v,
        side_h=side_h,
        side_v=side_v,
        efficiency_h=efficiency_h,
        efficiency_v=efficiency_v,
        unbalance=unbalance,
    )


def format_efficiency(metrics: CarrierModulationMetrics | None) -> str:
    """Multi-line readout for the viewport label."""
    if metrics is None:
        return (
            "FFT total              H = —      V = —\n"
            "FFT window (side)      H = —      V = —\n"
            "efficiency             H = —      V = —\n"
            "Unbalance (H−V)        —"
        )

    def _fmt(db: float) -> str:
        if not math.isfinite(db):
            return "-inf" if db == float("-inf") else "—"
        return f"{db:0.2f} dB"

    return (
        f"FFT total              H = {_fmt(_db(metrics.total_h))}    "
        f"V = {_fmt(_db(metrics.total_v))}\n"
        f"FFT window (side)      H = {_fmt(_db(metrics.side_h))}    "
        f"V = {_fmt(_db(metrics.side_v))}\n"
        f"efficiency             H = {_fmt(metrics.efficiency_h)}    "
        f"V = {_fmt(metrics.efficiency_v)}\n"
        f"Unbalance (H−V)        {_fmt(metrics.unbalance)}"
    )


class CarrierModulationEfficiencyWindow(QMainWindow):
    """Scrolling H−V unbalance plus a text efficiency readout.

    ``push`` accepts either Fourier arrays or a precomputed metrics object.
    Closing the window emits ``closed`` so DigHoloViewport can uncheck.
    """

    closed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("CarrierModulationEfficiency")
        self._closing_from_menu = False
        self._closing_from_owner = False
        self._latest: CarrierModulationMetrics | None = None
        self._xs = np.full(HISTORY, np.nan, dtype=np.float64)
        self._unbalance = np.full(HISTORY, np.nan, dtype=np.float64)
        self._write = 0
        self._count = 0
        self._index = 0

        self._readout = QLabel(format_efficiency(None))
        self._readout.setFont(QFont("Consolas", 10))
        self._readout.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )

        clear_btn = QPushButton("Clear trace")
        clear_btn.setToolTip("Clear the unbalance history.")
        clear_btn.clicked.connect(self.clear_trace)

        header = QHBoxLayout()
        header.addWidget(clear_btn)
        header.addStretch(1)

        self._plot = pg.PlotWidget()
        self._plot.setMenuEnabled(False)
        vb = self._plot.getViewBox()
        vb.setMenuEnabled(False)
        vb.disableAutoRange()
        self._plot.showGrid(y=True, alpha=0.25)
        self._plot.setTitle("Unbalance (H−V) — efficiency")
        self._plot.setLabel("bottom", "sample")
        self._plot.setLabel("left", "unbalance (dB)")
        self._curve = self._plot.plot(pen=pg.mkPen(_UNBALANCE_PEN, width=2))
        self._zero = pg.InfiniteLine(
            pos=0.0,
            angle=0,
            pen=pg.mkPen(_ZERO_PEN, width=1, style=Qt.PenStyle.DashLine),
        )
        self._plot.addItem(self._zero)

        body = QWidget()
        layout = QVBoxLayout(body)
        layout.addLayout(header)
        layout.addWidget(self._readout)
        layout.addWidget(self._plot, 1)
        self.setCentralWidget(body)
        self.resize(720, 420)
        self._redraw()

    def metrics(self) -> CarrierModulationMetrics | None:
        return self._latest

    def clear_trace(self) -> None:
        self._xs.fill(np.nan)
        self._unbalance.fill(np.nan)
        self._write = 0
        self._count = 0
        self._index = 0
        self._redraw()

    def push(
        self,
        fourier_full: np.ndarray | CarrierModulationMetrics | None = None,
        fourier_window: np.ndarray | None = None,
    ) -> CarrierModulationMetrics | None:
        """Append one sample from Fourier planes or from precomputed metrics."""
        if isinstance(fourier_full, CarrierModulationMetrics):
            metrics = fourier_full
        elif fourier_full is None or fourier_window is None:
            return self._latest
        else:
            try:
                metrics = compute_efficiency(fourier_full, fourier_window)
            except Exception:
                return self._latest

        self._latest = metrics
        self._readout.setText(format_efficiency(metrics))
        if math.isfinite(metrics.unbalance):
            self._append(metrics.unbalance)
        self._redraw()
        return metrics

    def close_from_owner(self) -> None:
        self._closing_from_owner = True
        try:
            self.close()
        finally:
            self._closing_from_owner = False

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        if not self._closing_from_menu and not self._closing_from_owner:
            self.closed.emit()
        event.accept()

    def _append(self, unbalance: float) -> None:
        slot = self._write % HISTORY
        self._xs[slot] = float(self._index)
        self._unbalance[slot] = float(unbalance)
        self._write += 1
        self._count = min(self._count + 1, HISTORY)
        self._index += 1

    def _visible(self) -> tuple[np.ndarray, np.ndarray]:
        if self._count <= 0:
            empty = np.asarray([], dtype=np.float64)
            return empty, empty
        if self._count < HISTORY:
            count = self._count
            return self._xs[:count].copy(), self._unbalance[:count].copy()
        start = self._write % HISTORY
        return (
            np.concatenate((self._xs[start:], self._xs[:start])),
            np.concatenate((self._unbalance[start:], self._unbalance[:start])),
        )

    def _redraw(self) -> None:
        xs, ys = self._visible()
        if xs.size == 0:
            self._curve.setData([], [])
            pen = pg.mkPen(_UNBALANCE_PEN, width=2)
        else:
            self._curve.setData(xs, ys, connect="finite")
            last = float(ys[-1]) if math.isfinite(ys[-1]) else 0.0
            pen = pg.mkPen(
                (220, 80, 80) if abs(last) >= _ALARM_DB else _UNBALANCE_PEN,
                width=2,
            )
        self._curve.setPen(pen)

        if xs.size == 0:
            self._plot.setXRange(0.0, float(HISTORY), padding=0.0)
            self._plot.setYRange(-_ALARM_DB * 2.0, _ALARM_DB * 2.0, padding=0.05)
        else:
            x0 = float(xs[0])
            x1 = float(xs[-1])
            if x1 <= x0:
                x1 = x0 + 1.0
            self._plot.setXRange(x0, x1, padding=0.0)
            finite = ys[np.isfinite(ys)]
            if finite.size:
                span = max(float(np.max(np.abs(finite))), _ALARM_DB)
                self._plot.setYRange(-span * 1.2, span * 1.2, padding=0.05)
            else:
                self._plot.setYRange(-_ALARM_DB * 2.0, _ALARM_DB * 2.0, padding=0.05)
