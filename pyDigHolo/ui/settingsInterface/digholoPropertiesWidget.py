"""Floating DigHolo setProps editor (GroupBoxes + JSON load/save + remote poll).

The DLL / ``setProps`` keep SI units (metres, etc.). This UI shows friendlier
units (µm / nm / deg) and converts on read/write.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QCloseEvent, QGuiApplication
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ...app_settings import properties_dir

if TYPE_CHECKING:
    from ...digholoObject import DigHolo

_READONLY_KEYS = frozenset({"batchCount", "AvgCount", "FrameWidth", "FrameHeight"})

# UI display scale: setProps_value * scale = widget value (1.0 = same as DLL).
_UI_SCALE: dict[str, float] = {
    "PixelSize": 1e6,  # m → µm
    "Wavelength": 1e9,  # m → nm
    "BeamCentreXPolH": 1e6,  # m → µm
    "BeamCentreXPolV": 1e6,
    "BeamCentreYPolH": 1e6,
    "BeamCentreYPolV": 1e6,
    "BasisWaistPolH": 1e6,  # m → µm
    "BasisWaistPolV": 1e6,
    "XTiltPolH": 1.0,  # degrees
    "XTiltPolV": 1.0,
    "YTiltPolH": 1.0,
    "YTiltPolV": 1.0,
}

_BASIS_TYPES = (
    (0, "HG"),
    (1, "LG"),
    (2, "custom"),
)

_RESOLUTION_MODES = (
    (0, "full"),
    (1, "Fourier-window native"),
)


def digholoDefaultSavePath() -> Path:
    """``%PROGRAMDATA%/LAB/algorithms/DigitalHolography/properties``."""
    return properties_dir()


def _ensure_settings_dir() -> Path:
    path = digholoDefaultSavePath()
    path.mkdir(parents=True, exist_ok=True)
    return path


def _to_ui(key: str, value: Any) -> float:
    return float(value) * _UI_SCALE.get(key, 1.0)


def _from_ui(key: str, value: float) -> float:
    scale = _UI_SCALE.get(key, 1.0)
    return float(value) / scale if scale else float(value)


def _float_spin(
    lo: float,
    hi: float,
    decimals: int = 1,
    step: float = 0.1,
) -> QDoubleSpinBox:
    box = QDoubleSpinBox()
    box.setRange(lo, hi)
    box.setDecimals(decimals)
    box.setSingleStep(step)
    box.setKeyboardTracking(False)
    return box


def _int_spin(lo: int, hi: int) -> QSpinBox:
    box = QSpinBox()
    box.setRange(lo, hi)
    box.setKeyboardTracking(False)
    return box


class DigHoloProperties(QWidget):
    """Edit DigHolo properties via ``setProps`` / ``getProps``.

    Takes an already-initialized ``DigHolo``. Optional ``remote()`` polling
    syncs the form when another thread mutates the object.
    """

    def __init__(self, dh: DigHolo, parent: QWidget | None = None) -> None:
        super().__init__(parent, Qt.WindowType.Window)
        self.dh = dh
        self._widgets: dict[str, QWidget] = {}
        self._syncing = False
        self._interface_disabled = False
        self._last_props: dict[str, Any] = {}
        self._backup_props: dict[str, Any] | None = None
        self._custom_visible = False
        self._tabs: QTabWidget | None = None
        self._reload_btn: QPushButton | None = None

        self.setWindowTitle("DigHolo Properties")
        self.setWindowFlags(
            Qt.WindowType.Window
            | Qt.WindowType.WindowCloseButtonHint
            | Qt.WindowType.WindowMinimizeButtonHint
        )

        root = QVBoxLayout(self)

        top = QHBoxLayout()
        save_box = QGroupBox("Save")
        save_row = QHBoxLayout(save_box)
        load_btn = QPushButton("Load…")
        load_btn.setToolTip("Load properties JSON into DigHolo via load_properties_from_json.")
        load_btn.clicked.connect(self._on_load)
        save_btn = QPushButton("Save…")
        save_btn.setToolTip("Save DigHolo properties JSON via save_properties_to_json.")
        save_btn.clicked.connect(self._on_save)
        save_row.addWidget(save_btn)
        save_row.addWidget(load_btn)

        backup_box = QGroupBox("Backup")
        backup_row = QHBoxLayout(backup_box)
        backup_btn = QPushButton("Backup")
        backup_btn.setToolTip("Store an in-memory snapshot of current DigHolo properties.")
        backup_btn.clicked.connect(self._on_backup)
        restore_btn = QPushButton("Restore")
        restore_btn.setToolTip("Restore DigHolo properties from the last Backup snapshot.")
        restore_btn.setEnabled(False)
        restore_btn.clicked.connect(self._on_restore)
        backup_row.addWidget(backup_btn)
        backup_row.addWidget(restore_btn)

        top.addWidget(save_box)
        top.addWidget(backup_box)
        root.addLayout(top)
        self._load_btn = load_btn
        self._save_btn = save_btn
        self._backup_btn = backup_btn
        self._restore_btn = restore_btn

        self._native_host = QWidget()
        native_layout = QVBoxLayout(self._native_host)
        native_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self._build_source_batch(native_layout)
        self._build_fourier(native_layout)
        self._build_modal(native_layout)
        self._build_autoalign(native_layout)
        self._build_reference(native_layout)
        self._build_misc(native_layout)
        native_layout.addStretch(1)

        self._custom_host = QWidget()
        custom_layout = QVBoxLayout(self._custom_host)
        custom_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self._build_custom(custom_layout)
        self._park(self._custom_host)

        scroll = self._make_scroll(self._native_host)
        root.addWidget(scroll)
        self._body = scroll
        self._form_host = self._native_host

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._poll)

        self.refresh_from_dh()
        self._fit_window_height()

    # --- public API ---------------------------------------------------------

    def remote(
        self,
        active: bool = False,
        polling_rate_ms: int = 500,
        disable_interface: bool = False,
    ) -> None:
        """Poll ``getProps`` when another thread may mutate DigHolo.

        ``disable_interface`` greys out property editors (Save/Load/Backup stay enabled).
        """
        rate = max(int(polling_rate_ms), 50)
        self._timer.setInterval(rate)
        self._set_interface_disabled(bool(disable_interface))
        if active:
            if not self._timer.isActive():
                self._timer.start()
            self._poll()
        else:
            self._timer.stop()

    def refresh_from_dh(self) -> None:
        """Pull ``getProps`` into the form (signals blocked)."""
        props = self.dh.getProps()
        self._apply_props_to_widgets(props)
        self._last_props = dict(props)

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        self._timer.stop()
        super().closeEvent(event)

    # --- group builders -----------------------------------------------------

    def _add_group(self, parent: QVBoxLayout, title: str) -> QFormLayout:
        box = QGroupBox(title)
        form = QFormLayout(box)
        parent.addWidget(box)
        return form

    def _register(self, key: str, widget: QWidget, form: QFormLayout, label: str) -> None:
        self._widgets[key] = widget
        if key in _READONLY_KEYS:
            widget.setEnabled(False)
        form.addRow(label, widget)
        self._connect_widget(key, widget)

    def _build_source_batch(self, parent: QVBoxLayout) -> None:
        form = self._add_group(parent, "Source / batch")
        self._register("PixelSize", _float_spin(0.1, 1e6), form, "PixelSize (µm)")
        self._register("Wavelength", _float_spin(0.1, 1e6), form, "Wavelength (nm)")
        self._register("WavelengthCount", _int_spin(1, 4096), form, "WavelengthCount")
        self._register("FrameWidth", _int_spin(16, 16384), form, "FrameWidth")
        self._register("FrameHeight", _int_spin(16, 16384), form, "FrameHeight")
        self._register("polCount", _int_spin(1, 2), form, "polCount")
        self._register("batchCount", _int_spin(1, 1_000_000), form, "batchCount")
        self._register("AvgCount", _int_spin(0, 1_000_000), form, "AvgCount")

    def _build_fourier(self, parent: QVBoxLayout) -> None:
        form = self._add_group(parent, "Fourier window")
        self._register("fftWindowSizeX", _int_spin(16, 16384), form, "fftWindowSizeX")
        self._register("fftWindowSizeY", _int_spin(16, 16384), form, "fftWindowSizeY")
        self._register("FFTRadius", _float_spin(0.0, 2.0), form, "FFTRadius")
        for key in (
            "BeamCentreXPolH",
            "BeamCentreXPolV",
            "BeamCentreYPolH",
            "BeamCentreYPolV",
        ):
            self._register(key, _float_spin(-1e6, 1e6, step=10.0), form, f"{key} (µm)")
        for key in ("XTiltPolH", "XTiltPolV", "YTiltPolH", "YTiltPolV"):
            self._register(
                key,
                _float_spin(-360.0, 360.0, decimals=2, step=0.01),
                form,
                f"{key} (deg)",
            )
        for key in ("DefocusPolH", "DefocusPolV"):
            self._register(
                key,
                _float_spin(-1e5, 1e5, decimals=2, step=0.01),
                form,
                f"{key} (D)",
            )

        res = QComboBox()
        for value, name in _RESOLUTION_MODES:
            res.addItem(name, value)
        self._register("resolutionMode", res, form, "resolutionMode")

    def _build_modal(self, parent: QVBoxLayout) -> None:
        form = self._add_group(parent, "Modal basis")
        basis = QComboBox()
        for value, name in _BASIS_TYPES:
            basis.addItem(name, value)
        self._register("basisType", basis, form, "basisType")
        self._register("maxMG", _int_spin(0, 512), form, "maxMG")
        for key in ("BasisWaistPolH", "BasisWaistPolV"):
            self._register(key, _float_spin(0.0, 1e6, step=10.0), form, f"{key} (µm)")

        goal = QComboBox()
        for member in self.dh.metricsenum:
            goal.addItem(member.name, int(member.value))
        self._register("goalIdx", goal, form, "goalIdx")

    def _build_autoalign(self, parent: QVBoxLayout) -> None:
        form = self._add_group(parent, "Auto-align flags")
        for key in (
            "AutoAlignBeamCentre",
            "AutoAlignDefocus",
            "AutoAlignTilt",
            "AutoAlignBasisWaist",
            "AutoAlignFourierWindowRadius",
        ):
            cb = QCheckBox()
            self._register(key, cb, form, key)

    def _build_reference(self, parent: QVBoxLayout) -> None:
        form = self._add_group(parent, "Reference")
        cb = QCheckBox()
        cb.setToolTip("Enable the reference calibration field. Does not rebuild the frame.")
        self._register("referenceField", cb, form, "referenceField")

    def _build_custom(self, parent: QVBoxLayout) -> None:
        form = self._add_group(parent, "Spherical aberration")
        for key in ("SphericalAH", "SphericalAV"):
            self._register(
                key,
                _float_spin(-20.0, 20.0, decimals=3, step=0.1),
                form,
                f"{key} (rad)",
            )
        btn = QPushButton("Reload reference field")
        btn.setToolTip(
            "Build the reference frame from the current properties and upload it. "
            "Does not change the enable bit."
        )
        btn.clicked.connect(self._on_reload_reference)
        parent.addWidget(btn)
        parent.addStretch(1)
        self._reload_btn = btn

    def _build_misc(self, parent: QVBoxLayout) -> None:
        form = self._add_group(parent, "Misc")
        self._register("verbosity", _int_spin(0, 10), form, "verbosity")

    def _make_scroll(self, host: QWidget) -> QScrollArea:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(host)
        return scroll

    def _park(self, host: QWidget) -> None:
        """Keep a form host parented and hidden so Qt does not open it as a window."""
        host.hide()
        host.setParent(self)

    def _set_custom_tab(self, show: bool) -> None:
        """Show Native | Custom tabs only when a loaded file contains referenceField."""
        if show == self._custom_visible:
            return
        self._custom_visible = show
        root = self.layout()
        old = self._body
        root.removeWidget(old)

        if show:
            if isinstance(old, QScrollArea):
                old.takeWidget()
            tabs = QTabWidget()
            tabs.addTab(self._make_scroll(self._native_host), "Native")
            tabs.addTab(self._make_scroll(self._custom_host), "Custom")
            self._tabs = tabs
            self._body = tabs
        else:
            if self._tabs is not None:
                for index in (0, 1):
                    page = self._tabs.widget(index)
                    if isinstance(page, QScrollArea):
                        page.takeWidget()
            self._park(self._custom_host)
            self._tabs = None
            self._body = self._make_scroll(self._native_host)

        old.hide()
        old.setParent(None)
        old.deleteLater()
        root.addWidget(self._body)
        self._fit_window_height()

    def _on_reload_reference(self) -> None:
        self.dh.reload_referenceField_fromProps()

    def _fit_window_height(self) -> None:
        """Open tall enough that the property groups are exposed; keep width ~380."""
        self._form_host.adjustSize()
        hint_h = self._form_host.sizeHint().height()
        chrome = 160 if self._custom_visible else 120  # Save/Backup row, tab bar, margins
        target_h = hint_h + chrome
        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry().height()
            target_h = min(target_h, int(avail * 0.95))
        self.resize(380, max(target_h, 720))

    # --- widget ↔ DigHolo ---------------------------------------------------

    def _connect_widget(self, key: str, widget: QWidget) -> None:
        if isinstance(widget, QDoubleSpinBox):
            widget.valueChanged.connect(lambda v, k=key: self._on_float_changed(k, float(v)))
        elif isinstance(widget, QSpinBox):
            widget.valueChanged.connect(lambda v, k=key: self._on_value_changed(k, int(v)))
        elif isinstance(widget, QComboBox):
            widget.currentIndexChanged.connect(lambda _i, k=key, w=widget: self._on_combo(k, w))
        elif isinstance(widget, QCheckBox):
            widget.toggled.connect(lambda checked, k=key: self._on_value_changed(k, int(checked)))

    def _on_combo(self, key: str, widget: QComboBox) -> None:
        if self._syncing:
            return
        data = widget.currentData()
        if data is not None:
            self._on_value_changed(key, int(data))

    def _on_float_changed(self, key: str, ui_value: float) -> None:
        if self._syncing or key in _READONLY_KEYS:
            return
        value = _from_ui(key, ui_value)
        self.dh.setProps(**{key: value})
        self._last_props[key] = value

    def _on_value_changed(self, key: str, value: Any) -> None:
        if self._syncing or key in _READONLY_KEYS:
            return
        self.dh.setProps(**{key: value})
        self._last_props[key] = value

    def _apply_props_to_widgets(self, props: dict[str, Any]) -> None:
        self._syncing = True
        try:
            for key, widget in self._widgets.items():
                if key not in props:
                    continue
                value = props[key]
                if isinstance(widget, QDoubleSpinBox):
                    widget.setValue(_to_ui(key, value))
                elif isinstance(widget, QSpinBox):
                    widget.setValue(int(value))
                elif isinstance(widget, QComboBox):
                    idx = widget.findData(int(value))
                    if idx >= 0:
                        widget.setCurrentIndex(idx)
                elif isinstance(widget, QCheckBox):
                    widget.setChecked(bool(int(value)))
        finally:
            self._syncing = False

    def _props_differ(self, props: dict[str, Any]) -> bool:
        for key in self._widgets:
            if key not in props:
                continue
            old = self._last_props.get(key)
            new = props[key]
            if isinstance(new, float) or isinstance(old, float):
                try:
                    if abs(float(new) - float(old if old is not None else new)) > 1e-15:
                        return True
                except (TypeError, ValueError):
                    if new != old:
                        return True
            elif int(new) != int(old if old is not None else new):
                return True
        return False

    def _poll(self) -> None:
        props = self.dh.getProps()
        if self._props_differ(props):
            self._apply_props_to_widgets(props)
            self._last_props = dict(props)

    def _set_interface_disabled(self, disabled: bool) -> None:
        self._interface_disabled = disabled
        for key, widget in self._widgets.items():
            if key in _READONLY_KEYS:
                widget.setEnabled(False)
            else:
                widget.setEnabled(not disabled)
        if self._reload_btn is not None:
            self._reload_btn.setEnabled(not disabled)

    # --- JSON / backup ------------------------------------------------------

    def _on_load(self) -> None:
        directory = str(_ensure_settings_dir())
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Load DigHolo properties",
            directory,
            "JSON (*.json);;All files (*)",
        )
        if not path:
            return
        with open(path, "r", encoding="utf-8") as handle:
            raw = json.load(handle)
        show_custom = isinstance(raw, dict) and "referenceField" in raw
        self.dh.load_properties_from_json(path, print_it=False)
        self._set_custom_tab(show_custom)
        self.refresh_from_dh()

    def _on_save(self) -> None:
        directory = str(_ensure_settings_dir())
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Save DigHolo properties",
            str(Path(directory) / "digholo_props.json"),
            "JSON (*.json);;All files (*)",
        )
        if not path:
            return
        self.dh.save_properties_to_json(path, print_it=False)
        self.refresh_from_dh()

    def _on_backup(self) -> None:
        self._backup_props = copy.deepcopy(self.dh.getProps())
        self._restore_btn.setEnabled(True)

    def _on_restore(self) -> None:
        if not self._backup_props:
            return
        self.dh.setProps(**copy.deepcopy(self._backup_props))
        self.refresh_from_dh()
