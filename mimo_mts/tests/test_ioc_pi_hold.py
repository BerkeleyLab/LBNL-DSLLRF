"""
Check the PI hold of the core (loopN_pi_hold, uspas_llrf_core 0.2.0) with both loops closed on a pulse and feed-forward
tables, without modulation tables, through the PVs of a running IOC. Cable and options as for test_ioc_ff.py.
Takes about 80 s.

    EPICS_CA_AUTO_ADDR_LIST=NO EPICS_CA_NAME_SERVERS=localhost:5064 EPICS_CA_MAX_ARRAY_BYTES=10000000 \
        python3 mimo_mts/tests/test_ioc_pi_hold.py --prefix ALS_LLRF_LBL208 --dac 6 --adc 7 --trig-src Int \
        --atten ADC7:att0=10,ADC7:att1=2,DAC6:att0=15

1. Open loop, as in test_ioc_ff.py: gain and phase from the DAC to the ADC, which give the constant feed-forward tables
   that bring the pulse to --target and --phase.
2. Closed loop with the hold at 0: the overshoot of a PI that starts before the pulse is measured (printed only).
3. Closed loop with the hold at --hold-ns, the loop delay: on target from the start of the pulse.
4. The setpoints changed to --target2 and --phase2, tables and hold untouched: the pulse starts where the tables put it
   and the PIs bring it to the new setpoints.
5. With --scan: other holds, in ns from --hold-ns.

At the end the drive is turned off, the loop opened, the tables zeroed and the registers put back.
"""

import argparse
import time

import numpy as np

from mimo_mts.tests.test_ioc_ff import (
    DT_NS,
    FF_LEN,
    TX_ATT_MIN_DB,
    Loop,
    edge,
    open_loop,
    pulses,
    smooth,
    wrap,
)
from mimo_mts.tests.test_ioc_llrf5g import Rig, check, results

FLAT = slice(1500, 3500)  # samples after the edge: 6 to 14 us
SKIP = 12  # samples after the edge left to the edge itself and the 9-sample average: 48 ns


def settled_ns(dev, limit):
    """Time after the edge from which the deviation stays within the limit."""
    late = np.flatnonzero(np.abs(dev) > limit)
    return (SKIP + (late[-1] + 1 if len(late) else 0)) * DT_NS


def set_hold(loop, ns):
    """Set the hold and wait for its read-back, which the IOC refreshes every 0.5 s or so."""
    loop.set("pi_hold", ns)
    end = time.monotonic() + 3
    while True:
        back = loop.rig.get(f"rf_control:loop{loop.n}:pi_hold:RBV")
        ok = abs(back - ns) < DT_NS / 2 + 1e-6
        if ok or time.monotonic() > end:
            return ok, f"{back:.0f} ns"
        time.sleep(0.2)


def measure(rig, seconds, label, target, phase):
    """Print and return the averaged pulse's deviation from the setpoints (% and deg), None if there is no pulse."""
    a, p = pulses(rig, seconds)
    p = phase + wrap(p - phase)
    am, pm = a.mean(0), p.mean(0)
    start = edge(am, target)
    if start < 0 or start + FLAT.stop > len(am):
        check(f"{label}: pulse seen", False)
        return None
    da = 100 * (smooth(am)[start + SKIP : start + FLAT.stop] / target - 1)
    dp = smooth(pm)[start + SKIP : start + FLAT.stop] - phase
    out = dict(
        amp=a,
        phs=p,
        da=da,
        dp=dp,
        flat_amp=am[start:][FLAT].mean(),
        flat_phs=pm[start:][FLAT].mean(),
        spread=p[:, start + 100 : start + 200].mean(1).std(),
    )
    print(f"  {label}: {len(a)} pulses, flat top {out['flat_amp']:.2f} counts, {out['flat_phs']:.3f} deg")
    print(f"    amplitude {da.min():+.2f}% to {da.max():+.2f}%, within 1% from {settled_ns(da, 1):.0f} ns")
    print(f"    phase {dp.min():+.2f} to {dp.max():+.2f} deg, within 1 deg from {settled_ns(dp, 1):.0f} ns")
    print(f"    phase from pulse to pulse at 0.4 to 0.8 us: {out['spread']:.2f} deg rms")
    return out


def check_flat(m, label, target, phase):
    check(f"{label}: flat top amplitude within 0.5%", abs(m["flat_amp"] / target - 1) < 0.005)
    check(f"{label}: flat top phase within 0.5 deg", abs(m["flat_phs"] - phase) < 0.5)


def closed_loop(rig, loop, args, ff_amp, ph):
    ff_phs = float(wrap(args.phase - ph))
    print(f"== closed loop, target {args.target:.0f} counts, {args.phase:.0f} deg")
    loop.drive(False)
    ok = loop.table("ff:amp:dac", FF_LEN, (0, FF_LEN, ff_amp))
    ok &= loop.table("ff:phs", FF_LEN, (0, FF_LEN, ff_phs))
    check("tables read back as written", ok, f"feed-forward {ff_amp:.0f} DAC counts, {ff_phs:.2f} deg")
    # the core clamps the drive, feed-forward included: without room above it, hold 0 would show no overshoot
    check(
        "drive limit leaves room for a 50% overshoot",
        1.5 * ff_amp <= args.max_drive,
        f"{args.max_drive / ff_amp:.2f} times the feed-forward; lower --target if this fails",
    )
    # the register reads back only with a core that has it
    has_hold, detail = set_hold(loop, args.hold_ns)
    check("pi_hold reads back", has_hold, detail)
    zeroed, detail = set_hold(loop, 0)
    check("pi_hold back to 0", zeroed, detail)
    if not (ok and has_hold and zeroed):
        return
    loop.close_amp(args.target)
    loop.set("phs", args.phase)
    loop.put("phs_enable", 1)
    loop.drive(True)

    saved = {}
    m = saved["hold0"] = measure(rig, 10, "hold 0", args.target, args.phase)
    if m:
        check_flat(m, "hold 0", args.target, args.phase)

    set_hold(loop, args.hold_ns)
    label = f"hold {args.hold_ns:.0f} ns"
    m = saved["hold"] = measure(rig, args.seconds, label, args.target, args.phase)
    if m:
        check_flat(m, label, args.target, args.phase)
        early = slice(0, 1500 - SKIP)  # to 6 us
        check(f"{label}: amplitude within 1.5% from 48 ns", np.abs(m["da"][early]).max() < 1.5)
        check(f"{label}: phase within 2 deg from 48 ns", np.abs(m["dp"][early]).max() < 2)

    print(f"== second setpoint, {args.target2:.0f} counts, {args.phase2:.0f} deg, tables and hold untouched")
    loop.set("amp", args.target2)
    loop.set("phs", args.phase2)
    m = saved["second"] = measure(rig, 8, "second setpoint", args.target2, args.phase2)
    if m:
        check_flat(m, "second setpoint", args.target2, args.phase2)
        # past the setpoint, seen from the level of the tables
        side_a, side_p = np.sign(args.target - args.target2), np.sign(args.phase - args.phase2)
        past_a, past_p = max(0.0, (-side_a * m["da"]).max()), max(0.0, (-side_p * m["dp"]).max())
        print(f"    past the setpoint by at most {past_a:.2f}% and {past_p:.2f} deg")

    if args.scan:
        print("== other holds, first setpoint")
        loop.set("amp", args.target)
        loop.set("phs", args.phase)
        for offset in args.scan:
            ns = max(args.hold_ns + offset, 0)
            set_hold(loop, ns)
            saved[f"scan{ns:.0f}"] = measure(rig, 6, f"hold {ns:.0f} ns", args.target, args.phase)
    if args.save:
        np.savez(args.save, **{f"{k}_{x}": m[x] for k, m in saved.items() if m for x in ("amp", "phs")})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--prefix", default="ALS_LLRF_ZCU208")
    ap.add_argument("--loop", type=int, choices=(0, 1), default=0, help="loop n and its drive n")
    ap.add_argument("--dac", type=int, default=6)
    ap.add_argument("--adc", type=int, default=None, help="default: the same as --dac")
    ap.add_argument("--trig-src", default=None, help="trigger source during the test, e.g. Int without an EVR fiber")
    ap.add_argument("--atten", default=None, help="LBL208 ffe:* attenuators in dB, e.g. ADC7:att0=10,DAC6:att0=15")
    ap.add_argument("--drive", type=float, default=12000, help="open-loop drive in DAC counts")
    ap.add_argument("--max-drive", type=float, default=20000, help="drive limit in DAC counts, open and closed loop")
    ap.add_argument("--target", type=float, default=400, help="closed-loop amplitude in ADC counts")
    ap.add_argument("--phase", type=float, default=45, help="closed-loop phase in deg")
    ap.add_argument("--target2", type=float, default=330, help="second amplitude setpoint in ADC counts")
    ap.add_argument("--phase2", type=float, default=60, help="second phase setpoint in deg")
    ap.add_argument("--hold-ns", type=float, default=456, help="the PI hold: 41 clocks of 4 ns + the external delay")
    ap.add_argument("--scan", type=lambda s: [float(x) for x in s.split(",")], default=[],
                    help="other holds to measure, in ns from --hold-ns, 9 s each: --scan=-80,-40,40,80")  # fmt: skip
    ap.add_argument("--seconds", type=float, default=16, help="duration of the average with the hold")
    ap.add_argument("--save", default=None, help="write the closed-loop pulses to this .npz file")
    args = ap.parse_args()
    if args.adc is None:
        args.adc = args.dac
    attens = [(name, float(db)) for name, db in (x.split("=") for x in args.atten.split(","))] if args.atten else []
    for name, db in attens:
        if name.startswith("DAC") and db < TX_ATT_MIN_DB:
            ap.error(f"{name}={db}: TX attenuators stay at {TX_ATT_MIN_DB} dB or more")

    rig = Rig(args.prefix, args.dac, args.adc)
    loop = Loop(rig, args.loop)
    n = args.loop
    # all that the test changes, by raw register; the drive, the loop enables and the tables end at 0
    names = [loop.reg(x) for x in ("amp_setpoint", "phs_setpoint", "max_amp_setpoint", "pulse_start", "pulse_high_len",
                                   "pulse_res_shift", "Kp_amp", "Ki_amp", "Kp_phs", "Ki_phs", "adc_chan",
                                   "pi_hold")]  # fmt: skip
    names += [f"rf_control:drv{n}_pulse_mode", "rf_control:dac_src", "rf_control:wave_trig_sel"]
    names += [f"ffe:{name}" for name, _ in attens]
    cals = [f"rf_control:loop{n}:amp:{x}" for x in ("drive_cal", "field_cal")]
    saved = [(name, rig.get(name)) for name in cals + names]
    try:
        loop.drive(False)
        loop.open()
        check("tables cleared", loop.clear_tables())
        for name in cals:  # the test's amplitudes are in counts
            rig.put(name, 1)
        if args.trig_src:
            rig.put("rf_control:trig_src", args.trig_src)
        for name, db in attens:
            rig.put(f"ffe:{name}", db)
        rig.put("rf_control:dac_src", 0)
        rig.put(f"rf_control:DAC{args.dac}:src", n + 1)
        rig.put(f"rf_control:drv{n}_pulse_mode", 1)
        for name, value in (("adc_chan", args.adc), ("pulse_start", 0), ("pulse_res_shift", 0), ("Kp_amp", 50),
                            ("Ki_amp", 800), ("Kp_phs", 50), ("Ki_phs", 200), ("pi_hold", 0)):  # fmt: skip
            loop.put(name, value)
        loop.set("pulse_len", 15000)
        loop.set("max_amp:dac", args.max_drive)
        loop.set("phs", 0)
        loop.set("amp", args.drive)
        found = open_loop(rig, loop, args)
        if found:
            closed_loop(rig, loop, args, *found)
        else:
            check("closed loop", False, "not run: the open loop is not as expected")
    finally:
        loop.drive(False)
        loop.open()
        loop.clear_tables()
        for name, value in saved:
            rig.put(name, value)
        print("drive off, loop open, tables zero, settings restored")
    bad = [name for name, ok in results if not ok]
    print(f"\n{len(results) - len(bad)}/{len(results)} passed" + (f"; FAILED: {bad}" if bad else ""))


if __name__ == "__main__":
    main()
