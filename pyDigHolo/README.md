# pyDigHolo

This folder is the installable package. The repository README is only the install page. This file is the map of the tree, the edits to Joel Carpenter’s DLL, the Python interface, and the spherical reference we add on top of his auto-align.

## Folders

| Path | What it is |
|------|------------|
| `__init__.py` | Exports `DigHolo` and `DigHoloFeeder`. Version comes from package metadata. |
| `digholoObject.py` | The engine. Opens the DLL, applies properties, runs batches, holds the process lock. |
| `digholoProperties.py` | The settings dictionary. `apply` writes it into the DLL. `read` pulls back what the DLL can return. |
| `digholoHeader.py` | ctypes declarations for `digHolo.h`, and the loader that picks the DLL folder. |
| `digholoResults.py` | Copies coefficients, fields, and viewport bitmaps out of DLL memory into NumPy. |
| `digholoUtilities.py` | Frame crop (multiple of 16), metrics, mode transmission matrix, and `SphericalAberration`. |
| `digholoCustomAligment.py` | `CustomAutoAlign`. The filename keeps the spelling used by imports. |
| `digholoStreamer.py` | `DigHoloFeeder`. A thread that pulls camera frames and calls `processBatch`. |
| `digholoLogger.py` | Older attempt to tail the DLL console into Python logging. Startup now redirects the console through app settings. |
| `app_settings.py` | Reads `config/appSettings.json` (sibling of this folder) and builds the ProgramData paths. |
| `ui/viewportInterface/` | Live plots: native modes 1–8, coefficient bars, carrier-modulation efficiency, phase drift. |
| `ui/settingsInterface/` | `DigHoloProperties` editor. Group boxes follow `setProps`. Custom tab holds the spherical amplitudes. |
| `digHolo_v1.0.0/` | Carpenter’s tree: sources, header, user guide, examples, import library, and the original `bin/Win64/digHolo.dll`. |
| `digHolo_v2.0.0/` | The DLL rebuilt from our source edits, plus the FFTW and MKL runtime DLLs it links. |

`ui/__init__.py` re-exports both UI packages, so `from pyDigHolo.ui import DigHoloViewport, DigHoloProperties` stays stable.

### `digHolo_v1.0.0`

| Path | Role |
|------|------|
| `src/digHolo.cpp`, `src/digHolo.h` | C++ we edit. The three changes below are in this source. |
| `src/digholoHeader.py` | Snapshot of the ctypes header that shipped with that tree. The loader uses `pyDigHolo/digholoHeader.py`. |
| `bin/Win64/digHolo.dll` | Original binary. Rollback target. |
| `lib/Win64/digHolo.lib` | Import library for a C++ build. |
| `doc/UserGuide.pdf` | Carpenter’s user guide. |
| `Examples/` | His C++, Python, and Matlab examples. `_link/` under the C++ example is a local MKL link dump and is not part of the package. |

### `digHolo_v2.0.0`

| Path | Role |
|------|------|
| `bin/Win64/digHolo.dll` | Rebuild of `digHolo_v1.0.0/src/digHolo.cpp` with the three edits. |
| `bin/Win64/fftw3f.dll` | FFTW single-precision runtime. The v2 DLL is linked against this, not a static FFTW. |
| `bin/Win64/mkl_rt.2.dll` and `mkl_*.dll` | Intel MKL runtime (core, AVX2, sequential, VML, Intel OpenMP `libiomp5md.dll`). |
| `README.md` | Short note on the two numerical fixes and how to select the folder. |

`config/appSettings.json` selects the folder:

```json
"digHolo_dll": "digHolo_v2.0.0"
```

`app_settings.py` resolves that name to `pyDigHolo/<digHolo_dll>/bin/Win64/digHolo.dll` and puts that directory on the DLL search path so FFTW and MKL load beside it. `"digHolo_v1.0.0"` loads the original binary. Restart the kernel after switching.

Console text and FFTW wisdom go under `%PROGRAMDATA%\LAB\algorithms\DigitalHolography\` (`console/`, `fftw/`). Viewport logs use `logger/`. Saved property JSON uses `properties/`.

## Changes to the original DLL

The source of truth for the edits is `digHolo_v1.0.0/src/digHolo.cpp`. The binary that contains them is `digHolo_v2.0.0/bin/Win64/digHolo.dll`. The v1 `bin` DLL is unchanged so a bad rebuild can be rolled back from `appSettings.json`.

1. **Reference reciprocal.** `RefCalibrationSet32` peak-normalizes the calibration frame and stores the complex reciprocal `1/R`: inverse amplitude and conjugate phase. Inverting the real and imaginary parts on their own zeros a pure-real map and diverges where a unit-amplitude phase crosses a zero of sine or cosine. The spherical reference is exactly that unit-amplitude phase, so the reference field depends on this reciprocal.
2. **Mode-viewport power.** The window title for the mode viewport reports `sum(|c|^2)` of the modal coefficients. Reconstructed-field pixels still include light that did not land in the basis, so that pixel sum is a different number from the power the overlap actually kept.
3. **FFTW wisdom path.** `digHoloFFTInitFirstTime` keeps a path already set with `digHoloFFTWWisdomFilename`. The default name in the process working directory is used only when nothing was set. `DigHolo` points wisdom at the ProgramData `fftw` folder on construct. The wisdom file’s basename can be anything. The folder is what matters.

## Python interface

`DigHolo` owns one DLL handle. `setProps(**kwargs)` checks the keys, stores them on `Properties`, and calls `Properties.apply`, which is a thin pass through `digholoHeader` into `digHoloConfigSet*`. `getProps` reads the getters that exist. `FrameWidth`, `FrameHeight`, `PixelSize`, `WavelengthCount`, `verbosity`, `SphericalAH`, and `SphericalAV` stay at the last value Python wrote. The DLL getters used here do not return them.

`processBatch` crops to a multiple of 16, calls `digHoloSetBatch` / `digHoloProcessBatch`, and returns coefficients via `digholoResults`. The DLL keeps pointers into the frame buffer and into its viewport buffers. `_process_grab_lock` covers batch processing, `autoAlign`, and every `getViewPort`, so the feeder thread and the UI cannot enter the C++ object together. Pass `makeBufferCopy=True` when the source array may change before the DLL is finished.

```python
from pyDigHolo import DigHolo, DigHoloFeeder

dh = DigHolo()
dh.setProps(
    PixelSize=6.9e-6,
    Wavelength=843.5e-9,
    polCount=2,
    maxMG=22,
    fftWindowSizeX=128,
    fftWindowSizeY=128,
    FFTRadius=0.5,
    basisType=0,
    resolutionMode=0,
)
coefs = dh.processBatch(frames, batchCount=1, makeBufferCopy=True)
fields = dh.getFields()
```

`setProps` groups:

- **Source.** `PixelSize`, `Wavelength`, `WavelengthCount`, `FrameWidth`, `FrameHeight`, `polCount`, `batchCount`, `AvgCount`.
- **Fourier window.** `fftWindowSizeX/Y`, `FFTRadius`, `BeamCentreX/Y` per polarisation, `XTilt` / `YTilt`, `DefocusPolH/V`, `resolutionMode`.
- **Basis.** `basisType` (`0` HG, `1` LG, `2` custom), `maxMG`, `BasisWaistPolH/V`, `goalIdx`.
- **Built-in auto-align flags.** `AutoAlignBeamCentre`, `AutoAlignDefocus`, `AutoAlignTilt`, `AutoAlignBasisWaist`, `AutoAlignFourierWindowRadius`.
- **Reference, Python-side.** `referenceField` enables calibration. `SphericalAH` and `SphericalAV` are the Zernike amplitudes used to rebuild that field. They are not a DLL auto-align axis.

`DigHoloFeeder(dh, cam, grab_name)` calls `getattr(cam, grab_name)(averaging)`. The grab returns the last N frames as an array, or `(array, ...)`. `pause`, `resume`, and `kill` stop and join that thread. Pause it before `CustomAutoAlign`, which calls `processBatch` itself.

Native viewport modes are `1` camera, `2`–`5` Fourier, `6`–`8` reconstructed field (`VIEWPORT_MODES`). The menu also opens coefficient bars (with a snap of an overlap reference) and a carrier-modulation efficiency window. The properties widget shows a Custom tab, with `SphericalAH`, `SphericalAV`, and **Reload reference field**, when the loaded JSON contains `referenceField`. Reload calls `reload_referenceField_fromProps` and does not flip the enable bit.

## Spherical aberration

Carpenter’s auto-align searches beam centre, tilt, defocus, basis waist, and Fourier-window radius. Those are the low-order knobs. What is left on the bench is higher-order wavefront error, and it still couples power out of the mode group we decompose onto.

Primary spherical aberration, Zernike `Z_4^0` (`6ρ⁴ − 6ρ² + 1`), is the term we put in the reference calibration field so digHolo divides it out of the reconstructed field before the modal overlap. H and V get independent amplitudes. The two polarisations do not pick up the same aberration. Inside each FFT window the field is unitary: amplitude 1, phase only, so the correction does not mask the beam. Outside the window the field is `1+0j`. The H/V split is the midpoint of the two X beam centres.

```python
from pyDigHolo.digholoUtilities import SphericalAberration

ref = SphericalAberration(dh, a_H=1.0, a_V=-0.5)
ref.visualize()   # phase and amplitude, axes in micrometres
ref.apply()       # setRefCalibrationField, and enables the reference
```

`spherical_wav(wavelengths, lambda0, z0)` scales a coefficient along a wavelength axis for a fixed optical path: `z0 * lambda0 / wavelengths`. A pair `[a_H, a_V]` comes back with a last axis of length 2.

`CustomAutoAlign` is the search the DLL flags do not do. `run` calls native `autoAlign`, sweeps `SphericalAH` and `SphericalAV` on a grid, then a Powell search on waist, defocus, and spherical, then beam centre and tilt. The sweep fills insertion loss, MDL, and mode-group SNR and keeps a vertex for each. `sweep_goal` chooses which vertex seeds Powell. `powell_goal` is the quantity Powell climbs. Both default to SNR, and they may differ. IL is minimized. MDL and SNR are maximized. Native `goalIdx` still belongs only to `autoAlign`. `runCustom` reuses a finished sweep. `forceRunSphericalSweep=True` scores the grid again. `setBatch` drops the stored sweep. `setPropsBest` writes the knobs and uploads the spherical reference. It leaves the AutoAlign flags as they were. The sweep needs `polCount=2`.

```python
from pyDigHolo.digholoCustomAligment import CustomAutoAlign

align = CustomAutoAlign(dh, batch=frames, referenceField=True, sa_min=-5, sa_max=5, sa_step=1)
align.setOptimizationGoal(sweep_goal="IL", powell_goal="SNR")
align.run()

align.setOptimizationGoal(powell_goal="IL")
align.runCustom()  # same grid, climb IL
align.runCustom(forceRunSphericalSweep=True)  # score the grid again
```

This reference is the calibration field (`referenceField` / `setRefCalibrationField`). The coefficient view’s “snap reference” is a separate overlap snapshot. It is not this calibration frame.
