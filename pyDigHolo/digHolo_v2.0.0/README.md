# digHolo_v2.0.0

Rebuilt digHolo DLL with:

- Fixed `RefCalibrationSet32` complex reciprocal (`1/R`, not per-component `1/re` / `-1/im`)
- Mode viewport title power from `sum(|c|^2)` instead of reconstructed-field power

Select via `config/appSettings.json`:

```json
"digHolo_dll": "digHolo_v2.0.0"
```

Roll back with `"digHolo_v1.0.0"`. Restart the Python/Jupyter kernel after switching.

This build is dynamically linked to `fftw3f.dll` and `mkl_rt.2.dll` (runtime copies live next to `digHolo.dll` in `bin/Win64`).
