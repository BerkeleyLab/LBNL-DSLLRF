"""
Generate the per-channel Phoebus pages opened from waveforms.bob (buttons in its right-hand column):

    dac_control.bob   per-DAC waveform length, mode, CW amplitude/phase and the common apply (per-DAC generator IOCs)
    rfdc_nco.bob      per-ADC and per-DAC NCO: RF frequency, phase, resulting NCO frequency and Nyquist zone
    llrf_loop.bob     the uspas_llrf core (core_iocs.py IOCs, e.g. llrf_mts_5g): drives, DAC routing (dac_src),
                      common CW apply and capture arm (sync_ctrl), trigger, permits, both loops
    llrf_loop_axil.bob   amplitude and phase loops of axil_llrf (als_llrf_mts IOCs)
    rf_control.bob    axil_rf_control (MIMO and als_llrf_mts IOCs): trigger source, DAC and pulse enable, pulse length
    ffe.bob           LBL208 analog front end: power, attenuators per slice, INA239 sensors (frontend_ioc.py)

    python3 epics/gen_screens.py                  # 8 ADCs / 8 DACs (ZCU208, LBL208)
    python3 epics/gen_screens.py --channels 16 --suffix _16   # e.g. ZCU216

The PV names are those of mimo_mts/ioc/base_ioc.py (doc/PVs.md); $(P) is the IOC prefix passed by the button.
"""

import argparse
from pathlib import Path
from xml.sax.saxutils import escape


class Screen:
    def __init__(self, name, width):
        self.name = name
        self.width = width
        self.widgets = []
        self.height = 0

    def _add(self, xml, y, h):
        self.widgets.append(xml)
        self.height = max(self.height, y + h)

    def title(self, text, y=0, h=40):
        self._add(
            f"""  <widget type="label" version="2.0.0">
    <name>Title</name>
    <class>TITLE</class>
    <text>{escape(text)}</text>
    <x use_class="true">0</x>
    <y use_class="true">{y}</y>
    <width>{self.width}</width>
    <height>{h}</height>
    <font use_class="true">
      <font name="Header 1" family="Liberation Sans" style="BOLD" size="22.0">
      </font>
    </font>
    <transparent use_class="true">true</transparent>
    <vertical_alignment>1</vertical_alignment>
  </widget>""",
            y,
            h,
        )

    def label(self, text, x, y, w, h=30, bold=False, center=False):
        font = (
            '\n    <font>\n      <font family="Liberation Sans" style="BOLD" size="14.0">\n      </font>\n    </font>'
            if bold
            else ""
        )
        self._add(
            f"""  <widget type="label" version="2.0.0">
    <name>Label</name>
    <text>{escape(text)}</text>
    <x>{x}</x>
    <y>{y}</y>
    <width>{w}</width>
    <height>{h}</height>{font}
    <horizontal_alignment>{1 if center else 0}</horizontal_alignment>
    <vertical_alignment>1</vertical_alignment>
  </widget>""",
            y,
            h,
        )

    def entry(self, pv, x, y, w=90, precision=0, tooltip="$(pv_name)"):
        self._add(
            f"""  <widget type="textentry" version="3.0.0">
    <name>Text Entry</name>
    <pv_name>{pv}</pv_name>
    <x>{x}</x>
    <y>{y}</y>
    <width>{w}</width>
    <height>30</height>
    <precision>{precision}</precision>
    <show_units>false</show_units>
    <horizontal_alignment>1</horizontal_alignment>
    <tooltip>{escape(tooltip)}</tooltip>
  </widget>""",
            y,
            30,
        )

    def update(self, pv, x, y, w=90, precision=0):
        self._add(
            f"""  <widget type="textupdate" version="2.0.0">
    <name>Text Update</name>
    <pv_name>{pv}</pv_name>
    <x>{x}</x>
    <y>{y}</y>
    <width>{w}</width>
    <height>30</height>
    <background_color>
      <color name="Write_Background" red="128" green="255" blue="255">
      </color>
    </background_color>
    <precision>{precision}</precision>
    <show_units>false</show_units>
    <horizontal_alignment>1</horizontal_alignment>
    <vertical_alignment>1</vertical_alignment>
    <wrap_words>false</wrap_words>
  </widget>""",
            y,
            30,
        )

    def choice(self, pv, x, y, w=200, items=None):
        """Items from the PV (an mbbo), or fixed items for an integer PV (item k writes k)."""
        fixed = "".join(f"\n      <item>{escape(i)}</item>" for i in items or [])
        items_xml = f"\n    <items>{fixed}\n    </items>" if items else ""
        self._add(
            f"""  <widget type="choice" version="2.0.0">
    <name>Choice Button</name>
    <pv_name>{pv}</pv_name>
    <x>{x}</x>
    <y>{y}</y>
    <width>{w}</width>
    <height>30</height>{items_xml}
    <items_from_pv>{str(not items).lower()}</items_from_pv>
  </widget>""",
            y,
            30,
        )

    def combo(self, pv, x, y, w=200, items=None):
        """Drop-down list: items from the PV (an mbbo), or fixed items for an integer PV (item k writes k)."""
        fixed = "".join(f"\n      <item>{escape(i)}</item>" for i in items or [])
        items_xml = f"\n    <items>{fixed}\n    </items>" if items else ""
        self._add(
            f"""  <widget type="combo" version="2.0.0">
    <name>Combo Box</name>
    <pv_name>{pv}</pv_name>
    <x>{x}</x>
    <y>{y}</y>
    <width>{w}</width>
    <height>30</height>{items_xml}
    <items_from_pv>{str(not items).lower()}</items_from_pv>
  </widget>""",
            y,
            30,
        )

    def bool_button(self, pv, x, y, bit=0, w=100, labels_from_pv=False):
        self._add(
            f"""  <widget type="bool_button" version="2.0.0">
    <name>Boolean Button</name>
    <pv_name>{pv}</pv_name>
    <bit>{bit}</bit>
    <labels_from_pv>{str(labels_from_pv).lower()}</labels_from_pv>
    <x>{x}</x>
    <y>{y}</y>
    <width>{w}</width>
    <height>30</height>
  </widget>""",
            y,
            30,
        )

    def led(self, pv, x, y, bit=0):
        self._add(
            f"""  <widget type="led" version="2.0.0">
    <name>LED</name>
    <pv_name>{pv}</pv_name>
    <bit>{bit}</bit>
    <x>{x}</x>
    <y>{y}</y>
    <width>30</width>
    <height>30</height>
  </widget>""",
            y,
            30,
        )

    def slider(self, pv, x, y, w, minimum, maximum):
        self._add(
            f"""  <widget type="scaledslider" version="2.0.0">
    <name>Scaled Slider</name>
    <pv_name>{pv}</pv_name>
    <x>{x}</x>
    <y>{y}</y>
    <width>{w}</width>
    <height>30</height>
    <show_minor_ticks>false</show_minor_ticks>
    <show_hihi>false</show_hihi>
    <show_high>false</show_high>
    <show_low>false</show_low>
    <show_lolo>false</show_lolo>
    <minimum>{minimum}</minimum>
    <maximum>{maximum}</maximum>
    <limits_from_pv>false</limits_from_pv>
  </widget>""",
            y,
            30,
        )

    def write_button(self, text, pv, value, x, y, w=160, tooltip=""):
        self._add(
            f"""  <widget type="action_button" version="3.0.0">
    <name>{escape(text)}</name>
    <actions>
      <action type="write_pv">
        <pv_name>{pv}</pv_name>
        <value>{value}</value>
        <description>{escape(text)}</description>
      </action>
    </actions>
    <text>{escape(text)}</text>
    <x>{x}</x>
    <y>{y}</y>
    <width>{w}</width>
    <height>30</height>
    <tooltip>{escape(tooltip)}</tooltip>
  </widget>""",
            y,
            30,
        )

    def xml(self):
        body = "\n".join(self.widgets)
        return f"""<?xml version="1.0" encoding="UTF-8"?>
<display version="2.0.0">
  <name>{escape(self.name)}</name>
  <width>{self.width}</width>
  <height>{self.height + 20}</height>
{body}
</display>
"""


def table(scr, y, columns):
    """Header row of (text, x, w); returns the y of the first data row."""
    for text, x, w in columns:
        scr.label(text, x, y, w, bold=True, center=text != columns[0][0])
    return y + 35


def dac_control(n):
    scr = Screen("DAC control", 1100)
    scr.title("$(P) DACs: waveform length, mode and CW")
    y = 55
    scr.label("All DACs length [ns]", 10, y, 150)
    scr.entry("$(P):DAC:wave_length", 160, y, 90, 0, "$(pv_name): pulse (single) or period (loop), 4 ns steps, 0 = all")
    scr.write_button(
        "Apply modes / CW", "$(P):DAC:apply", 1, 280, y, 160,
        "Make the staged DAC modes and CW values active on all DACs at once ($(P):DAC:apply)",
    )  # fmt: skip
    scr.label("Fill all DACs", 10, 95, 110)
    scr.bool_button("$(P):DAC:fill_ones", 120, 95, w=120, labels_from_pv=True)
    scr.label(
        "Loads every DAC waveform at once: 'ones' = constant full-scale I (a CW at the DAC RF frequency once the DACs "
        "are enabled), 'zeros' = silent. Overwrites the per-DAC waveforms.",
        250, 95, 840, 40,
    )  # fmt: skip
    scr.label(
        "Modes and CW values are staged: set them for any DACs, then Apply (all DACs change on the same clock). "
        "CW frequency = DAC NCO RF frequency. Only on IOCs with one waveform generator per DAC.",
        10, 140, 1080, 25,
    )  # fmt: skip
    cols = [
        ("DAC", 10, 60),
        ("mode (staged)", 80, 200),
        ("active", 290, 90),
        ("CW amp (0-1)", 390, 110),
        ("CW phase [deg]", 510, 110),
        ("length [ns]", 630, 110),
        ("applied [ns]", 750, 110),
    ]
    y = table(scr, 170, cols)
    for ch in range(n):
        yy = y + 38 * ch
        scr.label(f"DAC{ch}", 10, yy, 60, bold=True)
        scr.choice(f"$(P):DAC{ch}:mode", 80, yy, 200)
        scr.update(f"$(P):DAC{ch}:mode:RBV", 290, yy, 90)
        scr.entry(f"$(P):DAC{ch}:cw:amp", 390, yy, 110, 3)
        scr.entry(f"$(P):DAC{ch}:cw:phase", 510, yy, 110, 1)
        scr.entry(f"$(P):DAC{ch}:wave_length", 630, yy, 110, 0, "$(pv_name): 4 ns steps, 0 = whole memory")
        scr.update(f"$(P):DAC{ch}:wave_length:RBV", 750, yy, 110, 0)
    return scr


def rfdc_nco(n):
    scr = Screen("RFDC NCO", 900)
    scr.title("$(P) per-channel NCO")
    scr.label(
        "Set the RF frequency (0 to the sampling rate, e.g. 3000 MHz); the IOC picks the NCO frequency and Nyquist "
        "zone. The all-channel setting overwrites the per-channel ones.",
        10, 45, 880, 40,
    )  # fmt: skip
    y = 95
    for conv in ("adc", "dac"):
        up = conv.upper()
        scr.label(f"All {up}s RF [MHz]", 10, y, 140, bold=True)
        scr.entry(f"$(P):rfdc_mixer:{conv}_rf_freq_mhz", 150, y, 100, 3)
        scr.update(f"$(P):rfdc_mixer:{conv}_rf_freq_mhz:RBV", 255, y, 100, 3)
        scr.label("phase [deg]", 380, y, 90)
        scr.entry(f"$(P):rfdc_mixer:{conv}_mixer_nco_phase", 470, y, 90, 1)
        scr.update(f"$(P):rfdc_mixer:{conv}_mixer_nco_phase:RBV", 565, y, 90, 1)
        cols = [
            (up, 10, 60),
            ("RF [MHz]", 80, 110),
            ("applied", 195, 100),
            ("phase [deg]", 310, 90),
            ("applied", 405, 90),
            ("NCO [MHz]", 510, 110),
            ("zone", 625, 60),
        ]
        yy = table(scr, y + 40, cols)
        for ch in range(n):
            row = yy + 38 * ch
            base = f"$(P):rfdc_mixer:{up}{ch}"
            scr.label(f"{up}{ch}", 10, row, 60, bold=True)
            scr.entry(f"{base}:rf_freq_mhz", 80, row, 110, 3)
            scr.update(f"{base}:rf_freq_mhz:RBV", 195, row, 100, 3)
            scr.entry(f"{base}:nco_phase", 310, row, 90, 1)
            scr.update(f"{base}:nco_phase:RBV", 405, row, 90, 1)
            scr.update(f"{base}:nco_freq_mhz:RBV", 510, row, 110, 3)
            scr.update(f"{base}:nco_nyquist:RBV", 625, row, 60, 0)
        y = yy + 38 * n + 25
    return scr


def llrf_loop_axil():
    scr = Screen("LLRF loop (axil_llrf)", 900)
    scr.title("$(P) LLRF amplitude and phase loops (axil_llrf)")
    scr.label(
        "als_llrf_mts (axil_llrf) rf_control registers (raw values: setpoints, gains and errors in DSP units); blue "
        "fields are read back. The core's IOCs (llrf_mts_5g) use llrf_loop.bob.",
        10, 45, 880, 25,
    )  # fmt: skip
    y = 80
    # setpoint slider ranges as on the earlier waveforms.bob
    loops = (("amp", "Amplitude loop", 0.0, 78000.0), ("phs", "Phase loop", -131072.0, 131071.0))
    for loop, title, smin, smax in loops:
        reg = f"$(P):rf_control:{loop}_loop"
        scr.label(title, 10, y, 300, bold=True)
        y += 35
        scr.label("enable", 10, y, 90)
        scr.bool_button(f"{reg}_enable", 100, y)
        scr.led(f"{reg}_enable:RBV", 210, y)
        scr.label("reset", 300, y, 60)
        scr.bool_button(f"{reg}_reset", 360, y)
        scr.led(f"{reg}_reset:RBV", 470, y)
        y += 38
        scr.label("setpoint", 10, y, 90)
        scr.entry(f"{reg}_setpoint", 100, y, 110)
        scr.update(f"{reg}_setpoint:RBV", 215, y, 110)
        scr.slider(f"{reg}_setpoint", 340, y, 300, smin, smax)
        y += 38
        scr.label("kp", 10, y, 90)
        scr.entry(f"{reg}_kp", 100, y, 110)
        scr.update(f"{reg}_kp:RBV", 215, y, 110)
        scr.label("ki", 340, y, 40)
        scr.entry(f"{reg}_ki", 380, y, 110)
        scr.update(f"{reg}_ki:RBV", 495, y, 110)
        y += 38
        scr.label("error", 10, y, 90)
        scr.update(f"{reg}_err:RBV", 100, y, 110)
        scr.label("measured", 340, y, 80)
        scr.update(f"$(P):rf_control:{loop}_measured:RBV", 420, y, 110)
        y += 55
    scr.label("RF status", 10, y, 90)
    scr.update("$(P):rf_control:rf_status:RBV", 100, y, 110)
    return scr


# wave_trig_sel of the core (uspas_llrf_core WaveTrigSel), in value order
CORE_TRIG_SEL = ["Int", "Ext", "Soft", "EVR", "Always", "Mixed"]

# Per-loop rows of llrf_loop(): (label, register with {n} for the loop, kind), kind: "w" entry and readback,
# "b" boolean button and LED, "adc" ADC drop-down and readback, "r" readback only (status words, from one snapshot).
CORE_LOOP_ROWS = [
    # counts and degrees (core_iocs.LlrfCoreIoc): the closed-loop target in ADC I/Q counts as DSP:ADC{k}:AWF shows
    # them, the open-loop drive and its limit in DAC I/Q counts; amp target and amp drive write the same register
    ("closed: amp [ADC cnt]", "loop{n}:amp:adc", "w"),
    ("open: amp [DAC cnt]", "loop{n}:amp:dac", "w"),
    ("phase setpoint [deg]", "loop{n}:phs", "w"),
    ("amp limit [DAC cnt]", "loop{n}:max_amp:dac", "w"),
    ("amp loop enable", "loop{n}_amp_enable", "b"),
    ("phs loop enable", "loop{n}_phs_enable", "b"),
    ("amp loop reset", "loop{n}_amp_reset", "b"),
    ("phs loop reset", "loop{n}_phs_reset", "b"),
    ("Kp amp", "loop{n}_Kp_amp", "w"),
    ("Ki amp", "loop{n}_Ki_amp", "w"),
    ("Kp phs", "loop{n}_Kp_phs", "w"),
    ("Ki phs", "loop{n}_Ki_phs", "w"),
    ("ADC channel", "loop{n}_adc_chan", "adc"),
    ("pulsed (0 = CW)", "drv{n}_pulse_mode", "b"),
    ("pulse start [4 ns]", "loop{n}_pulse_start", "w"),
    ("pulse length [4 ns]", "loop{n}_pulse_high_len", "w"),
    ("amp error [ADC cnt]", "loop{n}:amp_err", "r"),
    ("phase error [deg]", "loop{n}:phs_err", "r"),
    ("amp setpoint (raw)", "loop{n}_amp_setpoint", "w"),
    ("phs setpoint (raw)", "loop{n}_phs_setpoint", "w"),
    ("amp setpoint (mod)", "loop{n}_amp_setpoint_mod", "r"),
    ("phs setpoint (mod)", "loop{n}_phs_setpoint_mod", "r"),
]

# Permit and drive-enable status bits of the core (LEDs, readback only)
CORE_STATUS = [
    "drv0_enable_out",
    "drv1_enable_out",
    "drive_permit_in",
    "slow_permit_in",
    "drive_permit_out",
    "fast_permit_out",
    "hpa_permit_out",
    "rf_pwr_permit_sum",
    "arc_permit_sum",
]


def llrf_loop(n_dacs, n_adcs):
    """The uspas_llrf core (axil_llrf_core; core_iocs.py IOCs, e.g. llrf_mts_5g): drives, DAC routing, loops."""
    rc = "$(P):rf_control:"
    scr = Screen("LLRF core", 1260)
    scr.title("$(P) LLRF core: drives, DAC routing, trigger and loops")
    scr.label(
        "Setpoints in ADC I/Q counts (closed loop), DAC I/Q counts (open loop), degrees; others raw. Blue: read back. "
        "soft_drive0_enable also enables the DAC waveform generators.",
        10, 45, 1240, 25,
    )  # fmt: skip

    # left column: drives, trigger, strobes, status, DAC routing
    y = 80
    scr.label("Drives", 10, y, 300, bold=True)
    y += 35
    for n in (0, 1):
        scr.label(f"drive {n} enable", 10, y, 130)
        scr.bool_button(f"{rc}soft_drive{n}_enable", 140, y)
        scr.led(f"{rc}soft_drive{n}_enable:RBV", 250, y)
        scr.label("enabled (permits)", 300, y, 140)
        scr.led(f"{rc}drv{n}_enable_out:RBV", 440, y)
        y += 38
    scr.label("tx / rx phase offset", 10, y, 150)
    scr.entry(f"{rc}tx_phase_offset", 160, y, 90)
    scr.entry(f"{rc}rx_phase_offset", 260, y, 90)
    scr.update(f"{rc}tx_phase_offset:RBV", 360, y, 90)
    scr.update(f"{rc}rx_phase_offset:RBV", 460, y, 90)
    y += 50

    scr.label("Trigger", 10, y, 300, bold=True)
    y += 35
    scr.label("source", 10, y, 130)
    scr.combo(f"{rc}wave_trig_sel", 140, y, 120, CORE_TRIG_SEL)
    scr.update(f"{rc}wave_trig_sel:RBV", 270, y, 60)
    scr.label("count", 350, y, 60)
    scr.update(f"{rc}trig_count:RBV", 410, y, 110)
    y += 38
    scr.label("internal rate [Hz]", 10, y, 130)
    scr.entry("$(P):trigger:rate_hz", 140, y, 120, 3, "$(pv_name): internal trigger rate, 0 = off")
    scr.update("$(P):trigger:rate_hz:RBV", 270, y, 110, 3)
    y += 38
    scr.label("delay [4 ns]", 10, y, 130)
    scr.entry(f"{rc}trigger_delay", 140, y, 120)
    scr.update(f"{rc}trigger_delay:RBV", 270, y, 110)
    y += 38
    scr.write_button(
        "CW apply (all DACs)", f"{rc}sync_ctrl", 4, 10, y, 200,
        "sync_ctrl bit 2: staged modes and CW values of every DAC become active on the same clock (as DAC:apply)",
    )  # fmt: skip
    scr.write_button(
        "Arm all captures", f"{rc}sync_ctrl", 8, 220, y, 200,
        "sync_ctrl bit 3: arms every capture on the same clock (the IOC arms them itself after each read)",
    )  # fmt: skip
    y += 50

    scr.label("Permits and status", 10, y, 300, bold=True)
    y += 35
    for k, name in enumerate(CORE_STATUS):
        xx, yy = 10 + 300 * (k % 2), y + 34 * (k // 2)
        scr.led(f"{rc}{name}:RBV", xx, yy)
        scr.label(name, xx + 40, yy, 250)
    y += 34 * ((len(CORE_STATUS) + 1) // 2) + 4
    scr.label("ext permit bypass", 10, y, 130)
    scr.bool_button(f"{rc}ext_permit_bypass", 140, y)
    scr.led(f"{rc}ext_permit_bypass:RBV", 250, y)
    y += 50

    scr.label("DAC routing (dac_src: the drive each DAC adds to its waveform)", 10, y, 600, bold=True)
    y += 35
    y = table(scr, y, [("DAC", 10, 60), ("drive added", 80, 330), ("active", 420, 110)])
    for ch in range(n_dacs):
        yy = y + 34 * ch
        scr.label(f"DAC{ch}", 10, yy, 60, bold=True)
        scr.choice(f"{rc}DAC{ch}:src", 80, yy, 330)
        scr.update(f"{rc}DAC{ch}:src:RBV", 420, yy, 110)
    y += 34 * n_dacs
    scr.label("dac_src (2 bits per DAC: 1 drive 0, 2 drive 1)", 10, y, 320)
    scr.entry(f"{rc}dac_src", 330, y, 90)
    scr.update(f"{rc}dac_src:RBV", 430, y, 90)

    # right column: the two loops
    x0, y = 640, 80
    cols = [("Loop", x0, 170), ("loop 0", x0 + 175, 200), ("loop 1", x0 + 400, 200)]
    y = table(scr, y, cols)
    for k, (label, reg, kind) in enumerate(CORE_LOOP_ROWS):
        yy = y + 36 * k
        scr.label(label, x0, yy, 170)
        for n in (0, 1):
            pv = rc + reg.format(n=n)
            xx = x0 + 175 + 225 * n
            if kind == "w":
                scr.entry(pv, xx, yy, 95)
                scr.update(f"{pv}:RBV", xx + 100, yy, 95)
            elif kind == "b":
                scr.bool_button(pv, xx, yy, w=95)
                scr.led(f"{pv}:RBV", xx + 130, yy)
            elif kind == "adc":
                scr.combo(pv, xx, yy, 95, [f"ADC{k}" for k in range(n_adcs)])
                scr.update(f"{pv}:RBV", xx + 100, yy, 95)
            else:
                scr.update(f"{pv}:RBV", xx + 100, yy, 95)
    y += 36 * len(CORE_LOOP_ROWS) + 10
    scr.label("feed-forward length [rows]", x0, y, 200)
    scr.entry(f"{rc}ff_length", x0 + 200, y, 95)
    scr.update(f"{rc}ff_length:RBV", x0 + 300, y, 95)
    return scr


def rf_control():
    """axil_rf_control (mimo_mts* and als_llrf_mts IOCs; also inside axil_llrf): trigger source, enables, pulse."""
    rc = "$(P):rf_control:"
    scr = Screen("RF control", 640)
    scr.title("$(P) RF control (axil_rf_control)")
    scr.label(
        "MIMO and als_llrf_mts IOCs. The IOCs of the uspas_llrf core (llrf_mts_5g) have none of these: their trigger, "
        "drive enables and pulse are on llrf_loop.bob.",
        10, 45, 620, 40,
    )  # fmt: skip
    y = 95
    scr.label("trigger source", 10, y, 150)
    scr.combo(f"{rc}trig_sel", 160, y, 140, ["Int", "EVR", "Ext"])
    scr.update(f"{rc}trig_sel:RBV", 310, y, 80)
    y += 38
    scr.label("internal rate [Hz]", 10, y, 150)
    scr.entry("$(P):trigger:rate_hz", 160, y, 140, 3, "$(pv_name): internal trigger rate, 0 = off")
    scr.update("$(P):trigger:rate_hz:RBV", 310, y, 110, 3)
    y += 38
    for bit, text in ((0, "DAC enable"), (1, "pulse enable")):
        scr.label(text, 10, y, 150)
        scr.bool_button(f"{rc}dac_enable", 160, y, bit=bit)
        scr.led(f"{rc}dac_enable:RBV", 270, y, bit=bit)
        y += 38
    scr.label("pulse length [4 ns]", 10, y, 150)
    scr.entry(f"{rc}pulse_length", 160, y, 90)
    scr.update(f"{rc}pulse_length:RBV", 260, y, 90)
    scr.slider(f"{rc}pulse_length", 360, y, 270, 0, 8000)
    return scr


# FrontendControl.SLICE_CHANNELS (mimo_mts/drivers/frontend_control.py): slice -> (kind, channels in attenuator
# order); 2 attenuators per ADC, 1 per DAC. Slice 3 has no SPI bus (its chip select is the front-end power enable).
SLICE_CHANNELS = {
    0: ("DAC", (7, 6)),
    1: ("DAC", (5, 4)),
    2: ("DAC", (3, 2)),
    3: ("DAC", (1, 0)),
    4: ("ADC", (7, 6)),
    5: ("ADC", (5, 4)),
    6: ("ADC", (3, 2)),
    7: ("ADC", (1, 0)),
}
ATT_PER_CHANNEL = {"ADC": 2, "DAC": 1}
NO_SPI_SLICE = 3
NO_SPI_TEXT = "no SPI: chip select is the power enable"


def slice_name(kind, chans):
    return f"Slice_{kind}_{min(chans)}_{max(chans)}"


def ffe():
    scr = Screen("Analog front end", 1050)
    scr.title("$(P) analog front end (LBL208)")
    y = 50
    scr.label("Power", 10, y, 60, bold=True)
    scr.bool_button("$(P):ffe:power", 70, y, w=100, labels_from_pv=True)
    scr.led("$(P):ffe:power:RBV", 180, y)
    scr.label("All RX attenuators [dB]", 250, y, 180)
    scr.entry("$(P):ffe:rx_att", 430, y, 80, 1, "$(pv_name): every attenuator of the present RX slices, 0-31.5 dB")
    scr.label("Status", 540, y, 60)
    scr.update("$(P):ffe:status", 600, y, 440)
    scr.label(
        "Attenuators by converter channel (2 per ADC, 1 per DAC; the channel-to-slice map is verified for ADC7 and "
        "DAC6 only). They are write-only: the readback is the last value written (NaN until written). Switching the "
        "power on (and the IOC start) re-initializes the slices and sets all attenuators to 31.5 dB.",
        10, 90, 1030, 45,
    )  # fmt: skip
    channels = {kind: [] for kind in ATT_PER_CHANNEL}  # kind -> [(channel, slice name, has SPI)]
    for s, (kind, chans) in SLICE_CHANNELS.items():
        channels[kind] += [(c, slice_name(kind, chans), s != NO_SPI_SLICE) for c in chans]
    y0 = 145
    for kind, x0 in (("ADC", 10), ("DAC", 620)):
        n_att = ATT_PER_CHANNEL[kind]
        cols = [("Channel", x0, 70), ("Slice", x0 + 70, 130), ("present", x0 + 200, 70)]
        cols += [(f"att{a} [dB]", x0 + 275 + 155 * a, 150) for a in range(n_att)]
        y = table(scr, y0, cols)
        for i, (c, sname, spi) in enumerate(sorted(channels[kind])):
            yy = y + 38 * i
            scr.label(f"{kind}{c}", x0, yy, 70, bold=True)
            scr.label(sname, x0 + 70, yy, 130)
            scr.led(f"$(P):ffe:{sname}:present:RBV", x0 + 220, yy)
            if not spi:
                scr.label("no SPI (power EN)", x0 + 275, yy, 150 * n_att + 5 * (n_att - 1))
                continue
            for a in range(n_att):
                x = x0 + 275 + 155 * a
                pv = f"$(P):ffe:{kind}{c}:att{a}"
                scr.entry(pv, x, yy, 70, 1, "$(pv_name): 0-31.5 dB in 0.5 dB steps")
                scr.update(f"{pv}:RBV", x + 75, yy, 70, 1)
    y = y0 + 35 + 38 * max(len(v) for v in channels.values()) + 20
    scr.label("INA239 sensors (read every 2 s; NaN when the slice is absent or the power off)", 10, y, 1030, bold=True)
    cols = [("Slice", 10, 130)]
    for k in range(3):
        x = 150 + 290 * k
        cols += [(f"sensor{k} [V]", x, 90), ("[mA]", x + 95, 90), ("[degC]", x + 190, 90)]
    y = table(scr, y + 35, cols)
    slices = sorted(SLICE_CHANNELS, key=lambda s: (SLICE_CHANNELS[s][0], min(SLICE_CHANNELS[s][1])))
    for i, s in enumerate(slices):  # ADC slices first, then DAC
        yy = y + 38 * i
        sname = slice_name(*SLICE_CHANNELS[s])
        scr.label(sname, 10, yy, 130, bold=True)
        if s == NO_SPI_SLICE:
            scr.label(NO_SPI_TEXT, 150, yy, 380)
            continue
        for k in range(3):
            x = 150 + 290 * k
            base = f"$(P):ffe:{sname}:sensor{k}"
            scr.update(f"{base}:voltage", x, yy, 90, 3)
            scr.update(f"{base}:current", x + 95, yy, 90, 1)
            scr.update(f"{base}:temperature", x + 190, yy, 90, 1)
    return scr


def main():
    parser = argparse.ArgumentParser(description="Generate the per-channel Phoebus pages.")
    parser.add_argument("--channels", type=int, default=8, help="ADCs and DACs per board")
    parser.add_argument("--suffix", default="", help="file name suffix, e.g. _16")
    args = parser.parse_args()
    out = Path(__file__).parent
    screens = (
        ("dac_control", dac_control(args.channels)),
        ("rfdc_nco", rfdc_nco(args.channels)),
        ("llrf_loop", llrf_loop(args.channels, args.channels)),
        ("llrf_loop_axil", llrf_loop_axil()),
        ("rf_control", rf_control()),
        ("ffe", ffe()),
    )
    for name, scr in screens:
        path = out / f"{name}{args.suffix}.bob"
        path.write_text(scr.xml())
        print(f"wrote {path}")


if __name__ == "__main__":
    main()
