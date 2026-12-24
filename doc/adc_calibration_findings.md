# RF-ADC interleaving calibration: findings

How the RF-ADC interleaving calibration (PG269) behaves in the ALS LLRF configuration, and what that means for
`mimo_mts` (`ol.adc_cal`, `drivers/adc_calibration.py`) and the IOCs. The calibration mechanics and the conclusions
apply to any overlay and board using the RFSoC Gen 3 RF-ADC at the ALS clock ratio; the measurements are per board.
Hardware investigation for MR !37, November 2026. Notebooks with the raw outputs:

- `doc/zcu208/adc_calibration.ipynb`: ZCU208, calibration states, pulsed tracking, training at 3·Fs/4, restore tests.
- `doc/zcu208/adc_reload_variability.ipynb`: ZCU208, load-to-load variability, tile restarts, clock re-programming.
- `doc/lbl208/adc_calibration.ipynb`: LBL208 version, with the analog front end (see "LBL208" below).
- `doc/{zcu208,lbl208}/adc_calibration_5g.ipynb`: 5 GSPS on both boards (see the "5 GSPS" sections).

## Setup (ZCU208 measurements)

- ZCU208, overlay `ALS_LLRF_ZCU208`: Fs = 4 GSPS, ADC NCO 3000 MHz in the 2nd Nyquist zone, RFDC decimation 8
  (captures at 500 MSPS, ±250 MHz).
- DAC-to-ADC0 loopback cable, **no filter**. The CW tone comes from the LLRF amplitude setpoint through the DAC NCO.
- ALS operates at a fixed ratio: f_ref = 499.64 MHz, Fs = 8·f_ref, carrier 6·f_ref = 3·Fs/4.

## Summary

1. **At 3·Fs/4 the interleaving errors are not visible as spurs.** Every interleaving product lies on the Fs/8
   grid, and the only grid point inside the decimated band is the carrier. The gain/skew image folds onto the carrier
   as a phase-dependent amplitude/phase error (image level -80 dBc ≈ 0.01 %, 0.006°; -50 dBc ≈ 0.3 %, 0.2°).
   Measurements therefore use a 2973 MHz probe tone, whose image appears at 6000 MHz − f_in = 3027 MHz.
2. **Background calibration must not track the ALS signal.** Tracking on 5 µs pulses raised the image from -82 to
   -52 dBc in 2 minutes, and tracking a CW tone at exactly 3·Fs/4 pushed TSCB to near its limits (-50 dBc).
   Frozen, nothing changed.
3. **Only GCB can be restored.** TSCB writes set the override bit but neither the read-back nor the measured image
   changes. Startup TSCB is near its limits in every load (-38 to -54 dBc if frozen at startup values).
4. **The loopback carrier level, and with it the calibration result, varies by about 4 dB between clock
   programmings.** It is set when the CLK104 is programmed, not by the converter tiles. The likely cause is that each
   LMX2594 divides an 8 GHz VCO by 2 without phase sync, so the DAC-to-ADC sample timing changes by half a sample
   between programmings. With no filter in the loopback, the DAC's 1027 MHz Nyquist image aliases onto the tone and
   adds or subtracts depending on that timing.
5. **The same timing ambiguity means the DAC-to-ADC RF phase is not deterministic across reboots** (half a sample
   ≈ 135° at 2998 MHz). For ALS operation this is absorbed: phases are measured against the reference line on the
   same ADC clock, and the polar phase loop integrates out a static drive-phase offset. Where a fixed DAC-to-ADC
   phase is wanted, clocking ADC and DAC from one LMX2594 removes the ambiguity (see Open items).

## Conclusion

Background calibration must be frozen during ALS operation. Calibration coefficients should be trained on an
off-carrier CW tone (about 60 s) and frozen. GCB can be restored at boot, TSCB cannot, and the decisive test (LBL208
run 2, step 15) showed that **restore-and-freeze does not reproduce the trained performance after a reboot**. Only
retraining on an offset tone does; freeze + `restart_adc_tiles()` + restore is a consistent intermediate and is the
boot policy now implemented in `AlsLlrfLBL208`. Against the ALS requirement of 0.1° phase stability it is marginal
(see "Phase error budget"); the lasting fixes are a training (pilot) tone at boot or sampling at Fs = 10·f_ref, where
the interleaving products no longer fall on the carrier.

| Element | Status |
|---|---|
| Freeze during operation | Confirmed on both boards: tracking on pulses -82 → -52 dBc (ZCU208), -74 → -45 dBc (LBL208) |
| Train on an off-carrier tone | Confirmed: 2973 vs 3000 MHz: -79.7 vs -49.6 dBc (ZCU208), -70.0 vs -39.1 dBc (LBL208) |
| Save coefficients | Works for all four blocks |
| Restore after reboot reproduces the trained state | **No** (LBL208 run 2): reference -72.5 dBc; restore -36 to -71 dBc, no better than startup values; freeze + restart + restore -54 to -60 dBc; retraining -74 dBc |

Boot options for `AlsLlrfLBL208` (LBL208 run 2; error on the ALS carrier):

| Boot sequence | Image | Carrier error | Needs |
|---|---|---|---|
| freeze at startup values | -36 to -60 dBc | up to 1.5 % / 0.9° | nothing |
| restore and freeze | about the same | about the same | calibration file |
| freeze → `restart_adc_tiles()` (input muted) → restore (**current code**) | -54 to -60 dBc | about 0.2 % / 0.1° | RF off at boot |
| retrain ~60 s on an offset tone, then freeze | about -72 dBc | about 0.03 % / 0.015° | training tone at boot |

Why it matters at the ALS carrier: trained calibration (about -80 dBc) means about 0.01 % / 0.006° carrier error;
startup TSCB (down to -38 dBc) means up to about 1.3 % / 0.7°, depending on the carrier phase. Frozen coefficients do
not follow temperature drift, so periodic retraining may be needed.

## Calibration mechanics (driver and hardware behaviour)

| Item | Finding |
|---|---|
| State after overlay load | Not frozen, `DisableFreezePin=0`, as PG269 describes. |
| Software freeze | `DisableFreezePin=1`, toggle `FreezeCalibration`; `CalFrozen` follows. |
| Freeze across tile reset | Survives `restart_adc_tiles()`; cleared by an overlay reload. |
| Calibration mode | Reads 2 on all channels; not set by the driver (Gen 3 selects automatically). |
| GCB write | Read-back matches; zeroing GCB raises the image by 19 to 23 dB. Restore after reload works. |
| TSCB write | Override bit 15 set, value field keeps the engine value; no measurable effect. Not verified on restore. |
| Startup GCB / TSCB | GCB ≈ 0; TSCB 160–250 of ±255 in every load (tracks with no input during overlay init). |
| `restart_adc_tiles()` with freeze on | Foreground calibration re-runs (OCB2 changes), TSCB returns near zero, MTS check passes. |
| `pulse_length` | Counts 4 ns ticks (1250 ticks measured 5.00 µs). |

## Calibration measurements

Image at 3027 MHz for a 2973 MHz probe, ADC0. Carrier -28.8 dBFS (good clock state) unless noted.

| State | Image |
|---|---|
| Trained on CW and frozen | -81 to -85 dBc |
| GCB zeroed | -59.6 to -61.5 dBc |
| Trained, then 120 s of 5 µs pulses at 2 Hz with tracking | **-51.7 dBc** (GCB moved 14–94 LSB on all 8 channels) |
| Trained, then the same pulses frozen | -84.2 dBc (GCB unchanged) |
| Trained 60 s at 2973 MHz (carrier -33 dBFS) | -79.7 dBc |
| Trained 60 s at 3000 MHz = 3·Fs/4 (same load) | **-49.6 dBc** (TSCB moved up to 246 LSB) |
| Fresh load, frozen at startup values (good and bad loads) | -38 to -54 dBc |

Training needs about 60 s from startup values; 5 s was enough only when starting close to converged.

## Load-to-load variability

| Test | Carrier level changes? |
|---|---|
| Overlay reload (6 + 6 loads) | Yes: 3 of 12 loads at -28.7 to -28.8 dBFS, the rest at -32.1 to -32.9 dBFS |
| CLK104 read-back (LMX VCO core and calibration values, LMK status, MTS offsets) | Identical in good and bad loads |
| DAC tile reset (6×) | No |
| ADC tile restart with MTS re-sync (6×) | No |
| CLK104 re-programming only, then tile restart (6×) | **Yes**: -28.8, -32.9, -33.3, -28.9, -31.5, -28.8 dBFS |

In bad states, 60 s of training reached only -43 to -70 dBc. The carrier level is explained by the loopback
artifact in Summary item 4. That the calibration engine also converges worse in those states is likely related
(two coherent components share the same ADC bin) but not proven.

`LMX2594_4G.tcs`: `OUTA_MUX` = channel divider, `CHDIV` = /2, PLL N = 32 (VCO 8 GHz), `VCO_PHASE_SYNC` = 0. The
LMK04828 in `LMK04828_500M_CLKin0.tcs` runs PLL2 with /5 output dividers; the `_DIST` file instead passes CLKin1
straight through.

## Policy for `AlsLlrfLBL208` (current code)

`AlsLlrfLBL208.init_adc_cal()` runs right after the overlay load:

1. Freeze GCB/TSCB on all channels.
2. Disable the DAC drive (`dac_enable`) and run `restart_adc_tiles()`, which repeats the RF-ADC foreground
   calibration. The RX attenuators are already at 31.5 dB (FrontendControl sets them on every load). The freeze
   survives the tile reset, so TSCB stays frozen near zero instead of near its limits.
3. Restore GCB/TSCB from the board's calibration file if there is one (only GCB takes effect) and stay frozen.

Signals not driven by this board, such as the master-oscillator reference line, are only attenuated by the RX
attenuators during step 2, not removed; PG269 asks for no input energy at k·Fs/N during foreground calibration. The
LBL208 run 2 numbers for this sequence (-54 to -60 dBc) were measured with the CW tone *on* during the restart, so
they are a pessimistic estimate; a re-run with the input muted is an open item.

## Phase error budget (0.1° requirement)

ALS LLRF needs 0.1° phase stability. Clock jitter is not the limit: the measured additive jitter of CLK104A plus
RF-DAC is 43 fs RMS over [1 Hz, 1 MHz], i.e. 0.046° at 2998 MHz, and the intra-pulse band of a 5 µs pulse
(about [200 kHz, 10 MHz], SSB phase noise -144.25 dBc/Hz at 1 MHz offset) integrates to much less.

At Fs = 8·f_ref the gain/skew mismatch ε adds an image ε·x* exactly on the carrier. The measured phase becomes
φ + |ε|·sin(2φ + θ): a detector nonlinearity of up to ±|ε| rad that changes with the carrier phase relative to the
sample clock (e.g. reference-line drift, phase set-point changes). It does not cancel between the cavity and the
reference channel because each ADC channel has its own ε. Peak error per image level:

| Image | Peak phase error | Boot sequence giving it |
|---|---|---|
| -36 dBc | 0.9° | freeze at startup values (worst load) |
| -54 dBc | 0.11° | freeze → restart → restore (worst load, input not muted) |
| -60 dBc | 0.06° | freeze → restart → restore (best load) |
| -72 dBc | 0.014° | retrain on an offset tone |

The restart sequence is therefore marginal against 0.1° in the worst load measured so far; a phase sweep of the
carrier (to see the full ±|ε| swing rather than one point) with a muted restart will settle it. Frozen coefficients
do not follow temperature drift.

## Alternative: sample at Fs = 10·f_ref (non-IQ)

The fold onto the carrier is a property of the clock ratio: at Fs = 8·f_ref the carrier sits at 3·Fs/4 (IQ sampling)
and every interleaving product lies on the Fs/8 grid, which includes the carrier. Products for the ALS carrier
(6·f_ref) at the integer ratios within the 5 GSPS RF-ADC limit (8 sub-ADCs, products at k·Fs/8 and k·Fs/8 − f_in):

| Fs | Carrier | Nearest offset spur | Nearest gain/skew image | Harmonics on the carrier | Decimation to f_ref |
|---|---|---|---|---|---|
| 8·f_ref = 3997.1 MSPS (now) | 3·Fs/4 | on the carrier | on the carrier | HD3, HD5 | ÷8 |
| 9·f_ref = 4496.8 MSPS | 2·Fs/3 | 187 MHz away | 187 MHz away | HD2, HD4, HD5 | ÷9 not supported |
| 10·f_ref = 4996.4 MSPS | 3·Fs/5 | 125 MHz away | 250 MHz away | HD4 | ÷10 (supported on Gen 3) |

At **Fs = 10·f_ref** the residual interleaving errors become spurs 125 and 250 MHz from the carrier, which the
`llrf_dsp` I/Q averager and the loop bandwidth reject (a 125 MHz tone averaged over 5 µs leaves about 10⁻³ of its
amplitude). Calibration quality then sets only the SFDR, not the carrier phase, and even the untrained startup state
would meet 0.1°. Decimation by 10 gives the same 499.64 MSPS output as ÷8 today, so the PL clocking, DSP and IOC
timing are unchanged. Also: about 1 dB more SNR in the same bandwidth from the extra oversampling.

What it does not change: tracking on pulses still corrupts the calibration (it did so with an off-carrier probe too),
so calibration stays frozen in operation; HD4 still lands on the carrier, but it is static (amplitude-dependent, not
boot-dependent); the LMX2594 ÷2 ambiguity remains (9992.8 MHz VCO ÷ 2).

Costs: RFDC reconfiguration (ADC 4996.4 MSPS, ÷10) and rebuilt ALS overlays; for single-LMX clocking (OUTA/OUTB share
the channel divider) the DAC also moves to 10·f_ref with ×10 interpolation (the carrier stays in the DAC's 2nd
Nyquist zone, mix-mode; its image at 1998.6 MHz is outside the 3 GHz BPF); new LMX `.tcs` files and a SYSREF/MTS
check (`MIMO_5G_ZCU208` with `LMX2594_5G.tcs` is the starting point); 4996.4 MSPS is within 0.07 % of the RF-ADC
maximum, so check the speed-grade limit and tile power. A first check needs no rebuild: on the existing 5 GSPS
overlay, apply a tone at 3·Fs/5 and confirm the spurs 125 and 250 MHz away. The 5 GSPS work is item 2 of
[development_plan.md](development_plan.md).

## 5 GSPS (ZCU208, `llrf_mts_5g`)

First check of the Fs = 10·f_ref case (section "Alternative" above), December 2026, with
`doc/zcu208/adc_calibration_5g.ipynb` (`mimo_mts/utils/adc_cal_test.py`). Overlay `LLRF_5G_ZCU208` (now
`ALS_LLRF_ZCU208`): Fs = 5000 MSPS, ADC NCO 3000 MHz in the 2nd Nyquist zone, RFDC decimation 10 (captures at 500 MSPS, ±250 MHz). CW tone from the
`wave_gen` of DAC0 through the unfiltered DAC0 → ADC0 loopback, carrier -27.8 dBFS (`wave_gen` amplitude 1.0). Each
level is the mean of 5 spectra of 16 captures; ± is the standard deviation.

| Interleaving product | Predicted (3000 MHz tone) | Measured |
|---|---|---|
| Offset spur, 5·Fs/8 (3·Fs/8 folded) | 3125 MHz, 125 MHz from the carrier | 3125 MHz for both the 2973 and 3000 MHz tones, -67 dBc (about -95 dBFS) |
| Gain/skew image, 10·Fs/8 − f_in | 3250 MHz, 250 MHz from the carrier | not measured: at the edge of the capture band (3277 MHz for the 2973 MHz probe, outside it) |
| On the carrier | none | none |

| State | 3125 MHz spur |
|---|---|
| untrained (startup values, frozen) | -67.1 ± 1.9 dBc |
| trained 60 s on the 2973 MHz probe, frozen | -66.5 ± 1.3 dBc |
| 3000 MHz tone, probe-trained / carrier-trained | -66.6 ± 0.6 / -69.6 ± 1.4 dBc |
| three reloads: startup frozen / restored | -63.8, -61.5, -62.9 / -66.8, -61.5, -63.0 dBc |

- **Nothing falls on the carrier.** The nearest interleaving product is the offset spur 125 MHz (f_ref/4) away; the
  gain/skew image is predicted 250 MHz away. The I/Q averaging and the loop bandwidth reject both, so the carrier
  amplitude and phase do not depend on the calibration state, untrained startup values included. The 0.1° question of
  the 4 GSPS boot sequence does not arise; calibration sets only the SFDR.
- **Training has no measurable effect on the visible spur**, as expected: the 3125 MHz line is an offset (OCB)
  product, and GCB/TSCB act on the gain/skew image, which this capture band cannot see.
- **Restore:** GCB is restored exactly (71 words from the carrier-trained reference, the same as the probe-trained to
  carrier-trained change); TSCB read-back says nothing, as before.
- **Loopback level after a reload:** -28.0 to -29.6 dBFS (1.6 dB). Likely the same mechanism as Summary item 4: the
  DAC's Nyquist image at 5000 − 3000 = 2000 MHz aliases exactly onto 3000 MHz at the ADC, with no filter in the
  loopback.
- **Unexplained lines:** 2875 MHz (125 MHz below the 3000 MHz tone, -74 dBc) and 2836 / 3108 MHz around the 2973 MHz
  probe (-74 dBc). They move with the tone but are not on the Fs/8 grid; possibly DAC-side. Off the carrier either way.
- Still applies at 5 GSPS: tracking stays frozen during pulses (it corrupts the coefficients whatever Fs is), and HD4
  lands on the carrier (static, amplitude-dependent).

The LBL208 run below has the drive level, the filter and the probe frequency to measure the image as well.

## 5 GSPS (LBL208, `llrf_mts_5g`)

December 2026, `doc/lbl208/adc_calibration_5g.ipynb`, overlay `ALS_LLRF_LBL208`. DAC6 → ADC7 loopback through the front
end with its 3 GHz filter (DAC6 attenuator 15 dB, ADC7 attenuators 2/2 dB). ADC NCO at 3110 MHz, so that the tone, the
offset spur (3125 MHz) and the gain/skew image (10·Fs/8 − f_in: 3260 MHz for the 2990 MHz probe) are all in the capture
band. Carrier -15.6 dBFS, constant within 0.1 dB over the reloads. One channel (ADC7), one board.

**Mode 2, the setting of the overlay** (2990 MHz probe, mean of 5 spectra):

| State | Image, 3260 MHz | Offset spur, 3125 MHz |
|---|---|---|
| tracking with the tone on, then frozen | -44.3 dBc | -68.2 dBc |
| trained 60 s on the probe, frozen | -44.3 dBc | -68.4 dBc |
| three reloads, frozen at startup values | -45.4, -41.0, -45.4 dBc | -72.4, -69.7, -72.9 dBc |
| + restore from file | -42.4, -40.7, -42.5 dBc | -70.5, -70.2, -71.4 dBc |
| freeze + muted `restart_adc_tiles()` (**IOC without a calibration file**) | -50.2, -55.8, -57.5 dBc | -83.4, -80.4, -80.9 dBc |
| + restore from file | -50.1, -49.8, -49.8 dBc | -82.3, -82.3, -81.4 dBc |

**Calibration modes** (sections 9 and 10 of the notebook). For each run: overlay reloaded, mode set, ADC7's tile
restarted without signal with `StartUp()`; image level with the calibration frozen, then trained on the probe (5 s; 60 s
in the AutoCal reference run).

| Run | Carrier, 2990 MHz | Frozen after restart, 2990 / 3060 MHz probe | Trained, 2990 / 3060 MHz probe |
|---|---|---|---|
| Mode 2 | -15.5 dBFS | -57.5 / -58.5 dBc | -44.0 / -44.8 dBc |
| Mode 1 | -17.5 dBFS | -54.5 / -54.7 dBc | -55.6 / -55.8 dBc |
| AutoCal, first run | -15.5 dBFS | -61.1 / -61.1 dBc | **-65.7 / -63.6 dBc** |
| AutoCal, reference | -17.3 dBFS | not measured | **-38.9 / -38.5 dBc** |
| AutoCal, restart 0 | -17.4 dBFS | -54.9 / -54.4 dBc | -39.0 / -38.5 dBc |
| AutoCal, restart 1 | -15.7 dBFS | -58.8 / -59.4 dBc | -41.1 / -41.8 dBc |
| AutoCal, restart 2 | -17.4 dBFS | -57.0 / -56.4 dBc | -39.1 / -38.6 dBc |

Restoring the file of the AutoCal reference run gave -50.2, -46.9 and -48.9 dBc (2990 MHz), worse than not restoring.

- **Nothing on the carrier**, as on the ZCU208: with a 3000 MHz tone the image is at 3250 MHz (-44 dBc) and the offset
  spur at 3125 MHz. The calibration sets the SFDR, not the accuracy of the carrier amplitude and phase.
- **Do not train at 5 GSPS.** Training raised the image in Mode 2 and in the three AutoCal repeats, by 13 to 18 dB. The
  good AutoCal result of the first run did not repeat, at either carrier level; the cause of the difference is not known.
- **Freeze + restart without signal, and no calibration file**, is the best repeatable state: -50 to -61 dBc over nine
  restarts in the three modes. This is what the IOC does without `/boot/adc_cal_5g.json`; do not create that file.
- **The mode makes no clear difference in that state**: at 2990 MHz AutoCal gave -55 to -61 dBc (4 restarts), Mode 2 -50
  to -58 dBc (4 restarts), Mode 1 -54.5 dBc (1). There is no reason here to change the overlays from Mode 2, the default
  of the IP.
- **The frequency ranges of PG269 do not explain it.** After aliasing, 2990 MHz is at 0.402·Fs (Mode 1 range) and
  3060 MHz at 0.388·Fs (Mode 2 range), but Mode 2 trains badly at both, and AutoCal, meant for any frequency, too. The
  4 GSPS probe, where Mode 2 trains well, is at 0.257·Fs.
- **Two carrier levels after `StartUp()` of the single tile**: about -15.6 dBFS in 3 runs and -17.4 dBFS in 4, the same
  before and after training, in AutoCal as well as Mode 1. It is not an effect of the mode. The seven loads and restarts
  with `Reset()` of all tiles (`restart_adc_tiles()`, as in the IOC) all gave -15.5 to -15.6 dBFS. Cause not known; do
  not restart a single tile with `StartUp()` in operation.
- **Changing the mode.** Set it, then `StartUp()` of the running tile, which keeps the current settings; `Reset()` goes back
  to the settings of the bitstream. `ShutDown()` of all ADC tiles followed by `StartUp()`, the sequence of PG269, timed
  out (tile 1, the clock source of the others, at state 3); an overlay reload recovers it.
- The loopback gain rises with the drive (+27 % from amplitude 0.125 to 1.0, phase about 1° over the upper half). The
  curve is the same with 10 dB more ADC attenuation, so it comes from ahead of the ADC attenuators.

## Training (pilot) tone at boot

A tone injected through a directional coupler in front of each ADC (as for BPM pilot tones), driven by a spare DAC
channel, allows retraining at every boot (about 60 s, then freeze), which gave -72 to -74 dBc on the LBL208.

- **It is needed on every ADC channel whose phase matters.** Each RF-ADC channel is a separate interleaved converter
  with its own offset, gain and time-skew mismatches, and GCB/TSCB/OCB coefficients are per channel (the calibration
  file stores them per channel; images differed per channel and per load). Training coefficients cannot be copied from
  one channel to another. At least the cavity probe(s) and the master-oscillator reference line, since cavity phase is
  measured against it; forward/reflected channels if their phase is used. One DAC channel and a 1:N splitter can feed
  all couplers; all channels train in parallel.
- **Level and frequency.** GCB/TSCB need more than -40 dBFS at each ADC; size the coupler and splitter loss for it.
  Use an offset frequency inside the 3 GHz BPF whose image is off the carrier, e.g. 2973 MHz (image 3027 MHz), as in
  the tests. Training must not run with the 3·Fs/4 carrier present, so drive RF off during training.
- **Later extension, drift tracking:** with a continuous pilot tone, calibration could track between pulses and be
  frozen shortly before each pulse via the PL `cal_freeze` port (`DisableFreezePin = 0`, freeze takes about 7 µs),
  timed from an EVR pre-trigger. This follows temperature drift but needs firmware and has not been tested.
- At Fs = 10·f_ref the pilot tone is not needed for phase accuracy.

## Open items

1. **Decisive test** (`adc_calibration.ipynb` step 15) on the LBL208 with clean loopback data: single-LMX clocking
   (item 3), a ~3 GHz band-pass filter, or an external generator. Train on the offset tone, freeze, save; then about
   five times: reload, freeze immediately, restore, measure; and the alternative freeze → `restart_adc_tiles()` →
   restore. Restore near the trained reference → the `AlsLlrfLBL208` policy is complete. Well below → TSCB cannot
   be restored; use the restart variant or retrain on an offset tone at every boot (needs a tone injection path).
2. Measure the DAC-to-ADC loop phase at exactly 3000 MHz across CLK104 re-programmings to confirm the RF phase
   jumps directly.
3. DAC-to-ADC clock phase (outside this MR):
   - **Impact on ALS operation: absorbed.** All ADC tiles are clocked from the ADC LMX through tile 225, so an ADC
     LMX shift moves every ADC channel equally, including the master-oscillator reference line; cavity phase relative
     to the reference is unchanged. A DAC LMX shift is a static drive-phase offset, which the polar phase loop
     (`phs_loop`, integral action) removes, so the cavity reaches its phase setpoint whatever the DAC phase after a
     reboot. Caveats: I/Q feedback would need the loop phase calibrated at each boot (a 135° error destabilizes it);
     if the phase integrator resets every pulse, the offset must be corrected within each 5 µs pulse; anything stored
     in DAC-phase terms across reboots (feedforward tables, loop-phase or latency diagnostics) shifts with it.
   - **Chosen approach where a fixed phase is wanted: clock ADC and DAC from one LMX2594.** RFoutA and RFoutB share
     the same channel divider (datasheet Figure 24, Table 9), so their relative phase is fixed whichever way the ÷2
     starts. Each CLK104 LMX brings out both outputs (`RF1_CLKO_A`/`_B`, J27–J30), ADC and DAC both run at 4 GSPS, and
     `LMX2594_4G.tcs` already routes OUTB through the channel divider (`OUTB_MUX` = 0). Cable ADC-LMX OUTA to the ADC
     clock and OUTB to the DAC clock: the phase-detector frequency and the optimized CLK104A loop filter stay
     unchanged, the DAC gets the same low-noise clock, and the DAC LMX can be powered down. To check: OUTB power into
     the DAC clock input, and the CLK104A layout and cabling. On the LBL208 this also gives a loopback without the
     4 dB level jumps, i.e. clean calibration data without a filter, and directly tests the explanation in Summary
     item 4.
   - **Rejected: LMX2594 phase-sync mode.** `VCO_PHASE_SYNC` is a register bit (R0[14]), not a pin. The current
     setup is datasheet SNAS696C §7.3.10 **Category 1** (no SYNC pulse needed), but sync mode moves the ÷2 into the
     feedback loop (IncludedDivide = 4); with minimum N = 28 the phase detector would have to drop from 250 to
     62.5 MHz, with ~6 dB more in-band PLL noise and a re-tuned loop filter. Not acceptable for the CLK104A's loop
     filter, which is optimized for lowest additive phase noise at 4 GHz. (The LMX SYNC pins are wired on the CLK104,
     schematic 038-05007-01 rev A02, but are only required for Category 3.)
   - **LMK04828 dividers:** in PLL2 mode the LMX references come from /5 DCLKout dividers excluded from SYNC
     (`0x144 = 0xFF`). This matters only while the two LMXs use separate references; single-LMX clocking or the
     `_DIST` configuration (dividers /1, available on CLK104A) avoids it.
4. Boot policy: done (freeze → muted `restart_adc_tiles()` → restore). To verify on the LBL208: repeat step 15 with
   the DAC disabled during the restart, and sweep the carrier phase to measure the peak error against 0.1°.
5. Longer term: pilot-tone injection for training at boot, or Fs = 10·f_ref (sections above). The ZCU208 check at
   5 GSPS confirms the offset spur 125 MHz from a 3·Fs/5 carrier and nothing on it (section "5 GSPS"); so does the LBL208.
6. Why training at 5 GSPS raises the image, and why AutoCal trained well once in five runs (section "5 GSPS (LBL208)").
   It affects only the SFDR. At 4 GSPS AutoCal was not tried; Mode 2 trains well there.

## LBL208

Same procedure through the LBL analog front end (`ALS_LLRF_LBL208`, CI overlay from pipeline 19508). Run 1
(`doc/lbl208/adc_calibration.ipynb` in commit c73a64e) is **not valid for the calibration questions**:

- The loopback arrived on ADC7, but the front-end attenuators mapped to ADC7 (slice 7, attenuators 2/3, per
  `doc/lbl208/als_llrf_mts_ffe.ipynb`) did not change its level; the path is apparently through other attenuators.
  The notebook's step 3b now measures which attenuators are in the path.
- From the first overlay reload on, the carrier was -56 to -65 dBFS, below the -40 dBFS GCB/TSCB need. Steps 5-10
  ran at -37 dBFS (marginal) and reached about -65 dBc image level, against -80 to -85 dBc on the ZCU208 at -29 dBFS.
- The `FrontendControl` driver now sets all RX attenuators to 31.5 dB on every overlay load (known, safe state).
- Front-end channel mapping (run 2, step 3b): the loopback on **ADC7** is controlled by **slice 4, attenuators 0/1**,
  which `doc/lbl208/als_llrf_mts_ffe.ipynb` maps to ADC0. The board appears to have a **reversed** ADC-to-slice
  mapping (front-end channel n feeding ADC 7-n); one loopback cannot prove the full pattern. Nothing in `mimo_mts`
  uses the per-ADC map yet; any per-channel attenuation (driver helper, IOC PV) must use the verified mapping.

**Run 2 (valid)**, commit 4959442: CLK104A with the LMK in distribution mode, a 3 GHz band-pass filter in the
front-end loopback, path through slice 4 attenuators 0/1 for ADC7, carrier **-17.0 to -18.2 dBFS over all 8 overlay
reloads**. The constant level confirms that the ZCU208 level jumps came from the unfiltered loopback (DAC image on the
probe's ADC bin) with independent clock dividers.

| Check | LBL208 run 2 | ZCU208 |
|---|---|---|
| TSCB write | override bit set, value and image unchanged | same |
| GCB zeroed vs trained | -60.1 vs -71.1 dBc | -61.5 vs -80.8 dBc |
| tracking on 5 µs pulses (2 min) | -73.5 → **-44.7 dBc**; frozen: -70.9 | -81.7 → -51.7 dBc |
| training 60 s at 3·Fs/4 vs 2973 MHz | **-39.1** vs -70.0 dBc | -49.6 vs -79.7 dBc |

**Decisive restore test** (step 15, trained reference -72.5 dBc, image at 3027 MHz):

| Reboot | startup, frozen | + restore | freeze + `restart_adc_tiles()` + restore |
|---|---|---|---|
| 0 | -49.9 | -53.6 | -59.7 |
| 1 | -60.3 | -70.6 | -57.7 |
| 2 | -48.1 | -46.1 | -54.1 |
| 3 | -48.9 | -52.2 | -58.3 |
| 4 | -36.3 | -35.7 | -54.3 |

- **Restore-and-freeze does not reproduce the trained state.** GCB is restored exactly, TSCB stays 163-214 LSB from
  the trained values, and the image is no better than the (unpredictable) startup values.
- Freeze + `restart_adc_tiles()` + restore is consistently better (-54 to -60 dBc) but 13-18 dB above the
  reference. The TSCB distance is unchanged by the restart (frozen TSCB survives it), so the gain is not explained;
  this restart also ran with the CW tone on, while PG269 wants the input muted for the foreground calibration.
- Only retraining on the offset tone reaches the reference (-74.3 dBc after 60 s).
- Trained states bottom out at about -70 to -74 dBc here, against -81 to -85 dBc on the ZCU208. One unverified
  candidate: a DAC spur at Fs/2 + 1027 MHz = 3027 MHz, inside the 3 GHz filter's passband.

**Training level.** GCB/TSCB estimate the mismatch from the input signal and stop working below -40 dBFS (PG269). The
data are consistent with a level dependence (ZCU208 at -29 dBFS: -81 to -85 dBc; LBL208 at -37 dBFS: about -65 dBc;
below -40 dBFS: -34 to -44 dBc), but the boards differ, so this is not yet a clean comparison. Train at about -15 dBFS;
a training-level sweep on one board (-40 to -10 dBFS) would quantify it.

## Pitfalls found on the way

- After an overlay load the internal trigger can take many seconds before the first capture; captures are all zeros
  until then (pre-existing RTL issue). The notebooks' `capture()` waits for it.
- Resetting ADC tiles **without** re-running MTS and the FIFO setup scrambles the data path and leaves the capture
  logic stuck until the next overlay load. Use `restart_adc_tiles()`.
- Loading an overlay over a running one without `ol.free()` gave inconsistent results. Restart the kernel between
  notebook runs.
