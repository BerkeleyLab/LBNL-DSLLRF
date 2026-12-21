# axil_llrf_core

The LLRF block of `als_llrf_mts` built on `llrf_core_ip`, the IP that `uspas-llrf-core gen` writes from
[uspas_llrf_core](https://gitlab.lbl.gov/uspas-llrf/uspas_llrf_core) (formerly in uspas_llrf) (its plan step 19e). `designs/ip/rtl/axil_llrf_core.v`
has the ports of `axil_llrf`, so the block design keeps its connections. The IP replaces `axil_rf_control` and
`llrf_dsp`: `dsp_core`, `pulse_gen`, the averager, the interpolator and the permit logic. The IP is generated with
`--prefix ulc_`, which renames all its modules (its own `pulse_gen`, `dsp_core` and bedrock copies among them,
`ulc_llrf_core_ip` the top), so they don't clash with this repository's modules in the overlay build.

This directory holds its cocotb testbench. It needs `uspas_llrf_core` installed, so it is not under `../tb`, which CI
runs.

## Run

```bash
# a wheel built from uspas_llrf_core main dc4ae2f (until 0.1.0 is on PyPI): clone it with its bedrock submodule,
# then uv build --wheel -o DIR .
pip install uspas_llrf_core-0.1.0-py3-none-any.whl
uspas-llrf-core config --bedrock-check bedrock   # this repository's bedrock matches the core's
make                                             # generates ip/, then runs the tests (Verilator)
```

The IP is generated for the streams the block design gives `axil_llrf` (`S_AXIS_SAMP_NUM=2`,
`M_AXIS_SAMP_NUM=4`): `--prefix ulc_ --io axis --n-in 8 --samp-in 2 --samp-out 4 --cbuf-aw 13`. `make` treats an
existing `ip/` as up to date: after installing a new core, `rm -rf ip` first.

## Interface

AXI4-Lite, 21-bit byte address:

| Byte address | Target |
|---|---|
| `0x000000`-`0x0fffff` | `llrf_core_ip`: register map in `ip/gen/llrf_shell.json` (word addresses), C header `ip/llrf_regs_addr.h` |
| `0x100000` | `ff_length`: rows the feed-forward table (transmitter `dac_streamer`) plays after a trigger; drives `pulse_length` |
| `0x100004` | `dac_src`: 2 bits per DAC (DAC n at bits 2n+1:2n), the drive its `dac_drive_sel` adds to the waveform: 0 none, 1 drive 0, 2 drive 1; output `dac_src` (8 DACs, `N_DAC`) |

| Port | Connection |
|---|---|
| `s0_axis`, `s1_axis` | receive channel 0, I and Q |
| `m_axis` | drive 0 (drive 1 is unused) |
| `trigger_out` | `wave_trig`: the source chosen by `wave_trig_sel`, after `trigger_delay` |
| `rf_permit_out` | `drive_enable[0]`, registered: loop 0's drive enable, `soft_drive0_enable` and the permits |
| `pulse_enable_out` | drive 0 in its pulse (`pulse_dval[0]`) |
| `ext_trigger_in` | `ext_trigger`, synchronized here (the core takes its rising edge) |
| `evr_trigger_in` | `evr_trig`, a `dsp_clk` strobe |
| `rf_permit_in` | `drive_permit` (asynchronous; `ext_permit_bypass` ignores it) |

`slow_permit`, the three `arc_permit` inputs and both `drive_arm` bits are tied to permit, and `evr_timestamp` to 0.
Each drive is gated by its own `soft_driveN_enable` inside the core.

The dsp status words (`trig_count`, `drive_permit_in`, ... `evr_live_ts_lo` to `drive_permit_out`) are read from a
snapshot: a read of `evr_live_ts_lo` takes it, and reads of the others return it.

## Tests

`test_axil_llrf_core.py`, with the register map from the IP's JSON and the expected values from the package's model of
the core (`uspas_llrf_core.model`), as `../core_trial`:

- `test_registers`: the model's boot-time registers and `ff_length`, through the bus split
- `test_dac_src`: `dac_src` reset, read back, field width and independence from `ff_length`
- `test_open_loop`, `test_close_loop`: loop 0 open, and closed through a loopback of the drive stream
- `test_permits`: drive and `rf_permit_out` with `rf_permit_in`, `ext_permit_bypass` and `soft_drive0_enable`
- `test_soft_drive_enables`: each loop's drive (drive 1 read inside the core) and `drvN_enable_out` follow its own
  `soft_driveN_enable`
- `test_triggers`: external, EVR and software triggers, `trigger_delay`, `trig_count`
- `test_pulse`: pulse mode, `loop0_pulse_start` and `loop0_pulse_high_len`
