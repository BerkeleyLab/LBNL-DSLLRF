"""llrf_core from uspas_llrf (`uspas-llrf-core gen`: AXI4-Lite, AXI-Stream,
one receive channel) where llrf_dsp sits: a trial (uspas_llrf plan step 21a),
not part of a design.

The receive channel's I and Q streams carry 16 samples a beat, as s0_axis and
s1_axis of llrf_dsp; the drive streams 8 I/Q pairs a beat, interleaved, as its
m_axis. dsp_clk runs at 250 MHz. The register map comes from the IP's JSON,
the register access and the expected values from the uspas_llrf_core package
(its AXI4-Lite master and its model of the core).
"""

import random
from dataclasses import asdict
from pathlib import Path

import cocotb
import numpy as np
from cocotb.clock import Clock
from cocotb.handle import Immediate
from cocotb.triggers import ClockCycles, RisingEdge
from uspas_llrf_core.model.llrf_core import LLRFCore
from uspas_llrf_core.tb.axil_master import AxiLiteAppMaster
from uspas_llrf_core.utils import dsp_config

IP_DIR = Path(__file__).resolve().parent / "ip"
SAMP_DW, SAMP_IN, SAMP_OUT = 16, 16, 16
SHIFT = 2  # the core's 18-bit baseband to and from the streams' 16-bit samples


def to_signed(v, width):
    return v - (1 << width) if v >> (width - 1) else v


def unpack(word, n, width=SAMP_DW):
    return [to_signed((word >> (width * k)) & ((1 << width) - 1), width) for k in range(n)]


def pack(samples, width=SAMP_DW):
    return sum((s & ((1 << width) - 1)) << (width * k) for k, s in enumerate(samples))


class TB:
    def __init__(self, dut):
        self.dut = dut
        config = dict(dsp_config["USPAS"])
        config["DRV0_PULSE_MODE"] = config["DRV1_PULSE_MODE"] = 0  # CW
        config["LOOP0_ADC_CHAN"] = config["LOOP1_ADC_CHAN"] = 0  # the one receive channel
        self.llrf = LLRFCore(config)
        self.lb = AxiLiteAppMaster(
            dut, dut.lb_clk, dut.s_axi_aresetn, regmap_json_path=str(IP_DIR / "gen" / "llrf_shell.json")
        )
        # now, not at the next write: the previous test left the bus out of reset, and
        # AxiLiteAppMaster waits only while it sees aresetn low
        dut.s_axi_aresetn.set(Immediate(0))
        for name, value in (
            ("ext_trigger", 0),
            ("evr_trig", 0),
            ("evr_timestamp", 0),
            ("drive_permit", 1),
            ("slow_permit", 1),
            ("arc_permit", 0b111),
            ("drive_arm", 0b11),
        ):
            getattr(dut, name).value = value
        self.rx(0)
        for n in range(2):
            getattr(dut, f"m_axis_drive{n}_tready").value = 1
        cocotb.start_soon(Clock(dut.lb_clk, 10, unit="ns").start())
        cocotb.start_soon(Clock(dut.dsp_clk, 4, unit="ns").start())
        cocotb.start_soon(self.release_reset())

    async def release_reset(self):
        await ClockCycles(self.dut.lb_clk, 10)
        self.dut.s_axi_aresetn.value = 1

    def rx(self, value):
        """The receive channel, I and Q streams: every sample of a beat value
        (18-bit baseband, as the core sees it after the averager)."""
        i, q = (int(np.clip(round(x), -(1 << 17), (1 << 17) - 1)) >> SHIFT for x in (value.real, value.imag))
        for port, v in ((self.dut.s_axis_rx0_i_tdata, i), (self.dut.s_axis_rx0_q_tdata, q)):
            port.value = pack([v] * SAMP_IN)
        self.dut.s_axis_rx0_i_tvalid.value = self.dut.s_axis_rx0_q_tvalid.value = 1

    def drive(self, n=0):
        """The last beat of drive n as 18-bit baseband: its pairs' mean."""
        assert getattr(self.dut, f"m_axis_drive{n}_tvalid").value == 1
        s = unpack(getattr(self.dut, f"m_axis_drive{n}_tdata").value.to_unsigned(), SAMP_OUT)
        return complex(np.mean(s[0::2]), np.mean(s[1::2])) * (1 << SHIFT)

    async def loopback(self):
        """drive0 into the receive channel, a beat for a beat."""
        while True:
            await RisingEdge(self.dut.dsp_clk)
            s = unpack(self.dut.m_axis_drive0_tdata.value.to_unsigned(), SAMP_OUT)
            self.dut.s_axis_rx0_i_tdata.value = pack([x for x in s[0::2] for _ in range(2)])
            self.dut.s_axis_rx0_q_tdata.value = pack([x for x in s[1::2] for _ in range(2)])

    async def write_init_regs(self):
        for name, val in asdict(self.llrf.init_regs).items():
            await self.lb.write_reg(name, val)
        await self.lb.write_reg("dsp_reset", 1)

    async def verify_init_regs(self):
        for name, val in asdict(self.llrf.init_regs).items():
            r = await self.lb.read_reg(name)
            assert r == val, f"{name}: wrote {val}, read {r}"

    async def read_mon(self, chan=0):
        amp = await self.lb.read_reg("mon_amp", chan)
        phs = await self.lb.read_reg("mon_phs", chan)
        return amp * np.exp(1j * self.llrf.decode_phase(phs, width=17, deg=False)) / self.llrf.inlk_gain


def check(name, meas, exp, amp_tol=0.01, phs_tol_deg=1.0):
    d_amp = abs(abs(meas) - abs(exp)) / abs(exp)
    d_phs = abs(np.rad2deg(np.angle(meas / exp)))
    cocotb.log.info(
        f"{name}: {abs(meas):9.1f} at {np.angle(meas, deg=True):7.2f} deg, "
        f"expected {abs(exp):9.1f} at {np.angle(exp, deg=True):7.2f} deg"
    )
    assert d_amp < amp_tol and d_phs < phs_tol_deg, f"{name}: off by {d_amp:.2%}, {d_phs:.2f} deg"


@cocotb.test(timeout_time=200, timeout_unit="us")
async def test_registers(dut):
    """The model's boot-time registers written and read back over AXI4-Lite."""
    tb = TB(dut)
    await tb.write_init_regs()
    await tb.verify_init_regs()


@cocotb.test(timeout_time=300, timeout_unit="us")
async def test_open_loop(dut):
    """loop0's setpoints straight to drive0's stream; drive1 stays at 0."""
    tb = TB(dut)
    amp, phs = 0.8 * tb.llrf.max_input, random.uniform(-180, 180)
    regs = tb.llrf.init_regs
    regs.loop0_amp_setpoint, regs.loop0_phs_setpoint = tb.llrf.calc_open_loop_setp(amp, phs)
    await tb.write_init_regs()
    await tb.verify_init_regs()
    await ClockCycles(dut.dsp_clk, 200)
    check("drive0", tb.drive(0), amp * np.exp(1j * np.deg2rad(phs)))
    assert tb.drive(1) == 0, f"drive1: {tb.drive(1)}"


@cocotb.test(timeout_time=600, timeout_unit="us")
async def test_close_loop(dut):
    """drive0 looped back into the receive channel; loop0 closed on it
    brings the channel to its setpoint, read from the interlock monitor."""
    tb = TB(dut)
    cocotb.start_soon(tb.loopback())
    amp, phs = 0.8 * tb.llrf.max_input, random.uniform(-180, 180)
    regs = tb.llrf.init_regs
    regs.loop0_amp_setpoint, regs.loop0_phs_setpoint = tb.llrf.calc_close_loop_setp(amp, phs)
    regs.loop0_Kp_amp, regs.loop0_Kp_phs, regs.loop0_Ki_amp, regs.loop0_Ki_phs = 2000, 5000, 100, 500
    await tb.write_init_regs()
    await tb.verify_init_regs()
    for name, val in (
        ("loop0_amp_reset", 1),
        ("loop0_phs_reset", 1),
        ("loop0_amp_enable", 1),
        ("loop0_phs_enable", 1),
        ("loop0_amp_reset", 0),
        ("loop0_phs_reset", 0),
    ):
        await tb.lb.write_reg(name, val)
    await ClockCycles(dut.dsp_clk, 4000)
    exp = amp * np.exp(1j * np.deg2rad(phs))
    check("rx0 (interlock monitor)", await tb.read_mon(0), exp)
    check("drive0", tb.drive(0), exp)
