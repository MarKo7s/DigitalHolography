# Changelog

## [0.4.0] - 2026-12-11

### Added

- `CustomAutoAlign.setOptimizationGoal(sweep_goal, powell_goal)` chooses which spherical-sweep vertex seeds Powell and which metric Powell optimizes. Each is `IL`, `MDL`, or `SNR`. Defaults stay SNR and SNR, and the two may differ. IL is minimized. MDL and SNR are maximized. An omitted argument keeps the current goal. Native `goalIdx` is still only the DLL auto-align objective.
- `runCustom(forceRunSphericalSweep=False)` scores the spherical grid when none is stored and otherwise reuses that grid's spherical start. `True` scores it again. `setBatch` drops the stored sweep.

### Changed

- `SphericalOptimizationSweep.vertex(goal)` and `runSphericalSweep(goal=...)` return the chosen vertex. The IL, MDL, and SNR maps are still all filled, and `plot()` still marks all three.

## [0.3.2] - 2026-12-11

### Changed

- Root `README.md` is the install page. Folder layout, the DLL edits, the Python interface, and the spherical reference are in `pyDigHolo/README.md`.
- `digHolo_v2.0.0` is the DLL rebuilt from `digHolo_v1.0.0/src/digHolo.cpp`. `digHolo_v1.0.0/bin/Win64/digHolo.dll` stays the original binary. v2 is dynamically linked to `fftw3f.dll` and `mkl_rt.2.dll`; those runtimes sit in `digHolo_v2.0.0/bin/Win64` next to `digHolo.dll`. `config/appSettings.json` key `digHolo_dll` selects the folder. Restart the kernel after switching.
- `RefCalibrationSet32` stores the complex reciprocal `1/R` (peak-normalize, then inverse amplitude and conjugate phase). Inverting real and imaginary parts separately zeros a pure-real map and diverges on a unit-amplitude phase. The spherical reference is that phase, so it depends on this reciprocal.
- The mode-viewport title reports power as `sum(|c|^2)` of the modal coefficients. Pixel power in the reconstructed field still counts light that never entered the basis.
- `digHoloFFTInitFirstTime` keeps a wisdom path set by `digHoloFFTWWisdomFilename`. The default name in the working directory is used only when no path was set. `DigHolo` points wisdom at `%PROGRAMDATA%\LAB\algorithms\DigitalHolography\fftw`.
- Python interface: `DigHolo.setProps` / `getProps` go through `Properties` and `digholoHeader`. `SphericalAH`, `SphericalAV`, `FrameWidth`, `FrameHeight`, `PixelSize`, `WavelengthCount`, and `verbosity` stay at the last value Python wrote. `processBatch`, `autoAlign`, and `getViewPort` share `_process_grab_lock`. `DigHoloFeeder` is the camera thread. `digholoResults` copies coefficients and fields out of DLL memory.
- `SphericalAberration` builds a unitary dual-pol primary spherical (`Z_4^0`) reference and `apply` uploads it with `setRefCalibrationField`. Carpenter’s auto-align covers centre, tilt, defocus, waist, and Fourier radius. The spherical term is there to divide out the higher-order residual those knobs leave, with independent H and V amplitudes. `CustomAutoAlign.run` does native auto-align, a spherical IL/MDL/SNR sweep, then Powell on waist, defocus, and spherical, then centre and tilt. Auto-align flags are left as they were. `reload_referenceField_fromProps` rebuilds the field without flipping `referenceField`.

## [0.3.1] - 2026-12-11

### Changed

- README covers the reference calibration field, the spherical-aberration reference, `CustomAutoAlign`, and the coefficient and efficiency viewports.

## [0.3.0] - 2026-12-11

- Move `config/appSettings.json` to the repo root (sibling of `pyDigHolo/`). Paths resolve under `%PROGRAMDATA%\LAB\algorithms\DigitalHolography\` via `pyDigHolo.app_settings`: `viewportLogger`, `console`, `fftw`, and `properties` (replaces the old flat `settings` / CWD console+wisdom dumps).
- Ship `digHolo_v2.0.0` (reference-calibration reciprocal and mode-viewport power). `config/appSettings.json` selects it with `digHolo_dll`; `digHolo_v1.0.0` remains available.
- Rename the viewport log settings key from `logger` to `viewportLogger`.
- `DigHolo` redirects console output and FFTW wisdom to the ProgramData folders from appSettings on construct (wisdom basename is arbitrary; only the `fftw` folder matters).
- digHolo C: `digHoloFFTInitFirstTime` keeps a path set by `digHoloFFTWWisdomFilename` instead of always resetting to the CWD default (rebuild `digHolo.dll` to pick this up).
- Split `pyDigHolo.ui` into `viewportInterface` and `settingsInterface` (stable `pyDigHolo.ui` re-exports).
- `DigHoloProperties` widget: GroupBox `setProps` editor (µm/nm/deg display units), JSON Save/Load, in-memory Backup/Restore, optional `remote()` polling.
- `DigHolo` holds `_process_grab_lock` around `autoAlign` and every `getViewPort` so the feeder thread cannot re-enter the C++ object while a batch is in flight. digHolo keeps pointers into caller and internal buffers; a concurrent call can race that memory and leak or corrupt it.
- `DigHoloFeeder` pause, resume, and kill drive the pause event so the stream actually stops and joins.

## [0.2.0]

Threading-safe batch/viewport sync, live DigHolo viewport UI, and unified app settings.

- Synchronized `processBatch` / `getViewPort` with a process lock so the feeder thread and UI cannot race inside digHolo. digHolo holds pointers into the caller frame buffer (and shared viewport plot buffers); use `makeBufferCopy=True` when the source buffer may change, and keep viewport-1 reads under the same lock as batch processing.
- `DigHoloFeeder` camera streaming loop with averaging, refresh-rate capping, and optional frame-buffer copy.
- PySide6 / pyqtgraph DigHolo viewport UI (`pyDigHolo.ui`): floating mode menu, per-mode tiled windows, snap/float layout, FPS readout, and file logging under ProgramData.
- `pyDigHolo/config/appSettings.json` for logger paths and `reset_logger`.
- Optional `[gui]` extras: PySide6, pyqtgraph, PySide6-QtAds.

## [0.1.0]

First packaged snapshot of the pyDigHolo engine.

- Settings live in `Properties`, with `DigHolo` reading and writing that dictionary through the class.
- Helpers, the console logger, the frame feeder, and the DLL result readers sit beside `DigHolo`.
- The Win64 `digHolo.dll` is installed with the package.
