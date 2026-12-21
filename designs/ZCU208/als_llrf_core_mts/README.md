# ALS LLRF core MTS overlay (pilot)

`als_llrf_mts` with its LLRF block replaced by `axil_llrf_core` (`designs/ip/rtl/axil_llrf_core.v`): the generated
`llrf_core_ip` of [uspas_llrf_core](https://gitlab.lbl.gov/uspas-llrf/uspas_llrf_core) (formerly in uspas_llrf) behind the same block-design ports, in
place of `axil_rf_control` and `llrf_dsp`. This is the pynq_llrf pilot of the core (uspas_llrf plan step 19e); the
production overlay stays `als_llrf_mts`, which is also the "before" build for comparing utilization and timing.

The block design is `../als_llrf_mts/als_llrf_mts.tcl` with these edits, which `als_llrf_core_mts.tcl` makes when it
sources it:

- the design name `als_llrf_core_mts`;
- the `axil_llrf_0` cell references the `axil_llrf_core` module (same cell name and connections);
- its register window grows from 4 KiB at `0xA0240000` to 2 MiB at `0xA0400000` (the core uses 1 MiB, and the
  wrapper's `ff_length` sits at `0x100000` above it);
- the data converters run at 5 GS/s with 10x decimation and interpolation, instead of 4 GS/s with 8x. The fabric
  side is unchanged: 500 MS/s IQ on 500 MHz streams, and the LLRF block gets 2 IQ samples per 250 MHz clock as
  before. The CLK104 LMX2594s are programmed for 5 GHz (`LMX2594_5G.tcs`, as for `mimo_mts_5g`), and 3 GHz stays
  in the second Nyquist zone (2.5 to 5 GHz).

The constraints are `../als_llrf_mts/als_llrf_mts.xdc` with the block design's instance renamed
(`als_llrf_mts_i` to `als_llrf_core_mts_i`); make writes them to `als_llrf_core_mts.xdc`.

`LBL208/als_llrf_core_mts` does the same with `LBL208/als_llrf_mts`.

## Build

Needs Vivado 2022.1 and `uspas_llrf_core` installed (`uspas-llrf-core` on `PATH`; see
`designs/ip/axil_llrf_core/README.md`).

```bash
make all        # generates core_ip/ (uspas-llrf-core gen --prefix ulc_ ...), builds the overlay, checks timing
```

The IP is generated with `--prefix ulc_`, so its modules (its own `pulse_gen`, `dsp_core` and bedrock copies among
them) don't clash with this repository's `pulse_gen` and bedrock files, which the rest of the block design uses.

## Software

The driver is `mimo_mts/drivers/llrf_core.py` (`LlrfCore`), with the register description
`designs/ip/rtl/axil_llrf_core.json` (from `designs/ip/axil_llrf_core/gen_regmap.py`). The overlay configurations are
`ALS_LLRF_CORE_ZCU208` and `ALS_LLRF_CORE_LBL208` (bitfiles `als_llrf_core_mts.bit`): those of `ALS_LLRF_*` with the
5 GS/s rates, the 5 GHz LMX files and 10x decimation and interpolation. The MTS target latencies are ADC 130 and
DAC 420 converter samples, multiples of the factor 10; the LBL208's minimums are 100 and 400 (the same on two loads).
The chassis front-panel menu is off: it uses `axil_llrf`'s PV names. The IOCs are in `mimo_mts/ioc/core_iocs.py`, with
the PV prefix `ALS_LLRF_<BOARD>` of the IOCs they replace:

```bash
sudo -E python -m mimo_mts.ioc.core_iocs lbl208
```
