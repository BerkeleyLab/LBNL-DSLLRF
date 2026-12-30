"""
Check the feed-forward and setpoint modulation tables of the core (llrf_mts_5g), in open loop and with the loop closed
on a pulse, through the PVs of a running IOC. Runs on any host that reaches the IOC, with a cable from --dac to --adc
as for test_ioc_llrf5g.py.

    EPICS_CA_AUTO_ADDR_LIST=NO EPICS_CA_NAME_SERVERS=localhost:5064 EPICS_CA_MAX_ARRAY_BYTES=10000000 \
        python3 mimo_mts/tests/test_ioc_ff.py --prefix ALS_LLRF_LBL208 --dac 6 --adc 7 --trig-src Int \
        --atten ADC7:att0=10,ADC7:att1=2,DAC6:att0=15

1. Open loop: the constant drives --drive and 1.25 * --drive give the gain and phase from the DAC to the ADC. The gain
   can depend on the level (LBL208: 3% more at 15000 than at 12000 DAC counts).
2. Open loop with a feed-forward step in amplitude (+25%, 4 to 8 us) and in phase (+30 deg, 8 to 12 us). The amplitude
   has to be that of the 1.25 * --drive setpoint. The test stops here if the steps are not seen as written.
3. Closed loop: a constant feed-forward table brings the pulse to the target from its first sample, and the modulation
   table holds the amplitude setpoint at 0 for the first --mod-len entries (4 ns each), the loop delay, so that the PI
   does not act before the pulse is seen. The average of --seconds of pulses is compared with the target.

--pause waits for Enter with the loop closed, e.g. for screenshots. At the end the drive is turned off, the loop opened,
the tables zeroed and the registers put back.
"""

import argparse
import time

import numpy as np

from mimo_mts.tests.test_ioc_llrf5g import Rig, check, epics, results

DT_NS = 4.0  # DSP waveforms and table entries
TX_ATT_MIN_DB = 15  # least TX attenuation allowed on the LBL208
FF_LEN, MOD_LEN = 4096, 16384


def wrap(deg):
    return (np.asarray(deg) + 180.0) % 360.0 - 180.0


def smooth(x):
    return np.convolve(x, np.ones(9) / 9, "same")


class Loop:
    """PVs of one loop and its drive."""

    def __init__(self, rig, n):
        self.rig, self.n = rig, n

    def reg(self, name):
        return f"rf_control:loop{self.n}_{name}"

    def put(self, name, value):
        self.rig.put(self.reg(name), value)

    def set(self, key, value):
        self.rig.put(f"rf_control:loop{self.n}:{key}", value)

    def drive(self, on):
        self.rig.put(f"rf_control:soft_drive{self.n}_enable", int(on), settle=1.0 if on else 0.2)

    def table(self, key, depth, *steps):
        """Write a table: 0, then (first, last, value) for each step; False if the read-back differs."""
        t = np.zeros(depth)
        for first, last, value in steps:
            t[first:last] = value
        self.set(key, t)
        back = np.asarray(self.rig.get(f"rf_control:loop{self.n}:{key}:RBV"), float)
        return len(back) == depth and np.abs(back - t).max() < 0.5

    def clear_tables(self):
        return all(
            [self.table(key, depth) for key, depth in
             (("ff:amp:dac", FF_LEN), ("ff:phs", FF_LEN), ("mod:amp:adc", MOD_LEN), ("mod:phs", MOD_LEN))]
        )  # fmt: skip

    def close_amp(self, target):
        """Close the amplitude loop on target; with the drive off, as the setpoint keeps its number."""
        self.set("amp", target)
        self.set("amp:loop", 1)

    def open(self):
        self.set("amp:loop", 0)
        for name in ("phs_enable", "amp_mod_enable", "phs_mod_enable"):
            self.put(name, 0)


def pulses(rig, seconds):
    """Different captures of the ADC over some seconds: amplitude in counts and phase in deg, one row per pulse."""
    pv_a, pv_p = (epics.PV(f"{rig.P}DSP:ADC{rig.adc}:{x}WF", auto_monitor=False) for x in "AP")
    for pv in (pv_a, pv_p):
        if not pv.wait_for_connection(5):
            raise RuntimeError(f"{pv.pvname} not connected")
    time.sleep(2.5)  # captures from before the last change
    amp, phs = [], []
    end = time.monotonic() + seconds
    while time.monotonic() < end or not amp:
        a, p = (pv.get(timeout=5, use_monitor=False) for pv in (pv_a, pv_p))
        if a is None or p is None:
            raise RuntimeError("waveform read timed out")
        if not amp or not np.array_equal(a, amp[-1]):
            amp.append(np.array(a, float))
            phs.append(np.array(p, float))
        time.sleep(0.35)
    return np.array(amp), np.array(phs)


def edge(amp, level):
    """First sample above half of level."""
    on = np.flatnonzero(amp > level / 2)
    return int(on[0]) if len(on) else -1


def mean_phs(phs):
    return float(np.degrees(np.angle(np.exp(1j * np.radians(phs)).mean())))


def section(amp, phs, start, t0_us, t1_us):
    """Mean amplitude and phase between two times after the edge."""
    s = slice(start + int(t0_us * 1e3 / DT_NS), start + int(t1_us * 1e3 / DT_NS))
    return amp[:, s].mean(), mean_phs(phs[:, s])


def open_loop(rig, loop, args):
    print("== open loop, constant drive")
    loop.drive(True)
    a, p = pulses(rig, 3)
    start = edge(a.mean(0), np.percentile(a.mean(0), 95))
    m, ph = section(a, p, start, 2, 13)
    idle = a[:, : max(start - 20, 1)].mean() if start > 20 else a[:, -1000:].mean()
    print(f"  {m:.1f} counts, {ph:.2f} deg, edge at {start * DT_NS:.0f} ns, before the pulse {idle:.1f} counts")
    seen = start >= 0 and m > 10 * idle and m > 50
    check("pulse seen", seen, f"gain {m / args.drive:.4f} ADC/DAC counts")
    if not seen:
        return None

    loop.set("amp", 1.25 * args.drive)
    a, p = pulses(rig, 3)
    m2, ph2 = section(a, p, start, 2, 13)
    loop.set("amp", args.drive)
    print(
        f"  1.25 * drive: {m2:.1f} counts ({100 * (m2 / m - 1):+.2f}%), {ph2:.2f} deg, "
        f"gain {m2 / args.drive / 1.25:.4f}"
    )

    print("== open loop, feed-forward steps")
    ok = loop.table("ff:amp:dac", FF_LEN, (1000, 2000, 0.25 * args.drive))
    ok &= loop.table("ff:phs", FF_LEN, (2000, 3000, 30.0))
    check("tables read back as written", ok)
    a, p = pulses(rig, 3)
    base = section(a, p, start, 1, 3.8)
    in_amp, in_phs = section(a, p, start, 4.5, 7.8), section(a, p, start, 8.5, 11.8)
    d_amp, d_phs = in_amp[0] / base[0] - 1, float(wrap(in_phs[1] - base[1]))
    good_amp, good_phs = abs(in_amp[0] / m2 - 1) < 0.01 and d_amp > 0.1, abs(d_phs - 30) < 2
    check(
        "amplitude step as the 1.25 * drive setpoint",
        good_amp,
        f"{in_amp[0]:.1f} and {m2:.1f} counts ({100 * d_amp:+.2f}%), phase {float(wrap(in_amp[1] - base[1])):+.2f} deg",
    )
    check("phase step +30 deg", good_phs, f"{d_phs:+.2f} deg, amplitude {100 * (in_phs[0] / base[0] - 1):+.2f}%")
    if not (ok and good_amp and good_phs):
        return None
    return args.drive + (args.target - m) * 0.25 * args.drive / (m2 - m), ph  # drive for the target, from both levels


def closed_loop(rig, loop, args, ff_amp, ph):
    print(f"== closed loop, target {args.target:.0f} counts, {args.phase:.0f} deg")
    loop.drive(False)
    ff_phs = float(wrap(args.phase - ph))
    ok = loop.table("ff:amp:dac", FF_LEN, (0, FF_LEN, ff_amp))
    ok &= loop.table("ff:phs", FF_LEN, (0, FF_LEN, ff_phs))
    ok &= loop.table("mod:amp:adc", MOD_LEN, (0, 200, -args.target))
    check("tables read back as written", ok, f"feed-forward {ff_amp:.0f} DAC counts, {ff_phs:.2f} deg")
    if not ok:
        return
    loop.close_amp(args.target)
    loop.set("phs", args.phase)
    loop.put("mod_len", args.mod_len)
    for name in ("amp_mod_enable", "phs_enable"):
        loop.put(name, 1)
    loop.drive(True)

    a, p = pulses(rig, args.seconds)
    p = args.phase + wrap(p - args.phase)
    if args.save:
        np.savez(args.save, amp=a, phs=p)
    am, pm = a.mean(0), p.mean(0)
    start = edge(am, args.target)
    if start < 0:
        check("pulse seen", False)
        return
    flat = slice(start + 1500, start + 3500)  # 6 to 14 us
    fa, fp = am[flat].mean(), pm[flat].mean()
    print(
        f"  {len(a)} pulses; in a pulse {a[:, flat].std(1).mean():.2f} counts rms, {p[:, flat].std(1).mean():.2f} deg"
    )
    check("flat top amplitude within 0.5%", abs(fa / args.target - 1) < 0.005, f"{fa:.2f} counts")
    check("flat top phase within 0.5 deg", abs(fp - args.phase) < 0.5, f"{fp:.3f} deg")

    sa, sp = smooth(am), smooth(pm)
    print("  after the edge, average of the pulses (ns: counts, deg):")
    for k in (5, 12, 20, 40, 80, 100, 120, 160, 200, 300, 500, 1000):
        print(f"    {k * 4:5d}: {sa[start + k]:8.2f} {sp[start + k]:8.2f}")
    r = slice(start + 12, start + 1500)  # 48 ns to 6 us
    da, dp = 100 * (sa[r] / fa - 1), sp[r] - fp
    check("amplitude within 1.5% from 48 ns", np.abs(da).max() < 1.5, f"{da.min():+.2f}% to {da.max():+.2f}%")
    check("phase within 2 deg from 48 ns", np.abs(dp).max() < 2, f"{dp.min():+.2f} to {dp.max():+.2f} deg")
    late = np.flatnonzero(np.abs(da) > 0.5)
    print(f"  amplitude within 0.5% from {(12 + (late[-1] + 1 if len(late) else 0)) * 4} ns")
    print(f"  phase from pulse to pulse at 0.4 to 0.8 us: {p[:, start + 100 : start + 200].mean(1).std():.2f} deg rms")
    if np.abs(da).max() >= 1.5:
        print("  a bump at about 0.5 us: increase --mod-len; a dip: decrease it (by some 5 entries)")
    if args.pause:
        input("The loop is closed and pulsing. Press Enter to open it and restore the settings ... ")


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
    ap.add_argument("--target", type=float, default=600, help="closed-loop amplitude in ADC counts")
    ap.add_argument("--phase", type=float, default=45, help="closed-loop phase in deg")
    ap.add_argument("--mod-len", type=int, default=114, help="entries of 4 ns with the setpoint held at 0")
    ap.add_argument("--seconds", type=float, default=16, help="duration of the closed-loop average")
    ap.add_argument("--save", default=None, help="write the closed-loop pulses to this .npz file")
    ap.add_argument("--pause", action="store_true", help="wait for Enter with the loop closed")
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
                                   "mod_len")]  # fmt: skip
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
                            ("Ki_amp", 800), ("Kp_phs", 50), ("Ki_phs", 200)):  # fmt: skip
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
