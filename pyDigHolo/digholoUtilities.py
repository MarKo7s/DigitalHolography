import numpy as np
from numpy import *
from numpy.linalg import svd

_DIGHOLO_DIM_QUANTUM = 16


def snap_dim_multiple_of_16(value: int) -> int:
    """Round *down* to a multiple of 16 (digHolo FFT constraint)."""
    value = int(value)
    snapped = value - (value % _DIGHOLO_DIM_QUANTUM)
    if snapped <= 0:
        raise ValueError(
            f"Frame dimension {value} is too small; need at least {_DIGHOLO_DIM_QUANTUM} "
            f"(digHolo requires multiples of {_DIGHOLO_DIM_QUANTUM})."
        )
    return snapped


def snap_hw_multiple_of_16(height: int, width: int) -> tuple[int, int]:
    return snap_dim_multiple_of_16(height), snap_dim_multiple_of_16(width)


def crop_frames_to_multiple_of_16(frames: np.ndarray) -> np.ndarray:
    """Crop trailing rows/cols so H and W are multiples of 16 (keeps top-left)."""
    if frames.ndim < 2:
        raise ValueError(f"Expected at least HxW, got shape {frames.shape}")
    h, w = int(frames.shape[-2]), int(frames.shape[-1])
    h2, w2 = snap_hw_multiple_of_16(h, w)
    if h2 == h and w2 == w:
        return frames
    return np.ascontiguousarray(frames[..., :h2, :w2])


def interleave_complex64_to_float32(matrix: np.ndarray) -> np.ndarray:
    """Convert a complex64 matrix to a float32 array with interleaved [real, imag]"""
    interleaved = np.empty((matrix.shape[0], matrix.shape[1] * 2), dtype=np.float32)
    interleaved[:, 0::2] = matrix.real
    interleaved[:, 1::2] = matrix.imag
    return interleaved


def mode_group(mode_idx):
    # Solve n(n+1)/2 = total_modes → n = floor((-1 + sqrt(1 + 8 * total_modes)) / 2)
    return np.floor((-1 + np.sqrt(1 + 8 * mode_idx)) / 2).astype(int)


def mode_idx(mg):
    return mg * (mg + 1) // 2


def calc_crosstalk(pol_coeffs, return_in_db=False):
    """
    Coeffs can be shape (1, N), (N,) or shape (P, N) or (B, N) or shape (B, P, N) (batch).
    Args:
        pol_coeffs: complex coeffs of mode fields for one polarisation
    Returns:
        dict of params, each param is dim=1 if P=1/0 else dim=2 for both pols
    """
    pol_coeffs = np.squeeze(pol_coeffs)  # handles shape (1, N)
    batch1pol = (pol_coeffs.ndim == 2 and pol_coeffs.shape[0] > 2)
    only1pol = pol_coeffs.ndim == 1 or batch1pol

    if pol_coeffs.ndim < 3 or (pol_coeffs.ndim == 3 and pol_coeffs.shape[1] == 2):
        abs_norm_coeffs = np.abs(pol_coeffs) ** 2  # use factor of two?
        if pol_coeffs.ndim == 3 or batch1pol:
            # in case of multiple fields
            abs_norm_coeffs = np.mean(abs_norm_coeffs, axis=0)

        if only1pol:
            abs_norm_coeffs /= np.sum(abs_norm_coeffs)
        else:  # norm along both pols separately
            abs_norm_coeffs /= np.sum(abs_norm_coeffs, axis=1, keepdims=True)

    else:
        raise ValueError(f"Unexpected pol_coeffs shape: {pol_coeffs.shape}")

    max_eff_mode = np.argmax(abs_norm_coeffs, axis=-1)
    if only1pol:
        max_eff_mode_value = abs_norm_coeffs[max_eff_mode]
    else:
        max_eff_mode_value = abs_norm_coeffs[np.arange(abs_norm_coeffs.shape[0]), max_eff_mode]

    max_eff_mg = mode_group(max_eff_mode)
    first_mg_mode = mode_idx(max_eff_mg)
    first_next_mg_mode = mode_idx(max_eff_mg + 1)
    if only1pol:
        max_eff_mg_value = np.sum(abs_norm_coeffs[first_mg_mode:first_next_mg_mode])
    else:
        max_eff_mg_value = np.array([
            np.sum(abs_norm_coeffs[0, first_mg_mode[0]:first_next_mg_mode[0]]),
            np.sum(abs_norm_coeffs[1, first_mg_mode[1]:first_next_mg_mode[1]])
        ])

    if return_in_db:
        max_eff_mode_value = 10 * np.log10(max_eff_mode_value / (1 - max_eff_mode_value))
        max_eff_mg_value = 10 * np.log10(max_eff_mg_value / (1 - max_eff_mg_value))
    return max_eff_mode, max_eff_mode_value, max_eff_mg, max_eff_mg_value


def add_mg_strips(coefs_image: np.array, max_MG: int = 22, pol_count: int = 2, pol_gap: int = 10):
    """
    Adding mode group dot strips to coeffs rgb image for better readability.
    """
    new_array_length = coefs_image.shape[1] + max_MG * pol_count + pol_gap
    rgb_with_group_strips = np.zeros((coefs_image.shape[0], new_array_length, coefs_image.shape[2]),
                                     dtype=coefs_image.dtype)

    iter_idx = 0
    mode_index = 0
    for pol in range(pol_count):
        for mg in range(max_MG):
            spacing = 2
            rgb_with_group_strips[1::spacing, iter_idx, :] = 200
            iter_idx += 1
            print("skipping")
            for _ in range(mg + 1):
                rgb_with_group_strips[:, iter_idx, :] = coefs_image[:, mode_index, :]
                mode_index += 1
                iter_idx += 1
        iter_idx += pol_gap
    return rgb_with_group_strips


#! From here some new additions. Helpers for custom AutoAligment and metric extraction

def mode_idx(mg: int) -> int:
    """Number of spatial modes up through group mg (1-based)."""
    return mg * (mg + 1) // 2

def graded_index_pol_spans(max_mg: int, pol_count: int = 2) -> list[tuple[int, int]]:
    """Half-open index spans for groups 1..max_mg on an interleaved dual-pol vector.
    Group g has length g * pol_count  →  2, 4, 6, ... for pol_count=2.
    """
    spans = []
    for g in range(1, max_mg + 1):
        start = mode_idx(g - 1) * pol_count
        end = mode_idx(g) * pol_count
        spans.append((start, end))
    return spans

def mode_group_intensity_matrix(
    T: np.ndarray,
    max_mg: int = 9,
    pol_count: int = 2,
    normalize: str | None = "per_input_group",
) -> np.ndarray:
    """
    Collapse a mode transmission matrix to group→group intensity coupling.

    Parameters
    ----------
    T : (N, N) complex
        Transmission / MTM. Convention: rows = output modes, cols = input modes.
    max_mg : int
        Number of mode groups (9 → 45 spatial × 2 pol = 90).
    pol_count : int
        Polarizations interleaved with modes (digHolo style).
    normalize : None | "per_input_group" | "total"
        - None: raw sum of |T|^2 in each block
        - "per_input_group": each column sums to 1 (fraction of that input group's power)
        - "total": whole matrix sums to 1

    Returns
    -------
    I : (max_mg, max_mg) float
        I[i, j] = intensity from input group (j+1) into output group (i+1)
    """
    T = np.asarray(T)
    n = T.shape[0]
    expected = mode_idx(max_mg) * pol_count
    if T.ndim != 2 or T.shape[0] != T.shape[1]:
        raise ValueError(f"T must be square, got {T.shape}")
    if n != expected:
        raise ValueError(f"T is {n}x{n}, expected {expected}x{expected} for max_mg={max_mg}, pol={pol_count}")

    power = np.abs(T) ** 2
    spans = graded_index_pol_spans(max_mg, pol_count)

    I = np.zeros((max_mg, max_mg), dtype=np.float64)
    for i, (ro, re) in enumerate(spans):          # output group
        for j, (ci, ce) in enumerate(spans):      # input group
            I[i, j] = power[ro:re, ci:ce].sum()

    if normalize == True:
        I /= arange(1, max_mg+1)[:,None]


    return I

def metrics_from_mtm(MTM, max_mg, pol_count=2):
    if MTM.ndim != 2 or MTM.shape[0] != MTM.shape[1]:
        raise ValueError(f"MTM must be square, got {MTM.shape}")
    row_pow = sum(abs(MTM) ** 2, axis=1)
    MTM = MTM / sqrt(row_pow + 1e-30)[:, None]
    _, s, _ = svd(MTM, full_matrices=False)
    s_norm = s / s.max()
    mdl = float((20 * log10(s_norm)).min())
    il = float(-10 * log10(mean(s_norm ** 2)))
    C = mode_group_intensity_matrix(MTM, max_mg=max_mg, pol_count=pol_count, normalize=True)
    diagonal_pow = diagonal(C).sum()
    snr = float(10 * log10(diagonal_pow / (C.sum() - diagonal_pow + 1e-30)))
    return mdl, il, snr

def mtm_from_fields(fields, modes):
    """Project fields onto modes and return the interleaved digHolo MTM.

    fields: (B, 2, H, W) or (B, 2, pix)
    modes:  (n_modes, 2, H, W) or (n_modes, 2, pix)
    B must equal n_modes * 2.
    """
    fields = np.asarray(fields)
    modes = np.asarray(modes)
    if fields.ndim == 4:
        B, pol, height, width = fields.shape
        fields = fields.reshape(B, pol, height * width)
    elif fields.ndim == 3:
        B, pol, _pix = fields.shape
    else:
        raise ValueError(f"fields must be (B, pol, H, W) or (B, pol, pix), got {fields.shape}")

    if modes.ndim == 4:
        n_modes, pol_m, height, width = modes.shape
        modes = modes.reshape(n_modes, pol_m, height * width)
    elif modes.ndim == 3:
        n_modes, pol_m, _pix = modes.shape
    else:
        raise ValueError(f"modes must be (n_modes, pol, H, W) or (n_modes, pol, pix), got {modes.shape}")

    if pol != 2 or pol_m != 2 or fields.shape[-1] != modes.shape[-1]:
        raise ValueError(f"expected 2 pols and the same pixel count, got fields {fields.shape}, modes {modes.shape}")
    n_out = n_modes * pol
    if B != n_out:
        raise ValueError(f"MTM must be square: B={B}, n_out={n_out}")

    modes = modes / sqrt((abs(modes) ** 2).sum(axis=-1, keepdims=True) + 1e-30)
    overlap = einsum("mpk,bpk->bmp", conj(modes), fields, optimize=True)
    coefs = empty((B, n_out), dtype=np.complex64)
    coefs[:, :n_modes] = overlap[:, :, 0]
    coefs[:, n_modes:] = overlap[:, :, 1]
    interleaved = empty_like(coefs)
    interleaved[:, 0::2] = coefs[:, :n_modes]
    interleaved[:, 1::2] = coefs[:, n_modes:]
    return interleaved


def spherical_wav(wavelengths, lambda0, z0):
    """Spherical coefficients on a wavelength axis for a fixed optical path.
    wavelengths : wavelengths, same unit as lambda0. Scalar or array.
    lambda0     : centre wavelength.
    z0          : coefficient at lambda0. Scalar, or one value per term
                  (for example [a_H, a_V]).
    Returns z0 * lambda0 / wavelengths. A scalar z0 keeps the wavelength
    shape. A vector z0 adds that axis at the end, so [a_H, a_V] gives
    shape (*wavelengths.shape, 2).
    """
    wavelengths = np.asarray(wavelengths, dtype=float)
    z0 = np.asarray(z0, dtype=float)
    scale = float(lambda0) / wavelengths
    if z0.ndim == 0:
        return z0 * scale
    return scale[..., None] * z0

class SphericalAberration:
    """Unitary dual-pol primary spherical (Z40) reference calibration field.

    Geometry (frame size, pixel pitch, FFT window, beam centres) comes from a
    DigHolo handle. ``a_H`` and ``a_V`` are the Zernike Z_4^0 amplitudes in
    radians. The field is split at the midpoint of the two X centres: H on the
    left, V on the right. Outside each FFT window the field is ``1+0j``.
    """

    def __init__(self, dh, a_H, a_V, sign=1.0, centres=None):
        props = dh.getProps()
        self.dh = dh
        self.a_H = float(a_H)
        self.a_V = float(a_V)
        self.sign = float(sign)

        self.width = int(props["FrameWidth"])
        self.height = int(props["FrameHeight"])
        self.pixel_size = float(props["PixelSize"])
        self.window_x = int(props["fftWindowSizeX"])
        self.window_y = int(props["fftWindowSizeY"])

        centres = dict(centres or {})

        def _centre(key, default):
            value = centres.get(key, default)
            if value is None:
                value = default
            return float(value)

        self.cx_H = _centre("cxH", props["BeamCentreXPolH"])
        self.cx_V = _centre("cxV", props["BeamCentreXPolV"])
        self.cy_H = _centre("cyH", props["BeamCentreYPolH"])
        self.cy_V = _centre("cyV", props["BeamCentreYPolV"])

        self.xs, self.ys, self.field = self._build()

    def _z40_on_window(self, X, Y, cx, cy, a):
        x = X - cx
        y = Y - cy
        half_x = 0.5 * self.window_x * self.pixel_size
        half_y = 0.5 * self.window_y * self.pixel_size
        inside = (np.abs(x) <= half_x) & (np.abs(y) <= half_y)
        radius = np.sqrt(x * x + y * y)
        rmax = np.sqrt(half_x**2 + half_y**2) + 1e-30
        rho = np.clip(radius / rmax, 0.0, 1.0)
        z40 = 6 * rho**4 - 6 * rho**2 + 1
        phase = np.exp(1j * self.sign * a * z40).astype(np.complex64)
        out = np.ones((self.height, self.width), dtype=np.complex64)
        out[inside] = phase[inside]
        return out

    def _build(self):
        xs = (np.arange(self.width) - 0.5 * (self.width - 1)) * self.pixel_size
        ys = (np.arange(self.height) - 0.5 * (self.height - 1)) * self.pixel_size
        X, Y = np.meshgrid(xs, ys, indexing="xy")
        mid = 0.5 * (self.cx_H + self.cx_V)
        field = np.where(
            X < mid,
            self._z40_on_window(X, Y, self.cx_H, self.cy_H, self.a_H),
            self._z40_on_window(X, Y, self.cx_V, self.cy_V, self.a_V),
        ).astype(np.complex64)
        return xs, ys, field

    def metric(self):
        """Unitarity and geometry of the reference field. Also prints a summary."""
        amplitude = np.abs(self.field)
        summary = {
            "a_H": self.a_H,
            "a_V": self.a_V,
            "sign": self.sign,
            "height": self.height,
            "width": self.width,
            "window_x": self.window_x,
            "window_y": self.window_y,
            "pixel_size": self.pixel_size,
            "cx_H": self.cx_H,
            "cy_H": self.cy_H,
            "cx_V": self.cx_V,
            "cy_V": self.cy_V,
            "abs_min": float(amplitude.min()),
            "abs_max": float(amplitude.max()),
            "shape": self.field.shape,
            "dtype": str(self.field.dtype),
        }
        print(
            f"ref_cal shape={summary['shape']} dtype={self.field.dtype}\n"
            f"frame {self.height}x{self.width}, WOI {self.window_x}x{self.window_y}, "
            f"pixel {self.pixel_size * 1e6:.2f} µm\n"
            f"a_H/a_V={self.a_H:+.3f}/{self.a_V:+.3f}  "
            f"|cal|={summary['abs_min']:.3f}..{summary['abs_max']:.3f}"
        )
        return summary

    def visualize(self):
        """Phase and amplitude of the reference field. Axes are in micrometres."""
        import matplotlib.pyplot as plt

        extent = [
            self.xs[0] * 1e6,
            self.xs[-1] * 1e6,
            self.ys[0] * 1e6,
            self.ys[-1] * 1e6,
        ]
        fig, axes = plt.subplots(1, 2, figsize=(9, 3.5))
        phase = axes[0].imshow(
            np.angle(self.field), cmap="twilight", origin="lower", extent=extent
        )
        axes[0].plot([self.cx_H * 1e6], [self.cy_H * 1e6], "w+", ms=12, mew=2, label="H")
        axes[0].plot([self.cx_V * 1e6], [self.cy_V * 1e6], "yx", ms=10, mew=2, label="V")
        axes[0].set_title("ref_cal phase [rad]")
        axes[0].set_xlabel("x [µm]")
        axes[0].set_ylabel("y [µm]")
        axes[0].legend(loc="upper right")
        fig.colorbar(phase, ax=axes[0], fraction=0.046)

        amplitude = axes[1].imshow(
            np.abs(self.field), origin="lower", vmin=0, vmax=1.05, extent=extent
        )
        axes[1].set_title("|ref_cal| (unitary)")
        axes[1].set_xlabel("x [µm]")
        fig.colorbar(amplitude, ax=axes[1], fraction=0.046)
        fig.tight_layout()
        return fig

    def apply(self, force_enable=True):
        """Write ``self.field`` into digHolo as the reference calibration field."""
        return self.dh.setRefCalibrationField(self.field, forceEnable=force_enable)
