"""
Range and linearity of the LBL208 front-end attenuators on a loopback path, and the gain compression of the path,
through the PVs of a running IOC. Runs on any host that reaches the IOC; needs pyepics.

One DAC plays a CW tone (the other DACs at amplitude 0) into one ADC through the front end. Safety: every attenuator
starts at 31.5 dB, and no step is taken that would bring the I or Q samples of the ADC above --max-counts. Before each
step that should raise the level (an attenuator down, the DAC amplitude up), the new peak is predicted from the
current one (the peak includes the noise, so this errs high), and a step predicted above the limit is not taken.
After the step, if the level before it was more than 30 dB above the noise floor (closer, noise moves it by 1-2 dB,
and only the peak limit applies):
- the level rose as expected (within --tol-db): go on;
- it rose more than expected, or the peak is above the limit: undo the step and stop (fault);
- it rose, but less than expected (compression somewhere in the path, or a wrong attenuator state): undo and stop
  (fault);
- it fell (a wrong attenuator state; a lower level is safe): keep the setting, flag it (fault) and go on.

1. Floor: the ADC level with the DAC off, and with every attenuator at 31.5 dB.
2. Each attenuator of the path (`ffe:ADC{adc}:att0`, `att1`, `ffe:DAC{dac}:att0`) from 31.5 dB down to 0, the others
   at --hold-db: the measured attenuation against the setting (HMC1122 accuracy +-(0.1 dB + 4 %) per state, slope),
   and the range reached.
3. DAC amplitude sweep with the attenuators at --hold-db: the level must rise by 20 log10 of the amplitude ratio
   (the phase change is printed too: AM-PM). With --amp-holds the sweep is repeated at other attenuator settings: a
   stage sees only the attenuators ahead of it, so a gain error that does not change with the DAC attenuator comes
   from the DAC or the TX stage ahead of it, one that changes with the ADC attenuators from behind them.
4. Optional --target (e.g. 0,2,5): approach that setting of ADC att0, ADC att1 and DAC att0 in steps of at most 6 dB
   and compare the level with the linear prediction; this is where an amplifier or the ADC would compress.

The DAC attenuator never goes below --dac-min-db (default 15 dB): its sweep ends there, and its hold value and its
--target are raised to it.

The IOC state (DAC enable, mixers, modes, CW values, attenuators) is restored at the end, also after a failure.

    python3 mimo_mts/tests/test_ffe_linearity.py --prefix MIMO_5G_LBL208 --dac 6 --adc 7 --rf-mhz 3000 --target 0,2,5
    python3 mimo_mts/tests/test_ffe_linearity.py --att-only --plot
    python3 mimo_mts/tests/test_ffe_linearity.py --amp-only --amp-holds '10,10,25;20,20,15' --plot
"""

import argparse
import sys
import time
from typing import NamedTuple

import numpy as np

from mimo_mts.tests.test_ffe_map import find_att_pvs, restore_state, save_state
from mimo_mts.tests.test_ioc_dac import IocDacCheck, set_modes

ATT_MAX_DB = 31.5
MAX_STEP_DB = 6.0  # largest level increase per step while approaching a setting
MARGIN_DB = 0.2  # measurement allowance on top of the HMC1122 accuracy
FLOOR_MARGIN_DB = 30.0  # closer to the noise floor the level is not checked (noise moves it by 1-2 dB at 22 dB)


def db(x):
    return 20 * np.log10(np.maximum(x, 1e-9))


class Stop(NamedTuple):
    """A guarded step that did not go as planned."""

    why: str
    fault: bool  # the level did not follow the setting (False: not taken, at the safety limit)
    kept: bool  # the step stays applied (the level fell: safe)


class LoopbackMeter:
    """Level of one ADC from fresh captures, with the guarded steps that raise it."""

    def __init__(self, chk, adc, max_counts, tol_db, t0_ns=400.0):
        self.chk, self.adc, self.t0_ns = chk, adc, t0_ns
        self.max_counts, self.tol_db = max_counts, tol_db
        self.level = self.peak = self.phase = float("nan")
        self.floor_db = -np.inf  # level with the DAC off (dB counts), set once measured
        # attenuators whose sweep failed: never lowered again, as a wrong state can raise the level unpredictably
        self.faulty: set[str] = set()

    def measure(self):
        """Mean CW amplitude after t0_ns (counts) and peak |I|, |Q| of the raw capture; stored as the current state."""
        self.chk.settle()
        z = self.chk.phasors([self.adc], self.t0_ns)[0]
        self.level, self.phase = float(np.abs(z)), float(np.degrees(np.angle(z)))
        i = np.asarray(self.chk.get(f"ADC{self.adc}:IWF"), dtype=float)
        q = np.asarray(self.chk.get(f"ADC{self.adc}:QWF"), dtype=float)
        self.peak = float(max(np.abs(i).max(), np.abs(q).max()))
        return self.level

    def raise_level(self, apply, undo, gain_db, what):
        """Take a step expected to raise the level by gain_db (apply() and undo() write the PVs); None if it did."""
        predicted_peak = self.peak * 10 ** (gain_db / 20)
        if predicted_peak > self.max_counts:
            why = f"{what}: predicted peak {predicted_peak:.0f} > {self.max_counts:.0f} counts, not taken"
            return Stop(why, False, False)
        before = self.level
        apply()
        self.measure()
        rise = db(self.level) - db(before)
        got = f"{what}: level {rise:+.2f} dB, expected {gain_db:+.2f} dB"
        if self.peak > self.max_counts:
            undo()
            self.measure()
            return Stop(f"{got}, peak {self.peak:.0f} counts; undone", True, False)
        if db(before) - self.floor_db < FLOOR_MARGIN_DB:  # noise dominates: only the peak limit applies
            return None
        if rise > gain_db + self.tol_db:
            undo()
            self.measure()
            return Stop(f"{got}, peak {self.peak:.0f} counts; undone", True, False)
        if rise < -self.tol_db:
            return Stop(f"{got} (fell: wrong attenuator state); kept", True, True)
        if rise < gain_db - self.tol_db:
            undo()
            self.measure()
            return Stop(f"{got} (compression or a wrong attenuator state); undone", True, False)
        return None


ATT_MIN_DB: dict[str, float] = {}  # lowest setting allowed per attenuator PV (--dac-min-db)


def set_att(chk, att, name, value):
    if value < ATT_MIN_DB.get(name, 0.0):  # the callers clamp; this is the safety net
        raise ValueError(f"{name} = {value} dB is below its minimum {ATT_MIN_DB[name]} dB")
    chk.put(name, value)
    att[name] = value


def approach(meter, chk, att, settings):
    """
    Bring attenuators to the settings {name: dB}: raise at once (always safe), lower in guarded steps of at most
    MAX_STEP_DB. Returns None when reached, else the first Stop (a kept step stays applied).
    """
    for name, target in settings.items():
        if target > att[name]:
            set_att(chk, att, name, target)
    meter.measure()
    for name, target in settings.items():
        if att[name] > target and name in meter.faulty:
            return Stop(f"{name} failed its sweep: not lowered to {target} dB", False, False)
        while att[name] > target:
            prev = att[name]
            new = max(target, prev - MAX_STEP_DB)
            stop = meter.raise_level(
                lambda n=name, v=new: set_att(chk, att, n, v),
                lambda n=name, v=prev: set_att(chk, att, n, v),
                prev - new,
                f"{name} {prev} -> {new} dB",
            )
            if stop:
                return stop
    return None


def sweep_attenuator(meter, chk, att, name, hold, step_db, floor, record=None):
    """
    Sweep one attenuator from 31.5 dB down, the others of the path at hold; print the table, return ok. With record (a
    list), append {name, ok, slope, ref_db, rows: [(setting, level dB, error, limit, usable)]} for the plot.
    """
    lowest = ATT_MIN_DB.get(name, 0.0)
    others_text = ", ".join(f"{n} = {v}" for n, v in hold.items() if n != name)
    print(f"\n{name}: 31.5 -> {lowest} dB, held: {others_text} dB")
    set_att(chk, att, name, ATT_MAX_DB)
    others = {n: v for n, v in hold.items() if n != name}
    stop = approach(meter, chk, att, others)
    if stop:  # the sweep is relative: go on with the others where they are
        print(f"  hold values not reached ({stop.why}); the others stay at {[att[n] for n in others]} dB")
    settings = sorted(set(np.arange(ATT_MAX_DB, 0, -step_db).round(1)) | {16, 8, 4, 2, 1, 0.5, 0}, reverse=True)
    settings = sorted({v for v in settings if v >= lowest} | {lowest}, reverse=True)
    points = [(ATT_MAX_DB, meter.measure(), meter.peak, "")]
    faults = []
    for value in settings[1:]:
        prev = att[name]
        stop = meter.raise_level(
            lambda v=value: set_att(chk, att, name, v),
            lambda v=prev: set_att(chk, att, name, v),
            prev - value,
            f"{name} {prev} -> {value} dB",
        )
        if stop and stop.fault:
            faults.append(stop.why)
        if stop and not stop.kept:
            print(f"  stopped: {stop.why}")
            break
        points.append((value, meter.level, meter.peak, "  <- level fell" if stop else ""))
    if att[name] < hold[name]:
        set_att(chk, att, name, hold[name])  # back up to the hold value; never lower it here (unguarded)

    ref_db, ref_level = points[-1][:2]  # the lowest setting reached
    # HMC1122 accuracy: +-(0.1 dB + 4 % of the state) from the 0 dB state; here from the lowest setting reached
    print(f"  {'setting':>8s} {'level':>9s} {'peak':>7s} {'atten.':>8s} {'error':>7s} {'limit':>6s}")
    print(f"  {'[dB]':>8s} {'[dB cnt]':>9s} {'[cnt]':>7s} {'[dB]':>8s} {'[dB]':>7s} {'[dB]':>6s}")
    fit_x, fit_y, bad, rows = [], [], [], []
    for value, level, peak, note in points:
        measured = db(ref_level) - db(level)
        error = measured - (value - ref_db)
        limit = 0.1 + 0.04 * abs(value - ref_db) + MARGIN_DB
        usable = db(level) - floor > FLOOR_MARGIN_DB  # closer to the floor the noise moves the level
        if not usable:
            note += "  near the floor, not used"
        elif abs(error) > limit:
            bad.append(float(value))
            note += "  <- out of spec"
        print(f"  {value:8.1f} {db(level):9.2f} {peak:7.0f} {measured:8.2f} {error:+7.2f} {limit:6.2f}{note}")
        rows.append((float(value), float(db(level)), float(error), limit, bool(usable)))
        if usable:
            fit_x.append(value)
            fit_y.append(db(level))
    slope = np.polyfit(fit_x, fit_y, 1)[0] if len(fit_x) >= 3 else float("nan")
    if len(fit_x) < 3:
        print("  too few points above the floor: raise --amp or lower --hold-db")
    ok = abs(slope + 1) < 0.05 and not bad and not faults
    if bad or faults:
        meter.faulty.add(name)
    print(
        f"  [{'PASS' if ok else 'FAIL'}] {name}: range {points[0][0]} -> {ref_db} dB, slope {slope:.3f} dB/dB "
        f"(-1 +- 0.05), states out of spec: {bad or 'none'}, steps that did not follow: {len(faults)}"
    )
    if record is not None:
        record.append({"name": name, "ok": ok, "slope": float(slope), "ref_db": float(ref_db), "rows": rows})
    return ok


def sweep_amplitude(meter, chk, dac, amp_start, amp_max, where=""):
    """
    Raise the DAC CW amplitude in 3 dB steps; the level must follow. Returns (ok, the amplitude it ends at, {amplitude:
    (gain error dB, phase change deg)} from the first amplitude).
    """
    print(f"\nDAC{dac} amplitude {amp_start:.4f} -> up to {amp_max} in 3 dB steps{where}")

    def set_amp(v):
        chk.put(f"DAC{dac}:cw:amp", v)
        chk.put("DAC:apply", 1)

    amp = amp_start
    set_amp(amp)  # lower than the amplitude before: safe
    rows = [(amp, meter.measure(), meter.peak, meter.phase)]
    stop = None
    while amp * 10 ** (3 / 20) <= amp_max + 1e-9:
        new = round(amp * 10 ** (3 / 20), 4)
        stop = meter.raise_level(lambda v=new: set_amp(v), lambda v=amp: set_amp(v), float(db(new / amp)), f"{new}")
        if stop:
            break
        amp = new
        rows.append((amp, meter.level, meter.peak, meter.phase))
    print(f"  {'amp':>7s} {'level':>9s} {'peak':>7s} {'error':>7s} {'phase':>7s}")
    print(f"  {'[FS]':>7s} {'[dB cnt]':>9s} {'[cnt]':>7s} {'[dB]':>7s} {'[deg]':>7s}")
    worst = 0.0
    curve = {}
    for a, level, peak, phase in rows:
        error = float((db(level) - db(rows[0][1])) - db(a / rows[0][0]))
        dphase = (phase - rows[0][3] + 180) % 360 - 180
        worst = max(worst, abs(error))
        curve[a] = (error, dphase)
        print(f"  {a:7.4f} {db(level):9.2f} {peak:7.0f} {error:+7.2f} {dphase:+7.1f}")
    if stop:
        print(f"  stopped at amplitude {stop.why}")
    ok = worst < 0.5 and not (stop and stop.fault)
    print(f"  [{'PASS' if ok else 'FAIL'}] level follows the DAC amplitude to {worst:.2f} dB (< 0.5) up to {amp}")
    return ok, amp, curve


def compare_amplitude_sweeps(sweeps, path):
    """
    Where the gain error of the amplitude sweeps comes from: a stage sees a signal that depends on the DAC amplitude
    and on the attenuators ahead of it only, so its error curve changes with those attenuators and not with the ones
    behind it.
    """
    common = set.intersection(*(set(curve) for _, curve in sweeps))
    if not common:
        return
    top = max(common)
    print(f"\namplitude sweeps compared at amplitude {top}: (ADC att0, ADC att1, DAC att0) -> gain error, phase change")
    for setting, curve in sweeps:
        error, dphase = curve[top]
        print(f"  {', '.join(f'{setting[n]:4.1f}' for n in path)} dB: {error:+6.2f} dB {dphase:+7.1f} deg")

    def spread(differs):  # largest difference between sweeps whose settings differ only in the attenuators given
        d = [
            abs(c1[top][0] - c2[top][0])
            for i, (s1, c1) in enumerate(sweeps)
            for s2, c2 in sweeps[i + 1 :]
            if all((s1[n] == s2[n]) != (n in differs) for n in path)
        ]
        return max(d) if d else None

    by_dac, by_adc = spread({path[2]}), spread({path[0], path[1]})
    for what, d in (("DAC attenuator", by_dac), ("ADC attenuators", by_adc)):
        if d is not None:
            print(f"  changing only the {what}: the error changes by {d:.2f} dB")
    if by_dac is not None and by_dac < 0.3:
        print(
            "  the error does not depend on the DAC attenuator: it arises ahead of it (DAC, TX stage before the "
            "attenuator)" + ("" if by_adc is None or by_adc < 0.3 else "; it also depends on the ADC attenuators?")
        )
    elif by_dac is not None:
        if by_adc is not None and by_adc >= 0.3:
            print("  the error depends on the ADC attenuators: it arises behind them (RX amplifier or ADC)")
        else:
            print("  the error depends on the DAC attenuator: it arises behind it (TX amplifier, cable, RX input)")


def plot_results(filename, title, att_records, sweeps, amp_ok, path, floor):
    """
    One figure of the results: level and attenuation error of each attenuator sweep (the error against the attenuation
    from the lowest setting reached, with the HMC1122 limit), gain error and phase change of each amplitude sweep.
    """
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    if att_records:
        fig, ((ax_lvl, ax_err), (ax_gain, ax_phs)) = plt.subplots(2, 2, figsize=(13, 9))
    else:  # --amp-only
        fig, (ax_gain, ax_phs) = plt.subplots(1, 2, figsize=(13, 4.8))
        ax_lvl = ax_err = None
    fig.suptitle(title)
    if ax_lvl is not None and ax_err is not None:
        for rec in att_records:
            x, level, error, _, usable = (np.array(v) for v in zip(*rec["rows"], strict=True))
            label = f"{rec['name']}: slope {rec['slope']:.3f}, {'PASS' if rec['ok'] else 'FAIL'}"
            ax_lvl.plot(x, level, "o-", ms=3, label=label)
            line = ax_err.plot(x[usable] - rec["ref_db"], error[usable], "o-", ms=3, label=label)[0]
            out = usable & (np.abs(error) > np.array(rec["rows"])[:, 3])
            ax_err.plot(x[out] - rec["ref_db"], error[out], "x", ms=9, color=line.get_color())
        ax_lvl.axhline(floor, color="gray", ls=":", label="floor (DAC off)")
        ax_lvl.axhline(floor + FLOOR_MARGIN_DB, color="gray", ls="--", label="checked above this")
        steps = np.linspace(0, ATT_MAX_DB, 64)
        limit = 0.1 + 0.04 * steps + MARGIN_DB
        ax_err.fill_between(steps, -limit, limit, color="gray", alpha=0.2, label="limit: 0.1 dB + 4 % + 0.2 dB")
        ax_lvl.set(xlabel="attenuator setting [dB]", ylabel="ADC level [dB counts]", title="attenuator sweeps")
        ax_err.set(
            xlabel="nominal attenuation from the lowest setting [dB]",
            ylabel="measured - nominal [dB]",
            title="attenuation error (x: out of spec)",
        )
    for (setting, curve), ok in zip(sweeps, amp_ok, strict=True):
        amps = np.array(sorted(curve))
        label = f"{', '.join(f'{setting[n]:g}' for n in path)} dB: {'PASS' if ok else 'FAIL'}"
        ax_gain.semilogx(amps, [curve[a][0] for a in amps], "o-", ms=4, label=label)
        ax_phs.semilogx(amps, [curve[a][1] for a in amps], "o-", ms=4, label=label)
    if sweeps:
        ax_gain.axhspan(-0.5, 0.5, color="gray", alpha=0.2, label="limit +-0.5 dB")
    ax_gain.set(
        xlabel="DAC amplitude [full scale]",
        ylabel="level change - amplitude change [dB]",
        title="amplitude sweeps: gain error (ADC att0, att1, DAC att0)",
    )
    ax_phs.set(xlabel="DAC amplitude [full scale]", ylabel="phase change [deg]", title="amplitude sweeps: AM-PM")
    for ax in (a for a in (ax_lvl, ax_err, ax_gain, ax_phs) if a is not None):
        ax.grid(True, which="both", alpha=0.3)
        if ax.get_legend_handles_labels()[0]:
            ax.legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(filename, dpi=120)
    plt.close(fig)
    print(f"  plot: {filename}")


def approach_target(meter, chk, att, path, hold, target, tol_db):
    """From the hold values toward the target settings; the level must follow the total attenuation. Returns ok."""
    print(f"\napproach {', '.join(f'{n} = {v}' for n, v in target.items())} dB")
    approach(meter, chk, att, hold)
    start_level, start_total = meter.measure(), sum(att[n] for n in path)
    stop = approach(meter, chk, att, target)
    total = sum(att[n] for n in path)
    predicted = db(start_level) + (start_total - total)
    reached = stop is None
    print(
        f"  {'reached' if reached else 'stopped at'} {', '.join(f'{n} = {att[n]}' for n in path)} dB: level "
        f"{db(meter.level):.2f} dB counts ({meter.level:.0f} counts), peak {meter.peak:.0f}; linear prediction from "
        f"the hold values {predicted:.2f} dB counts"
    )
    if stop:
        print(f"  {stop.why}")
    ok = not (stop and stop.fault) and abs(db(meter.level) - predicted) < tol_db
    what = "target reached" if reached else "no compression up to the safety limit"
    print(f"  [{'PASS' if ok else 'FAIL'}] {what if ok else 'the level does not follow the attenuation'}")
    return ok


def main():
    parser = argparse.ArgumentParser(description="Range and linearity of the front-end attenuators of a loopback.")
    parser.add_argument("--prefix", default="MIMO_5G_LBL208", help="IOC PV prefix (the overlay name)")
    parser.add_argument("--dac", type=int, default=6, help="DAC of the loopback cable")
    parser.add_argument("--adc", type=int, default=7, help="ADC of the loopback cable")
    parser.add_argument("--rf-mhz", type=float, default=3000.0, help="DAC and ADC mixer RF frequency")
    parser.add_argument("--amp", type=float, default=0.25, help="DAC CW amplitude (fraction of full scale)")
    parser.add_argument("--amp-max", type=float, default=1.0, help="largest DAC amplitude of the amplitude sweep")
    parser.add_argument("--hold-db", type=float, default=10.0, help="path attenuators not under test")
    parser.add_argument("--dac-min-db", type=float, default=15.0, help="never set the DAC attenuator below this")
    parser.add_argument("--step-db", type=float, default=2.0, help="sweep step (the single-bit states are added)")
    parser.add_argument(
        "--max-counts", type=float, default=16000.0, help="limit of the ADC I/Q peak (int16, full scale 32767)"
    )
    parser.add_argument("--tol-db", type=float, default=1.0, help="a step that misses its level change by more stops")
    parser.add_argument("--target", help="ADC att0,att1,DAC att0 in dB to approach at the end, e.g. 0,2,5")
    parser.add_argument(
        "--amp-holds",
        help="more attenuator settings 'ADC att0,att1,DAC att0' for the amplitude sweep, separated by ';', "
        "e.g. '10,10,25;20,20,15': the gain error then shows where it arises",
    )
    parser.add_argument("--amp-only", action="store_true", help="skip the attenuator sweeps")
    parser.add_argument(
        "--att-only", action="store_true", help="skip the amplitude sweep: the DAC stays at --amp throughout"
    )
    parser.add_argument(
        "--plot",
        nargs="?",
        const="auto",
        help="save the results as a PNG (default name ffe_linearity_DAC<n>_ADC<n>_<time>.png)",
    )
    parser.add_argument("--settle", type=float, default=1.5, help="seconds to wait for fresh captures")
    args = parser.parse_args()
    if args.amp_only and args.att_only:
        parser.error("--amp-only and --att-only exclude each other")

    chk = IocDacCheck(args.prefix, settle_s=args.settle)
    if not chk.exists("ffe:status"):
        sys.exit(f"no front-end PVs with prefix {args.prefix} (ffe:status not found)")
    chk.t_dsp = np.asarray(chk.get("DSP:TWF"), dtype=float)
    n_adc = chk.count_channels("ADC{}:IWF")
    n_dac = chk.count_channels("rfdc_mixer:DAC{}:rf_freq_mhz")
    att_pvs = find_att_pvs(chk, n_adc, n_dac)
    path = [f"ffe:ADC{args.adc}:att0", f"ffe:ADC{args.adc}:att1", f"ffe:DAC{args.dac}:att0"]
    missing = [n for n in path if n not in att_pvs]
    if missing:
        sys.exit(f"no attenuator PVs {missing}: is DAC{args.dac} on an SPI slice?")
    ATT_MIN_DB[path[2]] = args.dac_min_db
    amp_holds = []
    for text in args.amp_holds.split(";") if args.amp_holds else []:
        setting = dict(zip(path, (float(v) for v in text.split(",")), strict=True))
        if setting[path[2]] < args.dac_min_db:
            print(f"--amp-holds: {path[2]} raised to {args.dac_min_db} dB (--dac-min-db)")
            setting[path[2]] = args.dac_min_db
        amp_holds.append(setting)
    target = None
    if args.target:
        target = dict(zip(path, (float(v) for v in args.target.split(",")), strict=True))
        if target[path[2]] < args.dac_min_db:
            print(f"--target: {path[2]} raised to {args.dac_min_db} dB (--dac-min-db)")
            target[path[2]] = args.dac_min_db
    print(
        f"{args.prefix}: DAC{args.dac} -> ADC{args.adc} at {args.rf_mhz} MHz, amplitude {args.amp}, "
        f"I/Q peak limit {args.max_counts:.0f} counts, step tolerance {args.tol_db} dB, "
        f"DAC attenuator >= {args.dac_min_db} dB"
    )

    meter = LoopbackMeter(chk, args.adc, args.max_counts, args.tol_db)
    state = save_state(chk, att_pvs, n_dac)
    results = []
    att_records, sweeps, amp_ok, floor = [], [], [], float("nan")
    try:
        att = {}
        for name in att_pvs:  # everything at the maximum before the DAC plays
            set_att(chk, att, name, ATT_MAX_DB)
        for c in ("dac", "adc"):
            chk.put(f"rfdc_mixer:{c}_rf_freq_mhz", args.rf_mhz)
        for n in range(n_dac):
            chk.put(f"DAC{n}:cw:amp", args.amp if n == args.dac else 0.0)
            chk.put(f"DAC{n}:cw:phase", 0.0)
        set_modes(chk, n_dac, "CW")

        chk.put("rf_control:dac_enable", state["dac_enable"] & ~1)
        floor = db(meter.measure())
        floor_peak = meter.peak
        meter.floor_db = floor
        chk.put("rf_control:dac_enable", state["dac_enable"] | 1)
        all_max = db(meter.measure())
        print(f"\nfloor (DAC off): {floor:.1f} dB counts, peak {floor_peak:.0f} counts")
        print(f"every attenuator at 31.5 dB: {all_max:.1f} dB counts, peak {meter.peak:.0f} counts")
        if meter.peak > args.max_counts:
            sys.exit("the peak is above the limit with every attenuator at 31.5 dB: lower --amp")

        hold = {n: max(args.hold_db, ATT_MIN_DB.get(n, 0.0)) for n in path}
        att_ok = []
        if not args.amp_only:
            att_ok = [sweep_attenuator(meter, chk, att, n, hold, args.step_db, floor, att_records) for n in path]
        results += att_ok
        if att_ok and not any(att_ok):
            print(
                "\n  all three fail: if their errors look alike, the cause is common to the path (compression at the "
                "higher levels); rerun with a lower --amp or a higher --hold-db and compare"
            )
        elif not all(att_ok):
            failed = ", ".join(n for n, ok in zip(path, att_ok, strict=True) if not ok)
            print(f"\n  only {failed} failed: suspect that chip or its control, not the path (it is not lowered again)")

        def set_amp(v):
            chk.put(f"DAC{args.dac}:cw:amp", v)
            chk.put("DAC:apply", 1)

        if not args.att_only:  # the amplitude sweeps; --att-only keeps the DAC at --amp throughout
            amp = amp_start = min(args.amp, args.amp_max) / 4
            for setting in [hold, *amp_holds]:
                set_amp(amp_start)  # lower: safe, and the attenuators are lowered from there
                stop = approach(meter, chk, att, setting)
                if stop:
                    print(f"\nsettings not reached for the amplitude sweep ({stop.why})")
                where = f", {', '.join(f'{n} = {att[n]}' for n in path)} dB"
                ok, amp, curve = sweep_amplitude(meter, chk, args.dac, amp_start, args.amp_max, where)
                results.append(ok)
                amp_ok.append(ok)
                sweeps.append(({n: att[n] for n in path}, curve))
            if len(sweeps) > 1:
                compare_amplitude_sweeps(sweeps, path)

            if args.amp <= amp:
                set_amp(args.amp)  # lower: safe
                meter.measure()
            else:
                stop = meter.raise_level(
                    lambda: set_amp(args.amp), lambda: set_amp(amp), float(db(args.amp / amp)), f"amplitude {args.amp}"
                )
                if stop and not stop.kept:
                    sys.exit(f"could not return to amplitude {args.amp}: {stop.why}")

        if target:
            results.append(approach_target(meter, chk, att, path, hold, target, args.tol_db))
    finally:
        print("\n  restoring the IOC state")
        restore_state(chk, state, n_dac)
        if args.plot and (att_records or sweeps):  # also the part done before a failure
            filename = args.plot
            if filename == "auto":
                filename = f"ffe_linearity_DAC{args.dac}_ADC{args.adc}_{time.strftime('%Y%m%d_%H%M%S')}.png"
            title = (
                f"{args.prefix}: DAC{args.dac} -> ADC{args.adc} at {args.rf_mhz} MHz, amplitude {args.amp}, "
                f"{time.strftime('%Y-%m-%d %H:%M')}, {sum(results)}/{len(results)} passed"
            )
            plot_results(filename, title, att_records, sweeps, amp_ok, path, floor)
    print(f"\n{sum(results)}/{len(results)} passed")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
