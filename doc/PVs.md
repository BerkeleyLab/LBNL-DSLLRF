# EPICS Process Variables

The IOCs (`sudo -E {mimo,llrf}-{zcu208,lbl208,zcu216}-ioc`, `mimo-5g-{zcu208,lbl208}-ioc`) publish the PVs below, all under
the IOC prefix `$P` (the overlay name, e.g. `ALS_LLRF_LBL208`). The tables at the end are generated from the IOC code
(`python -m mimo_mts.ioc.gen_pv_docs`, checked in CI); the notes here explain how to use each group.
Setpoints have a matching `:RBV` readback where the hardware can be read back.

## Waveforms

`ADC{n}:IWF` / `ADC{n}:QWF` are the raw captures of each ADC (int16 counts, time axis `ADC:TWF` in ns). `DSP:ADC{n}:AWF`
and `DSP:ADC{n}:PWF` are amplitude and phase after averaging by the IOC decimation (time axis `DSP:TWF`). They update
on every capture-done interrupt where the overlay has one, otherwise periodically.

## Pulse statistics

Set the window with `DSP:ADC{n}:pulse_stat:start_ns` and `end_ns` (on the `DSP:TWF` axis); the IOC publishes the mean
and standard deviation of amplitude and phase inside it for every capture.

## Startup state

The IOCs start with the DACs disabled: `rf_control:dac_enable` bit 0 is cleared at boot (bit 1, `pulse_enable`, keeps
the IOC's default). Set bit 0 (the "DAC Enable" button) to drive the DACs. The waveform loaded at boot is all ones
(full-scale I); on `mimo_mts_5g` bitstreams older than development plan item 14, where `dac_enable` does not gate the
DAC outputs, the IOC starts with zeros instead. Bit 3 of `dac_enable` arms all one-shot captures at once (used by the
IOC; not for operators).

The ALS LLRF IOCs (`llrf_mts_5g`) have no `dac_enable`: their drives are off at boot until
`rf_control:soft_drive0_enable` (or `soft_drive1_enable`) is set, which also gates the waveforms, and no DAC carries a
drive until `rf_control:DAC{n}:src` chooses one.

## Trigger

`trigger:rate_hz` sets the internal trigger rate in Hz (`:RBV` the rate in effect); it writes
`rf_control:trig_period`, in cycles of the 250 MHz DSP clock, and 0 turns the internal trigger off. The trigger
source is `rf_control:trig_sel` (internal, EVR or external). On the ALS LLRF IOCs the rate is
`rf_control:int_trigger_period` and the source `rf_control:trig_src`; the LBL208 one boots on the EVR.

## RF control

One PV per register: on the MIMO IOCs those of `axil_rf_control` (`designs/ip/rtl/axil_rf_control.json`: trigger source,
period, delay and divider, pulse length, DAC/pulse enable), on the ALS LLRF IOCs those of the uspas_llrf core
(`designs/ip/rtl/axil_llrf_core.json`). Values are the raw register values (clock cycles of the DSP clock, loop gains
and setpoints in DSP units). Read-only registers (status and loop monitors) have only the `:RBV` PV.

The ALS LLRF IOCs also have the operator PVs `rf_control:loop{0,1}:*` in ADC or DAC counts, degrees and ns, and the
choices `rf_control:trig_src`, `loop{0,1}:adc_chan` and `DAC{n}:src`.

**Amplitude setpoint.** Each loop has one, `loopN:amp`: the amplitude at the DAC in open loop and at the feedback ADC in
closed loop (`loopN:amp:at:RBV` says which). `loopN:amp:loop` opens and closes the loop and keeps the number: the IOC
converts the register for the new state.

- `loopN:amp:drive_cal` (open loop, per DAC count) and `loopN:amp:field_cal` (closed loop, per ADC count) set the unit.
  With both at 1 the setpoint is in counts. **Then the same number is a different field in open and closed loop**, unless
  the path from DAC to ADC has a gain of 1: write the wanted ADC amplitude before closing, or set `drive_cal` to the
  measured ADC counts per DAC count.
- A new factor writes nothing to the board. `loopN:amp:RBV` shows the new number; the factor is used at the next write of
  the setpoint or the next opening or closing, which converts the value the board has.
- While the loop switches, its amplitude PI is in reset: the drive drops to the feed-forward table for a moment, and a
  closed loop starts from there.
- Opening also turns off the amplitude table and sine modulation, which are in the units of the closed or open loop.
- `loopN:amp:status:RBV` says if a setpoint was limited, a closing refused because the setpoint does not fit the register
  (at most 19898 ADC counts), or `field_cal` was set for another ADC than the one the loop uses.
- A write of the raw `loopN_amp_enable` switches the loop without any conversion.

**Physical units.** The IOC loads the site's EPICS records from `/boot/llrf_site.db` if the file is there
(`MIMO_MTS_SITE_DB` overrides the path), with `$(P)` as its prefix. That file sets the calibration factors at start and
holds the operator PVs in physical units; it describes the installation, so it is not in this repository. The unit has to
be linear in amplitude (MV, not W). [llrf_site_example.db](llrf_site_example.db) is a template with invented numbers. An
error in the file stops the IOC.

Each loop's tables are waveform PVs, with one element per table entry and entry 0 at the start of the drive pulse. An
entry lasts 4 ns × 2^`loopN_pulse_res_shift`; `loopN:ff:TWF` and `loopN:mod:TWF` are the time axes. A shorter array is
padded with zeros, and `:RBV` is the table read back after a write of the PV.

- `loopN:ff:amp:dac` (DAC counts) and `loopN:ff:phs` (degrees), 4096 entries: feed-forward, added to the drive in open
  and closed loop. There is no enable bit: write zeros to turn it off.
- `loopN:mod:amp:adc` (ADC counts, for a closed loop) and `loopN:mod:phs` (degrees), 16384 entries: added to the
  setpoints up to entry `loopN_mod_len`, while `loopN_amp_mod_enable` or `loopN_phs_mod_enable` is 1.

The tables do not follow the setpoints and stay in counts whatever the calibration factors. In a pulsed closed loop, a
modulation of minus the setpoint in ADC counts (`loopN:amp` / `loopN:amp:field_cal`) over the loop latency
(`loopN_mod_len` = 114 on the ZCU208 loopback) keeps the amplitude PI from integrating before the field arrives; write
it again after each change of the setpoint.

## RFDC mixers

Operators set the RF frequency: `rfdc_mixer:adc_rf_freq_mhz` / `dac_rf_freq_mhz` for all ADCs or DACs,
`rfdc_mixer:{ADC,DAC}{n}:rf_freq_mhz` for one channel, in MHz between 0 and the sampling rate (e.g. 3000 for the ALS
carrier). The IOC derives the fine-mixer NCO frequency and the Nyquist zone from it (`mimo_mts/utils/rfdc_freq.py`):
zone 2 above Fs/2, where the spectrum is inverted, so 3 GHz at 4 GSPS becomes DAC NCO −3000 MHz, ADC NCO +3000 MHz,
zone 2. The NCO PVs themselves (`rfdc_mixer:{adc,dac}_mixer_nco_*`, `rfdc_mixer:{ADC,DAC}{n}:nco_*`: signed frequency in
MHz, Nyquist zone 1 or 2, phase in degrees) remain for experts.

The `:RBV` PVs are read from the RFDC every 0.5 s, so they show a setting that was lost or changed outside the IOC, for
example by a notebook that loaded the overlay again; the IOC also logs a warning. The RF frequency is computed from the
NCO frequency and the zone that were read. The `:RBV` for all ADCs or all DACs is NaN (alarm INVALID) when the channels
differ. A channel that cannot be read keeps its last values with an INVALID alarm.

## DAC waveform, modes and CW

`DAC:IWF` and `DAC:QWF` are the I/Q baseband waveform (int16) for all DACs; writing either writes both (a shorter
array is padded with zeros). `DAC:TWF` is the time axis in ns at the complex input rate (DAC rate / interpolation).
`DAC:fill_ones` fills them quickly: 1 = constant full-scale I (Q = 0, a CW at the DAC RF frequency once the DACs are
enabled), 0 = zeros.

On overlays with one waveform generator per DAC (`mimo_mts_5g`), each DAC also has:

- `DAC{n}:IWF` / `DAC{n}:QWF`: its own waveform (the shared `DAC:IWF` / `QWF` still write the same one to all DACs,
  and then update these PVs too); `DAC{n}:AWF` / `DAC{n}:PWF` are its amplitude and phase, for plotting.
- `DAC{n}:mode`: `single` (play the waveform once per trigger), `loop` (a trigger starts playback that repeats until
  the mode changes) or `CW` (constant output); `DAC{n}:mode:RBV` is the mode in effect.
- `DAC{n}:cw:amp` (0–1, fraction of full scale) and `DAC{n}:cw:phase` (degrees): the CW amplitude and phase. The CW
  frequency is the DAC mixer frequency (`rfdc_mixer:DAC{n}:rf_freq_mhz` or `dac_rf_freq_mhz`).
- Mode and CW settings are staged: write them for any number of DACs, then `DAC:apply` = 1 makes all of them active
  on the same clock (phase-coherent changes across channels).
- `DAC{n}:wave_length` (ns, `:RBV` the value applied) and `DAC:wave_length` (all DACs): how much of the waveform is
  played: the pulse length in single mode, the period in loop mode. Rounded to one generator row (20 samples, 4 ns
  at 5 GSPS); 0 plays the whole memory (16.4 µs). Between playbacks the DACs output zero. On these overlays
  `rf_control:pulse_length` (cycles of the 4 ns DSP clock) has no hardware effect of its own; writing it sets
  `DAC:wave_length` to the same duration, as `pulse_length` set the DAC pulse on the older overlays.

## RF-ADC calibration

On every IOC whose overlay has the RF Data Converter; background in `mimo_mts/drivers/adc_calibration.py` and
`doc/adc_calibration_findings.md`.

- `adc_cal:freeze` (all ADCs) or `adc_cal:ADC{n}:freeze` (one ADC): 1 freezes, 0 resumes GCB/TSCB background
  calibration; `adc_cal:ADC{n}:frozen:RBV` is the status reported by the RFDC.
- `adc_cal:save` / `adc_cal:restore`: write 1 to save all coefficients to `adc_cal:file`, or to restore GCB/TSCB from
  it and freeze. One file per board and sampling rate: `/etc/mimo_mts/adc_cal.json`, or the `adc_cal_file` of the overlay
  configuration (`/boot/adc_cal_5g.json` for `llrf_mts_5g`); `MIMO_MTS_ADC_CAL_FILE` overrides both.
- `adc_cal:release_override`: write 1 to hand all calibration blocks back to the calibration engine.
- `adc_cal:status`: result of the last action.

At start, `AlsLlrfLBL208` freezes the calibration, re-runs the foreground calibration with the DAC drive off and
restores the saved coefficients if the file exists; the other IOCs leave background calibration tracking. To train:
apply a CW signal off the ALS carrier (above -40 dBFS, ideally near -10 dBFS), unfreeze, wait about 60 s, freeze and
save.

## Telemetry (LBL208)

Only `AlsLlrfLBL208`, under `$P:pmbus` with `$P` = `ALS_LLRF_LBL208`. Power-supply readings (read-only) with typical
values: `psu_vout` 12.1 V, `psu_vin` 122 V, `psu_iout` 2.3 A, `psu_iin` 0.3 A, `psu_pout` 28.6 W, `psu_pin` 35.5 W,
`psu_temperature_{1,2}` 24 °C, `psu_fan_speed_1` 4480 rpm. Which `psu_*` PVs exist depends on the sensors the power
supply reports; the table lists all the driver supports. `psu_status` is the 16-bit status word ([bit
definitions](../mimo_mts/drivers/telemetry/pmbus.py#L141)). The two chassis fans: `chassis_fan_speed_{1,2}` sets the
speed, `chassis_fan_speed_{1,2}:RBV` reads it, in rpm.

## PV reference (generated)

<!-- BEGIN GENERATED PV TABLES: python -m mimo_mts.ioc.gen_pv_docs -->

### IOCs

| IOC class | Entry point | Overlay | Prefix `$P` | ADCs / DACs | Records |
|---|---|---|---|---|---|
| `AlsLlrfZCU208` | `llrf-zcu208-ioc` | `ALS_LLRF_ZCU208` | `ALS_LLRF_ZCU208` | 8 / 8 | 624 |
| `AlsLlrfLBL208` | `llrf-lbl208-ioc` | `ALS_LLRF_LBL208` | `ALS_LLRF_LBL208` | 8 / 8 | 773 |
| `MimoZCU208` | `mimo-zcu208-ioc` | `MIMO_ZCU208` | `MIMO_ZCU208` | 8 / 8 | 291 |
| `Mimo5GZCU208` | `mimo-5g-zcu208-ioc` | `MIMO_5G_ZCU208` | `MIMO_5G_ZCU208` | 8 / 8 | 373 |
| `Mimo5GLBL208` | `mimo-5g-lbl208-ioc` | `MIMO_5G_LBL208` | `MIMO_5G_LBL208` | 8 / 8 | 501 |
| `MimoLBL208` | `mimo-lbl208-ioc` | `MIMO_LBL208` | `MIMO_LBL208` | 8 / 8 | 291 |
| `MimoZCU216` | `mimo-zcu216-ioc` | `MIMO_ZCU216` | `MIMO_ZCU216` | 16 / 16 | 515 |

`{n}` is the ADC or DAC channel (0 to ADCs − 1 or DACs − 1 of the IOC), `{i}` the chassis fan (1, 2). Front end: `{a}` is the attenuator of the channel (0–1 on an ADC, 0 on a DAC; ADC0–7, DAC2–7), `{c}` the slice named by its converter pair as on the Rev1 interposer (`DAC_0_1` … `DAC_6_7`, `ADC_0_1` … `ADC_6_7`; `Slice_DAC_0_1` has no SPI bus, as its chip select is the power enable: always absent, sensors NaN), `{k}` its INA239 sensor (0–2). All names start with `$P:`. Every IOC also has the standard `devIocStats` records under `$P:ioc`.

### DAC waveforms, modes and CW

| PV | Type | Description | Units | IOCs |
|---|---|---|---|---|
| `DAC:IWF` | waveform | DAC waveform I, all DACs | cnt | all |
| `DAC:QWF` | waveform | DAC waveform Q, all DACs | cnt | all |
| `DAC:TWF` | waveform | Time axis of the DAC waveform | ns | all |
| `DAC:apply` | bo | Apply staged DAC modes / CW, all DACs |  | `AlsLlrfZCU208`, `AlsLlrfLBL208`, `Mimo5GZCU208`, `Mimo5GLBL208` |
| `DAC:fill_ones` | bo | Fill all DAC waveforms: 0 zeros, 1 ones |  | all |
| `DAC:wave_length` | ao | All DACs waveform length, 0 = whole | ns | `AlsLlrfZCU208`, `AlsLlrfLBL208`, `Mimo5GZCU208`, `Mimo5GLBL208` |
| `DAC{n}:AWF` | waveform | DAC{n} waveform amplitude | cnt | `AlsLlrfZCU208`, `AlsLlrfLBL208`, `Mimo5GZCU208`, `Mimo5GLBL208` |
| `DAC{n}:IWF` | waveform | DAC{n} waveform I | cnt | `AlsLlrfZCU208`, `AlsLlrfLBL208`, `Mimo5GZCU208`, `Mimo5GLBL208` |
| `DAC{n}:PWF` | waveform | DAC{n} waveform phase | deg | `AlsLlrfZCU208`, `AlsLlrfLBL208`, `Mimo5GZCU208`, `Mimo5GLBL208` |
| `DAC{n}:QWF` | waveform | DAC{n} waveform Q | cnt | `AlsLlrfZCU208`, `AlsLlrfLBL208`, `Mimo5GZCU208`, `Mimo5GLBL208` |
| `DAC{n}:cw:amp` | ao | DAC{n} CW amplitude (fraction of FS) |  | `AlsLlrfZCU208`, `AlsLlrfLBL208`, `Mimo5GZCU208`, `Mimo5GLBL208` |
| `DAC{n}:cw:phase` | ao | DAC{n} CW phase | deg | `AlsLlrfZCU208`, `AlsLlrfLBL208`, `Mimo5GZCU208`, `Mimo5GLBL208` |
| `DAC{n}:mode` | mbbo | DAC{n} mode (active on DAC:apply) |  | `AlsLlrfZCU208`, `AlsLlrfLBL208`, `Mimo5GZCU208`, `Mimo5GLBL208` |
| `DAC{n}:mode:RBV` | mbbi | DAC{n} active mode |  | `AlsLlrfZCU208`, `AlsLlrfLBL208`, `Mimo5GZCU208`, `Mimo5GLBL208` |
| `DAC{n}:wave_length` | ao | DAC{n} waveform length, 0 = whole | ns | `AlsLlrfZCU208`, `AlsLlrfLBL208`, `Mimo5GZCU208`, `Mimo5GLBL208` |
| `DAC{n}:wave_length:RBV` | ai | DAC{n} waveform length applied | ns | `AlsLlrfZCU208`, `AlsLlrfLBL208`, `Mimo5GZCU208`, `Mimo5GLBL208` |

### ADC waveforms and time axes

| PV | Type | Description | Units | IOCs |
|---|---|---|---|---|
| `ADC:TWF` | waveform | Time axis of the ADC waveforms | ns | all |
| `ADC{n}:IWF` | waveform | ADC{n} captured I samples | cnt | all |
| `ADC{n}:QWF` | waveform | ADC{n} captured Q samples | cnt | all |
| `DSP:ADC{n}:AWF` | waveform | ADC{n} amplitude, decimated | cnt | all |
| `DSP:ADC{n}:PWF` | waveform | ADC{n} phase, decimated | deg | all |
| `DSP:TWF` | waveform | Time axis of the DSP waveforms | ns | all |
| `rf_control:loop0:ff:TWF` | waveform | Loop 0 feed-forward time axis | ns | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0:mod:TWF` | waveform | Loop 0 modulation time axis | ns | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1:ff:TWF` | waveform | Loop 1 feed-forward time axis | ns | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1:mod:TWF` | waveform | Loop 1 modulation time axis | ns | `AlsLlrfZCU208`, `AlsLlrfLBL208` |

### Pulse statistics

| PV | Type | Description | Units | IOCs |
|---|---|---|---|---|
| `DSP:ADC{n}:pulse_stat:amp:mean` | ai | ADC{n} pulse amplitude mean | cnt | all |
| `DSP:ADC{n}:pulse_stat:amp:std` | ai | ADC{n} pulse amplitude std | cnt | all |
| `DSP:ADC{n}:pulse_stat:end_ns` | longout | ADC{n} pulse window end | ns | all |
| `DSP:ADC{n}:pulse_stat:phs:mean` | ai | ADC{n} pulse phase mean | deg | all |
| `DSP:ADC{n}:pulse_stat:phs:std` | ai | ADC{n} pulse phase std | deg | all |
| `DSP:ADC{n}:pulse_stat:start_ns` | longout | ADC{n} pulse window start | ns | all |

### Trigger

| PV | Type | Description | Units | IOCs |
|---|---|---|---|---|
| `trigger:rate_hz` | ao | Internal trigger rate, 0 = off | Hz | all |
| `trigger:rate_hz:RBV` | ai | Internal trigger rate | Hz | all |

### RF control (`axil_rf_control` registers; `AlsLlrf*`: `axil_llrf_core`)

| PV | Type | Description | Units | IOCs |
|---|---|---|---|---|
| `rf_control:DAC{n}:src` | mbbo | DAC{n}: drive added to its waveform |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:DAC{n}:src:RBV` | mbbi | DAC{n}: drive added (readback) |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:amp_loop_enable` | longout | Amplitude loop enable |  | `MimoZCU208`, `Mimo5GZCU208`, `Mimo5GLBL208`, `MimoLBL208`, `MimoZCU216` |
| `rf_control:amp_loop_enable:RBV` | longin | Amplitude loop enable |  | `MimoZCU208`, `Mimo5GZCU208`, `Mimo5GLBL208`, `MimoLBL208`, `MimoZCU216` |
| `rf_control:amp_loop_err:RBV` | longin | Amplitude loop error |  | `MimoZCU208`, `Mimo5GZCU208`, `Mimo5GLBL208`, `MimoLBL208`, `MimoZCU216` |
| `rf_control:amp_loop_ki` | longout | Amplitude loop integral gain |  | `MimoZCU208`, `Mimo5GZCU208`, `Mimo5GLBL208`, `MimoLBL208`, `MimoZCU216` |
| `rf_control:amp_loop_ki:RBV` | longin | Amplitude loop integral gain |  | `MimoZCU208`, `Mimo5GZCU208`, `Mimo5GLBL208`, `MimoLBL208`, `MimoZCU216` |
| `rf_control:amp_loop_kp` | longout | Amplitude loop proportional gain |  | `MimoZCU208`, `Mimo5GZCU208`, `Mimo5GLBL208`, `MimoLBL208`, `MimoZCU216` |
| `rf_control:amp_loop_kp:RBV` | longin | Amplitude loop proportional gain |  | `MimoZCU208`, `Mimo5GZCU208`, `Mimo5GLBL208`, `MimoLBL208`, `MimoZCU216` |
| `rf_control:amp_loop_reset` | longout | Amplitude loop reset |  | `MimoZCU208`, `Mimo5GZCU208`, `Mimo5GLBL208`, `MimoLBL208`, `MimoZCU216` |
| `rf_control:amp_loop_reset:RBV` | longin | Amplitude loop reset |  | `MimoZCU208`, `Mimo5GZCU208`, `Mimo5GLBL208`, `MimoLBL208`, `MimoZCU216` |
| `rf_control:amp_loop_setpoint` | longout | Amplitude loop setpoint |  | `MimoZCU208`, `Mimo5GZCU208`, `Mimo5GLBL208`, `MimoLBL208`, `MimoZCU216` |
| `rf_control:amp_loop_setpoint:RBV` | longin | Amplitude loop setpoint |  | `MimoZCU208`, `Mimo5GZCU208`, `Mimo5GLBL208`, `MimoLBL208`, `MimoZCU216` |
| `rf_control:amp_measured:RBV` | longin | Amplitude monitor |  | `MimoZCU208`, `Mimo5GZCU208`, `Mimo5GLBL208`, `MimoLBL208`, `MimoZCU216` |
| `rf_control:arc_permit_latch:RBV` | longin | arc_permit_latch |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:arc_permit_mask` | longout | arc_permit_mask |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:arc_permit_mask:RBV` | longin | arc_permit_mask |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:arc_permit_raw:RBV` | longin | arc_permit_raw |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:arc_permit_sum:RBV` | longin | arc_permit_sum |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:arc_reset_arc_dev` | longout | arc_reset_arc_dev |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:arc_reset_arc_dev:RBV` | longin | arc_reset_arc_dev |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:arc_reset_latch` | longout | arc_reset_latch |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:arc_reset_latch:RBV` | longin | arc_reset_latch |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:arc_test_mask` | longout | arc_test_mask |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:arc_test_mask:RBV` | longin | arc_test_mask |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:arc_test_stb` | longout | arc_test_stb |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:arc_test_stb:RBV` | longin | arc_test_stb |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:arc_testing:RBV` | longin | arc_testing |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:buf_delay` | longout | dsp clocks from wave_trig to the signal  |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:buf_delay:RBV` | longin | dsp clocks from wave_trig to the signal  |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:cbuf_post_delay` | longout | cbuf_post_delay |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:cbuf_post_delay:RBV` | longin | cbuf_post_delay |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:chan_keep` | longout | chan_keep |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:chan_keep:RBV` | longin | chan_keep |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:cic_base_period` | longout | cic_base_period |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:cic_base_period:RBV` | longin | cic_base_period |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:cic_wave_shift` | longout | cic_wave_shift |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:cic_wave_shift:RBV` | longin | cic_wave_shift |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:circle_buf_flip` | longout | circle_buf_flip |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:circle_buf_flip:RBV` | longin | circle_buf_flip |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:dac_enable` | longout | b0 DAC, b1 pulse, b2 apply, b3 arm |  | `MimoZCU208`, `Mimo5GZCU208`, `Mimo5GLBL208`, `MimoLBL208`, `MimoZCU216` |
| `rf_control:dac_enable:RBV` | longin | b0 DAC, b1 pulse, b2 apply, b3 arm |  | `MimoZCU208`, `Mimo5GZCU208`, `Mimo5GLBL208`, `MimoLBL208`, `MimoZCU216` |
| `rf_control:dac_src` | longout | per DAC, 2 bits: the drive added to its  |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:dac_src:RBV` | longin | per DAC, 2 bits: the drive added to its  |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:drive_permit_in:RBV` | longin | drive_permit_in |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:drive_permit_out:RBV` | longin | drive_permit_out |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:drv0_enable_out:RBV` | longin | drv0_enable_out |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:drv0_pulse_mode` | longout | drv0_pulse_mode |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:drv0_pulse_mode:RBV` | longin | drv0_pulse_mode |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:drv1_enable_out:RBV` | longin | drv1_enable_out |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:drv1_pulse_mode` | longout | drv1_pulse_mode |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:drv1_pulse_mode:RBV` | longin | drv1_pulse_mode |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:dsp_reset` | longout | dsp_reset |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:dsp_reset:RBV` | longin | dsp_reset |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:dsp_slow_cbuf_count:RBV` | longin | dsp_slow_cbuf_count |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:dsp_slow_cbuf_stat1:RBV` | longin | dsp_slow_cbuf_stat1 |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:dsp_slow_cbuf_stat2:RBV` | longin | dsp_slow_cbuf_stat2 |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:dsp_slow_tag:RBV` | longin | dsp_slow_tag |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:dsp_slow_tag_old:RBV` | longin | dsp_slow_tag_old |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:dsp_tag` | longout | dsp_tag |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:dsp_tag:RBV` | longin | dsp_tag |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:evr_live_ts_hi:RBV` | longin | evr_live_ts_hi |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:evr_live_ts_lo:RBV` | longin | evr_live_ts_lo |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:ext_permit_bypass` | longout | ext_permit_bypass |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:ext_permit_bypass:RBV` | longin | ext_permit_bypass |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:fast_permit_out:RBV` | longin | fast_permit_out |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:ff_length` | longout | rows the feed-forward table plays after  |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:ff_length:RBV` | longin | rows the feed-forward table plays after  |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:hpa_permit_out:RBV` | longin | hpa_permit_out |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:inlk_permit_mask` | longout | inlk_permit_mask |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:inlk_permit_mask:RBV` | longin | inlk_permit_mask |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:inlk_reset_inlk` | longout | inlk_reset_inlk |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:inlk_reset_inlk:RBV` | longin | inlk_reset_inlk |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:inlk_wave_shift` | longout | inlk_wave_shift |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:inlk_wave_shift:RBV` | longin | inlk_wave_shift |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:int_trigger_period` | longout | int_trigger_period |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:int_trigger_period:RBV` | longin | int_trigger_period |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:llrf_circle_ready:RBV` | longin | llrf_circle_ready |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0:adc_chan` | mbbo | Loop 0 measured ADC |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0:adc_chan:RBV` | mbbi | Loop 0 measured ADC (readback) |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0:amp` | ao | Loop 0 amplitude setpoint | cnt | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0:amp:RBV` | ai | Loop 0 amplitude setpoint (readback) | cnt | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0:amp:at:RBV` | bi | Loop 0 where the setpoint applies |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0:amp:drive_cal` | ao | Loop 0 setpoint per DAC count, open |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0:amp:field_cal` | ao | Loop 0 setpoint per ADC count, closed |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0:amp:loop` | bo | Loop 0 open or close the amplitude loop |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0:amp:loop:RBV` | bi | Loop 0 amplitude loop (readback) |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0:amp:status:RBV` | stringin | Loop 0 amplitude setpoint status |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0:amp_err:RBV` | ai | Loop 0 amp error, ADC I/Q | cnt | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0:ff:amp:dac` | waveform | Loop 0 feed-forward amp, DAC I/Q | cnt | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0:ff:amp:dac:RBV` | waveform | Loop 0 feed-forward amp, DAC I/Q | cnt | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0:ff:phs` | waveform | Loop 0 feed-forward phase | deg | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0:ff:phs:RBV` | waveform | Loop 0 feed-forward phase | deg | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0:max_amp:dac` | ao | Loop 0 drive amp limit, DAC I/Q | cnt | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0:max_amp:dac:RBV` | ai | Loop 0 drive amp limit, DAC I/Q | cnt | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0:mod:amp:adc` | waveform | Loop 0 amp setpoint modulation, ADC I/Q | cnt | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0:mod:amp:adc:RBV` | waveform | Loop 0 amp setpoint modulation, ADC I/Q | cnt | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0:mod:phs` | waveform | Loop 0 phase setpoint modulation | deg | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0:mod:phs:RBV` | waveform | Loop 0 phase setpoint modulation | deg | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0:phs` | ao | Loop 0 phase setpoint | deg | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0:phs:RBV` | ai | Loop 0 phase setpoint | deg | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0:phs_err:RBV` | ai | Loop 0 phase error | deg | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0:pi_hold` | ao | Loop 0 PI reset after pulse start | ns | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0:pi_hold:RBV` | ai | Loop 0 PI reset after pulse start | ns | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0:pulse_len` | ao | Loop 0 drive pulse length | ns | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0:pulse_len:RBV` | ai | Loop 0 drive pulse length | ns | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0:pulse_start` | ao | Loop 0 drive pulse start after trigger | ns | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0:pulse_start:RBV` | ai | Loop 0 drive pulse start after trigger | ns | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0_Ki_amp` | longout | loop0_Ki_amp |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0_Ki_amp:RBV` | longin | loop0_Ki_amp |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0_Ki_phs` | longout | loop0_Ki_phs |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0_Ki_phs:RBV` | longin | loop0_Ki_phs |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0_Kp_amp` | longout | loop0_Kp_amp |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0_Kp_amp:RBV` | longin | loop0_Kp_amp |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0_Kp_phs` | longout | loop0_Kp_phs |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0_Kp_phs:RBV` | longin | loop0_Kp_phs |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0_adc_chan` | longout | loop0_adc_chan |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0_adc_chan:RBV` | longin | loop0_adc_chan |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0_amp_enable` | longout | loop0_amp_enable |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0_amp_enable:RBV` | longin | loop0_amp_enable |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0_amp_err:RBV` | longin | loop0_amp_err |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0_amp_mod_enable` | longout | loop0_amp_mod_enable |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0_amp_mod_enable:RBV` | longin | loop0_amp_mod_enable |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0_amp_reset` | longout | loop0_amp_reset |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0_amp_reset:RBV` | longin | loop0_amp_reset |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0_amp_setpoint` | longout | loop0_amp_setpoint |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0_amp_setpoint:RBV` | longin | loop0_amp_setpoint |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0_amp_setpoint_mod:RBV` | longin | loop0_amp_setpoint_mod |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0_amp_sin_enable` | longout | loop0_amp_sin_enable |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0_amp_sin_enable:RBV` | longin | loop0_amp_sin_enable |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0_max_amp_setpoint` | longout | amplitude drive limit (+-), open and clo |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0_max_amp_setpoint:RBV` | longin | amplitude drive limit (+-), open and clo |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0_mod_len` | longout | modulation table entries used |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0_mod_len:RBV` | longin | modulation table entries used |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0_phs_enable` | longout | loop0_phs_enable |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0_phs_enable:RBV` | longin | loop0_phs_enable |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0_phs_err:RBV` | longin | loop0_phs_err |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0_phs_mod_enable` | longout | loop0_phs_mod_enable |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0_phs_mod_enable:RBV` | longin | loop0_phs_mod_enable |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0_phs_reset` | longout | loop0_phs_reset |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0_phs_reset:RBV` | longin | loop0_phs_reset |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0_phs_setpoint` | longout | loop0_phs_setpoint |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0_phs_setpoint:RBV` | longin | loop0_phs_setpoint |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0_phs_setpoint_mod:RBV` | longin | loop0_phs_setpoint_mod |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0_phs_sin_enable` | longout | loop0_phs_sin_enable |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0_phs_sin_enable:RBV` | longin | loop0_phs_sin_enable |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0_pi_hold` | longout | dsp clocks the PI controllers stay in re |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0_pi_hold:RBV` | longin | dsp clocks the PI controllers stay in re |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0_pulse_high_len` | longout | loop0_pulse_high_len |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0_pulse_high_len:RBV` | longin | loop0_pulse_high_len |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0_pulse_res_shift` | longout | loop0_pulse_res_shift |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0_pulse_res_shift:RBV` | longin | loop0_pulse_res_shift |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0_pulse_start` | longout | loop0_pulse_start |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0_pulse_start:RBV` | longin | loop0_pulse_start |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0_sin_amplitude` | longout | loop0_sin_amplitude |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0_sin_amplitude:RBV` | longin | loop0_sin_amplitude |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0_sin_modulo` | longout | loop0_sin_modulo |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0_sin_modulo:RBV` | longin | loop0_sin_modulo |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0_sin_phase_step_h` | longout | loop0_sin_phase_step_h |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0_sin_phase_step_h:RBV` | longin | loop0_sin_phase_step_h |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0_sin_phase_step_l` | longout | loop0_sin_phase_step_l |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop0_sin_phase_step_l:RBV` | longin | loop0_sin_phase_step_l |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1:adc_chan` | mbbo | Loop 1 measured ADC |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1:adc_chan:RBV` | mbbi | Loop 1 measured ADC (readback) |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1:amp` | ao | Loop 1 amplitude setpoint | cnt | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1:amp:RBV` | ai | Loop 1 amplitude setpoint (readback) | cnt | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1:amp:at:RBV` | bi | Loop 1 where the setpoint applies |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1:amp:drive_cal` | ao | Loop 1 setpoint per DAC count, open |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1:amp:field_cal` | ao | Loop 1 setpoint per ADC count, closed |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1:amp:loop` | bo | Loop 1 open or close the amplitude loop |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1:amp:loop:RBV` | bi | Loop 1 amplitude loop (readback) |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1:amp:status:RBV` | stringin | Loop 1 amplitude setpoint status |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1:amp_err:RBV` | ai | Loop 1 amp error, ADC I/Q | cnt | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1:ff:amp:dac` | waveform | Loop 1 feed-forward amp, DAC I/Q | cnt | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1:ff:amp:dac:RBV` | waveform | Loop 1 feed-forward amp, DAC I/Q | cnt | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1:ff:phs` | waveform | Loop 1 feed-forward phase | deg | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1:ff:phs:RBV` | waveform | Loop 1 feed-forward phase | deg | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1:max_amp:dac` | ao | Loop 1 drive amp limit, DAC I/Q | cnt | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1:max_amp:dac:RBV` | ai | Loop 1 drive amp limit, DAC I/Q | cnt | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1:mod:amp:adc` | waveform | Loop 1 amp setpoint modulation, ADC I/Q | cnt | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1:mod:amp:adc:RBV` | waveform | Loop 1 amp setpoint modulation, ADC I/Q | cnt | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1:mod:phs` | waveform | Loop 1 phase setpoint modulation | deg | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1:mod:phs:RBV` | waveform | Loop 1 phase setpoint modulation | deg | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1:phs` | ao | Loop 1 phase setpoint | deg | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1:phs:RBV` | ai | Loop 1 phase setpoint | deg | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1:phs_err:RBV` | ai | Loop 1 phase error | deg | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1:pi_hold` | ao | Loop 1 PI reset after pulse start | ns | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1:pi_hold:RBV` | ai | Loop 1 PI reset after pulse start | ns | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1:pulse_len` | ao | Loop 1 drive pulse length | ns | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1:pulse_len:RBV` | ai | Loop 1 drive pulse length | ns | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1:pulse_start` | ao | Loop 1 drive pulse start after trigger | ns | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1:pulse_start:RBV` | ai | Loop 1 drive pulse start after trigger | ns | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1_Ki_amp` | longout | loop1_Ki_amp |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1_Ki_amp:RBV` | longin | loop1_Ki_amp |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1_Ki_phs` | longout | loop1_Ki_phs |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1_Ki_phs:RBV` | longin | loop1_Ki_phs |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1_Kp_amp` | longout | loop1_Kp_amp |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1_Kp_amp:RBV` | longin | loop1_Kp_amp |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1_Kp_phs` | longout | loop1_Kp_phs |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1_Kp_phs:RBV` | longin | loop1_Kp_phs |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1_adc_chan` | longout | loop1_adc_chan |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1_adc_chan:RBV` | longin | loop1_adc_chan |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1_amp_enable` | longout | loop1_amp_enable |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1_amp_enable:RBV` | longin | loop1_amp_enable |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1_amp_err:RBV` | longin | loop1_amp_err |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1_amp_mod_enable` | longout | loop1_amp_mod_enable |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1_amp_mod_enable:RBV` | longin | loop1_amp_mod_enable |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1_amp_reset` | longout | loop1_amp_reset |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1_amp_reset:RBV` | longin | loop1_amp_reset |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1_amp_setpoint` | longout | loop1_amp_setpoint |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1_amp_setpoint:RBV` | longin | loop1_amp_setpoint |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1_amp_setpoint_mod:RBV` | longin | loop1_amp_setpoint_mod |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1_amp_sin_enable` | longout | loop1_amp_sin_enable |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1_amp_sin_enable:RBV` | longin | loop1_amp_sin_enable |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1_max_amp_setpoint` | longout | amplitude drive limit (+-), open and clo |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1_max_amp_setpoint:RBV` | longin | amplitude drive limit (+-), open and clo |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1_mod_len` | longout | modulation table entries used |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1_mod_len:RBV` | longin | modulation table entries used |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1_phs_enable` | longout | loop1_phs_enable |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1_phs_enable:RBV` | longin | loop1_phs_enable |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1_phs_err:RBV` | longin | loop1_phs_err |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1_phs_mod_enable` | longout | loop1_phs_mod_enable |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1_phs_mod_enable:RBV` | longin | loop1_phs_mod_enable |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1_phs_reset` | longout | loop1_phs_reset |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1_phs_reset:RBV` | longin | loop1_phs_reset |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1_phs_setpoint` | longout | loop1_phs_setpoint |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1_phs_setpoint:RBV` | longin | loop1_phs_setpoint |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1_phs_setpoint_mod:RBV` | longin | loop1_phs_setpoint_mod |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1_phs_sin_enable` | longout | loop1_phs_sin_enable |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1_phs_sin_enable:RBV` | longin | loop1_phs_sin_enable |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1_pi_hold` | longout | dsp clocks the PI controllers stay in re |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1_pi_hold:RBV` | longin | dsp clocks the PI controllers stay in re |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1_pulse_high_len` | longout | loop1_pulse_high_len |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1_pulse_high_len:RBV` | longin | loop1_pulse_high_len |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1_pulse_res_shift` | longout | loop1_pulse_res_shift |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1_pulse_res_shift:RBV` | longin | loop1_pulse_res_shift |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1_pulse_start` | longout | loop1_pulse_start |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1_pulse_start:RBV` | longin | loop1_pulse_start |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1_sin_amplitude` | longout | loop1_sin_amplitude |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1_sin_amplitude:RBV` | longin | loop1_sin_amplitude |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1_sin_modulo` | longout | loop1_sin_modulo |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1_sin_modulo:RBV` | longin | loop1_sin_modulo |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1_sin_phase_step_h` | longout | loop1_sin_phase_step_h |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1_sin_phase_step_h:RBV` | longin | loop1_sin_phase_step_h |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1_sin_phase_step_l` | longout | loop1_sin_phase_step_l |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:loop1_sin_phase_step_l:RBV` | longin | loop1_sin_phase_step_l |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:phs_loop_enable` | longout | Phase loop enable |  | `MimoZCU208`, `Mimo5GZCU208`, `Mimo5GLBL208`, `MimoLBL208`, `MimoZCU216` |
| `rf_control:phs_loop_enable:RBV` | longin | Phase loop enable |  | `MimoZCU208`, `Mimo5GZCU208`, `Mimo5GLBL208`, `MimoLBL208`, `MimoZCU216` |
| `rf_control:phs_loop_err:RBV` | longin | Phase loop error |  | `MimoZCU208`, `Mimo5GZCU208`, `Mimo5GLBL208`, `MimoLBL208`, `MimoZCU216` |
| `rf_control:phs_loop_ki` | longout | Phase loop integral gain |  | `MimoZCU208`, `Mimo5GZCU208`, `Mimo5GLBL208`, `MimoLBL208`, `MimoZCU216` |
| `rf_control:phs_loop_ki:RBV` | longin | Phase loop integral gain |  | `MimoZCU208`, `Mimo5GZCU208`, `Mimo5GLBL208`, `MimoLBL208`, `MimoZCU216` |
| `rf_control:phs_loop_kp` | longout | Phase loop proportional gain |  | `MimoZCU208`, `Mimo5GZCU208`, `Mimo5GLBL208`, `MimoLBL208`, `MimoZCU216` |
| `rf_control:phs_loop_kp:RBV` | longin | Phase loop proportional gain |  | `MimoZCU208`, `Mimo5GZCU208`, `Mimo5GLBL208`, `MimoLBL208`, `MimoZCU216` |
| `rf_control:phs_loop_reset` | longout | Phase loop reset |  | `MimoZCU208`, `Mimo5GZCU208`, `Mimo5GLBL208`, `MimoLBL208`, `MimoZCU216` |
| `rf_control:phs_loop_reset:RBV` | longin | Phase loop reset |  | `MimoZCU208`, `Mimo5GZCU208`, `Mimo5GLBL208`, `MimoLBL208`, `MimoZCU216` |
| `rf_control:phs_loop_setpoint` | longout | Phase loop setpoint |  | `MimoZCU208`, `Mimo5GZCU208`, `Mimo5GLBL208`, `MimoLBL208`, `MimoZCU216` |
| `rf_control:phs_loop_setpoint:RBV` | longin | Phase loop setpoint |  | `MimoZCU208`, `Mimo5GZCU208`, `Mimo5GLBL208`, `MimoLBL208`, `MimoZCU216` |
| `rf_control:phs_measured:RBV` | longin | Phase monitor |  | `MimoZCU208`, `Mimo5GZCU208`, `Mimo5GLBL208`, `MimoLBL208`, `MimoZCU216` |
| `rf_control:prl_adc_chan` | longout | prl_adc_chan |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:prl_adc_chan:RBV` | longin | prl_adc_chan |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:pulse_length` | longout | Pulse length in clock cycles |  | `MimoZCU208`, `Mimo5GZCU208`, `Mimo5GLBL208`, `MimoLBL208`, `MimoZCU216` |
| `rf_control:pulse_length:RBV` | longin | Pulse length in clock cycles |  | `MimoZCU208`, `Mimo5GZCU208`, `Mimo5GLBL208`, `MimoLBL208`, `MimoZCU216` |
| `rf_control:rf_pwr_first_fault_status:RBV` | longin | rf_pwr_first_fault_status |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:rf_pwr_hi:RBV` | longin | rf_pwr_hi |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:rf_pwr_latch:RBV` | longin | rf_pwr_latch |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:rf_pwr_lo:RBV` | longin | rf_pwr_lo |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:rf_pwr_permit_sum:RBV` | longin | rf_pwr_permit_sum |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:rf_pwr_status:RBV` | longin | rf_pwr_status |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:rf_status:RBV` | longin | Status register (bit 0 RF permit) |  | `MimoZCU208`, `Mimo5GZCU208`, `Mimo5GLBL208`, `MimoLBL208`, `MimoZCU216` |
| `rf_control:rx_phase_offset` | longout | rx_phase_offset |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:rx_phase_offset:RBV` | longin | rx_phase_offset |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:sig_buf_count:RBV` | longin | sig_buf_count |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:sig_buf_flip` | longout | sig_buf_flip |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:sig_buf_flip:RBV` | longin | sig_buf_flip |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:sig_iq_buf_ready:RBV` | longin | sig_iq_buf_ready |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:slow_permit_in:RBV` | longin | slow_permit_in |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:slow_snap_cic` | longout | slow_snap_cic |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:slow_snap_cic:RBV` | longin | slow_snap_cic |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:soft_drive0_enable` | longout | soft_drive0_enable |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:soft_drive0_enable:RBV` | longin | soft_drive0_enable |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:soft_drive1_enable` | longout | soft_drive1_enable |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:soft_drive1_enable:RBV` | longin | soft_drive1_enable |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:soft_trigger` | longout | soft_trigger |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:soft_trigger:RBV` | longin | soft_trigger |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:sync_ctrl` | longout | bit 2: cw_apply, bit 3: capture_arm; a 0 |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:sync_ctrl:RBV` | longin | bit 2: cw_apply, bit 3: capture_arm; a 0 |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:system_bist_pass` | longout | system_bist_pass |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:system_bist_pass:RBV` | longin | system_bist_pass |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:trig_count:RBV` | longin | trig_count |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:trig_delay` | longout | Trigger delay in clock cycles |  | `MimoZCU208`, `Mimo5GZCU208`, `Mimo5GLBL208`, `MimoLBL208`, `MimoZCU216` |
| `rf_control:trig_delay:RBV` | longin | Trigger delay in clock cycles |  | `MimoZCU208`, `Mimo5GZCU208`, `Mimo5GLBL208`, `MimoLBL208`, `MimoZCU216` |
| `rf_control:trig_divide` | longout | Trigger divider: use every n-th trigger |  | `MimoZCU208`, `Mimo5GZCU208`, `Mimo5GLBL208`, `MimoLBL208`, `MimoZCU216` |
| `rf_control:trig_divide:RBV` | longin | Trigger divider: use every n-th trigger |  | `MimoZCU208`, `Mimo5GZCU208`, `Mimo5GLBL208`, `MimoLBL208`, `MimoZCU216` |
| `rf_control:trig_period` | longout | Internal trigger period, cycles; 0 = off |  | `MimoZCU208`, `Mimo5GZCU208`, `Mimo5GLBL208`, `MimoLBL208`, `MimoZCU216` |
| `rf_control:trig_period:RBV` | longin | Internal trigger period, cycles; 0 = off |  | `MimoZCU208`, `Mimo5GZCU208`, `Mimo5GLBL208`, `MimoLBL208`, `MimoZCU216` |
| `rf_control:trig_sel` | longout | Trigger: 0 internal, 1 EVR, 2 external |  | `MimoZCU208`, `Mimo5GZCU208`, `Mimo5GLBL208`, `MimoLBL208`, `MimoZCU216` |
| `rf_control:trig_sel:RBV` | longin | Trigger: 0 internal, 1 EVR, 2 external |  | `MimoZCU208`, `Mimo5GZCU208`, `Mimo5GLBL208`, `MimoLBL208`, `MimoZCU216` |
| `rf_control:trig_src` | mbbo | Trigger source |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:trig_src:RBV` | mbbi | Trigger source (readback) |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:trigger_delay` | longout | trigger_delay |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:trigger_delay:RBV` | longin | trigger_delay |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:tx_phase_offset` | longout | tx_phase_offset |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:tx_phase_offset:RBV` | longin | tx_phase_offset |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:wave_samp_per` | longout | wave_samp_per |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:wave_samp_per:RBV` | longin | wave_samp_per |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:wave_trig_sel` | longout | wave_trig_sel |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |
| `rf_control:wave_trig_sel:RBV` | longin | wave_trig_sel |  | `AlsLlrfZCU208`, `AlsLlrfLBL208` |

### RFDC mixers

| PV | Type | Description | Units | IOCs |
|---|---|---|---|---|
| `rfdc_mixer:ADC{n}:nco_freq_mhz` | ao | ADC{n} NCO frequency | MHz | all |
| `rfdc_mixer:ADC{n}:nco_freq_mhz:RBV` | ai | ADC{n} NCO frequency | MHz | all |
| `rfdc_mixer:ADC{n}:nco_nyquist` | ao | ADC{n} Nyquist zone |  | all |
| `rfdc_mixer:ADC{n}:nco_nyquist:RBV` | ai | ADC{n} Nyquist zone |  | all |
| `rfdc_mixer:ADC{n}:nco_phase` | ao | ADC{n} NCO phase | deg | all |
| `rfdc_mixer:ADC{n}:nco_phase:RBV` | ai | ADC{n} NCO phase | deg | all |
| `rfdc_mixer:ADC{n}:rf_freq_mhz` | ao | ADC{n} RF frequency (sets NCO, zone) | MHz | all |
| `rfdc_mixer:ADC{n}:rf_freq_mhz:RBV` | ai | ADC{n} RF frequency | MHz | all |
| `rfdc_mixer:DAC{n}:nco_freq_mhz` | ao | DAC{n} NCO frequency | MHz | all |
| `rfdc_mixer:DAC{n}:nco_freq_mhz:RBV` | ai | DAC{n} NCO frequency | MHz | all |
| `rfdc_mixer:DAC{n}:nco_nyquist` | ao | DAC{n} Nyquist zone |  | all |
| `rfdc_mixer:DAC{n}:nco_nyquist:RBV` | ai | DAC{n} Nyquist zone |  | all |
| `rfdc_mixer:DAC{n}:nco_phase` | ao | DAC{n} NCO phase | deg | all |
| `rfdc_mixer:DAC{n}:nco_phase:RBV` | ai | DAC{n} NCO phase | deg | all |
| `rfdc_mixer:DAC{n}:rf_freq_mhz` | ao | DAC{n} RF frequency (sets NCO, zone) | MHz | all |
| `rfdc_mixer:DAC{n}:rf_freq_mhz:RBV` | ai | DAC{n} RF frequency | MHz | all |
| `rfdc_mixer:adc_mixer_nco_freq_mhz` | ao | All ADCs NCO frequency | MHz | all |
| `rfdc_mixer:adc_mixer_nco_freq_mhz:RBV` | ai | All ADCs NCO frequency | MHz | all |
| `rfdc_mixer:adc_mixer_nco_nyquist` | ao | All ADCs Nyquist zone |  | all |
| `rfdc_mixer:adc_mixer_nco_nyquist:RBV` | ai | All ADCs Nyquist zone |  | all |
| `rfdc_mixer:adc_mixer_nco_phase` | ao | All ADCs NCO phase | deg | all |
| `rfdc_mixer:adc_mixer_nco_phase:RBV` | ai | All ADCs NCO phase | deg | all |
| `rfdc_mixer:adc_rf_freq_mhz` | ao | All ADCs RF frequency (sets NCO, zone) | MHz | all |
| `rfdc_mixer:adc_rf_freq_mhz:RBV` | ai | All ADCs RF frequency | MHz | all |
| `rfdc_mixer:dac_mixer_nco_freq_mhz` | ao | All DACs NCO frequency | MHz | all |
| `rfdc_mixer:dac_mixer_nco_freq_mhz:RBV` | ai | All DACs NCO frequency | MHz | all |
| `rfdc_mixer:dac_mixer_nco_nyquist` | ao | All DACs Nyquist zone |  | all |
| `rfdc_mixer:dac_mixer_nco_nyquist:RBV` | ai | All DACs Nyquist zone |  | all |
| `rfdc_mixer:dac_mixer_nco_phase` | ao | All DACs NCO phase | deg | all |
| `rfdc_mixer:dac_mixer_nco_phase:RBV` | ai | All DACs NCO phase | deg | all |
| `rfdc_mixer:dac_rf_freq_mhz` | ao | All DACs RF frequency (sets NCO, zone) | MHz | all |
| `rfdc_mixer:dac_rf_freq_mhz:RBV` | ai | All DACs RF frequency | MHz | all |

### RF-ADC calibration

| PV | Type | Description | Units | IOCs |
|---|---|---|---|---|
| `adc_cal:ADC{n}:freeze` | bo | Freeze GCB/TSCB calibration, ADC{n} |  | all |
| `adc_cal:ADC{n}:frozen:RBV` | bi | ADC{n} calibration freeze status |  | all |
| `adc_cal:file` | waveform | Calibration file on the board |  | all |
| `adc_cal:freeze` | bo | Freeze GCB/TSCB calibration, all ADCs |  | all |
| `adc_cal:release_override` | bo | Return calibration to the engine |  | all |
| `adc_cal:restore` | bo | Restore GCB/TSCB from file and freeze |  | all |
| `adc_cal:save` | bo | Save calibration coefficients to file |  | all |
| `adc_cal:status` | waveform | Result of the last calibration action |  | all |

### Telemetry (LBL208)

| PV | Type | Description | Units | IOCs |
|---|---|---|---|---|
| `pmbus:chassis_fan_speed_{i}` | ao | Chassis fan {i} speed setpoint | RPM | `AlsLlrfLBL208` |
| `pmbus:chassis_fan_speed_{i}:RBV` | ai | Chassis fan {i} speed | RPM | `AlsLlrfLBL208` |
| `pmbus:psu_duty_cycle` | ai | Power supply fan duty cycle | % | `AlsLlrfLBL208` |
| `pmbus:psu_fan_speed_1` | ai | Power supply fan 1 speed | rpm | `AlsLlrfLBL208` |
| `pmbus:psu_fan_speed_2` | ai | Power supply fan 2 speed | rpm | `AlsLlrfLBL208` |
| `pmbus:psu_fan_speed_3` | ai | Power supply fan 3 speed | rpm | `AlsLlrfLBL208` |
| `pmbus:psu_fan_speed_4` | ai | Power supply fan 4 speed | rpm | `AlsLlrfLBL208` |
| `pmbus:psu_frequency` | ai | Power supply AC input frequency | Hz | `AlsLlrfLBL208` |
| `pmbus:psu_iin` | ai | Power supply AC input current | A | `AlsLlrfLBL208` |
| `pmbus:psu_iout` | ai | Power supply output current | A | `AlsLlrfLBL208` |
| `pmbus:psu_pin` | ai | Power supply input power | W | `AlsLlrfLBL208` |
| `pmbus:psu_pout` | ai | Power supply output power | W | `AlsLlrfLBL208` |
| `pmbus:psu_status` | mbbi | Power supply status word |  | `AlsLlrfLBL208` |
| `pmbus:psu_temperature_1` | ai | Power supply temperature 1 | °C | `AlsLlrfLBL208` |
| `pmbus:psu_temperature_2` | ai | Power supply temperature 2 | °C | `AlsLlrfLBL208` |
| `pmbus:psu_temperature_3` | ai | Power supply temperature 3 | °C | `AlsLlrfLBL208` |
| `pmbus:psu_vcap` | ai | Power supply bulk capacitor voltage | V | `AlsLlrfLBL208` |
| `pmbus:psu_vin` | ai | Power supply AC input voltage | V | `AlsLlrfLBL208` |
| `pmbus:psu_vout` | ai | Power supply output voltage | V | `AlsLlrfLBL208` |

### Analog front end (LBL208)

| PV | Type | Description | Units | IOCs |
|---|---|---|---|---|
| `ffe:ADC{n}:att{a}` | ao | ADC{n} attenuator {a} | dB | `AlsLlrfLBL208`, `Mimo5GLBL208` |
| `ffe:ADC{n}:att{a}:RBV` | ai | ADC{n} attenuator {a}, last written | dB | `AlsLlrfLBL208`, `Mimo5GLBL208` |
| `ffe:DAC{n}:att{a}` | ao | DAC{n} attenuator {a} | dB | `AlsLlrfLBL208`, `Mimo5GLBL208` |
| `ffe:DAC{n}:att{a}:RBV` | ai | DAC{n} attenuator {a}, last written | dB | `AlsLlrfLBL208`, `Mimo5GLBL208` |
| `ffe:Slice_{c}:present:RBV` | bi | Slice_{c} answers on its SPI bus |  | `AlsLlrfLBL208`, `Mimo5GLBL208` |
| `ffe:Slice_{c}:sensor{k}:current` | ai | Slice_{c} sensor {k} current | mA | `AlsLlrfLBL208`, `Mimo5GLBL208` |
| `ffe:Slice_{c}:sensor{k}:temperature` | ai | Slice_{c} sensor {k} temperature | degC | `AlsLlrfLBL208`, `Mimo5GLBL208` |
| `ffe:Slice_{c}:sensor{k}:voltage` | ai | Slice_{c} sensor {k} voltage | V | `AlsLlrfLBL208`, `Mimo5GLBL208` |
| `ffe:power` | bo | Front-end power, on: all atten. at max |  | `AlsLlrfLBL208`, `Mimo5GLBL208` |
| `ffe:power:RBV` | bi | Front-end power switch state |  | `AlsLlrfLBL208`, `Mimo5GLBL208` |
| `ffe:rx_att` | ao | All RX attenuators of present slices | dB | `AlsLlrfLBL208`, `Mimo5GLBL208` |
| `ffe:status` | waveform | Result of the last front-end action |  | `AlsLlrfLBL208`, `Mimo5GLBL208` |

<!-- END GENERATED PV TABLES -->
