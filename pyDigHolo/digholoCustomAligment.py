"""Custom digHolo alignment that the built-in auto-align does not cover."""

import numpy as np
import matplotlib.pyplot as plt
from scipy.optimize import Bounds, minimize

from .digholoUtilities import metrics_from_mtm, mtm_from_fields

_AUTOALIGN_FLAGS = (
    "AutoAlignBeamCentre",
    "AutoAlignDefocus",
    "AutoAlignTilt",
    "AutoAlignBasisWaist",
)

_GOALS = ("IL", "MDL", "SNR")
# MDL is negative dB (larger, closer to zero, is better). IL is a positive loss.
_GOAL_SENSE = {"IL": -1.0, "MDL": 1.0, "SNR": 1.0}


def _normalize_goal(goal):
    if not isinstance(goal, str):
        raise TypeError(f"goal must be a string, got {type(goal).__name__}")
    key = goal.strip().upper()
    if key not in _GOAL_SENSE:
        raise ValueError(f"goal must be one of {', '.join(_GOALS)}, got {goal!r}")
    return key


def _goal_value(mdl, il, snr, goal):
    if goal == "MDL":
        return float(mdl)
    if goal == "IL":
        return float(il)
    return float(snr)


class SphericalOptimizationSweep:
    """Sweep independent H/V primary spherical aberration on one processed batch.

    Scoring uses the interleaved mode transmission matrix. digHolo's basis and
    mode-field diameter stay fixed. The live feeder is left alone; pause it
    before calling process() if a streamer is still writing into digHolo.
    """

    def __init__(self, dh, sa_min=-5, sa_max=5, sa_step=1, batch=None, findVertex=False):
        props = dh.getProps()
        pol_count = int(props["polCount"])
        if pol_count != 2:
            raise ValueError(f"Spherical sweep needs polCount=2, got {pol_count}")

        self.dh = dh
        self.max_mg = int(props["maxMG"])
        self.pol_count = pol_count
        self.sa_min = float(sa_min)
        self.sa_max = float(sa_max)
        self.sa_step = float(sa_step)
        self.sa_vals = np.arange(self.sa_min, self.sa_max + 0.5 * self.sa_step, self.sa_step)

        self._batch = None
        self._processed = False
        self.F0 = None
        self.modes = None
        self.Z40f = None
        self.n_modes = None
        self.IL = None
        self.MDL = None
        self.SNR = None
        self._ij_il = None
        self._ij_mdl = None
        self._ij_snr = None

        if batch is not None:
            self.setBatch(batch)
            if findVertex:
                self.runSphericalSweep()

    def setBatch(self, batch):
        """Store camera frames. The next sweep processes them once."""
        self._batch = batch
        self._processed = False

    def process(self):
        """Run the stored batch through digHolo and build the Z40 field grid."""
        if self._batch is None:
            raise RuntimeError("No batch set. Call setBatch(batch) first.")

        self.dh.setProps(AvgCount=1)
        self.dh.processBatch(self._batch)
        fields = np.array(self.dh.getFields(), dtype=np.complex64, copy=True)
        modes = np.array(self.dh.basisGetFields(), dtype=np.complex64, copy=True)
        _field_r, _field_i, _field_scale, x_ax, y_ax = self.dh.getFields16()
        x_ax = np.array(np.asarray(x_ax).reshape(-1), dtype=np.float64, copy=True)
        y_ax = np.array(np.asarray(y_ax).reshape(-1), dtype=np.float64, copy=True)

        X, Y = np.meshgrid(x_ax, y_ax, indexing="xy")
        if fields.shape[-2:] == (len(y_ax), len(x_ax)):
            X, Y = np.meshgrid(x_ax, y_ax, indexing="ij")

        radius = np.sqrt(X**2 + Y**2)
        rho = np.clip(radius / (radius.max() + 1e-30), 0, 1)
        Z40 = (6 * rho**4 - 6 * rho**2 + 1).astype(np.float32)

        batch_count = int(fields.shape[0])
        n_modes = int(modes.shape[0])
        pol_count = self.pol_count
        if fields.shape[1] != pol_count or modes.shape[1] != pol_count:
            raise ValueError(
                f"Expected pol={pol_count} on fields/modes, got {fields.shape}, {modes.shape}"
            )
        n_out = n_modes * pol_count
        if batch_count != n_out:
            raise ValueError(
                f"MTM needs a square interleaved matrix: got B={batch_count} launches and n_out={n_out} "
                f"(n_modes={n_modes} x pol={pol_count}). Re-acquire/process the full MTM batch."
            )

        pix = int(fields.shape[-2] * fields.shape[-1])
        self.F0 = fields.reshape(batch_count, pol_count, pix)
        self.modes = modes.reshape(n_modes, pol_count, pix)
        self.Z40f = Z40.reshape(pix)
        self.n_modes = n_modes
        self.IL = None
        self.MDL = None
        self.SNR = None
        self._ij_il = None
        self._ij_mdl = None
        self._ij_snr = None
        self._processed = True

    def runSphericalSweep(self, verbose=True, plot=False, goal="SNR"):
        """Score every (a_H, a_V) on the stored batch.

        IL, MDL, and SNR maps are always filled. ``goal`` selects the vertex
        this method returns.
        """
        goal = _normalize_goal(goal)
        if not self._processed:
            self.process()

        if verbose:
            reference = self._score(0.0, 0.0)
            print(
                f"a_H=a_V=0 reference: MDL={reference[0]:.3f} dB  "
                f"IL={reference[1]:.3f} dB  MG-SNR={reference[2]:.3f} dB"
            )
            print(
                f"2D sweep a_H,a_V in [{self.sa_min}, {self.sa_max}] step {self.sa_step} "
                f"| B={self.F0.shape[0]}, modes={self.n_modes}"
            )

        n = len(self.sa_vals)
        self.MDL = np.empty((n, n))
        self.IL = np.empty((n, n))
        self.SNR = np.empty((n, n))
        for i, a_H in enumerate(self.sa_vals):
            for j, a_V in enumerate(self.sa_vals):
                mdl, il, snr = self._score(a_H, a_V)
                self.MDL[i, j] = mdl
                self.IL[i, j] = il
                self.SNR[i, j] = snr
            if verbose:
                print(f"  done a_H={a_H:+.3f}")

        self._ij_il = np.unravel_index(np.argmin(self.IL), self.IL.shape)
        self._ij_mdl = np.unravel_index(np.argmax(self.MDL), self.MDL.shape)
        self._ij_snr = np.unravel_index(np.argmax(self.SNR), self.SNR.shape)

        if verbose:
            best_il = self.getBestIL()
            best_mdl = self.getBestMDL()
            best_snr = self.getBestSNR()
            i0 = int(np.argmin(np.abs(self.sa_vals)))
            print("\nVertices (independent H/V spherical, fixed MFD):")
            print(
                f"  best IL  : a_H={best_il['a_H']:+.3f}, a_V={best_il['a_V']:+.3f} "
                f"-> {best_il['IL']:.3f} dB"
            )
            print(
                f"  best MDL : a_H={best_mdl['a_H']:+.3f}, a_V={best_mdl['a_V']:+.3f} "
                f"-> {best_mdl['MDL']:.3f} dB"
            )
            print(
                f"  best SNR : a_H={best_snr['a_H']:+.3f}, a_V={best_snr['a_V']:+.3f} "
                f"-> {best_snr['SNR']:.3f} dB"
            )
            print(
                f"  a=0,0    : IL={self.IL[i0, i0]:.3f}  "
                f"MDL={self.MDL[i0, i0]:.3f}  SNR={self.SNR[i0, i0]:.3f}"
            )

        if plot:
            self.plot()
        return self.vertex(goal)

    def plot(self):
        """Three maps of IL, MDL, and mode-group SNR. Callable after a sweep."""
        self._require_sweep()
        fig, axes = plt.subplots(1, 3, figsize=(13, 4))
        extent = [self.sa_vals[0], self.sa_vals[-1], self.sa_vals[0], self.sa_vals[-1]]
        panels = (
            (self.IL, "IL (dB)", self._ij_il),
            (self.MDL, "MDL (dB)", self._ij_mdl),
            (self.SNR, "MG SNR (dB)", self._ij_snr),
        )
        for axis, (data, title, ij) in zip(axes, panels):
            image = axis.imshow(data, origin="lower", extent=extent, aspect="auto")
            axis.plot(self.sa_vals[ij[1]], self.sa_vals[ij[0]], "r+", ms=14, mew=2)
            axis.set_xlabel("a_V")
            axis.set_ylabel("a_H")
            axis.set_title(title)
            fig.colorbar(image, ax=axis, fraction=0.046)
        fig.tight_layout()
        return fig

    def vertex(self, goal="SNR"):
        """Spherical coefficients and IL, MDL, SNR at one vertex.

        IL is the lowest insertion loss. MDL is the least-negative value.
        SNR is the highest mode-group SNR.
        """
        self._require_sweep()
        goal = _normalize_goal(goal)
        index = {"IL": self._ij_il, "MDL": self._ij_mdl, "SNR": self._ij_snr}[goal]
        return self._result_at(*index)

    def getBestIL(self):
        """Spherical coefficients and IL, MDL, SNR at the lowest insertion loss."""
        return self.vertex("IL")

    def getBestMDL(self):
        """Spherical coefficients and IL, MDL, SNR at the least-negative MDL."""
        return self.vertex("MDL")

    def getBestSNR(self):
        """Spherical coefficients and IL, MDL, SNR at the highest mode-group SNR."""
        return self.vertex("SNR")

    def _score(self, a_H, a_V):
        phase = np.empty((self.pol_count, self.Z40f.shape[0]), dtype=np.complex64)
        phase[0] = np.exp(1j * a_H * self.Z40f)
        phase[1] = np.exp(1j * a_V * self.Z40f)
        fields = self.F0 * phase[None, :, :]
        return metrics_from_mtm(
            mtm_from_fields(fields, self.modes),
            max_mg=self.max_mg,
            pol_count=self.pol_count,
        )

    def _result_at(self, i, j):
        return {
            "a_H": float(self.sa_vals[i]),
            "a_V": float(self.sa_vals[j]),
            "IL": float(self.IL[i, j]),
            "MDL": float(self.MDL[i, j]),
            "SNR": float(self.SNR[i, j]),
        }

    def _require_sweep(self):
        if self.IL is None or self._ij_snr is None:
            raise RuntimeError("No sweep results. Call runSphericalSweep() first.")


class CustomAutoAlign:
    """Native auto-align, spherical sweep, then a two-stage Powell search.

    ``sweep_goal`` chooses which spherical vertex seeds Powell.
    ``powell_goal`` is the quantity Powell optimizes. Both default to SNR.
    Each step is also callable on its own. ``run`` does them in order and then
    ``setPropsBest``. AutoAlign flags are never written. The streamer is not paused.
    """

    def __init__(
        self, dh, batch=None, referenceField=True, sa_min=-5, sa_max=5, sa_step=1,
        sweep_goal="SNR", powell_goal="SNR",
    ):
        props = dh.getProps()
        self.dh = dh
        self.referenceField = bool(referenceField)
        self.sa_min = float(sa_min)
        self.sa_max = float(sa_max)
        self.sa_step = float(sa_step)
        self._avg0 = int(props.get("AvgCount", 1))
        self._batch0 = int(props.get("batchCount", 1))
        self._aa0 = {key: int(props.get(key, 0)) for key in _AUTOALIGN_FLAGS}
        self._batch = None
        self._n_batch = None
        self.sweep = None
        self.best = None
        self.sweep_goal = "SNR"
        self.powell_goal = "SNR"
        self.setOptimizationGoal(sweep_goal, powell_goal)
        if batch is not None:
            self.setBatch(batch)

    def setOptimizationGoal(self, sweep_goal=None, powell_goal=None):
        """Choose the spherical vertex Powell starts from, and the Powell objective.

        Pass ``sweep_goal``, ``powell_goal``, or both. An omitted goal keeps its
        current value. Each is IL, MDL, or SNR. A finished grid is kept; the next
        ``runCustom`` reads that vertex. ``powell_goal`` is the quantity Powell
        climbs on the following ``runCustom``. IL is minimized. MDL and SNR are
        maximized. The two goals may differ. Native ``goalIdx`` is left alone.
        """
        if sweep_goal is not None:
            self.sweep_goal = _normalize_goal(sweep_goal)
        if powell_goal is not None:
            self.powell_goal = _normalize_goal(powell_goal)
        return self.sweep_goal, self.powell_goal

    def setBatch(self, batch):
        """Store the camera frames used by every step. Drops a previous spherical sweep."""
        self._batch = np.asarray(batch)
        self._n_batch = int(self._batch.shape[0]) if self._batch.ndim == 3 else 1
        self.sweep = None

    def runNativeAutoAlign(self):
        """digHolo's built-in waist, defocus, centre, and tilt search."""
        self._require_batch()
        return self.dh.autoAlign(self._batch, AvgCount=0)

    def runSphericalSweep(self, verbose=True, plot=False):
        """Coarse H/V spherical grid. Returns the ``sweep_goal`` vertex."""
        self._require_batch()
        self.sweep = SphericalOptimizationSweep(
            self.dh,
            sa_min=self.sa_min,
            sa_max=self.sa_max,
            sa_step=self.sa_step,
            batch=self._batch,
        )
        return self.sweep.runSphericalSweep(verbose=verbose, plot=plot, goal=self.sweep_goal)

    def _sweep_ready(self):
        sweep = self.sweep
        return (
            sweep is not None
            and sweep.IL is not None
            and sweep.MDL is not None
            and sweep.SNR is not None
        )

    def runCustom(self, verbose=True, forceRunSphericalSweep=False):
        """Powell: waist, defocus, and spherical, then centre and tilt.

        Reuses a finished spherical sweep. Runs one when none is stored.
        ``forceRunSphericalSweep=True`` scores the grid again, then reads
        ``sweep_goal`` for the spherical start. ``powell_goal`` is the loss.
        """
        self._require_batch()
        if forceRunSphericalSweep or not self._sweep_ready():
            self.runSphericalSweep(verbose=verbose, plot=False)
        props = self.dh.getProps()
        pol_count = int(props["polCount"])
        if pol_count != 2:
            raise ValueError(f"Custom align needs polCount=2, got {pol_count}")
        max_mg = int(props["maxMG"])

        w0 = float(props["BasisWaistPolH"])
        d0_H = float(props["DefocusPolH"])
        d0_V = float(props["DefocusPolV"])
        cx0_H = float(props["BeamCentreXPolH"])
        cx0_V = float(props["BeamCentreXPolV"])
        cy0_H = float(props["BeamCentreYPolH"])
        cy0_V = float(props["BeamCentreYPolV"])
        tx0_H = float(props["XTiltPolH"])
        tx0_V = float(props["XTiltPolV"])
        ty0_H = float(props["YTiltPolH"])
        ty0_V = float(props["YTiltPolV"])

        vertex = self.sweep.vertex(self.sweep_goal)
        aH0 = float(vertex["a_H"])
        aV0 = float(vertex["a_V"])
        if verbose:
            print(
                f"SA start from spherical {self.sweep_goal} vertex: "
                f"a_H={aH0:+.3f}, a_V={aV0:+.3f}"
            )

        span = dict(w=0.15 * w0, d=1.5, c=30e-6, t=0.3, a_lo=-5.0, a_hi=5.0)
        state = dict(
            w=w0, dH=d0_H, dV=d0_V,
            cxH=cx0_H, cxV=cx0_V, cyH=cy0_H, cyV=cy0_V,
            txH=tx0_H, txV=tx0_V, tyH=ty0_H, tyV=ty0_V,
            aH=aH0, aV=aV0,
        )
        cache = {}
        eval_log = []
        sense = _GOAL_SENSE[self.powell_goal]
        tracked = dict(directed=-np.inf, p=None, il=None, mdl=None, snr=None)

        def dh_key(p):
            return (
                round(p["w"], 9),
                round(p["dH"], 5), round(p["dV"], 5),
                round(p["cxH"], 9), round(p["cxV"], 9),
                round(p["cyH"], 9), round(p["cyV"], 9),
                round(p["txH"], 5), round(p["txV"], 5),
                round(p["tyH"], 5), round(p["tyV"], 5),
            )

        def apply_dh(p):
            key = dh_key(p)
            if key in cache:
                return cache[key]
            self.dh.setProps(
                BasisWaistPolH=p["w"], BasisWaistPolV=p["w"],
                DefocusPolH=p["dH"], DefocusPolV=p["dV"],
                BeamCentreXPolH=p["cxH"], BeamCentreXPolV=p["cxV"],
                BeamCentreYPolH=p["cyH"], BeamCentreYPolV=p["cyV"],
                XTiltPolH=p["txH"], XTiltPolV=p["txV"],
                YTiltPolH=p["tyH"], YTiltPolV=p["tyV"],
                AvgCount=1, batchCount=self._n_batch,
            )
            self.dh.processBatch(self._batch)
            fields = np.array(self.dh.getFields(), dtype=np.complex64, copy=True)
            modes = np.array(self.dh.basisGetFields(), dtype=np.complex64, copy=True)
            _field_r, _field_i, _field_scale, x_ax, y_ax = self.dh.getFields16()
            x_ax = np.array(np.asarray(x_ax).reshape(-1), dtype=np.float64, copy=True)
            y_ax = np.array(np.asarray(y_ax).reshape(-1), dtype=np.float64, copy=True)
            if fields.shape[0] != self._n_batch:
                raise ValueError(f"getFields B={fields.shape[0]} != N={self._n_batch}")
            batch_count = int(fields.shape[0])
            n_modes = int(modes.shape[0])
            if batch_count != n_modes * pol_count:
                raise ValueError(f"B={batch_count} != n_out={n_modes * pol_count}")
            X, Y = np.meshgrid(x_ax, y_ax, indexing="xy")
            if fields.shape[-2:] == (len(y_ax), len(x_ax)):
                X, Y = np.meshgrid(x_ax, y_ax, indexing="ij")
            radius = np.sqrt(X**2 + Y**2)
            rho = np.clip(radius / (radius.max() + 1e-30), 0, 1)
            pix = int(fields.shape[-2] * fields.shape[-1])
            pack = dict(
                F0=fields.reshape(batch_count, pol_count, pix),
                modes=modes.reshape(n_modes, pol_count, pix),
                Z40f=(6 * rho**4 - 6 * rho**2 + 1).astype(np.float32).reshape(-1),
                pix=pix,
            )
            cache[key] = pack
            return pack

        def evaluate(p):
            pack = apply_dh(p)
            phase = np.empty((pol_count, pack["pix"]), dtype=np.complex64)
            phase[0] = np.exp(1j * p["aH"] * pack["Z40f"])
            phase[1] = np.exp(1j * p["aV"] * pack["Z40f"])
            mdl, il, snr = metrics_from_mtm(
                mtm_from_fields(pack["F0"] * phase[None, :, :], pack["modes"]),
                max_mg=max_mg,
                pol_count=pol_count,
            )
            raw = _goal_value(mdl, il, snr, self.powell_goal)
            directed = sense * raw
            eval_log.append(dict(p, snr=snr, il=il, mdl=mdl))
            improved = directed > tracked["directed"]
            if improved:
                tracked.update(directed=directed, snr=snr, il=il, mdl=mdl, p=dict(p))
            if verbose and (len(eval_log) == 1 or len(eval_log) % 5 == 0 or improved):
                print(
                    f"  eval {len(eval_log):3d}: w={p['w'] / w0:.3f}×  "
                    f"d=({p['dH']:+.2f},{p['dV']:+.2f})  a=({p['aH']:+.2f},{p['aV']:+.2f})  "
                    f"dcXµm=({(p['cxH'] - cx0_H) * 1e6:+.1f},{(p['cxV'] - cx0_V) * 1e6:+.1f})  "
                    f"dtX=({p['txH'] - tx0_H:+.2f},{p['txV'] - tx0_V:+.2f})  "
                    f"IL={il:.3f} MDL={mdl:.3f} SNR={snr:.3f}  "
                    f"best {self.powell_goal}={sense * tracked['directed']:.3f}"
                )
            return raw

        def run_powell(name, keys, u0_map, to_physical, maxfev):
            if verbose:
                print(f"\n=== Stage: {name} | keys={keys} ===")
            u0 = np.array([u0_map[key] for key in keys], dtype=float)

            def loss(u):
                state.update(to_physical(dict(zip(keys, u))))
                raw = evaluate(state)
                directed = sense * raw
                best = tracked["directed"]
                if directed < best - 1.0 and np.isfinite(best):
                    return -(best - 1.0) + 10.0 * (best - directed)
                return -directed

            result = minimize(
                loss, u0, method="Powell", bounds=Bounds(-np.ones(len(keys)), np.ones(len(keys))),
                options=dict(disp=verbose, ftol=1e-3, xtol=1e-3, maxfev=maxfev),
            )
            if tracked["p"] is not None:
                state.update(tracked["p"])
            if verbose:
                print(
                    f"Stage '{name}' done. best {self.powell_goal} so far = "
                    f"{sense * tracked['directed']:.3f} dB"
                )
            return result

        if verbose:
            print(f"goals: sweep vertex={self.sweep_goal}  Powell={self.powell_goal}")
            print(f"AutoAlign waist={w0:.6e}  defocus H/V={d0_H:.4f}/{d0_V:.4f}")
            print(f"centre X H/V={cx0_H:.6e}/{cx0_V:.6e}  Y={cy0_H:.6e}/{cy0_V:.6e}")
            print(f"tilt X H/V={tx0_H:.4f}/{tx0_V:.4f}  Y={ty0_H:.4f}/{ty0_V:.4f}")
            print(f"stage1 spans: waist ±15%, defocus ±{span['d']}, SA [{span['a_lo']},{span['a_hi']}]")
            print(f"stage2 spans: centre ±{span['c'] * 1e6:.0f} µm, tilt ±{span['t']}")

        raw0 = evaluate(state)
        if verbose:
            print(
                f"start: {self.powell_goal}={raw0:.3f}  "
                f"IL={tracked['il']:.3f}  MDL={tracked['mdl']:.3f}  SNR={tracked['snr']:.3f}"
            )

        def phys_stage1(u):
            mid = 0.5 * (span["a_lo"] + span["a_hi"])
            half = 0.5 * (span["a_hi"] - span["a_lo"])
            return dict(
                w=float(np.clip(w0 + u["w"] * span["w"], w0 - span["w"], w0 + span["w"])),
                dH=float(np.clip(d0_H + u["dH"] * span["d"], d0_H - span["d"], d0_H + span["d"])),
                dV=float(np.clip(d0_V + u["dV"] * span["d"], d0_V - span["d"], d0_V + span["d"])),
                aH=float(np.clip(mid + u["aH"] * half, span["a_lo"], span["a_hi"])),
                aV=float(np.clip(mid + u["aV"] * half, span["a_lo"], span["a_hi"])),
            )

        mid = 0.5 * (span["a_lo"] + span["a_hi"])
        half = 0.5 * (span["a_hi"] - span["a_lo"])
        run_powell(
            "waist+defocus+SA",
            ["w", "dH", "dV", "aH", "aV"],
            dict(
                w=0.0, dH=0.0, dV=0.0,
                aH=float(np.clip((aH0 - mid) / half, -1, 1)),
                aV=float(np.clip((aV0 - mid) / half, -1, 1)),
            ),
            phys_stage1,
            maxfev=100,
        )

        def phys_stage2(u):
            return dict(
                cxH=float(cx0_H + u["cxH"] * span["c"]),
                cxV=float(cx0_V + u["cxV"] * span["c"]),
                cyH=float(cy0_H + u["cyH"] * span["c"]),
                cyV=float(cy0_V + u["cyV"] * span["c"]),
                txH=float(tx0_H + u["txH"] * span["t"]),
                txV=float(tx0_V + u["txV"] * span["t"]),
                tyH=float(ty0_H + u["tyH"] * span["t"]),
                tyV=float(ty0_V + u["tyV"] * span["t"]),
            )

        state.update(dict(
            cxH=cx0_H, cxV=cx0_V, cyH=cy0_H, cyV=cy0_V,
            txH=tx0_H, txV=tx0_V, tyH=ty0_H, tyV=ty0_V,
        ))
        evaluate(state)
        run_powell(
            "centre+tilt",
            ["cxH", "cxV", "cyH", "cyV", "txH", "txV", "tyH", "tyV"],
            {key: 0.0 for key in ("cxH", "cxV", "cyH", "cyV", "txH", "txV", "tyH", "tyV")},
            phys_stage2,
            maxfev=120,
        )

        p_b = tracked["p"]
        self.best = dict(
            p_b,
            snr=tracked["snr"], il=tracked["il"], mdl=tracked["mdl"],
            score=float(sense * tracked["directed"]),
            sweep_goal=self.sweep_goal,
            powell_goal=self.powell_goal,
            n_eval=len(eval_log), n_processBatch=len(cache),
            w0=w0, d0_H=d0_H, d0_V=d0_V,
            cx0_H=cx0_H, cx0_V=cx0_V, cy0_H=cy0_H, cy0_V=cy0_V,
            tx0_H=tx0_H, tx0_V=tx0_V, ty0_H=ty0_H, ty0_V=ty0_V,
        )
        if verbose:
            print(f"\n=== Joint best ({self.powell_goal}) ===")
            print(f"  w={p_b['w']:.6e} ({p_b['w'] / w0:.3f}×w0)")
            print(
                f"  defocus H/V = {p_b['dH']:+.4f} / {p_b['dV']:+.4f}  "
                f"(δ {p_b['dH'] - d0_H:+.3f} / {p_b['dV'] - d0_V:+.3f})"
            )
            print(f"  δcentre X µm H/V = {(p_b['cxH'] - cx0_H) * 1e6:+.1f} / {(p_b['cxV'] - cx0_V) * 1e6:+.1f}")
            print(f"  δcentre Y µm H/V = {(p_b['cyH'] - cy0_H) * 1e6:+.1f} / {(p_b['cyV'] - cy0_V) * 1e6:+.1f}")
            print(f"  δtilt X H/V = {p_b['txH'] - tx0_H:+.3f} / {p_b['txV'] - tx0_V:+.3f}")
            print(f"  δtilt Y H/V = {p_b['tyH'] - ty0_H:+.3f} / {p_b['tyV'] - ty0_V:+.3f}")
            print(f"  SA a_H/a_V = {p_b['aH']:+.3f} / {p_b['aV']:+.3f}")
            print(
                f"  {self.powell_goal}={sense * tracked['directed']:.3f} dB  "
                f"IL={tracked['il']:.3f} dB  MDL={tracked['mdl']:.3f} dB  "
                f"SNR={tracked['snr']:.3f} dB"
            )
            print(f"  evals={len(eval_log)}  processBatch_calls={len(cache)}")
        return self.best

    def setPropsBest(self):
        """Write the tracked knobs, then upload the spherical reference. AutoAlign flags stay as they were."""
        if self.best is None:
            raise RuntimeError("No custom-align result. Call runCustom() first.")
        best = self.best
        self.dh.setProps(
            BasisWaistPolH=best["w"], BasisWaistPolV=best["w"],
            DefocusPolH=best["dH"], DefocusPolV=best["dV"],
            BeamCentreXPolH=best["cxH"], BeamCentreXPolV=best["cxV"],
            BeamCentreYPolH=best["cyH"], BeamCentreYPolV=best["cyV"],
            XTiltPolH=best["txH"], XTiltPolV=best["txV"],
            YTiltPolH=best["tyH"], YTiltPolV=best["tyV"],
            AvgCount=self._avg0, batchCount=self._batch0,
            referenceField=int(self.referenceField),
            SphericalAH=best["aH"],
            SphericalAV=best["aV"],
        )
        self.dh.reload_referenceField_fromProps()
        written = self.dh.getProps()
        changed = [key for key, value in self._aa0.items() if int(written[key]) != int(value)]
        if changed:
            raise RuntimeError(f"AutoAlign flags changed from their starting values: {changed}")
        return self.best

    def run(self, verbose=True, plot=False):
        """Native auto-align, spherical sweep, Powell search, then setPropsBest.

        Powell reuses the sweep this method just ran. Pass
        ``forceRunSphericalSweep`` through ``runCustom`` when calling that step alone.
        """
        self.runNativeAutoAlign()
        self.runSphericalSweep(verbose=verbose, plot=plot)
        self.runCustom(verbose=verbose)
        return self.setPropsBest()

    def _require_batch(self):
        if self._batch is None:
            raise RuntimeError("No batch set. Call setBatch(batch) first.")
