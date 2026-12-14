"""
EPICS PVs for the LBL208 analog front end (``FrontendControl`` at ``ol.ffe``; development plan item 15).

The attenuators are named by converter channel and the slices by their converter pair, as on the Rev1 interposer
(Slice_ADC_0_1, ...); the map is FrontendControl.SLICE_CHANNELS (only ADC7 and DAC6 verified on hardware so far).

    ffe:power, ffe:power:RBV                   power switch (switching on re-initializes, all attenuators at max)
    ffe:rx_att                                 set every attenuator of the present RX slices
    ffe:ADC{n}:att{a}, ffe:ADC{n}:att{a}:RBV   HMC1122 attenuation, 2 per ADC (1 on Rev1); write-only chip, RBV = last
    ffe:DAC{n}:att0, ffe:DAC{n}:att0:RBV       value written (NaN until written; DAC2-7, DAC0-1 have no SPI)
    ffe:Slice_{c}:present:RBV                  the slice answers on its SPI bus
    ffe:Slice_{c}:sensor{k}:{voltage,current,temperature}   INA239 readings
                                               (all 8 slices; Slice_DAC_0_1 has no SPI bus: absent and NaN)
    ffe:status                                 result of the last action
"""

import asyncio
import logging
import math

from softioc import builder

from mimo_mts.drivers.frontend_control import FrontendControl
from mimo_mts.ioc.base_ioc import MimoMtsIoc, desc

logger = logging.getLogger(__name__)

ATT_MAX_DB = 31.5
N_SENSORS = 3
# INA239 readings: (PV suffix, units, driver method, scale, precision)
SENSOR_READINGS = (
    ("voltage", "V", "get_voltage", 1.0, 3),
    ("current", "mA", "get_current", 1e3, 1),
    ("temperature", "degC", "get_temperature", 1.0, 1),
)


class FrontendIoc(MimoMtsIoc):
    """
    IOC base for overlays with the LBL208 analog front end. The ZCU208 builds of the same block designs also contain
    ``frontend_control_axi`` (on unused header pins), so the PVs come with the IOC class, not with ``ol.ffe``.
    """

    ffe_prefix = "ffe:"
    ffe_poll_delay = 2.0  # [s] between sensor scans

    def create_ioc(self):
        super().create_ioc()
        self.add_ffe_pvs()

    def start_ioc(self):
        super().start_ioc()
        asyncio.run_coroutine_threadsafe(self.ffe_update(), self.dispatcher.loop)

    def add_ffe_pvs(self):
        p = self.ffe_prefix
        ffe = self.ol.ffe
        self.ffe_status = "all attenuators at 31.5 dB after overlay load"
        self.pvs_out[p + "power"] = builder.boolOut(
            p + "power",
            initial_value=ffe.is_powered,
            ZNAM="off",
            ONAM="on",
            DESC=desc("Front-end power, on: all atten. at max"),
            on_update=self._ffe_set_power,
        )
        self.pvs_in[p + "power:RBV"] = builder.boolIn(
            p + "power:RBV", ZNAM="off", ONAM="on", DESC=desc("Front-end power switch state")
        )
        self.pvs_out[p + "rx_att"] = builder.aOut(
            p + "rx_att",
            initial_value=ATT_MAX_DB,
            DRVL=0,
            DRVH=ATT_MAX_DB,
            PREC=1,
            EGU="dB",
            DESC=desc("All RX attenuators of present slices"),
            always_update=True,
            on_update=self._ffe_set_rx_att,
        )
        # (slice, attenuator) -> (PV name, label), for the callbacks and the scan
        self.ffe_att_pvs: dict[tuple[int, int], tuple[str, str]] = {}
        for kind in ("ADC", "DAC"):
            for n in FrontendControl.channels(kind):
                sl, idx = FrontendControl.channel_attenuators(kind, n)
                for a, i in enumerate(idx):
                    name, label = f"{p}{kind}{n}:att{a}", f"{kind}{n} attenuator {a}"
                    self.ffe_att_pvs[sl, i] = (name, label)
                    db = self._ffe_att(sl, i).get_db()
                    initial = {} if math.isnan(db) else {"initial_value": db}
                    self.pvs_out[name] = builder.aOut(
                        name,
                        DRVL=0,
                        DRVH=ATT_MAX_DB,
                        PREC=1,
                        EGU="dB",
                        DESC=desc(label),
                        always_update=True,
                        on_update=lambda v, sl=sl, i=i: self._ffe_set_att(sl, i, v),
                        **initial,
                    )
                    self.pvs_in[name + ":RBV"] = builder.aIn(
                        name + ":RBV", initial_value=db, PREC=1, EGU="dB", DESC=desc(f"{label}, last written")
                    )
        # Every slice, for the full map of the 8 ADCs and 8 DACs; the one without SPI (its chip select is the power
        # enable) stays absent and NaN, and the scan skips it.
        for s in sorted(FrontendControl.SLICE_CHANNELS):
            sname = FrontendControl.slice_name(s)
            sp = f"{p}{sname}:"
            self.pvs_in[sp + "present:RBV"] = builder.boolIn(
                sp + "present:RBV",
                initial_value=False,
                ZNAM="absent",
                ONAM="present",
                DESC=desc(f"{sname} answers on its SPI bus"),
            )
            for k in range(N_SENSORS):
                for q, egu, _, _, prec in SENSOR_READINGS:
                    name = f"{sp}sensor{k}:{q}"
                    self.pvs_in[name] = builder.aIn(
                        name, initial_value=math.nan, PREC=prec, EGU=egu, DESC=desc(f"{sname} sensor {k} {q}")
                    )
        self.pvs_in[p + "status"] = builder.longStringIn(
            p + "status", initial_value=self.ffe_status, length=256, DESC=desc("Result of the last front-end action")
        )

    def _ffe_att(self, s, a):
        sl = self.ol.ffe.slices[s]
        assert sl is not None, f"slice {s} has no SPI bus"
        return sl.attenuators[a]

    def _ffe_report(self, msg, error=False):
        self.ffe_status = msg
        (logger.error if error else logger.info)("Front end: %s", msg)
        self.pvs_in[self.ffe_prefix + "status"].set(msg)

    def _ffe_publish_att(self, s, a):
        """Show the last written value of one attenuator on its setpoint (without processing) and RBV."""
        name = self.ffe_att_pvs[s, a][0]
        db = self._ffe_att(s, a).get_db()
        if not math.isnan(db):
            self.pvs_out[name].set(db, process=False)
        self.pvs_in[name + ":RBV"].set(db)

    def _ffe_set_att(self, s, a, db):
        if math.isnan(db):
            return
        db = min(max(round(db * 2) / 2, 0.0), ATT_MAX_DB)  # HMC1122: 0.5 dB steps
        label = self.ffe_att_pvs[s, a][1]
        if not self.ol.ffe.is_powered:
            self._ffe_report(f"{label} not set: front end is off", error=True)
            return
        self._ffe_att(s, a).set_db(db)
        self._ffe_publish_att(s, a)
        self._ffe_report(f"{label} set to {db} dB")

    def _ffe_set_rx_att(self, db):
        if math.isnan(db):
            return
        db = min(max(round(db * 2) / 2, 0.0), ATT_MAX_DB)
        if not self.ol.ffe.is_powered:
            self._ffe_report("RX attenuators not set: front end is off", error=True)
            return
        present = self.ol.ffe.set_rx_attenuation(db)
        for s in FrontendControl.RX_SLICES:
            for a in range(FrontendControl.n_attenuators(s)):
                self._ffe_publish_att(s, a)
        names = ", ".join(FrontendControl.slice_name(s) for s in present) or "none present"
        self._ffe_report(f"RX attenuators set to {db} dB ({names})")

    def _ffe_set_power(self, on):
        ffe = self.ol.ffe
        if on:
            ffe.power_up()  # new slice objects, every attenuator of the present slices at the maximum
            for s, a in self.ffe_att_pvs:
                self._ffe_publish_att(s, a)
            self.pvs_out[self.ffe_prefix + "rx_att"].set(ATT_MAX_DB, process=False)
            self._ffe_report("powered up, all attenuators at 31.5 dB")
        else:
            ffe.set_power(False)
            self._ffe_report("powered off")
        self.pvs_in[self.ffe_prefix + "power:RBV"].set(ffe.is_powered)

    def _ffe_read_slice(self, s, powered):
        sp = f"{self.ffe_prefix}{FrontendControl.slice_name(s)}:"
        sl = self.ol.ffe.slices[s]
        present = powered and sl is not None and sl.is_present()
        self.pvs_in[sp + "present:RBV"].set(present)
        for a in range(FrontendControl.n_attenuators(s)):
            self.pvs_in[self.ffe_att_pvs[s, a][0] + ":RBV"].set(self._ffe_att(s, a).get_db())
        for k in range(N_SENSORS):
            sensor = sl.sensors[k] if present and sl is not None else None
            for q, _, method, scale, _ in SENSOR_READINGS:
                value = getattr(sensor, method)() * scale if sensor is not None else math.nan
                self.pvs_in[f"{sp}sensor{k}:{q}"].set(value)

    async def ffe_update(self):
        """Scan the sensors and the slice presence; runs in the dispatcher loop, as the PV callbacks do."""
        while True:
            try:
                powered = self.ol.ffe.is_powered
                self.pvs_in[self.ffe_prefix + "power:RBV"].set(powered)
                for s in FrontendControl.SPI_SLICES:
                    self._ffe_read_slice(s, powered)
                    await asyncio.sleep(0)  # each SPI read blocks ~1 ms: let other callbacks run between slices
            except Exception as e:  # keep scanning; a stopped coroutine would freeze the readbacks silently
                logger.exception("Front-end scan failed")
                self._ffe_report(f"scan failed: {e}", error=True)
            await asyncio.sleep(self.ffe_poll_delay)
