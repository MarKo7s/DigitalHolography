"""DigHolo UI widgets (PySide6 + pyqtgraph).

Subpackages:
- ``viewportInterface`` — live viewport windows
- ``settingsInterface`` — setProps property editor
"""

from .settingsInterface import DigHoloProperties, digholoDefaultSavePath
from .viewportInterface import (
    VIEWPORT_DEFAULT_SIZE,
    VIEWPORT_MODES,
    CarrierModulationEfficiencyWindow,
    DigHoloCoeffsView,
    DigHoloViewport,
    DigHoloViewportView,
    compute_efficiency,
    display_size_for,
)

__all__ = [
    "CarrierModulationEfficiencyWindow",
    "DigHoloCoeffsView",
    "DigHoloProperties",
    "DigHoloViewport",
    "DigHoloViewportView",
    "VIEWPORT_DEFAULT_SIZE",
    "VIEWPORT_MODES",
    "compute_efficiency",
    "digholoDefaultSavePath",
    "display_size_for",
]
