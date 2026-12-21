"""axil_llrf_core: the LLRF block of als_llrf_mts on llrf_core_ip from uspas_llrf (plan step 19e).

The receive channel's I and Q streams carry 2 samples a beat (s0_axis, s1_axis), the drive stream 2 I/Q pairs,
interleaved (m_axis), as the block design sets axil_llrf. One clock, 250 MHz, for the bus and the DSP. The core's
register map comes from the IP's JSON, register access and expected values from the uspas_llrf_core package (its
AXI4-Lite master and its model of the core). The shell register (ff_length) sits above the core's 1 MB window.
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
SAMP_DW, SAMP_IN, SAMP_OUT = 16, 2, 4
SHIFT = 2  # the core's 18-bit baseband to and from the streams' 16-bit samples
FF_LENGTH = 1 << 18  # word address of the shell's ff_length register (byte 0x100000)
DAC_SRC = FF_LENGTH + 1  # and its dac_src register (byte 0x100004)
SYNC_CTRL = FF_LENGTH + 2  # and sync_ctrl (byte 0x100008)
N_DAC = 8
WAVE_TRIG_EXT, WAVE_TRIG_SOFT, WAVE_TRIG_EVR = 1, 2, 3


def to_signed(v, width):
    return v - (1 << width) if v >> (width - 1) else v


def unpack(word, n, width=SAMP_DW):
    return [to_signed((word >> (width * k)) & ((1 << width) - 1), width) for k in range(n)]


def pack(samples, width=SAMP_DW):
    return sum((s & ((1 << width) - 1)) << (width * k) for k, s in enumerate(samples))


class TB:
    def __init__(self, dut, pulse_mode=0):
        self.dut = dut
        config = dict(dsp_config["USPAS"])
        config["DRV0_PULSE_MODE"] = config["DRV1_PULSE_MODE"] = pulse_mode
        config["LOOP0_ADC_CHAN"] = config["LOOP1_ADC_CHAN"] = 0  # the one receive channel
        self.llrf = LLRFCore(config)
        self.lb = AxiLiteAppMaster(
            dut, dut.clk, dut.s_axi_aresetn, regmap_json_path=str(IP_DIR / "gen" / "llrf_shell.json")
        )
        # now, not at the next write: the previous test left the bus out of reset, and
        # AxiLiteAppMaster waits only while it sees aresetn low
        dut.s_axi_aresetn.set(Immediate(0))
        for name, value in (("ext_trigger_in", 0), ("evr_trigger_in", 0), ("rf_permit_in", 1), ("m_axis_tready", 1)):
            getattr(dut, name).value = value
        self.rx(0)
        cocotb.start_soon(Clock(dut.clk, 4, unit="ns").start())
        cocotb.start_soon(self.release_reset())

    async def release_reset(self):
        await ClockCycles(self.dut.clk, 10)
        self.dut.s_axi_aresetn.value = 1

    def rx(self, value):
        """The receive channel, I and Q streams: every sample of a beat value
        (18-bit baseband, as the core sees it after the averager)."""
        i, q = (int(np.clip(round(x), -(1 << 17), (1 << 17) - 1)) >> SHIFT for x in (value.real, value.imag))
        self.dut.s0_axis_tdata.value = pack([i] * SAMP_IN)
        self.dut.s1_axis_tdata.value = pack([q] * SAMP_IN)
        self.dut.s0_axis_tvalid.value = self.dut.s1_axis_tvalid.value = 1

    def drive(self, n=0):
        """The last beat of drive n as 18-bit baseband: its pairs' mean. Drive 1 is not a port of the wrapper: it is
        read inside the core."""
        if n == 0:
            valid, data = self.dut.m_axis_tvalid, self.dut.m_axis_tdata
        else:
            valid, data = self.dut.core.m_axis_drive1_tvalid, self.dut.core.m_axis_drive1_tdata
        assert valid.value == 1
        s = unpack(data.value.to_unsigned(), SAMP_OUT)
        return complex(np.mean(s[0::2]), np.mean(s[1::2])) * (1 << SHIFT)

    async def loopback(self):
        """The drive into the receive channel, a beat for a beat."""
        while True:
            await RisingEdge(self.dut.clk)
            s = unpack(self.dut.m_axis_tdata.value.to_unsigned(), SAMP_OUT)
            self.dut.s0_axis_tdata.value = pack(s[0::2])
            self.dut.s1_axis_tdata.value = pack(s[1::2])

    async def write_init_regs(self):
        for name, val in asdict(self.llrf.init_regs).items():
            await self.lb.write_reg(name, val)
        await self.lb.write_reg("dsp_reset", 1)
        await self.lb.write_reg("dsp_reset", 0)
        await self.lb.write_reg("soft_drive0_enable", 1)

    async def verify_init_regs(self):
        for name, val in asdict(self.llrf.init_regs).items():
            r = await self.lb.read_reg(name)
            assert r == val, f"{name}: wrote {val}, read {r}"

    async def read_status(self, *names):
        """dsp status words: a read of slot 0 (evr_live_ts_lo) snapshots the bank, the others read the snapshot."""
        await self.lb.read_reg("evr_live_ts_lo")
        return [await self.lb.read_reg(n) for n in names]

    async def read_mon(self, chan=0):
        amp = await self.lb.read_reg("mon_amp", chan)
        phs = await self.lb.read_reg("mon_phs", chan)
        return amp * np.exp(1j * self.llrf.decode_phase(phs, width=17, deg=False)) / self.llrf.inlk_gain

    async def open_loop(self, amp=None, phs=None, loop=0):
        amp = 0.8 * self.llrf.max_input if amp is None else amp
        phs = random.uniform(-180, 180) if phs is None else phs
        regs = self.llrf.init_regs
        amp_setp, phs_setp = self.llrf.calc_open_loop_setp(amp, phs)
        setattr(regs, f"loop{loop}_amp_setpoint", amp_setp)
        setattr(regs, f"loop{loop}_phs_setpoint", phs_setp)
        await self.write_init_regs()
        return amp * np.exp(1j * np.deg2rad(phs))

    async def record(self, n):
        """n clocks of (trigger_out, pulse_enable_out, drive nonzero)."""
        rec = []
        for _ in range(n):
            await RisingEdge(self.dut.clk)
            rec.append(
                (
                    int(self.dut.trigger_out.value),
                    int(self.dut.pulse_enable_out.value),
                    int(self.dut.m_axis_tdata.value.to_unsigned() != 0),
                )
            )
        return np.array(rec)


def check(name, meas, exp, amp_tol=0.01, phs_tol_deg=1.0):
    d_amp = abs(abs(meas) - abs(exp)) / abs(exp)
    d_phs = abs(np.rad2deg(np.angle(meas / exp)))
    cocotb.log.info(
        f"{name}: {abs(meas):9.1f} at {np.angle(meas, deg=True):7.2f} deg, "
        f"expected {abs(exp):9.1f} at {np.angle(exp, deg=True):7.2f} deg"
    )
    assert d_amp < amp_tol and d_phs < phs_tol_deg, f"{name}: off by {d_amp:.2%}, {d_phs:.2f} deg"


def runs(x):
    """(start, length) of each run of ones in x."""
    d = np.diff(np.concatenate(([0], x, [0])))
    starts, ends = np.flatnonzero(d == 1), np.flatnonzero(d == -1)
    return list(zip(starts.tolist(), (ends - starts).tolist(), strict=True))


@cocotb.test(timeout_time=300, timeout_unit="us")
async def test_registers(dut):
    """The model's boot-time registers written and read back through the bus split, and the shell's ff_length
    between them, which drives pulse_length."""
    tb = TB(dut)
    await tb.write_init_regs()
    await tb.lb.write(FF_LENGTH, 0xABCD_1234)
    assert await tb.lb.read(FF_LENGTH) == 0x1234
    assert dut.pulse_length.value == 0x1234
    assert await tb.lb.read(FF_LENGTH + 2) == 0
    await tb.verify_init_regs()
    # the core's word 0 is not the shell's
    await tb.lb.write_reg("trigger_delay", 0x55)
    assert await tb.lb.read(FF_LENGTH) == 0x1234
    assert await tb.lb.read_reg("trigger_delay") == 0x55
    # back-to-back alternating writes and reads, both started before the first completes
    vals = [random.getrandbits(16) for _ in range(4)]
    for k, v in enumerate(vals):
        await tb.lb.write(FF_LENGTH, v)
        await tb.lb.write_reg("trigger_delay", v ^ 0xFFFF)
        assert await tb.lb.read(FF_LENGTH) == v, k
        assert await tb.lb.read_reg("trigger_delay") == v ^ 0xFFFF, k
    rd = [cocotb.start_soon(tb.lb.read(FF_LENGTH)), cocotb.start_soon(tb.lb.read_reg("trigger_delay"))]
    assert [await r for r in rd] == [vals[-1], vals[-1] ^ 0xFFFF]


@cocotb.test(timeout_time=300, timeout_unit="us")
async def test_dac_src(dut):
    """dac_src: 2 bits per DAC, 0 at reset, independent of ff_length, the width of N_DAC DACs."""
    tb = TB(dut)
    await tb.write_init_regs()
    assert await tb.lb.read(DAC_SRC) == 0
    assert dut.dac_src.value == 0
    pattern = sum(src << (2 * n) for n, src in enumerate([1, 2, 0, 1, 2, 2, 1, 0]))
    await tb.lb.write(DAC_SRC, 0xFFFF_0000 | pattern)  # bits above the 2 * N_DAC fields are dropped
    assert await tb.lb.read(DAC_SRC) == pattern
    assert dut.dac_src.value == pattern
    await tb.lb.write(FF_LENGTH, 0x1234)
    assert await tb.lb.read(DAC_SRC) == pattern
    assert await tb.lb.read(FF_LENGTH) == 0x1234
    assert dut.dac_src.value.to_unsigned() >> (2 * N_DAC) == 0


@cocotb.test(timeout_time=300, timeout_unit="us")
async def test_sync_ctrl(dut):
    """sync_ctrl: a 0 to 1 write of bit 2 / bit 3 pulses cw_apply / capture_arm for one clock; the bits read back."""
    tb = TB(dut)
    await tb.write_init_regs()
    assert await tb.lb.read(SYNC_CTRL) == 0
    seen = {"cw_apply": 0, "capture_arm": 0}

    async def watch():
        while True:
            await RisingEdge(dut.clk)
            for k in seen:
                seen[k] += int(getattr(dut, k).value)

    cocotb.start_soon(watch())
    await tb.lb.write(SYNC_CTRL, 0xFFFF_FFFC)  # only bits 3:2 exist
    await ClockCycles(dut.clk, 10)
    assert seen == {"cw_apply": 1, "capture_arm": 1}
    assert await tb.lb.read(SYNC_CTRL) == 0b1100
    await tb.lb.write(SYNC_CTRL, 0b1100)  # still high: no new pulse
    await ClockCycles(dut.clk, 10)
    assert seen == {"cw_apply": 1, "capture_arm": 1}
    await tb.lb.write(SYNC_CTRL, 0b0100)
    await tb.lb.write(SYNC_CTRL, 0b1100)
    await ClockCycles(dut.clk, 10)
    assert seen == {"cw_apply": 1, "capture_arm": 2}
    await tb.lb.write(SYNC_CTRL, 0)


@cocotb.test(timeout_time=300, timeout_unit="us")
async def test_open_loop(dut):
    """loop0's setpoints straight to the drive stream."""
    tb = TB(dut)
    exp = await tb.open_loop()
    await tb.verify_init_regs()
    await ClockCycles(dut.clk, 200)
    check("drive", tb.drive(), exp)


@cocotb.test(timeout_time=600, timeout_unit="us")
async def test_close_loop(dut):
    """The drive looped back into the receive channel; loop0 closed on it brings the channel to its setpoint, read
    from the interlock monitor."""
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
    await ClockCycles(dut.clk, 4000)
    exp = amp * np.exp(1j * np.deg2rad(phs))
    check("rx0 (interlock monitor)", await tb.read_mon(0), exp)
    check("drive", tb.drive(), exp)


@cocotb.test(timeout_time=300, timeout_unit="us")
async def test_permits(dut):
    """The drive and rf_permit_out follow rf_permit_in, soft_drive0_enable and ext_permit_bypass."""
    tb = TB(dut)
    exp = await tb.open_loop()
    await ClockCycles(dut.clk, 200)
    check("drive, permitted", tb.drive(), exp)
    assert dut.rf_permit_out.value == 1

    async def expect(on, what):
        await ClockCycles(dut.clk, 50)
        assert dut.rf_permit_out.value == on, f"{what}: rf_permit_out {dut.rf_permit_out.value}"
        if on:
            check(f"drive, {what}", tb.drive(), exp)
        else:
            assert tb.drive() == 0, f"{what}: drive {tb.drive()}"

    dut.rf_permit_in.value = 0
    await expect(0, "rf_permit_in low")
    assert await tb.read_status("drive_permit_in", "drive_permit_out", "drv0_enable_out") == [0, 0, 0]
    await tb.lb.write_reg("ext_permit_bypass", 1)
    await expect(1, "rf_permit_in low, bypassed")
    await tb.lb.write_reg("ext_permit_bypass", 0)
    await expect(0, "rf_permit_in low, bypass off")
    dut.rf_permit_in.value = 1
    await expect(1, "rf_permit_in high")
    assert await tb.read_status("drive_permit_in", "drive_permit_out", "drv0_enable_out") == [1, 1, 1]
    await tb.lb.write_reg("soft_drive0_enable", 0)
    await expect(0, "soft_drive0_enable off")
    assert await tb.read_status("drive_permit_out", "drv0_enable_out") == [1, 0]
    await tb.lb.write_reg("soft_drive0_enable", 1)
    await expect(1, "soft_drive0_enable on")


@cocotb.test(timeout_time=300, timeout_unit="us")
async def test_soft_drive_enables(dut):
    """Each loop's drive is gated by its own soft_driveN_enable (drive_arm is tied high); loop 1's drive is unused
    by the block design but checked inside the core."""
    tb = TB(dut)
    exp0 = await tb.open_loop(phs=30.0)
    exp1 = await tb.open_loop(amp=0.5 * tb.llrf.max_input, phs=-60.0, loop=1)
    await tb.lb.write_reg("soft_drive1_enable", 1)

    async def expect(on0, on1, what):
        await ClockCycles(dut.clk, 50)
        for n, on, exp in ((0, on0, exp0), (1, on1, exp1)):
            if on:
                check(f"drive{n}, {what}", tb.drive(n), exp)
            else:
                assert tb.drive(n) == 0, f"{what}: drive{n} {tb.drive(n)}"
        assert dut.rf_permit_out.value == on0, f"{what}: rf_permit_out {dut.rf_permit_out.value}"

    await expect(1, 1, "both on")
    for en0, en1 in ((1, 0), (0, 0), (0, 1), (1, 1)):
        await tb.lb.write_reg("soft_drive0_enable", en0)
        await tb.lb.write_reg("soft_drive1_enable", en1)
        what = f"soft_drive0_enable {en0}, soft_drive1_enable {en1}"
        await expect(en0, en1, what)
        assert await tb.read_status("drv0_enable_out", "drv1_enable_out") == [en0, en1], what
    dut.rf_permit_in.value = 0
    await expect(0, 0, "rf_permit_in low")
    assert await tb.read_status("drv0_enable_out", "drv1_enable_out") == [0, 0]


@cocotb.test(timeout_time=300, timeout_unit="us")
async def test_triggers(dut):
    """Each trigger source gives one trigger_out after trigger_delay; trig_count counts them."""
    tb = TB(dut)
    await tb.open_loop()
    delay = 7
    await tb.lb.write_reg("trigger_delay", delay)
    n_trig = 0

    async def fire(sel, what, start):
        nonlocal n_trig
        await tb.lb.write_reg("wave_trig_sel", sel)
        await ClockCycles(dut.clk, 20)
        task = cocotb.start_soon(tb.record(200))
        await RisingEdge(dut.clk)
        await start()
        rec = await task
        r = runs(rec[:, 0])
        cocotb.log.info(f"{what}: trigger_out runs {r}")
        assert len(r) == 1 and r[0][1] == 1, f"{what}: trigger_out {r}"
        n_trig += 1
        return r[0][0]

    async def ext():
        dut.ext_trigger_in.value = 1
        await ClockCycles(dut.clk, 30)
        dut.ext_trigger_in.value = 0

    async def evr():
        dut.evr_trigger_in.value = 1
        await RisingEdge(dut.clk)
        dut.evr_trigger_in.value = 0

    async def soft():
        await tb.lb.write_reg("soft_trigger", 1)
        await tb.lb.write_reg("soft_trigger", 0)

    t_ext = await fire(WAVE_TRIG_EXT, "ext", ext)
    t_evr = await fire(WAVE_TRIG_EVR, "evr", evr)
    await fire(WAVE_TRIG_SOFT, "soft", soft)
    assert t_evr >= delay and t_ext >= delay, (t_ext, t_evr)
    await ClockCycles(dut.clk, 20)
    (count,) = await tb.read_status("trig_count")
    assert count == n_trig, f"trig_count {count}, {n_trig} triggers"


@cocotb.test(timeout_time=300, timeout_unit="us")
async def test_pulse(dut):
    """Pulse mode: pulse_enable_out is on for loop0_pulse_high_len clocks, loop0_pulse_start clocks (and the
    trigger's pipeline) after trigger_out; the drive with it, one beat longer for the interpolator's ramp; off
    outside the pulse."""
    tb = TB(dut, pulse_mode=1)
    start, length = 12, 40
    regs = tb.llrf.init_regs
    regs.loop0_pulse_start, regs.loop0_pulse_high_len = start, length
    exp = await tb.open_loop()
    await tb.lb.write_reg("wave_trig_sel", WAVE_TRIG_EVR)
    await tb.lb.write_reg("trigger_delay", 0)
    await ClockCycles(dut.clk, 50)
    assert tb.drive() == 0, "drive outside the pulse"
    task = cocotb.start_soon(tb.record(300))
    await RisingEdge(dut.clk)
    dut.evr_trigger_in.value = 1
    await RisingEdge(dut.clk)
    dut.evr_trigger_in.value = 0
    rec = await task
    trig, pulse, drv = (runs(rec[:, k]) for k in range(3))
    cocotb.log.info(f"trigger_out {trig}, pulse_enable_out {pulse}, drive {drv}")
    assert len(trig) == 1 and len(pulse) == 1 and len(drv) == 1
    assert pulse[0][1] == length and drv[0][1] == length + 1, (pulse, drv)
    assert pulse[0][0] - trig[0][0] == start + 2, (trig, pulse)
    assert drv[0][0] - pulse[0][0] == 1, (pulse, drv)
    # amplitude inside the pulse
    await tb.lb.write_reg("drv0_pulse_mode", 0)
    await ClockCycles(dut.clk, 50)
    check("drive, CW", tb.drive(), exp)
