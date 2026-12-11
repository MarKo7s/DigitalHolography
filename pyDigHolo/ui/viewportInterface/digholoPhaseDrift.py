"""Global phase-drift tracker. No DigHolo handle and no coefficient view.

Snap a complex coefficient vector, then ``push`` later vectors. The overlap
is the normalized inner product of the whole vector, both polarizations
included. The window plots amplitude and phase and can ask its owner to
snap a new reference.
"""

from __future__ import annotations

import math
import time

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import Signal
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QHBoxLayout,
    QMainWindow,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

HISTORY = 300

_AMP_PEN = (255, 176, 46)
_PHASE_PEN = (120, 190, 255)


def overlap_metrics(ref: np.ndarray, live: np.ndarray) -> tuple[float, float]:
    """``(|gamma|, angle(gamma))`` for ``gamma = <ref, live> / (|ref| |live|)``.

    Both values are NaN when either vector is empty, the lengths differ, or
    either vector has no power. ``<ref, live>`` conjugates ``ref``.
    """
    ref = np.asarray(ref, dtype=np.complex128).reshape(-1)
    live = np.asarray(live, dtype=np.complex128).reshape(-1)
    if ref.size == 0 or ref.size != live.size:
        return (float("nan"), float("nan"))
    ref_norm = float(np.linalg.norm(ref))
    live_norm = float(np.linalg.norm(live))
    if ref_norm == 0.0 or live_norm == 0.0:
        return (float("nan"), float("nan"))
    gamma = np.vdot(ref, live) / (ref_norm * live_norm)
    amplitude = float(np.clip(np.abs(gamma), 0.0, 1.0))
    return (amplitude, float(np.angle(gamma)))


def format_overlap(metrics: tuple[float, float, float | None] | None) -> str:
    """One readout line. Missing metrics still leave the three names visible."""
    if metrics is None:
        return "amp  —    phase  —    grad  —"
    amplitude, phase, gradient = metrics
    amp_text = "—" if not math.isfinite(amplitude) else f"{amplitude:.3f}"
    phase_text = "—" if not math.isfinite(phase) else f"{phase:+.2f} rad"
    if gradient is None or not math.isfinite(gradient):
        grad_text = "—"
    else:
        grad_text = f"{gradient:+.2f} rad/s"
    return f"amp  {amp_text}    phase  {phase_text}    grad  {grad_text}"


def _wrap_phase(delta: float) -> float:
    """Smallest signed step, in ``[-pi, pi]``."""
    return (delta + math.pi) % (2.0 * math.pi) - math.pi


class PhaseDriftWindow(QMainWindow):
    """Scrolling overlap amplitude and phase. The Y axes stay fixed.

    ``snap`` replaces the reference and clears the trace. ``push`` records
    the next frame against that reference. With no reference, or after
    ``arm`` / ``invalidate``, the next ``push`` becomes the reference and
    is not plotted. The first plotted sample has no gradient.
    """

    closed = Signal()
    snap_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Phase drift")
        self._closing_from_owner = False
        self._ref: np.ndarray | None = None
        self._armed = False
        self._prev_phase: float | None = None
        self._prev_time: float | None = None
        self._latest: tuple[float, float, float | None] | None = None
        self._xs = np.full(HISTORY, np.nan, dtype=np.float64)
        self._amp = np.full(HISTORY, np.nan, dtype=np.float64)
        self._phase = np.full(HISTORY, np.nan, dtype=np.float64)
        self._write = 0
        self._count = 0
        self._index = 0

        self._snap = QPushButton("Snap new reference")
        self._snap.setToolTip(
            "Use the current coefficients as the overlap reference and clear the trace."
        )
        self._snap.clicked.connect(self.snap_requested.emit)

        self._amp_plot, self._amp_curve = self._make_plot(
            "Overlap amplitude",
            "amplitude",
            _AMP_PEN,
        )
        self._phase_plot, self._phase_curve = self._make_plot(
            "Overlap phase",
            "phase (rad)",
            _PHASE_PEN,
        )
        self._set_phase_ticks()

        header = QHBoxLayout()
        header.addWidget(self._snap)
        header.addStretch(1)

        body = QWidget()
        layout = QVBoxLayout(body)
        layout.addLayout(header)
        layout.addWidget(self._amp_plot, 1)
        layout.addWidget(self._phase_plot, 1)
        self.setCentralWidget(body)
        self.resize(720, 560)
        self._redraw()

    def metrics(self) -> tuple[float, float, float | None] | None:
        """Latest ``(amplitude, phase, gradient)``. Gradient is rad/s, or None."""
        return self._latest

    def arm(self) -> None:
        """The next pushed frame becomes the reference."""
        self._ref = None
        self._armed = True
        self._clear_trace()

    def invalidate(self) -> None:
        """Drop the reference after a mode-count change. The next push snaps."""
        self.arm()

    def snap(self, coefs: np.ndarray) -> None:
        """Copy ``coefs`` as the reference and clear the trace."""
        self._ref = np.array(np.asarray(coefs), dtype=np.complex128, copy=True).reshape(-1)
        self._armed = False
        self._clear_trace()

    def push(self, coefs: np.ndarray) -> None:
        """Record one overlap sample, or snap ``coefs`` if there is no reference."""
        live = np.array(np.asarray(coefs), dtype=np.complex128, copy=True).reshape(-1)
        if self._armed or self._ref is None or self._ref.size != live.size:
            self.snap(live)
            return
        amplitude, phase = overlap_metrics(self._ref, live)
        now = time.perf_counter()
        gradient: float | None = None
        if (
            self._prev_phase is not None
            and self._prev_time is not None
            and math.isfinite(phase)
            and math.isfinite(self._prev_phase)
        ):
            dt = now - self._prev_time
            if dt > 0.0:
                gradient = _wrap_phase(phase - self._prev_phase) / dt
        if math.isfinite(phase):
            self._prev_phase = phase
            self._prev_time = now
        self._latest = (amplitude, phase, gradient)
        self._append(amplitude, phase)
        self._redraw()

    def close_from_owner(self) -> None:
        """Close without telling the owner to uncheck Track."""
        self._closing_from_owner = True
        try:
            self.close()
        finally:
            self._closing_from_owner = False

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        if not self._closing_from_owner:
            self.closed.emit()
        event.accept()

    def _make_plot(
        self,
        title: str,
        ylabel: str,
        color: tuple[int, int, int],
    ) -> tuple[pg.PlotWidget, pg.PlotDataItem]:
        plot = pg.PlotWidget()
        plot.setMenuEnabled(False)
        view_box = plot.getViewBox()
        view_box.setMenuEnabled(False)
        view_box.disableAutoRange()
        plot.setMinimumHeight(160)
        plot.showGrid(y=True, alpha=0.25)
        plot.setTitle(title)
        plot.setLabel("bottom", "sample")
        plot.setLabel("left", ylabel)
        curve = plot.plot(pen=pg.mkPen(color, width=2))
        return plot, curve

    def _set_phase_ticks(self) -> None:
        pi = math.pi
        self._phase_plot.getAxis("left").setTicks([[
            (-pi, "-π"),
            (-pi / 2.0, "-π/2"),
            (0.0, "0"),
            (pi / 2.0, "π/2"),
            (pi, "π"),
        ], []])

    def _clear_trace(self) -> None:
        self._xs.fill(np.nan)
        self._amp.fill(np.nan)
        self._phase.fill(np.nan)
        self._write = 0
        self._count = 0
        self._index = 0
        self._prev_phase = None
        self._prev_time = None
        self._latest = None
        self._redraw()

    def _append(self, amplitude: float, phase: float) -> None:
        slot = self._write % HISTORY
        self._xs[slot] = float(self._index)
        self._amp[slot] = float(amplitude)
        self._phase[slot] = float(phase)
        self._write += 1
        self._count = min(self._count + 1, HISTORY)
        self._index += 1

    def _visible(self) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        if self._count <= 0:
            empty = np.asarray([], dtype=np.float64)
            return empty, empty, empty
        if self._count < HISTORY:
            count = self._count
            return self._xs[:count].copy(), self._amp[:count].copy(), self._phase[:count].copy()
        start = self._write % HISTORY
        return (
            np.concatenate((self._xs[start:], self._xs[:start])),
            np.concatenate((self._amp[start:], self._amp[:start])),
            np.concatenate((self._phase[start:], self._phase[:start])),
        )

    def _redraw(self) -> None:
        xs, amplitude, phase = self._visible()
        if xs.size == 0:
            self._amp_curve.setData([], [])
            self._phase_curve.setData([], [])
        else:
            self._amp_curve.setData(xs, amplitude, connect="finite")
            self._phase_curve.setData(xs, phase, connect="finite")
        self._follow(self._amp_plot, xs, 0.0, 1.0)
        self._follow(self._phase_plot, xs, -math.pi, math.pi)
        self._set_phase_ticks()

    def _follow(self, plot: pg.PlotWidget, xs: np.ndarray, y0: float, y1: float) -> None:
        plot.setYRange(y0, y1, padding=0.0)
        if xs.size == 0:
            plot.setXRange(0.0, float(HISTORY), padding=0.0)
        else:
            x0 = float(xs[0])
            x1 = float(xs[-1])
            if x1 <= x0:
                x1 = x0 + 1.0
            pad = 0.02 * max(x1 - x0, 1.0)
            plot.setXRange(x0 - pad, x1 + pad, padding=0.0)
        plot.getViewBox().disableAutoRange()
