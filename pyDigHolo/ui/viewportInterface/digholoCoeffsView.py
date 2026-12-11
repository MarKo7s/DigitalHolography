"""Standalone coefficient bars, an SNR readout, and a phase-drift hook.

No DigHolo handle. Call ``configure`` with the polarization count and
``maxMG``, then ``set_coefs`` with each vector. DigHoloViewport does that
from its update loop; a notebook can do it directly.
"""

from __future__ import annotations

import math

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import Qt
from PySide6.QtGui import QCloseEvent, QFont
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from .digholoCoeffsAnalysis import (
    DISPLAY_FLOOR_DB,
    FIBRE_DOUBLE_CLAD,
    FIBRE_GRADED_INDEX,
    CoefLengthError,
    crosstalk_db,
    combined_double_clad_spans,
    combined_graded_index_spans,
    double_clad_spans,
    frame_from_coefs,
    graded_index_spans,
    interleave_pols,
    fraction_db,
    hold_best_snr,
    intensity,
    mode_count,
    power_db,
    unit_power,
    phase_rgb,
    split_pols,
    sum_spans,
)
from .digholoPhaseDrift import PhaseDriftWindow, format_overlap

_DISPLAY_FIELD = "field"
_DISPLAY_INTENSITY = "intensity"
_DISPLAY_DB = "db"

_WHITE = (235, 235, 235)
_ACCENT = (255, 176, 46)
# Fixed axes. Fractions sum to 1, so linear never exceeds 1 and dB never
# exceeds 0. The extra room is a buffer so a full-power bar is not flush
# with the frame.
_LINEAR_Y = (0.0, 1.08)
# Headroom for the value sitting above a full-scale grouped bar.
_LINEAR_Y_LABEL = (0.0, 1.28)
_VALUE_GAP = 0.04
_DB_Y = (-DISPLAY_FLOOR_DB, 3.0)
_BAR_VALUE_COLOR = (255, 214, 120)


def _fmt_db(value: float | None) -> str:
    if value is None:
        return "—"
    if isinstance(value, float) and math.isnan(value):
        return "—"
    if math.isinf(value):
        return "-inf dB" if value < 0 else "+inf dB"
    # log10(1) is -0.0 after the SNR sign flip. Show that as 0.0 dB.
    if value == 0.0:
        return "0.0 dB"
    return f"{value:.1f} dB"


class DigHoloCoeffsView(QWidget):
    """Per-polarization coefficient bars, plus SNR for one mode group.

    ``configure(pol_count, max_mg)`` fixes the split. ``set_coefs`` accepts a
    pol-major vector or a batch and draws the last frame. The vector is copied.
    A length mismatch returns False so the caller can reconfigure.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Coefficients")
        self._pol_count = 0
        self._max_mg = 0
        self._n_modes = 0
        self._frame: np.ndarray | None = None
        self._best: list[float | None] = []
        self._restore_field = False
        self._phase_window: PhaseDriftWindow | None = None

        self._display = QComboBox()
        self._display.addItem("Field", _DISPLAY_FIELD)
        self._display.addItem("Intensity", _DISPLAY_INTENSITY)
        self._display.addItem("dB", _DISPLAY_DB)
        self._display.setToolTip(
            "Bars are a share of the plotted power, normalized to 1. "
            "Field colors by phase, intensity is white, dB is 10 log10 of the fraction. "
            "The plot title is the real total power in dB."
        )

        self._group_check = QCheckBox("Mode-grouped coeffs")
        self._group_check.setToolTip(
            "One bar per mode group instead of one bar per coefficient. "
            "Combined view: group 1 sums 2 coefficients, group 2 sums 4, and so on. "
            "Individual pols: each group sums only that polarization."
        )

        self._split_check = QCheckBox("Show individual pols")
        self._split_check.setToolTip(
            "Off: one plot, H and V interleaved so both polarizations of a mode "
            "sit next to each other. On: a separate plot for each polarization."
        )

        self._fibre = QComboBox()
        self._fibre.addItem("Graded index", FIBRE_GRADED_INDEX)
        self._fibre.addItem("Double clad", FIBRE_DOUBLE_CLAD)
        self._fibre.setToolTip(
            "Graded index groups modes as 1, 2, …, maxMG. "
            "Double clad keeps the first mode and sums the rest."
        )

        self._group_spin = QSpinBox()
        self._group_spin.setRange(1, 1)
        self._group_spin.setPrefix("group ")
        self._group_spin.setToolTip(
            "Mode group used for the SNR number. "
            "Higher SNR means more power in this group."
        )

        self._track = QCheckBox("Track best")
        self._track.setToolTip("Remember the highest SNR since reset.")
        self._reset = QPushButton("Reset")
        self._reset.setToolTip("Set the held SNR back to the current reading.")

        self._phase_track = QCheckBox("Track")
        self._phase_track.setToolTip(
            "Snap the current coefficients and plot the global overlap amplitude and phase."
        )
        self._phase_snap = QPushButton("Snap new reference")
        self._phase_snap.setEnabled(False)
        self._phase_snap.setToolTip(
            "Use the current coefficients as the overlap reference and clear the trace."
        )

        self._plots_layout = QVBoxLayout()
        self._plots_layout.setContentsMargins(0, 0, 0, 0)
        self._plots: list[pg.PlotWidget] = []
        self._bars: list[pg.BarGraphItem] = []
        self._bar_labels: list[pg.TextItem] = []
        self._range_keys: dict[int, tuple] = {}

        self._readout = QLabel("Waiting for coefficients")
        self._readout.setWordWrap(True)
        self._readout.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self._readout.setMinimumHeight(72)
        self._readout.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        font = QFont(self._readout.font())
        font.setPointSize(16)
        font.setBold(True)
        self._readout.setFont(font)

        self._overlap = QLabel("")
        self._overlap.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop)
        self._overlap.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._overlap.setFont(font)
        self._overlap.setToolTip(
            "Normalized overlap of the full coefficient vector against the snapped reference. "
            "Gradient is the wrapped phase change per second."
        )

        controls = QHBoxLayout()
        controls.addWidget(QLabel("Display"))
        controls.addWidget(self._display)
        controls.addWidget(self._group_check)
        controls.addWidget(self._split_check)
        controls.addStretch(1)

        fibre_row = QHBoxLayout()
        fibre_row.addWidget(QLabel("Fibre"))
        fibre_row.addWidget(self._fibre)
        fibre_row.addWidget(self._group_spin)
        fibre_row.addWidget(self._track)
        fibre_row.addWidget(self._reset)
        fibre_row.addStretch(1)

        coef_box = QGroupBox("Coefficients")
        coef_layout = QVBoxLayout(coef_box)
        coef_layout.addLayout(controls)
        coef_layout.addLayout(fibre_row)

        phase_box = QGroupBox("Phase drift tracker")
        phase_row = QHBoxLayout(phase_box)
        phase_row.addWidget(self._phase_track)
        phase_row.addWidget(self._phase_snap)
        phase_row.addStretch(1)

        readout_row = QHBoxLayout()
        readout_row.addWidget(self._readout, 1)
        readout_row.addWidget(self._overlap, 0)

        root = QVBoxLayout(self)
        root.addWidget(coef_box)
        root.addWidget(phase_box)
        root.addLayout(self._plots_layout, 1)
        root.addLayout(readout_row)

        self._display.currentIndexChanged.connect(self._on_display_changed)
        self._group_check.toggled.connect(self._on_group_toggled)
        self._split_check.toggled.connect(self._on_split_toggled)
        self._fibre.currentIndexChanged.connect(self._on_fibre_changed)
        self._group_spin.valueChanged.connect(self._redraw)
        self._track.toggled.connect(self._redraw)
        self._reset.clicked.connect(self._on_reset)
        self._phase_track.toggled.connect(self._on_phase_track_toggled)
        self._phase_snap.clicked.connect(self._snap_phase_reference)

        self.resize(1000, 800)

    def configure(self, pol_count: int, max_mg: int) -> None:
        """Fix the split. Mode count is ``1 + 2 + ... + maxMG``."""
        pol_count = int(pol_count)
        max_mg = int(max_mg)
        if pol_count < 1:
            raise ValueError(f"pol_count must be >= 1, got {pol_count}")
        n_modes = mode_count(max_mg)
        self._pol_count = pol_count
        self._max_mg = max_mg
        self._n_modes = n_modes
        self._split_check.setEnabled(pol_count > 1)
        if pol_count < 2 and self._split_check.isChecked():
            self._split_check.blockSignals(True)
            self._split_check.setChecked(False)
            self._split_check.blockSignals(False)
        self._frame = None
        self._best = [None] * self._plot_count()
        if len(self._plots) != self._plot_count():
            self._rebuild_plots()
        self._sync_group_range()
        self._hide_bars()
        self._readout.setText("Waiting for coefficients")
        if self._phase_window is not None:
            self._phase_window.invalidate()
        self._refresh_overlap_label()

    def set_coefs(self, coefs: np.ndarray) -> bool:
        """Copy the last frame, split it, and redraw.

        Returns False when the length is not ``pol_count * mode_count``. The
        bars are cleared either way, so a rejected frame is not left on screen.
        Other failures also clear the bars and return True: they are not a
        mode-count change, so the caller should not reconfigure.
        """
        if self._pol_count < 1 or self._n_modes < 1:
            self._readout.setText("Not configured")
            self._refresh_overlap_label()
            return True
        try:
            frame = frame_from_coefs(coefs)
            pols = split_pols(frame, self._n_modes, self._pol_count)
        except CoefLengthError as exc:
            self._reject_frame(
                f"Coefficient length {exc.got}, expected {exc.expected} "
                f"({self._pol_count} pol x {self._n_modes} modes)"
            )
            return False
        except ValueError as exc:
            self._reject_frame(str(exc))
            return True
        self._frame = pols
        if self._phase_track.isChecked() and self._phase_window is not None:
            self._phase_window.push(np.reshape(pols, -1))
        self._redraw()
        return True

    def _reject_frame(self, message: str) -> None:
        self._frame = None
        self._hide_bars()
        self._readout.setText(message)
        self._refresh_overlap_label()

    def _rebuild_plots(self) -> None:
        for plot in self._plots:
            self._plots_layout.removeWidget(plot)
            plot.deleteLater()
        self._plots = []
        self._bars = []
        self._bar_labels = []
        self._range_keys = {}
        for index in range(self._plot_count()):
            plot = pg.PlotWidget()
            plot.setMenuEnabled(False)
            view_box = plot.getViewBox()
            view_box.setMenuEnabled(False)
            view_box.disableAutoRange()
            plot.setMinimumHeight(140)
            plot.showGrid(y=True, alpha=0.25)
            plot.setTitle(self._series_name(index))
            plot.setLabel("bottom", "mode")
            plot.setLabel("left", "fraction")
            plot.setYRange(*_LINEAR_Y, padding=0.0)
            bar = pg.BarGraphItem(x=[1.0], height=[0.0], width=0.8, pen=None)
            bar.setVisible(False)
            plot.addItem(bar)
            label = pg.TextItem(anchor=(0.5, 1.0), color=_BAR_VALUE_COLOR)
            value_font = QFont()
            value_font.setPointSize(18)
            value_font.setBold(True)
            label.setFont(value_font)
            label.hide()
            plot.addItem(label, ignoreBounds=True)
            self._plots_layout.addWidget(plot)
            self._plots.append(plot)
            self._bars.append(bar)
            self._bar_labels.append(label)

    def _individual(self) -> bool:
        """Separate H and V plots. A single polarization is always one plot."""
        return self._pol_count > 1 and self._split_check.isChecked()

    def _plot_count(self) -> int:
        if self._pol_count < 1:
            return 0
        return self._pol_count if self._individual() else 1

    def _pol_name(self, index: int) -> str:
        if self._pol_count == 2:
            return ("H", "V")[index]
        return f"Pol {index + 1}"

    def _series_name(self, index: int) -> str:
        if not self._individual():
            if self._pol_count == 2:
                return "H+V"
            if self._pol_count == 1:
                return self._pol_name(0)
            return "All"
        return self._pol_name(index)

    def _shown_complex(self) -> np.ndarray:
        """Coefficients actually drawn, shape ``(n_plots, n_bars)``."""
        if self._individual():
            return self._frame
        return interleave_pols(self._frame).reshape(1, -1)

    def _spans(self) -> list[tuple[int, int]]:
        if self._n_modes < 1:
            return []
        double_clad = self._fibre.currentData() == FIBRE_DOUBLE_CLAD
        if self._individual():
            if double_clad:
                return double_clad_spans(self._n_modes)
            return graded_index_spans(self._max_mg)
        if double_clad:
            return combined_double_clad_spans(self._n_modes, self._pol_count)
        return combined_graded_index_spans(self._max_mg, self._pol_count)

    def _sync_group_range(self) -> None:
        count = max(len(self._spans()), 1)
        self._group_spin.blockSignals(True)
        self._group_spin.setRange(1, count)
        self._group_spin.blockSignals(False)

    def _selected_index(self, n_groups: int) -> int:
        if n_groups < 1:
            return 0
        return min(max(self._group_spin.value(), 1), n_groups) - 1

    def _group_powers(self) -> np.ndarray | None:
        if self._frame is None:
            return None
        spans = self._spans()
        if not spans:
            return None
        if self._individual():
            power = intensity(self._frame)
            return np.stack([sum_spans(power[index], spans) for index in range(self._pol_count)])
        power = intensity(interleave_pols(self._frame))
        return sum_spans(power, spans).reshape(1, -1)

    def _xt_rows(self, grouped: np.ndarray) -> list[tuple[float, float]]:
        chosen = self._selected_index(grouped.shape[1])
        rows = []
        for index in range(grouped.shape[0]):
            total = float(grouped[index].sum())
            rows.append(crosstalk_db(float(grouped[index, chosen]), total))
        return rows

    def _hide_bars(self) -> None:
        for index, bar in enumerate(self._bars):
            bar.setVisible(False)
            if index < len(self._bar_labels):
                self._bar_labels[index].hide()
            if index < len(self._plots):
                self._plots[index].setTitle(self._series_name(index))

    def _set_field_enabled(self, enabled: bool) -> None:
        model = self._display.model()
        item = model.item(self._display.findData(_DISPLAY_FIELD))
        if item is not None:
            item.setEnabled(enabled)

    def _on_display_changed(self) -> None:
        self._restore_field = False
        self._redraw()

    def _on_group_toggled(self, grouped: bool) -> None:
        self._set_field_enabled(not grouped)
        if grouped and self._display.currentData() == _DISPLAY_FIELD:
            self._restore_field = True
            self._display.blockSignals(True)
            self._display.setCurrentIndex(self._display.findData(_DISPLAY_INTENSITY))
            self._display.blockSignals(False)
        elif not grouped and self._restore_field:
            self._restore_field = False
            self._display.blockSignals(True)
            self._display.setCurrentIndex(self._display.findData(_DISPLAY_FIELD))
            self._display.blockSignals(False)
        self._redraw()

    def _on_split_toggled(self, _checked: bool) -> None:
        self._best = [None] * self._plot_count()
        self._rebuild_plots()
        self._sync_group_range()
        if self._frame is None:
            self._readout.setText("Waiting for coefficients")
            return
        self._redraw()

    def _on_fibre_changed(self) -> None:
        self._sync_group_range()
        self._redraw()

    def _on_reset(self) -> None:
        grouped = self._group_powers()
        if grouped is None:
            self._best = [None] * self._pol_count
        else:
            self._best = [
                None if (isinstance(snr, float) and math.isnan(snr)) else float(snr)
                for _xt, snr in self._xt_rows(grouped)
            ]
        self._redraw(update_hold=False)

    def _redraw(self, update_hold: bool = True) -> None:
        if self._frame is None or not self._bars:
            self._refresh_overlap_label()
            return
        grouped_power = self._group_powers()
        if grouped_power is None:
            self._refresh_overlap_label()
            return
        rows = self._xt_rows(grouped_power)
        if update_hold and self._track.isChecked():
            held = list(self._best) + [None] * len(rows)
            self._best = [
                hold_best_snr(held[index], snr) for index, (_xt, snr) in enumerate(rows)
            ]
        self._draw_bars(grouped_power)
        self._readout.setText(self._readout_text(rows))
        self._refresh_overlap_label()

    def _draw_bars(self, grouped_power: np.ndarray) -> None:
        grouped = self._group_check.isChecked()
        display = self._display.currentData()
        if grouped and display == _DISPLAY_FIELD:
            display = _DISPLAY_INTENSITY
        shown_c = self._shown_complex()
        raw = grouped_power if grouped else intensity(shown_c)
        fractions, totals = unit_power(raw)
        is_db = display == _DISPLAY_DB
        show_value = grouped and display == _DISPLAY_INTENSITY
        heights = fraction_db(fractions) if is_db else fractions
        x_label = "mode group" if grouped else "mode"
        y_label = "dB" if is_db else "fraction"
        chosen = self._selected_index(grouped_power.shape[1])
        for index, bar in enumerate(self._bars):
            values = np.asarray(heights[index], dtype=np.float64)
            x = np.arange(1, values.size + 1, dtype=np.float64)
            brushes = self._brushes(shown_c[index], display, grouped, values.size, chosen)
            plot = self._plots[index]
            plot.setTitle(f"{self._series_name(index)}    {_fmt_db(power_db(float(totals[index])))}")
            plot.setLabel("bottom", x_label)
            plot.setLabel("left", y_label)
            self._set_x_ticks(plot, int(values.size))
            self._apply_fixed_range(plot, index, int(values.size), is_db, show_value)
            self._place_bar_value(index, chosen if show_value else -1, fractions[index])
            if is_db:
                self._draw_db_bars(bar, x, values, brushes)
            else:
                self._draw_linear_bars(bar, x, values, brushes)

    def _brushes(
        self,
        coefs_row: np.ndarray,
        display: str,
        grouped: bool,
        count: int,
        chosen: int,
    ) -> list:
        if display == _DISPLAY_FIELD and not grouped:
            rgb = phase_rgb(coefs_row)
            return [pg.mkBrush(int(red), int(green), int(blue)) for red, green, blue in rgb]
        white = pg.mkBrush(*_WHITE)
        accent = pg.mkBrush(*_ACCENT)
        if not grouped:
            return [white] * count
        return [accent if index == chosen else white for index in range(count)]

    def _place_bar_value(self, index: int, chosen: int, fractions_row: np.ndarray) -> None:
        """Big fraction just above the highlighted group bar. Hidden otherwise."""
        label = self._bar_labels[index]
        row = np.asarray(fractions_row, dtype=np.float64).reshape(-1)
        if chosen < 0 or chosen >= int(row.size):
            label.hide()
            return
        value = float(row[chosen])
        if not math.isfinite(value):
            label.hide()
            return
        label.setText(f"{value:.3f}")
        label.setPos(float(chosen + 1), value + _VALUE_GAP)
        label.show()

    def _apply_fixed_range(
        self,
        plot,
        pol_index: int,
        count: int,
        is_db: bool,
        show_value: bool,
    ) -> None:
        """Set the axis once per bar-count and scale. Later frames do not move it."""
        key = (count, is_db, show_value)
        if self._range_keys.get(pol_index) == key:
            return
        self._range_keys[pol_index] = key
        if is_db:
            y0, y1 = _DB_Y
        elif show_value:
            y0, y1 = _LINEAR_Y_LABEL
        else:
            y0, y1 = _LINEAR_Y
        plot.setYRange(y0, y1, padding=0.0)
        plot.setXRange(0.4, float(count) + 0.6, padding=0.0)
        plot.getViewBox().disableAutoRange()

    def _draw_linear_bars(self, bar, x, values, brushes) -> None:
        # y0 must be cleared: a previous dB frame stores a non-zero baseline.
        bar.setOpts(x=x, y0=0.0, height=values, width=0.8, brushes=brushes, pen=None)
        bar.setVisible(True)

    def _draw_db_bars(self, bar, x, values, brushes) -> None:
        """Draw dB upward from the fixed -60 dB floor. 0 dB is the whole power."""
        baseline = -DISPLAY_FLOOR_DB
        drawn = np.maximum(values - baseline, 0.0)
        bar.setOpts(x=x, y0=baseline, height=drawn, width=0.8, brushes=brushes, pen=None)
        bar.setVisible(True)

    def _set_x_ticks(self, plot: pg.PlotWidget, count: int) -> None:
        axis = plot.getAxis("bottom")
        if 0 < count <= 16:
            axis.setTicks([[(float(i), str(i)) for i in range(1, count + 1)], []])
        else:
            axis.setTicks(None)

    def _readout_text(self, rows: list[tuple[float, float]]) -> str:
        group = self._group_spin.value()
        show_best = self._track.isChecked()
        lines = []
        best = list(self._best) + [None] * len(rows)
        for index, (_xt, snr) in enumerate(rows):
            line = (
                f"{self._series_name(index)}   group {group}"
                f"    SNR  {_fmt_db(snr)}"
            )
            if show_best:
                line += f"    best  {_fmt_db(best[index])}"
            lines.append(line)
        return "\n".join(lines)

    def _current_vector(self) -> np.ndarray | None:
        """Pol-major copy of the frame on screen, or None before the first frame."""
        if self._frame is None:
            return None
        return np.array(self._frame, dtype=np.complex128, copy=True).reshape(-1)

    def _refresh_overlap_label(self) -> None:
        if not self._phase_track.isChecked() or self._phase_window is None:
            self._overlap.setText("")
            return
        self._overlap.setText(format_overlap(self._phase_window.metrics()))

    def _on_phase_track_toggled(self, checked: bool) -> None:
        self._phase_snap.setEnabled(checked)
        if checked:
            self._open_phase_window()
        else:
            self._close_phase_window()
        self._refresh_overlap_label()

    def _open_phase_window(self) -> None:
        if self._phase_window is None:
            self._phase_window = PhaseDriftWindow()
            self._phase_window.closed.connect(self._on_phase_window_closed)
            self._phase_window.snap_requested.connect(self._snap_phase_reference)
        self._snap_phase_reference()
        self._phase_window.show()
        self._phase_window.raise_()

    def _close_phase_window(self) -> None:
        if self._phase_window is None:
            return
        self._phase_window.close_from_owner()

    def _on_phase_window_closed(self) -> None:
        if not self._phase_track.isChecked():
            return
        self._phase_track.blockSignals(True)
        self._phase_track.setChecked(False)
        self._phase_track.blockSignals(False)
        self._phase_snap.setEnabled(False)
        self._refresh_overlap_label()

    def _snap_phase_reference(self) -> None:
        if self._phase_window is None:
            return
        vector = self._current_vector()
        if vector is None:
            self._phase_window.arm()
        else:
            self._phase_window.snap(vector)
        self._refresh_overlap_label()

    def hideEvent(self, event) -> None:  # noqa: N802
        super().hideEvent(event)
        track = getattr(self, "_phase_track", None)
        if track is not None and track.isChecked():
            track.setChecked(False)

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        self._close_phase_window()
        super().closeEvent(event)
