# Developer guide

Orientation for anyone working on this repository, human or AI coding agent: how the code is organized, how to build,
lint and test it, and the non-obvious constraints. The user-facing setup (flashing the SD card, installing on the
board, running the IOCs) is in the top-level `README.md`; planned work is in
[development_plan.md](development_plan.md).

## Project

RFSoC MIMO / ALS LLRF controller firmware and software for three boards (ZCU208, LBL208, ZCU216). It has two halves:
Vivado/PYNQ **overlay designs** (`designs/`) and the **PYNQ Python package and EPICS soft IOCs** (`mimo_mts/`) that
run on the board. `bedrock/` is a git submodule (BerkeleyLab/Bedrock) providing RTL and CORDIC sources; clone with
`--recursive`.

## Commands

Python environment: `pip install -e ".[dev]"` for development (adds cocotb, cocotbext-axi, ruff, pre-commit, pyepics to
the deployment dependencies: pynq, softioc, numpy, ...); on the board `install.sh` (`pip install -e .`). `py_ui_board` (front-panel
GUI, LBL208) is not public yet and is installed by hand where the GUI runs. Hardware-only packages (pynq,
xrfdc, xrfclk, softioc on the board) mean `mimo_mts` generally cannot run off-board.

```bash
# Lint / format (CI enforces both; the pre-commit hook runs the same on mimo_mts/ and designs/)
ruff check mimo_mts designs
ruff format mimo_mts designs        # line length 120, rules E,F,W,I,B,UP (pyproject.toml [tool.ruff])

# RTL simulation (cocotb + Verilator by default; CI runs `make` here)
cd designs/ip/tb && make                      # all testbenches
cd designs/ip/tb/axil_wave_gen && make        # one DUT
make SIM=icarus                               # alternative simulator
make WAVES=1                                  # dump FST waveforms (Verilator)

# Build an overlay (needs Vivado 2022.1 on PATH); outputs _xilinx/<design>.{bit,hwh}
cd designs/<BOARD>/<design> && make           # BOARD in ZCU208|LBL208|ZCU216; `make help` lists steps
make block_design                             # only create the project and block design, no synthesis

# Run an IOC on the board (production)
sudo -E {mimo,llrf}-{zcu208,lbl208,zcu216}-ioc   # entry points in pyproject.toml (also mimo-5g-{zcu208,lbl208}-ioc)
```

`mimo_mts/tests/*.py` are on-board scripts (argparse `main()`), not pytest tests; they need real hardware. The RTL
testbenches under `designs/ip/tb` are the CI-run tests.

CI (`.gitlab-ci.yml`): lint always; `rtl_test` only when `designs/ip/**` changes; `pv_docs` when `mimo_mts/` or the
register JSON change. Overlay synthesis of the production overlays (ZCU208 and LBL208:
`mimo_mts_5g`, `llrf_mts_5g`; ZCU216: `mimo_mts`) runs when their RTL, xdc, tcl or Makefile change, and on every tag; other overlays,
the 4 GSPS ones included (ZCU208 `mimo_mts`, `mimo_mts_iq`, `base`), are built locally. A tag pipeline then
publishes the overlays as a GitLab release (`release_overlays`, `designs/scripts/make_release.py`; files under
`<board>/` as in `mimo_mts/overlays/`). Run `git config blame.ignoreRevsFile .git-blame-ignore-revs` to skip the
ruff-migration commit in `git blame`.

## Editor and static analysis

- Ruff is the only linter; editor integrations should use the ruff installed in the project environment, so results
  match CI.
- `mimo_mts` is clean under pyright in its default (standard) mode: `uvx --from pyright pyright --pythonpath
  .venv/bin/python mimo_mts`. Pylance in VS Code uses the same engine.
- `typings/` holds type stubs for board-only PYNQ modules (`typings/xrfdc`, `typings/xrfclk`), which Pylance/pyright
  pick up automatically. Imports of those modules carry `# pyright: ignore[reportMissingModuleSource]`. Add names to
  a stub when code starts using them.
- PYNQ creates register-map attributes and hierarchy members at runtime (from the JSON register descriptions and the
  `.hwh`), so static checkers cannot see them. Driver classes declare them as `Any`, e.g.
  `register_map: Any  # built at runtime by PYNQ from axil_evr.json`; follow that pattern in new drivers.

## Architecture

**Overlay build (`designs/`)**: each `designs/<BOARD>/<design>/` has a small `Makefile` (sets `OVERLAY`, `BOARD`,
`RTL_SRC`, optional `IP_SCRIPTS`, then includes `designs/scripts/common.mk`), a `<design>.tcl` (exported Vivado block
design; regenerate with `write_bd_tcl`, do not hand-edit heavily) and a `.xdc`. Shared Tcl lives in
`designs/scripts/`. Path variables come from the root `dir_list.mk`. Custom RTL is in `designs/ip/rtl/` (AXI-lite
wrappers `axil_*.v`, `wave_gen.v`, `wave_cap.v`, `pulse_gen.v`, etc.) and is imported into the block design as
module references; Bedrock files are added through `RTL_SRC`. Device-tree overlays for the LBNL CLK104A are in
`designs/dts/`. The LLRF DSP is not in this repository: `llrf_mts_5g` generates it with `uspas-llrf-core gen` (PyPI
package `uspas-llrf-core`) and wraps it in `axil_llrf_core.v`. `designs/README.md` documents the overlay source layout and `make` steps in more detail.

**Register maps**: AXI-lite register maps are described by JSON beside the RTL (`designs/ip/rtl/axil_rf_control.json`,
`axil_evr.json`, `axil_wave_gen.json`, `frontend_control_axi.json`). The drivers load these at runtime to populate
PYNQ `description["registers"]` (see `mimo_mts/drivers/rf_control.py`), so a register change must be made
consistently in the RTL and the JSON. `ol.rf_control` is `RfControl` (`axil_rf_control`) on the MIMO overlays and
`LlrfCore` (`axil_llrf_core`, `mimo_mts/drivers/llrf_core.py`) on `llrf_mts_5g`; the JSON of the latter is generated by
`designs/ip/axil_llrf_core/gen_regmap.py`.

**Python package (`mimo_mts/`)**:

- `config.py`: `ol_configs` dict keyed by overlay name (`MIMO_ZCU208`, `ALS_LLRF_LBL208`, …): bitfile, board,
  CLK104 TCS files, device-tree segments, RFDC decimation, IOC decimation, etc.
- `overlay.py`: `MimoMtsOverlay(Overlay)` applies device-tree segments, programs the SI570 and CLK104 (LMK/LMX from
  `utils/clk104/*.tcs`) *before* downloading the bitstream, then runs MTS and exposes the ADC/DAC capture buffers.
- `drivers/`: PYNQ `DefaultIP` drivers (`rf_control`, `evr`, `wave_gen`, `frontend_control`, `clocktreeMTS`) and
  `telemetry/` (PMBus: MAX31785 fan controller, M-CRPS power supply; LBL208 only).
- `ioc/base_ioc.py`: `MimoMtsIoc` builds the softioc PVs on top of the overlay (waveform capture, pulse statistics,
  per-channel mixers, etc.). `ioc/app_iocs.py` subclasses it per board and application (`AlsLlrfZCU208`,
  `AlsLlrfLBL208`, …), overriding `init_rf_control()`; the ALS LLRF ones derive from `LlrfCoreIoc` (`ioc/core_iocs.py`); the `BOARD` environment variable selects the target. The
  LBL208 IOCs also derive from `FrontendIoc` (`ioc/frontend_ioc.py`, `ffe:*` PVs of the analog front end). PV
  documentation: `doc/PVs.md`, whose tables are generated by `python -m mimo_mts.ioc.gen_pv_docs` (run it
  after adding or renaming a PV; CI checks it). Give new records a `DESC` (40 characters) and units.
- `utils/boards.py`: per-board constants (ADC/DAC counts, converters per tile, MTS reference tiles).

`epics/*.bob` are Phoebus GUIs for the IOC PVs; `doc/` holds per-board example Jupyter notebooks.

## Gotchas

- Vivado **2022.1** is required. The on-board image is PYNQ 3.0.1, and `install.sh` applies patches (BerkeleyLab
  PYNQ fork for xrfdc/xrfclk MTS, pynqmetadata pin).
- Overlay `.bit`/`.hwh` files must be copied to `mimo_mts/overlays/<board>/` on the board
  (`Path(bitfile_name).exists()` is asserted at startup).
- The LBL208 runs the ZCU208 PYNQ image, so its `BOARD` environment variable is `ZCU208`; `AlsLlrfLBL208` checks for
  that value.
