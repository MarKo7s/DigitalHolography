"""DigHolo UI widgets (PySide6 + pyqtgraph).

Subpackages:
- ``viewportInterface`` — live viewport windows
- ``settingsInterface`` — setProps property editor
"""

from .settingsInterface import DigHoloProperties, digholoDefaultSavePath
from .viewportInterface import (
    VIEWPORT_DEFAULT_SIZE,
    VIEWPORT_MODES,
    DigHoloViewport,
    DigHoloViewportView,
    display_size_for,
)

__all__ = [
    "DigHoloProperties",
    "DigHoloViewport",
    "DigHoloViewportView",
    "VIEWPORT_DEFAULT_SIZE",
    "VIEWPORT_MODES",
    "digholoDefaultSavePath",
    "display_size_for",
]
