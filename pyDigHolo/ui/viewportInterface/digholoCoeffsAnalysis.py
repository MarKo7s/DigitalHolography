"""Coefficient intensity, phase color, and crosstalk. No Qt.

Mode count is the triangular sum ``1 + 2 + ... + maxMG``. Polarizations are
packed end to end: all modes of the first polarization, then the next.
Group power is an incoherent sum of intensities. Crosstalk is never taken
from the display-floored dB values.
"""

from __future__ import annotations

import math

import numpy as np

from ...digholoUtilities import mode_idx

DISPLAY_FLOOR_DB = 60.0

FIBRE_GRADED_INDEX = "graded_index"
FIBRE_DOUBLE_CLAD = "double_clad"


class CoefLengthError(ValueError):
    """Vector length does not match ``pol_count * mode_count``."""

    def __init__(self, got: int, expected: int) -> None:
        self.got = int(got)
        self.expected = int(expected)
        super().__init__(
            f"coefficient length {self.got}, expected {self.expected}"
        )


def mode_count(max_mg: int) -> int:
    """Modes per polarization: ``maxMG * (maxMG + 1) / 2``."""
    groups = int(max_mg)
    if groups < 1:
        raise ValueError(f"maxMG must be >= 1, got {groups}")
    return int(mode_idx(groups))


def frame_from_coefs(coefs: np.ndarray) -> np.ndarray:
    """Own a 1d complex copy of the last frame.

    Accepts a vector ``(pol_count * mode_count,)`` or a batch
    ``(batch, pol_count * mode_count)``. The copy is required because a
    DigHolo buffer is overwritten on the next process.
    """
    arr = np.asarray(coefs)
    if arr.ndim == 2:
        if arr.shape[0] == 0:
            raise ValueError("coefficient batch is empty")
        arr = arr[-1]
    elif arr.ndim != 1:
        raise ValueError(
            f"expected a coefficient vector or a batch, got shape {getattr(arr, 'shape', None)}"
        )
    if arr.size == 0:
        return np.zeros(0, dtype=np.complex128)
    return np.array(arr, dtype=np.complex128, copy=True)


def split_pols(frame: np.ndarray, n_modes: int, pol_count: int) -> np.ndarray:
    """Return ``(pol_count, n_modes)`` from a pol-major vector."""
    n_modes = int(n_modes)
    pol_count = int(pol_count)
    expected = n_modes * pol_count
    frame = np.asarray(frame)
    if int(frame.size) != expected:
        raise CoefLengthError(int(frame.size), expected)
    return np.reshape(frame, (pol_count, n_modes))


def intensity(coefs: np.ndarray) -> np.ndarray:
    """``|c|**2`` as float64."""
    return np.abs(np.asarray(coefs)) ** 2


def intensity_db(power: np.ndarray, floor_db: float = DISPLAY_FLOOR_DB) -> np.ndarray:
    """``10 log10`` of intensity, floored for display only.

    Each row is floored at ``floor_db`` below that row's peak so one exact
    zero cannot stretch the axis. Do not feed this result into crosstalk.
    """
    power = np.asarray(power, dtype=np.float64)
    if power.size == 0:
        return power.copy()
    peak = np.max(power, axis=-1, keepdims=True)
    relative_floor = np.where(peak > 0.0, peak * 10.0 ** (-float(floor_db) / 10.0), 0.0)
    safe = np.maximum(power, np.maximum(relative_floor, 1e-30))
    return 10.0 * np.log10(safe)


def unit_power(power: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Split each row into fractions that sum to 1, and the raw row totals.

    The fractions are what the bars draw, so the axis can stay fixed. The
    totals stay in linear intensity for the title and are not normalized.
    A row with no power becomes all zeros and a total of 0.
    """
    power = np.asarray(power, dtype=np.float64)
    totals = np.sum(power, axis=-1, keepdims=True)
    fractions = np.zeros_like(power)
    np.divide(power, totals, out=fractions, where=totals > 0.0)
    squeezed = np.squeeze(totals, axis=-1)
    if power.ndim == 1:
        return fractions, np.array(float(squeezed))
    return fractions, np.asarray(squeezed, dtype=np.float64)


def power_db(total: float) -> float:
    """``10 log10`` of a raw power total. Zero power is ``-inf``."""
    total = float(total)
    if not math.isfinite(total) or total < 0.0:
        return float("nan")
    if total == 0.0:
        return float("-inf")
    return 10.0 * math.log10(total)


def fraction_db(fractions: np.ndarray, floor_db: float = DISPLAY_FLOOR_DB) -> np.ndarray:
    """``10 log10`` of a unit-power fraction, floored at ``-floor_db``.

    0 dB means the whole polarization is in that bin. The floor is fixed,
    not relative to the peak bin, so the axis does not have to move.
    """
    fractions = np.asarray(fractions, dtype=np.float64)
    if fractions.size == 0:
        return fractions.copy()
    floor = 10.0 ** (-float(floor_db) / 10.0)
    return 10.0 * np.log10(np.maximum(fractions, floor))


def phase_rgb(coefs: np.ndarray) -> np.ndarray:
    """``uint8`` RGB, hue = phase, saturation = 1, value = 1.

    Hue matches ``complex_to_rgb``: ``(angle + pi) / (2 pi)``. Value stays 1
    because the bar height already carries the intensity. Dimming by
    amplitude would hide the phase of a weak mode.
    """
    hue = np.mod((np.angle(np.asarray(coefs)) + np.pi) / (2.0 * np.pi), 1.0)
    h6 = hue * 6.0
    sector = np.floor(h6).astype(np.intp) % 6
    frac = h6 - np.floor(h6)
    zero = np.zeros_like(frac)
    one = np.ones_like(frac)
    red = np.choose(sector, [one, 1.0 - frac, zero, zero, frac, one])
    green = np.choose(sector, [frac, one, one, 1.0 - frac, zero, zero])
    blue = np.choose(sector, [zero, zero, frac, one, one, 1.0 - frac])
    rgb = np.stack((red, green, blue), axis=-1)
    return np.clip(np.round(rgb * 255.0), 0, 255).astype(np.uint8)


def interleave_pols(pols: np.ndarray) -> np.ndarray:
    """Reorder ``(pol_count, n_modes)`` into mode-major order.

    For two polarizations, ``out[::2]`` is H and ``out[1::2]`` is V, so a
    mode launched in both polarizations occupies two neighbouring samples.
    """
    ordered = np.swapaxes(np.asarray(pols), 0, 1)  # (n_modes, pol_count)
    return np.ascontiguousarray(ordered).reshape(-1)


def graded_index_spans(max_mg: int) -> list[tuple[int, int]]:
    """Half-open mode slices for groups 1..maxMG, sizes 1, 2, ..., maxMG."""
    spans: list[tuple[int, int]] = []
    start = 0
    for group in range(1, int(max_mg) + 1):
        end = int(mode_idx(group))
        spans.append((start, end))
        start = end
    return spans


def double_clad_spans(n_modes: int) -> list[tuple[int, int]]:
    """Group 1 is the first mode. Group 2 is every mode after it."""
    n_modes = int(n_modes)
    if n_modes <= 1:
        return [(0, max(n_modes, 0))]
    return [(0, 1), (1, n_modes)]


def combined_graded_index_spans(max_mg: int, pol_count: int) -> list[tuple[int, int]]:
    """Graded-index slices on an interleaved vector.

    Group *g* holds both polarizations of its spatial modes, so its length
    is ``g * pol_count`` (2, 4, 6, … when there are two polarizations).
    """
    pol_count = int(pol_count)
    spans: list[tuple[int, int]] = []
    for group in range(1, int(max_mg) + 1):
        start = int(mode_idx(group - 1)) * pol_count
        end = int(mode_idx(group)) * pol_count
        spans.append((start, end))
    return spans


def combined_double_clad_spans(n_modes: int, pol_count: int) -> list[tuple[int, int]]:
    """Group 1 is the first spatial mode, both polarizations. Group 2 is the rest."""
    n_modes = int(n_modes)
    pol_count = int(pol_count)
    if n_modes <= 1:
        return [(0, max(n_modes, 0) * pol_count)]
    return [(0, pol_count), (pol_count, n_modes * pol_count)]


def sum_spans(power: np.ndarray, spans: list[tuple[int, int]]) -> np.ndarray:
    """Incoherent group power: sum of ``|c|**2`` inside each span."""
    power = np.asarray(power, dtype=np.float64).reshape(-1)
    return np.fromiter(
        (float(power[start:end].sum()) for start, end in spans),
        dtype=np.float64,
        count=len(spans),
    )


def crosstalk_db(group_power: float, total_power: float) -> tuple[float, float]:
    """``(XT dB, SNR dB)`` for one group.

    ``XT = 10 log10(P_rest / P_group)``. More negative means the power is in
    the selected group. ``SNR = -XT``. Both are NaN when there is no power,
    and infinities when one side is exactly zero.
    """
    group_power = float(group_power)
    total_power = float(total_power)
    if group_power < 0.0:
        group_power = 0.0
    rest = total_power - group_power
    tolerance = 1e-12 * max(abs(total_power), 1.0)
    if abs(rest) <= tolerance:
        rest = 0.0
    if group_power == 0.0 and rest == 0.0:
        return (float("nan"), float("nan"))
    if group_power == 0.0:
        return (float("inf"), float("-inf"))
    if rest == 0.0:
        return (float("-inf"), float("inf"))
    xt = 10.0 * math.log10(rest / group_power)
    return (xt, -xt)


def hold_best_snr(held: float | None, current: float) -> float | None:
    """Keep the highest SNR.

    ``-inf`` (no power in the group) and NaN are ignored so the hold cannot
    latch onto an empty reading. ``+inf`` means all of the power is in the
    group and is kept.
    """
    if isinstance(current, float) and math.isnan(current):
        return held
    try:
        value = float(current)
    except (TypeError, ValueError):
        return held
    if math.isnan(value) or value == float("-inf"):
        return held
    if held is None or value > held:
        return value
    return held
