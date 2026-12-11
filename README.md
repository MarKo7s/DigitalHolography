# DigitalHolography

[digHolo](https://github.com/joelacarpenter/digHolo) is Joel Carpenter’s library for off-axis digital holography (Copyright 2021). The DLL, the C++ sources, and `digHolo.h` in this tree come from that repository. His copyright and permission notice stay in `digHolo.h`.

The Python wrapper around that DLL was written by Daniel Dahl. `pyDigHolo` is ModeLab’s engine on top of it: `setProps`, batches, a camera feeder, and an optional live UI.

Folder layout, the changes to Carpenter’s DLL, the Python interface, and the spherical reference field are in [`pyDigHolo/README.md`](pyDigHolo/README.md).

## Install

Python 3.11 or newer.

```bash
pip install "pyDigHolo @ git+https://github.com/MarKo7s/DigitalHolography.git@v0.4.0"
pip install "pyDigHolo[gui] @ git+https://github.com/MarKo7s/DigitalHolography.git@v0.4.0"
```

Editable checkout: `pip install -e ".[gui]"`. On Windows, install PySide6 with pip. Do not mix conda Qt with pip PySide6.

`config/appSettings.json` chooses which DLL the engine loads. The default is `digHolo_v2.0.0`.

```python
from pyDigHolo import DigHolo

dh = DigHolo()
dh.setProps(PixelSize=20e-6, Wavelength=1310e-9, polCount=2, maxMG=22,
            fftWindowSizeX=128, fftWindowSizeY=128)
coefs = dh.processBatch(frames, batchCount=1)
```

Frames are float32 `(batch, height, width)`. Dual polarisation is side by side along width. Height and width are cropped to a multiple of 16.

## Live viewport

With `[gui]` and a `DigHolo` already processing:

```python
from pyDigHolo.ui import DigHoloViewport

vp = DigHoloViewport(dh, refresh_rate_fps=20)
vp.show()
vp.start()
```

<!-- gui-screenshot -->
![DigHolo Viewport](docs/images/gui.png)
<!-- /gui-screenshot -->

## Versioning

`pyproject.toml` is the only version source. `pyDigHolo.__version__` reads the installed package metadata. A git tag is cut only for that same version.

## Releasing

1. Add a `## [X.Y.Z]` section at the top of `CHANGELOG.md`.
2. Set `version` in `pyproject.toml` to the same number.
3. Commit.
4. From the release branch: `python scripts/release.py --from-changelog --branch <branch>`.

That script tags `vX.Y.Z` from the `pyproject.toml` version and pushes the branch and the tag together.
