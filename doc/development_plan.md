# Development plan

Planned work beyond the current merge requests, in suggested order. Each item lists the current state, the goal, the
first steps and open questions. Update this file as items progress; repository conventions are in
[developer_guide.md](developer_guide.md).

| # | Item | Depends on | Size |
|---|---|---|---|
| 1 | Upgrade cocotb to 2.1 | – | small |
| 2 | 5 GSPS with a waveform generator per DAC channel — done (optional: DDR4-backed records) | – | large |
| 3 | `llrf_mts_5g`: the LLRF core with per-DAC `wave_gen` and per-ADC `wave_cap`, decimation 10, then 20 | 2, 16 (core pilot) | large |
| 4 | Upgrade to PYNQ 4.0 (Vivado 2025.2) | – | large |
| 5 | Partial reconfiguration of the LLRF logic | 3, 4 | large |
| 6 | Complete EPICS PV reference (`PVs.md`) — done | – | small |
| 7 | CW mode for `mimo_mts_5g` (per-DAC constant I/Q) — done | 2 (per-DAC AWG) | medium |
| 8 | `mimo_mts_5g` for the LBL208 — done | 2 | medium |
| 9 | Rerun the ADC calibration tests on ZCU208 and LBL208, update the findings | 8 (5 GSPS part) | medium |
| 10 | `mimo_mts_iq` at 5 GSPS with `wave_gen` / `wave_cap` | 2 | medium |
| 11 | IOC capture reads without tearing (one-shot captures) — done | – | small |
| 12 | `mimo_mts_max`: DAC at 7 GSPS (MTS maximum) with per-DAC `wave_gen` | 2 | medium |
| 13 | NCO phase repeatability per DAC and ADC (MIMO phase coherence) | – | medium |
| 14 | `mimo_mts_5g`: common capture arm, `dac_enable` gating of the DAC outputs — done | 2 | small |
| 15 | LBL208 analog front end in the IOC and Phoebus (attenuators, power, sensors) — steps 1–2 done | – | small |
| 16 | ALS LLRF at 5 GSPS: `als_llrf_mts` at Fs = 10·f_ref, decimation 10 | 9 (5 GSPS part) | medium |

Next in line: the ADC calibration reruns (9) on both boards, now including 5 GSPS, after finding the cause of the LBL208
`test_ioc_dac.py` failures (item 8, open); the front-end map of the other channels (15, step 3) follows the loopback
cable. Item 3: `llrf_mts_5g` stage 1 runs on the ZCU208 and the LBL208 and closes the loops (CW on the ZCU208, pulsed on
both); the `ALS_LLRF_*` configs use it; next the PI hold test on the LBL208 and the loop margins, then decimation 20. The 5 GSPS spur measurements of
item 9 decide how the ALS LLRF application moves to 5 GSPS (16, the route the calibration findings recommend). Items 4
and 5 both change the Vivado flow; doing the tool upgrade first avoids building the DFX flow twice. Items 2, 3, 5 and
16 add PVs: regenerate `PVs.md` with them.

## 1. Upgrade cocotb to 2.1

**State (2026-12-23).** `pyproject.toml` pins `cocotb==2.1.0`. All testbenches in `designs/ip/tb/` and
`designs/ip/axil_llrf_core` pass locally with Verilator 5.052; the testbenches needed no change. cocotb 2.1 reports a
test that fails to initialize as `<error>`, which `check_results.py` now checks too.

**Remaining.** The deprecation warnings left all come from `cocotbext-axi` 0.1.28, the latest release (`task.kill()`,
`setimmediatevalue()`, `.data`); update it when a release fixes them.

## 2. 5 GSPS with a waveform generator per DAC channel

**Goal.** This repository serves MIMO applications, so each DAC channel gets its own arbitrary waveform generator
(`wave_gen`), loaded independently and started by a common trigger, in `ZCU208/mimo_mts_5g` at 5 GSPS with ADC
capture and MTS working. The ADC capture path uses the same banked, address-mapped memory as the generator.

**State.**

- `wave_gen` core redesigned on branch `fix/axi-wave-gen` (design notes in [wave_gen.md](wave_gen.md)):
  address-mapped writes replace the gearbox, so writes of any size and order work, never stall and need no flush
  (the flush register is removed), and playback handles back-pressure. The CPU stall of `axi_wave_gen` had three
  causes, all reproduced in the testbench and fixed: reads were never answered, writes blocked while playback was
  stalled, and narrow CPU writes were stored as full beats. The `WaveGen` driver's memory view was 72 bytes off
  (fixed).
- `ZCU208/base` with `axil_wave_gen` (256-bit output, 100 MHz) meets timing and passes all 6 on-board checks of
  `mimo_mts/tests/test_wave_gen.py` (8 Nov 2026): bulk and shuffled 16/32-bit writes captured bit-exactly, no stall
  while rewriting during playback, CPU write rate 153.5 MB/s (results in [wave_gen.md](wave_gen.md)).
- `ZCU208/mimo_mts_5g` has **one** `axil_wave_gen` (320 bits at 250 MHz) → clock converter → width converter
  (160 bits at 500 MHz) → `axis_broadcaster_0` with 9 outputs: the 8 DACs and `hier_dac_cap`. All DACs play the
  same waveform.
- ADC side of `mimo_mts_5g`: 16 receivers (`receiver/mXY`), each RFDC stream 160 bits at 500 MHz → `axis_dwidth_converter`
  20 → 32 bytes at 500 MHz → clock converter → `adc_capture` and `axi_bram_ctrl` at 256 bits, 250 MHz. Two problems:
  the 20 → 32-byte converter is not an integer ratio and is the path that fails timing (below); and 256 bits ×
  250 MHz = 64 Gb/s is less than 160 bits × 500 MHz = 80 Gb/s, while the RFDC ignores `tready`, so long captures
  probably lose samples once the clock-converter FIFO is full (to verify: phase continuity of a captured tone).
- Resources: `mimo_mts_5g` uses 73 of 80 URAM (17 capture buffers of 4096 rows × 256 bits = 4 URAM, 5 for
  `wave_gen`) and 2 % of the block RAM. See the resource budget below.

`axil_wave_gen` uses its default 64-bit AXI4-Lite data width (`C_S_AXI_DATA_WIDTH` is not overridden). In `base` it
runs on the 100 MHz `pl_clk0` with a 256-bit output; in `mimo_mts_5g` the whole module, including its AXI-Lite slave,
runs on the 250 MHz stream clock with the 320-bit output.

5 GSPS also matters for ALS LLRF: at Fs = 10·f_ref = 4996.4 MSPS the RF-ADC interleaving products move 125 and
250 MHz away from the carrier instead of folding onto it at Fs = 8·f_ref, so the 0.1° phase requirement no longer
depends on the interleaving calibration (`doc/adc_calibration_findings.md`, "Alternative: sample at Fs = 10·f_ref").
A quick check on `mimo_mts_5g`: a tone at 3·Fs/5 should show those spurs and none on the tone.

**Resource budget (decided).** Every buffer becomes a banked 320-bit memory (5 banks × 64 bits): the 8 DAC
generators and the 16 ADC capture streams (8 ADCs, I and Q kept, R2C at decimation 1). `hier_dac_cap` is dropped:
each generator's memory can be read back. A URAM288 is 4096 × 72 bits, so a 64-bit bank costs one URAM at any depth
up to 4096 rows (5 URAM per memory); a BRAM36 bank costs 4 (2048 rows, as 2K × 18) or 8 (4096 rows). ZU48DR: 80 URAM,
1080 BRAM36.

| Layout (24 memories) | URAM | BRAM36 | |
|---|---|---|---|
| 4096 rows, all URAM | 120 | – | does not fit |
| 4096 rows, all BRAM | – | 960 (89 %) | not practical |
| 4096 rows, 15 in URAM + 9 in BRAM | 75 (94 %) | 360 (33 %) | URAM nearly full |
| **2048 rows: DAC generators in URAM, ADC captures in BRAM** | **40 (50 %)** | **320 (30 %)** | **chosen** |

2048 rows × 20 samples = 40,960 samples = **8.2 µs at 5 GSPS** per channel, for playback and for capture.
(Halving the depth saves no URAM; it halves the BRAM.)

Note on the timing failure: the only local `mimo_mts_5g` build (1 Aug, before the last design change on 4 Aug) fails
in the ADC receiver, not the waveform generator: `receiver/m32/axis_dwidth_converter_0` at 500 MHz, a high-fanout
clock enable with 89 % routing delay (WNS -0.057 ns, 54 endpoints).

**Steps.**

1. ~~**Hardware test in `ZCU208/base`**~~: done, 6/6 passed (8 Nov 2026).
2. **ADC capture with the banked memory** (the 5 → 4 direction of the same mapping). *RTL done* on branch
   `feature/banked-capture`: `banked_mem.v`, `axi4_mem_port.v`, `wave_cap.v`, `axi_wave_cap.v`, testbench 6/6,
   20 BRAM36 and WNS +1.42 ns at 250 MHz out of context. Remaining: the block design (below and step 3).
   Original plan:
   - Factor the memory out of `wave_gen.v` into `banked_mem.v`: the 5 × 64-bit banks, port A (AXI byte port:
     address-mapped writes with `WSTRB`, reads) and port B (one full row per cycle). `wave_gen` = `banked_mem` +
     playback control (port B read); the new capture core = `banked_mem` + capture control (port B write).
   - Capture core (e.g. `wave_cap.v`, AXI4 wrapper `axi_wave_cap.v`): replaces `adc_capture` + `blk_mem_gen` +
     `axi_bram_ctrl` in each `receiver/mXY`, with the same `trigger`, `n_rows` and `write_done` ports so the block
     design wiring stays. `RAM_STYLE = "block"`, BANK_DEPTH 2048.
   - In front of it: a 2:1 width converter at 500 MHz (20 → 40 bytes, an integer ratio) and the clock converter to
     250 MHz, replacing the 20 → 32-byte converter. 320 bits × 250 MHz carries the full 80 Gb/s.
   - AXI read side: the bus sees each capture as a flat int16 array in sample order (row r holds samples 20r to
     20r + 19), so `capture_adc_iq_buf()` keeps working with the new buffer length. Pipeline the read bursts in the
     AXI4 slave (today one beat per ~9 cycles) if DMA readout is wanted.
   - Testbench: stream rows in at full rate, trigger, read back over AXI with mixed sizes, compare.
3. **Rebuild `mimo_mts_5g`** with the new capture path and check timing with `designs/scripts/vivado_reports.py`.
   *Done 8 Nov 2026:* timing met (WNS +0.080 ns at 500 MHz; URAM 5, BRAM36 361.5, LUTs 59k) and verified on
   hardware: bit-exact DAC copy, gap-free 8.2 µs captures, capture IRQ, one-shot captures (details in
   [wave_gen.md](wave_gen.md)).
   Hardware test: MTS, captures of a tone without gaps, the generator played through the broadcaster, CPU
   responsive with the DAC stream stopped.
4. ~~**Per-DAC AWG**~~: *done 8 Nov 2026* (branch `feature/per-dac-cw`). Eight `axil_wave_gen` (`transmitter/dac0`
   … `dac7`, 4096 rows each, URAM 40 of 80) on interconnect M00–M07, a common trigger and a common CW apply from
   `axil_rf_control`; the broadcaster and `hier_dac_cap` are removed. Timing met (WNS +0.103 ns at 500 MHz, +0.197 ns
   at 250 MHz; BRAM36 333, LUTs 63k). `test_mimo5g.py --nco` 45/45 on hardware: DAC n's own tone on ADC n for all
   8 channels, CW phase steps within 0.06°, CW amplitude ratio 0.500, loop mode continuous across the wraps, ADC
   captures continuous within 0.4°. Driver, overlay and IOC: `ol.wave_gens`, `ol.write_dac_iq_buf_ch()`,
   `DAC{n}:IWF` / `DAC{n}:QWF` (see [wave_gen.md](wave_gen.md)). Original plan: one `wave_gen` per DAC (8 instances,
   URAM, BANK_DEPTH 2048), replacing the broadcaster
   and `hier_dac_cap`; a shared trigger and start-time alignment across channels; one
   control interface (per-channel `wave_length`, a common trigger/arm register) rather than eight AXI-Lite slaves if
   the interconnect gets large. Driver and IOC: `ol.wave_gens[ch]`, and per-channel waveform PVs `DAC{n}:IWF` /
   `DAC{n}:QWF` next to today's shared `DAC:IWF` / `DAC:QWF`. Design the control interface so the CW registers of
   item 7 fit in it.
5. ~~**Choose the bus flavour**~~: *chose `axil_wave_gen`* (eight AXI-Lite slaves fit the interconnect and timing).
   Options were `axil_wave_gen` (registers included, CPU writes) or `axi_wave_gen` (256-bit memory
   like `axi_bram_ctrl`, DMA bursts, read-back; needs a driver and separate control). Loading eight channels does not
   need DMA: 8 × 80 KB take about 4 ms at the measured 153.5 MB/s.
6. Optional: DDR4-backed playback or capture for longer records (as in `ZCU216/mimo_mts_ddr4`).

**Done when** `mimo_mts_5g` meets timing and plays an independent waveform on each of the 8 DACs at 5 GSPS, captures
all ADC channels without lost samples, with MTS working, and an IOC (or notebook) loads the waveforms without stalling
the CPU.

## 3. `llrf_mts_5g`: the LLRF core with per-DAC `wave_gen` and per-ADC `wave_cap`

**State (2026-12-23).** Stage 1 for the ZCU208 is merged (MR !62): `llrf_mts_5g` built with timing met, and checked on
the hardware by `test_ioc_llrf5g.py` (through the IOC) and `test_llrf5g.py` (38/38 on the fully looped back board:
drive routing, 30 µs waveforms, common arm and trigger). True CW drive (MR !65, CI build). Closed loop on the ZCU208
loopback, core 0.1.0 RTL: CW (MR !66: 600 ADC counts and 80°, both loops) and pulsed (#19: 28 µs pulses, both loops
settle within each pulse, integrator cleared per pulse as in the core's `test_pulse_closed_loop`), at 3000 MHz and
at the 500 MHz buncher frequency; loop ADC chosen by register (`loopN:adc_chan`, MR !68). A ~450 kHz amplitude ripple
at 3 GHz only, also in open loop and with the `wave_gen` tone, is most likely the DAC image aliasing through the
unfiltered loopback (#19); it is not seen on the LBL208, whose front end has a 3 GHz filter. The LBL208 overlay is built
with timing met and tested on DAC6 -> ADC7 (`test_llrf5g.py`, `test_ioc_llrf5g.py`, 10/10 each). The feed-forward and
setpoint modulation tables, now with PVs (`loopN:ff:*`, `loopN:mod:*`), work in open and closed loop on both boards
(#19, `test_ioc_ff.py`): with the setpoint held at 0 over the loop delay (`loopN_mod_len` 114), the amplitude is within
0.5% of the target from 48 ns after the edge or earlier. Core 0.2.0 adds the PI hold (`loopN:pi_hold`), which replaces
the modulation tables for this and does not depend on the setpoint. The overlays are built with core 0.2.1, timing met
on both boards. On the ZCU208 (both loops, 28 Dec 2026, `test_ioc_pi_hold.py`) a hold of 456 ns takes the overshoot from
31% to within 1% of the setpoint and the phase spread from pulse to pulse, 0.4 to 0.8 µs after the edge, from about 1.5°
to 0.15° rms. Without the hold the overshoot grows with the loop gain: with core 0.2.0 on 27 Dec it was 23%, at a
loopback gain 1.37 times lower. That difference is not from the build: the level and phase of the unfiltered 3 GHz
loopback depend on the overlay load (item 13). The fault phase snapshot that 0.2.1 adds (`fault_phs`) has no PVs and is
not tested here. Remaining: the PI hold on the LBL208, the loop margins (uspas_llrf step 19g), and decimation 20.

**Amplitude setpoint.** Each loop has one setpoint, `loopN:amp`, for open and closed loop, and `loopN:amp:loop` switches
between them with the setpoint kept (`test_ioc_amp_loop.py`, 12/12 on the ZCU208, 29 Dec 2026: the field stays within
0.02%). Two factors per loop give its unit, `drive_cal` per DAC count and `field_cal` per ADC count; those of an
installation, and the operator PVs in physical units, are in a record file on the board, not in this repository
(`doc/llrf_site_example.db`). The switch releases the PI reset at the end, so the drive restarts from the feed-forward;
a smooth close needs a PI preload in the core. Open: path gain, path phase and the expected drive as PVs, which need a
readback of the real drive in the core.

**Before.** `als_llrf_mts` (ZCU208, LBL208) has the LLRF block. `axil_llrf`: RF control plus `llrf_dsp` (amplitude
and phase loops, interpolator, averager). Its transmitter broadcasts one `dac_streamer` to all 8 DACs. The
`mimo_mts*` overlays have per-DAC generators and banked captures, and no feedback DSP. The `uspas_llrf` core
(`llrf_core_ip`) was piloted in `als_llrf_core_mts`, at 5 GS/s with decimation and interpolation 10 (item 16): timing
met on both boards with uspas_llrf D46.

**Goal.** `llrf_mts_5g`, a new overlay named after `mimo_mts_5g`: the LLRF core at 5 GS/s with the per-DAC `wave_gen`
and per-ADC `wave_cap` of `mimo_mts_5g`, and the EVR, UI board and front end (LBL208) of `als_llrf_mts`. Decisions
(2026-12-18):

- **Staged.** Stage 1 keeps the converter setup that is validated: the RFDC at 5 GS/s with decimation and
  interpolation 10 (500 MS/s I/Q, NCO mixing in the RFDC) and the 500 MHz fabric clock of the pilot and of
  `mimo_mts_5g`, with the MTS and clocking of those overlays unchanged (no new TCS file). Decimation 20, one
  sample per 250 MHz clock, is a later stage (see below): it needs the RFDC stream clock at 250 MHz, which no
  production overlay has validated (SYSREF capture in the stream clock domain, MTS at the new factor).
- `wave_gen` and `wave_cap` stay, as in `mimo_mts_5g`, for the long full-rate records the core cannot hold: the
  ALS pulses are up to 30 µs, but the core's signal buffers are 2K deep (4 µs at 500 MS/s; `MAP_SIG_BUF_AW` 11, no
  generator option, and the register map has no room for deeper windows of 20 buffers). The core is used as
  generated, unchanged; its own buffers (`adcN_i/q_buf`, `drvN_i/q_buf`, `circle_data`) remain for short records and
  the long CIC-decimated ones.
- Stage 1 data path, per stream as in the pilot (RFDC at 500 MHz, one sample per clock, then a width and clock
  converter to 250 MHz with two samples per beat). `wave_cap` takes the ADC streams at 250 MHz packed 4 samples to a
  64-bit row (depth 4096: 16K samples, 33 µs, one URAM each); `wave_gen` plays 64-bit rows (2 I/Q pairs per
  250 MHz clock, 8K rows: 16K pairs, 2 URAM each). The 16 + 8 memories take about 32 of the 80 URAM (the pilot's
  `adc_capture`/`dac_streamer` take 72). The core takes the same 250 MHz streams as in the pilot (`--samp-in 2
  --samp-out 4`, its averager and interpolator).
- The channels each loop uses are chosen at run time by index registers. On the ADC side the core already has them
  (`loop0_adc_chan`, `loop1_adc_chan`, `prl_adc_chan` select among its `--n-in` inputs), so the core is generated
  with all 8 ADC streams as inputs. The ALS LLRF needs at most 2 DACs, one per core drive: each drive goes to a
  DAC chosen by register (`dac_src`, `dac_drive_sel` per DAC); the other DACs carry only their `wave_gen`.

**Steps.**
- Done on `llrf-mts-5g`: `dac_drive_sel` (a DAC's waveform plus drive 0 or 1, saturating) and the wrapper's
  `dac_src` register and drive 1 stream, with cocotb tests, the register JSON, driver helpers.
- `dac_drive_sel`: the drive must not depend on the `wave_gen`'s state. The output was valid only on waveform beats,
  so in single mode a CW drive reached the DAC only during each 32.8 µs playback (workaround: the DAC's `wave_gen` in
  CW mode with amplitude 0). Now valid while the waveform or the selected drive is, an invalid stream counting as
  zero (cocotb test added). Rebuilt in CI (`llrf_mts_5g` for the ZCU208, with `uspas-llrf-core==0.1.0` from PyPI) and
  checked on the ZCU208 on 22 Dec 2026: `test_llrf5g.py` 38/38 (common-edge check with a drive selected),
  `test_ioc_llrf5g.py` 10/10, a true CW drive with the `wave_gen` in single mode, and the amplitude and phase loops
  closed at 600 ADC counts and 80° without the workaround.
- `wave_gen`/`wave_cap` at the stage-1 row widths (64-bit rows, depths above): the existing testbenches assume 256-
  and 320-bit rows; adapt and check them in simulation.
- Generate the core with `--n-in 8` (`--samp-in 2 --samp-out 4`); check its resources with 8 inputs. Core: the
  `uspas_llrf_core` repository (gitlab.lbl.gov/uspas-llrf/uspas_llrf_core) at dc4ae2f, the D46 core with
  `LB_RD_PIPE` generalized; core issues go to that project. core-v0.1.0 is released on PyPI (2026-12-20): build with
  `uspas-llrf-core==0.1.0` and check that the generated core is the one of dc4ae2f.
- Block design `designs/{ZCU208,LBL208}/llrf_mts_5g` from `mimo_mts_5g` (RFDC, MTS, per-DAC and per-ADC chains,
  front end) with the RFDC at decimation and interpolation 10 as in `als_llrf_core_mts`, the core, `dac_drive_sel`
  per DAC, and the EVR (GTY), UI board and `pulse_gen` of `als_llrf_core_mts` with their timing constraints.
- Clocking: `LMX2594_5G.tcs`; MTS target latencies as measured for the pilot (ADC 130, DAC 420 on the LBL208), then
  per board.
- Software: `ol_configs` (`LLRF_5G_{ZCU208,LBL208}`), the `LlrfCore` driver with the routing registers and the
  short waveforms from the core's buffers and long ones from `wave_cap`, IOC classes and PVs (regenerate
  `PVs.md`), Phoebus pages.
- CW mode as well as pulsed. Keep the ADC interleaving calibration frozen in both (MR !37).
- Hardware (drive 0 to DAC6, seen on ADC7 through the loopback, then to another DAC), then the closed loop.
- `als_llrf_core_mts`, the pilot of item 16, is retired: its designs, configurations and IOC classes are removed
  (`llrf_mts_5g` covers both boards).
- `ALS_LLRF_ZCU208` and `ALS_LLRF_LBL208` use `llrf_mts_5g.bit`, and `llrf-{zcu208,lbl208}-ioc` run the core IOCs
  (`LlrfCoreIoc`). `als_llrf_mts` (4 GS/s) is removed with the DSP that the core replaces: `axil_llrf`, `llrf_dsp`,
  `dsp_core`, `pi_scalar`, `averager`, `interpolator`, `axis_adder` and their testbenches. The notebooks that load it
  (`doc/{zcu208,lbl208}/als_llrf_mts*.ipynb`, `adc_calibration.ipynb`, `adc_reload_variability.ipynb`) are records of
  the 4 GS/s tests: they need a release or commit that still has it.
- Open: the LBL208 front-panel menu (`drivers/fp_gui.py`) has the PV names of `axil_llrf`; port its RF control and
  trigger pages to the core's, then set `front_panel_gui` again.
- Later stage, decimation 20: RFDC fabric clock 250 MHz from `MTSclkwiz`'s existing 250 MHz output (the LMK's
  500 MHz PL clock is unchanged), one sample per clock, the core's averager and interpolator pass-through,
  `wave_gen`/`wave_cap` on the stream without clock converters. First a clocking and MTS test on its own (no core).

The closed-loop tests that the pilot (item 16) left out move here: the PI clear per pulse, the feed-forward tables
and the closed loop itself (the pilot's core input is ADC0, which has no RF on the LBL208 loopback).

**Done when** `llrf_mts_5g` closes the amplitude and phase loops in pulsed and CW mode on both boards, with the loop
channels chosen by register (ZCU208 done 2026-12-22).

## 4. Upgrade to PYNQ 4.0

**State.** Boards run the PYNQ 3.0.1 image; overlays are built with Vivado 2022.1. `install.sh` patches PYNQ's
`xrfdc`/`xrfclk` from the BerkeleyLab fork for multi-tile synchronization, and `pyproject.toml` pins `pynq==3.0.1` and
`setuptools<82` (for `pkg_resources`).

**PYNQ 4.0 requirements** (PYNQ changelog): Xilinx tools **2025.2**, an **Ubuntu 24.04** root filesystem, and the
image build moved from Petalinux to AMD EDF (Yocto); `pynq.lib.arduino`, `logictools` and `rpi` were removed. ZCU208
images come from the RFSoC-PYNQ v4.0 release (EDF 2025.2 board support for ZCU208); confirm the board list and image
on pynq.io before planning LBL208 and ZCU216, which may need custom board images.

**Steps.**
- Install Vivado 2025.2 next to 2022.1; update `XILINX_VIVADO` and the CI image.
- Re-create each block design in 2025.2 (upgrade IP, re-export `<design>.tcl`), starting with `ZCU208/base`. Check the
  RFDC IP version against what PYNQ 4.0's `xrfdc` driver binds to.
- Port the MTS patches to PYNQ 4.0's `xrfdc`/`xrfclk`, or confirm they are upstream. Retest MTS latency and the
  CLK104/CLK104A programming (`config_clk104.py` uses private `xrfclk` helpers, see `typings/xrfclk`).
- Python: the Ubuntu 24.04 image moves from Python 3.10 to the version it ships; update `requires-python`, the
  `pynq` pin and the `typings/` stubs, and re-check `pkg_resources` use.
- Device-tree overlays (`designs/dts/`, `mimo_mts/boot.py`) under the EDF kernel.
- Board images for LBL208 (custom board files, `designs/board_files/lbl208`) and ZCU216.

**Done when** all CI overlays build with 2025.2 and every IOC runs on PYNQ 4.0 images with MTS and the CLK104
configuration verified.

## 5. Partial reconfiguration of the LLRF logic

**Goal.** Swap the LLRF processing (reconfigurable module) without reloading the static design: RFDC, MTS clocking,
CLK104 configuration and the PS stay running, so MTS alignment and the ADC calibration state survive a change.

**Steps.**
- Define the partition boundary: AXI-Lite control, ADC and DAC AXI-Stream data, trigger and interrupt signals, with
  decoupling (for example DFX Decoupler) and a reset of the reconfigurable module after loading.
- Set up the Vivado DFX flow in the build scripts (`proj.tcl`, `build_overlay.tcl`): partition definition,
  floorplanning (pblocks), a static checkpoint and one or more reconfigurable-module configurations, partial
  bitstreams plus `.hwh`.
- Load partial bitstreams from Python: PYNQ supports hierarchy partial reconfiguration
  (`DefaultHierarchy.download()`); verify this on PYNQ 4.0 and how it interacts with `MimoMtsOverlay` drivers.
- CI: build the static design once and reconfigurable modules separately.

**Done when** two LLRF variants can be swapped on hardware without losing MTS alignment.

## 6. Complete EPICS PV reference

**Done** (branch `feature/pv-docs`). `doc/PVs.md` has usage notes per group and a reference generated from
the IOC code by `python -m mimo_mts.ioc.gen_pv_docs`: every IOC class is built off-board against a stand-in overlay,
its records written with softioc's `WriteRecords` and rendered as tables (channels collapsed to `ADC{n}`, a column for
the IOC classes that have each PV). The `pv_docs` CI job runs it with `--check`. Every record has a `DESC` and units;
the `rf_control:*` descriptions come from `axil_rf_control.json` (the `dac_enable` copy-paste fixed); read-only
registers have only `:RBV`; the 5 GSPS entry point now uses the existing 5 GSPS overlay configuration (it named one
that did not exist); both were later renamed to `mimo-5g-zcu208-ioc` and `MIMO_5G_ZCU208`. `--list <IOC class>` prints the full names for comparing with `dbl()` on the board.

The Phoebus screens (`epics/*.bob`) use none of the removed read-only setpoints. Open: compare `--list` with `dbl()`
from a running IOC.

## 7. CW mode for `mimo_mts_5g`

**Done 8 Nov 2026** (branch `feature/per-dac-cw`), as recommended below: `wave_gen` modes single / loop / CW, staged
`mode` and `cw_iq` registers applied by `ctrl.apply` or the common `cw_apply` (`axil_rf_control` `dac_enable` bit 2),
register map v2 with a `version` register, IOC PVs `DAC{n}:mode`, `DAC{n}:cw:amp`, `DAC{n}:cw:phase`, `DAC:apply`.
Verified on hardware with `test_mimo5g.py` (see item 2, step 4) and through the IOC with `test_ioc_dac.py` (34/34,
9 Nov 2026). Still open from item 6: compare `gen_pv_docs --list` with `dbl()`.

**Goal.** Continuous wave on every DAC with its own amplitude and phase, changed by software at any time and on all
channels at once, for MIMO measurements without reloading waveforms.

**Approach (recommended): per-DAC constant I/Q in the generator, carrier from the DAC NCO.** The RFDC fine mixer
already makes a phase-continuous carrier at the frequency set by `rfdc_mixer:*:rf_freq_mhz` (the NCO tone was flat to
0.2° over 8.2 µs on hardware); CW then only needs a constant baseband I/Q per DAC.
- Add a CW mode to each per-DAC generator: instead of reading the memory it streams one I/Q pair from registers,
  repeated in every 320-bit row (10 I/Q pairs per row at the 2.5 GSPS complex rate), so no memory write is needed
  and the waveform memory keeps its pulse for the other mode.
- Double-buffer the I/Q registers and apply them with one common strobe, so all DACs change amplitude and phase on
  the same clock (MIMO phase coherence); switching between CW and playback takes effect on the trigger or the
  strobe, not mid-row.
- IOC: per-DAC `DAC{n}:cw:amp` (fraction of full scale) and `DAC{n}:cw:phase` (degrees) converted to I/Q, a mode PV
  (playback / CW), and an "apply" PV.
- Also add a loop mode to the generator (play `wave_length` rows repeatedly): periodic waveforms such as multitone
  without the CPU (what the `wave_length = 0` bug did by accident, made explicit with a control bit).

**Alternatives considered.** Writing a constant waveform into the memory works today but rewrites 80 KB per change
and cannot update channels together. A separate I/Q mux in front of each DAC duplicates the generator's control
logic. Closed-loop CW (amplitude/phase feedback) is item 3.

**Done when** each DAC holds its own CW amplitude and phase on hardware, updated on all channels on the same clock
(checked with the loopback captures), and the IOC exposes it.

## 8. `mimo_mts_5g` for the LBL208

**Goal.** The 5 GSPS MIMO overlay with banked captures and per-DAC AWG on the LBL208, as on the ZCU208.

**Steps.**
- `designs/LBL208/mimo_mts_5g` from the ZCU208 design: LBL208 pin constraints (`.xdc` from `LBL208/mimo_mts`),
  CLK104A device tree, the analog front end (`frontend_control_axi`: RX attenuators and power), EVR if wanted.
- `MIMO_5G_LBL208` in `config.py` (CLK104A TCS files for 5 GHz), an IOC class and entry point, the PV reference
  regenerated.
- Hardware check with `test_mimo5g.py` and `doc/lbl208/mimo_mts_5g.ipynb` (loopback through the front end; mind the
  reversed ADC-to-slice mapping, see Related open work).

**Done when** the LBL208 passes the same checks as the ZCU208 (`test_mimo5g.py --nco`, `test_ioc_dac.py`: per-DAC
waveforms, CW, loop, gap-free captures, alignment) through its front end.

**Done** (MR !53): the shared `mimo_mts_5g` block design has the front-end control (`frontend_control_axi`, as in
`als_llrf_mts`; unused header pins on the ZCU208) and the CLK104 SPI mux pins (PS EMIO GPIO 0/1, needed for the
LMK/LMX readback check), so both boards keep one block design. `designs/LBL208/mimo_mts_5g` reuses the ZCU208
Makefile and block design script with `BOARD = lbl208` and the LBL208 constraints (PL_SYSREF max input delay
0.982 ns). `MIMO_5G_LBL208` (CLK104A `LMK04828_500M_CLKin0_DIST`, `LMX2594_5G`, 5.000 GSPS, MTS ADC target latency
108; 106 on the ZCU208), IOC `Mimo5GLBL208` / `mimo-5g-lbl208-ioc`. No EVR (none of the MIMO overlays has one). The
front end boots with the RX attenuators at 31.5 dB (all attenuators, TX included, from item 15 on).

*Verified Nov 2026* (WNS +0.029 ns at 500 MHz, +0.080 ns at 250 MHz: thin, watch it in CI): the only loopback is
DAC6 → ADC7 through the 3 GHz filters, RX slice 4 attenuators 0/1 at 20/2 dB. `test_mimo5g.py` in RF mode
(`--rf-mhz 3000 --pairs 6:7 --atten 4:0=20,4:1=2`) 10/10; `test_ioc_dac.py --rf-mhz 3000 --pairs 6:7` 17/17 (CW
phase step +89.66°, amplitude ratio 0.506, trigger-to-ADC latency 196 ns, 190 ns on the ZCU208).

*Open (14 Dec 2026):* the same `test_ioc_dac.py --rf-mhz 3000 --pairs 6:7` now passes 15/17, reproducibly (attenuators
by channel, `ffe:ADC7:att0/att1` at 20/2 dB): every capture read has a 3.5° residual from the phase ramp (limit 2°), and
the CW step amplitude ratio is 0.47 (0.50 ± 0.02); at 2973 MHz, with a weaker loopback, 12/17. Item 15 does not touch
the DAC/ADC path; the cause is not known. A coherent component about 31 dB below DAC6 fits the ratio, for example
crosstalk from the seven other DACs, which run CW during the check; it does not explain the residual. Next: a
one-DAC-at-a-time crosstalk table in `test_ioc_dac.py`, with the DACs that are not looped back off during the CW checks.

## 9. Rerun the ADC calibration tests on ZCU208 and LBL208

**Goal.** Close the open hardware questions of `doc/adc_calibration_findings.md` and measure the 5 GSPS case.

**Steps.**
- 4 GSPS (ALS overlays), both boards: repeat `adc_calibration.ipynb` step 15 with the DAC disabled during
  `restart_adc_tiles()` (the boot sequence now in `AlsLlrfLBL208`), and sweep the carrier phase to measure the peak
  phase error against the 0.1° requirement. Check the boot sequence through the IOC (`adc_cal:status`).
- 5 GSPS (`mimo_mts_5g`, ZCU208 then LBL208): confirm that at Fs = 10·f_ref the interleaving products sit 125 and
  250 MHz from a 3·Fs/5 tone and none on it; measure SFDR untrained, trained and frozen. ZCU208 done on
  `llrf_mts_5g` (Dec 2026, findings section "5 GSPS"): offset spur at 3125 MHz (-67 dBc), nothing on the carrier,
  training has no measurable effect on it; the gain/skew image (3250 MHz) is outside the capture band. LBL208 done
  (Dec 2026, `doc/lbl208/adc_calibration_5g.ipynb`): nothing on the carrier either; training
  raises the image to about -40 dBc in Mode 2 and in AutoCal (one good AutoCal run did not repeat). Best: freeze and
  restart without signal, as the IOC does without a calibration file. No change of the calibration mode.
- Helpers (capture with trigger wait, spectrum, interleaving spur levels, coefficient snapshots) are in
  `mimo_mts/utils/adc_cal_test.py` (`AdcCalTest`); `doc/zcu208/adc_calibration_5g.ipynb` uses them on `llrf_mts_5g`
  (ZCU208, wave_gen CW tone, one-shot `wave_cap`, `top_spurs()` to find the spur positions). Still to move onto them:
  the older notebooks (`adc_calibration.ipynb`, the LBL208 one) and the front-end attenuation helper.
- On the LBL208 the 5 GSPS case goes through the front end: the DAC6 → ADC7 loopback at 3 GHz (3 GHz filters,
  `ffe:ADC7:att0/att1` at 2/2 dB with DAC6 at 15 dB for the calibration, 20/2 dB in the item 8 check). Other channels need the loopback cable moved
  (`test_ffe_map.py` checks the front-end map of the new pair).
- Update `doc/adc_calibration_findings.md`: boot-policy results against 0.1°, the 5 GSPS spur positions, and what
  remains (pilot tone). The 5 GSPS result is the go/no-go for item 16.

**Done when** the findings document answers the 0.1° question for the ALS boot sequence and shows the 5 GSPS spur
positions on both boards.

## 10. `mimo_mts_iq` at 5 GSPS with `wave_gen` / `wave_cap`

**State.** `ZCU208/mimo_mts_iq` runs at 4 GSPS with the older data path: `dac_streamer` from a BRAM player and 9
`adc_capture` + `axi_bram_ctrl` captures (`MIMO_IQ_ZCU208` in `config.py`).

**Goal.** The same sampling scheme and data path as `mimo_mts_5g`: 5 GSPS, the waveform generator (per DAC once item 2
step 4 is done) and banked captures (`axi_wave_cap`, 2:1 width conversion to 320 bits at 250 MHz), with the capture
interrupt and one-shot captures.

**Steps.**
- Decide what stays specific to `mimo_mts_iq` (its I/Q stream arrangement, decimation and mixer modes) and what
  follows `mimo_mts_5g`; then migrate the block design with a script as for `mimo_mts_5g` (replace `adc_capture` +
  `blk_mem_gen` + `axi_bram_ctrl` by `axi_wave_cap`, the player by `wave_gen`), re-export with `write_bd_tcl`.
- `MIMO_IQ_ZCU208` at 5 GSPS (CLK104 5 GHz TCS files), PV reference regenerated.
- Hardware check with `test_mimo5g.py` (or a variant) and a notebook like `doc/zcu208/mimo_mts_5g.ipynb`.

**Done when** `mimo_mts_iq` passes the same hardware checks as `mimo_mts_5g`.

## 11. IOC capture reads without tearing

**State.** `MimoMtsIoc.update_adc_bufs` copies the ADC capture buffers while the captures keep running. A trigger
during the copy overwrites a buffer half read, so a waveform PV can mix two captures; on `mimo_mts_5g` this showed in
`test_mimo5g.py` as a phase step when the tone phase changed between triggers (loop mode, 67.5° per 0.1 s trigger).

**Goal.** On bitstreams with the `axi_wave_cap` control registers, read captures in one-shot mode: arm, wait for done
(the capture-done interrupt or `ol.wait_captures()`), read, re-arm, as `test_mimo5g.py` (`Mimo5gCheck.capture`) and
`doc/zcu208/mimo_mts_5g.ipynb` do. Older bitstreams keep the free-running read.

**Implemented** (branch `feature/ioc-oneshot`): `MimoMtsIoc.init_capture_mode()` puts the captures in one-shot mode
where the overlay has the control registers (`ol.has_capture_csrs`); the capture-done interrupt handler waits until
all captures are done, reads them and re-arms (`read_captures()`); a watchdog in the 0.5 s register loop reads and
re-arms if an interrupt was missed. Older overlays keep the free-running read. `test_ioc_dac.py` checks it: at a 1 ms
trigger with the ADC mixer 0.3 MHz off the DAC mixer, every capture must be a straight phase ramp.

**Done when** the IOC waveform PVs never mix captures on `mimo_mts_5g` (`test_ioc_dac.py`, capture-read check).
*Verified 9 Nov 2026:* with the free-running IOC all 96 reads (12 × 8 ADCs, 1 ms trigger) had a phase jump (worst
195°); with one-shot reads none (worst deviation from the ramp 0.33°). The IOC re-arms about 45 ms after a capture
completes. Remaining race: the 16 captures (I and Q of 8 ADCs) are armed by 16 separate register writes, so a trigger
during the arming splits them over two triggers (one of 96 reads at a 1 ms trigger had I and Q of one ADC from
different triggers). A common arm in hardware removes it (item 14).

## 12. `mimo_mts_max`: DAC at 7 GSPS

**State.** An earlier `ZCU208/mimo_mts_max` overlay ran the DACs at 7 GSPS, the highest rate tested with MTS, and MTS
worked with it, but its design files were never committed. What remains: the `MIMO_MAX_ZCU208` entry in `config.py`
(DAC 7 GSPS with `LMX2594_7G.tcs`, ADC 5 GSPS, interpolation 2, DAC MTS target latency 476) and the TCS file.

**Goal.** `mimo_mts_5g` with the DACs at 7 GSPS. The ALS 3 GHz carrier is then in the first Nyquist zone of the DACs
and is their strongest output: sinc loss about −2.8 dB, image at 4 GHz. At 5 GSPS the carrier is in the second zone
(about −5.9 dB in normal mode), and the 2 GHz zone-1 image is stronger than the carrier. The ADCs stay at 5 GSPS,
their maximum, so the ADC side is unchanged.

**Sizing.** Interpolation 2: 3.5 GSPS complex per DAC, so 14 int16 (7 I/Q pairs, 224 bits) per 500 MHz RFDC cycle
and 28 samples (448 bits) per 250 MHz `wave_gen` row, against 10 and 20 at 5 GSPS. The fabric clocks (500 and
250 MHz), the 2:1 DAC width converter and the 2.5 MHz SYSREF (7000 / 2.5 = 2800) carry over. Memory: 7 URAM banks
per DAC, 56 of 80 URAM for 8 DACs, 224 KB per DAC, still 4096 rows = 16.4 µs; a 448-bit row still fits the 256 KB
window per generator (`C_S_AXI_ADDR_WIDTH` 18), so the address map is the same.

**Steps.**
1. Testbench `axil_wave_gen` with `OUT_DATA_WIDTH = 448`: 7 banks (`banked_mem` reciprocal divide by 7), CW repeated
   14 times per row, loop mode.
2. Copy `designs/ZCU208/mimo_mts_5g` to `designs/ZCU208/mimo_mts_max` (Makefile, `.tcl`, `.xdc`, design name).
3. RFDC DAC tiles: 7 GSPS, reference clock 7000 MHz, `DAC_Data_Width` 14 at 500 MHz fabric. First risk: check that
   the RFDC IP accepts 14 samples per cycle for I/Q at interpolation 2.
4. `transmitter/dac0` … `dac7`: `OUT_DATA_WIDTH` 448, clock converter 56 bytes, width converter 56 → 28 bytes,
   register slice 28 bytes; re-export with `write_bd_tcl`.
5. Build: timing on the wider 500 MHz DAC paths, resources (URAM 56).
6. Software: `MIMO_MAX_ZCU208` gets `"verify": True` for the CLK104; IOC class and entry point (`mimo-max-zcu208-ioc`),
   `gen_pv_docs` (`PER_DAC_GENERATORS`), `PVs.md`; notebooks use `out_data_width // 32` I/Q pairs per row instead
   of 10. `test_mimo5g.py` and the RF-frequency PVs already handle different ADC and DAC rates.
7. Hardware: re-measure the DAC MTS latency (replace 476) and check it over reboots;
   `test_mimo5g.py --config MIMO_MAX_ZCU208 --nco`; a 3 GHz CW (DAC zone 1, ADC zone 2): level and image.
8. `wave_gen.md`, this plan, the CI synthesis matrix.

**Done when** `mimo_mts_max` meets timing, MTS locks with a repeatable latency, and `test_mimo5g.py` passes on
hardware with the DACs at 7 GSPS.

## 13. NCO phase repeatability per DAC and ADC

**State.** The RFDC fine mixers make the carrier (CW mode, `rfdc_mixer:*:rf_freq_mhz`). The overlay already updates
them on a SYSREF-timed event: `set_{adc,dac}_mixer` and `set_{adc,dac}_mixer_ch` set `EventSource =
EVNT_SRC_SYSREF`, call `ResetNCOPhase()` on each block and enable SYSREF in the MTS configuration around the update.
That should make the phases repeatable within a session; what remains to check is whether they also repeat when only
one side changes, after an IOC restart and after a reboot (new MTS). Within one setting the phase is
stable: `test_ioc_dac.py` measured the CW phase constant to 0.03° within and between captures. In the manual IOC test
the per-channel phases differed by up to 130° with identical CW settings, more than cables and channels explain
(10–110 ps, under 8° at 200 MHz). For MIMO phase coherence the per-DAC phase must be repeatable.
First data point (8 Nov 2026, `test_ioc_dac.py`): after setting both DAC and ADC mixers to 0 MHz and back to 200 MHz,
the per-ADC phases repeated to 0.0° on all 8 channels. Still open: changing only one side, IOC restarts, reboots.

**ADC-to-DAC clock offset (ZCU208, 5 GS/s, 29 Dec 2026).** Eight loads of `llrf_mts_5g`, DACn to ADCn without a filter,
the same RFDC settings read back from the hardware in every load:

| Loads | DAC6 → ADC6 at 3 GHz, mix mode | At 500 MHz |
|---|---|---|
| 1, 5, 7 | 262 counts, -76° | 455 counts, 99° |
| 2, 3, 4, 8 | 330 counts, -100° | 456 counts, 72° |
| 6 | 259 counts, 68° | 455 counts, 63° |

- The offset between the ADC and DAC clocks differs by 100 ps, half a sample, between the first two groups. At 3 GHz
  the ADC sees the tone plus the DAC's 2 GHz image, folded onto the same frequency and 0.8 to 1.0 times as strong. Half a
  sample reverses the sign of the image, so the level depends on the load: DAC0-3 are high when DAC4-7 are low, and the reverse.
  With the offset left free, the fit gives 100 ps and predicts the levels in normal mode to 1%.
- Likely source, as at 4 GS/s ([adc_calibration_findings.md](adc_calibration_findings.md), Summary items 4 and 5): each
  LMX2594 divides its VCO (here 10 GHz) by 2 without phase sync.
- Load 6 differs from loads 1, 5 and 7 by exactly one 200 ps sample (144° at 3 GHz, -36° at 500 MHz). The cause is
  open; it can be the NCO reset or the MTS alignment.
- A 3 GHz filter, as in the LBL208 front end, removes the image and the level change, but not the phase change: 108° at
  3 GHz for half a sample. The phase loop absorbs a constant drive phase; feed-forward phase tables do not carry over
  to the next load. Not measured on the LBL208 over repeated loads.
- Mix mode (#8): `NyquistZone` = 2 on a DAC block switches it on, 1 switches it off, and reading it returns the hardware
  setting. `InvSincFIR` is a separate setting, off here. On all 8 channels mix mode raises the 3 GHz tone by a factor of
  1.35 to 1.39 (theory 1.38, +2.8 dB) and lowers the 2 GHz image to 0.72 to 0.73 (theory 0.73).

**Goal.** DAC and ADC NCO phases repeatable after a frequency change, an IOC restart and a reboot (MTS), to the 0.1°
level ALS needs, or a documented calibration step that restores them.

**Steps.**
1. Measure: `test_ioc_dac.py` reports the per-ADC phase change after setting both mixers to 0 and back. Separate the
   DAC and ADC sides by changing only one of them; repeat several times; repeat across IOC restarts and reboots.
2. If not repeatable across restarts or reboots: find what differs (SYSREF edge used for the update, MTS latency,
   LMX/LMK phase after a reboot) and either fix it or calibrate the per-channel phase at startup.
3. Clock ADC and DAC from one LMX2594, whose two outputs share the divider. This is the approach chosen in the
   calibration findings (Open items, 3; phase sync is rejected there). It needs a cable change on the CLK104, not done
   yet: OUTA of the ADC LMX to the ADC clock and its OUTB to the DAC clock. `LMX2594_5G.tcs` already has OUTB on, through
   the divider. Then repeat the eight loads: the half-sample states should be gone; see whether the one-sample step of
   load 6 stays. Repeat on the LBL208.
4. Repeat step 1; add a pass/fail check to `test_ioc_dac.py` once the target is met.

**Done when** the per-DAC and per-ADC carrier phases repeat to 0.1° after frequency changes, IOC restarts and reboots
on the ZCU208 (and the LBL208, item 8), or the remaining offset is calibrated automatically.

## 14. `mimo_mts_5g`: common capture arm and DAC enable

**State.** Two gaps between `mimo_mts_5g` and the earlier overlays, found with the IOC test and the Phoebus screens:
- One-shot captures are armed one register write per capture (16 writes); a trigger in between splits the set over
  two triggers (item 11).
- `rf_control:dac_enable` bit 0 does not reach the DAC outputs (`transmitter/enable` is unconnected); on `mimo_mts`
  it gated `dac_streamer`. Bit 1 (`pulse_enable`) is not connected on either overlay.

**Steps.**
1. Common arm: an `arm` input on `axi_wave_cap` / `wave_cap`, driven by a one-cycle pulse from an `axil_rf_control`
   register bit (as `cw_apply` drives the generators), so one write arms all captures on the same clock. Software:
   `arm_captures()` uses it when present (version or register check), keeps the per-capture writes otherwise.
2. DAC enable: an `enable` input on `axis_idle_zero` (output zero while low), connected to `dac_enable`.
3. Testbenches, block design (`write_bd_tcl`), rebuild, `test_mimo5g.py` and `test_ioc_dac.py` on hardware.

The capture length stays the full capture memory (a constant at least the capture depth: now 4096, clamped to the
2048 rows), not `rf_control:pulse_length`: every capture fills the whole memory, so cable delay and latency never cut
off the end of a waveform. The capture depth stays 2048 rows (8.2 µs, 320 BRAM36 for the 16 streams) rather than
matching the 16.4 µs DAC memory: the remaining block RAM is reserved for the LLRF DSP's long decimated waveforms.

Also from the IOC side: the IOCs boot with `dac_enable` bit 0 cleared, and the `mimo_mts_5g` IOC starts with a zero
waveform until `dac_enable` gates its outputs.

**Done when** `test_ioc_dac.py` passes its capture-read check repeatedly at a 1 ms trigger and `dac_enable` = 0
silences all DACs.

**Implemented** (branch `feature/capture-arm-dac-enable`): step 1 as described (CSR bit 3 as the capability flag). For
step 2 the gating moved from `axis_idle_zero` (500 MHz) to the output of `axil_wave_gen` (250 MHz, the clock of
`axil_rf_control`, so no clock crossing): an `enable` input with parameter `HAS_ENABLE`. The `mimo_mts_5g` IOC boots
with the all-ones waveform again when its generators have the enable. Testbenches pass; `test_ioc_dac.py` has a
`dac_enable` check.

*Verified 9 Nov 2026* (WNS +0.058 ns at 500 MHz, worst path a clock-tree reset into the RFDC SYSREF edge detector,
unrelated to this change; +0.157 ns at 250 MHz): `test_mimo5g.py --nco` passes; the IOC boots with the DACs off and
the all-ones waveform; `test_ioc_dac.py` 39/39 twice, the capture-read check with no torn read (worst deviation
0.36°, 96 reads at a 1 ms trigger) and `dac_enable` silencing all 8 DACs.

## 15. LBL208 analog front end in the IOC and Phoebus

**State.** Steps 1 and 2 done (MR !55, 14 Dec 2026); step 3 done for the DAC6 → ADC7 loopback, open for the other
channels. The LBL208 overlays (`als_llrf_mts`, `mimo_mts_5g`) have `frontend_control_axi`; `FrontendControl`
(`mimo_mts/drivers/frontend_control.py`) sets the HMC1122 attenuators (write-only), switches the common power and reads
the three INA239 sensors of each slice. On the Rev0 interposer the chip select of slice 3 is the power enable, so
`Slice_DAC_0_1` (DAC0, DAC1) has no SPI bus.

**Steps.**
1. ~~Hardware level~~ *done*: PVs per attenuator (setpoint in dB, readback of the last written value), slice presence,
   the power switch, sensor voltages, currents and temperatures (periodic scan), in `FrontendIoc`, a base of
   `AlsLlrfLBL208` and `Mimo5GLBL208`. `PVs.md` regenerated.
2. ~~Phoebus page~~ *done*: `epics/gen_screens.py` → `ffe.bob`, with a button on `waveforms.bob`.
3. Channel level: per-ADC and per-DAC attenuation in `FrontendControl` (`set_attenuation()`, the map `SLICE_CHANNELS`)
   and PVs by channel, *done*; the map is verified for ADC7 and DAC6. Verify the other channels with
   `mimo_mts/tests/test_ffe_map.py` as the loopback cable moves.

**Done when** the attenuators and sensors of both LBL208 overlays are set and read from Phoebus (done), and the
per-channel attenuation is verified with `test_ffe_map.py` on every ADC and on the DACs with an SPI slice (DAC2–7).
DAC2–5 need their slices reseated first (the Rev0 slice-to-interposer contact is unreliable; Rev1 fixes it), and DAC0/1
have no attenuator access on Rev0.

**Done** (MR !55, 14 Dec 2026): steps 1 and 2, and step 3 for DAC6 → ADC7. `FrontendIoc`
(`mimo_mts/ioc/frontend_ioc.py`; the ZCU208 builds of the same block designs also contain `frontend_control_axi`, so the
PVs come with the IOC class, not with `ol.ffe`): `ffe:power`, `ffe:rx_att`, the attenuators by converter channel,
`ffe:ADC{n}:att{0,1}` (2 per ADC, pre/post filter; 1 on Rev1) and `ffe:DAC{n}:att0` (DAC2–7), with the last written
value as RBV (NaN until written; the HMC1122 has no readback), and per slice, named by its converter pair as on the Rev1
interposer (`Slice_ADC_0_1`, ...; all 8, `Slice_DAC_0_1` always absent), `present:RBV` and the INA239 readings
(`sensor{k}:{voltage,current,temperature}`, scanned every 2 s, one slice at a time between other callbacks),
`ffe:status`. `epics/ffe.bob` lists all 8 ADCs and 8 DACs with their slice, presence and attenuators, and the sensors of
every slice. The Rev0 interposer reverses the channel order of the original table (`doc/lbl208/als_llrf_mts_ffe.ipynb`,
now updated) on both sides. `test_ffe_map.py` checks the map on a loopback: with every attenuator at 10 dB it raises
each attenuator PV by 10 dB in turn; for DAC6 → ADC7 at 3000 MHz only `ADC7:att0`, `ADC7:att1` (−10.4 dB) and
`DAC6:att0` (−10.3 dB) change ADC7, the other 19 by 0.0 dB. `FrontendControl.power_up()` (overlay load, power on)
re-initializes the slices and sets every attenuator, RX and TX, to 31.5 dB, after the chips' power-up latch (about 200
ms). LBL208 check: power and power cycle, presence (the RX slices and `Slice_DAC_6_7`; the other TX slices not seated),
sensors (5.0 V, −85 mA, 39 °C), the Phoebus page with the loopback level. Before this item the DAC6 attenuator was never
written, yet behaved as 31.5 dB (writing 31.5 changed nothing, 15.5 raised the loopback) although its PUP pins are wired
for a mid state: that fits LE (an MCP23 output) being high at power-up, when D0–D5 set the state. The `test_ioc_dac.py`
failures on this loopback are under item 8.

## 16. ALS LLRF at 5 GSPS

**Goal.** Move the ALS LLRF application to Fs = 10·f_ref = 4996.4 MSPS (carrier 3·Fs/5), where the residual ADC
interleaving errors sit 125 and 250 MHz from the carrier instead of on it
(`doc/adc_calibration_findings.md`, "Alternative: sample at Fs = 10·f_ref"). The 4 GSPS ZCU208 `mimo_mts` overlay
then has no remaining user (Related open work).

**Approach.** `als_llrf_mts` with the RFDC at decimation and interpolation 10 instead of 8: the DSP still gets
499.64 MSPS, so `llrf_dsp`, the PL clocks and the IOC timing stay as they are. Item 3 (`llrf_mts_5g`,
starting at decimation 10, later 20) follows with the per-DAC `wave_gen`/`wave_cap`.

**State (2026-12-18).** `als_llrf_core_mts` (branch `llrf-core-pilot`, uspas_llrf plan step 19e) is
`als_llrf_mts` at 5 GS/s with decimation and interpolation 10 and the LLRF block replaced by the uspas_llrf core.
Timing met on ZCU208 (+0.105 ns) and LBL208 (+0.002 ns, the DAC broadcast to tile 3). LBL208 hardware, open loop
through the DAC6 to ADC7 loopback: drive, pulse length, amplitude and phase setpoints and the D44 clamp as expected,
captures clean; MTS minimums ADC 100, DAC 400 samples. Closed loop moves to item 3.

**Steps.**
- Confirm the spur positions at 5 GSPS on hardware (item 9) first.
- CLK104 settings for 10·f_ref on both LMX (single-LMX clocking: the DAC also at 10·f_ref, ×10, carrier in its 2nd
  Nyquist zone; check the image), RFDC decimation/interpolation 10 in the block designs (ZCU208 and LBL208), MTS
  and SYSREF timing.
- `ol_configs` entries (new or replacing the 4 GSPS ones, to decide), IOC unchanged apart from the sample rate.
- `test_axil_llrf.py` unchanged; hardware: closed loop and the phase error against 0.1° with the calibration frozen.

**Done when** the ALS overlays run at 10·f_ref on both boards with the loop closed and the phase error within 0.1°.

## Related open work

- The 4 GSPS overlays (ZCU208 `mimo_mts`, `mimo_mts_iq`) are no longer built by CI (CI builds: ZCU208 and LBL208
  `mimo_mts_5g` and `llrf_mts_5g`, ZCU216 `mimo_mts`). The LLRF application runs at 5 GSPS (item 3); retiring them is
  still to decide.
- ADC calibration, longer term: pilot-tone injection (one spare DAC, splitter, a coupler per phase-critical ADC)
  for training at boot (item 9 covers the reruns).

## References

- PYNQ changelog: https://github.com/Xilinx/PYNQ/blob/master/docs/source/changelog.rst
- RFSoC-PYNQ v4.0 (ZCU208 board support): https://github.com/Xilinx/RFSoC-PYNQ/pull/80
- PYNQ board images: https://www.pynq.io/
- cocotb releases: https://pypi.org/project/cocotb/
