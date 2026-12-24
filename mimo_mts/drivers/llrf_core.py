import json
from pathlib import Path
from typing import Any

import numpy as np
from pynq import DefaultIP

from mimo_mts.drivers.rf_control import CORDIC_GAIN

# sync_ctrl bits (the positions of axil_rf_control's dac_enable): a 0 to 1 write pulses the output for one clock
SYNC_CW_APPLY = 1 << 2
SYNC_CAPTURE_ARM = 1 << 3

# The core's drive and receive paths are 18-bit; the block design's streams are 16-bit (2 bits dropped).
CORE_SHIFT = 2


class LlrfCore(DefaultIP):
    """
    axil_llrf_core: the LLRF block of llrf_mts_5g, built on llrf_core_ip from uspas_llrf.

    Its register description, designs/ip/rtl/axil_llrf_core.json, is written by designs/ip/axil_llrf_core/gen_regmap.py
    from the generated IP. Registers narrower than 32 bits are masked on write and sign-extended on read where signed:
    use read_reg()/write_reg() (or read_registers()) rather than register_map for those. The dsp status words (the
    registers marked "snapshot") read a snapshot that a read of the bank's slot 0 takes: read_registers() and
    read_status() take it first. The loops' feed-forward and modulation tables (self.tables: loop0_amp_ff, ...) are read
    and written with read_table() and write_table().
    """

    bindto = ["xilinx.com:module_ref:axil_llrf_core:1.0"]
    register_map: Any  # built at runtime by PYNQ from axil_llrf_core.json

    def __init__(self, description):
        json_path = Path(__file__).resolve().parent.parent.parent / "designs" / "ip" / "rtl" / "axil_llrf_core.json"
        regs = json.loads(json_path.read_text())
        self.regmap_info = regs.pop("__metadata__")
        self.regs = regs
        description["registers"] = regs
        super().__init__(description)
        self.snapshot_reg = self.regmap_info["snapshot"]["register"]
        self.tables = self.regmap_info["tables"]

    @property
    def tx_gain(self):
        """DAC counts per unit of an open loop's amplitude setpoint: the loop's output CORDIC, then 18 to 16 bits."""
        return CORDIC_GAIN / (1 << CORE_SHIFT)

    @property
    def rx_gain(self):
        """Units of a closed loop's amplitude setpoint per ADC count: 16 to 18 bits, then the measuring CORDIC."""
        return CORDIC_GAIN * (1 << CORE_SHIFT)

    def read_reg(self, name):
        reg = self.regs[name]
        value = self.read(reg["address_offset"]) & ((1 << reg["width"]) - 1)
        if reg["signed"] and value >> (reg["width"] - 1):
            value -= 1 << reg["width"]
        return value

    def write_reg(self, name, value):
        reg = self.regs[name]
        assert reg["access"] != "read-only", f"{name} is read-only"
        value = int(value)
        lo = -(1 << (reg["width"] - 1)) if reg["signed"] else 0
        hi = (1 << (reg["width"] - (1 if reg["signed"] else 0))) - 1
        if not lo <= value <= hi:
            raise ValueError(f"{name}: {value} out of range [{lo}, {hi}]")
        self.write(reg["address_offset"], value & ((1 << reg["width"]) - 1))

    def read_table(self, name):
        """All entries of a loop's table (loopN_amp_ff, loopN_phs_ff, loopN_amp_mod, loopN_phs_mod), raw."""
        table = self.tables[name]
        base, width = table["address_offset"], table["width"]
        raw = np.array([self.read(base + 4 * k) for k in range(table["depth"])], dtype=np.int64)
        raw &= (1 << width) - 1
        return np.where(raw >> (width - 1), raw - (1 << width), raw) if table["signed"] else raw

    def write_table(self, name, values):
        """
        Write a loop's table from raw values, one per entry from entry 0; the entries after the last value become 0.
        Pulses that play during the write use a mix of the old and new entries.
        """
        table = self.tables[name]
        base, depth, width = table["address_offset"], table["depth"], table["width"]
        values = np.asarray(values, dtype=np.int64)
        lo = -(1 << (width - 1)) if table["signed"] else 0
        hi = (1 << (width - (1 if table["signed"] else 0))) - 1
        if values.ndim != 1 or values.size > depth:
            raise ValueError(f"{name}: at most {depth} values in one dimension, got shape {values.shape}")
        if values.size and not (lo <= values.min() and values.max() <= hi):
            raise ValueError(f"{name}: values out of range [{lo}, {hi}]")
        words = np.pad(values, (0, depth - values.size)) & ((1 << width) - 1)
        for k, word in enumerate(words.tolist()):
            self.write(base + 4 * k, word)

    def dac_source(self, dac):
        """The drive that a DAC adds to its waveform: 0 none, 1 drive 0, 2 drive 1."""
        return (self.read_reg("dac_src") >> (2 * dac)) & 3

    def set_dac_source(self, dac, source):
        """Choose the drive that a DAC adds to its waveform (0 none, 1 drive 0, 2 drive 1); other DACs keep theirs."""
        if source not in (0, 1, 2):
            raise ValueError(f"DAC source {source}: 0 (none), 1 (drive 0) or 2 (drive 1)")
        reg = self.read_reg("dac_src") & ~(3 << (2 * dac))
        self.write_reg("dac_src", reg | (source << (2 * dac)))

    def pulse_sync(self, bits):
        """One-clock pulses of the sync_ctrl strobes in bits (SYNC_CW_APPLY, SYNC_CAPTURE_ARM), on the same clock."""
        self.write_reg("sync_ctrl", 0)
        self.write_reg("sync_ctrl", bits)
        self.write_reg("sync_ctrl", 0)

    def pulse_capture_arm(self):
        """Arm every axi_wave_cap on the same clock (one-shot captures start on the next trigger)."""
        self.pulse_sync(SYNC_CAPTURE_ARM)

    def pulse_cw_apply(self):
        """Make the staged mode and CW value of every axil_wave_gen active on the same clock."""
        self.pulse_sync(SYNC_CW_APPLY)

    def snapshot(self):
        """Take a snapshot of the dsp status bank; reads of its other registers return it."""
        self.read(self.regs[self.snapshot_reg]["address_offset"])

    def read_status(self, *names):
        """The named snapshot registers (all of them if none are named), from one snapshot."""
        self.snapshot()
        names = names or [n for n, r in self.regs.items() if r.get("snapshot")]
        return {n: self.read_reg(n) for n in names}

    def read_registers(self):
        """Every register, the status ones from one snapshot."""
        self.snapshot()
        return {name: self.read_reg(name) for name in self.regs}

    def boot(self):
        """Write the boot value of every writable register (from the model of the core), then pulse dsp_reset."""
        for name, reg in self.regs.items():
            if "boot" in reg and name != "dsp_reset":
                self.write_reg(name, reg["boot"])
        self.write_reg("dsp_reset", 1)
        self.write_reg("dsp_reset", 0)
