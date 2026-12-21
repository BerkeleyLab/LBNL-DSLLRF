# LLRF MTS 5 GS/s overlay (ZCU208)

`als_llrf_core_mts` with the waveform memories of `mimo_mts_5g`, for pulses up to 30 us: the core's own signal buffers
hold only 2K samples (`SIG_BUF_AW` 11, fixed by its register map), so the long records stay outside it. Stage 1 of the
plan (`doc/development_plan.md`, item 3): 10x decimation and interpolation at the validated 500 MHz fabric clock, the
core unchanged.

`llrf_mts_5g.tcl` patches `../als_llrf_mts/als_llrf_mts.tcl` as `als_llrf_core_mts.tcl` does (5 GS/s, 10x, `axil_llrf_core`
at `0xA0400000`, 2 MiB) and sources `procs.tcl`, whose hierarchies replace the base's:

- **receiver**, per ADC I or Q stream (16): 16 bit at 500 MHz, widened to 32 bit (2 samples) at 250 MHz, to the core
  (`M00_AXIS` .. `M15_AXIS` in the order m00 m01 m02 m03 m10 .. m33 = the core's `s0_axis` .. `s15_axis`, 8 I/Q
  channels, `N_RX` 8) and to an `axi_wave_cap` of 8192 x 32 bit (16K samples, 33 us at 500 MS/s), 128 KiB windows at
  `0xA0000000 + n * 0x20000`. `capture_arm` (the core wrapper's `sync_ctrl` bit 3, a one-clock pulse) arms all 16 captures on the same
  clock; the captures start on the core's `trigger_out`, as in `mimo_mts_5g`.
- **transmitter**, per DAC (8): an `axil_wave_gen` of 8192 x 64 bit (4 samples per 250 MHz clock) at
  `0xA0200000 + n * 0x40000`, then `dac_drive_sel` (the DAC's waveform plus the core's drive 0 or 1 from the
  `dac_src` register, 2 bits per DAC), the 250 MHz to 500 MHz clock and width conversion, `axis_idle_zero`. The wave
  generators play on the core's `trigger_out` and are gated by `rf_permit_out`; `cw_apply` (`sync_ctrl` bit 2) applies
  the staged mode / CW value of all of them at once.

The core is generated with `--n-in 8` (`axil_llrf_core` has 16 receive streams, those at or above `N_RX` see
`tvalid` low), as is the core of `als_llrf_core_mts`.

Constraints: `../als_llrf_mts/als_llrf_mts.xdc` with the instance renamed (make writes `llrf_mts_5g.xdc`).

## Build

Needs Vivado 2022.1 and `uspas-llrf-core` on `PATH` (see `designs/ip/axil_llrf_core/README.md`).

```bash
make block_design   # only the block design
make all            # generates core_ip/, builds the overlay, checks timing
```
