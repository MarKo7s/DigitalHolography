# Changelog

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
