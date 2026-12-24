"""
On-board check of the llrf_mts_5g overlay (ZCU208, LBL208): the uspas_llrf core (decimation 10 at the 500 MHz fabric
clock) with the per-DAC waveform generators and per-ADC captures of mimo_mts_5g. Needs a DAC-to-ADC loopback cable
on each tested pair, and no IOC running (the test configures the core itself).

1. Boot state: the core's registers at their boot values, dac_src 0 (no drive on any DAC), captures of 16384 samples.
2. Drive routing: the core's drive 0 added to one DAC through dac_src appears on that DAC's ADC only, 400 ns long.
3. Waveform: a 30 us waveform from the DAC's waveform memory is captured 30 us long. The wave_gens are enabled by the
   core's drive enable (soft_drive0_enable), so it stays on, with dac_src 0 for the waveform alone.
4. Drive plus waveform on the same DAC: the sum during the drive pulse, the waveform alone after it.
5. Common triggers (all pairs at once; skip with --no-sync):
   - one capture_arm pulse (sync_ctrl) arms every capture on the same clock: all captures are done together, never
     split over two triggers (the trigger period is long against the poll interval);
   - the same waveform on every DAC starts on the same sample of every ADC capture (spread <= --max-skew samples,
     where cable and converter differences count): wave_gens and captures start on the one trigger.

    sudo -E python3 mimo_mts/tests/test_llrf5g.py [--pairs 0:0,1:1,...] [--config ALS_LLRF_ZCU208] [--no-sync]

The ZCU208 test setup is fully looped back (DAC n -> ADC n, the default). The LBL208 has DAC6 -> ADC7, and its
front-end attenuators, ADC and DAC, are at 31.5 dB after the overlay load. Set those of ADC7 (4:0, 4:1) and DAC6 (0:1):

    --config ALS_LLRF_LBL208 --pairs 6:7 --atten 4:0=10,4:1=2,0:1=15

Stop the IOC first. Registers, waveforms
and the capture mode are restored at the end, also after a failure.
"""

import argparse
import random
import sys
import time

import numpy as np

from mimo_mts.drivers.wave_gen import MODE_SINGLE
from mimo_mts.overlay import MimoMtsOverlay

TRIG_INT = 0  # wave_trig_sel: internal trigger (uspas_llrf_core WaveTrigSel)
DT_NS = 2.0  # one I/Q sample at 500 MS/s
DRIVE_CYCLES = 100  # drive pulse, cycles of the 4 ns DSP clock
CAPTURE_SAMPLES = 16384  # wave_cap: 8192 rows of 2 I/Q samples


class Llrf5gCheck:
    def __init__(self, ol, pairs, amplitude, trigger_period_s):
        self.ol = ol
        self.core = ol.rf_control
        self.pairs = pairs
        self.amplitude = amplitude
        self.period_s = trigger_period_s
        self.results = []
        self.dsp_clk_hz = float(ol.ol_info.get("dsp_clk_hz", 250e6))
        self.n_samples = ol.wave_gens[0].wave_mem.size // 2
        self.zeros = np.zeros(self.n_samples, dtype=np.int16)

    def report(self, name, ok, detail=""):
        self.results.append((name, bool(ok)))
        print(f"[{'PASS' if ok else 'FAIL'}] {name}{': ' + detail if detail else ''}")

    # -- setup ---------------------------------------------------------------------------------------------------

    def setup(self):
        """Core: boot values, drive off, internal trigger, pulsed open-loop drive 0; wave_gens play on the trigger."""
        core = self.core
        core.boot()
        core.write_reg("soft_drive0_enable", 0)
        core.write_reg("soft_drive1_enable", 0)
        core.write_reg("wave_trig_sel", TRIG_INT)
        core.write_reg("int_trigger_period", int(self.period_s * self.dsp_clk_hz))
        core.write_reg("trigger_delay", 0)
        core.write_reg("loop0_amp_setpoint", int(32767 / core.tx_gain / 2))
        core.write_reg("loop0_phs_setpoint", 0)
        core.write_reg("drv0_pulse_mode", 1)
        core.write_reg("loop0_pulse_start", 0)
        core.write_reg("loop0_pulse_high_len", DRIVE_CYCLES)
        for wg in self.ol.wave_gens:
            wg.trigger_mode = 1  # start on the rf_control trigger, like the captures
            wg.wave_length = 0  # the whole memory
            if getattr(wg, "version", 0):
                wg.mode = MODE_SINGLE
        self.ol.apply_dac_settings()
        self.ol.capture_oneshot = True
        self.write_waveforms({})

    def restore(self):
        self.core.write_reg("soft_drive0_enable", 0)
        self.core.write_reg("dac_src", 0)
        self.write_waveforms({})
        if self.ol.has_capture_csrs:
            self.ol.capture_oneshot = False

    def write_waveforms(self, per_dac):
        """Write each DAC's I waveform (int16 array, Q zero); DACs not in per_dac get zeros."""
        for dac in range(len(self.ol.wave_gens)):
            self.ol.write_dac_iq_buf_ch(dac, per_dac.get(dac, self.zeros), self.zeros)

    def pulse(self, n_samples):
        w = self.zeros.copy()
        w[:n_samples] = self.amplitude
        return w

    # -- capture and analysis ------------------------------------------------------------------------------------

    def capture(self):
        """Magnitude of every ADC's one-shot capture (arm, wait for the next trigger)."""
        self.ol.arm_captures()
        if not self.ol.wait_captures(timeout_s=3 * self.period_s + 1.0):
            raise RuntimeError("captures not done after arming (no trigger?)")
        i, q = self.ol.capture_adc_iq_buf()
        return np.hypot(i.astype(float), q.astype(float))

    @staticmethod
    def shape(a, min_peak=100.0):
        """First on-sample, length in ns and mean of the middle half, for samples above half the peak."""
        if a.max() < min_peak:
            return dict(seen=False, start=-1, length_ns=0.0, flat=0.0, peak=float(a.max()))
        on = np.flatnonzero(a > a.max() / 2)
        mid = on[len(on) // 4 : 3 * len(on) // 4] if len(on) > 8 else on
        return dict(
            seen=True, start=int(on[0]), length_ns=len(on) * DT_NS, flat=float(a[mid].mean()), peak=float(a.max())
        )

    def settle(self):
        time.sleep(0.2)

    # -- checks --------------------------------------------------------------------------------------------------

    def check_boot(self):
        self.core.boot()
        self.report("dac_src 0 at boot", self.core.read_reg("dac_src") == 0)
        self.setup()
        a = self.capture()
        self.report("capture length", a.shape[1] == CAPTURE_SAMPLES, f"{a.shape[1]} samples")
        self.report("quiet with nothing driven", a.max() < 100, f"peak {a.max():.0f}")
        self.idle_peak = float(a.max())

    def check_drive_routing(self):
        self.core.write_reg("soft_drive0_enable", 1)
        adcs = [adc for _, adc in self.pairs]
        for dac, adc in self.pairs:
            self.core.write_reg("dac_src", 1 << (2 * dac))
            self.settle()
            a = self.capture()
            s = self.shape(a[adc])
            others = max(a[o].max() for o in range(len(a)) if o != adc)
            name = f"DAC{dac} -> ADC{adc}"
            self.report(f"drive 0 on {name}", s["seen"] and s["flat"] > 5 * self.idle_peak, f"flat {s['flat']:.0f}")
            self.report(
                f"drive 0 on {name}: nothing on the other ADCs", others < 100, f"peak {others:.0f} (ADCs {adcs})"
            )
            self.report(
                f"drive 0 on {name}: pulse length",
                abs(s["length_ns"] - 4.0 * DRIVE_CYCLES) < 0.15 * 4.0 * DRIVE_CYCLES + 20,
                f"{s['length_ns']:.0f} vs {4.0 * DRIVE_CYCLES:.0f} ns",
            )
        self.core.write_reg("dac_src", 0)

    def check_waveform(self):
        """30 us on each pair in turn (other DACs zero), the drive off the DAC."""
        n = int(30e3 / DT_NS)
        for dac, adc in self.pairs:
            self.write_waveforms({dac: self.pulse(n)})
            self.settle()
            s = self.shape(self.capture()[adc])
            self.report(
                f"30 us waveform on DAC{dac} -> ADC{adc}",
                s["seen"] and abs(s["length_ns"] - 30000) < 1500,
                f"{s['length_ns']:.0f} ns, flat {s['flat']:.0f}",
            )
        self.write_waveforms({})

    def check_drive_plus_waveform(self):
        n = int(30e3 / DT_NS)
        dac, adc = self.pairs[0]
        self.write_waveforms({dac: self.pulse(n)})
        self.core.write_reg("dac_src", 1 << (2 * dac))
        self.settle()
        a = self.capture()[adc]
        self.core.write_reg("dac_src", 0)
        self.write_waveforms({})
        self.settle()
        start = int(np.flatnonzero(a > 50)[0])
        during = a[start + 20 : start + 180].mean()
        after = a[start + 400 : start + 800].mean()
        self.report(
            f"drive 0 + waveform on DAC{dac}",
            during > 1.5 * after and after > 50,
            f"during the drive pulse {during:.0f}, after it (the waveform alone) {after:.0f}",
        )

    def check_common_arm(self, repeats=20):
        """One capture_arm pulse arms all captures on the same clock: they complete together on one trigger."""
        self.set_period(0.5)
        split = 0
        for _ in range(repeats):
            time.sleep(random.uniform(0.0, self.period_s))  # arm at a random phase of the trigger period
            self.ol.arm_captures()
            while not any(d for _, _, d, _ in self.ol.capture_status()):
                time.sleep(2e-4)
            time.sleep(0.05)  # far inside the trigger period: a capture that missed the trigger is still not done
            if not all(d for _, _, d, _ in self.ol.capture_status()):
                split += 1
            self.ol.wait_captures(timeout_s=2 * self.period_s)
        self.report(
            "common capture_arm: all captures complete on the same trigger", split == 0, f"{split}/{repeats} split"
        )
        self.set_period(0.1)

    def set_period(self, period_s):
        self.period_s = period_s
        self.core.write_reg("int_trigger_period", int(period_s * self.dsp_clk_hz))

    def check_common_edge(self, max_skew):
        """The same 1 us waveform on every DAC: its start sample on every ADC capture."""
        n = int(1e3 / DT_NS)
        self.write_waveforms({dac: self.pulse(n) for dac, _ in self.pairs})
        self.settle()
        starts = []
        for _ in range(3):
            a = self.capture()
            starts.append([self.shape(a[adc])["start"] for _, adc in self.pairs])
        starts = np.array(starts)
        self.write_waveforms({})
        seen = (starts >= 0).all()
        spread = int((starts.max(axis=1) - starts.min(axis=1)).max()) if seen else -1
        self.report(
            "common trigger: waveform edge on every ADC",
            seen and spread <= max_skew,
            f"start samples {starts[-1].tolist()}, spread {spread} (<= {max_skew}); runs differ by "
            f"{int((starts.max(axis=0) - starts.min(axis=0)).max())}",
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", default="ALS_LLRF_ZCU208", help="overlay configuration (mimo_mts/config.py)")
    parser.add_argument(
        "--pairs", default=None, help="cabled loopback paths DAC:ADC, e.g. 6:7 (default DAC n -> ADC n)"
    )
    parser.add_argument("--amplitude", type=int, default=8000, help="waveform amplitude, int16 counts")
    parser.add_argument("--no-sync", action="store_true", help="skip the common arm / common trigger checks")
    parser.add_argument(
        "--max-skew", type=int, default=2, help="largest spread of the waveform edge across ADCs, samples"
    )
    parser.add_argument(
        "--atten",
        default=None,
        help="LBL208 front-end attenuators slice:index=dB, e.g. 4:0=10,4:1=2,0:1=15 (others stay at 31.5 dB)",
    )
    args = parser.parse_args()

    ol = MimoMtsOverlay(config=args.config, download=True)
    assert getattr(ol, "wave_gens", None) and hasattr(ol.rf_control, "pulse_capture_arm"), (
        "this overlay is not llrf_mts_5g (needs the core with sync_ctrl and per-DAC waveform generators)"
    )
    for item in args.atten.split(",") if args.atten else []:
        key, db = item.split("=")
        s_id, k = (int(v) for v in key.split(":"))
        ol.ffe.slices[s_id].attenuators[k].set_db(float(db))
        print(f"front-end slice {s_id} attenuator {k} set to {float(db)} dB")
    if args.pairs:
        pairs = [tuple(int(v) for v in p.split(":")) for p in args.pairs.split(",")]
    else:
        pairs = [(k, k) for k in range(min(len(ol.wave_gens), ol.board.n_adcs))]
    chk = Llrf5gCheck(ol, pairs, args.amplitude, trigger_period_s=0.1)
    print(f"{len(ol.wave_gens)} wave_gens, pairs (DAC, ADC) {pairs}")
    try:
        chk.check_boot()
        chk.check_drive_routing()
        chk.check_waveform()
        chk.check_drive_plus_waveform()
        if not args.no_sync:
            chk.check_common_arm()
            chk.check_common_edge(args.max_skew)
    finally:
        chk.restore()
    failed = [name for name, ok in chk.results if not ok]
    print(f"\n{len(chk.results) - len(failed)}/{len(chk.results)} passed" + (f"; FAILED: {failed}" if failed else ""))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
