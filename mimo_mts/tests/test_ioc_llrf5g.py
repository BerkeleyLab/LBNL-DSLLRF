"""
Check the IOC of llrf_mts_5g (llrf-{zcu208,lbl208}-ioc, PV prefix ALS_LLRF_<BOARD>) through
Channel Access. Runs on any host that reaches the IOC; needs pyepics (a project dependency) and a cable from --dac to
--adc (the ZCU208 is fully looped back, DAC n -> ADC n; the LBL208 has DAC6 -> ADC7). The on-board check without the IOC
is test_llrf5g.py.

Checks: boot state (dac_src 0, drive off), the capture length (8192 rows, 16384 samples), the drive added through
rf_control:dac_src to the chosen DAC only, a 30 us waveform from the wave_gen memory played on the trigger
(soft_drive0_enable also enables the wave_gens), and the sum of the drive and the waveform. The registers are
restored at the end, with the drive off and the DAC waveform zero.

    EPICS_CA_AUTO_ADDR_LIST=NO EPICS_CA_NAME_SERVERS=localhost:5064 EPICS_CA_MAX_ARRAY_BYTES=10000000 \
        python3 mimo_mts/tests/test_ioc_llrf5g.py [--dac 6] [--adc 6] [--other-adc 0] [--prefix ALS_LLRF_ZCU208]

The LBL208 IOC boots on the EVR trigger and with all front-end attenuators at 31.5 dB. Both can be changed for the test,
and are put back at the end:

    --prefix ALS_LLRF_LBL208 --dac 6 --adc 7 --trig-src Int \
        --atten ADC7:att0=10,ADC7:att1=2,DAC6:att0=15
"""

import argparse
import sys
import time
from typing import Any

import numpy as np


def _import_epics() -> Any:
    try:
        import epics  # pyright: ignore[reportMissingImports]
    except ImportError:
        epics = None
    if not hasattr(epics, "PV"):  # also catches the repository's epics/ folder (Phoebus screens) found instead
        sys.exit("test_ioc_llrf5g.py needs pyepics: pip install pyepics")
    return epics


epics: Any = _import_epics()

DT_NS = 2.0  # 500 MS/s I/Q
ROW_SAMPLES = 2  # I/Q samples per 64-bit wave_gen row
results = []


def check(name, ok, detail=""):
    results.append((name, bool(ok)))
    print(f"{'PASS' if ok else 'FAIL'}  {name}  {detail}")


class Rig:
    def __init__(self, prefix, dac, adc):
        self.P, self.dac, self.adc = prefix + ":", dac, adc

    def get(self, name, **kw):
        v = epics.caget(self.P + name, timeout=5, **kw)
        if v is None:
            raise RuntimeError(f"no value for {self.P + name}")
        return v

    def put(self, name, value, settle=0.2):
        if not epics.caput(self.P + name, value, wait=True, timeout=10):
            raise RuntimeError(f"caput {name} failed")
        time.sleep(settle)

    def capture(self, adc=None, wait_s=3.5):
        time.sleep(wait_s)  # >= 3 trigger periods at the boot rate
        adc = self.adc if adc is None else adc
        i = np.asarray(self.get(f"ADC{adc}:IWF"), float)
        q = np.asarray(self.get(f"ADC{adc}:QWF"), float)
        return i, q


def stats(i, q, floor=None):
    a = np.hypot(i, q)
    floor = np.median(a) if floor is None else floor  # pass the idle floor for a pulse covering most of the window
    on = a > max(floor * 4, a.max() / 2)
    if not on.any():
        return dict(peak=a.max(), floor=floor, flat=0.0, length_ns=0.0, start=-1, z=0j)
    idx = np.flatnonzero(on)
    mid = idx[len(idx) // 4 : 3 * len(idx) // 4] if len(idx) > 8 else idx
    z = np.mean(i[mid] + 1j * q[mid])
    return dict(peak=a.max(), floor=floor, flat=a[mid].mean(), length_ns=len(idx) * DT_NS, start=idx[0], z=z)


def show(label, s):
    print(
        f"  {label:<36} flat {s['flat']:8.1f}  peak {s['peak']:8.1f}  floor {s['floor']:6.1f}  "
        f"length {s['length_ns']:8.1f} ns  start {s['start']}  phase {np.degrees(np.angle(s['z'])):7.2f} deg"
    )


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dac", type=int, default=6)
    ap.add_argument("--adc", type=int, default=None, help="default: the same as --dac")
    ap.add_argument("--other-adc", type=int, default=0, help="an ADC without the loopback, for the isolation check")
    ap.add_argument("--prefix", default="ALS_LLRF_ZCU208")
    ap.add_argument("--trig-src", default=None, help="trigger source during the test, e.g. Int without an EVR fiber")
    ap.add_argument("--atten", default=None, help="LBL208 ffe:* attenuators in dB, e.g. ADC7:att0=10,DAC6:att0=15")
    args = ap.parse_args()
    if args.adc is None:
        args.adc = args.dac
    r = Rig(args.prefix, args.dac, args.adc)

    # PVs changed for the test: (name, value during the test); their values now are put back at the end
    setup: list[tuple[str, Any]] = [("rf_control:trig_src", args.trig_src)] if args.trig_src else []
    for item in args.atten.split(",") if args.atten else []:
        name, db = item.split("=")
        setup.append((f"ffe:{name}", float(db)))
    saved = [(name, r.get(name)) for name, _ in setup]
    try:
        for name, value in setup:
            r.put(name, value)
        run_checks(r, args)
    finally:
        for name, value in saved:
            r.put(name, value)
    bad = [n for n, ok in results if not ok]
    print(f"\n{len(results) - len(bad)}/{len(results)} passed" + (f"; FAILED: {bad}" if bad else ""))


def run_checks(r, args):
    src_bits = 1 << (2 * args.dac)
    zeros = np.zeros(8192 * ROW_SAMPLES, dtype=np.int16)

    print("== boot state")
    check("dac_src 0 at boot", int(r.get("rf_control:dac_src:RBV")) == 0)
    check("drive off at boot", int(r.get("rf_control:soft_drive0_enable:RBV")) == 0)
    i, q = r.capture()
    check("capture length 16384 samples (8192 rows)", len(i) == 16384, f"{len(i)}")
    s_off = stats(i, q)
    show("nothing driven", s_off)

    try:
        print("== drive 0 through dac_src")
        r.put("rf_control:dac_src", src_bits)
        r.put("rf_control:soft_drive0_enable", 1, settle=1.0)
        s_on = stats(*r.capture())
        show(f"drive 0 on DAC{args.dac}", s_on)
        check("drive seen on the loopback ADC", s_on["flat"] > 10 * max(s_off["peak"], 1))
        s_other = stats(*r.capture(args.other_adc, wait_s=0.1))
        show(f"ADC{args.other_adc} (no loopback)", s_other)
        check("not seen on an unconnected ADC", s_other["flat"] < 0.2 * s_on["flat"])
        exp = int(r.get("rf_control:loop0_pulse_high_len:RBV")) * 4.0
        check(
            "drive pulse length",
            abs(s_on["length_ns"] - exp) < 0.15 * exp + 20,
            f"{s_on['length_ns']:.0f} vs {exp:.0f} ns",
        )

        print("== 30 us waveform from the wave_gen memory (soft_drive0_enable gates the wave_gens, so it stays on)")
        r.put("rf_control:dac_src", 0)
        n = 15000  # samples = 30 us
        wi = zeros.copy()
        wi[:n] = 8000
        r.put(f"DAC{args.dac}:IWF", wi)
        r.put(f"DAC{args.dac}:QWF", zeros)
        r.put("DAC:apply", 1)
        s_w = stats(*r.capture(), floor=s_off["floor"])
        show("waveform, 30 us", s_w)
        check("waveform length ~30 us", abs(s_w["length_ns"] - 30000) < 1500, f"{s_w['length_ns']:.0f} ns")
        check("waveform seen", s_w["flat"] > 10 * max(s_off["peak"], 1))

        print("== drive 0 + waveform on the same DAC")
        r.put("rf_control:dac_src", src_bits)
        r.put("rf_control:soft_drive0_enable", 1, settle=1.0)
        i, q = r.capture()
        a = np.hypot(i, q)
        start = s_w["start"]
        during, after = a[start + 20 : start + 180].mean(), a[start + 400 : start + 800].mean()
        print(f"  during the drive pulse {during:.0f}, after it {after:.0f} (waveform alone {s_w['flat']:.0f})")
        check("drive adds to the waveform", during > 1.5 * s_w["flat"])
        check("waveform continues after the drive pulse", after > 0.5 * s_w["flat"])
    finally:
        r.put("rf_control:soft_drive0_enable", 0)
        r.put("rf_control:dac_src", 0)
        r.put(f"DAC{args.dac}:IWF", zeros)
        r.put(f"DAC{args.dac}:QWF", zeros)
        r.put("DAC:apply", 1)


if __name__ == "__main__":
    main()
