#!/usr/bin/env python3
"""
On-board check of the amplitude setpoint of an ALS LLRF IOC (rf_control:loopN:amp and amp:loop, core_iocs.LlrfCoreIoc)
over a DAC-to-ADC loopback: opening and closing the loop with the drive on keeps the setpoint and the field.

    python3 -m mimo_mts.tests.test_ioc_amp_loop                       # ZCU208, DAC6 to ADC6, loop 0

1. Open loop: the constant drive --drive, in DAC counts, gives the path gain in ADC counts per DAC count.
2. drive_cal is set to that gain. The register must not change, and the setpoint read back becomes the ADC amplitude.
3. The amplitude loop is closed and opened with the drive on; the phase loop stays open. The setpoint and the measured
   amplitude must stay, and the raw registers must be back at the end.
4. Drive off: a write of the raw loopN_amp_enable changes only the readbacks.

The feed-forward and modulation tables are cleared. At the end the drive is off, the loops are open and the settings the
test changed are restored.
"""

import argparse

import numpy as np

from mimo_mts.tests.test_ioc_ff import TX_ATT_MIN_DB, Loop, edge, pulses, section
from mimo_mts.tests.test_ioc_llrf5g import Rig, check, results


def level(rig, label):
    """Mean amplitude in ADC counts and phase in deg from 6 to 13 us after the edge, None without a pulse."""
    a, p = pulses(rig, 4)
    am = a.mean(0)
    start = edge(am, np.percentile(am, 95))
    if start < 0 or am.max() < 50:
        check(f"{label}: pulse seen", False, f"at most {am.max():.1f} counts")
        return None
    m, ph = section(a, p, start, 6, 13)
    print(f"  {label}: {m:.2f} counts, {ph:.2f} deg, {len(a)} pulses")
    return m


def run(rig, loop, args):
    amp = f"rf_control:loop{args.loop}:amp"
    loop.set("amp", args.drive)
    loop.drive(True)
    m = level(rig, "open")
    if m is None:
        return
    raw = rig.get(loop.reg("amp_setpoint"))
    rig.put(f"{amp}:drive_cal", m / args.drive, settle=1.2)
    print(f"  path gain {m / args.drive:.5f} ADC/DAC counts")
    check("a new factor writes nothing", rig.get(loop.reg("amp_setpoint") + ":RBV") == raw)
    shown = rig.get(f"{amp}:RBV")
    check("setpoint read back in the new unit", abs(shown / m - 1) < 0.001, f"{shown:.2f}, ADC {m:.2f}")
    loop.set("amp", m)

    for name, state in (("closed", 1), ("opened", 0)):
        rig.put(f"{amp}:loop", state, settle=1.2)
        check(f"{name}: state read back", rig.get(f"{amp}:loop:RBV") == rig.get(loop.reg("amp_enable:RBV")) == state)
        shown = rig.get(f"{amp}:RBV")
        check(f"{name}: setpoint kept", abs(shown / m - 1) < 0.002, f"{shown:.2f}")
        after = level(rig, name)
        if after is not None:
            check(f"{name}: field within 1%", abs(after / m - 1) < 0.01, f"{100 * (after / m - 1):+.2f}%")
        print(f"  status: {rig.get(f'{amp}:status:RBV', as_string=True)}")
    check("PI reset released", rig.get(loop.reg("amp_reset:RBV")) == 0)
    now = rig.get(loop.reg("amp_setpoint:RBV"))
    check("register as before", abs(now - raw) <= 2, f"{now}, before {raw}")

    loop.drive(False)
    set_, before = rig.get(amp), rig.get(loop.reg("amp_setpoint:RBV"))
    rig.put(loop.reg("amp_enable"), 1, settle=1.2)
    same = rig.get(amp) == set_ and rig.get(loop.reg("amp_setpoint:RBV")) == before
    check("raw enable: only the readbacks change", same and rig.get(f"{amp}:loop:RBV") == 1)
    rig.put(loop.reg("amp_enable"), 0, settle=1.2)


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
    values = {"adc_chan": args.adc, "pulse_start": 0, "pulse_res_shift": 0, "Kp_amp": 50, "Ki_amp": 800, "pi_hold": 114}
    cals = [f"rf_control:loop{n}:amp:{x}" for x in ("drive_cal", "field_cal")]
    names = [loop.reg(x) for x in (*values, "amp_setpoint", "phs_setpoint", "max_amp_setpoint", "pulse_high_len")]
    names += [f"rf_control:drv{n}_pulse_mode", "rf_control:dac_src", "rf_control:wave_trig_sel"]
    names += [f"ffe:{name}" for name, _ in attens]
    saved = [(name, rig.get(name)) for name in cals + names]
    try:
        loop.drive(False)
        loop.open()
        check("tables cleared", loop.clear_tables())
        for name in cals:
            rig.put(name, 1)
        if args.trig_src:
            rig.put("rf_control:trig_src", args.trig_src)
        for name, db in attens:
            rig.put(f"ffe:{name}", db)
        rig.put("rf_control:dac_src", 0)
        rig.put(f"rf_control:DAC{args.dac}:src", n + 1)
        rig.put(f"rf_control:drv{n}_pulse_mode", 1)
        for name, value in values.items():
            loop.put(name, value)
        loop.set("pulse_len", 15000)
        loop.set("max_amp:dac", args.max_drive)
        loop.set("phs", 0)
        run(rig, loop, args)
    finally:
        loop.drive(False)
        loop.open()
        for name, value in saved:
            rig.put(name, value)
        print("drive off, loop open, tables zero, settings restored")
    bad = [name for name, ok in results if not ok]
    print(f"\n{len(results) - len(bad)}/{len(results)} passed" + (f"; FAILED: {bad}" if bad else ""))


if __name__ == "__main__":
    main()
