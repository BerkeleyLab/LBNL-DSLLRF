import logging
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, RisingEdge, with_timeout
from cocotbext.axi import AxiStreamBus, AxiStreamSink, AxiStreamSource

SAMP_DW = 16
LO, HI = -(2 ** (SAMP_DW - 1)), 2 ** (SAMP_DW - 1) - 1
MASK = 2**SAMP_DW - 1  # the sink returns unsigned words


class SelTB:
    def __init__(self, dut):
        dut._log.setLevel(logging.WARNING)
        self.dut = dut
        self.n = dut.SAMP_NUM.value.to_unsigned()
        kw = {"reset_active_level": False, "byte_size": SAMP_DW}
        clk, rst = dut.axis_aclk, dut.axis_aresetn
        self.src = {
            name: AxiStreamSource(AxiStreamBus.from_prefix(dut, f"s_{name}_axis"), clk, rst, **kw)
            for name in ("wave", "drv0", "drv1")
        }
        self.sink = AxiStreamSink(AxiStreamBus.from_prefix(dut, "m_axis"), clk, rst, **kw)
        cocotb.start_soon(Clock(clk, 4, unit="ns").start())

    async def reset(self):
        self.dut.src.value = 0
        for v in [1, 0, 1]:
            self.dut.axis_aresetn.value = v
            await RisingEdge(self.dut.axis_aclk)

    def samples(self, count, span=2**14):
        return [random.randint(-span, span) for _ in range(count * self.n)]

    async def run(self, src, wave, d0, d1):
        """Send the three streams with the select set, return the output samples."""
        self.dut.src.value = src
        await self.src["wave"].write(wave)
        await self.src["drv0"].write(d0)
        await self.src["drv1"].write(d1)
        # a stream the source never reads when unselected is still consumed (tready high)
        frames = []
        while sum(len(f.tdata) for f in frames) < len(wave):
            frames.append(await self.sink.recv())
        return [s for f in frames for s in f.tdata]


def clip(x):
    return max(LO, min(HI, x)) & MASK


@cocotb.test()
async def test_select(dut):
    """src 0 and 3: wave only; 1: wave + drive 0; 2: wave + drive 1."""
    tb = SelTB(dut)
    await tb.reset()
    random.seed(1)
    for src, pick in ((0, None), (1, "d0"), (2, "d1"), (3, None)):
        wave, d0, d1 = tb.samples(32), tb.samples(32), tb.samples(32)
        out = await tb.run(src, wave, d0, d1)
        ref = {"d0": d0, "d1": d1}.get(pick, [0] * len(wave))
        exp = [clip(w + d) for w, d in zip(wave, ref, strict=True)]
        assert out == exp, f"src {src}: {out[:6]} vs {exp[:6]} (wave {wave[:6]})"


@cocotb.test()
async def test_saturate(dut):
    """The sum saturates at the 16-bit limits, both ways."""
    tb = SelTB(dut)
    await tb.reset()
    n = tb.n
    out = await tb.run(1, [HI, LO] * n, [100, -100] * n, [0] * 2 * n)
    assert out == [clip(HI), clip(LO)] * n
    out = await tb.run(2, [30000, -30000] * n, [0] * 2 * n, [-30000, 30000] * n)
    assert out == [0] * (2 * n)


@cocotb.test()
async def test_unselected_does_not_stall(dut):
    """An unselected drive is consumed, so the output keeps flowing without it being valid."""
    tb = SelTB(dut)
    await tb.reset()
    dut.src.value = 0
    wave = tb.samples(16)
    await tb.src["wave"].write(wave)
    out = []
    while len(out) < len(wave):
        out += (await tb.sink.recv()).tdata
    assert out == [w & MASK for w in wave]


@cocotb.test()
async def test_drive_without_wave(dut):
    """The selected drive reaches the output with no waveform beat (wave_gen idle between playbacks): true CW."""
    tb = SelTB(dut)
    await tb.reset()
    random.seed(2)
    for src, name in ((1, "drv0"), (2, "drv1")):
        dut.src.value = src
        drv = tb.samples(16)
        await tb.src[name].write(drv)
        out = []
        while len(out) < len(drv):
            out += (await with_timeout(tb.sink.recv(), 400, "ns")).tdata  # fails, not hangs, if the drive is held
        assert out == [d & MASK for d in drv], f"src {src}"


@cocotb.test()
async def test_unselected_drive_alone_is_silent(dut):
    """With no drive selected and no waveform beat, nothing comes out (the DAC's axis_idle_zero outputs zeros)."""
    tb = SelTB(dut)
    await tb.reset()
    dut.src.value = 0
    await tb.src["drv0"].write(tb.samples(16))
    await tb.src["drv1"].write(tb.samples(16))
    await ClockCycles(dut.axis_aclk, 40)
    assert tb.sink.empty(), "output without a waveform or a selected drive"
