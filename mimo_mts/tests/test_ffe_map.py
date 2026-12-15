"""
Find which LBL208 front-end attenuators act on a loopback path, through the PVs of a running IOC (development plan
item 15, step 3). Runs on any host that reaches the IOC; needs pyepics.

One DAC plays a CW tone (the other DACs at amplitude 0), every attenuator PV (`ffe:ADC{n}:att{a}`, `ffe:DAC{n}:att0`)
is set to --base-db, then each one in turn is raised by --step-db while the level of the ADC is measured. An
attenuator in the path lowers the level by about --step-db, any other leaves it unchanged; the result is compared
with the map of the driver (`FrontendControl.SLICE_CHANNELS`), as the PV names state it. Before the sweep, the
level of every ADC with the DAC on and off is printed (the DAC reaches the other ADCs only by crosstalk).

The IOC state (DAC enable, mixers, modes, CW values, attenuators) is restored at the end, also after a failure.

    python3 mimo_mts/tests/test_ffe_map.py --prefix MIMO_5G_LBL208 --dac 6 --adc 7 --rf-mhz 3000

Move the loopback cable to another DAC / ADC pair and run again to check the map of those channels.
"""

import argparse
import sys

import numpy as np

from mimo_mts.tests.test_ioc_dac import IocDacCheck, set_modes


def level_db(chk, chans, t0_ns=400.0):
    """Mean amplitude of each ADC after t0_ns in dB (counts), from one fresh capture."""
    chk.settle()
    return 20 * np.log10(np.abs(chk.phasors(chans, t0_ns)) + 1e-9)


def find_att_pvs(chk, n_adc, n_dac):
    """The attenuator PVs the IOC has, in the order ADC0 att0, ADC0 att1, ..., DAC0 att0, ..."""
    names = [f"ffe:ADC{n}:att{a}" for n in range(n_adc) for a in range(2)]
    names += [f"ffe:DAC{n}:att0" for n in range(n_dac)]
    pvs = {name: chk.epics.PV(f"{chk.prefix}:{name}", connection_timeout=1.0) for name in names}
    return [name for name, pv in pvs.items() if pv.wait_for_connection(timeout=1.0)]


def save_state(chk, att_pvs, n_dac):
    """What the front-end tests change: attenuators (last written), mixers, DAC enable, CW values."""
    return {
        "att": {name: chk.get(name + ":RBV") for name in att_pvs},
        "rf": {c: chk.get(f"rfdc_mixer:{c}_rf_freq_mhz:RBV") for c in ("dac", "adc")},
        "dac_enable": int(chk.get("rf_control:dac_enable:RBV")),
        "cw": {(n, k): chk.get(f"DAC{n}:cw:{k}") for n in range(n_dac) for k in ("amp", "phase")},
    }


def restore_state(chk, state, n_dac):
    """
    Restore save_state(); the DACs leave CW mode before the attenuators go back to their old values (31.5 dB for one
    never written).
    """
    for (n, k), v in state["cw"].items():
        chk.put(f"DAC{n}:cw:{k}", v)
    set_modes(chk, n_dac, "single")
    for name, v in state["att"].items():
        chk.put(name, 31.5 if np.isnan(v) else v)  # never written: back to the maximum, as after power-up
    for c, v in state["rf"].items():
        chk.put(f"rfdc_mixer:{c}_rf_freq_mhz", v)
    chk.put("rf_control:dac_enable", state["dac_enable"])


def main():
    parser = argparse.ArgumentParser(description="Find the front-end attenuators of a DAC -> ADC loopback path.")
    parser.add_argument("--prefix", default="MIMO_5G_LBL208", help="IOC PV prefix (the overlay name)")
    parser.add_argument("--dac", type=int, default=6, help="DAC of the loopback cable")
    parser.add_argument("--adc", type=int, default=7, help="ADC of the loopback cable")
    parser.add_argument("--rf-mhz", type=float, default=3000.0, help="DAC and ADC mixer RF frequency")
    parser.add_argument("--amp", type=float, default=0.5, help="CW amplitude of the DAC (fraction of full scale)")
    parser.add_argument("--base-db", type=float, default=10.0, help="every attenuator during the sweep")
    parser.add_argument("--step-db", type=float, default=10.0, help="raise of the attenuator under test")
    parser.add_argument("--settle", type=float, default=1.5, help="seconds to wait for fresh captures")
    args = parser.parse_args()

    chk = IocDacCheck(args.prefix, settle_s=args.settle)
    if not chk.exists("ffe:status"):
        sys.exit(f"no front-end PVs with prefix {args.prefix} (ffe:status not found)")
    chk.t_dsp = np.asarray(chk.get("DSP:TWF"), dtype=float)
    n_adc = chk.count_channels("ADC{}:IWF")
    n_dac = chk.count_channels("rfdc_mixer:DAC{}:rf_freq_mhz")
    att_pvs = find_att_pvs(chk, n_adc, n_dac)
    adcs = list(range(n_adc))
    print(f"{args.prefix}: DAC{args.dac} -> ADC{args.adc} at {args.rf_mhz} MHz, {len(att_pvs)} attenuator PVs")

    state = save_state(chk, att_pvs, n_dac)
    saved_dac_enable = state["dac_enable"]
    ok = False
    try:
        for c in ("dac", "adc"):
            chk.put(f"rfdc_mixer:{c}_rf_freq_mhz", args.rf_mhz)
        for n in range(n_dac):
            chk.put(f"DAC{n}:cw:amp", args.amp if n == args.dac else 0.0)
            chk.put(f"DAC{n}:cw:phase", 0.0)
        set_modes(chk, n_dac, "CW")
        for name in att_pvs:
            chk.put(name, args.base_db)

        chk.put("rf_control:dac_enable", saved_dac_enable & ~1)
        off = level_db(chk, adcs)
        chk.put("rf_control:dac_enable", saved_dac_enable | 1)
        on = level_db(chk, adcs)
        print(f"\nevery attenuator at {args.base_db} dB, DAC{args.dac} on / off (dB counts):")
        for k in adcs:
            mark = "  <- loopback ADC" if k == args.adc else ""
            print(f"  ADC{k}: {on[k]:6.1f} / {off[k]:6.1f}  ({on[k] - off[k]:+5.1f} dB){mark}")
        if on[args.adc] - off[args.adc] < args.step_db + 6:
            print(f"  ADC{args.adc} is less than {args.step_db + 6} dB above its floor: lower --base-db or raise --amp")

        print(f"\neach attenuator {args.base_db} -> {args.base_db + args.step_db} dB, change of ADC{args.adc}:")
        found = []
        for name in att_pvs:
            ref = level_db(chk, [args.adc])[0]
            chk.put(name, args.base_db + args.step_db)
            delta = level_db(chk, [args.adc])[0] - ref
            chk.put(name, args.base_db)
            hit = delta < -args.step_db / 2
            found += [name] if hit else []
            print(f"  {name:18s} {delta:+6.1f} dB{'  <- in the path' if hit else ''}")

        expected = [n for n in att_pvs if n.startswith((f"ffe:ADC{args.adc}:", f"ffe:DAC{args.dac}:"))]
        print(f"\nin the path: {found or 'none'}")
        print(f"map (driver): {expected or 'none'}")
        ok = sorted(found) == sorted(expected)
        print(f"[{'PASS' if ok else 'FAIL'}] attenuators of DAC{args.dac} -> ADC{args.adc} match the map")
    finally:
        print("  restoring the IOC state")
        restore_state(chk, state, n_dac)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
