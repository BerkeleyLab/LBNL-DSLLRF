"""
Helpers of the RF-ADC calibration tests (doc/zcu208/adc_calibration*.ipynb, doc/lbl208/adc_calibration.ipynb): capture
and spectrum of one ADC, interleaving spur levels, and the calibration coefficients as signed values per sub-ADC slice.
They need a loopback tone, which the caller sets up: ``AdcCalTest.set_tone`` is called with the tone frequency in MHz
(the notebooks pass their overlay's CW source: the LLRF amplitude setpoint, or a wave_gen in CW mode).
"""

import time
from collections.abc import Callable
from typing import Any

import numpy as np

FULL_SCALE = 32768.0


class AdcCalTest:
    """
    The calibration test of one ADC channel on an overlay (MimoMtsOverlay with ``adc_cal``).

    ol, ch          overlay and ADC channel under test
    f_cw_mhz        test tone (RF frequency, MHz)
    m_sub           assumed sub-ADC interleave factor; its spur set also covers the divisors of m_sub
    set_tone        callable(f_mhz): make the loopback tone at that RF frequency
    trig_wait_s     wait between free-running captures (more than one trigger period)
    n_avg           captures averaged per spectrum

    measure() stores each result in ``table`` (dBc per spur) and ``spectra`` (frequency, dBFS) under its label.
    """

    def __init__(
        self,
        ol: Any,
        ch: int = 0,
        f_cw_mhz: float = 2973.0,
        m_sub: int = 8,
        set_tone: Callable[[float], None] | None = None,
        trig_wait_s: float = 0.6,
        n_avg: int = 4,
    ):
        self.ol = ol
        self.ch = ch
        self.f_cw_mhz = f_cw_mhz
        self.m_sub = m_sub
        self.set_tone = set_tone
        self.trig_wait_s = trig_wait_s
        self.n_avg = n_avg
        self.table: dict[str, dict[str, float]] = {}
        self.spectra: dict[str, tuple[np.ndarray, np.ndarray]] = {}

    # -- rates ---------------------------------------------------------------------------------------------------
    @property
    def fs_hz(self) -> float:
        return self.ol.adc_sampling_rate

    @property
    def fs_cap_hz(self) -> float:
        """Rate of the captured (decimated I/Q) samples."""
        return self.fs_hz / self.ol.ol_info["rfdc"]["adc_decimation_factor"]

    @property
    def cal(self):
        return self.ol.adc_cal

    # -- capture and spectrum --------------------------------------------------------------------------------------
    def capture(self, ch=None, timeout_s=60):
        """
        One capture of ADC ch as complex samples. One-shot overlays (axi_wave_cap) are armed and read when done;
        others are read from the free-running buffer, waiting while it is all zeros (the internal trigger can take
        many seconds after an overlay load).
        """
        ch = self.ch if ch is None else ch
        ol = self.ol
        t0 = time.monotonic()
        oneshot = ol.has_capture_csrs and ol.capture_oneshot
        while True:
            if oneshot:
                ol.arm_captures()
                if not ol.wait_captures(timeout_s=timeout_s):
                    raise RuntimeError(f"ADC{ch} capture not done after {timeout_s} s: no trigger?")
            else:
                time.sleep(self.trig_wait_s)
            i, q = ol.capture_adc_iq_buf()
            if np.any(i[ch]) or np.any(q[ch]):
                return i[ch].astype(np.float64) + 1j * q[ch].astype(np.float64)
            if time.monotonic() - t0 > timeout_s:
                raise RuntimeError(f"ADC{ch} capture still all zeros after {timeout_s} s: no trigger/capture")

    def spectrum_dbfs(self, ch=None, n_avg=None):
        """(frequency in MHz, dBFS) of the averaged power spectrum, on the RF axis (ADC mixer NCO added)."""
        n_avg = max(1, self.n_avg if n_avg is None else n_avg)
        psd = 0
        x = np.empty(0)
        for _ in range(n_avg):
            x = self.capture(ch)
            win = np.blackman(len(x))
            psd = psd + np.abs(np.fft.fftshift(np.fft.fft(x * win)) / win.sum()) ** 2
        dbfs = 10 * np.log10(psd / n_avg / FULL_SCALE**2 + 1e-30)
        f_mhz = np.fft.fftshift(np.fft.fftfreq(len(x), 1 / self.fs_cap_hz)) / 1e6 + self.ol.adc_mixer_nco_freq_mhz
        return f_mhz, dbfs

    # -- spurs -----------------------------------------------------------------------------------------------------
    def to_rf_mhz(self, f_mhz):
        """Fold any frequency to the 1st Nyquist zone, then map it into the ADC's Nyquist zone."""
        fs = self.fs_hz / 1e6
        f = np.mod(f_mhz, fs)
        f1 = np.minimum(f, fs - f)
        zone = self.ol.adc_mixer_nco_nyquist
        return (zone - 1) * fs / 2 + (f1 if zone % 2 == 1 else fs / 2 - f1)

    def expected_spurs(self, f_in=None, m=None):
        """Interleaving spurs inside the captured band: {label: RF frequency in MHz}."""
        f_in = self.f_cw_mhz if f_in is None else f_in
        m = self.m_sub if m is None else m
        fs = self.fs_hz / 1e6
        nco = self.ol.adc_mixer_nco_freq_mhz
        lo, hi = nco - 0.4 * self.fs_cap_hz / 1e6, nco + 0.4 * self.fs_cap_hz / 1e6  # inside the decimation passband
        spurs: dict[str, float] = {}
        for k in range(1, m):
            for label, f in ((f"{k}Fs/{m}", k * fs / m), (f"{k}Fs/{m}-fin", k * fs / m - f_in)):
                rf = float(self.to_rf_mhz(f))
                if lo <= rf <= hi and abs(rf - f_in) > 1 and rf not in spurs.values():
                    spurs[label] = rf
        return spurs

    @staticmethod
    def level_at(f_mhz, dbfs, f0, half_width_bins=3):
        """(frequency, level) of the strongest bin within half_width_bins of f0."""
        k = int(np.argmin(np.abs(f_mhz - f0)))
        sl = slice(max(0, k - half_width_bins), k + half_width_bins + 1)
        j = sl.start + int(np.argmax(dbfs[sl]))
        return f_mhz[j], dbfs[j]

    def top_spurs(self, f_mhz, dbfs, n=8, f_in=None, exclude_mhz=1.0, min_sep_mhz=1.0):
        """
        The n strongest peaks other than the carrier, as [(frequency MHz, dBc)]: finds the spur positions without
        assuming a sub-ADC count (the expected_spurs() of a wrong m_sub miss them).
        """
        f_in = self.f_cw_mhz if f_in is None else f_in
        _, carrier = self.level_at(f_mhz, dbfs, f_in)
        order = np.argsort(dbfs)[::-1]
        found: list[tuple[float, float]] = []
        for j in order:
            f = float(f_mhz[j])
            if abs(f - f_in) <= exclude_mhz or any(abs(f - g) < min_sep_mhz for g, _ in found):
                continue
            if 0 < j < len(dbfs) - 1 and not (dbfs[j] >= dbfs[j - 1] and dbfs[j] >= dbfs[j + 1]):
                continue  # not a local maximum
            found.append((f, float(dbfs[j] - carrier)))
            if len(found) == n:
                break
        return found

    def measure(self, label, ch=None, f_in=None, repeats=1):
        """
        Capture, print the carrier and the expected spurs in dBc, and store them under label.

        With repeats > 1 the spectrum is captured that many times (each averaged over n_avg captures); the table and
        the printout hold the mean and the standard deviation of the levels, and spectra[label] the last spectrum.
        """
        f_in = self.f_cw_mhz if f_in is None else f_in
        repeats = max(1, repeats)
        carriers, spurs = [], {}
        f, d = self.spectrum_dbfs(ch)
        for k in range(repeats):
            if k:
                f, d = self.spectrum_dbfs(ch)
            f_peak = f[int(np.argmax(d))]
            if abs(f_peak - f_in) > 1:
                print(f"WARNING: strongest tone at {f_peak:.3f} MHz, expected {f_in} MHz")
            _, carrier = self.level_at(f, d, f_in)
            carriers.append(carrier)
            for name, f0 in self.expected_spurs(f_in).items():
                fm, p = self.level_at(f, d, f0)
                spurs.setdefault(name, (f0, fm, []))[2].append(p - carrier)
        row = {"carrier dBFS": round(float(np.mean(carriers)), 1)}
        print(f"--- {label}: carrier {np.mean(carriers):.1f} dBFS (n = {repeats})")
        for name, (f0, fm, dbc) in spurs.items():
            row[f"{name} @ {f0:.0f} MHz (dBc)"] = round(float(np.mean(dbc)), 1)
            if repeats > 1:
                row[f"{name} std (dB)"] = round(float(np.std(dbc)), 1)
            print(f"    {name:>12s} {fm:10.3f} MHz {np.mean(dbc):7.1f} dBc +- {np.std(dbc):.1f}")
        self.table[label] = row
        self.spectra[label] = (f, d)
        return row

    # -- calibration coefficients ----------------------------------------------------------------------------------
    def coeff_values(self, name):
        """Signed coefficient per sub-ADC slice, per channel: GCB 12-bit (4 words), TSCB 9-bit (8 words)."""
        bits, n = {"GCB": (12, 4), "TSCB": (9, 8)}[name]
        mask, sign = (1 << bits) - 1, 1 << (bits - 1)
        out = {}
        for ch, c in self.cal.read(blocks=[name]).items():
            vals = []
            for v in c[name][:n]:
                for s in (v & mask, (v >> 16) & mask):
                    vals.append(s - (1 << bits) if s & sign else s)
            out[ch] = np.array(vals)
        return out

    def snapshot(self):
        """GCB and TSCB of every channel (the TSCB read-back is the engine's live value)."""
        return {name: self.coeff_values(name) for name in ("GCB", "TSCB")}

    def coeff_change(self, a, b, ch=None):
        """Largest change per block between two snapshots: on the channel under test and over all channels."""
        ch = self.ch if ch is None else ch
        return {
            name: {
                "ADC_CH": int(np.abs(b[name][ch] - a[name][ch]).max()),
                "all": int(max(np.abs(b[name][c] - a[name][c]).max() for c in a[name])),
            }
            for name in a
        }

    def distance(self, a, b, ch=None):
        """Largest slice difference per block on the channel under test."""
        ch = self.ch if ch is None else ch
        return {name: int(np.abs(b[name][ch] - a[name][ch]).max()) for name in a}

    # -- training --------------------------------------------------------------------------------------------------
    def train(self, seconds=60, f_mhz=None):
        """Release the overrides, track the tone for the given time, freeze; returns the snapshot."""
        if f_mhz is not None and self.set_tone is not None:
            self.set_tone(f_mhz)
        self.cal.release_override()
        self.cal.unfreeze()
        time.sleep(seconds)
        self.cal.freeze()
        return self.snapshot()
