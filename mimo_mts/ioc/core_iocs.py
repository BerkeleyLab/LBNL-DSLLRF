"""
IOCs of als_llrf_core_mts, the pilot of uspas_llrf's llrf_core_ip in pynq_llrf (uspas_llrf plan step 19e): the ALS
LLRF IOCs with the LLRF block's registers moved to the core's register map (designs/ip/rtl/axil_llrf_core.json).

The rf_control:* PVs are the core's registers by their names (rf_control:loop0_amp_setpoint, rf_control:wave_trig_sel,
...), and rf_control:ff_length is the feed-forward table's length. The drive is off at boot: turn it on with
rf_control:soft_drive0_enable. trigger:rate_hz sets rf_control:int_trigger_period.

The PV prefix is ALS_LLRF_<BOARD>, that of the ALS LLRF IOCs these replace (ALS_LLRF_CORE_<BOARD>, the overlay's
name, would also make the longest record names exceed EPICS's 60 characters).

Run on the board (no entry point while this is a pilot):

    sudo -E python -m mimo_mts.ioc.core_iocs lbl208
"""

import argparse
import logging

from softioc import builder

from mimo_mts.drivers.llrf_core import LlrfCore
from mimo_mts.ioc.app_iocs import AlsLlrfLBL208, AlsLlrfZCU208
from mimo_mts.ioc.base_ioc import MimoMtsIoc, desc

logger = logging.getLogger(__name__)

# wave_trig_sel values (uspas_llrf_core.model.llrf_core.WaveTrigSel)
TRIG_INT, TRIG_EXT, TRIG_SOFT, TRIG_EVR, TRIG_ALWAYS, TRIG_MIXED = range(6)

# Labels of the enum PVs (mbbo/mbbi) for registers that hold a choice; Phoebus drop-downs take their items from these
TRIG_SOURCES = ["Int", "Ext", "Soft", "EVR", "Always", "Mixed"]
MBB_FIELDS = ["ZR", "ON", "TW", "TH", "FR", "FV", "SX", "SV", "EI", "NI", "TE", "EL", "TV", "TT", "FT", "FF"]


def _mbb_states(labels):
    """mbbOut/mbbIn keyword arguments for labels 0, 1, ... (at most 16)."""
    return {f"{field}ST": label for field, label in zip(MBB_FIELDS, labels, strict=False)}


# loopN_phs_setpoint and loopN_phs_err: 2**18 per turn (the core's 18-bit phase), in open and closed loop
PHS_PER_DEG = (1 << 18) / 360
PHS_BITS = 18


def _wrap_phs(raw):
    """An 18-bit two's complement phase from any integer (a turn is 2**18)."""
    return (int(raw) + (1 << PHS_BITS - 1)) % (1 << PHS_BITS) - (1 << PHS_BITS - 1)


class CoreRegisterMap:
    """
    The IOC's llrf_register_map for the core: each attribute reads or writes the register of that name through
    LlrfCore.read_reg()/write_reg(), with the register's width and sign. MimoMtsIoc.on_update_name() writes the
    rf_control:* PVs as 32-bit two's complement; that is decoded here for the signed registers. The registers are read
    in address order, so the read of the dsp status bank's slot 0, which takes its snapshot, comes before the others.
    """

    def __init__(self, core: LlrfCore):
        object.__setattr__(self, "_core", core)

    def __getattr__(self, name):
        core = object.__getattribute__(self, "_core")
        if name not in core.regs:
            raise AttributeError(name)
        return core.read_reg(name)

    def __setattr__(self, name, value):
        if name not in self._core.regs:
            raise AttributeError(name)
        value = int(value)
        if self._core.regs[name]["signed"] and value >= 1 << 31:
            value -= 1 << 32
        if name == "sync_ctrl":  # strobes: each write pulses its bits (rf_control:sync_ctrl 4 = cw_apply, 8 = arm)
            self._core.pulse_sync(value)
            return
        self._core.write_reg(name, value)


class LlrfCoreIoc(MimoMtsIoc):
    """
    Base, before an ALS LLRF IOC class, for als_llrf_core_mts. TRIG_SEL is the boot trigger source. PULSE_LENGTH is the
    boot pulse, in cycles of the 4 ns DSP clock, of both the loop's drive and the feed-forward table (pulse_length of
    the ALS LLRF IOCs).

    Loop setpoints in counts and degrees, beside the raw registers (rf_control:loopN_*), for N = 0, 1 (+ :RBV each):
        rf_control:loopN:amp:adc      closed-loop amplitude target in ADC I/Q counts, the units of DSP:ADC{k}:AWF:
                                      loopN_amp_setpoint / LlrfCore.rx_gain
        rf_control:loopN:amp:dac      open-loop drive amplitude in DAC I/Q counts: loopN_amp_setpoint * tx_gain
        rf_control:loopN:phs          phase setpoint in degrees (the measured phase in closed loop, the drive's in open)
        rf_control:loopN:max_amp:dac  drive amplitude limit in DAC I/Q counts, open and closed loop
        rf_control:loopN:amp_err:RBV  amplitude error in ADC I/Q counts (closed loop; 0 while open)
        rf_control:loopN:phs_err:RBV  phase error in degrees (closed loop; 0 while open)
        rf_control:loopN:pulse_start  drive pulse start after the trigger in ns (loopN_pulse_start, DSP clock cycles)
        rf_control:loopN:pulse_len    drive pulse length in ns (loopN_pulse_high_len, DSP clock cycles)
    Choices as enum PVs, for drop-down lists (+ :RBV each):
        rf_control:loopN:adc_chan     the ADC the loop measures (ADC0 ... ADC7), loopN_adc_chan
        rf_control:trig_src           the trigger source (Int, Ext, Soft, EVR, Always, Mixed), wave_trig_sel
    amp:adc and amp:dac write the same register (loopN_amp_setpoint), whose meaning follows loopN_amp_enable: a target
    for the measured amplitude in closed loop, a drive in open loop. Use the one of the loop's state. The gains are
    those of the receive and transmit chains in the fabric (LlrfCore.rx_gain, tx_gain: the core's 16- to 18-bit
    scaling and its CORDIC; uspas_llrf's LLRFShell.calc_close_loop_setp() with this guest's chains), so the counts are
    the RFDC's I/Q counts after its DDC, as the ADC and DAC waveforms show them.
    """

    TRIG_SEL = TRIG_INT
    PULSE_LENGTH = 100

    def loop_units(self, n):
        """
        {PV suffix: (register, raw to counts or degrees, counts or degrees to raw or None if read-only, DESC, EGU)}
        of loop n.
        """
        core = self.ol.rf_control
        rx, tx = core.rx_gain, core.tx_gain
        ns = 1e9 / float(self.ol.ol_info.get("dsp_clk_hz", 250e6))  # one DSP clock cycle
        return {
            "amp:adc": (
                f"loop{n}_amp_setpoint",
                lambda r: r / rx,
                lambda v: round(v * rx),
                f"Loop {n} closed-loop amp target, ADC I/Q",
                "cnt",
            ),
            "amp:dac": (
                f"loop{n}_amp_setpoint",
                lambda r: r * tx,
                lambda v: round(v / tx),
                f"Loop {n} open-loop drive amp, DAC I/Q",
                "cnt",
            ),
            "phs": (
                f"loop{n}_phs_setpoint",
                lambda r: r / PHS_PER_DEG,
                lambda v: _wrap_phs(round(v * PHS_PER_DEG)),
                f"Loop {n} phase setpoint",
                "deg",
            ),
            "max_amp:dac": (
                f"loop{n}_max_amp_setpoint",
                lambda r: r * tx,
                lambda v: round(v / tx),
                f"Loop {n} drive amp limit, DAC I/Q",
                "cnt",
            ),
            "amp_err": (f"loop{n}_amp_err", lambda r: r / rx, None, f"Loop {n} amp error, ADC I/Q", "cnt"),
            "phs_err": (f"loop{n}_phs_err", lambda r: r / PHS_PER_DEG, None, f"Loop {n} phase error", "deg"),
            "pulse_start": (
                f"loop{n}_pulse_start",
                lambda r: r * ns,
                lambda v: round(v / ns),
                f"Loop {n} drive pulse start after trigger",
                "ns",
            ),
            "pulse_len": (
                f"loop{n}_pulse_high_len",
                lambda r: r * ns,
                lambda v: round(v / ns),
                f"Loop {n} drive pulse length",
                "ns",
            ),
        }

    def enum_pvs(self):
        """{PV suffix: (register, labels, DESC)}: registers holding a choice, as enum PVs."""
        n_adcs = self.ol.board.n_adcs
        pvs = {
            f"loop{n}:adc_chan": (f"loop{n}_adc_chan", [f"ADC{k}" for k in range(n_adcs)], f"Loop {n} measured ADC")
            for n in (0, 1)
        }
        pvs["trig_src"] = ("wave_trig_sel", TRIG_SOURCES, "Trigger source")
        return pvs

    def add_rf_control_pvs(self, prefix="rf_control:"):
        super().add_rf_control_pvs(prefix)
        r = self.llrf_register_map
        for n in (0, 1):
            for key, (reg, to_eng, to_raw, text, egu) in self.loop_units(n).items():
                name = f"{prefix}loop{n}:{key}"
                value = to_eng(getattr(r, reg))
                prec = 0 if egu == "ns" else 2
                self.pvs_in[f"{name}:RBV"] = builder.aIn(
                    f"{name}:RBV", initial_value=value, DESC=desc(text), EGU=egu, PREC=prec
                )
                if to_raw is None:
                    continue
                self.pvs_out[name] = builder.aOut(
                    name,
                    initial_value=value,
                    on_update=lambda v, reg=reg, to_raw=to_raw, name=name: self._set_loop_unit(name, reg, to_raw, v),
                    always_update=True,
                    DESC=desc(text),
                    EGU=egu,
                    PREC=prec,
                )
        for key, (reg, labels, text) in self.enum_pvs().items():
            name = prefix + key
            value = int(getattr(r, reg))
            states = _mbb_states(labels)
            self.pvs_out[name] = builder.mbbOut(
                name,
                initial_value=value,
                on_update=lambda v, reg=reg, name=name: self._set_enum(name, reg, v),
                DESC=desc(text),
                **states,
            )
            self.pvs_in[f"{name}:RBV"] = builder.mbbIn(
                f"{name}:RBV", initial_value=value, DESC=desc(f"{text} (readback)"), **states
            )

    def _set_enum(self, name, reg, value):
        setattr(self.llrf_register_map, reg, int(value))
        self.pvs_out[f"rf_control:{reg}"].set(int(value), process=False)
        logger.info("%s = %d -> %s", name, int(value), reg)

    def _set_loop_unit(self, name, reg, to_raw, value):
        """Write register reg from a value in counts or degrees, clamped to the register's range."""
        info = self.ol.rf_control.regs[reg]
        if info["signed"]:
            lo, hi = -(1 << info["width"] - 1), (1 << info["width"] - 1) - 1
        else:
            lo, hi = 0, (1 << info["width"]) - 1
        raw = to_raw(value)
        if not lo <= raw <= hi:
            logger.warning("%s = %s: %s %d out of range, clamped", name, value, reg, raw)
            raw = min(max(raw, lo), hi)
        setattr(self.llrf_register_map, reg, raw)
        self.pvs_out[f"rf_control:{reg}"].set(raw, process=False)
        logger.info("%s = %s -> %s %d", name, value, reg, raw)

    def update_extra_rbvs(self):
        """The loops' setpoints and errors in counts and degrees, from the register RBVs just read."""
        super().update_extra_rbvs()
        for n in (0, 1):
            for key, (reg, to_eng, to_raw, _, _) in self.loop_units(n).items():
                raw = int(self.pvs_in[f"rf_control:{reg}:RBV"].get())
                name = f"rf_control:loop{n}:{key}"
                self.pvs_in[f"{name}:RBV"].set(to_eng(raw))
                # follow a write of the raw register (or of the other amplitude unit) in the setpoint PV
                if to_raw is not None and to_raw(self.pvs_out[name].get()) != raw:
                    self.pvs_out[name].set(to_eng(raw), process=False)
        for key, (reg, _, _) in self.enum_pvs().items():
            raw = int(self.pvs_in[f"rf_control:{reg}:RBV"].get())
            name = f"rf_control:{key}"
            self.pvs_in[f"{name}:RBV"].set(raw)
            if int(self.pvs_out[name].get()) != raw:  # follow a write of the raw register
                self.pvs_out[name].set(raw, process=False)

    def init_rf_control(self):
        core = self.ol.rf_control
        assert isinstance(core, LlrfCore), f"{type(self).__name__} needs als_llrf_core_mts (axil_llrf_core)"
        self.llrf_register_map = r = CoreRegisterMap(core)
        core.boot()
        r.soft_drive0_enable = 0  # drive off at boot; turn it on with rf_control:soft_drive0_enable
        r.soft_drive1_enable = 0
        r.wave_trig_sel = self.TRIG_SEL
        r.int_trigger_period = 125_000_000  # 2 Hz
        r.trigger_delay = 0
        # open loop at 50% of the maximum RF amplitude, pulsed
        r.loop0_amp_setpoint = int(32767 / core.tx_gain / 2)
        r.loop0_phs_setpoint = 0
        r.drv0_pulse_mode = 1
        r.loop0_pulse_start = 0
        r.loop0_pulse_high_len = self.PULSE_LENGTH
        r.ff_length = self.PULSE_LENGTH

    def _trig_rate_hz(self):
        period = int(self.llrf_register_map.int_trigger_period)
        return self.dsp_clk_hz / period if period > 0 else 0.0

    def _set_trig_rate(self, rate_hz):
        period = int(round(self.dsp_clk_hz / rate_hz)) if rate_hz > 0 else 0
        period = min(period, 2**32 - 1)
        self.llrf_register_map.int_trigger_period = period
        self.pvs_out["rf_control:int_trigger_period"].set(period, process=False)
        self.pvs_in["trigger:rate_hz:RBV"].set(self._trig_rate_hz())
        logger.info("Internal trigger rate %s Hz -> int_trigger_period %d cycles", rate_hz, period)

    def _restart_adc_tiles_muted(self):
        """restart_adc_tiles() with the drive off (soft_drive0_enable, which also stops the feed-forward table)."""
        r = self.llrf_register_map
        enabled = int(r.soft_drive0_enable)
        r.soft_drive0_enable = 0
        try:
            self.ol.restart_adc_tiles()
        finally:
            r.soft_drive0_enable = enabled


class AlsLlrfCoreZCU208(LlrfCoreIoc, AlsLlrfZCU208):
    def __init__(self, **kwargs):
        kwargs.setdefault("ol_name", "ALS_LLRF_CORE_ZCU208")
        kwargs.setdefault("prefix", "ALS_LLRF_ZCU208")
        super().__init__(**kwargs)


class AlsLlrfCoreLBL208(LlrfCoreIoc, AlsLlrfLBL208):
    TRIG_SEL = TRIG_EVR  # as AlsLlrfLBL208

    def __init__(self, **kwargs):
        kwargs.setdefault("ol_name", "ALS_LLRF_CORE_LBL208")
        kwargs.setdefault("prefix", "ALS_LLRF_LBL208")
        super().__init__(**kwargs)


class Llrf5GZCU208(LlrfCoreIoc, AlsLlrfZCU208):
    """
    llrf_mts_5g: the core with the per-DAC waveform generators and per-ADC-stream captures of mimo_mts_5g (the DAC*:
    and ADC* PVs of those IOCs). Each DAC adds the core's drive 0 or 1 to its waveform as set by rf_control:dac_src
    (2 bits per DAC: 0 none, 1 drive 0, 2 drive 1; all 0 at boot). The common capture arm and CW apply are bits of
    rf_control:sync_ctrl, pulsed by the overlay (arm_captures(), apply_dac_settings()); a write of the PV pulses
    the bits written.

    rf_control:DAC{n}:src (+ :RBV): the drive DAC n adds to its waveform (none, drive 0, drive 1), the two bits of
    DAC n in rf_control:dac_src.
    """

    DAC_SOURCES = {"ZRST": "none", "ONST": "drive 0", "TWST": "drive 1"}

    def __init__(self, **kwargs):
        kwargs.setdefault("ol_name", "LLRF_5G_ZCU208")
        kwargs.setdefault("prefix", "ALS_LLRF_ZCU208")
        super().__init__(**kwargs)

    def add_rf_control_pvs(self, prefix="rf_control:"):
        super().add_rf_control_pvs(prefix)
        core = self.ol.rf_control
        for ch in range(self.ol.board.n_dacs):
            name = f"{prefix}DAC{ch}:src"
            src = core.dac_source(ch)
            self.pvs_out[name] = builder.mbbOut(
                name,
                initial_value=src,
                on_update=lambda value, ch=ch: self._set_dac_source(ch, value),
                DESC=desc(f"DAC{ch}: drive added to its waveform"),
                **self.DAC_SOURCES,
            )
            self.pvs_in[f"{name}:RBV"] = builder.mbbIn(
                f"{name}:RBV", initial_value=src, DESC=desc(f"DAC{ch}: drive added (readback)"), **self.DAC_SOURCES
            )

    def _set_dac_source(self, ch, source):
        core = self.ol.rf_control
        core.set_dac_source(ch, int(source))
        self.pvs_out["rf_control:dac_src"].set(core.read_reg("dac_src"), process=False)
        logger.info("DAC%d source -> %s", ch, ("none", "drive 0", "drive 1")[int(source)])

    def update_extra_rbvs(self):
        """DAC{n}:src from dac_src, also after a write of rf_control:dac_src itself."""
        super().update_extra_rbvs()
        core = self.ol.rf_control
        for ch in range(self.ol.board.n_dacs):
            src = core.dac_source(ch)
            self.pvs_in[f"rf_control:DAC{ch}:src:RBV"].set(src)
            out = self.pvs_out[f"rf_control:DAC{ch}:src"]
            if out.get() != src:
                out.set(src, process=False)


IOCS = {"zcu208": AlsLlrfCoreZCU208, "lbl208": AlsLlrfCoreLBL208, "zcu208-5g": Llrf5GZCU208}


def main():
    parser = argparse.ArgumentParser(description="ALS LLRF IOC on als_llrf_core_mts (llrf_core_ip pilot)")
    parser.add_argument("board", choices=sorted(IOCS))
    parser.add_argument("-d", "--debug", action="store_true", help="Enable debug logging")
    args = parser.parse_args()
    ioc = IOCS[args.board](log_level=logging.DEBUG if args.debug else logging.INFO)
    ioc.run_ioc()


if __name__ == "__main__":
    main()
