"""
Write designs/ip/rtl/axil_llrf_core.json, the register description of axil_llrf_core that the PYNQ driver
(mimo_mts/drivers/llrf_core.py) loads on the board, from the IP that `uspas-llrf-core gen` wrote (make ip).

The board does not have uspas_llrf_core installed, so the description is committed, like the other axil_*.json. It
holds the core's single-word registers as byte offsets, plus the wrapper's ff_length and dac_src, and for each register
its width, sign and, for the writable ones, the boot value from the package's model of the core. The loops' feed-forward
and modulation tables are in __metadata__ ("tables"); the core's buffers are left out. Run it after regenerating the IP
for a new core:

    make ip && python gen_regmap.py
"""

import argparse
import json
import re
from dataclasses import asdict
from pathlib import Path

from uspas_llrf_core.model.llrf_core import LLRFCore, dsp_config

HERE = Path(__file__).resolve().parent
FF_LENGTH_ADDR = 0x100000  # byte address of the wrapper's register, above the core's 1 MiB window
LOOP_TABLE = re.compile(r"loop\d_(amp|phs)_(ff|mod)")
SNAP_WORDS = 16  # the dsp status bank that a read of its slot 0 snapshots (lb_rd_mux window, 4 address bits)


def boot_config():
    """The model's configuration for llrf_mts_5g: the USPAS one at a 4 ns DSP clock, all loops on receive channel 0."""
    config = dict(dsp_config["USPAS"])
    config["DSP_CLK_CYCLE"] = 4.0
    config["PRL_ADC_CHAN"] = config["LOOP0_ADC_CHAN"] = config["LOOP1_ADC_CHAN"] = 0
    return config


def snapshot_addr(ip_dir):
    """Word address of the dsp status bank's slot 0, from the generated register-map package."""
    text = (ip_dir / "gen" / "llrf_shell_regmap_pkg.sv").read_text()
    m = re.search(r"MAP_DSP_STATUS_ADDR\s*=\s*\d+'h([0-9a-fA-F]+)", text)
    assert m, "MAP_DSP_STATUS_ADDR not found"
    return int(m.group(1), 16)


def regmap(ip_dir):
    shell = json.loads((ip_dir / "gen" / "llrf_shell.json").read_text())
    meta = shell.pop("__metadata__")
    config = boot_config()
    boot = {k: int(v) for k, v in asdict(LLRFCore(config).init_regs).items()}
    snap = snapshot_addr(ip_dir)
    # the gen command names this repository's bedrock by its absolute path: keep the description free of it
    meta["command"] = re.sub(r"--bedrock \S+", "--bedrock bedrock", meta["command"])

    out = {
        "__metadata__": {
            "generator": "designs/ip/axil_llrf_core/gen_regmap.py",
            "core": {k: meta[k] for k in ("command", "version", "design", "design_sha256") if k in meta},
            "boot_config": config,
            "snapshot": {"register": None, "words": SNAP_WORDS},
            "tables": {},
        }
    }
    for name, reg in sorted(shell.items(), key=lambda kv: kv[1]["base_addr"]):
        if reg.get("addr_width", 0):
            if LOOP_TABLE.fullmatch(name):
                out["__metadata__"]["tables"][name] = {
                    "address_offset": 4 * reg["base_addr"],
                    "depth": 1 << reg["addr_width"],
                    "description": reg["description"],
                    "width": reg["data_width"],
                    "signed": reg["sign"] == "signed",
                }
            continue  # a buffer or table, not a register
        addr = reg["base_addr"]
        writable = "w" in reg["access"]
        entry = {
            "address_offset": 4 * addr,
            "size": 32,
            "access": "read-write" if writable else "read-only",
            "description": reg.get("description") or name,
            "width": reg["data_width"],
            "signed": reg.get("sign") == "signed",
        }
        if writable:
            entry["boot"] = boot.get(name, 0)
        if snap <= addr < snap + SNAP_WORDS:
            entry["snapshot"] = True
            if addr == snap:
                out["__metadata__"]["snapshot"]["register"] = name
        out[name] = entry
    assert out["__metadata__"]["snapshot"]["register"], f"no register at the snapshot address {snap:#x}"
    unknown = set(boot) - set(out)
    assert not unknown, f"boot values for registers not in the map: {sorted(unknown)}"
    out["ff_length"] = {
        "address_offset": FF_LENGTH_ADDR,
        "size": 32,
        "access": "read-write",
        "description": "rows the feed-forward table plays after a trigger (axil_llrf_core)",
        "width": 16,
        "signed": False,
        "boot": 0,
    }
    out["dac_src"] = {
        "address_offset": FF_LENGTH_ADDR + 4,
        "size": 32,
        "access": "read-write",
        "description": "per DAC, 2 bits: the drive added to its waveform (0 none, 1 drive 0, 2 drive 1)",
        "width": 16,
        "signed": False,
        "boot": 0,
    }
    out["sync_ctrl"] = {
        "address_offset": FF_LENGTH_ADDR + 8,
        "size": 32,
        "access": "read-write",
        "description": "bit 2: cw_apply, bit 3: capture_arm; a 0 to 1 write pulses it (all wave_gens, all captures)",
        "width": 4,
        "signed": False,
        "boot": 0,
    }
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    parser.add_argument("--ip", type=Path, default=HERE / "ip", help="the generated IP (default: %(default)s)")
    parser.add_argument(
        "-o", "--output", type=Path, default=HERE.parent / "rtl" / "axil_llrf_core.json", help="(default: %(default)s)"
    )
    args = parser.parse_args()
    out = regmap(args.ip)
    args.output.write_text(json.dumps(out, indent=2) + "\n")
    print(f"{args.output}: {len(out) - 1} registers")


if __name__ == "__main__":
    main()
