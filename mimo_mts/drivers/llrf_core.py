import json
from pathlib import Path
from typing import Any

from pynq import DefaultIP

from mimo_mts.drivers.rf_control import CORDIC_GAIN

# The core's drive and receive paths are 18-bit; the block design's streams are 16-bit (2 bits dropped).
CORE_SHIFT = 2


class LlrfCore(DefaultIP):
    """
    axil_llrf_core: the LLRF block of als_llrf_core_mts, built on llrf_core_ip from uspas_llrf (plan step 19e).

    Its register description, designs/ip/rtl/axil_llrf_core.json, is written by designs/ip/axil_llrf_core/gen_regmap.py
    from the generated IP. Registers narrower than 32 bits are masked on write and sign-extended on read where signed:
    use read_reg()/write_reg() (or read_registers()) rather than register_map for those. The dsp status words (the
    registers marked "snapshot") read a snapshot that a read of the bank's slot 0 takes: read_registers() and
    read_status() take it first.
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
