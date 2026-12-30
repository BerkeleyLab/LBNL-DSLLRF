"""
IOC base class for the uspas_llrf core (llrf_core_ip, axil_llrf_core), as in llrf_mts_5g; the IOCs of each board are in
app_iocs.py (AlsLlrfZCU208, AlsLlrfLBL208).

The rf_control:* PVs are the core's registers by their names (designs/ip/rtl/axil_llrf_core.json:
rf_control:loop0_amp_setpoint, rf_control:wave_trig_sel, ...), and rf_control:ff_length is the feed-forward table's
length. The drive is off at boot: turn it on with rf_control:soft_drive0_enable. trigger:rate_hz sets
rf_control:int_trigger_period.
"""

import logging
import math

import numpy as np
from softioc import alarm, builder

from mimo_mts.drivers.llrf_core import LlrfCore
from mimo_mts.ioc.base_ioc import MimoMtsIoc, desc, follow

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

AMP_MAX = (1 << 17) - 1  # loopN_amp_setpoint: 18 bits, signed; the IOC writes no negative amplitude
DAC_LIMIT = 0.95 * 32768  # largest open-loop amplitude in DAC I/Q counts, as the core's boot drive limit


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
    IOC of the core with the per-DAC waveform generators and
    per-ADC-stream captures of mimo_mts_5g (the DAC*: and ADC* PVs of those IOCs). TRIG_SEL is the boot trigger source.
    PULSE_LENGTH is the boot pulse, in cycles of the 4 ns DSP clock, of both the loop's drive and the feed-forward
    table.

    Each DAC adds the core's drive 0 or 1 to its waveform as set by rf_control:dac_src (2 bits per DAC: 0 none, 1
    drive 0, 2 drive 1; all 0 at boot). The common capture arm and CW apply are bits of rf_control:sync_ctrl, pulsed by
    the overlay (arm_captures(), apply_dac_settings()); a write of the PV pulses the bits written.

    Loop setpoints in counts and degrees, beside the raw registers (rf_control:loopN_*), for N = 0, 1 (+ :RBV each):
        rf_control:loopN:amp          amplitude setpoint, for open and closed loop (see below)
        rf_control:loopN:amp:loop     Open / Closed: switches the amplitude loop and keeps the setpoint's number
        rf_control:loopN:amp:at:RBV   where the setpoint applies now: at the DAC (open) or at the ADC (closed)
        rf_control:loopN:amp:drive_cal, amp:field_cal   setpoint units per DAC count (open loop) and per ADC count
                                      (closed loop), 1 at boot; no :RBV
        rf_control:loopN:amp:status:RBV   what the last write or switch changed or refused, "ok" otherwise
        rf_control:loopN:phs          phase setpoint in degrees (the measured phase in closed loop, the drive's in open)
        rf_control:loopN:max_amp:dac  drive amplitude limit in DAC I/Q counts, open and closed loop
        rf_control:loopN:amp_err:RBV  amplitude error in ADC I/Q counts (closed loop; 0 while open)
        rf_control:loopN:phs_err:RBV  phase error in degrees (closed loop; 0 while open)
        rf_control:loopN:pulse_start  drive pulse start after the trigger in ns (loopN_pulse_start, DSP clock cycles)
        rf_control:loopN:pulse_len    drive pulse length in ns (loopN_pulse_high_len, DSP clock cycles)
        rf_control:loopN:pi_hold      pulse mode: how long both PIs stay in reset after the drive comes on, in ns
                                      (loopN_pi_hold, DSP clock cycles; 0: off). With feed-forward tables, set it to the
                                      loop delay (41 cycles + the external delay): the PI then starts once the pulse is
                                      measured. It does not depend on the setpoint
    Tables of each loop, as waveforms with one element per entry (+ :RBV each, read back after a write of the PV); an
    entry lasts 4 ns * 2**loopN_pulse_res_shift from the start of the drive pulse, and a shorter write is padded with 0:
        rf_control:loopN:ff:amp:dac   feed-forward amplitude added to the drive, in DAC I/Q counts (4096 entries)
        rf_control:loopN:ff:phs       feed-forward phase added to the drive, in degrees (4096 entries)
        rf_control:loopN:mod:amp:adc  modulation added to the amplitude setpoint, in ADC I/Q counts (16384)
        rf_control:loopN:mod:phs      modulation added to the phase setpoint, in degrees (16384 entries)
        rf_control:loopN:ff:TWF       time axis in ns of the ff tables; loopN:mod:TWF: of the modulation tables
    The feed-forward tables are always added, in open and closed loop (zeros: off). The modulation tables play up to
    entry loopN_mod_len, if loopN_amp_mod_enable or loopN_phs_mod_enable is on. The tables do not follow the setpoint.
    Choices as enum PVs, for drop-down lists (+ :RBV each):
        rf_control:DAC{n}:src         the drive DAC n adds to its waveform (none, drive 0, drive 1), its two bits of
                                      rf_control:dac_src
        rf_control:loopN:adc_chan     the ADC the loop measures (ADC0 ... ADC7), loopN_adc_chan
        rf_control:trig_src           the trigger source (Int, Ext, Soft, EVR, Always, Mixed), wave_trig_sel

    Amplitude setpoint. The register loopN_amp_setpoint is a drive in open loop and a target for the measured amplitude
    in closed loop (loopN_amp_enable):
        open:    loopN_amp_setpoint = amp / drive_cal / LlrfCore.tx_gain
        closed:  loopN_amp_setpoint = amp / field_cal * LlrfCore.rx_gain
    tx_gain and rx_gain are the transmit and receive chains in the fabric (the core's 16- to 18-bit scaling and its
    CORDIC), so with factors of 1 the setpoint is in the RFDC's I/Q counts, as the DAC and ADC waveforms show them. The
    factors hold the installation: amplifier and cables in drive_cal, coupler, cables and attenuators in field_cal, both
    for the same physical unit, linear in amplitude (MV, not W). They come from the site's record file
    (MimoMtsIoc.site_db_file()). A new factor writes nothing to the core: amp:RBV shows the new number, and the factor
    is used at the next write of amp or amp:loop.

    amp:loop holds the amplitude PI in reset while it switches, so that a register value for one state never acts in
    the other: the drive is then the feed-forward table only. Opening also turns off the amplitude table and sine
    modulation, which are in the register's units. Closing is refused if the setpoint does not fit the register;
    opening always works. A write of the raw loopN_amp_enable, by this IOC's PV or another program, converts nothing.
    """

    DAC_SOURCES = {"ZRST": "none", "ONST": "drive 0", "TWST": "drive 1"}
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
            "pi_hold": (
                f"loop{n}_pi_hold",
                lambda r: r * ns,
                lambda v: round(v / ns),
                f"Loop {n} PI reset after pulse start",
                "ns",
            ),
        }

    def _amp_unit(self, n, closed):
        """Setpoint units per unit of loopN_amp_setpoint, for the closed or the open loop."""
        core, cal = self.ol.rf_control, self._amp_cal[n]
        return cal["field_cal"] / core.rx_gain if closed else cal["drive_cal"] * core.tx_gain

    def _amp_from_board(self, n):
        """The setpoint the core has now, in setpoint units; amp itself if they differ only by the rounding."""
        r = self.llrf_register_map
        unit = self._amp_unit(n, getattr(r, f"loop{n}_amp_enable"))
        value = getattr(r, f"loop{n}_amp_setpoint") * unit
        amp = self.pvs_out[f"rf_control:loop{n}:amp"].get()
        return amp if abs(amp - value) <= unit else value

    def _amp_follow(self, n, *names):
        """Show registers loopN_<names> of the core, after a write, in their own PVs and RBVs."""
        for name in names:
            reg = f"loop{n}_{name}"
            value = int(getattr(self.llrf_register_map, reg))
            follow(self.pvs_out[f"rf_control:{reg}"], value)
            self.pvs_in[f"rf_control:{reg}:RBV"].set(value)
        self._update_amp_rbvs(n)

    def _amp_status(self, n, text="ok"):
        """Show what changed, or a field_cal of another ADC; anything but "ok" has a MINOR alarm."""
        adc, chosen = self._field_cal_adc[n], int(getattr(self.llrf_register_map, f"loop{n}_adc_chan"))
        if text == "ok" and adc is not None and adc != chosen and self._amp_cal[n]["field_cal"] != 1:
            text = f"field_cal is for ADC{adc}, loop uses ADC{chosen}"
        severity, status = (alarm.NO_ALARM, alarm.NO_ALARM) if text == "ok" else (alarm.MINOR_ALARM, alarm.STATE_ALARM)
        self.pvs_in[f"rf_control:loop{n}:amp:status:RBV"].set(text[:39], severity=severity, alarm=status)
        if text != "ok":
            logger.warning("loop %d amplitude: %s", n, text)

    def _set_amp(self, n, value):
        """Write the amplitude setpoint, for the state of the loop as read from the core."""
        r, pv = self.llrf_register_map, self.pvs_out[f"rf_control:loop{n}:amp"]
        if not math.isfinite(value):
            follow(pv, self.pvs_in[f"rf_control:loop{n}:amp:RBV"].get())
            self._amp_status(n, "setpoint not finite: not written")
            return
        closed = bool(getattr(r, f"loop{n}_amp_enable"))
        unit = self._amp_unit(n, closed)
        top = AMP_MAX if closed else min(AMP_MAX, int(DAC_LIMIT / self.ol.rf_control.tx_gain))
        raw = min(max(round(value / unit), 0), top)
        setattr(r, f"loop{n}_amp_setpoint", raw)
        limited = abs(raw * unit - value) > unit
        if limited:
            follow(pv, raw * unit)
        self._amp_raw[n] = raw
        self._amp_follow(n, "amp_setpoint")
        self._amp_status(n, "setpoint limited" if limited else "ok")
        logger.info("loop %d amplitude %s (%s loop) -> %d", n, value, "closed" if closed else "open", raw)

    def _switch_amp_loop(self, n, close):
        """Close or open the amplitude loop with the same setpoint number; nothing is written if it is so already."""
        r, loop = self.llrf_register_map, f"loop{n}_"
        if bool(getattr(r, loop + "amp_enable")) == close:
            return
        amp = self._amp_from_board(n)
        unit = self._amp_unit(n, close)
        raw = max(round(amp / unit), 0)
        status = "ok"
        if close:
            if raw > AMP_MAX:
                follow(self.pvs_out[f"rf_control:loop{n}:amp:loop"], 0)
                self._amp_status(n, f"not closed: above {AMP_MAX * unit:.6g}")
                return
            setattr(r, loop + "amp_reset", 1)
            setattr(r, loop + "amp_enable", 1)
            setattr(r, loop + "amp_setpoint", raw)
            setattr(r, loop + "amp_reset", 0)
        else:
            top = min(int(DAC_LIMIT / self.ol.rf_control.tx_gain), int(getattr(r, loop + "max_amp_setpoint")))
            if raw > top:
                raw, status = max(top, 0), "opened, setpoint limited"
            if getattr(r, loop + "amp_mod_enable") or getattr(r, loop + "amp_sin_enable"):
                status = "opened, modulation off" if status == "ok" else "opened, amp limited, modulation off"
            try:
                setattr(r, loop + "amp_reset", 1)
                setattr(r, loop + "amp_mod_enable", 0)
                setattr(r, loop + "amp_sin_enable", 0)
                setattr(r, loop + "amp_setpoint", raw)
            finally:  # open it even if a write failed
                setattr(r, loop + "amp_enable", 0)
                setattr(r, loop + "amp_reset", 0)
        self._amp_raw[n] = raw
        if abs(self.pvs_out[f"rf_control:loop{n}:amp"].get() - raw * unit) > unit:
            follow(self.pvs_out[f"rf_control:loop{n}:amp"], raw * unit)
        self._amp_follow(n, "amp_setpoint", "amp_enable", "amp_reset", "amp_mod_enable", "amp_sin_enable")
        self._amp_status(n, status)
        logger.info("loop %d %s, amplitude %s -> %d", n, "closed" if close else "opened", raw * unit, raw)

    def _set_amp_cal(self, n, key, value):
        """Take a calibration factor; nothing is written to the core."""
        if not (math.isfinite(value) and value > 0):
            follow(self.pvs_out[f"rf_control:loop{n}:amp:{key}"], self._amp_cal[n][key])
            self._amp_status(n, f"{key} must be above 0: not used")
            return
        self._amp_cal[n][key] = value
        if key == "field_cal":  # it belongs to the ADC the loop measures now
            self._field_cal_adc[n] = int(getattr(self.llrf_register_map, f"loop{n}_adc_chan"))
        if not self._amp_written[n]:  # at start: nobody chose the setpoint yet, so show the core's in the new unit
            self._amp_raw[n] = None
        self._update_amp_rbvs(n)
        self._amp_status(n)
        logger.info("loop %d %s = %s", n, key, value)

    def _update_amp_rbvs(self, n):
        """Readbacks of the amplitude setpoint, from the register RBVs."""
        name = f"rf_control:loop{n}:amp"
        raw, closed = (int(self.pvs_in[f"rf_control:loop{n}_{x}:RBV"].get()) for x in ("amp_setpoint", "amp_enable"))
        value = raw * self._amp_unit(n, closed)
        self.pvs_in[f"{name}:RBV"].set(value)
        self.pvs_in[f"{name}:loop:RBV"].set(closed)
        self.pvs_in[f"{name}:at:RBV"].set(closed)
        if int(self.pvs_out[f"{name}:loop"].get()) != closed:  # another program switched the loop
            follow(self.pvs_out[f"{name}:loop"], closed)
        if raw != self._amp_raw[n]:  # another program wrote the register
            self._amp_raw[n] = raw
            follow(self.pvs_out[name], value)
        chosen = int(self.pvs_in[f"rf_control:loop{n}_adc_chan:RBV"].get())
        if chosen != self._adc_checked[n]:
            self._adc_checked[n] = chosen
            self._amp_status(n)

    def add_amp_pvs(self, n, prefix="rf_control:"):
        """The amplitude setpoint of loop n, its open/closed switch and calibration factors."""
        r, name, text = self.llrf_register_map, f"{prefix}loop{n}:amp", f"Loop {n} amplitude setpoint"
        raw, closed = int(getattr(r, f"loop{n}_amp_setpoint")), int(getattr(r, f"loop{n}_amp_enable"))
        value = raw * self._amp_unit(n, closed)
        self._amp_raw[n] = raw

        def set_amp(v):
            self._amp_written[n] = True
            self._set_amp(n, v)

        def switch(v):
            self._switch_amp_loop(n, bool(v))

        self.pvs_out[name] = builder.aOut(
            name, initial_value=value, on_update=set_amp, always_update=True, DESC=desc(text), EGU="cnt", PREC=2
        )
        self.pvs_in[f"{name}:RBV"] = builder.aIn(
            f"{name}:RBV", initial_value=value, DESC=desc(f"{text} (readback)"), EGU="cnt", PREC=2
        )
        states = {"ZNAM": "Open", "ONAM": "Closed"}
        self.pvs_out[f"{name}:loop"] = builder.boolOut(
            f"{name}:loop",
            initial_value=closed,
            on_update=switch,
            always_update=True,
            DESC=desc(f"Loop {n} open or close the amplitude loop"),
            **states,
        )
        self.pvs_in[f"{name}:loop:RBV"] = builder.boolIn(
            f"{name}:loop:RBV", initial_value=closed, DESC=desc(f"Loop {n} amplitude loop (readback)"), **states
        )
        self.pvs_in[f"{name}:at:RBV"] = builder.boolIn(
            f"{name}:at:RBV",
            initial_value=closed,
            ZNAM="at the DAC",
            ONAM="at the ADC",
            DESC=desc(f"Loop {n} where the setpoint applies"),
        )
        self.pvs_in[f"{name}:status:RBV"] = builder.stringIn(
            f"{name}:status:RBV", initial_value="ok", DESC=desc(f"Loop {n} amplitude setpoint status")
        )
        for key, what in (
            ("drive_cal", "setpoint per DAC count, open"),
            ("field_cal", "setpoint per ADC count, closed"),
        ):
            self.pvs_out[f"{name}:{key}"] = builder.aOut(
                f"{name}:{key}",
                initial_value=self._amp_cal[n][key],
                on_update=lambda v, key=key: self._set_amp_cal(n, key, v),
                always_update=True,
                DESC=desc(f"Loop {n} {what}"),
                PREC=6,
            )

    def loop_tables(self, n):
        """{PV suffix: (table, raw units per count or degree, DESC, EGU)} of loop n."""
        core = self.ol.rf_control
        return {
            "ff:amp:dac": (f"loop{n}_amp_ff", 1 / core.tx_gain, f"Loop {n} feed-forward amp, DAC I/Q", "cnt"),
            "ff:phs": (f"loop{n}_phs_ff", PHS_PER_DEG, f"Loop {n} feed-forward phase", "deg"),
            "mod:amp:adc": (f"loop{n}_amp_mod", core.rx_gain, f"Loop {n} amp setpoint modulation, ADC I/Q", "cnt"),
            "mod:phs": (f"loop{n}_phs_mod", PHS_PER_DEG, f"Loop {n} phase setpoint modulation", "deg"),
        }

    def _table_time(self, n, kind):
        """Time axis in ns of loop n's "ff" or "mod" tables: an entry lasts 2**loopN_pulse_res_shift DSP clocks."""
        core = self.ol.rf_control
        ns = 1e9 / float(self.ol.ol_info.get("dsp_clk_hz", 250e6))
        return np.arange(core.tables[f"loop{n}_amp_{kind}"]["depth"]) * ns * (1 << self._table_shift[n])

    def add_table_pvs(self, prefix="rf_control:"):
        core = self.ol.rf_control
        self._table_shift = [core.read_reg(f"loop{n}_pulse_res_shift") for n in (0, 1)]
        for n in (0, 1):
            for kind, text in (("ff", "feed-forward"), ("mod", "modulation")):
                name = f"{prefix}loop{n}:{kind}:TWF"
                self.pvs_in[name] = builder.WaveformIn(
                    name, self._table_time(n, kind), DESC=desc(f"Loop {n} {text} time axis"), EGU="ns"
                )
            for key, (table, scale, text, egu) in self.loop_tables(n).items():
                name = f"{prefix}loop{n}:{key}"
                value = core.read_table(table) / scale
                self.pvs_out[name] = builder.WaveformOut(
                    name,
                    initial_value=value,
                    on_update=lambda v, name=name, table=table, scale=scale: self._set_table(name, table, scale, v),
                    always_update=True,
                    blocking=True,  # a put with completion ends once the table is written and read back
                    DESC=desc(text),
                    EGU=egu,
                )
                self.pvs_in[f"{name}:RBV"] = builder.WaveformIn(f"{name}:RBV", value, DESC=desc(text), EGU=egu)

    def _set_table(self, name, table, scale, value):
        """Write a table from counts (clamped to the table's range) or degrees (wrapped), then read it back."""
        core = self.ol.rf_control
        value = np.asarray(value, dtype=float)
        if not np.isfinite(value).all():
            logger.warning("%s: not finite, table not written", name)
            return
        raw = np.rint(value * scale)
        half = 1 << (core.tables[table]["width"] - 1)
        if "_phs_" in table:
            raw = (raw + half) % (2 * half) - half
        elif raw.size and np.abs(raw).max() >= half:
            logger.warning("%s: out of range, clamped to %.1f counts", name, (half - 1) / scale)
            raw = np.clip(raw, -half, half - 1)
        core.write_table(table, raw)
        self.pvs_in[f"{name}:RBV"].set(core.read_table(table) / scale)
        logger.info("%s -> %s (%d entries)", name, table, raw.size)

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
        self.add_table_pvs(prefix)
        r = self.llrf_register_map
        self._amp_cal = [{"drive_cal": 1.0, "field_cal": 1.0} for _ in (0, 1)]
        self._amp_raw: list[int | None] = [None, None]  # loopN_amp_setpoint that the setpoint PV stands for
        self._amp_written = [False, False]  # the setpoint PV was written since the start
        self._field_cal_adc: list[int | None] = [None, None]  # loopN_adc_chan when field_cal was set
        self._adc_checked = [int(getattr(r, f"loop{n}_adc_chan")) for n in (0, 1)]  # last loopN_adc_chan seen
        for n in (0, 1):
            self.add_amp_pvs(n, prefix)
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
        follow(self.pvs_out["rf_control:dac_src"], core.read_reg("dac_src"))
        logger.info("DAC%d source -> %s", ch, ("none", "drive 0", "drive 1")[int(source)])

    def _set_enum(self, name, reg, value):
        setattr(self.llrf_register_map, reg, int(value))
        follow(self.pvs_out[f"rf_control:{reg}"], int(value))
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
        follow(self.pvs_out[f"rf_control:{reg}"], raw)
        logger.info("%s = %s -> %s %d", name, value, reg, raw)

    def update_extra_rbvs(self):
        """
        The loops' setpoints and errors in counts and degrees, from the register RBVs just read; DAC{n}:src from
        dac_src, also after a write of rf_control:dac_src itself.
        """
        super().update_extra_rbvs()
        for n in (0, 1):
            shift = int(self.pvs_in[f"rf_control:loop{n}_pulse_res_shift:RBV"].get())
            if shift != self._table_shift[n]:
                self._table_shift[n] = shift
                for kind in ("ff", "mod"):
                    self.pvs_in[f"rf_control:loop{n}:{kind}:TWF"].set(self._table_time(n, kind))
            self._update_amp_rbvs(n)
            for key, (reg, to_eng, to_raw, _, _) in self.loop_units(n).items():
                raw = int(self.pvs_in[f"rf_control:{reg}:RBV"].get())
                name = f"rf_control:loop{n}:{key}"
                self.pvs_in[f"{name}:RBV"].set(to_eng(raw))
                # follow a write of the raw register in the setpoint PV
                if to_raw is not None and to_raw(self.pvs_out[name].get()) != raw:
                    follow(self.pvs_out[name], to_eng(raw))
        for key, (reg, _, _) in self.enum_pvs().items():
            raw = int(self.pvs_in[f"rf_control:{reg}:RBV"].get())
            name = f"rf_control:{key}"
            self.pvs_in[f"{name}:RBV"].set(raw)
            if int(self.pvs_out[name].get()) != raw:  # follow a write of the raw register
                follow(self.pvs_out[name], raw)
        core = self.ol.rf_control
        for ch in range(self.ol.board.n_dacs):
            src = core.dac_source(ch)
            self.pvs_in[f"rf_control:DAC{ch}:src:RBV"].set(src)
            out = self.pvs_out[f"rf_control:DAC{ch}:src"]
            if out.get() != src:
                follow(out, src)

    def init_rf_control(self):
        core = self.ol.rf_control
        assert isinstance(core, LlrfCore), f"{type(self).__name__} needs an overlay with axil_llrf_core"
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
        follow(self.pvs_out["rf_control:int_trigger_period"], period)
        self.pvs_in["trigger:rate_hz:RBV"].set(self._trig_rate_hz())
        logger.info("Internal trigger rate %s Hz -> int_trigger_period %d cycles", rate_hz, period)

    def _restart_adc_tiles_muted(self):
        """
        restart_adc_tiles() with the drive off (soft_drive0_enable, which also stops the waveforms). On the LBL208 the
        RX attenuators are already at 31.5 dB: the FrontendControl driver sets them on every overlay load, and
        init_adc_cal() runs right after the load. Signals not driven by this board (e.g. the master-oscillator
        reference) are only attenuated, not removed.

        The restart resets the fabric logic (see restart_adc_tiles()): the core keeps its registers, but those of its
        wrapper, the waveform generators and the captures are cleared and are set again here.
        """
        r = self.llrf_register_map
        enabled = int(r.soft_drive0_enable)
        wrapper = {name: int(getattr(r, name)) for name in ("ff_length", "dac_src")}
        r.soft_drive0_enable = 0
        try:
            self.ol.restart_adc_tiles()
            for name, value in wrapper.items():
                setattr(r, name, value)
            self.init_wave_gens()
            self.init_capture_mode()
        finally:
            r.soft_drive0_enable = enabled
