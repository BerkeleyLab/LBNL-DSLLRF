#!/usr/local/share/pynq-venv/bin/python
import argparse
import asyncio
import logging
import os

from smbus2 import SMBus
from softioc import builder

from mimo_mts.drivers.telemetry.max31785 import Max31785
from mimo_mts.drivers.telemetry.mcrps_device import McrpsDevice
from mimo_mts.ioc.base_ioc import MimoMtsIoc, desc
from mimo_mts.ioc.frontend_ioc import FrontendIoc

logger = logging.getLogger(__name__)

# Descriptions of the M-CRPS sensors (PMBus READ_* commands) for the pmbus:psu_* PVs
PSU_SENSOR_DESC = {
    "VOUT": "output voltage",
    "VIN": "AC input voltage",
    "VCAP": "bulk capacitor voltage",
    "IOUT": "output current",
    "IIN": "AC input current",
    "POUT": "output power",
    "PIN": "input power",
    "FREQUENCY": "AC input frequency",
    "DUTY_CYCLE": "fan duty cycle",
    "TEMPERATURE_1": "temperature 1",
    "TEMPERATURE_2": "temperature 2",
    "TEMPERATURE_3": "temperature 3",
    "FAN_SPEED_1": "fan 1 speed",
    "FAN_SPEED_2": "fan 2 speed",
    "FAN_SPEED_3": "fan 3 speed",
    "FAN_SPEED_4": "fan 4 speed",
}


class AlsLlrfZCU208(MimoMtsIoc):
    def __init__(self, **kwargs):
        assert os.environ["BOARD"] == "ZCU208", "This IOC is only for ZCU208 board."
        kwargs.setdefault("ol_name", "ALS_LLRF_ZCU208")
        super().__init__(**kwargs)

    def init_rf_control(self):
        self.llrf_register_map.trig_sel = 0  # internal trigger
        self.llrf_register_map.pulse_length = 4096  # * 4ns   XXX
        self.llrf_register_map.trig_period = 125e6
        self.llrf_register_map.trig_delay = 0
        self.llrf_register_map.trig_divide = 1
        self.llrf_register_map.dac_enable.dac_enable = 0  # DACs off at boot
        # Set 50% maximum RF amplitude
        self.llrf_register_map.amp_loop_setpoint = 32767 / self.ol.rf_control.tx_gain / 2
        self.llrf_register_map.dac_enable.pulse_enable = 1
        self.llrf_register_map.pulse_length = 100


class AlsLlrfLBL208(FrontendIoc):
    def __init__(
        self, ol_name="ALS_LLRF_LBL208", with_pmbus=True, n_fans=2, pulse_per_rev=2, pmbus_poll_delay=1.0, **kwargs
    ):
        """
        when with_pmbus is True, the fan control and power supply status PVs will be added
        n_fans needs to be set to the number of chassis fans connected to the MAX31785
        pulse_per_rev is the number of tachometer pulses per revolution of the chassis fans
        pmbus_poll_delay is how long to sleep between reading the sensor values in [s]
        """
        # LBL208 uses the default PYNQ image of ZCU208, which is why os.environ["BOARD"] is ZCU208.
        assert os.environ["BOARD"] == "ZCU208", "This IOC is only for LBL208 board."
        super().__init__(ol_name=ol_name, **kwargs)

        self.with_pmbus = with_pmbus
        self.n_fans = n_fans
        self.pulse_per_rev = pulse_per_rev
        self.pmbus_poll_delay = pmbus_poll_delay

        # External fan control and power supply sensors
        if self.with_pmbus:
            self.smbus = SMBus("/dev/i2c-4")
            self.mcrps = McrpsDevice(self.smbus)
            self.max31785 = Max31785(self.smbus)

            for i in range(self.n_fans):
                self.max31785.enable_fan(i, is_rpm_mode=True, pulse_per_rev=self.pulse_per_rev)

    def init_adc_cal(self):
        """
        ALS LLRF drives a 5 us pulse at 6 x f_ref (~2998 MHz = 3 Fs/4, with Fs = 8 x f_ref and
        f_ref = 499.64 MHz). At this ratio the gain/time-skew interleaving image folds onto the carrier, so any
        calibration error is a carrier phase error, and GCB/TSCB cannot track the pulse (it ruins the calibration).
        Boot sequence (doc/adc_calibration_findings.md, "Boot options"): freeze, re-run the foreground calibration
        with the input muted (``restart_adc_tiles()``; TSCB stays frozen near zero), then restore GCB/TSCB from the
        board's calibration file if there is one. Train and save with the adc_cal:* PVs or ``ol.adc_cal``
        (see doc/lbl208/adc_calibration.ipynb).
        """
        self.ol.adc_cal.freeze()
        self._restart_adc_tiles_muted()
        if not self.adc_cal_file.exists():
            self.adc_cal_status = f"no {self.adc_cal_file}; frozen after tile restart"
            logger.warning("ADC calibration: %s", self.adc_cal_status)
            return
        self.restore_adc_cal()
        logger.info("ADC calibration: %s", self.adc_cal_status)

    def _restart_adc_tiles_muted(self):
        """
        Run ``restart_adc_tiles()`` with the DAC drive disabled. The RX attenuators are already at 31.5 dB: the
        FrontendControl driver sets them on every overlay load, and init_adc_cal() runs right after the load.
        Signals not driven by this board (e.g. the master-oscillator reference) are only attenuated, not removed.
        """
        dac_enable = self.llrf_register_map.dac_enable
        enabled = int(dac_enable.dac_enable)
        dac_enable.dac_enable = 0
        try:
            self.ol.restart_adc_tiles()
        finally:
            dac_enable.dac_enable = enabled

    def create_ioc(self):
        super().create_ioc()
        if self.with_pmbus:
            self.add_pmbus_pvs()

        # The GUI needs to be built before builder.loadDatabase() is called in super().start_ioc()
        self.gui_menu = None
        if self.front_panel_gui:
            from mimo_mts.drivers.fp_gui import build_gui  # needs py_ui_board, installed by hand on the board

            self.gui_menu = build_gui(PF=f"{self.prefix}:", evr_ip=self.ol.evr)

    @property
    def front_panel_gui(self):
        """The overlay configuration enables the front-panel GUI and the overlay has the ui_board core."""
        return bool(self.ol.ol_info.get("front_panel_gui", False)) and hasattr(self.ol, "ui_board")

    def add_pmbus_pvs(self, prefix="pmbus:"):
        """
        Add all supported fan status and power-supply sensor PVs to the IOC.
        """
        # Fan speeds from MAX31785.
        # Use a 1-based index in the PV name for consistency with the psu_* PVs
        for i in range(self.n_fans):
            name = f"chassis_fan_speed_{i + 1}"
            self.pvs_in[name] = builder.aIn(
                prefix + name + ":RBV", initial_value=-1, EGU="RPM", DESC=desc(f"Chassis fan {i + 1} speed")
            )
            self.pvs_out[name] = builder.aOut(
                prefix + name,
                initial_value=-1,
                on_update_name=self.on_update_fan_speed,
                EGU="RPM",
                DESC=desc(f"Chassis fan {i + 1} speed setpoint"),
            )

        # M-CRPS power supply sensors
        for k in self.mcrps.supported_sensors:
            self.pvs_in[k] = builder.aIn(
                f"{prefix}psu_{k.lower()}",
                initial_value=-1,
                EGU=McrpsDevice.UNITS[k],
                DESC=desc(f"Power supply {PSU_SENSOR_DESC.get(k, k.lower().replace('_', ' '))}"),
            )

        # M-CRPS power supply status words (error flags)
        self.pvs_in["PSU_STATUS"] = builder.mbbIn(
            prefix + "psu_status",
            DESC=desc("Power supply status word"),
        )

    def start_ioc(self):
        super().start_ioc()
        # Telemetry is in a separate coroutine, so the update interval can be different
        if self.with_pmbus:
            asyncio.run_coroutine_threadsafe(self.pmbus_update(), self.dispatcher.loop)

        # Run the front-panel GUI
        if self.gui_menu is not None:
            from py_ui_board import Gui

            self.gui = Gui(self.ol.ui_board, self.gui_menu, idle_timeout=60, invert_timeout=3600)
            asyncio.run_coroutine_threadsafe(self.gui.async_run(), self.dispatcher.loop)

    async def pmbus_update(self):
        while True:
            # Fan speeds
            for i in range(self.n_fans):
                val = self.max31785.read_fan_rpm(i)
                self.pvs_in[f"chassis_fan_speed_{i + 1}"].set(val)

            # M-CRPS sensors
            values = self.mcrps.read_all_sensors()
            for k, v in values.items():
                self.pvs_in[k].set(v)

            # M-CRPS status
            self.pvs_in["PSU_STATUS"].set(self.mcrps.read_status_word())

            await asyncio.sleep(self.pmbus_poll_delay)

    def on_update_fan_speed(self, value, pv_name):
        """called when the chassis fan-speed PV is written"""
        if value < 0 or value > 50000:
            print("Warning: Invalid fan speed.")
            return

        for i in range(self.n_fans):
            name = f"chassis_fan_speed_{i + 1}"
            if pv_name.endswith(name):
                self.max31785.set_fan_rpm(fan_id=i, value=value)

    def init_rf_control(self):
        self.llrf_register_map.trig_sel = 1  # EVR trigger
        self.llrf_register_map.pulse_length = 4096  # * 4ns  XXX
        self.llrf_register_map.trig_period = 125e6
        self.llrf_register_map.trig_delay = 0
        self.llrf_register_map.trig_divide = 1
        self.llrf_register_map.dac_enable.dac_enable = 0  # DACs off at boot
        # Set 50% maximum RF amplitude
        self.llrf_register_map.amp_loop_setpoint = 32767 / self.ol.rf_control.tx_gain / 2
        self.llrf_register_map.dac_enable.pulse_enable = 1
        self.llrf_register_map.pulse_length = 100


class MimoZCU208(MimoMtsIoc):
    def __init__(self, **kwargs):
        assert os.environ["BOARD"] == "ZCU208", "This IOC is only for ZCU208 board."
        kwargs.setdefault("ol_name", "MIMO_ZCU208")
        super().__init__(**kwargs)

    def init_rf_control(self):
        super().init_rf_control()
        self.drive_ones_awg()
        # self.drive_test_awg()


class Mimo5GZCU208(MimoMtsIoc):
    def __init__(self, **kwargs):
        assert os.environ["BOARD"] == "ZCU208", "This IOC is only for ZCU208 board."
        kwargs.setdefault("ol_name", "MIMO_5G_ZCU208")
        super().__init__(**kwargs)

    def init_rf_control(self):
        super().init_rf_control()
        if all(getattr(wg, "has_enable", False) for wg in self.ol.wave_gens):
            self.drive_ones_awg()  # gated by dac_enable, which is off at boot
        else:
            self.drive_zeros_awg()  # older bitstreams: dac_enable does not gate the DAC outputs, start silent


class MimoLBL208(MimoMtsIoc):
    def __init__(self, **kwargs):
        assert os.environ["BOARD"] == "ZCU208", "This IOC is only for LBL208 board."
        kwargs.setdefault("ol_name", "MIMO_LBL208")
        super().__init__(**kwargs)


class MimoZCU216(MimoMtsIoc):
    def __init__(self, **kwargs):
        assert os.environ["BOARD"] == "ZCU216", "This IOC is only for ZCU216 board."
        kwargs.setdefault("ol_name", "MIMO_ZCU216")
        super().__init__(**kwargs)

    def init_rf_control(self):
        super().init_rf_control()
        self.drive_ones_awg()
        # self.drive_test_awg()


class Mimo5GLBL208(FrontendIoc, Mimo5GZCU208):
    """mimo_mts_5g on the LBL208 (CLK104A, analog front end at ol.ffe); the LBL208 runs the ZCU208 PYNQ image."""

    def __init__(self, **kwargs):
        kwargs.setdefault("ol_name", "MIMO_5G_LBL208")
        super().__init__(**kwargs)


def run_app_ioc(ioc_class, description):
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("-d", "--debug", action="store_true", help="Enable debug logging")
    args = parser.parse_args()
    log_level = logging.DEBUG if args.debug else logging.INFO
    ioc = ioc_class(log_level=log_level)
    ioc.run_ioc()


def llrf_zcu208_ioc():
    run_app_ioc(AlsLlrfZCU208, "ALS LLRF ZCU208 IOC")


def llrf_lbl208_ioc():
    run_app_ioc(AlsLlrfLBL208, "ALS LLRF LBL208 IOC")


def mimo_zcu208_ioc():
    run_app_ioc(MimoZCU208, "MIMO ZCU208 IOC")


def mimo_5g_zcu208_ioc():
    run_app_ioc(Mimo5GZCU208, "MIMO 5G ZCU208 IOC")


def mimo_5g_lbl208_ioc():
    run_app_ioc(Mimo5GLBL208, "MIMO 5G LBL208 IOC")


def mimo_lbl208_ioc():
    run_app_ioc(MimoLBL208, "MIMO LBL208 IOC")


def mimo_zcu216_ioc():
    run_app_ioc(MimoZCU216, "MIMO ZCU216 IOC")
